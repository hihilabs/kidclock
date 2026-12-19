"""Grocery wish list: kids ask for food from their screen, parents tick it off on /admin.

One shared family list in /data/grocery.json:
  {"items": [{"id", "text", "emoji", "by": ["alex", "sam"], "at": "...", "got": null | "..."}]}
Quick-add buttons come from config.json "grocery_favorites" (falls back to FAVORITES below).
Stdlib only, like server.py. server.py hands in its notify() at startup.
"""
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

DATA = os.environ.get("KIDCLOCK_DATA", "/data")
LOCK = threading.Lock()
MAX_OPEN = 60          # open wishes on the list at once
KEEP_GOT_DAYS = 2      # bought items fade off the list after this
ADD_GAP_S = 3          # per-kid gap between adds, so button mashing doesn't spam
notify = lambda title, message, tags="shopping_cart": None  # replaced by server.py
_last_add = {}

FAVORITES = [
    ["🍎", "Apples"], ["🍌", "Bananas"], ["🍓", "Strawberries"], ["🍇", "Grapes"],
    ["🥕", "Carrots"], ["🥛", "Milk"], ["🧀", "Cheese"], ["🍞", "Bread"],
    ["🥚", "Eggs"], ["🥣", "Cereal"], ["🍝", "Pasta"], ["🍕", "Pizza"],
    ["🥨", "Pretzels"], ["🍪", "Cookies"], ["🧃", "Juice boxes"], ["🍦", "Ice cream"],
]

# Typed wishes get an emoji when a word matches; otherwise 🛒.
GUESS = {
    "apple": "🍎", "banana": "🍌", "strawberr": "🍓", "grape": "🍇", "orange": "🍊", "lemon": "🍋",
    "melon": "🍉", "pear": "🍐", "peach": "🍑", "cherr": "🍒", "blueberr": "🫐", "pineapple": "🍍",
    "mango": "🥭", "kiwi": "🥝", "avocado": "🥑", "carrot": "🥕", "corn": "🌽", "broccoli": "🥦",
    "cucumber": "🥒", "pepper": "🫑", "potato": "🥔", "tomato": "🍅", "lettuce": "🥬", "salad": "🥗",
    "milk": "🥛", "cheese": "🧀", "butter": "🧈", "egg": "🥚", "yogurt": "🥣", "cereal": "🥣",
    "oatmeal": "🥣", "bread": "🍞", "bagel": "🥯", "croissant": "🥐", "waffle": "🧇", "pancake": "🥞",
    "pasta": "🍝", "noodle": "🍜", "ramen": "🍜", "rice": "🍚", "pizza": "🍕", "taco": "🌮",
    "burrito": "🌯", "burger": "🍔", "hot dog": "🌭", "sandwich": "🥪", "chicken": "🍗", "nugget": "🍗",
    "meat": "🥩", "bacon": "🥓", "fish": "🐟", "shrimp": "🍤", "sushi": "🍣", "soup": "🍲",
    "pretzel": "🥨", "chip": "🍟", "fries": "🍟", "popcorn": "🍿", "cracker": "🍘", "goldfish": "🐠",
    "cookie": "🍪", "cake": "🍰", "cupcake": "🧁", "donut": "🍩", "doughnut": "🍩", "candy": "🍬",
    "chocolate": "🍫", "lollipop": "🍭", "ice cream": "🍦", "popsicle": "🍧", "honey": "🍯",
    "peanut": "🥜", "nut": "🥜", "juice": "🧃", "water": "💧", "soda": "🥤", "tea": "🍵",
    "coffee": "☕", "fruit snack": "🍬", "gum": "🍬", "jam": "🍓", "jelly": "🍇",
    "steak": "🥩", "eggplant": "🍆", "mushroom": "🍄", "coconut": "🥥",
}


def _path():
    return os.path.join(DATA, "grocery.json")


def _load():
    try:
        with open(_path()) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"items": []}


def _save(obj):
    tmp = _path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, _path())


def _now():
    return datetime.now().isoformat(timespec="seconds")


def clean_text(text):
    text = re.sub(r"\s+", " ", str(text or "")).strip()[:40]
    return text[:1].upper() + text[1:]


