// Cartoon mode: a library of posters from the kid's own Plex profile, then the cartoon full screen.
// They pick a show or an episode, and the show carries on from there; "Surprise me" leaves the
// picking to the server (app/library.py), which also keeps what a parent hid off the shelf.
// Watched time counts against the daily limit. "Not for me" puts a show away; they can undo it.
// Uses app.js globals ($, KID, getJSON, postJSON, plexamp, music, lastTouch).

// how: what Next and the end of an episode do: "surprise", "show" (its next episode) or "one" (back to the shelf)
const tv = { hls: null, cur: null, uiTimer: null, beat: null, lastBeat: 0, errors: 0,
  how: "surprise", ask: "", run: 0, lib: null, tab: "shows", show: null, scroll: 0 };
const video = $("tv-video");

const REASONS = {
  off: ["📺", "Cartoons are switched off right now"],
  hours: null,  // filled in with the allowed times
  limit: ["🌙", "That's all the cartoons for today!"],
  empty: ["🍿", "Nothing left to watch. Ask a grown-up for more!"],
  error: ["😕", "The cartoons aren't working right now"],
  gone: ["🙈", "That one isn't on the shelf anymore"],
};

function tvMessage(emoji, text) {
  $("tv-ui").hidden = true;
  $("tv-lib").hidden = true;
  $("tv-msg-e").textContent = emoji;
  $("tv-msg-t").textContent = text;
  $("tv-msg").hidden = false;
}

function reasonMessage(st) {
  const fmt = (hhmm) => { const [h, m] = hhmm.split(":").map(Number); return `${h % 12 || 12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`; };
  if (st.reason === "hours") return ["⏰", `Cartoon time is ${fmt(st.from)} to ${fmt(st.until)}`];
  return REASONS[st.reason] || REASONS.error;
}

function showUi() {
  if (!$("tv-msg").hidden) return;
  $("tv-ui").hidden = false;
  clearTimeout(tv.uiTimer);
  tv.uiTimer = setTimeout(() => ($("tv-ui").hidden = true), 5000);
}

function renderLeft(seconds) {
  const m = Math.ceil(seconds / 60);
  $("tv-left").textContent = `${m} min left`;
}

function stopStream() {
  if (tv.hls) { tv.hls.destroy(); tv.hls = null; }
  video.pause();
  video.removeAttribute("src");
  video.load();
  if (tv.cur) postJSON("/api/cartoons/stop", { kid: KID, session: tv.cur.session }).catch(() => {});
}

async function beat(state = "playing") {
  if (!tv.cur) {  // the library was left open: back to the clock
    if (!$("tv-lib").hidden && Date.now() - lastTouch > IDLE_MS) closeTv();
    return;
  }
  const now = Date.now();
  const played = state === "playing" && !video.paused ? (now - tv.lastBeat) / 1000 : 0;
  tv.lastBeat = now;
  lastTouch = now;  // keep the photo frame away while a cartoon is on
  const st = await postJSON("/api/cartoons/progress", {
    kid: KID, rk: tv.cur.rk, time: Math.round(video.currentTime * 1000),
    duration: tv.cur.duration, state, played: Math.round(played),
  }).catch(() => null);
  if (!st) return;
  renderLeft(st.seconds_left);
  if (!st.ok && state === "playing") {
    stopStream();
    tv.cur = null;
    tvMessage(...reasonMessage(st));
    setTimeout(closeTv, 15000);
  }
}

