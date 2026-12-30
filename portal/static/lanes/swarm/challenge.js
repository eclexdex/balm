/* BALM swarm — challenge lane (static/lanes/swarm/challenge.js).
 *
 * The evidence objection view for a Health Review: a source -> claim ->
 * explanation graph with real clickable edges, an accessible textual
 * alternative, filters by issue and by claim, and a flag list of the
 * objections this run's own data justifies:
 *   unsupported · contradicted · quote_not_found · no_direct_quote ·
 *   dependent_evidence · duplicate_evidence · temporal_flag · numeric_flag ·
 *   uncovered_alternative · incomplete_text · red_flag
 *
 * Rules baked in:
 * - literal record words appear ONLY where the quote check matched;
 * - papers, chosen clinical records and derived sources (AI reads) are named
 *   apart, and sources vs people vs repeated passages are counted apart;
 * - no invented causality, no guessed contradictions, no medical directives:
 *   a flag restates what the checks found and nothing more;
 * - navigation happens only for validated /app/ links of records this review
 *   actually holds; every other cite is inert;
 * - text through the kit's h() only; no raw HTML strings, no storage, no
 *   network of any kind. */
import { h } from '../../kit/balm.js';

const str = (v) => (typeof v === 'string' ? v : '');
const list = (v) => (Array.isArray(v) ? v : []);
const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});

const ROLE_FALLBACK = {
  historian: 'Record historian', radiology: 'Radiology reviewer', labs: 'Labs reviewer',
  genetics: 'Genetics reviewer', literature: 'Literature reviewer', meds: 'Medication reviewer',
  visit: 'Visit-notes reader', integrator: 'Clinical integrator', coordinator: 'Care-visit coordinator',
  skeptic: 'Skeptic', grader: 'Evidence grader', judge: 'Comparison of the explanations',
  referee: 'Referee', advocate: "Devil's advocate",
};
const CHECK_WORDS = {
  supported: 'the record says this', partly: 'the record says part of this',
  not_supported: 'not found in the record', contradicted: 'the record says otherwise',
};
const STANDING_WORDS = { leading: 'fits best', possible: 'possible', unlikely: 'unlikely', excluded: 'ruled out' };
const ISSUE_WORDS = { resolved: 'settled', left_open: 'left open', open: 'still open' };

const DATE_RE = /\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}\/\d{1,2}\/\d{2,4}\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i;
const NUM_RE = /\d/;
const SAFE_CARD = /^[a-z][a-z0-9-]{0,31}$/;
const MAX_GRAPH_CLAIMS = 24;
const MAX_GRAPH_SOURCES = 24;
const MAX_GRAPH_ROWS = 10;

const normText = (s) => str(s).toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

/* ---------------- the view model: every objection the data justifies ---------------- */

