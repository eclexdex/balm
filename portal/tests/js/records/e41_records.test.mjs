/* ERRATA E41, records page: while one document is read the other documents'
 * reading buttons wait and say why; an open "Change it first" form keeps what
 * the person typed when the page reloads its lists. Synthetic data, on the
 * browser-strict kit DOM stub.
 * Run: node --test tests/js/records/e41_records.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const pageModule = await import('../../../static/lanes/records/page.js');
const page = pageModule.default;
Object.assign(pageModule.timing, { first: 0, each: 0, most: 50 });

const doc = (id, name, extra = {}) => ({ id, doc_kind: 'pdf', mime: 'application/pdf', size: 2048,
  sha256: 'ab'.repeat(32), received_at: '2026-11-03T12:00:00Z', filename: name, label: '',
  ocr_status: 'none', ocr_job_id: '', entered_by_name: 'Test Member One', import_report: null,
  read_state: 'text_read', text_chars: 400, read: null, to_check: 0, links: [], ...extra });

const tab = (root, name) => [...root.querySelectorAll('.tab')].find((b) => b.textContent.startsWith(name));
const button = (root, re) => [...root.querySelectorAll('button')].find((b) => re.test(b.textContent));
const row = (root, name) => [...root.querySelectorAll('.rec-doc')].find((r) => r.textContent.includes(name));
const pause = (ms) => new Promise((r) => { setTimeout(r, ms); });

test('while one document is read, the others\' reading buttons wait and say why', async () => {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET' });
    if (path === '/api/records/items') return { items: [], count: 0 };
    if (path === '/api/records/documents') {
      return { documents: [doc('d1', 'one.pdf'), doc('d2', 'two.pdf')], count: 2 };
    }
    if (path === '/api/records/proposals') return { proposals: [], count: 0 };
    if (/\/read$/.test(path)) return { job_id: 'job-' + path.split('/')[4], ai: true };
    if (path === '/api/records/jobs/job-d1') return { status: 'running', progress: { pct: 55, stage: 'asking the model' } };
    throw new Error('unexpected ' + path);
  };
  const target = new StubNode('div');
  await page.mount(target, { api, upload: async () => [], nav: () => {}, user: {}, route: 'lane', params: {} });
  tab(target, 'Documents').click();
  button(row(target, 'one.pdf'), /^Read this document$/).click();  // a reading that takes a while
  await pause(5);
  const second = row(target, 'two.pdf');
  for (const re of [/^Read this document$/, /^Read the pictures with the AI model$/, /^Read lab results$/]) {
    const b = button(second, re);
    if (b) assert.equal(Boolean(b.disabled), true, re + ' waits while another document is read');
  }
  assert.ok(button(second, /^Read this document$/), 'the button is still there, waiting');
  assert.match(second.textContent, /Another document is being read/);
  const before = calls.length;
  button(second, /^Read this document$/).click();
  await pause(5);
  assert.equal(calls.slice(before).filter((c) => c.path === '/api/records/documents/d2/read').length, 0);
  page.unmount();
});

test('a half-typed correction survives a reading that finishes meanwhile', async () => {
  const DOC = doc('d1', 'note.txt', { doc_kind: 'text', mime: 'text/plain', to_check: 1 });
  const DOC2 = doc('d2', 'letter.txt', { doc_kind: 'text', mime: 'text/plain' });
  const ENTRY = { id: 'd1p01', document_id: 'd1', target: 'item', kind: 'medication', status: 'pending',
    display: 'Synthdrugol 10 mg tablet', item_status: 'active', effective_dt: null, value: null,
    code: '', code_system: 'none', quote: '- Synthdrugol 10 mg tablet, once daily', page: null,
    source: 'rule', where: 'the Current Medications section',
    document: { id: 'd1', filename: 'note.txt', label: '', doc_kind: 'text' } };
  const sent = [];
  const api = async (path, opts = {}) => {
    if (path === '/api/records/items') return { items: [], count: 0 };
    if (path === '/api/records/documents') return { documents: [DOC, DOC2], count: 2 };
    if (path === '/api/records/proposals') return { proposals: [ENTRY], count: 1 };
    if (path === '/api/records/documents/d2/read') return { job_id: 'job-d2', ai: false };
    if (path === '/api/records/jobs/job-d2') {
      return { status: 'done', result: { status: 'read', summary: 'This looks like a letter.', proposals: 0 } };
    }
    if (path === '/api/records/proposals/d1p01/confirm') {
      sent.push(opts.body);
      return { proposal: { ...ENTRY, status: 'confirmed' }, created: { card: 'records', id: 'i1' } };
    }
    throw new Error('unexpected ' + path + ' ' + (opts.method || 'GET'));
  };
  const target = new StubNode('div');
  await page.mount(target, { api, upload: async () => [], nav: () => {}, user: {}, route: 'lane', params: {} });
  tab(target, 'To check').click();
  button(target, /^Change it first$/).click();
  const name = target.querySelector('#rec-e-d1p01-display');
  name.value = 'Synthdrugol 20 mg tablet';  // the person corrects the dose
  name.dispatch('input');
  tab(target, 'Documents').click();
  button(row(target, 'letter.txt'), /^Read this document$/).click();  // another reading finishes meanwhile
  await pause(30);
  tab(target, 'To check').click();
  const after = target.querySelector('#rec-e-d1p01-display');
  assert.ok(after, 'the form is still open');
  assert.equal(after.value, 'Synthdrugol 20 mg tablet');
  after.closest('form').dispatch('submit');
  await pause(30);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].display, 'Synthdrugol 20 mg tablet');
  // once answered, the next "Change it first" starts again from what BALM read
  page.unmount();
});
