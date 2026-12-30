/* BALM onboarding screens that are not the questions: consent, the first record, and the
 * preview of what setup will change. Hosted by app.js createOnboarding; each
 * `create*Step(root, opts)` fills `root` and returns {destroy(), ready}.
 *
 * Every write here goes through a route that already exists and is already used by the
 * card or page that owns it. Nothing is invented and nothing is restated:
 *   consent  GET /api/account/consent-texts (the Account lane's own texts, shown word for
 *            word) · PUT /api/account/consents (what the Account page itself sends)
 *   record   POST /api/records/documents (file) · POST /api/visit/visits ·
 *            POST /api/meds/meds · POST /api/records/items (a health problem);
 *            imaging discs and folders go through the Imaging card itself (a link)
 *   setup    POST /api/onboard/preview (balm/core/onboard_tune.py: the report Apply would
 *            return, with nothing written)
 *
 * No innerHTML, no inline styles or handlers, no storage, no direct network.
 */
import { api as kitApi, upload as kitUpload, h as kitH } from '../kit/balm.js';
import { catalogKinds, catalogTitles } from './home.js';

export const STEP_COPY = Object.freeze({
  consent: Object.freeze({
    title: 'What BALM may do',
    lede: 'Each switch is your choice. A switch that is off stays off until you turn it on. '
      + 'You can change any of them later: open Account, then Consents.',
    loading: 'Loading the choices.',
    loadFailed: 'We could not load the choices. Nothing has been changed.',
    retry: 'Try again',
    on: 'On',
    off: 'Off',
    needed: 'On. Your account needs this to hold your records. You can change it in Account, under Consents.',
    allows: 'Switches on: ',
    stops: 'While it is off: ',
    go: 'Save my choices and go on',
    saving: 'Saving your choices.',
    saveFailed: 'We could not save your choices. Nothing has been changed. Please try again.',
  }),
  record: Object.freeze({
    title: 'Add your first record',
    lede: 'Bring in one thing now, so BALM has something of yours to work with. Add as many as you like, or do this later.',
    added: 'Added just now',
    later: 'To do this later: open Records, Imaging, Visits or Medications from your list of cards. Each one has its own way to add.',
    skip: 'Do this later',
    go: 'Go on',
    back: 'Go back',
    working: 'Adding. Please wait.',
    failed: 'That could not be added. Check it and try again.',
    needStore: 'BALM can not add this while storage is switched off. Turn it on in Account, under Consents.',
    file: Object.freeze({
      title: 'A report, a letter, or a photo of one',
      says: 'A PDF, or a photo or scan of a page (PNG or JPEG). It is saved to your Records card.',
      label: 'Choose a file',
      go: 'Add this file',
      none: 'Choose a file first.',
      ok: (name) => `Added to Records: ${name}`,
      bad: (name) => `${name} could not be added. It must be a PDF, PNG or JPEG.`,
      empty: (name) => `${name} is empty, so it was not added.`,
    }),
    visit: Object.freeze({
      title: 'A visit',
      says: 'A time you saw a doctor, went to a clinic or were in hospital. It is saved to your Visits card.',
      date: 'Day of the visit',
      reason: 'What it was for',
      go: 'Add this visit',
      need: 'Pick the day of the visit.',
      ok: (date) => `Added to Visits: a visit on ${date}`,
    }),
    medicine: Object.freeze({
      title: 'A medicine',
      says: 'Something you take. It is saved to your Medications card.',
      name: 'Name of the medicine',
      dose: 'How much (optional)',
      go: 'Add this medicine',
      need: 'Type the name of the medicine.',
      ok: (name) => `Added to Medications: ${name}`,
    }),
    problem: Object.freeze({
      title: 'A health problem',
      says: 'Something you have or had. It is saved to your Records card, as a health problem.',
      name: 'What it is',
      go: 'Add this',
      need: 'Type what it is.',
      ok: (name) => `Added to Records: ${name}`,
    }),
    scan: Object.freeze({
      title: 'Scans from a disc or a folder',
      says: 'X-ray, CT or MRI pictures. The Imaging card reads the whole disc or folder, so they go in there.',
      go: 'Open Imaging',
      back: 'When you are done there, choose Home. It brings you back to this step.',
    }),
  }),
  setup: Object.freeze({
    title: 'Make BALM yours',
    lede: 'This is what your answers will change. Nothing has changed yet.',
    loading: 'Working out what will change.',
    noPreview: 'We could not show what will change. You can still apply your setup.',
    first: 'Cards shown first on your home page',
    hidden: 'Cards tucked away',
    hiddenHow: 'You can add them back at any time: on Home, choose Edit cards.',
    usual: 'The usual home page. Your answers do not change the order.',
    talk: 'How BALM talks to you',
    level: (n) => `reading level: grade ${n}`,
    reminder: 'Reminder',
    reminderNone: 'None',
    reminderNoWatch: 'Not added: reminders are not available on this server.',
    reminderNoStore: 'Not added: storage is switched off in your Account.',
    every: (n, unit) => ({ d: n === 1 ? 'every day' : `every ${n} days`, w: n === 1 ? 'every week' : `every ${n} weeks`,
      m: n === 12 ? 'every year' : (n === 1 ? 'every month' : `every ${n} months`) }[unit] || ''),
    apply: 'Apply my setup',
    back: 'Go back',
    undo: 'You can change which cards show at any time: on Home, choose Edit cards.',
  }),
  tone: Object.freeze({ plain: 'Plain words', clinical: 'Medical words are OK' }),
});

