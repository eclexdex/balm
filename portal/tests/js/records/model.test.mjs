/* Records model tests. Run: node --test tests/js/records/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  CODE_SYSTEMS, CODE_SYSTEM_LABEL, KIND_HINT, KIND_LABEL, KIND_ONE, KINDS,
  STATUSES, byEffective, byteSize, codeChip, countChips, counts,
  degradeMessage, docKindLabel, editPayload, filterItems, formPayload,
  fhirReportLine, isConsentBlock, localDay, noteOf, ocrLine, provenanceLine,
  statusLabel, statusTone, uploadErrorText, validateForm, valueLines,
  valueWithNote,
} from '../../../static/lanes/records/model.js';

const ITEMS = [
  { id: 'a', kind: 'problem', code: '195967001', code_system: 'snomed',
    display: 'Asthma (synthetic)', status: 'active',
    effective_dt: '2024-03-01', created: '2026-11-01T12:00:00Z',
    value: { severity: 'mild' }, source: 'manual',
    provenance: { source: 'manual', received_at: '2026-11-01T12:00:00Z',
      entered_by: 'Test member', document_id: null } },
  { id: 'b', kind: 'allergy', code: '419263009', code_system: 'snomed',
    display: 'Peanut allergy (synthetic)', status: 'inactive',
    effective_dt: '2019-07-11', created: '2026-11-02T10:00:00Z',
    value: null, source: 'fhir_import',
    provenance: { source: 'fhir_import',
      received_at: '2026-11-02T10:00:00Z', entered_by: 'Test member',
      document_id: 'doc1', document: { id: 'doc1', doc_kind: 'fhir',
        filename: 'bundle.json', sha256: 'abcdef0123456789',
        received_at: '2026-11-02T09:00:00Z' } } },
  { id: 'c', kind: 'immunization', code: '208', code_system: 'cvx',
    display: 'Synthetic vaccine', status: 'completed',
    effective_dt: null, created: '2026-11-03T10:00:00Z',
    value: { lot: 'SYN-001' }, source: 'manual',
    provenance: { source: 'manual', received_at: '2026-11-03T10:00:00Z',
      entered_by: 'Test member', document_id: 'gone' } },
];

test('KINDS and STATUSES vocabularies are complete', () => {
  assert.deepEqual(KINDS, ['problem', 'allergy', 'medication',
    'immunization', 'procedure']);
  for (const k of KINDS) {
    assert.ok(STATUSES[k].length >= 3, k);
    assert.ok(new Set(STATUSES[k]).size === STATUSES[k].length, k);
  }
});

test('statusTone maps clinical states to kit tones', () => {
  assert.equal(statusTone('active'), 'run');
  assert.equal(statusTone('in-progress'), 'run');
  assert.equal(statusTone('resolved'), 'pass');
  assert.equal(statusTone('completed'), 'pass');
  assert.equal(statusTone('stopped'), 'hold');
  assert.equal(statusTone('entered-in-error'), 'fail');
  assert.equal(statusTone('mystery'), 'hold');
});

test('every kind, status and coding system has a plain-word label', () => {
  for (const k of KINDS) {
    assert.ok(KIND_LABEL[k] && KIND_ONE[k], k);
    assert.ok(KIND_HINT[k].example && KIND_HINT[k].date && KIND_HINT[k].word, k);
    for (const s of STATUSES[k]) {
      const label = statusLabel(s);
      assert.match(label, /^[A-Z][a-z ]+$/, `${s} -> ${label}`);
    }
  }
  // "Allergie 0" came from chopping the plural; singular names are their own
  assert.equal(KIND_ONE.allergy, 'Allergy');
  assert.equal(KIND_LABEL.allergy, 'Allergies');
  assert.equal(statusLabel('entered-in-error'), 'Entered by mistake');
  assert.equal(statusLabel('some-new-state'), 'some new state');
  for (const s of CODE_SYSTEMS) assert.ok(CODE_SYSTEM_LABEL[s], s);
  assert.equal(CODE_SYSTEMS[0], 'none', 'the first option is "no code"');
});

test('codeChip prefixes the system and is empty without a code', () => {
  assert.equal(codeChip(ITEMS[0]), 'SNOMED 195967001');
  assert.equal(codeChip(ITEMS[2]), 'CVX 208');
  assert.equal(codeChip({ code: '', code_system: 'none' }), '');
  assert.equal(codeChip(null), '');
});

test('localDay keeps date-only values and reads timestamps on the local clock', () => {
  assert.equal(localDay('2024-03-01'), '2024-03-01');
  assert.equal(localDay(''), '');
  assert.equal(localDay(null), '');
  const d = new Date(2026, 10, 9, 23, 30); // 23:30 local on Nov 9
  assert.equal(localDay(d.toISOString()), '2026-11-09',
    'a late-evening save is not shown as tomorrow');
});

test('provenanceLine says where an item came from in plain words', () => {
  const a = provenanceLine(ITEMS[0]);
  assert.match(a, /^Added by hand on 2026-11-01 by Test member$/);
  assert.ok(!/sha256|received|manual/.test(a), a);

  const b = provenanceLine(ITEMS[1], (d) => `<${d}>`);
  assert.match(b, /^Imported from bundle\.json on <2026-11-0[12]> by Test member$/);
  assert.ok(!/sha256|FHIR/.test(b), b);

  const c = provenanceLine(ITEMS[2]);
  assert.match(c, /its document was deleted/, 'dangling document link is honest');
  assert.equal(provenanceLine({}), 'Added');
});

test('countChips: nothing for an empty account, else only what exists', () => {
  assert.deepEqual(countChips([], 0), []);
  assert.deepEqual(countChips(ITEMS, 1),
    ['3 items', 'Conditions 1', 'Allergies 1', 'Vaccines 1', '1 document']);
  assert.deepEqual(countChips([ITEMS[0]], 2),
    ['1 item', 'Conditions 1', '2 documents']);
  assert.deepEqual(countChips([], 1), ['0 items', '1 document']);
});

test('valueLines / noteOf / valueWithNote handle the stored detail', () => {
  assert.deepEqual(valueLines({ severity: 'mild', note: 'worse in spring',
    body_site: 'left knee', empty: '', nested: { a: 1 } }),
  [['Severity', 'mild'], ['Note', 'worse in spring'],
    ['Body site', 'left knee'], ['Nested', '{"a":1}']]);
  assert.deepEqual(valueLines(null), []);
  assert.deepEqual(valueLines('x'), []);
  assert.equal(noteOf({ note: 'hi' }), 'hi');
  assert.equal(noteOf({ severity: 'mild' }), '');
  assert.equal(noteOf(null), '');
  assert.deepEqual(valueWithNote({ severity: 'mild' }, ' new '),
    { severity: 'mild', note: 'new' });
  assert.deepEqual(valueWithNote({ severity: 'mild', note: 'old' }, ''),
    { severity: 'mild' });
  assert.equal(valueWithNote({ note: 'old' }, ''), null);
  assert.equal(valueWithNote(null, ''), null);
});

test('counts sums by kind', () => {
  const c = counts(ITEMS);
  assert.equal(c.total, 3);
  assert.equal(c.problem, 1);
  assert.equal(c.allergy, 1);
  assert.equal(c.medication, 0);
  assert.deepEqual(counts([]), {
    total: 0, problem: 0, allergy: 0, medication: 0, immunization: 0,
    procedure: 0,
  });
  assert.deepEqual(counts(undefined).total, 0);
});

test('filterItems by kind and search over display/code/value', () => {
  assert.equal(filterItems(ITEMS, { kind: 'problem' }).length, 1);
  assert.equal(filterItems(ITEMS, { kind: '' }).length, 3);
  assert.equal(filterItems(ITEMS, { q: 'peanut' }).length, 1);
  assert.equal(filterItems(ITEMS, { q: 'SYN-001' }).length, 1);
  assert.equal(filterItems(ITEMS, { q: '195967001' }).length, 1);
  assert.equal(filterItems(ITEMS, { q: '  ASTHMA  ' }).length, 1);
  assert.equal(filterItems(ITEMS, { q: 'nope' }).length, 0);
});

test('byEffective sorts newest-first, nulls fall back to created', () => {
  // c has no effective date: its created 2026-11-03 outranks both dates
  const ids = byEffective(ITEMS).map((i) => i.id);
  assert.deepEqual(ids, ['c', 'a', 'b']);
  assert.deepEqual(byEffective([]), []);
});

test('byteSize formats', () => {
  assert.equal(byteSize(512), '512 B');
  assert.equal(byteSize(2048), '2.0 kB');
  assert.equal(byteSize(5 * 1024 * 1024), '5.0 MB');
  assert.equal(byteSize(NaN), '—');
});

test('a plain item with no code validates (the first-save bug)', () => {
  // exactly what the add form holds after typing only a name
  const fresh = { kind: 'problem', code_system: 'none', code: '',
    display: 'Seasonal allergies', status: 'active', effective_dt: '',
    notes: '', document_id: '' };
  assert.deepEqual(validateForm(fresh), { ok: true, errors: [] });
  const p = formPayload(fresh);
  assert.equal(p.code_system, 'none');
  assert.equal(p.code, '');
  assert.equal(p.effective_dt, null);
  assert.ok(!('value' in p) && !('document_id' in p));
});

test('validateForm speaks in sentences, never field names', () => {
  const base = { kind: 'problem', code_system: 'none', code: '',
    display: 'Asthma', status: 'active', effective_dt: '', notes: '' };
  const msg = (f) => validateForm({ ...base, ...f }).errors.join(' ');
  assert.equal(msg({ display: ' ' }), 'Please enter a name.');
  assert.match(msg({ code: '195967001' }), /Choose which coding system/);
  assert.match(msg({ code_system: 'snomed' }), /Enter the SNOMED CT code/);
  assert.match(msg({ code_system: 'snomed', code: '12ab' }),
    /does not look like a SNOMED CT code \(6 to 18 digits\)/);
  assert.equal(validateForm({ ...base, code_system: 'loinc',
    code: '2345-7' }).ok, true);
  assert.match(msg({ notes: 'x'.repeat(2001) }), /note is too long/);
  for (const text of [msg({ display: '' }), msg({ code: '1' }),
    msg({ code_system: 'cvx' })]) {
    assert.ok(!/display|code_system|snomed\b|JSON|required for/.test(text), text);
  }
});

test('validateForm mirrors server rules', () => {
  const base = { kind: 'problem', code_system: 'snomed', code: '195967001',
    display: 'Asthma', status: 'active', effective_dt: '2024-03-01',
    value: '' };
  assert.deepEqual(validateForm(base), { ok: true, errors: [] });
  assert.equal(validateForm({ ...base, display: ' ' }).ok, false);
  assert.equal(validateForm({ ...base, code: '' }).ok, false);
  assert.equal(validateForm(
    { ...base, code_system: 'none', code: '' }).ok, true);
  assert.equal(validateForm(
    { ...base, code_system: 'none', code: '718-7' }).ok, false);
  assert.equal(validateForm({ ...base, kind: 'diagnosis' }).ok, false);
  assert.equal(validateForm({ ...base, effective_dt: '03/01/2024' }).ok,
    false);
  assert.equal(validateForm({ ...base, value: '{oops' }).ok, false);
  assert.equal(validateForm({ ...base, value: '{"dose":"10mg"}' }).ok, true);
});

test('formPayload builds the POST body', () => {
  const p = formPayload({ kind: 'problem', code_system: 'snomed',
    code: ' 195967001 ', display: 'Asthma', status: '',
    effective_dt: '2024-03-01', value: '{"severity":"mild"}',
    document_id: 'doc1' });
  assert.equal(p.code, '195967001');
  assert.equal(p.status, 'active'); // kind default
  assert.equal(p.source, 'manual');
  assert.deepEqual(p.value, { severity: 'mild' });
  assert.equal(p.document_id, 'doc1');
});

test('formPayload stores a typed note as the item detail', () => {
  const p = formPayload({ kind: 'allergy', code_system: 'none', code: '',
    display: ' Penicillin ', status: 'active', effective_dt: '',
    notes: ' rash within an hour ' });
  assert.equal(p.display, 'Penicillin');
  assert.deepEqual(p.value, { note: 'rash within an hour' });
});

test('editPayload sends only what changed', () => {
  const item = { id: 'a', kind: 'problem', code: '195967001',
    code_system: 'snomed', display: 'Asthma', status: 'active',
    effective_dt: '2024-03-01T09:30', value: { severity: 'mild' },
    document_id: null };
  const same = { display: 'Asthma', status: 'active', code: '195967001',
    code_system: 'snomed', effective_dt: '2024-03-01', notes: '',
    document_id: '' };
  assert.deepEqual(editPayload(item, same), {},
    'an untouched form changes nothing (the date keeps its precision)');
  assert.deepEqual(editPayload(item, { ...same, display: ' Asthma, mild ',
    notes: 'uses an inhaler', document_id: 'doc2' }),
  { display: 'Asthma, mild', document_id: 'doc2',
    value: { severity: 'mild', note: 'uses an inhaler' } });
  assert.deepEqual(editPayload(item, { ...same, effective_dt: '',
    code_system: 'none', code: '', status: 'resolved' }),
  { status: 'resolved', code: '', code_system: 'none', effective_dt: null });
});

test('B1: skipped error flags are explained separately without double counting', () => {
  const report = { entries: 5, created: 2, skipped: 3, excluded_verification: 2 };
  const line = fhirReportLine(report);
  assert.match(line, /2 entries were skipped because the file marked them as wrong/);
  assert.match(line, /1 entry was skipped/);
  assert.doesNotMatch(line, /3 entries were skipped/);
  const only = fhirReportLine({ entries: 1, skipped: 1, excluded_verification: 1 });
  assert.match(only, /1 entry was skipped because the file marked it as wrong/);
  assert.doesNotMatch(only, /type yet/);
});

test('fhirReportLine summarizes an import honestly, in sentences', () => {
  const line = fhirReportLine({ entries: 10, created: 5, skipped: 4,
    duplicates: 1, patient: { id: 'synth-1', name: 'Test Patient' } });
  assert.match(line, /^Added 5 items to your list \(the file had 10 entries\)\./);
  assert.match(line, /4 entries were skipped/);
  assert.match(line, /1 repeated entry was ignored/);
  assert.match(line, /names the patient as Test Patient\./);
  assert.ok(!/registered|subject|duplicate\b/.test(line), line);
  assert.match(fhirReportLine({ entries: 2, created: 0, skipped: 0,
    duplicates: 2, patient: null }),
  /^Nothing new was added to your list \(the file had 2 entries\)\. 2 repeated entries were ignored\.$/);
  assert.match(fhirReportLine({ entries: 1, created: 1, skipped: 0,
    duplicates: 0, patient: { id: 'synth-1' } }),
  /^Added 1 item to your list \(the file had 1 entry\)\. The file names the patient as synth-1\.$/);
  assert.equal(fhirReportLine(null), '');
});

test('docKindLabel and uploadErrorText use everyday words', () => {
  assert.equal(docKindLabel({ doc_kind: 'pdf' }), 'PDF');
  assert.equal(docKindLabel({ doc_kind: 'image' }), 'Photo');
  assert.equal(docKindLabel({ doc_kind: 'fhir' }), 'Health-record file');
  assert.equal(docKindLabel({}), 'File');
  for (const code of ['not_a_pdf', 'unsupported_type', 'empty_file',
    'too_large', 'whatever', '']) {
    const text = uploadErrorText(code);
    assert.match(text, /^That /, code);
    assert.ok(!text.includes('_'), `${code} leaked: ${text}`);
  }
  // 2026-11-10: any document is taken; what is refused is a disguised file
  assert.match(uploadErrorText('unsupported_type'), /named as a PDF or a picture, but it is something else/);
  for (const [kind, word] of [['text', 'Text'], ['office', 'Document'], ['sheet', 'Spreadsheet'],
    ['web', 'Web page'], ['email', 'E-mail'], ['health', 'Health-record file'], ['archive', 'Archive'],
    ['file', 'File']]) {
    assert.equal(docKindLabel({ doc_kind: kind }), word);
  }
});

test('ocrLine reports where the lab reading of a document stands', () => {
  assert.equal(ocrLine({ ocr_status: 'none' }, null), null);
  assert.equal(ocrLine({}, null), null);
  const doc = { ocr_status: 'requested', ocr_job_id: 'j1' };
  assert.deepEqual(ocrLine(doc, null), { tone: 'run', retry: false,
    text: 'Sent to Labs to read. Open Labs to see the results.' });
  assert.equal(ocrLine(doc, { status: 'running' }).tone, 'run');
  const failed = ocrLine(doc, { status: 'failed', error: 'ValueError' });
  assert.equal(failed.retry, true);
  assert.ok(!failed.text.includes('ValueError'));
  const none = ocrLine(doc, { status: 'done', result: {
    status: 'needs_review', error: 'not_a_lab_report', facts: 0 } });
  assert.match(none.text, /No lab results were found/);
  assert.equal(none.retry, false);
  assert.match(ocrLine(doc, { status: 'done', result: { facts: 12,
    status: 'done' } }).text, /^12 lab results were read .* Check them in Labs\.$/);
  assert.match(ocrLine(doc, { status: 'done', result: { facts: 1 } }).text,
    /^1 lab result was read .* Check it in Labs\.$/);
  assert.match(ocrLine(doc, { status: 'done', result: { facts: 0 } }).text,
    /No lab results were found/);
});

test('error mapping: consent vs auth vs generic', async () => {
  assert.equal(isConsentBlock({ code: 'consent_required' }), true);
  assert.equal(isConsentBlock({ code: 'bad_request' }), false);
  const err = new Error('x');
  err.code = 'consent_required';
  const mod = await import('../../../static/lanes/records/model.js');
  assert.match(mod.degradeMessage(err), /permission to store data.*Consents/s);
  assert.match(mod.degradeMessage({ code: 'auth_required' }), /sign in/);
  assert.match(mod.degradeMessage({}), /cannot be reached/);
  assert.match(mod.degradeMessage({ code: 'network', status: 0 }),
    /cannot be reached/);
});

test('server refusals are restated; raw server text never reaches the page', () => {
  const bad = (message, status = 400) => degradeMessage(
    { code: 'bad_request', status, message });
  assert.match(bad('code is not a valid snomed identifier by shape'),
    /not in the right format/);
  assert.match(bad('snomed code required'), /Fill in both, or clear both/);
  assert.match(bad('display must be 1..512 chars'), /enter a name/);
  assert.match(bad('effective_dt is not a real calendar date'), /real date/);
  assert.match(bad('bundle.entry must be a list'),
    /does not look like a health-record export/);
  assert.match(bad('bundle has > 500 entries'), /too many entries/);
  assert.match(bad('OCR link is for PDF documents'), /Only PDF documents/);
  assert.match(bad('no such record item', 404), /no longer there/);
  assert.match(bad('Traceback: KeyError', 500), /problem on our side/);
  const unknown = bad('KeyError: frobnicate_id');
  assert.match(unknown, /did not work and nothing was changed/);
  for (const text of [unknown, bad('snomed code required'),
    bad('code_system must be one of none, snomed')]) {
    assert.ok(!/KeyError|frobnicate|code_system|snomed/.test(text), text);
  }
});

/* --------------------------------------------- reading documents (2026-11-10) */
import {
  confirmLabel, confirmedLine, entryDetail, entryForm, entryPayload, entryWord,
  foundBy, groupEntries, methodWords, modelLine, noteLabel, pageCaption,
  pageText, readDetail, readLine, readStep, searchLine, stageLine,
  validateEntry,
} from '../../../static/lanes/records/model.js';

