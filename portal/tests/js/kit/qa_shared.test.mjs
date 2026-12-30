/* Shared fixes from the 2026-11-09 card QA pass: kit stylesheet + shell wiring pins.
 * These are source pins (the kit's DOM stub has no CSS engine); each one names
 * the defect it guards so a later tidy-up does not quietly bring it back. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseRules } from './v4brand.mjs';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');
const read = (p) => readFileSync(join(ROOT, p), 'utf8');
const css = read('static/kit/balm.css');
const rules = parseRules(css);
const decl = (selector) => {
  const start = css.indexOf(`${selector} {`);
  assert.ok(start >= 0, `rule "${selector}" present in balm.css`);
  return css.slice(start, css.indexOf('}', start) + 1);
};

test('QR box: a light ground in both themes, with a quiet zone', () => {
  const box = decl('.qr-box');
  assert.match(box, /background: var\(--paper\)/, 'paper is light in the dark theme too');
  assert.equal(/background: var\(--(raised|surface|bg|sunken)\)/.test(box), false, 'never a surface that turns dark');
  assert.match(box, /padding: var\(--sp-6\)/);
  const v4 = read('static/kit/v4.css');
  const papers = [...v4.matchAll(/--paper:\s*oklch\(([\d.]+)/g)].map((m) => Number(m[1]));
  assert.ok(papers.length >= 2 && papers.every((l) => l > 0.85), `--paper stays light in every theme (${papers})`);
});

test('.select keeps the browser dropdown arrow', () => {
  const sel = rules.filter((r) => r.selector === '.select');
  assert.ok(sel.length >= 1);
  for (const r of sel) {
    assert.equal(r.props.has('appearance'), false, 'appearance: none hid the arrow with nothing drawn in its place');
    assert.equal(r.props.has('background-image'), false);
  }
});

test('.card pads content it holds directly, as lightly as a single class', () => {
  const rule = decl('.card:where(:not(:has(> .card-head, > .card-body)))');
  assert.match(rule, /padding: 14px 16px/);
  assert.match(decl('.card-body'), /padding: 14px 16px/, 'same padding as a card body');
});

test('a plain <details><summary> shows that it opens; lanes can replace the marker', () => {
  assert.match(css, /:where\(#view details > summary:not\(:has\(\.chev\)\)\)::before \{ content: "\\25B8"/);
  assert.match(css, /:where\(#view details\[open\] > summary:not\(:has\(\.chev\)\)\)::before \{ content: "\\25BE"/);
  // v4.css still owns `details > summary` itself (E10): balm.css must not restate it
  assert.equal(rules.some((r) => r.selector === 'details > summary'), false);
  // the library draws its own marker after the words: exactly one marker there
  assert.match(read('static/lanes/library/page.css'), /\.lane-library \.lib-options summary::before \{ content: none; \}/);
});

test('lane h1 styling leaves the doctor sheet title to v4.css', () => {
  assert.match(css, /\.lane-page h1:where\(:not\(\.dsheet h1\)\) \{/);
  assert.equal(/\.lane-page h1 \{/.test(css), false, 'the bare rule painted the sheet title near-white on paper');
  assert.match(read('static/kit/v4.css'), /\.dsheet h1 \{[^}]*color: var\(--paper-ink\)/);
});

test('the account menu shows the name as written, not in capitals', () => {
  const title = decl('.menu-pop .menu-title');
  assert.equal(/text-transform/.test(title), false);
  assert.equal(/letter-spacing/.test(title), false);
});

test('quiet home rows give the source + as-of line the whole row width', () => {
  assert.match(decl('.tile.tile-quiet'), /display: grid; grid-template-columns: auto minmax\(0, 1fr\) auto/);
  const foot = decl('.tile.tile-quiet .tile-foot');
  assert.match(foot, /grid-column: 2 \/ -1/);
  assert.equal(/nowrap|overflow: hidden/.test(foot), false, 'it was cut to "Imagi…"');
});

test('E10 holds: balm.css restates none of the V4-owned shell selectors', () => {
  for (const owned of ['.rail', '.rail-head', '.sw-close', '.toast', '.guide', '.eyebrow', '.dsheet h1']) {
    assert.equal(rules.some((r) => r.selector === owned), false, owned);
  }
});

test('shell wiring: Escape gives focus back, the drawer traps Tab, expiry keeps the page', () => {
  const app = read('static/shell/app.js');
  assert.match(app, /if \(e\.key === 'Escape'\) \{ closeAllMenus\(null, \{ restoreFocus: true \}\); closeRail\(\); \}/);
  assert.match(app, /else trapRailTab\(e\);/);
  assert.match(app, /if \(e\.key !== 'Tab' \|\| !rail \|\| !rail\.classList\.contains\('open'\)\) return;/, 'only while the rail is a drawer');
  assert.match(app, /window\.location\.assign\(loginUrl\(\)\);/, 'a timed-out session returns to this card after sign-in');
  assert.match(app, /document\.title = pageTitle\(res, state\.titles\);/);
  assert.equal(/BALM — \$\{[^}]*res\.id/.test(app), false, 'no raw lane id in the browser title');
  // ERRATA E12 pin (also in onboard_glue.test.js)
  assert.ok(app.includes("link('Literature team', '/app/lit-team'"));
  assert.equal(/could not be loaded\$\{|\$\{res\.module\}\)|String\(e && e\.message/.test(app), false, 'no module path or exception text on a page');
});

test('sign-in page: number pad for app codes, text for recovery codes; no server text shown', () => {
  const login = read('static/shell/login.js');
  assert.match(login, /inputmode: rec \? 'text' : 'numeric'/);
  assert.match(login, /autocomplete: rec \? 'off' : 'one-time-code'/);
  assert.equal(/message: e\.message/.test(login), false, 'raw server messages must go through loginMessage()');
  assert.equal((login.match(/loginMessage\(e, '/g) || []).length, 4, 'invite, credentials, code and enrol failures are all mapped');
  assert.match(login, /window\.location\.assign\(landingPath\(machine\.onboardingState, window\.location\.search\)\);/);
});
