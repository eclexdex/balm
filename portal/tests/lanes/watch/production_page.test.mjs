// Actual server board payload supplied by the full-registry Python API tests.
// DOM mounting only; no server, browser, environment inference or network.
//
// How it is run: tests/core/test_full_registry_lifecycle.py (run_watch_ui) starts
//   node --test tests/lanes/watch/production_page.test.mjs
// with WATCH_BOARD_JSON set to the board the real API just returned, once for
// the prod app and once for the test app, and requires that nothing was skipped.
// A plain `node --test` has no such payload and a made-up one would prove
// nothing, so without it every test here is skipped with the reason below.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../../js/kit/domstub.mjs';
installDom();
const page = (await import('../../../static/lanes/watch/page.js')).default;
const supplied = process.env.WATCH_BOARD_JSON;
const skip = supplied ? false
  : 'needs WATCH_BOARD_JSON (the real /api/watch/board payload): run tests/core/test_full_registry_lifecycle.py';
const actual = supplied ? JSON.parse(supplied) : null;
const buttons = root => root.querySelectorAll('button').filter(b => /demo/i.test(b.textContent));

async function mounted(board, { fail = false } = {}) {
  const calls = [];
  const root = new StubNode('div');
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/watch/board') {
      if (fail) throw new Error('synthetic API failure');
      return board;
    }
    if (path === '/api/watch/summary') return {};
    throw new Error('unexpected write or API: ' + path);
  };
  await page.mount(root, { api });
  return { root, calls };
}

test('real API capability controls actual mounted demo surface', { skip }, async () => {
  assert.equal(typeof actual.demo_enabled, 'boolean');
  const { root, calls } = await mounted(actual);
  if (actual.demo_enabled) {
    assert.equal(buttons(root).length, 1);
    assert.match(buttons(root)[0].getAttribute('aria-label'), /synthetic dev\/test/i);
    assert.match(root.textContent, /synthetic dev\/test demo set/i);
  } else {
    assert.equal(buttons(root).length, 0);
    assert.doesNotMatch(root.textContent, /demo/i);
  }
  assert.ok(calls.every(c => !c.opts.method || c.opts.method === 'GET'));
  assert.equal(calls.filter(c => c.path === '/api/watch/demo-seed').length, 0);
  page.unmount();
});

for (const capability of [undefined, null, false, 'true', 1]) {
  test('missing or non-boolean capability fails closed: ' + String(capability), { skip }, async () => {
    const { root, calls } = await mounted({ ...actual, demo_enabled: capability });
    assert.equal(buttons(root).length, 0);
    assert.doesNotMatch(root.textContent, /demo/i);
    assert.equal(calls.filter(c => c.path === '/api/watch/demo-seed').length, 0);
    page.unmount();
  });
}

test('failed board load never exposes a seed control', { skip }, async () => {
  const { root } = await mounted(actual, { fail: true });
  assert.equal(buttons(root).length, 0);
  assert.doesNotMatch(root.textContent, /demo/i);
  page.unmount();
});

test('pending initial capability never flashes a seed control', { skip }, async () => {
  const root = new StubNode('div');
  let resolveBoard;
  const board = new Promise(resolve => { resolveBoard = resolve; });
  const mount = page.mount(root, { api: path => path.endsWith('/board') ? board : Promise.resolve({}) });
  assert.equal(buttons(root).length, 0);
  assert.doesNotMatch(root.textContent, /demo/i);
  resolveBoard({ ...actual, demo_enabled: false });
  await mount;
  assert.equal(buttons(root).length, 0);
  page.unmount();
});
