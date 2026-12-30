/* Literature team page: what a first-time, non-technical person sees.
 * Companion to tests/js/lit_team.test.js (state, polling, safety). Every
 * question, paper and reply below is synthetic. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from '../kit/domstub.mjs';
import {
  initialTranscript, renderRun, mountLitTeam, evidenceCard, TEAM_API, FOOTER, COPY, EXAMPLES,
  refTokens, plainRefs, splitPoints, citedNodes, parseCitation, memberTask, memberState, statusLine,
  reasonText, strengthOf, searchTerms, submitError, exportText, lostMembers, historyState, issueGroups,
} from '../../../static/shell/lit_team.js';

const ROOT = new URL('../../../', import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), 'utf8');
const ID = `lt_${'a'.repeat(24)}`;
const tick = async () => { await new Promise((resolve) => setImmediate(resolve)); };
/** Words a person should never see: role codes, evidence keys, service names, ids. */
const JARGON = /adversarial|refuter|coordinator|evidence_grader|specialist_|general_medicine|\bE[1-8]\b|inference gate|egress|allowlist|redact|privacy filtering|snapshot|transcript service|\/cite|lt_[a-f0-9]{6}|unconfigured|litsearch|\bgate\b/i;

const PAPERS = [
  { id: 'E1', doc_id: '90000001', title: 'SYNTHETIC review of splints', journal: 'Fixture Journal', year: 2024, snippet: 'A made-up passage about night splints.' },
  { id: 'E2', doc_id: '90000002', title: 'SYNTHETIC injection cohort', journal: 'Fixture Letters', year: 2021, snippet: 'A made-up passage about injections.' },
  { id: 'E3', doc_id: 'lib:internal-3', title: 'SYNTHETIC title-only record', journal: '', year: null, snippet: 'SYNTHETIC title-only record.' },
];
const ROSTER = [
  ['specialist_a', 'Aster', 'general_medicine'], ['specialist_b', 'Rowan', 'outcomes'], ['methods', 'Sage', 'methods'],
  ['draft', 'Linden', 'coordinator_draft'], ['refuter', 'Thorn', 'adversarial_refuter'], ['grader', 'Flint', 'evidence_grader'],
  ['revision', 'Linden', 'coordinator_revision'],
];
const roster = (done, now = -1, failed = -1) => ROSTER.map(([id, speaker, role], i) => ({ id, speaker, role,
  status: i < done ? 'done' : i === now ? 'reading' : i === failed ? 'failed' : 'waiting' }));
const turn = (i, message, extra = {}) => ({ id: ROSTER[i][0], speaker: ROSTER[i][1], role: ROSTER[i][2], message, citations: ['E1'], ...extra });
function run(patch = {}) {
  return { id: ID, revision: 3, created: '2026-11-10T09:00:00Z', question: 'SYNTHETIC question about splints?',
    safe_query: 'bone health vitamin supplementation; efficacy', status: 'running', stage: 'outcomes', reason: 'none',
    reason_message: '', roster: roster(1, 1), transcript: [turn(0, 'Splints helped in the short term [E1].')],
    evidence: PAPERS, final: null, consensus: false, ...patch };
}
function finished(patch = {}) {
  const issue = { speaker: 'Thorn', role: 'adversarial_refuter', message: 'The passage gives no numbers [E1].', citations: ['E1'] };
  return run({ revision: 16, status: 'complete', stage: 'finished', consensus: true, roster: roster(7),
    transcript: [turn(0, 'Splints helped in the short term [E1].'),
      turn(4, 'The first summary repeats the passages.', { approve: true, challenge: 'E2 has no comparison group.', dissent: [issue] }),
      turn(5, 'Two short passages and one title.', { approve: true, grade: 'low', challenge: 'No effect sizes are given.', dissent: [] })],
    final: { text: 'A night splint helped for six weeks [E1]. Relief after an injection often faded within a year [E2]. E3 was available as a title only.',
      confidence: 'low', citations: PAPERS, dissent: [issue] }, ...patch });
}
function draw(snapshot, view) {
  const doc = installDom();
  const root = doc.createElement('div');
  renderRun(root, { ...initialTranscript(), id: snapshot ? snapshot.id : null, revision: snapshot ? snapshot.revision : -1, run: snapshot }, view);
  return root;
}
const byData = (root, attr, value) => root.querySelectorAll(`[${attr}]`).find((n) => n.getAttribute(attr) === value);
const button = (root, label) => root.querySelectorAll('button').find((b) => b.textContent === label);

/* ------------------------------------------------------------ first sight */

test('the top says what the card is, what to do first, and how it differs from the Library and the Swarm review', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { api: async () => { throw new Error('not called'); } });
  const head = root.querySelector('.page-head');
  assert.equal(head.querySelector('h1').textContent, 'Literature team');
  assert.ok(head.textContent.includes('Ask a health question in plain words.'));
  assert.ok(head.textContent.includes('searches BALM’s index of published medical papers'));
  assert.deepEqual(head.querySelectorAll('a').map((a) => [a.textContent, a.getAttribute('href'), a.hasAttribute('data-nav')]),
    [['Library', '/app/library', true], ['Swarm review', '/app/swarm', true]]);
  assert.ok(head.textContent.includes('there you search the papers and read them yourself'));
  assert.ok(head.textContent.includes('never sees your records'));
  assert.ok(head.textContent.includes('It is not advice about your own case'));
  // The heading is not the V4 guide bubble (that class drew the old intro as a narrow pill).
  assert.equal(root.querySelectorAll('.guide').length, 0);
  assert.equal(root.querySelector('label').textContent, 'Your question');
  const intro = root.querySelector('[data-intro]');
  assert.equal(intro.querySelectorAll('li').length, 3, 'how it works, in three steps');
  assert.ok(intro.textContent.includes('one to three minutes'));
  assert.ok(root.textContent.includes(FOOTER));
  assert.doesNotMatch(root.textContent, JARGON);
  panel.destroy();
});

