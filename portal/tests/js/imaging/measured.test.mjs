/* ERRATA E19, the measuring layer on the page: "Measured by BALM, not the AI".
 * The measured answer leads the enhancement point with what the reads said
 * kept beside it; the section says what was paired, how well it lined up, the
 * numbers, the rule and what it cannot tell; a draft made before the layer
 * shows nothing of it. Invented content throughout. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const tr = await import('../../../static/lanes/imaging/thread-read.js');

const votes = [{ value: 'cannot tell', count: 2 }, { value: 'solid or centre', count: 1 }];
const FIELDS = [
  { name: 'abnormal', label: 'Anything abnormal', value: 'yes', count: 3, of: 3, agreed: true, votes: [{ value: 'yes', count: 3 }] },
  { name: 'enhancement', label: 'Enhancement after contrast', value: 'thin rim only', source: 'measured',
    reads_value: 'cannot tell', count: 2, of: 3, agreed: true, votes },
];
const MEASURED = {
  status: 'measured', answer: 'thin rim only', method: 'measure-1',
  lines: ['Series 2 (SAG T1 POST), taken after contrast, was paired with series 1 (SAG T1), taken before.',
    'Measured answer: thin rim only.'],
  rule: 'The rule: a gain of 0.20 or more counts as uptake.',
  caveats: ['This is arithmetic on the pictures, not a reading.'],
  types: [{ number: 1, name: 'SAG T1 DIXON IN', what: 'T1 (from the description); fat bright (from the description)' },
    { number: 2, name: 'SAG T1 DIXON POST', what: 'Dixon in-phase image (from the pixels, high confidence)', sibling: 3 }],
  pair: { before: 1, after: 2, sound: true }, subtraction: { series: 'se-derived', pictures: 11 },
};

test('a measured point leads with BALM’s answer and keeps what the reads said beside it', () => {
  const a = tr.agreement({ reads: 3, reads_ok: 3, fields: FIELDS });
  assert.deepEqual(a.measured, ['After contrast only a thin rim brightens; the centre does not. '
    + 'BALM measured this on the lined-up pictures; it is not the AI’s judgement. '
    + 'What the reads said: cannot tell (2 reads), solid or centre (1 read).']);
  // it is in neither the agreed nor the varied list: the reads did not decide it
  assert.deepEqual(a.agreed, ['Something abnormal is visible. (3 of 3 reads)']);
  assert.deepEqual(a.unsettled, []);
  assert.deepEqual(a.varied, []);
  // without a measurement the same field is the reads' vote, as before
  const voted = tr.agreement({ reads: 3, reads_ok: 3,
    fields: [FIELDS[0], { ...FIELDS[1], source: undefined, value: 'cannot tell' }] });
  assert.deepEqual(voted.measured, []);
  assert.equal(voted.unsettled.length, 1);
});

test('the measured section is given in the draft’s own plain lines', () => {
  const v = tr.measuredView({ measured: MEASURED });
  assert.equal(v.show, true);
  assert.equal(v.answer, 'thin rim only');
  assert.deepEqual(v.lines, MEASURED.lines);
  assert.equal(v.rule, MEASURED.rule);
  assert.deepEqual(v.caveats, MEASURED.caveats);
  assert.equal(v.seriesId, 'se-derived');
  assert.deepEqual(v.types, [
    'Series 1 (SAG T1 DIXON IN): T1 (from the description); fat bright (from the description).',
    'Series 2 (SAG T1 DIXON POST): Dixon in-phase image (from the pixels, high confidence); one scan with series 3.']);
  assert.equal(tr.MEASURED_TITLE, 'Measured by BALM, not the AI');
});

test('nothing measured is said as that, with no answer, rule or series', () => {
  const none = { status: 'not_run', answer: '', pair: null, rule: 'The rule: …', caveats: [],
    lines: ['BALM measured nothing: no series of this study is marked as taken after contrast.'],
    types: [MEASURED.types[0]], subtraction: { series: '', pictures: 0 } };
  const v = tr.measuredView({ measured: none });
  assert.equal(v.show, true);
  // an X-ray has no MRI volumes: there is nothing to say, so nothing is shown
  assert.equal(tr.measuredView({ measured: { ...none, types: [] } }).show, false);
  assert.equal(v.answer, '');
  assert.equal(v.rule, '');
  assert.equal(v.seriesId, '');
  assert.deepEqual(v.lines, ['BALM measured nothing: no series of this study is marked as taken after contrast.']);
  // an answer is shown only when one stands
  assert.equal(tr.measuredView({ measured: { ...MEASURED, status: 'no_answer' } }).answer, '');
});

test('a draft made before the measuring layer shows no measured section', () => {
  for (const draft of [{}, { measured: null }, { measured: 'x' }, null]) {
    assert.deepEqual(tr.measuredView(draft), { show: false, answer: '', lines: [], rule: '', caveats: [], types: [], seriesId: '' });
  }
  assert.deepEqual(tr.agreement({ reads: 1, fields: [] }).measured, []);
});

test('a running read says when BALM is measuring', () => {
  const at = (stage) => tr.threadStageText({ stage }, { series: [] });
  assert.equal(at('read2/3:measure'), 'Read 2 of 3: BALM is measuring the area before and after contrast…');
  assert.equal(at('measure'), 'BALM is measuring the area before and after contrast…');
});

/* ---------------------------------------------------------------- on the page */
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const { h, ui } = kit;
const mk = (id, n, desc, count, extra = {}) => ({
  id, series_uid: `2.25.${n}`, series_number: n, modality: 'MR', desc, frame_count: count, instance_count: count,
  rows: 48, cols: 48, photometric: 'MONOCHROME2', presets: [], ...extra,
  instances: Array.from({ length: count }, (_, i) => ({ id: `${id}-in-${i + 1}`, frames: 1 })) });
