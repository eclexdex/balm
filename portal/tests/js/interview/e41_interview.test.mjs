/* ERRATA E41 interview page fixes, on the browser-strict kit DOM stub (synthetic data only).
 * Run: node --test tests/js/interview/e41_interview.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import {
  EMERGENCY_LINE, apiErrorText, emergencyCalls, failedSendText, isSharedNow, refusalOf, statusFor,
} from '../../../static/lanes/interview/model.js';

installDom();
const page = (await import('../../../static/lanes/interview/page.js')).default;

const SESS = {
  id: 's1', status: 'in_progress', topic: 'new patient history', case_ref: null,
  max_turns: 12, asked: 1, answered: 0, finish_reason: null,
  created: '2026-11-24T09:00:00+00:00', updated: '2026-11-24T09:00:00+00:00',
};
const Q1 = { id: 't1', session_id: 's1', idx: 0, question: 'Do you have any allergies?', answer: null,
  source: 'ai', model: 'synthetic-model', asked_at: '2026-11-24T09:00:00+00:00', answered_at: null };
const Q2 = { ...Q1, id: 't2', idx: 1, question: 'Which medicines do you take regularly?' };
const NOTICE = {
  level: 'now', categories: ['chest_pain'], headline: 'If this is happening now, call 911 right away.',
  lines: ['Synthetic emergency line one.', 'Synthetic emergency line two.'],
};
const ALLOW = { id: 'g1', session_id: 's1', person: { name: 'Dr Syn Clinician' }, allows: { read: true },
  created: '2026-11-24T09:00:00+00:00', expires: '2026-12-08T09:00:00+00:00', status: 'active', ended_at: null };

const netErr = () => Object.assign(new Error('Gateway Time-out'), { status: 504, code: 'network' });

/* A small fake of the server: `world` is what the server holds; handlers may change it. */
function makeCtx({ world: w = {}, onTurn = null, onNext = null, onCreate = null, allows = [] } = {}) {
  const world = { session: { ...SESS }, turns: [Q1], pending: Q1, emergency: null, ...w };
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    if (path === '/api/interview/sharing') {
      return { consent: true, notice: null, allows, looks: [], can_receive: false,
        limits: { default_days: 14, max_days: 90, choices: [1, 7, 14, 30, 90] } };
    }
    if (path === '/api/interview/summary') return { sessions: 1, open: 0, in_progress: 1, awaiting_review: 0, closed: 0, questions_answered: 0 };
    if (path === '/api/case/cases') return { cases: [] };
    if (path === '/api/interview/sessions' && opts.method === 'POST') {
      if (!onCreate) throw new Error('unexpected create');
      return onCreate(opts.body, world);
    }
    if (path === '/api/interview/sessions') return { sessions: [{ ...world.session }], count: 1 };
    if (path === '/api/interview/sessions/s1/turn' && opts.method === 'POST') {
      if (!onTurn) throw new Error('unexpected turn');
      return onTurn(opts.body, world);
    }
    if (path === '/api/interview/sessions/s1/next' && opts.method === 'POST') {
      if (!onNext) throw new Error('unexpected next');
      return onNext(opts.body, world);
    }
    if (path === '/api/interview/sessions/s1/finish' && opts.method === 'POST') {
      world.session = { ...world.session, status: 'reviewed', finish_reason: 'manual' };
      world.pending = null;
      return { session: world.session, done: true, finish_reason: 'manual' };
    }
    if (path === '/api/interview/sessions/s1') {
      return { session: { ...world.session }, turns: world.turns.slice(), pending: world.pending,
        reviews: [], emergency: world.emergency };
    }
    throw new Error(`unexpected ${opts.method || 'GET'} ${path}`);
  };
  return { ctx: { api, nav: () => {}, user: { role: 'member', display_name: 'Syn Tester' }, route: 'lane', params: {} }, calls, world };
}

async function mounted(opts) {
  const fx = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, fx.ctx);
  return { ...fx, target };
}

const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);

function type(target, text) {
  const box = q(target, '.iv-answer');
  box.value = text;
  box.dispatch('input', {});
  return box;
}

function send(target, text) {
  const box = type(target, text);
  box.closest('form').dispatch('submit', { preventDefault() {} });
}

