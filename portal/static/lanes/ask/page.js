/* BALM Ask page — a plain question about your own records, over /api/ask.
 *
 * Top of the page: what Ask is, how it differs from a Swarm review and from
 * the Literature team, and that it does not diagnose, advise, predict or
 * guess. Then the question box with examples, the conversation (each answer
 * sentence with the records it came from, as links that open the record's
 * card), what Ask can read right now, and the earlier questions.
 *
 * Rules this file keeps:
 *  - The page draws at once; the overview (what can be read, the history)
 *    fills in when it arrives and a failure there never blocks asking.
 *  - A question is sent twice: first to /screen, which answers at once from
 *    fixed rules, so an emergency notice is on screen before any record is
 *    read; then to /questions for the answer. The notice is the first thing
 *    in a turn (model.blocks), and it stays if the answer fails.
 *  - Nothing the AI wrote is shown unless the server kept it; raw server
 *    messages, ids and status codes are never printed.
 * Kit classes only (E10: V4 via balm.css); page.css adds layout scoped under
 * .lane-ask. The kit is imported with a RELATIVE specifier so node --test can
 * resolve it. */
import { h, el, ui } from '../../kit/balm.js';
import { openThreads } from './threads.js';
import { openDesk, destination, switcher, formatCoverage } from './desk.js';
import {
  COPY, DEADLINES, DIFFERS, EXAMPLES, QUESTION_MAX, SLOW_AFTER_MS,
  blocks, checkQuestion, consentWall, emergencyCalls, errorInfo, fmtDay, safeHref,
  sourceLabel, sourceStateText, threadLine, withDeadline,
} from './model.js';

const CSS_HREF = '/static/lanes/ask/page.css';

/* Unsent-question drafts live only in the session-bound ctx.drafts Map the
 * shell supplies (it clears them on user/allow changes, full reload and
 * sign-out). Never in a URL, a history entry or browser storage. */
export const DRAFT_KEY = 'ask-question';

function ensureCss(href = CSS_HREF) {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === href) return;
  }
  const link = document.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', href);
  document.head.appendChild(link);
}

export default { mount, unmount };

/* The live session of the mounted page: a late answer for an old mount can
 * never touch a new one. */
let current = null;

function stop(live) {
  live.on = false;
  live.closeTrace?.();
  for (const abort of [...live.aborts]) { try { abort(); } catch { /* gone */ } }
  live.aborts.clear();
  for (const t of live.timers) clearTimeout(t);
  live.timers.clear();
}

function unmount() {
  if (current) stop(current);
  current = null;
}

async function mount(target, ctx) {
  if (current) stop(current);
  const live = { on: true, aborts: new Set(), timers: new Set() };
  current = live;
  ensureCss();
  ensureCss('/static/lanes/ask/desk.css');
  if(ctx.open?.type==='desk' && destination(ctx.open.id)){
    await openDesk(target,ctx,ctx.open.id,live,emergencyEl);
    return;
  }
  const state = {
    live,
    overview: null,          // GET /api/ask/overview, when it has arrived
    ready: null,             // null = not known yet; false = a permission is off
    max: QUESTION_MAX,
    threadId: null,          // the conversation on screen
    turns: [],               // its turns, oldest first
    pending: null,           // {question, emergency, refusal, stage, error}
    busy: false,
    full: false,
    threads: [],
    threadsNext: null,       // the `before` that lists older conversations, when some remain
  };
  const view = build(target, state, ctx);
  await loadOverview(state, ctx, view);
  return view;
}

/* ------------------------------------------------------------------ api */
function request(state, ctx, kind, path, opts) {
  const live = state.live;
  const own = typeof AbortController === 'function' ? new AbortController() : null;
  const abort = () => { if (own) { try { own.abort(); } catch { /* gone */ } } };
  const merged = Object.assign({}, opts);
  if (own) merged.signal = own.signal;
  live.aborts.add(abort);
  const ms = (ctx.deadlines && ctx.deadlines[kind]) || DEADLINES[kind];
  let started;
  try { started = ctx.api(path, merged); } catch (e) { started = Promise.reject(e); }
  const promise = withDeadline(started, ms, abort);
  const done = () => { live.aborts.delete(abort); };
  promise.then(done, done);
  return promise;
}

