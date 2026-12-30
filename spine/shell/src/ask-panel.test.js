// CH4 ask-panel tests. Node-only, no deps, no network (api is a stub).
import assert from 'node:assert/strict';
import mod, {
  REFUSAL_TEXT, validateQuestion, gateAnswer, confidenceLabel, answerChip,
  answerSourceLabel, mockAnswerFor, askLive, answerQuestion,
  toAskAnswerRecord, resetHistory, renderAnswerNode,
} from './ask-panel.js';

// ---------- DOM stub with just enough surface ----------
function makeNode(tag) {
  return {
    tagName: String(tag).toUpperCase(), children: [], _text: '', className: '', type: '',
    dataset: {}, attrs: {}, value: '', disabled: false, maxLength: 0, placeholder: '',
    scrollTop: 0, selectionStart: 0, selectionEnd: 0,
    get scrollHeight() { return this.children.length * 24 + 24; },
    set textContent(v) { this._text = String(v ?? ''); this.children = []; },
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); },
    appendChild(c) { this.children.push(c); return c; },
    removeChild(c) { this.children = this.children.filter((x) => x !== c); return c; },
    get lastChild() { return this.children[this.children.length - 1] || null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return this.attrs[k] ?? null; },
    addEventListener() {},
    focus() { if (this._doc) this._doc.activeElement = this; },
    setSelectionRange(s, e) { this.selectionStart = s; this.selectionEnd = e; },
  };
}
function stubDoc() {
  const doc = { activeElement: null, createElement: null };
  doc.createElement = (t) => { const n = makeNode(t); n._doc = doc; return n; };
  return doc;
}
function stubMount() { const m = makeNode('div'); return m; }
function collectText(node, out = []) { out.push(node._text); node.children.forEach((c) => collectText(c, out)); return out; }

function makeCtx({ mocks, state, api, apiBase = '/api' }) {
  const doc = stubDoc();
  const mount = stubMount();
  const opened = [];
  const set = [];
  return {
    document: doc, mount, mocks, api, apiBase,
    state,
    openSource: (ref) => opened.push(ref),
    setState: (p) => { set.push(p); Object.assign(state, p); },
    _opened: opened, _set: set, _doc: doc,
  };
}

// fetch-compatible stub: returns {ok,status,json()}
function fakeFetch(handler) {
  return async (url, options) => {
    const result = handler(url, options);
    return {
      ok: result.ok !== false,
      status: result.status ?? (result.ok === false ? 500 : 200),
      json: async () => { if (result.throwJson) throw new Error('bad json'); return result.body; },
    };
  };
}

