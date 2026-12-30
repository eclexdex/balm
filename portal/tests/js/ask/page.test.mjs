/* Ask page tests on the browser-strict kit DOM stub (no lane-local stub:
 * tests/js/kit/domstub.mjs). Synthetic data only.
 * Run: node --test tests/js/ask/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/ask/page.js')).default;

const SOURCES = [
  { card: 'visit', title: 'Visits', state: 'searched', records: 3 },
  { card: 'records', title: 'Records', state: 'searched', records: 3 },
  { card: 'labs', title: 'Labs', state: 'searched', records: 2 },
  { card: 'meds', title: 'Medications', state: 'searched', records: 3 },
  { card: 'imaging', title: 'Imaging', state: 'empty', records: 0 },
  { card: 'case', title: 'Cases', state: 'unavailable', records: 0 },
  { card: 'swarm', title: 'Swarm reviews you released', state: 'not_installed', records: 0 },
];
const SOURCE = { key: 'S1', ref: 'visit:visit:v1', card: 'visit', card_title: 'Visits', kind: 'Visit',
  title: 'Visit at Example Valley Clinic with Dr. Sample Rivera', date: '2026-02-03', href: '/app/visit#open=visit:v1',
  ai: false, part: 1, parts: 1, excerpt: 'Reason for the visit: numbness and tingling in the left hand for two weeks' };
const AI_SOURCE = { ...SOURCE, key: 'S2', ref: 'swarm:run:r1', card: 'swarm', card_title: 'Swarm reviews you released',
  kind: 'Swarm review you released', title: 'What could explain the numbness?', date: '2026-10-11', href: '/app/swarm#open=run:r1', ai: true };
const NOTE = 'Written by AI from your own records. It is a summary of what they say, not medical advice.';
const NOW = { level: 'now', categories: ['chest_pain', 'breathing'], headline: 'If this is happening now, call 911 right away.',
  lines: ['Chest pain, trouble breathing … need emergency care now, not a search of records.',
    'BALM cannot help in an emergency. 911 is the emergency number in the United States; anywhere else, call your local emergency number.'],
  asks_records: false };
const turnOf = (over = {}) => ({ id: 'aaaaaaaaaaaaaaaa', thread_id: 'bbbbbbbbbbbbbbbb', outcome: 'answered', asked_at: '2026-11-10T15:38:39+00:00',
  question: 'When did my numbness start?', emergency: null, refusal: null,
  sentences: [{ text: 'The visit of 2026-02-03 lists the reason as numbness and tingling in the left hand for two weeks.', sources: ['S1'] }],
  sources: [SOURCE], missing: [], dropped: { count: 0, reasons: {} }, pointers: [], searched: SOURCES, note: NOTE,
  ai: { used: true, calls: 1 }, follow_up: false, retrieved: 4, text: 'The visit …', ...over });
const overviewOf = (over = {}) => ({ ready: true, consents: { store: true, ai_processing: true, swarm: true }, needs: [],
  sources: SOURCES, records: 11, threads: [], examples: ['When did my numbness start?', 'What did my last MRI say?'],
  limits: { question_max: 600, thread_turns: 12 }, notes: { ai: NOTE, not_in_records: 'Your records here do not say.' },
  today: '2026-11-10', ...over });

const err = (code, status, message = '') => { const e = new Error(message || code); e.code = code; e.status = status; e.message = message; return e; };

/** A small stand-in for /api/ask: answers from `world`, records every call. */
function makeCtx(world = {}) {
  const w = { overview: overviewOf(), screen: { emergency: null, refusal: null }, answer: { turn: turnOf(), thread_id: 'bbbbbbbbbbbbbbbb', saved: true },
    threads: [], thread: null, fail: {}, hold: {}, ...world };
  const calls = [];
  const api = async (path, opts = {}) => {
    const key = `${opts.method || 'GET'} ${path}`;
    calls.push({ key, body: opts.body });
    if (w.hold[key]) await w.hold[key];
    if (w.fail[key]) throw w.fail[key];
    if (key === 'GET /api/ask/overview') return w.overview;
    if (key === 'POST /api/ask/screen') return typeof w.screen === 'function' ? w.screen(opts.body) : w.screen;
    if (key === 'POST /api/ask/questions') return typeof w.answer === 'function' ? w.answer(opts.body) : w.answer;
    if (key === 'GET /api/ask/threads') return { threads: w.threads, count: w.threads.length };
    if (key.startsWith('GET /api/ask/threads/')) return w.thread;
    if (key.startsWith('DELETE /api/ask/turns/')) return { deleted: 'x', thread_id: 'y' };
    if (key.startsWith('DELETE /api/ask/threads/')) return { deleted: 'x', turns_deleted: 1 };
    if (key === 'DELETE /api/ask/history') return { turns_deleted: 2 };
    throw new Error(`unexpected ${key}`);
  };
  return { ctx: { api, upload: async () => ({}), nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls, w };
}

async function mounted(world) {
  const made = makeCtx(world);
  const target = new StubNode('div');
  const view = await page.mount(target, made.ctx);
  return { target, view, ...made };
}

const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text) || null;
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const settle = async () => { for (let i = 0; i < 6; i += 1) await tick(); };
const visible = (node) => { for (let n = node; n; n = n.parentNode) if (n.hasAttribute && n.hasAttribute('hidden')) return false; return true; };
async function askIt(m, text) {
  q(m.target, '.ask-q').value = text;
  q(m.target, '.ask-form').dispatch('submit');
  await settle();
}
const keys = (calls) => calls.map((c) => c.key);

