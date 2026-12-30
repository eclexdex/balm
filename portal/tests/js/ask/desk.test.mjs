import {test} from 'node:test';
import assert from 'node:assert/strict';
import {tools, destination, highlightParts, formatCoverage, voiceText, linkSource} from '../../../static/lanes/ask/desk.js';

test('each desk destination is a named Ask fragment; unknown fragments never import code',()=>{
  assert.deepEqual(tools.map(x=>x.id).sort(),['cortex','guard','reconcile','rewind','roundtable']);
  assert.equal(destination('guard'),'/app/ask#open=desk:guard');
  assert.equal(destination('../bad'),null);
  assert.equal(destination('constructor'),null);
  assert.equal(linkSource('/app/visit#open=visit:abc'),'/app/visit#open=visit:abc');
  for(const url of ['//elsewhere','javascript:foo','/app/account?x=1','/app/visit#open=visit:abc/../../x'])assert.equal(linkSource(url),null);
});
test('highlight parts preserve source text and cannot turn markup into HTML',()=>{
  const sample='Left hand <a> & (one) left hand';
  const displayed=highlightParts(sample,'left [hand');
  assert.equal(displayed.map(x=>x.text).join(''),sample);
  assert.equal(displayed.filter(p=>p.hit).length,4);
});
test('scope and reranking do not imply completeness or an AI answer',()=>{
  assert.match(formatCoverage({mode:'keyword',records:4,examined:2,limited:true}),/keyword/i);
  assert.match(formatCoverage({mode:'hybrid',records:78,examined:24,limited:true}),/sample|subset|partial/i);
});
test('no audio transmission before explicit consent and only local endpoint with retention disabled',async()=>{
  let sent=[];let ac=new AbortController();
  const ctx={api:async(path,options)=>{sent.push([path,options.body]);return {text:'Synthetic speech',outcome:'ok',kept:false};},signal:ac.signal};
  const blob=new Blob(['demo']);
  await assert.rejects(voiceText(ctx,blob,false));assert.equal(sent.length,0);
  const decode=async()=>({wav:new Uint8Array([1,2,3]),rate:16000});
  assert.equal(await voiceText(ctx,blob,true,decode),'Synthetic speech');assert.equal(sent.length,1);
  assert.equal(sent[0][0],'/api/ask/visit-clip');assert.equal(sent[0][1].retain_audio,false);
  ac.abort();await assert.rejects(voiceText(ctx,blob,true,decode));assert.equal(sent.length,1);
});