export default async function runTests({ assert: a, fixtures }) {
  a = a || assert;
  const fx = fixtures;

  // ----- fixture sanity (frozen MOCKS.md shapes) -----
  a.equal(fx.capabilities.ask, false, 'core has not published /ask; capabilities.ask must be false');
  a.equal(fx.askAnswer.confidence, 'supported');
  a.ok(fx.askAnswer.evidence_refs.length >= 1);
  a.equal(fx.askAnswer.mock, true);

  // ----- honesty gate: supported + cited renders -----
  const gGood = gateAnswer(fx.askAnswer);
  a.equal(gGood.posture, 'supported');
  a.equal(gGood.answer, fx.askAnswer.answer);
  a.deepEqual(gGood.evidenceRefs, fx.askAnswer.evidence_refs);
  a.equal(gGood.mock, true);

  // ----- honesty gate: confident claim WITHOUT refs is downgraded and hidden -----
  const gBogus = gateAnswer({
    case_id: 'BS-x', question: 'q',
    answer: 'You definitely have condition Z.',
    evidence_refs: [], confidence: 'supported', mock: false,
  });
  a.equal(gBogus.posture, 'insufficient');
  a.equal(gBogus.answer, REFUSAL_TEXT, 'uncited claim text must be REPLACED by the refusal');
  a.ok(!gBogus.answer.includes('condition Z'), 'the uncited claim must never reach the rendered answer');
  a.deepEqual(gBogus.evidenceRefs, []);
  a.ok(gBogus.notes.some((n) => /downgraded/i.test(n)));

  // ----- honesty gate: frozen refusal variant passes through unchanged -----
  const gRefusal = gateAnswer({
    case_id: 'BS-x', question: 'q',
    answer: REFUSAL_TEXT, evidence_refs: [], confidence: 'insufficient', mock: true,
  });
  a.equal(gRefusal.posture, 'insufficient');
  a.equal(gRefusal.answer, REFUSAL_TEXT);
  a.equal(gRefusal.notes.length, 0, 'the canonical refusal needs no extra caveats');

  // ----- refusal string is exactly the MOCKS.md frozen string -----
  a.equal(REFUSAL_TEXT, 'I won\u2019t guess. There is not enough cited evidence.');
  a.ok(REFUSAL_TEXT.includes('\u2019'), 'curly apostrophe per frozen fixture');

  // ----- other downgrade paths -----
  a.equal(gateAnswer(null).posture, 'insufficient');
  a.equal(gateAnswer('not an object').answer, REFUSAL_TEXT);
  a.equal(gateAnswer({ answer: '', confidence: 'supported', evidence_refs: ['DocumentReference/SYN-doc-1'] }).posture, 'insufficient');
  a.equal(gateAnswer({ answer: 'x', confidence: 'definitely_sure', evidence_refs: [] }).posture, 'unsupported');
  a.ok(/not recognized/.test(gateAnswer({ answer: 'x', confidence: 'very', evidence_refs: [] }).notes.join(' ')));
  // empty/ghost refs dropped
  const gDirty = gateAnswer({ answer: 'ok', confidence: 'supported', evidence_refs: ['DocumentReference/SYN-doc-1', '', null, '  '] });
  a.deepEqual(gDirty.evidenceRefs, ['DocumentReference/SYN-doc-1']);
  a.equal(gDirty.posture, 'supported');
  // identifiers are preserved verbatim — never trimmed into valid-looking IDs
  const gPad = gateAnswer({ answer: 'ok', confidence: 'supported', evidence_refs: [' DocumentReference/SYN-doc-9 '] });
  a.deepEqual(gPad.evidenceRefs, [' DocumentReference/SYN-doc-9 '], 'an evidence ref is never rewritten by trimming');
  a.equal(confidenceLabel('supported'), 'Cited');
  a.equal(confidenceLabel('insufficient'), 'Not enough evidence');

  // ----- D10 chip policy: a sample never wears cited chrome (M4-ASK) -----
  a.equal(answerChip({ posture: 'supported', mock: true, mode: 'sample' }), 'Sample', 'mock sample: chip is Sample, not Cited');
  a.equal(answerChip({ posture: 'supported', mock: false, mode: 'sample' }), 'Sample', 'live-mode fixture fallback: chip is Sample');
  a.equal(answerChip({ posture: 'supported', mock: true, mode: 'live' }), 'Sample', 'mock-flagged live record: chip is Sample');
  a.equal(answerChip({ posture: 'supported', mock: false, mode: 'live' }), 'Cited', 'true live cited answer keeps the Cited chip');
  a.equal(answerChip({ posture: 'insufficient', mock: true, mode: 'sample' }), 'Not enough evidence', 'refusal chip unchanged in mock mode');
  a.equal(answerChip({ posture: 'insufficient', mock: false, mode: 'unavailable' }), 'Not enough evidence', 'refusal chip unchanged in live mode');
  a.equal(answerChip({ posture: 'unsupported', mock: false, mode: 'live' }), 'Uncited', 'non-sample postures still use the label map');

  // ----- question validation -----
  a.equal(validateQuestion('  ').ok, false);
  a.equal(validateQuestion('x'.repeat(281)).ok, false);
  a.equal(validateQuestion('What do we know?').ok, true);
  a.equal(validateQuestion('  What do we know?  ').text, 'What do we know?');

  // ----- mock resolver: exact fixture question -> fixture answer; else refusal -----
  const mMatch = mockAnswerFor('what do we know?', { caseId: null }, fx);
  a.equal(mMatch.mode, 'sample');
  a.equal(mMatch.record.answer, fx.askAnswer.answer);
  a.equal(mMatch.record.mock, true);
  const mMiss = mockAnswerFor('Tell me my prognosis', { caseId: 'BS-1' }, fx);
  a.equal(mMiss.mode, 'sample-mismatch');
  a.equal(mMiss.record.answer, REFUSAL_TEXT);
  a.equal(mMiss.record.confidence, 'insufficient');
  a.deepEqual(mMiss.record.evidence_refs, []);
  a.equal(mMiss.record.case_id, 'BS-1');

  // ----- answerSourceLabel honesty -----
  a.match(answerSourceLabel('sample'), /Sample/);
  a.match(answerSourceLabel('sample'), /not about you/);
  a.match(answerSourceLabel('unavailable'), /unavailable/i);
  a.match(answerSourceLabel('live'), /live/i);

  // ----- full flow: live capability FALSE -> never hits network, labeled sample -----
  let fetchCalls = 0;
  const apiNever = async () => { fetchCalls++; return { ok: true, json: async () => ({}) }; };
  const stateNoAsk = { mockMode: false, caseId: 'BS-20261103-a001', capabilities: { ask: false } };
  const ctxNoAsk = makeCtx({ mocks: fx, state: stateNoAsk, api: apiNever });
  const r1 = await answerQuestion('What do we know?', stateNoAsk, ctxNoAsk);
  a.equal(fetchCalls, 0, 'no network when capabilities.ask is false');
  a.equal(r1.posture, 'supported', 'fixture answer is cited, may render');
  a.equal(r1.mock, true, 'mock flag survives');
  a.match(r1.label, /Sample/);
  a.equal(answerChip(r1), 'Sample', 'D10: the live-mode fallback sample answer wears the Sample chip, not Cited');
  a.ok(r1.notes.some((n) => /explicitly-labeled sample/i.test(n)), 'live-mode fallback says endpoint unavailable + labeled sample');

  // unmatched question in live mode -> refusal, not imagination
  const r2 = await answerQuestion('Will I be okay?', stateNoAsk, ctxNoAsk);
  a.equal(r2.posture, 'insufficient');
  a.equal(r2.answer, REFUSAL_TEXT);
  a.ok(r2.notes.some((n) => /No sample answer exists/i.test(n)));

  // ----- live capability TRUE: correct URL, method, body -----
  let seen = null;
  const apiLive = fakeFetch((url, options) => {
    seen = { url, options };
    return { ok: true, body: { case_id: 'BS-9', question: 'What do we know?', answer: 'Cited live answer.', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' } };
  });
  const stateLive = { mockMode: false, caseId: 'BS-9', capabilities: { ask: true } };
  const ctxLive = makeCtx({ mocks: fx, state: stateLive, api: apiLive, apiBase: '/api' });
  const r3 = await answerQuestion('What do we know?', stateLive, ctxLive);
  a.equal(seen.url, '/api/interview/ask', 'uses the CORE-REQUESTS /interview/ask route, never /turn');
  a.equal(seen.options.method, 'POST');
  a.deepEqual(JSON.parse(seen.options.body), { case_id: 'BS-9', question: 'What do we know?' });
  a.equal(r3.posture, 'supported');
  a.equal(r3.mode, 'live');
  a.equal(r3.label, answerSourceLabel('live'));

  // live answer that is uncited-confident is STILL downgraded
  const apiLiveBogus = fakeFetch(() => ({ ok: true, body: { case_id: 'BS-9', question: 'q', answer: 'Confident garbage.', evidence_refs: [], confidence: 'supported' } }));
  const r4 = await answerQuestion('q?', stateLive, makeCtx({ mocks: fx, state: stateLive, api: apiLiveBogus }));
  a.equal(r4.posture, 'insufficient');
  a.ok(!r4.answer.includes('garbage'));

  // a live response flagged mock:true is relabeled sample, not presented as live
  const apiLiveMockFlag = fakeFetch(() => ({ ok: true, body: { ...fx.askAnswer, case_id: 'BS-9' } }));
  const r5 = await answerQuestion('What do we know?', stateLive, makeCtx({ mocks: fx, state: stateLive, api: apiLiveMockFlag }));
  a.equal(r5.mock, true);
  a.match(r5.label, /Sample/, 'mock-flagged live response is labeled sample');

  // ----- live failure paths: explicit error, refusal, nothing invented -----
  const rErr = await askLive('q', stateLive, makeCtx({ mocks: fx, state: stateLive, api: async () => { throw new Error('boom'); } }));
  a.ok(rErr.error && /could not be reached/i.test(rErr.error));
  const r404 = await askLive('q', stateLive, makeCtx({ mocks: fx, state: stateLive, api: fakeFetch(() => ({ ok: false, status: 404, body: {} })) }));
  a.ok(r404.error && /HTTP 404/.test(r404.error));
  const rBadJson = await askLive('q', stateLive, makeCtx({ mocks: fx, state: stateLive, api: fakeFetch(() => ({ ok: true, throwJson: true })) }));
  a.ok(rBadJson.error && /not readable/i.test(rBadJson.error));
  const rNoCase = await askLive('q', { caseId: null, capabilities: { ask: true } }, makeCtx({ mocks: fx, state: {}, api: apiLive }));
  a.ok(rNoCase.error && /No case is selected/.test(rNoCase.error));
  const rCrossCase = await askLive('q', stateLive, makeCtx({ mocks: fx, state: stateLive, api: fakeFetch(() => ({ ok: true, body: { case_id: 'BS-OTHER', answer: 'leak', evidence_refs: ['x'], confidence: 'supported' } })) }));
  a.ok(rCrossCase.error && /different case/.test(rCrossCase.error), 'another case\u2019s answer is never shown');

  const rFlowErr = await answerQuestion('What do we know?', stateLive, makeCtx({ mocks: fx, state: stateLive, api: fakeFetch(() => ({ ok: false, status: 503, body: {} })) }));
  a.equal(rFlowErr.posture, 'insufficient');
  a.equal(rFlowErr.answer, REFUSAL_TEXT);
  a.ok(rFlowErr.notes.some((n) => /Nothing was invented in its place/.test(n)));

  // ----- strict live identity: /ask is UNPUBLISHED, so anonymous/mismatched records die -----
  const idCtx = (body) => makeCtx({ mocks: fx, state: stateLive, api: fakeFetch(() => ({ ok: true, body })) });
  const rNoId = await askLive('What do we know?', stateLive, idCtx({ question: 'What do we know?', answer: 'Cited but anonymous.', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }));
  a.ok(rNoId.error && /no case identity/.test(rNoId.error), 'a supported answer WITHOUT case_id is refused');
  a.ok(!('record' in rNoId));
  const rEmptyId = await askLive('q', stateLive, idCtx({ case_id: '', question: 'q', answer: 'x', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }));
  a.ok(rEmptyId.error && /no case identity/.test(rEmptyId.error), 'an empty case_id is as bad as a missing one');
  const rNoEcho = await askLive('What do we know?', stateLive, idCtx({ case_id: 'BS-9', answer: 'x', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }));
  a.ok(rNoEcho.error && /no question echo/.test(rNoEcho.error), 'a missing question echo is refused');
  const rWrongQ = await askLive('What do we know?', stateLive, idCtx({ case_id: 'BS-9', question: 'Something else entirely', answer: 'x', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }));
  a.ok(rWrongQ.error && /different question/.test(rWrongQ.error), 'an answer to a different question is refused');
  const rArr = await askLive('q', stateLive, idCtx([]));
  a.ok(rArr.error && /malformed/.test(rArr.error), 'an array is not an ask-answer record');
  const rStr = await askLive('q', stateLive, idCtx('supported'));
  a.ok(rStr.error && /malformed/.test(rStr.error), 'a bare string is not an ask-answer record');
  const rNull = await askLive('q', stateLive, idCtx(null));
  a.ok(rNull.error && /malformed/.test(rNull.error), 'null is not an ask-answer record');
  // flow level: fully cited + "supported" but identity-less -> refusal, not live label
  const rFlowNoId = await answerQuestion('What do we know?', stateLive, idCtx({ question: 'What do we know?', answer: 'Cited but anonymous.', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }));
  a.equal(rFlowNoId.posture, 'insufficient');
  a.equal(rFlowNoId.answer, REFUSAL_TEXT);
  a.ok(rFlowNoId.notes.some((n) => /no case identity/.test(n) && /Nothing was invented/.test(n)));

  // ----- explicit sample mode beats an advertised capability: NEVER fetch -----
  let mockWinsCalls = 0;
  const spyApi = async () => { mockWinsCalls++; return { ok: true, status: 200, json: async () => ({ case_id: 'BS-20261103-a001', question: 'What do we know?', answer: 'should never show', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported' }) }; };
  const stateMockAsk = { mockMode: true, source: 'mock', caseId: 'BS-20261103-a001', capabilities: { ask: true } };
  const rMockWins = await answerQuestion('What do we know?', stateMockAsk, makeCtx({ mocks: fx, state: stateMockAsk, api: spyApi }));
  a.equal(mockWinsCalls, 0, 'mockMode=true must never reach a live POST, even with capabilities.ask=true');
  a.equal(rMockWins.mode, 'sample');
  a.equal(rMockWins.mock, true);
  a.match(rMockWins.label, /Sample/);
  a.ok(rMockWins.notes.some((n) => /was NOT contacted/.test(n)), 'the log states the live service was not called');
  const rMockWinsMiss = await answerQuestion('Will I be okay?', stateMockAsk, makeCtx({ mocks: fx, state: stateMockAsk, api: spyApi }));
  a.equal(mockWinsCalls, 0, 'still zero network for an unmatched sample-mode question');
  a.equal(rMockWinsMiss.posture, 'insufficient');
  a.ok(rMockWinsMiss.notes.some((n) => /No sample answer exists/i.test(n)));

  // ----- invalid question never reaches api -----
  let hits = 0;
  const rInvalid = await answerQuestion('   ', stateLive, makeCtx({ mocks: fx, state: stateLive, api: async () => { hits++; return { ok: true, json: async () => ({}) }; } }));
  a.equal(hits, 0);
  a.equal(rInvalid.answer, REFUSAL_TEXT);
  a.ok(rInvalid.notes.some((n) => /Type a question/.test(n)));

  // ----- state.askAnswer record keeps frozen keys and never stores the uncited claim -----
  const rec = toAskAnswerRecord(r4, 'q?', stateLive);
  a.deepEqual(Object.keys(rec).sort(), ['answer', 'case_id', 'confidence', 'evidence_refs', 'mock', 'question'].sort());
  a.equal(rec.confidence, 'insufficient');
  a.deepEqual(rec.evidence_refs, []);
  a.equal(rec.answer, REFUSAL_TEXT, 'the downgraded claim must not linger in shared state either');
  a.equal(toAskAnswerRecord(r3, 'What do we know?', stateLive).confidence, 'supported');

  // ----- render / interaction on the DOM stub -----
  resetHistory();
  const stateMock = { mockMode: true, source: 'mock', caseId: null, capabilities: { ask: false } };
  const ctxR = makeCtx({ mocks: fx, state: stateMock, api: apiNever });
  await mod.init(ctxR);
  a.ok(ctxR.mount.children.some((c) => c.tagName === 'STYLE'), 'scoped style inside own mount only');
  mod.render(stateMock, ctxR);
  const texts0 = collectText(ctxR.mount).join('|');
  a.ok(texts0.includes('Sample mode'), 'intro labels sample mode');
  a.ok(texts0.includes('we say so instead of guessing') || texts0.includes('I won\u2019t guess'), 'honest posture visible before any question');
  const form = ctxR.mount.children.find((c) => c.tagName === 'FORM');
  a.ok(form, 'ask form rendered');
  const input = form.children.find((c) => c.tagName === 'INPUT');
  const submitBtn = form.children.find((c) => c.tagName === 'BUTTON');
  a.equal(submitBtn.type, 'submit');

  // simulate a real submission through the form handler (fixture question)
  input.value = '';
  inputDraftSet(form, input, 'What do we know?');
  await form.onsubmit({ preventDefault() {} });
  const texts1 = collectText(ctxR.mount).join('|');
  a.ok(texts1.includes('What do we know?'), 'question rendered in log');
  a.ok(texts1.includes(fx.askAnswer.answer), 'cited sample answer rendered');
  a.ok(!texts1.includes('Cited'), 'D10 fix: a sample answer no longer wears the "Cited" chip in mock mode either');
  const mt0 = collectNodes(ctxR.mount, (n) => n.className === 'mt')[0];
  a.equal(mt0.children[0]._text, 'Sample', 'map-facing D02: mock chip now reads "Sample" (defect 2 — D02 expectation updated)');
  a.ok(texts1.includes('Sample answer (mock fixture)'), 'source label rendered');
  a.ok(ctxR._set.length >= 1 && ctxR._set[0].askAnswer, 'setState stored askAnswer');
  a.equal(ctxR._set[0].askAnswer.mock, true);

  // source chip opens evidence via ctx.openSource, no network
  const log = collectNodes(ctxR.mount, (n) => n.className === 'ask-log')[0];
  const evBtn = collectNodes(log, (n) => String(n.className).includes('ap-ev'))[0];
  a.ok(evBtn, 'evidence chip rendered for cited answer');
  fetchCalls = 0;
  evBtn.onclick();
  a.deepEqual(ctxR._opened, ['DocumentReference/SYN-doc-1']);
  a.equal(fetchCalls, 0, 'opening a source is local-only');

  // simulate an unmatched question -> refusal message in log
  inputDraftSet(form, input, 'Will I be okay?');
  await form.onsubmit({ preventDefault() {} });
  const texts2 = collectText(ctxR.mount).join('|');
  a.ok(texts2.includes(REFUSAL_TEXT), 'refusal rendered for unmatched question');

  // uncited answer can NEVER be rendered confidently even if pushed through the renderer
  const sneaky = gateAnswer({ answer: 'You are definitely fine.', confidence: 'supported', evidence_refs: [] });
  const sneakyNode = renderAnswerNode(ctxR._doc, sneaky, () => {});
  const sneakyText = collectText(sneakyNode).join('|');
  a.ok(!sneakyText.includes('You are definitely fine.'), 'renderer receives only gated text');
  a.ok(sneakyText.includes('Not enough evidence'), 'confidence chip shows the downgrade');
  a.ok(String(sneakyNode.className).includes('ap-insufficient'), 'downgraded answers render with the dashed style');
  a.equal(answerChip(sneaky), 'Not enough evidence', 'D10 fix keeps the refusal chip even when the record is sample');

  // ----- IX-12: footer is mode-aware; both texts disclaim medical advice -----
  const footTextOf = () => collectNodes(ctxR.mount, (n) => String(n.className).includes('ap-foot'))[0]._text;
  a.ok(footTextOf().startsWith('Sample data only.'), 'mock mode keeps the IX-12 sample footer');
  a.ok(footTextOf().includes('not medical advice'), 'sample footer still disclaims medical advice');
  mod.render({ ...stateMock, mockMode: false, caseId: 'BS-IX12' }, ctxR); // live spine chrome
  const liveFoot = footTextOf();
  a.ok(liveFoot.includes('Answers below are examples, not this person\u0027s data.'), 'IX-12 live text present');
  a.ok(liveFoot.includes('The live question service is not ready yet.'), 'IX-12 live text: service not ready');
  a.ok(liveFoot.includes('not medical advice'), 'live footer also disclaims medical advice');
  a.ok(!liveFoot.includes('Sample data only'), 'IX-12: live mode never claims "Sample data only"');
  mod.render(stateMock, ctxR); // back to sample mode for the destroy check below

  // no innerHTML anywhere in the module source
  const src = (await import('node:fs')).readFileSync(new URL('./ask-panel.js', import.meta.url), 'utf8');
  a.ok(!/innerHTML/.test(src), 'no innerHTML usage');
  const codeOnly = src.split('\n').filter((l) => !l.trim().startsWith('//')).join('\n');
  a.ok(!/sessions\//.test(codeOnly), 'no interview session/turn endpoint usage anywhere in code');

  // destroy cleans the mount
  mod.destroy();
  a.equal(ctxR.mount.children.length, 0, 'destroy empties mount');

  // ----- runtime-tick re-render keeps focus, caret and draft; log scrolls in-pane -----
  resetHistory();
  const stateR2 = { mockMode: true, source: 'mock', caseId: 'BS-F', capabilities: { ask: false } };
  const ctxR2 = makeCtx({ mocks: fx, state: stateR2, api: apiNever });
  await mod.init(ctxR2);
  mod.render(stateR2, ctxR2);
  const formA = ctxR2.mount.children.find((c) => c.tagName === 'FORM');
  const inputA = formA.children.find((c) => c.tagName === 'INPUT');
  inputDraftSet(formA, inputA, 'What do we kn');
  ctxR2._doc.activeElement = inputA; // user is mid-typing
  inputA.selectionStart = 12; inputA.selectionEnd = 12;
  mod.render(stateR2, ctxR2); // a runtime tick re-renders while typing
  const formB = ctxR2.mount.children.find((c) => c.tagName === 'FORM');
  const inputB = formB.children.find((c) => c.tagName === 'INPUT');
  a.notEqual(inputB, inputA, 'the tick rebuilt the DOM (worst case for focus loss)');
  a.equal(ctxR2._doc.activeElement, inputB, 'focus is kept on the ask input across re-renders');
  a.equal(inputB.value, 'What do we kn', 'draft survives the re-render');
  a.equal(inputB.selectionStart, 12, 'caret position restored');
  a.equal(inputB.selectionEnd, 12);
  const scrollWrap = ctxR2.mount.children.find((c) => c.className === 'ask-scroll');
  a.ok(scrollWrap, '.ask-scroll wrapper present (V4 side-pane vocabulary)');
  a.ok(scrollWrap.children.some((c) => c.className === 'ask-log'), 'the log scrolls inside its own wrapper, not the page');
  inputDraftSet(formB, inputB, 'What do we know?');
  await formB.onsubmit({ preventDefault() {} });
  const scroll2 = ctxR2.mount.children.find((c) => c.className === 'ask-scroll');
  a.equal(scroll2.scrollTop, scroll2.scrollHeight, 'log follows new content within the side pane');
  a.ok(scroll2.scrollTop > 0, 'scroll actually moved');
  ctxR2._doc.activeElement = null; // user focused elsewhere
  mod.render(stateR2, ctxR2);
  a.equal(ctxR2._doc.activeElement, null, 'no focus steal when the input was not focused');
  mod.destroy();

  // ----- per-case state: a case switch mid-flight must not leak answers across cases -----
  resetHistory();
  let release1; const gate1 = new Promise((res) => { release1 = res; });
  const apiSlow = async (url, options) => {
    await gate1;
    const sent = JSON.parse(options.body);
    return { ok: true, status: 200, json: async () => ({
      case_id: sent.case_id, question: sent.question,
      answer: 'Answer owned by ' + sent.case_id + '.',
      evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported',
    }) };
  };
  const stateG = { mockMode: false, source: 'live', caseId: 'BS-GEN-1', capabilities: { ask: true } };
  const ctxG = makeCtx({ mocks: fx, state: stateG, api: apiSlow });
  await mod.init(ctxG);
  mod.render(stateG, ctxG);
  const gForm1 = ctxG.mount.children.find((c) => c.tagName === 'FORM');
  const gIn1 = gForm1.children.find((c) => c.tagName === 'INPUT');
  inputDraftSet(gForm1, gIn1, 'What do we know?');
  const inflight = gForm1.onsubmit({ preventDefault() {} });
  a.ok(collectText(ctxG.mount).join('|').includes('Asking'), 'pending state shows while in flight');
  stateG.caseId = 'BS-GEN-2'; // case switches while the response is still coming
  mod.render(stateG, ctxG);
  const midText = collectText(ctxG.mount).join('|');
  a.ok(!midText.includes('What do we know?'), 'case switch wipes the previous case history and draft');
  a.ok(!midText.includes('Asking'), 'stale pending is never shown on the new case');
  release1();
  await inflight;
  const afterText = collectText(ctxG.mount).join('|');
  a.ok(!afterText.includes('Answer owned by BS-GEN-1'), 'the stale in-flight answer never appends to the new case');
  a.equal(ctxG._set.length, 0, 'a stale answer is never written into shared state either');
  // the new case still works end-to-end
  const gForm2 = ctxG.mount.children.find((c) => c.tagName === 'FORM');
  const gIn2 = gForm2.children.find((c) => c.tagName === 'INPUT');
  inputDraftSet(gForm2, gIn2, 'What do we know?');
  await gForm2.onsubmit({ preventDefault() {} });
  const okText = collectText(ctxG.mount).join('|');
  a.ok(okText.includes('Answer owned by BS-GEN-2'), 'current-case answer lands normally');
  a.equal(ctxG._set[0].askAnswer.case_id, 'BS-GEN-2', 'state.askAnswer carries the case captured at question time');
  mod.destroy();

  // ----- destroy mid-flight: a late response appends nothing and stores nothing -----
  resetHistory();
  let release2; const gate2 = new Promise((res) => { release2 = res; });
  const apiLate = async (url, options) => {
    await gate2;
    const sent = JSON.parse(options.body);
    return { ok: true, status: 200, json: async () => ({
      case_id: sent.case_id, question: sent.question,
      answer: 'LATE AFTER DESTROY', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'supported',
    }) };
  };
  const stateD = { mockMode: false, source: 'live', caseId: 'BS-LATE', capabilities: { ask: true } };
  const ctxD = makeCtx({ mocks: fx, state: stateD, api: apiLate });
  await mod.init(ctxD);
  mod.render(stateD, ctxD);
  const dForm = ctxD.mount.children.find((c) => c.tagName === 'FORM');
  const dIn = dForm.children.find((c) => c.tagName === 'INPUT');
  inputDraftSet(dForm, dIn, 'What do we know?');
  const lateP = dForm.onsubmit({ preventDefault() {} });
  mod.destroy();
  release2();
  await lateP;
  a.equal(ctxD._set.length, 0, 'a destroyed panel stores nothing, ever');
  a.equal(ctxD.mount.children.length, 0, 'a destroyed mount stays empty after a late response');
  resetHistory();

  return { flows: 14, downgradesVerified: true, staleGuards: true };
}

// helpers for DOM-stub interaction
function inputDraftSet(form, input, value) {
  input.value = value;
  input.oninput && input.oninput();
}
function collectNodes(node, pred, out = []) {
  if (pred(node)) out.push(node);
  node.children.forEach((c) => collectNodes(c, pred, out));
  return out;
}

runTests.runTests = runTests;
