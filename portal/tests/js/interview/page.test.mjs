/* Interview page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson).
 * Run: node --test tests/js/interview/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/interview/page.js')).default;

const SESS_OPEN = {
  id: 's1', status: 'open', topic: 'symptom timeline', case_ref: null,
  max_turns: 6, asked: 1, answered: 0, finish_reason: null,
  created: '2026-11-07T09:00:00+00:00', updated: '2026-11-07T09:00:00+00:00',
};
const Q1 = {
  id: 't1', session_id: 's1', idx: 0, question: 'What is the main symptom you want to track?',
  answer: null, source: 'ai', model: 'chat-model',
  asked_at: '2026-11-07T09:00:00+00:00', answered_at: null,
};
const SESS_REVIEWED = {
  ...SESS_OPEN, id: 's2', status: 'reviewed', asked: 1, answered: 1,
  finish_reason: 'user_done',
};
const TURN_ANSWERED = { ...Q1, id: 't1b', session_id: 's2', answer: 'Synthetic knee pain', answered_at: '2026-11-07T09:01:00+00:00' };

const ALL_ACTS = { read: true, export: true, annotate: true, close: true };
const ALLOW_S2 = {
  id: 'g1', session_id: 's2', topic: 'symptom timeline', person: { name: 'Dr Syn Clinician' },
  allows: { read: true, export: false, annotate: true, close: false },
  created: '2026-11-08T09:00:00+00:00', expires: '2026-11-22T09:00:00+00:00', status: 'active', ended_at: null,
};
const SHARED_S9 = {
  allow_id: 'g9', member: { name: 'Syn Member' }, allows: ALL_ACTS,
  created: '2026-11-08T09:00:00+00:00', expires: '2026-11-22T09:00:00+00:00',
};
const SESS_SHARED = { ...SESS_REVIEWED, id: 's9', topic: 'family history' };

/* `sharing` = the person's own sharing (overview fields to override); `inbox` =
 * interviews shared WITH the account; `shared` = the allow sent with s9. */
