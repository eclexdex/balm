import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from './domstub.mjs';
import {reviewFrame, reviewerRows, makeRoom, modelGroups} from '../../../static/lanes/swarm/review.js';
import page, {ROLE_LABELS} from '../../../static/lanes/swarm/page.js';
installDom();
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
const make=()=>({id:'sr_1',status:'held',question:'Was the exam completed?',
  roster:[{role:'historian',stage:'done',claims:1},{role:'labs',stage:'done',claims:1}],
  records:[{id:'3',title:'Exam order',card:'visit'},{id:'8',title:'Result',card:'labs'}],
  claims:[{text:'An exam was ordered.',cites:['record:3','record:99'],agent:'historian',round:'read',quote:'order only',quote_check:'found'},
    {text:'Late interpretation',cites:['record:8'],agent:'labs',round:'respond',to:0,position:'refine'}],
  minds:[{seat:'historian',was:'Exam booked',now:'No matching result',because:'Later information',pass:1}],
  issues:[{status:'left_open',title:'Late issue'}],
  chronicle:{version:1,truncated:false,models:[{role:'historian',model:'one',model_id:'m1',calls:1},{role:'labs',model:'one',model_id:'m1',calls:2}],
    first:[{role:'historian',claims:[0],status:'done'}],events:[
      {seq:1,phase:'read',kind:'read',label:'Reading',detail:'First assessment',seat:'historian',claim_ids:[0],seats:[{role:'historian',status:'reading',claims:1}],issues:[]},
      {seq:2,phase:'respond',kind:'respond',label:'Answers',detail:'Response',claim_ids:[0,1],seats:[{role:'historian',status:'done',claims:1},{role:'labs',status:'done',claims:1}],issues:[]}]}});
const hooks={labels:ROLE_LABELS,api(){throw Error('replay may not call network')},nav(){},openRun(){}};

test('a past view exposes only recorded seats, event-local facts and links, never later AI grades',()=>{
 const run=make();const a=reviewFrame(run,0,ROLE_LABELS);
 assert.equal(a.seats.length,1);assert.equal(a.seats[0].role,'historian');assert.equal(a.seats[0].status,'reading');
 assert.deepEqual(a.links,[]);assert.doesNotMatch(JSON.stringify(a),/Late|Later|matching result|record:99|m1/);
 const live=reviewFrame(run,null,ROLE_LABELS);
 assert.deepEqual(live.links.map(x=>[x.from,x.to]),[['labs','historian']]);
 run.claims[1].to=7;assert.equal(reviewFrame(run,null,ROLE_LABELS).links.length,0);
 run.claims[1].to='0';assert.equal(reviewFrame(run,null,ROLE_LABELS).links.length,0);
});
test('first assessments stay distinct from later changes; models are not counted as confirmations',()=>{
 const run=make(),rows=reviewerRows(run,ROLE_LABELS);assert.equal(rows[0].first.length,1);assert.equal(rows[1].first.length,0);
 assert.equal(rows[0].changes[0].now,'No matching result');assert.equal(modelGroups(run).length,1);assert.equal(modelGroups(run)[0].roles.length,2);
 assert.deepEqual(modelGroups({roster:[{role:'one',model:null}]}),[]);
});
test('sparse and legacy runs do not invent historical frames; discarded data is unavailable',()=>{
 const run=make();delete run.chronicle;const r=makeRoom(run,hooks);
 r.root.querySelector('#rr-room').click();assert.match(r.root.textContent,/No recorded checkpoints/);
 assert.equal(r.root.querySelector('.rr-scrub'),null);r.update({...run,status:'discarded'});
 assert.equal(r.root.textContent,'');r.dispose();assert.equal(r.root.childNodes.length,0);
});
test('guided replay, timeline scrub, seat and model inspection are local; unmount cancels pending updates',async()=>{
 const run=make(), r=makeRoom(run,hooks); const root=r.root;
 assert.match(root.textContent,/Late issue/);root.querySelector('#rr-room').click();
 root.querySelector('.rr-back').click();assert.match(root.textContent,/Response/);
 root.querySelector('.rr-back').click();assert.match(root.textContent,/First assessment/);
 assert.doesNotMatch(root.textContent,/Late issue|No matching result|Late interpretation/);
 root.querySelector('.rr-latest').click();assert.match(root.textContent,/An exam was ordered/);
 root.querySelector('#rr-matrix').click();assert.match(root.textContent,/No matching result/);assert.match(root.textContent,/m1/);
 r.dispose();r.update(run);await tick();assert.equal(root.childNodes.length,0);
});
test('role details distinguish a held draft and do not repeat a correction twice',()=>{
 const run=make();run.issues[0].positions=[{seat:'historian',position:run.minds[0].because}];
 const r=makeRoom(run,hooks);r.root.querySelector('#rr-room').click();
 assert.match(r.root.querySelector('.rr-clock').textContent,/your decision/i);
 assert.equal(r.root.querySelector('.rr-detail').textContent.split('Later information').length,2);
 r.dispose();
});

