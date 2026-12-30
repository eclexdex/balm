import test from 'node:test';
import assert from 'node:assert/strict';
import {buildEdges, toPins, tracePairs, viewRows} from '../../../static/lanes/records/atlas-model.js';
const row=(id,title)=>({id,title,kind:'pdf',category:'Imaging',date:'2025-02-04',received:'2025-02-11',tags:[],note:'',favorite:false,review:false,collections:[],links:[],pos:null,source:true,sourceLinks:[]});
const docs=[row('a','Alpha'),row('b','Beta'),row('c','Gamma')];
docs[0].links=[{to:'b',type:'question',why:'Compare editions'},{to:'not-in-set',type:'related',why:'do not leak'}];docs[2].note='See [[Alpha]]';docs[0].pos=[90,70];
test('no dangling links; written and curated links keep their reasons',()=>{
 const links=buildEdges(docs,[],false);assert.deepEqual(links.map(l=>[l.from,l.to,l.type]).sort(),[['a','b','question'],['c','a','wiki']]);assert.equal(links.find(e=>e.from==='a').why,'Compare editions');
 assert.equal(buildEdges(docs.slice(0,1),[],true).length,0);assert.deepEqual(toPins(docs),[docs[0]]);
});
test('Echo only projects shared document passages, never visits or literal terms alone',()=>{
 const mentions=['a','b','a','other'].map(id=>({href:'/app/records#open=document:'+id}));mentions.push({href:'/app/visit#open=visit:c'});
 const pairs=tracePairs(docs,{mentions,echo:{groups:[{kind:'exact',members:[0,1,2,3,4]}]}});
 assert.equal(pairs.length,1);assert.deepEqual([pairs[0].from,pairs[0].to,pairs[0].type],['a','b','echo']);assert.equal(tracePairs(docs,{mentions}).length,0);
});
test('date filter excludes undated documents rather than assigning upload date',()=>{
 const rows=[...docs,{...row('d','Undated'),date:''}];assert.equal(viewRows(rows,'','', '').length,4);
 assert.equal(viewRows(rows,'','2025-02-04','2025-02-04').length,3);assert.deepEqual(viewRows(rows,'','2026-01-01',''),[]);
});