test('an entry read from a document says so in its provenance line', () => {
  const item = { source: 'upload', created: '2026-11-04T12:00:00Z', entered_by: 'Test member',
    provenance: { source: 'upload', received_at: '2026-11-04T12:00:00Z', entered_by: 'Test member',
      document_id: 'd1', document: { id: 'd1', filename: 'summary.docx' } } };
  assert.equal(provenanceLine(item), 'Read from summary.docx and confirmed on 2026-11-04 by Test member');
  const orphan = { ...item, provenance: { ...item.provenance, document_id: null, document: undefined } };
  assert.equal(provenanceLine(orphan),
    'Read from a document and confirmed on 2026-11-04 by Test member · its document was deleted');
});

test('how a document was read is said in plain words', () => {
  assert.equal(methodWords(['text']), 'the file’s own text');
  assert.equal(methodWords(['ocr', 'vision']),
    'text recognition on this server (tesseract) and the AI vision model');
  assert.equal(methodWords(['text', 'ocr', 'vision']),
    'the file’s own text, text recognition on this server (tesseract) and the AI vision model');
  assert.equal(methodWords([]), '');
  assert.equal(methodWords(['telepathy']), '');
  assert.equal(readDetail({ read: { status: 'read', methods: ['vision'], pages: 3 } }),
    'Read from the AI vision model · 3 pages');
  assert.equal(readDetail({ read: { status: 'stored_only' } }), '');
});

