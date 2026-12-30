/* Records page tests on the browser-strict kit DOM stub (F-ORCH-1 lesson:
 * no lane-local lenient stubs — mount must survive a real DOM).
 * Run: node --test tests/js/records/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const pageModule = await import('../../../static/lanes/records/page.js');
const page = pageModule.default;
// reading jobs are followed without waiting in real time
Object.assign(pageModule.timing, { first: 0, each: 0, most: 20 });

const ITEMS = [
  { id: 'a', kind: 'problem', code: '195967001', code_system: 'snomed',
    display: 'Asthma (synthetic)', status: 'active',
    effective_dt: '2024-03-01', created: '2026-11-01T12:00:00Z',
    value: { severity: 'mild' }, source: 'manual',
    provenance: { source: 'manual', received_at: '2026-11-01T12:00:00Z',
      entered_by: 'Test member', document_id: null } },
  { id: 'b', kind: 'allergy', code: '419263009', code_system: 'snomed',
    display: 'Peanut allergy (synthetic)', status: 'inactive',
    effective_dt: '2019-07-11', created: '2026-11-02T10:00:00Z',
    value: null, source: 'fhir_import',
    provenance: { source: 'fhir_import', received_at: '2026-11-02T10:00:00Z',
      entered_by: 'Test member', document_id: 'doc1',
      document: { id: 'doc1', doc_kind: 'fhir', filename: 'bundle.json',
        sha256: 'abcdef0123456789', received_at: '2026-11-02T09:00:00Z' } } },
];
const DOCS = [
  { id: 'doc1', doc_kind: 'fhir', mime: 'application/fhir+json', size: 900,
    sha256: 'abcdef0123456789abcdef', received_at: '2026-11-02T09:00:00Z',
    filename: 'bundle.json', label: 'FHIR import', ocr_status: 'none',
    ocr_job_id: '', entered_by_name: 'Test member',
    import_report: { entries: 3, created: 1, skipped: 0, duplicates: 0,
      patient: { id: 'synth-1' } } },
  { id: 'doc2', doc_kind: 'pdf', mime: 'application/pdf', size: 2048,
    sha256: '0123456789abcdef012345', received_at: '2026-11-03T12:00:00Z',
    filename: 'clinic.pdf', label: '', ocr_status: 'none', ocr_job_id: '',
    entered_by_name: 'Test member', import_report: null },
];

const READ_DOC = { id: 'doc4', doc_kind: 'office', mime: 'application/x', size: 5120,
  sha256: 'aa'.repeat(32), received_at: '2026-11-04T12:00:00Z',
  filename: 'summary.docx', label: 'Discharge summary: DISCHARGE SUMMARY (2026-03-14)',
  ocr_status: 'none', ocr_job_id: '', entered_by_name: 'Test member',
  import_report: null, text_chars: 720, to_check: 2, links: [],
  read: { status: 'read', doc_class: 'discharge_summary', doc_date: '2026-03-14',
    methods: ['text', 'ocr'], pages: 2, notes: ['The text of 1 page was hard to make out, so it may hold mistakes. Check it against the original.'],
    summary: 'This looks like a discharge summary from March 2026. BALM found 1 medicine and 1 diagnosis to check.',
    model: { status: 'off' }, label_auto: true } };
const ENTRIES = [
  { id: 'doc4p01', document_id: 'doc4', target: 'item', kind: 'medication',
    status: 'pending', display: 'Metformin 500 mg tablet (synthetic)', item_status: 'active',
    effective_dt: null, value: { directions: 'twice daily' }, code: '', code_system: 'none',
    quote: '- Metformin 500 mg tablet, twice daily', page: 2, source: 'rule',
    where: 'the Discharge Medications section',
    document: { id: 'doc4', filename: 'summary.docx', label: READ_DOC.label, doc_kind: 'office' } },
  { id: 'doc4p02', document_id: 'doc4', target: 'item', kind: 'problem',
    status: 'pending', display: 'Community-acquired pneumonia (synthetic)', item_status: 'active',
    effective_dt: '2026-03-10', value: null, code: '', code_system: 'none',
    quote: '1. Community-acquired pneumonia', page: null, source: 'model',
    where: 'the sentence shown',
    document: { id: 'doc4', filename: 'summary.docx', label: READ_DOC.label, doc_kind: 'office' } },
];

function makeCtx({ items = ITEMS, docs = DOCS, fail = false, jobs = {},
  postError = null, entries = [], readJobs = {}, text = null, search = null,
  answerError = null } = {}) {
  const calls = [];
  const navs = [];
  let waiting = entries.slice();
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (fail) {
      const e = new Error('down'); e.code = 'network'; e.status = 0;
      throw e;
    }
    if (path === '/api/records/items' && opts.method === 'POST') {
      if (postError) throw postError;
      return { item: { ...items[0], id: 'new1', display: opts.body.display } };
    }
    if (path === '/api/records/items') return { items, count: items.length };
    if (path === '/api/records/documents') {
      return { documents: docs, count: docs.length };
    }
    if (path === '/api/records/proposals') {
      return { proposals: waiting, count: waiting.length };
    }
    const answered = path.match(/^\/api\/records\/proposals\/([^/]+)\/(confirm|dismiss)$/);
    if (answered && opts.method === 'POST') {
      if (answerError) throw answerError;
      const p = waiting.find((e) => e.id === answered[1]);
      waiting = waiting.filter((e) => e.id !== answered[1]);
      return answered[2] === 'confirm'
        ? { proposal: { ...p, status: 'confirmed' },
          created: p.kind === 'visit' ? { card: 'visit', id: 'v1', attached: true }
            : { card: 'records', id: 'new9' } }
        : { proposal: { ...p, status: 'dismissed' } };
    }
    const reading = path.match(/^\/api\/records\/documents\/([^/]+)\/read$/);
    if (reading && opts.method === 'POST') {
      const plan = readJobs[reading[1]];
      if (plan && plan.stored) return { job_id: null, read: plan.stored };
      return { job_id: 'rj-' + reading[1], ai: false };
    }
    const job = path.match(/^\/api\/records\/jobs\/rj-(.+)$/);
    if (job) {
      const plan = readJobs[job[1]] || {};
      if (plan.fail) return { status: 'failed', error: 'RuntimeError', progress: null, result: null };
      if (plan.never) return { status: 'running', progress: { pct: 55, stage: 'asking the model' }, result: null };
      return { status: 'done', progress: { pct: 100, stage: 'saving' },
        result: plan.result || { status: 'read', proposals: 3, model: { status: 'off' },
          summary: 'This looks like a visit note from March 2026. BALM found 3 medicines to check.' } };
    }
    if (/^\/api\/records\/documents\/[^/]+\/text$/.test(path)) {
      if (!text) { const e = new Error('no such document'); e.status = 404; throw e; }
      return text;
    }
    if (path.startsWith('/api/records/search?q=')) {
      return search || { hits: [], count: 0, documents_read: 0, documents: docs.length };
    }
    if (path === '/api/records/items/a' && opts.method === 'PATCH') {
      return { item: { ...items[0], ...opts.body } };
    }
    if (path === '/api/records/items/a' && opts.method === 'DELETE') {
      return { deleted: 'a' };
    }
    if (path === '/api/records/documents/doc2/ocr'
        && opts.method === 'POST') {
      return { ocr: { status: 'requested', job_id: 'job9' } };
    }
    if (path === '/api/records/documents/doc2' && opts.method === 'DELETE') {
      return { deleted: 'doc2' };
    }
    if (path === '/api/records/fhir') {
      return { document: docs[0], items: [], report: { entries: 3,
        created: 0, skipped: 1, duplicates: 2, patient: null } };
    }
    if (path.startsWith('/api/labs/jobs/')) {
      const job = jobs[path.split('/').pop()];
      if (job) return job;
      const e = new Error('job not found'); e.code = 'not_found'; e.status = 404;
      throw e;
    }
    throw new Error('unexpected ' + path + ' ' + JSON.stringify(opts));
  };
  const uploads = [];
  let uploadResult = null;
  const upload = async (path, files, opts = {}) => {
    uploads.push({ path, names: files.map((f) => f.name) });
    if (typeof opts.onProgress === 'function') opts.onProgress(50, 100, 50);
    const planned = typeof uploadResult === 'function' ? uploadResult(files) : uploadResult;
    if (planned instanceof Error) throw planned;
    return planned || files.map((f) => ({ document: { ...DOCS[1],
      id: 'up-' + f.name, filename: f.name, sha256: 'ff'.repeat(32), read: null } }));
  };
  return { ctx: { api, upload, nav: (to) => navs.push(to),
    user: { display_name: 'Syn' }, route: 'lane', params: {} },
  calls, uploads, navs, setUploadResult(r) { uploadResult = r; } };
}

async function mounted(opts) {
  const made = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, made.ctx);
  return { target, ...made };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
function textOf(n) { return n ? n.textContent : ''; }
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
function btn(root, re) {
  return [...qa(root, 'button')].find((b) => re.test(b.textContent));
}
function pane(target, label) {
  return [...qa(target, 'section')].find(
    (s) => s.getAttribute('aria-label') === label);
}
function setVal(node, value, ev = 'input') {
  node.value = value;
  node.dispatch(ev);
}

/* ------------------------------------------------------------------ */

