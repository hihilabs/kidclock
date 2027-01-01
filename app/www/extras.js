// Kid Clock extras: analog clock, sky + weather background, rewards, info panel, notes,
// quote pop-ups, messages to parents, leave-for-school countdown, sunrise, look settings.
// Loaded after app.js and uses its globals ($, cfg, KID, getJSON, postJSON, mins, store, photos).

let extras = { stats: null, notes: [], quote: null, countdowns: [], calendar: [], nasa: null };
let weather = null;
const pad2 = (n) => String(n).padStart(2, "0");
const nowMins = () => { const d = new Date(); return d.getHours() * 60 + d.getMinutes(); };
const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

function dueOn(days, date = new Date()) {
  const d = (days || "weekdays").toLowerCase(), wd = DAYS[date.getDay()];
  if (d.includes("weekday") && !["sat", "sun"].includes(wd)) return true;
  if (d.includes("weekend") && ["sat", "sun"].includes(wd)) return true;
  const named = d.match(/\b(mon|tue|wed|thu|fri|sat|sun)/g);
  if (named) return named.includes(wd);
  return !d.includes("weekday") && !d.includes("weekend");
}

/* ---------- analog clock with time in words ---------- */
(function buildFace() {
  const ticks = $("ticks"), nums = $("numerals"), ns = "http://www.w3.org/2000/svg";
  for (let i = 0; i < 60; i++) {
    const big = i % 5 === 0, a = (i * 6 * Math.PI) / 180, r1 = big ? 80 : 86, r2 = 92;
    const l = document.createElementNS(ns, "line");
    l.setAttribute("x1", 100 + r1 * Math.sin(a)); l.setAttribute("y1", 100 - r1 * Math.cos(a));
    l.setAttribute("x2", 100 + r2 * Math.sin(a)); l.setAttribute("y2", 100 - r2 * Math.cos(a));
    l.setAttribute("class", big ? "tick big" : "tick");
    ticks.appendChild(l);
  }
  for (let n = 1; n <= 12; n++) {
    const a = (n * 30 * Math.PI) / 180, t = document.createElementNS(ns, "text");
    t.setAttribute("x", 100 + 66 * Math.sin(a)); t.setAttribute("y", 100 - 66 * Math.cos(a));
    t.textContent = n;
    nums.appendChild(t);
  }
})();

function timeWords(h24, m) {
  const h = h24 % 12 || 12, next = (h24 + 1) % 12 || 12;
  if (m === 0) return `${h} o'clock`;
  if (m === 15) return `quarter past ${h}`;
  if (m === 30) return `half past ${h}`;
  if (m === 45) return `quarter to ${next}`;
  if (m < 30) return `${m} past ${h}`;
  return `${60 - m} to ${next}`;
}

function drawAnalog(now) {
  const h = now.getHours() % 12, m = now.getMinutes(), s = now.getSeconds();
  $("h-hand").setAttribute("transform", `rotate(${h * 30 + m * 0.5} 100 100)`);
  $("m-hand").setAttribute("transform", `rotate(${m * 6 + s * 0.1} 100 100)`);
  $("s-hand").setAttribute("transform", `rotate(${s * 6} 100 100)`);
  $("time-words").textContent = timeWords(now.getHours(), m);
}

/* ---------- leave-for-school countdown + sunrise glow ---------- */
function renderLeave(now) {
  const sc = cfg.kid.school || {}, pill = $("leave");
  if (!sc.leave || !dueOn(sc.days, now)) return (pill.hidden = true);
  const left = mins(sc.leave) - (now.getHours() * 60 + now.getMinutes());
  if (left > 90 || left < -2) return (pill.hidden = true);
  pill.hidden = false;
  pill.textContent = left > 0 ? `🚌 Leave in ${left} min` : "🚌 Time to go!";
  pill.className = "pill leave" + (left <= 2 ? " now" : left <= 10 ? " soon" : "");
}

function renderSunrise(info) {
  // the night screen warms up over the last 30 minutes before wake time
  const toWake = Math.min((info.wake - info.t + 1440) % 1440, window.alarmIn?.() ?? 1440);
  $("sunrise").style.opacity = info.night && toWake <= 30 ? String(1 - toWake / 30) : "0";
}

