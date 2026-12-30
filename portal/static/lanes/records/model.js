/* Records lane pure model (no DOM, no fetch) — tested by node --test. */

export const KINDS = ['problem', 'allergy', 'medication', 'immunization',
  'procedure'];

/* Plain-word names a patient would use (the stored kind ids never show). */
export const KIND_LABEL = {
  problem: 'Conditions', allergy: 'Allergies', medication: 'Medications',
  immunization: 'Vaccines', procedure: 'Procedures',
};

export const KIND_ONE = {
  problem: 'Condition', allergy: 'Allergy', medication: 'Medication',
  immunization: 'Vaccine', procedure: 'Procedure',
};

/* What the name box should suggest, and what the date means, per kind. */
export const KIND_HINT = {
  problem: { example: 'e.g. Asthma', date: 'When it started or was diagnosed',
    word: 'Since' },
  allergy: { example: 'e.g. Penicillin', date: 'When you first noticed it',
    word: 'Since' },
  medication: { example: 'e.g. Metformin 500 mg',
    date: 'When you started taking it', word: 'Started' },
  immunization: { example: 'e.g. Flu shot', date: 'When you had it',
    word: 'Given' },
  procedure: { example: 'e.g. Knee surgery', date: 'When it was done',
    word: 'Done' },
};

/* FHIR-ish status vocabularies; mirrors the engine exactly. */
export const STATUSES = {
  problem: ['active', 'recurrence', 'relapse', 'inactive', 'remission',
    'resolved'],
  allergy: ['active', 'inactive', 'resolved'],
  medication: ['active', 'completed', 'not-taken', 'on-hold', 'stopped',
    'unknown'],
  immunization: ['completed', 'entered-in-error', 'not-done'],
  procedure: ['preparation', 'in-progress', 'completed', 'not-done',
    'aborted', 'entered-in-error'],
};

const STATUS_LABEL = {
  active: 'Active', recurrence: 'Came back', relapse: 'Relapse',
  inactive: 'Inactive', remission: 'In remission', resolved: 'Resolved',
  completed: 'Completed', 'not-taken': 'Not taken', 'on-hold': 'On hold',
  stopped: 'Stopped', unknown: 'Not sure', 'entered-in-error':
    'Entered by mistake', 'not-done': 'Not done', preparation: 'Planned',
  'in-progress': 'In progress', aborted: 'Stopped early',
};

export function statusLabel(status) {
  return STATUS_LABEL[status] || String(status || '').replace(/-/g, ' ');
}

export const CODE_SYSTEMS = ['none', 'snomed', 'loinc', 'rxnorm', 'cvx',
  'local'];

export const CODE_SYSTEM_LABEL = {
  none: 'No code', snomed: 'SNOMED CT', loinc: 'LOINC', rxnorm: 'RxNorm',
  cvx: 'CVX (vaccines)', local: 'Other',
};

/* Shapes mirror engine.CODE_SYSTEMS so a mistyped code is caught here, in
 * plain words, before the server refuses it. */
const CODE_SHAPE = {
  snomed: [/^[0-9]{6,18}$/, '6 to 18 digits'],
  loinc: [/^[0-9]{2,5}(-[0-9]{1,4})?$/, 'digits with an optional dash, like 2345-7'],
  rxnorm: [/^[0-9]{1,8}$/, 'up to 8 digits'],
  cvx: [/^[0-9]{1,5}$/, 'up to 5 digits'],
  local: [/^[A-Za-z0-9._-]{1,32}$/, 'up to 32 letters, digits, dots or dashes'],
};

/* Badge tone per clinical status: ongoing = run, settled = pass,
 * halted/error = hold/fail. Never hue-invented; tones come from the kit. */
export function statusTone(status) {
  if (status === 'active' || status === 'recurrence' || status === 'relapse'
    || status === 'in-progress' || status === 'preparation') return 'run';
  if (status === 'resolved' || status === 'completed' || status === 'inactive'
    || status === 'remission') return 'pass';
  if (status === 'entered-in-error') return 'fail';
  return 'hold';
}

/* "SNOMED 195967001" for a coded item; '' when there is no code (an item
 * without a code is normal, so nothing is shown for it). */
