"""Music and cartoons on a standalone clock, end to end against a pretend Plex.

Starts the real server in standalone mode with a pretend plex.tv, Plex server, Plexamp download,
Node download and systemctl, then walks the parent page's steps: connect, pick a profile, turn
music on (download, sign the player in, start it), turn it off, disconnect.
python3 -m unittest discover tests
"""
import hashlib, io, json, os, shutil, socket, subprocess, sys, tarfile, tempfile, threading, time, unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCH = {"aarch64": "arm64", "arm64": "arm64", "armv7l": "armv7l", "x86_64": "x64"}.get(os.uname().machine, "x64")
TREBLE = {"arm64": "linux-arm64", "armv7l": "linux-arm", "x64": "linux-x64"}[ARCH]


def jload(path):
    with open(path) as f:
        return json.load(f)


def read(path):
    with open(path) as f:
        return f.read()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tarball(mode, files, links=()):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as t:
        for name, body in files.items():
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(body), 0o755
            t.addfile(ti, io.BytesIO(body))
        for name, target in links:
            ti = tarfile.TarInfo(name)
            ti.type, ti.linkname = tarfile.SYMTYPE, target
            t.addfile(ti)
    return buf.getvalue()


NODE_TAR = tarball("w:xz", {f"node-v20.99.1-linux-{ARCH}/bin/node": b"#!/bin/sh\n", f"node-v20.99.1-linux-{ARCH}/README.md": b"x"})
PLEXAMP_TAR = tarball("w:bz2", {"plexamp/js/index.js": b"// plexamp", "plexamp/../../escape.txt": b"no",
                                 f"plexamp/treble/{TREBLE}/treble.node": b"\x7fELF...node_register_module_v115..."},
                      links=[("plexamp/evil", "/etc/passwd"), ("plexamp/js/ok", "index.js")])


class FakePlex(BaseHTTPRequestHandler):
    log_message = lambda *a: None
    polls = 0

    def send(self, obj, code=200, raw=None, ctype="application/json"):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        p = self.path.split("?")[0]
        if p == "/api/v2/pins":
            return self.send({"id": 7, "code": "KQ4Z"})
        if p.startswith("/api/v2/home/users/") and p.endswith("/switch"):
            return self.send({"authToken": "kid-token"})
        self.send({}, 404)

    def do_GET(self):
        p, base = self.path.split("?")[0], f"http://127.0.0.1:{self.server.server_port}"
        tok = self.headers.get("X-Plex-Token")
        if p == "/api/v2/pins/7":
            FakePlex.polls += 1
            return self.send({"authToken": "owner-token" if FakePlex.polls > 1 else None})
        if p == "/api/v2/resources":
            if not tok:
                return self.send({}, 401)
            return self.send([
                {"name": "Shared one", "clientIdentifier": "other", "provides": "server", "owned": False, "connections": []},
                {"name": "Tokyo7", "clientIdentifier": "mid-1", "provides": "server", "owned": True, "accessToken": tok,
                 "connections": [{"protocol": "https", "address": "127.0.0.1", "port": self.server.server_port,
                                  "uri": "https://127-0-0-1.nope.plex.direct:1", "local": True, "relay": False}]}])
        if p == "/identity":
            return self.send({"MediaContainer": {"machineIdentifier": "mid-1"}})
        if p == "/api/v2/user":
            return self.send({"title": "Parent"})
        if p == "/api/v2/home/users":
            return self.send({"users": [{"title": "Parent", "uuid": "u0"}, {"title": "Rory", "uuid": "u1"}]})
        if p == "/api/v2/shared_sources/received":
            return self.send([])
        if p == "/api/claim/token.json":
            return self.send({"token": "claim-abc123"} if tok == "owner-token" else {}, 200 if tok else 401)
        if p == "/headless/version.json":
            return self.send({"latestVersion": "4.13.2", "updateUrl": f"{base}/headless/Plexamp-Linux-headless-v4.13.2.tar.bz2"})
        if p == "/headless/Plexamp-Linux-headless-v4.13.2.tar.bz2":
            return self.send(None, raw=PLEXAMP_TAR, ctype="application/octet-stream")
        if p == "/node/latest-v20.x/SHASUMS256.txt":
            sha = hashlib.sha256(NODE_TAR).hexdigest()
            return self.send(None, raw=f"{'0' * 64}  node-v20.99.1-linux-s390x.tar.xz\n{sha}  node-v20.99.1-linux-{ARCH}.tar.xz\n".encode(), ctype="text/plain")
        if p == f"/node/latest-v20.x/node-v20.99.1-linux-{ARCH}.tar.xz":
            return self.send(None, raw=NODE_TAR, ctype="application/octet-stream")
        self.send({}, 404)


