"""Stories: audiobooks from your own Audiobookshelf server (audiobookshelf.org), on the clock's speaker.

Audiobookshelf keeps the books and each listener's place. Each kid gets an Audiobookshelf login of
their own that sees only books tagged "Kids", so their place carries over between the clock and the
Audiobookshelf phone app. The clock keeps each login's API key in data/secrets.json
(abs_url, abs_keys: {kid: key}) and passes the page's requests on, so no key ever reaches a page.

Connecting happens once, from a kid's 📚 Stories tile on the parent page: an Audiobookshelf admin's
name and password, used right then to make the kids' logins and keys, and never kept.

The page asks for the kid's shelf, starts a book (Audiobookshelf hands out a listening session and
the book's audio files), plays the files through /api/stories/audio (Range requests passed on, so
seeking works), and reports the place every half minute. Today's listening goes in state.json
(_stories) for the parent page.
"""
import ipaddress
import json
import re
import secrets as rnd
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

TAG = "Kids"
MIMES = ["audio/mpeg", "audio/mp4", "audio/x-m4a", "audio/x-m4b", "audio/aac", "audio/ogg", "audio/flac", "audio/wav", "audio/webm"]
ITEM = re.compile(r"[A-Za-z0-9_-]{1,64}$")
INO = re.compile(r"\d{1,30}$")
SLEEP_DEFAULT = 30

# Filled in by server.py
load = save = LOCK = None
kids_here = lambda: []      # noqa: E731  this clock's kids
version = lambda: ""        # noqa: E731

BOOKS = {}      # kid -> (when, [book]) for a minute
FAILED = {}     # kid -> (when, message): Audiobookshelf didn't answer, don't keep the page waiting
COVERS = {}     # (kid, item) -> (content type, bytes)
SESSIONS = {}   # Audiobookshelf session id -> kid


class NotReady(Exception):
    """Stories aren't set up for this kid, or Audiobookshelf no longer knows the session."""


# ---------- Audiobookshelf ----------
def conf():
    sec = load("secrets.json", {})
    return (sec.get("abs_url") or "").rstrip("/"), sec.get("abs_keys") or {}


def ready(kid):
    base, keys = conf()
    return bool(base and keys.get(kid))


def call(path, kid=None, token=None, method="GET", body=None, timeout=10, base=None):
    url, keys = conf()
    base = (base or url).rstrip("/")
    tok = token if token is not None else keys.get(kid)
    if not base or tok is None:
        raise NotReady("Stories aren't set up on this clock.")
    headers = {"Accept": "application/json", "User-Agent": f"kidclock/{version() or '1'}"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw[:1] in (b"{", b"[") else {}


def books(kid, fresh=False, timeout=10):
    """Every book this kid's login can see, with their place in it."""
    hit = BOOKS.get(kid)
    if hit and not fresh and time.time() - hit[0] < 60:
        return hit[1]
    bad = FAILED.get(kid)
    if bad and not fresh and time.time() - bad[0] < 30:
        raise NotReady(bad[1])
    try:
        out = []
        for lib in call("/api/libraries", kid, timeout=timeout).get("libraries", []):
            if lib.get("mediaType") != "book":
                continue
            r = call(f"/api/libraries/{lib['id']}/items?limit=500&minified=1&sort=media.metadata.title", kid, timeout=timeout)
            for it in r.get("results", []):
                media = it.get("media") or {}
                md = media.get("metadata") or {}
                if not ITEM.match(str(it.get("id", ""))) or not media.get("duration"):
                    continue
                out.append({"id": it["id"], "title": md.get("title") or "Untitled", "author": md.get("authorName") or "",
                            "narrator": md.get("narratorName") or "", "duration": round(media["duration"])})
        prog = {p.get("libraryItemId"): p for p in call("/api/me", kid, timeout=timeout).get("mediaProgress", []) if not p.get("episodeId")}
        for b in out:
            p = prog.get(b["id"]) or {}
            b.update(at=round(p.get("currentTime") or 0), progress=round(p.get("progress") or 0, 3),
                     finished=bool(p.get("isFinished")), last=p.get("lastUpdate") or 0)
    except NotReady:
        raise
    except Exception as e:
        msg = why(e)
        FAILED[kid] = (time.time(), msg)
        raise NotReady(msg)
    FAILED.pop(kid, None)
    BOOKS[kid] = (time.time(), out)
    return out


def why(e):
    if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403):
        return "Audiobookshelf turned the clock's key down. Connect Stories again on the parent page."
    if isinstance(e, urllib.error.HTTPError) and e.code == 404:
        return "That book isn't on this clock's shelf."
    return "Audiobookshelf isn't answering right now."


