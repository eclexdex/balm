/* BALM account lane — General Account page (CONTRACT §8).
 * Tabs: Profile · Security · Consents · My data · Access history.
 * Pure helpers are exported for node --test; mount() wires them to the API.
 * CSP-safe: no innerHTML, no on* attrs, no style attributes; SVG QRs are
 * parsed with DOMParser and adopted (same technique as the kit's icon loader).
 */
import { h, el, ui, icon } from '../../kit/balm.js';

const CSS_HREF = '/static/lanes/account/page.css';

/** Lane stylesheet: the shell loads only the kit; each page links its own
 *  scoped page.css (same-origin link; CSP style-src 'self' allows it). The
 *  Account and Admin pages never did, so none of their layout rules applied. */
export function ensureCss() {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === CSS_HREF) return;
  }
  const link = document.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_HREF);
  document.head.appendChild(link);
}

/* ------------------------------------------------------------ validation */

export const PASSWORD_MIN = 12;
const COMMON_CLIENT = new Set([
  'password123456', 'password123456!', 'passwordpassword', 'qwerty123456',
  '123456789012', '1234567890123', 'letmein123456', 'iloveyou123456',
  'adminadmin123', 'welcome123456', 'passw0rd12345', 'p@ssword12345',
  'sunshine12345', 'princess1234', 'football12345', 'baseball12345',
  'trustno112345', 'superman12345', 'dragonball123', 'qwertyuiop12',
]);

export function passwordRules(pw, opts = {}) {
  const p = typeof pw === 'string' ? pw : '';
  const email = typeof opts.email === 'string' ? opts.email : '';
  const local = email.split('@')[0].toLowerCase();
  const rules = [
    { id: 'len', label: `At least ${PASSWORD_MIN} characters`, pass: p.length >= PASSWORD_MIN },
    { id: 'common', label: 'Not a common password', pass: p.length > 0 && !COMMON_CLIENT.has(p.toLowerCase()) },
    { id: 'email', label: 'Not your email name', pass: !(local.length >= 4 && p.toLowerCase() === local) },
    { id: 'letter+number', label: 'Has both letters and numbers', pass: /[a-zA-Z]/.test(p) && /[0-9]/.test(p) },
  ];
  return rules;
}

export function validatePassword(pw, opts = {}) {
  const rules = passwordRules(pw, opts);
  return { ok: rules.every((r) => r.pass), rules };
}

export function validatePasswordPair(newPw, confirmPw, opts = {}) {
  const v = validatePassword(newPw, opts);
  const match = newPw === confirmPw;
  return { ok: v.ok && match, match, rules: v.rules };
}

export function validateDisplayName(name) {
  const n = typeof name === 'string' ? name.trim() : '';
  if (!n) return { ok: false, msg: 'A display name is required' };
  if (n.length > 80) return { ok: false, msg: 'At most 80 characters' };
  return { ok: true, msg: '' };
}

export const INVITE_ROLES = ['member', 'clinician', 'admin'];

export function validateInvite(form = {}) {
  const email = String(form.email || '').trim();
  const role = String(form.role || 'member');
  const display_name = String(form.display_name || '').trim();
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
    return { ok: false, msg: 'A valid email address is required' };
  }
  if (!INVITE_ROLES.includes(role)) {
    return { ok: false, msg: 'Role must be member, clinician or admin' };
  }
  if (display_name.length > 80) {
    return { ok: false, msg: 'Display name can be at most 80 characters' };
  }
  return { ok: true, msg: '' };
}

export function shortSid(sid) {
  // core shows ids as a 12-char prefix + '…'; the revoke route takes a prefix
  return String(sid || '').replace(/[^A-Za-z0-9_-]/g, '');
}

/* ------------------------------------------------- one-time secrets */

/** One-time secret display. The secret text node is created ONCE; updates
 *  never recreate it and dismissal drops the value permanently — a second
 *  render shows a "no longer available" placeholder, never the secret. */
export function oneTimeSecret(value, opts = {}) {
  const state = { dismissed: false, copied: false };
  let secretNode = null;
  let body = null;

  async function copy() {
    let ok = false;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard
          && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(String(value ?? ''));
        ok = true;
      }
    } catch { ok = false; }
    state.copied = ok;
    if (body) {
      const tag = body.querySelector('[data-role="ot-note"]');
      if (tag) tag.textContent = ok
        ? 'Copied — now store it somewhere safe.'
        : 'Copy blocked by the browser — select the text and copy it manually.';
    }
    if (typeof opts.onCopy === 'function') opts.onCopy(ok, value);
  }

  function dismiss() {
    state.dismissed = true;
    if (secretNode) secretNode.textContent = opts.goneText || 'This secret is no longer shown. If you lost it, regenerate a new one.';
    if (typeof opts.onDismiss === 'function') opts.onDismiss();
  }

  function render() {
    if (body) return body; // never re-render: same node forever
    body = h('div', { class: 'stack', 'data-role': 'onetimer' });
    secretNode = h('p', { class: 'mono secret-value' });
    secretNode.textContent = state.dismissed
      ? (opts.goneText || 'This secret is no longer shown.')
      : String(value ?? '');
    const row = h('div', { class: 'cluster' });
    const cp = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Copy');
    cp.addEventListener('click', copy);
    const bye = h('button', { class: 'btn btn-quiet', type: 'button' }, "I've stored it — hide");
    bye.addEventListener('click', dismiss);
    row.append(cp, bye);
    body.append(secretNode, row, h('p', { class: 'muted', 'data-role': 'ot-note' }, opts.note || 'Shown once. BALM keeps only a hash.'));
    return body;
  }

  return { render, dismiss, copy, state, get dismissed() { return state.dismissed; } };
}

/** Panel for a list of one-time codes (recovery codes). Hiding the secret
 *  hides the visible list too — no copy of the codes survives dismissal. */
export function codesPanel(codes) {
  const wrap = h('div', { class: 'panel' });
  const list = h('ol', { class: 'mono codes-list' });
  for (const c of codes) {
    const li = h('li', null); li.textContent = c;
    list.appendChild(li);
  }
  function hideList() {
    el.clear(list);
    list.appendChild(h('li', { class: 'muted' }, 'Codes hidden — regenerate if you lost them.'));
  }
  const secret = oneTimeSecret(codes.join('\n'), {
    note: 'Shown once — each code signs you in once if you lose your authenticator.',
    goneText: 'These codes are no longer shown. Regenerate to get new ones.',
    onDismiss: hideList,
  });
  wrap.append(h('h3', null, 'Recovery codes'), list, secret.render());
  return { node: wrap, secret };
}