/* ---------- sky background follows the time of day and the weather ---------- */
const SKY = {
  night: ["#0b1030", "#1d1b4b"],
  dawn: ["#2b2d6e", "#c86a8a", "#f6b26b"],
  day: ["#2f7fd1", "#7fc0ef"],
  cloudy: ["#465873", "#8796ae"],
  rain: ["#2f3a50", "#5d6b82"],
  dusk: ["#2a2560", "#c8588a", "#f3a35c"],
};
function skyFor(now) {
  const t = now.getHours() * 60 + now.getMinutes();
  const at = (iso, def) => (iso ? mins(iso.slice(11, 16)) : def);
  const rise = at(weather?.daily?.sunrise?.[0], 420), set = at(weather?.daily?.sunset?.[0], 1110);
  const code = weather?.current?.weather_code ?? 0;
  if (Math.abs(t - rise) <= 45) return SKY.dawn;
  if (Math.abs(t - set) <= 45) return SKY.dusk;
  if (t < rise || t > set) return SKY.night;
  if (isRain(code) || isSnow(code)) return SKY.rain;
  return code >= 3 ? SKY.cloudy : SKY.day;
}
let lastSky = "";
function renderSky(now) {
  const g = `linear-gradient(180deg, ${skyFor(now).join(", ")})`;
  if (g !== lastSky) { $("sky").style.background = g; lastSky = g; }
}

let bgPhotoAt = 0;
function renderBackground() {
  const usePhoto = cfg.kid.background === "photo" && photos.length;
  $("bg-photo").hidden = !usePhoto;
  if (usePhoto && Date.now() - bgPhotoAt > 60 * 60 * 1000) {
    const src = photos[Math.floor(Math.random() * photos.length)];
    $("bg-photo").src = src.startsWith("/") ? src : `${src}=w1280-h720`;
    bgPhotoAt = Date.now();
  }
}

/* rain and snow drifting behind the glass */
const fx = $("fx"), ctx2 = fx.getContext("2d");
let drops = [], fxMode = "none", fxLast = 0;
function setFx(mode) {
  if (mode === fxMode) return;
  fxMode = mode;
  fx.width = innerWidth; fx.height = innerHeight;
  const n = mode === "rain" ? 70 : mode === "snow" ? 55 : 0;
  drops = Array.from({ length: n }, () => ({ x: Math.random() * fx.width, y: Math.random() * fx.height, s: 0.5 + Math.random() }));
}
function fxFrame(ts) {
  requestAnimationFrame(fxFrame);
  if (fxMode === "none") return;
  if (ts - fxLast < 33) return;  // ~30 fps is plenty
  if (!$("night").hidden || !$("photos").hidden) return;
  fxLast = ts;
  ctx2.clearRect(0, 0, fx.width, fx.height);
  ctx2.strokeStyle = "rgba(200,220,255,.35)"; ctx2.fillStyle = "rgba(255,255,255,.8)"; ctx2.lineWidth = 2;
  for (const d of drops) {
    if (fxMode === "rain") {
      d.y += 14 * d.s; d.x -= 2;
      ctx2.beginPath(); ctx2.moveTo(d.x, d.y); ctx2.lineTo(d.x + 3, d.y - 14 * d.s); ctx2.stroke();
    } else {
      d.y += 1.4 * d.s; d.x += Math.sin((ts / 900) + d.s * 6) * 0.7;
      ctx2.beginPath(); ctx2.arc(d.x, d.y, 2.5 * d.s, 0, 7); ctx2.fill();
    }
    if (d.y > fx.height + 20) { d.y = -20; d.x = Math.random() * fx.width; }
    if (d.x < -20) d.x = fx.width + 10;
  }
}
requestAnimationFrame(fxFrame);

window.onWeather = (w) => {
  weather = w;
  const c = w.current.weather_code;
  // rain/snow animation is opt-in with the blur effects, until it's proven on the Pis
  setFx(cfg.kid.effects !== true ? "none" : isSnow(c) ? "snow" : isRain(c) ? "rain" : "none");
  renderSky(new Date());
};

/* ---------- rewards in the chores header ---------- */
// the sticker chart and pet stay saved, but teens and grown-ups see streaks instead
const stickers = () => (cfg.kid.rewards || "stickers") === "stickers" && !grown();
function renderReward(choresDone) {
  const st = extras.stats, box = $("reward");
  if (!st) return;
  if (stickers()) {
    const week = st.week.map((d) => `<i class="${d.done ? "done" : ""}${d.today ? " today" : ""}">${d.done ? "⭐" : d.day}</i>`).join("");
    box.innerHTML = `<div class="stickers">${week}</div><span class="pet ${choresDone ? "happy" : ""}"></span>`;
    box.querySelector(".pet").textContent = st.pet;
  } else {
    box.innerHTML = `<span class="badge fire">🔥 ${st.streak}</span><span class="badge">Lv ${st.level}</span>`
      + (st.has_values ? `<span class="badge money">$${st.allowance.toFixed(2)}</span>` : "");
  }
}
let allDone = false;
window.onChores = (list) => {
  allDone = list.length > 0 && list.every((c) => c.done);
  loadExtras();  // stickers, streaks and allowance change as chores get ticked
};

