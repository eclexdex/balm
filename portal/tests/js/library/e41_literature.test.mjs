/* ERRATA E41, literature group: the Library's note boxes. A note over the
 * server's 20,000-character limit was sent and refused, and the page said only
 * "BALM could not save that note. Try again.", which could never work. This
 * test failed on a2a8009. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/library/page.js')).default;
const { COPY, NOTE_MAX, noteError } = await import('../../../static/lanes/library/model.js');

const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const ITEM = { id: 'i1', doc_id: 'pubmed:00000001', title: 'Synthetic paper one', journal: 'J Synth', year: 2021,
  authors: '', tags: [], created: '2026-11-05T10:00:00Z', note_count: 1 };
const NOTE = { id: 'n1', item_id: 'i1', body: 'SYNTHETIC first note', created: '2026-11-06T09:00:00Z', updated: '2026-11-06T09:00:00Z' };
const toasts = () => document.body.querySelectorAll('.toast').map((t) => t.textContent);
/* Dismiss what is on screen (the kit shows one toast per sentence, so a second identical one replaces the first). */
const clearToasts = () => { for (const x of document.body.querySelectorAll('.toast-x')) x.dispatch('click'); };
const tooLong = (err) => Object.assign(new Error('note must be 1..20000 chars'), { code: 'bad_request', status: 400 });

async function openNotes({ refuse = false } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, method: opts.method || 'GET', body: opts.body });
    if (path === '/api/library/items') return { items: [{ ...ITEM }], count: 1 };
    if (path === '/api/library/stats') return { corpus: null };
    if (path === '/api/library/items/i1/notes' && opts.method === 'POST') { if (refuse) throw (refuse === true ? tooLong() : refuse); return { note: { id: 'n2' } }; }
    if (path === '/api/library/items/i1/notes') return { notes: [{ ...NOTE }] };
    if (path === '/api/library/notes/n1' && opts.method === 'PATCH') { if (refuse) throw (refuse === true ? tooLong() : refuse); return { note: { ...NOTE } }; }
    throw new Error(`unexpected ${path}`);
  };
  const target = new StubNode('div');
  await page.mount(target, { api, nav() {}, user: {}, route: 'lane', params: {} });
  target.querySelectorAll('.tab')[1].dispatch('click');
  target.querySelector('.lib-item').querySelectorAll('button').find((b) => b.textContent.startsWith('Notes')).dispatch('click');
  await tick();
  return { target, calls };
}

/* What a browser does when a person types or pastes into a box: text past the
 * box's maxlength is dropped without a word. (The attribute limits what a
 * person enters, never a value a script sets, so a test that assigns .value
 * cannot see the cut. The stub has no such rule; this applies it.) */
function typeInto(box, text) {
  const max = Number(box.getAttribute('maxlength'));
  box.value = box.hasAttribute('maxlength') && Number.isInteger(max) && max >= 0 ? text.slice(0, max) : text;
}
const LONG = 'SYNTHETIC sentence of a long note. '.repeat(720).trim();   // 25,199 characters
const sent = (calls, method) => calls.filter((c) => c.method === method);

/* Second review, blocking 3: with maxlength on the boxes a pasted note of
 * 25,000 characters was cut to its first 20,000 and saved with "Note saved". */
