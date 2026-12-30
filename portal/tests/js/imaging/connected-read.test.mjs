/* ERRATA E18 — the connected image read on the page: which read reported each
 * finding (in plain words, no percentages), what the read covered, what was
 * attached, drafts stored before the change, and the running read's stage. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const core = await import('../../../static/lanes/imaging/viewer-core.js');
const { h, ui } = kit;
const {
  basisText, basisDetail, coverageText, historyText, seriesReadLines, findingWhere, readStageText, jobErrorText,
} = core;

const SERIES = [
  { id: 'se-1', series_uid: '2.25.2', series_number: 1, modality: 'MR', desc: 'COR T2 STIR', frame_count: 6,
    instance_count: 6, rows: 48, cols: 48, photometric: 'MONOCHROME2', presets: [],
    instances: [1, 2, 3, 4, 5, 6].map(n => ({ id: `in-${n}`, frames: 1 })) },
  { id: 'se-2', series_uid: '2.25.3', series_number: 2, modality: 'MR', desc: 'AX T1', frame_count: 2,
    instance_count: 2, rows: 48, cols: 48, photometric: 'MONOCHROME2', presets: [],
    instances: [{ id: 'in-7', frames: 1 }, { id: 'in-8', frames: 1 }] },
];
const DRAFT = {
  version: 2, label: 'aiDraft', status: 'ok', note: 'AI draft — review before acting. Not a diagnosis.',
  findings: [
    { region: 'distal radius', finding: 'Bright lesion with a sharp margin.', basis: 'both',
      with_history: 'Lesion as the history describes.', slices: [2, 3, 4], series: 'se-1', series_name: 'COR T2 STIR',
      frame_ref: { instance: 'in-3', frame: 0, series: 'se-1' } },
    { region: 'scaphoid', finding: 'Mass at the place the history names.', basis: 'history_only',
      other_read_said: 'Normal marrow.', also_without_history: ['AX T1'], slices: [6], series: 'se-1',
      series_name: 'COR T2 STIR', frame_ref: { instance: 'in-6', frame: 0, series: 'se-1' } },
    { region: 'triquetrum', finding: 'Tiny cyst.', basis: 'pictures_only', slices: [], series: 'se-2',
      series_name: 'AX T1' },
  ],
  series: [
    { series: 'se-1', name: 'COR T2 STIR', modality: 'MR', plane: 'coronal', pictures_total: 6, pictures_read: 6,
      status: 'read', reason: '', normal_without_history: false, normal_with_history: false, limits: '',
      limits_with_history: 'contrast uptake', findings: 2 },
    { series: 'se-2', name: 'AX T1', modality: 'MR', plane: 'axial', pictures_total: 2, pictures_read: 2,
      status: 'read', reason: '', normal_without_history: false, normal_with_history: true, limits: '', findings: 1 },
  ],
  coverage: { series_total: 2, series_read: 2, series_compared: 2, pictures_total: 8, pictures_read: 8,
    series_cap: 16, pictures_cap: 40 },
  history: { attached: true, why_not: '', sections: ['this study', 'visits'], chars: 60,
    text: 'This study: MRI ANKLE LT with and without CONTRAST.\nVisits near the study date:\n- 2026-09-22: ankle pain',
    note: 'Each series was read twice.' },
  basis_method: 'rules-1',
};
const DETAIL = {
  id: 'st-1', study_uid: '2.25.1', study_date: '2026-10-01', modalities: ['MR'], series_count: 2,
  instance_count: 8, frame_count: 8, desc: 'MRI ANKLE LT W WO CONTRAST', body_part: 'ANKLE', series: SERIES,
  notes: [], concordances: [],
  ai_drafts: [{ id: 'ad-1', model: 'chat-model-longctx', status: 'draft', reviewed: false,
    created: '2026-10-02T11:00:00+00:00', draft: DRAFT }],
};
const LIST = { studies: [{ id: 'st-1', study_date: '2026-10-01', modalities: ['MR'], body_part: 'ANKLE',
  series_count: 2, instance_count: 8, frame_count: 8, pending_drafts: 1 }] };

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

test('a link from another card opens that study in the viewer; one that is gone leaves the list', async () => {
  const mountWith = async (open) => {
    const calls = [];
    const api = async (path) => {
      calls.push(path);
      if (path === '/api/imaging/studies') return LIST;
      if (path.startsWith('/api/imaging/studies/st-1')) return DETAIL;
      throw new Error('unexpected api path ' + path);
    };
    const said = [];
    const ctx = { api, upload: async () => ({}), h, ui: { ...ui, toast: (text, tone) => said.push([text, tone]) },
      user: { id: 'u1', role: 'member' }, route: 'imaging', params: {}, nav: () => {}, open };
    const root = h('div');
    const handle = page.mount(root, ctx);
    await new Promise(r => setTimeout(r, 15));
    return { root, handle, calls, said };
  };
  const realToast = ui.toast;
  const toasts = [];
  ui.toast = (text, tone) => { toasts.push([text, tone]); };
  try {
    const linked = await mountWith({ type: 'study', id: 'st-1' });
    assert.equal(linked.handle.state.view, 'viewer');
    assert.equal(linked.handle.state.study.id, 'st-1');
    assert.ok(linked.root.querySelector('#im-tab-ai'), 'the study is open, with its tabs');
    assert.ok(linked.calls.includes('/api/imaging/studies/st-1'));
    assert.deepEqual(toasts, []);
    linked.handle.unmount();

    const gone = await mountWith({ type: 'study', id: 'st-gone' });
    assert.equal(gone.handle.state.view, 'list');
    assert.equal(gone.root.querySelectorAll('.card button.btn-primary').length, 1, 'the list is still there');
    assert.ok(!gone.calls.some((p) => p.includes('st-gone')), 'nothing is asked for a study that is not listed');
    assert.deepEqual(toasts, [['That study could not be opened. It may have been deleted.', 'hold']]);
    gone.handle.unmount();

    for (const open of [{ type: 'visit', id: 'st-1' }, null, undefined, 'study:st-1']) {
      const plain = await mountWith(open);
      assert.equal(plain.handle.state.view, 'list', JSON.stringify(open));
      assert.deepEqual(plain.calls, ['/api/imaging/studies']);
      plain.handle.unmount();
    }
    assert.equal(toasts.length, 1);
  } finally { ui.toast = realToast; }
});

/* ---------------------------------------------------------------- words */
test('the basis is said in plain words; a missing or unknown one is "Not recorded"', () => {
  assert.equal(basisText('both'), 'Seen with and without your history');
  assert.equal(basisText('history_only'), 'Only seen when your history was attached');
  assert.equal(basisText('pictures_only'), 'Only seen without your history');
  assert.match(basisText('not_compared'), /pictures alone; no second read/);
  for (const v of [undefined, null, '', 'certain', 0.97]) assert.equal(basisText(v), 'Not recorded');
});

