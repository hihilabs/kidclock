"""Standalone mode: the clock is its own hub, with no home server.

Turned on by KIDCLOCK_STANDALONE=1 (the kidclock Pi image sets it). It adds:
  - first boot setup (/setup.html): Wi-Fi, town, kid's name and parent PIN
  - a PIN on the parent page, since anyone on the home network can reach the clock
  - a captive page for the "KidClock-Setup" hotspot, so a phone opens setup by itself
  - update status and "update now" for the parent page
Things that need root (Wi-Fi, time zone, hostname, updates) go through the small helper
pi/kidclock-sys, which the image lets the clock's user run with sudo.
"""
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import links

STANDALONE = os.environ.get("KIDCLOCK_STANDALONE") == "1"
ON_PI = not STANDALONE and bool(os.environ.get("KID"))  # a Pi that syncs with a home server
SYS = os.environ.get("KIDCLOCK_SYS", "/usr/local/sbin/kidclock-sys")
COOKIE = "kc_admin"
HOTSPOT_IP = "10.42.0.1"  # NetworkManager's address for a shared (hotspot) connection
EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "examples", "data")
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
FAILS = {"n": 0, "until": 0}
HELPER = os.environ.get("KIDCLOCK_BT_HELPER", "http://127.0.0.1:8791")
PORT80 = {"on": False}  # does http://<name>.local work without :8790?

# What a new kid starts with. The parent page and the kid's settings change the rest later.
KID_DEFAULTS = {
    "color": "#b07cff", "player": "", "bedtime": "20:00", "wake": "07:00", "max_volume": 70,
    "photos_album": "", "clock": "digital", "rewards": "stickers", "pet_name": "", "background": "sky",
    "interest": "", "school": {"leave": "", "days": "weekdays", "pack": {}},
    "cartoons": {"enabled": False, "minutes": 60, "from": "07:00", "until": "19:30", "hide": []},
    "features": {"chores": True, "grocery": True},
    "stage": "auto", "birthday": "", "alarms": [], "alarm_volume": 60, "snooze": 5,
}
COLORS = ["#b07cff", "#2ec4b6", "#ff8a5b", "#4f9dff", "#ff5fa2", "#7bd389"]

# Filled in by server.py, so this module needs nothing from it at import time.
load = save = save_calibration = None
SCREEN = "_screen"  # a standalone clock has one screen: its touch calibration isn't per kid
LOCK = None


def configured():
    return bool(load("config.json", {}).get("setup_done"))


def sys_call(*args, stdin=None, timeout=60):
    """Run the root helper. Returns (ok, output)."""
    cmd = [SYS, *args] if os.geteuid() == 0 or not SYS.startswith("/usr/") else ["sudo", "-n", SYS, *args]
    try:
        r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or r.stderr).strip()
    except Exception as e:
        return False, str(e)


def lan_ip():
    """This clock's address on the home network, for the parent page QR code."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # no packet is sent; this just picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "", name.lower())[:20]
    return s or "kid"


def first_kid():
    kids = load("config.json", {}).get("kids", {})
    return next(iter(kids), None)


def is_local(h):
    return h.client_address[0] in LOCAL


def cookie(h):
    for part in (h.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return None


def guarded():
    """Does the parent page ask for a PIN? Always on a standalone clock; on a home server once one is set."""
    return STANDALONE or not ON_PI and bool(load("config.json", {}).get("parent_pin"))


def is_parent(h):
    """The kiosk itself (it asks for the PIN on screen), a browser that has entered the PIN, a linked
    clock, or one of this home server's own Pis."""
    if is_local(h) and (STANDALONE or ON_PI):
        return True
    if ON_PI:  # a kid's Pi with a home server: its parent page is on the server
        return False
    if not guarded():
        return True
    key = load("secrets.json", {}).get("sync_key")
    if key and secrets.compare_digest(h.headers.get("X-Kidclock-Key") or "", key):
        return True
    tok = cookie(h)
    return bool(tok) and (tok in load("admin_tokens.json", []) or links.token_ok(tok))


