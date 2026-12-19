#!/bin/bash
# Boot, as root (kidclock-netsetup.service): a clock that hasn't been set up and has no network
# after a minute opens the "KidClock-Setup" hotspot, so it can be set up from a phone.
# A clock that has been set up never does this: it keeps time offline and the grown-ups can
# change its Wi-Fi from its settings (hold the clock, PIN, Wi-Fi).
CFG=${1:-/home/kid/kidclock/data/config.json}
configured() { python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("setup_done") else 1)' "$CFG" 2>/dev/null; }
connected() { nmcli -t -f TYPE,STATE dev 2>/dev/null | grep -qE '^(wifi|ethernet):connected$'; }
configured && exit 0
for _ in $(seq 1 60); do
  connected && exit 0
  sleep 1
done
configured || connected || /usr/local/sbin/kidclock-sys hotspot-on
