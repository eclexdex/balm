// Labs page tests: structural contract checks + REAL mount smoke tests on the
// browser-strict kit DOM stub (F-LOOK-1/F-ORCH-1 lesson: NO lane-local lenient
// stub — import tests/js/kit/domstub.mjs; a real DOM has no el.clear(), and
// kit h() refuses on* attributes, so either bug throws here).
// Run: node --test tests/js/labs/
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { installDom, StubNode } from "../kit/domstub.mjs";
import { h, ui } from "../../../static/kit/balm.js";

const here = dirname(fileURLToPath(import.meta.url));
const src = readFileSync(join(here, "../../../static/lanes/labs/page.js"), "utf8");
const css = readFileSync(join(here, "../../../static/lanes/labs/page.css"), "utf8");
const viz = readFileSync(join(here, "../../../static/lanes/labs/viz.js"), "utf8");

installDom();
const page = (await import("../../../static/lanes/labs/page.js")).default;

const SUMMARY = {
  latest_panel_date: "2026-10-01", analytes_tracked: 0,
  out_of_range: 0, in_range: 0, not_compared: 0, needs_confirmation: 0,
};
const FACT = {
  fact_id: "f1", group: "CBC", panel: "Complete Blood Count", name: "Hemoglobin",
  loinc: "718-7", canonical_value: 14.2, canonical_unit: "g/dL",
  range_low: 12, range_high: 16, range_text: null, flag: "", needs_confirm: false,
  range_unit: "g/dL", compared: "range",   // as the server sends a value it compared with its range
  delta: null, collected: "2026-10-01", qual: null, value_raw: "14.2", unit_raw: "g/dL",
};
// qualitative facts render no svg (viz: chart() returns "" for qualitative series),
// so the detail view stays inside the strict stub's surface for the explain test.
const QUAL_FACT = { ...FACT, canonical_value: null, canonical_unit: null, qual: "positive", value_raw: "positive",
  compared: "not_number" };

const fetches = [];
function installFetch(routes) {
  fetches.length = 0;
  globalThis.fetch = async (path, init = {}) => {
    const p = String(path).split("?")[0];
    fetches.push({ path: p, method: (init.method || "GET").toUpperCase(),
      body: init.body ? JSON.parse(init.body) : null });
    const key = `${(init.method || "GET").toUpperCase()} ${p}`;
    const entry = Object.prototype.hasOwnProperty.call(routes, key) ? routes[key]
      : Object.prototype.hasOwnProperty.call(routes, p) ? routes[p] : undefined;
    if (entry === undefined) throw new Error(`unexpected fetch: ${path}`);
    if (entry && typeof entry === "object" && entry.__err) {
      return {
        ok: false, status: entry.status || 500,
        json: async () => ({ ok: false, error: { code: entry.code || "internal", message: entry.message || "err" } }),
        blob: async () => new Blob([]),
      };
    }
    return {
      ok: true, status: 200,
      json: async () => ({ ok: true, data: entry }),
      blob: async () => new Blob(["{}"]),
    };
  };
}

function makeCtx({ routes = {}, results = [], summary = SUMMARY, queue = [],
  reports = [], upload = null } = {}) {
  installFetch({
    "/api/auth/session": { user: { id: "u1", email: "syn@example.test", display_name: "Syn Member", role: "member" }, csrf: "t" },
    "/api/labs/summary": summary,
    "/api/labs/results": results,
    "/api/labs/confirm-queue": queue,
    "/api/labs/reports": reports,
    "/api/labs/fhir": {},
    ...routes,
  });
  return {
    api: async () => { throw new Error("ctx.api unused by labs page"); },
    upload: upload || (async () => []),
    h, ui,
    user: { display_name: "Syn Member" },
    route: "labs", params: {}, nav: () => {},
  };
}

const settle = () => new Promise((r) => setTimeout(r, 5));

async function mounted({ results = [], routes = {}, summary, queue, reports, upload } = {}) {
  page.unmount(); // reset module state (root/pollTimers) like the real router
  const ctx = makeCtx({ results, routes, summary, queue, reports, upload });
  const el = new StubNode("div");
  await page.mount(el, ctx);
  await settle();
  return { el, ctx };
}

