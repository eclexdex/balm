/* Swarm page tests: pure view-model helpers + DOM rendering via stub.
 * Run: node --test tests/js/swarm/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './domstub.mjs';

installDom();
const page = await import('../../../static/lanes/swarm/page.js');
const {
  validateCompose, statusBadge, stageBadge, meterVM, citeChip, rosterVM,
  sheetVM, canExport, pollDelayMs, shortQuestion, ROLE_LABELS, sitsOutVM, roundsVM, roundTone, planVM,
  roundStatus, seatCounts, seatNotice, runErrorText, seatErrorText, planErrorText, boardEmpty,
  titleOnlyVM, titleOnlyNotice, readInPartVM, readInPartNotice,
  questionsVM, comparisonVM, readingText, unusedVM, plainText, totalsText, unreadVM, cardLabel,
  durationText, stepsVM, progressVM, tableVM, issuesVM, mindsVM, memosVM, advocateVM, answerVM, claimChecks,
  QUESTION_MIN, QUESTION_MAX, MAX_RECORDS,
} = page;

/* ---------------- pure: compose validation ---------------- */

test('validateCompose rejects a too-short question', () => {
  const v = validateCompose('short', ['1']);
  assert.equal(v.ok, false);
  assert.match(v.reason, /at least 8/);
});

test('validateCompose rejects a too-long question', () => {
  const v = validateCompose('q'.repeat(QUESTION_MAX + 1), ['1']);
  assert.equal(v.ok, false);
  assert.match(v.reason, /under 1000/);
});

test('validateCompose requires at least one record', () => {
  const v = validateCompose('Is the synthetic nodule stable?', []);
  assert.equal(v.ok, false);
  assert.match(v.reason, /at least one record/);
});

test('validateCompose caps record count', () => {
  const v = validateCompose('Is the synthetic nodule stable?',
    Array.from({ length: MAX_RECORDS + 1 }, (_, i) => String(i)));
  assert.equal(v.ok, false);
  assert.match(v.reason, /at most 20/i);
});

test('validateCompose trims the question and stringifies ids', () => {
  const v = validateCompose('  Is the synthetic nodule stable?  ', [7, '8']);
  assert.deepEqual(v, { ok: true, question: 'Is the synthetic nodule stable?', records: ['7', '8'] });
});

/* ---------------- pure: badges + meter ---------------- */

test('statusBadge maps every run status to a tone', () => {
  assert.deepEqual(statusBadge('running'), { text: 'running', tone: 'run' });
  assert.equal(statusBadge('held').tone, 'hold');
  assert.match(statusBadge('held').text, /held/);
  assert.equal(statusBadge('released').tone, 'pass');
  assert.equal(statusBadge('discarded').tone, 'fail');
  assert.equal(statusBadge('failed').tone, 'fail');
});

test('statusBadge falls back for unknown status', () => {
  assert.equal(statusBadge('weird').tone, 'hold');
  assert.equal(statusBadge(undefined).text, '—');
});

test('stageBadge maps agent stages including consent skip', () => {
  assert.equal(stageBadge('reading').tone, 'run');
  assert.equal(stageBadge('done').tone, 'pass');
  assert.equal(stageBadge('failed').tone, 'fail');
  assert.equal(stageBadge('skipped_no_consent').tone, 'hold');
  assert.match(stageBadge('skipped_no_consent').text, /literature consent/);
  assert.match(stageBadge(undefined).text, /waiting/);
});

test('meterVM turns disagreement into width + tone bands', () => {
  assert.deepEqual(meterVM(0), { pct: 0, tone: 'pass', label: '0.00' });
  assert.equal(meterVM(0.2).tone, 'pass');
  assert.equal(meterVM(0.25).tone, 'hold');
  assert.equal(meterVM(0.5).tone, 'fail');
  assert.equal(meterVM(1).pct, 100);
  assert.equal(meterVM(1.7).pct, 100); // clamped
  assert.equal(meterVM(Number.NaN).pct, 0); // NaN-safe
});

/* ---------------- pure: citation chips ---------------- */

test('citeChip resolves record cites to the record card', () => {
  const chip = citeChip('record:12', { 12: { card: 'imaging', title: 'CT chest — synthetic' } });
  assert.equal(chip.kind, 'record');
  assert.equal(chip.nav, '/app/imaging');
  assert.match(chip.label, /imaging/);
  assert.match(chip.label, /CT chest/);
});

test('citeChip degrades for unknown record ids', () => {
  const chip = citeChip('record:999', {});
  assert.equal(chip.nav, null);
  assert.match(chip.label, /record 999/);
});

test('citeChip treats pmid cites as literature chips', () => {
  const chip = citeChip('pmid:00000001', {});
  assert.equal(chip.kind, 'pmid');
  assert.equal(chip.nav, null);
});

/* ---------------- pure: roster + sheet view models ---------------- */

test('rosterVM labels roles and sums dropped claims', () => {
  const vm = rosterVM({ role: 'radiology', stage: 'done', model: 'chat-model',
    tokens_in: 12, tokens_out: 6, claims: 2, dropped_uncited: 1, dropped_foreign: 1 });
  assert.equal(vm.label, 'Radiology reviewer');
  assert.equal(vm.tokensIn, 12);
  assert.equal(vm.dropped, 2);
});

test('rosterVM is safe on empty entries', () => {
  const vm = rosterVM(undefined);
  assert.equal(vm.label, 'agent');
  assert.equal(vm.stage, 'waiting');
  assert.equal(vm.dropped, 0);
  assert.equal(vm.error, null);
});

const FIXTURE_RUN = {
  id: 'sr_1', question: 'Is the synthetic nodule stable?', status: 'released',
  released_at: '2026-11-07T01:02:03+00:00', n_records: 1, n_claims: 2,
  records: [{ id: '12', card: 'imaging', kind: 'study', title: 'CT chest' }],
  roster: [{ role: 'skeptic', stage: 'done', claims: 1, tokens_in: 5, tokens_out: 5, reason: 'always seated: challenges every other claim' },
    { role: 'radiology', stage: 'done', claims: 1, tokens_in: 5, tokens_out: 5, reason: '1 imaging record in this run', engaged: true, responded: 1 },
    { role: 'grader', stage: 'done', claims: 0, tokens_in: 5, tokens_out: 5, reason: 'always seated: grades the evidence behind every claim', graded: 2 }],
  plan: { source: 'planner', note: 'lean team for a size question', gaps: ['no report text on file'], error: null, model: 'reasoning-model', seats: [{ role: 'radiology', why: 'the CT' }] },
  rounds: [{ id: 'read', label: 'Independent reads', status: 'done', calls: 1, tokens: 10 },
    { id: 'respond', label: 'Cross-examination', status: 'skipped', calls: 0, tokens: 0, reason: 'one reader only: nothing to cross-examine' },
    { id: 'critique', label: 'Skeptic and evidence grader', status: 'done', calls: 2, tokens: 20 },
    { id: 'referee', label: 'Referee', status: 'done', calls: 1, tokens: 30 }],
  sits_out: [{ role: 'genetics', label: 'Genetic counselor', reason: 'the genomics engine is not serving on this server' }],
  claims: [
    { agent: 'radiology', stance: 'support', text: 'nodule stable', cites: ['record:12'], confidence: 0.8, group: 0, disagreement: 0.25, round: 'read', grade: 'high' },
    { agent: 'skeptic', stance: 'dissent', text: 'stability doubtful', cites: ['record:12'], confidence: 0.4, group: 0, disagreement: 0.25, round: 'critique', grade: 'low', about: 'radiology' },
  ],
  groups: [{ id: 0, disagreement: 0.25, claims: [],
    agents: ['radiology', 'skeptic'], support_agents: ['radiology'], dissent_agents: ['skeptic'] }],
  dropped: { uncited: 3, foreign: 2, foreign_cites: 4 },
  lit_hits: [{ pmid: '00000001', title: 'Synthetic study', year: 2026 }],
  synthesis: { text: 'Broadly stable.', points: ['size stable'], questions: ['same scanner?'], gaps: ['a newer CT would settle it'], follow_up: { seat: 'radiology', question: 'same scanner?', claims: 1, error: null }, model: 'reasoning-model' },
};

test('sheetVM builds the printable model with citations kept', () => {
  const vm = sheetVM(FIXTURE_RUN);
  assert.equal(vm.question, 'Is the synthetic nodule stable?');
  assert.equal(vm.claimsCount, 2);
  assert.equal(vm.dropped.uncited, 3);
  assert.equal(vm.groups[0].claims[0].cites[0], 'record:12');
  assert.equal(vm.groups[0].claims[1].agent, 'Skeptic');
  assert.equal(vm.synthesis.model, 'reasoning-model');
});

test('sheetVM is safe on an empty run', () => {
  const vm = sheetVM(null);
  assert.equal(vm.question, '');
  assert.deepEqual(vm.groups, []);
  assert.equal(vm.claimsCount, 0);
});

test('export gate: only released runs can export', () => {
  assert.equal(canExport('released'), true);
  assert.equal(canExport('held'), false);
  assert.equal(canExport('running'), false);
  assert.equal(canExport('discarded'), false);
});

test('pollDelayMs polls only while running', () => {
  assert.equal(pollDelayMs('running'), 1500);
  assert.equal(pollDelayMs('held'), 0);
  assert.equal(pollDelayMs('released'), 0);
});

test('shortQuestion truncates with ellipsis and leaves short text alone', () => {
  assert.equal(shortQuestion('short'), 'short');
  const long = 'x'.repeat(80);
  assert.equal(shortQuestion(long, 70).length, 70);
  assert.ok(shortQuestion(long, 70).endsWith('…'));
});

test('every seat that can sit has a plain label', () => {
  for (const r of ['historian', 'radiology', 'labs', 'genetics', 'meds', 'visit', 'integrator', 'literature', 'coordinator', 'advocate', 'skeptic', 'grader']) {
    assert.ok(ROLE_LABELS[r], r);
  }
});

/* ---------------- DOM rendering ---------------- */

function fakeCtx(over = {}) {
  return {
    api: async (path, opts) => {
      if (path === '/api/swarm/runs') return { runs: [] };
      if (path === '/api/swarm/records') return { events: [] };
      if (path === '/api/swarm/runs/sr_1') return JSON.parse(JSON.stringify(FIXTURE_RUN));
      throw new Error('unexpected api ' + path);
    },
    nav: (p) => { fakeCtx.navigated = p; },
    ...over,
  };
}

test('mount renders the compose view (question box, picker, run button)', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, fakeCtx());
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(root.querySelector('#sw-question'), 'question textarea');
  assert.ok(root.querySelector('#sw-run'), 'run button');
  assert.ok(root.querySelector('#sw-card-filter'), 'card filter');
  assert.match(root.querySelector('#sw-how-long').textContent, /about 20 to 45 minutes\. You can leave this page/);
  // before the person presses start: roughly how long, and that they can leave and come back
  assert.equal(root.querySelector('#sw-how-long').textContent, page.HOW_LONG.before);
  assert.match(page.HOW_LONG.before, /leave this page and come back; it carries on/);
  assert.equal(root.textContent.includes('Swarm review'), true);
  page.default.unmount();
  assert.equal(root.childNodes.length, 0);
});

function openCtx(open, asked) {
  return fakeCtx({ open, api: async (path) => {
    asked.push(path);
    if (path === '/api/swarm/runs') return { runs: [{ id: 'sr_1', question: FIXTURE_RUN.question, status: 'held', created: '2026-11-07T00:00:00Z' }] };
    if (path === '/api/swarm/records') return { events: [] };
    if (path === '/api/swarm/runs/sr_1') return JSON.parse(JSON.stringify(FIXTURE_RUN));
    throw new Error('unexpected api ' + path);
  } });
}

test('a source link to one of this person\'s runs opens that run once the list has loaded', async () => {
  const root = document.createElement('div');
  const asked = [];
  await page.default.mount(root, openCtx({ type: 'run', id: 'sr_1' }, asked));
  for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 0));
  assert.ok(asked.includes('/api/swarm/runs/sr_1'), 'the run was fetched');
  assert.ok(asked.indexOf('/api/swarm/runs/sr_1') > asked.indexOf('/api/swarm/runs'), 'after the list');
  assert.equal(page.default.state.view, 'run');
  assert.equal(page.default.state.run.id, FIXTURE_RUN.id);
  assert.equal(root.querySelector('#sw-question'), null, 'the run is shown, not the compose view');
  page.default.unmount();
});

test('a source link to a run that is not in this person\'s list, or to something else, does nothing', async () => {
  for (const open of [{ type: 'run', id: 'sr_someone_elses' }, { type: 'run', id: 'sr_gone' }, { type: 'study', id: 'sr_1' },
    { type: 'run' }, { type: 'run', id: null }, 'run:sr_1', null, undefined]) {
    const root = document.createElement('div');
    const asked = [];
    await page.default.mount(root, openCtx(open, asked));
    for (let i = 0; i < 5; i += 1) await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(asked.filter((p) => p.startsWith('/api/swarm/runs/')), [], JSON.stringify(open) + ': no run is asked for');
    assert.equal(page.default.state.view, 'compose');
    assert.ok(root.querySelector('#sw-question'), 'the page stays where it was');
    page.default.unmount();
  }
});

test('with nothing a review can read, the compose view says so and points to Records', async () => {
  const root = document.createElement('div');
  fakeCtx.navigated = null;
  await page.default.mount(root, fakeCtx({ api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') return { events: [], not_offered: 1, none_readable: true }; // only "Account created"
    throw new Error('unexpected api ' + path);
  } }));
  await new Promise((r) => setTimeout(r, 0));
  const nothing = root.querySelector('#sw-nothing');
  assert.ok(nothing, 'the empty picker is explained');
  assert.match(nothing.textContent, /Nothing to review yet/);
  assert.match(nothing.textContent, /A review reads your records: documents, lab reports, visit notes, scans, medicines\. Add one in Records, then come back here\./);
  assert.equal(root.querySelector('#sw-run').disabled, true, 'a review cannot be started on nothing');
  assert.ok(!/Account created|No timeline records yet/.test(root.textContent), 'an entry that is not a record is never shown');
  root.querySelector('#sw-go-records').click();
  assert.equal(fakeCtx.navigated, '/app/records');
  assert.deepEqual(page.NOTHING_TO_REVIEW.nav, '/app/records');
  page.default.unmount();
});

test('record picker lists timeline events with checkboxes', async () => {
  const ctx = fakeCtx();
  ctx.api = async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') {
      return { events: [{ id: 12, card: 'imaging', kind: 'study', title: 'CT chest — synthetic', occurred_at: '2026-10-01' }] };
    }
    throw new Error('unexpected ' + path);
  };
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await new Promise((r) => setTimeout(r, 0));
  const cb = root.querySelector('#sw-rec-12');
  assert.ok(cb, 'checkbox for event 12');
  assert.ok(root.textContent.includes('CT chest — synthetic'));
  cb.checked = true;
  cb.dispatch('change');
  assert.match(root.querySelector('#sw-count').textContent, /1 record/);
  page.default.unmount();
});

test('invalid compose click shows a reason toast and calls no API', async () => {
  let posted = 0;
  const ctx = fakeCtx({
    api: async (path, opts) => {
      if (opts && opts.method === 'POST') { posted += 1; throw new Error('should not get here'); }
      return path === '/api/swarm/runs' ? { runs: [] } : { events: [] };
    },
  });
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await new Promise((r) => setTimeout(r, 0));
  root.querySelector('#sw-run').click(); // empty question -> validation refusal
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(posted, 0);
  const toasts = document.querySelectorAll('.toast');
  assert.ok(toasts.length >= 1, 'toast shown');
  assert.match(toasts[0].textContent, /at least 8|record/);
  page.default.unmount();
});

