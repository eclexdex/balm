// src/controller.test.js — CH1 tests. Run: node tests/run.js CH1  (from shell/)
// No npm, no network (localhost-free: every api is a fake), no hanging timers.

import fs from 'node:fs';
import path from 'node:path';

export default async function ({ assert, base, fixtures }) {
  const mod = await import(path.join('file://', base, 'src', 'controller.js'));
  const {
    normalizeGo, deriveStepForCase, isRealCaseId, validateCase, validateStatus,
    collect, installGo, createController, subjectMismatch,
  } = mod;
  let checks = 0;
  const ok = () => { checks++; };

  // ---- fake DOM -----------------------------------------------------------
  class FEl {
    constructor(tag) {
      this.tagName = tag; this.children = []; this.parentNode = null;
      this._text = ''; this.className = ''; this.dataset = {}; this.style = {};
      this.attrs = {}; this.listeners = {}; this.hidden = false;
    }
    get textContent() {
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map((c) => c.textContent).join(' ');
    }
    set textContent(v) { this._text = String(v); this.children = []; }
    appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    removeAttribute(k) { delete this.attrs[k]; }
    addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
    fire(t) { for (const fn of this.listeners[t] || []) fn(); }
  }
  function fakeDoc() {
    const byId = new Map();
    return {
      createElement: (t) => new FEl(t),
      getElementById: (id) => byId.get(id) || null,
      registerMount(id) { const e = new FEl('div'); e.id = id; byId.set(id, e); return e; },
    };
  }
  function fakeCtx({ state, api, mocks, mountId = 'controller-mount' } = {}) {
    const doc = fakeDoc();
    const mount = doc.registerMount(mountId);
    const listeners = new Map();
    const stageCalls = [];
    const ctx = {
      name: 'controller', mount, document: doc, steps: [
        'Add records', 'Approve the plan', 'Agents read', 'Check translations',
        'What records show', 'What studies say', 'How it fits', 'Doctor visit prep', 'Keep watching',
      ],
      state: Object.assign({ stage: 1, mockMode: false, source: 'empty', caseId: null, case: null, runtimeStatus: null, lastError: null }, state),
      mocks: mocks ?? {},
      api, apiBase: '/api',
      on(type, fn) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(fn); return () => listeners.get(type).delete(fn); },
      emit(type, detail) { for (const fn of listeners.get(type) || []) fn(detail); },
      setState(patch) { Object.assign(ctx.state, patch); ctx.emit('state', ctx.state); return ctx.state; },
      setStage(n) {
        // mirror hooks.js semantics: numeric 1..9 or known alias, else throw
        const aliases = { gather:1, register:1, consent:2, plan:2, swarm:3, interview:3, standardize:4, observe:5, timeline:5, research:6, infer:7, synthesis:7, prepare:8, doctor:8, watch:9, log:9 };
        const v = Number(n) || aliases[n];
        if (!Number.isInteger(v) || v < 1 || v > 9) throw new Error('Unknown BALM stage');
        stageCalls.push(v); ctx.state.stage = v; ctx.emit('stage', v); return v;
      },
      openSource() {}, escape: (s) => String(s ?? ''),
      stageCalls,
    };
    return ctx;
  }
  const jsonResponse = (data) => ({ ok: true, status: 200, json: async () => data });
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function countingApi(routes) {
    const calls = [];
    const api = async (url) => {
      calls.push(url);
      for (const [re, fn] of routes) if (re.test(url)) return fn(url);
      return { ok: false, status: 404, json: async () => ({ detail: 'not found' }) };
    };
    api.calls = calls;
    return api;
  }

  const REAL_ID = 'BS-20261103-163f';
  const FIXTURE_ID = fixtures.case.case_id; // BS-20261103-a001 — must never trigger live polling

  // ---- 1. normalizeGo -----------------------------------------------------
  assert.equal(normalizeGo(4), 4);
  assert.equal(normalizeGo('7'), 7);
  assert.equal(normalizeGo(10), null);       // delegate → setStage throws
  assert.equal(normalizeGo(0), null);
  assert.equal(normalizeGo('P0_intake'), 1);
  assert.equal(normalizeGo('P4_hypothesize'), 6);
  assert.equal(normalizeGo('P4_literature'), 6);   // MOCKS display-fixture variant
  assert.equal(normalizeGo('P7_synthesize'), 7);
  assert.equal(normalizeGo('P9_custom'), null);    // out-of-enum index
  assert.equal(normalizeGo('gather'), null);       // word alias: setStage owns it
  assert.equal(normalizeGo('banana'), null);
  ok();

  // ---- 2. deriveStepForCase ----------------------------------------------
  assert.equal(deriveStepForCase({ status: 'running', phase: 'P3_interpret' }), 5);
  assert.equal(deriveStepForCase({ status: 'running', phase: null }), 3);
  assert.equal(deriveStepForCase({ status: 'intake', phase: null }), 1);
  assert.equal(deriveStepForCase({ status: 'consent_pending', phase: null }), 2);
  assert.equal(deriveStepForCase({ status: 'ready', phase: null }), 3);
  assert.equal(deriveStepForCase({ status: 'resolved', phase: null }), 8);
  // gates and revocation must never auto-navigate:
  assert.equal(deriveStepForCase({ status: 'awaiting_human', phase: 'P4_hypothesize' }), null);
  assert.equal(deriveStepForCase({ status: 'halted_flagged', phase: 'P0_intake' }), null);
  assert.equal(deriveStepForCase({ status: 'revoked', phase: 'P4_hypothesize' }), null);
  assert.equal(deriveStepForCase(null), null);
  ok();

  // ---- 3. isRealCaseId ----------------------------------------------------
  assert.equal(isRealCaseId(REAL_ID, FIXTURE_ID), true);
  assert.equal(isRealCaseId(FIXTURE_ID, FIXTURE_ID), false); // fixture id is never "real"
  assert.equal(isRealCaseId(null, FIXTURE_ID), false);
  assert.equal(isRealCaseId('', FIXTURE_ID), false);
  assert.equal(isRealCaseId('BS-99999999-ZZZZ', FIXTURE_ID), false);
  assert.equal(isRealCaseId('someone-elses-uuid', FIXTURE_ID), false);
  ok();

  // ---- 4. validators ------------------------------------------------------
  assert.ok(validateCase(fixtures.case, fixtures.case.case_id).case);
  assert.match(validateCase(fixtures.case, REAL_ID).error, /mismatch/);
  assert.match(validateCase({ case_id: REAL_ID, status: 'exploded' }, REAL_ID).error, /enum/);
  assert.match(validateCase({ case_id: 'not-a-case', status: 'running' }).error, /malformed/);
  assert.match(validateCase(null).error, /not an object/);
  assert.match(validateCase({ case_id: REAL_ID.toUpperCase(), status: 'running' }).error, /malformed/);
  assert.ok(validateStatus(fixtures.runtimeStatus).status);
  assert.match(validateStatus({ service: 'x' }).error, /counts/);
  ok();

  // ---- 4b. strict canonical validation (lead-gap-1 regressions) -----------
  {
    const canonical = structuredClone(fixtures.case);
    assert.ok(validateCase(canonical, canonical.case_id).case, 'full canonical fixture must pass');

    // the lead's exact finding: id + status alone must NOT be accepted as a Case
    assert.match(validateCase({ case_id: REAL_ID, status: 'running' }, REAL_ID).error,
      /missing required key/, 'partial record must be refused');

    for (const k of ['created_ts', 'updated_ts', 'patient_ref', 'consent_id', 'interview_id',
      'questionnaire_response_refs', 'observation_refs', 'document_refs', 'phase', 'fsm_chain_head']) {
      const c = structuredClone(canonical);
      delete c[k];
      assert.match(validateCase(c, canonical.case_id).error, new RegExp(`missing required key: ${k}`), `${k} is required`);
    }

    const badField = (k, v, re, why) => {
      const c = structuredClone(canonical);
      c[k] = v;
      assert.match(validateCase(c, canonical.case_id).error, re, why);
    };
    badField('created_ts', 'not-a-time', /created_ts/, 'garbage created_ts refused');
    badField('updated_ts', '2026-13-99T99:99:99Z', /updated_ts/, 'impossible timestamp refused');
    badField('updated_ts', 1730000000, /updated_ts/, 'numeric epoch refused');
    badField('patient_ref', 'Subject/SYN-1', /patient_ref/, 'non-Patient reference refused');
    badField('patient_ref', { system: 'fhir' }, /patient_ref/, 'object patient_ref refused');
    badField('patient_ref', 'Patient/', /patient_ref/, 'empty patient id refused');
    badField('consent_id', 7, /consent_id/, 'numeric consent_id refused');
    badField('interview_id', undefined, /interview_id/, 'undefined interview_id refused');
    badField('fsm_chain_head', true, /fsm_chain_head/, 'boolean chain head refused');
    badField('phase', 7, /phase/, 'numeric phase refused');
    for (const k of ['questionnaire_response_refs', 'observation_refs', 'document_refs']) {
      badField(k, [{ invented: 'clinical object' }], new RegExp(k), `${k} object entries refused`);
      badField(k, 'DocumentReference/SYN-doc-1', new RegExp(k), `${k} string-not-array refused`);
      badField(k, [''], new RegExp(k), `${k} empty-string entry refused`);
    }

    // contract-honest breadth: phase stays str|null; Python isoformat variants pass
    {
      const c1 = structuredClone(canonical); c1.phase = null;
      assert.ok(validateCase(c1, canonical.case_id).case, 'phase null is canonical');
      const c2 = structuredClone(canonical); c2.phase = 'P9_unlisted_phase';
      assert.ok(validateCase(c2, canonical.case_id).case, 'unlisted phase string tolerated — mapping owns steps');
      const c3 = structuredClone(canonical);
      c3.created_ts = '2026-11-03T08:00:00.123456+00:00';
      c3.updated_ts = '2026-11-03T08:04:00.5Z';
      assert.ok(validateCase(c3, canonical.case_id).case, 'Python isoform fractions/offsets accepted');
      const c4 = structuredClone(canonical);
      c4.consent_id = 'CN-20261103-ddc1'; c4.interview_id = 'IV-7';
      c4.observation_refs = ['Observation/SYN-obs-1'];
      c4.fsm_chain_head = '2dd74da913c40e21b71132f68e1a5c57d646eef729d626b556e2b53925077ace';
      assert.ok(validateCase(c4, canonical.case_id).case, 'populated nullable fields accepted');
    }

    // invalid ids are refused verbatim — never sanitized (trimmed/recased/padded) into valid ones
    for (const badId of ['BS-20261103-A001', ' bs-20261103-a001', 'BS-20261103-a001 ',
      'BS-20261103-a00', 'case-1', 'BS-20261103-a001-extra']) {
      const c = structuredClone(canonical);
      c.case_id = badId;
      assert.match(validateCase(c).error, /case_id malformed/, `${JSON.stringify(badId)} must be refused, not repaired`);
    }

    // validators never mutate the response they check
    {
      const orig = structuredClone(canonical);
      validateCase(orig, 'BS-20261103-ffff');
      assert.deepEqual(orig, canonical, 'validator must not mutate the payload');
    }

    // status counts must be well-formed non-negative integers per contract key
    const goodCounts = structuredClone(fixtures.runtimeStatus.counts);
    const dropped = { ...goodCounts }; delete dropped.revoked;
    for (const [label, counts] of [
      ['null counts', null],
      ['array counts', []],
      ['string count', { ...goodCounts, running: '2' }],
      ['fractional count', { ...goodCounts, awaiting_human: 1.5 }],
      ['negative count', { ...goodCounts, halted_flagged: -1 }],
      ['NaN count', { ...goodCounts, resolved: NaN }],
      ['missing enum key', dropped],
    ]) {
      assert.match(validateStatus({ ...fixtures.runtimeStatus, counts }).error, /counts/, `${label} must be rejected`);
    }
    assert.ok(validateStatus({ ...fixtures.runtimeStatus }).status, 'canonical counts still pass');
    ok();
  }

  // ---- 5. collect: success / mismatch / 404 / network / timeout -----------
  const liveCase = { ...fixtures.case, case_id: REAL_ID, status: 'running', phase: 'P3_interpret' };
  const apiOk = countingApi([
    [/\/api\/runtime\/cases\//, () => jsonResponse(liveCase)],
    [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
  ]);
  let r = await collect({ api: apiOk, apiBase: '/api', caseId: REAL_ID, timeoutMs: 500, fixtureId: FIXTURE_ID });
  assert.equal(r.ok, true);
  assert.equal(r.case.phase, 'P3_interpret');
  assert.ok(r.status && r.status.service === 'spine-runtime');
  assert.equal(r.statusError, null);
  assert.deepEqual(apiOk.calls.map((u) => u.replace('/api', '')).sort(),
    ['/runtime/cases/' + REAL_ID, '/runtime/status']);

  r = await collect({ api: apiOk, apiBase: '/api/', caseId: FIXTURE_ID, timeoutMs: 500, fixtureId: FIXTURE_ID });
  assert.equal(r.kind, 'empty', 'fixture id must never trigger a live poll');

  const apiCross = countingApi([[/.*/, () => jsonResponse({ ...liveCase, case_id: 'BS-20250101-dead' })]]);
  r = await collect({ api: apiCross, apiBase: '/api', caseId: REAL_ID, timeoutMs: 500 });
  assert.equal(r.ok, false);
  assert.equal(r.kind, 'mismatch', 'another subject\'s case in the response must be refused');

  r = await collect({ api: async () => { throw new TypeError('fetch failed'); }, apiBase: '/api', caseId: REAL_ID, timeoutMs: 500 });
  assert.equal(r.ok, false);
  assert.equal(r.kind, 'network');
  assert.equal(r.raw, true, 'TypeError machine text must be flagged raw for the UI');

  r = await collect({
    api: (url, opts) => new Promise((_, rej) => {
      opts.signal.addEventListener('abort', () => {
        const e = new Error('aborted'); e.name = 'AbortError'; rej(e);
      });
    }),
    apiBase: '/api', caseId: REAL_ID, timeoutMs: 30,
  });
  assert.equal(r.ok, false);
  assert.match(r.error, /timed out/, 'aborted request must be labeled as timeout');
  assert.equal(r.raw, false, 'our own timeout phrasing is not raw machine text');

  r = await collect({ api: async () => ({ ok: false, status: 404, json: async () => ({}) }), apiBase: '/api', caseId: REAL_ID, timeoutMs: 500 });
  assert.equal(r.kind, 'notfound', 'a 404 from a live service is empty, not error');
  ok();

  // ---- 6. installGo (window.BALM.go) ---------------------------------------
  {
    const ctx = fakeCtx({});
    const fakeWin = { BALM: {} };
    let marks = 0;
    assert.equal(installGo(fakeWin, ctx, () => marks++), true);
    assert.equal(installGo({}, ctx, () => {}), false, 'refuses a window without BALM');
    assert.equal(fakeWin.BALM.go('P4_hypothesize'), 6);
    assert.deepEqual(ctx.stageCalls, [6]);
    assert.equal(marks, 1, 'successful navigation marks manual hold');
    assert.throws(() => fakeWin.BALM.go('banana'), /stage/);
    assert.equal(marks, 1, 'failed navigation must NOT mark the hold');
    ok();
  }

  // ---- 7. module lifecycle: live poll + auto-follow + manual hold ---------
  {
    const api = countingApi([
      [/\/api\/runtime\/cases\//, () => jsonResponse(liveCase)],
      [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
    ]);
    const ctx = fakeCtx({ api, state: { stage: 1, caseId: REAL_ID, source: 'empty' }, mocks: fixtures });
    const c = createController({ pollMs: 25, timeoutMs: 200, holdMs: 5000 });
    await c.init(ctx);
    await sleep(90);
    assert.equal(ctx.state.source, 'live');
    assert.equal(ctx.state.case.phase, 'P3_interpret');
    assert.equal(ctx.state.stage, 5, 'P3_interpret auto-follows to step 5');
    assert.equal(ctx.stageCalls.filter((n) => n === 5).length, 1, 'follows once, not on every tick');

    // user navigates away → ticks must not clobber it during the hold window
    const fakeWin = { BALM: {} };
    installGo(fakeWin, ctx, () => { /* hold marked via stage event too */ });
    fakeWin.BALM.go(2);
    const before = api.calls.length;
    await sleep(80);
    assert.equal(ctx.state.stage, 2, 'manual navigation survives polling ticks');
    assert.ok(api.calls.length > before, 'polling kept running during the hold');

    c.destroy();
    const afterDestroy = api.calls.length;
    await sleep(80);
    assert.equal(api.calls.length, afterDestroy, 'destroy stops all polling');
    ok();
  }

  // ---- 8. mock mode: zero network ------------------------------------------
  {
    let called = 0;
    const api = async () => { called++; return jsonResponse(liveCase); };
    const ctx = fakeCtx({
      api, mocks: fixtures,
      state: { mockMode: true, source: 'mock', caseId: FIXTURE_ID, case: structuredClone(fixtures.case), runtimeStatus: structuredClone(fixtures.runtimeStatus) },
    });
    const c = createController({ pollMs: 20, timeoutMs: 200 });
    await c.init(ctx);
    await sleep(70);
    assert.equal(called, 0, 'mock mode must never hit the api');
    c.render(ctx.state, ctx);
    const text = ctx.mount.textContent;
    assert.match(text, /sample/i, 'mock mode is labeled as sample');
    assert.doesNotMatch(text, /live spine/);
    c.destroy();
    ok();
  }

  // ---- 9. honest empty state ------------------------------------------------
  {
    let called = 0;
    const api = async () => { called++; return jsonResponse(liveCase); };
    const ctx = fakeCtx({ api, mocks: fixtures, state: { caseId: null, source: 'empty' } });
    const c = createController({ pollMs: 20, timeoutMs: 200 });
    await c.init(ctx);
    await sleep(60);
    assert.equal(called, 0, 'no caseId → no polling, no fake success');
    c.render(ctx.state, ctx);
    assert.match(ctx.mount.textContent, /No case selected yet/);
    assert.match(ctx.mount.textContent, /never browses other subjects/);

    // selecting a real case starts polling via the state hook
    ctx.setState({ caseId: REAL_ID });
    await sleep(80);
    assert.ok(called > 0, 'setting a real caseId starts polling');
    assert.equal(ctx.state.source, 'live');
    c.destroy();
    ok();
  }

  // ---- 10. unreachable: labeled fallback, mock never enters canonical state -
  {
    const ctx = fakeCtx({
      api: async () => { throw new TypeError('Connection refused'); },
      mocks: fixtures,
      state: { caseId: REAL_ID, source: 'empty' },
    });
    const c = createController({ pollMs: 25, timeoutMs: 200 });
    await c.init(ctx);
    await sleep(80);
    assert.equal(ctx.state.source, 'unavailable');
    assert.equal(ctx.state.case, null, 'mock clinical data must never occupy state.case');
    assert.match(String(ctx.state.lastError), /Connection refused/, 'raw detail stays in state (honest, debuggable)');
    c.render(ctx.state, ctx);
    const text = ctx.mount.textContent;
    assert.match(text, /unreachable/i);
    // M4 C10: plain words on screen, machine text never rendered.
    assert.match(text, /We could not reach the runtime\./);
    assert.match(text, /no saved view to show yet/i);
    assert.doesNotMatch(text, /Connection refused|Failed to fetch|fetch failed|TypeError/,
      'raw error text must never reach the DOM');
    assert.match(text, /fixture, NOT this subject/, 'fallback sample is explicitly labeled');
    c.destroy();
    ok();
  }

  // ---- 11. revoked case: no auto-navigation, honest label -------------------
  {
    const revoked = { ...liveCase, status: 'revoked' };
    const ctx = fakeCtx({
      api: countingApi([
        [/\/api\/runtime\/cases\//, () => jsonResponse(revoked)],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]),
      mocks: fixtures,
      state: { stage: 1, caseId: REAL_ID, source: 'empty' },
    });
    const c = createController({ pollMs: 25, timeoutMs: 200 });
    await c.init(ctx);
    await sleep(80);
    assert.equal(ctx.state.stage, 1, 'a revoked case must never move the user');
    assert.equal(ctx.state.source, 'live');
    c.render(ctx.state, ctx);
    assert.match(ctx.mount.textContent, /consent revoked/);
    c.destroy();
    ok();
  }

  // ---- 12. injection hygiene: textContent only -----------------------------
  {
    const src = fs.readFileSync(path.join(base, 'src', 'controller.js'), 'utf8');
    assert.doesNotMatch(src, /\.innerHTML|outerHTML|document\.write|insertAdjacentHTML/);
    const ctx = fakeCtx({
      api: countingApi([
        [/\/api\/runtime\/cases\//, () => jsonResponse({ ...liveCase, phase: '<img src=x onerror=alert(1)>' })],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]),
      mocks: fixtures,
      state: { caseId: REAL_ID, source: 'empty' },
    });
    const c = createController({ pollMs: 25, timeoutMs: 200 });
    await c.init(ctx);
    await sleep(80);
    c.render(ctx.state, ctx);
    // hostile phase string lands in exactly one textContent leaf, never parsed:
    const leaves = [];
    (function walk(n) { if (n.children.length === 0) leaves.push(n._text); n.children.forEach(walk); })(ctx.mount);
    assert.ok(leaves.some((t) => t.includes('<img')), 'hostile value rendered as inert text');
    assert.ok(!leaves.some((t) => t === '<img'), 'hostile markup stays whole, not tag-split');
    c.destroy();
    ok();
  }

  // ---- 13. delayed-response lifecycle (lead-gap-2 regressions) ------------
  {
    const ID_B = 'BS-20261103-beef';
    const caseA = { ...fixtures.case, case_id: REAL_ID, status: 'running', phase: 'P3_interpret' };
    const caseB = { ...fixtures.case, case_id: ID_B, status: 'intake', phase: 'P0_intake' };

    // 13a. selection switch while a poll is in flight: A's late snapshot must
    // never be attributed to selection B.
    {
      let resolveA = null;
      const api = countingApi([
        [/\/api\/runtime\/cases\/BS-20261103-163f$/, () => new Promise((res) => { resolveA = () => res(jsonResponse(caseA)); })],
        [/\/api\/runtime\/cases\/BS-20261103-beef$/, () => jsonResponse(caseB)],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 5000, holdMs: 5000 });
      await c.init(ctx);              // tick starts; A's response stays in flight
      await sleep(10);
      assert.equal(ctx.state.case, null, 'nothing applied while A is in flight');
      ctx.setState({ caseId: ID_B }); // user switches selection mid-flight
      await sleep(10);
      resolveA();                     // stale A snapshot lands AFTER the switch
      await sleep(5);
      assert.ok(ctx.state.case === null || ctx.state.case.case_id === ID_B,
        'stale in-flight A snapshot must not be applied to selection B');
      await sleep(120);               // B's own polls proceed normally
      assert.equal(ctx.state.source, 'live');
      assert.equal(ctx.state.case.case_id, ID_B, 'the new selection drives state');
      c.destroy();
    }

    // 13b. destroy while a poll is in flight: the late response must not apply
    // (pre-fix this dereferenced a null ctx and crashed the tick).
    {
      let resolveA = null;
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => new Promise((res) => { resolveA = () => res(jsonResponse(caseA)); })],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 5000 });
      await c.init(ctx);
      await sleep(10);
      c.destroy();
      resolveA();
      await sleep(60);
      assert.equal(ctx.state.case, null, 'destroyed controller must not apply a late snapshot');
      assert.equal(ctx.state.source, 'empty', 'state untouched after teardown');
      assert.equal(ctx.state.runtimeStatus, null);
    }

    // 13c. mock mode enabled while a poll is in flight: live result must not
    // overwrite the mock-mode selection.
    {
      let resolveA = null;
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => new Promise((res) => { resolveA = () => res(jsonResponse(caseA)); })],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 5000 });
      await c.init(ctx);
      await sleep(10);
      ctx.setState({ mockMode: true, source: 'mock', case: structuredClone(fixtures.case) });
      await sleep(5);
      resolveA();
      await sleep(40);
      assert.equal(ctx.state.case.case_id, FIXTURE_ID, 'mock selection must survive an in-flight live result');
      assert.equal(ctx.state.source, 'mock');
      c.destroy();
    }

    // 13d. switching to a case that 404s clears stale runtimeStatus rather than
    // attributing the previous selection's daemon state to the new one.
    {
      const api = countingApi([
        [/\/api\/runtime\/cases\/BS-20261103-163f$/, () => jsonResponse(caseA)],
        [/\/api\/runtime\/cases\//, () => ({ ok: false, status: 404, json: async () => ({ detail: 'no such case' }) })],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 500 });
      await c.init(ctx);
      await sleep(80);
      assert.equal(ctx.state.source, 'live');
      assert.ok(ctx.state.runtimeStatus, 'runtimeStatus populated for A');
      ctx.setState({ caseId: 'BS-20261103-cafe' });
      await sleep(80);
      assert.equal(ctx.state.source, 'empty');
      assert.equal(ctx.state.case, null);
      assert.equal(ctx.state.runtimeStatus, null, 'A\'s daemon state must not be attributed to B');
      c.render(ctx.state, ctx);
      assert.match(ctx.mount.textContent, /no case BS-20261103-cafe/i, '404 explained for the new selection');
      c.destroy();
    }
    ok();
  }

  // ---- 14. M4 regressions: forward-only follow · follow-control gating · plain copy
  {
    const countClass = (node, cls) => (node.className === cls ? 1 : 0)
      + node.children.reduce((n, ch) => n + countClass(ch, cls), 0);

    // 14a (C02): the follow control only renders when a real case is selected.
    {
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => jsonResponse(liveCase)],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: null, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      c.render(ctx.state, ctx);
      assert.equal(countClass(ctx.mount, 'ctl-follow'), 0,
        'no follow runtime control while nothing is selected');
      ctx.setState({ caseId: REAL_ID });
      await sleep(80);
      assert.equal(ctx.state.source, 'live');
      c.render(ctx.state, ctx);
      assert.equal(countClass(ctx.mount, 'ctl-follow'), 1,
        'follow control appears once a real case is selected');
      c.destroy();
    }

    // 14b (C37): intake case (derived step 1) must never drag a user working on
    // step 3 backward, even after the manual hold expires and later polls land.
    {
      const intakeCase = { ...fixtures.case, case_id: REAL_ID, status: 'intake', phase: null };
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => jsonResponse(intakeCase)],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 3, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 200, holdMs: 60 });
      await c.init(ctx);
      await sleep(320); // hold long expired; several snapshots landed
      assert.equal(ctx.state.source, 'live');
      assert.equal(ctx.state.case.status, 'intake');
      assert.equal(ctx.state.stage, 3, 'follow never moves the user backward');
      assert.deepEqual(ctx.stageCalls, [], 'no auto-navigation attempted at all');
      c.render(ctx.state, ctx);
      assert.match(ctx.mount.textContent, /runtime suggests step 1/,
        'the suggestion line still tells what the runtime suggests');
      c.destroy();
    }

    // 14c (C10): lost connection with a held snapshot -> plain words + the held
    // line; raw Chrome text ('Failed to fetch') never rendered.
    {
      let fail = false;
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => {
          if (fail) throw new TypeError('Failed to fetch');
          return jsonResponse(liveCase);
        }],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 5, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      await sleep(80);
      assert.equal(ctx.state.source, 'live', 'snapshot first');
      fail = true;
      await sleep(120);
      assert.equal(ctx.state.source, 'unavailable');
      assert.ok(ctx.state.case && ctx.state.case.case_id === REAL_ID, 'last live snapshot held');
      assert.match(String(ctx.state.lastError), /Failed to fetch/, 'raw detail kept out of the DOM, in state');
      c.render(ctx.state, ctx);
      const text = ctx.mount.textContent;
      assert.match(text, /We could not reach the runtime\. Showing the last saved view of BS-20261103-163f\./,
        'plain-word unreachable copy naming the held case');
      assert.match(text, /holding last live snapshot: BS-20261103-163f/, 'snapshot-honest line retained');
      assert.doesNotMatch(text, /Failed to fetch|fetch failed|TypeError|runtime unreachable:/,
        'no machine text, no raw wording rendered');
      c.destroy();
    }

    // 14d: a refused response (mismatch) is phrased as refusal, and its
    // human-readable validation detail stays visible (C12-style honesty).
    {
      const ctx = fakeCtx({
        api: countingApi([[/.*/, () => jsonResponse({ ...liveCase, case_id: 'BS-20250101-dead' })]]),
        mocks: fixtures, state: { stage: 5, caseId: REAL_ID, source: 'empty' },
      });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      await sleep(80);
      assert.equal(ctx.state.source, 'unavailable');
      c.render(ctx.state, ctx);
      assert.match(ctx.mount.textContent,
        /The runtime answered, but its data for this case was refused \(case_id mismatch/,
        'refusal copy carries the human validation detail');
      c.destroy();
    }
    // 14e: the follow toggle still behaves (C06's intent) via the control now
    // present AFTER selection: untick -> no auto-move on runtime advance;
    // re-tick -> immediate poll and forward move.
    {
      let phase = 'P3_interpret';
      const api = countingApi([
        [/\/api\/runtime\/cases\//, () => jsonResponse({ ...liveCase, phase })],
        [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
      ]);
      const ctx = fakeCtx({ api, mocks: fixtures, state: { stage: 1, caseId: REAL_ID, source: 'empty' } });
      const c = createController({ pollMs: 25, timeoutMs: 200, holdMs: 100000 });
      await c.init(ctx);
      await sleep(80);
      assert.equal(ctx.state.stage, 5, 'initial forward follow happened');
      c.render(ctx.state, ctx);
      let box = null;
      (function find(n) { if (n.tagName === 'input') box = n; n.children.forEach(find); })(ctx.mount);
      assert.ok(box, 'follow control present after selection');
      box.checked = false;
      box.fire('change');
      assert.equal(c._debug().follow, false, 'untick turns follow off');
      phase = 'P4_hypothesize';            // runtime advances to step 6
      ctx.setState({ stage: 1 });          // user sits back at step 1
      const callsBefore = api.calls.length;
      await sleep(100);
      assert.ok(api.calls.length > callsBefore, 'polling continues while follow is off');
      assert.equal(ctx.state.stage, 1, 'no auto-move while follow is off');
      const t0 = api.calls.length;
      box.checked = true;
      box.fire('change');
      await sleep(80);
      assert.ok(api.calls.length > t0, 're-tick triggers an immediate poll');
      assert.equal(ctx.state.stage, 6, 'follow re-enabled: forward move to the new step');
      c.destroy();
    }
    ok();
  }

  // ---- 15. M4-CONTROLLER2 regressions: Y26 live-without-case · Y14 foreign subject
  {
    // 15a (Y26): source 'live' with case=null — render must NOT throw; it shows
    // the honest empty view instead of dereferencing a null case.
    {
      assert.equal(subjectMismatch({ subject: { patient_ref: 'Patient/A' }, case: { patient_ref: 'Patient/B' } }), true);
      assert.equal(subjectMismatch({ subject: { patient_ref: 'Patient/A' }, case: { patient_ref: 'Patient/A' } }), false);
      assert.equal(subjectMismatch({ case: { patient_ref: 'Patient/B' } }), false, 'unknown subject must not blank a legit case');
      assert.equal(subjectMismatch({ subject: { patient_ref: 'Patient/A' } }), false, 'no case, no mismatch');
      assert.equal(subjectMismatch({}), false);

      const ctx = fakeCtx({
        api: async () => { throw new TypeError('no network in this test'); },
        mocks: fixtures,
        state: { stage: 1, caseId: null, case: null, source: 'live' },
      });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      assert.doesNotThrow(() => c.render(ctx.state, ctx),
        'render() must never throw on forged live-with-no-case state');
      const text = ctx.mount.textContent;
      assert.match(text, /Live spine\. No case is loaded yet\./, 'honest live-without-case view');
      assert.doesNotMatch(text, /Cannot read|case_id/, 'no crash text, no phantom case id');
      c.destroy();
      ok();
    }

    // 15b (Y14): registered subject + case whose patient_ref differs -> refusal
    // copy only; no case details, no derived step shown.
    {
      const ctx = fakeCtx({
        api: async () => { throw new TypeError('no network in this test'); },
        mocks: fixtures,
        state: {
          stage: 1, caseId: null, source: 'live',
          subject: { subject_id: 'SUB-mine', patient_ref: 'Patient/SYN-MINE' },
          case: { ...liveCase, patient_ref: 'Patient/SomeoneElse9999' },
        },
      });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      c.render(ctx.state, ctx);
      const text = ctx.mount.textContent;
      assert.match(text, /Warning: this case belongs to someone else, so it is not shown\./,
        'mismatch is called out in plain words');
      assert.ok(!text.includes(REAL_ID), "a foreign case's id is never shown as this subject's");
      assert.doesNotMatch(text, /runtime suggests|phase P3_interpret|working/,
        'no case details and no derived step for a foreign case');
      c.destroy();
      ok();
    }

    // 15c (Y14): a snapshot arriving from the runtime with a foreign patient_ref
    // must not auto-follow, even with the hold expired and follow on.
    {
      const foreign = { ...liveCase, patient_ref: 'Patient/SomeoneElse9999' };
      const ctx = fakeCtx({
        api: countingApi([
          [/\/api\/runtime\/cases\//, () => jsonResponse(foreign)],
          [/\/api\/runtime\/status$/, () => jsonResponse(fixtures.runtimeStatus)],
        ]),
        mocks: fixtures,
        state: { stage: 1, caseId: REAL_ID, source: 'empty', subject: { patient_ref: 'Patient/SYN-MINE' } },
      });
      const c = createController({ pollMs: 25, timeoutMs: 200, holdMs: 0 });
      await c.init(ctx);
      await sleep(120);
      assert.equal(ctx.state.source, 'live', 'snapshot recorded in state (apply stays honest)');
      assert.equal(ctx.state.stage, 1, 'a foreign-subject case never auto-moves the user');
      assert.deepEqual(ctx.stageCalls, [], 'no navigation attempted at all');
      c.render(ctx.state, ctx);
      assert.match(ctx.mount.textContent, /belongs to someone else/, 'render masks the foreign snapshot');
      c.destroy();
      ok();
    }

    // 15d: guard must not over-fire — matching refs (or unknown subject) render live normally.
    {
      const ctx = fakeCtx({
        api: async () => { throw new TypeError('no network in this test'); },
        mocks: fixtures,
        state: {
          stage: 5, caseId: REAL_ID, source: 'live',
          subject: { patient_ref: liveCase.patient_ref }, // same ref as the case
          case: liveCase,
        },
      });
      const c = createController({ pollMs: 25, timeoutMs: 200 });
      await c.init(ctx);
      c.render(ctx.state, ctx);
      const text = ctx.mount.textContent;
      assert.ok(text.includes(REAL_ID), 'own case renders normally when refs match');
      assert.match(text, /runtime suggests step 5/);
      assert.doesNotMatch(text, /belongs to someone else/);
      c.destroy();
      ok();
    }
  }

  return { checks, realId: REAL_ID, note: 'no network; all timers cleared via destroy' };
}
