/* A task switcher, not separate copies of the patient's record. */
import {h} from '../../kit/balm.js';
import {clipToWav, toBase64} from '../../shell/onboard_mic.js';
import {traceDesk} from './threads.js';

export const tools = Object.freeze([
  {id:'cortex',name:'Cortex',action:'Find evidence'},
  {id:'reconcile',name:'Reconcile',action:'Compare records'},
  {id:'guard',name:'Guardian',action:'Track follow-ups'},
  {id:'rewind',name:'Rewind',action:'Look back'},
  {id:'roundtable',name:'Round Table',action:'Prepare for a visit'},
]);
const loaders = Object.freeze({guard:()=>import('./guard.js'),reconcile:()=>import('./reconcile.js'),
  rewind:()=>import('./rewind.js'),roundtable:()=>import('./roundtable.js')});
const labels = Object.freeze({visit:'Visits',records:'Records and Atlas notes',labs:'Lab reports',meds:'Medications',imaging:'Imaging',case:'Cases',swarm:'Released reviews'});
/* Deep-link-only workspaces: reachable by fragment, not part of the switcher.
 * They save nothing, so they carry no Clear-workspace footer. */
const traceNames = Object.freeze({threads:'Threads',constellation:'Constellation'});
export function isTraceDesk(id) { return Object.hasOwn(traceNames, id); }
export function destination(id) { return tools.some(t=>t.id===id)||isTraceDesk(id)?`/app/ask#open=desk:${id}`:null; }
export function linkSource(url) {
  return typeof url==='string' && /^\/app\/(visit|records|labs|meds|imaging|case|swarm)(?:#open=[a-z][a-z0-9_-]*:[A-Za-z0-9][A-Za-z0-9_.:-]{0,79})?$/.test(url)?url:null;
}
export function highlightParts(text, q) {
  const terms=new Set((String(q).toLowerCase().match(/[\p{L}\p{N}]+/gu)||[]).filter(t=>t.length>2));
  return String(text).split(/([\p{L}\p{N}]+)/gu).filter(Boolean).map(t=>({text:t,hit:terms.has(t.toLowerCase())}));
}
export function formatCoverage(info) {
  const mode={keyword:'Keyword search only',index:'Atlas vectors + words',hybrid:'Local reranking + words'}[info.mode]||'Search';
  return `${mode} · ${info.records} records in scope · ${info.examined} candidate passages${info.limited?' (subset)':''}`;
}
async function decodeClip(blob) {
  if(!blob?.size || blob.size>4*1024*1024)throw Error('Use a short voice clip.');
  const decoder=new AudioContext();
  try {
    const buf=await decoder.decodeAudioData(await blob.arrayBuffer());
    if(buf.duration>20.5||buf.duration<.25)throw Error('Use a clip up to 20 seconds.');
    return clipToWav([buf.getChannelData(0)],buf.sampleRate);
  } finally {await decoder.close();}
}
export async function voiceText(ctx,blob,agreed,decode=decodeClip) {
  if(agreed!==true||ctx.signal.aborted)throw Error('Recording permission not given.');
  const {wav,rate}=await decode(blob);
  if(ctx.signal.aborted)throw Error('Workspace closed.');
  const data=await ctx.api('/api/ask/visit-clip',{method:'POST',signal:ctx.signal,
    body:{participants_agree:true,audio_b64:toBase64(wav),sample_rate:rate,retain_audio:false}});
  if(ctx.signal.aborted||data.kept!==false||data.outcome!=='ok'||!data.text)throw Error('Type these notes instead.');
  return data.text;
}
function btn(text,fn,style='btn'){
  const b=h('button',{type:'button',class:style},text);b.addEventListener('click',fn);return b;
}
export function switcher(id) {
  return h('nav',{class:'bd-switch','aria-label':'My workspaces'},tools.map(t=>
    h('a',{href:destination(t.id),'data-nav':'1','aria-current':id===t.id?'page':null},
      h('b',null,t.name),h('span',null,t.action))));
}
function describeError(error){
  if(error?.code==='consent_required')return 'A permission is off. Check Account → Consents.';
  if(error?.status===409)return 'Your sources or permissions changed. Reopen this workspace.';
  if(error?.status===429)return 'Another search is in progress. Try again shortly.';
  return 'Could not complete this request. Please try again.';
}
function renderCortex(root,ctx){
  const question=h('input',{id:'bd-find',class:'input',type:'search',placeholder:'Where was my eyesight checked?',autocomplete:'off',maxlength:600});
  const card=h('select',{class:'select','aria-label':'Sources'},h('option',{value:''},'All available records'),
    Object.entries(labels).map(([key,name])=>h('option',{value:key},name)));
  const go=h('button',{type:'submit',class:'btn btn-primary'},'Find evidence');
  const feedback=h('p',{role:'status',class:'bd-feedback'}),results=h('div',{class:'bd-results'});
  const form=h('form',{class:'bd-search panel'},h('label',{for:'bd-find'},'Search in your own words'),
    h('div',{class:'bd-row'},question,card,go),h('p',{class:'bd-help'},'Uses your local models and the records you permit, including personal Atlas notes. Searches here do not create an Ask conversation. No new index is built.'));
  const intro=h('header',{class:'bd-intro'},h('h2',null,'Find the source'),h('p',null,'Search the record itself. Compare passages before drawing conclusions.'));
  root.append(intro,form,feedback,results);
  let version=0,task=null;
  const reset=()=>{version++;task?.abort();task=null;results.replaceChildren();feedback.textContent='';go.disabled=false;};
  question.addEventListener('input',reset);card.addEventListener('change',reset);
  ctx.signal.addEventListener('abort',reset,{once:true});
  form.addEventListener('submit',async event=>{
    event.preventDefault();reset();const q=question.value.trim(),scope=card.value;
    if(q.length<3){feedback.textContent='Enter at least three characters.';question.focus();return;}
    const mine=version;task=new AbortController();go.disabled=true;feedback.textContent='Looking through permitted sources…';
    try{
      const data=await ctx.api('/api/ask/cortex',{method:'POST',body:scope?{q,card:scope}:{q},signal:task.signal});
      if(ctx.signal.aborted||mine!==version)return;
      if(data.mode==='emergency'){feedback.textContent='';results.append(ctx.emergency(data.emergency));return;}
      if(data.mode==='scope'){feedback.textContent='This search finds evidence. It cannot give a diagnosis, advice or a prediction. Try asking about a specific record.';return;}
      feedback.textContent=formatCoverage(data);
      const found=data.sources||[], compare=new Map();
      const details=h('details',{class:'bd-scope'},h('summary',null,'What was searched?'),
        h('p',null,'Date and word matches are combined with available indexed passages and a bounded selection of other records. A match is not confirmation. Repeated words may come from the same source.'),
        h('ul',null,(data.cards||[]).filter(item=>!scope||item.card===scope).map(item=>h('li',null,`${item.title}: ${item.records} · ${item.state.replaceAll('_',' ')}`))),
        h('p',null,'Atlas index: '+String(data.atlas||'unindexed')+'. Unreadable text or unindexed passages may not appear.'),
        h('a',{'data-nav':'1',href:'/app/records#open=atlas:vault'},'Manage Atlas index'));
      results.append(details);
      if(!found.length){results.append(h('p',{class:'bd-empty'},'No matching evidence in this search. Check your filter, try other wording, or update the Atlas index.'));return;}
      const compareView=h('section',{class:'bd-pair','aria-label':'Source comparison'});
      const selection=h('p',{class:'bd-help',role:'status'},'Choose two sources to compare.');
      results.append(selection,compareView);
      const buttons=[];
      const update=()=>{
        selection.textContent=compare.size===2?'Comparing two passages. Check the source dates and wording.':`${compare.size} of 2 selected for comparison`;
        for(const [b,item]of buttons){b.disabled=compare.size>=2&&!compare.has(item.key);b.textContent=compare.has(item.key)?'Remove from comparison':'Compare';b.setAttribute('aria-pressed',String(compare.has(item.key)));}
        compareView.replaceChildren();
        if(compare.size===2){for(const item of compare.values())compareView.append(source(item));compareView.scrollIntoView?.({block:'nearest'});}
      };
      function source(item){
        const url=linkSource(item.href),why=(item.via||[]).map(x=>({words:'Text or date',atlas:'Atlas passage',reranked:'Reranked'}[x])).filter(Boolean);
        return h('article',{class:'bd-evidence'},h('p',{class:'bd-kicker'},[item.key,item.kind,item.date||'Undated'].join(' · ')),
          h('h3',null,item.title),item.ai?h('strong',{class:'bd-origin'},'AI-written source · verify independently'):null,
          h('blockquote',null,highlightParts(item.excerpt,q).map(t=>t.hit?h('mark',null,t.text):t.text)),
          h('p',{class:'bd-help'},`Passage ${item.part} · ${why.join(' · ')||'Record text'}`),
          url?h('a',{class:'btn btn-quiet',href:url,'data-nav':'1'},'Open source ↗'):null);
      }
      for(const item of found){
        const node=source(item);const toggle=btn('Compare',()=>{if(compare.has(item.key))compare.delete(item.key);else if(compare.size<2)compare.set(item.key,item);update();},'btn btn-quiet');
        toggle.setAttribute('aria-pressed','false');buttons.push([toggle,item]);node.append(toggle);results.append(node);
      }
    }catch(e){if(mine===version&&!ctx.signal.aborted)feedback.textContent=describeError(e);}
    finally{if(mine===version&&!ctx.signal.aborted)go.disabled=false;}
  });
  return reset;
}

export async function openDesk(target,ctx,id,live,emergency){
  const tool=tools.find(t=>t.id===id);if(!tool&&!isTraceDesk(id))return;
  const ctl=new AbortController(),signal=ctl.signal;
  const title=h('h1',{tabindex:'-1'},tool?tool.name:traceNames[id]);
  const area=h('div',{class:'bd-body'}),status=h('p',{role:'status',class:'bd-feedback'});
  const wrap=h('div',{class:'lane-ask bd-wrap'},h('div',{class:'bd-rail'},title,h('a',{class:'btn btn-quiet','data-nav':'1',href:'/app/ask'},'Back to Ask')),switcher(id),status,area);
  target.replaceChildren(wrap);let dispose=null;
  const close=()=>{ctl.abort();if(typeof dispose==='function')dispose();wrap.replaceChildren();window.removeEventListener('pagehide',close);};
  window.addEventListener('pagehide',close,{once:true});live.aborts.add(close);
  const api=async(path,opts={})=>{
    if(signal.aborted)throw Error('Inactive workspace');
    const combined=opts.signal&&typeof AbortSignal.any==='function'?AbortSignal.any([opts.signal,signal]):signal;
    const res=await ctx.api(path,{...opts,signal:combined});
    if(signal.aborted||combined.aborted||!live.on)throw Error('Inactive workspace');
    return res;
  };
  const post=(name,body)=>api('/api/ask/desk/'+name,{method:'POST',body});
  const context={...ctx,api,signal,emergency,propose:async({title,due})=>{
    const {rev}=await post('guard',{op:'view'});
    return post('guard',{op:'propose',rev,title,due:due||''});
  }};
  context.transcribe=(blob,signal)=>voiceText({...context,signal:signal||context.signal},blob,true);
  if(isTraceDesk(id)){dispose=traceDesk(area,context,id);return;}
  title.focus({preventScroll:true});
  if(id==='cortex'){dispose=renderCortex(area,context);return;}
  status.textContent='Opening workspace…';
  try{
    const mod=await loaders[id]();if(signal.aborted)return;
    status.textContent='';dispose=await mod.mount(area,context);
    if(signal.aborted){if(typeof dispose==='function')dispose();return;}
    const confirm=h('div',{class:'bd-confirm',hidden:true});
    const clear=btn(`Clear ${tool.name} workspace`,async()=>{
      clear.disabled=true;
      try{
        const {rev}=await post(id,{op:'view'});if(signal.aborted)return;
        const erase=btn('Confirm clear',async()=>{
          erase.disabled=true;
          try{await post(id,{op:'clear_workspace',rev});if(!signal.aborted)ctx.nav('/app/ask');}
          catch(e){if(!signal.aborted){status.textContent=describeError(e);confirm.hidden=true;clear.disabled=false;}}
        },'btn btn-danger');
        confirm.replaceChildren(h('span',null,'Erase the saved entries here? Original records stay intact. Unsaved changes will be lost.'),erase,btn('Cancel',()=>{confirm.hidden=true;clear.disabled=false;clear.focus();}));
        confirm.hidden=false;confirm.lastElementChild.focus();
      }catch(e){if(!signal.aborted){clear.disabled=false;status.textContent=describeError(e);}}
    },'btn btn-quiet');
    wrap.append(h('footer',{class:'bd-foot'},h('span',null,'Private workspace · included in your account export'),clear,confirm));
  }catch(e){if(!signal.aborted){status.textContent=describeError(e);area.replaceChildren(h('a',{'data-nav':'1',href:'/app/account'},'Review account permissions'));}}
}