test('run detail: roster, evidence board, chips, synthesis, held gate', async () => {
  const held = JSON.parse(JSON.stringify(FIXTURE_RUN));
  held.status = 'held';
  const ctx = fakeCtx();
  ctx.api = async () => held;
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await page.default.openRun('sr_1');
  await new Promise((r) => setTimeout(r, 0));
  const agents = root.querySelectorAll('.sw-agent');
  assert.ok(agents.length >= 1, 'roster card');
  assert.equal(agents[0].getAttribute('data-role'), 'skeptic');
  assert.match(root.textContent, /Skeptic/);
  // E13: the seat says why it sat, and the empty chair is listed with its reason
  assert.match(agents[0].textContent, /always seated/);
  const satOut = root.querySelector('.sw-sits-out');
  assert.ok(satOut, 'sat-out list');
  assert.match(satOut.textContent, /Genetics reviewer — the genomics engine is not serving/);
  // E16: the team panel
  const planPanel = root.querySelector('.sw-plan');
  assert.ok(planPanel, 'team panel');
  assert.match(planPanel.textContent, /chosen by the planner/);
  assert.match(planPanel.textContent, /lean team for a size question/);
  assert.match(planPanel.textContent, /no report text on file/);
  // E15: rounds strip, response/grade chips, gaps and the follow-up note
  const strip = root.querySelector('.sw-rounds');
  assert.ok(strip, 'rounds strip');
  assert.match(strip.textContent, /Independent reads.*done/);
  assert.match(strip.textContent, /Cross-examination.*skipped/);
  assert.match(root.textContent, /responded to others/);
  assert.match(root.textContent, /2 graded/);
  assert.ok(root.querySelectorAll('.sw-grade').length >= 2, 'grade chips on claims');
  assert.match(root.textContent, /grade high/);
  assert.match(root.textContent, /↳ to Radiology reviewer/);
  assert.match(root.querySelector('.sw-gaps').textContent, /a newer CT would settle it/);
  assert.match(root.querySelector('.sw-follow-up').textContent, /asked Radiology reviewer/);
  // evidence board keeps citations as chips
  const chips = root.querySelectorAll('.sw-cite');
  assert.ok(chips.length >= 1, 'record citation chip');
  assert.equal(chips[0].getAttribute('title'), 'imaging · CT chest');
  chips[0].click();
  assert.equal(fakeCtx.navigated, '/app/imaging');
  // disagreement meter present with the fixture score
  assert.ok(root.querySelector('.sw-meter'));
  assert.match(root.textContent, /0\.25/);
  // synthesis carries the AI-draft label
  assert.ok(root.querySelector('.ai-draft'));
  assert.match(root.textContent, /AI draft/);
  // held run shows release/discard, no export links
  assert.ok(root.querySelector('#sw-release'));
  assert.ok(root.querySelector('#sw-discard'));
  assert.equal(root.querySelectorAll('a.btn').length, 0);
  page.default.unmount();
});

test('released run shows export links + doctor sheet, no release button', async () => {
  const released = JSON.parse(JSON.stringify(FIXTURE_RUN));
  const ctx = fakeCtx();
  ctx.api = async () => released;
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await page.default.openRun('sr_1');
  await new Promise((r) => setTimeout(r, 0));
  const links = root.querySelectorAll('a.btn'); // only the export anchors
  assert.equal(links.length, 2); // txt + html
  assert.match(links[0].getAttribute('href'), /format=txt/);
  assert.match(links[1].getAttribute('href'), /format=html/);
  assert.ok(root.querySelector('.sw-sheet'), 'doctor sheet section');
  assert.equal(root.querySelector('#sw-release'), null);
  page.default.unmount();
});

test('unmount stops the polling interval', async () => {
  const running = JSON.parse(JSON.stringify(FIXTURE_RUN));
  running.status = 'running';
  const ctx = fakeCtx();
  ctx.api = async () => running;
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await page.default.openRun('sr_1');
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(page.default.state.poll, 'interval created while running');
  page.default.unmount();
  assert.equal(page.default.state.poll, null);
  assert.equal(root.childNodes.length, 0);
});

test('rosterVM carries the seat reason; sitsOutVM labels empty chairs and ignores junk', () => {
  assert.equal(rosterVM({ role: 'labs', reason: '3 lab records in this run' }).reason, '3 lab records in this run');
  assert.equal(rosterVM({ role: 'labs' }).reason, '');
  const chairs = sitsOutVM({ sits_out: [{ role: 'radiology', reason: 'no imaging records in this run' }, null, 'x', { role: 'future-seat', label: 'Future seat', reason: 'later' }] });
  assert.deepEqual(chairs, [
    { role: 'radiology', label: 'Radiology reviewer', reason: 'no imaging records in this run' },
    { role: 'future-seat', label: 'Future seat', reason: 'later' },
  ]);
  assert.deepEqual(sitsOutVM({}), []);
  assert.deepEqual(sitsOutVM(null), []);
});

test('roundsVM/roundTone are safe on junk and map statuses to tones', () => {
  assert.deepEqual(roundsVM({}), []);
  assert.deepEqual(roundsVM(null), []);
  const r = roundsVM({ rounds: [{ id: 'read', label: 'Independent reads', status: 'done', calls: 3, tokens: 12 }, null, 'x'] });
  assert.deepEqual(r, [{ id: 'read', label: 'Independent reads', status: 'done', calls: 3, tokens: 12, reason: '' }]);
  assert.equal(roundTone('done'), 'pass');
  assert.equal(roundTone('running'), 'run');
  assert.equal(roundTone('skipped'), 'hold');
  assert.equal(roundTone('whatever'), 'hold');
  const vm = sheetVM({ claims: [{ agent: 'labs', round: 'respond', grade: 'low', about: 'historian', group: 0 }], groups: [{ id: 0, disagreement: 0 }], synthesis: { gaps: ['x'] } });
  assert.deepEqual(vm.synthesis.gaps, ['x']);
  assert.equal(vm.groups[0].claims[0].about, 'Record historian');
  assert.equal(vm.groups[0].claims[0].grade, 'low');
});

test('planVM is null without a plan, normalises sources and drops junk', () => {
  assert.equal(planVM({}), null);
  assert.equal(planVM({ plan: {} }), null);
  const vm = planVM({ plan: { source: 'rules', error: 'planner_invalid_output', gaps: ['x', 7, ''], seats: [{ role: 'labs', why: 'w' }, null] } });
  assert.equal(vm.source, 'rules');
  assert.equal(vm.error, 'planner_invalid_output');
  assert.deepEqual(vm.gaps, ['x']);
  assert.deepEqual(vm.seats, [{ role: 'labs', label: 'Labs reviewer', why: 'w' }]);
  assert.equal(planVM({ plan: { source: 'weird' } }).source, 'rules');
});

/* ---------------- ERRATA E17: failed seats, plain words, try again ---------------- */

const SEVEN = ['historian', 'radiology', 'labs', 'meds', 'integrator', 'skeptic', 'grader'];
function runWith(over = {}) {
  const run = JSON.parse(JSON.stringify(FIXTURE_RUN));
  run.status = 'held';
  run.roster = SEVEN.map((role) => ({ role, stage: 'done', claims: 1, tokens_in: 5, tokens_out: 5, reason: 'synthetic reason' }));
  return Object.assign(run, over);
}
async function openWith(run, api) {
  const ctx = fakeCtx();
  ctx.api = api || (async () => run);
  const root = document.createElement('div');
  await page.default.mount(root, ctx);
  await page.default.openRun(run.id);
  await new Promise((r) => setTimeout(r, 0));
  return root;
}

test('seatNotice: "2 of 7 reviewers could not answer; this answer rests on the other 5"', () => {
  const run = runWith({ seats_seated: 7, seats_failed: 2 });
  assert.deepEqual(seatCounts(run), { seated: 7, failed: 2, answered: 5 });
  assert.equal(seatNotice(run), '2 of 7 reviewers could not answer; this answer rests on the other 5.');
  assert.equal(seatNotice(runWith({ seats_seated: 7, seats_failed: 0 })), '');
  assert.equal(seatNotice(runWith({ seats_seated: 1, seats_failed: 1, synthesis: null })), '1 of 1 reviewer could not answer.');
  assert.equal(seatNotice(runWith({ seats_seated: 7, seats_failed: 2, status: 'running', synthesis: null })), '2 of 7 reviewers could not answer so far.');
  assert.equal(seatNotice(runWith({ seats_seated: 7, seats_failed: 2, status: 'failed', error: 'referee_unavailable', synthesis: null })), '2 of 7 reviewers could not answer.');
  // runs stored before the counts existed: the roster's stages give the same numbers
  const legacy = runWith();
  legacy.roster[1].stage = 'failed'; legacy.roster[5].stage = 'failed';
  assert.equal(seatNotice(legacy), '2 of 7 reviewers could not answer; this answer rests on the other 5.');
  assert.deepEqual(seatCounts(null), { seated: 0, failed: 0, answered: 0 });
  assert.deepEqual(seatCounts({ seats_seated: 'x', seats_failed: -4, roster: [null, { stage: 'failed' }] }), { seated: 1, failed: 1, answered: 0 });
});

test('runErrorText turns every stored run error into a sentence, never a raw code', () => {
  const codes = ['referee_unavailable', 'referee_timeout', 'referee_truncated', 'referee_invalid_output',
    'referee_empty_output', 'no_evidence', 'consent_revoked', 'resource_budget', 'worker_failed',
    'every reviewer agent failed (AI gate unavailable?)', 'not enough reviewers answered', 'SomeUnknownError'];
  for (const error of codes) {
    const text = runErrorText({ error });
    assert.ok(text.length > 20 && /[.]$/.test(text), error);
    assert.ok(!/_|AIUnavailable|Error\b|gate/.test(text), `${error} -> ${text}`);
  }
  assert.match(runErrorText({ error: 'referee_timeout' }), /referee took too long/);
  assert.equal(runErrorText({ error: 'not enough reviewers answered', seats_seated: 7, seats_failed: 4 }),
    'Not enough reviewers answered: 4 of 7 could not answer, so no answer is shown.');
  assert.equal(runErrorText({}), '');
  assert.equal(runErrorText(null), '');
});

test('seatErrorText keeps readable reasons and translates stored class names', () => {
  assert.equal(seatErrorText('The model took too long to answer (tried twice).'), 'The model took too long to answer (tried twice).');
  assert.equal(seatErrorText('AIUnavailable'), 'The AI service did not give a usable answer.');
  assert.equal(seatErrorText('AITimeout'), 'The model took too long to answer.');
  assert.equal(seatErrorText('AITruncated'), "The model's answer was cut off before it finished.");
  assert.equal(seatErrorText('respond: AIUnavailable'), 'Second round: The AI service did not give a usable answer.');
  assert.equal(seatErrorText('KeyError'), 'This reviewer stopped on an unexpected problem.');
  assert.equal(seatErrorText('referee_unavailable'), 'The referee could not be reached, so no final answer was written.');
  assert.equal(seatErrorText(null), '');
  assert.equal(rosterVM({ role: 'labs', stage: 'failed', error: 'AIUnavailable', retries: 1 }).errorText, 'The AI service did not give a usable answer.');
  assert.equal(rosterVM({ role: 'labs', error: 'AIUnavailable' }).error, 'AIUnavailable', 'the stored value is kept as data');
});

test('planErrorText explains the fallback without codes', () => {
  assert.equal(planErrorText('planner_unavailable:AITimeout'), 'Every eligible reviewer sat because the planner took too long to answer.');
  assert.equal(planErrorText('planner_unavailable:AITruncated'), "Every eligible reviewer sat because the planner's answer was cut off.");
  assert.equal(planErrorText('planner_unavailable:AIUnavailable'), 'Every eligible reviewer sat because the planner could not be reached.');
  assert.match(planErrorText('planner_invalid_output'), /could not be read/);
  assert.match(planErrorText('planner_no_reader'), /nobody to read/);
  assert.match(planErrorText('planner_too_few'), /too small/);
  assert.ok(!/planner_|AI[A-Z]/.test(planErrorText('planner_something_new')));
  assert.equal(planErrorText(''), '');
});

test('roundStatus: a failed run never shows a round running or waiting', () => {
  assert.deepEqual(roundStatus('running', 'running'), { status: 'running', text: 'running', tone: 'run' });
  assert.deepEqual(roundStatus('waiting', 'running'), { status: 'waiting', text: 'waiting', tone: 'hold' });
  assert.deepEqual(roundStatus('running', 'failed'), { status: 'failed', text: 'stopped', tone: 'fail' });
  assert.deepEqual(roundStatus('waiting', 'failed'), { status: 'not_reached', text: 'not reached', tone: 'hold' });
  assert.deepEqual(roundStatus('failed', 'failed'), { status: 'failed', text: 'stopped', tone: 'fail' });
  assert.deepEqual(roundStatus('not_reached', 'failed'), { status: 'not_reached', text: 'not reached', tone: 'hold' });
  assert.equal(roundStatus('done', 'failed').text, 'done');
  assert.equal(roundStatus('skipped', 'failed').text, 'skipped');
  assert.equal(roundStatus(undefined, 'failed').text, 'not reached');
  assert.equal(stageBadge('reading', 'failed').text, 'did not get a turn');
  assert.equal(stageBadge('waiting', 'failed').tone, 'hold');
  assert.equal(stageBadge('done', 'failed').text, 'done');
  assert.equal(stageBadge('failed', 'failed').text, 'could not answer');
  assert.equal(stageBadge('responding').tone, 'run');
});

test('boardEmpty does not blame the citation guard while the first round is still running', () => {
  const first = boardEmpty({ status: 'running', rounds: [{ id: 'read', status: 'running' }], dropped: { uncited: 0, foreign: 0 } });
  assert.match(first.title, /still reading/);
  assert.ok(!/citation guard|dropped/.test(first.title + first.body));
  assert.match(boardEmpty({ status: 'running' }).title, /still reading/, 'no rounds stored yet: the run has only just started');
  // even with a dropped claim already counted, the first round is not finished: no verdict yet
  assert.match(boardEmpty({ status: 'running', rounds: [{ id: 'read', status: 'running' }], dropped: { uncited: 2 } }).title, /still reading/);
  const dropped = boardEmpty({ status: 'failed', dropped: { uncited: 2, foreign: 1 } });
  assert.match(dropped.body, /citation guard dropped 3 claims/);
  assert.match(boardEmpty({ status: 'failed', dropped: { uncited: 0, foreign: 0 } }).body, /stopped before any reviewer/);
  assert.ok(!/guard/.test(boardEmpty({ status: 'failed' }).body));
});

test('held run with failed seats: the notice, the reasons, no raw strings', async () => {
  const run = runWith({ seats_seated: 7, seats_failed: 2 });
  Object.assign(run.roster[1], { stage: 'failed', claims: 0, error: 'The model took too long to answer (tried twice).', error_code: 'ai_timeout' });
  Object.assign(run.roster[6], { stage: 'failed', claims: 0, error: 'AIUnavailable' }); // a run stored before E17
  run.plan.source = 'rules'; run.plan.error = 'planner_unavailable:AITimeout';
  run.synthesis.follow_up.error = 'AIUnavailable';
  const root = await openWith(run);
  const notice = root.querySelector('.sw-seat-notice');
  assert.ok(notice, 'seat notice');
  assert.equal(notice.textContent, '2 of 7 reviewers could not answer; this answer rests on the other 5.');
  assert.ok(notice.querySelector('.degraded'), 'drawn as a visible banner');
  const reasons = root.querySelectorAll('.sw-seat-error').map((n) => n.textContent);
  assert.deepEqual(reasons, ['The model took too long to answer (tried twice).', 'The AI service did not give a usable answer.']);
  assert.match(root.querySelector('.sw-plan-error').textContent, /planner took too long/);
  assert.ok(!/AIUnavailable|planner_unavailable|referee_unavailable/.test(root.textContent), 'no raw strings anywhere on the page');
  assert.equal(root.querySelector('#sw-retry'), null, 'a held run has no Try again');
  assert.ok(root.querySelector('#sw-release'));
  page.default.unmount();
});