test('mount: plain intro, five tabs, counts and the list', async () => {
  const { target } = await mounted();
  assert.match(textOf(q(target, 'h1')), /^Records$/);
  const intro = textOf(q(target, '.rec-intro'));
  assert.match(intro, /conditions, allergies, medications, vaccines and procedures/);
  assert.match(intro, /Start by adding an item/);
  assert.deepEqual([...qa(target, '.tab')].map(textOf),
    ['My list', 'To check', 'Add item', 'Upload', 'Documents']);
  // count chips: total, the kinds that exist, documents — never "Allergie"
  const chips = [...qa(target, '.chip')].map(textOf);
  assert.deepEqual(chips.slice(0, 4),
    ['2 items', 'Conditions 1', 'Allergies 1', '2 documents']);
  assert.equal(qa(target, '.rec-row').length, 2);
  const first = textOf(q(target, '.rec-row'));
  assert.match(first, /Asthma \(synthetic\)/);
  assert.match(first, /Active/);
  assert.match(first, /Condition/);
  assert.match(first, /Since Mar 1, 2024/);
  assert.match(first, /SNOMED 195967001/);
});

test('nothing on the page speaks in internal words', async () => {
  const { target } = await mounted();
  qa(target, '.rec-row')[0].click();
  const text = textOf(target);
  for (const word of ['custody', 'Registry', 'JSON', 'sha256:', 'snomed',
    'fhir_import', 'entered manually', 'Code system', 'no code',
    'Allergie ', 'OCR', 'bundle.entry', 'proposal', 'stored_only']) {
    assert.ok(!text.includes(word), `page says "${word}"`);
  }
  // placeholders too
  for (const inp of qa(target, 'input')) {
    const ph = inp.getAttribute('placeholder') || '';
    assert.ok(!/synthetic|JSON|display,/i.test(ph), ph);
  }
});

test('an empty account gets a first step, not a row of zeros', async () => {
  const { target } = await mounted({ items: [], docs: [] });
  assert.equal(qa(target, '.chip').filter(
    (c) => /\d/.test(c.textContent)).length, 0, 'no count chips');
  const empty = q(target, '.empty');
  assert.match(textOf(empty), /Your list is empty/);
  assert.match(textOf(empty), /Add your first condition/);
  btn(empty, /^Add an item$/).click();
  assert.equal(pane(target, 'Add an item').hidden, false);
  assert.equal(pane(target, 'My list').hidden, true);
  assert.equal(q(target, '.rec-export').hidden, true,
    'nothing to download yet');
  assert.equal(q(target, '.rec-controls').hidden, true,
    'nothing to search or filter yet');
});

test('provenance line is on every row, in plain words', async () => {
  const { target } = await mounted();
  const provs = [...qa(target, '.rec-row')].map(
    (r) => r.querySelector('.rec-prov'));
  assert.equal(provs.length, 2);
  assert.match(textOf(provs[0]), /^Added by hand on Nov 1, 2026 by Test member$/);
  assert.match(textOf(provs[1]), /^Imported from bundle\.json on Nov [12], 2026 by Test member$/);
});

test('filter chips and search narrow the list', async () => {
  const { target } = await mounted();
  const allergyChip = [...qa(target, 'button')].find(
    (c) => c.textContent === 'Allergies');
  allergyChip.click();
  assert.equal(qa(target, '.rec-row').length, 1);
  assert.match(textOf(q(target, '.rec-row')), /Peanut/);

  // search applies WITHIN the active filter
  const search = q(target, '#rec-q');
  setVal(search, 'peanut');
  assert.equal(qa(target, '.rec-row').length, 1);
  setVal(search, 'asthma'); // a condition: filtered out
  assert.equal(qa(target, '.rec-row').length, 0);
  assert.match(textOf(q(target, '.empty')), /Nothing matches/);
});

