/* The room is a projection of the caller's run, never another review engine.
 * A historical frame uses checkpoint data, not a later grade or conclusion.
 * No model call, send or persistence on view, seek, seat selection or playback. */
import {h} from '../../kit/balm.js';

const list = x => Array.isArray(x) ? x : [];
const text = x => typeof x === 'string' ? x.trim() : '';
const records = x => list(x).filter(r=>r && typeof r==='object');
const nonnegative = x=>Number.isSafeInteger(x) && x>=0 ? x : 0;
const words = s => text(s).replaceAll('_',' ');
const label = (role, labels) => Object.hasOwn(labels,role) ? labels[role] : words(role) || 'Reviewer';
const role = x => text(x?.role || x?.seat);
const chron = r => r?.chronicle?.version===1 ? r.chronicle : {};
const history = r => records(chron(r).events).filter(e=>Number.isSafeInteger(e.seq));
const el = (tag,cls,...children)=>h(tag,{class:'rr-'+cls},...children);
const note = s=>el('p','note',s);
const kicker = s=>el('span','kicker',s);
const count = (n,name)=>`${n} ${name}${n===1?'':'s'}`;
const clear = node=>{node.textContent='';};
const add = (node,...children)=>{for(const child of children)if(child)node.appendChild(child);};
function button(name,cls,fn,attrs={}) {
  const b=h('button',{type:'button',class:`btn rr-${cls}`,...attrs},name);
  b.addEventListener('click',fn);return b;
}
function unique(items,key){const seen=new Set();return items.filter(x=>{const k=key(x);if(!k||seen.has(k))return false;seen.add(k);return true;});}

export function modelGroups(run) {
  const m=new Map();
  for(const row of records(chron(run).models)){
    const model=text(row.model), id=text(row.model_id);
    if (!model && !id) continue;
    const k=JSON.stringify([model,id]);
    if(!m.has(k))m.set(k,{model,id,roles:[],calls:0,fallbacks:[]});
    const group=m.get(k);group.calls+=nonnegative(row.calls);
    if(role(row)&&!group.roles.includes(role(row)))group.roles.push(role(row));
    if(text(row.fallback_from)&&!group.fallbacks.includes(row.fallback_from))group.fallbacks.push(row.fallback_from);
  }
  return [...m.values()];
}

export function reviewerRows(run,labels={}) {
  const claims=list(run?.claims), seals=records(chron(run).first);
  return unique(records(run?.roster),role).map(s=>{
    const id=role(s), initial=seals.find(v=>role(v)===id);
    const mine = claims.map((c,i)=>c?.agent===id?i:null).filter(Number.isInteger);
    const first = (initial ? list(initial.claims) : mine.filter(i=>claims[i].round==='read'))
      .filter(i=>Number.isInteger(i) && mine.includes(i) && claims[i]?.round==='read');
    return {role:id,label:label(id,labels),status:text(s.stage)||'unknown',first,recorded:!!initial,
      changes:records(run.minds).filter(m=>m.seat===id&&text(m.now)),
      positions:records(run.issues).flatMap(i=>records(i.positions).filter(p=>p.seat===id).map(p=>({issue:text(i.title),position:text(p.position)}))),
      claimIds:mine,claims:mine.length,model:text(s.model),doing:text(s.doing)};
  });
}

