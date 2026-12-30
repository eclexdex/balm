// CH5 doctor-sheet tests. Run: node tests/run.js CH5  (from shell/)
// or node shell/tests/run.js CH5 (from spine root).
import {
  buildSheetModel, layoutFor, readingGrade, countSyllables,
  PHONE_W, A4_W, TWO_COL_MIN, PRINT_COLUMNS,
} from './doctor-sheet.js';
import mod from './doctor-sheet.js';

// Minimal DOM stub sufficient for render(). Tracks children so firstChild/
// lastChild/removeChild/appendChild behave like a real (textless) DOM.
function stubNode(tag) {
  const children = [];
  const n = {
    tag, children,
    className: '', textContent: '', attrs: {},
    get firstChild() { return children[0] || null; },
    get lastChild() { return children[children.length - 1] || null; },
    setAttribute(k, v) { n.attrs[k] = String(v); },
    getAttribute(k) { return k in n.attrs ? n.attrs[k] : null; },
    appendChild(c) { children.push(c); return c; },
    removeChild(c) { const i = children.indexOf(c); if (i >= 0) children.splice(i, 1); return c; },
    addEventListener() {},
  };
  return n;
}
function stubDoc() {
  return { createElement: (tag) => stubNode(tag) };
}
function stubDocWithGrid(gridTemplateColumns) {
  const d = stubDoc();
  d.defaultView = { getComputedStyle: () => ({ gridTemplateColumns }) };
  return d;
}
function stubMount(clientWidth) {
  const children = [];
  const m = {
    children,
    clientWidth,
    get firstChild() { return children[0] || null; },
    get lastChild() { return children[children.length - 1] || null; },
    appendChild(c) { children.push(c); return c; },
    removeChild(c) { const i = children.indexOf(c); if (i >= 0) children.splice(i, 1); return c; },
  };
  return m;
}

// Walk the stub tree by className to locate a node (helper for assertions).
function findClass(root, cls) {
  if (root.className === cls) return root;
  for (const c of root.children || []) {
    const hit = findClass(c, cls);
    if (hit) return hit;
  }
  return null;
}
function findAll(root, pred, out = []) {
  if (pred(root)) out.push(root);
  for (const c of root.children || []) findAll(c, pred, out);
  return out;
}