test('row click opens the detail right under that row', async () => {
  const { target, calls } = await mounted();
  const row = q(target, '.rec-row'); // Asthma, has detail
  row.click();
  const detail = q(target, '.rec-detail');
  assert.ok(detail, 'detail panel rendered');
  assert.equal(detail.parentNode, q(target, '.rec-row').parentNode,
    'the detail sits in the same list item as its row');
  assert.match(textOf(detail), /Asthma \(synthetic\)/);
  assert.match(textOf(detail), /Severity/);
  assert.match(textOf(detail), /mild/);
  assert.ok(!/\{|"severity"/.test(textOf(detail)), 'no raw JSON');

  // status change PATCHes and refreshes
  const sel = q(detail, 'select');
  assert.deepEqual([...qa(sel, 'option')].map(textOf),
    ['Active', 'Came back', 'Relapse', 'Inactive', 'In remission', 'Resolved']);
  setVal(sel, 'resolved', 'change');
  await tick();
  const patch = calls.find((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'PATCH');
  assert.ok(patch, 'PATCH call made');
  assert.deepEqual(patch.opts.body, { status: 'resolved' });
});

test('edit changes name, date and notes and PATCHes only what changed', async () => {
  const { target, calls } = await mounted();
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  const form = q(target, '.rec-detail form');
  assert.ok(form, 'edit form open in place');
  assert.equal(q(form, '#rec-edit-display').value, 'Asthma (synthetic)');
  assert.equal(q(form, '#rec-edit-dt').value, '2024-03-01');
  assert.equal(q(form, '#rec-edit-kind').disabled, true);
  setVal(q(form, '#rec-edit-display'), 'Asthma, mild');
  setVal(q(form, '#rec-edit-notes'), 'uses an inhaler');
  form.dispatch('submit');
  await tick(5);
  const patch = calls.find((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'PATCH');
  assert.deepEqual(patch.opts.body, { display: 'Asthma, mild',
    value: { severity: 'mild', note: 'uses an inhaler' } });
  assert.equal(q(target, '.rec-detail form'), null, 'form closed after save');
});

test('delete asks first, then removes', async () => {
  const { target, calls } = await mounted();
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Delete$/).click();
  await tick();
  const dlg = document.querySelector('dialog');
  assert.match(textOf(dlg), /Delete this item\?/);
  assert.match(textOf(dlg), /Any document it came from is kept/);
  btn(dlg, /^Delete$/).click();
  await tick(5);
  assert.ok(calls.some((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'DELETE'));
});

test('load failure shows a plain banner, never fake rows', async () => {
  const { target } = await mounted({ fail: true });
  assert.ok(q(target, '.degraded'), 'degraded banner rendered');
  assert.match(textOf(q(target, '.degraded')), /cannot be reached right now/);
  assert.equal(qa(target, '.rec-row').length, 0);
  assert.match(textOf(q(target, '.empty')), /could not be loaded/);
});

test('add form: a name alone saves on the first try (no hidden code system)', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[2].click();
  const form = q(pane(target, 'Add an item'), 'form');
  // the coding-system box and the form state agree from the start
  assert.equal(q(form, '#rec-sys').value, 'none');
  setVal(q(form, '#rec-display'), 'Seasonal allergies');
  form.dispatch('submit');
  await tick(10);
  assert.equal(textOf(q(form, '.form-error')), '', 'no validation error');
  const post = calls.find((c) => c.path === '/api/records/items'
    && c.opts.method === 'POST');
  assert.ok(post, 'POST made');
  assert.deepEqual(post.opts.body, { kind: 'problem', code: '',
    code_system: 'none', display: 'Seasonal allergies', status: 'active',
    effective_dt: null, source: 'manual' });
  // the form is cleared and the list (with the new item open) is shown
  assert.equal(q(form, '#rec-display').value, '');
  assert.equal(pane(target, 'My list').hidden, false);
  assert.equal(pane(target, 'Add an item').hidden, true);
});

test('add form: bad input is refused in plain words, nothing is sent', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[2].click();
  const form = q(pane(target, 'Add an item'), 'form');
  form.dispatch('submit');
  await tick();
  assert.equal(textOf(q(form, '.form-error')), 'Please enter a name.');
  setVal(q(form, '#rec-display'), 'Asthma');
  setVal(q(form, '#rec-code'), '195967001');
  form.dispatch('submit');
  await tick();
  assert.match(textOf(q(form, '.form-error')), /Choose which coding system/);
  assert.ok(q(form, 'details').hasAttribute('open'),
    'the code section opens so the problem is visible');
  assert.equal(calls.filter((c) => c.path === '/api/records/items'
    && c.opts.method === 'POST').length, 0);
});

test('add form: kind drives the status list, the hints and a code can be added', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[2].click();
  const form = q(pane(target, 'Add an item'), 'form');
  assert.deepEqual([...qa(q(form, '#rec-kind'), 'option')].map(textOf),
    ['Condition', 'Allergy', 'Medication', 'Vaccine', 'Procedure']);
  setVal(q(form, '#rec-kind'), 'immunization', 'change');
  assert.deepEqual([...qa(q(form, '#rec-status'), 'option')].map(textOf),
    ['Completed', 'Entered by mistake', 'Not done']);
  assert.equal(q(form, '#rec-display').getAttribute('placeholder'),
    'e.g. Flu shot');
  setVal(q(form, '#rec-kind'), 'medication', 'change');
  assert.equal(q(form, '.rec-medhint').hidden, false);
  setVal(q(form, '#rec-kind'), 'problem', 'change');
  assert.equal(q(form, '.rec-medhint').hidden, true);

  setVal(q(form, '#rec-display'), 'Asthma');
  setVal(q(form, '#rec-sys'), 'snomed', 'change');
  setVal(q(form, '#rec-code'), '195967001');
  setVal(q(form, '#rec-notes'), 'mild');
  setVal(q(form, '#rec-dt'), '2024-03-01');
  form.dispatch('submit');
  await tick(10);
  const post = calls.find((c) => c.path === '/api/records/items'
    && c.opts.method === 'POST');
  assert.equal(post.opts.body.code_system, 'snomed');
  assert.equal(post.opts.body.code, '195967001');
  assert.equal(post.opts.body.effective_dt, '2024-03-01');
  assert.deepEqual(post.opts.body.value, { note: 'mild' });
});

test('add form: a server refusal is restated and what was typed is kept', async () => {
  const err = new Error('code is not a valid snomed identifier by shape');
  err.code = 'bad_request'; err.status = 400;
  const { target } = await mounted({ postError: err });
  qa(target, '.tab')[2].click();
  const form = q(pane(target, 'Add an item'), 'form');
  setVal(q(form, '#rec-display'), 'Asthma');
  form.dispatch('submit');
  await tick(10);
  const shown = textOf(q(form, '.form-error'));
  assert.match(shown, /not in the right format/);
  assert.ok(!/snomed|identifier|by shape/.test(shown), shown);
  assert.equal(q(form, '#rec-display').value, 'Asthma', 'input kept');
  assert.equal(pane(target, 'Add an item').hidden, false, 'stays on the form');
});

test('documents tab: who, when, size, linked items and a tucked-away fingerprint', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[4].click();
  const docs = qa(target, '.rec-doc');
  assert.equal(docs.length, 2);
  assert.match(textOf(docs[0]), /bundle\.json/);
  assert.match(textOf(docs[0]), /Health-record file/);
  assert.match(textOf(docs[0]), /Uploaded Nov 2, 2026 by Test member · 900 B/);
  assert.match(textOf(docs[0]), /Linked to: Peanut allergy \(synthetic\)/);
  assert.match(textOf(docs[0]), /names the patient as synth-1/);
  assert.match(textOf(docs[1]), /clinic\.pdf/);
  assert.match(textOf(docs[1]), /2\.0 kB/);
  assert.match(textOf(docs[1]), /No items in your list are linked/);
  const finger = q(docs[1], 'details');
  assert.match(textOf(q(finger, 'summary')), /File fingerprint/);
  assert.ok(!finger.hasAttribute('open'), 'closed by default');
  assert.match(textOf(finger), /0123456789abcdef012345/);

  // a stored PDF offers more than one thing to do with it
  const labels = [...qa(docs[1], 'button')].map(textOf);
  assert.deepEqual(labels, ['Read this document',
    'Add an item from this document', 'Read lab results', 'Download',
    'Delete']);
  assert.match(textOf(q(docs[1], '.rec-read')), /^Not read\s*Not read yet\.$/);
  assert.ok(!btn(docs[0], /^Read this document$/), 'an imported file is not offered for reading here');
  assert.match(textOf(docs[1]), /If this is a lab report/);
  assert.ok(![...qa(docs[0], 'button')].some(
    (b) => /lab results/i.test(b.textContent)), 'no lab reading on a FHIR file');

  btn(docs[1], /^Read lab results$/).click();
  await tick(10);
  assert.ok(calls.find((c) => c.path === '/api/records/documents/doc2/ocr'
    && c.opts.method === 'POST'), 'lab reading requested');
});

test('"Add an item from this document" opens the form with it chosen', async () => {
  const { target, calls } = await mounted();
  qa(target, '.tab')[4].click();
  btn(qa(target, '.rec-doc')[1], /^Add an item from this document$/).click();
  const addPane = pane(target, 'Add an item');
  assert.equal(addPane.hidden, false);
  const form = q(addPane, 'form');
  assert.equal(q(form, '#rec-doc').value, 'doc2');
  setVal(q(form, '#rec-display'), 'Sprained ankle');
  form.dispatch('submit');
  await tick(10);
  const post = calls.find((c) => c.path === '/api/records/items'
    && c.opts.method === 'POST');
  assert.equal(post.opts.body.document_id, 'doc2');
});