export function reviewFrame(run,index=null,labels={}) {
  const now=index===null, events=history(run);
  const event=now?null:events[index];
  const seats=now ? reviewerRows(run,labels).map(({role,label,status,claims})=>({role,label,status,claims})) :
    unique(records(event?.seats),role).map(s=>({role:role(s),status:text(s.status)||'unknown',label:label(role(s),labels),claims:nonnegative(s.claims)}));
  const seated = new Set(seats.map(s=>s.role));
  const active=now?records(run?.progress?.now).map(role):[text(event?.seat),...list(event?.active).map(a=>typeof a==='string'?a:role(a))];
  const claims=list(run?.claims), ids=new Set(now?claims.map((_,i)=>i):(event?events.slice(0,index+1).flatMap(e=>list(e.claim_ids)).filter(Number.isInteger):[]));
  const links=[], allowed=new Set();
  for(const i of ids){
    const c=claims[i]; if(!c||!seated.has(c.agent))continue;
    for(const cite of list(c.cites)) if(text(cite).startsWith('record:')) allowed.add(cite.slice(7));
    // Never infer a response edge from matching wording or a mention.
    const j=c.to;
    if(!Number.isInteger(j)||j<0||j>=i||!ids.has(j)||!['agree','disagree','refine'].includes(c.position))continue;
    const to=claims[j]?.agent;
    if(to!==c.agent&&seated.has(to))links.push({from:c.agent,to,position:c.position});
  }
  const evidence=records(run?.records).filter(r=>allowed.has(String(r.id))).map(r=>{
    const citations=[...ids].filter(i=>seated.has(claims[i]?.agent)&&list(claims[i]?.cites).includes('record:'+r.id));
    const detail=citations.map(i=>`Claim ${i+1} · ${label(claims[i].agent,labels)}: ${text(claims[i].text)}`).join('\n');
    return {id:String(r.id),label:text(r.title)||'Record',detail};
  });
  const status=({held:'Waiting for your decision',released:'Released by you',failed:'Stopped before completion',running:'Review in progress'})[run?.status]||'Review status unavailable';
  const titles={claims:`${label(event?.seat,labels)} · ${count(list(event?.claim_ids).length,'new claim')}`,
    changed_mind:`${label(event?.seat,labels)} revised an assessment`,position:`${label(event?.seat,labels)} responded to an issue`};
  const phase=now ? text(records(run?.rounds).find(r=>r.status==='running')?.label)||status : titles[event?.kind]||text(event?.label)||words(event?.phase);
  return {seats,phase,active:[...new Set(active.filter(s=>seated.has(s)))],links,evidence,
    issues:records(now?run?.issues:event?.issues).map(i=>({title:text(i.title),status:text(i.status)})),
    detail:now?'':text(event?.detail),seq:event?.seq??null};
}

