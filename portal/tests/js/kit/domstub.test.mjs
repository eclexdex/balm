/* domstub browser-strictness tests (F-LOOK-1 follow-up): the four insertion methods must
 * THROW on non-Node arguments exactly like a real DOM, so `form.appendChild(errBox())`
 * with a null-returning errBox() can never silently pass again. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

test('appendChild throws on non-Node arguments (null, undefined, string, number, object)', () => {
  installDom();
  const el = document.createElement('div');
  for (const bad of [null, undefined, 'text', 42, {}, [], true]) {
    assert.throws(() => el.appendChild(bad), TypeError, `appendChild(${String(bad)}) must throw`);
  }
  assert.equal(el.childNodes.length, 0);
});

test('insertBefore throws on non-Node node and on a ref that is not a child', () => {
  installDom();
  const parent = document.createElement('div');
  const a = document.createElement('span');
  const b = document.createElement('em');
  parent.appendChild(a);
  parent.appendChild(b);
  assert.throws(() => parent.insertBefore(null, a), TypeError);
  assert.throws(() => parent.insertBefore('str', a), TypeError);
  const stranger = document.createElement('i');
  assert.throws(() => parent.insertBefore(stranger, document.createElement('b')), Error);
  // valid insert moves before `a`
  const c = document.createElement('u');
  parent.insertBefore(c, a);
  assert.deepEqual(parent.childNodes.map((n) => n.tagName), ['U', 'SPAN', 'EM']);
  // null ref appends (browser behaviour)
  const d = document.createElement('s');
  parent.insertBefore(d, null);
  assert.equal(parent.childNodes[parent.childNodes.length - 1], d);
});

test('append accepts Nodes and strings, throws on null/undefined/other', () => {
  installDom();
  const el = document.createElement('div');
  const n = document.createElement('span');
  el.append(n, 'hi');
  assert.equal(el.childNodes.length, 2);
  assert.equal(el.childNodes[1].nodeType, 3);
  assert.equal(el.textContent, 'hi');
  for (const bad of [null, undefined, 42, {}, false]) {
    assert.throws(() => el.append(bad), TypeError, `append(${String(bad)}) must throw`);
  }
});

test('replaceChildren accepts Nodes and strings, throws on null/undefined/other', () => {
  installDom();
  const el = document.createElement('div');
  el.appendChild(document.createElement('span'));
  el.replaceChildren(document.createElement('em'), 'txt');
  assert.equal(el.childNodes.length, 2);
  assert.equal(el.textContent, 'txt');
  for (const bad of [null, undefined, 42]) {
    assert.throws(() => el.replaceChildren(bad), TypeError, `replaceChildren(${String(bad)}) must throw`);
  }
});

test('F-LOOK-1 regression shape: appendChild(maybeNull()) throws like a browser', () => {
  installDom();
  const form = document.createElement('form');
  const errBox = () => null; // the exact LOOK bug shape
  assert.throws(() => form.appendChild(errBox()), TypeError);
});

test('valid usage still works: appendChild/append/replaceChildren with real Nodes', () => {
  installDom();
  const p = document.createElement('div');
  const a = p.appendChild(document.createElement('a'));
  assert.equal(a.parentNode, p);
  p.append(document.createTextNode('x'));
  assert.equal(p.textContent, 'x');
  p.replaceChildren();
  assert.equal(p.childNodes.length, 0);
});
