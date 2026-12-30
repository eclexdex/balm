/* Comparison / separate-re-review panel for the BALM Health Review Room.
 * Vanilla ESM, no frameworks; only ctx.api for I/O. Synthetic data only.
 * Run: node --test tests/js/swarm/compare.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

installDom();
const mod = await import('../../../static/lanes/swarm/compare.js');
const { mountCompare, compareVM, variantBody } = mod;
const tick = async (n = 10) => { for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0)); };

// the DOM stub only understands simple selectors: filter buttons by attribute in code
const btns = (root, pred) => root.querySelectorAll('button').filter(pred);
const pickBtn = (root, id) => btns(root, (b) => b.getAttribute('data-run-id') === id)[0] || null;
const kindBtn = (root, kind, attr, val) =>
  btns(root, (b) => b.getAttribute('data-kind') === kind && b.getAttribute(attr) === val)[0] || null;

/* ---------------- synthetic runs (shapes mirror page.js fixtures) ---------------- */

const chronicle = (models) => ({ version: 1, events: [], first: [], models, truncated: false });

const RUN_A = {
  id: 'sr_a', question: 'Is the synthetic nodule stable?', status: 'held',
  created: '2026-11-01T10:00:00Z', n_records: 2, n_claims: 3,
  records: [
    { id: '12', card: 'imaging', kind: 'study', title: 'CT chest' },
    { id: '13', card: 'visit', kind: 'visit', title: 'Clinic visit' },
  ],
  claims: [
    { agent: 'radiology', stance: 'support', text: 'nodule stable on size', cites: ['record:12'], confidence: 0.8, check: 'supported', check_note: 'size unchanged', grade: 'high' },
    { agent: 'skeptic', stance: 'dissent', text: 'stability doubtful', cites: ['record:13'], confidence: 0.4, check: 'not_supported', grade: 'low' },
    { agent: 'visit', stance: 'support', text: 'unique visit finding', cites: ['record:13'], confidence: 0.6, grade: 'medium' },
  ],
  differential: { rows: [
    { id: 'r1', explanation: 'Benign stable nodule', standing: 'leading', for_claims: [0] },
    { id: 'r2', explanation: 'Slow growth', standing: 'leading', against_claims: [1] },
  ] },
  issues: [
    { id: 'i1', title: 'Same scanner used both times?', status: 'open' },
    { id: 'i2', title: 'Contrast protocol', status: 'resolved', resolution: 'same each time' },
  ],
  synthesis: { text: 'Broadly stable.', gaps: ['no report text on file'], model: 'reasoning-model' },
  plan: { source: 'planner', gaps: ['no labs in scope'] },
  chronicle: chronicle([
    { role: 'radiology', model: 'reasoning-model', model_id: 'dep-11', fallback_from: null, calls: 2 },
    { role: 'skeptic', model: '', model_id: '', fallback_from: null, calls: 1 },
  ]),
};

const RUN_B = {
  id: 'sr_b', question: 'Is the synthetic nodule stable?', status: 'released',
  released_at: '2026-11-05T10:00:00Z', n_records: 2, n_claims: 2,
  records: [
    { id: '12', card: 'imaging', kind: 'study', title: 'CT chest' },
    { id: '14', card: 'labs', kind: 'panel', title: 'Blood panel' },
  ],
  claims: [
    { agent: 'radiology', stance: 'support', text: 'Nodule STABLE on size', cites: ['record:12'], confidence: 0.75, check: 'supported', grade: 'high' },
    { agent: 'labs', stance: 'support', text: 'unique lab finding', cites: ['record:14'], confidence: 0.55, check: 'partly', grade: 'low' },
  ],
  differential: { rows: [
    { id: 'r1', explanation: 'Benign stable nodule', standing: 'leading' },
    { id: 'r9', explanation: 'Infection', standing: 'leading' },
  ] },
  issues: [{ id: 'i1', title: 'Same scanner used both times?', status: 'open' }],
  synthesis: { text: 'Stable with caveats.', gaps: ['a newer CT would settle it'] },
  chronicle: chronicle([
    { role: 'radiology', model: 'reasoning-model', model_id: 'dep-11', fallback_from: null, calls: 3 },
  ]),
};

