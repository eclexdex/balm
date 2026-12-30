/* Actual kit DOM and event handlers, strict insertion; no registered tests. */
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { installDom, StubNode } from '../kit/domstub.mjs';

// Browser-root imports in the real shell resolve to this candidate's actual
// files, not a rewritten module or a fake Home page.
registerHooks({
  resolve(specifier, context, next) {
    if (specifier.startsWith('/static/')) return next(new URL(`../../../${specifier.slice(1)}`, import.meta.url).href, context);
    return next(specifier, context);
  },
});

export function installCatalogDom() {
  const doc = installDom();
  doc.head = doc.createElement('head');
  doc.documentElement.insertBefore(doc.head, doc.body);
  doc.addEventListener = () => {};
  globalThis.Element = StubNode;
  globalThis.window = { addEventListener() {}, location: { assign() { throw new Error('Unexpected redirect'); } } };
  globalThis.location = { pathname: '/home', search: '', assign: window.location.assign };
  globalThis.history = { pushState() {}, replaceState() {} };
  return doc;
}

export async function emitClick(node) {
  assert.ok(node, 'required real UI control is present');
  assert.equal(node.hasAttribute('disabled'), false, 'control is enabled');
  const event = { target: node, button: 0, preventDefault() {} };
  for (const listener of node.listeners.get('click') || []) await listener.call(node, event);
}

export function button(root, text) {
  return root.querySelectorAll('button').find((node) => node.textContent === text) || null;
}

export function labelled(root, label) {
  return root.querySelectorAll('button').find((node) => node.getAttribute('aria-label') === label) || null;
}

export const shownKinds = (root) => root.querySelectorAll('article.tile').map((node) => node.getAttribute('data-kind'));

export async function flush() {
  for (let i = 0; i < 12; i++) await new Promise((resolve) => setImmediate(resolve));
}

export function response(data, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => ({ ok: true, data }) };
}
