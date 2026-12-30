/* BALM Insights chart (D6-sci-viz sketches, vanilla canvas, no CDN).
 * Pure scene computation (testable in node without a canvas) + a draw
 * pass over a 2d-context-shaped object. Colors come ONLY from the V4
 * tokens (--viz-*, --surface, --ink, --fail-*) read from the document;
 * the fallback literals below are the V4 v4.css light values so a paint
 * before stylesheet load still matches the brand. No numbers are ever
 * produced here — the scene is a projection of the engine's data. */

export const THEME_FALLBACK = {
  grid: 'oklch(0.9 0.008 80)',      // --viz-grid
  band: 'oklch(0.93 0.03 155)',     // --viz-band
  line: 'oklch(0.42 0.08 245)',     // --viz-line
  surface: 'oklch(0.984 0.005 84)', // --surface
  ink: 'oklch(0.285 0.012 68)',     // --ink
  hi: 'oklch(0.5 0.18 27)',         // --fail-fg
};

export function themeFromDocument(doc) {
  const t = Object.assign({}, THEME_FALLBACK);
  if (!doc || typeof doc.defaultView === 'undefined' ||
      typeof doc.defaultView.getComputedStyle !== 'function') return t;
  try {
    const cs = doc.defaultView.getComputedStyle(doc.documentElement);
    const pick = (name, key) => {
      const v = cs.getPropertyValue(name);
      if (v && v.trim()) t[key] = v.trim();
    };
    pick('--viz-grid', 'grid'); pick('--viz-band', 'band');
    pick('--viz-line', 'line'); pick('--surface', 'surface');
    pick('--ink', 'ink'); pick('--fail-fg', 'hi');
  } catch { /* styled root unavailable — keep V4 fallback */ }
  return t;
}

function niceStep(span) {
  if (!(span > 0) || !isFinite(span)) return 1;
  const raw = span / 4;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (raw <= m * mag) return m * mag;
  }
  return 10 * mag;
}

function fmtTick(v, step) {
  const d = step >= 1 ? 0 : (step >= 0.1 ? 1 : 2);
  return Number(v.toFixed(d)).toString();
}

/* points: [{date, value, flag, range_low, range_high}] (chronological).
 * Returns everything needed to paint; every coordinate finite. */
export function computeScene(points, opts = {}) {
  const w = opts.w || 640, h = opts.h || 280;
  const padL = 56, padR = 16, padT = 14, padB = 34;
  const pts = (points || []).filter((p) =>
    p && typeof p.value === 'number' && isFinite(p.value));
  const band = bandOf(points);
  let lo = Infinity, hi = -Infinity;
  for (const p of pts) {
    lo = Math.min(lo, p.value); hi = Math.max(hi, p.value);
  }
  if (band) { lo = Math.min(lo, band.lo); hi = Math.max(hi, band.hi); }
  if (!isFinite(lo)) { lo = 0; hi = 1; }
  if (hi === lo) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.08;
  lo -= pad; hi += pad;
  const y = (v) => padT + (h - padT - padB) * (1 - (v - lo) / (hi - lo));
  const n = pts.length;
  const x = (i) => (n <= 1 ? (padL + w - padR) / 2
    : padL + (w - padL - padR) * (i / (n - 1)));
  const step = niceStep(hi - lo);
  const ticksY = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
    ticksY.push({ v, y: y(v), label: fmtTick(v, step) });
  }
  const marked = pts.map((p) => ({ ...p, hi: isHi(p, band) }));
  const ticksX = xTicks(pts, x);
  return {
    w, h, padL, padR, padT, padB, lo, hi,
    band: band ? { ...band, yLo: y(Math.max(band.lo, lo)),
                   yHi: y(Math.min(band.hi, hi)) } : null,
    points: marked.map((p, i) => ({ ...p, x: x(i), y: y(p.value) })),
    ticksY, ticksX, step,
  };
}

/* The band is the one range EVERY drawn result was given. When results were
 * given different ranges (two labs) there is no band (E41): the lowest low to
 * the highest high is a range no lab printed, and a result its own lab marked
 * High sat inside it. Nor when one of them has no range here (none printed,
 * or its own was printed in another unit): another result's range is not its
 * range. Each result's range is in the table. */
function bandOf(points) {
  let shared = null;
  let bare = false;
  for (const p of points || []) {
    if (!p) continue;
    const lo = typeof p.range_low === 'number' ? p.range_low : null;
    const hi = typeof p.range_high === 'number' ? p.range_high : null;
    if (lo === null && hi === null) { bare = true; continue; }
    if (shared && (shared.lo !== lo || shared.hi !== hi)) return null;
    shared = { lo, hi };
  }
  return shared === null || bare ? null : { lo: shared.lo ?? shared.hi, hi: shared.hi ?? shared.lo };
}

function isHi(p, band) {
  if (p.flag === 'H' || p.flag === 'HH' || p.flag === 'L' || p.flag === 'LL') return true;
  if (band && typeof p.value === 'number') {
    if (typeof band.hi === 'number' && p.value > band.hi) return true;
    if (typeof band.lo === 'number' && p.value < band.lo) return true;
  }
  return false;
}

function xTicks(pts, x) {
  const n = pts.length;
  if (n === 0) return [];
  const want = Math.min(5, n);
  const idx = new Set();
  if (n <= want) {
    for (let i = 0; i < n; i++) idx.add(i);
  } else {
    idx.add(0); idx.add(n - 1);
    for (let k = 1; k < want - 1; k++) {
      idx.add(Math.round((k * (n - 1)) / (want - 1)));
    }
  }
  return [...idx].sort((a, b) => a - b).map((i) => ({
    i, x: x(i), label: (pts[i].date || '').slice(0, 10),
  }));
}

/* Draw over any 2d-context-shaped object (browser ctx or test recorder). */
export function drawScene(ctx, scene, theme = THEME_FALLBACK) {
  const t = theme || THEME_FALLBACK;
  ctx.clearRect(0, 0, scene.w, scene.h);
  // band first (behind everything, like .viz .band)
  if (scene.band) {
    ctx.fillStyle = t.band;
    ctx.fillRect(scene.padL, scene.band.yHi,
                 scene.w - scene.padL - scene.padR,
                 Math.max(1, scene.band.yLo - scene.band.yHi));
  }
  // grid + y labels
  ctx.strokeStyle = t.grid;
  ctx.lineWidth = 1;
  ctx.fillStyle = t.ink;
  ctx.font = '11px system-ui, sans-serif';
  for (const tk of scene.ticksY) {
    ctx.beginPath();
    ctx.moveTo(scene.padL, tk.y);
    ctx.lineTo(scene.w - scene.padR, tk.y);
    ctx.stroke();
    ctx.textAlign = 'right';
    ctx.fillText(tk.label, scene.padL - 6, tk.y + 3);
  }
  ctx.textAlign = 'center';
  for (const tk of scene.ticksX) {
    ctx.fillText(tk.label, tk.x, scene.h - 10);
  }
  // trend line (.viz .ln)
  if (scene.points.length > 1) {
    ctx.strokeStyle = t.line;
    ctx.lineWidth = 2;
    ctx.beginPath();
    scene.points.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y)
      : ctx.moveTo(p.x, p.y)));
    ctx.stroke();
  }
  // points (.viz .pt / .pt.hi)
  for (const p of scene.points) {
    ctx.beginPath();
    ctx.arc(p.x, p.y, 4, 0, Math.PI * 2);
    ctx.fillStyle = p.hi ? t.hi : t.surface;
    ctx.fill();
    ctx.strokeStyle = p.hi ? t.hi : t.line;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  return scene;
}
