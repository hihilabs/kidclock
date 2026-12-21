#!/bin/bash
# kidclock sync, run by cron on the hub (your home server) every 2 minutes. Optional: you only
# need it if you want changes pushed to git to deploy themselves, or Pis kept up to date.
#   1. If KIDCLOCK_COMMIT_DATA=1, commit parent edits made on /admin to your own (private!) repo.
#   2. If the checkout has an "origin" remote, pull what was pushed there and push data commits back.
#   3. Deploy what changed: restart the container for server.py, copy pi/ to any Pi that
#      doesn't have the current files yet, and bump app/www/version.txt so the kiosk pages reload.
set -uo pipefail
cd "$(dirname "$0")"
exec 9>/var/lock/kidclock-sync.lock
flock -n 9 || exit 0
touch pi/hosts.txt   # no Pis listed yet is fine

export GIT_TERMINAL_PROMPT=0
export GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=10'
log() { echo "$(date -Is) $*"; }
KEY=${KIDCLOCK_SSH_KEY:-/root/.ssh/kidclock}
CONTAINER=${KIDCLOCK_CONTAINER:-kidclock}
SSH=(-i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8
     -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR)

if [ "${KIDCLOCK_COMMIT_DATA:-0}" = 1 ]; then
  git add -f data/config.json data/chores.json data/quotes.json
  if ! git diff --cached --quiet; then
    git -c user.name="kidclock admin" -c user.email="kidclock@localhost" commit -qm "data: edits from the parent page"
    log "committed parent edits"
  fi
fi

before=$(git rev-parse HEAD)
if git remote get-url origin >/dev/null 2>&1; then
  if ! git pull -q --rebase --autostash origin main 2>/tmp/kidclock-pull.err; then
    git rebase --abort 2>/dev/null
    log "PULL FAILED: $(tr '\n' ' ' </tmp/kidclock-pull.err)"
  fi
  [ -n "$(git rev-list origin/main..HEAD 2>/dev/null)" ] && git push -q origin HEAD:main && log "pushed"
fi
after=$(git rev-parse HEAD)

deploy_pi() {  # kid ip user
  local kid=$1 ip=$2 user=$3
  scp -q "${SSH[@]}" pi/kiosk.sh pi/kiosk-watch.sh pi/backlight.py pi/rollback.sh pi/harden.sh pi/btagent.py pi/kidclock_hw.py "$user@$ip:kidclock/" &&
  ssh -n "${SSH[@]}" "$user@$ip" "mkdir -p ~/.config/systemd/user" &&
  scp -q "${SSH[@]}" pi/kidclock-bt.service "$user@$ip:.config/systemd/user/" &&
  ssh -n "${SSH[@]}" "$user@$ip" "mkdir -p ~/.config/wireplumber/wireplumber.conf.d" &&
  scp -q "${SSH[@]}" pi/51-kidclock-bt.conf "$user@$ip:.config/wireplumber/wireplumber.conf.d/" &&
  scp -q "${SSH[@]}" "pi/kid.$kid.env" "$user@$ip:kidclock/kid.env" &&
  scp -q "${SSH[@]}" pi/bash_profile "$user@$ip:.bash_profile" &&
  ssh -n "${SSH[@]}" "$user@$ip" "echo '* * * * * root /usr/bin/python3 /home/$user/kidclock/backlight.py' | sudo tee /etc/cron.d/kidclock-backlight >/dev/null;
    echo '* * * * * root /bin/sh /home/$user/kidclock/kiosk-watch.sh' | sudo tee /etc/cron.d/kidclock-watch >/dev/null;
    sudo bash /home/$user/kidclock/harden.sh;
    export XDG_RUNTIME_DIR=/run/user/\$(id -u); systemctl --user daemon-reload; systemctl --user enable kidclock-bt >/dev/null 2>&1; systemctl --user restart kidclock-bt; true" &&
  deploy_app "$kid" "$ip" "$user" &&
  # Restart the screen last, once the new page and server are in place: restarting it before
  # deploy_app copied the files left it showing the old page until someone restarted it again.
  ssh -n "${SSH[@]}" "$user@$ip" "p=\$(pgrep -f '^cage -s'); [ -n \"\$p\" ] && { kill \$p; sleep 3; kill -9 \$p 2>/dev/null; }; true" &&
  mkdir -p data/health && scp -q "${SSH[@]}" "$user@$ip:kidclock/health.txt" "data/health/$kid.txt"
}