def check_pin(pin):
    """(ok, error). Five wrong tries in a row, from anywhere, and it waits a minute."""
    now = time.time()
    if now < FAILS["until"]:
        return False, "Too many tries. Wait a minute."
    if str(pin) != str(load("config.json", {}).get("parent_pin") or ("" if STANDALONE else "1234")) or not str(pin):
        FAILS["n"] += 1
        if FAILS["n"] >= 5:
            FAILS.update(n=0, until=now + 60)
        return False, "That PIN isn't right."
    FAILS["n"] = 0
    return True, ""


def signed_in():
    """A new sign-in: the cookie header to send."""
    tok = secrets.token_urlsafe(24)
    with LOCK:
        save("admin_tokens.json", ([tok] + load("admin_tokens.json", []))[:20])
    return [("Set-Cookie", f"{COOKIE}={tok}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Strict")]


def needs_pin(path):
    """Parent-only paths. /api/sync is how a hub shares everything with its Pis; a standalone clock has none."""
    if path == "/api/admin/login":
        return False
    return path == "/api/admin" or path.startswith(("/api/admin/", "/api/update", "/api/sync", "/api/link/"))


def send_json(h, obj, code=200, headers=()):
    body = json.dumps(obj, ensure_ascii=False).encode()
    h.send_response(code)
    h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    for k, v in headers:
        h.send_header(k, v)
    h.end_headers()
    h.wfile.write(body)
    return True


def redirect(h, url):
    h.send_response(302)
    h.send_header("Location", url)
    h.send_header("Content-Length", "0")
    h.end_headers()
    return True


def config_extra(h):
    """Extra fields for /api/config on a standalone clock."""
    if not STANDALONE:
        return {}
    ip = lan_ip()
    return {"standalone": True, "admin_url": f"http://{ip}:8790/admin" if ip else None, "local_url": local_url(),
            "pin_reset": is_local(h) and os.path.exists(reset_flag())}


def reset_flag():
    return os.path.join(os.environ.get("KIDCLOCK_DATA", "/data"), "pin_reset")


def local_url():
    """http://alex-clock.local: the same clock by name, wherever the router puts it."""
    kid = first_kid()
    return f"http://{kid}-clock.local" + ("" if PORT80["on"] else ":8790/admin") if configured() and kid else None


# Updates wait for a quiet moment. The updater (pi/kidclock-update) asks; the screen answers once nothing is
# playing and no alarm is near, after showing "We'll be right back". See restartCheck() in www/app.js.
RESTART = {"asked": False, "ready": False, "screen": time.time()}  # screen: when it last looked
SCREEN_GONE = 90  # seconds without a look: nobody is watching this screen


def restart_state():
    return {"wanted": RESTART["asked"], "ready": RESTART["asked"] and (RESTART["ready"] or time.time() - RESTART["screen"] > SCREEN_GONE)}


def refresh_helpers():
    """At start: an update only restarts this server. If the Bluetooth helper or the kiosk still runs
    the code from before, stop it; both come back by themselves within seconds with the new one."""
    pi = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "pi")

    def on_card(*names):
        h = hashlib.sha256()
        for n in names:
            try:
                with open(os.path.join(pi, n), "rb") as f:
                    h.update(f.read())
            except OSError:
                pass
        return h.hexdigest()[:12]

    def stop(pattern):
        subprocess.run(["pkill", "-u", str(os.getuid()), "-f", pattern], timeout=10)

    stopped = []
    try:
        with urllib.request.urlopen(HELPER + "/code", timeout=5) as r:
            running = json.load(r).get("code")
    except urllib.error.HTTPError:
        running = "before 0.5.0"  # it answers, but doesn't know the question
    except Exception:
        running = None  # not running: it starts with the new code anyway
    if running and running != on_card("btagent.py", "kidclock_hw.py"):
        stop(r"^\S*python3? \S*btagent\.py")
        stopped.append("Bluetooth helper")
    try:
        with open(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "kidclock-kiosk")) as f:
            running = f.read().strip()
    except OSError:
        running = ""
    if running and running != on_card("kiosk.sh"):
        stop("^cage -s")  # an alarm that was ringing rings again when the screen is back
        stopped.append("screen")
    if stopped:
        print("updated, so restarting:", ", ".join(stopped), flush=True)
    return stopped


def announce():
    """At start: make sure the clock answers to its name, with no port number to type."""
    PORT80["on"] = sys_call("short-address")[0]
    if local_url():
        sys_call("set-hostname", f"{first_kid()}-clock")


