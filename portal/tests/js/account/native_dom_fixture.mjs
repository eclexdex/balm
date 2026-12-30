/* Faithful observed native dirty-checked boundary; no registered tests. */
import { installDom } from './dom.mjs';

export function installNativeDom() {
  const doc = installDom();
  const createElement = doc.createElement.bind(doc);
  doc.createElement = (tag) => {
    const node = createElement(tag);
    const matches = node.matches.bind(node);
    // Keep the shared strict Node insertion/selector machinery; add the simple
    // equality selector used by the real consent readback loop.
    node.matches = (selector) => {
      const match = String(selector).match(/^([A-Za-z]+)?\[([\w-]+)="([^"]*)"\]$/);
      if (!match) return matches(selector);
      return (!match[1] || node.tagName === match[1].toUpperCase())
        && node.getAttribute(match[2]) === match[3];
    };
    const dataAttr = (key) => 'data-' + String(key).replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());
    node.dataset = new Proxy({}, {
      get: (_, key) => node.getAttribute(dataAttr(key)) ?? undefined,
      set: (_, key, value) => { node.setAttribute(dataAttr(key), String(value)); return true; },
    });
    if (node.tagName === 'INPUT') {
      let checked = false;
      let dirty = false;
      let value;
      const setAttribute = node.setAttribute.bind(node);
      const removeAttribute = node.removeAttribute.bind(node);
      Object.defineProperties(node, {
        checked: {
          get: () => checked,
          set: (next) => { checked = Boolean(next); dirty = true; },
        },
        defaultChecked: {
          get: () => node.hasAttribute('checked'),
          set: (next) => { if (next) node.setAttribute('checked', ''); else node.removeAttribute('checked'); },
        },
        value: {
          get: () => value ?? node.getAttribute('value') ?? '',
          set: (next) => { value = String(next); },
        },
      });
      node.setAttribute = (name, next) => {
        setAttribute(name, next);
        if (name === 'checked' && !dirty) checked = true;
      };
      node.removeAttribute = (name) => {
        removeAttribute(name);
        if (name === 'checked' && !dirty) checked = false;
      };
    }
    return node;
  };
  return doc;
}

export function emit(node, type) {
  const event = { type, target: node, preventDefault() {} };
  return Promise.all((node.listeners.get(type) || []).map((listener) => listener.call(node, event)));
}
export function nativeChange(box, next) {
  box.checked = next; // native activation changes the live property before change
  return emit(box, 'change'); // deliberately DO NOT mirror the default attribute
}
