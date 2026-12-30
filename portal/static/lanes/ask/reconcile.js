/* BALM Ask — Reconcile desk. Where two of the person's own records disagree.
 *
 * The panel lists dated, attributable pairs of the records' own words, each
 * with a link back to the original record, a compare view, and the patient's
 * own decisions: clarify (a note), adjudicate (record A / record B / unclear),
 * reopen, or prepare a question to ask a clinician. Nothing here is medical
 * advice and no record is ever rewritten: the only things saved are the
 * patient's own words and choices, kept against a version hash of the two
 * source records. If a source record changes, the server refuses the stale
 * decision and the panel re-fetches and shows the server's word.
 *
 * Contract: named mount(root, ctx) returning a cleanup function
 * synchronously. ctx = {api, nav, h, ui, open, user, signal}. The kit's h is
 * used for every node; text goes through textContent only; hrefs are
 * validated to /app/... before they are rendered; no localStorage, no URL
 * data, no remote anything. Every async visual work aborts on cleanup. */

const ENDPOINT = '/api/ask/desk/reconcile';
const HREF_OK = /^\/app\/[a-z][a-z0-9-]*(?:#[A-Za-z0-9_.:=\-]{1,160})?$/;

function safeHref(href) {
  const s = String(href == null ? '' : href);
  return HREF_OK.test(s) ? s : null;
}

export function mount(root, ctx) {
  const h = ctx.h;
  const live = { on: true, controller: new AbortController(), timers: new Set() };
  const state = { rev: null, busy: false, data: null };

  root.classList.add('lane-ask-reconcile');
  const head = h('div', { class: 'rc-head' },
    h('h2', null, 'Reconcile'),
    h('p', { class: 'rc-lead' },
      'Places where two of your own records say different things. Each pair is quoted from the record itself, with a link back to it. Nothing here is diagnosed or advised, and no record is ever changed: what you save is your own decision, kept against these exact records.'));
  const list = h('div', { class: 'rc-list', role: 'list' });
  const status = h('p', { class: 'rc-status', role: 'status', 'aria-live': 'polite' });
  root.appendChild(head);
  root.appendChild(list);
  root.appendChild(status);

  function signal() { return live.controller.signal; }

  async function call(op, extra) {
    const body = { op, ...extra };
    if (op !== 'view' && state.rev != null) body.rev = state.rev;
    const opts = { method: 'POST', body, signal: signal() };
    if (ctx.signal) {
      // honour an outside abort as well as our own
      const outer = ctx.signal;
      if (outer.aborted) throw new DOMException('aborted', 'AbortError');
      const onAbort = () => live.controller.abort();
      outer.addEventListener('abort', onAbort, { once: true });
      live.controller.signal.addEventListener('abort', () => outer.removeEventListener('abort', onAbort), { once: true });
    }
    return ctx.api(ENDPOINT, opts);
  }

  function say(msg) { status.textContent = msg || ''; }

  function when(date) { return date ? `dated ${date}` : 'no date recorded'; }

  function sourceBlock(s, side) {
    const href = safeHref(s.href);
    const children = [
      h('div', { class: 'rc-src-top' },
        h('span', { class: 'rc-side' }, side === 'a' ? 'Record A' : 'Record B'),
        h('span', { class: 'rc-src-when' }, when(s.date)),
        h('span', { class: 'rc-src-kind' }, String(s.kind || ''))),
      h('div', { class: 'rc-src-title' }, String(s.title || '')),
      h('p', { class: 'rc-src-excerpt' }, String(s.excerpt || '')),
    ];
    if (href) {
      children.push(h('a', { class: 'rc-src-link', href, target: '_blank', rel: 'noopener' },
        'Open the original record'));
    }
    return h('div', { class: 'rc-src' }, ...children);
  }

  function renderConflict(c) {
    const card = h('article', { class: 'rc-card', role: 'listitem', 'data-rc-id': c.id });
    const top = h('div', { class: 'rc-card-top' },
      h('h3', { class: 'rc-title' }, String(c.title || 'Disagreement')),
      h('span', { class: `rc-chip rc-chip-${c.status || 'open'}` },
        c.status === 'open' ? 'open' : c.status));
    card.appendChild(top);
    const quals = Array.isArray(c.qualifiers) ? c.qualifiers : [];
    if (quals.length) {
      card.appendChild(h('p', { class: 'rc-quals' },
        quals.map((q) => q === 'temporality_unknown' ? 'one side has no date recorded'
          : q === 'absence_statement' ? 'one side is a blanket statement, not a specific contradiction'
            : String(q)).join(' · ')));
    }
    const pair = h('div', { class: 'rc-pair' }, sourceBlock(c.sources[0], 'a'), sourceBlock(c.sources[1], 'b'));
    const compare = h('button', { type: 'button', class: 'rc-btn rc-compare', 'aria-expanded': 'true' }, 'Hide the quoted words');
    compare.addEventListener('click', () => {
      const open = pair.style.display !== 'none';
      pair.style.display = open ? 'none' : '';
      compare.textContent = open ? 'Show the quoted words' : 'Hide the quoted words';
      compare.setAttribute('aria-expanded', String(!open));
    });
    card.appendChild(compare);
    card.appendChild(pair);

    if (c.note) card.appendChild(h('p', { class: 'rc-note' }, `Your note: ${c.note}`));
    if (c.decision) card.appendChild(h('p', { class: 'rc-decision' },
      c.decision === 'a' ? 'You marked record A as the one you believe.'
        : c.decision === 'b' ? 'You marked record B as the one you believe.'
          : 'You marked this as unclear.'));

    // actions — every button carries its own listener (no delegation needed)
    const actions = h('div', { class: 'rc-actions' });
    const noteBox = h('textarea', { class: 'rc-note-input', rows: '3',
      placeholder: 'Your own words: which entry do you believe, and why?' });
    const act = (label, fn) => {
      const b = h('button', { type: 'button', class: 'rc-btn' }, label);
      b.addEventListener('click', () => { if (live.on) { lastErr = ''; fn(); } });
      return b;
    };
    const clarifyBtn = act('Save my clarification', () => {
      const note = String(noteBox.value || '').trim();
      if (!note) { say('Write a sentence or two before saving your clarification.'); return; }
      run(() => call('clarify', { conflict_id: c.id, hashes: c.sources.map((s) => s.hash), note })).then(refresh).catch(showErr);
    });
    const adjA = act('Record A is right', () => adjudicate(c, 'a'));
    const adjB = act('Record B is right', () => adjudicate(c, 'b'));
    const adjU = act('Not sure', () => adjudicate(c, 'unclear'));
    const reopenBtn = act('Reopen', () => {
      run(() => call('reopen', { conflict_id: c.id, hashes: c.sources.map((s) => s.hash) })).then(refresh).catch(showErr);
    });
    const questionBtn = act('Prepare a question', () => {
      run(() => call('question', { conflict_id: c.id, hashes: c.sources.map((s) => s.hash) }))
        .then((res) => {
          if (!live.on || !res) return;
          questionOut.textContent = String(res.question || '');
          questionOut.hidden = false;
          say('A question is drafted below. Copy it to your notes; nothing is sent anywhere.');
        })
        .catch(showErr);
    });
    const questionOut = h('p', { class: 'rc-question', hidden: true });
    actions.append(noteBox, clarifyBtn);
    actions.append(adjA, adjB, adjU);
    actions.append(reopenBtn, questionBtn, questionOut);
    card.appendChild(actions);
    return card;
  }

  function adjudicate(c, decision) {
    run(() => call('adjudicate', { conflict_id: c.id, hashes: c.sources.map((s) => s.hash), decision })).then(refresh).catch(showErr);
  }

  let reFetchTried = false;
  let lastErr = '';
  function showErr(err) {
    if (!live.on) return;
    if (err && err.name === 'AbortError') return;
    lastErr = err && err.message ? String(err.message) : 'Something went wrong. Please try again.';
    say(lastErr);
    // a stale cut or a changed record: the server's word wins, re-fetch fresh —
    // but only once per load, so a persistently failing endpoint never loops
    if (!reFetchTried) {
      reFetchTried = true;
      refresh();
    }
  }

  function run(fn) {
    if (state.busy) return Promise.resolve(null);
    state.busy = true;
    say('Working…');
    return fn().finally(() => { state.busy = false; });
  }

  function render(data) {
    state.data = data;
    if (data && data.rev != null) state.rev = data.rev;
    list.textContent = '';
    const conflicts = (data && Array.isArray(data.conflicts)) ? data.conflicts : [];
    if (!conflicts.length) {
      list.appendChild(h('p', { class: 'rc-empty' },
        'No disagreements found between your records right now. This desk only looks at what your own records say; it is not a check of your health.'));
      say('');
      return;
    }
    for (const c of conflicts) list.appendChild(renderConflict(c));
    // a server refusal stays on screen through the re-render; the next
    // successful patient action clears it
    if (lastErr) say(lastErr);
    else say(`${conflicts.length} disagreement${conflicts.length === 1 ? '' : 's'} shown. Your decisions are kept against these exact records.`);
  }

  async function refresh() {
    if (!live.on) return;
    try {
      const data = await call('view');
      if (!live.on) return;
      render(data);
    } catch (err) {
      showErr(err);
    }
  }

  // first paint happens through the fetch; the panel is already in the DOM
  const t = setTimeout(() => { refresh(); }, 0);
  live.timers.add(t);

  return function cleanup() {
    live.on = false;
    for (const id of live.timers) clearTimeout(id);
    live.timers.clear();
    try { live.controller.abort(); } catch { /* already gone */ }
    list.textContent = '';
    status.textContent = '';
    root.classList.remove('lane-ask-reconcile');
  };
}

export default { mount };