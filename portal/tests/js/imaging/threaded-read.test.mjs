/* ERRATA E19 — the threaded image read on the page: "What the pictures show"
 * (the verdict frozen before the AI saw any history) leads, starting with what
 * at least two of its independent reads agreed on and setting apart what varied
 * between reads; "How this fits your record" is kept apart under it, with what
 * BALM itself compared; then what was looked at, read by read, and what the
 * reads covered. No percentages. Still an unreviewed AI draft. Drafts from the
 * two-read version and older open as they did. Invented content throughout. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const tr = await import('../../../static/lanes/imaging/thread-read.js');
const { h, ui } = kit;

const mk = (id, n, desc, count) => ({
  id, series_uid: `2.25.${n}`, series_number: n, modality: 'MR', desc, frame_count: count, instance_count: count,
  rows: 48, cols: 48, photometric: 'MONOCHROME2', presets: [],
  instances: Array.from({ length: count }, (_, i) => ({ id: `${id}-in-${i + 1}`, frames: 1 })) });
const SERIES = [mk('se-1', 3, 'SAG T1', 20), mk('se-2', 5, 'COR STIR', 8), mk('se-3', 7, 'COR T1', 8),
  mk('se-4', 9, 'COR T1 POST', 8)];
const NO_SIDE = 'Side could not be determined from these pictures: the scan files do not record which way the '
  + 'pictures face, so the AI was told not to name left or right, thumb side or little-finger side, palm side or back.';
const NOTICE = 'Your record places the problem on the palm side; the pictures alone did not show that. These picture '
  + 'files do not record which way the pictures face, so the AI cannot tell sides from them.';
// One fixed point of an agreed verdict, as the server stores it.
function field(name, label, votes, of = 3) {
  const [top, n] = votes[0];
  const agreed = n >= 2;
  return { name, label, value: agreed || of === 1 ? top : '', count: agreed || of === 1 ? n : 0, of, agreed,
    votes: votes.map(([value, count]) => ({ value, count })), line: `${label}: (server wording)` };
}
const FIELDS = [
  field('abnormal', 'Anything abnormal', [['yes', 3]]),
  field('contents', 'Contents', [['fluid-like', 2], ['solid', 1]]),
  field('fluid_bright', 'Bright on fluid-sensitive pictures', [['yes', 3]]),
  field('enhancement', 'Enhancement after contrast', [['thin rim only', 2], ['solid or centre', 1]]),
  field('margins', 'Margins', [['well defined', 1], ['ill defined', 1], ['cannot tell', 1]]),
  field('surrounding', 'Swelling or fluid in the surrounding tissue', [['cannot tell', 2], ['yes', 1]]),
  field('leading_kind', 'Leading kind', [['cyst-like', 2], ['solid mass', 1]]),
];
const DRAFT = {
  version: 3, method: 'threaded-1', label: 'aiDraft', status: 'ok',
  note: 'AI draft — review before acting. Not a diagnosis.',
  pictures_only: {
    status: 'ok', reads: 3, reads_ok: 3, chosen_read: 2, fields: FIELDS, failed_reads: [],
    abnormal: 'yes', where: 'directly under the marker, between the skin and the bone',
    features_sure: [
      { feature: 'A round area that is bright on the fluid-sensitive series.', series: ['se-2'],
        series_names: ['COR STIR'], pictures: [3, 4], frame_ref: { instance: 'se-2-in-4', frame: 0, series: 'se-2' } },
      { feature: 'It is dark on the first series.', series: ['se-1'], series_names: ['SAG T1'], pictures: [] }],
    said_absent: [{ feature: 'No stalk towards the joint is seen.', series: ['se-2'], series_names: ['COR STIR'],
      pictures: [] }],
    most_likely: 'a fluid-filled cyst', alternatives: ['a solid lump', 'an inflamed tendon sheath'],
    could_not_determine: ['whether it connects to the joint'],
    frozen: { sha256: '0'.repeat(64), before_record: true } },
  findings: [{ region: 'unspecified', finding: 'A round area that is bright on the fluid-sensitive series.' }],
  orientation: { from_file: 'none', laterality: 'left', note: NO_SIDE },
  history: { attached: true, why_not: '', sections: ['this study', 'visits'], chars: 70,
    text: 'This study: MRI ANKLE LT with and without CONTRAST.\n- 2026-09-22: lump on the palm side',
    note: 'After the verdict from the pictures alone was stored, the AI was shown your own record.' },
  reconciliation: {
    status: 'ok', reason: '', fits: ['a lump that came up over two weeks fits a fluid-filled cyst'],
    conflicts: ['the record places it on the palm side; the pictures did not show which side'],
    how_soon: 'within 1-2 weeks', why_that_soon: 'It is growing and it hurts.',
    location_check: { method: 'words-1', record: { surface: 'the palm side' }, pictures: {}, notices: [NOTICE] } },
  reads: [
    { read: 1, status: 'ok', reason: '', most_likely: 'an enhancing solid mass', picture_turns: 1, calls: 4, series: [1] },
    { read: 2, status: 'ok', reason: '', most_likely: 'a fluid-filled cyst', picture_turns: 2, calls: 7, series: [1, 2] },
    { read: 3, status: 'ok', reason: '', most_likely: 'a cyst with a thin wall', picture_turns: 1, calls: 4, series: [1] }],
  turns: [
    { read: 1, n: 1, kind: 'look', series: 'se-1', series_number: 1, name: 'SAG T1', plane: 'sagittal', pictures_total: 20,
      pictures: [6, 7, 8, 9, 10, 11, 12, 13, 14], chosen_by: 'plan', why: '', localisation: 'around the skin marker',
      marker_pictures: [9, 10, 11], directions: '', question: 'One question: what lies directly under the marker?',
      compared_with: [], status: 'answered', reason: '', answer: 'A bright round area under the marker.' },
    { read: 2, n: 1, kind: 'look', series: 'se-1', series_number: 1, name: 'SAG T1', plane: 'sagittal', pictures_total: 20,
      pictures: [6, 7, 8, 9, 10, 11, 12, 13, 14], chosen_by: 'plan', why: '', localisation: 'around the skin marker',
      marker_pictures: [9, 10, 11], directions: '', question: 'One question: what lies directly under the marker?',
      compared_with: [], status: 'answered', reason: '', answer: 'Under the marker there is a round dark area.' },
    { read: 2, n: 2, kind: 'look', series: 'se-2', series_number: 2, name: 'COR STIR', plane: 'coronal', pictures_total: 8,
      pictures: [1, 2, 3, 4, 5, 6, 7, 8], chosen_by: 'ai', why: 'it would settle fluid against solid',
      localisation: 'every slice: no skin marker was found on it', marker_pictures: [], directions: '',
      question: 'Is it bright on this series?', compared_with: [], status: 'answered', reason: '',
      answer: 'It is bright on this series.' },
    { read: 3, n: 1, kind: 'look', series: 'se-1', series_number: 1, name: 'SAG T1', plane: 'sagittal', pictures_total: 20,
      pictures: [6, 7, 8, 9, 10, 11, 12, 13, 14], chosen_by: 'plan', why: '', localisation: 'around the skin marker',
      marker_pictures: [9, 10, 11], directions: '', question: 'One question: what lies directly under the marker?',
      compared_with: [], status: 'answered', reason: '', answer: 'A dark centre with a thin rim.' }],
  notes: ['Read 2: The AI said no further series would change its answer: the picture is consistent'],
  series: [
    { series: 'se-1', number: 1, name: 'SAG T1', status: 'looked', pictures_total: 20, pictures_read: 9 },
    { series: 'se-2', number: 2, name: 'COR STIR', status: 'looked', pictures_total: 8, pictures_read: 8 },
    { series: 'se-3', number: 3, name: 'COR T1', status: 'not_looked', pictures_total: 8, pictures_read: 0 },
    { series: 'se-4', number: 4, name: 'COR T1 POST', status: 'not_looked', pictures_total: 8, pictures_read: 0,
      after_contrast: true }],
  coverage: { series_total: 4, series_read: 2, pictures_total: 44, pictures_read: 17, reads: 3, turn_cap: 5,
    window_cap: 16 },
  cost: { calls: 8, calls_failed: 0, seconds: 161.4, tokens_in: 380000, tokens_out: 9100, largest_prompt: 61000,
    reads: 3, picture_turns: 4, pictures_sent: 35 },
};
const DETAIL = {
  id: 'st-1', study_uid: '2.25.1', study_date: '2026-10-01', modalities: ['MR'], series_count: 4,
  instance_count: 44, frame_count: 44, desc: 'MRI ANKLE LT W WO CONTRAST', body_part: 'ANKLE', series: SERIES,
  notes: [], concordances: [],
  ai_drafts: [{ id: 'ad-3', model: 'chat-model-longctx', status: 'draft', reviewed: false,
    created: '2026-10-02T11:00:00+00:00', draft: DRAFT }],
};
const LIST = { studies: [{ id: 'st-1', study_date: '2026-10-01', modalities: ['MR'], body_part: 'ANKLE',
  series_count: 4, instance_count: 44, frame_count: 44, pending_drafts: 1 }] };

function detailWith(change) {
  const d = JSON.parse(JSON.stringify(DETAIL));
  change(d.ai_drafts[0].draft, d);
  return d;
}

async function openAiTab(detail = DETAIL, extra = {}) {
  const api = extra.api || (async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/studies/st-1')) return detail;
    throw new Error('unexpected api path ' + path);
  });
  const ctx = { api, upload: async () => ({}), h, ui, user: { id: 'u1', role: 'member' }, route: 'imaging',
    params: {}, nav: () => {} };
  const root = h('div');
  const handle = page.mount(root, ctx);
  await new Promise(r => setTimeout(r, 5));
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  root.querySelector('#im-tab-ai').click();
  return { root, handle, drafts: root.querySelector('#im-drafts') };
}
const texts = (node, sel) => node.querySelectorAll(sel).map(n => n.textContent);

/* ---------------------------------------------------------------- words */
test('a threaded draft is told from earlier ones by its frozen verdict', () => {
  assert.equal(tr.isThreaded(DRAFT), true);
  for (const earlier of [null, {}, { findings: [] }, { version: 2, coverage: {}, history: {} }, { pictures_only: null }]) {
    assert.equal(tr.isThreaded(earlier), false);
  }
});