test('under a finding: what the other read wrote, and where else the area was flagged', () => {
  assert.deepEqual(basisDetail(DRAFT.findings[0]), ['With your history attached, the AI wrote: Lesion as the history describes.']);
  assert.deepEqual(basisDetail(DRAFT.findings[1]), [
    'Without your history, the AI wrote about the same place: Normal marrow.',
    'Without your history, the AI flagged the same area in: AX T1.']);
  assert.deepEqual(basisDetail({ basis: 'pictures_only', other_read_said: 'A fracture.' }),
    ['With your history attached, the AI wrote about the same place: A fracture.']);
  assert.deepEqual(basisDetail(DRAFT.findings[2]), []);
  assert.deepEqual(basisDetail({ finding: 'old', confidence: 0.9 }), []);
  assert.deepEqual(basisDetail(null), []);
});

test('coverage: every series, some series, sampled pictures, nothing', () => {
  const cov = (c) => coverageText({ coverage: c });
  assert.equal(cov({ series_total: 13, series_read: 13, pictures_total: 358, pictures_read: 358 }),
    'Read 13 series, 358 pictures.');
  assert.equal(cov({ series_total: 13, series_read: 9, pictures_total: 358, pictures_read: 240 }),
    'Read 9 of 13 series (240 pictures).');
  assert.equal(cov({ series_total: 2, series_read: 2, pictures_total: 90, pictures_read: 80 }),
    'Read 2 series, 80 of 90 pictures. A long series is sampled evenly along its length.');
  assert.equal(cov({ series_total: 3, series_read: 0, pictures_total: 9, pictures_read: 0 }),
    'The AI could not read any of the 3 series in this study.');
  assert.equal(cov({ series_total: 1, series_read: 1, pictures_total: 1, pictures_read: 1 }), 'Read 1 series, 1 picture.');
  // a finished job's result has the same fields
  assert.equal(coverageText({ findings: 2, series_total: 13, series_read: 13, pictures_total: 358, pictures_read: 358 }),
    'Read 13 series, 358 pictures.');
  // a draft from before the change, or a job result without them, says nothing
  for (const v of [null, {}, { findings: [] }, { ok: 1 }]) assert.equal(coverageText(v), '');
});

test('how the draft was made: two reads, or the pictures alone and why', () => {
  assert.match(historyText(DRAFT), /read twice: once from the pictures alone, and once with your own record attached/);
  assert.doesNotMatch(historyText(DRAFT), /did not finish/);
  const partial = { ...DRAFT, coverage: { ...DRAFT.coverage, series_compared: 1 } };
  assert.match(historyText(partial), /For 1 series the second read did not finish, so its findings could not be compared/);
  const consent = historyText({ history: { attached: false, why_not: 'consent' } });
  assert.match(consent, /read from the pictures alone/);
  assert.match(consent, /turn on “Run a Swarm review of my records” under Account → Consents/);
  assert.match(historyText({ history: { attached: false, why_not: 'nothing' } }), /nothing in your record to attach/);
  assert.equal(historyText({ findings: [] }), '', 'a draft from before the change says nothing here');
});

