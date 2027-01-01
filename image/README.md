# The kid clock image

A ready-to-flash Raspberry Pi OS image that **is** the kid clock: no home server, no Docker, no
SSH. Flash it, plug the Pi in, and set it up on its own touchscreen.

## What you need

- A Raspberry Pi 4 or 5 with a touchscreen (the official 7" display or Touch Display 2).
- A microSD card, 8 GB or more.
- Raspberry Pi Imager on any computer.

## Flash it

1. Download the `.img.xz` file from
   [release v0.1.1](https://github.com/hihilabs/kidclock/releases/tag/v0.1.1), the newest one with a
   card image. Later releases carry only the app; the clock updates itself to the newest.
2. In Raspberry Pi Imager, choose your Pi, then **Use custom** and pick that file. Skip the
   "OS customisation" (the clock asks for Wi-Fi itself), or use it only to fill in Wi-Fi.
3. Put the card in the Pi and power it on. The first boot takes a couple of minutes.

## Set it up

On the clock's screen:

0. **Touch.** Tap four targets so touches land where your finger is. Taps count wherever
   they land, so this works even when touch is far off. The screen restarts once, then goes on.
1. **Wi-Fi.** Pick your network and type the password. (On Ethernet, or if Imager already
   set Wi-Fi, this step is skipped.) "Skip" works too: the clock runs offline.
2. **Name.** The kid's name, shown on the clock.
3. **Parent PIN.** 4 to 8 numbers, typed twice.
4. **Town.** For the weather and the time zone.

**No touchscreen yet, or setting it up from a phone?** If the clock isn't set up and has no
network after a minute, it opens a Wi-Fi network called **KidClock-Setup**. Join it with your
phone and the setup page opens (or browse to `http://10.42.0.1:8790/setup.html`). Do the
steps there; Wi-Fi comes last, because joining it closes KidClock-Setup.

## After setup

- **Parent page:** hold the clock for 3 seconds, enter the PIN, and scan the QR code, or open
  `http://<kid>-clock.local` (e.g. `http://alex-clock.local`). It asks for the parent PIN.
- **Touch off again?** On the parent page, "Calibrate touch" starts it on the clock. A clock that was set up
  before touch calibration existed asks for the four taps once, on its own, after it updates.
- **Change Wi-Fi:** on the parent page, 📶 Wi-Fi & network. Or on the clock: hold it, PIN, then 📶 Wi-Fi.
  If the new network doesn't work, the clock goes back to the one it had.
- **Remote help:** off by default. Parent page → Advanced lets one person with an SSH key log in as `helper`; turning it
  off removes the login.
- **Wi-Fi trouble?** The clock keeps trying its saved Wi-Fi, every minute at first. On the parent page, 📶 Wi-Fi & network →
  *Make a network report* shows what's going on (no passwords in it).
- **Forgot the PIN?** Put the SD card in a computer and make an empty file called `reset-pin` on the small
  `bootfs` drive. Back in the clock, it asks for a new PIN. Nothing else changes.
- **Updates:** once a day the clock checks this repo's latest release. A new one waits until the show, story or
  alarm is over; then the screen says "We'll be right back!" for about a minute. If the new version doesn't
  start within a minute it goes back to the old one and skips that version. The parent page shows
  the version and has "Check for an update now" and an on/off switch.
- **Offline:** chores, alarms, the clock and photos already on it keep working without internet.
  Weather, notifications and updates wait for the network. A Pi 4 has no battery-backed clock, so
  after a power cut with no internet the time can be off until it's back online. A Pi 5 with its
  RTC battery keeps time.

## How it's built

[pi-gen](https://github.com/RPi-Distro/pi-gen) (Raspberry Pi OS Lite, trixie, 64-bit) plus one
extra stage, `stage-kidclock`. The card image is rebuilt only when this folder changes; it needs a
privileged arm64 build, so it isn't part of a normal release.

Releases are built on our own Forge runner by `.forgejo/workflows/release.yml`, not by GitHub
Actions. To release, change `VERSION` and merge to main on Forge: `image/handoff.py` pushes the code
to GitHub and publishes the app bundle (`kidclock-app-<version>.tar.gz` + `.sha256`) that clocks
update from.

On the clock:

| Path | What |
|---|---|
| `/home/kid/kidclock/current` | The release in use (a link into `releases/`) |
| `/home/kid/kidclock/data` | Settings, chores, photos, history. Never touched by updates. |
| `/home/kid/kidclock/kid.env` | Screen rotation and where updates come from (`KIDCLOCK_UPDATE_REPO`) |
| `kidclock-server.service` | The clock's server, as user `kid`, with `KIDCLOCK_STANDALONE=1` |
| `kidclock-netsetup.service` | Opens KidClock-Setup on first boot when there's no network |
| `kidclock-update.timer` | The daily update check (`/usr/local/sbin/kidclock-update`) |
| `/usr/local/sbin/kidclock-sys` | The only thing the clock may run as root: Wi-Fi, time zone, hostname, updates |

The `kid` account has no password and SSH is off. To get a shell, plug in a keyboard and press
Ctrl+Alt+F2 after setting a password from the card (Raspberry Pi OS's `userconf.txt`), or
turn on SSH with Imager's customisation when you flash.

Music and cartoons from your own Plex server aren't in the image, so a clock without Plex stays
small. On the parent page, **This home → Music & cartoons → Connect Plex** signs in with a code at
plex.tv/link. Cartoons work from there. **Turn music on** downloads Plexamp headless and the Node it
needs (about 40 MB, 150 MB on the card) into `~/kidclock`, signs it in with a claim code from the
same account, and runs it as the `kid` user's `kidclock-plexamp.service` on port 32500. No root,
and Plexamp on a clock needs Plex Pass.
When an alarm rings, music pauses.