export function makeRoom(initial,hooks={}) {
  const labels={referee:'Referee',...(hooks.labels||{})}, root=h('section',{class:'rr-shell','aria-label':'Health review room'});
  const say=s=>hooks.say?hooks.say(text(s),run):text(s);
  const written=c=>hooks.claim?hooks.claim(c,run):text(c?.text);

  const runId=String(initial.id);
  let run=initial,mode=initial.status==='running'?'room':'brief',index=null,selected='',guided=false,timer=null,dead=false;
  let tool=null,spatial=null,stage=null,slot=null,body=null,detail=null,tools=null,clock=null,roster=null,tabs=null;
  let lifetime=new AbortController(), visual=false;
  const reduce=globalThis.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches===true;
  const tabset=[['brief','Evidence brief'],['room','Review room'],['matrix','First reads'],['challenge','Challenges'],['compare','Compare']];
  function stop(){clearTimeout(timer);timer=null;guided=false;}
  function teardown(){
    stop();lifetime.abort();lifetime=new AbortController();
    try{if(typeof tool==='function')tool();else tool?.dispose?.();}finally{tool=null;}
    spatial?.dispose();spatial=null;stage=null;visual=false;
  }
  function dispose(){if(dead)return;dead=true;teardown();clear(root);run=null;}
  function choose(next){
    if(dead||!tabset.some(([id])=>id===next)||next===mode&&body)return;
    teardown();mode=next;index=null;draw();
  }
  function init(){
    clear(root);
    tabs=h('div',{class:'rr-tabs',role:'group','aria-label':'Review views'},tabset.map(([id,title])=>button(title,'tab',()=>choose(id),{id:`rr-${id}`})));
    body=el('div','body');add(root,tabs,body);
  }
  function draw(){
    if(dead)return;
    if(!body)init();
    for(const [id] of tabset)root.querySelector('#rr-'+id).setAttribute('aria-pressed',String(mode===id));
    clear(body);
    if(mode==='brief')brief();
    if(mode==='matrix')matrix();
    if(mode==='room')buildRoom();
    if(mode==='challenge'||mode==='compare')void openTool(mode);
  }
  function showSeat(id){selected=id;choose('room');if(mode==='room')paint();}
  async function openTool(id){
    const signal=lifetime.signal;
    if(id==='compare'&&!['held','released'].includes(run.status)){
      add(body,note('Compare becomes available when the review finishes.'));return;
    }
    add(body,note(id==='compare'?'Opening the comparison…':'Checking the evidence links…'));
    try{
      const mod=await(id==='compare'?import('./compare.js'):import('./challenge.js'));
      if(signal.aborted||dead)return;
      clear(body);
      const ctx={...hooks,labels,signal,onFocus:item=>{
        if(signal.aborted)return;
        const id=typeof item==='string'?item:role(item)||list(run.claims)[item?.claim??item]?.agent;
        if(id)showSeat(id);
      }};
      tool=(id==='compare'?mod.mountCompare:mod.mountChallenges)(body,run,ctx);
    }catch(error){
      if(!signal.aborted){clear(body);add(body,note('This panel could not open. The original review is still available below.'));console.error('Health review panel unavailable:',id,error?.name);}
    }
  }
  function brief(){
    const open=records(run.issues).filter(x=>x.status!=='resolved');
    const changes=records(run.minds).filter(m=>text(m.now));
    const frame=reviewFrame(run,null,labels);
    const countChecks=records(run.claims).filter(c=>c.check==='contradicted'||c.check==='not_supported').length;
    const gap=list(run.synthesis?.gaps).map(text).find(Boolean)||text(run.advocate?.decider);
    const top=open[0];
    const focus=top?say(top.question||top.title):gap?say(gap):run.status==='running'?'Review in progress':'See the review and source checks below.';
    add(body,el('div','brief',el('div','lead',kicker(top?'Still open':gap?'What would change the assessment':'Review overview'),el('h3','title',focus),
      note([count(frame.evidence.length,'cited record'),count(open.length,'open issue'),count(countChecks,'unsupported or contradicted claim')].join(' · '))),
      el('div','actions',button('Explore the room →','go',()=>choose('room')),button('Inspect evidence','link',()=>choose('challenge')))));
    if(changes.length){const m=changes[0];add(body,el('div','callout',kicker(`${label(m.seat,labels)} · revised assessment`),h('p',null,say(m.now)),text(m.because)?note(say(m.because)):null));}
    if(run.variant?.parent_id)add(body,el('div','callout',kicker('Separate review'),h('p',null,run.variant.exclude_id?'One selected record was left out.':'A different model configuration was requested.'),button('Compare with original','link',()=>choose('compare'))));
    if(run.status==='failed')add(body,note('This run stopped. Partial observations are not a completed review.'));
  }
  function matrix(){
    const rows=reviewerRows(run,labels),models=modelGroups(run);
    add(body,kicker('First reads  /  Later positions'),el('h3','title','What changed, and why?'),note('The initial read is separate from later replies. A missing assessment is not agreement.'));
    if(!rows.length)add(body,note('No seated reviewers recorded yet.'));
    const grid=el('div','grid');
    for(const s of rows){
      const row=el('article','row');const c=run.claims?.[s.first[0]];
      const changed=s.changes.at(-1),position=s.positions.at(-1);
      add(row,el('div','role',button(s.label,'name',()=>showSeat(s.role)),note(words(s.status))),
        el('div','cell',kicker(s.recorded?'Recorded first read':'Initial claim'),h('p',null,c?written(c):'No initial claim recorded.'),s.first.length>1?note(`${s.first.length} initial claims`):null),
        el('div','cell',kicker(changed?'Revised':position?'Later position':'No recorded revision'),
            h('p',null,changed?say(changed.now):position?say(position.position):'—'),changed?.because?note(say(changed.because)):null));
      add(grid,row);
    }
    add(body,grid,el('h3','title','Which models answered?'),note('Reviewers are roles, not independent witnesses. Different deployments can serve the same model.'));
    if(!models.length)add(body,note('No deployment history for this run. A configured model is not proof it answered.'));
    for(const g of models)add(body,el('div','model',h('b',null,g.model||'Alias not recorded'),h('p',null,g.roles.map(r=>label(r,labels)).join(' · ')),
      note(`${count(g.calls,'call')} · ${g.id?'Deployment: '+g.id:'Deployment not recorded'}`),g.fallbacks.length?note('Fallback from '+g.fallbacks.join(', ')):null));
  }
  function goTo(i){
    stop();const n=history(run).length;index=i==null||!n||i>=n?null:Math.max(0,i);paint();
  }
  function play(){
    if(guided){stop();paint();return;}
    const frames=history(run);if(!frames.length)return;
    guided=true;if(index==null||index>=frames.length-1)index=0;
    function advance(){
      if(!guided||dead||mode!=='room')return;
      paint();timer=setTimeout(()=>{if(!guided||dead)return;
        if(index>=history(run).length-1){goTo(null);return;}
        index++;advance();},2600);
    }
    advance();
  }
  function buildRoom(){
    clock=el('div','clock');tools=el('div','transport');slot=el('div','scene');roster=el('div','seats');detail=el('div','detail');
    add(body,clock,tools,slot,roster,detail);
    paint();
  }
  async function toggle3D(){
    if(visual){visual=false;spatial?.dispose();spatial=null;stage=null;paint();return;}
    visual=true;stage=el('div','stage');const node=stage,signal=lifetime.signal;paint();add(node,note('Preparing the 3D room…'));
    try{
      const {mountSpatial}=await import('./spatial.js');
      if(dead||signal.aborted||stage!==node||!visual)return;
      clear(node);spatial=mountSpatial(node,{signal,reduced:reduce,onSelect:id=>{if(!signal.aborted&&node===stage){selected=id;paint();}}});
      paint();
    }catch(error){if(!signal.aborted&&node===stage){visual=false;stage=null;spatial=null;paint();add(roster,note('3D is unavailable. Use the reviewer list instead.'));}}
  }
  function paint(){
    if(dead||mode!=='room'||!clock)return;
    const frames=history(run), live=index===null;
    const frame=reviewFrame(run,index,labels), selectedSeat=(guided&&frame.seats.find(s=>frame.active.includes(s.role)))||frame.seats.find(s=>s.role===selected)||frame.seats.find(s=>frame.active.includes(s.role))||frame.seats[0];
    const focus=selectedSeat?.role||'';
    const active=document.activeElement;
    const restore=active && body.contains?.(active)?active.getAttribute('data-rr-focus'):null;
    clear(clock);clear(tools);clear(roster);clear(detail);
    const stageName=live?(run.status==='running'?'Live · polling':'Latest state'):`Checkpoint ${index+1} / ${frames.length}`;
    const phase=frame.phase||'Waiting for a recorded stage';
    add(clock,el('div','phase',kicker(stageName),el('h3','title',phase)),button(visual?'Table view':'3D room','view',toggle3D,{'aria-pressed':String(visual),'data-rr-focus':'view'}));
    if(frames.length){
      const slider=h('input',{type:'range',min:0,max:frames.length,step:1,value:live?frames.length:index,class:'rr-scrub','aria-label':'Review checkpoint','aria-valuetext':stageName,'data-rr-focus':'slider'});
      slider.addEventListener('change',()=>goTo(Number(slider.value)));
      const move=(name,cls,fn)=>button(name,cls,fn,{'data-rr-focus':cls});
      const back=move('←','back',()=>goTo(live?frames.length-1:index-1));back.setAttribute('aria-label','Previous checkpoint');back.disabled=index===0;
      const next=move('→','forward',()=>goTo(index+1));next.setAttribute('aria-label','Next checkpoint');next.disabled=live;
      add(tools,move(guided?'Pause':'Guided replay','play',play),back,slider,next,move(run.status==='running'?'Live':'Latest','latest',()=>goTo(null)));
    }else add(tools,note('No recorded checkpoints. Only the current summary is available.'));
    if(chron(run).truncated)add(tools,note('History is partial. Some checkpoints are unavailable.'));
    const focusQuestion=frame.issues.find(x=>x.status!=='resolved');
    if(visual){if(slot.firstChild!==stage){clear(slot);add(slot,stage);}spatial?.update({...frame,selected:focus,guided});}
    else{
      clear(slot);
      const line=focusQuestion?(live?say(focusQuestion.title):focusQuestion.title):frame.detail||phase;
      const table=el('div','table',kicker(focusQuestion?'Open question':'Recorded activity'),el('h3','focus',line),
        el('p','counter',`${count(frame.seats.length,'reviewer')} · ${count(frame.evidence.length,'cited record')}`));
      add(slot,table);
    }
    if(frame.detail&&(visual||focusQuestion))add(roster,note(frame.detail));
    if(!live){
      const event=frames[index];
      if(event?.kind==='changed_mind'&&!chron(run).truncated){
        const n=frames.slice(0,index).filter(e=>e.kind==='changed_mind').length;
        const revision=run.minds?.[n];
        if(revision?.seat===event.seat&&list(event.claim_ids).includes(revision.claim)){
          add(roster,el('div','callout',kicker('At this checkpoint'),h('p',null,text(revision.now)),note(text(revision.because))));
        }
      }else if(event?.kind==='claims'){
        for(const i of list(event.claim_ids).slice(0,3)){
          const c=run.claims?.[i];if(c&&c.agent===event.seat)add(roster,el('div','excerpt',kicker(`Claim ${i+1}`),h('p',null,text(c.text))));
        }
      }
    }
    const bank=el('div','bank');
    for(const s of frame.seats){
      const name=s.label,status=frame.active.includes(s.role)?'Active':words(s.status);
      const b=button('', 'seat',()=>{selected=s.role;paint();},{'aria-pressed':String(focus===s.role),'data-rr-focus':'seat-'+s.role});
      add(b,el('span','initial',name.slice(0,1)),el('span','bio',h('b',null,name),h('small',null,`${status} · ${count(s.claims,'claim')}`)));
      if(frame.active.includes(s.role))b.classList.add('rr-active');add(bank,b);
    }
    if(!visual||!spatial)add(roster,bank);
    if(!frame.seats.length)add(roster,note('No reviewer has been recorded at this stage.'));
    if(selectedSeat){
      add(detail,kicker(selectedSeat.label));
      if(!live){
        add(detail,h('p',null,`${words(selectedSeat.status)} · ${count(selectedSeat.claims,'claim')} at this checkpoint.`),note('This is a checkpoint, not the final assessment. Return to Latest to inspect the completed findings.'));
      }else{
        const row=reviewerRows(run,labels).find(s=>s.role===focus);
        const changed=row.changes.at(-1);
        if(row.doing&&run.status==='running')add(detail,h('p',null,row.doing));
        if(row.model)add(detail,h('details',null,h('summary',null,'Model used'),note(row.model)));
        if(changed)add(detail,h('p',null,'Revised: '+say(changed.now)),changed.because?note(say(changed.because)):null);
        const pos=row.positions.at(-1);if(pos&&pos.position!==changed?.because&&pos.position!==changed?.now)add(detail,h('p',null,say(pos.position)));
        if(!row.claimIds.length&&!changed&&!pos)add(detail,note(row.status==='failed'?'This seat could not complete its review.':'No individual claim was recorded for this role.'));
        for(const i of row.claimIds.slice(0,3)){
          const c=run.claims[i];if(changed&&[changed.because,changed.now].includes(c.text))continue;const known=records(run.records).filter(r=>list(c.cites).includes('record:'+r.id));
          const reply=Number.isInteger(c.to)&&c.to>=0&&c.to<i?run.claims[c.to]?.agent:null;
          add(detail,el('div','excerpt',reply?kicker(`Reply to ${label(reply,labels)}`):null,h('p',null,written(c)),
            known.length?note(known.map(r=>text(r.title)||'Record').join(' · ')):null,
            c.quote_check==='found'&&known.length&&text(c.quote)?h('blockquote',null,c.quote):null));
        }
        add(detail,button('Trace evidence','link',()=>choose('challenge')));
      }
    }
    if(frame.links.length)add(detail,note(`${count(frame.links.length,'direct reply')} recorded. A reply is not proof of agreement.`));
    if(restore){const b=[...body.querySelectorAll('[data-rr-focus]')].find(n=>n.getAttribute('data-rr-focus')===restore);b?.focus?.({preventScroll:true});}
  }
  function update(next){
    if(dead)return;
    if(!next||String(next.id)!==runId||next.status==='discarded'){dispose();return;}
    const last=run?.status,seq=index===null?null:history(run)[index]?.seq;
    run=next;
    if(mode==='room'){
      if(seq!=null){const at=history(run).findIndex(e=>e.seq===seq);if(at<0){stop();index=null;}else index=at;}
      paint();
    }else if(mode==='brief'||mode==='matrix')draw();
    else if(last==='running'||last!==next.status){teardown();draw();}
  }
  if(initial.status==='discarded')dispose();else draw();
  return {root,update,dispose};
}