// ask: "" for a surprise, "&rk=…" for what they tapped, "&after=…" for the next episode of this show
async function play(ask = "") {
  stopStream();
  tv.cur = null;
  tv.ask = ask;
  const run = ++tv.run;  // a second tap while this one loads wins
  tvMessage("🍿", ask ? "Here it comes…" : "Finding a cartoon…");
  let next;
  try { next = await getJSON(`/api/cartoons/next?kid=${KID}${ask}`); } catch { next = { ok: false, reason: "error" }; }
  if (run !== tv.run || $("tv").hidden) return;
  if (!next.ok) {
    if (next.reason === "end") return openLibrary(true);  // that was the last episode
    tvMessage(...reasonMessage(next));
    if (next.reason === "gone") { tv.show = null; setTimeout(() => { if (run === tv.run && !$("tv").hidden) openLibrary(); }, 3000); }
    else setTimeout(() => { if (run === tv.run) closeTv(); }, 15000);
    return;
  }
  tv.cur = next;
  $("tv-show").textContent = next.show;
  $("tv-ep").textContent = next.season == null ? next.title  // a film has no season
    : `${next.fallback ? "⭐ " : ""}S${next.season} E${next.episode} · ${next.title}`;
  $("tv-fav").classList.toggle("on", next.fav);
  $("tv-fav").querySelector("b").textContent = next.fav ? "★" : "☆";
  renderLeft(next.seconds_left);

  if (window.Hls && Hls.isSupported()) {
    tv.hls = new Hls({ maxBufferLength: 30 });
    tv.hls.loadSource(next.url);
    tv.hls.attachMedia(video);
    tv.hls.on(Hls.Events.ERROR, (_, d) => { if (d.fatal) onError(); });
  } else {
    video.src = next.url;
  }
  try { await video.play(); } catch { /* starts on the manifest event */ }
  tv.hls?.on(Hls.Events.MANIFEST_PARSED, () => video.play().catch(() => {}));
}

function playNext() {
  if (tv.how === "surprise") return play();
  return tv.how === "show" && tv.cur ? play(`&after=${tv.cur.rk}`) : openLibrary(true);
}

function onError() {
  if ($("tv").hidden || !$("tv-lib").hidden) return;  // they left already
  if (++tv.errors > 3) { stopStream(); tv.cur = null; tvMessage(...REASONS.error); return; }
  const run = tv.run;
  setTimeout(() => { if (run === tv.run && !$("tv").hidden && $("tv-lib").hidden) play(tv.ask); }, 2000);  // the same one again
}

/* ---------- the library ---------- */
function poster(x, { cls = "", icon = "📺", sub = "", tap }) {
  const t = document.createElement("button");
  t.className = `tile ${cls}`;
  const pic = document.createElement(x.art ? "img" : "div");
  const blank = (el) => { el.className = "noart"; el.textContent = icon; return el; };
  if (x.art) { pic.loading = "lazy"; pic.alt = ""; pic.src = x.art; pic.onerror = () => pic.replaceWith(blank(document.createElement("div"))); } else blank(pic);
  const name = document.createElement("div"), count = document.createElement("div");
  name.className = "name"; name.textContent = x.title;
  count.className = "count"; count.textContent = sub;
  t.append(pic, name, count);
  if (x.at && !x.seen) { const bar = document.createElement("div"); bar.className = "st-prog"; bar.innerHTML = `<i style="width:${Number(x.at)}%"></i>`; t.append(bar); }
  if (x.seen) { const k = document.createElement("div"); k.className = "tick"; k.textContent = "✓"; t.append(k); }
  t.addEventListener("click", tap);
  return t;
}

const heading = (text) => Object.assign(document.createElement("h3"), { textContent: text });
const nothing = (text) => Object.assign(document.createElement("div"), { className: "empty", textContent: text });
function tab(text, on, tap, cls = "") {
  const b = document.createElement("button");
  b.className = `chip ${on ? "on" : ""} ${cls}`;
  b.textContent = text;
  b.addEventListener("click", tap);
  return b;
}

function libHead(title, back) {
  $("tv-ui").hidden = true;
  $("tv-msg").hidden = true;
  $("tv-lib").hidden = false;
  $("tl-title").textContent = title;
  $("tl-back").hidden = $("tl-no").hidden = !back;
}