async function loadOverview(state, ctx, view) {
  try {
    const d = await request(state, ctx, 'overview', '/api/ask/overview');
    if (!state.live.on) return;
    state.overview = d || {};
    state.ready = !!state.overview.ready;
    state.threads = Array.isArray(state.overview.threads) ? state.overview.threads : [];
    state.threadsNext = state.overview.threads_next || null;
    const max = Number(state.overview.limits && state.overview.limits.question_max);
    if (Number.isFinite(max) && max > 0) state.max = max;
  } catch (err) {
    if (!state.live.on) return;
    state.overview = null;
    state.loadError = errorInfo(err);
  }
  renderWall(state, view);
  renderForm(state, view);
  renderCanRead(state, view);
  renderHistory(state, ctx, view);
}

async function refreshThreads(state, ctx, view) {
  try {
    const d = await request(state, ctx, 'write', '/api/ask/threads');
    if (!state.live.on) return;
    state.threads = Array.isArray(d && d.threads) ? d.threads : [];
    state.threadsNext = (d && d.next) || null;
  } catch { /* the list stays as it was */ }
  if (state.live.on) renderHistory(state, ctx, view);
}

/* The conversations older than those listed, after them. */
async function loadOlder(state, ctx, view) {
  const before = state.threadsNext;
  if (!before) return;
  let d;
  try {
    d = await request(state, ctx, 'write', `/api/ask/threads?before=${encodeURIComponent(before)}`);
  } catch (err) {
    if (!state.live.on) return;
    if (errorInfo(err).kind === 'gone') { refreshThreads(state, ctx, view); return; }
    ui.toast(errorInfo(err).text, 'fail');
    return;
  }
  if (!state.live.on || state.threadsNext !== before) return;
  const seen = new Set(state.threads.map((t) => t.thread_id));
  state.threads = state.threads.concat((Array.isArray(d && d.threads) ? d.threads : []).filter((t) => !seen.has(t.thread_id)));
  state.threadsNext = (d && d.next) || null;
  renderHistory(state, ctx, view);
}

/* ----------------------------------------------------------------- view */
function setHidden(node, hidden) {
  if (hidden) node.setAttribute('hidden', ''); else node.removeAttribute('hidden');
}

