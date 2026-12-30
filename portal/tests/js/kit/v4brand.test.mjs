/* ERRATA E10 brand law: v4.css verbatim + loaded first, balm.css append-only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkV4Brand, parseRules, customPropNames, COMPLEMENT_ALLOWLIST, ROOT } from './v4brand.mjs';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

test('original V4 prefix is byte-identical, approved named append is pinned, V4 loads first; balm.css is append-only', () => {
  assert.equal(checkV4Brand(ROOT), true);
});

test('parser sanity: rules, selectors and custom properties are extracted', () => {
  const rules = parseRules('/* c */ .a, .b { color: red; padding: 1px } @media (x) { .c { margin: 0 } }');
  assert.deepEqual(rules.map((r) => r.selector), ['.a', '.b', '.c']);
  assert.deepEqual([...rules[0].props].sort(), ['color', 'padding']);
  assert.deepEqual([...customPropNames(':root { --a: 1px; --b: 2px } .x { color: var(--a) }')].sort(), ['--a', '--b']);
});

test('the complement allowlist is minimal and documented', () => {
  // :root -> portal-only --sp-*/--fs-* scales; .panel -> §7 padding (V4 .panel
  // declares background/border/radius only). Both are property-disjoint, which
  // checkV4Brand enforces mechanically.
  assert.deepEqual([...COMPLEMENT_ALLOWLIST].sort(), ['.panel', ':root']);
});

test('v4.css carries the V4 brand pieces E10 names (header, mark, word, guide, primary button)', () => {
  const v4 = readFileSync(join(ROOT, 'static/kit/v4.css'), 'utf8');
  for (const pin of [
    '.top {', '.brand .mark', '.brand .word', '.top-actions', '.btn.primary', '.stage-title',
    '.guide .gtext', '.who .av', '.chip {', '.field input', '.tabs [role="tab"]',
  ]) {
    assert.ok(v4.includes(pin), `v4.css missing ${pin}`);
  }
});