function setHidden(node, hidden) { if (hidden) node.setAttribute('hidden', ''); else node.removeAttribute('hidden'); }
function setDisabled(node, off) { if (off) node.setAttribute('disabled', ''); else node.removeAttribute('disabled'); }
function uid() { return Math.random().toString(36).slice(2, 8); }

/* ------------------------------------------------------------------ consent */

/** Which consents changed: {scope: boolean} for every switch the person may set here whose
 *  position differs from what the server has. Pure. */
export function consentChanges(allows, wanted) {
  const out = {};
  for (const [scope, on] of Object.entries(wanted || {})) {
    if (typeof on === 'boolean' && on !== (allows && allows[scope] === true)) out[scope] = on;
  }
  return out;
}

/** createConsentStep(root, {api, h, onContinue}) — the consents, in the Account lane's own
 *  words. Nothing is allowed until the person presses the button. */
export function createConsentStep(root, opts = {}) {
  const api = opts.api || kitApi;
  const h = opts.h || kitH;
  const C = STEP_COPY.consent;
  const id = `onb-consent-${uid()}`;
  let dead = false;
  let allows = {};
  const boxes = new Map();
  const list = h('ul', { class: 'onb-consent-list' });
  const note = h('p', { class: 'onb-step-note', role: 'status', 'aria-live': 'polite' });
  const go = h('button', { class: 'btn primary onb-consent-continue', type: 'button', disabled: true }, C.go);
  const section = h('section', { class: 'onb-step onb-consent', 'aria-labelledby': id },
    h('h1', { class: 'stage-title', id }, C.title), h('p', { class: 'lede' }, C.lede), list, note,
    h('div', { class: 'cluster onb-step-actions' }, go));
  root.replaceChildren(section);

  function say(text, tone) {
    note.textContent = String(text || '');
    if (tone) note.setAttribute('data-tone', tone); else note.removeAttribute('data-tone');
  }

  function item(text) {
    const scope = String(text.scope);
    const headId = `${id}-${scope}`;
    const saysId = `${headId}-says`;
    const on = allows[scope] === true;
    // What the account requires is on already and is not a choice on this screen.
    const fixed = text.default === true && on;
    const box = h('input', { type: 'checkbox', id: `onb-consent-${scope}`, 'aria-labelledby': headId, 'aria-describedby': saysId });
    box.checked = on;
    if (fixed) box.setAttribute('disabled', '');
    const state = h('span', { class: 'onb-consent-state' }, on ? C.on : C.off);
    box.addEventListener('change', () => { state.textContent = box.checked ? C.on : C.off; });
    boxes.set(scope, { box, fixed });
    return h('li', { class: 'panel onb-consent-item', 'data-scope': scope },
      h('div', { class: 'onb-consent-head' }, h('h2', { id: headId }, String(text.title)),
        h('label', { class: 'switch' }, box, h('span', { class: 'tr', 'aria-hidden': 'true' }), state)),
      fixed ? h('p', { class: 'onb-consent-fixed' }, C.needed) : null,
      h('p', { class: 'onb-consent-says', id: saysId }, String(text.plain)),
      h('p', { class: 'onb-consent-effect' }, h('b', null, C.allows), String(text.allows)),
      h('p', { class: 'onb-consent-effect' }, h('b', null, C.stops), String(text.stops)));
  }

  async function load() {
    say(C.loading);
    let data;
    try { data = await api('/api/account/consent-texts'); } catch {
      if (dead) return;
      say(C.loadFailed, 'fail');
      const retry = h('button', { class: 'btn quiet onb-step-retry', type: 'button' }, C.retry);
      retry.addEventListener('click', () => { retry.remove(); load(); });
      section.appendChild(retry);
      return;
    }
    if (dead) return;
    allows = data && data.allows && typeof data.allows === 'object' ? data.allows : {};
    list.replaceChildren();
    boxes.clear();
    for (const text of (data && Array.isArray(data.texts) ? data.texts : [])) {
      if (text && typeof text.scope === 'string') list.appendChild(item(text));
    }
    say('');
    setDisabled(go, false);
  }

  async function save() {
    const wanted = {};
    for (const [scope, { box, fixed }] of boxes) if (!fixed) wanted[scope] = !!box.checked;
    const changes = consentChanges(allows, wanted);
    setDisabled(go, true);
    if (Object.keys(changes).length) {
      say(C.saving);
      try {
        const saved = await api('/api/account/consents', { method: 'PUT', body: { consents: changes } });
        if (saved && saved.consents && typeof saved.consents === 'object') allows = saved.consents;
        else allows = { ...allows, ...changes };
      } catch {
        if (!dead) { say(C.saveFailed, 'fail'); setDisabled(go, false); }
        return;
      }
    }
    if (dead) return;
    say('');
    try { if (typeof opts.onContinue === 'function') await opts.onContinue(allows); } finally { if (!dead) setDisabled(go, false); }
  }
  go.addEventListener('click', save);

  const ready = load();
  return {
    ready, save,
    destroy() { dead = true; if (section.parentNode) section.parentNode.removeChild(section); },
    get elements() { return { section, list, note, go, boxes }; },
  };
}