test('a requested lab reading reports its outcome and links to Labs', async () => {
  const docs = [DOCS[0], { ...DOCS[1], ocr_status: 'requested',
    ocr_job_id: 'job9' }];
  const made = await mounted({ docs, jobs: { job9: { status: 'done',
    result: { status: 'needs_review', error: 'not_a_lab_report', facts: 0 } } } });
  qa(made.target, '.tab')[4].click();
  await tick(10);
  const card = qa(made.target, '.rec-doc')[1];
  assert.match(textOf(q(card, '.rec-ocr')), /No lab results were found/);
  assert.ok(!btn(card, /^Read lab results$/), 'not offered twice');
  btn(card, /^Open Labs$/).click();
  assert.deepEqual(made.navs, ['/app/labs']);

  // job lookup unavailable: a neutral line, still no raw status words
  const other = await mounted({ docs });
  qa(other.target, '.tab')[4].click();
  await tick(10);
  const line = textOf(q(qa(other.target, '.rec-doc')[1], '.rec-ocr'));
  assert.match(line, /Sent to Labs to read/);
  assert.ok(!/requested|OCR/.test(line), line);
});

// The last job can take many timer turns even with a zero polling interval.
// Wait for actual completion, not for a fixed CPU/scheduler budget.
async function waitForIntake(up, count) {
  const deadline = Date.now() + 2000;
  while (Date.now() < deadline) {
    const rows = qa(up, '.rec-intakerow');
    if (rows.length === count && rows.every(r => r.getAttribute('aria-busy') === 'false')) return;
    await tick(5);
  }
  assert.fail(`Timed out waiting for ${count} completed upload rows`);
}

test('upload tab: any files, one at a time, each read and explained', async () => {
  const { target, uploads, calls } = await mounted();
  qa(target, '.tab')[3].click();
  const up = pane(target, 'Upload or import');
  assert.ok(up, 'upload pane present');
  const [docIn, ...others] = [...qa(up, 'input')].filter(
    (i) => i.getAttribute('type') === 'file');
  assert.equal(others.length, 0, 'one way in for every kind of file');
  assert.equal(docIn.getAttribute('accept'), null, 'no kind of file is filtered out');
  assert.ok(docIn.hasAttribute('multiple'));
  assert.match(textOf(up), /PDFs, photos and scans, Word and OpenDocument files, spreadsheets, text, web pages, e-mails/);
  assert.match(textOf(up), /Nothing goes on your list until you say so\./);
  assert.match(textOf(q(up, 'label')), /choose them \(you can pick several\)/);
  assert.ok(!/custody|bundle|R4|OCR|JSON/.test(textOf(up)), 'no jargon');

  docIn.files = [{ name: 'letter.pdf', size: 2048 }, { name: 'notes.docx', size: 900 }];
  docIn.dispatch('change');
  await waitForIntake(up, 2);
  // one request per file, so each has its own progress and its own answer
  assert.deepEqual(uploads, [
    { path: '/api/records/documents', names: ['letter.pdf'] },
    { path: '/api/records/documents', names: ['notes.docx'] }]);
  const reads = calls.filter((c) => /\/read$/.test(c.path) && c.opts.method === 'POST');
  assert.deepEqual(reads.map((c) => c.path), ['/api/records/documents/up-letter.pdf/read',
    '/api/records/documents/up-notes.docx/read']);
  const rows = qa(up, '.rec-intakerow');
  assert.equal(rows.length, 2);
  assert.match(textOf(rows[0]), /letter\.pdf/);
  assert.match(textOf(rows[0]), /2\.0 kB/);
  assert.match(textOf(rows[0]), /Read\s*This looks like a visit note from March 2026\. BALM found 3 medicines to check\./);
  assert.match(textOf(rows[0]), /Only fixed rules read this document\./);
  assert.equal(rows[0].getAttribute('aria-busy'), 'false');
  // what to do next: the queue first
  const next = [...qa(q(up, '.rec-intake').parentNode, 'button')].map(textOf);
  assert.deepEqual(next.slice(-3), ['Check 6 entries', 'See your documents', 'Clear this list']);
  btn(up, /^Check 6 entries$/).click();
  assert.equal(pane(target, 'To check').hidden, false);
});

test('upload tab: refusals, files BALM cannot open, imports and archives are said in words', async () => {
  const stored = { id: 'd-old', filename: 'old.doc', doc_kind: 'file', size: 600,
    read: { status: 'stored_only', why_not: 'This is an older Word, Excel or PowerPoint file (.doc, .xls or .ppt). BALM cannot open that format here.',
      suggestion: 'Open it and save it as PDF, or as .docx or .xlsx, then add that.',
      summary: 'This is an older Word, Excel or PowerPoint file (.doc, .xls or .ppt). BALM cannot open that format here. It is stored exactly as you gave it. Open it and save it as PDF, or as .docx or .xlsx, then add that.' } };
  const answers = {
    'fake.pdf': [{ filename: 'fake.pdf', error: 'unsupported_type' }],
    'empty.txt': [{ filename: 'empty.txt', error: 'empty_file' }],
    'old.doc': [{ document: stored }],
    'export.json': [{ document: { ...DOCS[0], id: 'd-fhir' }, imported: true, items: [],
      report: { entries: 4, created: 2, skipped: 2, duplicates: 0, patient: null } }],
    'records.zip': [
      { document: { ...DOCS[1], id: 'z1', filename: 'records.zip / visit.txt', read: null }, from_archive: 'records.zip' },
      { document: { ...DOCS[1], id: 'z2', filename: 'records.zip / labs.pdf', read: null }, from_archive: 'records.zip' },
      { filename: 'records.zip', archive_notes: ['locked.pdf is locked with a password and was left out.'] }],
  };
  const made = await mounted({ readJobs: { z2: { fail: true } } });
  made.setUploadResult((files) => answers[files[0].name]);
  const { target, calls } = made;
  qa(target, '.tab')[3].click();
  const up = pane(target, 'Upload or import');
  const docIn = q(up, 'input');
  docIn.files = Object.keys(answers).map((name) => ({ name, size: 10 }));
  docIn.dispatch('change');
  await tick(60);
  const rows = qa(up, '.rec-intakerow').map(textOf);
  assert.equal(rows.length, 6, 'the archive became two rows');
  assert.match(rows[0], /fake\.pdf.*Not stored\s*That file is named as a PDF or a picture, but it is something else/);
  assert.match(rows[1], /empty\.txt.*Not stored\s*That file is empty\./);
  assert.match(rows[2], /old\.doc.*Stored\s*This is an older Word, Excel or PowerPoint file.*stored exactly as you gave it.*save it as PDF/);
  assert.match(rows[3], /export\.json.*Imported\. Added 2 items to your list \(the file had 4 entries\)\. 2 entries were skipped/);
  assert.match(rows[4], /records\.zip \/ visit\.txt.*This looks like a visit note/);
  assert.match(rows[5], /records\.zip \/ labs\.pdf.*Stored\. BALM could not finish reading it; open Documents to try again\..*locked\.pdf is locked with a password/);
  for (const row of rows) assert.ok(!/unsupported_type|empty_file|stored_only|RuntimeError/.test(row), row);
  // nothing that was refused, imported or cannot be opened is sent for reading
  const reads = calls.filter((c) => /\/read$/.test(c.path)).map((c) => c.path);
  assert.deepEqual(reads, ['/api/records/documents/z1/read', '/api/records/documents/z2/read']);

  // a drop with no files in it says so; a failed upload says so too
  q(up, '.rec-drop').dispatch('drop', { dataTransfer: { files: [] } });
  assert.match(textOf(q(up, '.rec-note')), /^No file was dropped\./);
  const tooBig = new Error('too large'); tooBig.status = 413; tooBig.code = 'too_large';
  made.setUploadResult(() => tooBig);
  q(up, '.rec-drop').dispatch('drop', { dataTransfer: { files: [{ name: 'huge.pdf', size: 9e9 }] } });
  await tick(20);
  assert.match(textOf(qa(up, '.rec-intakerow').pop()), /huge\.pdf.*Not stored\s*That file is too large to store\./);
});

