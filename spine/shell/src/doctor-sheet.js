// src/doctor-sheet.js — CH5 · BALM shell studio
// Step 7 "How it fits": the one-page, plain-language, printable doctor visit sheet.
// Binds the synthesis payload (MOCKS.md DISPLAY fixture shape) to the existing
// `.dsheet` design tokens. Vanilla ESM, no build step, no CDN, no npm.
// Owns ONLY this file + src/doctor-sheet.test.js.
//
// Contract (MOCKS.md "Synthesis payload" + V4-BASE-NOTES.md module contract):
//  - state.synthesis may be null -> honest empty. No default fake synthesis for
//    a live subject. Mock mode seeds state.synthesis from mock.json (lead-owned),
//    so this surface never fabricates one.
//  - All clinical claims need evidence: a finding with no evidence_refs is NOT
//    rendered as "what we know" — it is downgraded to "not yet confirmed".
//  - Evidence refs are reference strings only; the synthesis contract carries no
//    source text, so refs render as muted labels, not clickable source links.
//  - Reading level is reported (Flesch-Kincaid estimate) in the footer; the text
//    itself is rendered verbatim — no jargon is invented or rewritten here.
//  - A4 + phone preview: layoutFor() maps width to one vs two columns; the
//    existing `.dsheet` media queries do the real layout in the app.

// ---------- pure: reading-level estimate (Flesch-Kincaid grade level) ----------

export function countSyllables(word) {
  const w = String(word || '').toLowerCase().replace(/[^a-z]/g, '');
  if (!w) return 0;
  let count = 0;
  let prevVowel = false;
  for (const ch of w) {
    const vowel = 'aeiouy'.includes(ch);
    if (vowel && !prevVowel) count++;
    prevVowel = vowel;
  }
  if (w.endsWith('e') && count > 1) count--;
  return Math.max(1, count);
}

// Flesch-Kincaid grade level: 0.39*(words/sentences) + 11.8*(syllables/words) - 15.59.
// Simple, deterministic estimate (syllables via vowel-run counting). Returns null
// when there is no sentence text to score. NOT a clinical or medical claim.
export function readingGrade(text) {
  const s = String(text || '').trim();
  if (!s) return null;
  const sentences = s.split(/[.!?]+/).map((x) => x.trim()).filter(Boolean).length || 1;
  const words = s.split(/\s+/).filter((w) => /[a-z]/i.test(w));
  if (!words.length) return null;
  const syllables = words.reduce((sum, w) => sum + countSyllables(w), 0);
  const grade = 0.39 * (words.length / sentences) + 11.8 * (syllables / words.length) - 15.59;
  // Clamp to a sane printable range; lower = plainer. Round to one decimal.
  return Math.round(Math.min(20, Math.max(-3, grade)) * 10) / 10;
}

// ---------- pure: responsive layout decision ----------

export const PHONE_W = 390;      // phone preview width (px)
export const A4_W = 794;         // A4 @ 96dpi is ~794px wide (210mm)
export const TWO_COL_MIN = 860;  // matches the `.dsheet .cols` screen collapse breakpoint (859px)
export const PRINT_COLUMNS = 2;  // A4/letter print always lays out two columns (lead `@media print`)

// Screen (viewport) layout — mirrors `.dsheet .cols`: one column below 860px,
// two above. A4 print is a separate mechanism (PRINT_COLUMNS): the lead's
// `@media print` rule forces `.cols { 1fr 1fr }` regardless of viewport width,
// so A4/letter always prints two columns even though 794px < 860px on screen.
export function layoutFor(width) {
  const w = Number.isFinite(width) ? width : PHONE_W;
  const columns = w >= TWO_COL_MIN ? 2 : 1;
  return { width: w, columns, name: columns === 2 ? 'wide' : 'phone' };
}

// ---------- pure: synthesis payload -> printable view model ----------

const isStr = (x) => typeof x === 'string' && x.trim().length > 0;