test('series by series: what was read, and what was not and why', () => {
  const study = { series: SERIES };
  const draft = { series: [
    ...DRAFT.series,
    { series: 'se-3', name: 'SAG PD', pictures_total: 30, pictures_read: 0, status: 'unread',
      reason: 'the AI took too long to answer', findings: 0 },
    { series: 'se-4', name: 'LOC', pictures_total: 3, pictures_read: 0, status: 'skipped',
      reason: 'one read covers the first 16 series of a study', findings: 0 },
    { series: 'se-5', name: 'AX T2', pictures_total: 80, pictures_read: 40, status: 'read_without_history',
      reason: 'the read with the record attached failed: the AI was not available',
      normal_without_history: true, findings: 0 },
    null, 'junk',
  ] };
  assert.deepEqual(seriesReadLines(study, draft), [
    { name: 'COR T2 STIR', read: true, text: '6 pictures read; 2 findings; the AI could not judge: contrast uptake.' },
    { name: 'AX T1', read: true, text: '2 pictures read; 1 finding.' },
    { name: 'SAG PD', read: false, text: 'Not read: the AI took too long to answer.' },
    { name: 'LOC', read: false, text: 'Not read: one read covers the first 16 series of a study.' },
    { name: 'AX T2', read: true, text: '40 of 80 pictures read; looked normal to the AI; not compared: the read with the record attached failed: the AI was not available.' },
  ]);
  assert.deepEqual(seriesReadLines(study, { findings: [] }), []);
});

test('where a finding is: pictures the server sent, never a row id', () => {
  const study = { series: SERIES.map((s) => ({ ...s, frames: s.frame_count })) };
  assert.equal(findingWhere(study, DRAFT.findings[0]).text, 'COR T2 STIR, pictures 2, 3 and 4 of 6');
  assert.equal(findingWhere(study, DRAFT.findings[0]).ref.index, 2);
  assert.equal(findingWhere(study, DRAFT.findings[1]).text, 'COR T2 STIR, picture 6 of 6');
  assert.equal(findingWhere(study, { ...DRAFT.findings[0], slices: [1, 2, 3, 4, 5, 6] }).text,
    'COR T2 STIR, pictures 1 to 6 of 6');
  const noPictures = findingWhere(study, DRAFT.findings[2]);
  assert.equal(noPictures.text, 'AX T1 (the AI did not say which pictures)');
  assert.equal(noPictures.ref, null);
  assert.equal(findingWhere(study, { finding: 'x' }).text, 'Not recorded');
});

test('a running read says which series it is on', () => {
  assert.equal(readStageText({ stage: 'read:4:13:pictures', progress: 31 }), 'Reading series 4 of 13, from the pictures alone…');
  assert.equal(readStageText({ stage: 'read:4:13:history', progress: 34 }), 'Reading series 4 of 13, with your history attached…');
  assert.equal(readStageText({ stage: 'context', progress: 3 }), 'Gathering your record for the second read…');
  assert.equal(readStageText({ stage: 'save', progress: 95 }), 'Saving the draft…');
  assert.equal(readStageText({ progress: 12 }), 'The AI is looking at the pictures… 12%');
  assert.equal(readStageText({ stage: 'read:x:y:z' }), 'The AI is looking at the pictures… 0%');
  assert.equal(jobErrorText('ValueError: no pictures to read'), 'This study has no pictures the AI could look at.');
});

/* ---------------------------------------------------------------- page */
test('the draft says which read each finding came from (by its group) and has no percentage column', async () => {
  const { handle, drafts } = await openAiTab();
  const text = drafts.textContent;
  // the heading above each table carries the basis, so the tables have no basis column
  for (const table of drafts.querySelectorAll('table')) {
    assert.deepEqual([...table.querySelectorAll('th')].map(th => th.textContent),
      ['Where', 'What the AI noticed', 'Pictures it looked at']);
  }
  assert.equal(drafts.querySelectorAll('td.im-basis').length, 0);
  assert.doesNotMatch(text, /How sure|%|NaN/);
  const said = [...drafts.querySelectorAll('h3'), ...drafts.querySelectorAll('h4')].map(x => x.textContent);
  assert.deepEqual(said, ['Seen in both reads (1)', 'Only seen when your history was attached (1)',
    'Only seen without your history (1)']);
  assert.match(text, /With your history attached, the AI wrote: Lesion as the history describes\./);
  assert.match(text, /Without your history, the AI wrote about the same place: Normal marrow\./);
  assert.match(text, /Without your history, the AI flagged the same area in: AX T1\./);
  assert.match(text, /AI draft — review before acting/, 'still labelled an unreviewed AI draft');
  assert.match(text, /to review/);
  assert.doesNotMatch(text, /history_only|pictures_only|rules-1|se-1|in-3/);
  handle.unmount();
});

test('the draft says what was read, how, and what was attached from the record', async () => {
  const { handle, drafts } = await openAiTab();
  const text = drafts.textContent;
  assert.match(text, /Read 2 series, 8 pictures\./);
  assert.match(text, /Each series was read twice: once from the pictures alone, and once with your own record attached/);
  assert.match(text, /What was read, series by series/);
  assert.match(text, /COR T2 STIR — 6 pictures read; 2 findings/);
  assert.match(text, /What was attached from your record for the second read/);
  assert.match(text, /This study: MRI ANKLE LT with and without CONTRAST\./);
  assert.match(text, /Sources: the pictures of each series read, your own record \(second read only\)/);
  const details = [...drafts.querySelectorAll('details.im-read-detail')];
  assert.equal(details.length, 2);
  assert.equal(details[0].getAttribute('open'), null, 'everything was read: the list starts closed');
  handle.unmount();
});

