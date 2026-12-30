/* The chat helper panel, fix round E41 (bug hunt of 24 November 2026): a late answer
 * stays with its own chat, opening a page waits for a press, saved chats with storing
 * off and past 200, every support answer and withdrawing a request, the toasts above
 * the button. Invented data only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom } from '../kit/domstub.mjs';
import { COPY, createHelper } from '../../../static/shell/helper.js';

const CSS = readFileSync(fileURLToPath(new URL('../../../static/shell/helper.css', import.meta.url)), 'utf8');
const flush = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };
const bots = (helper) => helper.log.children.filter((n) => /\bbot\b/.test(n.getAttribute('class') || ''));

function setup(route, extra = {}) {
  const doc = installDom();
  const calls = [];
  const navs = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    return route(path, opts, calls);
  };
  const helper = createHelper({ api, nav: (p) => navs.push(p), getPage: () => ({ path: '/home', title: 'Home' }), doc, ...extra });
  doc.body.appendChild(helper.root);
  return { doc, helper, calls, navs };
}

const THREADS = {
  aaaaaaaaaaaaaaaa: { id: 'aaaaaaaaaaaaaaaa', title: 'Chat A', messages: [
    { role: 'user', content: 'A: about my knee' }, { role: 'assistant', content: 'A: rest it.' }] },
  bbbbbbbbbbbbbbbb: { id: 'bbbbbbbbbbbbbbbb', title: 'Chat B', messages: [
    { role: 'user', content: 'B: about my sleep' }, { role: 'assistant', content: 'B: keep a routine.' }] },
};

function chatRoute(held) {
  return (path, opts, calls) => {
    if (path === '/api/helper/support') return { requests: [], unread: 0 };
    if (path.startsWith('/api/helper/threads/') && (opts.method || 'GET') === 'GET') return THREADS[decodeURIComponent(path.split('/').pop())];
    if (path.startsWith('/api/helper/threads/')) return { deleted: path.split('/').pop() };
    if (path.startsWith('/api/helper/threads')) return { saving: true, threads: Object.values(THREADS), more: false };
    if (path === '/api/helper/chat') {
      if (calls.filter((c) => c.path === '/api/helper/chat').length === 1) {
        return new Promise((resolve, reject) => { held.release = (d) => resolve(d); held.fail = (e) => reject(e); });
      }
      return { reply: 'ok', thread_id: opts.body.thread_id, steps: [], actions: [], sources: [] };
    }
    return {};
  };
}

/* ---------- 14 / 13: a late answer stays with the chat it was asked in ---------- */
test('a chat opened while an answer is on its way keeps its own words and id', async () => {
  const held = {};
  const { helper, calls } = setup(chatRoute(held));
  helper.open();
  await helper.openThread('aaaaaaaaaaaaaaaa');
  const pending = helper.send('A: and swelling?');
  await flush();
  assert.equal(helper.busy, true);
  await helper.showChats();
  await helper.openThread('bbbbbbbbbbbbbbbb');
  held.release({ reply: 'A: ice helps too.', thread_id: 'aaaaaaaaaaaaaaaa', steps: [], actions: [], sources: [] });
  await pending;
  assert.equal(helper.busy, false);
  assert.equal(helper.threadId, 'bbbbbbbbbbbbbbbb');
  assert.deepEqual(helper.messages.map((m) => m.content), ['B: about my sleep', 'B: keep a routine.']);
  assert.doesNotMatch(helper.log.textContent, /ice helps/, 'chat A\'s answer is not drawn in chat B');
  await helper.send('B: what about naps?');
  const last = calls.filter((c) => c.path === '/api/helper/chat').at(-1).body;
  assert.equal(last.thread_id, 'bbbbbbbbbbbbbbbb');
  assert.deepEqual(last.messages.map((m) => m.content), ['B: about my sleep', 'B: keep a routine.', 'B: what about naps?']);
});

test('a chat deleted while its answer is on its way does not get the late answer', async () => {
  const held = {};
  const { helper } = setup(chatRoute(held), { confirm: async () => true });
  helper.open();
  await helper.openThread('aaaaaaaaaaaaaaaa');
  const pending = helper.send('A: and swelling?');
  await flush();
  await helper.showChats();
  helper.list.querySelector('.helper-thread-delete').click();
  await flush();
  assert.equal(helper.threadId, null);
  held.release({ reply: 'A: ice helps too.', thread_id: null, saved: false, steps: [], actions: [], sources: [] });
  await pending;
  assert.deepEqual(helper.messages, []);
  assert.doesNotMatch(helper.log.textContent, /ice helps/);
  assert.equal(helper.busy, false);
});

test('a failure for a chat that is no longer shown takes nothing away from the chat on screen', async () => {
  const held = {};
  const { helper } = setup(chatRoute(held));
  helper.open();
  await helper.openThread('aaaaaaaaaaaaaaaa');
  const pending = helper.send('A: and swelling?');
  await flush();
  await helper.openThread('bbbbbbbbbbbbbbbb');
  held.fail(Object.assign(new Error('down'), { code: 'ai_unavailable' }));
  await pending;
  assert.deepEqual(helper.messages.map((m) => m.content), ['B: about my sleep', 'B: keep a routine.']);
});

/* ---------- 25: a page opens only when the person presses Open ---------- */
test('a reply that offers a page shows an Open button and goes nowhere by itself', async () => {
  const { helper, navs } = setup((path) => (path === '/api/helper/chat'
    ? { reply: 'Your medicines are on the Medications card.', steps: [], sources: [],
      actions: [{ type: 'open', path: '/app/meds', label: 'Open Medications' }] }
    : {}));
  helper.open();
  await helper.send('Take me to my medicines');
  assert.deepEqual(navs, [], 'nothing opens before the press');
  const open = bots(helper).at(-1).querySelector('.helper-action');
  assert.equal(open.textContent, 'Open Medications');
  open.click();
  assert.deepEqual(navs, ['/app/meds']);
});

