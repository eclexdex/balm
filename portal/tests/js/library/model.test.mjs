/* Library model tests (pure). Run: node --test tests/js/library/ */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  COPY, DEADLINES, EXAMPLE_SEARCHES, QUERY_MAX,
  actionError, checkQuery, checkYear, citeKey, consentCopy, corpusCount, docIdOf,
  errorKind, excerpt, exportMeta, filterItems, isConsentBlock, leadText, metaLine,
  notesLabel, okDocId, parseTags, resultsSummary, savePayload, searchError,
  shelfItem, shortAuthors, tagCloud, withDeadline,
} from '../../../static/lanes/library/model.js';

test('okDocId mirrors the server charset', () => {
  for (const ok of ['pubmed:42927914', '00000001', 'doi:10.1000/x', 'pmc-42.a_b']) {
    assert.ok(okDocId(ok), ok);
  }
  for (const bad of ['', 'a b', '../etc/passwd', 'x'.repeat(65), 'a"b', "a'b"]) {
    assert.ok(!okDocId(bad), bad);
  }
});

test('docIdOf prefers the server doc_id and restores the prefix of a bare PubMed number', () => {
  assert.equal(docIdOf({ doc_id: 'pubmed:41562834', pmid: '41562834' }), 'pubmed:41562834');
  assert.equal(docIdOf({ pmid: '41562834' }), 'pubmed:41562834');
  // an id that already names its source is never prefixed twice
  assert.equal(docIdOf({ pmid: 'pmc:PMC12821589' }), 'pmc:PMC12821589');
  assert.equal(docIdOf({ doc_id: 'doi:10.1/x' }), 'doi:10.1/x');
  assert.equal(docIdOf({}), '');
  assert.equal(docIdOf(null), '');
});

test('parseTags lowercases, dedupes, flags bad tokens, caps at 12', () => {
  const r = parseTags('Cardio, cardio renal-2  b@d! "quoted"');
  assert.deepEqual(r.tags, ['cardio', 'renal-2']);
  assert.deepEqual(r.bad, ['b@d!', '"quoted"']);
  const many = parseTags(Array.from({ length: 20 }, (_, i) => `t${i}`).join(' '));
  assert.equal(many.tags.length, 12);
  assert.equal(many.bad.length, 0);
  assert.equal(parseTags('').tags.length, 0);
  assert.equal(parseTags(null).tags.length, 0);
});

test('checkQuery stops an empty, one-letter or over-long search in plain words', () => {
  for (const empty of ['', '   ', null, undefined]) {
    const r = checkQuery(empty);
    assert.equal(r.ok, false);
    assert.match(r.message, /Type what you want to read about/);
  }
  const one = checkQuery(' a ');
  assert.equal(one.ok, false);
  assert.match(one.message, /at least two letters/);
  const long = checkQuery('x'.repeat(QUERY_MAX + 1));
  assert.equal(long.ok, false);
  assert.match(long.message, /too long/);
  // no message ever repeats the server validator ("query must be 2..300 chars")
  for (const r of [checkQuery(''), one, long]) assert.doesNotMatch(r.message, /query|chars|\.\./);
  assert.deepEqual(checkQuery('  ankle   ganglion \n cyst '), { ok: true, query: 'ankle ganglion cyst', message: '' });
  assert.equal(checkQuery('x'.repeat(QUERY_MAX)).ok, true);
});

test('checkYear accepts empty or a real year only', () => {
  assert.deepEqual(checkYear(''), { ok: true, year: null, message: '' });
  assert.deepEqual(checkYear(undefined), { ok: true, year: null, message: '' });
  assert.deepEqual(checkYear('2018'), { ok: true, year: 2018, message: '' });
  for (const bad of ['18', '1899', '2101', '20x8', '2018.5']) {
    const r = checkYear(bad);
    assert.equal(r.ok, false, bad);
    assert.match(r.message, /four-digit year/);
  }
});

test('shortAuthors shortens a list or a "A; B" string and is empty when unknown', () => {
  assert.equal(shortAuthors(['Ada Synthetic', 'Bo Fabricated']), 'Ada Synthetic, Bo Fabricated');
  assert.equal(shortAuthors(['A', 'B', 'C', 'D', 'E']), 'A, B, C, et al.');
  assert.equal(shortAuthors('A; B; C; D'), 'A, B, C, et al.');
  assert.equal(shortAuthors(['A', 'B', 'C', 'D'], 6), 'A, B, C, D');
  assert.equal(shortAuthors([' ', '']), '');
  assert.equal(shortAuthors([]), '');
  assert.equal(shortAuthors(undefined), '');
});

