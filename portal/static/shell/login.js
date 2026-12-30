/* BALM login — email+password -> TOTP or recovery code; invite acceptance with live
 * password rules, TOTP enrollment (server QR SVG + manual key), recovery codes shown once.
 * The flow is a pure state machine (reducer) + a thin DOM layer. No innerHTML; the QR SVG
 * arrives as SVG text from the server and is mounted via DOMParser + adoptNode. */
import { h, el, icon, loadIcons, ApiError } from '../kit/balm.js';
import { onboardingPath, safeNext } from './router.mjs';
import { signon } from './signon_motion.js'; // presentation only: it dresses what render() has drawn

/* ------------------------------------------------ pure state machine (tested) */

/* states:
 *  invite      : on /invite/<token>; form = display_name + password
 *  deadinvite  : on /invite/<token> when the server says, as the page opens, that the link
 *                cannot be used: the reason and what to do, no form
 *  credentials : email + password
 *  totp        : code entry (TOTP or recovery code)
 *  enroll      : QR + manual key + confirm code (first login / after invite accept)
 *  recovery    : recovery codes shown once (copy / download)
 *  done        : success; caller redirects using the server onboarding state
 * panels (machine.panel): a screen shown ON TOP of a state after the session exists. The
 * state stays what it was, so the step the person is on (and what signon_motion.js draws
 * for it) does not jump back; screenOf() says which screen is up.
 *  newapp      : signed in with a recovery code and asked for help: password + one more
 *                recovery code start a new authenticator (then enroll -> recovery)
 *  notice      : something the server says the person must be told (an account recovered
 *                by the operator); it stays until they press the button
 * events (tags): SUBMIT_CREDENTIALS_OK {challenge, enroll?...}, SUBMIT_FAIL {message, failedRule?},
 *  SUBMIT_CODE_OK {recovery_codes?, notices?, csrf?}, CODE_REJECTED {message}, TOGGLE_RECOVERY,
 *  TOGGLE_NEWAPP, NEWAPP_OK {enroll_token, qr_svg, secret}, NEWAPP_SKIP, NOTICE_SEEN,
 *  INVITE_OK {challenge, qr_svg, secret}, INVITE_DEAD {rule}, CONTINUE
 */
export const initialState = (mode) => ({ state: mode === 'invite' ? 'invite' : 'credentials', panel: null, error: null, challenge: null, qrSvg: null, secret: null, recoveryCodes: null, email: '', useRecovery: false, newApp: false, notices: null, csrf: null, failedRule: null });

/** The screen that is up: a panel when there is one, else the state. */
export const screenOf = (s) => (s && (s.panel || s.state)) || null;

/* The last step before leaving the page: a pending notice is shown first. */
const finish = (s) => (s.notices && s.notices.length
  ? { ...s, panel: 'notice', error: null, busy: false }
  : { ...s, state: 'done', panel: null, error: null, busy: false });

