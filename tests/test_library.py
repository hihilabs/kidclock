"""The cartoon library: what's on the shelf, what a parent or the kid takes off it, and what plays next.
python3 -m unittest discover tests
"""
import os, re, sys, threading, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import library

ANIM = [{"tag": "Animation"}]


def eps(show, plan):
    """plan: {season: number of episodes}"""
    return [{"ratingKey": f"{show}{s}{n:02d}", "type": "episode", "title": f"{s}x{n}", "parentIndex": s, "index": n,
             "parentRatingKey": f"{show}{s}", "grandparentRatingKey": show, "duration": 600000}
            for s, count in plan.items() for n in range(1, count + 1)]


class Library(unittest.TestCase):
    def setUp(self):
        names = ["Apple Pals", "Galaxy Kids", "Galaxy Kids: Academy", "Galaxy Kids: Rebels", "Kite School", "Zoo Crew"]
        self.eps = {str(10 + i): eps(str(10 + i), {0: 1, 1: 3, 2: 2}) for i in range(len(names))}
        self.shows = [{"ratingKey": str(10 + i), "title": t, "thumb": f"/t/{i}", "Genre": ANIM} for i, t in enumerate(names)]
        self.shows.append({"ratingKey": "90", "title": "ギャラクシー", "slug": "galaxy-kids-visions", "Genre": ANIM, "leafCount": 0})
        self.eps["90"] = []
        self.news = {"ratingKey": "99", "title": "Late News", "Genre": [{"tag": "News"}], "leafCount": 1}
        self.films = [{"ratingKey": "70", "title": "Galaxy Kids The Movie", "type": "movie", "duration": 5400000, "Genre": ANIM},
                      {"ratingKey": "71", "title": "Heist", "type": "movie", "Genre": [{"tag": "Action"}]}]
        self.files = {"config.json": {"kids": {"rory": {"cartoons": {}}}}}
        library.load = lambda name, default: self.files.get(name, default)
        library.save = self.files.__setitem__
        library.LOCK, library.plex = threading.Lock(), self.plex
        library.art_url = lambda path, size: path
        library.RECENT.clear()

    def plex(self, path, tok=None, method="GET"):
        self.assertEqual(method, "GET")  # looking never changes anything in Plex
        mc = lambda items: {"MediaContainer": {"Metadata": items}}
        if path == "/library/sections":
            return {"MediaContainer": {"Directory": [{"key": "1", "type": "movie"}, {"key": "2", "type": "show"}, {"key": "3", "type": "artist"}]}}
        if path == "/library/sections/1/all":
            return mc(self.films)
        if path == "/library/sections/2/all":
            for s in self.shows:
                s["leafCount"] = len(self.eps[s["ratingKey"]])
                s["viewedLeafCount"] = sum(1 for e in self.eps[s["ratingKey"]] if e.get("viewCount"))
            return mc(self.shows + [self.news])
        rk, what = re.fullmatch(r"/library/metadata/(\d+)/?(\w*)", path).groups()
        if what == "allLeaves":
            return mc(self.eps[rk])
        every = [e for show in self.eps.values() for e in show]
        if what == "children" and rk in self.eps:
            seasons = {}
            for e in self.eps[rk]:
                s = seasons.setdefault(e["parentIndex"], {"ratingKey": e["parentRatingKey"], "type": "season", "index": e["parentIndex"], "leafCount": 0, "viewedLeafCount": 0})
                s["leafCount"] += 1
                s["viewedLeafCount"] += bool(e.get("viewCount"))
            return mc(list(seasons.values()))
        if what == "children":
            return mc([e for e in every if e["parentRatingKey"] == rk])
        return mc([e for e in every + [{"ratingKey": "990", "type": "episode", "grandparentRatingKey": "99"}] if e["ratingKey"] == rk])

    found = property(lambda self: library.animated("tok"))

    def hide(self, *titles, **more):
        self.files["config.json"]["kids"]["rory"]["cartoons"] = {"hide": list(titles), **more}

    def titles(self):
        s = library.shelf("rory", self.found)
        return [x["title"] for x in s["shows"] + s["films"]]

    def rk(self, item):
        return item and item["ratingKey"]

    def test_the_shelf_holds_animated_shows_and_films(self):
        self.assertEqual(self.titles(), ["Apple Pals", "Galaxy Kids", "Galaxy Kids: Academy", "Galaxy Kids: Rebels",
                                         "Kite School", "Zoo Crew", "Galaxy Kids The Movie"])

    def test_hidden_means_off_the_shelf_and_unplayable(self):
        self.hide("galaxy kids: rebels ", "Galaxy Kids The Movie")
        self.assertNotIn("Galaxy Kids: Rebels", self.titles())
        self.assertNotIn("Galaxy Kids The Movie", self.titles())
        for rk in ("13", "13101", "70"):  # the show, an episode of it, the film
            self.assertIsNone(library.chosen("rory", rk, self.found, "tok"), rk)
        self.assertIsNone(library.following("rory", "13101", self.found, "tok"))

    def test_nothing_outside_the_shelf_plays(self):
        for rk in ("99", "990", "71", "", "../10", "10/allLeaves"):
            self.assertIsNone(library.chosen("rory", rk, self.found, "tok"), rk)

    def test_movies_can_be_switched_off(self):
        self.hide(films=False)
        self.assertEqual(library.shelf("rory", self.found)["films"], [])
        self.assertIsNone(library.chosen("rory", "70", self.found, "tok"))

    def test_a_show_carries_on_where_they_are(self):
        play = lambda: self.rk(library.chosen("rory", "10", self.found, "tok"))
        self.assertEqual(play(), "10101")  # not the special
        self.eps["10"][1]["viewCount"] = 1
        self.assertEqual(play(), "10102")
        self.eps["10"][3]["viewOffset"] = 60000
        self.assertEqual(play(), "10103")  # half-watched first
        for i, e in enumerate(self.eps["10"]):
            e.update(viewCount=1, lastViewedAt=1000 - i)
        self.assertEqual(play(), "10202")  # all seen: the one from longest ago

    def test_next_walks_the_show_then_ends(self):
        seen, rk = [], "10102"
        while rk:
            rk = self.rk(library.following("rory", rk, self.found, "tok"))
            seen.append(rk)
        self.assertEqual(seen, ["10103", "10201", "10202", "10001", None])  # specials last

    def test_show_page_opens_on_their_season(self):
        show = self.shows[0]
        for e in self.eps["10"][1:4]:
            e["viewCount"] = 1
        page = library.show_page("rory", show, None, "tok")
        self.assertEqual(([s["label"] for s in page["seasons"]], page["season"]), (["1", "2", "⭐"], "102"))
        page = library.show_page("rory", show, "101", "tok")
        self.assertEqual([e["seen"] for e in page["episodes"]], [True] * 3)
        self.assertEqual(library.show_page("rory", show, "131", "tok")["season"], "102")  # another show's season

    def test_surprises_never_get_stuck(self):
        picks = [library.surprise("rory", self.found, "tok")["grandparentRatingKey"] for _ in range(200)]
        for a, b, c in zip(picks, picks[1:], picks[2:]):
            self.assertEqual(len({a, b, c}), 3)
        self.assertEqual(set(picks), {"10", "11", "12", "13", "14", "15"})

    def test_a_big_series_never_runs_one_after_another(self):
        for i in range(12):
            rk = str(40 + i)
            self.shows.append({"ratingKey": rk, "title": f"Planet {i}", "Genre": ANIM})
            self.eps[rk] = eps(rk, {1: 2})
        for i in range(10):  # a third of the shelf is one series
            rk = str(60 + i) if i != 9 else "80"
            self.shows.append({"ratingKey": rk, "title": f"Galaxy Kids: Part {i}", "Genre": ANIM})
            self.eps[rk] = eps(rk, {1: 2})
        self.shows[-1].update(title="ギャラクシー・二", slug="galaxy-kids-two")
        names = {s["ratingKey"]: library.family(s) for s in self.shows}
        picks = [names[library.surprise("rory", self.found, "tok")["grandparentRatingKey"]] for _ in range(300)]
        at = [i for i, f in enumerate(picks) if f == ("galaxy", "kids")]
        self.assertGreater(len(at), 20)                                # still in the mix
        self.assertGreaterEqual(min(b - a for a, b in zip(at, at[1:])), 3)  # but always spread out

    def test_a_family_is_the_start_of_the_name(self):
        self.assertEqual(library.family({"title": "The Looney Tunes Show"}), ("looney", "tunes"))
        self.assertEqual(library.family({"title": "ギャラクシー", "slug": "galaxy-kids-visions"}), ("galaxy", "kids"))

    def test_favorites_bring_the_star_and_more_of_its_show(self):
        star = self.eps["12"][2]
        star.update(viewCount=1, grandparentTitle="Galaxy Kids: Academy")
        got = []
        for _ in range(60):
            library.RECENT["rory"] = ["10", "11"]  # two other shows since
            got.append(self.rk(library.favorite("rory", [star], "tok")))
        self.assertEqual(set(got), {star["ratingKey"], "12101"})  # the starred one, and the next unseen
        self.assertIsNone(library.favorite("rory", [star], "tok"))  # not twice in a row
        library.RECENT.clear()
        library.set_nope("rory", "Galaxy Kids: Academy", True)
        self.assertIsNone(library.favorite("rory", [star], "tok"))
        self.assertIsNone(library.favorite("rory", [], "tok"))
        self.assertEqual(self.rk(library.favorite("rory", [self.films[0]], "tok")), "70")

    def test_surprises_skip_what_is_hidden_put_away_or_watched(self):
        self.hide("Galaxy Kids", "Galaxy Kids: Academy", "Galaxy Kids: Rebels")
        library.set_nope("rory", "Kite School", True)
        for e in self.eps["10"]:
            e["viewCount"] = 1
        self.assertEqual({library.surprise("rory", self.found, "tok")["grandparentRatingKey"] for _ in range(30)}, {"15"})
        for e in self.eps["15"]:
            e["viewCount"] = 1
        self.assertIsNone(library.surprise("rory", self.found, "tok"))

    def test_not_for_me_and_back(self):
        library.set_nope("rory", "Zoo Crew", True)
        library.set_nope("rory", "Zoo Crew", True)
        self.assertEqual(self.files["cartoon_nope.json"], {"rory": ["zoo crew"]})
        self.assertEqual([x["title"] for x in library.shelf("rory", self.found)["shows"] if x["nope"]], ["Zoo Crew"])
        self.assertEqual(library.shelf("rory2", self.found)["shows"][-1]["nope"], False)
        library.set_nope("rory", "Zoo Crew", False)
        self.assertEqual(library.nope("rory"), set())

    def test_parents_list_finds_a_show_by_its_english_name(self):
        self.hide("Galaxy Kids")
        items = library.admin_list("rory", self.found)
        hits = [x["title"] for x in items if "galaxy" in x["find"]]
        self.assertEqual(len(hits), 5)
        self.assertIn("ギャラクシー", hits)
        self.assertEqual([x["title"] for x in items if x["hidden"]], ["Galaxy Kids"])


if __name__ == "__main__":
    unittest.main()
