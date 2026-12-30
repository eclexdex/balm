/* Source pins for the LOOK-FIX defects (F-LOOK-2..6) — behavior was verified with DOM
 * metrics in headless Chrome (tmp/LOOK-FIX/repro/probe.cjs); these keep the fixes in place. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { checkUifix } from './uifix.mjs';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');

test('uifix invariants hold on the pristine tree (F-LOOK-2..6)', () => {
  assert.equal(checkUifix(ROOT), true);
});