const LABELS = { radiology: 'Radiology reviewer', skeptic: 'Skeptic' };

/* ---------------- pure: variantBody ---------------- */

test('variantBody builds the exact exclude body with the id as a string', () => {
  assert.deepEqual(variantBody({ excludeId: 12, profile: 'standard' }),
    { confirm: true, exclude_id: '12', profile: 'standard' });
});

test('variantBody builds the exact panel bodies with no exclude_id key at all', () => {
  assert.deepEqual(variantBody({ profile: 'reason_panel' }), { confirm: true, profile: 'reason_panel' });
  assert.deepEqual(variantBody({ profile: 'chat_panel' }), { confirm: true, profile: 'chat_panel' });
});

test('variantBody refuses standard without an exclusion', () => {
  assert.throws(() => variantBody({ profile: 'standard' }), /exclu/i);
});

test('variantBody refuses mixing an exclusion with a panel change', () => {
  assert.throws(() => variantBody({ excludeId: '12', profile: 'reason_panel' }), /mix|both/i);
});

test('variantBody refuses unknown profiles and missing choices', () => {
  assert.throws(() => variantBody({ profile: 'other-model' }), /profile/i);
  assert.throws(() => variantBody({}), /profile|choice/i);
});

/* ---------------- pure: compareVM ---------------- */

test('compareVM says same question and scope only when both truly match', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.equal(vm.sameQuestion, true);
  assert.equal(vm.sameScope, false, 'records differ (13 vs 14)');
  const same = compareVM(RUN_A, JSON.parse(JSON.stringify(RUN_A)), LABELS);
  assert.equal(same.sameScope, true);
});

test('compareVM splits records into shared and unique by id with titles', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.deepEqual(vm.records.shared.map((r) => r.id), ['12']);
  assert.deepEqual(vm.records.onlyA.map((r) => r.id), ['13']);
  assert.deepEqual(vm.records.onlyB.map((r) => r.id), ['14']);
});

test('compareVM matches support by words not case, keeps uniques with the seat label', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.equal(vm.claims.shared.length, 1, 'nodule stable on size matches across case');
  assert.deepEqual(vm.claims.onlyA.map((c) => c.text).sort(), ['stability doubtful', 'unique visit finding']);
  assert.equal(vm.claims.onlyA.find((c) => c.text === 'stability doubtful').label, 'Skeptic');
  assert.deepEqual(vm.claims.onlyB.map((c) => c.text), ['unique lab finding']);
});

test('compareVM summarizes record checks per run including a missing quote', () => {
  const b = JSON.parse(JSON.stringify(RUN_B));
  b.claims.push({ agent: 'visit', text: 'quoted words claim', check: 'supported', quote_check: 'not_found' });
  const vm = compareVM(RUN_A, b, LABELS);
  assert.equal(vm.checks.a.supported, 1);
  assert.equal(vm.checks.a.not_supported, 1);
  assert.equal(vm.checks.b.partly, 1);
  assert.equal(vm.checks.b.quote_missing, 1);
});

test('compareVM splits gaps, leading explanations and open issues into shared and unique', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.deepEqual(vm.gaps.shared, []);
  assert.ok(vm.gaps.onlyA.includes('no report text on file'));
  assert.ok(vm.gaps.onlyA.includes('no labs in scope'));
  assert.ok(vm.gaps.onlyB.includes('a newer CT would settle it'));
  assert.deepEqual(vm.explanations.shared, ['Benign stable nodule']);
  assert.deepEqual(vm.explanations.onlyA, ['Slow growth']);
  assert.deepEqual(vm.explanations.onlyB, ['Infection']);
  assert.deepEqual(vm.issues.shared, ['Same scanner used both times?']);
  assert.deepEqual(vm.issues.onlyA, []);
  assert.deepEqual(vm.issues.onlyB, []);
});

test('compareVM reports deployments honestly: same reported deployment is not independence', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.deepEqual(vm.models.sameDeployments, [{ role: 'radiology', label: 'Radiology reviewer', model: 'reasoning-model', model_id: 'dep-11' }]);
  assert.ok(vm.models.unknownRoles.includes('skeptic'), 'skeptic model unknown in A');
  assert.ok(vm.models.roles.includes('visit'), 'seats seen from claims are listed');
  assert.ok(vm.models.unknownRoles.includes('labs'), 'labs seat has no chronicle row in B');
});

