/* Interview model tests — pure logic, no DOM. Run: node --test tests/js/interview/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  DEGRADE_TEXT, MAX_TURNS_CHOICES, TOPIC_PRESETS, apiErrorText, canAnswer,
  canClose, canReview, caseRefValid, degradeText, exportUrl, finishLabel,
  isClinician, isConsentBlock, normalizeTopic, progressText, sourceChip,
  statusLabel, statusTone, summaryBadges, turnRow, wantsSendKey,
  caseChoices, caseTitle, INTRO,
  SHARE_ACTS, SHARE_CONSENT_OFF, allowsText, canExportShared, dayChoices, allowIsCurrent, allowStatus, lookText,
  normalizeShareCode, personName, shareErrorText, sharedBanner, sharedWithLine, sharingNoticeText,
} from '../../../static/lanes/interview/model.js';

/* ------------------------------------------------------------------ */
test('status labels and tones cover the state machine', () => {
  assert.equal(statusLabel('open'), 'Started');
  assert.equal(statusLabel('in_progress'), 'In progress');
  assert.equal(statusLabel('reviewed'), 'Awaiting review');
  assert.equal(statusLabel('closed'), 'Closed');
  assert.equal(statusLabel('weird'), 'weird');
  assert.equal(statusTone('reviewed'), 'hold');
  assert.equal(statusTone('closed'), 'pass');
});

test('finish labels humanize every stop condition', () => {
  for (const r of ['user_done', 'max_turns', 'model_complete', 'static_exhausted', 'manual']) {
    assert.ok(finishLabel(r));
  }
  assert.equal(finishLabel('user_done'), 'You said you were done');
  assert.equal(finishLabel('static_exhausted'), 'All the standard questions were asked');
  // QA 2026-11-09: an unknown reason never prints its internal id
  assert.equal(finishLabel('weird_reason'), 'The interview was finished');
  assert.equal(finishLabel(''), '');
  // browser QA 2026-11-10: a clinician reading a shared interview is not the "You" who ended it
  assert.equal(finishLabel('user_done', true), 'The person said they were done');
  assert.equal(finishLabel('manual', true), 'The person ended the interview');
  for (const r of ['user_done', 'max_turns', 'model_complete', 'static_exhausted', 'manual', 'weird_reason']) {
    assert.doesNotMatch(finishLabel(r, true), /\bYou\b/, r);
  }
  assert.equal(finishLabel('max_turns', true), finishLabel('max_turns'));
  assert.equal(finishLabel('', true), '');
});

test('degrade text exists for every degraded_reason', () => {
  for (const r of ['gate', 'consent', 'reply']) {
    assert.ok(degradeText(r).length > 20);
  }
  assert.match(degradeText('gate'), /standard written question set/);
  // unknown reason falls back to the gate text, never blank
  assert.equal(degradeText('mystery'), DEGRADE_TEXT.gate);
});

test('source chip labels provenance, never fakes a model', () => {
  const ai = sourceChip({ source: 'ai', model: 'chat-model' });
  assert.equal(ai.text, 'Asked by the AI');
  assert.equal(ai.model, 'chat-model');
  assert.equal(ai.tone, 'run');
  const st = sourceChip({ source: 'static', model: null });
  assert.equal(st.text, 'Standard question');
  assert.equal(st.model, '', 'a standard question never carries a model name');
  assert.equal(st.tone, 'hold');
  assert.match(st.title, /standard written question set/);
  assert.equal(sourceChip(null).text, '');
  // the consent text says the AI's computers are not this server: the chip must not say otherwise
  const unnamed = sourceChip({ source: 'ai', model: null });
  assert.equal(unnamed.title, 'BALM’s built-in AI');
  assert.equal(/on this server/i.test(unnamed.title), false);
});

