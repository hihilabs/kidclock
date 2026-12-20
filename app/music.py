"""Music and cartoons on a standalone clock: Plex sign-in and Plexamp on the clock itself.

A home server gets its Plex settings from data/secrets.json and runs Plexamp on each Pi by hand.
A standalone clock has no one to do that, so the parent page does it:
  - "Connect Plex": a 4-letter code for plex.tv/link (no token to copy). The clock finds the
    server that account owns and keeps its address, id and token in data/secrets.json.
  - "Music on this clock": downloads Node 20 and Plexamp headless into ~/kidclock (no root, nothing
    in the image), signs Plexamp in with a claim code from the same account, and runs it as a user
    service on port 32500. Turning it off stops the service; turning it on again is quick.
Cartoons need only the sign-in: the clock already relays Plex's video to the screen.
Nothing here runs until a parent asks for it, so a clock without Plex stays as light as before.
"""
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.parse
import urllib.request

STANDALONE = os.environ.get("KIDCLOCK_STANDALONE") == "1"
DATA = os.environ.get("KIDCLOCK_DATA", "/data")
HOME = os.path.dirname(os.path.abspath(DATA))          # ~/kidclock
APP = os.path.join(HOME, "plexamp")                    # Plexamp headless
NODE_DIR = os.path.join(HOME, "plexamp-node")          # Node 20, just the binary
NODE = os.path.join(NODE_DIR, "node")
CLAIM = os.path.join(HOME, "plexamp-claim.env")        # only while Plexamp signs in
UNIT = "kidclock-plexamp.service"
PLAYER = os.environ.get("KIDCLOCK_PLEXAMP_URL", "http://127.0.0.1:32500")  # overridable for tests
SETTINGS = os.path.expanduser("~/.local/share/Plexamp/Settings")
PLEX_TV = os.environ.get("KIDCLOCK_PLEX_TV", "https://plex.tv")                  # overridable for tests
PLEXAMP_DL = os.environ.get("KIDCLOCK_PLEXAMP_DL", "https://plexamp.plex.tv/headless")
NODE_DL = os.environ.get("KIDCLOCK_NODE_DL", "https://nodejs.org/dist")
NEEDS_MB = 300
ABI_TO_NODE = {108: 18, 115: 20, 127: 22, 137: 24}   # NODE_MODULE_VERSION -> Node major

# Filled in by server.py
load = save = LOCK = None
first_kid = lambda: None          # noqa: E731
on_change = lambda: None          # noqa: E731  (clears cached Plex tokens, refreshes playlists)

PIN = {}                          # the sign-in in progress: id, code, until
JOB = {"state": "", "message": "", "busy": False}


# ---------- plex.tv ----------
def client_id():
    with LOCK:
        sec = load("secrets.json", {})
        if not sec.get("plex_client_id"):
            sec["plex_client_id"] = "kidclock-" + secrets.token_hex(8)
            save("secrets.json", sec)
        return sec["plex_client_id"]


def tv(path, token=None, method="GET", timeout=15):
    headers = {"Accept": "application/json", "X-Plex-Product": "KidClock", "X-Plex-Client-Identifier": client_id()}
    if token:
        headers["X-Plex-Token"] = token
    req = urllib.request.Request(path if path.startswith("http") else PLEX_TV + path, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body) if body else {}


def start_signin():
    p = tv("/api/v2/pins?strong=false", method="POST")
    PIN.clear()
    PIN.update(id=p["id"], code=p["code"], until=time.time() + 15 * 60, error="")
    threading.Thread(target=wait_for_pin, args=(p["id"],), daemon=True).start()
    return {"code": p["code"], "url": "https://plex.tv/link"}


def wait_for_pin(pid):
    while PIN.get("id") == pid and time.time() < PIN["until"]:
        time.sleep(3)
        try:
            tok = tv(f"/api/v2/pins/{pid}").get("authToken")
        except Exception:
            continue
        if tok:
            try:
                finish_signin(tok)
                PIN.clear()
            except Exception as e:
                PIN["error"] = str(e)
                PIN["until"] = 0
            return
    if PIN.get("id") == pid and not PIN.get("error"):
        PIN["error"] = "The code ran out. Press Connect Plex again."


def owned_servers(tok):
    out = []
    for r in tv("/api/v2/resources?includeHttps=1&includeRelay=0", tok):
        if "server" in (r.get("provides") or "") and r.get("owned"):
            out.append(r)
    return out