export function challengesVM(run) {
  const raw = list(run && run.claims);
  const entries = raw.map((c, i) => ({ c, i })).filter((x) => x.c && typeof x.c === 'object' && str(x.c.text));
  const claims = entries.map(({ c, i }) => ({
    id: i,
    text: str(c.text),
    agent: str(c.agent),
    stance: str(c.stance) || 'support',
    kind: str(c.kind),
    round: str(c.round) || 'read',
    group: Number.isInteger(c.group) ? c.group : null,
    grade: str(c.grade),
    gradeNote: str(c.grade_note),
    check: str(c.check),
    checkNote: str(c.check_note),
    // the record's own words, exposed ONLY where the check matched them
    quoteText: str(c.quote) && str(c.quote_check) === 'found' ? str(c.quote) : null,
    quoteCheck: str(c.quote_check),
    wouldChange: str(c.would_change),
    redFlag: c.red_flag === true,
    to: Number.isInteger(c.to) && c.to >= 0 ? c.to : null,
    position: str(c.position),
    about: str(c.about),
    cites: list(c.cites).map(String).filter(Boolean),
  }));
  const byId = new Map(claims.map((c) => [c.id, c]));

  const records = list(run && run.records).filter((r) => r && typeof r === 'object');
  const recordById = new Map(records.map((r) => [String(r.id), r]));
  const content = obj(run && run.content);
  const diff = obj(run && run.differential);
  const rows = list(diff.rows).filter((r) => r && typeof r === 'object' && str(r.explanation)).map((r) => ({
    id: str(r.id), explanation: str(r.explanation),
    standing: Object.hasOwn(STANDING_WORDS, r.standing) ? r.standing : 'possible',
    forClaims: list(r.for_claims).filter(Number.isInteger),
    againstClaims: list(r.against_claims).filter(Number.isInteger),
  }));
  const issues = list(run && run.issues).filter((i) => i && typeof i === 'object' && str(i.title)).map((i) => ({
    id: str(i.id), title: str(i.title),
    status: Object.hasOwn(ISSUE_WORDS, i.status) ? i.status : 'open',
    claimIds: list(i.claims).filter(n=>Number.isInteger(n)&&byId.has(n)),
  }));

  /* sources vs people vs repeated passages, counted apart */
  const recSet = new Set(); const pmidSet = new Set();
  let passages = 0;
  for (const c of claims) for (const cite of c.cites) {
    passages += 1;
    if (cite.startsWith('record:')) recSet.add(cite.slice(7));
    else if (cite.startsWith('pmid:')) pmidSet.add(cite.slice(5));
  }
  const people = new Set(claims.map((c) => c.agent).filter(Boolean));
  const quoteCounts = new Map();
  for (const c of claims) if (c.quoteText) quoteCounts.set(normText(c.quoteText), (quoteCounts.get(normText(c.quoteText)) || 0) + 1);
  const repeated = [...quoteCounts.values()].filter((n) => n > 1).reduce((a, n) => a + n, 0)
    - [...quoteCounts.values()].filter((n) => n > 1).length;
  const sources = {
    records: recSet.size, papers: pmidSet.size,
    derived: list(content.reviewed_reads).filter((r) => r && typeof r === 'object').length,
    people: people.size, passages, repeated: Math.max(0, repeated),
  };

  /* the flags: each one names the data behind it and nothing invented */
  const flags = [];
  const push = (code, title, detail, claimIds, refs, tone) => {
    if (!claimIds.length && !(refs && refs.length)) return;
    flags.push({ code, title, detail, claimIds: [...new Set(claimIds)], refs: [...new Set(refs || [])], tone });
  };
  const citesOf = (ids) => ids.flatMap((i) => (byId.get(i) ? byId.get(i).cites : []));

  const supported = (c) => c.check === 'supported';
  const unsupported = claims.filter((c) => c.check === 'not_supported');
  push('unsupported', 'Not found in the record',
    'The record check did not find support for these claims in the record they cite.',
    unsupported.map((c) => c.id), citesOf(unsupported.map((c) => c.id)), 'fail');
  const contra = claims.filter((c) => c.check === 'contradicted');
  push('contradicted', 'The record says otherwise',
    'The record check found the record states the opposite of these claims.',
    contra.map((c) => c.id), citesOf(contra.map((c) => c.id)), 'fail');
  const qnf = claims.filter((c) => c.quoteCheck === 'not_found');
  push('quote_not_found', 'Quoted words not in the record',
    'The words these claims said they copied were not found in the record they cite.',
    qnf.map((c) => c.id), citesOf(qnf.map((c) => c.id)), 'fail');
  const noq = claims.filter((c) => c.cites.some((x) => x.startsWith('record:')) && !c.quoteText && !c.quoteCheck);
  push('no_direct_quote', 'No direct quote from the record',
    'These claims cite a record but copied no words from it, so the wording cannot be checked against it.',
    noq.map((c) => c.id), citesOf(noq.map((c) => c.id)), 'hold');
  const dep = claims.filter((c) => c.to !== null);
  push('dependent_evidence', 'A response to an earlier claim',
    'A reply is not a new source. Check which records each reviewer cited.',
    dep.map((c) => c.id), citesOf(dep.map((c) => c.id)), 'hold');
  const byText = new Map();
  for (const c of claims) {
    const k = normText(c.text);
    if (!k) continue;
    if (!byText.has(k)) byText.set(k, []);
    byText.get(k).push(c.id);
  }
  for (const ids of byText.values()) {
    if (ids.length > 1) push('duplicate_evidence', 'Repeated claim wording',
      'These statements use the same wording. Compare the cited sources; similar wording alone does not establish that they share an origin.',
      ids, citesOf(ids), 'hold');
  }
  const temporal = claims.filter((c) => c.quoteText && DATE_RE.test(c.quoteText) && !supported(c));
  push('temporal_flag', 'A date the check did not fully confirm',
    'These claims carry a date and the record check did not fully confirm them.',
    temporal.map((c) => c.id), citesOf(temporal.map((c) => c.id)), 'hold');
  const numeric = claims.filter((c) => c.quoteText && NUM_RE.test(c.quoteText) && !supported(c));
  push('numeric_flag', 'A number the check did not fully confirm',
    'These claims carry a number and the record check did not fully confirm it.',
    numeric.map((c) => c.id), citesOf(numeric.map((c) => c.id)), 'hold');
  for (const r of rows) {
    if (!r.forClaims.length && !r.againstClaims.length) {
      push('uncovered_alternative', 'An explanation with no claim behind it',
        'The table lists this explanation, but no claim speaks for it or against it.',
        [], [`row:${r.id}`], 'hold');
    }
  }
  const titleOnly = list(content.title_only).filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null);
  const cut = list(content.cut).filter((r) => r && typeof r === 'object' && r.id !== undefined && r.id !== null);
  for (const r of [...titleOnly.map((x) => [x, 'by title only']), ...cut.map((x) => [x, 'in part'])]) {
    const [rec, how] = r;
    const id = String(rec.id);
    const touching = claims.filter((c) => c.cites.includes(`record:${id}`)).map((c) => c.id);
    push('incomplete_text', how === 'by title only' ? 'A record was read by title only' : 'A record was read only in part',
      `These claims touch a record that was read ${how}; what the rest says is not known.`,
      touching, [`record:${id}`], 'hold');
  }
  const reds = claims.filter((c) => c.redFlag);
  push('red_flag', 'Raised as urgent by a reviewer',
    'A reviewer marked these claims as possibly urgent, whatever the question was. The mark is the reviewer’s, not an assessment.',
    reds.map((c) => c.id), citesOf(reds.map((c) => c.id)), 'fail');

  return {
    flags, claims, sources, rows, issues,
    groups: list(run && run.groups).filter((g) => g && typeof g === 'object'),
    question: str(run && run.question),
    counts: { claims: claims.length, flags: flags.length },
  };
}

