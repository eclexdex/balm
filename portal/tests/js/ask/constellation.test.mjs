import test from 'node:test';
import assert from 'node:assert/strict';
import {installDom} from '../kit/domstub.mjs';
installDom();
import { presentMap } from '../../../static/lanes/ask/constellation.js';
const rows=[{date:'2026-01-02',label:'family'},{date:'2026-01-02',label:'possible'},{date:'2026-01-01',label:'family'},{date:'',label:'unmarked'}];
const echo={groups:[{kind:'exact',members:[0,2],documents:2},{kind:'single',members:[1],documents:1},{kind:'single',members:[3],documents:1}],records:4,repeated:1,near:[{a:0,b:3}]};
test('partial group arrays cannot silently hide an available source',()=>{
  for (const value of [null,{}, {...echo,groups:[]},{...echo,groups:echo.groups.slice(0,2)}, {...echo,groups:[...echo.groups,echo.groups[0]]},{...echo,records:6},{...echo,near:[{a:0,b:99}]}]) assert.equal(presentMap(rows,value),false);
});
test('an exact repeated group always needs multiple documents and the same contextual label',()=>{
  assert.equal(presentMap(rows,echo),true);
  assert.equal(presentMap(rows,{...echo,groups:[{...echo.groups[0],documents:1},...echo.groups.slice(1)]}),false);
  assert.equal(presentMap([{...rows[0],label:'negated'},...rows.slice(1)],echo),false);
});