test('a run with every seat answering shows no notice', async () => {
  const root = await openWith(runWith({ seats_seated: 7, seats_failed: 0 }));
  assert.equal(root.querySelector('.sw-seat-notice'), null);
  assert.equal(root.querySelectorAll('.sw-seat-error').length, 0);
  page.default.unmount();
});

test('failed run: plain sentence, stopped rounds, no answer, and Try again starts a new run', async () => {
  const failed = runWith({ status: 'failed', error: 'referee_unavailable', synthesis: null, seats_seated: 7, seats_failed: 0 });
  failed.rounds = [{ id: 'read', label: 'Independent reads', status: 'done' },
    { id: 'respond', label: 'Cross-examination', status: 'done' },
    { id: 'critique', label: 'Skeptic and evidence grader', status: 'done' },
    { id: 'referee', label: 'Referee', status: 'running' }]; // as stored before the engine closed rounds
  failed.roster[5].stage = 'reading';
  const posts = [];
  const second = runWith({ id: 'sr_2', status: 'running', synthesis: null, claims: [], groups: [], roster: [], rounds: [] });
  const api = async (path, opts) => {
    if (opts && opts.method === 'POST') { posts.push({ path, body: opts.body }); return { run_id: 'sr_2' }; }
    if (path === '/api/swarm/runs/sr_2') return second;
    if (path === '/api/swarm/runs/sr_1') return failed;
    return path === '/api/swarm/runs' ? { runs: [] } : { events: [] };
  };
  const root = await openWith(failed, api);
  const banner = root.querySelector('.sw-run-error');
  assert.ok(banner, 'failure banner');
  assert.match(banner.textContent, /The referee could not be reached, so no final answer was written\./);
  assert.ok(!/referee_unavailable/.test(root.textContent));
  const statuses = root.querySelectorAll('.sw-round').map((n) => n.getAttribute('data-status'));
  assert.deepEqual(statuses, ['done', 'done', 'done', 'failed']);
  assert.ok(!/running|waiting/.test(root.querySelector('.sw-rounds').textContent), 'the tracker has stopped');
  assert.match(root.querySelector('.sw-rounds').textContent, /Referee.*stopped/);
  assert.match(root.querySelectorAll('.sw-agent')[5].textContent, /did not get a turn/);
  assert.equal(root.querySelector('.ai-draft'), null, 'no synthesis is drawn');
  assert.equal(root.querySelector('#sw-release'), null);
  const retry = root.querySelector('#sw-retry');
  assert.ok(retry, 'Try again button');
  assert.equal(retry.textContent, 'Try again');
  retry.click();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(posts, [{ path: '/api/swarm/runs', body: { question: 'Is the synthetic nodule stable?', records: ['12'] } }]);
  assert.equal(page.default.state.runId, 'sr_2', 'the new run is opened');
  assert.match(root.textContent, /Reviewers are still reading/);
  assert.ok(!/citation guard dropped everything/.test(root.textContent));
  page.default.unmount();
});

test('failed run for too few reviewers states the counts once', async () => {
  const failed = runWith({ status: 'failed', error: 'not enough reviewers answered', synthesis: null, seats_seated: 7, seats_failed: 4, claims: [], groups: [] });
  failed.rounds = [{ id: 'read', label: 'Independent reads', status: 'done' },
    { id: 'respond', label: 'Cross-examination', status: 'not_reached' },
    { id: 'critique', label: 'Skeptic and evidence grader', status: 'not_reached' },
    { id: 'referee', label: 'Referee', status: 'not_reached' }];
  const root = await openWith(failed);
  assert.match(root.querySelector('.sw-run-error').textContent, /Not enough reviewers answered: 4 of 7 could not answer, so no answer is shown\./);
  assert.equal(root.querySelector('.sw-seat-notice'), null, 'said once, by the failure banner');
  assert.match(root.querySelector('.sw-rounds').textContent, /Cross-examination.*not reached/);
  assert.ok(root.querySelector('#sw-retry'));
  page.default.unmount();
});

test('Try again that cannot start hands the question back for editing', async () => {
  const failed = runWith({ status: 'failed', error: 'worker_failed', synthesis: null });
  const api = async (path, opts) => {
    if (opts && opts.method === 'POST') throw Object.assign(new Error('unknown record ids'), { code: 'bad_request', status: 400 });
    if (path === '/api/swarm/runs/sr_1') return failed;
    return path === '/api/swarm/runs' ? { runs: [] } : { events: [] };
  };
  const root = await openWith(failed, api);
  root.querySelector('#sw-retry').click();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(page.default.state.view, 'compose');
  assert.equal(root.querySelector('#sw-question').value, 'Is the synthetic nodule stable?');
  page.default.unmount();
});

test('a run that has only just started does not say the citation guard dropped everything', async () => {
  const running = runWith({ status: 'running', synthesis: null, claims: [], groups: [], roster: [], seats_seated: 0, seats_failed: 0,
    rounds: [{ id: 'read', label: 'Independent reads', status: 'running' }], dropped: { uncited: 0, foreign: 0, foreign_cites: 0 } });
  const root = await openWith(running);
  assert.match(root.textContent, /Reviewers are still reading/);
  assert.ok(!/No cited claims|citation guard dropped/.test(root.textContent));
  page.default.unmount();
});

test('the question placeholder is a neutral example', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, fakeCtx());
  await new Promise((r) => setTimeout(r, 0));
  const placeholder = root.querySelector('#sw-question').getAttribute('placeholder');
  assert.ok(placeholder && !/nodule|lung|tumou?r|cancer/i.test(placeholder), placeholder);
  assert.match(placeholder, /your records/);
  page.default.unmount();
});

/* ---------------- records read by title only: the run says so ---------------- */

const FIVE_RECORDS = [
  { id: '12', card: 'imaging', kind: 'study', title: 'MRI knee right' },
  { id: '13', card: 'visit', kind: 'visit', title: 'Hospital radiology: knee pain' },
  { id: '14', card: 'labs', kind: 'report_ingested', title: 'Lab report added: 4 results' },
  { id: '15', card: 'meds', kind: 'start', title: 'Started ibuprofen' },
  { id: '16', card: 'careteam', kind: 'person', title: 'Care team: Dr Synthetic' },
];

test('titleOnlyVM joins the stored reason codes with the record titles; junk and old runs are safe', () => {
  assert.deepEqual(titleOnlyVM(null), []);
  assert.deepEqual(titleOnlyVM({ content: { records: 2, with_content: 0, chars: 0 } }), [], 'a run stored before the reasons existed');
  assert.deepEqual(titleOnlyVM({ content: { title_only: 'junk' } }), []);
  const vm = titleOnlyVM({ records: FIVE_RECORDS, content: { records: 5, with_content: 1, title_only: [
    { id: '13', reason: 'no_match' }, { id: 14, reason: 'lane_error' }, { id: '15', reason: 'empty' },
    { id: '16', reason: 'no_export' }, null, 'junk', { reason: 'no_match' }, { id: '99', reason: 'RuntimeError: secret text' }] } });
  assert.deepEqual(vm.map((r) => [r.id, r.title, r.card, r.reason]), [
    ['13', 'Hospital radiology: knee pain', 'visit', 'no_match'],
    ['14', 'Lab report added: 4 results', 'labs', 'lane_error'],
    ['15', 'Started ibuprofen', 'meds', 'empty'],
    ['16', 'Care team: Dr Synthetic', 'careteam', 'no_export'],
    ['99', 'An untitled entry', '', 'no_match']]);
  assert.deepEqual(vm.map((r) => r.why), [
    'nothing is stored behind this entry any more', 'BALM hit a problem opening it', 'nothing readable is stored in it',
    'this kind of record cannot be opened for a review yet', 'nothing is stored behind this entry any more']);
  assert.ok(!vm.some((r) => /RuntimeError|secret/.test(JSON.stringify(r))), 'a stored string that is not a known code is never shown');
});

test('titleOnlyNotice counts the records and says what the answer rests on', () => {
  const some = { status: 'held', synthesis: { text: 'x' }, records: FIVE_RECORDS,
    content: { records: 5, with_content: 3, title_only: [{ id: '13', reason: 'no_match' }, { id: '14', reason: 'lane_error' }] } };
  assert.equal(titleOnlyNotice(some), '2 of 5 records could only be read by title; this answer does not rest on what is inside them.');
  some.content.title_only.pop();
  assert.equal(titleOnlyNotice(some), '1 of 5 records could only be read by title; this answer does not rest on what is inside it.');
  assert.equal(titleOnlyNotice({ ...some, status: 'running', synthesis: null }), '1 of 5 records could only be read by title; the reviewers cannot see what is inside it.');
  assert.equal(titleOnlyNotice({ ...some, status: 'failed', error: 'referee_unavailable', synthesis: null }), '1 of 5 records could only be read by title.');
  assert.equal(titleOnlyNotice({ ...some, content: { records: 5, with_content: 5, title_only: [] } }), '');
  assert.equal(titleOnlyNotice({ status: 'held', synthesis: { text: 'x' } }), '');
  // the failure banner already says it: the notice does not say it twice
  assert.equal(titleOnlyNotice({ ...some, status: 'failed', error: 'record contents could not be read', synthesis: null }), '');
});

test('titleOnlyVM: an unreviewed AI image read picked on its own says why it was not used', () => {
  const vm = titleOnlyVM({ records: [{ id: '20', card: 'imaging', kind: 'ai_draft', title: 'AI draft ready for review (4 findings)' }],
    content: { records: 1, with_content: 0, title_only: [{ id: '20', reason: 'not_reviewed' }] } });
  assert.deepEqual(vm, [{ id: '20', title: 'AI draft ready for review (4 findings)', card: 'imaging', reason: 'not_reviewed',
    why: 'it is an AI image read that has not been reviewed, so it was not used' }]);
});

test('runErrorText: a run that could not read any record says so in plain words', () => {
  assert.equal(runErrorText({ error: 'record contents could not be read' }),
    'BALM could not read the contents of the records you chose, so no answer is shown.');
});

test('held run with title-only records: a visible notice names them and why', async () => {
  const run = runWith({ records: FIVE_RECORDS, n_records: 5,
    content: { records: 5, with_content: 3, chars: 900, title_only: [{ id: '13', reason: 'no_match' }, { id: '14', reason: 'lane_error' }] } });
  const root = await openWith(run);
  const notice = root.querySelector('.sw-title-only');
  assert.ok(notice, 'title-only notice');
  assert.ok(notice.querySelector('.degraded'), 'drawn as a visible banner');
  assert.match(notice.textContent, /2 of 5 records could only be read by title; this answer does not rest on what is inside them\./);
  const rows = notice.querySelectorAll('li');
  assert.deepEqual(rows.map((li) => li.getAttribute('data-record')), ['13', '14']);
  assert.equal(rows[0].textContent, 'Hospital radiology: knee pain (Visit) — nothing is stored behind this entry any more');
  assert.equal(rows[1].textContent, 'Lab report added: 4 results (Lab results) — BALM hit a problem opening it');
  assert.ok(!/MRI knee right \(imaging\) —/.test(notice.textContent), 'a record that was read is not listed');
  assert.ok(!/no_match|lane_error/.test(root.textContent), 'no reason codes on the page');
  assert.match(root.textContent, /3 of 5 read/);
  assert.ok(root.querySelector('#sw-release'), 'the run is still held for the person to decide');
  page.default.unmount();
});

test('a run whose every record was read shows no title-only notice', async () => {
  const root = await openWith(runWith({ content: { records: 1, with_content: 1, chars: 40, title_only: [] } }));
  assert.equal(root.querySelector('.sw-title-only'), null);
  page.default.unmount();
  const old = await openWith(runWith({ content: { records: 1, with_content: 0, chars: 0 } })); // stored before the reasons
  assert.equal(old.querySelector('.sw-title-only'), null);
  page.default.unmount();
});

test('readInPartVM names the records that were too long to read to their end; junk and old runs are safe', () => {
  assert.deepEqual(readInPartVM(null), []);
  assert.deepEqual(readInPartVM({ content: { records: 1, with_content: 1, title_only: [] } }), [], 'every record was read whole');
  assert.deepEqual(readInPartVM({ content: { cut: 'junk' } }), []);
  const run = { status: 'held', synthesis: { text: 'x' }, records: FIVE_RECORDS,
    content: { records: 5, with_content: 5, title_only: [], cut: [{ id: '13', read: 236400, of: 612000 }, null,
      { id: '14', read: '9', of: 10 }, { id: '15', read: 10, of: 10 }, { read: 1, of: 2 }] } };
  assert.deepEqual(readInPartVM(run), [{ id: '13', title: 'Hospital radiology: knee pain', card: 'visit', read: 236400, of: 612000,
    words: 'the first 236,400 of its 612,000 characters were read' }]);
  assert.equal(readInPartNotice(run),
    '1 record was too long to read to its end; this answer rests on the part that was read, and what the rest says is not known.');
  assert.equal(readInPartNotice({ ...run, status: 'running', synthesis: null }),
    '1 record was too long to read to its end; the reviewers are reading the first part of it.');
  assert.equal(readInPartNotice({ ...run, status: 'failed', synthesis: null }), '1 record was too long to read to its end.');
  run.content.cut.push({ id: '12', read: 5, of: 50 });
  assert.match(readInPartNotice(run), /^2 records were too long to read to their end; this answer rests on the part that was read/);
  assert.equal(readInPartNotice({ content: { cut: [] } }), '');
});

test('held run with a record read in part: a visible notice names it and how much was read', async () => {
  const run = runWith({ records: FIVE_RECORDS, n_records: 5,
    content: { records: 5, with_content: 5, chars: 240000, title_only: [], cut: [{ id: '13', read: 236400, of: 612000 }] } });
  const root = await openWith(run);
  const notice = root.querySelector('.sw-read-in-part');
  assert.ok(notice && notice.querySelector('.degraded'), 'drawn as a visible banner');
  assert.match(notice.textContent, /1 record was too long to read to its end; this answer rests on the part that was read/);
  const rows = notice.querySelectorAll('li');
  assert.deepEqual(rows.map((li) => li.getAttribute('data-record')), ['13']);
  assert.equal(rows[0].textContent, 'Hospital radiology: knee pain (Visit) — the first 236,400 of its 612,000 characters were read');
  assert.equal(root.querySelector('.sw-title-only'), null, 'it was read, in part: it is not listed as title only');
  page.default.unmount();
  const whole = await openWith(runWith({ content: { records: 1, with_content: 1, chars: 40, title_only: [] } }));
  assert.equal(whole.querySelector('.sw-read-in-part'), null);
  page.default.unmount();
});

