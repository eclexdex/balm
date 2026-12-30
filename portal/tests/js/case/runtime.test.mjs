/* The case that moves itself (2026-11-10): the page on a reply that carries
 * the server's runtime. Synthetic data only. Run: node --test tests/js/case/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/case/page.js')).default;
const M = await import('../../../static/lanes/case/model.js');

const CASE = {
  id: 'c1', title: 'Raised sugar and a cough', condition: 'prediabetes',
  status: 'active', halt_reason: '', created: '2026-11-01T10:00:00+00:00',
  updated: '2026-11-09T09:00:00+00:00',
};
const STORED = Array.from({ length: 9 }, (_, i) => ({
  n: i + 1, state: i === 5 ? 'done' : 'todo', note: '', updated: '2026-11-07T09:00:00+00:00',
  manual: i === 5,
}));
const HOSTILE = '<script>alert("SYNTHETIC")</script>';

function step(n, status, extra = {}) {
  const spec = M.STEPS[n - 1];
  const balm = { status: extra.balmStatus || status, needs: extra.needs || [], evidence: extra.evidence || [],
    stale: extra.stale || [] };
  return {
    n, key: spec.key, title: spec.title, short: spec.short, status, by: extra.by || 'balm',
    marked: extra.marked || null, waiting_on_you: false,
    needs: extra.by === 'you' && status === 'done' ? [] : balm.needs, evidence: balm.evidence,
    stale: extra.by === 'you' ? [] : balm.stale, balm, note: '', updated: null,
    where: extra.where || [],
  };
}

const ADD = { id: 'add_records-aaaa', kind: 'add_records', step: 1, ready: true, consents: [],
  title: '3 new records since this case was last reviewed: add them to the case?',
  body: 'Metabolic Panel (November 8, 2026). Adding them marks the plan, the review and the sheet as out of date; nothing is re-run until you say so.',
  action: { type: 'add_records', refs: ['labs:r_new1', 'labs:r_new2', 'labs:r_new3'] }, steps: [1, 2, 3, 4, 5, 7, 8] };
const REVIEW = { id: 'start_review-bbbb', kind: 'start_review', step: 7, ready: true,
  consents: [{ scope: 'swarm', name: 'Run a Swarm review of my records', allowed: true },
    { scope: 'ai_processing', name: 'Let the built-in AI help read my records', allowed: true }],
  title: 'Re-run the review with the records as they are now?',
  body: '3 records in this case were not part of the review.',
  action: { type: 'start_review', question: 'Is my sugar going up?', records: ['41', '42'], left_out: [], over: 0 },
  steps: [7] };
const SHEET_OFFER = { id: 'refresh_sheet-cccc', kind: 'refresh_sheet', step: 8, ready: true, consents: [],
  title: 'The sheet is out of date: refresh it?', body: '3 records were added to the case.',
  action: { type: 'refresh_sheet', from: 's2' }, steps: [8] };

function runtime(over = {}) {
  const steps = [
    step(1, 'in_progress', {
      needs: [{ text: '3 new records from this case\'s period are not in the case yet: Metabolic Panel (November 8, 2026).', action: 'add_records' },
        { text: `Looks missing: Visit note ${HOSTILE} (Synthetic Clinic). Ask for it, or set it aside, in Advocacy.`, href: '/app/advocacy', label: 'Open Advocacy' }],
      evidence: [{ text: '2 records linked, dated June 2, 2026 to September 8, 2026.' }],
      stale: ['3 new records from this case\'s period are not in the case yet.'],
      where: [{ label: 'Labs', href: '/app/labs' }, { label: 'Advocacy', href: '/app/advocacy' }],
    }),
    step(2, 'done', { evidence: [{ text: 'You approved reading 2 records on November 2, 2026 for: “Is my sugar going up?”.' }] }),
    step(3, 'done', { evidence: [{ text: '2 of 2 linked records are read.' }], where: [{ label: 'Labs', href: '/app/labs' }] }),
    step(4, 'in_progress', { needs: [{ text: '1 lab value needs your check: Glucose 112 mg/dL (Metabolic Panel (September 8, 2026)).', href: '/app/labs', label: 'Open Labs' }],
      where: [{ label: 'Labs', href: '/app/labs' }] }),
    step(5, 'done', { evidence: [{ text: 'The trend analysis in Insights is up to date.' }] }),
    step(6, 'done', { by: 'you', marked: 'done', balmStatus: 'not_started',
      needs: [{ text: 'Look up what studies say in the Library, then link what you saved to this case.', href: '/app/library', label: 'Open Library' }] }),
    step(7, 'in_progress', { needs: [{ text: 'Run the review again with the records as they are now.', action: 'start_review' }],
      stale: ['A lab value in Metabolic Panel (September 8, 2026) was confirmed or corrected after the review.'] }),
    step(8, 'in_progress', { needs: [{ text: 'Refresh the sheet so it shows the case as it is now.', action: 'refresh_sheet' }],
      stale: ['1 record changed (a value checked, a read looked at, an entry edited): Metabolic Panel (September 8, 2026).'] }),
    step(9, 'in_progress', { needs: [{ text: 'Since the sheet you released on November 3, 2026: something changed.' }] }),
  ];
  return {
    question: 'Is my sugar going up?', question_set: true, period: { from: '2026-06-02', set_by: 'balm' },
    steps, current_step: 1,
    standing: { headline: 'Something changed in this case.', done: 4,
      detail: '4 of 9 steps are done. Now at step 1: Add your records. New since your last sheet: step 1; step 7; step 8 need another look.' },
    next: { step: 1, text: steps[0].needs[0].text, offer: ADD.id, href: null, label: null, action: 'add_records' },
    offers: [ADD, REVIEW, SHEET_OFFER],
    changes: [{ text: 'New in BALM, not in this case yet: Metabolic Panel (November 8, 2026).', at: '2026-11-08T12:00:00+00:00', steps: [1] },
      { text: 'A lab value in Metabolic Panel (September 8, 2026) was confirmed or corrected after the review.', at: '', steps: [7] }],
    records: {
      linked: [{ ref: 'labs:r1', kind: 'labs', ref_id: 'r1', label: 'Metabolic Panel', date: '2026-09-08', found: true, href: '/app/labs', kind_words: 'Lab results' }],
      new: [{ ref: 'labs:r_new1', kind: 'labs', ref_id: 'r_new1', label: 'Metabolic Panel', date: '2026-11-08', href: '/app/labs', kind_words: 'Lab results' }],
      others: [{ ref: 'visit:v9', kind: 'visit', ref_id: 'v9', label: 'Visit: Synthetic Clinic', date: '2026-01-05', href: '/app/visit', kind_words: 'Visit' }],
    },
    cards: { labs: 'ok', imaging: 'unavailable' },
    ...over,
  };
}

function line(id, section, text, origin, extra = {}) {
  return { id, section, text, date: extra.date || '', origin, status: extra.status || '',
    sources: extra.sources || [{ ref: 'labs:r1', label: 'Metabolic Panel (September 8, 2026)', href: '/app/labs' }], ...extra };
}

function written(over = {}) {
  return {
    id: 's2', case_id: 'c1', version: 2, released_at: null, created: '2026-11-09T08:00:00+00:00',
    payload: {
      schema: 2, title: CASE.title, case_id: 'c1', status: 'active', generated_ts: '2026-11-09T08:00:00+00:00',
      question: 'Is my sugar going up?',
      lines: [
        line('q1', 'question', 'Is my sugar going up?', 'you', { sources: [{ ref: 'case:c1', label: 'this case' }] }),
        line('h1', 'happened', 'Lab results: Metabolic Panel. 2 results, 1 marked outside its range.', 'record', { date: '2026-09-08' }),
        line('r1', 'results', 'Glucose 112 mg/dL, high. Usual range 70-99.', 'record',
          { date: '2026-09-08', tightened: true, original: 'Glucose 112 mg/dL (high; usual range 70-99).' }),
        line('r2', 'results', 'My sugar was a bit high in September.', 'record',
          { edited: true, original: 'Glucose 104 mg/dL (high; usual range 70-99).', record_changed: true }),
        line('v1', 'review', 'Not resolved — AI draft. The glucose value rose between the two results.', 'ai',
          { status: 'AI draft that you released on November 3, 2026', sources: [{ ref: 'swarm:run9', label: 'Swarm review released November 3, 2026' }] }),
        line('m1', 'missing', 'Visit note (Synthetic Clinic): not asked for yet.', 'record',
          { sources: [{ ref: 'advocacy:visit_note:abcdef12', label: 'Advocacy' }] }),
        line('x1', 'medicines', 'Old medicine line.', 'record', { removed: true }),
      ],
      section_notes: { medicines: 'No current medicine is listed in Medications.' },
      questions: ['Is my sugar going up?', 'Which original document should the clinician review?'],
      question_origins: ['you', 'ai'],
      next_steps: ['Book a follow-up in two weeks.'],
      suggested_questions: [{ text: 'Should the test be repeated?', origin: 'ai', from: 'the AI review you released' }],
      reading_grade: 5.2,
      counts: { lines: 6, records: 4, yours: 1, ai: 1, sources: 4, removed: 1, edited: 1, tightened: 1 },
      not_medical_advice: 'This sheet is not medical advice.',
      ...(over.payload || {}),
    },
    ...over.sheet,
  };
}

function detail(over = {}) {
  return {
    case: over.c || CASE, steps: STORED, notes: [],
    links: [{ id: 'l1', case_id: 'c1', step_n: 1, kind: 'labs', ref_id: 'r1', label: 'Metabolic Panel', created: '2026-11-02T10:00:00+00:00' }],
    sheet: over.sheet === undefined ? written() : over.sheet,
    current_step: 1,
    runtime: over.runtime === undefined ? runtime() : over.runtime,
    state: { question: 'Is my sugar going up?', period_from: '', ignored: 0 },
    history: over.history || [
      { id: 'e2', kind: 'sheet_built', created: '2026-11-09T08:00:00+00:00', text: 'Sheet version 2 was written from the case.', steps: [8], detail: ['1 record was added to the case: Metabolic Panel (September 8, 2026).'] },
      { id: 'e1', kind: 'plan_approved', created: '2026-11-02T10:05:00+00:00', text: 'You approved the reading plan: 2 records for “Is my sugar going up?”.', steps: [2], detail: [] },
    ],
  };
}

async function open(det, replies = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/case/cases' && !opts.method) return { cases: [det.case] };
    if (path === `/api/case/cases/${det.case.id}` && !opts.method) return det;
    for (const [frag, reply] of Object.entries(replies)) {
      if (path.includes(frag)) {
        if (reply instanceof Error) throw reply;
        return typeof reply === 'function' ? reply(opts) : reply;
      }
    }
    if (opts.method) return {};
    throw new Error('unexpected ' + path);
  };
  const target = new StubNode('div');
  await page.mount(target, { api });
  await new Promise((r) => setTimeout(r, 10));
  target.querySelectorAll('.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  return { target, calls };
}
const q = (root, sel) => root.querySelector(sel);
const qa = (root, sel) => root.querySelectorAll(sel);
const btn = (root, text) => qa(root, 'button').find((b) => b.textContent === text);
const settle = () => new Promise((r) => setTimeout(r, 30));
const writes = (calls) => calls.filter((c) => c.opts.method);

/* ---------------------------------------------------------------- model */
test('stepView reads the runtime, and falls back to the person\'s marks without one', () => {
  const d = detail();
  const one = M.stepView(d, 1);
  assert.equal(one.status, 'in_progress');
  assert.equal(one.by, 'balm');
  assert.equal(one.checked, true);
  assert.equal(M.railClassOf(one), 'needs', 'a step that changed after it was done wants another look');
  assert.equal(M.stepLine(one), 'needs another look');
  const four = M.stepView(d, 4);
  assert.equal(M.railClassOf(four), 'running');
  assert.equal(M.stepLine(four), 'in progress · 1 thing left');
  const six = M.stepView(d, 6);
  assert.equal(six.by, 'you');
  assert.equal(M.stepLine(six), 'done · marked by you');
  assert.equal(M.railClassOf(six), 'done');
  assert.equal(M.segClassOf(M.stepView(d, 2), false), 'done');
  assert.equal(M.segClassOf(one, true), 'cur');
  assert.equal(M.segClassOf(four, false), 'run');
  assert.equal(M.currentStep(d), 1);
  const old = { steps: [{ n: 1, state: 'done' }, { n: 2, state: 'needs' }] };
  assert.equal(M.stepView(old, 1).checked, false);
  assert.equal(M.stepView(old, 1).status, 'done');
  assert.equal(M.railClassOf(M.stepView(old, 2)), 'needs');
  assert.equal(M.stepLine(M.stepView(old, 2)), 'needs a person');
  assert.equal(M.stepLine(M.stepView(old, 3)), 'not started');
  assert.equal(M.currentStep(old), 2);
  assert.deepEqual(M.stepView(old, 6).where, [{ label: 'Library', href: '/app/library' }]);
});