test('the Ask button stays the first button, and an example fills the box without sending anything', () => {
  const doc = installDom();
  const root = doc.createElement('div');
  let calls = 0;
  const panel = mountLitTeam(root, { api: async () => { calls += 1; } });
  assert.equal(root.querySelector('button').textContent, 'Ask the team');
  assert.equal(root.querySelector('button').getAttribute('type'), 'submit');
  assert.equal(EXAMPLES.length, 3);
  for (const text of EXAMPLES) assert.ok(button(root, text), text);
  button(root, EXAMPLES[1]).click();
  assert.equal(root.querySelector('textarea').value, EXAMPLES[1]);
  assert.equal(calls, 0);
  panel.destroy();
});

test('asking with an empty box says what to do, and typing clears it on the next try', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const calls = [];
  const panel = mountLitTeam(root, { updateHistory: false, schedule() { return 1; }, cancelSchedule() {},
    api: async (path, options) => { calls.push(options); return run({ status: 'queued', stage: 'queued', roster: [], transcript: [], evidence: [] }); } });
  await panel.submit(true);
  assert.equal(root.querySelector('#lit-team-note').textContent, 'Type your question first.');
  assert.equal(calls.length, 0);
  root.querySelector('textarea').value = 'SYNTHETIC question';
  await panel.submit(false);
  assert.equal(root.querySelector('#lit-team-note').textContent, '');
  assert.equal(calls.length, 1);
  panel.destroy();
});

/* ------------------------------------------------------- evidence markers */

test('evidence keys become paper numbers: grouped, bare, a range; other brackets are left alone', () => {
  assert.equal(plainRefs('Both help [E1, E5, E6]. See [E2; E3] and [E1 and E2].'), 'Both help [1, 5, 6]. See [2; 3] and [1 and 2].');
  assert.equal(plainRefs('E4 has no data, unlike E2. E5–E6 are small. Then E7 [E7] differs.'),
    'Paper 4 has no data, unlike paper 2. Papers 5–6 are small. Then paper 7 [7] differs.');
  assert.equal(plainRefs('A dose [10 mg] and a note [see E3 below] stay as written.'), 'A dose [10 mg] and a note [see E3 below] stay as written.');
  assert.equal(plainRefs('E2F1 and HbE1 are not papers.'), 'E2F1 and HbE1 are not papers.');
  assert.deepEqual(refTokens('x [E1, E2] y').filter((t) => t.ref).map((t) => t.ref), ['E1', 'E2']);
  assert.equal(plainRefs(''), '');
  assert.equal(plainRefs(null), '');
});

test('each number is a link to that paper on the page; a key with no paper behind it is not a link', () => {
  installDom();
  const nodes = citedNodes('Helped [E1, E2]; E9 is unknown.', PAPERS);
  const links = nodes.filter((n) => typeof n !== 'string');
  assert.deepEqual(links.map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('data-ref')]),
    [['1', '#lt-paper-1', 'E1'], ['2', '#lt-paper-2', 'E2']]);
  assert.equal(links[0].getAttribute('aria-label'), 'Paper 1: SYNTHETIC review of splints');
  assert.equal(nodes.map((n) => (typeof n === 'string' ? n : n.textContent)).join(''), 'Helped [1, 2]; paper 9 is unknown.');
  // The link moves the page to the card; it never changes the address (which names the review).
  let prevented = false;
  links[0].dispatch('click', { preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
});

test('a summary paragraph is read as short points; abbreviations and initials do not end a point', () => {
  assert.deepEqual(splitPoints('Splints helped [E1]. Injections faded, e.g. within a year [E2]. Surgery vs. injection is open. Odd.'),
    ['Splints helped [E1].', 'Injections faded, e.g. within a year [E2].', 'Surgery vs. injection is open. Odd.']);
  assert.deepEqual(splitPoints('Vitamin D. A second sentence about et al. Smith follows here.'),
    ['Vitamin D. A second sentence about et al. Smith follows here.']);
  assert.deepEqual(splitPoints('One sentence only'), ['One sentence only']);
  assert.deepEqual(splitPoints('   '), []);
});

/* ---------------------------------------------------------- while it runs */

test('a running review says who is working, which step it is and how long it usually takes', () => {
  assert.equal(statusLine(run({ status: 'queued', stage: 'queued', roster: [] })), 'Waiting to start.');
  assert.equal(statusLine(run({ stage: 'retrieval', roster: roster(0) })), 'Searching the paper index. This step usually takes 10 to 30 seconds.');
  assert.equal(statusLine(run()), 'Rowan reads the papers with an eye on what happened to the people studied. Step 3 of 8.');
  assert.equal(statusLine(run({ stage: 'adversarial_refuter', roster: roster(4, 4) })), 'Thorn looks for what is wrong with the first summary. Step 6 of 8.');
  const root = draw(run());
  const status = root.querySelectorAll('p').find((p) => p.getAttribute('role') === 'status');
  assert.equal(status.textContent, 'Rowan reads the papers with an eye on what happened to the people studied. Step 3 of 8.');
  assert.equal(status.getAttribute('aria-live'), 'polite');
  assert.ok(root.textContent.includes('A review usually takes one to three minutes.'));
  assert.equal(root.querySelectorAll('[data-agent]').length, 8, 'the paper search and seven members');
  assert.ok(byData(root, 'data-agent', 'search').textContent.includes('Done: 3 papers'));
  assert.ok(byData(root, 'data-agent', 'specialist_b').textContent.includes('Working now'));
  assert.ok(byData(root, 'data-agent', 'grader').textContent.includes('Waiting'));
  assert.equal(root.querySelector('[data-safe-query]').textContent, 'bone health vitamin supplementation, efficacy');
  assert.equal(root.querySelectorAll('[data-final]').length, 0);
  assert.doesNotMatch(root.textContent, JARGON);
});