function build(target, state, ctx) {
  const view = {};
  el.clear(target);
  const root = h('div', { class: 'lane-ask stack' });
  view.root = root;

  root.appendChild(h('div', { class: 'page-head ask-head' },
    h('h1', null, COPY.title),
    h('p', { class: 'ask-lead' }, COPY.lead),
    h('ul', { class: 'ask-differs' }, DIFFERS.map((d) => h('li', null,
      h('b', null, d.lead), h('a', { href: d.href, 'data-nav': '1' }, d.label), d.text))),
    h('p', { class: 'ask-caution' }, COPY.caution)));

  view.wall = h('div', { class: 'callout human ask-wall', role: 'note', hidden: true });
  root.appendChild(view.wall);
  view.lens = h('a', {class:'ask-lens',href:'/app/labs#open=lens:compare','data-nav':'1',hidden:true},
    h('b',null,'BALM Lens'),h('span',null,'Compare two lab results without asking AI →'));
  view.trace = h('button', {type:'button', id:'ask-trace', class:'bt-trigger', hidden:true},
    h('b',null,'Trace a term'),h('span',null,'Compare notes and map repeated wording in Constellation →'));
  view.trace.addEventListener('click', () => {
    if (!state.live.on || !state.ready || state.busy || state.live.closeTrace) return;
    state.live.closeTrace = openThreads(root, (term, signal) => {
      if (!state.live.on || signal.aborted) throw new Error('Inactive view');
      return withDeadline(ctx.api('/api/ask/context', {method:'POST',body:{term},signal}), DEADLINES.overview);
    }, {emergency: emergencyEl, done: () => {
      state.live.closeTrace = null;
      if (state.live.on) view.trace.focus();
    }});
  });
  root.appendChild(h('div',{class:'bt-launchers'},view.lens,view.trace));
  root.appendChild(switcher(''));

  view.input = h('textarea', {
    id: 'ask-question', class: 'textarea ask-q', rows: '3', maxlength: String(QUESTION_MAX),
    placeholder: COPY.placeholder, 'aria-describedby': 'ask-hint ask-form-note',
  });
  /* Volatile, session-bound: restored on mount, kept on a desk side trip,
   * dropped when emptied or sent. No storage, no URL, no history. */
  const syncDraft = () => {
    if (!(ctx.drafts instanceof Map)) return;
    if (view.input.value) ctx.drafts.set(DRAFT_KEY, view.input.value);
    else ctx.drafts.delete(DRAFT_KEY);
  };
  view.syncDraft = syncDraft;
  if (ctx.drafts instanceof Map) {
    const saved = ctx.drafts.get(DRAFT_KEY);
    if (typeof saved === 'string' && saved !== '') view.input.value = saved;
  }
  view.input.addEventListener('input', syncDraft);
  view.label = h('label', { for: 'ask-question', class: 'ask-label' }, COPY.label);
  view.go = h('button', { class: 'btn btn-primary ask-go', type: 'submit' }, COPY.ask);
  view.fresh = h('button', { class: 'btn btn-quiet ask-fresh', type: 'button', hidden: true }, COPY.fresh);
  view.hint = h('p', { id: 'ask-hint', class: 'ask-hint' }, COPY.hint);
  view.formNote = h('p', { id: 'ask-form-note', class: 'ask-form-note', role: 'alert' });
  view.examples = h('div', { class: 'ask-example-row' });
  view.examplesBox = h('div', { class: 'ask-examples' },
    h('p', { class: 'ask-examples-label' }, COPY.examples), view.examples);
  view.deep=h('input',{type:'checkbox',id:'ask-cortex'});
  view.form = h('form', { class: 'panel stack ask-form', novalidate: true },
    view.label, view.input, view.hint, view.formNote,
    h('label',{class:'bd-opt'},view.deep,h('span',null,h('b',null,'Use Cortex'),
      ' · Add local reranking and eligible indexed passages, including personal notes.')),
    h('div', { class: 'cluster ask-actions' }, view.go, view.fresh),
    view.examplesBox);
  view.form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    submit(state, ctx, view, view.input.value);
  });
  view.fresh.addEventListener('click', () => newConversation(state, ctx, view));
  renderExamples(state, view, EXAMPLES);

  view.convo = h('section', { class: 'stack ask-convo', 'aria-label': 'Conversation', 'aria-live': 'polite' });
  view.canRead = h('section', { class: 'panel stack ask-canread', 'aria-label': COPY.canRead });
  view.history = h('section', { class: 'stack ask-history', 'aria-label': COPY.history });

  // The conversation sits above the box once there is one, like a chat.
  root.appendChild(view.convo);
  root.appendChild(view.form);
  root.appendChild(view.canRead);
  root.appendChild(view.history);

  view.ask = (text) => submit(state, ctx, view, text);
  view.openThread = (id) => openThread(state, ctx, view, id);
  view.state = state;
  renderConvo(state, ctx, view);
  renderCanRead(state, view);
  target.appendChild(root);
  return view;
}

function renderExamples(state, view, examples) {
  el.clear(view.examples);
  for (const text of examples) {
    const pick = h('button', { class: 'btn btn-quiet small ask-example', type: 'button' }, text);
    pick.addEventListener('click', () => {
      view.input.value = text;
      if (view.syncDraft) view.syncDraft();
      view.formNote.textContent = '';
      if (typeof view.input.focus === 'function') view.input.focus();
    });
    view.examples.appendChild(pick);
  }
}

