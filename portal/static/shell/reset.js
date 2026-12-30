/* BALM password reset — the page behind a one-time link, /reset/<token>.
 *
 * Two kinds of link reach this page (the server says which, GET /api/auth/reset/<token>):
 *  - one an administrator issued: the new password is only saved together with the
 *    account's own second step, the current authenticator code or a recovery code, so
 *    the link alone opens nothing;
 *  - one the server's operator issued after an account was recovered on the host: it
 *    saves the new password, and the next sign-in sets up a new authenticator.
 * Either way every device is signed out and the person signs in again afterwards.
 *
 * Same kit and look as the sign-in page (login.js): a pure state machine (tested) and a
 * thin DOM layer. No innerHTML. The link's token is read from the address and sent only
 * to the two reset endpoints; the password is held in memory between the two steps and
 * nowhere else. */
import { h, el, icon, loadIcons, ApiError } from '../kit/balm.js';
import { passwordRules, unmetRule, ruleRow, ruleMessage, whoLineEl, CODE_PAUSED } from './login.js';
import { signon } from './signon_motion.js'; // presentation only, as on the sign-in page

/* ------------------------------------------------ pure state machine (tested) */

/* states:
 *  loading  : asking the server what the link is for
 *  invalid  : the link cannot be used (expired, used, mistyped) or the account cannot be
 *             reset by link; `error` says which
 *  password : choose the new password (live rules)
 *  code     : second step, only for an administrator's link (authenticator or recovery code)
 *  done     : saved; the person signs in again
 * events: PEEK_OK {email, needs_code}, PEEK_FAIL {message}, PASSWORD_CHOSEN, SUBMIT_FAIL
 *  {message}, PASSWORD_REFUSED {message, failedRule}, TOGGLE_RECOVERY, LINK_GONE {message},
 *  RESET_OK {enroll_next} */
export const initialReset = () => ({ state: 'loading', error: null, email: '', needsCode: true, useRecovery: false, failedRule: null, enrollNext: false });

export function resetMachine(s, ev) {
  if (!s || !ev) return s;
  switch (ev.tag) {
    case 'PEEK_OK': {
      if (s.state !== 'loading') return s;
      const d = ev.data || {};
      return { ...s, state: 'password', error: null, email: typeof d.email === 'string' ? d.email : '', needsCode: d.needs_code !== false };
    }
    case 'PEEK_FAIL':
    case 'LINK_GONE':
      return { ...s, state: 'invalid', error: ev.message || LINK_UNUSABLE };
    case 'PASSWORD_CHOSEN':
      /* An administrator's link goes on to the second step; nothing is sent yet. */
      if (s.state !== 'password' || !s.needsCode) return s;
      return { ...s, state: 'code', error: null, failedRule: null, useRecovery: false };
    case 'PASSWORD_REFUSED':
      /* The server refused the password itself: back to the first step, with the rule. */
      if (s.state !== 'password' && s.state !== 'code') return s;
      return { ...s, state: 'password', error: ev.message || 'That password cannot be used. Choose a different one.', failedRule: ev.failedRule || null };
    case 'SUBMIT_FAIL':
      if (s.state !== 'password' && s.state !== 'code') return s;
      return { ...s, error: ev.message || 'That did not work. Try again.', failedRule: null };
    case 'TOGGLE_RECOVERY':
      if (s.state !== 'code') return s;
      return { ...s, useRecovery: !s.useRecovery, error: null };
    case 'BACK':
      return s.state === 'code' ? { ...s, state: 'password', error: null } : s;
    case 'RESET_OK':
      if (s.state !== 'password' && s.state !== 'code') return s;
      return { ...s, state: 'done', error: null, enrollNext: !!(ev.data && ev.data.enroll_next) };
    default:
      return s;
  }
}

export const LINK_UNUSABLE = 'This reset link cannot be used. It may have expired, been used already, or not been opened in full. Ask your administrator for a new one.';
export const NO_SECOND_STEP = 'This account has no authenticator and no recovery codes left to confirm a reset with, so a link is not enough. Ask the person who runs this BALM server to recover the account.';

