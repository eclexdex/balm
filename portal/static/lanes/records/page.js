/* BALM Records page (CONTRACT §8 addendum E11) — the member's list of
 * conditions, allergies, medications, vaccines and procedures, plus the
 * documents they came from, over /api/records.
 *
 * Tabs: My list (search, filter, open, edit, delete, download), To check
 * (entries BALM read from documents, each with the words it came from:
 * add, change first, or not right), Add item (plain form; a medical code is
 * optional and tucked away), Upload (any files, dropped or picked, several
 * at once, progress per file, what was understood in plain words), Documents
 * (stored files: what each is, search inside them, the text beside the
 * original, linked items, lab reading, download, delete).
 * Kit-only classes (E10: V4 brand via v4.css + balm.css); page.css only
 * adds layout scoped under .lane-records. Relative kit import so
 * node --test resolves it. */
import { h, el, ui } from '../../kit/balm.js';
import {
  CODE_SYSTEMS, CODE_SYSTEM_LABEL, KIND_HINT, KIND_LABEL, KIND_ONE, KINDS,
  STATUSES, byEffective, byteSize, canAskModelForPictures, codeChip, confirmLabel, confirmedLine,
  countChips, degradeMessage, docKindLabel, editPayload, entryDetail,
  entryForm, entryPayload, entryWord, filterItems, formPayload, foundBy,
  fhirReportLine, groupEntries, localDay, modelLine, noteLabel, noteOf,
  ocrLine, pageCaption, pageText, provenanceLine, readDetail, readLine,
  readStep, searchLine, stageLine, statusLabel, statusTone, textLine, uploadErrorText,
  validateEntry, validateForm, valueLines,
} from './model.js';

let atlasPage=null;
const CSS_HREF = '/static/lanes/records/page.css';
const TABS = ['registry', 'check', 'add', 'import', 'docs'];
/* How a reading job is followed: asked quickly at first, then once a second;
 * after `most` asks the page stops waiting (the job itself goes on). Exported
 * so the page tests need not wait in real time. */
export const timing = { first: 250, each: 1000, most: 900, textEach: 3000, textMost: 60 };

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

function blankForm() {
  // code_system starts at "none" — the same value the box shows. (It used
  // to start at "snomed" while the box showed "none", so the first save of
  // a plain item was refused for a missing code nobody had asked for.)
  return { kind: 'problem', code_system: 'none', code: '', display: '',
    status: 'active', effective_dt: '', notes: '', document_id: '' };
}

/* The unsaved edit of one item, keyed by its id (J4). A search or filter
 * re-render rebuilds the form from this buffer instead of from the stored
 * item, so a typed correction survives filtering. The buffer is cleared
 * only when the form is cancelled or the save is confirmed. */
function editBufferFor(state, item) {
  let f = state.editBuf.get(item.id);
  if (!f) {
    f = {
      original: item,
      kind: item.kind, code_system: item.code_system || 'none',
      code: item.code || '', display: item.display || '',
      status: item.status, effective_dt: String(item.effective_dt || '')
        .slice(0, 10), notes: noteOf(item.value),
      document_id: item.document_id || '',
    };
    state.editBuf.set(item.id, f);
  }
  return f;
}

function initialState() {
  return {
    tab: 'registry',
    items: [], documents: [],
    kind: '', q: '',
    detail: null,          // selected item id
    editing: null,         // item id whose edit form is open
    editBuf: new Map(),    // item id -> unsaved edit form (survives re-renders)
    form: blankForm(),
    uploadNote: '',
    busyDoc: '',
    readingDoc: '',        // the document being read right now (from Documents)
    textWatch: false,      // true while the page looks again for texts still being read
    ocrJobs: {},           // labs job id -> job (looked up lazily)
    degraded: null,
    entries: [],           // proposed entries waiting to be checked
    entryEdit: null,       // id of the entry whose "change it first" form is open
    entryForm: null,       // {id, f}: what the person has typed in that form so far
    busyEntry: '',
    intake: [],            // one row per file on its way in
    intakeBusy: false,
    search: { q: '', result: null, busy: false, note: '' },
    viewer: null,          // {docId, text, pages, page, hasPreview, loading, note}
  };
}

async function mount(target, ctx) {
  alive = true;
  controller = typeof AbortController === 'function' ? new AbortController()
    : null;
  ensureCss();
  if (ctx?.open?.type === 'atlas') {
    const task = controller;
    const {mountAtlas} = await import('./atlas.js');
    if (!alive || task !== controller || task?.signal.aborted) return;
    atlasPage = mountAtlas(target,ctx);
    return atlasPage.ready;
  }
  const state = initialState();
  const view = build(target, state, ctx);
  await refreshAll(state, ctx, view);
  if (alive) await openFromLink(state, view, ctx);
  return view;
}

/* A link from another card. "/app/records#open=document:<id>" shows that
 * document on the Documents tab, with the text BALM read from it when there
 * is any; "#open=item:<id>" opens that entry on the list. A record that is
 * no longer here leaves the card as it opens, and says so. */
async function openFromLink(state, view, ctx) {
  const open = ctx && ctx.open;
  if (!open || typeof open.id !== 'string') return;
  if (open.type === 'atlas-upload') { showTab(state, view, 'import'); return; }
  if (open.type === 'document') {
    const d = state.documents.find((x) => x.id === open.id);
    if (!d) { ui.toast('That document could not be opened. It may have been deleted.', 'hold'); return; }
    showTab(state, view, 'docs');
    if (Number(d.text_chars) > 0) await openViewer(state, view, ctx, d);
    reveal(view.docRows && view.docRows[d.id]);
  } else if (open.type === 'item') {
    const it = state.items.find((x) => x.id === open.id);
    if (!it) { ui.toast('That entry could not be opened. It may have been deleted.', 'hold'); return; }
    state.kind = '';
    state.q = '';
    if (view.qInput) view.qInput.value = '';
    state.detail = it.id;
    state.editing = null;
    showTab(state, view, 'registry');
    renderItems(state, view, ctx);
    reveal(view.itemRows && view.itemRows[it.id]);
  }
}

function reveal(node) {
  if (node && typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'center' });
}

function unmount() {
  atlasPage?.close(); atlasPage=null;
  alive = false;
  if (controller) {
    try { controller.abort(); } catch { /* gone */ }
    controller = null;
  }
}

async function call(ctx, path, opts) {
  const merged = Object.assign({}, opts);
  if (controller) merged.signal = controller.signal;
  return ctx.api(path, merged);
}

const day = (iso) => ui.fmtDate(localDay(iso));

async function refreshAll(state, ctx, view) {
  state.degraded = null;
  try {
    const [itemsR, docsR] = await Promise.all([
      call(ctx, '/api/records/items'),
      call(ctx, '/api/records/documents'),
    ]);
    state.items = itemsR.items || [];
    state.documents = docsR.documents || [];
  } catch (err) {
    if (!alive) return;
    state.items = [];
    state.documents = [];
    state.degraded = degradeMessage(err);
  }
  if (!alive) return;
  // The queue is asked for on its own: if it cannot be loaded the list and
  // the documents still show.
  try {
    const got = await call(ctx, '/api/records/proposals');
    state.entries = (got && got.proposals) || [];
  } catch { state.entries = []; }
  if (!alive) return;
  renderCounts(state, view);
  renderItems(state, view, ctx);
  renderEntries(state, view, ctx);
  renderDocs(state, view, ctx);
  view.addForm.setDocs(state.documents);
  watchText(state, view, ctx);
}

/* BALM reads the text of a document in the background when it is stored.
 * While any document says "reading", the list is asked for again every few
 * seconds, and redrawn only when a document's state has changed. It stops by
 * itself: when nothing is being read, after `textMost` looks, or when the
 * page is left. */
function watchText(state, view, ctx) {
  const reading = () => state.documents.some((d) => d.read_state === 'reading');
  if (state.textWatch || !reading()) return;
  state.textWatch = true;
  let looks = 0;
  const look = async () => {
    if (!alive) { state.textWatch = false; return; }
    looks += 1;
    try {
      const got = await call(ctx, '/api/records/documents');
      if (!alive) { state.textWatch = false; return; }
      const before = state.documents.map((d) => d.id + ':' + d.read_state).join(' ');
      const docs = (got && got.documents) || [];
      if (docs.map((d) => d.id + ':' + d.read_state).join(' ') !== before) {
        state.documents = docs;
        renderCounts(state, view);
        renderDocs(state, view, ctx);
        view.addForm.setDocs(state.documents);
      }
    } catch { /* the next look may work */ }
    if (alive && looks < timing.textMost && reading()) setTimeout(look, timing.textEach);
    else state.textWatch = false;
  };
  setTimeout(look, timing.textEach);
}

