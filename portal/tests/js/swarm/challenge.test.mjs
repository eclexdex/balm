/* CHALLENGE lane tests: challengesVM + mountChallenges (native, synthetic payloads only).
 * Run: python3 -B qa.py challenge <label> node tests/js/swarm/challenge.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './domstub.mjs';

installDom();
const mod = await import('../../../static/lanes/swarm/challenge.js');
const { challengesVM, mountChallenges } = mod;
const SRC = readFileSync(new URL('../../../static/lanes/swarm/challenge.js', import.meta.url), 'utf8');
const CSS = readFileSync(new URL('../../../static/lanes/swarm/challenge.css', import.meta.url), 'utf8');

/* ---------------- a realistic synthetic run ---------------- */
function runFixture(over = {}) {
  return Object.assign({
    id: 'sr_ch', status: 'held', question: 'Why am I tired?',
    records: [
      { id: '7', card: 'labs', title: 'CBC report (synthetic)' },
      { id: '9', card: 'visit', title: 'Clinic note (synthetic)' },
      { id: '12', card: 'imaging', title: 'MR study (synthetic)' },
      { id: '13', card: '../evil', title: 'Bad card (synthetic)' },
    ],
    claims: [
      { text: 'ferritin was low at the last blood count', cites: ['record:7'], agent: 'historian', stance: 'support',
        group: 0, check: 'supported', quote: 'ferritin 8 ng/mL', quote_check: 'found', grade: 'high', round: 'read' },
      { text: 'the fatigue is fully explained by the low ferritin', cites: ['record:7'], agent: 'labs', stance: 'support',
        group: 0, check: 'not_supported', quote: '', quote_check: '', grade: 'low', round: 'read' },
      { text: 'the MR study shows an acute lesion', cites: ['record:12'], agent: 'radiology', stance: 'support',
        group: 1, check: 'contradicted', quote: 'no acute lesion seen', quote_check: 'not_found', grade: 'moderate', round: 'read' },
      { text: 'published reports describe fatigue in this condition', cites: ['pmid:111'], agent: 'literature', stance: 'support',
        group: 1, check: 'supported', quote: '', quote_check: '', grade: 'high', round: 'read' },
      { text: 'the blood count confirms the low ferritin', cites: ['record:7'], agent: 'historian', stance: 'support',
        group: 0, check: 'supported', quote: 'ferritin 8 ng/mL', quote_check: 'found', grade: 'high', round: 'read',
        to: 0, position: 'agree', about: 'historian' },
      { text: 'Ferritin was low at the LAST blood count!', cites: ['record:7'], agent: 'labs', stance: 'support',
        group: 0, check: 'supported', quote: 'ferritin 8 ng/mL', quote_check: 'found', grade: 'moderate', round: 'read' },
      { text: 'the note dates the onset to March', cites: ['record:9'], agent: 'genetics', stance: 'support',
        group: 0, check: 'partly', quote: 'onset 2026-03-14', quote_check: 'found', grade: 'moderate', round: 'read' },
      { text: 'a warning sign may need urgent review', cites: ['record:9'], agent: 'skeptic', stance: 'dissent',
        group: 1, check: 'supported', quote: 'patient reports worsening fatigue', quote_check: 'found', grade: 'high',
        red_flag: true, round: 'critique' },
    ],
    groups: [{ id: 0, disagreement: 0 }, { id: 1, disagreement: 0.5 }],
    differential: { rows: [
      { id: 'D1', explanation: 'Iron deficiency', standing: 'leading', for_claims: [0, 4, 5], against_claims: [2], urgency_if_true: 'routine' },
      { id: 'D2', explanation: 'Thyroid problem', standing: 'possible', for_claims: [], against_claims: [], urgency_if_true: 'soon' },
    ], changes: [], note: '' },
    issues: [{ id: 'I1', title: 'Low ferritin vs thyroid', status: 'left_open',
      positions: [{ seat: 'labs', position: 'ferritin alone may not explain it', cites: ['0', '2'] }] }],
    content: { title_only: [{ id: '9', reason: 'lane_error' }], reviewed_reads: [{ id: '12' }] },
    dropped: { uncited: 2, foreign: 0 },
    synthesis: null,
  }, over);
}

