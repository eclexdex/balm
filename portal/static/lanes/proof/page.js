/* BALM Proof & integrity page (CONTRACT §8 addendum E11) — three owner
 * views: "who touched my data" (audit chain browser), anchor checkpoints +
 * per-event inclusion proofs, evidence pack builder. Kit-only classes (E10:
 * V4 via v4.css+balm.css); page.css adds layout scoped under .lane-proof.
 * Kit imported RELATIVE so node --test resolves it (LOOK convention). */
import { h, el, ui } from '../../kit/balm.js';
import {
  actionDomains, adminGlobalBadge, anchorRangeText, anchorStatusChip, anchorsIntro,
  anchorsSummary, chainBadge, degradeMessage, domainLabel, fmtBytes, gapsNote,
  isProofDownloadable, listablePacks, packPayload, packStateView, packableRecords,
  recordKindLabel, rowActor, rowLabel, selectionLine, selectionStats, shortHash,
  toggleSelection,
} from './model.js';

const INTRO = 'A permanent record of everything done with your account, and the tools to prove to someone else that it has not been altered.';
const TAB_INTRO = {
  audit: 'Every sign-in and every time something in your account is opened, added or changed is written here as one line. Lines cannot be edited or removed afterwards.',
  // anchors: anchorsIntro(view), worded by the server's anchoring mode
  pack: 'An evidence pack is one zip file holding the files you pick, plus a list of fingerprints for everything inside. Use it to hand records to someone outside BALM — a second-opinion doctor, an insurer, a lawyer — who can then check that nothing was altered.',
};
const DETAIL_FETCH_MAX = 12; // earlier packs whose details are looked up per visit

const CSS_HREF = '/static/lanes/proof/page.css';

function ensureCss() {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === CSS_HREF) return;
  }
  const link = document.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_HREF);
  document.head.appendChild(link);
}

export default { mount, unmount };

let alive = false;
let controller = null;
let pollTimer = null;