function renderWall(state, view) {
  el.clear(view.wall);
  const wall = state.overview ? consentWall(state.overview.needs) : null;
  setHidden(view.wall, !wall);
  if (!wall) return;
  view.wall.appendChild(h('h2', null, wall.title));
  view.wall.appendChild(h('ul', { class: 'ask-wall-list' }, wall.items.map((item) =>
    h('li', null, h('b', null, item.title), `: ${item.why}.`))));
  view.wall.appendChild(h('p', null, wall.body));
  view.wall.appendChild(h('div', { class: 'cluster' },
    h('a', { class: 'btn', href: wall.href, 'data-nav': '1' }, wall.action)));
}

function renderForm(state, view) {
  const following = state.turns.length > 0 && !!state.threadId;
  const off = state.ready === false;
  if (state.busy) view.trace.setAttribute('disabled', ''); else view.trace.removeAttribute('disabled');
  view.label.textContent = following ? COPY.followLabel : COPY.label;
  view.go.textContent = following ? COPY.askFollow : COPY.ask;
  view.hint.textContent = state.full ? COPY.fullThread : following ? COPY.followHint : COPY.hint;
  view.input.setAttribute('maxlength', String(state.max));
  for (const node of [view.input, view.go]) {
    if (off || state.busy || state.full) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');
  }
  setHidden(view.fresh, !(state.turns.length > 0 || state.pending));
  if (state.busy) view.fresh.setAttribute('disabled', ''); else view.fresh.removeAttribute('disabled');
  setHidden(view.examplesBox, following || !!state.pending);
  const fromServer = state.overview && Array.isArray(state.overview.examples) ? state.overview.examples : null;
  if (fromServer && fromServer.length && !view.examplesFromServer) {
    view.examplesFromServer = true;
    renderExamples(state, view, fromServer.filter((x) => typeof x === 'string').slice(0, 6));
  }
}

function renderCanRead(state, view) {
  const box = view.canRead;
  el.clear(box);
  box.appendChild(h('h2', null, COPY.canRead));
  box.appendChild(h('p', { class: 'ask-canread-lede' }, COPY.canReadLede));
  if (!state.overview) {
    box.appendChild(h('p', { class: 'muted', role: 'status' },
      state.loadError ? 'The list could not be loaded just now. You can still ask.' : 'Loading…'));
    return;
  }
  const sources = Array.isArray(state.overview.sources) ? state.overview.sources : [];
  setHidden(view.trace, !state.ready);
  setHidden(view.lens, !state.ready || !sources.some(s => s.card === 'labs' && s.state === 'searched' && s.records > 0));
  if (sources.length && sources.every((s) => s.state === 'consent_off')) {
    // one sentence, not the same reason seven times
    box.appendChild(h('p', { class: 'ask-canread-off' },
      `Nothing is read right now: the permission to read across your cards is off. With it on, Ask searches ${
        sources.map((s) => String(s.title || s.card)).join(', ')}.`));
    return;
  }
  const list = h('ul', { class: 'ask-cards' });
  for (const s of sources) {
    const href = safeHref(`/app/${s.card}`);
    const name = s.state === 'searched' && href
      ? h('a', { href, 'data-nav': '1' }, String(s.title || s.card))
      : h('span', null, String(s.title || s.card));
    list.appendChild(h('li', { class: `ask-card-row ask-card-${s.state === 'searched' ? 'on' : 'off'}`, 'data-card': String(s.card || '') },
      h('span', { class: 'ask-card-name' }, name),
      h('span', { class: 'ask-card-state' }, sourceStateText(s))));
  }
  box.appendChild(list);
}

