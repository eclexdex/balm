/* BALM Advocacy page model (pure functions, no DOM).
 * Mirrors the server rules in balm/lanes/advocacy/engine.py so the page can
 * say what a date means before the network does, and holds every sentence the
 * page shows so the wording is tested in one place. */

export const LIMITS = { holder: 200, address: 600, what: 300, note: 2000, letter: 20000, amend: 4000 };
export const RESPONSE_DAYS = { access: 30, amendment: 60 };
export const EXTENSION_DAYS = 30;

export const LAW_NOTE = 'This uses United States federal rules; your state may give you more.';
export const NOT_ADVICE = 'This is not legal advice.';
export const MISSING_NOTE = '“Missing” means BALM could not find it here. It never means a test was not done, or that anything is wrong.';
export const INTRO = 'Get your own records, and put things on the record. BALM checks what you would expect '
  + 'to hold and do not, writes the letter that asks for it, and keeps track of the answer.';

export const SENT_HOW = [
  ['mail', 'By mail'], ['certified_mail', 'By certified mail'], ['portal', 'Through their patient portal'],
  ['email', 'By email'], ['fax', 'By fax'], ['in_person', 'Handed in, in person'], ['other', 'Another way'],
];
export const DELIVERY = [
  ['email', 'By email (ordinary email may not be encrypted)'],
  ['portal', 'Through their patient portal, or by secure email'],
  ['media', 'On a disc or USB drive, by mail'],
  ['paper', 'On paper, by mail'],
];
export const SENDER_FIELDS = [
  ['full_name', 'Your full name', 'text', 'As it appears on your records'],
  ['date_of_birth', 'Your date of birth', 'date', ''],
  ['address', 'Your mailing address', 'textarea', ''],
  ['phone', 'Phone', 'tel', ''],
  ['email', 'Email', 'email', ''],
  ['record_number', 'Patient or record number, if you know it', 'text', 'Optional'],
];
export const LINK_CARD_LABELS = { records: 'Records', imaging: 'Imaging', labs: 'Labs', visit: 'Visits' };
export const SOURCE_LABELS = {
  visit: 'Visits', imaging: 'Imaging', labs: 'Labs', records: 'Records', meds: 'Medications', careteam: 'Care team',
};
export const LETTER_LABELS = {
  request: 'Records request', second: 'Second request', complaint: 'Complaint to the Office for Civil Rights',
  amendment: 'Request to amend my record', disagreement: 'Statement of disagreement',
};

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/* -------------------------------------------------------------- dates */
export function isIsoDate(v) {
  if (typeof v !== 'string' || !DATE_RE.test(v)) return false;
  const d = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === v;
}

/** Today on the person's own calendar (toISOString() is UTC: already
 * tomorrow in the evening west of Greenwich). */