test('compareVM counts uncertainty signals from real fields only', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.equal(vm.uncertainty.dissentA, 1);
  assert.equal(vm.uncertainty.dissentB, 0);
  assert.equal(vm.uncertainty.lowGradeA, 1);
  assert.equal(vm.uncertainty.lowGradeB, 1);
});

test('compareVM is safe on missing or malformed runs', () => {
  const vm = compareVM(null, undefined, null);
  assert.equal(vm.sameQuestion, false);
  assert.deepEqual(vm.records.shared, []);
  assert.deepEqual(vm.claims.shared, []);
  assert.deepEqual(vm.models.sameDeployments, []);
  const junk = compareVM({ claims: 'nope', records: [null, 7], differential: 5, chronicle: { models: [null, {}] } }, {}, LABELS);
  assert.deepEqual(junk.claims.onlyA, []);
  assert.deepEqual(junk.models.rowsA, []);
});

test('compareVM says held/released status in plain words', () => {
  const vm = compareVM(RUN_A, RUN_B, LABELS);
  assert.equal(vm.statusTextA, 'held — review before release');
  assert.equal(vm.statusTextB, 'released');
});

/* ---------------- mount: shell + list ---------------- */

function baseRun(over = {}) {
  return Object.assign(JSON.parse(JSON.stringify(RUN_A)), over);
}

function ctxFor(runs, over = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path === '/api/swarm/runs') return { runs };
    const m = /^\/api\/swarm\/runs\/([^/]+)$/.exec(path);
    if (m) {
      if (over.slowId && m[1] === over.slowId) await new Promise((r) => setTimeout(r, over.slowMs || 25));
      if (over.failId && m[1] === over.failId) throw new Error('boom');
      const found = [RUN_A, RUN_B, ...runs].find((r) => r.id === m[1]);
      if (found) return JSON.parse(JSON.stringify(found));
      throw new Error('no run ' + m[1]);
    }
    throw new Error('unexpected api ' + path);
  };
  return { api, calls, openRun: (id) => { ctxFor.opened = id; }, labels: LABELS, ...over.ctx };
}

test('mountCompare returns a dispose synchronously and renders the panel shell', async () => {
  const root = document.createElement('div');
  const dispose = mountCompare(root, baseRun(), ctxFor([]));
  assert.equal(typeof dispose, 'function');
  assert.ok(root.textContent.includes('Compare'), 'panel title');
  dispose();
  assert.equal(root.childNodes.length, 0);
});

test('mountCompare offers same-account prior reviews and never the current run', async () => {
  const root = document.createElement('div');
  const ctx = ctxFor([{ id: 'sr_b', question: 'Is the synthetic nodule stable?', status: 'released' },
    { id: 'sr_a', question: 'same', status: 'held' }]);
  const dispose = mountCompare(root, baseRun(), ctx);
  await tick();
  const picks = btns(root, (b) => b.hasAttribute('data-run-id'));
  assert.deepEqual(picks.map((b) => b.getAttribute('data-run-id')), ['sr_b']);
  dispose();
});

test('an empty list says so plainly; an api failure says so and never throws', async () => {
  const root = document.createElement('div');
  const dispose = mountCompare(root, baseRun(), ctxFor([]));
  await tick();
  assert.match(root.querySelector('#cmp-status').textContent, /no earlier|nothing to compare/i);
  dispose();

  const root2 = document.createElement('div');
  const bad = { api: async () => { throw new Error('offline'); }, labels: LABELS };
  const dispose2 = mountCompare(root2, baseRun(), bad);
  await tick();
  assert.match(root2.querySelector('#cmp-status').textContent, /could not load|couldn.t load|failed/i);
  dispose2();
});

