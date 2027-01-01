// 📚 Stories: audiobooks from Audiobookshelf (app/stories.py), played by the clock itself.
// Audiobookshelf keeps the place, so a book carries on in the Audiobookshelf app too.
// While a book is loaded, the music card shows it and its buttons work the book.
// After bedtime a book always stops by itself (the parent page says how long: 0 = no stories).
(() => {
  const au = new Audio();
  au.preload = "auto";
  let st = null;               // the loaded book: {session, id, title, author, time, duration, chapters, tracks, ti, began}
  let heard = 0;               // seconds listened since the last report to Audiobookshelf
  let sinceReport = 0;
  let sleep = { at: 0, chapter: null };  // stops at a time (ms), or at the end of the chapter that starts at .chapter
  let fading = null, pausedAt = 0, lastMusic = "", nightNow = false, resumed = false;
  const SKIP = 30, REPORT = 30, UNLOAD_AFTER = 20 * 60 * 1000;

  const limit = () => cfg.kid.stories?.sleep ?? 30;
  const tooLate = () => nightNow && limit() === 0;
  const vol = () => Math.max(0.05, Math.min(1, (cfg.kid.max_volume ?? 100) / 100));
  const pos = () => (st ? (st.tracks[st.ti]?.start || 0) + (au.currentTime || 0) : 0);
  const chapter = (t = pos()) => st?.chapters.find((c) => t >= c.start && t < c.end) || st?.chapters.at(-1) || null;
  const coverUrl = (id) => `/api/stories/cover?kid=${encodeURIComponent(KID)}&id=${encodeURIComponent(id)}`;
  const clock = (ms) => new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const left = (s) => { const m = Math.max(1, Math.round(s / 60)); return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`; };
  const say = (msg) => { $("st-msg").textContent = msg || ""; };

  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || "Stories aren't answering right now."); e.status = r.status; throw e; }
    return j;
  }

  /* ---------- playing ---------- */
  function seek(t) {
    t = Math.max(0, Math.min(t, (st.duration || 0) - 0.5));
    let i = st.tracks.findIndex((x) => t < x.start + x.duration);
    if (i < 0) i = st.tracks.length - 1;
    const off = t - st.tracks[i].start;
    if (i === st.ti) { au.currentTime = off; return Promise.resolve(); }
    st.ti = i;
    au.src = st.tracks[i].url;
    return new Promise((done) => {
      const go = () => { try { au.currentTime = off; } catch {} done(); };
      au.addEventListener("loadedmetadata", go, { once: true });
      au.addEventListener("error", () => done(), { once: true });
      setTimeout(done, 8000);
    });
  }

  async function start(id, at, quiet) {
    if (st && st.id === id) { if (!quiet) showPlayer(); return play(); }
    if (st) await unload();
    if (tooLate()) return say("Stories are done for tonight 🌙");
    say("Opening the book…");
    let s;
    try { s = await post("/api/stories/play", { kid: KID, id }); }
    catch (e) { return say(e.message); }
    if (music.state === "playing") plexamp("/player/playback/pause").catch(() => {});  // one sound at a time
    lastMusic = "paused";
    st = { ...s, ti: -1, began: Date.now() };
    await seek(at ?? s.time);
    say("");
    if (!quiet) showPlayer();
    play();
  }

  async function play() {
    if (!st) return;
    if (tooLate()) { say("Stories are done for tonight 🌙"); return render(); }
    clearInterval(fading); fading = null;
    au.volume = vol();
    if (nightNow && !sleep.at && sleep.chapter === null) setSleep(limit());
    if (st.ti < 0) await seek(st.time || 0);  // after a hiccup: load the file again, same place
    await au.play().catch(() => {});
    pausedAt = 0;
    remember();
    render();
  }

  function jump(t) {  // another place in the book; a new file stops the sound, so carry on if it was playing
    const was = !au.paused;
    return seek(t).then(() => { if (was && st) au.play().catch(() => {}); render(); renderMusic(); });
  }

  function pause(report = true) {
    if (!st) return;
    clearInterval(fading); fading = null;
    au.pause(); au.volume = vol();
    pausedAt = Date.now();
    remember();
    if (report) send();
    render();
  }

  async function send(close = false) {
    if (!st) return;
    const s = st, listened = heard;
    heard = 0; sinceReport = 0;
    const body = { kid: KID, session: s.session, time: close && s.done ? s.duration : pos(), listened, title: s.title, chapter: chapter()?.title || "" };
    try { await post(close ? "/api/stories/close" : "/api/stories/sync", body); }
    catch (e) {
      if (e.status === 409 && !close) {  // Audiobookshelf forgot the session (it restarted): a new one, same place
        try { s.session = (await post("/api/stories/play", { kid: KID, id: s.id })).session; heard += listened; } catch {}
      } else if (!close) heard += listened;  // try again next time
    }
  }

  async function unload() {  // put the book away (Audiobookshelf has the place) and give the card back to music
    if (!st) return;
    au.pause();
    await send(true);
    st = null; sleep = { at: 0, chapter: null };
    au.removeAttribute("src"); au.load();
    store.set("story", null);
    for (const [cmd, icon] of [["skipPrevious", "⏮"], ["skipNext", "⏭"]]) document.querySelector(`[data-cmd="${cmd}"]`).textContent = icon;
    $("open-stories").classList.remove("on");
    renderMusic();
    render();
  }

  au.addEventListener("ended", async () => {
    if (!st) return;
    if (st.ti < st.tracks.length - 1) {
      const atEnd = sleep.chapter !== null;  // "end of chapter": stop at the start of the next one
      await seek(st.tracks[st.ti + 1].start);
      if (atEnd) return sleepDone();
      return au.play().catch(() => {});
    }
    st.done = true;
    const title = st.title;
    await unload();
    showShelf(); say(`The end of ${title}! 🎉`);
    loadShelf();
  });
  au.addEventListener("error", () => {
    if (!st || !au.getAttribute("src")) return;
    say("The book stopped. Tap ▶ to try again.");
    pause(false); st.ti = -1;
  });

  /* ---------- the sleep timer ---------- */
  function setSleep(v) {
    if (!st) return;
    if (v === "chapter") sleep = { at: 0, chapter: chapter()?.start ?? 0 };
    else if (!v) sleep = nightNow ? sleep : { at: 0, chapter: null };  // no "off" after bedtime
    else sleep = { at: Date.now() + Number(v) * 60000, chapter: null };
    render();
  }

  function sleepDone() {
    pause();
    sleep = { at: 0, chapter: null };
    say("Sleep tight 🌙");
    render();
  }

  function stopForSleep(quick) {
    if (!st || fading) return;
    if (quick || au.paused) return sleepDone();
    const from = au.volume, steps = 40;
    let n = 0;
    fading = setInterval(() => {  // fade over 20 seconds, then pause
      n++;
      au.volume = Math.max(0, from * (1 - n / steps));
      if (n >= steps) sleepDone();
    }, 500);
  }

  function remember() {  // so a reload (an update, the 3 AM refresh) carries on with the book
    if (st) store.set("story", { id: st.id, t: st.ti >= 0 ? pos() : st.time, playing: !au.paused, sleep, at: Date.now() });
  }
  addEventListener("pagehide", remember);

  /* ---------- every second ---------- */
  setInterval(() => {
    if (!st) return;
    if (st.ti >= 0) st.time = pos();
    if (!au.paused) {
      heard++; sinceReport++;
      if (sinceReport >= REPORT) send();
      if (sleep.at && Date.now() >= sleep.at) stopForSleep();
      if (sleep.chapter !== null && chapter()?.start !== sleep.chapter) stopForSleep(true);
      if (sinceReport % 5 === 0) remember();
    } else if (pausedAt && Date.now() - pausedAt > UNLOAD_AFTER) unload();
    // music started from somewhere else (the 🎵 picker, a phone): the story steps aside
    if (music.state === "playing" && lastMusic !== "playing" && !au.paused && Date.now() - st.began > 6000) pause();
    lastMusic = music.state;
    renderMusic();
    if (!$("stories").hidden) render();
  }, 1000);

  const prevTick = window.onTick;
  window.onTick = (now, info) => {
    prevTick?.(now, info);
    nightNow = info.night;
    if (st && !au.paused && nightNow) {
      if (limit() === 0) stopForSleep();
      else if (!sleep.at && sleep.chapter === null) setSleep(limit());
    }
    const line = $("night-story");
    line.hidden = !(st && !au.paused);
    if (!line.hidden) line.textContent = `📖 ${st.title}${sleep.at ? ` · stops at ${clock(sleep.at)}` : sleep.chapter !== null ? " · stops after this chapter" : ""}`;
    $("open-stories").hidden = !cfg.kid.stories_ready || (tooLate() && !st);
  };

  /* ---------- the music card ---------- */
  window.storyCard = () => {
    if (!st) return false;
    const c = chapter(), t = pos();
    $("playpause").textContent = au.paused ? "▶" : "⏸";
    $("music-state").textContent = `📖 ${st.title}${c?.title ? " · " + c.title : ""}`;
    $("np-art").hidden = false;
    const art = coverUrl(st.id);
    if ($("np-art").getAttribute("src") !== art) $("np-art").src = art;
    const span = c ? c.end - c.start : st.duration;
    $("music-bar").style.width = span ? `${(100 * (t - (c ? c.start : 0))) / span}%` : "0";
    document.querySelector('[data-cmd="skipPrevious"]').textContent = "⏪";
    document.querySelector('[data-cmd="skipNext"]').textContent = "⏩";
    $("open-stories").classList.add("on");
    return true;
  };
  window.storyControl = (cmd) => {
    if (!st) return false;
    if (cmd === "toggle") au.paused ? play() : pause();
    else if (cmd === "skipPrevious") jump(pos() - SKIP);
    else if (cmd === "skipNext") jump(pos() + SKIP);
    renderMusic();
    return true;
  };
  window.storyStop = () => unload();
  window.storyPlaying = () => Boolean(st) && !au.paused;  // an update waits for this
  window.storyPause = () => { if (st && !au.paused) pause(); };  // an alarm is ringing
  window.storyPlaying = () => !!st && !au.paused;

  /* ---------- the Stories screen ---------- */
  function showShelf() { $("st-shelf").hidden = false; $("st-player").hidden = true; $("st-books").hidden = true; }
  function showPlayer() { $("stories").hidden = false; $("st-shelf").hidden = true; $("st-player").hidden = false; $("st-books").hidden = false; render(); }

  async function loadShelf() {
    const box = $("st-shelf");
    let r;
    try { r = await getJSON(`/api/stories?kid=${encodeURIComponent(KID)}`); }
    catch { box.innerHTML = `<div class="empty">Stories aren't answering right now.</div>`; return; }
    if (!r.on) { box.innerHTML = `<div class="empty">Stories are off.</div>`; return; }
    if (r.error) say(r.error);
    box.innerHTML = r.books.length ? "" : `<div class="empty">No books yet. Ask a grown-up to add some.</div>`;
    for (const b of r.books) {
      const t = document.createElement("button");
      t.className = "tile st-book";
      t.innerHTML = `<img alt=""><div class="name"></div><div class="count"></div>${b.at && !b.finished ? `<div class="st-prog"><i style="width:${Math.round(100 * b.progress)}%"></i></div>` : ""}`;
      t.querySelector("img").src = coverUrl(b.id);
      t.querySelector("img").onerror = (e) => e.target.replaceWith(Object.assign(document.createElement("div"), { className: "noart", textContent: "📖" }));
      t.querySelector(".name").textContent = b.title;
      t.querySelector(".count").textContent = b.finished ? "✓ Finished" : b.at ? `${left(b.duration - b.at)} left` : b.author;
      t.addEventListener("click", () => start(b.id));
      box.appendChild(t);
    }
  }

  async function open() {
    say("");
    $("stories").hidden = false;
    if (st) return showPlayer();
    showShelf();
    $("st-shelf").innerHTML = `<div class="empty">Finding books…</div>`;
    await loadShelf();
  }

  function render() {
    if (!st) { $("st-player").hidden = true; if ($("stories").hidden === false) $("st-shelf").hidden = false; return; }
    const c = chapter(), t = pos();
    $("st-cover").src = coverUrl(st.id);
    $("st-title").textContent = st.title;
    $("st-chapter").textContent = c?.title || st.author || "";
    $("st-bar").style.width = `${(100 * t) / (st.duration || 1)}%`;
    const n = st.chapters.length > 1 && c ? `Chapter ${st.chapters.indexOf(c) + 1} of ${st.chapters.length} · ` : "";
    $("st-times").textContent = `${n}${left(st.duration - t)} left in the book`;
    $("st-play").textContent = au.paused ? "▶" : "⏸";
    const choices = [["off", "Off"], ["15", "15 min"], ["30", "30 min"], ["45", "45 min"], ["chapter", "This chapter"]];
    const on = sleep.chapter !== null ? "chapter" : sleep.at ? "" : "off";
    const seg = $("st-sleep");
    if (seg.dataset.night !== String(nightNow) || !seg.children.length) {
      seg.dataset.night = String(nightNow);
      seg.innerHTML = choices.map(([v, label]) => `<button data-sleep="${v}">${label}</button>`).join("");
      seg.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => setSleep(b.dataset.sleep === "off" ? 0 : b.dataset.sleep)));
    }
    seg.querySelectorAll("button").forEach((b) => {
      const v = b.dataset.sleep;
      b.disabled = nightNow && (v === "off" || (v !== "chapter" && Number(v) > limit()));
      b.classList.toggle("on", v === on);
    });
    $("st-sleep-msg").textContent = sleep.at ? `· stops at ${clock(sleep.at)}` : sleep.chapter !== null ? "· stops after this chapter" : "· off";
  }

  $("open-stories").addEventListener("click", open);
  $("st-close").addEventListener("click", () => { $("stories").hidden = true; });
  $("st-books").addEventListener("click", () => { showShelf(); loadShelf(); });
  $("st-play").addEventListener("click", () => window.storyControl("toggle"));
  $("st-back").addEventListener("click", () => window.storyControl("skipPrevious"));
  $("st-fwd").addEventListener("click", () => window.storyControl("skipNext"));
  $("st-prev").addEventListener("click", () => { if (!st) return; const c = chapter(); const i = st.chapters.indexOf(c);
    jump(pos() - (c?.start || 0) > 5 || i <= 0 ? (c?.start || 0) : st.chapters[i - 1].start); });
  $("st-next").addEventListener("click", () => { if (!st) return; const i = st.chapters.indexOf(chapter());
    if (i >= 0 && i < st.chapters.length - 1) { if (sleep.chapter !== null) sleep.chapter = st.chapters[i + 1].start; jump(st.chapters[i + 1].start); } });

  // after the page reloads (an update, the 3 AM refresh), carry on with the book that was playing
  const prevConfig = window.onConfig;
  window.onConfig = () => {
    prevConfig?.();
    $("open-stories").hidden = !cfg.kid.stories_ready || (tooLate() && !st);
    if (resumed) return;
    resumed = true;
    const r = store.get("story");
    if (cfg.kid.stories_ready && r?.playing && Date.now() - r.at < 3 * 60 * 1000) {
      start(r.id, r.t, true).then(() => { if (st && r.sleep) sleep = r.sleep; });
    }
  };
})();