test('Show opens the picture the server sent; a finding without pictures has no Show', async () => {
  const { root, handle, drafts } = await openAiTab();
  assert.match(drafts.textContent, /COR T2 STIR, pictures 2, 3 and 4 of 6/);
  assert.match(drafts.textContent, /AX T1 \(the AI did not say which pictures\)/);
  const shows = drafts.querySelectorAll('.im-show');
  assert.equal(shows.length, 2);
  shows[1].click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(root.querySelector('#im-sec-view').hidden, false, 'Show opens the Look tab');
  assert.equal(handle.state.pane.index, 5, 'on picture 6 of the series');
  handle.unmount();
});

test('series that were not read are named and the list starts open', async () => {
  const detail = detailWith((draft) => {
    draft.series[1] = { ...draft.series[1], status: 'unread', pictures_read: 0, findings: 0,
      reason: 'the AI took too long to answer' };
    draft.coverage = { ...draft.coverage, series_read: 1, series_compared: 1, pictures_read: 6 };
    draft.findings = draft.findings.slice(0, 2);
  });
  const { handle, drafts } = await openAiTab(detail);
  assert.match(drafts.textContent, /Read 1 of 2 series \(6 pictures\)\./);
  assert.match(drafts.textContent, /AX T1 — Not read: the AI took too long to answer\./);
  assert.notEqual(drafts.querySelector('details.im-read-detail').getAttribute('open'), null);
  assert.equal(drafts.querySelector('details.im-unconfirmed').getAttribute('open'), null,
    'the unconfirmed findings stay closed all the same');
  handle.unmount();
});

test('a read from the pictures alone says so, and why, and has no attached record', async () => {
  const detail = detailWith((draft) => {
    draft.history = { attached: false, why_not: 'consent', sections: [], chars: 0, text: '' };
    draft.coverage.series_compared = 0;
    draft.findings = draft.findings.map(f => ({ region: f.region, finding: f.finding, slices: f.slices,
      series: f.series, basis: 'not_compared' }));
  });
  const { handle, drafts } = await openAiTab(detail);
  const text = drafts.textContent;
  assert.match(text, /This draft was read from the pictures alone\. Your record was not attached/);
  assert.match(text, /Run a Swarm review of my records/);
  assert.doesNotMatch(text, /What was attached from your record/);
  assert.match(text, /Sources: the pictures of each series read/);
  assert.doesNotMatch(text, /second read only/);
  // one read: nothing could be confirmed, and the page does not claim two reads disagreed
  assert.equal(drafts.querySelector('.im-agreed').textContent,
    'Seen in both readsNo series got a second read, so no finding could be confirmed.');
  assert.doesNotMatch(text, /did not agree|between the two reads/);
  const rest = drafts.querySelector('details.im-unconfirmed');
  assert.equal(rest.getAttribute('open'), null);
  assert.equal(rest.querySelector('summary').textContent, 'Not confirmed by a second read (3)');
  assert.deepEqual([...rest.querySelectorAll('h4')].map(x => x.textContent),
    ['From a series that was read once, with no second read to compare with (3)']);
  assert.equal(rest.querySelectorAll('tbody tr').length, 3);
  handle.unmount();
});

test('a connected draft with nothing found, or nothing read, says which', async () => {
  let page1 = await openAiTab(detailWith((draft) => { draft.findings = []; }));
  assert.match(page1.drafts.textContent, /The AI reported no abnormal findings in the series it read\./);
  page1.handle.unmount();
  page1 = await openAiTab(detailWith((draft) => {
    draft.findings = []; draft.status = 'empty';
    draft.coverage = { ...draft.coverage, series_read: 0, series_compared: 0, pictures_read: 0 };
    draft.series = draft.series.map(s => ({ ...s, status: 'unread', pictures_read: 0, findings: 0,
      reason: 'the AI answered, but not in a form BALM could read' }));
  }));
  const text = page1.drafts.textContent;
  assert.match(text, /The AI could not read any of the 2 series in this study\./);
  assert.match(text, /so there are no findings\. The list below says why\./);
  assert.match(text, /Not read: the AI answered, but not in a form BALM could read\./);
  page1.handle.unmount();
});

test('a draft stored before this change still opens: basis "Not recorded", no percentage', async () => {
  const detail = detailWith((draft, d) => {
    d.ai_drafts[0].model = 'a small local model';
    d.ai_drafts[0].draft = { label: 'aiDraft', note: 'AI draft — review before acting. Not a diagnosis.', status: 'ok',
      findings: [{ region: 'distal radius', finding: 'Comminuted fracture with dislocation', confidence: 0.98,
        frames: [0], frame_ref: { instance: 'in-3', frame: 0, series: 'se-1' } }],
      key_frames: [{ instance: 'in-3', frame: 0, series: 'se-1', modality: 'MR', parse_status: 'ok' }] };
  });
  const { handle, drafts } = await openAiTab(detail);
  const text = drafts.textContent;
  assert.match(text, /Comminuted fracture with dislocation/);
  assert.deepEqual([...drafts.querySelectorAll('td.im-basis')].map(td => td.textContent), ['Not recorded']);
  // as before: one table with the basis column, no groups, nothing folded away
  assert.deepEqual([...drafts.querySelectorAll('th')].map(th => th.textContent),
    ['Where', 'What the AI noticed', 'Seen with or without your history', 'Pictures it looked at']);
  assert.equal(drafts.querySelectorAll('table').length, 1);
  assert.equal(drafts.querySelectorAll('.im-agreed').length + drafts.querySelectorAll('.im-unconfirmed').length, 0);
  assert.doesNotMatch(text, /Seen in both reads|Not confirmed|did not agree|less reliable/);
  assert.doesNotMatch(text, /98|%|0\.98|NaN|undefined/);
  assert.match(text, /COR T2 STIR, picture 3 of 6/);
  assert.match(text, /Sources: the pictures listed in the table/);
  assert.doesNotMatch(text, /Read \d+ series|read twice|What was read/);
  assert.equal(drafts.querySelectorAll('details').length, 0);
  handle.unmount();
});