function initialState() {
  return {
    tab: 'audit',          // audit | anchors | pack
    // audit
    events: [],
    chain: null,
    filters: { kind: '', actor: '', from: '', to: '' },
    hasMore: false,
    nextBefore: null,
    domains: [],
    degradedAudit: null,
    // anchors
    anchorsView: null,
    degradedAnchors: null,
    proof: null,           // {seq, ...} dialog payload
    // pack
    records: [],
    selected: [],
    includeAudit: true,
    packs: [],
    activeJob: null,       // job object being watched
    results: {},           // job_id -> result (file count, size, fingerprint)
    gone: new Set(),       // packs deleted (or found missing) during this visit
    degradedPack: null,
    // admin
    global: null,
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController() : null;
  ensureCss();
  const state = initialState();
  const view = build(target, state, ctx);
  await Promise.all([refreshAudit(state, ctx, view),
                     refreshAnchors(state, ctx, view),
                     refreshRecords(state, ctx, view),
                     refreshPacks(state, ctx, view),
                     refreshGlobal(state, ctx, view)]);
  return view;
}

function unmount() {
  alive = false;
  if (controller) { try { controller.abort(); } catch { /* gone */ } controller = null; }
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
}

async function call(ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

/* ------------------------------------------------------------------ data */
async function refreshAudit(state, ctx, view, before) {
  const f = state.filters;
  const q = new URLSearchParams();
  if (f.kind) q.set('kind', f.kind);
  if (f.actor) q.set('actor', f.actor);
  if (f.from) q.set('from', f.from);
  if (f.to) q.set('to', f.to);
  if (before) q.set('before', String(before));
  try {
    const d = await call(ctx, `/api/proof/audit?${q.toString()}`);
    state.degradedAudit = null;
    if (before) state.events = state.events.concat(d.events);
    else state.events = d.events;
    state.chain = d.chain;
    state.hasMore = d.has_more;
    state.nextBefore = d.next_before;
    state.domains = actionDomains(state.events);
  } catch (err) {
    state.degradedAudit = degradeMessage(err);
    if (!before) { state.events = []; state.chain = null; }
  }
  renderAudit(state, view, ctx);
}

async function refreshAnchors(state, ctx, view) {
  try {
    state.anchorsView = await call(ctx, '/api/proof/anchors');
    state.degradedAnchors = null;
  } catch (err) {
    state.anchorsView = null;
    state.degradedAnchors = degradeMessage(err);
  }
  renderAnchors(state, view, ctx);
}

async function refreshRecords(state, ctx, view) {
  try {
    const d = await call(ctx, '/api/proof/records');
    state.records = d.records || [];
    state.degradedPack = null;
  } catch (err) {
    state.records = [];
    state.degradedPack = degradeMessage(err);
  }
  renderPack(state, view, ctx);
}

async function refreshPacks(state, ctx, view) {
  try {
    const d = await call(ctx, '/api/proof/packs');
    state.packs = d.packs || [];
  } catch (err) {
    state.packs = [];
  }
  for (const pk of state.packs) {
    if (pk.result && !state.results[pk.job_id]) state.results[pk.job_id] = pk.result;
  }
  renderPack(state, view, ctx);
  await fillPackDetails(state, ctx, view);
}

/* The list of earlier packs may come without their details (file count, size,
 * fingerprint). Look those up, a few at a time, so a card never reads "— (—)". */
async function fillPackDetails(state, ctx, view) {
  const need = listablePacks(state.packs, state.gone)
    .filter((pk) => pk.status === 'done' && !state.results[pk.job_id])
    .slice(0, DETAIL_FETCH_MAX);
  if (!need.length) return;
  let changed = false;
  for (const pk of need) {
    if (!alive) return;
    try {
      const job = await call(ctx, `/api/proof/packs/${pk.job_id}`);
      if (job && job.result) { state.results[pk.job_id] = job.result; changed = true; }
    } catch { /* details are a nicety; the card still shows when it was built */ }
  }
  if (changed && alive) renderPack(state, view, ctx);
}

async function refreshGlobal(state, ctx, view) {
  if (!ctx.user || ctx.user.role !== 'admin') return;
  try {
    state.global = await call(ctx, '/api/proof/admin/chain');
  } catch (err) {
    state.global = null;
  }
  renderGlobal(state, view);
}

async function fetchProof(state, ctx, view, seq) {
  try {
    state.proof = await call(ctx, `/api/proof/proof/${seq}`);
  } catch (err) {
    state.proof = { error: true, seq, message: degradeMessage(err) };
  }
  renderAnchors(state, view, ctx);
  // the proof opens on the anchors tab: go there, whichever tab asked for it
  if (view.selectTab) view.selectTab('anchors');
  if (view.proofCard && typeof view.proofCard.focus === 'function') {
    try { view.proofCard.focus({ preventScroll: false }); } catch { /* stub */ }
  }
}

/* ------------------------------------------------------------------ view */
function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-proof stack' });

  root.appendChild(h('div', { class: 'page-head cluster' },
    h('h1', null, 'Proof & integrity'),
    h('p', { class: 'muted' }, INTRO)));

  view.globalBox = h('div', { class: 'cluster' });
  root.appendChild(view.globalBox);

  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const defs = [['audit', 'Who touched my data'], ['anchors', 'Anchor proofs'],
                ['pack', 'Evidence pack']];
  view.tabBtns = {};
  for (const [id, label] of defs) {
    const b = h('button', {
      class: 'tab', type: 'button', role: 'tab',
      'aria-selected': id === state.tab ? 'true' : 'false',
    }, label);
    b.addEventListener('click', () => view.selectTab(id));
    view.tabBtns[id] = b;
    tabs.appendChild(b);
  }
  view.selectTab = (id) => {
    state.tab = id;
    for (const [oid, ob] of Object.entries(view.tabBtns)) {
      ob.setAttribute('aria-selected', oid === id ? 'true' : 'false');
    }
    setHidden(view.auditPanel, id !== 'audit');
    setHidden(view.anchorsPanel, id !== 'anchors');
    setHidden(view.packPanel, id !== 'pack');
  };
  root.appendChild(tabs);

  view.auditPanel = h('section', { class: 'stack', role: 'tabpanel' });
  view.anchorsPanel = h('section', { class: 'stack', role: 'tabpanel', hidden: '' });
  view.packPanel = h('section', { class: 'stack', role: 'tabpanel', hidden: '' });
  root.appendChild(view.auditPanel);
  root.appendChild(view.anchorsPanel);
  root.appendChild(view.packPanel);

  target.appendChild(root);
  view.root = root;
  renderAudit(state, view, ctx);
  renderAnchors(state, view, ctx);
  renderPack(state, view, ctx);
  renderGlobal(state, view);
  return view;
}

function setHidden(node, flag) {
  if (flag) node.setAttribute('hidden', '');
  else node.removeAttribute('hidden');
}

/* ----------------------------------------------------------------- audit */
function field(label, control) {
  return h('label', { class: 'field p-field' }, h('span', null, label), control);
}

function renderAudit(state, view, ctx) {
  const p = view.auditPanel;
  if (!p) return;
  el.clear(p);
  p.appendChild(h('p', { class: 'muted p-intro' }, TAB_INTRO.audit));
  if (state.degradedAudit) p.appendChild(ui.degraded(state.degradedAudit));

  const cb = chainBadge(state.chain);
  if (cb) {
    p.appendChild(h('div', { class: 'cluster' },
      ui.badge(cb.text, cb.tone),
      gapsNote(state.chain)
        ? h('span', { class: 'muted' }, gapsNote(state.chain))
        : null));
  }

  // filters
  const kindSel = h('select', { class: 'select', 'aria-label': 'Filter by area' },
    h('option', { value: '' }, 'All areas'));
  // in the order of the names people read ("Care watch" beside "Care team"), not of the server's own words
  const byName = [...state.domains].sort((a, b) => domainLabel(a).localeCompare(domainLabel(b)));
  for (const d of byName) {
    const o = h('option', { value: d }, domainLabel(d));
    if (state.filters.kind === d) o.setAttribute('selected', '');
    kindSel.appendChild(o);
  }
  if (state.filters.kind && !state.domains.includes(state.filters.kind)) {
    const o = h('option', { value: state.filters.kind }, domainLabel(state.filters.kind));
    o.setAttribute('selected', '');
    kindSel.appendChild(o);
  }
  kindSel.value = state.filters.kind || '';
  kindSel.addEventListener('change', () => {
    state.filters.kind = kindSel.value;
    refreshAudit(state, ctx, view);
  });
  const actorSel = h('select', { class: 'select', 'aria-label': 'Filter by who did it' },
    h('option', { value: '' }, 'Anyone'),
    h('option', { value: 'me' }, 'Only me'),
    h('option', { value: 'others' }, 'Only other people'));
  if (state.filters.actor) {
    for (const o of actorSel.childNodes) {
      if (o.getAttribute && o.getAttribute('value') === state.filters.actor) {
        o.setAttribute('selected', '');
      }
    }
  }
  actorSel.value = state.filters.actor || '';
  actorSel.addEventListener('change', () => {
    state.filters.actor = actorSel.value;
    refreshAudit(state, ctx, view);
  });
  const fromIn = h('input', { class: 'input', type: 'date',
    'aria-label': 'From date', value: state.filters.from });
  fromIn.addEventListener('change', () => {
    state.filters.from = fromIn.value;
    refreshAudit(state, ctx, view);
  });
  const toIn = h('input', { class: 'input', type: 'date',
    'aria-label': 'To date', value: state.filters.to });
  toIn.addEventListener('change', () => {
    state.filters.to = toIn.value;
    refreshAudit(state, ctx, view);
  });
  p.appendChild(h('div', { class: 'p-filters' },
    field('Area', kindSel), field('Who', actorSel),
    field('From', fromIn), field('To', toIn)));

  if (!state.events.length) {
    const f = state.filters;
    const filtered = f.kind || f.actor || f.from || f.to;
    if (filtered && !state.degradedAudit) {
      const clear = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Clear filters');
      clear.addEventListener('click', () => {
        state.filters = { kind: '', actor: '', from: '', to: '' };
        refreshAudit(state, ctx, view);
      });
      p.appendChild(ui.emptyState('Nothing matches these filters',
        'Try a wider date range or a different area.', clear));
    } else {
      p.appendChild(ui.emptyState(
        'No audit events for you yet',
        'Lines appear here as soon as anything happens in your account.',
      ));
    }
    return;
  }

  const table = h('table', { class: 'table p-audit' },
    h('thead', null, h('tr', null,
      h('th', { scope: 'col' }, 'No.'),
      h('th', { scope: 'col' }, 'When'),
      h('th', { scope: 'col' }, 'What happened'),
      h('th', { scope: 'col' }, 'Who'),
      h('th', { scope: 'col' }, 'Anchor'))),
    h('tbody', null, ...state.events.map((e) => h('tr', null,
      h('td', { class: 'mono p-c-seq' }, `#${e.seq}`),
      h('td', { class: 'p-c-when' }, ui.fmtDate(e.ts)),
      h('td', { class: 'p-c-what', title: e.action }, rowLabel(e)),
      h('td', { class: 'p-c-who' }, rowActor(e)),
      h('td', { class: 'p-c-anchor' }, isProofDownloadable(e)
        ? proofLink(state, ctx, view, e.seq)
        : h('span', { class: 'muted', title: 'This entry will be covered by the next anchor' }, 'waiting')),
    ))));
  p.appendChild(table);

  if (state.hasMore && state.nextBefore) {
    const more = h('button', { class: 'btn', type: 'button' }, 'Show older entries');
    more.addEventListener('click', () => {
      refreshAudit(state, ctx, view, state.nextBefore);
    });
    p.appendChild(more);
  }
}

function proofLink(state, ctx, view, seq) {
  const b = h('button', { class: 'btn btn-quiet', type: 'button',
    'aria-label': `Show the proof for entry ${seq}` }, `Proof #${seq}`);
  b.addEventListener('click', () => fetchProof(state, ctx, view, seq));
  return b;
}

/* --------------------------------------------------------------- anchors */
function renderAnchors(state, view, ctx) {
  const p = view.anchorsPanel;
  if (!p) return;
  el.clear(p);
  view.proofCard = null;
  p.appendChild(h('p', { class: 'muted p-intro' }, anchorsIntro(state.anchorsView)));
  if (state.degradedAnchors) p.appendChild(ui.degraded(state.degradedAnchors));
  if (state.proof) {
    view.proofCard = proofCard(state, view, ctx);
    p.appendChild(view.proofCard);
  }

  const a = state.anchorsView;
  if (!a) return;
  if (a.available === false) {
    p.appendChild(h('div', { title: String(a.reason || '') }, ui.degraded(
      'Anchoring is not switched on for this server, so there are no anchors or proofs yet. Your log is still checked for tampering every time you open this page.')));
  } else {
    const chips = anchorsSummary(a).map((c) =>
      h('span', { class: 'chip p-chip' }, `${c.label}: `, h('strong', null, c.value)));
    p.appendChild(h('div', { class: 'cluster', role: 'status' }, ...chips));
    if (a.dev_mode) {
      p.appendChild(h('p', { class: 'callout honest p-dev' },
        'Test mode: on this server anchors are made but not published to the public blockchain, so outsiders cannot check them.'));
    }
  }

  const cps = (a && a.checkpoints) || [];
  if (!cps.length && a.available !== false) {
    p.appendChild(ui.emptyState(
      'No anchor covers your entries yet',
      'Anchors are made on a schedule. Your newest entries will be sealed by the next one; nothing is needed from you.',
    ));
  }
  for (const cp of cps) {
    const chip = anchorStatusChip(cp.status, cp.txid, cp.mode);
    const seqLinks = h('div', { class: 'cluster p-seqs' });
    const seqs = (cp.my_provable_seqs || []).slice(0, 50);
    for (const s of seqs) seqLinks.appendChild(proofLink(state, ctx, view, s));
    if ((cp.my_provable_seqs || []).length > 50) {
      seqLinks.appendChild(h('span', { class: 'muted' },
        `+${cp.my_provable_seqs.length - 50} more`));
    }
    p.appendChild(h('div', { class: 'card stack p-card' },
      h('div', { class: 'cluster' },
        h('strong', null, `Anchor #${cp.id}`),
        ui.badge(chip.text, chip.tone)),
      h('dl', { class: 'p-kvs' },
        dtdd('Covers', anchorRangeText(cp)),
        dtdd('Your entries in it', `${cp.my_events} (first #${cp.my_first_seq}, last #${cp.my_last_seq})`),
        dtdd('Fingerprint (Merkle root)', h('span', { class: 'mono' }, cp.root_hex)),
        dtdd('Made', ui.fmtDate(cp.created))),
      cp.txid ? dtdd('Public transaction', h('span', { class: 'mono' }, cp.txid)) : null,
      seqLinks.childNodes.length ? h('div', { class: 'stack' },
        h('span', { class: 'muted' }, 'Proofs for your entries in this anchor:'), seqLinks) : null));
  }

  p.appendChild(h('div', { class: 'stack p-verifiers' },
    h('h2', { class: 'p-subhead' }, 'Checking a proof without BALM'),
    h('p', { class: 'muted' },
      'For whoever checks your proof — often someone technical. These two small programs run on any computer with Python, with no internet connection and no BALM account.'),
    h('div', { class: 'cluster' },
      h('a', { class: 'btn btn-quiet', href: '/api/proof/verifier?which=proof',
               download: 'verify_proof.py' }, '↓ Proof checker (verify_proof.py)'),
      h('a', { class: 'btn btn-quiet', href: '/api/proof/verifier',
               download: 'verify_pack.py' }, '↓ Pack checker (verify_pack.py)'))));
}

function dtdd(t, v) {
  return h('div', { class: 'p-kv' },
    h('dt', { class: 'muted' }, t), h('dd', null, v));
}

function proofCard(state, view, ctx) {
  const pr = state.proof;
  const card = h('div', { class: 'card stack p-card p-proofcard', tabindex: '-1' });
  if (pr.error) {
    card.appendChild(h('div', { class: 'cluster' },
      ui.badge(`No proof for entry #${pr.seq} yet`, 'hold'),
      h('span', { class: 'muted' }, pr.message)));
  } else {
    card.appendChild(h('div', { class: 'cluster' },
      ui.badge(`Proof for entry #${pr.seq}`, 'pass'),
      h('a', {
        class: 'btn btn-primary',
        href: `/api/proof/proof/${pr.seq}?download=1`,
        download: `balm-proof-${pr.seq}.json`,
      }, '↓ Download the proof file'),
      h('span', { class: 'muted' },
        `position ${pr.leaf_index + 1} of ${pr.tree_size} in its anchor, fingerprint `,
        h('span', { class: 'mono' }, shortHash(pr.root)))));
    card.appendChild(h('p', { class: 'muted' }, 'How to check it (for the person verifying):'));
    card.appendChild(h('pre', { class: 'panel mono p-proof' },
      (pr.verify_instructions || '').trim()));
  }
  const close = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Close');
  close.addEventListener('click', () => { state.proof = null; renderAnchors(state, view, ctx); });
  card.appendChild(close);
  return card;
}

/* ------------------------------------------------------------------ pack */
function renderPack(state, view, ctx) {
  const p = view.packPanel;
  if (!p) return;
  el.clear(p);
  p.appendChild(h('p', { class: 'muted p-intro' }, TAB_INTRO.pack));
  if (state.degradedPack) p.appendChild(ui.degraded(state.degradedPack));

  const records = packableRecords(state.records);
  const stats = selectionStats(records, state.selected);
  const nothing = stats.count === 0 && !state.includeAudit;
  const selCount = h('span', { class: 'muted', role: 'status' },
    selectionLine(stats, state.includeAudit));
  const buildBtn = h('button', {
    class: 'btn btn-primary', type: 'button',
    disabled: stats.warning || nothing || state.activeJob ? '' : null,
  }, 'Build evidence pack');
  buildBtn.addEventListener('click', () => buildPack(state, ctx, view));

  const allBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Select all');
  allBtn.addEventListener('click', () => {
    state.selected = records.map((r) => r.id);
    renderPack(state, view, ctx);
  });
  const noneBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Clear');
  noneBtn.addEventListener('click', () => {
    state.selected = [];
    renderPack(state, view, ctx);
  });

  const auditCb = h('input', { type: 'checkbox', id: 'p-audit', class: 'p-cb' });
  if (state.includeAudit) auditCb.setAttribute('checked', '');
  auditCb.addEventListener('change', () => {
    // the live checkbox is the truth; keep its default attribute in step so
    // the box, the model and the next redraw can never disagree
    state.includeAudit = typeof auditCb.checked === 'boolean' ? auditCb.checked : !state.includeAudit;
    if (state.includeAudit) auditCb.setAttribute('checked', '');
    else auditCb.removeAttribute('checked');
    renderPack(state, view, ctx);
  });

  p.appendChild(h('h2', { class: 'p-subhead' }, '1. Pick what goes in'));
  p.appendChild(h('label', { class: 'cluster p-auditopt', for: 'p-audit' }, auditCb,
    h('span', null, 'Include my activity log ',
      h('span', { class: 'muted' }, '(recommended — it is what proves who touched these files)'))));

  if (!records.length) {
    p.appendChild(ui.emptyState(
      'No records to pack yet',
      'Add records in your other cards first. Any file you have stored can go in a pack.',
    ));
  } else {
    p.appendChild(h('div', { class: 'cluster' }, allBtn, noneBtn));
    const list = h('div', { class: 'p-records', role: 'group', 'aria-label': 'Files you can include' });
    for (const r of records) {
      const cb = h('input', { type: 'checkbox', class: 'p-cb',
        'aria-label': `Include ${r.name}` });
      if (state.selected.includes(r.id)) cb.setAttribute('checked', '');
      cb.addEventListener('change', () => {
        state.selected = toggleSelection(state.selected, r.id);
        renderPack(state, view, ctx);
      });
      list.appendChild(h('label', { class: 'p-rec' }, cb,
        h('span', { class: 'grow p-rec-name' }, r.name, ' ',
          h('span', { class: 'muted' }, `(${recordKindLabel(r.kind)})`)),
        h('span', { class: 'muted p-rec-size' }, fmtBytes(r.size)),
        h('span', { class: 'muted mono p-rec-hash', title: `Fingerprint (SHA-256): ${r.sha256 || ''}` },
          shortHash(r.sha256, 8))));
    }
    p.appendChild(list);
  }

  p.appendChild(h('h2', { class: 'p-subhead' }, '2. Build it'));
  if (stats.warning) {
    p.appendChild(ui.badge(stats.warning, 'fail'));
  }
  p.appendChild(h('div', { class: 'cluster' }, buildBtn, selCount));

  // the pack being built, then every pack still on the server (newest first)
  if (state.activeJob) p.appendChild(jobCard(state, ctx, view, state.activeJob, true));
  const packs = listablePacks(state.packs, state.gone);
  const shown = new Set(packs.map((j) => j.job_id));
  // a pack that just finished shows at once, even if the list has not caught up
  if (state.lastJob && !shown.has(state.lastJob.job_id) && !state.gone.has(state.lastJob.job_id)) {
    packs.unshift(state.lastJob);
  }
  if (packs.length) {
    p.appendChild(h('h2', { class: 'p-subhead p-yearhead' }, 'Your packs'));
    for (const job of packs) p.appendChild(jobCard(state, ctx, view, job, false));
  }
}

function jobCard(state, ctx, view, job, isActive) {
  const st = packStateView(job);
  const card = h('div', { class: 'card stack p-card' });
  const res = job.result || state.results[job.job_id] || null;
  const when = (res && res.generated) || job.created;
  card.appendChild(h('div', { class: 'cluster' },
    h('strong', { title: job.job_id }, isActive ? 'Building your pack…'
      : (when ? `Pack built ${ui.fmtDate(when)}` : 'Evidence pack')),
    ui.badge(st.label, st.tone)));
  if (job.status === 'running' || job.status === 'queued') {
    card.appendChild(h('progress', { class: 'p-progress', max: '100',
      value: String(job.progress ?? 0), 'aria-label': 'Building the pack' }));
    card.appendChild(h('span', { class: 'muted' }, 'This usually takes a few seconds.'));
  }
  if (job.status === 'failed') {
    card.appendChild(h('span', { class: 'muted', title: String(job.error || '') },
      'This pack could not be built. Nothing was changed; you can build it again.'));
    // nothing was built, so there is nothing to erase: the card just goes
    // (the server no longer lists packs that could not be built)
    const remove = h('button', { class: 'btn btn-quiet', type: 'button',
      'aria-label': 'Remove this pack that could not be built from the list' }, 'Remove');
    remove.addEventListener('click', () => {
      state.gone.add(job.job_id);
      if (state.lastJob && state.lastJob.job_id === job.job_id) state.lastJob = null;
      renderPack(state, view, ctx);
    });
    card.appendChild(h('div', { class: 'cluster' }, remove));
  }
  if (job.status !== 'done') return card;

  if (res) {
    card.appendChild(h('dl', { class: 'p-kvs' },
      dtdd('Files', `${res.n_files ?? '—'} (${fmtBytes(res.total_bytes)})`),
      res.manifest_sha256
        ? dtdd('Fingerprint of the file list (SHA-256)', h('span', { class: 'mono' }, res.manifest_sha256))
        : null));
  }
  if (st.canDownload && !job.downloaded) {
    const dl = h('button', { class: 'btn btn-primary', type: 'button' },
      '↓ Download the pack (one time only)');
    dl.addEventListener('click', () => downloadPack(state, ctx, view, job, res));
    card.appendChild(h('div', { class: 'cluster' }, dl,
      h('span', { class: 'muted' }, 'It can be downloaded once. Keep the file somewhere safe.')));
  } else if (job.downloaded) {
    card.appendChild(h('span', { class: 'muted' },
      'You downloaded this pack. That copy is yours; the server will not hand it out again.'));
  }
  const del = h('button', { class: 'btn btn-danger', type: 'button' },
    'Delete this pack');
  del.addEventListener('click', () => deletePack(state, ctx, view, job));
  card.appendChild(h('div', { class: 'cluster' }, del));
  return card;
}

/* The one-time zip is fetched here, not followed as a link: a refused download
 * (already taken, or deleted) is explained in words instead of saving an error
 * page under the pack's file name. */
async function downloadPack(state, ctx, view, job, res) {
  const href = job.download_href || `/api/proof/packs/${job.job_id}?download=1`;
  let resp = null;
  try {
    resp = await fetch(href, { credentials: 'same-origin' });
  } catch {
    ui.toast('The download did not start. Check your connection and try again.', 'fail');
    return;
  }
  if (!alive) return;
  if (!resp.ok) {
    if (resp.status === 404) {
      state.gone.add(job.job_id);
      ui.toast('This pack is no longer on the server — it was already downloaded or deleted. Build a new one.', 'fail');
    } else {
      ui.toast('The pack could not be downloaded just now. Please try again.', 'fail');
    }
    await refreshPacks(state, ctx, view);
    return;
  }
  const blob = await resp.blob();
  if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.setAttribute('href', url);
    a.setAttribute('download', (res && res.filename) || 'balm-evidence-pack.zip');
    if (typeof a.click === 'function') a.click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }
  job.downloaded = true;
  ui.toast('Pack downloaded. Keep the file safe — it cannot be downloaded again.', 'pass');
  if (alive) await refreshPacks(state, ctx, view);
}

