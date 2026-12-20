#!/bin/bash
# Run as root on each Pi by sync.sh (via deploy). Safe to run again; each step checks first.
#   1. Hardware watchdog: if the Pi freezes, it reboots itself within about 15 seconds.
#   2. Persistent, size-capped logs, so a freeze can be explained after the reboot.
#   3. Write a health report (power/throttling, last boot's graphics and memory errors)
#      to ~/kidclock/health.txt, which sync.sh copies back to the hub.
set -u
home=$(getent passwd "${SUDO_USER:-$(logname 2>/dev/null || echo pi)}" | cut -d: -f6)

# 1. watchdog (15s is the most the Pi's hardware timer allows)
mkdir -p /etc/systemd/system.conf.d
conf=/etc/systemd/system.conf.d/kidclock-watchdog.conf
want=$'[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min'
if [ "$(cat "$conf" 2>/dev/null)" != "$want" ]; then
  echo "$want" > "$conf"
  systemctl daemon-reexec
fi

# 2. keep logs across reboots, capped at 50 MB to spare the SD card
mkdir -p /var/log/journal /etc/systemd/journald.conf.d
jconf=/etc/systemd/journald.conf.d/kidclock.conf
jwant=$'[Journal]\nStorage=persistent\nSystemMaxUse=50M'
if [ "$(cat "$jconf" 2>/dev/null)" != "$jwant" ]; then
  echo "$jwant" > "$jconf"
  systemctl restart systemd-journald
fi

# Wi-Fi power saving makes the Pi's radio doze: laggy streams, then dropped connections.
wconf=/etc/NetworkManager/conf.d/kidclock-wifi.conf
wwant=$'[connection]\nwifi.powersave = 2'
if [ "$(cat "$wconf" 2>/dev/null)" != "$wwant" ]; then
  echo "$wwant" > "$wconf"
  systemctl reload NetworkManager 2>/dev/null
fi
iw dev wlan0 set power_save off 2>/dev/null

# 3. health report
{
  echo "host: $(hostname)  at: $(date -Is)  up: $(uptime -p)"
  echo "model: $(tr -d '\0' </proc/device-tree/model)  kernel: $(uname -r)"
  echo "--- hardware"; python3 "$home/kidclock/kidclock_hw.py" 2>/dev/null; echo "---"
  echo "throttled: $(vcgencmd get_throttled 2>/dev/null)   (0x0 = never short of power or too hot)"
  echo "temp: $(vcgencmd measure_temp 2>/dev/null)"
  echo "watchdog: $(systemctl show -p RuntimeWatchdogUSec --value)"
  echo "memory: $(free -m | awk '/Mem:/ {print $3 " MB used of " $2}')"
  echo "boots on record: $(journalctl --list-boots --no-pager 2>/dev/null | wc -l)"
  echo "wifi: $(iw dev wlan0 link 2>/dev/null | grep -E 'SSID|freq|signal|tx bitrate' | tr -s '\t ' ' ' | tr '\n' ';')"
  echo "wifi power save: $(iw dev wlan0 get power_save 2>/dev/null)"
  echo "--- Wi-Fi drops (previous and this boot)"
  journalctl -b -1 --no-pager -o short-iso 2>/dev/null | grep -iE 'wlan0.*(disconnect|deauth|reason|link.*down)|brcmf.*(error|fail)|kidclock-wifi' | tail -n 10
  journalctl -b 0 --no-pager -o short-iso 2>/dev/null | grep -iE 'wlan0.*(disconnect|deauth|reason|link.*down)|brcmf.*(error|fail)|kidclock-wifi' | tail -n 10
  echo "--- previous boot: last lines, then graphics/memory/power errors and kiosk restarts"
  journalctl -b -1 --no-pager -o short-iso 2>/dev/null | tail -n 15
  journalctl -b -1 --no-pager -o short-iso 2>/dev/null | grep -iE '(vc4|v3d|drm|gpu).*(error|fail|timeout|hang|reset)|oom|out of memory|under-?voltage|killed process|segfault|kidclock-watch|watchdog.*(reset|timeout)' | tail -n 25
  echo "--- this boot: graphics/memory/power errors and kiosk restarts"
  journalctl -b 0 --no-pager -o short-iso 2>/dev/null | grep -iE '(vc4|v3d|drm|gpu).*(error|fail|timeout|hang|reset)|oom|out of memory|under-?voltage|killed process|segfault|kidclock-watch|watchdog.*(reset|timeout)' | tail -n 15
} > "$home/kidclock/health.txt" 2>&1
chown "$(stat -c %U "$home")" "$home/kidclock/health.txt"
