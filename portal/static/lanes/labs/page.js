// static/lanes/labs/page.js — the Labs card page module (CONTRACT §7 shape:
// export default { mount(el, ctx), unmount() }).
//
// What a person sees, top to bottom: what the card is for; upload a report or
// type results in; the values BALM wants them to check; their results by
// group; one test over time; the reports those came from (delete / retry).
// Empty sections stay hidden (no bare boxes), and every status, reason and
// error is a sentence (the short codes stay in viz.js for the chart and CSV).
import { api } from "../../kit/balm.js";
import {
  canReadAgain, chart, csvOfFacts, deltaWords, flagTone, flagWords, fmtValue, groupByPanel,
  jobMessage, manualPayload, needsRetry, plainError, plotPlan, pointLabel, rangeWords, reasonWords,
  reportLine, shownValue, sortConfirmQueue, tableRows, unitWords,
} from "./viz.js";

const CSS_HREF = "/static/lanes/labs/page.css";

/** Load this lane's stylesheet once. (The page never did, so the chart, the
 * table columns and everything else in page.css had no effect in the app.) */
function ensureCss() {
  if (typeof document === "undefined" || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute("href") === CSS_HREF) return;
  }
  const link = document.createElement("link");
  link.setAttribute("rel", "stylesheet");
  link.setAttribute("href", CSS_HREF);
  document.head.appendChild(link);
}

let root = null;
let closeLens = null, lensEpoch = 0;
function discardLens() {
  lensEpoch++;
  if (closeLens) closeLens();
  closeLens = null;
}
async function launchLens(el, ctx) {
  if (!el || el !== root || ctx !== ctxRef) return;
  discardLens();
  const ticket = lensEpoch;
  const trigger = el.querySelector('#labs-lens-open');
  trigger?.setAttribute('aria-busy', 'true');
  try {
    const [mod, tests] = await Promise.all([import('./lens.js'), api('/api/labs/results')]);
    if (el !== root || ticket !== lensEpoch || ctx !== ctxRef || !el.isConnected) return;
    closeLens = mod.openLens(el, api, tests, {
      openReport: id => openFromLink(el, {ui: ctx.ui, open: {type:'report',id}}),
      done: () => { closeLens = null; trigger?.focus(); },
    });
  } catch {
    if (el === root && ticket === lensEpoch) ctx.ui.toast('Cannot open Lens right now. Please try again.', 'hold');
  } finally { trigger?.removeAttribute('aria-busy'); }
}
let ctxRef = null;
let pollTimers = [];
let manualOpen = false;
let reportRows = {};   // report id -> its row under "Your reports"

const MANUAL_ROWS = 4;

