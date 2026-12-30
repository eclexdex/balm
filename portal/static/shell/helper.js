/* BALM chat helper (ERRATA E39, E40): a round button at the bottom right of every
 * page that opens a chat with BALM's own AI. The helper can look at the person's
 * own records, labs and uploads, search the medical literature, open a page, and
 * offer a fix (a button the person presses; it runs through that card's own route).
 *
 * E40: the steps show as they happen; chats are saved for the person (sealed with
 * their key, only when they keep things in BALM) and can be reopened or deleted;
 * what the helper says about the records carries a link to the record it came
 * from; "Talk to a person" sends a request to the people who run this BALM, and
 * their answer shows here.
 *
 * Talks ONLY to this BALM server: POST /api/helper/chat (streamed), GET/DELETE
 * /api/helper/threads[/<id>], GET/POST /api/helper/support[/seen], and for a fix
 * the route the server named. No innerHTML, no inline styles, no storage APIs,
 * no direct network.
 */
import { api as kitApi, apiStream as kitApiStream, h as kitH } from '../kit/balm.js';
import { ASKABLE } from './navigator.js';

/* Relevant actions the contextual sidebar may offer per lane (W1/W2). A frozen
 * allowlist of same-site routes; unknown lanes get Home. Nothing here fires on
 * its own — every entry is a button the person presses. */
const LANE_PATH = /^\/app\/([a-z][a-z0-9-]*)$/;
const CONTEXT_ACTIONS = Object.freeze({
  records: Object.freeze([['Atlas vault', '/app/records#open=atlas:vault'], ['Timeline', '/app/timeline']]),
  imaging: Object.freeze([['My records', '/app/records'], ['Timeline', '/app/timeline']]),
  labs: Object.freeze([['Trends', '/app/insights'], ['Timeline', '/app/timeline']]),
  meds: Object.freeze([['Timeline', '/app/timeline'], ['My records', '/app/records']]),
  visit: Object.freeze([['Timeline', '/app/timeline'], ['Care', '/app/case']]),
  case: Object.freeze([['Timeline', '/app/timeline'], ['Care team', '/app/careteam']]),
  swarm: Object.freeze([['Ask', '/app/ask'], ['Library', '/app/library']]),
});
const CONTEXT_DEFAULT_ACTIONS = Object.freeze([Object.freeze(['Home', '/home'])]);

export const COPY = Object.freeze({
  open: 'Chat with BALM',
  close: 'Close the chat',
  title: 'BALM helper',
  hello: 'Hi, I am BALM’s helper. I can help you use BALM, find out why something did not work, '
    + 'and talk through your health: what a result means, food, sleep, exercise. What is on your mind?',
  placeholder: 'Ask me anything',
  send: 'Send',
  newChat: 'New chat',
  chats: 'Chats',
  chatsTitle: 'Your saved chats',
  chatsNone: 'No saved chats yet.',
  chatsOff: 'New chats are not saved, because storing data is off in your Account, under Consents.',
  chatsMore: 'Show older chats',
  back: 'Back to the chat',
  remove: 'Delete',
  removeAsk: 'Delete this chat? This cannot be undone.',
  removeYes: 'Yes, delete',
  removeNo: 'Keep it',
  thinking: 'Looking into it',
  note: 'Runs on BALM’s own AI, on BALM’s own computers. In an emergency, call 911.',
  looked: 'What I looked at: ',
  sources: 'Sources',
  records: 'From your records',
  checked: 'What I said about your records was checked against them.',
  fixDone: 'Done. BALM is working on it now; the card shows it in a minute or two.',
  fixFailed: 'That did not work. Try again in a moment, or open the card and try there.',
  consent: 'To chat, turn on “AI processing” in your Account, under Consents. It stays on BALM’s own computers.',
  openAccount: 'Open Account',
  busy: 'One message at a time. Wait for my answer, then write again.',
  down: 'My AI is not available right now. Please try again in a few minutes.',
  failed: 'Something went wrong on our side. Please try again.',
  person: 'Talk to a person',
  personTitle: 'Ask the people who run BALM',
  personSays: 'Tell us what you need. Someone will answer here, in this chat panel.',
  personChat: 'Include this chat, so they can see what happened',
  personSend: 'Send to a person',
  personCancel: 'Cancel',
  personSent: 'Sent. Someone from BALM will answer here. You can keep using the helper meanwhile.',
  personEmpty: 'Write a few words first.',
  personFailed: 'That could not be sent. Please try again.',
  supportReplied: 'BALM support answered you:',
  requestsTitle: 'Your requests to BALM support',
  youAsked: 'You asked:',
  requestWaiting: 'Waiting for an answer',
  requestAnswered: 'Answered',
  requestClosed: 'Closed',
  requestDelete: 'Withdraw',
  requestDeleteAsk: 'Withdraw this request? The people who run BALM will no longer see it, or the chat you sent with it.',
  requestDeleteYes: 'Yes, withdraw',
  contextIn: 'In this area: ',
  contextAsk: 'Ask about this area',
  contextAskHint: 'BALM looks at this area’s own evidence only when you press the button, and shows what it read.',
  contextAskPlaceholder: 'What would you like to know here?',
  contextAskEmpty: 'Write a few words first.',
  contextAskFailed: 'BALM could not reach the evidence for this area. Please try again.',
  contextAskNone: 'Nothing was found in this area for those words.',
  contextAsked: 'What this area’s evidence said: ',
});