function showTab(state, view, id) {
  state.tab = id;
  for (const t of TABS) {
    const on = t === id;
    view.tabBtns[t].setAttribute('aria-selected', String(on));
    view.tabBtns[t].classList.toggle('tab-on', on);
    view.panes[t].hidden = !on;
  }
}

/* ----------------------------------------------------------------- view */
function build(target, state, ctx) {
  const view = { tabBtns: {}, panes: {} };
  el.clear(target);
  const root = h('div', { class: 'lane-records stack' });

  root.appendChild(h('div', { class: 'page-head' }, h('h1', null, 'Records'),
    h('a', {class:'btn',href:'/app/records#open=atlas:vault','data-nav':'1'},'Open Atlas')));
  root.appendChild(h('p', { class: 'muted rec-intro' },
    'Your health conditions, allergies, medications, vaccines and '
    + 'procedures in one list, with the documents they came from. Start by '
    + 'adding an item, or upload a letter or report to keep with your '
    + 'records.'));

  view.degradedBox = h('div', { role: 'status' });
  root.appendChild(view.degradedBox);

  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const labels = { registry: 'My list', check: 'To check', add: 'Add item',
    import: 'Upload', docs: 'Documents' };
  for (const id of TABS) {
    const b = h('button', {
      class: 'tab', role: 'tab', type: 'button',
      'aria-selected': String(state.tab === id),
    }, labels[id]);
    b.addEventListener('click', () => showTab(state, view, id));
    view.tabBtns[id] = b;
    tabs.appendChild(b);
  }
  root.appendChild(tabs);

  view.countsBox = h('div', { class: 'cluster', role: 'status' });
  root.appendChild(view.countsBox);

  /* ------------------------------------------------------- my list pane */
  const listPane = h('section', { class: 'stack', 'aria-label': 'My list' });
  view.exportBtn = h('button', { class: 'btn btn-quiet rec-export',
    type: 'button',
    title: 'Saves your list as a FHIR file (.json) that other health apps '
      + 'can read' }, 'Download my list');
  view.exportBtn.addEventListener('click', () =>
    download('/api/records/export/fhir', 'balm-records.json'));
  const controls = view.controls = h('div', { class: 'cluster rec-controls' },
    h('div', { class: 'field rec-search' },
      h('label', { class: 'muted', for: 'rec-q' }, 'Search'),
      view.qInput = h('input', { class: 'input', id: 'rec-q', type: 'search',
        placeholder: 'Name, code or note' })),
    h('div', { class: 'field' },
      h('span', { class: 'muted rec-flabel', id: 'rec-show' }, 'Show'),
      view.kindChips = h('div', { class: 'cluster', role: 'group',
        'aria-labelledby': 'rec-show' })),
    view.exportBtn);
  view.qInput.addEventListener('input', () => {
    state.q = view.qInput.value;
    renderItems(state, view, ctx);
  });
  listPane.appendChild(controls);
  view.itemList = h('div', { class: 'stack', role: 'list' });
  listPane.appendChild(view.itemList);
  view.panes.registry = listPane;
  root.appendChild(listPane);

  /* ------------------------------------------------------ to-check pane */
  const checkPane = h('section', { class: 'stack', hidden: true,
    'aria-label': 'To check' });
  view.entryList = h('div', { class: 'stack' });
  checkPane.appendChild(view.entryList);
  view.panes.check = checkPane;
  root.appendChild(checkPane);

  /* ----------------------------------------------------------- add pane */
  const addPane = h('section', { class: 'stack', hidden: true,
    'aria-label': 'Add an item' });
  addPane.appendChild(h('p', { class: 'muted' },
    'Add something to your list by hand. Only the name is needed; '
    + 'everything you type is stored encrypted.'));
  view.addForm = buildItemForm(state, ctx, view, {
    item: null,
    onSaved: async (saved) => {
      Object.assign(state.form, blankForm(), { kind: state.form.kind });
      state.form.status = STATUSES[state.form.kind][0];
      view.addForm.reset();
      ui.toast('Added to your list', 'pass');
      state.kind = ''; state.q = ''; view.qInput.value = '';
      state.detail = saved && saved.id ? saved.id : null;
      await refreshAll(state, ctx, view);
      showTab(state, view, 'registry');
    },
  });
  addPane.appendChild(view.addForm.node);
  view.panes.add = addPane;
  root.appendChild(addPane);

  /* -------------------------------------------------- upload/import pane */
  const importPane = h('section', { class: 'stack', hidden: true,
    'aria-label': 'Upload or import' });
  importPane.appendChild(h('h2', null, 'Add documents'));
  importPane.appendChild(h('p', { class: 'muted rec-uploadintro' },
    'Add any record you have: PDFs, photos and scans, Word and OpenDocument '
    + 'files, spreadsheets, text, web pages, e-mails, files from another '
    + 'health app (FHIR or C-CDA) and .zip archives of these. Each file is '
    + 'stored encrypted, exactly as you gave it. BALM then reads it and '
    + 'tells you what it found. Nothing goes on your list until you say so.'));
  const docFile = h('input', { class: 'input rec-fileinput', type: 'file',
    multiple: true, id: 'rec-files' });
  view.dropZone = h('div', { class: 'panel stack rec-drop', role: 'group',
    'aria-label': 'Add files' },
    h('p', { class: 'rec-droptext' }, 'Drop files here'),
    h('div', { class: 'field rec-pick' },
      h('label', { class: 'muted', for: 'rec-files' }, 'or choose them (you can pick several)'),
      docFile));
  view.uploadNoteBox = h('p', { class: 'muted rec-note', role: 'status' });
  view.intakeList = h('div', { class: 'stack rec-intake', role: 'list',
    'aria-label': 'Files being added' });
  view.intakeDone = h('div', { class: 'cluster', role: 'status' });
  const take = (files) => {
    const list = Array.from(files || []);
    if (!list.length) {
      state.uploadNote = 'No file was dropped. Drop files here, or choose them.';
      renderNotes(state, view);
      return;
    }
    state.uploadNote = '';
    renderNotes(state, view);
    addFiles(state, view, ctx, list);
  };
  docFile.addEventListener('change', () => {
    if (docFile.files && docFile.files.length) {
      take(docFile.files);
      docFile.value = '';
    }
  });
  const hover = (on) => view.dropZone.classList[on ? 'add' : 'remove']('rec-drop-on');
  for (const type of ['dragenter', 'dragover']) {
    view.dropZone.addEventListener(type, (ev) => {
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      hover(true);
    });
  }
  view.dropZone.addEventListener('dragleave', () => hover(false));
  view.dropZone.addEventListener('drop', (ev) => {
    if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
    hover(false);
    take(ev && ev.dataTransfer ? ev.dataTransfer.files : []);
  });
  importPane.appendChild(view.dropZone);
  importPane.appendChild(view.uploadNoteBox);
  importPane.appendChild(view.intakeList);
  importPane.appendChild(view.intakeDone);
  importPane.appendChild(h('p', { class: 'muted rec-importnote' },
    'From a FHIR file (.json), conditions, allergies, vaccines and '
    + 'procedures are added to your list straight away, as before; anything '
    + 'else BALM reads waits under To check.'));
  view.panes.import = importPane;
  root.appendChild(importPane);

  /* ---------------------------------------------------------- docs pane */
  const docsPane = h('section', { class: 'stack', hidden: true,
    'aria-label': 'Documents' });
  view.searchInput = h('input', { class: 'input', id: 'rec-docq',
    type: 'search', placeholder: 'A word or phrase', maxlength: '200' });
  const searchBtn = h('button', { class: 'btn', type: 'submit' }, 'Search');
  view.searchForm = h('form', { class: 'cluster rec-docsearch', novalidate: true },
    h('div', { class: 'field rec-search' },
      h('label', { class: 'muted', for: 'rec-docq' }, 'Search inside your documents'),
      view.searchInput),
    searchBtn);
  view.searchForm.addEventListener('submit', (ev) => {
    if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
    runSearch(state, view, ctx, view.searchInput.value);
  });
  view.searchBox = h('div', { class: 'stack', role: 'status' });
  docsPane.appendChild(view.searchForm);
  docsPane.appendChild(view.searchBox);
  view.docList = h('div', { class: 'stack' });
  docsPane.appendChild(view.docList);
  view.panes.docs = docsPane;
  root.appendChild(docsPane);

  target.appendChild(root);
  view.root = root;
  showTab(state, view, state.tab);
  renderCounts(state, view);
  renderNotes(state, view);
  return view;
}