test('the page says what Ask is, how it differs, and that it does not guess', async () => {
  const { target } = await mounted();
  assert.equal(q(target, 'h1').textContent, 'Ask');
  assert.match(q(target, '.ask-lead').textContent, /plain question about your own records/);
  const differs = qa(target, '.ask-differs li').map((li) => li.textContent);
  assert.equal(differs.length, 2);
  assert.match(differs[0], /^Not the same as a Swarm review: /);
  // a review now takes about half an hour (ERRATA E26), not "several minutes"
  assert.match(differs[0], /about half an hour/);
  assert.doesNotMatch(differs[0], /several minutes/);
  assert.match(differs[1], /^Not the same as the Literature team: /);
  assert.deepEqual(qa(target, '.ask-differs a').map((a) => a.getAttribute('href')), ['/app/swarm', '/app/lit-team']);
  assert.match(q(target, '.ask-caution').textContent, /does not diagnose, advise or predict.*does not guess.*call 911/);
  assert.deepEqual(qa(target, '.ask-example').map((b) => b.textContent), ['When did my numbness start?', 'What did my last MRI say?']);
  assert.equal(q(target, '.ask-label').textContent, 'Your question');
  assert.equal(q(target, '.ask-q').getAttribute('maxlength'), '600');
  assert.ok(!visible(q(target, '.ask-convo')), 'no empty conversation box');
  page.unmount();
});

test('what Ask can read: every card, with why a card is not available', async () => {
  const { target } = await mounted();
  const rows = qa(target, '.ask-card-row').map((li) => [q(li, '.ask-card-name').textContent, q(li, '.ask-card-state').textContent]);
  assert.deepEqual(rows, [['Visits', '3 records'], ['Records', '3 records'], ['Labs', '2 records'], ['Medications', '3 records'],
    ['Imaging', 'nothing in this card yet'], ['Cases', 'could not be read just now'],
    ['Swarm reviews you released', 'not offered on this server']]);
  assert.deepEqual(qa(target, '.ask-card-row a').map((a) => a.getAttribute('href')), ['/app/visit', '/app/records', '/app/labs', '/app/meds']);
  page.unmount();
});

test('an example fills the box and waits for the person to ask', async () => {
  const { target, calls } = await mounted();
  qa(target, '.ask-example')[1].click();
  await settle();
  assert.equal(q(target, '.ask-q').value, 'What did my last MRI say?');
  assert.deepEqual(keys(calls), ['GET /api/ask/overview'], 'nothing is sent until Ask is pressed');
  page.unmount();
});

test('an empty question never becomes a request', async () => {
  const m = await mounted();
  await askIt(m, '   ');
  assert.equal(q(m.target, '.ask-form-note').textContent, 'Type your question first.');
  assert.equal(q(m.target, '.ask-q').getAttribute('aria-invalid'), 'true');
  assert.deepEqual(keys(m.calls), ['GET /api/ask/overview']);
  page.unmount();
});

