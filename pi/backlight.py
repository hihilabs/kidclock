#!/usr/bin/env python3
"""Root cron, every minute: dim the panel between bedtime and wake from the kidclock config,
and brighten it gradually over the 30 minutes before wake time, like a sunrise."""
import glob, json, os, urllib.request
from datetime import datetime
env = dict(l.strip().split("=", 1) for l in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kid.env")) if "=" in l)
try:
    kid = env.get("KID") or json.load(urllib.request.urlopen(f"{env['KIDCLOCK_URL']}/api/setup/status", timeout=10)).get("kid")
    cfg = json.load(urllib.request.urlopen(f"{env['KIDCLOCK_URL']}/api/config?kid={kid}", timeout=10))["kid"]
except Exception:
    cfg = {}
m = lambda s: int(s.split(":")[0]) * 60 + int(s.split(":")[1])
bed, wake = m(cfg.get("bedtime", "20:00")), m(cfg.get("wake", "07:00"))
now = datetime.now(); t = now.hour * 60 + now.minute
night = (t >= bed or t < wake) if bed > wake else (bed <= t < wake)
to_wake = (wake - t) % 1440
for d in glob.glob("/sys/class/backlight/*"):
    top = int(open(f"{d}/max_brightness").read())
    dim = max(1, top // 12)
    level = top
    if night:
        level = dim if to_wake > 30 else round(dim + (top - dim) * (1 - to_wake / 30))
    open(f"{d}/brightness", "w").write(str(level))
