/* BALM swarm lane — comparison and separate re-review panel (COMPARE lane).
 * Side-by-side of this review against a chosen earlier one from the same
 * account (or the linked parent of a variant), plus explicit, confirmed
 * actions to start ONE separate re-run: either with one record removed or
 * with different approved model routing — never both at once.
 * Honesty rules baked in: only real server fields are shown; a shared
 * reported deployment is stated as not independent; nothing is called cause;
 * a new review is always held for the owner's own decision.
 * Vanilla ESM; text via textContent only (h()); only opts.api for I/O. */
import { h, el } from '../../kit/balm.js';

const str = (v) => (typeof v === 'string' ? v : '');
const list = (v) => (Array.isArray(v) ? v : []);
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
const norm = (s) => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

const STATUS_TEXT = {
  held: 'held — review before release',
  released: 'released',
  running: 'running',
  queued: 'queued',
  failed: 'stopped',
  discarded: 'discarded',
};
const CHECK_TEXT = {
  supported: 'the record says this',
  partly: 'the record says part of this',
  not_supported: 'not found in the record',
  contradicted: 'the record says otherwise',
};
const SEAT_FALLBACK = {
  historian: 'Record historian', radiology: 'Radiology reviewer', labs: 'Labs reviewer',
  genetics: 'Genetics reviewer', literature: 'Literature reviewer', meds: 'Medication reviewer',
  visit: 'Visit-notes reader', integrator: 'Clinical integrator', coordinator: 'Care-visit coordinator',
  advocate: 'Devil\u2019s advocate', skeptic: 'Skeptic', grader: 'Evidence grader',
};
const PANEL_TEXT = { reason_panel: 'reasoning panel', chat_panel: 'chat panel' };

const seatLabel = (role, labels) =>
  (labels && typeof labels[role] === 'string' && labels[role])
  || SEAT_FALLBACK[role]
  || (role ? role.charAt(0).toUpperCase() + role.slice(1).replace(/_/g, ' ') : 'reviewer');

const statusText = (s) => STATUS_TEXT[s] || str(s).replace(/_/g, ' ') || 'unknown';

/* ---------------------------------------------------------------- variant body */

/** Build the exact POST body for one separate re-run.
 *  Either remove one record ({excludeId, profile:'standard'}) or route the
 *  same sources through a different approved panel — never both. Throws on
 *  any mix, on 'standard' without an exclusion, and on unknown profiles. */
export function variantBody(choice) {
  const c = obj(choice);
  const profile = str(c.profile);
  const hasEx = c.excludeId !== null && c.excludeId !== undefined && c.excludeId !== '';
  if (!profile) throw new TypeError('variant: choose a profile (standard, reason_panel or chat_panel)');
  if (profile !== 'standard' && !Object.hasOwn(PANEL_TEXT, profile)) {
    throw new TypeError(`variant: unknown profile "${profile}"`);
  }
  if (hasEx && profile !== 'standard') throw new TypeError('variant: cannot mix removing a record with changing the model panel');
  if (!hasEx && profile === 'standard') throw new TypeError('variant: standard needs one record to exclude');
  if (profile === 'standard') return { confirm: true, exclude_id: String(c.excludeId), profile: 'standard' };
  return { confirm: true, profile };
}

/* ---------------------------------------------------------------- pure VM */

function recordsOf(run) {
  return list(run?.records).filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null)
    .map((r) => ({ id: String(r.id), title: str(r.title) || '(record with no title)', card: str(r.card) }));
}

function claimsOf(run) {
  return list(run?.claims).filter((c) => c && typeof c === 'object').map((c) => ({
    agent: str(c.agent), text: str(c.text), stance: str(c.stance), grade: str(c.grade),
    check: str(c.check), quoteCheck: str(c.quote_check), cites: list(c.cites).map(String),
  })).filter((c) => c.text);
}

