import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './kit/domstub.mjs';
import home, { CARD_GLYPHS, cardGlyph, reduceCardMotion, tileEl, MAX_CARDS, MOTION_SLOTS,
  layoutFromCards, moveKind } from '../../static/shell/home.js';

installDom();
const fixture = (kind = 'labs') => ({ kind, title: kind, href: `/app/${kind}`,
  rows: [{ label: 'Records', value: '12' }], source: 'synthetic test', as_of: '2026-11-07' });

for (const kind of ['labs', 'imaging', 'genomics', 'visit', 'visits']) {
  test(`brand: ${kind} gets an inert, hand-drawn SVG glyph`, () => {
    const svg = cardGlyph(kind);
    assert.equal(svg.namespaceURI, 'http://www.w3.org/2000/svg');
    assert.equal(svg.getAttribute('viewBox'), '0 0 24 24');
    assert.equal(svg.getAttribute('data-glyph'), kind);
    assert.equal(svg.getAttribute('aria-hidden'), 'true');
    assert.equal(svg.getAttribute('focusable'), 'false');
    assert.deepEqual(svg.querySelectorAll('path').map(p => p.getAttribute('d')), CARD_GLYPHS[kind]);
    assert.ok(svg.children.every(p => p.namespaceURI === svg.namespaceURI));
    assert.equal(svg.querySelector('use,script,foreignObject,image'), null);
  });
}

test('brand: glyph map is deeply frozen, distinct by type, visit alias is explicit', () => {
  assert.ok(Object.isFrozen(CARD_GLYPHS));
  assert.ok(Object.values(CARD_GLYPHS).every(Object.isFrozen));
  assert.equal(CARD_GLYPHS.visit, CARD_GLYPHS.visits);
  assert.equal(new Set(['labs', 'imaging', 'genomics', 'visit'].map(k => CARD_GLYPHS[k].join())).size, 4);
});

test('brand: unknown, prototype and hostile kind strings use the safe leaf fallback', () => {
  for (const kind of [null, undefined, {}, 'future-lane', '__proto__', 'constructor', 'toString', '<script>alert(1)</script>']) {
    const svg = cardGlyph(kind);
    assert.equal(svg.getAttribute('data-glyph'), 'leaf');
    assert.equal(svg.querySelector('script'), null);
    assert.equal(svg.textContent, '');
  }
});

test('brand: motion reducer bounds the entire 12-card entrance to 396ms', () => {
  assert.equal(MOTION_SLOTS, 12);
  assert.ok(MAX_CARDS >= MOTION_SLOTS, 'a bigger home shares the last slot instead of staggering longer');
  for (let i = 0; i < MOTION_SLOTS; i++) {
    const input = Object.freeze({ index: i });
    const state = reduceCardMotion(input);
    assert.equal(state.slot, String(i));
    assert.equal(state.delay, i * 16);
    assert.equal(state.duration, 220);
    assert.ok(state.delay + state.duration <= 400);
  }
  assert.equal(reduceCardMotion({ index: 11 }).delay + reduceCardMotion({ index: 11 }).duration, 396);
  assert.equal(reduceCardMotion({ index: MAX_CARDS - 1 }).slot, '11');
});

test('brand: motion reducer safely clamps invalid/out-of-range indices', () => {
  for (const index of [-1, -100, NaN, Infinity, null, '2', undefined]) {
    assert.equal(reduceCardMotion({ index }).slot, '0');
  }
  assert.equal(reduceCardMotion({ index: 500 }).slot, '11');
  assert.equal(reduceCardMotion({ index: 1.9 }).slot, '1');
});

for (const key of ['reduced', 'editing', 'skeleton']) {
  test(`brand: ${key} reduces to instant, motionless, non-interactive decoration`, () => {
    assert.deepEqual(reduceCardMotion({ [key]: true, index: 11 }), {
      slot: null, duration: 0, delay: 0, interactive: false,
    });
  });
}

test('brand: unavailable/unlinked tiles never pretend to be hoverable actions', () => {
  for (const opts of [{ unavailable: true }, { linked: false }]) {
    assert.equal(reduceCardMotion(opts).interactive, false);
  }
  const tile = tileEl({ ...fixture(), error: 'unavailable' });
  assert.equal(tile.querySelector('a'), null);
  assert.equal(tile.classList.contains('card-interactive'), false);
  assert.equal(tile.querySelector('.card-veins'), null);
  assert.ok(tile.textContent.includes('Unavailable right now'));
});

