/* BALM Care team page model (pure functions, no DOM).
 * Mirrors the server validators in balm/lanes/careteam/engine.py so bad
 * input is caught before the network, plus the ledger view logic. */

export const LIMITS = {
  name: 200, org: 200, notes: 2000, note: 500, q: 200,
  caseIds: 50, method: 64,
};

export const ROLES = ['physician', 'specialist', 'pharmacy', 'family', 'other'];
export const SCOPE_CLASSES = [
  'imaging', 'labs', 'genomics', 'records', 'case', 'visit',
  'meds', 'interview', 'swarm', 'library', 'trials',
];

/* The words on the page. The stored ids above never show. */
const ROLE_LABEL = {
  physician: 'Doctor', specialist: 'Specialist', pharmacy: 'Pharmacy',
  family: 'Family or friend', other: 'Other',
};
export function roleLabel(role) {
  return ROLE_LABEL[role] || 'Other';
}

/* Each shareable kind of record, by the name of its card. */
const CLASS_LABEL = {
  imaging: 'Imaging', labs: 'Lab results', genomics: 'DNA/RNA results',
  records: 'Records', case: 'Cases', visit: 'Visits', meds: 'Medications',
  interview: 'Interview notes', swarm: 'Swarm reviews', library: 'Library',
  trials: 'Trials',
};
export function classLabel(cls) {
  return CLASS_LABEL[cls] || 'Records';
}

