/* LOOK-FIX2 mutation kit (CONTRACT §11) for the F-UX-1/2 guards: each mutant
 * reverts one UX fix on a PRIVATE COPY of this candidate's FIXTURE_FILES,
 * under a unique tmp/PROD8-JS/uxfix-* directory, and must be killed by
 * checkUxfix(). Run: node --test tests/js/shell/uxfix.mutants.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, writeFileSync, readFileSync, cpSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { checkUxfix, FIXTURE_FILES } from './uxfix.mjs';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');
const BASE = join(ROOT, 'tmp', 'PROD8-JS');
mkdirSync(BASE, { recursive: true });
const TMP = mkdtempSync(join(BASE, 'uxfix-'));
const TREE = join(TMP, 'tree');
for (const f of FIXTURE_FILES) {
  mkdirSync(dirname(join(TREE, f)), { recursive: true });
  cpSync(join(ROOT, f), join(TREE, f));
}
// Mutations and control must use the SAME current candidate, not a historical tree.
assert.equal(checkUxfix(TREE), true);

function writeMutantTree(id, mutations) {
  const dir = join(TMP, id);
  mkdirSync(join(dir, 'static', 'shell'), { recursive: true });
  // A frozen candidate may be read-only; only our fresh mutant copies are writable.
  for (const f of FIXTURE_FILES) writeFileSync(join(dir, f), readFileSync(join(TREE, f)), { mode: 0o600 });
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
    id: 'UX1-who-line-gutted',
    mutations: [['static/shell/login.js', "h('span', null, `${lead || 'Signing in as'} `, h('b', null, e)));", "h('span', null, `${lead || ''} `, h('b', null, e)));"]],
  },
  {
    id: 'UX2-who-slot-disconnected',
    mutations: [['static/shell/login.js', "machine = loginMachine(machine, { tag: 'SET_EMAIL', email: email.value });", '/* identity not tracked */']],
  },
  {
    id: 'UX3-invite-heading-back-to-jargon',
    mutations: [['static/shell/login.js', "h('h1', null, 'Create your BALM account')", "h('h1', null, 'Accept your invite')"]],
  },
  {
    id: 'UX4-invite-email-dropped',
    mutations: [['static/shell/login.js', "if (inviteEmail) card.appendChild(whoLineEl(inviteEmail, 'This invite is for'));", '/* no email shown */']],
  },
  {
    id: 'UX5-invite-hint-line-dropped',
    mutations: [['static/shell/login.js', "form.appendChild(h('p', { class: 'login-help muted' }, 'Have an invite? Use the link we sent you.'));", '/* hint dropped */']],
  },
  /* LOOK-FIX2-D additions: F-UX-1 invite-path identity (QA-GUI-R MED). */
  {
    id: 'UX6-invite-ok-email-carry-gutted',
    mutations: [['static/shell/login.js', 'email: ev.email || s.email || \'\'', 'email: \'\'']],
  },
  {
    id: 'UX7-invite-submit-email-dropped',
    mutations: [['static/shell/login.js', "{ tag: 'INVITE_OK', data, email: inviteEmail }", "{ tag: 'INVITE_OK', data }"]],
  },
  {
    id: 'UX8-boot-peek-seed-removed',
    mutations: [['static/shell/login.js', 'if (inviteEmail) machine = { ...machine, email: inviteEmail };', '/* identity not seeded */']],
  },
  {
    id: 'UX9-recovery-strip-removed',
    mutations: [['static/shell/login.js', "if (machine.email) card.appendChild(whoLineEl(machine.email)); // F-UX-1: recovery also names the account", '/* recovery names nobody */']],
  },
  {
    id: 'UX10-recovery-strip-hardcodes-a-stranger',
    mutations: [['static/shell/login.js', "if (machine.email) card.appendChild(whoLineEl(machine.email)); // F-UX-1: recovery also names the account", "card.appendChild(whoLineEl('someone.else@example.test')); // F-UX-1: recovery also names the account"]],
  },
  {
    id: 'UX11-invite-ok-fallback-order-inverted',
    mutations: [['static/shell/login.js', 'email: ev.email || s.email || \'\'', 'email: s.email || ev.email || \'\'']],
  },
];

for (const mu of MUTANTS) {
  test(`mutant ${mu.id} is killed (fix is load-bearing)`, () => {
    const dir = writeMutantTree(mu.id, mu.mutations);
    let killed = false;
    try {
      checkUxfix(dir);
    } catch (error) {
      // Only actual checker violations count; ENOENT/import/setup errors must fail.
      if (!Array.isArray(error.problems) || error.problems.length === 0) throw error;
      killed = true;
    }
    assert.ok(killed, `mutant ${mu.id} SURVIVED — checkUxfix passed on the mutated copy`);
  });
}

test('pristine tree still passes every pin (mutation kit sanity)', () => {
  assert.equal(checkUxfix(ROOT), true);
});