test('every role the server can name has a plain description; an unknown one never shows its code', () => {
  for (const role of ['endocrinology', 'pharmacology', 'cardiology', 'outcomes', 'oncology', 'genomics', 'imaging',
    'diagnostic_accuracy', 'infectious_disease', 'public_health', 'neuroscience', 'general_medicine']) {
    const task = memberTask({ id: 'specialist_a', role });
    assert.match(task, /^reads the papers with an eye on \S/, role);
    assert.ok(!task.includes('_') && !task.includes(role), role);
  }
  assert.equal(memberTask({ id: 'specialist_b', role: 'future_role_code' }), 'reads the papers');
  assert.equal(memberTask({ id: 'methods', role: 'methods' }), 'checks how the studies were done');
  assert.equal(memberTask({ id: 'revision', role: 'coordinator_revision' }), 'rewrites the summary after the two checks');
  assert.equal(memberTask(null), 'reads the papers');
  assert.deepEqual(memberState({ status: 'waiting' }, true), ['Waiting', '']);
  assert.deepEqual(memberState({ status: 'waiting' }, false), ['Did not get a turn', '']);
  assert.deepEqual(memberState({ status: 'reading' }, false), ['Stopped here', 'fail'], 'never "working" once the review ended');
  assert.deepEqual(memberState({ status: 'failed' }, false), ['Stopped here', 'fail']);
  // a reader the review carried on without is not "where it stopped"
  assert.deepEqual(memberState({ status: 'failed', error_code: 'ai_timeout' }, true), ['Could not answer', 'fail']);
  assert.deepEqual(memberState({ status: 'failed', error_code: 'ai_timeout' }, false), ['Could not answer', 'fail']);
});

/* ------------------------------------------------------- when it stops */

test('every reason a review can stop for is one plain sentence, whatever the server wording', () => {
  const server = {
    saved_by_user: 'Question saved as an encrypted draft. No search or model was run.',
    redaction_empty: 'No supported medical concepts remained after privacy filtering. Rephrase as a general literature question without personal details.',
    litsearch_unavailable: 'The literature service is unavailable or unconfigured. No answer was produced.',
    litsearch_timeout: '',
    cancelled_by_user: '',
    litsearch_refused: 'The literature endpoint was refused by the egress allowlist. No answer was produced.',
    no_evidence: 'The literature service returned no usable references. No answer was produced.',
    gate_unavailable: 'The local inference gate is unavailable or unconfigured. No answer was produced.',
    gate_refused: 'The inference endpoint was refused by the egress allowlist. No answer was produced.',
    invalid_agent_output: 'A team member returned an invalid or unsupported answer. The mandatory evidence checks did not complete.',
    consent_revoked: 'Required consent was revoked before the team completed. No answer was produced.',
    worker_failed: 'The background task could not complete. Your question is still saved as a draft.',
    resource_budget: 'The bounded review exceeded its token budget. No answer was produced.',
  };
  for (const [reason, message] of Object.entries(server)) {
    const text = reasonText({ reason, reason_message: message });
    assert.doesNotMatch(text, JARGON, reason);
    assert.doesNotMatch(text, /token|endpoint|background task|concepts|encrypted/i, reason);
    assert.ok(text.length > 40 && /[.]$/.test(text), reason);
    const root = draw(run({ status: 'draft', stage: 'stopped', reason, reason_message: message, roster: [], transcript: [], evidence: [] }));
    assert.ok(root.querySelector('[data-draft]').textContent.includes(text), reason);
    assert.doesNotMatch(root.textContent, JARGON, reason);
  }
  // A reason the page does not know is shown as the server worded it; none at all still says what happened.
  assert.equal(reasonText({ reason: 'future_code', reason_message: 'A sentence from the server.' }), 'A sentence from the server.');
  assert.match(reasonText({}), /could not finish this review\. No answer was produced\./);
});

test('a question with no topic BALM knows says so, shows how to word one, and lists no papers', () => {
  const root = draw(run({ status: 'draft', stage: 'stopped', reason: 'redaction_empty', safe_query: '', roster: [], transcript: [], evidence: [] }));
  const notice = root.querySelector('[data-draft]');
  assert.ok(notice.textContent.includes('BALM did not find a medical topic it knows in your question, so nothing was searched.'));
  assert.ok(notice.textContent.includes('Name the condition, test or treatment in other words and try again.'));
  assert.ok(notice.textContent.includes('For example: “treatments for carpal tunnel syndrome”'));
  assert.ok(notice.textContent.includes('Your question is still in the box above.'));
  assert.equal(root.querySelectorAll('[data-evidence-board]').length, 0, 'nothing was searched, so no "papers" section');
  assert.equal(root.querySelectorAll('[data-agent]').length, 0);
});

test('a review that stopped part-way keeps what was said, marks where it stopped and who never got a turn', () => {
  const root = draw(run({ status: 'draft', stage: 'stopped', reason: 'invalid_agent_output', roster: roster(1, -1, 1) }));
  assert.ok(byData(root, 'data-agent', 'specialist_a').textContent.includes('Done'));
  assert.ok(byData(root, 'data-agent', 'specialist_b').textContent.includes('Stopped here'));
  for (const id of ['methods', 'draft', 'refuter', 'grader', 'revision']) {
    assert.ok(byData(root, 'data-agent', id).textContent.includes('Did not get a turn'), id);
  }
  assert.doesNotMatch(root.textContent, /Waiting|Working now/, 'nothing reads as still running');
  assert.equal(root.querySelectorAll('[data-message]').length, 1);
  assert.ok(root.querySelector('[data-transcript]').textContent.includes('What the team said before it stopped'));
  assert.equal(root.querySelectorAll('[data-evidence]').length, 3, 'the papers that were found stay on the page');
  assert.equal(root.querySelectorAll('[data-final]').length, 0);
});

/* ----------------------------------------------------------- the answer */

test('a finished review leads with the answer as points, each linked to its papers, and a strength label', () => {
  const root = draw(finished());
  const sections = root.children.map((c) => ['data-final', 'data-dissent', 'data-evidence-board', 'data-limits', 'data-transcript']
    .find((a) => c.hasAttribute(a))).filter(Boolean);
  assert.deepEqual(sections, ['data-final', 'data-dissent', 'data-evidence-board', 'data-limits', 'data-transcript']);
  const answer = root.querySelector('[data-final]');
  assert.equal(answer.querySelector('h2').textContent, 'What the papers say');
  const points = answer.querySelectorAll('li');
  assert.deepEqual(points.map((li) => li.textContent), ['A night splint helped for six weeks [1].',
    'Relief after an injection often faded within a year [2].', 'Paper 3 was available as a title only.']);
  assert.deepEqual(points.map((li) => li.querySelectorAll('a').map((a) => a.getAttribute('href'))), [['#lt-paper-1'], ['#lt-paper-2'], ['#lt-paper-3']]);
  const strength = answer.querySelector('.strength');
  assert.equal(strength.textContent, 'Strength of evidence: limited');
  assert.equal(strength.querySelectorAll('i').filter((i) => i.classList.contains('on')).length, 1);
  assert.ok(answer.textContent.includes('Written by AI reviewers from one short passage of each paper, not from the full papers.'));
  assert.doesNotMatch(root.textContent, JARGON);
  assert.deepEqual(strengthOf({ confidence: 'moderate' }), ['some evidence', 2]);
  assert.deepEqual(strengthOf({ confidence: 'low' }), ['limited', 1]);
  assert.deepEqual(strengthOf({}), ['not graded', 0]);
});

