// Shared shell contract. Surface code is owned by CH1–CH6, never by this file.
const root = typeof window === 'undefined' ? globalThis : window;
const modules = new Map();
const mounts = {controller:'controller-mount','agents-panel':'agents-mount',timeline:'timeline-mount','ask-panel':'ask-mount','doctor-sheet':'doctor-mount','tamper-log':'tamper-mount'};
const listeners = new Map();
let context;
export function register(name, mod) {
  if (!(name in mounts)) throw new Error(`Unknown surface ${name}`);
  if (modules.has(name)) throw new Error(`Duplicate surface ${name}`);
  if (!mod || typeof mod.init !== 'function') throw new Error(`${name} needs init(ctx)`);
  modules.set(name,mod); return mod;
}
export function on(type, fn) { if (!listeners.has(type)) listeners.set(type,new Set()); listeners.get(type).add(fn); return () => listeners.get(type)?.delete(fn); }
export function emit(type, detail) { for (const fn of listeners.get(type)||[]) { try { fn(detail); } catch (err) { console.error('[BALM] listener failed', type, err); } } }
export function setState(patch) { Object.assign(context.state,patch); emit('state',context.state); return context.state; }
export function setStage(stage) {
  const aliases={gather:1,register:1,consent:2,plan:2,swarm:3,interview:3,standardize:4,observe:5,timeline:5,research:6,infer:7,synthesis:7,prepare:8,doctor:8,watch:9,log:9};
  const n=Number(stage)||aliases[stage]; if (!Number.isInteger(n)||n<1||n>9) throw new Error('Unknown BALM stage');
  context.state.stage=n;
  if (context.document) {
    for(const el of context.document.querySelectorAll('[data-stage]')) el.hidden=Number(el.dataset.stage)!==n;
    for(const el of context.document.querySelectorAll('[data-go]')) { if(Number(el.dataset.go)===n) el.setAttribute('aria-current','step'); else el.removeAttribute('aria-current'); }
    const title=context.document.getElementById('stepbar-btn'); if(title) title.textContent=`Step ${n} of 9 · ${context.steps[n-1]}`;
    const back=context.document.getElementById('back'); if(back) back.disabled=n===1;
    const next=context.document.getElementById('primary'); if(next) { next.textContent=n===9?'Back to start':'Next step'; }
  }
  emit('stage',n); emit('state',context.state); return n;
}
export async function boot(options={}) {
  if(context) return context;
  const doc=options.document||root.document;
  const state=options.state||{stage:1};
  context={...options,document:doc,state,mocks:options.mocks||{},on,emit,setState,setStage,go:setStage,
    steps:['Add records','Approve the plan','Agents read','Check translations','What records show','What studies say','How it fits','Doctor visit prep','Keep watching'],
    openSource(ref) { emit('source',ref); },
    api:options.api||root.fetch?.bind(root),
    apiBase:root.BALM_API_BASE||'/api',
    escape(value) { return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  };
  root.BALM={...(root.BALM||{}),go:setStage,state,setState,ctx:context};
  for(const [name,mod] of modules) {
    const mount=doc?.getElementById(mounts[name]);
    const ctx={...context,name,mount};
    await mod.init(ctx);
    if(typeof mod.render==='function') { mod.render(state,ctx); on('state',s=>mod.render(s,ctx)); }
    if(mount) mount.dataset.mounted=name;
  }
  setStage(state.stage||1);
  root.BALM.ready=true; return context;
}
export const registry=modules;
root.BALMHooks={register,boot,on,emit,setState,setStage,registry};
