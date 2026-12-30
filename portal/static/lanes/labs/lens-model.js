/* Values here always come from the same stored fact. No user-supplied FHIRPath,
 * standard conversion formulas for analytes, or arithmetic on censored values. */
import {Decimal, createUcumService, median, evalFhirPath, getCodeBySystem} from './vendor/lens-engines.js';
const service = createUcumService();
const families = [ ['g/L','g/dL','mg/L','mg/dL','ug/L','ng/mL','ug/mL','mg/mL','pg/mL'],
  ['mol/L','mmol/L','umol/L','nmol/L','pmol/L'], ['10*3/uL','10*9/L'], ['10*6/uL','10*12/L'],
  ['U/L'],['[IU]/L'],['%'],['mm/h'],['mm[Hg]'],['mEq/L'],['s'],['mL/min'],['1'] ];
const id = value => typeof value==='string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,90}$/.test(value);
const day = d => typeof d==='string' && /^\d{4}-\d\d-\d\d$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10)===d;
export function sameRow(a,b){
  return !!a && !!b && ['fact_id','report_id','updated','group','key','loinc','name_raw','value_raw','unit_raw','unit_ucum','value_kind','number','canonical_value','canonical_unit','collected','confirm_status','needs_confirm','cmp','flag'].every(k=>a[k]===b[k]);
}
export function label(r){return String(r.name || r.name_raw || 'Result');}
export function raw(r){return [r.value_raw,r.unit_raw].filter(v=>v!=null && v!=='').join(' ');}
export function dayText(d){return day(d) ? new Date(d).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}) : 'No collection date';}
function valueOf(r,ref) {
  if (!id(r.fact_id)||!id(r.report_id)||!day(r.collected)) return null;
  if (!r.group || !r.key || r.group==='unmapped' || r.group!==ref.group || r.key!==ref.key || !r.loinc || r.loinc!==ref.loinc) return null;
  if (r.needs_confirm!==false || !['confirmed','corrected','human'].includes(r.confirm_status) || r.value_kind!=='number' || r.cmp) return null;
  const from=r.unit_raw,to=ref.canonical_unit;
  if(!from || r.canonical_unit!==to || !families.some(g=>g.includes(from)&&g.includes(to)))return null;
  if (!Number.isFinite(r.number) || !Number.isFinite(r.canonical_value) || !/^[+-]?(?:\d{1,12}(?:\.\d{1,9})?|\.\d{1,9})$/.test(String(r.value_raw).trim()))return null;
  try {
    const original = new Decimal(String(r.value_raw).trim());
    if(!original.eq(r.number))return null;
    service.validate(from);service.validate(to);
    if(!service.isComparable(from,to))return null;
    const actual=new Decimal(service.convert(r.number,from,to));
    const normalized=original.times(service.convert(1,from,to));
    if(!actual.isFinite() || !normalized.eq(r.canonical_value) || !normalized.eq(actual))return null;
    if(!new Decimal(service.convert(actual.toNumber(),to,from)).eq(original))return null;
    return normalized.toNumber();
  } catch {return null;}
}
export function plan(rows, fromId, toId) {
  const ordered=[...rows].sort((a,b)=>String(a.collected||'9999').localeCompare(String(b.collected||'9999')));
  const from=fromId==null?ordered[0]:ordered.find(x=>x.fact_id===fromId);
  const to=toId==null?ordered.at(-1):ordered.find(x=>x.fact_id===toId);
  const result={rows:ordered,from,to,unit:to?.canonical_unit||'',delta:null,median:null,points:[],omitted:0,reason:''};
  const fail=reason=>({...result,reason});
  if(!from||!to||ordered.length<2)return fail('Choose a test with two dated readings.');
  if(new Set(ordered.map(x=>x.fact_id)).size!==ordered.length)return fail('A result is listed twice. Check its source.');
  if(!day(from.collected)||!day(to.collected))return fail('Select two results with collection dates.');
  if(from.collected>to.collected || from.fact_id===to.fact_id)return fail('Choose a start before the end date.');
  const span=ordered.filter(r=>day(r.collected) && r.collected>=from.collected && r.collected<=to.collected);
  const counts=new Map(); for(const r of span)counts.set(r.collected,(counts.get(r.collected)||0)+1);
  result.interval=span.length;
  for(const row of span){
    const value=valueOf(row,to);
    if(value===null || counts.get(row.collected)>1){result.omitted++;continue;}
    result.points.push({row,value});
  }
  if(counts.get(from.collected)>1 || counts.get(to.collected)>1)return fail('More than one result on the same day. Review both readings or choose another date.');
  const a=valueOf(from,to), b=valueOf(to,to);
  if(a===null||b===null)return fail('These readings need a check. Use confirmed numbers for the same test with compatible units.');
  const delta=new Decimal(b).minus(a);
  result.delta=(delta.isPositive() && !delta.isZero()?'+':'')+delta.toFixed();
  if(result.points.length>=3 && !result.omitted)result.median=new Decimal(median(result.points.map(x=>x.value))).toSignificantDigits(12).toFixed();
  return result;
}
// Check only the selected fact against the actual server export, never the whole chart.
export function verifyBundle(r,bundle){
  const no={ok:false};
  if(valueOf(r,r)===null || bundle?.resourceType!=='Bundle' || bundle.type!=='collection' || !Array.isArray(bundle.entry))return no;
  try {
    const observed=evalFhirPath("entry.resource.where(resourceType = 'Observation')",bundle);
    const matches=observed.filter(o=>o.identifier?.some(i=>i.system==='https://balm.example.com/labs' && i.value===r.fact_id));
    if(matches.length!==1)return no;
    const o=matches[0],q=o.valueQuantity,code=getCodeBySystem(o.code,'http://loinc.org');
    if(o.status!=='final'||o.subject?.reference!=='Patient/self'||o.effectiveDateTime!==r.collected||code!==r.loinc||o.code.text!==(r.name_raw||r.name))return no;
    if(!q || q.comparator || q.code!==r.canonical_unit || q.unit!==q.code || q.system!=='http://unitsofmeasure.org' || q.value!==r.canonical_value)return no;
    return {ok:true,code,day:r.collected,quantity:`${q.value} ${q.code}`};
  } catch {return no;}
}
