/* One-time secret display: the secret is rendered once and never re-rendered. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './dom.mjs';

installDom();
const { oneTimeSecret, codesPanel } = await import('../../../static/lanes/account/page.js');

test('render returns the SAME node on every call — never a re-render', () => {
  const ot = oneTimeSecret('invite-token-abc');
  const n1 = ot.render();
  const n2 = ot.render();
  const n3 = ot.render();
  assert.equal(n1, n2);
  assert.equal(n2, n3);
});

test('the secret text node keeps its identity across renders and updates', () => {
  const ot = oneTimeSecret('sekret-123');
  const node = ot.render();
  const before = node.querySelector('.secret-value');
  ot.render();
  const after = node.querySelector('.secret-value');
  assert.equal(before, after);
  assert.equal(before.textContent, 'sekret-123');
});

test('dismiss drops the secret permanently — no API can bring it back', () => {
  const ot = oneTimeSecret('gone-after-this');
  const node = ot.render();
  ot.dismiss();
  assert.equal(ot.dismissed, true);
  assert.ok(!node.textContent.includes('gone-after-this'));
  // repeated renders must not resurrect the value
  assert.equal(ot.render(), node);
  assert.ok(!node.textContent.includes('gone-after-this'));
});

test('copy updates the note and reports through onCopy', async () => {
  let saw = null;
  const ot = oneTimeSecret('copy-me-token', { onCopy: (ok, value) => { saw = { ok, value }; } });
  ot.render();
  await ot.copy();
  assert.deepEqual(saw, { ok: false, value: 'copy-me-token' }); // no clipboard in node
  assert.equal(ot.state.copied, false);
});

test('copy succeeds when a clipboard is present', async () => {
  const wrote = [];
  Object.defineProperty(globalThis, 'navigator', {
    value: { clipboard: { writeText: async (t) => { wrote.push(t); } } },
    configurable: true,
  });
  const ot = oneTimeSecret('clipboard-token');
  ot.render();
  await ot.copy();
  assert.deepEqual(wrote, ['clipboard-token']);
  assert.equal(ot.state.copied, true);
  delete globalThis.navigator;
});

test('codesPanel lists every code inside the one-time panel', () => {
  const codes = ['AAAA-BBBB-CCCC', 'DDDD-EEEE-FFFF', 'GGGG-HHHH-IIII'];
  const panel = codesPanel(codes);
  const items = panel.node.querySelectorAll('.codes-list li');
  assert.equal(items.length, 3);
  assert.equal(items[0].textContent, 'AAAA-BBBB-CCCC');
  assert.ok(panel.node.textContent.includes('Shown once'));
  assert.equal(typeof panel.secret.dismiss, 'function');
});

test('a dismissed codes panel never re-shows any code', () => {
  const panel = codesPanel(['ZZZZ-YYYY-XXXX']);
  panel.secret.dismiss();
  assert.ok(!panel.node.textContent.includes('ZZZZ-YYYY-XXXX'));
});
