"""A standalone clock on its own. With no Discord, ntfy or linked clock it still tells the parents' app what the
kids said, and an update waits until the screen says it's a good moment."""
import json, os, socket, subprocess, sys, tempfile, time, unittest, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class News(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"setup_done": True, "parent_pin": "2468", "kids": {"sam": {"name": "Sam"}}}, f)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        env = dict(os.environ, KIDCLOCK_DATA=self.data, PORT=str(self.port), KID="", KIDCLOCK_URL="", KIDCLOCK_STANDALONE="1")
        self.srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "server.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.srv.wait)
        self.addCleanup(self.srv.terminate)
        for _ in range(100):
            try:
                self.ask("/api/clock")
                break
            except OSError:
                time.sleep(0.05)

    def ask(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_kid_message_reaches_the_app(self):
        cfg = self.ask("/api/config?kid=sam")
        self.assertTrue(cfg["can_message"])
        self.assertFalse(cfg["can_push"])  # so the clock doesn't promise a parent was buzzed
        self.assertTrue(self.ask("/api/kid-message", {"kid": "sam", "msg": "🙋 I need help"})["ok"])
        news = self.ask("/api/admin")["news"]
        self.assertEqual([(n["title"], n["text"]) for n in news], [("Sam says", "🙋 I need help")])

    def test_read_notes_and_linked_news_are_not_kept(self):
        self.ask("/api/admin/note", {"to": "sam", "text": "hi"})
        note = self.ask("/api/extras?kid=sam")["notes"][0]
        self.ask("/api/notes/read", {"kid": "sam", "id": note["id"]})
        self.ask("/api/admin/links/say", {"title": "Alex says", "message": "hi", "tags": "speech_balloon"})
        self.assertEqual(self.ask("/api/admin")["news"], [])

    def test_update_waits_for_the_screen(self):
        self.assertEqual(self.ask("/api/restart?screen=1"), {"wanted": False, "ready": False})
        self.assertFalse(self.ask("/api/restart", {"ready": True})["ready"])  # nobody asked
        self.assertEqual(self.ask("/api/restart", {"ask": True}), {"wanted": True, "ready": False})
        self.assertTrue(self.ask("/api/restart", {"ready": True})["ready"])
        self.assertEqual(self.ask("/api/restart", {"ask": False}), {"wanted": False, "ready": False})


if __name__ == "__main__":
    unittest.main()