test('sheet line labels say whose words a line is', () => {
  assert.equal(M.originWords({ origin: 'you' }), 'your own words');
  assert.equal(M.originWords({ origin: 'record' }), 'from your records');
  assert.equal(M.originWords({ origin: 'ai' }), 'drafted by AI');
  assert.equal(M.originWords({ origin: 'record', tightened: true }), 'from your records, wording shortened by AI');
  assert.equal(M.originWords({ origin: 'record', edited: true }), 'edited by you');
  assert.equal(M.sheetFootLine2({ counts: { lines: 9, records: 2, yours: 7, ai: 0, sources: 4 }, reading_grade: 5.7 }),
    '9 lines: 2 from your records, 7 in your own words, 0 drafted by AI · 4 sources · reading level: grade 5.7 (estimate)');
  assert.equal(M.sheetFootLine2(null),
    '0 lines: 0 from your records, 0 in your own words, 0 drafted by AI · 0 sources · reading level: not enough text yet');
  assert.match(M.degradeMessage({ code: 'ai_timeout', status: 503 }), /took too long.*Nothing was changed/);
  assert.match(M.degradeMessage({ code: 'ai_unavailable', status: 503 }), /could not be reached.*Nothing was changed/);
  assert.equal(M.linkKindLabel('records'), 'Records document or entry');
  assert.equal(M.linkKindLabel('visit'), 'Visit');
});

