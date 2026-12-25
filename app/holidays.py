"""Holidays: for the day itself the clock dresses up and cartoons lean that way.

On Christmas Day snow falls, snowmen stand at the bottom of the screen, Santa flies past now and
then, and the 📺 button plays Christmas episodes first. Nothing to set: it starts and ends with
the date. A parent can switch it off per kid ("Holiday fun" on the parent page).

To add a holiday, add a row to HOLIDAYS. The pictures are emoji, so a row is all it takes:
  days   the month-day(s) it is on
  fall   what drifts down the screen
  stand  what stands along the bottom
  fly    what crosses the sky now and then (written left to right, it travels to the left)
  words  cartoon episodes and films with one of these in the title are played first
"""
import random
import re
import urllib.parse
from datetime import datetime

HOLIDAYS = [
    {"key": "newyear", "days": ["01-01"],
     "fall": ["🎉", "✨", "🎊", "⭐"], "stand": ["🥳", "🎈"], "fly": "🎆",
     "words": ["new year"]},
    {"key": "valentine", "days": ["02-14"],
     "fall": ["💗", "💖", "💕"], "stand": ["🧸", "💐"], "fly": "💌",
     "words": ["valentine"]},
    {"key": "halloween", "days": ["10-31"],
     "fall": ["🍂", "🍁", "🕸️"], "stand": ["🎃", "👻"], "fly": "🦇🦇🦇",
     "words": ["halloween", "spooky", "haunted", "pumpkin", "trick or treat"]},
    {"key": "christmas", "days": ["12-25"],
     "fall": ["❄️", "❄️", "❄️", "✨"], "stand": ["⛄", "🎄"], "fly": "🦌🦌🦌🛷🎅",
     "words": ["christmas", "xmas", "santa", "snowman", "grinch", "rudolph", "frosty", "reindeer", "nutcracker"]},
]

RECENT = {}  # kid -> ratingKeys played lately, so Skip never lands on the same one again


def today(kid=None, now=None):
    """The holiday that is on today for this kid's settings, or None."""
    if (kid or {}).get("features", {}).get("holidays") is False:
        return None
    day = (now or datetime.now()).strftime("%m-%d")
    return next((h for h in HOLIDAYS if day in h["days"]), None)


def for_page(kid=None, now=None):
    """What the clock page needs to dress up (holiday.js)."""
    h = today(kid, now)
    return {k: h[k] for k in ("key", "fall", "stand", "fly")} if h else None


def cartoons(plex, tok, shows, hidden, words):
    """Episodes of these animated shows, and animated films, with one of the words in the title.
    plex(path, token) is the caller's Plex call; hidden is the parent's lower-case "never show" list."""
    ok_shows = {m["ratingKey"] for m in shows}
    found = {}
    for sec in plex("/library/sections", tok)["MediaContainer"].get("Directory", []):
        if sec.get("type") not in ("show", "movie"):
            continue
        kind = 4 if sec["type"] == "show" else 1
        for word in words:
            q = urllib.parse.urlencode({"type": kind, "title": word})
            whole = re.compile(rf"\b{re.escape(word)}(s|es)?\b", re.I)  # "Santa's" yes, "Santalune" no
            for m in plex(f"/library/sections/{sec['key']}/all?{q}", tok)["MediaContainer"].get("Metadata", []):
                if not whole.search(m.get("title", "")):
                    continue
                if kind == 4:
                    keep = m.get("grandparentRatingKey") in ok_shows
                else:
                    keep = ("Animation" in {g["tag"] for g in m.get("Genre", [])}
                            and m.get("title", "").lower() not in hidden)
                if keep:
                    found[m["ratingKey"]] = m
    return list(found.values())


def pick(kid, items):
    """One at random: not seen yet before seen, and never one of the last few played."""
    recent = RECENT.setdefault(kid, [])
    fresh = [m for m in items if m["ratingKey"] not in recent]
    if not fresh:
        del recent[:]
        fresh = items
    pool = [m for m in fresh if not m.get("viewCount")] or fresh
    choice = random.choice(pool)
    recent.append(choice["ratingKey"])
    del recent[:-max(1, len(items) // 2)]
    return choice