/* ---------------- the mount ---------------- */

export function mountChallenges(root, run, opts = {}) {
  const signal = opts.signal;
  if (signal && signal.aborted) return () => {};
  const vm = challengesVM(run);
  const state = { flag: null, claim: null, issue: '', expanded: false };
  let disposed = false;

  const labelOf = (role) => {
    const r = str(role);
    if (!r) return 'a reviewer';
    const given = opts.labels && typeof opts.labels === 'object' ? opts.labels[r] : null;
    if (typeof given === 'string' && given) return given;
    return ROLE_FALLBACK[r] || r;
  };
  const focus = (x) => { if (typeof opts.onFocus === 'function') opts.onFocus(x); };
  const go = (path) => {
    if (typeof opts.nav !== 'function') return;
    if (typeof path === 'string' && /^\/app\/[a-z][a-z0-9-]*$/.test(path)) opts.nav(path);
  };
  const citeLabel = (cite) => {
    if (cite.startsWith('record:')) {
      const rec = recordById(run).get(cite.slice(7));
      return rec && str(rec.title) ? `record “${str(rec.title).slice(0, 60)}”` : `record ${cite.slice(7)}`;
    }
    if (cite.startsWith('pmid:')) return `paper ${cite.slice(5)}`;
    return cite;
  };
  function recordById(r) {
    const map = new Map();
    for (const rec of list(r && r.records)) if (rec && typeof rec === 'object') map.set(String(rec.id), rec);
    return map;
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    if (signal && typeof signal.removeEventListener === 'function') signal.removeEventListener('abort', dispose);
    while (root.firstChild) root.removeChild(root.firstChild);
  }

  function draw() {
    while (root.firstChild) root.removeChild(root.firstChild);
    if(disposed)return;
    root.appendChild(build());
    for (const t of root.querySelectorAll('.sw-ch-node text')) {
      if (!t.getComputedTextLength) continue;
      const limit = Number(t.parentNode.querySelector('rect').getAttribute('width')) - 20;
      let s=t.textContent;
      while(s.length && t.getComputedTextLength()>limit){s=s.slice(0,-1);t.textContent=s+'…';}
    }
  }

  function build() {
    const wrap = h('div', { class: 'sw-ch stack' });
    wrap.appendChild(h('div', { class: 'sw-ch-head stack' },
      h('h2', null, 'Challenge this answer'),
      h('p', { class: 'muted' }, 'Where the evidence behind this review is thin, named from the checks the review ran on its own claims. An AI review aid — not a diagnosis; the decisions are yours.')));

    if (!vm.claims.length && !vm.flags.length) {
      wrap.appendChild(h('div', { class: 'sw-ch-empty empty' },
        h('p', null, str(run && run.status) === 'running'
          ? 'No claims yet — the reviewers are still working.'
          : 'No claims to challenge in this review.')));
      return wrap;
    }

    /* flags */
    const flagBox = h('div', { class: 'sw-ch-flags stack' }, h('h3', null, `Objections (${vm.flags.length})`));
    if (!vm.flags.length) flagBox.appendChild(h('p', { class: 'muted' }, 'The checks found nothing to object to in these claims.'));
    for (const f of vm.flags) {
      const btn = h('button', { type: 'button', class: `sw-ch-flag sw-ch-${f.tone || 'hold'}`,
        'data-code': f.code, 'aria-pressed': state.flag === f ? 'true' : 'false' },
        h('span', { class: 'cluster' }, h('b', null, f.title),
          h('span', { class: 'chip num' }, f.claimIds.length ? `${f.claimIds.length} claim${f.claimIds.length === 1 ? '' : 's'}` : 'the table')),
        h('p', { class: 'muted sw-ch-flag-detail' }, f.detail));
      btn.addEventListener('click', () => {
        state.flag = state.flag === f ? null : f;
        state.claim = state.flag?.claimIds[0]??null;
        draw();
        focus({ kind: 'flag', code: f.code, title: f.title, claimIds: f.claimIds });
      });
      flagBox.appendChild(btn);
    }
    wrap.appendChild(flagBox);

    /* filters */
    const issueSel = h('select', { class: 'select', id: 'sw-ch-issue', 'aria-label': 'Filter by issue' },
      h('option', { value: '' }, 'All issues'),
      ...vm.issues.map((i) => h('option', { value: i.id }, `${i.title} (${ISSUE_WORDS[i.status] || i.status})`)));
    const claimSel = h('select', { class: 'select', id: 'sw-ch-claim', 'aria-label': 'Focus one claim' },
      h('option', { value: '' }, 'All claims'),
      ...vm.claims.map((c) => h('option', { value: String(c.id) }, `Claim ${c.id + 1} — ${c.text.slice(0, 48)}`)));
    if (state.issue) issueSel.value = state.issue;
    if (state.claim !== null) claimSel.value = String(state.claim);
    issueSel.addEventListener('change', (e) => { state.issue = str((e.target || {}).value); draw(); });
    claimSel.addEventListener('change', (e) => {
      const v = (e.target || {}).value;
      state.claim = v === '' || v === undefined ? null : Number.parseInt(v, 10);
      draw();
    });
    wrap.appendChild(h('div', { class: 'cluster sw-ch-filters' },
      h('label', { class: 'stack' }, h('span', { class: 'muted' }, 'Issue'), issueSel),
      h('label', { class: 'stack' }, h('span', { class: 'muted' }, 'Claim'), claimSel)));

    wrap.appendChild(h('p', { class: 'muted sw-ch-counts' },
      `${vm.sources.records} record${vm.sources.records === 1 ? '' : 's'} · ${vm.sources.papers} paper${vm.sources.papers === 1 ? '' : 's'} · `
      + `${vm.sources.derived} derived source${vm.sources.derived === 1 ? '' : 's'} cited · ${vm.sources.people} reviewer${vm.sources.people === 1 ? '' : 's'} wrote · `
      + `${vm.sources.passages} citation links, ${vm.sources.repeated} repeated quotes`));

    /* the graph */
    const shown = state.expanded ? vm.claims : vm.claims.slice(0, MAX_GRAPH_CLAIMS);
    const srcKeys = [];
    const srcSeen = new Set();
    for (const c of vm.claims) for (const cite of c.cites) if (!srcSeen.has(cite) && srcKeys.length < MAX_GRAPH_SOURCES) { srcSeen.add(cite); srcKeys.push(cite); }
    const shownRows = vm.rows.slice(0, MAX_GRAPH_ROWS);
    const rowY = new Map(); const srcY = new Map(); const claimY = new Map();
    const RH = 52; const TOP = 34;
    shownRows.forEach((r, i) => rowY.set(r.id, TOP + i * RH));
    srcKeys.forEach((k, i) => srcY.set(k, TOP + i * RH));
    shown.forEach((c, i) => claimY.set(c.id, TOP + i * RH));
    const height = Math.max(shown.length, srcKeys.length, shownRows.length) * RH + TOP + 12;
    const X = { source: 8, claim: 320, row: 660 };
    const svg = h('svg', { class: 'sw-ch-graph', viewBox: `0 0 900 ${height}`, role: 'group',
      'aria-label': `Graph of ${srcKeys.length} sources, ${shown.length} claims and ${shownRows.length} explanations. The same links are listed as text below.` },
      h('title', null, 'Source, claim and explanation graph'));

    for (const [x,heading] of [[X.source,'Sources'],[X.claim,'Claims'],[X.row,'Explanations']]) svg.appendChild(h('text',{x:x+4,y:21,class:'sw-ch-column'},heading));
    const activeFlag = state.flag;
    const issue = vm.issues.find((i) => i.id === state.issue);
    const claimClass = (c) => {
      const cls = ['sw-ch-node', 'sw-ch-claim-node'];
      if (activeFlag ? activeFlag.claimIds.includes(c.id) : state.claim === c.id) cls.push('sw-ch-active');
      if (issue && !issue.claimIds.includes(c.id)) cls.push('sw-ch-dim');
      if (activeFlag && !activeFlag.claimIds.includes(c.id)) cls.push('sw-ch-dim');
      return cls.join(' ');
    };
    const nodeClick = (kind, id, extra) => (e) => {
      const el = e.currentTarget || e.target;
      state.flag=null;
      const row = shownRows.find(r=>r.id===id);
      state.claim = kind==='claim'?Number(id):kind==='source'?shown.find(c=>c.cites.includes(id))?.id??null:row?.forClaims[0]??row?.againstClaims[0]??null;
      draw();focus({kind,id,...extra});
    };
    const keyActivate = (fn) => (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fn(e); } };

    /* edges first, so nodes draw on top */
    const addEdge = (x1, y1, x2, y2, kind, from, to, side) => {
      const line = h('line', { class: 'sw-ch-edge', x1, y1, x2, y2,
        'data-kind': kind, 'data-from': String(from), 'data-to': String(to), ...(side ? { 'data-side': side } : {}) });
      line.setAttribute('tabindex','0');line.setAttribute('role','button');
      line.setAttribute('aria-label',kind==='source-claim'?`Show source for claim ${Number(to)+1}`:`Claim ${Number(from)+1} ${side} explanation ${to}`);
      const openEdge = () => {
        state.flag=null;
        if (kind === 'source-claim') {
          state.claim = Number(to); draw();
          focus({ kind: 'source', id: from });
          focus({ kind: 'claim', id: Number(to) });
        } else {
          state.claim = Number(from); draw();
          focus({ kind: 'claim', id: Number(from) });
          focus({ kind: 'explanation', id: to, side: side || '' });
        }
      };
      line.addEventListener('click',openEdge);line.addEventListener('keydown',keyActivate(openEdge));
      svg.appendChild(line);
    };
    for (const c of shown) {
      for (const cite of c.cites) {
        if (srcY.has(cite)) addEdge(X.source + 240, srcY.get(cite) + 22, X.claim - 6, claimY.get(c.id) + 22, 'source-claim', cite, c.id);
      }
    }
    for (const r of shownRows) {
      for (const [ids, side] of [[r.forClaims, 'for'], [r.againstClaims, 'against']]) {
        for (const id of ids) if (claimY.has(id)) addEdge(X.claim + 250, claimY.get(id) + 22, X.row - 6, rowY.get(r.id) + 22, 'claim-explanation', id, r.id, side);
      }
    }

    /* nodes */
    const node = (kind, id, label, x, y, w, cls) => {
      const g = h('g', { class: cls, 'data-kind': kind, 'data-id': String(id), tabindex: '0', role: 'button',
        'aria-label': `${kind}: ${label}` },
        h('title',null,label),h('rect', { x, y, width: w, height: 44, rx: 6 }),
        h('text', { x: x + 9, y: y + 27 }, label.length > 42 ? `${label.slice(0, 41)}…` : label));
      const act = nodeClick(kind, id, kind === 'claim' ? { label } : {});
      g.addEventListener('click', act);
      g.addEventListener('keydown', keyActivate(act));
      svg.appendChild(g);
    };
    for (const k of srcKeys) {
      node('source', k, citeLabel(k), X.source, srcY.get(k), 240, 'sw-ch-node sw-ch-source-node');
    }
    for (const c of shown) node('claim', c.id, `Claim ${c.id + 1}: ${c.text}`, X.claim, claimY.get(c.id), 250, claimClass(c));
    for (const r of shownRows) {
      node('explanation', r.id, `${r.explanation} (${STANDING_WORDS[r.standing]})`, X.row, rowY.get(r.id), 230, 'sw-ch-node sw-ch-row-node');
    }
    const graphWrap = h('div', { class: 'sw-ch-graphwrap' }, svg);
    if (vm.claims.length > MAX_GRAPH_CLAIMS) {
      const more = h('button', { type: 'button', class: 'btn sw-ch-more',
        'aria-expanded': state.expanded ? 'true' : 'false' },
        state.expanded ? 'Show fewer claims in the graph' : `Show all ${vm.claims.length} claims in the graph`);
      more.addEventListener('click', () => { state.expanded = !state.expanded; draw(); });
      graphWrap.appendChild(more);
    }
    if(state.claim!==null){
      for(const edge of svg.querySelectorAll('.sw-ch-edge')){
        const k=edge.getAttribute('data-kind')==='source-claim'?'data-to':'data-from';
        edge.setAttribute('opacity',Number(edge.getAttribute(k))===state.claim?'1':'0.18');
      }
    }
    wrap.appendChild(graphWrap);

    /* the textual alternative: the same links in words */
    const alt = h('div', { class: 'sw-ch-alt stack' }, h('h3', null, 'The same links in words'));
    const altList = h('ol', null);
    for (const c of vm.claims) {
      const citeWords = c.cites.length ? c.cites.map((x) => citeLabel(x)).join(', ') : 'nothing cited';
      const checkPart = Object.hasOwn(CHECK_WORDS, c.check) ? CHECK_WORDS[c.check] : 'not checked against a record';
      let quotePart = '';
      if (c.quoteText) quotePart = `; the record’s own words: “${c.quoteText}”`;
      else if(c.quoteCheck==='partly')quotePart='; only part of the quoted wording matched';
      else if (c.quoteCheck === 'not_found') quotePart = '; the words it copied were not found in the record';
      else if (c.cites.some((x) => x.startsWith('record:'))) quotePart = '; no words were copied from the record';
      altList.appendChild(h('li', null,
        `claim ${c.id + 1} — “${c.text}” — by ${labelOf(c.agent)}; cites ${citeWords}; ${checkPart}${quotePart}`
        + (c.redFlag ? '; raised as urgent by a reviewer' : '')));
    }
    alt.appendChild(altList);
    if (shownRows.length) {
      const rowList = h('ul', null);
      for (const r of vm.rows) {
        const forN = r.forClaims.filter((id) => id >= 0).map((id) => id + 1).join(', ') || 'none';
        const againstN = r.againstClaims.map((id) => id + 1).join(', ') || 'none';
        rowList.appendChild(h('li', null,
          `${r.explanation} — ${STANDING_WORDS[r.standing]}; claims for it: ${forN}; claims against it: ${againstN}`));
      }
      alt.appendChild(rowList);
    }


    /* local details for the focused claim */
    const detail = h('div', { class: 'sw-ch-detail stack' });
    const focused = state.claim !== null ? vm.claims.find((c) => c.id === state.claim) : null;
    if (focused) {
      detail.appendChild(h('h3', null, `Claim ${focused.id + 1}`));
      detail.appendChild(h('p', null, focused.text));
      detail.appendChild(h('div', { class: 'cluster' },
        h('span', { class: 'chip' }, labelOf(focused.agent)),
        h('span', { class: `chip ${focused.stance === 'dissent' ? 'fail' : 'pass'}` }, focused.stance),
        h('span', { class: 'chip' }, focused.round.replace('_', ' ')),
        focused.grade ? h('span', { class: 'chip' }, `grade ${focused.grade.replace('_', ' ')}`) : null,
        focused.redFlag ? h('span', { class: 'chip fail' }, 'raised as urgent') : null));
      detail.appendChild(h('p', null, Object.hasOwn(CHECK_WORDS, focused.check)
        ? `Record check: ${CHECK_WORDS[focused.check]}.`
        : 'This claim was not checked against a record.'));
      if (focused.quoteText) detail.appendChild(h('p', { class: 'sw-ch-quote' }, `The record’s own words: “${focused.quoteText}”`));
      else if(focused.quoteCheck==='partly')detail.appendChild(h('p',null,'Only part of the quoted wording matched.'));
      else if (focused.quoteCheck === 'not_found') detail.appendChild(h('p', { class: 'sw-ch-qnf' }, 'The words this claim copied were not found in the record it cites.'));
      else if (focused.cites.some((x) => x.startsWith('record:'))) detail.appendChild(h('p', { class: 'muted' }, 'No words were copied from the record this claim cites.'));
      if (focused.wouldChange) detail.appendChild(h('p', { class: 'muted' }, `What would change this: “${focused.wouldChange}”`));
      if (focused.to !== null) detail.appendChild(h('p', { class: 'muted' }, `This claim answers claim ${focused.to + 1}${focused.position ? ` (${focused.position})` : ''}.`));
      const cites = h('div', { class: 'cluster sw-ch-cites' });
      for (const cite of focused.cites) {
        if (cite.startsWith('record:')) {
          const id = cite.slice(7);
          const rec = recordById(run).get(id);
          const safe = !opts.readOnly && rec && SAFE_CARD.test(str(rec.card));
          const chip = safe
            ? h('button', { type: 'button', class: 'chip sw-ch-cite', 'data-cite': cite, title: `open the ${str(rec.card)} card` }, citeLabel(cite))
            : h('span', { class: 'chip sw-ch-cite', 'data-cite': cite, title: rec ? 'this record’s card cannot be linked' : 'this record is not among the ones this review holds' }, citeLabel(cite));
          if (safe) chip.addEventListener('click', () => go(`/app/${str(rec.card)}`));
          cites.appendChild(chip);
        } else {
          cites.appendChild(h('span', { class: 'chip sw-ch-cite', 'data-cite': cite, title: 'a published paper' }, citeLabel(cite)));
        }
      }
      if (focused.cites.length) detail.appendChild(cites);
    } else {
      detail.appendChild(h('p', { class: 'muted' }, 'Choose a claim in the graph, or an objection above, to open its details here.'));
    }
    wrap.appendChild(detail);
    wrap.appendChild(alt);

    wrap.appendChild(h('p', { class: 'muted sw-ch-foot' },
      'Every flag above restates a check this review ran on its own claims. Nothing here is a conclusion about your health, and nothing here asks you to act.'));
    return wrap;
  }

  if (signal && typeof signal.addEventListener === 'function') signal.addEventListener('abort', dispose);
  draw();
  return dispose;
}