const mount = (run, opts = {}) => {
  const root = document.createElement('div');
  const dispose = mountChallenges(root, run, opts);
  assert.equal(typeof dispose, 'function', 'mount returns a dispose function synchronously');
  return { root, dispose };
};
const nodesOf = (root, kind) => root.querySelectorAll('.sw-ch-node')
  .filter((n) => n.getAttribute('data-kind') === kind);
const nodeById = (root, kind, id) => nodesOf(root, kind)
  .find((n) => n.getAttribute('data-id') === String(id));

/* ---------------- challengesVM: the objection flags ---------------- */
test('challengesVM finds every justified objection in a realistic run', () => {
  const vm = challengesVM(runFixture());
  const byCode = (code) => vm.flags.filter((f) => f.code === code);
  assert.equal(byCode('unsupported').length, 1);
  assert.deepEqual(byCode('unsupported')[0].claimIds, [1]);
  assert.equal(byCode('contradicted').length, 1);
  assert.deepEqual(byCode('contradicted')[0].claimIds, [2]);
  assert.equal(byCode('quote_not_found').length, 1);
  assert.deepEqual(byCode('quote_not_found')[0].claimIds, [2]);
  // missing direct quote: cites a record but copied no words from it
  assert.deepEqual(byCode('no_direct_quote').flatMap((f) => f.claimIds).sort(), [1]);
  // dependent evidence: a claim that answers another claim
  assert.deepEqual(byCode('dependent_evidence').flatMap((f) => f.claimIds), [4]);
  // duplicate evidence: the same passage from two claims
  const dup = byCode('duplicate_evidence');
  assert.equal(dup.length, 1);
  assert.deepEqual([...dup[0].claimIds].sort(), [0, 5]);
  // temporal + numeric flags only when the check did not fully support
  assert.deepEqual(byCode('temporal_flag').flatMap((f) => f.claimIds), [6]);
  assert.deepEqual(byCode('numeric_flag').flatMap((f) => f.claimIds), [6]);
  // an explanation with no claim for or against it
  const uncovered = byCode('uncovered_alternative');
  assert.equal(uncovered.length, 1);
  assert.ok(uncovered[0].refs.includes('row:D2'));
  // a record read by title only
  const incomplete = byCode('incomplete_text');
  assert.equal(incomplete.length, 1);
  assert.ok(incomplete[0].refs.includes('record:9'));
  assert.deepEqual([...incomplete[0].claimIds].sort(), [6, 7]);
  // a reviewer's own urgent flag
  assert.deepEqual(byCode('red_flag').flatMap((f) => f.claimIds), [7]);
});

test('every flag has the shape code/title/detail/claimIds/refs and valid claim indexes', () => {
  const run = runFixture();
  const vm = challengesVM(run);
  assert.ok(Array.isArray(vm.flags) && vm.flags.length > 0);
  for (const f of vm.flags) {
    assert.equal(typeof f.code, 'string');
    assert.ok(f.code.length > 0);
    assert.equal(typeof f.title, 'string');
    assert.equal(typeof f.detail, 'string');
    assert.ok(Array.isArray(f.claimIds));
    assert.ok(Array.isArray(f.refs));
    for (const id of f.claimIds) {
      assert.ok(Number.isInteger(id) && id >= 0 && id < run.claims.length, `claim id ${id} in ${f.code}`);
    }
    for (const r of f.refs) assert.equal(typeof r, 'string');
  }
});

test('flags carry no invented causality, no guessed contradictions, no medical directives', () => {
  const vm = challengesVM(runFixture());
  const bad = /\b(cause[sd]?|should|must|prescri|diagnos|treat(ment)?|advice|guarantee|cure)\b/i;
  for (const f of vm.flags) {
    assert.ok(!bad.test(f.title), `title of ${f.code}: ${f.title}`);
    assert.ok(!bad.test(f.detail), `detail of ${f.code}: ${f.detail}`);
  }
  // no flag appears without its data behind it
  const clean = challengesVM(runFixture({ claims: [runFixture().claims[0]], differential: { rows: [], changes: [] },
    issues: [], content: {} }));
  assert.equal(clean.flags.length, 0, 'a fully supported single claim raises nothing');
});