test('readLine: unread, reading, read, no words, cannot be opened', () => {
  assert.deepEqual(readLine({ doc_kind: 'pdf' }), { text: 'Not read yet.', tone: 'hold', state: 'unread' });
  assert.equal(readLine({ read: { status: 'reading' } }).state, 'reading');
  assert.deepEqual(readLine({ read: { status: 'read', summary: 'This looks like a visit note.' } }),
    { text: 'This looks like a visit note.', tone: 'pass', state: 'read' });
  const empty = readLine({ read: { status: 'no_text', why_not: 'BALM found no words in this file.',
    suggestion: 'Turn on AI processing.' } });
  assert.deepEqual(empty, { text: 'BALM found no words in this file. Turn on AI processing.',
    tone: 'hold', state: 'empty' });
  const stored = readLine({ doc_kind: 'file', read: { status: 'stored_only', summary: 'Kept as a file.' } });
  assert.deepEqual(stored, { text: 'Kept as a file.', tone: 'hold', state: 'stored' });
  // an imported health-record file needs no reading line of its own
  assert.equal(readLine({ doc_kind: 'fhir', import_report: { entries: 1 } }).state, 'read');
  for (const doc of [{}, { read: { status: 'reading' } }, { read: { status: 'stored_only' } }]) {
    assert.ok(!/stored_only|no_text|undefined|null/.test(readLine(doc).text));
  }
});