test('the tab explains the read in plain words and a running read reports its series', async () => {
  const jobs = [
    { status: 'running', progress: 20, stage: 'read:2:13:history' },
    { status: 'done', progress: 100, stage: 'done',
      result: { draft_id: 'ad-1', findings: 3, series_total: 13, series_read: 13, pictures_total: 358,
        pictures_read: 358, history: true } },
  ];
  const seen = [];
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.endsWith('/ai-read')) return { job_id: 'j-1' };
    if (path.startsWith('/api/imaging/jobs/')) return jobs.shift() || jobs[0];
    if (path.startsWith('/api/imaging/studies/st-1')) return DETAIL;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await openAiTab(DETAIL, { api });
  const intro = root.querySelector('#im-sec-ai')?.textContent || root.textContent;
  // ERRATA E19: the card describes the threaded read; a draft the two-read version stored still says how IT was made
  assert.match(intro, /looks at this study in one conversation\. It starts with one series, then chooses which series to look at next/);
  // the AI runs on the operator's own computers, not "on this server" (consent text, 2026-11-10)
  assert.match(intro, /BALM’s built-in AI looks at this study in one conversation/);
  assert.doesNotMatch(intro, /AI on this server/);
  assert.match(intro, /does all of this three times, each time from scratch, and BALM counts where the three reads agree/);
  assert.match(intro, /That agreed verdict is stored as it is\. Only afterwards is the AI shown your own record/);
  assert.match(intro, /The AI cannot tell left from right in the pictures: directions come from the scan file, or are not named at all/);
  assert.doesNotMatch(intro, /one picture from the middle|up to three series|goes through every series|up to 40 pictures/);
  assert.match(root.querySelector('#im-drafts').textContent, /Each series was read twice: once from the pictures alone/);
  const status = root.querySelector('#im-ai-status');
  root.querySelector('#im-ai-run').click();
  for (let i = 0; i < 60 && !/draft is ready/.test(status.textContent); i++) {
    seen.push(status.textContent);
    await new Promise(r => setTimeout(r, 20));
  }
  assert.ok(seen.some(t => /Reading series 2 of 13, with your history attached…/.test(t)), seen.join(' | '));
  // the line counts the draft the way the page shows it (it said "3 findings to review below")
  assert.equal(status.textContent,
    'The draft is ready: 1 finding seen in both reads, 2 not confirmed. Read 13 series, 358 pictures.');
  handle.unmount();
});

/* ---------------------------------------------------------------- groups (E18 follow-up)
 * Agreement between the two reads is the useful signal: on a real 13-series study
 * they agreed on 4 of 41 findings and the rest were mostly things that are not
 * there. The findings both reads reported lead; every other finding sits in one
 * closed section, grouped by the read it came from. Invented findings throughout. */
const { groupFindings, draftReadyText, UNCONFIRMED_NOTE } = page;

function finding(basis, n, extra = {}) {
  return { region: `invented site ${basis || 'none'} ${n}`, finding: `Invented finding ${basis || 'none'} ${n}.`,
    slices: [], series: 'se-2', series_name: 'AX T1', ...(basis ? { basis } : {}), ...extra };
}
// The shape of the real MRI draft: 41 findings in series order, 4 of them reported by both reads.
function bigDraftFindings() {
  const out = [];
  for (let i = 0; i < 19; i++) { out.push(finding('history_only', i)); if (i < 18) out.push(finding('pictures_only', i)); }
  [2, 9, 23, 40].forEach((at, n) => out.splice(at, 0, finding('both', n)));
  return out;
}

test('grouping: both first, then history-only, pictures-only, read-once and unrecorded, each in the draft’s order', () => {
  const findings = [finding('pictures_only', 0), finding('both', 0), finding('not_compared', 0), finding('history_only', 0),
    finding('', 0), finding('both', 1), finding('pictures_only', 1), { ...finding('', 1), basis: 'certain' }];
  const g = groupFindings({ findings, coverage: { series_compared: 2 } });
  assert.equal(g.grouped, true);
  assert.equal(g.compared, true);
  assert.deepEqual(g.both.map(f => f.finding), ['Invented finding both 0.', 'Invented finding both 1.']);
  assert.equal(g.unconfirmed, 6);
  assert.deepEqual(g.sections.map(s => [s.key, s.title, s.findings.length]), [
    ['history_only', 'Only seen when your history was attached', 1],
    ['pictures_only', 'Only seen without your history', 2],
    ['not_compared', 'From a series that was read once, with no second read to compare with', 1],
    ['unrecorded', 'Which read these came from was not recorded', 2],
  ]);
  assert.deepEqual(g.pictures_only.map(f => f.finding), ['Invented finding pictures_only 0.', 'Invented finding pictures_only 1.']);
  assert.equal(g.both.length + g.sections.reduce((a, s) => a + s.findings.length, 0), findings.length, 'no finding is lost');
});

