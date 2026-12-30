import test from 'node:test';
import assert from 'node:assert/strict';
import {directory,owner,groups,bridge,priorities,sections,findTools} from '../../../static/shell/full.mjs';
const every=['timeline','case','insights','records','imaging','labs','meds','genomics','visit','ask','swarm','watch','careteam','advocacy','interview','library','trials','account','proof'];
const list=directory({catalog:every});
test('all the native lanes remain reachable and catalog order does not choose section destinations',()=>{
 assert.deepEqual(sections.map(s=>s.label),['Today','My Story','Records','Explore','Care','Research']);
 const keys=x=>x.filter(t=>t.kind==='section').map(t=>t.href);
 assert.deepEqual(keys(list),['/home','/app/timeline','/app/records','/app/ask','/app/watch','/app/library']);
 assert.deepEqual(keys(directory({catalog:[...every].reverse()})),keys(list));
 for(const k of every)assert.equal(list.filter(e=>e.kind==='lane'&&e.href==='/app/'+k).length,1,k);
 assert.equal(new Set(list.map(t=>t.id)).size,list.length);
 assert.equal(groups(every.map(kind=>({kind}))).flatMap(g=>g.items).length,every.length);
});
test('restricted catalog never offers missing tools or unrelated destinations',()=>{
 const q=directory({catalog:['trials','../bad','admin','trials','meds']});assert.ok(!q.some(e=>/atlas|ask|admin|\.\.|library|app\/records/.test(e.href)));
 assert.deepEqual(q.filter(e=>e.kind==='lane').map(e=>e.href).sort(),['/app/meds','/app/trials']);assert.ok(!directory({catalog:null}).some(e=>e.href.startsWith('/app/')));assert.ok(directory({catalog:[],isAdmin:true}).some(e=>e.href==='/admin'));
});
test('special tools resolve to their own real handlers, never just a generic page',()=>{
 for(const [term,dest,hub] of [['Echo','records#open=atlas:echo','records'],['Constellation','ask#open=desk:constellation','explore'],['Threads','ask#open=desk:threads','explore'],['Guardian','ask#open=desk:guard','care'],['Round Table','ask#open=desk:roundtable','care'],['Rewind','ask#open=desk:rewind','story'],['Lens','labs#open=lens:compare','records'],['Review history','swarm#open=history:held','explore'],['Literature team','lit-team','research'],['appointments','visit','records']]){let e=findTools(list,term)[0];assert.equal(e.href,'/app/'+dest,term);assert.equal(owner(e.href),hub,term)}
 for(const mode of ['list','cards','graph','3d','river','calendar','chord','canvas'])assert.equal(findTools(list,'Atlas '+mode)[0].href,'/app/records#open=atlas:'+mode);
 assert.equal(owner('/app/swarm#open=run:sr_1'),'explore');assert.equal(owner('/app/ask#open=desk:cortex'),'explore');assert.equal(owner('/app/case'),'story');
});
test('Today never calls missing, partial or stale feeds clear and prioritizes overdue before held',()=>{
 const waiting={kind:'swarm',title:'Swarm review',href:'/app/swarm',badge:{tone:'hold',text:'1 held'},rows:[{label:'Held',value:'1'}]};
 const due={kind:'watch',title:'Care watch',href:'/app/watch',badge:{tone:'hold',text:'1 overdue'},rows:[{label:'Overdue',value:'1'}]};
 const g=priorities([waiting,due],['swarm','watch']);assert.equal(g.items[0].href,'/app/watch');assert.equal(g.items[1].href,'/app/swarm#open=history:held');assert.equal(g.items.length,2);assert.ok(!JSON.stringify(g).includes('Release results'));
 for(const c of [[],[waiting],[{...due,stale:true},waiting],[{...waiting,error:'unavailable'},due],[waiting,waiting]])assert.equal(priorities(c,['swarm','watch']).limited,true);
 assert.equal(priorities([waiting],null).limited,true);assert.doesNotMatch(JSON.stringify(priorities([waiting],['swarm','watch'])),/overdue|nothing needs|care watch/i);
 assert.equal(priorities([waiting],['swarm']).items.length,1);
});
test('typed references use source IDs only; ambiguous records keep their old route',()=>{
 for(const [lane,kind]of [['visit','visit'],['labs','report'],['swarm','run'],['meds','med'],['imaging','study'],['case','case']])assert.equal(bridge('/app/'+lane+'?focus=ref_17'),'/app/'+lane+'#open='+kind+':ref_17');
 for(const s of ['/app/records?focus=ref_17','/app/visit?focus=one&focus=two','/app/visit?focus=abc#open=visit:xyz','/app/visit?focus=../x','/home','/app/ask?focus=1'])assert.equal(bridge(s),s);
});