test('leaving during a create cannot open an old run on a new mount',async()=>{
 let release;const hold=new Promise(done=>{release=done});const root=document.createElement('div');
 const api=async(path,opts)=>opts?.method==='POST'?hold:path.endsWith('/runs')?{runs:[]}:{events:[]};
 page.mount(root,{api,nav(){}});await tick();page.state.question='Is there an imaging report?';page.state.selected.add('3');
 const saved=page.createRun();page.unmount();let asked=0;
 page.mount(root,{api:async(p)=>{if(p.includes('/runs/'))asked++;return p.endsWith('/runs')?{runs:[]}:{events:[]};},nav(){}});
 await tick();release({run_id:'sr_1'});await saved;assert.equal(asked,0);assert.equal(page.state.view,'compose');page.unmount();
});

test('a different run ID never paints or offers a release button',async()=>{
 const root=document.createElement('div');page.mount(root,{api:async()=>make(),nav(){}});await tick();
 await page.openRun('sr_requested');assert.equal(root.querySelector('.rr-shell'),null);assert.equal(root.querySelector('#sw-release'),null);page.unmount();
});

test('page binds one room, rejects late prior-run responses and removes the room on navigation',async()=>{
 let done;const old=new Promise(r=>{done=r});const root=document.createElement('div');const calls=[];
 const api=async path=>{calls.push(path);if(path.endsWith('/runs'))return {runs:[]};if(path.endsWith('/records'))return {events:[]};
 if(path.endsWith('/old'))return old;return {...make(),id:'new',question:'New question only'};};
 page.mount(root,{api,nav(){}});await tick();const pending=page.openRun('old');await page.openRun('new');done({...make(),id:'old',question:'Old question'});await pending;
 assert.equal(page.state.run.id,'new');assert.equal(root.querySelectorAll('.rr-shell').length,1);
 assert.ok(root.querySelector('#sw-release'));root.querySelector('#sw-nav-compose').click();assert.equal(root.querySelector('.rr-shell'),null);
 page.unmount();assert.equal(root.childNodes.length,0);
});

test('real checkpoint deltas keep earlier citations and draw direct replies only when made',()=>{
 const run=make();run.chronicle.events[1].claim_ids=[1];
 const later=reviewFrame(run,1);assert.equal(later.links.length,1);assert.equal(later.evidence.length,2);
 assert.equal(reviewFrame(run,0).evidence.length,1);
});

test('an amendment appears only at its own checkpoint and citations have useful detail',()=>{
 const data=make(),e=data.chronicle.events;data.minds[0].claim=0;
 e.push({...e[1],seq:3,kind:'changed_mind',seat:'historian',claim_ids:[0]});
 const r=makeRoom(data,hooks);r.root.querySelector('#rr-room').click();r.root.querySelector('.rr-back').click();
 assert.match(r.root.textContent,/No matching result/);r.root.querySelector('.rr-back').click();assert.doesNotMatch(r.root.textContent,/No matching result/);
 assert.match(reviewFrame(data,0).evidence[0].detail,/Claim 1/);r.dispose();
});