export function loginMachine(s, ev) {
  if (!s) return s;
  switch (ev.tag) {
    case 'SET_EMAIL':
      return { ...s, email: ev.email };
    case 'SUBMIT_FAIL':
      return { ...s, state: s.state, error: ev.message || 'That did not work. Try again.', failedRule: ev.failedRule || null, busy: false };
    case 'CODE_REJECTED':
      /* The code step is over: back to the password step, with the email kept and
       * the reason shown. That is when the sign-in challenge is gone (it ran out, or
       * was used already) or sign-in is paused after too many wrong codes. A wrong
       * code alone does not end the step: the server keeps the challenge, so that is
       * SUBMIT_FAIL and the person types the code again on the same screen. */
      if (s.panel || (s.state !== 'totp' && s.state !== 'enroll')) return s;
      return { ...s, state: 'credentials', challenge: null, qrSvg: null, secret: null, useRecovery: false,
        error: ev.message || 'That code was not accepted. Sign in again.', busy: false };
    case 'TOGGLE_RECOVERY':
      /* The code field is a number pad for authenticator codes; recovery codes
       * have letters and a dash, so the person switches the field to text. */
      if (s.panel || s.state !== 'totp') return s;
      return { ...s, useRecovery: !s.useRecovery, newApp: false, error: null };
    case 'TOGGLE_NEWAPP':
      /* Only with a recovery code: "I no longer have my authenticator app". */
      if (s.panel || s.state !== 'totp' || !s.useRecovery) return s;
      return { ...s, newApp: !s.newApp };
    case 'SUBMIT_CREDENTIALS_OK': {
      const d = ev.data || {};
      if (d.step === 'enroll') return { ...s, state: 'enroll', error: null, challenge: d.challenge, qrSvg: d.qr_svg || null, secret: d.secret || null, busy: false };
      if (d.step === 'totp') return { ...s, state: 'totp', error: null, challenge: d.challenge, useRecovery: false, newApp: false, busy: false };
      return { ...s, state: 'totp', error: null, challenge: null, useRecovery: false, newApp: false, busy: false };
    }
    case 'INVITE_DEAD':
      /* Asked when the page opens: the link cannot be used, so the form is never shown. */
      if (s.state !== 'invite') return s;
      return { ...s, state: 'deadinvite', deadRule: String(ev.rule || ''), error: null, busy: false };
    case 'INVITE_OK':
      /* F-UX-1: carry the invited identity into enroll/recovery — after the
       * invite accept, the email is no longer on screen unless we keep it. */
      return { ...s, state: 'enroll', error: null, challenge: ev.data && ev.data.challenge, qrSvg: ev.data && ev.data.qr_svg, secret: ev.data && ev.data.secret, email: ev.email || s.email || '', busy: false };
    case 'SUBMIT_CODE_OK': {
      const codes = ev.data && Array.isArray(ev.data.recovery_codes) ? ev.data.recovery_codes : null;
      const onboardingState = ev.data && ev.data.onboarding_state;
      const notices = ev.data && Array.isArray(ev.data.notices) && ev.data.notices.length ? ev.data.notices : null;
      const next = { ...s, onboardingState, notices, csrf: (ev.data && ev.data.csrf) || s.csrf || null };
      if (codes) return { ...next, state: 'recovery', panel: null, error: null, recoveryCodes: codes, newApp: false, busy: false };
      /* Signed in with a recovery code and asked for help with a lost authenticator. */
      if (s.state === 'totp' && !s.panel && s.useRecovery && s.newApp) return { ...next, panel: 'newapp', error: null, busy: false };
      return finish(next);
    }
    case 'NEWAPP_OK': {
      /* The server made a new authenticator secret: the set-up screen takes over
       * (the same one as after an invite), and ends with new recovery codes. */
      if (s.panel !== 'newapp') return s;
      const d = ev.data || {};
      return { ...s, state: 'enroll', panel: null, error: null, challenge: d.enroll_token || d.challenge || null, qrSvg: d.qr_svg || null, secret: d.secret || null, newApp: false, busy: false };
    }
    case 'NEWAPP_SKIP':
      return s.panel === 'newapp' ? finish({ ...s, panel: null, newApp: false }) : s;
    case 'NOTICE_SEEN':
      return s.panel === 'notice' ? finish({ ...s, panel: null, notices: null }) : s;
    case 'CONTINUE':
      if (s.state === 'recovery' && !s.panel) return finish(s);
      return s;
    default:
      return s;
  }
}

/** Live password rules (client view of the server's argon2 policy, CONTRACT §5:
 *  min 12 chars, reject common passwords). Returns [{id, label, ok}]. */
const COMMON = new Set(['password', 'password1', 'qwertyuiop', 'letmein', 'balm password', 'correcthorse', 'synthetic password']);
/** opts.email: the account's email, when the page knows it; the server refuses a
 *  password that contains its name, so the rule is shown and checked here too.
 *  opts.failed: the rule the SERVER refused the last try for (see ruleRow); that
 *  row stays unmet until the person changes the password, whatever this page's
 *  own, shorter list says. */
export function passwordRules(pw, opts = {}) {
  const s = String(pw == null ? '' : pw);
  const norm = s.trim().toLowerCase();
  const common = COMMON.has(norm) || COMMON.has(norm.replace(/\d+$/, ''));
  const rules = [
    { id: 'len', label: 'At least 12 characters', ok: s.length >= 12 },
    { id: 'mixed', label: 'Contains letters and numbers', ok: /[a-zA-Z]/.test(s) && /\d/.test(s) },
    { id: 'common', label: 'Not a common password', ok: s.length > 0 && !common },
  ];
  const email = String(opts.email || '').trim().toLowerCase();
  const local = email.split('@')[0];
  if (email && local.length >= 6) {
    rules.push({ id: 'email', label: 'Does not contain your email name', ok: s.length > 0 && !norm.includes(local) && !norm.includes(email) });
  }
  if (opts.failed) for (const r of rules) if (r.id === opts.failed) r.ok = false;
  return rules;
}
export function passwordOk(pw, opts) { return passwordRules(pw, opts).every((r) => r.ok); }

/** The first rule on the page's own list that a password does not meet, with the
 *  sentence that says so; null when it meets them all. The page refuses such a
 *  password before anything is sent, so it has to say which rule it was. */
export function unmetRule(pw, opts = {}) {
  const row = passwordRules(pw, { email: opts.email }).find((r) => !r.ok);
  if (!row) return null;
  const message = {
    len: 'The password must be at least 12 characters long.',
    mixed: 'The password must contain both letters and numbers.',
    common: 'That password is too easy to guess. Choose a different one.',
    email: 'The password must not contain your email name. Choose a different one.',
  }[row.id] || 'The password does not meet the rules above.';
  return { id: row.id, message };
}

/** The server names the rule it refused a password for (`error.rule`, e.g.
 *  "password_common"). Which row of the list on the page that is. */
