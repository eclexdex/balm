/* The BALM chat helper (ERRATA E39): the round button, the chat panel, replies with steps,
 * sources and action buttons, and the errors it says in plain words. Invented data only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom } from '../kit/domstub.mjs';
import { ApiError } from '../../../static/kit/balm.js';
import { COPY, createHelper, mountHelper, para } from '../../../static/shell/helper.js';

const SRC = readFileSync(fileURLToPath(new URL('../../../static/shell/helper.js', import.meta.url)), 'utf8');
const flush = async (n = 5) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };

function setup(reply) {
  const doc = installDom();
  const calls = [];
  const navs = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    if (typeof reply === 'function') return reply(path, opts, calls);
    return reply;
  };
  const helper = createHelper({ api, nav: (p) => navs.push(p), getPage: () => ({ path: '/home', title: 'Home' }), doc });
  doc.body.appendChild(helper.root);
  return { doc, helper, calls, navs };
}

const bots = (helper) => helper.log.children.filter((n) => /\bbot\b/.test(n.getAttribute('class') || ''));

test('the round button opens the chat, which greets once and closes again', () => {
  const { helper } = setup({ reply: 'x' });
  assert.equal(helper.button.getAttribute('aria-label'), COPY.open);
  assert.equal(helper.panel.hasAttribute('hidden'), true);
  helper.button.click();
  assert.equal(helper.panel.hasAttribute('hidden'), false);
  assert.equal(helper.button.getAttribute('aria-expanded'), 'true');
  assert.match(helper.log.textContent, /BALM.s helper/);
  helper.button.click();
  helper.button.click();
  assert.equal(bots(helper).length, 1, 'greets once');
});

test('a message goes to the server with the conversation and the page, and the reply shows its steps, sources and actions', async () => {
  const { helper, calls, navs } = setup({
    reply: 'Your **A1c** is 7.4%.\n\nTry this:\n- more vegetables\n- fewer *sugary* drinks',
    steps: [{ tool: 'my_labs', summary: 'looked at your newest lab results' }, { tool: 'search_literature', summary: 'searched the medical literature' }],
    sources: [{ type: 'paper', pmid: '31097434', title: 'Nutrition therapy', journal: 'Diabetes Care', year: 2019 }],
    actions: [{ type: 'open', path: '/app/labs', label: 'Open Labs' },
      { type: 'fix', fix: 'labs_read_again', id: 'r_1', label: 'Read trend.pdf again', method: 'POST', path: '/api/labs/retry', body: { report_id: 'r_1' } }],
  });
  helper.open();
  await helper.send('What should I eat?');
  assert.deepEqual(calls.find((c) => c.path === '/api/helper/chat'), { path: '/api/helper/chat', method: 'POST',
    body: { messages: [{ role: 'user', content: 'What should I eat?' }], page: { path: '/home', title: 'Home' } } });
  const last = bots(helper).at(-1);
  assert.equal(last.querySelector('strong').textContent, 'A1c');
  assert.equal(last.querySelector('ul').querySelectorAll('li').length, 2);
  assert.match(last.textContent, /What I looked at: looked at your newest lab results · searched the medical literature/);
  assert.match(last.textContent, /Nutrition therapy, Diabetes Care \(2019\), PMID 31097434/);
  assert.deepEqual(navs, [], 'a page opens only when the person presses Open (ERRATA E41)');
  last.querySelector('.helper-action').click();
  assert.deepEqual(navs, ['/app/labs']);
  // the conversation is kept for the next message
  assert.deepEqual(helper.messages.map((m) => m.role), ['user', 'assistant']);
  // a fix runs only when pressed, through the route the server named
  const fix = last.querySelector('.helper-fix');
  assert.equal(fix.textContent, 'Read trend.pdf again');
  assert.equal(calls.filter((c) => c.path === '/api/labs/retry').length, 0, 'nothing runs before the press');
  fix.click();
  await flush();
  assert.deepEqual(calls.at(-1), { path: '/api/labs/retry', method: 'POST', body: { report_id: 'r_1' } });
  assert.match(last.textContent, new RegExp(COPY.fixDone.slice(0, 20)));
});

test('without AI processing it says how to turn it on, and the message can be sent again', async () => {
  const { helper, navs } = setup(() => { throw new ApiError('consent_required', 409, 'ai_processing'); });
  helper.open();
  await helper.send('hello');
  const last = bots(helper).at(-1);
  assert.match(last.textContent, /AI processing/);
  last.querySelector('.helper-action').click();
  assert.deepEqual(navs, ['/app/account']);
  assert.deepEqual(helper.messages, [], 'an unanswered message is not kept as said');
});

test('an unavailable model and a busy helper are said in plain words', async () => {
  for (const [err, text] of [[new ApiError('ai_unavailable', 503, 'down'), COPY.down],
    [new ApiError('rate_limited', 429, 'slow'), COPY.busy], [new ApiError('internal', 500, 'x'), COPY.failed]]) {
    const { helper } = setup(() => { throw err; });
    helper.open();
    await helper.send('hi');
    assert.equal(bots(helper).at(-1).textContent, text);
  }
});

test('New chat forgets the conversation', async () => {
  const { helper } = setup({ reply: 'Hello.' });
  helper.open();
  await helper.send('hi');
  helper.root.querySelector('.helper-new').click();
  assert.deepEqual(helper.messages, []);
  assert.equal(bots(helper).length, 1);
});

test('plain text is turned into paragraphs and lists without HTML', () => {
  installDom();
  const out = para((tag, attrs, ...kids) => {
    const el = document.createElement(tag);
    for (const k of kids.flat()) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  }, 'Lead in:\n- one\n- **two**\n\n## Not a heading\n1. first');
  assert.deepEqual(out.map((n) => n.tagName.toLowerCase()), ['p', 'ul', 'p', 'ul']);
  assert.equal(out[2].textContent, 'Not a heading');
});

test('it mounts once per page', () => {
  const doc = installDom();
  const one = mountHelper({ api: async () => ({}), doc });
  assert.ok(one && doc.body.querySelector('#balm-helper'));
  assert.equal(mountHelper({ api: async () => ({}), doc }), null);
});

test('source guards: no innerHTML, no storage, no direct network, no outside address', () => {
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  for (const bad of [/innerHTML/, /outerHTML/, /insertAdjacentHTML/, /localStorage/, /sessionStorage/, /indexedDB/,
    /\bfetch\(/, /XMLHttpRequest/, /WebSocket/, /https?:\/\//, /\.style\b/, /\beval\(/, /new Function/]) {
    assert.ok(!bad.test(code), `forbidden pattern ${bad}`);
  }
});

/* ---------------- ERRATA E40: live steps, saved chats, citations, talk to a person ---------------- */
function setup2(routes, extra = {}) {
  const doc = installDom();
  const calls = [];
  const navs = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    const r = routes[`${opts.method || 'GET'} ${path}`];
    if (r instanceof Error) throw r;
    return typeof r === 'function' ? r(opts) : (r === undefined ? {} : r);
  };
  const helper = createHelper({ api, nav: (p) => navs.push(p), getPage: () => ({ path: '/app/labs', title: 'Labs' }), doc, ...extra });
  doc.body.appendChild(helper.root);
  return { doc, helper, calls, navs };
}