// The shelf, or with keep the show they were in. Always asked fresh, so what a parent just hid is gone.
async function openLibrary(keep = false) {
  stopStream();
  tv.cur = null;
  const run = ++tv.run;
  if (!keep) tv.show = null;
  if (!tv.lib) tvMessage("🍿", "Getting your cartoons…");
  let lib;
  try { lib = await getJSON(`/api/cartoons/library?kid=${KID}`); } catch { lib = { ok: false, reason: "error" }; }
  if (run !== tv.run || $("tv").hidden) return;
  if (!lib.ok) {
    tvMessage(...reasonMessage(lib));
    setTimeout(() => { if (run === tv.run) closeTv(); }, 15000);
    return;
  }
  tv.lib = lib;
  $("tl-left").textContent = `${Math.ceil(lib.seconds_left / 60)} min left`;
  if (tv.show) openShow(tv.show); else drawShelf();
}

function drawShelf() {
  const { shows, films } = tv.lib, grid = $("tl-grid"), put = [...shows, ...films].filter((x) => x.nope);
  if (tv.tab === "nope" && !put.length || tv.tab === "films" && !films.length) tv.tab = "shows";
  libHead("What do you want to watch?", false);
  const go = (name) => () => { tv.tab = name; tv.scroll = 0; drawShelf(); };
  $("tl-tabs").replaceChildren(tab("📺 Shows", tv.tab === "shows", go("shows")),
    ...(films.length ? [tab("🎬 Movies", tv.tab === "films", go("films"))] : []),
    tab("⭐ Favorites", tv.tab === "favs", go("favs")),
    ...(put.length ? [tab("👎 Not for me", tv.tab === "nope", go("nope"), "no")] : []));
  grid.className = "tiles tl-grid";
  const showTile = (x) => poster(x, { sub: `${x.n} episode${x.n === 1 ? "" : "s"}`, tap: () => { tv.scroll = grid.scrollTop; openShow(x.rk); } });
  if (tv.tab === "shows") {
    const ok = shows.filter((x) => !x.nope), mine = ok.filter((x) => x.mine).sort((a, b) => b.mine - a.mine).slice(0, 8);
    const surprise = poster({ title: "Surprise me!" }, { cls: "surprise", icon: "🎲", sub: "Any show", tap: () => { tv.how = "surprise"; tv.show = null; play(); } });
    grid.replaceChildren(...(mine.length ? [heading("Your shows")] : []), surprise, ...mine.map(showTile),
      ...(mine.length ? [heading("All the shows")] : []), ...ok.filter((x) => !mine.includes(x)).map(showTile));
  } else if (tv.tab === "films") {
    grid.replaceChildren(...films.filter((x) => !x.nope).map((x) => poster(x, { icon: "🎬", sub: `${x.minutes} min`,
      tap: () => { tv.how = "one"; tv.scroll = grid.scrollTop; play(`&rk=${x.rk}`); } })));
  } else if (tv.tab === "nope") {
    grid.replaceChildren(heading("Tap one to put it back on the shelf"), ...put.map((x) => poster(x, { cls: "undo", sub: "↩ Put it back", tap: () => notForMe(x, false) })));
  } else drawFavorites(grid);
  grid.scrollTop = tv.scroll;
}

async function drawFavorites(grid) {
  grid.className = "tiles tl-grid eps";
  grid.replaceChildren(nothing("Looking…"));
  const r = await getJSON(`/api/cartoons/favorites?kid=${KID}`).catch(() => ({ episodes: null }));
  if (tv.tab !== "favs" || tv.show || $("tv-lib").hidden) return;
  if (!r.episodes) return grid.replaceChildren(nothing("Your favorites aren't answering right now."));
  grid.replaceChildren(...(r.episodes.length ? r.episodes.map((x) => poster(x, { cls: "ep", sub: x.show || `${x.minutes} min`,
    tap: () => { tv.how = "one"; play(`&rk=${x.rk}`); } })) : [nothing("Tap ☆ while you watch something and it lands here.")]));
}