test('who can act: canAnswer / canReview / canClose / isClinician', () => {
  const member = { role: 'member' };
  const clin = { role: 'clinician' };
  const admin = { role: 'admin' };
  assert.equal(canAnswer({ status: 'open' }), true);
  assert.equal(canAnswer({ status: 'in_progress' }), true);
  assert.equal(canAnswer({ status: 'reviewed' }), false);
  assert.equal(canAnswer({ status: 'closed' }), false);
  assert.equal(canAnswer(null), false);
  assert.ok(isClinician(clin) && isClinician(admin) && !isClinician(member));
  // notes/close: only for an interview SHARED with the viewer, only where its
  // owner ticked them, and only once the applicant finished. No role opens them.
  const all = { allows: { read: true, export: true, annotate: true, close: true } };
  const readOnly = { allows: { read: true, export: false, annotate: false, close: false } };
  const done = { status: 'reviewed' };
  assert.equal(canReview(done, all), true);
  assert.equal(canClose(done, all), true);
  assert.equal(canExportShared(all), true);
  for (const shared of [null, undefined, {}, readOnly, clin, admin, { allows: { annotate: 'yes', close: 1 } }]) {
    assert.equal(canReview(done, shared), false);
    assert.equal(canClose(done, shared), false);
    assert.equal(canExportShared(shared), false);
  }
  assert.equal(canReview({ status: 'in_progress' }, all), false);
  assert.equal(canClose({ status: 'closed' }, all), false);
  assert.equal(canReview(null, all), false);
});

test('topic normalization matches the server rules', () => {
  assert.deepEqual(normalizeTopic('  new   patient '), { ok: true, value: 'new patient' });
  assert.equal(normalizeTopic('ab').ok, false);
  assert.equal(normalizeTopic('').ok, false);
  assert.equal(normalizeTopic(null).ok, false);
  assert.equal(normalizeTopic('x'.repeat(121)).ok, false);
  assert.equal(normalizeTopic('x'.repeat(120)).ok, true);
});

test('case ref charset mirrors the engine regex', () => {
  for (const ok of ['case-1', 'CS:001.a_b', 'x'.repeat(64)]) assert.equal(caseRefValid(ok), true);
  for (const bad of ['', '  ', 'bad ref', '../x', 'x'.repeat(65), '%3e']) {
    assert.equal(caseRefValid(bad), false);
  }
});

test('consent-block and api error text', () => {
  assert.equal(isConsentBlock({ code: 'consent_required' }), true);
  assert.equal(isConsentBlock({ code: 'not_found' }), false);
  const t = apiErrorText({ code: 'consent_required', message: 'store required' }, 'x');
  assert.match(t, /turn on “Keep my records in BALM” under Account → Consents/);
  assert.match(apiErrorText({ code: 'consent_required', message: 'ai_processing' }, 'x'),
    /Let the built-in AI help read my records/);
  assert.equal(apiErrorText(null, 'fallback'), 'fallback');
  // QA 2026-11-09: developer wording from the server never reaches the page
  assert.equal(apiErrorText(new Error('boom'), 'f'), 'f');
  const dev = Object.assign(new Error('topic must be 3..120 chars'), { status: 400, code: 'bad_request' });
  assert.equal(apiErrorText(dev, 'Could not start the interview.'), 'Could not start the interview.');
  const state = Object.assign(new Error('cannot move closed -> open'), { status: 409, code: 'conflict' });
  assert.doesNotMatch(apiErrorText(state, 'x'), /closed -> open/);
  assert.match(apiErrorText(Object.assign(new Error('x'), { status: 404 }), 'f'), /no longer here/);
  assert.match(apiErrorText({ status: 503, code: 'ai_timeout' }, 'f'), /took too long/);       // ERRATA E17
  assert.match(apiErrorText({ status: 503, code: 'ai_truncated' }, 'f'), /cut off/);
  assert.match(apiErrorText({ status: 503, code: 'ai_unavailable' }, 'f'), /not available right now/);
  assert.match(INTRO, /one at a time/);
  assert.doesNotMatch(degradeText('consent'), /ai_processing/);
});

test('turn rows mark unanswered honestly', () => {
  const r1 = turnRow({ question: 'Q?', answer: 'A', source: 'ai', answered_at: 't' }, 0);
  assert.deepEqual([r1.n, r1.answer, r1.tone], [1, 'A', 'pass']);
  const r2 = turnRow({ question: 'Q2?', answer: null, source: 'static' }, 1);
  assert.equal(r2.answer, null);
  assert.equal(r2.tone, 'hold');
  assert.equal(r2.answeredLabel, 'not answered yet');
});

test('progress text exposes counts, cap and pending state', () => {
  const s = { asked: 3, answered: 2, max_turns: 6 };
  assert.equal(progressText(s, { idx: 2 }), 'Question 3 of up to 6');
  assert.equal(progressText(s, null), '2 questions answered');
  assert.equal(progressText({ asked: 1, answered: 1 }, null), '1 question answered');
});