test('a linked parent is fetched and compared automatically', async () => {
  const root = document.createElement('div');
  const child = baseRun({ id: 'sr_c', variant: { parent_id: 'sr_b', exclude_id: '13', profile: 'standard' } });
  const ctx = ctxFor([]);
  const dispose = mountCompare(root, child, ctx);
  await tick();
  assert.ok(ctx.calls.some((c) => c.path === '/api/swarm/runs/sr_b'), 'parent fetched once');
  assert.ok(root.querySelector('#cmp-side-by-side'), 'side-by-side rendered');
  dispose();
});

/* ---------------- mount: side-by-side content ---------------- */

test('selecting a prior review paints a sourced side-by-side with honest model wording', async () => {
  const root = document.createElement('div');
  const ctx = ctxFor([{ id: 'sr_b', question: 'Is the synthetic nodule stable?', status: 'released' }]);
  const dispose = mountCompare(root, baseRun(), ctx);
  await tick();
  pickBtn(root, 'sr_b').click();
  await tick();
  assert.ok(root.querySelector('#cmp-side-by-side'));
  assert.ok(root.textContent.includes('CT chest'), 'shared record shown');
  assert.ok(root.textContent.includes('Blood panel'), 'unique record of the other review');
  assert.ok(root.textContent.includes('Clinic visit'), 'unique record of this review');
  assert.ok(root.textContent.includes('same scanner used both times?', 'i')
    || root.textContent.toLowerCase().includes('same scanner used both times?'), 'shared open issue');
  const t = root.textContent;
  assert.match(t, /same reported deployment/i, 'shared deployment is called out honestly');
  assert.match(t, /not independent/i, 'never claims independence');
  assert.match(t, /unknown/i, 'unknown models reported as unknown');
  assert.match(t, /held — review before release/, 'held state preserved');
  assert.match(t, /released/, 'released state of the other');
  dispose();
});

test('a stale reply never paints: fast later selection beats slow earlier one', async () => {
  const root = document.createElement('div');
  const RUN_C = { id: 'sr_c', question: 'Other question', status: 'held', records: [{ id: '99', title: 'Marker only run' }] };
  const api = async (path) => {
    if (path === '/api/swarm/runs') return { runs: [{ id: 'sr_b', status: 'held' }, { id: 'sr_c', status: 'held' }] };
    if (path === '/api/swarm/runs/sr_b') { await new Promise((r) => setTimeout(r, 60)); return JSON.parse(JSON.stringify(RUN_B)); }
    if (path === '/api/swarm/runs/sr_c') return JSON.parse(JSON.stringify(RUN_C));
    throw new Error('unexpected ' + path);
  };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS });
  await tick();
  pickBtn(root, 'sr_b').click();
  pickBtn(root, 'sr_c').click();
  await tick(4);
  assert.ok(root.textContent.includes('Marker only run'), 'fast selection painted');
  assert.ok(!root.textContent.includes('Blood panel'), 'slow stale reply discarded');
  await new Promise((r) => setTimeout(r, 90));
  assert.ok(!root.textContent.includes('Blood panel'), 'stale reply still discarded after it lands');
  dispose();
});

/* ---------------- mount: separate re-run (variant) ---------------- */

test('variant action is two-step: explicit confirm shows scope and cost, cancel returns', async () => {
  const root = document.createElement('div');
  const ctx = ctxFor([]);
  const dispose = mountCompare(root, baseRun(), ctx);
  await tick();
  const btn = kindBtn(root, 'exclude', 'data-exclude', '12');
  assert.ok(btn, 'per-record exclusion button exists');
  btn.click();
  const confirmPanel = root.querySelector('#cmp-confirm');
  assert.ok(confirmPanel, 'confirmation step opened');
  assert.match(confirmPanel.textContent, /CT chest/, 'scope names the record removed');
  assert.match(confirmPanel.textContent, /held/i, 'new review stays held for the owner');
  assert.match(confirmPanel.textContent, /budget|cost|time/i, 'cost/limits shown');
  root.querySelector('#cmp-confirm-no').click();
  await tick();
  assert.equal(root.querySelector('#cmp-confirm'), null, 'cancel closes the step');
  assert.equal(ctx.calls.filter((c) => c.opts && c.opts.method === 'POST').length, 0, 'nothing sent before confirm');
  dispose();
});