test('metaLine is journal and year, never an id', () => {
  assert.equal(metaLine({ journal: 'J Tests', year: 2026, pmid: '7', doc_id: 'pubmed:7' }), 'J Tests · 2026');
  assert.equal(metaLine({ journal: 'J' }), 'J');
  assert.equal(metaLine({ year: 2020 }), '2020');
  assert.equal(metaLine({ year: 0, pmid: '7' }), '');
  assert.equal(metaLine({}), '');
  assert.equal(metaLine(null), '');
});

test('excerpt collapses whitespace and cuts at a word with an ellipsis', () => {
  assert.equal(excerpt('  short   text\nhere '), 'short text here');
  const long = 'Ganglion cysts are the most common soft tissue tumor of the hand and ankle, '.repeat(8);
  const out = excerpt(long, 100);
  assert.ok(out.length <= 101, String(out.length));
  assert.ok(out.endsWith('…'));
  assert.ok(!/\s…$/.test(out));
  assert.ok(long.startsWith(out.slice(0, -1)));          // a real prefix, nothing invented
  assert.equal(excerpt('x'.repeat(300), 50), `${'x'.repeat(50)}…`); // no space to cut at
  assert.equal(excerpt(null), '');
});

test('resultsSummary and notesLabel read as plain counts', () => {
  assert.equal(resultsSummary(8, 'ankle lump'), '8 papers for “ankle lump”, closest match first');
  assert.equal(resultsSummary(1, 'x y'), '1 paper for “x y”, closest match first');
  assert.equal(resultsSummary(3, ''), '3 papers, closest match first');
  assert.equal(notesLabel(0), 'Notes');
  assert.equal(notesLabel(undefined), 'Notes');
  assert.equal(notesLabel(1), 'Notes (1)');
  assert.equal(notesLabel(4), 'Notes (4)');
});

test('leadText and corpusCount: the index size is optional decoration', () => {
  assert.equal(leadText(null), COPY.lead);
  assert.equal(leadText(0), COPY.lead);
  assert.equal(leadText(686663), 'A searchable index of 686,663 published medical papers, kept on BALM’s own servers.');
  assert.equal(corpusCount({ corpus: { documents: 686663 } }), 686663);
  // the engine's own /stats nests the count; an old server passes that through
  assert.equal(corpusCount({ corpus: { totals: { documents: 686663, chunks: 1 }, db: '/x' } }), 686663);
  assert.equal(corpusCount({ corpus: null, degraded: true }), null);
  assert.equal(corpusCount({ corpus: { documents: 0 } }), null);
  assert.equal(corpusCount({}), null);
  assert.equal(corpusCount(null), null);
});

test('the page copy says what the Library is, that it is private, and that it is not advice', () => {
  assert.match(COPY.lead, /searchable index of published medical papers/);
  assert.match(COPY.lead, /BALM’s own servers/);
  assert.match(COPY.private, /not sent to outside companies/);
  assert.match(COPY.notAdvice, /background reading/);
  assert.match(COPY.notAdvice, /not your own case/);
  assert.equal(COPY.steps.length, 3);
  assert.deepEqual(COPY.steps.map((s) => s[0]), ['Search', 'Open a paper', 'Save it to your shelf']);
  assert.ok(EXAMPLE_SEARCHES.length >= 3);
  for (const ex of EXAMPLE_SEARCHES) assert.equal(checkQuery(ex).ok, true, ex);
  // no internal vocabulary reaches the screen through the copy
  const all = JSON.stringify(COPY) + JSON.stringify(EXAMPLE_SEARCHES);
  for (const word of ['litsearch', 'engine', 'corpus', 'fleet', 'pmid', 'doc_id', 'degraded']) {
    assert.ok(!all.toLowerCase().includes(word), word);
  }
});

test('savePayload builds the POST body from a hit', () => {
  const hit = { pmid: '00000001', title: 'T', journal: 'J', year: 2026, snippet: 'S', score: 0.9 };
  assert.deepEqual(savePayload(hit, ['cardio']), {
    doc_id: 'pubmed:00000001', title: 'T', journal: 'J', year: 2026,
    snippet: 'S', score: 0.9, tags: ['cardio'],
  });
  const withId = savePayload({ doc_id: 'doi:10.1/x', title: 'D', score: null });
  assert.equal(withId.doc_id, 'doi:10.1/x');
  assert.equal(withId.score, null);
  assert.deepEqual(withId.tags, []);
  assert.ok(!('authors' in withId));
  assert.equal(savePayload({ doc_id: 'pubmed:1', authors: ['A', 'B'] }).authors, 'A; B');
  assert.equal(savePayload({ doc_id: 'pubmed:1', authors: 'A; B' }).authors, 'A; B');
});

