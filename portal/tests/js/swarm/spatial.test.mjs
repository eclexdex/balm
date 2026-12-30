/* Spatial conference-room tests: pure view-model, DOM lifecycle and fallback
 * under the node stub (no WebGL). The parent runs real Chrome WebGL checks.
 * Run: node --test tests/js/swarm/spatial.test.mjs */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { installDom } from './domstub.mjs';

installDom();

const SRC_PATH = fileURLToPath(new URL('../../../static/lanes/swarm/spatial.js', import.meta.url));
const CSS_PATH = fileURLToPath(new URL('../../../static/lanes/swarm/spatial.css', import.meta.url));
const src = readFileSync(SRC_PATH, 'utf8');
const css = readFileSync(CSS_PATH, 'utf8');

const spatial = await import('../../../static/lanes/swarm/spatial.js');
const { mountSpatial, spatialVM, seatLayout } = spatial;

const FRAME = {
  seats: [
    { role: 'radiologist', label: 'Reader A', status: 'done', claims: 4 },
    { role: 'pathologist', label: 'Reader B', status: 'active', claims: 2 },
    { role: 'advocate', label: 'Patient voice', status: 'waiting', claims: 0 },
  ],
  selected: 'pathologist',
  active: ['pathologist'],
  phase: 'cross-exam',
  links: [{ from: 'radiologist', to: 'pathologist' }],
  evidence: [{ id: 'e1', label: 'Imaging report 12-01' }],
  guided: true,
};

/* ---------------- source hygiene ---------------- */

