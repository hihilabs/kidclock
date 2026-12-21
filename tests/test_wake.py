"""Did they get up? python3 -m unittest discover tests"""
import json, os, shutil, sys, tempfile, threading, time, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import alarms
import wake

TUE = datetime(2026, 12, 22)  # a Tuesday
ms = lambda d: int(d.timestamp() * 1000)
AID = "0000000a"


class Wake(unittest.TestCase):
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
        wake.load, wake.save, wake.LOCK = load, save, threading.Lock()
        wake.SEEN.clear()
        wake.SAVED["at"] = 0
        self.cfg({})

    def tearDown(self):
        shutil.rmtree(self.dir)

    def cfg(self, extra, **alarm):
        a = {"id": AID, "time": "07:00", "days": "mon,tue,wed,thu,fri", "on": True, "label": "", "sound": "chimes",
             "since": ms(TUE - timedelta(days=30)), **alarm}
        wake.save("config.json", {"kids": {"max": {"name": "Max", "alarms": [a], **extra}}})

    def ev(self, ev, at=TUE.replace(hour=7), now=None):
        return wake.event("max", ev, AID, ms(at), "", now=now or TUE.replace(hour=7, minute=1))

    def test_turned_off_tells_the_time_and_snoozes(self):
        self.ev("ring"); self.ev("snooze"); self.ev("snooze")
        title, msg, _ = self.ev("up", now=TUE.replace(hour=7, minute=12))
        self.assertEqual(title, "☀️ Max is up")
        self.assertEqual(msg, "Turned off the 7:00 AM alarm at 7:12 AM, after 2 snoozes.")
        self.assertIsNone(self.ev("up", now=TUE.replace(hour=7, minute=13)), "told once")

    def test_no_report_when_turned_off(self):
        self.cfg({"wake_report": False})
        self.ev("ring")
        self.assertIsNone(self.ev("up"))

    def test_afternoon_alarm_and_label(self):
        self.cfg({}, time="15:30", label="Practice")
        at = TUE.replace(hour=15, minute=30)
        wake.event("max", "ring", AID, ms(at), "Practice", now=at)
        title, msg, _ = wake.event("max", "up", AID, ms(at), "Practice", now=at + timedelta(minutes=1))
        self.assertEqual(title, "⏰ Max turned off an alarm")
        self.assertIn("the 3:30 PM Practice alarm at 3:31 PM, with no snooze.", msg)

    def test_still_going_after_ten_minutes_once(self):
        self.ev("alive"); self.ev("ring")
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=9)), [])
        out = wake.check(TUE.replace(hour=7, minute=10))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], "⏰ Max's alarm is still going")
        self.assertEqual(out[0][1], "The 7:00 AM alarm went off 10 minutes ago and hasn't been turned off (no snoozes).")
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=11)), [], "told once")
        _, msg, _ = self.ev("up", now=TUE.replace(hour=7, minute=14))
        self.assertIn("It took 14 minutes.", msg)

    def test_alert_minutes_setting(self):
        self.cfg({"wake_alert": 20})
        self.ev("ring")
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=19)), [])
        self.assertEqual(len(wake.check(TUE.replace(hour=7, minute=20))), 1)

    def test_off_means_no_alerts(self):
        self.cfg({"wake_alert": 0})
        self.ev("alive")
        self.assertEqual(wake.check(TUE.replace(hour=8)), [])

    def test_screen_never_rang_it(self):
        self.ev("alive", now=TUE.replace(hour=1))
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=4)), [], "a restarting screen may still ring it")
        out = wake.check(TUE.replace(hour=7, minute=5))
        self.assertEqual([o[0] for o in out], ["⚠️ Max's alarm didn't ring"])
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=6)), [])

    def test_nothing_saved_when_there_is_nothing_to_say(self):
        self.ev("alive")
        self.cfg({}, time="07:00")
        wake.save("config.json", {"kids": {"max": {**wake.load("config.json", {})["kids"]["max"], "alarms": [
            {"id": AID, "time": "07:00", "days": "tue", "on": True, "since": 0},
            {"id": "0000000b", "time": "07:03", "days": "tue", "on": True, "since": 0}]}}})
        out = wake.check(TUE.replace(hour=7, minute=5))
        log = wake.load("state.json", {})["2026-12-22"]["_wake"]["max"]
        self.assertEqual(len(out), 1)
        self.assertEqual(list(log), [f"{AID}@07:00"], "the 7:03 alarm isn't written down before there's news")

    def test_only_kids_whose_screen_talks_here(self):
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=30)), [], "a home server leaves its Pis' kids alone")
        wake.SEEN["max"] = time.time() - 4 * 86400
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=30)), [], "a screen gone for days isn't watched")

    def test_screen_remembered_through_a_restart(self):
        self.ev("alive")
        wake.SEEN.clear()
        self.assertEqual(wake.watched(), ["max"])

    def test_weekend_and_changed_alarms_are_left_alone(self):
        self.ev("alive")
        self.assertEqual(wake.check(datetime(2026, 12, 26, 7, 30)), [], "Saturday: no alarm")
        self.cfg({}, since=ms(TUE.replace(hour=7, minute=20)))  # set again after 7:00: from tomorrow
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=30)), [])

    def test_gave_up(self):
        self.ev("ring")
        title, msg, _ = self.ev("gave_up", now=TUE.replace(hour=7, minute=40))
        self.assertEqual(title, "⏰ Max's alarm stopped by itself")
        self.assertEqual(msg, "The 7:00 AM alarm rang 3 times and nobody turned it off.")
        self.assertIsNone(self.ev("gave_up"))
        self.assertEqual(wake.check(TUE.replace(hour=7, minute=45)), [])

    def test_bad_events(self):
        with self.assertRaises(ValueError):
            wake.event("max", "dance", AID, ms(TUE))
        with self.assertRaises(ValueError):
            wake.event("max", "ring", "../x", ms(TUE), now=TUE)
        with self.assertRaises(ValueError):
            wake.event("max", "ring", AID, ms(TUE - timedelta(days=3)), now=TUE)

    def test_history_newest_first(self):
        self.ev("ring", at=TUE.replace(hour=7), now=TUE.replace(hour=7))
        self.ev("up", at=TUE.replace(hour=7), now=TUE.replace(hour=7, minute=2))
        wed = TUE + timedelta(days=1, hours=7)
        wake.event("max", "ring", AID, ms(wed), now=wed)
        h = wake.history("max", now=wed)
        self.assertEqual([(w["day"], w.get("up")) for w in h], [("2026-12-23", None), ("2026-12-22", "07:02")])
        self.assertEqual(wake.history("max", now=wed + timedelta(days=8)), [])


    def test_a_screen_that_keeps_checking_in_is_written_down_every_ten_minutes(self):
        t0 = TUE.timestamp()
        for i in range(7):  # every 5 minutes for half an hour
            wake.seen("max", now=t0 + i * 300)
        self.assertGreaterEqual(wake.load("screens.json", {})["max"], t0 + 1200)  # not still the first check-in


class MusicAlarm(unittest.TestCase):
    def test_needs_a_playlist(self):
        with self.assertRaises(ValueError):
            alarms.clean([{"time": "07:00", "days": "mon", "sound": "music"}], [])
        a = alarms.clean([{"time": "07:00", "days": "mon", "sound": "music", "playlist": "4321", "playlist_name": "Float"}], [])[0]
        self.assertEqual((a["sound"], a["playlist"], a["playlist_name"]), ("music", "4321", "Float"))
        b = alarms.clean([{"time": "07:00", "days": "mon", "sound": "birds", "playlist": "4321"}], [])[0]
        self.assertNotIn("playlist", b)

    def test_due_names_the_alarm(self):
        a = {"id": AID, "time": "07:00", "days": "tue", "on": True, "since": 0}
        self.assertEqual(alarms.due([a], TUE, TUE + timedelta(days=1)), [(TUE.replace(hour=7), a)])


if __name__ == "__main__":
    unittest.main()