/* --------------------------------------------------- state machines */

export const EXPORT_STATES = ['idle', 'starting', 'running', 'ready', 'downloaded', 'failed'];

export function exportReducer(state, event, data) {
  const s = EXPORT_STATES.includes(state) ? state : 'idle';
  switch (event) {
    case 'START': return s === 'idle' ? 'starting' : s;
    case 'STARTED': return s === 'starting' ? 'running' : s;
    case 'PROGRESS': return s === 'running' ? 'running' : s;
    case 'READY': return (s === 'running' || s === 'starting') ? 'ready' : s;
    case 'DOWNLOAD_OK': return s === 'ready' ? 'downloaded' : s;
    case 'FAIL': return (s === 'starting' || s === 'running') ? 'failed' : s;
    case 'RESET': return 'idle';
    default: return s;
  }
}

/* What the page says when an export failed. `interrupted` is the server's
 * code for an export that was being built when BALM stopped or restarted: it
 * is never started again by itself, so the person is told to ask again. */
export function exportFailText(error) {
  if (error === 'interrupted') {
    return 'BALM restarted while your export was being built, so the export was stopped. Nothing was changed. Start a new export to get your copy.';
  }
  return 'The export could not be built. Nothing was changed; you can try again.';
}

export const DELETE_STATES = ['idle', 'verify', 'armed', 'submitting', 'done', 'failed'];

export function deleteReducer(state, event) {
  const s = DELETE_STATES.includes(state) ? state : 'idle';
  switch (event) {
    case 'BEGIN': return s === 'idle' ? 'verify' : s;
    case 'CANCEL': return (s === 'verify' || s === 'armed') ? 'idle' : s;
    case 'ARM': return s === 'verify' ? 'armed' : s;
    case 'DISARM': return s === 'armed' ? 'verify' : s;
    case 'SUBMIT': return s === 'armed' ? 'submitting' : s;
    case 'DONE': return s === 'submitting' ? 'done' : s;
    case 'FAIL': return s === 'submitting' ? 'failed' : s;
    default: return s;
  }
}

export const DELETE_PHRASE = 'DELETE';

export function deleteGate({ password, code, phrase }) {
  return (
    typeof password === 'string' && password.length > 0 &&
    typeof code === 'string' && /^[0-9]{6}$/.test(code.trim()) &&
    phrase === DELETE_PHRASE
  );
}

/* ------------------------------------------------- plain-word helpers */

export const ROLE_LABELS = Object.freeze({ member: 'Member', clinician: 'Clinician', admin: 'Administrator' });
export function roleLabel(role) {
  return ROLE_LABELS[role] || String(role || 'Member');
}

/** Area names for the access-history filter (the server sends ids such as
 *  "auth" and "ai"; a person reads "Signing in" and "AI assistant"). */
export const AREA_LABELS = Object.freeze({
  account: 'Account', admin: 'Administrator actions', ai: 'AI assistant', anchor: 'Anchors',
  auth: 'Signing in', consent: 'Consents', home: 'Home', imaging: 'Imaging', labs: 'Labs',
  genomics: 'DNA/RNA', meds: 'Medications', visit: 'Visits', records: 'Records',
  swarm: 'Swarm review', lit: 'Literature team', library: 'Library', interview: 'Interview',
  insights: 'Insights', timeline: 'Timeline', case: 'Cases', trials: 'Trials',
  watch: 'Care watch', careteam: 'Care team', proof: 'Proof & integrity',
  onboard: 'Getting started',
});
export function areaLabel(id) {
  const k = String(id || '').toLowerCase();
  if (AREA_LABELS[k]) return AREA_LABELS[k];
  const w = k.replace(/[._-]+/g, ' ').trim();
  return w ? w.charAt(0).toUpperCase() + w.slice(1) : 'Other';
}

/** Every area the filter should offer: the server's fixed list plus any area
 *  that actually appears in the entries on screen (imaging, cases, …), sorted
 *  by the name people read. */
export function historyAreas(serverList, events) {
  const set = new Set(Array.isArray(serverList) ? serverList : []);
  const visit = (e) => {
    if (!e) return;
    if (e.type === 'group') { (e.items || []).forEach(visit); return; }
    if (e.category) set.add(e.category);
  };
  (Array.isArray(events) ? events : []).forEach(visit);
  return [...set].filter((c) => /^[a-z][a-z0-9_-]*$/.test(String(c)))
    .sort((a, b) => areaLabel(a).localeCompare(areaLabel(b)));
}

/** A label + control pair in the kit's field style. */
function field(label, control, help) {
  return h('label', { class: 'field' }, h('span', null, label), control,
    help ? h('span', { class: 'help' }, help) : null);
}

/* ------------------------------------------------- history rendering */

export function actorLabel(actor) {
  if (!actor) return 'Unknown';
  if (actor.kind === 'self') return 'You';
  if (actor.kind === 'system') return 'BALM system';
  if (actor.kind === 'deleted') return 'Deleted account';
  const role = actor.role === 'clinician' ? ' (clinician)' : actor.role === 'admin' ? ' (administrator)' : '';
  return `${actor.display}${role}`;
}

export function shortHash(hash) {
  const s = String(hash || '');
  return s.length > 12 ? `${s.slice(0, 8)}…${s.slice(-4)}` : s || '—';
}

export function historyEventEl(ev) {
  const row = h('li', { class: 'ev', 'data-seq': String(ev.seq) });
  const head = h('div', { class: 'cluster ev-head' });
  const who = h('span', { class: ev.actor && ev.actor.kind === 'self' ? 'muted' : 'ev-who' });
  who.textContent = actorLabel(ev.actor);
  const what = h('strong', null); what.textContent = ev.label;
  const when = h('span', { class: 'muted' }); when.textContent = ui.fmtDate(ev.ts);
  const proofBtn = h('button', { class: 'btn btn-quiet small', type: 'button', 'data-proof': String(ev.seq),
    'aria-label': `Check the proof for entry ${ev.seq}` }, 'Proof');
  head.append(who, what, when, proofBtn);
  // the technical trail (entry number, the record touched, the entry's
  // fingerprint) stays available, small and labelled, under the plain line
  const meta = h('div', { class: 'cluster muted ev-meta' });
  meta.append(h('span', { class: 'mono', title: 'Entry number in your log' }, `#${ev.seq}`));
  // what the action touched, in the server's plain words ("a record", "the
  // Labs card"). Never the type word the log keeps, and no id; an entry the
  // server has no words for shows nothing here.
  const touched = typeof ev.target_words === 'string' ? ev.target_words.trim() : '';
  if (touched) {
    const t = h('span', { class: 'ev-touched', title: 'What this action touched' });
    t.textContent = touched;
    meta.appendChild(t);
  }
  const hashEl = h('span', { class: 'mono', title: `Fingerprint of this entry: ${ev.hash || ''}` }, shortHash(ev.hash));
  meta.appendChild(hashEl);
  row.append(head, meta);
  return row;
}

