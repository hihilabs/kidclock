// Kid Clock kiosk page. One kid per screen: ?kid=alex
const KID = new URLSearchParams(location.search).get("kid") || "alex";
const $ = (id) => document.getElementById(id);
let cfg = { kid: {} };

const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};

async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  if (!r.ok) throw new Error(r.status);
  return r.json();
}

/* ---------- clock + night/morning ---------- */
const mins = (hhmm) => { const [h, m] = (hhmm || "0:0").split(":").map(Number); return h * 60 + m; };
let wokenUntil = 0;
// little, kid, teen or adult: from the birthday, or picked on the parent page
const stage = () => cfg.kid.stage_now || "kid";
const grown = () => ["teen", "adult"].includes(stage());

function tick() {
  const now = new Date();
  let h = now.getHours() % 12 || 12;
  const m = String(now.getMinutes()).padStart(2, "0");
  $("time").textContent = `${h}:${m}`;
  $("ampm").textContent = now.getHours() < 12 ? "AM" : "PM";
  $("night-time").textContent = `${h}:${m}`;
  $("date").textContent = now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });

  const t = now.getHours() * 60 + now.getMinutes();
  const bed = mins(cfg.kid.bedtime || "20:00"), wake = mins(cfg.kid.wake || "07:00");
  // an alarm before the usual wake time means they're up: no more night screen
  const night = (bed > wake ? (t >= bed || t < wake) : (t >= bed && t < wake)) && !window.alarmUp?.(now, wake);
  const morning = t >= wake && t < wake + 60 && !grown();  // teens and grown-ups don't need an OK to get up
  $("night").hidden = !night || Date.now() < wokenUntil;
  $("morning").hidden = !morning || Date.now() < wokenUntil;

  window.onTick?.(now, { night, morning, bed, wake, t });

  // daily refresh at 3:00 picks up any page updates
  if (now.getHours() === 3 && now.getMinutes() === 0 && now.getSeconds() < 2) location.reload();
}
// tap the night or morning screen to peek at the normal screen for 30 seconds
for (const id of ["night", "morning"]) {
  $(id).addEventListener("click", () => { wokenUntil = Date.now() + 30000; tick(); });
}

/* ---------- weather + what to wear ---------- */
const WX = [
  [[0], "☀️", "🌙", "Sunny"], [[1], "🌤️", "🌙", "Mostly sunny"], [[2], "⛅", "☁️", "Partly cloudy"],
  [[3], "☁️", "☁️", "Cloudy"], [[45, 48], "🌫️", "🌫️", "Foggy"], [[51, 53, 55, 56, 57], "🌦️", "🌧️", "Drizzle"],
  [[61, 63, 65, 66, 67], "🌧️", "🌧️", "Rain"], [[71, 73, 75, 77], "❄️", "❄️", "Snow"],
  [[80, 81, 82], "🌦️", "🌧️", "Showers"], [[85, 86], "🌨️", "🌨️", "Snow showers"], [[95, 96, 99], "⛈️", "⛈️", "Thunderstorm"],
];
const wxFor = (code) => WX.find((w) => w[0].includes(code)) || WX[2];
const isRain = (c) => (c >= 51 && c <= 67) || (c >= 80 && c <= 82) || c >= 95;
const isSnow = (c) => (c >= 71 && c <= 77) || c === 85 || c === 86;

