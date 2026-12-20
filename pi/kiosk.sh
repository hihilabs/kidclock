#!/bin/sh
# Runs inside cage on tty1: rotate the panel to landscape, then the kid page full screen.
. "$HOME/kidclock/kid.env"
# Which version of this script is running? After an update the clock's server compares and restarts it.
sha256sum "$(readlink -f "$0")" 2>/dev/null | cut -c1-12 > "${XDG_RUNTIME_DIR:-/tmp}/kidclock-kiosk"
# Which screen is plugged in, and does it need turning? (kidclock_hw.py looks.) KIDCLOCK_ROTATE in kid.env wins.
HW="$(dirname "$(readlink -f "$0")")/kidclock_hw.py"
set -- $(python3 "$HW" --screen 2>/dev/null)
TURN="${KIDCLOCK_ROTATE:-auto}"; [ "$TURN" = auto ] && TURN="${2:-90}"
wlr-randr --output "${1:-DSI-1}" --transform "$TURN" 2>/dev/null
set --
# A freeze or power cut leaves Chromium's profile lock behind, and the next start then sits
# without ever opening the page. Only this kiosk uses the profile, so clear the lock.
rm -f "$HOME/.kidclock-chromium/Singleton"*
# KIDCLOCK_LOCAL=1: show the page from this Pi's own server (pi/kidclock-server.service), so the clock
# keeps working when the hub is busy or off. If the local server doesn't answer, fall back to the hub.
URL="$KIDCLOCK_URL"
PAGE="/?kid=$KID"
# KIDCLOCK_STANDALONE=1 (the kidclock image): no hub at all. /start shows setup until the clock
# is set up, then the kid's clock. Wait longer for the server, since nothing else can serve the page.
WAIT=30
[ "$KIDCLOCK_STANDALONE" = 1 ] && { PAGE=/start; WAIT=120; KIDCLOCK_LOCAL=1; }
if [ "$KIDCLOCK_LOCAL" = 1 ]; then
  for i in $(seq 1 $WAIT); do
    if curl -s -o /dev/null -m2 http://127.0.0.1:8790/version.txt; then URL=http://127.0.0.1:8790; break; fi
    sleep 1
  done
fi
# A new sound output starts at 40%, too quiet for an alarm. The clock has its own alarm volume.
[ "$KIDCLOCK_STANDALONE" = 1 ] && (for i in 1 2 3 4 5 6; do wpctl set-volume @DEFAULT_AUDIO_SINK@ 1.0 2>/dev/null && break; sleep 5; done) &
exec chromium --kiosk --ozone-platform=wayland \
  --noerrdialogs --disable-infobars --no-first-run --disable-session-crashed-bubble \
  --autoplay-policy=no-user-gesture-required --disable-pinch --overscroll-history-navigation=0 --password-store=basic \
  --disable-features=Translate,LocalNetworkAccessChecks --check-for-update-interval=31536000 \
  --user-data-dir="$HOME/.kidclock-chromium" \
  "$URL$PAGE"