test('a provisional summary is headed as one, and the server\'s own prefix is not repeated under it', () => {
  const snapshot = finished({ status: 'no_consensus', consensus: false });
  snapshot.final.text = `Provisional evidence summary — the team did not reach consensus. ${snapshot.final.text}`;
  const answer = draw(snapshot).querySelector('[data-final]');
  assert.equal(answer.querySelector('h2').textContent, 'The reviewers did not agree: a provisional summary');
  assert.equal(answer.querySelectorAll('li')[0].textContent, 'A night splint helped for six weeks [1].');
  assert.match(exportText(snapshot), /PROVISIONAL SUMMARY \(the reviewers did not agree\)/);
});

test('what the checkers questioned is on screen with who raised it; the discussion is behind a button', () => {
  const root = draw(finished());
  const questioned = root.querySelector('[data-dissent]');
  assert.equal(questioned.querySelector('h2').textContent, 'What the two checkers questioned1');
  assert.ok(questioned.textContent.includes('Thorn · challenger'));
  assert.ok(questioned.textContent.includes('The passage gives no numbers [1].'));
  assert.ok(questioned.textContent.includes('The final summary was written after them; the team does not record which of them it settled.'));
  assert.equal(questioned.hasAttribute('hidden'), false);
  for (let n = questioned; n; n = n.parentNode) assert.equal(n.hasAttribute && n.hasAttribute('hidden'), false);
  const talk = root.querySelector('[data-transcript]');
  const body = talk.querySelector('#lt-talk-body');
  const toggle = button(talk, 'Show the discussion');
  assert.equal(body.hasAttribute('hidden'), true);
  assert.equal(toggle.getAttribute('aria-expanded'), 'false');
  assert.equal(toggle.getAttribute('aria-controls'), 'lt-talk-body');
  toggle.click();
  assert.equal(body.hasAttribute('hidden'), false);
  assert.equal(toggle.getAttribute('aria-expanded'), 'true');
  assert.equal(toggle.textContent, 'Hide the discussion');
  assert.equal(body.querySelectorAll('[data-message]').length, 3);
  const grader = byData(body, 'data-message', 'grader');
  assert.ok(grader.textContent.includes('Flint — grades how strong the evidence is'));
  assert.ok(grader.textContent.includes('Verdict: the first summary can stand, with the points raised. Evidence grade: limited.'));
  assert.ok(byData(body, 'data-message', 'refuter').textContent.includes('Strongest objectionPaper 2 has no comparison group.'));
  assert.equal(root.querySelectorAll('details').length, 0);
});

test('what the review did not cover: the words that were searched, passages not full papers, no records', () => {
  const limits = draw(finished()).querySelector('[data-limits]');
  assert.equal(limits.querySelector('h2').textContent, 'What this review did not cover');
  assert.equal(limits.querySelector('[data-safe-query]').textContent, 'bone health vitamin supplementation, efficacy');
  assert.ok(limits.textContent.includes('Words in your question that are not on its list of medical topics were left out of the search.'));
  assert.ok(limits.textContent.includes('The team read one short passage from each of 3 papers. It did not read the full papers'));
  assert.ok(limits.textContent.includes('It did not look at your records.'));
  assert.equal(searchTerms({ safe_query: ' a ; b;; ' }), 'a, b');
  assert.equal(searchTerms({}), '');
});

/* -------------------------------------------------------------- papers */

test('a paper shows its number, title, journal and year and the passage; ids that mean nothing to a person are hidden', () => {
  installDom();
  const card = evidenceCard(PAPERS[0], ID);
  assert.equal(card.getAttribute('id'), 'lt-paper-1');
  assert.equal(card.querySelector('h3').textContent, 'Paper 1: SYNTHETIC review of splints');
  assert.equal(card.querySelector('.cm').textContent, 'Fixture Journal · 2024PubMed ID 90000001');
  assert.equal(card.querySelector('blockquote').textContent, 'A made-up passage about night splints.');
  assert.ok(card.textContent.includes('Passage the team read'));
  const bare = evidenceCard(PAPERS[2], ID);
  assert.ok(!bare.textContent.includes('lib:internal-3'), 'an index id is not shown');
  assert.equal(bare.querySelector('.cm'), null, 'no journal, year or PubMed number: no empty line');
  assert.equal(bare.querySelector('blockquote'), null);
  assert.ok(bare.textContent.includes('The paper index returned only this paper’s title, so the team could not read what it found.'));
  assert.doesNotMatch(card.textContent + bare.textContent, /E[1-8]\b|Retrieved excerpt|\/cite/);
});

test('a citation opens in place as readable lines, closes again, and is fetched once', async () => {
  installDom();
  const fetched = [];
  const bibtex = '@article{Synthetic2024,\n  title = {SYNTHETIC review of splints.},\n  journal = {Fixture Journal},\n  year = {2024},\n  doi = {10.0000/synthetic.1},\n  pmid = {90000001}\n}';
  const card = evidenceCard(PAPERS[0], ID, { fetchText: async (href) => { fetched.push(href); return bibtex; } });
  const link = card.querySelector('a');
  const box = card.querySelector('.lt-cite');
  assert.equal(link.textContent, 'Show citation');
  assert.equal(link.getAttribute('href'), `${TEAM_API}/${ID}/cite/E1`);
  assert.equal(box.hasAttribute('hidden'), true);
  let prevented = 0;
  const click = () => link.dispatch('click', { preventDefault() { prevented += 1; } });
  click(); await tick();
  assert.equal(prevented, 1, 'the raw citation file is not opened in a new tab');
  assert.equal(box.hasAttribute('hidden'), false);
  assert.deepEqual(box.querySelectorAll('p').map((p) => p.textContent),
    ['SYNTHETIC review of splints. Fixture Journal. 2024.', 'DOI: 10.0000/synthetic.1', 'PubMed ID: 90000001']);
  assert.equal(link.textContent, 'Hide citation');
  assert.equal(link.getAttribute('aria-expanded'), 'true');
  click(); await tick();
  assert.equal(box.hasAttribute('hidden'), true);
  click(); await tick();
  assert.deepEqual(fetched, [`${TEAM_API}/${ID}/cite/E1`], 'fetched once');
  assert.deepEqual(parseCitation('not a citation format'), { raw: 'not a citation format', lines: [] });
});

