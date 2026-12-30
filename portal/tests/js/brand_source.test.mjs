/* Actual source identity and rendered-brand regressions. No production APIs or telemetry. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { checkV4Brand, parseRules } from './kit/v4brand.mjs';
import * as W from '../../static/shell/welcome_opening.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '../..');
const read = (name) => readFileSync(join(ROOT, name));
const text = (name) => read(name).toString('utf8');
const digest = (value) => createHash('sha256').update(value).digest('hex');
const MASTER = '/static/brand/brand-hero.png';
const WORDING = 'OPERATION / TREE OF LIFE / GENOMICS • EVIDENCE • BALM';

test('public canonical PNG is the exact supplied RGB master, not a replacement or external URL', () => {
  const data = read(MASTER.slice(1));
  assert.equal(digest(data), '4f3d712a4445531b109d4e4a9bcaaf2e9cd9301090a787207f3111df6514655f');
  assert.equal(data.subarray(1, 4).toString(), 'PNG');
  assert.equal(data.readUInt32BE(16), 1024); assert.equal(data.readUInt32BE(20), 1024);
  assert.equal(data[24], 8); assert.equal(data[25], 2, 'RGB, no retouched alpha mask');
});

test('welcome visibly binds the FULL canonical image and all original wording, not the compact vector', () => {
  // The welcome stage is the sign-on opening (static/shell/welcome_opening.js); what it draws,
  // and that reduced motion gives the still scene, is pinned in tests/js/shell/welcome_opening.test.mjs.
  // The earlier animated mark (onboard_art.js) is gone and nothing may bring it back.
  assert.equal(W.MASTER, MASTER);
  assert.ok(W.MASTER_ALT.startsWith(WORDING), 'accessible identity preserves original wording');
  const opening = text('static/shell/welcome_opening.js');
  assert.match(opening, /src: MASTER, width: '1024', height: '1024', alt: MASTER_ALT/, 'the whole 1024px master, not a crop');
  const app = text('static/shell/app.js');
  assert.match(app, /import \{ mountWelcomeOpening \} from '\.\/welcome_opening\.js';/);
  assert.match(app, /const art = engines\.art \|\| mountWelcomeOpening;/);
  assert.doesNotMatch(app, /onboard_art|startOnboardArt/);
  for (const gone of ['static/shell/onboard_art.js', 'static/kit/onboard-art.css']) {
    assert.equal(existsSync(join(ROOT, gone)), false, gone);
    assert.ok(!text('deploy/release-paths.txt').split('\n').includes(gone), `${gone} is not shipped`);
  }
});

test('favicon is the measured source-emblem raster crop, not an invented SVG tree', () => {
  const mark = text('static/kit/mark.svg');
  const embedded = mark.match(/href="data:image\/png;base64,([A-Za-z0-9+/=\s]+)"/);
  assert.ok(embedded, 'self-contained raster required for SVG-as-image favicon');
  assert.equal(digest(Buffer.from(embedded[1], 'base64')), '979d29cea3a8d6a9f1f295cf7ff00e5267328120ae3caf8a354bcfa9f51a1108');
  assert.doesNotMatch(mark, /<path|<circle|<script|<foreignObject|<filter/);
});

test('signup/enrollment uses a full original-image hero, and login has no animated delay', () => {
  const src = text('static/shell/login.js');
  assert.ok(src.includes(MASTER), 'login must load real master');
  assert.ok(src.includes('balm-logo-hero'), 'signup and enrollment need the visible hero');
  assert.ok(src.includes(WORDING), 'accessible identity preserves original wording');
  assert.ok(src.includes('/static/kit/balm-logo.css'));
  assert.doesNotMatch(src, /startOnboardArt|requestAnimationFrame|setInterval/);
  assert.match(src, /machine.state === 'invite'.*machine.state === 'enroll'.*machine.state === 'recovery'/);
});

test('scoped logo layer exists, is loaded by shell, preserves V4 and never repaints original', () => {
  assert.ok(existsSync(join(ROOT, 'static/kit/balm-logo.css')));
  const css = text('static/kit/balm-logo.css').replace(/\/\*[\s\S]*?\*\//g, '');
  assert.ok(text('static/shell/app.js').includes('/static/kit/balm-logo.css'));
  assert.equal(checkV4Brand(ROOT), true);
  for (const rule of parseRules(css)) assert.match(rule.selector, /^(?:\.balm-logo-|\.oa-root\.balm-logo-)/, rule.selector);
  assert.doesNotMatch(css, /(?:filter|mix-blend-mode|backdrop-filter)\s*:|@import|@font-face|https?:|animation\s*:/);
  assert.doesNotMatch(css, /--(?:bg|ink|resin|brand-mark|font-doc)\s*:/, 'no inherited V4 token override');
});