export function codeChip(item) {
  if (!item || !item.code) return '';
  const sys = { snomed: 'SNOMED', loinc: 'LOINC', rxnorm: 'RxNorm',
    cvx: 'CVX', local: 'Code' }[item.code_system] || item.code_system;
  return sys + ' ' + item.code;
}

/* A stored timestamp is UTC; people read dates on their own clock. Date-only
 * values pass through untouched (a medical date never shifts). */
export function localDay(iso) {
  const s = String(iso || '').trim();
  if (!s) return '';
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s.slice(0, 10);
  const p = (n) => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

/* Where an item came from, when and who added it — one plain sentence.
 * `fmt` turns a YYYY-MM-DD day into display text (the page passes the kit's
 * date formatter; the default keeps this function pure). */
export function provenanceLine(item, fmt = (d) => d) {
  const p = (item && item.provenance) || {};
  const source = p.source || (item && item.source);
  const who = p.entered_by || (item && item.entered_by) || '';
  const day = localDay(p.received_at || (item && item.created) || '');
  const doc = p.document && (p.document.filename || '');
  let line;
  if (source === 'fhir_import') {
    line = 'Imported' + (doc ? ' from ' + doc : ' from a health-record file');
  } else if (source === 'upload') {
    line = 'Read from ' + (doc || 'a document') + ' and confirmed';
  } else if (source === 'manual') {
    line = 'Added by hand';
  } else {
    line = 'Added';
  }
  if (day) line += ' on ' + fmt(day);
  if (who) line += ' by ' + who;
  if (source === 'upload') {
    if (!doc && p.document_id === null) line += ' · its document was deleted';
  } else if (source !== 'fhir_import') {
    if (doc) line += ' · from the document ' + doc;
    else if (p.document_id && !p.document) line += ' · its document was deleted';
  } else if (p.document_id && !p.document) {
    line += ' · the imported file was deleted';
  }
  return line;
}

export function counts(items) {
  const out = { total: 0 };
  for (const k of KINDS) out[k] = 0;
  for (const it of items || []) {
    out.total += 1;
    if (KINDS.includes(it.kind)) out[it.kind] += 1;
  }
  return out;
}

/* Chips for the count strip: total, each kind that has entries, documents.
 * Nothing at all for an empty account (a row of zeros says nothing). */
export function countChips(items, nDocs) {
  const c = counts(items);
  const docs = Number(nDocs) || 0;
  if (!c.total && !docs) return [];
  const out = [c.total + (c.total === 1 ? ' item' : ' items')];
  for (const k of KINDS) if (c[k]) out.push(KIND_LABEL[k] + ' ' + c[k]);
  out.push(docs + (docs === 1 ? ' document' : ' documents'));
  return out;
}

export function filterItems(items, { kind = '', q = '' } = {}) {
  const needle = (q || '').trim().toLowerCase();
  return (items || []).filter((it) => {
    if (kind && it.kind !== kind) return false;
    if (!needle) return true;
    const hay = [it.display, it.code, JSON.stringify(it.value || {})]
      .join(' ').toLowerCase();
    return hay.includes(needle);
  });
}

export function byEffective(items) {
  return [...(items || [])].sort((a, b) => {
    const ka = a.effective_dt || a.created || '';
    const kb = b.effective_dt || b.created || '';
    if (ka === kb) return (a.id < b.id ? 1 : -1);
    return ka < kb ? 1 : -1; // newest first
  });
}

export function byteSize(n) {
  if (!Number.isFinite(n)) return '—';
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' kB';
  return (n / (1024 * 1024)).toFixed(1) + ' MB';
}

/* The stored detail object as readable lines: {severity:"mild"} ->
 * [["Severity","mild"]]. Nested values are shown as compact text. */
export function valueLines(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return [];
  const names = { note: 'Note', raw_effective_dt: 'Date as written',
    body_site: 'Body site', lot: 'Lot number' };
  const out = [];
  for (const [k, v] of Object.entries(value)) {
    if (v === null || v === undefined || v === '') continue;
    const label = names[k] || (k.charAt(0).toUpperCase() + k.slice(1))
      .replace(/_/g, ' ');
    const text = typeof v === 'object' ? JSON.stringify(v) : String(v);
    out.push([label, text]);
  }
  return out;
}

/* The free-text note inside a stored value ('' when there is none). */
export function noteOf(value) {
  return value && typeof value === 'object' && typeof value.note === 'string'
    ? value.note : '';
}

/* Merge a typed note into the stored detail object, keeping any other
 * detail an import put there. Returns null when nothing is left. */
export function valueWithNote(value, note) {
  const out = {};
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    for (const [k, v] of Object.entries(value)) if (k !== 'note') out[k] = v;
  }
  const text = String(note || '').trim();
  if (text) out.note = text;
  return Object.keys(out).length ? out : null;
}

