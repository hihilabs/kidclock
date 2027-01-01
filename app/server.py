"""KidClock: serves the kiosk page, keeps chore check-offs, and pings parents via ntfy.

Stdlib only. State lives in /data as JSON:
  config.json  location, notify topic, per-kid settings
  chores.json  per-kid chore lists
  state.json   check-offs by date
"""
import json
import os
import random
import re
import threading
import hashlib
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import alarms
import grocery
import holidays
import library
import links
import music
import parents
import standalone
import stories
import wake

DATA = os.environ.get("KIDCLOCK_DATA", "/data")
WWW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "www")
PORT = int(os.environ.get("PORT", "8790"))
LOCK = threading.Lock()
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
# On a kid's Pi this server runs locally (pi/kidclock-server.service, env from kid.env: KID and
# KIDCLOCK_URL). The home server is then the hub: the Pi keeps working when the hub is busy or off,
# and syncs with it when it's back. On the hub neither is set.
PI_KID = os.environ.get("KID", "")
HUB = os.environ.get("KIDCLOCK_URL", "").rstrip("/") if PI_KID else ""
UA = {"User-Agent": "kidclock/1"}  # Discord 403s Python's default User-Agent


def load(name, default):
    try:
        with open(os.path.join(DATA, name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


PRIVATE = ("secrets.json", "links.json", "admin_tokens.json", "config.json")  # keys, sign-ins, the parent PIN


def save(name, obj):
    path = os.path.join(DATA, name)
    tmp = path + ".tmp"
    mode = 0o600 if name in PRIVATE else 0o644
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as f:
        os.fchmod(f.fileno(), mode)  # a leftover .tmp keeps its old mode otherwise
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def today():
    return datetime.now().strftime("%Y-%m-%d")


def due_today(chore):
    """days: daily, weekdays, weekends, or any day names ("mon,fri", "Mon & Fri", "Tuesday and Thursday")."""
    days = (chore.get("days") or "daily").lower()
    wd = DAYS[datetime.now().weekday()]
    if "weekday" in days and wd in DAYS[:5] or "weekend" in days and wd in DAYS[5:]:
        return True
    named = re.findall(r"\b(mon|tue|wed|thu|fri|sat|sun)", days)
    if named:
        return wd in named
    return "weekday" not in days and "weekend" not in days


def notifies():
    """Does this clock have notifications of its own (ntfy or Discord)?"""
    return bool(load("config.json", {}).get("ntfy_topic") or load("secrets.json", {}).get("discord_webhook"))


NEWS_LOCK = threading.Lock()  # not LOCK: notify() is often called while that one is held


def add_news(title, message, tags):
    """Keep it for the parents' app (/parents), which needs no Discord or ntfy. Not what the app shows
    anyway (read notes, chores so far) or a test."""
    if tags in ("heart", "clipboard", "bell"):
        return
    with NEWS_LOCK:
        rows = load("news.json", [])
        rows.append({"id": os.urandom(4).hex(), "at": datetime.now().isoformat(timespec="seconds"), "title": title, "text": message, "tags": tags})
        save("news.json", rows[-60:])


def notify(title, message, tags="white_check_mark", pi=False, keep=True):
    """ntfy push plus the family Discord channel (webhook in secrets.json). On a Pi only events
    the Pi owns are sent (pi=True: chores done, kid messages); the hub sends the rest."""
    if HUB and not pi:
        return
    if keep:  # a linked clock's news stays on that clock
        add_news(title, message, tags)
    if not notifies() and links.talker():  # none set up here, but a linked clock has them
        threading.Thread(target=links.say, args=(title, message, tags), daemon=True).start()
        return
    cfg = load("config.json", {})
    reqs = []
    if cfg.get("ntfy_topic"):
        reqs.append(("ntfy", urllib.request.Request(
            f"{cfg.get('ntfy_server', 'https://ntfy.sh')}/{cfg['ntfy_topic']}", data=message.encode(), method="POST",
            headers={"Title": title.encode("utf-8").decode("latin-1", "ignore"), "Tags": tags})))
    hook = load("secrets.json", {}).get("discord_webhook")
    if hook:
        reqs.append(("discord", urllib.request.Request(
            hook, data=json.dumps({"content": f"**{title}**\n{message}"[:1900]}).encode(), method="POST",
            headers={"Content-Type": "application/json", **UA})))
    def send():
        for what, req in reqs:
            try:
                urllib.request.urlopen(req, timeout=10).read()
            except Exception as e:
                print(f"{what} failed:", e, flush=True)
    threading.Thread(target=send, daemon=True).start()


def refresh_photos():
    """Read each kid's shared Google Photos album (a live album that auto-adds their face works best)."""
    os.makedirs(os.path.join(DATA, "photos"), exist_ok=True)
    for kid, k in load("config.json", {}).get("kids", {}).items():
        if HUB and kid != PI_KID:
            continue
        url = k.get("photos_album")
        if not url:
            if os.path.exists(os.path.join(DATA, "photos", f"{kid}.json")):
                save(f"photos/{kid}.json", [])
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/130"})
            html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
            urls = list(dict.fromkeys(re.findall(r'\["(https://lh3\.googleusercontent\.com/pw/[^"]+)",\d+,\d+', html)))
            save(f"photos/{kid}.json", urls)  # an empty album (or a private link) clears the old list
            print(f"photos: {kid} {len(urls)}", flush=True)
        except Exception as e:
            print(f"photos: {kid} failed: {e}", flush=True)


def photo_loop():
    while True:
        refresh_photos()
        time.sleep(6 * 3600)


UPLOADS = os.path.join(DATA, "uploads")


def safe_kid(kid):
    return kid if kid in load("config.json", {}).get("kids", {}) else None


def uploads_for(kid):
    d = os.path.join(UPLOADS, kid)
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")))


# ---------- music: Plex playlists shared to each kid, played on their Pi's Plexamp ----------
# The Plex token lives in data/secrets.json (git-ignored) and never reaches the page.
PLEX_HEADERS = {"Accept": "application/json", "X-Plex-Client-Identifier": "kidclock-hub", "X-Plex-Product": "KidClock"}
PLAYLISTS = {}     # kid -> [{id, title, count, art}]
TRACKS = {}        # ratingKey -> {title, artist, art}
KID_TOKENS = {}    # kid -> (plex.tv token, fetched_at)
CMD = iter(range(1, 10**9))


def plex(path, token=None, method="GET"):
    sec = load("secrets.json", {})
    url = path if path.startswith("http") else sec["plex_url"] + path
    req = urllib.request.Request(url, method=method, headers={**PLEX_HEADERS, "X-Plex-Token": token or sec["plex_token"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read()
    return json.loads(body) if body else {}


def kid_token(kid):
    """The kid's own plex.tv token (Plex Home switch), cached for 6 hours."""
    tok, at = KID_TOKENS.get(kid, (None, 0))
    if tok and time.time() - at < 6 * 3600:
        return tok
    k = load("config.json", {}).get("kids", {}).get(kid, {})
    name = (k.get("plex_user") or k.get("name", kid)).lower()  # a standalone clock can pick the profile
    for u in plex("https://plex.tv/api/v2/home/users")["users"]:
        if u["title"].lower() == name:
            tok = plex(f"https://plex.tv/api/v2/home/users/{u['uuid']}/switch", method="POST")["authToken"]
            KID_TOKENS[kid] = (tok, time.time())
            return tok
    return None


def art_url(path, size=300):
    return f"/api/art?{urllib.parse.urlencode({'p': path, 's': size})}" if path else None


def refresh_playlists():
    if not load("secrets.json", {}).get("plex_token"):
        return
    mid = load("secrets.json", {})["plex_machine_id"]
    for kid in load("config.json", {}).get("kids", {}):
        if HUB and kid != PI_KID:
            continue
        try:
            tok = kid_token(kid)
            if not tok:
                continue
            shared = plex("https://plex.tv/api/v2/shared_sources/received", tok)
            ids = []
            for src in shared if isinstance(shared, list) else shared.get("data", []):
                for it in src.get("sharedItems", []):
                    if it.get("type") == "playlist" and it.get("status") == "accepted" and mid in it.get("uri", ""):
                        ids.append(it["uri"].rsplit("/", 1)[1])
            items = []
            for pid in dict.fromkeys(ids):
                m = plex(f"/playlists/{pid}")["MediaContainer"]["Metadata"][0]
                items.append({"id": pid, "title": m["title"].split(": ", 1)[-1], "count": m.get("leafCount"),
                              "art": art_url(m.get("composite") or m.get("thumb"))})
            PLAYLISTS[kid] = items
            print(f"playlists: {kid} {[i['title'] for i in items]}", flush=True)
        except Exception as e:
            print(f"playlists: {kid} failed: {e}", flush=True)


def plex_changed():
    """Plex sign-in, profile or player changed on a standalone clock: forget cached tokens and look again."""
    KID_TOKENS.clear()
    SERVER_TOKENS.clear()
    SHOW_CACHE.clear()
    threading.Thread(target=refresh_playlists, daemon=True).start()


def playlist_loop():
    while True:
        refresh_playlists()
        time.sleep(600)


def player_url(kid):
    """Plexamp address for a kid. Names like kid-pi.local can't be resolved inside the
    container (no mDNS), so sync.sh writes their current IPs to data/pi-hosts.json."""
    if HUB and kid == PI_KID:
        return "http://127.0.0.1:32500"
    base = load("config.json", {}).get("kids", {}).get(kid, {}).get("player")
    if base:
        for name, ip in load("pi-hosts.json", {}).items():
            base = base.replace(f"//{name}:", f"//{ip}:")
    return base


def bt(kid, path, body=None):
    """Relay to the Bluetooth helper on the kid's Pi (pi/btagent.py, port 8791)."""
    # a standalone clock has no Plexamp address, and its helper is right here
    base = "http://127.0.0.1:8791" if standalone.STANDALONE else (player_url(kid) or "").rsplit(":", 1)[0] + ":8791"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())


def plexamp(kid, path, **params):
    base = player_url(kid)
    params.update({"type": "music", "commandID": next(CMD), "X-Plex-Client-Identifier": f"kidclock-{kid}"})
    with urllib.request.urlopen(f"{base}{path}?{urllib.parse.urlencode(params)}", timeout=8) as r:
        return r.read().decode()


def play_playlist(kid, pid, shuffle=True):
    if pid not in [p["id"] for p in PLAYLISTS.get(kid, [])]:
        raise ValueError("not one of this kid's playlists")
    sec = load("secrets.json", {})
    pq = plex(f"/playQueues?type=audio&playlistID={pid}&shuffle={int(shuffle)}&continuous=0", method="POST")["MediaContainer"]
    host = urllib.parse.urlparse(sec["plex_url"])
    plexamp(kid, "/player/playback/playMedia", key=pq["Metadata"][0]["key"],
            containerKey=f"/playQueues/{pq['playQueueID']}?own=1&window=200", offset=0,
            machineIdentifier=sec["plex_machine_id"], providerIdentifier="com.plexapp.plugins.library",
            protocol=host.scheme, address=sec.get("plex_public_host") or host.hostname,
            port=host.port or 32400, token=sec["plex_token"])


def now_playing(kid):
    xml = plexamp(kid, "/player/timeline/poll", wait=0)
    tl = re.search(r'<Timeline[^>]*type="music"[^>]*>', xml)
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', tl.group(0))) if tl else {}
    out = {"state": attrs.get("state", "stopped"), "time": int(attrs.get("time") or 0),
           "duration": int(attrs.get("duration") or 0), "volume": int(attrs.get("volume") or 0)}
    rk = attrs.get("ratingKey")
    if rk and load("secrets.json", {}).get("plex_token"):
        if rk not in TRACKS:
            try:
                m = plex(f"/library/metadata/{rk}")["MediaContainer"]["Metadata"][0]
                TRACKS[rk] = {"title": m.get("title"), "artist": m.get("originalTitle") or m.get("grandparentTitle"),
                              "art": art_url(m.get("parentThumb") or m.get("thumb"), 160)}
            except Exception:
                TRACKS[rk] = {}
        out.update(TRACKS[rk])
    return out


def art(path, size):
    """Resized Plex artwork, cached on disk so the token stays server-side."""
    if not path.startswith(("/library/", "/playlists/")):
        return None
    size = max(64, min(int(size or 300), 600))
    cache = os.path.join(DATA, "artcache")
    os.makedirs(cache, exist_ok=True)
    f = os.path.join(cache, hashlib.sha1(f"{path}@{size}".encode()).hexdigest() + ".jpg")
    if not os.path.exists(f):
        q = urllib.parse.urlencode({"width": size, "height": size, "minSize": 1, "upscale": 1, "url": path})
        sec = load("secrets.json", {})
        req = urllib.request.Request(f"{sec['plex_url']}/photo/:/transcode?{q}", headers={"X-Plex-Token": sec["plex_token"]})
        with urllib.request.urlopen(req, timeout=20) as r, open(f + ".tmp", "wb") as out:
            out.write(r.read())
        os.replace(f + ".tmp", f)
    with open(f, "rb") as fh:
        return fh.read()


# ---------- touch calibration: 4 taps on the kiosk -> libinput calibration matrix (applied by sync.sh) ----------
CAL_REQUESTS = {}  # kid -> time requested from the parent page


def fit_affine(points):
    """Least-squares x' = a x + b y + c, y' = d x + e y + f from [{t: [x, y], o: [x, y]}]."""
    def solve(rows, rhs):
        n = [[sum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
        v = [sum(r[i] * y for r, y in zip(rows, rhs)) for i in range(3)]
        for c in range(3):  # Gaussian elimination with partial pivoting
            piv = max(range(c, 3), key=lambda r: abs(n[r][c]))
            n[c], n[piv], v[c], v[piv] = n[piv], n[c], v[piv], v[c]
            for r in range(3):
                if r != c and n[c][c]:
                    f = n[r][c] / n[c][c]
                    n[r] = [a - f * b for a, b in zip(n[r], n[c])]
                    v[r] -= f * v[c]
        return [v[i] / n[i][i] for i in range(3)]
    rows = [[p["o"][0], p["o"][1], 1.0] for p in points]
    return solve(rows, [p["t"][0] for p in points]) + solve(rows, [p["t"][1] for p in points])


def compose(a, b):
    """a after b, both as 6-number affine matrices."""
    A = [a[0:3], a[3:6], [0, 0, 1]]
    B = [b[0:3], b[3:6], [0, 0, 1]]
    m = [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(2)]
    return m[0] + m[1]


def save_calibration(kid, points):
    if len(points) < 3:
        raise ValueError("need at least 3 taps")
    fix = fit_affine(points)
    old = load(f"calibration/{kid}.json", {}).get("matrix", [1, 0, 0, 0, 1, 0])
    new = [round(x, 4) for x in compose(fix, old)]
    os.makedirs(os.path.join(DATA, "calibration"), exist_ok=True)
    save(f"calibration/{kid}.json", {"matrix": new, "updated": datetime.now().isoformat(timespec="seconds")})
    CAL_REQUESTS.clear() if kid.startswith("_") else CAL_REQUESTS.pop(kid, None)
    return new


# ---------- rewards: streaks, weekly stickers, pet, levels, allowance ----------
PET_STAGES = ["🥚", "🐣", "🐥", "🐦", "🦚"]


def stats(kid):
    state = load("state.json", {})
    now = datetime.now()
    done_day = lambda d: kid in state.get(d.strftime("%Y-%m-%d"), {}).get("_notified", [])
    streak, d = 0, now
    if not done_day(d):  # today still in progress: count from yesterday
        d -= timedelta(days=1)
    while done_day(d):
        streak += 1
        d -= timedelta(days=1)
    monday = now - timedelta(days=now.weekday())
    week = []
    for i in range(7):
        day = monday + timedelta(days=i)
        week.append({"day": day.strftime("%a")[0], "done": done_day(day), "today": i == now.weekday(),
                     "future": i > now.weekday()})
    last14 = sum(done_day(now - timedelta(days=i)) for i in range(14))
    total = sum(1 for v in state.values() if kid in v.get("_notified", []))
    values = {c["id"]: c.get("value", 0) for c in load("chores.json", {}).get(kid, [])}
    allowance = 0.0
    for i in range(now.weekday() + 1):
        for cid in state.get((monday + timedelta(days=i)).strftime("%Y-%m-%d"), {}).get(kid, {}):
            allowance += values.get(cid, 0)
    stage = 0 if last14 == 0 else 1 if last14 <= 2 else 2 if last14 <= 5 else 3 if last14 <= 9 else 4
    return {"streak": streak, "week": week, "level": 1 + total // 5, "to_next": 5 - total % 5,
            "pet": PET_STAGES[stage], "pet_stage": stage, "allowance": round(allowance, 2),
            "has_values": any(values.values())}


# ---------- notes from parents (pop up until read) and messages from kids ----------
LAST_KID_MSG = {}


def notes_for(kid):
    today_ = today()
    out = []
    for n in load("notes.json", []):
        if n["to"] not in (kid, "all"):
            continue
        read = n.get("read", {}).get(kid)
        if not read or read.startswith(today_):
            out.append({**n, "unread": not read})
    return out[-10:]


def add_note(to, text, sender, emoji):
    with LOCK:
        notes = load("notes.json", [])
        notes.append({"id": os.urandom(4).hex(), "to": to, "text": text[:200], "from": sender[:30],
                      "emoji": emoji or "💌", "at": datetime.now().isoformat(timespec="seconds"), "read": {}})
        save("notes.json", notes[-100:])


def mark_note_read(kid, nid):
    cfg = load("config.json", {})
    name = cfg.get("kids", {}).get(kid, {}).get("name", kid.title())
    with LOCK:
        notes = load("notes.json", [])
        for n in notes:
            if n["id"] == nid and not n.get("read", {}).get(kid):
                n.setdefault("read", {})[kid] = datetime.now().isoformat(timespec="seconds")
                notify(f"{name} read your note", f"{n['emoji']} {n['text']}", "heart")
        save("notes.json", notes)


# ---------- quote of the day, countdowns, calendar, NASA picture ----------
def quote_for(kid):
    qs = load("quotes.json", {}).get(kid, [])
    if not qs:
        return None
    q = qs[datetime.now().timetuple().tm_yday % len(qs)]
    text, _, who = q.partition(" — ")
    return {"text": text.strip(), "who": who.strip()}


def countdowns_for(kid):
    out = []
    for c in load("config.json", {}).get("countdowns", []):
        if c.get("kids") and kid not in c["kids"]:
            continue
        try:
            days = (datetime.strptime(c["date"], "%Y-%m-%d").date() - datetime.now().date()).days
        except (KeyError, ValueError):
            continue
        if 0 <= days <= 120:
            out.append({**c, "sleeps": days})
    return sorted(out, key=lambda c: c["sleeps"])


CALENDAR = {"events": [], "at": 0}


def ics_events(text):
    """Minimal iCalendar reader: one-off events plus DAILY/WEEKLY/MONTHLY/YEARLY repeats, next 2 days."""
    from zoneinfo import ZoneInfo
    text = re.sub(r"\r?\n[ \t]", "", text)
    start_d = datetime.now().date()
    window = [start_d, start_d + timedelta(days=1)]
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        props = {}
        for line in block.strip().splitlines():
            key, _, val = line.partition(":")
            name, *params = key.split(";")
            props.setdefault(name.upper(), (dict(p.split("=", 1) for p in params if "=" in p), val.strip()))
        if "DTSTART" not in props or props.get("STATUS", ({}, ""))[1] == "CANCELLED":
            continue
        p, v = props["DTSTART"]
        allday = p.get("VALUE") == "DATE" or len(v) == 8
        if allday:
            first = datetime.strptime(v[:8], "%Y%m%d")
        else:
            first = datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
            if v.endswith("Z"):
                first = first.replace(tzinfo=ZoneInfo("UTC")).astimezone().replace(tzinfo=None)
            elif p.get("TZID"):
                try:
                    first = first.replace(tzinfo=ZoneInfo(p["TZID"])).astimezone().replace(tzinfo=None)
                except Exception:
                    pass
        title = props.get("SUMMARY", ({}, "Event"))[1].replace("\\,", ",").replace("\\;", ";")
        rule = dict(x.split("=", 1) for x in props.get("RRULE", ({}, ""))[1].split(";") if "=" in x)
        for day in window:
            hit = first.date() == day
            if rule and not hit and first.date() < day:
                freq, step = rule.get("FREQ"), int(rule.get("INTERVAL", 1))
                if "UNTIL" in rule and datetime.strptime(rule["UNTIL"][:8], "%Y%m%d").date() < day:
                    continue
                delta = (day - first.date()).days
                if freq == "DAILY":
                    hit = delta % step == 0
                elif freq == "WEEKLY":
                    byday = rule.get("BYDAY", first.strftime("%a")[:2].upper()).split(",")
                    hit = day.strftime("%a")[:2].upper() in byday and (delta // 7) % step == 0
                elif freq == "MONTHLY":
                    hit = day.day == first.day
                elif freq == "YEARLY":
                    hit = (day.month, day.day) == (first.month, first.day)
                if hit and "COUNT" in rule and freq == "DAILY" and delta // step >= int(rule["COUNT"]):
                    hit = False
            if hit:
                out.append({"day": "today" if day == start_d else "tomorrow", "title": title, "allday": allday,
                            "time": "" if allday else first.strftime("%-I:%M %p"), "sort": "" if allday else first.strftime("%H%M")})
    return sorted(out, key=lambda e: (e["day"] != "today", e["sort"]))


def calendar_events():
    url = load("config.json", {}).get("calendar_ics")
    if not url:
        return []
    if time.time() - CALENDAR["at"] > 1800:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "KidClock"})
            CALENDAR["events"] = ics_events(urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore"))
        except Exception as e:
            print("calendar failed:", e, flush=True)
        CALENDAR["at"] = time.time()
    return CALENDAR["events"]


NASA_TRIED = {"at": 0}


def nasa_picture():
    cached = load("nasa.json", {})
    if cached.get("date") == today() or time.time() - NASA_TRIED["at"] < 1800:
        return cached
    NASA_TRIED["at"] = time.time()
    try:
        d = json.load(urllib.request.urlopen("https://api.nasa.gov/planetary/apod?api_key=DEMO_KEY", timeout=20))
        if d.get("media_type") == "image":
            cached = {"date": today(), "title": d.get("title"), "url": d.get("url")}
            save("nasa.json", cached)
    except Exception as e:
        print("nasa failed:", e, flush=True)
    return cached


# ---------- cartoon mode: animated shows and films, played as the kid (the shelf is app/library.py) ----------
# Episodes play under the kid's own Plex profile, so their restrictions apply and their watched
# marks and progress land in their history. Plex turns each file into 720p H.264 HLS on the hub,
# and the Pi gets it through /api/cartoons/hls/<kid>/..., so the page never sees a Plex token.
SERVER_TOKENS = {}   # kid -> (Plex server token for the kid's profile, fetched_at)
SHOW_CACHE = {}      # kid -> (fetched_at, {"show": [...], "movie": [...]}) from library.animated
HOLIDAY_CACHE = {}   # kid -> (fetched_at, holiday key, [today's holiday episodes and films])


def kid_server_token(kid):
    tok, at = SERVER_TOKENS.get(kid, (None, 0))
    if tok and time.time() - at < 6 * 3600:
        return tok
    mid = load("secrets.json", {})["plex_machine_id"]
    for r in plex("https://plex.tv/api/v2/resources", kid_token(kid)):
        if r.get("clientIdentifier") == mid:
            SERVER_TOKENS[kid] = (r["accessToken"], time.time())
            return r["accessToken"]
    raise RuntimeError("this kid's Plex profile can't see the server")


def cartoon_settings(kid):
    c = load("config.json", {}).get("kids", {}).get(kid, {}).get("cartoons", {})
    return {"enabled": c.get("enabled", True), "from": c.get("from", "07:00"),
            "until": c.get("until", "19:30"), "minutes": int(c.get("minutes", 60))}


def cartoon_used(kid):
    """Seconds of cartoons watched today."""
    return load("state.json", {}).get(today(), {}).get("_cartoons", {}).get(kid, 0)


def cartoon_status(kid):
    s = cartoon_settings(kid)
    now = datetime.now().strftime("%H:%M")
    left = max(0, s["minutes"] * 60 - cartoon_used(kid))
    reason = ("off" if not s["enabled"] else "hours" if not (s["from"] <= now < s["until"])
              else "limit" if left <= 0 else None)
    return {**s, "ok": reason is None, "reason": reason, "seconds_left": left}


def animated(kid, tok):
    """Everything animated the kid's profile can see, before the parent's list (library.allowed)."""
    at, found = SHOW_CACHE.get(kid, (0, None))
    if found is None or time.time() - at > 600:
        found = library.animated(tok)
        SHOW_CACHE[kid] = (time.time(), found)
    return found


def fav_name(kid):
    return f"{load('config.json', {}).get('kids', {}).get(kid, {}).get('name', kid.title())}'s Favorites"


def fav_playlist(kid, tok):
    for p in plex("/playlists?playlistType=video", tok)["MediaContainer"].get("Metadata", []):
        if p["title"] == fav_name(kid):
            return p["ratingKey"]
    return None


def fav_items(kid, tok):
    pid = fav_playlist(kid, tok)
    return plex(f"/playlists/{pid}/items", tok)["MediaContainer"].get("Metadata", []) if pid else []


def item_uri(rk):
    return f"server://{load('secrets.json', {})['plex_machine_id']}/com.plexapp.plugins.library/library/metadata/{rk}"


def toggle_favorite(kid, rk):
    """Add the episode to (or take it off) the kid's own Favorites playlist. Returns the new state."""
    tok = kid_server_token(kid)
    pid = fav_playlist(kid, tok)
    if not pid:
        q = urllib.parse.urlencode({"type": "video", "title": fav_name(kid), "smart": 0, "uri": item_uri(rk)})
        plex(f"/playlists?{q}", tok, "POST")
        return True
    hit = [i for i in fav_items(kid, tok) if i["ratingKey"] == rk]
    if hit:
        plex(f"/playlists/{pid}/items/{hit[0]['playlistItemID']}", tok, "DELETE")
        return False
    plex(f"/playlists/{pid}/items?{urllib.parse.urlencode({'uri': item_uri(rk)})}", tok, "PUT")
    return True


def holiday_cartoons(kid, tok):
    """On a holiday (app/holidays.py): the episodes and films about it that this kid may watch."""
    h = holidays.today(load("config.json", {}).get("kids", {}).get(kid, {}))
    if not h:
        return []
    at, key, items = HOLIDAY_CACHE.get(kid, (0, None, None))
    if key != h["key"] or time.time() - at > 600:
        items = holidays.cartoons(plex, tok, library.allowed(kid, animated(kid, tok))["show"], library.hidden(kid), h["words"])
        HOLIDAY_CACHE[kid] = (time.time(), h["key"], items)
    hidden = library.hidden(kid) | library.nope(kid)  # applies straight away, cache or not
    return [m for m in items if m.get("grandparentTitle", m.get("title", "")).lower() not in hidden
            and (m.get("type") != "movie" or library.films_on(kid))]


def kid_favorites(kid, tok):
    """Their starred episodes, without the ones a parent has hidden since."""
    shows = {m["ratingKey"] for m in library.allowed(kid, animated(kid, tok))["show"]}
    films = {m["ratingKey"] for m in library.allowed(kid, animated(kid, tok))["movie"]}
    return [i for i in fav_items(kid, tok) if i.get("grandparentRatingKey") in shows or i["ratingKey"] in films]


def next_cartoon(kid):
    """"Surprise me": on a holiday, something about the holiday. Otherwise an unwatched episode of a
    random show, and about one time in three a favorite; when everything is watched, a random favorite."""
    tok = kid_server_token(kid)
    try:
        themed = holiday_cartoons(kid, tok)
    except Exception as e:  # the holiday is a treat: never let it stop the cartoons
        print("holiday cartoons:", e, flush=True)
        themed = []
    if themed:
        return holidays.pick(kid, themed), False
    favs = kid_favorites(kid, tok)
    if random.randrange(library.FAVORITE_TURNS) == 0:
        fav = library.favorite(kid, favs, tok)
        if fav:
            return fav, False
    ep = library.surprise(kid, animated(kid, tok), tok)
    if ep:
        return ep, False
    return (random.choice(favs), True) if favs else (None, False)


def cartoon_payload(kid, rk="", after=""):
    """What plays now: what they tapped (rk), the episode after the last one (after), or a surprise."""
    tok, fallback = kid_server_token(kid), False
    if rk or after:
        ep = (library.chosen if rk else library.following)(kid, rk or after, animated(kid, tok), tok)
    else:
        ep, fallback = next_cartoon(kid)
    if not ep:
        return {"ok": False, "reason": "gone" if rk else "end" if after else "empty"}
    session = os.urandom(8).hex()
    q = urllib.parse.urlencode({
        "path": f"/library/metadata/{ep['ratingKey']}", "mediaIndex": 0, "partIndex": 0, "protocol": "hls",
        "fastSeek": 1, "directPlay": 0, "directStream": 1, "videoResolution": "1280x720",
        "maxVideoBitrate": 3000, "videoQuality": 100, "subtitles": "none",
        "offset": int(ep.get("viewOffset", 0)) // 1000,
        "session": session, "X-Plex-Session-Identifier": session, "X-Plex-Client-Identifier": f"kidclock-{kid}",
        "X-Plex-Product": "KidClock", "X-Plex-Platform": "Chrome"})
    favs = {i["ratingKey"] for i in fav_items(kid, tok)}
    film = ep.get("type") == "movie"  # its own title goes where the show's would
    return {"ok": True, "rk": ep["ratingKey"], "show": ep.get("title", "") if film else ep.get("grandparentTitle", ""),
            "title": "" if film else ep.get("title", ""),
            "season": ep.get("parentIndex"), "episode": ep.get("index"), "duration": ep.get("duration", 0),
            "offset": int(ep.get("viewOffset", 0)), "fav": ep["ratingKey"] in favs, "fallback": fallback,
            "session": session, "url": f"/api/cartoons/hls/{kid}/start.m3u8?{q}",
            "seconds_left": cartoon_status(kid)["seconds_left"]}


def cartoon_shelf(kid, what, q, st):
    """The screens behind 📺 (app/www/cartoons.js). Only asked for while cartoons are allowed."""
    if what == "next":
        return cartoon_payload(kid, q.get("rk", ""), q.get("after", ""))
    tok = kid_server_token(kid)
    if what == "library":
        return {**st, **library.shelf(kid, animated(kid, tok))}
    if what == "favorites":
        return {"ok": True, "episodes": [
            {"rk": i["ratingKey"], "show": i.get("grandparentTitle", ""), "title": i.get("title", ""),
             "art": art_url(i.get("thumb"), 200), "minutes": round(i.get("duration", 0) / 60000)}
            for i in kid_favorites(kid, tok)]}
    show = next((m for m in library.allowed(kid, animated(kid, tok))["show"] if m["ratingKey"] == q.get("rk")), None)
    return library.show_page(kid, show, q.get("season"), tok) if show else {"ok": False, "reason": "gone"}


def cartoon_progress(kid, rk, ms, duration, state, played):
    """Count watched time against today's limit and tell Plex, as the kid, how far they got."""
    with LOCK:
        st = load("state.json", {})
        day = st.setdefault(today(), {}).setdefault("_cartoons", {})
        day[kid] = day.get(kid, 0) + max(0, min(int(played), 60))
        save("state.json", st)
    tok = kid_server_token(kid)
    q = urllib.parse.urlencode({"ratingKey": rk, "key": f"/library/metadata/{rk}", "state": state,
                                "time": int(ms), "duration": int(duration)})
    try:
        plex(f"/:/timeline?{q}", tok)
        if duration and ms >= 0.9 * duration:
            plex(f"/:/scrobble?key={rk}&identifier=com.plexapp.plugins.library", tok)
            SHOW_CACHE.pop(kid, None)
            HOLIDAY_CACHE.pop(kid, None)
    except Exception as e:
        print("cartoon progress:", e, flush=True)
    return cartoon_status(kid)


def chores_for(kid):
    chores = [c for c in load("chores.json", {}).get(kid, []) if due_today(c)]
    done = load("state.json", {}).get(today(), {}).get(kid, {})
    return [{**c, "done": c["id"] in done, "done_at": done.get(c["id"])} for c in chores]


def toggle(kid, chore_id):
    cfg = load("config.json", {})
    name = cfg.get("kids", {}).get(kid, {}).get("name", kid.title())
    with LOCK:
        state = load("state.json", {})
        day = state.setdefault(today(), {})
        kid_done = day.setdefault(kid, {})
        if chore_id in kid_done:
            del kid_done[chore_id]
        else:
            kid_done[chore_id] = datetime.now().strftime("%H:%M")
        flags = day.setdefault("_notified", [])
        items = [c for c in load("chores.json", {}).get(kid, []) if due_today(c)]
        all_done = items and all(c["id"] in kid_done for c in items)
        if all_done and kid not in flags:
            flags.append(kid)
            notify(f"{name} finished chores!",
                   f"{name} checked off all {len(items)} chores for today. 🎉", "tada", pi=True)
            SYNC_NOW.set()
        # keep a month of history
        cutoff = (datetime.now() - timedelta(days=31)).strftime("%Y-%m-%d")
        for d in [d for d in state if d < cutoff]:
            del state[d]
        save("state.json", state)
    return chores_for(kid)


def parse_chore_text(text):
    """One chore per line: `icon | label | days` (days optional)."""
    out = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if not parts or not any(parts):
            continue
        if len(parts) == 1:
            parts = ["⭐", parts[0]]
        icon, label = parts[0] or "⭐", parts[1]
        days = parts[2] if len(parts) > 2 and parts[2] else "daily"
        try:
            value = round(float(parts[3].replace("$", "")), 2) if len(parts) > 3 and parts[3] else 0
        except ValueError:
            value = 0
        cid = "".join(ch for ch in label.lower() if ch.isalnum())[:24] or f"c{len(out)}"
        out.append({"id": cid, "icon": icon, "label": label, "days": days, **({"value": value} if value else {})})
    return out


# ---------- hub <-> Pi sync ----------
# The Pi owns its kid's check-offs and cartoon minutes and pushes them; the hub owns everything a
# parent edits (config, chores, quotes, notes) and the shared grocery list, and the Pi pulls those.
# Posts meant for the hub wait in data/outbox.json while it's unreachable.
SYNC_NOW = threading.Event()
RELAY_CACHE = {}  # path -> last good hub answer, served while the hub is away
HUB_UP = {"ok": False, "at": 0}
RELAY_GETS = ("/api/grocery", "/api/calibrate", "/api/photos", "/api/admin/photos", "/api/admin", "/admin")
FORWARD_POSTS = ("/api/grocery/add", "/api/grocery/remove", "/api/admin/grocery", "/api/calibration",
                 "/api/admin/calibrate")                   # the hub handles these
BOTH_POSTS = ("/api/admin/settings", "/api/admin/alarms", "/api/notes/read")    # handled here and passed on to the hub
QUEUE_POSTS = ("/api/grocery/add", "/api/grocery/remove", "/api/admin/settings", "/api/admin/alarms", "/api/notes/read")
PULLED = ("config.json", "chores.json", "quotes.json", "notes.json")


def hub_key():
    """Shows the home server this is one of its own Pis (sync.sh shares the key)."""
    k = load("secrets.json", {}).get("sync_key")
    return {"X-Kidclock-Key": k} if k else {}


def hub_call(path, body=None, timeout=6):
    req = urllib.request.Request(HUB + path, data=json.dumps(body).encode() if body is not None else None,
                                 method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json", **hub_key(), **UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def queue_post(path, body):
    with LOCK:
        box = load("outbox.json", [])
        box.append({"path": path, "body": {**body, "queued": True}})
        save("outbox.json", box[-200:])


def kid_days(state, kid):
    """One kid's slice of state.json, the part a Pi owns."""
    out = {}
    for d, day in state.items():
        if not re.match(r"\d{4}-\d{2}-\d{2}$", d):
            continue
        out[d] = {"done": day.get(kid, {}), "notified": kid in day.get("_notified", []),
                  "cartoons": day.get("_cartoons", {}).get(kid, 0), "wake": day.get("_wake", {}).get(kid, {}),
                  "stories": day.get("_stories", {}).get(kid)}
    return out


def merge_kid_days(kid, days):
    """Hub side: take a Pi's word for its own kid. Never notifies (the Pi already did)."""
    with LOCK:
        state = load("state.json", {})
        for d, v in days.items():
            if not re.match(r"\d{4}-\d{2}-\d{2}$", d):
                continue
            day = state.setdefault(d, {})
            if v.get("done"):
                day[kid] = v["done"]
            else:
                day.pop(kid, None)
            flags = day.setdefault("_notified", [])
            if v.get("notified") and kid not in flags:
                flags.append(kid)
            elif not v.get("notified") and kid in flags:
                flags.remove(kid)
            if v.get("cartoons"):
                day.setdefault("_cartoons", {})[kid] = v["cartoons"]
            if isinstance(v.get("wake"), dict) and v["wake"]:
                day.setdefault("_wake", {})[kid] = v["wake"]
            if isinstance(v.get("stories"), dict):
                day.setdefault("_stories", {})[kid] = v["stories"]
        cutoff = (datetime.now() - timedelta(days=31)).strftime("%Y-%m-%d")
        for d in [d for d in state if d < cutoff]:
            del state[d]
        save("state.json", state)


def sync_once():
    """Pi side. Returns True when the hub answered."""
    with LOCK:
        box = load("outbox.json", [])
    sent = 0
    for item in box:
        try:
            hub_call(item["path"], item["body"])
        except Exception:
            break
        sent += 1
    if sent:
        with LOCK:
            save("outbox.json", load("outbox.json", [])[sent:])
    if sent < len(box):
        return False
    first = not os.path.exists(os.path.join(DATA, "state.json"))
    d = hub_call(f"/api/sync?kid={PI_KID}")
    with LOCK:
        for name in PULLED:
            if name in d:
                save(name, d[name])
        if first:  # a fresh Pi starts from what the hub knows about its kid, then owns it
            state = {}
            for day, v in d.get("days", {}).items():
                state[day] = {PI_KID: v.get("done", {}), "_notified": [PI_KID] if v.get("notified") else [],
                              "_cartoons": {PI_KID: v.get("cartoons", 0)}}
            save("state.json", state)
    hub_call("/api/sync/state", {"kid": PI_KID, "days": kid_days(load("state.json", {}), PI_KID)})
    return True


def sync_loop():
    while True:
        try:
            HUB_UP.update(ok=sync_once(), at=time.time())
        except Exception as e:
            if HUB_UP["ok"]:
                print("hub unreachable:", e, flush=True)
            HUB_UP.update(ok=False, at=time.time())
        SYNC_NOW.wait(60)
        SYNC_NOW.clear()


# ---------- evening chore summary (hub only), to ntfy and Discord ----------
def summary_text():
    """Today's chores, one line per kid. Kids on linked clocks that send their news through this one are
    in it too, from their own clock (not from what an old home server setup remembers about them)."""
    rows = []  # (name, settings, today's chores)
    elsewhere = {x["name"] for x in links.links()}
    for kid, k in load("config.json", {}).get("kids", {}).items():
        name = k.get("name", kid.title())
        if f"{name}'s clock" not in elsewhere:
            rows.append((name, k, chores_for(kid)))
    for row, d in links.linked_kids():
        if not d.get("discord_set") and not d.get("ntfy_topic") and d.get("standalone"):
            rows += [(k["name"], k.get("settings", {}), k.get("today", [])) for k in d.get("kids", {}).values()]
    lines = []
    for name, k, due in rows:
        if (k.get("features") or {}).get("chores") is False or not due:
            continue
        left = [c["label"] for c in due if not c["done"]]
        lines.append(f"✅ {name}: all {len(due)} done" if not left
                     else f"⬜ {name}: {len(due) - len(left)}/{len(due)}, still to do: {', '.join(left)}")
    return "\n".join(lines)


def summary_loop():
    while True:
        time.sleep(30)
        try:
            at = load("config.json", {}).get("summary_time", "19:30")
            if not at or datetime.now().strftime("%H:%M") != at:
                continue
            with LOCK:
                state = load("state.json", {})
                day = state.setdefault(today(), {})
                if day.get("_summary"):
                    continue
                day["_summary"] = True
                save("state.json", state)
            if not notifies() and links.talker():
                continue  # the linked clock that sends our news puts our kids in its own summary
            text = summary_text()
            if text:
                notify("Chores today", text, "clipboard")
        except Exception as e:
            print("summary failed:", e, flush=True)


def my_name():
    """What this clock is called when another one finds it."""
    if not standalone.STANDALONE:
        return "Home server"
    k = standalone.first_kid()
    name = load("config.json", {}).get("kids", {}).get(k, {}).get("name", "") if k else ""
    return f"{name}'s clock" if name else "New clock"


def version():
    try:
        with open(os.path.join(WWW, "version.txt")) as f:
            return f.read().strip()[:20]
    except OSError:
        return ""


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=WWW, **kw)

    def log_message(self, fmt, *args):
        if not self.path.startswith(("/api/chores?", "/api/player/", "/api/photos", "/photos/", "/api/music/now", "/api/art", "/api/calibrate?", "/api/extras", "/api/config", "/api/bt/", "/api/cartoons/hls/", "/api/cartoons/progress", "/api/grocery", "/api/sync", "/api/stories/", "/api/restart", "/version.txt", "/sw.js", "/api/clock")):
            super().log_message(fmt, *args)

    keep = "no-cache"

    def end_headers(self):
        self.send_header("Cache-Control", self.keep)
        super().end_headers()

    def json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        if not hasattr(self, "_raw"):
            self._raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        return json.loads(self._raw or b"{}")

    def relay(self, method, cache=False):
        """Pi side: pass this request to the hub. False if the hub didn't answer."""
        try:
            req = urllib.request.Request(HUB + self.path, method=method, headers={"Content-Type": "application/json", **hub_key(), **UA},
                                         data=self._raw if method == "POST" else None)
            with urllib.request.urlopen(req, timeout=4) as r:
                status, ctype, body = r.status, r.headers.get("Content-Type", "application/json"), r.read()
        except urllib.error.HTTPError as e:
            status, ctype, body = e.code, e.headers.get("Content-Type", "application/json"), e.read()
        except Exception:
            if cache and self.path in RELAY_CACHE:
                status, ctype, body = RELAY_CACHE[self.path]
            else:
                return False
        if cache and status == 200:
            RELAY_CACHE[self.path] = (status, ctype, body)
        if method == "POST" and status == 200 and self.path.startswith("/api/grocery/"):
            RELAY_CACHE["/api/grocery"] = (status, ctype, body)  # the answer is the fresh list
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/api/clock":  # who am I, for clocks looking for each other; no settings in it
            return self.json({"app": "kidclock", "id": links.my_id(), "name": my_name(), "version": version(),
                              "ready": standalone.configured() if standalone.STANDALONE else not HUB and standalone.guarded()})
        if HUB and u.path in ("/admin", "/parents") and not standalone.is_local(self):
            return standalone.redirect(self, f"{HUB}{u.path}")
        if standalone.handle_get(self, u, q):
            return
        if music.handle_get(self, u, q, self.json):
            return
        if stories.handle_get(self, u, q, self.json, lambda k: load("config.json", {}).get("kids", {}).get(k, {})):
            return
        if u.path.startswith("/api/link/"):
            return links.relay(self, "GET", self.path)
        if not HUB and parents.handle_get(self, u):
            return
        if u.path.startswith("/api/admin/links") and links.handle(self, "GET", u, q):
            return
        if HUB and (u.path in RELAY_GETS or u.path.startswith("/photos/")):
            if self.relay("GET", cache=u.path in ("/api/grocery", "/api/photos") or u.path.startswith("/photos/")):
                return
            if u.path in ("/admin", "/api/admin"):  # parent edits only count on the hub
                return self.json({"error": "The parent page lives on the home server, which isn't answering right now."}, 503)
        if u.path == "/api/sync" and not HUB:
            kid = safe_kid(q.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            return self.json({**{n: load(n, {} if n != "notes.json" else []) for n in PULLED},
                              "days": kid_days(load("state.json", {}), kid)})
        if u.path == "/api/config":
            cfg = load("config.json", {})
            kid = dict(cfg.get("kids", {}).get(q.get("kid", ""), {}))
            kid.update(stage_now=alarms.stage_of(kid), light=alarms.light(kid),
                       stories_ready=stories.ready(q.get("kid", "")) and stories.clean_settings(kid.get("stories"))["enabled"])
            return self.json({"lat": cfg.get("lat"), "lon": cfg.get("lon"), "kid": kid, "holiday": holidays.for_page(kid),
                              "can_message": notifies() or bool(links.talker()) or not HUB,  # at least in the parents' app
                              "can_push": notifies() or bool(links.talker()),
                              "admin_url": f"{HUB}/admin" if HUB else None, "local": bool(HUB),
                              "hub_ok": HUB_UP["ok"] if HUB else True, **standalone.config_extra(self)})
        if u.path == "/api/photos":
            kid = safe_kid(q.get("kid", ""))
            if not kid:
                return self.json([])
            local = [f"/photos/{kid}/{f}" for f in uploads_for(kid)]
            return self.json(local + load(f"photos/{kid}.json", []))
        if u.path == "/api/admin/hardware":
            kid = safe_kid(q.get("kid", ""))
            try:
                return self.json(bt(kid, "/hardware") if kid else {})
            except Exception:
                return self.json({"error": "That clock isn't answering."}, 502)
        if u.path == "/api/admin/cartoons":  # the parent's list of what may show up behind 📺
            kid = safe_kid(q.get("kid", ""))
            try:
                return self.json({"ok": True, "items": library.admin_list(kid, animated(kid, kid_server_token(kid)))})
            except Exception as e:
                return self.json({"ok": False, "error": str(e)}, 502)
        if u.path == "/api/admin/photos":
            kid = safe_kid(q.get("kid", ""))
            return self.json([f"/photos/{kid}/{f}" for f in uploads_for(kid)] if kid else [])
        if u.path.startswith("/photos/"):
            parts = u.path.split("/")
            if len(parts) == 4 and safe_kid(parts[2]) and parts[3] in uploads_for(parts[2]):
                path = os.path.join(UPLOADS, parts[2], parts[3])
                with open(path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            return self.json({"error": "not found"}, 404)
        if u.path == "/api/grocery":
            return self.json(grocery.listing(load("config.json", {})))
        if u.path == "/api/chores":
            return self.json(chores_for(q.get("kid", "")))
        if u.path == "/api/admin":
            cfg = load("config.json", {})
            chores = load("chores.json", {})
            state = load("state.json", {}).get(today(), {})
            kids = {}
            for k, v in cfg.get("kids", {}).items():
                kids[k] = {
                    "name": v.get("name", k),
                    "text": "\n".join(f"{c['icon']} | {c['label']} | {c.get('days', 'daily')}"
                                      + (f" | ${c['value']:.2f}" if c.get("value") else "")
                                      for c in chores.get(k, [])),
                    "today": chores_for(k),
                    "album_photos": len(load(f"photos/{k}.json", [])),
                    "settings": v,
                    "stage_now": alarms.stage_of(v),
                    "next_alarm": alarms.next_ring(v),
                    "wake": wake.history(k),
                    "music": bool(player_url(k)),
                    "playlists": [{"id": p["id"], "title": p["title"]} for p in PLAYLISTS.get(k, [])],
                    "abs": stories.admin_info(k, v),
                }
            cds = "\n".join(f"{c['date']} | {c.get('emoji', '')} | {c['label']}" + (f" | {','.join(c['kids'])}" if c.get("kids") else "")
                            for c in cfg.get("countdowns", []))
            for k in kids:
                kids[k]["quotes"] = "\n".join(load("quotes.json", {}).get(k, []))
                kids[k]["stats"] = stats(k)
                kids[k]["cartoon_minutes_today"] = cartoon_used(k) // 60
            return self.json({"via": (links.talker() or {}).get("name") if not notifies() else None, "standalone": standalone.STANDALONE, "pin": standalone.guarded(), "now": datetime.now().strftime("%Y-%m-%dT%H:%M"),
                              "plex": bool(load("secrets.json", {}).get("plex_token")),
                              "discord_set": bool(load("secrets.json", {}).get("discord_webhook")),
                              "summary_time": cfg.get("summary_time", "19:30"),
                              "kids": kids, "countdowns": cds, "calendar_ics": cfg.get("calendar_ics", ""),
                              "notes": load("notes.json", [])[-8:], "news": load("news.json", [])[-20:], "ntfy_topic": cfg.get("ntfy_topic"),
                              "ntfy_server": cfg.get("ntfy_server", "https://ntfy.sh")})
        if u.path == "/api/extras":
            kid = safe_kid(q.get("kid", ""))
            if not kid:
                return self.json({})
            k = load("config.json", {}).get("kids", {}).get(kid, {})
            out = {"stats": stats(kid), "notes": notes_for(kid), "quote": quote_for(kid),
                   "countdowns": countdowns_for(kid), "calendar": calendar_events()}
            if k.get("interest") == "nasa":
                out["nasa"] = nasa_picture()
            return self.json(out)
        if u.path == "/api/calibrate":
            at = CAL_REQUESTS.get(q.get("kid", ""), 0)
            return self.json({"requested": time.time() - at < 300})
        if u.path == "/api/cartoons/status":
            kid = safe_kid(q.get("kid", ""))
            return self.json(cartoon_status(kid) if kid else {"ok": False, "reason": "off"})
        if u.path in ("/api/cartoons/next", "/api/cartoons/library", "/api/cartoons/show", "/api/cartoons/favorites"):
            kid = safe_kid(q.get("kid", ""))
            st = cartoon_status(kid) if kid else {"ok": False, "reason": "off"}
            if not st["ok"]:
                return self.json(st)
            try:
                return self.json(cartoon_shelf(kid, u.path.rsplit("/", 1)[1], q, st))
            except Exception as e:
                print("cartoons:", e, flush=True)
                return self.json({"ok": False, "reason": "error", "error": str(e)})
        if u.path.startswith("/api/cartoons/hls/"):
            return self.cartoon_hls(u)
        if u.path.startswith("/api/bt/"):
            kid = safe_kid(u.path.split("/")[3])
            try:
                return self.json(bt(kid, "/status"))
            except Exception as e:
                return self.json({"error": str(e)}, 502)
        if u.path == "/api/music/playlists":
            return self.json(PLAYLISTS.get(q.get("kid", ""), []))
        if u.path == "/api/music/now":
            try:
                return self.json(now_playing(q.get("kid", "")))
            except Exception:
                return self.json({"state": "offline"})
        if u.path == "/api/art":
            try:
                body = art(q.get("p", ""), q.get("s"))
            except Exception:
                body = None
            if not body:
                return self.json({"error": "no art"}, 404)
            self.keep = "max-age=604800"  # Plex puts the picture's date in its path, so a new one is a new address
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path.startswith("/api/player/"):
            return self.player(u)
        if u.path == "/admin":
            self.path = "/admin.html"
        if u.path == "/parents":
            self.path = "/parents.html"
        return super().do_GET()

    def player(self, u):
        """Relay /api/player/<kid>/<plexamp path> to that kid's Plexamp headless."""
        _, _, _, kid, rest = u.path.split("/", 4)
        base = player_url(kid)
        if not base:
            return self.json({"error": "no player"}, 404)
        try:
            with urllib.request.urlopen(f"{base}/{rest}?{u.query}", timeout=5) as r:
                body = r.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:
            self.json({"error": str(e)}, 502)

    def cartoon_hls(self, u):
        """Relay Plex's HLS playlists and segments, adding the kid's token on the way."""
        _, _, _, _, kid, rest = u.path.split("/", 5)
        kid = safe_kid(kid)
        if not kid or ".." in rest:
            return self.json({"error": "bad request"}, 400)
        sec = load("secrets.json", {})
        sep = "&" if u.query else ""
        url = f"{sec['plex_url']}/video/:/transcode/universal/{rest}?{u.query}{sep}X-Plex-Token={kid_server_token(kid)}"
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                body, ctype = r.read(), r.headers.get("Content-Type", "application/octet-stream")
        except Exception as e:
            return self.json({"error": str(e)}, 502)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if standalone.needs_pin(u.path) and not standalone.is_parent(self):
            return self.json({"error": "pin"}, 401)
        if u.path.startswith("/api/link/"):
            return links.relay(self, "POST", self.path)
        if u.path == "/api/admin/photos/upload":
            kid = safe_kid(q.get("kid", ""))
            n = int(self.headers.get("Content-Length") or 0)
            if not kid or not 0 < n <= 15 * 1024 * 1024:
                return self.json({"error": "bad upload"}, 400)
            os.makedirs(os.path.join(UPLOADS, kid), exist_ok=True)
            name = datetime.now().strftime("%Y%m%d-%H%M%S-") + os.urandom(3).hex() + ".jpg"
            with open(os.path.join(UPLOADS, kid, name), "wb") as f:
                f.write(self.rfile.read(n))
            return self.json({"ok": True, "url": f"/photos/{kid}/{name}"})
        try:
            data = self.body()
        except ValueError:
            return self.json({"error": "bad json"}, 400)
        if standalone.handle_post(self, u, data):
            return
        if music.handle_post(self, u, data, self.json):
            return
        if stories.handle_post(self, u, data, self.json):
            return
        if u.path.startswith("/api/admin/links/") and links.handle(self, "POST", u, data=data, client=self.client_address[0].replace("::ffff:", "")):
            return
        if HUB and (u.path in FORWARD_POSTS or u.path in BOTH_POSTS):
            if u.path in FORWARD_POSTS:
                if self.relay("POST"):
                    return
                if u.path in QUEUE_POSTS:
                    queue_post(u.path, data)
                    return self.json({"ok": True, "queued": True})
                return self.json({"error": "the home server is away"}, 503)
            # BOTH: try to pass it on quietly, queue it if the hub is away, then handle it here too
            try:
                hub_call(u.path, data, timeout=4)
            except Exception:
                queue_post(u.path, data)
        if u.path == "/api/sync/state" and not HUB:
            kid = safe_kid(data.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            merge_kid_days(kid, data.get("days", {}))
            return self.json({"ok": True})
        if u.path == "/api/admin/discord":
            hook = str(data.get("webhook", "")).strip()
            if hook and not re.match(r"https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$", hook):
                return self.json({"error": "That isn't a Discord webhook link"}, 400)
            with LOCK:
                sec = load("secrets.json", {})
                if hook:
                    sec["discord_webhook"] = hook
                else:
                    sec.pop("discord_webhook", None)
                save("secrets.json", sec)
                os.chmod(os.path.join(DATA, "secrets.json"), 0o600)
            return self.json({"ok": True, "set": bool(hook)})
        if u.path == "/api/admin/summary":
            t = str(data.get("time", "")).strip()
            if t and not re.match(r"([01]\d|2[0-3]):[0-5]\d$", t):
                return self.json({"error": "time like 19:30, or empty for off"}, 400)
            with LOCK:
                cfg = load("config.json", {})
                cfg["summary_time"] = t
                save("config.json", cfg)
            return self.json({"ok": True})
        if u.path == "/api/admin/summary-now":
            text = summary_text()
            notify("Chores so far today", text or "No chores due today.", "clipboard", pi=True)
            return self.json({"ok": True})
        if u.path in ("/api/grocery/add", "/api/grocery/remove"):
            kid = safe_kid(data.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            cfg = load("config.json", {})
            if u.path.endswith("/remove"):
                return self.json(grocery.kid_remove(kid, str(data.get("id", "")), cfg))
            name = cfg.get("kids", {}).get(kid, {}).get("name", kid.title())
            if data.get("queued"):
                grocery._last_add.pop(kid, None)
            return self.json(grocery.add(kid, data.get("text", ""), data.get("emoji", ""), name, cfg))
        if u.path == "/api/admin/grocery":
            if "favorites" in data or "notify" in data:
                with LOCK:
                    cfg = load("config.json", {})
                    if "favorites" in data:
                        cfg["grocery_favorites"] = grocery.parse_favorites(data["favorites"])
                    if "notify" in data:
                        cfg["grocery_notify"] = bool(data["notify"])
                    save("config.json", cfg)
                return self.json({"ok": True, **grocery.listing(cfg)})
            return self.json(grocery.admin(str(data.get("action", "")), str(data.get("id", "")),
                                           load("config.json", {}), data.get("text", ""), data.get("emoji", "")))
        if u.path == "/api/chores/toggle":
            return self.json(toggle(data.get("kid", ""), data.get("id", "")))
        if u.path == "/api/admin/chores":
            with LOCK:
                chores = load("chores.json", {})
                chores[data["kid"]] = parse_chore_text(data.get("text", ""))
                save("chores.json", chores)
            return self.json({"ok": True, "chores": chores[data["kid"]]})
        if u.path == "/api/admin/settings":
            with LOCK:
                cfg = load("config.json", {})
                kid = cfg.setdefault("kids", {}).setdefault(data["kid"], {})
                if "stories" in data:
                    data["stories"] = stories.clean_settings(data["stories"])
                for key in ("bedtime", "wake", "max_volume", "color", "name", "photos_album", "clock", "rewards",
                            "pet_name", "background", "interest", "school", "effects", "cartoons", "features",
                            "stage", "birthday", "alarm_volume", "snooze", "wake_alert", "wake_report", "stories"):
                    if key in data:
                        kid[key] = data[key]
                save("config.json", cfg)
            if "photos_album" in data:
                threading.Thread(target=refresh_photos, daemon=True).start()
            return self.json({"ok": True})
        if u.path == "/api/admin/alarms":
            kid = safe_kid(data.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            with LOCK:
                cfg = load("config.json", {})
                k = cfg["kids"][kid]
                try:
                    k["alarms"] = alarms.clean(data.get("alarms"), k.get("alarms"))
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
                save("config.json", cfg)
            return self.json({"ok": True, "alarms": k["alarms"]})
        if u.path == "/api/admin/photos/delete":
            kid = safe_kid(data.get("kid", ""))
            name = os.path.basename(data.get("url", ""))
            if kid and name in uploads_for(kid):
                os.remove(os.path.join(UPLOADS, kid, name))
                return self.json({"ok": True})
            return self.json({"error": "not found"}, 404)
        if u.path == "/api/music/play":
            try:
                play_playlist(data.get("kid", ""), str(data.get("id", "")), data.get("shuffle", True))
                return self.json({"ok": True})
            except Exception as e:
                return self.json({"error": str(e)}, 400)
        if u.path == "/api/admin/refresh-playlists":
            threading.Thread(target=refresh_playlists, daemon=True).start()
            return self.json({"ok": True})
        if u.path.startswith("/api/bt/"):
            _, _, _, kid, action = u.path.split("/", 4)
            kid = safe_kid(kid)
            if not kid or action not in ("scan", "connect", "disconnect", "pair", "forget"):
                return self.json({"error": "bad request"}, 400)
            try:
                return self.json(bt(kid, "/" + action, {"mac": data.get("mac", "")}))
            except Exception as e:
                return self.json({"error": str(e)}, 502)
        if u.path == "/api/cartoons/progress":
            kid = safe_kid(data.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            return self.json(cartoon_progress(kid, str(data.get("rk", "")), data.get("time", 0),
                                              data.get("duration", 0), data.get("state", "playing"), data.get("played", 0)))
        if u.path == "/api/cartoons/nope":  # "Not for me", and taking it back
            kid = safe_kid(data.get("kid", ""))
            try:
                found = library.allowed(kid, animated(kid, kid_server_token(kid)))
                item = next((m for m in found["show"] + found["movie"] if m["ratingKey"] == str(data.get("rk", ""))), None)
            except Exception as e:
                return self.json({"ok": False, "error": str(e)}, 502)
            if not item:
                return self.json({"ok": False, "error": "not on the shelf"}, 404)
            library.set_nope(kid, item["title"], bool(data.get("on")))
            return self.json({"ok": True})
        if u.path == "/api/cartoons/favorite":
            kid = safe_kid(data.get("kid", ""))
            try:
                return self.json({"ok": True, "fav": toggle_favorite(kid, str(data.get("rk", "")))})
            except Exception as e:
                return self.json({"ok": False, "error": str(e)}, 502)
        if u.path == "/api/cartoons/stop":
            kid = safe_kid(data.get("kid", ""))
            if kid and re.fullmatch(r"[0-9a-f]{16}", str(data.get("session", ""))):
                try:
                    plex(f"/video/:/transcode/universal/stop?session={data['session']}", kid_server_token(kid))
                except Exception:
                    pass
            return self.json({"ok": True})
        if u.path == "/api/notes/read":
            kid = safe_kid(data.get("kid", ""))
            if kid:
                mark_note_read(kid, data.get("id", ""))
            return self.json({"ok": True})
        if u.path == "/api/alarm":  # the screen: an alarm rang, was snoozed or turned off (app/wake.py)
            kid = safe_kid(data.get("kid", ""))
            if not kid:
                return self.json({"error": "bad kid"}, 400)
            try:
                said = wake.event(kid, str(data.get("ev", "")), str(data.get("id", "")), data.get("at") or 0, str(data.get("label", "")))
            except (ValueError, TypeError, OverflowError, OSError) as e:
                return self.json({"error": str(e)}, 400)
            if said:
                notify(*said, pi=True)
            if HUB:
                SYNC_NOW.set()  # the parent page is on the home server: let it know now
            return self.json({"ok": True})
        if u.path == "/api/kid-message":
            kid = safe_kid(data.get("kid", ""))
            msg = str(data.get("msg", ""))[:60]
            if not kid or not msg:
                return self.json({"error": "bad message"}, 400)
            if time.time() - LAST_KID_MSG.get(kid, 0) < 20:
                return self.json({"ok": False, "wait": True})
            LAST_KID_MSG[kid] = time.time()
            name = load("config.json", {}).get("kids", {}).get(kid, {}).get("name", kid.title())
            notify(f"{name} says", msg, "speech_balloon", pi=True)
            return self.json({"ok": True})
        if u.path == "/api/admin/note":
            to = data.get("to", "all")
            if to != "all" and not safe_kid(to) or not str(data.get("text", "")).strip():
                return self.json({"error": "bad note"}, 400)
            add_note(to, str(data["text"]).strip(), str(data.get("from", "")).strip(), str(data.get("emoji", "")).strip())
            return self.json({"ok": True})
        if u.path == "/api/admin/quotes":
            kid = safe_kid(data.get("kid", ""))
            if kid:
                with LOCK:
                    qs = load("quotes.json", {})
                    qs[kid] = [l.strip() for l in str(data.get("text", "")).splitlines() if l.strip()]
                    save("quotes.json", qs)
            return self.json({"ok": True})
        if u.path == "/api/admin/family":
            with LOCK:
                cfg = load("config.json", {})
                if "calendar_ics" in data:
                    cfg["calendar_ics"] = str(data["calendar_ics"]).strip()
                    CALENDAR["at"] = 0
                if "countdowns" in data:
                    cds = []
                    for line in str(data["countdowns"]).splitlines():
                        parts = [x.strip() for x in line.split("|")]
                        if len(parts) >= 3 and re.match(r"\d{4}-\d{2}-\d{2}$", parts[0]):
                            kids = [k.strip().lower() for k in parts[3].split(",")] if len(parts) > 3 and parts[3] else []
                            cds.append({"date": parts[0], "emoji": parts[1] or "🎉", "label": parts[2], "kids": kids})
                    cfg["countdowns"] = cds
                save("config.json", cfg)
            return self.json({"ok": True})
        if u.path == "/api/admin/calibrate":
            if safe_kid(data.get("kid", "")):
                CAL_REQUESTS[data["kid"]] = time.time()
            return self.json({"ok": True})
        if u.path == "/api/calibration":
            kid = safe_kid(data.get("kid", ""))
            try:
                return self.json({"ok": True, "matrix": save_calibration(kid, data.get("points", []))})
            except Exception as e:
                return self.json({"error": str(e)}, 400)
        if u.path == "/api/admin/calibration/reset":
            kid = safe_kid(data.get("kid", ""))
            if kid:
                os.makedirs(os.path.join(DATA, "calibration"), exist_ok=True)
                save(f"calibration/{kid}.json", {"matrix": [1, 0, 0, 0, 1, 0], "updated": datetime.now().isoformat(timespec="seconds")})
            return self.json({"ok": True})
        if u.path == "/api/pin":
            return self.json({"ok": str(data.get("pin", "")) == str(load("config.json", {}).get("parent_pin", "1234"))})
        if u.path == "/api/admin/reset-chores":
            with LOCK:
                state = load("state.json", {})
                day = state.get(today(), {})
                day.pop(data.get("kid", ""), None)
                if data.get("kid") in day.get("_notified", []):
                    day["_notified"].remove(data["kid"])
                save("state.json", state)
            SYNC_NOW.set()
            return self.json({"ok": True})
        if u.path == "/api/admin/pin":
            pin = str(data.get("pin", "")).strip()
            if not (pin.isdigit() and 4 <= len(pin) <= 8):
                return self.json({"error": "PIN must be 4-8 digits"}, 400)
            with LOCK:
                cfg = load("config.json", {})
                cfg["parent_pin"] = pin
                save("config.json", cfg)
            return standalone.send_json(self, {"ok": True}, headers=standalone.signed_in())
        if u.path == "/api/admin/test-notify":
            notify("KidClock test", "Notifications are working. 👍", "bell", pi=True)
            return self.json({"ok": True})
        return self.json({"error": "not found"}, 404)


if __name__ == "__main__":
    for n in PRIVATE:  # made by an older version, before these were kept private
        if os.path.exists(os.path.join(DATA, n)):
            os.chmod(os.path.join(DATA, n), 0o600)
    print(f"kidclock on :{PORT}, data={DATA}", flush=True)
    grocery.notify = notify
    wake.load, wake.save, wake.notify, wake.LOCK = load, save, notify, LOCK
    threading.Thread(target=wake.loop, daemon=True).start()
    links.load, links.save, links.LOCK, links.me = load, save, LOCK, my_name
    links.lan_ip, links.guarded = standalone.lan_ip, standalone.guarded
    links.notify, links.notifies = notify, notifies
    parents.load, parents.me, parents.version, parents.lan_ip = load, my_name, version, standalone.lan_ip
    parents.cartoon_status, parents.cartoon_used, parents.player_url = cartoon_status, cartoon_used, player_url
    parents.STANDALONE, parents.music_answering = standalone.STANDALONE, music.answering
    if not HUB:
        threading.Thread(target=links.talkers_loop, daemon=True).start()
    standalone.load, standalone.save, standalone.LOCK = load, save, LOCK
    standalone.save_calibration = save_calibration
    music.load, music.save, music.LOCK = load, save, LOCK
    stories.load, stories.save, stories.LOCK, stories.version = load, save, LOCK, version
    stories.kids_here = lambda: {k: v.get("name", k) for k, v in load("config.json", {}).get("kids", {}).items()
                                 if not standalone.STANDALONE or k == standalone.first_kid()}
    library.load, library.save, library.LOCK, library.plex, library.art_url = load, save, LOCK, plex, art_url
    music.first_kid, music.on_change = standalone.first_kid, plex_changed
    if standalone.STANDALONE:
        print("standalone: this clock is its own hub", flush=True)
        threading.Thread(target=standalone.town_loop, daemon=True).start()
        threading.Thread(target=standalone.announce, daemon=True).start()
        threading.Thread(target=standalone.refresh_helpers, daemon=True).start()
    if HUB:
        print(f"local mode for {PI_KID}, hub {HUB}", flush=True)
        try:  # one sync before serving, so a fresh Pi has its chores from the first page load
            HUB_UP.update(ok=sync_once(), at=time.time())
        except Exception as e:
            print("hub unreachable at start:", e, flush=True)
        threading.Thread(target=sync_loop, daemon=True).start()
    else:
        threading.Thread(target=summary_loop, daemon=True).start()
    threading.Thread(target=photo_loop, daemon=True).start()
    threading.Thread(target=playlist_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
