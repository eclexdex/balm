import { api, upload as sendFiles, h, toast, badge, degraded, aiDraft, emptyState, ui } from "../../kit/balm.js";
import {
  PageCache, buildFilterQuery, csvEscape, fmtFc, fmtP, fmtVaf, gcPercent,
  groupErrors, orfLabel, parseSampleList, pgxTone, rnaSignificant,
  significanceTone, summarizeFiles, tabValid, variantTitle, windowFor,
  zygosityTone,
} from "./logic.js";

const ROW_H = 34;
const PAGE = 200;

const state = {
  tab: "variants",
  files: [],
  fileSel: "",
  filters: {},
  cache: null,
  total: 0,
  rna: { datasets: [], set: null },
  pgx: null,
};

let root = null;
let panels = {};
let mountVersion = 0;

function el(cls, ...children) {
  return h("div", { class: cls }, ...children);
}

function field(labelText, node) {
  if (node && !node.getAttribute('aria-label')) node.setAttribute('aria-label',labelText);
  return el("field", h("label", { class: "label" }, labelText), node);
}

function select(options, value, attrs = {}) {
  const s = h("select", { class: "select", ...attrs });
  for (const [v, label] of options) {
    const o = h("option", { value: v }, label);
    if (String(v) === String(value)) o.selected = true;
    s.append(o);
  }
  return s;
}

// ------------------------------------------------------------------ tabs
function renderTabs() {
  const bar = el("tabs");
  const defs = [["variants", "Variants"], ["pgx", "Pharmacogenomics"], ["rna", "RNA"], ["seq", "Sequence tools"]];
  for (const [id, label] of defs) {
    const t = h("button", { class: "tab" + (state.tab === id ? " active" : ""), type: "button" }, label);
    t.addEventListener("click", () => {
      state.tab = id;
      renderTabs();
      showPanel(id);
    });
    bar.append(t);
  }
  const host = root.querySelector(".g-tabs");
  host.replaceChildren(bar);
}

function showPanel(id) {
  if (!tabValid(id)) id = "variants";
  for (const key of Object.keys(panels)) {
    panels[key].style.display = key === id ? "" : "none";
  }
  if (id === "variants") refreshFiles();
  if (id === "pgx") refreshPgx();
  if (id === "rna") refreshRna();
}

// ------------------------------------------------------------------ variants
async function refreshFiles() {
  try {
    const d = await api("/api/genomics/files");
    state.files = d.files || [];
    renderFiles();
    if (!state.cache) renderVariants();
  } catch (e) {
    toast("Could not load files", "fail");
  }
}

function renderFiles() {
  const host = root.querySelector(".g-files");
  const sum = summarizeFiles(state.files);
  const head = el("cluster",
    h("span", { class: "muted" },
      `${sum.total} file(s), ${sum.ready} ready${sum.failed ? `, ${sum.failed} failed` : ""}`));
  const upload = h("input", { type: "file", "aria-label":"Select a genetic report file", accept: ".vcf,.vcf.gz,.maf,.txt,.tsv,.fa,.fasta,.fq,.fastq", class: "input" });
  const sampleIn = h("input", { type: "text", class: "input", placeholder: "sample (multi-sample VCF)" });
  const btn = h("button", { class: "btn btn-primary", type: "button" }, "Upload");
  btn.addEventListener("click", async () => {
    if (!upload.files.length) { toast("Choose a file first", "hold"); return; }
    btn.disabled = true;
    try {
      const qs = sampleIn.value.trim() ? `?sample=${encodeURIComponent(sampleIn.value.trim())}` : "";
      const res = await sendFiles("/api/genomics/upload" + qs, upload.files);
      const f = res.files[0];
      toast("Uploaded — parsing…", "run");
      await pollJob(f.job_id);
      await refreshFiles();
      if (state.cache) { state.cache.reset(); await drawRows(); }   // show the new file's variants
    } catch (e) {
      toast(e.message || "Upload failed", "fail");
    } finally {
      btn.disabled = false;
    }
  });
  host.replaceChildren(el("cluster", upload, sampleIn, btn), head);
}