export function historyGroupEl(group) {
  const details = h('details', { class: 'ev-group' });
  const summary = h('summary', null,
    h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'),
    h('span', null, `${group.count} actions by you, ${ui.fmtDate(group.from_ts)} → ${ui.fmtDate(group.to_ts)}`),
    h('span', { class: 'ev-group-hint' }, 'show'));
  const list = h('ul', { class: 'stack' });
  for (const item of group.items) list.appendChild(historyEventEl(item));
  details.append(summary, list);
  return details;
}

/* Shown when the server says the search is written as no action is
 * (filters.q_can_match false): quotation marks, a question mark, "&", an email
 * address. Nothing can match it, so the list says what the box takes. Such a
 * search used to be refused, and the page said the history "could not be
 * loaded just now. Try again in a moment" (ERRATA E41). */
export const SEARCH_TAKES = 'Nothing matches that search. The box looks for words in the name of an action as this list shows it, '
  + 'for example “signed in” or “export”. It takes letters, numbers, spaces and plain punctuation such as a hyphen, '
  + 'but not quotation marks, question marks, “&” or “@”, and it does not search for a person or an email address.';

export function historyListEl(view) {
  const wrap = h('div', { class: 'stack', 'data-role': 'history-list' });
  if (!view || !Array.isArray(view.events) || view.events.length === 0) {
    const more = view && view.page && view.page.has_more;
    const cannotMatch = view && view.filters && view.filters.q_can_match === false;
    wrap.appendChild(ui.emptyState('Nothing to show', cannotMatch ? SEARCH_TAKES : (more
      ? 'Nothing matches in the newest entries. Use “Show older entries” to keep looking further back.'
      : 'No entries match these filters.')));
    return wrap;
  }
  const list = h('ul', { class: 'stack' });
  for (const e of view.events) {
    list.appendChild(e.type === 'group' ? historyGroupEl(e) : historyEventEl(e));
  }
  wrap.appendChild(list);
  if (view.page && view.page.has_more) {
    wrap.appendChild(h('p', { class: 'muted ev-more-note' }, 'Older entries are further down: use “Show older entries”.'));
  }
  return wrap;
}

export const ANCHOR_EXPLAINER = [
  'Every recorded action on your data is written to a tamper-evident, hash-chained log.',
  'Periodically BALM folds the log\'s hashes into a Merkle tree and stamps its root into a blockchain transaction.',
  'A proof for one event shows the sibling-hash path from that event\'s hash up to that root, so you — or anyone you give the proof to — can check the event existed, unaltered, at anchor time.',
  'A proof shows the record was not changed after anchoring. It does not prove who is medically right, only that the log entry is exactly as it was.',
];

export function proofResultEl(proof) {
  const box = h('div', { class: 'panel proof-result', 'data-role': 'proof' });
  if (!proof || proof.available === false) {
    const reason = proof && proof.reason === 'not_anchored_yet'
      ? 'This entry has not been folded into an anchor yet, so there is no proof for it so far. Anchors are made on a schedule — try again later.'
      : proof && proof.reason === 'anchor_lane_not_installed'
        ? 'Anchoring is not installed on this server, so proofs cannot be made here.'
        : 'No proof is available for this entry.';
    box.appendChild(h('p', { class: 'muted' }, reason));
    return box;
  }
  const rows = h('ul', { class: 'stack small mono' });
  rows.append(
    h('li', null, `event hash  ${proof.audit_hash || '—'}`),
    h('li', null, `merkle root ${proof.root || '—'}`),
    h('li', null, `path steps  ${(proof.path || []).length}`),
    h('li', null, `anchor #${proof.anchor ? proof.anchor.id : '?'} · ${proof.anchor ? proof.anchor.mode : '?'} · ${proof.anchor ? proof.anchor.status : '?'}`),
    proof.anchor && proof.anchor.txid ? h('li', null, `txid        ${shortHash(proof.anchor.txid)}`) : null,
  );
  box.append(h('h4', null, 'Inclusion proof'),
    h('p', { class: 'muted' }, 'This entry is covered by an anchor. The details below are what a verifier checks.'), rows);
  if (proof.seq) {
    const dl = h('a', { class: 'btn btn-quiet small', href: `/api/account/history/${proof.seq}/proof?download=1` }, 'Download proof (JSON)');
    box.appendChild(dl);
  }
  return box;
}

/* ------------------------------------------------------------- page */

const TABS = [
  { id: 'profile', label: 'Profile' },
  { id: 'security', label: 'Security' },
  { id: 'consents', label: 'Consents' },
  { id: 'mydata', label: 'My data' },
  { id: 'history', label: 'Access history' },
];

const moduleState = { timers: [] };

function qrHolder(svgMarkup) {
  const holder = h('div', { class: 'qr-holder' });
  try {
    const doc = new DOMParser().parseFromString(String(svgMarkup || ''), 'image/svg+xml');
    const svg = doc && doc.documentElement;
    if (svg && svg.tagName && svg.tagName.toLowerCase() === 'svg' && typeof document.adoptNode === 'function') {
      const adopted = document.adoptNode(svg);
      adopted.setAttribute('class', 'qr-svg');
      holder.appendChild(adopted);
      return holder;
    }
  } catch { /* fall through to the manual key */ }
  return holder;
}