/* ---------------------------------------------------------- conversation */
function emergencyEl(emergency) {
  const calls = emergencyCalls(emergency);
  return h('div', { class: 'ask-emergency', role: 'alert', 'data-level': 'now' },
    h('p', { class: 'ask-emergency-flag' }, COPY.emergencyLabel),
    h('p', { class: 'ask-emergency-head' }, String(emergency.headline || 'If this is happening now, call 911 right away.')),
    h('div', { class: 'cluster ask-emergency-calls' }, calls.map((c) =>
      h('a', { class: 'btn btn-danger ask-call', href: c.href }, c.label))),
    (emergency.lines || []).map((line) => h('p', { class: 'ask-emergency-line' }, String(line))));
}

function citeEl(source) {
  const href = safeHref(source.href);
  const label = sourceLabel(source);
  const title = `${source.kind || 'Record'}: ${source.title || ''}`;
  const chip = href
    ? h('a', { class: 'chip ask-cite', href, 'data-nav': '1', title }, label)
    : h('span', { class: 'chip ask-cite', title }, label);
  if (source.ai) chip.appendChild(h('span', { class: 'ask-cite-ai' }, ` · ${COPY.aiWritten}`));
  return chip;
}

function answerEl(block, turn) {
  const byKey = new Map((Array.isArray(turn.sources) ? turn.sources : []).map((s) => [s.key, s]));
  const box = h('div', { class: 'ai-draft ask-answer' },
    h('p', { class: 'ai-flag' }, 'AI-written from your records · not medical advice'));
  if (block.heading) box.appendChild(h('h3', { class: 'ask-answer-head' }, block.heading));
  for (const s of block.sentences) {
    const cites = (Array.isArray(s.sources) ? s.sources : []).map((k) => byKey.get(k)).filter(Boolean);
    box.appendChild(h('div', { class: 'ask-sentence' },
      h('p', { class: 'ask-sentence-text' }, String(s.text)),
      cites.length ? h('p', { class: 'ask-cites' }, cites.map(citeEl)) : null));
  }
  return box;
}

function sourcesEl(sources) {
  const list = h('ul', { class: 'ask-source-list' });
  for (const s of sources) {
    const href = safeHref(s.href);
    const when = fmtDay(s.date) || 'no date recorded';
    list.appendChild(h('li', { class: 'ask-source', 'data-ref': String(s.ref || '') },
      h('p', { class: 'ask-source-head' },
        h('b', null, String(s.kind || 'Record')), ` · ${when}`,
        s.parts > 1 ? ` · part ${s.part} of ${s.parts}` : ''),
      h('p', { class: 'ask-source-title' }, String(s.title || '')),
      h('blockquote', { class: 'ask-excerpt' }, String(s.excerpt || '')),
      href ? h('a', { class: 'ask-open', href, 'data-nav': '1' }, `Open in ${s.card_title || 'its card'}`) : null));
  }
  return h('details', { class: 'ask-sources' },
    h('summary', null, `${COPY.sources} (${sources.length})`), list);
}

function blockEl(block, turn) {
  switch (block.type) {
    case 'emergency': return emergencyEl(block.emergency);
    case 'refusal': return h('p', { class: 'ask-refusal' }, block.text);
    case 'answer': return answerEl(block, turn);
    case 'none': return h('p', { class: 'ask-none' }, block.text);
    case 'plain': return h('p', { class: 'ask-plain' }, block.text);
    case 'missing': return h('div', { class: 'ask-missing' },
      h('p', { class: 'ask-missing-head' }, `${COPY.notStated}:`),
      h('ul', null, block.items.map((item) => h('li', null, item))));
    case 'dropped': return h('p', { class: 'ask-dropped muted' }, block.text);
    case 'safety': return h('div', { class: 'callout ask-safety', role: 'note' },
      block.lines.map((line) => h('p', null, String(line))));
    case 'pointers': return h('div', { class: 'ask-pointers' },
      h('h3', null, COPY.belongs),
      h('ul', null, block.pointers.map((p) => h('li', null,
        h('a', { href: safeHref(p.href), 'data-nav': '1' }, String(p.label)), `: ${p.what}.`))));
    case 'sources': return sourcesEl(block.sources);
    case 'searched': return h('p', { class: 'ask-searched muted' },
      block.summary.any ? `Searched: ${block.summary.searched}.` : 'No card could be searched.',
      block.summary.unavailable ? ` Not available: ${block.summary.unavailable}.` : '');
    case 'note': return h('p', { class: 'ask-note muted' }, block.text);
    default: return null;
  }
}

