/* Case page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson).
 * Run: node --test tests/js/case/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/case/page.js')).default;

const STEPS = Array.from({ length: 9 }, (_, i) => ({
  n: i + 1, state: i < 2 ? 'done' : (i === 2 ? 'needs' : 'todo'),
  note: '', updated: '2026-11-07T09:00:00+00:00',
}));

const CASE = {
  id: 'c1', title: 'Knee pain after a fall', condition: 'knee sprain',
  status: 'active', halt_reason: '', created: '2026-11-01T10:00:00+00:00',
  updated: '2026-11-07T09:00:00+00:00',
};
const HALTED = { ...CASE, status: 'halted', halt_reason: 'new scan first' };
const LINKS = [{ id: 'l1', case_id: 'c1', step_n: 5, kind: 'imaging',
  ref_id: 'study-77', label: 'MRI', created: '2026-11-06T10:00:00+00:00' }];
const NOTES = [{ id: 'n1', case_id: 'c1', body: 'Pain worse on stairs.',
  on_sheet: true, created: '2026-11-06T11:00:00+00:00' }];
const SHEET = {
  id: 's1', case_id: 'c1', version: 1, released_at: null,
  created: '2026-11-07T08:00:00+00:00',
  payload: {
    title: 'Knee pain after a fall',
    summary: 'Condition tracked: knee sprain.',
    case_id: 'c1', status: 'active', generated_ts: '2026-11-07T08:00:00+00:00',
    cited: [
      { text: 'Knee is swollen on the inner side.', refs: ['imaging:study-77'], confidence: 'records-backed' },
      { text: 'Pain worse on stairs.', refs: ['note:n1'], confidence: 'patient-verified' },
    ],
    uncited: [], missing: ['Step 3 is waiting on you: Agents read every record.'],
    questions: ['Do I need an X-ray?'],
    next_steps: ['Book a follow-up in two weeks.'],
    evidence_refs: ['imaging:study-77', 'note:n1'],
    reading_grade: 3.5,
    counts: { findings: 2, cited: 2, uncited: 0, missing: 1, questions: 1,
              next_steps: 1, sources: 2 },
    not_medical_advice: 'This sheet is not medical advice.',
  },
};

function detail(over = {}) {
  return {
    case: over.c || CASE, steps: over.steps || STEPS, links: over.links || LINKS,
    notes: over.notes || NOTES, sheet: over.sheet === undefined ? SHEET : over.sheet,
    current_step: 3,
  };
}

function makeCtx({ cases = [CASE], det = null, fail = false } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (fail) { const e = new Error('down'); e.code = 'internal'; e.status = 500; throw e; }
    if (path === '/api/case/cases' && (!opts.method || opts.method === 'GET')) {
      return { cases, count: cases.length, steps: [], statuses: [], step_states: [] };
    }
    if (path === '/api/case/cases' && opts.method === 'POST') {
      return { case: CASE, steps: [] };
    }
    const m = path.match(/^\/api\/case\/cases\/([^/]+)$/);
    if (m && (!opts.method || opts.method === 'GET')) {
      if (det) return det;
      throw Object.assign(new Error('nope'), { code: 'not_found', status: 404 });
    }
    if (m && path.endsWith('/status') && opts.method === 'POST') {
      return { case: { ...CASE, ...opts.body } };
    }
    if (path.includes('/steps/')) return { step: { n: 3, state: 'done' }, case: CASE };
    if (path.endsWith('/notes') && opts.method === 'POST') {
      return { note: { id: 'n2', body: opts.body.body, on_sheet: opts.body.on_sheet } };
    }
    if (path.endsWith('/sheet') && opts.method === 'POST') {
      return { sheet: { ...SHEET, version: 2 } };
    }
    if (path.includes('/release')) {
      return { sheet: { ...SHEET, released_at: '2026-11-07T12:00:00+00:00' } };
    }
    if (path.endsWith('/links') && opts.method === 'POST') {
      return { link: { id: 'l2', step_n: 3, kind: 'swarm', ref_id: 'run-1' } };
    }
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, user: { display_name: 'Syn' }, route: 'lane', params: {} }, calls };
}

async function mounted(opts) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  await new Promise((r) => setTimeout(r, 20));
  return { target, ctx, calls };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }

/* ------------------------------------------------------------------ */

test('mount renders the case list with honest status badges', async () => {
  const { target } = await mounted();
  assert.ok(q(target, 'h1').textContent.includes('Cases'));
  const cards = qa(target, '.card');
  assert.equal(cards.length, 1);
  assert.ok(target.textContent.includes('Knee pain after a fall'));
  assert.equal(qa(target, '.badge').length >= 1, true);
});

