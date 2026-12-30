import test from 'node:test';
import assert from 'node:assert/strict';
import { filterRows, folders, wikilinks } from '../../../static/lanes/records/atlas-vault.js';

const base = { date: '', kind: 'pdf', category: 'Other', tags: [], collections: [],
  note: '', favorite: false, review: false, links: [], pos: null };
const rows = [
  { ...base, id: 'a', title: 'Left ankle', date: '2023-12-31', category: 'Imaging',
    favorite: true, tags: ['Blue Sky'], collections: ['My Docs/A/One', 'My Docs/B'],
    note: 'Draft copy', links: [{ to: 'b', type: 'related', why: 'Same folder' }] },
  { ...base, id: 'b', title: 'Panel', date: '2024-01-01', category: 'Labs',
    review: true, tags: ['Blue'], collections: ['My Docs/A'], note: 'Left hand and ankle' },
  { ...base, id: 'c', title: 'Archive', date: '2023-01-01', category: 'Labs',
    kind: 'text', collections: ['My Docs/AB'] },
  { ...base, id: 'd', title: 'Checklist' }
];

for (const [query, expected] of [
  ['', ['a', 'b', 'c', 'd']],
  ['DRAFT "left ANKLE"', ['a']],
  ['ankle left -"draft copy"', ['b']],
  ['"left ankle"', ['a']],
  ['in:"My Docs/A" -tag:blue', ['a']],
  ['TAG:"blue sky" type:pdf is:favorite', ['a']],
  ['type:labs -is:review', ['c']],
  ['type:text', ['c']],
  ['is:inbox', ['d']],
  ['is:unlinked', ['b', 'c', 'd']],
  ['before:2024-01-01', ['a', 'c']],
  ['after:2023-12-31', ['b']],
  ['before:2024-02-31', []],
  ['show me all imaging reports', ['a']],
  ['lab reports since 2024', ['b']],
  ['documents needing review', ['b']],
  ['find everything about ankle', ['a', 'b']],
  ['find everything about nonexistenttopic', []],
  ['is:unknown', []]
]) {
  test(`filter ${JSON.stringify(query)}`, () => {
    const result = filterRows(rows, query);
    assert.deepEqual(result.map(r => r.id), expected);
    result.forEach(r => assert.equal(r, rows.find(original => original.id === r.id)));
  });
}

test('folders include ancestors and count each document once', () => {
  assert.deepEqual(folders(rows), [
    { path: 'My Docs', count: 3 }, { path: 'My Docs/A', count: 2 },
    { path: 'My Docs/A/One', count: 1 }, { path: 'My Docs/AB', count: 1 },
    { path: 'My Docs/B', count: 1 }
  ]);
});

test('wiki references require unique exact titles and safe internal targets', () => {
  const docs = ['Home', 'One', 'Two', 'Two', 'https://example.invalid', 'Other']
    .map((title, i) => ({ ...base, id: `d${i}`, title }));
  docs[0].note = '[[Home]] [[One]] [[One]] [[Two]] [[Missing]] [[other]] [[https://example.invalid]]';
  assert.deepEqual(wikilinks(docs), [
    { from: 'd0', to: 'd1', type: 'wiki', why: 'Written reference' }
  ]);
});