test('the verdict in plain words: abnormal or not, and each thing seen with the pictures the server showed', () => {
  assert.equal(tr.abnormalText({ abnormal: 'yes' }), 'The AI saw something abnormal.');
  assert.equal(tr.abnormalText({ abnormal: 'no' }), 'The AI saw nothing abnormal in the pictures it looked at.');
  for (const v of [{ abnormal: 'cannot tell' }, {}, null, { abnormal: 0.9 }]) {
    assert.equal(tr.abnormalText(v), 'The AI could not tell whether anything is abnormal.');
  }
  const study = { series: SERIES.map((s) => ({ ...s, frames: s.frame_count })) };   // as the page holds a study
  const [bright, dark] = DRAFT.pictures_only.features_sure;
  const line = tr.featureLine(study, bright);
  assert.equal(line.text, 'A round area that is bright on the fluid-sensitive series.');
  assert.equal(line.where, 'COR STIR, pictures 3 and 4 of 8');
  assert.deepEqual({ seriesId: line.ref.seriesId, index: line.ref.index }, { seriesId: 'se-2', index: 3 });
  assert.deepEqual(tr.featureLine(study, dark), { text: 'It is dark on the first series.', where: 'SAG T1', ref: null });
  assert.equal(tr.featureLine(study, { ...bright, series_names: ['COR STIR', 'SAG T1'] }).where,
    'COR STIR, pictures 3 and 4 of 8; also SAG T1');
  assert.deepEqual(tr.featureLine(study, null), { text: 'Not stated', where: '', ref: null });
});