/* Client-side pre-check of the item form; the server remains the law.
 * Every message is a sentence a patient can act on. */
export function validateForm(f) {
  const errors = [];
  if (!KINDS.includes(f.kind)) errors.push('Choose what kind of item this is.');
  if (!f.display || !f.display.trim()) errors.push('Please enter a name.');
  else if (f.display.trim().length > 512) {
    errors.push('The name is too long (512 characters at most).');
  }
  const code = (f.code || '').trim();
  const sys = f.code_system || 'none';
  if (sys === 'none') {
    if (code) {
      errors.push('Choose which coding system that code belongs to, or '
        + 'clear the code.');
    }
  } else if (!code) {
    errors.push('Enter the ' + (CODE_SYSTEM_LABEL[sys] || sys)
      + ' code, or set the coding system back to “No code”.');
  } else if (CODE_SHAPE[sys] && !CODE_SHAPE[sys][0].test(code)) {
    errors.push('That does not look like a ' + (CODE_SYSTEM_LABEL[sys] || sys)
      + ' code (' + CODE_SHAPE[sys][1] + '). Check it, or clear the code.');
  }
  if (f.effective_dt && !/^\d{4}-\d{2}-\d{2}$/.test(f.effective_dt)) {
    errors.push('Please enter the date as year-month-day.');
  }
  if (f.notes && f.notes.length > 2000) {
    errors.push('The note is too long (2,000 characters at most).');
  }
  if (f.value && f.value.trim()) {
    try { JSON.parse(f.value); } catch {
      errors.push('The extra detail could not be read.');
    }
  }
  return { ok: errors.length === 0, errors };
}

export function formPayload(f) {
  const payload = {
    kind: f.kind, code: (f.code || '').trim(),
    code_system: f.code_system || 'none',
    display: f.display.trim(),
    status: f.status || STATUSES[f.kind][0],
    effective_dt: f.effective_dt || null,
    source: 'manual',
  };
  let value = null;
  if (f.value && f.value.trim()) value = JSON.parse(f.value);
  value = valueWithNote(value, f.notes || noteOf(value));
  if (value) payload.value = value;
  if (f.document_id) payload.document_id = f.document_id;
  return payload;
}

/* Only what changed, for PATCH (an untouched date keeps its precision). */
export function editPayload(item, f) {
  const out = {};
  const display = (f.display || '').trim();
  if (display !== item.display) out.display = display;
  if ((f.status || '') !== item.status) out.status = f.status;
  const code = (f.code || '').trim();
  const sys = f.code_system || 'none';
  if (code !== (item.code || '') || sys !== (item.code_system || 'none')) {
    out.code = code;
    out.code_system = sys;
  }
  const hadDay = String(item.effective_dt || '').slice(0, 10);
  if ((f.effective_dt || '') !== hadDay) out.effective_dt = f.effective_dt || null;
  if ((f.notes || '').trim() !== noteOf(item.value)) {
    out.value = valueWithNote(item.value, f.notes);
  }
  if ((f.document_id || null) !== (item.document_id || null)) {
    out.document_id = f.document_id || null;
  }
  return out;
}

