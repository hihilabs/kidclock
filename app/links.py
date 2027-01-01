"""Linked clocks: one parent page for every kid clock in the house.

Each clock stays its own boss. Linking two clocks swaps a private token each way, and from then on
either one's parent page shows both: it reads and saves the other's settings through /api/link/<id>/...
Clocks find each other by asking every address on the home network who is there (/api/clock), which
also finds a linked clock again after the router gives it a new address. Only home addresses are ever
contacted. Tokens live in data/links.json (private to the clock) and never reach the browser.
"""
import errno
import ipaddress
import json
import os
import re
import secrets
import selectors
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

PORT = 8790
COOKIE = "kc_admin"
# What a linked clock's page may do here. Not its PIN, Wi-Fi, remote help or notifications: those stay on
# its own page. It may see the update status and ask for the newest release now ("Update all clocks"),
# which is the same release this clock would fetch by itself.
GETS = ("/api/admin", "/api/admin/status", "/api/grocery", "/api/admin/photos", "/api/admin/cartoons", "/api/admin/hardware", "/api/update")
POSTS = ("/api/admin/alarms", "/api/admin/chores", "/api/admin/quotes", "/api/admin/settings", "/api/admin/note",
         "/api/admin/grocery", "/api/admin/photos/upload", "/api/admin/photos/delete", "/api/admin/calibrate",
         "/api/admin/calibration/reset", "/api/update/now", "/api/admin/stories/connect", "/api/admin/stories/disconnect")
NEARBY = {"at": 0, "found": []}
LOOKED = {}  # link id -> when we last searched for a clock that stopped answering
DOWN = {}    # link id -> don't bother it again until then, so a clock that's off can't slow the page

# Filled in by server.py
load = save = me = lan_ip = guarded = notify = notifies = None
LOCK = None


def my_id():
    with LOCK:
        c = load("clock.json", {})
        if not c.get("id"):
            c["id"] = secrets.token_hex(6)
            save("clock.json", c)
        return c["id"]


def links():
    return load("links.json", [])


def store(rows):
    save("links.json", rows)
    os.chmod(os.path.join(os.environ.get("KIDCLOCK_DATA", "/data"), "links.json"), 0o600)


def token_ok(tok):
    """Is this a linked clock calling?"""
    return bool(tok) and any(secrets.compare_digest(tok, x.get("in", "")) for x in links())


def home(ip):
    """Home network addresses only (and Tailscale's): never the internet, never this machine."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and not a.is_loopback and not a.is_unspecified and not a.is_link_local and (a.is_private or a in ipaddress.ip_network("100.64.0.0/10"))


def ask(url, body=None, token="", timeout=4):
    """One JSON call to another clock: (status, answer, headers)."""
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "kidclock/1",
                                          **({"Cookie": f"{COOKIE}={token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read(2_000_000) or b"{}"), r.headers
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read(100_000) or b"{}"), e.headers
        except ValueError:
            return e.code, {}, e.headers


def who(ip, port=PORT, timeout=4):
    """Who answers at this address? None unless it's another kid clock."""
    if not home(ip):
        return None
    try:
        code, d, _ = ask(f"http://{ip}:{port}/api/clock", timeout=timeout)
    except Exception:
        return None
    if code != 200 or d.get("app") != "kidclock" or not re.fullmatch(r"[0-9a-f]{12}", str(d.get("id"))) or d["id"] == my_id():
        return None
    return {"id": d["id"], "name": str(d.get("name", "Kid clock"))[:40], "ready": bool(d.get("ready")), "url": f"http://{ip}:{port}"}


def networks(host=""):
    """The home networks worth searching, as "192.168.1." prefixes."""
    ips = [urlparse(x["url"]).hostname for x in links()] + [load("pi-hosts.json", {}).get("_lan", ""), os.environ.get("KIDCLOCK_LAN", "")]
    if not os.path.exists("/.dockerenv"):  # inside Docker our own address isn't the home network's
        ips.append(lan_ip() or "")
    ips.append(resolve(host.split(":")[0]) or "")
    return list(dict.fromkeys(ip.rsplit(".", 1)[0] + "." for ip in ips if home(ip) and not ip.startswith("100.")))[:3]


def resolve(name):
    try:
        if not name:
            return None
        return name if re.fullmatch(r"[\d.]+", name) else socket.gethostbyname(name)
    except OSError:
        return None


def answering(ips, port=PORT, wait=2.0):
    """Which of these addresses have something on our port? One sweep, all at once, in one thread."""
    sel, out = selectors.DefaultSelector(), []
    for ip in ips:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setblocking(False)
        if s.connect_ex((ip, port)) in (0, errno.EINPROGRESS):
            sel.register(s, selectors.EVENT_WRITE, ip)
        else:
            s.close()
    end = time.time() + wait
    while sel.get_map() and time.time() < end:
        for key, _ in sel.select(max(0.01, end - time.time())):
            if key.fileobj.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                out.append(key.data)
            sel.unregister(key.fileobj)
            key.fileobj.close()
    for key in list(sel.get_map().values()):
        sel.unregister(key.fileobj)
        key.fileobj.close()
    sel.close()
    return out


