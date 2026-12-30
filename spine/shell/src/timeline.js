// CH3 timeline — "Case at a glance" (Step 5). Vanilla ESM, no build, no CDN.
// Zone: src/timeline.js only. Registers as 'timeline' via window.BALMHooks when in browser.
//
// Crowding fix (V4 defect): labels are placed by a pure, cluster-aware layout
// function (layoutTimeline). Same-ts points form a cluster whose dots stack
// around the axis; every label goes into an above/below lane chosen greedily so
// that no two label boxes intersect (=> pairwise IoU = 0) and every box stays
// inside [0,width]. Long labels are truncated to fit the width budget.

const SVG_NS = 'http://www.w3.org/2000/svg';
const HTML_NS = 'http://www.w3.org/1999/xhtml';
const HTML_TAGS = new Set(['div', 'style', 'span', 'button']);
const PAD = 8;            // horizontal safety padding
const DOT_R = 5;          // dot radius
const HIT_R = 16;         // invisible hit-target radius (32px diameter, phone-practical)
const DOT_STEP = 14;      // vertical spacing of stacked dots in a cluster
const LANE_H = 22;        // label lane height (14px font + leading; bounds real glyph bbox)
const BASELINE = 13;      // baseline offset inside a label box
const KINDS = new Set(['observed', 'inferred', 'missing']);

// Conservative advance-width model for a 14px system font (Helvetica/Arial
// worst case): wide glyphs (MWmw@%&) up to ~14, uppercase ~10.2, narrow
// (iIljt1.,:;'|!) ~3.9, space/digits/default lower bounded generously. The
// estimate must be >= the real getBBox() width of the rendered text, never
// under it, so every box truly contains its glyphs.
const WIDE_CHARS = new Set('MWmw@%&');
const NARROW_CHARS = new Set("iIljt1.,:;'|!");

export function measureLabel(text) {
  const s = String(text ?? '');
  let w = 6;
  for (const ch of s) {
    if (ch === ' ') w += 4;
    else if (WIDE_CHARS.has(ch)) w += 14.5;
    else if (ch >= 'A' && ch <= 'Z') w += 11.5;
    else if (NARROW_CHARS.has(ch)) w += 4.2;
    else w += 9;
  }
  return Math.ceil(w);
}

function truncateToWidth(text, maxW) {
  const t = String(text || '');
  if (measureLabel(t) <= maxW) return t;
  let out = t;
  while (out.length > 1 && measureLabel(out + '…') > maxW) out = out.slice(0, -1);
  return out + '…';
}

// Exact circle-vs-axis-aligned-rect intersection (closed: tangent counts).
function circleRectHit(cx, cy, r, box) {
  const px = Math.max(box.x, Math.min(cx, box.x + box.w));
  const py = Math.max(box.y, Math.min(cy, box.y + box.h));
  const dx = cx - px, dy = cy - py;
  return dx * dx + dy * dy <= r * r;
}

function intersects(a, b) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

function iou(a, b) {
  const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
  const iy = Math.max(0, Math.min(a.y + b.h, b.y + b.h) - Math.max(a.y, b.y));
  const inter = ix * iy;
  if (!inter) return 0;
  const union = a.w * a.h + b.w * b.h - inter;
  return union > 0 ? inter / union : 0;
}

// Deterministic sort: time, then id, then label.
function sortPoints(points) {
  return [...points].sort((a, b) =>
    String(a.ts).localeCompare(String(b.ts)) ||
    String(a.id ?? '').localeCompare(String(b.id ?? '')) ||
    String(a.label ?? '').localeCompare(String(b.label ?? ''))
  );
}