async function pollJob(jobId) {
  for (let i = 0; i < 200; i++) {
    const d = await api(`/api/genomics/jobs/${jobId}`);
    if (d.job.status === "done") return d.job;
    if (d.job.status === "failed") throw new Error(d.job.error || "parse failed");
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error("parse timed out");
}

function renderVariants() {
  const host = panels.variants.querySelector(".g-vtable-host");
  const filt = panels.variants.querySelector(".g-filters");
  const gene = h("input", { type: "text", class: "input", placeholder: "gene (e.g. CYP2C19)" });
  const sig = select([
    ["", "any significance"],
    ["Pathogenic", "Pathogenic"],
    ["Likely pathogenic", "Likely pathogenic"],
    ["Uncertain significance", "VUS"],
    ["Benign", "Benign"],
  ], "");
  const zyg = select([
    ["", "any zygosity"],
    ["het", "het"], ["hom_alt", "hom alt"], ["hom_ref", "hom ref"],
    ["hemizygous", "hemizygous"], ["no_call", "no call"],
  ], "");
  const impact = select([
    ["", "any impact"],
    ["HIGH", "HIGH"], ["MODERATE", "MODERATE"], ["LOW", "LOW"], ["MODIFIER", "MODIFIER"],
  ], "");
  const vaf = h("input", { type: "number", class: "input", placeholder: "min VAF 0-1", min: "0", max: "1", step: "0.05" });
  const apply = h("button", { class: "btn", type: "button" }, "Apply filters");
  apply.addEventListener("click", () => {
    state.filters = {
      gene: gene.value, significance: sig.value, zygosity: zyg.value,
      impact: impact.value, min_vaf: vaf.value,
    };
    state.cache.reset();
    drawRows();
  });
  filt.replaceChildren(
    field("Gene", gene), field("Significance", sig), field("Zygosity", zyg),
    field("Impact", impact), field("Min VAF", vaf), el("field", apply));

  // virtualized table
  const viewport = h("div", { class: "g-vtable", tabindex: "0", role: "grid", "aria-rowcount": "0" });
  const scroller = h("div", { class: "g-vscroll" });
  viewport.append(scroller);
  const header = el("table g-vhead",
    el("tr",
      ...["Gene", "Locus", "Change", "Zygosity", "Significance", "VAF", "Impact"]
        .map((t) => h("th", { scope: "col" }, t))));
  host.replaceChildren(header, viewport);

  state.cache = new PageCache(async (page) => {
    const qs = buildFilterQuery({ ...state.filters, file_id: state.fileSel }, page * PAGE, PAGE);
    const d = await api("/api/genomics/variants?" + qs);
    return { rows: d.variants, total: d.total };
  }, PAGE);

  const draw = () => drawRows(viewport, scroller);
  viewport.addEventListener("scroll", draw);
  viewport.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      viewport.scrollTop += ev.key === "ArrowDown" ? ROW_H : -ROW_H;
    }
  });
  draw();
}