function turnEl(state, ctx, view, turn) {
  const body = h('div', { class: 'card-body stack ask-turn-body' },
    h('p', { class: 'ask-asked' }, h('span', { class: 'ask-asked-label' }, `${COPY.youAsked}: `), String(turn.question || '')));
  for (const block of blocks(turn)) {
    const node = blockEl(block, turn);
    if (node) body.appendChild(node);
  }
  const foot = h('div', { class: 'cluster ask-turn-foot' },
    h('span', { class: 'muted ask-when' }, turn.asked_at ? `Asked ${ui.fmtDate(turn.asked_at)}` : 'Not saved'));
  if (turn.id) {
    const del = h('button', { class: 'btn btn-quiet small ask-delete', type: 'button' }, COPY.deleteTurn);
    del.addEventListener('click', () => deleteTurn(state, ctx, view, turn));
    foot.appendChild(del);
  }
  if(turn.evidence_scope)body.appendChild(h('p',{class:'bd-help'},formatCoverage(turn.evidence_scope)));
  body.appendChild(foot);
  return h('article', { class: 'card ask-turn', 'data-outcome': String(turn.outcome || ''), 'data-turn': String(turn.id || '') }, body);
}

function pendingEl(state, ctx, view) {
  const p = state.pending;
  const body = h('div', { class: 'card-body stack ask-turn-body' },
    h('p', { class: 'ask-asked' }, h('span', { class: 'ask-asked-label' }, `${COPY.youAsked}: `), p.question));
  if (p.emergency && p.emergency.level === 'now') body.appendChild(emergencyEl(p.emergency));
  // A question that mentions a warning sign while asking about the records
  // gets the quieter line. It must not wait for the answer either: when the
  // model is slow or off, this is the only place it can be shown.
  if (p.emergency && p.emergency.level === 'past' && Array.isArray(p.emergency.lines) && p.emergency.lines.length) {
    body.appendChild(h('div', { class: 'callout ask-safety', role: 'note' },
      p.emergency.lines.map((line) => h('p', null, String(line)))));
  }
  if (p.refusal && p.refusal.text) body.appendChild(h('p', { class: 'ask-refusal' }, String(p.refusal.text)));
  if (p.error) {
    const box = h('div', { class: 'stack ask-error' }, ui.degraded(p.error.text));
    const actions = h('div', { class: 'cluster' });
    if (p.error.retry) {
      const again = h('button', { class: 'btn ask-retry', type: 'button' }, 'Try again');
      again.addEventListener('click', () => submit(state, ctx, view, p.question));
      actions.appendChild(again);
    }
    if (p.error.kind === 'consent') {
      actions.appendChild(h('a', { class: 'btn', href: '/app/account', 'data-nav': '1' }, 'Open Account'));
    }
    if (actions.childNodes.length) box.appendChild(actions);
    body.appendChild(box);
  } else {
    body.appendChild(h('p', { class: 'ask-working', role: 'status' },
      p.stage === 'checking' ? COPY.checking : p.stage === 'slow' ? COPY.readingSlow : COPY.reading));
  }
  return h('article', { class: 'card ask-turn ask-turn-pending', 'data-outcome': 'pending' }, body);
}

function renderConvo(state, ctx, view) {
  el.clear(view.convo);
  for (const turn of state.turns) view.convo.appendChild(turnEl(state, ctx, view, turn));
  if (state.pending) view.convo.appendChild(pendingEl(state, ctx, view));
  setHidden(view.convo, !state.turns.length && !state.pending);
  renderForm(state, view);
}

