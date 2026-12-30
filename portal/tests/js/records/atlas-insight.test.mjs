import test from 'node:test';
import assert from 'node:assert/strict';
import { suggest, connections } from '../../../static/lanes/records/atlas-insight.js';

const row = (id, title, extra = {}) => ({
  id, title, kind: 'pdf', date: '', category: 'Other', tags: [], collections: [],
  note: '', favorite: false, review: false, links: [], pos: null, ...extra
});

test('uses explicit title or file-kind cues, not tags or note content', () => {
  for (const [title, category] of [
    ['X-ray', 'Imaging'], ['CBC', 'Labs'], ['Biopsy', 'Pathology'],
    ['Visit notes', 'Visits'], ['Prescription', 'Medications'], ['EOB', 'Insurance'],
    ['Research paper', 'Research'], ['Referral letter', 'Letters'],
    ['Vaccination', 'Vaccines'], ['Diary', 'Notes']
  ]) {
    const s = suggest(row('r', title));
    assert.equal(s.category, category);
    assert.ok(s.why && s.tags.length);
  }
  assert.equal(suggest(row('r', '', { kind: 'dicom' })).category, 'Imaging');
  for (const title of ['Labyrinth', 'MRI_CBC', 'MRI?', 'Ambiguous CBC', 'Scan 12']) {
    assert.equal(suggest(row('r', title, { tags: ['lab'], note: 'MRI' })), null);
  }
});

test('ranks title and tag overlap above notes without quoting notes', () => {
  const a = row('a', '', { note: 'cobalt compass hidden' });
  const b = row('b', 'Cobalt', { tags: ['COMPASS'] });
  const c = row('c', 'Compass cobalt');
  const edges = connections([a, b, c]);
  assert.deepEqual(edges, connections([c, a, b]));
  assert.equal(edges.length, 3);
  const [{ from, to, type, why }, ...rest] = edges;
  assert.deepEqual([from, to, type], ['b', 'c', 'suggested']);
  assert.match(why, /cobalt/);
  for (const e of rest) assert.doesNotMatch(e.why, /cobalt|compass|hidden/i);
});

test('ignores boilerplate, repeated single matches and excluded pairs', () => {
  const a = row('a', 'Cobalt compass report.pdf'), b = row('b', 'Cobalt compass');
  assert.deepEqual(connections([a, row('c', 'Cobalt cobalt report.pdf')]), []);
  assert.deepEqual(connections([a, { ...b, links: [{ to: 'a', type: 'related', why: '' }] }]), []);
  assert.deepEqual(connections([a, b], [{ from: 'a', to: 'b', type: 'echo', why: '' }]), []);
});

test('sparse and dense inputs of 5000 rows', () => {
  const rows = Array.from({ length: 5000 }, (_, i) => row(String(i), `fern${i} dune${i}`));
  rows[4999].title = rows[0].title;
  assert.equal(connections(rows).length, 1);
  const dense = connections(rows.map(r => ({ ...r, title: 'Cobalt compass' })));
  assert.ok(dense.length > 0 && dense.length <= 256);
  assert.ok(dense.every(e => e.from < e.to));
  assert.equal(new Set(dense.map(e => JSON.stringify([e.from, e.to]))).size, dense.length);
});