test('modelLine speaks only when the person should know', () => {
  assert.equal(modelLine(null), '');
  assert.equal(modelLine({ model: { status: 'ok' } }), '');
  assert.equal(modelLine({ model: { status: 'not_asked' } }), '');
  assert.match(modelLine({ model: { status: 'off' } }), /^Only fixed rules read this document\. .*turn on AI processing under Account, then Consents/);
  assert.match(modelLine({ model: { status: 'failed', code: 'ai_timeout' } }), /^The AI model did not answer/);
  assert.match(modelLine({ model: { status: 'unreadable' } }), /answer could not be used/);
  assert.match(modelLine({ model: { status: 'ok', partial: true } }), /read its first part only/);
  for (const st of ['off', 'failed', 'unreadable']) {
    assert.ok(!/ai_|_/.test(modelLine({ model: { status: st, code: 'ai_timeout' } })));
  }
});

test('a file on its way in says where it is', () => {
  assert.equal(stageLine({ stage: 'waiting' }), 'Waiting its turn');
  assert.equal(stageLine({ stage: 'uploading', pct: 40 }), 'Uploading 40%');
  assert.equal(stageLine({ stage: 'stored' }), 'Stored. Getting ready to read it…');
  assert.equal(stageLine({ stage: 'reading', step: 'reading the text' }), 'Reading: reading the text');
  assert.equal(stageLine({ stage: 'reading', step: '' }), 'Reading…');
  assert.match(stageLine({ stage: 'slow' }), /^Still being read\./);
  assert.equal(stageLine({ stage: 'done', line: 'This looks like a bill.' }), 'This looks like a bill.');
  assert.equal(readStep('asking the model (part 2 of 3)'), 'the AI model is looking for entries (part 2 of 3)');
  assert.equal(readStep('working out what it is'), 'working out what it is');
  assert.equal(readStep('some_internal_stage'), '', 'an unknown stage is never shown raw');
});