test('failed run that could read no record: the plain reason once, the records and why, no answer', async () => {
  const failed = runWith({ status: 'failed', error: 'record contents could not be read', synthesis: null,
    records: FIVE_RECORDS.slice(0, 2), n_records: 2, roster: [], rounds: [], claims: [], groups: [], plan: {},
    seats_seated: 0, seats_failed: 0,
    content: { records: 2, with_content: 0, chars: 0, title_only: [{ id: '12', reason: 'lane_error' }, { id: '13', reason: 'no_match' }] } });
  const root = await openWith(failed);
  const banner = root.querySelector('.sw-run-error');
  assert.match(banner.textContent, /BALM could not read the contents of the records you chose, so no answer is shown\./);
  assert.equal(root.textContent.split('BALM could not read the contents').length, 2, 'said once');
  const notice = root.querySelector('.sw-title-only');
  assert.ok(notice, 'the records are named under the banner');
  assert.equal(notice.querySelector('.degraded'), null, 'no second banner');
  assert.deepEqual(notice.querySelectorAll('li').map((li) => li.textContent), [
    'MRI knee right (Imaging) — BALM hit a problem opening it',
    'Hospital radiology: knee pain (Visit) — nothing is stored behind this entry any more']);
  assert.ok(!/record contents could not be read/.test(root.textContent), 'the stored code is never shown');
  assert.equal(root.querySelector('.ai-draft'), null, 'no synthesis is drawn');
  assert.equal(root.querySelector('#sw-release'), null);
  assert.ok(root.querySelector('#sw-retry'), 'Try again is offered');
  assert.match(root.textContent, /No reviewers were seated/);
  assert.ok(!/Waiting for the swarm/.test(root.textContent), 'a failed run is not waiting for anything');
  page.default.unmount();
});

/* ---------------- a record that is gone cannot stay selected ---------------- */

test('Try again over a record that was deleted since: the selection keeps only records still offered', async () => {
  const failed = runWith({ status: 'failed', error: 'worker_failed', synthesis: null,
    records: [{ id: '12', card: 'imaging', kind: 'study', title: 'CT chest' },
      { id: '13', card: 'visit', kind: 'visit', title: 'Hospital radiology: knee pain' }] });
  const api = async (path, opts) => {
    if (opts && opts.method === 'POST') throw Object.assign(new Error('unknown record ids (not in your timeline): 13'), { code: 'bad_request', status: 400 });
    if (path === '/api/swarm/runs/sr_1') return failed;
    if (path === '/api/swarm/records') return { events: [{ id: 12, card: 'imaging', kind: 'study', title: 'CT chest', occurred_at: '2026-10-01' }] };
    return { runs: [] };
  };
  const root = await openWith(failed, api);
  root.querySelector('#sw-retry').click();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(page.default.state.view, 'compose');
  assert.deepEqual([...page.default.state.selected], ['12'], 'the deleted visit is no longer selected');
  assert.equal(root.querySelector('#sw-rec-13'), null, 'and it is not offered');
  assert.equal(root.querySelector('#sw-rec-12').checked, true);
  assert.match(root.querySelector('#sw-count').textContent, /^1 record selected/);
  page.default.unmount();
});


/* ---------------- ERRATA E26: the answer first, the work behind it ---------------- */

const DEEP_RUN = {
  id: 'sr_9', question: 'What did my last visit say about my back pain?', status: 'held', created: '2026-11-10T10:00:00+00:00',
  n_records: 2, n_claims: 4,
  records: [{ id: '1', card: 'visit', kind: 'visit', title: 'Synthetic clinic: back pain' },
    { id: '2', card: 'meds', kind: 'start', title: 'Started a synthetic medicine' }],
  roster: [
    { role: 'historian', stage: 'done', claims: 2, tokens_in: 900, tokens_out: 300, calls: 2, reason: 'reads both records', engaged: true, responded: 1, changed_mind: 1, pieces: 3 },
    { role: 'integrator', stage: 'done', claims: 0, tokens_in: 800, tokens_out: 400, calls: 2, reason: 'keeps the table', engaged: true },
    { role: 'advocate', stage: 'done', claims: 1, tokens_in: 700, tokens_out: 300, calls: 1, reason: 'always seated' },
    { role: 'skeptic', stage: 'done', claims: 1, tokens_in: 600, tokens_out: 200, calls: 1, reason: 'always seated', checked: 3 },
    { role: 'grader', stage: 'done', claims: 0, tokens_in: 500, tokens_out: 100, calls: 1, reason: 'always seated', graded: 4 }],
  rounds: [
    { id: 'read', label: 'Independent reads', status: 'done', calls: 4, tokens: 1200, steps: [
      { id: 'read', label: 'Each reviewer reads its records on its own', status: 'done', calls: 3, tokens: 900, note: '' },
      { id: 'memo', label: 'Reviewers with long records write one memo from their pieces', status: 'done', calls: 1, tokens: 300, note: '' }] },
    { id: 'respond', label: 'Deliberation', status: 'done', calls: 4, tokens: 2000, reason: 'stopped after round 1 of 2: that round changed nothing', steps: [
      { id: 'integrate:0', label: 'The integrator builds the table of explanations and the issues', status: 'done', calls: 1, tokens: 600, note: '2 explanations, 1 issue' },
      { id: 'respond:1', label: 'Round 1: reviewers answer each other and the open issues', status: 'done', calls: 2, tokens: 800, note: '1 responses, 1 disagreeing or refining, 1 changed their mind' },
      { id: 'integrate:1', label: 'The integrator updates the table and the issues after round 1', status: 'done', calls: 1, tokens: 600, note: '1 row changed' }] },
    { id: 'critique', label: 'Record check and evidence grades', status: 'done', calls: 2, tokens: 1400, steps: [] },
    { id: 'referee', label: 'Independent write-ups and the answer', status: 'done', calls: 4, tokens: 3000, steps: ['junk', { id: 'x' }] }],
  claims: [
    { agent: 'historian', stance: 'support', text: 'The note records numbness around the back passage since yesterday.', cites: ['record:1'], confidence: 0.9, group: 0, disagreement: 0, round: 'read', grade: 'high', red_flag: true, quote: 'numb when wiping', quote_check: 'found', check: 'supported', check_note: 'the skin around the back passage feels numb', to: null, position: '' },
    { agent: 'historian', stance: 'support', text: 'The pain is mechanical.', cites: ['record:1'], confidence: 0.6, group: 1, disagreement: 0, round: 'read', grade: 'very_low', quote: 'no warning signs today', quote_check: 'not_found', check: 'contradicted', check_note: 'hard to start passing urine' },
    { agent: 'advocate', stance: 'dissent', text: 'Ten weeks of pain fits a strain.', cites: ['record:1'], confidence: 0.4, group: 2, disagreement: 0, round: 'advocate', grade: 'low', check: 'partly' },
    { agent: 'skeptic', stance: 'dissent', text: 'The plan does not match the symptoms.', cites: ['record:1'], confidence: 0.7, group: 3, disagreement: 0, round: 'respond', to: 1, position: 'disagree', about: 'historian', check: 'not_supported' }],
  groups: [], dropped: { uncited: 0, foreign: 0, foreign_cites: 0 },
  memos: [{ role: 'historian', round: 'read', pass: 0, memo: 'The last note adds new symptoms late in the visit.', could_not_determine: ['whether an examination followed'] },
    { role: 'historian', round: 'respond', pass: 1, memo: 'second-round memo is not a first reading', could_not_determine: [] }, 'junk'],
  differential: {
    note: 'The new symptoms decide the urgency.',
    rows: [
      { id: 'D1', explanation: 'Pressure on the nerves at the base of the spine', standing: 'leading', for: 'numbness and trouble passing urine', for_claims: [0], against: '', against_claims: [], confirm_or_exclude: 'an urgent examination and scan', urgency_if_true: 'emergency', change: 'unchanged', why: '', added_pass: 0 },
      { id: 'D2', explanation: 'A muscle strain', standing: 'unlikely', for: 'ten weeks of pain after lifting', for_claims: [2], against: 'does not explain the numbness', against_claims: [0, 'x'], confirm_or_exclude: '', urgency_if_true: 'whenever', change: 'updated', why: 'the historian withdrew its mechanical reading', added_pass: 0 },
      { id: 'D3' }, 'junk'],
    changes: [{ pass: 0, row: 'D1', change: 'new' }, { pass: 1, row: 'D2', change: 'updated', fields: ['standing'], why: 'the historian withdrew its mechanical reading' },
      { pass: 1, row: 'D1', change: 'updated', fields: ['for_claims'], why: 'more claims point at it' }],
  },
  issues: [
    { id: 'I1', title: 'Are the new symptoms recorded?', question: 'Does the note state them or imply them?', status: 'resolved', resolution: 'the note states them in its own words',
      positions: [{ seat: 'historian', position: 'stated near the end of the note', cites: ['record:1'], pass: 1 }, { seat: 'ghost' }] },
    { id: 'I2', title: 'Was an examination done?', question: '', status: 'left_open', resolution: 'Not settled in the rounds this review ran.', positions: [] },
    { id: 'I3' }],
  minds: [{ seat: 'historian', claim: 1, was: 'The pain is mechanical.', now: 'The new symptoms mean it is not simply mechanical.', because: 'the note itself records them', pass: 1 }, { seat: 'x' }],
  advocate: { alternative: 'D2', case: 'The pain began after lifting and has eased with exercise.', unexplained: ['the numbness'], decider: 'an examination of sensation', verdict: 'weak', claims: 1 },
  progress: { seconds: 754.2, calls: 15, tokens: 912345, token_cap: 16000000, in_flight: 0, now: [] },
  synthesis: {
    text: 'Not resolved — AI draft. Your last note records new numbness and trouble passing urine. When to seek care: go to an emergency department today.',
    points: ['The note records new symptoms.'], questions: ['Was a scan arranged?'], gaps: ['an examination record'],
    model: 'reasoning-model', urgency: 'emergency', urgency_words: 'today, as an emergency',
    seek_care: 'Go to an emergency department today.', leading: { id: 'D1', explanation: 'Pressure on the nerves at the base of the spine' },
    removed_directives: 1,
    agreement: { runs: 3, summary: '3 independent write-ups of this review were compared. They did not all agree on how soon you should be seen (2 said today, as an emergency; 1 said within a day or a few days).',
      note: '',
      leading: { agreed: true, values: [{ value: 'D1', words: 'Pressure on the nerves at the base of the spine', count: 3 }] },
      urgency: { agreed: false, values: [{ value: 'emergency', words: 'today, as an emergency', count: 2 }, { value: 'urgent', words: 'within a day or a few days', count: 1 }] },
      differences: [{ topic: 'how soon', versions: ['today', 'within days'] }, { topic: '' }] },
    drafts: [{ n: 1, text: 'First write-up.', urgency: 'emergency' }, { n: 2, text: 'Second write-up.', urgency: 'emergency' }, { n: 3, text: 'Third write-up.', urgency: 'urgent' }],
  },
};

test('durationText reads as minutes and seconds', () => {
  assert.equal(durationText(45.4), '45 s');
  assert.equal(durationText(754.2), '12 min 34 s');
  assert.equal(durationText(60), '1 min 00 s');
  assert.equal(durationText(undefined), '0 s');
});

test('stageBadge: a seat waiting for its call says so', () => {
  assert.deepEqual(stageBadge('queued'), { text: 'waiting for a free model', tone: 'hold' });
  assert.equal(stageBadge('queued', 'failed').text, 'did not get a turn');
});

test('stepsVM lists what happened inside a round and is safe on junk', () => {
  const steps = stepsVM(DEEP_RUN.rounds[1]);
  assert.deepEqual(steps.map((x) => x.id), ['integrate:0', 'respond:1', 'integrate:1']);
  assert.equal(steps[0].note, '2 explanations, 1 issue');
  assert.deepEqual(stepsVM(DEEP_RUN.rounds[3]), []);
  assert.deepEqual(stepsVM(undefined), []);
  assert.deepEqual(stepsVM({ steps: 'x' }), []);
});

test('progressVM: calls in flight, who is doing what, tokens and time so far', () => {
  const running = { status: 'running', created: '2026-11-10T10:00:00+00:00',
    progress: { seconds: 61.5, calls: 7, tokens: 123456, token_cap: 16000000, in_flight: 3,
      now: [{ role: 'historian', doing: 'reading its records' }, { role: 'referee', doing: 'writing up the review' }, { role: 'visit', doing: '' }, 'junk'] } };
  const p = progressVM(running, Date.parse('2026-11-10T10:04:20+00:00'));
  assert.equal(p.inFlightText, '3 calls to the models in flight');
  assert.deepEqual(p.now.map((n) => [n.label, n.doing]), [['Record historian', 'reading its records'], ['Referee', 'writing up the review'], ['Visit-notes reader', '']]);
  assert.equal(p.seconds, 260, 'a running review counts from when it was created');
  assert.deepEqual([p.calls, p.tokens, p.tokenCap, p.known], [7, 123456, 16000000, true]);
  // a finished run reports what the engine measured; one call reads in the singular
  assert.equal(progressVM(DEEP_RUN, Date.now()).seconds, 754.2);
  assert.equal(progressVM({ progress: { in_flight: 1, now: [{ role: 'labs' }] } }).inFlightText, '1 call to the models in flight');
  // a run stored before E26 has none of this
  const old = progressVM(FIXTURE_RUN, Date.now());
  assert.deepEqual([old.known, old.inFlight, old.now.length, old.inFlightText], [false, 0, 0, 'No call to a model is in flight']);
});

test('tableVM: the explanations in plain words, what changed, and junk dropped', () => {
  const t = tableVM(DEEP_RUN);
  assert.deepEqual(t.rows.map((r) => [r.id, r.standingText, r.urgencyText, r.changed]), [
    ['D1', 'fits best', 'today, as an emergency', false], ['D2', 'unlikely', 'not stated', true]]);
  assert.deepEqual(t.rows[1].againstClaims, [0]);
  assert.equal(t.rows[1].why, 'the historian withdrew its mechanical reading');
  assert.deepEqual(t.changes, [{ pass: 1, row: 'D2', change: 'updated', why: 'the historian withdrew its mechanical reading' }]);
  assert.equal(t.note, 'The new symptoms decide the urgency.');
  assert.deepEqual(tableVM(FIXTURE_RUN), { rows: [], changes: [], note: '' });
  assert.deepEqual(tableVM({ differential: 'x' }).rows, []);
});

test('issuesVM: each point, how it was settled, and who said what', () => {
  const issues = issuesVM(DEEP_RUN);
  assert.deepEqual(issues.map((i) => [i.id, i.statusText, i.tone]), [['I1', 'settled', 'pass'], ['I2', 'left open', 'hold']]);
  assert.deepEqual(issues[0].positions, [{ seat: 'historian', label: 'Record historian', position: 'stated near the end of the note', cites: ['record:1'] }]);
  assert.equal(issues[1].resolution, 'Not settled in the rounds this review ran.');
  assert.deepEqual(issuesVM(FIXTURE_RUN), []);
});

test('mindsVM, memosVM and advocateVM carry the reviewers\' own words', () => {
  assert.deepEqual(mindsVM(DEEP_RUN), [{ seat: 'historian', label: 'Record historian', was: 'The pain is mechanical.',
    now: 'The new symptoms mean it is not simply mechanical.', because: 'the note itself records them', pass: 1 }]);
  assert.deepEqual(memosVM(DEEP_RUN), [{ role: 'historian', label: 'Record historian',
    memo: 'The last note adds new symptoms late in the visit.', cannot: ['whether an examination followed'] }]);
  const a = advocateVM(DEEP_RUN);
  assert.equal(a.alternative, 'D2');
  assert.equal(a.verdict, 'The alternative is weak');
  assert.deepEqual(a.unexplained, ['the numbness']);
  assert.equal(advocateVM(FIXTURE_RUN), null);
  assert.deepEqual([mindsVM({}), memosVM({ memos: 'x' })], [[], []]);
});