export default {
  mount(el, ctx) {
    discardLens();
    root = el;
    ctxRef = ctx;
    manualOpen = false;
    ensureCss();
    el.classList.add("lane-labs");
    el.replaceChildren();
    const h = ctx.h;
    const lensBtn = h('button', {type:'button',class:'bl-launch',id:'labs-lens-open',hidden:true},
      h('span', {class:'bl-stamp'}, 'BALM Lens'), h('span', {class:'bl-invite'}, 'What changed between two dates?'),
      h('span', {class:'bl-arrow'}, 'Compare results →'));
    lensBtn.addEventListener('click', () => launchLens(el,ctx));
    const uploadBtn = h("button", { class: "btn btn-primary", type: "button" }, "Upload a lab report");
    uploadBtn.addEventListener("click", () => pickFiles());
    const manualBtn = h("button", { class: "btn", type: "button", id: "labs-manual-open" }, "Add results by hand");
    manualBtn.addEventListener("click", () => toggleManual(true));
    const csvBtn = h("button", { class: "btn btn-quiet", type: "button",
      title: "A spreadsheet file of your latest results" }, "Download spreadsheet (CSV)");
    csvBtn.addEventListener("click", () => downloadCsv());
    const fhirLink = h("a", { class: "btn btn-quiet", href: "#",
      title: "A FHIR file that other health apps can read" }, "Download for another app (FHIR)");
    fhirLink.addEventListener("click", (ev) => { ev.preventDefault(); downloadFhir(); });
    el.append(
      h("header", { class: "page-head" }, h("h1", null, "Labs")),
      h("p", { class: "muted lane-labs-intro" },
        "Your lab results in one place, tracked over time. Upload a lab report "
        + "(a PDF, a photo or a spreadsheet export) or type results in by hand. "
        + "Anything BALM is not sure it read correctly waits for you to check."),
      lensBtn, summaryChips(),
      // shown once there are results; an empty account gets the same two
      // first steps inside its empty state instead (never both at once)
      h("div", { id: "labs-actions", class: "cluster lane-labs-actions", hidden: true }, uploadBtn, manualBtn,
        h("span", { id: "labs-downloads", class: "cluster", hidden: true }, csvBtn, fhirLink)),
      h("div", { id: "labs-upload-status", class: "stack", role: "status" }),
      h("section", { id: "labs-manual", class: "panel", hidden: true }),
      h("section", { id: "labs-confirm", hidden: true }),
      h("section", { id: "labs-results", class: "stack" }),
      h("section", { id: "labs-detail", hidden: true }),
      h("section", { id: "labs-reports", hidden: true }),
    );
    refreshAll().then(() => {
      if (ctx.open?.type === 'lens' && ctx.open.id === 'compare') return launchLens(el,ctx);
      openFromLink(el, ctx);
    });
  },

  unmount() {
    discardLens();
    pollTimers.forEach(clearTimeout);
    pollTimers = [];
    reportRows = {};
    if (root) root.replaceChildren();
    root = null;
  },
};

const day = (iso) => ctxRef.ui.fmtDate(String(iso || "").slice(0, 10));

/* A link from another card ("/app/labs#open=report:<id>") brings that report's
 * row under "Your reports" into view and marks it. One that is gone leaves
 * the card as it opens, and says so. */
function openFromLink(el, ctx) {
  const open = ctx && ctx.open;
  if (root !== el || !open || open.type !== "report" || typeof open.id !== "string") return;
  const row = reportRows[open.id];
  if (!row) {
    ctx.ui.toast("That lab report could not be opened. It may have been deleted.", "hold");
    return;
  }
  row.classList.add("lane-labs-linked");
  row.setAttribute("aria-current", "true");
  if (typeof row.scrollIntoView === "function") row.scrollIntoView({ block: "center" });
}

function setHidden(node, flag) {
  if (flag) node.setAttribute("hidden", "");
  else node.removeAttribute("hidden");
}

/** Show a section only while it has something in it. */
function fill(host, ...kids) {
  host.replaceChildren(...kids);
  setHidden(host, kids.length === 0);
}

function summaryChips() {
  return ctxRef.h("div", { id: "labs-chips", class: "cluster muted", role: "status", hidden: true });
}

async function refreshAll() {
  discardLens();
  await Promise.all([refreshSummary(), refreshResults(), refreshConfirm(), refreshReports()]);
}