test('proposed entries: words, buttons and who found them', () => {
  const med = { kind: 'medication', target: 'item', display: 'Metformin 500 mg', item_status: 'active',
    value: { directions: 'twice daily' }, source: 'rule', where: 'the Medications section' };
  assert.equal(entryWord(med), 'Medicine');
  assert.equal(entryWord({ kind: 'imaging_report' }), 'Scan report');
  assert.equal(entryWord({ kind: 'mystery' }), 'Entry');
  assert.deepEqual(['medication', 'visit', 'labs', 'imaging_report'].map((kind) => confirmLabel({ kind })),
    ['Add to my list', 'Add to Visits', 'Send to Labs', 'Link to the scan']);
  assert.equal(foundBy(med), 'Found by a fixed rule in the Medications section.');
  assert.equal(foundBy({ source: 'model' }), 'Suggested by the AI model. Check it against the words above.');
  assert.equal(foundBy({ source: 'file', where: 'the Problems section of the file' }),
    'Read from the Problems section of the file.');
  assert.deepEqual(entryDetail(med), [['Directions', 'twice daily']]);
  assert.deepEqual(entryDetail({ kind: 'allergy', value: { reaction: 'rash' }, code: '7980', code_system: 'rxnorm' }),
    [['Reaction', 'rash'], ['Medical code', 'RxNorm 7980']]);
  assert.deepEqual(entryDetail({ kind: 'visit', value: { facility: 'Clinic', provider: '', reason: 'Cough' } }),
    [['Where', 'Clinic'], ['Reason', 'Cough']]);
  assert.equal(confirmedLine({ kind: 'visit' }, { attached: true }), 'Added to Visits, with this document attached.');
  assert.equal(confirmedLine({ kind: 'visit' }, { attached: false }),
    'Added to Visits. The document could not be attached to it.');
  assert.match(confirmedLine({ kind: 'labs' }), /^Sent to Labs\./);
  assert.equal(confirmedLine(med), 'Added to your list');
});