export function today(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function addDays(iso, n) {
  if (!isIsoDate(iso)) return '';
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export function daysBetween(from, to) {
  if (!isIsoDate(from) || !isIsoDate(to)) return null;
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86400000);
}

/** The last day the holder has to act: 30 days (copies) or 60 (a correction)
 * after it got the request, plus the one 30-day extension if it took it. */
export function dueDate(kind, sentOn, deliveredOn, extended) {
  const base = isIsoDate(deliveredOn) ? deliveredOn : sentOn;
  const days = (RESPONSE_DAYS[kind] || RESPONSE_DAYS.access) + (extended ? EXTENSION_DAYS : 0);
  return addDays(base, days);
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

/* ----------------------------------------------------------- statuses */
export function isAmendment(req) { return Boolean(req) && req.kind === 'amendment'; }

export function requestStatusLabel(req) {
  const st = req && req.status;
  if (isAmendment(req)) {
    return { draft: 'Letter not sent', requested: 'Sent', partial: 'Partly accepted',
      received: 'Accepted', refused: 'Denied' }[st] || 'Unknown';
  }
  return { draft: 'Letter not sent', requested: 'Requested', partial: 'Partly received',
    received: 'Received', refused: 'Refused' }[st] || 'Unknown';
}

export function requestTone(req) {
  if (!req) return '';
  if (req.overdue) return 'fail';
  if (req.status === 'received') return 'pass';
  if (req.status === 'refused') return 'fail';
  if (req.status === 'draft') return 'hold';
  return 'run';
}

/** One line about the clock: what is due, when, and how far off it is. */
export function clockText(req, fmt = (d) => d) {
  if (!req) return '';
  if (req.status === 'draft') return 'The letter has not been sent, so no clock is running.';
  if (req.status === 'received') {
    return `${isAmendment(req) ? 'Accepted' : 'Received'}${req.closed_on ? ` ${fmt(req.closed_on)}` : ''}.`;
  }
  if (req.status === 'refused') {
    return `${isAmendment(req) ? 'Denied' : 'Refused'}${req.closed_on ? ` ${fmt(req.closed_on)}` : ''}.`;
  }
  const left = req.days_left;
  if (left === null || left === undefined || !req.due_on) return 'No due date yet.';
  const am = isAmendment(req);
  if (left < 0) {
    return `${plural(-left, 'day')} overdue. ${am ? 'An answer was' : 'The records were'} due by ${fmt(req.due_on)}.`;
  }
  if (left === 0) return `${am ? 'An answer is' : 'The records are'} due today (${fmt(req.due_on)}).`;
  return `${am ? 'An answer is' : 'The records are'} due by ${fmt(req.due_on)}: ${plural(left, 'day')} left.`;
}

/** How the due date was counted, in one sentence. */
export function clockBasis(req, fmt = (d) => d) {
  if (!req || !req.sent_on) return '';
  const days = req.response_days || RESPONSE_DAYS[req.kind] || 30;
  const from = req.delivered_on ? `the day they got it (${fmt(req.delivered_on)})` : `the day you sent it (${fmt(req.sent_on)})`;
  const ext = req.extended ? `, plus the one ${EXTENSION_DAYS}-day extension they asked for` : '';
  const mail = req.delivered_on ? '' : ' The rule counts from the day they receive it, so allow a few days for mail.';
  return `${days} days from ${from}${ext}.${mail}`;
}

export function gapStatusLabel(gap) {
  const st = gap && gap.status;
  if (st === 'missing') return gap.drafted ? 'Letter not sent' : 'Missing';
  return { requested: 'Requested', received: 'Received', refused: 'Refused', dismissed: 'Already held' }[st] || 'Missing';
}

export function gapTone(gap) {
  const st = gap && gap.status;
  if (st === 'received') return 'pass';
  if (st === 'requested') return 'run';
  if (st === 'refused') return 'fail';
  return 'hold';
}

/** A gap the person can still put on a new request. */
export function canRequest(gap) {
  return Boolean(gap) && gap.status === 'missing' && !gap.request_id;
}

/* ------------------------------------------------------------- groups */
/** The gap report grouped by who holds the records, in the server's order. */
export function groupGaps(overview) {
  const gaps = (overview && overview.gaps) || [];
  const byKey = new Map(gaps.map((g) => [g.key, g]));
  const groups = [];
  for (const g of (overview && overview.groups) || []) {
    const mine = (g.keys || []).map((k) => byKey.get(k)).filter(Boolean);
    if (mine.length) groups.push({ holder: g.holder || '', holderKey: g.holder_key || '', gaps: mine });
  }
  return groups;
}

export function groupTitle(group) {
  return group && group.holder ? group.holder : 'Holder not named yet';
}

/** Body for POST /api/advocacy/requests from the gaps ticked in one group.
 * With nothing ticked, every gap that can still be asked for is used. */
export function requestPayload(group, checked, holder) {
  const open = (group.gaps || []).filter(canRequest);
  const ticked = open.filter((g) => checked && checked.has(g.key));
  const use = ticked.length ? ticked : open;
  return {
    kind: 'access',
    holder: { name: String((holder && holder.name) || '').trim(), address: String((holder && holder.address) || '').trim() },
    gap_keys: use.filter((g) => !g.item_id).map((g) => g.key),
    item_ids: use.filter((g) => g.item_id).map((g) => g.item_id),
  };
}

/** The address the person typed for this holder last time, if any. */
export function knownAddress(holders, name) {
  const key = String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  if (!key) return '';
  for (const hd of holders || []) {
    if (String(hd.name || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim() === key) return hd.address || '';
  }
  return '';
}

/* ------------------------------------------------------------ the top */
export function summaryChips(s) {
  if (!s || !(s.requests > 0)) return [];
  const out = [];
  if (s.overdue > 0) out.push({ label: 'Overdue', value: String(s.overdue), tone: 'fail' });
  if (s.waiting > 0) out.push({ label: 'Waiting for an answer', value: String(s.waiting), tone: 'run' });
  if (s.drafts > 0) out.push({ label: 'Letters not sent', value: String(s.drafts), tone: 'hold' });
  if (s.received > 0) out.push({ label: 'Received', value: String(s.received), tone: 'pass' });
  if (s.refused > 0) out.push({ label: 'Refused', value: String(s.refused), tone: 'fail' });
  return out;
}

/** What to do first, from where things stand. */
export function startHere(overview) {
  const s = (overview && overview.summary) || {};
  const open = ((overview && overview.gaps) || []).filter(canRequest).length;
  if (s.overdue > 0) {
    return `Start here: ${plural(s.overdue, 'request')} ${s.overdue === 1 ? 'is' : 'are'} past the time limit. `
      + 'Open it below to write a second request.';
  }
  if (s.drafts > 0) {
    return `Start here: ${plural(s.drafts, 'letter')} ${s.drafts === 1 ? 'is' : 'are'} written but not sent. `
      + 'Print it, sign it, send it, then mark it as sent.';
  }
  if (open > 0) {
    return `Start here: ${plural(open, 'record')} ${open === 1 ? 'looks' : 'look'} missing. `
      + 'Tick what you want under “What is missing”, then write the request letter.';
  }
  if (s.waiting > 0) return 'Nothing to do right now. BALM is counting the days on the requests you have sent.';
  return 'Start here: if you know a record is missing, add it under “What is missing”. '
    + 'To fix something wrong in your chart, use “Put it on the record”.';
}

/** Cards the gap report could not read just now, by name. */
export function sourceProblems(sources) {
  return Object.entries(sources || {}).filter(([, st]) => st === 'unavailable')
    .map(([card]) => SOURCE_LABELS[card] || card);
}

/* ------------------------------------------------------------ letters */
/** The letters that fit a request now, most useful first. */
export function letterChoices(req) {
  if (!req) return [];
  const sent = req.status !== 'draft';
  // a second request asks again: not for a request that was answered; a
  // statement of disagreement answers a denial (the server refuses both too)
  const again = sent && req.status !== 'received';
  const out = [];
  if (isAmendment(req)) {
    out.push({ kind: 'amendment', label: 'Write the request', primary: !sent });
    if (again) out.push({ kind: 'second', label: 'Write a second request', primary: req.overdue });
    if (req.status === 'refused') {
      out.push({ kind: 'disagreement', label: 'Write a statement of disagreement', primary: true });
    }
    if (sent) out.push({ kind: 'complaint', label: 'Draft a complaint', primary: false });
    return out;
  }
  out.push({ kind: 'request', label: sent ? 'Write the request again' : 'Write the request letter', primary: !sent });
  if (again) out.push({ kind: 'second', label: 'Write a second request', primary: Boolean(req.overdue) });
  if (sent) out.push({ kind: 'complaint', label: 'Draft a complaint', primary: false });
  return out;
}

/** Waiting for an answer, and the due day has not passed (it is itself in time). */
function stillInTime(req) {
  return Boolean(req) && (req.status === 'requested' || req.status === 'partial')
    && Boolean(req.due_on) && !req.overdue;
}

export function letterHint(kind, req, fmt = (d) => d) {
  if (kind === 'second') {
    return req && req.overdue
      ? 'The time limit has passed. A second request cites the first one and its date.'
      : 'A second request cites the first one and its date. It carries more weight once the time limit has passed.';
  }
  if (kind === 'complaint') {
    const early = stillInTime(req)
      ? `The time limit has not passed yet: they have until ${fmt(req.due_on)}. The letter does not say they `
        + 'broke it; write in what they did wrong, or wait until that day has passed. '
      : '';
    // an answered request: the letter says the records came (or the correction
    // was accepted) and says nothing they did wrong until the person writes it
    const answered = req && req.status === 'received'
      ? 'This request was answered. The letter says so and does not say they broke a rule; write in what they did wrong. '
      : '';
    return `${early}${answered}For the HHS Office for Civil Rights, which enforces these rules. It must be filed within 180 days `
      + 'of when you knew of the problem. File it through the complaint page on hhs.gov.';
  }
  if (kind === 'disagreement') {
    return 'If they deny your request, you may file a statement of disagreement. They must attach it to the record.';
  }
  if (kind === 'amendment') return 'Asks them to correct the record, or to add your statement to it.';
  return 'Asks for copies under your right of access. Print it, sign it and send it.';
}

export function fileUrl(letterId, format) {
  return `/api/advocacy/letters/${encodeURIComponent(letterId)}/file?format=${format === 'html' ? 'html' : 'txt'}`;
}

/** Bracketed prompts still in a letter: fields left for the person to fill. */
export function openPrompts(text) {
  return Array.from(new Set(String(text || '').match(/\[[^\[\]\n]{3,120}\]/g) || []));
}

/* --------------------------------------------------------- validators */
function clip(v) { return String(v == null ? '' : v).trim(); }

export function validateManualGap(form) {
  const errors = {};
  const what = clip(form && form.what);
  if (!what) errors.what = 'Say what is missing.';
  else if (what.length > LIMITS.what) errors.what = `Keep it under ${LIMITS.what} characters.`;
  const holder = clip(form && form.holder);
  if (holder.length > LIMITS.holder) errors.holder = `Keep it under ${LIMITS.holder} characters.`;
  const date = clip(form && form.date);
  if (date && !isIsoDate(date)) errors.date = 'Use a real date.';
  const note = clip(form && form.note);
  if (note.length > LIMITS.note) errors.note = `Keep it under ${LIMITS.note} characters.`;
  return { ok: !Object.keys(errors).length, errors, payload: { what, holder, date, note } };
}

export function validateHolder(form) {
  const errors = {};
  const name = clip(form && form.name);
  const address = clip(form && form.address);
  if (!name) errors.name = 'Name the clinic, hospital or office that holds the records.';
  else if (name.length > LIMITS.holder) errors.name = `Keep it under ${LIMITS.holder} characters.`;
  if (address.length > LIMITS.address) errors.address = `Keep it under ${LIMITS.address} characters.`;
  return { ok: !Object.keys(errors).length, errors, payload: { name, address } };
}

export function validateAmendment(form) {
  const errors = {};
  const holder = validateHolder({ name: form && form.holder_name, address: form && form.holder_address });
  if (!holder.ok) Object.assign(errors, { holder_name: holder.errors.name, holder_address: holder.errors.address });
  const mode = form && form.mode === 'statement' ? 'statement' : 'correction';
  const record = clip(form && form.record);
  if (!record) errors.record = 'Say which record this is about.';
  else if (record.length > LIMITS.what) errors.record = `Keep it under ${LIMITS.what} characters.`;
  const recordDate = clip(form && form.record_date);
  if (recordDate && !isIsoDate(recordDate)) errors.record_date = 'Use a real date.';
  const proposed = clip(form && form.proposed);
  if (!proposed) errors.proposed = mode === 'statement' ? 'Write the statement you want added.' : 'Write what the record should say.';
  for (const key of ['current', 'proposed', 'reason']) {
    if (clip(form && form[key]).length > LIMITS.amend) errors[key] = `Keep it under ${LIMITS.amend} characters.`;
  }
  for (const key of Object.keys(errors)) if (!errors[key]) delete errors[key];
  return {
    ok: !Object.keys(errors).length,
    errors,
    payload: {
      kind: 'amendment',
      holder: holder.payload,
      amendment: { mode, record, record_date: recordDate, current: mode === 'statement' ? '' : clip(form && form.current),
        proposed, reason: clip(form && form.reason), tell: clip(form && form.tell) },
    },
  };
}

export function validateSent(form, now = today()) {
  const errors = {};
  const sentOn = clip(form && form.sent_on);
  if (!isIsoDate(sentOn)) errors.sent_on = 'Pick the day you sent it.';
  else if (sentOn > addDays(now, 1)) errors.sent_on = 'That day has not come yet.';
  const how = clip(form && form.sent_how) || 'mail';
  if (!SENT_HOW.some(([k]) => k === how)) errors.sent_how = 'Pick how you sent it.';
  const delivered = clip(form && form.delivered_on);
  if (delivered && !isIsoDate(delivered)) errors.delivered_on = 'Use a real date.';
  else if (delivered && isIsoDate(sentOn) && delivered < sentOn) errors.delivered_on = 'They cannot have got it before you sent it.';
  else if (delivered && delivered > addDays(now, 1)) errors.delivered_on = 'That day has not come yet.';
  const payload = { sent_on: sentOn, sent_how: how };
  if (delivered) payload.delivered_on = delivered;
  return { ok: !Object.keys(errors).length, errors, payload };
}

export function senderPayload(form) {
  const out = {};
  for (const [key] of SENDER_FIELDS) out[key] = clip(form && form[key]);
  return out;
}

export function validateNote(text) {
  const t = clip(text);
  if (!t) return { ok: false, error: 'Write the note first.' };
  if (t.length > LIMITS.note) return { ok: false, error: `Keep it under ${LIMITS.note} characters.` };
  return { ok: true, text: t };
}

/* ----------------------------------------------------- plain messages */
export function degradeMessage(err) {
  const code = err && err.code;
  if (code === 'consent_required') {
    return 'Storing is switched off in your account. Turn on “Store my records” in Account, under Consents, to keep requests here.';
  }
  if (code === 'bad_request' && err.message) {
    const m = String(err.message);
    return m.charAt(0).toUpperCase() + m.slice(1) + (/[.!?]$/.test(m) ? '' : '.');
  }
  if (code === 'not_found') return 'That is no longer here. Reload the page.';
  if (code === 'rate_limited') return 'Too many tries. Wait a moment, then try again.';
  return 'That did not work. Nothing was changed; try again in a moment.';
}