async function refreshSummary() {
  try {
    const s = await api("/api/labs/summary");
    if (!root) return;
    const node = root.querySelector("#labs-chips");
    // replaceChildren(null) THROWS in a real browser — never pass a bare
    // conditional null child (fresh accounts have needs_confirmation=0 and
    // crashed into a false "Labs unavailable" banner here).
    const kids = [];
    if (s.analytes_tracked) {
      // nothing tracked: no chips at all (never "all in range" about nothing)
      if (s.latest_panel_date) {
        kids.push(ctxRef.h("span", { class: "chip" }, `Latest results ${day(s.latest_panel_date)}`));
      }
      kids.push(ctxRef.h("span", { class: "chip" },
        `${s.analytes_tracked} test${s.analytes_tracked === 1 ? "" : "s"} tracked`));
      // "All within the usual range" only when every test tracked was
      // compared with a range and is inside it. A test with no range, no
      // unit or a word result was not compared: it is counted as that.
      const inRange = Number(s.in_range) || 0;
      const notCompared = Number(s.not_compared) || 0;
      if (s.out_of_range) {
        kids.push(ctxRef.h("span", { class: "badge fail" }, `${s.out_of_range} outside the usual range`));
      } else if (inRange && inRange === s.analytes_tracked) {
        kids.push(ctxRef.h("span", { class: "badge pass" }, "All within the usual range"));
      } else if (inRange) {
        kids.push(ctxRef.h("span", { class: "badge pass" }, `${inRange} within the usual range`));
      }
      if (notCompared) {
        kids.push(ctxRef.h("span", { class: "chip" }, `${notCompared} not compared with a range`));
      }
    }
    if (s.needs_confirmation) {
      kids.push(ctxRef.h("span", { class: "badge hold" },
        `${s.needs_confirmation} value${s.needs_confirmation === 1 ? "" : "s"} to check`));
    }
    node.replaceChildren(...kids);
    setHidden(node, kids.length === 0);
  } catch (e) {
    degraded(e);
  }
}

async function refreshResults() {
  let facts;
  try {
    facts = await api("/api/labs/results");
  } catch (e) {
    degraded(e);
    return;
  }
  if (!root) return;
  const host = root.querySelector("#labs-results");
  host.replaceChildren();
  setHidden(root.querySelector("#labs-downloads"), !facts.length);
  setHidden(root.querySelector("#labs-lens-open"), !facts.some(f=>f.group && f.group!=="unmapped"));
  setHidden(root.querySelector("#labs-actions"), !facts.length);
  if (!facts.length) {
    const upBtn = ctxRef.h("button", { class: "btn btn-primary", type: "button" }, "Upload a lab report");
    upBtn.addEventListener("click", () => pickFiles());
    const byHand = ctxRef.h("button", { class: "btn", type: "button" }, "Add results by hand");
    byHand.addEventListener("click", () => toggleManual(true));
    host.append(ctxRef.ui.emptyState(
      "No lab results yet",
      "Upload a report from your lab or patient portal, or type in the results from a paper copy.",
      ctxRef.h("div", { class: "cluster lane-labs-emptyacts" }, upBtn, byHand)));
    return;
  }
  host.append(ctxRef.h("p", { class: "muted" },
    "Your latest value for each test. Choose a test to see it over time."));
  for (const g of groupByPanel(facts)) {
    const card = ctxRef.h("div", { class: "card" },
      ctxRef.h("div", { class: "card-head" }, ctxRef.h("h2", null, g.panel)),
      ctxRef.h("div", { class: "card-body" },
        ctxRef.h("div", { class: "table lane-labs-table", role: "table" }, tableHead(),
          ...g.facts.map((f) => resultRow(f)))));
    host.append(card);
  }
}

function tableHead() {
  const h = ctxRef.h;
  return h("div", { class: "row row-head", role: "row" },
    h("span", { role: "columnheader" }, "Test"),
    h("span", { role: "columnheader" }, "Result"),
    h("span", { role: "columnheader" }, "Usual range"),
    h("span", { role: "columnheader" }, "Status"),
    h("span", { role: "columnheader" }, "Change"),
    h("span", { role: "columnheader" }, "Date"));
}

