/* ERRATA E10 brand-law guard. Enforces on any tree root:
 *  1. Original V4 prefix is BYTE-IDENTICAL to reference/design/v4.css;
 *     the explicitly approved named BRAND-CARDS-A append is separately hash-pinned.
 *  2. app.html and login.html link v4.css BEFORE balm.css.
 *  3. balm.css never redefines a V4 custom property (--token).
 *  4. balm.css never restates a v4.css selector — except a documented
 *     COMPLEMENT_ALLOWLIST of selectors where balm.css may only add
 *     properties v4.css does NOT declare on that selector (complements,
 *     never overrides). Anything else is a violation.
 * checkV4Brand(root) throws on the first class of problems (all collected).
 * Used by v4brand.test.mjs (pristine tree) and v4brand.mutants.test.mjs
 * (mutated private copies under tmp/LOOK-FIX2/mutants). */
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');
export const REFERENCE_V4 = 'reference/design/v4.css';
// Reviewed approved exception, not permission for arbitrary rules inside a comment wrapper.
// Release artwork names differ only in comments; pin the complete distributed append.
export const APPROVED_BRAND_APPEND_SHA256 = '1653d27e8e17c50db577d04e5be851b23d22ec5b0c76e5df7872c4e396d1901d';
export const FIXTURE_FILES = [
  'static/kit/v4.css',
  'static/kit/balm.css',
  'static/shell/app.html',
  'static/shell/login.html',
];

/* balm.css selectors that are allowed to CO-EXIST with a v4.css selector of
 * the same name, because they only add properties v4.css never declares there
 * (checked mechanically below). Keep this list empty if you can. */
export const COMPLEMENT_ALLOWLIST = new Set([':root', '.panel']);

/** Minimal rule parser: ignores comments, at-rule preambles (@media blocks are
 * transparent — inner rules are returned with their own selectors). */
export function parseRules(css) {
  const src = css.replace(/\/\*[\s\S]*?\*\//g, '');
  const rules = [];
  const stack = [];
  let buf = '';
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (ch === '{') {
      stack.push(buf.trim());
      buf = '';
    } else if (ch === '}') {
      const sel = stack.pop() || '';
      const body = buf;
      buf = '';
      const insideKeyframes = stack.some((s) => s.startsWith('@keyframes'));
      if (sel && !sel.startsWith('@') && !insideKeyframes && body.includes(':')) {
        const props = new Set();
        for (const decl of body.split(';')) {
          const m = /^\s*([-a-zA-Z]+)\s*:/.exec(decl);
          if (m) props.add(m[1].toLowerCase());
        }
        for (const one of sel.split(',')) {
          const s = one.replace(/\s+/g, ' ').trim();
          if (s) rules.push({ selector: s, props });
        }
      }
    } else {
      buf += ch;
    }
  }
  return rules;
}

/** All custom property NAMES declared anywhere (`--x:`), not referenced. */
export function customPropNames(css) {
  const names = new Set();
  const re = /(--[a-zA-Z0-9-]+)\s*:/g;
  let m;
  while ((m = re.exec(css))) names.add(m[1]);
  return names;
}

export function checkV4Brand(root) {
  const read = (p) => readFileSync(join(root, p), 'utf8');
  const reference = read(REFERENCE_V4);
  const v4 = read('static/kit/v4.css');
  const balm = read('static/kit/balm.css');
  const appHtml = read('static/shell/app.html');
  const loginHtml = read('static/shell/login.html');
  const problems = [];

  /* 0. the reference itself is the approved V4 stylesheet (sanity). */
  if (!reference.includes('.brand .mark') || !reference.includes('--resin-solid')) {
    problems.push('reference/design/v4.css does not look like the approved V4 stylesheet');
  }

  /* 1. Preserve EVERY original byte; permit only the reviewed named append.
   * This tightens the supplied append-aware patch: marker wrapping alone cannot
   * authorize hidden overrides or silently remove the required brand extension. */
  const referenceBytes = readFileSync(join(root, REFERENCE_V4));
  const v4Bytes = readFileSync(join(root, 'static/kit/v4.css'));
  if (!v4Bytes.subarray(0, referenceBytes.length).equals(referenceBytes)) {
    problems.push('static/kit/v4.css original prefix is NOT byte-identical to reference/design/v4.css');
  }
  const appendBytes = v4Bytes.subarray(referenceBytes.length);
  const brandAppend = appendBytes.toString('utf8').trim();
  if (!(brandAppend.startsWith('/* =====================================================================\n   BRAND-CARDS-A · BALM Brand (append-only brand layer)') &&
        brandAppend.endsWith('/* END BRAND-CARDS-A */'))) {
    problems.push('static/kit/v4.css has a missing or unapproved append block');
  }
  if (createHash('sha256').update(appendBytes).digest('hex') !== APPROVED_BRAND_APPEND_SHA256) {
    problems.push('static/kit/v4.css approved BRAND-CARDS-A append bytes changed');
  }

  /* 2. load order: v4 first on every page. */
  for (const [name, src] of [['app.html', appHtml], ['login.html', loginHtml]]) {
    const iv = src.indexOf('/static/kit/v4.css');
    const ib = src.indexOf('/static/kit/balm.css');
    if (iv < 0 || ib < 0) problems.push(`${name}: both v4.css and balm.css must be linked`);
    else if (iv > ib) problems.push(`${name}: v4.css must load before balm.css (E10)`);
  }

  /* 3. no V4 custom property is redefined in balm.css. */
  const v4Tokens = customPropNames(v4);
  const balmTokens = customPropNames(balm);
  for (const t of balmTokens) {
    if (v4Tokens.has(t)) problems.push(`balm.css redefines V4 token ${t}`);
  }

  /* 4. no selector restated (allowlisted complements must keep disjoint props). */
  const v4Props = new Map();
  for (const r of parseRules(v4)) {
    const prev = v4Props.get(r.selector) || new Set();
    for (const p of r.props) prev.add(p);
    v4Props.set(r.selector, prev);
  }
  for (const r of parseRules(balm)) {
    const theirs = v4Props.get(r.selector);
    if (!theirs) continue;
    if (!COMPLEMENT_ALLOWLIST.has(r.selector)) {
      problems.push(`balm.css restates V4 selector "${r.selector}" (V4 owns it)`);
      continue;
    }
    for (const p of r.props) {
      if (theirs.has(p)) problems.push(`balm.css overrides V4 declaration "${p}" on allowlisted selector "${r.selector}"`);
    }
  }

  if (problems.length) {
    const e = new Error('v4brand: ' + problems.join(' | '));
    e.problems = problems;
    throw e;
  }
  return true;
}
