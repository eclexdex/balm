/* Insights page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson:
 * NO lane-local stub — import tests/js/kit/domstub.mjs).
 * Run: node --test tests/js/insights/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';

installDom();
const page = (await import('../../../static/lanes/insights/page.js')).default;

const OVERVIEW = {
  sources: { labs: { available: true, facts: 11 },
             meds: { available: true, meds: 1 },
             records: { available: true, problems: 2 } },
  sources_missing: [],
  analytes: [
    { group: 'hgb', name: 'Hemoglobin', unit: 'g/dL', n: 5,
      latest: { date: '2026-09-01', value: 17.9, flag: 'H' },
      range: [13, 17], z: 53.9, open_flags: 1,
      flags: [{ id: 'f1', kind: 'sigma',
                message: 'Hemoglobin moved up more than 2σ', }] },
    { group: 'glu_serum', name: 'Glucose', unit: 'mg/dL', n: 5,
      latest: { date: '2026-09-01', value: 90.1, flag: null },
      range: null, z: 0, open_flags: 0, flags: [] },
  ],
  open_flags: 1,
  latest_run: { id: 'r1', computed_at: '2026-11-07T08:00:00+00:00',
                input_hash: 'a'.repeat(64), n_flags: 1 },
  current_input_hash: 'a'.repeat(64),
  stale: false,
  as_of: '2026-11-07T08:30:00+00:00',
};

const DETAIL = {
  group: 'hgb', name: 'Hemoglobin', unit: 'g/dL',
  points: [
    { date: '2026-05-01', value: 13.5, range_low: 13, range_high: 17, flag: null },
    { date: '2026-06-01', value: 13.6, range_low: 13, range_high: 17, flag: null },
    { date: '2026-07-01', value: 13.4, range_low: 13, range_high: 17, flag: null },
    { date: '2026-08-01', value: 13.5, range_low: 13, range_high: 17, flag: null },
    { date: '2026-09-01', value: 17.9, range_low: 13, range_high: 17, flag: 'H' },
  ],
  stats: { group: 'hgb', name: 'Hemoglobin', unit: 'g/dL', n: 5,
           latest: { date: '2026-09-01', value: 17.9, flag: 'H' },
           range: [13, 17], baseline_mean: 13.5, baseline_sd: 0.08,
           z: 55.0 },
  flags: [{ id: 'f1', kind: 'sigma', message: 'Hemoglobin moved up more than 2σ',
            opened_at: '2026-09-01',
            evidence: { direction: 'up', z: 55, baseline_n: 4 } }],
  banner: 'AI-generated — verify with your clinician',
};

const FLAGS = {
  flags: [
    { id: 'f1', kind: 'sigma', group: 'hgb', name: 'Hemoglobin',
      message: 'Hemoglobin moved up more than 2σ from your own history',
      opened_at: '2026-09-01', state: 'open',
      evidence: { direction: 'up', z: 55, baseline_n: 4 },
      dedup: 'sigma:hgb:2026-09-01:17.9', created: '2026-11-07T08:00:00+00:00',
      updated: '2026-11-07T08:00:00+00:00', input_hash: 'a'.repeat(64),
      computed_at: '2026-11-07T08:00:00+00:00' },
  ],
  open: 1, stale: false, current_input_hash: 'a'.repeat(64),
  latest_run: OVERVIEW.latest_run,
};

const COOCCUR = {
  rows: [{ med: 'Syntheticamine', code: '123456', active: true,
           med_from: '2026-06-15', med_to: null,
           problem: 'Synthetic fatigue syndrome', problem_code: '12345678',
           problem_status: 'active', problem_date: '2026-07-05' }],
  by_med: { Syntheticamine: 1 }, meds: 1, problems: 2,
  note: 'Co-occurrence in time only — it does not imply causality.',
  sources_missing: [],
};

function makeCtx(overrides = {}) {
  const calls = [];
  const mkErr = (code, status, message) => {
    const e = new Error(message || code); e.code = code; e.status = status;
    return e;
  };
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/insights/overview') {
      if (overrides.failOverview) throw mkErr('internal', 500, 'boom');
      return overrides.overview || OVERVIEW;
    }
    if (path === '/api/insights/analytes/hgb') {
      if (overrides.failDetail) throw mkErr('internal', 500, 'boom');
      return DETAIL;
    }
    if (path === '/api/insights/explains/hgb') {
      return { explains: overrides.explains || [], banner: DETAIL.banner };
    }
    if (path === '/api/insights/explain' && opts.method === 'POST') {
      if (overrides.explainError) throw overrides.explainError;
      return {
        explain: { id: 'x1', group: 'hgb', model: 'chat-model',
                   created: '2026-11-07T09:00:00+00:00',
                   text: 'SYNTHETIC NOTE', banner: DETAIL.banner,
                   input_hash: 'a'.repeat(64), series_hash: 'b'.repeat(64),
                   n_points: 5 },
        banner: DETAIL.banner,
        series: DETAIL.points.map((p) => ({ date: p.date, value: p.value })),
        stats: DETAIL.stats,
      };
    }
    if (path === '/api/insights/flags') return overrides.flags || FLAGS;
    if (path.startsWith('/api/insights/flags/') && opts.method === 'POST') {
      if (overrides.flagError) throw overrides.flagError;
      return { flag: { id: 'f1', kind: 'sigma', state: 'resolved',
                       updated: '2026-11-07T10:00:00+00:00' } };
    }
    if (path === '/api/insights/run' && opts.method === 'POST') {
      if (overrides.runError) throw overrides.runError;
      return { run: { id: 'r2', computed_at: '2026-11-07T10:00:00+00:00',
                      input_hash: 'a'.repeat(64), n_flags: 1 },
               new_flags: 0, resolved: 0, open_flags: 1, flags: [] };
    }
    if (path === '/api/insights/cooccurrence') {
      return overrides.cooccur || COOCCUR;
    }
    throw new Error('unexpected ' + path + ' ' + JSON.stringify(opts));
  };
  return {
    ctx: { api, upload: async () => ({}), nav: () => {},
           user: { display_name: 'Syn' }, route: 'lane', params: {} },
    calls,
  };
}

async function mounted(overrides) {
  const { ctx, calls } = makeCtx(overrides);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, ctx, calls };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
function btn(root, text) {
  return qa(root, 'button').find((b) => b.textContent === text) || null;
}
async function clickTab(target, label) {
  const tab = qa(target, '.tab').find((b) => b.textContent === label);
  tab.dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
}

/* ---------------------------------------------------------------- tests */
test('mount renders head, source chips, staleness and analyte cards', async () => {
  const { target } = await mounted();
  assert.ok(q(target, 'h1').textContent.includes('Insights'));
  assert.ok(target.textContent.includes('Looks at your Labs, Medications, Records.'));
  assert.ok(target.textContent.includes('Up to date'));
  assert.ok(target.textContent.includes('1 flag to look at'));
  assert.ok(target.textContent.includes('not a diagnosis'));
  // QA 2026-11-09: the top of the page says what the card is for and what to do first
  assert.ok(target.textContent.includes('Add results in Labs first, then press Run analysis.'));
  assert.doesNotMatch(target.textContent, /labs ✓|meds ✓|z \+|Meds × problems/);
  assert.equal(qa(target, '.v-analyte').length, 2);
  const first = qa(target, '.v-analyte')[0];
  assert.ok(first.textContent.includes('Hemoglobin'));
  assert.ok(first.textContent.includes('17.9 g/dL'));
  assert.ok(first.textContent.includes('1 flag'));
});