def geocode(name):
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": name, "count": 6, "language": "en"})
    d = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "kidclock/1"}), timeout=10))
    return [{"name": r["name"], "where": ", ".join(x for x in (r.get("admin1"), r.get("country")) if x),
             "lat": r["latitude"], "lon": r["longitude"], "tz": r.get("timezone", "")} for r in d.get("results", [])]


def town_loop():
    """A town typed while the clock was offline is looked up once it's online (first match)."""
    while True:
        time.sleep(60)
        cfg = load("config.json", {})
        q = cfg.get("town_query")
        if not q:
            continue
        try:
            found = geocode(q)
        except Exception:
            continue
        with LOCK:
            cfg = load("config.json", {})
            cfg.pop("town_query", None)
            if found:
                t = found[0]
                cfg.update(lat=t["lat"], lon=t["lon"], town=", ".join(x for x in (t["name"], t["where"]) if x))
                if t["tz"] and not cfg.get("timezone"):
                    cfg["timezone"] = t["tz"]
            save("config.json", cfg)
        if found and found[0]["tz"] and cfg.get("timezone") == found[0]["tz"] and sys_call("set-tz", found[0]["tz"])[0]:
            time.tzset()
        print(f"town {q!r}: {'found ' + cfg.get('town', '') if found else 'not found'}", flush=True)


def handle_get(h, u, q):
    """Returns True if this module answered the request."""
    if not STANDALONE:
        if needs_pin(u.path) and not is_parent(h):
            return send_json(h, {"error": "pin"}, 401)
        return False
    host = (h.headers.get("Host") or "").split(":")[0]
    # http://alex-clock.local from a phone or computer means the parent page; the kiosk always asks for a kid.
    if u.path == "/" and not q.get("kid") and configured() and not is_local(h):
        return redirect(h, "/admin")
    # The kiosk opens /start: the setup screen until the clock is set up, then the kid's clock.
    if u.path == "/start":
        kid = first_kid()
        return redirect(h, f"/?kid={kid}" if configured() and kid else "/setup.html")
    # Hotspot captive page: a phone joining "KidClock-Setup" asks some other site whether it is
    # online; every name resolves to this clock, so send it to setup and the phone shows it.
    if not configured() and host and host not in ("127.0.0.1", "localhost", HOTSPOT_IP) and not re.match(r"^[\d.]+$", host) and not host.endswith(".local"):
        return redirect(h, f"http://{HOTSPOT_IP}:8790/setup.html")
    if u.path == "/api/restart" and is_local(h):
        if q.get("screen"):
            RESTART["screen"] = time.time()
        return send_json(h, restart_state())
    if u.path == "/api/setup/status":
        if configured() and not is_parent(h):
            return send_json(h, {"configured": True})
        ok, out = sys_call("status")
        net = json.loads(out) if ok and out.startswith("{") else {}
        cfg = load("config.json", {})
        return send_json(h, {"configured": configured(), "kid": first_kid(), "local": is_local(h), **net,
                             "calibrated": bool(load(f"calibration/{SCREEN}.json", None)),
                             "town": cfg.get("town", ""), "admin_url": config_extra(h).get("admin_url"), "local_url": local_url()})
    if u.path == "/api/setup/wifi":
        if configured() and not is_parent(h):
            return send_json(h, {"error": "Enter the parent PIN first."}, 401)
        ok, out = sys_call("wifi-scan", timeout=30)
        nets = []
        for line in out.splitlines() if ok else []:
            ssid, _, rest = line.rpartition(":")  # "name:signal:security", name may contain ":"
            ssid, _, signal = ssid.rpartition(":")
            ssid = ssid.replace("\\:", ":")
            if ssid and ssid not in [n["ssid"] for n in nets]:
                nets.append({"ssid": ssid, "signal": int(signal or 0), "secure": bool(rest and rest != "--")})
        return send_json(h, sorted(nets, key=lambda n: -n["signal"]))
    if u.path == "/api/setup/town":
        name = q.get("q", "").strip()
        if len(name) < 2:
            return send_json(h, [])
        try:
            return send_json(h, geocode(name))
        except Exception:
            return send_json(h, {"error": "Couldn't look up towns. Is the Wi-Fi connected?"}, 502)
    if u.path == "/api/admin/remote-help" and is_parent(h):
        ok, out = sys_call("remote-status")
        return send_json(h, {"on": ok and out.startswith("on"), "key": out[3:] if ok and out.startswith("on ") else ""})
    if u.path == "/api/admin/network-report" and is_parent(h):
        ok, out = sys_call("net-report", timeout=90)
        return send_json(h, {"text": out} if ok else {"error": out or "Couldn't make a report."}, 200 if ok else 502)
    if u.path == "/api/update":
        if not is_parent(h):
            return send_json(h, {"error": "pin"}, 401)
        ok, out = sys_call("update-status")
        return send_json(h, json.loads(out) if ok and out.startswith("{") else {"error": out or "unknown"})
    if needs_pin(u.path) and not is_parent(h):
        return send_json(h, {"error": "pin"}, 401)
    return False