test('the list says where each case stands: its step and the one next thing', async () => {
  const cases = [
    { ...CASE, id: 'c1', standing: { headline: 'Step 3 of 9: Agents read.', detail: '2 of 9 steps are done. Now at step 3: Agents read every record.',
      done: 2, step: 3, step_title: 'Agents read every record', next: 'Read 1 lab report: Metabolic Panel.' } },
    { ...CASE, id: 'c2', title: 'Changed case', standing: { headline: 'Something changed in this case.', detail: 'x',
      done: 8, step: 9, step_title: 'Watch and update', next: 'Write a new sheet.' } },
    { ...HALTED, id: 'c3', title: 'Halted case', standing: { headline: 'This case is halted.',
      detail: 'Nothing can be added, changed or shared until you resume it.', done: null, step: null, step_title: '', next: '' } },
    { ...CASE, id: 'c4', title: 'Finished case', standing: { headline: 'This case is up to date.',
      detail: 'All nine steps are done and your doctor sheet (version 2) is released.', done: 9, step: null, step_title: '', next: '' } },
    { ...CASE, id: 'c5', title: 'No reading', standing: null },
    { ...CASE, id: 'c6', title: 'Older server' },
  ];
  const { target, calls } = await mounted({ cases });
  const cards = qa(target, '.card');
  assert.equal(cards.length, 6);
  const at = (card) => (q(card, '.case-standing-at') || {}).textContent;
  const next = (card) => (q(card, '.case-standing-next') || {}).textContent;
  const notes = (card) => qa(card, '.case-standing-note').map((n) => n.textContent);
  assert.equal(at(cards[0]), 'Step 3 of 9: Agents read every record');
  assert.equal(next(cards[0]), 'Next: Read 1 lab report: Metabolic Panel.');
  assert.deepEqual(notes(cards[0]), []);
  assert.equal(at(cards[1]), 'Step 9 of 9: Watch and update');
  assert.deepEqual(notes(cards[1]), ['Something changed since your last sheet.']);
  assert.equal(next(cards[1]), 'Next: Write a new sheet.');
  assert.equal(at(cards[2]), 'This case is halted.');
  assert.deepEqual(notes(cards[2]), ['Nothing can be added, changed or shared until you resume it.']);
  assert.equal(next(cards[2]), undefined, 'a case that cannot move has no next thing');
  assert.equal(at(cards[3]), 'This case is up to date.');
  assert.deepEqual(notes(cards[3]), ['All nine steps are done and your doctor sheet (version 2) is released.']);
  // no reading from the server: the card is as it always was, nothing is made up
  for (const card of [cards[4], cards[5]]) {
    assert.equal(q(card, '.case-standing'), null);
    assert.ok(q(card, '.case-dates'));
    assert.ok(qa(card, 'button').some((b) => b.textContent === 'Open this case'));
  }
  // the standing sits between what the case is about and its dates, and reading it asked for nothing more
  const kids = q(cards[0], '.card-body').childNodes.map((n) => n.getAttribute('class'));
  assert.deepEqual(kids.slice(0, 3), ['muted', 'case-standing stack', 'muted case-dates']);
  assert.deepEqual(calls.map((c) => c.path), ['/api/case/cases']);
});

test('empty list -> honest empty state, nothing invented', async () => {
  const { target } = await mounted({ cases: [] });
  assert.ok(target.textContent.includes('No cases yet'));
});

test('degraded API -> visible banner, no fake cards', async () => {
  const { target } = await mounted({ fail: true });
  assert.ok(q(target, '.degraded'), 'banner present');
  assert.match(q(target, '.degraded').textContent, /could not be reached/);
  assert.equal(qa(target, '.card').length, 0);
});