test('upload tab: a reading that takes long is left to finish on its own', async () => {
  const made = await mounted({ readJobs: { 'up-slow.pdf': { never: true } } });
  qa(made.target, '.tab')[3].click();
  const up = pane(made.target, 'Upload or import');
  const docIn = q(up, 'input');
  docIn.files = [{ name: 'slow.pdf', size: 10 }];
  docIn.dispatch('change');
  await waitForIntake(up, 1);
  const row = textOf(q(up, '.rec-intakerow'));
  assert.match(row, /Still being read\. You can leave this page; it will be under Documents\./);
  const asks = made.calls.filter((c) => c.path === '/api/records/jobs/rj-up-slow.pdf').length;
  assert.equal(asks, 20, 'the page stops asking; the job goes on');
});

test('to check: every entry shows the words it came from and who found it', async () => {
  const { target } = await mounted({ docs: [...DOCS, READ_DOC], entries: ENTRIES });
  assert.match(textOf(qa(target, '.tab')[1]), /^To check \(2\)$/);
  qa(target, '.tab')[1].click();
  const check = pane(target, 'To check');
  assert.match(textOf(check), /Nothing is on your list until you add it\./);
  const group = q(check, '.rec-group');
  assert.match(textOf(q(group, 'h2')), /^Discharge summary: DISCHARGE SUMMARY \(2026-03-14\)$/);
  const cards = qa(check, '.rec-entry');
  assert.equal(cards.length, 2);
  assert.match(textOf(cards[0]), /^Medicine\s*Metformin 500 mg tablet \(synthetic\)\s*Active/);
  assert.match(textOf(cards[0]), /Directions\s*twice daily/);
  assert.equal(textOf(q(cards[0], '.rec-quote')),
    '\u201c- Metformin 500 mg tablet, twice daily\u201dFrom summary.docx, page 2');
  assert.match(textOf(q(cards[0], '.rec-foundby')), /^Found by a fixed rule in the Discharge Medications section\.$/);
  assert.match(textOf(cards[1]), /^Condition\s*Community-acquired pneumonia \(synthetic\)\s*Active\s*Mar 10, 2026/);
  assert.match(textOf(q(cards[1], '.rec-foundby')), /^Suggested by the AI model\. Check it against the words above\.$/);
  assert.deepEqual([...qa(cards[0], 'button')].map(textOf), ['Add to my list', 'Change it first', 'Not right']);
  assert.ok(!/pending|proposal|rule:|model:|item_status/.test(textOf(check)), 'no internal words');
});

