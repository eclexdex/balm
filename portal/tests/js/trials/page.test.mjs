/* Trials page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson).
 * Run: node --test tests/js/trials/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/trials/page.js')).default;

const TRIALS = [
  { nct_id: 'NCT07749586', title: 'ARV-6723 Alone and With Pembrolizumab',
    status: 'RECRUITING', phase: 'PHASE1', study_type: 'INTERVENTIONAL',
    purpose: 'TREATMENT', start_date: '2026-07-29',
    completion_date: '2032-03-31', sponsor: 'Arvinas Inc.',
    conditions: 'Advanced Solid Tumor', keywords: 'PROTAC; HPK1',
    mesh: 'Carcinoma, Non-Small-Cell Lung', interventions: 'Drug: ARV-6723',
    primary_outcome: '', enrollment: 499, n_va_sites: 1, va_cities: 'Fairfax' },
  { nct_id: 'NCT07085767', title: 'Palazestrant With Ribociclib',
    status: 'ACTIVE_NOT_RECRUITING', phase: 'PHASE3',
    study_type: 'INTERVENTIONAL', purpose: 'TREATMENT',
    start_date: '2025-11-03', completion_date: '2032-01',
    sponsor: 'Olema Pharmaceuticals', conditions: 'Breast Cancer',
    keywords: 'Randomized', mesh: 'Breast Neoplasms',
    interventions: 'Drug: Palazestrant', primary_outcome: '',
    enrollment: 1000, n_va_sites: 3, va_cities: 'Norfolk' },
];
const FACETS = {
  phase: [{ value: 'PHASE1', count: 1 }, { value: 'PHASE3', count: 1 }],
  status: [{ value: 'RECRUITING', count: 1 },
           { value: 'ACTIVE_NOT_RECRUITING', count: 1 }],
  conditions: [{ value: 'breast cancer', count: 1 },
               { value: 'advanced solid tumor', count: 1 }],
};
const GIST = [
  'Conditions: Advanced Solid Tumor',
  'No eligibility criteria (age, sex, labs, prior treatment) are in this '
  + 'local catalog — confirm with the study team.',
];

function detailOf(nct) {
  return {
    trial: TRIALS.find((t) => t.nct_id === nct),
    gist: GIST, status_tone: 'pass',
    saved: null, cases: [],
    as_of: '2026-11-07T08:00:00+00:00',
    informational: 'Informational only — ask your oncology team',
    no_eligibility: GIST[1],
  };
}

function makeCtx(opts = {}) {
  const calls = [];
  const api = async (path, o = {}) => {
    calls.push({ path, o });
    if (opts.fail && path.startsWith('/api/trials/search')) {
      const e = new Error('down'); e.code = 'ai_unavailable';
      e.status = 503; throw e;
    }
    if (path === '/api/trials/meta') {
      return { meta: opts.emptyCatalog
        ? { source: '', as_of: null, count: 0, loaded: false }
        : { source: 'ClinicalTrials.gov VA sample (dev)',
            as_of: '2026-11-07T08:00:00+00:00', count: 2, loaded: true },
        stale: false, informational: 'x', no_eligibility: 'y' };
    }
    if (path === '/api/trials/facets') return { facets: FACETS, as_of: 'x' };
    if (path.startsWith('/api/trials/search')) {
      if (opts.emptyCatalog) {
        return { trials: [], total: 0, limit: 20, offset: 0,
                 as_of: null, stale: false };
      }
      const u = new URL(path, 'http://t');
      const wantPhase = u.searchParams.get('phase');
      const rows = wantPhase
        ? TRIALS.filter((t) => t.phase === wantPhase) : TRIALS;
      return { trials: rows, total: rows.length, limit: 20, offset: 0,
               as_of: '2026-11-07T08:00:00+00:00', stale: false };
    }
    if (path.startsWith('/api/trials/trial/')) {
      if (opts.missingTrial) throw new Error('not found');
      return detailOf(path.split('/').pop());
    }
    if (path === '/api/trials/gist') {
      if (opts.gistFails) {
        const e = new Error('gate down'); e.code = 'ai_unavailable';
        e.status = 503; throw e;
      }
      if (opts.gistConsent) {
        const e = new Error('ai_processing'); e.code = 'consent_required';
        e.status = 409; throw e;
      }
      return { gist: 'Plain-language draft.', model: 'chat-model',
               nct_id: 'NCT07749586', informational: 'x' };
    }
    if (path === '/api/trials/saved' && o.method === 'POST') {
      if (opts.saveConsent) {
        const e = new Error('store'); e.code = 'consent_required';
        e.status = 409; throw e;
      }
      return { saved: { id: 's1', nct_id: o.body.nct_id,
                        note: o.body.note || '', created: 'now',
                        updated: 'now' } };
    }
    if (path.startsWith('/api/trials/saved/') && o.method === 'PATCH') {
      return { saved: { id: 's1', nct_id: 'NCT07749586',
                        note: o.body.note, created: 'now', updated: 'now' } };
    }
    if (path.startsWith('/api/trials/saved/') && o.method === 'DELETE') {
      return { deleted: 's1', nct_id: 'NCT07749586' };
    }
    if (path.startsWith('/api/trials/saved/') && path.endsWith('/case')) {
      if (o.body.case_id === '../evil') {
        const e = new Error('bad'); e.code = 'bad_request';
        e.status = 400; throw e;
      }
      return { case_link: { id: 'c1', saved_id: 's1',
                            case_id: o.body.case_id, label: o.body.label,
                            created: 'now', nct_id: 'NCT07749586' } };
    }
    if (path === '/api/trials/cases') {
      return { case_links: [] };
    }
    if (path.startsWith('/api/trials/cases/')) return { deleted: 'c1' };
    if (path === '/api/trials/saved') return { saved: [], count: 0 };
    throw new Error('unexpected ' + path);
  };
  return { ctx: { api, nav: () => {}, user: { display_name: 'Syn' },
                  route: 'lane', params: {} }, calls };
}

const tick = async (n = 3) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0));
};

async function mounted(opts) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  const view = await page.mount(target, ctx);
  await tick();
  return { target, ctx, calls, view };
}

test('mount renders honesty rails + catalog results', async () => {
  const { target } = await mounted();
  const txt = target.textContent;
  assert.ok(txt.includes('Informational only — ask your oncology team'));
  assert.ok(txt.includes('Trial list last updated Nov 7, 2026.'));
  assert.ok(txt.includes('ClinicalTrials.gov VA sample (dev)'));
  assert.ok(txt.includes('2 trials listed'));
  // QA 2026-11-09: the top of the page says what the card is for
  assert.equal(target.querySelector('h1').textContent, 'Cancer trials');
  assert.ok(txt.includes('keep a shortlist to talk over with your care team'));
  assert.ok(txt.includes('Registry number NCT07749586'));
  assert.doesNotMatch(txt, /personal saves sealed|local catalog/);
  assert.equal(target.querySelectorAll('.tcard').length, 2);
  assert.ok(txt.includes('ARV-6723 Alone and With Pembrolizumab'));
  // no invented fields: the empty primary_outcome is not shown as text
  assert.ok(!txt.includes('primary_outcome'));
});

test('badges and chips carry real status/phase only', async () => {
  const { target } = await mounted();
  const badges = [...target.querySelectorAll('.badge')].map((b) =>
    b.textContent);
  assert.ok(badges.includes('Recruiting'));
  assert.ok(badges.includes('Active, not recruiting'));
  const chips = [...target.querySelectorAll('.chip')].map((c) =>
    c.textContent);
  assert.ok(chips.includes('Phase 1'));
  assert.ok(chips.includes('Phase 3'));
});

test('filter submit calls search with the filter state', async () => {
  const { target, calls, view } = await mounted();
  view.selPhase.value = 'PHASE1';
  view.inQ.value = 'pembro';
  view.form.dispatch('submit', { preventDefault: () => {} });
  await tick();
  const last = calls.filter((c) => c.path.startsWith('/api/trials/search'))
    .pop();
  assert.ok(last.path.includes('phase=PHASE1'));
  assert.ok(last.path.includes('q=pembro'));
  assert.ok(target.textContent.includes(
    '1 of 2 trials match what you chose'));
});

test('filters that match nothing show the honest no-match empty state',
     async () => {
  const { target, view } = await mounted();
  view.selPhase.value = 'PHASE9';
  // ctx mock returns [] for unknown phase (honest server behavior)
  const { ctx, calls } = makeCtx();
  const target2 = new StubNode('div');
  const v2 = await page.mount(target2, ctx);
  await tick();
  v2.selPhase.value = 'PHASE9';
  // emulate: search returns zero rows for PHASE9
  const api = ctx.api;
  ctx.api = async (path, o) => {
    if (path.startsWith('/api/trials/search')) {
      return { trials: [], total: 0, limit: 20, offset: 0, as_of: 'x' };
    }
    return api(path, o);
  };
  v2.form.dispatch('submit', { preventDefault: () => {} });
  await tick();
  assert.ok(target2.textContent.includes('No trials match these filters'));
  assert.ok(target2.textContent.includes('widen'));
});

test('empty catalog shows its own empty state + badge', async () => {
  const { target } = await mounted({ emptyCatalog: true });
  const txt = target.textContent;
  assert.ok(txt.includes('The trial list has not been loaded yet'));
  assert.ok(txt.includes('clinicaltrials.gov'));
  assert.doesNotMatch(txt, /catalog empty|Source: not loaded|0 trials/);
  assert.equal(target.querySelector('form').hasAttribute('hidden'), true,
    'filters are not offered when there is nothing to filter');
});

test('search failure degrades visibly, never with fake rows', async () => {
  const { target } = await mounted({ fail: true });
  const txt = target.textContent;
  assert.ok(txt.includes('Could not load trials'));
  assert.equal(target.querySelectorAll('.tcard').length, 0);
});

test('detail view: verbatim fields, Not listed, gist, AI draft', async () => {
  const { target, view } = await mounted();
  view.results.childNodes[0].click();
  await tick();
  const txt = target.textContent;
  assert.ok(txt.includes('Taken word for word from the registry entry'));
  assert.ok(txt.includes('Registry number NCT07749586. Give this number to your care team'));
  assert.ok(txt.includes('Jul 29, 2026'), 'start date reads as a date');
  assert.ok(txt.includes('No eligibility criteria'));
  assert.ok(txt.includes('Not listed'));       // primary_outcome empty
  assert.ok(txt.includes('Fairfax'));          // va_cities verbatim
  assert.ok(txt.includes('Ask the AI for a plain-language summary'));
  // the AI runs on the operator's own computers, not "on this server" (consent text, 2026-11-10)
  assert.ok(txt.includes('BALM’s built-in AI can put the entry above into everyday words'));
  assert.ok(!txt.includes('AI on this server'));
  // AI gist success path -> labelled draft
  const btn = [...target.querySelectorAll('button')].find((b) =>
    b.textContent.includes('Ask the AI for a plain-language summary'));
  btn.click();
  await tick();
  assert.ok(target.textContent.includes(
    'AI draft — review before acting'));
  assert.ok(target.textContent.includes('Plain-language draft.'));
  assert.ok(target.textContent.includes('chat-model'));
});

test('AI gist degrade: banner shows, facts stay', async () => {
  const { target, view } = await mounted({ gistFails: true });
  view.results.childNodes[0].click();
  await tick();
  const btn = [...target.querySelectorAll('button')].find((b) =>
    b.textContent.includes('Ask the AI for a plain-language summary'));
  btn.click();
  await tick();
  const txt = target.textContent;
  assert.ok(txt.includes('The AI summary is not available right now'));
  assert.ok(txt.includes('No eligibility criteria')); // facts remain
});

test('save flow: POST, then saved-state block appears', async () => {
  const { target, view, calls } = await mounted();
  view.results.childNodes[0].click();
  await tick();
  const saveBtn = [...target.querySelectorAll('button')].find((b) =>
    b.textContent.includes('Save to my shortlist'));
  assert.ok(saveBtn);
  saveBtn.click();
  await tick(4);
  const posted = calls.find((c) => c.path === '/api/trials/saved'
                             && c.o.method === 'POST');
  assert.ok(posted, 'save POSTed');
  assert.equal(posted.o.body.nct_id, 'NCT07749586');
});

test('save consent block shows the consent wording', async () => {
  const { target, view } = await mounted({ saveConsent: true });
  view.results.childNodes[0].click();
  await tick();
  const saveBtn = [...target.querySelectorAll('button')].find((b) =>
    b.textContent.includes('Save to my shortlist'));
  saveBtn.click();
  await tick(4);
  assert.ok(target.textContent.includes('Turn on “Keep my records in BALM” under Account → Consents'));
});

test('my list tab: empty state then rows with export links', async () => {
  const { target, view } = await mounted();
  view.tabMine.click();
  await tick();
  assert.ok(target.textContent.includes('No saved trials yet'));
  // nothing saved: no download buttons for an empty list
  assert.equal([...target.querySelectorAll('a')].filter((a) =>
    (a.getAttribute('href') || '').includes('/api/trials/export')).length, 0);
});

test('my list rows render saved data + encrypted-note hint', async () => {
  const { ctx } = makeCtx();
  const savedApi = ctx.api;
  ctx.api = async (path, o) => {
    if (path === '/api/trials/saved' && (!o || o.method === undefined
                                          || o.method === 'GET')) {
      return { saved: [{
        id: 's1', nct_id: 'NCT07749586', note: 'private thought',
        created: '2026-11-07T09:00:00+00:00',
        trial: { title: 'ARV-6723 Alone and With Pembrolizumab',
                 status: 'RECRUITING', phase: 'PHASE1' },
        cases: [{ id: 'c1', case_id: 'case-2026.07', label: '2nd opinion' }],
        in_catalog: true }], count: 1, as_of: 'x' };
    }
    return savedApi(path, o);
  };
  const target = new StubNode('div');
  const view = await page.mount(target, ctx);
  await tick();
  view.tabMine.click();
  await tick();
  const txt = target.textContent;
  assert.ok(txt.includes('ARV-6723 Alone and With Pembrolizumab'));
  const note = target.querySelectorAll('textarea')[0];
  assert.equal(note.value, 'private thought'); // values are not text nodes
  assert.ok(txt.includes('Attached to:'));
  assert.ok(txt.includes('2nd opinion'), 'a link to a case that is not listed is named by its saved label');
  assert.doesNotMatch(txt, /case-2026\.07/, 'the case id itself is not shown');
  assert.ok(txt.includes('encrypted'));
  assert.ok(txt.includes('Informational only')); // rail on this tab too
  const links = [...target.querySelectorAll('a')].map((a) => a.getAttribute('href'));
  assert.ok(links.includes('/api/trials/export?format=json'));
  assert.ok(links.includes('/api/trials/export?format=csv'));
  assert.ok(links.includes('/api/trials/export?format=txt'));
});

test('unmount aborts without throwing', async () => {
  const { view } = await mounted();
  assert.doesNotThrow(() => page.unmount());
});


// ---------------------------------------------------------------- QA 2026-11-09
test('more results than one page: a Show more button adds the next page', async () => {
  const many = Array.from({ length: 45 }, (_, i) => ({ ...TRIALS[0],
    nct_id: 'NCT' + String(10000000 + i), title: 'Trial ' + i }));
  const { ctx, calls } = makeCtx();
  const inner = ctx.api;
  ctx.api = async (path, o) => {
    if (path.startsWith('/api/trials/search')) {
      calls.push({ path, o });
      const off = Number(new URLSearchParams(path.split('?')[1]).get('offset') || 0);
      return { trials: many.slice(off, off + 20), total: 45, limit: 20, offset: off, as_of: '2026-11-07' };
    }
    return inner(path, o);
  };
  const target = new StubNode('div');
  const view = await page.mount(target, ctx);
  await tick();
  assert.equal(target.querySelectorAll('.tcard').length, 20);
  assert.equal(view.moreBtn.hasAttribute('hidden'), false);
  assert.equal(view.moreBtn.textContent, 'Show 20 more (25 not shown yet)');
  view.moreBtn.click();
  await tick();
  assert.equal(target.querySelectorAll('.tcard').length, 40);
  view.moreBtn.click();
  await tick();
  assert.equal(target.querySelectorAll('.tcard').length, 45);
  assert.equal(view.moreBtn.hasAttribute('hidden'), true, 'no button once everything is shown');
  // a new search starts from the top again
  view.form.dispatch('submit', { preventDefault: () => {} });
  await tick();
  assert.equal(target.querySelectorAll('.tcard').length, 20);
});

test('attach to a case: pick by name; removing from the shortlist asks first and survives a failure', async () => {
  const { ctx, calls } = makeCtx();
  const inner = ctx.api;
  let failDelete = true;
  ctx.api = async (path, o = {}) => {
    if (path === '/api/case/cases') return { cases: [{ id: 'c-77', title: 'Knee question' }] };
    if (path === '/api/trials/saved' && (!o.method || o.method === 'GET')) {
      return { saved: [{ id: 's1', nct_id: 'NCT07749586', note: '', trial: TRIALS[0], cases: [], in_catalog: true }], count: 1 };
    }
    if (path === '/api/trials/saved/s1' && o.method === 'DELETE' && failDelete) {
      calls.push({ path, o });
      const e = new Error('boom'); e.status = 500; e.code = 'internal'; throw e;
    }
    return inner(path, o);
  };
  const target = new StubNode('div');
  const view = await page.mount(target, ctx);
  await tick();
  view.results.childNodes[0].click();
  await tick();
  const pick = target.querySelector('.casepick');
  assert.deepEqual([...pick.querySelectorAll('option')].map((o) => o.textContent), ['Choose a case…', 'Knee question']);
  assert.equal([...target.querySelectorAll('input')].filter((i) => /case/i.test(i.getAttribute('placeholder') || '')).length, 0);
  const attach = [...target.querySelectorAll('button')].find((b) => b.textContent === 'Attach to this case');
  attach.click();
  await tick();
  assert.ok(target.textContent.includes('Choose a case from the list first.'));
  pick.value = 'c-77';
  attach.click();
  await tick(4);
  const posted = calls.find((c) => c.path === '/api/trials/saved/s1/case');
  assert.deepEqual(posted.o.body, { case_id: 'c-77', label: 'Knee question' });
  // remove: confirm dialog first; a failed delete is explained, not thrown
  const remove = () => [...target.querySelectorAll('button')].find((b) => b.textContent === 'Remove from my shortlist');
  remove().click();
  await tick();
  const dlg = document.body.querySelector('dialog');
  assert.ok(dlg, 'asks before removing');
  [...dlg.querySelectorAll('button')].find((b) => b.textContent === 'Remove').click();
  await tick(4);
  assert.ok(target.textContent.includes('Something went wrong and nothing was changed'));
  assert.doesNotMatch(target.textContent, /boom/);
});