const STATUS_LABEL = {
  active: 'Active', expiring: 'Ends soon', expired: 'Ended',
  revoked: 'Withdrawn',
};
export function statusLabel(status) {
  return STATUS_LABEL[status] || 'Unknown';
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const CASE_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;

/* -------------------------------------------------------------- dates */
export function isIsoDate(v) {
  if (typeof v !== 'string' || !DATE_RE.test(v)) return false;
  const d = new Date(v + 'T00:00:00Z');
  if (Number.isNaN(d.getTime())) return false;
  return d.toISOString().slice(0, 10) === v;
}

/* Today on the person's own calendar (toISOString() is UTC: in the evening
 * west of Greenwich it is already tomorrow, and a permission that ends
 * today would read as ended). */
export function today(now = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

/* A stored timestamp is UTC; people read dates on their own clock (a pack
 * prepared at 8 pm is not "prepared tomorrow"). Date-only values pass
 * through untouched. */
export function localDay(iso) {
  const s = String(iso || '').trim();
  if (!s) return '';
  if (DATE_RE.test(s)) return s;
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s.slice(0, 10);
  return today(d);
}

export function daysUntil(iso, from) {
  if (!isIsoDate(iso) || !isIsoDate(from)) return null;
  const a = Date.parse(iso + 'T00:00:00Z');
  const b = Date.parse(from + 'T00:00:00Z');
  return Math.round((a - b) / 86400000);
}

/* ------------------------------------------------------------ scopes */
export function parseCaseIds(text) {
  const parts = String(text || '')
    .split(/[\s,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const out = [];
  for (const p of parts) {
    if (!CASE_ID_RE.test(p)) {
      return { ok: false, error: 'One of the chosen cases could not be read. Choose the cases again.', ids: [] };
    }
    if (!out.includes(p)) out.push(p);
  }
  if (!out.length) return { ok: false, error: 'Choose at least one case.', ids: [] };
  if (out.length > LIMITS.caseIds) {
    return { ok: false, error: `Choose ${LIMITS.caseIds} cases at most.`, ids: [] };
  }
  return { ok: true, error: null, ids: out };
}

/** What a sharing permission covers, in words: "Everything", "All lab
 * results", "2 chosen cases" (or the case names when `cases` is given). */
export function scopeLabel(scope, cases) {
  if (!scope || typeof scope !== 'object') return 'Not recorded';
  if (scope.kind === 'all') return 'Everything';
  if (scope.kind === 'class') return `All ${classLabel(scope.cls).toLowerCase().replace(/^dna\/rna/, 'DNA/RNA')}`;
  if (scope.kind === 'cases') {
    const ids = scope.case_ids || [];
    const names = ids.map((id) => (Array.isArray(cases) ? cases : [])
      .find((c) => c.id === id)).filter(Boolean).map((c) => c.title || 'Untitled case');
    if (names.length && names.length === ids.length && names.length <= 3) {
      return `${names.length === 1 ? 'Case' : 'Cases'}: ${names.join(', ')}`;
    }
    return `${ids.length} chosen case${ids.length === 1 ? '' : 's'}`;
  }
  return 'Not recorded';
}

/* ------------------------------------------------------- allow states */
export function allowStatus(allow, now) {
  if (!now) now = today();
  if (allow.revoked) return 'revoked';
  const d = daysUntil(allow.expires_on, now);
  if (d === null) return 'unknown';
  if (d < 0) return 'expired';
  if (d <= 30) return 'expiring';
  return 'active';
}

export function statusTone(status) {
  return { active: 'pass', expiring: 'hold', expired: '', revoked: 'fail' }[status] ?? '';
}

export function daysLeftText(allow, now, fmt = (d) => d) {
  if (!now) now = today();
  if (allow.revoked) {
    const day = localDay(allow.revoked_at);
    return day ? `Withdrawn on ${fmt(day)}` : 'Withdrawn';
  }
  const d = daysUntil(allow.expires_on, now);
  if (d === null) return '';
  if (d < 0) return `Ended ${-d} day${d === -1 ? '' : 's'} ago`;
  if (d === 0) return 'Ends today';
  return `${d} day${d === 1 ? '' : 's'} left`;
}

export function packTone(pack) {
  if (pack.delivered_at) return 'pass';
  return { ready: 'run', pending: 'hold', failed: 'fail' }[pack.status] || '';
}

/** The badge word for a pack. */
export function packStatusLabel(pack) {
  if (pack.delivered_at) return 'Handed over';
  if (pack.status === 'ready') return 'Ready';
  if (pack.status === 'failed') return 'Did not work';
  return pack.job_id ? 'Being prepared' : 'Needs you';
}

/** A built pack with no file and no activity log in it (packs built before
 * BALM stopped making them). It is not offered to hand over. */
export function packIsEmpty(pack) {
  return Boolean(pack) && pack.status === 'ready' && pack.n_files === 0
    && pack.includes_activity_log === false;
}

/** What a built pack holds, in words; '' when the server did not say (a pack
 * still being made, or an empty one: its hint says so). A pack carries the
 * files the person stored, never results or notes they typed in. */
export function packHolds(pack) {
  if (!pack || pack.status !== 'ready' || typeof pack.n_files !== 'number' || packIsEmpty(pack)) {
    return '';
  }
  const n = pack.n_files;
  const parts = [];
  if (n > 0) parts.push(`${n} stored file${n === 1 ? '' : 's'}`);
  if (pack.includes_activity_log) parts.push('your activity log');
  return `It holds ${parts.join(' and ')}. Only stored files go in a pack, not results or notes you typed in.`;
}

/** What to do with a pack next, in one or two plain sentences. */
export function packHint(pack) {
  if (pack.delivered_at) return 'You recorded handing this over.';
  if (packIsEmpty(pack)) {
    return 'This pack is empty: there was no stored file to put in it. Share what you want from the card it lives on yourself, then record that you did.';
  }
  if (pack.status === 'ready') {
    return pack.download_href
      ? 'Ready. Download it (the link works once), give it to them yourself, then record that you did.'
      : 'Ready. Give it to them yourself, then record that you did.';
  }
  if (pack.status === 'failed') return 'The pack could not be put together. Prepare it again.';
  if (pack.job_id) return 'Being put together. Reload this page in a moment.';
  return 'BALM cannot put this pack together automatically yet. Download what you want to share from the card it lives on, give it to them yourself, then record that you did.';
}

/* ------------------------------------------------------------ listing */
export function filterPeople(people, { q = '', role = '' } = {}) {
  const needle = String(q || '').trim().toLowerCase();
  return (Array.isArray(people) ? people : []).filter((p) => {
    if (role && p.role !== role) return false;
    if (!needle) return true;
    const hay = [p.name, p.role, p.org, p.notes]
      .map((x) => String(x || '').toLowerCase()).join(' ');
    return hay.includes(needle);
  });
}

export function allowsByPerson(allows) {
  const map = new Map();
  for (const g of Array.isArray(allows) ? allows : []) {
    if (!map.has(g.person_id)) map.set(g.person_id, []);
    map.get(g.person_id).push(g);
  }
  return map;
}

export function packsByAllow(packs) {
  const map = new Map();
  for (const p of Array.isArray(packs) ? packs : []) {
    if (!map.has(p.allow_id)) map.set(p.allow_id, []);
    map.get(p.allow_id).push(p);
  }
  return map;
}

export function summaryChips(s) {
  if (!s) return [];
  if (!((s.people ?? 0) > 0)) return []; // nobody yet: no row of zeros
  const out = [{ label: 'People', value: String(s.people ?? 0) }];
  if ((s.allows_active ?? 0) > 0) {
    out.push({
      label: 'Sharing allowed',
      value: String(s.allows_active),
      tone: (s.allows_expiring ?? 0) > 0 ? 'hold' : '',
    });
  }
  if ((s.allows_expiring ?? 0) > 0) {
    out.push({ label: 'Ending within 30 days', value: String(s.allows_expiring), tone: 'hold' });
  }
  const toDeliver = (s.packs_pending ?? 0) + (s.packs_ready ?? 0);
  if (toDeliver > 0) out.push({ label: 'Packs to hand over', value: String(toDeliver), tone: 'run' });
  if ((s.packs_delivered ?? 0) > 0) out.push({ label: 'Handed over', value: String(s.packs_delivered) });
  return out;
}

/* --------------------------------------------------------- validation */
export function validatePerson(form) {
  const errors = {};
  const f = form || {};
  const name = String(f.name || '').trim();
  if (!name) errors.name = 'Please enter their name.';
  else if (name.length > LIMITS.name) errors.name = `At most ${LIMITS.name} characters.`;
  if (!ROLES.includes(f.role)) errors.role = 'Choose who they are to you.';
  const org = String(f.org || '').trim();
  if (org.length > LIMITS.org) errors.org = `At most ${LIMITS.org} characters.`;
  const notes = String(f.notes || '').trim();
  if (notes.length > LIMITS.notes) errors.notes = `At most ${LIMITS.notes} characters.`;
  return {
    ok: Object.keys(errors).length === 0,
    errors,
    payload: { name, role: f.role, org, notes },
  };
}

export function validateAllow(form) {
  const errors = {};
  const f = form || {};
  const kind = f.scope_kind || 'class';

  let scope;
  if (kind === 'all') {
    scope = { kind: 'all' };
  } else if (kind === 'class') {
    if (!SCOPE_CLASSES.includes(f.scope_cls)) errors.scope = 'Choose which card to share.';
    else scope = { kind: 'class', cls: f.scope_cls };
  } else if (kind === 'cases') {
    const parsed = parseCaseIds(f.scope_cases || '');
    if (!parsed.ok) errors.scope = parsed.error;
    else scope = { kind: 'cases', case_ids: parsed.ids };
  } else {
    errors.scope = 'Choose what may be shared.';
  }

  let allowedOn = String(f.allowed_on || '').trim();
  if (!allowedOn) allowedOn = today();
  if (!isIsoDate(allowedOn)) errors.allowed_on = 'Please enter a real start date.';

  const expires = String(f.expires_on || '').trim();
  if (!expires) errors.expires_on = 'Choose the date sharing should end.';
  else if (!isIsoDate(expires)) errors.expires_on = 'Please enter a real end date.';
  else if (isIsoDate(allowedOn) && expires < allowedOn) {
    errors.expires_on = 'The end date is before the start date.';
  }

  const note = String(f.note || '').trim();
  if (note.length > LIMITS.note) errors.note = `At most ${LIMITS.note} characters.`;

  return {
    ok: Object.keys(errors).length === 0,
    errors,
    payload: { scope, allowed_on: allowedOn, expires_on: expires, note },
  };
}

export function validateDelivery(note, method) {
  const errors = {};
  const n = String(note || '').trim();
  if (!n) errors.note = 'Please write a short note about how you handed it over.';
  else if (n.length > LIMITS.note) errors.note = `At most ${LIMITS.note} characters.`;
  const m = String(method || '').trim();
  if (m.length > LIMITS.method) errors.method = `At most ${LIMITS.method} characters.`;
  return { ok: Object.keys(errors).length === 0, errors, payload: { note: n, method: m } };
}

/* ------------------------------------------------------------ errors */
export function isConsentBlock(err) {
  return Boolean(err) && err.code === 'consent_required';
}

export function consentMessage(err) {
  const scope = err && err.message ? err.message : '';
  return scope === 'share_clinician'
    ? 'Sharing needs your permission to share with clinicians. Turn it on under Account, then Consents.'
    : 'Saving your care team needs your permission to store data. Turn it on under Account, then Consents.';
}

/** Known server refusals, restated; '' when unrecognised. */
function plainRefusal(msg) {
  const m = String(msg || '');
  if (/still has \d+ allow/.test(m)) {
    return 'This person cannot be deleted, because BALM keeps the history of what you allowed them to see. You can withdraw what they are allowed instead.';
  }
  if (/only be extended/.test(m)) {
    return 'The end date can only be moved later. To stop sharing sooner, withdraw the permission.';
  }
  if (/already revoked|revoked or gone/.test(m)) return 'That permission has already been withdrawn.';
  if (/packs can only be prepared/.test(m)) {
    return 'A pack can only be prepared while sharing is allowed. This permission has ended or was withdrawn.';
  }
  if (/already marked delivered/.test(m)) return 'You already recorded handing this pack over.';
  if (/expires_on must be on or after/.test(m)) return 'The end date is before the start date.';
  if (/expires_on|allowed_on|calendar date/.test(m)) return 'One of the dates is not a real date. Please check them.';
  if (/case_ids|case ids/.test(m)) return 'Choose at least one case (50 at most).';
  if (/scope/.test(m)) return 'Choose what may be shared.';
  if (/^name /.test(m)) return 'Please enter their name (200 characters at most).';
  if (/^role /.test(m)) return 'Choose who they are to you.';
  if (/^note /.test(m)) return 'Please write a short note (500 characters at most).';
  if (/must be at most \d+ chars/.test(m)) return 'One of the boxes has too much text. Please shorten it.';
  return '';
}

/** What went wrong, in words a person can act on. Only a real outage is
 * called an outage; raw server text never reaches the page. */
export function degradeMessage(err) {
  if (isConsentBlock(err)) return consentMessage(err);
  if (err && err.code === 'auth_required') return 'Please sign in again.';
  if (!err || err.code === 'network' || !err.status || err.status >= 500) {
    return 'Your care team cannot be reached right now, so nothing is shown rather than an out-of-date list. Please try again shortly.';
  }
  if (err.status === 404) return 'That is no longer there. Reload the page to see the current list.';
  return plainRefusal(err.message)
    || 'That did not work and nothing was changed. Please check what you entered and try again.';
}