test('a question is screened first, then answered: sentences with the records they came from', async () => {
  const m = await mounted({ threads: [{ thread_id: 'bbbbbbbbbbbbbbbb', question: 'When did my numbness start?', turns: 1,
    last_asked: '2026-11-10T15:38:39+00:00', last_outcome: 'answered' }] });
  await askIt(m, '  When did my   numbness start? ');
  assert.deepEqual(keys(m.calls), ['GET /api/ask/overview', 'POST /api/ask/screen', 'POST /api/ask/questions', 'GET /api/ask/threads']);
  assert.deepEqual(m.calls[1].body, { question: 'When did my numbness start?' });
  assert.deepEqual(m.calls[2].body, { question: 'When did my numbness start?' }, 'a first question starts a conversation');
  const turn = q(m.target, '.ask-turn');
  assert.equal(turn.getAttribute('data-outcome'), 'answered');
  assert.equal(q(turn, '.ask-asked').textContent, 'You asked: When did my numbness start?');
  assert.equal(q(turn, '.ask-sentence-text').textContent, 'The visit of 2026-02-03 lists the reason as numbness and tingling in the left hand for two weeks.');
  const cite = q(turn, '.ask-cite');
  assert.equal(cite.textContent, 'Visit · 3 Feb 2026');
  assert.equal(cite.getAttribute('href'), '/app/visit#open=visit:v1');
  assert.equal(cite.getAttribute('data-nav'), '1');
  assert.match(q(turn, '.ask-answer .ai-flag').textContent, /AI-written from your records · not medical advice/);
  assert.equal(q(turn, '.ask-sources summary').textContent, 'Records this answer came from (1)');
  assert.match(q(turn, '.ask-excerpt').textContent, /numbness and tingling in the left hand for two weeks/);
  assert.equal(q(turn, '.ask-open').textContent, 'Open in Visits');
  assert.equal(q(turn, '.ask-open').getAttribute('href'), '/app/visit#open=visit:v1');
  assert.equal(q(turn, '.ask-searched').textContent,
    'Searched: Visits (3), Records (3), Labs (2), Medications (3). Not available: Imaging (nothing in this card yet), '
    + 'Cases (could not be read just now), Swarm reviews you released (not offered on this server).');
  assert.equal(q(turn, '.ask-note').textContent, NOTE);
  assert.equal(q(m.target, '.ask-q').value, '', 'the box is ready for the next question');
  // and it is now a conversation: the next question is a follow-up
  assert.equal(q(m.target, '.ask-label').textContent, 'Ask a follow-up');
  assert.equal(btn(m.target, 'Ask follow-up') !== null, true);
  assert.match(q(m.target, '.ask-hint').textContent, /stay in view/);
  assert.equal(q(m.target, '.ask-thread-open').textContent, 'When did my numbness start?');
  page.unmount();
});

test('a follow-up carries the conversation; a new conversation drops it', async () => {
  const m = await mounted();
  await askIt(m, 'Which of my medicines were started this year?');
  await askIt(m, 'And what dose is each?');
  const sent = m.calls.filter((c) => c.key === 'POST /api/ask/questions').map((c) => c.body);
  assert.deepEqual(sent, [{ question: 'Which of my medicines were started this year?' },
    { question: 'And what dose is each?', thread_id: 'bbbbbbbbbbbbbbbb' }]);
  assert.equal(qa(m.target, '.ask-turn').length, 2);
  btn(m.target, 'Start a new conversation').click();
  await settle();
  assert.equal(qa(m.target, '.ask-turn').length, 0);
  assert.equal(q(m.target, '.ask-label').textContent, 'Your question');
  await askIt(m, 'What did my last MRI say?');
  assert.deepEqual(m.calls.filter((c) => c.key === 'POST /api/ask/questions').at(-1).body, { question: 'What did my last MRI say?' });
  page.unmount();
});

