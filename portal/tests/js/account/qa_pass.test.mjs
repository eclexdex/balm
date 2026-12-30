/* Account lane — 2026-11-09 QA pass: the page loads its stylesheet, speaks in
 * plain words, shows one consent message at a time, keeps the export
 * explanation on screen, and looks further back when a filter comes up empty. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installNativeDom, nativeChange, emit } from './native_dom_fixture.mjs';

/* The lane fixture has a body but no <head>; the stylesheet link needs one. */
function installWithHead() {
  const doc = installNativeDom();
  if (!doc.head) doc.head = doc.createElement('head');
  return doc;
}

const doc0 = installWithHead();
const account = await import('../../../static/lanes/account/page.js');
const admin = await import('../../../static/lanes/account/admin.js');
const { page, ensureCss, roleLabel, areaLabel, historyAreas, historyListEl } = account;

const flush = () => new Promise((resolve) => setImmediate(resolve));
const CSS = '/static/lanes/account/page.css';
const cssLinks = (doc) => [...doc.head.childNodes]
  .filter((n) => n.tagName === 'LINK' && n.getAttribute('href') === CSS);

function ev(seq, category, over = {}) {
  return {
    type: 'event', seq, ts: '2026-11-07T02:03:04', action: `${category}.view`,
    label: `${category} · view`, category,
    actor: { kind: 'self', display: 'You', role: 'self' },
    target_type: null, target_id: null, meta: {}, hash: 'f'.repeat(64),
    ...over,
  };
}

function mount(t, api, user = { id: 'u1', role: 'member', email: 'pat@example.test' }) {
  const doc = installWithHead();
  const root = page({ api, user });
  doc.body.appendChild(root);
  t.after(() => {
    for (const close of doc.body.querySelectorAll('.toast-x')) close.click();
    for (const dialog of doc.body.querySelectorAll('dialog')) {
      const cancel = dialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel');
      if (cancel) cancel.click();
    }
    account.default.unmount();
    root.remove();
  });
  const tab = async (id) => {
    await emit(root.querySelectorAll('button').find((b) => b.dataset.tab === id), 'click');
    await flush();
    await flush();
  };
  return { doc, root, tab };
}

const SUMMARY = {
  profile: { email: 'pat@example.test', display_name: 'Test Patient', role: 'admin' },
  sessions_active: 1, last_export: { state: 'never' },
};

test('the Account and Admin pages link their scoped stylesheet exactly once', () => {
  assert.equal(cssLinks(doc0).length, 0, 'nothing linked before a page is built');
  ensureCss();
  ensureCss();
  assert.equal(cssLinks(doc0).length, 1);
  assert.equal(cssLinks(doc0)[0].getAttribute('rel'), 'stylesheet');

  const doc = installWithHead();
  page({ api: async () => SUMMARY, user: { id: 'u1', role: 'member' } });
  assert.equal(cssLinks(doc).length, 1, 'page() links it');

  const doc2 = installWithHead();
  admin.page({ api: async () => ({ users: [] }), user: { id: 'a1', role: 'admin' } });
  assert.equal(cssLinks(doc2).length, 1, 'the admin console links it too');
});

test('roleLabel / areaLabel: no raw ids on screen', () => {
  assert.equal(roleLabel('admin'), 'Administrator');
  assert.equal(roleLabel('clinician'), 'Clinician');
  assert.equal(roleLabel('member'), 'Member');
  assert.equal(roleLabel(undefined), 'Member');
  assert.equal(areaLabel('auth'), 'Signing in');
  assert.equal(areaLabel('ai'), 'AI assistant');
  assert.equal(areaLabel('lit'), 'Literature team');
  assert.equal(areaLabel('library'), 'Library');
  assert.equal(areaLabel('onboard'), 'Getting started');
  assert.equal(areaLabel('new_thing'), 'New thing');
  assert.equal(areaLabel(''), 'Other');
});

test('historyAreas: the server list plus every area on screen, sorted by its name', () => {
  const group = { type: 'group', count: 2, items: [ev(1, 'imaging'), ev(2, 'case')] };
  const areas = historyAreas(['auth', 'ai', 'consent'], [ev(9, 'records'), group, null]);
  assert.deepEqual(areas, ['ai', 'case', 'consent', 'imaging', 'records', 'auth']);
  assert.deepEqual(areas.map(areaLabel),
    ['AI assistant', 'Cases', 'Consents', 'Imaging', 'Records', 'Signing in']);
  assert.deepEqual(historyAreas(null, null), []);
  assert.deepEqual(historyAreas(['ok', 'Bad Id', '../x'], []), ['ok']);
});