test('answerVM: how soon, and where the independent write-ups agreed or differed', () => {
  const a = answerVM(DEEP_RUN);
  assert.deepEqual([a.urgency, a.urgencyText, a.urgencyTone], ['emergency', 'today, as an emergency', 'fail']);
  assert.equal(a.leading, 'Pressure on the nerves at the base of the spine');
  assert.equal(a.runs, 3);
  assert.equal(a.differ, true);
  assert.deepEqual(a.points.map((x) => [x.label, x.agreed, x.text]), [
    ['The most likely explanation', true, '3 said Pressure on the nerves at the base of the spine'],
    ['How soon to be seen', false, '2 said today, as an emergency; 1 said within a day or a few days']]);
  assert.deepEqual(a.differences, [{ topic: 'how soon', versions: ['today', 'within days'] }]);
  assert.deepEqual(a.drafts.map((d) => [d.n, d.urgencyText]), [[1, 'today, as an emergency'], [2, 'today, as an emergency'], [3, 'within a day or a few days']]);
  assert.equal(a.removed, 1);
  assert.equal(a.raisedBy, '');
  const raised = JSON.parse(JSON.stringify(DEEP_RUN));
  raised.synthesis.urgency_raised = { urgency: 'emergency', row: 'D1', explanation: 'Pressure on the nerves at the base of the spine', was: 'soon' };
  assert.equal(answerVM(raised).raisedBy, 'Pressure on the nerves at the base of the spine');
  // a run stored before E26: one write-up, nothing to compare, no urgency recorded
  const old = answerVM(FIXTURE_RUN);
  assert.deepEqual([old.runs, old.points, old.differ, old.urgencyText, old.drafts], [0, [], false, '', []]);
});

test('claimChecks: what the checks found, in plain words', () => {
  assert.deepEqual(claimChecks(DEEP_RUN.claims[0]).map((x) => [x.text, x.tone]), [
    ['raised as urgent', 'fail'], ['the record says this', 'pass']]);
  assert.match(claimChecks(DEEP_RUN.claims[0])[1].title, /the skin around the back passage feels numb/);
  assert.deepEqual(claimChecks(DEEP_RUN.claims[1]).map((x) => x.text), ['the record says otherwise', 'its quoted words are not in the record']);
  assert.deepEqual(claimChecks(DEEP_RUN.claims[2]).map((x) => [x.text, x.tone]), [['the record says part of this', 'hold']]);
  assert.deepEqual(claimChecks(DEEP_RUN.claims[3]).map((x) => x.text), ['not found in the record', 'disagrees with another reviewer']);
  assert.deepEqual(claimChecks(FIXTURE_RUN.claims[0]), []);
  assert.deepEqual(claimChecks(undefined), []);
});

function deepCtx(run) {
  return { api: async () => JSON.parse(JSON.stringify(run)), nav: () => {} };
}

test('a held run shows the answer first, plain, with how soon and where the write-ups differed', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(DEEP_RUN));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  const panels = root.querySelectorAll('.panel');
  assert.ok(panels[0].classList.contains('sw-answer'), 'the answer is the first panel under the question');
  const answer = root.querySelector('.sw-answer');
  assert.match(answer.textContent, /Your last note records new numbness and trouble passing urine/);
  assert.match(answer.textContent, /When to seek care: go to an emergency department today/);
  assert.match(root.querySelector('.sw-urgency').textContent, /How soon to be seen:.*today, as an emergency/);
  const agreement = root.querySelector('.sw-agreement');
  assert.ok(agreement.classList.contains('differ'));
  assert.match(agreement.textContent, /3 independent write-ups of this review were compared/);
  assert.match(agreement.textContent, /How soon to be seen: 2 said today, as an emergency; 1 said within a day or a few days/);
  assert.match(agreement.textContent, /cannot show a mistake they all share/);
  assert.match(root.querySelector('.sw-removed').textContent, /One sentence that told you what to do about a medicine was taken out/);
  assert.equal(root.querySelector('.sw-drafts').querySelectorAll('div[data-draft]').length, 3);
  assert.equal(root.querySelector('.sw-progress'), null, 'nothing is happening now in a held run');
  assert.equal(root.querySelector('.sw-raised'), null, 'the write-ups set the time themselves here');
  // no clinician shorthand in what the page itself says about the answer
  assert.doesNotMatch(answer.textContent, /\b(ddx|dx|hx|pt|prn|bid|tid)\b/i);
  page.default.unmount();
});

test('the work behind the answer: table, issues, changes of mind, the advocate, memos, checks', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(DEEP_RUN));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  const work = root.querySelector('.sw-deliberation');
  assert.ok(work, 'the deliberation panel');
  const rows = work.querySelector('.sw-table').querySelectorAll('tr[data-row]');
  assert.deepEqual(rows.map((r) => [r.getAttribute('data-row'), r.getAttribute('data-standing')]), [['D1', 'leading'], ['D2', 'unlikely']]);
  assert.match(rows[0].textContent, /Pressure on the nerves at the base of the spine.*fits best.*numbness and trouble passing urine.*an urgent examination and scan.*today, as an emergency/);
  assert.match(rows[1].textContent, /changed during the review/);
  assert.match(work.querySelector('.sw-table-changes').textContent, /After round 1, “A muscle strain” was updated: the historian withdrew its mechanical reading/);
  for (const heading of ['Explanation', 'How it stands', 'What speaks for it', 'What speaks against it', 'What would confirm or rule it out', 'If true, to be seen']) {
    assert.ok(work.querySelector('.sw-table').textContent.includes(heading), heading);
  }
  const issues = work.querySelectorAll('.sw-issue');
  assert.deepEqual(issues.map((i) => i.getAttribute('data-status')), ['resolved', 'left_open']);
  assert.match(work.querySelector('.sw-issues').textContent, /Points the reviewers had to settle \(1 of 2 settled\)/);
  assert.match(issues[0].textContent, /Record historian: stated near the end of the note.*How it was settled: the note states them in its own words/);
  assert.match(issues[1].textContent, /left open.*Why it is left open: Not settled in the rounds this review ran/);
  assert.match(work.querySelector('.sw-minds').textContent, /Record historian first said: The pain is mechanical\. Now: The new symptoms mean it is not simply mechanical\. Because: the note itself records them/);
  assert.match(work.querySelector('.sw-advocate').textContent, /Argued for: A muscle strain.*What would decide it: an examination of sensation.*The alternative is weak/);
  assert.match(work.querySelector('.sw-memos').textContent, /The last note adds new symptoms late in the visit.*Could not determine:.*whether an examination followed/);
  assert.doesNotMatch(work.querySelector('.sw-memos').textContent, /second-round memo/);
  // the rounds say what happened in each, and the roster what each reviewer did
  const steps = root.querySelector('.sw-steps');
  assert.match(steps.textContent, /Deliberation — stopped after round 1 of 2: that round changed nothing/);
  assert.match(steps.textContent, /The integrator updates the table and the issues after round 1.*done.*1 row changed.*1 call/);
  const historian = root.querySelectorAll('.sw-agent')[0];
  assert.match(historian.textContent, /changed its mind once/);
  assert.match(historian.textContent, /read in 3 pieces/);
  assert.match(root.textContent, /3 checked against the records/);
  // the evidence board carries what the checks found about each claim
  const checks = root.querySelectorAll('.sw-check').map((c) => c.textContent);
  assert.deepEqual(checks, ['raised as urgent', 'the record says this', 'the record says otherwise', 'its quoted words are not in the record',
    'the record says part of this', 'not found in the record', 'disagrees with another reviewer']);
  page.default.unmount();
});

test('a running review shows who is doing what, how many calls are in flight, tokens and time', async () => {
  const running = JSON.parse(JSON.stringify(DEEP_RUN));
  running.status = 'running';
  running.synthesis = null;
  running.created = new Date(Date.now() - 125000).toISOString();
  running.rounds[1].status = 'running';
  running.rounds[2].status = running.rounds[3].status = 'waiting';
  running.roster[0] = { ...running.roster[0], stage: 'responding', doing: 'answering the other reviewers' };
  running.roster[2] = { ...running.roster[2], stage: 'queued', doing: 'waiting for a free model' };
  running.progress = { seconds: 120, calls: 9, tokens: 345678, token_cap: 16000000, in_flight: 2,
    now: [{ role: 'historian', doing: 'answering the other reviewers' }, { role: 'integrator', doing: 'updating the table of explanations' }] };
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(running));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  const now = root.querySelector('.sw-progress');
  assert.ok(now, 'the live panel');
  assert.equal(root.querySelectorAll('.panel')[0], now, 'while it runs, what is happening comes first');
  assert.match(now.textContent, /2 calls to the models in flight/);
  assert.deepEqual(now.querySelector('.sw-now').querySelectorAll('li').map((li) => li.textContent), [
    'Record historian is answering the other reviewers', 'Clinical integrator is updating the table of explanations']);
  assert.match(now.textContent, /2 min 0\d s so far/);
  assert.match(now.textContent, /9 calls finished/);
  assert.match(now.textContent, /345,678 tokens used/);
  assert.equal(root.querySelector('.sw-answer'), null, 'no answer yet');
  // while it runs: the same expectation of time, and that the person can leave
  assert.match(root.querySelector('#sw-running-how-long').textContent, /about 20 to 45 minutes in all\. You can leave this page and come back; it carries on/);
  assert.doesNotMatch(root.textContent, /quarter of an hour/);
  const cards = root.querySelectorAll('.sw-agent');
  assert.match(cards[0].textContent, /responding.*Now: answering the other reviewers/);
  assert.match(cards[2].textContent, /waiting for a free model/);
  assert.equal(root.querySelector('.sw-table').getAttribute('open'), 'open', 'the table is open while it is being worked on');
  page.default.unmount();
});

test('a review that has only just started already says how long it takes; a finished one does not', async () => {
  // the engine has not reported any progress yet: no live panel, but the sentence is there
  const fresh = JSON.parse(JSON.stringify(DEEP_RUN));
  fresh.status = 'running'; fresh.synthesis = null; delete fresh.progress;
  let root = document.createElement('div');
  await page.default.mount(root, deepCtx(fresh));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(root.querySelector('.sw-progress'), null);
  assert.equal(root.querySelector('#sw-running-how-long').textContent, page.HOW_LONG.running);
  page.default.unmount();
  const held = JSON.parse(JSON.stringify(DEEP_RUN));
  root = document.createElement('div');
  await page.default.mount(root, deepCtx(held));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(root.querySelector('#sw-running-how-long'), null);
  page.default.unmount();
});

test('a run stored before E26 renders as before: no empty panels for work that was not recorded', async () => {
  const held = JSON.parse(JSON.stringify(FIXTURE_RUN));
  held.status = 'held';
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(held));
  await page.default.openRun('sr_1');
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(root.querySelector('.sw-answer'), 'the answer still comes first');
  assert.equal(root.querySelector('.sw-deliberation'), null);
  assert.equal(root.querySelector('.sw-steps'), null);
  assert.equal(root.querySelector('.sw-agreement'), null);
  assert.equal(root.querySelector('.sw-urgency'), null);
  assert.equal(root.querySelectorAll('.sw-check').length, 0);
  page.default.unmount();
});


test('when a checked warning sign set the time to be seen, the answer says which', async () => {
  const run = JSON.parse(JSON.stringify(DEEP_RUN));
  run.synthesis.urgency_raised = { urgency: 'emergency', row: 'D1', explanation: 'Pressure on the nerves at the base of the spine', was: 'soon' };
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(run));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  assert.match(root.querySelector('.sw-urgency').textContent,
    /today, as an emergency.*because a warning sign in your records has not been ruled out: Pressure on the nerves at the base of the spine/);
  page.default.unmount();
});


test('a section the person opened stays open when a running review redraws the page', async () => {
  const running = JSON.parse(JSON.stringify(DEEP_RUN));
  running.status = 'running';
  running.synthesis = null;
  const root = document.createElement('div');
  await page.default.mount(root, deepCtx(running));
  await page.default.openRun('sr_9');
  await new Promise((r) => setTimeout(r, 0));
  const issues = root.querySelector('.sw-issues');
  assert.equal(issues.getAttribute('open'), null, 'closed until someone opens it');
  issues.open = true;
  issues.dispatch('toggle');
  const table = root.querySelector('.sw-table');
  table.open = false;
  table.dispatch('toggle');
  page.default.render(); // what the poll does
  assert.equal(root.querySelector('.sw-issues').getAttribute('open'), 'open');
  assert.equal(root.querySelector('.sw-table').getAttribute('open'), null, 'and one the person shut stays shut');
  assert.equal(root.querySelector('.sw-minds').getAttribute('open'), null);
  page.default.unmount();
});


/* ---------------- questions, the comparison, the fingerprint, unused records (E26) ---------------- */

const SYNERGY = {
  seat_questions: { asked: [
    { id: 'Q1', from: 'historian', to: 'labs', question: 'Was the ferritin repeated?', status: 'cannot_tell', answer: 14 },
    { id: 'Q2', from: 'labs', to: 'visit', question: 'What did the last note plan?', status: 'left_open', answer: null },
    { id: 'Q3', from: 'visit', to: 'labs', question: '', status: 'answered' }, null],
  dropped: { unknown_seat: 2, self: 0, made_up_reason: 4, over_limit: 1 } },
  tournament: { status: 'done', top: 'D2', leading: 'D1', agrees: false, close: false, contested: true, same_model: false,
    pairs: 3, comparisons: 6, verdicts: 5, no_verdict: 1, order_dependent: 1, note: 'It cannot catch a mistake that every reviewer shares.',
    rows: [{ id: 'D2', explanation: 'Low vitamin B12', won: 3, tied: 1, of: 4, rank: 1, strength: 2.4 },
      { id: 'D1', explanation: 'Low iron', won: 1, tied: 0, of: 3, rank: 2 }, { id: 'D3', explanation: 'Thyroid', won: 0, tied: 1, of: 3, rank: 3 }] },
  reading: { subsets: [{ sha256: 'ab12cd34ef56' + '0'.repeat(52), records: 3, chars: 12345, seats: ['historian', 'integrator'] },
    { sha256: 'ff00ee11dd22' + '1'.repeat(52), records: 1, chars: 900, seats: ['labs'] }], same_for_all: false },
  unused_records: [{ id: '14', title: 'Lab report added: 4 results', card: 'labs', content: true }, { id: '16', title: '', card: 'careteam', content: false }],
  sweep: { records: ['14'], claims: 1, note: 'One result bears on it.', read: true },
};

test('questionsVM: who asked whom, what became of it, and what was never put to anyone', () => {
  assert.deepEqual(questionsVM(null), { rows: [], dropped: [] });
  assert.deepEqual(questionsVM({ seat_questions: 'junk' }), { rows: [], dropped: [] });
  const vm = questionsVM(SYNERGY);
  assert.deepEqual(vm.rows.map((q) => [q.id, q.from, q.to, q.statusText, q.tone, q.answer]), [
    ['Q1', 'Record historian', 'Labs reviewer', 'answered: the records cannot tell', 'pass', 14],
    ['Q2', 'Labs reviewer', 'Visit-notes reader', 'not answered', 'hold', null]]);
  assert.deepEqual(vm.dropped, ['2 questions named a reviewer that does not exist and were not put to anyone.',
    '1 question were over the limit of two a turn and was not put to anyone.']);
});