test('sides: the file’s note, the side of the body when the file gives it, and words the pictures cannot support', () => {
  assert.deepEqual(tr.sideLines(DRAFT), [NO_SIDE, 'Side of the body examined, from the scan file: left.']);
  assert.deepEqual(tr.sideLines({ orientation: { from_file: 'all', laterality: '', note: 'Directions come from the scan files, not from the AI.' } }),
    ['Directions come from the scan files, not from the AI.']);
  assert.deepEqual(tr.sideLines({}), []);
  assert.equal(tr.directionWordsText({ direction_words: ['dorsal', 'ulnar'] }),
    'The AI still used these side words, which the pictures cannot support: dorsal, ulnar. Do not rely on them.');
  assert.equal(tr.directionWordsText({ direction_words: ['left'] }),
    'The AI still used this side word, which the pictures cannot support: left. Do not rely on it.');
  assert.equal(tr.directionWordsText({ direction_words: [] }), '');
  assert.equal(tr.directionWordsText(null), '');
});

test('the record part: why there is none, what BALM compared, and how soon in words', () => {
  assert.equal(tr.recordMissingText(DRAFT), '');
  const off = { history: { attached: false, why_not: 'consent' }, reconciliation: { status: 'not_run',
    reason: 'Your record was not compared with the pictures: reading across cards needs the Swarm review consent, which is off.' } };
  assert.equal(tr.recordMissingText(off), 'Your record was not compared with the pictures: reading across cards needs '
    + 'the Swarm review consent, which is off. To allow it, turn on “Run a Swarm review of my records” under Account → '
    + 'Consents, then ask for a new draft.');
  assert.equal(tr.recordMissingText({ history: { attached: true }, reconciliation: { status: 'failed',
    reason: 'The AI did not answer when shown your record: the AI took too long to answer.' } }),
  'The AI did not answer when shown your record: the AI took too long to answer.');
  assert.equal(tr.recordMissingText({}), 'Your record was not compared with the pictures.');
  assert.deepEqual(tr.locationNotices(DRAFT), [NOTICE]);
  assert.deepEqual(tr.locationNotices({ reconciliation: { location_check: null } }), []);
  assert.equal(tr.howSoonText(DRAFT.reconciliation),
    'How soon the AI suggests being seen: within one to two weeks. It is growing and it hurts.');
  assert.equal(tr.howSoonText({ how_soon: 'emergency today' }), 'How soon the AI suggests being seen: today, as an emergency.');
  for (const v of [{ how_soon: 'cannot say' }, { how_soon: 'soonish' }, {}, null]) {
    assert.equal(tr.howSoonText(v), 'The AI could not say how soon you should be seen.');
  }
});

test('what was looked at: the series, the pictures, how they were chosen, the question, and what failed', () => {
  const study = { series: SERIES };
  const [, one, two] = tr.turnLines(study, DRAFT);
  assert.equal(one.title, 'SAG T1');
  assert.equal(one.read, 2);
  assert.deepEqual(one.lines, ['Looked at pictures 6 to 14 of 20, around the skin marker.', 'BALM started here.',
    'Asked: One question: what lies directly under the marker?']);
  assert.equal(one.failed, false);
  assert.equal(one.answer, 'Under the marker there is a round dark area.');
  assert.deepEqual(two.lines, ['Looked at all 8 pictures, every slice: no skin marker was found on it.',
    'Chosen by the AI: it would settle fluid against solid.', 'Asked: Is it bright on this series?']);
  const [failed] = tr.turnLines(study, { turns: [{ series: 'se-3', name: 'COR T1', pictures: [1, 3, 5, 8], pictures_total: 8,
    localisation: 'spread evenly across the series', chosen_by: 'pairing', question: 'Q?', status: 'failed',
    reason: 'the AI took too long to answer', answer: 'ignored', directions: 'the right edge of each picture is toward the patient’s left' }] });
  assert.deepEqual(failed.lines, ['Looked at 4 pictures spread from 1 to 8 of 8, spread evenly across the series.',
    'Shown by BALM so that before and after contrast can be compared.',
    'Directions, from the scan file: the right edge of each picture is toward the patient’s left.',
    'Asked: Q?', 'Not answered: the AI took too long to answer.']);
  assert.equal(failed.failed, true);
  assert.equal(failed.answer, '', 'a failed turn has no working note');
  // X-ray views shown together
  const [views] = tr.turnLines(study, { turns: [{ kind: 'views', pictures: [1, 1], status: 'answered', question: 'Look.',
    chosen_by: 'plan', views: [{ series: 'x1', name: 'PA', pictures: [1] }, { series: 'x2', name: 'LATERAL', pictures: [1] }] }] });
  assert.equal(views.title, 'PA, LATERAL');
  assert.equal(views.lines[0], 'Every picture, shown together: 2 pictures.');
  assert.deepEqual(tr.turnLines(study, {}), []);
  assert.deepEqual(tr.notLookedAt(study, DRAFT), ['COR T1', 'COR T1 POST']);
  assert.deepEqual(tr.notLookedAt(study, { series: [{ series: 'zz', name: 'SERIES 41', status: 'skipped',
    reason: 'one read lists the first 40 series of a study' }] }), ['SERIES 41 (one read lists the first 40 series of a study)']);
});

test('coverage and cost are said in counts and time, never in percentages', () => {
  assert.equal(tr.threadCoverageText(DRAFT), 'Between them the three reads looked at 2 of 4 series: 17 of 44 pictures, '
    + 'in 4 picture turns. The AI sees a batch of pictures from each series it looks at, not every picture.');
  assert.equal(tr.threadCoverageText({ coverage: { series_total: 4, series_read: 2, pictures_total: 44, pictures_read: 17 },
    turns: [{}, {}] }), 'Looked at 2 of 4 series: 17 of 44 pictures, in 2 picture turns. '
    + 'The AI sees a batch of pictures from each series it looks at, not every picture.');
  assert.equal(tr.threadCoverageText({ coverage: { series_total: 3, series_read: 0 }, turns: [{}] }),
    'The AI could not look at any of the 3 series in this study.');
  assert.equal(tr.threadCoverageText({}), '');
  assert.equal(tr.costText(DRAFT), 'This read took 8 calls to the AI and 2 min 41 s (380,000 tokens read, 9,100 written).');
  assert.equal(tr.costText({ cost: { calls: 1, calls_failed: 0, seconds: 41.2 } }), 'This read took 1 call to the AI and 41 seconds.');
  assert.equal(tr.costText({ cost: { calls: 11, calls_failed: 2, seconds: 600 } }),
    'This read took 11 calls to the AI, 2 of which failed, and 10 min 0 s.');
  assert.equal(tr.costText({}), '');
  for (const said of [tr.threadCoverageText(DRAFT), tr.costText(DRAFT)]) assert.doesNotMatch(said, /%/);
});