/* What an import did, in one or two plain sentences. */
export function fhirReportLine(report) {
  if (!report) return '';
  const n = Number(report.created) || 0;
  const bits = [n
    ? 'Added ' + n + (n === 1 ? ' item' : ' items') + ' to your list'
    : 'Nothing new was added to your list'];
  bits[0] += ' (the file had ' + report.entries
    + (report.entries === 1 ? ' entry' : ' entries') + ').';
  const excluded = Number(report.excluded_verification) || 0;
  if (excluded) {
    bits.push(excluded === 1
      ? '1 entry was skipped because the file marked it as wrong.'
      : `${excluded} entries were skipped because the file marked them as wrong.`);
  }
  const other = (Number(report.skipped) || 0) - excluded;
  if (other > 0) {
    bits.push(other + (other === 1 ? ' entry was' : ' entries were')
      + ' skipped because BALM could not import ' + (other === 1 ? 'it.' : 'them.'));
  }
  if (report.duplicates) {
    bits.push(report.duplicates + (report.duplicates === 1
      ? ' repeated entry was' : ' repeated entries were') + ' ignored.');
  }
  const pat = report.patient || null;
  const who = pat && (pat.name || pat.id);
  if (who) bits.push('The file names the patient as ' + who + '.');
  return bits.join(' ');
}

/* What kind of file a stored document is, in plain words. */
export function docKindLabel(doc) {
  const k = doc && doc.doc_kind;
  if (k === 'pdf') return 'PDF';
  if (k === 'image') return 'Photo';
  if (k === 'fhir') return 'Health-record file';
  if (k === 'health') return 'Health-record file';
  if (k === 'text') return 'Text';
  if (k === 'office') return 'Document';
  if (k === 'sheet') return 'Spreadsheet';
  if (k === 'web') return 'Web page';
  if (k === 'email') return 'E-mail';
  if (k === 'archive') return 'Archive';
  return 'File';
}

/* Upload refusals arrive as short codes; say what to do instead. */
export function uploadErrorText(code) {
  if (code === 'empty_file') return 'That file is empty.';
  if (code === 'not_a_pdf' || code === 'unsupported_type') {
    return 'That file is named as a PDF or a picture, but it is something '
      + 'else, so it was not stored. Save it under its real type and add it '
      + 'again.';
  }
  if (code === 'too_large') return 'That file is too large to store.';
  return 'That file could not be stored. Please try again.';
}

/* Where the lab-reading of a stored PDF stands. `job` is the Labs job when
 * the page could look it up (null otherwise). -> {text, tone, retry} */
export function ocrLine(doc, job) {
  const st = doc && doc.ocr_status;
  if (!st || st === 'none') return null;
  if (job && job.status === 'failed') {
    return { text: 'Reading lab results from this document did not work. '
      + 'You can try again.', tone: 'fail', retry: true };
  }
  if (job && job.status === 'done') {
    const r = job.result || {};
    if (r.error === 'not_a_lab_report') {
      return { text: 'No lab results were found in this document, so '
        + 'nothing was added to Labs.', tone: 'hold', retry: false };
    }
    if (r.error === 'no_results_read') {
      return { text: 'No results could be read from this document\'s layout, '
        + 'so nothing was added to Labs. Open Labs to read it again.',
        tone: 'hold', retry: false };
    }
    if (r.status === 'needs_review') {
      return { text: 'This document could not be read for lab results. '
        + 'Open Labs to try again.', tone: 'hold', retry: false };
    }
    const n = Number(r.facts) || 0;
    if (!n) {
      return { text: 'No lab results were found in this document.',
        tone: 'hold', retry: false };
    }
    return { text: n + (n === 1 ? ' lab result was' : ' lab results were')
      + ' read from this document. Check ' + (n === 1 ? 'it' : 'them')
      + ' in Labs.', tone: 'pass', retry: false };
  }
  return { text: 'Sent to Labs to read. Open Labs to see the results.',
    tone: 'run', retry: false };
}

export function isConsentBlock(err) {
  return Boolean(err && err.code === 'consent_required');
}

/* Known server refusals, restated; anything else gets one honest generic
 * line (raw server text never reaches the page). */
