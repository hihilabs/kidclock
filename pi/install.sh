#!/bin/bash
# Turn a Raspberry Pi OS install into a kidclock kiosk. Run on the hub (the home server):
#   pi/install.sh <kid> <pi-address> [ssh-user]
# The Pi needs the kidclock key in ~/.ssh/authorized_keys and passwordless sudo.
# Undo on the Pi with ~/kidclock/rollback.sh.
set -euo pipefail
cd "$(dirname "$0")"
kid=$1 ip=$2 user=${3:-pi}
KEY=${KIDCLOCK_SSH_KEY:-/root/.ssh/kidclock}
[ -f "kid.$kid.env" ] || { echo "no pi/kid.$kid.env"; exit 1; }
SSH=(-i "$KEY" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8
     -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR)

ssh "${SSH[@]}" "$user@$ip" 'mkdir -p ~/kidclock && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q cage chromium wlr-randr fonts-noto-color-emoji grim pipewire-alsa >/dev/null'
scp -q "${SSH[@]}" kiosk.sh kiosk-watch.sh backlight.py rollback.sh harden.sh btagent.py kidclock_hw.py "$user@$ip:kidclock/"
ssh "${SSH[@]}" "$user@$ip" "mkdir -p ~/.config/systemd/user"
scp -q "${SSH[@]}" kidclock-bt.service "$user@$ip:.config/systemd/user/"
ssh "${SSH[@]}" "$user@$ip" "mkdir -p ~/.config/wireplumber/wireplumber.conf.d"
scp -q "${SSH[@]}" 51-kidclock-bt.conf "$user@$ip:.config/wireplumber/wireplumber.conf.d/"
scp -q "${SSH[@]}" "kid.$kid.env" "$user@$ip:kidclock/kid.env"
scp -q "${SSH[@]}" bash_profile "$user@$ip:.bash_profile"
ssh "${SSH[@]}" "$user@$ip" "set -e
echo '* * * * * root /usr/bin/python3 /home/$user/kidclock/backlight.py' | sudo tee /etc/cron.d/kidclock-backlight >/dev/null
echo '* * * * * root /bin/sh /home/$user/kidclock/kiosk-watch.sh' | sudo tee /etc/cron.d/kidclock-watch >/dev/null
# Turn off MagicMirror however it was started, and record it so rollback.sh can turn it back on.
: > ~/kidclock/disabled-services
for svc in pm2-$user magicmirror; do
  if systemctl is-enabled --quiet \$svc 2>/dev/null; then sudo systemctl disable --now \$svc 2>/dev/null; echo \$svc >> ~/kidclock/disabled-services; fi
done
if command -v pm2 >/dev/null; then pm2 stop all >/dev/null 2>&1 || true; pm2 save >/dev/null 2>&1 || true; fi
sudo loginctl enable-linger $user
XDG_RUNTIME_DIR=/run/user/\$(id -u) systemctl --user enable --now kidclock-bt
sudo raspi-config nonint do_boot_behaviour B2
echo installed on \$(hostname)"
grep -q "^$kid " hosts.txt || echo "$kid $ip $user" >> hosts.txt
echo "Reboot the Pi to start the kiosk:  ssh ... $user@$ip sudo reboot"