test('open case: stepbar, rail, glance and step panel render', async () => {
  const det = detail();
  const { target, calls } = await mounted({ det });
  await qa(target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(calls.some((c) => c.path === '/api/case/cases/c1'));
  const segs = qa(target, '.segs i');
  assert.equal(segs.length, 9);
  assert.equal(segs[0].getAttribute('class'), 'done');
  assert.equal(segs[1].getAttribute('class'), 'done');
  assert.equal(segs[2].getAttribute('class'), 'cur');
  const railItems = qa(target, '.case-rail li');
  assert.equal(railItems.length, 9);
  assert.equal(railItems[0].getAttribute('class'), 'done');
  assert.equal(railItems[2].getAttribute('class'), 'needs');
  assert.ok(q(target, '.case-step').textContent.includes('Step 3'));
  // glance toggle shows the case-at-a-glance panels
  q(target, '[aria-pressed]').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(q(target, '.glance'), 'glance view');
  assert.ok(target.textContent.includes('The path so far'));
  assert.ok(target.textContent.includes('Steps done'));
  assert.ok(target.textContent.includes('2 of 9'));
});

test('a link from another card opens that case; one that is gone leaves the list', async () => {
  const { ui } = await import('../../../static/kit/balm.js');
  const said = [];
  const realToast = ui.toast;
  ui.toast = (text, tone) => { said.push([text, tone]); };
  const open = async (target, opts) => {
    const made = makeCtx(opts);
    made.ctx.open = target;
    const root = new StubNode('div');
    const state = await page.mount(root, made.ctx);
    return { target: root, state, calls: made.calls };
  };
  try {
    const linked = await open({ type: 'case', id: 'c1' }, { det: detail() });
    assert.equal(linked.state.view, 'case');
    assert.equal(linked.state.caseId, 'c1');
    assert.ok(q(linked.target, '.stepbar'), 'the case itself is on screen, not the list');
    assert.equal(linked.calls.filter((c) => c.path === '/api/case/cases/c1').length, 1);
    assert.deepEqual(said, []);
    page.unmount();

    const gone = await open({ type: 'case', id: 'c-gone' }, { det: detail() });
    assert.equal(gone.state.view, 'list');
    assert.equal(qa(gone.target, '.card').length, 1);
    assert.ok(!gone.calls.some((c) => c.path.includes('c-gone')), 'nothing is asked for a case that is not listed');
    assert.deepEqual(said, [['That case could not be opened. It may have been deleted.', 'hold']]);
    page.unmount();

    for (const target of [{ type: 'visit', id: 'c1' }, null, 'case:c1', { type: 'case' }]) {
      const plain = await open(target, { det: detail() });
      assert.equal(plain.state.view, 'list', JSON.stringify(target));
      assert.deepEqual(plain.calls.map((c) => c.path), ['/api/case/cases']);
      page.unmount();
    }
    // a list that could not be loaded already says so: no second message about the case
    const down = await open({ type: 'case', id: 'c1' }, { fail: true });
    assert.equal(down.state.view, 'list');
    assert.equal(said.length, 1);
    page.unmount();
  } finally { ui.toast = realToast; }
});

test('halted case: honest banner, read-only steps, resume button', async () => {
  const det = detail({ c: HALTED, sheet: null });
  const { target } = await mounted({ det });
  await qa(target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  assert.match(q(target, '.case-status').textContent, /halted/i);
  assert.match(q(target, '.case-status').textContent, /until you resume it/);
  assert.match(q(target, '.case-status').textContent, /new scan first/);
  const resume = qa(target, 'button').find((b) => b.textContent.includes('Resume'));
  assert.ok(resume, 'resume button');
  assert.ok(qa(target, '.case-step button').length === 0,
    'no step mutation buttons while halted');
});

test('notes: add note posts encrypted-note API with sheet flag', async () => {
  const det = detail();
  const { target, calls } = await mounted({ det });
  await qa(target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  assert.ok(target.textContent.includes('Pain worse on stairs.'));
  const input = q(target, '.note-input');
  input.value = 'New note text';
  input.dispatch('input', {});
  q(target, '.note-onsheet').checked = true;
  qa(target, 'button').find((b) => b.textContent === 'Add note').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const call = calls.find((c) => c.path === '/api/case/cases/c1/notes');
  assert.ok(call);
  assert.equal(call.opts.body.body, 'New note text');
  assert.equal(call.opts.body.on_sheet, true);
});

test('sheet: preview, build, typed release gate', async () => {
  const det = detail();
  const { target, calls } = await mounted({ det });
  await qa(target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  // the stored sheet renders as .dsheet articles with V4 classes (a live
  // preview may render first; assert across all of them)
  const arts = qa(target, '.dsheet');
  assert.ok(arts.length >= 1, 'dsheet article');
  const sheetText = arts.map((a) => a.textContent).join('\n');
  assert.ok(sheetText.includes('Knee is swollen on the inner side.'), sheetText.slice(0, 120));
  // citations read in plain words; the internal ids are not printed on the page
  assert.ok(sheetText.includes('from your own note'));
  assert.ok(sheetText.includes('backed by 1 linked record'));
  assert.ok(!sheetText.includes('patient-verified') && !sheetText.includes('note:n1'), sheetText);
  assert.ok(!sheetText.includes('Case c1'), 'no internal case id on the sheet');
  assert.ok(sheetText.includes('This sheet is not medical advice.'));
  assert.ok(sheetText.includes('grade 3.5'));
  assert.equal(qa(target, '.dsheet .cols').length >= 1, true);
  // build a new version
  qa(target, 'button').find((b) => b.textContent.includes('Build a new sheet'))
    .dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(calls.some((c) => c.path === '/api/case/cases/c1/sheet'));
  // release needs the deliberate typed confirm screen
  const rel = qa(target, 'button').find((b) => b.textContent.includes('Release this sheet'));
  assert.ok(rel, 'release button');
  rel.dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(q(target, '.case-release-confirm'), 'confirm screen');
  assert.ok(target.textContent.includes('human gate'));
  const phrase = q(target, '.release-phrase');
  phrase.value = 'SHARE';
  phrase.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent.includes('I am sharing this'))
    .dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const relCall = calls.find((c) => c.path === '/api/case/sheets/s1/release');
  assert.ok(relCall, 'release posted');
  assert.deepEqual(relCall.opts.body, { confirm: true });
});

test('links: attach-by-id posts kind + ref, validates client-side', async () => {
  const det = detail();
  const { target, calls } = await mounted({ det });
  await qa(target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  const ref = q(target, '.link-ref');
  ref.value = 'run-4711';
  ref.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent === 'Link it').dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  const call = calls.find((c) => c.path === '/api/case/cases/c1/links');
  assert.ok(call);
  assert.equal(call.opts.body.ref_id, 'run-4711');
  assert.equal(call.opts.body.step_n, 3);
  // invalid input never leaves the browser
  const before = calls.length;
  ref.value = 'not a valid id!';
  ref.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent === 'Link it').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(calls.length, before);
  assert.ok(q(target, '.link-err').textContent.includes('does not look like'));
});

test('new case form posts and opens the fresh case', async () => {
  const det = detail();
  const { target, calls } = await mounted({ det });
  const title = q(target, '.case-title');
  title.value = '  Ankle pain  ';
  title.dispatch('input', {});
  q(target, 'form').dispatch('submit', { preventDefault() {} });
  await new Promise((r) => setTimeout(r, 30));
  const call = calls.find((c) => c.path === '/api/case/cases' && c.opts.method === 'POST');
  assert.ok(call);
  assert.equal(call.opts.body.title, 'Ankle pain');
  assert.ok(calls.some((c) => c.path === '/api/case/cases/c1' && !c.opts.method),
    'opened the new case detail');
});

/* ---- 2026-11-09 QA pass: honest failures, nothing typed is lost ---- */

async function openCase(opts) {
  const m = await mounted(opts);
  await qa(m.target, '.card button').find((b) => b.textContent.includes('Open')).dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  return m;
}

test('a link to an unknown record: explained beside the form, input kept, no outage claim', async () => {
  const det = detail();
  const { target, ctx, calls } = await openCase({ det });
  const real = ctx.api;
  ctx.api = async (path, opts = {}) => {
    if (path.endsWith('/links') && opts.method === 'POST') {
      calls.push({ path, opts });
      throw Object.assign(new Error('no such blob'), { code: 'not_found', status: 404 });
    }
    return real(path, opts);
  };
  const ref = q(target, '.link-ref');
  ref.value = 'deadbeefdeadbeef';
  ref.dispatch('input', {});
  const label = q(target, '.link-label');
  label.value = 'Knee MRI, March';
  label.dispatch('input', {});
  const note = q(target, '.case-stepnote');
  note.value = 'Half-typed step note';
  note.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent === 'Link it').dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  const err = q(target, '.case-action-err');
  assert.ok(err, 'inline error rendered');
  assert.equal(err.getAttribute('data-where'), 'link');
  assert.match(err.textContent, /could not find/);
  assert.doesNotMatch(target.textContent, /could not be reached|no such blob/);
  // the page was redrawn, yet everything typed is still there
  assert.equal(q(target, '.link-ref').value, 'deadbeefdeadbeef');
  assert.equal(q(target, '.link-label').value, 'Knee MRI, March');
  assert.equal(q(target, '.case-stepnote').value, 'Half-typed step note');
});

test('a saved link clears the form; link kinds and linked rows read in plain words', async () => {
  const det = detail();
  const { target } = await openCase({ det });
  const opts = q(target, '.link-kind').querySelectorAll('option');
  // 2026-11-10: a case can also point at a Records document or entry and at a visit
  assert.deepEqual(opts.map((o) => o.textContent),
    ['A stored file', 'Imaging study', 'Lab result', 'DNA/RNA file', 'Swarm review', 'Library reference',
      'Records document or entry', 'Visit']);
  assert.deepEqual(opts.map((o) => o.getAttribute('value')),
    ['blob', 'imaging', 'labs', 'genomics', 'swarm', 'library', 'records', 'visit']);
  const ref = q(target, '.link-ref');
  ref.value = 'run-4711';
  ref.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent === 'Link it').dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(q(target, '.link-ref').value, '');
  assert.equal(q(target, '.case-action-err'), null);
});

