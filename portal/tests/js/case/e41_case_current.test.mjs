/* ERRATA E41, group case-current: the case page after the bug hunt of
 * 24 November, on the kit DOM stub. Synthetic data only.
 * Run: node --test tests/js/case/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

const doc = installDom();
// what a browser document has and the stub leaves out (the page listens for tab switches)
const docListeners = {};
doc.addEventListener = (t, fn) => { (docListeners[t] = docListeners[t] || []).push(fn); };
doc.removeEventListener = (t, fn) => { docListeners[t] = (docListeners[t] || []).filter((f) => f !== fn); };
doc.visibilityState = 'visible';
doc.activeElement = null;
const page = (await import('../../../static/lanes/case/page.js')).default;
const M = await import('../../../static/lanes/case/model.js');

const CASE = { id: 'c1', title: 'Synthetic knee question', condition: '', status: 'active', halt_reason: '',
  created: '2026-11-01T10:00:00+00:00', updated: '2026-11-07T09:00:00+00:00' };
const CASE_ACTIVE = CASE;
const STEPS = Array.from({ length: 9 }, (_, i) => ({ n: i + 1, state: 'todo', note: '',
  updated: '2026-11-07T09:00:00+00:00', manual: false }));

function written(questions, { id = 's1', version = 1, released = null } = {}) {
  return { id, case_id: 'c1', version, released_at: released, created: '2026-11-07T08:00:00+00:00',
    payload: { schema: 2, title: CASE.title, case_id: 'c1', status: 'active', question: CASE.title,
      lines: [
        { id: 'q1', section: 'question', text: CASE.title, origin: 'you', sources: [], status: '' },
        { id: 'h1', section: 'happened', text: `Lab results: Synthetic panel ${version}. 2 results.`, origin: 'record',
          sources: [{ ref: 'labs:r1', label: 'Synthetic panel', href: '/app/labs' }], status: '', date: '2026-11-02' },
      ],
      section_notes: {}, questions, question_origins: questions.map(() => 'you'), next_steps: [],
      suggested_questions: [], counts: { lines: 2, records: 1, yours: 1, ai: 0, sources: 1 }, reading_grade: 4,
      not_medical_advice: 'This sheet is not medical advice.' } };
}

const OFFER = { id: 'refresh_sheet-abc', kind: 'refresh_sheet', step: 8, title: 'The sheet is out of date: refresh it?',
  body: 'BALM writes a new version from the case as it is now.', action: { type: 'refresh_sheet', from: 's1' },
  steps: [8], consents: [], ready: true, set_aside: false };

function runtime() {
  const steps = STEPS.map((s) => ({ n: s.n, key: 'k', title: 't', short: 's', status: s.n < 8 ? 'done' : 'in_progress',
    by: 'balm', marked: null, waiting_on_you: false,
    needs: s.n === 8 ? [{ text: 'Refresh the sheet.', action: 'refresh_sheet' }] : [],
    evidence: [], stale: [], balm: { status: 'in_progress', needs: [], evidence: [], stale: [] }, note: '', where: [] }));
  return { question: CASE.title, question_set: false, period: { from: '2026-11-02', set_by: 'balm' }, steps,
    current_step: 8, standing: { headline: 'Step 8 of 9: Doctor visit prep.', detail: '7 of 9 steps are done.', done: 7 },
    next: { step: 8, text: 'Refresh the sheet so it shows the case as it is now.', offer: OFFER.id, href: null,
      label: null, action: 'refresh_sheet' },
    offers: [OFFER], changes: [], links: {}, records: { linked: [], new: [], others: [] }, cards: {}, reviews: [] };
}

function makeCtx({ hangTighten = false, versions = null, status = 'active' } = {}) {
  const CASE = { ...CASE_ACTIVE, status, halt_reason: status === 'halted' ? 'Synthetic pause' : '' };
  const calls = [];
  let saved = ['Do I need an X-ray?'];
  const released = written(['What I asked the doctor?'], { id: 's0', version: 1, released: '2026-11-05T15:00:00+00:00' });
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/case/cases' && !opts.method) return { cases: [CASE], count: 1 };
    if (path === '/api/case/cases/c1' && !opts.method) {
      const out = { case: CASE, steps: STEPS, links: [], notes: [], sheet: written(saved, { version: 2 }),
        current_step: 8, runtime: runtime(), state: { question: '', period_from: '', ignored: 0 }, history: [] };
      if (versions) out.versions = versions;
      return out;
    }
    if (path === '/api/case/sheets/s0' && !opts.method) return { sheet: released };
    if (path === '/api/case/cases/c1' && opts.method === 'DELETE') return { deleted: 'c1', sheets: 2 };
    if (path === '/api/case/sheets/s1' && opts.method === 'DELETE') return { deleted: 's1' };
    if (path === '/api/case/cases/c1/sheet' && opts.method === 'POST') {
      saved = opts.body.questions;            // the server keeps exactly what was sent
      return { sheet: written(saved, { version: 2 }) };
    }
    if (path === '/api/case/sheets/s1/tighten') {
      if (hangTighten) return new Promise(() => {});   // the model is still answering
      return { sheet: written(saved, { version: 2 }), wording: { status: 'unchanged' } };
    }
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls };
}

async function openCase(opts) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  await target.querySelectorAll('.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  return { target, ctx, calls };
}

const THIRTEEN = Array.from({ length: 13 }, (_, i) => `Synthetic question number ${i + 1}?`);

test('parseLines says how many lines are too long and how many are past the cap', () => {
  const r = M.parseLines(['a', 'x'.repeat(501), 'b', 'a', 'c'].join('\n'), 2, 500);
  assert.deepEqual(r.lines, ['a', 'b']);
  assert.equal(r.long, 1);
  assert.equal(r.over, 1);           // "c"; the second "a" is the same line, not a lost one
  assert.match(M.linesProblem(r, 'questions', 2, 500), /^At most 2 questions fit on the sheet/);
  assert.match(M.linesProblem(M.parseLines('x'.repeat(501), 2, 500), 'questions', 2, 500),
    /longer than 500 characters/);
  assert.equal(M.linesProblem(M.parseLines('a\nb', 2, 500), 'questions', 2, 500), '');
});

test('"Write the sheet" with 14 questions sends nothing, says why and keeps what was typed', async () => {
  const { target, calls } = await openCase();
  const long = `Synthetic long question ${'x'.repeat(490)}?`;   // 515 characters
  const typed = [...THIRTEEN.slice(0, 12), long, THIRTEEN[12]];
  const box = target.querySelector('.sheet-questions');
  box.value = typed.join('\n');
  box.dispatch('input', {});
  const go = target.querySelectorAll('.case-offer-go').find((b) => b.textContent === 'Write the sheet');
  await go.dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(!calls.some((c) => c.path === '/api/case/cases/c1/sheet'), 'nothing is sent');
  const errs = target.querySelectorAll('.case-action-err').map((e) => e.textContent).join(' ');
  assert.match(errs, /At most 12 questions fit on the sheet/);
  assert.equal(target.querySelector('.sheet-questions').value, typed.join('\n'));
  page.unmount();
});

test('"Build a new sheet version" with 13 short questions names the real reason', async () => {
  const { target, calls } = await openCase();
  const box = target.querySelector('.sheet-questions');
  box.value = THIRTEEN.join('\n');
  box.dispatch('input', {});
  const build = target.querySelectorAll('button').find((b) => b.textContent === 'Build a new sheet version');
  await build.dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const msg = target.querySelector('.sheet-err').textContent;
  assert.match(msg, /^At most 12 questions fit on the sheet/);
  assert.ok(!/too long/.test(msg));
  assert.ok(!calls.some((c) => c.path === '/api/case/cases/c1/sheet'));
  page.unmount();
});

test('a tab switch while the AI wording pass runs leaves the page locked; no second pass starts', async () => {
  const { target, calls } = await openCase({ hangTighten: true });
  const toggle = target.querySelectorAll('button').find((b) => b.textContent === 'Change or take off lines');
  await toggle.dispatch('click');
  target.querySelector('.case-wording-go').dispatch('click');      // the request never answers
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(target.querySelectorAll('button').every((b) => b.hasAttribute('disabled')));
  for (const fn of docListeners.visibilitychange || []) fn({});    // the person comes back to the tab
  await new Promise((r) => setTimeout(r, 30));
  const again = target.querySelector('.case-wording-go');
  assert.ok(again.hasAttribute('disabled'), 'still locked');
  assert.ok(target.querySelectorAll('.case-line-remove').every((b) => b.hasAttribute('disabled')));
  again.dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(calls.filter((c) => c.path === '/api/case/sheets/s1/tighten').length, 1);
  page.unmount();
});

test('every sheet version is listed; the released one can be shown again and downloaded', async () => {
  const versions = [
    { id: 's1', version: 2, released_at: null, created: '2026-11-07T08:00:00+00:00' },
    { id: 's0', version: 1, released_at: '2026-11-05T15:00:00+00:00', created: '2026-11-05T14:00:00+00:00' },
  ];
  const { target, calls } = await openCase({ versions });
  const rows = target.querySelectorAll('.case-version');
  assert.equal(rows.length, 2);
  assert.match(rows[1].textContent, /Version 1 · released/);
  const links = target.querySelectorAll('.case-version-print').map((a) => a.getAttribute('href'));
  assert.deepEqual(links, ['/api/case/sheets/s1/print', '/api/case/sheets/s0/print']);
  const show = target.querySelectorAll('.case-version-show');
  assert.equal(show.length, 1);                          // the newest is the one shown
  await show[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some((c) => c.path === '/api/case/sheets/s0' && !c.opts.method));
  const view = target.querySelector('.case-sheet-version');
  assert.ok(view, 'the released version is shown');
  assert.match(view.textContent, /Sheet version 1 · released/);
  assert.match(view.textContent, /What I asked the doctor\?/);
  assert.ok(!view.querySelectorAll('button').some((b) => /Release/.test(b.textContent)), 'read-only');
  await target.querySelector('.case-version-back').dispatch('click');
  assert.equal(target.querySelector('.case-sheet-version'), null);
  page.unmount();
});

test('a case with one sheet version lists no versions', async () => {
  const { target } = await openCase({ versions: [{ id: 's1', version: 2, released_at: null, created: '2026-11-07T08:00:00+00:00' }] });
  assert.equal(target.querySelectorAll('.case-version').length, 0);
  page.unmount();
});

async function answerDialog(yes) {
  await new Promise((r) => setTimeout(r, 5));
  const buttons = doc.body.querySelectorAll('dialog button');
  await buttons.find((b) => b.getAttribute('value') === (yes ? 'confirm' : 'cancel')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
}

test('a case can be deleted from its page, after a confirm', async () => {
  const { target, calls } = await openCase();
  target.querySelector('.case-delete').dispatch('click');
  await answerDialog(false);
  assert.ok(!calls.some((c) => c.opts.method === 'DELETE'), 'nothing without the confirm');
  target.querySelector('.case-delete').dispatch('click');
  await answerDialog(true);
  assert.ok(calls.some((c) => c.path === '/api/case/cases/c1' && c.opts.method === 'DELETE'));
  assert.equal(target.querySelector('.case-delete'), null, 'back on the list of cases');
  page.unmount();
});

test('a halted case can be deleted from its page without resuming it first', async () => {
  // resuming needs the consent to store; deleting needs none (ERRATA E29)
  const { target, calls } = await openCase({ status: 'halted' });
  assert.ok(target.querySelectorAll('button').some((b) => b.textContent === 'Resume this case'));
  const del = target.querySelector('.case-delete');
  assert.ok(del, 'the page offers to delete a halted case');
  del.dispatch('click');
  await answerDialog(true);
  assert.ok(calls.some((c) => c.path === '/api/case/cases/c1' && c.opts.method === 'DELETE'));
  assert.equal(target.querySelector('.case-delete'), null, 'back on the list of cases');
  page.unmount();
});

test('a draft sheet version can be deleted, after a confirm', async () => {
  const { target, calls } = await openCase();
  target.querySelector('.case-sheet-delete').dispatch('click');
  await answerDialog(true);
  assert.ok(calls.some((c) => c.path === '/api/case/sheets/s1' && c.opts.method === 'DELETE'));
  page.unmount();
});
