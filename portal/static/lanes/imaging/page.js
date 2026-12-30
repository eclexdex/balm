// BALM Imaging Review page (CONTRACT §7/§8). Vanilla ESM, no CDN, CSP-safe:
// DOM built with the kit h() (textContent only), no inline handlers/styles.
// Viewer ported from reference/spine-shell/imaging-viewer.js with the known
// defects fixed (see viewer-core.js): F1 cache keys, F2 keyboard gating,
// F3 PS3.3 window bound, F4 cine gate, F5 real MONOCHROME1, F6 no refetch
// on W/L drag.
import { api, upload as kitUpload, h, el, ui } from '../../kit/balm.js';
import {
  normalizeStudies, canCine, clampFps, keyAction, allowedAction, dragWL,
  presetsFor, syncIndex, decodeFrameBytes, pairSeries, windowForKind,
  zoomAt, screenToImage,
  modalityName, bodyPartName, studyTitle, seriesName, imagesLabel,
  plainError, jobErrorText, uploadSummary, uploadBatches, mergeIngestResults,
  basisText, basisDetail, coverageText, historyText, seriesReadLines, findingWhere, readStageText,
  quoteNotFoundText,
} from './viewer-core.js';
import { Pane } from './pane.js';
import {
  isThreaded, ABSENT_NOTE, RECORD_NOTE, VARIED_NOTE, abnormalText, featureLine, sideLines, directionWordsText,
  recordMissingText, locationNotices, howSoonText, readGroups, notLookedAt, threadCoverageText, costText,
  threadStageText, threadReadyText, agreement, verdictNote, ownWordsNote, measuredView, MEASURED_TITLE,
} from './thread-read.js';

const FRAME_POLL_MS = 400;

function appendAll(node, ...kids) {
  for (const k of kids) if (k != null) node.appendChild(k);
  return node;
}


/* ---------------------------------------------------------------- source */
class HttpError extends Error {
  constructor(status, code) { super(`http_${status}`); this.status = status; this.code = code || ''; }
}

function makeApiSource(ctx) {
  const stats = { frames: 0, errors: 0 };
  return {
    kind: 'bridge', stats,
    async studies() {
      const data = await ctx.api('/api/imaging/studies');
      const list = (data && data.studies) || [];
      const norm = normalizeStudies(list);
      // the studies whose "Download (name removed)" gets the warning beside it
      const warn = new Set((Array.isArray(list) ? list : []).filter(picturesMayShowNames).map((s) => String(s.id)));
      for (const st of norm.studies) st.namesMayShow = warn.has(st.id);
      return norm;
    },
    async study(id) { return ctx.api(`/api/imaging/studies/${encodeURIComponent(id)}`); },
    async frame(seriesId, instanceId, frame) {
      stats.frames++;
      let res;
      try {
        res = await fetch(`/api/imaging/frame/${encodeURIComponent(instanceId)}?frame=${frame}`,
          { credentials: 'same-origin', headers: { Accept: 'image/png' } });
      } catch (e) {
        stats.errors++;
        throw new HttpError(0, 'network');
      }
      if (!res.ok) {
        stats.errors++;
        let code = '';
        try { const b = await res.json(); code = b?.error?.code || ''; } catch { /* binary */ }
        throw new HttpError(res.status, code);
      }
      const headers = {
        'x-rescale-slope': res.headers.get('x-rescale-slope'),
        'x-rescale-intercept': res.headers.get('x-rescale-intercept'),
        'x-photometric': res.headers.get('x-photometric'),
      };
      const bytes = new Uint8Array(await res.arrayBuffer());
      return decodeFrameBytes(bytes, headers);
    },
  };
}

/* ---------------------------------------------------------------- helpers */
function errorText(status, code, message) {
  return plainError(status, code, message);
}
const errOf = (e) => errorText(e && e.status, e && e.code, e && e.message);

const WHEN = (iso) => ui.fmtDate(iso);

function pollJob(ctx, jobId, cb) {
  let stop = false;
  const timers = [];
  const tick = async () => {
    if (stop) return;
    try {
      const job = await ctx.api(`/api/imaging/jobs/${encodeURIComponent(jobId)}`);
      cb(job);
      if (job.status === 'done' || job.status === 'failed') return;
    } catch (e) { cb({ status: 'failed', error: '', lost: true, text: errOf(e) }); return; }
    timers.push(setTimeout(tick, FRAME_POLL_MS));
  };
  tick();
  return () => { stop = true; timers.forEach(clearTimeout); };
}

/* ---------------------------------------------------------------- AI draft groups */
// ERRATA E18 follow-up. On a real 13-series study the two reads agreed on 4 of
// 41 findings, and the other 37 were mostly things that are not there. Agreement
// between the reads is the useful signal, so the page leads with the findings
// both reads reported and keeps every other finding in one closed section,
// grouped by which read reported it. A draft whose findings carry no basis
// (stored before E18) is not grouped: it shows as it always did.
const KNOWN_BASIS = ['both', 'history_only', 'pictures_only', 'not_compared'];
const UNCONFIRMED_GROUPS = [
  ['history_only', basisText('history_only')],
  ['pictures_only', basisText('pictures_only')],
  ['not_compared', 'From a series that was read once, with no second read to compare with'],
  ['unrecorded', 'Which read these came from was not recorded'],
];
export const UNCONFIRMED_NOTE = 'These findings are less reliable: the AI often reports things that are not there, '
  + 'and nothing here is a diagnosis.';

export function groupFindings(draft) {
  const all = (draft && Array.isArray(draft.findings) ? draft.findings : []).filter((f) => f && typeof f === 'object');
  const by = { both: [], history_only: [], pictures_only: [], not_compared: [], unrecorded: [] };
  for (const f of all) by[KNOWN_BASIS.includes(f.basis) ? f.basis : 'unrecorded'].push(f);
  // `compared` is false when no series got its second read (no consent, or it
  // failed): nothing could agree then, and "the two reads did not agree" would be untrue.
  const compared = by.both.length + by.history_only.length + by.pictures_only.length > 0
    || Number(draft?.coverage?.series_compared) > 0;
  return {
    ...by, all, compared,
    grouped: all.length > by.unrecorded.length,
    unconfirmed: all.length - by.both.length,
    sections: UNCONFIRMED_GROUPS.filter(([key]) => by[key].length)
      .map(([key, title]) => ({ key, title, findings: by[key] })),
  };
}

/** The line under the button when a read has finished. A draft whose findings
 *  carry a basis is shown grouped, so the line counts it the same way: the
 *  findings both reads reported, then the rest ("4 findings seen in both reads,
 *  37 not confirmed"). It used to say "41 findings to review below", which read
 *  as 41 things to act on. A draft without a basis (stored before E18, or with
 *  no findings), and a read whose draft is not on the page, keep the old line;
 *  `count` is the number the job reported. */
export function draftReadyText(draft, count) {
  const g = groupFindings(draft);
  const some = (n) => `${n} finding${n === 1 ? '' : 's'}`;
  if (g.grouped) {
    if (!g.compared) return `The draft is ready: ${some(g.unconfirmed)} not confirmed by a second read.`;
    const agreed = g.both.length ? `${some(g.both.length)} seen in both reads` : 'no findings seen in both reads';
    return `The draft is ready: ${agreed}${g.unconfirmed ? `, ${g.unconfirmed} not confirmed` : ''}.`;
  }
  return Number.isFinite(count) ? `The draft is ready: ${some(count)} to review below.` : 'The draft is ready to review below.';
}

/* ---------------------------------------------------------------- download (name removed) */
// The download strips the fields of each file that name the person. It never
// changes a picture: a name, a date or an ID written into the picture itself
// (usual on ultrasound and saved screens) is still there, and BALM does not
// try to remove it. The page says so wherever the download is offered: once
// above the cards, on the link itself, and prominently beside the button of a
// study where it is likely. The server marks those studies
// (`pictures_may_show_identifiers`: ultrasound and similar kinds, colour
// pictures, or a file whose header says text is burned in). Ultrasound is also
// recognised here, so that warning never depends on the field arriving.
export const EXPORT_LABEL = 'Download (name removed)';
export const EXPORT_NOTE = '“Download (name removed)” takes your name, ID and hospital out of the data of each file. '
  + 'They may still be visible inside the pictures themselves, especially ultrasound. '
  + 'Look through the pictures before you share a download.';
export const EXPORT_TITLE = 'A zip of this study with your name, ID and hospital removed from the data of each file. '
  + 'They may still be visible inside the pictures: look before you share it.';
export const EXPORT_WARNING_HEAD = 'Look before you share';
export const EXPORT_WARNING = 'The pictures of this study are likely to have a name, a date or an ID written into the picture itself. '
  + '“Download (name removed)” cannot take that out. Open the study and look through the pictures before you share the download.';

export function picturesMayShowNames(study) {
  if (!study || typeof study !== 'object') return false;
  if (study.pictures_may_show_identifiers === true) return true;
  return (Array.isArray(study.modalities) ? study.modalities : [])
    .some((m) => String(m).trim().toUpperCase() === 'US');
}