function resultRow(f) {
  const h = ctxRef.h;
  // (a value BALM did not convert is shown as printed, with the unit it was
  // printed in, so "different unit" in the status has its unit beside it)
  const value = f.canonical_value !== null && f.canonical_value !== undefined
    ? `${shownValue(f)} ${unitWords(f.canonical_unit)}`.trim()
    : `${f.qual || f.value_raw}${f.unit_raw && !f.qual ? ` ${f.unit_raw}` : ""}`;
  // the range the server stored is in the unit of the value shown, or absent
  const range = rangeWords(f)
    || (f.range_low !== null && f.range_low !== undefined
      ? `${fmtValue(f.range_low)} – ${fmtValue(f.range_high)}` : "—");
  const tone = flagTone(f.flag, f.needs_confirm, f.compared);
  const row = h("div", {
    class: "row", role: "row", tabindex: "0",
    "aria-label": `${pointLabel(f)}. Open to see this test over time.`,
  },
    h("span", { role: "cell", class: "lane-labs-name" }, f.name),
    h("span", { role: "cell", class: "num mono" }, value),
    h("span", { role: "cell", class: "muted" }, range),
    h("span", { role: "cell" },
      h("span", { class: tone ? `badge ${tone}` : "badge" },
        flagWords(f.flag, f.needs_confirm, f.compared))),
    h("span", { role: "cell", class: "muted" }, deltaWords(f.delta) || ""),
    h("span", { role: "cell", class: "muted" }, f.collected ? day(f.collected) : "—"));
  row.addEventListener("click", () => showAnalyte(f.group));
  row.addEventListener("keydown", (ev) => { if (ev.key === "Enter") showAnalyte(f.group); });
  return row;
}

async function refreshConfirm() {
  let items;
  try {
    items = await api("/api/labs/confirm-queue");
  } catch (e) {
    return; // summary chip already surfaces the state
  }
  if (!root) return;
  const host = root.querySelector("#labs-confirm");
  if (!items.length) {
    fill(host);
    return;
  }
  const h = ctxRef.h;
  const shown = sortConfirmQueue(items).slice(0, 25);
  fill(host,
    h("div", { class: "card" },
      h("div", { class: "card-head" },
        h("h2", null, `Please check ${items.length === 1 ? "this value" : `these ${items.length} values`}`)),
      h("div", { class: "card-body stack" },
        h("p", { class: "muted" },
          "BALM read these from your report but is not sure about them. Compare each one "
          + "with your report, then confirm it or type the right value. Nothing is "
          + "accepted without you."
          + (items.length > shown.length ? ` Showing the first ${shown.length}.` : "")),
        ...shown.map((it) => confirmRow(it)))));
}

function confirmRow(it) {
  const h = ctxRef.h;
  const cands = (it.candidates || []).map((c) =>
    h("span", { class: "chip" }, `${c.value} ${c.unit || ""}`.trim()));
  const input = h("input", { class: "input lane-labs-fix", value: it.value_raw,
    "aria-label": `Correct value for ${it.name}`, size: "8" });
  input.value = it.value_raw;
  const confirmBtn = h("button", { class: "btn btn-primary", type: "button" }, "It is correct");
  confirmBtn.addEventListener("click", () => postConfirm(it.fact_id, "confirm"));
  const correctBtn = h("button", { class: "btn", type: "button" }, "Save correction");
  correctBtn.addEventListener("click", () => postConfirm(it.fact_id, "correct", input.value));
  const why = reasonWords(it.confirm_reasons);
  // a critical value waiting here says so first, in the fail tone
  const crit = it.critical || it.flag === "HH" || it.flag === "LL";
  return h("div", { class: "panel stack lane-labs-check", role: "listitem" },
    h("div", { class: "cluster" },
      h("strong", null, it.name),
      h("span", { class: "num mono" }, `${it.value_raw} ${it.unit_raw || ""}`.trim()),
      crit ? h("span", { class: "badge fail" },
        { HH: "Very high, to check", LL: "Very low, to check" }[it.flag] || "Critical, to check") : null,
      it.collected ? h("span", { class: "muted" }, day(it.collected)) : null),
    crit ? h("p", { class: "lane-labs-upmsg fail" },
      "This value would be far outside the usual range. Compare it with your report first; "
      + "if your report shows it too, talk to your care team.") : null,
    why ? h("p", { class: "muted" }, `Why: ${why}`) : null,
    cands.length ? h("div", { class: "cluster" },
      h("span", { class: "muted" }, "The two readings:"), ...cands) : null,
    h("div", { class: "cluster" }, confirmBtn,
      h("span", { class: "muted" }, "or the right value is"), input, correctBtn));
}