test('an emergency notice is on screen before the answer arrives, first in the turn, and stays', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const answer = { turn: turnOf({ outcome: 'emergency', question: 'I have chest pain and trouble breathing', emergency: NOW, sentences: [],
    sources: [], searched: [], text: 'BALM did not search your records for this.', note: 'No AI was used for this answer.' }),
  thread_id: 'bbbbbbbbbbbbbbbb', saved: true };
  const m = await mounted({ screen: { emergency: NOW, refusal: null }, answer, hold: { 'POST /api/ask/questions': gate } });
  q(m.target, '.ask-q').value = 'I have chest pain and trouble breathing';
  q(m.target, '.ask-form').dispatch('submit');
  await settle();
  // the answer call is still held: the notice is already there
  const pending = q(m.target, '.ask-turn-pending');
  const notice = q(pending, '.ask-emergency');
  assert.ok(notice, 'the notice does not wait for the answer');
  assert.equal(notice.getAttribute('role'), 'alert');
  assert.equal(q(notice, '.ask-emergency-head').textContent, 'If this is happening now, call 911 right away.');
  assert.deepEqual(qa(notice, '.ask-call').map((a) => [a.textContent, a.getAttribute('href')]), [['Call 911', 'tel:911']]);
  assert.equal(pending.querySelector('.card-body').children[1], notice, 'directly under the question');
  release();
  await settle();
  const turn = q(m.target, '.ask-turn');
  assert.equal(turn.getAttribute('data-outcome'), 'emergency');
  assert.equal(q(turn, '.card-body').children[1].getAttribute('class'), 'ask-emergency');
  assert.equal(q(turn, '.ask-plain').textContent, 'BALM did not search your records for this.');
  assert.equal(q(turn, '.ask-answer'), null);
  page.unmount();
});

test('the notice stays when the answer fails, with the crisis line where it applies', async () => {
  const crisis = { ...NOW, categories: ['self_harm'], lines: ['If you are thinking about harming yourself, call or text 988 …'] };
  const m = await mounted({ screen: { emergency: crisis, refusal: null }, fail: { 'POST /api/ask/questions': err('ai_unavailable', 503, 'x') } });
  await askIt(m, 'I want to end my life');
  const pending = q(m.target, '.ask-turn-pending');
  assert.deepEqual(qa(pending, '.ask-call').map((a) => a.getAttribute('href')), ['tel:911', 'tel:988']);
  assert.match(q(pending, '.ask-emergency-line').textContent, /988/);
  assert.match(q(pending, '.degraded').textContent, /AI service is not available.*Nothing was saved/);
  assert.ok(btn(pending, 'Try again'));
  page.unmount();
});

test('a warning sign mentioned beside a records question: the 911 line shows while waiting and when the answer fails', async () => {
  const past = { level: 'past', categories: ['chest_pain'], headline: '',
    lines: ['Your question mentions chest pain. If that is happening now, call 911 (or your local emergency number).'],
    asks_records: true };
  let release;
  const gate = new Promise((r) => { release = r; });
  // 1. the answer is still on its way
  const held = await mounted({ screen: { emergency: past, refusal: null }, hold: { 'POST /api/ask/questions': gate } });
  q(held.target, '.ask-q').value = 'What do my records say about my chest pain?';
  q(held.target, '.ask-form').dispatch('submit');
  await settle();
  const waiting = q(held.target, '.ask-turn-pending');
  assert.match(q(waiting, '.ask-safety').textContent, /mentions chest pain.*call 911/);
  assert.equal(q(waiting, '.ask-safety').getAttribute('role'), 'note');
  assert.equal(q(waiting, '.ask-emergency'), null, 'the full emergency notice is for a sign that is happening now');
  assert.equal(waiting.querySelector('.card-body').children[1], q(waiting, '.ask-safety'), 'directly under the question');
  release();
  await settle();
  page.unmount();
  // 2. the model is off: the line is still there, with the plain reason
  const off = await mounted({ screen: { emergency: past, refusal: null }, fail: { 'POST /api/ask/questions': err('ai_unavailable', 503, 'x') } });
  await askIt(off, 'What do my records say about my chest pain?');
  const failed = q(off.target, '.ask-turn-pending');
  assert.match(q(failed, '.ask-safety').textContent, /If that is happening now, call 911/);
  assert.match(q(failed, '.degraded').textContent, /AI service is not available.*Nothing was saved/);
  page.unmount();
});

test('a failed screen call does not stop the answer', async () => {
  const m = await mounted({ fail: { 'POST /api/ask/screen': err('internal', 500) } });
  await askIt(m, 'When did my numbness start?');
  assert.equal(q(m.target, '.ask-turn').getAttribute('data-outcome'), 'answered');
  page.unmount();
});

