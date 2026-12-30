import {filterRows,wikilinks} from './atlas-vault.js';
import {connections} from './atlas-insight.js';

export const categories=['Imaging','Labs','Pathology','Visits','Medications','Insurance','Research','Letters','Vaccines','Notes','Other'];
export const relations=['related','supports','contradicts','question','research'];
export function viewRows(rows,query,from,to){
  return filterRows(rows,query).filter(r=>(!from||r.date&&r.date>=from)&&(!to||r.date&&r.date<=to));
}
export const toPins=rows=>rows.filter(r=>Array.isArray(r.pos));
export function tracePairs(rows,result){
  const found=new Set(rows.filter(r=>r.source).map(r=>r.id)), out=[],seen=new Set();
  const key=i=>/^\/app\/records#open=document:([a-zA-Z0-9_-]+)$/.exec(result.mentions?.[i]?.href||'')?.[1];
  for(const g of result.echo?.groups||[]){
    if(g.kind!=='exact')continue;
    const ids=[...new Set(g.members.map(key).filter(id=>found.has(id)))];
    // Connect to a common representative; never imply chronology, copying or direction.
    for(const to of ids.slice(1)){
      const from=ids[0],k=[from,to].sort().join(':');if(seen.has(k))continue;seen.add(k);
      out.push({from,to,type:'echo',why:'Echo: matching passage, not independent confirmation.'});
    }
  }
  return out;
}
export function buildEdges(rows,echo=[],showSuggestions=false){
  const ids=new Set(rows.map(r=>r.id)),out=[];
  for(const row of rows)for(const e of row.links)if(ids.has(e.to)&&e.to!==row.id)out.push({...e,from:row.id});
  const bySource=new Map();
  for(const r of rows)for(const link of r.sourceLinks||[]){
    const key=`${link.card}:${link.id}`,first=bySource.get(key);
    if(first&&first!==r.id)out.push({from:first,to:r.id,type:'source',why:`Both linked to the same ${link.card} entry.`});
    else bySource.set(key,r.id);
  }
  out.push(...wikilinks(rows),...echo.filter(e=>ids.has(e.from)&&ids.has(e.to)));
  if(showSuggestions){
    const pairs=new Set(out.map(e=>[e.from,e.to].sort().join(':')));
    for(const e of connections(rows))if(ids.has(e.from)&&ids.has(e.to)&&!pairs.has([e.from,e.to].sort().join(':')))out.push(e);
  }
  return out;
}