test('comparisonVM: what each explanation won, in words, and never a number that reads as a likelihood', () => {
  assert.equal(comparisonVM(null), null);
  assert.equal(comparisonVM({ tournament: 'junk' }), null);
  const vm = comparisonVM(SYNERGY);
  assert.deepEqual(vm.rows.map((r) => [r.id, r.words, r.rank]), [['D2', 'won 3 of 4 comparisons, 1 tied', 1],
    ['D1', 'won 1 of 3 comparisons', 2], ['D3', 'won 0 of 3 comparisons, 1 tied', 3]]);
  assert.ok(!JSON.stringify(vm).includes('2.4'), 'a strength is never shown');
  assert.equal(vm.contested, true);
  assert.equal(vm.lines[0], 'Every pair was judged twice, in both orders, by a different model from the one that wrote the table.');
  assert.equal(vm.lines[1], '1 of 3 pairs changed with the order they were shown in and count as ties; 1 of 6 comparisons gave no verdict.');
  assert.equal(vm.lines[2], 'The comparison did not single out one explanation: its top row is not the one the table leads with. The answer gives both.');
  assert.equal(vm.lines[3], 'It cannot catch a mistake that every reviewer shares.');
  const same = comparisonVM({ tournament: { ...SYNERGY.tournament, same_model: true, contested: false, agrees: true } });
  assert.match(same.lines[0], /by the same model that wrote the table \(no other was available\)/);
  assert.equal(same.lines[2], 'Its top row is the one the table leads with.');
  assert.deepEqual(comparisonVM({ tournament: { status: 'skipped', reason: 'Fewer than two explanations were still standing.' } }),
    { status: 'skipped', reason: 'Fewer than two explanations were still standing.', rows: [], lines: [], contested: false });
});

test('readingText and unusedVM: the fingerprint line and the records nobody drew on', () => {
  assert.equal(readingText(null), '');
  assert.equal(readingText({ reading: { subsets: [SYNERGY.reading.subsets[0]] } }),
    'Every reviewer read the same record text (3 records, 12,345 characters, fingerprint ab12cd34ef56).');
  assert.equal(readingText(SYNERGY), 'The reviewers did not all read the same record text (a reviewer of one kind of record reads that kind only): '
    + 'Record historian, Clinical integrator read 3 records, 12,345 characters, fingerprint ab12cd34ef56; Labs reviewer read 1 record, 900 characters, fingerprint ff00ee11dd22.');
  assert.deepEqual(unusedVM(null), { rows: [], sweep: '' });
  const vm = unusedVM(SYNERGY);
  assert.deepEqual(vm.rows, [{ id: '14', title: 'Lab report added: 4 results', titleOnly: false }, { id: '16', title: 'An untitled entry', titleOnly: true }]);
  assert.equal(vm.sweep, 'One reviewer read 1 of them again against the table: 1 claim came of it. One result bears on it.');
});

test('held run: the questions, the comparison, the unused records and the fingerprint are on the page', async () => {
  const root = await openWith(runWith({ ...SYNERGY }));
  const questions = root.querySelector('.sw-asked');
  assert.match(questions.querySelector('summary').textContent, /Questions the reviewers put to each other \(1 of 2 answered\)/);
  assert.deepEqual(questions.querySelectorAll('li').map((li) => li.getAttribute('data-status')), ['cannot_tell', 'left_open']);
  const compared = root.querySelector('.sw-compared');
  assert.deepEqual(compared.querySelectorAll('li').map((li) => li.textContent), [
    'Low vitamin B12 — won 3 of 4 comparisons, 1 tied', 'Low iron — won 1 of 3 comparisons', 'Thyroid — won 0 of 3 comparisons, 1 tied']);
  assert.match(compared.textContent, /did not single out one explanation/);
  assert.deepEqual(root.querySelector('.sw-unused').querySelectorAll('li').map((li) => li.textContent),
    ['Lab report added: 4 results', 'An untitled entry (read by title only)']);
  assert.match(root.querySelector('#sw-totals').textContent, /fingerprint ab12cd34ef56/);
  assert.ok(!/unknown_seat|left_open|cannot_tell\b(?!")/.test(root.querySelector('.sw-deliberation').textContent), 'no codes on the page');
  page.default.unmount();
  const plain = await openWith(runWith({}));
  assert.equal(plain.querySelector('.sw-asked'), null);
  assert.equal(plain.querySelector('.sw-compared'), null);
  assert.equal(plain.querySelector('.sw-unused'), null);
  page.default.unmount();
});


/* ---------------- no plumbing on the page; totals; what the picker does not offer yet ---------------- */

const PLUMBING = /record:\d+|\b[DIQ]\d+\b|\bsr_[a-z0-9]+|\bjob_[a-z0-9]+|\b[a-z]+(?:_[a-z]+)+\b|\b[Cc]laims?\W{1,3}(?:i\s*=\s*)?\d+/g;

/** Every tooltip under a node (the stub's querySelectorAll knows no bare attribute selector, so the loops over
 * '[title]' that stood here until 22 November 2026 looked at nothing). */
function tooltips(root) {
  const out = [];
  const walk = (node) => {
    for (const child of node.childNodes || []) {
      if (child.nodeType !== 1) continue;
      if (child.getAttribute('title')) out.push(child.getAttribute('title'));
      walk(child);
    }
  };
  walk(root);
  return out;
}

test('plainText: record numbers, row ids, claim indexes and field names become words', () => {
  const run = { records: [{ id: '12', title: 'Synthetic  clinic: back pain', occurred_at: '2026-10-06T09:00:00Z' }],
    differential: { rows: [{ id: 'D4', explanation: 'a' }, { id: 'D9', explanation: 'b' }] },
    claims: Array.from({ length: 8 }, () => ({ cites: [] })), issues: [{ id: 'I2' }], seat_questions: { asked: [{ id: 'Q3' }] } };
  assert.equal(plainText('Your note of 6 October (record:12) says so; see D9 and claims 3, 4 (claim 7).', run),
    'Your note of 6 October says so; see explanation 2 and 2 statements (a statement).');
  assert.equal(plainText('record:12 has quote_check not_found; I2 and Q3 stay left_open.', run),
    'the record “Synthetic clinic: back pain” of 6 October 2026 has the check of the quoted words not found; an issue and a question stay left open.');
  // a label that names no row, issue or question of this review, and numbers that are not its claims, are not
  // plumbing: they stay as written (until 22 November 2026 this test required them rewritten too)
  const same = 'See D7 and claims 8, 9 (claim 12); I5 and Q1. Vitamin D4 and D50.9; ferritin 2, 1, 0.';
  assert.equal(plainText(same, run), same);
  assert.equal(page.firstRead('see D9 and claims 3, 4; I2 and Q3 (record:12)', run), 'see D9 and claims 3, 4; I2 and Q3', 'a first read holds no label');
  assert.equal(plainText('Nothing to change here, in 2026.', run), 'Nothing to change here, in 2026.');
  assert.equal(plainText(null, run), '');
  assert.equal(cardLabel('labs'), 'Lab results');
  assert.equal(cardLabel('some_new_card'), 'Some new card');
});

test('totalsText: how long a finished review took and how many reviewer calls it made', () => {
  assert.equal(totalsText({ status: 'held', progress: { seconds: 1200.4, calls: 54 } }), 'This review took about 20 minutes and made 54 reviewer calls.');
  assert.equal(totalsText({ status: 'released', progress: { seconds: 20, calls: 1 } }), 'This review took about 1 minute and made 1 reviewer call.');
  assert.equal(totalsText({ status: 'running', progress: { seconds: 300, calls: 9 } }), '', 'while it runs the progress panel says it');
  assert.equal(totalsText({ status: 'held' }), '');
  assert.equal(totalsText({ status: 'held', progress: { seconds: 0, calls: '3' } }), '');
});

test('a finished run shows its totals with the fingerprint, and no id, record number or field name anywhere', async () => {
  const run = runWith({ ...SYNERGY, id: 'sr_9f3a', job_id: 'job_77c1', job: { id: 'job_77c1', status: 'done', progress: 100 },
    progress: { seconds: 1200.4, calls: 54, tokens: 695536 },
    differential: { rows: [{ id: 'D1', explanation: 'Low iron', standing: 'leading', for: 'record:1 shows it (claims 0, 1)', against: '',
      confirm_or_exclude: 'a repeat test', urgency_if_true: 'soon', change: 'updated', why: 'D2 lost ground after claim 1' },
      { id: 'D2', explanation: 'Low vitamin B12', standing: 'possible', for: '', against: 'quote_check not_found on its only claim', urgency_if_true: 'routine' }],
      changes: [{ pass: 1, row: 'D1', change: 'updated', fields: ['standing'], why: 'I1 settled it for D1' }] },
    issues: [{ id: 'I1', title: 'Is D1 measured?', question: 'Does record:1 give a number?', status: 'left_open',
      resolution: 'claims 0 and 1 do not settle I1', positions: [{ seat: 'labs', position: 'see record:1', pass: 1 }] }],
    minds: [{ seat: 'labs', claim: 1, was: 'D2 leads', now: 'D1 leads', because: 'record:1', pass: 1 }], // claim 1 was made after the first read
    advocate: { alternative: 'D2', case: 'D2 explains claim 1 better.', unexplained: ['why Q1 was left_open'], decider: 'a test', verdict: 'weak' } });
  const root = await openWith(run);
  root.querySelectorAll('details').forEach((d) => { d.open = true; });
  assert.equal(root.querySelector('#sw-totals').textContent,
    'This review took about 20 minutes and made 54 reviewer calls. The reviewers did not all read the same record text (a reviewer of one kind of record reads that kind only): '
    + 'Record historian, Clinical integrator read 3 records, 12,345 characters, fingerprint ab12cd34ef56; Labs reviewer read 1 record, 900 characters, fingerprint ff00ee11dd22.');
  assert.deepEqual(root.textContent.match(PLUMBING) || [], [], 'titles and plain labels only');
  assert.ok(tooltips(root).length > 0);
  for (const tip of tooltips(root)) assert.deepEqual(tip.match(PLUMBING) || [], [], 'tooltips too');
  assert.match(root.textContent, /an issue settled it for explanation 1/);
  page.default.unmount();
});

test('the picker shows plain labels and one collapsed line for what it does not offer, grouped by why with what to do', async () => {
  // the stage account: 44 entries were not offered and the page said nothing of them (the list only held
  // the kinds the person can act on, and none of the 44 was one)
  const entry = (id, card, kind, title, when) => ({ id, card, kind, title, occurred_at: when });
  const many = Array.from({ length: 60 }, (_, n) => entry(100 + n, 'visit', 'visit', `Synthetic visit ${n + 1}`, '2026-09-01'));
  const groups = [
    { reason: 'not_read', count: 1, entries: [entry(9, 'records', 'document', 'Document added: mri-report.pdf', '2026-10-06T09:00:00Z')] },
    { reason: 'no_match', count: 62, entries: many },
    { reason: 'ai_output', count: 2, entries: [entry(13, 'swarm', 'run', 'Swarm review: an earlier question', '2026-10-05'), entry(14, 'swarm', 'run', 'Swarm review: another', '2026-10-05')] },
    { reason: 'not_a_record', count: 1, entries: [entry(12, 'account', 'account.created', 'Account created', '2026-10-01')] },
    { reason: 'made_up_reason', count: 1, entries: [entry(15, 'x', 'y', 'MR study uploaded — 1 series, 1 frames', '2026-10-01')] },
    { reason: 'empty', count: 0, entries: [] }, null, 'x',
  ];
  const root = document.createElement('div');
  await page.default.mount(root, fakeCtx({ api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') {
      return { events: [{ id: 3, card: 'labs', kind: 'report_ingested', title: 'Lab report added: 1 results', occurred_at: '2026-10-02T08:00:00Z' }],
        not_offered: 67, none_readable: false, unread: [], groups };
    }
    throw new Error('unexpected api ' + path);
  } }));
  await new Promise((r) => setTimeout(r, 0));
  const row = root.querySelector('.sw-pick-row');
  assert.equal(row.querySelector('.chip').textContent, 'Lab results');
  assert.equal(row.querySelector('.sw-pick-title').textContent, 'Lab report added: 1 result');
  assert.equal(row.querySelector('.num').textContent, page.localDay('2026-10-02T08:00:00Z'), 'the day where the person is');
  assert.match(row.querySelector('.num').textContent, /^[123] October 2026$/);
  const list = root.querySelector('#sw-not-offered');
  assert.equal(list.tagName.toLowerCase(), 'details');
  assert.ok(!list.open && !list.getAttribute('open'), 'closed until the person opens it');
  assert.equal(list.querySelector('summary').textContent, '67 other entries are not offered; you can do something about 1 of them');
  const blocks = list.querySelectorAll('.sw-not-offered-group');
  assert.deepEqual(blocks.map((b) => [b.getAttribute('data-reason'), b.children[0].textContent]), [
    ['not_read', 'Document not read yet (1): open it in Records and press Read to include it.'],
    ['no_match', 'Entries with nothing stored behind them (62): the item was deleted or replaced, or the entry only notes that something was done; nothing to do.'],
    ['ai_output', 'Earlier AI reviews and answers (2): a review reads records, not earlier AI drafts.'],
    ['not_a_record', 'Not a record (1): account and case activity; nothing to do.'],
    ['other', 'Entry that is not offered (1): nothing to do.']]);
  assert.match(blocks[0].querySelectorAll('li')[0].textContent, /^Document added: mri-report\.pdf · \d+ October 2026$/);
  const stored = blocks[1].querySelectorAll('li');
  assert.equal(stored.length, 61, 'the entries the server sent, and one line for the rest');
  assert.equal(stored[60].textContent, 'and 2 more entries');
  assert.equal(blocks[4].querySelectorAll('li')[0].textContent, 'MR study uploaded — 1 series, 1 frame · 1 October 2026');
  assert.deepEqual(root.textContent.match(PLUMBING) || [], [], 'no kind codes or reason codes in the picker');
  page.default.unmount();
  // the view model: every entry is in a group, the counts add up, and a group of one reads as one
  const vm = page.notOfferedVM(groups, 67);
  assert.equal(vm.total, 67);
  assert.equal(vm.actionable, 1);
  assert.equal(page.notOfferedVM([{ reason: 'not_a_record', count: 12, entries: [] }], 12).groups[0].heading, 'Not records (12)');
  assert.equal(page.notOfferedVM([{ reason: 'not_reviewed', count: 9, entries: [] }], 9).summary, '9 other entries are not offered; you can do something about all of them');
  assert.equal(page.notOfferedVM([{ reason: 'not_reviewed', count: 9, entries: [] }], 9).groups[0].heading, 'AI image reads you have not reviewed (9)');
  assert.equal(page.notOfferedVM([{ reason: 'being_read', count: 1, entries: [] }], 1).summary, '1 other entry is not offered; you can do something about it');
  assert.equal(page.notOfferedVM([], 3).summary, '3 other entries are not offered', 'an older server: the count alone');
  assert.deepEqual(page.notOfferedVM(undefined, 0), { total: 0, actionable: 0, summary: '', groups: [] });
  assert.deepEqual(unreadVM([{ id: 1, reason: 'made_up' }, null, 'x']), []);
});

test('nothing is said of entries that are not offered when there are none', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, fakeCtx({ api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') {
      return { events: [{ id: 3, card: 'visit', kind: 'visit', title: 'Clinic visit', occurred_at: '2026-10-02' }],
        not_offered: 0, none_readable: false, unread: [], groups: [] };
    }
    throw new Error('unexpected api ' + path);
  } }));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(root.querySelector('#sw-not-offered'), null);
  page.default.unmount();
});

