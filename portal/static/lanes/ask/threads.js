/* A question about language, not a diagnosis. User-initiated, memory only. */
import {h} from '../../kit/balm.js';
import {fmtDay,safeHref,withDeadline,DEADLINES} from './model.js';
import {constellation,presentMap} from './constellation.js';
const labels={
  family:['Family mentioned','This may refer to a relative rather than to you. Read the complete sentence to check who it describes.'],
  negated:['Negative wording','The wording points to a denial or negative result at that time. It does not rule anything out today.'],
  possible:['Being considered','The wording suggests a possibility or something to investigate, not a confirmed finding.'],
  historical:['Past history','The wording points back in time. It does not tell us whether it still applies.'],
  hypothetical:['Conditional','This may describe a risk, instruction or an “if” scenario, not an event that happened.'],
  unmarked:['Mention only','No clear context cue matched. This is not evidence that a diagnosis was confirmed.'],
};
const name=k=>Object.hasOwn(labels,k)?labels[k][0]:labels.unmarked[0];
const desc=k=>Object.hasOwn(labels,k)?labels[k][1]:labels.unmarked[1];
const hint=t=>h('p',{class:'bt-hint'},t);
const small=t=>h('div',{class:'bt-caption'},t);
const when=v=>fmtDay(v.date)||'Undated';
function btn(text,fn,cls='bt-btn',attrs={}){const b=h('button',{type:'button',class:cls,...attrs},text);b.addEventListener('click',fn);return b;}
function badge(k){return h('span',{class:'bt-badge','data-kind':Object.hasOwn(labels,k)?k:'unmarked'},name(k));}
function quote(v){return h('blockquote',{class:'bt-words'},v.cut_left?'…':'',v.before,h('mark',null,v.match),v.after,v.cut_right?'…':'');}
function needle(){return h('svg',{viewBox:'0 0 42 30',width:40,height:30,fill:'none',stroke:'currentColor','stroke-width':1.7,'aria-hidden':'true'},
  h('path',{d:'M3 21 C12 21 12 8 21 8 S30 21 39 21 M3 9 C13 9 13 22 21 22 S30 9 39 9'}),
  [4,21,38].map((x,i)=>h('circle',{cx:x,cy:i===1?8:21,r:2.5,fill:'var(--surface)'})));}
/* embedded:true renders the same frame inline (desk workspaces) instead of a
 * modal dialog. An explicit Constellation launch requests a map whenever
 * presentMap validates the result, including sets of distinct sources. */