function makeCtx({ role = 'member', sessions = null, createReply = null, turnReply = null,
  sharing = {}, inbox = [], code = null, shared = SHARED_S9, lookup = null, failSharing = false } = {}) {
  const calls = [];
  const state = {
    sessions: sessions ?? [
      { id: 's2', status: 'reviewed', topic: 'symptom timeline', answered: 1, updated: '2026-11-07T09:01:00+00:00' },
    ],
    overview: {
      consent: true, notice: null, allows: [], looks: [], can_receive: role !== 'member',
      limits: { default_days: 14, max_days: 90, choices: [1, 7, 14, 30, 90] }, ...sharing,
    },
    code,
  };
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (state.turned === undefined) state.turned = false;
    if (path === '/api/interview/sharing') {
      if (failSharing) throw Object.assign(new Error('x'), { status: 500, code: 'internal' });
      return JSON.parse(JSON.stringify(state.overview));
    }
    if (path === '/api/interview/shared') return { shared: inbox, count: inbox.length };
    if (path === '/api/interview/sharing/code' && opts.method === 'POST') {
      state.code = 'WXYZ-2345-6789';
      return { code: state.code };
    }
    if (path === '/api/interview/sharing/code') return { code: state.code };
    if (path === '/api/interview/sharing/lookup' && opts.method === 'POST') {
      if (!lookup) throw Object.assign(new Error('no clinician has that code'), { status: 404, code: 'not_found' });
      return { person: { name: lookup } };
    }
    if (path === '/api/interview/sharing/notice/seen' && opts.method === 'POST') {
      state.overview.notice = null;
      return { notice: null };
    }
    if (path === '/api/interview/sessions/s2/allows' && opts.method === 'POST') {
      const allow = { ...ALLOW_S2, id: 'g2', allows: { read: true, ...opts.body.allow } };
      state.overview.allows = [allow, ...state.overview.allows];
      return { allow };
    }
    if (path === '/api/interview/allows/g1/revoke' && opts.method === 'POST') {
      state.overview.allows = state.overview.allows.map((g) => (g.id === 'g1'
        ? { ...g, status: 'revoked', ended_at: '2026-11-09T09:00:00+00:00' } : g));
      return { allow: state.overview.allows.find((g) => g.id === 'g1') };
    }
    if (path === '/api/interview/sessions/s9') {
      return { session: state.s9 || SESS_SHARED, turns: [{ ...TURN_ANSWERED, session_id: 's9' }], pending: null,
        reviews: state.s9notes || [], shared };
    }
    if (path === '/api/interview/sessions/s9/review' && opts.method === 'POST') {
      state.s9notes = [{ id: 'r9', note: opts.body.note, author: 'u-clin', author_name: 'Dr Syn Clinician',
        created: '2026-11-09T10:00:00+00:00' }];
      return { note: state.s9notes[0] };
    }
    if (path === '/api/interview/sessions/s9/close' && opts.method === 'POST') {
      state.s9 = { ...SESS_SHARED, status: 'closed' };
      return { session: state.s9, shared };
    }
    if (path === '/api/interview/summary') {
      return { sessions: state.sessions.length, open: 0, in_progress: 0, awaiting_review: 1, closed: 0, questions_answered: 1 };
    }
    if (path === '/api/interview/sessions' && opts.method === 'POST') {
      if (!createReply) throw new Error('unexpected create');
      return createReply;
    }
    if (path === '/api/interview/sessions') {
      return { sessions: state.sessions, count: state.sessions.length };
    }
    if (path === '/api/interview/sessions/s1/turn' && opts.method === 'POST') {
      if (!turnReply) throw new Error('unexpected turn');
      state.turned = true;
      return turnReply;
    }
    if (path === '/api/interview/sessions/s1') {
      if (state.turned) {
        return {
          session: { ...SESS_OPEN, status: 'in_progress', asked: 2, answered: 1 },
          turns: [TURN_ANSWERED, { ...Q1, id: 't2', idx: 1, question: 'When did it start?' }],
          pending: { ...Q1, id: 't2', idx: 1, question: 'When did it start?' },
          reviews: [],
        };
      }
      return { session: SESS_OPEN, turns: [Q1], pending: Q1, reviews: [] };
    }
    if (path === '/api/interview/sessions/s2') {
      return { session: SESS_REVIEWED, turns: [TURN_ANSWERED], pending: null, reviews: [] };
    }
    if (path === '/api/interview/sessions/s2/review' && opts.method === 'POST') {
      return { note: { id: 'r1', note: opts.body.note, author: 'u-clin', created: '2026-11-07T10:00:00+00:00' } };
    }
    if (path === '/api/interview/sessions/s2/close' && opts.method === 'POST') {
      return { session: { ...SESS_REVIEWED, status: 'closed' } };
    }
    if (path === '/api/interview/sessions/s1/case' && opts.method === 'POST') {
      return { session: { ...SESS_OPEN, case_ref: opts.body.case_ref } };
    }
    if (path === '/api/case/cases') return { cases: state.cases || [] };
    throw new Error('unexpected ' + path);
  };
  return {
    ctx: { api, nav: () => {}, user: { role, display_name: 'Syn Tester' }, route: 'lane', params: {} },
    calls,
    state,
  };
}

async function mounted(opts) {
  const { ctx, calls, state } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, ctx, calls, state };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));