test('a running read says which turn it is on, by the series’ own name', () => {
  const study = { series: SERIES };
  const at = (stage) => tr.threadStageText({ stage, progress: 30 }, study);
  assert.equal(at('plan'), 'Working out what to look at…');
  assert.equal(at('locate:1:5:1'), 'Finding the area of concern in SAG T1 (picture turn 1 of up to 5)…');
  assert.equal(at('look:2:5:2'), 'The AI is looking at COR STIR (picture turn 2 of up to 5)…');
  assert.equal(at('look:3:5:9'), 'The AI is looking at series 9 (picture turn 3 of up to 5)…');
  assert.equal(at('look:1:1'), 'The AI is looking at the pictures…');
  assert.equal(at('choose:2:5'), 'The AI is choosing which series to look at next…');
  assert.equal(at('verdict'), 'The AI is giving its verdict from the pictures alone…');
  assert.equal(at('record'), 'The verdict is stored. Now comparing it with your record…');
  assert.equal(at('save'), 'Saving the draft…');
  // a stage of the two-read version, or none, is left to the earlier wording
  for (const other of ['read:2:13:history', 'context', '', 'done']) assert.equal(at(other), '');
  assert.equal(tr.threadStageText(null, study), '');
});

test('the line when a read has finished counts what the AI is sure it saw', () => {
  assert.equal(tr.threadReadyText(DRAFT), 'The draft is ready: at least two of the three reads agreed on 6 points, and '
    + '1 point varied between reads. It was then compared with your record.');
  const oneOk = { pictures_only: { ...DRAFT.pictures_only, reads_ok: 1, fields: [field('abnormal', 'Anything abnormal', [['yes', 1]], 1)] } };
  assert.equal(tr.threadReadyText(oneOk), 'The draft is ready, but only one of the three reads gave a verdict, so nothing '
    + 'in it was confirmed by a second read.');
  assert.equal(tr.threadReadyText({ pictures_only: { status: 'ok', features_sure: [{}] }, reconciliation: { status: 'not_run' } }),
    'The draft is ready: a verdict from the pictures alone, with 1 thing the AI is sure it saw.');
  assert.equal(tr.threadReadyText({ pictures_only: { status: 'failed', reason: 'x' } }),
    'The AI looked at the pictures but did not give a verdict. The draft below says why.');
});

/* ---------------------------------------------------------------- the tab */
test('the tab, in order: the draft label, what the pictures show, how it fits the record, what was looked at, coverage', async () => {
  const { drafts, handle } = await openAiTab();
  const text = drafts.textContent;
  const order = ['AI draft — review before acting', 'What the pictures show', 'stored before the AI was told anything about you',
    'What at least two reads agreed on', 'Something abnormal is visible. (3 of 3 reads)',
    'After contrast only a thin rim brightens; the centre does not. (2 of 3 reads)',
    'What the reads agreed the pictures did not settle', 'What varied between reads', 'In the AI’s own words',
    'Where: directly under the marker', 'What the AI is sure it saw',
    'A round area that is bright on the fluid-sensitive series.', 'Most likely explanation: a fluid-filled cyst',
    'Other possibilities: a solid lump; an inflamed tendon sheath', 'What it could not determine',
    'whether it connects to the joint', 'What the AI said was absent or normal', 'No stalk towards the joint is seen.',
    'Side could not be determined from these pictures', 'How this fits your record', 'Checked by BALM, not by the AI',
    'Your record places the problem on the palm side; the pictures alone did not show that.', 'What fits',
    'a lump that came up over two weeks fits a fluid-filled cyst', 'What conflicts, or was not shown by the pictures',
    'How soon the AI suggests being seen: within one to two weeks.', 'What the AI was shown from your record',
    'What the AI looked at', 'Read 1', 'SAG T1', 'Looked at pictures 6 to 14 of 20, around the skin marker.', 'Read 2', 'Read 3',
    'Not looked at: COR T1, COR T1 POST.', 'Between them the three reads looked at 2 of 4 series: 17 of 44 pictures',
    'This read took 8 calls to the AI', 'to review'];
  let at = -1;
  for (const part of order) {
    const next = text.indexOf(part, at + 1);
    assert.ok(next > at, `"${part}" is missing or out of order`);
    at = next;
  }
  assert.deepEqual(texts(drafts, 'h3'), ['What the pictures show', 'How this fits your record']);
  assert.equal(drafts.querySelectorAll('.im-verdict').length, 1);
  assert.equal(drafts.querySelectorAll('.im-record').length, 1);
  // no percentages, no table of findings with a basis, none of the two-read wording
  assert.doesNotMatch(text, /%|Seen in both reads|read twice|Not confirmed|history attached/);
  assert.equal(drafts.querySelectorAll('table').length, 0);
  // still an unreviewed AI draft: the flag, the note, the badge and the button to mark it
  assert.equal(drafts.querySelectorAll('.ai-flag').length, 1);
  assert.match(text, /AI draft — review before acting\. Not a diagnosis\./);
  assert.ok(drafts.querySelectorAll('button').some(b => b.textContent === 'Mark reviewed'));
  assert.match(drafts.querySelector('.ai-meta').textContent,
    /Sources: the pictures of each series looked at, your own record \(only after the verdict was stored\)/);
  handle.unmount();
});