test('an empty page with older entries left says so instead of "nothing"', () => {
  const more = historyListEl({ events: [], page: { has_more: true, next_before_seq: 40 } });
  assert.match(more.textContent, /Show older entries/);
  const none = historyListEl({ events: [], page: { has_more: false } });
  assert.match(none.textContent, /No entries match these filters/);
});

test('profile reads in plain words and opens with what the card is for', async (t) => {
  const { root } = mount(t, async () => SUMMARY);
  await flush();
  assert.match(root.querySelector('.page-head').textContent, /everyone who has touched it/);
  const text = root.textContent;
  assert.ok(text.includes('Administrator'), 'role is a word, not the id');
  assert.ok(!/\badmin\b/.test(root.querySelector('.acct-facts').textContent));
  assert.ok(text.includes('1 device or browser'));
  assert.ok(text.includes('Save name'));
});

test('consents: answers replace each other — toasts never pile up', async (t) => {
  const TEXTS = [
    { scope: 'literature', title: 'Literature', plain: 'Synthetic.', allows: 'Search.', stops: 'No search.' },
    { scope: 'swarm', title: 'Swarm', plain: 'Synthetic.', allows: 'Review.', stops: 'No review.' },
  ];
  const state = { literature: false, swarm: false };
  const api = async (path, opts = {}) => {
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/consent-texts') return { version: 3, texts: TEXTS, allows: { ...state } };
    if (path === '/api/account/consents') { Object.assign(state, opts.body.consents); return { consents: { ...state } }; }
    throw new Error(`unexpected ${path}`);
  };
  const { doc, root, tab } = mount(t, api);
  await tab('consents');
  const boxes = root.querySelectorAll('.consent-row').map((r) => r.querySelector('input[type="checkbox"]'));
  assert.equal(boxes.length, 2);
  await nativeChange(boxes[0], true);
  await nativeChange(boxes[1], true);
  const toasts = doc.body.querySelectorAll('.toast');
  assert.equal(toasts.length, 1, 'one message on screen, not a stack');
  assert.equal(toasts[0].querySelector('span').textContent, 'Consent allowed');
  // the intro explains the switches; the version is a footnote, not the lead
  assert.match(root.textContent, /Each switch below is one thing BALM is allowed to do/);
  assert.match(root.querySelector('.acct-version').textContent, /Wording version 3/);
  assert.doesNotMatch(root.textContent, /Plain-language texts, version/);
});

test('my data: the export explanation stays on screen in every state', async (t) => {
  const { root, tab } = mount(t, async (path) => {
    if (path === '/api/account/summary') return SUMMARY;
    throw new Error(`unexpected ${path}`);
  });
  await tab('mydata');
  const text = root.textContent;
  assert.match(text, /one zip file with a copy of everything BALM holds for you/);
  assert.doesNotMatch(text, /Ready to start\./);
  // deletion says what it means before the button is pressed
  assert.match(text, /destroys the key that unlocks your records/);
  assert.doesNotMatch(text, /crypto-shreds/);
});

test('security: rules are listed, not failed, before typing; plain names for each block', async (t) => {
  const { root, tab } = mount(t, async (path) => {
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/sessions') {
      return { sessions: Array.from({ length: 7 }, (_, i) => ({
        id: `abcdef0${i}1234`, created: `2026-11-0${i + 1}T10:00:00+00:00`,
        last_seen: `2026-11-0${i + 1}T11:00:00+00:00`, revoked: false })) };
    }
    throw new Error(`unexpected ${path}`);
  });
  await tab('security');
  const rules = root.querySelector('[data-role="pw-rules"]').querySelectorAll('li');
  assert.equal(rules.length, 4);
  assert.ok(rules.every((li) => li.getAttribute('class') === 'muted'), 'neutral until something is typed');
  const submit = root.querySelectorAll('button').find((b) => b.textContent === 'Change password');
  assert.equal(submit.hasAttribute('disabled'), true, 'cannot submit an empty form');
  const text = root.textContent;
  assert.match(text, /Set up a new authenticator/);
  assert.match(text, /Make new recovery codes/);
  assert.doesNotMatch(text, /re-enrolment|Regenerate codes|Revoke/);
  // sign-ins: first five, the rest behind one button; no bare session ids as names
  assert.equal(root.querySelectorAll('.acct-session').length, 5);
  const more = root.querySelectorAll('button').find((b) => b.textContent === 'Show all 7');
  assert.ok(more);
  await emit(more, 'click');
  assert.equal(root.querySelectorAll('.acct-session').length, 7);
  assert.match(root.querySelector('.acct-session').textContent, /^Signed in /);
});