SMALL = {"a", "an", "and", "the", "of", "to", "in", "on", "at", "for", "by", "with", "but", "or", "nor", "as", "from"}


def tidy(title):
    """Chapter names as a kid should see them: "01 - IN WHICH WE MEET POOH" -> "In Which We Meet Pooh"."""
    t = re.sub(r"^\s*(?:track\s*)?\d+\s*[-.:)_]+\s*", "", str(title or ""), flags=re.I).strip() or str(title or "").strip()
    if re.search(r"[a-z]", t) or not re.search(r"[A-Z]", t):
        return t  # already has its own capitals
    def word(w, first):
        parts = w.split("-")
        return "-".join(p.capitalize() if (first and i == 0) or p.lower() not in SMALL else p.lower() for i, p in enumerate(parts))
    return " ".join(word(w, i == 0) for i, w in enumerate(t.split()))


def shelf(kid, settings):
    """The page's shelf: books started (latest first), then the rest, then the finished ones."""
    hidden = set((settings.get("stories") or {}).get("hidden") or [])
    out = [b for b in books(kid) if b["id"] not in hidden]
    started = sorted((b for b in out if b["at"] > 0 and not b["finished"]), key=lambda b: -b["last"])
    fresh = [b for b in out if not b["at"] and not b["finished"]]
    done = [b for b in out if b["finished"]]
    return started + fresh + done


def cover(kid, item):
    if (kid, item) in COVERS:
        return COVERS[(kid, item)]
    base, keys = conf()
    req = urllib.request.Request(f"{base}/api/items/{item}/cover?width=360&format=jpeg",
                                 headers={"Authorization": f"Bearer {keys.get(kid, '')}"})
    with urllib.request.urlopen(req, timeout=10) as r:
        got = (r.headers.get("Content-Type", "image/jpeg"), r.read(2 * 1024 * 1024))
    if len(COVERS) > 120:
        COVERS.clear()
    COVERS[(kid, item)] = got
    return got


def play(kid, item):
    """Start (or pick up) a book: Audiobookshelf's listening session, and the files to play."""
    body = {"deviceInfo": {"deviceId": f"kidclock-{kid}", "clientName": "Kid Clock", "clientVersion": version() or "1",
                           "manufacturer": "Kid Clock", "model": kid},
            "mediaPlayer": "html5", "forceDirectPlay": True, "forceTranscode": False, "supportedMimeTypes": MIMES}
    s = call(f"/api/items/{item}/play", kid, method="POST", body=body, timeout=20)
    tracks = []
    for t in s.get("audioTracks") or []:
        m = re.search(r"/file/(\d+)$", t.get("contentUrl") or "")
        if not m:
            raise NotReady("Audiobookshelf wanted to convert this book first. Try another one.")
        tracks.append({"start": t.get("startOffset") or 0, "duration": t.get("duration") or 0, "mime": t.get("mimeType") or "",
                       "url": f"/api/stories/audio?kid={kid}&id={item}&ino={m.group(1)}"})
    if not tracks:
        raise NotReady("This book has no sound files.")
    if len(SESSIONS) > 200:
        SESSIONS.clear()
    SESSIONS[s["id"]] = kid
    BOOKS.pop(kid, None)
    return {"session": s["id"], "id": item, "title": s.get("displayTitle") or "", "author": s.get("displayAuthor") or "",
            "time": s.get("currentTime") or 0, "duration": s.get("duration") or sum(t["duration"] for t in tracks),
            "chapters": [{"start": c.get("start", 0), "end": c.get("end", 0), "title": tidy(c.get("title", ""))} for c in s.get("chapters") or []],
            "tracks": tracks}