test('nothing from the record sits under "What the pictures show", and no finding under the record', async () => {
  const { drafts, handle } = await openAiTab();
  const pictures = drafts.querySelector('.im-verdict').textContent;
  const record = drafts.querySelector('.im-record').textContent;
  assert.doesNotMatch(pictures.replace(NO_SIDE, ''), /palm|two weeks|within one to two weeks|Your record/);
  assert.doesNotMatch(record, /What the AI is sure it saw|bright on the fluid-sensitive|Most likely explanation/);
  assert.match(record, /This part can repeat your record back\. It does not change what the pictures showed\./);
  // BALM's own check is set off from the AI's words
  const notice = drafts.querySelector('.im-notice');
  assert.equal(notice.querySelector('.im-notice-head').textContent, 'Checked by BALM, not by the AI');
  assert.ok(notice.textContent.includes(NOTICE));
  handle.unmount();
});

test('a thing the AI saw can be opened on the picture the server showed it', async () => {
  const { drafts, handle } = await openAiTab();
  const items = drafts.querySelectorAll('.im-features')[0].querySelectorAll('li');
  assert.equal(items.length, 2);
  assert.match(items[0].textContent, /\(COR STIR, pictures 3 and 4 of 8\)/);
  const show = items[0].querySelector('button');
  assert.equal(show.getAttribute('aria-label'), 'Show COR STIR, picture 4');
  assert.equal(items[1].querySelector('button'), null, 'no picture was named for it: nothing to open');
  assert.match(items[1].textContent, /\(SAG T1\)/);
  handle.unmount();
});

test('what the AI looked at starts closed, and opens by itself when a turn was not answered', async () => {
  const closed = await openAiTab();
  const looked = closed.drafts.querySelectorAll('details').find(d => /What the AI looked at/.test(d.textContent));
  assert.equal(looked.open, false);
  assert.match(looked.textContent, /The AI’s working note at this step \(not part of the verdict\): Under the marker/);
  assert.match(looked.textContent, /Read 2: The AI said no further series would change its answer/);
  closed.handle.unmount();
  const failed = await openAiTab(detailWith((d) => {
    d.turns[2] = { ...d.turns[2], status: 'failed', reason: 'the AI took too long to answer', answer: '' };
  }));
  const open = failed.drafts.querySelectorAll('details').find(d => /What the AI looked at/.test(d.textContent));
  assert.equal(open.open, true);
  assert.match(open.textContent, /Not answered: the AI took too long to answer\./);
  failed.handle.unmount();
});

test('side words the AI used without orientation are called out; directions from the file are stated', async () => {
  const named = await openAiTab(detailWith((d) => { d.pictures_only.direction_words = ['dorsal', 'ulnar']; }));
  assert.match(named.drafts.querySelector('.im-verdict').textContent,
    /The AI still used these side words, which the pictures cannot support: dorsal, ulnar\. Do not rely on them\./);
  named.handle.unmount();
  const fromFile = await openAiTab(detailWith((d) => {
    d.orientation = { from_file: 'all', laterality: 'left',
      note: 'Directions come from the scan files, not from the AI.' };
    d.turns[0].directions = 'the right edge of each picture is toward the back of the body';
  }));
  const text = fromFile.drafts.textContent;
  assert.match(text, /Directions come from the scan files, not from the AI\./);
  assert.match(text, /Side of the body examined, from the scan file: left\./);
  assert.match(text, /Directions, from the scan file: the right edge of each picture is toward the back of the body\./);
  assert.doesNotMatch(text, /could not be determined/);
  fromFile.handle.unmount();
});

test('a draft without a reconciliation says why, and keeps what the pictures show', async () => {
  const { drafts, handle } = await openAiTab(detailWith((d) => {
    d.history = { attached: false, why_not: 'consent', text: '',
      note: 'Your record was not compared with the pictures: reading across cards needs the Swarm review consent, which is off.' };
    d.reconciliation = { status: 'not_run', reason: d.history.note, fits: [], conflicts: [], how_soon: '',
      why_that_soon: '', location_check: null };
  }));
  const record = drafts.querySelector('.im-record').textContent;
  assert.match(record, /needs the Swarm review consent, which is off\. To allow it, turn on “Run a Swarm review of my records”/);
  assert.doesNotMatch(record, /What fits|How soon|Checked by BALM|What the AI was shown from your record/);
  assert.match(drafts.querySelector('.im-verdict').textContent, /Most likely explanation: a fluid-filled cyst/);
  assert.match(drafts.querySelector('.ai-meta').textContent, /Sources: the pictures of each series looked at$/);
  handle.unmount();
});

test('a read that gave no verdict says so and shows what was looked at', async () => {
  const { drafts, handle } = await openAiTab(detailWith((d) => {
    d.status = 'empty';
    d.findings = [];
    d.pictures_only = { status: 'failed', reason: 'the AI’s answer was cut off before it finished' };
    d.history = { attached: false, why_not: 'no_verdict', text: '' };
    d.reconciliation = { status: 'not_run', location_check: null,
      reason: 'Your record was not brought in: without a verdict from the pictures alone there is nothing to hold it against.' };
  }));
  const pictures = drafts.querySelector('.im-verdict').textContent;
  assert.match(pictures, /The AI looked at the pictures but did not give a verdict: the AI’s answer was cut off before it finished\./);
  assert.doesNotMatch(pictures, /What the AI is sure it saw|Most likely/);
  assert.match(drafts.querySelector('.im-record').textContent, /nothing to hold it against/);
  assert.match(drafts.textContent, /What the AI looked at/);
  handle.unmount();
});

test('a reviewed threaded draft shows the reviewed badge and no button', async () => {
  const d = JSON.parse(JSON.stringify(DETAIL));
  d.ai_drafts[0].reviewed = true;
  const { drafts, handle } = await openAiTab(d);
  assert.match(drafts.textContent, /reviewed/);
  assert.ok(!drafts.querySelectorAll('button').some(b => b.textContent === 'Mark reviewed'));
  handle.unmount();
});