test('grouping: a draft without a basis is not grouped; one read is not "two reads that disagreed"', () => {
  const old = groupFindings({ findings: [{ region: 'distal radius', finding: 'x', confidence: 0.9 }, null, 'junk'] });
  assert.equal(old.grouped, false);
  assert.equal(old.all.length, 1, 'entries that are not findings are dropped');
  for (const v of [null, undefined, {}, { findings: 'x' }, { findings: [] }]) {
    const g = groupFindings(v);
    assert.equal(g.grouped, false);
    assert.equal(g.unconfirmed, 0);
    assert.deepEqual(g.sections, []);
  }
  const once = groupFindings({ findings: [finding('not_compared', 0)], coverage: { series_compared: 0 } });
  assert.equal(once.grouped, true);
  assert.equal(once.compared, false);
  // the other series WERE compared and both reads found nothing there: the two reads ran
  assert.equal(groupFindings({ findings: [finding('not_compared', 0)], coverage: { series_compared: 4 } }).compared, true);
  assert.equal(groupFindings({ findings: [finding('history_only', 0)] }).compared, true);
});

test('the tab, in order: the draft label, what was read, both reads, the closed rest, series by series, what was attached', async () => {
  const { handle, drafts } = await openAiTab();
  const text = drafts.textContent;
  const order = ['AI draft — review before acting', 'Read 2 series, 8 pictures.', 'Each series was read twice',
    'Seen in both reads (1)', 'Bright lesion with a sharp margin.', 'Not confirmed between the two reads (2)',
    UNCONFIRMED_NOTE, 'Only seen when your history was attached (1)', 'Mass at the place the history names.',
    'Only seen without your history (1)', 'Tiny cyst.', 'What was read, series by series',
    'What was attached from your record for the second read', 'Sources: the pictures of each series read'];
  const at = order.map(part => text.indexOf(part));
  assert.ok(at.every(i => i >= 0), `missing: ${order.filter((_, i) => at[i] < 0).join(' | ')}`);
  assert.deepEqual(at, [...at].sort((a, b) => a - b), 'in this order');
  assert.equal(UNCONFIRMED_NOTE,
    'These findings are less reliable: the AI often reports things that are not there, and nothing here is a diagnosis.');
  handle.unmount();
});

test('findings both reads reported are shown in full; the rest are in ONE section that starts closed', async () => {
  const { handle, drafts } = await openAiTab();
  const agreed = drafts.querySelectorAll('.im-agreed tbody tr');
  assert.equal(agreed.length, 1);
  assert.match(agreed[0].textContent, /^distal radiusBright lesion with a sharp margin\.With your history attached, the AI wrote: Lesion as the history describes\.COR T2 STIR, pictures 2, 3 and 4 of 6Show$/);
  const rest = drafts.querySelectorAll('details.im-unconfirmed');
  assert.equal(rest.length, 1);
  assert.equal(rest[0].getAttribute('open'), null, 'closed until the person opens it');
  assert.equal(rest[0].querySelector('summary').textContent, 'Not confirmed between the two reads (2)');
  assert.equal(rest[0].querySelector('.im-caution').textContent, UNCONFIRMED_NOTE);
  const rows = [...rest[0].querySelectorAll('tbody tr')].map(tr => tr.textContent);
  assert.equal(rows.length, 2);
  assert.match(rows[0], /^scaphoidMass at the place the history names\.Without your history, the AI wrote about the same place: Normal marrow\./);
  assert.match(rows[1], /^triquetrumTiny cyst\.AX T1 \(the AI did not say which pictures\)$/);
  // nothing unconfirmed is outside the closed section, and nothing agreed is inside it
  assert.doesNotMatch(drafts.querySelector('.im-agreed').textContent, /scaphoid|triquetrum/);
  assert.doesNotMatch(rest[0].textContent, /distal radius/);
  assert.deepEqual([...drafts.querySelectorAll('table')].map(t => t.getAttribute('aria-label')),
    ['Seen in both reads', 'Only seen when your history was attached', 'Only seen without your history']);
  handle.unmount();
});

test('a 41-finding draft shows its 4 agreed findings and folds the other 37 away', async () => {
  const { handle, drafts } = await openAiTab(detailWith((draft) => { draft.findings = bigDraftFindings(); }));
  assert.equal(drafts.querySelector('.im-agreed h3').textContent, 'Seen in both reads (4)');
  assert.deepEqual([...drafts.querySelectorAll('.im-agreed tbody tr')].map(tr => tr.querySelector('p').textContent),
    [0, 1, 2, 3].map(n => `Invented finding both ${n}.`));
  const rest = drafts.querySelector('details.im-unconfirmed');
  assert.equal(rest.getAttribute('open'), null);
  assert.equal(rest.querySelector('summary').textContent, 'Not confirmed between the two reads (37)');
  assert.deepEqual([...rest.querySelectorAll('h4')].map(x => x.textContent),
    ['Only seen when your history was attached (19)', 'Only seen without your history (18)']);
  const tables = rest.querySelectorAll('table');
  assert.equal(tables[0].querySelectorAll('tbody tr').length, 19);
  assert.equal(tables[1].querySelectorAll('tbody tr').length, 18);
  assert.equal(drafts.querySelectorAll('tbody tr').length, 41, 'every finding is still on the page');
  assert.match(drafts.textContent, /Read 2 series, 8 pictures\./);
  handle.unmount();
});

