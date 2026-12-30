// CH3 timeline tests. Run: node tests/run.js CH3  (from shell/) or node shell/tests/run.js CH3
import { layoutTimeline, sourceTarget, measureLabel, HTML_NS } from './timeline.js';
import mod from './timeline.js';

const SVG_NS = 'http://www.w3.org/2000/svg';

function checkBounds(assert, layout, width) {
  for (const it of layout.items) {
    const b = it.label.box;
    assert.ok(b.x >= 0 && b.y >= 0, `label x/y in-bounds: ${JSON.stringify(b)}`);
    assert.ok(b.x + b.w <= width, `label right edge <= width (${b.x + b.w} <= ${width})`);
    assert.ok(b.y + b.h <= layout.height, `label bottom <= svg height`);
    assert.ok(b.w > 0 && b.h > 0, 'label box has positive area');
  }
}

// Every dot (and its hit target, radius it.hitR) must be inside the computed SVG bounds.
function checkDots(assert, layout) {
  for (const it of layout.items) {
    assert.ok(Number.isFinite(it.x) && Number.isFinite(it.y),
      `dot x/y finite: ${JSON.stringify({ x: it.x, y: it.y })}`);
    assert.ok(it.y - it.hitR >= 0 && it.y + it.hitR <= layout.height,
      `dot + hit target inside [0,height]: y=${it.y} r=${it.hitR} height=${layout.height}`);
  }
}

// Tap-theft geometry law: no item's hit circle may contain — or even touch —
// another item's dot centre or label box (exact circle/rect test, margin 0.5).
function checkHitIsolation(assert, layout, tag) {
  const circleRect = (cx, cy, r, box) => {
    const px = Math.max(box.x, Math.min(cx, box.x + box.w));
    const py = Math.max(box.y, Math.min(cy, box.y + box.h));
    const dx = cx - px, dy = cy - py;
    return dx * dx + dy * dy <= r * r;
  };
  for (let i = 0; i < layout.items.length; i++) {
    const a = layout.items[i];
    for (let j = 0; j < layout.items.length; j++) {
      if (i === j) continue;
      const b = layout.items[j];
      const dot = { x: b.x - 0.5, y: b.y - 0.5, w: 1, h: 1 };
      assert.ok(!circleRect(a.x, a.y, a.hitR + 0.5, dot),
        `[${tag}] hit circle of item ${i} (r=${a.hitR}) must not cover dot centre of item ${j}`);
      assert.ok(!circleRect(a.x, a.y, a.hitR + 0.5, b.label.box),
        `[${tag}] hit circle of item ${i} (r=${a.hitR}) must not cover label box of item ${j} (${b.label.text.slice(0, 24)})`);
    }
  }
}

// Hit radius law: singletons keep the 32px phone target; stacked cluster items
// shrink to DOT_STEP/2 - 1 so a hit circle can never reach a neighbouring dot.
function checkHitRadii(assert, layout) {
  for (const it of layout.items) {
    const stacked = layout.clusters[it.clusterIndex].n > 1;
    assert.equal(it.hitR, stacked ? 6 : 16,
      `hitR correct (stacked=${stacked}): ${it.hitR}`);
    assert.ok(it.hitR >= 5, 'hitR still covers the dot');
  }
}

function checkIoUZero(assert, layout) {
  const boxes = layout.items.map(i => i.label.box);
  for (let i = 0; i < boxes.length; i++) {
    for (let j = i + 1; j < boxes.length; j++) {
      const a = boxes[i], b = boxes[j];
      const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
      const iy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
      const inter = ix * iy;
      const union = a.w * a.h + b.w * b.h - inter;
      const v = union > 0 ? inter / union : 0;
      assert.equal(v, 0, `pairwise IoU must be 0 for items ${i}/${j} (${JSON.stringify(a)} vs ${JSON.stringify(b)})`);
    }
  }
}

// Measured width must conservatively bound what a 14px system font can render,
// so the real getBBox of anchor=start text at box.x stays inside [box.x, box.x+box.w].
function checkConservativeMetrics(assert, layout) {
  for (const it of layout.items) {
    assert.ok(measureLabel(it.label.text) >= it.label.box.w * 0.999,
      'label box width matches conservative measurement');
  }
}

