/* Native dirty-checked regressions for the real Account page. Run with node --test.
 * The shared account/kit DOM has no HTMLInputElement state: augment ONLY this
 * document's nodes. In browsers a user/property write dirties checked; changing
 * the checked attribute subsequently changes the default, NOT the live value.
 * No runtime transformation, copied handler, browser, network or private fixture.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, emit, nativeChange } from './native_dom_fixture.mjs';
export { installNativeDom, emit, nativeChange } from './native_dom_fixture.mjs';


installNativeDom();
// Relative URLs derive from the candidate test file, including paths with #/%/spaces.
const accountURL = new URL('../../../static/lanes/account/page.js', import.meta.url);
const { page, default: account } = await import(accountURL.href);
const { h } = await import(new URL('../../../static/kit/balm.js', import.meta.url).href);

const flush = () => new Promise((resolve) => setImmediate(resolve));

const TEXTS = [
  { scope: 'ai_processing', title: 'AI processing', plain: 'Synthetic AI consent text.',
    allows: 'Local processing.', stops: 'AI processing stops.' },
  { scope: 'share_clinician', title: 'Clinician sharing', plain: 'Synthetic sharing consent text.',
    allows: 'Share with your care team.', stops: 'Sharing stops.' },
];

async function mountConsents(t, { allows = {}, canonical, writeError } = {}) {
  const doc = installNativeDom();
  const calls = [];
  const state = { ai_processing: false, share_clinician: false, ...allows };
  const api = async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/account/summary') return {
      profile: { email: 'native@example.test', display_name: 'Synthetic native member', role: 'member' },
      sessions_active: 1, last_export: { state: 'never' },
    };
    if (path === '/api/account/consent-texts') return { version: 'synthetic-1', texts: TEXTS, allows: { ...state } };
    if (path === '/api/account/consents' && opts.method === 'PUT') {
      if (writeError) throw writeError;
      Object.assign(state, opts.body.consents);
      if (canonical) Object.assign(state, canonical);
      return { consents: { ...state } };
    }
    throw new Error(`Unexpected synthetic API request: ${path}`);
  };
  const root = page({ api, user: { id: 'synthetic-native-member', role: 'member' } });
  doc.body.appendChild(root);
  t.after(() => {
    // Exercise the real kit toast/dialogs but cancel their timers on teardown.
    for (const close of doc.body.querySelectorAll('.toast-x')) close.click();
    for (const dialog of doc.body.querySelectorAll('dialog')) {
      const cancel = dialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel');
      if (cancel) cancel.click();
    }
    account.unmount();
    root.remove();
  });
  await flush();
  const tab = root.querySelectorAll('button').find((b) => b.dataset.tab === 'consents');
  assert.ok(tab, 'actual Account Consents tab exists');
  await emit(tab, 'click');
  await flush();
  assert.equal(root.querySelectorAll('.consent-row').length, TEXTS.length, 'real consent pane loaded');
  return {
    doc, root, calls, state,
    box(scope = 'ai_processing') {
      const row = root.querySelectorAll('.consent-row').find((n) => n.dataset.scope === scope);
      assert.ok(row, `consent row ${scope}`);
      const box = row.querySelector('input[type="checkbox"]');
      assert.ok(box, 'real readback selector resolves the actual input');
      return box;
    },
    writes: () => calls.filter((c) => c.method === 'PUT'),
  };
}

function answerDialog(doc, confirm) {
  const dialog = doc.body.querySelector('dialog');
  assert.ok(dialog, 'withdrawal requires the real kit confirmation dialog');
  assert.equal(dialog.open, true);
  assert.match(dialog.textContent, /Turn off "AI processing"\?/);
  assert.match(dialog.textContent, /AI processing stops\./);
  const button = dialog.querySelectorAll('button').find((b) => b.textContent === (confirm ? 'Turn it off' : 'Cancel'));
  assert.ok(button);
  button.click();
}

function assertLive(box, expected) {
  assert.equal(box.checked, expected, 'live native checked must be reconciled');
  assert.equal(box.hasAttribute('checked'), expected, 'default attribute is reconciled too');
  assert.equal(box.dataset.on, expected ? '1' : '0', 'saved state marker follows canonical state');
}

function assertFailure(fixture, message) {
  const toast = fixture.doc.body.querySelector('.toast');
  assert.ok(toast && toast.classList.contains('fail'), 'safe failure feedback is visible');
  assert.equal(toast.querySelector('span').textContent, message);
  assert.doesNotMatch(fixture.doc.body.textContent, /Consent (allowed|withdrawn)/, 'no false success feedback');
  assert.equal(fixture.doc.body.querySelector('script'), null, 'feedback remains text, not markup');
}

test('native fixture: dirty checked is independent of its original default attribute', () => {
  const doc = installNativeDom();
  const box = doc.createElement('input');
  box.setAttribute('type', 'checkbox');
  assert.equal(box.checked, false);
  box.setAttribute('checked', '');
  assert.equal(box.checked, true, 'pristine defaults initialize the live state');
  box.checked = false;
  assert.equal(box.hasAttribute('checked'), true, 'native uncheck retains original checked attribute');
  assert.equal(box.defaultChecked, true);
  box.setAttribute('checked', '');
  assert.equal(box.checked, false, 'attribute writes cannot reset a dirty live property');
  box.checked = true;
  box.removeAttribute('checked');
  assert.equal(box.checked, true, 'attribute removals cannot reset a dirty live property');
  assert.equal(box.defaultChecked, false);
  assert.equal(h('div') instanceof Node, true, 'existing kit/strict DOM retained');
});

test('native consent event guard: persisted checked attribute cannot silently reallow a withdrawal', async (t) => {
  const f = await mountConsents(t, { allows: { ai_processing: true } });
  const box = f.box();
  assertLive(box, true);
  const changed = nativeChange(box, false);
  assert.equal(box.checked, false);
  assert.equal(box.hasAttribute('checked'), true, 'EXPLICIT observed native property/attribute divergence');
  assert.equal(f.writes().length, 0, 'no write before confirmed withdrawal');
  answerDialog(f.doc, true);
  await changed;
  assert.deepEqual(f.writes().map((c) => [c.path, c.body]), [
    ['/api/account/consents', { consents: { ai_processing: false } }],
  ]);
  assert.equal(f.state.ai_processing, false);
  assertLive(box, false);
  const toast = f.doc.body.querySelector('.toast');
  assert.ok(toast.classList.contains('hold'));
  assert.equal(toast.querySelector('span').textContent, 'Consent withdrawn');
});

test('native consent persisted cancellation: no write and dirty live checked true restored', async (t) => {
  const f = await mountConsents(t, { allows: { ai_processing: true } });
  const box = f.box();
  const changed = nativeChange(box, false);
  assert.equal(box.hasAttribute('checked'), true, 'persisted allow retains its original attribute');
  assert.equal(box.checked, false);
  answerDialog(f.doc, false);
  await changed;
  assert.equal(f.writes().length, 0);
  assertLive(box, true);
  assert.equal(f.doc.body.querySelector('.toast'), null, 'cancel is not a successful write');
});

test('native consent cancel guard: restoring checked does not rely on the event or readback guards', async (t) => {
  const f = await mountConsents(t, { allows: { ai_processing: true } });
  const box = f.box();
  box.checked = true;
  box.removeAttribute('checked'); // valid dirty state; isolate cancel from the old OR event expression
  const changed = nativeChange(box, false);
  assert.equal(box.hasAttribute('checked'), false);
  answerDialog(f.doc, false);
  await changed;
  assert.equal(f.writes().length, 0, 'cancellation never reaches canonical readback or failure rollback');
  assertLive(box, true);
});

test('native consent readback guard: canonical values replace provisional and other dirty scope properties', async (t) => {
  const f = await mountConsents(t, {
    allows: { ai_processing: false, share_clinician: false },
    canonical: { ai_processing: false, share_clinician: true },
  });
  const box = f.box();
  const other = f.box('share_clinician');
  other.checked = false; // dirty other scope: attribute changes alone must not update this live value
  const changed = nativeChange(box, true);
  assert.equal(box.checked, true, 'provisional allow before API readback');
  assert.equal(f.doc.body.querySelector('dialog'), null, 'allow never uses cancellation restoration');
  await changed;
  assert.deepEqual(f.writes().map((c) => c.body), [{ consents: { ai_processing: true } }]);
  assertLive(box, false);
  assertLive(other, true);
});

for (const previous of [false, true]) {
  test(`native consent rollback guard: failed ${previous ? 'revoke' : 'allow'} restores previous live boolean and safe feedback`, async (t) => {
    const message = previous ? 'Synthetic revoke refused.' : '<b>Synthetic allow refused.</b>';
    const f = await mountConsents(t, { allows: { ai_processing: previous }, writeError: new Error(message) });
    const box = f.box();
    // The revoke edge intentionally has no default attribute so the old event
    // OR cannot mask a missing failure-rollback property assignment.
    box.checked = previous;
    if (previous) box.removeAttribute('checked');
    const changed = nativeChange(box, !previous);
    if (previous) answerDialog(f.doc, true);
    else assert.equal(f.doc.body.querySelector('dialog'), null);
    await changed;
    assert.deepEqual(f.writes().map((c) => c.body), [{ consents: { ai_processing: !previous } }]);
    assertLive(box, previous);
    assert.equal(f.state.ai_processing, previous, 'failed write cannot alter saved state');
    assertFailure(f, message);
    assert.equal(f.doc.body.querySelector('b'), null, 'error markup is displayed literally');
  });
}
