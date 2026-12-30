/* Care team model tests (pure functions, no DOM).
 * Run: node --test tests/js/careteam/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  ROLES, SCOPE_CLASSES, classLabel, daysLeftText, daysUntil, degradeMessage,
  filterPeople, allowStatus, allowsByPerson, isIsoDate, localDay, packHint,
  packStatusLabel, packTone, packsByAllow, parseCaseIds, roleLabel,
  scopeLabel, statusLabel, statusTone, summaryChips, today, validateDelivery,
  validateAllow, validatePerson,
} from '../../../static/lanes/careteam/model.js';

/* -------------------------------------------------------------- dates */
test('isIsoDate accepts real dates, rejects shapes and fantasies', () => {
  assert.equal(isIsoDate('2026-11-07'), true);
  assert.equal(isIsoDate('2026-2-1'), false);
  assert.equal(isIsoDate('2026-02-30'), false);  // not a real calendar date
  assert.equal(isIsoDate(''), false);
  assert.equal(isIsoDate(null), false);
});

test('daysUntil is exact UTC day math', () => {
  assert.equal(daysUntil('2026-11-17', '2026-11-07'), 10);
  assert.equal(daysUntil('2026-11-07', '2026-11-07'), 0);
  assert.equal(daysUntil('2026-11-06', '2026-11-07'), -1);
  assert.equal(daysUntil('nope', '2026-11-07'), null);
});

/* ------------------------------------------------------------- scopes */
test('parseCaseIds splits, trims, dedupes and validates', () => {
  const r = parseCaseIds('c-1, c_2  c-1,, c-3 ');
  assert.deepEqual(r, { ok: true, error: null, ids: ['c-1', 'c_2', 'c-3'] });
  assert.equal(parseCaseIds('').ok, false);
  assert.equal(parseCaseIds('bad id!').ok, false);
  const many = parseCaseIds(Array.from({ length: 51 }, (_, i) => `c${i}`).join(' '));
  assert.equal(many.ok, false);
  assert.match(many.error, /50 cases at most/i);
  for (const r2 of [parseCaseIds(''), parseCaseIds('bad id!'), many]) {
    assert.ok(!/\bid\b|ids\b|max 64/.test(r2.error), r2.error);
  }
});

test('today is the calendar day on the person\'s own clock', () => {
  assert.equal(today(new Date(2026, 10, 9, 21, 30)), '2026-11-09');
  assert.match(today(), /^\d{4}-\d{2}-\d{2}$/);
});

test('localDay reads a stored timestamp on the local clock', () => {
  assert.equal(localDay('2026-11-09'), '2026-11-09');
  assert.equal(localDay(''), '');
  const evening = new Date(2026, 10, 9, 20, 15); // 8:15 pm local on Nov 9
  assert.equal(localDay(evening.toISOString()), '2026-11-09',
    'a pack prepared in the evening is not dated tomorrow');
});

test('every role, card and status has a plain label', () => {
  for (const r of ROLES) assert.match(roleLabel(r), /^[A-Z]/, r);
  assert.equal(roleLabel('physician'), 'Doctor');
  assert.equal(roleLabel('mystery'), 'Other');
  for (const c of SCOPE_CLASSES) assert.match(classLabel(c), /^[A-Z]/, c);
  assert.equal(classLabel('labs'), 'Lab results');
  assert.equal(classLabel('genomics'), 'DNA/RNA results');
  assert.equal(statusLabel('active'), 'Active');
  assert.equal(statusLabel('expiring'), 'Ends soon');
  assert.equal(statusLabel('expired'), 'Ended');
  assert.equal(statusLabel('revoked'), 'Withdrawn');
});

