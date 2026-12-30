import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './kit/domstub.mjs';
import { initialTranscript, reduceTranscript, citationHref, evidenceCard, renderRun, mountLitTeam, FOOTER, TEAM_API } from '../../static/shell/lit_team.js';

const ID = `lt_${'a'.repeat(24)}`;
const OTHER = `lt_${'b'.repeat(24)}`;
const evidence = { id: 'E1', doc_id: '12345', title: 'SYNTHETIC trial', journal: 'Fixture journal', year: 2026, snippet: 'An excerpt, not a patient fact.', cite_href: 'https://evil.example/ignored' };
function snapshot(patch = {}) {
  return { id: ID, revision: 1, question: 'Metformin diabetes evidence?', safe_query: 'metformin; diabetes mellitus',
    status: 'running', stage: 'pharmacology', privacy_notice: 'Only concepts leave.', model_notice: 'Same model, different roles.',
    roster: [{ id: 'specialist_a', speaker: 'Aster', role: 'endocrinology', status: 'done' },
      { id: 'refuter', speaker: 'Thorn', role: 'adversarial_refuter', status: 'waiting' }],
    transcript: [{ id: 'specialist_a', speaker: 'Aster', role: 'endocrinology', message: 'Uncertain effect [E1].', citations: ['E1'] }],
    evidence: [evidence], final: null, draft: { saved: true }, ...patch };
}
function finalRun(patch = {}) {
  return snapshot({ revision: 4, status: 'no_consensus', stage: 'finished', consensus: false,
    final: { text: 'Provisional evidence summary. Uncertainty remains [E1].', confidence: 'low', citations: [evidence],
      dissent: [{ speaker: 'Thorn', role: 'adversarial_refuter', message: 'Indirect evidence does not resolve confounding.', citations: ['E1'] }] }, ...patch });
}
const tick = async () => { await new Promise((resolve) => setImmediate(resolve)); };
/** The team-list row of one member (the DOM stub has no attribute-value selectors). */
const memberRow = (root, id) => root.querySelectorAll('[data-agent]').find((n) => n.getAttribute('data-agent') === id);
/** Words a person should never see: role codes, evidence keys, service names. */
const JARGON = /adversarial|refuter|coordinator|evidence_grader|specialist_|endocrinology|pharmacology|\bE[1-8]\b|inference gate|egress|allowlist|redact|privacy filtering|snapshot|transcript service|\/cite|lt_[a-f0-9]{6}/i;


test('reducer initial and unknown events are pure', () => {
  const state = initialTranscript();
  assert.deepEqual(state, { id: null, revision: -1, run: null, error: null });
  assert.equal(reduceTranscript(state, { type: 'unknown' }), state);
});

test('snapshot dedupe and stale versions do not duplicate transcript', () => {
  const state = reduceTranscript(initialTranscript(), { type: 'snapshot', run: snapshot({ revision: 3 }) });
  assert.equal(state.run.transcript.length, 1);
  for (const revision of [3, 2, 0]) assert.equal(reduceTranscript(state, { type: 'snapshot', run: snapshot({ revision }) }), state);
});

test('selected run rejects late snapshots belonging to another run', () => {
  const state = reduceTranscript(initialTranscript(), { type: 'open', id: ID });
  assert.equal(reduceTranscript(state, { type: 'snapshot', run: snapshot({ id: OTHER }) }), state);
});

test('restart replaces prior transcript at a higher revision', () => {
  const before = reduceTranscript(initialTranscript(), { type: 'snapshot', run: snapshot() });
  const after = reduceTranscript(before, { type: 'snapshot', run: snapshot({ revision: 2, transcript: [] }) });
  assert.equal(after.run.transcript.length, 0);
  assert.equal(before.run.transcript.length, 1);
});

test('final snapshot preserves dissent exactly and resets transport error', () => {
  let state = reduceTranscript(initialTranscript(), { type: 'error', message: 'offline' });
  state = reduceTranscript(state, { type: 'snapshot', run: finalRun() });
  assert.equal(state.error, null);
  assert.equal(state.run.final.dissent[0].message, 'Indirect evidence does not resolve confounding.');
});