/* A plain GET the browser saves as a file (cookie-authenticated). */
function download(href, name) {
  if (typeof document === 'undefined') return;
  const a = document.createElement('a');
  a.setAttribute('href', href);
  a.setAttribute('download', name);
  if (document.body) document.body.appendChild(a);
  a.click();
  a.remove();
}

/* ------------------------------------------------------------ item form */
/* One form for both adding (item === null, state.form persists across tab
 * switches so nothing typed is lost) and editing an existing item. */
function buildItemForm(state, ctx, view, { item, onSaved, onCancel }) {
  const editing = Boolean(item);
  const pre = editing ? 'rec-edit' : 'rec';
  // editing works from the per-item buffer (J4): a re-render caused by a
  // search or filter must not rebuild the form from the stored item and
  // drop what the person has typed.
  const f = editing ? editBufferFor(state, item) : state.form;

  const kindSel = h('select', { class: 'select', id: pre + '-kind' },
    ...KINDS.map((k) => h('option', { value: k }, KIND_ONE[k])));
  kindSel.value = f.kind;
  if (editing) kindSel.disabled = true;
  const dispIn = h('input', { class: 'input', id: pre + '-display',
    type: 'text', maxlength: '512', placeholder: KIND_HINT[f.kind].example });
  dispIn.value = f.display;
  dispIn.addEventListener('input', () => { f.display = dispIn.value; });

  const statusSel = h('select', { class: 'select', id: pre + '-status' });
  const fillStatus = () => {
    statusSel.replaceChildren(...STATUSES[f.kind].map((s) =>
      h('option', { value: s }, statusLabel(s))));
    statusSel.value = f.status;
  };
  fillStatus();
  statusSel.addEventListener('change', () => { f.status = statusSel.value; });

  const dtIn = h('input', { class: 'input', id: pre + '-dt', type: 'date' });
  dtIn.value = f.effective_dt;
  dtIn.addEventListener('input', () => { f.effective_dt = dtIn.value; });
  const dtHelp = h('p', { class: 'help' }, KIND_HINT[f.kind].date);
  const medHint = h('p', { class: 'muted rec-medhint' },
    'Tip: for medicines you take now, the Medications card also keeps '
    + 'doses and a daily check-in.');
  medHint.hidden = f.kind !== 'medication';

  kindSel.addEventListener('change', () => {
    f.kind = kindSel.value;
    f.status = STATUSES[f.kind][0];
    fillStatus();
    dispIn.setAttribute('placeholder', KIND_HINT[f.kind].example);
    dtHelp.textContent = KIND_HINT[f.kind].date;
    medHint.hidden = f.kind !== 'medication';
  });

  const notesIn = h('textarea', { class: 'textarea', id: pre + '-notes',
    rows: 3, maxlength: '2000',
    placeholder: 'Anything worth remembering, such as how severe it is or '
      + 'who diagnosed it' });
  notesIn.value = f.notes;
  notesIn.addEventListener('input', () => { f.notes = notesIn.value; });

  const docSel = h('select', { class: 'select', id: pre + '-doc' });
  const setDocs = (docs) => {
    docSel.replaceChildren(h('option', { value: '' }, 'No document'),
      ...(docs || []).map((d) => h('option', { value: d.id },
        (d.filename || 'Document') + ' (' + docKindLabel(d) + ')')));
    if (f.document_id && !(docs || []).some((d) => d.id === f.document_id)) {
      f.document_id = '';
    }
    docSel.value = f.document_id || '';
  };
  setDocs(state.documents);
  docSel.addEventListener('change', () => { f.document_id = docSel.value; });

  /* A medical code is optional and most people never need one, so it sits
   * in a closed section instead of at the top of the form. */
  const sysSel = h('select', { class: 'select', id: pre + '-sys' },
    ...CODE_SYSTEMS.map((s) => h('option', { value: s },
      CODE_SYSTEM_LABEL[s])));
  sysSel.value = f.code_system;
  const codeIn = h('input', { class: 'input', id: pre + '-code',
    type: 'text', maxlength: '32', placeholder: 'e.g. 195967001' });
  codeIn.value = f.code;
  codeIn.addEventListener('input', () => { f.code = codeIn.value; });
  sysSel.addEventListener('change', () => {
    f.code_system = sysSel.value;
    if (f.code_system === 'none') { f.code = ''; codeIn.value = ''; }
  });
  const codeBox = h('details', { class: 'rec-codebox' },
    h('summary', null, 'Medical code (optional)'),
    h('p', { class: 'muted' },
      'Some paperwork prints a standard code next to a diagnosis or '
      + 'vaccine. If yours does, you can copy it here. Otherwise leave '
      + 'this alone.'),
    h('div', { class: 'cluster rec-fields' },
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: pre + '-sys' }, 'Coding system'),
        sysSel),
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: pre + '-code' }, 'Code'),
        codeIn)));
  if (f.code) codeBox.setAttribute('open', '');

  const errorBox = h('div', { class: 'stack', role: 'alert' });
  const saveBtn = h('button', { class: 'btn btn-primary', type: 'submit' },
    editing ? 'Save changes' : 'Save to my list');
  const actions = h('div', { class: 'cluster' }, saveBtn);
  if (editing) {
    const cancel = h('button', { class: 'btn btn-quiet', type: 'button' },
      'Cancel');
    cancel.addEventListener('click', () => onCancel && onCancel());
    actions.appendChild(cancel);
  }

  const node = h('form', { class: 'stack rec-form', novalidate: true },
    h('div', { class: 'cluster rec-fields' },
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: pre + '-kind' }, 'What is it?'),
        kindSel),
      h('div', { class: 'field rec-grow' },
        h('label', { class: 'muted', for: pre + '-display' }, 'Name'),
        dispIn)),
    medHint,
    h('div', { class: 'cluster rec-fields' },
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: pre + '-status' }, 'Status'),
        statusSel),
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: pre + '-dt' }, 'Date (optional)'),
        dtIn, dtHelp)),
    h('div', { class: 'field' },
      h('label', { class: 'muted', for: pre + '-notes' }, 'Notes (optional)'),
      notesIn),
    h('div', { class: 'field' },
      h('label', { class: 'muted', for: pre + '-doc' },
        'Which document is this from? (optional)'),
      docSel,
      h('p', { class: 'help' },
        'Documents you have uploaded appear in this list.')),
    codeBox,
    errorBox,
    actions);

  node.addEventListener('submit', async (ev) => {
    if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
    errorBox.replaceChildren();
    const check = validateForm(f);
    if (!check.ok) {
      errorBox.appendChild(h('p', { class: 'form-error' },
        check.errors.join(' ')));
      if (/code/i.test(check.errors.join(' '))) codeBox.setAttribute('open', '');
      return;
    }
    saveBtn.disabled = true;
    try {
      let saved;
      let changed = true;
      if (editing) {
        // Send only the user's edits. Compare with the latest item too so a
        // corrected note preserves metadata refreshed while the form was open.
        const current = state.items.find((x) => x.id === item.id) || item;
        const edited = editPayload(f.original, f);
        const body = editPayload(current, f);
        for (const key of Object.keys(body)) {
          if (!Object.hasOwn(edited, key)) delete body[key];
        }
        changed = Object.keys(body).length > 0;
        saved = changed
          ? (await call(ctx, '/api/records/items/' + item.id,
            { method: 'PATCH', body })).item
          : item;
      } else {
        saved = (await call(ctx, '/api/records/items',
          { method: 'POST', body: formPayload(f) })).item;
      }
      if (onSaved) await onSaved(saved, { changed });
    } catch (err) {
      if (!alive) return;
      errorBox.appendChild(h('p', { class: 'form-error' },
        degradeMessage(err)));
    } finally {
      saveBtn.disabled = false;
    }
  });

  return {
    node,
    setDocs,
    setDoc(id) { f.document_id = id || ''; docSel.value = f.document_id; },
    reset() {
      kindSel.value = f.kind; fillStatus();
      dispIn.value = f.display; dtIn.value = f.effective_dt;
      notesIn.value = f.notes; sysSel.value = f.code_system;
      codeIn.value = f.code; docSel.value = f.document_id || '';
      codeBox.removeAttribute('open');
      errorBox.replaceChildren();
    },
  };
}

