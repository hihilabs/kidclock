#!/bin/sh
# Root cron, every minute. The hardware watchdog catches a frozen Pi, not a hung browser or a
# dropped Wi-Fi link on a working one.
#   - No Chromium page process for 3 checks in a row: force-restart the kiosk
#     (~/.bash_profile starts a fresh cage a few seconds later).
#   - Network unreachable (router, hub and the internet all silent) for 3 checks in a row: kick the Wi-Fi, and reboot if that didn't help
#     after 10 minutes.
count=/run/kidclock-watch.count
if pgrep -f -- '--type=renderer' >/dev/null; then
  rm -f "$count"
else
  n=$(( $(cat "$count" 2>/dev/null || echo 0) + 1 ))
  echo "$n" > "$count"
  if [ "$n" -ge 3 ]; then
    logger -t kidclock-watch "no page process for $n minutes, restarting the kiosk"
    pkill -9 -f '^cage -s'
    rm -f "$count"
  fi
fi

# A Bluetooth radio can come back switched off after an update or restart, and then no speaker works.
# The clock has no Bluetooth off switch, so a blocked radio is never on purpose.
for r in /sys/class/rfkill/rfkill*; do
  if [ "$(cat "$r/type" 2>/dev/null)" = bluetooth ] && [ "$(cat "$r/soft" 2>/dev/null)" = 1 ]; then
    echo 0 > "$r/soft" && logger -t kidclock-watch "switched Bluetooth back on ($(cat "$r/name"))"
  fi
done

wcount=/run/kidclock-wifi.count
gw=$(ip route | awk '/^default/ {print $3; exit}')
. "$(dirname "$0")/kid.env" 2>/dev/null
# The first Wi-Fi try after a power cut often fails, and the system then stops trying, even with the right
# password. So the clock keeps trying its saved network: every minute at first, later every 10. Also
# while it's on a cable, so it's ready when the cable comes out.
if [ "$KIDCLOCK_STANDALONE" = 1 ]; then
  rcount=/run/kidclock-rejoin.count
  if nmcli -t -f TYPE,STATE dev 2>/dev/null | grep -qE '^wifi:(connected|connecting)' ||
     ! nmcli -t -f NAME con show 2>/dev/null | grep -qxE 'kidclock-(wifi|new)'; then
    rm -f "$rcount"
  else
    r=$(( $(cat "$rcount" 2>/dev/null || echo 0) + 1 )); echo "$r" > "$rcount"
    if [ "$r" -le 10 ] || [ $(( r % 10 )) -eq 0 ]; then
      /usr/local/sbin/kidclock-sys wifi-retry >/dev/null 2>&1 && rm -f "$rcount" && logger -t kidclock-wifi "joined the saved Wi-Fi on try $r"
    fi
  fi
fi
# Some routers (the IoT Wi-Fi) ignore pings, so the network counts as up if any of these answer.
if { [ -n "$gw" ] && ping -c1 -W3 "$gw" >/dev/null 2>&1; } ||
   { [ "$KIDCLOCK_STANDALONE" != 1 ] && curl -s -o /dev/null -m5 "${KIDCLOCK_URL}/version.txt"; } ||
   ping -c1 -W3 1.1.1.1 >/dev/null 2>&1; then
  rm -f "$wcount"
  exit 0
fi
# A standalone clock works offline, and may have no Wi-Fi yet or be running its setup hotspot:
# never reboot it for the network, just nudge the Wi-Fi now and then.
if [ "$KIDCLOCK_STANDALONE" = 1 ]; then
  nmcli -t -f NAME con show --active | grep -qx KidClock-Setup && exit 0
  nmcli -t -f NAME,TYPE con show | grep -q ':802-11-wireless$' || exit 0
  w=$(( $(cat "$wcount" 2>/dev/null || echo 0) + 1 ))
  echo "$w" > "$wcount"
  if [ $(( w % 5 )) -eq 0 ]; then
    logger -t kidclock-wifi "no network for $w minutes, restarting Wi-Fi"
    nmcli radio wifi off; sleep 3; nmcli radio wifi on
  fi
  exit 0
fi
w=$(( $(cat "$wcount" 2>/dev/null || echo 0) + 1 ))
echo "$w" > "$wcount"
if [ "$w" -ge 10 ]; then
  logger -t kidclock-wifi "no router for $w minutes after a Wi-Fi restart, rebooting"
  systemctl reboot
elif [ "$w" -eq 3 ] || [ "$w" -eq 6 ]; then
  logger -t kidclock-wifi "no router for $w minutes, restarting Wi-Fi"
  iw dev wlan0 set power_save off 2>/dev/null
  nmcli radio wifi off; sleep 3; nmcli radio wifi on
fi
