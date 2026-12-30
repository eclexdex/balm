// Genomics page MOUNT smoke tests on the browser-strict kit DOM stub
// (F-ORCH-2/QG-R11 lesson: NO lane-local lenient stub — import
// tests/js/kit/domstub.mjs; its querySelector sees DESCENDANTS only, exactly
// like a real DOM, so the self-querySelector crash throws here).
// Run: node --test tests/js/genomics/
import { test } from "node:test";
import assert from "node:assert/strict";
import { installDom, StubNode } from "../kit/domstub.mjs";

installDom();
const page = (await import("../../../static/lanes/genomics/page.js")).default;

const VARIANT = {
  id: "v1", gene: "CYP2C19", chrom: "10", pos: 96541616, ref: "G", alt: "A",
  zygosity: "het", significance: "VUS", vaf: 0.5, impact: "MODERATE",
  annotation: { significance: "VUS" }, depth: 30, hgvs_c: null, hgvs_p: null,
};

function installFetch({ variants = [], total = 0, pgx404 = true, datasets = [] } = {}) {
  globalThis.fetch = async (path, init = {}) => {
    const p = String(path);
    // Explicit nonproduction capability; missing/false/error defaults are
    // covered separately in availability.test.mjs and must remain closed.
    if (p === "/api/genomics/availability") return ok({
      status: "coming_soon", available: false, legacy_tools_enabled: true,
      title: "Genomics AI workflows", description: "Synthetic nonproduction tools only.",
      rows: [{ label: "DNA models", value: "Cataloged, not serving" }],
      source: "Synthetic fixture; not live telemetry", report_custody: {},
    });
    if (p.startsWith("/api/genomics/files")) return ok({ files: [] });
    if (p.startsWith("/api/genomics/variants")) return ok({ variants, total });
    if (p.startsWith("/api/genomics/pgx") && pgx404) {
      return { ok: false, status: 404, json: async () => ({ ok: false, error: { code: "not_found", message: "none" } }), blob: async () => new Blob([]) };
    }
    const m = p.match(/^\/api\/genomics\/rna\/datasets\/([^?]+)/);
    if (m) {
      const ds = datasets.find((d) => String(d.id) === String(m[1]));
      return ok({
        set: { samples: ds.samples },
        top: [{ gene: "TP53", mean: 12.5, min: 1.2, max: 40.1 }],
      });
    }
    if (p.startsWith("/api/genomics/rna/datasets")) return ok({ datasets });
    throw new Error(`unexpected fetch: ${p}`);
  };
  function ok(data) {
    return { ok: true, status: 200, json: async () => ({ ok: true, data }), blob: async () => new Blob([]) };
  }
}

const settle = () => new Promise((r) => setTimeout(r, 10));

async function mounted({ variants = [], total = 0, datasets = [] } = {}) {
  page.unmount(); // reset module state (root/panels/cache) like the real router
  installFetch({ variants, total, datasets });
  const el = new StubNode("div");
  await page.mount(el, {
    api: async () => { throw new Error("unused"); }, upload: async () => [],
    nav: () => {}, user: { display_name: "Syn Member" }, route: "genomics", params: {},
  });
  await settle();
  await settle();
  return el;
}

function tabBtn(el, label) {
  const b = el.querySelectorAll("button.tab").find((x) => x.textContent === label);
  assert.ok(b, `tab ${label} rendered`);
  return b;
}

function walkStyleFree(node) {
  assert.equal(node.hasAttribute("style"), false, "style attribute found (CSP breach)");
  for (const c of node.childNodes) if (c.nodeType === 1) walkStyleFree(c);
}