test('to check: add, change first, not right, and add all', async () => {
  const made = await mounted({ docs: [...DOCS, READ_DOC], entries: ENTRIES });
  const { target, calls } = made;
  qa(target, '.tab')[1].click();
  const check = pane(target, 'To check');
  const posts = () => calls.filter((c) => /\/proposals\//.test(c.path) && c.opts.method === 'POST');

  // "Not right": nothing is added
  btn(qa(check, '.rec-entry')[1], /^Not right$/).click();
  await tick(10);
  assert.equal(posts()[0].path, '/api/records/proposals/doc4p02/dismiss');
  assert.equal(qa(check, '.rec-entry').length, 1);
  assert.match(textOf(qa(target, '.tab')[1]), /^To check \(1\)$/);

  // "Change it first": a form with what BALM read; only the changes are sent
  btn(q(check, '.rec-entry'), /^Change it first$/).click();
  const form = q(check, 'form');
  assert.equal(q(form, '#rec-e-doc4p01-display').value, 'Metformin 500 mg tablet (synthetic)');
  assert.equal(q(form, '#rec-e-doc4p01-note').value, 'twice daily');
  assert.match(textOf(form), /Directions \(optional\)/);
  setVal(q(form, '#rec-e-doc4p01-display'), '');
  form.dispatch('submit');
  await tick(5);
  assert.match(textOf(q(form, '.form-error')), /Please enter a name\./);
  assert.equal(posts().length, 1, 'nothing sent');
  setVal(q(form, '#rec-e-doc4p01-display'), 'Metformin 500 mg');
  setVal(q(form, '#rec-e-doc4p01-effective_dt'), '2026-03-14');
  form.dispatch('submit');
  await tick(10);
  assert.deepEqual(posts()[1], { path: '/api/records/proposals/doc4p01/confirm',
    opts: { method: 'POST', body: { display: 'Metformin 500 mg', effective_dt: '2026-03-14' },
      signal: posts()[1].opts.signal } });
  assert.match(textOf(q(check, '.empty')), /Nothing to check/);
  assert.match(textOf(qa(target, '.tab')[1]), /^To check$/);

  // "Add all": asked once, then each entry is confirmed as BALM read it
  const again = await mounted({ docs: [...DOCS, READ_DOC], entries: ENTRIES });
  qa(again.target, '.tab')[1].click();
  btn(pane(again.target, 'To check'), /^Add all 2 to my list$/).click();
  await tick(5);
  const dialog = document.querySelector('dialog');
  assert.match(textOf(dialog), /Add all 2 to your list\?/);
  btn(dialog, /^Add all$/).click();
  await tick(20);
  assert.deepEqual(again.calls.filter((c) => /\/confirm$/.test(c.path)).map((c) => c.path),
    ['/api/records/proposals/doc4p01/confirm', '/api/records/proposals/doc4p02/confirm']);
});

test('to check: a visit, a lab report and a refusal each say what will happen', async () => {
  const doc = ENTRIES[0].document;
  const visit = { id: 'doc4p03', document_id: 'doc4', target: 'visit', kind: 'visit', status: 'pending',
    display: 'Visit: Lakeside General Hospital (synthetic)', item_status: null, effective_dt: '2026-03-10',
    value: { facility: 'Lakeside General Hospital (synthetic)', provider: 'Dr. Jordan Sample', reason: 'Hospital stay', summary: '' },
    quote: 'Admission Date: 03/10/2026', source: 'rule', where: 'its date line', document: doc };
  const labs = { id: 'doc4p04', document_id: 'doc4', target: 'labs', kind: 'labs', status: 'pending',
    display: 'Lab values in this report', item_status: null, effective_dt: '2026-03-02', value: null,
    quote: 'Collected: 03/02/2026', source: 'rule', where: 'the whole report', document: doc };
  const made = await mounted({ docs: [READ_DOC], entries: [visit, labs] });
  qa(made.target, '.tab')[1].click();
  const cards = qa(pane(made.target, 'To check'), '.rec-entry');
  assert.match(textOf(cards[0]), /^Visit.*Where\s*Lakeside General Hospital \(synthetic\)\s*Seen by\s*Dr\. Jordan Sample\s*Reason\s*Hospital stay/);
  assert.deepEqual([...qa(cards[0], 'button')].map(textOf), ['Add to Visits', 'Change it first', 'Not right']);
  assert.deepEqual([...qa(cards[1], 'button')].map(textOf), ['Send to Labs', 'Not right']);
  assert.ok(!btn(pane(made.target, 'To check'), /^Add all/), 'only list entries are added in one go');
  btn(cards[0], /^Change it first$/).click();
  const form = q(pane(made.target, 'To check'), 'form');
  assert.equal(q(form, '#rec-e-doc4p03-facility').value, 'Lakeside General Hospital (synthetic)');
  setVal(q(form, '#rec-e-doc4p03-provider'), 'Dr. J. Sample');
  form.dispatch('submit');
  await tick(10);
  const sent = made.calls.find((c) => /doc4p03\/confirm$/.test(c.path));
  assert.deepEqual(sent.opts.body, { provider: 'Dr. J. Sample' });

  // a refusal from the server is restated, never shown raw
  const err = new Error('this entry was already confirmed'); err.status = 400; err.code = 'bad_request';
  const refused = await mounted({ docs: [READ_DOC], entries: ENTRIES, answerError: err });
  qa(refused.target, '.tab')[1].click();
  btn(q(pane(refused.target, 'To check'), '.rec-entry'), /^Add to my list$/).click();
  await tick(10);
  assert.equal(qa(pane(refused.target, 'To check'), '.rec-entry').length, 2, 'still waiting');
});

test('documents tab: what each document is, how it was read, and what waits', async () => {
  const unreadable = { ...DOCS[1], id: 'doc5', filename: 'old.doc', doc_kind: 'file',
    read: { status: 'stored_only', summary: 'This is an older Word file. It is stored exactly as you gave it. Save it as PDF and add that.' } };
  const failedModel = { ...READ_DOC, id: 'doc6', filename: 'note.txt', to_check: 0, text_chars: 0,
    read: { ...READ_DOC.read, methods: ['vision'], pages: 1, notes: [], model: { status: 'failed', code: 'ai_timeout' } } };
  const { target } = await mounted({ docs: [READ_DOC, unreadable, failedModel], entries: ENTRIES });
  qa(target, '.tab')[4].click();
  const [read, stored, failed] = qa(target, '.rec-doc');
  assert.match(textOf(read), /summary\.docx\s*Document/);
  assert.equal(textOf(q(read, '.rec-doclabel')), 'Discharge summary: DISCHARGE SUMMARY (2026-03-14)');
  assert.match(textOf(q(read, '.rec-read')), /^Read\s*This looks like a discharge summary from March 2026\./);
  assert.equal(textOf(q(read, '.rec-readhow')),
    'Read from the file\u2019s own text and text recognition on this server (tesseract) \u00b7 2 pages');
  assert.match(textOf(read), /hard to make out/);
  assert.match(textOf(read), /Only fixed rules read this document\. To let the AI model look for more, turn on AI processing/);
  assert.deepEqual([...qa(read, 'button')].map(textOf), ['Read it again', 'View the text',
    'Check 2 entries', 'Add an item from this document', 'Download', 'Delete']);
  assert.ok(!btn(read, /AI model$/), 'a Word file has no picture pages to hand to the model');
  assert.match(textOf(q(stored, '.rec-read')), /^Stored only\s*This is an older Word file\./);
  assert.ok(!btn(stored, /^Read/), 'nothing here can open it');
  assert.match(textOf(failed), /Read from the AI vision model/);
  assert.match(textOf(failed), /The AI model did not answer, so only fixed rules read this document\./);
  assert.ok(!/ai_timeout|stored_only|doc_class/.test(textOf(target)));
});

test('documents tab: "Read this document" follows the reading and shows the outcome', async () => {
  const made = await mounted({ docs: [DOCS[1]] });
  qa(made.target, '.tab')[4].click();
  btn(q(made.target, '.rec-doc'), /^Read this document$/).click();
  assert.match(textOf(q(made.target, '.rec-read')), /^Reading\s*BALM is reading this document/);
  await tick(20);
  const paths = made.calls.map((c) => c.path);
  assert.ok(paths.includes('/api/records/documents/doc2/read'));
  assert.ok(paths.includes('/api/records/jobs/rj-doc2'));
  assert.ok(paths.lastIndexOf('/api/records/documents') > paths.indexOf('/api/records/jobs/rj-doc2'),
    'the list is loaded again once the reading is done');

  // a reading that fails says so, in words, and the document stays
  const bad = await mounted({ docs: [DOCS[1]], readJobs: { doc2: { fail: true } } });
  qa(bad.target, '.tab')[4].click();
  btn(q(bad.target, '.rec-doc'), /^Read this document$/).click();
  await tick(20);
  assert.equal(qa(bad.target, '.rec-doc').length, 1);
});

test('documents tab: a scan read by text recognition can be handed to the AI model instead', async () => {
  const scan = { ...READ_DOC, id: 'doc7', doc_kind: 'pdf', filename: 'scan.pdf', to_check: 0,
    read: { ...READ_DOC.read, methods: ['ocr'], model: { status: 'ok' }, notes: [] } };
  const made = await mounted({ docs: [scan] });
  qa(made.target, '.tab')[4].click();
  btn(q(made.target, '.rec-doc'), /^Read the pictures with the AI model$/).click();
  await tick(20);
  const asked = made.calls.find((c) => c.path === '/api/records/documents/doc7/read');
  assert.deepEqual(asked.opts.body, { pictures: 'model' });

  // without the consent the refusal says what to turn on, not a code
  const err = new Error('ai_processing'); err.code = 'consent_required'; err.status = 409;
  const { degradeMessage } = await import('../../../static/lanes/records/model.js');
  assert.match(degradeMessage(err), /^Reading with the AI model needs your permission\. Turn on AI processing/);
});

test('documents tab: the text beside the original, page by page', async () => {
  const text = { text: 'Page one words\n\nPage two words', has_preview: true,
    pages: [{ n: 1, method: 'text', start: 0, end: 14 }, { n: 2, method: 'ocr', start: 16, end: 30 }] };
  const { target, calls } = await mounted({ docs: [READ_DOC], text });
  qa(target, '.tab')[4].click();
  btn(q(target, '.rec-doc'), /^View the text$/).click();
  await tick(10);
  assert.ok(calls.find((c) => c.path === '/api/records/documents/doc4/text'));
  const viewer = q(target, '.rec-viewer');
  assert.deepEqual(qa(viewer, 'h3').map(textOf), ['What BALM read', 'The original']);
  assert.equal(textOf(q(viewer, '.rec-text')), 'Page one words');
  assert.match(textOf(viewer), /Page 1 of 2/);
  assert.match(textOf(viewer), /This is the file\u2019s own text\./);
  const img = q(viewer, 'img');
  assert.equal(img.getAttribute('src'), '/api/records/documents/doc4/preview?page=1');
  assert.match(img.getAttribute('alt'), /Page 1 of summary\.docx as you uploaded it/);
  assert.equal(btn(viewer, /^Previous page$/).disabled, true);
  btn(viewer, /^Next page$/).click();
  const second = q(target, '.rec-viewer');
  assert.equal(textOf(q(second, '.rec-text')), 'Page two words');
  assert.match(textOf(second), /Read by text recognition on this server \(tesseract\)\. Check it against the original\./);
  assert.equal(q(second, 'img').getAttribute('src'), '/api/records/documents/doc4/preview?page=2');
  btn(q(target, '.rec-doc'), /^Close the text$/).click();
  assert.equal(q(target, '.rec-viewer'), null);

  // a kind of file that cannot be shown says so and still gives the text
  const plain = await mounted({ docs: [READ_DOC], text: { text: 'Only words', pages: [], has_preview: false } });
  qa(plain.target, '.tab')[4].click();
  btn(q(plain.target, '.rec-doc'), /^View the text$/).click();
  await tick(10);
  assert.equal(q(plain.target, '.rec-viewer img'), null);
  assert.match(textOf(q(plain.target, '.rec-viewer')), /This kind of file cannot be shown here\. Download it to compare/);
});

test('a link from another card opens that document with its text, or that entry on the list', async () => {
  const { ui } = await import('../../../static/kit/balm.js');
  const said = [];
  const realToast = ui.toast;
  ui.toast = (text, tone) => { said.push([text, tone]); };
  const open = async (target, opts = {}) => {
    const made = makeCtx(opts);
    made.ctx.open = target;
    const root = new StubNode('div');
    const view = await page.mount(root, made.ctx);
    return { target: root, view, ...made };
  };
  try {
    // a document that was read: the Documents tab, with its text open
    const text = { text: 'Words of the document', pages: [], has_preview: false };
    const doc = await open({ type: 'document', id: 'doc4' }, { docs: [DOCS[1], READ_DOC], text });
    assert.equal(qa(doc.target, '.tab')[4].getAttribute('aria-selected'), 'true');
    assert.equal(pane(doc.target, 'Documents').hidden, false);
    assert.equal(doc.calls.filter((c) => c.path === '/api/records/documents/doc4/text').length, 1);
    const viewer = q(doc.target, '.rec-viewer');
    assert.equal(textOf(q(viewer, '.rec-text')), 'Words of the document');
    assert.equal(viewer.parentNode, doc.view.docRows.doc4, 'under the document that was asked for');
    assert.match(textOf(doc.view.docRows.doc4), /summary\.docx/);
    // one that was never read: the tab and the row, nothing fetched
    const bare = await open({ type: 'document', id: 'doc2' });
    assert.equal(qa(bare.target, '.tab')[4].getAttribute('aria-selected'), 'true');
    assert.equal(q(bare.target, '.rec-viewer'), null);
    assert.ok(!bare.calls.some((c) => /\/text$/.test(c.path)));
    // an entry on the list: its detail is open under its row
    const item = await open({ type: 'item', id: 'b' });
    assert.equal(qa(item.target, '.tab')[0].getAttribute('aria-selected'), 'true');
    const detail = q(item.target, '.rec-detail');
    assert.match(textOf(detail), /Peanut allergy \(synthetic\)/);
    assert.equal(detail.parentNode, item.view.itemRows.b);
    assert.deepEqual(said, []);
    // a record that is gone says so and the card opens as usual
    const gone = await open({ type: 'document', id: 'nope' });
    assert.equal(qa(gone.target, '.tab')[0].getAttribute('aria-selected'), 'true');
    const lost = await open({ type: 'item', id: 'nope' });
    assert.equal(q(lost.target, '.rec-detail'), null);
    assert.deepEqual(said, [['That document could not be opened. It may have been deleted.', 'hold'],
      ['That entry could not be opened. It may have been deleted.', 'hold']]);
    // another card's kind of record changes nothing
    const other = await open({ type: 'visit', id: 'a' });
    assert.equal(qa(other.target, '.tab')[0].getAttribute('aria-selected'), 'true');
    assert.equal(q(other.target, '.rec-detail'), null);
    assert.equal(said.length, 2);
  } finally { ui.toast = realToast; }
});

test('documents tab: search inside the documents that were read', async () => {
  const search = { count: 1, documents_read: 1, documents: 2, hits: [{ document_id: 'doc4',
    filename: 'summary.docx', label: READ_DOC.label, doc_kind: 'office', count: 2,
    snippets: [{ before: 'Discharge Medications: -', match: 'Metformin', after: '500 mg tablet, twice daily', offset: 400 }] }] };
  const text = { text: 'Only words', pages: [], has_preview: false };
  const { target, calls } = await mounted({ docs: [DOCS[1], READ_DOC], search, text });
  qa(target, '.tab')[4].click();
  const docsPane = pane(target, 'Documents');
  const form = q(docsPane, 'form');
  assert.match(textOf(q(form, 'label')), /^Search inside your documents$/);
  setVal(q(form, 'input'), 'm');
  form.dispatch('submit');
  await tick(5);
  assert.match(textOf(docsPane), /Type at least two letters to search\./);
  assert.equal(calls.filter((c) => c.path.startsWith('/api/records/search')).length, 0);
  setVal(q(form, 'input'), 'metformin 500');
  form.dispatch('submit');
  await tick(10);
  assert.ok(calls.find((c) => c.path === '/api/records/search?q=metformin%20500'));
  assert.match(textOf(q(docsPane, '.rec-searchline')),
    /^1 document holds \u201cmetformin 500\u201d\. 1 document was not searched because it has not been read\.$/);
  const hit = q(docsPane, '.rec-hit');
  assert.match(textOf(hit), /summary\.docx.*2 places/);
  assert.equal(textOf(q(hit, 'mark')), 'Metformin');
  btn(hit, /^View the text$/).click();
  await tick(10);
  assert.ok(q(target, '.rec-viewer'), 'the hit opens the text of its document');
  btn(docsPane, /^Clear search$/).click();
  assert.equal(q(docsPane, '.rec-hit'), null);
});

test('"Download my list" asks for the FHIR export', async () => {
  const { target } = await mounted();
  const b = q(target, '.rec-export');
  assert.equal(b.hidden, false);
  assert.match(textOf(b), /^Download my list$/);
  const seen = [];
  const realCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const n = realCreate(tag);
    if (tag === 'a') seen.push(n);
    return n;
  };
  try { b.click(); } finally { document.createElement = realCreate; }
  assert.equal(seen.length, 1);
  assert.equal(seen[0].getAttribute('href'), '/api/records/export/fhir');
});