async function drawRows(viewport, scroller) {
  if (!viewport) {
    viewport = panels.variants.querySelector(".g-vtable");
    scroller = viewport.querySelector(".g-vscroll");
    if (!viewport) return;
  }
  const total = state.cache.total;
  let win = windowFor(viewport.scrollTop, viewport.clientHeight, ROW_H, total);
  const need = state.cache.ensure(win.start, win.end);
  if (need.length) {
    try {
      await Promise.all(need.map(async (p) => {
        try {
          const res = await state.cache.fetchPage(p);
          state.cache.put(p, res.rows, res.total);
        } finally {
          state.cache.settle(p);
        }
      }));
    } catch (e) {
      toast(e.message || "variant fetch failed", "fail");
    }
  }
  // The first fetch is what reveals the total: recompute the window with it,
  // or the footer reads "showing 1–0 of 2" and the rows stay blank until a scroll.
  if (state.cache.total !== total) {
    win = windowFor(viewport.scrollTop, viewport.clientHeight, ROW_H, state.cache.total);
  }
  const { rows } = state.cache.rowsFor(win.start, win.end);
  const bar = panels.variants.querySelector(".g-count");
  const shownTotal = state.cache.total;
  bar.replaceChildren(
    h("span", { class: "muted" }, shownTotal
      ? `showing ${win.start + 1}–${Math.min(win.end, shownTotal)} of ${shownTotal}`
      : "no variants match"));
  const body = h("div", { class: "g-vbody" }); // el() takes a class string; passing attrs printed "[object Object]"
  for (let i = 0; i < rows.length; i++) {
    const v = rows[i];
    const sig = (v.annotation && v.annotation.significance) || v.significance || "";
    const tr = h("div", { class: "g-vrow", role: "row", tabindex: "0" },
      h("span", { class: "mono" }, v.gene || "—"),
      h("span", { class: "mono" }, `${v.chrom}:${v.pos}`),
      h("span", { class: "mono" }, `${v.ref}>${v.alt}`),
      badge(v.zygosity || "—", zygosityTone(v.zygosity)),
      sig ? badge(sig, significanceTone(sig)) : h("span", { class: "muted" }, "—"),
      h("span", { class: "num" }, fmtVaf(v.vaf)),
      h("span", {}, v.impact || "—"));
    tr.addEventListener("click", () => openVariant(v));
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter") openVariant(v); });
    body.append(tr);
  }
  // CSP style-src 'self' forbids inline style= attributes (QG-R12): set the
  // virtual-scroll pad heights through the CSSOM instead.
  const padTop = h("div", { class: "g-pad" });
  padTop.style.height = `${win.padTop}px`;
  const padBot = h("div", { class: "g-pad" });
  padBot.style.height = `${win.padBottom}px`;
  scroller.replaceChildren(padTop, body, padBot);
}

async function openVariant(v) {
  try {
    const d = await api(`/api/genomics/variants/${v.id}`);
    const det = d.variant;
    const ann = det.annotation_detail || {};
    const checks = (ann.hgvs_checks && ann.hgvs_checks.checks) || null;
    const body = el("stack",
      h("div", { class: "mono" }, variantTitle(det)),
      el("row",
        badge(det.zygosity || "—", zygosityTone(det.zygosity)),
        det.annotation && det.annotation.significance
          ? badge(det.annotation.significance, significanceTone(det.annotation.significance)) : null,
        h("span", { class: "muted" }, `VAF ${fmtVaf(det.vaf)}  DP ${det.depth ?? "—"}`)),
      det.hgvs_c || det.hgvs_p ? el("stack mono",
        det.hgvs_c ? h("div", {}, det.hgvs_c) : null,
        det.hgvs_p ? h("div", {}, det.hgvs_p) : null) : null,
      checks ? el("stack muted",
        h("div", {}, `HGVS checks: c_ref=${checks.c_ref || "-"} p_ref=${checks.p_ref || "-"} transcript=${checks.transcript || "-"}`),
        checks.c_p_consistent === true || checks.c_p_consistent === false
          ? h("div", {}, `c.->p. consistent: ${checks.c_p_consistent}`) : null) : null,
      ann.pgx_marker ? h("div", { class: "chip" }, `PGx marker ${ann.pgx_marker.gene} ${ann.pgx_marker.rsid}`) : null,
    );
    const explainBtn = h("button", { class: "btn", type: "button" }, "AI explain");
    const out = el("stack");
    explainBtn.addEventListener("click", async () => {
      explainBtn.disabled = true;
      try {
        const r = await api("/api/genomics/explain", { method: "POST", body: { variant_id: det.id } });
        if (r.degraded) {
          out.replaceChildren(degraded(r.message));
        } else {
          const cites = el("stack");
          for (const c of r.citations || []) {
            cites.append(h("div", { class: "muted" }, `PMID ${c.pmid} — ${c.title} (${c.year})`));
          }
          out.replaceChildren(
            aiDraft(h("div", { class: "stack" }, h("div", {}, r.explanation), cites)),
            r.degraded_lit ? degraded("Literature search unavailable; citations skipped.") : null);
        }
      } catch (e) {
        if (e.code === "consent_required") toast(`Consent required: ${e.message}`, "hold");
        else toast(e.message || "AI explain failed", "fail");
      } finally {
        explainBtn.disabled = false;
      }
    });
    const dlg = el("card",
      el("card-head", h("h3", {}, "Variant detail"),
        h("button", { class: "btn btn-quiet", type: "button" }, "Close")),
      el("card-body", body, explainBtn, out));
    const overlay = h("div", { class: "dialog-wrap" }, dlg);
    dlg.querySelector("button").addEventListener("click", () => overlay.remove());
    overlay.addEventListener("click", (ev) => { if (ev.target === overlay) overlay.remove(); });
    document.body.append(overlay);
  } catch (e) {
    toast(e.message || "could not load variant", "fail");
  }
}