test('drafts from the two-read version and older open beside a threaded one exactly as before', async () => {
  const twoRead = { version: 2, label: 'aiDraft', status: 'ok', note: 'AI draft — review before acting. Not a diagnosis.',
    findings: [{ region: 'distal radius', finding: 'Bright lesion.', basis: 'both', slices: [2], series: 'se-2',
      series_name: 'COR STIR', frame_ref: { instance: 'se-2-in-2', frame: 0, series: 'se-2' } },
    { region: 'scaphoid', finding: 'Mass.', basis: 'history_only', slices: [], series: 'se-2', series_name: 'COR STIR' }],
    series: [{ series: 'se-2', name: 'COR STIR', pictures_total: 8, pictures_read: 8, status: 'read', findings: 2 }],
    coverage: { series_total: 4, series_read: 1, series_compared: 1, pictures_total: 44, pictures_read: 8 },
    history: { attached: true, why_not: '', text: 'This study: MRI ANKLE.' }, basis_method: 'rules-1' };
  const oldest = { label: 'aiDraft', status: 'ok', note: 'AI draft — review before acting. Not a diagnosis.',
    findings: [{ region: 'lunate', finding: 'Possible cyst.', confidence: 0.81, frames: [0] }] };
  const d = JSON.parse(JSON.stringify(DETAIL));
  d.ai_drafts.push({ id: 'ad-2', model: 'older', status: 'draft', reviewed: false, created: '2026-10-01T11:00:00+00:00', draft: twoRead },
    { id: 'ad-1', model: 'oldest', status: 'draft', reviewed: true, created: '2026-09-30T11:00:00+00:00', draft: oldest });
  const { drafts, handle } = await openAiTab(d);
  const [threaded, two, old] = drafts.querySelectorAll('.ai-draft');
  assert.match(threaded.textContent, /What the pictures show/);
  // the two-read draft: its own wording, groups and table, none of the threaded parts
  assert.match(two.textContent, /Read 1 of 4 series \(8 pictures\)\./);
  assert.match(two.textContent, /Each series was read twice/);
  assert.match(two.textContent, /Seen in both reads \(1\)/);
  assert.match(two.textContent, /Not confirmed between the two reads \(1\)/);
  assert.match(two.textContent, /What was attached from your record for the second read/);
  assert.equal(two.querySelectorAll('table').length, 2);
  assert.doesNotMatch(two.textContent, /What the pictures show|How this fits your record/);
  assert.match(two.querySelector('.ai-meta').textContent, /the pictures of each series read, your own record \(second read only\)/);
  // the oldest: one table, basis "Not recorded", no percentage
  assert.equal(old.querySelectorAll('table').length, 1);
  assert.match(old.textContent, /Possible cyst\./);
  assert.match(old.textContent, /Not recorded/);
  assert.doesNotMatch(old.textContent, /81|%|What the pictures show/);
  assert.match(old.querySelector('.ai-meta').textContent, /Sources: the pictures listed in the table/);
  handle.unmount();
});

test('asking for a draft: the turns are reported as they run, then the page says what the threaded draft holds', async () => {
  const jobs = [
    { status: 'running', progress: 5, stage: 'read1/3:locate:1:5:1' },
    { status: 'running', progress: 40, stage: 'read2/3:look:2:5:2' },
    { status: 'running', progress: 82, stage: 'read3/3:verdict' },
    { status: 'done', progress: 100, stage: 'done',
      result: { draft_id: 'ad-3', findings: 2, series_total: 4, series_read: 2, pictures_total: 44,
        pictures_read: 17, history: true, verdict: true, calls: 8, seconds: 161.4 } },
  ];
  const seen = [];
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.endsWith('/ai-read')) return { job_id: 'j-1' };
    if (path.startsWith('/api/imaging/jobs/')) return jobs.shift() || { status: 'done', result: { draft_id: 'ad-3' } };
    if (path.startsWith('/api/imaging/studies/st-1')) return DETAIL;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await openAiTab(DETAIL, { api });
  const status = root.querySelector('#im-ai-status');
  root.querySelector('#im-ai-run').click();
  seen.push(status.textContent);
  for (let i = 0; i < 200 && !/draft is ready/.test(status.textContent); i++) {
    await new Promise(r => setTimeout(r, 20));
    seen.push(status.textContent);
  }
  assert.equal(seen[0], 'The AI reads the pictures three times, one read after the other, so that the reads can be '
    + 'compared. Expect six to eight minutes…');
  assert.ok(seen.includes('Read 1 of 3: finding the area of concern in SAG T1 (picture turn 1 of up to 5)…'), seen.join(' | '));
  assert.ok(seen.includes('Read 2 of 3: the AI is looking at COR STIR (picture turn 2 of up to 5)…'));
  assert.ok(seen.includes('Read 3 of 3: the AI is giving its verdict from the pictures alone…'));
  assert.equal(status.textContent, 'The draft is ready: at least two of the three reads agreed on 6 points, and 1 point '
    + 'varied between reads. It was then compared with your record. Between them the three reads looked at 2 of 4 '
    + 'series: 17 of 44 pictures, in 4 picture turns. The AI sees a batch of pictures from each series it looks at, '
    + 'not every picture.');
  handle.unmount();
});

/* ---------------------------------------------------------------- agreement between reads */
test('agreement: what two reads agreed on, what they agreed was not settled, and what varied', () => {
  const a = tr.agreement(DRAFT.pictures_only);
  assert.deepEqual({ counted: a.counted, reads: a.reads, readsOk: a.readsOk, failed: a.failed },
    { counted: true, reads: 3, readsOk: 3, failed: [] });
  assert.deepEqual(a.agreed, [
    'Something abnormal is visible. (3 of 3 reads)',
    'It looks fluid-like. (2 of 3 reads)',
    'It is bright on the fluid-sensitive pictures. (3 of 3 reads)',
    'After contrast only a thin rim brightens; the centre does not. (2 of 3 reads)',
    'It looks most like a cyst (a fluid-filled sac). (2 of 3 reads)']);
  assert.deepEqual(a.unsettled, ['Swelling or fluid in the tissue around it: the AI could not tell. (2 of 3 reads)']);
  assert.deepEqual(a.varied, ['Its edges: well defined (1 read), ill defined (1 read), cannot tell (1 read).']);
  for (const line of [...a.agreed, ...a.unsettled, ...a.varied]) assert.doesNotMatch(line, /%|server wording/);
});