/* ----------------------------------------------------------------- page */
test('the case page leads with where the case stands and the one next thing', async () => {
  const { target, calls } = await open(detail());
  assert.equal(writes(calls).length, 0, 'opening a case writes nothing');
  const status = q(target, '.case-status');
  const first = status.childNodes[0];
  assert.equal(first.textContent, 'Something changed in this case.');
  assert.match(status.textContent, /4 of 9 steps are done/);
  const next = q(target, '.case-next');
  assert.match(next.textContent, /The next thing to do/);
  assert.match(next.textContent, /3 new records/);
  assert.match(q(target, '.case-how').textContent, /moves the steps for you/);
  assert.match(q(target, '.case-how').textContent, /mark any step yourself/);
  // the standing panel comes before the steps
  const order = target.querySelector('.lane-case').childNodes.map((n) => n.getAttribute && n.getAttribute('class'));
  assert.ok(order.findIndex((c) => /case-status/.test(c || '')) < order.findIndex((c) => /case-grid/.test(c || '')));
});

test('an offer happens only when the person presses it', async () => {
  const { target, calls } = await open(detail());
  const go = q(target, '.case-next .case-offer-go');
  assert.equal(go.textContent, 'Add to this case');
  go.dispatch('click');
  await settle();
  const w = writes(calls);
  assert.equal(w.length, 1);
  assert.equal(w[0].path, '/api/case/cases/c1/records');
  assert.deepEqual(w[0].opts.body, { add: ['labs:r_new1', 'labs:r_new2', 'labs:r_new3'] });
});

test('"Not part of this case" sets the new records aside instead of adding them', async () => {
  const { target, calls } = await open(detail());
  q(target, '.case-next .case-offer-no').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).map((c) => [c.path, c.opts.body]),
    [['/api/case/cases/c1/records', { set_aside: ['labs:r_new1', 'labs:r_new2', 'labs:r_new3'] }]]);
});

test('what changed is listed with the steps it affects, and only those are offered a re-run', async () => {
  const { target } = await open(detail());
  const panel = q(target, '.case-changes');
  assert.match(panel.textContent, /New since this case was last brought up to date/);
  assert.match(panel.textContent, /Affects step 1\./);
  assert.match(panel.textContent, /Affects step 7\./);
  assert.match(panel.textContent, /Nothing is re-run until you say so/);
  const kinds = qa(panel, '.case-offer').map((n) => n.getAttribute('data-kind'));
  assert.deepEqual(kinds, ['start_review', 'refresh_sheet'], 'the next thing is not repeated here');
});

test('a review is started through the Swarm card, then recorded on the case', async () => {
  const { target, calls } = await open(detail(), { '/api/swarm/runs': { run_id: 'run77', status: 'running' } });
  const box = qa(target, '.case-offer').find((n) => n.getAttribute('data-kind') === 'start_review');
  box.querySelector('.case-offer-go').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).map((c) => [c.path, c.opts.body]), [
    ['/api/swarm/runs', { question: 'Is my sugar going up?', records: ['41', '42'] }],
    ['/api/case/cases/c1/reviews', { run_id: 'run77' }],
  ]);
});