// ------------------------------------------------------------------ PGx
async function refreshPgx() {
  const host = panels.pgx; // the panel ITSELF carries .g-pgx (QG-R11: querySelector sees descendants only)
  try {
    const d = await api("/api/genomics/pgx");
    state.pgx = d.report;
  } catch (e) {
    if (e.status === 404) state.pgx = null;
    else { toast(e.message || "PGx load failed", "fail"); return; }
  }
  renderPgx(host);
}

function renderPgx(host) {
  const run = h("button", { class: "btn btn-primary", type: "button" }, "Run pharmacogenomics report");
  run.addEventListener("click", async () => {
    run.disabled = true;
    try {
      const d = await api("/api/genomics/pgx/run", { method: "POST" });
      state.pgx = d.report;
      renderPgx(host);
      toast("PGx report generated", "pass");
    } catch (e) {
      if (e.code === "consent_required") toast(`Consent required: ${e.message}`, "hold");
      else toast(e.message || "PGx run failed", "fail");
    } finally {
      run.disabled = false;
    }
  });
  if (!state.pgx) {
    host.replaceChildren(el("stack", run,
      emptyState("No report yet", "Run the report against your ingested variants (CYP2C19, CYP2C9, VKORC1, SLCO1B1, TPMT, DPYD, CYP2D6).")));
    return;
  }
  const rep = state.pgx;
  const table = el("table g-pgx-table");
  const head = el("tr", ...["Gene", "Diplotype", "Phenotype", "Activity", "Guidance"].map((t) => h("th", { scope: "col" }, t)));
  table.append(head);
  for (const g of rep.genes) {
    const tr = h("tr", {},
      h("td", { class: "mono" }, g.gene),
      h("td", {}, g.diplotype + (g.ambiguous ? " ⚠" : "")),
      h("td", {}, badge(g.phenotype, pgxTone(g.phenotype))),
      h("td", { class: "num" }, g.activity_score === null || g.activity_score === undefined ? "—" : String(g.activity_score)),
      h("td", { class: "g-guide" }, g.guidance));
    table.append(tr);
    if (g.ambiguous && g.candidates && g.candidates.length > 1) {
      table.append(h("tr", { class: "g-cand" },
        h("td", { colspan: "5", class: "muted" },
          `Alternative diplotypes: ${g.candidates.map((c) => `${c.diplotype} (${c.phenotype})`).join(", ")}`)));
    }
    for (const n of g.notes || []) {
      table.append(h("tr", { class: "g-note" }, h("td", { colspan: "5", class: "muted" }, n)));
    }
  }
  const del = h("button", { class: "btn btn-danger g-pgx-delete", type: "button" }, "Delete report");
  del.addEventListener("click", () => deletePgx(host));
  host.replaceChildren(
    el("cluster", run, h("span", { class: "muted" }, `${rep.table_version} · ${rep.actionable.length} actionable gene(s)`), del),
    table,
    h("p", { class: "muted" }, rep.disclaimer));
}

// Deleting asks first, in plain words: what goes, what stays, and that it
// cannot be undone (the kit's confirm dialog, as Records and Visits use it).
async function deletePgx(host) {
  const yes = await ui.confirmDialog({
    title: "Delete your pharmacogenomics report?",
    body: "The stored report is deleted for good, with any earlier ones. Your genomic files and "
      + "their variants stay, and you can run the report again. This cannot be undone.",
    confirmText: "Delete report", danger: true,
  });
  if (!yes) return;
  try {
    await api("/api/genomics/pgx", { method: "DELETE" });
    state.pgx = null;
    renderPgx(host);
    toast("Report deleted", "pass");
  } catch (e) {
    toast(e.message || "The report could not be deleted", "fail");
  }
}