export function buildSheetModel(synthesis) {
  const s = synthesis && typeof synthesis === 'object' && !Array.isArray(synthesis)
    ? synthesis : null;
  if (!s) return { empty: true };

  const cited = [];
  const uncited = [];
  const findings = Array.isArray(s.findings) ? s.findings : [];
  for (const f of findings) {
    if (!f || typeof f !== 'object') continue;
    const text = typeof f.text === 'string' ? f.text.trim() : '';
    if (!text) continue;
    const refs = Array.isArray(f.evidence_refs)
      ? f.evidence_refs.filter((r) => typeof r === 'string' && r.trim())
      : [];
    const confidence = typeof f.confidence === 'string' ? f.confidence : null;
    if (refs.length) cited.push({ text, refs, confidence });
    else uncited.push({ text, confidence }); // claim without evidence -> downgraded
  }

  const questions = (Array.isArray(s.questions) ? s.questions : []).filter(isStr);
  const nextSteps = (Array.isArray(s.next_steps) ? s.next_steps : []).filter(isStr);
  const missing = (Array.isArray(s.missing) ? s.missing : []).filter(isStr);
  const evidenceRefs = (Array.isArray(s.evidence_refs) ? s.evidence_refs : [])
    .filter((r) => typeof r === 'string' && r.trim());

  const title = isStr(s.title) ? s.title.trim() : 'Visit sheet';
  const summary = isStr(s.summary) ? s.summary.trim() : '';

  const corpus = [summary, ...cited.map((c) => c.text), ...questions, ...nextSteps].join(' ');

  return {
    empty: false,
    title,
    summary,
    caseId: typeof s.case_id === 'string' ? s.case_id : null,
    status: typeof s.status === 'string' ? s.status : null,
    generatedTs: typeof s.generated_ts === 'string' ? s.generated_ts : null,
    cited,
    uncited,
    missing,
    questions,
    nextSteps,
    evidenceRefs,
    readingGrade: corpus.trim() ? readingGrade(corpus) : null,
    counts: {
      findings: cited.length + uncited.length,
      cited: cited.length,
      uncited: uncited.length,
      missing: missing.length,
      questions: questions.length,
      nextSteps: nextSteps.length,
      sources: evidenceRefs.length,
    },
  };
}

// ---------- tiny DOM helper (textContent only — never raw HTML) ----------

