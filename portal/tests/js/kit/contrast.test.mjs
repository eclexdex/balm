/* AA contrast gate over the token pairs (see contrast.mjs). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { audit, contrast, parseTokens } from './contrast.mjs';

test('oklch->contrast sanity: black-ish ink on paper-ish surface is large', () => {
  const r = contrast([0.205, 0.01, 68], [0.984, 0.005, 84]);
  assert.ok(r > 10, `ratio ${r}`);
});

test('balm.css parses into light and dark token sets', async () => {
  const rows = await audit();
  assert.ok(rows.length >= 32);
  const themes = new Set(rows.map((r) => r.theme));
  assert.deepEqual([...themes], ['light', 'dark']);
});

test('every text pair meets WCAG AA (>= 4.5:1) in both themes', async () => {
  const rows = await audit();
  const fails = rows.filter((r) => !r.aa);
  assert.deepEqual(fails.map((f) => `${f.theme}/${f.name}: ${f.ratio.toFixed(2)}`), []);
});
