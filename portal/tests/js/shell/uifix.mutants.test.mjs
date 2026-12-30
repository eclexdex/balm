/* LOOK-FIX mutation kit (CONTRACT §11) for the F-LOOK-2..6 guards: each mutant reverts one
 * fix on a PRIVATE COPY under tmp/LOOK-FIX/mutants (never in place) and must be killed by
 * checkUifix(). Run: node --test tests/js/shell/uifix.mutants.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, rmSync, writeFileSync, readFileSync, cpSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { checkUifix, FIXTURE_FILES } from './uifix.mjs';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');
const TMP = join(ROOT, 'tmp', 'LOOK-FIX', 'mutants');

function writeMutantTree(id, mutations) {
  const dir = join(TMP, id);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(join(dir, 'static', 'kit'), { recursive: true });
  mkdirSync(join(dir, 'static', 'shell'), { recursive: true });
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
    id: 'UF1-mark-viewBox-back-to-24',
    mutations: [['static/shell/login.js', "viewBox: '0 0 32 32'", "viewBox: '0 0 24 24'"]],
  },
  {
    id: 'UF2-mark-ring-stroke-dropped',
    mutations: [['static/kit/icons.svg', '<circle cx="16" cy="16" r="14.5" fill="none" stroke="currentColor" stroke-width="1.5"/>', '<circle cx="16" cy="16" r="14.5" fill="none" stroke="none" stroke-width="1.5"/>']],
  },
  {
    id: 'UF3-forgot-line-gutted',
    mutations: [['static/shell/login.js', 'Forgot your password? Ask your administrator for a reset link.', 'Forgot your password?']],
  },
  {
    id: 'UF4-edit-cards-back-to-bare-text',
    mutations: [['static/shell/home.js', "h('button', { class: 'btn', type: 'button', 'aria-pressed': 'false' }, icon('settings'), editLabel)", "h('button', { class: 'btn btn-quiet', type: 'button', 'aria-pressed': 'false' }, editLabel)"]],
  },
  {
    id: 'UF5-login-form-gap-dropped',
    mutations: [['static/kit/balm.css', '.login-card form { display: flex; flex-direction: column; gap: var(--sp-4); }', '.login-card form { display: block; }']],
  },
  {
    id: 'UF6-44px-targets-dropped',
    mutations: [['static/kit/balm.css', '.login-card .btn { min-height: 44px; } /* phone-comfortable primary targets on every login screen */', '/* 36px everywhere */'],
      ['static/kit/balm.css', '.top .btn { min-height: 44px; } /* 44 px targets in the top bar on phones */', '/* 36px top bar */']],
  },
];

for (const mu of MUTANTS) {
  test(`mutant ${mu.id} is killed (fix is load-bearing)`, () => {
    const dir = writeMutantTree(mu.id, mu.mutations);
    let killed = false;
    try {
      checkUifix(dir);
    } catch {
      killed = true; // probe FAILED on the mutated copy => mutant detected
    }
    assert.ok(killed, `mutant ${mu.id} SURVIVED — checkUifix passed on the mutated copy`);
  });
}

test('pristine tree still passes every pin (mutation kit sanity)', () => {
  assert.equal(checkUifix(ROOT), true);
});