test('scopeLabel says what is shared in words, with case titles when known', () => {
  assert.equal(scopeLabel({ kind: 'all' }), 'Everything');
  assert.equal(scopeLabel({ kind: 'class', cls: 'imaging' }), 'All imaging');
  assert.equal(scopeLabel({ kind: 'class', cls: 'labs' }), 'All lab results');
  assert.equal(scopeLabel({ kind: 'class', cls: 'meds' }), 'All medications');
  assert.equal(scopeLabel({ kind: 'class', cls: 'genomics' }), 'All DNA/RNA results');
  assert.equal(scopeLabel({ kind: 'cases', case_ids: ['a'] }), '1 chosen case');
  assert.equal(scopeLabel({ kind: 'cases', case_ids: ['a', 'b'] }), '2 chosen cases');
  const cases = [{ id: 'a', title: 'Knee pain' }, { id: 'b', title: '' }];
  assert.equal(scopeLabel({ kind: 'cases', case_ids: ['a'] }, cases), 'Case: Knee pain');
  assert.equal(scopeLabel({ kind: 'cases', case_ids: ['a', 'b'] }, cases),
    'Cases: Knee pain, Untitled case');
  // a case that is gone: fall back to the count, never show its id
  assert.equal(scopeLabel({ kind: 'cases', case_ids: ['a', 'zz9'] }, cases), '2 chosen cases');
  assert.equal(scopeLabel(null), 'Not recorded');
});

/* ------------------------------------------------------- allow states */
test('allowStatus windows match the server 30-day rule', () => {
  const now = '2026-11-07';
  assert.equal(allowStatus({ expires_on: '2027-06-01', revoked: false }, now), 'active');
  assert.equal(allowStatus({ expires_on: '2026-12-07', revoked: false }, now), 'expiring');
  assert.equal(allowStatus({ expires_on: '2026-11-07', revoked: false }, now), 'expiring');
  assert.equal(allowStatus({ expires_on: '2026-11-06', revoked: false }, now), 'expired');
  assert.equal(allowStatus({ expires_on: '2027-06-01', revoked: true }, now), 'revoked');
});

test('statusTone and daysLeftText are ledger-honest', () => {
  assert.equal(statusTone('active'), 'pass');
  assert.equal(statusTone('expiring'), 'hold');
  assert.equal(statusTone('revoked'), 'fail');
  const now = '2026-11-07';
  assert.match(daysLeftText({ expires_on: '2026-11-08', revoked: false }, now), /1 day left/);
  assert.match(daysLeftText({ expires_on: '2026-11-07', revoked: false }, now), /today/);
  assert.match(daysLeftText({ expires_on: '2026-11-05', revoked: false }, now), /^Ended 2 days ago$/);
  assert.match(daysLeftText({ revoked: true, revoked_at: '2026-11-01T10:00:00+00:00', expires_on: '2027-01-01' }, now), /^Withdrawn on 2026-11-01$/);
});

test('packTone + packHint stay honest in every pack state', () => {
  assert.equal(packTone({ delivered_at: '2026-11-01', status: 'pending' }), 'pass');
  assert.equal(packTone({ status: 'ready' }), 'run');
  assert.equal(packTone({ status: 'pending', job_id: 'j1' }), 'hold');
  assert.equal(packTone({ status: 'failed' }), 'fail');
  assert.match(packHint({ status: 'pending', job_id: null }),
    /cannot put this pack together automatically yet.*give it to them yourself/);
  assert.match(packHint({ status: 'pending', job_id: 'j1' }), /Being put together/);
  assert.match(packHint({ status: 'ready' }), /Give it to them yourself/);
  for (const pk of [{ status: 'pending', job_id: null }, { status: 'pending', job_id: 'j1' },
    { status: 'ready' }, { status: 'failed' }, { status: 'ready', delivered_at: '2026-11-01' }]) {
    assert.ok(!/proof lane|pending|ledger|evidence/i.test(packHint(pk)), packHint(pk));
    assert.match(packStatusLabel(pk), /^[A-Z]/);
  }
  assert.equal(packStatusLabel({ status: 'pending', job_id: null }), 'Needs you');
  assert.equal(packStatusLabel({ status: 'pending', job_id: 'j1' }), 'Being prepared');
  assert.equal(packStatusLabel({ status: 'ready' }), 'Ready');
  assert.equal(packStatusLabel({ status: 'ready', delivered_at: '2026-11-01' }), 'Handed over');
  assert.match(packHint({ status: 'ready',
    download_href: '/x?download=1' }), /link works once/);
  assert.match(packHint({ status: 'failed' }), /again/);
  assert.match(packHint({ status: 'ready', delivered_at: '2026-11-01' }), /recorded/);
});