/* -------------------------------------------------------------- render */
function renderCounts(state, view) {
  view.countsBox.replaceChildren(
    ...countChips(state.items, state.documents.length)
      .map((t) => h('span', { class: 'chip' }, t)));
  view.degradedBox.replaceChildren(
    ...(state.degraded ? [ui.degraded(state.degraded)] : []));
  view.exportBtn.hidden = !state.items.length;
  view.controls.hidden = !state.items.length; // nothing to search or filter yet
  const waiting = state.entries.length;
  view.tabBtns.check.textContent = waiting ? 'To check (' + waiting + ')' : 'To check';
  view.searchForm.hidden = !state.documents.length;
}

function renderItems(state, view, ctx) {
  const chipFor = (kind, label) => {
    const on = state.kind === kind;
    const b = h('button', {
      class: 'chip' + (on ? ' chip-on' : ''), type: 'button',
      'aria-pressed': String(on),
    }, label);
    b.addEventListener('click', () => {
      state.kind = kind;
      renderItems(state, view, ctx);
    });
    return b;
  };
  view.kindChips.replaceChildren(chipFor('', 'All'),
    ...KINDS.map((k) => chipFor(k, KIND_LABEL[k])));

  const items = byEffective(filterItems(state.items,
    { kind: state.kind, q: state.q }));
  if (!items.length) {
    if (state.items.length) {
      view.itemList.replaceChildren(ui.emptyState('Nothing matches',
        'No item fits that search or filter. Clear them to see your whole '
        + 'list.'));
      return;
    }
    const addBtn = h('button', { class: 'btn btn-primary', type: 'button' },
      'Add an item');
    addBtn.addEventListener('click', () => showTab(state, view, 'add'));
    const upBtn = h('button', { class: 'btn', type: 'button' },
      'Upload or import');
    upBtn.addEventListener('click', () => showTab(state, view, 'import'));
    view.itemList.replaceChildren(ui.emptyState('Your list is empty',
      state.degraded ? 'Your records could not be loaded just now.'
        : 'Add your first condition, allergy, vaccine or procedure by hand, '
          + 'or bring in a file from another health app.',
      h('div', { class: 'cluster rec-emptyacts' }, addBtn, upBtn)));
    return;
  }
  const rows = [];
  view.itemRows = {};
  for (const it of items) {
    const open = state.detail === it.id;
    const code = codeChip(it);
    const when = it.effective_dt
      ? KIND_HINT[it.kind].word + ' ' + day(it.effective_dt) : '';
    const row = h('button', {
      class: 'panel row rec-row', type: 'button',
      'aria-expanded': String(open),
    },
      h('div', { class: 'stack rec-rowmain' },
        h('div', { class: 'cluster' },
          h('strong', null, it.display),
          ui.badge(statusLabel(it.status), statusTone(it.status)),
          h('span', { class: 'muted' }, KIND_ONE[it.kind]),
          when ? h('span', { class: 'muted' }, when) : null,
          code ? h('span', { class: 'chip mono' }, code) : null),
        h('span', { class: 'muted rec-prov' }, provenanceLine(it, ui.fmtDate))));
    row.addEventListener('click', () => {
      state.detail = open ? null : it.id;
      state.editing = null;
      renderItems(state, view, ctx);
    });
    const holder = h('div', { class: 'stack rec-item', role: 'listitem' }, row,
      open ? detailPanel(state, view, ctx, it) : null);
    view.itemRows[it.id] = holder;
    rows.push(holder);
  }
  view.itemList.replaceChildren(...rows);
}

function detailPanel(state, view, ctx, it) {
  if (state.editing === it.id) {
    const form = buildItemForm(state, ctx, view, {
      item: it,
      onSaved: async (saved, info) => {
        state.editing = null;
        // the buffer lives only while the form is open: confirmed save
        // (with or without changes) ends it (J4)
        state.editBuf.delete(it.id);
        if (info && info.changed === false) {
          // nothing was sent: never claim a change was saved
          ui.toast('Nothing changed', 'hold');
        } else {
          ui.toast('Changes saved', 'pass');
        }
        await refreshAll(state, ctx, view);
      },
      onCancel: () => {
        state.editing = null;
        state.editBuf.delete(it.id);
        renderItems(state, view, ctx);
      },
    });
    return h('div', { class: 'panel stack rec-detail' },
      h('h2', null, 'Edit ' + it.display), form.node);
  }

  const statusSel = h('select', { class: 'select', id: 'rec-detail-status' },
    ...STATUSES[it.kind].map((s) => h('option', { value: s },
      statusLabel(s))));
  statusSel.value = it.status;
  statusSel.addEventListener('change', async () => {
    try {
      await call(ctx, '/api/records/items/' + it.id,
        { method: 'PATCH', body: { status: statusSel.value } });
      ui.toast('Status updated', 'pass');
      await refreshAll(state, ctx, view);
    } catch (err) {
      statusSel.value = it.status;
      ui.toast(degradeMessage(err), 'fail');
    }
  });
  const editBtn = h('button', { class: 'btn', type: 'button' }, 'Edit');
  editBtn.addEventListener('click', () => {
    state.editing = it.id;
    renderItems(state, view, ctx);
  });
  const delBtn = h('button', { class: 'btn btn-danger', type: 'button' },
    'Delete');
  delBtn.addEventListener('click', async () => {
    const yes = await ui.confirmDialog({
      title: 'Delete this item?',
      body: it.display + ' will be removed from your list. Any document it '
        + 'came from is kept.',
      confirmText: 'Delete', danger: true,
    });
    if (!yes) return;
    try {
      await call(ctx, '/api/records/items/' + it.id, { method: 'DELETE' });
      state.editBuf.delete(it.id);
      state.detail = null;
      ui.toast('Deleted', 'pass');
      await refreshAll(state, ctx, view);
    } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
  });

  const facts = [];
  if (it.effective_dt) {
    facts.push([KIND_HINT[it.kind].date, day(it.effective_dt)]);
  }
  const code = codeChip(it);
  if (code) facts.push(['Medical code', code]);
  for (const pair of valueLines(it.value)) facts.push(pair);

  return h('div', { class: 'panel stack rec-detail', 'aria-live': 'polite' },
    h('div', { class: 'cluster' },
      h('h2', null, it.display),
      ui.badge(statusLabel(it.status), statusTone(it.status)),
      h('span', { class: 'muted' }, KIND_ONE[it.kind])),
    facts.length
      ? h('dl', { class: 'rec-facts' }, ...facts.map(([k, v]) =>
        h('div', { class: 'rec-fact' }, h('dt', { class: 'muted' }, k),
          h('dd', null, v))))
      : h('p', { class: 'muted' }, 'No date or notes recorded yet.'),
    h('p', { class: 'muted rec-prov' }, provenanceLine(it, ui.fmtDate)),
    h('div', { class: 'cluster rec-detailacts' },
      h('div', { class: 'field' },
        h('label', { class: 'muted', for: 'rec-detail-status' },
          'Change status'), statusSel),
      editBtn, delBtn));
}

