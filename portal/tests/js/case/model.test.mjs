/* Case model tests (pure helpers). Run: node --test tests/js/case/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';

const M = await import('../../../static/lanes/case/model.js');

test('nine steps are the V4 spine in order', () => {
  assert.equal(M.STEPS.length, 9);
  assert.deepEqual(M.STEPS.map((s) => s.key), [
    'gather', 'plan', 'swarm', 'standardize', 'observe',
    'research', 'infer', 'prepare', 'watch',
  ]);
  for (const s of M.STEPS) {
    assert.ok(s.title && s.short, `step ${s.n} needs copy`);
  }
});

test('deriveCurrentStep finds the frontier, 9 when all done', () => {
  assert.equal(M.deriveCurrentStep([]), 1);
  assert.equal(M.deriveCurrentStep([{ n: 1, state: 'done' }]), 2);
  assert.equal(M.deriveCurrentStep([
    { n: 1, state: 'done' }, { n: 2, state: 'done' }, { n: 3, state: 'todo' },
  ]), 3);
  assert.equal(M.deriveCurrentStep(
    Array.from({ length: 9 }, (_, i) => ({ n: i + 1, state: 'done' }))), 9);
});

test('status labels and tones are honest', () => {
  assert.equal(M.statusLabel('gate'), 'waiting on you');
  assert.equal(M.statusLabel('halted'), 'halted');
  assert.equal(M.statusTone('halted'), 'fail');
  assert.equal(M.statusTone('gate'), 'hold');
  assert.equal(M.statusTone('active'), 'run');
  assert.equal(M.statusTone('closed'), 'pass');
  assert.equal(M.mutable('halted'), false);
  assert.equal(M.mutable('gate'), true);
});

test('halted status line says nothing runs until resumed', () => {
  const line = M.statusLine({ status: 'halted', halt_reason: 'new scan first' });
  assert.match(line, /halted/i);
  assert.match(line, /until you resume/);
  assert.match(line, /new scan first/);
  assert.match(M.statusLine({ status: 'closed' }), /honest record/);
});

test('segment and rail classes match V4 vocabulary', () => {
  const steps = [
    { n: 1, state: 'done' }, { n: 2, state: 'done' },
    { n: 3, state: 'active' }, { n: 4, state: 'needs' },
  ];
  assert.equal(M.segClass(steps, 1), 'done');
  assert.equal(M.segClass(steps, 3), 'cur'); // active AND the frontier: cur wins
  assert.equal(M.segClass(steps, 4), '');    // needs off-frontier: honest blank
  assert.equal(M.segClass(steps, 9), '');
  assert.equal(M.railClass(steps, 1), 'done');
  assert.equal(M.railClass(steps, 3), 'running');
  assert.equal(M.railClass(steps, 4), 'needs');
  assert.equal(M.railClass(steps, 9), '');
});

test('input validators mirror the server', () => {
  assert.equal(M.okTitle('Knee pain'), true);
  assert.equal(M.okTitle('  '), false);
  assert.equal(M.okTitle('x'.repeat(201)), false);
  assert.equal(M.okNote('real note'), true);
  assert.equal(M.okNote(''), false);
  assert.equal(M.okRefId('study-77'), true);
  assert.equal(M.okRefId('has space'), false);
  assert.equal(M.okStepN('5'), true);
  assert.equal(M.okStepN('10'), false);
});

test('parseLines dedupes, caps and reports rejects', () => {
  const r = M.parseLines('first\n\nfirst\nsecond', 2, 500);
  assert.deepEqual(r.lines, ['first', 'second']);
  assert.deepEqual(r.bad, []);
  const capped = M.parseLines('a\nb\nc', 2, 500);
  assert.deepEqual(capped.lines, ['a', 'b']);
  assert.equal(capped.bad.length, 1);
});

test('readingGrade: plain text low, jargon higher', () => {
  const plain = M.readingGrade('The knee hurts when I walk. I rested it for two days.');
  const jargon = M.readingGrade(
    'Chondromalacia patellae necessitates arthroscopic evaluation.');
  assert.ok(plain !== null && plain <= 6, `plain ${plain}`);
  assert.ok(jargon !== null && jargon > plain, `${jargon} > ${plain}`);
  assert.equal(M.readingGrade(''), null);
});

test('previewSheet separates patient-verified, evidenced and downgraded', () => {
  const c = { title: 'Knee pain', condition: 'sprain', status: 'active' };
  const steps = [
    { n: 1, state: 'done' },
    { n: 3, state: 'needs' },
    { n: 5, state: 'done', note: 'Knee is swollen on the inner side.' },
    { n: 7, state: 'done', note: 'No evidence attached to this line.' },
  ];
  const links = [{ step_n: 5, kind: 'imaging', ref_id: 'study-77' }];
  const notes = [
    { id: 'n1', body: 'I can still walk.', on_sheet: true },
    { id: 'n2', body: 'private', on_sheet: false },
  ];
  const p = M.previewSheet(c, steps, links, notes, ['Do I need an X-ray?'], []);
  const conf = p.cited.map((f) => f.confidence);
  assert.ok(conf.includes('patient-verified'));
  assert.ok(conf.includes('records-backed'));
  assert.equal(p.cited.length, 2); // step5 line + the on-sheet note
  assert.equal(p.uncited.length, 1); // step7 line with no links
  assert.equal(p.uncited[0].confidence, 'no-evidence');
  assert.equal(p.counts.sources, 2); // imaging:study-77 + note:n1
  assert.deepEqual(p.questions, ['Do I need an X-ray?']);
  assert.ok(p.missing.some((m) => m.includes('waiting on you')));
  assert.ok(p.missing.every((m) => !m.includes('Step 1'))); // step 1 done
});

test('degradeMessage explains consent and conflict in plain words', () => {
  const consent = M.degradeMessage({ code: 'consent_required', message: 'share_clinician' });
  assert.match(consent, /your OK first/);
  // the switch is named as the Account card shows it, never by its internal id
  assert.match(consent, /Let a clinician see my shared records/);
  assert.doesNotMatch(consent, /share_clinician/);
  assert.match(M.degradeMessage({ code: 'consent_required', message: 'store' }), /Keep my records in BALM/);
  assert.match(M.degradeMessage({ code: 'consent_required', message: 'mystery' }), /the consent this needs/);
  const conflict = M.degradeMessage({ code: 'conflict', message: 'this case is halted' });
  assert.match(conflict, /halted/);
  const down = M.degradeMessage({ code: 'internal' });
  assert.match(down, /could not be reached/);
  assert.match(M.degradeMessage({ code: 'network', status: 0 }), /could not be reached/);
  // a reachable server that says no is never reported as an outage
  const missing = M.degradeMessage({ code: 'not_found', status: 404, message: 'no such blob' });
  assert.match(missing, /could not find/);
  assert.doesNotMatch(missing, /could not be reached|blob/);
  const bad = M.degradeMessage({ code: 'bad_request', status: 400, message: 'ref_id charset is [A-Za-z0-9._:/-], 1..128 chars' });
  assert.match(bad, /not accepted/);
  assert.doesNotMatch(bad, /charset|ref_id|could not be reached/);
  assert.match(M.degradeMessage({ code: 'rate_limited', status: 429 }), /Wait a moment/);
  assert.equal(M.isConsentBlock({ code: 'consent_required' }), true);
});

test('linkKindLabel / stepWhere / citeLabel / sheetFootLine speak plainly', () => {
  assert.equal(M.linkKindLabel('blob'), 'A stored file');
  assert.equal(M.linkKindLabel('imaging'), 'Imaging study');
  assert.equal(M.linkKindLabel('new_kind'), 'new_kind');
  for (const k of M.LINK_KINDS) assert.ok(M.LINK_KIND_LABELS[k], `label for ${k}`);
  assert.deepEqual(M.stepWhere(6), [{ label: 'Library', href: '/app/library' }]);
  assert.deepEqual(M.stepWhere(8), []);
  assert.deepEqual(M.stepWhere(42), []);
  for (let n = 1; n <= 9; n += 1) {
    for (const w of M.stepWhere(n)) assert.match(w.href, /^\/app\/[a-z]+$/);
  }
  assert.equal(M.citeLabel({ confidence: 'patient-verified', refs: ['note:n1'] }), 'from your own note');
  assert.equal(M.citeLabel({ confidence: 'records-backed', refs: ['imaging:a'] }), 'backed by 1 linked record');
  assert.equal(M.citeLabel({ confidence: 'records-backed', refs: ['imaging:a', 'labs:b'] }), 'backed by 2 linked records');
  assert.equal(M.citeLabel({ confidence: 'no-evidence', refs: [] }), 'no linked record yet');
  assert.equal(M.sheetFootLine({ counts: { findings: 1, sources: 1 }, reading_grade: 6.4 }),
    '1 finding · 1 source · reading level: grade 6.4 (estimate)');
  assert.equal(M.sheetFootLine({ counts: { findings: 2, sources: 0 }, reading_grade: null }),
    '2 findings · 0 sources · reading level: not enough text yet');
  assert.equal(M.sheetFootLine(null), '0 findings · 0 sources · reading level: not enough text yet');
});