test('filterItems matches q across fields and tag exactly', () => {
  const items = [
    { title: 'Alpha cardiac', journal: 'J', authors: 'A', tags: ['cardio', 'core'] },
    { title: 'Beta renal', journal: 'Kidney Int', authors: 'Bo', tags: ['renal'] },
  ];
  assert.equal(filterItems(items, {}).length, 2);
  assert.equal(filterItems(items, { q: 'CARDIAC' }).length, 1);
  assert.equal(filterItems(items, { q: 'kidney' }).length, 1);
  assert.equal(filterItems(items, { q: 'bo' }).length, 1);          // authors
  assert.equal(filterItems(items, { tag: 'cardio' }).length, 1);
  assert.equal(filterItems(items, { tag: 'Cardio' }).length, 1);    // casefold
  assert.equal(filterItems(items, { q: 'zzz' }).length, 0);
  assert.equal(filterItems(null, {}).length, 0);
});

test('tagCloud counts and sorts', () => {
  const items = [
    { tags: ['a', 'b'] }, { tags: ['a'] }, { tags: [] }, {}, { tags: ['c'] },
  ];
  assert.deepEqual(tagCloud(items), [
    { tag: 'a', n: 2 }, { tag: 'b', n: 1 }, { tag: 'c', n: 1 },
  ]);
  assert.deepEqual(tagCloud([]), []);
});

test('shelfItem finds a saved paper by its id', () => {
  const items = [{ id: 'i1', doc_id: 'pubmed:1' }, { id: 'i2', doc_id: 'pubmed:2' }];
  assert.equal(shelfItem(items, 'pubmed:2').id, 'i2');
  assert.equal(shelfItem(items, 'pubmed:3'), null);
  assert.equal(shelfItem(items, ''), null);
  assert.equal(shelfItem(null, 'pubmed:1'), null);
});

test('errorKind maps every failure shape to a plain kind', () => {
  const kind = (e) => errorKind(e);
  // deadlines: ours, the server's 504, a proxy's 504 (kit code "network")
  assert.equal(kind({ code: 'client_timeout', status: 0 }), 'timeout');
  assert.equal(kind({ code: 'ai_timeout', status: 503 }), 'timeout');   // a 503 that is NOT "unavailable"
  assert.equal(kind({ code: 'network', status: 504 }), 'timeout');
  assert.equal(kind({ code: 'bad_request', status: 408 }), 'timeout');
  // service down or refusing
  assert.equal(kind({ code: 'ai_unavailable', status: 503 }), 'unavailable');
  assert.equal(kind({ code: 'network', status: 502 }), 'unavailable');
  assert.equal(kind({ code: 'ai_truncated', status: 503 }), 'unavailable');
  // the browser could not reach BALM at all
  assert.equal(kind({ code: 'network', status: 0, message: 'network error' }), 'network');
  // consent walls carry the scope in the message
  assert.equal(kind({ code: 'consent_required', status: 409, message: 'literature' }), 'consent-literature');
  assert.equal(kind({ code: 'consent_required', status: 409, message: 'store' }), 'consent-store');
  assert.equal(kind({ code: 'bad_request', status: 400, message: 'query must be 2..300 chars' }), 'invalid');
  assert.equal(kind({ code: 'not_found', status: 404 }), 'missing');
  assert.equal(kind({ code: 'rate_limited', status: 429 }), 'busy');
  assert.equal(kind({ code: 'auth_required', status: 401 }), 'signed-out');
  assert.equal(kind({ name: 'AbortError', message: 'signal is aborted without reason' }), 'aborted');
  assert.equal(kind({ code: 'internal', status: 500 }), 'other');
  assert.equal(kind(null), 'other');
});