function wearFor(w) {
  const now = new Date();
  const tomorrow = now.getHours() >= 16;
  const day = new Date(now); if (tomorrow) day.setDate(day.getDate() + 1);
  const ymd = day.toLocaleDateString("en-CA");
  const startH = tomorrow ? 7 : Math.max(7, now.getHours());
  const idx = w.hourly.time.map((t, i) => [t, i])
    .filter(([t]) => t.startsWith(ymd) && +t.slice(11, 13) >= startH && +t.slice(11, 13) <= 17)
    .map(([, i]) => i);
  if (!idx.length) idx.push(0);
  const pick = (k) => idx.map((i) => w.hourly[k][i]);
  const feels = Math.round(Math.min(...pick("apparent_temperature")));
  const warmest = Math.round(Math.max(...pick("apparent_temperature")));
  const rain = Math.max(...pick("precipitation_probability")) >= 40 || pick("weather_code").some(isRain);
  const snow = pick("weather_code").some(isSnow);
  const uv = Math.max(...pick("uv_index"));

  const items = [["👕", "T-shirt"]];
  let layers = 1;
  if (feels < 52) { items.push(["🧶", "Hoodie"]); layers++; }
  else if (feels < 62) { items.push(["🧶", "Hoodie or sweater"]); layers++; }
  if (feels < 30) { items.push(["🧥", "Winter coat"]); layers++; }
  else if (feels < 40) { items.push(["🧥", "Warm coat"]); layers++; }
  else if (feels < 52) { items.push([rain ? "☔" : "🧥", rain ? "Raincoat" : "Jacket"]); layers++; }
  if (rain && feels >= 52) items.push(["☔", "Raincoat"]);
  items.push(feels >= 72 ? ["🩳", "Shorts"] : ["👖", "Pants"]);
  if (feels < 40) items.push(["🧢", "Warm hat"]);
  if (feels < 32 || snow) items.push(["🧤", "Gloves"]);
  if (feels < 25) items.push(["🧣", "Scarf"]);
  if (snow) items.push(["🥾", "Snow boots"]);
  else if (rain) items.push(["🥾", "Rain boots"]);
  if (uv >= 6 && warmest >= 62) items.push(["🧴", "Sunscreen"]);

  return { when: tomorrow ? "Wear tomorrow" : "Wear today", items, layers, feels, warmest };
}

function renderWeather(w) {
  const c = w.current, d = wxFor(c.weather_code);
  $("wx-icon").textContent = c.is_day ? d[1] : d[2];
  $("wx-temp").textContent = Math.round(c.temperature_2m);
  $("wx-desc").textContent = `${d[3]} · feels ${Math.round(c.apparent_temperature)}°`;
  $("wx-hi").textContent = Math.round(w.daily.temperature_2m_max[0]);
  $("wx-lo").textContent = Math.round(w.daily.temperature_2m_min[0]);

  window.onWeather?.(w);
  const wear = wearFor(w);
  $("wear-when").textContent = wear.when;
  $("wear-layers").textContent = `${wear.layers} layer${wear.layers > 1 ? "s" : ""} · ${wear.feels}–${wear.warmest}°`;
  $("wear-items").innerHTML = wear.items
    .map(([e, label]) => `<div class="wear-item"><span class="e">${e}</span>${label}</div>`).join("");
}

async function loadWeather() {
  if (cfg.lat == null) return;
  const url = "https://api.open-meteo.com/v1/forecast?" + new URLSearchParams({
    latitude: cfg.lat, longitude: cfg.lon, timezone: "auto", forecast_days: 2,
    temperature_unit: "fahrenheit", wind_speed_unit: "mph",
    current: "temperature_2m,apparent_temperature,weather_code,is_day",
    hourly: "apparent_temperature,precipitation_probability,weather_code,uv_index",
    daily: "temperature_2m_max,temperature_2m_min,sunrise,sunset",
  });
  try {
    const w = await getJSON(url);
    store.set("wx", w);
    renderWeather(w);
  } catch {
    const w = store.get("wx");
    if (w) renderWeather(w);
  }
}

/* ---------- chores ---------- */
let partyShownFor = store.get("partyShownFor");

function renderChores(list) {
  const ul = $("chore-list");
  if (!list.length) {
    ul.innerHTML = `<li class="empty">No chores today! 🎈</li>`;
    $("chores-count").textContent = "";
    return;
  }
  ul.innerHTML = "";
  for (const c of list) {
    const li = document.createElement("li");
    li.className = c.done ? "done" : "";
    li.innerHTML = `<span class="e"></span><span class="label"></span><span class="val"></span><span class="check">✓</span>`;
    li.querySelector(".e").textContent = c.icon;
    li.querySelector(".label").textContent = c.label;
    if (c.value) li.querySelector(".val").textContent = `$${c.value.toFixed(2)}`;
    li.addEventListener("click", () => toggleChore(c, li));
    ul.appendChild(li);
  }
  const done = list.filter((c) => c.done).length;
  $("chores-count").textContent = `${done} / ${list.length}`;
  window.onChores?.(list);

  const today = new Date().toLocaleDateString("en-CA");
  if (done === list.length && partyShownFor !== today) {
    partyShownFor = today;
    store.set("partyShownFor", today);
    $("party-msg").textContent = `All done, ${cfg.kid.name || ""}!`;
    $("party").hidden = false;
    setTimeout(() => ($("party").hidden = true), 5000);
  }
}