test('brand: tile preserves safe title/source, link name and emits a CSS slot without inline styles', () => {
  const data = { ...fixture(), title: '<b>My labs</b>' };
  const tile = tileEl(data, { index: 4 });
  assert.equal(tile.getAttribute('data-card-enter'), '4');
  assert.equal(tile.querySelector('h3').textContent, data.title);
  assert.equal(tile.querySelector('b'), null);
  assert.equal(tile.querySelector('a').getAttribute('aria-label'), 'Open <b>My labs</b>');
  assert.ok(tile.querySelector('.tile-foot').textContent.includes(data.source));
  assert.equal(tile.hasAttribute('style'), false);
  assert.equal(tile.querySelectorAll('[style]').length, 0);
  assert.equal(tile.querySelector('.card-veins').getAttribute('pointer-events'), 'none');
});

test('brand: editing and skeletons have no entrance/shimmer; editing tiles carry no link', () => {
  const editing = tileEl(fixture(), { editing: true, index: 0, count: 2 });
  assert.equal(editing.getAttribute('data-card-enter'), null);
  assert.equal(editing.querySelector('.card-veins'), null);
  assert.equal(editing.querySelector('a.tile-link'), null);
  const loading = tileEl({ skeleton: true });
  assert.equal(loading.getAttribute('data-card-enter'), null);
  assert.equal(loading.querySelector('.card-glyph'), null);
  assert.equal(loading.querySelector('.card-veins'), null);
});

test('brand: mounted cards retain payload order, stagger by visual index, and save the reordered layout', async () => {
  const view = document.createElement('div');
  document.body.appendChild(view);
  const kinds = ['visit', 'labs', 'genomics', 'imaging'];
  const cards = kinds.map(fixture);
  const calls = [];
  await home.mount(view, { user: { display_name: 'Synthetic' }, api: async (path, opts) => {
    calls.push([path, opts]);
    if (path.endsWith('/catalog')) return { offered: kinds };
    if (path.endsWith('/cards')) return { cards };
    return { kinds: opts.body.kinds };
  } });
  const tiles = view.querySelectorAll('.tile');
  assert.deepEqual(tiles.map(t => t.getAttribute('data-kind')), kinds);
  assert.deepEqual(tiles.map(t => t.getAttribute('data-card-enter')), ['0', '1', '2', '3']);
  assert.deepEqual(layoutFromCards(cards), kinds);
  assert.deepEqual(moveKind(kinds, 0, 'down'), ['labs', 'visit', 'genomics', 'imaging']);
  view.querySelectorAll('button').find(b=>b.textContent==='Edit cards').click(); // Shortcuts now precede the card controls
  await new Promise(resolve => setImmediate(resolve));
  view.querySelectorAll('.arrange-row button').find(b => b.getAttribute('aria-label') === 'Move labs up').click();
  const save = view.querySelectorAll('.arrange-bar button').find(b => b.textContent === 'Save layout');
  save.click();
  await new Promise(resolve => setImmediate(resolve));
  const saved = calls.find(([path]) => path === '/api/home/layout');
  assert.deepEqual(saved[1].body.kinds, ['labs', 'visit', 'genomics', 'imaging']);
  home.unmount();
  view.remove();
});

test('brand: original V4 is a byte-identical PREFIX; all changes live in the named append block', () => {
  const v4 = readFileSync(new URL('../../static/kit/v4.css', import.meta.url), 'utf8');
  const ref = readFileSync(new URL('../../reference/design/v4.css', import.meta.url), 'utf8');
  assert.equal(v4.slice(0, ref.length), ref);
  assert.match(v4.slice(ref.length), /BRAND-CARDS-A · BALM Brand/);
  assert.match(v4, /prefers-reduced-motion: reduce[\s\S]*animation: none !important/);
  assert.match(v4, /data-motion="reduce"[\s\S]*transition: none !important/);
});

test('brand: shell/favicon/nav reference the source-emblem raster crop, never the large JPG', () => {
  const shell = readFileSync(new URL('../../static/shell/app.html', import.meta.url), 'utf8');
  const css = readFileSync(new URL('../../static/kit/v4.css', import.meta.url), 'utf8');
  const mark = readFileSync(new URL('../../static/kit/mark.svg', import.meta.url), 'utf8');
  assert.match(shell, /data-brand="tree-of-life"/);
  assert.match(shell, /rel="icon" href="\/static\/kit\/mark.svg"/);
  assert.match(css, /--brand-mark: url\('\/static\/kit\/mark.svg'\)/);
  assert.match(mark, /viewBox="0 0 32 32"/);
  assert.match(mark, /href="data:image\/png;base64,/);
  assert.doesNotMatch(mark, /<path|<circle|<script|<foreignObject|<filter|<text\b/);
  assert.doesNotMatch(shell, /\.jpg/);
});