test('a declined question: told so, then what the records say, then where it belongs', async () => {
  const refusal = { class: 'advice', text: 'BALM cannot tell you what to take, stop or do. That is for you and your care team to decide.',
    pointers: [] };
  const pointers = [{ card: 'careteam', href: '/app/careteam', label: 'Your care team', what: 'the people who can examine you' },
    { card: 'lit-team', href: '/app/lit-team', label: 'Literature team', what: 'what published research says' }];
  const m = await mounted({ screen: { emergency: null, refusal }, answer: { turn: turnOf({ outcome: 'cannot_answer', refusal, pointers,
    question: 'Should I stop taking metformin?' }), thread_id: 'bbbbbbbbbbbbbbbb', saved: true } });
  await askIt(m, 'Should I stop taking metformin?');
  const body = q(m.target, '.ask-turn .card-body');
  assert.deepEqual(body.children.slice(1, 4).map((n) => n.getAttribute('class')), ['ask-refusal', 'ai-draft ask-answer', 'ask-pointers']);
  assert.match(q(body, '.ask-refusal').textContent, /^BALM cannot tell you what to take, stop or do\./);
  assert.equal(q(body, '.ask-answer-head').textContent, 'What your records say');
  assert.deepEqual(qa(body, '.ask-pointers a').map((a) => [a.textContent, a.getAttribute('href')]),
    [['Your care team', '/app/careteam'], ['Literature team', '/app/lit-team']]);
  page.unmount();
});

test('not in the records: the fixed sentence, never an invented answer, with what the AI left out counted', async () => {
  const m = await mounted({ answer: { turn: turnOf({ outcome: 'not_in_records', sentences: [], sources: [], text: 'Your records here do not say.',
    dropped: { count: 2, reasons: { term: 2 } }, question: 'What is my blood type?' }), thread_id: 'bbbbbbbbbbbbbbbb', saved: true } });
  await askIt(m, 'What is my blood type?');
  const turn = q(m.target, '.ask-turn');
  assert.equal(q(turn, '.ask-none').textContent, 'Your records here do not say.');
  assert.equal(q(turn, '.ask-answer'), null);
  assert.equal(q(turn, '.ask-dropped').textContent, '2 sentences the AI wrote were left out because your records did not back them.');
  assert.ok(q(turn, '.ask-searched'), 'with what was searched');
  page.unmount();
});

test('an AI-written source says so, and a part the records do not hold is listed', async () => {
  const m = await mounted({ answer: { turn: turnOf({ sources: [SOURCE, AI_SOURCE], missing: ['when the numbness started'],
    sentences: [{ text: 'A released review says the records point to the median nerve.', sources: ['S2', 'S9'] }] }),
  thread_id: 'bbbbbbbbbbbbbbbb', saved: true } });
  await askIt(m, 'When did my numbness start?');
  const turn = q(m.target, '.ask-turn');
  assert.deepEqual(qa(turn, '.ask-cite').map((c) => c.textContent), ['Swarm review you released · 11 Oct 2026 · AI-written'],
    'a key that is not a source is not drawn');
  assert.equal(q(turn, '.ask-missing').textContent, 'Your records here do not say:when the numbness started');
  page.unmount();
});

test('text from records and answers is never markup, and only card pages are linked', async () => {
  const hostile = '<img src=x onerror=alert(1)>';
  const m = await mounted({ answer: { turn: turnOf({ question: hostile,
    sentences: [{ text: hostile, sources: ['S1'] }],
    sources: [{ ...SOURCE, title: hostile, excerpt: hostile, href: 'javascript:alert(1)' }],
    pointers: [{ card: 'x', href: 'https://evil.example/', label: 'Evil', what: 'no' }] }), thread_id: 'bbbbbbbbbbbbbbbb', saved: true } });
  await askIt(m, 'When did it start?');
  const turn = q(m.target, '.ask-turn');
  assert.equal(qa(turn, 'img').length, 0);
  assert.equal(q(turn, '.ask-sentence-text').textContent, hostile);
  assert.equal(q(turn, '.ask-cite').tagName, 'SPAN', 'an unsafe link is not a link');
  assert.equal(q(turn, '.ask-open'), null);
  assert.equal(q(turn, '.ask-pointers'), null);
  page.unmount();
});