# Stands in for systemctl --user: "restart" starts a pretend Plexamp that signs in with the claim
# code (if the env file has one) and answers on the player port.
FAKE_SYSTEMCTL = r'''#!/usr/bin/env python3
import os, sys, json, subprocess
args = [a for a in sys.argv[1:] if a != "--user"]
log = os.path.join(os.environ["HOME"], "systemctl.log")
open(log, "a").write(" ".join(args) + "\n")
if args[:1] == ["restart"]:
    home = os.environ["HOME"]
    claim = {}
    env = os.path.join(home, "kidclock", "plexamp-claim.env")
    if os.path.exists(env):
        claim = dict(l.split("=", 1) for l in open(env).read().splitlines() if "=" in l)
    subprocess.Popen([sys.executable, os.path.join(os.path.dirname(__file__), "fakeplexamp.py"), json.dumps(claim)],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
'''
FAKE_PLEXAMP = r'''import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
claim = json.loads(sys.argv[1])
settings = os.path.join(os.environ["HOME"], ".local/share/Plexamp/Settings")
os.makedirs(settings, exist_ok=True)
if claim.get("PLEXAMP_CLAIM_TOKEN") == "claim-abc123":
    open(os.path.join(settings, "%40Plexamp%3Auser%3Atoken"), "w").write("device-token")
    open(os.path.join(os.environ["HOME"], "player-name"), "w").write(claim.get("PLEXAMP_PLAYER_NAME", ""))
class H(BaseHTTPRequestHandler):
    log_message = lambda *a: None
    def do_GET(self):
        body = b'<MediaContainer><Timeline type="music" state="stopped"/></MediaContainer>'
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
HTTPServer(("127.0.0.1", int(os.environ["FAKE_PLAYER_PORT"])), H).serve_forever()
'''