async function buildPack(state, ctx, view) {
  try {
    const d = await call(ctx, '/api/proof/packs', {
      method: 'POST', body: packPayload(state.selected, state.includeAudit),
    });
    state.activeJob = { job_id: d.job_id, status: 'queued', progress: 0 };
    pollJob(state, ctx, view, d.job_id);
  } catch (err) {
    ui.toast(degradeMessage(err), 'fail');
  }
  renderPack(state, view, ctx);
}

function pollJob(state, ctx, view, jobId) {
  if (pollTimer) clearTimeout(pollTimer);
  const tick = async () => {
    if (!alive) return;
    try {
      const job = await call(ctx, `/api/proof/packs/${jobId}`);
      state.activeJob = Object.assign({ job_id: jobId }, job);
      if (job.status === 'queued' || job.status === 'running') {
        renderPack(state, view, ctx);
        pollTimer = setTimeout(tick, 500);
      } else {
        state.activeJob = null;
        state.lastJob = Object.assign({ job_id: jobId }, job);
        if (job.result) state.results[jobId] = job.result;
        if (job.status === 'done') state.selected = [];
        refreshPacks(state, ctx, view);
        ui.toast(job.status === 'done' ? 'Your evidence pack is ready to download' : 'The pack could not be built',
                 job.status === 'done' ? 'pass' : 'fail');
      }
    } catch (err) {
      state.activeJob = null;
      renderPack(state, view, ctx);
    }
  };
  pollTimer = setTimeout(tick, 250);
}

