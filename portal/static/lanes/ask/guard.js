/* static/lanes/ask/guard.js — the Guardian desk panel.
 *
 * Care loops that stay open until the person closes them. Named export
 * mount(root, ctx) renders synchronously and returns a cleanup function;
 * every async repaint is guarded by a generation counter so a late reply
 * after destroy can never touch the DOM. ctx.api('/api/ask/desk/guard',
 * {method:'POST', body:{op, ...}, signal:ctx.signal}) returns data directly.
 * Kit h only, textContent for text, safe /app/ hrefs only, no storage, no
 * automatic clinical close (the reason box is the person's own words).
 */
import { h } from '../../kit/balm.js';

const API = '/api/ask/desk/guard';
const STATE_LABEL = { overdue: 'Overdue', due_soon: 'Due soon', upcoming: 'Upcoming',
  no_due: 'No due date', closed: 'Closed' };

function val(el) { return String((el && el.value) || ''); }

function safeHref(href) {
  const s = String(href == null ? '' : href);
  return /^\/app\/[a-z][a-z0-9-]*(?:#[A-Za-z0-9_.:=\-]{1,160})?$/.test(s) ? s : null;
}

export function mount(root, ctx) {
  let destroyed = false;
  let generation = 0;          // bump on every refetch; stale replies drop
  let view = null;             // last good view data
  let error = '';
  const inFlight = new Set();  // op keys with a post not yet settled

  root.classList.add('guard-root');

  const status = h('p', { class: 'guard-status', role: 'status', 'aria-live': 'polite' });
  const body = h('div', { class: 'guard-body' });
  root.append(h('h2', { class: 'guard-head' }, 'Guardian'), status, body);

  /* ------------------------------------------------------------- posting */
  async function post(op, extra = {}) {
    if (destroyed) return null;
    // a duplicate click cannot double-post the same op on the same loop (or
    // the same add): the first post owns the key until it settles
    const key = `${op}:${extra.id ?? ''}:${extra.kind ?? ''}:${extra.title ?? ''}`;
    if (inFlight.has(key)) return null;
    inFlight.add(key);
    const gen = generation;
    try {
      const out = await ctx.api(API, { method: 'POST', body: { op, ...extra, rev:view?.rev }, signal: ctx.signal });
      if (destroyed || gen !== generation) return out;   // stale: drop silently
      error = '';
      await refetch(gen);
      return out;
    } catch (e) {
      if (!destroyed && gen === generation) {
        error = (e && e.message) ? String(e.message) : 'Something went wrong.';
        render();
      }
      return null;
    } finally {
      inFlight.delete(key);   // a failure must never lock the op out
    }
  }

  async function refetch(gen) {
    try {
      const data = await ctx.api(API, { method: 'POST', body: { op: 'view' }, signal: ctx.signal });
      if (destroyed || gen !== generation) return;
      view = data;
      render();
    } catch (e) {
      if (!destroyed && gen === generation) {
        error = (e && e.message) ? String(e.message) : 'Could not load the desk.';
        render();
      }
    }
  }

  function refetchNow() { generation += 1; return refetch(generation); }

  /* -------------------------------------------------------------- pieces */
  const btn = (label, cls, fn, attrs = {}) => {
    const b = h('button', { type: 'button', class: `guard-btn ${cls}`, ...attrs }, label);
    b.addEventListener('click', () => { if (!destroyed) fn(b); });
    return b;
  };

  function evidenceBlock(loop) {
    const wrap = h('div', { class: 'guard-ev' });
    for (const ev of loop.evidence || []) {
      const href = safeHref(ev.href);
      const when = ev.date ? ` · ${ev.date}` : '';
      const label = `${ev.title || ev.ref || 'Evidence'}${when}`;
      wrap.appendChild(href
        ? h('a', { class: 'guard-ev-link', href }, label)
        : h('span', { class: 'guard-ev-plain' }, label));
    }
    if (!(loop.evidence || []).length) {
      wrap.appendChild(h('span', { class: 'guard-ev-none' }, 'No evidence linked yet.'));
    }
    return wrap;
  }

  function loopCard(loop, candidates) {
    const card = h('article', { class: 'guard-loop', 'data-state': loop.state, 'data-id': loop.id });
    const head = h('div', { class: 'guard-loop-head' });
    head.append(
      h('span', { class: `guard-state guard-state-${loop.state}` }, STATE_LABEL[loop.state] || loop.state),
      h('h3', { class: 'guard-loop-title' }, loop.title),
    );
    card.appendChild(head);

    const meta = [];
    if (loop.kind_label) meta.push(loop.kind_label);
    if (loop.due) meta.push(`Due ${loop.due}`);
    if (loop.stage_label) meta.push(`Stage: ${loop.stage_label}`);
    if (loop.origin === 'roundtable') meta.push('From your Round Table');
    card.appendChild(h('p', { class: 'guard-meta' }, meta.join(' · ')));

    // stages, as a plain ordered list (evidence-linked progression)
    if ((loop.stages || []).length) {
      const ol = h('ol', { class: 'guard-stages' });
      loop.stages.forEach((s, i) => {
        ol.appendChild(h('li', { class: i < loop.stage ? 'guard-stage-done' : (i === loop.stage ? 'guard-stage-now' : '') }, s));
      });
      card.appendChild(ol);
    }

    card.appendChild(evidenceBlock(loop));

    if (loop.status === 'completed') {
      card.appendChild(h('p', { class: 'guard-reason-done' }, `Closed with your reason: ${loop.completed_reason || '—'}`));
      card.appendChild(btn('Reopen', 'guard-reopen-btn', () => post('reopen', { id: loop.id })));
      return card;
    }

    if (loop.status === 'acknowledged') {
      card.appendChild(h('p', { class: 'guard-ack-note' }, 'You have reviewed this. It stays open until you complete it.'));
    }

    // link evidence: pick one of this person's own records
    if ((candidates || []).length) {
      const sel = h('select', { class: 'guard-link-select', 'aria-label': 'Record to link as evidence' });
      for (const c of candidates) {
        const when = c.date ? ` (${c.date})` : '';
        sel.appendChild(h('option', { value: c.ref }, `${c.title || c.ref}${when}`));
      }
      const row = h('div', { class: 'guard-link-row' });
      row.append(sel, btn('Link as evidence', 'guard-link-btn', () => post('link', { id: loop.id, ref: val(sel) })));
      card.appendChild(row);
    }

    const actions = h('div', { class: 'guard-actions' });
    if (loop.status === 'open') {
      actions.appendChild(btn('Acknowledge', 'guard-ack-btn', () => post('acknowledge', { id: loop.id })));
    }
    const reason = h('input', { type: 'text', class: 'guard-reason',
      'aria-label': 'Your reason for closing this loop', placeholder: 'Your reason for closing…',
      maxlength: '500' });
    const completeBtn = btn('Complete', 'guard-complete-btn', () => {
      const why = val(reason).trim();
      if (!why) { reason.focus(); return; }   // a close always carries the person's reason
      post('complete', { id: loop.id, reason: why });
    });
    actions.append(reason, completeBtn);
    card.appendChild(actions);
    return card;
  }

  function addForm(kinds) {
    const form = h('div', { class: 'guard-add' });
    const kindSel = h('select', { class: 'guard-kind', 'aria-label': 'Kind of loop' });
    for (const [key, k] of Object.entries(kinds || {})) {
      kindSel.appendChild(h('option', { value: key }, k.label || key));
    }
    const title = h('input', { type: 'text', class: 'guard-title', 'aria-label': 'What is being tracked',
      placeholder: 'What are you waiting on?', maxlength: '200' });
    const due = h('input', { type: 'date', class: 'guard-due', 'aria-label': 'Due date (optional)' });
    const submit = btn('Add loop', 'guard-add-btn', () => {
      const t = val(title).trim();
      if (!t) { title.focus(); return; }
      post('add', { kind: val(kindSel), title: t, due: val(due) });
    });
    form.append(kindSel, title, due, submit);
    return form;
  }

  /* -------------------------------------------------------------- render */
  function render() {
    if (destroyed) return;
    while (body.firstChild) body.removeChild(body.firstChild);
    status.textContent = error || '';
    status.classList.toggle('guard-status-error', Boolean(error));
    if (!view) {
      body.appendChild(h('p', { class: 'guard-empty' }, error ? 'Could not load the desk.' : 'Loading…'));
      return;
    }
    body.appendChild(h('p', { class: 'guard-note' }, view.note || ''));
    const counts = view.counts || {};
    body.appendChild(h('p', { class: 'guard-counts' },
      `${counts.open || 0} open · ${counts.acknowledged || 0} acknowledged · ${counts.closed || 0} closed`
      + (counts.overdue ? ` · ${counts.overdue} overdue` : '')));
    const list = h('div', { class: 'guard-list' });
    for (const loop of view.loops || []) list.appendChild(loopCard(loop, view.candidates));
    if (!(view.loops || []).length) {
      list.appendChild(h('p', { class: 'guard-empty' }, 'No care loops yet. Add one below.'));
    }
    body.appendChild(list);
    body.appendChild(h('h3', { class: 'guard-add-head' }, 'Add a care loop'));
    body.appendChild(addForm(view.kinds));
  }

  render();                 // synchronous first paint (Loading…)
  refetchNow();             // then the real view, generation-guarded

  return function cleanup() {
    destroyed = true;
    generation += 1;        // any in-flight reply is now stale
    while (root.firstChild) root.removeChild(root.firstChild);
  };
}

export default { mount };