class StandaloneMusic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        home = os.path.join(cls.tmp, "home")
        cls.home, cls.k = home, os.path.join(home, "kidclock")
        data = os.path.join(cls.k, "data")
        os.makedirs(data)
        bin_ = os.path.join(cls.tmp, "bin")
        os.makedirs(bin_)
        with open(os.path.join(bin_, "systemctl"), "w") as f:
            f.write(FAKE_SYSTEMCTL)
        os.chmod(os.path.join(bin_, "systemctl"), 0o755)
        with open(os.path.join(bin_, "fakeplexamp.py"), "w") as f:
            f.write(FAKE_PLEXAMP)
        for name, obj in (("config.json", {"setup_done": True, "parent_pin": "2468",
                                           "kids": {"rory": {"name": "Rory", "player": "", "cartoons": {"enabled": False}}}}),
                          ("secrets.json", {})):
            with open(os.path.join(data, name), "w") as f:
                json.dump(obj, f)
        cls.plex = ThreadingHTTPServer(("127.0.0.1", 0), FakePlex)
        threading.Thread(target=cls.plex.serve_forever, daemon=True).start()
        pbase = f"http://127.0.0.1:{cls.plex.server_port}"
        cls.port, cls.player_port = free_port(), free_port()
        env = dict(os.environ, HOME=home, PATH=bin_ + os.pathsep + os.environ["PATH"], KIDCLOCK_STANDALONE="1",
                   KIDCLOCK_DATA=data, PORT=str(cls.port), KIDCLOCK_SYS="/bin/false", KID="",
                   KIDCLOCK_URL=f"http://127.0.0.1:{cls.port}", KIDCLOCK_PLEX_TV=pbase,
                   KIDCLOCK_PLEXAMP_DL=pbase + "/headless", KIDCLOCK_NODE_DL=pbase + "/node",
                   KIDCLOCK_PLEXAMP_URL=f"http://127.0.0.1:{cls.player_port}", FAKE_PLAYER_PORT=str(cls.player_port),
                   KIDCLOCK_PLEX_API=pbase, PYTHONUNBUFFERED="1")
        cls.log = open(os.path.join(cls.tmp, "server.log"), "w")
        cls.srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "server.py")], env=env, stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/api/clock", timeout=1)
                break
            except Exception:
                time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate(); cls.srv.wait()
        subprocess.run(["pkill", "-f", "fakeplexamp.py"])
        cls.plex.shutdown()
        cls.log.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())

    def wait_for(self, check, seconds=20):
        for _ in range(seconds * 5):
            s = self.call("/api/admin/plex")
            if check(s):
                return s
            time.sleep(0.2)
        self.fail(f"gave up waiting; last status {s}")

    def test_all(self):
        s = self.call("/api/admin/plex")
        self.assertFalse(s["connected"])
        self.assertEqual(self.call("/api/admin/plex/player", {"on": True}).get("error"), "Connect Plex first.")

        # Connect: a code for plex.tv/link, then the clock finds the owned server by itself
        r = self.call("/api/admin/plex/connect", {})
        self.assertEqual((r["code"], r["url"]), ("KQ4Z", "https://plex.tv/link"))
        s = self.wait_for(lambda s: s["connected"])
        self.assertEqual((s["server"], s["account"], s["servers"]), ("Tokyo7", "Parent", [{"id": "mid-1", "name": "Tokyo7"}]))
        self.assertEqual(s["home_users"], ["Parent", "Rory"])
        sec = jload(os.path.join(self.k, "data", "secrets.json"))
        self.assertEqual(sec["plex_url"], f"http://127.0.0.1:{self.plex.server_port}")  # plain http on the home network
        self.assertEqual(sec["plex_machine_id"], "mid-1")
        self.assertEqual(self.call("/api/admin")["plex"], True)
        self.assertNotIn("owner-token", json.dumps(self.call("/api/admin/plex")))  # the token never reaches the page

        # The kid's profile
        self.assertIn("error", self.call("/api/admin/plex/kid-user", {"user": "Nobody"}))
        self.assertTrue(self.call("/api/admin/plex/kid-user", {"user": "Rory"})["ok"])
        self.assertEqual(self.call("/api/admin/plex")["plex_user"], "Rory")

        # Music on: Node + Plexamp downloaded, player signed in with a claim code, started, kid's player set
        self.assertTrue(self.call("/api/admin/plex/player", {"on": True})["ok"])
        s = self.wait_for(lambda s: not s["player"]["busy"], 40)
        self.assertEqual(s["player"]["state"], "on", s["player"]["message"])
        self.assertTrue(s["player"]["on"] and s["player"]["installed"])
        self.assertEqual(s["player"]["version"], "4.13.2")
        self.assertTrue(os.path.exists(os.path.join(self.k, "plexamp-node", "node")))
        self.assertEqual(read(os.path.join(self.k, "plexamp-node", "MAJOR")), "20")  # from Plexamp's own audio module
        self.assertTrue(os.path.exists(os.path.join(self.k, "plexamp", "js", "index.js")))
        self.assertTrue(os.path.islink(os.path.join(self.k, "plexamp", "js", "ok")))
        self.assertFalse(os.path.lexists(os.path.join(self.k, "plexamp", "evil")))       # link out of the folder: dropped
        self.assertFalse(os.path.exists(os.path.join(self.k, "escape.txt")))             # path out of the folder: dropped
        self.assertFalse(os.path.exists(os.path.join(self.k, "plexamp-claim.env")))      # the claim code is gone
        self.assertEqual(read(os.path.join(self.home, "player-name")), "Rory's clock")
        unit = read(os.path.join(self.home, ".config/systemd/user/kidclock-plexamp.service"))
        self.assertIn(f"ExecStart={self.k}/plexamp-node/node {self.k}/plexamp/js/index.js", unit)
        cfg = jload(os.path.join(self.k, "data", "config.json"))
        self.assertEqual(cfg["kids"]["rory"]["player"], f"http://127.0.0.1:{self.player_port}")
        self.assertEqual(self.call("/api/music/now?kid=rory")["state"], "stopped")  # the kid's screen reaches the player

        # Off, then on again: no download, no new claim
        self.assertTrue(self.call("/api/admin/plex/player", {"on": False})["ok"])
        self.assertEqual(jload(os.path.join(self.k, "data", "config.json"))["kids"]["rory"]["player"], "")
        subprocess.run(["pkill", "-f", "fakeplexamp.py"]); time.sleep(0.5)
        self.call("/api/admin/plex/player", {"on": True})
        s = self.wait_for(lambda s: not s["player"]["busy"], 30)
        self.assertEqual(s["player"]["state"], "on", s["player"]["message"])
        log = read(os.path.join(self.home, "systemctl.log"))
        self.assertIn("disable --now kidclock-plexamp.service", log)
        self.assertEqual(log.count("restart kidclock-plexamp.service"), 2)

        # Disconnect: Plex keys gone, player stopped, Plexamp signed out
        self.assertTrue(self.call("/api/admin/plex/disconnect", {})["ok"])
        sec = jload(os.path.join(self.k, "data", "secrets.json"))
        self.assertEqual([k for k in sec if k.startswith("plex_")], ["plex_client_id"])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local/share/Plexamp")))
        self.assertFalse(self.call("/api/admin/plex")["connected"])


if __name__ == "__main__":
    unittest.main()
