# kidclock

A bedside touchscreen clock for kids, built on a Raspberry Pi with a touchscreen. Each kid gets
their own screen with:

- a big clock (digital or analog), weather, and "what to wear" for today
- morning chores they tap off, with stickers or streaks, and a note to parents when they're done
- a grocery wish list they can add to from the screen
- wake-up alarms with gentle sounds, snooze and a sunrise on the screen; they work with no network
- "did they get up?": parents hear when an alarm is turned off, and if one is still going after 10 minutes
  or didn't ring; an alarm can also be a Plex playlist that starts soft
- it grows with them: little, kid, teen and grown-up looks follow the birthday (or pick one)
- countdowns, quotes, and a photo frame when nobody's touched it for a few minutes
- optional: music and cartoons from your own Plex server, and updates to a Discord channel or ntfy
- optional: 📚 stories, audiobooks from your own Audiobookshelf server, each kid's place kept, with a
  sleep timer that always runs after bedtime

Parents run everything from a **parent page** in any browser on the home network. Linked clocks share
one page, and one button updates them all.

**On a phone,** open `/parents` on any clock or the home server (e.g. `http://alex-clock.local/parents`, or
`http://<hub>:8790/parents`) and add it to the home screen. It sends messages that pop up on the clocks and
changes alarms, bedtime, cartoons, chores and volume, over the home Wi-Fi only: no account, no app store,
no internet. Link the clocks first to see every kid in one place.
**From the kids** in the app shows their messages and alarms that didn't ring or are still going, so Discord and
ntfy are optional. The app can't buzz a phone; set one of those up if you want that.

## Two ways to run it

- **One clock, no server:** flash the [kid clock image](image/README.md) to the Pi's SD card and
  set it up on the touchscreen. It runs on its own and updates itself.
- **Several clocks and a home server** (below): one hub serves every kid's screen, with music and
  cartoons from Plex.

## How it fits together

```
 home server ("the hub")                     each kid's Raspberry Pi
 ┌───────────────────────────┐               ┌──────────────────────────────┐
 │ docker: kidclock :8790    │  ◄── Wi-Fi ── │ Chromium full screen showing │
 │  app/   the code          │               │ http://<hub>:8790/?kid=alex  │
 │  data/  your settings     │               └──────────────────────────────┘
 └───────────────────────────┘
   parent page: http://<hub>:8790/admin
```

The hub can be any always-on computer that runs Docker (a NAS, an old laptop, a mini PC).
Nothing leaves your house unless you turn on ntfy or Discord.

## What you need

- A hub computer with Docker and Docker Compose.
- Per kid: a Raspberry Pi (a Pi 4 or 5 works well) with the official 7" touchscreen or similar,
  running Raspberry Pi OS (64-bit). Optional: a speaker for music.
- Optional: a Plex server for music and cartoons.
- Optional: an [Audiobookshelf](https://www.audiobookshelf.org) server for stories.

## 1. Set up the hub

```sh
git clone <this repo> kidclock
cd kidclock
./setup.sh                 # copies examples/data/* into data/ (your settings, never committed)
```

Then edit:

- `data/config.json`
  - `kids`: one entry per kid. The key (`alex`, `sam`) is what goes in the screen's address;
    `name` is what the screen shows. Rename, add or remove kids here.
  - `lat` / `lon`: your location, for the weather (in Google Maps, right-click your house to copy them).
  - `parent_pin`: the PIN for the settings on each kid's screen. **Change it from 1234.**
- `.env`: set `TZ` to your time zone, e.g. `TZ=America/Chicago`.

Start it:

```sh
docker compose up -d
```

To let the hub find other kid clocks in your home (Linked clocks on the parent page), also put the hub's own
address in `.env`: `KIDCLOCK_LAN=192.168.1.10`. `sync.sh` does this by itself.

Open `http://<hub-address>:8790/admin` for the parent page, and `http://<hub-address>:8790/?kid=alex`
to see a kid's screen in your own browser before any Pi is involved.

> The parent page has no password, so keep port 8790 on your home network only. Don't forward it
> through your router. Use Tailscale or a VPN if you want it from outside the house.

## 2. Set up each Pi

The Pi boots straight into the clock: no desktop, Chromium full screen. You set it up from the hub
over SSH.

1. Flash Raspberry Pi OS (64-bit) with Raspberry Pi Imager. In its settings, turn on SSH, set a
   user (e.g. `pi`) and your Wi-Fi.
2. On the hub, make an SSH key for kidclock (once) and copy it to the Pi:
   ```sh
   sudo ssh-keygen -t ed25519 -N "" -f /root/.ssh/kidclock
   sudo ssh-copy-id -i /root/.ssh/kidclock.pub pi@<pi-address>
   ```
   The Pi user also needs passwordless `sudo`, which Raspberry Pi OS gives the first user by default.
3. Make the Pi's settings file from the example:
   ```sh
   cp pi/kid.example.env pi/kid.alex.env
   ```
   Set `KID=alex` and `KIDCLOCK_URL=http://<hub-address>:8790`.
4. Install, then restart the Pi:
   ```sh
   sudo pi/install.sh alex <pi-address> pi
   ```

`install.sh` adds the Pi to `pi/hosts.txt`. To undo everything on a Pi, run `~/kidclock/rollback.sh` on it.

**On the kid's screen:** hold the clock for 3 seconds, then enter the parent PIN, for bedtime, wake
time, volume, today's chores, a test notification, touch calibration and a QR code for the parent page.

## 3. Keep Pis up to date (optional)

`sync.sh` pushes changes in `app/` and `pi/` to every Pi in `pi/hosts.txt`, restarts the container
when the server changes, and makes the screens reload. Run it from root's cron on the hub every 2 minutes:

```
*/2 * * * * /path/to/kidclock/sync.sh >> /var/log/kidclock-sync.log 2>&1
```

If your checkout has a git remote called `origin`, it also pulls from it first, so pushing to
your own fork deploys by itself. Settings it reads from the environment:

| Variable | Default | What |
|---|---|---|
| `KIDCLOCK_SSH_KEY` | `/root/.ssh/kidclock` | Key used to reach the Pis |
| `KIDCLOCK_CONTAINER` | `kidclock` | Container to restart when `app/server.py` changes |
| `KIDCLOCK_COMMIT_DATA` | `0` | `1` commits parent-page edits to git. Only do this with a **private** repo. |

**Local mode:** set `KIDCLOCK_LOCAL=1` in a kid's `pi/kid.<kid>.env` (needs `sync.sh`) and the Pi
runs its own copy of the server, so its clock keeps working when the hub is off. Check-offs sync
back when the hub returns.

## Optional extras

**Notifications on your phone.** The parents' app shows all the news when you open it. To get a buzz as well, on the parent page, paste a Discord channel webhook (channel settings →
Integrations → Webhooks → New Webhook → Copy Webhook URL), and/or set an
[ntfy](https://ntfy.sh) topic in `data/config.json` (`ntfy_topic`; pick something long and random,
since anyone who knows a public ntfy topic can read it). You get a note when chores are done and an
evening summary.

