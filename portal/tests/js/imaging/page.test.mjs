/* Page mount smoke tests with the kit DOM stub: list, viewer, AI panel shapes. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const { h, ui } = kit;

const DETAIL = {
  id: 'st-1', study_uid: '2.25.1', study_date: '2026-03-01',
  modalities: ['CT'], series_count: 1, instance_count: 2, frame_count: 2,
  desc: 'Synthetic CT screening', body_part: 'CHEST',
  series: [{
    id: 'se-1', series_uid: '2.25.2', series_number: 1, modality: 'CT',
    desc: 'Synthetic CT chest', frame_count: 2, instance_count: 2, rows: 48, cols: 48,
    fps: null, frame_time_ms: null, photometric: 'MONOCHROME2',
    pixel_spacing: [0.7, 0.7], window: [40, 400],
    presets: [{ id: 'ct-lung', label: 'Lung -600/1500', center: -600, width: 1500 }],
    instances: [{ id: 'in-1', frames: 1 }, { id: 'in-2', frames: 1 }],
  }],
  notes: [{ id: 'no-1', text: 'Phantom lesion stable', created: '2026-03-02T10:00:00+00:00' }],
  ai_drafts: [{ id: 'ad-1', model: 'a small local model', status: 'draft', reviewed: false,
    created: '2026-03-02T11:00:00+00:00',
    draft: { label: 'aiDraft', note: 'AI draft — review before acting. Not a diagnosis.',
      findings: [{ region: 'right upper lobe', finding: 'Synthetic 9 mm nodule',
        confidence: 0.81, frames: [0], frame_ref: { instance: 'in-1', frame: 0, series: 'se-1' } }],
      key_frames: [{ instance: 'in-1', frame: 0, modality: 'CT', parse_status: 'ok' }] } }],
  concordances: [{ id: 'cc-1', model: 'reasoning-model', created: '2026-03-02T12:00:00+00:00',
    result: { status: 'ok',
      agreements: [{ item: 'nodule present', report_quote: '9 mm nodule', draft_quote: 'Synthetic 9 mm nodule' }],
      disagreements: [{ item: 'margins', report_quote: 'smooth', draft_quote: 'sharp', note: 'wording' }],
      missed: [{ item: 'follow-up', report_quote: 're-image in 12 months' }] } }],
};

const LIST = { studies: [{ id: 'st-1', study_date: '2026-03-01', modalities: ['CT'],
  body_part: 'CHEST', series_count: 1, instance_count: 2, frame_count: 2, pending_drafts: 1 }] };

function makeCtx(over = {}) {
  return {
    api: over.api || (async (path) => {
      if (path === '/api/imaging/studies') return LIST;
      if (path.startsWith('/api/imaging/studies/st-1')) return DETAIL;
      if (path.startsWith('/api/imaging/jobs/')) return { status: 'done', result: { ok: 1 } };
      throw new Error('unexpected api path ' + path);
    }),
    upload: over.upload || (async () => ({ job_id: 'j-1', accepted: 1, rejected: [] })),
    h, ui,
    user: { id: 'u1', role: 'member' }, route: 'imaging', params: {}, nav: () => {},
  };
}

async function mountPage(ctx) {
  const root = h('div');
  const handle = page.mount(root, ctx);
  await new Promise(r => setTimeout(r, 5));  // let the initial refresh settle
  return { root, handle };
}

test('mount renders header, upload affordance and study cards', async () => {
  const { root, handle } = await mountPage(makeCtx());
  assert.ok(root.querySelector('#im-upload-btn'), 'upload button exists');
  assert.ok(root.querySelector('#im-file'), 'hidden file input exists');
  const cards = root.querySelectorAll('.card');
  assert.ok(cards.length >= 1, 'study card rendered');
  assert.match(root.textContent || '', /Imaging Review/);
  handle.unmount();
  assert.equal(root.childNodes.length, 0, 'unmount clears the root');
});

test('empty account shows the empty state, not a blank page', async () => {
  const { root, handle } = await mountPage(makeCtx({
    api: async () => ({ studies: [] }),
  }));
  assert.match(root.textContent || '', /No scans here yet/);
  assert.doesNotMatch(root.textContent || '', /synthetic/i);
  handle.unmount();
});

test('opening a study shows the viewer with series info and presets', async () => {
  const { root, handle } = await mountPage(makeCtx());
  root.querySelectorAll('.card button.btn-primary')[0].click();   // the card's Open
  await new Promise(r => setTimeout(r, 10));
  assert.ok(root.querySelector('#im-sec-view'), 'viewer section exists');
  assert.ok(root.querySelector('#im-a-canvas'), 'viewer canvas exists');
  const cap = root.querySelector('#im-a-cap');
  assert.match(cap?.textContent || '', /CT scan · Synthetic CT chest/);
  const opts = root.querySelector('#im-series');
  assert.ok(opts, 'series picker exists');
  const presetIds = [...root.querySelectorAll('#im-preset option')].map(o => o.getAttribute('value'));
  assert.ok(presetIds.includes('stored') && presetIds.includes('auto'), 'base presets offered');
  handle.unmount();
});

test('AI review tab renders the draft (labelled), concordance quotes and notes', async () => {
  const { root, handle } = await mountPage(makeCtx());
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  const aiTab = root.querySelector('#im-tab-ai');
  aiTab.click();
  const text = root.textContent || '';
  assert.match(text, /AI draft — review before acting/, 'aiDraft label present');
  assert.match(text, /9 mm nodule/);
  assert.ok(text.includes(DETAIL.ai_drafts[0].model), 'model shown');
  assert.match(text, /report: “9 mm nodule”/, 'concordance cites the report');
  assert.match(text, /draft: “Synthetic 9 mm nodule”/, 'concordance cites the draft');
  assert.match(text, /re-image in 12 months/, 'missed item shown');
  assert.match(text, /Phantom lesion stable/, 'note shown');
  assert.ok(root.querySelector('#im-ai-run'), 'AI read button exists');
  assert.ok(root.querySelector('#im-report'), 'concordance textarea exists');
  handle.unmount();
});

test('pending draft badge shows on the study card', async () => {
  const { root, handle } = await mountPage(makeCtx());
  const text = root.textContent || '';
  assert.match(text, /1 draft to review/);
  handle.unmount();
});


// ---------------------------------------------------------------- QA 2026-11-09
test('study card shows what the server reported: title, type, body part and counts', async () => {
  const { root, handle } = await mountPage(makeCtx());
  const card = root.querySelector('.card');
  const text = card.textContent || '';
  assert.match(text, /Chest CT scan/);
  assert.match(text, /Type\s*CT scan/);
  assert.match(text, /Body part\s*Chest/);
  assert.match(text, /2 images in 1 series/);
  assert.match(text, /Mar 1, 2026/);
  assert.doesNotMatch(text, /Modality\s*—|0 \/ 0|^Study/);
  handle.unmount();
});

test('file picker has no accept filter (disc files have no extension) and intro says what to do', async () => {
  const { root, handle } = await mountPage(makeCtx());
  const input = root.querySelector('#im-file');
  assert.equal(input.getAttribute('accept'), null);
  assert.ok(input.hasAttribute('multiple'));
  assert.match(root.textContent || '', /Keep your X-rays, CT, MRI and ultrasound scans here/);
  assert.match(root.textContent || '', /they often have no file ending/);
  handle.unmount();
});

test('single-picture series hides previous/next/play/speed; a multi-picture series shows them', async () => {
  const one = JSON.parse(JSON.stringify(DETAIL));
  one.series[0].frame_count = 1;
  one.series[0].instances = [{ id: 'in-1', frames: 1 }];
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/studies/st-1')) return one;
    throw new Error('unexpected ' + path);
  };
  const a = await mountPage(makeCtx({ api }));
  a.root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(a.root.querySelector('#im-frame-nav').hidden, true, 'nav hidden for one picture');
  assert.ok(a.root.querySelector('#im-frame-nav').querySelector('#im-play'), 'play lives inside the hidden row');
  a.handle.unmount();
  const b = await mountPage(makeCtx());
  b.root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(b.root.querySelector('#im-frame-nav').hidden, false, 'nav shown for two pictures');
  b.handle.unmount();
});

test('viewer heading and series picker use plain names, never ids', async () => {
  const d = JSON.parse(JSON.stringify(DETAIL));
  d.desc = '';
  d.series.push({ ...d.series[0], id: 'se_036e33467e99b9c5', desc: '', series_number: 2,
    instances: [{ id: 'in-9', frames: 1 }], frame_count: 1 });
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/studies/st-1')) return d;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage(makeCtx({ api }));
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(root.querySelector('#im-study-title').textContent, 'Chest CT scan');
  const opts = [...root.querySelectorAll('#im-series option')].map(o => o.textContent);
  assert.deepEqual(opts, ['Synthetic CT chest · 2 images', 'Series 2 · 1 image']);
  assert.doesNotMatch(root.textContent || '', /se_036e|2\.25\.1/);
  handle.unmount();
});

test('AI draft table shows the picture the server sent, with a Show button, not model-typed frame numbers', async () => {
  const d = JSON.parse(JSON.stringify(DETAIL));
  d.ai_drafts[0].draft.findings[0].frames = [41, 97];
  d.ai_drafts[0].draft.findings[0].frame_ref = { instance: 'in-2', frame: 0, series: 'se-1' };
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/studies/st-1')) return d;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage(makeCtx({ api }));
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  root.querySelector('#im-tab-ai').click();
  const drafts = root.querySelector('#im-drafts');
  assert.match(drafts.textContent, /Synthetic CT chest, picture 2 of 2/);
  assert.doesNotMatch(drafts.textContent, /41|97/);
  const show = drafts.querySelector('.im-show');
  assert.ok(show, 'Show button exists');
  show.click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(root.querySelector('#im-sec-view').hidden, false, 'Show opens the Look tab');
  assert.equal(handle.state.pane.index, 1, 'on the picture the AI was sent');
  handle.unmount();
});

test('upload: every refused file is named in a result that stays on the page; a second upload shows its own result', async () => {
  const ts = 'transfer syntax 1.2.840.10008.1.2.4.50 is not supported';
  const results = [
    { ok: 0, studies: [], errors: [
      { name: 'jpeg-1.dcm', code: 'unsupported_transfer_syntax', message: ts },
      { name: 'jpeg-2.dcm', code: 'unsupported_transfer_syntax', message: ts }] },
    { ok: 3, studies: [{ frames: 3 }], errors: [] },
  ];
  let n = 0;
  const api = async (path) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.startsWith('/api/imaging/jobs/')) return { status: 'done', result: results[n++] };
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage(makeCtx({ api,
    upload: async () => ({ job_id: 'j-1', accepted: 2,
      rejected: n === 0 ? [{ name: 'big.zip', code: 'zip_too_many_entries', message: '300 entries exceeds the 256-entry limit' }] : [] }) }));
  const input = root.querySelector('#im-file');
  input.files = [{ name: 'jpeg-1.dcm' }, { name: 'jpeg-2.dcm' }];
  input.dispatch('change');
  await new Promise(r => setTimeout(r, 20));
  let text = root.querySelector('#im-upload-result').textContent;
  assert.match(text, /Nothing was added/);
  assert.match(text, /jpeg-1\.dcm, jpeg-2\.dcm/);
  assert.match(text, /compressed format \(JPEG\)/);
  assert.match(text, /“big\.zip” was not added: it holds 300 files/);
  assert.doesNotMatch(text, /transfer syntax|entry limit/);
  assert.ok(root.querySelector('#im-status'), 'the count line is still on the page');
  input.files = [{ name: 'a' }, { name: 'b' }, { name: 'c' }];
  input.dispatch('change');
  await new Promise(r => setTimeout(r, 20));
  text = root.querySelector('#im-upload-result').textContent;
  assert.match(text, /Added 3 images to 1 study/);
  assert.doesNotMatch(text, /jpeg-1/);
  handle.unmount();
});

test('AI read failure is explained in plain words, no exception name', async () => {
  const api = async (path, opts) => {
    if (path === '/api/imaging/studies') return LIST;
    if (path.endsWith('/ai-read')) return { job_id: 'j-9' };
    if (path.startsWith('/api/imaging/jobs/')) {
      return { status: 'failed', error: 'AIUnavailable: AI service not configured (BALM_AI_BASE empty)' };
    }
    if (path.startsWith('/api/imaging/studies/st-1')) return DETAIL;
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage(makeCtx({ api }));
  root.querySelectorAll('.card button.btn-primary')[0].click();
  await new Promise(r => setTimeout(r, 10));
  root.querySelector('#im-ai-run').click();
  await new Promise(r => setTimeout(r, 20));
  const text = root.querySelector('#im-ai-status').textContent;
  assert.match(text, /The AI helper is not available right now/);
  assert.doesNotMatch(text, /AIUnavailable|BALM_AI_BASE|failed:/);
  assert.equal(root.querySelector('#im-ai-run').disabled, false, 'can try again');
  handle.unmount();
});

test('a failed list load says so and offers a retry instead of claiming there are no scans', async () => {
  let fail = true;
  const api = async (path) => {
    if (path === '/api/imaging/studies') {
      if (fail) { const e = new Error('boom'); e.status = 500; e.code = 'internal'; throw e; }
      return LIST;
    }
    throw new Error('unexpected ' + path);
  };
  const { root, handle } = await mountPage(makeCtx({ api }));
  assert.match(root.textContent || '', /Your scans could not be loaded/);
  assert.doesNotMatch(root.textContent || '', /No scans here yet|500|internal/);
  fail = false;
  root.querySelector('#im-retry').click();
  await new Promise(r => setTimeout(r, 10));
  assert.equal(root.querySelectorAll('.card').length, 1);
  handle.unmount();
});