test('a successful same-revision reconnect clears transport error without duplicating messages', () => {
  let state = reduceTranscript(initialTranscript(), { type: 'snapshot', run: snapshot() });
  state = reduceTranscript(state, { type: 'error', message: 'offline' });
  const next = reduceTranscript(state, { type: 'snapshot', run: snapshot() });
  assert.equal(next.error, null);
  assert.equal(next.run, state.run);
  assert.equal(next.run.transcript.length, 1);
});

test('malformed revision or identifier is ignored', () => {
  const state = initialTranscript();
  for (const patch of [{ id: '../escape' }, { revision: -1 }, { revision: 1.5 }, { revision: '1' }]) {
    assert.equal(reduceTranscript(state, { type: 'snapshot', run: snapshot(patch) }), state);
  }
});

test('reset removes prior evidence and question', () => {
  const state = reduceTranscript(initialTranscript(), { type: 'snapshot', run: finalRun() });
  assert.deepEqual(reduceTranscript(state, { type: 'reset' }), initialTranscript());
});

test('citation links are generated only from exact safe run and evidence keys', () => {
  assert.equal(citationHref(ID, 'E1'), `${TEAM_API}/${ID}/cite/E1`);
  for (const key of ['../E1', 'E9', 'javascript:alert(1)', 'E1 ', 'https://cloud.example']) assert.equal(citationHref(ID, key), null);
  assert.equal(citationHref('../escape', 'E1'), null);
});

test('evidence card ignores foreign URL and treats hostile title as text', () => {
  installDom();
  const hostile = '<img src=x onerror=alert(1)>';
  const card = evidenceCard({ ...evidence, title: hostile }, ID);
  assert.ok(card.textContent.includes(hostile));
  assert.equal(card.querySelectorAll('img').length, 0);
  assert.equal(card.querySelector('a').getAttribute('href'), `${TEAM_API}/${ID}/cite/E1`);
});

test('strict DOM rendering shows named agents and actual deliberation', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  renderRun(root, { ...initialTranscript(), run: snapshot() });
  // Each member is named with what they do and how far they are, in plain
  // words: never the role code the server sends.
  for (const [id, name, task, stateWord] of [['specialist_a', 'Aster', 'hormones and diabetes', 'Done'],
    ['refuter', 'Thorn', 'looks for what is wrong with the first summary', 'Waiting']]) {
    const row = memberRow(root, id);
    assert.ok(row.textContent.includes(name), id);
    assert.ok(row.textContent.includes(task), id);
    assert.ok(row.textContent.includes(stateWord), id);
  }
  assert.doesNotMatch(root.textContent, JARGON);
  assert.equal(root.querySelectorAll('[data-message]').length, 1);
  assert.equal(root.querySelectorAll('[data-final]').length, 0);
});

test('final answer and dissent are separate and never collapsed', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  renderRun(root, { ...initialTranscript(), run: finalRun() });
  assert.ok(root.querySelector('[data-final]').textContent.includes('The reviewers did not agree'));
  const dissent = root.querySelector('[data-dissent]');
  assert.ok(dissent.textContent.includes('Indirect evidence does not resolve confounding.'));
  assert.equal(dissent.hasAttribute('hidden'), false);
  assert.equal(root.querySelectorAll('details').length, 0);
  assert.ok(root.querySelector('[data-final]').textContent.includes('Strength of evidence: limited'));
  assert.ok(root.querySelector('[data-final]').textContent.includes('It is not a probability.'));
});

test('reviewer agreement is labelled as model votes, not independent verification', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  renderRun(root, { ...initialTranscript(), run: finalRun({ consensus: true, status: 'complete' }) });
  assert.ok(root.querySelector('[data-final]').textContent.includes('The reviewers are AI roles that may all run on the same model. When they agree, that is not independent confirmation that the papers are right.'));
});

test('consensus does not manufacture dissent, explicitly states none recorded', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const run = finalRun({ consensus: true });
  run.final.dissent = [];
  renderRun(root, { ...initialTranscript(), run });
  assert.ok(root.querySelector('[data-dissent]').textContent.includes('Neither checker raised a problem with the first summary. That is not proof that the evidence is complete or correct.'));
});