function renderDocs(state, view, ctx) {
  if (!state.documents.length) {
    const upBtn = h('button', { class: 'btn btn-primary', type: 'button' },
      'Upload a document');
    upBtn.addEventListener('click', () => showTab(state, view, 'import'));
    view.docList.replaceChildren(ui.emptyState('No documents yet',
      'Letters, reports and scans you upload are kept here, next to the '
      + 'items that came from them.', upBtn));
    return;
  }
  const docRows = {};
  const rows = state.documents.map((d) => {
    const linked = state.items.filter((it) => it.document_id === d.id
      || (it.provenance && it.provenance.document_id === d.id));
    const acts = [];
    const busy = state.busyDoc === d.id;
    // while another document is read, this one's reading buttons wait (and say why)
    const waiting = Boolean(state.busyDoc) && !busy;
    let held = false;
    const where = busy && state.readingDoc === d.id
      ? readLine({ read: { status: 'reading' } }) : readLine(d);

    if (where.state === 'unread' || where.state === 'read' || where.state === 'empty') {
      const readBtn = h('button', { class: where.state === 'unread' ? 'btn btn-primary' : 'btn',
        type: 'button' }, where.state === 'unread' ? 'Read this document' : 'Read it again');
      if (busy || waiting) readBtn.disabled = true;
      readBtn.addEventListener('click', () => readStored(state, view, ctx, d));
      if (!(d.doc_kind === 'fhir' && where.state === 'read' && !d.read)) {
        acts.push(readBtn);
        held = held || waiting;
      }
    }
    if (canAskModelForPictures(d)) {
      const modelBtn = h('button', { class: 'btn', type: 'button' },
        'Read the pictures with the AI model');
      if (busy || waiting) modelBtn.disabled = true;
      modelBtn.addEventListener('click', () => readStored(state, view, ctx, d, { pictures: 'model' }));
      acts.push(modelBtn);
      held = held || waiting;
    }
    if (Number(d.text_chars) > 0) {
      const open = state.viewer && state.viewer.docId === d.id;
      const textBtn = h('button', { class: 'btn', type: 'button',
        'aria-expanded': String(Boolean(open)) }, open ? 'Close the text' : 'View the text');
      textBtn.addEventListener('click', () => (open
        ? closeViewer(state, view, ctx) : openViewer(state, view, ctx, d)));
      acts.push(textBtn);
    }
    if (Number(d.to_check) > 0) {
      const checkBtn = h('button', { class: 'btn', type: 'button' },
        'Check ' + d.to_check + (d.to_check === 1 ? ' entry' : ' entries'));
      checkBtn.addEventListener('click', () => showTab(state, view, 'check'));
      acts.push(checkBtn);
    }

    if (d.doc_kind !== 'fhir') {
      const addBtn = h('button', { class: 'btn', type: 'button' },
        'Add an item from this document');
      addBtn.addEventListener('click', () => {
        view.addForm.setDoc(d.id);
        showTab(state, view, 'add');
      });
      acts.push(addBtn);
    }

    const job = d.ocr_job_id ? state.ocrJobs[d.ocr_job_id] : null;
    const ocr = ocrLine(d, job);
    if (d.doc_kind === 'pdf' && (!ocr || ocr.retry)) {
      const ocrBtn = h('button', { class: 'btn', type: 'button' },
        ocr ? 'Try reading lab results again' : 'Read lab results');
      if (busy || waiting) ocrBtn.disabled = true;
      held = held || waiting;
      ocrBtn.addEventListener('click', async () => {
        if (state.busyDoc) { ui.toast(ONE_AT_A_TIME, 'hold'); return; }
        state.busyDoc = d.id;
        renderDocs(state, view, ctx);
        try {
          const r = await call(ctx,
            '/api/records/documents/' + d.id + '/ocr', { method: 'POST' });
          const sent = r.ocr && r.ocr.status === 'requested';
          ui.toast(sent ? 'Sent to Labs. Open the Labs card to check the '
            + 'results.' : 'Lab reading is not available right now.',
          sent ? 'pass' : 'hold');
          state.busyDoc = '';
          await refreshAll(state, ctx, view);
        } catch (err) {
          state.busyDoc = '';
          ui.toast(degradeMessage(err), 'fail');
          renderDocs(state, view, ctx);
        }
      });
      acts.push(ocrBtn);
    }
    if (ocr && !ocr.retry && typeof ctx.nav === 'function') {
      const labsBtn = h('button', { class: 'btn', type: 'button' },
        'Open Labs');
      labsBtn.addEventListener('click', () => ctx.nav('/app/labs'));
      acts.push(labsBtn);
    }

    const dlBtn = h('button', { class: 'btn btn-quiet', type: 'button' },
      'Download');
    dlBtn.addEventListener('click', () =>
      download('/api/records/documents/' + d.id + '/file',
        d.filename || 'record'));
    acts.push(dlBtn);

    const delBtn = h('button', { class: 'btn btn-danger', type: 'button' },
      'Delete');
    delBtn.addEventListener('click', async () => {
      const yes = await ui.confirmDialog({
        title: 'Delete this document?',
        body: (d.filename || 'This document') + ' will be deleted for good, '
          + 'with the text BALM read from it. '
          + (linked.length ? 'The ' + linked.length + (linked.length === 1
            ? ' item' : ' items') + ' linked to it stay in your list.'
            : 'Nothing in your list is linked to it.'),
        confirmText: 'Delete', danger: true,
      });
      if (!yes) return;
      try {
        await call(ctx, '/api/records/documents/' + d.id,
          { method: 'DELETE' });
        if (state.viewer && state.viewer.docId === d.id) state.viewer = null;
        ui.toast('Document deleted', 'pass');
        await refreshAll(state, ctx, view);
      } catch (err) { ui.toast(degradeMessage(err), 'fail'); }
    });
    acts.push(delBtn);

    const report = d.import_report;
    const text = textLine(d);
    // With the text line shown, the older line is kept only where it adds
    // something: a reading in progress, or what a reading understood.
    const showRead = Boolean(where.text) && (!text || where.state === 'reading'
      || where.state === 'read' || where.state === 'unread');
    const detail = readDetail(d);
    const model = where.state === 'read' ? modelLine(d.read) : '';
    const notes = (d.read && Array.isArray(d.read.notes)) ? d.read.notes : [];
    const showLab = d.doc_kind === 'pdf' && !ocr
      && !(d.read && d.read.status === 'read' && d.read.doc_class !== 'lab_report');
    const row = h('div', { class: 'panel stack rec-doc' },
      h('div', { class: 'cluster' },
        h('strong', { class: 'rec-docname' }, d.filename || 'Document'),
        h('span', { class: 'chip' }, docKindLabel(d))),
      d.label ? h('div', { class: 'rec-doclabel' }, d.label) : null,
      h('div', { class: 'muted rec-prov' },
        'Uploaded ' + day(d.received_at)
        + (d.entered_by_name ? ' by ' + d.entered_by_name : '')
        + ' · ' + byteSize(d.size)),
      text ? h('p', { class: 'rec-textstate', role: 'status' },
        ui.badge(text.label, text.tone), ' ', text.text) : null,
      text && text.part ? h('p', { class: 'muted rec-textnote' }, text.part) : null,
      text && text.canDo ? h('p', { class: 'muted rec-textnote' }, text.canDo) : null,
      showRead && text && where.state === 'unread'
        ? h('p', { class: 'muted rec-read' }, where.text) : null,
      showRead && !(text && where.state === 'unread') ? h('p', { class: 'rec-read' },
        ui.badge(where.state === 'read' ? 'Read' : where.state === 'reading'
          ? 'Reading' : where.state === 'unread' ? 'Not read' : 'Stored only',
        where.tone), ' ', where.text) : null,
      detail ? h('p', { class: 'muted rec-readhow' }, detail) : null,
      ...notes.map((n) => h('p', { class: 'muted rec-readnote' }, n)),
      model ? h('p', { class: 'muted rec-readnote' }, model) : null,
      report ? h('p', { class: 'muted' }, fhirReportLine(report)) : null,
      h('p', { class: 'muted rec-linked' }, linked.length
        ? 'Linked to: ' + linked.map((it) => it.display).join(', ')
        : 'No items in your list are linked to this document yet.'),
      showLab ? h('p', { class: 'muted' },
        'If this is a lab report, “Read lab results” sends it to the Labs '
        + 'card, where you check each value before it is kept.') : null,
      ocr ? h('p', { class: 'rec-ocr' },
        ui.badge('Lab results', ocr.tone), ' ', ocr.text) : null,
      held ? h('p', { class: 'muted rec-wait' }, ONE_AT_A_TIME) : null,
      h('div', { class: 'cluster' }, ...acts),
      state.viewer && state.viewer.docId === d.id
        ? viewerPanel(state, view, ctx, d) : null,
      h('details', { class: 'rec-finger' },
        h('summary', null, 'File fingerprint'),
        h('p', { class: 'muted' },
          'A fingerprint (SHA-256) of the file as you uploaded it. If the '
          + 'file ever changed, this would no longer match.'),
        h('div', { class: 'mono rec-hash' }, d.sha256 || '—')));
    docRows[d.id] = row;
    return row;
  });
  view.docRows = docRows;
  view.docList.replaceChildren(...rows);
  lookUpOcrJobs(state, view, ctx);
}

