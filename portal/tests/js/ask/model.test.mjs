/* Ask page logic without a DOM. Synthetic data only.
 * Run: node --test tests/js/ask/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  CONSENTS, COPY, DIFFERS, EXAMPLES, QUESTION_MAX,
  blocks, checkQuestion, consentWall, droppedText, emergencyCalls, errorInfo, fmtDay, outcomeLabel,
  safeHref, searchedSummary, sourceLabel, sourceStateText, threadLine, withDeadline,
} from '../../../static/lanes/ask/model.js';

const NOW = { level: 'now', categories: ['chest_pain'], headline: 'If this is happening now, call 911 right away.',
  lines: ['BALM cannot help in an emergency.'], asks_records: true };
const PAST = { level: 'past', categories: ['chest_pain'], headline: '',
  lines: ['Your question mentions chest pain. If that is happening now, call 911 (or your local emergency number).'] };
const SOURCE = { key: 'S1', ref: 'visit:visit:v1', card: 'visit', card_title: 'Visits', kind: 'Visit',
  title: 'Visit at Example Valley Clinic', date: '2026-02-03', href: '/app/visit#open=visit:v1', ai: false,
  part: 1, parts: 1, excerpt: 'Reason for the visit: numbness' };
const SEARCHED = [
  { card: 'visit', title: 'Visits', state: 'searched', records: 3 },
  { card: 'labs', title: 'Labs', state: 'searched', records: 1 },
  { card: 'imaging', title: 'Imaging', state: 'empty', records: 0 },
  { card: 'swarm', title: 'Swarm reviews you released', state: 'not_installed', records: 0 },
];
const turn = (over = {}) => ({ id: 't1', thread_id: 'th1', outcome: 'answered', question: 'When did my numbness start?',
  emergency: null, refusal: null, sentences: [{ text: 'The visit of 2026-02-03 lists numbness.', sources: ['S1'] }],
  sources: [SOURCE], missing: [], dropped: { count: 0, reasons: {} }, pointers: [], searched: SEARCHED,
  note: 'Written by AI from your own records. It is a summary of what they say, not medical advice.', ...over });
const types = (t) => blocks(t).map((b) => b.type);

test('the top of the page says what Ask is and how it differs from its neighbours', () => {
  assert.equal(COPY.title, 'Ask');
  assert.match(COPY.lead, /your own records/);
  assert.match(COPY.caution, /does not diagnose, advise or predict/);
  assert.match(COPY.caution, /does not guess/);
  assert.match(COPY.caution, /call 911/);
  assert.deepEqual(DIFFERS.map((d) => [d.label, d.href]), [['Swarm review', '/app/swarm'], ['Literature team', '/app/lit-team']]);
  assert.ok(EXAMPLES.length >= 3 && EXAMPLES.every((q) => q.endsWith('?')));
});

test('a question is checked before it is sent, with the server\'s limits', () => {
  assert.deepEqual(checkQuestion('  When   did it\nstart? '), { ok: true, text: 'When did it start?' });
  assert.deepEqual(checkQuestion(''), { ok: false, message: COPY.needQuestion });
  assert.deepEqual(checkQuestion('  a '), { ok: false, message: COPY.needQuestion });
  assert.deepEqual(checkQuestion(null), { ok: false, message: COPY.needQuestion });
  assert.equal(checkQuestion('x'.repeat(QUESTION_MAX)).ok, true);
  assert.deepEqual(checkQuestion('x'.repeat(QUESTION_MAX + 1)), { ok: false, message: `Keep the question under ${QUESTION_MAX} characters.` });
  assert.equal(checkQuestion('x'.repeat(50), 40).ok, false, 'the limit the server sent wins');
});

test('an emergency notice is always the first block of a turn', () => {
  assert.equal(types(turn({ emergency: NOW }))[0], 'emergency');
  assert.equal(types(turn({ emergency: NOW, refusal: { class: 'advice', text: 'BALM cannot tell you what to do.' } }))[0], 'emergency');
  assert.deepEqual(types(turn({ outcome: 'emergency', emergency: NOW, sentences: [], sources: [], searched: [],
    text: 'BALM did not search your records for this.', note: 'No AI was used for this answer.' })),
  ['emergency', 'plain', 'note']);
  for (const t of [turn({ emergency: NOW }), turn({ emergency: NOW, sentences: [], outcome: 'not_in_records' })]) {
    const order = types(t);
    assert.equal(order.indexOf('emergency'), 0);
    assert.equal(order.filter((x) => x === 'emergency').length, 1);
  }
});

test('a sign named about the past is a quiet line after the answer, never the notice', () => {
  const order = types(turn({ emergency: PAST }));
  assert.ok(!order.includes('emergency'));
  assert.ok(order.indexOf('safety') > order.indexOf('answer'));
  assert.deepEqual(blocks(turn({ emergency: PAST })).find((b) => b.type === 'safety').lines, PAST.lines);
});

test('an answered turn: sentences, then its records, then what was searched, then the AI note', () => {
  assert.deepEqual(types(turn()), ['answer', 'sources', 'searched', 'note']);
  const withAll = turn({ missing: ['when the numbness started'], dropped: { count: 2, reasons: { term: 2 } } });
  assert.deepEqual(types(withAll), ['answer', 'missing', 'dropped', 'sources', 'searched', 'note']);
  assert.equal(blocks(withAll).find((b) => b.type === 'answer').heading, null);
});

test('a declined question: the refusal first, then what the records say, then where it belongs', () => {
  const pointers = [{ card: 'careteam', href: '/app/careteam', label: 'Your care team', what: 'bring it to them' },
    { card: 'evil', href: 'https://evil.example/x', label: 'Elsewhere', what: 'nope' }];
  const t = turn({ outcome: 'cannot_answer', refusal: { class: 'advice', text: 'BALM cannot tell you what to take, stop or do.' }, pointers });
  assert.deepEqual(types(t), ['refusal', 'answer', 'pointers', 'sources', 'searched', 'note']);
  assert.equal(blocks(t).find((b) => b.type === 'answer').heading, COPY.recordsSay);
  assert.deepEqual(blocks(t).find((b) => b.type === 'pointers').pointers.map((p) => p.card), ['careteam'], 'only this site\'s card pages');
  const bare = turn({ outcome: 'cannot_answer', refusal: { class: 'diagnosis', text: 'BALM cannot tell you what you have.' },
    sentences: [], sources: [], text: 'Your records here do not say.' });
  assert.deepEqual(types(bare).slice(0, 2), ['refusal', 'none']);
});

test('nothing in the records: the fixed sentence, what was searched, and never an empty answer', () => {
  const t = turn({ outcome: 'not_in_records', sentences: [], sources: [], text: 'Your records here do not say.',
    missing: ['blood type'], note: 'No AI was used for this answer.' });
  assert.deepEqual(types(t), ['none', 'searched', 'note']);
  assert.equal(blocks(t)[0].text, 'Your records here do not say.');
  assert.equal(blocks(turn({ outcome: 'not_in_records', sentences: [], sources: [], text: '' }))[0].text, 'Your records here do not say.');
  assert.deepEqual(types({}), ['none']);
  assert.deepEqual(types(null), ['none']);
});

test('what was searched and what was not available, in words', () => {
  assert.deepEqual(searchedSummary(SEARCHED), {
    searched: 'Visits (3), Labs (1)',
    unavailable: 'Imaging (nothing in this card yet), Swarm reviews you released (not offered on this server)',
    any: true });
  assert.deepEqual(searchedSummary([]), { searched: '', unavailable: '', any: false });
  assert.equal(searchedSummary(null).any, false);
  assert.equal(sourceStateText({ state: 'searched', records: 1 }), '1 record');
  assert.equal(sourceStateText({ state: 'searched', records: 12 }), '12 records');
  assert.equal(sourceStateText({ state: 'consent_off' }), 'not read: the permission to read across your cards is off');
  assert.equal(sourceStateText({ state: 'unavailable' }), 'could not be read just now');
  assert.equal(sourceStateText({ state: 'something-new' }), 'not available');
});

test('a source chip names the kind of record and its date; only card pages are linked', () => {
  assert.equal(sourceLabel(SOURCE), 'Visit · 3 Feb 2026');
  assert.equal(sourceLabel({ kind: 'AI image read you marked as reviewed (not a radiologist\'s report)', date: '2026-10-02' }),
    'AI image read you marked as reviewed · 2 Oct 2026');
  assert.equal(sourceLabel({ kind: 'Medicine', date: '' }), 'Medicine · no date');
  assert.equal(sourceLabel(null), 'Record · no date');
  assert.equal(fmtDay('2026-02-03'), '3 Feb 2026');
  assert.equal(fmtDay('2026-11-10T15:38:39+00:00'), '10 Nov 2026');
  for (const bad of ['', null, 'yesterday', '2026-13-01', 20260203]) assert.equal(fmtDay(bad), '');
  assert.equal(safeHref('/app/visit#open=visit:v1'), '/app/visit#open=visit:v1');
  assert.equal(safeHref('/app/lit-team'), '/app/lit-team');
  for (const bad of ['https://evil.example/app/visit', '//evil.example', 'javascript:alert(1)', '/api/ask/history',
    '/app/visit?x=1', '/app/../admin', '/app/visit#<script>', '', null]) assert.equal(safeHref(bad), null, String(bad));
});

test('dropped sentences are counted, never quoted', () => {
  assert.equal(droppedText({ count: 0 }), '');
  assert.equal(droppedText(null), '');
  assert.equal(droppedText({ count: 1 }), 'One sentence the AI wrote was left out because your records did not back it.');
  assert.equal(droppedText({ count: 3 }), '3 sentences the AI wrote were left out because your records did not back them.');
});

test('emergency numbers: 911 always first, the crisis line and Poison Control where they apply', () => {
  assert.deepEqual(emergencyCalls(NOW), [{ label: 'Call 911', href: 'tel:911' }]);
  assert.deepEqual(emergencyCalls({ categories: ['self_harm', 'overdose'] }).map((c) => c.href), ['tel:911', 'tel:988', 'tel:18002221222']);
  assert.deepEqual(emergencyCalls(null), [{ label: 'Call 911', href: 'tel:911' }]);
});

test('the consent wall names the missing permissions the way Account does', () => {
  assert.equal(consentWall([]), null);
  assert.equal(consentWall(null), null);
  const one = consentWall(['swarm']);
  assert.equal(one.title, 'Ask needs one permission that is off');
  assert.deepEqual(one.items.map((i) => i.title), ['Run a Swarm review of my records']);
  assert.equal(one.href, '/app/account');
  const all = consentWall(['store', 'ai_processing', 'swarm', 'made_up']);
  assert.equal(all.title, 'Ask needs 3 permissions that are off');
  assert.deepEqual(all.items.map((i) => i.title), [CONSENTS.store, CONSENTS.ai_processing, CONSENTS.swarm]);
  assert.match(all.body, /nothing is read and no AI is used/);
});

test('every failure is one plain sentence, and says whether to try again', () => {
  const e = (code, status, message = '') => ({ code, status, message });
  assert.deepEqual(errorInfo(e('consent_required', 409, 'ai_processing')), { kind: 'consent', scope: 'ai_processing', retry: false,
    text: 'Ask needs the permission “Let the built-in AI help read my records”. Switch it on under Account, Consents.' });
  assert.equal(errorInfo(e('consent_required', 409, 'weird')).scope, null);
  assert.equal(errorInfo(e('rate_limited', 429)).kind, 'busy');
  assert.equal(errorInfo(e('thread_full', 400, 'This conversation is full.')).kind, 'full');
  for (const code of ['ai_timeout', 'ai_truncated', 'ai_unusable', 'ai_unavailable']) {
    const info = errorInfo(e(code, 503, 'raw server text'));
    assert.equal(info.kind, 'ai');
    assert.equal(info.retry, true);
    assert.match(info.text, /Nothing was saved/);
    assert.ok(!info.text.includes('raw server text'));
  }
  assert.equal(errorInfo(e('client_timeout', 0)).kind, 'offline');
  assert.equal(errorInfo(e('not_found', 404)).kind, 'gone');
  assert.deepEqual(errorInfo(e('bad_request', 400, 'Type your question first.')), { kind: 'input', retry: false, text: 'Type your question first.' });
  assert.equal(errorInfo(e('internal', 500, 'Traceback (most recent call last)')).text,
    'Something went wrong and no answer was written. Check your connection, then try again.');
  assert.equal(errorInfo(e('aborted', 0)).kind, 'aborted');
  assert.equal(errorInfo(null).kind, 'offline');
});

test('a conversation in the history list: its first question, when, how many, how it ended', () => {
  assert.deepEqual(threadLine({ thread_id: 'th1', question: 'When did my numbness start?', turns: 3,
    last_asked: '2026-11-10T15:38:39+00:00', last_outcome: 'answered' }),
  { title: 'When did my numbness start?', meta: '10 Nov 2026 · 3 questions · Answered from your records' });
  assert.deepEqual(threadLine({ question: 'What is my blood type?', turns: 1, last_asked: '2026-11-09T01:00:00+00:00',
    last_outcome: 'not_in_records' }), { title: 'What is my blood type?', meta: '9 Nov 2026 · Not in your records' });
  assert.deepEqual(threadLine(null), { title: 'A question', meta: '' });
  assert.equal(outcomeLabel('emergency'), 'Emergency notice');
  assert.equal(outcomeLabel('constructor'), '');
});

test('withDeadline: the answer when it comes in time, client_timeout and an abort when it does not', async () => {
  assert.equal(await withDeadline(Promise.resolve(7), 50), 7);
  let aborted = 0;
  await assert.rejects(withDeadline(new Promise(() => {}), 10, () => { aborted += 1; }), (e) => e.code === 'client_timeout');
  assert.equal(aborted, 1);
  await assert.rejects(withDeadline(Promise.reject(Object.assign(new Error('x'), { code: 'ai_timeout' })), 50), (e) => e.code === 'ai_timeout');
});
