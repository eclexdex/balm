// CH2 — "Agents at work" panel. Owns ONLY this file + its test.
// Vanilla ESM, no build step, no CDN, no npm. Synthetic data only.
//
// Data sources (frozen in MOCKS.md / V4-BASE-NOTES.md):
//  - state.events: EzraChain events (fixture-only today; capabilities.events=false live)
//  - state.case transitions: derived snapshot progress (clearly labeled, NOT audit records)
//  - state.runtimeStatus.daemon.current: what the runtime says it is doing right now
// Family mode: plain agent names, jargon collapsed behind <details> (tap to open).

// ---------- pure: plain-language agent names ----------
const AGENT_NAMES = {
  intake: 'Intake helper',
  planner: 'Planner',
  reader: 'Readers',
  coder: 'Coder',
  observer: 'Observer',
  researcher: 'Researcher',
  reasoner: 'Reasoner',
  skeptic: 'Skeptic',
  arbiter: 'Arbiter',
  reviewer: 'Reviewer',
};

export function familyAgentName(agent) {
  const key = String(agent || '').trim().toLowerCase();
  return AGENT_NAMES[key] || (key ? key.charAt(0).toUpperCase() + key.slice(1) : 'Agent');
}

// ---------- pure: jargon folding ----------
// Jargon stays INSIDE a closed <details>; the plain line never shows it.
const JARGON = [
  { re: /\bKRAS\s*G12D\b/i, label: 'KRAS G12D — a gene change sometimes found in tumor tests' },
  { re: /\bMSS\b/, label: 'MSS — “microsatellite stable”, a stability test result' },
  { re: /\bMSI-H(?:igh)?\b/i, label: 'MSI-High — a stability test result' },
  { re: /\bP\d+[_A-Za-z0-9]*\b/, label: '' }, // phase codes like P4_literature — hidden, named below
];

export function hasJargon(text) {
  const s = String(text ?? '');
  return JARGON.some((j) => j.re.test(s) && j.re.source !== '\\bP\\d+[_A-Za-z0-9]*\\b') || /\bP\d+[_A-Za-z0-9]*\b/.test(s);
}

// Split a message into { plain, terms:[{match,label}] } so jargon renders only inside a closed details.
export function foldJargon(text) {
  const s = String(text ?? '');
  const terms = [];
  const rest = s.replace(/\b(KRAS\s*G12D|MSS|MSI-H(?:igh)?|P\d+[_A-Za-z0-9]*)\b/gi, (m) => {
    let label = '';
    for (const j of JARGON) {
      const hit = s.match(j.re);
      if (hit && hit[0].replace(/\s+/g, ' ').toUpperCase() === m.replace(/\s+/g, ' ').toUpperCase()) { label = j.label; break; }
    }
    if (!label && /^P/i.test(m)) label = `${m} — an internal workflow step name`;
    if (!label) label = `${m} — a medical testing term`;
    terms.push({ match: m, label });
    return '\u0000';
  });
  const plain = rest.split(/\u0000/).map((p) => p.trim()).filter(Boolean).join(' ');
  return { plain, terms };
}

// ---------- pure: EzraChain event -> family feed item ----------
const FAMILY_EVENT_TEXT = {
  case_created: 'opened the case file',
  phase_started: 'started a new part of the work',
  human_gate: 'paused and asked for a human check',
  phase_complete: 'finished a part of the work',
  consent_signed: 'recorded the signed consent',
  consent_revoked: 'recorded that consent was withdrawn',
  case_resolved: 'wrapped up the case',
};

export function eventToFeedItem(ev, { family = true } = {}) {
  if (!ev || typeof ev !== 'object') return null;
  const payload = ev.payload && typeof ev.payload === 'object' ? ev.payload : {};
  const message = String(payload.message ?? '');
  const agent = familyAgentName(payload.agent);
  const action = FAMILY_EVENT_TEXT[ev.event] || String(ev.event || '').replace(/_/g, ' ');
  const folded = family ? foldJargon(message) : { plain: message, terms: [] };
  const item = {
    id: `${ev.ts}:${ev.event}:${ev.hash || 'nohash'}`,
    ts: ev.ts,
    agent,
    text: folded.plain || `${agent} ${action}.`,
    action,
    terms: folded.terms,
    technical: family ? null : message,
    provenance: 'chain', // hashed EzraChain record
    hash: ev.hash || null,
  };
  if (family && item.text && folded.terms.length) {
    // plain sentence names the action; jargon only inside details
    item.text = `${agent} ${action}.`;
  }
  return item;
}

