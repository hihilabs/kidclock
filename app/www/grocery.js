// Grocery wish list + per-kid feature switches.
// Uses app.js globals ($, KID, cfg, getJSON, postJSON, lastTouch) and esc() from extras.js.
//
// Features live in config.json per kid: "features": {"chores": true, "grocery": true}.
// Missing means on, so nothing changes for a kid until a parent flips a switch on /admin.

// Wrapped so its names can't clash with app.js / extras.js (they share one global scope).
(() => {
  const on = (name) => (cfg.kid.features || {})[name] !== false;
  let groc = { items: [], open: 0, favorites: [] }, typed = "";

  function applyFeatures() {
    const chores = on("chores"), grocery = on("grocery");
    document.querySelector(".glass.chores").hidden = !chores;
    $("grocery").hidden = !grocery;
    document.querySelector(".groc-title").textContent = grown() ? "🛒 Shopping list" : "🛒 Grocery wishes";
    $("grocery").classList.toggle("tall", !chores);  // no chores: the wish list takes their space
    if (grocery) renderGrocery();
  }

  function whoAsked(by) {
    const names = { ...(groc.names || {}), parent: "Mom & Dad", [KID]: "You" };
    return by.map((k) => names[k] || k).join(" + ");
  }

  function itemRow(i, removable) {
    const mine = removable && i.by.includes(KID) && !i.got;
    return `<li class="${i.got ? "got" : ""}" data-id="${esc(i.id)}">
      <span class="e">${esc(i.emoji)}</span><span class="label">${esc(i.text)}</span>
      <span class="who">${i.got ? "Got it! ✓" : esc(whoAsked(i.by))}</span>
      ${mine ? `<button class="undo" aria-label="Take it off">✕</button>` : ""}</li>`;
  }

  function renderGrocery() {
    $("groc-count").textContent = groc.open ? `${groc.open} on the list` : "";
    const items = groc.items;
    $("groc-list").innerHTML = items.length
      ? items.map((i) => itemRow(i, false)).join("")
      : `<li class="empty">Nothing yet. Tap ＋ to ask for something yummy!</li>`;
    if (!$("groc-sheet").hidden) renderSheet();
  }

  function renderSheet() {
    $("groc-favs").innerHTML = groc.favorites.map((f, n) =>
      `<button data-fav="${n}"><b>${esc(f.emoji)}</b><span>${esc(f.text)}</span></button>`).join("");
    $("groc-favs").querySelectorAll("[data-fav]").forEach((b) => b.addEventListener("click", () => {
      const f = groc.favorites[b.dataset.fav];
      addWish(f.text, f.emoji);
    }));
    const list = $("groc-sheet-list");
    list.innerHTML = groc.items.length ? groc.items.map((i) => itemRow(i, true)).join("")
      : `<li class="empty">The list is empty.</li>`;
    list.querySelectorAll(".undo").forEach((b) => b.addEventListener("click", async () => {
      const id = b.closest("li").dataset.id;
      const r = await postJSON("/api/grocery/remove", { kid: KID, id }).catch(() => null);
      if (r) { groc = r; renderGrocery(); }
    }));
    $("groc-typed").textContent = typed || "Type a food…";
    $("groc-typed").classList.toggle("placeholder", !typed);
  }

  async function loadGrocery() {
    if (!on("grocery")) return;
    try { groc = await getJSON("/api/grocery"); renderGrocery(); } catch {}
  }

  function say(msg) {
    $("groc-msg").textContent = msg;
    clearTimeout(say.t);
    say.t = setTimeout(() => ($("groc-msg").textContent = ""), 3500);
  }

  async function addWish(text, emoji = "") {
    const r = await postJSON("/api/grocery/add", { kid: KID, text, emoji }).catch(() => null);
    if (!r) return say("Couldn't add it. Try again.");
    if (r.wait) return say("One at a time! 🙂");
    if (r.full) return say("The list is full. Ask Mom or Dad.");
    if (r.items) { groc = r; renderGrocery(); }
    say(r.already ? "Already on the list ✓" : `Added ${text} ✓`);
  }

  /* ---------- on-screen keyboard (the kiosk has no keyboard) ---------- */
  const ROWS = ["QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"];
  function buildKeys() {
    const kb = $("groc-keys");
    kb.innerHTML = ROWS.map((r) => `<div>${[...r].map((k) => `<button data-k="${k}">${k}</button>`).join("")}</div>`).join("")
      + `<div><button data-k="back" class="wide">⌫</button><button data-k=" " class="space">space</button><button data-k="add" class="wide add">Add ✓</button></div>`;
    kb.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      const k = b.dataset.k;
      if (k === "back") typed = typed.slice(0, -1);
      else if (k === "add") { if (typed.trim()) addWish(typed.trim()); typed = ""; }
      else if (typed.length < 40) typed += typed ? k.toLowerCase() : k;
      renderSheet();
    }));
  }

  function openSheet() {
    typed = "";
    $("groc-kb").hidden = true;
    $("groc-sheet").hidden = false;
    renderSheet();
    loadGrocery();
  }

  $("grocery").addEventListener("click", openSheet);
  $("groc-close").addEventListener("click", () => ($("groc-sheet").hidden = true));
  $("groc-type").addEventListener("click", () => { $("groc-kb").hidden = !$("groc-kb").hidden; });
  buildKeys();

  // A plugged-in keyboard types into the wish list too, whenever the sheet is open.
  document.addEventListener("keydown", (e) => {
    if ($("groc-sheet").hidden || e.ctrlKey || e.altKey || e.metaKey) return;
    if (e.key === "Backspace") typed = typed.slice(0, -1);
    else if (e.key === "Enter") { if (typed.trim()) addWish(typed.trim()); typed = ""; }
    else if (e.key === "Escape") { $("groc-sheet").hidden = true; return; }
    else if (e.key.length === 1 && /[\p{L}\p{N} '&-]/u.test(e.key)) {
      if (typed.length < 40) typed += typed ? e.key.toLowerCase() : e.key.toUpperCase();
    } else return;
    e.preventDefault();
    renderSheet();
  });

  // Chain onto extras.js's hooks instead of replacing them.
  const prevOnConfig = window.onConfig;
  window.onConfig = () => { prevOnConfig?.(); applyFeatures(); };
  if (cfg.kid && Object.keys(cfg.kid).length) applyFeatures();  // config already arrived
  setTimeout(loadGrocery, 1500);
  setInterval(loadGrocery, 60 * 1000);
})();