/** What a refused reset means for the page: {tag, message, failedRule?} for resetMachine.
 *  The server's own wording never shows, except the pause after too many wrong codes
 *  (`code_locked`), which says how many minutes are left and is written to be shown. */
export function resetOutcome(err) {
  const code = err && err.code;
  const status = (err && err.status) || 0;
  const rule = String((err && err.rule) || '');
  const said = String((err && err.message) || '').trim();
  if (code === 'network' || !status) return { tag: 'SUBMIT_FAIL', message: 'BALM could not be reached. Check your connection and try again.' };
  if (rule === 'link_invalid') return { tag: 'LINK_GONE', message: LINK_UNUSABLE };
  if (rule === 'no_second_factor') return { tag: 'LINK_GONE', message: NO_SECOND_STEP };
  if (rule.startsWith('password_')) {
    return { tag: 'PASSWORD_REFUSED', message: ruleMessage(rule) || 'That password cannot be used. Choose a different one.', failedRule: ruleRow(rule) };
  }
  if (rule === 'code_missing') return { tag: 'SUBMIT_FAIL', message: 'Type the code from your authenticator app, or one of your recovery codes.' };
  if (code === 'code_locked') return { tag: 'SUBMIT_FAIL', message: said || CODE_PAUSED };
  if (code === 'code_rejected') return { tag: 'SUBMIT_FAIL', message: 'That code was not accepted. Type the newest code from your app, or a recovery code you have not used, and try again. Your link still works.' };
  if (status === 429) return { tag: 'SUBMIT_FAIL', message: 'Too many tries in a short time. Wait a minute, then try again.' };
  if (code === 'csrf') return { tag: 'SUBMIT_FAIL', message: 'This page is out of date. Reload it and try again.' };
  if (status >= 500) return { tag: 'SUBMIT_FAIL', message: 'BALM is having trouble right now. Nothing was changed. Try again in a minute.' };
  if (status === 400 && said.toLowerCase().includes('reset link')) return { tag: 'LINK_GONE', message: LINK_UNUSABLE };
  return { tag: 'SUBMIT_FAIL', message: 'The password could not be changed. Nothing was saved. Try again.' };
}

/** The token is the last part of /reset/<token>; null anywhere else. */
export function tokenFromPath(pathname) {
  const parts = String(pathname || '').split('/');
  return parts.length === 3 && parts[1] === 'reset' && parts[2] ? parts[2] : null;
}

/* ------------------------------------------------ DOM layer */

const root = typeof document !== 'undefined' ? document.getElementById('reset-root') : null;
const token = typeof window !== 'undefined' && window.location ? tokenFromPath(window.location.pathname) : null;
let machine = initialReset();
let chosen = ''; // the new password, between the two steps; never stored anywhere

async function call(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method, credentials: 'same-origin',
      headers: body ? { 'Content-Type': 'application/json', Accept: 'application/json' } : { Accept: 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch { throw new ApiError('network', 0, 'network error'); }
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok || (data && data.ok === false)) {
    const failure = new ApiError(data && data.error ? data.error.code : 'internal', res.status,
      data && data.error && data.error.message ? data.error.message : `Request failed (${res.status}).`);
    if (data && data.error && typeof data.error.rule === 'string') failure.rule = data.error.rule;
    throw failure;
  }
  return data && data.ok === true && data.data !== undefined ? data.data : data;
}

function errBox() {
  return machine.error ? h('div', { class: 'form-error', role: 'alert' }, machine.error) : null;
}

async function send(code) {
  const body = { token, password: chosen };
  if (code) body.code = code;
  try {
    const data = await call('POST', '/api/auth/reset/accept', body);
    chosen = '';
    machine = resetMachine(machine, { tag: 'RESET_OK', data });
  } catch (e) {
    const outcome = resetOutcome(e);
    if (outcome.tag !== 'SUBMIT_FAIL') chosen = ''; // back to the first step, or the link is gone
    machine = resetMachine(machine, outcome);
  }
  render();
}

