// CH2 agents-panel tests. Node-only, no deps, no network.
import assert from 'node:assert/strict';
import mod, {
  familyAgentName, foldJargon, hasJargon, eventToFeedItem, eventsToFeed,
  caseToSnapshotItem, runtimeNow, buildViewModel, renderFeedItem,
} from './agents-panel.js';

// minimal DOM stub: supports what the module touches (createElement/textContent/appendChild/lastChild/removeChild)
function stubDoc() {
  const make = (tag) => ({
    tagName: String(tag).toUpperCase(), children: [], _text: '', className: '', type: '',
    set textContent(v) { this._text = String(v ?? ''); this.children = []; },
    get textContent() {
      return this._text + this.children.map((c) => c.textContent).join('');
    },
    appendChild(c) { this.children.push(c); return c; },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); return c; },
    get lastChild() { return this.children[this.children.length - 1] || null; },
    setAttribute() {}, getAttribute() { return null; },
  });
  return { createElement: make };
}
function stubMount(doc) {
  const m = doc.createElement('div');
  m.dataset = {};
  return m;
}

export default async function runTests({ assert: a, fixtures }) {
  a = a || assert;
  const fx = fixtures;

  // --- family agent names ---
  a.equal(familyAgentName('intake'), 'Intake helper');
  a.equal(familyAgentName('reader'), 'Readers');
  a.equal(familyAgentName('reviewer'), 'Reviewer');
  a.equal(familyAgentName(null), 'Agent');
  a.equal(familyAgentName('weird_bot'), 'Weird_bot');

  // --- jargon folding: KRAS G12D MSS hidden behind tap ---
  const folded = foldJargon('SYN café — sample needs a human check. KRAS G12D MSS noted.');
  a.ok(!/KRAS/.test(folded.plain), 'plain text must not contain KRAS');
  a.ok(!/MSS/.test(folded.plain), 'plain text must not contain MSS');
  a.equal(folded.terms.length, 2, 'both jargon terms folded');
  a.match(folded.terms[0].label, /gene change/i);
  a.match(folded.terms[1].label, /stability/i);
  a.ok(hasJargon('phase P4_literature done'));
  a.ok(!hasJargon('a plain sentence about records'));

  // --- chain events -> feed (fixture) ---
  a.ok(Array.isArray(fx.events) && fx.events.length === 3, 'fixture has 3 events');
  const feed = eventsToFeed(fx.events);
  a.equal(feed.length, 3);
  a.equal(feed[0].provenance, 'chain');
  a.ok(feed[0].hash && /^[0-9a-f]{64}$/.test(feed[0].hash), 'chain item carries hash');
  // newest first
  a.ok(feed[0].ts >= feed[1].ts && feed[1].ts >= feed[2].ts);
  // unicode event folds jargon but keeps no jargon leak in plain text
  const gate = feed.find((f) => f.action.includes('human check'));
  a.ok(gate, 'human_gate mapped to plain action');
  a.ok(!gate.text.includes('KRAS'), 'fixture gate msg has no jargon leak');
  // family text uses plain agent name
  a.equal(feed.find((f) => f.agent === 'Reviewer').agent, 'Reviewer');
  a.ok(feed.every((f) => !f.text.includes('reviewer')), 'lowercase raw agent id never in text');
  // non-object events rejected safely
  a.deepEqual(eventsToFeed([null, 42, 'x']), []);

  // --- snapshot: stable current-state item, plain English, jargon in details --- 
  const c1 = { case_id: 'BS-1', status: 'running', phase: 'P4_literature', updated_ts: '2026-11-03T08:04:00Z' };
  const snap1 = caseToSnapshotItem(c1);
  a.equal(snap1.provenance, 'snapshot');
  a.equal(snap1.hash, null, 'snapshot must NOT claim a hash');
  a.ok(!/P\d+[_A-Za-z0-9]*/.test(snap1.text), 'snapshot plain text hides phase codes');
  a.ok(/working now/i.test(snap1.text), 'status mapped to family wording');
  a.ok(snap1.terms.length === 1 && snap1.terms[0].match === 'P4_literature', 'phase code folded into details terms');
  a.equal(caseToSnapshotItem(c1, { ...c1 }).id, snap1.id, 'stable id across re-derivation (no transition diff)');
  a.match(caseToSnapshotItem({ ...c1, status: 'halted_flagged' }, c1).text, /needs review/i);
  a.equal(caseToSnapshotItem(null, null), null);

  // --- runtime current ---
  const rt = runtimeNow(fx.runtimeStatus);
  a.ok(rt, 'fixture runtimeStatus yields a now-item');
  a.equal(rt.provenance, 'runtime-status');
  a.ok(rt.text.includes('working on this case'));
  a.ok(!/step|P\d+_/.test(rt.text), 'runtime plain text has no phase jargon');
  a.ok(rt.terms.length === 1 && rt.terms[0].match === 'P4_literature', 'phase code folded as jargon');
  a.equal(runtimeNow({ daemon: { current: { case_id: null } } }), null);
  a.equal(runtimeNow(null), null);

  // --- view model honesty rules ---
  // live mode, no events capability: snapshot labeled, note says unverified
  const vmLive = buildViewModel({
    mockMode: false, source: 'live', caseId: 'BS-1', case: c1,
    events: [], runtimeStatus: null, capabilities: { events: false },
  });
  a.ok(!vmLive.chainAvailable);
  a.ok(vmLive.provenanceNote.includes('not an audit trail'), 'live snapshot note disclaims audit');
  a.ok(vmLive.feed.every((f) => f.provenance !== 'chain'));
  a.ok(vmLive.feed.every((f) => f.hash === null), 'no fake hash-chain provenance in live mode');

  // === continuation defect 1: lead's exact probe — live mode, fixture case, no events ===
  const vmLead = buildViewModel({
    ...fx, mockMode: false, caseId: fx.case.case_id, events: [],
  });
  for (const it of vmLead.feed) {
    a.ok(!/P\d+[_A-Za-z0-9]*/.test(it.text), `visible text free of phase codes: "${it.text}"`);
    a.ok(!it.text.includes('step:'), 'no "step:" jargon in visible text');
    a.ok(!/KRAS|MSS/.test(it.text), 'no KRAS/MSS in visible text');
  }
  // jargon IS reachable, but only inside details terms
  a.ok(vmLead.feed.some((f) => f.terms.some((t) => t.match === 'P4_literature')), 'phase code only inside details terms');

  // === continuation defect 2: runtime item gating ===
  const rtOtherCase = { daemon: { last_tick_ts: '2026-11-03T08:05:00Z', current: { case_id: 'BS-OTHER', phase: 'P2_report' } } };
  // live, no selected case -> no runtime item even though daemon has a current case
  const vmNoSel = buildViewModel({
    mockMode: false, caseId: null, case: null, events: [], runtimeStatus: rtOtherCase, capabilities: { events: false },
  });
  a.ok(!vmNoSel.feed.some((f) => f.provenance === 'runtime-status'), 'no runtime item without a selected case');
  a.ok(!vmNoSel.feed.some((f) => f.text.includes('this case')), '"this case" claim impossible with no selection');
  // live, selected case but daemon working a DIFFERENT case -> excluded
  const vmOther = buildViewModel({
    mockMode: false, caseId: 'BS-1', case: c1, events: [], runtimeStatus: rtOtherCase, capabilities: { events: false },
  });
  a.ok(!vmOther.feed.some((f) => f.provenance === 'runtime-status'), 'daemon current on another case is not shown');
  // live, exact match -> shown
  const rtMatch = { daemon: { last_tick_ts: '2026-11-03T08:05:00Z', current: { case_id: 'BS-1', phase: 'P4_literature' } } };
  const vmMatch = buildViewModel({
    mockMode: false, caseId: 'BS-1', case: c1, events: [], runtimeStatus: rtMatch, capabilities: { events: false },
  });
  a.ok(vmMatch.feed.some((f) => f.provenance === 'runtime-status'), 'exact daemon/case match shown');
  // explicit mock mode may match the fixture case id
  const vmMockRt = buildViewModel({
    mockMode: true, source: 'mock', caseId: null, case: fx.case,
    events: [], runtimeStatus: fx.runtimeStatus, capabilities: fx.capabilities,
  });
  a.ok(vmMockRt.feed.some((f) => f.provenance === 'runtime-status'), 'mock mode may use fixture case id');

  // === continuation defect 3: repeated renders + case switch ===
  const liveState = {
    mockMode: false, caseId: 'BS-1', case: c1, events: [], runtimeStatus: rtMatch, capabilities: { events: false },
  };
  const vmA = buildViewModel(liveState);
  const vmB = buildViewModel(liveState);
  a.deepEqual(vmB.feed.map((f) => f.id), vmA.feed.map((f) => f.id), 'repeated render keeps the same items (no erase)');
  a.equal(vmB.feed.length, vmA.feed.length);
  // case switch: new case -> new snapshot id, no stale items from the old case
  const c2 = { ...c1, case_id: 'BS-2', status: 'awaiting_human', phase: 'P5_gate', updated_ts: '2026-11-03T08:06:00Z' };
  const vmSwitch = buildViewModel({ ...liveState, caseId: 'BS-2', case: c2, runtimeStatus: null });
  a.ok(vmSwitch.feed.every((f) => !f.id.includes('BS-1')), 'case switch drops old-case items');
  a.ok(vmSwitch.feed.some((f) => f.id.startsWith('snap:BS-2:')), 'new case snapshot present after switch');
  a.ok(vmSwitch.feed.some((f) => /waiting for a human decision/i.test(f.text)));

  // mock mode with fixture events: chain items present, labeled as sample even though hashed
  const vmMock = buildViewModel({
    mockMode: true, source: 'mock', caseId: fx.case.case_id, case: fx.case,
    events: fx.events, runtimeStatus: fx.runtimeStatus, capabilities: fx.capabilities,
  });
  a.ok(vmMock.chainAvailable);
  a.ok(vmMock.feed.some((f) => f.provenance === 'chain'));
  a.ok(vmMock.provenanceNote.includes('sample'), 'mock feed labeled sample even when hashed');
  // empty state
  const vmEmpty = buildViewModel({ mockMode: false, events: [], case: null, runtimeStatus: null, capabilities: { events: false } });
  a.ok(vmEmpty.empty);
  a.ok(vmEmpty.feed.length === 0);

  // --- render: DOM-safe (textContent only), jargon inside closed details ---
  const doc = stubDoc();
  const mount = stubMount(doc);
  const shellState = {
    mockMode: true, source: 'mock', caseId: fx.case.case_id, case: fx.case,
    events: fx.events, runtimeStatus: fx.runtimeStatus, capabilities: fx.capabilities,
  };
  const ctx = { document: doc, mount, state: shellState };
  await mod.init(ctx);
  a.ok(mount.children.some((c) => c.tagName === 'STYLE'), 'scoped style injected inside own mount');
  mod.render(shellState, ctx);
  const texts = [];
  const walk = (n) => { texts.push(n._text); n.children.forEach(walk); };
  walk(mount);
  const all = texts.join('|');
  a.ok(all.includes('What just happened'), 'feed section present');
  a.ok(all.includes('Reviewer'), 'agent names rendered');
  a.ok(!all.includes('KRAS G12D — sample'), 'no raw jargon in summary text');
  a.ok(mount.children.some((c) => c.tagName === 'UL' && c.className === 'feed'), 'feed list rendered');
  // a details element exists for jargon-bearing runtime item
  const item = renderFeedItem(doc, rt);
  const detailText = (() => { const out = []; const w = (n) => { out.push(n._text); n.children.forEach(w); }; w(item); return out.join('|'); })();
  a.ok(detailText.includes('P4_literature'), 'technical term available inside details');
  a.ok(!detailText.startsWith('P4_literature'), 'term not in the visible line first');
  // === continuation defect 4: no <button> nesting; details sits in a non-interactive row ===
  const flat = (() => { const out = []; const w = (n) => { out.push(n); n.children.forEach(w); }; w(item); return out; })();
  a.ok(!flat.some((n) => n.tagName === 'BUTTON'), 'no <button> anywhere in a feed item');
  const det = flat.find((n) => n.tagName === 'DETAILS');
  a.ok(det, 'details element present');
  a.ok(!flat.some((n) => n.tagName === 'BUTTON' && n.children.includes(det)), 'details never nested in a button');
  // visible-line text (first text child) vs details text: jargon only in the latter
  const rowNode = item.children[0];
  const spans = rowNode.children.filter((n) => n.tagName === 'SPAN');
  const bodySpan = spans[1];
  a.ok(bodySpan.children[0]._text && !/P\d+_/.test(bodySpan.children[0]._text), 'visible line has no phase code');
  const detText = (() => { const out = []; const w = (n) => { out.push(n._text); n.children.forEach(w); }; w(det); return out.join(''); })();
  a.ok(/P4_literature/.test(detText), 'phase code inside details');
  // repeated module renders keep the feed populated (defect 3, at render level)
  mod.render(shellState, ctx);
  mod.render(shellState, ctx);
  const ulAfter = mount.children.filter((c) => c.tagName === 'UL' && c.className === 'feed');
  a.ok(ulAfter.length === 1 && ulAfter[0].children.length > 0, 'feed still populated after repeated renders');
  // renderFeedItem never uses innerHTML anywhere in module (source check)
  const src = (await import('node:fs')).readFileSync(new URL('./agents-panel.js', import.meta.url), 'utf8');
  a.ok(!/innerHTML/.test(src), 'no innerHTML usage');

  // === M4 C29: empty feed renders NO agent entries (no invented "Planner") ===
  {
    const doc2 = stubDoc(); const mount2 = stubMount(doc2);
    const ctx2 = { document: doc2, mount: mount2, state: {} };
    await mod.init(ctx2);
    const emptyState = { mockMode: false, events: [], case: null, runtimeStatus: null, capabilities: { events: false } };
    mod.render(emptyState, ctx2);
    const agentsUl = mount2.children.find((c) => c.tagName === 'UL' && c.className === 'agents');
    a.ok(agentsUl, 'agents ul rendered');
    a.equal(agentsUl.children.length, 0, 'no agent entries when feed is empty');
    const t2 = (() => { const out = []; const w = (n) => { out.push(n._text); n.children.forEach(w); }; w(mount2); return out.join('|'); })();
    a.ok(!t2.includes('Planner'), 'no invented Planner when feed empty');
    a.ok(t2.includes('No agent activity yet.'), 'empty state text stays');
  }

  // === M4 C28: agent entries are non-interactive li > span, never <button> ===
  {
    const doc3 = stubDoc(); const mount3 = stubMount(doc3);
    const ctx3 = { document: doc3, mount: mount3, state: {} };
    await mod.init(ctx3);
    const mockState = { mockMode: true, source: 'mock', caseId: fx.case.case_id, case: fx.case,
      events: fx.events, runtimeStatus: fx.runtimeStatus, capabilities: fx.capabilities };
    mod.render(mockState, ctx3);
    const agentsUl3 = mount3.children.find((c) => c.tagName === 'UL' && c.className === 'agents');
    a.ok(agentsUl3.children.length > 0, 'agent entries present with a populated feed');
    for (const li of agentsUl3.children) {
      const flat = []; const w = (n) => { flat.push(n); n.children.forEach(w); }; w(li);
      a.ok(!flat.some((n) => n.tagName === 'BUTTON'), 'agent entry contains no <button>');
      const spans = li.children.filter((n) => n.tagName === 'SPAN');
      a.equal(spans.length, 2, 'agent entry is li > span (avatar + name)');
      a.ok(spans[0].className.includes('ag'), 'avatar span keeps V4 .ag class');
    }
  }

  // === M4 C30: note claims "Below is a snapshot..." only when a snapshot item exists ===
  {
    const vmNoSnap = buildViewModel({ mockMode: false, source: 'live', caseId: null, case: null,
      events: [], runtimeStatus: null, capabilities: { events: false } });
    a.ok(!vmNoSnap.provenanceNote.includes('snapshot of the case file'), 'no "below is a snapshot" claim with nothing below');
    a.ok(vmNoSnap.provenanceNote.includes('Live events are not published yet'), 'fallback note used when nothing is below');
    const vmWithSnap = buildViewModel({ mockMode: false, source: 'live', caseId: 'BS-1', case: c1,
      events: [], runtimeStatus: null, capabilities: { events: false } });
    a.ok(vmWithSnap.feed.some((f) => f.provenance === 'snapshot'), 'snapshot item present in this vm');
    a.ok(vmWithSnap.provenanceNote.includes('snapshot of the case file'), 'snapshot claim kept when a snapshot IS below');
    a.ok(vmWithSnap.provenanceNote.includes('not an audit trail'), 'audit disclaimer kept');
  }

  // === M4 C26: whole feed newest-first by ts across chain/snapshot/runtime ===
  {
    // chain event NEWER than snapshot+runtime ts -> must sort first
    const evNew = { ts: '2026-11-03T09:00:00Z', event: 'case_created', payload: { agent: 'intake', message: '' }, hash: 'a'.repeat(64) };
    const vmOrder = buildViewModel({ mockMode: true, source: 'mock', caseId: fx.case.case_id,
      case: { ...fx.case, updated_ts: '2026-11-03T08:04:00Z' },
      events: [evNew], runtimeStatus: { daemon: { last_tick_ts: '2026-11-03T08:05:00Z', current: { case_id: fx.case.case_id, phase: fx.case.phase } } },
      capabilities: fx.capabilities });
    const tss = vmOrder.feed.map((f) => String(f.ts));
    const sorted = tss.every((t, i) => i === 0 || tss[i - 1] >= t);
    a.ok(sorted, `feed globally newest-first by ts: ${tss.join(' , ')}`);
    a.equal(vmOrder.feed[0].provenance, 'chain', 'newest chain item leads despite snapshot/runtime push order');
  }

  // --- destroy cleans up (re-bind the first ctx — module keeps one currentCtx) ---
  await mod.init(ctx);
  mod.destroy();
  a.equal(mount.children.length, 0, 'destroy empties mount');

  return { feed: vmMock.feed.length, chainHashed: vmMock.feed.filter((f) => f.provenance === 'chain').length };
}
runTests.runTests = runTests;