test('a citation that cannot be fetched says so in plain words and can be tried again', async () => {
  installDom();
  let fail = true;
  const card = evidenceCard(PAPERS[0], ID, { fetchText: async () => { if (fail) throw new Error('503'); return '@article{x,\n  title = {SYNTHETIC title},\n}'; } });
  const link = card.querySelector('a');
  link.click(); await tick();
  assert.equal(card.querySelector('.lt-cite').textContent, 'The citation could not be fetched just now. Try again in a minute.');
  fail = false;
  link.click(); link.click(); await tick();
  assert.equal(card.querySelector('.lt-cite').textContent, 'SYNTHETIC title.');
});

/* ------------------------------------------------- keeping a result */

test('the text to keep carries the question, the search words, the points, the questions raised and the papers', () => {
  const text = exportText(finished());
  const lines = text.split('\n');
  assert.equal(lines[0], 'BALM Literature team review');
  assert.ok(lines.includes('Question: SYNTHETIC question about splints?'));
  assert.ok(lines.includes('Asked: 2026-11-10'));
  assert.ok(lines.includes('BALM searched its paper index for: bone health vitamin supplementation, efficacy'));
  assert.ok(lines.includes('SUMMARY (the reviewers agreed)'));
  assert.ok(lines.includes('- A night splint helped for six weeks [1].'));
  assert.ok(lines.includes('- Paper 3 was available as a title only.'));
  assert.ok(lines.includes('- Thorn (challenger): The passage gives no numbers [1].'));
  assert.ok(lines.includes('[1] SYNTHETIC review of splints. Fixture Journal. 2024. PubMed ID 90000001.'));
  assert.ok(lines.includes('[3] SYNTHETIC title-only record.'));
  assert.equal(lines.at(-1), FOOTER);
  assert.doesNotMatch(text, JARGON);
  const none = finished();
  none.final.dissent = [];
  assert.ok(exportText(none).includes(COPY.noneQuestioned));
});

test('Download and Copy hand over that text; a browser that cannot copy says what to do instead', async () => {
  const snapshot = finished();
  const got = [];
  let root = draw(snapshot, { download: (name, text) => got.push(['file', name, text]), copy: async (text) => { got.push(['copy', text]); } });
  button(root, 'Download as text').click();
  button(root, 'Copy summary').click(); await tick();
  assert.deepEqual(got.map((g) => g[0]), ['file', 'copy']);
  assert.equal(got[0][1], 'balm-literature-review-aaaaaaaa.txt');
  assert.equal(got[0][2], exportText(snapshot));
  assert.equal(got[1][1], exportText(snapshot));
  assert.equal(root.querySelector('.lt-keep-note').textContent, 'Copied.');
  root = draw(snapshot, { copy: async () => { throw new Error('no clipboard'); } });
  button(root, 'Copy summary').click(); await tick();
  assert.equal(root.querySelector('.lt-keep-note').textContent, 'Copying is not available in this browser. Use Download as text instead.');
});

async function mountFinished(api) {
  const doc = installDom();
  const root = doc.createElement('div');
  const snapshot = finished();
  const panel = mountLitTeam(root, { updateHistory: false, api: async (path, options = {}) => {
    if (path.startsWith(TEAM_API)) return snapshot;
    return api(path, options);
  } });
  await panel.open(ID);
  return { root, panel, snapshot };
}

test('Add to a case: open cases only, the review goes in as a note through the Cases card', async () => {
  const calls = [];
  const { root, panel, snapshot } = await mountFinished(async (path, options) => {
    calls.push([path, options.method || 'GET', options.body]);
    if (path === '/api/case/cases') return { cases: [{ id: 'c_open1', title: 'SYNTHETIC index case', status: 'active' },
      { id: 'c_done', title: 'SYNTHETIC closed case', status: 'closed' }, { id: '../x', title: 'bad id', status: 'active' }] };
    return { note: { id: 'n1' } };
  });
  button(root, 'Add to a case').click(); await tick();
  assert.deepEqual(root.querySelectorAll('option').map((o) => [o.getAttribute('value'), o.textContent]), [['c_open1', 'SYNTHETIC index case']]);
  root.querySelector('select').value = 'c_open1';
  button(root, 'Add as a note').click(); await tick();
  assert.deepEqual(calls[1], ['/api/case/cases/c_open1/notes', 'POST', { body: exportText(snapshot), on_sheet: false }]);
  const note = root.querySelector('.lt-keep-note');
  assert.ok(note.textContent.includes('Added to “SYNTHETIC index case” as a note.'));
  assert.equal(note.querySelector('a').getAttribute('href'), '/app/case');
  assert.equal(root.querySelector('.lt-case').hasAttribute('hidden'), true);
  panel.destroy();
});

test('Add to a case: no open case, a server without Cases, and a failed save are each said plainly', async () => {
  let first = await mountFinished(async () => ({ cases: [{ id: 'c_done', title: 'SYNTHETIC closed case', status: 'closed' }] }));
  button(first.root, 'Add to a case').click(); await tick();
  assert.ok(first.root.querySelector('.lt-keep-note').textContent.includes('You have no open case to add this to.'));
  assert.equal(first.root.querySelector('.lt-keep-note').querySelector('a').getAttribute('href'), '/app/case');
  first.panel.destroy();
  first = await mountFinished(async () => { throw Object.assign(new Error('nf'), { status: 404 }); });
  button(first.root, 'Add to a case').click(); await tick();
  assert.equal(first.root.querySelector('.lt-keep-note').textContent, 'Cases are not available on this server.');
  first.panel.destroy();
  first = await mountFinished(async (path) => {
    if (path === '/api/case/cases') return { cases: [{ id: 'c1', title: 'SYNTHETIC case', status: 'gate' }] };
    throw Object.assign(new Error('x'), { status: 500, code: 'internal' });
  });
  button(first.root, 'Add to a case').click(); await tick();
  button(first.root, 'Add as a note').click(); await tick();
  assert.equal(first.root.querySelector('.lt-keep-note').textContent, 'The note could not be added. Try again in a minute.');
  assert.equal(button(first.root, 'Add as a note').hasAttribute('disabled'), false);
  first.panel.destroy();
});

