/* A label is put in words only where it is a label (bug scan of 22 November 2026, S2).
 *
 * The page walked everything it had drawn for a review and rewrote every "D3", "I10" or "Q1" and every list
 * of small numbers: "vitamin D3" was shown as "vitamin explanation 3" and "ferritin 14, 11, 9" as
 * "3 statements from ...", in the answer, in the person's own question and in the titles of their records.
 * Now each field is put in words by who wrote it (plainText, firstRead, claimText), and nothing is walked.
 *
 * The cases and the list of fields are in tests/lanes/swarm/fixtures/plain_words_cases.json, which
 * tests/lanes/swarm/test_swarm_plain_words.py reads too: the page and the sheets cannot drift apart.
 * Run: node --test tests/js/swarm/plain_words.test.mjs. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './domstub.mjs';

installDom();
const page = await import('../../../static/lanes/swarm/page.js');
const { plainText, firstRead, claimText, knownLabels } = page;

const TABLE = JSON.parse(readFileSync(new URL('../../lanes/swarm/fixtures/plain_words_cases.json', import.meta.url), 'utf8'));
const PROBE = TABLE.probe;
const TAG = 'Fieldmark';
const straight = (text) => String(text).replace(/[“”]/g, '"'); // the page writes “ ” where the sheet writes " "

/** run.a[0].b = value for the path "a.0.b" (a number is a place in a list). */
function setPath(run, path, value) {
  const keys = path.split('.');
  let node = run;
  for (const key of keys.slice(0, -1)) node = node[Array.isArray(node) ? Number(key) : key];
  node[Array.isArray(node) ? Number(keys[keys.length - 1]) : keys[keys.length - 1]] = value;
}

function review(variant) {
  const run = JSON.parse(JSON.stringify(TABLE.run));
  for (const [path, value] of Object.entries(variant ? TABLE.runs[variant] : {})) setPath(run, path, value);
  return run;
}

async function openRun(run) {
  const root = document.createElement('div');
  await page.default.mount(root, { nav() {}, api: async (path) => {
    if (path === '/api/swarm/runs') return { runs: [{ id: run.id, question: run.question, status: run.status, created: run.created }] };
    if (path === '/api/swarm/records') return { events: [] };
    return JSON.parse(JSON.stringify(run));
  } });
  await page.default.openRun(run.id);
  await new Promise((r) => setTimeout(r, 0));
  return root;
}

/** Everything a person can read of what is drawn: the text and the tooltips. */
function shown(root) {
  const tips = [];
  const walk = (node) => {
    for (const child of node.childNodes || []) {
      if (child.nodeType !== 1) continue;
      if (child.getAttribute('title')) tips.push(child.getAttribute('title'));
      walk(child);
    }
  };
  walk(root);
  return straight([root.textContent, ...tips].join('\n'));
}

test('a label or a claim number is put in words only where it is one: the same table as the sheets', () => {
  for (const c of TABLE.cases) {
    const run = review(c.run);
    assert.equal(straight(plainText(c.text, run, c.hint ?? null)), straight(c.reads), `${c.text} (${c.why})`);
    // the same words in a first read (written before there was a table) hold no label at all
    assert.equal(straight(firstRead(c.text, run)), straight(c.first ?? c.text), `first read: ${c.text}`);
  }
  assert.ok(TABLE.cases.filter((c) => c.reads === c.text).length >= 20 && TABLE.cases.filter((c) => c.reads !== c.text).length >= 12);
});

test('the word lists are the same on the page, in the sheet and in the table', () => {
  // the sheet's test holds the sheet's lists to the same table
  const words = TABLE.words;
  assert.deepEqual(page.MEDICAL_BEFORE, words.medical_before);
  assert.deepEqual(page.MEDICAL_AFTER, words.medical_after);
  assert.deepEqual(page.PERSON_BEFORE, words.person_before);
  assert.deepEqual(page.VERB_MAKER_BEFORE, words.verb_maker_before);
  assert.deepEqual(page.NOUN_BEFORE, words.noun_before);
  assert.deepEqual(page.SAID_OF_CLAIMS, words.said_of_claims);
});

const DATA = ['14, 11, 9', '(12, 16)', '[3]', '3, 5, 7', '(3, 7, 12)', 'scores; 4, 6, 19', '4,6,19', '1 and 2', '(1) and (2)', '0-3', '7 of 10',
  '2026-07-08', '2.6 mg/dL', '(60-120)', '120/80', '12:30', 'pH 7.4', 'x2', '#12', 'stage 3', 'grade 2', 'D50.9', 'D12',
  'I131', 'I25.10', 'Q1 2027', 'Q4h', 'vitamin D3', 'vitamin D2', 'T12-L1', 'C3, C4, C5', 'HbA1c 6, 7, 8', 'ferritin', 'fell',
  'over', 'three', 'tests', 'was', 'rated', 'pain', 'the', 'and', 'then', 'to', 'of', 'at', 'twice', 'before', 'after'];

test('text with no label, no claim and no record in it comes out as written', () => {
  // Whatever is added to the pass later: numbers, dates, doses, codes and words that name no row, issue, question,
  // claim or record of the review are data, in any order (2,000 sentences made from such pieces, the same every run).
  let seed = 20261122;
  const rnd = (n) => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed % n; };
  const run = review();
  for (let i = 0; i < 2000; i += 1) {
    const text = Array.from({ length: 2 + rnd(8) }, () => DATA[rnd(DATA.length)]).join(' ') + ['.', '', '?', ';'][rnd(4)];
    assert.equal(plainText(text, run), text);
    assert.equal(firstRead(text, run), text);
    assert.equal(plainText(text, run, [0, 1, 2]), text);
  }
});