async function toggleChore(c, li) {
  li.classList.toggle("done"); // instant feedback
  try {
    renderChores(await getJSON("/api/chores/toggle", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kid: KID, id: c.id }),
    }));
  } catch { li.classList.toggle("done"); }
}

async function loadChores() {
  try { renderChores(await getJSON(`/api/chores?kid=${KID}`)); } catch {}
}
$("party").addEventListener("click", () => ($("party").hidden = true));

/* ---------- music (Plexamp headless on this Pi) ---------- */
let cmdId = 1, music = { state: "stopped", volume: 0 };

async function plexamp(path, params = {}) {
  const q = new URLSearchParams({ ...params, type: "music", commandID: cmdId++, "X-Plex-Client-Identifier": `kidclock-${KID}` });
  const r = await fetch(`/api/player/${KID}${path}?${q}`);
  if (!r.ok) throw new Error(r.status);
  return r.text();
}

async function pollMusic() {
  try {
    music = await getJSON(`/api/music/now?kid=${KID}`);
    const cap = Math.max(cfg.kid.max_volume ?? 100, window.alarmMusicCap?.() || 0);  // a music alarm may be louder
    if (music.volume > cap) { await plexamp("/player/playback/setParameters", { volume: cap }); music.volume = cap; }
  } catch { music.state = "offline"; }
  renderMusic();
}

function renderMusic() {
  if (window.storyCard?.()) return;  // a book is loaded (stories.js): the card shows it
  const playing = music.state === "playing";
  const active = playing || music.state === "paused";
  const storiesOnly = !!cfg.standalone && !cfg.kid.player;  // no Plexamp here: the card is for stories (stories.js)
  $("open-music").hidden = storiesOnly;
  $("playpause").textContent = playing ? "⏸" : "▶";
  $("music-state").textContent = storiesOnly ? "📚 Tap 📚 for a story" : active && music.title
    ? `${music.title}${music.artist ? " · " + music.artist : ""}`
    : { stopped: "♪ Tap 🎵 to pick music", offline: "♪ Music is off" }[music.state] || "♪ Music";
  const art = active && music.art;
  $("np-art").hidden = !art;
  if (art && $("np-art").getAttribute("src") !== art) $("np-art").src = art;
  $("music-bar").style.width = music.duration ? `${(100 * music.time) / music.duration}%` : "0";
  $("vol-bar").style.width = `${music.volume}%`;
}

/* playlist picker: playlists shared to this kid in Plex */
let shuffle = true;
async function openPicker() {
  $("picker").hidden = false;
  const tiles = $("tiles");
  let list = [];
  try { list = await getJSON(`/api/music/playlists?kid=${KID}`); } catch {}
  tiles.innerHTML = list.length ? "" : `<div class="empty">No playlists yet. Ask a grown-up to share one with you in Plex.</div>`;
  for (const p of list) {
    const t = document.createElement("button");
    t.className = "tile";
    t.innerHTML = `${p.art ? `<img alt="">` : `<div class="noart">🎵</div>`}<div class="name"></div><div class="count"></div>`;
    if (p.art) t.querySelector("img").src = p.art;
    t.querySelector(".name").textContent = p.title;
    t.querySelector(".count").textContent = `${p.count} songs`;
    t.addEventListener("click", async () => {
      $("picker").hidden = true;
      await window.storyStop?.();  // music now: put the book away (its place is kept)
      await fetch("/api/music/play", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ kid: KID, id: p.id, shuffle }),
      }).catch(() => {});
      setTimeout(pollMusic, 1500);
    });
    tiles.appendChild(t);
  }
}
$("open-music").addEventListener("click", openPicker);
$("close-picker").addEventListener("click", () => ($("picker").hidden = true));
$("shuffle").addEventListener("click", () => {
  shuffle = !shuffle;
  $("shuffle").classList.toggle("on", shuffle);
});

