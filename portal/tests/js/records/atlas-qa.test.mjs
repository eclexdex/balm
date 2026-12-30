import test from 'node:test';
import assert from 'node:assert/strict';
import { filterRows, folders, wikilinks } from '../../../static/lanes/records/atlas-vault.js';
import { connections, suggest } from '../../../static/lanes/records/atlas-insight.js';

const row = (id, title, extra = {}) => ({
  id, title, date: '', kind: 'text', category: 'Notes', tags: [],
  collections: [], note: '', favorite: false, review: false,
  links: [], pos: null, ...extra
});
const hits = (rows, query) => filterRows(rows, query).map(r => r.id).sort();

test('wiki resolves exact titles but skips ambiguous, self and missing targets', () => {
  const rows = [
    row('a', 'Origin', { note: '[[Exact Title]] [[Twin]] [[Origin]] [[Missing]]' }),
    row('b', 'Exact Title'), row('c', 'Twin'), row('d', 'Twin')
  ];
  assert.deepEqual(wikilinks(rows).map(e => [e.from, e.to, e.type]),
    [['a', 'b', 'wiki']]);
});

test('wiki treats punctuation and untrusted labels literally', () => {
  const title = 'Map (A+B).* & "Draft"';
  const rows = [row('a', 'Index', { note: `[[${title}]]` }),
    row('b', title), row('c', 'Map AAB & "Draft"')];
  const original = structuredClone(rows);
  assert.deepEqual(wikilinks(rows).map(e => e.to), ['b']);
  assert.deepEqual(rows, original);
});

const filed = [
  row('a', 'One', { collections: ['Family/One', 'Family/Two', 'Family/One/Deep'] }),
  row('b', 'Two', { collections: ['Family/One'] }),
  row('c', 'Three', { collections: ['FamilyTree/One'] }),
  row('d', 'Four', { collections: ['Family'] })
];

test('folder ancestors count distinct rows, not sibling assignments', () => {
  const entries = folders(filed);
  const counts = Object.fromEntries(entries.map(f => [f.path, f.count]));
  assert.equal(entries.length, Object.keys(counts).length);
  assert.deepEqual(counts, {
    Family: 3, 'Family/One': 2, 'Family/Two': 1, 'Family/One/Deep': 1,
    FamilyTree: 1, 'FamilyTree/One': 1
  });
});

test('collection matching respects path boundaries', () => {
  assert.deepEqual(hits(filed, 'in:Family'), ['a', 'b', 'd']);
  assert.deepEqual(hits(filed, 'in:Family/One'), ['a', 'b']);
});

test('date bounds are exclusive and undated rows never satisfy them', () => {
  const rows = ['2025-01-01', '2025-01-02', '2025-01-03', '']
    .map((date, i) => row(String(i), 'Entry', { date }));
  assert.deepEqual(hits(rows, 'before:2025-01-02'), ['0']);
  assert.deepEqual(hits(rows, 'after:2025-01-02'), ['2']);
  assert.deepEqual(hits(rows, 'after:2025-01-01 before:2025-01-03'), ['1']);
});

test('exact folded tags, favorites, inbox and negative terms compose', () => {
  const rows = [
    row('a', 'Ledger original', { tags: ['FoIL'], favorite: true, collections: ['Box'] }),
    row('b', 'Ledger copy', { tags: ['Foilage'], collections: ['Box'] }),
    row('c', 'Memo', { tags: ['FOIL'] })
  ];
  assert.deepEqual(hits(rows, 'tag:foil'), ['a', 'c']);
  assert.deepEqual(hits(rows, 'is:favorite'), ['a']);
  assert.deepEqual(hits(rows, 'is:inbox'), ['c']);
  assert.deepEqual(hits(rows, 'ledger -copy'), ['a']);
  assert.deepEqual(hits(rows, 'tag:foil is:favorite'), ['a']);
});

// The frozen contract separates filing suggestions, lexical links and Echo.
test('classification is a single neutral filing suggestion or abstention',()=>{
  assert.equal(suggest(row('1','North')),null);
  const draft=suggest(row('2','Imaging report'));assert.equal(draft.category,'Imaging');
  assert.doesNotMatch(draft.why,/diagnos|disease/i);
});
for (const [derive, type] of [[connections, 'suggested']]) {
  test(`${type}: unique source pairs, no inferred diagnosis or evidence`, () => {
    const rows = ['North', 'South', 'West'].map((title, i) =>
      row(String(i), title, { note: 'Lantern meadow compass orchard notebook',
        tags: ['lantern', 'orchard'] }));
    const original = structuredClone(rows);
    const edges = derive(rows);
    assert.ok(edges.length > 0, 'shared terms should produce a candidate');
    const pairs = new Set();
    for (const { from, to, type: actual, why } of edges) {
      assert.ok([from, to].every(id => rows.some(r => r.id === id)));
      assert.notEqual(from, to);
      assert.equal(actual, type);
      assert.equal(typeof why, 'string');
      assert.doesNotMatch(why, /\b(diagnos\w*|diseases?|syndromes?|disorders?)\b/i);
      const pair = JSON.stringify([from, to].sort());
      assert.ok(!pairs.has(pair), `Repeated pair ${pair}`);
      pairs.add(pair);
    }
    assert.deepEqual(rows, original);
  });
}
