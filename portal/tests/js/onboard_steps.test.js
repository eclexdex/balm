/* node --test for static/shell/onboard_steps.js: the consent screen, the first-record screen
 * and the setup preview. Fake server on the browser-strict kit domstub; synthetic data only. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom, StubNode } from './kit/domstub.mjs';
import { ApiError } from '../../static/kit/balm.js';
import {
  STEP_COPY, consentChanges, createConsentStep, uploadResults, createRecordStep, setupRows, createSetupStep,
} from '../../static/shell/onboard_steps.js';

const SRC = readFileSync(fileURLToPath(new URL('../../static/shell/onboard_steps.js', import.meta.url)), 'utf8');
const flush = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r)); };
const isDisabled = (n) => n.hasAttribute('disabled');

/* The shape GET /api/account/consent-texts returns. The words are stand-ins: the screen must
 * show whatever the server sends, word for word, so they are deliberately not the real ones. */
const TEXTS = [
  { scope: 'store', title: 'SYN keep my records', plain: 'SYN-PLAIN-STORE sentence.', allows: 'SYN-ALLOWS-STORE.', stops: 'SYN-STOPS-STORE.', default: true },
  { scope: 'ai_processing', title: 'SYN built-in AI', plain: 'SYN-PLAIN-AI sentence.', allows: 'SYN-ALLOWS-AI.', stops: 'SYN-STOPS-AI.', default: false },
  { scope: 'literature', title: 'SYN literature', plain: 'SYN-PLAIN-LIT sentence.', allows: 'SYN-ALLOWS-LIT.', stops: 'SYN-STOPS-LIT.', default: false },
  { scope: 'swarm', title: 'SYN swarm', plain: 'SYN-PLAIN-SWARM sentence.', allows: 'SYN-ALLOWS-SWARM.', stops: 'SYN-STOPS-SWARM.', default: false },
];
const ALLOWS = { store: true, ai_processing: false, literature: false, swarm: false };

function makeApi(over = {}) {
  const calls = [];
  async function api(path, opts = {}) {
    const body = opts.body === undefined ? undefined : JSON.parse(JSON.stringify(opts.body));
    calls.push({ path, method: (opts.method || 'GET').toUpperCase(), body });
    if (over[path]) { const r = await over[path](body, calls); if (r !== undefined) return r; }
    if (path === '/api/account/consent-texts') return { version: 7, texts: TEXTS, allows: { ...ALLOWS } };
    if (path === '/api/account/consents') return { consents: { ...ALLOWS, ...body.consents } };
    if (path === '/api/home/catalog') return { offered: ['imaging', 'labs', 'meds', 'records', 'visit', 'watch'], titles: { imaging: 'Imaging', labs: 'Labs', meds: 'Medications', records: 'Records', visit: 'Visits', watch: 'Watch' } };
    if (path === '/api/meds/meds') return { med: { id: 'm1', ...body } };
    if (path === '/api/records/items') return { item: { id: 'p1', ...body } };
    if (path === '/api/visit/visits') return { visit: { id: 'v1', ...body } };
    if (path === '/api/onboard/preview') return { preview: true, changed: true, cards: { after: ['records', 'meds', 'watch'], hidden: ['imaging', 'labs', 'visit'], layout_untouched: false }, comfort: { after: { tone: 'plain', reading_level: 4 } }, reminders: { status: 'ok', planned: { create: 1 } } };
    throw new ApiError('not_found', 404, 'no route');
  }
  api.calls = calls;
  api.writes = () => calls.filter((c) => c.method !== 'GET');
  return api;
}

function host() { installDom(); return new StubNode('div'); }

/* ------------------------------------------------------------------ source guards */