/* ------------------------------------------------------------------ first record */

/** What the Records upload route said about each file -> [{ok, text}]. Pure. */
export function uploadResults(reply, C = STEP_COPY.record.file) {
  const rows = Array.isArray(reply) ? reply : [];
  return rows.map((row) => {
    if (row && row.document) return { ok: true, text: C.ok(String(row.document.filename || row.document.label || 'your file')) };
    const name = String((row && row.filename) || 'That file');
    return { ok: false, text: row && row.error === 'empty_file' ? C.empty(name) : C.bad(name) };
  });
}

/** createRecordStep(root, {api, upload, h, onContinue, onBack}) — add a first thing through
 *  the cards' own routes. Skippable; says where to do it later. */
export function createRecordStep(root, opts = {}) {
  const api = opts.api || kitApi;
  const upload = opts.upload || kitUpload;
  const h = opts.h || kitH;
  const C = STEP_COPY.record;
  const id = `onb-record-${uid()}`;
  let dead = false;
  let count = 0;
  let busy = false;
  const added = h('ul', { class: 'onb-added', 'aria-label': C.added, 'aria-live': 'polite' });
  const items = h('ul', { class: 'onb-record-list' });
  const go = h('button', { class: 'btn primary onb-record-continue', type: 'button' }, C.skip);
  const back = typeof opts.onBack === 'function' ? h('button', { class: 'btn quiet onb-record-back', type: 'button' }, C.back) : null;
  const section = h('section', { class: 'onb-step onb-record', 'aria-labelledby': id },
    h('h1', { class: 'stage-title', id }, C.title), h('p', { class: 'lede' }, C.lede), added, items,
    h('p', { class: 'onb-later' }, C.later),
    h('div', { class: 'cluster onb-step-actions' }, back, go));
  root.replaceChildren(section);

  function wasAdded(text) {
    count++;
    added.appendChild(h('li', null, text));
    go.textContent = C.go;
  }

  function failText(e) { return e && e.code === 'consent_required' ? C.needStore : C.failed; }

  /** One card: a small form, one status line, one submit handler. */
  function card(kind, copy, fields, submit) {
    const done = h('p', { class: 'onb-record-done', role: 'status', 'aria-live': 'polite' });
    const say = (text, tone) => { done.textContent = String(text || ''); if (tone) done.setAttribute('data-tone', tone); else done.removeAttribute('data-tone'); };
    const btn = h('button', { class: 'btn onb-record-add', type: 'submit' }, copy.go);
    const form = h('form', { class: 'onb-record-form' }, fields, btn);
    form.addEventListener('submit', async (e) => {
      if (e && typeof e.preventDefault === 'function') e.preventDefault();
      if (busy || dead) return;
      busy = true;
      setDisabled(btn, true);
      try { await submit(say, form); } catch (err) { if (!dead) say(failText(err), 'fail'); } finally {
        busy = false;
        if (!dead) setDisabled(btn, false);
      }
    });
    return h('li', { class: 'panel onb-record-item', 'data-kind': kind }, h('h2', null, copy.title), h('p', null, copy.says), form, done);
  }

  function field(label, input, narrow) {
    const fid = `${id}-${uid()}`;
    input.setAttribute('id', fid);
    return h('div', { class: narrow ? 'field onb-narrow' : 'field' }, h('label', { for: fid }, label), input);
  }

  function build(kinds) {
    const has = (kind) => kinds === null || kinds.includes(kind);
    items.replaceChildren();
    if (has('records')) {
      const file = h('input', { class: 'input onb-record-file', type: 'file', accept: '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg' });
      items.appendChild(card('file', C.file, field(C.file.label, file), async (say) => {
        const files = file.files ? Array.from(file.files) : [];
        if (!files.length) { say(C.file.none, 'fail'); return; }
        say(C.working);
        const results = uploadResults(await upload('/api/records/documents', files), C.file);
        if (dead) return;
        for (const r of results) if (r.ok) wasAdded(r.text);
        const bad = results.filter((r) => !r.ok);
        say(bad.length ? bad.map((r) => r.text).join(' ') : results.map((r) => r.text).join(' '), bad.length ? 'fail' : 'pass');
        if (!bad.length) file.value = '';
      }));
    }
    if (has('visit')) {
      const date = h('input', { class: 'input onb-visit-date', type: 'date' });
      const reason = h('input', { class: 'input onb-visit-reason', type: 'text', maxlength: '300', autocomplete: 'off' });
      items.appendChild(card('visit', C.visit, [field(C.visit.date, date, true), field(C.visit.reason, reason)], async (say) => {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(String(date.value || ''))) { say(C.visit.need, 'fail'); return; }
        say(C.working);
        const body = { visit_date: date.value };
        if (String(reason.value || '').trim()) body.reason = reason.value.trim();
        await api('/api/visit/visits', { method: 'POST', body });
        if (dead) return;
        const text = C.visit.ok(date.value);
        wasAdded(text); say(text, 'pass');
        date.value = ''; reason.value = '';
      }));
    }
    if (has('meds')) {
      const name = h('input', { class: 'input onb-med-name', type: 'text', maxlength: '200', autocomplete: 'off' });
      const dose = h('input', { class: 'input onb-med-dose', type: 'text', maxlength: '100', autocomplete: 'off' });
      items.appendChild(card('medicine', C.medicine, [field(C.medicine.name, name), field(C.medicine.dose, dose, true)], async (say) => {
        const words = String(name.value || '').trim();
        if (!words) { say(C.medicine.need, 'fail'); return; }
        say(C.working);
        const body = { name: words }; // no start date: this card does not ask for one
        if (String(dose.value || '').trim()) body.dose = dose.value.trim();
        await api('/api/meds/meds', { method: 'POST', body });
        if (dead) return;
        const text = C.medicine.ok(words);
        wasAdded(text); say(text, 'pass');
        name.value = ''; dose.value = '';
      }));
    }
    if (has('records')) {
      const name = h('input', { class: 'input onb-problem-name', type: 'text', maxlength: '512', autocomplete: 'off' });
      items.appendChild(card('problem', C.problem, field(C.problem.name, name), async (say) => {
        const words = String(name.value || '').trim();
        if (!words) { say(C.problem.need, 'fail'); return; }
        say(C.working);
        await api('/api/records/items', { method: 'POST', body: { kind: 'problem', display: words } });
        if (dead) return;
        const text = C.problem.ok(words);
        wasAdded(text); say(text, 'pass');
        name.value = '';
      }));
    }
    if (has('imaging')) {
      items.appendChild(h('li', { class: 'panel onb-record-item', 'data-kind': 'scan' },
        h('h2', null, C.scan.title), h('p', null, C.scan.says),
        h('div', { class: 'cluster' }, h('a', { class: 'btn onb-record-imaging', href: '/app/imaging', 'data-nav': '1' }, C.scan.go)),
        h('p', null, C.scan.back)));
    }
  }

  async function load() {
    let kinds = null; // unknown: offer everything; a card this server lacks answers plainly
    try { kinds = catalogKinds(await api('/api/home/catalog')); } catch { kinds = null; }
    if (!dead) build(kinds);
  }

  go.addEventListener('click', async () => {
    if (busy) return;
    setDisabled(go, true);
    try { if (typeof opts.onContinue === 'function') await opts.onContinue(count); } finally { if (!dead) setDisabled(go, false); }
  });
  if (back) back.addEventListener('click', () => { if (!busy) opts.onBack(); });

  const ready = load();
  return {
    ready,
    destroy() { dead = true; if (section.parentNode) section.parentNode.removeChild(section); },
    get added() { return count; },
    get elements() { return { section, items, added, go, back }; },
  };
}

