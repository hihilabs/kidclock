#!/usr/bin/env python3
"""Bluetooth helper for the kid clock, run as the kiosk user (systemd user service, port 8791).

The hub relays /api/bt/<kid>/... here. It lists, scans, pairs, connects and forgets audio devices
with bluetoothctl, makes the connected one PipeWire's default output (Plexamp follows the
default), and every 30 s reconnects the last-used device if nothing is connected.
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

try:
    import kidclock_hw  # next to this file
except ImportError:
    kidclock_hw = None

def code_id():
    """Which version of this helper is this? The clock's server compares it with the files on the card."""
    h = hashlib.sha256()
    here = os.path.dirname(os.path.realpath(__file__))
    for f in ("btagent.py", "kidclock_hw.py"):
        try:
            with open(os.path.join(here, f), "rb") as src:
                h.update(src.read())
        except OSError:
            pass
    return h.hexdigest()[:12]


CODE = code_id()  # read once, at start: the code that is running, not what is on the card later
STATE = os.path.expanduser("~/kidclock/bt.json")
MAC = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
LOCK = threading.Lock()


def btctl(*args, timeout=20):
    try:
        r = subprocess.run(["bluetoothctl", *args], capture_output=True, text=True, timeout=timeout)
        return r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")


def load():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save(d):
    json.dump(d, open(STATE, "w"))


def info(mac):
    out = btctl("info", mac, timeout=8)
    get = lambda k: (re.search(rf"^\s*{k}: (.*)$", out, re.M) or [None, ""])[1].strip()
    icon = get("Icon")
    kind = "headphones" if "headset" in icon or "headphone" in icon else "speaker" if "audio" in icon else "other"
    # Music needs classic Bluetooth (it has a device Class) with an audio role. Many headphones also
    # advertise a low-energy twin ("... -LE") for apps and battery, which can't carry music.
    audio = bool(get("Class")) and (icon.startswith("audio") or "Audio Sink" in out)
    return {"mac": mac, "name": get("Alias") or get("Name") or mac, "kind": kind, "audio": audio,
            "paired": get("Paired") == "yes", "connected": get("Connected") == "yes"}


def devices(which="Paired"):
    out = btctl("devices", which, timeout=8)
    return [m.group(1) for m in re.finditer(r"Device (\S+)", out)]


def make_default(mac):
    """Point PipeWire's default output at this device's sink (Plexamp follows the default)."""
    want = mac.replace(":", "_")
    for _ in range(10):
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=10).stdout
        try:
            for node in json.loads(out):
                props = node.get("info", {}).get("props", {})
                if props.get("media.class") == "Audio/Sink" and want in props.get("node.name", ""):
                    subprocess.run(["wpctl", "set-default", str(node["id"])], timeout=5)
                    return True
        except ValueError:
            pass
        time.sleep(1)  # the sink appears a moment after the Bluetooth connection
    return False


def radios():
    """This Pi's Bluetooth radios: often one, sometimes a USB dongle as well."""
    return re.findall(r"Controller ((?:[0-9A-F]{2}:){5}[0-9A-F]{2})", btctl("list", timeout=8))