test('source guards: only routes that already exist; no markup, style, storage or direct network', () => {
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  for (const bad of [/innerHTML/, /outerHTML/, /insertAdjacentHTML/, /localStorage/, /sessionStorage/, /indexedDB/, /\bfetch\(/,
    /XMLHttpRequest/, /https?:\/\//, /\.style\b/, /setAttribute\(\s*['"]style/, /\beval\(/, /new Function/]) {
    assert.ok(!bad.test(code), `forbidden pattern ${bad}`);
  }
  const routes = [...new Set(code.match(/'\/api\/[a-z/-]+'/g))].sort();
  assert.deepEqual(routes, ["'/api/account/consent-texts'", "'/api/account/consents'", "'/api/home/catalog'", "'/api/meds/meds'",
    "'/api/onboard/preview'", "'/api/records/documents'", "'/api/records/items'", "'/api/visit/visits'"]);
  // the consent words come from the server; this file holds none of them
  for (const word of ['local models', 'peer-reviewed', 'encrypted with a key', 'Swarm review']) assert.equal(SRC.includes(word), false, word);
});

/* ------------------------------------------------------------------ consent */

test('consentChanges: only switches that differ from what the server has', () => {
  assert.deepEqual(consentChanges(ALLOWS, { ai_processing: true, literature: false, swarm: false }), { ai_processing: true });
  assert.deepEqual(consentChanges(ALLOWS, { ai_processing: false }), {});
  assert.deepEqual(consentChanges({ ai_processing: true }, { ai_processing: false }), { ai_processing: false });
  assert.deepEqual(consentChanges(undefined, { swarm: true, x: 'yes' }), { swarm: true });
});

test('consent screen: the server\'s own words for every consent, all off except what the account needs', async () => {
  const root = host();
  const api = makeApi();
  const step = createConsentStep(root, { api });
  assert.equal(isDisabled(step.elements.go), true, 'nothing can be saved before the choices have loaded');
  await step.ready;
  const items = root.querySelectorAll('.onb-consent-item');
  assert.deepEqual(items.map((li) => li.getAttribute('data-scope')), ['store', 'ai_processing', 'literature', 'swarm']);
  for (const [i, text] of TEXTS.entries()) {
    const li = items[i];
    // title, plain words, what it switches on, what stays off: each exactly as sent
    assert.equal(li.querySelector('h2').textContent, text.title);
    assert.equal(li.querySelector('.onb-consent-says').textContent, text.plain);
    const effects = li.querySelectorAll('.onb-consent-effect').map((p) => p.textContent);
    assert.deepEqual(effects, [STEP_COPY.consent.allows + text.allows, STEP_COPY.consent.stops + text.stops]);
    // a real checkbox, named by its title and described by its plain words
    const box = li.querySelector('input');
    assert.equal(box.getAttribute('type'), 'checkbox');
    assert.equal(box.getAttribute('id'), `onb-consent-${text.scope}`);
    assert.equal(box.getAttribute('aria-labelledby'), li.querySelector('h2').getAttribute('id'));
    assert.equal(box.getAttribute('aria-describedby'), li.querySelector('.onb-consent-says').getAttribute('id'));
  }
  const box = (scope) => root.querySelector(`#onb-consent-${scope}`);
  assert.deepEqual(['ai_processing', 'literature', 'swarm'].map((sc) => !!box(sc).checked), [false, false, false]);
  assert.ok(['ai_processing', 'literature', 'swarm'].every((sc) => !isDisabled(box(sc))));
  assert.equal(items[1].querySelector('.onb-consent-state').textContent, STEP_COPY.consent.off);
  // what the account requires is on and is not a choice here; it says where it can be changed
  assert.equal(box('store').checked, true);
  assert.equal(isDisabled(box('store')), true);
  assert.equal(items[0].querySelector('.onb-consent-fixed').textContent, STEP_COPY.consent.needed);
  assert.match(root.textContent, /open Account, then Consents/);
  assert.equal(isDisabled(step.elements.go), false);
  assert.deepEqual(api.writes(), [], 'loading the screen allows nothing');
});

test('consent screen: nothing is allowed until the button; then only what changed is sent, and the step goes on', async () => {
  const root = host();
  const api = makeApi();
  const went = [];
  const step = createConsentStep(root, { api, onContinue: (g) => went.push(g) });
  await step.ready;
  const ai = root.querySelector('#onb-consent-ai_processing');
  ai.checked = true; ai.dispatch('change');
  assert.equal(root.querySelectorAll('.onb-consent-state')[1].textContent, STEP_COPY.consent.on);
  assert.deepEqual(api.writes(), [], 'flipping a switch saves nothing by itself');
  step.elements.go.click(); await flush();
  assert.deepEqual(api.writes().map((c) => [c.method, c.path, c.body]), [['PUT', '/api/account/consents', { consents: { ai_processing: true } }]]);
  assert.equal(went.length, 1);
  assert.equal(went[0].ai_processing, true);
  assert.equal(went[0].swarm, false);
});

test('consent screen: leaving everything off sends nothing and still goes on', async () => {
  const root = host();
  const api = makeApi();
  let went = 0;
  const step = createConsentStep(root, { api, onContinue: () => { went++; } });
  await step.ready;
  step.elements.go.click(); await flush();
  assert.deepEqual(api.writes(), []);
  assert.equal(went, 1);
});

test('consent screen: coming back shows the choices already made; switching one off again is sent as off', async () => {
  const root = host();
  const api = makeApi({ '/api/account/consent-texts': () => ({ version: 7, texts: TEXTS, allows: { ...ALLOWS, ai_processing: true } }) });
  const step = createConsentStep(root, { api, onContinue: () => {} });
  await step.ready;
  const ai = root.querySelector('#onb-consent-ai_processing');
  assert.equal(ai.checked, true);
  ai.checked = false; ai.dispatch('change');
  step.elements.go.click(); await flush();
  assert.deepEqual(api.writes()[0].body, { consents: { ai_processing: false } });
});

test('consent screen: a failed save says so, changes nothing and does not go on; a failed load offers a retry', async () => {
  const root = host();
  let fail = true;
  const api = makeApi({ '/api/account/consents': () => { if (fail) throw new ApiError('internal', 500, 'boom'); } });
  let went = 0;
  const step = createConsentStep(root, { api, onContinue: () => { went++; } });
  await step.ready;
  root.querySelector('#onb-consent-swarm').checked = true;
  step.elements.go.click(); await flush();
  assert.equal(went, 0);
  assert.equal(step.elements.note.textContent, STEP_COPY.consent.saveFailed);
  assert.equal(step.elements.note.getAttribute('data-tone'), 'fail');
  assert.equal(isDisabled(step.elements.go), false);
  fail = false;
  step.elements.go.click(); await flush();
  assert.equal(went, 1);

  const other = host();
  let down = true;
  const flaky = makeApi({ '/api/account/consent-texts': () => { if (down) throw new ApiError('network', 0, 'x'); } });
  const again = createConsentStep(other, { api: flaky });
  await again.ready;
  assert.equal(again.elements.note.textContent, STEP_COPY.consent.loadFailed);
  assert.equal(other.querySelectorAll('.onb-consent-item').length, 0);
  assert.equal(isDisabled(again.elements.go), true, 'no blind continue past choices that did not load');
  down = false;
  other.querySelector('.onb-step-retry').click(); await flush();
  assert.equal(other.querySelectorAll('.onb-consent-item').length, 4);
  assert.equal(isDisabled(again.elements.go), false);
});

/* ------------------------------------------------------------------ first record */

async function recordStep(over = {}, opts = {}) {
  const root = host();
  const api = makeApi(over);
  const uploads = [];
  const upload = opts.upload || (async (path, files) => { uploads.push({ path, names: files.map((f) => f.name) }); return files.map((f) => ({ document: { id: 'd1', filename: f.name } })); });
  const went = [];
  const step = createRecordStep(root, { api, upload, onContinue: (n) => went.push(n), ...opts });
  await step.ready;
  const item = (kind) => root.querySelectorAll('.onb-record-item').find((li) => li.getAttribute('data-kind') === kind);
  return { root, api, uploads, went, step, item };
}
const submitForm = async (li) => { li.querySelector('form').dispatch('submit'); await flush(); };

test('first record: a file, a visit, a medicine, a problem, and the way to scans; skippable, and it says where to do it later', async () => {
  const t = await recordStep();
  assert.deepEqual(t.root.querySelectorAll('.onb-record-item').map((li) => li.getAttribute('data-kind')), ['file', 'visit', 'medicine', 'problem', 'scan']);
  assert.equal(t.root.querySelector('h1').textContent, STEP_COPY.record.title);
  // nothing added yet: the button says "later", and the page says where later is
  assert.equal(t.step.elements.go.textContent, STEP_COPY.record.skip);
  assert.equal(t.root.querySelector('.onb-later').textContent, STEP_COPY.record.later);
  assert.match(STEP_COPY.record.later, /Records, Imaging, Visits or Medications/);
  // every field has a label tied to it
  for (const input of t.root.querySelectorAll('.onb-record-form input')) {
    const label = t.root.querySelectorAll('label').find((l) => l.getAttribute('for') === input.getAttribute('id'));
    assert.ok(label && label.textContent.trim(), `label for ${input.getAttribute('class')}`);
  }
  // scans go through the Imaging card itself, and the page says how to get back
  const scan = t.item('scan');
  assert.equal(scan.querySelector('a').getAttribute('href'), '/app/imaging');
  assert.equal(scan.querySelector('a').getAttribute('data-nav'), '1');
  assert.match(scan.textContent, /choose Home\. It brings you back to this step/);
  t.step.elements.go.click(); await flush();
  assert.deepEqual(t.went, [0]);
  assert.deepEqual(t.api.writes(), []);
});

test('first record: each thing is saved through its card\'s own route with exactly these fields', async () => {
  const t = await recordStep();
  const file = t.item('file');
  await submitForm(file);
  assert.equal(file.querySelector('.onb-record-done').textContent, STEP_COPY.record.file.none);
  file.querySelector('.onb-record-file').files = [{ name: 'synthetic-report.pdf' }];
  await submitForm(file);
  assert.deepEqual(t.uploads, [{ path: '/api/records/documents', names: ['synthetic-report.pdf'] }]);
  assert.equal(file.querySelector('.onb-record-done').getAttribute('data-tone'), 'pass');

  const visit = t.item('visit');
  await submitForm(visit);
  assert.equal(visit.querySelector('.onb-record-done').textContent, STEP_COPY.record.visit.need);
  visit.querySelector('.onb-visit-date').value = '2026-10-31';
  visit.querySelector('.onb-visit-reason').value = '  synthetic check-up ';
  await submitForm(visit);

  const med = t.item('medicine');
  await submitForm(med);
  assert.equal(med.querySelector('.onb-record-done').textContent, STEP_COPY.record.medicine.need);
  med.querySelector('.onb-med-name').value = 'synthetic-med';
  med.querySelector('.onb-med-dose').value = '10 mg';
  await submitForm(med);

  const problem = t.item('problem');
  problem.querySelector('.onb-problem-name').value = 'synthetic sore ankle';
  await submitForm(problem);

  assert.deepEqual(t.api.writes().map((c) => [c.method, c.path, c.body]), [
    ['POST', '/api/visit/visits', { visit_date: '2026-10-31', reason: 'synthetic check-up' }],
    ['POST', '/api/meds/meds', { name: 'synthetic-med', dose: '10 mg' }],
    ['POST', '/api/records/items', { kind: 'problem', display: 'synthetic sore ankle' }],
  ]);
  // each addition is listed, the fields are cleared for another, and the button now says "Go on"
  assert.deepEqual(t.root.querySelectorAll('.onb-added li').map((li) => li.textContent), [
    'Added to Records: synthetic-report.pdf', 'Added to Visits: a visit on 2026-10-31',
    'Added to Medications: synthetic-med', 'Added to Records: synthetic sore ankle']);
  assert.equal(med.querySelector('.onb-med-name').value, '');
  assert.equal(t.step.elements.go.textContent, STEP_COPY.record.go);
  t.step.elements.go.click(); await flush();
  assert.deepEqual(t.went, [4]);
});

test('first record: a refused file and a server refusal are said in plain words and count as nothing added', async () => {
  assert.deepEqual(uploadResults([{ document: { filename: 'a.pdf' } }, { filename: 'b.txt', error: 'unsupported_type' }, { filename: 'c.pdf', error: 'empty_file' }]), [
    { ok: true, text: 'Added to Records: a.pdf' },
    { ok: false, text: 'b.txt could not be added. It must be a PDF, PNG or JPEG.' },
    { ok: false, text: 'c.pdf is empty, so it was not added.' }]);
  assert.deepEqual(uploadResults(null), []);
  const t = await recordStep({ '/api/meds/meds': () => { throw new ApiError('consent_required', 409, 'store'); } },
    { upload: async () => [{ filename: 'notes.txt', error: 'unsupported_type' }] });
  t.item('file').querySelector('.onb-record-file').files = [{ name: 'notes.txt' }];
  await submitForm(t.item('file'));
  assert.equal(t.item('file').querySelector('.onb-record-done').getAttribute('data-tone'), 'fail');
  assert.match(t.item('file').querySelector('.onb-record-done').textContent, /notes\.txt could not be added/);
  t.item('medicine').querySelector('.onb-med-name').value = 'synthetic-med';
  await submitForm(t.item('medicine'));
  assert.equal(t.item('medicine').querySelector('.onb-record-done').textContent, STEP_COPY.record.needStore);
  assert.equal(t.item('medicine').querySelector('.onb-med-name').value, 'synthetic-med', 'what was typed is kept for another try');
  assert.equal(t.step.added, 0);
  assert.equal(t.step.elements.go.textContent, STEP_COPY.record.skip);
  assert.equal(isDisabled(t.item('medicine').querySelector('button')), false);
});

test('first record: only cards this server has are offered; an unknown catalog offers them all', async () => {
  const few = await recordStep({ '/api/home/catalog': () => ({ offered: ['meds', 'labs'], titles: {} }) });
  assert.deepEqual(few.root.querySelectorAll('.onb-record-item').map((li) => li.getAttribute('data-kind')), ['medicine']);
  const unknown = await recordStep({ '/api/home/catalog': () => { throw new ApiError('network', 0, 'x'); } });
  assert.equal(unknown.root.querySelectorAll('.onb-record-item').length, 5);
});

/* ------------------------------------------------------------------ setup preview */

const PROFILE = { version: 1, conditions: ['Other health note'], medications: ['Other medicine'], worries: ['Sleep worry'], history_notes: [],
  comfort: { tone: 'plain', reading_level: 4 }, focus_cards: ['visit', 'records'],
  reminders: [{ title: 'Sort my health notes', due: '2027-03-12', every: { n: 1, unit: 'm' }, category: 'visit', card: 'visit', worry: 'Sleep worry' }] };
const TITLES = { records: 'Records', meds: 'Medications', watch: 'Watch', imaging: 'Imaging', labs: 'Labs', visit: 'Visits' };

test('setupRows: the cards, the words and the reminder Apply would set, by their names', () => {
  const C = STEP_COPY.setup;
  const report = { cards: { after: ['records', 'meds', 'watch'], hidden: ['imaging', 'labs'], layout_untouched: false }, comfort: { after: { tone: 'plain', reading_level: 4 } }, reminders: { status: 'ok' } };
  assert.deepEqual(setupRows(report, PROFILE, TITLES), [
    [C.first, 'Records, Medications, Watch'],
    [C.hidden, 'Imaging, Labs', C.hiddenHow],
    [C.talk, 'Plain words, reading level: grade 4'],
    [C.reminder, 'Sort my health notes, first on 2027-03-12, then every month'],
  ]);
  // answers that do not change the order say so; a card with no title is named by its id
  assert.deepEqual(setupRows({ cards: { after: null, hidden: [], layout_untouched: true }, comfort: { after: { tone: 'clinical', reading_level: 12 } }, reminders: { status: 'none' } }, { ...PROFILE, reminders: [] }, {}),
    [[C.first, C.usual], [C.talk, 'Medical words are OK, reading level: grade 12'], [C.reminder, C.reminderNone]]);
  assert.equal(setupRows({ cards: { after: ['zebra'], hidden: [] } }, PROFILE, {})[0][1], 'zebra');
  // a reminder that will not be added says why
  assert.equal(setupRows({ reminders: { status: 'watch_unavailable' } }, PROFILE, TITLES).at(-1)[1], C.reminderNoWatch);
  assert.equal(setupRows({ reminders: { status: 'consent_required' } }, PROFILE, TITLES).at(-1)[1], C.reminderNoStore);
  // no preview at all: still the truth that can be told from the answers alone
  assert.deepEqual(setupRows(null, PROFILE, TITLES).map((r) => r[0]), [C.talk, C.reminder]);
  assert.equal(C.every(1, 'w'), 'every week');
  assert.equal(C.every(12, 'm'), 'every year');
  assert.equal(C.every(3, 'm'), 'every 3 months');
});

test('setup screen: shows what will change before anything changes; Apply and Go back are the host\'s to act on', async () => {
  const root = host();
  const api = makeApi();
  const did = [];
  const step = createSetupStep(root, { api, profile: PROFILE, onApply: () => did.push('apply'), onBack: () => did.push('back') });
  await step.ready;
  assert.deepEqual(api.calls.map((c) => `${c.method} ${c.path}`), ['POST /api/onboard/preview', 'GET /api/home/catalog']);
  assert.deepEqual(api.calls[0].body, PROFILE, 'the preview is asked with the profile as it is');
  assert.equal(root.querySelector('.lede').textContent, STEP_COPY.setup.lede);
  assert.match(STEP_COPY.setup.lede, /Nothing has changed yet/);
  const rows = root.querySelectorAll('.onb-preview dt').map((dt, i) => [dt.textContent, root.querySelectorAll('.onb-preview dd')[i].textContent]);
  assert.deepEqual(rows.map((r) => r[0]), [STEP_COPY.setup.first, STEP_COPY.setup.hidden, STEP_COPY.setup.talk, STEP_COPY.setup.reminder]);
  assert.match(rows[0][1], /^Records, Medications, Watch$/);
  assert.match(rows[1][1], /Imaging, Labs, Visits.*Edit cards/);
  assert.equal(step.elements.note.textContent, '');
  assert.equal(step.elements.apply.textContent, STEP_COPY.setup.apply);
  step.elements.back.click(); step.elements.apply.click();
  assert.deepEqual(did, ['back', 'apply']);
  assert.deepEqual(api.writes().map((c) => c.path), ['/api/onboard/preview'], 'this screen itself applies nothing');
});

test('setup screen: when the preview cannot be had it says so and Apply still works', async () => {
  const root = host();
  const api = makeApi({ '/api/onboard/preview': () => { throw new ApiError('internal', 500, 'boom'); } });
  let applied = 0;
  const step = createSetupStep(root, { api, profile: PROFILE, onApply: () => { applied++; } });
  await step.ready;
  assert.equal(step.elements.note.textContent, STEP_COPY.setup.noPreview);
  assert.equal(step.elements.back, null);
  assert.equal(root.querySelectorAll('.onb-preview dt').length, 2);
  step.elements.apply.click();
  assert.equal(applied, 1);
});

/* S12 (2026-11-22): the first-record card asks for a medicine's name and dose and nothing else.
 * It must not send a start day, and it has no clock to make one from. */
test('the medicine card posts a name and a dose only, with no day of any kind', async () => {
  const code = SRC.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  assert.equal(/start_day|startDay|start_date|new Date|Date\.now/.test(code), false);
  const posted = code.slice(code.indexOf("const body = { name: words }"), code.indexOf("await api('/api/meds/meds'"));
  assert.ok(posted.length > 0 && posted.length < 200, 'the body is built right before it is posted');
  assert.deepEqual([...posted.matchAll(/body\.([a-z_]+)\s*=/g)].map((m) => m[1]), ['dose']);
});