def handle_post(h, u, data):
    if u.path == "/api/pin" and STANDALONE and not is_local(h):  # the on-screen PIN pad; browsers use /api/admin/login
        return send_json(h, {"ok": False}, 403)
    if u.path == "/api/admin/login" and guarded() and (configured() or not STANDALONE):
        ok, err = check_pin(data.get("pin", ""))
        return send_json(h, {"ok": True}, headers=signed_in()) if ok else send_json(h, {"error": err}, 429 if err.startswith("Too") else 403)
    if u.path == "/api/pin" and not STANDALONE and guarded():  # a kid's screen served by the home server: the PIN signs it in
        ok, _ = check_pin(data.get("pin", ""))
        return send_json(h, {"ok": ok}, headers=signed_in() if ok else ())
    if not STANDALONE:
        return False
    if u.path == "/api/restart" and is_local(h):
        if "ask" in data:
            RESTART.update(asked=bool(data["ask"]), ready=False)
        elif data.get("ready") and RESTART["asked"]:
            RESTART["ready"] = True
        return send_json(h, restart_state())
    if u.path == "/api/setup/pin":  # only on the clock's own screen, and only after the SD card reset
        pin = str(data.get("pin", ""))
        if not is_local(h) or not os.path.exists(reset_flag()):
            return send_json(h, {"error": "Not allowed."}, 403)
        if not (pin.isdigit() and 4 <= len(pin) <= 8):
            return send_json(h, {"error": "The PIN needs 4 to 8 digits."}, 400)
        with LOCK:
            cfg = load("config.json", {})
            cfg["parent_pin"] = pin
            save("config.json", cfg)
            save("admin_tokens.json", [])  # phones signed in with the old PIN sign in again
            os.remove(reset_flag())
        return send_json(h, {"ok": True})
    # Touch calibration (setup's first step, the clock's settings, or started from the parent page):
    # a hub's sync.sh applies it on a Pi; here the clock applies it to itself.
    if u.path in ("/api/setup/calibrate", "/api/calibration"):
        if configured() and not is_parent(h):
            return send_json(h, {"error": "Enter the parent PIN first."}, 401)
        try:
            m = save_calibration(SCREEN, data.get("points", []))
        except (ValueError, ZeroDivisionError) as e:
            return send_json(h, {"error": str(e)}, 400)
        apply_touch(m)
        return send_json(h, {"ok": True, "matrix": m})
    if u.path == "/api/admin/calibration/reset":
        with LOCK:
            os.makedirs(os.path.join(os.environ.get("KIDCLOCK_DATA", "/data"), "calibration"), exist_ok=True)
            save(f"calibration/{SCREEN}.json", {"matrix": [1, 0, 0, 0, 1, 0]})
        apply_touch([1, 0, 0, 0, 1, 0])
        return send_json(h, {"ok": True})
    if u.path.startswith("/api/setup/"):
        # Before setup anyone on the hotspot or home network may set the clock up; after that, only a parent.
        if configured() and not is_parent(h):
            return send_json(h, {"error": "Enter the parent PIN first."}, 401)
        if u.path == "/api/setup/wifi":
            ssid, pw = str(data.get("ssid", ""))[:64], str(data.get("password", ""))[:64]
            if not ssid:
                return send_json(h, {"error": "Pick a network."}, 400)
            ok, out = sys_call("wifi-connect", ssid, stdin=pw + "\n", timeout=60)
            return send_json(h, {"ok": True} if ok else {"error": out or "Couldn't connect. Check the password."}, 200 if ok else 400)
        if u.path == "/api/setup/finish":
            return finish(h, data)
    if needs_pin(u.path) and not is_parent(h):
        return send_json(h, {"error": "pin"}, 401)
    if u.path == "/api/admin/remote-help":
        # Full control of the clock, so being signed in isn't enough: the PIN again, every time, and a
        # linked clock can never do it.
        if links.token_ok(cookie(h)):
            return send_json(h, {"error": "Only from this clock's own page."}, 403)
        ok, err = check_pin(data.get("pin", ""))
        if not ok:
            return send_json(h, {"error": err}, 429 if err.startswith("Too") else 403)
        if data.get("on"):
            ok, out = sys_call("remote-on", stdin=" ".join(str(data.get("key", "")).split())[:1200] + "\n", timeout=60)
        else:
            ok, out = sys_call("remote-off", timeout=30)
        return send_json(h, {"ok": True} if ok else {"error": out or "That didn't work."}, 200 if ok else 400)
    if u.path == "/api/admin/settings" and "auto_update" in data and "kid" not in data:
        with LOCK:
            cfg = load("config.json", {})
            cfg["auto_update"] = bool(data["auto_update"])
            save("config.json", cfg)
        return send_json(h, {"ok": True})
    if u.path == "/api/update/now":
        ok, out = sys_call("update-now")
        return send_json(h, {"ok": ok, "message": out})
    return False