Linked clocks share this: a clock with no notifications of its own sends its news through one that has them.

**Photos.** Upload photos per kid on the parent page, or paste a shared Google Photos album link.

**Music (Plex + Plexamp).** Fill in `data/secrets.json`:

| Key | What |
|---|---|
| `plex_url` | How the hub reaches Plex, e.g. `http://192.168.1.50:32400` |
| `plex_public_host` | Plex's address as the Pis see it (LAN or Tailscale IP) |
| `plex_token` | Your Plex token ([how to find it](https://support.plex.tv/articles/204059436-finding-an-authentication-token-x-plex-token/)) |
| `plex_machine_id` | Your server's machine identifier (`http://<plex>:32400/identity`) |

Install Plexamp headless on each Pi (it needs **Node 20**; Node 22 fails with "Module did not
self-register") and set the kid's `player` to `http://<pi-address>:32500` in `data/config.json`.
Playlists you share with a kid's Plex Home profile show up behind the 🎵 button.

**Standalone clocks** need none of the above: on the clock's parent page, **This home → Music &
cartoons** signs in to Plex with a code, picks the kid's Plex profile, and puts Plexamp on the clock
with one button.

**Cartoons.** With Plex set up, the 📺 button opens a shelf of posters: every show and movie tagged
Animation that the kid's Plex profile can see. They tap a show and an episode, and the show carries on
from there; 🎲 **Surprise me** picks for them, a different show each time, and what they starred more often. 👎 **Not for me** puts a show
away (they can take it back). Turn it on per kid on the parent page, with allowed hours and minutes per
day. The same 📺 tile lists everything they can pick from: untick what they shouldn't see, or search
for a word ("galaxy") and hide everything it finds at once. Only the clock changes, nothing in Plex.

**Holidays.** On the day itself the screen dresses up: snow, snowmen and Santa flying past on
Christmas Day, bats and pumpkins on Halloween, with New Year's Day and Valentine's Day too. That day
the 📺 button plays episodes and animated films about the holiday first (a word like "Christmas" or
"Santa" in the title). It starts and ends with the date; switch it off per kid under **Holiday fun**
on the parent page. To add a holiday, add a row to `app/holidays.py`.

**Stories (Audiobookshelf).** Give the books you want on the clocks the tag `Kids` in Audiobookshelf.
Then open a kid's 📚 Stories tile on the parent page and sign in once as an Audiobookshelf admin:
the clock makes each kid a login that sees only books tagged `Kids`, keeps that login's API key in
`data/secrets.json`, and forgets the admin password. On the clock, 📚 on the music card opens the
shelf; a book plays on the clock's own speaker and its place is kept in Audiobookshelf, so the
Audiobookshelf phone app carries on from there (give the kid's login a password in Audiobookshelf
to use it). After bedtime a story stops by itself after the minutes you pick (or isn't allowed).
A home server's Pis reach Audiobookshelf at `plex_public_host`, like Plex.

**Bluetooth speakers.** Pair them from the kid's screen settings.

## Files

| Path | What |
|---|---|
| `app/server.py` | The server (Python standard library only): screens, parent page, chores, Plex relay |
| `app/stories.py` | Stories: Audiobookshelf logins, the shelf, and the audio passed through to the screen |
| `app/www/` | Kid screen (`index.html`, `app.js`, `style.css`) and parent page (`admin.html`) |
| `examples/data/` | Starting settings that `setup.sh` copies into `data/` |
| `data/` | Your family's settings, photos and state. Ignored by git; back it up. |
| `pi/` | What runs on each Pi, and `install.sh` / `rollback.sh` |
| `sync.sh` | Optional cron job that keeps the Pis up to date |

## License

MIT. See `LICENSE`. Use it, change it, share it with your friends.
