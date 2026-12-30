/* Atlas: one account's private organizer. Only projections share a visual vocabulary. */
import {h,aiDraft} from '../../kit/balm.js';
import {categories,relations,buildEdges,tracePairs,toPins,viewRows} from './atlas-model.js';
import {folders} from './atlas-vault.js';
import {suggest} from './atlas-insight.js';
import {openMeaning} from './atlas-semantic.js';
import {graph} from './atlas-graph.js';
import {sky} from './atlas-sky.js';
import {historyView} from './atlas-time.js';
import {board} from './atlas-canvas.js';
const BASE='/api/records/atlas';
const el=(tag,cls,...kids)=>h(tag,{class:'ax-'+cls},...kids);
const p=txt=>el('p','hint',txt);
const cap=txt=>el('span','cap',txt);
function button(label,fn,cls='btn',attrs={}){
  const b=h('button',{type:'button',class:'ax-'+cls,...attrs},label);
  b.addEventListener('click',fn);return b;
}
const bind=(input,fn)=>{input.addEventListener('change',fn);return input;};
function input(name,v='',attrs={}){const i=h('input',{'aria-label':name,autocomplete:'off',class:'ax-field',...attrs});i.value=v;return i;}
function select(name,values,v){const i=h('select',{class:'ax-field','aria-label':name},values.map(x=>h('option',{value:x},x)));i.value=v;return i;}
const field=(name,node)=>el('label','label',name,node);
const words=s=>s.split(',').map(x=>x.trim()).filter(Boolean);
const msg=e=>e?.code==='atlas_changed'?'Something changed. Copy any edits, then reload Atlas.':e?.code==='consent_required'?'Permission is off. Review Account → Consents.':e?.status===404?'That item is no longer available. Refresh Atlas.':e?.status===400?'Check the fields, file type and size. No changes saved.':'Could not complete that action. Reload to check the latest version.';
const stamp=r=>r.date||'Undated';
const modes=['List','Cards','Graph','3D','River','Calendar','Chord','Canvas'];
const slug=x=>x.toLowerCase();
const pressed=on=>({'aria-pressed':String(on)});
const href=(label,url)=>h('a',{class:'ax-btn',href:url,'data-nav':'1'},label);
function article(note){
  return el('div','prose',note.split(/\r?\n/).map(line=>{
    const head=/^#{1,6}\s+/.test(line),bullet=/^[-*] /.test(line);
    return h(head?'strong':'p',null,(bullet?'• ':'')+line.replace(/^(?:#{1,6}\s+|[-*] )/,''));
  }));
}
function emblem(){return h('svg',{width:42,height:42,viewBox:'0 0 50 50',stroke:'currentColor',fill:'none','stroke-width':1.6,'aria-hidden':'true'},h('circle',{cx:25,cy:25,r:21}),h('path',{d:'M6 25H44 M25 4C7 18 7 32 25 46C43 32 43 18 25 4ZM12 11Q25 22 38 11M12 39Q25 28 38 39'}),h('circle',{cx:35,cy:16,r:4,fill:'currentColor'}));}

export function mountAtlas(target,ctx){
  const ctl=new AbortController(), root=el('section','root'),status=h('div',{class:'ax-status',role:'status'}),main=el('div','stage');
  const demo=!!ctx.demo;
  let meaning=[],semanticTask=null;
  let data={rows:[],saved:[],rev:'0'}, id=null, mode=demo?'3D':'List', query='',from='',to='',active=true,lock=false,
      echo=[],echoInfo='',suggestions=false, sheet=null, limit=50, tabs=[], pinned=[], stack=[],library=false,revise=0;
  const api=(path=BASE,body)=>ctx.api(path,{signal:ctl.signal,...(body?{method:'POST',body}:{})});
  const current=()=>data.rows.find(r=>r.id===id);
  const rows=()=>viewRows(data.rows,query,from,to);
  const menu=el('div','actions');
  const header=el('header','mast',el('div','brand',emblem(),el('div','brandtext',cap(demo?'SYNTHETIC · IN MEMORY':'PRIVATE LIBRARY'),h('h1',null,'Atlas'))),menu);
  const search=input('Search Atlas','',{type:'search',placeholder:'Search titles, notes, tags or collections…',maxlength:128});
  const dateA=input('From date','',{type:'date'}),dateB=input('Through date','',{type:'date'});
  const bar=el('div','toolbar',search,button('Filters',filters),button('Save search',saveSearch),button('⌘ K',commands,'btn',{'aria-label':'Commands'}));
  const nav=h('nav',{class:'ax-modes','aria-label':'Atlas views'});
  const notice=el('div','notice');
  root.append(header,bar,nav,status,notice,main);target.replaceChildren(h('div',{class:'lane-records'},root));
  function say(t){status.textContent=t;}
  function close(){semanticTask?.abort();semanticTask=null;if(sheet){sheet.close();sheet.remove();sheet=null;}}
  function modal(title){
    close();const d=h('dialog',{class:'ax-dialog','aria-labelledby':'atlas-dialog-title'});
    const inside=el('div','inner'),error=h('p',{class:'ax-error',role:'alert'});
    d.append(el('div','dialoghead',h('h2',{id:'atlas-dialog-title'},title),button('Close',close)),error,inside);
    d.addEventListener('cancel',e=>{e.preventDefault();close();});root.appendChild(d);sheet=d;d.showModal();return inside;
  }
  function trouble(e){if(!active)return;const err=sheet?.querySelector('.ax-error');if(err)err.textContent=msg(e);else say(msg(e));}
  function resetFilter(){meaning=[];stack=[];query=from=to='';search.value='';dateA.value=dateB.value='';limit=50;}
  function go(q){resetFilter();search.value=query=q;mode='List';library=false;close();render();}
  function pick(next){if(!active||lock)return;id=next;render();const inspector=main.querySelector('.ax-inspector');if(inspector&&root.clientWidth<850){inspector.focus({preventScroll:true});inspector.scrollIntoView({block:'start'});}}
  function switchMode(m){mode=m;library=false;limit=50;render();}
  function editStatus(){root.setAttribute('aria-busy',String(lock));}
  async function refresh(focus){
    const epoch=++revise;const loaded=await api();if(!active||revise!==epoch)return;
    data=loaded;meaning=[];echo=[];echoInfo='';const available=new Set(data.rows.map(r=>r.id));
    tabs=tabs.filter(k=>available.has(k));pinned=pinned.filter(k=>available.has(k));
    if(focus){resetFilter();id=focus;}else if(!available.has(id))id=null;
    if(!id&&demo)id=data.rows.find(r=>r.title.startsWith('Ankle MRI'))?.id;
    render();
  }
  async function mutation(body,action=null){
    if(!active||lock)return;lock=true;editStatus();say('Saving…');
    try{
      const result=await (action?action():api(BASE,{...body,rev:data.rev}));if(!active)return;
      close();const created=['new','import'].includes(body.op);if(created)mode='List';
      if(body.op==='remove')id=null;
      await refresh(created?result.id:null);
      if(active)say(demo?'Changed in this preview only.':'Saved to your Atlas.');
    }catch(e){if(active){say('');trouble(e);}}
    finally{lock=false;if(active)editStatus();}
  }
  const save=(key,patch)=>mutation({op:'save',id:key,patch});
  function editor(item){
    const body=modal(item?'Edit details':'New note');const title=input('Title',item?.title||'',{required:true,maxlength:220});
    const category=select('Category',categories,item?.category||'Notes');
    const tags=input('Tags',(item?.tags||[]).join(', '),{placeholder:'ankle, review, lab/blood'});
    const collections=input('Collections',(item?.collections||[]).join(', '),{placeholder:'Orthopedics/Ankle, Questions'});
    const date=input('Record date',item?.date||'',{type:'date'});
    const note=h('textarea',{class:'ax-field','aria-label':'Markdown note',rows:7,maxlength:8000,spellcheck:'false',placeholder:'Write a note. Link another item with [[Exact title]].'});note.value=item?.note||'';
    const review=input('Needs review','',{type:'checkbox'});review.checked=!!item?.review;
    const form=el('form','form',field('Title',title),el('div','duo',field('Category',category),field('Record date',date)),
      field('Collections · commas separate, / nests',collections),field('Tags · comma separated',tags),field('Markdown note · [[Exact title]] links',note),
      el('label','check',review,'Needs review'),p('Personal annotations never alter the source file.'),h('button',{type:'submit',class:'ax-primary'},'Save changes'));
    form.addEventListener('submit',e=>{e.preventDefault();const patch={title:title.value.trim(),category:category.value,date:date.value,tags:words(tags.value),collections:words(collections.value),note:note.value,review:review.checked};if(item)save(item.id,patch);else mutation({op:'new',patch});});
    body.appendChild(form);title.focus();
  }
  function linksFrom(key,other='',type='related'){
    const item=data.rows.find(r=>r.id===key);if(!item)return;
    const body=modal('Link two items');const choices=data.rows.filter(r=>r.id!==key);
    if(!choices.length){body.append(p('Add another document or note first.'));return;}
    const dest=h('select',{class:'ax-field','aria-label':'Link target'},choices.map((r,i)=>h('option',{value:r.id},`${i+1}. ${r.title} · ${stamp(r)}`)));
    if(other)dest.value=other;const rel=select('Relationship',relations,relations.includes(type)?type:'related');
    const why=input('Reason','',{maxlength:320,placeholder:'What connects these items?'});
    body.append(h('b',null,item.title),field('To',dest),field('Your relationship label',rel),field('Reason',why),p('A personal link is not a verified clinical conclusion.'),
      button('Save link',()=>save(key,{links:[...item.links.filter(l=>l.to!==dest.value||l.type!==rel.value),{to:dest.value,type:rel.value,why:why.value}]}),'primary'));
  }
  function filters(){
    const body=modal('Filter the library');dateA.value=from;dateB.value=to;
    body.append(el('div','duo',field('From date',dateA),field('Through date',dateB)),p('Uses the record date, not the upload date. Undated records are excluded by date filters.'),
      button('Apply dates',()=>{meaning=[];from=dateA.value;to=dateB.value;close();render();},'primary'),button('Clear filters',()=>go('')),
      h('h3',null,'Search examples'),...['in:Orthopedics','tag:ankle','lab reports since 2025','documents needing review','type:Imaging -is:favorite'].map(q=>button(q,()=>go(q))));
  }
  function saveSearch(){const q=query.trim();if(!q||from||to){say('Enter a search to save. Use before: or after: in the search instead of date controls.');return;}
    mutation({op:'searches',saved:[...new Set([...data.saved,q])]});}
  function commands(){
    const body=modal('Go to…'),term=input('Filter commands','',{placeholder:'Find a view, action or document'}),choices=el('div','commands');
    const options=[...modes.map(m=>[m,()=>switchMode(m)]),['New note',()=>editor()],['Search',()=>search.focus()],['Show favorites',()=>go('is:favorite')],['Reload',reload],...data.rows.map(r=>[r.title,()=>{resetFilter();pick(r.id);}])];
    function draw(){choices.replaceChildren(...options.filter(([label])=>label.toLowerCase().includes(term.value.toLowerCase())).slice(0,30).map(([label,fn])=>button(label,()=>{close();fn();})));}
    term.addEventListener('input',draw);term.addEventListener('keydown',e=>{if(e.key==='Enter')choices.querySelector('button')?.click();});body.append(term,choices);draw();term.focus();
  }
  function reload(){if(lock||!active)return;say('Refreshing…');refresh().then(()=>{if(active)say('');}).catch(trouble);}
  function shortcut(e){if(active&&(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!sheet){e.preventDefault();commands();}}
  document.addEventListener?.('keydown',shortcut);
  search.addEventListener('input',()=>{meaning=[];query=search.value;limit=50;render();});
  function addTab(key){tabs=tabs.includes(key)?tabs.filter(t=>t!==key):[...tabs,key];render();}
  function compare(item){
    const partner=pinned[0];if(!partner||partner===item.id){pinned=partner?[]:[item.id];say(partner?'Comparison cleared.':'Choose another item, then Compare.');render();return;}
    const first=data.rows.find(r=>r.id===partner);if(!first)return;
    const body=modal('Compare side by side');sheet.classList.add('ax-wide');const pair=el('div','duo');body.append(pair);
    for(const rec of [first,item]){
      const source=el('div','prose');pair.append(el('article','comparison',cap(rec.category+' · '+stamp(rec)),h('h3',null,rec.title),article(rec.note),source));
      if(rec.source&&!demo){source.textContent='Reading stored text…';api('/api/records/documents/'+encodeURIComponent(rec.id)+'/text').then(v=>{if(active&&source.isConnected)source.textContent=v.text||'No stored text. Open the original in Records.';}).catch(()=>{if(active&&source.isConnected)source.textContent='Text unavailable.';});}
    }
    body.append(button('End comparison',()=>{pinned=[];close();render();}));
  }
  function pin(item){const n=toPins(data.rows).length;if(!item.pos&&n>=24){say('This canvas holds 24 cards. Unpin a card first.');return;}
    save(item.id,{pos:item.pos?null:[140+(n%4)*240,110+Math.floor(n/4)*152]});}
  function classify(item){
    const body=modal('Suggest a category');body.append(p('Uses the configured BALM AI with this title and up to 3,500 characters of stored text or note. No automatic change.'));
    const buttonAI=button('Ask local AI',async()=>{if(!active||!body.isConnected)return;buttonAI.disabled=true;
      try{const v=await api(BASE+'/suggest',{id:item.id,rev:data.rev});if(!active||!body.isConnected)return;
        if(!v.ai_draft||!categories.includes(v.category)){body.append(p('No clear suggestion. Choose a category manually.'));return;}
        body.append(aiDraft(h('b',null,v.category),{model:v.model,sources:[item.title]}),button('Accept category',()=>save(item.id,{category:v.category}),'primary'));
      }catch(e){if(active&&body.isConnected)trouble(e);}},'primary');body.append(buttonAI);
  }
  function meaningPanel(seed=null){
    if(!active||lock||!data.rev||data.rev==='0')return;
    const body=modal(seed?'Similar items':'Search by meaning');
    const scope=rows(),snapshot=data.rev;
    meaning=[];render();
    if(!scope.length){body.append(p('No items in the current view. Clear or change the filters first.'),button('Show all items',()=>go('')));return;}
    const task=semanticTask=new AbortController();
    const valid=()=>active&&body.isConnected&&!task.signal.aborted&&data.rev===snapshot;
    openMeaning(body,{rows:scope,seed,rev:snapshot,
      request:async payload=>{
        if(!valid())throw Error('View expired');
        const answer=await ctx.api(BASE+'/semantic',{method:'POST',body:payload,signal:task.signal});
        if(!valid())throw Error('View expired');
        return answer;
      },
      choose:key=>{if(!valid())return;close();mode='List';pick(key);},
      map:(links,key)=>{if(!valid())return;close();meaning=links;id=key;switchMode('Graph');},
      cleared:()=>{if(!valid())return;close();meaning=[];reload();},
      onDenied:()=>{if(valid()){meaning=[];render();}}
    });
  }
  function trace(){const body=modal('Trace repeated wording'),term=input('Trace term','',{maxlength:64,placeholder:'A short term such as ankle'});
    const run=button('Trace wording',async()=>{if(!active||!body.isConnected)return;run.disabled=true;
      try{const result=await api('/api/ask/context',{term:term.value.trim()});if(!active||!body.isConnected)return;
        if(result.emergency?.level==='now'){body.replaceChildren(h('p',{role:'alert'},result.emergency.headline||'If this is an emergency, call 911 now.'));return;}
        echo=tracePairs(data.rows,result);echoInfo=`${echo.length} matching document links${result.limited?' · partial search':''}. Wording is not proof of independent confirmation.`;
        if(echo.length)id=echo[0].from;close();resetFilter();switchMode('Graph');
      }catch(e){if(active&&body.isConnected){trouble(e);run.disabled=false;}}},'primary');
    body.append(p('Uses Threads and Echo on readable records. No model call. Only matched source documents become temporary links.'),term,run);term.focus();}
  function transfer(){
    const body=modal('Markdown & portability');const chosen=rows();
    body.append(h('h3',null,'Export notes'),p('Includes the selected titles, tags, personal notes, collections, canvas positions and explicit links between included items. No original files. The ZIP is not encrypted. Notes may contain private text, links or embedded Markdown. Only open trusted files in other apps.'));
    const selection=el('div','choices');const checks=chosen.slice(0,100).map(r=>{
      const c=input('Export '+r.title,'',{type:'checkbox'});c.checked=r.id===id;selection.append(el('label','check',c,r.title));return c;});
    const output=button('Download Markdown ZIP',async()=>{
      const ids=chosen.slice(0,100).filter((r,i)=>checks[i].checked).map(r=>r.id);if(!ids.length){body.querySelector('.ax-msg').textContent='Select at least one item.';return;}
      output.disabled=true;
      try{const result=await api(BASE+'/export',{rev:data.rev,ids});if(!active||!body.isConnected)return;
        const blob=new Blob([Uint8Array.from(atob(result.data),c=>c.charCodeAt(0))],{type:'application/zip'}),url=URL.createObjectURL(blob);
        const a=h('a',{href:url,download:'BALM-Atlas.zip'},'Download');a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
        body.querySelector('.ax-msg').textContent='Download requested.';
      }catch(e){if(body.isConnected)trouble(e);}finally{output.disabled=false;}},'primary');
    body.append(p(`Showing ${checks.length} of ${chosen.length} filtered items. Filter first for a different selection.`),selection,el('div','actions',button('Select shown',()=>checks.forEach(x=>x.checked=true)),output),el('div','msg'));
    const file=input('Import Markdown or Atlas ZIP','',{type:'file',accept:'.md,.zip'}),plan=el('div','importplan');
    const read=(f,confirm,rev)=>ctx.upload(BASE+'/import',[f,new File([JSON.stringify({rev,confirm})],'request.json',{type:'application/json'})],{signal:ctl.signal});
    let epoch=0;
    file.addEventListener('change',async()=>{
      const f=file.files[0],ticket=++epoch,rev=data.rev;plan.replaceChildren();if(!f)return;
      if(f.size>4194304){plan.append(p('Use a file under 4 MiB.'));return;}
      try{const result=await read(f,'',rev);if(!active||!body.isConnected||epoch!==ticket)return;
        plan.append(cap('Review before import'),el('div','choices',result.titles.map(x=>h('p',null,x))),button('Import as new notes',()=>mutation({op:'import'},()=>read(f,result.token,rev)),'primary'));
      }catch(e){if(body.isConnected&&ticket===epoch)trouble(e);}
    });
    body.append(h('h3',null,'Import'),p('Select one UTF-8 .md file or an intact Atlas ZIP. Review first. Adds new notes, never overwrites files. Written [[title]] references may resolve to other notes in this account.'),file,plan);
  }
  function inspect(row,edges){
    const pane=h('aside',{class:'ax-inspector',tabindex:-1,'aria-label':'Properties and connections'});
    if(!row){pane.append(cap('Inspector'),p('Select a record to read its note, trace links, or pin it.'));return pane;}
    const flags=el('div','actions',button(row.favorite?'★ Favorite':'☆ Favorite',()=>save(row.id,{favorite:!row.favorite}),'btn',pressed(row.favorite)),
      button(tabs.includes(row.id)?'Unpin tab':'Pin tab',()=>addTab(row.id)),button('Edit details',()=>editor(row),'primary'));
    pane.append(cap(row.source?'Source document':'Personal note'),h('h2',null,row.title),p(`${stamp(row)} · ${row.category} · ${row.categoryOrigin}`),flags);
    if(row.source&&!demo)pane.append(href('Open original in Records ↗','/app/records#open=document:'+encodeURIComponent(row.id)));
    if(row.sourceLinks?.length&&!demo){for(const l of row.sourceLinks){const type={labs:'report',visit:'visit',imaging:'study'}[l.card];if(type&&/^[a-z0-9_-]+$/i.test(l.id))pane.append(href('Linked '+l.card+' ↗',`/app/${l.card}#open=${type}:${l.id}`));}}
    if(row.review)pane.append(el('div','review','Needs review'));
    if(row.tags.length||row.collections.length)pane.append(el('div','chips',row.collections.map(x=>button(x,()=>go('in:"'+x+'"'),'chip')),row.tags.map(x=>button('#'+x,()=>go('tag:"'+x+'"'),'chip'))));
    if(row.note)pane.append(article(row.note));
    const recommended=suggest(row);
    if(recommended&&row.category!==recommended.category)pane.append(el('div','recommend',cap('Filing suggestion'),h('b',null,recommended.category),p(recommended.why),button('Use suggestion',()=>save(row.id,{category:recommended.category}))));
    const acts=el('div','actions',button(row.pos?'Unpin from canvas':'Pin to canvas',()=>pin(row)),button(pinned[0]===row.id?'Cancel comparison':pinned.length?'Compare now':'Compare',()=>compare(row)),button('Link item',()=>linksFrom(row.id)));
    if(!demo)acts.append(button('Similar items',()=>meaningPanel(row)),button('AI category',()=>classify(row)));
    pane.append(acts);
    const byId=new Map(data.rows.map(d=>[d.id,d]));
    const related=edges.filter(e=>e.from===row.id||e.to===row.id);
    pane.append(cap('Links & backlinks · '+related.length));
    if(!related.length)pane.append(p('No connections yet. Link an item or use [[Exact title]] in a note.'));
    for(const e of related){
      const incoming=e.to===row.id,targetId=incoming?e.from:e.to,to=byId.get(targetId);if(!to)continue;
      const panel=el('div','edge',button(`${incoming?'←':'→'} ${to.title}`,()=>{if(!rows().some(x=>x.id===to.id))resetFilter();pick(to.id);},'jump'),p(`${e.type} · ${e.why||'Personal link'}`));
      if(!incoming&&relations.includes(e.type))panel.append(button('Unlink',()=>save(row.id,{links:row.links.filter(l=>l.to!==e.to||l.type!==e.type)}),'sub'));
      if(e.type==='suggested')panel.append(button('Review link',()=>linksFrom(row.id,to.id),'sub'));
      pane.append(panel);
    }
    if(!row.source)pane.append(button('Delete note',()=>{const body=modal('Delete this note?');body.append(p('Permanently removes this note and its explicit links. Original files remain.'),button('Delete permanently',()=>mutation({op:'remove',id:row.id}),'primary'));},'sub'));
    return pane;
  }
  function drawer(){
    const side=el('aside','side');const item=(label,q,n)=>button([h('span',null,label),n==null?null:h('small',null,''+n)],()=>go(q),'shelf',pressed(query===q));
    side.append(cap('Workspace'),item('All items','',data.rows.length),item('Inbox','is:inbox',data.rows.filter(r=>!r.collections.length).length),item('Favorites','is:favorite',data.rows.filter(r=>r.favorite).length),item('Needs review','is:review',data.rows.filter(r=>r.review).length),button('Recently added',()=>{go('');stack=['recent'];render();},'shelf'));
    if(data.saved.length){side.append(cap('Saved searches'));for(const text of data.saved)side.append(el('div','saved',item(text,text),button('×',()=>mutation({op:'searches',saved:data.saved.filter(q=>q!==text)}),'cross',{'aria-label':'Forget '+text})));}
    const paths=folders(data.rows);side.append(cap('Collections'));
    const group=el('div','shelves');for(const f of paths){const parts=f.path.split('/');group.append(item((parts.length>1?'↳ '.repeat(parts.length-1):'')+parts.at(-1),'in:"'+f.path+'"',f.count));}
    side.append(paths.length?group:p('Add a collection in Edit details.'));
    side.append(cap('Categories'));for(const c of categories){const n=data.rows.filter(x=>x.category===c).length;if(n)side.append(item(c,'type:'+c,n));}
    const tags=[...new Set(data.rows.flatMap(x=>x.tags))].sort();if(tags.length)side.append(cap('Tags'),el('div','chips',tags.slice(0,50).map(v=>button('#'+v,()=>go('tag:"'+v+'"'),'chip'))));return side;
  }
  function list(visible){
    const cards=mode==='Cards';const items=el('div',cards?'cards':'rows');
    const sorted=stack.length?[...visible].sort((a,b)=>b.received.localeCompare(a.received)):visible;
    for(const r of sorted.slice(0,limit)){
      const line=button([el('span','sign',r.favorite?'★':r.source?'▤':'✎'),el('span','caption',h('b',null,r.title),h('small',null,r.category+(r.review?' · Review':''))),h('time',null,stack.length?r.received:stamp(r))],()=>pick(r.id),'record',{...pressed(r.id===id),'data-kind':r.category});
      if(cards)line.append(p(r.note.slice(0,115)||r.kind.toUpperCase()));items.append(line);
    }
    if(sorted.length>limit)items.append(button('Show more',()=>{limit+=50;render();}));return items;
  }
  function render(){
    if(!active)return;
    const visible=rows(),ids=new Set(visible.map(x=>x.id));if(!ids.has(id))id=visible[0]?.id||null;
    if(mode==='Canvas'&&!current()?.pos)id=toPins(visible)[0]?.id||id;
    const edges=buildEdges(data.rows,[...echo,...meaning],suggestions),shown=edges.filter(e=>ids.has(e.from)&&ids.has(e.to));
    const mainPane=el('section','central');
    nav.replaceChildren(...modes.map(m=>button(m,()=>switchMode(m),'mode',pressed(mode===m))));
    notice.replaceChildren();
    if(tabs.length){const bar=el('div','pintabs');for(const key of tabs){const r=data.rows.find(d=>d.id===key);if(r)bar.append(button(r.title,()=>{resetFilter();if(mode==='Canvas'&&!r.pos)mode='List';pick(key);},'chip',pressed(key===id)));}notice.append(bar);}
    if(data.limited)notice.append(p('Partial view: the Records listing is capped. Some documents and links may be absent.'));
    if(echoInfo)notice.append(p(echoInfo));
    if(meaning.length)notice.append(el('div','meaning',h('div',{class:'as-map'},'Temporary text similarities · not evidence',button('Clear matches',()=>{meaning=[];render();},'sub'))));
    const top=el('div','strip',button(library?'Hide library':'Browse library',()=>{library=!library;render();},'browse'),
      cap(`${visible.length} of ${data.rows.length} items · ${shown.length} links`),button(suggestions?'Hide suggestions':'Suggest links',()=>{suggestions=!suggestions;render();},'sub',pressed(suggestions)));
    if(query||from||to||stack.length)top.append(button('Clear filters',()=>go(''),'sub'));
    mainPane.append(top);
    if(stack.length)mainPane.append(p('Recently added · showing date received'));
    if(from||to)mainPane.append(p('Record dates: '+(from||'any')+' – '+(to||'any')));
    if(!visible.length)mainPane.append(el('div','empty',h('h2',null,data.rows.length?'No matches':'Start your library'),p(data.rows.length?'Try a different term, collection or date.':'Create your first note or add a file from Records.'),button(data.rows.length?'Show all items':'Create a note',()=>data.rows.length?go(''):editor(),'primary')));
    else if(mode==='Graph')mainPane.append(graph(visible,shown,id,pick));
    else if(mode==='3D')mainPane.append(sky(visible,shown,id,pick));
    else if(mode==='Canvas'){
      const pins=toPins(visible),pids=new Set(pins.map(x=>x.id));
      mainPane.append(p('Pin items in the inspector. Move a card to save its position. Links are shared with the graph.'),board(pins,shown.filter(e=>pids.has(e.from)&&pids.has(e.to)),id,pick,(key,pos)=>save(key,{pos:pos.map(Math.round)}),linksFrom));
    }else if(['River','Calendar','Chord'].includes(mode))mainPane.append(historyView(slug(mode),visible,shown,id,pick));
    else mainPane.append(list(visible));
    const side=drawer();side.setAttribute('data-open',String(library));main.setAttribute('data-view',slug(mode));main.replaceChildren(side,mainPane,inspect(current(),edges));
  }
  if(demo)menu.append(p('Demo · changes reset on reload'));
  else menu.append(href('Upload','/app/records#open=atlas-upload:files'),button('Search by meaning',()=>meaningPanel()),button('Echo',trace),button('Import / export',transfer));
  menu.append(button('+ Note',()=>editor(),'primary'));
  root.setAttribute('aria-label','BALM Atlas');say('Opening your library…');
  /* Deep link: "/app/records#open=atlas:<view>" from another card opens that
   * projection through the same handlers the buttons use. Echo and meaning
   * open their real control only; nothing is submitted, indexed or searched
   * until the visitor presses the button. Unknown ids land as before. */
  function applyDeepLink(){
    if(!active||ctx?.open?.type!=='atlas')return;
    const key=String(ctx.open.id??'').trim().toLowerCase();
    const wanted=modes.find(m=>slug(m)===key);
    if(wanted){switchMode(wanted);return;}
    if(key==='vault'){library=true;render();return;}
    if(key==='echo'){trace();return;}
    if(key==='meaning')meaningPanel();
  }
  const ready=refresh().then(()=>{if(active){say('');applyDeepLink();}}).catch(e=>{if(active){trouble(e);main.replaceChildren(button('Try again',reload));}});
  return {ready,close(){active=false;revise++;ctl.abort();document.removeEventListener?.('keydown',shortcut);close();data={rows:[],saved:[]};meaning=tabs=pinned=echo=[];root.replaceChildren();root.remove();}};
}