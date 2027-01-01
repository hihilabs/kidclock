"""The parents' app: one phone page that shows every kid clock in the house at a glance.

/parents works on any clock, but it's meant for the home server's address (or a name like
kidclock.example.com pointed at it). It shows one card per kid, and for each one which device runs
that kid's screen (the home server, or the kid's own clock), whether it's answering, its version,
music, cartoons and sound. From the same page a parent sends messages and changes the everyday settings;
those go to the kid's own clock with the calls the parent page uses (through /api/link/<id>/ for a linked
clock). Each device has a button to its own page, since some settings (Plex, Wi-Fi, updates) only live there.

/api/admin/status is this clock's own part, kept cheap: no plex.tv calls, short timeouts, and the
answer is kept for a few seconds so a phone refreshing can't make the clock work hard.
/api/admin/family asks each linked clock for its /api/admin/status at the same time. An older
clock that doesn't know /api/admin/status still shows, with its name and version from /api/clock.
"""
import json
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import alarms
import links
import stories
import wake

# Filled in by server.py
load = me = version = cartoon_status = cartoon_used = player_url = lan_ip = None
STANDALONE = False
music_answering = None

CACHE = {"at": 0, "data": None}
FAMILY = {"at": 0, "data": None}
KEEP = 8  # seconds an answer is reused


def quick(url, timeout=1.5):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "kidclock/1"}), timeout=timeout) as r:
            return r.status, r.read(200_000)
    except Exception:
        return None, b""


def sound(kid, base):
    """Where a kid's music comes out, and how loud Plexamp is set. base is that Pi's address."""
    out = {"output": None, "volume": None}
    if not base:
        return out
    code, body = quick(base + ":8791/status")
    if code == 200:
        try:
            on = [d for d in json.loads(body).get("devices", []) if d.get("connected")]
            out["output"] = (on[0].get("name") or "Bluetooth speaker") if on else "Speaker plug or built-in"
        except ValueError:
            pass
    return out


def kid_row(key, k, sec):
    """One kid on this clock."""
    player = player_url(key) or ""
    base = player.rsplit(":", 1)[0] if player else ("http://127.0.0.1" if STANDALONE else "")
    if STANDALONE:
        music = {"set_up": bool(sec.get("plex_token")), "on": bool(k.get("player")),
                 "answering": bool(k.get("player")) and music_answering()}
    else:
        answering = bool(player) and quick(player + "/resources")[0] == 200
        music = {"set_up": bool(sec.get("plex_token")) and bool(player), "on": bool(player), "answering": answering}
    c = cartoon_status(key)
    today = datetime.now().strftime("%Y-%m-%d")
    return {"key": key, "name": k.get("name", key), "color": k.get("color"),
            "next_alarm": alarms.next_ring(k), "wake": next((w for w in wake.history(key, 1) if w["day"] == today), None),
            "music": music, "max_volume": k.get("max_volume", 70), "story": stories.today(key),
            "cartoons": {"on": c["enabled"], "from": c["from"], "until": c["until"], "minutes": c["minutes"],
                         "used": cartoon_used(key) // 60, "ok_now": c["ok"]},
            **sound(key, base)}


def here(host=""):
    """This clock's own part of the parents' app."""
    if CACHE["data"] and time.time() - CACHE["at"] < KEEP:
        return CACHE["data"]
    cfg, sec = load("config.json", {}), load("secrets.json", {})
    kids = list(cfg.get("kids", {}).items())
    with ThreadPoolExecutor(4) as ex:
        rows = list(ex.map(lambda kv: kid_row(kv[0], kv[1], sec), kids))
    # in Docker our own address isn't the home network's; sync.sh and .env know the real one
    ip = os.environ.get("KIDCLOCK_LAN") or (load("pi-hosts.json", {}).get("_lan") if os.path.exists("/.dockerenv") else lan_ip())
    ip = ip or ""
    data = {"id": links.my_id(), "name": me(), "role": "clock" if STANDALONE else "home",
            "version": version(), "address": f"http://{ip}:{links.PORT}" if ip else "",
            "plex": bool(sec.get("plex_token")), "time": datetime.now().strftime("%H:%M"), "kids": rows}
    CACHE.update(at=time.time(), data=data)
    return data


def wifi(url):
    """The clock's own home-network address, if that's what it says. We may know it by a Tailscale one."""
    m = re.fullmatch(r"http://([\d.]+):\d{2,5}", str(url or ""))
    return url if m and links.home(m[1]) and not m[1].startswith("100.") else ""


def other(row):
    """A linked clock's part, or what we can tell from outside if it's older or off."""
    try:
        code, d, _ = links.ask(row["url"] + "/api/admin/status", token=row["out"], timeout=4)
        if code == 200 and d.get("id"):
            return {**d, "online": True, "address": row["url"], "wifi": wifi(d.get("address"))}
    except Exception:
        code = None
    w = links.who(row["url"].split("//")[1].split(":")[0], timeout=3)
    if w:  # answering, but it doesn't know /api/admin/status yet
        code, d, _ = links.ask(row["url"] + "/api/clock", timeout=3)
        return {"id": row["id"], "name": w["name"], "role": "clock", "online": True, "old": True,
                "version": d.get("version", "") if code == 200 else "", "address": row["url"], "kids": []}
    threading.Thread(target=links.find_again, args=(row["id"],), daemon=True).start()  # new address?
    return {"id": row["id"], "name": row["name"], "role": "clock", "online": False, "address": row["url"], "kids": []}


def family(host=""):
    if FAMILY["data"] and time.time() - FAMILY["at"] < KEEP:
        return FAMILY["data"]
    rows = links.links()
    with ThreadPoolExecutor(max(1, min(6, len(rows) + 1))) as ex:
        mine = ex.submit(here, host)
        theirs = list(ex.map(other, rows))
    me_row = {**mine.result(), "online": True, "this": True}
    devices = sorted([me_row] + theirs, key=lambda d: (d.get("role") != "home", d.get("name", "").lower()))
    data = {"devices": devices}
    FAMILY.update(at=time.time(), data=data)
    return data


def handle_get(h, u):
    """Returns True if this module answered. The caller has already checked the parent PIN."""
    if u.path == "/api/admin/status":
        h.json(here(h.headers.get("Host") or ""))
    elif u.path == "/api/admin/family":
        h.json(family(h.headers.get("Host") or ""))
    else:
        return False
    return True