test('sources vs people vs repeated passages are counted apart', () => {
  const vm = challengesVM(runFixture());
  const s = vm.sources;
  assert.equal(s.records, 3, 'records 7, 12 and 9 are cited');
  assert.equal(s.papers, 1, 'one pmid');
  assert.equal(s.derived, 1, 'one AI read as a derived source');
  assert.equal(s.people, 6, 'six distinct seats wrote claims');
  assert.ok(s.passages >= 8, 'passages counts claim-to-source links');
  assert.ok(Number.isInteger(s.repeated) && s.repeated >= 1, 'the duplicated quote is a repeated passage');
});

test('literal record words are exposed only when the quote check matched', () => {
  const vm = challengesVM(runFixture());
  const byId = (i) => vm.claims.find((c) => c.id === i);
  assert.equal(byId(0).quoteText, 'ferritin 8 ng/mL', 'found quote is shown');
  assert.equal(byId(2).quoteText, null, 'a not_found quote is never shown as record words');
  assert.equal(byId(1).quoteText, null, 'no quote given: nothing shown');
  assert.equal(byId(7).quoteText, 'patient reports worsening fatigue');
});

test('an empty, missing or partial run does not throw and says so', () => {
  for (const bad of [null, undefined, {}, { claims: null }, { claims: 'x' }]) {
    const vm = challengesVM(bad);
    assert.ok(Array.isArray(vm.flags));
    assert.equal(vm.flags.length, 0);
    const { root, dispose } = mount(bad);
    assert.ok(root.querySelector('.sw-ch-empty'), 'empty state rendered');
    dispose();
  }
});

/* ---------------- mountChallenges: the interactive graph ---------------- */
test('mount renders flags, a graph with clickable edges, and a textual alternative', () => {
  const { root, dispose } = mount(runFixture());
  const flags = root.querySelectorAll('.sw-ch-flag');
  assert.ok(flags.length >= 8, `flag buttons rendered (${flags.length})`);
  // every flag is reachable from the list
  const vm = challengesVM(runFixture());
  assert.equal(flags.length, vm.flags.length);
  // graph: source, claim and explanation nodes with real edges between them
  const svg = root.querySelector('svg.sw-ch-graph');
  assert.ok(svg, 'svg graph present');
  const nodes = root.querySelectorAll('.sw-ch-node');
  assert.ok(nodes.length >= 8);
  const kinds = new Set(nodes.map((n) => n.getAttribute('data-kind')));
  assert.ok(kinds.has('source') && kinds.has('claim') && kinds.has('explanation'));
  const edges = root.querySelectorAll('.sw-ch-edge');
  assert.ok(edges.length >= 8, 'edges drawn between sources, claims and explanations');
  // the accessible alternative states the same links in words
  const alt = root.querySelector('.sw-ch-alt');
  assert.ok(alt, 'textual alternative present');
  const altText = alt.textContent;
  assert.match(altText, /claim 1/);
  assert.match(altText, /Iron deficiency/);
  dispose();
});

test('clicking a flag focuses its claims and calls onFocus; clicking an edge focuses both ends', () => {
  const seen = [];
  const { root, dispose } = mount(runFixture(), { onFocus: (x) => seen.push(x) });
  const unsupported = root.querySelectorAll('.sw-ch-flag')
    .find((f) => f.getAttribute('data-code') === 'unsupported');
  assert.ok(unsupported);
  unsupported.click();
  assert.equal(seen.length, 1);
  assert.equal(seen[0].kind, 'flag');
  assert.equal(seen[0].code, 'unsupported');
  const claimNodes = nodesOf(root, 'claim');
  const focused = claimNodes.filter((n) => n.classList.contains('sw-ch-active'));
  assert.equal(focused.length, 1, 'exactly the flagged claim is highlighted');
  assert.equal(focused[0].getAttribute('data-id'), '1');
  // an edge click focuses the claim and the source it joins
  seen.length = 0;
  const edge = root.querySelector('.sw-ch-edge');
  edge.click();
  assert.ok(seen.some((x) => x.kind === 'claim') && seen.some((x) => x.kind === 'source'),
    `edge focus reported ${JSON.stringify(seen)}`);
  dispose();
});