/* ------------------------------------------- a failed Send (findings 2 and 7) */
test('a failed Send keeps the typed answer under the same question, and names the question it answers', async () => {
  const typed = 'Penicillin. I get hives and my lips swell. Also sulfa drugs, I think, from 2019.';
  const fx = await mounted({ onTurn: () => { throw netErr(); } });
  send(fx.target, typed);
  await tick();
  const turn = fx.calls.find((c) => c.path.endsWith('/turn'));
  assert.deepEqual(turn.body, { answer: typed, turn_id: 't1' });
  const after = fx.calls.slice(fx.calls.indexOf(turn) + 1);
  assert.ok(after.some((c) => c.path === '/api/interview/sessions/s1' && c.method === 'GET'), 'the interview is looked at again');
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Do you have any allergies?');
  assert.equal(q(fx.target, '.iv-answer').value, typed, 'the typed answer is put back');
  assert.match(q(fx.target, '.iv-error').textContent, /Could not reach BALM/);
  assert.equal(q(fx.target, '.iv-counter').textContent, `${typed.length} of 4000 characters`);
  page.unmount();
});

test('a failed Send whose answer was saved after all says so and shows the next question, empty', async () => {
  const fx = await mounted({
    onTurn: (body, world) => {
      world.turns = [{ ...Q1, answer: body.answer, answered_at: '2026-11-24T09:01:00+00:00' }, Q2];
      world.pending = Q2;
      world.session = { ...world.session, asked: 2, answered: 1 };
      throw netErr();                          // saved on the server; the reply was lost
    },
  });
  send(fx.target, 'Penicillin, I get hives');
  await tick();
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Which medicines do you take regularly?');
  assert.ok(!q(fx.target, '.iv-answer').value, 'the old answer is never put under the new question');
  assert.match(q(fx.target, '.iv-ok').textContent, /Your answer was saved/);
  assert.ok(fx.target.textContent.includes('Penicillin, I get hives'), 'it is in the answers so far');
  page.unmount();
});

test('a Send refused because the question was already answered (409) says so; nothing is misfiled', async () => {
  // this tab still shows Q1; another tab (or a send whose reply was lost) answered it
  const stale = await mounted({
    onTurn: (body, world) => {
      world.turns = [{ ...Q1, answer: 'Penicillin, I get hives', answered_at: 'x' }, Q2];
      world.pending = Q2;
      throw Object.assign(new Error('that question was already answered'), { status: 409, code: 'question_moved_on' });
    },
  });
  send(stale.target, 'Penicillin - hives and swelling');
  await tick();
  assert.equal(stale.calls.find((c) => c.path.endsWith('/turn')).body.turn_id, 't1');
  assert.equal(q(stale.target, '.iv-question h2').textContent, 'Which medicines do you take regularly?');
  assert.ok(!q(stale.target, '.iv-answer').value);
  assert.match(q(stale.target, '.iv-ok').textContent, /already had an answer/);
  page.unmount();
});

test('what is typed survives a redraw of the page', async () => {
  const fx = await mounted({});
  type(fx.target, 'half written answer');
  qa(fx.target, '.tab')[1].dispatch('click', {});
  q(fx.target, '.iv-open').dispatch('click', {});            // the same interview, drawn again
  await tick();
  assert.equal(q(fx.target, '.iv-answer').value, 'half written answer');
  page.unmount();
});

/* --------------------------- no question waiting (finding 5) and emergencies (1) */
test('an interview with no question waiting offers to carry on or finish', async () => {
  const answered = { ...Q1, answer: 'synthetic knee pain', answered_at: '2026-11-24T09:01:00+00:00' };
  let nexts = 0;
  const fx = await mounted({
    world: { turns: [answered], pending: null, session: { ...SESS, asked: 1, answered: 1 } },
    onNext: async (body, world) => {
      nexts += 1;
      await tick(20);
      world.turns = [answered, Q2];
      world.pending = Q2;
      world.session = { ...world.session, asked: 2 };
      return { session: world.session, recorded: null, question: Q2, done: false, finish_reason: null,
        source: 'ai', model: 'synthetic-model', degraded: false, degraded_reason: null, emergency: null };
    },
  });
  const go = q(fx.target, '.iv-next');
  assert.equal(go.textContent, 'Carry on with the interview');
  assert.ok(q(fx.target, '.iv-finish'), 'and a way to finish it');
  assert.equal(q(fx.target, '.iv-answer'), null);
  go.dispatch('click', {});
  go.dispatch('click', {});                                  // a double click asks once
  await tick(80);
  assert.equal(nexts, 1);
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Which medicines do you take regularly?');
  assert.ok(q(fx.target, '.iv-answer'));
  page.unmount();
});

