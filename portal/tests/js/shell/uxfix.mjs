/* LOOK-FIX2 source pins for F-UX-1/F-UX-2 — the login page says WHICH account
 * you are signing in as (live, once the email field is filled), the invite page
 * says plainly "Create your BALM account" and shows the invited email (via the
 * invite peek endpoint when the server offers it), and the login page points
 * invite holders at their link. checkUxfix(root) throws on the first violated
 * invariant; used by uxfix.test.mjs (pristine) and uxfix.mutants.test.mjs
 * (mutated private copies from the rsync snapshot tmp/LOOK-FIX2-D/tree). */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..');

export const FIXTURE_FILES = ['static/shell/login.js'];

export function checkUxfix(root) {
  const login = readFileSync(join(root, 'static/shell/login.js'), 'utf8');
  const problems = [];

  /* F-UX-1: live "signing in as" strip (V4 .who + .av initial). */
  if (!login.includes('export function whoLineEl')) problems.push('login.js: whoLineEl() missing');
  if (!login.includes("'Signing in as'")) problems.push('login.js: who line must read "Signing in as"');
  if (!login.includes("class: 'who'")) problems.push('login.js: who line must use the V4 .who strip');
  if (!login.includes("class: 'av'")) problems.push('login.js: who line must carry the V4 .av initial chip');
  if (!login.includes("id: 'who-slot'")) problems.push('login.js: credentials form needs the live who-slot');
  if (!login.includes("'aria-live': 'polite'")) problems.push('login.js: who-slot must be announced politely');
  if (!login.includes("{ tag: 'SET_EMAIL', email: email.value }")) problems.push('login.js: email input must drive the machine (SET_EMAIL)');
  if (!/whoLineEl\(machine\.email\)/.test(login)) problems.push('login.js: totp/enroll steps must repeat which account is unlocking');
  /* F-UX-1 (invite path, LOOK-FIX2-D): the invited identity must survive into
   * enroll + recovery, not just the credentials path. */
  if (!login.includes('email: ev.email || s.email')) problems.push('login.js: INVITE_OK must carry the invited email into the machine');
  if (!login.includes("{ tag: 'INVITE_OK', data, email: inviteEmail }")) problems.push('login.js: invite accept must hand the peeked email to INVITE_OK');
  if (!login.includes('if (inviteEmail) machine = { ...machine, email: inviteEmail }')) problems.push('login.js: boot must seed the machine email from the peek');
  if (login.split('card.appendChild(whoLineEl(machine.email))').length - 1 < 3) problems.push('login.js: who strip must repeat on totp AND enroll AND recovery');

  /* F-UX-2: invite page says what it is, and for whom; login points to invites. */
  if (!login.includes("'Create your BALM account'")) problems.push('login.js: invite heading must be "Create your BALM account"');
  if (!login.includes("'This invite is for'")) problems.push('login.js: invite page must show the invited email');
  if (!login.includes('/api/auth/invite/')) problems.push('login.js: invite email peek call missing');
  if (!login.includes('peekInviteEmail')) problems.push('login.js: peekInviteEmail() missing');
  if (!login.includes("'Have an invite? Use the link we sent you.'")) problems.push('login.js: invite hint line missing on /login');

  if (problems.length) {
    const e = new Error('uxfix: ' + problems.join(' | '));
    e.problems = problems;
    throw e;
  }
  return true;
}