const MAX_HISTORY = 40;
const LIST_MARK = /^([-*•]|\d+[.)]) /;

/** One line with **bold**, *italic* and [S1]-style citations as elements (never HTML).
 *  `cite(key)` returns the element for a citation, or null to leave it out. */
export function inline(h, line, cite) {
  const out = [];
  const re = /\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|\s*\[((?:S\d{1,3}\s*(?:,|;|and|&)?\s*)+)\]/g;
  let at = 0;
  let m;
  while ((m = re.exec(line)) !== null) {
    if (m.index > at) out.push(line.slice(at, m.index));
    if (m[1] !== undefined) out.push(h('strong', null, m[1]));
    else if (m[2] !== undefined) out.push(h('em', null, m[2]));
    else if (m[3] !== undefined && typeof cite === 'function') {
      for (const key of m[3].match(/S\d{1,3}/g) || []) {
        const node = cite(key);
        if (node) out.push(node);
      }
    }
    at = m.index + m[0].length;
  }
  if (at < line.length) out.push(line.slice(at));
  return out;
}

/** Plain text as paragraphs: blank lines split them, "- " lines are a list. */
export function para(h, text, cite) {
  const out = [];
  const li = (l) => h('li', null, inline(h, l.replace(LIST_MARK, ''), cite));
  for (const block of String(text || '').split(/\n{2,}/)) {
    const lines = block.split('\n').map((l) => l.trim().replace(/^#{1,6}\s+/, '')).filter(Boolean);
    if (!lines.length) continue;
    const items = lines.filter((l) => LIST_MARK.test(l));
    if (items.length === lines.length) {
      out.push(h('ul', null, lines.map(li)));
    } else if (items.length && !LIST_MARK.test(lines[0])) {
      out.push(h('p', null, inline(h, lines.slice(0, lines.indexOf(items[0])).join(' '), cite)));
      out.push(h('ul', null, items.map(li)));
    } else {
      out.push(h('p', null, inline(h, lines.join(' '), cite)));
    }
  }
  return out;
}

function when(iso) {
  const d = new Date(String(iso || ''));
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** createHelper({api, apiStream, h, nav, getPage, doc, confirm}) -> controller. */
export function createHelper(opts = {}) {
  const api = opts.api || kitApi;
  // Streaming with the kit's own api (the app); a page or test that brings its own api
  // streams only when it brings apiStream too.
  const stream = opts.apiStream || (!opts.api || opts.api === kitApi ? kitApiStream : null);
  const h = opts.h || kitH;
  const nav = typeof opts.nav === 'function' ? opts.nav : () => {};
  const getPage = typeof opts.getPage === 'function' ? opts.getPage : () => ({});
  const confirm = typeof opts.confirm === 'function' ? opts.confirm : null;
  // `shown` counts the chats put on screen: an answer that arrives after another chat was
  // opened (or this one deleted or started over) belongs to the chat it was asked in (ERRATA E41).
  const s = { open: false, busy: false, messages: [], threadId: null, view: 'chat', unread: 0, shown: 0 };

  const uid = Math.random().toString(36).slice(2, 8);
  const titleId = `balm-helper-title-${uid}`;
  const bubble = h('svg', { class: 'helper-icon', viewBox: '0 0 24 24', 'aria-hidden': 'true' },
    h('path', { d: 'M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8a2.5 2.5 0 0 1-2.5 2.5H10l-4.5 4v-4h0A2.5 2.5 0 0 1 4 13.5z' }));
  const dot = h('span', { class: 'helper-dot', hidden: true, 'aria-hidden': 'true' });
  const button = h('button', { class: 'helper-fab', type: 'button', 'aria-label': COPY.open,
    'aria-expanded': 'false', 'aria-controls': `balm-helper-panel-${uid}` }, bubble, dot);
  const log = h('div', { class: 'helper-log', role: 'log', 'aria-live': 'polite', 'aria-labelledby': titleId });
  const list = h('div', { class: 'helper-list', hidden: true });
  const input = h('textarea', { class: 'textarea helper-input', rows: '2',
    placeholder: COPY.placeholder, 'aria-label': COPY.placeholder, maxlength: '20000' });
  const sendBtn = h('button', { class: 'btn primary helper-send', type: 'submit' }, COPY.send);
  const form = h('form', { class: 'helper-form' }, input, sendBtn);
  const closeBtn = h('button', { class: 'btn quiet helper-close', type: 'button', 'aria-label': COPY.close }, '×');
  const newBtn = h('button', { class: 'linkbtn helper-new', type: 'button' }, COPY.newChat);
  const chatsBtn = h('button', { class: 'linkbtn helper-chats', type: 'button' }, COPY.chats);
  const personBtn = h('button', { class: 'linkbtn helper-person', type: 'button' }, COPY.person);
  const panel = h('section', { class: 'helper-panel', id: `balm-helper-panel-${uid}`, role: 'dialog',
    'aria-labelledby': titleId, hidden: true },
  h('header', { class: 'helper-head' }, h('h2', { id: titleId, class: 'helper-title' }, COPY.title), chatsBtn, newBtn, closeBtn),
  log, list, form,
  h('p', { class: 'helper-note muted' }, COPY.note, ' ', personBtn));
  const root = h('div', { class: 'balm-helper' }, panel, button);

  function setHidden(node, hidden) { if (hidden) node.setAttribute('hidden', ''); else node.removeAttribute('hidden'); }
  function scroll(node) {
    if (node && typeof node.scrollIntoView === 'function') { try { node.scrollIntoView({ block: 'nearest' }); } catch { /* old engines */ } }
  }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

  function addBubble(who, kids, cls) {
    const node = h('div', { class: `helper-msg ${who}${cls ? ` ${cls}` : ''}` }, kids);
    log.appendChild(node);
    scroll(node);
    return node;
  }

  function greet() { addBubble('bot', para(h, COPY.hello), 'hello'); }

  function actionButton(a) {
    if (a.type === 'open') {
      const b = h('button', { class: 'btn quiet helper-action', type: 'button' }, a.label || 'Open');
      b.addEventListener('click', () => nav(a.path));
      return b;
    }
    if (a.type === 'fix') {
      const note = h('span', { class: 'helper-fix-note', role: 'status' });
      const b = h('button', { class: 'btn primary helper-action helper-fix', type: 'button' }, a.label || 'Fix it');
      b.addEventListener('click', async () => {
        b.setAttribute('disabled', '');
        try {
          await api(a.path, { method: a.method || 'POST', body: a.body || {} });
          note.textContent = COPY.fixDone;
        } catch {
          note.textContent = COPY.fixFailed;
          b.removeAttribute('disabled');
        }
      });
      return h('span', { class: 'helper-fix-wrap' }, b, note);
    }
    return null;
  }

  /** A reply with its citations, steps, sources and buttons. A page the helper offers opens
   *  only when the person presses its button (ERRATA E39 scope, E41). */
  function showReply(d) {
    const records = (Array.isArray(d.sources) ? d.sources : []).filter((x) => x && x.type === 'record');
    const byKey = new Map(records.map((r, i) => [r.key, { ...r, n: i + 1 }]));
    const cite = (key) => {
      const r = byKey.get(key);
      if (!r) return null;
      const b = h('button', { class: 'helper-cite', type: 'button', title: `${r.title}${r.date ? `, ${r.date}` : ''}`,
        'aria-label': `Open the record: ${r.title}` }, String(r.n));
      if (r.href) b.addEventListener('click', () => nav(r.href));
      return b;
    };
    const kids = para(h, d.reply || d.content, cite);
    const checked = d.checked || {};
    if (checked.statements > 0 && !checked.dropped) kids.push(h('p', { class: 'helper-checked muted' }, COPY.checked));
    const steps = Array.isArray(d.steps) ? d.steps.map((x) => x && x.summary).filter(Boolean) : [];
    if (steps.length) kids.push(h('p', { class: 'helper-steps muted' }, COPY.looked + steps.join(' · ')));
    if (records.length) {
      kids.push(h('p', { class: 'helper-sources-title' }, COPY.records),
        h('ol', { class: 'helper-sources helper-records' }, records.map((r) => {
          const label = `${r.title}${r.date ? ` (${r.date})` : ''}`;
          if (!r.href) return h('li', null, label);
          const b = h('button', { class: 'linkbtn', type: 'button' }, label);
          b.addEventListener('click', () => nav(r.href));
          return h('li', null, b);
        })));
    }
    const papers = Array.isArray(d.sources) ? d.sources.filter((x) => x && x.type === 'paper') : [];
    if (papers.length) {
      kids.push(h('p', { class: 'helper-sources-title' }, COPY.sources),
        h('ul', { class: 'helper-sources' }, papers.map((p) => h('li', null,
          `${p.title || 'A paper'}${p.journal ? `, ${p.journal}` : ''}${p.year ? ` (${p.year})` : ''}${p.pmid ? `, PMID ${p.pmid}` : ''}`))));
    }
    const actions = (Array.isArray(d.actions) ? d.actions : []).map(actionButton).filter(Boolean);
    if (actions.length) kids.push(h('div', { class: 'cluster helper-actions' }, actions));
    addBubble('bot', kids);
  }

  function showError(e) {
    const code = e && e.code;
    if (code === 'consent_required') {
      const b = h('button', { class: 'btn quiet helper-action', type: 'button' }, COPY.openAccount);
      b.addEventListener('click', () => nav('/app/account'));
      addBubble('bot', [...para(h, COPY.consent), h('div', { class: 'cluster helper-actions' }, b)], 'problem');
      return;
    }
    const text = code === 'rate_limited' ? COPY.busy
      : (code === 'ai_unavailable' || code === 'ai_timeout' || (e && e.status === 503)) ? COPY.down : COPY.failed;
    addBubble('bot', para(h, text), 'problem');
  }

  async function send(text) {
    const words = String(text || '').trim();
    if (!words || s.busy) return null;
    s.busy = true;
    sendBtn.setAttribute('disabled', '');
    showView('chat');
    s.messages.push({ role: 'user', content: words });
    addBubble('me', para(h, words));
    const status = h('p', { class: 'helper-thinking' }, COPY.thinking);
    const done = h('ul', { class: 'helper-live muted' });
    const wait = addBubble('bot', [status, done], 'waiting');
    const page = getPage() || {};
    const body = { messages: s.messages.slice(-MAX_HISTORY).map((m) => ({ role: m.role, content: m.content })),
      page: { path: String(page.path || ''), title: String(page.title || '') } };
    if (s.threadId) body.thread_id = s.threadId;
    const onEvent = (ev) => {
      if (!ev || ev.type !== 'step') return;
      if (ev.state === 'start' && ev.label) status.textContent = ev.label;
      if (ev.state === 'done' && ev.summary) {
        done.appendChild(h('li', null, ev.summary));
        status.textContent = COPY.thinking; // that step is over; the next one (or the answer) is on its way
        scroll(wait);
      }
    };
    const asked = s.shown;
    let d = null;
    let failed = null;
    try {
      d = stream ? await stream('/api/helper/chat', { method: 'POST', body, onEvent })
        : await api('/api/helper/chat', { method: 'POST', body });
    } catch (e) {
      failed = e || new Error('failed');
    }
    if (asked !== s.shown) {
      // Another chat is on screen now: this answer stays with the chat it was asked in
      // (the server saved it there), and nothing of the chat on screen changes.
      s.busy = false;
      sendBtn.removeAttribute('disabled');
      return null;
    }
    if (failed) {
      wait.remove();
      s.messages.pop(); // not answered: it can be sent again
      showError(failed);
      d = null;
    }
    if (d) {
      wait.remove();
      s.messages.push({ role: 'assistant', content: String(d.reply || '') });
      if (d.thread_id) s.threadId = d.thread_id;
      showReply(d);
    }
    s.busy = false;
    sendBtn.removeAttribute('disabled');
    return d;
  }

  /* ---------- saved chats ---------- */
  function showView(view) {
    s.view = view;
    setHidden(log, view !== 'chat');
    setHidden(form, view !== 'chat');
    setHidden(list, view !== 'list');
    chatsBtn.textContent = view === 'list' ? COPY.back : COPY.chats;
  }

  function startOver() {
    s.shown += 1;
    s.messages = [];
    s.threadId = null;
    clear(log);
    greet();
  }

  async function openThread(id) {
    let t;
    try { t = await api(`/api/helper/threads/${encodeURIComponent(id)}`); } catch { return; }
    s.shown += 1;
    s.messages = (t.messages || []).map((m) => ({ role: m.role, content: m.content }));
    s.threadId = t.id;
    clear(log);
    for (const m of t.messages || []) {
      if (m.role === 'user') addBubble('me', para(h, m.content));
      else showReply(m);
    }
    showView('chat');
  }

  async function showChats() {
    showView('list');
    clear(list);
    list.appendChild(h('h3', { class: 'helper-list-title' }, COPY.chatsTitle));
    let got;
    try { got = await api('/api/helper/threads'); } catch { list.appendChild(h('p', { class: 'muted' }, COPY.failed)); return; }
    // Storing off stops new saves only: chats saved before stay listed (ERRATA E41).
    if (got && got.saving === false) list.appendChild(h('p', { class: 'muted' }, COPY.chatsOff));
    const threads = got && Array.isArray(got.threads) ? got.threads : [];
    if (!threads.length) { if (!got || got.saving !== false) list.appendChild(h('p', { class: 'muted' }, COPY.chatsNone)); return; }
    const ul = h('ul', { class: 'helper-threads' });
    list.appendChild(ul);
    addThreads(ul, threads, got && got.more ? threads.length : 0);
  }

  /** Rows for saved chats; `more` (the number listed so far) adds a button for older ones. */
  function addThreads(ul, threads, more) {
    for (const t of threads) {
      const openB = h('button', { class: 'linkbtn helper-thread-open', type: 'button' }, t.title || 'Chat');
      openB.addEventListener('click', () => openThread(t.id));
      const delB = h('button', { class: 'btn quiet helper-thread-delete', type: 'button', 'aria-label': `${COPY.remove}: ${t.title || 'Chat'}` }, COPY.remove);
      const row = h('li', { class: 'helper-thread' }, openB, h('span', { class: 'muted helper-thread-when' }, when(t.updated)), delB);
      delB.addEventListener('click', async () => {
        const yes = confirm ? await confirm({ title: COPY.removeAsk, confirmText: COPY.removeYes, cancelText: COPY.removeNo, danger: true }) : true;
        if (!yes) return;
        try {
          await api(`/api/helper/threads/${encodeURIComponent(t.id)}`, { method: 'DELETE' });
          row.remove();
          if (s.threadId === t.id) startOver();
        } catch { /* stays listed */ }
      });
      ul.appendChild(row);
    }
    if (more) {
      const moreB = h('button', { class: 'linkbtn helper-more', type: 'button' }, COPY.chatsMore);
      moreB.addEventListener('click', async () => {
        moreB.setAttribute('disabled', '');
        let got;
        try { got = await api(`/api/helper/threads?offset=${more}`); } catch { moreB.removeAttribute('disabled'); return; }
        moreB.remove();
        const older = got && Array.isArray(got.threads) ? got.threads : [];
        addThreads(ul, older, got && got.more && older.length ? more + older.length : 0);
      });
      list.appendChild(moreB);
    }
  }

  /* ---------- talk to a person ---------- */
  function showPersonForm() {
    showView('chat');
    const text = h('textarea', { class: 'textarea helper-person-text', rows: '3', 'aria-label': COPY.personSays, maxlength: '8000' });
    const tick = h('input', { type: 'checkbox', class: 'helper-person-chat' });
    tick.checked = s.messages.length > 0;
    if (!s.messages.length) tick.setAttribute('disabled', '');
    const note = h('p', { class: 'helper-person-note', role: 'status' });
    const sendP = h('button', { class: 'btn primary helper-person-send', type: 'button' }, COPY.personSend);
    const cancel = h('button', { class: 'btn quiet helper-person-cancel', type: 'button' }, COPY.personCancel);
    const box = addBubble('bot', [h('p', null, h('strong', null, COPY.personTitle)), h('p', null, COPY.personSays), text,
      h('label', { class: 'helper-person-tick' }, tick, ' ', COPY.personChat), h('div', { class: 'cluster helper-actions' }, sendP, cancel), note], 'person');
    cancel.addEventListener('click', () => box.remove());
    sendP.addEventListener('click', async () => {
      const words = String(text.value || '').trim();
      if (!words) { note.textContent = COPY.personEmpty; return; }
      sendP.setAttribute('disabled', '');
      const page = getPage() || {};
      const body = { text: words, include_chat: Boolean(tick.checked), page: { path: String(page.path || ''), title: String(page.title || '') } };
      if (tick.checked && s.messages.length) body.messages = s.messages.slice(-MAX_HISTORY);
      try {
        await api('/api/helper/support', { method: 'POST', body });
        box.remove();
        addBubble('bot', para(h, COPY.personSent), 'person-sent');
      } catch {
        note.textContent = COPY.personFailed;
        sendP.removeAttribute('disabled');
      }
    });
    try { text.focus(); } catch { /* fine */ }
    showRequests(box);
  }

  /** The person's own requests under the form: every answer, and Withdraw (ERRATA E41). */
  async function showRequests(box) {
    let got;
    try { got = await api('/api/helper/support'); } catch { return; }
    const reqs = got && Array.isArray(got.requests) ? got.requests : [];
    if (!reqs.length) return;
    const status = { open: COPY.requestWaiting, answered: COPY.requestAnswered, closed: COPY.requestClosed };
    const ul = h('ul', { class: 'helper-requests' });
    for (const r of reqs) {
      const del = h('button', { class: 'btn quiet helper-request-delete', type: 'button',
        'aria-label': `${COPY.requestDelete}: ${String(r.text || '').slice(0, 60)}` }, COPY.requestDelete);
      const item = h('li', { class: 'helper-request' },
        h('p', null, h('strong', null, COPY.youAsked), ' ', String(r.text || '').slice(0, 400)),
        (Array.isArray(r.replies) ? r.replies : []).map((rep) => h('p', { class: 'helper-request-reply' },
          h('strong', null, `${String((rep && rep.by) || 'BALM support')}:`), ' ', String((rep && rep.text) || ''))),
        h('p', { class: 'muted' }, status[r.status] || ''), del);
      del.addEventListener('click', async () => {
        const yes = confirm ? await confirm({ title: COPY.requestDeleteAsk, confirmText: COPY.requestDeleteYes, cancelText: COPY.removeNo, danger: true }) : true;
        if (!yes) return;
        try {
          await api(`/api/helper/support/${encodeURIComponent(r.id)}`, { method: 'DELETE' });
          item.remove();
        } catch { /* stays listed */ }
      });
      ul.appendChild(item);
    }
    box.appendChild(h('div', { class: 'helper-requests-wrap' }, h('p', { class: 'helper-sources-title' }, COPY.requestsTitle), ul));
  }

  function markUnread(n) {
    s.unread = n;
    setHidden(dot, !n);
    button.setAttribute('aria-label', n ? `${COPY.open} (BALM support answered)` : COPY.open);
  }

  /** Show replies from support the person has not seen yet. */
  async function checkSupport({ show } = {}) {
    let got;
    try { got = await api('/api/helper/support'); } catch { return; }
    const reqs = got && Array.isArray(got.requests) ? got.requests : [];
    const unread = reqs.filter((r) => r && r.unread);
    markUnread(unread.length);
    if (!show || !unread.length) return;
    const seen = {};
    for (const r of unread) {
      const replies = Array.isArray(r.replies) ? r.replies : [];
      // every answer the person has not seen yet, not only the last one (ERRATA E41)
      const n = Math.min(replies.length, Math.max(1, Number(r.unseen) || 1));
      for (const rep of replies.slice(replies.length - n)) {
        addBubble('bot', [h('p', null, h('strong', null, COPY.supportReplied)), ...para(h, rep && rep.text),
          h('p', { class: 'muted helper-support-about' }, `You asked: ${String(r.text || '').slice(0, 160)}`)], 'support');
      }
      if (typeof r.id === 'string') seen[r.id] = replies.length;
    }
    try { await api('/api/helper/support/seen', { method: 'POST', body: { seen } }); } catch { /* shown again next time */ }
    markUnread(0);
  }

  /* ---------- contextual sidebar (W1/W2) ----------
   * The current area, its relevant actions, and — only for evidence lanes — an
   * explicit "Ask about this area" button. Nothing here fetches anything until
   * the button is pressed; answers come from /api/ask/cortex as server text. */
  let contextEl = null, contextPath = null, contextDead = false, areaRequest = null;
  function clearArea() {
    areaRequest?.abort(); areaRequest = null;
    if (contextEl?.parentNode) contextEl.parentNode.removeChild(contextEl);
    contextEl = null; contextPath = null;
  }
  function refreshArea() {
    clearArea();
    if (s.open && !contextDead) ensureContext();
  }

  function renderCortex(d, status, srcList) {
    clear(srcList);
    srcList.removeAttribute('hidden');
    const sources = Array.isArray(d && d.sources) ? d.sources : [];
    if (!sources.length) { status.textContent = COPY.contextAskNone; return; }
    status.textContent = COPY.contextAsked;
    for (const src of sources) {
      if (!src || typeof src !== 'object') continue;
      const title = String(src.title || src.kind || 'A source');
      const stamp = src.date ? ` (${String(src.date).slice(0, 40)})` : '';
      let head;
      if (typeof src.href === 'string' && src.href.startsWith('/') && !src.href.startsWith('//')) {
        const linkTo = src.href; // internal only; foreign or missing hrefs stay text
        head = h('button', { class: 'linkbtn', type: 'button' }, `${title}${stamp}`);
        head.addEventListener('click', () => nav(linkTo));
      } else {
        head = h('span', null, `${title}${stamp}`);
      }
      srcList.appendChild(h('li', null, head,
        src.excerpt ? h('p', { class: 'helper-cortex-excerpt' }, String(src.excerpt)) : null));
    }
  }

  async function askArea(btn, text, status, srcList, lane) {
    if (contextDead) return;
    const words = String(text.value || '').trim();
    if (!words) { status.textContent = COPY.contextAskEmpty; return; }
    btn.setAttribute('disabled', '');
    status.textContent = COPY.thinking;
    areaRequest?.abort();
    const task = areaRequest = new AbortController();
    const current = () => !contextDead && s.open && areaRequest === task && !task.signal.aborted &&
      String(getPage()?.path || '') === contextPath && words === String(text.value || '').trim();
    clear(srcList); srcList.setAttribute('hidden','');
    try {
      const d = await api('/api/ask/cortex', { method: 'POST', body: { q: words, card: lane }, signal: task.signal });
      if (current()) renderCortex(d, status, srcList);
    } catch {
      if (current()) status.textContent = COPY.contextAskFailed;
    } finally {
      if (areaRequest === task) { areaRequest = null; btn.removeAttribute('disabled'); }
    }
  }

  function buildContext() {
    const page = getPage() || {};
    const path = String(page.path || '');
    const m = LANE_PATH.exec(path);
    const lane = m ? m[1] : null;
    const areaName = String(page.title || lane || 'BALM');
    const acts = (lane && CONTEXT_ACTIONS[lane]) || CONTEXT_DEFAULT_ACTIONS;
    const actionBtns = acts.map((pair) => {
      const [label, href] = pair;
      const b = h('button', { class: 'btn quiet small helper-context-action', type: 'button' }, label);
      b.addEventListener('click', () => nav(href));
      return b;
    });
    const kids = [h('p', { class: 'helper-context-lane' }, h('strong', null, COPY.contextIn), areaName),
      h('div', { class: 'helper-context-actions' }, actionBtns)];
    if (lane && ASKABLE.has(lane)) {
      const text = h('input', { class: 'input helper-ask-text', type: 'search',
        placeholder: COPY.contextAskPlaceholder, 'aria-label': COPY.contextAskPlaceholder, maxlength: '400' });
      const status = h('p', { class: 'helper-ask-status muted', role: 'status' });
      const srcList = h('ul', { class: 'helper-cortex-sources', hidden: true });
      const askBtn = h('button', { class: 'btn primary helper-ask-area', type: 'button' }, COPY.contextAsk);
      text.addEventListener('input', () => {
        areaRequest?.abort(); areaRequest = null;
        askBtn.removeAttribute('disabled'); status.textContent = '';
        clear(srcList); srcList.setAttribute('hidden','');
      });
      askBtn.addEventListener('click', () => askArea(askBtn, text, status, srcList, lane));
      kids.push(h('div', { class: 'helper-ask-row' }, text, askBtn), status,
        h('p', { class: 'helper-context-hint muted' }, COPY.contextAskHint), srcList);
    }
    contextPath = path;
    return h('div', { class: 'helper-context' }, kids);
  }

  function ensureContext() {
    const path = String((getPage() || {}).path || '');
    if (contextEl && contextPath === path) return;
    if (contextEl) contextEl.remove();
    contextEl = buildContext();
    panel.insertBefore(contextEl, log);
  }

  function open() {
    if (s.open) return;
    s.open = true;
    setHidden(panel, false);
    button.setAttribute('aria-expanded', 'true');
    root.classList.add('is-open');
    ensureContext();
    if (!log.firstChild) greet();
    checkSupport({ show: true });
    try { input.focus(); } catch { /* not focusable yet */ }
  }

  function close() {
    if (!s.open) return;
    s.open = false;
    clearArea();
    setHidden(panel, true);
    button.setAttribute('aria-expanded', 'false');
    root.classList.remove('is-open');
    try { button.focus(); } catch { /* gone */ }
  }

  button.addEventListener('click', () => (s.open ? close() : open()));
  closeBtn.addEventListener('click', close);
  newBtn.addEventListener('click', () => { if (!s.busy) { showView('chat'); startOver(); try { input.focus(); } catch { /* fine */ } } });
  chatsBtn.addEventListener('click', () => { if (s.view === 'list') showView('chat'); else showChats(); });
  personBtn.addEventListener('click', showPersonForm);
  form.addEventListener('submit', (e) => {
    if (e && typeof e.preventDefault === 'function') e.preventDefault();
    const text = input.value;
    if (!String(text || '').trim() || s.busy) return;
    input.value = '';
    send(text);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      if (typeof form.requestSubmit === 'function') form.requestSubmit();
      else form.dispatchEvent(new Event('submit', { cancelable: true }));
    }
  });
  panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

  return {
    root, panel, button, log, list, input, form,
    open, close, send, showChats, openThread, showPersonForm, checkSupport, refreshArea, clearArea,
    get messages() { return s.messages; },
    get threadId() { return s.threadId; },
    get busy() { return s.busy; },
    get unread() { return s.unread; },
    destroy() { contextDead = true; clearArea(); if (root.parentNode) root.parentNode.removeChild(root); },
  };
}

/** Mount the helper once on this page (the app shell calls this after sign-in). */
export function mountHelper(opts = {}) {
  const doc = opts.doc || (typeof document !== 'undefined' ? document : null);
  if (!doc || !doc.body) return null;
  if (doc.getElementById('balm-helper') || (typeof doc.body.querySelector === 'function' && doc.body.querySelector('#balm-helper'))) return null;
  if (doc.head && !doc.getElementById('helper-css')) {
    doc.head.appendChild((opts.h || kitH)('link', { id: 'helper-css', rel: 'stylesheet', href: '/static/shell/helper.css' }));
  }
  const helper = createHelper(opts);
  helper.root.setAttribute('id', 'balm-helper');
  doc.body.appendChild(helper.root);
  helper.checkSupport({ show: false }); // a dot on the button when support has answered
  return helper;
}