function checksOf(run) {
  const out = { supported: 0, partly: 0, not_supported: 0, contradicted: 0, quote_missing: 0 };
  for (const c of claimsOf(run)) {
    if (Object.hasOwn(CHECK_TEXT, c.check)) out[c.check] += 1;
    if (c.quoteCheck === 'not_found') out.quote_missing += 1;
  }
  return out;
}

function gapsOf(run) {
  const seen = new Set();
  const out = [];
  for (const g of [...list(obj(run?.synthesis).gaps), ...list(obj(run?.plan).gaps)]) {
    if (typeof g !== 'string' || !g.trim()) continue;
    const k = norm(g);
    if (!k || seen.has(k)) continue;
    seen.add(k);
    out.push(g);
  }
  return out;
}

function leadingOf(run) {
  return list(obj(run?.differential).rows).filter((r) => r && typeof r === 'object'
    && str(r.explanation) && r.standing === 'leading').map((r) => String(r.explanation));
}

function openIssuesOf(run) {
  return list(run?.issues).filter((i) => i && typeof i === 'object' && str(i.title) && i.status !== 'resolved')
    .map((i) => String(i.title));
}

function modelRows(run) {
  return list(obj(run?.chronicle).models).filter((m) => m && typeof m === 'object' && typeof m.role === 'string' && m.role)
    .map((m) => ({
      role: String(m.role), model: str(m.model), model_id: str(m.model_id),
      fallback_from: str(m.fallback_from), calls: Number(m.calls || 0),
    }));
}

const rowKnown = (m) => Boolean(m?.model_id);
const rowsMatch = (x, y) => x && y && ((x.model_id && y.model_id) ? x.model_id === y.model_id : Boolean(x.model && y.model && x.model === y.model));

function splitByNorm(a, b) {
  const aSet = new Set(a.map(norm));
  const bSet = new Set(b.map(norm));
  const shared = a.filter((x) => bSet.has(norm(x)));
  return { shared, onlyA: a.filter((x) => !bSet.has(norm(x))), onlyB: b.filter((x) => !aSet.has(norm(x))) };
}

/** The whole side-by-side model, built only from fields the server sent.
 *  Never claims cause, never claims independence: identical reported
 *  deployments are surfaced as such; missing ones are reported as unknown. */
