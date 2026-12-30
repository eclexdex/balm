/* Proof lane pure view-logic (node-testable, no DOM).
 * Mirrors the server caps from balm/lanes/proof/engine.py. */
export const PACK_MAX_FILES = 200;
export const PACK_MAX_BYTES = 64 * 1024 * 1024;

export function fmtBytes(n) {
  if (n == null || Number.isNaN(Number(n))) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function fmtSeq(seq) {
  return `#${seq}`;
}

/* chain badge from the slice-only verdict (CONTRACT ownership: the member
 * chain object never carries global info) */
export function chainBadge(chain) {
  if (!chain) return null;
  if (chain.ok) {
    return {
      text: chain.checked
        ? `Your log is intact — ${chain.checked} ${chain.checked === 1 ? 'entry' : 'entries'} checked`
        : 'Your log is intact — no entries yet',
      tone: 'pass',
    };
  }
  return {
    text: `Your log is broken at entry #${chain.first_bad_seq} — tell your administrator`,
    tone: 'fail',
  };
}

export function gapsNote(chain) {
  if (!chain || !chain.gaps) return null;
  const n = chain.gaps;
  return `Other accounts' entries sit between yours in ${n} place${n === 1 ? '' : 's'}; you are never shown those.`;
}

/* honest anchor status chips, in plain words. An anchor made in prepare mode
 * is never published later, so it is not "not published yet". */
export function anchorStatusChip(status, txid, mode) {
  if (status === 'broadcast') {
    return { text: txid ? `Published — transaction ${txid.slice(0, 10)}…` : 'Published', tone: 'pass' };
  }
  if (status === 'failed') return { text: 'Publishing failed', tone: 'fail' };
  if (mode === 'prepare') return { text: 'Kept on this server — not published', tone: 'hold' };
  return { text: 'Made on this server — not published yet', tone: 'hold' };
}

/** The Anchors tab's opening words. Only a server that publishes its anchors
 * may say what publishing gives; one that only prepares them (production
 * today) says they stay on the server and prove nothing to an outsider. */
export function anchorsIntro(view) {
  const mode = view && view.mode;
  if (mode === 'testnet' || mode === 'mainnet') {
    return 'An anchor is a public timestamp. BALM regularly takes a fingerprint of the newest log entries and publishes it, so nobody — including the people who run this server — can quietly change those entries later. A proof is a small file showing that one entry is covered by an anchor.';
  }
  return 'An anchor is a fingerprint of the newest log entries that BALM takes regularly. This server keeps its anchors to itself and does not publish them, so they prove nothing to someone outside BALM. A proof is a small file showing that one entry is covered by an anchor.';
}

/** What the server's anchoring mode means for the reader. */
export function modeText(view) {
  const mode = String((view && view.mode) || '');
  if (!mode) return '';
  if (view.dev_mode) return 'test — anchors are not published';
  return { prepare: 'anchors are prepared but not published', testnet: 'published to a test network',
    mainnet: 'published to the public blockchain' }[mode] || mode;
}

export function anchorsSummary(view) {
  if (!view) return [];
  const out = [];
  out.push({ label: 'Your log entries', value: String(view.my_events ?? 0) });
  out.push({
    label: 'Sealed by an anchor',
    value: `${view.covered ?? 0} of ${view.my_events ?? 0}`,
    tone: (view.covered ?? 0) === (view.my_events ?? 0) && (view.my_events ?? 0) > 0 ? 'pass' : undefined,
  });
  out.push({ label: 'Waiting for the next anchor', value: String(view.pending ?? 0) });
  out.push({ label: 'Anchors so far', value: String((view.checkpoints || []).length) });
  const mode = modeText(view);
  if (mode) out.push({ label: 'This server', value: mode });
  return out;
}

export function anchorRangeText(cp) {
  return `log entries #${cp.from_seq} to #${cp.to_seq}`;
}

export function shortHash(hash, n = 12) {
  if (!hash) return '—';
  return `${hash.slice(0, n)}…`;
}

/* action domain prefixes for the kind filter, e.g. labs.view -> labs. */
export function actionDomains(events) {
  const set = new Set();
  for (const e of events || []) {
    const i = (e.action || '').indexOf('.');
    if (i > 0) set.add(e.action.slice(0, i + 1));
  }
  return [...set].sort();
}

/* Plain names for the log. The server keeps actions as "area.verb"
 * ("lit.stats", "auth.login_ok"); people read what the server calls each one
 * ("Signed in"). The raw action stays available as a tooltip and in every
 * export. */
export const AREA_LABELS = Object.freeze({
  auth: 'Signing in', account: 'Account', consent: 'Consents', admin: 'Administrator',
  ai: 'AI assistant', anchor: 'Anchors', proof: 'Proof & integrity', home: 'Home',
  imaging: 'Imaging', labs: 'Labs', genomics: 'DNA/RNA', meds: 'Medications',
  visit: 'Visits', records: 'Records', swarm: 'Swarm review', lit: 'Literature team',
  library: 'Library', interview: 'Interview', insights: 'Insights',
  timeline: 'Timeline', case: 'Cases', trials: 'Trials', watch: 'Care watch',
  careteam: 'Care team', onboard: 'Getting started',
});

const ACTION_LABELS = Object.freeze({
  'auth.login_ok': 'Signed in',
  'auth.login_fail': 'Sign-in failed',
  'auth.totp_fail': 'Wrong sign-in code',
  'auth.recovery_use': 'Signed in with a recovery code',
  'auth.session_start': 'Session started',
  'auth.logout': 'Signed out',
  'consent.allow': 'Consent switched on',
  'consent.revoke': 'Consent switched off',
  'ai.call': 'AI assistant used',
});

function words(raw) {
  return String(raw ?? '').replace(/[._-]+/g, ' ').replace(/\s+/g, ' ').trim();
}

/** "labs." or "labs" -> "Labs"; unknown areas are shown capitalised. */
export function domainLabel(domain) {
  const d = String(domain ?? '').replace(/\.$/, '').toLowerCase();
  if (AREA_LABELS[d]) return AREA_LABELS[d];
  const w = words(d);
  return w ? w.charAt(0).toUpperCase() + w.slice(1) : 'Other';
}

/** The plain words for one log entry.
 *
 * The server names every action it knows and sends that name with the row
 * (`label`). It is shown as it is, so this page and the access history on the
 * Account page say the same thing. Only an action the server could not name is
 * worded here, from its code ("labs.view" -> "Labs · view"): a row with no
 * label, or one carrying the server's own stand-in for an action it does not
 * know (the only labels it writes with " · "). */
export function actionLabel(action, label) {
  const named = typeof label === 'string' ? label.trim() : '';
  if (named && !named.includes(' · ')) return named;
  const a = String(action ?? '').trim();
  if (!a) return 'Unnamed action';
  if (ACTION_LABELS[a]) return ACTION_LABELS[a];
  const i = a.indexOf('.');
  if (i <= 0) return domainLabel(a);
  const verb = words(a.slice(i + 1));
  return verb ? `${domainLabel(a.slice(0, i))} · ${verb}` : domainLabel(a.slice(0, i));
}

/** What happened, for one row of the log. */
export function rowLabel(e) {
  return actionLabel(e && e.action, e && e.label);
}

export function rowActor(e) {
  const who = (e && e.actor) || '';
  if (!who) return '—';
  return who === 'you' ? 'You' : who;
}

/** Plain name for a stored file's kind (the picker on the pack tab). */
export const RECORD_KIND_LABELS = Object.freeze({
  dicom: 'imaging file', dicom_frame: 'image preview made by BALM', imaging: 'imaging file',
  labs: 'lab file', lab: 'lab file', genomics: 'DNA/RNA file', records: 'document',
  document: 'document', pdf: 'PDF document', visit: 'visit file', export: 'account export',
});
export function recordKindLabel(kind) {
  const k = String(kind ?? '').toLowerCase();
  return RECORD_KIND_LABELS[k] || words(k) || 'file';
}

/** Files a person can put in a pack: everything they stored, minus the packs
 * BALM built earlier (a pack of packs helps nobody). */
export function packableRecords(records) {
  return (Array.isArray(records) ? records : []).filter((r) => r && r.kind !== 'proof_pack');
}

export function selectionLine(stats, includeAudit) {
  const n = stats.count;
  if (!n) {
    return includeAudit
      ? 'No files picked yet — the pack would hold only your activity log.'
      : 'Pick at least one file, or include your activity log.';
  }
  return `${n} file${n === 1 ? '' : 's'} selected — ${fmtBytes(stats.bytes)}`;
}

export function isProofDownloadable(e) {
  return Boolean(e.anchored);
}

/* ------------------------------------------------------------- pack model */
export function toggleSelection(selected, id) {
  const set = new Set(selected);
  if (set.has(id)) set.delete(id);
  else set.add(id);
  return [...set];
}

export function selectionStats(records, selected) {
  const sel = new Set(selected);
  let bytes = 0;
  let count = 0;
  for (const r of records || []) {
    if (sel.has(r.id)) {
      count += 1;
      bytes += r.size || 0;
    }
  }
  const overCount = count > PACK_MAX_FILES;
  const overBytes = bytes > PACK_MAX_BYTES;
  return {
    count,
    bytes,
    overCount,
    overBytes,
    warning: overCount
      ? `Too many files (max ${PACK_MAX_FILES})`
      : overBytes
        ? `Selection too large (max ${fmtBytes(PACK_MAX_BYTES)})`
        : null,
  };
}

export function packPayload(selected, includeAudit) {
  return {
    blob_ids: selected, // [] -> empty pack of just the chain slice
    include_audit: includeAudit !== false,
  };
}

export function packStateView(job) {
  if (!job) return { label: '—', tone: undefined };
  if (job.status === 'done') {
    if (job.available === false) return { label: 'Deleted', tone: undefined, canDownload: false };
    return job.downloaded
      ? { label: 'Already downloaded', tone: 'hold', canDownload: false }
      : { label: 'Ready', tone: 'pass', canDownload: true };
  }
  if (job.status === 'failed') return { label: 'Failed', tone: 'fail', canDownload: false };
  if (job.status === 'running') return { label: `Building ${job.progress ?? 0}%`, tone: 'run', canDownload: false };
  return { label: 'Waiting to start', tone: 'run', canDownload: false };
}

/** Packs worth listing: a pack whose zip was deleted from the server is gone
 * (the server says so with available:false; `gone` holds ids deleted or found
 * missing in this visit, for servers that do not report it yet). */
export function listablePacks(packs, gone) {
  const hidden = gone instanceof Set ? gone : new Set(gone || []);
  return (Array.isArray(packs) ? packs : [])
    .filter((p) => p && p.available !== false && !hidden.has(p.job_id));
}

export function adminGlobalBadge(g) {
  if (!g) return null;
  if (g.ok) {
    return { text: `All accounts: log intact — ${g.checked} entries (administrator view)`, tone: 'pass' };
  }
  return {
    text: `ALL ACCOUNTS: LOG BROKEN at entry #${g.first_bad_seq} (${g.checked} checked before it)`,
    tone: 'fail',
  };
}

/** Plain words for a failed call. Server messages here are written for
 * developers ("kind must match [a-z]…", "pack blob gone"), so none is shown. */
export function degradeMessage(err) {
  if (!err) return 'Something went wrong. Please try again.';
  if (err.code === 'consent_required') {
    return 'This needs a consent that is switched off. Open Account, then Consents, to turn it on.';
  }
  if (err.code === 'not_found') return 'That could not be found. It may have been deleted or already downloaded.';
  if (err.code === 'bad_request') return 'That was not accepted. Check your choices and try again.';
  if (err.code === 'rate_limited') return 'Too many tries in a short time. Wait a moment and try again.';
  return 'The proof service is not answering right now. What you see is the last information BALM has.';
}