// ------------------------------------------------------------------ RNA
async function refreshRna() {
  try {
    const d = await api("/api/genomics/rna/datasets");
    state.rna.datasets = d.datasets || [];
    renderRna();
  } catch (e) {
    toast(e.message || "RNA datasets failed", "fail");
  }
}

function renderRna() {
  const host = panels.rna; // panel itself carries .g-rna (same QG-R11 class)
  const up = h("input", { type: "file", "aria-label":"Select a data table file", accept: ".csv,.tsv,.txt", class: "input" });
  const units = select([["TPM", "TPM"], ["counts", "counts"]], "TPM");
  const btn = h("button", { class: "btn btn-primary", type: "button" }, "Upload matrix");
  btn.addEventListener("click", async () => {
    if (!up.files.length) { toast("Choose a matrix file", "hold"); return; }
    try {
      await sendFiles(`/api/genomics/rna/upload?units=${units.value}`, up.files);
      toast("RNA dataset added", "pass");
      await refreshRna();
    } catch (e) {
      if (e.code === "consent_required") toast(`Consent required: ${e.message}`, "hold");
      else toast(e.message || "upload failed", "fail");
    }
  });
  const list = el("stack");
  if (!state.rna.datasets.length) {
    list.append(emptyState("No RNA datasets", "Upload a genes x samples CSV/TSV (TPM or counts)."));
  }
  for (const ds of state.rna.datasets) {
    const b = h("button", { class: "btn", type: "button" },
      `${ds.name} — ${ds.n_genes} genes × ${ds.n_samples} samples (${ds.units})`);
    b.addEventListener("click", () => openRnaSet(ds));
    list.append(b);
  }
  host.replaceChildren(el("cluster", up, units, btn), list, el("stack g-rna-detail"));
}

