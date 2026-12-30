/* LOOK-FIX2 mutation kit (CONTRACT §11) for the E10 brand-law guards: each
 * mutant breaks one E10 invariant on a PRIVATE COPY under tmp/LOOK-FIX2/mutants
 * (never in place) and must be killed by checkV4Brand(). The reference file is
 * always read from the pristine ROOT, so a mutated v4.css cannot hide.
 * Run: node --test tests/js/kit/v4brand.mutants.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, rmSync, writeFileSync, readFileSync, cpSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { checkV4Brand, FIXTURE_FILES, ROOT } from './v4brand.mjs';

const TMP = join(ROOT, 'tmp', 'PROD-ONB-SOL', 'v4-mutants');

function writeMutantTree(id, mutations) {
  const dir = join(TMP, id);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(join(dir, 'static', 'kit'), { recursive: true });
  mkdirSync(join(dir, 'static', 'shell'), { recursive: true });
  mkdirSync(join(dir, 'reference', 'design'), { recursive: true });
  cpSync(join(ROOT, 'reference/design/v4.css'), join(dir, 'reference/design/v4.css'));
  for (const f of FIXTURE_FILES) cpSync(join(ROOT, f), join(dir, f));
  for (const [file, find, replace] of mutations) {
    const p = join(dir, file);
    const src = readFileSync(p, 'utf8');
    const mutated = src.replace(find, replace);
    if (mutated === src) throw new Error(`mutant ${id}: pattern not found in ${file} — guard moved?`);
    writeFileSync(p, mutated);
  }
  return dir;
}

const MUTANTS = [
  {
    id: 'VB1-v4-css-tweaked-in-place',
    mutations: [['static/kit/v4.css', '--top-h: 56px;', '--top-h: 57px;']],
  },
  {
    id: 'VB2-load-order-swapped',
    mutations: [['static/shell/app.html',
      '<link rel="stylesheet" href="/static/kit/v4.css">\n  <link rel="stylesheet" href="/static/kit/balm.css">',
      '<link rel="stylesheet" href="/static/kit/balm.css">\n  <link rel="stylesheet" href="/static/kit/v4.css">']],
  },
  {
    id: 'VB3-balm-redefines-v4-token',
    mutations: [['static/kit/balm.css', ':root {\n  /* portal-only', ':root {\n  --ink: oklch(0 0 0);\n  /* portal-only']],
  },
  {
    id: 'VB4-balm-restates-v4-chip',
    mutations: [['static/kit/balm.css', '/* ---------- data', '.chip { border-radius: 0; }\n\n/* ---------- data']],
  },
  {
    id: 'VB5-balm-overrides-panel-background',
    mutations: [['static/kit/balm.css',
      '.panel { padding: 14px 16px; min-width: 0; }',
      '.panel { background: var(--sunken); padding: 14px 16px; min-width: 0; }']],
  },
  {
    id: 'VB6-unapproved-tail-after-named-block',
    mutations: [['static/kit/v4.css', '/* END BRAND-CARDS-A */',
      '/* END BRAND-CARDS-A */\nbody { display: none; }']],
  },
  {
    id: 'VB7-marker-wrapped-unapproved-rule',
    mutations: [['static/kit/v4.css', '/* END BRAND-CARDS-A */',
      'body { display: none; }\n/* END BRAND-CARDS-A */']],
  },
  {
    id: 'VB8-approved-token-tampered',
    mutations: [['static/kit/v4.css', '--brand-forest: #001c10;', '--brand-forest: #ffffff;']],
  },
  {
    id: 'VB9-missing-brand-append',
    mutations: [['static/kit/v4.css', /\n\/\* =+\n   BRAND-CARDS-A[\s\S]*$/, '']],
  },
  {
    id: 'VB10-renamed-append-marker',
    mutations: [['static/kit/v4.css', 'BRAND-CARDS-A · BALM Brand', 'UNAPPROVED · BALM Brand']],
  },
];

for (const mu of MUTANTS) {
  test(`mutant ${mu.id} is killed (E10 guard is load-bearing)`, () => {
    const dir = writeMutantTree(mu.id, mu.mutations);
    let killed = false;
    try {
      checkV4Brand(dir);
    } catch {
      killed = true;
    }
    assert.ok(killed, `mutant ${mu.id} SURVIVED — checkV4Brand passed on the mutated copy`);
  });
}

test('pristine tree still passes every E10 pin (mutation kit sanity)', () => {
  assert.equal(checkV4Brand(ROOT), true);
});