test('entries are grouped under their document in the order they arrive', () => {
  const a = { id: '1', document_id: 'd1', document: { id: 'd1', filename: 'a.pdf' } };
  const b = { id: '2', document_id: 'd2', document: { id: 'd2', filename: 'b.pdf' } };
  const c = { id: '3', document_id: 'd1', document: { id: 'd1', filename: 'a.pdf' } };
  const groups = groupEntries([a, b, c]);
  assert.deepEqual(groups.map((g) => [g.document.filename, g.entries.map((e) => e.id)]),
    [['a.pdf', ['1', '3']], ['b.pdf', ['2']]]);
  assert.deepEqual(groupEntries(null), []);
});

test('"change it first" sends only what the person changed', () => {
  const med = { kind: 'medication', display: 'Metformin 500 mg', item_status: 'active',
    effective_dt: null, value: { directions: 'twice daily' } };
  const f = entryForm(med);
  assert.deepEqual({ display: f.display, effective_dt: f.effective_dt, status: f.status, note: f.note },
    { display: 'Metformin 500 mg', effective_dt: '', status: 'active', note: 'twice daily' });
  assert.equal(noteLabel(med), 'Directions (optional)');
  assert.equal(noteLabel({ kind: 'allergy' }), 'Reaction (optional)');
  assert.equal(noteLabel({ kind: 'problem' }), 'Note (optional)');
  assert.deepEqual(entryPayload(med, f), {}, 'nothing changed, nothing sent');
  assert.deepEqual(entryPayload(med, { ...f, display: ' Metformin ', status: 'stopped', effective_dt: '2026-03-01',
    note: 'once daily' }), { display: 'Metformin', effective_dt: '2026-03-01', status: 'stopped',
    value: { directions: 'once daily' } });
  assert.deepEqual(validateEntry(med, { ...f, display: '  ' }), { ok: false, errors: ['Please enter a name.'] });
  assert.equal(validateEntry(med, { ...f, effective_dt: '3/4/26' }).ok, false);
  assert.equal(validateEntry(med, f).ok, true);
  const visit = { kind: 'visit', effective_dt: '2026-03-04', value: { facility: 'Clinic', provider: '', reason: 'Cough' } };
  const vf = entryForm(visit);
  assert.deepEqual(entryPayload(visit, { ...vf, provider: 'Dr. A', reason: 'Cough' }), { provider: 'Dr. A' });
  assert.deepEqual(validateEntry(visit, { ...vf, effective_dt: '' }),
    { ok: false, errors: ['Please enter the date of the visit.'] });
});

