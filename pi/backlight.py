#!/usr/bin/env python3
"""Root cron, every minute: dim the panel between bedtime and wake from the kidclock config, and
brighten it gradually over the 30 minutes before wake time or an alarm, like a sunrise. Once an early
alarm has rung it stays bright."""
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
light = cfg.get("light") or {}
if light.get("alarm_in") is not None:
    to_wake = min(to_wake, light["alarm_in"])
night = night and not light.get("up")
for d in glob.glob("/sys/class/backlight/*"):
    top = int(open(f"{d}/max_brightness").read())
    dim = max(1, top // 12)
    level = top
    if night:
        level = dim if to_wake > 30 else round(dim + (top - dim) * (1 - to_wake / 30))
    open(f"{d}/brightness", "w").write(str(level))