/* ------------------------------------------------------------------ ask */
async function submit(state, ctx, view, raw) {
  if (state.busy) return;
  const chk = checkQuestion(raw, state.max);
  if (!chk.ok) {
    view.formNote.textContent = chk.message;
    view.input.setAttribute('aria-invalid', 'true');
    return;
  }
  view.formNote.textContent = '';
  view.input.removeAttribute('aria-invalid');
  const question = chk.text;
  state.busy = true;
  state.pending = { question, emergency: null, refusal: null, stage: 'checking', error: null };
  renderConvo(state, ctx, view);

  // 1. the fixed rules, at once: an emergency notice must not wait for a model
  try {
    const screened = await request(state, ctx, 'screen', '/api/ask/screen', { method: 'POST', body: { question } });
    if (!state.live.on) return;
    state.pending.emergency = screened && screened.emergency ? screened.emergency : null;
    state.pending.refusal = screened && screened.refusal ? screened.refusal : null;
  } catch (err) {
    if (!state.live.on || errorInfo(err).kind === 'aborted') return;
    // the answer call applies the same rules; carry on
  }
  state.pending.stage = 'reading';
  renderConvo(state, ctx, view);
  const slow = setTimeout(() => {
    state.live.timers.delete(slow);
    if (state.live.on && state.pending && !state.pending.error) {
      state.pending.stage = 'slow';
      renderConvo(state, ctx, view);
    }
  }, SLOW_AFTER_MS);
  state.live.timers.add(slow);

  // 2. the answer
  try {
    const body = { question };
    if(view.deep.checked)body.cortex=true;
    if (state.threadId) body.thread_id = state.threadId;
    const d = await request(state, ctx, 'question', '/api/ask/questions', { method: 'POST', body });
    if (!state.live.on) return;
    state.turns.push(d.turn);
    if (d.thread_id) state.threadId = d.thread_id;
    state.pending = null;
    view.input.value = '';
    if (ctx.drafts instanceof Map) ctx.drafts.delete(DRAFT_KEY);
  } catch (err) {
    if (!state.live.on) return;
    const info = errorInfo(err);
    if (info.kind === 'aborted') return;
    state.pending.error = info;
    if (info.kind === 'full') state.full = true;
    if (info.kind === 'consent') state.ready = false;
  } finally {
    clearTimeout(slow);
    state.live.timers.delete(slow);
    state.busy = false;
  }
  renderConvo(state, ctx, view);
  if (!state.pending) refreshThreads(state, ctx, view);
}

function newConversation(state, ctx, view) {
  if (state.busy) return;
  state.threadId = null;
  state.turns = [];
  state.pending = null;
  state.full = false;
  view.formNote.textContent = '';
  renderConvo(state, ctx, view);
  if (typeof view.input.focus === 'function') view.input.focus();
}

async function openThread(state, ctx, view, id) {
  if (state.busy) return;
  try {
    const d = await request(state, ctx, 'write', `/api/ask/threads/${encodeURIComponent(id)}`);
    if (!state.live.on) return;
    state.threadId = d.thread_id;
    state.turns = Array.isArray(d.turns) ? d.turns : [];
    state.full = !!d.full;
    state.pending = null;
    renderConvo(state, ctx, view);
    if (typeof view.convo.scrollIntoView === 'function') view.convo.scrollIntoView({ block: 'start' });
  } catch (err) {
    if (!state.live.on) return;
    const info = errorInfo(err);
    if (info.kind !== 'aborted') ui.toast(info.text, 'fail');
    if (info.kind === 'gone') refreshThreads(state, ctx, view);
  }
}

