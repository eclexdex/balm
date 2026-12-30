/* Full BALM: stable patient destinations over the existing registered tools.
 * An entry is a way to open an existing surface. It allows no permission. */
const section=(id,label,primary,icon,kinds,lede)=>Object.freeze({id,label,icon,primary,kinds:Object.freeze(kinds.split(' ').filter(Boolean)),href:primary?'/app/'+primary:'/home',lede,title:label});
export const sections=Object.freeze([
  section('today','Today',null,'home','','What needs attention'),
  section('story','My Story','timeline','clock','timeline case insights','Your timeline, topics and trends'),
  section('records','Records','records','cards','records visit labs imaging meds genomics','Originals, reports and personal notes'),
  section('explore','Explore','ask','spark','ask swarm','Questions, evidence and health reviews'),
  section('care','Care','watch','user','watch interview careteam advocacy','Visits, follow-ups and people'),
  section('research','Research','library','search','library lit-team trials','Published work and trial search'),
]);
const account=section('account','Account & privacy','account','shield','account proof admin','Consent, access and verification');
const other=section('more','Other tools',null,'cards','','Additional tools on this server');
export const allGroups=Object.freeze([...sections,account,other]);
const byKind=new Map(allGroups.flatMap(g=>g.kinds.map(k=>[k,g.id])));
const summaries={library:'Search the medical literature',ask:'Ask a question about your records',timeline:'Browse events by date',case:'Organize a health question',insights:'See changes over time',records:'Manage entries and documents',visit:'Read and prepare visits',labs:'Review results and panels',meds:'Track doses and interactions',imaging:'Inspect studies and series',genomics:'Open genetic reports',swarm:'Assemble a new health review',watch:'Manage recurring reminders',interview:'Continue your health history',advocacy:'Request or correct records',careteam:'Manage people and permissions',trials:'Search and save studies',account:'Manage consent and access',proof:'Inspect verification and history'};
const words={timeline:'history chronology dates events',case:'cases topics questions',insights:'trends patterns graphs',records:'documents entries chart allergies vaccines fhir',visit:'appointments appointment visits visit notes',labs:'bloodwork results panels analytes',meds:'medications medicine prescriptions interactions taken',imaging:'viewer studies scans dicom series',genomics:'genetic reports dna rna',ask:'my records question answers history',swarm:'health reviews deliberation new review',careteam:'people access sharing allows',watch:'care watch recurring reminders schedule overdue',advocacy:'request correction records',interview:'health interview',library:'papers publications literature studies search library',trials:'clinical cancer trials saved',account:'account privacy consent consents permissions settings profile export security',proof:'verification proof integrity audit access history'};
const tool=(key,label,parent,target,hub,info,keywords='')=>Object.freeze({id:'tool-'+key,label,parent,href:'/app/'+parent+'#open='+target,hub,info,keywords:`${key} ${keywords} ${info}`,kind:'tool',kindLabel:'Tool'});
export const tools=Object.freeze([
  tool('atlas','Atlas','records','atlas:vault','records','Open your private workspace','vault notes files'),
  tool('upload','Add records','records','atlas-upload:files','records','Import a file or document','upload pdf fhir'),
  tool('lens','Lens','labs','lens:compare','records','Compare lab results','readings panels comparison'),
  tool('cortex','Cortex','ask','desk:cortex','explore','Find evidence in your records','ask cortex passages'),
  tool('threads','Threads','ask','desk:threads','explore','Trace a term across notes','wording'),
  tool('constellation','Constellation','ask','desk:constellation','explore','Map repeated wording','shared phrases'),
  tool('reconcile','Reconcile','ask','desk:reconcile','explore','Compare records','discrepancies'),
  tool('history','Review history','swarm','history:held','explore','Open existing health reviews','held review room replay 3d swarm results'),
  tool('rewind','Rewind','ask','desk:rewind','story','See your history at a date','time'),
  tool('guard','Guardian','ask','desk:guard','care','Track one-off follow-ups','referrals next steps followup'),
  tool('roundtable','Round Table','ask','desk:roundtable','care','Prepare for a visit','record voice roundtable'),
  tool('echo','Echo','records','atlas:echo','records','Look for shared passages','atlas wording'),
  tool('meaning','Atlas meaning','records','atlas:meaning','records','Explore related records','semantic index related meaning'),
  ...['List','Cards','Graph','3D','River','Calendar','Chord','Canvas'].map(label=>tool('atlas-'+label.toLowerCase(),'Atlas '+label,'records','atlas:'+label.toLowerCase(),'records','Open the '+label+' view','atlas '+label)),
]);
const byHref=new Map(tools.map(t=>[t.href,t]));
export function owner(path){
 const p=String(path||'').split('?')[0]; if(byHref.has(p))return byHref.get(p).hub;
 const lane=p.split('#')[0];return lane==='/home'?'today':lane==='/admin'?'account':lane.startsWith('/app/')?byKind.get(lane.slice(5))||'more':null;
}
export function groups(items){return allGroups.map(shelf=>({shelf,items:items.filter(i=>(byKind.get(i.kind)||'more')===shelf.id)})).filter(g=>g.items.length)}
export function directory({catalog,titles={},isAdmin=false}={}){
 const valid=Array.isArray(catalog);const kinds=new Set((valid?catalog:[]).filter(k=>typeof k==='string'&&/^[a-z][a-z0-9-]*$/.test(k)&&!['admin','lit-team'].includes(k)));
 const out=sections.filter(s=>!s.primary||kinds.has(s.primary)).map(s=>({...s,id:'section-'+s.id,hub:s.id,kind:'section',kindLabel:'Section',keywords:s.id==='today'?'home':s.label}));
 for(const k of kinds){const title=Object.hasOwn(titles,k)&&typeof titles[k]==='string'?titles[k].trim().slice(0,72):'';
  out.push({id:'lane-'+k,parent:k,kind:'lane',hub:byKind.get(k)||'more',kindLabel:'Card',info:Object.hasOwn(summaries,k)?summaries[k]:'Open workspace',label:title||k,href:'/app/'+k,keywords:k+' '+(Object.hasOwn(words,k)?words[k]:'')});}
 if(valid)out.push({id:'literature',label:'Literature team',kind:'utility',hub:'research',kindLabel:'Research',href:'/app/lit-team',keywords:'ask literature papers research team'});
 out.push(...tools.filter(t=>kinds.has(t.parent)));
 if(isAdmin)out.push({id:'admin',label:'Admin',kind:'utility',hub:'account',kindLabel:'Admin',href:'/admin',keywords:'server administration'});
 return out;
}
const norm=s=>String(s||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
export function findTools(entries,query,limit=12){
 const q=norm(query);const parts=q.split(' ');const rows=[];
 for(const e of entries){const label=norm(e.label),words=norm(e.keywords),both=(label+' '+words).split(' ');
  let rank=!q?0:label===q?0:label.startsWith(q)?1:label.includes(q)?2:words.includes(q)?3:parts.every(p=>both.some(w=>w.startsWith(p)))?4:9;
  if(rank!==9)rows.push([rank,e]);}
 return rows.sort((a,b)=>a[0]-b[0]).slice(0,limit).map(r=>r[1]);
}
// Keep URLs opaque. No title/date guessing, no event id substituted for a source ID.
export function bridge(input){
 const m=/^\/app\/(visit|labs|swarm|meds|imaging|case)\?focus=([^#&?]+)$/.exec(String(input));
 if(!m)return input;
 let id;try{id=decodeURIComponent(m[2]);}catch{return input;}
 if(!/^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,79}$/.test(id)||id.includes('..'))return input;
 const types={visit:'visit',labs:'report',swarm:'run',meds:'med',imaging:'study',case:'case'};
 return `/app/${m[1]}#open=${types[m[1]]}:${id}`;
}
// This is a view of the visible tiles, not a clinical assessment or a full task roster.
export function priorities(cards,catalog){
 const expected=new Set(Array.isArray(catalog)?catalog:[]),seen=new Set(),items=[];
 let limited=!expected.size||!Array.isArray(cards);
 for(const c of Array.isArray(cards)?cards:[]){
  if(!c?.kind||seen.has(c.kind)||!expected.has(c.kind)){limited=true;continue;}
  seen.add(c.kind);
  if(c.error||c.stale){limited=true;continue;}
  if(!/^[a-z][a-z0-9-]*$/.test(c.kind))continue;
  const href='/app/'+c.kind, label=c.title||c.kind;
  const row=re=>Array.isArray(c.rows)?c.rows.find(r=>r&&re.test(String(r.label))):null;
  const held=c.kind==='swarm'?Number(row(/^held$/i)?.value):0;
  const badge=String(c.badge?.text||'').trim();
  if(c.kind==='watch'&&(/\boverdue\b/i.test(badge)&&!/^0\b/.test(badge)||Number(row(/^overdue$/i)?.value)>0)){
   items.push({rank:0,label,detail:badge||'Overdue items',href,action:'Check overdue items'});continue;
  }
  if(held>0){items.push({rank:1,label:'Health reviews',detail:held===1?'One review is running or awaiting your decision.':`${held} reviews are running or awaiting your decision.`,href:'/app/swarm#open=history:held',action:'Check reviews'});continue;}
  if(c.kind==='timeline'){
   const fu=row(/follow-up/i);if(fu?.value&&!/^(0|—|none|never|n\/a|nothing)$/i.test(String(fu.value).trim())){
    items.push({rank:2,label:'Next follow-up',detail:String(fu.value),href,action:'Check timeline'});continue;}
  }
  if(c.kind==='account'){
   const m=/(\d+)\s+of\s+(\d+)/.exec(String(row(/consent/i)?.value));
   if(m&&m[1]!==m[2]){items.push({rank:4,label:'Privacy choices',detail:`${m[1]} of ${m[2]} permissions on`,href,action:'Review preferences'});continue;}
  }
  if(badge&&c.badge.tone!=='pass')items.push({rank:3,label,detail:badge.slice(0,1).toUpperCase()+badge.slice(1),href,action:'Open '+label});
 }
 if(expected.size!==seen.size)limited=true;
 items.sort((a,b)=>a.rank-b.rank||a.href.localeCompare(b.href));
 return {items,limited,note:limited?'Limited overview · Some cards are hidden or could not refresh.':'Based on your visible cards, not a complete care checklist.'};
}