export function compareVM(a, b, labels) {
  const A = obj(a); const B = obj(b);
  const recsA = recordsOf(A); const recsB = recordsOf(B);
  const idsA = new Set(recsA.map((r) => r.id)); const idsB = new Set(recsB.map((r) => r.id));
  const claimsA = claimsOf(A); const claimsB = claimsOf(B);
  const normsB = new Set(claimsB.map((c) => norm(c.text)));
  const normsSeenShared = new Set();
  const sharedClaims = [];
  const onlyA = [];
  for (const c of claimsA) {
    const k = norm(c.text);
    if (normsB.has(k)) {
      if (!normsSeenShared.has(k)) { normsSeenShared.add(k); sharedClaims.push({ text: c.text, labels: [] }); }
      const row = sharedClaims.find((s) => norm(s.text) === k);
      const lab = seatLabel(c.agent, labels);
      if (!row.labels.includes(lab)) row.labels.push(lab);
    } else onlyA.push({ ...c, label: seatLabel(c.agent, labels) });
  }
  const onlyB = claimsB.filter((c) => !new Set(claimsA.map((x) => norm(x.text))).has(norm(c.text)))
    .map((c) => ({ ...c, label: seatLabel(c.agent, labels) }));

  const gapsA = gapsOf(A); const gapsB = gapsOf(B);
  const explA = leadingOf(A); const explB = leadingOf(B);
  const issA = openIssuesOf(A); const issB = openIssuesOf(B);

  const rowsA = modelRows(A); const rowsB = modelRows(B);
  const byRoleA = new Map(rowsA.map((m) => [m.role, m]));
  const byRoleB = new Map(rowsB.map((m) => [m.role, m]));
  const sameDeployments = [];
  const roles = new Set();
  for (const m of rowsA) roles.add(m.role);
  for (const c of claimsA) if (c.agent) roles.add(c.agent);
  for (const r of list(A.roster)) if (r && typeof r === 'object' && r.role) roles.add(String(r.role));
  for (const m of rowsB) roles.add(m.role);
  for (const c of claimsB) if (c.agent) roles.add(c.agent);
  for (const r of list(B.roster)) if (r && typeof r === 'object' && r.role) roles.add(String(r.role));
  const unknownRoles = [];
  for (const role of roles) {
    const a=rowsA.filter(m=>m.role===role), b=rowsB.filter(m=>m.role===role);
    const x=a.find(m=>rowKnown(m)&&b.some(n=>n.model_id===m.model_id)) || byRoleA.get(role);
    const y=b.find(m=>rowKnown(m)&&m.model_id===x?.model_id) || byRoleB.get(role);
    if (rowKnown(x) && rowKnown(y)) {
      if (rowsMatch(x, y) && !sameDeployments.some((s) => s.role === role)) {
        sameDeployments.push({ role, label: seatLabel(role, labels), model: x.model, model_id: x.model_id });
      }
    } else if (!rowKnown(x) || !rowKnown(y)) {
      if (!unknownRoles.includes(role)) unknownRoles.push(role);
    }
  }

  const qA = str(A.question); const qB = str(B.question);
  return {
    questionA: qA, questionB: qB, sameQuestion: Boolean(qA && qB && qA === qB),
    statusA: str(A.status), statusB: str(B.status),
    statusTextA: statusText(A.status), statusTextB: statusText(B.status),
    sameScope: idsA.size>0 && idsA.size === idsB.size && [...idsA].every((i) => idsB.has(i)),
    records: {
      shared: recsA.filter((r) => idsB.has(r.id)),
      onlyA: recsA.filter((r) => !idsB.has(r.id)),
      onlyB: recsB.filter((r) => !idsA.has(r.id)),
    },
    claims: { shared: sharedClaims, onlyA, onlyB },
    checks: { a: checksOf(A), b: checksOf(B) },
    gaps: splitByNorm(gapsA, gapsB),
    explanations: splitByNorm(explA, explB),
    issues: splitByNorm(issA, issB),
    uncertainty: {
      dissentA: claimsA.filter((c) => c.stance === 'dissent').length,
      dissentB: claimsB.filter((c) => c.stance === 'dissent').length,
      lowGradeA: claimsA.filter((c) => c.grade === 'low').length,
      lowGradeB: claimsB.filter((c) => c.grade === 'low').length,
    },
    models: { rowsA, rowsB, sameDeployments, unknownRoles, roles: [...roles] },
  };
}

/* ---------------------------------------------------------------- rendering */

const add = (parent, child) => { if (child) parent.appendChild(child); return child; };
function chip(text, cls) { return h('span', { class: `chip cmp-chip${cls ? ` ${cls}` : ''}` }, text); }
function line(text, cls) { return h('p', { class: cls || 'cmp-line' }, text); }

function splitList(title, split, nameA, nameB) {
  const box = h('div', { class: 'cmp-split-block' }, h('h4', null, title));
  const mk = (label, items, key) => {
    if (!items.length) return null;
    return h('div', { class: 'cmp-col', 'data-side': key },
      h('h5', { class: 'muted' }, label),
      h('ul', { class: 'cmp-list' }, items.map((t) => h('li', null, t))));
  };
  add(box, mk('both reviews', split.shared, 'shared'));
  add(box, mk(nameA, split.onlyA, 'a'));
  add(box, mk(nameB, split.onlyB, 'b'));
  if (!split.shared.length && !split.onlyA.length && !split.onlyB.length) box.appendChild(line('None reported.', 'muted'));
  return box;
}

function checkLine(checks) {
  const parts = [];
  for (const key of ['supported', 'partly', 'not_supported', 'contradicted']) {
    if (checks[key]) parts.push(`${checks[key]} ${CHECK_TEXT[key]}${checks[key] === 1 ? '' : ' (claims)'}`);
  }
  if (checks.quote_missing) parts.push(`${checks.quote_missing} claimed words not found in the record`);
  return parts.length ? parts.join('; ') : 'no record checks reported';
}