test('an interview that never got its first question can start', async () => {
  const fx = await mounted({ world: { turns: [], pending: null, session: { ...SESS, status: 'open', asked: 0 } } });
  assert.equal(q(fx.target, '.iv-next').textContent, 'Start the questions');
  page.unmount();
});

test('finishing a waiting interview from the page', async () => {
  const fx = await mounted({ world: { turns: [{ ...Q1, answer: 'x', answered_at: 'x' }], pending: null,
    session: { ...SESS, answered: 1 } } });
  q(fx.target, '.iv-finish').dispatch('click', {});
  await tick();
  assert.ok(fx.calls.some((c) => c.path === '/api/interview/sessions/s1/finish'));
  assert.ok(q(fx.target, '.iv-finished'));
  page.unmount();
});

test('an emergency in an answer: the notice comes first, with 911, and nothing routine is asked', async () => {
  const fx = await mounted({
    onTurn: (body, world) => {
      world.turns = [{ ...Q1, answer: body.answer, answered_at: 'x' }];
      world.pending = null;
      world.emergency = NOTICE;
      world.session = { ...world.session, answered: 1 };
      return { session: world.session, recorded: world.turns[0], question: null, done: false, finish_reason: null,
        source: null, model: null, degraded: false, degraded_reason: null, emergency: NOTICE };
    },
  });
  send(fx.target, 'Synthetic emergency answer');
  await tick();
  const box = q(fx.target, '.iv-emergency');
  assert.ok(box, 'the notice is shown');
  assert.equal(box.getAttribute('role'), 'alert');
  assert.match(box.textContent, /call 911 right away/);
  assert.equal(q(box, 'a').getAttribute('href'), 'tel:911');
  assert.ok(box.textContent.includes('Synthetic emergency line two.'));
  // first: above the tabs and every interview card
  const root = q(fx.target, '.lane-interview');
  const at = (sel) => root.childNodes.findIndex((n) => n === q(fx.target, sel) || n.contains(q(fx.target, sel)));
  assert.ok(at('.iv-emergency') < at('.tabs'), 'before the tabs');
  assert.ok(at('.iv-emergency') < at('.iv-live'), 'before the interview');
  assert.equal(q(fx.target, '.iv-question'), null, 'no routine question under the notice');
  assert.ok(q(fx.target, '.iv-next'), 'the person carries on when ready');
  // opened again later: the server still says so, and the page shows it
  page.unmount();
  const again = await mounted({ world: { turns: [{ ...Q1, answer: 'x', answered_at: 'x' }], pending: null,
    emergency: NOTICE, session: { ...SESS, answered: 1 } } });
  assert.ok(q(again.target, '.iv-emergency'));
  page.unmount();
});

test('the page always says it is not for emergencies', async () => {
  const fx = await mounted({ world: { turns: [], pending: null, session: { ...SESS, status: 'closed' } } });
  const line = q(fx.target, '.iv-911');
  assert.ok(line);
  assert.equal(line.textContent, EMERGENCY_LINE);
  assert.match(EMERGENCY_LINE, /call 911/);
  assert.match(EMERGENCY_LINE, /988/);
  assert.equal(q(fx.target, '.iv-emergency'), null, 'the loud notice only when something reads as an emergency');
  page.unmount();
});

