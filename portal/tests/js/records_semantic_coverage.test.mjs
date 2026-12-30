/* Pure behavior of the semantic panel helpers: passage section, honest
   explanations and safe (text-only) highlight segments. */
import test from 'node:test';
import assert from 'node:assert/strict';
import {assemble, explanation, segments} from '../../static/lanes/records/atlas-semantic.js';

const rows=[{id:'a',title:'Chart'},{id:'b',title:'Notes'}];

test('assemble carries the passage section for evidence jumps',()=>{
  const out=assemble(rows,[{id:'a',source:'document',passage:22,section:'Part 22 of 22'},
    {id:'a',source:'note',passage:1},{id:'ghost',source:'note',passage:1}]);
  assert.equal(out.length,1);
  assert.equal(out[0].section,'Part 22 of 22');
  assert.equal(out[0].passage,22);
});

test('explanations separate modes and never claim confirmation',()=>{
  assert.match(explanation('reranked'),/semantic search/);
  assert.match(explanation('cosine'),/reranker unavailable/);
  assert.match(explanation('keyword'),/fallback/);
  assert.match(explanation('unavailable'),/not saved/);
});

test('segments mark only actual source words, never raw HTML',()=>{
  const out=segments('nautical chart of the needle passage','needle chart');
  assert.deepEqual(out.filter(s=>s.m).map(s=>s.t),['chart','needle']);
  assert.ok(out.every(s=>typeof s.t==='string'&&!s.t.includes('<')));
  assert.deepEqual(segments('plain text',''),[{t:'plain text',m:false}]);
  assert.deepEqual(segments('','needle'),[{t:'',m:false}]);
  // regex metacharacters in the query are literal, not patterns
  const meta=segments('alpha.bravo + xy','alpha.bravo +');
  assert.deepEqual(meta.filter(s=>s.m).map(s=>s.t),['alpha','bravo']);
});
