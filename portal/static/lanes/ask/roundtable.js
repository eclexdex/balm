/* BALM Round Table — one table before, during and after a visit.
 *
 * The person's own workspace: an agenda they ordered, a concise brief with
 * links to the records that carry it (editable, printable), a checklist,
 * in-session notes (typed notes are first-class; the microphone is a strict
 * opt-in the person starts and stops themselves, and nothing lands in the
 * notes until they add it), an encounter-note comparison, open questions,
 * action proposals the person reviews and confirms (confirmation is handed
 * to the parent, which invokes the Guardian — nothing is automatic), and a
 * clarification message that stays a draft: this panel never sends or shares.
 *
 * Rules this file keeps:
 *  - mount(root, ctx) returns its cleanup synchronously; every pending call
 *    is aborted on destroy and every late reply for an old mount or an old
 *    op is discarded (stale cuts). A microphone allow that lands after
 *    unmount is stopped track by track and never recorded.
 *  - Every op posts {op, rev, ...} to /api/ask/desk/roundtable through ctx.api
 *    with the signal; the rev the parent returned rides every non-view op.
 *    After a save the returned fresh workspace is what renders — never a
 *    locally guessed one.
 *  - Nothing is saved implicitly. Free text lives in state.draft / state.addText
 *    and survives every re-render (flash notices, expiry, another section
 *    saving); a failed save keeps the typed words, and a successful one is
 *    what clears the box.
 *  - The microphone: consent tick required, started and stopped by hand only,
 *    auto-stops at the 20 s the parent's transcribe supports, stops honestly
 *    when the track ends (permission revoked) or the recorder errors, and a
 *    transcription is APPENDED to what the person typed — never a overwrite.
 *    It is only ever a draft: no note is saved until 'Add note' is tapped.
 *  - The Guardian: only the person's own Confirm starts a handoff; failures
 *    say so and offer an explicit 'Send to the Guardian' retry; an in-flight
 *    or already-acked handoff is never re-fired (no silent duplication), and
 *    the server records the ack via proposal_handoff so remounts do not nag.
 *  - kit h() + textContent only (never raw HTML); hrefs only through the
 *    /app/... allowlist; no localStorage, no URL data, no remote anything,
 *    no browser SpeechRecognition, no automatic AI.
 *  - No medical advice: BALM quotes and links the person's own items and
 *    records; the brief's words stay the person's. */
import { h } from '../../kit/balm.js';

const DESK = '/api/ask/desk/roundtable';
const CORTEX = '/api/ask/cortex';
const PHASES = [['before', 'Before'], ['during', 'During'], ['after', 'After']];
const ARM_MS = 8000;
const REC_MAX_MS = 20000;   // ctx.transcribe accepts at most a 20 s clip — stop inside it