def sync(kid, sid, at, listened, close=False, title="", chapter=""):
    """Tell Audiobookshelf where they are, and note today's listening for the parents."""
    if SESSIONS.get(sid) != kid:
        raise NotReady("session")
    at, listened = max(0.0, float(at)), min(max(0.0, float(listened)), 600.0)
    try:
        call(f"/api/session/{sid}/{'close' if close else 'sync'}", kid, method="POST",
             body={"currentTime": at, "timeListened": listened}, timeout=10)
    except urllib.error.HTTPError as e:
        if e.code == 404:  # Audiobookshelf restarted, or closed a quiet session: the page starts a new one
            SESSIONS.pop(sid, None)
            raise NotReady("session")
        raise
    if close:
        SESSIONS.pop(sid, None)
    BOOKS.pop(kid, None)
    note(kid, title, chapter, listened)


def note(kid, title, chapter, listened):
    today = datetime.now().strftime("%Y-%m-%d")
    with LOCK:
        state = load("state.json", {})
        day = state.setdefault(today, {}).setdefault("_stories", {})
        mine = day.get(kid) or {"secs": 0}
        mine["secs"] = round(mine.get("secs", 0) + listened)
        if title:
            mine["title"] = str(title)[:120]
        if chapter:
            mine["chapter"] = str(chapter)[:120]
        mine["last"] = datetime.now().strftime("%H:%M")
        day[kid] = mine
        save("state.json", state)


def today(kid):
    s = load("state.json", {}).get(datetime.now().strftime("%Y-%m-%d"), {}).get("_stories", {}).get(kid)
    return {"title": s.get("title", ""), "chapter": s.get("chapter", ""), "minutes": round(s.get("secs", 0) / 60), "last": s.get("last", "")} if s else None


def stream(h, kid, item, ino):
    """Pass one audio file through, Range and all, so the page can seek."""
    base, keys = conf()
    headers = {"Authorization": f"Bearer {keys.get(kid, '')}"}
    if h.headers.get("Range"):
        headers["Range"] = h.headers["Range"]
    try:
        r = urllib.request.urlopen(urllib.request.Request(f"{base}/api/items/{item}/file/{ino}", headers=headers), timeout=20)
    except urllib.error.HTTPError as e:
        r = e
    except Exception:
        h.send_response(502)
        h.send_header("Content-Length", "0")
        h.end_headers()
        return
    try:
        h.send_response(r.status)
        for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified", "ETag"):
            if r.headers.get(k):
                h.send_header(k, r.headers[k])
        h.end_headers()
        while True:
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            h.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass  # the page moved on (seek, next chapter, pause)
    finally:
        r.close()


# ---------- connecting (parent page) ----------
def clean_url(url):
    url = str(url or "").strip()
    if url and not re.match(r"https?://", url, re.I):
        url = "http://" + url
    p = urllib.parse.urlparse(url)
    if not p.hostname or p.query or p.fragment or " " in url:
        raise ValueError("That doesn't look like a web address. Try something like http://192.168.1.20:13378")
    return url.rstrip("/")