test("F-ORCH-2/QG-R11 pin: fresh-account mount renders all four panels without throwing", async () => {
  const el = await mounted();
  assert.ok(el.classList.contains("lane-genomics"));
  assert.ok(el.querySelectorAll("h2").some((node) => node.textContent.includes("DNA / RNA Engine")));
  // seq tools panel — the exact renderSeq() crash path (panels.seq carries .g-seq itself)
  assert.ok(el.querySelector("textarea"), "seq textarea rendered");
  assert.ok(el.querySelector(".g-vtable"), "variants table host rendered");
  for (const label of ["Variants", "Pharmacogenomics", "RNA", "Sequence tools"]) tabBtn(el, label);
});

test("PGx tab renders the honest empty state on a fresh account", async () => {
  const el = await mounted();
  tabBtn(el, "Pharmacogenomics").click();
  await settle();
  await settle();
  assert.ok(el.querySelector(".g-pgx").textContent.includes("No report yet"));
});

test("RNA tab renders the honest empty state on a fresh account", async () => {
  const el = await mounted();
  tabBtn(el, "RNA").click();
  await settle();
  await settle();
  assert.ok(el.querySelector(".g-rna").textContent.includes("No RNA datasets"));
  assert.ok(el.querySelector(".g-rna-detail"), "rna detail host exists");
});

test("variant rows draw; QG-R12 pin: no style= attributes anywhere in the tree", async () => {
  const el = await mounted({ variants: [VARIANT], total: 1 });
  const rows = el.querySelectorAll(".g-vrow");
  assert.equal(rows.length, 1);
  assert.ok(rows[0].textContent.includes("CYP2C19"));
  assert.ok(rows[0].textContent.includes("10:96541616"));
  walkStyleFree(el);
  // pads get their height through the CSSOM (allowed), not attributes
  const pads = el.querySelectorAll(".g-pad");
  assert.equal(pads.length, 2);
  for (const p of pads) assert.equal(p.style.height, "0px");
});

test("unmount clears the root; remount renders the seq tools again", async () => {
  const el = await mounted();
  page.unmount();
  assert.equal(el.childNodes.length, 0);
  page.mount(el, {
    api: async () => { throw new Error("unused"); }, upload: async () => [],
    nav: () => {}, user: { display_name: "Syn Member" }, route: "genomics", params: {},
  });
  await settle();
  await settle();
  assert.ok(el.querySelector("textarea"), "seq tools re-rendered after remount");
});

test("openRnaSet guard: detail host is recreated when missing (no null deref)", async () => {
  const ds = { id: "ds1", name: "syn-matrix", n_genes: 10, n_samples: 4, units: "TPM", samples: ["s1", "s2", "s3", "s4"] };
  const el = await mounted({ datasets: [ds] });
  tabBtn(el, "RNA").click();
  await settle();
  await settle();
  // simulate a re-render race: the detail host vanished before the click lands
  el.querySelector(".g-rna-detail").remove();
  const btn = el.querySelectorAll("button").find((b) => b.textContent.includes("syn-matrix"));
  assert.ok(btn, "dataset button rendered");
  btn.click();
  await settle();
  await settle();
  const detail = el.querySelector(".g-rna-detail");
  assert.ok(detail, "detail host recreated by the guard");
  assert.ok(detail.textContent.includes("Top genes by mean TPM"), "detail content rendered");
  assert.ok(detail.textContent.includes("TP53"), "top-gene row rendered");
});

// ------------------------------------------------------- deleting (SECFIX-B2)
// An RNA dataset, a saved comparison and a pharmacogenomics report can each be
// deleted from the page, behind a confirmation that says what goes, what stays
// and that it cannot be undone.
const { ui } = await import("../../../static/kit/balm.js");

async function withConfirm(answer, fn) {
  const asked = [];
  const orig = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return answer; };
  try { await fn(); } finally { ui.confirmDialog = orig; }
  return asked;
}