export function ruleRow(rule) {
  return { password_too_short: 'len', password_common: 'common', password_has_email: 'email' }[String(rule || '')] || null;
}

/** Plain words for each reason the server can refuse an invite or a new
 *  password (`error.rule`); null when the server sent none (an older server). */
export function ruleMessage(rule) {
  return {
    invite_unknown: 'This invite link is not recognised. Check that you opened the whole link, or ask your administrator for a new one.',
    invite_expired: 'This invite link has expired. Ask your administrator for a new one.',
    invite_used: 'This invite link was already used. If you already created your account, sign in instead.',
    invite_revoked: 'This invite was withdrawn. Ask your administrator for a new one.',
    account_exists: 'This email already has a BALM account. Sign in instead.',
    password_too_short: 'The password must be at least 12 characters long.',
    password_too_long: 'That password is too long. Use fewer than 1,000 characters.',
    password_blank: 'The password cannot be only spaces.',
    password_common: 'That password is on the list of common passwords, so it is too easy to guess. Choose a different one.',
    password_has_email: 'The password must not contain your email name. Choose a different one.',
  }[String(rule || '')] || null;
}

/** What the page says INSTEAD of the form when the invite link cannot be used
 *  (`error.rule` of GET /api/auth/invite/<token>): which it is and what to do.
 *  `signIn`: the way on is the sign-in page, not a new invite. A reason this
 *  page does not know (or none, from an older server) gets the general words. */
export function deadInviteText(rule) {
  const known = {
    invite_unknown: { text: 'This invite link is not recognised. It may not have been opened in full: open it again from your invitation. If it still does not work, ask whoever invited you for a new link.', signIn: false },
    invite_expired: { text: 'This invite link has run out of time. Invite links work for three days. Ask whoever invited you for a new link.', signIn: false },
    invite_used: { text: 'This invite link was already used to create an account. If that was you, sign in. If it was not you, tell whoever invited you.', signIn: true },
    invite_revoked: { text: 'This invite was withdrawn. Ask whoever invited you for a new link.', signIn: false },
    account_exists: { text: 'This email already has a BALM account. Sign in instead. If you forgot your password, ask whoever invited you to reset it.', signIn: true },
  }[String(rule || '')];
  return known || { text: 'This invite link cannot be used. Ask whoever invited you for a new link.', signIn: false };
}

/** Said when sign-in is paused and the server sent no sentence of its own. */
export const CODE_PAUSED = 'Too many wrong codes. To keep your account safe, sign-in is paused. Try again in 15 minutes.';

/** Plain words for a failed sign-in step; the server's own messages ("invalid
 *  email or password", "invalid or expired challenge", "account locked; …")
 *  never reach the page as written. The one exception is the pause after too
 *  many wrong codes (`code_locked`): that sentence says how many minutes are
 *  left and is written by the server to be shown as it is.
 *  step: 'credentials' | 'code' | 'enroll' | 'invite'. */
export function loginMessage(err, step) {
  const code = err && err.code;
  const status = (err && err.status) || 0;
  const said = String((err && err.message) || '').trim();
  const text = said.toLowerCase();
  if (code === 'network' || !status) return 'BALM could not be reached. Check your connection and try again.';
  if (code === 'code_locked') return said || CODE_PAUSED;
  // Starting a new authenticator while signed in: the server writes these two to be
  // shown as they are (a wrong password or code; the pause after too many of them).
  if (step === 'newapp' && (code === 'reauth_failed' || code === 'reauth_locked') && said) return said;
  if (status === 429 || code === 'rate_limited') {
    return text.includes('address')
      ? 'Too many sign-in tries from this network. Wait 15 minutes, then try again.'
      : 'Too many wrong tries, so this account is locked for 15 minutes. Wait, then try again.';
  }
  if (code === 'csrf') return 'This page is out of date. Reload it and try again.';
  if (status >= 500) return 'BALM is having trouble right now. Try again in a minute.';
  if (step === 'newapp') {
    if (status === 401) return 'You were signed out. Sign in again, then set up your new authenticator from Account.';
    return 'A new authenticator could not be started. Check your password and your recovery code and try again.';
  }
  if (step === 'credentials') {
    return status === 401
      ? 'That email and password do not match. Check both and try again.'
      : 'Type your email address and your password, then try again.';
  }
  if (step === 'code' || step === 'enroll') {
    if (text.includes('totp code first')) return 'Setting up needs the six-digit code from your authenticator app, not a recovery code. Type that code and try again.';
    // A wrong code: the sign-in is still open, so the person types it again here.
    if (code === 'code_rejected') {
      return step === 'enroll'
        ? 'That code did not match. Type the newest code your app shows and try again.'
        : 'That code was not accepted. Type the newest code from your app, or a recovery code, and try again.';
    }
    if (text.includes('challenge')) return 'That took too long, so sign-in was stopped. Sign in again with your password.';
    return step === 'enroll'
      ? 'That code did not match. Sign in again, then type the newest code your app shows.'
      : 'That code was not accepted. Sign in again, then type the newest code from your app, or a recovery code.';
  }
  if (step === 'invite') {
    const named = ruleMessage(err && err.rule);
    if (named) return named;
    if (text.includes('invite')) return 'This invite link has expired or was already used. Ask your administrator for a new one.';
    if (text.includes('common')) return 'That password is too easy to guess. Choose a different one.';
    if (text.includes('email')) return 'The password must not contain your email name.';
    if (text.includes('at least')) return 'The password must be at least 12 characters long.';
    if (text.includes('at most')) return 'That password is too long. Use fewer than 1,000 characters.';
    if (text.includes('whitespace')) return 'The password cannot be only spaces.';
    return 'Your account could not be created. Check the password rules and try again.';
  }
  return 'That did not work. Please try again.';
}