def connect(url, username, password, names):
    """Sign in as an Audiobookshelf admin once, make a login and key for each kid on this clock."""
    url = clean_url(url)
    if not username or not password:
        raise ValueError("Type the name and password of an Audiobookshelf admin.")
    try:
        st = call("/status", token="", base=url, timeout=8)
    except Exception:
        raise ValueError(f"This clock can't reach Audiobookshelf at {url}. Check the address (and the port, usually 13378).")
    if st.get("app") != "audiobookshelf":
        raise ValueError(f"Something answered at {url}, but it isn't Audiobookshelf.")
    try:
        me = call("/login", token="", base=url, method="POST", body={"username": username, "password": password}, timeout=15).get("user") or {}
    except urllib.error.HTTPError as e:
        raise ValueError("Audiobookshelf didn't take that name and password." if e.code in (400, 401, 403) else "Audiobookshelf couldn't sign in just now.")
    admin = me.get("accessToken") or me.get("token")
    if not admin or me.get("type") not in ("admin", "root"):
        raise ValueError("That login isn't an Audiobookshelf admin. Use one that can add users.")
    users = {u.get("username", "").lower(): u for u in call("/api/users", token=admin, base=url).get("users", [])}
    rules = {"download": False, "update": False, "delete": False, "upload": False, "createEreader": False,
             "accessAllLibraries": True, "accessAllTags": False, "accessExplicitContent": False, "selectedTagsNotAccessible": False}
    keys, made = {}, []
    for kid, name in names.items():
        uname = re.sub(r"[^a-z0-9_.-]", "", kid.lower()) or "kid"
        u = users.get(uname)
        if u and u.get("type") != "user":
            raise ValueError(f"There's already an Audiobookshelf login called {uname} that isn't a kid's. Rename it, then connect again.")
        if u:
            call(f"/api/users/{u['id']}", token=admin, base=url, method="PATCH",
                 body={"isActive": True, "permissions": rules, "itemTagsSelected": [TAG]})
        else:
            u = call("/api/users", token=admin, base=url, method="POST",
                     body={"username": uname, "password": rnd.token_urlsafe(18), "type": "user", "isActive": True,
                           "permissions": rules, "itemTagsSelected": [TAG]}).get("user") or {}
            made.append(uname)
        try:
            key = call("/api/api-keys", token=admin, base=url, method="POST",
                       body={"name": f"Kid clock: {name}"[:60], "userId": u["id"], "isActive": True}).get("apiKey", {}).get("apiKey")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            key = u.get("token")  # Audiobookshelf before 2.26 had no API keys: the login's own token
        if not key:
            raise ValueError("Audiobookshelf didn't hand out a key. Is it up to date?")
        keys[kid] = key
    with LOCK:
        sec = load("secrets.json", {})
        sec["abs_url"] = url
        sec["abs_keys"] = {**(sec.get("abs_keys") or {}), **keys}
        save("secrets.json", sec)
    for kid in keys:
        BOOKS.pop(kid, None)
        FAILED.pop(kid, None)
    first = next(iter(keys), None)
    n = len(books(first, fresh=True)) if first else 0
    return {"ok": True, "made": made, "books": n, "logins": [re.sub(r"[^a-z0-9_.-]", "", k.lower()) for k in keys]}


def disconnect():
    with LOCK:
        sec = load("secrets.json", {})
        for k in ("abs_url", "abs_keys"):
            sec.pop(k, None)
        save("secrets.json", sec)
    BOOKS.clear()
    FAILED.clear()
    COVERS.clear()


def clean_settings(v):
    """The stories part of a kid's settings: on or off, minutes after bedtime (0: none), hidden books."""
    v = v if isinstance(v, dict) else {}
    try:
        sleep = int(v.get("sleep", SLEEP_DEFAULT))
    except (TypeError, ValueError):
        sleep = SLEEP_DEFAULT
    hidden = [str(i) for i in (v.get("hidden") or []) if ITEM.match(str(i))][:500]
    return {"enabled": v.get("enabled", True) is not False, "sleep": max(0, min(sleep, 120)), "hidden": hidden}


def admin_info(kid, settings):
    """What the parent page shows in a kid's Stories tile."""
    base, keys = conf()
    out = {"connected": bool(base and keys.get(kid)), "url": base, "login": re.sub(r"[^a-z0-9_.-]", "", kid.lower()),
           "today": today(kid), "books": [], "error": ""}
    if out["connected"]:
        try:
            out["books"] = [{"id": b["id"], "title": b["title"], "author": b["author"], "finished": b["finished"],
                             "progress": b["progress"]} for b in books(kid, timeout=4)]
        except NotReady as e:
            out["error"] = str(e)
    return out