/* ------------------------------------------------------------ listing */
const PEOPLE = [
  { id: 'p1', name: 'Dr. Ada Fake', role: 'physician', org: 'Alpha Clinic', notes: 'fax' },
  { id: 'p2', name: 'Ruth Pharm', role: 'pharmacy', org: 'Beta Chem', notes: '' },
  { id: 'p3', name: 'Sam Sib', role: 'family', org: '', notes: 'brother' },
];

test('filterPeople by needle and role', () => {
  assert.equal(filterPeople(PEOPLE, {}).length, 3);
  assert.equal(filterPeople(PEOPLE, { q: 'beta' }).length, 1);
  assert.equal(filterPeople(PEOPLE, { q: 'BROTHER' }).length, 1);
  assert.equal(filterPeople(PEOPLE, { role: 'pharmacy' }).length, 1);
  assert.equal(filterPeople(PEOPLE, { q: 'zzz' }).length, 0);
});

test('allowsByPerson / packsByAllow group without losing rows', () => {
  const allows = [
    { id: 'g1', person_id: 'p1' }, { id: 'g2', person_id: 'p1' },
    { id: 'g3', person_id: 'p2' },
  ];
  const by = allowsByPerson(allows);
  assert.equal(by.get('p1').length, 2);
  assert.equal(by.get('p2').length, 1);
  assert.equal(by.has('p3'), false);
  const packs = [{ id: 'k1', allow_id: 'g1' }, { id: 'k2', allow_id: 'g1' }];
  assert.equal(packsByAllow(packs).get('g1').length, 2);
  assert.equal(packsByAllow([]).size, 0);
});

test('summaryChips: people + expiring are the headline', () => {
  const chips = summaryChips({
    people: 3, allows_active: 2, allows_expiring: 1,
    packs_pending: 1, packs_ready: 1, packs_delivered: 2,
  });
  assert.deepEqual(chips[0], { label: 'People', value: '3' });
  const labels = chips.map((c) => c.label);
  assert.ok(labels.includes('Sharing allowed'));
  assert.ok(labels.includes('Ending within 30 days'));
  assert.ok(labels.includes('Packs to hand over'));
  assert.equal(chips.find((c) => c.label === 'Ending within 30 days').tone, 'hold');
  assert.deepEqual(summaryChips(null), []);
  assert.deepEqual(summaryChips({ people: 0 }), [], 'no row of zeros for an empty team');
});

/* --------------------------------------------------------- validation */
test('validatePerson mirrors the server rules', () => {
  const bad = validatePerson({ name: '', role: 'wizard' });
  assert.equal(bad.ok, false);
  assert.ok(bad.errors.name);
  assert.ok(bad.errors.role);
  const ok = validatePerson({ name: ' Dr. Ada Fake ', role: 'physician', org: 'Alpha', notes: ' x ' });
  assert.equal(ok.ok, true);
  assert.deepEqual(ok.payload, { name: 'Dr. Ada Fake', role: 'physician', org: 'Alpha', notes: 'x' });
  assert.equal(validatePerson({ name: 'x'.repeat(201), role: 'other' }).ok, false);
});

test('validateAllow builds all three scope payloads', () => {
  const all = validateAllow({ scope_kind: 'all', expires_on: '2027-06-01' });
  assert.equal(all.ok, true);
  assert.deepEqual(all.payload.scope, { kind: 'all' });
  assert.match(all.payload.allowed_on, /^\d{4}-\d{2}-\d{2}$/);  // default today

  const cls = validateAllow({ scope_kind: 'class', scope_cls: 'labs', expires_on: '2027-06-01' });
  assert.deepEqual(cls.payload.scope, { kind: 'class', cls: 'labs' });

  const cases = validateAllow({
    scope_kind: 'cases', scope_cases: 'c-1, c-1 c_2',
    allowed_on: '2026-11-01', expires_on: '2027-06-01', note: 'knee',
  });
  assert.equal(cases.ok, true);
  assert.deepEqual(cases.payload.scope.case_ids, ['c-1', 'c_2']);
});