test('analyte detail: chart node + accessible table + stats + flags', async () => {
  const { target } = await mounted();
  qa(target, '.v-analyte')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(target.textContent.includes('Hemoglobin (g/dL)'));
  const canvas = q(target, 'canvas.v-chart');
  assert.ok(canvas, 'canvas present');
  assert.match(canvas.getAttribute('aria-label'), /table below/);
  // table is the source of truth for numbers
  const rows = qa(target, '.v-points tbody tr');
  assert.equal(rows.length, 5);
  assert.ok(rows[4].textContent.includes('17.9'));
  assert.ok(target.textContent.includes('Your usual level (average of earlier results)'));
  assert.ok(target.textContent.includes('Reference range'));
  assert.ok(target.textContent.includes('Flags on this test'));
  assert.ok(target.textContent.includes('moved up more than 2σ'),
    'a stored flag without numbers falls back to its stored message');
  assert.ok(rows[4].textContent.includes('Sep 1, 2026'));
  assert.ok(rows[4].textContent.includes('High'));
  assert.doesNotMatch(target.textContent, /analyte|baseline SD|unitless/i);
  // back returns to the list
  btn(target, '← All lab tests').dispatch('click');
  assert.equal(qa(target, '.v-analyte').length, 2);
});

test('explain posts with the group, saves a bannered note, never numbers-from-AI', async () => {
  const { target, calls } = await mounted();
  qa(target, '.v-analyte')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(target.textContent.includes('No AI notes saved for this test yet.'));
  // the AI runs on the operator's own computers, not "on this server" (consent text, 2026-11-10)
  assert.match(target.textContent, /BALM’s built-in AI can describe this trend in words/);
  assert.doesNotMatch(target.textContent, /AI on this server/);
  btn(target, 'Ask the AI to describe this trend').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const post = calls.find((c) => c.path === '/api/insights/explain'
                          && c.opts.method === 'POST');
  assert.ok(post, 'explain POST sent');
  assert.deepEqual(post.opts.body, { group: 'hgb' });
  // banner visible + ai-draft wrapper + model
  assert.ok(target.textContent.includes('AI-generated — verify with your clinician'));
  assert.ok(q(target, '.ai-draft'));
  assert.ok(target.textContent.includes('Model: chat-model'));
  assert.ok(target.textContent.includes('SYNTHETIC NOTE'));
  // annotation only: the table numbers still come from the engine data
  assert.ok(qa(target, '.v-points tbody tr').length === 5);
});