async function deletePack(state, ctx, view, job) {
  const okGo = await ui.confirmDialog({
    title: 'Delete this pack?',
    body: 'The zip is erased from the server for good. Your original records are not touched, and a copy you already downloaded stays yours.',
    confirmText: 'Delete pack', danger: true,
  });
  if (!okGo) return;
  try {
    await call(ctx, `/api/proof/packs/${job.job_id}`, { method: 'DELETE' });
    // the pack is gone: take its card away now, whatever the list says next
    state.gone.add(job.job_id);
    if (state.lastJob && state.lastJob.job_id === job.job_id) state.lastJob = null;
    ui.toast('Pack deleted', 'pass');
  } catch (err) {
    // "not found" on a delete means it is already gone: stop listing it
    if (err && err.code === 'not_found') state.gone.add(job.job_id);
    ui.toast(degradeMessage(err), 'fail');
  }
  refreshPacks(state, ctx, view);
}

/* ------------------------------------------------------------ admin strip */
function renderGlobal(state, view) {
  if (!view.globalBox) return;
  el.clear(view.globalBox);
  const g = state.global;
  if (!g) return;
  const b = adminGlobalBadge(g);
  view.globalBox.appendChild(ui.badge(b.text, b.tone));
  // /api/proof/admin/chain lists the anchors newest first and has no
  // last_anchor field (only /api/proof/chain does)
  const last = g.last_anchor || (Array.isArray(g.anchors) ? g.anchors[0] : null);
  if (last && last.root_hex) {
    view.globalBox.appendChild(h('span', { class: 'muted' },
      `latest anchor covers up to entry #${last.to_seq} · fingerprint `,
      h('span', { class: 'mono' }, shortHash(last.root_hex, 16))));
  }
}
