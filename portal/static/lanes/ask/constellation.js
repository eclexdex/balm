/* An alternate projection of the current trace. All indices refer to the
 * original, unfiltered array. No graph state survives a query or close. */
import {h} from '../../kit/balm.js';
import {drawMap} from './constellation-map.js';

export function presentMap(rows, echo) {
  if (!rows.length || rows.length > 80 || !Array.isArray(echo?.groups) || !Array.isArray(echo.near) ||
      !Number.isInteger(echo.records) || echo.records < 1 || echo.records > rows.length) return false;
  const valid = i => Number.isInteger(i) && i >= 0 && i < rows.length;
  const seen = new Set();
  let repeated = 0;
  for (const g of echo.groups) {
    if (!Array.isArray(g?.members) || !g.members.length || !Number.isInteger(g.documents) ||
        g.documents < 1 || g.documents > Math.min(g.members.length, echo.records)) return false;
    if (g.kind === 'exact' && g.documents > 1) repeated++;
    else if (g.kind !== 'single' || g.members.length !== 1) return false;
    for (const i of g.members) {
      if (!valid(i) || seen.has(i) || rows[i].label !== rows[g.members[0]].label ||
          String(rows[i].flags) !== String(rows[g.members[0]].flags)) return false;
      seen.add(i);
    }
  }
  return seen.size === rows.length && echo.repeated === repeated &&
    echo.near.every(p => valid(p?.a) && valid(p.b) && p.a < p.b);
}

function button(label, click, cls, attrs={}) {
  const node=h('button',{type:'button',class:cls,...attrs},label);
  node.addEventListener('click',click);
  return node;
}
const count=(n,word)=>`${n} ${word}${n===1?'':'s'}`;
const note=t=>h('p',{class:'bt-hint'},t);

export function constellation(data, active, {pick, compare, detail, when, name}) {
  const {mentions:rows,echo}=data;
  const index=rows.indexOf(active);
  const group=echo.groups.find(g=>g.members.includes(index));
  const exact=group.kind==='exact';
  const near=echo.near.filter(p=>p.a===index||p.b===index).map(p=>p.a===index?p.b:p.a);
  const related=group.members.filter(i=>i!==index);
  const heading=h('div',{class:'bc-intro'},
    h('h3',null,'Constellation'),
    h('p',{class:'bc-tally'},`${count(rows.length,'mention')} in ${count(echo.records,'record')} · ${count(echo.repeated,'repeated passage')}`));
  const map=drawMap(rows,echo,index,i=>pick(rows[i],'map'));
  const info=exact ? `Matching wording in ${count(group.documents,'record')}` : 'No cross-record match grouped';
  const compareRow=(i,title)=>button([h('span',null,`${title} #${i+1}`),h('span',null,when(rows[i])+' ↗')],
    ()=>compare(rows[i]),'bc-peer',{'aria-label':`${title} with mention ${i+1}, ${when(rows[i])}`});
  const comparisons=(ids,title)=>ids.length?h('div',{class:'bc-links'},ids.map(i=>compareRow(i,title))):null;
  const reading=h('section',{class:'bc-reading',tabindex:'-1','aria-label':'Selected mention'},
    h('div',{class:'bc-echo'},h('span',{class:'bt-caption'},`Echo · Mention ${index+1}`),h('b',null,info),
      exact?h('span',{class:'bc-which'},group.members.length<=6?group.members.map(i=>`#${i+1}`).join(' · '):`${group.members.length} mentions · see comparisons below`):null,
      exact?note('Matching words cannot establish who wrote them first or whether the finding was independently confirmed.'):
        note('Short, clipped or differently qualified passages stay separate. This does not establish independence.')),
    detail(active),comparisons(related,'Compare'),near.length?h('div',{class:'bc-related'},h('b',null,'Similar wording · not grouped'),
      note('One small wording difference. Compare the passages before drawing a conclusion.'),comparisons(near,'Compare similar')):null);
  const list=h('details',{class:'bc-index'},h('summary',null,`All ${count(rows.length,'mention')} by date`),
    h('div',{class:'bc-rail'},rows.map((v,i)=>button([h('b',null,String(i+1)),h('span',null,when(v)),h('span',null,name(v.label))],
      ()=>pick(v,'list'),'bc-entry',{'aria-current':String(i===index)}))));
  return h('div',{class:'bc-panel'},heading,
    data.limited?note('Counts and connections describe only the displayed matches, not your entire record.'):null,
    h('div',{class:'bc-layout'},h('div',{class:'bc-drawing'},map,list),reading),
    h('details',{class:'bt-about'},h('summary',null,'How Echo groups the words'),
      note('Each number is a mention. A solid branch joins matching passages in different records; dots only guide the layout. Dates are record dates, not evidence of who wrote something first.'),
      note('Echo compares the displayed clause and its context flags, ignoring extra spaces and Summary or Detail labels. It skips short or clipped phrases and clauses ending in ? or !. A near match permits one “the” or a change between “noted”, “recorded” and “documented”. Near matches stay separate.'),
      note('Templates can repeat. Different words can describe the same event. Read the full records to check the context.')));
}