def search(host=""):
    ips = answering([f"{n}{i}" for n in networks(host) for i in range(1, 255)])
    with ThreadPoolExecutor(8) as ex:  # then a proper conversation with the few that did
        found = {f["id"]: f for f in ex.map(lambda ip: who(ip, timeout=5), ips) if f}
    NEARBY.update(at=time.time(), found=list(found.values()))
    return NEARBY["found"]


def nearby(host="", fresh=False):
    """Clocks around here that aren't linked yet."""
    if fresh or time.time() - NEARBY["at"] > 24 * 3600:
        search(host)
    have = {x["id"] for x in links()}
    return [{k: f[k] for k in ("id", "name", "url")} for f in NEARBY["found"] if f["ready"] and f["id"] not in have]


def add(address, pin):
    """Link with another clock, using its parent PIN once. Returns (code, answer)."""
    if not guarded():
        return 409, {"error": "Set a parent PIN for this page first (under Advanced), so linked clocks stay protected."}
    m = re.fullmatch(r"(?:https?://)?([A-Za-z0-9.-]+)(?::(\d{2,5}))?(?:/.*)?", str(address).strip())
    ip = resolve(m[1]) if m else None
    other = who(ip, int(m[2] or PORT), timeout=4) if ip else None
    if not other:
        return 404, {"error": "No kid clock answered there. It needs to be on this home network and up to date."}
    if not other["ready"]:
        return 409, {"error": "That clock isn't set up yet."}
    try:
        code, d, head = ask(other["url"] + "/api/admin/login", {"pin": str(pin)})
        if code != 200:
            return 400, {"error": d.get("error") if code in (403, 429) else "Set a parent PIN on that clock's page first."}
        tok = re.search(rf"{COOKIE}=([\w-]+)", head.get("Set-Cookie") or "")
        mine = secrets.token_urlsafe(24)
        code, d, _ = ask(other["url"] + "/api/admin/links/accept",
                         {"id": my_id(), "name": me(), "token": mine, "ip": lan_ip() if not os.path.exists("/.dockerenv") else load("pi-hosts.json", {}).get("_lan")},
                         token=tok[1] if tok else "", timeout=12)
    except Exception:
        return 502, {"error": f"{other['name']} stopped answering. Try again."}
    if code != 200 or not d.get("token"):
        return 400, {"error": d.get("error") or "That clock needs an update first."}
    with LOCK:
        store([x for x in links() if x["id"] != other["id"]] + [{"id": other["id"], "name": other["name"], "url": other["url"], "out": d["token"], "in": mine}])
    threading.Thread(target=check_talkers, daemon=True).start()
    return 200, {"ok": True, "name": other["name"]}


def accept(data, client):
    """The other half: a clock whose parent just typed our PIN wants to link."""
    if not guarded():
        return 409, {"error": "Set a parent PIN on that clock's page first."}
    cid, tok = str(data.get("id", "")), str(data.get("token", ""))
    if not re.fullmatch(r"[0-9a-f]{12}", cid) or len(tok) < 20:
        return 400, {"error": "bad request"}
    other = next((w for w in (who(ip, timeout=3) for ip in (client, str(data.get("ip") or ""))) if w and w["id"] == cid), None) \
        or next((w for w in search() if w["id"] == cid), None)
    if not other:
        return 400, {"error": "The clocks can't reach each other. Are they on the same Wi-Fi?"}
    mine = secrets.token_urlsafe(24)
    with LOCK:
        store([x for x in links() if x["id"] != cid] + [{"id": cid, "name": other["name"], "url": other["url"], "out": tok, "in": mine}])
    threading.Timer(3, check_talkers).start()  # once the other side has stored its half
    return 200, {"ok": True, "token": mine}


def talker():
    """A linked clock that can reach the parents' phones, for a clock with no notifications of its own."""
    return next((x for x in links() if x.get("notifies")), None)


def say(title, message, tags):
    """Send a notification through a linked clock. True if one took it."""
    for row in links():
        if not row.get("notifies"):
            continue
        try:
            code, d, _ = ask(row["url"] + "/api/admin/links/say", {"title": title, "message": message, "tags": tags}, token=row["out"], timeout=8)
            if code == 200 and d.get("ok"):
                return True
        except Exception as e:
            print(f"{row['name']} didn't take a notification:", e, flush=True)
            find_again(row["id"])
    return False


def check_talkers():
    """Which linked clocks have notifications set up? Kept with the link, so the screen knows without asking."""
    new = {}
    for row in links():
        try:
            code, d, _ = ask(row["url"] + "/api/admin/links", token=row["out"])
            if code == 200:
                new[row["id"]] = bool(d.get("notifies"))
        except Exception:
            pass  # off for now: keep what we knew
    if any(x.get("notifies") != new[x["id"]] for x in links() if x["id"] in new):
        with LOCK:
            store([{**x, "notifies": new.get(x["id"], x.get("notifies", False))} for x in links()])