/* ------------------------------------------------------------------ setup preview */

/** The rows of the preview: [[label, text, small?]]. Pure: report from POST
 *  /api/onboard/preview (or null when it could not be had), the profile, catalog titles. */
export function setupRows(report, profile, titles = {}) {
  const C = STEP_COPY.setup;
  const name = (kind) => (titles && titles[kind]) || kind;
  const rows = [];
  const cards = report && report.cards;
  if (cards) {
    if (Array.isArray(cards.after) && cards.after.length && !cards.layout_untouched) {
      rows.push([C.first, cards.after.map(name).join(', ')]);
      if (Array.isArray(cards.hidden) && cards.hidden.length) rows.push([C.hidden, cards.hidden.map(name).join(', '), C.hiddenHow]);
    } else rows.push([C.first, C.usual]);
  }
  const comfort = (report && report.comfort && report.comfort.after) || (profile && profile.comfort) || null;
  if (comfort && comfort.tone) {
    const level = Number.isInteger(comfort.reading_level) ? `, ${C.level(comfort.reading_level)}` : '';
    rows.push([C.talk, (STEP_COPY.tone[comfort.tone] || String(comfort.tone)) + level]);
  }
  const reminders = profile && Array.isArray(profile.reminders) ? profile.reminders : [];
  const status = report && report.reminders ? report.reminders.status : null;
  if (!reminders.length) rows.push([C.reminder, C.reminderNone]);
  else if (status === 'watch_unavailable') rows.push([C.reminder, C.reminderNoWatch]);
  else if (status === 'consent_required') rows.push([C.reminder, C.reminderNoStore]);
  else {
    rows.push([C.reminder, reminders.map((r) => {
      const every = r && r.every ? C.every(r.every.n, r.every.unit) : '';
      return `${String(r.title)}, first on ${String(r.due)}${every ? `, then ${every}` : ''}`;
    }).join('; ')]);
  }
  return rows;
}