test('step note: Save note keeps the step state and sends the note', async () => {
  const det = detail();
  const { target, calls } = await openCase({ det });
  const note = q(target, '.case-stepnote');
  note.value = 'Waiting for the clinic to call back';
  note.dispatch('input', {});
  q(target, '.case-stepnote-save').dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  const call = calls.find((c) => c.path === '/api/case/cases/c1/steps/3');
  assert.ok(call, 'step posted');
  assert.deepEqual(call.opts.body, { state: 'needs', note: 'Waiting for the clinic to call back' });
});

test('step panel says where the step is done', async () => {
  const det = detail();
  const { target } = await openCase({ det });
  const where = q(target, '.case-where');
  assert.match(where.textContent, /Where to do this/);
  const a = where.querySelector('a');
  assert.equal(a.getAttribute('href'), '/app/swarm');
  assert.equal(a.getAttribute('data-nav'), '1');
  // This reply carries no runtime (an older server): the page says the steps
  // are the person's own marks. It used to say "BALM does not move the steps
  // for you"; since 2026-11-10 BALM does (tests/js/case/runtime.test.mjs).
  assert.match(q(target, '.case-how').textContent, /shown as you last marked them/);
  assert.doesNotMatch(q(target, '.case-how').textContent, /does not move the steps/);
});