/* ------------------------------------------------------- double start (finding 9) */
test('a double click on Start interview starts one interview', async () => {
  let creates = 0;
  const fx = await mounted({
    world: { turns: [], pending: null, session: { ...SESS, status: 'closed' } },
    onCreate: async () => {
      creates += 1;
      await tick(30);
      return { session: { ...SESS, status: 'open' }, question: Q1, done: false, finish_reason: null,
        source: 'ai', model: 'm', degraded: false, degraded_reason: null, emergency: null };
    },
  });
  q(fx.target, '.iv-topic').value = 'new patient history';
  const form = q(fx.target, '.iv-new');
  form.dispatch('submit', { preventDefault() {} });
  assert.equal(q(form, '.btn-primary').disabled, true, 'the button says it is busy');
  form.dispatch('submit', { preventDefault() {} });
  await tick(90);
  assert.equal(creates, 1);
  assert.equal(q(form, '.btn-primary').disabled, false);
  page.unmount();
});

/* ----------------------------------------------- awaiting review (finding 6) */
test('a finished interview shared with nobody is not called awaiting review', async () => {
  const done = { world: { turns: [{ ...Q1, answer: 'x', answered_at: 'x' }], pending: null,
    session: { ...SESS, status: 'reviewed', answered: 1, finish_reason: 'manual' } } };
  let fx = await mounted(done);
  assert.equal(q(fx.target, '.iv-title .badge').textContent, 'Finished, not shared');
  qa(fx.target, '.tab')[1].dispatch('click', {});
  assert.match(q(fx.target, '.iv-listrow').textContent, /Finished, not shared/);
  assert.doesNotMatch(q(fx.target, '.iv-listrow').textContent, /Awaiting review/);
  page.unmount();
  fx = await mounted({ ...done, allows: [ALLOW] });
  assert.equal(q(fx.target, '.iv-title .badge').textContent, 'Awaiting review');
  assert.match(q(fx.target, '.iv-listrow').textContent, /Awaiting review/);
  page.unmount();
});

/* ------------------------------------------------------------------ the model */
test('model: after a failed Send, what to say and whether the typed answer is kept', () => {
  const net = netErr();
  assert.deepEqual(failedSendText(net, 't1', null),
    { text: 'Could not reach BALM. Check your connection and try again.', error: true, keep: true });
  assert.equal(failedSendText(net, 't1', { session: SESS, pending: Q1, turns: [Q1] }).keep, true);
  const saved = { session: SESS, pending: Q2, turns: [{ ...Q1, answer: 'a' }, Q2] };
  assert.deepEqual([failedSendText(net, 't1', saved).keep, failedSendText(net, 't1', saved).error], [false, false]);
  assert.match(failedSendText(net, 't1', saved).text, /saved/);
  assert.match(failedSendText({ status: 409, code: 'question_moved_on' }, 't1', saved).text, /already had an answer/);
  const ended = { session: { ...SESS, status: 'reviewed' }, pending: null, turns: [Q1] };
  assert.equal(failedSendText(net, 't1', ended).keep, false);
  // a consent block saves nothing: the answer stays to send again
  const consent = { status: 409, code: 'consent_required', message: 'store' };
  assert.equal(failedSendText(consent, 't1', { session: SESS, pending: Q1, turns: [Q1] }).keep, true);
});

test('model: awaiting review only while shared; 911 first in every notice', () => {
  const fin = { id: 's1', status: 'reviewed' };
  assert.deepEqual(statusFor(fin, []), { label: 'Finished, not shared', tone: '' });
  assert.deepEqual(statusFor(fin, [ALLOW]), { label: 'Awaiting review', tone: 'hold' });
  assert.deepEqual(statusFor(fin, [{ ...ALLOW, status: 'expired' }]), { label: 'Finished, not shared', tone: '' });
  assert.deepEqual(statusFor(fin, null), { label: 'Finished', tone: '' });
  assert.deepEqual(statusFor({ id: 's1', status: 'in_progress' }, []), { label: 'In progress', tone: 'run' });
  assert.equal(isSharedNow([ALLOW], 's1'), true);
  assert.equal(isSharedNow([ALLOW], 's2'), false);
  assert.deepEqual(emergencyCalls(NOTICE).map((c) => c.href), ['tel:911']);
  assert.deepEqual(emergencyCalls({ categories: ['self_harm', 'overdose'] }).map((c) => c.href),
    ['tel:911', 'tel:988', 'tel:18002221222']);
  assert.deepEqual(emergencyCalls(null).map((c) => c.href), ['tel:911']);
});