function render() {
  if (!root) return; // module imported outside a browser (node --test)
  el.clear(root);
  const card = h('div', { class: 'login-card' });
  // h() does not create SVG <image> nodes; an HTML-namespaced image is invisible.
  const brandImage = document.createElementNS('http://www.w3.org/2000/svg', 'image');
  for (const [key, value] of Object.entries({ href: '/static/kit/mark.svg', width: '32', height: '32' })) brandImage.setAttribute(key, value);
  card.appendChild(h('div', { class: 'login-brand' },
    h('svg', { class: 'mark', viewBox: '0 0 32 32', 'aria-hidden': 'true' }, brandImage),
    h('span', { class: 'word' }, 'BALM')));
  const who = () => (machine.email ? whoLineEl(machine.email, 'New password for') : null);

  if (machine.state === 'loading') {
    card.appendChild(h('h1', null, 'Choose a new password'));
    card.appendChild(h('p', { class: 'login-alt muted', role: 'status' }, 'Checking your link…'));
  } else if (machine.state === 'invalid') {
    card.appendChild(h('h1', null, 'This link cannot be used'));
    card.appendChild(h('p', { class: 'login-alt', role: 'alert' }, machine.error || LINK_UNUSABLE));
    // True for a link that was never used and for one that already was: opening a
    // used link again must not tell the person their old password is back.
    card.appendChild(h('p', { class: 'login-help muted' }, 'Nothing was changed just now. If you already used this link, the password you set with it is your password. If not, your password is still the one you had.'));
    card.appendChild(h('a', { class: 'btn btn-quiet', href: '/login' }, 'Go to sign-in'));
  } else if (machine.state === 'password') {
    const form = h('form', { id: 'f-newpw', novalidate: true });
    const pw = h('input', { class: 'input', id: 'in-pw', name: 'password', type: 'password', autocomplete: 'new-password', required: true, minlength: '12' });
    const rules = h('ul', { class: 'pw-rules', id: 'pw-rules', 'aria-live': 'polite' });
    let failed = machine.failedRule; // the rule the server refused the last try for
    const sync = () => {
      el.clear(rules);
      for (const r of passwordRules(pw.value, { email: machine.email, failed })) {
        rules.appendChild(h('li', { class: r.ok ? 'ok' : null, 'data-rule': r.id, 'data-failed': r.id === failed ? '1' : null },
          r.id === failed ? `${r.label} (this is the rule that was not met)` : r.label));
      }
    };
    pw.addEventListener('input', () => { failed = null; sync(); }); sync();
    form.appendChild(h('p', { class: 'step-label' }, icon('key'), machine.needsCode ? 'Step 1 of 2' : 'New password'));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-pw' }, 'Choose a new password'), pw, rules));
    { const eb = errBox(); if (eb) form.appendChild(eb); }
    form.appendChild(h('button', { class: 'btn btn-primary', type: 'submit' }, machine.needsCode ? 'Continue' : 'Save new password'));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const unmet = unmetRule(pw.value, { email: machine.email });
      if (unmet) { // refused on the page, nothing sent: say which rule and mark its row
        machine = resetMachine(machine, { tag: 'PASSWORD_REFUSED', message: unmet.message, failedRule: unmet.id });
        render();
        return;
      }
      chosen = pw.value;
      if (machine.needsCode) { machine = resetMachine(machine, { tag: 'PASSWORD_CHOSEN' }); render(); return; }
      await send('');
    });
    card.appendChild(h('h1', null, 'Choose a new password'));
    { const w = who(); if (w) card.appendChild(w); }
    card.appendChild(h('p', { class: 'login-alt muted' }, machine.needsCode
      ? 'Then confirm it is you with your authenticator app or a recovery code.'
      : 'After this you sign in and set up your authenticator app again.'));
    card.appendChild(form);
  } else if (machine.state === 'code') {
    const form = h('form', { id: 'f-code', novalidate: true });
    const rec = !!machine.useRecovery;
    const code = h('input', { class: 'input mono', id: 'in-code', name: 'code', type: 'text',
      inputmode: rec ? 'text' : 'numeric', autocomplete: rec ? 'off' : 'one-time-code',
      autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', autofocus: true, required: true, 'aria-describedby': 'code-help' });
    form.appendChild(h('p', { class: 'step-label' }, icon('key'), 'Step 2 of 2'));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-code' }, rec ? 'Recovery code' : 'Authenticator code'), code,
      h('span', { class: 'help', id: 'code-help' }, rec
        ? 'Type one of the recovery codes you saved when you set up your account, with its dash. Each code works once.'
        : 'Type the 6-digit code your authenticator app shows now.')));
    { const eb = errBox(); if (eb) form.appendChild(eb); }
    form.appendChild(h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save new password'));
    const swap = h('button', { class: 'btn btn-quiet small login-switch', type: 'button' },
      rec ? 'Use my authenticator app instead' : 'Lost your phone? Use a recovery code');
    swap.addEventListener('click', () => { machine = resetMachine(machine, { tag: 'TOGGLE_RECOVERY' }); render(); });
    form.appendChild(swap);
    const back = h('button', { class: 'btn btn-quiet small login-switch', type: 'button' }, 'Choose a different password');
    back.addEventListener('click', () => { chosen = ''; machine = resetMachine(machine, { tag: 'BACK' }); render(); });
    form.appendChild(back);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const typed = code.value.replace(/\s+/g, ''); // apps show "123 456"
      if (!typed) {
        machine = resetMachine(machine, { tag: 'SUBMIT_FAIL', message: rec ? 'Type one of your recovery codes.' : 'Type the 6-digit code from your authenticator app.' });
        render();
        return;
      }
      await send(typed);
    });
    card.appendChild(h('h1', null, 'Confirm it is you'));
    { const w = who(); if (w) card.appendChild(w); }
    card.appendChild(h('p', { class: 'login-alt muted' }, 'A reset link is not enough by itself. Your new password is saved once this code is accepted.'));
    card.appendChild(form);
    card.appendChild(h('p', { class: 'login-help muted' }, 'No authenticator and no recovery codes? Ask the person who runs this BALM server to recover your account.'));
  } else if (machine.state === 'done') {
    card.appendChild(h('h1', null, 'Your password was changed'));
    { const w = who(); if (w) card.appendChild(w); }
    card.appendChild(h('p', { class: 'login-alt' }, 'Every device that was signed in to this account has been signed out.'));
    card.appendChild(h('p', { class: 'login-help muted' }, machine.enrollNext
      ? 'Next, sign in with your new password. You will set up your authenticator app again and get new recovery codes.'
      : 'Sign in with your new password and your authenticator code.'));
    card.appendChild(h('a', { class: 'btn btn-primary', href: '/login' }, 'Go to sign-in'));
  }

  root.setAttribute('class', 'login-wrap balm-logo-auth');
  const layout = h('div', { class: 'balm-logo-layout balm-logo-compact' });
  layout.appendChild(card);
  root.appendChild(layout);
  const field = card.querySelector(machine.state === 'code' ? '#in-code' : '#in-pw');
  if (field) field.focus({ preventScroll: true });
  // Same dressing as the sign-in page; it only looks at the step name it is given.
  const shown = { password: 'credentials', code: 'totp', done: 'done' }[machine.state];
  if (shown) signon.present(root, { state: shown });
}

(async function boot() {
  if (!root) return;
  try { await loadIcons(); } catch { /* icons optional */ }
  render();
  if (!token) { machine = resetMachine(machine, { tag: 'PEEK_FAIL' }); render(); return; }
  try {
    const data = await call('GET', `/api/auth/reset/${encodeURIComponent(token)}`);
    machine = resetMachine(machine, { tag: 'PEEK_OK', data });
  } catch (e) {
    machine = resetMachine(machine, e && (e.code === 'network' || !e.status)
      ? { tag: 'PEEK_FAIL', message: 'BALM could not be reached. Check your connection, then open the link again.' }
      : { tag: 'PEEK_FAIL' });
  }
  render();
})();
