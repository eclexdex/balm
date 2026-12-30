/* Browser pass 2026-11-10: an invite link that is refused on opening (withdrawn,
 * used, expired, not recognised) shows no form, yet the page still drew the
 * "Password · Code" step ribbon. A screen with no form is not a step: it keeps
 * the stage and the artwork and has no ribbon. Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { browser, SYN } from './signon_env.mjs';

const M = await import('../../../static/shell/signon_motion.js');

/** The real login.js on /invite/<token>, with a browser the motion module can use;
 *  the server answers the opening question with `reply`. */
async function openInvite(tag, reply, { css = true } = {}) {
  const env = browser({ css });
  const root = env.doc.createElement('div');
  root.setAttribute('id', 'login-root');
  env.doc.body.appendChild(root);
  const location = { pathname: `/invite/${SYN.token}`, search: '', assign() {} };
  globalThis.window = { location, matchMedia: env.win.matchMedia, getComputedStyle: env.win.getComputedStyle };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    if (url === '/static/kit/icons.svg') return { ok: false };
    return { ok: reply.status === 200, status: reply.status, json: async () => reply.body };
  };
  await import(`../../../static/shell/login.js?deadribbon=${tag}`);
  await new Promise((resolve) => setImmediate(resolve));
  return { ...env, root, restore() { globalThis.fetch = originalFetch; } };
}

const refused = (rule) => ({ status: 404, body: { ok: false, error: rule ? { code: 'not_found', message: '', rule } : { code: 'not_found', message: '' } } });
const alive = { status: 200, body: { ok: true, data: { email: SYN.email, role: 'member' } } };

test('the ribbon belongs to the steps: every screen with a form has one, the refused-invite screen has none', () => {
  for (const state of ['invite', 'credentials', 'totp', 'enroll', 'recovery', 'done']) assert.equal(M.hasSteps(state), true, state);
  assert.equal(M.hasSteps('deadinvite'), false);
  assert.equal(M.hasSteps('something-new'), true, 'a screen this module does not know keeps what it had');
});

for (const rule of ['invite_revoked', 'invite_used', 'invite_expired', 'invite_unknown', null]) {
  test(`an invite link that is ${rule || 'refused without a reason'} shows no step ribbon`, async () => {
    const f = await openInvite(`dead-${rule || 'plain'}`, refused(rule));
    try {
      assert.equal(f.root.querySelector('h1').textContent, 'This invite link cannot be used');
      assert.equal(f.root.querySelector('form'), null, 'there is no form');
      assert.equal(f.root.querySelector('.so-steps'), null, 'so there are no steps');
      assert.doesNotMatch(f.root.textContent, /Password|Authenticator|Recovery codes|\bCode\b/);
      // the page is still dressed like the rest of sign-on
      assert.equal(f.root.getAttribute('data-so-state'), 'deadinvite');
      assert.ok(f.root.classList.contains('so-on'));
      assert.ok(f.root.querySelector('.balm-logo-hero'), 'the artwork is beside the card');
      assert.ok(f.root.querySelectorAll('a').find((a) => a.getAttribute('href') === '/login'), 'and the way on is there');
    } finally { f.restore(); }
  });
}

test('an invite link that works keeps its ribbon', async () => {
  const f = await openInvite('alive', alive);
  try {
    assert.ok(f.root.querySelector('form'));
    const ribbon = f.root.querySelector('.so-steps');
    assert.ok(ribbon);
    assert.equal(ribbon.getAttribute('aria-label'), 'Step 1 of 3: Password');
  } finally { f.restore(); }
});

test('a stylesheet that lands late does not bring the ribbon back onto a refused invite', async () => {
  const f = await openInvite('dead-late-css', refused('invite_revoked'), { css: false });
  try {
    assert.equal(f.root.querySelector('.so-steps'), null);
    const link = f.doc.head.querySelectorAll('link').find((l) => l.getAttribute('id') === M.CSS_ID);
    assert.ok(link, 'the page is waiting for its stylesheet');
    f.flags.css = true;
    link.dispatch('load');
    assert.equal(f.root.querySelector('.so-steps'), null, 'still none');
    assert.equal(f.root.querySelector('h1').textContent, 'This invite link cannot be used');
  } finally { f.restore(); }
});