test('agreement: every value has plain words, and an unknown point falls back to its label', () => {
  const said = (name, value) => tr.agreement({ reads: 3, reads_ok: 3, fields: [field(name, 'A label', [[value, 2]])] });
  assert.deepEqual(said('enhancement', 'solid or centre').agreed, ['After contrast its centre, or a solid part of it, brightens. (2 of 3 reads)']);
  assert.deepEqual(said('enhancement', 'none').agreed, ['It does not brighten after contrast. (2 of 3 reads)']);
  assert.deepEqual(said('enhancement', 'not comparable').unsettled,
    ['What happens after contrast: before and after contrast could not be compared like-for-like. (2 of 3 reads)']);
  assert.deepEqual(said('fluid_bright', 'not shown').unsettled,
    ['Whether it is bright on the fluid-sensitive pictures: no pictures that could show it were looked at. (2 of 3 reads)']);
  assert.deepEqual(said('leading_kind', 'infection or abscess').agreed, ['It looks most like an infection or an abscess. (2 of 3 reads)']);
  assert.deepEqual(said('contents', 'mixed').agreed, ['It looks part fluid and part solid. (2 of 3 reads)']);
  assert.deepEqual(said('surrounding', 'no').agreed, ['The tissue around it looked unaffected in the pictures looked at. (2 of 3 reads)']);
  assert.deepEqual(said('texture', 'grainy').agreed, ['A label: grainy. (2 of 3 reads)']);
});

test('agreement: when the reads agree nothing is abnormal, the other points are not listed', () => {
  const a = tr.agreement({ reads: 3, reads_ok: 3, fields: [
    field('abnormal', 'Anything abnormal', [['no', 3]]), field('contents', 'Contents', [['cannot tell', 3]]),
    field('margins', 'Margins', [['well defined', 1], ['cannot tell', 2]])] });
  assert.deepEqual([a.agreed, a.unsettled, a.varied],
    [['Nothing abnormal is visible in the pictures looked at. (3 of 3 reads)'], [], []]);
});

test('agreement: fewer than three successful reads are said as such; one read confirms nothing', () => {
  const two = { ...DRAFT.pictures_only, reads_ok: 2, failed_reads: [{ read: 3, reason: 'the AI took too long to answer' }],
    fields: [field('abnormal', 'Anything abnormal', [['yes', 2]], 2),
      field('enhancement', 'Enhancement after contrast', [['thin rim only', 1], ['solid or centre', 1]], 2)] };
  const a = tr.agreement(two);
  assert.deepEqual(a.agreed, ['Something abnormal is visible. (2 of 2 reads)']);
  assert.deepEqual(a.varied, ['What happens after contrast: thin rim only (1 read), solid or centre (1 read).']);
  assert.deepEqual(a.failed, ['Read 3 gave no verdict: the AI took too long to answer.']);
  assert.match(tr.verdictNote(two), /Only two of the three reads gave a verdict\./);
  const one = { ...DRAFT.pictures_only, reads_ok: 1, chosen_read: 3,
    fields: [field('abnormal', 'Anything abnormal', [['yes', 1]], 1), field('leading_kind', 'Leading kind', [['solid mass', 1]], 1),
      field('margins', 'Margins', [['cannot tell', 1]], 1)] };
  const b = tr.agreement(one);
  assert.deepEqual([b.agreed, b.unsettled], [[], []]);
  assert.deepEqual(b.varied, ['Something abnormal is visible.', 'It looks most like a solid mass.', 'Its edges: the AI could not tell.']);
  assert.match(tr.verdictNote(one), /Only one of the three reads gave a verdict, so nothing below was confirmed by a second read\./);
  assert.equal(tr.ownWordsNote(one), 'These are the words of read 3, the one read that gave a verdict.');
});

test('how the verdict was made is said once, and whose words follow', () => {
  assert.equal(tr.verdictNote(DRAFT.pictures_only), 'The AI read the pictures three times, each time from scratch, because '
    + 'one read of the same pictures can come out differently from the next. BALM counted where the reads agree; it did '
    + 'not ask the AI to choose between them. It was stored before the AI was told anything about you, and nothing after '
    + 'that changed it.');
  assert.equal(tr.ownWordsNote(DRAFT.pictures_only), 'These are the words of read 2, the read that matched the others on the most points.');
  // a draft from one read, with or without fixed points
  const single = { reads: 1, reads_ok: 1, chosen_read: 1, fields: [field('abnormal', 'Anything abnormal', [['yes', 1]], 1)] };
  for (const v of [single, { status: 'ok', abnormal: 'yes' }]) {
    assert.equal(tr.verdictNote(v), 'This is the AI’s verdict from the pictures alone. It was stored before the AI was told '
      + 'anything about you, and nothing after that changed it.');
    assert.equal(tr.ownWordsNote(v), '');
  }
  assert.equal(tr.agreement({ status: 'ok', abnormal: 'yes' }).counted, false);
  assert.equal(tr.agreement(null).counted, false);
});

test('a running read of several says which read it is; a single read does not', () => {
  const study = { series: SERIES };
  const at = (stage) => tr.threadStageText({ stage }, study);
  assert.equal(at('read1/3:locate:1:5:1'), 'Read 1 of 3: finding the area of concern in SAG T1 (picture turn 1 of up to 5)…');
  assert.equal(at('read2/3:look:3:5:4'), 'Read 2 of 3: the AI is looking at COR T1 POST (picture turn 3 of up to 5)…');
  assert.equal(at('read2/3:choose:3:5'), 'Read 2 of 3: the AI is choosing which series to look at next…');
  assert.equal(at('read3/3:verdict'), 'Read 3 of 3: the AI is giving its verdict from the pictures alone…');
  assert.equal(at('read3/3:look:1:1'), 'Read 3 of 3: the AI is looking at the pictures…');
  assert.equal(at('read1/1:look:2:5:2'), 'The AI is looking at COR STIR (picture turn 2 of up to 5)…');
  assert.equal(at('read1/1:verdict'), 'The AI is giving its verdict from the pictures alone…');
  for (const other of ['read1/3:record', 'read:2:13:history', 'read1/3:']) assert.equal(at(other), '');
});