test('a day in the picker is the person\'s own day, a bare day stays that day, and a count of one reads as one', () => {
  // 01:30 UTC on 7 November is still the evening of the 6th in New York, and already the 7th in Tokyo
  assert.equal(page.localDay('2026-11-07T01:30:00Z', 'America/New_York'), '6 November 2026');
  assert.equal(page.localDay('2026-11-07T01:30:00+00:00', 'Asia/Tokyo'), '7 November 2026');
  assert.equal(page.localDay('2026-11-06T23:30:00Z', 'Asia/Tokyo'), '7 November 2026');
  assert.equal(page.localDay('2026-11-07', 'America/New_York'), '7 November 2026', 'a bare day is not moved');
  assert.equal(page.localDay('2026-11-07', 'Pacific/Kiritimati'), '7 November 2026');
  assert.equal(page.localDay('', 'UTC'), '');
  assert.equal(page.localDay(null), '');
  assert.equal(page.localDay('not a date', 'UTC'), '', 'the row then shows the stored text as it is');
  // with no zone given it is the browser's own
  const here = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }).formatToParts(new Date('2026-11-07T01:30:00Z'));
  const part = (t) => here.find((x) => x.type === t).value;
  assert.equal(page.localDay('2026-11-07T01:30:00Z'), `${part('day')} ${part('month')} ${part('year')}`);
  // counts
  assert.equal(page.countOf(1, 'record'), '1 record');
  assert.equal(page.countOf(0, 'record'), '0 records');
  assert.equal(page.countOf(2, 'record'), '2 records');
  assert.equal(page.countOf(1, 'entry', 'entries'), '1 entry');
  assert.equal(page.countOf(12000, 'token'), '12,000 tokens');
  assert.equal(page.countOf(undefined, 'claim'), '0 claims');
  assert.equal(page.oneOf('MR study uploaded — 1 series, 1 frames'), 'MR study uploaded — 1 series, 1 frame');
  assert.equal(page.oneOf('Lab report added: 1 results'), 'Lab report added: 1 result');
  assert.equal(page.oneOf('CT study uploaded — 2 series, 11 frames'), 'CT study uploaded — 2 series, 11 frames');
  assert.equal(page.oneOf('21 frames, 0.1 records, 2026-10-1 results'), '21 frames, 0.1 records, 2026-10-1 results');
  assert.equal(page.oneOf('1 studies, 1 entries'), '1 study, 1 entry');
  assert.equal(page.oneOf('Report concordance checked (1 agreements, 1 disagreements)'), 'Report concordance checked (1 agreement, 1 disagreement)');
  assert.equal(page.oneOf('Week 1 results'), 'Week 1 results', 'words the person typed are left alone');
  assert.equal(page.oneOf('Round 1 notes from clinic'), 'Round 1 notes from clinic');
  assert.equal(page.oneOf(undefined), '');
});

test('a review of one record with one claim says so: no "1 records", "1 claims" or "1 comparisons" on the page', async () => {
  const run = runWith({ n_records: 1, n_claims: 1, dropped: { uncited: 1, foreign: 0 },
    records: [{ id: '12', card: 'imaging', kind: 'study', title: 'MR study uploaded — 1 series, 1 frames', occurred_at: '2026-10-01' }],
    content: { records: 1, with_content: 0, chars: 0, title_only: [], exists_only: [{ id: '12', reason: 'no_report' }] } });
  run.roster = [{ role: 'historian', stage: 'done', claims: 1, tokens_in: 5, tokens_out: 5, calls: 1, tokens: 1, reason: '' }];
  const opened = await openWith(run);
  const chips = opened.querySelectorAll('.chip').map((c) => c.textContent);
  assert.ok(chips.includes('1 record'), chips.join(' | '));
  assert.ok(chips.includes('1 claim kept'), chips.join(' | '));
  assert.ok(chips.includes('1 claim dropped for lack of a source'), chips.join(' | '));
  assert.ok(chips.includes('1 claim'), 'the reviewer\'s own count');
  const said = opened.textContent;
  assert.deepEqual(said.match(/\b1 (records|claims|calls|frames|comparisons|pairs|entries)\b/g) || [], []);
  assert.match(opened.querySelector('.sw-title-only').textContent, /MR study uploaded — 1 series, 1 frame \(Imaging\)/);
  page.default.unmount();
  const vm = comparisonVM({ tournament: { status: 'done', pairs: 1, comparisons: 2, order_dependent: 0, no_verdict: 1, same_model: false,
    rows: [{ id: 'D1', explanation: 'a', won: 1, of: 1, rank: 1 }, { id: 'D2', explanation: 'b', won: 0, of: 2, tied: 1, rank: 2 }] } });
  assert.deepEqual(vm.rows.map((r) => r.words), ['won 1 of 1 comparison', 'won 0 of 2 comparisons, 1 tied']);
  assert.equal(vm.lines[1], '0 of 1 pair changed with the order they were shown in and count as ties; 1 of 2 comparisons gave no verdict.');
});

test('a sheet is fetched with the person\'s time zone and handed to the browser as a file', async () => {
  // the download links sent no zone, so the sheet's date was the UTC day
  assert.deepEqual(page.sheetRequest('sr_1', 'html', 'America/New_York'), {
    url: '/api/swarm/runs/sr_1/export?format=html',
    init: { method: 'GET', credentials: 'same-origin', headers: { 'X-BALM-TZ': 'America/New_York' } },
    filename: 'balm-swarm-sr_1.html' });
  assert.deepEqual(page.sheetRequest('sr_1', 'txt', '').init.headers, {}, 'no zone known: none sent');
  assert.equal(page.sheetRequest('sr_1', 'pdf', 'UTC').url, '/api/swarm/runs/sr_1/export?format=txt');
  assert.doesNotMatch(page.sheetRequest('sr_1', 'txt', 'Asia/Tokyo').url, /Tokyo|tz=/, 'the zone is not put in the address');
  const run = runWith({ status: 'released', released_at: '2026-11-08T02:30:00+00:00' });
  const opened = await openWith(run);
  const links = opened.querySelectorAll('a').filter((a) => a.getAttribute('data-sheet'));
  assert.deepEqual(links.map((a) => [a.getAttribute('data-sheet'), a.getAttribute('href'), a.textContent]), [
    ['txt', '/api/swarm/runs/sr_1/export?format=txt', 'Download text sheet'],
    ['html', '/api/swarm/runs/sr_1/export?format=html', 'Download HTML sheet']]);
  const calls = []; const made = []; const revoked = [];
  const before = { fetch: globalThis.fetch, create: URL.createObjectURL, revoke: URL.revokeObjectURL };
  globalThis.fetch = async (url, init) => { calls.push([url, init]); return { ok: true, status: 200, blob: async () => ({ size: 3 }) }; };
  URL.createObjectURL = (blob) => { made.push(blob); return 'blob:synthetic'; };
  URL.revokeObjectURL = (u) => revoked.push(u);
  try {
    let prevented = 0;
    links[1].dispatch('click', { preventDefault: () => { prevented += 1; } });
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(prevented, 1, 'the plain link, which carries no zone, is not followed');
    assert.equal(calls.length, 1);
    assert.equal(calls[0][0], '/api/swarm/runs/sr_1/export?format=html');
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    assert.equal(calls[0][1].headers['X-BALM-TZ'], zone, 'the header every other request of the page carries');
    assert.equal(calls[0][1].credentials, 'same-origin');
    assert.equal(made.length, 1, 'handed to the browser as a file');
    // a refusal is said, and nothing is handed over
    globalThis.fetch = async () => ({ ok: false, status: 409, blob: async () => ({}) });
    assert.equal(await page.default.downloadSheet('sr_1', 'txt'), false);
    assert.equal(made.length, 1);
  } finally {
    globalThis.fetch = before.fetch; URL.createObjectURL = before.create; URL.revokeObjectURL = before.revoke;
    page.default.unmount();
  }
});

test('the run history is a list whose questions wrap, with counts in words and the person\'s own day and time', async () => {
  const long = 'Am I supposed to still be taking my blood thinner? My records seem to say different things about it, and nobody has told me which is right. '.repeat(2);
  const root = document.createElement('div');
  let opened = null;
  await page.default.mount(root, fakeCtx({ api: async (path) => {
    if (path === '/api/swarm/runs') {
      return { runs: [
        { id: 'sr_9', question: long, status: 'held', n_claims: 84, n_dropped: 0, created: '2026-11-10T15:00:00Z' },
        { id: 'sr_8', question: 'Is the synthetic nodule stable?', status: 'released', n_claims: 1, n_dropped: 1, created: '2026-11-07T01:30:00+00:00' },
        { id: 'sr_7', question: '', status: 'failed', created: '2026-11-06' }] };
    }
    if (path === '/api/swarm/records') return { events: [] };
    if (path === '/api/swarm/runs/sr_8') { opened = 'sr_8'; return JSON.parse(JSON.stringify(FIXTURE_RUN)); }
    throw new Error('unexpected api ' + path);
  } }));
  await new Promise((r) => setTimeout(r, 0));
  root.querySelector('#sw-nav-list').click();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const list = root.querySelector('#sw-history');
  assert.equal(list.tagName.toLowerCase(), 'ul');
  assert.equal(root.querySelector('table'), null, 'no table: a table of five columns does not fit a phone');
  const rows = list.querySelectorAll('.sw-history-row');
  assert.deepEqual(rows.map((r) => r.getAttribute('data-run')), ['sr_9', 'sr_8', 'sr_7']);
  const first = rows[0].querySelector('.sw-history-open');
  assert.ok(first.textContent.length <= 160 && first.textContent.endsWith('…'), 'a long question is shortened, and wraps');
  assert.ok(!first.classList.contains('btn'), 'not a button of the kit, which keeps its words on one line');
  assert.deepEqual(rows[1].querySelector('.sw-history-meta').querySelectorAll('span').map((x) => x.textContent).filter((x) => /claim/.test(x)),
    ['1 claim kept', '1 claim dropped']);
  assert.doesNotMatch(rows[0].textContent, /dropped/, 'nothing dropped: nothing said');
  assert.match(rows[0].textContent, /84 claims kept/);
  assert.equal(rows[1].querySelector('.num').textContent, page.localMoment('2026-11-07T01:30:00+00:00'));
  assert.equal(rows[2].querySelector('.sw-history-open').textContent, 'A review');
  assert.equal(rows[2].querySelector('.num').textContent, '6 November 2026');
  rows[1].querySelector('.sw-history-open').click();
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(opened, 'sr_8');
  page.default.unmount();
  assert.equal(page.localMoment('2026-11-07T01:30:00Z', 'America/New_York'), '6 November 2026, 20:30');
  assert.equal(page.localMoment('2026-11-07T01:30:00Z', 'Asia/Tokyo'), '7 November 2026, 10:30');
  assert.equal(page.localMoment('2026-11-07T00:05:00Z', 'UTC'), '7 November 2026, 00:05');
  assert.equal(page.localMoment('2026-11-07', 'America/New_York'), '7 November 2026');
  assert.equal(page.localMoment('', 'UTC'), '');
});

test('a list of claim numbers is put in words by what it points to, on the page as on the sheet', async () => {
  const run = { records: [{ id: '12', card: 'imaging', kind: 'study', title: 'CT chest', occurred_at: '2026-10-01' },
    { id: '13', card: 'visit', kind: 'visit', title: 'Clinic visit', occurred_at: '2026-10-02' },
    { id: '14', card: 'labs', kind: 'report', title: 'Lab report', occurred_at: '2026-10-03' }],
  claims: [{ cites: ['record:12'] }, { cites: ['record:12'] }, { cites: ['record:13'] }, { cites: ['record:14', 'pmid:1'] }, { cites: ['pmid:2'] }, { cites: [] }] };
  const cases = [
    ['Added claims 0,1: no return precautions.', 'Added 2 statements from “CT chest” (1 October 2026): no return precautions.'],
    ['Supported by the scan (claims 0, 1, and 2).', 'Supported by the scan (3 statements from “CT chest” (1 October 2026) and “Clinic visit” (2 October 2026)).'],
    ['Claims 0 and 3 confirm no later labs.', '2 statements from “CT chest” (1 October 2026) and “Lab report” (3 October 2026) confirm no later labs.'],
    ["The integrator's dissent (claim 2) is correct.", "The integrator's dissent (a statement from “Clinic visit” (2 October 2026)) is correct."],
    ['added severity claims 0,2,3 to for and uncertainty claims 4', 'added severity statements from your imaging, visit notes and lab results to for and uncertainty statement from published papers'],
    ['claims 0-3 restate values', '4 statements from your imaging, visit notes and lab results restate values'],
    ["Dissenting from the meds seat's claim [3] that values are missing.", "Dissenting from the meds seat's statement from “Lab report” (3 October 2026) that values are missing."],
    ['claims (0,1,2,3-5) as for', '6 statements from your imaging, visit notes and lab results as for'],
    ['Claim 4 marks worsening.', 'A statement from published papers marks worsening.'],
    ['claims i=0, i=2 are supported', '2 statements from “CT chest” (1 October 2026) and “Clinic visit” (2 October 2026) are supported'],
    ['claims 0/2 argue', '2 statements from “CT chest” (1 October 2026) and “Clinic visit” (2 October 2026) argue'],
    ['Stable. Claims 0,1.', 'Stable. 2 statements from “CT chest” (1 October 2026).'],
    ['Round 2 claim #5 has no source.', 'Round 2 statement has no source.'],
    // numbers that are no claim of this review (it has claims 0 to 5) are not claim numbers, and the verb with a
    // quantity is not a claim: left as written (until 22 November 2026 the first three read 'a statement says', '', 'It holds.')
    ['claim 99 says', 'claim 99 says'], ['(claims 98, 99)', '(claims 98, 99)'], ['It holds (see claims 98 and 99).', 'It holds (see claims 98 and 99).'],
    ['The person claims 2 years of pain.', 'The person claims 2 years of pain.'],
    ['She claims 3.5 mg helped.', 'She claims 3.5 mg helped.'],
    ['She claims 4 cigarettes a day.', 'She claims 4 cigarettes a day.'], ['Claims 2 or 3 beers a night.', 'Claims 2 or 3 beers a night.'],
    ['The claims were checked.', 'The claims were checked.'],
  ];
  for (const [wrote, reads] of cases) assert.equal(plainText(wrote, run), reads, wrote);
  assert.deepEqual(page.claimIndexes('3, 7, and 12'), [3, 7, 12]);
  assert.deepEqual(page.claimIndexes('49-52; 60'), [49, 50, 51, 52, 60]);
  assert.deepEqual(page.claimIndexes('i=0, i=10 & #4'), [0, 10, 4]);
  assert.equal(page.claimWords([0, 1, 1], run), '2 statements from “CT chest” (1 October 2026)');
  assert.equal(page.claimWords([5], run), 'a statement');
  assert.equal(page.claimWords([77], run), '');
  // a title that looks like plumbing is not rewritten inside the words
  const odd = { records: [{ id: '12', card: 'labs', title: 'Q3 panel: follow_up D2', occurred_at: '2026-10-01' }], claims: [{ cites: ['record:12'] }] };
  assert.equal(plainText('See claim 0.', odd), 'See a statement from “Q3 panel: follow_up D2” (1 October 2026).');
  // on an opened review: the table, the issues, the changes of mind and the answer
  const shown = runWith({});
  shown.differential = { rows: [
    { id: 'D1', explanation: 'The nodule is unchanged', standing: 'leading', for: 'both reports give 6 mm (claims 0 and 1); see claims 0-1', for_claims: [0], against: '', against_claims: [], confirm_or_exclude: '', urgency_if_true: 'routine', change: 'updated', added_pass: 0, why: 'Added severity claims 0,1 and gap claims (0,1) to for; claim [0] stands' }],
  changes: [{ pass: 1, row: 'D1', change: 'updated', why: 'Added claims 0,1', fields: ['why'] }] };
  shown.issues = [{ id: 'I1', title: 'Is the size measured?', status: 'resolved', resolution: 'Both reports give 6 mm. Claims 0,1.', positions: [] }];
  shown.minds = [{ seat: 'radiology', was: 'It grew.', now: 'It is unchanged.', because: 'claims i=0, i=1 give the same figure', pass: 1 }];
  shown.synthesis.text = 'Broadly stable (claim 0). Claims 0/1 agree. When to seek care: at your next planned appointment.';
  const opened = await openWith(shown);
  assert.deepEqual(opened.textContent.match(/\b[Cc]laims?\W{1,3}(?:i\s*=\s*)?\d+/g) || [], [], 'no list of claim numbers anywhere on the page');
  assert.match(opened.textContent, /statements? from /);
  page.default.unmount();
});