/* ---------------------------------------------------------------- page */
export function mount(root, ctx) {
  const S = {
    ctx, source: makeApiSource(ctx), studies: [], view: 'list', study: null,
    series: null, panes: {}, compare: null, timers: [], pollStops: [], playing: false,
    fps: 12, sync: true, dragMode: 'wl',
  };
  const apiGet = ctx.api || api;
  // Redraw on size changes (window resize, phone rotation): a canvas keeps its
  // old pixel grid otherwise and the browser stretches the anatomy to fit.
  const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(() => redrawAll()) : null;

  /* ---- scaffolding */
  const rootEl = el.clear(root);
  rootEl.classList.add('lane-imaging');
  // lane stylesheet (the shell only loads the page module; CSP allows self links)
  if (typeof document !== 'undefined' && !document.getElementById('im-page-css')) {
    (document.head || document.documentElement)?.append?.(
      h('link', { rel: 'stylesheet', id: 'im-page-css', href: '/static/lanes/imaging/page.css' }));
  }
  const header = h('div', { class: 'page-head' },
    h('h1', null, 'Imaging Review'),
    h('p', { class: 'sub' },
      'Keep your X-rays, CT, MRI and ultrasound scans here, and look through them yourself.'));
  // No `accept` filter on purpose: the image files on a hospital disc usually
  // have no file ending at all, and a filter would hide them in the picker.
  const uploadBar = h('div', { class: 'im-upload' },
    h('div', { class: 'cluster' },
      h('button', { class: 'btn btn-primary', id: 'im-upload-btn', type: 'button' }, 'Upload scans'),
      h('input', { type: 'file', id: 'im-file', multiple: true, class: 'visually-hidden',
        'aria-label': 'Choose scan files or a zip of the disc folder' })),
    h('p', { class: 'muted im-help' },
      'Scans from a hospital or imaging centre come as DICOM files, usually on a disc or as a download. '
      + 'Choose all the files in the disc’s image folder (they often have no file ending), or one .zip of that folder. '
      + 'Written reports and letters belong in Records.'));
  const statusBar = h('p', { class: 'muted', id: 'im-status', role: 'status' }, 'Loading your scans…');
  const uploadBox = h('div', { id: 'im-upload-result', class: 'stack', 'aria-live': 'polite' });
  const body = h('div', { id: 'im-body' });
  appendAll(rootEl, header, uploadBar, uploadBox, statusBar, body);

  const status = (t) => { const n = rootEl.querySelector('#im-status'); if (n) n.textContent = t; };

  /* ---- list view */
  function renderList() {
    S.view = 'list';
    stopCine();
    el.clear(body);
    uploadBar.hidden = false; statusBar.hidden = false;
    if (!S.studies.length) {
      appendAll(body, ui.emptyState('No scans here yet',
        'Use “Upload scans” above to add the files from your imaging disc or download. '
        + 'Each scan then appears here with its date, and you can open it to look through the pictures.'));
      return;
    }
    const grid = h('div', { class: 'grid' });
    // what "Download (name removed)" cannot do, said once for every card below
    const exportNote = h('p', { class: 'muted im-help', id: 'im-export-note' }, EXPORT_NOTE);
    for (const st of S.studies) {
      const card = h('div', { class: 'card', 'data-study': st.id });
      const warnId = `im-export-warn-${st.id}`;
      const head = h('div', { class: 'card-head' },
        h('h2', null, st.label),
        st.pendingDrafts ? ui.badge(`${st.pendingDrafts} draft${st.pendingDrafts === 1 ? '' : 's'} to review`, 'hold') : null);
      const kinds = st.modalities.map(modalityName);
      const row = (label, value) => h('div', { class: 'row' },
        h('span', { class: 'muted' }, label), h('span', { class: 'im-val' }, value));
      const rows = h('div', { class: 'card-body stack' },
        row('Date', st.date ? WHEN(st.date) : 'Not recorded'),
        row('Type', [...new Set(kinds)].join(', ') || 'Not recorded'),
        st.bodyPart ? row('Body part', bodyPartName(st.bodyPart)) : null,
        st.desc ? row('Named', st.desc) : null,
        row('Pictures', `${imagesLabel(st.frameCount)} in ${st.seriesCount} series`),
        h('div', { class: 'cluster' },
          h('button', { class: 'btn btn-primary', type: 'button' }, 'Open'),
          h('a', { class: 'btn btn-quiet', href: `/api/imaging/studies/${st.id}/export`, title: EXPORT_TITLE,
            'aria-describedby': st.namesMayShow ? `${warnId} im-export-note` : 'im-export-note' }, EXPORT_LABEL),
          h('button', { class: 'btn btn-danger', type: 'button' }, 'Delete')),
        // a study whose pictures are likely to show a name: the warning sits beside the button
        st.namesMayShow ? h('div', { class: 'callout honest im-export-warn', role: 'note', id: warnId },
          h('p', null, ui.badge(EXPORT_WARNING_HEAD, 'hold')),
          h('p', null, EXPORT_WARNING)) : null);
      const openBtn = rows.querySelectorAll('button')[0];
      const delBtn = rows.querySelectorAll('button')[1];
      openBtn.setAttribute('aria-label', `Open ${st.label}${st.date ? `, ${WHEN(st.date)}` : ''}`);
      delBtn.setAttribute('aria-label', `Delete ${st.label}${st.date ? `, ${WHEN(st.date)}` : ''}`);
      openBtn.addEventListener('click', () => openStudy(st.id));
      delBtn.addEventListener('click', async () => {
        if (!await ui.confirmDialog({ title: `Delete this ${st.label}?`,
          body: 'The pictures, your notes and any AI drafts for this study are removed for good. Your other studies are not touched.',
          confirmText: 'Delete', danger: true })) return;
        try {
          await apiGet(`/api/imaging/studies/${st.id}`, { method: 'DELETE' });
          ui.toast('Study deleted', 'pass');
          await refresh();
        } catch (e) { ui.toast(errOf(e), 'fail'); }
      });
      appendAll(card, head, rows);
      appendAll(grid, card);
    }
    appendAll(body, h('div', { class: 'stack' }, exportNote, grid));
  }

  /* ---- viewer view */
  function renderViewer() {
    el.clear(body);
    const back = h('button', { class: 'btn btn-quiet', id: 'im-back', type: 'button' }, '← All studies');
    back.addEventListener('click', refresh);
    const st = S.study;
    const facts = [
      st.date ? WHEN(st.date) : 'Date not recorded',
      st.desc || null,
      `${imagesLabel(st.frameCount || st.series.reduce((a, x) => a + x.frames, 0))} in ${st.series.length} series`,
    ].filter(Boolean);
    const info = h('div', { class: 'im-study-head' },
      h('h2', { id: 'im-study-title' }, st.label),
      h('p', { class: 'muted', id: 'im-study-facts' }, facts.join(' · ')));
    const tabs = h('div', { class: 'tabs', role: 'tablist' },
      h('button', { class: 'tab', id: 'im-tab-view', type: 'button', role: 'tab' }, 'Look'),
      h('button', { class: 'tab', id: 'im-tab-compare', type: 'button', role: 'tab' }, 'Compare'),
      h('button', { class: 'tab', id: 'im-tab-ai', type: 'button', role: 'tab' }, 'AI draft and notes'));
    // Uploading belongs to the list; inside a study the space goes to the pictures.
    uploadBar.hidden = true; statusBar.hidden = true;
    const viewerSec = h('section', { id: 'im-sec-view', class: 'stack' });
    const compareSec = h('section', { id: 'im-sec-compare', class: 'stack', hidden: true });
    const aiSec = h('section', { id: 'im-sec-ai', class: 'stack', hidden: true });
    appendAll(body, back, info, tabs, viewerSec, compareSec, aiSec);
    renderViewerTab(viewerSec);
    renderCompareTab(compareSec);
    renderAiTab(aiSec);
    const setTab = (name) => {
      stopCine();
      for (const [id, sec] of [['view', viewerSec], ['compare', compareSec], ['ai', aiSec]]) {
        sec.hidden = id !== name;
        const b = tabs.querySelector(`#im-tab-${id === 'view' ? 'view' : id}`);
        if (b) b.setAttribute('aria-selected', String(id === name));
      }
      if (name === 'compare') S.compareStart?.();   // first open: pair the two scans
      redrawAll();
    };
    S.setTab = setTab;
    for (const [id, name] of [['view', 'view'], ['compare', 'compare'], ['ai', 'ai']]) {
      tabs.querySelector(`#im-tab-${id}`).addEventListener('click', () => setTab(name));
    }
    setTab('view');
  }

  function canvasPane(id, label) {
    const cap = h('span', { class: 'mono', id: `im-${id}-cap` }, label);
    const wlOut = h('span', { class: 'mono muted', id: `im-${id}-wl` });
    const canvas = h('canvas', { id: `im-${id}-canvas`, class: 'im-canvas', tabindex: '0', role: 'img',
      'aria-label': `${label}: no image loaded` });
    const foot = h('span', { class: 'mono muted', id: `im-${id}-foot` });
    const fig = h('figure', { class: 'im-pane' },
      h('figcaption', { class: 'im-cap' }, cap, wlOut), canvas,
      h('div', { class: 'im-pane-foot' }, foot));
    const seen = { colour: null };          // the kind of picture this pane showed last
    const pane = new Pane({ canvas, source: S.source,
      onChange: (p) => { keepWindowForKind(p, seen, id); paneChrome(p, id); } });
    try { ro?.observe(canvas); } catch { /* stub canvas */ }
    return { pane, fig, canvas, cap, wlOut, foot };
  }

  // A series can hold grey and colour pictures together (ultrasound stills
  // beside colour Doppler), and a pane keeps one window per series. When the
  // kind of picture under the pane changes — or a series opens on a colour
  // picture — the window is set for that kind (windowForKind) and the contrast
  // choices are refilled. Within one kind the person's own contrast is kept.
  function keepWindowForKind(p, seen, id) {
    if (!p.frame) { seen.colour = null; return; }           // a series was just (re)opened
    const colour = !!p.frame.color;
    if (seen.colour === colour) return;
    const first = seen.colour === null;
    seen.colour = colour;
    const wl = windowForKind(p.frame, p.series);
    if (wl && !(p.wl && p.wl.center === wl.center && p.wl.width === wl.width)) {
      p.wl = wl;
      p.draw();
    }
    if (id === 'a' && !first) fillPresets();                // pickSeries fills them on open
  }

  function paneChrome(p, id) {
    const out = rootEl.querySelector(`#im-${id}-wl`);
    if (out) {
      out.textContent = p.wl ? `Contrast ${Math.round(p.wl.width)} · Brightness ${Math.round(p.wl.center)}` : '';
      out.setAttribute('title', 'Radiologists call these window width and window level');
    }
    const foot = rootEl.querySelector(`#im-${id}-foot`);
    if (foot) {
      foot.textContent = p.error ? errorText(p.error.status, p.error.code)
        : p.loading ? 'Loading…'
        : p.frame ? `Image ${p.index + 1} of ${p.frames()}` : '';
    }
    const c = rootEl.querySelector(`#im-${id}-canvas`);
    if (c && p.frame) {
      c.setAttribute('aria-label',
        `${modalityName(p.series?.modality)}, ${seriesName(p.series)}, image ${p.index + 1} of ${p.frames()}`);
    }
    if (id === 'a') {
      const slider = rootEl.querySelector('#im-frame');
      if (slider) {
        slider.setAttribute('max', String(Math.max(0, p.frames() - 1)));
        slider.setAttribute('value', String(p.index));
      }
      const play = rootEl.querySelector('#im-play');
      if (play) {
        play.disabled = !canCine(p.series);
        play.setAttribute('aria-pressed', String(S.playing));
        play.textContent = S.playing ? 'Pause' : 'Play';
      }
      // One picture: there is nothing to step through or play, so the whole
      // row (previous / next / slider / play / speed) is hidden, not greyed.
      const nav = rootEl.querySelector('#im-frame-nav');
      if (nav) nav.hidden = !canCine(p.series);
    }
  }

  function renderViewerTab(sec) {
    const pickers = h('div', { class: 'cluster', id: 'im-series-row' },
      h('label', { class: 'field' }, h('span', null, 'Series (a set of pictures taken together)'),
        h('select', { id: 'im-series' })));
    const single = canvasPane('a', 'Image');
    const slider = h('input', { type: 'range', id: 'im-frame', min: '0', max: '0', value: '0',
      step: '1', 'aria-label': 'Picture within this series' });
    const fpsSel = h('select', { id: 'im-fps', 'aria-label': 'Playback speed' },
      [6, 8, 10, 12, 15, 20, 25, 30].map(f => h('option', { value: String(f) }, `${f} pictures a second`)));
    const presetSel = h('select', { id: 'im-preset', 'aria-label': 'Contrast preset' });
    const controls = h('div', { class: 'im-controls stack' },
      h('div', { class: 'cluster', id: 'im-frame-nav', hidden: true },
        h('button', { class: 'btn btn-quiet', id: 'im-prev', type: 'button' }, '‹ Previous'),
        slider,
        h('button', { class: 'btn btn-quiet', id: 'im-next', type: 'button' }, 'Next ›'),
        h('button', { class: 'btn btn-quiet', id: 'im-play', type: 'button', disabled: true }, 'Play'),
        h('label', { class: 'field im-speed' }, h('span', null, 'Speed'), fpsSel)),
      h('div', { class: 'cluster' },
        h('label', { class: 'field' }, h('span', null, 'Contrast'), presetSel),
        h('button', { class: 'btn btn-quiet', id: 'im-reset', type: 'button' }, 'Reset contrast'),
        h('button', { class: 'btn btn-quiet', id: 'im-invert', type: 'button', 'aria-pressed': 'false' }, 'Invert black and white')),
      h('div', { class: 'cluster' },
        h('button', { class: 'btn btn-quiet', id: 'im-zin', type: 'button', 'aria-label': 'Zoom in' }, 'Zoom +'),
        h('button', { class: 'btn btn-quiet', id: 'im-zout', type: 'button', 'aria-label': 'Zoom out' }, 'Zoom −'),
        h('button', { class: 'btn btn-quiet', id: 'im-fit', type: 'button' }, 'Fit to frame'),
        h('button', { class: 'btn btn-quiet', id: 'im-dragmode', type: 'button' }, 'Dragging changes contrast'),
        h('button', { class: 'btn btn-quiet', id: 'im-measure', type: 'button', 'aria-pressed': 'false' }, 'Measure a distance'),
        h('button', { class: 'btn btn-quiet', id: 'im-clear-measure', type: 'button' }, 'Clear measurements')));
    const keys = h('details', { class: 'im-keys' },
      h('summary', null, 'Tips and keyboard shortcuts'),
      h('p', { class: 'muted' },
        'Drag on the picture to change brightness and contrast. Pinch with two fingers, or use Zoom + and Zoom −, to look closer; double-click to fit again.'),
      h('p', { class: 'muted' },
        'With the picture selected: ← → previous and next picture · Page Up / Page Down ten pictures · Space play or pause · '
        + '↑ ↓ brightness · [ ] contrast · + − zoom · 0 fit · Shift + arrows move · R reset · I invert · M measure.'));
    appendAll(sec, pickers, single.fig, controls, keys);
    S.pane = single.pane;
    wirePaneInput(single, 'a');
    wireViewerControls(single, slider, presetSel, fpsSel);
    fillSeriesPicker();
  }

  function fillSeriesPicker() {
    const sel = rootEl.querySelector('#im-series');
    if (!sel || !S.study) return;
    el.clear(sel);
    for (const se of S.study.series) {
      const o = h('option', { value: se.id },
        `${seriesName(se, S.study.series.indexOf(se))} · ${imagesLabel(se.frames)}`);
      appendAll(sel, o);
    }
    sel.addEventListener('change', () => pickSeries(sel.value));
    // One series: nothing to choose, so the picker is not shown.
    const row = rootEl.querySelector('#im-series-row');
    if (row) row.hidden = S.study.series.length < 2;
  }

  async function pickSeries(id) {
    stopCine();
    const se = S.study.series.find(s => s.id === id) || S.study.series[0];
    if (!se) return;
    S.series = se;
    const cap = rootEl.querySelector('#im-a-cap');
    if (cap) cap.textContent = `${modalityName(se.modality)} · ${seriesName(se, S.study.series.indexOf(se))}`;
    const sel = rootEl.querySelector('#im-series');
    if (sel && sel.value !== se.id) sel.value = se.id;
    const fpsSel = rootEl.querySelector('#im-fps');
    if (fpsSel) fpsSel.value = String(clampFps(se.fps));
    await S.pane.setSeries(se);
    fillPresets();
  }

  function fillPresets() {
    const sel = rootEl.querySelector('#im-preset');
    if (!sel) return;
    const list = presetsFor(S.pane.series, S.pane.frame);
    el.clear(sel);
    for (const p of list) appendAll(sel, h('option', { value: p.id }, p.label));
    S.presets = list;
  }

  function wireViewerControls(single, slider, presetSel, fpsSel) {
    slider.addEventListener('input', (e) => S.pane.load(Number(e.target.value)));
    rootEl.querySelector('#im-prev').addEventListener('click', () => S.pane.load(S.pane.index - 1));
    rootEl.querySelector('#im-next').addEventListener('click', () => S.pane.load(S.pane.index + 1));
    rootEl.querySelector('#im-play').addEventListener('click', () => (S.playing ? stopCine() : startCine()));
    fpsSel.addEventListener('change', () => { S.fps = clampFps(fpsSel.value); });
    presetSel.addEventListener('change', () => {
      const p = S.presets?.find(x => x.id === presetSel.value);
      if (p) S.pane.resetWL(p);
    });
    rootEl.querySelector('#im-reset').addEventListener('click', () => S.pane.resetWL(S.presets?.[0]));
    const invBtn = rootEl.querySelector('#im-invert');
    invBtn.addEventListener('click', () => {
      S.pane.invert = !S.pane.invert; S.pane.draw(); paneChrome(S.pane, 'a');
      invBtn.setAttribute('aria-pressed', String(S.pane.invert));
    });
    const mBtn = rootEl.querySelector('#im-measure');
    mBtn.addEventListener('click', () => {
      S.pane.measureTool = !S.pane.measureTool;
      if (!S.pane.measureTool) S.pane.measureAnchor = null;
      mBtn.setAttribute('aria-pressed', String(S.pane.measureTool));
      mBtn.textContent = S.pane.measureTool ? 'Measuring: click two points' : 'Measure a distance';
      S.pane.draw();
    });
    rootEl.querySelector('#im-clear-measure').addEventListener('click', () => S.pane.clearMeasurements());
    const dragBtn = rootEl.querySelector('#im-dragmode');
    dragBtn.addEventListener('click', () => {
      S.dragMode = S.dragMode === 'wl' ? 'pan' : 'wl';
      dragBtn.textContent = S.dragMode === 'wl' ? 'Dragging changes contrast' : 'Dragging moves the picture';
    });
    const zoom = (f) => {
      const p = S.pane;
      if (!p.frame || !p.canvas) return;
      const v = { w: p.canvas.clientWidth, h: p.canvas.clientHeight };
      Object.assign(p, zoomAt(p, { w: p.frame.width, h: p.frame.height }, v,
        p.zoom * f, v.w / 2, v.h / 2));
      p.draw();
    };
    rootEl.querySelector('#im-zin').addEventListener('click', () => zoom(1.25));
    rootEl.querySelector('#im-zout').addEventListener('click', () => zoom(0.8));
    rootEl.querySelector('#im-fit').addEventListener('click', () => {
      S.pane.zoom = 1; S.pane.panX = 0; S.pane.panY = 0; S.pane.draw();
    });
  }

  /* ---- input on a pane canvas: drag W/L or pan, pinch zoom, measure clicks */
  function wirePaneInput(p, id) {
    const c = p.canvas;
    if (!c) return;
    const pointers = new Map();
    let drag = null, pinch = null;
    c.addEventListener('contextmenu', (e) => e.preventDefault());
    c.addEventListener('pointerdown', (e) => {
      c.focus?.({ preventScroll: true });
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), zoom: p.pane.zoom };
        drag = null;
        return;
      }
      const pan = S.dragMode === 'pan' || e.button === 1 || e.button === 2 || e.shiftKey;
      drag = { x: e.clientX, y: e.clientY, pan, wl: p.pane.wl ? { ...p.pane.wl } : null,
        panX: p.pane.panX, panY: p.pane.panY, moved: false };
      try { c.setPointerCapture(e.pointerId); } catch { /* synthetic */ }
      if (e.cancelable) e.preventDefault();
    });
    c.addEventListener('pointermove', (e) => {
      if (pointers.has(e.pointerId)) pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pinch && pointers.size >= 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        p.pane.zoom = Math.min(16, Math.max(0.25, pinch.zoom * d / Math.max(pinch.d, 1)));
        p.pane.draw();
        return;
      }
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 1) drag.moved = true;
      if (drag.pan) { p.pane.panX = drag.panX + dx; p.pane.panY = drag.panY + dy; p.pane.draw(); }
      else if (drag.wl) {
        p.pane.setWL(dragWL(drag.wl, dx, dy, p.pane.range?.() || 256), { interactive: true });
      }
    });
    const up = (e) => {
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = null;
      if (drag && !drag.moved && !drag.pan) {
        // tap/click: measure tool in image coordinates
        const t = p.pane.transform?.();
        if (t && p.pane.measureTool) {
          const r = c.getBoundingClientRect?.();
          if (r) {
            const [ix, iy] = screenToImage(t, e.clientX - r.left, e.clientY - r.top);
            const res = p.pane.measureClick(ix, iy);
            if (res === 'no-spacing') ui.toast('This scan does not record its real-world scale, so a distance in millimetres cannot be shown.', 'hold');
          }
        }
      }
      drag = null;
    };
    c.addEventListener('pointerup', up);
    c.addEventListener('pointercancel', up);
    c.addEventListener('dblclick', () => { p.pane.zoom = 1; p.pane.panX = 0; p.pane.panY = 0; p.pane.draw(); });
    c.addEventListener('wheel', (e) => {
      if (!p.pane.frame || !(e.ctrlKey || e.metaKey)) return;   // plain wheel scrolls the page
      if (e.cancelable) e.preventDefault();
      const r = c.getBoundingClientRect?.();
      const v = { w: c.clientWidth, h: c.clientHeight };
      const sx = r ? e.clientX - r.left : v.w / 2, sy = r ? e.clientY - r.top : v.h / 2;
      Object.assign(p.pane, zoomAt(p.pane, { w: p.pane.frame.width, h: p.pane.frame.height }, v,
        p.pane.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15), sx, sy));
      p.pane.draw();
    }, { passive: false });
    // F2: keyboard actions are gated on a loaded series (and an existing window)
    c.addEventListener('keydown', (e) => {
      const action = allowedAction(keyAction(e), p.pane);
      if (!action) return;
      if (e.cancelable) e.preventDefault();
      const step = Math.max(1, (p.pane.frame?.range.max - p.pane.frame?.range.min || 256) / 64);
      switch (action.type) {
        case 'frame': p.pane.load(p.pane.index + action.delta); break;
        case 'frameTo': p.pane.load(action.index === Infinity ? p.pane.frames() - 1 : action.index); break;
        case 'play': S.playing ? stopCine() : startCine(); break;
        case 'level': p.pane.setWL({ center: p.pane.wl.center + action.delta * step, width: p.pane.wl.width }, { interactive: true }); break;
        case 'width': p.pane.setWL({ center: p.pane.wl.center, width: p.pane.wl.width + action.delta * step * 2 }, { interactive: true }); break;
        case 'zoom': {
          const v = { w: c.clientWidth, h: c.clientHeight };
          Object.assign(p.pane, zoomAt(p.pane, { w: p.pane.frame.width, h: p.pane.frame.height }, v,
            p.pane.zoom * action.factor, v.w / 2, v.h / 2));
          p.pane.draw(); break;
        }
        case 'fit': p.pane.zoom = 1; p.pane.panX = 0; p.pane.panY = 0; p.pane.draw(); break;
        case 'pan': p.pane.panX += action.dx; p.pane.panY += action.dy; p.pane.draw(); break;
        case 'resetWL': p.pane.resetWL(S.presets?.[0]); break;
        case 'invert': p.pane.invert = !p.pane.invert; p.pane.draw(); break;
        case 'measure': {
          const b = rootEl.querySelector('#im-measure');
          if (b) b.click();
          break;
        }
      }
    });
  }

  /* ---- cine (F4: gated on a loaded series with > 1 frame) */
  function startCine() {
    if (!canCine(S.pane?.series)) return;
    S.playing = true;
    paneChrome(S.pane, 'a');
    let due = performance.now?.() ?? Date.now();
    const tick = async () => {
      if (!S.playing) return;
      const p = S.pane;
      const n = Math.max(1, p.frames());
      await p.load((p.index + 1) % n);
      p.prefetch((p.index + 1) % n);             // warm the next picture, do not show it
      if (!S.playing) return;
      const step = 1000 / clampFps(S.fps);
      const now = performance.now?.() ?? Date.now();
      due += step;
      if (now - due > step) due = now;
      S.timers.push(setTimeout(tick, Math.max(0, due - now)));
    };
    tick();
  }
  function stopCine() {
    S.playing = false;
    S.timers.forEach(clearTimeout);
    S.timers = [];
    if (S.pane) paneChrome(S.pane, 'a');
  }

  /* ---- compare tab (then/now, synced scroll) */
  function renderCompareTab(sec) {
    S.compareStart = null;
    const studies = S.studies.filter(s => s.id !== S.study.id);
    if (!studies.length) {
      appendAll(sec, ui.emptyState('Nothing to compare with yet',
        'Upload an earlier or later scan of the same body part, and the two can be shown side by side here.'));
      return;
    }
    const optionText = (s) => `${s.date ? WHEN(s.date) : 'No date'} · ${s.label}`;
    const thenSel = h('select', { id: 'im-cmp-then' });
    const nowSel = h('select', { id: 'im-cmp-now' });
    const pairSel = h('select', { id: 'im-cmp-pair' });
    for (const s of [...studies, S.study]) {
      appendAll(thenSel, h('option', { value: s.id }, optionText(s)));
      appendAll(nowSel, h('option', { value: s.id }, optionText(s)));
    }
    // Start with the open study on the right and the most similar other study
    // (same kind of scan first, then the oldest) on the left.
    const sameKind = studies.filter(s => s.modalities.some(m => S.study.modalities.includes(m)));
    const first = (sameKind.length ? sameKind : studies).slice(-1)[0];
    nowSel.value = S.study.id;
    thenSel.value = first.id;
    const syncBox = h('input', { type: 'checkbox', id: 'im-cmp-sync', checked: true });
    const b = canvasPane('b', 'Left');
    const c = canvasPane('c', 'Right');
    S.cmpPanes = { b: b.pane, c: c.pane };
    const cmpStatus = h('p', { class: 'muted', id: 'im-cmp-status', role: 'status' });
    appendAll(sec,
      h('p', { class: 'muted' }, 'Put two scans side by side, for example last year’s and this year’s. Scroll on either picture to move through both.'),
      h('div', { class: 'cluster im-cmp-pick' },
        h('label', { class: 'field' }, h('span', null, 'Left: the other scan'), thenSel),
        h('label', { class: 'field' }, h('span', null, 'Right: this scan'), nowSel),
        h('label', { class: 'field', id: 'im-cmp-pair-field' }, h('span', null, 'Series to compare'), pairSel)),
      h('div', { class: 'cluster' },
        h('label', { class: 'im-check' }, syncBox, h('span', null, 'Move through both together')),
        h('button', { class: 'btn btn-quiet', id: 'im-cmp-copy', type: 'button' }, 'Match the right picture’s contrast to the left'),
        h('button', { class: 'btn btn-quiet', id: 'im-cmp-reset', type: 'button' }, 'Reset contrast')),
      cmpStatus,
      h('div', { class: 'im-split' }, b.fig, c.fig));
    wirePaneInput(b, 'b');
    wirePaneInput(c, 'c');

    const loadCompare = async () => {
      if (thenSel.value === nowSel.value) {
        cmpStatus.textContent = 'Both sides show the same scan. Choose a different one on the left.';
        return;
      }
      cmpStatus.textContent = 'Finding the matching pictures…';
      let thenDetail, nowDetail;
      try {
        [thenDetail, nowDetail] = await Promise.all([
          S.source.study(thenSel.value), S.source.study(nowSel.value)]);
      } catch (e) { cmpStatus.textContent = errOf(e); return; }
      const thenStudy = normalizeStudies([thenDetail]).studies[0];
      const nowStudy = normalizeStudies([nowDetail]).studies[0];
      if (!thenStudy || !nowStudy) { cmpStatus.textContent = 'Could not open both scans. Try again.'; return; }
      const { pairs } = pairSeries(thenStudy, nowStudy);
      el.clear(pairSel);
      for (const p of pairs) {
        appendAll(pairSel, h('option', { value: pairs.indexOf(p) },
          `${seriesName(p.a, thenStudy.series.indexOf(p.a))} ↔ ${seriesName(p.b, nowStudy.series.indexOf(p.b))}`));
      }
      const pairField = rootEl.querySelector('#im-cmp-pair-field');
      if (pairField) pairField.hidden = pairs.length < 2;
      S.compare = { pairs, thenStudy, nowStudy };
      if (!pairs.length) {
        cmpStatus.textContent = `These two cannot be lined up: one is ${thenStudy.label} and the other is ${nowStudy.label}. `
          + 'Choose two scans of the same kind.';
        b.cap.textContent = 'Left'; c.cap.textContent = 'Right';
        await Promise.all([b.pane.setSeries(null), c.pane.setSeries(null)]);
        return;
      }
      await pickPair(0);
    };
    const pickPair = async (i) => {
      const pair = S.compare?.pairs[i];
      if (!pair) return;
      const { thenStudy, nowStudy } = S.compare;
      cmpStatus.textContent = syncBox.checked
        ? 'Scrolling one picture moves the other to the matching place.'
        : 'Each picture scrolls on its own.';
      b.cap.textContent = `${thenStudy.date ? WHEN(thenStudy.date) : 'Left'} · ${seriesName(pair.a, thenStudy.series.indexOf(pair.a))}`;
      c.cap.textContent = `${nowStudy.date ? WHEN(nowStudy.date) : 'Right'} · ${seriesName(pair.b, nowStudy.series.indexOf(pair.b))}`;
      await Promise.all([b.pane.setSeries(pair.a), c.pane.setSeries(pair.b)]);
    };
    pairSel.addEventListener('change', () => pickPair(Number(pairSel.value)));
    syncBox.addEventListener('change', () => pickPair(Number(pairSel.value) || 0));
    // The first time the tab is opened the two scans are paired straight away
    // (it used to show two empty black panes until a menu was changed).
    let started = false;
    S.compareStart = () => { if (!started) { started = true; loadCompare(); } };
    // Whichever picture is scrolled leads; the other follows to the matching place.
    const setBoth = (lead, i) => {
      const other = lead === b.pane ? c.pane : b.pane;
      const at = Math.min(Math.max(0, lead.frames() - 1), Math.max(0, i));
      const jobs = [lead.load(at)];
      if (syncBox.checked && other.series) {
        jobs.push(other.load(syncIndex(at, lead.frames(), other.frames())));
      }
      return Promise.all(jobs);
    };
    for (const side of [b, c]) {
      side.canvas.addEventListener('wheel', (e) => {
        if (e.ctrlKey || e.metaKey) return;
        if (side.pane.frames() < 2) return;        // one picture: let the page scroll
        if (e.cancelable) e.preventDefault();
        setBoth(side.pane, side.pane.index + (e.deltaY > 0 ? 1 : -1));
      }, { passive: false });
      side.canvas.addEventListener('keydown', (e) => {
        const a = allowedAction(keyAction(e), side.pane);
        if (a && (a.type === 'frame' || a.type === 'frameTo')) {
          if (e.cancelable) e.preventDefault();
          setBoth(side.pane, a.type === 'frame' ? side.pane.index + a.delta
            : (a.index === Infinity ? side.pane.frames() - 1 : a.index));
        }
      });
    }
    rootEl.querySelector('#im-cmp-copy').addEventListener('click', () => {
      if (b.pane.wl && c.pane.series) c.pane.setWL({ ...b.pane.wl });
    });
    rootEl.querySelector('#im-cmp-reset').addEventListener('click', () => {
      b.pane.resetWL(); c.pane.resetWL();
    });
    thenSel.addEventListener('change', loadCompare);
    nowSel.addEventListener('change', loadCompare);
  }

  /* ---- AI review / notes tab */
  function renderAiTab(sec) {
    const runBtn = h('button', { class: 'btn btn-primary', id: 'im-ai-run', type: 'button' }, 'Ask the AI for a draft');
    const aiStatus = h('p', { class: 'muted', id: 'im-ai-status', role: 'status' });
    const draftsEl = h('div', { class: 'stack', id: 'im-drafts' });
    const reportArea = h('textarea', { class: 'textarea', id: 'im-report', rows: '4',
      'aria-label': 'The radiologist’s report text', placeholder: 'Paste the radiologist’s report here…' });
    const concBtn = h('button', { class: 'btn', id: 'im-conc-run', type: 'button' }, 'Compare the report with the AI draft');
    const concStatus = h('p', { class: 'muted', id: 'im-conc-status', role: 'status' });
    const concOut = h('div', { class: 'stack', id: 'im-conc-out' });
    const noteArea = h('textarea', { class: 'textarea', id: 'im-note', rows: '2',
      'aria-label': 'New note', placeholder: 'For example: a question to ask at the next visit…' });
    const noteBtn = h('button', { class: 'btn', id: 'im-note-add', type: 'button' }, 'Save note');
    const notesEl = h('div', { class: 'stack', id: 'im-notes' });
    appendAll(sec,
      h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'AI draft')),
        h('div', { class: 'card-body stack' },
          h('p', { class: 'muted' },
            'BALM’s built-in AI looks at this study in one conversation. It starts with one series, then chooses which series to look at next '
            + 'and what each should answer, up to five in all. From each it sees a batch of about 16 pictures, centred on the skin marker when the scan has one. '
            + 'It then gives a verdict from the pictures alone. One read of the same pictures can come out differently from the next, so it does all of this three times, '
            + 'each time from scratch, and BALM counts where the three reads agree. That agreed verdict is stored as it is. Only afterwards is the AI shown your own record — what the scan was for, '
            + 'visits near its date, your active problems, your medicines and your notes on earlier imaging — and asked what fits, what conflicts and how soon you should be seen. '
            + 'The AI cannot tell left from right in the pictures: directions come from the scan file, or are not named at all. '
            + 'It is a draft to talk through with your doctor, not a diagnosis, and it can be wrong.'),
          h('div', { class: 'cluster' }, runBtn), aiStatus, draftsEl)),
      h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Check against the radiologist’s report')),
        h('div', { class: 'card-body stack' },
          h('p', { class: 'muted' }, 'If you have the written report for this scan, paste it here. The AI lists where the report and its own draft agree, where they differ, and what the draft missed, quoting both.'),
          reportArea, h('div', { class: 'cluster' }, concBtn), concStatus, concOut)),
      h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'My notes')),
        h('div', { class: 'card-body stack' }, noteArea, h('div', { class: 'cluster' }, noteBtn), notesEl)));

    // One table of findings. No "how sure" column: the model's own percentages
    // tracked nothing. In a grouped draft the heading above the table says which
    // read reported its findings; `basisColumn` is for a draft stored before the
    // basis existed, where every row says "Not recorded".
    const findingsTable = (findings, { basisColumn = false, label = null } = {}) => {
      const tb = h('tbody', null);
      for (const f of findings) {
        // The pictures named are ones the server sent to the AI (frame_ref and
        // checked picture numbers), never numbers the model typed unchecked.
        const at = findingWhere(S.study, f);
        let where = at.text;
        if (at.ref) {
          const ref = at.ref;
          const show = h('button', { class: 'btn btn-quiet im-show', type: 'button' }, 'Show');
          show.setAttribute('aria-label', `Show ${ref.seriesName}, picture ${ref.index + 1}`);
          show.addEventListener('click', () => showImage(ref));
          where = h('span', { class: 'cluster' }, h('span', null, at.text), show);
        }
        const what = h('td', null, h('p', null, f.finding || 'Not stated'));
        for (const line of basisDetail(f)) appendAll(what, h('p', { class: 'muted im-other-read' }, line));
        appendAll(tb, h('tr', null,
          h('td', null, f.region && f.region !== 'unspecified' ? f.region : 'Not stated'),
          what,
          basisColumn ? h('td', { class: 'im-basis' }, basisText(f.basis)) : null,
          h('td', null, where)));
      }
      return h('table', { class: 'table im-findings', 'aria-label': label },
        h('thead', null, h('tr', null,
          h('th', null, 'Where'), h('th', null, 'What the AI noticed'),
          basisColumn ? h('th', null, 'Seen with or without your history') : null,
          h('th', null, 'Pictures it looked at'))),
        tb);
    };

    // Drafts whose "not confirmed" list the person has opened: it stays open when
    // the tab is drawn again (saving a note or marking a draft reviewed reloads it).
    const openedUnconfirmed = new Set();

    // A draft that records the basis: the findings both reads reported, in full,
    // then ONE closed section holding every other finding under its own heading.
    const groupedFindings = (groups, draftId) => {
      const agreed = h('div', { class: 'im-agreed' },
        h('h3', null, groups.both.length ? `Seen in both reads (${groups.both.length})` : 'Seen in both reads'),
        groups.both.length ? findingsTable(groups.both, { label: 'Seen in both reads' })
          : h('p', { class: 'im-none' }, groups.compared ? 'The two reads did not agree on any finding.'
            : 'No series got a second read, so no finding could be confirmed.'));
      if (!groups.unconfirmed) return [agreed];
      const rest = h('details', { class: 'im-unconfirmed', open: openedUnconfirmed.has(draftId) },
        h('summary', null, `${groups.compared ? 'Not confirmed between the two reads' : 'Not confirmed by a second read'} (${groups.unconfirmed})`),
        h('p', { class: 'im-caution' }, UNCONFIRMED_NOTE));
      for (const sec of groups.sections) {
        appendAll(rest, h('h4', null, `${sec.title} (${sec.findings.length})`),
          findingsTable(sec.findings, { label: sec.title }));
      }
      rest.addEventListener('toggle', () => {
        if (rest.open) openedUnconfirmed.add(draftId); else openedUnconfirmed.delete(draftId);
      });
      return [agreed, rest];
    };

    // Parts of a draft the person has opened stay open when the tab is drawn again.
    const openedParts = new Set();
    const keepOpen = (details, key, open = false) => {
      details.open = open || openedParts.has(key);
      details.addEventListener('toggle', () => {
        if (details.open) openedParts.add(key); else openedParts.delete(key);
      });
      return details;
    };
    const bullets = (items) => {
      const ul = h('ul', { class: 'stack' });
      for (const it of items) appendAll(ul, h('li', null, it));
      return ul;
    };
    // One thing the verdict lists: its words, then the series and pictures the
    // server showed the AI, with a button that opens the picture.
    const featureItems = (features) => {
      const ul = h('ul', { class: 'stack im-features' });
      for (const f of features) {
        const line = featureLine(S.study, f);
        const li = h('li', null, h('span', null, line.text));
        if (line.where) appendAll(li, h('span', { class: 'muted im-feature-where' }, ` (${line.where})`));
        if (line.ref) {
          const ref = line.ref;
          const show = h('button', { class: 'btn btn-quiet im-show', type: 'button' }, 'Show');
          show.setAttribute('aria-label', `Show ${ref.seriesName}, picture ${ref.index + 1}`);
          show.addEventListener('click', () => showImage(ref));
          appendAll(li, show);
        }
        appendAll(ul, li);
      }
      return ul;
    };

    // A draft from the threaded read (ERRATA E19). "What the pictures show" is
    // the verdict the AI gave before it was told anything about the person; it
    // leads and nothing below it can change it. "How this fits your record" is
    // kept apart: what the AI said once shown the record, and what BALM itself
    // compared. Then what was looked at, and what the read covered and cost.
    const threadedDraft = (d) => {
      const draft = d.draft;
      const verdict = draft.pictures_only || {};
      const pics = h('section', { class: 'im-verdict stack' }, h('h3', null, 'What the pictures show'));
      if (verdict.status !== 'ok') {
        appendAll(pics, h('p', { class: 'im-none' },
          `The AI looked at the pictures but did not give a verdict${verdict.reason ? `: ${verdict.reason}` : ''}.`));
      } else {
        const counted = agreement(verdict);
        appendAll(pics, h('p', { class: 'muted' }, verdictNote(verdict)));
        for (const line of counted.failed) appendAll(pics, h('p', { class: 'muted' }, line));
        if (!counted.counted) {
          // A draft from one read without fixed points: the AI's words alone.
          appendAll(pics, h('p', { class: 'im-lead' }, abnormalText(verdict)));
        } else if (counted.readsOk <= 1) {
          appendAll(pics, h('h4', null, counted.reads > 1 ? 'From the one read that gave a verdict' : 'From the one read'),
            bullets(counted.varied));
        } else {
          // What at least two reads agreed on leads; what varied is set apart under it.
          appendAll(pics, h('h4', null, 'What at least two reads agreed on'),
            counted.agreed.length ? h('div', { class: 'im-agreed-points' }, bullets(counted.agreed))
              : h('p', { class: 'im-none' }, 'The reads did not give the same definite answer on any point.'));
          if (counted.measured.length) {
            appendAll(pics, h('h4', null, 'What BALM measured'), bullets(counted.measured));
          }
          if (counted.unsettled.length) {
            appendAll(pics, h('h4', null, 'What the reads agreed the pictures did not settle'), bullets(counted.unsettled));
          }
          if (counted.varied.length) {
            appendAll(pics, h('div', { class: 'im-varied stack' },
              h('h4', null, 'What varied between reads'),
              h('p', { class: 'im-caution' }, VARIED_NOTE), bullets(counted.varied)));
          }
        }
        const own = ownWordsNote(verdict);
        if (own) appendAll(pics, h('h4', null, 'In the AI’s own words'), h('p', { class: 'muted' }, own));
        if (verdict.where) appendAll(pics, h('p', null, h('strong', null, 'Where: '), verdict.where));
        const sure = verdict.features_sure || [];
        appendAll(pics, h('h4', null, 'What the AI is sure it saw'),
          sure.length ? featureItems(sure) : h('p', { class: 'im-none' }, 'Nothing listed.'));
        if (verdict.most_likely) {
          appendAll(pics, h('p', null, h('strong', null, 'Most likely explanation: '), verdict.most_likely));
        }
        if ((verdict.alternatives || []).length) {
          appendAll(pics, h('p', null, h('strong', null, 'Other possibilities: '), verdict.alternatives.join('; ')));
        }
        if ((verdict.could_not_determine || []).length) {
          appendAll(pics, h('h4', null, 'What it could not determine'), bullets(verdict.could_not_determine));
        }
        if ((verdict.said_absent || []).length) {
          appendAll(pics, h('h4', null, 'What the AI said was absent or normal'),
            h('p', { class: 'im-caution' }, ABSENT_NOTE), featureItems(verdict.said_absent));
        }
      }
      for (const line of sideLines(draft)) appendAll(pics, h('p', { class: 'im-side' }, line));
      const sideWords = directionWordsText(verdict);
      if (sideWords) appendAll(pics, h('p', { class: 'im-caution' }, sideWords));

      // Measured by BALM, not the AI: what was paired, how well it lined up,
      // the numbers, the rule's answer and its caveats; and the subtraction
      // pictures as a derived series in the viewer.
      const mv = measuredView(draft);
      const measuredBox = h('section', { class: 'im-measured stack' }, h('h3', null, MEASURED_TITLE));
      if (mv.show) {
        if (mv.answer) appendAll(measuredBox, h('p', { class: 'im-lead' }, `Enhancement after contrast, measured: ${mv.answer}.`));
        for (const line of mv.lines) appendAll(measuredBox, h('p', null, line));
        if (mv.rule) appendAll(measuredBox, h('p', { class: 'muted' }, mv.rule));
        if (mv.caveats.length) appendAll(measuredBox, h('h4', null, 'What this cannot tell you'), bullets(mv.caveats));
        const derived = mv.seriesId ? (S.study?.series || []).find((se) => se.id === mv.seriesId) : null;
        if (derived) {
          const show = h('button', { class: 'btn', type: 'button' }, 'Show the subtraction pictures');
          show.setAttribute('aria-label', 'Show the subtraction pictures BALM derived (not a scanner series)');
          show.addEventListener('click', () => showImage({ seriesId: derived.id, index: 0 }));
          appendAll(measuredBox, h('p', { class: 'muted' },
            'The subtraction pictures (after contrast minus before) are in the Look tab as a derived series. '
            + 'BALM made them; they are not a series the scanner took.'), show);
        }
        if (mv.types.length) {
          appendAll(measuredBox, keepOpen(h('details', { class: 'im-read-detail' },
            h('summary', null, 'What each series is, and how BALM knows'), bullets(mv.types)), `${d.id}:types`));
        }
      }

      const rec = draft.reconciliation || {};
      const fit = h('section', { class: 'im-record stack' }, h('h3', null, 'How this fits your record'));
      const notices = locationNotices(draft);
      if (notices.length) {
        const box = h('div', { class: 'im-notice', role: 'note' },
          h('p', { class: 'im-notice-head' }, 'Checked by BALM, not by the AI'));
        for (const n of notices) appendAll(box, h('p', null, n));
        appendAll(fit, box);
      }
      const missing = recordMissingText(draft);
      if (missing) {
        appendAll(fit, h('p', { class: 'im-none' }, missing));
      } else {
        appendAll(fit, h('p', { class: 'muted' }, RECORD_NOTE),
          h('h4', null, 'What fits'),
          (rec.fits || []).length ? bullets(rec.fits) : h('p', { class: 'im-none' }, 'Nothing listed.'),
          h('h4', null, 'What conflicts, or was not shown by the pictures'),
          (rec.conflicts || []).length ? bullets(rec.conflicts) : h('p', { class: 'im-none' }, 'Nothing listed.'),
          h('p', { class: 'im-soon' }, howSoonText(rec)));
      }
      if (draft.history?.attached && draft.history.text) {
        appendAll(fit, keepOpen(h('details', { class: 'im-read-detail' },
          h('summary', null, 'What the AI was shown from your record'),
          h('p', { class: 'im-attached' }, draft.history.text)), `${d.id}:record`));
      }

      // What was looked at, read by read: the series, the pictures, the questions.
      const groups = readGroups(S.study, draft);
      const looked = h('details', { class: 'im-read-detail' }, h('summary', null, 'What the AI looked at'));
      for (const g of groups) {
        if (groups.length > 1 || g.read > 1) {
          appendAll(looked, h('h4', { class: 'im-read-head' }, `Read ${g.read}`),
            g.summary ? h('p', { class: 'muted' }, g.summary) : null);
        }
        const ol = h('ol', { class: 'stack im-turns' });
        for (const t of g.turns) {
          const li = h('li', null, h('strong', null, t.title));
          for (const line of t.lines) appendAll(li, h('p', null, line));
          if (t.answer) {
            appendAll(li, h('p', { class: 'muted im-working' },
              `The AI’s working note at this step (not part of the verdict): ${t.answer}`));
          }
          appendAll(ol, li);
        }
        appendAll(looked, ol);
      }
      for (const note of draft.notes || []) appendAll(looked, h('p', { class: 'muted' }, note));
      const rest = notLookedAt(S.study, draft);
      if (rest.length) appendAll(looked, h('p', { class: 'muted' }, `Not looked at: ${rest.join(', ')}.`));
      // Open by default when a turn was NOT answered, so that is never hidden.
      keepOpen(looked, `${d.id}:looked`, groups.some((g) => g.turns.some((t) => t.failed)));
      const covered = threadCoverageText(draft);
      const cost = costText(draft);
      return [pics, mv.show ? measuredBox : null, fit, looked,
        covered ? h('p', { class: 'im-read-cover' }, covered) : null,
        cost ? h('p', { class: 'muted im-cost' }, cost) : null];
    };

    // A draft from the two-read version (ERRATA E18) or older, drawn as it always was.
    const earlierDraft = (d, draft, inner, connected) => {
      const covered = coverageText(draft);
      if (covered) appendAll(inner, h('p', { class: 'im-read-cover' }, covered));
      const how = historyText(draft);
      if (how) appendAll(inner, h('p', { class: 'muted' }, how));
      const groups = groupFindings(draft);
      if (groups.grouped) {
        appendAll(inner, ...groupedFindings(groups, d.id));
      } else if (groups.all.length) {
        // A draft stored before the basis existed: one table, as before.
        appendAll(inner, findingsTable(groups.all, { basisColumn: true }));
      } else if (connected) {
        appendAll(inner, h('p', { class: 'muted' }, draft.status === 'empty'
          ? 'The AI could not read any series of this study, so there are no findings. The list below says why.'
          : 'The AI reported no abnormal findings in the series it read.'));
      } else {
        appendAll(inner, h('p', { class: 'muted' },
          draft.status === 'empty' ? 'The AI answered, but not in a form BALM could read, so no findings are shown.' : 'The AI recorded no findings.'));
      }
      const lines = seriesReadLines(S.study, draft);
      if (lines.length) {
        const ul = h('ul', { class: 'stack' });
        for (const line of lines) appendAll(ul, h('li', null, h('strong', null, line.name), ` — ${line.text}`));
        // Open by default when something was NOT read, so that is never hidden.
        appendAll(inner, h('details', { class: 'im-read-detail', open: lines.some(l => !l.read) },
          h('summary', null, 'What was read, series by series'), ul));
      }
      if (draft.history?.attached && draft.history.text) {
        appendAll(inner, h('details', { class: 'im-read-detail' },
          h('summary', null, 'What was attached from your record for the second read'),
          h('p', { class: 'im-attached' }, draft.history.text)));
      }
    };

    const renderDrafts = () => {
      el.clear(draftsEl);
      const drafts = S.study?.ai_drafts || [];
      if (!drafts.length) { appendAll(draftsEl, h('p', { class: 'muted' }, 'No AI draft for this study yet.')); return; }
      for (const d of drafts) {
        const inner = h('div', { class: 'stack' });
        const draft = d.draft || {};
        const threaded = isThreaded(draft);
        // A draft from the connected read (ERRATA E18) says what it covered and
        // carries a basis on each finding; an earlier draft has neither.
        const connected = !!draft.coverage;
        if (draft.note) appendAll(inner, h('p', { class: 'muted' }, draft.note));
        if (threaded) appendAll(inner, ...threadedDraft(d));
        else earlierDraft(d, draft, inner, connected);
        const foot = h('div', { class: 'cluster' });
        if (!d.reviewed) {
          const mark = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Mark reviewed');
          mark.addEventListener('click', async () => {
            try {
              await apiGet(`/api/imaging/drafts/${d.id}/reviewed`, { method: 'POST' });
              ui.toast('Draft marked as reviewed', 'pass');
              await reloadStudy();
            } catch (e) { ui.toast(errOf(e), 'fail'); }
          });
          appendAll(foot, ui.badge('to review', 'hold'), h('span', { class: 'muted' }, WHEN(d.created)), mark);
        } else {
          appendAll(foot, ui.badge('reviewed', 'pass'), h('span', { class: 'muted' }, WHEN(d.created)));
        }
        const looked = ['the pictures of each series looked at'];
        const sources = threaded
          ? (draft.history?.attached ? [...looked, 'your own record (only after the verdict was stored)'] : looked)
          : !connected ? ['the pictures listed in the table']
            : draft.history?.attached ? ['the pictures of each series read', 'your own record (second read only)']
              : ['the pictures of each series read'];
        appendAll(draftsEl, ui.aiDraft(inner, { model: d.model, sources }), foot);
      }
    };

    const renderConcordances = () => {
      el.clear(concOut);
      for (const c of S.study?.concordances || []) {
        const r = c.result || {};
        const list = (title, items, tone) => {
          if (!items?.length) return null;
          const ul = h('ul', { class: 'stack' });
          for (const it of items) {
            appendAll(ul, h('li', null,
              h('strong', null, it.item || '—'),
              it.report_quote ? h('p', { class: 'muted' }, `report: “${it.report_quote}”`) : null,
              it.draft_quote ? h('p', { class: 'muted' }, `AI draft: “${it.draft_quote}”`) : null,
              quoteNotFoundText(it.not_found) ? h('p', { class: 'muted' }, quoteNotFoundText(it.not_found)) : null,
              it.note ? h('p', { class: 'muted' }, it.note) : null));
          }
          return h('div', { class: 'panel' }, h('h3', null, `${title} (${items.length})`), ul);
        };
        appendAll(concOut, 
          h('p', { class: 'muted' }, `Compared ${WHEN(c.created)}${c.model ? ` · Model: ${c.model}` : ''}`),
          r.status === 'parse_error'
            ? h('p', { class: 'muted' }, 'The AI answered, but not in a form BALM could read, so nothing is shown for this comparison.') : null,
          list('Where the report and the AI draft agree', r.agreements, 'pass'),
          list('Where they differ', r.disagreements, 'hold'),
          list('In the report but missing from the AI draft', r.missed, 'fail'));
      }
    };

    const renderNotes = () => {
      el.clear(notesEl);
      const notes = S.study?.notes || [];
      if (!notes.length) { appendAll(notesEl, h('p', { class: 'muted' }, 'No notes on this study yet.')); return; }
      for (const n of notes) {
        const del = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Delete note');
        del.addEventListener('click', async () => {
          if (!await ui.confirmDialog({ title: 'Delete this note?', body: n.text.slice(0, 200),
            confirmText: 'Delete', danger: true })) return;
          try { await apiGet(`/api/imaging/notes/${n.id}`, { method: 'DELETE' }); await reloadStudy(); }
          catch (e) { ui.toast(errOf(e), 'fail'); }
        });
        appendAll(notesEl, h('div', { class: 'panel im-note' },
          h('p', null, n.text), h('div', { class: 'cluster' }, h('span', { class: 'muted' }, WHEN(n.created)), del)));
      }
    };

    runBtn.addEventListener('click', () => {
      aiStatus.textContent = 'The AI reads the pictures three times, one read after the other, so that the reads can be compared. '
        + 'Expect six to eight minutes…';
      runBtn.disabled = true;
      apiGet(`/api/imaging/studies/${S.study.id}/ai-read`, { method: 'POST' })
        .then((d) => {
          S.pollStops.push(pollJob(S.ctx, d.job_id, async (job) => {
            if (job.status === 'done') {
              const n = job.result?.findings;
              const covered = coverageText(job.result);
              await reloadStudy(); // never throws: on a failed reload the panels stay as they were
              // Said once the draft is on the page, in the page's own terms:
              // the draft this job stored is counted the way it is shown.
              const madeId = job.result?.draft_id;
              const made = madeId ? (S.study?.ai_drafts || []).find((d) => d && d.id === madeId) : null;
              aiStatus.textContent = isThreaded(made?.draft)
                ? `${threadReadyText(made.draft)} ${threadCoverageText(made.draft)}`.trim()
                : draftReadyText(made?.draft, n) + (covered ? ` ${covered}` : '');
              runBtn.disabled = false;
            } else if (job.status === 'failed') {
              aiStatus.textContent = job.lost ? job.text : jobErrorText(job.error);
              runBtn.disabled = false;
            } else {
              aiStatus.textContent = threadStageText(job, S.study) || readStageText(job);
            }
          }));
        })
        .catch((e) => {
          aiStatus.textContent = errOf(e);
          runBtn.disabled = false;
        });
    });

    concBtn.addEventListener('click', async () => {
      const text = reportArea.value.trim();
      if (text.length < 10) { concStatus.textContent = 'Paste the report text first.'; return; }
      if (!(S.study?.ai_drafts || []).length) {
        concStatus.textContent = 'There is no AI draft to compare with yet. Ask the AI for a draft first, then compare.';
        return;
      }
      concBtn.disabled = true;
      concStatus.textContent = 'Comparing the report with the AI draft…';
      try {
        const r = await apiGet(`/api/imaging/studies/${S.study.id}/concordance`,
          { method: 'POST', body: { report_text: text } });
        concStatus.textContent = r.status === 'ok'
          ? `Done: they agree on ${r.agreements.length}, differ on ${r.disagreements.length}, and the draft missed ${r.missed.length}.`
          : 'The AI answered, but not in a form BALM could read, so there is nothing to show. Try again.';
        await reloadStudy();
      } catch (e) {
        concStatus.textContent = errOf(e);
      } finally { concBtn.disabled = false; }
    });

    noteBtn.addEventListener('click', async () => {
      const text = noteArea.value.trim();
      if (!text) return;
      try {
        await apiGet(`/api/imaging/studies/${S.study.id}/notes`, { method: 'POST', body: { text } });
        noteArea.value = '';
        await reloadStudy();
      } catch (e) { ui.toast(errOf(e), 'fail'); }
    });

    renderAiTab.refresh = () => { renderDrafts(); renderConcordances(); renderNotes(); };
    renderDrafts(); renderConcordances(); renderNotes();
  }

  function redrawAll() {
    const panes = [S.pane, S.cmpPanes?.b, S.cmpPanes?.c].filter(Boolean);
    (typeof requestAnimationFrame === 'function' ? requestAnimationFrame : (f) => setTimeout(f, 0))(
      () => panes.forEach((p) => { p.draw?.(); }));
  }

  /* ---- study open / reload */
  async function openStudy(id) {
    try {
      const detail = await S.source.study(id);
      const norm = normalizeStudies([detail]);
      S.study = norm.studies[0];
      S.study.raw = detail;
      S.study.ai_drafts = detail.ai_drafts || [];
      S.study.concordances = detail.concordances || [];
      S.study.notes = detail.notes || [];
      S.view = 'viewer';
      renderViewer();
      if (S.study.series.length) await pickSeries(S.study.series[0].id);
    } catch (e) {
      console.error('imaging: open study failed', e);
      status(errOf(e));
    }
  }

  async function reloadStudy() {
    if (!S.study) return;
    try {
      const detail = await S.source.study(S.study.id);
      S.study.ai_drafts = detail.ai_drafts || [];
      S.study.concordances = detail.concordances || [];
      S.study.notes = detail.notes || [];
      renderAiTab.refresh?.();
    } catch { /* keep the current panels */ }
  }

  // "Show" next to an AI finding: open the Look tab on the picture the AI was sent.
  async function showImage(ref) {
    if (!ref || !S.study) return;
    S.setTab?.('view');
    if (S.series?.id !== ref.seriesId) await pickSeries(ref.seriesId);
    await S.pane.load(ref.index);
    rootEl.querySelector('#im-a-canvas')?.focus?.({ preventScroll: false });
  }

  /* ---- upload */
  // The result stays on the page (not a toast that vanishes) and names every
  // file that was skipped or refused, grouped by the reason in plain words.
  function showUploadResult(summary) {
    el.clear(uploadBox);
    const tone = summary.tone === 'pass' ? 'pass' : summary.tone === 'hold' ? 'hold' : 'fail';
    const close = h('button', { class: 'btn btn-quiet im-dismiss', type: 'button' }, 'Dismiss');
    close.addEventListener('click', () => el.clear(uploadBox));
    appendAll(uploadBox, h('div', { class: `panel im-result im-result-${tone}`, id: 'im-upload-summary' },
      h('div', { class: 'cluster' },
        ui.badge(tone === 'pass' ? 'Added' : tone === 'hold' ? 'Partly added' : 'Not added', tone),
        h('strong', null, summary.headline)),
      summary.notes.length ? h('ul', { class: 'im-result-notes' }, summary.notes.map((t) => h('li', null, t))) : null,
      h('div', { class: 'cluster' }, close)));
  }

  // Wait for one ingest job. Resolves with the finished job; leaving the page
  // stops the polling and resolves with { status: 'left' }.
  function waitJob(jobId, onTick) {
    return new Promise((resolve) => {
      const stop = pollJob(S.ctx, jobId, (job) => {
        if (job.status === 'done' || job.status === 'failed') resolve(job);
        else onTick(job);
      });
      S.pollStops.push(() => { stop(); resolve({ status: 'left' }); });
    });
  }

  // The chosen files go up in as many requests as they need (uploadBatches):
  // one request carries at most 100 files, and a CT or MRI folder holds
  // hundreds to thousands. Each part is read in before the next is sent, and
  // the result names what happened to every file across all the parts.
  async function doUpload(files) {
    const list = Array.from(files || []);
    if (!list.length) return;
    el.clear(uploadBox);
    const meter = h('progress', { max: '100', value: '0', 'aria-label': 'Upload progress', class: 'im-progress' });
    const label = h('span', { class: 'muted' },
      `Uploading ${list.length} file${list.length === 1 ? '' : 's'}… keep this page open.`);
    appendAll(uploadBox, h('div', { class: 'panel im-working', role: 'status' }, label, meter));
    uploadBtn.disabled = true;
    const batches = uploadBatches(list);
    const rejected = [], results = [], failed = [];
    let left = false;
    for (let b = 0; b < batches.length && !left; b++) {
      const part = batches.length > 1 ? ` (part ${b + 1} of ${batches.length})` : '';
      // the bar runs once over the whole upload: each part has an equal share,
      // the first half of it for sending and the second for reading in
      const at = (share) => String(Math.round(100 * (b + share) / batches.length));
      try {
        const data = await (ctx.upload || kitUpload)('/api/imaging/upload', batches[b], {
          onProgress: (loaded, total, pct) => {
            meter.setAttribute('value', at(pct / 200));
            label.textContent = pct >= 100 ? `Uploaded${part}. Reading the pictures…` : `Uploading${part}… ${pct}%`;
          },
        });
        rejected.push(...((data && data.rejected) || []));
        if (!data || !data.job_id) continue;
        label.textContent = `Uploaded${part}. Reading the pictures…`;
        const job = await waitJob(data.job_id, (j) => {
          if (!Number.isFinite(j.progress)) return;
          meter.setAttribute('value', at(0.5 + j.progress / 200));
          label.textContent = `Reading the pictures${part}… ${j.progress}%`;
        });
        if (job.status === 'done') results.push(job.result || { ok: 0, errors: [] });
        else if (job.status === 'left') left = true;
        else failed.push({ files: batches[b].length, text: job.lost ? job.text : jobErrorText(job.error) });
      } catch (e) {
        failed.push({ files: batches[b].length, text: errOf(e) });
        // signed out, or permission withdrawn: the remaining parts would fail the same way
        if (e && (e.status === 401 || e.status === 409)) {
          const rest = batches.slice(b + 1).reduce((a, x) => a + x.length, 0);
          if (rest) failed.push({ files: rest, text: 'These were not sent.' });
          break;
        }
      }
    }
    if (left) return;                       // the page was left: nothing to draw on
    uploadBtn.disabled = false;
    showUploadResult(uploadSummary({ rejected, result: mergeIngestResults(results), failed }));
    await refresh();
  }

  const uploadBtn = rootEl.querySelector('#im-upload-btn');
  const fileInput = rootEl.querySelector('#im-file');
  uploadBtn.addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => { doUpload(fileInput.files); fileInput.value = ''; });

  /* ---- boot */
  async function refresh() {
    try {
      const norm = await S.source.studies();
      S.studies = norm.studies;
      const n = norm.studies.length;
      status(n ? `You have ${n} imaging stud${n === 1 ? 'y' : 'ies'}. Open one to look through its pictures.` : '');
      renderList();
    } catch (e) {
      // A failed load is not "no scans": say what happened and offer a retry.
      status('');
      S.studies = [];
      S.view = 'list';
      stopCine();
      el.clear(body);
      const retry = h('button', { class: 'btn', type: 'button', id: 'im-retry' }, 'Try again');
      retry.addEventListener('click', refresh);
      appendAll(body, ui.degraded(`Your scans could not be loaded. ${errOf(e)}`), h('div', { class: 'cluster' }, retry));
    }
  }

  /* A link from another card ("/app/imaging#open=study:<id>") opens that study
   * in the viewer once the list has loaded. One that is gone leaves the list
   * as it is, and says so. */
  async function openFromLink() {
    const open = ctx && ctx.open;
    if (!open || open.type !== 'study' || typeof open.id !== 'string') return;
    if (!S.studies.some((st) => st.id === open.id)) {
      if (S.view === 'list') ui.toast('That study could not be opened. It may have been deleted.', 'hold');
      return;
    }
    await openStudy(open.id);
  }

  refresh().then(openFromLink);

  return {
    unmount() {
      stopCine();
      S.pollStops.forEach((stop) => stop());
      S.pollStops = [];
      ro?.disconnect();
      el.clear(rootEl);
    },
    state: S,
  };
}

export default { mount };
