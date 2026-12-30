/* BALM Meds model (pure helpers — no DOM, no fetch).
 * Mirrors the server's validators so bad input never leaves the browser,
 * keeps the page's wording in one place, and computes the check-in strip,
 * the course dates and everything the interaction check shows. */

export const RXCUI_RE = /^[0-9]{1,8}$/;
export const DAY_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;
export const ROUTES = [
  'oral', 'sublingual', 'topical', 'transdermal', 'inhaled', 'nasal',
  'ophthalmic', 'otic', 'rectal', 'vaginal', 'subcutaneous',
  'intramuscular', 'intravenous', 'other',
];

/* How a medicine is taken, the way a pharmacy label would say it. The
 * stored ids (the clinical terms) never show on the page. */
export const ROUTE_LABEL = {
  oral: 'By mouth', sublingual: 'Under the tongue', topical: 'On the skin',
  transdermal: 'Skin patch', inhaled: 'Inhaled', nasal: 'In the nose',
  ophthalmic: 'In the eye', otic: 'In the ear', rectal: 'Rectal',
  vaginal: 'Vaginal', subcutaneous: 'Injection under the skin',
  intramuscular: 'Injection into a muscle', intravenous: 'Into a vein (IV)',
  other: 'Other',
};

export function routeLabel(route) {
  return ROUTE_LABEL[route] || String(route || '');
}

export const NAME_MAX = 200;
export const DOSE_MAX = 100;
export const SCHEDULE_MAX = 200;
export const NOTES_MAX = 20000;
export const COURSE_DAYS_MAX = 3650;

/** Validate an RxCui-shaped code client-side (mirrors engine.check_code). */
export function okCode(c) {
  return typeof c === 'string' && (c === '' || RXCUI_RE.test(c));
}

/** Validate a YYYY-MM-DD day (mirrors engine.check_day shape; calendar
 * validity is re-checked server-side, this is first-line UX only). */
export function okDay(d) {
  if (typeof d !== 'string' || !DAY_RE.test(d)) return false;
  const dt = new Date(d + 'T00:00:00Z');
  return !Number.isNaN(dt.getTime()) && dt.toISOString().slice(0, 10) === d;
}

/** Today on the person's own calendar. The server's "today" is UTC, which
 * is already tomorrow in the evening west of Greenwich; a check-in belongs
 * to the day the person is living in. */