$("playpause").addEventListener("click", async () => {
  if (window.storyControl?.("toggle")) return;
  await plexamp(music.state === "playing" ? "/player/playback/pause" : "/player/playback/play").catch(() => {});
  pollMusic();
});
document.querySelectorAll("[data-cmd]").forEach((b) => b.addEventListener("click", async () => {
  if (window.storyControl?.(b.dataset.cmd)) return;
  await plexamp(`/player/playback/${b.dataset.cmd}`).catch(() => {});
  pollMusic();
}));
document.querySelectorAll("[data-vol]").forEach((b) => b.addEventListener("click", async () => {
  const cap = cfg.kid.max_volume ?? 100;
  const v = Math.max(0, Math.min(cap, music.volume + Number(b.dataset.vol)));
  await plexamp("/player/playback/setParameters", { volume: v }).catch(() => {});
  music.volume = v; renderMusic();
}));

/* ---------- photo frame: daytime, after a few minutes without a touch ---------- */
let photos = [], photoIdx = 0, lastTouch = Date.now(), photoTimer = null;
const IDLE_MS = 3 * 60 * 1000, SLIDE_MS = 15 * 1000;

async function loadPhotos() {
  try { photos = await getJSON(`/api/photos?kid=${KID}`); } catch {}
  photos.sort(() => Math.random() - 0.5);
}

function showNextPhoto() {
  if (!photos.length) return;
  const imgs = [$("ph-a"), $("ph-b")];
  const next = imgs.find((i) => !i.classList.contains("show")), cur = imgs.find((i) => i !== next);
  next.onload = () => { next.classList.add("show"); cur.classList.remove("show"); };
  const src = photos[photoIdx++ % photos.length];
  next.src = src.startsWith("/") ? src : `${src}=w1280-h720`;
  $("ph-time").textContent = $("time").textContent;
  $("ph-wx").textContent = `${$("wx-icon").textContent} ${$("wx-temp").textContent}°`;
}

function photoCheck() {
  const nightOrMorning = !$("night").hidden || !$("morning").hidden;
  const want = photos.length && !nightOrMorning && Date.now() - lastTouch > IDLE_MS;
  if (want && $("photos").hidden) {
    $("photos").hidden = false;
    showNextPhoto();
    photoTimer = setInterval(showNextPhoto, SLIDE_MS);
  } else if (!want && !$("photos").hidden) {
    $("photos").hidden = true;
    clearInterval(photoTimer);
  }
  if (!$("photos").hidden) $("ph-time").textContent = $("time").textContent;
}

document.addEventListener("pointerdown", () => (lastTouch = Date.now()), true);
// the overlay swallows the whole tap, so closing it never ticks a chore underneath
$("photos").addEventListener("click", (e) => { e.stopPropagation(); lastTouch = Date.now(); photoCheck(); });

/* ---------- grown-ups settings: hold the clock for 3 seconds, then the PIN ---------- */
let holdTimer = null, pin = "", afterPin = null;
function askPin(then) {
  afterPin = then; pin = ""; renderPin();
  $("pinpad").hidden = false; $("settings").hidden = true; $("grownups").hidden = false;
}
const postJSON = (url, body) => getJSON(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const clockEl = $("clockbox");

clockEl.addEventListener("pointerdown", () => {
  holdTimer = setTimeout(() => {
    askPin(openSettings);
  }, 3000);
});
for (const ev of ["pointerup", "pointerleave", "pointercancel"]) clockEl.addEventListener(ev, () => clearTimeout(holdTimer));

function renderPin(bad = false) {
  $("pin-dots").innerHTML = "<i></i>".repeat(pin.length);
  $("pin-dots").classList.toggle("bad", bad);
}
document.querySelectorAll(".keys button").forEach((b) => b.addEventListener("click", async () => {
  const k = b.dataset.k;
  if (k === "x") { $("grownups").hidden = true; return; }
  pin = k === "back" ? pin.slice(0, -1) : (pin + b.textContent).slice(0, 8);
  renderPin();
  if (pin.length >= 4) {
    const r = await postJSON("/api/pin", { pin }).catch(() => ({}));
    if (r.ok) afterPin();
    else if (pin.length === 8) { renderPin(true); pin = ""; setTimeout(renderPin, 700); }
  }
}));

function fmtTime(hhmm) {
  const [h, m] = hhmm.split(":").map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}
function renderSettings() {
  $("gu-bedtime").textContent = fmtTime(cfg.kid.bedtime || "20:00");
  $("gu-wake").textContent = fmtTime(cfg.kid.wake || "07:00");
  $("gu-alarm_volume").textContent = `${cfg.kid.alarm_volume ?? 60}%`;
  $("gu-max_volume").textContent = `${cfg.kid.max_volume ?? 70}%`;
}
function openSettings() {
  $("pinpad").hidden = true; $("settings").hidden = false; $("gu-msg").textContent = "";
  renderSettings();
  window.onSettingsOpen?.();
  document.querySelector('[data-act="playlists"]').hidden = !!cfg.standalone && !cfg.kid.player;
  document.querySelector('[data-act="wifi"]').hidden = !cfg.standalone;  // only a standalone clock manages its own Wi-Fi
  const url = cfg.admin_url || `${location.origin}/admin`;  // on a Pi the page is local; the parent page is on the hub
  $("admin-url").textContent = cfg.local_url ? `${cfg.local_url.replace("http://", "")} or ${url.replace("http://", "")}` : url;
  if (window.QRCode && !$("qr").childElementCount) new QRCode($("qr"), { text: url, width: 104, height: 104 });
}
$("gu-close").addEventListener("click", () => ($("grownups").hidden = true));

document.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", async () => {
  const key = b.dataset.step, by = Number(b.dataset.by);
  let val;
  if (key === "max_volume") val = Math.max(0, Math.min(100, (cfg.kid.max_volume ?? 70) + by));
  else if (key === "alarm_volume") val = Math.max(10, Math.min(100, (cfg.kid.alarm_volume ?? 60) + by));
  else {
    const t = (mins(cfg.kid[key] || (key === "wake" ? "07:00" : "20:00")) + by + 1440) % 1440;
    val = `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`;
  }
  cfg.kid[key] = val;
  renderSettings();
  await postJSON("/api/admin/settings", { kid: KID, [key]: val }).catch(() => {});
}));