test('confirming an exclusion POSTs the exact body and offers the new held run', async () => {
  const root = document.createElement('div');
  let posted = null;
  const api = async (path, opts = {}) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path === '/api/swarm/runs/sr_a/variant' && opts.method === 'POST') { posted = opts.body; return { run_id: 'sr_new', job_id: 'job_9', status: 'started' }; }
    throw new Error('unexpected ' + path);
  };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS, openRun: (id) => { ctxFor.opened = id; } });
  await tick();
  kindBtn(root, 'exclude', 'data-exclude', '12').click();
  root.querySelector('#cmp-confirm-yes').click();
  await tick();
  assert.deepEqual(posted, { confirm: true, exclude_id: '12', profile: 'standard' });
  assert.ok(root.textContent.includes('sr_new') || root.textContent.toLowerCase().includes('another review'), 'result line about the new review');
  const openBtn = root.querySelector('#cmp-open-new');
  assert.ok(openBtn, 'button to open the new run');
  openBtn.click();
  assert.equal(ctxFor.opened, 'sr_new', 'openRun callback used');
  dispose();
});

test('panel-routing variant POSTs profile with no exclude_id key', async () => {
  const root = document.createElement('div');
  let posted = null;
  const api = async (path, opts = {}) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path.endsWith('/variant')) { posted = opts.body; return { run_id: 'sr_v', job_id: 'j', status: 'started' }; }
    throw new Error('unexpected ' + path);
  };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS });
  await tick();
  const b = kindBtn(root, 'panel', 'data-profile', 'reason_panel');
  assert.ok(b, 'reason panel button');
  b.click();
  root.querySelector('#cmp-confirm-yes').click();
  await tick();
  assert.deepEqual(posted, { confirm: true, profile: 'reason_panel' });
  assert.ok(!('exclude_id' in posted));
  dispose();
});

test('duplicate guard: hammering confirm sends exactly one request', async () => {
  const root = document.createElement('div');
  let posts = 0;
  const api = async (path, opts = {}) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path.endsWith('/variant')) { posts += 1; await new Promise((r) => setTimeout(r, 15)); return { run_id: 'sr_x', job_id: 'j', status: 'started' }; }
    throw new Error('unexpected ' + path);
  };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS });
  await tick();
  kindBtn(root, 'exclude', 'data-exclude', '13').click();
  root.querySelector('#cmp-confirm-yes').click();
  root.querySelector('#cmp-confirm-yes').click();
  root.querySelector('#cmp-confirm-yes').click();
  await tick(8);
  assert.equal(posts, 1, 'one POST only');
  dispose();
});

test('variant controls are disabled while a run is still running or when records are missing', async () => {
  const root = document.createElement('div');
  const ctx = ctxFor([]);
  const dispose = mountCompare(root, baseRun({ status: 'running' }), ctx);
  await tick();
  const anyEnabled = btns(root, (b) => b.hasAttribute('data-kind')).some((b) => !b.hasAttribute('disabled') && !b.classList.contains('is-disabled'));
  assert.equal(anyEnabled, false, 'no live variant action while running');
  dispose();

  const root2 = document.createElement('div');
  const dispose2 = mountCompare(root2, baseRun({ records: [], n_records: 0 }), ctxFor([]));
  await tick();
  const excl = btns(root2, (b) => b.getAttribute('data-kind') === 'exclude');
  assert.equal(excl.length, 0, 'no exclusion buttons without records');
  const panels = btns(root2, (b) => b.getAttribute('data-kind') === 'panel');
  assert.ok(panels.length > 0, 'panel routing still offered (same sources)');
  dispose2();
});

test('variant POST failure shows an error and re-enables trying again', async () => {
  const root = document.createElement('div');
  let posts = 0;
  const api = async (path, opts = {}) => {
    if (path === '/api/swarm/runs') return { runs: [] };
    if (path.endsWith('/variant')) { posts += 1; throw new Error('server said no'); }
    throw new Error('unexpected ' + path);
  };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS });
  await tick();
  kindBtn(root, 'exclude', 'data-exclude', '12').click();
  root.querySelector('#cmp-confirm-yes').click();
  await tick();
  assert.equal(posts, 1);
  assert.match(root.querySelector('#cmp-status').textContent, /could not start|couldn.t start|failed/i);
  assert.equal(root.querySelector('#cmp-confirm'), null, 'confirm step closed on failure');
  dispose();
});