/* ------------------------------------------------- reading a document */
/* Ask for a reading and follow its job. `onStep(text)` gets each stage in
 * plain words. Resolves to the job's result ({status, summary, ...}), or to
 * {status: 'slow'} when the page stops waiting (the job goes on), or throws. */
async function readAndWait(ctx, docId, onStep, how) {
  const asked = await call(ctx, '/api/records/documents/' + docId + '/read',
    { method: 'POST', body: how || {} });
  if (!asked || !asked.job_id) {
    const r = (asked && asked.read) || {};
    return { status: r.status || 'stored_only', summary: r.summary || '' };
  }
  for (let i = 0; i < timing.most; i += 1) {
    await pause(i < 3 ? timing.first : timing.each);
    if (!alive) return { status: 'left' };
    const job = await call(ctx, '/api/records/jobs/' + asked.job_id);
    if (job && job.status === 'done') return job.result || { status: 'read' };
    if (job && job.status === 'failed') {
      const e = new Error('reading failed'); e.status = 500;
      throw e;
    }
    if (job && job.progress && onStep) onStep(readStep(job.progress.stage));
  }
  return { status: 'slow' };
}

function pause(ms) {
  return new Promise((resolve) => { setTimeout(resolve, ms); });
}

const ONE_AT_A_TIME = 'Another document is being read. When it is done, this one can be read.';

/* "Read this document" on a stored one. */
async function readStored(state, view, ctx, d, how) {
  if (state.busyDoc) {
    if (state.busyDoc !== d.id) ui.toast(ONE_AT_A_TIME, 'hold');
    return;
  }
  state.busyDoc = d.id;
  state.readingDoc = d.id;
  renderDocs(state, view, ctx);
  try {
    const result = await readAndWait(ctx, d.id, null, how);
    if (!alive) return;
    state.busyDoc = '';
    state.readingDoc = '';
    if (result.status === 'slow') {
      ui.toast('Still being read. Reload this page in a little while.', 'hold');
    } else {
      ui.toast(result.summary || 'Read.', result.status === 'read' ? 'pass' : 'hold');
    }
    if (state.viewer && state.viewer.docId === d.id) state.viewer = null;
    await refreshAll(state, ctx, view);
  } catch (err) {
    if (!alive) return;
    state.busyDoc = '';
    state.readingDoc = '';
    ui.toast(err && err.status === 500 && !err.code
      ? 'BALM could not finish reading this document. It is still stored. '
        + 'Please try again.' : degradeMessage(err), 'fail');
    await refreshAll(state, ctx, view);
  }
}

/* ------------------------------------------------------- files coming in */
/* One file at a time: upload it (with progress), then read each document it
 * became (a zip becomes several), and say what was understood. */
async function addFiles(state, view, ctx, files) {
  for (const f of files) {
    state.intake.push({ file: f, name: f.name || 'File', size: f.size,
      stage: 'waiting', pct: 0, step: '', line: '', tone: 'run' });
  }
  renderIntake(state, view, ctx);
  if (state.intakeBusy) return;      // the files join the queue already running
  state.intakeBusy = true;
  try {
    for (;;) {
      const row = state.intake.find((r) => r.stage === 'waiting');
      if (!row || !alive) break;
      await takeOne(state, view, ctx, row);
    }
  } finally {
    state.intakeBusy = false;
  }
  if (!alive) return;
  await refreshAll(state, ctx, view);
  renderIntake(state, view, ctx);
}

async function takeOne(state, view, ctx, row) {
  const paint = () => { if (alive) renderIntake(state, view, ctx); };
  row.stage = 'uploading';
  paint();
  let results;
  try {
    results = await ctx.upload('/api/records/documents', [row.file], {
      onProgress: (_loaded, _total, pct) => { row.pct = pct; paint(); },
    });
  } catch (err) {
    row.stage = 'failed'; row.tone = 'fail';
    row.line = err && err.status === 413 ? uploadErrorText('too_large') : degradeMessage(err);
    paint();
    return;
  }
  row.file = null;
  const list = Array.isArray(results) ? results : [];
  const parts = list.filter((r) => r && (r.document || r.error));
  if (!parts.length) {
    row.stage = 'failed'; row.tone = 'fail'; row.line = uploadErrorText('');
    paint();
    return;
  }
  // A zip archive comes back as several documents: the first takes this row,
  // the others get rows of their own right under it.
  const rows = parts.map((r, i) => {
    if (i === 0) return row;
    const extra = { name: (r.document && r.document.filename) || r.filename || 'File',
      size: r.document ? r.document.size : undefined, stage: 'stored', pct: 100,
      step: '', line: '', tone: 'run' };
    state.intake.splice(state.intake.indexOf(row) + i, 0, extra);
    return extra;
  });
  if (parts.length > 1 && parts[0].document) row.name = parts[0].document.filename || row.name;
  const notes = list.filter((r) => r && r.archive_notes).flatMap((r) => r.archive_notes);
  for (let i = 0; i < parts.length; i += 1) {
    if (!alive) return;
    await settle(state, view, ctx, rows[i], parts[i]);
  }
  if (notes.length) rows[rows.length - 1].line += ' ' + notes.join(' ');
  paint();
}

/* One stored document (or one refusal) to its final line. */
async function settle(state, view, ctx, row, r) {
  const paint = () => { if (alive) renderIntake(state, view, ctx); };
  if (r.error) {
    row.stage = 'refused'; row.tone = 'fail'; row.line = uploadErrorText(r.error);
    paint();
    return;
  }
  const doc = r.document;
  row.docId = doc.id;
  if (r.imported) {
    row.stage = 'done'; row.tone = 'pass';
    row.line = 'Imported. ' + fhirReportLine(r.report);
    paint();
    return;
  }
  if (doc.read && doc.read.status === 'stored_only') {
    row.stage = 'done'; row.tone = 'hold'; row.line = readLine(doc).text;
    paint();
    return;
  }
  row.stage = 'stored';
  paint();
  try {
    row.stage = 'reading';
    const result = await readAndWait(ctx, doc.id, (step) => { row.step = step; paint(); });
    if (result.status === 'slow') {
      row.stage = 'slow'; row.tone = 'run';
    } else if (result.status === 'read') {
      row.stage = 'done'; row.tone = 'pass'; row.line = result.summary || 'Read.';
      row.found = Number(result.proposals) || 0;
      const model = modelLine({ model: result.model });
      if (model) row.line += ' ' + model;
    } else {
      row.stage = 'done'; row.tone = 'hold';
      row.line = result.summary || 'Stored. BALM could not read it.';
    }
  } catch (err) {
    row.stage = 'done'; row.tone = 'hold';
    row.line = 'Stored. BALM could not finish reading it; open Documents to '
      + 'try again.';
  }
  paint();
}

function renderIntake(state, view, ctx) {
  const rows = state.intake.map((row) => {
    const active = row.stage === 'uploading' || row.stage === 'reading'
      || row.stage === 'stored' || row.stage === 'waiting';
    const meter = row.stage === 'uploading'
      ? h('progress', { class: 'rec-progress', max: '100', value: String(row.pct || 0),
        'aria-label': 'Upload progress for ' + row.name })
      : row.stage === 'reading' || row.stage === 'stored'
        ? h('progress', { class: 'rec-progress', 'aria-label': 'Reading ' + row.name })
        : null;
    const badge = row.stage === 'done' || row.stage === 'slow'
      ? ui.badge(row.tone === 'pass' ? 'Read' : row.stage === 'slow' ? 'Reading' : 'Stored', row.tone)
      : row.stage === 'refused' || row.stage === 'failed'
        ? ui.badge('Not stored', 'fail') : null;
    return h('div', { class: 'panel stack rec-intakerow', role: 'listitem',
      'aria-busy': String(active) },
      h('div', { class: 'cluster' },
        h('strong', { class: 'rec-docname' }, row.name),
        Number.isFinite(row.size) ? h('span', { class: 'muted' }, byteSize(row.size)) : null,
        badge),
      meter,
      h('p', { class: active ? 'muted rec-stage' : 'rec-stage' }, stageLine(row)));
  });
  view.intakeList.replaceChildren(...rows);
  const working = state.intake.some((r) => ['waiting', 'uploading', 'stored', 'reading'].includes(r.stage));
  const found = state.intake.reduce((n, r) => n + (r.found || 0), 0);
  const done = [];
  if (!working && state.intake.length) {
    if (found) {
      const go = h('button', { class: 'btn btn-primary', type: 'button' },
        'Check ' + found + (found === 1 ? ' entry' : ' entries'));
      go.addEventListener('click', () => showTab(state, view, 'check'));
      done.push(go);
    }
    const docsBtn = h('button', { class: 'btn', type: 'button' }, 'See your documents');
    docsBtn.addEventListener('click', () => showTab(state, view, 'docs'));
    done.push(docsBtn);
    const clear = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Clear this list');
    clear.addEventListener('click', () => { state.intake = []; renderIntake(state, view, ctx); });
    done.push(clear);
  }
  view.intakeDone.replaceChildren(...done);
}

