/* ERRATA E41 (meds): the page sends a name still in "Also check", keeps a
 * half-filled form across a check-in, and says why a combination could not
 * be checked. Synthetic names only. Run: node --test tests/js/meds/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/meds/page.js')).default;
const model = await import('../../../static/lanes/meds/model.js');

const NOW = () => new Date(2026, 10, 7, 10, 0);
const MEDS = [
  { id: 'm1', name: 'Synthamine', code: '', dose: '10 mg', route: 'oral', schedule: '',
    prescriber_id: '', notes: '', active: true, start_day: '2026-01-05', end_day: null },
  { id: 'm2', name: 'Synthalol', code: '', dose: '25 mg', route: 'oral', schedule: '',
    prescriber_id: '', notes: '', active: true, start_day: '2026-02-01', end_day: null },
];

function makeCtx({ last = null, limits = { medicines: 10, extras: 5 } } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/meds/interactions') {
      return { scope: 'meds_web_lookup', web: { set_up: false, reason: 'x', offered: true, consent: false },
        library: { set_up: true, consent: true }, ai: { consent: true },
        medicines: MEDS.map((m) => ({ id: m.id, name: m.name })), limits,
        running: null, failed: null, last, disclaimer: 'disclaimer' };
    }
    if (path === '/api/meds/interactions/check') {
      return { job_id: 'j1', status: 'queued', progress: 0, stage: '', mode: opts.body.mode,
        already_running: false, medicines: [...MEDS.map((m) => m.name), ...opts.body.extras] };
    }
    if (path.startsWith('/api/meds/interactions/jobs/')) return { job_id: 'j1', status: 'running', medicines: [] };
    if (path === '/api/careteam/people') return { people: [], count: 0 };
    if (path.startsWith('/api/meds/meds?')) return { meds: MEDS, count: MEDS.length, today: '2026-11-07' };
    if (path.includes('/checkin')) return { taken: opts.method !== 'DELETE' };
    if (path.startsWith('/api/meds/adherence')) return { days: [], count: 0 };
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, now: NOW, pollMs: 100000, user: { display_name: 'Syn' },
    route: 'lane', params: {} }, calls };
}

/* Mount the page, run `fn`, and always unmount (a failed assertion must not
 * leave the page's poll timer running). */
async function onPage(opts, fn) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  try {
    await fn({ target, calls });
  } finally {
    page.unmount();
  }
}

const q = (r, s) => r.querySelector(s);
const qa = (r, s) => r.querySelectorAll(s);
const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const posted = (calls) => calls.filter((c) => c.path === '/api/meds/interactions/check');

test('a name typed into "Also check" is checked even when its Add button was not pressed', async () => {
  await onPage(undefined, async ({ target, calls }) => {
    q(target, '.meds-extra-input').value = '  Synthaprofen  ';
    q(target, '.meds-check').dispatch('click');
    await tick();
    assert.deepEqual(posted(calls)[0].opts.body, { mode: 'local', extras: ['Synthaprofen'] });
    assert.match(q(target, '.meds-running strong').textContent, /Synthaprofen/);
  });
});

test('a typed name over the limit of extra items is not dropped silently: nothing is sent', async () => {
  await onPage({ limits: { medicines: 10, extras: 1 } }, async ({ target, calls }) => {
    q(target, '.meds-extra-input').value = 'Synthaone';
    q(target, '.meds-extra-add').dispatch('click');
    q(target, '.meds-extra-input').value = 'Synthatwo';
    q(target, '.meds-check').dispatch('click');
    await tick();
    assert.equal(posted(calls).length, 0, 'the person is told, and can take one off first');
    assert.equal(q(target, '.meds-extra-input').value, 'Synthatwo', 'what was typed is still there');
  });
});

test('ticking a medicine as taken keeps what was typed in an open Add form', async () => {
  await onPage(undefined, async ({ target, calls }) => {
    q(target, '.meds-addtoggle').dispatch('click');
    q(target, '.meds-name-input').value = 'Synthacillin';
    q(target, '.meds-dose').value = '500 mg';
    q(target, '.meds-notes').value = 'three times a day with food';
    q(target, '.meds-route').value = 'oral';
    q(target, '.meds-taken').dispatch('click');                 // "Mark Synthamine as taken"
    await tick(50);
    const form = q(target, '.meds-form');
    assert.ok(form, 'the form is still open');
    assert.equal(q(form, '.meds-name-input').value, 'Synthacillin');
    assert.equal(q(form, '.meds-dose').value, '500 mg');
    assert.equal(q(form, '.meds-notes').value, 'three times a day with food');
    assert.equal(q(form, '.meds-route').value, 'oral');
    // cancelling forgets it: the next Add form starts empty
    [...qa(form, 'button')].find((b) => b.textContent === 'Cancel').dispatch('click');
    q(target, '.meds-addtoggle').dispatch('click');
    assert.equal(q(target, '.meds-name-input').value, '');
  });
});

test('ticking a medicine as taken keeps an Edit form as the person left it', async () => {
  await onPage(undefined, async ({ target, calls }) => {
    [...qa(target, 'button')].find((b) => b.textContent === 'Edit').dispatch('click');
    q(target, '.meds-editbox .meds-dose').value = '15 mg';
    q(target, '.meds-taken').dispatch('click');
    await tick(50);
    const box = q(target, '.meds-editbox');
    assert.ok(box, 'the Edit form is still open');
    assert.equal(q(box, '.meds-dose').value, '15 mg');
  });
});

