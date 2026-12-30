/* Minimal DOM stub for node --test. Supports the subset of DOM API the kit uses:
 * createElement/createElementNS/createTextNode, setAttribute, appendChild, textContent,
 * classList, addEventListener + dispatch, focus, dialog showModal/close, querySelector by
 * simple selectors ('.cls', '#id', 'a,button', 'a[data-nav]', '.grow'). Install with
 * installDom() BEFORE calling kit functions (module import needs no DOM).
 *
 * Browser-strict insertion (F-LOOK-1 follow-up): appendChild/insertBefore THROW TypeError
 * on any non-Node argument (null, undefined, strings, numbers — exactly like a real DOM,
 * where `el.appendChild(null)` kills the page). append/replaceChildren accept Node or
 * string (browser behaviour) but THROW on null/undefined/other non-Nodes, so the silent
 * null-swallowing that hid F-LOOK-1 can never pass these tests again. */

/** Browser-like TypeError for a bad insertion argument. */
function nodeTypeError(method, arg) {
  const shown = arg === null ? 'null' : arg === undefined ? 'undefined' : typeof arg;
  return new TypeError(
    `Failed to execute '${method}' on 'Node': parameter 1 is not of type 'Node'. (got ${shown})`,
  );
}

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
    this.open = false;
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
    if (!(node instanceof StubNode)) throw nodeTypeError('appendChild', node);
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }
  insertBefore(node, ref) {
    if (!(node instanceof StubNode)) throw nodeTypeError('insertBefore', node);
    if (ref === null || ref === undefined) return this.appendChild(node);
    if (!(ref instanceof StubNode)) throw nodeTypeError('insertBefore', ref);
    const i = this.childNodes.indexOf(ref);
    if (i < 0) {
      throw new Error(
        "Failed to execute 'insertBefore' on 'Node': The node before which the new node is to be inserted is not a child of this node.",
      );
    }
    if (node.parentNode) node.parentNode.removeChild(node);
    node.parentNode = this;
    this.childNodes.splice(i, 0, node);
    return node;
  }
  /** ParentNode.append: accepts Node or string (browser behaviour); throws on anything else. */
  append(...args) {
    for (const a of args) {
      if (a instanceof StubNode) this.appendChild(a);
      else if (typeof a === 'string') this.appendChild(makeText(a));
      else throw nodeTypeError('append', a);
    }
  }
  /** ParentNode.replaceChildren: accepts Node or string; throws on anything else. */
  replaceChildren(...args) {
    const nodes = args.map((a) => {
      if (a instanceof StubNode) return a;
      if (typeof a === 'string') return makeText(a);
      throw nodeTypeError('replaceChildren', a);
    });
    while (this.firstChild) this.removeChild(this.firstChild);
    for (const n of nodes) this.appendChild(n);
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
  showModal() { this.open = true; if (this.parentNode) this.parentNode.dispatch ? null : null; }
  close() { this.open = false; this.dispatch('close'); }
  /* tiny selector engine: comma groups of compounds like 'tag', '.cls', '#id',
   * 'tag.cls1.cls2', '.cls1.cls2', 'tag[attr]', '*' */
  matches(sel) {
    return String(sel).split(',').map((s) => s.trim()).some((s) => {
      if (!s || s === '*') return s === '*';
      let rest = s;
      let tag = null, id = null;
      const m = rest.match(/^([a-zA-Z][a-zA-Z0-9]*)/);
      if (m) { tag = m[1].toUpperCase(); rest = rest.slice(m[1].length); }
      if (rest.startsWith('#')) {
        const mm = rest.match(/^#([A-Za-z0-9_-]+)/);
        if (!mm) return false;
        id = mm[1]; rest = rest.slice(mm[0].length);
      }
      const attr = rest.match(/\[([a-zA-Z-]+)\]$/);
      if (attr) rest = rest.slice(0, attr.index);
      if (rest !== '' && !/^(?:\.[A-Za-z0-9_-]+)+$/.test(rest)) return false;
      if (tag && this.tagName !== tag) return false;
      if (id && this.getAttribute('id') !== id) return false;
      if (attr && !this.hasAttribute(attr[1])) return false;
      return rest.split('.').filter(Boolean).every((c) => this._classSet.has(c));
    });
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    /* descendant selectors: 'A B C' -> node matches C and ancestors match B, A in order */
    const matchesChain = (node, parts) => {
      if (!node.matches(parts[parts.length - 1])) return false;
      if (parts.length === 1) return true;
      let rest = parts.slice(0, -1);
      for (let a = node.parentNode; a && a.nodeType === 1; a = a.parentNode) {
        if (matchesChain(a, rest)) return true;
      }
      return false;
    };
    const parts = String(sel).split(/\s+/).filter(Boolean);
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (c.nodeType === 1) {
          if (matchesChain(c, parts)) out.push(c);
          walk(c);
        }
      }
    };
    walk(this);
    return out;
  }
  closest(sel) {
    for (let n = this; n; n = n.parentNode) if (n.nodeType === 1 && n.matches && n.matches(sel)) return n;
    return null;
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
  adoptNode(n) { return n; }
  importNode(n) { return n; }
}

export function installDom() {
  const doc = new StubDocument();
  globalThis.document = doc;
  globalThis.Node = StubNode;
  globalThis.TextNodeClass = TextNode;
  return doc;
}