// label count == point count; no silent blanks when crowded
function checkLabelCount(assert, layout, expected) {
  assert.equal(layout.items.length, expected, 'every point laid out');
  const labeled = layout.items.filter(i => i.label && i.label.text && i.label.text.length > 0);
  assert.equal(labeled.length, expected, `every point has a non-empty label (${labeled.length}/${expected})`);
}

// DOM stub: supports BOTH createElement (HTML ns) and createElementNS (SVG ns),
// records namespace so tests can distinguish them like a real browser does.
function stubDoc() {
  const mk = (tag, ns) => {
    const n = {
      tag, ns, children: [], attrs: {}, textContent: '', listeners: {},
      setAttribute(k, v) { n.attrs[k] = v; },
      getAttribute(k) { return n.attrs[k]; },
      appendChild(c) { n.children.push(c); return c; },
      addEventListener(t, f) { (n.listeners[t] ||= []).push(f); },
      set style(v) { n.attrs.style = v; }, get style() { return n.attrs.style; },
      click() { (n.listeners.click || []).forEach(f => f({})); },
      key(k) { (n.listeners.keydown || []).forEach(f => f({ key: k, preventDefault() {} })); },
    };
    return n;
  };
  return {
    createElement: (tag) => mk(tag, HTML_NS),
    createElementNS: (ns, tag) => mk(tag, ns),
  };
}