test('litsearch down is explicit saved draft, no fabricated final or citations', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  renderRun(root, { ...initialTranscript(), run: snapshot({ status: 'draft', stage: 'stopped', evidence: [], transcript: [], roster: [],
    reason: 'litsearch_unavailable', reason_message: 'The literature service is unavailable or unconfigured. No answer was produced.' }) });
  assert.ok(root.querySelector('[data-draft]').textContent.includes('Saved draft — no final answer'));
  assert.ok(root.textContent.includes('literature service is unavailable'));
  assert.ok(root.textContent.includes('No papers were retrieved.'));
  assert.equal(root.querySelectorAll('[data-evidence]').length, 0);
  assert.equal(root.querySelectorAll('[data-final]').length, 0);
});

test('panel posts original question, polls real snapshots and shows fixed footer', async () => {
  const doc = installDom(), tasks = [], calls = [];
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false,
    schedule(fn) { tasks.push(fn); return tasks.length; }, cancelSchedule() {},
    api: async (path, options = {}) => { calls.push({ path, options }); return options.method === 'POST' ? snapshot() : finalRun(); },
  });
  root.querySelector('textarea').value = 'Name: SYNTHETIC PRIVATE; Metformin diabetes evidence?';
  await panel.submit(false);
  assert.deepEqual(calls[0].options.body, { question: 'Name: SYNTHETIC PRIVATE; Metformin diabetes evidence?', draft_only: false });
  assert.equal(tasks.length, 1);
  await tasks.shift()();
  assert.equal(calls[1].path, `${TEAM_API}/${ID}`);
  assert.equal(panel.getState().run.status, 'no_consensus');
  assert.ok(root.textContent.includes(FOOTER));
  panel.destroy();
});

test('save draft sends draft_only true and never starts polling', async () => {
  const doc = installDom(), tasks = [], calls = [];
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false, schedule(fn) { tasks.push(fn); },
    api: async (path, options) => { calls.push(options); return snapshot({ status: 'draft', reason_message: 'Question saved as an encrypted draft.', evidence: [], transcript: [] }); } });
  root.querySelector('textarea').value = 'metformin diabetes';
  await panel.submit(true);
  assert.equal(calls[0].body.draft_only, true);
  assert.equal(tasks.length, 0);
  assert.ok(root.textContent.includes('Retry this question'));
  panel.destroy();
});

test('gate down allows editing and retrying a saved draft', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const draft = snapshot({ status: 'draft', reason: 'gate_unavailable', reason_message: 'The local inference gate is unavailable. No answer was produced.', final: null });
  const panel = mountLitTeam(root, { updateHistory: false, api: async () => draft });
  root.querySelector('textarea').value = 'metformin diabetes';
  await panel.submit(false);
  assert.ok(root.querySelector('[data-draft]').textContent.includes('The AI service that runs the review team is not available right now. No answer was produced.'));
  assert.doesNotMatch(root.textContent, JARGON, 'the server\'s wording ("local inference gate") is not shown');
  assert.equal(root.querySelector('button').hasAttribute('disabled'), false);
  assert.equal(panel.getState().run.final, null);
  panel.destroy();
});

test('a slow or cut-off model reply reads as what happened, not as "gate unavailable" (E17 codes)', async () => {
  const cases = [
    ['ai_timeout', 'The AI took too long to answer, so the team stopped. No answer was produced. Please try again.'],
    ['ai_truncated', 'The AI\'s answer was cut off before it finished, so the team stopped. No answer was produced. Please try again.'],
  ];
  for (const [reason, sentence] of cases) {
    const doc = installDom();
    const root = doc.createElement('div');
    const draft = snapshot({ status: 'draft', stage: 'stopped', reason, reason_message: sentence, final: null,
      roster: [{ id: 'specialist_a', speaker: 'Aster', role: 'endocrinology', status: 'done' },
        { id: 'specialist_b', speaker: 'Rowan', role: 'pharmacology', status: 'failed' }] });
    const panel = mountLitTeam(root, { updateHistory: false, api: async () => draft });
    root.querySelector('textarea').value = 'metformin diabetes';
    await panel.submit(false);
    const notice = root.querySelector('[data-draft]');
    assert.ok(notice.textContent.includes(sentence), reason);
    assert.doesNotMatch(notice.textContent, /gate|unavailable|unconfigured/i, 'no "gate unavailable" for a reply that was slow or cut off');
    assert.ok(memberRow(root, 'specialist_b').textContent.includes('Rowan'), 'the member whose turn it was is named');
    assert.ok(memberRow(root, 'specialist_b').textContent.includes('Stopped here'), 'the member whose turn it was is marked');
    assert.ok(memberRow(root, 'specialist_a').textContent.includes('Done'));
    assert.equal(root.querySelectorAll('[data-message]').length, 1, 'what was already said stays on the page');
    assert.ok(root.textContent.includes('Uncertain effect'), 'what was already said stays on the page');
    assert.equal(panel.getState().run.final, null);
    panel.destroy();
  }
});