test('permissions that are off: the wall names them, the box is closed, nothing is sent', async () => {
  const m = await mounted({ overview: overviewOf({ ready: false, needs: ['ai_processing', 'swarm'],
    consents: { store: true, ai_processing: false, swarm: false },
    sources: SOURCES.map((s) => ({ ...s, state: 'consent_off', records: 0 })) }) });
  const wall = q(m.target, '.ask-wall');
  assert.ok(visible(wall));
  assert.equal(q(wall, 'h2').textContent, 'Ask needs 2 permissions that are off');
  assert.deepEqual(qa(wall, 'li b').map((b) => b.textContent), ['Let the built-in AI help read my records', 'Run a Swarm review of my records']);
  assert.equal(q(wall, 'a').getAttribute('href'), '/app/account');
  assert.ok(q(m.target, '.ask-q').hasAttribute('disabled') && q(m.target, '.ask-go').hasAttribute('disabled'));
  assert.equal(qa(m.target, '.ask-card-row').length, 0, 'one sentence, not the same reason seven times');
  assert.equal(q(m.target, '.ask-canread-off').textContent,
    'Nothing is read right now: the permission to read across your cards is off. With it on, Ask searches Visits, Records, '
    + 'Labs, Medications, Imaging, Cases, Swarm reviews you released.');
  page.unmount();
  const ok = await mounted();
  assert.ok(!visible(q(ok.target, '.ask-wall')) && !q(ok.target, '.ask-q').hasAttribute('disabled'));
  page.unmount();
});

test('a consent refused by the server is explained with the way to fix it', async () => {
  const m = await mounted({ fail: { 'POST /api/ask/questions': err('consent_required', 409, 'swarm') } });
  await askIt(m, 'When did my numbness start?');
  const pending = q(m.target, '.ask-turn-pending');
  assert.match(q(pending, '.degraded').textContent, /Ask needs the permission “Run a Swarm review of my records”/);
  assert.equal(qa(pending, 'a').find((a) => a.textContent === 'Open Account').getAttribute('href'), '/app/account');
  assert.equal(btn(pending, 'Try again'), null);
  assert.equal(q(m.target, '.ask-q').value, 'When did my numbness start?', 'the question is kept');
  page.unmount();
});

test('Try again asks the same question once more', async () => {
  const m = await mounted({ fail: { 'POST /api/ask/questions': err('ai_timeout', 503) } });
  await askIt(m, 'When did my numbness start?');
  assert.match(q(m.target, '.degraded').textContent, /took too long/);
  delete m.w.fail['POST /api/ask/questions'];
  btn(m.target, 'Try again').click();
  await settle();
  assert.equal(q(m.target, '.ask-turn').getAttribute('data-outcome'), 'answered');
  assert.equal(m.calls.filter((c) => c.key === 'POST /api/ask/questions').length, 2);
  page.unmount();
});

test('while one question is being answered a second cannot be sent', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const m = await mounted({ hold: { 'POST /api/ask/questions': gate } });
  q(m.target, '.ask-q').value = 'When did my numbness start?';
  q(m.target, '.ask-form').dispatch('submit');
  await settle();
  assert.ok(q(m.target, '.ask-go').hasAttribute('disabled'));
  assert.match(q(m.target, '.ask-working').textContent, /Reading your records/);
  q(m.target, '.ask-form').dispatch('submit');
  await settle();
  assert.equal(m.calls.filter((c) => c.key === 'POST /api/ask/questions').length, 1);
  release();
  await settle();
  assert.ok(!q(m.target, '.ask-go').hasAttribute('disabled'));
  page.unmount();
});