/** After a refused code: is the code step over, so the person must start again
 *  at the password step? A wrong code is not the end (401 `code_rejected`: the
 *  server keeps the sign-in challenge until its own time runs out), and neither
 *  is the wrong kind of code during set-up (400). It is over when sign-in is
 *  paused after too many wrong codes (`code_locked`), and on any other 401: the
 *  challenge has run out or was used already. Anything else (no connection, a
 *  server fault) may be retried in place. */
export function codeAttemptSpent(err) {
  const status = (err && err.status) || 0;
  const code = err && err.code;
  if (code === 'code_locked') return true;
  if (code === 'code_rejected') return false;
  return status === 401;
}

/** Where sign-in lands: onboarding when the server says so, else the card the
 *  session ended on (?next=, checked by safeNext), else home. */
export function landingPath(onboardingState, search) {
  const dest = onboardingPath(onboardingState);
  if (dest !== '/home') return dest;
  let next = null;
  try { next = new URLSearchParams(String(search || '')).get('next'); } catch { next = null; }
  return safeNext(next) || dest;
}

/** What a notice from the server says, in plain words. `at` is when it happened. */
export function noticeText(notice) {
  const kind = notice && notice.kind;
  let day = '';
  try {
    const when = new Date(String((notice && notice.at) || ''));
    if (!Number.isNaN(when.getTime())) day = when.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' });
  } catch { day = ''; }
  const on = day ? `On ${day} the` : 'The';
  if (kind === 'operator_recovery') {
    return `${on} operator of this BALM server recovered this account because its password, authenticator and recovery codes were reported lost. `
      + 'The old password, authenticator and recovery codes were replaced and every device was signed out. '
      + 'If you asked for this, there is nothing more to do. If you did not, tell your administrator now: someone else may have asked in your name. '
      + 'This is also written in your access history, under Account.';
  }
  return `${on} way this account is signed in to was changed by the people who run this BALM server. Your access history, under Account, has the details.`;
}

/* ------------------------------------------------ DOM layer */

const root = document.getElementById('login-root');
if (document.head && !document.getElementById('balm-logo-css')) {
  document.head.appendChild(h('link', { id: 'balm-logo-css', rel: 'stylesheet', href: '/static/kit/balm-logo.css' }));
  const favicon = document.head.querySelector('link[rel="icon"]');
  if (favicon) favicon.setAttribute('href', '/static/kit/mark.svg');
}
let machine = initialState(window.location.pathname.startsWith('/invite/') ? 'invite' : 'credentials');
let inviteToken = window.location.pathname.startsWith('/invite/') ? window.location.pathname.split('/')[2] : null;
let inviteEmail = null;
let inviteName = ''; // the display name as typed: a refused password must not wipe it

/* Asked once, as the page opens (GET /api/auth/invite/<token>):
 *  - a usable link -> {email}: the page shows which email the invite is for (F-UX-2);
 *  - a link that cannot be used (404) -> {dead: rule}: the page says so instead of the form;
 *  - no answer (offline, a server fault, too many requests) -> {}: the form is shown as
 *    before, and the server still decides when it is sent. */
async function peekInviteEmail(token) { // the name is pinned; it now also says when the link is dead
  try {
    const res = await fetch(`/api/auth/invite/${encodeURIComponent(token)}`, { headers: { Accept: 'application/json' } });
    const body = await res.json().catch(() => null);
    if (res.status === 404) return { dead: (body && body.error && typeof body.error.rule === 'string' && body.error.rule) || 'invite_dead' };
    if (!res.ok) return {};
    const data = body && body.ok && body.data ? body.data : body;
    return data && typeof data.email === 'string' ? { email: data.email } : {};
  } catch { return {}; }
}