/* ---------- 12 / 21: saved chats with storing off, and past the first page ---------- */
test('with storing off, saved chats are still listed under a note that new ones are not saved', async () => {
  const { helper } = setup((path) => (path === '/api/helper/threads'
    ? { saving: false, more: false, threads: [{ id: 'aaaaaaaaaaaaaaaa', title: 'About my knee', updated: '2026-11-24T05:00:00Z', messages: 2 }] }
    : {}));
  helper.open();
  await helper.showChats();
  assert.match(helper.list.textContent, new RegExp(COPY.chatsOff.slice(0, 30)));
  assert.match(helper.list.textContent, /About my knee/);
  assert.ok(helper.list.querySelector('.helper-thread-delete'), 'it can be deleted');
});

test('older chats past the first page are listed on request', async () => {
  const page = (from, n) => Array.from({ length: n }, (_, i) => ({ id: `${String(from + i).padStart(16, '0')}`, title: `Chat ${from + i}`, updated: '2026-11-24T05:00:00Z', messages: 2 }));
  const { helper, calls } = setup((path) => {
    if (path === '/api/helper/threads') return { saving: true, more: true, threads: page(0, 200) };
    if (path === '/api/helper/threads?offset=200') return { saving: true, more: false, threads: page(200, 5) };
    return {};
  });
  helper.open();
  await helper.showChats();
  assert.equal(helper.list.querySelectorAll('.helper-thread').length, 200);
  const more = helper.list.querySelector('.helper-more');
  assert.equal(more.textContent, COPY.chatsMore);
  more.click();
  await flush();
  assert.ok(calls.some((c) => c.path === '/api/helper/threads?offset=200'));
  assert.equal(helper.list.querySelectorAll('.helper-thread').length, 205);
  assert.equal(helper.list.querySelector('.helper-more'), null);
});

/* ---------- 15: every support answer, a list of requests, withdrawing one ---------- */
function supportRoute(state) {
  return (path, opts) => {
    const method = opts.method || 'GET';
    if (path === '/api/helper/support' && method === 'GET') return { requests: state.requests };
    if (path === '/api/helper/support/seen') { state.seen.push(opts.body); for (const r of state.requests) r.unread = false, r.unseen = 0; return { marked: 1 }; }
    if (path.startsWith('/api/helper/support/') && method === 'DELETE') {
      state.deleted.push(path.split('/').pop());
      state.requests = state.requests.filter((r) => r.id !== path.split('/').pop());
      return { deleted: path.split('/').pop() };
    }
    return {};
  };
}

test('two answers given before the panel was opened are both shown, and stay readable', async () => {
  const state = { seen: [], deleted: [], requests: [{ id: 'aaaaaaaaaaaaaaaa', text: 'SYNTHETIC my upload fails', status: 'answered',
    unread: true, unseen: 2, replies: [{ by: 'BALM support', text: 'SYNTHETIC first answer: rename the file' },
      { by: 'BALM support', text: 'SYNTHETIC second answer: then press Read again' }] }] };
  const { helper } = setup(supportRoute(state));
  await helper.checkSupport({ show: true });
  assert.match(helper.log.textContent, /first answer/);
  assert.match(helper.log.textContent, /second answer/);
  assert.deepEqual(state.seen, [{ seen: { aaaaaaaaaaaaaaaa: 2 } }], 'the page says which answers it showed');
  // later (another page load): the answers are no longer new, but the person form lists the request with both
  const again = setup(supportRoute(state), { confirm: async () => true });
  await again.helper.checkSupport({ show: true });
  assert.doesNotMatch(again.helper.log.textContent, /BALM support answered you/);
  again.helper.showPersonForm();
  await flush();
  const listed = again.helper.log.querySelector('.helper-requests');
  assert.match(listed.textContent, /my upload fails/);
  assert.match(listed.textContent, /first answer.*second answer/);
  listed.querySelector('.helper-request-delete').click();
  await flush();
  assert.deepEqual(state.deleted, ['aaaaaaaaaaaaaaaa']);
  assert.equal(again.helper.log.querySelector('.helper-request'), null);
});

test('only the newest answers are shown as new when an older one was seen before', async () => {
  const state = { seen: [], deleted: [], requests: [{ id: 'bbbbbbbbbbbbbbbb', text: 'SYNTHETIC question', status: 'answered',
    unread: true, unseen: 1, replies: [{ by: 'BALM support', text: 'SYNTHETIC old answer' }, { by: 'BALM support', text: 'SYNTHETIC new answer' }] }] };
  const { helper } = setup(supportRoute(state));
  await helper.checkSupport({ show: true });
  assert.match(helper.log.textContent, /new answer/);
  assert.doesNotMatch(helper.log.textContent, /old answer/);
});

/* ---------- 24: the toasts sit above the round button ---------- */
test('the toasts are lifted above the round button, so their Dismiss button can be pressed', () => {
  const fab = CSS.match(/\.balm-helper\s*\{[^}]*bottom:\s*(\d+)px/);
  const size = CSS.match(/\.helper-fab\s*\{[^}]*height:\s*(\d+)px/);
  const lift = CSS.match(/\.toast-region\s*\{[^}]*bottom:\s*(\d+)px/);
  assert.ok(fab && size && lift, 'helper.css places the toast region');
  assert.ok(Number(lift[1]) >= Number(fab[1]) + Number(size[1]) + 8, `toasts at ${lift[1]}px clear the button`);
});