export function localToday(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

function addDays(day, n) {
  const d = new Date(day + 'T00:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** Last day of a course that starts on `startDay` and lasts `days` days
 * (a 7-day course started on the 1st ends on the 7th). '' when unknown. */
export function courseEnd(startDay, days) {
  const n = Number(days);
  if (!okDay(startDay) || !Number.isInteger(n) || n < 1) return '';
  return addDays(startDay, n - 1);
}

/** How many days a course runs, both ends included; null when unknown. */
export function courseDays(startDay, endDay) {
  if (!okDay(startDay) || !okDay(endDay) || endDay < startDay) return null;
  return Math.round((Date.parse(endDay + 'T00:00:00Z')
    - Date.parse(startDay + 'T00:00:00Z')) / 86400000) + 1;
}

/** A medication the person is taking now: not stopped, and not a course
 * whose last day has passed. */
export function isCurrent(m, today) {
  return Boolean(m && m.active && !(m.end_day && today && m.end_day < today));
}

/** A course that ran out on its own (never stopped by hand). */
export function isFinished(m, today) {
  return Boolean(m && m.active && m.end_day && today && m.end_day < today);
}

/** "10 mg · By mouth · every morning" summary line for a med. */
export function doseLine(m) {
  const bits = [];
  if (m && m.dose) bits.push(m.dose);
  if (m && m.route) bits.push(routeLabel(m.route));
  if (m && m.schedule) bits.push(m.schedule);
  return bits.join(' · ') || 'No dose recorded';
}

/** What the card says where a start date would stand when none was given.
 * BALM never fills one in: a start date is only ever the person's own. */
export const NO_START = 'no start date recorded';

/* The span of a medicine whose start date was never given: what is known
 * (ongoing, its last day), and that the start is not. */
function spanNoStart(m, today, fmt) {
  if (!m.active) {
    return m.end_day ? `Taken until ${fmt(m.end_day)}, ${NO_START}`
      : `Stopped, ${NO_START}`;
  }
  if (!m.end_day) return `Ongoing, ${NO_START}`;
  if (isFinished(m, today)) {
    return `Course finished ${fmt(m.end_day)}, ${NO_START}`;
  }
  return `Until ${fmt(m.end_day)}, ${NO_START}`;
}

/** When a med started and how long it runs, in words. `fmt` turns a
 * YYYY-MM-DD day into display text (the page passes the kit's formatter). */
export function spanLine(m, today, fmt = (d) => d) {
  if (!m) return '';
  if (!m.start_day) return spanNoStart(m, today, fmt);
  const start = fmt(m.start_day);
  if (!m.active) {
    return m.end_day ? `Taken from ${start} to ${fmt(m.end_day)}`
      : `Started ${start}, since stopped`;
  }
  if (!m.end_day) return `Since ${start}, ongoing`;
  const n = courseDays(m.start_day, m.end_day);
  const len = n ? ` (${n}-day course)` : '';
  if (isFinished(m, today)) {
    return `Course finished ${fmt(m.end_day)}${len}, started ${start}`;
  }
  return `Since ${start}, until ${fmt(m.end_day)}${len}`;
}

/** Build the POST/PATCH body from the form state. Returns {body} or
 * {bad: [[field, sentence], …]} so the page can show the first problem.
 * `course` says how long the medicine is for: 'ongoing' (no end date),
 * 'days' (course_days from the start date) or 'until' (end_day). Without
 * `course` an end_day is used as given (older callers). */
export function savePayload(f) {
  const bad = [];
  const name = String(f.name || '').trim();
  if (!name) bad.push(['name', 'Please enter the name of the medication.']);
  else if (name.length > NAME_MAX) {
    bad.push(['name', `The name is too long (${NAME_MAX} characters at most).`]);
  }
  const code = String(f.code || '').trim();
  if (!okCode(code)) {
    bad.push(['code', 'The drug code is a number of up to 8 digits. Check '
      + 'it, or leave it empty.']);
  }
  const route = String(f.route || '').trim().toLowerCase();
  if (route && !ROUTES.includes(route)) {
    bad.push(['route', 'Choose how you take it from the list.']);
  }
  const dose = String(f.dose || '').trim();
  if (dose.length > DOSE_MAX) {
    bad.push(['dose', `The dose is too long (${DOSE_MAX} characters at most).`]);
  }
  const schedule = ' '.concat(String(f.schedule || '').trim()).trim()
    .replace(/\s+/g, ' ');
  if (schedule.length > SCHEDULE_MAX) {
    bad.push(['schedule', `“How often” is too long (${SCHEDULE_MAX} `
      + 'characters at most).']);
  }
  // The start date is the person's to give. Empty means "not known" and is
  // sent as null: nothing here or on the server puts a date in its place.
  const startDay = String(f.start_day || '').trim();
  if (startDay && !okDay(startDay)) {
    bad.push(['start_day', 'Please enter the start date as a real date, or '
      + 'leave it empty if you are not sure.']);
  }
  const course = f.course || (f.end_day ? 'until' : 'ongoing');
  let endDay = '';
  if (course === 'days') {
    const n = Number(String(f.course_days || '').trim());
    if (!Number.isInteger(n) || n < 1 || n > COURSE_DAYS_MAX) {
      bad.push(['course_days', 'Enter how many days the course lasts, as a '
        + 'whole number (for example 7).']);
    } else if (!startDay) {
      bad.push(['start_day', 'To count the days, enter the start date. If '
        + 'you do not know it, choose “Until a date I choose” instead.']);
    } else if (okDay(startDay)) {
      endDay = courseEnd(startDay, n);
    }
  } else if (course === 'until') {
    endDay = String(f.end_day || '').trim();
    if (!endDay) {
      bad.push(['end_day', 'Choose the last day, or pick “Ongoing” if there '
        + 'is no end date.']);
    } else if (!okDay(endDay)) {
      bad.push(['end_day', 'Please enter the last day as a real date.']);
    } else if (okDay(startDay) && endDay < startDay) {
      bad.push(['end_day', 'The last day is before the start date.']);
    }
  }
  if (bad.length) return { bad };
  const body = {
    name, code, dose, route, schedule,
    prescriber_id: String(f.prescriber_id || '').trim(),
    notes: String(f.notes || '').trim(),
    start_day: startDay || null,
  };
  if (endDay) body.end_day = endDay;
  else if (f.clear_end) body.end_day = null; // editing: course made ongoing
  return { body };
}

/** Map of med_id -> Set(day) from GET /api/meds/adherence days[]. */
export function adherenceMap(days) {
  const m = new Map();
  for (const d of days || []) {
    if (!m.has(d.med_id)) m.set(d.med_id, new Set());
    m.get(d.med_id).add(d.day);
  }
  return m;
}

/** Last N days ending at `endDay` (inclusive), oldest first. */
export function recentDays(endDay, n = 7) {
  const out = [];
  const base = new Date(endDay + 'T00:00:00Z');
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(base.getTime() - i * 86400000);
    out.push(d.toISOString().slice(0, 10));
  }
  return out;
}

/** Weekday + day-of-month short label for a day string. */
export function dayLabel(day) {
  const d = new Date(day + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return day;
  const wd = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getUTCDay()];
  return `${wd} ${d.getUTCDate()}`;
}

/** How many of these meds are marked taken on one day (strip header). */
export function takenCount(map, meds, day) {
  let n = 0;
  for (const m of meds || []) if (map.get(m.id)?.has(day)) n += 1;
  return n;
}

/** "2 of 4 taken today" / "… on Nov 8, 2026". */
export function takenLine(taken, total, day, today, fmt = (d) => d) {
  const when = day === today ? 'today' : `on ${fmt(day)}`;
  return `${taken} of ${total} taken ${when}`;
}

/* ------------------------------------------------- interaction check */

export const LOOKUP_SCOPE = 'meds_web_lookup';
export const EXTRA_MAX = 80;

/** The four kinds of statement a check writes, in the order they show. */
export const KINDS = ['what', 'seriousness', 'watch', 'ask'];
export const KIND_HEADING = {
  what: 'What the sources say',
  seriousness: 'How serious the sources say it is',
  watch: 'What to watch for',
  ask: 'What to ask your pharmacist or doctor',
};

export const SOURCE_KIND = {
  label: 'Official label', leaflet: 'MedlinePlus', web: 'Web page',
  paper: 'Research paper',
};

/** Only http(s) links are ever made clickable. */
export function safeUrl(u) {
  return typeof u === 'string' && /^https?:\/\/[^\s]+$/i.test(u) ? u : '';
}

/** Tidy one typed-in extra item; '' when there is nothing usable. */
export function cleanExtra(text) {
  return String(text || '').replace(/\s+/g, ' ').trim().slice(0, EXTRA_MAX);
}

/** What the check panel can offer right now.
 * -> { can, mode, needsConsent, localToo, why }
 *   can          a check can start (in `mode`)
 *   needsConsent the web lookup is there but the person has not allowed it
 *   localToo     a library-only check is possible as the alternative
 *   why          the sentence shown when nothing can start */
export function checkPlan(st, extras = []) {
  const s = st || {};
  const count = ((s.medicines || []).length) + (extras || []).length;
  const web = s.web || {};
  const lib = s.library || {};
  const libOk = Boolean(lib.set_up && lib.consent);
  const out = { can: false, mode: 'local', needsConsent: false,
    localToo: libOk, why: '' };
  if (count < 2) {
    out.why = 'Add at least two medicines, or type in something you are '
      + 'thinking of taking, to check them together.';
    return out;
  }
  if (!(s.ai && s.ai.consent)) {
    out.why = 'The check needs the built-in AI to write the summary. Turn on '
      + '“Let the built-in AI help read my records” under Account, then '
      + 'Consents.';
    return out;
  }
  if (web.set_up && web.offered) {
    if (web.consent) return { ...out, can: true, mode: 'web' };
    return { ...out, needsConsent: true };
  }
  if (libOk) return { ...out, can: true, mode: 'local' };
  out.why = lib.set_up
    ? 'The check searches BALM’s medical library. Turn on “Search medical '
      + 'literature for my questions” under Account, then Consents.'
    : 'Neither the web lookup nor the medical library is set up on this '
      + 'server, so there is nothing to check your medicines against.';
  return out;
}

/** Why the web is not used, when it is not (shown under the button). */
export function webNote(st) {
  const web = (st && st.web) || {};
  if (web.set_up && web.offered) return '';
  return 'Web lookup is not set up on this server, so the check uses only '
    + 'BALM’s own medical library. Nothing is sent outside BALM.';
}

/** The pairs of a list in the order the server counts them. */
export function pairList(names) {
  const out = [];
  for (let i = 0; i < (names || []).length; i++) {
    for (let j = i + 1; j < names.length; j++) out.push([names[i], names[j]]);
  }
  return out;
}

/** A running check's stage code in words. Stage codes never carry a name
 * (the server keeps them in plain text); the names come from the job. */
export function stageLine(job) {
  const j = job || {};
  const names = j.medicines || [];
  const [what, a, b] = String(j.stage || '').split(':');
  const i = Number(a) || 0;
  const n = Number(b) || 0;
  const of = n ? ` (${i} of ${n})` : '';
  const pairs = pairList(names);
  const pair = pairs.length === n && pairs[i - 1]
    ? `${pairs[i - 1][0]} with ${pairs[i - 1][1]}` : 'your medicines together';
  if (what === 'identify') {
    const name = names[i - 1];
    return j.mode === 'web' && name
      ? `Looking up what ${name} contains${of}…`
      : `Reading your list${of}…`;
  }
  if (what === 'label') return `Reading the official labels${of}…`;
  if (what === 'web') return `Searching the web for ${pair}${of}…`;
  if (what === 'library') {
    return `Searching the medical library for ${pair}${of}…`;
  }
  if (what === 'write') {
    return 'The AI is writing the summary from the sources that were found'
      + `${n > 1 ? ` (part ${i} of ${n})` : ''}. This can take a few minutes…`;
  }
  if (what === 'save') return 'Saving the result…';
  return 'Waiting to start…';
}

/** What was sent where, in one sentence, for a saved result. */
export function modeLine(last) {
  return last && last.mode === 'web'
    ? 'Looked up in official drug labels, on the web and in BALM’s medical '
      + 'library. Only the names of the medicines were sent outside BALM.'
    : 'Checked against BALM’s own medical library only. Nothing was sent '
      + 'outside BALM.';
}

function listWords(items) {
  const a = (items || []).map(String);
  if (a.length <= 1) return a.join('');
  return `${a.slice(0, -1).join(', ')} and ${a[a.length - 1]}`;
}

/** "Your list has changed since this check: …"; '' when it has not. */
export function outOfDateLine(last) {
  if (!last || !last.out_of_date) return '';
  const bits = [];
  if ((last.added || []).length) {
    bits.push(`${listWords(last.added)} ${last.added.length === 1 ? 'was' : 'were'} added`);
  }
  if ((last.removed || []).length) {
    bits.push(`${listWords(last.removed)} ${last.removed.length === 1 ? 'is' : 'are'} no longer on it`);
  }
  return 'Your list has changed since this check'
    + (bits.length ? `: ${bits.join('; ')}.` : '.')
    + ' The result below is out of date.';
}

/** How each medicine was identified, one line per medicine. A name used
 * without the name lookup says what of it was used ("checked as Warfarin"
 * for "Warfarin 5 mg daily") when that is not the whole of what was typed. */
export function medicineLine(m) {
  const typed = String((m && m.typed) || '');
  const ing = (m && m.ingredients) || [];
  if (m && m.identified) {
    const same = ing.length === 1 && ing[0].toLowerCase() === typed.toLowerCase();
    const what = m.many_ingredients
      ? `a product with ${m.many_ingredients} ingredients, checked under its own name`
      : (same ? 'found by the name lookup' : `contains ${listWords(ing)}`);
    return `${typed}: ${what}`;
  }
  const as = String((m && m.checked_as) || '');
  const used = as && as.toLowerCase() !== typed.toLowerCase() ? `checked as ${as}` : 'used as typed';
  const how = {
    as_typed: used,
    not_identified: `not identified by the name lookup; ${used}`,
    lookup_failed: `the name lookup did not work; ${used}`,
    not_sent: 'does not look like a medicine name; left out',
  }[m && m.how] || used;
  return `${typed}: ${how}`;
}

const LOOKED_NAME = { labels: 'official labels', web: 'the web',
  library: 'the medical library' };

/** Which sources were searched for one pair, and which were not. */
export function lookedLine(pair) {
  const looked = (pair && pair.looked) || {};
  const done = [];
  const not = [];
  for (const key of ['labels', 'web', 'library']) {
    const v = looked[key];
    const name = LOOKED_NAME[key];
    if (v === 'found' || v === 'none' || v === 'unmatched') done.push(name);
    else if (v === 'failed') not.push(`${name} (the lookup failed)`);
    else if (v === 'over_limit') {
      not.push(`${name} (over the limit of combinations one check searches)`);
    }
    else if (v === 'not_identified') {
      not.push(`${name} (a name could not be identified)`);
    } else if (v === 'not_tried') not.push(`${name} (not tried)`);
    else if (v === 'not_read') not.push(`${name} (no label could be read)`);
  }
  const parts = [];
  if (done.length) parts.push(`Searched: ${listWords(done)}.`);
  if (not.length) parts.push(`Not searched: ${listWords(not)}.`);
  return parts.join(' ');
}

/** Why a combination could not be checked, in one sentence. `limit` is how
 * many combinations one check searches the library for (the server says). */
export function uncheckedWhy(pair, limit = 12) {
  const looked = (pair && pair.looked) || {};
  if (looked.library === 'over_limit') {
    return `Not searched: one check covers at most ${limit} combinations; check fewer `
      + 'medicines at a time to cover these.';
  }
  if (looked.library === 'unmatched') {
    const names = ((pair && pair.unmatched) || []).map(String).filter(Boolean);
    return 'Not checked: the papers the medical library found do not name '
      + `${names.length ? listWords(names) : 'both medicines'}. A brand name, a name in another `
      + 'language or a different spelling can cause this; try the generic name in English.';
  }
  return 'No lookup worked for it, so nothing is known either way.';
}

/** A saved result split into what the page lists: pairs with something to
 * show, pairs where nothing was found, pairs that could not be checked. */
export function resultGroups(last) {
  const pairs = (last && last.pairs) || [];
  return {
    shown: pairs.filter((p) => p.state === 'written' || p.state === 'sources_only'
      || (p.shared || []).length),
    nothing: pairs.filter((p) => p.state === 'nothing_found'
      && !(p.shared || []).length),
    unchecked: pairs.filter((p) => p.state === 'not_checked'
      && !(p.shared || []).length),
  };
}

/** Why a check could not start, in plain words. */
export function checkError(err) {
  const msg = String((err && err.message) || '');
  if (err && err.code === 'consent_required') {
    if (msg === LOOKUP_SCOPE) {
      return 'The web lookup needs your permission first.';
    }
    if (msg === 'literature') {
      return 'The check searches BALM’s medical library. Turn on “Search '
        + 'medical literature for my questions” under Account, then Consents.';
    }
    return 'The check needs the built-in AI. Turn on “Let the built-in AI '
      + 'help read my records” under Account, then Consents.';
  }
  if (err && err.code === 'lookup_unavailable') {
    return /library/.test(msg)
      ? 'The medical library is not set up on this server.'
      : 'Web lookup is not set up on this server.';
  }
  if (/listed twice/.test(msg)) {
    return 'The medicines on your list are one medicine entered twice, so there is only one to '
      + 'check. Add another medicine to check them together.';
  }
  if (/at least two medicines/.test(msg)) {
    return 'Add at least two medicines to check them together.';
  }
  if (/extra/.test(msg)) {
    return 'One of the items you typed in could not be used. Keep each to a '
      + 'short name, five at most.';
  }
  if (err && err.code === 'auth_required') return 'Please sign in again.';
  if (err && (err.code === 'network' || !err.status)) {
    return 'The check could not be started. Check your connection and try '
      + 'again.';
  }
  return 'The check could not be started. Please try again in a moment.';
}

/** Who prescribed a med, by name, from the Care team list. '' when not
 * recorded; a plain sentence when the person is no longer listed. */
export function prescriberName(m, people) {
  const id = m && m.prescriber_id;
  if (!id) return '';
  const hit = (people || []).find((p) => p.id === id);
  return hit ? hit.name : 'someone no longer in your care team';
}

/** Known server refusals, restated; '' when unrecognised. */
function plainRefusal(msg) {
  const m = String(msg || '');
  if (/check-in day is in the future/.test(m)) {
    return 'That day has not happened yet. Pick today or an earlier day.';
  }
  if (/end_day must be >= start_day/.test(m)) {
    return 'The last day is before the start date.';
  }
  if (/^name must/.test(m)) return 'Please enter the name of the medication.';
  if (/RxNorm|^code must/.test(m)) {
    return 'The drug code is a number of up to 8 digits. Check it, or leave '
      + 'it empty.';
  }
  if (/real calendar date|YYYY-MM-DD|within 1900/.test(m)) {
    return 'One of the dates is not a real date. Please check them.';
  }
  if (/prescriber/.test(m)) {
    return 'That prescriber could not be saved. Choose them from the list '
      + 'again.';
  }
  if (/must be <= \d+ chars/.test(m)) return 'One of the boxes has too much text.';
  if (/no such medication/.test(m)) {
    return 'That medication is no longer in your list. Reload the page to '
      + 'see the current list.';
  }
  return '';
}

/** What went wrong, in words a patient can act on. err is the kit ApiError;
 * raw server text never reaches the page. */
export function degradeMessage(err) {
  if (isConsentBlock(err)) {
    return 'Saving medications needs your permission to store data. Turn it '
      + 'on under Account, then Consents.';
  }
  if (err && err.code === 'auth_required') return 'Please sign in again.';
  if (err && (err.code === 'network' || !err.status)) {
    return 'Medications cannot be reached right now. Check your connection '
      + 'and try again.';
  }
  if (err && err.status >= 500) {
    return 'Medications had a problem on our side and nothing was changed. '
      + 'Please try again in a moment.';
  }
  return plainRefusal(err && err.message)
    || (err && err.status === 404
      ? 'That medication is no longer in your list. Reload the page to see '
        + 'the current list.'
      : 'That did not work and nothing was changed. Please check what you '
        + 'entered and try again.');
}

/** Is this error a consent wall the page should render softly? */
export function isConsentBlock(err) {
  return Boolean(err && (err.code === 'consent_required' || err.status === 409));
}