async function openShow(rk, season = "") {
  const x = tv.lib.shows.find((s) => s.rk === rk);
  if (!x) { tv.show = null; return drawShelf(); }
  tv.show = rk;
  libHead(x.title, true);
  const grid = $("tl-grid");
  if (!season) { $("tl-tabs").replaceChildren(); grid.replaceChildren(nothing("Looking…")); }
  grid.className = "tiles tl-grid eps";
  const r = await getJSON(`/api/cartoons/show?kid=${KID}&rk=${rk}&season=${season}`).catch(() => ({ ok: false, reason: "error" }));
  if (tv.show !== rk || $("tv-lib").hidden) return;  // they went back, or something is playing
  if (!r.ok) return grid.replaceChildren(nothing(r.reason === "gone" ? REASONS.gone[1] : "That show isn't answering right now."));
  const watch = (id) => () => { tv.how = "show"; play(`&rk=${id}`); };
  $("tl-tabs").replaceChildren(tab("▶ Play", false, watch(rk), "play"),
    ...(r.seasons.length > 1 ? r.seasons.map((s) => tab(s.label === "⭐" ? "Specials" : `Season ${s.label}`, s.rk === r.season, () => openShow(rk, s.rk))) : []));
  grid.replaceChildren(...r.episodes.map((e) => poster(e, { cls: "ep", sub: `${e.n == null ? "" : `${e.n} · `}${e.minutes} min`, tap: watch(e.rk) })));
  grid.scrollTop = 0;
  $("tl-tabs").querySelector(".on")?.scrollIntoView({ inline: "center", block: "nearest" });
  const at = r.episodes.findIndex((e) => !e.seen);  // start at the one they're up to
  if (at > 0) grid.children[at].scrollIntoView({ block: "center" });
}

async function notForMe(x, on) {
  const r = await postJSON("/api/cartoons/nope", { kid: KID, rk: x.rk, on }).catch(() => ({}));
  if (!r.ok) return;
  x.nope = on;
  tv.show = null;
  drawShelf();
}


video.addEventListener("playing", () => { if (!tv.cur) return; $("tv-msg").hidden = true; tv.errors = 0; tv.lastBeat = Date.now(); showUi(); });
video.addEventListener("ended", async () => { await beat("stopped"); if (!await restartCheck(true)) playNext(); });
video.addEventListener("error", onError);

async function openTv() {
  // music off while cartoons are on
  if (typeof music !== "undefined" && music.state === "playing") plexamp("/player/playback/pause").catch(() => {});
  $("tv").hidden = false;
  tv.errors = 0;
  tv.tab = "shows";
  tv.scroll = 0;
  clearInterval(tv.beat);
  tv.beat = setInterval(() => beat(video.paused ? "paused" : "playing"), 20000);
  openLibrary();
}

async function closeTv() {
  clearInterval(tv.beat);
  if (tv.cur) await beat("stopped");
  stopStream();
  tv.cur = null;
  $("tv").hidden = true;
  $("tv-msg").hidden = true;
  $("tv-ui").hidden = true;
  $("tv-lib").hidden = true;
  tv.show = null;
  tv.run++;
}

$("open-tv").addEventListener("click", openTv);
$("tv").addEventListener("click", (e) => { if (e.target === video || e.target.id === "tv-ui") showUi(); });
$("tv-msg").addEventListener("click", () => { if (!tv.cur) closeTv(); });
$("tv-done").addEventListener("click", (e) => { e.stopPropagation(); closeTv(); });
$("tv-bt").addEventListener("click", (e) => { e.stopPropagation(); openAudio(false); });
$("tv-pick").addEventListener("click", async (e) => { e.stopPropagation(); await beat("stopped"); openLibrary(true); });
$("tl-back").addEventListener("click", () => { tv.show = null; drawShelf(); });
$("tl-close").addEventListener("click", closeTv);
$("tl-no").addEventListener("click", () => { const x = tv.lib.shows.find((s) => s.rk === tv.show); if (x) notForMe(x, true); });
$("tv-skip").addEventListener("click", async (e) => { e.stopPropagation(); await beat("stopped"); playNext(); });
$("tv-fav").addEventListener("click", async (e) => {
  e.stopPropagation();
  showUi();
  if (!tv.cur) return;
  const r = await postJSON("/api/cartoons/favorite", { kid: KID, rk: tv.cur.rk }).catch(() => ({}));
  if (r.ok) {
    tv.cur.fav = r.fav;
    $("tv-fav").classList.toggle("on", r.fav);
    $("tv-fav").querySelector("b").textContent = r.fav ? "★" : "☆";
  }
});