test('summary badges: nothing invented from empty counts', () => {
  assert.deepEqual(summaryBadges(null), []);
  assert.deepEqual(summaryBadges({ sessions: 0 }), []);
  const b = summaryBadges({ sessions: 2, open: 1, in_progress: 1, awaiting_review: 3, questions_answered: 9 });
  assert.equal(b.length, 4);
  assert.deepEqual(b[1], { text: '2 in progress', tone: 'run' });
  assert.deepEqual(b[2], { text: '3 waiting for a clinician', tone: 'hold' });
  assert.deepEqual(b[3], { text: '9 answers saved', tone: '' });
});

test('export url builds the audited endpoint', () => {
  assert.equal(exportUrl('ab12', 'txt'), '/api/interview/sessions/ab12/export?format=txt');
  assert.equal(exportUrl('ab12'), '/api/interview/sessions/ab12/export?format=json');
  assert.equal(exportUrl('a/b', 'txt'), '/api/interview/sessions/a%2Fb/export?format=txt');
});

test('enter sends, shift+enter keeps the newline', () => {
  assert.equal(wantsSendKey({ key: 'Enter', shiftKey: false }), true);
  assert.equal(wantsSendKey({ key: 'Enter', shiftKey: true }), false);
  assert.equal(wantsSendKey({ key: 'a', shiftKey: false }), false);
  assert.equal(wantsSendKey(null), false);
});

test('presets and turn caps are sane constants', () => {
  assert.ok(TOPIC_PRESETS.includes('new patient history'));
  assert.ok(TOPIC_PRESETS.includes('symptom timeline'));
  assert.deepEqual(MAX_TURNS_CHOICES, ['6', '12', '20']);
});


test('cases are offered by name; an id is never asked for', () => {
  const cases = [{ id: '2d9f9067736b6283', title: 'Knee question' }, { id: 'bad id!', title: 'x' },
    { id: 'c2', title: '' }, null];
  assert.deepEqual(caseChoices(cases, ''), [
    { value: '', label: 'Not linked to a case' },
    { value: '2d9f9067736b6283', label: 'Knee question' },
    { value: 'c2', label: 'Untitled case' }]);
  // a link to a case that is not in the list any more is kept as a choice
  assert.deepEqual(caseChoices([], 'old-1').pop(), { value: 'old-1', label: 'A case that is no longer listed' });
  assert.equal(caseChoices(null, '').length, 1);
  assert.equal(caseTitle(cases, '2d9f9067736b6283'), 'Knee question');
  assert.equal(caseTitle(cases, 'gone'), 'a case');
  assert.equal(caseTitle(cases, ''), '');
});


/* ------------------------------------------------------------------ sharing */
const fmt = (iso) => `<${String(iso).slice(0, 10)}>`;

test('sharing code: typed any way, checked before anything is sent', () => {
  assert.deepEqual(normalizeShareCode(' abcd-efgh jkmn '), { ok: true, value: 'ABCDEFGHJKMN' });
  for (const bad of ['', null, 'ABCD', 'ABCD-EFGH-JKM0', 'ABCD-EFGH-JKMI', 'x'.repeat(13)]) {
    const r = normalizeShareCode(bad);
    assert.equal(r.ok, false);
    assert.ok(r.error.length > 20);
  }
});

test('what a allow allows is said in words; reading is always part of it', () => {
  assert.equal(allowsText({}), 'Can read it');
  assert.equal(allowsText({ read: true, export: true }), 'Can read it and download a copy');
  assert.equal(allowsText({ export: true, annotate: true, close: true }),
    'Can read it, download a copy, add a note and close it');
  assert.equal(allowsText({ export: 'yes' }), 'Can read it', 'only a real tick counts');
  assert.deepEqual(SHARE_ACTS.map((a) => a.key), ['export', 'annotate', 'close']);
});

test('how long: the server\'s choices, its default marked', () => {
  const c = dayChoices({ default_days: 14, max_days: 90, choices: [1, 7, 14, 30, 90] });
  assert.deepEqual(c.map((x) => x.label), ['1 day', '7 days', '14 days', '30 days', '90 days']);
  assert.deepEqual(c.filter((x) => x.selected).map((x) => x.value), ['14']);
  assert.equal(dayChoices(null).length, 5);
});