test('release gate: a wrong word is explained, nothing is posted, the word stays', async () => {
  const det = detail();
  const { target, calls } = await openCase({ det });
  qa(target, 'button').find((b) => b.textContent.includes('Release this sheet')).dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  const phrase = q(target, '.release-phrase');
  phrase.value = 'share';
  phrase.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent.includes('I am sharing this')).dispatch('click');
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(calls.some((c) => c.path.includes('/release')), false);
  assert.match(q(target, '.case-release-err').textContent, /SHARE in capital letters/);
  assert.equal(q(target, '.release-phrase').value, 'share');
  assert.ok(q(target, '.case-release-confirm'), 'confirm screen still open');
});

test('sheet preview follows the typing', async () => {
  const det = detail();
  const { target } = await openCase({ det });
  const box = q(target, '.sheet-questions');
  box.value = 'Do I need an X-ray?\nIs physiotherapy an option?';
  box.dispatch('input', {});
  const preview = q(target, '.case-sheet-preview');
  assert.ok(preview.textContent.includes('Is physiotherapy an option?'));
  assert.ok(preview.textContent.includes('Preview'));
});

test('a failed halt keeps the reason and explains itself in the status panel', async () => {
  const det = detail();
  const { target, ctx } = await openCase({ det });
  const real = ctx.api;
  ctx.api = async (path, opts = {}) => {
    if (path.endsWith('/status')) throw Object.assign(new Error('boom'), { code: 'internal', status: 500 });
    return real(path, opts);
  };
  qa(target, 'button').find((b) => b.textContent === 'Halt this case').dispatch('click');
  await new Promise((r) => setTimeout(r, 10));
  const reason = q(target, '.halt-reason');
  reason.value = 'waiting for a new scan';
  reason.dispatch('input', {});
  qa(target, 'button').find((b) => b.textContent === 'Halt it now').dispatch('click');
  await new Promise((r) => setTimeout(r, 30));
  const err = q(target, '.case-action-err');
  assert.equal(err.getAttribute('data-where'), 'status');
  assert.match(err.textContent, /could not be reached/);
  assert.equal(q(target, '.halt-reason').value, 'waiting for a new scan');
});

test('list page explains what a case is before asking for anything', async () => {
  const { target } = await mounted({ cases: [] });
  assert.match(q(target, '.page-head').textContent, /one health question in one place/);
  assert.ok(target.textContent.includes('Start a new case'));
  assert.ok(target.textContent.includes('What is this case about?'));
});

test('unmount aborts without throwing', async () => {
  await mounted();
  page.unmount();
  assert.ok(true);
});