test('filters by issue and by claim narrow the graph', () => {
  const { root, dispose } = mount(runFixture());
  const issueSel = root.querySelector('#sw-ch-issue');
  assert.ok(issueSel, 'issue filter present');
  const claimSel = root.querySelector('#sw-ch-claim');
  assert.ok(claimSel, 'claim filter present');
  assert.equal(claimSel.querySelectorAll('option').length, 9, 'one option per claim plus "all"');
  issueSel.value = 'I1';
  issueSel.dispatch('change');
  // claims not cited by the issue are dimmed, not removed
  const dimmed = nodesOf(root, 'claim').filter((n) => n.classList.contains('sw-ch-dim'));
  assert.ok(dimmed.length >= 4, `unrelated claims dimmed (${dimmed.length})`);
  issueSel.value = '';
  issueSel.dispatch('change');
  assert.equal(root.querySelectorAll('.sw-ch-dim').length, 0);
  claimSel.value = '2';
  claimSel.dispatch('change');
  assert.ok(nodeById(root, 'claim', 2).classList.contains('sw-ch-active'));
  dispose();
});

test('a focused claim opens local details; record words appear only when matched', () => {
  const { root, dispose } = mount(runFixture());
  nodeById(root, 'claim', 0).click();
  const detail = root.querySelector('.sw-ch-detail');
  assert.ok(detail);
  assert.match(detail.textContent, /ferritin 8 ng\/mL/);
  // claim 2's quote was not found: its words must never appear as record text
  nodeById(root, 'claim', 2).click();
  const d2 = root.querySelector('.sw-ch-detail');
  assert.ok(!d2.textContent.includes('no acute lesion seen'), 'unmatched quote never shown');
  assert.match(d2.textContent, /not found in the record/i);
  dispose();
});

test('cite chips navigate only for validated /app/ links of known records', () => {
  const navs = [];
  const { root, dispose } = mount(runFixture({ claims: [
    { text: 'cites a known record', cites: ['record:7'], agent: 'labs', stance: 'support', group: 0 },
    { text: 'cites a paper', cites: ['pmid:222'], agent: 'literature', stance: 'support', group: 0 },
    { text: 'cites an unknown record', cites: ['record:99'], agent: 'historian', stance: 'support', group: 0 },
    { text: 'cites a record with a bad card', cites: ['record:13'], agent: 'visit', stance: 'support', group: 0 },
  ] }), { nav: (p) => navs.push(p) });
  nodeById(root, 'claim', 0).click();
  const chips = () => root.querySelectorAll('.sw-ch-cite');
  // known record with a clean card: a button that navigates
  const known = [...chips()].find((c) => c.getAttribute('data-cite') === 'record:7');
  assert.ok(known, 'known record chip rendered');
  known.click();
  assert.deepEqual(navs, ['/app/labs']);
  // paper, unknown record, bad card: never navigate
  navs.length = 0;
  nodeById(root, 'claim', 1).click();
  for (const c of chips()) c.click();
  nodeById(root, 'claim', 2).click();
  for (const c of chips()) c.click();
  nodeById(root, 'claim', 3).click();
  for (const c of chips()) c.click();
  assert.deepEqual(navs, [], 'no navigation for pmid, unknown ids or unsafe cards');
  dispose();
});

test('labels map roles to words; missing labels never crash or print undefined', () => {
  const { root, dispose } = mount(runFixture(), { labels: { labs: 'Blood-test reader' } });
  assert.match(root.textContent, /Blood-test reader/);
  const { root: r2, dispose: d2 } = mount(runFixture({ claims: [{ text: 'x', cites: [], agent: 'mystery_seat', stance: 'support', group: 0 }] }));
  assert.ok(!r2.textContent.includes('undefined'));
  assert.ok(!r2.textContent.includes('null'));
  d2();
  dispose();
});