test('an offer that needs a consent the person has not given cannot be pressed, and says which', async () => {
  const blocked = { ...REVIEW, ready: false, consents: [{ scope: 'swarm', name: 'Run a Swarm review of my records', allowed: false },
    { scope: 'ai_processing', name: 'Let the built-in AI help read my records', allowed: true }] };
  const { target, calls } = await open(detail({ runtime: runtime({ offers: [ADD, blocked, SHEET_OFFER] }) }));
  const box = qa(target, '.case-offer').find((n) => n.getAttribute('data-kind') === 'start_review');
  const go = box.querySelector('.case-offer-go');
  assert.ok(go.hasAttribute('disabled'));
  assert.match(box.textContent, /needs your OK first/);
  assert.match(box.textContent, /“Run a Swarm review of my records”/);
  assert.doesNotMatch(box.textContent, /Let the built-in AI/, 'only the missing consent is named');
  assert.match(box.textContent, /BALM starts nothing without it/);
  assert.equal(writes(calls).length, 0);
});

test('a failed review start is explained beside the offer and nothing is recorded on the case', async () => {
  const refuse = Object.assign(new Error('swarm'), { code: 'consent_required', status: 409, message: 'swarm' });
  const { target, calls } = await open(detail(), { '/api/swarm/runs': refuse });
  qa(target, '.case-offer').find((n) => n.getAttribute('data-kind') === 'start_review')
    .querySelector('.case-offer-go').dispatch('click');
  await settle();
  assert.equal(writes(calls).some((c) => c.path.includes('/reviews')), false);
  const err = q(target, '.case-action-err');
  assert.equal(err.getAttribute('data-where'), 'offer');
  assert.match(err.textContent, /Run a Swarm review of my records/);
});

test('the nine steps read as a living checklist with evidence, needs and links', async () => {
  const { target } = await open(detail());
  const rail = qa(target, '.case-rail li');
  assert.equal(rail.length, 9);
  assert.deepEqual(rail.map((li) => li.getAttribute('class')),
    ['needs', 'done', 'done', 'running', 'done', 'done', 'needs', 'needs', 'running']);
  assert.match(rail[5].textContent, /done · marked by you/);
  assert.match(rail[3].textContent, /in progress · 1 thing left/);
  const panel = q(target, '.case-step');
  assert.match(panel.textContent, /Step 1/);
  assert.match(panel.textContent, /Changed since this step was done/);
  assert.match(panel.textContent, /Still needed/);
  assert.match(panel.textContent, /What BALM found/);
  assert.match(panel.textContent, /2 records linked, dated June 2, 2026 to September 8, 2026/);
  const need = q(panel, '.case-needs').querySelectorAll('a')[0];
  assert.equal(need.getAttribute('href'), '/app/advocacy');
  assert.equal(need.getAttribute('data-nav'), '1');
  // text that came from a record stays text
  assert.ok(panel.textContent.includes(HOSTILE));
  assert.equal(qa(target, 'script').length, 0);
  const where = q(panel, '.case-where').querySelectorAll('a').map((a) => a.getAttribute('href'));
  assert.deepEqual(where, ['/app/labs', '/app/advocacy']);
  assert.match(panel.textContent, /checked against your cards just now/);
});

test('a step the person marked is shown as theirs, with what BALM itself sees, and can be handed back', async () => {
  const { target, calls } = await open(detail());
  qa(target, '.case-rail li')[5].querySelector('button').dispatch('click');
  await settle();
  const panel = q(target, '.case-step');
  assert.match(panel.textContent, /You marked this step as done yourself/);
  assert.match(panel.textContent, /BALM itself sees it as not started/);
  assert.match(q(panel, '.badge').textContent, /done · marked by you/);
  q(panel, '.case-step-auto').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).map((c) => [c.path, c.opts.body]), [['/api/case/cases/c1/steps/6/auto', {}]]);
});

test('marking a step by hand says it is the person\'s mark; saving a note does not', async () => {
  const { target, calls } = await open(detail());
  qa(target, '.case-rail li')[3].querySelector('button').dispatch('click');
  await settle();
  btn(target, 'Mark done myself').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).at(-1).opts.body, { state: 'done', note: '', manual: true });
  qa(target, '.case-rail li')[3].querySelector('button').dispatch('click');
  await settle();
  const note = q(target, '.case-stepnote');
  note.value = 'Checked with the clinic';
  note.dispatch('input', {});
  q(target, '.case-stepnote-save').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).at(-1).opts.body, { state: 'todo', note: 'Checked with the clinic' });
});

test('records in the case: linked, new and others, each added or set aside one at a time', async () => {
  const { target, calls } = await open(detail());
  const panel = q(target, '.case-records');
  assert.match(panel.textContent, /Records in this case \(1\)/);
  assert.match(panel.textContent, /The question: Is my sugar going up\?/);
  assert.match(panel.textContent, /worked out from its records/);
  assert.match(panel.textContent, /New since you last looked \(1\)/);
  assert.match(panel.textContent, /Other records in BALM \(1\)/);
  assert.match(q(panel, '.case-cards-note').textContent, /could not read this card just now: imaging/);
  q(panel, '.case-rec-others').querySelector('.case-rec-add').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).at(-1).opts.body, { add: ['visit:v9'] });
  q(target, '.case-rec-new').querySelector('.case-rec-no').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).at(-1).opts.body, { set_aside: ['labs:r_new1'] });
});

