#!/bin/sh
# Runs inside cage on tty1: rotate the panel to landscape, then the kid page full screen.
. "$HOME/kidclock/kid.env"
wlr-randr --output DSI-1 --transform 90 2>/dev/null
# A freeze or power cut leaves Chromium's profile lock behind, and the next start then sits
# without ever opening the page. Only this kiosk uses the profile, so clear the lock.
rm -f "$HOME/.kidclock-chromium/Singleton"*
# KIDCLOCK_LOCAL=1: show the page from this Pi's own server (pi/kidclock-server.service), so the clock
# keeps working when the hub is busy or off. If the local server doesn't answer, fall back to the hub.
URL="$KIDCLOCK_URL"
if [ "$KIDCLOCK_LOCAL" = 1 ]; then
  for i in $(seq 1 30); do
    if curl -s -o /dev/null -m2 http://127.0.0.1:8790/version.txt; then URL=http://127.0.0.1:8790; break; fi
    sleep 1
  done
fi
exec chromium --kiosk --ozone-platform=wayland \
  --noerrdialogs --disable-infobars --no-first-run --disable-session-crashed-bubble \
  --disable-pinch --overscroll-history-navigation=0 --password-store=basic \
  --disable-features=Translate,LocalNetworkAccessChecks --check-for-update-interval=31536000 \
  --user-data-dir="$HOME/.kidclock-chromium" \
  "$URL/?kid=$KID"