/* ---------------- no list of claim numbers on the page (the same stored review and the same scan as
 * tests/lanes/swarm/test_swarm_number_lists.py, which reads the two sheets) ---------------- */

const STORED = new URL('../../lanes/swarm/fixtures/stored_run_missing_record.json', import.meta.url);
const storedRun = () => JSON.parse(readFileSync(STORED, 'utf8')).run;
const NUM = '#?\\d{1,3}(?!\\d)';
const ITEM = `${NUM}(?:\\s*[-–]\\s*${NUM})?`;
const BRACKETED = new RegExp(`[\\(\\[]\\s*${ITEM}(?:\\s*(?:,|;|&|and)\\s*(?:and\\s+)?${ITEM})*\\s*[\\)\\]]`, 'g');
const SEPARATED = new RegExp(`(?<![\\w./%#-])${ITEM}(?:\\s*,\\s*(?:and\\s+)?${ITEM})+(?![\\w/%-]|[.:]\\d)`, 'g');
const LONE = new RegExp(`^[\\(\\[]\\s*${ITEM}\\s*[\\)\\]]$`);

function numbersOf(listed) {
  const out = [];
  for (const part of listed.replace(/^[(\[\s]+|[)\]\s]+$/g, '').split(/\s*(?:,|;|&|\band\b)\s*/)) {
    let nums = (part.match(/\d{1,3}/g) || []).map(Number);
    if (nums.length === 2 && /\d\s*[-–]/.test(part) && nums[1] - nums[0] >= 0 && nums[1] - nums[0] <= 60) {
      nums = Array.from({ length: nums[1] - nums[0] + 1 }, (_, k) => nums[0] + k);
    }
    out.push(...nums);
  }
  return out;
}

/** Every list of numbers in `text` that reads as a list of claim numbers: in brackets, two or more numbers set
 * apart by a comma, "and", "&" or ";" (so "(59-61, 66)", and not the one range "(60-120)"), or any number in
 * square brackets; with no brackets, three or more set apart by commas. Each number must be a claim of the review. */
function numberLists(text, nClaims) {
  const found = [];
  for (const m of text.match(BRACKETED) || []) {
    const nums = numbersOf(m);
    if (nums.length && nums.every((n) => n < nClaims) && (m[0] === '[' || (nums.length >= 2 && !LONE.test(m)))) found.push(m);
  }
  for (const m of text.replace(BRACKETED, ' ').match(SEPARATED) || []) {
    const nums = numbersOf(m);
    if (nums.length >= 3 && nums.every((n) => n < nClaims)) found.push(m);
  }
  return found;
}

function asRanges(list) {
  const nums = [...list].sort((a, b) => a - b); const out = [];
  for (let i = 0; i < nums.length;) {
    let j = i;
    while (j + 1 < nums.length && nums[j + 1] === nums[j] + 1) j += 1;
    out.push(j === i ? String(nums[i]) : (j - i > 1 ? `${nums[i]}-${nums[j]}` : `${nums[i]}, ${nums[j]}`));
    i = j + 1;
  }
  return out.join(', ');
}

const LIST_FORMS = [(n) => ` (${n.join(', ')})`, (n) => ` [${n.join(',')}]`, (n) => `; ${asRanges(n)}`, (n) => ` (${asRanges(n)}).`,
  (n) => `. ${n.join(', ')}.`, (n) => ` Claims: ${n.join(', ')}.`];

/** The stored review with its cells, and a few other texts, ending on lists of their own claims in the forms of
 * the real review (the same as with_lists() in the Python test). `run.bareLists`: the lists it now ends on that
 * have no word before them, as they were written. */
function withLists(run) {
  let k = 0;
  const bare = [];
  for (const row of run.differential.rows) {
    for (const side of ['for', 'against']) {
      const listed = (row[`${side}_claims`] || []).filter(Number.isInteger);
      if (listed.length >= 3) {
        const form = LIST_FORMS[k % LIST_FORMS.length](listed);
        row[side] = String(row[side] || '').replace(/[. ]+$/, '') + form;
        if (!form.includes('Claims')) bare.push(form);
        k += 1;
      }
    }
  }
  assert.ok(k >= 6, 'every form is used at least once');
  const listed = run.differential.rows[0].for_claims;
  const some = [...listed.slice(0, 3), listed[listed.length - 1]];
  const more = [` (${some.join(', ')})`, `[${some[0]}, ${some[1]}]`, `(${asRanges(some)})`, `; ${some.join(', ')}.`];
  run.issues[0].resolution = `${run.issues[0].resolution || ''}${more[0]}`;
  run.minds = [...(run.minds || []), { seat: 'labs', was: 'It recovered.', now: 'The records cannot tell.', because: `no later result is on file ${more[1]}`, pass: 1 }];
  run.synthesis.text += ` The last values on file are from discharge ${more[2]}.`;
  run.synthesis.points = [...(run.synthesis.points || []), `No later result is on file${more[3]}`];
  run.bareLists = [...bare, ...more];
  return run;
}

test('the scan finds a list of claim numbers in every form and leaves values alone', () => {
  for (const listed of ['(3, 7, 12)', '[3,7,12]', '(59-61, 66)', '[20]', '[59-61]', '(3 and 7)', '(3; 7)', '(3 & 7)']) {
    assert.deepEqual(numberLists(`It holds ${listed}.`, 76), [listed], listed);
  }
  for (const listed of ['4, 6, 19', '59-61, 66', '4,6,19,20,43,54', '3, 7, and 12']) assert.deepEqual(numberLists(`It holds; ${listed}.`, 76), [listed], listed);
  for (const values of ['eGFR 92 (60-120)', 'pulse (88)', 'BP (112/70)', 'TSH (0.4-4.0)', 'creatinine 2.6, 3.1 and 2.2', '(150-400, H)', '1,002 px',
    'on 2026-07-08, 2026-07-16', '(120, 140, 160)', '3, 7']) assert.deepEqual(numberLists(values, 76), [], values);
  assert.equal(asRanges([59, 60, 61, 66]), '59-61, 66');
});

test('on the page of a stored review a list after the word "claim" is put in words and a list with no word before it stays as written', async () => {
  // Until 22 November 2026 this test required the bare lists to be gone too. A list with no word before it may be
  // values ("ferritin fell: 14, 11, 9" was shown as "3 statements from ..."): it is left as the reviewer wrote it.
  const n = storedRun().claims.length;
  const withTheWord = /\b[Cc]laims?[\s:#(\[]{1,3}(?:i\s*=\s*)?\d+(?!\d*\s+of\b)/g; // "74 cited claims · 1 uncited" and "every claim: 74 of 74 graded" are counts
  // what a check copied from the record is the record's own words and is shown as it is
  const tips = (root) => tooltips(root).filter((tip) => !tip.startsWith('checked against the record:'));
  // the review as it is stored: no list of claim numbers anywhere, the table, the issues, the answer, every fold
  const stored = await openWith(storedRun());
  assert.deepEqual(numberLists(stored.textContent, n), [], 'the stored review');
  assert.deepEqual(stored.textContent.match(withTheWord) || [], []);
  assert.ok(tips(stored).length > 0);
  for (const tip of tips(stored)) assert.deepEqual([numberLists(tip, n), tip.match(withTheWord) || []], [[], []], 'tooltips too');
  page.default.unmount();
  // the same review with lists of its own claims added, in the forms of the fourth real review
  for (const run of [withLists(storedRun()), Object.assign(withLists(storedRun()), { status: 'released', released_at: '2026-11-08T02:30:00+00:00' })]) {
    const raw = JSON.stringify([run.differential, run.issues, run.minds, run.synthesis.text]);
    assert.ok(numberLists(raw, n).length >= 14 && run.bareLists.length >= 9 && (raw.match(withTheWord) || []).length > 0, 'the lists are there');
    const opened = await openWith(run);
    const shown = opened.textContent;
    assert.deepEqual(shown.match(withTheWord) || [], [], `${run.status}: a list that follows the word is put in words`);
    for (const listed of run.bareLists) assert.ok(shown.includes(listed.trim()), `${run.status}: ${listed} is shown as written`);
    page.default.unmount();
  }
});

test('a cell of the table ends on how many statements it rests on and from which records', async () => {
  const run = withLists(storedRun());
  const n = run.claims.length;
  for (const row of run.differential.rows) {
    for (const side of ['for', 'against']) {
      const listed = (row[`${side}_claims`] || []).filter(Number.isInteger);
      const cell = page.tableCell(row, side, run);
      // the sentence keeps a list that has no word before it; what the cell rests on never holds one
      assert.deepEqual(run.bareLists.filter((b) => String(row[side] || '').endsWith(b)), run.bareLists.filter((b) => cell.text.endsWith(b)));
      assert.doesNotMatch(cell.text, /\b[Cc]laims?[\s:#(\[]{1,3}\d/);
      assert.deepEqual(numberLists(cell.rests, n), []);
      if (!listed.length) { assert.equal(cell.rests, ''); continue; }
      if (cell.rests) {
        const counted = [...cell.rests.matchAll(/(?:^|, | and )(\d+) (?:statements? )?from /g)].map((m) => Number(m[1]));
        assert.equal(counted.reduce((a, b) => a + b, 0), listed.length, cell.rests);
      } else assert.match(cell.text, /statement|“/);
    }
  }
  const first = page.tableCell(run.differential.rows[0], 'for', run);
  assert.equal(first.rests, '11 statements from “Lab results added by hand: 3 results” (8 July 2026), 6 from “Synthetic Family Practice: Review after hospital” (16 July 2026) and 6 from 2 other records');
  // on the page: the sentence, and under it what it rests on
  const opened = await openWith(run);
  const cells = opened.querySelectorAll('td').filter((td) => td.getAttribute('data-side') === 'for');
  assert.equal(cells[0].querySelector('.sw-rests').textContent, first.rests);
  assert.ok(cells[0].textContent.startsWith(first.text));
  page.default.unmount();
  // a cell whose sentence names its record ends on its sentence; an AI read the person reviewed is named as one
  const lone = { ...run, claims: [{ cites: ['record:14'] }, { cites: ['record:14'] }] };
  assert.deepEqual(page.tableCell({ for: 'Record 14 gives the discharge values (0, 1).', for_claims: [0, 1] }, 'for', lone),
    { text: 'the record “Synthetic General Hospital: Discharge summary” of 8 July 2026 gives the discharge values (0, 1).', rests: '' });
  // a list after the word, in a cell, is taken out: the cell ends on what its claims rest on
  assert.deepEqual(page.tableCell({ for: 'The discharge values are on file (claims 0 and 1).', for_claims: [0, 1] }, 'for', lone),
    { text: 'The discharge values are on file.', rests: '2 statements from “Synthetic General Hospital: Discharge summary” (8 July 2026)' });
  assert.deepEqual(page.tableCell({ against: 'nothing', against_claims: [] }, 'against', lone), { text: 'nothing', rests: '' });
  assert.equal(page.claimSources([0, 1], { ...lone, content: { reviewed_reads: [{ id: '14' }] } }),
    '2 statements from the AI read of “Synthetic General Hospital: Discharge summary” (8 July 2026)');
  assert.equal(page.claimSources([0], lone), '1 statement from “Synthetic General Hospital: Discharge summary” (8 July 2026)');
  assert.equal(page.claimSources([99], lone), '');
});

test('numbers that are values, ranges or doses are left as written, and this review\'s records are named', () => {
  const run = storedRun();
  for (const same of ['Creatinine 2.6 on admission, eGFR 92 (60-120) in February.', 'Pulse (88) and blood pressure (112/70).', 'Potassium 4.1 (3.5-5.1).',
    'Ibuprofen 200, 400 or 600 mg.', 'Reviewed on days 1, 3, 5 of the admission.', 'MCV 71, 74, 76 fl.', 'Values of 5, 10, 20 were recorded.',
    '(1) repeat the test; (2) ask for the result.', 'Haemoglobin (12-16) was not measured.', 'The last values are from discharge (0-3).',
    'records 3 and 4 of the clinic', '12,345 characters', 'won 2 of 2 comparisons']) assert.equal(plainText(same, run), same, same);
  assert.equal(plainText('Records 13 and 15 are the only lab records.', run),
    'Records “Lab results added by hand: 3 results” (3 February 2026) and “Lab results added by hand: 3 results” (8 July 2026) are the only lab records.');
  assert.equal(plainText('None of the four records (13, 14, 15, 16) gives it.', run),
    'None of the four records (“Lab results added by hand: 3 results” (3 February 2026), “Synthetic General Hospital: Discharge summary” (8 July 2026), “Lab results added by hand: 3 results” (8 July 2026) and “Synthetic Family Practice: Review after hospital” (16 July 2026)) gives it.');
});

test('an entry that exists with no reading is offered with a note and named as not read, never as refused', async () => {
  const root = document.createElement('div');
  await page.default.mount(root, fakeCtx({ api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/records') {
      return { events: [{ id: 5, card: 'imaging', kind: 'study', title: 'MR study uploaded', occurred_at: '2026-09-20', note: 'not_reviewed' },
        { id: 6, card: 'records', kind: 'document', title: 'Document added: old.doc', occurred_at: '2026-09-21', note: 'could_not_read' },
        { id: 7, card: 'visit', kind: 'visit', title: 'Clinic visit', occurred_at: '2026-09-22' }], not_offered: 0, none_readable: false, unread: [] };
    }
    throw new Error('unexpected api ' + path);
  } }));
  await new Promise((r) => setTimeout(r, 0));
  const rows = root.querySelectorAll('.sw-pick-row');
  assert.equal(rows.length, 3, 'all three are offered');
  assert.equal(rows[0].querySelector('.sw-pick-note').textContent,
    ' — done, but no reading on file: review its AI read in Imaging, or add the radiologist\'s report there as a note, to have it read');
  assert.equal(rows[1].querySelector('.sw-pick-note').textContent,
    ' — stored, but it could not be read: store it again in Records as a PDF, a picture or plain text');
  assert.equal(page.noteText('no_report'), 'done, but no reading on file: add the radiologist\'s report as a note in Imaging to have it read');
  assert.equal(page.noteText('no_text'), 'stored, but no text was found in it: if it is a scan or a photo, read it again in Records with its pictures');
  assert.equal(page.noteText('made_up'), '');
  assert.equal(page.noteText(undefined), '');
  assert.equal(rows[2].querySelector('.sw-pick-note'), null);
  assert.doesNotMatch(rows[2].textContent, / — /);
  assert.equal(root.querySelector('#sw-not-offered'), null);
  page.default.unmount();
  // on the run: named near the top as not read, with the same words
  const run = runWith({ records: FIVE_RECORDS, n_records: 5,
    content: { records: 5, with_content: 3, chars: 900, title_only: [], exists_only: [{ id: '12', reason: 'not_reviewed' }, { id: '14', reason: 'made_up' }] } });
  assert.deepEqual(page.titleOnlyVM(run).map((r) => [r.id, r.why, r.exists]), [['12', 'done, but no reading on file', true]]);
  assert.equal(page.titleOnlyNotice(run), '1 of the 5 entries you chose was not read; this answer does not rest on what it shows.');
  const opened = await openWith(run);
  assert.match(opened.querySelector('.sw-title-only').textContent, /MRI knee right \(Imaging\) — done, but no reading on file/);
  page.default.unmount();
});