export default async function runTests({ assert, fixtures }) {
  const syn = fixtures.synthesis;

  // 1. buildSheetModel maps the frozen synthesis fixture exactly.
  const m = buildSheetModel(syn);
  assert.equal(m.empty, false);
  assert.equal(m.title, 'Your visit sheet');
  assert.equal(m.caseId, 'BS-20261103-a001');
  assert.equal(m.status, 'mock');
  assert.equal(m.summary, 'We have one test note. We need more facts.');
  assert.equal(m.cited.length, 1, 'the one fixture finding is cited');
  assert.equal(m.uncited.length, 0);
  assert.equal(m.cited[0].refs[0], 'DocumentReference/SYN-doc-1');
  assert.equal(m.questions.length, 2);
  assert.equal(m.nextSteps.length, 2);
  assert.equal(m.missing.length, 1);
  assert.equal(m.counts.sources, 1);

  // 2. A finding with NO evidence_refs is downgraded, never rendered as known.
  const uncitedSyn = {
    case_id: 'BS-20261103-a002', status: 'mock', title: 't', summary: 's',
    findings: [{ text: 'A claim with no source.', evidence_refs: [], confidence: 'observed' }],
    questions: [], next_steps: [], missing: [], evidence_refs: [],
  };
  const um = buildSheetModel(uncitedSyn);
  assert.equal(um.cited.length, 0, 'uncited claim is not "what we know"');
  assert.equal(um.uncited.length, 1, 'uncited claim downgraded to "not yet confirmed"');
  assert.equal(um.uncited[0].text, 'A claim with no source.');

  // 3. null / non-object synthesis -> honest empty (no fabricated sheet).
  assert.equal(buildSheetModel(null).empty, true);
  assert.equal(buildSheetModel(undefined).empty, true);
  assert.equal(buildSheetModel([]).empty, true);
  // A structurally-valid but sparse object is NOT "empty": it renders an honest
  // all-sections-"nothing yet" sheet rather than a fabricated answer.
  const sparse = buildSheetModel({});
  assert.equal(sparse.empty, false);
  assert.equal(sparse.counts.findings, 0);
  assert.equal(sparse.counts.questions, 0);

  // 4. layoutFor: phone = 1 column, wide screen = 2 columns.
  assert.deepEqual(layoutFor(PHONE_W), { width: PHONE_W, columns: 1, name: 'phone' });
  assert.deepEqual(layoutFor(320), { width: 320, columns: 1, name: 'phone' });
  assert.deepEqual(layoutFor(TWO_COL_MIN), { width: TWO_COL_MIN, columns: 2, name: 'wide' });
  assert.equal(layoutFor(900).columns, 2);
  // A4 is ~794px — narrower than the 860px screen breakpoint — so on screen it is
  // one column; but A4/letter PRINT is always two columns (lead `@media print`).
  assert.equal(layoutFor(A4_W).columns, 1, 'A4 viewport is under the screen breakpoint');
  assert.equal(PRINT_COLUMNS, 2, 'A4/letter print always two columns');

  // 5. readingGrade: finite, lower for plainer text; syllables sane.
  assert.equal(countSyllables('cat'), 1);
  assert.equal(countSyllables('banana'), 3);
  const plain = readingGrade('I see a cat.');
  const dense = readingGrade('The subsequent implementation of the aforementioned procedure necessitates extensive deliberation.');
  assert.ok(typeof plain === 'number' && Number.isFinite(plain));
  assert.ok(plain < dense, 'plain text scores a lower (simpler) grade than dense text');
  assert.equal(readingGrade(''), null);

  // 6. Render smoke at PHONE width on a stub DOM.
  assert.equal(typeof mod.init, 'function');
  assert.equal(typeof mod.render, 'function');
  assert.equal(typeof mod.destroy, 'function');

  const doc = stubDoc();
  const mount = stubMount(PHONE_W);
  await mod.init({ mount, document: doc });
  mod.render({ synthesis: syn, mockMode: false, source: 'live' }, { mount, document: doc });

  const article = mount.children.find((c) => c.tag === 'article');
  assert.ok(article, '.dsheet article rendered');
  assert.equal(article.className, 'dsheet');
  assert.equal(article.getAttribute('data-layout'), 'phone');
  assert.equal(article.getAttribute('data-columns'), '1');

  // D23: a "Print this sheet" button (btn quiet) renders above the article.
  const printBtn = mount.children.find((c) => c.tag === 'button');
  assert.ok(printBtn, 'print button rendered for a non-empty sheet');
  assert.ok(printBtn.className.includes('btn'), 'print button carries btn class');
  assert.ok(printBtn.className.includes('quiet'), 'print button carries quiet class');
  assert.ok(printBtn.className.includes('ds-print'), 'print button scoped for @media print hiding');
  assert.equal(printBtn.textContent, 'Print this sheet');
  assert.equal(printBtn.getAttribute('type'), 'button');
  assert.ok(mount.children.indexOf(printBtn) < mount.children.indexOf(article),
    'print button rendered above the article');

  // header + disclaimer present
  const h1 = findClass(article, null) || article.children.find((c) => c.tag === 'h1');
  const headings = findAll(article, (c) => c.tag === 'h2').map((c) => c.textContent);
  for (const want of ['What we know', "What we don't know yet", 'Questions to ask', 'What to do next']) {
    assert.ok(headings.includes(want), `section "${want}" rendered`);
  }
  const nma = findAll(article, (c) => c.className === 'nma');
  assert.equal(nma.length, 1, 'medical-advice disclaimer present');
  assert.ok(nma[0].textContent.includes('not medical advice'), 'disclaimer states not medical advice');

  // every confirmed finding carries its (muted) source ref label
  const srcs = findAll(article, (c) => c.className === 'src');
  assert.equal(srcs.length, 1);
  assert.equal(srcs[0].textContent, '(DocumentReference/SYN-doc-1)');

  // footer: honest source wording (refs are muted labels, not links)
  const foot = findClass(article, 'dfoot');
  assert.ok(foot, 'footer rendered');
  const footText = findAll(foot, (c) => typeof c.textContent === 'string' && c.textContent)
    .map((c) => c.textContent).join(' ');
  assert.ok(footText.includes('source refs are shown where supplied'),
    'footer says refs shown where supplied');
  assert.ok(!footText.includes('every point links to its source'),
    'footer does not falsely claim every point links to a source');

  // A4/print structural readiness: the body is exactly two columns (left/right),
  // which the lead's `@media print` lays out as `1fr 1fr`.
  const cols = findAll(article, (c) => c.className === 'cols');
  assert.equal(cols.length, 1);
  assert.equal(cols[0].children.length, 2, 'two body columns: what-we-know | questions');

  // Wide screen (>= 860px) renders two columns on screen too.
  const docWide = stubDoc();
  const mountWide = stubMount(900);
  await mod.init({ mount: mountWide, document: docWide });
  mod.render({ synthesis: syn, mockMode: false, source: 'live' }, { mount: mountWide, document: docWide });
  const artWide = mountWide.children.find((c) => c.tag === 'article');
  assert.equal(artWide.getAttribute('data-columns'), '2', 'wide screen = two columns');
  assert.equal(artWide.getAttribute('data-layout'), 'wide');

  // D22: the hint derives from the RENDERED grid when a computed style is
  // available, not from mount.clientWidth (which can disagree with the media
  // query). A 2-track grid forces '2'/'wide' even at a narrow clientWidth…
  const docGrid2 = stubDocWithGrid('1fr 1fr');
  const mountGrid2 = stubMount(PHONE_W); // 390px -> layoutFor() would say 1 column
  await mod.init({ mount: mountGrid2, document: docGrid2 });
  mod.render({ synthesis: syn, mockMode: false, source: 'live' }, { mount: mountGrid2, document: docGrid2 });
  const artGrid2 = mountGrid2.children.find((c) => c.tag === 'article');
  assert.equal(artGrid2.getAttribute('data-columns'), '2', 'computed 2 tracks override narrow clientWidth');
  assert.equal(artGrid2.getAttribute('data-layout'), 'wide');

  // …and a single-track grid forces '1'/'phone' even at a wide clientWidth.
  const docGrid1 = stubDocWithGrid('minmax(0px, 1fr)');
  const mountGrid1 = stubMount(900); // 900px -> layoutFor() would say 2 columns
  await mod.init({ mount: mountGrid1, document: docGrid1 });
  mod.render({ synthesis: syn, mockMode: false, source: 'live' }, { mount: mountGrid1, document: docGrid1 });
  const artGrid1 = mountGrid1.children.find((c) => c.tag === 'article');
  assert.equal(artGrid1.getAttribute('data-columns'), '1', 'computed 1 track overrides wide clientWidth');
  assert.equal(artGrid1.getAttribute('data-layout'), 'phone');

  // 7. Injection safety: raw markup in a finding is rendered as text, not HTML.
  const evilSyn = {
    case_id: 'BS-x', status: 'mock', title: 't', summary: 's',
    findings: [{ text: '<img src=x onerror=alert(1)>', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'observed' }],
    questions: [], next_steps: [], missing: [], evidence_refs: [],
  };
  const doc2 = stubDoc();
  const mount2 = stubMount(PHONE_W);
  await mod.init({ mount: mount2, document: doc2 });
  mod.render({ synthesis: evilSyn, mockMode: true, source: 'mock' }, { mount: mount2, document: doc2 });
  const art2 = mount2.children.find((c) => c.tag === 'article');
  const evilText = findAll(art2, (c) => typeof c.textContent === 'string' && c.textContent.includes('<img'))
    .map((n) => n.textContent);
  assert.equal(evilText.length, 1, 'evil finding text rendered once');
  assert.ok(evilText[0].includes('<img src=x'), 'markup kept as literal text (textContent, not innerHTML)');
  // mock mode labels sample data
  const chip = findAll(art2, (c) => c.className === 'ds-chip');
  assert.equal(chip.length, 1, 'sample-data chip shown in mock mode');
  assert.equal(chip[0].textContent, 'sample data');

  // 8. Live (non-mock) empty synthesis -> honest empty, no fake fallback.
  const doc3 = stubDoc();
  const mount3 = stubMount(A4_W);
  await mod.init({ mount: mount3, document: doc3 });
  mod.render({ synthesis: null, mockMode: false, source: 'live' }, { mount: mount3, document: doc3 });
  const art3 = mount3.children.find((c) => c.tag === 'article');
  assert.ok(art3);
  const emptyMsg = findAll(art3, (c) => c.className === 'ds-empty');
  assert.equal(emptyMsg.length, 1);
  assert.ok(emptyMsg[0].textContent.includes('not ready yet'), 'honest empty state for live subject');
  assert.equal(art3.getAttribute('data-columns'), '1', 'A4 viewport (< 860px breakpoint) = one screen column');
  const emptyPrintBtn = mount3.children.find((c) => c.tag === 'button');
  assert.ok(emptyPrintBtn, 'print button also present in the empty state (D23@F)');
  assert.equal(emptyPrintBtn.textContent, 'Print this sheet');

  // 8b. Mixed cited/uncited sheet: footer wording stays honest when some
  // findings are uncited (never claims "every point links to its source").
  const mixedSyn = {
    case_id: 'BS-mixed', status: 'mock', title: 'Mixed', summary: 'Mixed summary.',
    findings: [
      { text: 'A cited claim.', evidence_refs: ['DocumentReference/SYN-doc-1'], confidence: 'observed' },
      { text: 'An uncited claim.', evidence_refs: [], confidence: 'observed' },
    ],
    questions: [], next_steps: [], missing: [], evidence_refs: [],
  };
  const mm = buildSheetModel(mixedSyn);
  assert.equal(mm.cited.length, 1, 'mixed sheet has one cited finding');
  assert.equal(mm.uncited.length, 1, 'mixed sheet downgrades one uncited finding');
  const docM = stubDoc();
  const mountM = stubMount(PHONE_W);
  await mod.init({ mount: mountM, document: docM });
  mod.render({ synthesis: mixedSyn, mockMode: false, source: 'live' }, { mount: mountM, document: docM });
  const artM = mountM.children.find((c) => c.tag === 'article');
  const footM = findClass(artM, 'dfoot');
  assert.ok(footM, 'mixed sheet renders a footer');
  const footTextM = findAll(footM, (c) => typeof c.textContent === 'string' && c.textContent)
    .map((c) => c.textContent).join(' ');
  assert.ok(footTextM.includes('source refs are shown where supplied'),
    'mixed sheet footer states refs shown where supplied');
  assert.ok(!footTextM.includes('every point links to its source'),
    'mixed sheet footer does not falsely claim every point links');
  assert.ok(footTextM.includes('2 findings'), 'mixed sheet counts both findings');

  // 9. destroy clears the mount.
  mod.destroy({ mount: mount });
  assert.equal(mount.children.length, 0);

  // 10. No auto-boot / no window dependency in Node.
  assert.equal(typeof globalThis.window, 'undefined');

  return {
    cited: m.counts.cited,
    questions: m.counts.questions,
    nextSteps: m.counts.nextSteps,
    missing: m.counts.missing,
    grade: m.readingGrade,
    layouts: { phone: layoutFor(PHONE_W).columns, wide: layoutFor(900).columns, print: PRINT_COLUMNS },
  };
}