test('what was looked at is grouped by read, each with what that read concluded', () => {
  const groups = tr.readGroups({ series: SERIES }, DRAFT);
  assert.deepEqual(groups.map((g) => [g.read, g.summary, g.turns.length]), [
    [1, 'Its verdict: an enhancing solid mass.', 1], [2, 'Its verdict: a fluid-filled cyst.', 2],
    [3, 'Its verdict: a cyst with a thin wall.', 1]]);
  const lost = tr.readGroups({ series: SERIES }, { ...DRAFT, reads: [DRAFT.reads[0],
    { read: 2, status: 'failed', reason: 'the AI was not available' }], turns: DRAFT.turns.slice(0, 1) });
  assert.deepEqual(lost.map((g) => [g.read, g.summary, g.turns.length]), [
    [1, 'Its verdict: an enhancing solid mass.', 1], [2, 'It gave no verdict: the AI was not available.', 0]]);
  // a turn records what happened when the AI was offered a like-for-like pair
  const [turn] = tr.turnLines({ series: SERIES }, { turns: [{ ...DRAFT.turns[0],
    pairing: 'The AI first asked for series 3 (COR T1 DIXON POST A). BALM told it a before-and-after comparison there '
      + 'would not be like-for-like and offered series 5; the AI chose series 5 instead.' }] });
  assert.match(turn.lines[turn.lines.length - 1], /^The AI first asked for series 3 .* the AI chose series 5 instead\.$/);
  assert.deepEqual(tr.readGroups({ series: SERIES }, {}), []);
});

test('the tab leads with what two reads agreed on and sets what varied apart, with its warning', async () => {
  const { drafts, handle } = await openAiTab();
  const pictures = drafts.querySelector('.im-verdict');
  assert.deepEqual(texts(pictures, 'h4').slice(0, 4), ['What at least two reads agreed on',
    'What the reads agreed the pictures did not settle', 'What varied between reads', 'In the AI’s own words']);
  assert.deepEqual(texts(pictures.querySelector('.im-agreed-points'), 'li'), tr.agreement(DRAFT.pictures_only).agreed);
  const varied = pictures.querySelector('.im-varied');
  assert.equal(varied.querySelector('.im-caution').textContent, tr.VARIED_NOTE);
  assert.match(tr.VARIED_NOTE, /Disagreement between reads means the pictures were hard for the AI to read here/);
  assert.deepEqual(texts(varied, 'li'), ['Its edges: well defined (1 read), ill defined (1 read), cannot tell (1 read).']);
  // what varied is not among the agreed points, and the one read that differed does not lead
  assert.doesNotMatch(pictures.querySelector('.im-agreed-points').textContent, /edges|solid mass/);
  assert.match(pictures.textContent, /These are the words of read 2, the read that matched the others on the most points\./);
  assert.doesNotMatch(pictures.textContent, /The AI saw something abnormal\.|%/);
  // each read is listed with what it concluded
  const looked = drafts.querySelectorAll('details').find((d) => /What the AI looked at/.test(d.textContent));
  assert.deepEqual(texts(looked, '.im-read-head'), ['Read 1', 'Read 2', 'Read 3']);
  assert.match(looked.textContent, /Its verdict: an enhancing solid mass\./);
  handle.unmount();
});

test('the tab with one or two successful reads says so and shows what there is', async () => {
  const two = await openAiTab(detailWith((d) => {
    d.pictures_only.reads_ok = 2;
    d.pictures_only.failed_reads = [{ read: 3, reason: 'the AI took too long to answer' }];
    d.pictures_only.fields = [field('abnormal', 'Anything abnormal', [['yes', 2]], 2),
      field('leading_kind', 'Leading kind', [['cyst-like', 1], ['solid mass', 1]], 2)];
  }));
  const text = two.drafts.querySelector('.im-verdict').textContent;
  assert.match(text, /Only two of the three reads gave a verdict\./);
  assert.match(text, /Read 3 gave no verdict: the AI took too long to answer\./);
  assert.match(text, /Something abnormal is visible\. \(2 of 2 reads\)/);
  assert.match(text, /What kind of thing it most looks like: cyst-like \(1 read\), solid mass \(1 read\)\./);
  two.handle.unmount();
  const one = await openAiTab(detailWith((d) => {
    d.pictures_only.reads_ok = 1;
    d.pictures_only.chosen_read = 1;
    d.pictures_only.fields = [field('abnormal', 'Anything abnormal', [['yes', 1]], 1),
      field('leading_kind', 'Leading kind', [['solid mass', 1]], 1)];
  }));
  const pictures = one.drafts.querySelector('.im-verdict');
  assert.match(pictures.textContent, /Only one of the three reads gave a verdict, so nothing below was confirmed by a second read\./);
  assert.deepEqual(texts(pictures, 'h4')[0], 'From the one read that gave a verdict');
  assert.match(pictures.textContent, /It looks most like a solid mass\./);
  assert.doesNotMatch(pictures.textContent, /What at least two reads agreed on|What varied between reads|of 1 read/);
  assert.equal(pictures.querySelector('.im-agreed-points'), null);
  one.handle.unmount();
});

test('a threaded draft from one read without fixed points still opens with the AI’s own words', async () => {
  const { drafts, handle } = await openAiTab(detailWith((d) => {
    for (const key of ['reads', 'reads_ok', 'chosen_read', 'fields', 'failed_reads']) delete d.pictures_only[key];
    delete d.reads;
    d.turns = d.turns.slice(1, 3).map((t) => { const { read, ...rest } = t; return rest; });
    delete d.coverage.reads;
  }));
  const pictures = drafts.querySelector('.im-verdict');
  assert.match(pictures.textContent, /This is the AI’s verdict from the pictures alone\./);
  assert.match(pictures.textContent, /The AI saw something abnormal\./);
  assert.match(pictures.textContent, /Most likely explanation: a fluid-filled cyst/);
  assert.doesNotMatch(pictures.textContent, /reads agreed|varied between reads|In the AI’s own words/);
  const looked = drafts.querySelectorAll('details').find((d) => /What the AI looked at/.test(d.textContent));
  assert.equal(looked.querySelectorAll('.im-read-head').length, 0, 'one read: no read headings');
  assert.match(drafts.textContent, /Looked at 2 of 4 series: 17 of 44 pictures, in 2 picture turns\./);
  handle.unmount();
});
