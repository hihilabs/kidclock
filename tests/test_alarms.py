"""python3 -m unittest discover tests"""
import os, sys, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import alarms

MON = datetime(2026, 12, 21)  # a Monday
ms = lambda d: int(d.timestamp() * 1000)
def al(time="07:00", days="mon,tue,wed,thu,fri", since=MON - timedelta(days=30), **kw):
    return {"id": "0000000a", "time": time, "days": days, "on": True, "since": ms(since), **kw}

class Rings(unittest.TestCase):
    def week(self, a, start=MON):
        return alarms.rings([a], start, start + timedelta(days=7))
    def test_weekdays_only(self):
        self.assertEqual([d.weekday() for d in self.week(al())], [0, 1, 2, 3, 4])
    def test_off_never_rings(self):
        self.assertEqual(self.week(al(on=False)), [])
    def test_set_just_after_its_time_waits_a_day(self):
        self.assertEqual(self.week(al(since=MON.replace(hour=7, minute=5)))[0], MON + timedelta(days=1, hours=7))
    def test_once_rings_once(self):
        a = al(days="once", since=MON.replace(hour=21))
        self.assertEqual(self.week(a), [MON + timedelta(days=1, hours=7)])
        self.assertEqual(self.week(a, MON + timedelta(days=2)), [])

class Clean(unittest.TestCase):
    def test_since_kept_until_the_time_changes(self):
        a = alarms.clean([{"time": "07:00", "days": "mon"}], [], 1000)
        b = alarms.clean([{**a[0], "label": "School"}], a, 2000)
        c = alarms.clean([{**b[0], "time": "07:30"}], b, 3000)
        self.assertEqual([a[0]["since"], b[0]["since"], c[0]["since"]], [1000, 1000, 3000])
        self.assertEqual(a[0]["id"], c[0]["id"])
    def test_rejects(self):
        for bad in ([{"time": "25:00", "days": "mon"}], [{"time": "07:00", "days": ""}], "x", [None], [{"time": "07:00", "days": "mon"}] * 11):
            with self.assertRaises(ValueError):
                alarms.clean(bad, [])

class Stage(unittest.TestCase):
    def test_grows_up_by_birthday(self):
        s = lambda y, m=12: alarms.stage_of({"birthday": "2020-06"}, datetime(y, m, 1))
        self.assertEqual([s(2025), s(2026, 5), s(2026, 6), s(2032, 5), s(2032, 6), s(2038, 6)], ["little", "little", "kid", "kid", "teen", "adult"])
    def test_parent_pick_wins_and_default(self):
        self.assertEqual(alarms.stage_of({"birthday": "2020-06", "stage": "adult"}), "adult")
        self.assertEqual(alarms.stage_of({"stage": "auto"}), "kid")

class Light(unittest.TestCase):
    def test_early_alarm(self):
        k = {"wake": "07:00", "alarms": [al("05:30")]}
        at = lambda h, m: alarms.light(k, MON.replace(hour=h, minute=m))
        self.assertEqual(at(3, 0), {"alarm_in": None, "up": False})
        self.assertEqual(at(5, 10), {"alarm_in": 20, "up": False})
        self.assertTrue(at(5, 30)["up"]); self.assertTrue(at(6, 59)["up"])
        self.assertFalse(at(21, 0)["up"])
    def test_evening_alarm_does_not_keep_the_screen_on(self):
        self.assertFalse(alarms.light({"wake": "07:00", "alarms": [al("21:00")]}, MON.replace(hour=21, minute=5))["up"])

if __name__ == "__main__":
    unittest.main()