test('the question and the first day of the case can be changed', async () => {
  const { target, calls } = await open(detail());
  q(target, '.case-question-edit').dispatch('click');
  await settle();
  const box = q(target, '.case-question-input');
  assert.equal(box.value, 'Is my sugar going up?');
  box.value = 'Is my sugar still going up?';
  box.dispatch('input', {});
  const day = q(target, '.case-period-input');
  day.value = '2026-05-01';
  day.dispatch('input', {});
  btn(target, 'Save').dispatch('click');
  await settle();
  const w = writes(calls).at(-1);
  assert.equal(w.path, '/api/case/cases/c1');
  assert.equal(w.opts.method, 'PATCH');
  assert.deepEqual(w.opts.body, { question: 'Is my sugar still going up?', period_from: '2026-05-01' });
});

test('the sheet BALM wrote: every line says whose words it is and cites its source', async () => {
  const { target } = await open(detail());
  const art = qa(target, '.case-sheet-art').find((a) => !a.hasAttribute('data-preview'));
  assert.ok(art.getAttribute('class').includes('case-sheet-written'));
  const text = art.textContent;
  for (const title of ['The question', 'What happened', 'Current medicines', 'Key results and images',
    'What the AI review concluded', 'What is still missing', 'Questions to ask', 'What to do next']) {
    assert.ok(text.includes(title), title);
  }
  assert.ok(!text.includes('In your own words'), 'an empty optional section is left out');
  assert.match(text, /Your own words are things you wrote/);
  assert.match(text, /Drafted by AI was written by a model and is not a clinician’s finding/);
  const byId = Object.fromEntries(qa(art, '.case-line').map((li) => [li.getAttribute('data-line'), li]));
  assert.match(byId.h1.textContent, /from your records · source: Metabolic Panel \(September 8, 2026\)/);
  assert.match(byId.r1.textContent, /from your records, wording shortened by AI/);
  assert.match(byId.r2.textContent, /edited by you/);
  assert.match(byId.r2.textContent, /The record this line came from has changed since you edited it/);
  assert.match(byId.v1.textContent, /drafted by AI · AI draft that you released on November 3, 2026/);
  assert.match(byId.q1.textContent, /your own words/);
  // record ids stay one hover away, never in the printed words
  assert.ok(!text.includes('labs:r1') && !text.includes('swarm:run9'));
  assert.equal(byId.h1.querySelector('.case-cite').getAttribute('title'), 'labs:r1');
  assert.match(text, /No current medicine is listed in Medications/);
  assert.match(text, /suggested by the AI review; you chose to ask it/);
  assert.match(text, /6 lines: 4 from your records, 1 in your own words, 1 drafted by AI · 4 sources · reading level: grade 5.2/);
  assert.ok(!byId.x1, 'a line taken off is not among the printed lines');
  assert.match(q(art, '.case-removed').textContent, /Taken off this sheet by you \(1\)/);
  assert.match(q(target, '.case-sheet-stale').textContent, /The case has changed since this sheet was written/);
});

test('a sheet source that has a place in another card is a link to it; anything else stays plain words', async () => {
  const sheet = written({ payload: { lines: [
    line('h1', 'happened', 'Lab results: Metabolic Panel.', 'record', { date: '2026-09-08',
      sources: [{ ref: 'labs:r1', label: 'Metabolic Panel (September 8, 2026)', href: '/app/labs#open=report:r1' },
        { ref: 'visit:v9', label: 'Visit: Synthetic Clinic (September 8, 2026)', href: '/app/visit#open=visit:v9' }] }),
    line('m1', 'medicines', 'Synthetic medicine: 10 mg.', 'record',
      { sources: [{ ref: 'meds:m1', label: 'Medications list', href: '/app/meds' }] }),
    line('q1', 'question', 'Is my sugar going up?', 'you', { sources: [{ ref: 'case:c1', label: 'this case', href: '' }] }),
    line('z1', 'results', 'A line with an address that is not a card page.', 'record',
      { sources: [{ ref: 'labs:r2', label: 'Outside page', href: 'https://example.invalid/app/labs#open=report:r2' },
        { ref: 'labs:r3', label: 'Script', href: 'javascript:alert(1)' }] }),
  ] } });
  const { target } = await open(detail({ sheet }));
  const art = qa(target, '.case-sheet-art').find((a) => !a.hasAttribute('data-preview'));
  const byId = Object.fromEntries(qa(art, '.case-line').map((li) => [li.getAttribute('data-line'), li]));
  const links = (id) => qa(byId[id], '.case-cite a').map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('data-nav')]);
  assert.deepEqual(links('h1'), [
    ['Metabolic Panel (September 8, 2026)', '/app/labs#open=report:r1', '1'],
    ['Visit: Synthetic Clinic (September 8, 2026)', '/app/visit#open=visit:v9', '1']]);
  assert.deepEqual(links('m1'), [['Medications list', '/app/meds', '1']]);
  assert.deepEqual(links('q1'), [], 'a source with no place of its own is not a link');
  assert.deepEqual(links('z1'), [], 'only this app’s card pages become links');
  // the printed words are the same as before
  assert.match(byId.h1.textContent,
    /\(from your records · source: Metabolic Panel \(September 8, 2026\); Visit: Synthetic Clinic \(September 8, 2026\)\)/);
  assert.match(byId.q1.textContent, /\(your own words · source: this case\)/);
  assert.match(byId.z1.textContent, /source: Outside page; Script\)/);
});