export function openThreads(host,search,{demo=false,initial='',emergency,done=()=>{},embedded=false,mapFirst=false}={}){
  const frame=embedded?h('div',{class:'bt-frame bt-embedded','aria-labelledby':'bt-title'}):h('dialog',{class:'bt-frame','aria-labelledby':'bt-title'});
  let alive=true, generation=0, data=null,active=null, pinned=null,filter='all',controller=null;
  let mapped=false, listOpen=false;
  const input=h('input',{type:'text',id:'bt-term',placeholder:'A term, such as asthma',autocomplete:'off',autocapitalize:'off',spellcheck:'false',maxlength:'64','aria-label':'Term to trace'});
  const action=h('button',{type:'submit',class:'bt-btn bt-main'},'Trace');
  const status=h('p',{class:'bt-status',role:'status'});
  const output=h('div',{class:'bt-output'});
  const header=h('header',{class:'bt-top'},h('div',{class:'bt-wordmark'},needle(),h('h2',{id:'bt-title'},'BALM ',h('em',null,'Threads'))),demo?h('span',{class:'bt-demo'},'Synthetic demo'):null,...(embedded?[]:[btn('Close ×',close,'bt-close',{'aria-label':'Close Threads'})]));
  const form=h('form',{class:'bt-query'},h('label',{for:'bt-term'},'Trace a term'),h('div',{class:'bt-field'},input,action),demo?btn('Try another term',()=>{input.value=input.value==='headache'?'asthma':'headache';run();},'bt-alt',{'aria-label':'Switch between headache and asthma examples'}):hint('Exact wording in Visits, Records and Cases. No model call.'));
  const blank=()=>h('div',{class:'bt-empty'},small('A closer reading'),h('h3',null,'See where the same words appear.'),hint('Trace a term through your English notes, then switch to Constellation to see wording shared by different records. The results are not saved to your Ask history.'));
  function reset(){generation++;controller?.abort();controller=null;action.disabled=false;data=active=pinned=null;mapped=listOpen=false;filter='all';output.replaceChildren();status.textContent='';}
  function close(){if(!alive)return;alive=false;reset();input.value='';if(frame.open)frame.close();frame.replaceChildren();frame.remove();done();}
  function focused(){const elem=output.querySelector('.bt-reader');elem?.focus({preventScroll:true});if(frame.clientWidth<750)elem?.scrollIntoView({block:'nearest'});}
  function choose(v){if(v===pinned)pinned=null;active=v;render();focused();}
  function source(v){const url=safeHref(v.href);return url&&!demo?h('a',{class:'bt-link',href:url,'data-nav':'1'},'Open original ↗'):null;}
  function detail(v){
    const flags=v.flags?.length?v.flags:['unmarked'];
    return h('article',{class:'bt-detail'},h('div',{class:'bt-row'},small(when(v)),h('span',{class:'bt-kind'},v.kind)),
      h('div',{class:'bt-badges'},flags.map(badge)),quote(v),
      h('div',{class:'bt-caption'},v.cues.length?'Wording cues':'About this mention'),
      v.cues.length?h('div',{class:'bt-cues'},v.cues.map(c=>h('span',null,'“',c,'”'))):null,
      flags.map(k=>hint(desc(k))),h('div',{class:'bt-origin'},h('span',null,v.title),source(v)));
  }
  function compare(){
    const [a,b]=[pinned,active].sort((x,y)=>(x.date||'9999').localeCompare(y.date||'9999'));
    const different=a.label!==b.label||String(a.flags)!==String(b.flags);
    const note=different?'The language differs. That alone does not establish a change in your health.':'Similar wording is not independent confirmation.';
    return h('section',{class:'bt-pair'},h('div',{class:'bt-row'},h('h3',null,'Read side by side'),btn(mapped?'Back to map':'Back to timeline',()=>{pinned=null;render();output.querySelector(mapped?'.bc-reading':'.bt-reader')?.focus();},'bt-alt')),
      h('div',{class:'bt-spread'},detail(a),detail(b)),h('div',{class:'bt-summary'},h('b',null,note),hint('A question for your visit: Which details in these notes apply to me now, and what supports that?')));
  }
  function render(){
    if(!alive||!data)return;
    const all=data.mentions;if(!all.length){output.replaceChildren(h('div',{class:'bt-empty'},h('h3',null,'No exact match in the text searched.'),hint('Try the wording used in the note or another spelling. This does not mean a condition is absent.')));return;}
    const available=presentMap(all,data.echo);
    if(!available)mapped=false;
    if(!all.includes(active))active=all[0];
    const paired=pinned&&pinned!==active;
    const modes=available&&!paired?h('div',{class:'bc-modes',role:'group','aria-label':'View mentions'},
      ...[false,true].map(toMap=>btn(toMap?'Constellation':'Timeline',()=>{
        if(mapped===toMap)return;
        mapped=toMap;filter='all';pinned=null;render();
        output.querySelector('.bc-modes [aria-pressed="true"]')?.focus({preventScroll:true});
      },'bc-mode',{'aria-pressed':String(mapped===toMap)})),
      !mapped&&data.echo.repeated?h('span',{class:'bc-call'},'Echo found repeated wording. Open Constellation to compare.'):null):null;
    const about=()=>{
      const coverage=(data.coverage||[]).map(r=>`${r.title}: ${r.state==='searched'?r.records+' records':({empty:'empty',not_installed:'not offered',unavailable:'unavailable'}[r.state]||'not searched')}`).join(' · ');
      return h('details',{class:'bt-about'},h('summary',null,'How this works and what was searched'),hint(coverage),hint('Exact phrase search in text available to Ask. English context rules can miss qualifiers. Dates refer to records, not necessarily the start of a condition. Prior AI reviews are excluded. Timeline filters apply only to that view. No query or excerpt is saved to Ask history.'));
    };
    if(mapped){
      function pick(v,origin){
        active=v;render();
        const reader=output.querySelector('.bc-reading');
        const point=output.querySelector('.bc-pin[aria-current="true"]');
        if(origin==='map'&&globalThis.window?.matchMedia?.('(min-width:781px)')?.matches)point?.focus({preventScroll:true});
        else {reader?.focus({preventScroll:true});reader?.scrollIntoView({block:'nearest'});}
      }
      function side(v){pinned=active;active=v;render();output.querySelector('.bt-pair button')?.focus();}
      output.replaceChildren(...[modes,paired?compare():constellation(data,active,{pick,compare:side,detail,when,name}),about()].filter(Boolean));
      const index=output.querySelector('.bc-index');
      if(index){index.open=listOpen;index.addEventListener('toggle',()=>{if(index.isConnected)listOpen=index.open;});}
      return;
    }
    const shown=all.filter(v=>filter==='all'||v.flags.includes(filter)||(filter==='unmarked'&&!v.flags.length));
    if(!shown.includes(active))active=shown[0];
    const buckets=['all',...Object.keys(labels).filter(k=>all.some(v=>v.flags.includes(k)||(k==='unmarked'&&!v.flags.length)))];
    const menu=h('select',{'aria-label':'Filter by wording'},buckets.map(k=>h('option',{value:k},k==='all'?'All wording':name(k))));menu.value=filter;
    menu.addEventListener('change',()=>{filter=menu.value;pinned=null;render();output.querySelector('select')?.focus();});
    const line=h('div',{class:'bt-row bt-tools'},h('h3',null,'In their words'),menu);
    const list=h('div',{class:'bt-history',role:'group','aria-label':'Dated mentions'},shown.map(v=>btn([
      h('span',{class:'bt-dot','aria-hidden':'true'}),h('span',{class:'bt-stamp'},when(v)),h('span',{class:'bt-class'},name(v.label))],()=>choose(v),'bt-event',{'data-kind':v.label,'aria-pressed':String(v===active),'aria-label':`${when(v)}, ${name(v.label)}, ${v.kind}`})));
    const reader=h('section',{class:'bt-reader',tabindex:'-1','aria-label':'Selected passage'},detail(active),
      shown.length>1?btn(pinned?'Cancel comparison':'Compare with another note',()=>{pinned=pinned?null:active;render();output.querySelector(pinned?'.bt-event[aria-pressed="false"]':'.bt-reader')?.focus();},'bt-btn bt-compare'):null);
    const body=pinned&&pinned!==active?compare():h('div',null,line,pinned?h('p',{class:'bt-prompt',role:'status'},'Select another date to compare its wording.'):null,
      h('div',{class:'bt-layout'},h('div',{class:'bt-rail'},small(`${shown.length} shown · newest first`),list),reader));
    output.replaceChildren(...[modes,body,about()].filter(Boolean));
    const selected=list.querySelector('[aria-pressed="true"]');if(selected)list.scrollTop=Math.max(0,selected.offsetTop-list.offsetTop-60);
  }
  async function run(){
    if(!alive)return;reset();const term=input.value.trim();
    if(term.length<2){status.textContent='Enter a term of at least two characters.';input.focus();return;}
    const current=generation;controller=new AbortController();action.disabled=true;status.textContent='Reading your notes…';
    try{
      const result=await search(term,controller.signal);
      if(!alive||generation!==current||!(frame.isConnected??frame.parentNode))return;
      if(result.emergency?.level==='now'){status.textContent='';output.replaceChildren(emergency(result.emergency));output.querySelector('[role="alert"]')?.scrollIntoView({block:'nearest'});return;}
      if(!Array.isArray(result.mentions))throw Error('Missing notes');
      data=result;mapped=embedded?mapFirst:Boolean(result.echo?.repeated);const n=result.total, partial=result.partial?'At least ':'';
      const missing=result.coverage?.some(v=>v.state==='unavailable');
      status.textContent=`Searched ${result.scanned} record${result.scanned===1?'':'s'}. ${partial}${n} mention${n===1?'':'s'} found.${result.limited?' Partial view — some records or matches may be missing.':''}${missing?' Some sources were unavailable.':''}`;
      render();
    }catch(e){if(!alive||generation!==current)return;reset();status.textContent=e.code==='consent_required'?'Permissions changed. Open Account → Consents to review them.':e.status===400?'Use a short term, not a sentence or link.':e.status===429?'A search is running. Try again shortly.':'Could not read the notes. Please try again.';}
    finally{if(generation===current)action.disabled=false;}
  }
  frame.append(header,form,status,output);output.append(blank());
  if(!embedded){frame.addEventListener('cancel',e=>{e.preventDefault();close();});frame.addEventListener('close',close);}
  form.addEventListener('submit',e=>{e.preventDefault();run();});input.addEventListener('input',()=>{reset();output.replaceChildren(blank());});host.append(frame);if(!embedded)frame.showModal();input.focus();if(!embedded&&initial){input.value=initial;run();}return close;
}
/* Desk deep links (ctx.open {type:'desk',id:'threads'|'constellation'}): the
 * same trace frame, embedded in the desk page instead of a modal. The trace
 * input is exposed and focused; nothing is searched until the person submits
 * a term. 'constellation' opens the map after that explicit search; 'threads'
 * opens the timeline first. */
export function traceDesk(area,ctx,id){
  const search=(term,signal)=>withDeadline(ctx.api('/api/ask/context',{method:'POST',body:{term},signal}),DEADLINES.overview);
  return openThreads(area,search,{embedded:true,mapFirst:id==='constellation',emergency:ctx.emergency,done:()=>{}});
}
