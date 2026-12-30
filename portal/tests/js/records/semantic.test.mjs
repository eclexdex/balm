import test from 'node:test';
import assert from 'node:assert/strict';
import {assemble, explanation, relatedLinks} from '../../../static/lanes/records/atlas-semantic.js';
const rows=[{id:'item1',title:'one'},{id:'item2',title:'two'},{id:'item3',title:'three'}];
const hits=[{id:'item3',source:'note',passage:1},{id:'absent',source:'note',passage:1},{id:'item2',source:'document',passage:2},{id:'item3',source:'document',passage:4}];
test('displays only current scope, in the order returned, without duplicates',()=>{
  assert.deepEqual(assemble(rows,hits).map(h=>h.row.id),['item3','item2']);
  assert.deepEqual(assemble(rows.slice(0,1),hits),[]);
});
test('related links never invent a clinical edge or accept an absent seed',()=>{
  const edges=relatedLinks(rows,'item1',hits,'reranked');assert.equal(edges.length,2);
  assert.ok(edges.every(e=>e.from==='item1'&&e.type==='suggested'&&e.why.includes('not evidence')));
  assert.equal(relatedLinks(rows,'not-mine',hits,'reranked').length,0);
  assert.equal(relatedLinks(rows,'item1',hits,'keyword').length,0);
});
test('degraded retrieval is unmistakable',()=>{
  assert.match(explanation('cosine'),/rerank.*unavailable/i);
  assert.match(explanation('keyword'),/keyword/i);
  assert.match(explanation('reranked'),/rerank/i);
});