export function eventsToFeed(events, opts) {
  if (!Array.isArray(events)) return [];
  return events
    .map((e) => eventToFeedItem(e, opts))
    .filter(Boolean)
    .slice()
    .sort((a, b) => String(b.ts).localeCompare(String(a.ts))); // newest first
}

// ---------- pure: derive snapshot progress from case file transitions ----------
// MOCKS.md: no /events endpoint published; derived snapshots are UNVERIFIED UI activity,
// never hashed audit records. Label accordingly.
const STATUS_FAMILY = {
  intake: 'Getting started',
  consent_pending: 'Waiting on the consent form',
  ready: 'Ready to begin',
  running: 'Working now',
  awaiting_human: 'Waiting for a human decision',
  halted_flagged: 'Paused — something needs review',
  resolved: 'Finished',
  revoked: 'Closed at your request',
};

// Continuation fix: stable current-state item (not a transition diff). It survives
// repeated renders, changes when the case file changes, and never manufactures
// intervening events. Plain English outside; raw status/phase only in details.
export function caseToSnapshotItem(c, _prev) {
  if (!c || typeof c !== 'object') return null;
  const statusText = STATUS_FAMILY[c.status] || 'Status updated';
  const terms = [];
  if (c.phase) terms.push({ match: String(c.phase), label: `${c.phase} — an internal workflow step name` });
  return {
    id: `snap:${c.case_id}:${c.status}:${c.phase ?? 'none'}`,
    ts: c.updated_ts,
    agent: 'Case file',
    text: `Case file update — ${statusText.toLowerCase()}.`,
    technical: `status: ${c.status}${c.phase ? `, phase: ${c.phase}` : ''}`,
    terms,
    provenance: 'snapshot', // derived from case file, NOT a hashed chain record
    hash: null,
  };
}

export function runtimeNow(rt) {
  const cur = rt && rt.daemon && rt.daemon.current;
  if (!cur || !cur.case_id) return null;
  return {
    id: `rt:${cur.case_id}:${cur.phase}:${rt.daemon.last_tick_ts}`,
    caseId: cur.case_id,
    ts: rt.daemon.last_tick_ts,
    agent: 'Runtime',
    // Continuation fix: plain English only; the internal step name lives in details.
    text: 'The system says it is working on this case right now.',
    technical: `daemon current: case_id=${cur.case_id} phase=${cur.phase}`,
    terms: cur.phase ? [{ match: cur.phase, label: `${cur.phase} — an internal workflow step name` }] : [],
    provenance: 'runtime-status',
    hash: null,
  };
}

// ---------- pure: full view model ----------
export function buildViewModel(state, prev = null) {
  const family = true; // jargon collapsed by default per V4 polish note
  const feed = [];
  const fromChain = Array.isArray(state.events) && state.events.length > 0;
  if (fromChain) feed.push(...eventsToFeed(state.events, { family }));
  // Stable current-state item: present whenever there is a case file; survives
  // re-renders, resets naturally on case change (id is keyed to case_id).
  const snap = caseToSnapshotItem(state.case, prev && prev.case);
  if (snap) feed.push(snap);
  // Continuation fix: never show the daemon's global "current case" as "this case".
  // Live mode: require a selected case and an exact daemon.case_id match.
  // Explicit mock mode may match against the fixture case id.
  const rt = runtimeNow(state.runtimeStatus);
  if (rt) {
    const selected = state.mockMode
      ? (state.case && state.case.case_id) || null
      : state.caseId || null;
    if (selected && rt.caseId === selected) feed.push(rt);
  }
  // Whole feed newest-first by ts — snapshot/runtime items interleave with chain
  // items by time instead of being appended after them.
  feed.sort((a, b) => String(b.ts ?? '').localeCompare(String(a.ts ?? '')));
  const liveWithoutEvents = !state.mockMode && !state.capabilities?.events;
  return {
    family,
    feed,
    chainAvailable: fromChain,
    provenanceNote: state.mockMode
      ? 'Showing the sample (mock) activity feed. Even the hashed “chain” items below are sample data, not this subject’s audit trail.'
      : fromChain
        ? 'Feed items marked “chain” are hashed audit records.'
        : liveWithoutEvents
          ? feed.some((f) => f.provenance === 'snapshot')
            ? 'Live events feed is not available yet. Below is a snapshot of the case file — unverified screen activity, not an audit trail.'
            : 'Live events are not published yet. When this case has activity, it will show here.'
          : 'No activity available yet.',
    empty: feed.length === 0,
    sourceLabel: state.source || (state.mockMode ? 'mock' : 'empty'),
  };
}