function renderCompareInto(container, run, other, labels) {
  el.clear(container);
  const vm = compareVM(run, other, labels);
  const nameA = 'This review';
  const nameB = 'The other review';
  const head = (which, r, q, st) => h('div', { class: 'cmp-head-col' },
    h('h4', null, which),
    h('p', { class: 'cmp-question' }, q || 'no question recorded'),
    h('p', null, chip(st, st.startsWith('held') ? 'hold' : st === 'released' ? 'pass' : '')));
  const side = h('div', { id: 'cmp-side-by-side', class: 'cmp-side' },
    h('div', { class: 'cmp-heads' }, head(nameA, run, vm.questionA, vm.statusTextA), head(nameB, other, vm.questionB, vm.statusTextB)),
    line(vm.sameQuestion ? 'Same question as the earlier review.'
      : 'Different questions — differences below may follow from asking something different.', 'cmp-scope'),
    line(vm.sameScope ? 'Same records were chosen for both.'
      : 'Different records were chosen — support below cannot be read as a change in the record itself.', 'cmp-scope'));

  const recBlock = (title, items, key) => items.length
    ? h('div', { class: 'cmp-col', 'data-side': key }, h('h5', { class: 'muted' }, title),
      h('ul', { class: 'cmp-list' }, items.map((r) => h('li', null, r.title, r.id ? chip(`record ${r.id}`, 'num') : null))))
    : null;
  const recs = h('div', { class: 'cmp-split-block' }, h('h4', null, 'Records'));
  add(recs, recBlock('used by both', vm.records.shared, 'shared'));
  add(recs, recBlock('only in this review', vm.records.onlyA, 'a'));
  add(recs, recBlock('only in the other', vm.records.onlyB, 'b'));
  if (!vm.records.shared.length && !vm.records.onlyA.length && !vm.records.onlyB.length) recs.appendChild(line('No records listed on either side.', 'muted'));
  side.appendChild(recs);

  const sup = h('div', { class: 'cmp-split-block' }, h('h4', null, 'What the reviews support'));
  if (vm.claims.shared.length) sup.appendChild(h('div', { class: 'cmp-col' }, h('h5', { class: 'muted' }, 'said by both'),
    h('ul', { class: 'cmp-list' }, vm.claims.shared.map((c) => h('li', null, c.text, ' ', chip(c.labels.join(', ')))))));
  const uniq = (label, claims) => claims.length
    ? h('div', { class: 'cmp-col', 'data-side': 'uniq' }, h('h5', { class: 'muted' }, label),
      h('ul', { class: 'cmp-list' }, claims.map((c) => h('li', null, c.text, ' ', chip(c.label),
        CHECK_TEXT[c.check] ? chip(CHECK_TEXT[c.check], c.check === 'supported' ? 'pass' : c.check === 'partly' ? 'hold' : 'fail') : null,
        c.quoteCheck === 'not_found' ? chip('quoted words not in the record', 'fail') : null))))
    : null;
  add(sup, uniq('only this review', vm.claims.onlyA));
  add(sup, uniq('only the other review', vm.claims.onlyB));
  if (!vm.claims.shared.length && !vm.claims.onlyA.length && !vm.claims.onlyB.length) sup.appendChild(line('No kept claims on either side.', 'muted'));
  side.appendChild(sup);

  side.appendChild(h('div', { class: 'cmp-split-block' }, h('h4', null, 'Record checks'),
    line(`${nameA}: ${checkLine(vm.checks.a)}`), line(`${nameB}: ${checkLine(vm.checks.b)}`)));
  side.appendChild(splitList('Missing evidence the reviews named', vm.gaps, `only ${nameA.toLowerCase()}`, `only ${nameB.toLowerCase()}`));
  side.appendChild(splitList('Leading explanations', vm.explanations, `only ${nameA.toLowerCase()}`, `only ${nameB.toLowerCase()}`));
  side.appendChild(splitList('Open issues', vm.issues, `only ${nameA.toLowerCase()}`, `only ${nameB.toLowerCase()}`));
  side.appendChild(h('div', { class: 'cmp-split-block' }, h('h4', null, 'How uncertain each review was'),
    line(`${nameA}: ${vm.uncertainty.dissentA} claim${vm.uncertainty.dissentA === 1 ? '' : 's'} challenged, ${vm.uncertainty.lowGradeA} graded low by the evidence grader.`),
    line(`${nameB}: ${vm.uncertainty.dissentB} claim${vm.uncertainty.dissentB === 1 ? '' : 's'} challenged, ${vm.uncertainty.lowGradeB} graded low by the evidence grader.`)));

  const models = h('div', { class: 'cmp-split-block cmp-models' }, h('h4', null, 'Models reported for each seat'));
  const seenRoles = new Set();
  for (const roleName of vm.models.roles) {
    if (seenRoles.has(roleName)) continue;
    seenRoles.add(roleName);
    const m = { role: roleName };
    const inA = vm.models.rowsA.find((x) => x.role === m.role);
    const inB = vm.models.rowsB.find((x) => x.role === m.role);
    const same = vm.models.sameDeployments.find((s) => s.role === m.role);
    let text;
    if (same) text = `${same.label}: same reported deployment on both reviews (${[same.model, same.model_id].filter(Boolean).join(', ')}) — not independent corroboration, at least one deployment was shared.`;
    else if (rowKnown(inA) && rowKnown(inB)) text = `${seatLabel(m.role, labels)}: different reported deployments — a difference in answers may come from the model itself, and still is not proof of independence.`;
    else text = `${seatLabel(m.role, labels)}: reported model unknown or deployment unverified. Do not count this as independent confirmation.`;
    models.appendChild(line(text));
  }
  if (!seenRoles.size) models.appendChild(line('No model was reported for any seat on either side — reported as unknown.', 'muted'));
  side.appendChild(models);

  side.appendChild(line('A side-by-side shows what differed between two reviews. It does not show what caused a difference, and the same reported deployment is not independent corroboration.', 'cmp-foot muted'));
  container.appendChild(side);
}