function plainRefusal(msg) {
  const m = String(msg || '');
  if (/not a valid (\w+) identifier/.test(m)) {
    return 'That code is not in the right format for its coding system. '
      + 'Check it, or clear the code.';
  }
  if (/code required|cannot carry a code|code_system/.test(m)) {
    return 'The code and its coding system do not match. Fill in both, or '
      + 'clear both.';
  }
  if (/display must/.test(m)) return 'Please enter a name (512 characters at most).';
  if (/effective_dt|calendar date/.test(m)) return 'Please enter a real date.';
  if (/status must/.test(m)) return 'That status does not fit this kind of item.';
  if (/value /.test(m)) return 'The note is too long or could not be saved.';
  if (/> \d+ entries/.test(m)) {
    return 'That file has too many entries to import in one go (500 at most).';
  }
  if (/bundle/.test(m)) {
    return 'That file does not look like a health-record export (FHIR). '
      + 'Nothing was imported.';
  }
  if (/no such document/.test(m)) return 'That document is no longer stored.';
  if (/no such proposal/.test(m)) return 'That entry is no longer waiting.';
  if (/already (confirmed|dismissed)/.test(m)) {
    return 'That entry was already answered. Reload the page to see the '
      + 'current list.';
  }
  if (/card is not available/.test(m)) {
    return 'That part of BALM is switched off on this server, so this entry '
      + 'cannot be added there.';
  }
  if (/no text to send|can no longer be linked/.test(m)) {
    return 'This document needs to be read again before that can be done.';
  }
  if (/search must be/.test(m)) return 'Type at least two letters to search.';
  if (/visit_date/.test(m)) return 'Please enter the date of the visit.';
  if (/OCR link/.test(m)) return 'Only PDF documents can be read for lab results.';
  return '';
}

export function degradeMessage(err) {
  // ERRATA E38: the server was taking in other uploads
  if (err && err.code === 'upload_busy') return err.message || 'BALM is taking in other uploads right now. Nothing was saved. Wait a minute and try again.';
  if (isConsentBlock(err) && /ai_processing/.test(String(err.message || ''))) {
    return 'Reading with the AI model needs your permission. Turn on AI '
      + 'processing under Account, then Consents.';
  }
  if (isConsentBlock(err)) {
    return 'Saving records needs your permission to store data. Turn it on '
      + 'under Account, then Consents.';
  }
  if (err && err.code === 'auth_required') return 'Please sign in again.';
  if (err && (err.code === 'network' || !err.status)) {
    return 'Records cannot be reached right now. Check your connection and '
      + 'try again.';
  }
  if (err && err.status === 404) {
    return 'That item is no longer there. Reload the page to see the '
      + 'current list.';
  }
  if (err && err.status >= 500) {
    return 'Records had a problem on our side and nothing was changed. '
      + 'Please try again in a moment.';
  }
  return plainRefusal(err && err.message)
    || 'That did not work and nothing was changed. Please check what you '
      + 'entered and try again.';
}


/* ----------------------------------------------------- reading documents */

/* How a document's text was read, in plain words. */
const METHOD_WORDS = {
  text: 'the file\u2019s own text',
  ocr: 'text recognition on this server (tesseract)',
  vision: 'the AI vision model',
};

export function methodWords(methods) {
  const words = (methods || []).map((m) => METHOD_WORDS[m]).filter(Boolean);
  if (!words.length) return '';
  if (words.length === 1) return words[0];
  return words.slice(0, -1).join(', ') + ' and ' + words[words.length - 1];
}

/* What a model did with a document, when that needs saying. '' when the
 * model read it and nothing went wrong, or was not needed. */
export function modelLine(read) {
  const m = (read && read.model) || null;
  if (!m) return '';
  if (m.status === 'off') {
    return 'Only fixed rules read this document. To let the AI model look '
      + 'for more, turn on AI processing under Account, then Consents, and '
      + 'read it again.';
  }
  if (m.status === 'failed') {
    return 'The AI model did not answer, so only fixed rules read this '
      + 'document. Read it again to try the model once more.';
  }
  if (m.status === 'unreadable') {
    return 'The AI model\u2019s answer could not be used, so only fixed rules '
      + 'read this document. Read it again to try the model once more.';
  }
  if (m.status === 'ok' && m.partial) {
    return 'This document is long: the AI model read its first part only.';
  }
  return '';
}