test('security: signing a device out asks first, and Cancel sends nothing', async (t) => {
  const calls = [];
  const { doc, root, tab } = mount(t, async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/sessions') {
      return { sessions: [{ id: 'abcdef012345', created: '2026-11-01T10:00:00+00:00',
        last_seen: '2026-11-01T11:00:00+00:00', revoked: false }] };
    }
    throw new Error(`unexpected ${path}`);
  });
  await tab('security');
  const out = root.querySelector('.acct-session').querySelectorAll('button').find((b) => b.textContent === 'Sign out');
  const clicked = emit(out, 'click');
  await flush();
  const dialog = doc.body.querySelector('dialog');
  assert.ok(dialog, 'a confirmation is shown');
  assert.match(dialog.textContent, /you will have to sign in again/);
  dialog.querySelectorAll('button').find((b) => b.textContent === 'Cancel').click();
  await clicked;
  assert.equal(calls.some((c) => /\/revoke$/.test(c.path)), false);
});

test('history: a filter that is empty on the newest page keeps looking further back', async (t) => {
  const calls = [];
  const consentRow = ev(3, 'consent', { label: 'Consent allowed' });
  const api = async (path) => {
    calls.push(path);
    if (path === '/api/account/summary') return SUMMARY;
    if (!path.startsWith('/api/account/history')) throw new Error(`unexpected ${path}`);
    const q = new URLSearchParams(path.split('?')[1]);
    const filtered = q.get('category') === 'consent';
    const before = q.get('before_seq');
    if (!filtered) {
      return { events: [ev(200, 'imaging')], categories: ['auth', 'consent'],
        page: { has_more: true, next_before_seq: 160 } };
    }
    // the consent entry is three pages back
    if (!before) return { events: [], categories: ['auth', 'consent'], page: { has_more: true, next_before_seq: 160 } };
    if (before === '160') return { events: [], categories: ['auth', 'consent'], page: { has_more: true, next_before_seq: 120 } };
    return { events: [consentRow], categories: ['auth', 'consent'], page: { has_more: false, next_before_seq: null } };
  };
  const { root, tab } = mount(t, api);
  await tab('history');
  const area = root.querySelectorAll('select').find((s) => s.getAttribute('aria-label') === 'Filter by area');
  const labels = area.querySelectorAll('option').map((o) => o.textContent);
  assert.deepEqual(labels, ['All areas', 'Consents', 'Imaging', 'Signing in'],
    'areas read as names and include what is on screen (imaging)');
  area.value = 'consent';
  await emit(area, 'change');
  for (let i = 0; i < 6; i += 1) await flush();
  const historyCalls = calls.filter((p) => p.includes('category=consent'));
  assert.equal(historyCalls.length, 3, 'walked back until it found a match');
  assert.ok(historyCalls[2].includes('before_seq=120'));
  assert.equal(root.querySelectorAll('.ev').length, 1);
  assert.ok(root.textContent.includes('Consent allowed'));
  assert.doesNotMatch(root.textContent, /Nothing to show/);
});

/* ---------------- too many wrong tries: the re-check is paused (429 reauth_locked) ----------------
 * After five wrong passwords or codes in 15 minutes the server refuses the
 * next re-check for 15 minutes and says so in one sentence. The page shows that
 * sentence on the form it was typed into, keeps what was typed, and goes
 * nowhere: the person is still signed in. */
const LOCKED = 'Too many wrong tries. To keep your account safe, changes that need your password or code are paused. '
  + 'Try again in 15 minutes. You are still signed in and nothing was changed.';