test('a note longer than the server keeps is not cut and saved: nothing is sent, the box keeps it all, the page says why', async () => {
  assert.equal(NOTE_MAX, 20000);
  assert.ok(LONG.length > NOTE_MAX + 5000);
  clearToasts();
  const { target, calls } = await openNotes();
  const input = target.querySelector('.lib-noteinput');
  const add = target.querySelector('.lib-noteform').querySelectorAll('button')[0];
  typeInto(input, LONG);
  add.dispatch('click');
  await tick();
  assert.equal(sent(calls, 'POST').length, 0, 'nothing is saved: not the note, and not its first 20,000 characters');
  assert.equal(input.value, LONG, 'the whole text is still in the box');
  assert.ok(toasts().some((t) => t.includes(COPY.noteTooLong)), toasts().join('|'));
  assert.ok(!toasts().some((t) => t.includes('Note saved')), toasts().join('|'));
  assert.equal(input.hasAttribute('maxlength'), false, 'a browser would cut a paste at maxlength without a word');
  assert.equal(add.hasAttribute('disabled'), false, 'the shortened note can be added');
  // the edit box too
  clearToasts();
  assert.deepEqual(toasts(), []);
  target.querySelector('.lib-note').querySelectorAll('button').find((b) => b.textContent === 'Edit').dispatch('click');
  const edit = target.querySelector('.lib-noteedit');
  typeInto(edit, LONG);
  target.querySelector('.lib-note').querySelectorAll('button').find((b) => b.textContent === 'Save note').dispatch('click');
  await tick();
  assert.equal(sent(calls, 'PATCH').length, 0);
  assert.equal(edit.hasAttribute('maxlength'), false);
  assert.equal(target.querySelector('.lib-noteedit').value, LONG, 'the edit box is still open with the whole text');
  assert.ok(toasts().some((t) => t.includes(COPY.noteTooLong)), toasts().join('|'));
  assert.ok(!toasts().some((t) => t.includes('Note saved')), toasts().join('|'));
  page.unmount();
});

test('a note of exactly the limit is saved whole', async () => {
  const { target, calls } = await openNotes();
  const input = target.querySelector('.lib-noteinput');
  const full = 'x'.repeat(NOTE_MAX);
  typeInto(input, full);
  target.querySelector('.lib-noteform').querySelectorAll('button')[0].dispatch('click');
  await tick();
  assert.equal(sent(calls, 'POST').length, 1);
  assert.equal(sent(calls, 'POST')[0].body.body, full);
  page.unmount();
});

test('a note the server refuses as too long says so, not "try again"', async () => {
  assert.equal(noteError(tooLong()), COPY.noteTooLong);
  assert.equal(noteError(Object.assign(new Error('x'), { code: 'network', status: 0 })),
    'BALM could not be reached. Check your connection, then try again.', 'other failures keep their words');
  const { target } = await openNotes({ refuse: true });
  target.querySelector('.lib-noteinput').value = 'SYNTHETIC note the server refuses';
  target.querySelector('.lib-noteform').querySelectorAll('button')[0].dispatch('click');
  await tick();
  const said = toasts();
  assert.ok(said.some((t) => t.includes(COPY.noteTooLong)), said.join('|'));
  assert.ok(!said.some((t) => t.includes('BALM could not save that note. Try again.')), said.join('|'));
  page.unmount();
});

/* Second review, non-blocking: every 400 on a note was read as "too long". */
test('a note refused for another reason is not called too long, and stays in the box', async () => {
  const other = (message) => Object.assign(new Error(message), { code: 'bad_request', status: 400 });
  for (const message of ['body must be a string', 'invalid JSON body', 'bad item id', '']) {
    assert.equal(noteError(other(message)), 'BALM could not save that note. Try again.', message);
  }
  assert.equal(noteError(other('note must be 1..20000 chars')), COPY.noteTooLong);
  clearToasts();
  const { target } = await openNotes({ refuse: other('invalid JSON body') });
  const input = target.querySelector('.lib-noteinput');
  input.value = 'SYNTHETIC note refused for another reason';
  target.querySelector('.lib-noteform').querySelectorAll('button')[0].dispatch('click');
  await tick();
  const said = toasts();
  assert.ok(said.some((t) => t.includes('BALM could not save that note. Try again.')), said.join('|'));
  assert.ok(!said.some((t) => t.includes(COPY.noteTooLong)), said.join('|'));
  assert.equal(input.value, 'SYNTHETIC note refused for another reason');
  page.unmount();
});
