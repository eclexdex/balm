/* Trials model tests — pure helpers, no DOM. Run: node --test tests/js/trials/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  INFO_LINE, asOfLine, buildQuery, cardLines, detailValue, degradeMessage,
  emptyKind, exportHref, firstTerms, hasFilters, isConsentBlock, isSavedBy,
  okCaseId, okNct, phaseLabel, resultSummary, statusLabel, statusTone,
  fmtDay, DETAIL_FIELDS, INTRO, EMPTY_TEXT, caseChoices, caseName,
} from '../../../static/lanes/trials/model.js';

test('okNct mirrors the server validator', () => {
  assert.equal(okNct('NCT07749586'), true);
  assert.equal(okNct(' nct07749586 '), true);
  for (const bad of ['NCT1234', 'NCT123456789', 'NCT1234567', '', 'XYZ',
                     null, undefined, 42]) {
    assert.equal(okNct(bad), false, String(bad));
  }
});

test('okCaseId charset guard', () => {
  assert.equal(okCaseId('case-2026.07:pancreas/a'), true);
  assert.equal(okCaseId('C1'), true);
  assert.equal(okCaseId('../etc/passwd'), false);
  assert.equal(okCaseId(''), false);
  assert.equal(okCaseId('x'.repeat(65)), false);
});

test('status tone + labels', () => {
  assert.equal(statusTone('RECRUITING'), 'pass');
  assert.equal(statusTone('ACTIVE_NOT_RECRUITING'), 'run');
  assert.equal(statusTone('TERMINATED'), 'fail');
  assert.equal(statusTone('SOMETHING_NEW'), 'hold');
  assert.equal(statusTone(''), 'hold');
  assert.equal(statusLabel('ACTIVE_NOT_RECRUITING'), 'Active, not recruiting');
  assert.equal(statusLabel('NOT_YET_RECRUITING'), 'Not yet recruiting');
  assert.equal(statusLabel('WEIRD_STATUS'), 'WEIRD_STATUS'); // verbatim
  assert.equal(statusLabel(''), 'Status not listed');
});

test('phase labels', () => {
  assert.equal(phaseLabel('PHASE1'), 'Phase 1');
  assert.equal(phaseLabel('PHASE3'), 'Phase 3');
  assert.equal(phaseLabel('NA'), 'Not phase-based');
  assert.equal(phaseLabel(''), 'Phase not listed');
  assert.equal(phaseLabel(null), 'Phase not listed');
});

test('buildQuery drops empties and clamps limit', () => {
  assert.equal(buildQuery({}), 'limit=20');
  assert.equal(buildQuery({ limit: 500 }), 'limit=100');
  assert.equal(buildQuery({ limit: 0 }), 'limit=20');
  const q = buildQuery({ q: '  breast ', phase: 'PHASE2', status: '',
                         intervention: 'olaparib', condition: '', limit: 20,
                         offset: 40 });
  assert.equal(q, 'q=breast&phase=PHASE2&intervention=olaparib&limit=20&offset=40');
});

test('hasFilters + resultSummary honesty', () => {
  assert.equal(hasFilters({ q: '', phase: '', status: '' }), false);
  assert.equal(hasFilters({ q: ' ', phase: 'PHASE1' }), true);
  assert.equal(resultSummary({ q: 'x' }, 3, 60), '3 of 60 trials match what you chose');
  assert.equal(resultSummary({ q: 'x' }, 1, undefined), '1 trial matches what you chose');
  assert.equal(resultSummary({}, 1, 1), '1 trial listed');
  assert.equal(resultSummary({}, 60, 60), '60 trials listed');
});

test('emptyKind picks the honest empty state', () => {
  assert.equal(emptyKind({ total: 5, catalogCount: 60, error: null }), null);
  assert.equal(emptyKind({ total: 0, catalogCount: 60, error: null }),
               'no-match');
  assert.equal(emptyKind({ total: 0, catalogCount: 0, error: null }),
               'catalog-empty');
  assert.equal(emptyKind({ total: 0, catalogCount: 60, error: { code: 'x' } }),
               'error');
});

test('asOfLine tells the truth about data age', () => {
  assert.equal(asOfLine(null, false), 'The trial list has not been loaded yet.');
  assert.equal(asOfLine('2026-11-07T08:00:00+00:00', false),
               'Trial list last updated Nov 7, 2026.');
  assert.equal(asOfLine('2026-10-01T08:00:00+00:00', true),
               'Trial list last updated Oct 1, 2026. It may be out of date, so check details with the trial team.');
});

test('cardLines + firstTerms derive only from real fields', () => {
  const t = {
    conditions: 'Breast Cancer; ER Positive; Metastatic; Her2-',
    interventions: 'Drug: A; Drug: B; Drug: C; Drug: D',
    sponsor: 'Fabricated Pharma',
    start_date: '2026-01-15', enrollment: 1200, n_va_sites: 1,
  };
  const lines = cardLines(t);
  assert.equal(lines[0].v, 'Breast Cancer; ER Positive; Metastatic +1 more');
  assert.equal(lines[1].v, 'Drug: A; Drug: B; Drug: C +1 more');
  assert.equal(lines[3].v,
               'started Jan 15, 2026 · aims to enrol 1,200 people · 1 VA site');
  assert.deepEqual(lines.map((l) => l.k), ['Conditions', 'Being tested', 'Run by', 'Study']);
  assert.deepEqual(cardLines({}), []);
  assert.equal(firstTerms('A;B', 5), 'A; B');
});

test('detailValue shows Not listed instead of inventing', () => {
  assert.equal(detailValue('primary_outcome', {}), 'Not listed');
  assert.equal(detailValue('enrollment', { enrollment: 1000 }), '1,000');
  assert.equal(detailValue('status', { status: 'RECRUITING' }), 'Recruiting');
  assert.equal(detailValue('phase', { phase: 'NA' }), 'Not phase-based');
  assert.equal(detailValue('study_type', { study_type: 'INTERVENTIONAL' }),
               'interventional');
  assert.equal(detailValue('mesh', { mesh: 'Breast Neoplasms' }),
               'Breast Neoplasms');
});

test('isSavedBy finds by nct', () => {
  const list = [{ id: 'a', nct_id: 'NCT00000001' }];
  assert.equal(isSavedBy(list, 'NCT00000001').id, 'a');
  assert.equal(isSavedBy(list, 'NCT00000002'), null);
  assert.equal(isSavedBy(null, 'NCT00000001'), null);
});

test('degradeMessage + consent block wording', () => {
  assert.match(
    degradeMessage({ code: 'ai_unavailable', status: 503 }),
    /AI summary is not available right now\. The facts listed here still come straight from the registry/);
  assert.match(
    degradeMessage({ code: 'consent_required', message: 'ai_processing' }),
    /Turn on “Let the built-in AI help read my records” under Account → Consents/);
  assert.match(
    degradeMessage({ code: 'consent_required', message: 'store' }),
    /Turn on “Keep my records in BALM”/);
  // QA 2026-11-09: no raw server message, code or status
  assert.equal(degradeMessage(null), 'Something went wrong and nothing was changed. Please try again.');
  const raw = degradeMessage({ code: 'bad_request', status: 400, message: 'case_id charset is [A-Za-z0-9._:/-]' });
  assert.doesNotMatch(raw, /charset|bad_request|400/);
  assert.match(degradeMessage({ status: 404, message: 'NCT00000001' }), /no longer in the list/);
  assert.match(degradeMessage({ status: 503, code: 'ai_timeout' }), /took too long/);          // ERRATA E17
  assert.match(degradeMessage({ status: 503, code: 'ai_truncated' }), /cut off before it finished/);
  assert.equal(isConsentBlock({ code: 'consent_required' }), true);
  assert.equal(isConsentBlock({ status: 409 }), true);
  assert.equal(isConsentBlock({ status: 503 }), false);
});

test('exportHref formats', () => {
  assert.equal(exportHref('json'), '/api/trials/export?format=json');
  assert.equal(exportHref('csv'), '/api/trials/export?format=csv');
});

test('INFO_LINE is the contract voice', () => {
  assert.equal(INFO_LINE, 'Informational only — ask your oncology team');
});


test('dates read as dates; registry month-only dates stay honest', () => {
  assert.equal(fmtDay('2026-07-29'), 'Jul 29, 2026');
  assert.equal(fmtDay('2032-01'), 'Jan 2032');
  assert.equal(fmtDay('Spring 2030'), 'Spring 2030');
  assert.equal(fmtDay(''), '');
  assert.equal(detailValue('completion_date', { completion_date: '2032-03-31' }), 'Mar 31, 2032');
  assert.equal(DETAIL_FIELDS.find(([f]) => f === 'mesh')[1], 'Medical subject terms');
  assert.equal(DETAIL_FIELDS.find(([f]) => f === 'interventions')[1], 'What is being tested');
  assert.match(INTRO, /keep a shortlist/);
  assert.doesNotMatch(EMPTY_TEXT['catalog-empty'].body, /admin|catalog/i);
});

test('cases are attached by name: choices exclude ones already attached; links are named by title', () => {
  const cases = [{ id: 'c-1', title: 'Knee question' }, { id: 'c-2', title: 'Second opinion' },
    { id: 'bad id!', title: 'x' }];
  assert.deepEqual(caseChoices(cases, ['c-1']), [
    { value: '', label: 'Choose a case…' }, { value: 'c-2', label: 'Second opinion' }]);
  assert.equal(caseChoices([], []).length, 1);
  assert.equal(caseName(cases, { case_id: 'c-2', label: 'old label' }), 'Second opinion');
  assert.equal(caseName(cases, { case_id: 'gone', label: '2nd opinion' }), '2nd opinion');
  assert.equal(caseName(cases, { case_id: 'gone', label: '' }), 'A case that is no longer listed');
});
