/* h() safety: textContent-only, refuses on* attrs, refuses javascript: URLs. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

installDom();
const { h } = await import('../../../static/kit/balm.js');

test('h builds an element with attributes', () => {
  const el = h('div', { id: 'x', 'data-kind': 'labs' }, 'hello');
  assert.equal(el.tagName, 'DIV');
  assert.equal(el.getAttribute('id'), 'x');
  assert.equal(el.getAttribute('data-kind'), 'labs');
  assert.equal(el.textContent, 'hello');
});

test('h puts text through text nodes (textContent), never innerHTML', () => {
  const el = h('p', null, 'a', 1, null, 'b');
  assert.equal(el.childNodes.length, 3);
  assert.ok(el.childNodes.every((c) => c.nodeType === 3));
  assert.equal(el.textContent, 'a1b');
});

test('h escapes hostile markup as literal text', () => {
  const hostile = '<img src=x onerror=alert(1)><script>alert(2)</script>';
  const el = h('div', null, hostile);
  assert.equal(el.textContent, hostile);
  assert.equal(el.querySelectorAll('img,script').length, 0);
  assert.ok(!el.attributes.has('innerhtml'));
});

test('h refuses on* handler attributes', () => {
  assert.throws(() => h('button', { onclick: 'alert(1)' }, 'x'), /refusing event handler/);
  assert.throws(() => h('div', { ONCLICK: 'alert(1)' }), /refusing event handler/);
  assert.throws(() => h('div', { onMouseOver: 'x' }), /refusing event handler/);
});

test('h refuses javascript: URLs in href/src/action/formaction', () => {
  for (const attr of ['href', 'src', 'action', 'formaction']) {
    assert.throws(() => h('a', { [attr]: 'javascript:alert(1)' }, 'x'), /dangerous URL/);
    assert.throws(() => h('a', { [attr]: ' JaVaScRiPt:\nalert(1)' }, 'x'), /dangerous URL/);
    assert.throws(() => h('a', { [attr]: 'javascript\u0000:alert(1)' }, 'x'), /dangerous URL/);
  }
});

test('h refuses vbscript: and data:text/html URLs', () => {
  assert.throws(() => h('a', { href: 'vbscript:msgbox' }), /dangerous URL/);
  assert.throws(() => h('a', { href: 'data:text/html,<script>' }), /dangerous URL/);
});

test('h allows safe same-origin and fragment hrefs', () => {
  assert.equal(h('a', { href: '/app/labs' }).getAttribute('href'), '/app/labs');
  assert.equal(h('a', { href: '#top' }).getAttribute('href'), '#top');
  assert.equal(h('a', { href: 'https://balm.example.com/home' }).getAttribute('href'), 'https://balm.example.com/home');
});

test('h refuses innerHTML/outerHTML/srcdoc attributes', () => {
  assert.throws(() => h('div', { innerHTML: '<b>x</b>' }), /raw-HTML/);
  assert.throws(() => h('div', { outerHTML: '<b>x</b>' }), /raw-HTML/);
  assert.throws(() => h('iframe', { srcdoc: '<script>' }), /raw-HTML/);
});

test('h refuses invalid tag and attribute names', () => {
  assert.throws(() => h('script x', null), /invalid tag/);
  assert.throws(() => h('2div', null), /invalid tag/);
  assert.throws(() => h('div', { 'a b': '1' }), /invalid attribute/);
});

test('h flattens arrays and skips null/undefined/booleans', () => {
  const el = h('ul', null, [h('li', null, '1'), null, [h('li', null, '2'), false]], undefined, true, h('li', null, '3'));
  assert.equal(el.querySelectorAll('li').length, 3);
});

test('h appends Node children as nodes (no serialization)', () => {
  const b = h('strong', null, 'x');
  const el = h('p', null, b);
  assert.equal(el.childNodes[0], b);
});

test('h class attr accepts array or string; boolean true sets empty attr', () => {
  assert.equal(h('div', { class: ['a', 'b'] }).getAttribute('class'), 'a b');
  assert.equal(h('div', { class: 'z' }).getAttribute('class'), 'z');
  const d = h('input', { disabled: true });
  assert.equal(d.getAttribute('disabled'), '');
});

test('h dataset object becomes data-* attributes', () => {
  const el = h('div', { dataset: { kind: 'labs', navTarget: 'x' } });
  assert.equal(el.getAttribute('data-kind'), 'labs');
  assert.equal(el.getAttribute('data-nav-target'), 'x');
});

test('h creates SVG elements in the SVG namespace', () => {
  const svg = h('svg', { viewBox: '0 0 10 10' }, h('path', { d: 'M0 0' }));
  assert.equal(svg.namespaceURI, 'http://www.w3.org/2000/svg');
  assert.equal(svg.childNodes[0].namespaceURI, 'http://www.w3.org/2000/svg');
  assert.equal(svg.getAttribute('viewBox'), '0 0 10 10');
});

test('h hostile strings in attribute values stay inert strings', () => {
  const el = h('span', { title: '"><script>alert(1)</script>', 'aria-label': "x' onmouseover='alert(1)" }, 't');
  assert.equal(el.getAttribute('title'), '"><script>alert(1)</script>');
  assert.equal(el.querySelectorAll('script').length, 0);
});

test('h rejects non-object attrs', () => {
  assert.throws(() => h('div', 'oops'), /attrs must be an object/);
});

test('el.clear removes all children', async () => {
  const { el } = await import('../../../static/kit/balm.js');
  const d = h('div', null, h('p', null, 'a'), 'txt', h('p', null, 'b'));
  el.clear(d);
  assert.equal(d.childNodes.length, 0);
  assert.equal(d.textContent, '');
});
