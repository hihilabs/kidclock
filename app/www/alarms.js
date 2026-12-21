// Wake-up alarms. The screen decides when to ring and makes the sound itself, so an alarm works with
// no Wi-Fi and no sound files. Same rules as app/alarms.py. Uses app.js and extras.js globals.

(() => {
  const DAY = 864e5, GRACE = 10 * 60e3;  // a clock that was restarting at 7:00 still rings until 7:10
  const RING_MS = 10 * 60e3, MAX_AUTO = 3;  // nobody there: rest 5 minutes and try again, 3 times
  const WEEK = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
  const SOUNDS = [["chimes", "🔔 Chimes"], ["birds", "🐦 Birds"], ["sunrise", "🎵 Soft"], ["classic", "⏰ Beep"], ["music", "🎶 Music"]];
  const MUSIC_CHECK = 15e3, MUSIC_RAMP = 45e3;  // music that isn't playing by then gets the chimes instead
  const list = () => cfg.kid.alarms || [];

  /* ---------- when ---------- */
  function rings(alarms, from, to) {
    const out = [];
    for (const a of alarms) {
      if (!a.on) continue;
      const [h, m] = a.time.split(":").map(Number), d = new Date(from);
      for (d.setHours(0, 0, 0, 0); +d < to; d.setDate(d.getDate() + 1)) {
        const at = +new Date(d.getFullYear(), d.getMonth(), d.getDate(), h, m);
        if (at < from || at >= to || at < (a.since || 0)) continue;
        if (a.days === "once" ? at - a.since > DAY : !a.days.includes(DAYS[d.getDay()])) continue;
        out.push({ at, a, key: `${a.id}@${at}` });
      }
    }
    return out.sort((x, y) => x.at - y.at);
  }
  window.alarmRings = rings;  // for the tests
  const next = () => rings(list(), Date.now(), Date.now() + 8 * DAY)[0];
  window.alarmIn = () => { const n = next(); return n ? Math.floor((n.at - Date.now()) / 60e3) : undefined; };
  // Has an alarm in the 4 hours before the usual wake time already rung?
  window.alarmUp = (now, wake) => {
    const w = new Date(now); w.setHours(0, wake, 0, 0);
    if (w <= now) w.setDate(w.getDate() + 1);
    return rings(list(), +w - 4 * 3600e3, +now + 1000).length > 0;
  };

  /* ---------- sound: made here, so it needs no files and no network ---------- */
  let ac = null, out = null, loop = null;
  function note(f, t, len, vol, type = "sine", to = f) {
    const o = ac.createOscillator(), g = ac.createGain();
    o.type = type; o.frequency.setValueAtTime(f, t); o.frequency.exponentialRampToValueAtTime(to, t + len);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + Math.min(0.03, len / 4));
    g.gain.exponentialRampToValueAtTime(0.0001, t + len);
    o.connect(g).connect(out); o.start(t); o.stop(t + len + 0.05);
  }
  const PLAY = {  // each draws one 4 second round
    chimes: (t) => [523, 659, 784, 1047, 784, 659].forEach((f, i) => { note(f, t + i * 0.5, 1.6, 0.5); note(f * 2.76, t + i * 0.5, 0.5, 0.1); }),
    birds: (t) => [0, 0.16, 0.32, 1.1, 1.3, 2.2, 2.34, 2.48, 2.62].forEach((s, i) => note(i % 2 ? 2300 : 2700, t + s, 0.12, 0.5, "sine", i % 2 ? 3300 : 2100)),
    sunrise: (t) => [262, 330, 392, 494, 523, 494, 392, 330].forEach((f, i) => { note(f, t + i * 0.5, 1.2, 0.45, "triangle"); if (i % 4 === 0) note(f / 2, t + i * 0.5, 2, 0.35); }),
    classic: (t) => [0, 1, 2, 3].forEach((s) => [0, 0.2, 0.4].forEach((b) => note(1000, t + s + b, 0.12, 0.45, "square"))),
  };
  function startSound(name, rampSec) {
    stopSound();
    ac = ac || new (window.AudioContext || window.webkitAudioContext)();
    ac.resume?.();
    out = ac.createGain();
    const v = Math.pow(Math.max(10, Math.min(100, cfg.kid.alarm_volume ?? 60)) / 100, 1.6);
    out.gain.setValueAtTime(rampSec ? v * 0.12 : v, ac.currentTime);
    if (rampSec) out.gain.linearRampToValueAtTime(v, ac.currentTime + rampSec);  // starts soft, like a nudge
    out.connect(ac.destination);
    const round = () => (PLAY[name] || PLAY.chimes)(ac.currentTime + 0.05);
    round(); loop = setInterval(round, 4000);
  }
  function stopSound() { clearInterval(loop); loop = null; out?.disconnect(); out = null; }

  /* ---------- telling this clock's server, so it can tell the parents (app/wake.py) ---------- */
  // kept through a restart and sent again until the server has them
  let telling = false;
  async function tellNow() {
    if (telling) return;
    telling = true;
    try {
      let box = store.get("alarmTell") || [];
      while (box.length) {
        const r = await fetch("/api/alarm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(box[0]) }).catch(() => null);
        if (!r || r.status >= 500) break;  // try again later; a 400 is dropped, it would never go through
        box = (store.get("alarmTell") || []).slice(1);
        store.set("alarmTell", box);
      }
    } finally { telling = false; }
  }
  function tell(ev, r) {
    const e = { kid: KID, ev, id: r.a.id, at: r.at, label: r.a.label || "" };
    store.set("alarmTell", [...(store.get("alarmTell") || []), e].slice(-30));
    tellNow();
  }
  // "this screen is here", so the server watches its alarms; not queued, the next one will do
  const alive = () => fetch("/api/alarm", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kid: KID, ev: "alive" }) }).catch(() => {});
  alive(); setInterval(alive, 5 * 60e3); setInterval(tellNow, 30e3); tellNow();

  /* ---------- music as the alarm: a playlist on this clock's Plexamp, starting soft ---------- */
  const tuneTarget = () => Math.max(10, Math.min(100, cfg.kid.alarm_volume ?? 60));
  window.alarmMusicCap = () => (ring?.tune ? tuneTarget() : 0);  // app.js's volume cap lets the alarm through
  const setVolume = (v) => plexamp("/player/playback/setParameters", { volume: v }).catch(() => {});
  async function startTune(r) {
    const mine = ring, tune = (mine.tune = { since: Date.now(), vol: Math.round(tuneTarget() * 0.3), before: music.volume || cfg.kid.max_volume || 70 });
    await setVolume(tune.vol);
    const ok = await fetch("/api/music/play", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kid: KID, id: r.a.playlist, shuffle: true }) }).then((x) => x.ok).catch(() => false);
    if (ring !== mine) return stopTune({ tune });  // turned off while the music was starting: don't leave it playing
    if (!ok && ring.tune) fallBack();
    else setTimeout(() => pollMusic?.(), 1500);
  }
  function fallBack() {  // no music: the chimes, so the alarm still wakes them
    if (!ring) return;
    if (music.state === "playing") plexamp("/player/playback/pause").catch(() => {});  // whatever was on before
    ring.wasTune = ring.tune?.before ?? ring.wasTune; ring.tune = null;  // still pause it and put the volume back after
    try { startSound("chimes", grown() ? 20 : 45); } catch (e) { console.warn("alarm sound", e); }
  }
  function tuneTick(now) {
    const t = ring.tune, left = now - t.since;
    if (left > MUSIC_CHECK && music.state !== "playing") return fallBack();
    const v = Math.round(tuneTarget() * (0.3 + 0.7 * Math.min(1, left / MUSIC_RAMP)));
    if (v - t.vol >= 5 || (v === tuneTarget() && t.vol !== v)) { t.vol = v; setVolume(v); }
  }
  function stopTune(r) {
    const before = r.tune?.before ?? r.wasTune;
    if (before === undefined) return;
    plexamp("/player/playback/pause").then(() => setVolume(Math.min(before, cfg.kid.max_volume ?? 100))).then(() => pollMusic?.()).catch(() => {});
  }

  /* ---------- ringing ---------- */
  let ring = null, snooze = store.get("alarmSnooze");  // {at, a, key, until, auto}; kept through a restart
  const handled = () => store.get("alarmDone") || [];
  const setSnooze = (s) => { snooze = s; store.set("alarmSnooze", s); };

  function begin(r) {
    window.storyPause?.();  // a story playing: the alarm wins
    ring = { ...r, began: Date.now() };
    $("ring-label").textContent = r.a.label || (grown() ? "Good morning" : cfg.kid.name ? `Good morning, ${cfg.kid.name}!` : "Good morning!");
    const hour = new Date(r.at).getHours();
    if (!r.a.label && (hour < 4 || hour >= 12)) $("ring-label").textContent = "It's time!";
    $("ring-emoji").textContent = hour >= 4 && hour < 12 ? "☀️" : "⏰";
    $("ring-snooze").hidden = stage() === "little" || !(cfg.kid.snooze ?? 5);
    $("ring-snooze").textContent = `💤 ${cfg.kid.snooze ?? 5} more minutes`;
    $("tv-video")?.pause?.();
    $("ring").hidden = false;
    tell("ring", r);
    if (r.a.sound === "music" && r.a.playlist && cfg.kid.player) return startTune(r);
    // music would cover the alarm. It stays paused: pressing play again is one tap.
    if (cfg.kid.player && music.state === "playing") plexamp("/player/playback/pause").then(pollMusic).catch(() => {});
    try { startSound(r.a.sound === "music" ? "chimes" : r.a.sound, grown() ? 20 : 45); } catch (e) { console.warn("alarm sound", e); }
  }
  function finish() {
    const now = Date.now(), due = rings(list(), now - GRACE, now + 1000).map((r) => r.key);
    store.set("alarmDone", [...new Set([...handled(), ring.key, ...due])].slice(-40));
    stopSound(); stopTune(ring); $("ring").hidden = true; ring = null;
    lastTouch = now;
  }
  function rest(minutes, auto) {
    const { at, a, key } = ring;
    finish();
    setSnooze({ at, a, key, until: Date.now() + minutes * 60e3, auto });
  }
  $("ring-up").addEventListener("click", () => { if (!ring) return; tell("up", ring); finish(); setSnooze(null); wokenUntil = Date.now() + 60 * 60e3; tick(); });
  $("ring-snooze").addEventListener("click", () => { if (ring) { tell("snooze", ring); rest(cfg.kid.snooze ?? 5, 0); } tick(); });

  function check() {
    const now = Date.now(), d = new Date(now);
    if (ring) {
      $("ring-time").textContent = `${d.getHours() % 12 || 12}:${pad2(d.getMinutes())}`;
      if (ring.tune) tuneTick(now);
      if (now - ring.began > RING_MS) {
        const auto = (ring.auto || 0) + 1;
        if (auto < MAX_AUTO) rest(5, auto); else { tell("gave_up", ring); finish(); setSnooze(null); }
      }
      return;
    }
    if (snooze) {
      const still = list().find((a) => a.id === snooze.a.id && a.on && a.time === snooze.a.time);
      if (!still || now - snooze.until > GRACE) setSnooze(null);
      else if (now >= snooze.until) { const s = snooze; setSnooze(null); begin(s); return check(); }
    }
    const due = rings(list(), now - GRACE, now + 1).find((r) => !handled().includes(r.key));
    if (due) { setSnooze(null); begin(due); check(); }
  }

  /* ---------- what's next, on the screen ---------- */
  const clock = (ms) => { const d = new Date(ms); return fmtTime(`${d.getHours()}:${d.getMinutes()}`); };
  function whenText(at) {
    const a = new Date(at), n = new Date(); a.setHours(0, 0, 0, 0); n.setHours(0, 0, 0, 0);
    const days = Math.round((a - n) / DAY);
    return days === 0 ? "today" : days === 1 ? "tomorrow" : new Date(at).toLocaleDateString(undefined, { weekday: "long" });
  }
  function render() {
    const n = snooze ? { at: snooze.until } : next(), hasPlayer = !!cfg.kid.player || !!cfg.kid.stories_ready;
    const text = n ? `${clock(n.at)}` : "No alarm set";
    // a clock with no music player (and no stories) shows its alarm where the player would be
    document.querySelector(".glass.music").hidden = !hasPlayer && !!cfg.standalone;
    $("alarm-card").hidden = hasPlayer || !cfg.standalone;
    $("alarm-chip").hidden = !$("alarm-card").hidden || !n;
    $("alarm-chip").textContent = n ? `⏰ ${text}` : "";
    $("alarm-next").textContent = text;
    $("alarm-when").textContent = snooze ? "snoozing" : n ? whenText(n.at) : grown() ? "Tap to add one" : "A grown-up can add one";
    $("alarm-go").textContent = grown() ? "Change" : "🔒";
    $("night-alarm").textContent = n && n.at - Date.now() < DAY ? `⏰ ${text}` : "";
  }

  /* ---------- the alarm list and editor ---------- */
  let edit = null, preview = null, lists = null;  // lists: this kid's playlists, fetched when the editor opens
  const open = () => {
    $("grownups").hidden = true; $("alarms").hidden = false; $("al-msg").textContent = ""; pick(list()[0]);
    if (cfg.kid.player) fetch(`/api/music/playlists?kid=${KID}`).then((r) => r.json()).then((l) => { lists = Array.isArray(l) ? l : []; if (edit) renderEdit(); }).catch(() => {});
  };
  // little kids' and kids' alarms are a parent's job; from 12 on they look after their own
  const enter = () => (grown() ? open() : askPin(open));
  function close() { $("alarms").hidden = true; stopPreview(); }
  function stopPreview() { clearTimeout(preview); if (!ring) stopSound(); }
  function pick(a) {
    edit = a ? { ...a } : { time: cfg.kid.wake || "07:00", days: "mon,tue,wed,thu,fri", sound: "chimes", on: true, label: "" };
    renderEdit();
  }
  function dayText(days) {
    return { once: "Once", "mon,tue,wed,thu,fri,sat,sun": "Every day", "mon,tue,wed,thu,fri": "School days", "sat,sun": "Weekends" }[days]
      ?.replace("School days", grown() ? "Weekdays" : "School days") || days.split(",").map((d) => d[0].toUpperCase() + d.slice(1)).join(", ");
  }
  function renderEdit() {
    const box = $("al-list");
    box.innerHTML = "";
    for (const a of list()) {
      const row = document.createElement("div");
      row.className = `al-row${a.id === edit.id ? " sel" : ""}${a.on ? "" : " off"}`;
      row.innerHTML = `<button class="al-pick"><b>${fmtTime(a.time)}</b><span>${esc(a.label ? a.label + " · " : "")}${esc(dayText(a.days))}</span></button><button class="al-sw ${a.on ? "on" : ""}" aria-label="On or off"><i></i></button>`;
      row.querySelector(".al-pick").onclick = () => pick(a);
      row.querySelector(".al-sw").onclick = () => saveAll(list().map((x) => (x.id === a.id ? { ...x, on: !x.on } : x)));
      box.appendChild(row);
    }
    const add = document.createElement("button");
    add.className = `al-add${edit.id ? "" : " sel"}`; add.textContent = "＋ New alarm"; add.onclick = () => pick(null);
    box.appendChild(add);
    const [h, m] = edit.time.split(":").map(Number);
    $("al-h").textContent = h % 12 || 12; $("al-m").textContent = pad2(m); $("al-ampm").textContent = h < 12 ? "AM" : "PM";
    $("al-days").innerHTML = WEEK.map((d) => `<button data-d="${d}" class="${edit.days !== "once" && edit.days.includes(d) ? "on" : ""}">${d[0].toUpperCase() + d[1]}</button>`).join("")
      + `<button data-d="once" class="once ${edit.days === "once" ? "on" : ""}">Once</button>`;
    const sounds = SOUNDS.filter(([v]) => v !== "music" || cfg.kid.player || edit.sound === "music");
    $("al-sounds").innerHTML = sounds.map(([v, t]) => `<button data-s="${v}" class="${edit.sound === v ? "on" : ""}">${t}</button>`).join("");
    $("al-lists").hidden = edit.sound !== "music";
    if (edit.sound === "music") {
      const l = lists || (edit.playlist ? [{ id: edit.playlist, title: edit.playlist_name || "Playlist" }] : []);
      $("al-lists").innerHTML = l.length ? l.map((p) => `<button data-p="${esc(p.id)}" class="${p.id === edit.playlist ? "on" : ""}">${esc(p.title)}</button>`).join("")
        : `<div class="empty">${lists ? "No playlists yet. Share one with this profile in Plex." : "Finding playlists…"}</div>`;
    }
    $("al-delete").hidden = !edit.id;
    $("al-save").textContent = edit.id ? "Save" : "Add alarm";
  }
  const setTime = (t) => { t = (t + 1440) % 1440; edit.time = `${pad2(Math.floor(t / 60))}:${pad2(t % 60)}`; renderEdit(); };
  document.querySelectorAll("[data-al]").forEach((b) => b.addEventListener("click", () => {
    const [h, m] = edit.time.split(":").map(Number), by = Number(b.dataset.by);
    if (b.dataset.al === "h") return setTime(h * 60 + m + by * 60);
    setTime(h * 60 + ((by > 0 ? Math.floor(m / 5) * 5 + 5 : Math.ceil(m / 5) * 5 - 5) + 60) % 60);
  }));
  $("al-ampm").addEventListener("click", () => { const [h, m] = edit.time.split(":").map(Number); setTime(h * 60 + m + 720); });
  $("al-days").addEventListener("click", (e) => {
    const d = e.target.closest("button")?.dataset.d; if (!d) return;
    const cur = edit.days === "once" ? [] : edit.days.split(",");
    const nextDays = d === "once" ? [] : WEEK.filter((x) => (x === d ? !cur.includes(x) : cur.includes(x)));
    edit.days = nextDays.join(",") || "once";
    renderEdit();
  });
  $("al-sounds").addEventListener("click", (e) => {
    const s = e.target.closest("button")?.dataset.s; if (!s) return;
    edit.sound = s; renderEdit();
    stopPreview();
    if (s !== "music") { startSound(s, 0); preview = setTimeout(stopPreview, 5000); }  // hear it, at alarm volume
  });
  $("al-lists").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-p]"); if (!b) return;
    edit.playlist = b.dataset.p; edit.playlist_name = b.textContent; renderEdit();
  });
  async function saveAll(alarms, msg = "Saved ✓") {
    try {
      const r = await fetch("/api/admin/alarms", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kid: KID, alarms }) });
      const d = await r.json();
      if (r.status === 401) { $("alarms").hidden = true; return askPin(() => { $("grownups").hidden = true; $("alarms").hidden = false; saveAll(alarms, msg); }); }
      if (!r.ok) throw new Error(d.error);
      cfg.kid.alarms = d.alarms; store.set("cfg", cfg);
      pick(d.alarms.find((a) => a.id === edit.id) || d.alarms[0]);
      $("al-msg").textContent = msg;
    } catch (e) { $("al-msg").textContent = e.message || "Couldn't save. Try again."; }
    render();
  }
  $("al-save").addEventListener("click", () => {
    if (edit.sound === "music" && !edit.playlist) { $("al-msg").textContent = "Pick a playlist first."; return; }
    const n = { ...edit, on: true };
    if (list().some((a) => a.id === edit.id)) return saveAll(list().map((a) => (a.id === edit.id ? n : a)));
    // the id is made here, so a clock and its home server agree on it
    n.id = edit.id = [...crypto.getRandomValues(new Uint8Array(4))].map((b) => b.toString(16).padStart(2, "0")).join("");
    saveAll([...list(), n]);
  });
  $("al-delete").addEventListener("click", () => { const id = edit.id; saveAll(list().filter((a) => a.id !== id), "Deleted"); });
  $("al-close").addEventListener("click", close);
  $("al-speaker").addEventListener("click", () => { close(); openAudio(false); });
  $("alarm-card").addEventListener("click", enter);
  $("alarm-chip").addEventListener("click", enter);
  document.querySelector('[data-act="alarms"]').addEventListener("click", open);

  /* ---------- wiring ---------- */
  const prevOnConfig = window.onConfig;
  window.onConfig = () => { prevOnConfig?.(); render(); };
  setInterval(check, 1000);
  setInterval(render, 10 * 1000);
  if (cfg.kid && Object.keys(cfg.kid).length) render();
})();