/* ---------- rotating info panel ---------- */
let slideIdx = 0;
function slides() {
  const out = [], st = extras.stats, now = new Date();
  for (const n of extras.notes.filter((n) => !n.unread || dismissed.has(n.id))) {
    out.push(`<div class="kicker">Note from ${esc(n.from || "home")}</div><div class="big">${esc(n.emoji)} ${esc(n.text)}</div>`);
  }
  for (const c of extras.countdowns.slice(0, 2)) {
    const when = c.sleeps === 0 ? "Today!" : `${c.sleeps} ${grown() ? "day" : "sleep"}${c.sleeps === 1 ? "" : "s"}`;
    out.push(`<div class="kicker">Countdown</div><div class="row"><span class="e">${esc(c.emoji)}</span><span>${esc(c.label)}</span></div><div class="sleeps">${when}</div>`);
  }
  const cal = extras.calendar.slice(0, 4);
  if (cal.length) {
    out.push(`<div class="kicker">Coming up</div>` + cal.map((e) =>
      `<div class="row"><span class="e">${e.day === "today" ? "📅" : "🗓️"}</span><span>${e.day === "today" ? "" : "Tomorrow "}${esc(e.time || "All day")} · ${esc(e.title)}</span></div>`).join(""));
  }
  const sc = cfg.kid.school || {};
  const packDay = now.getHours() >= 15 ? new Date(now.getTime() + 864e5) : now;
  const pack = sc.pack?.[DAYS[packDay.getDay()]];
  if (pack && dueOn(sc.days, packDay)) {
    out.push(`<div class="kicker">Pack for ${packDay === now ? "today" : "tomorrow"}</div><div class="row"><span class="e">🎒</span><span>${esc(pack)}</span></div>`);
  }
  if (st && stickers()) {
    const name = esc(cfg.kid.pet_name || "Your pet");
    const msg = ["Finish your chores to hatch the egg!", `${name} hatched!`, `${name} is growing!`, `${name} can fly!`, `${name} is magnificent!`][st.pet_stage];
    out.push(`<div class="kicker">${name}</div><div class="row"><span class="e" style="font-size:64px">${st.pet}</span><span class="big">${msg}</span></div>`);
  }
  if (st && !stickers()) {
    out.push(`<div class="kicker">Streak</div><div class="big">🔥 ${st.streak} day${st.streak === 1 ? "" : "s"} in a row</div><div class="row">Level ${st.level} · ${st.to_next} more to level ${st.level + 1}</div>`);
    if (st.has_values) out.push(`<div class="kicker">This week</div><div class="big">💰 $${st.allowance.toFixed(2)} earned</div>`);
  }
  if (extras.nasa?.url) {
    out.push({ cls: "nasa", html: `<img src="${esc(extras.nasa.url)}" alt=""><div><div class="kicker">Space picture of the day</div><div class="big">${esc(extras.nasa.title)}</div></div>` });
  }
  if (extras.quote) {
    out.push(`<div class="kicker">Today's quote</div><div class="big">“${esc(extras.quote.text)}”</div><div class="row" style="color:var(--muted)">— ${esc(extras.quote.who)}</div>`);
  }
  return out;
}
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function showSlide(step = 1) {
  const list = slides();
  if (!list.length) return;
  slideIdx = (slideIdx + step + list.length) % list.length;
  const s = list[slideIdx], el = $("slide");
  const fresh = el.cloneNode(false);  // restart the slide-in animation
  fresh.className = "slide" + (s.cls ? ` ${s.cls}` : "");
  fresh.innerHTML = s.html || s;
  el.replaceWith(fresh);
  $("dots").innerHTML = list.map((_, i) => `<i class="${i === slideIdx ? "on" : ""}"></i>`).join("");
}
document.querySelector(".rotator").addEventListener("click", () => showSlide(1));

/* ---------- notes from Mom and Dad pop up until tapped ---------- */
let noteShowing = null;
const dismissed = new Set(store.get("dismissedNotes") || []);  // a refresh already in flight can't bring a note back
function maybeShowNote() {
  if (noteShowing || !$("night").hidden) return;
  const n = extras.notes.find((x) => x.unread && !dismissed.has(x.id));
  if (!n) return;
  noteShowing = n;
  $("note-emoji").textContent = n.emoji || "💌";
  $("note-text").textContent = n.text;
  $("note-from").textContent = n.from ? `— ${n.from}` : "";
  $("note").hidden = false;
}
$("note-ok").addEventListener("click", async () => {
  const n = noteShowing;
  $("note").hidden = true;
  noteShowing = null;
  if (n) {
    n.unread = false;
    dismissed.add(n.id);
    store.set("dismissedNotes", [...dismissed].slice(-50));
    await postJSON("/api/notes/read", { kid: KID, id: n.id }).catch(() => {});
  }
  setTimeout(maybeShowNote, 800);
});