/* -------------------------------------------------------------- deleting */
async function deleteTurn(state, ctx, view, turn) {
  const ok = await ui.confirmDialog({
    title: 'Delete this question?',
    body: 'The question and its answer are removed from this card for good. Your records are not touched.',
    confirmText: 'Delete', danger: true,
  });
  if (!ok || !state.live.on) return;
  try {
    await request(state, ctx, 'write', `/api/ask/turns/${encodeURIComponent(turn.id)}`, { method: 'DELETE' });
  } catch (err) {
    if (state.live.on) ui.toast(errorInfo(err).text, 'fail');
    return;
  }
  if (!state.live.on) return;
  state.turns = state.turns.filter((t) => t.id !== turn.id);
  if (!state.turns.length) { state.threadId = null; state.full = false; }
  renderConvo(state, ctx, view);
  refreshThreads(state, ctx, view);
}

async function deleteThread(state, ctx, view, thread) {
  const ok = await ui.confirmDialog({
    title: 'Delete this conversation?',
    body: 'Every question and answer in it is removed from this card for good. Your records are not touched.',
    confirmText: 'Delete', danger: true,
  });
  if (!ok || !state.live.on) return;
  try {
    await request(state, ctx, 'write', `/api/ask/threads/${encodeURIComponent(thread.thread_id)}`, { method: 'DELETE' });
  } catch (err) {
    if (state.live.on) ui.toast(errorInfo(err).text, 'fail');
    return;
  }
  if (!state.live.on) return;
  if (state.threadId === thread.thread_id) newConversation(state, ctx, view);
  refreshThreads(state, ctx, view);
}

async function deleteAll(state, ctx, view) {
  const ok = await ui.confirmDialog({
    title: 'Delete all your questions?',
    body: 'Every question and answer kept in this card is removed for good. Your records are not touched.',
    confirmText: 'Delete all', danger: true,
  });
  if (!ok || !state.live.on) return;
  try {
    await request(state, ctx, 'write', '/api/ask/history', { method: 'DELETE' });
  } catch (err) {
    if (state.live.on) ui.toast(errorInfo(err).text, 'fail');
    return;
  }
  if (!state.live.on) return;
  newConversation(state, ctx, view);
  refreshThreads(state, ctx, view);
}

/* ---------------------------------------------------------------- history */
function renderHistory(state, ctx, view) {
  const box = view.history;
  el.clear(box);
  box.appendChild(h('div', { class: 'ask-history-head' },
    h('h2', null, COPY.history),
    h('p', { class: 'muted' }, COPY.historyLede)));
  if (!state.threads.length) {
    box.appendChild(h('p', { class: 'muted ask-history-empty' },
      state.overview || !state.loadError ? COPY.historyEmpty : 'Your earlier questions could not be loaded just now.'));
    return;
  }
  const list = h('ul', { class: 'ask-threads' });
  for (const thread of state.threads) {
    const line = threadLine(thread);
    const open = h('button', { class: 'ask-thread-open', type: 'button' }, line.title);
    open.addEventListener('click', () => openThread(state, ctx, view, thread.thread_id));
    const del = h('button', { class: 'btn btn-quiet small ask-thread-delete', type: 'button',
      'aria-label': `Delete the conversation: ${line.title}` }, COPY.deleteThread);
    del.addEventListener('click', () => deleteThread(state, ctx, view, thread));
    list.appendChild(h('li', { class: 'ask-thread', 'data-thread': String(thread.thread_id || ''),
      'aria-current': thread.thread_id === state.threadId ? 'true' : null },
      h('div', { class: 'ask-thread-main' }, open, h('span', { class: 'muted ask-thread-meta' }, line.meta)),
      del));
  }
  box.appendChild(list);
  if (state.threadsNext) {
    const older = h('button', { class: 'btn btn-quiet small ask-older', type: 'button' }, COPY.older);
    older.addEventListener('click', () => loadOlder(state, ctx, view));
    box.appendChild(h('div', { class: 'cluster' }, older));
  }
  const all = h('button', { class: 'btn btn-quiet small ask-delete-all', type: 'button' }, COPY.deleteAll);
  all.addEventListener('click', () => deleteAll(state, ctx, view));
  box.appendChild(h('div', { class: 'cluster' }, all));
}