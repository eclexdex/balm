/* Minimal DOM stub for node --test, scoped to the swarm page's needs.
 * Same technique as tests/js/kit/domstub.mjs (LOOK) — copied minimal subset
 * so the swarm tests stay self-contained within tests/js/swarm/. */
export class StubNode {
  constructor(tag, ns) {
    this.tagName = String(tag).toUpperCase();
    this.namespaceURI = ns || null;
    this.childNodes = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this._classSet = new Set();
    this.style = {};
    this.nodeType = 1;
  }
  get firstChild() { return this.childNodes[0] || null; }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
  get classList() {
    const self = this;
    return {
      add(...cs) { cs.forEach((c) => self._classSet.add(c)); },
      remove(...cs) { cs.forEach((c) => self._classSet.delete(c)); },
      contains(c) { return self._classSet.has(c); },
      toggle(c) { self._classSet.has(c) ? self._classSet.delete(c) : self._classSet.add(c); },
      get value() { return Array.from(self._classSet).join(' '); },
    };
  }
  get className() { return this.getAttribute('class') || this.classList.value; }
  setAttribute(k, v) {
    if (k === 'class') { this._classSet = new Set(String(v).split(/\s+/).filter(Boolean)); this.attributes.set('class', String(v)); return; }
    this.attributes.set(String(k), String(v));
  }
  getAttribute(k) { return this.attributes.has(String(k)) ? this.attributes.get(String(k)) : null; }
  removeAttribute(k) { this.attributes.delete(String(k)); }
  hasAttribute(k) { return this.attributes.has(String(k)); }
  appendChild(node) {
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }
  removeChild(node) {
    const i = this.childNodes.indexOf(node);
    if (i >= 0) this.childNodes.splice(i, 1);
    node.parentNode = null;
    return node;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  get textContent() {
    return this.childNodes.map((c) => (c.nodeType === 3 ? c.data : c.textContent)).join('');
  }
  set textContent(v) {
    while (this.firstChild) this.removeChild(this.firstChild);
    if (v !== '' && v !== null && v !== undefined) this.appendChild(makeText(String(v)));
  }
  contains(node) {
    for (let n = node; n; n = n.parentNode) if (n === this) return true;
    return false;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this.listeners.get(type) || [];
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }
  dispatch(type, ev = {}) {
    ev.type = type;
    ev.target = ev.target || this;
    ev.preventDefault = ev.preventDefault || (() => {});
    const arr = (this.listeners.get(type) || []).slice();
    for (const fn of arr) fn(ev);
    return !ev.defaultPrevented;
  }
  click() { this.dispatch('click'); }
  focus() { this.focused = true; }
  matches(sel) {
    return String(sel).split(',').map((s) => s.trim()).some((s) => {
      if (!s) return false;
      let m;
      if ((m = s.match(/^([a-zA-Z]+)((?:\.[a-zA-Z0-9_-]+)*)$/))) {
        if (this.tagName !== m[1].toUpperCase()) return false;
        return m[2].split('.').filter(Boolean).every((c) => this._classSet.has(c));
      }
      if (s.startsWith('#')) return this.getAttribute('id') === s.slice(1);
      if (s.startsWith('.')) return this._classSet.has(s.slice(1));
      if ((m = s.match(/^([a-zA-Z]+)\[([a-zA-Z-]+)\]$/))) return this.tagName === m[1].toUpperCase() && this.hasAttribute(m[2]);
      return false;
    });
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (c.nodeType === 1) { if (c.matches(sel)) out.push(c); walk(c); }
      }
    };
    walk(this);
    return out;
  }
}

class TextNode extends StubNode {
  constructor(data) { super('#text'); this.nodeType = 3; this.data = String(data); }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}
function makeText(data) { return new TextNode(data); }

export class StubDocument {
  constructor() {
    this.body = new StubNode('body');
    this.documentElement = new StubNode('html');
    this.documentElement.appendChild(this.body);
  }
  createElement(tag) { return new StubNode(tag, 'http://www.w3.org/1999/xhtml'); }
  createElementNS(ns, tag) { return new StubNode(tag, ns); }
  createTextNode(data) { return makeText(data); }
  getElementById(id) { return this.documentElement.querySelector(`#${id}`); }
  querySelector(sel) { return this.documentElement.querySelector(sel); }
  querySelectorAll(sel) { return this.documentElement.querySelectorAll(sel); }
}

export function installDom() {
  const doc = new StubDocument();
  globalThis.document = doc;
  globalThis.Node = StubNode;
  return doc;
}