const REPORT = {
  table_version: "pgx-table-1", actionable: ["CYP2C19"], disclaimer: "Not medical advice.",
  genes: [{ gene: "CYP2C19", diplotype: "*1/*2", phenotype: "Intermediate metabolizer",
    activity_score: 1, guidance: "Synthetic guidance.", ambiguous: false, notes: [] }],
};
const DATASET = { id: "ds1", name: "syn-matrix", n_genes: 10, n_samples: 4, units: "TPM", samples: ["s1", "s2", "s3", "s4"] };
const COMPARISON = { id: "gc_1", set_id: "ds1", group_a: ["s1", "s2"], group_b: ["s3", "s4"], n_genes: 10, n_sig: 2 };

/** A page with one RNA dataset (one saved comparison) and one PGx report; every
 *  request is recorded, and what was deleted is gone from later answers. */
async function mountedWithData() {
  page.unmount();
  const calls = [];
  const world = { report: REPORT, datasets: [DATASET], comparisons: [COMPARISON] };
  const ok = (data) => ({ ok: true, status: 200, json: async () => ({ ok: true, data }), blob: async () => new Blob([]) });
  const missing = () => ({ ok: false, status: 404, json: async () => ({ ok: false, error: { code: "not_found", message: "none" } }), blob: async () => new Blob([]) });
  globalThis.fetch = async (path, init = {}) => {
    const p = String(path);
    const method = (init.method || "GET").toUpperCase();
    calls.push({ method, path: p });
    if (p === "/api/genomics/availability") return ok({
      status: "coming_soon", available: false, legacy_tools_enabled: true, title: "Genomics AI workflows",
      description: "Synthetic nonproduction tools only.", rows: [], source: "Synthetic fixture", report_custody: {} });
    if (p.startsWith("/api/genomics/files")) return ok({ files: [] });
    if (p.startsWith("/api/genomics/variants")) return ok({ variants: [], total: 0 });
    if (p === "/api/genomics/pgx" && method === "DELETE") { world.report = null; return ok({ deleted: 1 }); }
    if (p === "/api/genomics/pgx") return world.report ? ok({ report_id: "gp_1", created: "2026-11-10", report: world.report }) : missing();
    if (p === "/api/genomics/rna/comparisons/gc_1" && method === "DELETE") { world.comparisons = []; return ok({ deleted: "gc_1" }); }
    if (p === "/api/genomics/rna/datasets/ds1" && method === "DELETE") { world.datasets = []; return ok({ deleted: "ds1", comparisons_deleted: 1 }); }
    if (p === "/api/genomics/rna/datasets/ds1") return ok({
      set: { samples: DATASET.samples }, top: [{ gene: "TP53", mean: 12.5, min: 1.2, max: 40.1 }],
      comparisons: world.comparisons });
    if (p === "/api/genomics/rna/datasets") return ok({ datasets: world.datasets });
    throw new Error(`unexpected fetch: ${method} ${p}`);
  };
  const el = new StubNode("div");
  await page.mount(el, {
    api: async () => { throw new Error("unused"); }, upload: async () => [],
    nav: () => {}, user: { display_name: "Syn Member" }, route: "genomics", params: {},
  });
  await settle();
  await settle();
  return { el, calls, deletes: () => calls.filter((c) => c.method === "DELETE").map((c) => c.path) };
}

async function openDataset(el) {
  tabBtn(el, "RNA").click();
  await settle();
  await settle();
  el.querySelectorAll("button").find((b) => b.textContent.includes("syn-matrix")).click();
  await settle();
  await settle();
  return el.querySelector(".g-rna-detail");
}

function button(node, label) {
  const b = node.querySelectorAll("button").find((x) => x.textContent === label);
  assert.ok(b, `button "${label}" rendered`);
  return b;
}