const SERIES = [mk('se-1', 3, 'SAG T1 DIXON IN', 12), mk('se-2', 5, 'SAG T1 DIXON POST', 11),
  mk('se-derived', null, 'Derived by BALM: subtraction, series 2 after contrast minus series 1 before', 11, { derived: true })];
const DRAFT = {
  version: 3, method: 'threaded-1', label: 'aiDraft', status: 'ok', note: 'AI draft — review before acting. Not a diagnosis.',
  pictures_only: { status: 'ok', reads: 3, reads_ok: 3, chosen_read: 1, fields: FIELDS, failed_reads: [], abnormal: 'yes',
    where: 'next to the bone', features_sure: [], said_absent: [], most_likely: 'a fluid-filled cyst', alternatives: [],
    could_not_determine: [], frozen: { sha256: 'x', before_record: true } },
  findings: [], orientation: { from_file: 'none', laterality: '', note: '' }, history: { attached: false, why_not: 'consent' },
  reconciliation: { status: 'not_run', reason: '', fits: [], conflicts: [], location_check: null }, reads: [], turns: [],
  notes: [], series: [], coverage: { series_total: 2, series_read: 2, pictures_total: 23, pictures_read: 20, reads: 3 },
  cost: { calls: 30, calls_failed: 0, seconds: 300 }, measured: MEASURED,
};
const detailOf = (draft) => ({
  id: 'st-1', study_uid: '2.25.1', study_date: '2026-10-01', modalities: ['MR'], series_count: 2, instance_count: 23,
  frame_count: 23, desc: 'MRI ANKLE W WO CONTRAST', body_part: 'ANKLE', series: SERIES, notes: [], concordances: [],
  ai_drafts: [{ id: 'ad-9', model: 'chat-model-longctx', status: 'draft', reviewed: false,
    created: '2026-10-02T11:00:00+00:00', draft }] });
const LIST = { studies: [{ id: 'st-1', study_date: '2026-10-01', modalities: ['MR'], body_part: 'ANKLE',
  series_count: 2, instance_count: 23, frame_count: 23, pending_drafts: 1 }] };

async function openAiTab(detail) {
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/studies/st-1')) return detail;
    throw new Error('unexpected api path ' + path);
  };
  const root = h('div');
  page.mount(root, { api, upload: async () => ({}), h, ui, user: { id: 'u1', role: 'member' }, route: 'imaging',
    params: {}, nav: () => {} });
  await new Promise(r => setTimeout(r, 5));
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  root.querySelector('#im-tab-ai').click();
  return root.querySelector('#im-drafts');
}

test('the page sets the measured section apart, under the verdict, with the derived series one click away', async () => {
  const drafts = await openAiTab(detailOf(DRAFT));
  const box = drafts.querySelector('.im-measured');
  assert.ok(box, 'the measured section is drawn');
  assert.equal(box.querySelector('h3').textContent, 'Measured by BALM, not the AI');
  const said = box.querySelectorAll('p').map((p) => p.textContent);
  assert.equal(said[0], 'Enhancement after contrast, measured: thin rim only.');
  for (const line of MEASURED.lines) assert.ok(said.includes(line), line);
  assert.ok(said.includes(MEASURED.rule));
  assert.match(box.textContent, /What this cannot tell you/);
  assert.match(box.textContent, /not a series the scanner took/);
  assert.equal(box.querySelectorAll('button').map((b) => b.textContent).join('|'), 'Show the subtraction pictures');
  assert.match(box.textContent, /Series 2 \(SAG T1 DIXON POST\): Dixon in-phase image \(from the pixels, high confidence\)/);
  // in the verdict, the measured point has its own heading and is not under "agreed by two reads"
  const verdict = drafts.querySelector('.im-verdict');
  assert.match(verdict.textContent, /What BALM measured/);
  assert.match(verdict.textContent, /it is not the AI’s judgement\. What the reads said: cannot tell \(2 reads\)/);
  assert.doesNotMatch(drafts.textContent, /%/);
});

test('the page draws no measured section for a draft made before the layer, and no button without a derived series', async () => {
  const { measured, ...before } = DRAFT;
  const old = await openAiTab(detailOf({ ...before, pictures_only: { ...DRAFT.pictures_only, fields: [FIELDS[0]] } }));
  assert.equal(old.querySelector('.im-measured'), null);
  assert.doesNotMatch(old.textContent, /Measured by BALM/);
  const none = await openAiTab(detailOf({ ...DRAFT, measured: { ...MEASURED, subtraction: { series: 'se-gone', pictures: 0 } } }));
  assert.equal(none.querySelector('.im-measured').querySelectorAll('button').length, 0);
});
