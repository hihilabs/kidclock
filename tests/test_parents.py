"""The parents' app: /parents and /api/admin/family on a home server with two linked clocks,
one answering (a pretend clock) and one switched off.
python3 -m unittest discover tests
"""
import json, os, socket, subprocess, sys, tempfile, threading, time, unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeClock(BaseHTTPRequestHandler):
    """Aurora's clock, as a linked clock sees it."""
    log_message = lambda *a: None
    seen_cookie = None

    def do_GET(self):
        if self.path == "/api/admin/status":
            FakeClock.seen_cookie = self.headers.get("Cookie")
            body = json.dumps({"id": "aaaaaaaaaaaa", "name": "Aurora's clock", "role": "clock", "version": "0.6.0", "address": "http://192.168.8.133:8790",
                               "kids": [{"key": "aurora", "name": "Aurora", "music": {"set_up": False, "on": False, "answering": False},
                                         "cartoons": {"on": True, "from": "07:00", "until": "19:30", "minutes": 60, "used": 5, "ok_now": True},
                                         "max_volume": 60, "output": "Speaker plug or built-in"}]}).encode()
            self.send_response(200)
        else:
            body = b"{}"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Parents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        data = os.path.join(cls.tmp, "data")
        os.makedirs(data)
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeClock)
        threading.Thread(target=cls.fake.serve_forever, daemon=True).start()
        dead = free_port()
        with open(os.path.join(data, "config.json"), "w") as f:
            json.dump({"kids": {"dj": {"name": "DJ", "color": "#3a7", "max_volume": 40, "cartoons": {"enabled": False}},
                                "aurora": {"name": "Aurora"}}}, f)
        with open(os.path.join(data, "clock.json"), "w") as f:
            json.dump({"id": "bbbbbbbbbbbb"}, f)
        with open(os.path.join(data, "links.json"), "w") as f:
            json.dump([{"id": "aaaaaaaaaaaa", "name": "Aurora's clock", "url": f"http://127.0.0.1:{cls.fake.server_port}", "out": "tok-out", "in": "tok-in"},
                       {"id": "cccccccccccc", "name": "Spare clock", "url": f"http://127.0.0.1:{dead}", "out": "x", "in": "y"}], f)
        cls.port = free_port()
        env = dict(os.environ, KIDCLOCK_DATA=data, PORT=str(cls.port), KID="", KIDCLOCK_URL="", KIDCLOCK_STANDALONE="",
                   KIDCLOCK_LAN="192.168.8.10", PYTHONUNBUFFERED="1")
        cls.log = open(os.path.join(cls.tmp, "server.log"), "w")
        cls.srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "server.py")], env=env, stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/api/clock", timeout=1)
                break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate()
        cls.srv.wait()
        cls.fake.shutdown()
        cls.log.close()

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=15) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def test_page_and_manifest(self):
        code, ctype, body = self.get("/parents")
        self.assertEqual(code, 200)
        self.assertIn(b"Kid clocks", body)
        self.assertIn(b"/parents.webmanifest", body)
        code, _, body = self.get("/parents.webmanifest")
        self.assertEqual(json.loads(body)["start_url"], "/parents")

    def test_family(self):
        _, _, body = self.get("/api/admin/family")
        devs = json.loads(body)["devices"]
        self.assertEqual([d["name"] for d in devs], ["Home server", "Aurora's clock", "Spare clock"])
        home, aurora, spare = devs
        self.assertTrue(home["this"])
        self.assertEqual(home["role"], "home")
        self.assertEqual(home["address"], "http://192.168.8.10:8790")
        dj = next(k for k in home["kids"] if k["key"] == "dj")
        self.assertFalse(dj["cartoons"]["on"])
        self.assertEqual(dj["max_volume"], 40)
        self.assertFalse(dj["music"]["on"])
        self.assertTrue(aurora["online"])
        self.assertEqual(aurora["kids"][0]["name"], "Aurora")
        self.assertEqual(FakeClock.seen_cookie, "kc_admin=tok-out")  # asked with the link's own token
        self.assertFalse(spare["online"])
        self.assertEqual(aurora["wifi"], "http://192.168.8.133:8790")  # for a phone that's only on the home Wi-Fi

    def test_wifi_address_is_a_home_one(self):
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import parents
        self.assertEqual(parents.wifi("http://192.168.8.133:8790"), "http://192.168.8.133:8790")
        for bad in ("http://100.101.1.2:8790", "http://8.8.8.8:8790", "http://127.0.0.1:8790", "javascript:alert(1)", "http://192.168.8.133:8790/x", None):
            self.assertEqual(parents.wifi(bad), "", bad)

    def test_home_screen_icons_exist(self):
        icons = [i["src"] for i in json.loads(self.get("/parents.webmanifest")[2])["icons"]] + ["/parents-icon-180.png"]
        for src in icons:
            self.assertEqual(self.get(src)[0], 200, src)

    def test_status_is_parents_only_once_a_pin_is_set(self):
        code, _, _ = self.get("/api/admin/status")  # no PIN on this home server yet: open, like /admin
        self.assertEqual(code, 200)
        path = os.path.join(self.tmp, "data", "config.json")
        cfg = json.load(open(path))
        json.dump({**cfg, "parent_pin": "2468"}, open(path, "w"))
        try:
            for p in ("/api/admin/status", "/api/admin/family"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.get(p)
                self.assertEqual(e.exception.code, 401)
        finally:
            json.dump(cfg, open(path, "w"))

if __name__ == "__main__":
    unittest.main()
