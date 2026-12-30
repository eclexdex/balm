import './hooks.js';
import './controller.js';
import './agents-panel.js';
import './timeline.js';
import './ask-panel.js';
import './doctor-sheet.js';
import './tamper-log.js';
import {mountOnboarding} from './onboarding.js';
import {mountImaging} from './imaging-viewer.js';
const base=window.BALM_API_BASE||'/api';
const resolved=new URL(base,location.href);
if(resolved.origin!==location.origin) throw new Error('BALM_API_BASE must remain first-party');
window.BALM_API_BASE=base.replace(/\/$/,'');
const mocks=await (await fetch('/mock.json')).json();
const mockMode=new URLSearchParams(location.search).get('mock')==='1';
const state=mockMode?{...structuredClone(mocks),mockMode:true,source:'mock',stage:1,caseId:null}:{mockMode:false,source:'empty',stage:1,caseId:null,case:null,runtimeStatus:null,events:[],timeline:[],synthesis:null,askAnswer:null,consent:{record:null,gate:{intake_complete:false,reason:'Not checked'}},capabilities:{ask:false,events:false,synthesis:false}};
const bootStep=location.hash.match(/^#step-([1-9])$/); if(bootStep) state.stage=Number(bootStep[1]);
const api=(url,options={})=>{const target=new URL(url,location.href); if(target.origin!==location.origin) return Promise.reject(new Error('First-party only')); return fetch(target,{credentials:'same-origin',...options});};
const ctx=await window.BALMHooks.boot({state,mocks,api});
const $=id=>document.getElementById(id);
$('path').innerHTML=ctx.steps.map((label,i)=>`<li><button class="pstep" type="button" data-go="${i+1}"><span class="n">${i+1}</span><span class="t">${ctx.escape(label)}</span><span class="s">View step</span></button></li>`).join('');
for(const el of document.querySelectorAll('[data-go]')) el.onclick=()=>{window.BALM.go(Number(el.dataset.go));$('rail').classList.remove('open');syncRail();};
$('back').onclick=()=>window.BALM.go(Math.max(1,state.stage-1));
$('primary').onclick=()=>window.BALM.go(state.stage===9?1:state.stage+1);
for(const id of ['btn-glance','rail-glance']) $(id).onclick=()=>window.BALM.go(5);
for(const id of ['btn-sheet','rail-sheet']) $(id).onclick=()=>window.BALM.go(7);
$('ezra-open').onclick=()=>window.BALM.go(9);
if(!mockMode) $('ezra-verify').textContent='Open the check';
$('ezra-verify').onclick=()=>{ window.BALM.go(9); const btn=document.querySelector('#tamper-mount .tl-verify'); if(btn) btn.click(); else { const a=$('announce'); if(a) a.textContent='There are no records to check yet.'; } };
function tab(which) { const ask=which==='ask';$('pane-agents').hidden=ask;$('pane-ask').hidden=!ask; for(const name of ['agents','ask']) { $('tab-'+name).setAttribute('aria-selected',String(name===which)); $('tab-'+name).tabIndex=name===which?0:-1; } $('swarm').classList.add('open'); }
for(const id of ['btn-ask','rail-ask','tab-ask']) $(id).onclick=()=>tab('ask');
$('tab-agents').onclick=()=>tab('agents');
$('strip').onclick=()=>tab('agents');$('strip-text').textContent='Agents at work · tap to open';
function syncRail(){ const open=$('rail').classList.contains('open'); $('stepbar-btn').setAttribute('aria-expanded',String(open)); $('scrim').hidden=!open; }
$('stepbar-btn').onclick=()=>{$('rail').classList.toggle('open');syncRail();};
$('scrim').onclick=()=>{$('rail').classList.remove('open');syncRail();};
for(const el of document.querySelectorAll('.sw-close')) el.onclick=()=>{ $('rail').classList.remove('open');$('swarm').classList.remove('open');syncRail(); };
document.addEventListener('keydown',e=>{ if(e.key!=='Escape'||$('layer').childElementCount) return; if($('rail').classList.contains('open')||$('swarm').classList.contains('open')){ e.preventDefault(); $('rail').classList.remove('open');$('swarm').classList.remove('open');syncRail(); } });
for(const id of ['tab-ask','tab-agents']) $(id).onkeydown=e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();const next=id==='tab-ask'?'agents':'ask';tab(next);$('tab-'+next).focus();}};
$('btn-theme').textContent='◐';$('btn-theme').onclick=()=>{const current=document.documentElement.dataset.theme;document.documentElement.dataset.theme=current==='dark'?'light':'dark';};
$('btn-sim').setAttribute('aria-label','Toggle explicitly labeled sample mode');
$('btn-sim').setAttribute('aria-pressed',String(mockMode));
document.documentElement.dataset.mode=mockMode?'sample':'live';
if(!mockMode){ document.querySelector('.brand .case b').textContent='No subject yet'; document.querySelector('.brand .case .cid').textContent=''; }
$('btn-sim').querySelector('.lbl').textContent=mockMode?'Sample mode':'Live spine';
$('btn-sim').querySelector('.lbl-s').textContent=mockMode?'Sample':'Live';
$('btn-sim').onclick=()=>{location.href=mockMode?'/':'/?mock=1';};
$('prepare-mount').innerHTML='<button type="button" class="btn primary" id="open-doctor">Review the visit sheet</button>';
$('open-doctor').onclick=()=>window.BALM.go(7);
$('hint').textContent='Browsing is not approval. No action runs from Next step.';
let previousFocus=null;
function closeSource(){ $('layer').replaceChildren(); previousFocus?.focus(); }
ctx.on('source',ref=>{
  previousFocus=document.activeElement;
  const point=typeof ref==='object'?ref:state.timeline.find(p=>p.evidence_ref===ref);
  const source=point?.kind==='missing'?null:point?.source;
  const text=source?.text||'No source text has been supplied for this item. We will not guess.';
  $('layer').innerHTML=`<div class="modal-wrap"><section class="modal" role="dialog" aria-modal="true" aria-labelledby="source-title"><header class="modal-head"><div class="mh"><h2 id="source-title">${ctx.escape(source?.title||'Source not available')}</h2></div><button type="button" class="btn quiet" id="source-close">Close</button></header><div class="modal-body"><p id="source-content">${ctx.escape(text)}</p><p class="mono">${ctx.escape(typeof ref==='string'?ref:point?.id||'Missing evidence')}</p></div></section></div>`;
  $('source-close').onclick=closeSource;$('source-close').focus();
  $('layer').onkeydown=e=>{if(e.key==='Escape')closeSource();if(e.key==='Tab'){e.preventDefault();$('source-close')?.focus();}};
});
let navLock=false;
ctx.on('stage',n=>{ const a=$('announce'); if(a) a.textContent=`Step ${n} of 9: ${ctx.steps[n-1]}`;
  const target=`${location.pathname}${location.search}#step-${n}`;
  if(!navLock&&location.pathname+location.search+location.hash!==target) history.replaceState({step:n},'',target); });
const rawGo=window.BALM.go;
window.BALM.go=n=>{ navLock=true; try { const r=rawGo(n); history.pushState({step:state.stage},'',[location.pathname,location.search,'#step-'+state.stage].join('')); return r; } finally { navLock=false; } };
function syncFromHash(){ const m=location.hash.match(/^#step-([1-9])$/); if(!m) return; const n=Number(m[1]); if(n!==state.stage) rawGo(n); }
window.addEventListener('popstate',syncFromHash);
window.addEventListener('hashchange',syncFromHash);
ctx.setStage(state.stage);
let resizeFrame;
window.addEventListener('resize',()=>{cancelAnimationFrame(resizeFrame);resizeFrame=requestAnimationFrame(()=>ctx.emit('state',state));});
await mountOnboarding(ctx);
try { await mountImaging(ctx); } catch (err) { console.error('[BALM] imaging mount failed', err); }
window.BALM.shellReady=true;
