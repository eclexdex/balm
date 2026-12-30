/* The chat helper, fix round E41, after the review of the first fix: a toast stays readable
 * while the helper panel is open. Nothing about the styles is copied here: the test reads
 * the style sheets the app loads (app.html, then the one the helper adds), applies their
 * rules to the two real elements (the kit's toast region, the mounted helper) the way a
 * browser does (specificity, then order, inside the media queries that hold at a given
 * width), and compares what comes out. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from '../kit/domstub.mjs';

const STATIC = new URL('../../../static/', import.meta.url);
const readStatic = (href) => readFileSync(new URL(href.replace(/^\/static\//, ''), STATIC), 'utf8');

/* ---------- a small reader for the sheets ---------- */
/** Every style rule of a sheet, in order: {selectors, decls, media: [the @media it sits in]}. */
function rulesOf(css) {
  const out = [];
  const walk = (src, media) => {
    let i = 0;
    while (i < src.length) {
      const open = src.indexOf('{', i);
      if (open < 0) break;
      let depth = 1;
      let j = open + 1;
      while (j < src.length && depth) { if (src[j] === '{') depth += 1; else if (src[j] === '}') depth -= 1; j += 1; }
      const head = src.slice(i, open).split(';').pop().trim();
      const body = src.slice(open + 1, j - 1);
      if (/^@(media|supports|layer)\b/.test(head)) walk(body, /^@media\b/.test(head) ? [...media, head.slice(6).trim()] : media);
      else if (!head.startsWith('@')) {
        const decls = [];
        for (const d of body.split(';')) {
          const at = d.indexOf(':');
          if (at > 0) decls.push({ prop: d.slice(0, at).trim().toLowerCase(), value: d.slice(at + 1).replace(/!important/i, '').trim(), important: /!important/i.test(d) });
        }
        out.push({ selectors: head.split(',').map((s) => s.trim()).filter(Boolean), decls, media });
      }
      i = j;
    }
  };
  walk(css.replace(/\/\*[\s\S]*?\*\//g, ''), []);
  return out;
}

/** Does this @media hold on a screen `width` px wide? Throws on a query it cannot read. */
function mediaHolds(query, width) {
  return query.split(',').some((alt) => alt.trim().split(/\s+and\s+/).every((part) => {
    const p = part.trim().toLowerCase();
    if (p === 'screen' || p === 'all') return true;
    if (p === 'print') return false;
    let m = p.match(/^\(\s*(min|max)-width\s*:\s*(\d+(?:\.\d+)?)px\s*\)$/);
    if (m) return m[1] === 'min' ? width >= Number(m[2]) : width <= Number(m[2]);
    m = p.match(/^\(\s*prefers-reduced-motion\s*:\s*(reduce|no-preference)\s*\)$/);
    if (m) return m[1] === 'no-preference';
    m = p.match(/^\(\s*(hover|pointer|prefers-color-scheme|prefers-contrast|forced-colors|orientation)\s*:[^)]*\)$/);
    if (m) return false;
    throw new Error(`a media query this test cannot read: ${query}`);
  }));
}

const COMPOUND = /^(?:\*|[a-zA-Z][a-zA-Z0-9]*)?(?:#[\w-]+)?(?:\.[\w-]+)*(?:\[[a-zA-Z-]+\])?$/;

/** [ids, classes and attributes, tags] of a selector this reader knows, or null when a part
 *  of it is something else (a pseudo-class, :has(), a sibling): such a rule is never applied. */
function specificity(selector) {
  const parts = selector.replace(/\s*>\s*/g, ' > ').split(/\s+/).filter(Boolean);
  const spec = [0, 0, 0];
  for (const part of parts) {
    if (part === '>') continue;
    if (!COMPOUND.test(part)) return null;
    spec[0] += (part.match(/#/g) || []).length;
    spec[1] += (part.match(/\.|\[/g) || []).length;
    spec[2] += /^[a-zA-Z]/.test(part) ? 1 : 0;
  }
  return spec;
}

/** Does the selector (compounds joined by a space or ">") pick this node? */
function picks(selector, node) {
  const parts = selector.replace(/\s*>\s*/g, ' > ').split(/\s+/).filter(Boolean);
  const at = (n, i) => {
    if (!n || n.nodeType !== 1 || !n.matches(parts[i])) return false;
    if (i === 0) return true;
    if (parts[i - 1] === '>') return at(n.parentNode, i - 2);
    for (let a = n.parentNode; a; a = a.parentNode) if (at(a, i - 1)) return true;
    return false;
  };
  return at(node, parts.length - 1);
}

/** A rule for a passing state (the pointer over it, the keyboard on it): not the element at rest. */
const STATE = /:(?:hover|focus|focus-visible|focus-within|active)\b/;

/** `a` wins over `b`: !important, then specificity, then the later rule. */
function beats(a, b) {
  for (let i = 0; i < a.length; i += 1) if (a[i] !== b[i]) return a[i] > b[i];
  return true;
}

/** The value each property ends up with on `node` at rest, on a screen `width` px wide. A
 *  rule about the element that this reader cannot apply stops the test. */
function styleOf(node, sheets, width, own) {
  const won = new Map();
  let order = 0;
  for (const rule of sheets.flatMap(rulesOf)) {
    for (const selector of rule.selectors) {
      order += 1;
      if (STATE.test(selector)) continue;
      const spec = specificity(selector);
      if (spec === null) {
        assert.ok(!own.test(selector.split(/[\s>]+/).pop()), `a rule for this element that the test cannot apply: ${selector}`);
        continue;
      }
      if (!picks(selector, node) || !rule.media.every((q) => mediaHolds(q, width))) continue;
      for (const d of rule.decls) {
        const rank = [d.important ? 1 : 0, ...spec, order];
        if (!won.has(d.prop) || beats(rank, won.get(d.prop).rank)) won.set(d.prop, { value: d.value, rank });
      }
    }
  }
  return Object.fromEntries([...won].map(([prop, v]) => [prop, v.value]));
}

const px = (value, what) => {
  const m = String(value).match(/^(-?\d+(?:\.\d+)?)px$/);
  assert.ok(m, `${what} is a length in px (got ${value})`);
  return Number(m[1]);
};

/* ---------- the two real elements, with the sheets the app really loads ---------- */
async function page() {
  const doc = installDom();
  doc.head = doc.createElement('head');
  doc.documentElement.insertBefore(doc.head, doc.body);
  const kit = await import('../../../static/kit/balm.js');
  const { mountHelper } = await import('../../../static/shell/helper.js');
  const helper = mountHelper({ doc, api: async () => ({ requests: [], unread: 0, threads: [] }), getPage: () => ({ path: '/home', title: 'Home' }) });
  const toast = kit.toast('That did not work', 'fail');
  const hrefs = [...readStatic('/static/shell/app.html').matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map((m) => m[1]);
  const added = doc.head.children.filter((n) => n.getAttribute('rel') === 'stylesheet').map((n) => n.getAttribute('href'));
  return { doc, helper, toast, region: doc.querySelector('.toast-region'), hrefs: [...hrefs, ...added] };
}

const WIDTHS = [320, 375, 480, 481, 768, 1024, 1280, 1920];
const OWN_REGION = /toast-region/;
const OWN_HELPER = /balm-helper/;

test('a toast is drawn over the open helper panel, not behind it, at every width', async () => {
  const { doc, helper, toast, region, hrefs } = await page();
  try {
    assert.ok(hrefs.includes('/static/kit/balm.css') && hrefs.includes('/static/shell/helper.css'), `the sheets read: ${hrefs.join(', ')}`);
    const sheets = hrefs.map(readStatic);
    // both hang on <body>, so their own z-index values are what decides which is on top
    assert.equal(region.parentNode, doc.body);
    assert.equal(helper.root.parentNode, doc.body);
    for (const state of ['closed', 'open']) {
      if (state === 'open') helper.open();
      assert.equal(helper.root.classList.contains('is-open'), state === 'open');
      for (const width of WIDTHS) {
        const where = `(${state}, ${width}px wide)`;
        const toastStyle = styleOf(region, sheets, width, OWN_REGION);
        const helperStyle = styleOf(helper.root, sheets, width, OWN_HELPER);
        assert.equal(toastStyle.position, 'fixed', `the toast region is fixed ${where}`);
        assert.equal(helperStyle.position, 'fixed', `the helper is fixed ${where}`);
        const toastZ = Number(toastStyle['z-index']);
        const helperZ = Number(helperStyle['z-index']);
        assert.ok(Number.isInteger(toastZ) && Number.isInteger(helperZ), `both have a z-index ${where}: ${toastStyle['z-index']}, ${helperStyle['z-index']}`);
        assert.ok(toastZ > helperZ, `a toast (z-index ${toastZ}) is above the helper and its open panel (z-index ${helperZ}) ${where}`);
      }
    }
  } finally {
    toast.close();
  }
});

test('the toasts still clear the round button, by the values the sheets really give', async () => {
  const { helper, toast, region, hrefs } = await page();
  try {
    const sheets = hrefs.map(readStatic);
    const fab = helper.root.querySelector('.helper-fab');
    assert.ok(fab, 'the round button is in the helper');
    for (const width of WIDTHS) {
      const toastStyle = styleOf(region, sheets, width, OWN_REGION);
      const helperStyle = styleOf(helper.root, sheets, width, OWN_HELPER);
      const fabStyle = styleOf(fab, sheets, width, /helper-fab/);
      const top = px(helperStyle.bottom, 'the helper’s bottom') + px(fabStyle.height, 'the button’s height');
      assert.ok(px(toastStyle.bottom, 'the toast region’s bottom') >= top + 8, `toasts start above the button (${width}px wide)`);
    }
  } finally {
    toast.close();
  }
});

test('the reader itself: order, specificity and media queries decide as in a browser', () => {
  const doc = installDom();
  const el = doc.createElement('div');
  el.setAttribute('class', 'toast-region');
  doc.body.appendChild(el);
  const css = ['.toast-region { z-index: 75; bottom: 18px; }', 'body .toast-region { bottom: 88px; } @media (max-width: 480px) { .toast-region { z-index: 5; } }'];
  assert.deepEqual(styleOf(el, css, 1280, OWN_REGION), { 'z-index': '75', bottom: '88px' });
  assert.deepEqual(styleOf(el, css, 375, OWN_REGION), { 'z-index': '5', bottom: '88px' });
  assert.deepEqual(styleOf(el, [...css, '.toast-region { bottom: 1px !important; }'], 1280, OWN_REGION), { 'z-index': '75', bottom: '1px' });
  assert.throws(() => styleOf(el, ['.toast-region:not(.x) { z-index: 1; }'], 1280, OWN_REGION), /cannot apply/);
});
