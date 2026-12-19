#!/bin/bash -e
# Turns Raspberry Pi OS Lite into a standalone kid clock. Runs on the build host; the clock app
# bundle (image/bundle.sh) is in files/kidclock-app.tar.gz.
U=${FIRST_USER_NAME:-kid}
[ "$U" = kid ] || { echo "the clock image expects FIRST_USER_NAME=kid"; exit 1; }
H="${ROOTFS_DIR}/home/${U}"
K="$H/kidclock"
F=files

V=$(tar -xzf "$F/kidclock-app.tar.gz" -O ./VERSION)
mkdir -p "$K/releases/$V" "$K/data"
tar -xzf "$F/kidclock-app.tar.gz" -C "$K/releases/$V" --no-same-owner
ln -sfn "releases/$V" "$K/current"
ln -sfn current/app "$K/app"
for f in kiosk.sh kiosk-watch.sh backlight.py btagent.py harden.sh kidclock-netsetup.sh; do
  ln -sfn "current/pi/$f" "$K/$f"
done
install -m 644 "$F/kid.env" "$K/kid.env"
install -m 644 "$K/current/pi/bash_profile" "$H/.bash_profile"
chmod 700 "$K/data"

# Root helper (Wi-Fi, time zone, hostname, updates) and the updater
install -m 755 "$K/current/pi/kidclock-sys" "${ROOTFS_DIR}/usr/local/sbin/kidclock-sys"
install -m 755 "$K/current/pi/kidclock-update" "${ROOTFS_DIR}/usr/local/sbin/kidclock-update"
echo "kid ALL=(root) NOPASSWD: /usr/local/sbin/kidclock-sys" > "${ROOTFS_DIR}/etc/sudoers.d/kidclock"
chmod 440 "${ROOTFS_DIR}/etc/sudoers.d/kidclock"

# Services
for s in kidclock-server.service kidclock-netsetup.service kidclock-update.service kidclock-update.timer; do
  install -m 644 "$F/$s" "${ROOTFS_DIR}/etc/systemd/system/$s"
done
install -D -m 644 "$F/captive.conf" "${ROOTFS_DIR}/etc/NetworkManager/dnsmasq-shared.d/kidclock.conf"

# Bluetooth speakers (user service) and audio routing
install -D -m 644 "$K/current/pi/kidclock-bt.service" "$H/.config/systemd/user/kidclock-bt.service"
mkdir -p "$H/.config/systemd/user/default.target.wants"
ln -sfn ../kidclock-bt.service "$H/.config/systemd/user/default.target.wants/kidclock-bt.service"
install -D -m 644 "$K/current/pi/51-kidclock-bt.conf" "$H/.config/wireplumber/wireplumber.conf.d/51-kidclock-bt.conf"
mkdir -p "${ROOTFS_DIR}/var/lib/systemd/linger"
touch "${ROOTFS_DIR}/var/lib/systemd/linger/${U}"

# Backlight (dim at night, sunrise before wake) and the kiosk/Wi-Fi watchdog
echo "* * * * * root /usr/bin/python3 /home/${U}/kidclock/backlight.py" > "${ROOTFS_DIR}/etc/cron.d/kidclock-backlight"
echo "* * * * * root /bin/sh /home/${U}/kidclock/kiosk-watch.sh" > "${ROOTFS_DIR}/etc/cron.d/kidclock-watch"

# Same hardening as harden.sh: hardware watchdog, small persistent logs, Wi-Fi power saving off
install -d "${ROOTFS_DIR}/etc/systemd/system.conf.d" "${ROOTFS_DIR}/etc/systemd/journald.conf.d" "${ROOTFS_DIR}/var/log/journal"
printf '[Manager]\nRuntimeWatchdogSec=15\nRebootWatchdogSec=2min\n' > "${ROOTFS_DIR}/etc/systemd/system.conf.d/kidclock-watchdog.conf"
printf '[Journal]\nStorage=persistent\nSystemMaxUse=50M\n' > "${ROOTFS_DIR}/etc/systemd/journald.conf.d/kidclock.conf"
install -d "${ROOTFS_DIR}/etc/NetworkManager/conf.d"
printf '[connection]\nwifi.powersave = 2\n' > "${ROOTFS_DIR}/etc/NetworkManager/conf.d/kidclock-wifi.conf"

# Log in on the screen by itself; ~/.bash_profile then starts the kiosk
install -d "${ROOTFS_DIR}/etc/systemd/system/getty@tty1.service.d"
cat > "${ROOTFS_DIR}/etc/systemd/system/getty@tty1.service.d/autologin.conf" <<CONF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin ${U} --noclear %I \$TERM
CONF

on_chroot <<CHROOT
chown -R ${U}:${U} /home/${U}
for g in video render input audio bluetooth netdev; do getent group \$g >/dev/null && usermod -aG \$g ${U} || true; done
systemctl enable kidclock-server.service kidclock-netsetup.service kidclock-update.timer
systemctl set-default multi-user.target
passwd -l ${U}
CHROOT
