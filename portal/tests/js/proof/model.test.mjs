/* Proof model tests — pure view-logic. Run: node --test tests/js/proof/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  PACK_MAX_BYTES, PACK_MAX_FILES, actionDomains, adminGlobalBadge,
  anchorRangeText, anchorStatusChip, anchorsSummary, chainBadge,
  degradeMessage, fmtBytes, gapsNote, isProofDownloadable, packPayload,
  packStateView, selectionStats, shortHash, toggleSelection,
  actionLabel, domainLabel, rowActor, recordKindLabel, packableRecords,
  selectionLine, listablePacks, modeText, rowLabel, AREA_LABELS,
} from '../../../static/lanes/proof/model.js';

test('fmtBytes', () => {
  assert.equal(fmtBytes(0), '0 B');
  assert.equal(fmtBytes(512), '512 B');
  assert.equal(fmtBytes(2048), '2.0 KB');
  assert.equal(fmtBytes(5 * 1024 * 1024), '5.0 MB');
  assert.equal(fmtBytes(null), '—');
});

test('chainBadge slice-only verdicts', () => {
  assert.deepEqual(chainBadge({ ok: true, checked: 7 }),
    { text: 'Your log is intact — 7 entries checked', tone: 'pass' });
  assert.deepEqual(chainBadge({ ok: true, checked: 1 }),
    { text: 'Your log is intact — 1 entry checked', tone: 'pass' });
  assert.deepEqual(chainBadge({ ok: true, checked: 0 }),
    { text: 'Your log is intact — no entries yet', tone: 'pass' });
  assert.deepEqual(chainBadge({ ok: false, checked: 3, first_bad_seq: 9 }),
    { text: 'Your log is broken at entry #9 — tell your administrator', tone: 'fail' });
  assert.equal(chainBadge(null), null);
  assert.equal(gapsNote({ gaps: 2 }),
    "Other accounts' entries sit between yours in 2 places; you are never shown those.");
  assert.match(gapsNote({ gaps: 1 }), /in 1 place;/);
  assert.equal(gapsNote({ gaps: 0 }), null);
  assert.equal(gapsNote(null), null);
});

test('anchorStatusChip honesty', () => {
  // a prepared anchor is never dressed up as published
  assert.deepEqual(anchorStatusChip('prepared', null),
    { text: 'Made on this server — not published yet', tone: 'hold' });
  const bc = anchorStatusChip('broadcast', 'a'.repeat(64));
  assert.equal(bc.tone, 'pass');
  assert.ok(bc.text.startsWith('Published — transaction aaaaaaaaaa…'));
  assert.equal(anchorStatusChip('broadcast', null).text, 'Published');
  assert.deepEqual(anchorStatusChip('failed', null), { text: 'Publishing failed', tone: 'fail' });
});

test('anchorsSummary counts and dev mode', () => {
  const chips = anchorsSummary({ my_events: 5, covered: 4, pending: 1,
    checkpoints: [{}], mode: 'prepare', dev_mode: true });
  assert.deepEqual(chips.map((c) => `${c.label}=${c.value}`), [
    'Your log entries=5', 'Sealed by an anchor=4 of 5', 'Waiting for the next anchor=1',
    'Anchors so far=1', 'This server=test — anchors are not published',
  ]);
  const prod = anchorsSummary({ my_events: 2, covered: 2, pending: 0,
    checkpoints: [{}], mode: 'testnet', dev_mode: false });
  assert.equal(prod.at(-1).value, 'published to a test network');
  assert.equal(prod[1].tone, 'pass');
  assert.deepEqual(anchorsSummary(null), []);
  assert.equal(modeText({ mode: 'mainnet', dev_mode: false }), 'published to the public blockchain');
  assert.equal(modeText({ mode: 'prepare', dev_mode: false }), 'anchors are prepared but not published');
  assert.equal(modeText({ mode: 'somethingnew', dev_mode: false }), 'somethingnew');
  assert.equal(modeText({}), '');
  // no anchoring mode reported -> no "This server" chip at all
  assert.equal(anchorsSummary({ my_events: 1, covered: 0, pending: 1, checkpoints: [] }).length, 4);
});

test('anchorRangeText + shortHash', () => {
  assert.equal(anchorRangeText({ from_seq: 3, to_seq: 41 }), 'log entries #3 to #41');
  assert.equal(shortHash('abcdef1234'), 'abcdef1234…');
  assert.equal(shortHash(null), '—');
});

test('actionDomains extracts prefixes once, sorted', () => {
  assert.deepEqual(
    actionDomains([
      { action: 'labs.view' }, { action: 'labs.upload' },
      { action: 'auth.login' }, { action: 'swarm.run' }, { action: 'weird' },
    ]),
    ['auth.', 'labs.', 'swarm.'],
  );
  assert.deepEqual(actionDomains([]), []);
  assert.deepEqual(actionDomains(null), []);
});

test('isProofDownloadable needs anchored', () => {
  assert.equal(isProofDownloadable({ anchored: true }), true);
  assert.equal(isProofDownloadable({ anchored: false }), false);
  assert.equal(isProofDownloadable({}), false);
});

test('toggleSelection', () => {
  assert.deepEqual(toggleSelection(['a'], 'a'), []);
  assert.deepEqual(toggleSelection(['a'], 'b'), ['a', 'b']);
});

test('selectionStats caps mirror the server', () => {
  const recs = [{ id: 'a', size: 10 }, { id: 'b', size: PACK_MAX_BYTES }];
  const s = selectionStats(recs, ['a', 'b']);
  assert.equal(s.count, 2);
  assert.equal(s.overCount, false);
  assert.equal(s.overBytes, true);
  assert.match(s.warning, /too large/i);
  const many = Array.from({ length: PACK_MAX_FILES + 1 },
    (_, i) => ({ id: `r${i}`, size: 1 }));
  const s2 = selectionStats(many, many.map((r) => r.id));
  assert.equal(s2.overCount, true);
  assert.match(s2.warning, /Too many files/);
  const ok = selectionStats(recs, ['a']);
  assert.equal(ok.warning, null);
  assert.equal(ok.count, 1);
});

test('packPayload shape', () => {
  assert.deepEqual(packPayload(['x', 'y'], true),
    { blob_ids: ['x', 'y'], include_audit: true });
  assert.deepEqual(packPayload([], false),
    { blob_ids: [], include_audit: false });
});

test('packStateView machine', () => {
  assert.equal(packStateView(null).label, '—');
  assert.deepEqual(packStateView({ status: 'queued' }).tone, 'run');
  assert.equal(packStateView({ status: 'queued' }).label, 'Waiting to start');
  assert.equal(packStateView({ status: 'running', progress: 40 }).label, 'Building 40%');
  assert.equal(packStateView({ status: 'done', downloaded: true }).label, 'Already downloaded');
  // a pack whose zip was deleted can never be offered for download
  assert.deepEqual(packStateView({ status: 'done', downloaded: false, available: false }),
    { label: 'Deleted', tone: undefined, canDownload: false });
  assert.deepEqual(packStateView({ status: 'running', progress: 40 }),
    { label: 'Building 40%', tone: 'run', canDownload: false });
  assert.deepEqual(packStateView({ status: 'failed', error: 'x' }),
    { label: 'Failed', tone: 'fail', canDownload: false });
  assert.deepEqual(packStateView({ status: 'done', downloaded: false }),
    { label: 'Ready', tone: 'pass', canDownload: true });
  assert.deepEqual(packStateView({ status: 'done', downloaded: true }),
    { label: 'Already downloaded', tone: 'hold', canDownload: false });
});

test('adminGlobalBadge', () => {
  assert.deepEqual(adminGlobalBadge({ ok: true, checked: 99 }),
    { text: 'All accounts: log intact — 99 entries (administrator view)', tone: 'pass' });
  assert.deepEqual(adminGlobalBadge({ ok: false, checked: 10, first_bad_seq: 11 }).tone, 'fail');
  assert.match(adminGlobalBadge({ ok: false, checked: 10, first_bad_seq: 11 }).text, /#11/);
  assert.equal(adminGlobalBadge(null), null);
});

test('degradeMessage mapping', () => {
  assert.match(degradeMessage({ code: 'consent_required' }), /consent/i);
  assert.match(degradeMessage({ code: 'consent_required' }), /Account, then Consents/);
  assert.match(degradeMessage({ code: 'not_found', message: 'pack blob gone' }), /could not be found/);
  assert.match(degradeMessage({ status: 503 }), /not answering/i);
  assert.match(degradeMessage({ code: 'network', status: 0 }), /not answering/i);
  assert.match(degradeMessage(null), /went wrong/i);
  // developer-facing server text never reaches the page
  const bad = degradeMessage({ code: 'bad_request', status: 400, message: 'kind must match [a-z][a-z0-9_.]{0,63}' });
  assert.match(bad, /not accepted/);
  assert.doesNotMatch(bad, /\[a-z\]|must match/);
  assert.doesNotMatch(degradeMessage({ code: 'not_found', message: 'pack blob gone' }), /blob/);
});

test('actionLabel / domainLabel / rowActor: the log reads in plain words', () => {
  assert.equal(actionLabel('auth.login_ok'), 'Signed in');
  assert.equal(actionLabel('auth.session_start'), 'Session started');
  assert.equal(actionLabel('ai.call'), 'AI assistant used');
  assert.equal(actionLabel('lit.stats'), 'Literature team · stats');
  assert.equal(actionLabel('labs.view'), 'Labs · view');
  assert.equal(actionLabel('records.fhir_import'), 'Records · fhir import');
  assert.equal(actionLabel('case.sheet_print'), 'Cases · sheet print');
  assert.equal(actionLabel('brandnew.do_thing'), 'Brandnew · do thing');
  assert.equal(actionLabel('solo'), 'Solo');
  assert.equal(actionLabel(''), 'Unnamed action');
  assert.equal(actionLabel(null), 'Unnamed action');
  assert.equal(domainLabel('labs.'), 'Labs');
  assert.equal(domainLabel('ai.'), 'AI assistant');
  assert.equal(domainLabel('auth'), 'Signing in');
  assert.equal(domainLabel('care_thing.'), 'Care thing');
  assert.equal(domainLabel(''), 'Other');
  assert.equal(rowActor({ actor: 'you' }), 'You');
  assert.equal(rowActor({ actor: 'Dr Example (clinician)' }), 'Dr Example (clinician)');
  assert.equal(rowActor({}), '—');
});

test('pack picker: plain file kinds, no packs-of-packs, honest selection line', () => {
  assert.equal(recordKindLabel('dicom'), 'imaging file');
  assert.equal(recordKindLabel('dicom_frame'), 'image preview made by BALM');
  assert.equal(recordKindLabel('some_new_kind'), 'some new kind');
  assert.equal(recordKindLabel(''), 'file');
  const recs = [{ id: 'a', kind: 'dicom', size: 10 }, { id: 'z', kind: 'proof_pack', size: 99 }, null];
  assert.deepEqual(packableRecords(recs).map((r) => r.id), ['a']);
  assert.deepEqual(packableRecords(null), []);
  assert.equal(selectionLine({ count: 0, bytes: 0 }, true),
    'No files picked yet — the pack would hold only your activity log.');
  assert.equal(selectionLine({ count: 0, bytes: 0 }, false),
    'Pick at least one file, or include your activity log.');
  assert.equal(selectionLine({ count: 1, bytes: 4096 }, true), '1 file selected — 4.0 KB');
  assert.equal(selectionLine({ count: 3, bytes: 2048 }, false), '3 files selected — 2.0 KB');
});

test('listablePacks hides packs that were deleted from the server', () => {
  const packs = [
    { job_id: 'a', status: 'done' },
    { job_id: 'b', status: 'done', available: false },
    { job_id: 'c', status: 'done', available: true },
    { job_id: 'd', status: 'failed' },
    null,
  ];
  assert.deepEqual(listablePacks(packs, new Set()).map((p) => p.job_id), ['a', 'c', 'd']);
  assert.deepEqual(listablePacks(packs, new Set(['a'])).map((p) => p.job_id), ['c', 'd']);
  assert.deepEqual(listablePacks(packs, ['c', 'd']).map((p) => p.job_id), ['a']);
  assert.deepEqual(listablePacks(null), []);
});


/* ------------------------------------------- the server's name for an action */
test('a row carrying the server\'s label is shown with it; the code is worded only when it has none', () => {
  // the server named it: its words, whatever the code would have read as
  assert.equal(rowLabel({ action: 'labs.view', label: 'Lab results opened' }), 'Lab results opened');
  assert.equal(rowLabel({ action: 'lit.stats', label: 'Size of the medical literature index checked' }),
    'Size of the medical literature index checked');
  assert.equal(rowLabel({ action: 'auth.login_ok', label: 'Signed in to BALM' }), 'Signed in to BALM',
    'the server\'s name wins over the page\'s own phrase');
  assert.equal(actionLabel('labs.view', '  Lab results opened  '), 'Lab results opened');
  // no label on the row: worded here
  assert.equal(rowLabel({ action: 'auth.login_ok' }), 'Signed in');
  assert.equal(rowLabel({ action: 'labs.view' }), 'Labs · view');
  assert.equal(rowLabel({ action: 'labs.view', label: '' }), 'Labs · view');
  assert.equal(rowLabel({ action: 'labs.view', label: null }), 'Labs · view');
  assert.equal(rowLabel({ action: 'labs.view', label: 42 }), 'Labs · view');
  // an action the server does not know comes with its stand-in ("Area · verb"):
  // that is not a name, so it is worded here, with the area's plain name
  assert.equal(rowLabel({ action: 'onboard.brand_new', label: 'Onboard · brand new' }),
    'Getting started · brand new');
  assert.equal(rowLabel({ action: 'brandnew.do_thing', label: 'Brandnew · do thing' }),
    'Brandnew · do thing');
  assert.equal(rowLabel({}), 'Unnamed action');
  assert.equal(rowLabel(null), 'Unnamed action');
});

test('no label the server writes for a known action could be taken for its stand-in', async () => {
  const { readFile } = await import('node:fs/promises');
  const src = await readFile(new URL('../../../balm/lanes/account/engine.py', import.meta.url), 'utf8');
  const start = src.indexOf('ACTION_LABELS');
  assert.ok(start > 0);
  const table = src.slice(start, src.indexOf('\n}\n', start));
  const labels = [...table.matchAll(/^\s+"[a-z_.]+":\s*(?:\(\s*)?"([^"]+)"/gm)].map((m) => m[1]);
  assert.ok(labels.length > 200, `read ${labels.length} labels`);
  assert.deepEqual(labels.filter((l) => l.includes(' · ')), []);
});

test('the area filter never shows two areas under one name', () => {
  assert.equal(domainLabel('lit.'), 'Literature team');
  assert.equal(domainLabel('library.'), 'Library');
  assert.equal(domainLabel('onboard.'), 'Getting started');
  const names = Object.values(AREA_LABELS);
  assert.equal(new Set(names).size, names.length);
});