async function openRnaSet(ds) {
  // The detail host is created by renderRna(); guard/create so a re-render
  // race or a removed host can never leave a null to deref (same F-ORCH-2 class).
  let host = panels.rna.querySelector(".g-rna-detail");
  if (!host) {
    host = el("stack g-rna-detail");
    panels.rna.append(host);
  }
  let d;
  try {
    d = await api(`/api/genomics/rna/datasets/${ds.id}`);
  } catch (e) {
    toast(e.message || "dataset load failed", "fail");
    return;
  }
  const samples = d.set.samples;
  const top = el("table");
  top.append(el("tr", ...["Gene", "mean", "min", "max"].map((t) => h("th", { scope: "col" }, t))));
  for (const r of d.top) {
    top.append(el("tr",
      h("td", { class: "mono" }, r.gene),
      h("td", { class: "num" }, r.mean.toFixed(2)),
      h("td", { class: "num" }, r.min.toFixed(2)),
      h("td", { class: "num" }, r.max.toFixed(2))));
  }
  const aIn = h("input", { type: "text", class: "input", placeholder: samples.slice(0, 2).join(", ") });
  const bIn = h("input", { type: "text", class: "input", placeholder: samples.slice(2, 4).join(", ") });
  const cmp = h("button", { class: "btn btn-primary", type: "button" }, "Compare groups");
  const cmpOut = el("stack");
  // the comparisons already saved for this dataset, each with its Delete
  const saved = (d.comparisons || []).slice();
  const savedBox = el("stack g-rna-saved");
  let shown = null;   // the id of the comparison whose table is on screen
  const drawSaved = () => {
    savedBox.replaceChildren();
    if (!saved.length) return;
    savedBox.append(h("h4", {}, "Saved comparisons"));
    for (const c of saved) {
      const words = comparisonWords(c);
      const rm = h("button", { class: "btn btn-quiet", type: "button", "aria-label": `Delete the comparison ${words}` }, "Delete");
      rm.addEventListener("click", async () => {
        const yes = await ui.confirmDialog({
          title: "Delete this comparison?",
          body: `The saved comparison ${words} is deleted for good. The dataset itself stays. This cannot be undone.`,
          confirmText: "Delete comparison", danger: true,
        });
        if (!yes) return;
        try {
          await api(`/api/genomics/rna/comparisons/${c.id}`, { method: "DELETE" });
          saved.splice(saved.indexOf(c), 1);
          if (shown === c.id) { cmpOut.replaceChildren(); shown = null; }
          drawSaved();
          toast("Comparison deleted", "pass");
        } catch (e) {
          toast(e.message || "The comparison could not be deleted", "fail");
        }
      });
      savedBox.append(el("cluster", h("span", {}, `${words}: ${c.n_genes} genes, ${c.n_sig} significant`), rm));
    }
  };
  drawSaved();
  cmp.addEventListener("click", async () => {
    const errs = groupErrors(samples, parseSampleList(aIn.value), parseSampleList(bIn.value));
    if (errs.length) { toast(errs.join("; "), "hold"); return; }
    try {
      const r = await api("/api/genomics/rna/compare", {
        method: "POST",
        body: { dataset_id: ds.id, group_a: parseSampleList(aIn.value), group_b: parseSampleList(bIn.value) },
      });
      const t = el("table");
      t.append(el("tr", ...["Gene", "log2FC", "p", "padj", ""].map((x) => h("th", { scope: "col" }, x))));
      for (const row of r.rows.slice(0, 50)) {
        t.append(el("tr",
          h("td", { class: "mono" }, row.gene),
          h("td", { class: "num" }, fmtFc(row.log2fc)),
          h("td", { class: "num" }, fmtP(row.pvalue)),
          h("td", { class: "num" }, fmtP(row.padj)),
          h("td", {}, rnaSignificant(row) ? badge("sig", "pass") : "")));
      }
      cmpOut.replaceChildren(
        h("div", { class: "muted" }, `${r.n_genes} genes, ${r.n_sig} significant (padj<0.05, |log2FC|>=1)`),
        t);
      shown = r.comparison_id;
      saved.unshift({ id: r.comparison_id, group_a: parseSampleList(aIn.value),
        group_b: parseSampleList(bIn.value), n_genes: r.n_genes, n_sig: r.n_sig });
      drawSaved();
    } catch (e) {
      toast(e.message || "comparison failed", "fail");
    }
  });
  const dl = h("button", { class: "btn btn-quiet", type: "button" }, "Export CSV");
  dl.addEventListener("click", () => {
    const lines = [["gene", "mean", "min", "max"].join(",")];
    for (const r of d.top) lines.push([r.gene, r.mean, r.min, r.max].map(csvEscape).join(","));
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv" });
    const a = h("a", { href: URL.createObjectURL(blob), download: `rna-${ds.id}-top.csv` });
    a.click();
    URL.revokeObjectURL(a.href);
  });
  const delSet = h("button", { class: "btn btn-danger g-rna-delete", type: "button", "aria-label": `Delete ${ds.name}` }, "Delete dataset");
  delSet.addEventListener("click", async () => {
    const yes = await ui.confirmDialog({
      title: `Delete ${ds.name}?`,
      body: "This RNA dataset and every comparison made from it are deleted for good. "
        + "Your other genomic files stay. This cannot be undone.",
      confirmText: "Delete dataset", danger: true,
    });
    if (!yes) return;
    try {
      await api(`/api/genomics/rna/datasets/${ds.id}`, { method: "DELETE" });
      host.replaceChildren();
      toast("RNA dataset deleted", "pass");
      await refreshRna();
    } catch (e) {
      toast(e.message || "The dataset could not be deleted", "fail");
    }
  });
  host.replaceChildren(
    el("cluster", h("h3", {}, ds.name), dl, delSet),
    el("cluster", field("Group A (control)", aIn), field("Group B (treated)", bIn), cmp),
    el("stack", h("h4", {}, `Top genes by mean ${ds.units}`), top),
    cmpOut,
    savedBox);
}

// "ctrl1, ctrl2 with tx1, tx2": how a saved comparison is named on the page.
function comparisonWords(c) {
  const names = (list) => (Array.isArray(list) && list.length ? list.join(", ") : "group");
  return `of ${names(c.group_a)} with ${names(c.group_b)}`;
}