/* -------------------------------------------------------------- errors */

test('a question that cannot be sent says why in plain words and never claims it was saved', () => {
  const consent = submitError({ code: 'consent_required', status: 409, message: 'ai_processing' });
  assert.ok(consent.text.includes('“Let the built-in AI help read my records” is not turned on.'));
  assert.ok(consent.text.includes('Open Account, choose Consents and turn it on.'));
  assert.deepEqual(consent.link, { href: '/app/account', label: 'Open Account' });
  // The team reads published papers, never a person's records: it does not need
  // the Swarm review permission and the page never sends anyone to switch it on.
  const other = submitError({ code: 'consent_required', status: 409, message: 'swarm' });
  assert.ok(other.text.includes('a permission the Literature team needs is not turned on.'));
  assert.doesNotMatch(other.text, /Swarm/);
  assert.ok(submitError({ code: 'consent_required', message: 'literature' }).text.includes('“Search medical literature for my questions”'));
  assert.ok(submitError({ code: 'team_busy', status: 409 }).text.startsWith('A review you started earlier is still running.'));
  assert.ok(submitError({ code: 'network', status: 0 }).text.startsWith('BALM could not be reached.'));
  assert.ok(submitError({ code: 'bad_request', status: 400 }).text.includes('between 1 and 4,000 characters'));
  assert.ok(submitError({ code: 'internal', status: 500, message: 'Traceback: boom' }).text.startsWith('The review could not be started.'));
  for (const error of [{ code: 'consent_required', message: 'store' }, { code: 'network', status: 0 }, { status: 400 }, { status: 500, message: 'Traceback: boom' }]) {
    const { text } = submitError(error);
    assert.ok(text.includes('it has not been saved'), JSON.stringify(error));
    assert.doesNotMatch(text, /Traceback|boom|server-side|inference/);
  }
});

test('a consent wall links to Account; a review still running elsewhere can be shown again', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  let mode = 'consent';
  const calls = [];
  const panel = mountLitTeam(root, { updateHistory: false, schedule() { return 1; }, cancelSchedule() {},
    api: async (path, options = {}) => {
      calls.push([options.method || 'GET', path]);
      if (options.method !== 'POST') return run();
      if (mode === 'ok') return run();
      throw Object.assign(new Error(mode === 'consent' ? 'ai_processing' : 'busy'), { code: mode === 'consent' ? 'consent_required' : 'team_busy', status: 409 });
    } });
  root.querySelector('textarea').value = 'SYNTHETIC question';
  await panel.submit(false);
  const notice = root.querySelectorAll('div').find((d) => d.getAttribute('role') === 'alert');
  assert.ok(notice.textContent.includes('“Let the built-in AI help read my records” is not turned on.'));
  assert.equal(notice.querySelector('a').getAttribute('href'), '/app/account');
  assert.equal(root.querySelector('[data-intro]'), null);
  mode = 'ok';
  await panel.submit(false);               // a review starts and is remembered for this visit
  panel.destroy();
  const again = doc.createElement('div');
  mode = 'busy';
  const second = mountLitTeam(again, { updateHistory: false, schedule() { return 1; }, cancelSchedule() {},
    api: async (path, options = {}) => {
      if (options.method === 'POST') throw Object.assign(new Error('busy'), { code: 'team_busy', status: 409 });
      return run();
    } });
  again.querySelector('textarea').value = 'SYNTHETIC second question';
  await second.submit(false);
  assert.ok(again.textContent.includes('A review you started earlier is still running.'));
  button(again, 'Show the running review').click(); await tick(); await tick();
  assert.equal(second.getState().run.id, ID);
  assert.equal(again.querySelector('textarea').value, 'SYNTHETIC second question', 'the new question is not overwritten');
  second.destroy();
});

test('an address that names a review that is gone says so and offers a fresh start', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const panel = mountLitTeam(root, { updateHistory: false, api: async () => { throw Object.assign(new Error('nf'), { status: 404, code: 'not_found' }); } });
  await panel.open(ID);
  assert.ok(root.textContent.includes('That review could not be found.'));
  assert.equal(panel.getState().id, null);
  assert.equal(button(root, 'Reconnect').hasAttribute('hidden'), true, 'nothing to reconnect to');
  assert.equal(root.querySelector('button').hasAttribute('disabled'), false);
  panel.destroy();
});

/* ---------------------------------------------------------- stylesheet */

test('the page loads its own stylesheet once, the way lane pages do', () => {
  const doc = installDom();
  doc.head = doc.createElement('head');
  const a = mountLitTeam(doc.createElement('div'), { api: async () => ({}) });
  const b = mountLitTeam(doc.createElement('div'), { api: async () => ({}) });
  const links = doc.head.querySelectorAll('link');
  assert.deepEqual(links.map((l) => [l.getAttribute('rel'), l.getAttribute('href')]), [['stylesheet', '/static/shell/lit_team.css']]);
  a.destroy(); b.destroy();
});