/* ---------- a refused request that reads as an emergency (review of E41, blocking 1)
 * The server refuses as before (nothing stored) and answers 200 with the notice and
 * `refused`; the page draws the notice beside the "not saved" message. */
const refusedReply = (world, why, extra = {}) => ({
  session: world.session, recorded: null, question: world.pending, done: false, finish_reason: null,
  source: null, model: null, degraded: false, degraded_reason: null, emergency: NOTICE, refused: why, ...extra,
});

test('an emergency typed under a question another tab already answered: the notice, beside "not saved"', async () => {
  const fx = await mounted({
    onTurn: (body, world) => {
      world.turns = [{ ...Q1, answer: 'a cough', answered_at: 'x' }, Q2];   // the other tab's answer
      world.pending = Q2;
      world.session = { ...world.session, asked: 2, answered: 1 };
      return refusedReply(world, { code: 'question_moved_on', status: 409, message: 'that question was already answered' });
    },
  });
  send(fx.target, 'Synthetic emergency answer');
  await tick();
  const box = q(fx.target, '.iv-emergency');
  assert.ok(box, 'the notice is drawn');
  assert.match(box.textContent, /call 911 right away/);
  assert.equal(q(box, 'a').getAttribute('href'), 'tel:911');
  assert.ok(q(fx.target, '.iv-ok'), 'and the page says the answer was not saved');
  assert.match(q(fx.target, '.iv-ok').textContent, /already had an answer, so this one was not saved/);
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Which medicines do you take regularly?');
  assert.ok(!q(fx.target, '.iv-answer').value, 'never put under the question waiting now');
  assert.ok(!fx.target.textContent.includes('Synthetic emergency answer'), 'and not shown as an answer');
  page.unmount();
});

test('an emergency typed with keeping records switched off: the notice, the reason, and the answer kept', async () => {
  const fx = await mounted({
    onTurn: (body, world) => refusedReply(world, { code: 'consent_required', status: 409, message: 'store' }),
  });
  send(fx.target, 'Synthetic emergency answer');
  await tick();
  assert.ok(q(fx.target, '.iv-emergency'), 'the notice is drawn');
  assert.ok(q(fx.target, '.iv-error'), 'and the page says nothing was saved');
  assert.match(q(fx.target, '.iv-error').textContent, /Nothing was saved.*Keep my records in BALM/);
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Do you have any allergies?');
  assert.equal(q(fx.target, '.iv-answer').value, 'Synthetic emergency answer', 'still theirs to send');
  page.unmount();
});

test('an emergency typed after the interview was finished in another tab: the notice, beside "not saved"', async () => {
  const fx = await mounted({
    onTurn: (body, world) => {
      // as the server answers: a finished interview still lists its unanswered question
      // as `pending` when it is read again (world.pending stays Q1)
      world.session = { ...world.session, status: 'reviewed', finish_reason: 'manual' };
      return refusedReply(world, { code: 'bad_request', status: 400, message: 'cannot answer in state reviewed' },
        { question: null, done: true, finish_reason: 'manual' });
    },
  });
  send(fx.target, 'Synthetic emergency answer');
  await tick();
  assert.ok(q(fx.target, '.iv-emergency'), 'the notice is drawn');
  assert.ok(q(fx.target, '.iv-error'), 'and the page says the answer was not saved');
  assert.match(q(fx.target, '.iv-error').textContent, /already finished, so the answer was not saved/);
  assert.ok(q(fx.target, '.iv-finished'));
  assert.equal(q(fx.target, '.iv-answer'), null);
  page.unmount();
});

