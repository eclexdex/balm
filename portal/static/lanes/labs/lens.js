/* BALM Lens: deliberately scoped to the current Labs mount. No storage or external I/O. */
import {h,aiDraft} from '../../kit/balm.js';
import {plan,label,raw,dayText,sameRow,verifyBundle} from './lens-model.js';
const base='/api/labs/';
const mark=()=>h('svg',{viewBox:'0 0 36 36',width:32,height:32,'aria-hidden':'true',fill:'none',stroke:'currentColor','stroke-width':'1.6'},h('circle',{cx:13,cy:18,r:11}),h('circle',{cx:23,cy:18,r:11}),h('path',{d:'M18 8 Q8 18 18 28 Q28 18 18 8Z',fill:'currentColor'}));
function button(text,fn,cls='bl-button',props={}){const b=h('button',{type:'button',class:cls,...props},text);b.addEventListener('click',fn);return b;}
function select(title,cls,list,value,fn){const node=h('select',{class:cls,'aria-label':title},list.map(([k,v])=>h('option',{value:k},v)));node.value=value;node.addEventListener('change',()=>fn(node.value));return node;}
const kicker=t=>h('div',{class:'bl-kicker'},t);
const p=t=>h('p',{class:'bl-muted'},t);
const validId=s=>typeof s==='string'&&/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,90}$/.test(s);
const stateOf=r=>r.needs_confirm?'Needs review':({human:'Entered by hand',confirmed:'Confirmed',corrected:'Corrected',auto:'Automatically read',rejected:'Rejected'}[r.confirm_status]||'Not verified');
const names={compare:'Compare',sources:'Source records',visit:'Visit sheet'};
function chart(m,inspect){
  const v=m.points.map(pt=>pt.value);if(v.length<2||m.reason)return null;
  const lo=Math.min(...v),hi=Math.max(...v),span=hi-lo||1;
  const start=Date.parse(m.from.collected),end=Date.parse(m.to.collected);
  const x=row=>32+536*(Date.parse(row.collected)-start)/(end-start),y=n=>hi===lo?84:141-113*(n-lo)/span;
  const svg=h('svg',{class:'bl-chart',viewBox:'0 0 600 172',role:'img','aria-label':`${label(m.to)}. ${v.length} readings in ${m.unit}. Exact values are in Source records.`});
  for(const a of [28,84,141])svg.append(h('line',{x1:32,x2:568,y1:a,y2:a,class:'bl-grid'}));
  if(m.median!==null)svg.append(h('line',{x1:32,x2:568,y1:y(Number(m.median)),y2:y(Number(m.median)),class:'bl-med'}));
  const coords=m.points.map(({value,row})=>[x(row),y(value)]);
  if(!m.omitted)svg.append(h('polyline',{points:coords.map(c=>c.join(',')).join(' '),class:'bl-path'}));
  coords.forEach(([cx,cy],i)=>{const row=m.points[i].row,edge=!i||i===v.length-1;
    const dot=h('g',{class:'bl-dot'},h('title',null,`${dayText(row.collected)} · ${raw(row)}`),edge?h('circle',{cx,cy,r:15,class:'bl-halo'}):null,
      h('circle',{cx,cy,r:edge?7:4.5,class:edge?'bl-end':'bl-point'}),h('circle',{cx,cy,r:15,fill:'transparent'}));
    dot.addEventListener('click',()=>inspect(row));svg.append(dot);
  });
  const axis = day=>new Date(day).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'2-digit',timeZone:'UTC'});
  return h('figure',{class:'bl-figure'},h('div',{class:'bl-plane'},
    h('div',{class:'bl-yaxis'},...(hi===lo?[h('span',null,''),h('span',null,String(hi)),h('span',null,'')]:[h('span',null,String(hi)),h('span',null,String(lo))])),svg),
    h('figcaption',null,h('span',null,axis(m.from.collected)),h('span',null,m.unit),h('span',null,axis(m.to.collected))));
}
export function openLens(host,api,tests,{demo=false,initial=null,openReport=null,done=()=>{}}={}){
  const allowed=tests.filter(t=>validId(t.group)&&t.group!=='unmapped');
  let model=null,key=allowed.some(t=>t.group===initial)?initial:allowed[0]?.group;
  let tab='compare',chosen=null,ctrl=null,alive=true,loading=false,question='';
  const dialog=h('dialog',{class:'bl-dialog','aria-labelledby':'bl-heading'}),body=h('div',{class:'bl-body'}),notice=h('div',{class:'bl-notice',role:'status'});
  const close=()=>{if(!alive)return;alive=false;ctrl?.abort();question='';model=null;chosen=null;if(dialog.open)dialog.close();dialog.replaceChildren();dialog.remove();done();};
  const request=()=>{ctrl?.abort();ctrl=new AbortController();const ac=ctrl;return {ok:()=>alive&&ctrl===ac&&!ac.signal.aborted&&dialog.isConnected,get:(path,opts={})=>api(base+path,{...opts,signal:ac.signal})};};
  const nav=h('nav',{class:'bl-nav','aria-label':'Lens views'});
  const tabs=Object.fromEntries(Object.entries(names).map(([k,v])=>[k,button(v,()=>go(k),'bl-tab')]));nav.append(...Object.values(tabs));
  const picker=select('Lab test','bl-test',allowed.map(t=>[t.group,label(t)]),key,v=>{key=v;question='';load();});
  const top=h('header',{class:'bl-top'},h('div',{class:'bl-brand'},mark(),h('h2',{id:'bl-heading'},'BALM ',h('em',null,'Lens'))),demo?h('span',{class:'bl-demo'},'Synthetic demo'):null,
    button('Close ×',close,'bl-close',{'aria-label':'Close Lens'}));
  dialog.append(top,h('div',{class:'bl-tools'},nav,picker),notice,body);
  dialog.addEventListener('cancel',e=>{e.preventDefault();close();});dialog.addEventListener('close',close);host.append(dialog);dialog.showModal();
  function go(next,row=null){if(!alive||loading||!model)return;ctrl?.abort();chosen=row;tab=next;render();body.querySelector('h3')?.focus();}
  function retry(msg){if(!alive)return;ctrl?.abort();loading=false;model=null;chosen=null;body.replaceChildren(p(msg),button('Reload results',load));notice.textContent='';}
  async function load(){
    if(!alive)return;
    if(!key){body.replaceChildren(p('No matched lab tests to compare yet. Add a dated result in Labs.'));picker.disabled=true;return;}
    const op=request();model=null;chosen=null;loading=true;tab='compare';notice.textContent='Reading the selected test…';body.replaceChildren();
    try{const d=await op.get('analytes/'+encodeURIComponent(key));if(!op.ok())return;
      if(!d||d.group!==key||!Array.isArray(d.facts)||d.facts.some(r=>r.group!==key))throw Error();
      model=plan(d.facts);loading=false;render();
    }catch{if(op.ok())retry('This test could not be loaded. It may have changed.');}
  }
  function heading(text){return h('h3',{tabindex:'-1'},text);}
  function endpoint(which,r){
    const start=which==='From';const list=model.rows.map(v=>[v.fact_id,`${dayText(v.collected)} · ${raw(v)}`]);
    const dates=select(which+' reading',start?'bl-start':'bl-end-date',list,r.fact_id,id=>{
      ctrl?.abort();model=plan(model.rows,start?id:model.from.fact_id,start?model.to.fact_id:id);render();body.querySelector(start?'.bl-start':'.bl-end-date')?.focus();
    });
    return h('div',{class:'bl-when'},kicker(which),dates,button('View source ↗',()=>go('sources',r),'bl-link',{'aria-label':'View '+which.toLowerCase()+' source'}));
  }
  function compare(){
    const m=model;const title=heading(label(m.to));
    const caption=m.reason?h('div',{class:'bl-hold'},h('strong',null,'Comparison paused'),p(m.reason),button('Review readings',()=>go('sources'),'bl-link')):
      h('div',{class:'bl-summary'},h('div',null,kicker('Change'),h('div',{class:'bl-delta'},h('b',null,m.delta),h('span',null,m.unit))),
        h('div',{class:'bl-scale'},kicker('Selected results'),h('strong',null,`${raw(m.from)} → ${raw(m.to)}`)));
    const info=h('aside',{class:'bl-aside'},kicker('How this was calculated'),h('h4',null,m.reason?'Check the record':'Two dates, one test'),
      m.reason?p('A missing date, a second result on a day, or a reading that still needs a check can change the story.'):
        p(`BALM checked both units, then subtracted the earlier result from the later one in ${m.unit}. A change by itself is not a diagnosis.`),
      h('dl',null,h('dt',null,'Loaded readings'),h('dd',null,String(m.rows.length)),h('dt',null,'Plotted in period'),h('dd',null,m.reason?'—':String(m.points.length)),
        h('dt',null,'Period median'),h('dd',null,m.median===null?'—':`${m.median} ${m.unit}`)),
      m.omitted?p(`${m.omitted} in this period left out. No line or median is drawn across the gap.`):null,
      button('Prepare visit sheet →',()=>go('visit'),'bl-primary'),button('See all sources',()=>go('sources'),'bl-link'));
    return h('div',{class:'bl-columns'},h('section',{class:'bl-plot'},title,caption,chart(m,row=>go('sources',row)),
      m.reason?null:h('div',{class:'bl-key'},h('span',null,'●  Readings'),m.median!==null?h('span',null,'┄  Your median, not a target'):null),
      h('div',{class:'bl-dates'},endpoint('From',m.from),endpoint('To',m.to))),info);
  }
  async function current(op,r){
    const now=await op.get('analytes/'+encodeURIComponent(key));if(!op.ok())return false;
    const fresh=Array.isArray(now?.facts)&&now.group===key&&now.facts.length===model.rows.length;
    const index=new Map((fresh?now.facts:[]).map(v=>[v.fact_id,v]));
    if(!fresh||!model.rows.every(v=>sameRow(v,index.get(v.fact_id)))||(r&&!sameRow(r,index.get(r.fact_id)))){retry('Your results changed. Reload them before continuing.');return false;}return true;
  }
  async function verify(r,slot,ai=false){
    const op=request();slot.replaceChildren(p(ai?'Checking the selected reading…':'Checking the report export…'));
    try{
      if(!await current(op,r)||!op.ok())return;
      if(ai){
        slot.replaceChildren(p('Waiting for BALM to explain this reading…'));
        const answer=await op.get('explain',{method:'POST',body:{fact_id:r.fact_id}});
        if(!op.ok()||!await current(op,r)||!op.ok())return;
        if(!answer?.text || answer.ai_draft!==true)throw Error();
        const cites=Array.isArray(answer.citations)?answer.citations:[];
        const draft=h('div',null,h('p',null,answer.text),...cites.map(c=>p(`PMID ${c.pmid} · ${c.title}`)));
        slot.replaceChildren(aiDraft(draft,{model:answer.model,sources:cites.map(c=>`PMID ${c.pmid}`)}));
      }else{
        const exportData=await op.get('reports/'+encodeURIComponent(r.report_id)+'/fhir',{headers:{Accept:'application/fhir+json'}});
        if(!op.ok()||!await current(op,r)||!op.ok())return;
        const response=verifyBundle(r,exportData);
        slot.replaceChildren(response.ok?h('div',{class:'bl-match'},h('strong',null,'Export matches this reading'),p(`${dayText(response.day)} · ${response.quantity} · LOINC ${response.code}`),p('This checks the exported fields, not the accuracy of the original reading.')):h('div',{class:'bl-hold'},'Could not match this result to its export. Review the original before sharing.'));
      }
    }catch(e){if(op.ok())slot.replaceChildren(p(e?.code==='consent_required'?'AI and literature permissions are required. Check Account → Consents.':'Unable to complete this check. Try again.'));}
  }
  function sources(){
    const m=model,r=chosen||m.to,output=h('div',{role:'status',class:'bl-output'});
    const list=h('div',{class:'bl-list','aria-label':'All readings'},[...m.rows].reverse().map(v=>button([h('span',null,dayText(v.collected)),h('b',null,raw(v)),h('small',null,stateOf(v))],()=>{ctrl?.abort();chosen=v;render();body.querySelector('.bl-source h4')?.focus();},'bl-row',{'aria-pressed':String(v===r)})));
    const panel=h('section',{class:'bl-source'},kicker(stateOf(r)),h('h4',{tabindex:'-1'},dayText(r.collected)),
      h('p',{class:'bl-reading'},r.name_raw||label(r),' · ',h('mark',null,raw(r))),p([r.panel,r.loinc?'LOINC '+r.loinc:null,r.confirm_status==='human'?null:r.page?'Page '+r.page:null].filter(Boolean).join(' · ')),
      r.range_raw?p('Printed range: '+r.range_raw):p('No range printed for this entry.'),
      r.original?p(`Before correction: ${raw(r.original)}`):null,
      openReport&&validId(r.report_id)?button('Open report in Labs ↗',()=>{close();openReport(r.report_id);},'bl-link'):null,
      h('div',{class:'bl-actions'},button('Check FHIR export',()=>verify(r,output),'bl-primary',{disabled:!validId(r.report_id)}),
        demo?null:button('Explain with AI',()=>verify(r,output,true),'bl-button',{disabled:!validId(r.fact_id)||r.needs_confirm||r.confirm_status==='rejected'})),
      p(demo?'This demo checks a synthetic export locally. No AI requests.':'The export check reads this report’s FHIR file and records an export event. AI explanation uses your existing permissions.'),output);
    return h('section',null,heading('Source records'),p(`${m.rows.length} readings · ${label(r)} · newest first`),h('div',{class:'bl-records'},list,panel));
  }
  function visit(){
    const m=model;const input=h('textarea',{rows:3,maxlength:480,'aria-label':'Question for my visit',placeholder:'Write your question here…'});input.value=question;input.addEventListener('input',()=>{question=input.value;});
    const lines=[demo?'BALM Lens · SYNTHETIC EXAMPLE':'BALM Lens · Visit sheet',label(m.to),...(!m.reason?[`Change: ${m.delta} ${m.unit}`]:['No comparison: '+m.reason]),
      ...[m.from,m.to].map(r=>`${dayText(r.collected)}  ·  ${raw(r)}  ·  ${stateOf(r)}${r.loinc?'  ·  LOINC '+r.loinc:''}`),
      m.reason?'Check the full source list before drawing conclusions.':`Based on two selected readings, not an interpretation.${m.omitted?' Some intermediate results were not plotted.':''}`];
    const download=async()=>{const op=request();try{
      if(!await current(op)||!op.ok())return;
      const content=[...lines,'','Question for my visit:',question.trim()||'What else should we consider when reading these results?'].join('\n');
      const url=URL.createObjectURL(new Blob([content],{type:'text/plain;charset=utf-8'}));const link=h('a',{href:url,download:'BALM-visit.txt'});link.click();setTimeout(()=>URL.revokeObjectURL(url),1500);notice.textContent='Visit sheet prepared on this device.';
    }catch{if(op.ok())retry('Could not recheck your results. No sheet was saved.');}};
    return h('div',{class:'bl-columns'},h('section',{class:'bl-paper'},heading('For my next visit'),...lines.slice(1).map(s=>h('p',null,s)),h('label',null,'My question',input)),
      h('aside',{class:'bl-aside'},kicker('Your copy'),h('h4',null,'Bring the question'),p('Your note stays here until you close Lens or switch tests. The download contains health information. Nothing is sent.'),
      button('Use a suggested question',()=>{question=m.reason?'Which readings should we compare, and why?':`What might explain the change in ${label(m.to)} between these dates?`;input.value=question;input.focus();},'bl-button'),
      button('Download visit sheet',download,'bl-primary',{disabled:!!m.reason}),m.reason?p('Resolve the comparison before downloading.'):null,button('Back to comparison',()=>go('compare'),'bl-link')));
  }
  function render(){
    if(!alive||!model)return;notice.textContent='';for(const [name,b] of Object.entries(tabs)){b.setAttribute('aria-pressed',String(name===tab));b.disabled=!model.rows.length||(name==='visit'&&model.rows.length<2);}
    body.replaceChildren(!model.rows.length?p('No readings for this test.'):tab==='compare'?compare():tab==='sources'?sources():visit());
    dialog.scrollTop=0;
  }
  load();return close;
}
