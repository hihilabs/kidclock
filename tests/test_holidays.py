"""Holidays: which day is one, what the page gets, and which cartoons count.
python3 -m unittest discover tests
"""
import os, sys, unittest, urllib.parse
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import holidays

XMAS, BOXING = datetime(2026, 12, 25, 7, 30), datetime(2026, 12, 26, 0, 0)

SHOWS = [{"ratingKey": "10", "title": "Bluey"}, {"ratingKey": "11", "title": "Sponge"}]   # animated, allowed
EPISODES = [
    {"ratingKey": "100", "title": "Christmas Swim", "grandparentRatingKey": "10", "type": "episode"},
    {"ratingKey": "101", "title": "Santa's Day Off", "grandparentRatingKey": "11", "type": "episode", "viewCount": 1},
    {"ratingKey": "102", "title": "A Very Lawyer Christmas", "grandparentRatingKey": "99", "type": "episode"},  # not animated
    {"ratingKey": "103", "title": "Beach Day", "grandparentRatingKey": "10", "type": "episode"},
    {"ratingKey": "104", "title": "The Santalune Gym", "grandparentRatingKey": "10", "type": "episode"},  # not the whole word
]
FILMS = [
    {"ratingKey": "200", "title": "A Puppy Christmas", "type": "movie", "Genre": [{"tag": "Animation"}]},
    {"ratingKey": "201", "title": "Christmas Heist", "type": "movie", "Genre": [{"tag": "Action"}]},
    {"ratingKey": "202", "title": "Grumpy Christmas", "type": "movie", "Genre": [{"tag": "Animation"}]},
]


def fake_plex(path, tok=None):
    """A Plex with one show library, one film library and one music library; title= means "contains"."""
    if path == "/library/sections":
        return {"MediaContainer": {"Directory": [{"key": "1", "type": "movie"}, {"key": "2", "type": "show"}, {"key": "3", "type": "artist"}]}}
    sec = path.split("/")[3]
    q = dict(urllib.parse.parse_qsl(path.split("?", 1)[1]))
    assert (sec, q["type"]) in (("1", "1"), ("2", "4")), path
    pool = FILMS if sec == "1" else EPISODES
    return {"MediaContainer": {"Metadata": [m for m in pool if q["title"].lower() in m["title"].lower()]}}


class Day(unittest.TestCase):
    def test_only_on_the_day(self):
        self.assertEqual(holidays.today({}, XMAS)["key"], "christmas")
        self.assertIsNone(holidays.today({}, BOXING))
        self.assertEqual(holidays.today(None, datetime(2027, 10, 31))["key"], "halloween")

    def test_a_parent_can_switch_it_off(self):
        self.assertIsNone(holidays.today({"features": {"holidays": False}}, XMAS))
        self.assertIsNone(holidays.for_page({"features": {"holidays": False}}, XMAS))
        self.assertIsNotNone(holidays.today({"features": {"chores": True}}, XMAS))

    def test_page_gets_pictures_not_the_word_list(self):
        page = holidays.for_page({}, XMAS)
        self.assertEqual(sorted(page), ["fall", "fly", "key", "stand"])
        self.assertIn("⛄", page["stand"])
        self.assertIsNone(holidays.for_page({}, BOXING))

    def test_every_row_is_complete(self):
        days = [d for h in holidays.HOLIDAYS for d in h["days"]]
        self.assertEqual(len(days), len(set(days)))
        for h in holidays.HOLIDAYS:
            self.assertTrue(h["fall"] and h["stand"] and h["words"], h["key"])
            for d in h["days"]:
                datetime.strptime("2028-" + d, "%Y-%m-%d")


class Cartoons(unittest.TestCase):
    WORDS = ["christmas", "santa"]

    def found(self, hidden=()):
        return sorted(m["ratingKey"] for m in holidays.cartoons(fake_plex, "tok", SHOWS, set(hidden), self.WORDS))

    def test_animated_episodes_and_films_with_a_word_in_the_title(self):
        self.assertEqual(self.found(), ["100", "101", "200", "202"])

    def test_hidden_films_stay_hidden(self):
        self.assertEqual(self.found(["grumpy christmas"]), ["100", "101", "200"])

    def test_unseen_first_and_no_repeats_until_all_were_played(self):
        items = holidays.cartoons(fake_plex, "tok", SHOWS, set(), self.WORDS)
        holidays.RECENT.clear()
        first = [holidays.pick("kid", items)["ratingKey"] for _ in range(2)]
        self.assertEqual(len(set(first)), 2)
        self.assertNotIn("101", first)  # the one already watched waits
        for _ in range(20):             # skipping never lands on the one just played
            a, b = holidays.pick("kid", items)["ratingKey"], holidays.pick("kid", items)["ratingKey"]
            self.assertNotEqual(a, b)

    def test_one_item_still_plays(self):
        holidays.RECENT.clear()
        only = [EPISODES[0]]
        self.assertEqual([holidays.pick("solo", only)["ratingKey"] for _ in range(3)], ["100"] * 3)


if __name__ == "__main__":
    unittest.main()