test('an emergency topic that cannot be started: the notice, beside the reason, and nothing else changes', async () => {
  const fx = await mounted({
    onCreate: () => ({ session: null, max_turns: null, recorded: null, question: null, done: false, finish_reason: null,
      source: null, model: null, degraded: false, degraded_reason: null, emergency: NOTICE,
      refused: { code: 'consent_required', status: 409, message: 'store' } }),
  });
  q(fx.target, '.iv-topic').value = 'Synthetic emergency topic';
  q(fx.target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.ok(q(fx.target, '.iv-emergency'), 'the notice is drawn');
  const err = q(fx.target, '.iv-new-error');
  assert.equal(err.hasAttribute('hidden'), false, 'and the form says why nothing was started');
  assert.match(err.textContent, /Nothing was saved.*Keep my records in BALM/);
  assert.equal(q(fx.target, '.iv-topic').value, 'Synthetic emergency topic', 'the topic stays');
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Do you have any allergies?', 'the open interview stays');
  page.unmount();
});

/* ------------- an emergency named for an earlier time (review of E41: level `past`) */
const QUIET = { level: 'past', categories: ['chest_pain'], headline: '',
  lines: ['Synthetic quiet line about an earlier time.'] };

test('an answer about an earlier time: the quiet line with the next question, and no pause', async () => {
  const fx = await mounted({
    onTurn: (body, world) => {
      world.turns = [{ ...Q1, answer: body.answer, answered_at: 'x' }, Q2];
      world.pending = Q2;
      world.emergency = QUIET;
      world.session = { ...world.session, asked: 2, answered: 1 };
      return { session: world.session, recorded: world.turns[0], question: Q2, done: false, finish_reason: null,
        source: 'ai', model: 'synthetic-model', degraded: false, degraded_reason: null, emergency: QUIET };
    },
  });
  assert.equal(q(fx.target, '.iv-safety'), null);
  send(fx.target, 'Synthetic answer about last year');
  await tick();
  const line = q(fx.target, '.iv-safety');
  assert.ok(line, 'the quiet line is shown');
  assert.equal(line.getAttribute('role'), 'note');
  assert.ok(line.textContent.includes('Synthetic quiet line about an earlier time.'));
  assert.equal(q(fx.target, '.iv-emergency'), null, 'not the loud notice');
  assert.equal(q(fx.target, '.iv-question h2').textContent, 'Which medicines do you take regularly?');
  assert.ok(q(fx.target, '.iv-answer'), 'the interview is not paused');
  assert.equal(q(fx.target, '.iv-next'), null);
  // with the question: straight above its card
  const live = q(fx.target, '.iv-live').childNodes;
  assert.equal(live.indexOf(line) + 1, live.indexOf(q(fx.target, '.iv-question')));
  page.unmount();
  // opened again later: the server still sends it, and the page shows it
  const again = await mounted({ world: { turns: [{ ...Q1, answer: 'x', answered_at: 'x' }, Q2], pending: Q2,
    emergency: QUIET, session: { ...SESS, asked: 2, answered: 1 } } });
  assert.ok(q(again.target, '.iv-safety'));
  assert.equal(q(again.target, '.iv-emergency'), null);
  page.unmount();
});

test('model: a refused reply is the failure it stands for, with its notice', () => {
  assert.equal(refusalOf(null), null);
  assert.equal(refusalOf({ session: SESS, recorded: Q1, question: Q2, emergency: NOTICE }), null, 'an accepted answer');
  const stale = refusalOf({ refused: { code: 'question_moved_on', status: 409, message: 'x' }, emergency: NOTICE });
  assert.deepEqual([stale.status, stale.code, stale.emergency], [409, 'question_moved_on', NOTICE]);
  const saved = { session: SESS, pending: Q2, turns: [{ ...Q1, answer: 'a' }, Q2] };
  assert.match(failedSendText(stale, 't1', saved).text, /already had an answer, so this one was not saved/);
  const consent = refusalOf({ refused: { code: 'consent_required', status: 409, message: 'store' }, emergency: NOTICE });
  assert.match(apiErrorText(consent), /Nothing was saved.*Keep my records in BALM/);
  assert.equal(failedSendText(consent, 't1', { session: SESS, pending: Q1, turns: [Q1] }).keep, true);
  // finished elsewhere: the server still lists the unanswered question as pending,
  // and "try again" would be wrong
  const ended = { session: { ...SESS, status: 'reviewed' }, pending: Q1, turns: [Q1] };
  const gone = refusalOf({ refused: { code: 'bad_request', status: 400, message: 'x' }, emergency: NOTICE });
  assert.match(failedSendText(gone, 't1', ended).text, /already finished, so the answer was not saved/);
  assert.equal(failedSendText(gone, 't1', ended).keep, false);
});