test('when the two reads agreed on nothing the tab says so plainly', async () => {
  // like the 3-view X-ray: six findings from the pictures alone, one only with the history
  const { handle, drafts } = await openAiTab(detailWith((draft) => {
    draft.findings = [...[0, 1, 2, 3, 4, 5].map(n => finding('pictures_only', n)), finding('history_only', 0)];
  }));
  assert.equal(drafts.querySelector('.im-agreed').textContent,
    'Seen in both readsThe two reads did not agree on any finding.');
  assert.equal(drafts.querySelectorAll('.im-agreed table').length, 0);
  const rest = drafts.querySelector('details.im-unconfirmed');
  assert.equal(rest.getAttribute('open'), null, 'still closed: seven unconfirmed findings are not put in front of the person');
  assert.equal(rest.querySelector('summary').textContent, 'Not confirmed between the two reads (7)');
  assert.deepEqual([...rest.querySelectorAll('h4')].map(x => x.textContent),
    ['Only seen when your history was attached (1)', 'Only seen without your history (6)']);
  handle.unmount();
});

test('when every finding was seen in both reads there is no "not confirmed" section', async () => {
  const { handle, drafts } = await openAiTab(detailWith((draft) => { draft.findings = draft.findings.slice(0, 1); }));
  assert.equal(drafts.querySelectorAll('.im-agreed tbody tr').length, 1);
  assert.equal(drafts.querySelectorAll('details.im-unconfirmed').length, 0);
  assert.doesNotMatch(drafts.textContent, /Not confirmed|less reliable|did not agree/);
  handle.unmount();
});

test('findings from a series that got one read sit in the closed section under their own heading', async () => {
  const { handle, drafts } = await openAiTab(detailWith((draft) => {
    draft.findings = [draft.findings[0], draft.findings[1], finding('not_compared', 0), finding('not_compared', 1),
      finding('', 0)];
    draft.coverage.series_compared = 1;
  }));
  assert.match(drafts.textContent, /For 1 series the second read did not finish/);
  const rest = drafts.querySelector('details.im-unconfirmed');
  assert.equal(rest.querySelector('summary').textContent, 'Not confirmed between the two reads (4)');
  assert.deepEqual([...rest.querySelectorAll('h4')].map(x => x.textContent), [
    'Only seen when your history was attached (1)',
    'From a series that was read once, with no second read to compare with (2)',
    'Which read these came from was not recorded (1)']);
  assert.doesNotMatch(drafts.querySelector('.im-agreed').textContent, /not_compared|Invented finding/);
  assert.equal(rest.querySelectorAll('table')[1].querySelectorAll('tbody tr').length, 2);
  handle.unmount();
});

test('a "not confirmed" list the person opened stays open when the tab is drawn again', async () => {
  const { root, handle, drafts } = await openAiTab();
  const saveNote = async () => {           // saving a note reloads the study and draws the tab again
    root.querySelector('#im-note').value = 'An invented note.';
    root.querySelector('#im-note-add').click();
    await new Promise(r => setTimeout(r, 15));
  };
  const first = drafts.querySelector('details.im-unconfirmed');
  first.open = true;                       // the browser sets this and fires "toggle" on a click
  first.dispatch('toggle');
  await saveNote();
  const redrawn = drafts.querySelector('details.im-unconfirmed');
  assert.notEqual(redrawn, first, 'the tab was drawn again');
  assert.notEqual(redrawn.getAttribute('open'), null, 'still open');
  redrawn.open = false;
  redrawn.dispatch('toggle');
  await saveNote();
  assert.equal(drafts.querySelector('details.im-unconfirmed').getAttribute('open'), null, 'closed again once the person closed it');
  handle.unmount();
});

/* ---------------------------------------------------------------- the "draft is ready" line
 * It used to say "41 findings to review below" for the real MRI draft, which read
 * as 41 things to act on while the page showed 4 confirmed and 37 folded away. */