test('lit_team.css is scoped to the page, restates no V4-owned selector and ships with a release', () => {
  const css = read('static/shell/lit_team.css').replace(/\/\*[\s\S]*?\*\//g, '');
  const selectors = [];
  for (const m of css.matchAll(/([^{}]+)\{[^{}]*\}/g)) {
    const head = m[1].trim();
    if (head.startsWith('@')) { selectors.push(...head.slice(head.indexOf('{') + 1).split(',')); continue; }
    selectors.push(...head.split(','));
  }
  const rules = selectors.map((s) => s.trim()).filter((s) => s && !s.startsWith('@'));
  assert.ok(rules.length > 60);
  for (const rule of rules) assert.ok(rule.startsWith('.lane-litteam'), `unscoped rule: ${rule}`);
  assert.doesNotMatch(css, /\.rail\b|\.rail-head|\.sw-close/);
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(|oklch\(/, 'colors come from the V4 tokens');
  assert.ok(read('deploy/release-paths.txt').split('\n').includes('static/shell/lit_team.css'));
  const page = read('static/shell/lit_team.js');
  assert.doesNotMatch(page, /class: '[^']*\bguide\b/, 'the V4 guide bubble is not used for the intro');
});

/* ------------------------------------------- what the engine now reports */

test('a reader the review carried on without is named, with why, while it runs and on the answer', () => {
  const lost = [{ id: 'specialist_b', speaker: 'Rowan', role: 'outcomes', error_code: 'ai_timeout', error: 'did not answer in time, twice' }];
  assert.deepEqual(lostMembers({ members_failed: lost }), ['Rowan did not answer in time, twice.']);
  assert.deepEqual(lostMembers({ members_failed: [{ speaker: 'Sage', error_code: 'future_code' }] }), ['Sage could not answer.']);
  assert.deepEqual(lostMembers({}), []);
  const members = roster(7).map((m) => (m.id === 'specialist_b' ? { ...m, status: 'failed', error_code: 'ai_timeout', retries: 2 } : m));
  let root = draw(run({ roster: members.map((m, i) => (i === 2 ? { ...m, status: 'reading' } : i > 2 ? { ...m, status: 'waiting' } : m)), members_failed: lost }));
  assert.equal(root.querySelector('[data-lost]').textContent, 'Rowan did not answer in time, twice. The review carries on with the other readers.');
  assert.ok(byData(root, 'data-agent', 'specialist_b').textContent.includes('Could not answer'));
  root = draw(finished({ roster: members, members_failed: lost }));
  assert.equal(root.querySelector('[data-final]').querySelector('[data-lost]').textContent,
    'Rowan did not answer in time, twice. The summary rests on the other readers.');
  assert.ok(exportText(finished({ members_failed: lost })).includes('Rowan did not answer in time, twice. The summary rests on the other readers.'));
  assert.doesNotMatch(root.textContent, JARGON);
});

test('a point both checkers raised is shown once with both names; none is dropped', () => {
  const dissent = [
    { n: 1, speaker: 'Thorn', role: 'adversarial_refuter', message: 'No numbers are given [E1].', citations: ['E1'], same_as: null },
    { n: 2, speaker: 'Thorn', role: 'adversarial_refuter', message: 'Follow-up was short [E2].', citations: ['E2'], same_as: null },
    { n: 3, speaker: 'Flint', role: 'evidence_grader', message: 'The passage gives no numbers [E1].', citations: ['E1'], same_as: 1 },
    { n: 4, speaker: 'Flint', role: 'evidence_grader', message: 'One paper is a title only.', citations: ['E3'], same_as: null },
  ];
  const groups = issueGroups(dissent);
  assert.deepEqual(groups.map((g) => [g.issue.n, g.who]), [[1, ['Thorn (challenger)', 'Flint (evidence grader)']],
    [2, ['Thorn (challenger)']], [4, ['Flint (evidence grader)']]]);
  const snapshot = finished();
  snapshot.final.dissent = dissent;
  const questioned = draw(snapshot).querySelector('[data-dissent]');
  const items = questioned.querySelectorAll('li');
  assert.equal(items.length, 3);
  assert.equal(questioned.querySelector('h2').textContent, 'What the two checkers questioned3');
  assert.ok(items[0].textContent.startsWith('Thorn · challenger and Flint · evidence grader'));
  assert.ok(items[0].textContent.includes('No numbers are given [1].'), 'the first wording of a repeated point is the one shown');
  assert.ok(questioned.textContent.includes('The final summary was written after them; the team does not record which of them it settled.'));
  assert.doesNotMatch(questioned.textContent, /deals with this|dealt with/, 'no claim that a point was settled');
  const text = exportText(snapshot);
  assert.ok(text.includes('- Thorn (challenger) and Flint (evidence grader): No numbers are given [1].'));
  assert.ok(text.includes('- Flint (evidence grader): One paper is a title only.'));
  // a review stored before repeats were marked shows every point separately
  assert.equal(issueGroups(dissent.map(({ n, same_as, ...rest }) => rest)).length, 4);
  assert.deepEqual(issueGroups(null), []);
});

test('what the papers do not show, in the team\'s words, leads the list of limits', () => {
  const snapshot = finished();
  snapshot.final.not_shown = 'The excerpts do not say how long relief lasts [E2].';
  const limits = draw(snapshot).querySelector('[data-limits]');
  const first = limits.querySelectorAll('li')[0];
  assert.equal(first.textContent, 'What the papers do not show, in the team’s words: The excerpts do not say how long relief lasts [2].');
  assert.equal(first.querySelector('a').getAttribute('href'), '#lt-paper-2');
  assert.ok(exportText(snapshot).includes('WHAT THE PAPERS DO NOT SHOW\nThe excerpts do not say how long relief lasts [2].'));
  assert.equal(draw(finished()).querySelector('[data-not-shown]'), null);
});

test('a paper the engine marks title-only says so; a long passage opens in place', () => {
  installDom();
  const marked = evidenceCard({ ...PAPERS[0], scope: 'title_only', snippet: 'Something the index returned.' }, ID);
  assert.equal(marked.querySelector('blockquote'), null);
  assert.ok(marked.textContent.includes('only this paper’s title'));
  const long = `${'A made-up sentence of a long abstract. '.repeat(40)}The made-up result comes last.`;
  const card = evidenceCard({ ...PAPERS[0], snippet: long }, ID);
  const quote = card.querySelector('blockquote');
  const more = card.querySelectorAll('button').find((b) => b.textContent === 'Show the whole passage');
  const rest = quote.querySelectorAll('span').find((n) => n.hasAttribute('hidden'));
  assert.ok(rest.textContent.endsWith('The made-up result comes last.'));
  assert.equal(quote.textContent.replace(' …', ''), long, 'nothing of the passage is lost');
  more.click();
  assert.equal(rest.hasAttribute('hidden'), false);
  assert.equal(more.textContent, 'Show less');
  assert.equal(more.getAttribute('aria-expanded'), 'true');
  const short = evidenceCard(PAPERS[0], ID);
  assert.equal(short.querySelectorAll('button').length, 0);
});

/* ------------------------------------- finding a review again, stopping one */

const LISTING = { active: null, runs: [
  { id: `lt_${'b'.repeat(24)}`, status: 'complete', reason: 'none', consensus: true, created: '2026-11-09T10:00:00Z', question: 'SYNTHETIC earlier question?' },
  { id: `lt_${'c'.repeat(24)}`, status: 'draft', reason: 'saved_by_user', created: '2026-11-08T10:00:00Z', question: 'SYNTHETIC saved question?' },
  { id: '../not-a-review', status: 'complete', question: 'bad id' },
] };

test('the page opens with the person\'s earlier reviews; one click opens one', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const calls = [];
  const panel = mountLitTeam(root, { updateHistory: false, history: true, api: async (path) => {
    calls.push(path);
    return path === TEAM_API ? LISTING : finished({ id: `lt_${'b'.repeat(24)}` });
  } });
  await tick();
  assert.deepEqual(calls, [TEAM_API]);
  const list = root.querySelector('[data-history]');
  assert.equal(list.querySelector('h2').textContent, 'Your earlier reviews2');
  const rows = list.querySelectorAll('li');
  assert.deepEqual(rows.map((li) => li.querySelector('button').textContent), ['SYNTHETIC earlier question?', 'SYNTHETIC saved question?']);
  assert.ok(rows[0].textContent.includes('Answered') && rows[0].textContent.includes('Nov 9, 2026'));
  assert.ok(rows[1].textContent.includes('Saved, not asked yet'));
  assert.ok(root.querySelector('[data-intro]'), 'the how-it-works panel stays above the list');
  rows[0].querySelector('button').click(); await tick(); await tick();
  assert.equal(calls[1], `${TEAM_API}/lt_${'b'.repeat(24)}`);
  assert.ok(root.querySelector('[data-final]'));
  assert.equal(root.querySelector('[data-history]'), null);
  assert.deepEqual(historyState({ status: 'running' }), ['Running now', 'run']);
  assert.deepEqual(historyState({ status: 'no_consensus' }), ['Answered, reviewers did not agree', 'hold']);
  assert.deepEqual(historyState({ status: 'draft', reason: 'gate_unavailable' }), ['Stopped without an answer', '']);
  panel.destroy();
});