// ---------------------------------------------------------------- structure
test("page.js exports the §7 module shape", () => {
  assert.match(src, /export default \{/);
  assert.match(src, /mount\(el, ctx\)/);
  assert.match(src, /unmount\(\)/);
});

test("page.js imports the kit RELATIVELY (node-resolvable), viz relatively", () => {
  assert.match(src, /from "\.\.\/\.\.\/kit\/balm\.js"/);
  assert.match(src, /from "\.\/viz\.js"/);
});

test("page.js wires events with addEventListener — no on* attributes (h() refuses them)", () => {
  assert.equal(/on(click|keydown|change|input|submit)\s*:/.test(src), false);
  assert.match(src, /addEventListener/);
});

test("page.js never calls a DOM element's .clear() (F-ORCH-1)", () => {
  assert.equal(/\.clear\(\)/.test(src), false);
});

test("page.js routes AI output through aiDraft", () => {
  assert.match(src, /ui\.aiDraft\(/);
  assert.match(src, /ai-draft/);
});

test("page.js surfaces a visible degraded state, never silence", () => {
  assert.match(src, /degraded/);
  assert.match(src, /ai_unavailable/);
  assert.match(src, /consent_required/);
});

test("page.js polls job progress for per-file status", () => {
  assert.match(src, /\/api\/labs\/jobs\//);
  assert.match(src, /needs_review/);
  assert.match(src, /Retry/);
});

test("page.js offers confirm + correct paths on the queue", () => {
  assert.match(src, /facts\/.*\/confirm/);
  assert.match(src, /"confirm"/);
  assert.match(src, /"correct"/);
});

test("page.js keyboard access: rows focusable and Enter-activatable", () => {
  assert.match(src, /tabindex: "0"/);
  assert.match(src, /Enter/);
});

test("page.js has table fallback next to the chart", () => {
  assert.match(src, /Table view/);
  assert.match(src, /tableRows/);
});

test("viz.js is DOM-free (no document/window usage)", () => {
  assert.equal(/(document|window)\./.test(viz), false);
});

test("viz chart points are keyboard focusable with roles", () => {
  assert.match(viz, /tabindex="0"/);
  assert.match(viz, /role="button"/);
  assert.match(viz, /aria-label=/);
});

test("page.css is scoped under .lane-labs", () => {
  for (const line of css.split("\n")) {
    const t = line.trim();
    if (t.startsWith("@media") || t.startsWith("}") || !t.includes("{")) continue;
    assert.ok(t.startsWith(".lane-labs"), `unscoped rule: ${t}`);
  }
});

test("no inline style attributes in generated markup (CSP style-src 'self')", () => {
  assert.equal(/style="/.test(src), false);
  assert.equal(/style="/.test(viz), false);
  assert.equal(/style="/.test(css), false);
});

test("css respects reduced motion", () => {
  assert.match(css, /prefers-reduced-motion/);
});

test("chart svg carries a viewBox for responsive scaling", () => {
  assert.match(viz, /viewBox=/);
});

// ------------------------------------------------------------ mount smoke
test("F-ORCH-1 pin: mount on a fresh account renders without throwing (real DOM has no el.clear)", async () => {
  const { el } = await mounted();
  assert.ok(el.classList.contains("lane-labs"));
  const h1 = el.querySelector("h1");
  assert.ok(h1, "page head rendered");
  assert.equal(h1.textContent, "Labs");
});

const visible = (n) => !n.hasAttribute("hidden");
const btnOf = (el, text) => el.querySelectorAll("button").find((b) => b.textContent === text
  && !(b.closest("#labs-actions") && b.closest("#labs-actions").hasAttribute("hidden")));

test("fresh account: says what the card is for and offers the two first steps", async () => {
  const { el } = await mounted();
  assert.match(el.querySelector(".lane-labs-intro").textContent,
    /Upload a lab report \(a PDF, a photo or a spreadsheet export\) or type results in by hand/);
  const empty = el.querySelector(".empty");
  assert.ok(empty.textContent.includes("No lab results yet"), "empty state present");
  assert.deepEqual(empty.querySelectorAll("button").map((b) => b.textContent),
    ["Upload a lab report", "Add results by hand"]);
  // nothing tracked: no chips, and never "all in range" about nothing
  const chips = el.querySelector("#labs-chips");
  assert.equal(chips.textContent, "");
  assert.equal(visible(chips), false);
  // no bare empty boxes: every empty section is hidden
  // the two first steps are on screen once (in the empty state), not twice
  assert.equal(el.querySelectorAll("button").filter((b) => b.textContent === "Upload a lab report"
    && !b.closest("#labs-actions")).length, 1);
  for (const id of ["#labs-manual", "#labs-confirm", "#labs-detail", "#labs-reports", "#labs-downloads", "#labs-actions"]) {
    assert.equal(visible(el.querySelector(id)), false, `${id} hidden while empty`);
  }
  for (const word of ["analyte", "panel", "FHIR download", "voter", "LOINC"]) {
    assert.ok(!el.textContent.includes(word), `page says "${word}"`);
  }
});

test("mount wires header actions with addEventListener; downloads show once there are results", async () => {
  const { el } = await mounted({ results: [FACT], summary: { ...SUMMARY, analytes_tracked: 1, in_range: 1 } });
  assert.equal(visible(el.querySelector("#labs-downloads")), true);
  const csv = btnOf(el, "Download spreadsheet (CSV)");
  assert.ok(csv, "CSV button rendered");
  assert.doesNotThrow(() => csv.click()); // fetch stub serves /api/labs/results
  await settle();
  assert.ok(el.querySelectorAll("a").find((a) => a.textContent === "Download for another app (FHIR)"));
  const up = btnOf(el, "Upload a lab report");
  assert.ok(up);
  assert.doesNotThrow(() => up.click()); // pickFiles() — input.click() on the stub
  const chips = el.querySelector("#labs-chips").textContent;
  assert.ok(chips.includes("Latest results Oct 1, 2026"), chips);
  assert.ok(chips.includes("1 test tracked"), chips);
  assert.ok(chips.includes("All within the usual range"), chips);
});

test("results render rows with role=row and keyboard activation", async () => {
  const { el } = await mounted({ results: [FACT] });
  const rows = el.querySelectorAll(".row");
  assert.equal(rows.length, 2); // header row + one fact row
  assert.deepEqual(rows[0].querySelectorAll("span").map((x) => x.textContent),
    ["Test", "Result", "Usual range", "Status", "Change", "Date"]);
  const factRow = rows.find((r) => r.textContent.includes("Hemoglobin"));
  assert.ok(factRow, "fact row rendered");
  assert.equal(factRow.getAttribute("role"), "row");
  assert.ok(!factRow.textContent.includes("718-7"), "no code-system number beside the name");
  assert.ok(factRow.textContent.includes("14.2"));
  assert.ok(factRow.textContent.includes("In range"));
  assert.ok(factRow.textContent.includes("Oct 1, 2026"));
  assert.ok(factRow.hasAttribute("tabindex"));
});

test("statuses read as words: High, Very low, To check", async () => {
  const { el } = await mounted({ results: [
    { ...FACT, fact_id: "a", name: "Aaa", flag: "H", delta: { direction: "up", pct: 5 } },
    { ...FACT, fact_id: "b", name: "Bbb", flag: "LL", delta: { direction: "down", pct: -12.5 } },
    { ...FACT, fact_id: "c", name: "Ccc", flag: "", needs_confirm: true },
  ] });
  const text = (name) => el.querySelectorAll(".row").find((r) => r.textContent.includes(name)).textContent;
  assert.ok(text("Aaa").includes("High") && text("Aaa").includes("Up 5%"));
  assert.ok(text("Bbb").includes("Very low") && text("Bbb").includes("Down 12.5%"));
  assert.ok(text("Ccc").includes("To check"));
  for (const bad of ["crit", "confirm?", "abn", "↑", "ok"]) {
    assert.ok(!el.querySelector("#labs-results").textContent.includes(bad), bad);
  }
});

test("F-ORCH-1 pin: unmount clears the root via replaceChildren (no .clear call)", async () => {
  const { el } = await mounted({ results: [FACT] });
  page.unmount();
  assert.equal(el.childNodes.length, 0);
  assert.ok(!el.textContent);
});

test("remount after unmount renders a fresh page", async () => {
  const { el } = await mounted();
  page.unmount();
  page.mount(el, makeCtx());
  await settle();
  assert.ok(el.textContent.includes("Labs"));
});

test("summary failure surfaces the visible degraded banner (never silent)", async () => {
  const { el } = await mounted({
    routes: { "/api/labs/summary": { __err: true, code: "ai_unavailable", message: "gate down" } },
  });
  const deg = el.querySelector(".degraded");
  assert.ok(deg, "degraded banner rendered");
  assert.equal(deg.getAttribute("role"), "alert");
  assert.ok(deg.textContent.includes("The AI reader is unavailable"), "honest reason shown");
  assert.ok(!deg.textContent.includes("gate down"), "raw server text is not shown");
  assert.ok(!el.textContent.includes("Something went wrong"));
});

test("fresh account with NULL latest_panel_date mounts clean (real empty API shape, no false degrade)", async () => {
  const { el } = await mounted({
    summary: {
      latest_panel_date: null, analytes_tracked: 0,
      out_of_range: 0, needs_confirmation: 0,
    },
  });
  const chips = el.querySelector("#labs-chips");
  assert.equal(chips.textContent, "", "no chips about nothing");
  assert.ok(el.textContent.includes("No lab results yet"));
  assert.equal(el.querySelector(".degraded"), null,
    "a null summary date must NOT surface a false degraded banner");
});

test("explain flow appends the AI draft through the guarded card-body lookup", async () => {
  const { el } = await mounted({
    results: [QUAL_FACT],
    routes: {
      "/api/labs/analytes/CBC": { facts: [QUAL_FACT], unit: "g/dL" },
      "/api/labs/explain": {
        text: "Synthetic plain-language explanation.",
        model: "chat-model",
        citations: [{ pmid: "12345", title: "Synthetic study", journal: "J Synth", year: 2025 }],
      },
    },
  });
  const factRow = el.querySelectorAll(".row").find((r) => r.textContent.includes("Hemoglobin"));
  assert.ok(factRow, "fact row rendered");
  factRow.click(); // -> showAnalyte("CBC")
  await settle();
  const explainBtn = el.querySelectorAll("button")
    .find((b) => b.textContent.includes("Explain this"));
  assert.ok(explainBtn, "explain button rendered in detail");
  explainBtn.click(); // -> explain(FACT): guarded append + POST /api/labs/explain
  await settle();
  const detail = el.querySelector("#labs-detail");
  const draft = detail.querySelector(".ai-draft");
  assert.ok(draft, "AI draft appended inside the detail card-body");
  assert.ok(draft.textContent.includes("AI draft"), "aiDraft labelling applied");
  assert.ok(draft.textContent.includes("Synthetic plain-language explanation."), "explanation text rendered");
  assert.ok(draft.textContent.includes("Model: chat-model"), "model line rendered");
  assert.ok(draft.textContent.includes("PMID 12345"), "citation rendered");
});

// ------------------------------------------------------- function: flows
const QUEUE_ITEM = { ...FACT, fact_id: "q1", name: "Sodium", value_raw: "140", unit_raw: "mmol/L",
  needs_confirm: true, collected: "2026-10-01",
  confirm_reasons: ["ai_unavailable_single_voter", "single_voter", "unit_missing"],
  candidates: [{ voter: "parser", value: "140", unit: "mmol/L" }, { voter: "model", value: "146", unit: "mmol/L" }] };

test("values to check: plain reasons, the two readings, confirm and correct", async () => {
  const { el } = await mounted({ queue: [QUEUE_ITEM],
    routes: { "POST /api/labs/facts/q1/confirm": { ...QUEUE_ITEM, needs_confirm: false } } });
  const box = el.querySelector("#labs-confirm");
  assert.equal(visible(box), true);
  assert.ok(box.textContent.includes("Please check this value"));
  assert.ok(box.textContent.includes("Nothing is accepted without you."));
  assert.ok(box.textContent.includes("Why: It was read once only, with no second check; no unit was found."));
  assert.ok(box.textContent.includes("The two readings:"));
  for (const raw of ["single_voter", "ai_unavailable", "unit_missing", "parser:", "model:", "voter"]) {
    assert.ok(!box.textContent.includes(raw), `queue says "${raw}"`);
  }
  btnOf(box, "It is correct").click();
  await settle();
  let post = fetches.find((f) => f.method === "POST" && f.path === "/api/labs/facts/q1/confirm");
  assert.deepEqual(post.body, { action: "confirm" });
  fetches.length = 0;
  const fix = el.querySelector(".lane-labs-fix");
  fix.value = "141";
  btnOf(el.querySelector("#labs-confirm"), "Save correction").click();
  await settle();
  post = fetches.find((f) => f.method === "POST" && f.path === "/api/labs/facts/q1/confirm");
  assert.deepEqual(post.body, { action: "correct", value: "141" });
});

test("add results by hand: opens a form, validates in words, POSTs /manual", async () => {
  const { el } = await mounted({ routes: { "POST /api/labs/manual": { report_id: "r9", facts: 2 } } });
  btnOf(el, "Add results by hand").click();
  const box = el.querySelector("#labs-manual");
  assert.equal(visible(box), true);
  const form = box.querySelector("form");
  assert.ok(form.textContent.includes("Date the sample was taken"));
  assert.match(el.querySelector("#labs-manual-date").value, /^\d{4}-\d{2}-\d{2}$/);
  const inputs = () => form.querySelectorAll(".lane-labs-manualrow").map((r) => r.querySelectorAll("input"));
  assert.equal(inputs().length, 4);
  form.dispatch("submit");
  await settle();
  assert.equal(form.querySelector(".form-error").textContent,
    "Enter at least one test name and its result.");
  inputs()[0][0].value = "Glucose";
  form.dispatch("submit");
  await settle();
  assert.equal(form.querySelector(".form-error").textContent, "Enter the result for Glucose.");
  assert.equal(fetches.filter((f) => f.path === "/api/labs/manual").length, 0);
  inputs()[0][1].value = "102";
  inputs()[0][2].value = "mg/dL";
  btnOf(form, "Add another row").click();
  assert.equal(inputs().length, 5);
  inputs()[4][0].value = "Sodium";
  inputs()[4][1].value = "140";
  el.querySelector("#labs-manual-date").value = "2026-11-01";
  form.dispatch("submit");
  await settle();
  const post = fetches.find((f) => f.path === "/api/labs/manual");
  assert.deepEqual(post.body, { collected_at: "2026-11-01", rows: [
    { name: "Glucose", value: "102", unit: "mg/dL" }, { name: "Sodium", value: "140" }] });
  assert.equal(visible(el.querySelector("#labs-manual")), false, "form closes after saving");
});

test("upload hands the kit real File objects (the pair form made every upload fail)", async () => {
  const seen = [];
  const { el } = await mounted({
    // the real kit upload(): files are appended to a FormData one by one,
    // which throws for anything that is not a File/Blob
    upload: async (path, files, opts) => {
      for (const f of files) {
        if (Array.isArray(f) || !f || typeof f.name !== "string") {
          throw new TypeError("Failed to execute 'append' on 'FormData': parameter 2 is not of type 'Blob'.");
        }
      }
      seen.push({ path, names: files.map((f) => f.name), field: opts && opts.field });
      return [{ job_id: "j0", report_id: "r0" }];
    },
    routes: { "/api/labs/jobs/j0": { id: "j0", status: "done",
      result: { status: "done", facts: 6, needs_confirm: 0 } } },
  });
  const realCreate = document.createElement.bind(document);
  let picker = null;
  document.createElement = (tag) => { const n = realCreate(tag); if (tag === "input") picker = n; return n; };
  try { btnOf(el, "Upload a lab report").click(); } finally { document.createElement = realCreate; }
  picker.files = [{ name: "cmp.pdf" }];
  picker.onchange();
  await new Promise((r) => setTimeout(r, 420));
  assert.deepEqual(seen, [{ path: "/api/labs/upload", names: ["cmp.pdf"], field: "files" }]);
  assert.ok(el.querySelector(".lane-labs-upline").textContent.includes("6 results added."));
});

test("upload: a file that is not a lab report is explained, not listed as results", async () => {
  const { el } = await mounted({
    upload: async () => [{ job_id: "j1", report_id: "r1" }],
    routes: { "/api/labs/jobs/j1": { id: "j1", status: "done",
      result: { status: "needs_review", error: "not_a_lab_report", facts: 0, needs_confirm: 0 } } },
  });
  // drive uploadFiles through the file picker the page creates
  const realCreate = document.createElement.bind(document);
  let picker = null;
  document.createElement = (tag) => { const n = realCreate(tag); if (tag === "input") picker = n; return n; };
  try { btnOf(el, "Upload a lab report").click(); } finally { document.createElement = realCreate; }
  picker.files = [{ name: "visit-letter.pdf" }];
  picker.onchange();
  await new Promise((r) => setTimeout(r, 420));
  const line = el.querySelector(".lane-labs-upline");
  assert.ok(line.textContent.includes("visit-letter.pdf"));
  assert.ok(line.textContent.includes("No lab results were found in this file, so nothing was added."));
  assert.ok(!line.textContent.includes("not_a_lab_report") && !line.textContent.includes("not processed"));
  assert.equal(line.querySelectorAll("button").length, 0, "no pointless Retry for a non-lab file");
});

test("upload: results that need checking say so; the AI being down is named plainly", async () => {
  const { el } = await mounted({
    upload: async () => [{ job_id: "j2", report_id: "r2" }],
    routes: { "/api/labs/jobs/j2": { id: "j2", status: "done",
      result: { status: "degraded", facts: 6, needs_confirm: 6, degraded: true } } },
  });
  const realCreate = document.createElement.bind(document);
  let picker = null;
  document.createElement = (tag) => { const n = realCreate(tag); if (tag === "input") picker = n; return n; };
  try { btnOf(el, "Upload a lab report").click(); } finally { document.createElement = realCreate; }
  picker.files = [{ name: "cmp.pdf" }];
  picker.onchange();
  await new Promise((r) => setTimeout(r, 420));
  const text = el.querySelector(".lane-labs-upline").textContent;
  assert.ok(text.includes("6 results added. The AI double-check was unavailable, so please check each value below."), text);
  assert.ok(!/voter|queued/.test(text));
});

test("your reports: each file or typed-in set is listed and can be deleted", async () => {
  const reports = [
    { id: "r1", kind: "pdf", status: "done", created: "2026-11-01T12:00:00Z", filename: "cmp.pdf",
      collected_at: "2026-10-30", n_facts: 6, n_needs_confirm: 2 },
    { id: "r2", kind: "pdf", status: "needs_review", created: "2026-11-02T12:00:00Z",
      filename: "visit-letter.pdf", error: "not_a_lab_report", n_facts: 0 },
    { id: "r3", kind: "manual", status: "done", created: "2026-11-03T12:00:00Z",
      filename: "manual entry", collected_at: "2026-11-03", n_facts: 1, n_needs_confirm: 0 },
  ];
  const { el } = await mounted({ reports, results: [FACT],
    routes: { "DELETE /api/labs/reports/r1": { deleted: "r1", results_deleted: 6, file_deleted: true } } });
  const box = el.querySelector("#labs-reports");
  assert.equal(visible(box), true);
  const rows = box.querySelectorAll(".lane-labs-report");
  assert.equal(rows.length, 3);
  assert.ok(rows[0].textContent.includes("cmp.pdf"));
  assert.ok(rows[0].textContent.includes("Sample taken Oct 30, 2026"));
  assert.ok(rows[0].textContent.includes("6 results"));
  assert.ok(!rows[0].textContent.includes("to check"), "no stale to-check count");
  assert.ok(rows[1].textContent.includes("No lab results were found in this file"));
  assert.ok(rows[2].textContent.includes("Typed in by hand"));
  assert.ok(!box.textContent.includes("manual entry") && !box.textContent.includes("needs_review"));
  const asked = [];
  const real = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return true; };
  try {
    btnOf(rows[0], "Delete").click();
    await settle();
    await settle();
  } finally { ui.confirmDialog = real; }
  assert.equal(asked[0].title, "Delete this report?");
  assert.match(asked[0].body, /cmp\.pdf is deleted for good, along with the 6 results that came from it\./);
  assert.ok(fetches.find((f) => f.method === "DELETE" && f.path === "/api/labs/reports/r1"));
});

test("a link from another card marks that report and brings it into view", async () => {
  const reports = [
    { id: "r1", kind: "pdf", status: "done", created: "2026-11-01T12:00:00Z", filename: "cmp.pdf",
      collected_at: "2026-10-30", n_facts: 6, n_needs_confirm: 0 },
    { id: "r3", kind: "manual", status: "done", created: "2026-11-03T12:00:00Z",
      filename: "manual entry", collected_at: "2026-11-03", n_facts: 1, n_needs_confirm: 0 },
  ];
  const open = async (target) => {
    page.unmount();
    const ctx = makeCtx({ reports, results: [FACT] });
    ctx.open = target;
    const said = [];
    ctx.ui = { ...ui, toast: (text, tone) => { said.push([text, tone]); } };
    const el = new StubNode("div");
    await page.mount(el, ctx);
    await settle();
    return { rows: el.querySelector("#labs-reports").querySelectorAll(".lane-labs-report"), said };
  };
  const linked = await open({ type: "report", id: "r3" });
  let shown = 0;
  assert.deepEqual(linked.rows.map((r) => r.classList.contains("lane-labs-linked")), [false, true]);
  assert.equal(linked.rows[1].getAttribute("aria-current"), "true");
  assert.ok(linked.rows[1].textContent.includes("Typed in by hand"));
  assert.deepEqual(linked.said, []);
  // in a browser the row is scrolled to
  page.unmount();
  const ctx = makeCtx({ reports, results: [FACT] });
  ctx.open = { type: "report", id: "r1" };
  const el = new StubNode("div");
  const realRow = StubNode.prototype.scrollIntoView;
  StubNode.prototype.scrollIntoView = function scrollIntoView() { if (this.classList.contains("lane-labs-report")) shown += 1; };
  try {
    await page.mount(el, ctx);
    await settle();
  } finally {
    if (realRow === undefined) delete StubNode.prototype.scrollIntoView; else StubNode.prototype.scrollIntoView = realRow;
  }
  assert.equal(shown, 1);
  // a report that is gone says so; another card's record or no link changes nothing
  const gone = await open({ type: "report", id: "nope" });
  assert.ok(gone.rows.every((r) => !r.classList.contains("lane-labs-linked")));
  assert.deepEqual(gone.said, [["That lab report could not be opened. It may have been deleted.", "hold"]]);
  for (const target of [{ type: "visit", id: "r1" }, null, undefined, "report:r1"]) {
    const plain = await open(target);
    assert.ok(plain.rows.every((r) => !r.classList.contains("lane-labs-linked")));
    assert.deepEqual(plain.said, []);
  }
  assert.match(css, /\.lane-labs \.lane-labs-report\.lane-labs-linked \{ outline: 2px solid var\(--focus\)/);
});

test("opening a test shows it over time with a way to close it", async () => {
  const { el } = await mounted({ results: [QUAL_FACT],
    routes: { "/api/labs/analytes/CBC": { facts: [QUAL_FACT], unit: "g/dL" } } });
  el.querySelectorAll(".row").find((r) => r.textContent.includes("Hemoglobin")).click();
  await settle();
  const detail = el.querySelector("#labs-detail");
  assert.equal(visible(detail), true);
  assert.ok(detail.textContent.includes("Hemoglobin over time"));
  assert.ok(detail.textContent.includes("It is not medical advice."));
  btnOf(detail, "Close").click();
  assert.equal(visible(detail), false);
});

test("explain: an unavailable AI is said in plain words", async () => {
  const { el } = await mounted({ results: [QUAL_FACT], routes: {
    "/api/labs/analytes/CBC": { facts: [QUAL_FACT], unit: "g/dL" },
    "POST /api/labs/explain": { __err: true, status: 503, code: "ai_unavailable", message: "gate: upstream 503" },
  } });
  el.querySelectorAll(".row").find((r) => r.textContent.includes("Hemoglobin")).click();
  await settle();
  btnOf(el, "Explain this result").click();
  await settle();
  const msg = el.querySelector("#labs-detail .degraded").textContent;
  assert.equal(msg, "The explanation service is unavailable right now. Please try again later.");
});

test("the page loads its own stylesheet (it never did: page.css had no effect)", async () => {
  assert.match(src, /ensureCss\(\);/);
  const head = new StubNode("head");
  document.head = head;
  try {
    await mounted();
    await mounted(); // a second mount must not add it twice
    const links = head.childNodes.filter((n) => n.getAttribute("href") === "/static/lanes/labs/page.css");
    assert.equal(links.length, 1);
    assert.equal(links[0].getAttribute("rel"), "stylesheet");
  } finally { delete document.head; }
});

// ------------------------------------------------------------------------
// Bug scan 2026-11-22, S10: units, and "In range" only for what was compared
// ------------------------------------------------------------------------
const NO_RANGE_FACT = { ...FACT, fact_id: "n1", name: "Ferritin", canonical_value: 2, canonical_unit: "ng/mL",
  value_raw: "2", unit_raw: "ng/mL", range_low: null, range_high: null, range_text: null, range_unit: null,
  compared: "no_range" };
const NO_UNIT_FACT = { ...FACT, fact_id: "n2", name: "Glucose", group: "glu_serum", canonical_value: null,
  canonical_unit: null, value_raw: "5.5", unit_raw: null, range_low: null, range_high: null, range_text: null,
  range_unit: null, compared: "no_unit" };
const OTHER_UNIT_FACT = { ...FACT, fact_id: "n3", name: "LDL", group: "ldl", canonical_value: 4.9,
  canonical_unit: "mmol/L", value_raw: "4.9", unit_raw: "mmol/L", range_low: null, range_high: null,
  range_text: null, range_unit: null, compared: "other_unit", collected: "2026-09-01" };
const ODD_UNIT_FACT = { ...NO_UNIT_FACT, fact_id: "n4", name: "Potassium", group: "k", value_raw: "41",
  unit_raw: "furlongs", compared: "other_unit" };
const SI_FACT = { ...FACT, fact_id: "s1", name: "Sodium", group: "na", canonical_value: 100.8896,
  canonical_unit: "mg/dL", value_raw: "5.6", unit_raw: "mmol/L", range_low: 70.2624, range_high: 99.088,
  range_text: "70.26 - 99.09 mg/dL", range_unit: "mg/dL", flag: "H", compared: "range" };

const rowOf = (el, name) => el.querySelector("#labs-results").querySelectorAll(".row")
  .find((r) => r.textContent.includes(name));
const cells = (row) => row.querySelectorAll("span").filter((s) => s.getAttribute("role") === "cell");

test("S10c: a result that was not compared says why, in a plain badge: never a green 'In range'", async () => {
  const { el } = await mounted({ results: [FACT, NO_RANGE_FACT, NO_UNIT_FACT, OTHER_UNIT_FACT, ODD_UNIT_FACT,
    QUAL_FACT] });
  const seen = {};
  for (const name of ["Hemoglobin", "Ferritin", "Glucose", "LDL", "Potassium"]) {
    const c = cells(rowOf(el, name));
    const badge = c[3].querySelector(".badge");
    seen[name] = [c[1].textContent, c[2].textContent, badge.textContent, badge.getAttribute("class")];
  }
  assert.deepEqual(seen, {
    Hemoglobin: ["14.2 g/dL", "12 – 16", "In range", "badge pass"],
    Ferritin: ["2 ng/mL", "—", "No range to compare with", "badge"],
    Glucose: ["5.5", "—", "No unit, so not compared", "badge"],
    LDL: ["4.9 mmol/L", "—", "Different unit, so not compared", "badge"],
    Potassium: ["41 furlongs", "—", "Different unit, so not compared", "badge"],
  });
  // exactly one result on this page was compared with a range
  const results = el.querySelector("#labs-results");
  assert.equal(results.querySelectorAll(".badge").filter((b) => b.classList.contains("pass")).length, 1);
  assert.equal(results.textContent.split("In range").length - 1, 1);
  for (const code of ["no_range", "no_unit", "other_unit", "not_number", "undefined", "null"]) {
    assert.ok(!results.textContent.includes(code), code);
  }
  // a fact with no word from the server about a comparison is not called in range either
  const { compared, ...bare } = FACT;
  const again = await mounted({ results: [bare] });
  const badge = cells(rowOf(again.el, "Hemoglobin"))[3].querySelector(".badge");
  assert.deepEqual([badge.textContent, badge.getAttribute("class")], ["Not compared", "badge"]);
  assert.match(css, /\.lane-labs \.lane-labs-table \.badge \{ white-space: normal; \}/);
});

test("S10b: a converted value is listed with its range in the same unit", async () => {
  const { el } = await mounted({ results: [SI_FACT] });
  const c = cells(rowOf(el, "Sodium"));
  assert.deepEqual([c[1].textContent, c[2].textContent, c[3].textContent],
    ["100.89 mg/dL", "70.26 - 99.09 mg/dL", "High"]);
});

test("S10c: the chips count what was compared; 'All within the usual range' needs every test compared", async () => {
  const chipsFor = async (summary) => {
    const { el } = await mounted({ results: [FACT], summary: { ...SUMMARY, ...summary } });
    return el.querySelector("#labs-chips");
  };
  // three tests with no range known (the proof): it used to say "All within the usual range"
  let chips = await chipsFor({ analytes_tracked: 3, in_range: 0, not_compared: 3 });
  assert.ok(!/within the usual range/.test(chips.textContent), chips.textContent);
  assert.ok(chips.textContent.includes("3 not compared with a range"));
  assert.equal(chips.querySelectorAll(".badge").filter((b) => b.classList.contains("pass")).length, 0);
  chips = await chipsFor({ analytes_tracked: 5, in_range: 3, not_compared: 2 });
  assert.ok(chips.textContent.includes("3 within the usual range"));
  assert.ok(!chips.textContent.includes("All within"));
  assert.ok(chips.textContent.includes("2 not compared with a range"));
  chips = await chipsFor({ analytes_tracked: 5, in_range: 2, out_of_range: 1, not_compared: 2 });
  assert.ok(chips.textContent.includes("1 outside the usual range"));
  assert.ok(chips.textContent.includes("2 not compared with a range"));
  assert.ok(!/within the usual range/.test(chips.textContent));
  chips = await chipsFor({ analytes_tracked: 4, in_range: 4, not_compared: 0 });
  assert.ok(chips.textContent.includes("All within the usual range"));
  assert.ok(!chips.textContent.includes("not compared"));
  // a summary that does not say how many were compared claims nothing
  const { in_range, not_compared, ...older } = { ...SUMMARY, analytes_tracked: 2 };
  page.unmount();
  const ctx = makeCtx({ results: [FACT], summary: older });
  const el = new StubNode("div");
  await page.mount(el, ctx);
  await settle();
  const text = el.querySelector("#labs-chips").textContent;
  assert.ok(text.includes("2 tests tracked") && !/within the usual range/.test(text), text);
});

async function openDetail(results, facts, unit) {
  const realCreate = document.createElement.bind(document);
  // the strict stub has no <template>; stand one in that keeps the chart's markup
  document.createElement = (tag) => {
    if (tag !== "template") return realCreate(tag);
    const holder = { content: { firstElementChild: null } };
    Object.defineProperty(holder, "innerHTML", { set(markup) {
      const svg = new StubNode("svg");
      svg.setAttribute("data-markup", markup);
      holder.content.firstElementChild = svg;
    } });
    return holder;
  };
  try {
    const { el } = await mounted({ results,
      routes: { [`/api/labs/analytes/${results[0].group}`]: { group: results[0].group, facts, unit } } });
    el.querySelector("#labs-results").querySelectorAll(".row")
      .find((r) => r.textContent.includes(results[0].name)).click();
    await settle();
    return el.querySelector("#labs-detail");
  } finally { document.createElement = realCreate; }
}

test("S10: the detail view draws one unit, says what it left out, and words each row", async () => {
  const mg = (id, v, day) => ({ ...FACT, fact_id: id, name: "LDL", group: "ldl", canonical_value: v,
    canonical_unit: "mg/dL", value_raw: String(v), unit_raw: "mg/dL", range_low: 0, range_high: 100,
    range_text: "0 - 100", range_unit: "mg/dL", flag: v > 100 ? "H" : "", compared: "range", collected: day });
  const facts = [mg("a", 130, "2026-01-01"), mg("b", 95, "2026-04-01"), OTHER_UNIT_FACT];
  // the newest result is the one in mmol/L: the server's `unit` is its unit
  const detail = await openDetail([OTHER_UNIT_FACT], facts, "mmol/L");
  assert.ok(detail.textContent.includes("LDL over time (mg/dL)"), "the heading names the unit the chart is in");
  assert.ok(detail.textContent.includes(
    "1 result is in a different unit and is not on the chart. See the table view."));
  const markup = detail.querySelector("svg").getAttribute("data-markup");
  assert.equal((markup.match(/<circle /g) || []).length, 2);
  assert.ok(!markup.includes("mmol/L"));
  const rows = detail.querySelector("details").querySelectorAll(".row").slice(1)
    .map((r) => r.querySelectorAll("span").map((s) => s.textContent));
  assert.deepEqual(rows.map((r) => [r[1], r[2], r[3]]), [
    ["130 mg/dL", "High", "0 - 100"],
    ["95 mg/dL", "In range", "0 - 100"],
    ["4.9 mmol/L", "Different unit, so not compared", "—"],
  ]);
  // one unit throughout: no note
  const plain = await openDetail([mg("a", 130, "2026-01-01")], [mg("a", 130, "2026-01-01"), mg("b", 95, "2026-04-01")],
    "mg/dL");
  assert.ok(plain.textContent.includes("LDL over time (mg/dL)"));
  assert.ok(!plain.textContent.includes("not on the chart"));
});
