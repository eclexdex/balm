// Fail-closed actual imported page: production capability, unknown/error/pending and explicit legacy test control.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
installDom();
const page = (await import('../../../static/lanes/genomics/page.js')).default;
const capability = {
  available: false, status: 'coming_soon', badge: 'Coming soon', legacy_tools_enabled: false,
  title: 'Genomics AI workflows',
  description: 'Genomics AI workflows are coming soon. New genomic processing is unavailable for alpha.',
  rows: [{label:'MinION integration', value:'Not commissioned'},
         {label:'DNA models', value:'Cataloged, not serving'},
         {label:'Dedicated GPU serving', value:'Pending'}],
  source:'User-authored rollout status; not live telemetry or an ETA.',
  report_custody:{href:'/app/records',label:'Open Records',
    description:'Existing reports can be stored in Records. Report custody is separate from future sequencing or DNA-model analysis.'},
};
const settle = async () => { for (let i=0;i<8;i++) await new Promise(r=>setImmediate(r)); };
const ok = data => ({ok:true,status:200,json:async()=>({ok:true,data})});

function setup(value=capability, mode='ok') {
  page.unmount();
  const calls=[];
  let resolve;
  globalThis.fetch=async (path, init={}) => {
    calls.push({path:String(path),method:init.method||'GET'});
    if (String(path)==='/api/genomics/availability') {
      if (mode==='error') throw new Error('offline fixture refusal');
      if (mode==='pending') return await new Promise(r=>{resolve=r;});
      return ok(value);
    }
    if (String(path).includes('/files')) return ok({files:[]});
    if (String(path).includes('/variants')) return ok({variants:[],total:0});
    throw new Error('unexpected fetch '+path);
  };
  const root=new StubNode('main');
  return {root,calls,resolve:()=>resolve(ok(value))};
}
function assertClosed(root) {
  for (const tag of ['input','textarea','form']) assert.equal(root.querySelectorAll(tag).length,0,tag+' producer leaked');
  assert.equal(root.querySelectorAll('button.tab').length,0,'legacy tabs leaked');
  for (const node of [root,...root.querySelectorAll('*')]) {
    assert.equal(node.hasAttribute('style'),false,'inline CSP style');
    assert.equal(node.hasAttribute('onclick'),false,'inline CSP handler');
  }
}

test('server-owned coming-soon content and Records distinction with no processing controls',async()=>{
  const {root,calls}=setup();
  await page.mount(root,{}); await settle();
  assertClosed(root);
  assert.match(root.textContent,/Coming soon/);
  assert.match(root.textContent,/MinION integration/);
  assert.match(root.textContent,/Not commissioned/);
  assert.match(root.textContent,/Cataloged, not serving/);
  assert.match(root.textContent,/Dedicated GPU serving/);
  assert.match(root.textContent,/not live telemetry/);
  assert.match(root.textContent,/separate from future sequencing/);
  assert.equal(root.querySelector('a').getAttribute('href'),'/app/records');
  assert.deepEqual(calls,[{path:'/api/genomics/availability',method:'GET'}]);
});
for (const value of [null,{}, {available:true}, {...capability,legacy_tools_enabled:'true'},
  {...capability,status:'ready',legacy_tools_enabled:true}, {...capability,available:true,legacy_tools_enabled:true}]) {
  test('unknown/noncanonical capability never enables producers '+JSON.stringify(value),async()=>{
    const {root}=setup(value); await page.mount(root,{}); await settle(); assertClosed(root);
  });
}
test('capability failure stays closed and explains unavailable status',async()=>{
  const {root,calls}=setup(capability,'error'); await page.mount(root,{}); await settle();
  assertClosed(root); assert.match(root.textContent,/unavailable|could not|couldn.t/i);
  assert.equal(calls.length,1);
});
test('pending capability never offers upload/run and unmounted result cannot repopulate',async()=>{
  const fixture=setup({...capability,legacy_tools_enabled:true},'pending');
  const pending=page.mount(fixture.root,{}); await settle(); assertClosed(fixture.root);
  page.unmount(); fixture.resolve(); await pending; await settle();
  assert.equal(fixture.root.childNodes.length,0);
  assert.equal(fixture.calls.length,1);
});
test('explicit canonical nonproduction legacy capability preserves deterministic tools, never claims loaded DNA models',async()=>{
  const {root}=setup({...capability,legacy_tools_enabled:true}); await page.mount(root,{}); await settle();
  assert.ok(root.querySelector('textarea'));
  assert.match(root.textContent,/Cataloged, not serving/);
  assert.match(root.textContent,/synthetic|nonproduction/i);
});

test('actual mount loads one same-origin scoped stylesheet without inline styles',async()=>{
  const head=new StubNode('head'); document.head=head;
  try {
    const {root}=setup(); await page.mount(root,{}); await settle();
    const link=head.querySelector('link');
    assert.ok(link,'Genomics CSS link was not loaded');
    assert.equal(link.getAttribute('href'),'/static/lanes/genomics/page.css');
    assert.equal(link.getAttribute('rel'),'stylesheet');
    page.unmount(); const next=setup(); await page.mount(next.root,{}); await settle();
    assert.equal(head.querySelectorAll('link').length,1,'duplicate scoped stylesheets');
  } finally { delete document.head; }
});

test('unmount removes Genomics scope from shared shell view before Records renders',async()=>{
  const {root}=setup(); await page.mount(root,{}); await settle();
  assert.ok(root.classList.contains('lane-genomics'));
  page.unmount();
  assert.equal(root.classList.contains('lane-genomics'),false,'Genomics CSS scope leaked into next lane');
});

// ---------------------------------------------------------------- QA 2026-11-09
test('the switched-off page opens with its name and one plain sentence, and glosses the rollout rows',async()=>{
  const {root}=setup(); await page.mount(root,{}); await settle();
  assertClosed(root);
  assert.equal(root.querySelector('h1').textContent,'DNA/RNA Engine');
  assert.match(root.textContent,/not switched on yet\. You cannot upload or analyse genetic files here for now/);
  assert.match(root.textContent,/MinION integration \(the DNA sequencing device\)/);
  assert.match(root.textContent,/DNA models \(the AI models that read DNA\)/);
  assert.match(root.textContent,/Already have a genetic test report\?/);
  assert.doesNotMatch(root.textContent,/Test server only/);
});
test('the plain sentence is there while the status is loading and when it cannot be loaded',async()=>{
  const pendingFx=setup(capability,'pending');
  const pending=pendingFx.root; const p=page.mount(pending,{}); await settle();
  assert.match(pending.textContent,/not switched on yet/);
  page.unmount(); pendingFx.resolve(); await p;
  const {root}=setup(capability,'error'); await page.mount(root,{}); await settle();
  assert.match(root.textContent,/not switched on yet/);
});
test('test-server tools are fenced off and labelled; their uploads send the chosen file',async()=>{
  const {root}=setup({...capability,legacy_tools_enabled:true}); await page.mount(root,{}); await settle();
  assert.match(root.textContent,/Test server only/);
  assert.match(root.textContent,/hidden on the production server/);
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../../../static/lanes/genomics/page.js', import.meta.url), 'utf8');
  assert.match(src,/sendFiles\("\/api\/genomics\/upload" \+ qs, upload\.files\)/);
  assert.match(src,/sendFiles\(`\/api\/genomics\/rna\/upload\?units=\$\{units\.value\}`, up\.files\)/);
  assert.doesNotMatch(src,/api\("\/api\/genomics\/upload"/,'a JSON post cannot carry a file');
});