test('any line of a draft can be rewritten, taken off, or put back', async () => {
  const { target, calls } = await open(detail());
  const art = () => qa(target, '.case-sheet-art').find((a) => !a.hasAttribute('data-preview'));
  const li = (id) => qa(art(), '.case-line').find((n) => n.getAttribute('data-line') === id);
  // the sheet reads as a page first: the per-line tools show on request
  assert.equal(qa(target, '.case-line-tools').length, 0);
  const toggle = q(target, '.case-lines-toggle');
  assert.equal(toggle.textContent, 'Change or take off lines');
  assert.equal(toggle.getAttribute('aria-pressed'), 'false');
  toggle.dispatch('click');
  await settle();
  assert.equal(q(target, '.case-lines-toggle').getAttribute('aria-pressed'), 'true');
  assert.equal(qa(target, '.case-line-tools').length, 6, 'one set of tools under every printed line');
  li('h1').querySelector('.case-line-edit').dispatch('click');
  await settle();
  const box = q(target, '.case-line-input');
  assert.equal(box.value, 'Lab results: Metabolic Panel. 2 results, 1 marked outside its range.');
  box.value = 'Blood test in September, one result high.';
  box.dispatch('input', {});
  q(target, '.case-line-save').dispatch('click');
  await settle();
  let w = writes(calls).at(-1);
  assert.equal(w.path, '/api/case/sheets/s2/lines/h1');
  assert.equal(w.opts.method, 'PATCH');
  assert.deepEqual(w.opts.body, { text: 'Blood test in September, one result high.' });
  li('m1').querySelector('.case-line-remove').dispatch('click');
  await settle();
  w = writes(calls).at(-1);
  assert.deepEqual([w.path, w.opts.body], ['/api/case/sheets/s2/lines/m1', { removed: true }]);
  li('r1').querySelector('.case-line-restore').dispatch('click');
  await settle();
  assert.deepEqual(writes(calls).at(-1).opts.body, { restore: true });
  assert.equal(li('h1').querySelector('.case-line-restore'), null, 'an untouched line has nothing to put back');
  q(art(), '.case-line-back').dispatch('click');
  await settle();
  w = writes(calls).at(-1);
  assert.deepEqual([w.path, w.opts.body], ['/api/case/sheets/s2/lines/x1', { removed: false }]);
});

test('a released sheet has no line tools and no wording pass: it is frozen', async () => {
  const frozen = written({ sheet: { released_at: '2026-11-09T09:00:00+00:00' } });
  const { target } = await open(detail({ sheet: frozen }));
  assert.equal(qa(target, '.case-line-tools').length, 0);
  assert.equal(q(target, '.case-lines-toggle'), null);
  assert.equal(q(target, '.case-wording'), null);
  assert.equal(qa(target, 'button').some((b) => b.textContent.includes('Release this sheet')), false);
  assert.match(target.textContent, /Saved sheet — version 2 · released/);
});

test('the wording pass is asked for by the person and reports what was kept', async () => {
  const report = { status: 'tightened', lines: 4, tightened: 2, unchanged: 1, kept_original: 1, dropped: ['x'] };
  const { target, calls } = await open(detail(), { '/tighten': { sheet: written(), wording: report } });
  const box = q(target, '.case-wording');
  assert.match(box.textContent, /only use words and numbers already in each line/);
  assert.match(box.textContent, /Your own words are never sent/);
  q(box, '.case-wording-go').dispatch('click');
  await settle();
  const w = writes(calls);
  assert.deepEqual(w.map((c) => c.path), ['/api/case/sheets/s2/tighten']);
  assert.match(q(target, '.case-wording-report').textContent,
    /AI shortened 2 lines\. 1 rewrite added or lost something, so that line kept the wording from your records\./);
});

test('a wording pass the AI could not do leaves the sheet alone and says so', async () => {
  const down = Object.assign(new Error('x'), { code: 'ai_timeout', status: 503 });
  const { target } = await open(detail(), { '/tighten': down });
  q(target, '.case-wording-go').dispatch('click');
  await settle();
  const err = q(target, '.case-action-err');
  assert.equal(err.getAttribute('data-where'), 'wording');
  assert.match(err.textContent, /took too long.*Nothing was changed/);
  const unread = await open(detail(), { '/tighten': { sheet: written(), wording: { status: 'unreadable', tightened: 0, kept_original: 0 } } });
  q(unread.target, '.case-wording-go').dispatch('click');
  await settle();
  assert.match(q(unread.target, '.case-wording-report').textContent, /could not be read\. Your sheet is unchanged/);
});

test('a question the released review suggests is added only when the person adds it', async () => {
  const { target, calls } = await open(detail());
  const box = q(target, '.case-suggested');
  assert.match(box.textContent, /AI-drafted; add only the ones you want to ask/);
  assert.match(box.textContent, /Should the test be repeated\?/);
  q(box, '.case-suggested-add').dispatch('click');
  await settle();
  assert.match(q(target, '.sheet-questions').value, /Should the test be repeated\?$/);
  assert.equal(writes(calls).length, 0, 'adding it to the box saves nothing yet');
  assert.equal(q(target, '.case-suggested'), null);
});

test('building the sheet sends the person\'s questions; BALM writes the rest', async () => {
  const { target, calls } = await open(detail());
  assert.match(q(target, '.case-sheet').textContent, /BALM writes it from this case/);
  btn(target, 'Build a new sheet version').dispatch('click');
  await settle();
  const w = writes(calls).at(-1);
  assert.equal(w.path, '/api/case/cases/c1/sheet');
  assert.deepEqual(w.opts.body, {
    questions: ['Is my sugar going up?', 'Which original document should the clinician review?'],
    next_steps: ['Book a follow-up in two weeks.'],
  });
});

test('history lists what changed and when, newest first', async () => {
  const { target } = await open(detail());
  const panel = q(target, '.case-history');
  assert.match(panel.textContent, /What changed in this case \(2\)/);
  const rows = q(panel, '.case-history-list').childNodes;
  assert.match(rows[0].textContent, /Sheet version 2 was written from the case\./);
  assert.match(rows[0].textContent, /Step 8\./);
  assert.match(rows[0].textContent, /1 record was added to the case/);
  assert.match(rows[1].textContent, /You approved the reading plan/);
});

