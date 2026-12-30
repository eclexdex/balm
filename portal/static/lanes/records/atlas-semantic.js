/* Search is an explicit action. Never dispatch while typing or on Atlas mount. */
import {h} from '../../kit/balm.js';

export function assemble(rows,hits){
  const current=new Map(rows.map(row=>[row.id,row])),seen=new Set(),items=[];
  for(const hit of hits||[]){
    if(!current.has(hit?.id)||seen.has(hit.id))continue;
    seen.add(hit.id);items.push({row:current.get(hit.id),source:hit.source,passage:hit.passage,section:hit.section});
  }
  return items;
}
export function segments(text,query){
  const terms=[...new Set((query||'').toLowerCase().match(/[^\W_]{2,}/g)||[])];
  if(!terms.length||!text)return [{t:String(text||''),m:false}];
  const re=new RegExp('(?:'+terms.map(x=>x.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|')+')','gi');
  const out=[];let last=0,g,guard=0;
  while((g=re.exec(String(text)))&&guard++<400){
    if(g.index>last)out.push({t:String(text).slice(last,g.index),m:false});
    out.push({t:g[0],m:true});last=re.lastIndex;
  }
  if(last<String(text).length)out.push({t:String(text).slice(last),m:false});
  return out;
}
export function explanation(mode){
  return ({reranked:'Local semantic search + rerank',cosine:'Vector order only · reranker unavailable',
    keyword:'Keyword fallback · model unavailable',unindexed:'No indexed items to compare',
    unavailable:'Index unavailable · the batch was not saved'})[mode]||'Index status';
}
export function relatedLinks(rows,seed,hits,mode){
  if(!rows.some(r=>r.id===seed)||!['reranked','cosine'].includes(mode))return [];
  return assemble(rows,hits).filter(({row})=>row.id!==seed).slice(0,3).map(({row})=>({
    from:seed,to:row.id,type:'suggested',why:explanation(mode)+' · similar text, not evidence.'}));
}

export function openMeaning(host,{rows,seed,rev,request,choose,map,cleared,onDenied}){
  const ids=rows.map(r=>r.id);
  const el=(tag,cls,...children)=>h(tag,{class:`as-${cls}`},...children);
  const action=(caption,fn,cls='ax-btn')=>{
    const node=h('button',{type:'button',class:cls},caption);
    node.addEventListener('click',fn);return node;
  };
  const input=h('input',{class:'ax-field',type:'search',placeholder:'Describe what you want to find…',maxlength:320,autocomplete:'off',spellcheck:'false','aria-label':'Meaning query'});
  const coverage=el('p','coverage','Checking your index…');
  const indicator=h('p',{role:'status',class:'as-status'});
  const results=el('div','hits');
  const message=el('p','detail','Search the current view only. The private models process titles, dates, categories, tags, collections and bounded excerpts of notes and stored text. Vectors are encrypted for this account. No image pixels or original files are sent.');
  let busy=false,have=0,needed=0,cancel=false,epoch=0;
  const live=()=>host.isConnected;
  const build=action('Index these items',()=>run('index'));
  const submit=action(seed?'Find similar':'Find matches',()=>run(seed?'related':'search'),'ax-primary');
  const stop=action('Stop after batch',()=>{cancel=true;stop.disabled=true;});
  const clear=action('Clear account index',()=>{
    if(busy)return;
    results.replaceChildren(el('p','detail','Remove every search vector in this account? Notes, files and personal links stay intact.'),
      action('Remove all vectors',()=>run('clear'),'ax-primary'),action('Cancel',()=>results.replaceChildren()));
  },'ax-sub');
  function controls(){
    input.disabled=busy;submit.disabled=busy||!have||(!seed&&!input.value.trim());
    build.disabled=busy||!needed;clear.disabled=busy;
    build.hidden=needed===0;build.textContent=have?'Update index':'Index these items';
    stop.hidden=true;host.setAttribute('aria-busy',String(busy));
  }
  function progress(data){
    have=data.indexed;needed=data.pending;
    coverage.textContent=`${have} of ${data.total} items indexed here. ${needed} pending.`+
      (data.partial?` ${data.partial} still indexing passages.`:'')+
      (data.incomplete?` ${data.incomplete} items whose stored text is not fully readable yet.`:'')+
      (data.limited?' Library list capped.':'');
  }
  function present(data){
    indicator.textContent=explanation(data.mode);
    const entries=assemble(rows,data.hits);
    if(!entries.length){results.append(el('p','detail',data.mode==='unindexed'?'Update the index or check your filters.':'No matching items. Try another phrase.'));return;}
    const note=el('p','detail','Ranked candidates only. Similarity is not confirmation. Open a source to check.');
    results.append(note);
    const links=seed?relatedLinks(rows,seed.id,data.hits,data.mode):[];
    if(links.length)results.append(action(`Show ${links.length} on graph`,()=>{if(live())map(links,seed.id);}));
    entries.forEach(({row,source,passage,section},i)=>{
      const type=({note:'Note',document:'Stored text',metadata:'Details'})[source]||'Details';
      const line=el('span','line',h('strong',null,row.title),h('small',null,[row.category,row.date||'Undated',type,
        passage?`Passage ${passage}`:'',section||''].filter(Boolean).join(' · ')));
      const entry=el('div','hit');
      entry.append(action([el('b','rank',String(i+1)),line,el('span','jump','↗')],()=>{if(live())choose(row.id);},'as-hit'));
      if(passage){
        const holder=el('div','passage');
        const expand=action('Show passage text',async()=>{
          if(busy||!live())return;
          expand.disabled=true;holder.replaceChildren(el('p','detail','Loading passage…'));
          try{
            const data=await request({op:'evidence',id:row.id,passage,rev});
            if(!live())return;
            const box=el('blockquote','detail');
            segments(data.text||'',seed?'':input.value.trim()).forEach(s=>box.append(s.m?h('mark',null,s.t):s.t));
            holder.replaceChildren(box,action('Open source',()=>{if(live())choose(row.id);},'ax-sub'));
          }catch(e){if(live())holder.replaceChildren(el('p','detail','The passage text is unavailable here. Open the source to read it.'));}
          finally{if(live())expand.disabled=false;}
        },'ax-sub');
        entry.append(expand,holder);
      }
      results.append(entry);
    });
    indicator.textContent+=` · ${entries.length} ${entries.length===1?'result':'results'}`;
    if(results.scrollHeight>results.clientHeight+1)indicator.textContent+=' · Scroll for more';
  }
  async function run(op){
    if(busy||!live())return;
    const q=input.value.trim();if(op==='search'&&!q)return;
    const ticket=++epoch;busy=true;cancel=false;controls();results.replaceChildren();
    indicator.textContent=({status:'',index:'Building and verifying vectors…',clear:'Clearing…',related:'Finding related items…',search:'Searching by meaning…'})[op];
    stop.hidden=op!=='index';stop.disabled=false;
    try{
      let n=0,last=needed;
      do{
        if(!live()||cancel||ticket!==epoch)return;
        const body={op,ids,rev};if(op==='search')body.q=q;if(op==='related')body.seed=seed.id;
        const data=await request(body);
        if(!live()||ticket!==epoch)return;
        if(op==='clear'){cleared();return;}
        progress(data);
        if(op==='search'||op==='related'){present(data);return;}
        if(op!=='index')return;
        if(data.mode==='unavailable'){indicator.textContent=explanation(data.mode)+'. Keyword search is still available.';return;}
        if(needed>=last&&needed>0)break;
        last=needed;n++;
      }while(needed&&n<4&&!cancel);
      indicator.textContent=needed?'Paused. Update again to process the next batch.':'Index ready.';
    }catch(e){
      if(!live()||ticket!==epoch)return;
      results.replaceChildren();
      if(e.code==='consent_required'||e.code==='atlas_changed'||e.status===404){
        onDenied();have=needed=0;coverage.textContent='Results withheld.';
        indicator.textContent=e.code==='consent_required'?'Storage and AI permissions are needed. Check Account → Consents.':'Your library changed. Reload Atlas.';
      }else indicator.textContent=e.status===429?'Another search is running. Try again shortly.':'Search unavailable. Use the regular keyword search or try again.';
    }finally{busy=false;if(live())controls();}
  }
  input.addEventListener('input',()=>{results.replaceChildren();indicator.textContent='';controls();});
  input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!submit.disabled){e.preventDefault();submit.click();}});
  host.append(el('div','head',el('b','caption','Private · local inference'),coverage),
    seed?el('p','seed',seed.title):input,el('div','controls',submit,build,stop),indicator,results,
    h('details',{class:'as-info'},h('summary',null,'What is indexed?'),message,el('p','detail','Every readable stored passage is indexed, in bounded resumable batches: long items continue across updates and passages already indexed are never re-sent. Items whose stored text is not fully readable yet are counted separately from indexing progress. “Show passage text” returns the actual stored words with your words marked; opening the source keeps the original action. A related search uses the selected item’s first indexed passage. Your search phrase is not added to Ask history.'),clear));
  controls();run('status').then(()=>{if(live()&&!seed)input.focus();});
}