def on_radio(radio, *cmd, timeout=25):
    """Run one bluetoothctl command on a particular radio."""
    p = subprocess.Popen(["bluetoothctl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []
    threading.Thread(target=lambda: out.extend(iter(p.stdout.readline, "")), daemon=True).start()
    try:
        for line in (f"select {radio}", " ".join(cmd)):
            p.stdin.write(line + "\n"); p.stdin.flush()
            time.sleep(1)
        end = time.time() + timeout
        while time.time() < end and not re.search(r"successful|Failed|not available|succeeded", "".join(out[-8:])):
            time.sleep(0.5)
        p.stdin.write("quit\n"); p.stdin.flush()
        p.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        p.kill()
    return "".join(out)


def connect(mac):
    out = btctl("connect", mac, timeout=25)
    ok = "Connection successful" in out or info(mac)["connected"]
    all_radios = radios() if not ok else []
    if len(all_radios) > 1:  # the first radio can't reach it: it may be paired with the other one
        for radio in all_radios:
            on_radio(radio, "power", "on", timeout=5)
            if "Connection successful" in on_radio(radio, "connect", mac):
                ok = True
                break
    if ok:
        d = load(); d["last"] = mac; save(d)
        make_default(mac)
    return ok


def status():
    devs = [info(m) for m in devices("Paired")]
    return {"devices": devs, "last": load().get("last"), "scanning": SCAN["on"], "found": SCAN["found"]}


SCAN = {"on": False, "found": []}
BUSY = threading.Event()  # set while scanning or pairing, so keep_connected stays out of the way


def discovery(seconds):
    """Start Bluetooth discovery in the background. BlueZ forgets unpaired devices moments after
    discovery stops, so anything that needs them (listing, pairing) runs while this is going."""
    return subprocess.Popen(["bluetoothctl", "--timeout", str(seconds), "scan", "on"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def scan():
    """About 20 s of discovery; music-capable devices land in SCAN['found'] as they appear."""
    BUSY.set()
    SCAN.update(on=True, found=[])
    proc = discovery(20)
    paired, seen, found = set(devices("Paired")), set(), {}
    try:
        while proc.poll() is None:
            for mac in devices():
                if mac in paired or mac in seen:
                    continue
                d = info(mac)
                if d["name"] == mac:
                    continue  # nameless so far; check again on the next pass
                seen.add(mac)
                if d["audio"]:
                    found[mac] = d
                    SCAN["found"] = list(found.values())
            time.sleep(2)
    finally:
        SCAN.update(on=False, found=list(found.values()))
        BUSY.clear()


def pair(mac):
    BUSY.set()
    proc = discovery(45)
    try:
        btctl("pairable", "on", timeout=5)
        for _ in range(15):  # wait for the device to be in range and listed
            if mac in devices():
                break
            time.sleep(1)
        out = btctl("--agent", "NoInputNoOutput", "pair", mac, timeout=30)
        if "Pairing successful" not in out and not info(mac)["paired"]:
            return False
        btctl("trust", mac, timeout=8)
    finally:
        proc.terminate()
    for other in devices("Connected"):  # one output at a time
        if other != mac:
            btctl("disconnect", other, timeout=10)
    try:
        return connect(mac)
    finally:
        BUSY.clear()


def keep_connected():
    """If no audio device is connected, quietly retry the last one used."""
    while True:
        time.sleep(30)
        try:
            last = load().get("last")
            if "Powered: no" in btctl("show", timeout=8):
                btctl("power", "on", timeout=8)  # after kiosk-watch.sh has unblocked it
            if last and not BUSY.is_set() and not any(info(m)["connected"] for m in devices("Paired")):
                with LOCK:
                    connect(last)
        except Exception:
            pass


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/status"):
            return self.reply(status())
        if self.path.startswith("/code"):
            return self.reply({"code": CODE})
        if self.path.startswith("/hardware") and kidclock_hw:
            hw = kidclock_hw.look()
            return self.reply({"lines": kidclock_hw.report(hw), "notes": hw["notes"]})
        self.reply({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            data = {}
        mac = str(data.get("mac", "")).upper()
        if self.path == "/scan":
            if not SCAN["on"]:
                threading.Thread(target=scan, daemon=True).start()
            return self.reply({"ok": True})
        if not MAC.match(mac):
            return self.reply({"error": "bad device"}, 400)
        with LOCK:
            if self.path == "/connect":
                for other in devices("Connected"):  # one output at a time
                    if other != mac:
                        btctl("disconnect", other, timeout=10)
                return self.reply({"ok": connect(mac)})
            if self.path == "/disconnect":
                btctl("disconnect", mac, timeout=10)
                d = load()
                if d.get("last") == mac:
                    d.pop("last"); save(d)  # don't auto-reconnect something switched off on purpose
                return self.reply({"ok": True})
            if self.path == "/pair":
                return self.reply({"ok": pair(mac)})
            if self.path == "/forget":
                btctl("remove", mac, timeout=10)
                d = load()
                if d.get("last") == mac:
                    d.pop("last"); save(d)
                return self.reply({"ok": True})
        self.reply({"error": "not found"}, 404)


if __name__ == "__main__":
    # remember whatever is connected right now as the device to keep
    d = load()
    if "last" not in d:
        now, paired = devices("Connected"), devices("Paired")
        if now or len(paired) == 1:
            d["last"] = (now or paired)[0]; save(d)
    threading.Thread(target=keep_connected, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8791), H).serve_forever()