/* ---------- quote of the day floats in now and then ---------- */
let quoteTimer = null;
function popQuote() {
  const q = extras.quote, busy = [...document.querySelectorAll(".overlay")].some((o) => !o.hidden);
  if (!q || busy || stage() === "little") return;
  $("quote-text").textContent = q.text;
  $("quote-who").textContent = q.who;
  $("quote").hidden = false;
  requestAnimationFrame(() => requestAnimationFrame(() => $("quote").classList.add("in")));
  clearTimeout(quoteTimer);
  quoteTimer = setTimeout(hideQuote, 15000);
}
function hideQuote() {
  $("quote").classList.remove("in");
  setTimeout(() => ($("quote").hidden = true), 900);
}
$("quote").addEventListener("click", hideQuote);
setTimeout(popQuote, 20000);
setInterval(popQuote, 25 * 60 * 1000);

/* ---------- messages to Mom & Dad ---------- */
$("talk").addEventListener("click", () => { $("talk-msg").textContent = ""; $("talk-sheet").hidden = false; });
$("talk-close").addEventListener("click", () => ($("talk-sheet").hidden = true));
document.querySelectorAll("[data-msg]").forEach((b) => b.addEventListener("click", async () => {
  const r = await postJSON("/api/kid-message", { kid: KID, msg: b.dataset.msg }).catch(() => ({}));
  $("talk-msg").textContent = r.ok && cfg.can_push === false ? "It's in Mom & Dad's app ✓ Need them now? Go find them." : r.ok ? "Sent to Mom & Dad ✓" : r.wait ? "Sent already, give them a moment 💛" : "Couldn't send. Try again.";
  if (r.ok) setTimeout(() => ($("talk-sheet").hidden = true), cfg.can_push === false ? 5000 : 2500);
}));

/* ---------- look settings on the touchscreen ---------- */
const COLORS = ["#b07cff", "#ff6fae", "#ff8a5c", "#ffd166", "#2ec4b6", "#4cc9f0", "#5b8cff", "#7bd389"];
function applyLook() {
  $("talk").hidden = cfg.can_message === false || stage() === "adult";  // never say "Sent" when nobody would get it
  $("open-tv").hidden = cfg.kid.cartoons?.enabled === false;
  document.documentElement.classList.toggle("fx", cfg.kid.effects === true);
  if (cfg.kid.color) document.documentElement.style.setProperty("--kid", cfg.kid.color);
  const analog = cfg.kid.clock === "analog";
  $("analog").toggleAttribute("hidden", !analog);  // an <svg> has no .hidden property
  $("digital").hidden = analog; $("time-words").hidden = !analog;
  if (analog) drawAnalog(new Date());
  $("party-emoji").textContent = stickers() && extras.stats ? extras.stats.pet : "🎉";
  renderBackground();
}
window.onSettingsOpen = () => {
  $("swatches").innerHTML = COLORS.map((c) => `<button data-color="${c}" class="${c === cfg.kid.color ? "on" : ""}" style="background:${c}"></button>`).join("");
  $("swatches").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => setLook("color", b.dataset.color)));
  document.querySelectorAll(".seg").forEach((seg) => seg.querySelectorAll("button").forEach((b) => {
    const cur = cfg.kid[seg.dataset.key] || (seg.dataset.key === "clock" ? "digital" : "sky");
    b.classList.toggle("on", b.dataset.val === cur);
    b.onclick = () => setLook(seg.dataset.key, b.dataset.val);
  }));
};
async function setLook(key, val) {
  cfg.kid[key] = val;
  if (key === "background") bgPhotoAt = 0;
  applyLook();
  window.onSettingsOpen();
  await postJSON("/api/admin/settings", { kid: KID, [key]: val }).catch(() => {});
}

/* ---------- wiring ---------- */
async function loadExtras() {
  try { extras = await getJSON(`/api/extras?kid=${KID}`); store.set("extras", extras); }
  catch { extras = store.get("extras") || extras; }
  renderReward(allDone);
  applyLook();
  maybeShowNote();
  if (!$("slide").innerHTML) showSlide(0);
}