# The page and server also live on each Pi (local mode, KIDCLOCK_LOCAL=1 in its kid.env), so the
# clock keeps going when the hub is busy. The Pi gets a copy of secrets.json with Plex reached at
# plex_public_host (an address the Pi can reach, e.g. the hub's LAN or Tailscale IP).
# The local server only runs where local mode is on; otherwise it is stopped.
deploy_app() {  # kid ip user
  local kid=$1 ip=$2 user=$3 sec
  sec=$(mktemp) && python3 - "$sec" <<'PY' &&
import json, sys
s = json.load(open("data/secrets.json"))
from urllib.parse import urlparse
if s.get("plex_public_host"):
    s["plex_url"] = f"http://{s['plex_public_host']}:{urlparse(s.get('plex_url', '')).port or 32400}"
if s.get("abs_url"):  # Stories: reach Audiobookshelf the way the Pi reaches Plex (app/stories.py)
    sys.path.insert(0, "app")
    import stories
    s["abs_url"] = stories.host_for_pi(s["abs_url"], s.get("plex_public_host"))
json.dump(s, open(sys.argv[1], "w"))
PY
  ssh -n "${SSH[@]}" "$user@$ip" "mkdir -p ~/kidclock/app/www ~/kidclock/data && chmod 700 ~/kidclock/data" &&
  scp -q "${SSH[@]}" app/*.py "$user@$ip:kidclock/app/" &&
  scp -q "${SSH[@]}" app/www/* "$user@$ip:kidclock/app/www/" &&
  scp -q "${SSH[@]}" "$sec" "$user@$ip:kidclock/data/secrets.json" &&
  scp -q "${SSH[@]}" pi/kidclock-server.service "$user@$ip:.config/systemd/user/" &&
  ssh -n "${SSH[@]}" "$user@$ip" "chmod 600 ~/kidclock/data/secrets.json; export XDG_RUNTIME_DIR=/run/user/\$(id -u); systemctl --user daemon-reload;
    if grep -q '^KIDCLOCK_LOCAL=1' ~/kidclock/kid.env; then systemctl --user enable kidclock-server >/dev/null 2>&1; systemctl --user restart kidclock-server; sleep 2;
    else systemctl --user disable --now kidclock-server >/dev/null 2>&1; fi; true"
  local rc=$?; rm -f "$sec"; return $rc
}

if [ "$before" != "$after" ]; then
  changed=$(git diff --name-only "$before" "$after")
  log "pulled $(git log --oneline "$before..$after" | wc -l) commit(s)"
  if grep -q '^app/[a-z]*\.py' <<<"$changed"; then docker restart "$CONTAINER" >/dev/null && log "restarted container"; fi
fi

# The container can't resolve .local names, so record each Pi's current address for it.
python3 - <<'PY'
import json, socket
out = {}
for line in open("pi/hosts.txt"):
    parts = line.split()
    if len(parts) >= 2 and not parts[0].startswith("#"):
        try: out[parts[1]] = socket.gethostbyname(parts[1])
        except OSError: pass
old = {}
try: old = json.load(open("data/pi-hosts.json"))
except Exception: pass
old.update(out)
# This computer's own home address, so the parent page (inside Docker) knows where to look for other clocks.
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # sends nothing
        old["_lan"] = s.getsockname()[0]
except OSError: pass
json.dump(old, open("data/pi-hosts.json", "w"))
# A key the Pis show this server, so the parent page can ask everyone else for the PIN.
import os, secrets
try:
    sec = json.load(open("data/secrets.json"))
    if not sec.get("sync_key"):
        sec["sync_key"] = secrets.token_urlsafe(24)
        with open(os.open("data/secrets.json.tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f: json.dump(sec, f, indent=1)
        os.replace("data/secrets.json.tmp", "data/secrets.json")
except FileNotFoundError: pass
PY

# The kiosk page polls this and reloads when it changes. Written before the Pi deploy so the Pis'
# local copies get the new number too.
git rev-parse --short HEAD > app/www/version.txt

# Each Pi gets the pi/ files whenever they differ from what it last received, so a Pi that was
# switched off catches up the next time it is on the network.
grep -vE '^\s*(#|$)' pi/hosts.txt | while read -r kid ip user; do
  want=$(cat pi/kiosk.sh pi/kiosk-watch.sh pi/backlight.py pi/rollback.sh pi/harden.sh pi/btagent.py pi/kidclock_hw.py pi/kidclock-bt.service pi/51-kidclock-bt.conf pi/bash_profile "pi/kid.$kid.env" \
         pi/kidclock-server.service app/*.py app/www/* data/secrets.json | sha1sum | cut -c1-12)
  stamp="data/.deployed-$kid"
  [ "$(cat "$stamp" 2>/dev/null)" = "$want" ] && continue
  ping -c1 -W2 "$ip" >/dev/null 2>&1 || continue
  if deploy_pi "$kid" "$ip" "$user" </dev/null; then
    echo "$want" > "$stamp"; log "deployed pi/ to $kid ($ip)"
  else
    log "DEPLOY FAILED for $kid ($ip)"
  fi
done
# Touch calibration saved from a kiosk: write a libinput matrix on that Pi and restart its kiosk.
grep -vE '^\s*(#|$)' pi/hosts.txt | while read -r kid ip user; do
  f="data/calibration/$kid.json"; stamp="data/calibration/$kid.applied"
  [ -f "$f" ] && [ "$f" -nt "$stamp" ] || continue
  ping -c1 -W2 "$ip" >/dev/null 2>&1 || continue
  m=$(python3 -c 'import json,sys; print(" ".join(str(x) for x in json.load(open(sys.argv[1]))["matrix"]))' "$f")
  if ssh "${SSH[@]}" "$user@$ip" "echo 'ACTION==\"add|change\", KERNEL==\"event*\", ATTRS{name}==\"*Goodix*\", ENV{LIBINPUT_CALIBRATION_MATRIX}=\"$m\"' | sudo tee /etc/udev/rules.d/99-kidclock-touch.rules >/dev/null &&
      sudo udevadm control --reload && sudo udevadm trigger --action=change --subsystem-match=input && pkill -f '^cage -s'; true" </dev/null; then
    touch "$stamp"; log "applied touch calibration on $kid: $m"
  else
    log "TOUCH CALIBRATION FAILED for $kid ($ip)"
  fi
done

