/* LOOK-FIX source pins for F-LOOK-2..6 — regression guards for the fixed brand mark,
 * login layout/alignment/targets, Edit-cards affordance and the forgot-password line.
 * checkUifix(root) throws on the first violated invariant; used by uifix.test.mjs on the
 * pristine tree and by uifix.mutants.test.mjs on mutated private copies. */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

export const FIXTURE_FILES = [
  'static/kit/icons.svg',
  'static/kit/balm.css',
  'static/kit/v4.css',
  'static/shell/login.html',
  'static/shell/app.html',
  'static/shell/login.js',
  'static/shell/app.js',
  'static/shell/home.js',
];

export function checkUifix(root) {
  const read = (p) => readFileSync(join(root, p), 'utf8');
  const icons = read('static/kit/icons.svg');
  const css = read('static/kit/balm.css');
  const v4 = read('static/kit/v4.css');
  const appHtml = read('static/shell/app.html');
  const loginHtml = read('static/shell/login.html');
  const login = read('static/shell/login.js');
  const app = read('static/shell/app.js');
  const home = read('static/shell/home.js');
  const problems = [];

  /* ERRATA E10: v4.css is the verbatim brand stylesheet and loads FIRST. */
  if (!/\.brand \.mark \{ width: 30px; height: 30px;/.test(v4)) problems.push('v4.css: .brand .mark 30px rule missing — is v4.css still the verbatim copy?');
  for (const [name, src] of [['app.html', appHtml], ['login.html', loginHtml]]) {
    const iv = src.indexOf('/static/kit/v4.css'), ib = src.indexOf('/static/kit/balm.css');
    if (iv < 0 || ib < 0 || iv > ib) problems.push(`${name}: v4.css must be linked before balm.css (E10)`);
  }

  /* F-LOOK-2: #i-mark is the approved V4 mark (reference/design/V4-merged.html):
   * 32x32, ring stroked currentColor + droplet filled currentColor — self-contained
   * colors so it can never degrade to the old invisible-stroke grey hexagon. */
  const sym = /<symbol id="i-mark"[\s\S]*?<\/symbol>/.exec(icons);
  if (!sym) problems.push('icons.svg: #i-mark symbol missing');
  else {
    if (!sym[0].includes('viewBox="0 0 32 32"')) problems.push('i-mark: viewBox must be 0 0 32 32 (V4 grid)');
    if (!/circle[^>]*r="14\.5"/.test(sym[0]) || !/circle[^>]*stroke="currentColor"/.test(sym[0])) problems.push('i-mark: V4 ring must be a stroked circle (stroke="currentColor")');
    if (!/path[^>]*fill="currentColor"/.test(sym[0])) problems.push('i-mark: droplet must carry fill="currentColor"');
    if (/fill-opacity/.test(sym[0])) problems.push('i-mark: old ghost-hexagon remnant (fill-opacity) present');
  }
  for (const [name, src] of [['login.js', login], ['app.js', app]]) {
    if (!src.includes("viewBox: '0 0 32 32'")) problems.push(`${name}: brand mark svg must use the 32x32 V4 viewBox`);
  }

  /* F-LOOK-3: login lockup + alignment — sized mark, left-aligned headings (CSS pins). */
  if (!/\.login-brand \.mark \{ width: 30px; height: 30px;/.test(css)) problems.push('balm.css: .login-brand .mark must be sized 30px');
  if (/\.login-card h1[^}]*text-align: center/.test(css)) problems.push('balm.css: login h1 must not be center-aligned against a left form');
  if (/\.login-brand[^}]*justify-content: center/.test(css)) problems.push('balm.css: login brand lockup must not be centered');

  /* F-LOOK-4: no focus-ring overlap between stacked fields; 44px login targets. */
  if (!/\.login-card form \{ display: flex; flex-direction: column; gap: var\(--sp-4\); \}/.test(css)) problems.push('balm.css: login form needs a vertical gap >= focus-ring extent (4px)');
  if (!/\.login-card \.btn \{ min-height: 44px; \}/.test(css)) problems.push('balm.css: login buttons must have 44px min-height');

  /* F-LOOK-5: top-bar targets + Edit cards affordance. */
  if (!/\.top \.btn \{ min-height: 44px; \}/.test(css)) problems.push('balm.css: phone top-bar buttons must be 44px');
  if (!/\.page-head \.btn, \.editbar \.btn \{ min-height: 44px; \}/.test(css)) problems.push('balm.css: phone Edit-cards/save/cancel targets must be 44px');
  if (!home.includes("icon('settings'), editLabel")) problems.push('home.js: Edit cards must be a real button affordance (icon + label), not bare text');
  if (/\(class: 'btn btn-quiet',[^)]*'aria-pressed'/.test(home)) problems.push('home.js: Edit cards regressed to the quiet bare-text style');

  /* F-LOOK-6: the exact forgot-password line, plain text, no link. */
  if (!login.includes("'Forgot your password? Ask your administrator for a reset link.'")) problems.push('login.js: forgot-password line missing or altered');
  if (!login.includes("h('p', { class: 'login-help muted' }, 'Forgot your password?")) problems.push('login.js: forgot-password line must be a plain <p>, not a link');

  if (problems.length) {
    const e = new Error('uifix: ' + problems.join(' | '));
    e.problems = problems;
    throw e;
  }
  return true;
}