test('unconfirmed save failure never falsely claims server-side draft saved', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { api: async () => { const e = new Error('consent'); e.code = 'consent_required'; throw e; } });
  root.querySelector('textarea').value = 'metformin diabetes';
  await panel.submit(false);
  assert.ok(root.textContent.includes('Your question is still in the box above; it has not been saved.'));
  assert.ok(root.textContent.includes('The Literature team is switched off for your account'));
  assert.doesNotMatch(root.textContent, /is saved|was saved|Saved draft/);
  assert.equal(root.querySelector('[data-draft]'), null);
  assert.equal(root.querySelector('textarea').value, 'metformin diabetes');
  panel.destroy();
});

test('network failure preserves last confirmed snapshot and offers resume', async () => {
  const doc = installDom(), tasks = [];
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false, schedule(fn) { tasks.push(fn); return 1; }, cancelSchedule() {},
    api: async (path, options) => { if (options?.method === 'POST') return snapshot(); throw new Error('offline'); } });
  root.querySelector('textarea').value = 'metformin diabetes';
  await panel.submit(false);
  await tasks.shift()();
  assert.equal(panel.getState().run.transcript.length, 1);
  assert.ok(root.textContent.includes('This page shows the last update that arrived.'));
  const resume = root.querySelectorAll('button').find((b) => b.textContent === 'Reconnect');
  assert.equal(resume.hasAttribute('hidden'), false);
  panel.destroy();
});

test('destroy cancels polling and ignores late requests', async () => {
  const doc = installDom(), cancelled = [];
  const root = doc.createElement('div');
  let resolve;
  const panel = mountLitTeam(root, { updateHistory: false,
    api: () => new Promise((r) => { resolve = r; }), cancelSchedule(id) { cancelled.push(id); } });
  root.querySelector('textarea').value = 'metformin diabetes';
  const request = panel.submit(false);
  panel.destroy();
  resolve(snapshot());
  await request;
  assert.equal(root.children.length, 0);
  assert.equal(panel.getState().run, null);
});

test('active run prevents duplicate jobs; replay restores encrypted server draft in editor', async () => {
  const doc = installDom(), tasks = [], calls = [];
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false, schedule(fn) { tasks.push(fn); return 1; }, cancelSchedule() {},
    api: async (path, options) => { calls.push(path); return snapshot(); } });
  await panel.open(ID);
  assert.equal(root.querySelector('textarea').value, 'Metformin diabetes evidence?');
  await panel.submit(false);
  assert.equal(calls.length, 1);
  assert.equal(root.querySelector('button').hasAttribute('disabled'), true);
  panel.destroy();
});

test('stale response from previous open cannot overwrite the selected run', async () => {
  const doc = installDom(), resolvers = [];
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false, api: () => new Promise((resolve) => resolvers.push(resolve)) });
  const first = panel.open(ID);
  const second = panel.open(OTHER);
  resolvers[1](finalRun({ id: OTHER }));
  await second;
  resolvers[0](finalRun({ id: ID }));
  await first;
  assert.equal(panel.getState().id, OTHER);
  panel.destroy();
});

test('blank question does not call API', async () => {
  const doc = installDom();
  let calls = 0;
  const panel = mountLitTeam(doc.createElement('div'), { api: async () => { calls += 1; } });
  await panel.submit(false);
  assert.equal(calls, 0);
  panel.destroy();
});

test('product UI has no HTML sink, inline styles or persistent browser question storage', () => {
  const source = readFileSync(new URL('../../static/shell/lit_team.js', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /\.innerHTML\s*=|\.outerHTML\s*=|insertAdjacentHTML|localStorage|sessionStorage|\.style\s*[.=]|style\s*:/);
});