const say = (msg) => ($("gu-msg").textContent = msg);
document.querySelectorAll("[data-act]").forEach((b) => b.addEventListener("click", async () => {
  const act = b.dataset.act;
  if (act === "reset") {
    await postJSON("/api/admin/reset-chores", { kid: KID }).catch(() => {});
    partyShownFor = null; store.set("partyShownFor", null); loadChores(); say("Chores reset ✓");
  }
  if (act === "photos") {
    await loadPhotos();
    if (!photos.length) return say("No photos yet. Add some on the parent page.");
    $("grownups").hidden = true; lastTouch = 0; photoCheck();
  }
  if (act === "playlists") { await postJSON("/api/admin/refresh-playlists", {}).catch(() => {}); say("Checking Plex for new playlists ✓"); }
  if (act === "notify") { await postJSON("/api/admin/test-notify", {}).catch(() => {}); say("Test notification sent ✓"); }
  if (act === "calibrate") startCalibration();
  if (act === "reload") location.reload();
  if (act === "wifi") location.href = "/setup.html?wifi=1";
}));

/* ---------- touch calibration: tap 4 targets; every tap counts wherever it lands ---------- */
const CAL_TARGETS = [[0.1, 0.12], [0.9, 0.12], [0.9, 0.88], [0.1, 0.88]];
let calPoints = null;

function startCalibration() {
  calPoints = [];
  $("grownups").hidden = true;
  $("calib").hidden = false;
  showCalTarget();
}
function showCalTarget() {
  const i = calPoints.length, [x, y] = CAL_TARGETS[i];
  Object.assign($("calib-target").style, { left: `${x * 100}%`, top: `${y * 100}%` });
  $("calib-target").hidden = false;
  $("calib-msg").textContent = `Tap the middle of the target (${i + 1} of ${CAL_TARGETS.length})`;
}
$("calib").addEventListener("pointerdown", async (e) => {
  e.stopPropagation();
  if (!calPoints) { $("calib").hidden = true; return; }  // finished: any tap closes
  const o = [e.clientX / innerWidth, e.clientY / innerHeight];
  Object.assign($("calib-hit").style, { left: `${e.clientX}px`, top: `${e.clientY}px` });
  $("calib-hit").hidden = false;
  calPoints.push({ t: CAL_TARGETS[calPoints.length], o });
  if (calPoints.length < CAL_TARGETS.length) return showCalTarget();
  $("calib-target").hidden = true;
  const r = await postJSON("/api/calibration", { kid: KID, points: calPoints }).catch(() => ({}));
  calPoints = null;
  $("calib-msg").textContent = r.ok
    ? "Saved ✓ The screen restarts in about 2 minutes with the new touch settings. Tap to close."
    : "Couldn't save that. Tap to close and try again.";
  setTimeout(() => ($("calib").hidden = true), 20000);
}, true);