async function submitPasswordChange(t, refusal) {
  const calls = [];
  const { doc, root, tab } = mount(t, async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/account/summary') return SUMMARY;
    if (path === '/api/account/sessions') return { sessions: [] };
    if (path === '/api/account/password') throw Object.assign(new Error(refusal.message), refusal);
    throw new Error(`unexpected ${path}`);
  });
  const assigns = [];
  const before = globalThis.location;
  globalThis.location = { pathname: '/app/account', search: '', assign(u) { assigns.push(u); } };
  t.after(() => { globalThis.location = before; });
  await tab('security');
  const input = (label) => root.querySelectorAll('input').find((i) => i.getAttribute('aria-label') === label);
  const typed = { 'Current password': 'a-guess-that-is-wrong-1', 'New password': 'new-battery-staple-77',
    'Confirm new password': 'new-battery-staple-77' };
  for (const [label, value] of Object.entries(typed)) {
    input(label).value = value;
    await emit(input(label), 'input');
  }
  const form = root.querySelectorAll('form')
    .find((f) => f.querySelectorAll('button').some((b) => b.textContent === 'Change password'));
  await emit(form, 'submit');
  await flush();
  return { doc, root, form, calls, assigns, input, typed };
}

test('security: too many wrong tries shows the server sentence on the form and stays on the page', async (t) => {
  const { doc, form, calls, assigns, input, typed } = await submitPasswordChange(t,
    { code: 'reauth_locked', status: 429, message: LOCKED });
  assert.equal(calls.filter((c) => c.path === '/api/account/password').length, 1);
  const msg = form.querySelector('.acct-msg');
  assert.equal(msg.textContent, LOCKED, 'the sentence is shown as the server wrote it');
  assert.equal(msg.getAttribute('role'), 'alert');
  assert.deepEqual(assigns, [], 'no redirect: the person is still signed in');
  for (const [label, value] of Object.entries(typed)) assert.equal(input(label).value, value, `${label} is kept`);
  assert.equal(doc.body.querySelectorAll('.toast').length, 0, 'nothing claims the password was changed');
  assert.doesNotMatch(msg.textContent, /reauth|locked|429|rate/i);
});

test('security: a pause that arrives without a sentence still reads in plain words', async (t) => {
  const { form, assigns } = await submitPasswordChange(t, { code: 'reauth_locked', status: 429, message: '' });
  const text = form.querySelector('.acct-msg').textContent;
  assert.match(text, /^Too many wrong tries\./);
  assert.match(text, /You are still signed in and nothing was changed\.$/);
  assert.doesNotMatch(text, /That password is not right|could not be changed/);
  assert.deepEqual(assigns, []);
});

test('security: one wrong password is still the ordinary answer, not the pause', async (t) => {
  const { form, assigns } = await submitPasswordChange(t,
    { code: 'reauth_failed', status: 403, message: 'That password is not right. Nothing was changed.' });
  assert.equal(form.querySelector('.acct-msg').textContent, 'That password is not right. Nothing was changed.');
  assert.deepEqual(assigns, []);
});

/* ---------------------------------------------- access-history area names */
/* The areas the server can write: the first word of every registered audit
 * action (balm/core/audit_fields.py). */
async function serverAreas() {
  const { readFile } = await import('node:fs/promises');
  const src = await readFile(new URL('../../../balm/core/audit_fields.py', import.meta.url), 'utf8');
  const areas = new Set();
  for (const m of src.matchAll(/^_a\(\s*"([a-z_]+)\./gm)) areas.add(m[1]);
  assert.ok(areas.size >= 25 && areas.has('onboard') && areas.has('lit') && areas.has('library'));
  return [...areas].sort();
}

test('the area filter never offers two areas under one name', async () => {
  assert.notEqual(areaLabel('lit'), areaLabel('library'));
  const seen = new Map();
  for (const area of await serverAreas()) {
    const name = areaLabel(area);
    assert.ok(!seen.has(name), `"${name}" is the name of both ${seen.get(name)} and ${area}`);
    seen.set(name, area);
  }
  const names = Object.values(account.AREA_LABELS);
  assert.equal(new Set(names).size, names.length, 'every name in the table is used once');
});

test('getting started is listed by its name, and beside the other areas in order', () => {
  assert.equal(areaLabel('onboard'), 'Getting started');
  assert.equal(areaLabel('ONBOARD'), 'Getting started');
  const areas = historyAreas(['auth', 'onboard', 'lit', 'library'], []);
  assert.deepEqual(areas.map(areaLabel),
    ['Getting started', 'Library', 'Literature team', 'Signing in']);
});