window.onConfig = applyLook;
window.onTick = (now, info) => {
  if (cfg.kid.clock === "analog") drawAnalog(now);
  renderLeave(now);
  renderSunrise(info);
  if (now.getSeconds() === 0) { renderSky(now); renderBackground(); maybeShowNote(); }
};

renderSky(new Date());
loadExtras();
setInterval(loadExtras, 60 * 1000);
setInterval(() => showSlide(1), 12 * 1000);

/* ---------- where music plays: Bluetooth speakers and headphones ---------- */
let bt = { devices: [] }, btSetup = false, btPoll = null;
const btIcon = (d) => (d.kind === "headphones" ? "🎧" : "🔊");

async function loadBt() {
  try { bt = await getJSON(`/api/bt/${KID}/status`); } catch { bt = { devices: [], offline: true }; }
  const on = bt.devices.find((d) => d.connected);
  $("output").textContent = on ? `${btIcon(on)} ${on.name}` : "📻 Clock";
  if (!$("audio").hidden) renderAudio();
}

function renderAudio() {
  const list = $("audio-list");
  const anyOn = bt.devices.some((d) => d.connected);
  list.innerHTML = "";
  const add = (el, html, onClick) => { const b = document.createElement("button"); b.className = el; b.innerHTML = html; b.onclick = onClick; list.appendChild(b); return b; };
  for (const d of bt.devices) {
    const b = add(`dev${d.connected ? " on" : ""}`, `<span class="e">${btIcon(d)}</span><span><span class="n"></span><span class="sub">${d.connected ? "Playing here" : "Tap to switch"}</span></span>`,
      () => btDo("connect", d, `Connecting to ${d.name}…`));
    b.querySelector(".n").textContent = d.name;
    if (btSetup) {
      const x = document.createElement("span"); x.className = "forget"; x.textContent = "✕";
      x.onclick = (e) => { e.stopPropagation(); if (confirm(`Forget ${d.name}?`)) btDo("forget", d, "Forgetting…"); };
      b.appendChild(x);
    }
  }
  add(`dev${anyOn ? "" : " on"}`, `<span class="e">📻</span><span>The clock<span class="sub">${anyOn ? "Tap to play on the clock" : "Playing here"}</span></span>`,
    () => { const on = bt.devices.find((d) => d.connected); if (on) btDo("disconnect", on, "Switching to the clock…"); });
  const found = $("bt-found");
  found.innerHTML = bt.scanning ? `<div class="gu-label">Looking for devices…</div>` : "";
  for (const d of bt.found || []) {
    const b = document.createElement("button");
    b.className = "dev";
    b.innerHTML = `<span class="e">${btIcon(d)}</span><span><span class="n"></span><span class="sub">Tap to pair</span></span>`;
    b.querySelector(".n").textContent = d.name;
    b.onclick = () => btDo("pair", d, `Pairing with ${d.name}… this can take 30 seconds`);
    found.appendChild(b);
  }
  if (bt.offline) $("audio-msg").textContent = "Can't reach the Bluetooth helper on this clock.";
}

async function btDo(action, d, msg) {
  $("audio-msg").textContent = msg;
  const r = await postJSON(`/api/bt/${KID}/${action}`, { mac: d.mac }).catch(() => ({}));
  $("audio-msg").textContent = r.ok ? "Done ✓"
    : action === "connect" ? `Couldn't reach ${d.name}. Is it switched on, and not playing for someone else's phone?`
    : action === "pair" ? "Pairing didn't work. Check it's in pairing mode and try again." : "That didn't work.";
  await loadBt();
  setTimeout(pollMusic, 1500);
}

function openAudio(setup) {
  btSetup = setup;
  // anyone can switch or connect new headphones; forgetting a device needs the parent PIN (setup)
  $("audio-title").textContent = setup ? "🎧 Bluetooth setup" : "🎧 Speakers & headphones";
  $("audio-setup").hidden = false;
  $("bt-google-tip").hidden = !setup;
  $("audio-msg").textContent = "";
  $("grownups").hidden = true;
  $("audio").hidden = false;
  loadBt();
  clearInterval(btPoll);
  btPoll = setInterval(loadBt, 2500);
}
$("output").addEventListener("click", () => openAudio(false));
$("open-bt").addEventListener("click", () => openAudio(false));
$("audio-close").addEventListener("click", () => { $("audio").hidden = true; clearInterval(btPoll); });
$("bt-scan").addEventListener("click", async () => {
  await postJSON(`/api/bt/${KID}/scan`, {}).catch(() => {});
  $("audio-msg").textContent = "Looking for 15 seconds…";
  loadBt();
});
document.querySelector('[data-act="bluetooth"]').addEventListener("click", () => openAudio(true));
loadBt();
setInterval(loadBt, 30 * 1000);