/* Where the TEXT of a stored document stands. BALM reads the text of every
 * document when it is stored, without any AI; the server says where that
 * stands in `read_state` (text_read | reading | no_text | could_not_read) and
 * in plain words. -> {state, label, tone, text, part, canDo}, or null for a
 * document that carries no state (an older server). */
const TEXT_STATE = {
  text_read: ['Text read', 'pass', 'BALM has read the text of this document.'],
  reading: ['Reading the text', 'run', 'BALM is reading the text of this document.'],
  no_text: ['No text found', 'hold', 'BALM found no text in this file.'],
  could_not_read: ['Could not be read', 'hold', 'BALM could not read this file. It is stored exactly as you gave it.'],
};

export function textLine(doc) {
  const code = doc && doc.read_state;
  if (!TEXT_STATE[code]) return null;
  const [label, tone, fallback] = TEXT_STATE[code];
  let text = String(doc.read_state_words || '');
  if (!text && code === 'text_read') {
    const n = Number(doc.text_chars) || 0;
    const how = methodWords(doc.read_how);
    text = 'BALM has read the text of this document'
      + (n ? ' (' + n.toLocaleString('en-US') + (n === 1 ? ' character' : ' characters')
        + (how ? ', from ' + how : '') + ')' : '') + '.';
  }
  return { state: code, label, tone, text: text || fallback,
    part: doc.read_in_part ? String(doc.read_in_part_note || 'BALM read part of this document, not all of it.') : '',
    canDo: String(doc.read_can_do || '') };
}

/* True when the pictures of a document could be read by the AI model instead:
 * no text was found in a PDF or a picture, or its text came from text
 * recognition on this server. */
export function canAskModelForPictures(doc) {
  if (!doc || (doc.doc_kind !== 'pdf' && doc.doc_kind !== 'image')) return false;
  const r = doc.read;
  if (r && ((r.methods || []).includes('ocr') || r.status === 'no_text')) return true;
  return doc.read_state === 'no_text' || (doc.read_how || []).includes('ocr');
}

/* Where a stored document stands: {text, tone, state}. state is one of
 * unread | reading | read | stored | empty. This is about the "Read" action
 * (looking for entries); where the document's text stands is textLine. */
export function readLine(doc) {
  const r = doc && doc.read;
  if (doc && doc.doc_kind === 'fhir' && doc.import_report && (!r || r.status !== 'read')) {
    return { text: '', tone: 'pass', state: 'read' };
  }
  if (!r || !r.status) {
    if (doc && TEXT_STATE[doc.read_state]) {
      // the text line says where the document stands; this one only says
      // what "Read this document" would add
      return { text: doc.read_state === 'text_read'
        ? 'BALM has not looked for entries in this document yet. \u201cRead this document\u201d does that.'
        : '', tone: 'hold', state: 'unread' };
    }
    return { text: 'Not read yet.', tone: 'hold', state: 'unread' };
  }
  if (r.status === 'reading') {
    return { text: 'BALM is reading this document\u2026', tone: 'run', state: 'reading' };
  }
  if (r.status === 'read') {
    return { text: r.summary || 'This document was read.', tone: 'pass', state: 'read' };
  }
  if (r.status === 'no_text') {
    return { text: [r.why_not, r.suggestion].filter(Boolean).join(' '), tone: 'hold', state: 'empty' };
  }
  return { text: r.summary || [r.why_not, r.suggestion].filter(Boolean).join(' ')
    || 'BALM could not open this file. It is stored exactly as you gave it.',
  tone: 'hold', state: 'stored' };
}

/* "Read from the file's own text · 3 pages" ('' when the document was not read). */
export function readDetail(doc) {
  const r = doc && doc.read;
  if (!r || r.status !== 'read') return '';
  const bits = [];
  const how = methodWords(r.methods);
  if (how) bits.push('Read from ' + how);
  if (Number(r.pages) > 1) bits.push(r.pages + ' pages');
  return bits.join(' \u00b7 ');
}

