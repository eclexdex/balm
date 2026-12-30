/* Actual lane modules over a parent stdio RPC to real in-process prod/full18.
 * Strict DOM, not native browser. No HTTP listener or external egress. */
import assert from 'node:assert/strict';
import { createInterface } from 'node:readline';
import { installDom, StubNode } from '../js/kit/domstub.mjs';
import casePage from '../../static/lanes/case/page.js';
import visitPage from '../../static/lanes/visit/page.js';
import teamPage from '../../static/lanes/careteam/page.js';
import { ui } from '../../static/kit/balm.js';

const pending = new Map();
let serial = 0;
const lines = createInterface({ input: process.stdin });
lines.on('line', line => {
  const reply = JSON.parse(line);
  const future = pending.get(reply.id);
  assert.ok(future, 'response must match an outstanding owned UI call');
  pending.delete(reply.id);
  if (reply.ok) future.resolve(reply.data);
  else future.reject(Object.assign(new Error(reply.error.message), reply.error));
});
const writes = [];
const api = (path, opts = {}) => new Promise((resolve, reject) => {
  const id = ++serial;
  const request = { id, method: opts.method || 'GET', path, body: opts.body };
  if (request.method !== 'GET') writes.push(request);
  pending.set(id, { resolve, reject });
  process.stdout.write(JSON.stringify({ request }) + '\n');
});
const ctx = { api, user: { role: 'member', display_name: 'Synthetic member' } };
const wait = async predicate => {
  const deadline = Date.now() + 5000;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error('strictDOM/realAPI bounded wait failed');
    await new Promise(resolve => setTimeout(resolve, 5));
  }
};
const buttons = (root, text) => root.querySelectorAll('button').filter(node => node.textContent === text);
const button = (root, text) => { const found = buttons(root, text)[0]; assert.ok(found, `button ${text}`); return found; };
const fill = (node, value) => { assert.ok(node, 'editable field exists'); node.value = value; node.dispatch('input'); };
// A field by the words a person reads beside it: its <label for=...> (the pages label
// their inputs since the 2026-11-09 wording pass), else an aria-label.
const field = (root, label) => {
  const named = root.querySelectorAll('label').find(node => node.textContent === label);
  const id = named && named.getAttribute('for');
  return (id && root.querySelector(`#${id}`))
    || root.querySelectorAll('input').find(node => node.getAttribute('aria-label') === label);
};
let active = null;
let checks = [];
const check = (label, condition) => { assert.ok(condition, label); checks.push(label); };
try {
  installDom();
  const target = new StubNode('div');
  document.body.appendChild(target);
  active = casePage;
  await casePage.mount(target, ctx);
  fill(target.querySelector('.case-title'), 'Synthetic Rowan live DOM/API journey');
  target.querySelector('form').dispatch('submit');
  await wait(() => target.textContent.includes('Halt this case'));
  check('case created through actual UI/API', target.textContent.includes('Synthetic Rowan live DOM/API journey'));
  fill(target.querySelector('.note-input'), '<script>SYNTHETIC concern; supplied source date unknown</script>');
  target.querySelector('.note-onsheet').checked = true;
  button(target, 'Add note').click();
  await wait(() => target.querySelector('.case-note'));
  check('hostile note is text, not script', target.querySelectorAll('script').length === 0 && target.textContent.includes('<script>SYNTHETIC'));
  fill(target.querySelector('.sheet-questions'), 'Which date is supported by the supplied note?');
  fill(target.querySelector('.sheet-next'), 'DRAFT records request: please provide the dated note for my review.');
  button(target, 'Build a new sheet version').click();
  // the saved sheet's heading (was "Latest version: v1" before the 2026-11-09 wording pass)
  await wait(() => target.textContent.includes('Saved sheet — version 1 · draft, not shared yet'));
  button(target, 'Release this sheet to share it').click();
  const before = writes.length;
  button(target, 'I am sharing this — release it').click();
  await new Promise(resolve => setTimeout(resolve, 20));
  check('empty typed gate submits no request', writes.length === before);
  fill(target.querySelector('.release-phrase'), 'SHARE');
  button(target, 'I am sharing this — release it').click();
  await wait(() => target.textContent.includes('released '));
  check('human-confirmed release persisted', target.textContent.includes('released '));
  button(target, 'Halt this case').click();
  button(target, 'Halt it now').click();
  await wait(() => target.textContent.includes('This case is halted'));
  button(target, 'Resume this case').click();
  await wait(() => document.querySelector('dialog'));
  button(document, 'Resume').click();
  await wait(() => target.textContent.includes('This case is active.'));
  check('real confirmation resumes persisted case', target.textContent.includes('This case is active.'));
  casePage.unmount();
  active = visitPage;
  await visitPage.mount(target, ctx);
  button(target, 'Add visit').click();
  fill(field(target, 'Date of the visit'), '2026-12-20');
  fill(field(target, 'Reason for the visit'), 'Discuss only supplied records');
  fill(target.querySelector('.v-summary-in'), 'DRAFT second-opinion request; no diagnosis or treatment proposed.');
  button(target, 'Save visit').click();
  await wait(() => target.querySelector('.v-fup-text'));
  button(target, 'Edit').click();
  await wait(() => button(target, 'Save changes'));
  fill(target.querySelector('.v-summary-in'), 'DRAFT revised request: please identify missing source dates.');
  button(target, 'Save changes').click();
  await wait(() => target.querySelector('.v-summary')?.textContent.includes('DRAFT revised'));
  check('existing visit edited through actual UI/API', target.querySelector('.v-summary').textContent.includes('DRAFT revised'));
  fill(target.querySelector('.v-fup-text'), 'Human to review draft; BALM sends nothing');
  fill(target.querySelector('.v-fup-due'), '2026-12-21');
  button(target, 'Add follow-up').click();
  await wait(() => target.querySelector('.v-fup'));
  target.querySelector('.v-fup input').dispatch('change');
  await wait(() => target.querySelector('.v-fup input')?.hasAttribute('checked'));
  check('follow-up completion persisted after real API reload', target.querySelector('.v-fup input').hasAttribute('checked'));
  visitPage.unmount();
  await visitPage.mount(target, ctx);
  target.querySelector('.v-row').click();
  await wait(() => target.querySelector('.v-fup'));
  check('follow-up survives complete UI unmount/remount', target.querySelector('.v-fup input').hasAttribute('checked'));
  visitPage.unmount();
  active = teamPage;
  await teamPage.mount(target, ctx);
  button(target, 'Add person').click();
  fill(field(target, 'Name'), 'Synthetic contact, identity not clinically verified');
  fill(target.querySelector('textarea.ct-notes'), 'Patient-supplied contact notes only; no account or relationship authorization.');
  button(target, 'Save person').click();
  await wait(() => target.querySelector('.ct-person'));
  button(target, 'Edit').click();
  fill(target.querySelector('textarea.ct-notes'), 'Edited synthetic contact notes');
  button(target, 'Save changes').click();
  await wait(() => target.querySelector('.ct-person .ct-notes')?.textContent.includes('Edited synthetic'));
  check('careteam contact edits persisted through actual UI/API', target.querySelector('.ct-person .ct-notes').textContent.includes('Edited synthetic'));
  // a pack that was handed over reads "Handed over <date>" (it read "delivered <date>")
  check('no implicit external delivery', !target.textContent.includes('Handed over ')
    && !target.textContent.includes('delivered 20') && target.querySelectorAll('.ct-pack').length === 0);
  process.stdout.write(JSON.stringify({ result: { checks, write_count: writes.length, rpc_count: serial, browser: false } }) + '\n');
} finally {
  if (active) active.unmount();
  lines.close();
}