def host_for_pi(url, public):
    """A home server's Pis reach Audiobookshelf the way they reach Plex: swap a home-network or
    Docker address for the server's public one (its Tailscale address, say)."""
    if not url or not public:
        return url
    p = urllib.parse.urlparse(url)
    try:
        ip = ipaddress.ip_address("127.0.0.1" if p.hostname == "localhost" else p.hostname)
    except ValueError:
        return url  # a name: leave it
    if not (ip.is_private or ip.is_loopback) or ip in ipaddress.ip_network("100.64.0.0/10"):
        return url
    return p._replace(netloc=f"{public}:{p.port}" if p.port else public).geturl()


# ---------- requests ----------
def handle_get(h, u, q, send, kid_settings):
    if not u.path.startswith("/api/stories"):
        return False
    kid = q.get("kid", "")
    if kid not in kids_known():
        return send({"error": "no such kid"}, 404) or True
    if u.path == "/api/stories":
        s = kid_settings(kid)
        st = clean_settings(s.get("stories"))
        if not ready(kid) or not st["enabled"]:
            return send({"on": False}) or True
        try:
            return send({"on": True, "books": shelf(kid, s), "sleep": st["sleep"]}) or True
        except NotReady as e:
            return send({"on": True, "books": [], "sleep": st["sleep"], "error": str(e)}) or True
    item = q.get("id", "")
    if not ITEM.match(item) or not ready(kid):
        return send({"error": "bad request"}, 400) or True
    if u.path == "/api/stories/cover":
        try:
            ctype, body = cover(kid, item)
        except Exception:
            h.send_response(404)
            h.send_header("Content-Length", "0")
            h.end_headers()
            return True
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        h.wfile.write(body)
        return True
    if u.path == "/api/stories/audio":
        if not INO.match(q.get("ino", "")):
            return send({"error": "bad request"}, 400) or True
        stream(h, kid, item, q["ino"])
        return True
    return send({"error": "not found"}, 404) or True


def handle_post(h, u, data, send):
    p = u.path
    if p in ("/api/admin/stories/connect", "/api/admin/stories/disconnect"):
        if p.endswith("disconnect"):
            disconnect()
            return send({"ok": True}) or True
        try:
            return send(connect(data.get("url"), str(data.get("username") or "").strip(), str(data.get("password") or ""), kids_here())) or True
        except (ValueError, NotReady) as e:
            return send({"error": str(e)}, 400) or True
        except Exception as e:
            print("stories connect failed:", e, flush=True)
            return send({"error": "Audiobookshelf said no to that. Is the login an admin?"}, 400) or True
    if not p.startswith("/api/stories/"):
        return False
    kid = str(data.get("kid", ""))
    if kid not in kids_known() or not ready(kid):
        return send({"error": "Stories aren't set up for this clock."}, 400) or True
    try:
        if p == "/api/stories/play":
            item = str(data.get("id", ""))
            if not ITEM.match(item):
                return send({"error": "bad request"}, 400) or True
            return send(play(kid, item)) or True
        if p in ("/api/stories/sync", "/api/stories/close"):
            sync(kid, str(data.get("session", "")), data.get("time", 0), data.get("listened", 0), close=p.endswith("close"),
                 title=data.get("title", ""), chapter=data.get("chapter", ""))
            return send({"ok": True}) or True
    except NotReady as e:
        return send({"error": str(e)}, 409) or True
    except (TypeError, ValueError):
        return send({"error": "bad request"}, 400) or True
    except Exception as e:
        print("stories:", p, e, flush=True)
        return send({"error": why(e)}, 502) or True
    return send({"error": "not found"}, 404) or True


kids_known = lambda: set(load("config.json", {}).get("kids", {}))  # noqa: E731