/** createSetupStep(root, {api, h, profile, onApply, onBack}) — what Apply will change,
 *  before it changes anything. */
export function createSetupStep(root, opts = {}) {
  const api = opts.api || kitApi;
  const h = opts.h || kitH;
  const C = STEP_COPY.setup;
  const id = `onb-setup-${uid()}`;
  let dead = false;
  const list = h('dl', { class: 'panel onb-preview' });
  const note = h('p', { class: 'onb-step-note', role: 'status', 'aria-live': 'polite' }, C.loading);
  const apply = h('button', { class: 'btn primary onb-tune-apply', type: 'button' }, C.apply);
  const back = typeof opts.onBack === 'function' ? h('button', { class: 'btn quiet onb-setup-back', type: 'button' }, C.back) : null;
  const section = h('section', { class: 'onb-step onb-setup', 'aria-labelledby': id },
    h('h1', { class: 'stage-title', id }, C.title), h('p', { class: 'lede' }, C.lede), list, note,
    h('p', { class: 'onb-later' }, C.undo),
    h('div', { class: 'cluster onb-step-actions' }, back, apply));
  setHidden(list, true);
  root.replaceChildren(section);

  async function load() {
    let report = null;
    let titles = {};
    try { report = await api('/api/onboard/preview', { method: 'POST', body: opts.profile }); } catch { report = null; }
    try { titles = catalogTitles(await api('/api/home/catalog')); } catch { titles = {}; }
    if (dead) return;
    const rows = setupRows(report, opts.profile, titles);
    list.replaceChildren(...rows.flatMap(([label, text, small]) => [h('dt', null, label),
      h('dd', null, text, small ? h('p', { class: 'muted' }, small) : null)]));
    setHidden(list, !rows.length);
    note.textContent = report ? '' : C.noPreview;
  }

  apply.addEventListener('click', () => { if (typeof opts.onApply === 'function') opts.onApply(); });
  if (back) back.addEventListener('click', () => opts.onBack());

  const ready = load();
  return {
    ready,
    destroy() { dead = true; if (section.parentNode) section.parentNode.removeChild(section); },
    get elements() { return { section, list, note, apply, back }; },
  };
}