export default async function runTests({ assert, fixtures }) {
  const W = 390;

  // 1. Fixture data (4 same-ts points: 2 missing, 1 inferred, 1 observed): the V4 defect case.
  const L1 = layoutTimeline(fixtures.timeline, W);
  checkLabelCount(assert, L1, 4);
  assert.equal(L1.items.filter(i => i.clusterIndex === 0).length, 4, 'all same-ts points in one cluster');
  assert.equal(L1.clusters[0].n, 4, 'cluster cardinality exported');
  checkBounds(assert, L1, W);
  checkDots(assert, L1);
  checkIoUZero(assert, L1);
  checkConservativeMetrics(assert, L1);
  checkHitRadii(assert, L1);
  checkHitIsolation(assert, L1, 'fixture@390');
  const L1w = layoutTimeline(fixtures.timeline, 1440);
  checkBounds(assert, L1w, 1440);
  checkIoUZero(assert, L1w);
  checkHitRadii(assert, L1w);
  checkHitIsolation(assert, L1w, 'fixture@1440');

  // 2. Missing labels specifically must not overlap at 390px.
  const missingBoxes = L1.items.filter(i => i.kind === 'missing').map(i => i.label.box);
  assert.equal(missingBoxes.length, 2);
  for (let i = 0; i < missingBoxes.length; i++)
    for (let j = i + 1; j < missingBoxes.length; j++)
      assert.equal((() => {
        const a = missingBoxes[i], b = missingBoxes[j];
        const ix = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
        const iy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
        return ix * iy;
      })(), 0, 'missing-record labels do not overlap');

  // 3. Long-label stress: 10 same-ts points, 80-char labels.
  const stress = Array.from({ length: 10 }, (_, i) => ({
    id: `SYN-stress-${i}`, ts: '2026-11-03T08:00:00Z',
    label: `Missing ${'very '.repeat(16)}long report number ${i + 1} from the same day`,
    kind: 'missing', value: null, unit: null, evidence_ref: null, source: { title: 'Sample record', text: 'synthetic' },
  }));
  const L2 = layoutTimeline(stress, W);
  checkLabelCount(assert, L2, 10);
  checkBounds(assert, L2, W);
  checkDots(assert, L2);
  checkIoUZero(assert, L2);
  for (const it of L2.items) assert.ok(it.label.text.endsWith('…') || measureLabel(it.label.text) <= W - 16, 'long labels truncated to fit');

  // 3b. WIDE-GLYPH labels (MWmw@) — the metrics worst case, same day, all missing.
  const wide = Array.from({ length: 6 }, (_, i) => ({
    id: `SYN-wide-${i}`, ts: '2026-11-03T08:00:00Z',
    label: `WWW ${'MMMMWmmm@'.repeat(4)} ${i}`,
    kind: 'missing', value: null, unit: null, evidence_ref: null, source: null,
  }));
  const L2b = layoutTimeline(wide, W);
  checkLabelCount(assert, L2b, 6);
  checkBounds(assert, L2b, W);
  checkDots(assert, L2b);
  checkIoUZero(assert, L2b);
  for (const it of L2b.items) {
    assert.ok(measureLabel(it.label.text) <= W - 16, 'wide-glyph label truncated to width budget');
  }

  // 3c. >22 crowded same-day points: success is NOT allowed to silently drop labels.
  const crowded = Array.from({ length: 24 }, (_, i) => ({
    id: `SYN-crowd-${i}`, ts: '2026-11-03T08:00:00Z',
    label: `Missing crowded record ${i + 1}`, kind: 'missing',
    evidence_ref: null, source: null,
  }));
  const L2c = layoutTimeline(crowded, W);
  checkLabelCount(assert, L2c, 24);
  checkBounds(assert, L2c, W);
  checkDots(assert, L2c);
  checkIoUZero(assert, L2c);
  checkHitRadii(assert, L2c);
  checkHitIsolation(assert, L2c, 'crowded24@390');
  const L2cw = layoutTimeline(crowded, 1440);
  checkBounds(assert, L2cw, 1440);
  checkIoUZero(assert, L2cw);
  checkHitIsolation(assert, L2cw, 'crowded24@1440');
  for (const it of L2c.items) assert.ok(it.label.text.length >= 2, 'crowded labels non-vacuous');

  // 4. Spread timestamps still in-bounds and non-overlapping.
  const spread = Array.from({ length: 12 }, (_, i) => ({
    id: `SYN-spread-${i}`, ts: new Date(Date.UTC(2026, 10, 3, i)).toISOString(),
    label: `Observed event ${i + 1}`, kind: 'observed', evidence_ref: `DocumentReference/SYN-doc-${i + 1}`,
  }));
  const L3 = layoutTimeline(spread, W);
  checkBounds(assert, L3, W);
  checkDots(assert, L3);
  checkIoUZero(assert, L3);
  checkHitRadii(assert, L3); // all singleton clusters -> every hit radius stays 16
  const xs = L3.items.map(i => i.x);
  assert.ok(new Set(xs).size >= 2, 'spread points get distinct x positions');

  // 5. Empty + degenerate inputs.
  assert.equal(layoutTimeline([], W).empty, true);
  assert.equal(layoutTimeline(null, W).empty, true);
  const one = layoutTimeline([{ id: 'SYN-1', ts: 'bad-date', label: 'x', kind: 'observed' }], W);
  assert.equal(one.items.length, 1);
  assert.ok(Number.isFinite(one.items[0].x) && Number.isFinite(one.items[0].y), 'degenerate ts still finite geometry');

  // 6. sourceTarget: ref wins; missing -> the point itself (resolver states no source).
  assert.equal(sourceTarget({ evidence_ref: 'DocumentReference/SYN-doc-1' }), 'DocumentReference/SYN-doc-1');
  const mp = fixtures.timeline[1];
  assert.equal(mp.evidence_ref, null);
  assert.equal(sourceTarget(mp), mp);

  // 7. Module contract + render smoke on a namespace-aware DOM stub.
  assert.equal(typeof mod.init, 'function');
  assert.equal(typeof mod.render, 'function');
  assert.equal(typeof mod.destroy, 'function');
  await mod.init({ mount: null, document: stubDoc() });

  const doc = stubDoc();
  const mount = { textContent: '', clientWidth: W, appendChild(c) { mount.node = c; } };
  let opened = null;
  const ctx = { mount, document: doc, openSource: (t) => { opened = t; } };
  mod.render({ timeline: fixtures.timeline }, ctx);
  const wrap = mount.node;
  assert.equal(wrap.tag, 'div');
  assert.equal(wrap.ns, HTML_NS, 'wrapper div created via createElement (HTML namespace)');
  assert.ok(wrap.attrs.class && wrap.attrs.class.includes('rv-host'), 'V4 rv-host wrapper');
  const svg = wrap.children.find(c => c.tag === 'svg');
  assert.ok(svg, 'svg rendered');
  assert.equal(svg.ns, SVG_NS, 'svg in SVG namespace');
  assert.ok(svg.attrs.class.includes('rv-svg'), 'V4 rv-svg class');
  const footnote = wrap.children.filter(c => c.tag === 'div');
  assert.equal(footnote.length, 1);
  assert.equal(footnote[0].ns, HTML_NS, 'footnote is a real HTML div, not an unknown SVG element');
  const styleEl = wrap.children.find(c => c.tag === 'style');
  assert.equal(styleEl && styleEl.ns, HTML_NS, 'scoped style element is HTML');
  assert.ok(!/#[0-9a-f]{3,6}\b/i.test(styleEl.textContent), 'no hardcoded colors in scoped style');

  // namespace discipline for every SVG child
  const walk = (n, out = []) => { for (const c of n.children || []) { out.push(c); walk(c, out); } return out; };
  for (const n of walk(svg)) assert.equal(n.ns, SVG_NS, `svg descendant ${n.tag} in SVG namespace`);
  // visibility preconditions: labels are positive-area boxes (not vacuous getBBox=0)
  const texts = walk(svg).filter(n => n.tag === 'text');
  assert.equal(texts.length, 4, 'one label per fixture point');
  for (const t of texts) {
    assert.equal(t.attrs['text-anchor'], 'start', 'label anchored at box left edge');
    assert.ok(measureLabel(t.textContent) > 0, 'label has positive rendered width');
  }
  const groups = svg.children.filter(c => c.tag === 'g');
  assert.equal(groups.length, 4, 'one hit-group per point');
  for (const g of groups) {
    assert.equal(g.attrs.role, 'button');
    assert.ok(Number(g.attrs['aria-label'].length) > 0, 'aria-label present');
    const hit = g.children.find(c => c.tag === 'circle' && c.attrs.class === 'tl-hit');
    assert.ok(hit, 'hit target present');
    assert.equal(Number(hit.attrs.r), 6, 'stacked fixture cluster shrinks hit radius to DOT_STEP/2-1');
  }
  // DZ-04: footnote 12px + max-width 70ch (inline style in render)
  assert.ok(/font-size:\s*12px/.test(footnote[0].attrs.style), 'footnote font-size 12px');
  assert.ok(/max-width:\s*70ch/.test(footnote[0].attrs.style), 'footnote max-width 70ch');
  // singleton clusters keep the full 32px hit target
  mod.render({ timeline: spread }, ctx);
  const gs = mount.node.children.find(c => c.tag === 'svg').children.filter(c => c.tag === 'g');
  for (const g of gs) {
    const hit = g.children.find(c => c.tag === 'circle' && c.attrs.class === 'tl-hit');
    assert.equal(Number(hit.attrs.r), 16, 'singleton keeps 32px hit target');
  }
  // full label survives in aria even when display text truncates
  mod.render({ timeline: stress }, ctx);
  const g2 = mount.node.children.find(c => c.tag === 'svg').children.filter(c => c.tag === 'g');
  assert.ok(g2.every(g => g.attrs['aria-label'].startsWith('Missing very')), 'aria keeps full long label');
  assert.ok(g2.some(g => !g.children.some(c => c.tag === 'text' && c.textContent.startsWith('Missing very ') && !c.textContent.includes('…'))),
    'display text truncated somewhere under stress');

  // interactions: click + Enter + Space open source; missing passes the POINT.
  mod.render({ timeline: fixtures.timeline }, ctx);
  const groups3 = mount.node.children.find(c => c.tag === 'svg').children.filter(c => c.tag === 'g');
  groups3[1].click(); // SYN-point-2, missing, evidence_ref null
  assert.equal(opened, fixtures.timeline[1], 'missing point opens the POINT (no invented source)');
  groups3[0].click(); // SYN-point-1, observed
  assert.equal(opened, 'DocumentReference/SYN-doc-1');
  groups3[0].key('Enter');
  assert.equal(opened, 'DocumentReference/SYN-doc-1', 'Enter activates');
  groups3[0].key(' ');
  assert.equal(opened, 'DocumentReference/SYN-doc-1', 'Space activates');
  mod.destroy(ctx);
  assert.equal(mount.textContent, '');

  // 8. No auto-boot / no window dependency in Node.
  assert.equal(typeof globalThis.window, 'undefined');

  return { points: fixtures.timeline.length, stress: L2.items.length, wide: L2b.items.length, crowded: L2c.items.length, width: W, maxLabelW: Math.max(...L2.items.map(i => i.label.box.w)) };
}