// The parent page can start calibration remotely, for when touch is too far off to reach settings.
async function checkCalRequest() {
  if (!$("calib").hidden) return;
  try { if ((await getJSON(`/api/calibrate?kid=${KID}`)).requested) startCalibration(); } catch {}
}

// A standalone clock that was set up before touch calibration existed (or skipped it) asks for the
// four taps once, on its own screen, so touch lines up without a parent having to find the setting.
// It stops asking as soon as a calibration is saved; "Calibrate touch" on the parent page redoes it.
async function firstBootCalibration() {
  if (!cfg.standalone) return;
  try {
    const s = await getJSON("/api/setup/status");
    if (s.local && s.configured && s.calibrated === false && $("calib").hidden) startCalibration();
  } catch {}
}

/* ---------- reload when a new version is deployed (sync.sh writes version.txt) ---------- */
let version = null;
async function checkVersion() {
  try {
    const v = (await (await fetch("version.txt", { cache: "no-store" })).text()).trim();
    if (version && v && v !== version) location.reload();
    version = v || version;
  } catch {}
}

/* ---------- an update waits for the end of the show, then says so ---------- */
let pausedAt = 0, backSoon = false;
function screenBusy() {
  if (!$("ring").hidden || !$("calib").hidden || (window.alarmIn?.() ?? 99) < 10 || window.storyPlaying?.()) return true;
  if (!$("tv").hidden && tv.cur) {  // playing, or paused only just now
    pausedAt = video.paused ? pausedAt || Date.now() : 0;
    return !pausedAt || Date.now() - pausedAt < 5 * 60e3;
  }
  pausedAt = 0;
  return Date.now() - lastTouch < 60e3;
}
// showOver: an episode just ended, so now is the moment. True if the clock is about to restart.
async function restartCheck(showOver = false) {
  if (!cfg.standalone || backSoon) return backSoon;
  const r = await getJSON("/api/restart?screen=1").catch(() => null);
  if (!r?.wanted || backSoon || (showOver ? !$("ring").hidden || (window.alarmIn?.() ?? 99) < 10 : screenBusy())) return backSoon;
  backSoon = true;
  const night = !$("night").hidden;
  $("back-soon").hidden = night;  // don't light up a dark room
  setTimeout(() => postJSON("/api/restart", { ready: true }).catch(() => {}), night ? 0 : 6000);  // time to read it
  const wait = setInterval(async () => {
    await checkVersion();  // the new version is up: this reloads the page
    const s = await getJSON("/api/restart?screen=1").catch(() => null);
    if (s && !s.wanted) { clearInterval(wait); backSoon = false; $("back-soon").hidden = true; }  // called off, or it went back to the old version
  }, 3000);
  return true;
}

/* ---------- boot ---------- */
async function loadConfig() {
  try { cfg = await getJSON(`/api/config?kid=${KID}`); store.set("cfg", cfg); }
  catch { cfg = store.get("cfg") || cfg; }
  if (cfg.pin_reset) location.href = "/setup.html?pin=1";  // reset from the SD card: pick a new parent PIN
  if (cfg.kid.color) document.documentElement.style.setProperty("--kid", cfg.kid.color);
  document.documentElement.dataset.stage = stage();
  $("chores-title").textContent = grown() ? "To do" : cfg.kid.name ? `${cfg.kid.name}'s chores` : "My chores";
  $("night-msg").textContent = grown() ? "Good night" : "Sleepy time";
  window.onConfig?.();
}

(async () => {
  await loadConfig();
  tick(); setInterval(tick, 1000);
  loadWeather(); setInterval(loadWeather, 15 * 60 * 1000);
  loadChores(); setInterval(loadChores, 30 * 1000);
  pollMusic(); setInterval(pollMusic, 2000);
  setInterval(loadConfig, 60 * 1000);  // a new alarm from the parent page gets here within a minute
  checkVersion(); setInterval(checkVersion, 60 * 1000);
  setInterval(restartCheck, 10 * 1000);
  loadPhotos(); setInterval(loadPhotos, 60 * 60 * 1000);
  setInterval(photoCheck, 5000);
  setInterval(checkCalRequest, 5000);
  firstBootCalibration();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
})();