/* The stage of one file on its way in, as a line under its name. */
export function stageLine(row) {
  const s = row && row.stage;
  if (s === 'waiting') return 'Waiting its turn';
  if (s === 'uploading') {
    return 'Uploading' + (Number.isFinite(row.pct) ? ' ' + row.pct + '%' : '\u2026');
  }
  if (s === 'stored') return 'Stored. Getting ready to read it\u2026';
  if (s === 'reading') {
    return 'Reading' + (row.step ? ': ' + row.step : '\u2026');
  }
  if (s === 'slow') return 'Still being read. You can leave this page; it will be under Documents.';
  return row && row.line ? row.line : '';
}

const READ_STEP = {
  'opening the file': 'opening the file',
  'reading the text': 'reading the text',
  'working out what it is': 'working out what it is',
  'asking the model': 'the AI model is looking for entries',
  saving: 'saving',
};

/* The job's own progress stage, restated ('' for one this page does not know). */
export function readStep(stage) {
  const s = String(stage || '');
  if (READ_STEP[s]) return READ_STEP[s];
  if (s.startsWith('asking the model')) return READ_STEP['asking the model'] + s.slice('asking the model'.length);
  return '';
}

/* ------------------------------------------------------- the confirm queue */

const ENTRY_WORD = {
  problem: 'Condition', allergy: 'Allergy', medication: 'Medicine',
  immunization: 'Vaccine', procedure: 'Procedure', visit: 'Visit',
  labs: 'Lab report', imaging_report: 'Scan report',
};

export function entryWord(p) {
  return ENTRY_WORD[p && p.kind] || 'Entry';
}

/* The button that makes a proposed entry a record. */
export function confirmLabel(p) {
  const k = p && p.kind;
  if (k === 'visit') return 'Add to Visits';
  if (k === 'labs') return 'Send to Labs';
  if (k === 'imaging_report') return 'Link to the scan';
  return 'Add to my list';
}

/* What happened, for the toast after a confirm. */
export function confirmedLine(p, created) {
  const k = p && p.kind;
  if (k === 'visit') {
    return 'Added to Visits' + (created && created.attached === false
      ? '. The document could not be attached to it.' : ', with this document attached.');
  }
  if (k === 'labs') return 'Sent to Labs. Check each value there before it is kept.';
  if (k === 'imaging_report') return 'The report is now a note on that scan in Imaging.';
  return 'Added to your list';
}

/* Who found a proposed entry, in one honest line. */
export function foundBy(p) {
  const where = p && p.where ? p.where : '';
  if (p && p.source === 'model') {
    return 'Suggested by the AI model. Check it against the words above.';
  }
  if (p && p.source === 'file') {
    return 'Read from ' + (where || 'the coded part of the file') + '.';
  }
  return 'Found by a fixed rule in ' + (where || 'the document') + '.';
}

/* The detail a proposed entry carries, as short lines. */
export function entryDetail(p) {
  const out = [];
  const v = (p && p.value) || {};
  if (p && p.kind === 'visit') {
    if (v.facility) out.push(['Where', v.facility]);
    if (v.provider) out.push(['Seen by', v.provider]);
    if (v.reason) out.push(['Reason', v.reason]);
    return out;
  }
  if (v.directions) out.push(['Directions', v.directions]);
  if (v.reaction) out.push(['Reaction', v.reaction]);
  if (v.note) out.push(['Note', v.note]);
  if (p && p.code) out.push(['Medical code', codeChip(p)]);
  return out;
}

/* Proposed entries grouped under the document they came from, in the order
 * the documents first appear. -> [{document, entries: []}] */
export function groupEntries(list) {
  const groups = [];
  const at = new Map();
  for (const p of list || []) {
    const id = p.document_id || '';
    if (!at.has(id)) {
      at.set(id, groups.length);
      groups.push({ document: p.document || { id, filename: 'A document' }, entries: [] });
    }
    groups[at.get(id)].entries.push(p);
  }
  return groups;
}

