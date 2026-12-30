/* Proof page tests on the browser-strict kit DOM stub (F-LOOK-1 lesson:
 * NO lane-local stub — import tests/js/kit/domstub.mjs).
 * Run: node --test tests/js/proof/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { h, ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/proof/page.js')).default;

const AUDIT = {
  events: [
    { seq: 12, ts: '2026-11-07T10:00:00Z', action: 'labs.view', actor: 'you',
      anchored: true, target_type: 'panel', target_id: 'p1' },
    { seq: 9, ts: '2026-11-06T09:00:00Z', action: 'admin.thing',
      actor: 'someone else', anchored: false },
    { seq: 4, ts: '2026-11-05T08:00:00Z', action: 'labs.upload', actor: 'you',
      anchored: true },
  ],
  has_more: true, next_before: 4,
  chain: { ok: true, checked: 3, links: 1, gaps: 1, first_bad_seq: null },
  total: 3,
};
const ANCHORS = {
  available: true, mode: 'prepare', dev_mode: true, my_events: 3, covered: 2,
  pending: 1, last_anchored_to_seq: 10,
  checkpoints: [{
    id: 1, from_seq: 1, to_seq: 10, root_hex: 'f'.repeat(64),
    payload_hex: 'ab'.repeat(45), mode: 'prepare', status: 'prepared',
    txid: null, created: '2026-11-07T02:00:00Z', my_events: 2,
    my_first_seq: 4, my_last_seq: 9, my_provable_seqs: [4, 9],
  }],
};
const RECORDS = {
  records: [
    { id: 'b1', kind: 'labs', mime: 'text/plain', size: 4096,
      sha256: 'a'.repeat(64), name: 'panel-0.txt', created: '2026-11-01T00:00:00Z' },
    { id: 'b2', kind: 'imaging', mime: 'application/dicom', size: 1048576,
      sha256: 'b'.repeat(64), name: 'scan.dcm', created: '2026-11-02T00:00:00Z' },
  ],
  count: 2,
};
const PACKS = {
  packs: [
    { job_id: 'j_done1', status: 'done', progress: 100, downloaded: false,
      download_href: '/api/proof/packs/j_done1?download=1',
      created: '2026-11-06T00:00:00Z' },
  ],
  count: 1,
};
const PROOF_12 = {
  seq: 12, audit_hash: 'c'.repeat(64), leaf_index: 2, tree_size: 10,
  root: 'f'.repeat(64), path: ['01' * 0 || 'ab'], anchor: { id: 1 },
  verify_instructions: '1. Save this file (proof.json)...\n2. Offline: python3 verify_proof.py proof.json',
  payload_hex: 'cd'.repeat(45),
};

function err(code, status) {
  const e = new Error(code);
  e.code = code;
  e.status = status;
  return e;
}

function makeCtx({ role = 'member', failAudit = false, anchors = ANCHORS,
                   failAnchors = false } = {}) {
  const calls = [];
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (path.startsWith('/api/proof/audit')) {
      if (failAudit) throw err('internal', 500);
      return AUDIT;
    }
    if (path === '/api/proof/anchors') {
      if (failAnchors) throw err('internal', 500);
      return anchors;
    }
    if (path === '/api/proof/records') return RECORDS;
    if (path === '/api/proof/packs' && opts.method === 'POST') {
      return { job_id: 'j_new1' };
    }
    if (path === '/api/proof/packs') return PACKS;
    if (path === '/api/proof/packs/j_new1') {
      return { job_id: 'j_new1', status: 'done', progress: 100,
               result: { pack_id: 'pb1', n_files: 2, total_bytes: 1052672,
                         manifest_sha256: 'e'.repeat(64),
                         generated: '2026-11-07T12:00:00Z',
                         filename: 'balm-evidence-pack-2026-11-07.zip',
                         download_href: '/api/proof/packs/j_new1?download=1' } };
    }
    if (path === '/api/proof/proof/12') return PROOF_12;
    if (path === '/api/proof/admin/chain') {
      return { ok: true, checked: 30, first_bad_seq: null, last_seq: 30,
               anchors: [] };
    }
    throw err('not_found', 404);
  };
  return { ctx: { api, h, ui, user: { id: 'u1', role },
                  route: '/app/proof', params: {}, nav() {} }, calls };
}

const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

function textOf(node) {
  return node.textContent || '';
}

function findButtons(root, label) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'BUTTON' && textOf(n) === label) out.push(n);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(root);
  return out;
}

function findByText(root, re) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.nodeType === 3 && re.test(n.data)) out.push(n.parentNode);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(root);
  return out;
}

async function mountPage(ctx) {
  const target = new StubNode('div');
  const view = await page.mount(target, ctx);
  return { target, view };
}

test('mount renders three tabs with data', async () => {
  const { ctx, calls } = makeCtx();
  const { target } = await mountPage(ctx);
  assert.ok(findButtons(target, 'Who touched my data').length);
  assert.ok(findButtons(target, 'Anchor proofs').length);
  assert.ok(findButtons(target, 'Evidence pack').length);
  const paths = calls.map((c) => c.path.split('?')[0]);
  for (const p of ['/api/proof/audit', '/api/proof/anchors',
                   '/api/proof/records', '/api/proof/packs']) {
    assert.ok(paths.includes(p), p);
  }
  // member: no admin global call
  assert.ok(!paths.includes('/api/proof/admin/chain'));
  // chain badge from the slice
  assert.ok(findByText(target, /Your log is intact — 3 entries checked/).length);
  // audit rows visible with anchored proof buttons + waiting hint
  assert.ok(findButtons(target, 'Proof #12').length);
  assert.ok(findButtons(target, 'Proof #4').length);
  assert.ok(findByText(target, /^waiting$/).length);
  // actions read in plain words; the raw action is one hover away, not printed
  const what = findByText(target, /^Labs · view$/);
  assert.equal(what.length, 1);
  assert.equal(what[0].getAttribute('title'), 'labs.view');
  assert.ok(!findByText(target, /labs\.view/).length);
  assert.ok(findByText(target, /^You$/).length, 'actor capitalised');
  // every tab opens with a plain explanation of what it is for
  assert.ok(findByText(target, /Lines cannot be edited or removed/).length);
  // this server only prepares anchors: it says so, and promises no publishing (E41)
  assert.ok(findByText(target, /An anchor is a fingerprint of the newest log entries/).length);
  assert.ok(findByText(target, /An evidence pack is one zip file/).length);
  page.unmount();
});

test('tab switching shows anchors view with honest dev state', async () => {
  const { ctx } = makeCtx();
  const { target } = await mountPage(ctx);
  findButtons(target, 'Anchor proofs')[0].click();
  assert.ok(findByText(target, /Anchor #1/).length);
  assert.ok(findByText(target, /Kept on this server — not published$/).length);
  assert.ok(findByText(target, /log entries #1 to #10/).length);
  assert.ok(findByText(target, /Test mode: on this server anchors are made but not published/).length);
  assert.ok(findByText(target, /2 of 3/).length);
  assert.ok(findButtons(target, 'Proof #4').length);
  assert.ok(findButtons(target, 'Proof #9').length);
  assert.ok(findByText(target, /verify_proof\.py/).length);
  page.unmount();
});

test('proof dialog fetches the event proof and shows instructions', async () => {
  const { ctx, calls } = makeCtx();
  const { target } = await mountPage(ctx);
  findButtons(target, 'Anchor proofs')[0].click();
  findButtons(target, 'Proof #12')[0].click();
  await sleep(10);
  assert.ok(calls.some((c) => c.path === '/api/proof/proof/12'));
  assert.ok(findByText(target, /Proof for entry #12/).length);
  assert.ok(findByText(target, /verify_proof\.py proof\.json/).length);
  // download links include the one-time proof href
  const hrefs = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'A' && (n.getAttribute('href') || '').includes('download=1')) {
      hrefs.push(n.getAttribute('href'));
    }
    for (const c of n.childNodes || []) walk(c);
  };
  walk(target);
  assert.ok(hrefs.includes('/api/proof/proof/12?download=1'));
  findButtons(target, 'Close')[0].click();
  // precise: the static "Proofs for your entries…" label on anchor cards
  // legitimately remains; the DIALOG badge must be gone
  assert.ok(!findByText(target, /Proof for entry #12/).length);
  assert.ok(!findByText(target, /verify_proof\.py proof\.json/).length);
  page.unmount();
});

test('a proof asked for from the log opens the anchors tab (it used to load unseen)', async () => {
  const { ctx } = makeCtx();
  const { target, view } = await mountPage(ctx);
  // on the "Who touched my data" tab the anchors panel is hidden
  assert.equal(view.anchorsPanel.hasAttribute('hidden'), true);
  findButtons(target, 'Proof #12')[0].click(); // first match is the log row's button
  await sleep(10);
  assert.equal(view.anchorsPanel.hasAttribute('hidden'), false, 'anchors tab shown');
  assert.equal(view.auditPanel.hasAttribute('hidden'), true);
  assert.equal(view.tabBtns.anchors.getAttribute('aria-selected'), 'true');
  assert.equal(view.tabBtns.audit.getAttribute('aria-selected'), 'false');
  assert.ok(findByText(target, /Proof for entry #12/).length);
  page.unmount();
});

test('kind filter change refetches with query', async () => {
  const { ctx, calls } = makeCtx();
  const { target } = await mountPage(ctx);
  // find the kind select (first select in the audit panel)
  let sel = null;
  const walk = (n) => {
    if (!n || sel) return;
    if (n.tagName === 'SELECT' && (n.getAttribute('aria-label') || '') === 'Filter by area') sel = n;
    for (const c of n.childNodes || []) walk(c);
  };
  walk(target);
  assert.ok(sel, 'kind select rendered');
  // select the labs. option (second option; stub selects hold value via
  // child option value attr)
  const opt = sel.childNodes.find((o) => o.getAttribute && o.getAttribute('value') === 'labs.');
  assert.ok(opt, 'labs. option present from actionDomains');
  assert.equal(textOf(opt), 'Labs', 'the option reads as an area name, not "labs."');
  sel.value = 'labs.';
  sel.dispatch('change');
  await sleep(10);
  const auditCalls = calls.filter((c) => c.path.startsWith('/api/proof/audit'));
  assert.equal(auditCalls.length, 2);
  assert.ok(auditCalls[1].path.includes('kind=labs.'));
  page.unmount();
});

test('degraded audit shows banner, anchors unavailable shows reason', async () => {
  const { ctx } = makeCtx({ failAudit: true, failAnchors: false,
                            anchors: { available: false,
                                       reason: 'anchor_store_not_installed',
                                       checkpoints: [], my_events: 1, covered: 0,
                                       pending: 1 } });
  const { target } = await mountPage(ctx);
  assert.ok(findByText(target, /proof service is not answering/).length);
  assert.ok(findByText(target, /No audit events for you yet/).length);
  findButtons(target, 'Anchor proofs')[0].click();
  // the reason is explained in words; the internal code is not printed
  assert.ok(findByText(target, /Anchoring is not switched on for this server/).length);
  assert.ok(!findByText(target, /anchor_store_not_installed/).length);
  assert.ok(!findByText(target, /No anchor covers your entries yet/).length,
    'no second, contradictory empty state');
  page.unmount();
});

test('pack builder: select, build, poll, one-time download, delete', async () => {
  const { ctx, calls } = makeCtx();
  const confirmBackup = ui.confirmDialog;
  let confirmAnswer = true;
  ui.confirmDialog = async () => confirmAnswer;
  try {
    const { target } = await mountPage(ctx);
    findButtons(target, 'Evidence pack')[0].click();

    // select first record via its checkbox
    let cb = null;
    const walk = (n) => {
      if (!n || cb) return;
      if (n.tagName === 'INPUT' && n.getAttribute('type') === 'checkbox'
          && n.getAttribute('aria-label') === 'Include panel-0.txt') cb = n;
      for (const c of n.childNodes || []) walk(c);
    };
    walk(target);
    cb.click(); // change event toggles selection via dispatch? checkboxes use change
    cb.dispatch('change');
    await sleep(5);
    assert.ok(findByText(target, /1 file selected — 4.0 KB/).length,
              'selection stats update');

    // build
    findButtons(target, 'Build evidence pack')[0].click();
    await sleep(600); // poll tick 250ms
    const post = calls.find((c) => c.path === '/api/proof/packs'
      && c.opts.method === 'POST');
    assert.ok(post, 'POST fired');
    assert.deepEqual(post.opts.body.blob_ids, ['b1']);
    assert.equal(post.opts.body.include_audit, true);
    assert.ok(findByText(target, /2 \(1.0 MB\)/).length, 'result rows render');
    assert.ok(findButtons(target, '↓ Download the pack (one time only)').length);
    // the finished pack is listed once (it used to show twice), under a date
    assert.equal(findByText(target, /^Pack built /).length, 2, 'new pack + the earlier one');
    assert.ok(!findByText(target, /j_new1|j_done1/).length, 'no internal job ids on screen');
    assert.ok(findByText(target, /No files picked yet/).length, 'selection cleared after the build');

    // history entry with delete; confirm dialog accepted
    const del = findButtons(target, 'Delete this pack');
    assert.ok(del.length);
    del[del.length - 1].click();
    await sleep(10);
    const delCall = calls.find((c) => c.path.startsWith('/api/proof/packs/')
      && c.opts.method === 'DELETE');
    assert.ok(delCall, 'DELETE fired');
    await sleep(20);
    // the server in this test keeps listing the deleted pack as done (as the
    // live one did): its card must still go away, with no dead Download button
    assert.equal(findByText(target, /^Pack built /).length, 1, 'deleted pack no longer listed');
    assert.equal(findButtons(target, 'Delete this pack').length, 1);
  } finally {
    ui.confirmDialog = confirmBackup;
    page.unmount();
  }
});

test('selection cap disables build and warns', async () => {
  const big = { records: [{ id: 'huge', kind: 'imaging', mime: 'a/b',
    size: 65 * 1024 * 1024, sha256: 'd'.repeat(64), name: 'huge.dcm',
    created: '2026-11-01T00:00:00Z' }], count: 1 };
  const { ctx } = makeCtx();
  const orig = ctx.api;
  ctx.api = async (path, opts) => (path === '/api/proof/records' ? big : orig(path, opts));
  const { target } = await mountPage(ctx);
  findButtons(target, 'Evidence pack')[0].click();
  findButtons(target, 'Select all')[0].click();
  await sleep(5);
  assert.ok(findByText(target, /Selection too large/).length);
  const build = findButtons(target, 'Build evidence pack')[0];
  assert.ok(build.hasAttribute('disabled'), 'build disabled over cap');
  page.unmount();
});

test('admin sees the global chain strip', async () => {
  const { ctx, calls } = makeCtx({ role: 'admin' });
  const { target } = await mountPage(ctx);
  assert.ok(calls.some((c) => c.path === '/api/proof/admin/chain'));
  assert.ok(findByText(target, /All accounts: log intact — 30 entries \(administrator view\)/).length);
  page.unmount();
});

test('unmount stops polling (no api calls after)', async () => {
  const { ctx, calls } = makeCtx();
  await mountPage(ctx);
  findButtons;
  page.unmount();
  const n = calls.length;
  await sleep(400);
  assert.equal(calls.length, n, 'no further api calls after unmount');
});

test('the area filter lists areas by the names people read, in alphabetical order', async () => {
  const { ctx } = makeCtx();
  const realApi = ctx.api;
  ctx.api = async (path, opts) => {
    const d = await realApi(path, opts);
    if (!path.startsWith('/api/proof/audit')) return d;
    // by the server's own words these sort auth, careteam, visit, watch
    return { ...d, events: ['watch.create', 'visit.create', 'careteam.person_add', 'auth.login_ok'].map((action, i) => (
      { ...d.events[0], seq: 20 + i, action, label: 'Synthetic entry' })) };
  };
  const { target } = await mountPage(ctx);
  let sel = null;
  const walk = (n) => {
    if (!n || sel) return;
    if (n.tagName === 'SELECT' && (n.getAttribute('aria-label') || '') === 'Filter by area') sel = n;
    for (const c of n.childNodes || []) walk(c);
  };
  walk(target);
  const names = sel.childNodes.filter((o) => o.getAttribute && o.getAttribute('value')).map((o) => textOf(o));
  assert.deepEqual(names, ['Care team', 'Care watch', 'Signing in', 'Visits']);
  page.unmount();
});

test('the log shows the server\'s name for each action, and words the code only when there is none', async () => {
  const { ctx } = makeCtx();
  const realApi = ctx.api;
  ctx.api = async (path, opts) => {
    const d = await realApi(path, opts);
    if (!path.startsWith('/api/proof/audit')) return d;
    return { ...d, events: [
      { ...d.events[0], label: 'Lab results opened' },
      { ...d.events[1], label: 'Admin · thing' },      // the server's stand-in: it did not know it
      d.events[2],                                      // no label at all
    ] };
  };
  const { target } = await mountPage(ctx);
  const named = findByText(target, /^Lab results opened$/);
  assert.equal(named.length, 1);
  assert.equal(named[0].getAttribute('title'), 'labs.view', 'the code stays one hover away');
  assert.equal(findByText(target, /^Labs · view$/).length, 0);
  assert.equal(findByText(target, /^Administrator · thing$/).length, 1);
  assert.equal(findByText(target, /^Admin · thing$/).length, 0);
  assert.equal(findByText(target, /^Labs · upload$/).length, 1);
});
