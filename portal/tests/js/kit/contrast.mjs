/* WCAG AA contrast audit for balm.css tokens. Parses static/kit/balm.css, converts
 * oklch -> sRGB, computes contrast ratios. Runnable: node tests/js/kit/contrast.mjs
 * (prints the table); the AA assertions live in contrast.test.mjs. */
import { readFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { join } from 'node:path';

const CSS_PATH = join(fileURLToPath(import.meta.url), '..', '..', '..', '..', 'static', 'kit', 'v4.css');

/* ---- oklch -> sRGB (Björn Ottosson's OKLab) ---- */
export function oklchToRgb(L, C, Hdeg) {
  const h = (Hdeg * Math.PI) / 180;
  const a = C * Math.cos(h), b = C * Math.sin(h);
  const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
  const m = L - 0.1055613458 * a - 0.0638541728 * b;
  const s = L - 0.0894841775 * a - 1.291485548 * b;
  const l = l_ ** 3, mm = m ** 3, ss = s ** 3;
  const lr = 4.0767416621 * l - 3.3077115913 * mm + 0.2309699292 * ss;
  const lg = -1.2684380046 * l + 2.6097574011 * mm - 0.3413193965 * ss;
  const lb = -0.0041960863 * l - 0.7034186147 * mm + 1.707614701 * ss;
  const enc = (c) => Math.min(1, Math.max(0, c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055));
  return [enc(lr), enc(lg), enc(lb)];
}

export function relLuminance([r, g, b]) {
  const lin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

export function contrast(fg, bg) {
  const l1 = relLuminance(oklchToRgb(...fg));
  const l2 = relLuminance(oklchToRgb(...bg));
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1];
  return (hi + 0.05) / (lo + 0.05);
}

/* ---- parse tokens out of the stylesheet ---- */
export function parseTokens(css) {
  const themes = { light: '', dark: '' };
  const grab = (block) => {
    const toks = {};
    const re = /--([a-z0-9-]+)\s*:\s*oklch\(([^)]+)\)/g;
    let m;
    while ((m = re.exec(block))) {
      const parts = m[2].split(/[\s/]+/).filter((x) => x !== '' && x !== 'none');
      if (parts.length < 3 || m[2].includes('/')) continue; // skip alpha (scrim)
      toks[m[1]] = [Number(parts[0]), Number(parts[1]), Number(parts[2])];
    }
    return toks;
  };
  const lightStart = css.indexOf(':root, [data-theme="light"]');
  const darkStart = css.indexOf('[data-theme="dark"]');
  if (lightStart < 0 || darkStart < 0) throw new Error('theme blocks not found in balm.css');
  themes.light = grab(css.slice(lightStart, darkStart));
  themes.dark = grab(css.slice(darkStart, css.indexOf('}', css.indexOf('--run-solid', darkStart)) + 1));
  return themes;
}

/* fg/bg token pairs that carry text (AA >= 4.5 for normal text). ERRATA E10:
 * tokens live in static/kit/v4.css (byte-copy of reference/design/v4.css);
 * balm.css only adds portal layout on top. */
export const PAIRS = [
  ['body text', 'ink', 'surface'],
  ['strong text', 'ink-strong', 'surface'],
  ['muted text', 'muted', 'surface'],
  ['muted on card', 'muted', 'raised'],
  ['muted on sunken (empty state)', 'muted', 'sunken'],
  ['link / run text', 'run-fg', 'surface'],
  ['badge pass', 'pass-fg', 'pass-tint'],
  ['badge hold', 'hold-fg', 'hold-tint'],
  ['badge fail', 'fail-fg', 'fail-tint'],
  ['badge run', 'run-fg', 'run-tint'],
  ['btn-primary label', 'resin-on', 'resin-solid'],
  ['btn-danger label', 'fail-fg', 'fail-tint'],
  ['ai-draft flag', 'resin-fg', 'resin-tint'],
  ['toast text (V4 .toast: surface on ink-strong)', 'surface', 'ink-strong'],
  ['table header', 'muted', 'surface'],
  ['input text', 'ink', 'raised'],
];

export async function audit() {
  const css = await readFile(CSS_PATH, 'utf8');
  const themes = parseTokens(css);
  const rows = [];
  for (const theme of ['light', 'dark']) {
    for (const [name, fg, bg] of PAIRS) {
      if (!themes[theme][fg] || !themes[theme][bg]) throw new Error(`missing token ${fg} or ${bg} in ${theme}`);
      const ratio = contrast(themes[theme][fg], themes[theme][bg]);
      rows.push({ theme, name, fg, bg, ratio, aa: ratio >= 4.5 });
    }
  }
  return rows;
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  audit().then((rows) => {
    console.log('WCAG AA contrast audit — static/kit/v4.css (threshold 4.5:1 for text)');
    console.log('theme  pair                                   ratio   AA');
    for (const r of rows) {
      console.log(`${r.theme.padEnd(6)} ${r.name.padEnd(38)} ${r.ratio.toFixed(2).padStart(5)}   ${r.aa ? 'PASS' : 'FAIL'}`);
    }
    const fails = rows.filter((r) => !r.aa);
    console.log(fails.length === 0 ? 'All pairs pass AA.' : `${fails.length} pair(s) FAIL.`);
    process.exitCode = fails.length === 0 ? 0 : 1;
  });
}