/* The form behind "Change it first": what the person may correct. */
export function entryForm(p) {
  const v = (p && p.value) || {};
  if (p && p.kind === 'visit') {
    return { display: '', effective_dt: String(p.effective_dt || '').slice(0, 10),
      facility: v.facility || '', provider: v.provider || '', reason: v.reason || '',
      status: '', note: '' };
  }
  const noteKey = p && p.kind === 'medication' ? 'directions'
    : p && p.kind === 'allergy' ? 'reaction' : 'note';
  return { display: (p && p.display) || '',
    effective_dt: String((p && p.effective_dt) || '').slice(0, 10),
    status: (p && p.item_status) || '', note: v[noteKey] || '', noteKey,
    facility: '', provider: '', reason: '' };
}

/* What the note box is called for each kind of entry. */
export function noteLabel(p) {
  if (p && p.kind === 'medication') return 'Directions (optional)';
  if (p && p.kind === 'allergy') return 'Reaction (optional)';
  return 'Note (optional)';
}

/* Check a corrected entry before it is sent; the server remains the law. */
export function validateEntry(p, f) {
  const errors = [];
  if (p.kind === 'visit') {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(f.effective_dt || '')) {
      errors.push('Please enter the date of the visit.');
    }
    return { ok: errors.length === 0, errors };
  }
  if (!f.display || !f.display.trim()) errors.push('Please enter a name.');
  else if (f.display.trim().length > 512) {
    errors.push('The name is too long (512 characters at most).');
  }
  if (f.effective_dt && !/^\d{4}-\d{2}-\d{2}$/.test(f.effective_dt)) {
    errors.push('Please enter the date as year-month-day.');
  }
  if (f.note && f.note.length > 2000) {
    errors.push('That is too long (2,000 characters at most).');
  }
  return { ok: errors.length === 0, errors };
}

/* Only what the person changed, for POST proposals/{id}/confirm. */
export function entryPayload(p, f) {
  const out = {};
  const before = entryForm(p);
  if (p.kind === 'visit') {
    if (f.effective_dt !== before.effective_dt) out.effective_dt = f.effective_dt;
    for (const k of ['facility', 'provider', 'reason']) {
      if ((f[k] || '').trim() !== before[k]) out[k] = (f[k] || '').trim();
    }
    return out;
  }
  if ((f.display || '').trim() !== before.display) out.display = f.display.trim();
  if ((f.effective_dt || '') !== before.effective_dt) out.effective_dt = f.effective_dt || null;
  if (f.status && f.status !== before.status) out.status = f.status;
  if ((f.note || '').trim() !== before.note) {
    out.value = { [before.noteKey]: (f.note || '').trim() };
  }
  return out;
}

/* ------------------------------------------------- text beside the original */

/* The text of one page (1-based) and how it was read. With no page marks the
 * whole text is page 1. -> {text, method, count} */
export function pageText(text, pages, n) {
  const all = String(text || '');
  const marks = Array.isArray(pages) ? pages : [];
  if (marks.length < 2) {
    return { text: all, method: marks[0] ? marks[0].method : 'text', count: 1 };
  }
  const i = Math.min(Math.max(1, Number(n) || 1), marks.length) - 1;
  const m = marks[i];
  return { text: all.slice(m.start, m.end), method: m.method, count: marks.length };
}

/* How one page was read, as a caption under its text. */
export function pageCaption(method) {
  if (method === 'ocr') {
    return 'Read by text recognition on this server (tesseract). Check it against the original.';
  }
  if (method === 'vision') {
    return 'Read from the picture by the AI vision model. Check it against the original.';
  }
  if (method === 'none') return 'BALM found no words on this page.';
  return 'This is the file\u2019s own text.';
}

/* "3 documents hold these words" for the search result line. */
export function searchLine(result, q) {
  const n = Number(result && result.count) || 0;
  const read = Number(result && result.documents_read) || 0;
  const all = Number(result && result.documents) || 0;
  if (!read) {
    return 'None of your documents has been read yet, so there is nothing to search.';
  }
  let line = n
    ? n + (n === 1 ? ' document holds' : ' documents hold') + ' \u201c' + q + '\u201d.'
    : 'No document holds \u201c' + q + '\u201d.';
  if (all > read) {
    line += ' ' + (all - read) + (all - read === 1 ? ' document was' : ' documents were')
      + ' not searched because ' + (all - read === 1 ? 'it has' : 'they have') + ' not been read.';
  }
  return line;
}
