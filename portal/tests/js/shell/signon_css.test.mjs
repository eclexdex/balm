/* static/kit/signon.css — the laws the sign-on motion layer lives under, checked on the
 * stylesheet itself: it restates nothing V4 owns (ERRATA E10), it animates transform and
 * opacity only, its entrance is bounded like the home cards' (ERRATA E12), it has a real
 * "no motion" mode and a pause, it never touches a secret or the master artwork, the text
 * it colours passes AA, and all three new files are in the release list. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { parseRules, customPropNames } from '../kit/v4brand.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '../../..');
const read = (name) => readFileSync(join(ROOT, name), 'utf8');
const RAW = read('static/kit/signon.css');
const CSS = RAW.replace(/\/\*[\s\S]*?\*\//g, '');
const V4 = read('static/kit/v4.css');
const BALM = read('static/kit/balm.css');
const RULES = parseRules(RAW);
const MOTION = await import('../../../static/shell/signon_motion.js');

/** {name: body} for every @keyframes block. */
function keyframes(css) {
  const out = {};
  const re = /@keyframes\s+([a-zA-Z0-9_-]+)\s*\{/g;
  let m;
  while ((m = re.exec(css))) {
    let depth = 1, i = re.lastIndex;
    while (depth > 0 && i < css.length) { if (css[i] === '{') depth += 1; else if (css[i] === '}') depth -= 1; i += 1; }
    out[m[1]] = css.slice(re.lastIndex, i - 1);
  }
  return out;
}

/** The text of a top-level block that starts with `head` (an at-rule preamble). */
function block(css, head) {
  const at = css.indexOf(head);
  assert.ok(at >= 0, `${head} not found`);
  let i = css.indexOf('{', at) + 1, depth = 1;
  const start = i;
  while (depth > 0 && i < css.length) { if (css[i] === '{') depth += 1; else if (css[i] === '}') depth -= 1; i += 1; }
  return css.slice(start, i - 1);
}

test('every selector is ours: .so-* (or scoped under .so-on / .so-welcome); nothing V4 or the kit owns is restated', () => {
  assert.ok(RULES.length > 120, 'the stylesheet was parsed');
  const v4Selectors = new Set(parseRules(V4).map((r) => r.selector));
  const balmSelectors = new Set(parseRules(BALM).map((r) => r.selector));
  for (const { selector } of RULES) {
    if (selector === ':root') continue; // only --so-ready, checked below
    const bare = selector.replace(/^\[data-(?:so-paused|motion="reduce")\]\s+/, '');
    assert.match(bare, /^\.so-/, `not ours: ${selector}`);
    assert.equal(v4Selectors.has(selector), false, `restates a V4 selector: ${selector}`);
    assert.equal(balmSelectors.has(selector), false, `restates a kit selector: ${selector}`);
  }
  // no V4 or kit token is redefined; the only custom properties set are --so-*
  const taken = new Set([...customPropNames(V4), ...customPropNames(BALM)]);
  for (const name of customPropNames(CSS)) {
    assert.match(name, /^--so-/, name);
    assert.equal(taken.has(name), false, name);
  }
  assert.match(CSS, /:root \{ --so-ready: 1; \}/, 'the module reads this to know the sheet has been applied');
  // V4-owned selectors the brief names
  for (const owned of ['.rail', '.rail-head', '.sw-close']) assert.equal(RULES.some((r) => r.selector === owned), false, owned);
});

test('self-contained and brand-safe: nothing fetched, no fonts, and the artwork is never filtered, blended, cropped or faded', () => {
  assert.doesNotMatch(CSS, /@import|@font-face|https?:|url\(/);
  assert.doesNotMatch(CSS, /(?:^|[\s;{])(?:filter|backdrop-filter|mix-blend-mode|object-fit|object-position)\s*:/);
  for (const { selector, props } of RULES) {
    if (!/\bimg\b/.test(selector)) continue;
    for (const p of props) assert.ok(['display', 'width', 'height', 'aspect-ratio'].includes(p), `${selector} sets ${p} on the artwork`);
  }
  // the sheet that covers it while the tree "grows" is the artwork's own measured background
  assert.match(CSS, /--so-forest: #00190e;/);
  assert.match(CSS, /\.so-veil > i \{[^}]*background: linear-gradient\(to bottom, var\(--so-forest\)/);
  assert.equal(read('static/kit/balm-logo.css').includes('--logo-forest: #00190e;'), true, 'the same colour the logo layer measured');
});

test('every keyframe animates transform and opacity only', () => {
  const frames = keyframes(CSS);
  const names = Object.keys(frames);
  assert.ok(names.length >= 18, names.join(' '));
  for (const [name, body] of Object.entries(frames)) {
    assert.match(name, /^so-/, name);
    const props = new Set([...body.matchAll(/([a-z-]+)\s*:/g)].map((m) => m[1]));
    for (const p of props) assert.ok(p === 'transform' || p === 'opacity', `@keyframes ${name} animates ${p}`);
    assert.doesNotMatch(body, /\b(?:top|left|right|bottom|width|height|margin|padding|box-shadow|background)\s*:/, name);
  }
  // every animation named in a rule exists here (no borrowed V4 keyframe that could change under us)
  const used = new Set([...CSS.matchAll(/animation(?:-name)?:\s*(so-[a-z0-9-]+)/g)].map((m) => m[1]));
  for (const name of used) assert.ok(names.includes(name), `animation ${name} has no keyframes`);
  for (const name of names) assert.ok(used.has(name), `@keyframes ${name} is never used`);
  // transitions: only colour and the focus ring (paint on one small element, no layout)
  for (const m of CSS.matchAll(/transition:\s*([^;]+);/g)) {
    if (m[1].trim().startsWith('none')) continue;
    for (const part of m[1].split(',')) assert.match(part.trim(), /^(?:color|outline-color|outline-offset) /, m[0]);
  }
});

test('the entrance is bounded like the home cards: 16ms slots capped at slot 11, on the V4 enter duration', () => {
  const delays = [...CSS.matchAll(/\.so-on \[data-so-i="(\d+)"\] \{ animation-delay: (\d+)ms; \}/g)].map((m) => [Number(m[1]), Number(m[2])]);
  assert.deepEqual(delays.map((d) => d[0]), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
  for (const [slot, ms] of delays) assert.equal(ms, slot * 16);
  assert.match(CSS, /\.so-on \.so-rise \{ animation: so-rise var\(--brand-card-enter\) var\(--ease-out\) backwards; \}/);
  assert.match(CSS, /\.so-slide \{ animation: so-slide-f var\(--brand-card-enter\) var\(--ease-out\) backwards; \}/);
  assert.match(V4, /--brand-card-enter: 220ms;/);
  assert.equal(176 + 220, 396, 'the whole form is in within 396ms');
  assert.equal(MOTION.SLOT_MAX, 11, 'the module caps its slots where the stylesheet stops');
  // a row with a control in it is never invisible, even in the first frame
  assert.match(CSS, /\.so-on \.so-live \{ --so-from: 0\.55; \}/);
  assert.match(CSS, /@keyframes so-rise \{ from \{ opacity: var\(--so-from, 0\);/);
});

test('reduced motion means NONE, for the OS setting and for the page switch alike; a hidden tab pauses', () => {
  const media = block(CSS, '@media (prefers-reduced-motion: reduce)');
  for (const scope of ['.so-field *', '.so-on', '.so-on *', '.so-on *::before', '.so-on *::after', '.so-welcome', '.so-welcome *', '.so-welcome *::before', '.so-welcome *::after']) {
    assert.ok(media.split('{')[0].split(',').map((s) => s.trim()).includes(scope), `media block misses ${scope}`);
    assert.ok(new RegExp(`\\[data-motion="reduce"\\] ${scope.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}[,\\s{]`).test(CSS), `page switch misses ${scope}`);
  }
  assert.match(media, /animation: none !important; transition: none !important;/);
  assert.match(media, /\.so-mote, \.so-leaf, \.so-veil,[^{]*\{ display: none !important; \}/, 'what would only make sense moving is not drawn');
  const pageSwitch = CSS.slice(CSS.indexOf('[data-motion="reduce"] .so-field *'));
  assert.match(pageSwitch, /animation: none !important; transition: none !important;/);
  assert.match(pageSwitch, /\[data-motion="reduce"\] \.so-mote, \[data-motion="reduce"\] \.so-leaf, \[data-motion="reduce"\] \.so-veil,/);
  // not the old 0.001ms approximation
  assert.doesNotMatch(CSS, /0\.001ms/);
  // pause
  assert.match(CSS, /\[data-so-paused\] \.so-field \*,[^{]*\{\s*animation-play-state: paused !important;\s*\}/);
  for (const scope of ['.so-on *', '.so-welcome *']) assert.ok(CSS.includes(`[data-so-paused] ${scope}`), scope);
  // every endless animation is ambient decoration or a "working" line, never content
  const endless = [...CSS.matchAll(/([^{}]+)\{[^}]*animation:[^;]*infinite[^}]*\}/g)].map((m) => m[1].trim());
  for (const sel of endless) assert.match(sel, /\.so-(?:glow|mote|leaf|busy|go)\b/, sel);
});

test('the ribbon is pinned in the card\'s corner: it takes no room, so its arrival moves nothing', () => {
  assert.match(CSS, /\.so-on \.login-card \{ position: relative; \}/);
  assert.match(CSS, /\.so-steps \{ position: absolute; top: var\(--sp-8\); right: var\(--sp-8\); height: 30px;/);
  assert.match(BALM, /\.login-card \{[^}]*padding: var\(--sp-8\);/, 'the card\'s own padding, which the corner follows');
  assert.match(BALM, /\.login-brand \.mark \{ width: 30px; height: 30px;/, 'the brand row the ribbon is level with');
  const phone = block(CSS.slice(CSS.indexOf('.so-steps[data-so-n="3"]')), '@media (max-width: 480px)');
  assert.match(phone, /\.so-steps \{ top: var\(--sp-6\); right: var\(--sp-6\); \}/);
  assert.match(BALM, /@media \(max-width: 480px\) \{[\s\S]*?\.login-card \{ padding: var\(--sp-6\); \}/);
});

test('no rule reaches a secret: the QR code, the key to type and the recovery codes are never styled here', () => {
  assert.doesNotMatch(CSS, /qr-box|rcodes|in-secret|\.mono\b/);
  const src = read('static/shell/signon_motion.js');
  assert.match(src, /classList\.contains\('qr-box'\) \|\| node\.classList\.contains\('rcodes'\)/);
  assert.match(src, /getAttribute\('id'\) === 'in-secret'/);
});

/* ---------------- contrast (WCAG AA 4.5:1 for the text this layer colours) ---------------- */

function luminance(hex) {
  const n = hex.replace('#', '');
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(n.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
/** Hex tokens of the brand layer for one theme (var(--brand-*) resolved). */
function brandTokens(theme) {
  const append = V4.slice(V4.indexOf('BRAND-CARDS-A'));
  const base = Object.fromEntries([...block(append, ':root {').matchAll(/(--[a-z-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1], m[2]]));
  const body = block(append, theme === 'light' ? ':root, [data-theme="light"] {' : '[data-theme="dark"] {');
  const out = { ...base };
  for (const m of body.matchAll(/(--[a-z-]+):\s*(#[0-9a-f]{6}|var\((--[a-z-]+)\))/g)) out[m[1]] = m[3] ? base[m[3]] : m[2];
  return out;
}

test('the text this layer colours passes AA in both themes, and on the welcome scene\'s forest', () => {
  const pairs = [];
  for (const theme of ['light', 'dark']) {
    const t = brandTokens(theme);
    for (const name of ['--surface', '--muted', '--ink-strong', '--resin-fg', '--resin-tint', '--resin-solid', '--resin-on']) assert.match(t[name] || '', /^#[0-9a-f]{6}$/, `${theme} ${name}`);
    pairs.push([`${theme}: step name on the card`, t['--muted'], t['--surface']]);
    pairs.push([`${theme}: current step name`, t['--ink-strong'], t['--surface']]);
    pairs.push([`${theme}: number in a step not reached`, t['--muted'], t['--surface']]);
    pairs.push([`${theme}: number in the current step`, t['--resin-fg'], t['--resin-tint']]);
    pairs.push([`${theme}: tick in a finished step`, t['--resin-on'], t['--resin-solid']]);
    pairs.push([`${theme}: label of the focused field`, t['--resin-fg'], t['--surface']]);
  }
  const dark = brandTokens('dark');
  const forest = /--so-forest: (#[0-9a-f]{6});/.exec(CSS)[1];
  const gold = /--so-gold: (#[0-9a-f]{6});/.exec(CSS)[1];
  assert.match(CSS, /\.so-welcome \{[^}]*background: var\(--so-forest\); color: var\(--ink\);/);
  assert.match(read('static/shell/welcome_opening.js'), /setAttribute\('data-theme', 'dark'\)/, 'the scene takes the dark tokens whatever the page theme is');
  pairs.push(['welcome: heading', dark['--ink-strong'], forest]);
  pairs.push(['welcome: tagline', gold, forest]);
  pairs.push(['welcome: line heads', dark['--ink-strong'], forest]);
  pairs.push(['welcome: line bodies', dark['--muted'], forest]);
  pairs.push(['welcome: Skip intro', dark['--ink'], forest]);
  pairs.push(['welcome: Continue', dark['--resin-on'], dark['--resin-solid']]);
  for (const [what, fg, bg] of pairs) {
    const r = ratio(fg, bg);
    assert.ok(r >= 4.5, `${what}: ${fg} on ${bg} is ${r.toFixed(2)}:1`);
  }
  assert.equal(pairs.length, 18);
});

/* ---------------- release wiring ---------------- */

test('the three new files ship: each is in the reviewed release list exactly once, and is linked from where it is used', () => {
  const lines = read('deploy/release-paths.txt').split('\n');
  for (const name of ['static/kit/signon.css', 'static/shell/signon_motion.js', 'static/shell/welcome_opening.js']) {
    assert.equal(lines.filter((l) => l === name).length, 1, name);
  }
  assert.ok(read('static/shell/login.js').includes("from './signon_motion.js'"));
  for (const mod of ['static/shell/signon_motion.js', 'static/shell/welcome_opening.js']) {
    assert.match(read(mod), /export const CSS_HREF = '\/static\/kit\/signon\.css';/, mod);
    assert.match(read(mod), /export const MASTER = '\/static\/brand\/brand-hero\.png';/, mod);
  }
  // the pages still load the brand stylesheets first, untouched (the module links signon.css after them)
  const login = read('static/shell/login.html');
  assert.ok(login.indexOf('/static/kit/v4.css') < login.indexOf('/static/kit/balm.css'));
});
