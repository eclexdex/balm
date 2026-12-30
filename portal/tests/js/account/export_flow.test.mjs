/* Account lane, "Export my data": asking, waiting, downloading and the words
 * for a failure (bug scan 2026-11-22, S5). An export that was being built
 * when BALM restarted is no longer run again by itself: the server reports
 * it as failed with the code `interrupted`, and the page says to ask again. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

function installWithHead() {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  return doc;
}

installWithHead();
const account = await import('../../../static/lanes/account/page.js');
const { page, exportFailText } = account;

const flush = () => new Promise((resolve) => setImmediate(resolve));
const SUMMARY = {
  profile: { email: 'member1@synthetic.test', display_name: 'Test Member One', role: 'member' },
  sessions_active: 1, last_export: { state: 'never' },
};

/* Mount the page on "My data" with a scripted server: `statuses` are the
 * answers of the status route, one per poll. */
async function mountExport(t, statuses, { failStart = false } = {}) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const calls = [];
  const api = async (path, opts) => {
    calls.push(`${(opts && opts.method) || 'GET'} ${path}`);
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/export') {
      if (failStart) throw new Error('synthetic refusal');
      return { job_id: 'j_synthetic01' };
    }
    if (path === '/api/account/export/status/j_synthetic01') {
      const next = statuses.shift();
      if (next instanceof Error) throw next;
      return next;
    }
    throw new Error(`unexpected ${path}`);
  };
  const doc = installWithHead();
  const root = page({ api, user: { id: 'u1', role: 'member', email: 'member1@synthetic.test' } });
  doc.body.appendChild(root);
  t.after(() => { account.default.unmount(); root.remove(); });
  await emit(root.querySelectorAll('button').find((b) => b.dataset.tab === 'mydata'), 'click');
  await flush(); await flush();
  const button = (text) => root.querySelectorAll('button').find((b) => b.textContent === text);
  const link = () => root.querySelectorAll('a').find((a) => a.textContent === 'Download the zip');
  const status = () => root.querySelector('.acct-status').textContent;
  const poll = async () => { t.mock.timers.tick(700); await flush(); await flush(); };
  return { root, calls, button, link, status, poll };
}

test('export: the words for a failure name what to do', () => {
  assert.equal(exportFailText('interrupted'),
    'BALM restarted while your export was being built, so the export was stopped. Nothing was changed. Start a new export to get your copy.');
  for (const other of [undefined, null, '', 'DataError: string or blob too big', 'OSError']) {
    assert.equal(exportFailText(other), 'The export could not be built. Nothing was changed; you can try again.');
  }
  // no server detail is ever shown as it came
  assert.doesNotMatch(exportFailText('DataError: string or blob too big'), /DataError|blob/);
});

test('export: asking, waiting, ready, one download', async (t) => {
  const ui = await mountExport(t, [
    { state: 'running', error: null },
    { state: 'ready', error: null, download_href: '/api/account/export/j_synthetic01' },
  ]);
  assert.equal(ui.link().hasAttribute('hidden'), true);
  await emit(ui.button('Start export'), 'click');
  await flush();
  assert.equal(ui.status(), 'Building your export. This can take a minute.');
  assert.equal(ui.button('Start export').hasAttribute('disabled'), true, 'no second export while one is built');
  await ui.poll();
  assert.equal(ui.status(), 'Building your export. This can take a minute.');
  await ui.poll();
  assert.equal(ui.status(), 'Your export is ready. It can be downloaded once.');
  assert.equal(ui.link().hasAttribute('hidden'), false);
  assert.equal(ui.link().getAttribute('href'), '/api/account/export/j_synthetic01');
  assert.equal(ui.link().hasAttribute('download'), true, 'the zip is saved, the page stays');
  await emit(ui.link(), 'click');
  t.mock.timers.tick(0);
  assert.equal(ui.status(), 'Downloaded. Start a new export when you want a fresh copy.');
  assert.equal(ui.link().hasAttribute('hidden'), true, 'the link is gone after its one use');
  assert.equal(ui.button('Start a new export').hasAttribute('disabled'), false);
  assert.deepEqual(ui.calls.filter((c) => c.includes('/export')), [
    'POST /api/account/export',
    'GET /api/account/export/status/j_synthetic01',
    'GET /api/account/export/status/j_synthetic01',
  ]);
});

test('export: "Start a new export" after a download really starts one and shows its link', async (t) => {
  // The request used to be sent while the page stayed on "Downloaded", with no
  // link to the new export (the same after a failure).
  const ui = await mountExport(t, [{ state: 'ready', error: null }, { state: 'ready', error: null }]);
  await emit(ui.button('Start export'), 'click');
  await flush();
  await ui.poll();
  await emit(ui.link(), 'click');
  t.mock.timers.tick(0);
  assert.equal(ui.status(), 'Downloaded. Start a new export when you want a fresh copy.');
  await emit(ui.button('Start a new export'), 'click');
  await flush();
  assert.equal(ui.status(), 'Building your export. This can take a minute.');
  await ui.poll();
  assert.equal(ui.status(), 'Your export is ready. It can be downloaded once.');
  assert.equal(ui.link().hasAttribute('hidden'), false);
  assert.equal(ui.calls.filter((c) => c === 'POST /api/account/export').length, 2);
});

test('export: one that was interrupted by a restart says so and can be asked for again', async (t) => {
  const ui = await mountExport(t, [
    { state: 'running', error: null },
    { state: 'failed', error: 'interrupted', download_href: null },
    { state: 'ready', error: null },
  ]);
  await emit(ui.button('Start export'), 'click');
  await flush();
  await ui.poll();
  await ui.poll();
  assert.match(ui.status(), /^BALM restarted while your export was being built/);
  assert.match(ui.status(), /Start a new export to get your copy\.$/);
  assert.equal(ui.link().hasAttribute('hidden'), true);
  const again = ui.button('Start a new export');
  assert.equal(again.hasAttribute('disabled'), false, 'the person can ask again at once');
  // asking again starts a new one and the old reason is gone
  await emit(again, 'click');
  await flush();
  assert.equal(ui.status(), 'Building your export. This can take a minute.');
  await ui.poll();
  assert.equal(ui.status(), 'Your export is ready. It can be downloaded once.');
});

test('export: any other failure keeps the plain words and never shows the server detail', async (t) => {
  const ui = await mountExport(t, [{ state: 'failed', error: 'OSError: [Errno 28] No space left on device' }]);
  await emit(ui.button('Start export'), 'click');
  await flush();
  await ui.poll();
  assert.equal(ui.status(), 'The export could not be built. Nothing was changed; you can try again.');
  assert.doesNotMatch(ui.root.textContent, /Errno|OSError/);
});

test('export: a refused start and a lost connection while waiting both end in words, not silence', async (t) => {
  const refused = await mountExport(t, [], { failStart: true });
  await emit(refused.button('Start export'), 'click');
  await flush();
  assert.equal(refused.status(), 'The export could not be built. Nothing was changed; you can try again.');
  assert.equal(refused.button('Start a new export').hasAttribute('disabled'), false);
});

test('export: a lost connection while waiting ends in words too', async (t) => {
  const ui = await mountExport(t, [new Error('synthetic network failure')]);
  await emit(ui.button('Start export'), 'click');
  await flush();
  await ui.poll();
  assert.equal(ui.status(), 'The export could not be built. Nothing was changed; you can try again.');
});