// Pure geometry. Returns everything render (and tests) need; touches no DOM.
export function layoutTimeline(points, width = 390, opts = {}) {
  const pts = sortPoints(Array.isArray(points) ? points : []);
  const out = {
    width,
    height: 60,
    axisY: 30,
    items: [],
    clusters: [],
    empty: pts.length === 0,
  };
  if (!pts.length) return out;

  const usable = width - PAD * 2;
  const maxLabelW = Math.max(24, usable);

  // --- cluster by identical ts ---
  const clusters = [];
  for (const p of pts) {
    const last = clusters[clusters.length - 1];
    if (last && last.ts === p.ts) last.points.push(p);
    else clusters.push({ ts: p.ts, points: [p] });
  }

  // --- cluster centers on the axis ---
  let centers;
  if (clusters.length === 1) {
    centers = [width / 2];
  } else {
    const times = clusters.map(c => Date.parse(c.ts));
    const allSame = times.every(t => t === times[0]) || isNaN(times[0]);
    if (allSame) {
      centers = clusters.map((_, i) => PAD + usable * ((i + 0.5) / clusters.length));
    } else {
      let min = Infinity, max = -Infinity;
      for (const t of times) { if (!isNaN(t)) { min = Math.min(min, t); max = Math.max(max, t); } }
      centers = clusters.map(c => {
        const t = Date.parse(c.ts);
        if (isNaN(t) || max === min) return width / 2;
        return PAD + usable * ((t - min) / (max - min));
      });
      // enforce minimum separation so adjacent clusters don't fuse
      const minGap = 56;
      for (let i = 1; i < centers.length; i++) {
        if (centers[i] - centers[i - 1] < minGap) centers[i] = centers[i - 1] + minGap;
      }
      // if pushing right overflowed, compress proportionally back into bounds
      const overflow = centers[centers.length - 1] - (width - PAD);
      if (overflow > 0) {
        const span = centers[centers.length - 1] - centers[0] || 1;
        centers = centers.map(c => PAD + (c - centers[0]) * (usable / span));
      }
    }
  }
  out.clusters = clusters.map((c, i) => ({ ts: c.ts, cx: centers[i], n: c.points.length }));

  // --- dots: stack within cluster around the axis (cardinality from the data) ---
  const items = [];
  clusters.forEach((c, ci) => {
    const n = c.points.length; // actual cardinality — never a missing `.n`
    c.points.forEach((p, pi) => {
      const dy = n === 1 ? 0 : (pi - (n - 1) / 2) * DOT_STEP;
      // Tap-theft fix: inside a stacked cluster the dots sit DOT_STEP apart, so
      // a 16px hit circle would swallow the neighbours' taps (later <g> paints on
      // top). Shrink the hit radius so it can never reach another dot; keep the
      // full 32px target for singletons. r >= DOT_STEP/2 - 1 (= 6 > DOT_R) so the
      // own dot stays fully covered.
      const hitR = n === 1 ? HIT_R : Math.min(HIT_R, DOT_STEP / 2 - 1);
      items.push({
        point: p,
        clusterIndex: ci,
        indexInCluster: pi,
        x: centers[ci],
        y: out.axisY + dy,
        hitR,
        kind: KINDS.has(p.kind) ? p.kind : 'observed',
        label: null,
      });
    });
  });

  // --- labels: greedy lane packing, alternating sides by cluster parity ---
  const aboveBoxes = []; // lanes of arrays
  const belowBoxes = [];
  const laneY = (side, lane) =>
    side === 'above'
      ? out.axisY - DOT_R - 6 - (lane + 1) * LANE_H
      : out.axisY + DOT_R + 6 + lane * LANE_H;
  const MAX_LANES = 40;

  const place = (item) => {
    const text = truncateToWidth(item.point.label ?? item.point.id ?? '', maxLabelW);
    const w = measureLabel(text);
    const h = LANE_H - 1;
    const preferAbove = item.clusterIndex % 2 === 0;
    const sides = preferAbove ? ['above', 'below'] : ['below', 'above'];
    for (const side of sides) {
      const boxes = side === 'above' ? aboveBoxes : belowBoxes;
      for (let lane = 0; lane <= boxes.length && lane <= MAX_LANES; lane++) {
        if (lane === boxes.length) boxes.push([]);
        const y = laneY(side, lane);
        if (y < 2 || y + h > 4096) continue;
        // box.x is the LEFT edge; the text is rendered with anchor=start there.
        let x = item.x - w / 2;
        x = Math.min(Math.max(x, PAD), width - PAD - w);
        const box = { x, y, w, h };
        if (boxes.some(arr => arr.some(b => intersects(box, b)))) continue;
        // Tap-theft fix: a label box may not enter any OTHER item's hit circle
        // (margin +1 for tangency), so a later <g>'s invisible hit target can
        // never paint over a neighbour's label or dot.
        if (items.some(o => o !== item && circleRectHit(o.x, o.y, o.hitR + 1, box))) continue;
        boxes[lane].push(box);
        item.label = { text, x, y: y + BASELINE, box, side, lane };
        return true;
      }
    }
    // Unreachable in practice (unbounded lanes); fail loud in dev via empty label.
    item.label = { text: '', x: item.x, y: out.axisY - 10, box: { x: item.x, y: out.axisY - 22, w: 0, h: 0 }, side: 'above', lane: -1 };
    return false;
  };

  items.forEach(place);

  // --- final height: labels AND stacked dots/hit targets must be inside ---
  let bottom = out.axisY + DOT_R + 6;
  let top = out.axisY - DOT_R - 6;
  for (const it of items) {
    top = Math.min(top, it.y - it.hitR);
    bottom = Math.max(bottom, it.y + it.hitR);
    if (it.label) {
      bottom = Math.max(bottom, it.label.box.y + it.label.box.h);
      top = Math.min(top, it.label.box.y);
    }
  }
  const padV = 8;
  out.height = Math.ceil(bottom - top + padV * 2);
  const shift = padV - top;
  out.axisY += shift;
  for (const it of items) { it.y += shift; if (it.label) { it.label.y += shift; it.label.box.y += shift; } }
  out.items = items;
  return out;
}

// What we hand the source resolver: the ref when it exists, else the point
// itself (missing records have no source; MOCKS.md: state no source, don't invent).
export function sourceTarget(point) {
  return point && point.evidence_ref ? point.evidence_ref : point;
}