test("PGx report: Delete asks first, then removes every stored report", async () => {
  const { el, deletes } = await mountedWithData();
  tabBtn(el, "Pharmacogenomics").click();
  await settle();
  await settle();
  const panel = el.querySelector(".g-pgx");
  assert.ok(panel.textContent.includes("Intermediate metabolizer"), "the report is shown");
  const refused = await withConfirm(false, async () => { button(panel, "Delete report").click(); await settle(); });
  assert.equal(refused.length, 1);
  assert.deepEqual(deletes(), [], "saying no deletes nothing");
  const asked = await withConfirm(true, async () => { button(panel, "Delete report").click(); await settle(); await settle(); });
  assert.equal(asked[0].title, "Delete your pharmacogenomics report?");
  assert.match(asked[0].body, /deleted for good, with any earlier ones/);
  assert.match(asked[0].body, /genomic files and their variants stay/);
  assert.match(asked[0].body, /This cannot be undone\.$/);
  assert.ok(asked[0].danger);
  assert.equal(asked[0].confirmText, "Delete report");
  assert.deepEqual(deletes(), ["/api/genomics/pgx"]);
  assert.ok(el.querySelector(".g-pgx").textContent.includes("No report yet"), "back to the empty state");
  assert.equal(el.querySelector(".g-pgx-delete"), null, "nothing to delete any more");
});

test("PGx: no Delete is offered when there is no report", async () => {
  const el = await mounted();
  tabBtn(el, "Pharmacogenomics").click();
  await settle();
  await settle();
  assert.equal(el.querySelector(".g-pgx-delete"), null);
});

test("RNA comparison: a saved comparison is listed and its Delete asks first", async () => {
  const { el, deletes } = await mountedWithData();
  const detail = await openDataset(el);
  const saved = detail.querySelector(".g-rna-saved");
  assert.ok(saved.textContent.includes("Saved comparisons"));
  assert.ok(saved.textContent.includes("of s1, s2 with s3, s4: 10 genes, 2 significant"));
  const rm = button(saved, "Delete");
  assert.equal(rm.getAttribute("aria-label"), "Delete the comparison of s1, s2 with s3, s4");
  const refused = await withConfirm(false, async () => { rm.click(); await settle(); });
  assert.equal(refused.length, 1);
  assert.deepEqual(deletes(), [], "saying no deletes nothing");
  const asked = await withConfirm(true, async () => { rm.click(); await settle(); await settle(); });
  assert.equal(asked[0].title, "Delete this comparison?");
  assert.match(asked[0].body, /The saved comparison of s1, s2 with s3, s4 is deleted for good/);
  assert.match(asked[0].body, /The dataset itself stays\. This cannot be undone\.$/);
  assert.ok(asked[0].danger);
  assert.deepEqual(deletes(), ["/api/genomics/rna/comparisons/gc_1"]);
  assert.ok(!detail.querySelector(".g-rna-saved").textContent.includes("Saved comparisons"), "the list is empty again");
  assert.ok(detail.textContent.includes("Top genes by mean TPM"), "the dataset is still open");
});

test("RNA dataset: Delete asks first, then removes the dataset and its comparisons", async () => {
  const { el, deletes } = await mountedWithData();
  const detail = await openDataset(el);
  const del = button(detail, "Delete dataset");
  assert.equal(del.getAttribute("aria-label"), "Delete syn-matrix");
  const refused = await withConfirm(false, async () => { del.click(); await settle(); });
  assert.equal(refused.length, 1);
  assert.deepEqual(deletes(), [], "saying no deletes nothing");
  const asked = await withConfirm(true, async () => { del.click(); await settle(); await settle(); });
  assert.equal(asked[0].title, "Delete syn-matrix?");
  assert.match(asked[0].body, /This RNA dataset and every comparison made from it are deleted for good/);
  assert.match(asked[0].body, /Your other genomic files stay\. This cannot be undone\.$/);
  assert.ok(asked[0].danger);
  assert.equal(asked[0].confirmText, "Delete dataset");
  assert.deepEqual(deletes(), ["/api/genomics/rna/datasets/ds1"]);
  assert.ok(el.querySelector(".g-rna").textContent.includes("No RNA datasets"), "the list shows none");
  assert.ok(!el.querySelector(".g-rna").textContent.includes("Top genes by mean"), "the open detail is closed");
  walkStyleFree(el);
});