test('a halted case shows where it stands and offers nothing', async () => {
  const halted = { ...CASE, status: 'halted', halt_reason: 'new scan first' };
  const rt = runtime({ next: null, offers: [],
    standing: { headline: 'This case is halted.', done: 4, detail: 'Nothing can be added, changed or shared until you resume it.' } });
  const { target } = await open(detail({ c: halted, runtime: rt }));
  assert.match(q(target, '.case-status').textContent, /This case is halted\./);
  assert.equal(q(target, '.case-next'), null);
  assert.equal(q(target, '.case-changes'), null);
  assert.equal(qa(target, '.case-step button').length, 0);
  assert.equal(qa(target, '.case-records button').length, 0);
  assert.equal(qa(target, '.case-line-tools').length, 0);
  assert.equal(q(target, '.case-lines-toggle'), null);
  assert.equal(q(target, '.case-wording'), null);
  assert.ok(btn(target, 'Resume this case'));
});

test('a reply whose runtime could not be worked out says so and shows the person\'s marks', async () => {
  const { target } = await open(detail({ runtime: null }));
  assert.match(q(target, '.case-unchecked').textContent, /could not check the steps against your cards just now/);
  assert.equal(q(target, '.case-next'), null);
  assert.equal(q(target, '.case-records'), null);
  assert.equal(qa(target, '.case-rail li')[5].getAttribute('class'), 'done');
});

test('unmount after a case was open does not throw', async () => {
  await open(detail());
  page.unmount();
  assert.ok(true);
});

test('a released review is picked for the case by its question and date, never by an id', async () => {
  const reviews = [
    { run_id: 'sr_a1', question: 'Is my sugar going up?', released: '2026-11-03', asked: '2026-11-02', records: 3 },
    { run_id: 'sr_b2', question: 'What changed between my last two visits?', released: '2026-10-20', asked: '2026-10-20', records: 5 }];
  const { target, calls } = await open(detail({ runtime: { ...runtime(), reviews } }));
  const block = q(target, '.case-reviews');
  assert.match(block.textContent, /Add a review you have already released/);
  const options = qa(block, 'option');
  assert.deepEqual(options.map((o) => o.getAttribute('value')), ['sr_a1', 'sr_b2']);
  assert.match(options[0].textContent, /^Is my sugar going up\? — released /);
  assert.ok(!/sr_a1|sr_b2/.test(block.textContent), 'the person sees questions and dates, not ids');
  const pick = q(block, '.case-review-pick');
  pick.value = 'sr_b2';
  q(block, '#case-review-add').dispatch('click');
  await settle();
  const sent = writes(calls).at(-1);
  assert.equal(sent.path, '/api/case/cases/c1/reviews');
  assert.deepEqual(sent.opts.body, { run_id: 'sr_b2' });
  // nothing to pick: no block; and opening the case wrote nothing
  const none = await open(detail({ runtime: { ...runtime(), reviews: [] } }));
  assert.equal(q(none.target, '.case-reviews'), null);
  assert.deepEqual(writes(none.calls), []);
});

/* ------------------------------------------- linked records in plain words */
/* Every link a case can hold, with ids shaped the way the server mints them.
 * The page must show none of them. */
const LINK_IDS = {
  lab: 'r_0123456789abcdef', study: 'st_89abcdef01234567', doc: 'd_fedcba9876543210',
  visit: 'v_1122334455667788', run: 'sr_99aabbccddeeff00', file: '00ff11ee22dd33cc44bb55aa66997788',
  paper: 'pubmed:31415926', gone: 'r_deadbeefdeadbeef', pasted: 'gf_4455667788990011',
};
const PLAIN_LINKS = [
  { id: 'lk_a000000000000001', kind: 'labs', ref_id: LINK_IDS.lab, label: '' },
  { id: 'lk_a000000000000002', kind: 'imaging', ref_id: LINK_IDS.study, label: '' },
  { id: 'lk_a000000000000003', kind: 'records', ref_id: LINK_IDS.doc, label: 'Letter from the clinic' },
  { id: 'lk_a000000000000004', kind: 'visit', ref_id: LINK_IDS.visit, label: '' },
  { id: 'lk_a000000000000005', kind: 'swarm', ref_id: LINK_IDS.run, label: '' },
  { id: 'lk_a000000000000006', kind: 'blob', ref_id: LINK_IDS.file, label: '' },
  { id: 'lk_a000000000000007', kind: 'library', ref_id: LINK_IDS.paper, label: 'Sugar and diet, a synthetic paper' },
  { id: 'lk_a000000000000008', kind: 'labs', ref_id: LINK_IDS.gone, label: '' },
  { id: 'lk_a000000000000009', kind: 'genomics', ref_id: LINK_IDS.pasted, label: LINK_IDS.pasted },
].map((l) => ({ ...l, case_id: 'c1', step_n: 1, created: '2026-11-02T10:00:00+00:00' }));
const SEEN = {
  lk_a000000000000001: { title: 'Metabolic Panel', kind_words: 'Lab results', date: '2026-09-08', linked_on: '2026-11-02', found: true, href: `/app/labs#open=report:${LINK_IDS.lab}` },
  lk_a000000000000002: { title: 'MRI of the knee study', kind_words: 'Imaging study', date: '2026-09-20', linked_on: '2026-11-02', found: true, href: `/app/imaging#open=study:${LINK_IDS.study}` },
  lk_a000000000000003: { title: 'Letter from the clinic', kind_words: 'Document', date: '2026-08-01', linked_on: '2026-11-02', found: true, href: '/app/records' },
  lk_a000000000000004: { title: 'Visit: Synthetic Clinic', kind_words: 'Visit', date: '2026-09-14', linked_on: '2026-11-02', found: true, href: '/app/visit' },
  lk_a000000000000005: { title: 'Is my sugar going up?', kind_words: 'Swarm review', date: '2026-11-03', linked_on: '2026-11-02', found: true, href: '/app/swarm' },
  lk_a000000000000006: { title: 'Stored file', kind_words: 'Stored file', date: '', linked_on: '2026-11-02', found: true, href: '/app/records' },
  lk_a000000000000007: { title: 'Sugar and diet, a synthetic paper', kind_words: 'Library reference', date: '', linked_on: '2026-11-02', found: true, href: '/app/library' },
  lk_a000000000000008: { title: 'Lab results', kind_words: 'Lab results', date: '', linked_on: '2026-11-02', found: false, href: '/app/labs' },
  lk_a000000000000009: { title: 'DNA/RNA file', kind_words: 'DNA/RNA file', date: '', linked_on: '2026-11-02', found: true, href: '/app/genomics' },
};
/* What a person must never be shown in the list: an id (of the record, of the
 * link, of the case), or the name of a field or a code of the data. */
