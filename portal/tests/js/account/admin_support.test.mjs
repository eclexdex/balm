/* The admin console's Support tab (ERRATA E40): requests sent from the chat helper, the
 * chat only when the person included it, and answers that go back to them. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit } from './native_dom_fixture.mjs';

installNativeDom();
const admin = await import('../../../static/lanes/account/admin.js');
const flush = () => new Promise((resolve) => setImmediate(resolve));

async function mountSupport(t) {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  const calls = [];
  const requests = [
    { id: 'aaaa111122223333', status: 'open', created: '2026-11-24T05:00:00Z', text: 'My report still fails',
      page: { path: '/app/labs', title: 'Labs' }, replies: [], chat_included: true,
      chat: [{ role: 'user', content: 'Why did it fail?' }, { role: 'assistant', content: 'Try Read again.' }],
      from: { id: 'u1', name: 'Pat Example', email: 'pat@example.test' } },
    { id: 'bbbb111122223333', status: 'closed', created: '2026-11-23T05:00:00Z', text: 'Old question',
      page: {}, replies: [{ by: 'BALM support', text: 'Done.' }], chat_included: false, chat: [],
      from: { id: 'u2', name: '', email: 'sam@example.test' } },
  ];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    if (path === '/api/admin/users') return { users: [] };
    if (path === '/api/helper/support/inbox') return { requests, open: 1 };
    if (path === '/api/helper/support/aaaa111122223333/reply') return { ...requests[0], status: opts.body.close ? 'closed' : 'answered' };
    throw new Error(`unexpected request: ${path}`);
  };
  const root = admin.page({ api, user: { id: 'a1', role: 'admin' } });
  doc.body.appendChild(root);
  t.after(() => root.remove());
  await flush();
  await emit(root.querySelectorAll('button').find((b) => b.getAttribute('data-tab') === 'support'), 'click');
  await flush(); await flush();
  const cards = () => root.querySelectorAll('div').filter((d) => d.getAttribute('data-role') === 'support-request');
  return { root, calls, cards };
}

test('the Support tab lists requests with who sent them, the included chat, and a way to answer', async (t) => {
  const f = await mountSupport(t);
  const [open, closed] = f.cards();
  assert.match(open.textContent, /Pat Example/);
  assert.match(open.textContent, /My report still fails/);
  assert.match(open.textContent, /Their chat \(2 messages\)/);
  assert.match(closed.textContent, /They did not include the chat\./);
  assert.equal(closed.querySelectorAll('textarea').length, 0, 'a closed request takes no answer');
  open.querySelector('textarea').value = 'I re-read it for you.';
  await emit(open.querySelectorAll('button').find((b) => b.textContent === 'Send answer'), 'click');
  await flush(); await flush();
  const sent = f.calls.find((c) => c.method === 'POST');
  assert.deepEqual(sent, { path: '/api/helper/support/aaaa111122223333/reply', method: 'POST', body: { text: 'I re-read it for you.' } });
});

test('an empty answer is not sent', async (t) => {
  const f = await mountSupport(t);
  const [open] = f.cards();
  await emit(open.querySelectorAll('button').find((b) => b.textContent === 'Send answer'), 'click');
  await flush();
  assert.equal(f.calls.filter((c) => c.method === 'POST').length, 0);
  assert.match(open.textContent, /Write an answer first\./);
});
