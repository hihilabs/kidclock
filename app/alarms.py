"""Wake-up alarms and life stages. The screen rings the alarms itself (www/alarms.js, so they work with
no network); this module checks what gets saved and tells the backlight when one is close.

An alarm: {"id", "time": "07:00", "days": "mon,tue" | "once", "label", "sound", "on", "since"}, and for
sound "music" also "playlist" (a Plex playlist id) and "playlist_name". Music plays on the clock's
Plexamp; the screen falls back to chimes if it doesn't start.
"since" (ms) is when it was last set. It never rings for a time before that, so setting 7:00 at 7:05
waits for tomorrow, and a "once" alarm rings only the first time its clock time comes round.
"""
import os
import re
import time
from datetime import datetime, timedelta

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SOUNDS = ("chimes", "birds", "sunrise", "classic", "music")
STAGES = ("little", "kid", "teen", "adult")
MAX_ALARMS = 10


def stage_of(kid, now=None):
    """A stage picked by a parent wins; otherwise it follows the birthday ("YYYY-MM"), for life."""
    if kid.get("stage") in STAGES:
        return kid["stage"]
    m = re.fullmatch(r"(\d{4})-(\d{2})", str(kid.get("birthday") or ""))
    if not m:
        return "kid"
    now = now or datetime.now()
    age = now.year - int(m[1]) - (now.month < int(m[2]))
    return "little" if age < 6 else "kid" if age < 12 else "teen" if age < 18 else "adult"


def clean(new, old, now_ms=None):
    """Alarms from a screen or the parent page, checked. Raises ValueError with words for a person."""
    if not isinstance(new, list) or len(new) > MAX_ALARMS:
        raise ValueError(f"Up to {MAX_ALARMS} alarms.")
    now_ms = now_ms or int(time.time() * 1000)
    before = {a.get("id"): a for a in old or []}
    out, seen = [], set()
    for a in new:
        if not isinstance(a, dict) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(a.get("time", ""))):
            raise ValueError("An alarm needs a time like 07:00.")
        days = str(a.get("days", ""))
        if days != "once":
            picked = [d for d in DAYS if d in days.split(",")]
            if not picked:
                raise ValueError("Pick at least one day, or Once.")
            days = ",".join(picked)
        aid = str(a.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{8}", aid) or aid in seen:
            aid = os.urandom(4).hex()
        seen.add(aid)
        c = {"id": aid, "time": a["time"], "days": days, "label": str(a.get("label", "")).strip()[:30],
             "sound": a.get("sound") if a.get("sound") in SOUNDS else SOUNDS[0], "on": a.get("on") is not False}
        if c["sound"] == "music":
            pid = str(a.get("playlist", ""))
            if not re.fullmatch(r"[\w-]{1,24}", pid):
                raise ValueError("Pick a playlist for a music alarm.")
            c.update(playlist=pid, playlist_name=str(a.get("playlist_name", "")).strip()[:60])
        was = before.get(aid)
        same = was and all(was.get(k) == c[k] for k in ("time", "days", "on"))
        c["since"] = was.get("since", now_ms) if same else now_ms
        out.append(c)
    return sorted(out, key=lambda a: a["time"])


def rings(alarms, start, end):
    """Every moment an alarm rings in [start, end). www/alarms.js has the same rules."""
    return [at for at, _ in due(alarms, start, end)]


def due(alarms, start, end):
    """Like rings(), with the alarm: [(moment, alarm)]."""
    out = []
    for a in alarms or []:
        if not a.get("on"):
            continue
        h, m = map(int, a["time"].split(":"))
        since = datetime.fromtimestamp(a.get("since", 0) / 1000)
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < end:
            at = day.replace(hour=h, minute=m)
            day += timedelta(days=1)
            if not (start <= at < end) or at < since:
                continue
            if a["days"] == "once" and at - since > timedelta(hours=24) or a["days"] != "once" and DAYS[at.weekday()] not in a["days"]:
                continue
            out.append((at, a))
    return sorted(out, key=lambda x: x[0])


def next_ring(kid, now=None):
    """When the next alarm rings ("2026-12-21T07:00"), or None."""
    now = now or datetime.now()
    nxt = rings(kid.get("alarms"), now, now + timedelta(days=8))
    return nxt[0].strftime("%Y-%m-%dT%H:%M") if nxt else None


def light(kid, now=None):
    """For the backlight: minutes until the next alarm (None if over an hour), and whether an early
    alarm already got them up, so the screen stays bright until the usual wake time."""
    now = now or datetime.now()
    nxt = rings(kid.get("alarms"), now, now + timedelta(hours=1))
    h, m = map(int, (kid.get("wake") or "07:00").split(":"))
    wake = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if wake <= now:
        wake += timedelta(days=1)
    rang = rings(kid.get("alarms"), wake - timedelta(hours=4), now + timedelta(seconds=1))
    return {"alarm_in": int((nxt[0] - now).total_seconds() // 60) if nxt else None, "up": bool(rang)}
