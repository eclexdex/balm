// ERRATA E41, Labs, after the review of 3 December 2026: the page says how many lines of
// a file were read and not stored as results. The server counted them in a note that
// nothing on the page read, so a result left out that way went unnoticed.
// Synthetic values only. Run: node --test tests/js/labs/e41_labs_review.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { installDom, StubNode } from "../kit/domstub.mjs";
import { h, ui } from "../../../static/kit/balm.js";
import * as viz from "../../../static/lanes/labs/viz.js";

installDom();
const page = (await import("../../../static/lanes/labs/page.js")).default;
const { jobMessage, reportLine } = viz;
// (a missing helper must fail its own test, not the import of this file)
const leftOutWords = viz.leftOutWords || (() => "");

const done = (result) => jobMessage({ status: "done", result: { status: "done", degraded: false, ...result } });

test("the count of lines left out is put in words, and nothing is said when there are none", () => {
  assert.equal(leftOutWords(0), "");
  assert.equal(leftOutWords(undefined), "");
  assert.equal(leftOutWords(null), "");
  assert.equal(leftOutWords("x"), "");
  assert.equal(leftOutWords(1),
    "1 line of the file did not look like a result and was left out. If a result of yours is missing, add it by hand.");
  assert.equal(leftOutWords(3),
    "3 lines of the file did not look like results and were left out. If a result of yours is missing, add it by hand.");
});

test("a finished upload says how many lines were left out", () => {
  const clean = done({ facts: 1, needs_confirm: 0, left_out: 2 });
  assert.equal(clean.tone, "pass");
  assert.equal(clean.retry, false);
  assert.equal(clean.text,
    "1 result added. 2 lines of the file did not look like results and were left out. If a result of yours is missing, add it by hand.");
  const held = done({ facts: 3, needs_confirm: 2, left_out: 1 });
  assert.equal(held.tone, "hold");
  assert.equal(held.text,
    "3 results added, 2 to check below. 1 line of the file did not look like a result and was left out. If a result of yours is missing, add it by hand.");
  const degraded = jobMessage({ status: "done",
    result: { status: "degraded", facts: 6, needs_confirm: 6, degraded: true, left_out: 4 } });
  assert.equal(degraded.retry, true);
  assert.match(degraded.text, /^6 results added\. The AI double-check was unavailable/);
  assert.match(degraded.text, /4 lines of the file did not look like results and were left out\./);
});

test("an upload with nothing left out reads as it did", () => {
  assert.equal(done({ facts: 6, needs_confirm: 0, left_out: 0 }).text, "6 results added.");
  assert.equal(done({ facts: 6, needs_confirm: 2 }).text, "6 results added, 2 to check below.");
  assert.deepEqual(reportLine({ kind: "pdf", filename: "cmp.pdf", status: "done", n_facts: 6, left_out: 0 }),
    { title: "cmp.pdf", tone: "pass", retry: false, detail: "6 results" });
  assert.deepEqual(reportLine({ kind: "pdf", filename: "cmp.pdf", status: "done", n_facts: 6 }),
    { title: "cmp.pdf", tone: "pass", retry: false, detail: "6 results" });
});

test("the list of reports says how many lines of each were left out", () => {
  assert.equal(reportLine({ kind: "pdf", filename: "lpa.pdf", status: "done", n_facts: 1, left_out: 2 }).detail,
    "1 result. 2 lines of the file did not look like results and were left out. If a result of yours is missing, add it by hand.");
  const deg = reportLine({ kind: "pdf", filename: "out.pdf", status: "degraded", n_facts: 4, left_out: 1 });
  assert.equal(deg.retry, true);
  assert.match(deg.detail, /values you have already checked stay as they are\. 1 line of the file did not look like a result/);
  // a report that stored nothing keeps its own sentence
  assert.doesNotMatch(reportLine({ status: "needs_review", error: "not_a_lab_report", left_out: 5 }).detail, /left out/);
});

// ------------------------------------------------------------ the page, mounted on the strict stub
function installFetch(routes) {
  globalThis.fetch = async (path) => {
    const p = String(path).split("?")[0];
    if (!Object.prototype.hasOwnProperty.call(routes, p)) throw new Error(`unexpected fetch: ${path}`);
    return { ok: true, status: 200, json: async () => ({ ok: true, data: routes[p] }), blob: async () => new Blob([]) };
  };
}

async function mounted(reports) {
  page.unmount();
  installFetch({
    "/api/auth/session": { user: { id: "u1", email: "syn@example.test", display_name: "Syn", role: "member" }, csrf: "t" },
    "/api/labs/summary": { latest_panel_date: "2026-10-22", analytes_tracked: 1, out_of_range: 0, in_range: 1,
      not_compared: 0, needs_confirmation: 0 },
    "/api/labs/results": [], "/api/labs/confirm-queue": [], "/api/labs/reports": reports,
  });
  const ctx = { api: async () => { throw new Error("unused"); }, upload: async () => [], h, ui,
    user: { display_name: "Syn" }, route: "labs", params: {}, nav: () => {} };
  const el = new StubNode("div");
  await page.mount(el, ctx);
  await new Promise((r) => setTimeout(r, 5));
  return el;
}

test("the Labs page shows the count beside the report it belongs to", async () => {
  const report = (over) => ({ id: "r1", kind: "pdf", status: "done", created: "2026-12-03T10:00:00+00:00",
    filename: "lpa.pdf", collected_at: "2026-10-22", n_facts: 1, n_needs_confirm: 0, degraded_voter: false,
    error: null, notes: [{ page: 1, line: 4, kind: "not_a_result" }, { page: 1, line: 5, kind: "not_a_result" }],
    ...over });
  let el = await mounted([report({ left_out: 2 })]);
  let text = el.querySelector("#labs-reports").textContent;
  assert.ok(text.includes("2 lines of the file did not look like results and were left out."), text);
  assert.ok(text.includes("If a result of yours is missing, add it by hand."), text);
  el = await mounted([report({ id: "r2", left_out: 0, notes: [] })]);
  text = el.querySelector("#labs-reports").textContent;
  assert.ok(!text.includes("left out"), text);
  page.unmount();
});