const LOCAL_RESULT = {
  id: 'c1', day: '2026-11-07', mode: 'local', status: 'complete',
  medicines: [
    { typed: 'Lisinopril/HCTZ 20-12.5 mg', identified: false, how: 'as_typed', ingredients: [],
      checked_as: 'Lisinopril + HCTZ', many_ingredients: 0, label: [] },
    { typed: 'Lisinopril', identified: false, how: 'as_typed', ingredients: [], checked_as: 'Lisinopril',
      many_ingredients: 0, label: [] },
    { typed: 'Coumadin', identified: false, how: 'as_typed', ingredients: [], checked_as: 'Coumadin',
      many_ingredients: 0, label: [] },
  ],
  pairs: [
    { id: 'P1', a: 0, b: 1, label: 'Lisinopril/HCTZ 20-12.5 mg with Lisinopril', shared: ['Lisinopril'],
      state: 'not_checked', statements: [], sources: [], unmatched: [],
      looked: { labels: 'not_used', web: 'not_used', library: 'same_ingredient' } },
    { id: 'P2', a: 0, b: 2, label: 'Lisinopril/HCTZ 20-12.5 mg with Coumadin', shared: [],
      state: 'not_checked', statements: [], sources: [], unmatched: ['Coumadin'],
      looked: { labels: 'not_used', web: 'not_used', library: 'unmatched' } },
    { id: 'P3', a: 1, b: 2, label: 'Lisinopril with Coumadin', shared: [], state: 'not_checked',
      statements: [], sources: [], unmatched: [],
      looked: { labels: 'not_used', web: 'not_used', library: 'over_limit' } },
    { id: 'P4', a: 1, b: 2, label: 'An older pair', shared: [], state: 'not_checked',
      statements: [], sources: [], looked: { labels: 'not_used', web: 'not_used', library: 'failed' } },
  ],
  sources: {}, problems: [], notes: [], extras: [],
  nothing_found_text: 'Nothing found in the sources searched. This is not the same as safe.',
  disclaimer: 'disclaimer', out_of_date: false, added: [], removed: [],
};

test('a combination that could not be checked says why', async () => {
  await onPage({ last: LOCAL_RESULT, limits: { medicines: 10, extras: 5, searches: 12 } }, async ({ target, calls }) => {
    const lines = qa(q(target, '.meds-unchecked'), 'li').map((li) => li.textContent);
    assert.deepEqual(lines, [
      'Lisinopril/HCTZ 20-12.5 mg with Coumadin Not checked: the papers the medical library found do not '
        + 'name Coumadin. A brand name, a name in another language or a different spelling can cause '
        + 'this; try the generic name in English.',
      'Lisinopril with Coumadin Not searched: one check covers at most 12 combinations; check fewer '
        + 'medicines at a time to cover these.',
      'An older pair No lookup worked for it, so nothing is known either way.']);
    assert.ok(!/No lookup worked for them/.test(q(target, '.meds-unchecked').textContent));
    // a name inside another, without the name lookup: said as possibly listed twice
    const shared = q(target, '.meds-shared').textContent;
    assert.match(shared, /^Both names include Lisinopril, so this may be one medicine listed twice\./);
    assert.ok(!/from the name lookup/.test(shared));
    const ids = qa(q(target, '.meds-identified'), 'li').map((li) => li.textContent);
    assert.deepEqual(ids, ['Lisinopril/HCTZ 20-12.5 mg: checked as Lisinopril + HCTZ',
      'Lisinopril: used as typed', 'Coumadin: used as typed']);
  });
});

test('model: why a combination was not checked, what was searched, a list that names one medicine twice', () => {
  assert.equal(model.uncheckedWhy({ looked: { library: 'over_limit' } }, 7),
    'Not searched: one check covers at most 7 combinations; check fewer medicines at a time to cover these.');
  assert.match(model.uncheckedWhy({ looked: { library: 'unmatched' }, unmatched: ['Coumadin', 'Advil'] }),
    /do not name Coumadin and Advil\./);
  assert.equal(model.lookedLine({ looked: { labels: 'not_used', web: 'not_used', library: 'over_limit' } }),
    'Not searched: the medical library (over the limit of combinations one check searches).');
  assert.equal(model.lookedLine({ looked: { labels: 'not_used', web: 'not_used', library: 'unmatched' } }),
    'Searched: the medical library.');
  const twice = Object.assign(new Error('add at least two medicines to check them together: the ones '
    + 'listed are one medicine listed twice'), { code: 'bad_request', status: 400 });
  assert.equal(model.checkError(twice), 'The medicines on your list are one medicine entered twice, so '
    + 'there is only one to check. Add another medicine to check them together.');
  const one = Object.assign(new Error('add at least two medicines to check them together'),
    { code: 'bad_request', status: 400 });
  assert.equal(model.checkError(one), 'Add at least two medicines to check them together.');
  assert.equal(model.medicineLine({ typed: 'Warfarin 5 mg daily', identified: false, how: 'as_typed',
    checked_as: 'Warfarin' }), 'Warfarin 5 mg daily: checked as Warfarin');
  assert.equal(model.medicineLine({ typed: 'Nosuch 5 mg', identified: false, how: 'not_identified',
    checked_as: 'Nosuch' }), 'Nosuch 5 mg: not identified by the name lookup; checked as Nosuch');
});