test('steps show as they arrive, and the chat is kept on the server under one id', async () => {
  const seen = [];
  let release;
  const apiStream = async (path, opts) => {
    seen.push(opts.body);
    opts.onEvent({ type: 'step', state: 'start', tool: 'my_labs', label: 'Looking at your lab results' });
    opts.onEvent({ type: 'step', state: 'done', tool: 'my_labs', summary: 'looked at your newest lab results' });
    opts.onEvent({ type: 'step', state: 'start', tool: 'search_literature', label: 'Searching the medical literature' });
    if (seen.length === 1) await new Promise((r) => { release = r; }); // hold the first answer open
    return { type: 'done', reply: 'Your A1c was 7.4% [S1].', steps: [{ summary: 'looked at your newest lab results' }],
      sources: [{ key: 'S1', type: 'record', card: 'labs', title: 'Hemoglobin A1c', date: '2026-10-01', href: '/app/labs#open=fact:f1' }],
      actions: [], checked: { statements: 1, dropped: 0 }, thread_id: 'aaaabbbbccccdddd', saved: true };
  };
  const { helper, navs } = setup2({}, { apiStream });
  helper.open();
  const sent = helper.send('How is my A1c?');
  await flush();
  const waiting = helper.log.querySelector('.waiting');
  assert.equal(waiting.querySelector('.helper-thinking').textContent, 'Searching the medical literature');
  assert.match(waiting.textContent, /looked at your newest lab results/);
  release();
  await sent;
  assert.equal(helper.threadId, 'aaaabbbbccccdddd');
  const last = bots(helper).at(-1);
  const cite = last.querySelector('.helper-cite');
  assert.equal(cite.textContent, '1');
  cite.click();
  assert.deepEqual(navs, ['/app/labs#open=fact:f1'], 'a citation opens the record it came from');
  assert.match(last.textContent, new RegExp(COPY.checked));
  assert.match(last.textContent, /From your records.*Hemoglobin A1c \(2026-10-01\)/);
  await helper.send('And my LDL?');
  assert.equal(seen[1].thread_id, 'aaaabbbbccccdddd', 'the next message continues the same saved chat');
});