test('a large run stays bounded but every flag and claim stays reachable', () => {
  const claims = [];
  for (let i = 0; i < 60; i += 1) {
    claims.push({ text: `statement number ${i} about the records`, cites: [`record:${7 + (i % 3)}`],
      agent: ['historian', 'labs', 'radiology'][i % 3], stance: 'support', group: i % 4,
      check: i % 7 === 0 ? 'not_supported' : 'supported', quote: i % 2 ? `value ${i}` : '', quote_check: i % 2 ? 'found' : '' });
  }
  const run = runFixture({ claims, differential: { rows: [{ id: 'D9', explanation: 'Another explanation', standing: 'possible', for_claims: [], against_claims: [] }], changes: [] } });
  const vm = challengesVM(run);
  assert.ok(vm.flags.some((f) => f.code === 'unsupported'), 'flags computed over the large run');
  const { root, dispose } = mount(run);
  const shown = nodesOf(root, 'claim').length;
  assert.ok(shown <= 24, `graph bounded to ${shown} claim nodes`);
  const claimSel = root.querySelector('#sw-ch-claim');
  assert.equal(claimSel.querySelectorAll('option').length, 61, 'every claim reachable from the filter');
  const more = root.querySelector('.sw-ch-more');
  assert.ok(more, 'a control expands the graph');
  more.click();
  assert.equal(nodesOf(root, 'claim').length, 60, 'expansion shows every claim');
  dispose();
});

test('dispose clears the mount, an aborted signal disposes at once, and re-mount is safe', () => {
  const { root, dispose } = mount(runFixture());
  assert.ok(root.querySelector('.sw-ch-flags'));
  dispose();
  assert.equal(root.firstChild, null, 'dispose empties the root');
  dispose(); // idempotent
  const ac = new AbortController();
  ac.abort();
  const r2 = document.createElement('div');
  const d2 = mountChallenges(r2, runFixture(), { signal: ac.signal });
  assert.equal(typeof d2, 'function');
  assert.equal(r2.firstChild, null, 'an already-aborted signal renders nothing');
  d2();
  const ac2 = new AbortController();
  const r3 = document.createElement('div');
  mountChallenges(r3, runFixture(), { signal: ac2.signal });
  assert.ok(r3.querySelector('.sw-ch-flags'));
  ac2.abort();
  assert.equal(r3.firstChild, null, 'aborting the signal disposes the mount');
});

test('the module is native: kit import only, no HTML strings, eval, storage or network', () => {
  assert.match(SRC, /import \{ h \} from '\.\.\/\.\.\/kit\/balm\.js'/);
  for (const bad of ['innerHTML', 'eval(', 'new Function', 'localStorage', 'sessionStorage',
    'document.write', 'fetch(', 'XMLHttpRequest', 'import(']) {
    assert.ok(!SRC.includes(bad), `challenge.js must not contain ${bad}`);
  }
});

test('challenge.css is scoped, token-based, touch-friendly and responsive', () => {
  assert.match(CSS, /\.sw-ch/);
  assert.match(CSS, /min-height:\s*44px/);
  assert.match(CSS, /@media/);
  assert.match(CSS, /var\(--ink/);
  assert.match(CSS, /var\(--line/);
  assert.ok(!/position:\s*fixed/i.test(CSS), 'no fixed overlays');
});

test('native issues map claim indexes rather than timeline references; identical statements may have distinct sources',()=>{
 const vm=challengesVM({issues:[{id:'I1',title:'Open issue',claims:[1],positions:[{cites:['record:0']}]}],claims:[{text:'Same statement',cites:['record:0']},{text:'Same statement',cites:['record:1']}]});
 assert.deepEqual(vm.issues[0].claimIds,[1]);assert.doesNotMatch(vm.flags.find(f=>f.code==='duplicate_evidence').detail,/one piece of evidence/);
});