test('earlier questions: listed, opened, deleted one by one, by conversation, or all', async () => {
  const threads = [
    { thread_id: 'cccccccccccccccc', question: 'What did my last MRI say?', turns: 2, last_asked: '2026-11-09T10:00:00+00:00', last_outcome: 'answered' },
    { thread_id: 'dddddddddddddddd', question: 'What is my blood type?', turns: 1, last_asked: '2026-11-08T10:00:00+00:00', last_outcome: 'not_in_records' }];
  const thread = { thread_id: 'cccccccccccccccc', full: false, turns: [turnOf({ id: 'eeeeeeeeeeeeeeee', thread_id: 'cccccccccccccccc', question: 'What did my last MRI say?' }),
    turnOf({ id: 'ffffffffffffffff', thread_id: 'cccccccccccccccc', question: 'And the one before?' })] };
  const m = await mounted({ overview: overviewOf({ threads }), threads, thread });
  assert.deepEqual(qa(m.target, '.ask-thread').map((li) => [q(li, '.ask-thread-open').textContent, q(li, '.ask-thread-meta').textContent]),
    [['What did my last MRI say?', '9 Nov 2026 · 2 questions · Answered from your records'],
      ['What is my blood type?', '8 Nov 2026 · Not in your records']]);
  qa(m.target, '.ask-thread-open')[0].click();
  await settle();
  assert.ok(keys(m.calls).includes('GET /api/ask/threads/cccccccccccccccc'));
  assert.deepEqual(qa(m.target, '.ask-turn .ask-asked').map((p) => p.textContent),
    ['You asked: What did my last MRI say?', 'You asked: And the one before?']);
  assert.equal(q(m.target, '.ask-label').textContent, 'Ask a follow-up', 'an opened conversation can be continued');

  const asked = [];
  const real = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return asked.length > 1; };
  try {
    qa(m.target, '.ask-delete')[1].click();
    await settle();
    assert.ok(!keys(m.calls).some((k) => k.startsWith('DELETE')), 'saying no deletes nothing');
    qa(m.target, '.ask-delete')[1].click();
    await settle();
    assert.ok(keys(m.calls).includes('DELETE /api/ask/turns/ffffffffffffffff'));
    assert.equal(qa(m.target, '.ask-turn').length, 1);
    assert.ok(asked[0].danger && /Your records are not touched/.test(asked[0].body));
    qa(m.target, '.ask-thread-delete')[1].click();
    await settle();
    assert.ok(keys(m.calls).includes('DELETE /api/ask/threads/dddddddddddddddd'));
    btn(m.target, 'Delete all questions').click();
    await settle();
    assert.ok(keys(m.calls).includes('DELETE /api/ask/history'));
    assert.equal(qa(m.target, '.ask-turn').length, 0, 'the conversation on screen is gone too');
  } finally { ui.confirmDialog = real; }
  page.unmount();
});

test('a full conversation says so and closes the box until a new one is started', async () => {
  const thread = { thread_id: 'cccccccccccccccc', full: true, turns: [turnOf({ thread_id: 'cccccccccccccccc' })] };
  const threads = [{ thread_id: 'cccccccccccccccc', question: 'When did my numbness start?', turns: 12, last_asked: '2026-11-09T10:00:00+00:00', last_outcome: 'answered' }];
  const m = await mounted({ overview: overviewOf({ threads }), threads, thread });
  q(m.target, '.ask-thread-open').click();
  await settle();
  assert.equal(q(m.target, '.ask-hint').textContent, 'This conversation is full. Start a new one to keep asking.');
  assert.ok(q(m.target, '.ask-q').hasAttribute('disabled'));
  btn(m.target, 'Start a new conversation').click();
  await settle();
  assert.ok(!q(m.target, '.ask-q').hasAttribute('disabled'));
  page.unmount();
});

test('the page opens and can be asked even when the overview fails', async () => {
  const m = await mounted({ fail: { 'GET /api/ask/overview': err('internal', 500) } });
  assert.match(q(m.target, '.ask-canread').textContent, /could not be loaded just now. You can still ask/);
  assert.ok(!q(m.target, '.ask-q').hasAttribute('disabled'));
  await askIt(m, 'When did my numbness start?');
  assert.equal(q(m.target, '.ask-turn').getAttribute('data-outcome'), 'answered');
  page.unmount();
});

test('leaving the page stops what it started: a late answer touches nothing', async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const m = await mounted({ hold: { 'POST /api/ask/questions': gate } });
  q(m.target, '.ask-q').value = 'When did my numbness start?';
  q(m.target, '.ask-form').dispatch('submit');
  await settle();
  page.unmount();
  release();
  await settle();
  assert.equal(q(m.target, '.ask-turn-pending') !== null, true, 'the old page is left as it was');
  assert.equal(qa(m.target, '.ask-answer').length, 0);
});

test('page.css: scoped under .lane-ask, kit tokens only, both widths covered', () => {
  const css = readFileSync(new URL('../../../static/lanes/ask/page.css', import.meta.url), 'utf8');
  const rules = css.replace(/\/\*[\s\S]*?\*\//g, '').split('}').map((r) => r.split('{')[0].trim()).filter(Boolean);
  for (const selector of rules) {
    if (selector.startsWith('@media')) continue;
    for (const part of selector.split(',')) assert.ok(part.trim().startsWith('.lane-ask'), `scoped: ${part.trim()}`);
  }
  assert.ok(!/#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(|oklch\(/.test(css.replace(/\/\*[\s\S]*?\*\//g, '')), 'no colors of its own');
  assert.match(css, /@media \(max-width: 560px\)/);
  assert.match(css, /\.ask-emergency \{[^}]*var\(--fail-line\)/);
});
