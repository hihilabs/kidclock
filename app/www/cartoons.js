// Cartoon mode: full-screen cartoons from the kid's own Plex profile, with Skip, Favorite, Done.
// The server picks the next unwatched episode (shows take turns), counts watched time against
// the daily limit, and falls back to the kid's Favorites playlist when everything is watched.
// Uses app.js globals ($, KID, getJSON, postJSON, plexamp, music, lastTouch).

const tv = { hls: null, cur: null, uiTimer: null, beat: null, lastBeat: 0, errors: 0 };
const video = $("tv-video");

const REASONS = {
  off: ["📺", "Cartoons are switched off right now"],
  hours: null,  // filled in with the allowed times
  limit: ["🌙", "That's all the cartoons for today!"],
  empty: ["🍿", "Nothing left to watch. Ask a grown-up for more!"],
  error: ["😕", "The cartoons aren't working right now"],
};

function tvMessage(emoji, text) {
  $("tv-ui").hidden = true;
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
  if (!tv.cur) return;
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

async function playNext() {
  stopStream();
  tv.cur = null;
  tvMessage("🍿", "Finding a cartoon…");
  let next;
  try { next = await getJSON(`/api/cartoons/next?kid=${KID}`); } catch { next = { ok: false, reason: "error" }; }
  if (!next.ok) {
    tvMessage(...reasonMessage(next));
    setTimeout(closeTv, 15000);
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

function onError() {
  if (++tv.errors > 3) { stopStream(); tvMessage(...REASONS.error); return; }
  setTimeout(playNext, 2000);
}

video.addEventListener("playing", () => { $("tv-msg").hidden = true; tv.errors = 0; tv.lastBeat = Date.now(); showUi(); });
video.addEventListener("ended", async () => { await beat("stopped"); playNext(); });
video.addEventListener("error", onError);

async function openTv() {
  // music off while cartoons are on
  if (typeof music !== "undefined" && music.state === "playing") plexamp("/player/playback/pause").catch(() => {});
  $("tv").hidden = false;
  tv.errors = 0;
  clearInterval(tv.beat);
  tv.beat = setInterval(() => beat(video.paused ? "paused" : "playing"), 20000);
  playNext();
}

async function closeTv() {
  clearInterval(tv.beat);
  if (tv.cur) await beat("stopped");
  stopStream();
  tv.cur = null;
  $("tv").hidden = true;
  $("tv-msg").hidden = true;
  $("tv-ui").hidden = true;
}

$("open-tv").addEventListener("click", openTv);
$("tv").addEventListener("click", (e) => { if (e.target === video || e.target.id === "tv-ui") showUi(); });
$("tv-msg").addEventListener("click", () => { if (!tv.cur) closeTv(); });
$("tv-done").addEventListener("click", (e) => { e.stopPropagation(); closeTv(); });
$("tv-bt").addEventListener("click", (e) => { e.stopPropagation(); openAudio(false); });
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