const safeHref = (href) => {
  const s = String(href == null ? '' : href);
  return /^\/app\/[a-z][a-z0-9-]*(?:#[A-Za-z0-9_.:=\-]{1,160})?$/.test(s) ? s : null;
};
const fmtDay = (iso) => /^\d{4}-\d{2}-\d{2}$/.test(String(iso || '')) ? iso : '';

export function mount(root, ctx) {
  const h_ = (ctx && ctx.h) || h;
  const live = { on: true, aborts: new Set(), timers: new Set() };
  const state = {
    data: null, rev: '', seq: 0, err: '', notice: '', loadError: '',
    editingAgenda: null, answering: null, armClear: false,
    consent: false, recording: false, recorder: null, stream: null,
    // Free text the person has typed but not saved. null = "follow the server".
    draft: { note: '', encounter: null, clarifyTo: null, clarify: null, brief: null, answer: '' },
    addText: {},        // one-line inputs, keyed per form
    guardian: {},       // proposal id -> 'sending' | 'ok' | 'failed' (this mount)
    cortex: { q: '', result: null, err: '', busy: false },
  };

  /* ------------------------------------------------------------ api */
  // All writes in a workspace use the previous acknowledged revision. A read
  // from Cortex may race another search but must never supersede a save.
  let tail = Promise.resolve();
  const pending = new Map();
  function call(op, extra, path = DESK) {
    if (path !== DESK || op === 'view') return request(op, extra, path);
    const key = JSON.stringify([op,extra]);
    if (pending.has(key)) return pending.get(key);
    const job = tail.then(async () => {
      if (!live.on) return null;
      const data = await request(op,extra,path);
      if (live.on && data && !data.__error && typeof data.rev === 'string') state.rev = data.rev;
      return data;
    });
    pending.set(key,job);
    const done = () => {pending.delete(key);};
    tail = job.then(done,done);
    return job;
  }
  async function request(op, extra, path) {
    const body = path === DESK ? { op, ...(extra || {}) } : { ...(extra || {}) };
    if (path === DESK && op !== 'view') body.rev = state.rev;
    const own = typeof AbortController === 'function' ? new AbortController() : null;
    const abort = () => { if (own) { try { own.abort(); } catch { /* gone */ } } };
    live.aborts.add(abort);
    const opts = { method: 'POST', body, signal: own ? own.signal : ctx.signal };
    if (own && ctx.signal && typeof ctx.signal.addEventListener === 'function') {
      ctx.signal.addEventListener('abort', abort, { once: true });
    }
    const n = path === DESK ? null : ++state.seq;
    let out;
    try {
      out = await ctx.api(path, opts);
    } catch (e) {
      live.aborts.delete(abort);
      if (!live.on || (n !== null && n !== state.seq)) return null;
      return { __error: (e && (e.message || e.code)) || 'The table could not be reached.' };
    }
    live.aborts.delete(abort);
    if (!live.on || (n !== null && n !== state.seq)) return null;      // stale: a newer op won
    return out;
  }

  /** Runs a desk op; true only when the fresh workspace came back. */
  async function run(op, extra) {
    const out = await call(op, extra);
    if (!live.on || !out) return false;
    if (out.__error) { state.err = out.__error; render(); return false; }
    if (out && typeof out === 'object') {
      if (typeof out.rev === 'string') state.rev = out.rev;
      state.data = out;
      state.err = '';
    }
    render();
    return true;
  }

  async function refetch() {
    const out = await call('view', {});
    if (!live.on || !out || out.__error) {
      if (live.on && out && out.__error) { state.loadError = out.__error; render(); }
      return;
    }
    if (typeof out.rev === 'string') state.rev = out.rev;
    state.data = out;
    state.loadError = '';
    render();
  }

  /* --------------------------------------------------------- builders */
  const btn = (label, cls, fn, attrs = null) => {
    const b = h_('button', { class: `rt-btn ${cls || ''}`.trim(), type: 'button', ...(attrs || {}) }, label);
    b.addEventListener('click', (ev) => { ev.preventDefault(); fn(ev); });
    return b;
  };
  const link = (href, text) => {
    const safe = safeHref(href);
    return safe ? h_('a', { class: 'rt-link', href: safe }, text) : h_('span', { class: 'rt-link-plain' }, text);
  };
  const evidenceRow = (items) => {
    const links = (Array.isArray(items) ? items : []).filter((e) => e && e.href);
    if (!links.length) return null;
    return h_('span', { class: 'rt-evidence' },
      ' From: ', ...links.map((e, i) => h_('span', {}, i ? '; ' : '',
        link(e.href, `${e.card_title || e.kind || 'record'}${fmtDay(e.date) ? ` · ${fmtDay(e.date)}` : ''}`))));
  };
  const rowActions = (row, ...nodes) => {
    row.appendChild(h_('span', { class: 'rt-actions' }, ...nodes));
    return row;
  };
  const li = (cls, ...children) => { const n = h_('li', { class: cls }, ...children); return n; };

  /** Keeps a text field's typed value across re-renders. */
  const keep = (el, initial, save) => {
    el.value = initial == null ? '' : String(initial);
    el.addEventListener('input', () => { save(el.value); });
    return el;
  };
  /** Submitting works with Enter and with the button on stubs and real forms. */
  const submitter = (form) => () => {
    if (typeof form.requestSubmit === 'function') form.requestSubmit();
    else if (typeof form.dispatch === 'function') form.dispatch('submit');
  };

  const empty = (words) => h_('p', { class: 'rt-empty' }, words);
  const notice = () => (state.notice ? h_('p', { class: 'rt-notice', role: 'status' }, state.notice) : null);
  function flash(words) {
    state.notice = words;
    render();
    const t = setTimeout(() => { if (live.on && state.notice === words) { state.notice = ''; render(); } }, 6000);
    live.timers.add(t);
  }

  /* ------------------------------------------------------------ parts */
  function phaseTabs() {
    const tabs = h_('div', { class: 'rt-phases', role: 'tablist', 'aria-label': 'Visit phase' });
    for (const [id, label] of PHASES) {
      const on = (state.data && state.data.phase) === id;
      tabs.appendChild(btn(label, `rt-phase${on ? ' rt-on' : ''}`, () => run('phase_set', { phase: id }),
        { 'aria-pressed': on ? 'true' : 'false' }));
    }
    return tabs;
  }

  function addForm(labelText, placeholder, key, onAdd) {
    const input = keep(h_('input', { class: 'rt-input', type: 'text', placeholder, maxlength: '300',
      'aria-label': labelText }), state.addText[key], (v) => { state.addText[key] = v; });
    const form = h_('form', { class: 'rt-form' }, input, btn('Add', 'rt-add', () => submitter(form)()));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const text = String(input.value || '').trim();
      if (!text) { flash('Write it first.'); return; }
      if (await onAdd(text)) { input.value = ''; state.addText[key] = ''; }   // cleared only on success
    });
    return form;
  }

  function agendaSection() {
    const d = state.data || {};
    const items = Array.isArray(d.agenda) ? d.agenda : [];
    const list = h_('ul', { class: 'rt-list' });
    items.forEach((item, at) => {
      const textNode = state.editingAgenda === item.id
        ? editRow(item, () => { state.editingAgenda = null; render(); })
        : h_('span', { class: ['rt-item-text', item.done ? 'rt-done' : ''].join(' ') }, item.text);
      const row = li('rt-row', btn(item.done ? 'Done ✓' : 'Tick', 'rt-tick',
        () => run('agenda_done', { id: item.id, done: !item.done }),
        { 'aria-pressed': item.done ? 'true' : 'false' }), textNode);
      const ev = evidenceRow(item.evidence);
      if (ev) row.insertBefore(ev, row.childNodes[2] || null);
      rowActions(row,
        btn('↑', 'rt-up', () => run('agenda_move', { id: item.id, dir: 'up' }), { 'aria-label': 'Move up' }),
        btn('↓', 'rt-down', () => run('agenda_move', { id: item.id, dir: 'down' }), { 'aria-label': 'Move down' }),
        btn('Edit', 'rt-edit', () => { state.editingAgenda = item.id; render(); }),
        btn('Delete', 'rt-del', () => run('agenda_delete', { id: item.id })));
      list.appendChild(row);
    });
    return section('Agenda — in your order', [
      items.length ? list : empty('Nothing yet. Add the first thing you want to raise.'),
      addForm('New agenda item', 'What do you want to ask about?', 'agenda',
        (text) => run('agenda_add', { text })),
    ]);
  }

  function editRow(item, cancel) {
    const key = `edit:${item.id}`;
    const initial = state.addText[key] !== undefined ? state.addText[key] : item.text;
    const input = keep(h_('input', { class: 'rt-input', type: 'text', maxlength: '300',
      'aria-label': 'Edit agenda item' }), initial, (v) => { state.addText[key] = v; });
    return h_('span', { class: 'rt-editing' }, input,
      btn('Save', 'rt-save', async () => {
        const text = String(input.value || '').trim();
        if (!text) { flash('Write it first.'); return; }
        cancel();
        if (await run('agenda_edit', { id: item.id, text })) delete state.addText[key];
      }),
      btn('Cancel', 'rt-cancel', cancel));
  }

  function briefSection() {
    const d = state.data || {};
    const brief = d.brief || {};
    const nodes = [];
    if (brief.edited) {
      nodes.push(h_('p', { class: 'rt-brief-text' }, brief.text));
      nodes.push(h_('p', { class: 'rt-hint' }, 'This is your own wording. BALM adds nothing to it.'));
    } else if (Array.isArray(brief.blocks) && brief.blocks.length) {
      const list = h_('ul', { class: 'rt-list rt-brief-blocks' });
      for (const b of brief.blocks) {
        const row = li('rt-row', h_('span', { class: ['rt-item-text', b.done ? 'rt-done' : ''].join(' ') },
          b.kind === 'agenda' ? `Ask: ${b.text}` : b.kind === 'question' ? `Ask: ${b.text}` : `Action: ${b.text}`,
          b.kind === 'action' && b.due ? ` (by ${b.due})` : ''));
        const ev = evidenceRow(b.evidence);
        if (ev) row.appendChild(ev);
        list.appendChild(row);
      }
      nodes.push(list);
      nodes.push(h_('p', { class: 'rt-hint' }, 'Built only from what you typed and the records that carry it.'));
    } else {
      nodes.push(empty('The brief fills itself in from your agenda, questions and confirmed actions.'));
    }
    const area = keep(h_('textarea', { class: 'rt-area', rows: '4', 'aria-label': 'Write your own brief',
      placeholder: 'Or write the brief in your own words…' }),
      state.draft.brief !== null ? state.draft.brief : (brief.edited ? brief.text : ''),
      (v) => { state.draft.brief = v; });
    nodes.push(h_('div', { class: 'rt-form' },
      btn('Write my own brief', 'rt-edit', () => { state.showBriefEdit = true; render(); })));
    nodes.push(h_('p', {},
      btn('Print this brief', 'rt-print', () => {
        if (typeof window !== 'undefined' && typeof window.print === 'function') window.print();
        else flash('Printing is not available here.');
      })));
    if (state.showBriefEdit) {
      nodes.push(area, h_('div', { class: 'rt-form' },
        btn('Save my brief', 'rt-save', async () => {
          const text = String(area.value || '').trim();
          if (!text) { flash('Write it first.'); return; }
          state.showBriefEdit = false;
          if (await run('brief_edit', { text })) { state.draft.brief = null; render(); }
        }),
        btn('Use BALM\u2019s built brief', 'rt-cancel', () => {
          state.showBriefEdit = false;
          state.draft.brief = null;
          run('brief_reset', {});
        }),
        btn('Cancel', 'rt-cancel', () => { state.showBriefEdit = false; render(); })));
    }
    nodes.push(cortexBox());
    return section('Brief to bring', nodes);
  }

  function cortexBox() {
    const c = state.cortex;
    const input = h_('input', { class: 'rt-input', type: 'text', placeholder: 'Look something up in your records',
      'aria-label': 'Look up' });
    input.value = c.q;
    input.addEventListener('input', () => { c.q = input.value; });
    const out = h_('div', { class: 'rt-cortex-results' });
    if (c.err) out.appendChild(h_('p', { class: 'rt-notice' }, c.err));
    const result = c.result;
    if (result && Array.isArray(result.sources)) {
      if (!result.sources.length) out.appendChild(empty('Nothing in your records for that.'));
      for (const s of result.sources) {
        if (!s || !s.title) continue;
        const label = `${s.card_title || s.kind || 'record'}${fmtDay(s.date) ? ` · ${fmtDay(s.date)}` : ''} — ${s.title}`;
        out.appendChild(li('rt-row', link(s.href, label)));
      }
    }
    const go = async () => {
      const q = String(input.value || '').trim();
      c.q = q;
      if (!q) { c.result = null; c.err = ''; render(); return; }
      c.busy = true; c.err = '';
      render();
      const out2 = await call('search', { q }, CORTEX);
      c.busy = false;
      if (!live.on) return;
      if (!out2 || out2.__error) { c.err = (out2 && out2.__error) || 'Lookup is not available right now.'; c.result = null; }
      else c.result = out2;
      render();
    };
    const form = h_('form', { class: 'rt-form' }, input,
      btn(c.busy ? 'Looking…' : 'Look up', 'rt-lookup', () => submitter(form)()));
    form.addEventListener('submit', (ev) => { ev.preventDefault(); go(); });
    return h_('div', { class: 'rt-cortex' }, form, out);
  }

  function checklistSection() {
    const d = state.data || {};
    const items = Array.isArray(d.checklist) ? d.checklist : [];
    const list = h_('ul', { class: 'rt-list' });
    for (const item of items) {
      const row = li('rt-row', btn(item.done ? 'Done ✓' : 'Tick', 'rt-tick',
        () => run('checklist_done', { id: item.id, done: !item.done }),
        { 'aria-pressed': item.done ? 'true' : 'false' }),
      h_('span', { class: ['rt-item-text', item.done ? 'rt-done' : ''].join(' ') }, item.text));
      const ev = evidenceRow(item.evidence);
      if (ev) row.appendChild(ev);
      rowActions(row, btn('Delete', 'rt-del', () => run('checklist_delete', { id: item.id })));
      list.appendChild(row);
    }
    return section('Checklist', [
      items.length ? list : empty('Nothing to carry yet — medicines, cards, the imaging disc…'),
      addForm('New checklist item', 'Something to bring or do', 'checklist',
        (text) => run('checklist_add', { text })),
    ]);
  }

  function notesSection() {
    const d = state.data || {};
    const items = Array.isArray(d.notes) ? d.notes : [];
    const list = h_('ul', { class: 'rt-list' });
    for (const item of items) {
      list.appendChild(li('rt-row',
        h_('span', { class: 'rt-item-text' }, item.text),
        h_('span', { class: 'rt-src' }, item.source === 'transcription' ? 'from your recording' : 'typed'),
        h_('span', { class: 'rt-actions' }, btn('Delete', 'rt-del', () => run('note_delete', { id: item.id })))));
    }
    const area = keep(h_('textarea', { class: 'rt-area', rows: '3', 'aria-label': 'New note',
      placeholder: 'Write what the clinician just said…' }), state.draft.note,
    (v) => { state.draft.note = v; });
    const nodes = [items.length ? list : empty('Nothing noted yet. Notes stay here until you delete them.')];
    const canTranscribe = ctx && typeof ctx.transcribe === 'function';
    const consentBox = h_('input', { class: 'rt-consent', type: 'checkbox' });
    consentBox.checked = state.consent;
    consentBox.addEventListener('change', () => {
      state.consent = consentBox.checked === true;
      if (!state.consent) {
        voiceEpoch++; opening = false;
        transfer?.abort(); transfer = null;
        if (state.stream || state.recording) stopRecording('Consent withdrawn. Clip discarded.', false);
      }
    });
    nodes.push(h_('div', { class: 'rt-form' },
      area,
      btn('Add note', 'rt-add', async () => {
        const text = String(area.value || '').trim();
        if (!text) { flash('Write it first.'); return; }
        // the words leave the box only when the server says they are kept
        const source = state.draft.transcribed ? 'transcription' : 'manual';
        if (await run('note_add', {text, source})) {
          if (String(state.draft.note || '').trim() === text) {
            state.draft.note = ''; state.draft.transcribed = false;
          }
          render();
        }
      })));
    if (canTranscribe) {
      const consentRow = h_('label', { class: 'rt-consent-row' }, consentBox,
        h_('span', {}, 'Everyone present agrees to recording and local transcription. Clips stop at 20 seconds. Uncheck to cancel.'));
      const startStop = state.recording
        ? btn('Stop recording', 'rt-rec rt-on', () => stopRecording())
        : btn('Start recording', 'rt-rec', startRecording);
      nodes.push(consentRow, h_('div', { class: 'rt-form' }, startStop,
        h_('span', { class: 'rt-hint' }, 'Recording never adds a note by itself: you read it back and add it.')));
    } else {
      nodes.push(h_('p', { class: 'rt-hint' }, 'Recording is not available here — type your notes instead.'));
    }
    return section('Notes for this visit', nodes);
  }

  /* ------------------------------------------------------- recording */
  let voiceEpoch = 0, opening = false, transfer = null, stopTimer = null;
  function startRecording() {
    if (!state.consent) { flash('Tick the consent box first — the microphone only runs when you start it.'); return; }
    if (state.recording || opening || transfer) return;
    const epoch = ++voiceEpoch;
    const nav = typeof navigator !== 'undefined' ? navigator : null;
    if (!nav || !nav.mediaDevices || typeof nav.mediaDevices.getUserMedia !== 'function'
        || typeof MediaRecorder !== 'function') {
      flash('Recording is not available on this device — type your notes instead.');
      return;
    }
    opening = true;
    nav.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      if (epoch === voiceEpoch) opening = false;
      if (!live.on || !state.consent || epoch !== voiceEpoch) {
        stream.getTracks().forEach(t => t.stop()); return;
      }
      state.stream = stream;
      for (const track of stream.getTracks()) {
        track.onended = () => {
          if (live.on && state.stream === stream) stopRecording('The microphone was taken away — recording stopped and the clip was discarded.', false);
        };
      }
      const rec = new MediaRecorder(stream);
      state.recorder = rec;
      const chunks = [];
      rec.ondataavailable = ev => { if (ev.data) chunks.push(ev.data); };
      rec.onerror = () => {
        if (live.on && rec === state.recorder) stopRecording('The recording stopped. Your typed notes are untouched.', false);
      };
      rec.onstop = async () => {
        if (!live.on || !state.consent || epoch !== voiceEpoch || typeof ctx.transcribe !== 'function') return;
        const controller = transfer = new AbortController();
        try {
          const blob = new Blob(chunks, {type: rec.mimeType || 'audio/webm'});
          const text = await ctx.transcribe(blob, controller.signal);
          if (!live.on || !state.consent || epoch !== voiceEpoch || !text) return;
          const typed = String(state.draft.note || '');
          state.draft.note = typed.trim() ? `${typed}\n${text}` : String(text);
          state.draft.transcribed = true;
          flash('Recording written into the note box — read it, then add it. Nothing is saved until you tap Add note.');
        } catch {
          if (live.on && epoch === voiceEpoch) flash('Transcription unavailable. Type your note instead.');
        } finally {
          if (transfer === controller) transfer = null;
        }
      };
      rec.start();
      state.recording = true;
      stopTimer = setTimeout(() => {
        if (live.on && rec === state.recorder) stopRecording('The recording stopped on its own at the 20-second limit.');
      }, REC_MAX_MS);
      live.timers.add(stopTimer);
      render();
    }).catch(() => {
      if (live.on && epoch === voiceEpoch) {
        opening = false;
        stopRecording('The microphone could not be started — type your notes instead.', false);
      }
    });
  }

  function stopRecording(why, keepClip = true) {
    state.recording = false;
    if (!keepClip) voiceEpoch++;
    if (stopTimer !== null) { clearTimeout(stopTimer); live.timers.delete(stopTimer); stopTimer = null; }
    try { if (state.recorder && state.recorder.state !== 'inactive') state.recorder.stop(); } catch { /* gone */ }
    if (state.stream) { try { state.stream.getTracks().forEach((t) => t.stop()); } catch { /* gone */ } state.stream = null; }
    state.recorder = null;
    render();
    if (why) flash(why);
  }

  function questionsSection() {
    const d = state.data || {};
    const items = Array.isArray(d.questions) ? d.questions : [];
    const list = h_('ul', { class: 'rt-list' });
    for (const item of items) {
      const row = li('rt-row',
        h_('span', { class: 'rt-item-text' }, item.text),
        h_('span', { class: 'rt-src' }, item.status === 'answered' ? `answered: ${item.answer}`
          : item.status === 'asked' ? 'asked' : 'open'));
      const actions = [];
      if (item.status !== 'asked') actions.push(btn('Mark asked', 'rt-asked', () => run('question_update', { id: item.id, status: 'asked' })));
      if (item.status !== 'answered') actions.push(btn('Answered', 'rt-answered', () => { state.answering = item.id; state.draft.answer = ''; render(); }));
      else actions.push(btn('Reopen', 'rt-reopen', () => run('question_update', { id: item.id, status: 'open' })));
      actions.push(btn('Delete', 'rt-del', () => run('question_delete', { id: item.id })));
      if (state.answering === item.id) {
        const ans = keep(h_('input', { class: 'rt-input', type: 'text', 'aria-label': 'Your answer',
          placeholder: 'What did they say?' }), state.draft.answer, (v) => { state.draft.answer = v; });
        actions.unshift(ans, btn('Save answer', 'rt-save', async () => {
          const answer = String(ans.value || '').trim();
          if (!answer) { flash('Write the answer first.'); return; }
          state.answering = null;
          if (await run('question_update', { id: item.id, status: 'answered', answer })) state.draft.answer = '';
        }));
      }
      rowActions(row, ...actions);
      list.appendChild(row);
    }
    return section('Open questions', [
      items.length ? list : empty('No questions yet — add what you want answered.'),
      addForm('New question', 'What do you want answered?', 'questions',
        (text) => run('question_add', { text })),
    ]);
  }

  /* ------------------------------------------------- guardian handoff */
  async function handoff(item) {
    if (!ctx || typeof ctx.propose !== 'function') return;
    const cur = state.guardian[item.id];
    if (cur === 'sending' || cur === 'ok') return;        // no silent duplication
    state.guardian[item.id] = 'sending';
    render();
    try {
      await Promise.resolve(ctx.propose({ title: item.title, due: item.due || '' }));
      if (!live.on) return;
      state.guardian[item.id] = 'ok';
      const out = await call('proposal_handoff', { id: item.id });   // record the ack server-side
      if (out && !out.__error && typeof out === 'object') {
        if (typeof out.rev === 'string') state.rev = out.rev;
        state.data = out;
      }
      flash('The Guardian has the step.');
    } catch {
      if (!live.on) return;
      state.guardian[item.id] = 'failed';
      flash('Confirmed here, but the Guardian was not reached. Use Send to the Guardian to try again.');
    }
    render();
  }

  function proposalsSection() {
    const d = state.data || {};
    const items = Array.isArray(d.proposals) ? d.proposals : [];
    const list = h_('ul', { class: 'rt-list' });
    for (const item of items) {
      const actions = [];
      if (item.state === 'proposed') {
        actions.push(btn('Confirm', 'rt-confirm', async () => {
          if (await run('proposal_confirm', { id: item.id, decision: 'confirm' })) void handoff(item);
        }), btn('Dismiss', 'rt-dismiss', () => run('proposal_dismiss', { id: item.id, decision: 'dismiss' })));
      } else if (item.state === 'confirmed') {
        if (ctx && typeof ctx.propose === 'function' && !item.handed && state.guardian[item.id] !== 'ok') {
          actions.push(btn(state.guardian[item.id] === 'sending' ? 'Sending…' : 'Send to the Guardian',
            'rt-send', () => void handoff(item)));
        }
        actions.push(btn('Reopen', 'rt-reopen', async () => {
          delete state.guardian[item.id];
          await run('proposal_reopen', { id: item.id });
        }));
      } else {
        actions.push(btn('Reopen', 'rt-reopen', async () => {
          delete state.guardian[item.id];
          await run('proposal_reopen', { id: item.id });
        }));
      }
      const src = item.state === 'confirmed'
        ? (item.handed ? 'with the Guardian' : 'confirmed here — not yet with the Guardian')
        : item.state;
      list.appendChild(li('rt-row',
        h_('span', { class: ['rt-item-text', item.state === 'dismissed' ? 'rt-done' : ''].join(' ') },
          item.title, item.due ? ` — by ${item.due}` : ''),
        h_('span', { class: 'rt-src' }, src),
        h_('span', { class: 'rt-actions' }, ...actions)));
    }
    const title = keep(h_('input', { class: 'rt-input', type: 'text', maxlength: '200',
      placeholder: 'A next step you want to review', 'aria-label': 'Proposal title' }),
    state.addText.proposal, (v) => { state.addText.proposal = v; });
    const due = h_('input', { class: 'rt-input rt-due', type: 'date', 'aria-label': 'Due day (optional)' });
    const form = h_('form', { class: 'rt-form' }, title, due, btn('Propose', 'rt-add', () => submitter(form)()));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const t = String(title.value || '').trim();
      if (!t) { flash('Write the next step first.'); return; }
      if (await run('proposal_add', { title: t, due: String(due.value || '') })) {
        title.value = '';
        state.addText.proposal = '';
        due.value = '';
      }
    });
    return section('Action proposals — you review each one', [
      items.length ? list : empty('No proposals yet. Anything you propose stays reviewable until you confirm it.'),
      form,
    ]);
  }

  function encounterSection() {
    const d = state.data || {};
    const cmp = d.comparison || {};
    const area = keep(h_('textarea', { class: 'rt-area', rows: '4', 'aria-label': 'The provider\u2019s encounter note',
      placeholder: 'Paste the note from the visit here…' }),
    state.draft.encounter !== null ? state.draft.encounter : (d.encounter_note || ''),
    (v) => { state.draft.encounter = v; });
    const nodes = [area, h_('div', { class: 'rt-form' },
      btn('Compare', 'rt-save', async () => {
        const text = String(area.value || '').trim();
        if (!text) { flash('Paste the note first.'); return; }
        if (await run('encounter_note_set', { text })) { state.draft.encounter = null; render(); }
      }),
      d.encounter_note ? btn('Remove the note', 'rt-del', async () => {
        if (await run('encounter_note_clear', {})) { state.draft.encounter = null; render(); }
      }) : null)];
    if (cmp.note_present) {
      const names = (list) => (Array.isArray(list) ? list : []).map((i) => i.text);
      nodes.push(h_('p', { class: 'rt-hint' }, 'BALM never changes the note or your records — it only says which of your items it speaks of.'));
      nodes.push(h_('div', { class: 'rt-cmp' },
        h_('p', {}, 'In the note: ', names(cmp.covered).join('; ') || 'none of your agenda items'),
        h_('p', {}, 'Not in the note (raise them): ', names(cmp.missing).join('; ') || 'nothing missing'),
        h_('p', {}, 'Your questions the note speaks of: ', names(cmp.asked_covered).join('; ') || 'none',
          cmp.asked_missing ? ` — ${cmp.asked_missing} your question(s) it does not mention` : '')));
    }
    return section('Compare the provider\u2019s note', nodes);
  }

  function clarifySection() {
    const d = state.data || {};
    const c = d.clarify || {};
    const to = keep(h_('input', { class: 'rt-input', type: 'text', maxlength: '120',
      placeholder: 'Who is this for (optional)', 'aria-label': 'Recipient' }),
    state.draft.clarifyTo !== null ? state.draft.clarifyTo : (c.to || ''),
    (v) => { state.draft.clarifyTo = v; });
    const area = keep(h_('textarea', { class: 'rt-area', rows: '3', 'aria-label': 'Draft clarification message',
      placeholder: 'Draft what you want to ask them…' }),
    state.draft.clarify !== null ? state.draft.clarify : (c.text || ''),
    (v) => { state.draft.clarify = v; });
    return section('Clarification message — a draft only', [
      h_('p', { class: 'rt-hint' }, 'BALM never sends or shares this. Save it, copy it, or print it yourself.'),
      to, area,
      h_('div', { class: 'rt-form' },
        btn('Save draft', 'rt-save', async () => {
          const text = String(area.value || '').trim();
          if (!text) { flash('Write the draft first.'); return; }
          if (await run('clarify_save', { to: String(to.value || ''), text })) {
            state.draft.clarifyTo = null;
            state.draft.clarify = null;
            render();
          }
        }),
        (c.text || c.to) ? btn('Clear draft', 'rt-del', async () => {
          if (await run('clarify_clear', {})) {
            state.draft.clarifyTo = null;
            state.draft.clarify = null;
            render();
          }
        }) : null),
    ]);
  }

  function dangerRow() {
    const armed = state.armClear;
    return h_('div', { class: 'rt-danger' },
      btn(armed ? 'Tap again to clear everything' : 'Clear the whole table', 'rt-delclear', () => {
        if (!armed) {
          state.armClear = true;
          render();
          const t = setTimeout(() => { if (live.on && state.armClear) { state.armClear = false; render(); } }, ARM_MS);
          live.timers.add(t);
          return;
        }
        state.armClear = false;
        run('clear_all', { confirm: true });
      }),
      h_('span', { class: 'rt-hint' }, 'Deletes only this table: agenda, checklist, notes, questions, proposals, drafts.'));
  }

  /* ------------------------------------------------------------ shell */
  function section(title, nodes) {
    const s = h_('section', { class: 'rt-sec' }, h_('h3', {}, title));
    for (const n of nodes) if (n) s.appendChild(n);
    return s;
  }

  let panel = null;
  function render() {
    if (!live.on) return;
    const d = state.data;
    const body = h_('div', { class: 'rt-body' });
    if (state.loadError) body.appendChild(h_('p', { class: 'rt-error', role: 'alert' },
      `${state.loadError} Your saved table is untouched.`));
    if (!d && !state.loadError) body.appendChild(h_('p', { class: 'rt-loading' }, 'Opening your table…'));
    if (d) {
      body.appendChild(phaseTabs());
      if (state.err) body.appendChild(h_('p', { class: 'rt-error', role: 'alert' }, state.err));
      const not = notice();
      if (not) body.appendChild(not);
      body.appendChild(agendaSection());
      body.appendChild(briefSection());
      body.appendChild(checklistSection());
      body.appendChild(notesSection());
      body.appendChild(encounterSection());
      body.appendChild(questionsSection());
      body.appendChild(proposalsSection());
      body.appendChild(clarifySection());
      body.appendChild(dangerRow());
    }
    const next = h_('div', { class: 'rt-root' },
      h_('h2', {}, 'Round Table'),
      h_('p', { class: 'rt-lead' }, 'One table for your visit: what you will ask, what you will bring, '
        + 'what was said, and what happens next — yours to order, edit, print and delete.'),
      body);
    if (panel && panel.parentNode === root) root.removeChild(panel);
    root.appendChild(next);
    panel = next;
  }

  render();
  refetch();

  /* ----------------------------------------------------------- cleanup */
  return function cleanup() {
    live.on = false;
    voiceEpoch++; transfer?.abort(); transfer = null;
    for (const abort of [...live.aborts]) { try { abort(); } catch { /* gone */ } }
    live.aborts.clear();
    for (const t of live.timers) clearTimeout(t);
    live.timers.clear();
    try {
      if (state.recorder && state.recorder.state !== 'inactive') state.recorder.stop();
      if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
    } catch { /* gone */ }
    state.recorder = null; state.stream = null; state.recording = false;
    if (panel && panel.parentNode === root) root.removeChild(panel);
    panel = null;
  };
}

export default { mount };