test('a review that is still running is opened by itself, so the next question is not refused', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const calls = [];
  const panel = mountLitTeam(root, { updateHistory: false, history: true, schedule() { return 1; }, cancelSchedule() {},
    api: async (path) => { calls.push(path); return path === TEAM_API ? { active: ID, runs: [{ id: ID, status: 'running', question: 'q' }] } : run(); } });
  await tick(); await tick(); await tick();
  assert.deepEqual(calls, [TEAM_API, `${TEAM_API}/${ID}`]);
  assert.equal(panel.getState().run.status, 'running');
  assert.equal(root.querySelector('textarea').value, 'SYNTHETIC question about splints?');
  assert.equal(root.querySelector('button').hasAttribute('disabled'), true);
  panel.destroy();
  // a server without the list (an older release) changes nothing on the page
  const quiet = doc.createElement('div');
  const second = mountLitTeam(quiet, { history: true, api: async () => { throw Object.assign(new Error('nf'), { status: 404 }); } });
  await tick();
  assert.ok(quiet.querySelector('[data-intro]'));
  assert.equal(quiet.querySelectorAll('div').find((d) => d.getAttribute('role') === 'alert'), undefined);
  second.destroy();
});

test('a running review can be stopped, and the page says what stopping does', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  const calls = [];
  let stopOk = false;
  const stopped = run({ revision: 9, status: 'draft', stage: 'stopped', reason: 'cancelled_by_user',
    reason_message: 'You stopped this review. No answer was produced.', roster: roster(1, -1, 1) });
  const panel = mountLitTeam(root, { updateHistory: false, schedule() { return 1; }, cancelSchedule() {},
    api: async (path, options = {}) => {
      calls.push([options.method || 'GET', path]);
      if (path.endsWith('/cancel')) { if (!stopOk) throw new Error('offline'); return stopped; }
      return run();
    } });
  await panel.open(ID);
  const live = root.querySelector('.lt-live');
  assert.ok(live.textContent.includes('Stopping takes effect when the member working now has answered.'));
  button(root, 'Stop this review').click(); await tick();
  assert.deepEqual(calls.at(-1), ['POST', `${TEAM_API}/${ID}/cancel`]);
  assert.ok(root.textContent.includes('The review could not be stopped just now. Try again.'));
  stopOk = true;
  button(root, 'Stop this review').click(); await tick();
  assert.equal(panel.getState().run.status, 'draft');
  assert.ok(root.querySelector('[data-draft]').textContent.includes('You stopped this review. No answer was produced.'));
  assert.equal(button(root, 'Stop this review'), undefined);
  assert.equal(root.querySelector('button').hasAttribute('disabled'), false, 'the box is free for the next question');
  panel.destroy();
});

test('Ask a new question clears the page, keeps the review in the list, and never shows while one runs', async () => {
  const doc = installDom();
  const root = doc.createElement('div');
  let current = finished();
  const calls = [];
  const panel = mountLitTeam(root, { updateHistory: false, schedule() { return 1; }, cancelSchedule() {},
    api: async (path) => { calls.push(path); return path === TEAM_API ? { active: null, runs: [{ id: ID, status: 'complete', question: 'SYNTHETIC question about splints?' }] } : current; } });
  await panel.open(ID);
  assert.equal(root.querySelector('textarea').value, 'SYNTHETIC question about splints?');
  button(root, 'Ask a new question').click(); await tick();
  assert.equal(panel.getState().run, null);
  assert.equal(root.querySelector('textarea').value, '');
  assert.ok(root.querySelector('[data-intro]'));
  assert.equal(root.querySelector('[data-history]').querySelectorAll('li').length, 1, 'the review just left is in the list');
  assert.equal(calls.at(-1), TEAM_API);
  current = run();
  await panel.open(ID);
  assert.equal(button(root, 'Ask a new question'), undefined);
  panel.destroy();
});