test('searchError gives one plain sentence and says whether a retry makes sense', () => {
  const slow = searchError({ code: 'ai_timeout', status: 503, message: 'The AI took too long to answer. Please try again.' });
  assert.deepEqual(slow, { kind: 'timeout', text: 'The literature search is taking too long. Try again.', retry: true });
  assert.equal(searchError({ code: 'client_timeout' }).text, slow.text);
  const down = searchError({ code: 'ai_unavailable', status: 503, message: 'AI temporarily unavailable' });
  assert.equal(down.kind, 'unavailable');
  assert.match(down.text, /not available right now/);
  assert.equal(down.retry, true);
  const net = searchError({ code: 'network', status: 0, message: 'network error' });
  assert.match(net.text, /could not be reached/);
  const bad = searchError({ code: 'bad_request', status: 400, message: 'query must be 2..300 chars' });
  assert.equal(bad.retry, false);
  // whatever the server or the browser said is never what the member reads
  const raw = ['query must be 2..300 chars', 'AI temporarily unavailable', 'network error',
    'signal is aborted without reason', 'unexpected error', 'Gateway Timeout'];
  for (const message of raw) {
    for (const shape of [{ code: 'bad_request', status: 400 }, { code: 'ai_unavailable', status: 503 },
      { code: 'network', status: 0 }, { code: 'internal', status: 500 }, { code: 'network', status: 504 }]) {
      const out = searchError({ ...shape, message });
      assert.ok(!out.text.includes(message), `${message} leaked`);
      assert.doesNotMatch(out.text, /engine|unreachable|guess/i);
    }
  }
  assert.match(searchError(null).text, /Something went wrong/);
});

test('actionError words saves, notes and tags plainly', () => {
  assert.match(actionError({ code: 'consent_required', message: 'store' }, 'save that paper'), /Saving is switched off/);
  assert.match(actionError({ code: 'consent_required', message: 'literature' }), /Literature search is switched off/);
  assert.match(actionError({ code: 'ai_timeout', status: 503 }, 'x'), /took too long/);
  assert.match(actionError({ code: 'not_found', status: 404 }, 'x'), /no longer on your shelf/);
  assert.equal(actionError({ code: 'internal', status: 500, message: 'unexpected error' }, 'save that note'),
    'BALM could not save that note. Try again.');
  assert.equal(actionError(null), 'That did not work. Try again.');
});

test('isConsentBlock is true only for a consent wall', () => {
  assert.ok(isConsentBlock({ code: 'consent_required', message: 'literature' }));
  assert.ok(isConsentBlock({ code: 'consent_required', message: 'store' }));
  assert.ok(!isConsentBlock({ status: 409 }));          // some other conflict
  assert.ok(!isConsentBlock({ status: 503 }));
  assert.ok(!isConsentBlock(null));
});

test('consentCopy explains each consent and where to change it', () => {
  const lit = consentCopy('literature');
  assert.match(lit.title, /Literature search is switched off/);
  assert.match(lit.body, /open Account, choose Consents/);
  assert.match(lit.body, /Search medical literature/);
  assert.match(lit.body, /shelf and your notes stay/);
  const store = consentCopy('store');
  assert.match(store.title, /Saving is switched off/);
  assert.match(store.body, /Keep my records in BALM/);
  assert.equal(consentCopy('anything-else').title, lit.title);
});

test('citeKey and exportMeta', () => {
  assert.equal(citeKey('ama'), 'citation_ama');
  assert.equal(citeKey('bibtex'), 'citation_bibtex');
  assert.deepEqual(exportMeta('ama'), { href: '/api/library/export?format=ama', name: 'balm-library.txt' });
  assert.deepEqual(exportMeta('bibtex'), { href: '/api/library/export?format=bibtex', name: 'balm-library.bib' });
});

test('DEADLINES outlast the server deadlines they wrap', () => {
  // lit.py DEADLINES: search 45 s, similar 30 s, stats 20 s, doc/cite 10 s
  assert.ok(DEADLINES.search > 45000);
  assert.ok(DEADLINES.similar > 30000);
  assert.ok(DEADLINES.stats > 20000);
  assert.ok(DEADLINES.doc > 10000 && DEADLINES.cite > 10000);
});

test('withDeadline passes a result through, rejects on time, and never fires late', async () => {
  assert.equal(await withDeadline(Promise.resolve(7), 50), 7);
  await assert.rejects(withDeadline(Promise.reject(new Error('boom')), 50), /boom/);

  let aborted = 0;
  const never = new Promise(() => {});
  const t0 = Date.now();
  await assert.rejects(withDeadline(never, 20, () => { aborted += 1; }), (e) => {
    assert.equal(e.code, 'client_timeout');
    assert.equal(errorKind(e), 'timeout');
    return true;
  });
  assert.equal(aborted, 1);
  assert.ok(Date.now() - t0 < 1000);

  // an answer that arrives first cancels the timer: onTimeout never runs
  let late = 0;
  await withDeadline(new Promise((r) => setTimeout(() => r('ok'), 5)), 30, () => { late += 1; });
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(late, 0);
});
