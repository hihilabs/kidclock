// Holidays: on the day itself the screen dresses up. The server says which holiday it is and which
// pictures go with it (app/holidays.py): some drift down, some stand along the bottom, one flies
// past now and then. To go easy on a Pi only transforms move, nothing is blurred, and the whole
// layer is switched off behind the night screen and the cartoons.
// Uses app.js globals ($, cfg).

const hol = { key: null };

function dressUp() {
  const h = cfg.holiday || null, el = $("holiday");
  if ((h?.key || null) === hol.key) return;  // asked every minute; only a new day changes anything
  hol.key = h?.key || null;
  el.textContent = "";
  el.hidden = !h;
  if (!h) return;
  const rnd = (a, b) => a + Math.random() * (b - a);
  const add = (cls, text, css) => {
    const s = document.createElement("span");
    s.className = cls; s.textContent = text; s.style.cssText = css;
    el.append(s);
  };
  for (let i = 0; i < 16; i++) {
    const secs = rnd(11, 22);
    add("hol-fall", h.fall[i % h.fall.length],
      `left:${rnd(0, 97).toFixed(1)}%;font-size:${rnd(18, 38).toFixed(0)}px;opacity:${rnd(0.55, 0.95).toFixed(2)};` +
      `--drift:${rnd(-70, 70).toFixed(0)}px;animation-duration:${secs.toFixed(1)}s;animation-delay:-${rnd(0, secs).toFixed(1)}s`);
  }
  // along the bottom edge, peeking up from the corners and the gap between the cards
  [0.5, 5.2, 47.8, 90.4, 95.2].forEach((left, i) =>
    add("hol-stand", h.stand[i % h.stand.length], `left:${left}%;animation-delay:-${(i * 1.3).toFixed(1)}s`));
  if (h.fly) add("hol-fly", h.fly, "");
}

{
  const prevConfig = window.onConfig, prevTick = window.onTick;
  window.onConfig = () => { prevConfig?.(); dressUp(); };
  dressUp();  // the config may already have arrived
  window.onTick = (now, info) => {
    prevTick?.(now, info);
    if (hol.key) $("holiday").hidden = !$("night").hidden || !$("morning").hidden || !$("tv").hidden;
  };
}
