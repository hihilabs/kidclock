#!/usr/bin/env python3
"""What is this clock made of? Looks at the Pi and says it in plain words.

  python3 kidclock_hw.py          a short report for people
  python3 kidclock_hw.py --json   the same for the parent page
  python3 kidclock_hw.py --screen "DSI-1 90": the connected screen, and how to turn it to landscape

Clocks differ: older and newer Pis, the small and the big touchscreen or a monitor, one Bluetooth
radio or a second one on a USB dongle. Nothing here changes anything; kiosk.sh, kiosk-watch.sh and
btagent.py use what it finds. Needs no root. KIDCLOCK_HW_ROOT points at a fake /sys for the tests.
"""
import glob
import json
import os
import re
import subprocess
import sys

ROOT = os.environ.get("KIDCLOCK_HW_ROOT", "")


def read(path, default=""):
    try:
        with open(ROOT + path, errors="replace") as f:
            return f.read().replace("\0", "").strip()
    except OSError:
        return default


def paths(pattern):
    return [p[len(ROOT):] for p in sorted(glob.glob(ROOT + pattern))]


def run(*cmd):
    if ROOT:
        return read("/cmd/" + "_".join(cmd).replace("/", "-"))
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=8).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def on_usb(path):
    """Is this device plugged in, rather than part of the Pi?"""
    return "/usb" in os.path.realpath(ROOT + path)


def screens():
    out = []
    for p in paths("/sys/class/drm/card*-*"):
        if read(p + "/status") != "connected":
            continue
        name = re.sub(r"^card\d+-", "", os.path.basename(p))
        m = re.match(r"(\d+)x(\d+)", read(p + "/modes"))
        w, h = (int(m[1]), int(m[2])) if m else (0, 0)
        out.append({"name": name, "width": w, "height": h, "rotate": "90" if h > w else "normal",
                    "kind": "Pi touchscreen" if name.startswith("DSI") else "monitor"})
    return sorted(out, key=lambda s: not s["name"].startswith("DSI"))  # the built-in screen first


def touch():
    names = re.findall(r'^N: Name="([^"]*)"(?:(?!^N: ).)*?^B: ABS=([0-9a-f ]+)', read("/proc/bus/input/devices"), re.M | re.S)
    # bit 53 of ABS is ABS_MT_POSITION_X, which only touch panels have
    return [n for n, bits in names if int("".join(b.zfill(16) for b in bits.split()), 16) >> 53 & 1]


def bluetooth():
    paired_on = {}
    for dev in run("busctl", "tree", "--list", "org.bluez").splitlines():
        m = re.fullmatch(r"/org/bluez/(hci\d+)/dev_(\w{17})", dev.strip())
        if m:
            paired_on.setdefault(m[1], []).append(m[2].replace("_", ":"))
    blocked = {read(p + "/name"): read(p + "/soft") == "1" or read(p + "/hard") == "1" for p in paths("/sys/class/rfkill/rfkill*") if read(p + "/type") == "bluetooth"}
    out = []
    for p in paths("/sys/class/bluetooth/hci*"):
        name = os.path.basename(p)
        if ":" in name:  # hci0:11 is a connection, not a radio
            continue
        out.append({"name": name, "kind": "USB dongle" if on_usb(p) else "built in", "blocked": blocked.get(name, False),
                    "on": run("busctl", "get-property", "org.bluez", f"/org/bluez/{name}", "org.bluez.Adapter1", "Powered").endswith("true"),
                    "knows": paired_on.get(name, [])})
    return out


def wifi():
    return [{"name": os.path.basename(os.path.dirname(p)), "kind": "USB dongle" if on_usb(os.path.dirname(p)) else "built in"}
            for p in paths("/sys/class/net/*/wireless")]


def sound():
    """Places sound can come out of the Pi itself. HDMI only counts with a monitor plugged in."""
    cards = re.findall(r"^\s*\d+ \[(\S+)\s*\]: (.*?) - ", read("/proc/asound/cards"), re.M)
    hdmi = any(s["name"].startswith("HDMI") for s in screens())
    out = []
    for cid, driver in cards:
        if "hdmi" in driver.lower():
            if hdmi and "the monitor" not in out:
                out.append("the monitor")
        elif "headpho" in driver.lower():
            out.append("the headphone jack")
        else:
            out.append(f"USB sound ({cid})")
    return out


def look():
    ram = re.search(r"MemTotal:\s+(\d+)", read("/proc/meminfo"))
    model = read("/proc/device-tree/model") or "unknown computer"
    hw = {"model": re.sub(r" Rev .*", "", model), "ram_gb": round(int(ram[1]) / 1048576) if ram else None,
          "kernel": os.uname().release if not ROOT else "", "screens": screens(), "touch": touch(),
          "bluetooth": bluetooth(), "wifi": wifi(), "sound": sound()}
    flags = re.search(r"0x([0-9a-f]+)", run("vcgencmd", "get_throttled"))
    flags = int(flags[1], 16) if flags else 0
    notes = []
    bt = hw["bluetooth"]
    if not hw["screens"]:
        notes.append("No screen found. Check the ribbon cable, with the power off.")
    elif not hw["touch"]:
        notes.append("The screen is there, but touch isn't. Check the ribbon cable, with the power off.")
    if len(bt) > 1:
        notes.append(f"Two Bluetooth radios ({' and '.join(b['kind'] for b in bt[:2])}). The clock uses whichever one your speaker answers on.")
    if any(b["blocked"] for b in bt):
        notes.append("A Bluetooth radio is switched off. The clock turns it back on within a minute.")
    if not bt and not hw["sound"]:
        notes.append("No way to make sound: plug in a USB or Bluetooth adapter, or alarms will only light up.")
    elif not hw["sound"]:
        notes.append("This Pi has no headphone jack, so alarms need a Bluetooth or USB speaker.")
    if flags & 0x1 or flags & 0x10000:
        notes.append("The power supply is too weak at times. Use the official Raspberry Pi one.")
    if flags & 0x4 or flags & 0x40000:
        notes.append("It has been running hot. Give it some air.")
    return {**hw, "notes": notes}


def report(hw):
    s = [f"{x['kind']}, {x['width']}x{x['height']}" + (", turned sideways" if x["rotate"] != "normal" else "") for x in hw["screens"]]
    radios = lambda rows: ", ".join(f"{r['kind']}{'' if r.get('on', True) else ' (off)'}" for r in rows) or "none"
    lines = [("Computer", hw["model"] + (f", {hw['ram_gb']} GB" if hw["ram_gb"] else "")), ("Screen", "; ".join(s) or "none"),
             ("Touch", ", ".join(hw["touch"]) or "none"), ("Bluetooth", radios(hw["bluetooth"])), ("Wi-Fi", radios(hw["wifi"])),
             ("Sound out", ", ".join(hw["sound"]) or "Bluetooth only")]
    return lines


if __name__ == "__main__":
    if "--screen" in sys.argv:
        found = screens()
        print(f"{found[0]['name']} {found[0]['rotate']}" if found else "")
    else:
        seen = look()
        if "--json" in sys.argv:
            print(json.dumps({**seen, "lines": report(seen)}, ensure_ascii=False))
        else:
            for label, text in report(seen):
                print(f"{label + ':':11}{text}")
            for n in seen["notes"]:
                print("*", n)
