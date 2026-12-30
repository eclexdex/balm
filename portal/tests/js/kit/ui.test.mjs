/* ui helpers: fmtDate, fmtNumber, badge, emptyState, degraded, aiDraft, sparkline,
 * toast, confirmDialog. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './domstub.mjs';

installDom();
const ui = await import('../../../static/kit/balm.js');

test('fmtDate renders date-only ISO as a date, datetime as date+time', () => {
  const d = ui.fmtDate('2026-03-04');
  assert.ok(/Mar 4, 2026/.test(d), d);
  const dt = ui.fmtDate('2026-03-04T14:03:00Z');
  assert.ok(/Mar 4, 2026/.test(dt) && /\d{1,2}:\d{2}/.test(dt), dt);
});

test('fmtDate returns em-dash for null/invalid', () => {
  assert.equal(ui.fmtDate(null), '—');
  assert.equal(ui.fmtDate(''), '—');
  assert.equal(ui.fmtDate('not-a-date'), '—');
});

test('fmtNumber formats with locale and digit cap; em-dash for NaN/null', () => {
  assert.notEqual(ui.fmtNumber(4102), '');
  assert.ok(/[4]\s?[\d,,]{3}/.test(ui.fmtNumber(4102)), ui.fmtNumber(4102));
  assert.equal(ui.fmtNumber(null), '—');
  assert.equal(ui.fmtNumber('abc'), '—');
  assert.equal(ui.fmtNumber(1.005, { digits: 2 }), ui.fmtNumber(1.005, { digits: 2 }));
});

test('badge applies tone classes; unknown tone stays neutral', () => {
  assert.equal(ui.badge('ok', 'pass').getAttribute('class'), 'badge pass');
  assert.equal(ui.badge('x', 'hold').getAttribute('class'), 'badge hold');
  assert.equal(ui.badge('x', 'fail').getAttribute('class'), 'badge fail');
  assert.equal(ui.badge('x', 'run').getAttribute('class'), 'badge run');
  assert.equal(ui.badge('x', 'weird').getAttribute('class'), 'badge');
  assert.equal(ui.badge('ok', 'pass').textContent, 'ok');
});

test('emptyState renders title, body and action node', () => {
  const btn = ui.h('button', { type: 'button' }, 'Go');
  const node = ui.emptyState('Nothing here', 'Try uploading', btn);
  assert.ok(node.matches('.empty'));
  assert.equal(node.querySelector('h3').textContent, 'Nothing here');
  assert.equal(node.querySelector('p').textContent, 'Try uploading');
  assert.equal(node.querySelector('button'), btn);
});

test('degraded is an alert banner with the message', () => {
  const node = ui.degraded('AI unavailable right now.');
  assert.ok(node.matches('.degraded'));
  assert.equal(node.getAttribute('role'), 'alert');
  assert.ok(node.textContent.includes('AI unavailable right now.'));
});

test('aiDraft labels content as AI draft and shows model + sources', () => {
  const content = ui.h('p', null, 'Draft findings…');
  const node = ui.aiDraft(content, { model: 'reasoning-model', sources: ['PMID:1234', 'rec:imaging-9'] });
  assert.ok(node.matches('.ai-draft'));
  const flag = node.querySelector('.ai-flag');
  assert.ok(flag.textContent.toLowerCase().includes('ai draft'));
  assert.ok(flag.textContent.toLowerCase().includes('review before acting'));
  const meta = node.querySelector('.ai-meta');
  assert.ok(meta.textContent.includes('reasoning-model'));
  assert.ok(meta.textContent.includes('PMID:1234'));
});

test('aiDraft omits meta footer when no model/sources', () => {
  const node = ui.aiDraft(ui.h('p', null, 'x'));
  assert.equal(node.querySelector('.ai-meta'), null);
});

test('sparkline builds an SVG polyline scaled to the viewBox', () => {
  const svg = ui.sparkline([1, 2, 3, 2], { w: 100, h: 20 });
  assert.equal(svg.namespaceURI, 'http://www.w3.org/2000/svg');
  const line = svg.querySelector('polyline');
  const pts = line.getAttribute('points').split(' ');
  assert.equal(pts.length, 4);
  const xs = pts.map((p) => Number(p.split(',')[0]));
  const ys = pts.map((p) => Number(p.split(',')[1]));
  assert.equal(Math.min(...xs), 2);
  assert.equal(Math.max(...xs), 98);
  assert.equal(Math.min(...ys), 2);
  assert.equal(Math.max(...ys), 18);
});

test('sparkline single value -> flat line; empty -> no polyline; NaNs dropped', () => {
  const flat = ui.sparkline([5]);
  const pts = flat.querySelector('polyline').getAttribute('points').split(' ');
  assert.equal(pts.length, 2);
  assert.equal(pts[0].split(',')[1], pts[1].split(',')[1]);
  assert.equal(ui.sparkline([]).querySelector('polyline'), null);
  assert.equal(ui.sparkline([1, NaN, 3]).querySelector('polyline').getAttribute('points').split(' ').length, 2);
});

test('toast creates a live region with dismiss and auto-close', async () => {
  const t = ui.toast('Saved.', 'pass');
  const region = globalThis.document.querySelector('.toast-region');
  assert.ok(region);
  assert.equal(region.getAttribute('role'), 'status');
  const node = globalThis.document.querySelector('.toast');
  assert.ok(node.matches('.toast.pass'));
  assert.equal(node.textContent.replace('×', '').trim(), 'Saved.');
  node.querySelector('.toast-x').click();
  assert.equal(globalThis.document.querySelector('.toast'), null);
  t.close();
});

test('confirmDialog resolves true on confirm, false on cancel/escape', async () => {
  const p1 = ui.confirmDialog({ title: 'Remove card?', body: 'You can add it back.', confirmText: 'Remove', danger: true });
  const dlg = globalThis.document.querySelector('dialog');
  assert.ok(dlg.matches('.dialog'));
  assert.ok(dlg.querySelector('#dlg-t').textContent.includes('Remove card?'));
  const [cancel, confirmB] = dlg.querySelectorAll('.dialog-actions button');
  assert.ok(cancel.matches('.btn-quiet'));
  assert.ok(confirmB.matches('.btn-danger'));
  confirmB.click();
  assert.equal(await p1, true);
  assert.equal(globalThis.document.querySelector('dialog'), null);

  const p2 = ui.confirmDialog({ title: 'Sure?' });
  const d2 = globalThis.document.querySelector('dialog');
  d2.querySelectorAll('.dialog-actions button')[1].click();
  assert.equal(await p2, true);

  const p3 = ui.confirmDialog({ title: 'Sure?' });
  const d3 = globalThis.document.querySelector('dialog');
  d3.querySelectorAll('.dialog-actions button')[0].click();
  assert.equal(await p3, false);
});

test('confirmDialog escape (cancel event) resolves false and closes', async () => {
  const p = ui.confirmDialog({ title: 'X' });
  const dlg = globalThis.document.querySelector('dialog');
  dlg.dispatch('cancel');
  assert.equal(await p, false);
  assert.equal(dlg.parentNode, null);
});

test('icon() references the sprite by id', () => {
  const ic = ui.icon('arrow-up');
  const use = ic.querySelector('use');
  assert.equal(use.getAttribute('href'), '#i-arrow-up');
  assert.equal(ic.getAttribute('aria-hidden'), 'true');
});

/* QA pass (2026-11-09): toasts used to stack without limit (one per consent switch). */
test('toasts: at most MAX_TOASTS on screen, the oldest gives way', () => {
  for (const node of globalThis.document.querySelectorAll('.toast')) node.querySelector('.toast-x').click();
  const made = [];
  for (let i = 1; i <= ui.MAX_TOASTS + 2; i++) made.push(ui.toast(`Saved ${i}`, 'pass'));
  const shown = globalThis.document.querySelectorAll('.toast').map((n) => n.textContent.replace('×', '').trim());
  assert.equal(ui.MAX_TOASTS, 3);
  assert.deepEqual(shown, ['Saved 3', 'Saved 4', 'Saved 5']);
  for (const t of made) t.close();
  assert.equal(globalThis.document.querySelectorAll('.toast').length, 0);
});

test('toasts: repeating a message replaces its earlier copy instead of stacking', () => {
  const a = ui.toast('Consent saved', 'pass');
  const b = ui.toast('Consent saved', 'pass');
  const c = ui.toast('Consent saved', 'fail'); // a different tone is a different message
  assert.equal(globalThis.document.querySelectorAll('.toast').length, 2);
  a.close(); // closing the replaced one is harmless
  assert.equal(globalThis.document.querySelectorAll('.toast').length, 2);
  b.close(); c.close();
  assert.equal(globalThis.document.querySelectorAll('.toast').length, 0);
  // after a close the slot is free again
  const again = [ui.toast('One'), ui.toast('Two'), ui.toast('Three')];
  assert.equal(globalThis.document.querySelectorAll('.toast').length, 3);
  for (const t of again) t.close();
});