test('saved chats are listed, reopened with their links, and deleted after asking', async () => {
  let asked = 0;
  const { helper, calls } = setup2({
    'GET /api/helper/threads': { threads: [{ id: '1111222233334444', title: 'How is my A1c?', updated: '2026-11-24T05:00:00Z', messages: 2 }], saving: true },
    'GET /api/helper/threads/1111222233334444': { id: '1111222233334444', messages: [
      { role: 'user', content: 'How is my A1c?' },
      { role: 'assistant', content: 'It was 7.4% [S1].', sources: [{ key: 'S1', type: 'record', card: 'labs', title: 'Hemoglobin A1c', href: '/app/labs' }] }] },
    'DELETE /api/helper/threads/1111222233334444': { deleted: '1111222233334444' },
  }, { confirm: async () => { asked += 1; return true; } });
  helper.open();
  await helper.showChats();
  assert.equal(helper.list.hasAttribute('hidden'), false);
  assert.match(helper.list.textContent, /How is my A1c\?/);
  await helper.openThread('1111222233334444');
  assert.equal(helper.threadId, '1111222233334444');
  assert.deepEqual(helper.messages.map((m) => m.role), ['user', 'assistant']);
  assert.ok(bots(helper).at(-1).querySelector('.helper-cite'), 'a reopened reply keeps its citation');
  await helper.showChats();
  helper.list.querySelector('.helper-thread-delete').click();
  await flush();
  assert.equal(asked, 1);
  assert.ok(calls.some((c) => c.method === 'DELETE'));
  assert.equal(helper.threadId, null, 'deleting the open chat starts a new one');
});

test('when chats are not saved, the list says why', async () => {
  const { helper } = setup2({ 'GET /api/helper/threads': { threads: [], saving: false } });
  helper.open();
  await helper.showChats();
  assert.match(helper.list.textContent, /storing data is off/);
});

test('talk to a person sends the words, and the chat only when ticked; the answer shows with a dot until seen', async () => {
  const unread = { requests: [{ id: 'x', text: 'It still fails', unread: true, replies: [{ by: 'BALM support', text: 'I fixed it for you.' }] }] };
  let support = { requests: [] };
  const { helper, calls } = setup2({
    'GET /api/helper/support': () => support,
    'POST /api/helper/chat': { reply: 'Try Read again.' },
    'POST /api/helper/support': { id: 'x' },
    'POST /api/helper/support/seen': { marked: 1 },
  });
  helper.open();
  await helper.send('My upload failed');
  helper.showPersonForm();
  const form = helper.log.querySelector('.person');
  form.querySelector('.helper-person-text').value = 'It still fails';
  assert.equal(form.querySelector('.helper-person-chat').checked, true);
  form.querySelector('.helper-person-send').click();
  await flush();
  const sent = calls.find((c) => c.path === '/api/helper/support' && c.method === 'POST');
  assert.equal(sent.body.text, 'It still fails');
  assert.equal(sent.body.include_chat, true);
  assert.deepEqual(sent.body.messages.map((m) => m.role), ['user', 'assistant']);
  assert.match(helper.log.textContent, /Sent\. Someone from BALM will answer here/);
  // later: an answer arrives
  support = unread;
  await helper.checkSupport({ show: false });
  assert.equal(helper.unread, 1);
  assert.equal(helper.root.querySelector('.helper-dot').hasAttribute('hidden'), false);
  await helper.checkSupport({ show: true });
  assert.match(helper.log.textContent, /BALM support answered you:.*I fixed it for you\./);
  assert.ok(calls.some((c) => c.path === '/api/helper/support/seen'));
  assert.equal(helper.unread, 0);
});

test('a person request with the box unticked carries no chat', async () => {
  const { helper, calls } = setup2({ 'POST /api/helper/chat': { reply: 'ok' }, 'POST /api/helper/support': { id: 'y' } });
  helper.open();
  await helper.send('hello');
  helper.showPersonForm();
  const form = helper.log.querySelector('.person');
  form.querySelector('.helper-person-text').value = 'Billing question';
  form.querySelector('.helper-person-chat').checked = false;
  form.querySelector('.helper-person-send').click();
  await flush();
  const sent = calls.find((c) => c.path === '/api/helper/support' && c.method === 'POST');
  assert.equal(sent.body.include_chat, false);
  assert.equal(sent.body.messages, undefined);
});
