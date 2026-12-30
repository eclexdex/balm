/* Insights model tests (pure). Run: node --test tests/js/insights/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  AI_BANNER, analyteRow, cooccurTable, consentMessage, degradeMessage,
  explainView, flagView, fmtVal, pointRows, sourceChips, stalenessChip,
  statsRows, flagSentence, fmtDay, usualWords, resultsLabel, COOCCUR_NOTE, INTRO,
} from '../../../static/lanes/insights/model.js';

const err = (code, status, message) => {
  const e = new Error(message || code); e.code = code; e.status = status;
  return e;
};

test('degradeMessage maps the honest states', () => {
  assert.match(degradeMessage(err('ai_unavailable', 503)),
    /chart and numbers are still your own results/);
  assert.match(degradeMessage(err('consent_required', 409, 'ai_processing')),
    /Turn on “Let the built-in AI help read my records” under Account → Consents/);
  assert.match(degradeMessage(err('consent_required', 409, 'store')),
    /Turn on “Keep my records in BALM”/);
  assert.match(degradeMessage(err('not_found', 404)), /no results for this test any more/);
  assert.match(degradeMessage(err('ai_timeout', 503)), /took too long/);          // ERRATA E17
  assert.match(degradeMessage(err('ai_truncated', 503)), /cut off before it finished/);
  assert.doesNotMatch(degradeMessage(err('ai_timeout', 503)), /not available/);
  // QA 2026-11-09: a raw server message, code or status never reaches the page
  const generic = degradeMessage(err('internal', 500, 'boom: KeyError at 0x1'));
  assert.doesNotMatch(generic, /boom|KeyError|500|internal/);
  assert.match(generic, /nothing was changed/);
  assert.match(degradeMessage(err('bad_request', 400, 'need at least 2 results to explain a trend')),
    /needs at least two results/);
  assert.match(degradeMessage(err('bad_request', 400, 'labs source lane is not available')),
    /Labs card is not available/);
  assert.doesNotMatch(degradeMessage(err('bad_request', 400, 'labs source lane is not available')), /lane/);
});

test('analyteRow shapes list rows and badges', () => {
  const r = analyteRow({
    group: 'hgb', name: 'Hemoglobin', unit: 'g/dL', n: 5,
    latest: { date: '2026-09-01', value: 17.896, flag: 'H' },
    open_flags: 1, z: 3.14159,
  });
  assert.equal(r.label, 'Hemoglobin');
  assert.equal(r.latest, '17.9 g/dL');
  assert.match(r.badges[0].text, /1 flag/);
  assert.equal(r.badges[1].text, 'well above your usual');
  assert.equal(r.when, 'Sep 1, 2026');
  assert.equal(r.count, '5 results');
  assert.match(r.aria, /latest 17.9/);
  assert.doesNotMatch(JSON.stringify(r), /"z |z \+/);
  assert.equal(analyteRow({ group: 'k', name: 'K', n: 1, latest: null, open_flags: 0, z: -2.5 }).badges[0].text,
    'well below your usual');
  assert.equal(resultsLabel(1), '1 result');
  assert.equal(usualWords(1.9), '');
  const clean = analyteRow({ group: 'x', name: 'X', unit: '', n: 1,
    latest: null, open_flags: 0, z: null });
  assert.equal(clean.latest, '—');
  assert.deepEqual(clean.badges, []);
});

test('stalenessChip tells the truth per run state', () => {
  assert.equal(stalenessChip(null), null);
  assert.equal(stalenessChip({ latest_run: null, stale: false }), null);
  assert.deepEqual(stalenessChip({ latest_run: { id: 'r' }, stale: true }),
    { text: 'Your records changed since the last analysis. Run it again.', tone: 'hold' });
  assert.deepEqual(stalenessChip({ latest_run: { id: 'r' }, stale: false }),
    { text: 'Up to date', tone: 'pass' });
});

test('sourceChips mark missing lanes', () => {
  const chips = sourceChips({ sources: {
    labs: { available: true, facts: 3 },
    meds: { available: false, meds: 0 },
    records: { available: true, problems: 1 } } });
  assert.equal(chips.length, 3);
  assert.equal(chips[0].text, 'Labs');
  assert.equal(chips[1].text, 'Medications is not available on this server');
  assert.equal(chips[1].tone, 'hold');
  assert.equal(chips[2].text, 'Records');
});

test('flagView renders evidence chips per kind', () => {
  const v = flagView({ id: 'f1', kind: 'sigma', group: 'hgb',
    name: 'Hemoglobin', message: 'moved up', opened_at: '2026-09-01',
    state: 'open', evidence: { z: 3.2, direction: 'up', baseline_n: 4 } });
  assert.equal(v.title, 'Hemoglobin: far from your usual');
  assert.deepEqual(v.chips, [], 'no z / n= shorthand chips');
  assert.equal(v.opened, 'Sep 1, 2026');
  assert.equal(v.stateLabel, 'To look at');
  assert.equal(v.detail, 'moved up', 'without stored numbers the stored message is the fallback');
  const rp = flagView({ id: 'f2', kind: 'range_persist', group: 'hgb',
    name: 'Hemoglobin', message: 'stayed out', state: 'open',
    evidence: { direction: 'H', consecutive: 2 } });
  assert.equal(rp.title, 'Hemoglobin: outside the reference range several times in a row');
  assert.equal(rp.detail, 'Your last 2 Hemoglobin results were all above the reference range.');
});

test('a flag reads as a sentence built from the stored numbers, with no σ / z= / n= shorthand', () => {
  const sigma = { kind: 'sigma', name: 'Hemoglobin',
    message: 'Hemoglobin moved up more than 2σ from your own history (z=+10.6, n=4).',
    evidence: { value: 17.9, unit: 'g/dL', date: '2026-09-01', direction: 'up', z: 10.55,
      baseline_mean: 13.675, baseline_sd: 0.4, baseline_n: 4 } };
  assert.equal(flagSentence(sigma),
    'Your latest Hemoglobin result, 17.9 g/dL on Sep 1, 2026, is much higher than your usual level of about 13.68 g/dL, '
    + 'worked out from your 4 earlier results.');
  const down = { ...sigma, evidence: { ...sigma.evidence, direction: 'down', value: 9.1 } };
  assert.match(flagSentence(down), /is much lower than your usual level/);
  const persist = { kind: 'range_persist', name: 'LDL cholesterol', message: 'x (H) y',
    evidence: { direction: 'L', consecutive: 3, range_low: 40, range_high: 100, unit: 'mg/dL' } };
  assert.equal(flagSentence(persist),
    'Your last 3 LDL cholesterol results were all below the reference range (40 to 100 mg/dL).');
  for (const f of [sigma, down, persist]) assert.doesNotMatch(flagSentence(f), /σ|z=|n=|\(H\)/);
  assert.equal(flagSentence({ kind: 'other', message: 'kept' }), 'kept');
  assert.equal(fmtDay('2026-02-01'), 'Feb 1, 2026');
  assert.equal(fmtDay(''), '');
  assert.match(INTRO, /Add results in Labs first, then press Run analysis/);
});

test('pointRows + statsRows keep numbers exact', () => {
  const rows = pointRows([{ date: '2026-01-01', value: 13.5, unit: 'g/dL',
                            flag: null },
                          { date: '2026-02-01', value: 17.896, unit: 'g/dL',
                            flag: 'H' }]);
  assert.equal(rows[1].value, '17.9');
  assert.equal(rows[0].flag, '');
  const stats = statsRows({ n: 2,
    latest: { date: '2026-02-01', value: 17.896 },
    range: [13, 17], baseline_mean: 13.516666, baseline_sd: 0.058,
    z: 74.8 }, 'g/dL');
  const labels = stats.map((r) => r[0]);
  assert.deepEqual(labels, ['Results on file', 'Latest', 'Reference range (from the lab)',
    'Your usual level (average of earlier results)', 'How much it usually varies',
    'Latest compared with your usual']);
  assert.match(stats[1][1], /17.9 g\/dL \(Feb 1, 2026\)/);
  assert.equal(stats[3][1], '13.52 g/dL');
  assert.equal(stats[4][1], '± 0.06 g/dL');
  assert.equal(stats[5][1], 'well above your usual');
  assert.equal(rows[1].date, 'Feb 1, 2026');
  assert.doesNotMatch(labels.join(' '), /SD|baseline| z /);
});

test('cooccurTable builds the med x problem table', () => {
  const t = cooccurTable({ rows: [{ med: 'MedA', active: true,
    med_from: '2026-01-01', med_to: null, problem: 'P1',
    problem_date: '2026-02-01', problem_status: 'active' }], note: 'n' });
  assert.deepEqual(t.head, ['Medication', 'Taken', 'Condition',
    'Condition recorded', 'Condition now']);
  assert.equal(t.rows[0][1], 'Jan 1, 2026 to now');
  assert.equal(t.rows[0][3], 'Feb 1, 2026');
  assert.equal(t.note, COOCCUR_NOTE);
  assert.match(t.note, /does not mean the medication caused the condition/);
  const empty = cooccurTable(null);
  assert.equal(empty.head.length, 5); // header is constant scaffolding
  assert.deepEqual(empty.rows, []);
  assert.equal(empty.note, COOCCUR_NOTE);
});

test('explainView always carries the visible banner', () => {
  const v = explainView({ id: 'x1', model: 'chat-model',
    created: '2026-11-07T08:00:00+00:00', text: 'note',
    n_points: 5 });
  assert.equal(v.banner, AI_BANNER);
  assert.equal(v.created, 'Nov 7, 2026');
  assert.equal(explainView({}).banner, AI_BANNER);
});

test('fmtVal is honest about missing values', () => {
  assert.equal(fmtVal(null), '—');
  assert.equal(fmtVal(13.004), '13');
  assert.equal(fmtVal('abc'), 'abc');
});