/* --------------------------------------------------- the confirm queue */
function renderEntries(state, view, ctx) {
  if (!state.entries.length) {
    const upBtn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Add documents');
    upBtn.addEventListener('click', () => showTab(state, view, 'import'));
    view.entryList.replaceChildren(ui.emptyState('Nothing to check',
      'When BALM reads a document you add, what it finds waits here with '
      + 'the words it came from, until you add it to your list or say it is '
      + 'not right.', upBtn));
    return;
  }
  const blocks = [h('p', { class: 'muted rec-checkintro' },
    'BALM read these from your documents. Nothing is on your list until you '
    + 'add it. Each one shows the words it came from, so you can check it.')];
  for (const group of groupEntries(state.entries)) {
    const d = group.document || {};
    const cards = group.entries.map((p) => entryCard(state, view, ctx, p));
    const plain = group.entries.filter((p) => p.target === 'item');
    const head = h('div', { class: 'cluster rec-grouphead' },
      h('h2', null, d.label || d.filename || 'A document'),
      d.label && d.filename ? h('span', { class: 'muted' }, d.filename) : null);
    if (plain.length > 1) {
      const allBtn = h('button', { class: 'btn', type: 'button' },
        'Add all ' + plain.length + ' to my list');
      if (state.busyEntry) allBtn.disabled = true;
      allBtn.addEventListener('click', async () => {
        const yes = await ui.confirmDialog({
          title: 'Add all ' + plain.length + ' to your list?',
          body: 'Each one is added as BALM read it. You can change or delete '
            + 'any of them later under My list.',
          confirmText: 'Add all',
        });
        if (!yes) return;
        await answerMany(state, view, ctx, plain);
      });
      head.appendChild(allBtn);
    }
    blocks.push(h('section', { class: 'stack rec-group', 'aria-label':
      'From ' + (d.filename || 'a document') }, head, ...cards));
  }
  view.entryList.replaceChildren(...blocks);
}

function entryCard(state, view, ctx, p) {
  const busy = Boolean(state.busyEntry);
  const when = p.effective_dt ? day(p.effective_dt) : '';
  const lines = entryDetail(p);
  const quote = h('blockquote', { class: 'quote rec-quote' },
    '\u201c' + (p.quote || '') + '\u201d',
    h('span', { class: 'qs' }, 'From ' + ((p.document && p.document.filename) || 'the document')
      + (p.page ? ', page ' + p.page : '')));
  const addBtn = h('button', { class: 'btn btn-primary', type: 'button' }, confirmLabel(p));
  const editBtn = h('button', { class: 'btn', type: 'button' }, 'Change it first');
  const noBtn = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Not right');
  for (const b of [addBtn, editBtn, noBtn]) if (busy) b.disabled = true;
  addBtn.addEventListener('click', () => answer(state, view, ctx, p, 'confirm', {}));
  noBtn.addEventListener('click', () => answer(state, view, ctx, p, 'dismiss'));
  editBtn.addEventListener('click', () => {
    state.entryEdit = state.entryEdit === p.id ? null : p.id;
    state.entryForm = null;
    renderEntries(state, view, ctx);
  });
  const hasLink = p.kind === 'labs' || p.kind === 'imaging_report';
  return h('div', { class: 'panel stack rec-entry' },
    h('div', { class: 'cluster' },
      h('span', { class: 'chip' }, entryWord(p)),
      h('strong', { class: 'rec-entryname' }, p.display || ''),
      p.item_status ? ui.badge(statusLabel(p.item_status), statusTone(p.item_status)) : null,
      when ? h('span', { class: 'muted' }, when) : null),
    lines.length ? h('dl', { class: 'rec-facts' }, ...lines.map(([k, v]) =>
      h('div', { class: 'rec-fact' }, h('dt', { class: 'muted' }, k), h('dd', null, v)))) : null,
    quote,
    h('p', { class: 'muted rec-foundby' }, foundBy(p)),
    state.entryEdit === p.id && !hasLink ? entryEditForm(state, view, ctx, p)
      : h('div', { class: 'cluster rec-entryacts' }, addBtn, hasLink ? null : editBtn, noBtn));
}

/* "Change it first": the same entry, corrected by the person, then added. */
function entryEditForm(state, view, ctx, p) {
  // what was typed is kept in page state, so a refresh (a reading or an
  // upload finishing) draws the form again with it, as state.form does
  if (!state.entryForm || state.entryForm.id !== p.id) state.entryForm = { id: p.id, f: entryForm(p) };
  const f = state.entryForm.f;
  const pre = 'rec-e-' + p.id;
  const field = (label, node, id) => h('div', { class: 'field' },
    h('label', { class: 'muted', for: id }, label), node);
  const input = (key, attrs) => {
    const node = h('input', Object.assign({ class: 'input', id: pre + '-' + key, type: 'text' }, attrs));
    node.value = f[key] || '';
    node.addEventListener('input', () => { f[key] = node.value; });
    return node;
  };
  const dateIn = input('effective_dt', { type: 'date' });
  const fields = [];
  if (p.kind === 'visit') {
    fields.push(field('Date of the visit', dateIn, pre + '-effective_dt'),
      field('Clinic or hospital', input('facility', { maxlength: '200' }), pre + '-facility'),
      field('Seen by', input('provider', { maxlength: '200' }), pre + '-provider'),
      field('Reason', input('reason', { maxlength: '300' }), pre + '-reason'));
  } else {
    const statusSel = h('select', { class: 'select', id: pre + '-status' },
      ...(STATUSES[p.kind] || []).map((st) => h('option', { value: st }, statusLabel(st))));
    statusSel.value = f.status;
    statusSel.addEventListener('change', () => { f.status = statusSel.value; });
    const noteIn = h('textarea', { class: 'textarea', id: pre + '-note', rows: 2, maxlength: '2000' });
    noteIn.value = f.note;
    noteIn.addEventListener('input', () => { f.note = noteIn.value; });
    fields.push(field('Name', input('display', { maxlength: '512' }), pre + '-display'),
      field('Status', statusSel, pre + '-status'),
      field('Date (optional)', dateIn, pre + '-effective_dt'),
      field(noteLabel(p), noteIn, pre + '-note'));
  }
  const errorBox = h('div', { class: 'stack', role: 'alert' });
  const save = h('button', { class: 'btn btn-primary', type: 'submit' }, confirmLabel(p));
  const cancel = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Cancel');
  cancel.addEventListener('click', () => {
    state.entryEdit = null;
    state.entryForm = null;
    renderEntries(state, view, ctx);
  });
  const form = h('form', { class: 'stack rec-form rec-entryform', novalidate: true },
    h('div', { class: 'cluster rec-fields' }, ...fields), errorBox,
    h('div', { class: 'cluster' }, save, cancel));
  form.addEventListener('submit', async (ev) => {
    if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
    errorBox.replaceChildren();
    const check = validateEntry(p, f);
    if (!check.ok) {
      errorBox.appendChild(h('p', { class: 'form-error' }, check.errors.join(' ')));
      return;
    }
    const failed = await answer(state, view, ctx, p, 'confirm', entryPayload(p, f), true);
    if (failed) errorBox.appendChild(h('p', { class: 'form-error' }, failed));
  });
  return form;
}