test('explain degrade paths are visible, not silent', async () => {
  const mkErr = (code, status, message) => {
    const e = new Error(message || code); e.code = code; e.status = status;
    return e;
  };
  const { target } = await mounted({
    explainError: mkErr('ai_unavailable', 503),
  });
  qa(target, '.v-analyte')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  btn(target, 'Ask the AI to describe this trend').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(q(target, '.degraded'), 'degraded banner shown');
  assert.ok(target.textContent.includes('still your own results'));
  assert.ok(target.textContent.includes('No AI notes saved for this test yet.'));
});

test('consent refusal on explain shows the consent hint inline', async () => {
  const mkErr = (code, status, message) => {
    const e = new Error(message || code); e.code = code; e.status = status;
    return e;
  };
  const { target } = await mounted({
    explainError: mkErr('consent_required', 409, 'ai_processing'),
  });
  qa(target, '.v-analyte')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  btn(target, 'Ask the AI to describe this trend').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(target.textContent.includes('Turn on “Let the built-in AI help read my records” under Account → Consents'));
});

test('flags tab lists flags with evidence and resolve action', async () => {
  const { target, calls } = await mounted();
  await clickTab(target, 'Flags');
  assert.ok(target.textContent.includes('Hemoglobin: far from your usual'));
  assert.ok(target.textContent.includes('To look at'));
  assert.ok(target.textContent.includes('Flagged for the result of Sep 1, 2026'));
  assert.doesNotMatch(target.textContent, /z \+55|n=4/);
  assert.ok(btn(target, 'Mark as handled'));
  btn(target, 'Mark as handled').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const post = calls.find((c) => c.path === '/api/insights/flags/f1/resolve'
                          && c.opts.method === 'POST');
  assert.ok(post);
});

test('flags tab shows the stale banner when inputs changed', async () => {
  const { target } = await mounted({
    flags: { ...FLAGS, stale: true },
  });
  await clickTab(target, 'Flags');
  assert.ok(q(target, '.degraded'));
  assert.ok(target.textContent.includes('Press Run analysis for up-to-date flags'));
});