/* ---------------------------------------------------------------- mount */

/** mountCompare(root, run, {api, signal, openRun, labels}) → dispose().
 *  api(path,{method,body,signal}) resolves data; openRun(id) is a callback.
 *  Synchronous return; every async reply is guarded against staleness and
 *  against painting after dispose. */
export function mountCompare(root, run, opts = {}) {
  const R = obj(run);
  const api = typeof opts.api === 'function' ? opts.api : async () => { throw new Error('no api'); };
  const labels = obj(opts.labels);
  const openRun = typeof opts.openRun === 'function' ? opts.openRun : () => {};
  const runId = R.id !== undefined && R.id !== null ? String(R.id) : '';
  const parentId = obj(R.variant).parent_id ? String(obj(R.variant).parent_id) : '';
  const canVariant = (R.status === 'held' || R.status === 'released') && !['title_only','cut','exists_only'].some(k=>list(R.content?.[k]).length) && recordsOf(R).length>0 && (R.n_records==null || Number(R.n_records)===recordsOf(R).length);

  const ac = new AbortController();
  let disposed = false;
  let gen = 0; // stale-reply guard for every async paint
  let variantInFlight = false;
  const submittedKeys = new Set();

  const statusBox = h('p', { id: 'cmp-status', class: 'cmp-status', role: 'status' }, 'Loading your earlier reviews…');
  const picker = h('div', { id: 'cmp-picker', class: 'cmp-picker' });
  const bodyBox = h('div', { id: 'cmp-body', class: 'cmp-body' });
  const actionBox = h('div', { id: 'cmp-actions', class: 'cmp-actions' });

  const bannerClaims = list(R.claims).filter((c) => c && typeof c === 'object' && c.red_flag && typeof c.text === 'string' && c.text)
    .map((c) => ({ text: String(c.text) }));
  const urgent = bannerClaims.length
    ? h('div', { class: 'cmp-urgent', role: 'note' }, ...bannerClaims.map((c) => h('p', null, `A reviewer raised this as possibly urgent: “${c.text}”`)))
    : null;
  const shell = h('section', { class: 'cmp-panel sw-compare', 'aria-label': 'Compare reviews' },
    h('h2', { id: 'cmp-title' }, 'Compare this review with an earlier one'),
    urgent, statusBox, picker, bodyBox, actionBox);
  root.appendChild(shell);

  const setStatus = (msg) => { statusBox.textContent = msg || ''; };

  function pickButton(id, text, pinned) {
    const b = h('button', { type: 'button', class: 'cmp-action cmp-pick', 'data-run-id': id }, pinned ? `Linked earlier review: ${text}` : text);
    b.addEventListener('click', () => { selectRun(id); });
    return b;
  }

  async function selectRun(id) {
    const my = ++gen;
    setStatus('Loading that review…');
    el.clear(bodyBox);
    try {
      const other = await api(`/api/swarm/runs/${encodeURIComponent(id)}`, { signal: ac.signal });
      if (disposed || my !== gen) return;
      if (!other || typeof other !== 'object' || String(other.id)!==String(id) || !['held','released'].includes(other.status)) { setStatus('That reply could not be read.'); return; }
      setStatus('');
      renderCompareInto(bodyBox, R, other, labels);
    } catch {
      if (disposed || my !== gen) return;
      setStatus('Could not load that review. Nothing was changed — you can choose again.');
    }
  }

  async function loadList() {
    const my = ++gen;
    try {
      const res = await api('/api/swarm/runs', { signal: ac.signal });
      if (disposed || my !== gen) return;
      el.clear(picker);
      const runs = list(obj(res).runs);
      const cands = runs.filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null
        && String(r.id) !== runId && String(r.id) !== parentId && (r.status === 'held' || r.status === 'released'));
      if (parentId) picker.appendChild(pickButton(parentId, 'the review this one started from', true));
      for (const r of cands) {
        picker.appendChild(pickButton(String(r.id), `${str(r.question) || '(no question)'} — ${statusText(r.status)}`, false));
      }
      if (!cands.length && !parentId) setStatus('There are no earlier reviews on this account to compare yet.');
      else setStatus('');
      if (parentId) selectRun(parentId);
    } catch {
      if (disposed || my !== gen) return;
      setStatus('Could not load your earlier reviews. This page changed nothing — try again later.');
    }
  }

  /* ---- separate re-run controls (explicit, two-step, duplicate-guarded) ---- */

  function actionButton(kind, attrs, text, onPick) {
    const b = h('button', { type: 'button', class: 'cmp-action', 'data-kind': kind, ...attrs }, text);
    if (!canVariant || (kind==='exclude' && recordsOf(R).length<2)) b.setAttribute('disabled', '');
    else b.addEventListener('click', onPick);
    return b;
  }

  function renderActions() {
    el.clear(actionBox);
    actionBox.appendChild(h('h3', null, 'Start one separate review'));
    actionBox.appendChild(h('p', { class: 'muted' },
      'A separate review is a new, complete run of its own. It stays held until you decide to release it; nothing is merged into this review.'));
    if (!canVariant) {
      actionBox.appendChild(line('A finished review with its complete record selection is required.', 'cmp-hold'));
    }
    for (const r of recordsOf(R)) {
      actionBox.appendChild(actionButton('exclude', { 'data-exclude': r.id },
        `Run again without “${r.title}” (one record removed)`,
        () => openConfirm({ excludeId: r.id, profile: 'standard' },
          `Scope: one separate review of the same question without “${r.title}” (record ${r.id}). Other records may still mention it. The reviewer roster and output can change.`)));
    }
    for (const profile of ['reason_panel', 'chat_panel']) {
      actionBox.appendChild(actionButton('panel', { 'data-profile': profile },
        `Run again on the same records using the ${PANEL_TEXT[profile]} routing`,
        () => openConfirm({ profile },
          `Scope: one separate review on exactly the same records, routed through the ${PANEL_TEXT[profile]} instead. No record is removed.`)));
    }
  }

  function openConfirm(choice, scopeText) {
    if (variantInFlight) return;
    let body;
    try { body = variantBody(choice); }
    catch (e) { setStatus(`That choice is not valid: ${e.message}`); return; }
    const existing = actionBox.querySelector('#cmp-confirm');
    if (existing) existing.remove();
    const yes = h('button', { type: 'button', id: 'cmp-confirm-yes', class: 'cmp-action primary' }, 'Yes, start the separate review');
    const no = h('button', { type: 'button', id: 'cmp-confirm-no', class: 'cmp-action' }, 'Cancel');
    const panel = h('div', { id: 'cmp-confirm', class: 'cmp-confirm', role: 'alertdialog', 'aria-label': 'Confirm separate review' },
      h('h4', null, 'Confirm before anything is started'),
      line(scopeText),
      line('Cost and limits: it uses the same model budgets and time limits as any new review. Your earlier reviews are not touched.'),
      line('The new review is held for your own decision — nothing is released or acted on automatically.'),
      h('div', { class: 'cmp-confirm-row' }, yes, no));
    yes.addEventListener('click', () => { if(!variantInFlight&&!submittedKeys.has(JSON.stringify(body))){yes.disabled=true;no.disabled=true;yes.textContent='Starting…';submitVariant(body);} });
    no.addEventListener('click', () => {if(!variantInFlight)panel.remove(); });
    panel.addEventListener('keydown',e=>{ if(e.key==='Escape'&&!variantInFlight)panel.remove(); });
    actionBox.appendChild(panel);no.focus?.();
  }

  async function submitVariant(body) {
    if (variantInFlight || disposed) return; // duplicate guard while one is in flight
    const key = JSON.stringify(body);
    if (submittedKeys.has(key)) return; // same exact request already started
    variantInFlight = true;
    try {
      const res = await api(`/api/swarm/runs/${encodeURIComponent(runId)}/variant`,
        { method: 'POST', body, signal: ac.signal });
      if (disposed) return;
      submittedKeys.add(key);
      const confirm = actionBox.querySelector('#cmp-confirm');
      if (confirm) confirm.remove();
      const newId = res && res.run_id !== undefined && res.run_id !== null ? String(res.run_id) : '';
      const result = h('p', { class: 'cmp-result',role:'status' },
        res?.reused ? 'This comparison was already requested. Open that review instead.' : newId ? `Another review has started. When ready, it will be held for your decision. The original is unchanged.`
          : 'A separate review has started. It is held for your decision — nothing was merged into this review.');
      if (newId) {
        const open = h('button', { type: 'button', id: 'cmp-open-new', class: 'cmp-action' }, 'Open the new review');
        open.addEventListener('click', () => { openRun(newId); });
        result.appendChild(open);
      }
      const old = actionBox.querySelector('.cmp-result');
      if (old) old.remove();
      actionBox.appendChild(result);
    } catch {
      if (disposed) return;
      const confirm = actionBox.querySelector('#cmp-confirm');
      if (confirm) confirm.remove();
      setStatus('Could not start the separate review. Check the review list before retrying; the request may already have arrived.');
    } finally {
      variantInFlight = false;
    }
  }

  if(!opts.readOnly)renderActions();
  if (runId) loadList(); else setStatus('This review has no id yet — there is nothing to compare or re-run from.');

  function dispose() {
    if (disposed) return;
    disposed = true;
    ac.abort();
    if (opts.signal) opts.signal.removeEventListener('abort', onExternalAbort);
    el.clear(root);
  }
  function onExternalAbort() {
    if (disposed) return;
    disposed = true;
    ac.abort();
    el.clear(root);
  }
  if (opts.signal) {
    if (opts.signal.aborted) onExternalAbort();
    else opts.signal.addEventListener('abort', onExternalAbort);
  }
  return dispose;
}