/* Confirm or dismiss one entry. Returns '' on success, else what went wrong
 * (shown inline when `quiet`, as a toast otherwise). */
async function answer(state, view, ctx, p, verb, body, quiet) {
  if (state.busyEntry) return '';
  state.busyEntry = p.id;
  try {
    const out = await call(ctx, '/api/records/proposals/' + p.id + '/' + verb,
      { method: 'POST', body: body || {} });
    if (!alive) return '';
    state.busyEntry = '';
    state.entryEdit = null;
    state.entryForm = null;
    ui.toast(verb === 'confirm' ? confirmedLine(p, out && out.created)
      : 'Left off your list', 'pass');
    await refreshAll(state, ctx, view);
    return '';
  } catch (err) {
    if (!alive) return '';
    state.busyEntry = '';
    const text = degradeMessage(err);
    if (!quiet) {
      ui.toast(text, 'fail');
      renderEntries(state, view, ctx);
    }
    return text;
  }
}

async function answerMany(state, view, ctx, entries) {
  state.busyEntry = 'all';
  renderEntries(state, view, ctx);
  let added = 0;
  let failed = 0;
  for (const p of entries) {
    if (!alive) return;
    try {
      await call(ctx, '/api/records/proposals/' + p.id + '/confirm', { method: 'POST', body: {} });
      added += 1;
    } catch { failed += 1; }
  }
  state.busyEntry = '';
  ui.toast('Added ' + added + (added === 1 ? ' entry' : ' entries') + ' to your list'
    + (failed ? '; ' + failed + ' could not be added and are still here' : ''),
  failed ? 'hold' : 'pass');
  await refreshAll(state, ctx, view);
}

/* ------------------------------------------------ text beside the original */
async function openViewer(state, view, ctx, d) {
  state.viewer = { docId: d.id, text: '', pages: [], page: 1, hasPreview: false,
    loading: true, note: '' };
  renderDocs(state, view, ctx);
  try {
    const got = await call(ctx, '/api/records/documents/' + d.id + '/text');
    if (!alive || !state.viewer || state.viewer.docId !== d.id) return;
    Object.assign(state.viewer, { loading: false, text: got.text || '',
      pages: got.pages || [], hasPreview: Boolean(got.has_preview) });
  } catch (err) {
    if (!alive || !state.viewer) return;
    Object.assign(state.viewer, { loading: false, note: degradeMessage(err) });
  }
  renderDocs(state, view, ctx);
}

function closeViewer(state, view, ctx) {
  state.viewer = null;
  renderDocs(state, view, ctx);
}

function viewerPanel(state, view, ctx, d) {
  const v = state.viewer;
  if (v.loading) {
    return h('div', { class: 'panel rec-viewer', role: 'status' }, 'Opening the text\u2026');
  }
  if (v.note) return h('div', { class: 'panel rec-viewer', role: 'alert' }, v.note);
  const page = pageText(v.text, v.pages, v.page);
  const turn = (to) => { v.page = to; renderDocs(state, view, ctx); };
  const pager = page.count > 1 ? h('div', { class: 'cluster rec-pager' },
    (() => {
      const b = h('button', { class: 'btn', type: 'button' }, 'Previous page');
      if (v.page <= 1) b.disabled = true;
      b.addEventListener('click', () => turn(v.page - 1));
      return b;
    })(),
    h('span', { class: 'muted', role: 'status' }, 'Page ' + v.page + ' of ' + page.count),
    (() => {
      const b = h('button', { class: 'btn', type: 'button' }, 'Next page');
      if (v.page >= page.count) b.disabled = true;
      b.addEventListener('click', () => turn(v.page + 1));
      return b;
    })()) : null;
  const original = v.hasPreview
    ? h('img', { class: 'rec-original', alt: 'Page ' + v.page + ' of ' + (d.filename || 'the document')
        + ' as you uploaded it',
      src: '/api/records/documents/' + d.id + '/preview?page=' + v.page })
    : h('p', { class: 'muted' }, 'This kind of file cannot be shown here. Download it to '
      + 'compare it with the text.');
  return h('div', { class: 'panel stack rec-viewer', 'aria-label': 'Text of ' + (d.filename || 'the document') },
    pager,
    h('div', { class: 'rec-sidebyside' },
      h('div', { class: 'stack rec-side' },
        h('h3', null, 'What BALM read'),
        h('pre', { class: 'rec-text', tabindex: '0' }, page.text || ''),
        h('p', { class: 'muted' }, pageCaption(page.method))),
      h('div', { class: 'stack rec-side' },
        h('h3', null, 'The original'), original)));
}

/* -------------------------------------------- search inside documents */
async function runSearch(state, view, ctx, raw) {
  const q = String(raw || '').trim();
  if (q.length < 2) {
    state.search = { q, result: null, busy: false,
      note: q ? 'Type at least two letters to search.' : '' };
    renderSearch(state, view, ctx);
    return;
  }
  state.search = { q, result: null, busy: true, note: '' };
  renderSearch(state, view, ctx);
  try {
    const result = await call(ctx, '/api/records/search?q=' + encodeURIComponent(q));
    if (!alive) return;
    state.search = { q, result, busy: false, note: '' };
  } catch (err) {
    if (!alive) return;
    state.search = { q, result: null, busy: false, note: degradeMessage(err) };
  }
  renderSearch(state, view, ctx);
}

function renderSearch(state, view, ctx) {
  const s = state.search;
  if (s.busy) { view.searchBox.replaceChildren(h('p', { class: 'muted' }, 'Searching\u2026')); return; }
  if (s.note) { view.searchBox.replaceChildren(h('p', { class: 'muted' }, s.note)); return; }
  if (!s.result) { view.searchBox.replaceChildren(); return; }
  const hits = (s.result.hits || []).map((hit) => {
    const doc = state.documents.find((d) => d.id === hit.document_id);
    const open = h('button', { class: 'btn', type: 'button' }, 'View the text');
    open.addEventListener('click', () => {
      if (doc) openViewer(state, view, ctx, doc);
    });
    return h('div', { class: 'panel stack rec-hit' },
      h('div', { class: 'cluster' },
        h('strong', { class: 'rec-docname' }, hit.filename || 'Document'),
        hit.label ? h('span', { class: 'muted' }, hit.label) : null,
        h('span', { class: 'chip' }, hit.count + (hit.count === 1 ? ' place' : ' places'))),
      ...(hit.snippets || []).map((sn) => h('p', { class: 'cite rec-snippet' },
        h('span', null, (sn.before ? '\u2026' + sn.before + ' ' : ''),
          h('mark', null, sn.match), (sn.after ? ' ' + sn.after + '\u2026' : '')))),
      doc ? h('div', { class: 'cluster' }, open) : null);
  });
  const clear = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Clear search');
  clear.addEventListener('click', () => {
    view.searchInput.value = '';
    state.search = { q: '', result: null, busy: false, note: '' };
    renderSearch(state, view, ctx);
  });
  view.searchBox.replaceChildren(
    h('p', { class: 'rec-searchline' }, searchLine(s.result, s.q)), ...hits,
    h('div', { class: 'cluster' }, clear));
}

/* Ask Labs how each requested lab-reading turned out (once per job). A
 * missing or unreachable job just leaves the neutral "sent to Labs" line. */
function lookUpOcrJobs(state, view, ctx) {
  const wanted = state.documents.filter((d) => d.ocr_job_id
    && d.ocr_status && d.ocr_status !== 'none'
    && !(d.ocr_job_id in state.ocrJobs));
  if (!wanted.length) return;
  for (const d of wanted) state.ocrJobs[d.ocr_job_id] = null;
  Promise.all(wanted.map(async (d) => {
    try {
      const job = await call(ctx, '/api/labs/jobs/' + d.ocr_job_id);
      if (job && (job.status === 'done' || job.status === 'failed')) {
        state.ocrJobs[d.ocr_job_id] = job;
        return true;
      }
      delete state.ocrJobs[d.ocr_job_id]; // still running: ask again later
    } catch { /* neutral line stays */ }
    return false;
  })).then((hits) => {
    if (alive && hits.some(Boolean)) renderDocs(state, view, ctx);
  });
}

function renderNotes(state, view) {
  view.uploadNoteBox.textContent = state.uploadNote || '';
}