def reachable(res):
    """The first address of this server that answers from the clock: plain http on the home
    network first (no DNS needed), then Plex's own https names."""
    conns = [c for c in res.get("connections", []) if not c.get("relay")]
    tries = [f"http://{c['address']}:{c['port']}" for c in conns if c.get("local") and c.get("address")]
    tries += [c["uri"] for c in sorted(conns, key=lambda c: not c.get("local")) if c.get("uri")]
    for url in dict.fromkeys(tries):
        try:
            req = urllib.request.Request(url + "/identity", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=4) as r:
                if res["clientIdentifier"] in r.read().decode(errors="replace"):
                    return url
        except Exception:
            continue
    return None


def finish_signin(tok, server_id=None):
    servers = owned_servers(tok)
    if not servers:
        raise RuntimeError("This Plex account doesn't run a server. Sign in with the account that owns your Plex server.")
    pick = next((s for s in servers if s["clientIdentifier"] == server_id), None) or servers[0]
    url = reachable(pick)
    if not url:
        raise RuntimeError(f"Signed in, but this clock can't reach {pick.get('name', 'the Plex server')}. Is it on the same network?")
    user = tv("/api/v2/user", tok)
    with LOCK:
        sec = load("secrets.json", {})
        sec.update(plex_token=tok, plex_url=url, plex_machine_id=pick["clientIdentifier"],
                   plex_public_host=urllib.parse.urlparse(url).hostname, plex_server_name=pick.get("name", ""),
                   plex_account=user.get("title") or user.get("username") or "",
                   plex_servers=[{"id": s["clientIdentifier"], "name": s.get("name", "")} for s in servers])
        save("secrets.json", sec)
    on_change()


def home_users():
    tok = load("secrets.json", {}).get("plex_token")
    if not tok:
        return []
    try:
        return [u.get("title", "") for u in tv("/api/v2/home/users", tok).get("users", [])]
    except Exception:
        return []


def disconnect():
    player_off()
    shutil.rmtree(os.path.dirname(SETTINGS), ignore_errors=True)  # Plexamp signs in again next time
    with LOCK:
        sec = load("secrets.json", {})
        for k in [k for k in sec if k.startswith("plex_") and k != "plex_client_id"]:
            sec.pop(k)
        save("secrets.json", sec)
    on_change()