test('what a label can name is this review\'s own rows, issues and questions, less what its records also use', () => {
  const all = knownLabels(review());
  assert.deepEqual([...all.rows], [['D1', 1], ['D2', 2], ['D3', 3]]);
  for (const id of ['I1', 'I10', 'Q1', 'Q10']) assert.ok(all.ids.has(id), id);
  const fewer = knownLabels(review('records_use_labels')); // a title has "D3", a quoted line "Q2", a first read "I5"
  assert.deepEqual([...fewer.rows], [['D1', 1], ['D2', 2]]);
  assert.ok(!fewer.ids.has('Q2') && !fewer.ids.has('I5') && fewer.ids.has('Q1') && fewer.ids.has('I1'));
  assert.deepEqual([...knownLabels(null).rows, ...knownLabels({ differential: 'junk', issues: [null], seat_questions: 3 }).ids], []);
  // a claim of the first read is not searched for labels; a claim of a later round is
  const run = review();
  assert.equal(claimText({ text: PROBE.text, round: 'read' }, run), PROBE.text);
  assert.equal(claimText({ text: PROBE.text }, run), PROBE.text, 'a claim stored with no round is a first read');
  assert.ok(straight(claimText({ text: PROBE.text, round: 'respond' }, run)).startsWith(PROBE.words));
});

test('each field of a review is searched for labels only if a reviewer wrote it with the table in view', async () => {
  // One field at a time holds a sentence with a real row label and a real list of claims. The page shows it in
  // words where the table says "words", as written where it says "as_written", and not at all where it says "".
  for (const field of TABLE.fields) {
    const run = review();
    setPath(run, field.path, `${TAG} ${PROBE.text}`);
    const root = await openRun(run);
    const text = shown(root);
    const after = [...text.matchAll(new RegExp(`${TAG} `, 'g'))].map((m) => text.slice(m.index + m[0].length, m.index + m[0].length + 80));
    page.default.unmount();
    if (!field.page) {
      assert.deepEqual(after, [], `${field.path} is drawn: say in the table what the page does with it`);
      continue;
    }
    assert.ok(after.length > 0, `${field.path} is not on the page`);
    for (const said of after) assert.ok(said.startsWith(PROBE[field.page]), `${field.path} (${field.who}): ${said}`);
  }
});

test('the page of a review with the scan\'s sentences shows each as stored, in the answer, the question and the titles', async () => {
  const run = review();
  const said = TABLE.cases.filter((c) => c.reads === c.text && !c.run && !c.hint).map((c) => c.text);
  run.question = 'Is my vitamin D3 dose right, given ferritin 14, 11, 9 this year?';
  run.records[1].title = 'Started Vitamin D3 2000 IU';
  run.synthesis.text = `Not resolved — AI draft. ${said.slice(0, 9).join(' ')} D1 leads (claims 0 and 1).`;
  run.synthesis.points = said.slice(9);
  run.claims[3].text = 'Vitamin D3 2000 IU daily is on the medicine list; a D2 biopsy was normal (claims 3, 4).';
  const stored = JSON.stringify(run);
  const root = await openRun(run);
  const text = shown(root);
  for (const sentence of [...said, run.question, run.records[1].title, run.claims[3].text]) assert.ok(text.includes(straight(sentence)), sentence);
  for (const wrong of ['vitamin explanation', 'Vitamin explanation', 'explanation 50', 'explanation 12', 'an issue (hypertension)', 'a question 2027']) {
    assert.ok(!text.includes(wrong), wrong);
  }
  assert.ok(!/statements? from [^.]*this year/.test(text), 'the values in the question are the person\'s own');
  assert.ok(text.includes('explanation 1 leads (2 statements from "Lab report" (3 October 2026))'), 'a real label is still put in words');
  assert.equal(JSON.stringify(run), stored, 'drawing a review changes nothing in it');
  page.default.unmount();
});

test('a running review says which two explanations are being compared by their numbers in the table', async () => {
  // the engine's progress line holds the two rows' ids; the walk over the page used to put them in words
  const run = review();
  Object.assign(run, { status: 'running', released_at: null, synthesis: null,
    progress: { seconds: 300, calls: 9, tokens: 500, in_flight: 1, now: [{ role: 'judge', doing: 'comparing D1 with D2' }] } });
  const root = await openRun(run);
  assert.ok(shown(root).includes('Comparison of the explanations is comparing explanation 1 with explanation 2'));
  page.default.unmount();
});

test('nothing walks what was drawn: text reaches the page already in its words', async () => {
  // a page element that is no field of the review (a heading, a button, a chip of the kit) is never rewritten,
  // whatever it says; the old pass rewrote every text node under the run view
  const source = readFileSync(new URL('../../../static/lanes/swarm/page.js', import.meta.url), 'utf8');
  assert.ok(!/nodeType\s*===\s*3/.test(source) && !/\.data\s*=/.test(source), 'no pass over text nodes');
  assert.ok(!/scrubPlumbing/.test(source));
  const run = review();
  run.roster[0].model = 'D1 model (claims 0 and 1)'; // a model name is the operator's, not a reviewer's
  const root = await openRun(run);
  assert.ok(shown(root).includes('D1 model (claims 0 and 1)'));
  page.default.unmount();
});