/* ------------------------------------------------------------------ */
test('mount renders head, tabs, new-interview form and empty live panel', async () => {
  const { target } = await mounted({ sessions: [] });
  assert.ok(q(target, 'h1').textContent.includes('Interview'));
  assert.deepEqual(qa(target, '.tab').map((t) => t.textContent), ['Interview', 'All my interviews', 'Sharing']);
  assert.ok(q(target, '.iv-topic'));
  assert.ok(q(target, '.iv-maxturns'));
  assert.ok(target.textContent.includes('No interview open yet'));
  // QA 2026-11-09: the top of the page says what an interview is for
  assert.ok(target.textContent.includes('Answer a few questions about your health in your own words'));
  assert.doesNotMatch(target.textContent, /operator's local model|Question limit/);
  // browser QA 2026-11-10: the consent text says the AI's computers are not this server
  assert.match(target.textContent, /BALM’s built-in AI chooses the questions/);
  assert.doesNotMatch(target.textContent, /AI on this server/);
  const empty = await mounted({ sessions: [] });
  empty.target.querySelector('.tab')[1] && empty.ctx; // list tab exists
});

test('list tab shows sessions with status badges', async () => {
  const { target } = await mounted();
  qa(target, '.tab')[1].dispatch('click', {});
  const rows = qa(target, '.iv-listrow');
  assert.equal(rows.length, 1);
  assert.ok(rows[0].textContent.includes('symptom timeline'));
  // ERRATA E41: finished and shared with nobody is not awaiting review
  assert.ok(rows[0].textContent.includes('Finished, not shared'));
  const shared = await mounted({ sharing: { allows: [ALLOW_S2] } });
  qa(shared.target, '.tab')[1].dispatch('click', {});
  assert.ok(q(shared.target, '.iv-listrow').textContent.includes('Awaiting review'));
});

test('bad topic is rejected locally, nothing posted', async () => {
  const { target, calls } = await mounted({ sessions: [] });
  q(target, '.iv-topic').value = 'ab';
  q(target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  const err = q(target, '.iv-new-error');
  assert.ok(err);
  assert.ok(err.textContent.includes('3 characters'));
  assert.ok(!calls.some((c) => c.opts.method === 'POST'));
});

test('start renders exactly one question with provenance chip', async () => {
  const createReply = {
    session: SESS_OPEN, question: Q1, done: false, finish_reason: null,
    source: 'ai', model: 'chat-model', degraded: false, degraded_reason: null,
  };
  const { target, calls } = await mounted({ sessions: [], createReply });
  q(target, '.iv-topic').value = 'symptom timeline';
  q(target, '.iv-maxturns').value = '6';
  q(target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  const posted = calls.find((c) => c.path === '/api/interview/sessions' && c.opts.method === 'POST');
  assert.equal(posted.opts.body.topic, 'symptom timeline');
  assert.equal(posted.opts.body.max_turns, 6);
  const card = q(target, '.iv-question');
  assert.ok(card);
  assert.equal(qa(target, '.iv-question').length, 1); // EXACTLY one question
  assert.ok(card.textContent.includes('main symptom'));
  const chips = qa(card, '.badge').map((b) => b.textContent);
  assert.deepEqual(chips, ['Asked by the AI']);
  assert.equal(q(card, '.iv-model').textContent, 'Model: chat-model');
  assert.ok(card.textContent.includes('Question 1 of up to 6'));
  // the question being answered leads the page; "start another" is folded below it
  assert.equal(q(target, '.iv-new').parentNode, q(target, '.iv-formlater'));
  assert.equal(q(target, '.iv-formlater').hasAttribute('hidden'), false);
  assert.doesNotMatch(target.textContent, /\bs1\b|ed7412b2/, 'no session id on the page');
  assert.equal(q(target, '.iv-export').getAttribute('href'), '/api/interview/sessions/s1/export?format=txt');
  assert.ok(q(target, '.iv-answer'));
  assert.ok(q(target, '.iv-counter'));
  assert.ok(!q(target, '.degraded'));
});

test('answer posts once, transcript grows, next question renders', async () => {
  const Q2 = { ...Q1, id: 't2', idx: 1, question: 'When did it start?' };
  const turnReply = {
    session: { ...SESS_OPEN, status: 'in_progress', asked: 2, answered: 1 },
    recorded: { ...TURN_ANSWERED, session_id: 's1', idx: 0 },
    question: Q2, done: false, finish_reason: null,
    source: 'ai', model: 'chat-model', degraded: false, degraded_reason: null,
  };
  const { target, calls } = await mounted({ sessions: [], createReply: {
    session: SESS_OPEN, question: Q1, done: false, source: 'ai',
    model: 'chat-model', degraded: false, degraded_reason: null },
    turnReply });
  q(target, '.iv-topic').value = 'symptom timeline';
  q(target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  const box = q(target, '.iv-answer');
  box.value = 'Synthetic knee pain';
  box.dispatch('input', {});
  assert.equal(q(target, '.iv-counter').textContent.startsWith('19'), true);
  const form = box.closest('form');
  form.dispatch('submit', { preventDefault() {} });
  await tick(60);
  const turns = calls.filter((c) => c.path === '/api/interview/sessions/s1/turn');
  assert.equal(turns.length, 1);
  assert.equal(turns[0].opts.body.answer, 'Synthetic knee pain');
  const transcript = qa(target, '.iv-turn');
  assert.ok(transcript.length >= 1, 'the answered question is in the transcript');
  assert.equal(qa(target, '.iv-question').length, 1, 'the new question is shown once, above');
  assert.ok(target.textContent.includes('Synthetic knee pain'));
  assert.ok(target.textContent.includes('When did it start?'));
});

test('degraded create shows the banner and the static chip', async () => {
  const SQ = { ...Q1, source: 'static', model: null,
    question: 'What is the main symptom you want to track?' };
  const { target } = await mounted({ sessions: [], createReply: {
    session: SESS_OPEN, question: SQ, done: false, source: 'static',
    model: null, degraded: true, degraded_reason: 'gate' } });
  q(target, '.iv-topic').value = 'symptom timeline';
  q(target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  const banner = q(target, '.degraded');
  assert.ok(banner);
  assert.match(banner.textContent, /standard written question set/);
  const chip = qa(q(target, '.iv-question'), '.badge').map((b) => b.textContent);
  assert.ok(chip.includes('Standard question'), chip.join('|'));
  assert.equal(q(target, '.iv-model'), null, 'no model named for a standard question');
});

test('done token flow: no more answer box, honest finish label', async () => {
  const turnReply = {
    session: SESS_REVIEWED, recorded: null, question: null, done: true,
    finish_reason: 'user_done', source: null, model: null,
    degraded: false, degraded_reason: null,
  };
  const { target } = await mounted({ sessions: [], createReply: {
    session: SESS_OPEN, question: Q1, done: false, source: 'ai',
    model: 'chat-model', degraded: false, degraded_reason: null }, turnReply });
  q(target, '.iv-topic').value = 'symptom timeline';
  q(target, '.iv-new').dispatch('submit', { preventDefault() {} });
  await tick();
  const box = q(target, '.iv-answer');
  box.value = 'done';
  box.dispatch('input', {});
  box.closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  assert.ok(!q(target, '.iv-answer'));
  // finished is not "waiting for a clinician": nobody can read it until it is shared
  const fin = q(target, '.iv-finished');
  assert.ok(fin.textContent.includes('Finished. Not shared with anyone'));
  assert.ok(fin.textContent.includes('Nobody else can read this interview'));
  assert.doesNotMatch(fin.textContent, /Waiting for clinician review/);
  assert.ok(target.textContent.includes('You said you were done'));
  assert.equal(q(target, '.iv-new').parentNode, q(target, '.iv-formtop'), 'finished: the start form leads again');
  // transcript with the unanswered marker stays visible
  assert.ok(target.textContent.includes('(not answered)') ||
            target.textContent.includes('Synthetic knee pain'));
});

test('nobody sees note or close controls on their own interview, whatever their role', async () => {
  for (const role of ['member', 'clinician', 'admin']) {
    const { target } = await mounted({ role, sessions: [
      { id: 's2', status: 'reviewed', topic: 'symptom timeline', answered: 1, updated: '2026-11-07T09:01:00+00:00' }] });
    await tick();
    assert.ok(!q(target, '.iv-note'), role);
    assert.ok(!q(target, '.iv-acts'), role);
    assert.ok(!qa(q(target, '.iv-live'), '.btn-danger').length, role);
    assert.ok(target.textContent.includes('waiting for a clinician'));
  }
});

test('a finished interview that IS shared says with whom and until when', async () => {
  const { target } = await mounted({ sharing: { allows: [ALLOW_S2] } });
  await tick();
  const fin = q(target, '.iv-finished');
  assert.ok(fin.textContent.includes('Waiting for clinician review'));
  assert.match(fin.textContent, /Shared with Dr Syn Clinician \(until /);
  assert.match(q(target, '.iv-sharedwith-line').textContent, /Shared with Dr Syn Clinician/);
});

/* ---------------------------------------------- an interview shared with me */
async function openShared(opts) {
  const fx = await mounted({ role: 'clinician', sessions: [], code: 'ABCD-EFGH-JKMN',
    inbox: [{ allow_id: 'g9', session_id: 's9', member: { name: 'Syn Member' }, allows: (opts.shared || SHARED_S9).allows,
      created: '2026-11-08T09:00:00+00:00', expires: '2026-11-22T09:00:00+00:00' }], ...opts });
  qa(fx.target, '.tab')[2].dispatch('click', {});
  const row = q(fx.target, '.iv-inbox-row');
  assert.ok(row.textContent.includes('Syn Member shared an interview with you'));
  assert.doesNotMatch(row.textContent, /family history|Synthetic knee pain/, 'the list shows no interview content');
  q(row, '.iv-open-shared').dispatch('click', {});
  await tick(60);
  return fx;
}

test('the person it was shared with reviews and closes through the dialog', async () => {
  const { target, calls } = await openShared({});
  // whose it is, until when, and that looking is recorded
  const banner = q(target, '.iv-shared-banner');
  assert.match(banner.textContent, /Syn Member shared this interview with you until/);
  assert.match(banner.textContent, /Syn Member can see that you did/);
  assert.ok(target.textContent.includes('Synthetic knee pain'));
  assert.equal(q(target, '.iv-answer'), null, 'never an answer box on someone else\'s interview');
  // the reader is not the "You" who ended it
  assert.ok(target.textContent.includes('The person said they were done'));
  assert.equal(target.textContent.includes('You said you were done'), false);
  assert.equal(q(target, '.iv-case'), null);
  assert.equal(q(target, '.iv-share-this'), null);
  assert.equal(q(target, '.iv-export').getAttribute('href'), '/api/interview/sessions/s9/export?format=txt');
  const note = q(target, '.iv-note');
  assert.ok(note, 'note box where the owner allowed notes');
  note.value = 'Synthetic transcript reviewed.';
  note.closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  const rev = calls.find((c) => c.path === '/api/interview/sessions/s9/review');
  assert.equal(rev.opts.body.note, 'Synthetic transcript reviewed.');
  assert.ok(target.textContent.includes('Dr Syn Clinician'), 'the note carries its author\'s name');
  // close via the confirm dialog
  const closeBtn = qa(target, '.btn-danger').find((b) => b.textContent.includes('Close interview'));
  assert.ok(closeBtn);
  closeBtn.dispatch('click', {});
  await tick();
  const dlg = document.body.querySelector('.dialog');
  assert.ok(dlg, 'confirm dialog opened');
  const go = qa(dlg, 'button').find((b) => b.getAttribute('value') === 'confirm');
  assert.ok(go, 'confirm button present');
  go.dispatch('click', {});
  await tick(60);
  const closed = calls.find((c) => c.path === '/api/interview/sessions/s9/close');
  assert.ok(closed, 'close posted after confirm');
  assert.ok(target.textContent.includes('Closed'));
  assert.ok(q(target, '.iv-shared-banner'), 'still shown as someone else\'s interview after closing');
  assert.doesNotMatch(target.textContent, /\bs9\b|\bg9\b/, 'no ids on the page');
});

test('only what the owner ticked is offered', async () => {
  const readOnly = { ...SHARED_S9, allows: { read: true, export: false, annotate: false, close: false } };
  let fx = await openShared({ shared: readOnly });
  assert.equal(q(fx.target, '.iv-note'), null);
  assert.equal(q(fx.target, '.iv-acts'), null);
  assert.equal(q(fx.target, '.iv-export'), null);
  assert.ok(q(fx.target, '.iv-noexport'));
  assert.equal(qa(q(fx.target, '.iv-live'), '.btn-danger').length, 0);
  const noteOnly = { ...SHARED_S9, allows: { read: true, export: false, annotate: true, close: false } };
  fx = await openShared({ shared: noteOnly });
  assert.ok(q(fx.target, '.iv-note'));
  assert.equal(qa(q(fx.target, '.iv-live'), '.btn-danger').length, 0, 'no Close button without the tick');
  assert.equal(q(fx.target, '.iv-export'), null);
});

/* ------------------------------------------------------- the Sharing tab */
function sharePanel(target) { return q(target, '.iv-share'); }

test('sharing: pick an interview, check the code, see the name, tick, share', async () => {
  const { target, calls } = await mounted({ lookup: 'Dr Syn Clinician' });
  qa(target, '.tab')[2].dispatch('click', {});
  const panel = sharePanel(target);
  assert.equal(panel.hasAttribute('hidden'), false);
  assert.match(panel.textContent, /Nobody else can read your interviews unless you share one/);
  assert.deepEqual(qa(panel, '.iv-share-session option').map((o) => o.getAttribute('value')), ['s2']);
  assert.match(q(panel, '.iv-share-session option').textContent, /^symptom timeline · /);
  assert.equal(q(panel, '.iv-share-days'), null, 'no duration or ticks before the person is known');
  q(panel, '.iv-share-code').value = 'abcd efgh-jkmn';
  q(panel, '.iv-share-form').dispatch('submit', { preventDefault() {} });
  await tick();
  const look = calls.find((c) => c.path === '/api/interview/sharing/lookup');
  assert.deepEqual(look.opts.body, { code: 'ABCDEFGHJKMN' });
  assert.match(q(sharePanel(target), '.iv-share-person').textContent, /This code belongs to Dr Syn Clinician/);
  assert.equal(calls.some((c) => /\/allows$/.test(c.path)), false, 'checking the code shares nothing');
  // the server's default length is preselected; nothing is ticked
  const days = q(sharePanel(target), '.iv-share-days');
  assert.equal(days.value, '14');
  const boxes = qa(sharePanel(target), '.iv-share-allow');
  assert.deepEqual(boxes.map((b) => b.getAttribute('value')), ['export', 'annotate', 'close']);
  assert.ok(boxes.every((b) => b.checked !== true));
  days.value = '30';
  boxes[1].checked = true;
  q(sharePanel(target), '.iv-share-form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  const made = calls.find((c) => c.path === '/api/interview/sessions/s2/allows');
  assert.deepEqual(made.opts.body, { code: 'ABCDEFGHJKMN', days: 30,
    allow: { export: false, annotate: true, close: false } });
  const after = sharePanel(target);
  assert.match(q(after, '.iv-share-said').textContent, /Shared with Dr Syn Clinician until .*You can stop at any time/);
  assert.equal(qa(after, '.iv-allow').length, 1);
  assert.match(q(after, '.iv-allow').textContent, /With Dr Syn Clinician/);
  assert.match(q(after, '.iv-allow').textContent, /Can read it and add a note/);
  assert.ok(q(after, '.iv-share-code'), 'the form is ready for another share');
  assert.match(q(target, '.iv-sharedwith-line').textContent, /Shared with Dr Syn Clinician/, 'the interview says so too');
  assert.doesNotMatch(after.textContent, /\bs2\b|\bg2\b|ABCDEFGHJKMN/, 'no ids or codes left on the page');
});

test('sharing: a code that cannot be one is stopped here; a wrong one is said plainly', async () => {
  const { target, calls } = await mounted({});
  qa(target, '.tab')[2].dispatch('click', {});
  q(target, '.iv-share-code').value = 'ABCD';
  q(target, '.iv-share-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.match(q(target, '.iv-share-error').textContent, /does not look like a sharing code/);
  assert.equal(calls.some((c) => c.opts.method === 'POST'), false);
  q(target, '.iv-share-code').value = 'ABCD-EFGH-JKMN';
  q(target, '.iv-share-form').dispatch('submit', { preventDefault() {} });
  await tick();
  assert.match(q(target, '.iv-share-error').textContent, /No clinician has that code/);
  assert.equal(q(target, '.iv-share-person'), null);
  assert.equal(q(target, '.iv-share-code').value, 'ABCD-EFGH-JKMN', 'what was typed is kept');
});

test('sharing: with the consent off the page says how to turn it on and shares nothing', async () => {
  const { target } = await mounted({ sharing: { consent: false } });
  qa(target, '.tab')[2].dispatch('click', {});
  const off = q(target, '.iv-share-off');
  assert.match(off.textContent, /Let a clinician see my shared records/);
  assert.match(off.textContent, /shares nothing by itself/);
  assert.equal(q(off, 'a').getAttribute('href'), '/app/account');
  assert.ok(q(target, '.iv-share-check').hasAttribute('disabled'));
});

test('sharing: stop at any time, through a dialog that says what stopping does', async () => {
  const { target, calls } = await mounted({ sharing: { allows: [ALLOW_S2,
    { ...ALLOW_S2, id: 'g0', status: 'expired', person: { name: 'Dr Old' } }] } });
  qa(target, '.tab')[2].dispatch('click', {});
  assert.equal(qa(target, '.iv-allow').length, 1, 'only what is shared NOW is under Shared now');
  assert.match(q(target, '.iv-ended').textContent, /Sharing that has ended \(1\)/);
  assert.match(q(target, '.iv-ended').textContent, /Dr Old/);
  q(target, '.iv-stop').dispatch('click', {});
  await tick();
  const dlg = qa(document.body, '.dialog').pop();
  assert.match(dlg.textContent, /Stop sharing with Dr Syn Clinician\?/);
  assert.match(dlg.textContent, /starting now/);
  assert.match(dlg.textContent, /cannot be taken back/);
  qa(dlg, 'button').find((b) => b.getAttribute('value') === 'confirm').dispatch('click', {});
  await tick(60);
  assert.ok(calls.find((c) => c.path === '/api/interview/allows/g1/revoke' && c.opts.method === 'POST'));
  assert.equal(qa(target, '.iv-allow').length, 0);
  assert.match(sharePanel(target).textContent, /You are not sharing any interview right now/);
  assert.match(q(target, '.iv-ended').textContent, /Sharing that has ended \(2\)/);
  assert.match(q(target, '.iv-ended').textContent, /You stopped sharing on/);
  assert.match(q(target, '.iv-finished').textContent, /Nobody else can read this interview/);
});

test('sharing: a share on hold (the account cannot be used right now) can still be stopped', async () => {
  const { target } = await mounted({ sharing: { allows: [{ ...ALLOW_S2, status: 'person_unavailable' }] } });
  qa(target, '.tab')[2].dispatch('click', {});
  const row = q(target, '.iv-allow');
  assert.match(row.textContent, /On hold until /);
  assert.ok(q(row, '.iv-stop'), 'it can come back if the account does, so it can be stopped');
  assert.equal(q(target, '.iv-ended'), null);
  // on hold means nobody can read it now
  assert.match(q(target, '.iv-finished').textContent, /Nobody else can read this interview/);
});

test('sharing: who has looked, what they did, when, and which interview', async () => {
  const looks = [
    { seq: 9, when: '2026-11-09T10:05:00+00:00', who: 'Dr Syn Clinician', what: 'export', session_id: 's2', topic: 'symptom timeline' },
    { seq: 8, when: '2026-11-09T10:00:00+00:00', who: 'Dr Syn Clinician', what: 'read', session_id: 's2', topic: 'symptom timeline' },
    { seq: 7, when: '2026-11-08T10:00:00+00:00', who: null, what: 'annotate', session_id: 'gone', topic: null },
  ];
  const { target } = await mounted({ sharing: { looks } });
  qa(target, '.tab')[2].dispatch('click', {});
  const rows = qa(target, '.iv-look');
  assert.equal(rows.length, 3);
  assert.deepEqual(qa(q(target, '.iv-looks'), 'th').map((c) => c.textContent), ['When', 'Who', 'What they did', 'Interview']);
  assert.deepEqual(qa(rows[0], 'td').slice(1).map((c) => c.textContent),
    ['Dr Syn Clinician', 'downloaded a copy', 'symptom timeline']);
  assert.notEqual(qa(rows[0], 'td')[0].textContent, '—', 'the time is shown');
  assert.equal(qa(rows[1], 'td')[2].textContent, 'read it');
  assert.deepEqual(qa(rows[2], 'td').slice(1).map((c) => c.textContent),
    ['An account that no longer exists', 'added a note', 'An interview']);
  assert.doesNotMatch(q(target, '.iv-looks').textContent, /\bs2\b|gone/);
  const none = await mounted({});
  assert.match(q(none.target, '.iv-looks-none').textContent, /Nobody has looked at a shared interview yet/);
});

test('the one-time notice about named sharing shows first and goes when it has been read', async () => {
  const { target, calls } = await mounted({ sharing: { notice: { kind: 'named_person' } } });
  const box = q(target, '.iv-share-notice');
  assert.match(box.textContent, /Sharing has changed/);
  assert.match(box.textContent, /nobody else can read your interviews now/);
  assert.match(box.textContent, /by name under Sharing/);
  q(box, '.iv-notice-open').dispatch('click', {});
  assert.equal(sharePanel(target).hasAttribute('hidden'), false);
  q(box, '.iv-notice-ok').dispatch('click', {});
  await tick();
  assert.ok(calls.find((c) => c.path === '/api/interview/sharing/notice/seen' && c.opts.method === 'POST'));
  assert.equal(q(target, '.iv-share-notice'), null);
  assert.equal(q((await mounted({})).target, '.iv-share-notice'), null);
});

test('a member is never shown the clinician side, and it is never asked for', async () => {
  const { target, calls } = await mounted({});
  assert.equal(q(target, '.iv-inbox'), null);
  assert.equal(calls.some((c) => c.path === '/api/interview/shared' || c.path === '/api/interview/sharing/code'), false);
});

test('clinician: make a sharing code, replace it through a dialog', async () => {
  const { target, calls } = await mounted({ role: 'clinician', sessions: [] });
  qa(target, '.tab')[2].dispatch('click', {});
  const inbox = q(target, '.iv-inbox');
  assert.match(inbox.textContent, /You have no code yet/);
  assert.match(inbox.textContent, /It does not let anyone read anything/);
  assert.match(q(inbox, '.iv-inbox-none').textContent, /No interview is shared with you right now/);
  q(inbox, '.iv-code-new').dispatch('click', {});
  await tick();
  assert.equal(q(target, '.iv-code').textContent, 'WXYZ-2345-6789');
  assert.equal(q(target, '.iv-code-new').textContent, 'Replace the code');
  q(target, '.iv-code-new').dispatch('click', {});
  await tick();
  const dlg = qa(document.body, '.dialog').pop();
  assert.match(dlg.textContent, /old code stops working at once/);
  assert.match(dlg.textContent, /already shared with you stay shared/);
  qa(dlg, 'button').find((b) => b.getAttribute('value') === 'cancel').dispatch('click', {});
  await tick();
  assert.equal(calls.filter((c) => c.path === '/api/interview/sharing/code' && c.opts.method === 'POST').length, 1);
});

test('when sharing cannot be loaded the page says so and offers nothing', async () => {
  const { target } = await mounted({ failSharing: true });
  qa(target, '.tab')[2].dispatch('click', {});
  assert.match(q(sharePanel(target), '.degraded').textContent, /could not be loaded/);
  assert.equal(q(target, '.iv-share-form'), null);
  assert.equal(q(q(target, '.iv-live'), '.degraded'), null);
});

test('case link: the person picks one of their cases by name; the id is posted, never shown or typed', async () => {
  const fx = makeCtx({ sessions: [
    { id: 's1', status: 'open', topic: 'symptom timeline', answered: 0, updated: '2026-11-07T09:00:00+00:00' }] });
  fx.state.cases = [{ id: 'case-2031', title: 'Knee question' }, { id: 'case-9', title: 'Sleep' }];
  const target = new StubNode('div');
  await page.mount(target, fx.ctx);
  await tick();
  const select = q(target, '.iv-case');
  assert.equal(select.tagName.toLowerCase(), 'select');
  assert.deepEqual(qa(select, 'option').map((o) => o.textContent),
    ['Not linked to a case', 'Knee question', 'Sleep']);
  assert.equal(qa(target, 'input').filter((i) => /case/i.test(i.getAttribute('placeholder') || '')).length, 0);
  select.value = 'case-2031';
  select.closest('form').dispatch('submit', { preventDefault() {} });
  await tick(60);
  const link = fx.calls.find((c) => c.path === '/api/interview/sessions/s1/case');
  assert.equal(link.opts.body.case_ref, 'case-2031');
  assert.ok(q(target, '.iv-case-msg').textContent.includes('Linked to Knee question'));
  assert.doesNotMatch(target.textContent, /case-2031/);
});

test('with no cases the link control explains itself instead of asking for an id', async () => {
  const { target } = await mounted({ sessions: [
    { id: 's1', status: 'open', topic: 'symptom timeline', answered: 0, updated: '2026-11-07T09:00:00+00:00' }] });
  await tick();
  assert.equal(q(target, '.iv-case'), null);
  assert.ok(q(target, '.iv-case-msg').textContent.includes('not linked to a case'));
});

test('unmount aborts without throwing', async () => {
  await mounted();
  page.unmount();
  assert.ok(true);
});