# ---------- Plexamp on this clock ----------
def systemctl(*args, timeout=30):
    uid = os.getuid()
    env = dict(os.environ, XDG_RUNTIME_DIR=f"/run/user/{uid}", DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{uid}/bus")
    try:
        r = subprocess.run(["systemctl", "--user", *args], env=env, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stdout or r.stderr).strip()
    except Exception as e:
        return False, str(e)


def installed():
    return os.path.exists(NODE) and os.path.exists(os.path.join(APP, "js", "index.js"))


def claimed():
    return os.path.exists(os.path.join(SETTINGS, "%40Plexamp%3Auser%3Atoken"))


def answering():
    try:
        with urllib.request.urlopen(PLAYER + "/resources", timeout=2):
            return True
    except Exception:
        return False


def set_player(url):
    kid = first_kid()
    if not kid:
        return
    with LOCK:
        cfg = load("config.json", {})
        if cfg.get("kids", {}).get(kid, {}).get("player", "") != url:
            cfg["kids"][kid]["player"] = url
            save("config.json", cfg)


def fetch(url, dest, sha256=None, limit=400 * 1024 * 1024):
    h = hashlib.sha256()
    n = 0
    req = urllib.request.Request(url, headers={"User-Agent": "kidclock"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as out:
        while chunk := r.read(1 << 16):
            n += len(chunk)
            if n > limit:
                raise RuntimeError("download too big")
            h.update(chunk)
            out.write(chunk)
    if sha256 and h.hexdigest() != sha256:
        raise RuntimeError("the download was damaged")


def safe_extract(tar, dest, strip=1):
    """Regular files, folders and symlinks that stay inside dest; the top folder is dropped."""
    root = os.path.realpath(dest)
    for m in tar.getmembers():
        parts = m.name.split("/")[strip:]
        if not parts or not parts[0] or ".." in parts or m.name.startswith("/"):
            continue
        target = os.path.join(root, *parts)
        if m.isdir():
            os.makedirs(target, exist_ok=True)
        elif m.isfile():
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with tar.extractfile(m) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
        elif m.issym():
            link = os.path.realpath(os.path.join(os.path.dirname(target), m.linkname))
            if link.startswith(root + os.sep) and not os.path.lexists(target):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.symlink(m.linkname, target)


def node_arch():
    return {"aarch64": "arm64", "arm64": "arm64", "armv7l": "armv7l", "x86_64": "x64"}.get(platform.machine())


def node_major():
    """The Node line this Plexamp was built for (Node 20 today; the wrong one fails with "Module did
    not self-register"), read from its audio module, so a future Plexamp gets the Node it needs."""
    sub = {"arm64": "linux-arm64", "armv7l": "linux-arm", "x64": "linux-x64"}.get(node_arch(), "")
    try:
        with open(os.path.join(APP, "treble", sub, "treble.node"), "rb") as f:
            abi = {int(x) for x in re.findall(rb"node_register_module_v(\d+)", f.read())}
    except OSError:
        abi = set()
    return next((ABI_TO_NODE[a] for a in abi if a in ABI_TO_NODE), 20)


def node_ok(major):
    try:
        with open(os.path.join(NODE_DIR, "MAJOR")) as f:
            return os.path.exists(NODE) and f.read().strip() == str(major)
    except OSError:
        return False


def install():
    if shutil.disk_usage(HOME).free < NEEDS_MB * 1024 * 1024:
        raise RuntimeError(f"Not enough room on the SD card. Music needs about {NEEDS_MB} MB free.")
    arch = node_arch()
    if not arch:
        raise RuntimeError(f"Plexamp doesn't run on this kind of computer ({platform.machine()}).")
    tmp = os.path.join(HOME, ".plexamp-download")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        JOB["message"] = "Downloading Plexamp (1 of 2)…"
        with urllib.request.urlopen(f"{PLEXAMP_DL}/version.json", timeout=30) as r:
            info = json.load(r)
        url = info.get("updateUrl", "")
        if not re.fullmatch(re.escape(PLEXAMP_DL) + r"/Plexamp-Linux-headless-v[\d.]+\.tar\.bz2", url):
            raise RuntimeError("Plex's download page looks different than expected, so nothing was installed.")
        fetch(url, os.path.join(tmp, "plexamp.tar.bz2"))
        JOB["message"] = "Unpacking Plexamp…"
        new = APP + ".new"
        shutil.rmtree(new, ignore_errors=True)
        os.makedirs(new)
        with tarfile.open(os.path.join(tmp, "plexamp.tar.bz2"), "r:bz2") as t:
            safe_extract(t, new)
        if not os.path.exists(os.path.join(new, "js", "index.js")):
            raise RuntimeError("The Plexamp download didn't have what it should.")
        with open(os.path.join(new, "VERSION"), "w") as f:
            f.write(str(info.get("latestVersion", "")))
        old = APP + ".old"
        shutil.rmtree(old, ignore_errors=True)
        if os.path.exists(APP):
            os.replace(APP, old)
        os.replace(new, APP)
        shutil.rmtree(old, ignore_errors=True)
        major = node_major()
        if not node_ok(major):
            JOB["message"] = f"Downloading Node {major} (2 of 2)…"
            base = f"{NODE_DL}/latest-v{major}.x"
            with urllib.request.urlopen(f"{base}/SHASUMS256.txt", timeout=30) as r:
                sums = r.read().decode()
            m = re.search(rf"^([0-9a-f]{{64}})\s+(node-v{major}\.\d+\.\d+-linux-{arch}\.tar\.xz)$", sums, re.M)
            if not m:
                raise RuntimeError(f"Couldn't find Node {major} for this clock.")
            fetch(f"{base}/{m.group(2)}", os.path.join(tmp, "node.tar.xz"), sha256=m.group(1))
            with tarfile.open(os.path.join(tmp, "node.tar.xz"), "r:xz") as t:
                member = next(x for x in t.getmembers() if x.name.endswith("/bin/node") and x.isfile())
                os.makedirs(NODE_DIR, exist_ok=True)
                with t.extractfile(member) as src, open(NODE + ".new", "wb") as out:
                    shutil.copyfileobj(src, out)
            os.chmod(NODE + ".new", 0o755)
            os.replace(NODE + ".new", NODE)
            with open(os.path.join(NODE_DIR, "MAJOR"), "w") as f:
                f.write(str(major))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def write_unit():
    d = os.path.expanduser("~/.config/systemd/user")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, UNIT), "w") as f:
        f.write(f"""[Unit]
Description=Kid clock music (Plexamp headless)
After=pipewire.service wireplumber.service network-online.target

[Service]
WorkingDirectory={APP}
EnvironmentFile=-{CLAIM}
ExecStart={NODE} {APP}/js/index.js
Restart=always
RestartSec=5
Nice=5
MemoryMax=450M

[Install]
WantedBy=default.target
""")
    systemctl("daemon-reload")


def player_name():
    kid = first_kid()
    name = load("config.json", {}).get("kids", {}).get(kid, {}).get("name", "") if kid else ""
    name = re.sub(r"[^\w' -]", "", name)[:24].strip()
    return f"{name}'s clock" if name else "Kid clock"


def claim():
    tok = load("secrets.json", {}).get("plex_token")
    if not tok:
        raise RuntimeError("Connect Plex first.")
    code = tv("/api/claim/token.json", tok).get("token", "")
    if not re.fullmatch(r"claim-[\w-]+", code):
        raise RuntimeError("Plex didn't give a sign-in code for the player.")
    fd = os.open(CLAIM, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"PLEXAMP_CLAIM_TOKEN={code}\nPLEXAMP_PLAYER_NAME={player_name()}\n")


def player_on():
    try:
        JOB.update(busy=True, state="working", message="Getting ready…")
        if not installed():
            install()
        write_unit()
        if not claimed():
            JOB["message"] = "Signing the player in to Plex…"
            claim()
        systemctl("enable", UNIT)
        ok, out = systemctl("restart", UNIT)
        if not ok:
            raise RuntimeError(f"The player didn't start: {out[:200]}")
        JOB["message"] = "Starting the player…"
        for _ in range(60):
            if answering() and claimed():
                break
            time.sleep(2)
        else:
            raise RuntimeError("The player started but didn't answer. Try again in a minute.")
        set_player(PLAYER)
        on_change()
        JOB.update(state="on", message="Music is on ✓ Playlists you share with the kid in Plex show up behind 🎵 within a few minutes.")
    except Exception as e:
        JOB.update(state="error", message=str(e))
    finally:
        if os.path.exists(CLAIM):
            os.remove(CLAIM)  # a claim code works once; never leave it lying around
        JOB["busy"] = False


def player_off():
    systemctl("disable", "--now", UNIT)
    set_player("")
    JOB.update(state="off", message="")


def status():
    sec = load("secrets.json", {})
    on = bool(load("config.json", {}).get("kids", {}).get(first_kid() or "", {}).get("player"))
    player = {"installed": installed(), "on": on, "busy": JOB["busy"],
              "state": JOB["state"] or ("on" if on else "off"), "message": JOB["message"]}
    if on and not JOB["busy"]:
        player["answering"] = answering()
    try:
        player["version"] = open(os.path.join(APP, "VERSION")).read().strip()
    except OSError:
        pass
    kid = first_kid()
    cfg = load("config.json", {}).get("kids", {}).get(kid or "", {})
    return {"connected": bool(sec.get("plex_token")), "server": sec.get("plex_server_name", ""),
            "account": sec.get("plex_account", ""), "servers": sec.get("plex_servers", []),
            "server_id": sec.get("plex_machine_id", ""),
            "signin": {"code": PIN.get("code"), "error": PIN.get("error", "")} if PIN else None,
            "kid": kid, "kid_name": cfg.get("name", kid), "plex_user": cfg.get("plex_user", ""),
            "home_users": home_users() if sec.get("plex_token") else [], "player": player}


# ---------- the parent page's calls (it has already checked the PIN) ----------
def handle_get(h, u, q, send):
    if not STANDALONE or u.path != "/api/admin/plex":
        return False
    return send(status()) or True


def handle_post(h, u, data, send):
    if not STANDALONE or not u.path.startswith("/api/admin/plex"):
        return False
    p = u.path
    try:
        if p == "/api/admin/plex/connect":
            return send({"ok": True, **start_signin()}) or True
        if p == "/api/admin/plex/server":
            tok = load("secrets.json", {}).get("plex_token")
            if not tok:
                return send({"error": "Connect Plex first."}, 400) or True
            finish_signin(tok, str(data.get("id", "")))
            return send({"ok": True}) or True
        if p == "/api/admin/plex/kid-user":
            kid = first_kid()
            if not kid:
                return send({"error": "Set the clock up first."}, 400) or True
            user = str(data.get("user", ""))[:60]
            if user and user not in home_users():
                return send({"error": "That isn't a profile on this Plex account."}, 400) or True
            with LOCK:
                cfg = load("config.json", {})
                cfg["kids"][kid]["plex_user"] = user
                save("config.json", cfg)
            on_change()
            return send({"ok": True}) or True
        if p == "/api/admin/plex/disconnect":
            disconnect()
            return send({"ok": True}) or True
        if p == "/api/admin/plex/player":
            if data.get("on"):
                if JOB["busy"]:
                    return send({"ok": True, "message": JOB["message"]}) or True
                if not load("secrets.json", {}).get("plex_token"):
                    return send({"error": "Connect Plex first."}, 400) or True
                JOB.update(busy=True, state="working", message="Getting ready…")
                threading.Thread(target=player_on, daemon=True).start()
                return send({"ok": True, "message": JOB["message"]}) or True
            if JOB["busy"]:
                return send({"error": "Wait until the player has finished setting up."}, 409) or True
            player_off()
            return send({"ok": True}) or True
    except Exception as e:
        return send({"error": str(e)}, 502) or True
    return send({"error": "not found"}, 404) or True
