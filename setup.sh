#!/bin/sh
# First-time setup on the hub: copy the example settings into data/ (never overwrites yours).
set -e
cd "$(dirname "$0")"
mkdir -p data
for f in config.json chores.json quotes.json secrets.json; do
  [ -e "data/$f" ] || { cp "examples/data/$f" "data/$f"; echo "created data/$f"; }
done
chmod 700 data
chmod 600 data/secrets.json
[ -e .env ] || { echo "TZ=America/New_York" > .env; echo "created .env (edit TZ to your time zone)"; }
cat <<'MSG'

Next:
  1. Edit data/config.json: your kids' names (the keys, like "alex", go in the screen URL),
     your latitude/longitude for weather, and a new parent_pin.
  2. Edit .env to set TZ to your time zone.
  3. docker compose up -d
  4. Open http://<this-computer>:8790/admin to finish setup, and
     http://<this-computer>:8790/?kid=alex to see a kid's screen.
MSG
