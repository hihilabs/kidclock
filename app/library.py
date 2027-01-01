"""The cartoon library: what a kid can pick from on the clock, and what a parent keeps off it.

📺 on the clock opens a shelf of posters (app/www/cartoons.js): every show and film tagged Animation
that the kid's own Plex profile can see. They pick a show and an episode, or "Surprise me".

Two lists take things off the shelf, and nothing here ever changes the Plex library:
  a parent's  kids.<kid>.cartoons.hide in config.json, show or film titles. Gone from the clock.
  the kid's   data/cartoon_nope.json, "Not for me". Never a surprise, and the kid can undo it.
"""
import random
import re

# Filled in by server.py
load = save = LOCK = None
plex = None           # plex(path, token, method="GET")
art_url = None        # art_url(path, size)

GENRE = "Animation"
FAVORITE_TURNS = 3    # about one surprise in this many is a favorite
RECENT = {}           # kid -> ratingKeys of the shows played lately, so surprises keep moving


def animated(tok):
    """{"show": [...], "movie": [...]}: everything animated this profile can see, in Plex's order."""
    found = {"show": [], "movie": []}
    for sec in plex("/library/sections", tok)["MediaContainer"].get("Directory", []):
        if sec.get("type") in found:
            for m in plex(f"/library/sections/{sec['key']}/all", tok)["MediaContainer"].get("Metadata", []):
                if GENRE in {g["tag"] for g in m.get("Genre", [])}:
                    found[sec["type"]].append(m)
    return found


def settings(kid):
    return load("config.json", {}).get("kids", {}).get(kid, {}).get("cartoons", {})


def hidden(kid):
    """The parent's "never show these" titles, lower case."""
    return {t.strip().lower() for t in settings(kid).get("hide", [])}


def films_on(kid):
    return settings(kid).get("films", True) is not False


def nope(kid):
    """The titles the kid said "Not for me" to, lower case."""
    return set(load("cartoon_nope.json", {}).get(kid, []))


def set_nope(kid, title, on):
    with LOCK:
        every = load("cartoon_nope.json", {})
        mine = [t for t in every.get(kid, []) if t != title.lower()]
        every[kid] = mine + ([title.lower()] if on else [])
        save("cartoon_nope.json", every)


def allowed(kid, found):
    """What the parent lets this kid see. Applied on every request, so a change counts straight away."""
    hide = hidden(kid)
    return {"show": [m for m in found["show"] if m["title"].lower() not in hide],
            "movie": [m for m in found["movie"] if m["title"].lower() not in hide] if films_on(kid) else []}


def percent(m):
    return round(100 * m.get("viewOffset", 0) / m["duration"]) if m.get("duration") else 0


def shelf(kid, found):
    """Every poster on the shelf. "mine" marks what they have really watched, latest first on the page."""
    ok, no = allowed(kid, found), nope(kid)
    shows = [{"rk": m["ratingKey"], "title": m["title"], "art": art_url(m.get("thumb"), 240),
              "n": m.get("leafCount", 0), "mine": m.get("lastViewedAt", 0) if m.get("viewedLeafCount") else 0,
              "nope": m["title"].lower() in no} for m in ok["show"] if m.get("leafCount")]
    films = [{"rk": m["ratingKey"], "title": m["title"], "art": art_url(m.get("thumb"), 240),
              "minutes": round(m.get("duration", 0) / 60000), "at": percent(m), "seen": bool(m.get("viewCount")),
              "nope": m["title"].lower() in no} for m in ok["movie"]]
    return {"shows": shows, "films": films}


def admin_list(kid, found):
    """The parent's list: every show and film, hidden ones too. "find" is what the search box looks in;
    it holds Plex's English name as well, for a show whose title is in another language."""
    hide, no = hidden(kid), nope(kid)
    return [{"title": m["title"], "film": kind == "movie", "art": art_url(m.get("thumb"), 100),
             "find": f"{m['title']} {m.get('originalTitle', '')} {m.get('slug', '').replace('-', ' ')}".lower(),
             "hidden": m["title"].lower() in hide, "nope": m["title"].lower() in no}
            for kind in ("show", "movie") for m in found[kind]]


def in_order(eps):
    """Story order, with specials (season 0) after the real seasons."""
    return sorted(eps, key=lambda e: (e.get("parentIndex") or 10**6, e.get("index") or 0))


def up_next(eps):
    """The episode a show carries on with: a half-watched one, then the first unseen, then the one
    they saw longest ago."""
    eps = in_order(eps)
    return (next((e for e in eps if e.get("viewOffset") and not e.get("viewCount")), None)
            or next((e for e in eps if not e.get("viewCount")), None)
            or min(eps, key=lambda e: e.get("lastViewedAt", 0), default=None))


def leaves(rk, tok):
    return plex(f"/library/metadata/{rk}/allLeaves", tok)["MediaContainer"].get("Metadata", [])