async function post(path, body, csrf) {
  let res;
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json' };
  if (csrf) headers['X-BALM-CSRF'] = csrf; // only the steps after sign-in have one
  try {
    res = await fetch(path, { method: 'POST', credentials: 'same-origin', headers, body: JSON.stringify(body) });
  } catch { throw new ApiError('network', 0, 'network error'); }
  let data = null;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok || (data && data.ok === false)) {
    const msg = data && data.error && data.error.message ? data.error.message : `Sign-in failed (${res.status}).`;
    const failure = new ApiError(data && data.error ? data.error.code : 'internal', res.status, msg);
    if (data && data.error && typeof data.error.rule === 'string') failure.rule = data.error.rule; // which rule failed
    throw failure;
  }
  return data && data.ok === true && data.data !== undefined ? data.data : data;
}

function qrNode(svgText) {
  if (!svgText) return null;
  try {
    const doc = new DOMParser().parseFromString(String(svgText), 'image/svg+xml');
    if (!doc.documentElement || doc.querySelector('parsererror')) return null;
    const node = document.adoptNode(doc.documentElement);
    node.setAttribute('role', 'img');
    node.setAttribute('aria-label', 'QR code to scan with your authenticator app');
    return node;
  } catch { return null; }
}

function downloadText(name, text) {
  const blob = new Blob([text], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = h('a', { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function errBox() {
  return machine.error ? h('div', { class: 'form-error', role: 'alert' }, machine.error) : null;
}

/** F-UX-1: the "you are signing in as" strip — V4's .who (avatar chip + text),
 * shown live once the email field is filled so nobody wonders which account
 * they are about to unlock. */
export function whoLineEl(email, lead) {
  const e = String(email || '').trim();
  if (!e) return null;
  const initial = (e.match(/[a-zA-Z0-9]/) || ['?'])[0].toUpperCase();
  return h('p', { class: 'who', 'data-who': '1' },
    h('span', { class: 'av', 'aria-hidden': 'true' }, initial),
    h('span', null, `${lead || 'Signing in as'} `, h('b', null, e)));
}

function render() {
  if (!root) return; // module imported outside a browser (node --test)
  el.clear(root);
  const card = h('div', { class: 'login-card' });
  // h() does not create SVG <image> nodes; an HTML-namespaced image is invisible.
  const brandImage = document.createElementNS('http://www.w3.org/2000/svg', 'image');
  for (const [key, value] of Object.entries({ href: '/static/kit/mark.svg', width: '32', height: '32' })) {
    brandImage.setAttribute(key, value);
  }

  const brand = h('div', { class: 'login-brand' },
    h('svg', { class: 'mark', viewBox: '0 0 32 32', 'aria-hidden': 'true' },
      brandImage),
    h('span', { class: 'word' }, 'BALM'));

  const submitBtn = (label, formId) => h('button', { class: 'btn btn-primary', type: 'submit', form: formId }, label);
  const screen = screenOf(machine);

  if (screen === 'invite') {
    const form = h('form', { id: 'f-invite', novalidate: true });
    const name = h('input', { class: 'input', id: 'in-name', name: 'display_name', type: 'text', autocomplete: 'name', required: true, value: inviteName });
    const pw = h('input', { class: 'input', id: 'in-pw', name: 'password', type: 'password', autocomplete: 'new-password', required: true, minlength: '12' });
    const rules = h('ul', { class: 'pw-rules', id: 'pw-rules', 'aria-live': 'polite' });
    /* The rule the server refused the last try for stays unmet (and says so)
     * until the person types a different password. */
    let failed = machine.failedRule;
    const sync = () => {
      el.clear(rules);
      for (const r of passwordRules(pw.value, { email: inviteEmail, failed })) {
        rules.appendChild(h('li', { class: r.ok ? 'ok' : null, 'data-rule': r.id, 'data-failed': r.id === failed ? '1' : null },
          r.id === failed ? `${r.label} (this is the rule that was not met)` : r.label));
      }
    };
    pw.addEventListener('input', () => { failed = null; sync(); }); sync();
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-name' }, 'Display name'), name));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-pw' }, 'Choose a password'), pw, rules));
    { const eb = errBox(); if (eb) form.appendChild(eb); } // ORCH fix: errBox() is null when there is no error
    form.appendChild(submitBtn('Create account'));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      inviteName = name.value;
      const unmet = unmetRule(pw.value, { email: inviteEmail });
      if (unmet) { machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: unmet.message, failedRule: unmet.id }); render(); return; }
      try {
        const data = await post('/api/auth/invite/accept', { token: inviteToken, password: pw.value, display_name: name.value });
        machine = loginMachine(machine, { tag: 'INVITE_OK', data, email: inviteEmail });
      } catch (e) { machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: loginMessage(e, 'invite'), failedRule: ruleRow(e && e.rule) }); }
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Create your BALM account'));
    card.appendChild(h('p', { class: 'login-alt muted' }, 'Choose a password, then set up your authenticator app.'));
    if (inviteEmail) card.appendChild(whoLineEl(inviteEmail, 'This invite is for'));
    card.appendChild(form);
  } else if (screen === 'deadinvite') {
    /* No form: nothing typed here could be accepted. */
    const dead = deadInviteText(machine.deadRule);
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'This invite link cannot be used'));
    card.appendChild(h('p', { class: 'login-alt', role: 'alert', 'data-dead': machine.deadRule || 'invite_dead' }, dead.text));
    card.appendChild(h('p', { class: 'login-help muted' }, 'No account was created and nothing was changed.'));
    card.appendChild(h('a', { class: dead.signIn ? 'btn btn-primary' : 'btn btn-quiet', href: '/login' },
      dead.signIn ? 'Go to sign-in' : 'I already have an account: sign in'));
  } else if (screen === 'credentials') {
    const form = h('form', { id: 'f-cred', novalidate: true });
    const email = h('input', { class: 'input', id: 'in-email', name: 'email', type: 'email', autocomplete: 'username', required: true, value: machine.email });
    const pw = h('input', { class: 'input', id: 'in-pw', name: 'password', type: 'password', autocomplete: 'current-password', required: true });
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-email' }, 'Email'), email));
    const whoSlot = h('div', { id: 'who-slot', 'aria-live': 'polite' });
    form.appendChild(whoSlot);
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-pw' }, 'Password'), pw));
    { const eb = errBox(); if (eb) form.appendChild(eb); } // ORCH fix: errBox() is null when there is no error
    form.appendChild(submitBtn('Continue'));
    form.appendChild(h('p', { class: 'login-help muted' }, 'Forgot your password? Ask your administrator for a reset link.'));
    form.appendChild(h('p', { class: 'login-help muted' }, 'Have an invite? Use the link we sent you.'));
    const syncWho = () => {
      machine = loginMachine(machine, { tag: 'SET_EMAIL', email: email.value });
      el.clear(whoSlot);
      const w = whoLineEl(email.value);
      if (w) whoSlot.appendChild(w);
    };
    email.addEventListener('input', syncWho);
    syncWho();
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      syncWho(); // password managers can fill the field without an input event
      if (!email.value.trim() || !pw.value) {
        machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: 'Type your email address and your password.' });
        render();
        return;
      }
      try {
        const data = await post('/api/auth/login', { email: email.value, password: pw.value });
        machine = loginMachine(machine, { tag: 'SUBMIT_CREDENTIALS_OK', data });
      } catch (e) { machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: loginMessage(e, 'credentials') }); }
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Sign in'));
    card.appendChild(h('p', { class: 'login-alt muted' }, 'Your records, your keys, your proof.'));
    card.appendChild(form);
  } else if (screen === 'totp') {
    const form = h('form', { id: 'f-totp', novalidate: true });
    /* One field, two kinds of code. Authenticator codes are six digits (number
     * pad on a phone); recovery codes have letters and a dash, which a number
     * pad cannot type, so the person switches the field with the button below. */
    const rec = !!machine.useRecovery;
    const code = h('input', { class: 'input mono', id: 'in-code', name: 'code', type: 'text',
      inputmode: rec ? 'text' : 'numeric', autocomplete: rec ? 'off' : 'one-time-code',
      autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false',
      autofocus: true, required: true, 'aria-describedby': 'code-help' });
    form.appendChild(h('p', { class: 'step-label' }, icon('key'), 'Second step'));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-code' }, rec ? 'Recovery code' : 'Authenticator code'), code,
      h('span', { class: 'help', id: 'code-help' }, rec
        ? 'Type one of the recovery codes you saved when you set up your account, with its dash. Each code works once.'
        : 'Type the 6-digit code your authenticator app shows now.')));
    { const eb = errBox(); if (eb) form.appendChild(eb); } // ORCH fix: errBox() is null when there is no error
    form.appendChild(submitBtn('Verify'));
    const swap = h('button', { class: 'btn btn-quiet small login-switch', type: 'button' },
      rec ? 'Use my authenticator app instead' : 'Lost your phone? Use a recovery code');
    swap.addEventListener('click', () => { machine = loginMachine(machine, { tag: 'TOGGLE_RECOVERY' }); render(); });
    if (rec) {
      /* Off unless ticked: signing in with a recovery code works as it always has. */
      const box = h('input', { type: 'checkbox', id: 'in-newapp', name: 'newapp' });
      box.checked = !!machine.newApp;
      box.addEventListener('change', () => { machine = loginMachine(machine, { tag: 'TOGGLE_NEWAPP' }); });
      form.appendChild(h('label', { class: 'login-help', for: 'in-newapp' }, box,
        ' I no longer have my authenticator app. After I sign in, help me set up a new one.'));
    }
    form.appendChild(swap);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const typed = code.value.replace(/\s+/g, ''); // apps show "123 456"
      if (!typed) {
        machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: rec ? 'Type one of your recovery codes.' : 'Type the 6-digit code from your authenticator app.' });
        render();
        return;
      }
      try {
        const data = await post('/api/auth/totp', { challenge: machine.challenge, code: typed });
        machine = loginMachine(machine, { tag: 'SUBMIT_CODE_OK', data });
      } catch (e) {
        machine = loginMachine(machine, { tag: codeAttemptSpent(e) ? 'CODE_REJECTED' : 'SUBMIT_FAIL', message: loginMessage(e, 'code') });
      }
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Enter your code'));
    if (machine.email) card.appendChild(whoLineEl(machine.email));
    card.appendChild(form);
  } else if (screen === 'enroll') {
    const form = h('form', { id: 'f-enroll', novalidate: true });
    const code = h('input', { class: 'input mono', id: 'in-code', name: 'code', type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', required: true });
    form.appendChild(h('p', { class: 'step-label' }, icon('key'), 'Scan this with your authenticator app'));
    const qrBox = h('div', { class: 'qr-box' });
    const qr = qrNode(machine.qrSvg);
    if (qr) qrBox.appendChild(qr); else qrBox.appendChild(h('p', { class: 'muted' }, 'The QR code could not be drawn. Type the key below into your app instead.'));
    form.appendChild(qrBox);
    if (machine.secret) {
      const secretRow = h('div', { class: 'field' });
      secretRow.appendChild(h('label', { for: 'in-secret' }, 'Cannot scan? Type this key into the app'));
      const sec = h('code', { class: 'mono', id: 'in-secret' }, machine.secret);
      const copyBtn = h('button', { class: 'btn btn-quiet small', type: 'button' }, 'Copy');
      copyBtn.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(machine.secret); copyBtn.textContent = 'Copied'; } catch { copyBtn.textContent = 'Copy failed'; }
      });
      secretRow.appendChild(h('div', { class: 'cluster' }, sec, copyBtn));
      form.appendChild(secretRow);
    }
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-code' }, 'Enter the code your app shows'), code));
    { const eb = errBox(); if (eb) form.appendChild(eb); } // ORCH fix: errBox() is null when there is no error
    form.appendChild(submitBtn('Confirm code'));
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const typed = code.value.replace(/\s+/g, '');
      if (!typed) {
        machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: 'Type the 6-digit code your authenticator app shows.' });
        render();
        return;
      }
      try {
        const data = await post('/api/auth/totp', { challenge: machine.challenge, code: typed });
        machine = loginMachine(machine, { tag: 'SUBMIT_CODE_OK', data });
      } catch (e) {
        machine = loginMachine(machine, { tag: codeAttemptSpent(e) ? 'CODE_REJECTED' : 'SUBMIT_FAIL', message: loginMessage(e, 'enroll') });
      }
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Set up your authenticator app'));
    if (machine.email) card.appendChild(whoLineEl(machine.email));
    card.appendChild(form);
  } else if (screen === 'recovery') {
    const list = h('div', { class: 'rcodes' });
    for (const c of machine.recoveryCodes) list.appendChild(h('code', null, c));
    const copy = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Copy codes');
    copy.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(machine.recoveryCodes.join('\n')); copy.textContent = 'Copied'; } catch { copy.textContent = 'Copy failed'; }
    });
    const dl = h('button', { class: 'btn btn-quiet', type: 'button' }, 'Download .txt');
    dl.addEventListener('click', () => downloadText('balm-recovery-codes.txt', `BALM recovery codes (shown once)\n${machine.recoveryCodes.join('\n')}\n`));
    const cont = h('button', { class: 'btn btn-primary', type: 'button' }, 'I saved my codes');
    cont.addEventListener('click', () => { machine = loginMachine(machine, { tag: 'CONTINUE' }); render(); });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Recovery codes'));
    if (machine.email) card.appendChild(whoLineEl(machine.email)); // F-UX-1: recovery also names the account
    card.appendChild(h('p', { class: 'login-alt muted' }, 'Shown once. Store them somewhere safe — each works a single time.'));
    card.appendChild(list);
    card.appendChild(h('div', { class: 'cluster' }, copy, dl, cont));
  } else if (screen === 'newapp') {
    /* Signed in with a recovery code. A new authenticator is started the way the
     * Account page does it: the password again and a second factor, here one
     * more recovery code (each works once). */
    const form = h('form', { id: 'f-newapp', novalidate: true });
    const pw = h('input', { class: 'input', id: 'in-pw', name: 'password', type: 'password', autocomplete: 'current-password', required: true });
    const code = h('input', { class: 'input mono', id: 'in-code', name: 'code', type: 'text', inputmode: 'text', autocomplete: 'off',
      autocapitalize: 'none', autocorrect: 'off', spellcheck: 'false', required: true, 'aria-describedby': 'code-help' });
    form.appendChild(h('p', { class: 'step-label' }, icon('key'), 'Set up a new authenticator'));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-pw' }, 'Your password'), pw));
    form.appendChild(h('div', { class: 'field' }, h('label', { for: 'in-code' }, 'Another recovery code'), code,
      h('span', { class: 'help', id: 'code-help' }, 'Type a recovery code you have not used yet, with its dash. The one you just signed in with is used up.')));
    { const eb = errBox(); if (eb) form.appendChild(eb); }
    form.appendChild(submitBtn('Continue'));
    const skip = h('button', { class: 'btn btn-quiet small login-switch', type: 'button' }, 'Not now');
    skip.addEventListener('click', () => { machine = loginMachine(machine, { tag: 'NEWAPP_SKIP' }); render(); });
    form.appendChild(skip);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const typed = code.value.replace(/\s+/g, '');
      if (!pw.value || !typed) {
        machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: 'Type your password and one of your unused recovery codes.' });
        render();
        return;
      }
      try {
        const data = await post('/api/account/totp/re-enroll', { password: pw.value, code: typed }, machine.csrf);
        machine = loginMachine(machine, { tag: 'NEWAPP_OK', data });
      } catch (err) { machine = loginMachine(machine, { tag: 'SUBMIT_FAIL', message: loginMessage(err, 'newapp') }); }
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'You are signed in'));
    if (machine.email) card.appendChild(whoLineEl(machine.email, 'Signed in as'));
    card.appendChild(h('p', { class: 'login-alt muted' }, 'After Continue you scan a new QR code. Your old authenticator stops working once you confirm a code from the new one, and you get new recovery codes.'));
    card.appendChild(form);
  } else if (screen === 'notice') {
    const list = h('div', { class: 'stack' });
    for (const n of machine.notices || []) list.appendChild(h('p', { 'data-notice': String(n && n.kind) }, noticeText(n)));
    const seen = h('button', { class: 'btn btn-primary', type: 'button' }, 'I have read this');
    seen.addEventListener('click', async () => {
      // Best effort: if this does not reach the server the notice is shown again next time.
      try { await post('/api/auth/notices/seen', {}, machine.csrf); } catch { /* shown again at the next sign-in */ }
      machine = loginMachine(machine, { tag: 'NOTICE_SEEN' });
      render();
    });
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Please read this first'));
    if (machine.email) card.appendChild(whoLineEl(machine.email, 'Signed in as'));
    card.appendChild(list);
    card.appendChild(seen);
  } else if (screen === 'done') {
    // Back to the card the session ended on (?next=), unless onboarding is due.
    window.location.assign(landingPath(machine.onboardingState, window.location.search));
    card.appendChild(brand);
    card.appendChild(h('h1', null, 'Signed in'));
    card.appendChild(h('p', { class: 'login-alt muted' }, 'Taking you to BALM…'));
  }

  root.setAttribute('class', 'login-wrap balm-logo-auth');
  const firstTime = machine.state === 'invite' || machine.state === 'enroll' || machine.state === 'recovery';
  const layout = h('div', { class: firstTime ? 'balm-logo-layout' : 'balm-logo-layout balm-logo-compact' });
  if (firstTime) {
    layout.appendChild(h('figure', { class: 'balm-logo-hero' },
      h('img', { src: '/static/brand/brand-hero.png', width: '1024', height: '1024',
        alt: 'OPERATION / TREE OF LIFE / GENOMICS • EVIDENCE • BALM. Gold leafy tree, DNA double-helix trunk and sage roots.',
        decoding: 'sync' }),
      h('figcaption', { class: 'balm-logo-caption' }, 'GENOMICS • EVIDENCE • BALM')));
  }
  layout.appendChild(card);
  root.appendChild(layout);
  // Back on the password step with the email already known (a refused code):
  // the cursor belongs in the password field.
  // An invite whose password was refused, with the name already typed: the same.
  const first = (machine.state === 'credentials' && machine.email && card.querySelector('#in-pw'))
    || (machine.state === 'invite' && machine.error && inviteName && card.querySelector('#in-pw'))
    || card.querySelector('input, button:not([type=submit])');
  if (first && (machine.panel || (machine.state !== 'totp' && machine.state !== 'enroll'))) first.focus({ preventScroll: true });
  // Still on a code step after a refused code: the person types it again, so
  // the cursor goes back into the (now empty) code field.
  const again = !machine.panel && (machine.state === 'totp' || machine.state === 'enroll') && machine.error && card.querySelector('#in-code');
  if (again) again.focus({ preventScroll: true });
  // Motion and the step ribbon (signon_motion.js): after the card is complete and the
  // cursor is placed. It reads machine.state only, moves no field and never throws.
  signon.present(root, machine);
}

(async function boot() {
  try { await loadIcons(); } catch { /* icons optional */ }
  if (machine.state === 'invite' && inviteToken) {
    const peek = await peekInviteEmail(inviteToken);
    if (peek.dead) machine = loginMachine(machine, { tag: 'INVITE_DEAD', rule: peek.dead });
    else inviteEmail = peek.email || null;
  }
  if (inviteEmail) machine = { ...machine, email: inviteEmail }; // F-UX-1: identity known from the peek
  render();
})();
