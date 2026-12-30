/* Navigation and presentation only. Records and decisions belong to their original lanes. */
import { h, icon } from '../kit/balm.js';
import { allGroups, sections, directory, owner, priorities } from './full.mjs';

function jump(entry,cls,label=entry.label){
  return h('a',{class:cls,href:entry.href,'data-nav':'1','data-tool':entry.id,'data-hub':entry.hub},label);
}
export function bars(entries,open){
  const allowed=sections.filter(g=>entries.some(e=>e.id==='section-'+g.id));
  const link=(s,mobile)=>h('a',{class:mobile?'bottom-item':'topnav-item',href:s.href,'data-nav':'1','data-section':s.id},mobile?icon(s.icon):null,h('span',{class:'nav-label'},s.label));
  const topNav=h('nav',{class:'balm-topnav','aria-label':'Sections'},allowed.map(g=>link(g,false)));
  const more=h('button',{class:'bottom-item',type:'button','data-more':'1','aria-controls':'rail','aria-expanded':'false'},icon('cards'),h('span',{class:'nav-label'},'More'));
  more.addEventListener('click',()=>open(more));
  const bottomNav=h('nav',{class:'bottom-nav','aria-label':'Main sections'},allowed.filter(g=>['today','records','explore','care'].includes(g.id)).map(g=>link(g,true)),more);
  return {topNav,bottomNav,more};
}
export function markBars(chrome,path){
  if(!chrome)return;
  const hub=owner(path);
  for(const nav of [chrome.topNav,chrome.bottomNav]){
    let match=false;
    for(const a of nav.querySelectorAll('a')){
      if(a.getAttribute('data-section')===hub){a.setAttribute('aria-current','page');match=true;}
      else a.removeAttribute('aria-current');
    }
    if(nav===chrome.bottomNav&&chrome.more){
      if(!match&&hub)chrome.more.setAttribute('aria-current','page');
      else chrome.more.removeAttribute('aria-current');
    }
  }
}
export function railGroups(rail,entries,makeLink){
  const make=e=>{const item=makeLink(e.label,e.href,e.parent||e.hub);item.setAttribute('data-tool',e.id);return item;};
  for(const g of allGroups){
    const subset=entries.filter(e=>e.hub===g.id&&e.kind!=='section');
    const section=entries.find(e=>e.id==='section-'+g.id);
    if(!section&&!subset.length)continue;
    const group=h('div',{class:'rail-group','data-hub':g.id});
    if(g.id==='today')group.appendChild(makeLink('Today','/home'));
    else{
      // Keep the historical card directory one click away, including unfamiliar server cards.
      const head=h('h3',null,section?jump(section,'hub-link'):g.title);
      group.appendChild(head);
      for(const entry of subset.filter(e=>!e.id.startsWith('tool-atlas-')))group.appendChild(make(entry));
    }
    rail.appendChild(group);
  }
}
export function workbench(entries){
  const nav=h('nav',{class:'balm-tools','aria-label':'All tools'});
  const index=h('div',{class:'work-grid'});
  const line=h('p',{class:'work-note','aria-live':'polite'});
  const tabs=h('div',{class:'work-tabs',role:'group','aria-label':'Browse tools by section'});
  const panels=[];
  function select(id){
    for(const panel of panels){panel.button.setAttribute('aria-pressed',String(panel.id===id));panel.el.hidden=panel.id!==id;}
    line.textContent=panels.find(p=>p.id===id)?.copy||'';
  }
  const add=(id,label,copy,items)=>{
    if(!items.length)return;
    const button=h('button',{class:'work-tab',type:'button','data-tab':id,'aria-controls':'work-'+id},label);
    const el=h('div',{id:'work-'+id,class:'work-panel','data-panel':id,hidden:true},items.map(entry=>{
      const glyph=entry.kind==='tool'?'spark':allGroups.find(g=>g.id===entry.hub)?.icon||'cards';
      return jump(entry,'work-link',[icon(glyph),h('span',null,h('b',null,entry.label),h('small',null,entry.info||entry.kindLabel)),icon('chevron')]);
    }));
    panels.push({id,el,button,copy});button.addEventListener('click',()=>select(id));tabs.appendChild(button);index.appendChild(el);
  };
  const byId=new Map(entries.map(e=>[e.id,e]));
  add('start','Shortcuts','Start with a question, compare evidence, or pick up an existing review.',
      ['tool-atlas','tool-cortex','tool-threads','tool-constellation','tool-lens','tool-history','tool-guard','tool-roundtable','lane-library'].map(id=>byId.get(id)).filter(Boolean));
  for(const g of allGroups)if(g.id!=='today')add(g.id,g.title,g.lede,entries.filter(e=>e.hub===g.id&&e.kind!=='section'&&!e.id.startsWith('tool-atlas-')));
  add('atlas','Atlas views','Different ways to explore the same private library.',entries.filter(e=>e.id.startsWith('tool-atlas-')||['tool-echo','tool-meaning'].includes(e.id)));
  if(!panels.length)return null;
  nav.appendChild(h('header',{class:'work-head'},h('h2',null,'Your tools'),h('span',null,'Explore the full workspace')));
  for(const node of [tabs,line,index])nav.appendChild(node);
  select(panels[0].id);return nav;
}
export function brief(body,cards,catalog,entries){
  const {items,note,limited}=priorities(cards,catalog);
  const lead=items[0],other=items.slice(1);
  const primary=lead||entries.find(e=>e.id==='section-story')||entries.find(e=>e.id==='lane-records');
  body.appendChild(h('div',{class:'focus-copy'},
    h('span',{class:'gwho'},limited?'Today · Limited overview':'Today · From your cards'),
    h('h2',{class:'gtext'},lead?lead.label:limited?'Some updates aren’t visible':'Your overview'),
    h('p',{class:'focus-detail'},lead?lead.detail:limited?'Check your layout or refresh to see what’s available.':'No highlighted items on the cards shown.'),
    primary?h('a',{class:'btn btn-primary next-action',href:primary.href,'data-nav':'1'},lead?lead.action:'Open '+primary.label,icon('chevron')):null,
    h('p',{class:'scope-note'},note)));
  const secondary=other.map(item=>h('a',{class:'focus-row',href:item.href,'data-nav':'1'},h('span',null,h('b',null,item.label),h('small',null,item.detail)),icon('chevron')));
  const links=['tool-upload','lane-ask'].map(id=>entries.find(e=>e.id===id)).filter(Boolean);
  body.appendChild(h('div',{class:'focus-scene'},h('div',{class:'focus-shortcuts'},links.map(e=>jump(e,'scene-link',[icon(e.id==='tool-upload'?'upload':'spark'),e.id==='tool-upload'?'Add records':'Ask my records'])))));
  if(secondary.length){const updates=h('div',{class:'focus-list'},secondary.slice(0,2));
    if(secondary.length>2)updates.appendChild(h('details',null,h('summary',null,`Additional updates (${secondary.length-2})`),secondary.slice(2)));
    body.appendChild(updates);
  }
}
export function contextLinks(entries,path){
  const hub=owner(path);if(!hub||hub==='account'||hub==='today'||hub==='more')return null;
  const group=allGroups.find(g=>g.id===hub);
  const siblings=entries.filter(e=>e.hub===hub&&e.kind!=='section'&&!e.id.startsWith('tool-atlas-'));
  if(siblings.length<2)return null;
  const here=siblings.find(e=>e.href===path)||siblings.find(e=>e.href===path.split('#')[0]);
  const links=siblings.filter(e=>e!==here);
  return h('details',{class:'related-tools'},h('summary',null,icon('cards'),`More in ${group.title}`),h('div',{class:'related-list'},links.map(e=>jump(e,'related-link',e.label))));
}