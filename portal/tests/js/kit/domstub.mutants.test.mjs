/* LOOK-FIX mutation kit for the browser-strict domstub (F-LOOK-1 follow-up): each mutant
 * re-introduces silent acceptance of non-Node arguments on a PRIVATE COPY under
 * tmp/LOOK-FIX/mutants and must be killed by direct probes. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, rmSync, writeFileSync, readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { join } from 'node:path';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');
const SRC = join(ROOT, 'tests', 'js', 'kit', 'domstub.mjs');
const TMP = join(ROOT, 'tmp', 'LOOK-FIX', 'mutants');

function writeMutant(id, find, replace) {
  const dir = join(TMP, id);
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const src = readFileSync(SRC, 'utf8');
  const mutated = src.replace(find, replace);
  if (mutated === src) throw new Error(`mutant ${id}: pattern not found — guard moved?`);
  writeFileSync(join(dir, 'domstub.mjs'), mutated);
  return pathToFileURL(join(dir, 'domstub.mjs')).href;
}

const MUTANTS = [
  {
    id: 'DS1-appendChild-accepts-null-again',
    find: "if (!(node instanceof StubNode)) throw nodeTypeError('appendChild', node);",
    replace: 'if (node == null) return node; /* mutant: silently accept null */',
    probe(m) {
      m.installDom();
      const el = document.createElement('div');
      assert.throws(() => el.appendChild(null), /not of type 'Node'/); // browser behaviour
    },
  },
  {
    id: 'DS2-append-accepts-null-again',
    find: 'else throw nodeTypeError(\'append\', a);',
    replace: 'else if (a == null) continue; /* mutant: silently skip null */',
    probe(m) {
      m.installDom();
      const el = document.createElement('div');
      assert.throws(() => el.append(null), /not of type 'Node'/);
    },
  },
  {
    id: 'DS3-insertBefore-accepts-stranger-ref',
    find: "    if (i < 0) {\n      throw new Error(",
    replace: '    if (i < 0) { return this.appendChild(node); /* mutant: stranger ref tolerated */\n      throw new Error(',
    probe(m) {
      m.installDom();
      const parent = document.createElement('div');
      parent.appendChild(document.createElement('span'));
      assert.throws(() => parent.insertBefore(document.createElement('em'), document.createElement('b')), /not a child of this node/);
    },
  },
  {
    id: 'DS4-replaceChildren-accepts-null-again',
    find: 'throw nodeTypeError(\'replaceChildren\', a);',
    replace: 'return makeText(""); /* mutant: null silently becomes empty text */',
    probe(m) {
      m.installDom();
      const el = document.createElement('div');
      assert.throws(() => el.replaceChildren(null), /not of type 'Node'/);
    },
  },
];

for (const mu of MUTANTS) {
  test(`mutant ${mu.id} is killed (strictness is load-bearing)`, async () => {
    const url = writeMutant(mu.id, mu.find, mu.replace);
    const mutated = await import(url + `?v=${mu.id}`);
    let killed = false;
    try {
      await mu.probe(mutated);
    } catch {
      killed = true;
    }
    assert.ok(killed, `mutant ${mu.id} SURVIVED — probe passed on mutated stub`);
    // the pristine stub passes the same probe (these are real suite assertions)
    const pristine = await import(SRC + `?pristine=${mu.id}`);
    await mu.probe(pristine);
  });
}

test('mutation workspace is a private copy; shared stub untouched', () => {
  const src = readFileSync(SRC, 'utf8');
  assert.ok(src.includes("nodeTypeError('appendChild', node)"));
  assert.ok(!src.includes('/* mutant:'));
});