test('the text is shown a page at a time, with how that page was read', () => {
  const text = 'First page\n\nSecond page';
  const pages = [{ n: 1, method: 'text', start: 0, end: 10 }, { n: 2, method: 'vision', start: 12, end: 23 }];
  assert.deepEqual(pageText(text, pages, 2), { text: 'Second page', method: 'vision', count: 2 });
  assert.deepEqual(pageText(text, pages, 99), { text: 'Second page', method: 'vision', count: 2 });
  assert.deepEqual(pageText(text, pages, 0), { text: 'First page', method: 'text', count: 2 });
  assert.deepEqual(pageText(text, [], 1), { text, method: 'text', count: 1 });
  assert.deepEqual(pageText(null, null, 1), { text: '', method: 'text', count: 1 });
  assert.match(pageCaption('ocr'), /tesseract.*Check it against the original\./);
  assert.match(pageCaption('vision'), /AI vision model.*Check it against the original\./);
  assert.equal(pageCaption('text'), 'This is the file’s own text.');
  assert.equal(pageCaption('none'), 'BALM found no words on this page.');
});

test('search results are counted in a sentence', () => {
  assert.equal(searchLine({ count: 2, documents_read: 3, documents: 3 }, 'metformin'),
    '2 documents hold “metformin”.');
  assert.equal(searchLine({ count: 0, documents_read: 1, documents: 3 }, 'x y'),
    'No document holds “x y”. 2 documents were not searched because they have not been read.');
  assert.equal(searchLine({ count: 0, documents_read: 0, documents: 2 }, 'x'),
    'None of your documents has been read yet, so there is nothing to search.');
});

test('new server refusals are restated', () => {
  const say = (message, status = 400) => degradeMessage({ status, code: 'bad_request', message });
  assert.match(say('this entry was already confirmed'), /already answered/);
  assert.match(say('the Visits card is not available on this server'), /switched off on this server/);
  assert.match(say('this document has no text to send to Labs'), /needs to be read again/);
  assert.match(say('search must be 2..200 characters'), /at least two letters/);
  assert.match(say('visit_date must be YYYY-MM-DD'), /date of the visit/);
  for (const m of ['this entry was already confirmed', 'no such proposal', 'search must be 2..200 characters']) {
    assert.ok(!/proposal|\.\./.test(say(m)), say(m));
  }
});