test('3D engine never statically imported; dynamic import only', () => {
  const staticImports = src.split('\n').filter((l) => /^\s*import\s/.test(l));
  for (const line of staticImports) {
    assert.doesNotMatch(line, /three/i, 'static three import: ' + line);
    assert.doesNotMatch(line, /vendor/i, 'static vendor import: ' + line);
  }
  assert.match(src, /import\(/, 'expected a dynamic import of the vendor module');
  assert.match(src, /three\.module\.min\.js/, 'dynamic import targets the pinned vendor file');
});

test('no remote asset URLs in module or css', () => {
  assert.doesNotMatch(src, /https?:\/\//);
  assert.doesNotMatch(css, /url\(\s*['"]?https?:/);
});

test('css uses BALM tokens, 44px targets and responsive rules', () => {
  for (const token of ['--ink', '--muted', '--surface', '--line', '--resin-solid', '--font-doc']) {
    assert.ok(css.includes(token), 'missing token ' + token);
  }
  assert.match(css, /44px/);
  assert.match(css, /@media/);
});

/* ---------------- pure: seatLayout ---------------- */

test('seatLayout places n distinct seats on a long oval', () => {
  const pts = seatLayout(8);
  assert.equal(pts.length, 8);
  const seen = new Set();
  let maxX = 0, maxZ = 0;
  for (const p of pts) {
    assert.ok(Number.isFinite(p.x) && Number.isFinite(p.z) && Number.isFinite(p.angle));
    seen.add(`${p.x.toFixed(3)},${p.z.toFixed(3)}`);
    maxX = Math.max(maxX, Math.abs(p.x));
    maxZ = Math.max(maxZ, Math.abs(p.z));
  }
  assert.equal(seen.size, 8, 'positions must be distinct');
  assert.ok(maxX > maxZ, 'oval must be longer than deep');
});

test('seatLayout(0) is empty', () => {
  assert.deepEqual(seatLayout(0), []);
});

/* ---------------- pure: spatialVM ---------------- */

test('spatialVM survives missing garbage frames', () => {
  for (const bad of [undefined, null, 'x', 42, {}, { seats: 'nope' }, { seats: [null, 7] }]) {
    const vm = spatialVM(bad);
    assert.ok(Array.isArray(vm.seats));
    assert.equal(typeof vm.seatCount, 'number');
  }
  assert.equal(spatialVM({}).seatCount, 0);
  assert.equal(spatialVM().selected, null);
});

test('spatialVM normalizes seats, statuses and claims', () => {
  const vm = spatialVM({
    seats: [
      { role: 'a' },                                  // no label/status/claims
      { role: 'b', label: 'Bee', status: 'done', claims: '3' },
      { role: 'c', label: 'Cee', status: null, claims: -4 },
    ],
  });
  assert.equal(vm.seatCount, 3);
  assert.equal(vm.seats[0].label, 'a', 'missing label falls back to role');
  assert.equal(vm.seats[0].status, '');
  assert.equal(vm.seats[0].claims, 0);
  assert.equal(vm.seats[1].claims, 3, 'numeric strings coerce');
  assert.equal(vm.seats[2].claims, 0, 'negative claims clamp');
});

test('spatialVM keeps first of duplicate roles and survives label-less seats', () => {
  const vm = spatialVM({ seats: [{ role: 'x', claims: 1 }, { role: 'x', claims: 9 }, {}] });
  assert.equal(vm.seats.length, 2);
  assert.equal(vm.seats[0].claims, 1);
  assert.match(vm.seats[1].label, /seat 2/i);
});

test('spatialVM validates links, active set and selection', () => {
  const vm = spatialVM({
    seats: [{ role: 'a', label: 'A' }, { role: 'b', label: 'B' }],
    active: ['b', 'ghost'],
    selected: 'ghost',
    links: [{ from: 'a', to: 'b' }, { from: 'a', to: 'nobody' }, { from: 5 }],
  });
  assert.equal(vm.links.length, 3);
  assert.equal(vm.links[0].valid, true);
  assert.equal(vm.links[1].valid, false);
  assert.equal(vm.links[2].valid, false);
  assert.equal(vm.seats[1].active, true);
  assert.equal(vm.activeCount, 1, 'unknown active roles do not count');
  assert.equal(vm.selected, null, 'selection must reference a real seat');
});

test('spatialVM handles the 15-seat bound', () => {
  const seats = Array.from({ length: 15 }, (_, i) => ({ role: `r${i}`, claims: i }));
  const vm = spatialVM({ seats, active: ['r3', 'r7'], phase: 'review' });
  assert.equal(vm.seatCount, 15);
  for (const s of vm.seats) {
    assert.ok(Number.isFinite(s.x) && Number.isFinite(s.z));
    assert.ok(Math.abs(s.x) <= 12 && Math.abs(s.z) <= 12);
  }
  assert.equal(vm.activeCount, 2);
});

/* ---------------- mount: WebGL-unavailable fallback ---------------- */

function freshRoot() {
  const d = globalThis.document.createElement('div');
  globalThis.document.body.appendChild(d);
  return d;
}

function seatButtons(root) {
  return root.querySelectorAll('button.sp-seat');
}

test('mountSpatial returns {update,dispose} synchronously and falls back without WebGL', () => {
  const root = freshRoot();
  const ctl = mountSpatial(root, {});
  assert.equal(typeof ctl.update, 'function');
  assert.equal(typeof ctl.dispose, 'function');
  assert.equal(root.getAttribute('data-scene'), 'fallback', 'stub has no canvas context -> fallback');
  ctl.dispose();
});

test('fallback paints phase, seats, links and evidence; selects via click', () => {
  const root = freshRoot();
  const picked = [];
  const ctl = mountSpatial(root, { onSelect: (r) => picked.push(r) });
  ctl.update(FRAME);
  assert.match(root.textContent, /cross-exam/);
  const btns = seatButtons(root);
  assert.equal(btns.length, 3);
  assert.match(btns[0].getAttribute('aria-label'), /Reader A/);
  assert.match(btns[0].getAttribute('aria-label'), /4 claims/);
  assert.equal(btns[1].getAttribute('aria-pressed'), 'true', 'selected seat pressed');
  btns[0].dispatch('click');
  assert.deepEqual(picked, ['radiologist']);
  // links described textually
  assert.match(root.textContent, /Reader A/);
  assert.match(root.textContent, /Reader B/);
  ctl.dispose();
});

test('evidence chips open local detail only', () => {
  const root = freshRoot();
  const ctl = mountSpatial(root, {});
  ctl.update(FRAME);
  const chip = root.querySelector('button.sp-evidence-chip');
  assert.ok(chip, 'evidence chip rendered');
  assert.equal(chip.getAttribute('aria-expanded'), 'false');
  chip.dispatch('click');
  assert.equal(chip.getAttribute('aria-expanded'), 'true');
  assert.match(root.textContent, /Imaging report 12-01/);
  ctl.dispose();
});

test('keyboard: arrows move seat focus, Enter selects', () => {
  const root = freshRoot();
  const picked = [];
  const ctl = mountSpatial(root, { onSelect: (r) => picked.push(r) });
  ctl.update(FRAME);
  const list = root.querySelector('.sp-seatlist');
  const btns = seatButtons(root);
  btns[0].dispatch('focus');
  list.dispatch('keydown', { key: 'ArrowRight' });
  assert.equal(btns[1].focused, true);
  list.dispatch('keydown', { key: 'ArrowLeft' });
  list.dispatch('keydown', { key: 'ArrowLeft' });
  assert.equal(btns[2].focused, true, 'wraps around');
  btns[2].click();
  assert.deepEqual(picked, ['advocate']);
  ctl.dispose();
});

test('update survives empty, missing and 15-seat frames; fallback preserved', () => {
  const root = freshRoot();
  const ctl = mountSpatial(root, {});
  for (const f of [FRAME, null, undefined, {}, { seats: [] }, { seats: 'junk' },
    { seats: Array.from({ length: 15 }, (_, i) => ({ role: 'r' + i })) }]) {
    ctl.update(f);
  }
  assert.equal(seatButtons(root).length, 15);
  assert.equal(root.getAttribute('data-scene'), 'fallback', 'fallback preserved through updates');
  ctl.dispose();
});

test('no fake idle activity: reduced motion schedules no animation frames', () => {
  let scheduled = 0;
  globalThis.requestAnimationFrame = () => { scheduled += 1; return scheduled; };
  globalThis.cancelAnimationFrame = () => {};
  try {
    const root = freshRoot();
    const ctl = mountSpatial(root, { reduced: true });
    ctl.update(FRAME);
    ctl.update({ ...FRAME, active: ['radiologist'], phase: 'synthesis' });
    assert.equal(scheduled, 0, 'reduced motion must not schedule RAF in fallback');
    ctl.dispose();
  } finally {
    delete globalThis.requestAnimationFrame;
    delete globalThis.cancelAnimationFrame;
  }
});

test('camera controls exist and clamp without throwing', () => {
  const root = freshRoot();
  const ctl = mountSpatial(root, {});
  ctl.update(FRAME);
  const ctrlOf = (act) => root.querySelectorAll('button.sp-ctrl')
    .find((b) => b.getAttribute('data-act') === act);
  const zoomIn = ctrlOf('zoom-in');
  const reset = ctrlOf('reset-view');
  const focus = ctrlOf('focus-selected');
  assert.ok(zoomIn && reset && focus, 'contained camera controls present');
  for (let i = 0; i < 50; i += 1) zoomIn.dispatch('click');
  reset.dispatch('click');
  focus.dispatch('click');
  ctl.dispose();
});

test('dispose tears down; update/dispose after dispose are safe; abort signal disposes', () => {
  const root = freshRoot();
  const ctl = mountSpatial(root, {});
  ctl.update(FRAME);
  ctl.dispose();
  assert.equal(root.childNodes.length, 0, 'root emptied');
  ctl.update(FRAME);
  ctl.dispose();

  const root2 = freshRoot();
  const ac = new AbortController();
  mountSpatial(root2, { signal: ac.signal }).update(FRAME);
  assert.ok(seatButtons(root2).length > 0);
  ac.abort();
  assert.equal(root2.childNodes.length, 0, 'abort unmounts');
});

test('mount on already-aborted signal produces no live UI', () => {
  const root = freshRoot();
  const ac = new AbortController();
  ac.abort();
  const ctl = mountSpatial(root, { signal: ac.signal });
  assert.equal(typeof ctl.update, 'function');
  ctl.update(FRAME);
  assert.equal(seatButtons(root).length, 0);
  ctl.dispose();
});
