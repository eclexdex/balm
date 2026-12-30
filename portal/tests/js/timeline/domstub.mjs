/* Minimal DOM stub for node --test, sufficient for balm.js h()/el/ui and the
 * timeline page. Install with installDom() BEFORE importing page modules. */

export class StubNode {
  constructor() {
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = new Map();
    this.nodeType = 1;
  }
  get firstChild() { return this.childNodes[0] || null; }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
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
    const e = { preventDefault() {}, stopPropagation() {}, target: this, ...ev };
    for (const fn of this.listeners.get(type) || []) fn(e);
    return e;
  }
  focus() { this.focused = true; }
  blur() { this.focused = false; }
  scrollIntoView() { /* no-op */ }
  click() { return this.dispatch('click'); }
  get textContent() {
    return this.childNodes
      .map((c) => (c.nodeType === 3 ? c.textContent : c.textContent))
      .join('');
  }
  set textContent(v) {
    this.childNodes = [];
    if (v !== '') this.appendChild(new StubText(String(v)));
  }
  /* shallow selectors: '#id', '.cls', 'div', '#id .cls' (two-part) */
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
  querySelectorAll(sel) {
    const parts = String(sel).split(/\s+/).filter(Boolean);
    let scope = [this];
    for (const p of parts) {
      const found = [];
      const walk = (n) => {
        for (const c of n.childNodes) {
          if (c.nodeType !== 1) continue;
          if (matchesSel(c, p)) found.push(c);
          walk(c);
        }
      };
      scope.forEach(walk);
      scope = found;
    }
    return scope;
  }
}

class StubText extends StubNode {
  constructor(text) {
    super();
    this.nodeType = 3;
    this._text = String(text);
  }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
}

export class StubElement extends StubNode {
  constructor(tag, ns) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.namespaceURI = ns || null;
    this._attrs = new Map();
    this._classSet = new Set();
    this.value = '';
    this.style = {};
  }
  get attributes() {
    const list = [];
    for (const [k, v] of this._attrs) list.push({ name: k, value: v });
    return list;
  }
  setAttribute(k, v) {
    k = String(k);
    if (k === 'class') {
      this._classSet = new Set(String(v).split(/\s+/).filter(Boolean));
      this._attrs.set('class', String(v));
      return;
    }
    this._attrs.set(k, String(v));
  }
  getAttribute(k) {
    k = String(k);
    if (k === 'class') return this._classSet.size ? [...this._classSet].join(' ') : (this._attrs.get('class') || null);
    return this._attrs.has(k) ? this._attrs.get(k) : null;
  }
  hasAttribute(k) { return k === 'class' ? this._classSet.size > 0 : this._attrs.has(String(k)); }
  removeAttribute(k) { this._classSet.delete(String(k)); this._attrs.delete(String(k)); }
  get classList() {
    const self = this;
    return {
      add(...cs) { cs.forEach((c) => self._classSet.add(c)); },
      remove(...cs) { cs.forEach((c) => self._classSet.delete(c)); },
      contains(c) { return self._classSet.has(c); },
      toggle(c) { self._classSet.has(c) ? self._classSet.delete(c) : self._classSet.add(c); },
    };
  }
  get className() { return this.getAttribute('class') || ''; }
  matches(sel) { return matchesSel(this, sel); }
}

function matchesSel(el, sel) {
  sel = String(sel);
  if (sel.startsWith('#')) return el.getAttribute && el.getAttribute('id') === sel.slice(1);
  if (sel.startsWith('.')) return el.classList ? el.classList.contains(sel.slice(1)) : false;
  return el.tagName === sel.toUpperCase();
}

export function installDom() {
  const document = new (class extends StubNode {
    constructor() {
      super();
      this.body = new StubElement('body');
      this.appendChild(this.body);
      this.head = new StubElement('head');
      this.appendChild(this.head);
    }
    createElement(tag) { return new StubElement(tag); }
    createElementNS(ns, tag) { return new StubElement(tag, ns); }
    createTextNode(text) { return new StubText(text); }
    getElementById(id) { return this.querySelector(`#${id}`); }
  })();
  globalThis.document = document;
  globalThis.Node = StubNode;
  globalThis.Element = StubElement;
  return document;
}