function el(doc, tag, cls, text) {
  const n = doc.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

// Read the real grid track count from the rendered `.cols` element when a live
// document is available. Media-query layouts can disagree with the mount's
// clientWidth (a wide viewport lays out two columns inside a narrower mount),
// so the computed grid is the truthful hint. Returns null when there is no
// computed style (Node/test stub), letting callers fall back to layoutFor().
function columnsFromComputed(cols, doc) {
  const dv = doc && doc.defaultView;
  if (!cols || !dv || typeof dv.getComputedStyle !== 'function') return null;
  const gtc = dv.getComputedStyle(cols).gridTemplateColumns;
  if (typeof gtc !== 'string' || gtc === 'none' || !gtc.trim()) return null;
  return countTracks(gtc);
}

// Count grid tracks in a computed grid-template-columns value. Tracks are
// space-separated at depth 0; minmax()/fit-content() etc. carry inner spaces
// (e.g. "minmax(0px, 1fr)") that must not be miscounted as separate tracks.
function countTracks(gtc) {
  let depth = 0;
  let tracks = 0;
  let inToken = false;
  for (const ch of gtc) {
    if (ch === '(') { depth++; inToken = true; }
    else if (ch === ')') { depth = Math.max(0, depth - 1); }
    else if (ch === ' ' || ch === '\t' || ch === '\n') {
      if (depth === 0 && inToken) { tracks++; inToken = false; }
    } else {
      inToken = true;
    }
  }
  if (inToken) tracks++;
  return tracks;
}

// ---------- module ----------

let installed = false;

const SCOPED_CSS = `
#doctor-mount .dsheet{position:relative}
#doctor-mount .dsheet .ds-lead{margin:6px 0 0;font-size:14.5px;color:var(--paper-ink);line-height:1.5}
#doctor-mount .dsheet .ds-chip{display:inline-block;margin-left:8px;padding:0 8px;border:1px solid var(--paper-edge);border-radius:var(--r-pill);font-size:11px;color:var(--paper-muted);vertical-align:2px;font-weight:600;letter-spacing:.04em}
#doctor-mount .dsheet .ds-note{color:var(--paper-muted);font-size:12px;margin-top:2px}
#doctor-mount .dsheet .ds-uncited li{color:var(--paper-muted)}
#doctor-mount .dsheet .ds-uncited li::before{content:"needs a source — "}
#doctor-mount .dsheet .ds-empty{padding:20px 4px;color:var(--paper-muted);font-size:14px;line-height:1.5}
#doctor-mount .dsheet .chk{flex:none;margin-top:1px}
#doctor-mount .dsheet li{display:flex;gap:6px;align-items:flex-start}
#doctor-mount .dsheet li .txt{min-width:0}
@media print{
  #doctor-mount .dsheet{page-break-inside:avoid}
  #doctor-mount .ds-print{display:none}
}
`;

const module = {
  async init(ctx) {
    if (!installed && ctx.mount && ctx.document) {
      const style = ctx.document.createElement('style');
      style.setAttribute('data-zone', 'doctor-sheet');
      style.textContent = SCOPED_CSS;
      ctx.mount.appendChild(style);
      installed = true;
    }
  },

  render(state, ctx) {
    const mount = ctx && ctx.mount;
    const doc = ctx && ctx.document;
    if (!mount || !doc) return;

    // Clear everything except our scoped style element (first child, added in init).
    while (mount.lastChild) {
      const last = mount.lastChild;
      if (last.getAttribute && last.getAttribute('data-zone') === 'doctor-sheet') break;
      mount.removeChild(last);
    }

    const model = buildSheetModel(state.synthesis);
    const isMock = !!state.mockMode || model.status === 'mock' || state.source === 'mock';
    const article = el(doc, 'article', 'dsheet');
    article.setAttribute('aria-label', 'Doctor visit sheet');

    // print action (screen only — hidden in print so D21 stays one A4 page).
    // Rendered above the article in both the sheet and empty states: even the
    // honest "not ready yet" sheet is a printable artifact for a care team.
    const printBtn = el(doc, 'button', 'btn quiet ds-print', 'Print this sheet');
    printBtn.setAttribute('type', 'button');
    printBtn.addEventListener('click', () => {
      if (typeof window !== 'undefined' && typeof window.print === 'function') window.print();
    });

    if (model.empty) {
      const h = el(doc, 'h1', null, 'Visit sheet');
      const msg = el(doc, 'div', 'ds-empty',
        isMock
          ? 'There is no sample visit sheet to show yet. Nothing is made up.'
          : 'The visit sheet is not ready yet. There are no findings to put on it, and BALM will not make up an answer.');
      article.appendChild(h);
      article.appendChild(msg);
      const emptyLayout = layoutFor(mount.clientWidth);
      article.setAttribute('data-layout', emptyLayout.name);
      article.setAttribute('data-columns', String(emptyLayout.columns));
      mount.appendChild(printBtn);
      mount.appendChild(article);
      return;
    }

    // header
    const h1 = el(doc, 'h1', null, model.title);
    if (isMock) h1.appendChild(el(doc, 'span', 'ds-chip', 'sample data'));
    article.appendChild(h1);

    const metaBits = [];
    if (model.caseId) metaBits.push(`Case ${model.caseId}`);
    if (model.generatedTs) metaBits.push(`Prepared ${model.generatedTs}`);
    metaBits.push(isMock ? 'not a real person' : 'for you and your care team');
    article.appendChild(el(doc, 'p', 'dsub', metaBits.join(' · ')));

    if (model.summary) article.appendChild(el(doc, 'p', 'ds-lead', model.summary));

    article.appendChild(el(doc, 'p', 'nma',
      'This sheet is not medical advice. It lists what BALM found and the questions to ask. BALM does not diagnose or recommend treatment. You and your care team make every decision.'));

    // two-column body
    const cols = el(doc, 'div', 'cols');
    const left = el(doc, 'div');
    const right = el(doc, 'div');

    // left: what we know / don't know / not confirmed
    left.appendChild(el(doc, 'h2', null, 'What we know'));
    if (model.cited.length) {
      const ul = el(doc, 'ul');
      for (const f of model.cited) {
        const li = el(doc, 'li');
        const txt = el(doc, 'span', 'txt', f.text);
        li.appendChild(txt);
        for (const ref of f.refs) li.appendChild(el(doc, 'span', 'src', `(${ref})`));
        ul.appendChild(li);
      }
      left.appendChild(ul);
    } else {
      left.appendChild(el(doc, 'p', 'ds-note', 'No confirmed findings yet.'));
    }

    left.appendChild(el(doc, 'h2', null, "What we don't know yet"));
    if (model.missing.length) {
      const ul = el(doc, 'ul');
      for (const m of model.missing) {
        const li = el(doc, 'li');
        li.appendChild(el(doc, 'span', 'txt', m));
        ul.appendChild(li);
      }
      left.appendChild(ul);
    } else {
      left.appendChild(el(doc, 'p', 'ds-note', 'Nothing missing is listed yet.'));
    }

    if (model.uncited.length) {
      left.appendChild(el(doc, 'h2', null, 'Not yet confirmed'));
      const ul = el(doc, 'ul', 'ds-uncited');
      for (const f of model.uncited) {
        const li = el(doc, 'li');
        li.appendChild(el(doc, 'span', 'txt', f.text));
        ul.appendChild(li);
      }
      left.appendChild(ul);
      left.appendChild(el(doc, 'p', 'ds-note', 'These points need a source before they are treated as facts.'));
    }

    // right: questions + next steps
    right.appendChild(el(doc, 'h2', null, 'Questions to ask'));
    if (model.questions.length) {
      const ol = el(doc, 'ol', 'dq');
      for (const q of model.questions) {
        const li = el(doc, 'li');
        li.appendChild(el(doc, 'span', 'chk'));
        li.appendChild(el(doc, 'span', 'txt', q));
        ol.appendChild(li);
      }
      right.appendChild(ol);
    } else {
      right.appendChild(el(doc, 'p', 'ds-note', 'No questions listed yet.'));
    }

    right.appendChild(el(doc, 'h2', null, 'What to do next'));
    if (model.nextSteps.length) {
      const ul = el(doc, 'ul');
      for (const n of model.nextSteps) {
        const li = el(doc, 'li');
        li.appendChild(el(doc, 'span', 'txt', n));
        ul.appendChild(li);
      }
      right.appendChild(ul);
    } else {
      right.appendChild(el(doc, 'p', 'ds-note', 'No next steps listed yet.'));
    }

    cols.appendChild(left);
    cols.appendChild(right);
    article.appendChild(cols);

    // footer
    const foot = el(doc, 'div', 'dfoot');
    const srcSpan = el(doc, 'span', null,
      `${model.counts.findings} finding${model.counts.findings === 1 ? '' : 's'} · ` +
      `${model.counts.sources} cited source${model.counts.sources === 1 ? '' : 's'} · source refs are shown where supplied`);
    const gradeSpan = el(doc, 'span', null,
      model.readingGrade == null ? 'Reading level: —' : `Reading level: grade ${model.readingGrade} (estimate)`);
    const caseSpan = el(doc, 'span', null, model.caseId || '');
    foot.appendChild(srcSpan);
    foot.appendChild(gradeSpan);
    foot.appendChild(caseSpan);
    article.appendChild(foot);

    mount.appendChild(printBtn);
    mount.appendChild(article);

    // responsive hint: prefer the real rendered grid track count (media-query
    // layouts can disagree with mount.clientWidth); fall back to layoutFor().
    const computedCols = columnsFromComputed(cols, doc);
    const layout = computedCols == null
      ? layoutFor(mount.clientWidth)
      : { width: mount.clientWidth || 0, columns: computedCols, name: computedCols === 2 ? 'wide' : 'phone' };
    article.setAttribute('data-layout', layout.name);
    article.setAttribute('data-columns', String(layout.columns));
  },

  destroy(ctx) {
    if (ctx && ctx.mount) {
      while (ctx.mount.firstChild) ctx.mount.removeChild(ctx.mount.firstChild);
    }
    installed = false;
  },
};

if (typeof window !== 'undefined' && window.BALMHooks) {
  window.BALMHooks.register('doctor-sheet', module);
}

export default module;