// ---------- tiny DOM helpers (safe: textContent only, never raw HTML) ----------
function el(doc, tag, cls, text) {
  const n = doc.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

export function renderFeedItem(doc, item) {
  // Continuation fix: non-interactive container (was <button>). <details>/<summary>
  // inside a <button> is invalid interactive nesting; this is a display feed item.
  const li = el(doc, 'li', 'post');
  const row = el(doc, 'div', 'ap-row');
  const g = el(doc, 'span', 'pg mono', item.agent.slice(0, 1).toUpperCase());
  const body = el(doc, 'span');
  body.appendChild(el(doc, 'span', null, item.text));
  if (item.provenance !== 'chain') {
    body.appendChild(el(doc, 'span', 'muted mono', ` [${item.provenance}]`));
  }
  if (item.terms && item.terms.length) {
    const d = el(doc, 'details', 'ap-term');
    const sum = el(doc, 'summary', null, `Show the technical term${item.terms.length > 1 ? 's' : ''}`);
    d.appendChild(sum);
    for (const t of item.terms) d.appendChild(el(doc, 'div', 'ap-term-row mono', `${t.match} — ${t.label}`));
    body.appendChild(d);
  }
  row.appendChild(g);
  row.appendChild(body);
  li.appendChild(row);
  return li;
}

// ---------- module ----------
let currentCtx = null;
let unsub = null;

const module = {
  init(ctx) {
    currentCtx = ctx;
    if (ctx.mount && ctx.document) {
      const st = el(ctx.document, 'style');
      st.textContent =
        '.ap-row{display:flex;gap:10px;align-items:flex-start;width:100%;text-align:left;background:none;border:none;padding:0;margin:0;font:inherit;color:inherit} .ap-term{margin-top:4px} .ap-term summary{cursor:pointer;font-size:12px;color:var(--muted)} .ap-term-row{font-size:11.5px;color:var(--muted);padding-left:10px} .ap-note{padding:8px 16px;font-size:12px;color:var(--muted);border-bottom:1px solid var(--line-subtle)} .ap-empty{padding:16px;color:var(--muted);font-size:13.5px}';
      ctx.mount.appendChild(st);
    }
  },
  render(state, ctx) {
    if (!ctx || !ctx.mount || !ctx.document) return;
    const m = ctx.mount;
    while (m.lastChild && m.lastChild.tagName !== 'STYLE') m.removeChild(m.lastChild);
    const vm = buildViewModel(state);
    const ul = el(ctx.document, 'ul', 'agents');
    ul.setAttribute('aria-label', 'Agents');
    const feed = el(ctx.document, 'ul', 'feed');
    feed.setAttribute('aria-label', 'Agent activity, newest first');
    // agents list: exactly the acting agent(s) from the feed — never invented.
    // C28/C29 fix: non-interactive li > span (no dead <button> controls).
    const acting = new Map();
    for (const item of vm.feed) acting.set(item.agent, item);
    for (const [name] of acting) {
      const li = el(ctx.document, 'li', 'agent');
      const av = el(ctx.document, 'span', 'ag mono', name.slice(0, 1).toUpperCase());
      const body = el(ctx.document, 'span', null, name);
      li.appendChild(av); li.appendChild(body); ul.appendChild(li);
    }
    m.appendChild(ul);
    m.appendChild(el(ctx.document, 'div', 'sw-sec', 'What just happened'));
    if (vm.empty) {
      m.appendChild(el(ctx.document, 'div', 'ap-empty', 'No agent activity yet.'));
    } else {
      for (const item of vm.feed) feed.appendChild(renderFeedItem(ctx.document, item));
      m.appendChild(feed);
    }
    m.appendChild(el(ctx.document, 'div', 'ap-note', vm.provenanceNote));
  },
  destroy() {
    if (unsub) { unsub(); unsub = null; }
    if (currentCtx && currentCtx.mount) {
      while (currentCtx.mount.lastChild) currentCtx.mount.removeChild(currentCtx.mount.lastChild);
    }
    currentCtx = null;
  },
};

if (typeof window !== 'undefined' && window.BALMHooks) window.BALMHooks.register('agents-panel', module);
export default module;