def talkers_loop():
    while True:
        if links():
            check_talkers()
        time.sleep(300)


def linked_kids():
    """[(clock's link, that clock's /api/admin answer)] for the evening summary; clocks that are off are left out."""
    out = []
    for row in links():
        try:
            code, d, _ = ask(row["url"] + "/api/admin", token=row["out"])
            if code == 200:
                out.append((row, d))
        except Exception:
            pass
    return out


def drop(cid, tell=True):
    with LOCK:
        row = next((x for x in links() if x["id"] == cid), None)
        store([x for x in links() if x["id"] != cid])
    if row and tell:
        def bye():
            try:
                ask(row["url"] + "/api/admin/links/drop", {"id": my_id()}, token=row["out"])
            except Exception:
                pass  # it's off; unlinking there can wait, its token here is already gone
        threading.Thread(target=bye, daemon=True).start()


def find_again(cid):
    """A linked clock stopped answering: maybe the router gave it a new address. At most once a minute."""
    if time.time() - LOOKED.get(cid, 0) < 60:
        return
    LOOKED[cid] = time.time()
    hit = next((f for f in search() if f["id"] == cid), None)
    if hit:
        with LOCK:
            store([{**x, "url": hit["url"], "name": hit["name"]} if x["id"] == cid else x for x in links()])
        DOWN.pop(cid, None)


def relay(h, method, path):
    """/api/link/<id>/<path on that clock>: pass it on with our token."""
    _, _, _, cid, rest = path.split("/", 4)
    rest = "/" + rest
    bare = rest.split("?")[0]
    row = next((x for x in links() if x["id"] == cid), None)
    photo = re.fullmatch(r"/photos/[a-z0-9_-]+/[\w.-]+|/api/art", bare)
    if not row or ".." in rest or not (bare in POSTS if method == "POST" else bare in GETS or photo):
        return h.json({"error": "not found"}, 404)
    if method == "POST" and int(h.headers.get("Content-Length") or 0) > 15 * 1024 * 1024:
        return h.json({"error": "too big"}, 400)
    body = h.rfile.read(int(h.headers.get("Content-Length") or 0)) if method == "POST" else None
    if time.time() < DOWN.get(cid, 0):
        return h.json({"error": f"{row['name']} isn't answering."}, 503)
    req = urllib.request.Request(row["url"] + rest, data=body, method=method, headers={
        "Content-Type": "application/json", "User-Agent": "kidclock/1", "Cookie": f"{COOKIE}={row['out']}"})
    try:
        with urllib.request.urlopen(req, timeout=20 if method == "POST" or photo or bare == "/api/admin/cartoons" else 3) as r:
            code, ctype, out = r.status, r.headers.get("Content-Type", "application/json"), r.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:  # unlinked from the other side; a 401 here would look like our own PIN box
            return h.json({"error": f"{row['name']} is no longer linked. Unlink it here and link it again."}, 409)
        code, ctype, out = e.code, "application/json", e.read()
    except Exception:
        DOWN[cid] = time.time() + 20
        threading.Thread(target=find_again, args=(cid,), daemon=True).start()
        return h.json({"error": f"{row['name']} isn't answering."}, 503)
    h.send_response(code)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(out)))
    h.end_headers()
    h.wfile.write(out)


def handle(h, method, u, q=None, data=None, client=""):
    """Returns True if this module answered. The caller has already checked the parent PIN."""
    if method == "GET" and u.path == "/api/admin/links":
        h.json({"links": [{k: x[k] for k in ("id", "name", "url")} for x in links()], "pin": guarded(), "notifies": notifies()})
    elif method == "GET" and u.path == "/api/admin/links/nearby":
        h.json(nearby(h.headers.get("Host") or "", fresh=q.get("fresh") == "1"))
    elif method == "POST" and u.path == "/api/admin/links/add":
        code, d = add(data.get("address", ""), data.get("pin", ""))
        h.json(d, code)
    elif method == "POST" and u.path == "/api/admin/links/accept":
        code, d = accept(data, client)
        h.json(d, code)
    elif method == "POST" and u.path == "/api/admin/links/say":  # a linked clock has news for the parents
        if notifies():
            notify(str(data.get("title", ""))[:100], str(data.get("message", ""))[:1500], re.sub(r"[^a-z_,]", "", str(data.get("tags", "")))[:60] or "bell", keep=False)
        h.json({"ok": notifies()})
    elif method == "POST" and u.path == "/api/admin/links/remove":
        drop(str(data.get("id", "")))
        h.json({"ok": True})
    elif method == "POST" and u.path == "/api/admin/links/drop":  # the other clock unlinked us
        drop(str(data.get("id", "")), tell=False)
        h.json({"ok": True})
    else:
        return False
    return True
