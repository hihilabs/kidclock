"""Stories from Audiobookshelf. python3 -m unittest discover tests"""
import json, os, shutil, sys, tempfile, threading, unittest, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_abs
import stories


class Stories(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        def load(name, default):
            try:
                with open(os.path.join(self.dir, name)) as f:
                    return json.load(f)
            except FileNotFoundError:
                return default
        def save(name, obj):
            with open(os.path.join(self.dir, name), "w") as f:
                json.dump(obj, f)
        stories.load, stories.save, stories.LOCK = load, save, threading.Lock()
        stories.kids_here = lambda: {"max": "Max", "sam": "Sam"}
        for d in (stories.BOOKS, stories.FAILED, stories.COVERS, stories.SESSIONS):
            d.clear()
        save("config.json", {"kids": {"max": {"name": "Max"}, "sam": {"name": "Sam"}}})
        self.srv, self.abs = fake_abs.serve()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        shutil.rmtree(self.dir)

    def connect(self, **kw):
        return stories.connect(kw.get("url", self.url), kw.get("user", "admin"), kw.get("pw", "secret"), stories.kids_here())

    def test_connect_makes_kid_logins_that_only_see_kids_books(self):
        r = self.connect()
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(r["made"]), ["max", "sam"])
        self.assertEqual(r["books"], 2)  # the grown-up thriller isn't tagged Kids
        sec = stories.load("secrets.json", {})
        self.assertEqual(sec["abs_url"], self.url)
        self.assertEqual(set(sec["abs_keys"]), {"max", "sam"})
        u = {x["username"]: x for x in self.abs.users.values()}["max"]
        self.assertEqual(u["type"], "user")
        self.assertFalse(u["permissions"]["accessAllTags"])
        self.assertFalse(u["permissions"]["download"])
        self.assertFalse(u["permissions"]["accessExplicitContent"])
        self.assertEqual(u["itemTagsSelected"], ["Kids"])
        self.assertTrue(u["isActive"])
        self.assertEqual([b["title"] for b in stories.books("max")], ["Peter Pan", "The Velveteen Rabbit"])

    def test_connecting_again_reuses_the_logins(self):
        self.connect()
        r = self.connect()
        self.assertEqual(r["made"], [])
        self.assertEqual(sum(1 for u in self.abs.users.values() if u["username"] == "max"), 1)

    def test_password_is_not_kept(self):
        self.connect()
        with open(os.path.join(self.dir, "secrets.json")) as f:
            self.assertNotIn("secret", f.read())

    def test_connect_explains_what_went_wrong(self):
        with self.assertRaisesRegex(ValueError, "can't reach"):
            self.connect(url="http://127.0.0.1:9")
        with self.assertRaisesRegex(ValueError, "didn't take"):
            self.connect(pw="wrong")
        with self.assertRaisesRegex(ValueError, "web address"):
            self.connect(url="http://")
        self.abs.users["u-kid"] = {"id": "u-kid", "username": "plain", "type": "user", "password": "pw", "isActive": True,
                                   "permissions": {"accessAllTags": True}, "itemTagsSelected": [], "progress": {}}
        with self.assertRaisesRegex(ValueError, "isn't an Audiobookshelf admin"):
            self.connect(user="plain", pw="pw")
        self.abs.users["u-adult"] = {"id": "u-adult", "username": "sam", "type": "admin", "password": "x", "isActive": True,
                                     "permissions": {}, "itemTagsSelected": [], "progress": {}}
        with self.assertRaisesRegex(ValueError, "isn't a kid's"):
            self.connect()
        self.assertFalse(stories.load("secrets.json", {}).get("abs_keys"))

    def test_address_without_http_is_fine(self):
        r = self.connect(url=self.url.replace("http://", "") + "/")
        self.assertTrue(r["ok"])
        self.assertEqual(stories.load("secrets.json", {})["abs_url"], self.url)

    def test_play_sync_and_place_kept(self):
        self.connect()
        s = stories.play("max", "book-a")
        self.assertEqual(s["title"], "Peter Pan")
        self.assertEqual(len(s["tracks"]), 3)
        self.assertEqual(s["tracks"][1]["start"], 12)
        self.assertTrue(s["tracks"][0]["url"].startswith("/api/stories/audio?kid=max&id=book-a&ino="))
        self.assertEqual([c["title"] for c in s["chapters"]], ["Chapter 1", "Chapter 2", "Chapter 3"])
        stories.sync("max", s["session"], 15.5, 15, title="Peter Pan", chapter="Chapter 2")
        b = next(b for b in stories.books("max") if b["id"] == "book-a")
        self.assertEqual(b["at"], 16)
        self.assertGreater(b["progress"], 0.4)
        again = stories.play("max", "book-a")
        self.assertEqual(again["time"], 15.5)  # picks up where they were
        t = stories.today("max")
        self.assertEqual((t["title"], t["chapter"]), ("Peter Pan", "Chapter 2"))

    def test_shelf_puts_started_books_first_and_hides_what_parents_hid(self):
        self.connect()
        s = stories.play("max", "book-b")
        stories.sync("max", s["session"], 5, 5)
        self.assertEqual([b["id"] for b in stories.shelf("max", {})], ["book-b", "book-a"])
        self.assertEqual([b["id"] for b in stories.shelf("max", {"stories": {"hidden": ["book-b"]}})], ["book-a"])
        stories.sync("max", s["session"], 12, 7, close=True)
        self.assertEqual([b["id"] for b in stories.shelf("max", {})], ["book-a", "book-b"])  # finished: last

    def test_a_forgotten_session_asks_for_a_new_one(self):
        self.connect()
        s = stories.play("max", "book-a")
        urllib.request.urlopen(urllib.request.Request(self.url + "/_test/forget-sessions", method="POST", data=b"{}"))
        with self.assertRaisesRegex(stories.NotReady, "session"):
            stories.sync("max", s["session"], 3, 3)
        with self.assertRaisesRegex(stories.NotReady, "session"):
            stories.sync("sam", "made-up", 3, 3)

    def test_kids_cant_use_each_others_sessions(self):
        self.connect()
        s = stories.play("max", "book-a")
        with self.assertRaises(stories.NotReady):
            stories.sync("sam", s["session"], 1, 1)

    def test_grown_up_books_cant_be_played(self):
        self.connect()
        with self.assertRaises(Exception):
            stories.play("max", "grown-1")

    def test_listening_adds_up_and_is_capped(self):
        self.connect()
        s = stories.play("max", "book-a")
        stories.sync("max", s["session"], 30, 30, title="Peter Pan")
        stories.sync("max", s["session"], 60, 30)
        stories.sync("max", s["session"], 61, 99999)  # a confused page can't log hours
        self.assertEqual(stories.today("max")["minutes"], round((30 + 30 + 600) / 60))

    def test_wrong_key_says_so(self):
        self.connect()
        sec = stories.load("secrets.json", {})
        sec["abs_keys"]["max"] = "nonsense"
        stories.save("secrets.json", sec)
        stories.BOOKS.clear()
        with self.assertRaisesRegex(stories.NotReady, "turned the clock's key down"):
            stories.books("max")

    def test_not_answering_doesnt_keep_the_page_waiting(self):
        self.connect()
        stories.BOOKS.clear()
        self.srv.shutdown(); self.srv.server_close()
        with self.assertRaisesRegex(stories.NotReady, "isn't answering"):
            stories.books("max", timeout=1)
        info = stories.admin_info("max", {})
        self.assertTrue(info["connected"])
        self.assertIn("isn't answering", info["error"])
        self.srv, self.abs = fake_abs.serve()  # for tearDown

    def test_settings_are_cleaned(self):
        self.assertEqual(stories.clean_settings(None), {"enabled": True, "sleep": 30, "hidden": []})
        self.assertEqual(stories.clean_settings({"enabled": False, "sleep": "999", "hidden": ["ok-1", "<script>", 5]}),
                         {"enabled": False, "sleep": 120, "hidden": ["ok-1", "5"]})
        self.assertEqual(stories.clean_settings({"sleep": -4})["sleep"], 0)

    def test_disconnect_forgets_the_keys(self):
        self.connect()
        stories.disconnect()
        self.assertFalse(stories.ready("max"))
        self.assertNotIn("abs_keys", stories.load("secrets.json", {}))

    def test_chapter_names_are_tidied(self):
        t = stories.tidy
        self.assertEqual(t("01 - IN WHICH WE ARE INTRODUCED TO WINNIE-THE-POOH AND SOME BEES, AND THE STORIES BEGIN"),
                         "In Which We Are Introduced to Winnie-the-Pooh and Some Bees, and the Stories Begin")
        self.assertEqual(t("00 - Introduction"), "Introduction")
        self.assertEqual(t("Chapter 1"), "Chapter 1")
        self.assertEqual(t("THE END"), "The End")
        self.assertEqual(t("12"), "12")
        self.assertEqual(t(""), "")

    def test_pi_address(self):
        f = stories.host_for_pi
        self.assertEqual(f("http://192.168.8.166:13378", "100.94.73.80"), "http://100.94.73.80:13378")
        self.assertEqual(f("http://172.17.0.1:13378", "100.94.73.80"), "http://100.94.73.80:13378")
        self.assertEqual(f("http://localhost:13378", "100.94.73.80"), "http://100.94.73.80:13378")
        self.assertEqual(f("http://100.94.73.80:13378", "100.1.2.3"), "http://100.94.73.80:13378")
        self.assertEqual(f("https://books.example.com", "100.94.73.80"), "https://books.example.com")
        self.assertEqual(f("http://192.168.1.5:13378", None), "http://192.168.1.5:13378")


if __name__ == "__main__":
    unittest.main()