def show_page(kid, show, season, tok):
    """One show: its seasons, and the episodes of one of them (the one they're in, unless asked)."""
    rk = show["ratingKey"]
    seasons = [s for s in plex(f"/library/metadata/{rk}/children", tok)["MediaContainer"].get("Metadata", [])
               if s.get("type", "season") == "season" and s.get("leafCount")]
    seasons.sort(key=lambda s: s.get("index") or 10**6)
    now = (next((s for s in seasons if s["ratingKey"] == season), None)
           or next((s for s in seasons if s.get("viewedLeafCount", 0) < s["leafCount"]), None)
           or next(iter(seasons), None))
    eps = plex(f"/library/metadata/{now['ratingKey']}/children", tok)["MediaContainer"].get("Metadata", []) if now else []
    return {"ok": True, "rk": rk, "title": show["title"], "art": art_url(show.get("thumb"), 240),
            "nope": show["title"].lower() in nope(kid), "season": now and now["ratingKey"],
            "seasons": [{"rk": s["ratingKey"], "label": str(s["index"]) if s.get("index") else "⭐",
                         "seen": s.get("viewedLeafCount", 0) >= s["leafCount"]} for s in seasons],
            "episodes": [{"rk": e["ratingKey"], "title": e.get("title", ""), "n": e.get("index"),
                          "art": art_url(e.get("thumb"), 200), "minutes": round(e.get("duration", 0) / 60000),
                          "at": percent(e), "seen": bool(e.get("viewCount"))} for e in in_order(eps)]}


def chosen(kid, rk, found, tok):
    """What plays when they tap something: that episode or film, or for a show the episode it's up to.
    None if it isn't on their shelf."""
    if not re.fullmatch(r"\d+", rk):
        return None
    ok = allowed(kid, found)
    if any(m["ratingKey"] == rk for m in ok["show"]):
        return up_next(leaves(rk, tok))
    film = next((m for m in ok["movie"] if m["ratingKey"] == rk), None)
    if film:
        return film
    item = next(iter(plex(f"/library/metadata/{rk}", tok)["MediaContainer"].get("Metadata", [])), None)
    shows = {m["ratingKey"] for m in ok["show"]}
    return item if item and item.get("grandparentRatingKey") in shows else None


def following(kid, rk, found, tok):
    """The episode after this one in the same show, or None at the end of the show."""
    now = chosen(kid, rk, found, tok)
    if not now or not now.get("grandparentRatingKey"):
        return None
    eps = in_order(leaves(now["grandparentRatingKey"], tok))
    at = next((i for i, e in enumerate(eps) if e["ratingKey"] == now["ratingKey"]), len(eps))
    return eps[at + 1] if at + 1 < len(eps) else None


def family(show):
    """What a show's name starts with, so a series with many spin-offs counts as one. Plex's English
    name comes first: it covers a show whose title is in another language."""
    words = re.findall(r"\w+", (show.get("slug") or show["title"]).lower().replace("-", " "))
    return tuple(words[words[:1] in (["the"], ["a"]):][:2])


def favorite(kid, favs, tok):
    """One of their favorites for a surprise: the starred episode or film itself, or the next unseen
    episode of a starred show. Never from a show that was just on. None if they have none to play."""
    just, no = RECENT.setdefault(kid, [])[-2:], nope(kid)
    show = lambda m: m.get("grandparentRatingKey") or m["ratingKey"]
    ok = [m for m in favs if show(m) not in just and m.get("grandparentTitle", m.get("title", "")).lower() not in no]
    if not ok:
        return None
    pick = random.choice(ok)
    RECENT[kid].append(show(pick))
    if pick.get("grandparentRatingKey") and random.random() < 0.5:
        ep = up_next(leaves(show(pick), tok))
        if ep and not ep.get("viewCount"):
            return ep
    return pick


def surprise(kid, found, tok):
    """A show picked at random and the next unseen episode of it. Going through them A to Z got kids
    stuck among shows that sort together (ten in a row from one series), so each pick is random, a
    show doesn't come back until half of the others have had a turn, and after one from a series the
    next few come from elsewhere."""
    no = nope(kid)
    shows = [m for m in allowed(kid, found)["show"]
             if m["title"].lower() not in no and m.get("viewedLeafCount", 0) < m.get("leafCount", 0)]
    recent = RECENT.setdefault(kid, [])
    del recent[:-max(1, len(shows) // 2)]
    names = {m["ratingKey"]: family(m) for m in found["show"]}
    while shows:
        fresh = [m for m in shows if m["ratingKey"] not in recent] or shows
        just = {names.get(rk) for rk in recent[-5:]}
        show = random.choice([m for m in fresh if names[m["ratingKey"]] not in just] or fresh)
        recent.append(show["ratingKey"])
        ep = up_next(leaves(show["ratingKey"], tok))
        if ep and not ep.get("viewCount"):
            return ep
        shows.remove(show)  # the cached counts were stale
    return None