test('co-occurrence tab renders the honest table + disclaimer', async () => {
  const { target } = await mounted();
  await clickTab(target, 'Medications and conditions');
  assert.ok(target.textContent.includes('does not mean the medication caused the condition'));
  const rows = qa(target, '.v-table-wrap tbody tr');
  assert.equal(rows.length, 1);
  assert.ok(rows[0].textContent.includes('Syntheticamine'));
  assert.ok(rows[0].textContent.includes('Jun 15, 2026 to now'));
});

test('run analysis posts, toasts, and refreshes overview', async () => {
  const { target, calls } = await mounted();
  btn(target, 'Run analysis').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  const post = calls.find((c) => c.path === '/api/insights/run'
                          && c.opts.method === 'POST');
  assert.ok(post);
  assert.equal(calls.filter((c) => c.path === '/api/insights/overview').length, 2);
});

test('run refusal (consent) surfaces the consent message', async () => {
  const mkErr = (code, status, message) => {
    const e = new Error(message || code); e.code = code; e.status = status;
    return e;
  };
  const { target } = await mounted({ runError: mkErr('consent_required', 409, 'store') });
  btn(target, 'Run analysis').dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  // toasts render to the document-level toast region
  assert.ok(document.body.textContent.includes('Turn on “Keep my records in BALM” under Account → Consents'));
});

test('overview failure degrades visibly; empty labs is honest', async () => {
  const { target } = await mounted({ failOverview: true });
  assert.ok(q(target, '.degraded'));
  assert.doesNotMatch(target.textContent, /boom/, 'the raw server message is not shown');
  assert.ok(target.textContent.includes('Something went wrong on our side'));
  assert.doesNotMatch(target.textContent, /No lab results/, 'a failed load is not reported as "no results"');

  const { target: t2 } = await mounted({
    overview: { ...OVERVIEW, analytes: [], open_flags: 0,
                latest_run: null, stale: false },
  });
  assert.ok(t2.textContent.includes('No lab results to chart yet'));
  assert.equal(q(t2, '.empty a').getAttribute('href'), '/app/labs');
});

test('stale overview shows the inputs-changed chip', async () => {
  const { target } = await mounted({
    overview: { ...OVERVIEW, stale: true,
                current_input_hash: 'b'.repeat(64) },
  });
  assert.ok(target.textContent.includes('Your records changed since the last analysis. Run it again.'));
});


test('a flag with stored numbers reads as a plain sentence on the Flags tab and on the test page', async () => {
  const ev = { value: 17.9, unit: 'g/dL', date: '2026-09-01', direction: 'up', z: 55,
    baseline_mean: 13.5, baseline_sd: 0.08, baseline_n: 4 };
  const flags = { ...FLAGS, flags: [{ ...FLAGS.flags[0], evidence: ev }] };
  const { target } = await mounted({ flags });
  await clickTab(target, 'Flags');
  assert.ok(target.textContent.includes(
    'Your latest Hemoglobin result, 17.9 g/dL on Sep 1, 2026, is much higher than your usual level of about 13.5 g/dL'));
  assert.doesNotMatch(target.textContent, /2σ|z=|n=4/);
});

test('empty flags before any analysis says to run one', async () => {
  const { target } = await mounted({ flags: { flags: [], open: 0, stale: false, latest_run: null } });
  await clickTab(target, 'Flags');
  assert.ok(target.textContent.includes('No analysis has been run yet. Press Run analysis'));
});


test('a flag on the test page names the test even when the flag row carries no name', async () => {
  const { ctx } = makeCtx();
  const inner = ctx.api;
  ctx.api = async (path, opts) => {
    const d = await inner(path, opts);
    if (path !== '/api/insights/analytes/hgb') return d;
    return { ...d, flags: [{ id: 'f1', kind: 'sigma', message: 'stored', opened_at: '2026-09-01',
      evidence: { value: 17.9, unit: 'g/dL', date: '2026-09-01', direction: 'up', z: 55,
        baseline_mean: 13.5, baseline_n: 4 } }] };
  };
  const target = new StubNode('div');
  await page.mount(target, ctx);
  qa(target, '.v-analyte')[0].dispatch('click');
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.ok(target.textContent.includes('Your latest Hemoglobin result, 17.9 g/dL on Sep 1, 2026'));
  assert.doesNotMatch(target.textContent, /This test result/);
});