const ID_SHAPED = /(?:\b[a-z]{1,4}_)?[0-9a-f]{16,}|\b[a-z]+:[0-9A-Za-z_]{6,}|\bID\b/;
const FIELD_NAMES = /\b(ref_id|ref|step_n|case_id|kind|label|blob_meta|kind_words|linked_on|found|href|labs|imaging|records|visit|swarm|blob|library|genomics|null|undefined|true|false)\b/;

/** Everything a person can read in a node: its text, and the words of its tooltips. */
function shown(node) {
  const parts = [node.textContent];
  for (const el of node.querySelectorAll('*')) {
    for (const attr of ['title', 'aria-label', 'alt', 'placeholder']) {
      const v = el.getAttribute && el.getAttribute(attr);
      if (v) parts.push(v);
    }
  }
  return parts.join(' \n ');
}

function assertPlain(list) {
  const text = shown(list);
  assert.doesNotMatch(text, ID_SHAPED, 'no id-shaped string in the list');
  assert.doesNotMatch(text, FIELD_NAMES, 'no field name or code in the list');
  for (const id of [...Object.values(LINK_IDS), ...PLAIN_LINKS.map((l) => l.id), 'c1']) {
    assert.ok(!text.includes(id), `the list shows the id ${id}`);
  }
}

test('linked records read as a title, a kind and a day: never an id or a field name', async () => {
  const det = { ...detail({ runtime: { ...runtime(), links: SEEN } }), links: PLAIN_LINKS };
  const { target } = await open(det);
  const list = q(target, '.case-links');
  const rows = qa(list, '.case-link');
  assert.equal(rows.length, PLAIN_LINKS.length);
  assert.equal(q(target, '.case-link-id'), null);
  const said = rows.map((r) => [q(r, '.chip').textContent, q(r, '.case-link-name').textContent]);
  assert.deepEqual(said, [
    ['Lab results', 'Metabolic Panel · Sep 8, 2026'],
    ['Imaging study', 'MRI of the knee study · Sep 20, 2026'],
    ['Document', 'Letter from the clinic · Aug 1, 2026'],
    ['Visit', 'Visit: Synthetic Clinic · Sep 14, 2026'],
    ['Swarm review', 'Is my sugar going up? · Nov 3, 2026'],
    ['Stored file', 'No name given · linked Nov 2, 2026'],
    ['Library reference', 'Sugar and diet, a synthetic paper · linked Nov 2, 2026'],
    ['Lab results', 'No name given · linked Nov 2, 2026 · could not be opened'],
    ['DNA/RNA file', 'No name given · linked Nov 2, 2026'],
  ]);
  assertPlain(list);
  // each row still opens its record and can be unlinked: the id travels in the address, not in the words
  assert.equal(q(rows[0], 'a').getAttribute('href'), `/app/labs#open=report:${LINK_IDS.lab}`);
  assert.equal(q(rows[0], 'a').textContent, 'Open');
  assert.ok(btn(rows[0], 'Unlink'));
});

test('without the server\'s reading the list still shows no id: the name given, the kind, the day linked', async () => {
  const det = { ...detail({ runtime: null }), links: PLAIN_LINKS };
  const { target } = await open(det);
  const list = q(target, '.case-links');
  const said = qa(list, '.case-link').map((r) => [q(r, '.chip').textContent, q(r, '.case-link-name').textContent]);
  assert.deepEqual(said.slice(0, 3), [
    ['Lab result', 'No name given · linked Nov 2, 2026'],
    ['Imaging study', 'No name given · linked Nov 2, 2026'],
    ['Records document or entry', 'Letter from the clinic · linked Nov 2, 2026']]);
  assert.deepEqual(said[8], ['DNA/RNA file', 'No name given · linked Nov 2, 2026'], 'an id pasted in as the name is not shown as one');
  assertPlain(list);
});

test('linkView: what one link reads as', () => {
  const link = { id: 'lk1', kind: 'labs', ref_id: LINK_IDS.lab, label: '', created: '2026-11-02T10:00:00+00:00' };
  assert.deepEqual(M.linkView(link, { links: { lk1: SEEN.lk_a000000000000001 } }), {
    title: 'Metabolic Panel', kind: 'Lab results', date: '2026-09-08', linked: '2026-11-02', found: true,
    href: `/app/labs#open=report:${LINK_IDS.lab}` });
  assert.deepEqual(M.linkView(link, null), {
    title: 'No name given', kind: 'Lab result', date: '', linked: '2026-11-02', found: null, href: '' });
  // a kind this page does not know is "Record", never its code
  assert.equal(M.linkView({ id: 'x', kind: 'brand_new_kind', ref_id: 'abc', label: 'Named' }, null).kind, 'Record');
  // the server's title is used as it is, except when it is the id itself
  assert.equal(M.linkView(link, { links: { lk1: { title: LINK_IDS.lab, kind_words: 'Lab results' } } }).title, 'No name given');
  assert.equal(M.linkView({ ...link, label: '  Two   words ' }, null).title, 'Two words');
  assert.equal(M.linkView(null, null).kind, 'Record');
});
