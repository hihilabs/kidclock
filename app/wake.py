"""Did they get up? The screen rings its alarms itself (www/alarms.js) and tells its own server when one
rings, is snoozed, is turned off, or gives up after ringing three times (/api/alarm). This module keeps
that in state.json (per day: "_wake" -> kid -> "<alarm id>@07:00") and tells the parents, by two
settings on the kid:
  wake_alert   minutes, default 10, 0 = off: an alarm that has rung that long and still isn't off, and
               one the screen never said it rang (stuck or off while this server runs);
  wake_report  default on: when an alarm is turned off, at what time and after how many snoozes.
A server only watches kids whose screen talks to it, so a home server leaves its Pis' kids to the Pis.
"""
import re
import time
from datetime import datetime, timedelta

import alarms

load = save = notify = LOCK = None  # filled in by server.py

EVENTS = ("alive", "ring", "snooze", "up", "gave_up")
MISSED_AFTER = 5     # minutes: a screen that was restarting still rings late, so wait before saying it didn't
WATCH_DAYS = 3       # a screen that hasn't spoken for this long is gone, not stuck
SEEN = {}            # kid -> when its screen last spoke (seconds)
SAVED = {"at": 0}    # when screens.json was last written


def hm(t):
    """'07:04' -> '7:04 AM'."""
    h, m = map(int, t.split(":"))
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def alert_minutes(kid):
    try:
        return max(0, min(120, int(kid.get("wake_alert", 10))))
    except (TypeError, ValueError):
        return 10


def seen(kid, now=None):
    now = now or time.time()
    if not SEEN:
        SEEN.update(load("screens.json", {}))
    new = kid not in SEEN
    SEEN[kid] = now
    if new or now - SAVED["at"] > 600:  # write it down every 10 minutes, so a restart doesn't forget the screen
        SAVED["at"] = now
        with LOCK:
            save("screens.json", dict(SEEN))


def watched(now=None):
    if not SEEN:
        SEEN.update(load("screens.json", {}))
    now = now or time.time()
    return [k for k, t in SEEN.items() if now - t < WATCH_DAYS * 86400]


def what(w):
    """'the 7:00 AM alarm' or 'the 7:00 AM School alarm'."""
    return f"the {hm(w['due'])} {w['label'] + ' ' if w.get('label') else ''}alarm"


def first_up(text):
    return text[:1].upper() + text[1:]  # not str.capitalize(): it would make "AM" and names lowercase


def snoozes(n):
    return f"{n} snooze{'s' if n != 1 else ''}" if n else "no snoozes"


def after(n):
    return f"after {snoozes(n)}" if n else "with no snooze"


def since_min(now, due):
    return (now - due).total_seconds() / 60


def entry(state, due, kid, aid, label=""):
    day = state.setdefault(due.strftime("%Y-%m-%d"), {}).setdefault("_wake", {}).setdefault(kid, {})
    w = day.setdefault(f"{aid}@{due:%H:%M}", {"due": f"{due:%H:%M}"})
    if label:
        w["label"] = label
    return w


def event(kid, ev, aid="", at_ms=0, label="", now=None):
    """One thing the screen saw. Returns the notification it causes, as (title, message, tags) or None."""
    if ev not in EVENTS:
        raise ValueError("unknown event")
    seen(kid)
    if ev == "alive":
        return None
    now = now or datetime.now()
    if not re.fullmatch(r"[0-9a-f]{8}", str(aid)):
        raise ValueError("bad alarm id")
    due = datetime.fromtimestamp(int(at_ms) / 1000).replace(second=0, microsecond=0)
    if abs(now - due) > timedelta(days=1):
        raise ValueError("that alarm is too long ago")
    cfg = load("config.json", {})
    k = cfg.get("kids", {}).get(kid, {})
    name = k.get("name", kid.title())
    msg = None
    with LOCK:
        state = load("state.json", {})
        w = entry(state, due, kid, aid, str(label)[:30])
        if ev == "ring":
            w.setdefault("rang", f"{now:%H:%M}")
        elif ev == "snooze":
            w["snoozes"] = w.get("snoozes", 0) + 1
        elif ev == "up" and "up" not in w:
            w["up"] = f"{now:%H:%M}"
            took = int((now - due).total_seconds() // 60)
            if k.get("wake_report", True):
                late = f" It took {took} minutes." if w.get("late") else ""
                title = f"☀️ {name} is up" if 4 <= due.hour < 12 else f"⏰ {name} turned off an alarm"
                msg = (title, f"Turned off {what(w)} at {hm(w['up'])}, {after(w.get('snoozes', 0))}.{late}", "sunny")
        elif ev == "gave_up" and "up" not in w and "gave_up" not in w:
            w["gave_up"] = f"{now:%H:%M}"
            if alert_minutes(k):
                msg = (f"⏰ {name}'s alarm stopped by itself",
                       f"{first_up(what(w))} rang 3 times and nobody turned it off.", "alarm_clock")
        save("state.json", state)
    return msg


def check(now=None):
    """Alarms that are still going, or never rang. Returns the notifications to send."""
    now = now or datetime.now()
    cfg = load("config.json", {})
    out = []
    for kid in watched():
        k = cfg.get("kids", {}).get(kid)
        mins = alert_minutes(k or {})
        if not k or not mins:
            continue
        name = k.get("name", kid.title())
        due_list = alarms.due(k.get("alarms"), now - timedelta(hours=4), now - timedelta(minutes=min(mins, MISSED_AFTER)) + timedelta(seconds=1))
        if not due_list:
            continue
        with LOCK:
            state = load("state.json", {})
            changed = False
            for due, a in due_list:
                old = state.get(f"{due:%Y-%m-%d}", {}).get("_wake", {}).get(kid, {}).get(f"{a['id']}@{due:%H:%M}") or {}
                since = since_min(now, due)
                if old.get("up") or old.get("gave_up"):
                    continue
                if not old.get("rang"):
                    if old.get("missed") or since < MISSED_AFTER:
                        continue
                    w = entry(state, due, kid, a["id"], a.get("label", ""))
                    w["missed"] = True
                    out.append((f"⚠️ {name}'s alarm didn't ring",
                                f"{first_up(what(w))} should have gone off {int(since)} minutes ago, but the clock's screen "
                                "didn't ring it. The screen may be stuck.", "warning"))
                else:
                    if old.get("late") or since < mins:
                        continue
                    w = entry(state, due, kid, a["id"], a.get("label", ""))
                    w["late"] = True
                    out.append((f"⏰ {name}'s alarm is still going",
                                f"{first_up(what(w))} went off {int(since)} minutes ago and hasn't been turned off "
                                f"({snoozes(w.get('snoozes', 0))}).", "alarm_clock"))
                changed = True
            if changed:
                save("state.json", state)
    return out


def history(kid, days=7, now=None):
    """This week's wake-ups, newest first: [{day, due, label, rang, up, snoozes, late, missed, gave_up}]."""
    now = now or datetime.now()
    first = (now - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    out = []
    for d, v in load("state.json", {}).items():
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) and d >= first:
            out += [{"day": d, **w} for w in v.get("_wake", {}).get(kid, {}).values()]
    return sorted(out, key=lambda w: (w["day"], w["due"]), reverse=True)


def loop():
    while True:
        time.sleep(30)
        try:
            for title, message, tags in check():
                notify(title, message, tags, pi=True)
        except Exception as e:
            print("wake check failed:", e, flush=True)
