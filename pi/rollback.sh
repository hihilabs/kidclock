#!/bin/sh
# Put this Pi back the way it was: desktop + MagicMirror.
set -x
touch "$HOME/kidclock/disabled"
rm -f "$HOME/.bash_profile"   # kidclock created it; .profile is untouched
sudo rm -f /etc/cron.d/kidclock-backlight /etc/cron.d/kidclock-watch /etc/udev/rules.d/99-kidclock-touch.rules
if [ -f "$HOME/kidclock/disabled-services" ]; then
  xargs -r sudo systemctl enable < "$HOME/kidclock/disabled-services"
else
  sudo systemctl enable "pm2-$(id -un)" 2>/dev/null   # older installs didn't record this
fi
sudo raspi-config nonint do_boot_behaviour B4   # desktop autologin
command -v pm2 >/dev/null && pm2 resurrect >/dev/null 2>&1
echo "reboot to finish"