def apply_touch(m):
    """After the answer has gone back to the screen, since applying restarts the kiosk."""
    threading.Thread(target=lambda: (time.sleep(1.5), sys_call("set-touch", *[str(x) for x in m])), daemon=True).start()


def starter(name, kid):
    """The first example kid's chores or quotes, as a starting point for a new kid."""
    try:
        with open(os.path.join(EXAMPLES, name)) as f:
            return next(iter(json.load(f).values()), [])
    except Exception:
        return []


def finish(h, data):
    name = str(data.get("name", "")).strip()[:24]
    pin = str(data.get("pin", "")).strip()
    town = data.get("town") or {}
    tz = str(data.get("tz") or town.get("tz") or "")
    if not name:
        return send_json(h, {"error": "Type the kid's name."}, 400)
    if not (pin.isdigit() and 4 <= len(pin) <= 8):
        return send_json(h, {"error": "The PIN needs 4 to 8 digits."}, 400)
    age = data.get("age")  # setup asks for an age; the clock keeps a birth month, so it grows up by itself
    birthday = f"{time.localtime().tm_year - age}-{time.localtime().tm_mon:02d}" if type(age) is int and 1 <= age <= 99 else ""
    with LOCK:
        cfg = load("config.json", {})
        kids = cfg.get("kids") or {}
        key = next(iter(kids), None)
        if key:  # setting up again keeps the kid's settings, chores and history
            kids[key]["name"] = name
        else:
            key = slug(name)
            kids = {key: {**KID_DEFAULTS, "color": COLORS[sum(map(ord, key)) % len(COLORS)], "name": name}}
            for f in ("chores.json", "quotes.json"):
                d = load(f, {})
                d.setdefault(key, starter(f, key))
                save(f, d)
        if birthday:
            kids[key]["birthday"] = birthday
        cfg.update(kids=kids, parent_pin=pin, setup_done=True)
        if town.get("lat") is not None:
            cfg.update(lat=float(town["lat"]), lon=float(town["lon"]),
                       town=", ".join(x for x in (town.get("name"), town.get("where")) if x))
        elif str(data.get("town_query", "")).strip():
            cfg["town_query"] = str(data["town_query"]).strip()[:60]  # looked up once the clock is online
        if tz:
            cfg["timezone"] = tz
        cfg.setdefault("ntfy_server", "https://ntfy.sh")
        cfg.setdefault("ntfy_topic", "")
        save("config.json", cfg)
        if load("secrets.json", None) is None:
            save("secrets.json", {})
    if tz and sys_call("set-tz", tz)[0]:
        time.tzset()  # this process picks up the new /etc/localtime
    sys_call("set-hostname", f"{key}-clock")
    if is_local(h):  # from a phone, joining Wi-Fi ends the hotspot (the phone is still using it now)
        sys_call("hotspot-off")
    return send_json(h, {"ok": True, "kid": key})