/* ------------------------------ where a document's text stands (2026-11-10) */
const WORDS = {
  reading: 'BALM is reading the text of this document. It usually takes less than a minute; a long scan takes a few minutes.',
  read: 'BALM has read the text of this document (2,345 characters, from the file\u2019s own text).',
  none: 'BALM found no text in this file.',
  ask: 'If it is a scan or a photo, press "Read the pictures with the AI model" to let the AI read it. '
    + 'That needs AI processing switched on under Account, then Consents.',
  locked: 'This PDF is locked with a password, so BALM cannot read it.',
  unlock: 'Open it with its password, print or export it to a new PDF without one, and add that.',
};

function textDocs() {
  const base = { ...DOCS[1], text_chars: 0, to_check: 0, links: [], read: null };
  return [
    { ...base, id: 't1', filename: 'report.pdf', read_state: 'reading', read_how: [],
      read_state_words: WORDS.reading, read_can_do: '' },
    { ...base, id: 't2', filename: 'scan.pdf', read_state: 'no_text', read_how: [], read_reason: 'no_words',
      read_state_words: WORDS.none, read_can_do: WORDS.ask },
    { ...base, id: 't3', filename: 'locked.pdf', read_state: 'could_not_read', read_how: [],
      read_reason: 'pdf_locked', read_state_words: WORDS.locked, read_can_do: WORDS.unlock },
    { ...base, id: 't4', filename: 'long.pdf', read_state: 'text_read', read_how: ['text', 'ocr'],
      text_chars: 600000, read_in_part: true,
      read_state_words: 'BALM has read the text of this document (600,000 characters, from the file\u2019s own text and text recognition on this server).',
      read_in_part_note: 'BALM read part of this document: the first 300 of its 812 pages were read.',
      read_can_do: 'Press "Read this document" to have more of it read.' },
  ];
}

/* A page whose document list can change between two looks. */
async function mountedWithDocs(get) {
  const made = makeCtx({ docs: [] });
  const api = made.ctx.api;
  const looks = [];
  const ctx = { ...made.ctx, api: async (path, opts = {}) => {
    if (path === '/api/records/documents' && !opts.method) {
      looks.push(1);
      const docs = get().map((d) => ({ ...d }));
      return { documents: docs, count: docs.length };
    }
    return api(path, opts);
  } };
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, looks, ...made };
}

