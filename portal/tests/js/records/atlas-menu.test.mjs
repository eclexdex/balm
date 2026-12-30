import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from '../kit/domstub.mjs';
import {h} from '../../../static/kit/balm.js';
import records from '../../../static/lanes/records/page.js';
installDom();
test('Atlas route reads only the account overlay, unmount clears the view',async()=>{
 const root=h('main',null);document.body.appendChild(root);const calls=[];
 await records.mount(root,{open:{type:'atlas',id:'vault'},api:async path=>{calls.push(path);return {rev:'0',rows:[],saved:[],limited:false}}});
 assert.deepEqual(calls,['/api/records/atlas']);assert.ok(root.textContent.includes('Atlas'));
 records.unmount();assert.equal(root.querySelector('.ax-root'),null);
});