test('the ready line counts a grouped draft the way the page shows it', () => {
  const big = { findings: bigDraftFindings(), coverage: { series_compared: 13 } };
  assert.equal(draftReadyText(big, 41), 'The draft is ready: 4 findings seen in both reads, 37 not confirmed.');
  // the numbers are the page's own: its two headings carry the same counts
  const g = groupFindings(big);
  assert.deepEqual([g.both.length, g.unconfirmed], [4, 37]);
  assert.doesNotMatch(draftReadyText(big, 41), /41|to review below/);
  // the draft is what is counted, not the number the job reported
  assert.equal(draftReadyText(big, 7), 'The draft is ready: 4 findings seen in both reads, 37 not confirmed.');

  const compared = { series_compared: 2 };
  assert.equal(draftReadyText({ findings: [finding('both', 0)], coverage: compared }, 1),
    'The draft is ready: 1 finding seen in both reads.');
  assert.equal(draftReadyText({ findings: [finding('both', 0), finding('both', 1)], coverage: compared }, 2),
    'The draft is ready: 2 findings seen in both reads.');
  assert.equal(draftReadyText({ findings: [finding('both', 0), finding('pictures_only', 0)], coverage: compared }, 2),
    'The draft is ready: 1 finding seen in both reads, 1 not confirmed.');
  assert.equal(draftReadyText({ findings: [finding('history_only', 0), finding('pictures_only', 0)], coverage: compared }, 2),
    'The draft is ready: no findings seen in both reads, 2 not confirmed.');
  // a finding with no basis in a draft that has them is among the "not confirmed"
  assert.equal(draftReadyText({ findings: [finding('both', 0), finding('', 0), finding('not_compared', 0)], coverage: compared }, 3),
    'The draft is ready: 1 finding seen in both reads, 2 not confirmed.');
});

test('the ready line: one read is not "two reads that did not agree"', () => {
  const once = { findings: [finding('not_compared', 0), finding('not_compared', 1), finding('not_compared', 2)],
    coverage: { series_compared: 0 } };
  assert.equal(draftReadyText(once, 3), 'The draft is ready: 3 findings not confirmed by a second read.');
  assert.equal(draftReadyText({ findings: [finding('not_compared', 0)], coverage: { series_compared: 0 } }, 1),
    'The draft is ready: 1 finding not confirmed by a second read.');
  assert.doesNotMatch(draftReadyText(once, 3), /both reads/);
});

test('the ready line keeps the old wording for a draft without a basis, or with no draft to count', () => {
  const old = { label: 'aiDraft', status: 'ok', findings: [{ region: 'distal radius', finding: 'x', confidence: 0.98 }] };
  assert.equal(draftReadyText(old, 1), 'The draft is ready: 1 finding to review below.');
  assert.equal(draftReadyText({ findings: [finding('', 0), finding('', 1)] }, 2), 'The draft is ready: 2 findings to review below.');
  // no findings: nothing is grouped, so nothing changes
  assert.equal(draftReadyText({ findings: [], coverage: { series_compared: 13 } }, 0), 'The draft is ready: 0 findings to review below.');
  // the draft is not on the page (the list could not be reloaded): the job's own count
  for (const none of [null, undefined, {}]) {
    assert.equal(draftReadyText(none, 41), 'The draft is ready: 41 findings to review below.');
    assert.equal(draftReadyText(none, undefined), 'The draft is ready to review below.');
    assert.equal(draftReadyText(none, NaN), 'The draft is ready to review below.');
  }
});

test('after a read the page says the grouped line for the draft that read stored, the old line otherwise', async () => {
  const run = async (detail, result) => {
    const jobs = [{ status: 'done', progress: 100, stage: 'done', result }];
    const api = async (path) => {
      if (path === '/api/imaging/studies') return LIST;
      if (path.endsWith('/ai-read')) return { job_id: 'j-1' };
      if (path.startsWith('/api/imaging/jobs/')) return jobs[0];
      if (path.startsWith('/api/imaging/studies/st-1')) return detail;
      throw new Error('unexpected ' + path);
    };
    const { root, handle } = await openAiTab(detail, { api });
    const status = root.querySelector('#im-ai-status');
    root.querySelector('#im-ai-run').click();
    for (let i = 0; i < 60 && !/draft is ready/.test(status.textContent); i++) await new Promise(r => setTimeout(r, 20));
    const text = status.textContent;
    const headings = [...root.querySelectorAll('.im-agreed h3'), ...root.querySelectorAll('.im-unconfirmed summary')]
      .map(x => x.textContent);
    handle.unmount();
    return { text, headings };
  };
  const coverage = { series_total: 13, series_read: 13, pictures_total: 358, pictures_read: 358, history: true };

  // the real shape: 41 findings, 4 of them in both reads
  const big = detailWith((draft) => { draft.findings = bigDraftFindings(); });
  const a = await run(big, { draft_id: 'ad-1', findings: 41, ...coverage });
  assert.equal(a.text, 'The draft is ready: 4 findings seen in both reads, 37 not confirmed. Read 13 series, 358 pictures.');
  assert.deepEqual(a.headings, ['Seen in both reads (4)', 'Not confirmed between the two reads (37)'],
    'the line and the page give the same two numbers');

  // a draft stored without a basis keeps the line it always had
  const old = detailWith((draft, d) => {
    d.ai_drafts[0].draft = { label: 'aiDraft', status: 'ok', note: 'AI draft — review before acting. Not a diagnosis.',
      findings: [{ region: 'distal radius', finding: 'Invented old finding', frames: [0] }] };
  });
  const b = await run(old, { draft_id: 'ad-1', findings: 1 });
  assert.equal(b.text, 'The draft is ready: 1 finding to review below.');

  // the job names a draft that is not in the list: its own count, old wording
  const c = await run(big, { draft_id: 'ad-missing', findings: 41, ...coverage });
  assert.equal(c.text, 'The draft is ready: 41 findings to review below. Read 13 series, 358 pictures.');
});