function el(doc, tag, attrs, text) {
  // HTML wrappers/footnotes MUST live in the XHTML namespace or real browsers
  // treat them as unknown SVG elements (not rendered, not focusable).
  const n = HTML_TAGS.has(tag) ? doc.createElement(tag) : doc.createElementNS(SVG_NS, tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  return n;
}
export { HTML_NS };

const module = {
  init(ctx) {
    // Nothing to fetch: timeline data arrives via shared state. No timers.
    return Promise.resolve();
  },

  render(state, ctx) {
    const mount = ctx.mount;
    if (!mount) return;
    const doc = ctx.document || (typeof document !== 'undefined' ? document : null);
    if (!doc) return;
    mount.textContent = '';
    const points = Array.isArray(state.timeline) ? state.timeline : [];
    const layout = layoutTimeline(points, Math.max(240, Math.round(mount.clientWidth || 390)));

    const svg = el(doc, 'svg', {
      viewBox: `0 0 ${layout.width} ${layout.height}`,
      width: '100%',
      class: 'rv-svg tl-svg',
      role: 'img',
      'aria-label': state.mockMode ? 'Case timeline. Synthetic sample data only.' : 'Case timeline. Records ingested in this session.',
    });

    if (layout.empty) {
      svg.appendChild(el(doc, 'text', {
        x: layout.width / 2, y: layout.height / 2, 'text-anchor': 'middle',
        class: 'rv-lab',
      }, 'No timeline data yet.'));
      const wrap = el(doc, 'div', { class: 'rv-host tl-scope', style: 'width:100%;' });
      wrap.appendChild(svg);
      mount.appendChild(wrap);
      return;
    }

    // axis river — V4 water identity (no hardcoded colors; tokens from v4.css)
    svg.appendChild(el(doc, 'rect', {
      x: PAD, y: layout.axisY - 3, width: Math.max(0, layout.width - PAD * 2), height: 6,
      rx: 3, class: 'rv-water',
    }));
    svg.appendChild(el(doc, 'line', {
      x1: PAD, x2: layout.width - PAD, y1: layout.axisY, y2: layout.axisY,
      class: 'rv-flow',
    }));

    for (const it of layout.items) {
      const g = el(doc, 'g', { style: 'cursor:pointer;' });
      // epistemic line styles per V4: solid observed, dotted inferred, dashed missing
      const common = { cx: it.x, cy: it.y, r: DOT_R };
      if (it.kind === 'observed') {
        g.appendChild(el(doc, 'circle', { ...common, class: 'rv-evmark' }));
      } else if (it.kind === 'inferred') {
        g.appendChild(el(doc, 'circle', { ...common, class: 'rv-pt unc' }));
      } else {
        g.appendChild(el(doc, 'circle', { ...common, class: 'rv-gapzone' }));
      }
      // invisible phone-practical hit target (32px singletons, shrunk in stacks)
      g.appendChild(el(doc, 'circle', { ...common, r: it.hitR, class: 'tl-hit' }));
      if (it.label && it.label.text) {
        g.appendChild(el(doc, 'text', {
          // box.x is the LEFT edge — anchor start keeps glyphs inside the box
          x: it.label.box.x, y: it.label.y, 'text-anchor': 'start',
          class: 'rv-lab',
          'text-decoration': it.kind === 'missing' ? 'line-through' : 'none',
        }, it.label.text));
      }
      // tap anywhere on the point/label opens the source
      const open = () => ctx.openSource(sourceTarget(it.point));
      g.addEventListener('click', open);
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault?.(); open(); } });
      g.setAttribute('tabindex', '0');
      g.setAttribute('role', 'button');
      const isMissing = it.kind === 'missing';
      const fullLabel = it.point.label || it.point.id || 'point';
      g.setAttribute('aria-label', `${fullLabel}${isMissing ? ' — record missing, no source exists' : ' — open source'}`);
      svg.appendChild(g);
    }

    // HTML footnote + scoped focus styles (own mount only; no hardcoded colors)
    const note = el(doc, 'div', {
      style: 'font-size:12px;max-width:70ch;color:var(--muted);margin-top:4px;',
    }, 'Tap any point to open its source. Solid = observed · dotted = inferred · dashed = missing (no source exists). Sample data only.');
    const style = el(doc, 'style', {}, `
.tl-scope .tl-svg g[role="button"]{outline:none;}
.tl-scope .tl-svg g[role="button"]:focus{outline:2px solid var(--ink);outline-offset:2px;}
.tl-scope .tl-svg circle.tl-hit{fill:transparent;}
.tl-scope .tl-svg text{pointer-events:auto;cursor:pointer;}
@media (prefers-reduced-motion: reduce){.tl-scope .rv-flow{animation:none;}}`);
    const wrap = el(doc, 'div', { class: 'rv-host tl-scope', style: 'width:100%;' });
    wrap.appendChild(style);
    wrap.appendChild(svg);
    wrap.appendChild(note);
    mount.appendChild(wrap);
  },

  destroy(ctx) {
    if (ctx && ctx.mount) ctx.mount.textContent = '';
  },
};

export default module;
export { module };

if (typeof window !== 'undefined' && window.BALMHooks) window.BALMHooks.register('timeline', module);