test('documents tab: every document says where its text stands, in plain words', async () => {
  const docs = textDocs().slice(1);        // nothing still being read: the page does not look again
  const { target, looks } = await mountedWithDocs(() => docs);
  qa(target, '.tab')[4].click();
  const [none, locked, long] = qa(target, '.rec-doc');
  assert.equal(textOf(q(none, '.rec-textstate')), 'No text found ' + WORDS.none);
  assert.match(textOf(none), /press "Read the pictures with the AI model"/);
  assert.ok(btn(none, /^Read the pictures with the AI model$/), 'the button the sentence names is there');
  assert.ok(btn(none, /^Read this document$/));
  assert.ok(!q(none, '.rec-read'), 'no second line saying "not read yet"');
  assert.equal(textOf(q(locked, '.rec-textstate')), 'Could not be read ' + WORDS.locked);
  assert.match(textOf(locked), /print or export it to a new PDF without one/);
  assert.match(textOf(q(long, '.rec-textstate')), /^Text read BALM has read the text of this document \(600,000 characters/);
  assert.match(textOf(long), /the first 300 of its 812 pages were read/);
  assert.match(textOf(long), /Press "Read this document" to have more of it read/);
  assert.match(textOf(q(long, '.rec-read')), /^BALM has not looked for entries in this document yet/);
  assert.ok(btn(long, /^View the text$/), 'text read at storing can be opened');
  assert.ok(!/Not read yet|text_read|no_text|could_not_read|pdf_locked|no_words/.test(textOf(target)));
  await tick(10);
  assert.equal(looks.length, 1, 'with nothing being read the list is asked for once');
  page.unmount();
});

test('documents tab: a text still being read is followed until it is there', async () => {
  Object.assign(pageModule.timing, { textEach: 0, textMost: 50 });
  let docs = textDocs().slice(0, 1);
  const { target, looks } = await mountedWithDocs(() => docs);
  qa(target, '.tab')[4].click();
  assert.equal(textOf(q(target, '.rec-textstate')), 'Reading the text ' + WORDS.reading);
  assert.ok(!btn(target, /^View the text$/));
  await tick(5);
  assert.ok(looks.length > 1, 'the page looks again while a text is being read');
  docs = [{ ...docs[0], read_state: 'text_read', read_how: ['text'], text_chars: 2345, read_state_words: WORDS.read }];
  await tick(20);
  assert.equal(textOf(q(target, '.rec-textstate')), 'Text read ' + WORDS.read);
  assert.ok(btn(target, /^View the text$/), 'and the text can be opened without reloading the page');
  const settled = looks.length;
  await tick(20);
  assert.equal(looks.length, settled, 'it stops looking once nothing is being read');
  page.unmount();
});

test('documents tab: the page stops looking after its share of tries, and when it is left', async () => {
  Object.assign(pageModule.timing, { textEach: 0, textMost: 3 });
  const docs = textDocs().slice(0, 1);
  const first = await mountedWithDocs(() => docs);
  const limit = Date.now() + 2000;
  while (first.looks.length < 4 && Date.now() < limit) await tick(5);
  await tick(30); // one further quiet interval must not produce a fifth look
  assert.equal(first.looks.length, 1 + 3, 'the first load, then three looks');
  page.unmount();
  Object.assign(pageModule.timing, { textEach: 5, textMost: 50 });
  const second = await mountedWithDocs(() => docs);
  page.unmount();
  await tick(30);
  assert.equal(second.looks.length, 1, 'a page that was left asks for nothing more');
  Object.assign(pageModule.timing, { textEach: 3000, textMost: 60 });
});

test('unmount aborts without throwing', async () => {
  await mounted();
  page.unmount();
  assert.ok(true);
});

/* ------------------------------------------------- J4: edit buffers */

test('J4: a preserved note edit does not revert a refreshed status or metadata', async () => {
  const items = [{ ...ITEMS[0] }];
  const { target, calls } = await mounted({ items });
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  setVal(q(target, '#rec-edit-notes'), 'synthetic correction');
  items[0] = { ...items[0], status: 'resolved', value: { severity: 'new' } };
  setVal(q(target, '#rec-q'), 'asthma');
  q(target, '.rec-detail form').dispatch('submit');
  await tick(5);
  const patches = calls.filter((c) => c.opts.method === 'PATCH');
  assert.deepEqual(patches.map((c) => c.opts.body),
    [{ value: { severity: 'new', note: 'synthetic correction' } }]);
});

test('J4: cancelling clears the item buffer even after filtering', async () => {
  const { target } = await mounted();
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  setVal(q(target, '#rec-edit-notes'), 'discard me');
  setVal(q(target, '#rec-q'), 'asthma');
  btn(q(target, '.rec-detail'), /^Cancel$/).click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  assert.equal(q(target, '#rec-edit-notes').value, '');
});

test('J4: a matching search keeps the unsaved correction and saves it', async () => {
  const { target, calls } = await mounted();
  q(target, '.rec-row').click(); // open Asthma
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  let form = q(target, '.rec-detail form');
  assert.ok(form, 'edit form open');
  setVal(q(form, '#rec-edit-display'), 'Asthma, mild');
  setVal(q(form, '#rec-edit-notes'), 'uses an inhaler');
  // a search that matches the item re-renders the list under the form
  setVal(q(target, '#rec-q'), 'asthma');
  assert.equal(qa(target, '.rec-row').length, 1, 'search still matches');
  form = q(target, '.rec-detail form');
  assert.ok(form, 'edit form survives the search');
  assert.equal(q(form, '#rec-edit-display').value, 'Asthma, mild',
    'the typed name is kept through the re-render');
  assert.equal(q(form, '#rec-edit-notes').value, 'uses an inhaler',
    'the typed note is kept through the re-render');
  form.dispatch('submit');
  await tick(5);
  const patch = calls.find((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'PATCH');
  assert.ok(patch, 'one PATCH carrying the typed correction');
  assert.deepEqual(patch.opts.body, { display: 'Asthma, mild',
    value: { severity: 'mild', note: 'uses an inhaler' } });
  assert.equal(q(target, '.rec-detail form'), null, 'form closed after save');
});

test('J4: the edit buffer survives a filter that hides the item, and returns with it', async () => {
  const { target, calls } = await mounted();
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  const form = q(target, '.rec-detail form');
  setVal(q(form, '#rec-edit-display'), 'Asthma, mild');
  // a search that hides the item: the form leaves the screen
  setVal(q(target, '#rec-q'), 'peanut');
  assert.equal(qa(target, '.rec-row').length, 1);
  assert.equal(q(target, '.rec-detail form'), null, 'form hidden while filtered out');
  // back again: the buffer is keyed by item id, not by the render
  setVal(q(target, '#rec-q'), '');
  const back = q(target, '.rec-detail form');
  assert.ok(back, 'edit form is back with the item');
  assert.equal(q(back, '#rec-edit-display').value, 'Asthma, mild',
    'the unsaved correction came back');
  back.dispatch('submit');
  await tick(5);
  const patch = calls.find((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'PATCH');
  assert.ok(patch, 'the correction is saved, not dropped');
  assert.equal(patch.opts.body.display, 'Asthma, mild');
});

test('J4: saving with no changes sends no PATCH and never says "Changes saved"', async () => {
  const { target, calls } = await mounted();
  q(target, '.rec-row').click();
  btn(q(target, '.rec-detail'), /^Edit$/).click();
  const form = q(target, '.rec-detail form');
  const region = document.querySelector('.toast-region');
  if (region) region.replaceChildren(); // only this save's toasts count
  form.dispatch('submit');
  await tick(5);
  assert.ok(!calls.some((c) => c.path === '/api/records/items/a'
    && c.opts.method === 'PATCH'), 'no PATCH when nothing changed');
  const said = textOf(document.querySelector('.toast-region'));
  assert.ok(!said.includes('Changes saved'), 'no false success claim: ' + said);
  assert.match(said, /Nothing changed/);
  assert.equal(q(target, '.rec-detail form'), null, 'form closed');
});