// ------------------------------------------------------------------ seq tools
function renderSeq() {
  const host = panels.seq; // panel itself carries .g-seq (F-ORCH-2 crash was querySelector -> null)
  if (host.children.length) return;
  const ta = h("textarea", { class: "textarea mono", rows: "6", placeholder: "Paste a DNA sequence (ACGTN, up to 2 MB)", "aria-label": "Sequence" });
  const out = el("stack g-seq-out");
  const run = (tool, extra = {}) => async () => {
    const seq = ta.value;
    if (!seq.trim()) { toast("Paste a sequence first", "hold"); return; }
    try {
      const d = await api("/api/genomics/seq", { method: "POST", body: { tool, sequence: seq, ...extra } });
      renderSeqOut(out, tool, d);
    } catch (e) {
      toast(e.message || "sequence tool failed", "fail");
    }
  };
  const frame = select([["1", "frame 1"], ["2", "frame 2"], ["3", "frame 3"], ["-1", "frame -1"], ["-2", "frame -2"], ["-3", "frame -3"]], "1");
  const minAa = h("input", { type: "number", class: "input", value: "30", min: "1" });
  const btns = el("cluster",
    h("button", { class: "btn", type: "button" }, "Reverse complement"),
    h("button", { class: "btn", type: "button" }, "GC content"),
    h("button", { class: "btn", type: "button" }, "Translate"),
    h("button", { class: "btn", type: "button" }, "6 frames"),
    h("button", { class: "btn", type: "button" }, "Find ORFs"),
    h("button", { class: "btn", type: "button" }, "Codon usage"));
  const b = btns.querySelectorAll("button");
  b[0].addEventListener("click", run("revcomp"));
  b[1].addEventListener("click", run("gc"));
  b[2].addEventListener("click", () => run("translate", { frame: Number(frame.value) })());
  b[3].addEventListener("click", run("six_frames"));
  b[4].addEventListener("click", () => run("orfs", { min_aa: Number(minAa.value) || 30 })());
  b[5].addEventListener("click", run("codon_usage"));
  host.replaceChildren(
    el("stack", ta,
      el("cluster", field("Frame (translate)", frame), field("Min aa (ORFs)", minAa), btns),
      out));
}

function renderSeqOut(out, tool, d) {
  if (tool === "revcomp" || tool === "translate") {
    out.replaceChildren(h("pre", { class: "mono g-pre" }, d.result || ""));
  } else if (tool === "gc") {
    out.replaceChildren(el("row", badge(gcPercent(d.gc), "run"),
      h("span", { class: "muted" }, `${d.length} bases`)));
  } else if (tool === "six_frames") {
    const pre = el("stack mono g-pre");
    for (const f of ["1", "2", "3", "-1", "-2", "-3"]) {
      pre.append(h("div", {}, `${f.padStart(2)}  ${d.frames[f]}`));
    }
    out.replaceChildren(pre);
  } else if (tool === "orfs") {
    const t = el("table");
    t.append(el("tr", ...["Frame", "Coords", "Length", "Protein (start)"].map((x) => h("th", { scope: "col" }, x))));
    for (const o of (d.orfs || []).slice(0, 50)) {
      t.append(el("tr",
        h("td", {}, orfLabel(o)),
        h("td", { class: "mono" }, o.nt_coords),
        h("td", { class: "num" }, `${o.length_aa}aa`),
        h("td", { class: "mono" }, o.aa.slice(0, 40) + (o.aa.length > 40 ? "…" : ""))));
    }
    out.replaceChildren((d.orfs || []).length ? t : emptyState("No ORFs", "Try a longer sequence or a smaller minimum length."));
  } else if (tool === "codon_usage") {
    const rows = Object.entries(d.counts).sort((x, y) => y[1] - x[1]).slice(0, 32);
    const t = el("table");
    t.append(el("tr", ...["Codon", "Count"].map((x) => h("th", { scope: "col" }, x))));
    for (const [codon, n] of rows) t.append(el("tr", h("td", { class: "mono" }, codon), h("td", { class: "num" }, String(n))));
    out.replaceChildren(
      el("row", h("span", { class: "muted" }, `${d.total} codons`), badge(`GC3 ${gcPercent(d.gc3)}`, "run")), t);
  }
}

// ------------------------------------------------------------------ mount
function ensureCss() {
  if (!document.head) return;
  const href = "/static/lanes/genomics/page.css";
  for (const link of document.head.querySelectorAll("link")) {
    if (link.getAttribute("href") === href) return;
  }
  document.head.append(h("link", { rel: "stylesheet", href }));
}