async function postConfirm(fid, action, value) {
  try {
    await api(`/api/labs/facts/${fid}/confirm`, {
      method: "POST", body: { action, value } });
    ctxRef.ui.toast(action === "correct" ? "Correction saved" : "Value confirmed", "pass");
    await refreshAll();
  } catch (e) {
    ctxRef.ui.toast(plainError(e), "fail");
  }
}

async function showAnalyte(group) {
  const h = ctxRef.h;
  let data;
  try {
    data = await api(`/api/labs/analytes/${encodeURIComponent(group)}`);
  } catch (e) {
    ctxRef.ui.toast(plainError(e), "fail");
    return;
  }
  if (!root) return;
  const host = root.querySelector("#labs-detail");
  const facts = data.facts;
  const svg = chart(facts, { label: `${facts[0].name} over time` });
  const fallback = tableRows(facts);
  // the chart draws one unit; results in another are in the table, and said
  const plan = plotPlan(facts);
  const unit = unitWords(svg ? (plan.unit || "") : data.unit);
  const explainBtn = h("button", { class: "btn", type: "button" }, "Explain this result");
  explainBtn.addEventListener("click", () => explain(facts[facts.length - 1]));
  const closeBtn = h("button", { class: "btn btn-quiet", type: "button" }, "Close");
  closeBtn.addEventListener("click", () => fill(host));
  fill(host,
    h("div", { class: "card" },
      h("div", { class: "card-head" },
        h("h2", { class: "grow" }, `${facts[0].name} over time`,
          unit ? h("span", { class: "muted" }, ` (${unit})`) : null),
        closeBtn),
      h("div", { class: "card-body stack" },
        svg ? h("div", { class: "lane-labs-chartwrap" }, svgToNode(svg))
          : h("p", { class: "muted" }, "This test has no numbers to draw as a chart."),
        svg && plan.leftOut ? h("p", { class: "muted" },
          `${plan.leftOut} result${plan.leftOut === 1 ? " is" : "s are"} in a different unit and `
          + `${plan.leftOut === 1 ? "is" : "are"} not on the chart. See the table view.`) : null,
        h("details", null,
          h("summary", null, "Table view"),
          h("div", { class: "table lane-labs-table" },
            h("div", { class: "row row-head" },
              h("span", null, "Date"), h("span", null, "Result"),
              h("span", null, "Status"), h("span", null, "Usual range"),
              h("span", null, "As printed")),
            ...fallback.map((r, i) => h("div", { class: "row" },
              h("span", null, facts[i].collected ? day(facts[i].collected) : "—"),
              h("span", { class: "num mono" }, r.value, " ", r.unit),
              h("span", null, r.status),
              h("span", { class: "muted" }, r.range || "—"),
              h("span", { class: "muted mono" }, r.printed))))),
        h("div", { class: "cluster" }, explainBtn,
          h("span", { class: "muted" },
            "An AI-written draft with links to published studies. It is not medical advice.")))));
  if (typeof host.scrollIntoView === "function") {
    host.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

function svgToNode(svgMarkup) {
  // SVG markup from viz.js: attributes only, no script/style (CSP-safe)
  const tpl = document.createElement("template");
  tpl.innerHTML = svgMarkup;
  return tpl.content.firstElementChild;
}

async function explain(fact) {
  const h = ctxRef.h;
  let out;
  const host = root.querySelector("#labs-detail");
  const target = h("div", { class: "ai-draft", "aria-live": "polite" },
    h("p", { class: "muted" }, "Writing an explanation…"));
  host.firstChild?.querySelector(".card-body")?.append(target);
  try {
    out = await api("/api/labs/explain", {
      method: "POST", body: { fact_id: fact.fact_id } });
  } catch (e) {
    target.setAttribute("class", "lane-labs-explainerr"); // a plain notice, not a draft box
    target.replaceChildren(h("div", { class: "degraded" },
      e.code === "consent_required"
        ? "Explaining a result needs your permission for AI processing and literature search. Turn it on under Account, then Consents."
        : e.code === "ai_unavailable" || !e.status || e.status >= 500
          ? "The explanation service is unavailable right now. Please try again later."
          : plainError(e)));
    return;
  }
  const draft = h("div", null,
    ...String(out.text || "").split("\n").filter((t) => t.trim()).map((t) => h("p", null, t)),
    h("ul", { class: "stack muted" },
      ...out.citations.map((c) => h("li", null,
        h("span", { class: "mono" }, `PMID ${c.pmid}`), ` — ${c.title} (${c.journal} ${c.year})`))));
  target.replaceChildren();
  // aiDraft RETURNS the labelled wrapper (kit contract) — it must be appended,
  // not called for side effects (the old code dropped the "AI draft" label).
  target.append(ctxRef.ui.aiDraft(draft, {
    model: out.model,
    sources: out.citations.map((c) => `PMID ${c.pmid}`),
  }));
}

// ------------------------------------------------------------- by hand
function toggleManual(open) {
  if (!root) return;
  manualOpen = open;
  const host = root.querySelector("#labs-manual");
  if (!open) { fill(host); return; }
  const h = ctxRef.h;
  const now = new Date();
  const p = (n) => String(n).padStart(2, "0");
  const dateIn = h("input", { class: "input", type: "date", id: "labs-manual-date" });
  dateIn.value = `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
  const rows = [];
  const grid = h("div", { class: "stack lane-labs-manualrows" });
  const addRow = () => {
    const i = rows.length + 1;
    const name = h("input", { class: "input", type: "text", maxlength: "120",
      "aria-label": `Test ${i} name`, placeholder: i === 1 ? "e.g. Glucose" : "Test name" });
    const value = h("input", { class: "input", type: "text", maxlength: "40",
      "aria-label": `Test ${i} result`, placeholder: i === 1 ? "e.g. 102" : "Result" });
    const unit = h("input", { class: "input", type: "text", maxlength: "24",
      "aria-label": `Test ${i} unit (optional)`, placeholder: i === 1 ? "e.g. mg/dL" : "Unit (optional)" });
    rows.push({ name, value, unit });
    grid.append(h("div", { class: "cluster lane-labs-manualrow" }, name, value, unit));
  };
  for (let i = 0; i < MANUAL_ROWS; i += 1) addRow();
  const more = h("button", { class: "btn btn-quiet", type: "button" }, "Add another row");
  more.addEventListener("click", addRow);
  const err = h("p", { class: "form-error", role: "alert", hidden: true });
  const say = (text) => { err.textContent = text || ""; setHidden(err, !text); };
  const save = h("button", { class: "btn btn-primary", type: "submit" }, "Save results");
  const cancel = h("button", { class: "btn btn-quiet", type: "button" }, "Cancel");
  cancel.addEventListener("click", () => toggleManual(false));
  const form = h("form", { class: "stack", novalidate: true },
    h("h2", null, "Add results by hand"),
    h("p", { class: "muted" },
      "Copy the test names and results from your report, one per row. Leave rows you "
      + "do not need empty. If BALM does not recognise a test name, it asks you to check it."),
    h("div", { class: "field lane-labs-manualdate" },
      h("label", { class: "muted", for: "labs-manual-date" }, "Date the sample was taken"), dateIn),
    grid,
    h("div", { class: "cluster" }, more),
    err,
    h("div", { class: "cluster" }, save, cancel));
  form.addEventListener("submit", async (ev) => {
    if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
    say("");
    const built = manualPayload(dateIn.value, rows.map((r) => ({
      name: r.name.value, value: r.value.value, unit: r.unit.value })));
    if (built.error) { say(built.error); return; }
    save.disabled = true;
    try {
      const res = await api("/api/labs/manual", { method: "POST", body: built.body });
      const n = Number(res && res.facts) || 0;
      ctxRef.ui.toast(`${n} result${n === 1 ? "" : "s"} added`, "pass");
      toggleManual(false);
      await refreshAll();
    } catch (e) {
      save.disabled = false;
      say(plainError(e));
    }
  });
  fill(host, form);
}

// ------------------------------------------------------------------ upload
function pickFiles() {
  const input = document.createElement("input");
  input.type = "file";
  input.multiple = true;
  input.accept = ".pdf,.png,.jpg,.jpeg,.csv";
  input.onchange = () => uploadFiles([...input.files]);
  input.click();
}

async function uploadFiles(files) {
  const h = ctxRef.h;
  const host = root.querySelector("#labs-upload-status");
  for (const file of files) {
    // one line per file: its name, then a status that becomes a sentence
    const msg = h("span", { class: "badge run" }, "Uploading…");
    const line = { row: h("div", { class: "row lane-labs-upline" },
      h("span", { class: "lane-labs-upname" }, file.name), msg), msg };
    host.append(line.row);
    try {
      // The kit takes the File objects themselves plus the form field name.
      // (This used to pass [["files", file]] pairs, which the kit cannot
      // append to a form, so every upload from this page failed.)
      const res = await ctxRef.upload("/api/labs/upload", [file], { field: "files" });
      msg.textContent = "Reading the report…";
      pollJob(res[0].job_id, line, res[0].report_id);
    } catch (e) {
      setLine(line, "fail", plainError(e));
    }
  }
}

/** A finished upload line: a toned sentence (long text wraps). */
function setLine(line, tone, text, busy = false) {
  line.msg.setAttribute("class", busy ? `badge ${tone}` : `lane-labs-upmsg ${tone}`);
  line.msg.textContent = text;
}

function pollJob(jobId, line, reportId) {
  const t = setTimeout(async () => {
    try {
      const job = await api(`/api/labs/jobs/${jobId}`);
      if (!root) return;
      if (job.status === "done" || job.status === "failed") {
        // result.status "needs_review" (not a lab report, AI reader down…)
        // and failed jobs both end here, each as a plain sentence
        const m = jobMessage(job);
        setLine(line, m.tone, m.text);
        if (m.retry) line.row.append(retryBtn(reportId, line));
        await refreshAll();
        return;
      }
      pollJob(jobId, line, reportId);
    } catch (e) {
      setLine(line, "fail", plainError(e));
    }
  }, 350);
  pollTimers.push(t);
}

async function retry(reportId, line) {
  try {
    const res = await api("/api/labs/retry", {
      method: "POST", body: { report_id: reportId } });
    const btn = line.row.querySelector("button");
    if (btn) btn.remove();
    setLine(line, "run", "Reading the report again…", true);
    pollJob(res.job_id, line, reportId);
  } catch (e) {
    ctxRef.ui.toast(plainError(e), "fail");
  }
}

function retryBtn(reportId, line) {
  const b = ctxRef.h("button", { class: "btn", type: "button" }, "Retry");
  b.addEventListener("click", () => retry(reportId, line));
  return b;
}

// ----------------------------------------------------------- your reports
async function refreshReports() {
  let reports;
  try {
    reports = await api("/api/labs/reports");
  } catch (e) {
    return; // the results list and banner already carry the state
  }
  if (!root) return;
  const host = root.querySelector("#labs-reports");
  reportRows = {};
  if (!Array.isArray(reports) || !reports.length) { fill(host); return; }
  const h = ctxRef.h;
  fill(host,
    h("div", { class: "card" },
      h("div", { class: "card-head" }, h("h2", null, "Your reports")),
      h("div", { class: "card-body stack" },
        h("p", { class: "muted" },
          "Every file you uploaded and every set of results you typed in. Deleting "
          + "one also deletes the results that came from it."),
        ...reports.map((r) => reportRow(r)))));
}

function reportRow(r) {
  const h = ctxRef.h;
  const m = reportLine(r);
  const acts = [];
  if (m.retry && canReadAgain(r)) {
    const again = h("button", { class: "btn", type: "button" },
      r.status === "degraded" ? "Read again" : "Try again");
    again.addEventListener("click", async () => {
      try {
        await api("/api/labs/retry", { method: "POST", body: { report_id: r.id } });
        ctxRef.ui.toast("Reading the report again…", "run");
        pollTimers.push(setTimeout(() => { if (root) refreshAll(); }, 1500));
      } catch (e) { ctxRef.ui.toast(plainError(e), "fail"); }
    });
    acts.push(again);
  }
  const del = h("button", { class: "btn btn-danger", type: "button",
    "aria-label": `Delete ${m.title}` }, "Delete");
  del.addEventListener("click", async () => {
    const n = Number(r.n_facts) || 0;
    const yes = await ctxRef.ui.confirmDialog({
      title: "Delete this report?",
      body: `${m.title} is deleted for good`
        + (n ? `, along with the ${n} result${n === 1 ? "" : "s"} that came from it.` : "."),
      confirmText: "Delete", danger: true,
    });
    if (!yes) return;
    try {
      await api(`/api/labs/reports/${encodeURIComponent(r.id)}`, { method: "DELETE" });
      ctxRef.ui.toast("Report deleted", "pass");
      if (root) fill(root.querySelector("#labs-detail"));
      await refreshAll();
    } catch (e) { ctxRef.ui.toast(plainError(e), "fail"); }
  });
  acts.push(del);
  const row = h("div", { class: "panel stack lane-labs-report" },
    h("div", { class: "cluster" },
      h("strong", { class: "lane-labs-upname" }, m.title),
      h("span", { class: "muted" },
        r.collected_first && r.collected_at && r.collected_first !== r.collected_at
          ? `Samples taken ${day(r.collected_first)} to ${day(r.collected_at)}`
          : r.collected_at ? `Sample taken ${day(r.collected_at)}` : `Added ${day(r.created)}`)),
    h("p", { class: `lane-labs-upmsg ${m.tone}` }, m.detail),
    h("div", { class: "cluster" }, ...acts));
  reportRows[r.id] = row;
  return row;
}

// --------------------------------------------------------------- downloads
async function downloadFhir() {
  try {
    const res = await fetch("/api/labs/fhir", {
      headers: { Accept: "application/fhir+json" } });
    if (!res.ok) throw new Error("export failed");
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "balm-labs-all.json";
    a.click();
    URL.revokeObjectURL(a.href);
    ctxRef.ui.toast("Downloaded", "pass");
  } catch (e) {
    ctxRef.ui.toast("The download did not work. Please try again.", "fail");
  }
}

async function downloadCsv() {
  try {
    const facts = await api("/api/labs/results");
    const blob = new Blob([csvOfFacts(facts)], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "balm-labs-latest.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    ctxRef.ui.toast("The download did not work. Please try again.", "fail");
  }
}

function degraded(e) {
  if (!root) return;
  let host = root.querySelector(".degraded");
  if (!host) {
    host = ctxRef.h("div", { class: "degraded", role: "alert" });
    root.insertBefore(host, root.firstChild);
  }
  host.textContent = e && e.code === "ai_unavailable"
    ? "The AI reader is unavailable. Reports are still read, but every value will need your check."
    : `Your lab results could not be loaded. ${plainError(e)}`;
}

export function _internals() {
  return { needsRetry };
}