def guess_emoji(text):
    t = text.lower()
    for word in sorted(GUESS, key=len, reverse=True):  # longest first: "cupcake" before "cake"
        if re.search(r"\b" + re.escape(word), t):  # word starts only: "steak" is not "tea"
            return GUESS[word]
    return "🛒"


def _prune(data):
    cutoff = (datetime.now() - timedelta(days=KEEP_GOT_DAYS)).isoformat(timespec="seconds")
    data["items"] = [i for i in data.get("items", []) if not i.get("got") or i["got"] >= cutoff]
    return data


def favorites(cfg):
    favs = cfg.get("grocery_favorites")
    if not favs:
        return [{"emoji": e, "text": t} for e, t in FAVORITES]
    return [{"emoji": f.get("emoji") or "🛒", "text": f["text"]} for f in favs if f.get("text")]


def listing(cfg):
    data = _prune(_load())
    open_ = [i for i in data["items"] if not i.get("got")]
    got = [i for i in data["items"] if i.get("got")]
    return {"items": open_ + got, "open": len(open_), "favorites": favorites(cfg),
            "notify": cfg.get("grocery_notify", True),
            "names": {k: v.get("name", k.title()) for k, v in cfg.get("kids", {}).items()}}


def add(kid, text, emoji, name, cfg):
    text = clean_text(text)
    if not text:
        return {"ok": False, "error": "empty"}
    if time.time() - _last_add.get(kid, 0) < ADD_GAP_S:
        return {"ok": False, "wait": True}
    _last_add[kid] = time.time()
    emoji = (str(emoji or "").strip()[:4]) or guess_emoji(text)
    with LOCK:
        data = _prune(_load())
        key = text.lower()
        for i in data["items"]:
            if i["text"].lower() == key and not i.get("got"):
                if kid in i["by"]:
                    return {"ok": True, "already": True, **listing(cfg)}
                i["by"].append(kid)  # the other kid wants it too: one line, both names
                _save(data)
                if cfg.get("grocery_notify", True):
                    notify(f"{name} wants it too", f"{i['emoji']} {i['text']}", "shopping_cart")
                return {"ok": True, **listing(cfg)}
        if sum(1 for i in data["items"] if not i.get("got")) >= MAX_OPEN:
            return {"ok": False, "full": True}
        data["items"].append({"id": os.urandom(4).hex(), "text": text, "emoji": emoji,
                              "by": [kid], "at": _now(), "got": None})
        _save(data)
    if cfg.get("grocery_notify", True):
        notify(f"{name} added to the grocery list", f"{emoji} {text}", "shopping_cart")
    return {"ok": True, **listing(cfg)}


def kid_remove(kid, item_id, cfg):
    """A kid can take back their own wish while it's still on the list."""
    with LOCK:
        data = _load()
        for i in data["items"]:
            if i["id"] == item_id and kid in i["by"] and not i.get("got"):
                i["by"].remove(kid)
                if not i["by"]:
                    data["items"].remove(i)
                _save(data)
                break
    return {"ok": True, **listing(cfg)}


def admin(action, item_id, cfg, text="", emoji=""):
    """Parent page: got (toggle), remove, clear (drop everything bought), add (as a parent)."""
    with LOCK:
        data = _load()
        if action == "clear":
            data["items"] = [i for i in data["items"] if not i.get("got")]
        elif action == "add":
            text = clean_text(text)
            if text and not any(i["text"].lower() == text.lower() and not i.get("got") for i in data["items"]):
                data["items"].append({"id": os.urandom(4).hex(), "text": text,
                                      "emoji": (emoji or "").strip()[:4] or guess_emoji(text),
                                      "by": ["parent"], "at": _now(), "got": None})
        else:
            for i in data["items"]:
                if i["id"] == item_id:
                    if action == "got":
                        i["got"] = None if i.get("got") else _now()
                    elif action == "remove":
                        data["items"].remove(i)
                    break
        _save(data)
    return {"ok": True, **listing(cfg)}


def parse_favorites(text):
    """Parent page textarea: one per line, `emoji | item` (emoji optional)."""
    out = []
    for line in str(text or "").splitlines():
        parts = [p.strip() for p in line.split("|")]
        if not any(parts):
            continue
        emoji, item = (parts[0], parts[1]) if len(parts) > 1 else ("", parts[0])
        item = clean_text(item)
        if item:
            out.append({"emoji": emoji[:4] or guess_emoji(item), "text": item})
    return out[:24]