test('validateAllow rejects bad classes, ids and date order', () => {
  assert.ok(validateAllow({ scope_kind: 'class', scope_cls: 'banking', expires_on: '2027-06-01' }).errors.scope);
  assert.ok(validateAllow({ scope_kind: 'cases', scope_cases: 'nope!', expires_on: '2027-06-01' }).errors.scope);
  const order = validateAllow({ scope_kind: 'all', allowed_on: '2026-12-01', expires_on: '2026-11-01' });
  assert.match(order.errors.expires_on, /before the start date/);
  const missing = validateAllow({ scope_kind: 'all' });
  assert.match(missing.errors.expires_on, /Choose the date sharing should end/);
  assert.equal(validateAllow({ scope_kind: 'all', expires_on: '2027-06-01', note: 'n'.repeat(501) }).ok, false);
});

test('validateDelivery: the note is the ledger record', () => {
  const bad = validateDelivery('   ', '');
  assert.equal(bad.ok, false);
  assert.match(bad.errors.note, /short note about how you handed it over/);
  const ok = validateDelivery('handed at visit', 'in person');
  assert.deepEqual(ok.payload, { note: 'handed at visit', method: 'in person' });
  assert.equal(validateDelivery('n'.repeat(501), '').ok, false);
  assert.equal(validateDelivery('ok', 'm'.repeat(65)).ok, false);
});

/* ------------------------------------------------------------ errors */
test('consent + degrade messages are specific', () => {
  const shareErr = Object.assign(new Error('x'), { code: 'consent_required', message: 'share_clinician' });
  assert.match(degradeMessage(shareErr), /share with clinicians/);
  const storeErr = Object.assign(new Error('x'), { code: 'consent_required', message: 'store' });
  assert.match(degradeMessage(storeErr), /permission to store data/);
  assert.match(degradeMessage(new Error('boom')), /cannot be reached right now/);
});

test('degradeMessage: a refusal says what to do; only an outage is an outage', () => {
  const bad = (message, status = 400) => degradeMessage(
    { code: 'bad_request', status, message });
  assert.match(bad('person still has 2 allow row(s) — the sharing ledger must stay; revoke instead of deleting history'),
    /cannot be deleted, because BALM keeps the history.*withdraw/);
  assert.match(bad('expires_on can only be extended, not shortened'),
    /can only be moved later/);
  assert.match(bad('allow is already revoked'), /already been withdrawn/);
  assert.match(bad('allow is expired — packs can only be prepared for active allows'),
    /only be prepared while sharing is allowed/);
  assert.match(bad('pack is already marked delivered'), /already recorded handing/);
  assert.match(bad('expires_on must be on or after allowed_on'), /before the start date/);
  assert.match(bad('case_ids must have at least one id'), /Choose at least one case/);
  assert.match(bad('scope.kind must be all, class or cases'), /Choose what may be shared/);
  assert.match(bad('no such person', 404), /no longer there/);
  assert.match(bad('boom', 500), /cannot be reached right now/);
  const unknown = bad('KeyError: zzz_internal');
  assert.match(unknown, /did not work and nothing was changed/);
  for (const t of [unknown, bad('allow is already revoked'),
    bad('person still has 2 allow row(s) — the sharing ledger must stay; revoke instead of deleting history'),
    bad('expires_on can only be extended, not shortened')]) {
    assert.ok(!/KeyError|zzz|grant|allow_id|allow row|ledger|expires_on|revoke\b|unavailable/.test(t), t);
  }
});

test('role and class enums match the server', () => {
  assert.deepEqual(ROLES, ['physician', 'specialist', 'pharmacy', 'family', 'other']);
  assert.ok(SCOPE_CLASSES.includes('imaging'));
  assert.ok(SCOPE_CLASSES.includes('case'));
  assert.ok(!SCOPE_CLASSES.includes('banking'));
});