test('every way a allow can stand has plain words, and only "active" is live', () => {
  const base = { expires: '2026-12-01T00:00:00+00:00', ended_at: '2026-11-20T00:00:00+00:00' };
  const seen = new Set();
  for (const status of ['active', 'revoked', 'replaced', 'expired', 'consent_off', 'person_unavailable', 'mystery']) {
    const st = allowStatus({ ...base, status }, fmt);
    assert.equal(st.live, status === 'active');
    assert.ok(st.text.length > 4);
    assert.doesNotMatch(st.text, /_|consent_off|undefined|null/);
    seen.add(st.text);
  }
  assert.equal(seen.size, 7);
  // on hold is not live (nobody can read), but it is still the person's to stop
  assert.match(allowStatus({ ...base, status: 'person_unavailable' }, fmt).text, /^On hold until <2026-12-01>/);
  assert.deepEqual(['active', 'person_unavailable', 'revoked', 'replaced', 'expired', 'consent_off'].map((status) => allowIsCurrent({ status })),
    [true, true, false, false, false, false]);
  assert.equal(allowIsCurrent(null), false);
  assert.equal(allowStatus({ ...base, status: 'active' }, fmt).text, 'Shared until <2026-12-01>');
  assert.match(allowStatus({ ...base, status: 'consent_off' }, fmt).text, /turned sharing off on <2026-11-20>/);
});

test('a look says who, what and which interview', () => {
  assert.deepEqual(['read', 'export', 'annotate', 'close'].map((w) => lookText({ who: 'Dr Syn', what: w, topic: 't' }).what),
    ['read it', 'downloaded a copy', 'added a note', 'closed it']);
  const t = lookText({ who: null, what: 'weird', topic: null });
  assert.equal(t.who, 'An account that no longer exists');
  assert.equal(t.what, 'looked at it');
  assert.equal(t.topic, 'an interview');
  assert.equal(personName({ name: null }), 'an account that no longer exists');
});

test('the shared banner tells the clinician whose it is, until when, and that looking is recorded', () => {
  const b = sharedBanner({ member: { name: 'Syn Member' }, expires: '2026-12-01T00:00:00+00:00',
    allows: { read: true, annotate: true } }, fmt);
  assert.match(b, /^Syn Member shared this interview with you until <2026-12-01>\./);
  assert.match(b, /You can read it and add a note\./);
  assert.match(b, /Syn Member can see that you did/);
  assert.equal(sharedBanner(null, fmt), '');
});

test('who can read a finished interview is never left unsaid', () => {
  const allows = [
    { session_id: 's1', status: 'active', person: { name: 'Dr Syn' }, expires: '2026-12-01T00:00:00+00:00' },
    { session_id: 's1', status: 'revoked', person: { name: 'Dr Old' }, expires: '2026-12-01T00:00:00+00:00' },
    { session_id: 's2', status: 'active', person: { name: 'Dr Other' }, expires: '2026-12-01T00:00:00+00:00' },
  ];
  assert.equal(sharedWithLine(allows, 's1', fmt), 'Shared with Dr Syn (until <2026-12-01>).');
  assert.match(sharedWithLine(allows, 's3', fmt), /^Nobody else can read this interview\./);
  assert.match(sharedWithLine(null, 's1', fmt), /^Nobody else can read this interview\./);
});

test('sharing errors and the one-time notice are plain sentences', () => {
  assert.equal(shareErrorText({ code: 'consent_required', message: 'share_clinician' }), SHARE_CONSENT_OFF);
  assert.match(SHARE_CONSENT_OFF, /Let a clinician see my shared records/);
  assert.match(SHARE_CONSENT_OFF, /shares nothing by itself/);
  assert.match(shareErrorText({ status: 404, code: 'not_found', message: 'no clinician has that code' }), /No clinician has that code/);
  assert.match(shareErrorText({ status: 429, code: 'rate_limited' }), /Too many wrong codes/);
  const dev = Object.assign(new Error('days must be 1..90'), { status: 400, code: 'bad_request' });
  assert.equal(shareErrorText(dev, 'Not shared.'), 'Not shared.');
  for (const text of [shareErrorText(dev), sharingNoticeText({ kind: 'named_person' }), SHARE_CONSENT_OFF]) {
    assert.doesNotMatch(text, /share_clinician|allow|404|consent_required/);
  }
  assert.match(sharingNoticeText({ kind: 'named_person' }), /nobody else can read your interviews now/);
  assert.match(sharingNoticeText({ kind: 'named_person' }), /by name under Sharing/);
  assert.equal(sharingNoticeText(null), '');
  // an act the owner did not tick, or a share that ended
  assert.match(apiErrorText({ status: 403, code: 'forbidden' }, 'f'), /did not allow that/);
  assert.match(apiErrorText({ status: 404 }, 'f'), /no longer shared with you/);
});