/* ------------------------------ where a document's text stands (2026-11-10) */
import { canAskModelForPictures, textLine } from '../../../static/lanes/records/model.js';

test('textLine: one state per document, in the server’s plain words', () => {
  assert.equal(textLine({ doc_kind: 'pdf' }), null, 'a document from an older server carries no state');
  assert.equal(textLine({ read_state: 'something_new' }), null);
  const read = textLine({ read_state: 'text_read', text_chars: 5123, read_how: ['text', 'ocr'],
    read_state_words: 'BALM has read the text of this document (5,123 characters, from the file’s own text and text recognition on this server).' });
  assert.deepEqual([read.state, read.label, read.tone], ['text_read', 'Text read', 'pass']);
  assert.match(read.text, /5,123 characters/);
  assert.equal(read.part, '');
  const part = textLine({ read_state: 'text_read', read_in_part: true, read_state_words: 'BALM has read the text of this document.',
    read_in_part_note: 'BALM read part of this document: the first 300 of its 812 pages were read.',
    read_can_do: 'Press "Read this document" to have more of it read.' });
  assert.match(part.part, /first 300 of its 812 pages/);
  assert.match(part.canDo, /Read this document/);
  assert.deepEqual([textLine({ read_state: 'reading' }).label, textLine({ read_state: 'reading' }).tone],
    ['Reading the text', 'run']);
  const none = textLine({ read_state: 'no_text', read_state_words: 'BALM found no text in this file.',
    read_can_do: 'If it is a scan or a photo, press "Read the pictures with the AI model" to let the AI read it.' });
  assert.deepEqual([none.label, none.tone, none.text], ['No text found', 'hold', 'BALM found no text in this file.']);
  assert.match(none.canDo, /AI model/);
  const not = textLine({ read_state: 'could_not_read', read_state_words: 'This PDF is locked with a password, so BALM cannot read it.' });
  assert.deepEqual([not.label, not.tone], ['Could not be read', 'hold']);
  // without the server's words the state still reads as a sentence, never as a code
  for (const code of ['text_read', 'reading', 'no_text', 'could_not_read']) {
    const line = textLine({ read_state: code, text_chars: 12, read_how: ['text'] });
    assert.ok(line.text.length > 20 && !/text_read|no_text|could_not_read|undefined|null/.test(line.text), line.text);
  }
  assert.equal(textLine({ read_state: 'text_read', text_chars: 12, read_how: ['text'] }).text,
    'BALM has read the text of this document (12 characters, from the file’s own text).');
});

test('readLine: with the text read at storing, "not read yet" is no longer said', () => {
  const stored = readLine({ doc_kind: 'pdf', read_state: 'text_read' });
  assert.equal(stored.state, 'unread');
  assert.match(stored.text, /has not looked for entries in this document yet/);
  for (const code of ['reading', 'no_text', 'could_not_read']) {
    assert.deepEqual(readLine({ doc_kind: 'pdf', read_state: code }), { text: '', tone: 'hold', state: 'unread' });
  }
  // a reading the person asked for still says what it understood
  assert.equal(readLine({ read_state: 'text_read', read: { status: 'read', summary: 'A visit note.' } }).text, 'A visit note.');
});

test('canAskModelForPictures: a PDF or a picture with no text, or read by text recognition', () => {
  assert.equal(canAskModelForPictures({ doc_kind: 'pdf', read_state: 'no_text' }), true);
  assert.equal(canAskModelForPictures({ doc_kind: 'image', read_state: 'text_read', read_how: ['ocr'] }), true);
  assert.equal(canAskModelForPictures({ doc_kind: 'pdf', read_state: 'text_read', read_how: ['text'] }), false);
  assert.equal(canAskModelForPictures({ doc_kind: 'office', read_state: 'no_text' }), false);
  assert.equal(canAskModelForPictures({ doc_kind: 'pdf', read: { status: 'no_text' } }), true);
  assert.equal(canAskModelForPictures({ doc_kind: 'pdf', read: { status: 'read', methods: ['text', 'ocr'] } }), true);
  assert.equal(canAskModelForPictures({ doc_kind: 'pdf' }), false);
  assert.equal(canAskModelForPictures(null), false);
});