test('dispose stops painting: an in-flight list reply cannot render after dispose', async () => {
  const root = document.createElement('div');
  let release;
  const gate = new Promise((r) => { release = r; });
  const api = async () => { await gate; return { runs: [{ id: 'sr_b', status: 'held' }] }; };
  const dispose = mountCompare(root, baseRun(), { api, labels: LABELS });
  dispose();
  release();
  await tick();
  assert.equal(root.childNodes.length, 0, 'nothing painted after dispose');
});

test('an external abort signal disposes the panel cleanly', async () => {
  const root = document.createElement('div');
  const ac = new AbortController();
  const dispose = mountCompare(root, baseRun(), ctxFor([], { ctx: { signal: ac.signal } }));
  await tick();
  ac.abort();
  await tick();
  assert.equal(root.childNodes.length, 0);
  dispose();
});

test('the primary urgency note is preserved verbatim without added directives', async () => {
  const root = document.createElement('div');
  const run = baseRun();
  run.claims.push({ agent: 'skeptic', stance: 'dissent', text: 'RED FLAG WORDS', red_flag: true, cites: ['record:12'], confidence: 0.9 });
  const dispose = mountCompare(root, run, ctxFor([]));
  await tick();
  assert.ok(root.textContent.includes('RED FLAG WORDS'), 'urgency claim text kept as the server wrote it');
  const banner = root.querySelector('.cmp-urgent');
  assert.ok(banner);
  assert.ok(!/you should|must|go to the emergency|seek care/i.test(banner.textContent), 'no directives added');
  dispose();
});

test('no innerHTML, no storage, no fetch, no timers leaked: static hygiene', async () => {
  const src = await import('node:fs').then((fs) => fs.readFileSync(new URL('../../../static/lanes/swarm/compare.js', import.meta.url), 'utf8'));
  assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML/.test(src), 'no HTML strings');
  assert.ok(!/\beval\(|new Function\(/.test(src), 'no eval');
  assert.ok(!/localStorage|sessionStorage|indexedDB/.test(src), 'no storage');
  assert.ok(!/\bfetch\(/.test(src), 'only ctx.api for I/O');
});

test('the same alias alone does not prove a shared deployment; leave one record minimum',async()=>{
 const data={status:'held',id:'sr_t',records:[{id:'1',title:'Only record'}],chronicle:{models:[{role:'reader',model:'same'}]}};
 const vm=compareVM(data,data);assert.deepEqual(vm.models.sameDeployments,[]);assert.ok(vm.models.unknownRoles.includes('reader'));
 const root=document.createElement('div');const done=mountCompare(root,data,ctxFor([]));await tick();
 assert.equal(btns(root,b=>b.getAttribute('data-kind')==='exclude'&&!b.hasAttribute('disabled')).length,0);done();
});

test('no stale/discarded result can appear in comparison, and offline view mounts without mutation controls',async()=>{
 for(const result of [{...RUN_B,status:'discarded'},{...RUN_B,id:'other'}]){
  const root=document.createElement('div');const done=mountCompare(root,baseRun(),{readOnly:true,api:async path=>path.endsWith('/runs')?{runs:[RUN_B]}:result});await tick(4);
  assert.equal(root.querySelector('.cmp-action[data-kind]')||root.querySelectorAll('button').find(b=>b.hasAttribute('data-kind'))||null,null);
  pickBtn(root,'sr_b').click();await tick(4);assert.equal(root.querySelector('#cmp-side-by-side'),null);done();
 }
});

test('ready list clears its loading message and an incomplete record packet cannot start a review',async()=>{
 const root=document.createElement('div');const done=mountCompare(root,baseRun({content:{title_only:[{id:'12'}]}}),ctxFor([RUN_B]));await tick(5);
 assert.doesNotMatch(root.querySelector('#cmp-status').textContent,/loading/i);
 assert.equal(btns(root,b=>b.hasAttribute('data-kind')&&!b.hasAttribute('disabled')).length,0);done();
});
