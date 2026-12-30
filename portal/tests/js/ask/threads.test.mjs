import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from '../kit/domstub.mjs';
import {h} from '../../../static/kit/balm.js';
import ask from '../../../static/lanes/ask/page.js';
installDom();
async function load(ready) {
  const n=h('main',null);document.body.appendChild(n);const calls=[];
  await ask.mount(n,{api:async p=>{calls.push(p);return {ready,needs:ready?[]:['swarm'],sources:[{card:'visit',records:2,state:ready?'searched':'consent_off'}]};}});
  return {calls,n};
}
test('Trace is explicit, stays off with consent off, no background search',async()=>{
  for(const ok of [true,false]){
    const {calls,n}=await load(ok);const trigger=n.querySelector('#ask-trace');assert.ok(trigger);
    assert.equal(trigger.hasAttribute('hidden'),!ok);assert.deepEqual(calls,['/api/ask/overview']);ask.unmount();
  }
});