// Plain-word gloss for the rollout rows the server owns. The server text is
// shown unchanged; the gloss only says what each line is about.
const ROW_GLOSS = {
  "MinION integration": "the DNA sequencing device",
  "DNA models": "the AI models that read DNA",
  "Dedicated GPU serving": "the computer hardware that runs those models",
};

function rollout(value, message) {
  const section = h("section", { class: "card g-availability", "aria-label": "Genomics rollout status" });
  const body = el("card-body stack",
    el("cluster", h("h2", {}, value?.title || "Genomics AI workflows"), badge("Coming soon", "hold")),
    h("p", {}, message || value.description));
  if (value) {
    const rows = h("dl", { class: "g-rollout-rows" });
    for (const row of value.rows || []) {
      const gloss = ROW_GLOSS[row.label];
      rows.append(el("g-rollout-row",
        h("dt", {}, row.label, gloss ? h("span", { class: "g-gloss muted" }, ` (${gloss})`) : null),
        h("dd", {}, row.value)));
    }
    body.append(h("h3", { class: "g-sub" }, "What still has to be set up"), rows,
      h("p", { class: "muted" }, value.source),
      h("h3", { class: "g-sub" }, "Already have a genetic test report?"),
      h("p", {}, value.report_custody?.description || "Report custody is separate from future genomic analysis."));
  }
  body.append(el("cluster", h("a", { class: "btn", href: "/app/records", "data-nav": "" }, "Open Records")));
  section.append(body);
  return section;
}

// The page always opens with its name and one plain sentence about its state.
function intro() {
  return el("page-head g-intro",
    h("h1", {}, "DNA/RNA Engine"),
    h("p", { class: "sub" },
      "DNA and RNA analysis is not switched on yet. You cannot upload or analyse genetic files here for now, and nothing is running in the background."));
}

function buildLayout(el2) {
  const head = el("page-head",
    h("h2", {}, "DNA / RNA Engine"),
    h("p", { class: "muted" }, "Variants, pharmacogenomics, RNA expression and sequence tools — synthetic data only"));
  const tabs = el("g-tabs");
  panels = {
    variants: el("stack g-panel",
      el("g-files"),
      el("cluster g-filters"),
      el("g-vtable-host"),
      el("g-count")),
    pgx: el("stack g-panel g-pgx"),
    rna: el("stack g-panel g-rna"),
    seq: el("stack g-panel g-seq"),
  };
  el2.append(head, tabs, panels.variants, panels.pgx, panels.rna, panels.seq);
  renderTabs();
  renderVariants();
  renderSeq();
  showPanel(state.tab);
}

export default {
  async mount(el2, ctx) {
    const version = ++mountVersion;
    root = el2;
    ensureCss();
    el2.classList.add("lane-genomics");
    el2.replaceChildren(intro(), rollout(null, "Checking rollout status. Genomic processing remains unavailable."));
    try {
      const value = await api("/api/genomics/availability");
      if (version !== mountVersion || root !== el2) return;
      if (!value || value.status !== "coming_soon" || value.available !== false || !Array.isArray(value.rows)) {
        el2.replaceChildren(intro(), rollout(null, "Availability status is unavailable. Genomic processing remains disabled."));
        return;
      }
      el2.replaceChildren(intro(), rollout(value));
      if (value.legacy_tools_enabled === true) {
        // Explicit server-owned dev/test capability ONLY; no DNA-model serving
        // readiness is implied by these deterministic synthetic test tools.
        el2.append(el("g-devnote",
          badge("Test server only", "run"),
          h("p", { class: "muted" }, "Nonproduction legacy tools — synthetic fixtures only. DNA models are not serving. "
            + "Everything below this line is hidden on the production server.")));
        buildLayout(el2);
      }
    } catch (error) {
      if (version !== mountVersion || root !== el2) return;
      el2.replaceChildren(intro(), rollout(null, "Availability status is unavailable. Genomic processing remains disabled."));
    }
  },
  unmount() {
    ++mountVersion;
    if (root) {
      root.replaceChildren();
      root.classList.remove("lane-genomics");
    }
    root = null;
    panels = {};
    state.cache = null;
  },
};