export function page(ctx) {
  ensureCss();
  const api = ctx.api;
  const root = h('div', { class: 'page lane-account' });
  root.appendChild(h('div', { class: 'page-head cluster' },
    h('h1', null, 'Account'),
    h('p', { class: 'muted' },
      'Your sign-in, what BALM may do with your records, a copy of your data, and the list of everyone who has touched it.')));
  const state = { tab: 'profile', timers: moduleState.timers };

  const tabBar = h('div', { class: 'tabs', role: 'tablist' });
  const body = h('div', { class: 'stack', 'data-role': 'tab-body' });

  function selectTab(id) {
    state.tab = id;
    el.clear(body);
    for (const b of tabBar.querySelectorAll('button')) {
      b.setAttribute('aria-selected', b.dataset.tab === id ? 'true' : 'false');
    }
    const pane = { profile: paneProfile, security: paneSecurity, consents: paneConsents, mydata: paneMyData, history: paneHistory }[id];
    if (pane) body.appendChild(pane());
  }

  for (const t of TABS) {
    const b = h('button', { class: 'tab', type: 'button', role: 'tab', 'aria-selected': t.id === 'profile' ? 'true' : 'false', 'data-tab': t.id }, t.label);
    b.addEventListener('click', () => selectTab(t.id));
    tabBar.appendChild(b);
  }
  root.append(tabBar, body);

  /* ---------------- Profile ---------------- */
  function paneProfile() {
    const pane = h('div', { class: 'card' });
    const head = h('div', { class: 'card-head' }, h('h2', null, 'Profile'));
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(head, cardBody);
    api('/api/account/summary').then((data) => {
      const p = data.profile;
      const n = Number(data.sessions_active) || 0;
      cardBody.append(
        h('dl', { class: 'acct-facts' },
          h('div', null, h('dt', null, 'Email (you sign in with this)'), h('dd', null, p.email)),
          h('div', null, h('dt', null, 'Type of account'), h('dd', null, roleLabel(p.role))),
          h('div', null, h('dt', null, 'Signed in on'), h('dd', null, `${n} ${n === 1 ? 'device or browser' : 'devices or browsers'} (see the Security tab)`)),
          // the date of a download, never of an export that was only started (ERRATA E41)
          h('div', null, h('dt', null, 'Last copy of your data downloaded'), h('dd', null, data.last_export && data.last_export.downloaded_ts ? ui.fmtDate(data.last_export.downloaded_ts) : 'Never'))),
      );
      const form = h('form', { class: 'stack acct-form' });
      const nameInput = h('input', { class: 'input', type: 'text', value: p.display_name, maxlength: '80', 'aria-label': 'Display name' });
      const msg = h('p', { class: 'muted acct-msg', role: 'status' });
      const save = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save name');
      form.append(field('Display name', nameInput, 'The name BALM greets you with and shows at the top of the page.'), save, msg);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const v = validateDisplayName(nameInput.value);
        msg.textContent = '';
        if (!v.ok) { msg.textContent = v.msg; return; }
        try {
          await api('/api/account/profile', { method: 'PUT', body: { display_name: nameInput.value.trim() } });
          msg.textContent = 'Saved. The new name shows at the top after you reload the page.';
          ui.toast('Name saved', 'pass');
        } catch { msg.textContent = 'The name could not be saved. Please try again.'; }
      });
      cardBody.appendChild(h('h3', null, 'Change your name'));
      cardBody.appendChild(form);
    }).catch(() => cardBody.appendChild(ui.degraded('Your account details could not be loaded just now. Try again in a moment.')));
    return pane;
  }

  /* ---------------- Security ---------------- */
  function paneSecurity() {
    const pane = h('div', { class: 'stack' });
    pane.append(passwordCard(), totpCard(), recoveryCard(), sessionsCard(ctx));
    return pane;
  }

  function passwordCard() {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Change password')), body);
    const current = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Current password' });
    const next = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', 'aria-label': 'New password' });
    const confirm = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', 'aria-label': 'Confirm new password' });
    const checklist = h('ul', { class: 'acct-rules', 'data-role': 'pw-rules' });
    const msg = h('p', { class: 'acct-msg rule-fail', role: 'alert' });
    const submit = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Change password');
    const form = h('form', { class: 'stack acct-form' },
      h('p', { class: 'muted' }, 'Changing your password signs you out everywhere else. You stay signed in here.'),
      field('Current password', current),
      field('New password', next),
      field('Type the new password again', confirm),
      checklist, submit, msg);
    function refresh() {
      const v = validatePasswordPair(next.value, confirm.value, { email: (ctx.user && ctx.user.email) || '' });
      const typed = next.value.length > 0;
      el.clear(checklist);
      for (const r of v.rules) {
        // before anything is typed the rules are simply listed, not marked as failed
        const li = h('li', { class: !typed ? 'muted' : r.pass ? 'rule-ok' : 'rule-fail' },
          `${!typed ? '·' : r.pass ? '✓' : '✗'} ${r.label}`);
        checklist.appendChild(li);
      }
      if (next.value && confirm.value && !v.match) {
        const li = h('li', { class: 'rule-fail' }, '✗ Both new passwords are the same');
        checklist.appendChild(li);
      }
      if (v.ok && current.value) submit.removeAttribute('disabled'); else submit.setAttribute('disabled', '');
      return v;
    }
    current.addEventListener('input', refresh);
    next.addEventListener('input', refresh);
    confirm.addEventListener('input', refresh);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      msg.textContent = '';
      const v = refresh();
      if (!current.value) { msg.textContent = 'Type your current password first.'; return; }
      if (!v.ok) { msg.textContent = 'The new password does not meet every rule above yet.'; return; }
      try {
        await api('/api/account/password', { method: 'POST', body: { current_password: current.value, new_password: next.value } });
        ui.toast('Password changed. You were signed out everywhere else.', 'pass');
        form.reset(); refresh();
      } catch (err) {
        msg.textContent = reauthMessage(err, 'The password could not be changed. Please try again.');
      }
    });
    body.appendChild(form);
    refresh();
    return card;
  }

  /** Plain words for a refused re-check of who you are (password / code). */
  function reauthMessage(err, fallback) {
    const code = err && err.code;
    const text = String((err && err.message) || '').toLowerCase();
    // reauth_locked (429): too many wrong passwords or codes in a row, so the
    // server will not check another one for a while. Its sentence says how
    // long and that the person is still signed in; it is shown as it is.
    if (code === 'reauth_locked') {
      return String((err && err.message) || '').trim()
        || 'Too many wrong tries. Changes that need your password or code are paused for a few minutes. You are still signed in and nothing was changed.';
    }
    // reauth_failed (403) is the server's answer to a wrong password or code on
    // a signed-in Account action; the older codes are kept for older servers.
    if (code === 'reauth_failed' || code === 'auth_required' || code === 'forbidden') {
      if (text.includes('recovery code')) return 'That recovery code was not accepted. Each code works once. Check it and try again.';
      if (text.includes('totp') || text.includes('code')) return 'That six-digit code was not accepted. Wait for a fresh code in your app and try again.';
      return 'That password is not right. Nothing was changed.';
    }
    if (code === 'rate_limited') return 'Too many tries. Wait a few minutes and try again.';
    if (code === 'bad_request') {
      if (text.includes('common')) return 'That password is too easy to guess. Choose a different one.';
      if (text.includes('differ')) return 'The new password must be different from the current one.';
      if (text.includes('email')) return 'The new password must not contain your email name.';
      if (text.includes('code did not match')) return 'That code did not match. Check the app shows the new entry and try again.';
      if (text.includes('expired')) return 'This took too long and the setup expired. Start again.';
    }
    return fallback;
  }

  function totpCard() {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Authenticator app (two-step sign-in)')), body);
    const machine = { step: 'start' }; // start -> enroll -> confirm
    function startView() {
      el.clear(body);
      const pw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Password' });
      const code = h('input', { class: 'input mono', type: 'text', inputmode: 'numeric', maxlength: '6', 'aria-label': 'Current 6-digit code' });
      const msg = h('p', { class: 'acct-msg rule-fail', role: 'alert' });
      const go = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Set up a new authenticator');
      const form = h('form', { class: 'stack acct-form' },
        h('p', { class: 'muted' }, 'Your authenticator app gives the six-digit code you type when you sign in. Use this when you change phones or apps: you scan a new QR code and confirm one code from it. The old app entry keeps working until that code is confirmed; then it stops, and you get new recovery codes.'),
        field('Password', pw),
        field('Six-digit code from your current app', code), go, msg);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        msg.textContent = '';
        if (!pw.value || !/^[0-9]{6}$/.test(code.value.trim())) {
          msg.textContent = 'Type your password and the six-digit code from your current app.';
          return;
        }
        const sure = await ui.confirmDialog({
          title: 'Replace your authenticator?',
          body: 'Your current authenticator entry stops working once you confirm a code from the new one. Until then nothing changes.',
          confirmText: 'Replace it', danger: true,
        });
        if (!sure) return;
        try {
          const out = await api('/api/account/totp/re-enroll', { method: 'POST', body: { password: pw.value, code: code.value.trim() } });
          enrollView(out);
        } catch (err) { msg.textContent = reauthMessage(err, 'The setup could not be started. Please try again.'); }
      });
      body.appendChild(form);
    }
    function enrollView(out) {
      machine.step = 'enroll';
      el.clear(body);
      const secret = oneTimeSecret(out.secret, { note: 'The new secret is shown while this panel is open. Hide it once your app scans it.' });
      body.append(
        h('p', null, 'Scan this QR with your authenticator app, or type the secret manually:'),
        qrHolder(out.qr_svg),
        secret.render());
      const code = h('input', { class: 'input mono', type: 'text', inputmode: 'numeric', maxlength: '6', 'aria-label': 'New 6-digit code' });
      const msg = h('p', { class: 'acct-msg rule-fail', role: 'alert' });
      const confirmBtn = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Confirm code');
      const form = h('form', { class: 'stack acct-form' }, field('Six-digit code from the new entry in your app', code), confirmBtn, msg);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        try {
          const done = await api('/api/account/totp/confirm', { method: 'POST', body: { token: out.enroll_token, code: code.value.trim() } });
          machine.step = 'confirm';
          el.clear(body);
          body.append(h('p', null, 'Your new authenticator is set up. Your old recovery codes no longer work; here are the new ones:'));
          body.appendChild(codesPanel(done.recovery_codes || []).node);
          ui.toast('New authenticator set up', 'pass');
        } catch (err) { msg.textContent = reauthMessage(err, 'That code did not match. Try the next code your app shows.'); }
      });
      body.appendChild(form);
    }
    startView();
    return card;
  }

  function recoveryCard() {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Recovery codes')), body);
    const pw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Password' });
    // ERRATA E41: new codes are a way back in, so they need a code as well as
    // the password: the six digits from the app, or one recovery code.
    const code = h('input', { class: 'input mono', type: 'text', autocomplete: 'one-time-code', autocapitalize: 'none',
      autocorrect: 'off', spellcheck: 'false', 'aria-label': 'Six-digit code or a recovery code' });
    const msg = h('p', { class: 'acct-msg rule-fail', role: 'alert' });
    const go = h('button', { class: 'btn btn-quiet', type: 'submit' }, 'Make new recovery codes');
    const form = h('form', { class: 'stack acct-form' },
      h('p', { class: 'muted' }, 'A recovery code signs you in once if you lose your phone. Making new codes cancels every old one, so only do this if you have lost them or used most of them.'),
      field('Password', pw),
      field('Six-digit code from your app, or one of your recovery codes', code), go, msg);
    const slot = h('div', { class: 'stack' });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      msg.textContent = '';
      const typed = code.value.replace(/\s+/g, ''); // apps show "123 456"
      if (!pw.value || !typed) { msg.textContent = 'Type your password and the six-digit code from your app, or one of your recovery codes.'; return; }
      const sure = await ui.confirmDialog({
        title: 'Make new recovery codes?',
        body: 'Every recovery code you have now stops working. The new codes are shown once — have somewhere safe ready to keep them.',
        confirmText: 'Make new codes', danger: true,
      });
      if (!sure) return;
      try {
        const out = await api('/api/account/recovery/regenerate', { method: 'POST', body: { password: pw.value, code: typed } });
        el.clear(slot);
        slot.appendChild(codesPanel(out.recovery_codes || []).node);
        form.reset();
      } catch (err) { msg.textContent = reauthMessage(err, 'New codes could not be made. Please try again.'); }
    });
    body.append(form, slot);
    return card;
  }

  function sessionsCard(ctx) {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Where you are signed in')), body);
    const list = h('ul', { class: 'acct-sessions', 'data-role': 'sessions' });
    const moreSlot = h('div', { class: 'cluster' });
    const SESSIONS_LEAD = 'One line for each browser or device that is signed in to your account, newest first. If you do not recognise one, sign it out — and change your password. ';
    const lead = h('p', { class: 'muted' }, SESSIONS_LEAD);
    body.append(lead, list, moreSlot);
    const FIRST = 5;
    let showAll = false;
    function paint(sessions) {
      el.clear(list); el.clear(moreSlot);
      // Servers that mark the session making the request let the page say
      // which line is this browser; older ones cannot, and the page says so.
      lead.textContent = SESSIONS_LEAD + (sessions.some((s) => s.current === true)
        ? 'The line marked “this device” is the browser you are using now.'
        : 'BALM cannot tell you which line is the one you are using now, so signing out the newest line may sign you out here.');
      const live = sessions.filter((s) => !s.revoked);
      const shown = showAll ? sessions : live.slice(0, FIRST);
      if (!sessions.length) list.appendChild(h('li', { class: 'muted' }, 'No sign-ins are listed.'));
      for (const s of shown) {
        const li = h('li', { class: 'acct-session' });
        const info = h('span', { class: 'grow' },
          h('span', null, `Signed in ${ui.fmtDate(s.created)}`),
          h('span', { class: 'muted' }, ` · last active ${ui.fmtDate(s.last_seen)}`),
          h('span', { class: 'muted mono acct-sid', title: 'Reference for this sign-in' }, ` · ref ${(shortSid(s.id) || String(s.id || '')).slice(0, 6)}`));
        li.appendChild(info);
        if (s.current === true && !s.revoked) li.appendChild(ui.badge('this device', 'pass'));
        if (s.revoked) {
          li.appendChild(ui.badge('signed out', 'hold'));
        } else {
          const rv = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Sign out');
          rv.addEventListener('click', async () => {
            const sure = await ui.confirmDialog({
              title: 'Sign this one out?',
              body: s.current === true
                ? 'This is the browser you are using now. You will be signed out here at once and will have to sign in again.'
                : `The browser or device that signed in ${ui.fmtDate(s.created)} is signed out at once. If that is the one you are using, you will have to sign in again.`,
              confirmText: 'Sign it out', danger: true,
            });
            if (!sure) return;
            try {
              await api(`/api/account/sessions/${encodeURIComponent(shortSid(s.id))}/revoke`, { method: 'POST', body: {} });
              ui.toast('Signed out', 'pass');
              refresh();
            } catch { ui.toast('That sign-in could not be signed out. Please try again.', 'fail'); }
          });
          li.appendChild(rv);
        }
        list.appendChild(li);
      }
      const hidden = sessions.length - shown.length;
      if (hidden > 0 || showAll) {
        const t = h('button', { class: 'btn btn-quiet small', type: 'button' },
          showAll ? 'Show fewer' : `Show all ${sessions.length}`);
        t.addEventListener('click', () => { showAll = !showAll; paint(sessions); });
        moreSlot.appendChild(t);
      }
    }
    function refresh() {
      api('/api/account/sessions').then((data) => {
        paint(data.sessions || []);
      }).catch(() => { el.clear(list); list.appendChild(ui.degraded('The list of sign-ins could not be loaded just now.')); });
    }
    refresh();
    return card;
  }

  /* ---------------- Consents ---------------- */
  function paneConsents() {
    const pane = h('div', { class: 'stack' });
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Consents')), body);
    pane.appendChild(card);
    // one message at a time: a new answer replaces the last one instead of piling up
    let lastToast = null;
    const say = (text, tone) => {
      if (lastToast) lastToast.close();
      lastToast = ui.toast(text, tone);
    };
    api('/api/account/consent-texts').then((data) => {
      body.appendChild(h('p', { class: 'muted' },
        'Each switch below is one thing BALM is allowed to do with your records. A tick means it is on. Changes take effect at once, and every change is written to your access history. You can change your mind at any time.'));
      for (const t of data.texts) {
        const allowed = !!(data.allows && data.allows[t.scope]);
        const row = h('div', { class: 'panel consent-row', 'data-scope': t.scope });
        const head = h('label', { class: 'cluster consent-control', for: `consent-${t.scope}` });
        const nameEl = h('strong', null); nameEl.textContent = t.title;
        const chk = h('input', { type: 'checkbox', id: `consent-${t.scope}`, 'aria-label': t.title });
        if (allowed) chk.setAttribute('checked', '');
        chk.dataset.on = allowed ? '1' : '0';
        head.append(chk, nameEl);
        const plain = h('p', { class: 'muted' }); plain.textContent = t.plain;
        const fx = h('dl', { class: 'acct-facts consent-fx' },
          h('div', null, h('dt', null, 'While it is on'), h('dd', null, t.allows)),
          h('div', null, h('dt', null, 'If you turn it off'), h('dd', null, t.stops)));
        chk.addEventListener('change', async () => {
          const turnOn = chk.checked === true;
          if (!turnOn) {
            const okgo = await ui.confirmDialog({
              title: `Turn off "${t.title}"?`,
              body: t.stops,
              confirmText: 'Turn it off',
              danger: true,
            });
            if (!okgo) { chk.checked = true; chk.setAttribute('checked', ''); return; }
            chk.removeAttribute('checked');
          } else {
            chk.setAttribute('checked', '');
          }
          try {
            const out = await api('/api/account/consents', { method: 'PUT', body: { consents: { [t.scope]: turnOn } } });
            say(turnOn ? 'Consent allowed' : 'Consent withdrawn', turnOn ? 'pass' : 'hold');
            if (out && out.consents) {
              for (const other of body.querySelectorAll('.consent-row')) {
                const sc = other.dataset.scope;
                const box = other.querySelector('input[type="checkbox"]');
                if (!box) continue;
                box.checked = out.consents[sc] === true;
                box.dataset.on = out.consents[sc] ? '1' : '0';
                if (out.consents[sc]) box.setAttribute('checked', ''); else box.removeAttribute('checked');
              }
            }
          } catch (err) {
            say(err.message || 'Could not save consent', 'fail');
            chk.checked = !turnOn;
            if (turnOn) chk.removeAttribute('checked'); else chk.setAttribute('checked', '');
            chk.dataset.on = turnOn ? '0' : '1';
          }
        });
        row.append(head, plain, fx);
        body.appendChild(row);
      }
      body.appendChild(h('p', { class: 'muted acct-version' }, `Wording version ${data.version}.`));
    }).catch(() => body.appendChild(ui.degraded('Your consents could not be loaded just now. Nothing was changed. Try again in a moment.')));
    return pane;
  }

  /* ---------------- My data ---------------- */
  function paneMyData() {
    const pane = h('div', { class: 'stack' });
    pane.append(exportCard(), deleteCard());
    return pane;
  }

  function exportCard() {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Export my data')), body);
    let est = 'idle';
    let jobId = null;
    let failWhy = null; // the server's code for a failed export, when it gave one
    const meter = h('progress', { class: 'acct-progress', max: '100', value: '0', 'aria-label': 'Export progress', hidden: '' });
    // the explanation stays on screen; only the status line below it changes
    const about = h('p', { class: 'muted' }, 'An export is one zip file with a copy of everything BALM holds for you: your records, timeline, consents and access history. Each export can be downloaded once; start a new one whenever you want a fresh copy.');
    const status = h('p', { class: 'acct-status', role: 'status' }, '');
    const start = h('button', { class: 'btn btn-primary', type: 'button' }, 'Start export');
    // `download` keeps the browser on this page: the zip is saved, never opened
    const dl = h('a', { class: 'btn btn-primary', href: '#', download: '' }, 'Download the zip');
    function paint() {
      const texts = {
        idle: '', starting: 'Starting…', running: 'Building your export. This can take a minute.',
        ready: 'Your export is ready. It can be downloaded once.', downloaded: 'Downloaded. Start a new export when you want a fresh copy.',
        failed: exportFailText(failWhy),
      };
      status.textContent = texts[est] !== undefined ? texts[est] : texts.idle;
      meter.setAttribute('value', String(est === 'ready' || est === 'downloaded' ? 100 : est === 'running' ? 50 : 0));
      if (est === 'starting' || est === 'running') meter.removeAttribute('hidden'); else meter.setAttribute('hidden', '');
      start.textContent = est === 'downloaded' || est === 'failed' ? 'Start a new export' : 'Start export';
      const busy = est === 'starting' || est === 'running' || est === 'ready';
      if (busy) start.setAttribute('disabled', ''); else start.removeAttribute('disabled');
      if (est === 'ready' && jobId) { dl.setAttribute('href', `/api/account/export/${jobId}`); dl.removeAttribute('hidden'); }
      else dl.setAttribute('hidden', '');
    }
    function poll() {
      if (!jobId) return;
      const timer = setTimeout(() => {
        api(`/api/account/export/status/${jobId}`).then((st) => {
          const prev = est;
          if (st.state === 'ready') est = exportReducer(prev, 'READY');
          else if (st.state === 'downloaded') est = exportReducer('ready', 'DOWNLOAD_OK');
          else if (st.state === 'failed') { failWhy = st.error || null; est = exportReducer(prev, 'FAIL'); }
          else est = st.state === 'running' ? exportReducer(prev, 'STARTED') : prev;
          paint();
          if (est === 'running') poll();
        }).catch(() => { est = exportReducer(est, 'FAIL'); paint(); });
      }, 700);
      state.timers.push(timer);
    }
    start.addEventListener('click', async () => {
      failWhy = null;
      // "Start a new export" after a download or a failure begins again from
      // the start: without this the request was sent and the page stayed as
      // it was, with no link to the new export.
      if (est === 'downloaded' || est === 'failed') est = exportReducer(est, 'RESET');
      est = exportReducer(est, 'START'); paint();
      try {
        const out = await api('/api/account/export', { method: 'POST', body: {} });
        jobId = out.job_id;
        est = exportReducer(est, 'STARTED'); paint(); poll();
      } catch { est = exportReducer(est, 'FAIL'); paint(); }
    });
    dl.addEventListener('click', () => {
      // The zip downloads once. Take the link away as soon as this click has
      // gone through: a second click used to land on the server's raw
      // "already downloaded" answer instead of the app.
      setTimeout(() => { est = exportReducer(est, 'DOWNLOAD_OK'); paint(); }, 0);
    });
    body.append(about, status, meter, h('div', { class: 'cluster' }, start, dl));
    paint();
    return card;
  }

  function deleteCard() {
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Delete account')), body);
    let phase = 'idle';
    let armed = false;
    const pw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Password' });
    const code = h('input', { class: 'input mono', type: 'text', inputmode: 'numeric', maxlength: '6', 'aria-label': '6-digit code' });
    const phrase = h('input', { class: 'input mono', type: 'text', 'aria-label': `Type ${DELETE_PHRASE} to confirm` });
    const msg = h('p', { class: 'acct-msg rule-fail', role: 'alert' });
    const begin = h('button', { class: 'btn btn-danger', type: 'button' }, 'Delete my account');
    const about = h('p', { class: 'muted' }, 'Deleting your account destroys the key that unlocks your records, so everything you stored becomes unreadable for good — for you and for everyone else — and your sign-in stops working. It cannot be undone. If you may want your records later, make an export first.');
    const form = h('form', { class: 'stack acct-form', hidden: '' },
      h('p', null, 'To delete your account, prove it is you and type the word shown.'),
      field('Password', pw),
      field('Six-digit code from your authenticator app', code),
      field(`Type the word ${DELETE_PHRASE} in capital letters`, phrase),
      msg);
    const confirm = h('button', { class: 'btn btn-danger', type: 'submit', hidden: '' }, 'Permanently delete');
    form.appendChild(confirm);
    const cancel = h('button', { class: 'btn btn-quiet', type: 'button', hidden: '' }, 'Cancel');
    form.appendChild(cancel);
    function gate() {
      const okNow = deleteGate({ password: pw.value, code: code.value, phrase: phrase.value });
      if (okNow && !armed) { armed = true; confirm.removeAttribute('hidden'); }
      else if (!okNow && armed) { armed = false; confirm.setAttribute('hidden', ''); }
      return okNow;
    }
    [pw, code, phrase].forEach((i) => i.addEventListener('input', gate));
    begin.addEventListener('click', async () => {
      const okgo = await ui.confirmDialog({
        title: 'Delete your BALM account?',
        body: 'Everything you stored becomes unreadable to anyone, including you. There is no undo. The next step asks for your password, a code and a typed word before anything is deleted.',
        confirmText: 'Continue', danger: true,
      });
      if (!okgo) return;
      phase = 'verify'; form.removeAttribute('hidden'); begin.setAttribute('hidden', ''); cancel.removeAttribute('hidden');
    });
    cancel.addEventListener('click', () => { phase = 'idle'; armed = false; form.reset(); confirm.setAttribute('hidden', ''); form.setAttribute('hidden', ''); begin.removeAttribute('hidden'); cancel.setAttribute('hidden', ''); });
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (phase !== 'verify' && phase !== 'armed') return;
      if (!gate()) { msg.textContent = 'Password, code and the exact word DELETE are required.'; return; }
      phase = 'submitting'; confirm.setAttribute('disabled', '');
      try {
        await api('/api/account/delete', { method: 'POST', body: { password: pw.value, code: code.value.trim() } });
        phase = 'done';
        ui.toast('Account deleted', 'hold');
        if (typeof location !== 'undefined') location.assign('/login');
      } catch (err) {
        phase = 'failed'; confirm.removeAttribute('disabled');
        msg.textContent = reauthMessage(err, 'Your account was not deleted. Check your password and code and try again.');
      }
    });
    body.append(about, begin, form);
    return card;
  }

  /* ---------------- Access history ---------------- */
  function paneHistory() {
    const pane = h('div', { class: 'stack' });
    const card = h('div', { class: 'card' });
    const body = h('div', { class: 'card-body stack' });
    card.append(h('div', { class: 'card-head' }, h('h2', null, 'Who touched my data')), body);
    pane.appendChild(card);
    const listSlot = h('div', { class: 'stack' });
    const older = h('button', { class: 'btn btn-quiet', type: 'button', hidden: '' }, 'Show older entries');
    const AUTO_PAGES = 5; // empty filtered pages skipped before asking the person to continue
    let before = null;
    let epoch = 0;
    let seen = [];
    let serverAreas = [];
    const actorSel = h('select', { class: 'select', 'aria-label': 'Filter by who did it' },
      h('option', { value: 'all' }, 'Everyone'),
      h('option', { value: 'self' }, 'Only me'),
      h('option', { value: 'others' }, 'Only other people'));
    const catSel = h('select', { class: 'select', 'aria-label': 'Filter by area' }, h('option', { value: '' }, 'All areas'));
    const q = h('input', { class: 'input', type: 'search', maxlength: '64', 'aria-label': 'Search actions', placeholder: 'For example: signed in' });

    function paintAreas() {
      const chosen = catSel.value;
      const areas = historyAreas(serverAreas, seen);
      if (chosen && !areas.includes(chosen)) areas.push(chosen);
      el.clear(catSel);
      catSel.appendChild(h('option', { value: '' }, 'All areas'));
      for (const c of areas) {
        const o = h('option', { value: c }, areaLabel(c));
        if (c === chosen) o.setAttribute('selected', '');
        catSel.appendChild(o);
      }
      catSel.value = chosen;
    }

    /* The server filters one page of the log at a time, so a filter can come
     * back empty while older matches exist. Keep going back a few pages
     * before showing "nothing"; the button continues from there. */
    async function load(reset) {
      const mine = ++epoch;
      if (reset) { before = null; el.clear(listSlot); }
      const filtered = (actorSel.value && actorSel.value !== 'all') || catSel.value || q.value;
      older.setAttribute('disabled', '');
      try {
        let view = null;
        for (let i = 0; i < AUTO_PAGES; i += 1) {
          const params = new URLSearchParams();
          params.set('limit', '40');
          params.set('actor', actorSel.value || 'all');
          if (catSel.value) params.set('category', catSel.value);
          if (q.value) params.set('q', q.value.trim());
          if (before) params.set('before_seq', String(before));
          view = await api(`/api/account/history?${params.toString()}`);
          if (mine !== epoch) return;
          const more = view.page && view.page.has_more && view.page.next_before_seq;
          before = more ? view.page.next_before_seq : null;
          if ((view.events || []).length || !more || !filtered) break;
        }
        if (Array.isArray(view.categories)) serverAreas = view.categories;
        seen = seen.concat(view.events || []);
        paintAreas();
        listSlot.appendChild(historyListEl(view));
        if (before) older.removeAttribute('hidden'); else older.setAttribute('hidden', '');
      } catch {
        if (mine !== epoch) return;
        listSlot.appendChild(ui.degraded('Your access history could not be loaded just now. Try again in a moment.'));
      } finally {
        if (mine === epoch) older.removeAttribute('disabled');
      }
    }
    // a new filter starts a new list: drop the last proof result with the old one
    const refilter = () => { el.clear(proofSlot); load(true); };
    actorSel.addEventListener('change', refilter);
    catSel.addEventListener('change', refilter);
    q.addEventListener('change', refilter);
    older.addEventListener('click', () => load(false));
    const explain = h('details', { class: 'panel ev-explain' },
      h('summary', null, h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'), h('span', null, 'What does an anchor prove?')),
      h('ul', { class: 'stack muted ev-explain-list' }, ANCHOR_EXPLAINER.map((t) => { const li = h('li', null); li.textContent = t; return li; })));
    const filters = h('div', { class: 'acct-filters' },
      field('Who', actorSel), field('Area', catSel), field('Search', q));
    const proofSlot = h('div', { class: 'stack', 'data-role': 'proof-slot' });
    body.append(
      h('p', { class: 'muted' }, 'Every action on your account, newest first: who did it, what it was and when. Your own actions are folded together; anyone else\'s stand out. “Proof” checks that an entry is sealed by an anchor.'),
      filters, explain, proofSlot, listSlot, older);
    body.addEventListener('click', async (e) => {
      const btn = e.target && e.target.closest ? e.target.closest('[data-proof]') : null;
      if (!btn) return;
      const seq = btn.dataset.proof;
      el.clear(proofSlot);
      proofSlot.appendChild(h('p', { class: 'muted' }, `Checking the proof for entry #${seq}…`));
      if (typeof proofSlot.scrollIntoView === 'function') proofSlot.scrollIntoView({ block: 'nearest' });
      try {
        const proof = await api(`/api/account/history/${seq}/proof`);
        el.clear(proofSlot);
        proofSlot.appendChild(h('p', { class: 'ev-proof-for' }, `Entry #${seq}`));
        proofSlot.appendChild(proofResultEl(proof));
      } catch {
        el.clear(proofSlot);
        proofSlot.appendChild(ui.degraded(`The proof for entry #${seq} could not be checked just now. Try again in a moment.`));
      }
    });
    load(true);
    return pane;
  }

  selectTab('profile');
  return root;
}

export default {
  mount(el, ctx) {
    el.appendChild(page(ctx));
  },
  unmount() {
    for (const t of moduleState.timers) clearTimeout(t);
    moduleState.timers.length = 0;
  },
};
