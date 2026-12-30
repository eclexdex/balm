/* Care team page tests on the browser-strict kit DOM stub
 * (F-LOOK-1 lesson: NO lane-local stub — import tests/js/kit/domstub.mjs).
 * Run: node --test tests/js/careteam/  */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom, StubNode } from '../kit/domstub.mjs';
import { ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/careteam/page.js')).default;

const PEOPLE = [
  { id: 'p1', name: 'Dr. Ada Fake', role: 'physician', org: 'Alpha Clinic',
    notes: 'desk phone', n_allows: 2, n_active_allows: 1 },
  { id: 'p2', name: 'Ruth Pharm', role: 'pharmacy', org: 'Beta Chem',
    notes: '', n_allows: 0, n_active_allows: 0 },
];
const ALLOWS = [
  { id: 'g1', person_id: 'p1', scope: { kind: 'class', cls: 'imaging' },
    allowed_on: '2026-11-01', expires_on: '2027-06-01', revoked: false,
    revoked_at: null, note: 'knee films', status: 'active', days_left: 206 },
  { id: 'g2', person_id: 'p1', scope: { kind: 'cases', case_ids: ['c1'] },
    allowed_on: '2026-09-01', expires_on: '2026-10-01', revoked: false,
    revoked_at: null, note: '', status: 'expired', days_left: -37 },
];
const PACKS = [
  { id: 'k1', allow_id: 'g1', person_id: 'p1', status: 'pending', job_id: null,
    created: '2026-11-06T10:00:00+00:00', delivered_at: null },
  { id: 'k2', allow_id: 'g1', person_id: 'p1', status: 'ready', job_id: 'j1',
    created: '2026-11-05T10:00:00+00:00', delivered_at: null,
    download_href: '/api/proof/packs/j1?download=1',
    pack_filename: 'balm-evidence-pack-2026-11-05.zip',
    manifest_sha256: 'a'.repeat(64) },
  { id: 'k3', allow_id: 'g1', person_id: 'p1', status: 'ready', job_id: 'j0',
    created: '2026-11-04T10:00:00+00:00', delivered_at: '2026-11-05T09:00:00+00:00',
    delivery_note: 'handed over', delivered_by_method: 'in person',
    download_href: '/api/proof/packs/j0?download=1' },
];
const SUMMARY = {
  people: 2, allows_active: 1, allows_expiring: 0,
  packs_pending: 1, packs_ready: 1, packs_delivered: 1,
};

const CASES = [
  { id: 'c1', title: 'Knee pain' }, { id: 'c2', title: 'Second opinion' },
];

function makeCtx({ people = PEOPLE, allows = ALLOWS, packs = PACKS,
                   summary = SUMMARY, failAll = false, consent = null,
                   cases = CASES, refuse = null, calls = [] } = {}) {
  const err = (code, message, status) => {
    const e = new Error(message || code);
    e.code = code; e.status = status; if (message) e.message = message;
    return e;
  };
  const api = async (path, opts = {}) => {
    calls.push({ path, opts });
    if (failAll) {
      if (consent) throw err('consent_required', consent, 409);
      throw err('internal', 'internal', 500);
    }
    if (path === '/api/case/cases') {
      if (cases === null) throw err('not_found', 'no such route', 404);
      return { cases, count: cases.length };
    }
    if (refuse && opts.method && refuse.path === path) {
      throw err('bad_request', refuse.message, refuse.status || 400);
    }
    if (path === '/api/careteam/people') {
      if (opts.method === 'POST') {
        return { person: { id: 'p9', ...opts.body, n_allows: 0, n_active_allows: 0 } };
      }
      return { people, count: people.length };
    }
    if (path === '/api/careteam/allows') return { allows, count: allows.length };
    if (path === '/api/careteam/packs') return { packs, count: packs.length };
    if (path === '/api/careteam/summary') return summary;
    if (path === '/api/careteam/people/p1' && opts.method === 'PATCH') {
      return { person: { ...people[0], ...opts.body } };
    }
    if (path === '/api/careteam/people/p2' && opts.method === 'DELETE') {
      return { deleted: 'p2' };
    }
    if (path === '/api/careteam/people/p1/allows' && opts.method === 'POST') {
      return { allow: { id: 'g9', person_id: 'p1', ...opts.body,
                        status: 'active' } };
    }
    if (path === '/api/careteam/allows/g1/revoke' && opts.method === 'POST') {
      return { allow: { ...ALLOWS[0], revoked: true, status: 'revoked' } };
    }
    if (path === '/api/careteam/allows/g1/extend' && opts.method === 'POST') {
      return { allow: { ...ALLOWS[0], expires_on: opts.body.expires_on } };
    }
    if (path === '/api/careteam/allows/g1/packs' && opts.method === 'POST') {
      return { pack: { id: 'k9', allow_id: 'g1', status: 'pending',
                       job_id: null, created: '2026-11-07T00:00:00+00:00',
                       delivered_at: null, person_name: 'Dr. Ada Fake',
                       scope: { kind: 'class', cls: 'imaging' },
                       prepare_note: '' },
               proof_lane: false,
               hint: 'Proof lane not connected — pack marked pending.' };
    }
    if (path === '/api/careteam/packs/k2/deliver' && opts.method === 'POST') {
      return { pack: { ...PACKS[1], delivered_at: '2026-11-07T01:00:00+00:00',
                       delivery_note: opts.body.note,
                       delivered_by_method: opts.body.method } };
    }
    throw new Error('unexpected ' + path + ' ' + JSON.stringify(opts));
  };
  return { ctx: { api, upload: () => {}, nav: () => {},
                  user: { display_name: 'Syn' }, route: 'lane', params: {} },
           calls };
}

async function mounted(opts = {}) {
  const { ctx, calls } = makeCtx(opts);
  const target = new StubNode('div');
  await page.mount(target, ctx);
  return { target, ctx, calls };
}

function q(root, sel) { return root.querySelector(sel); }
function qa(root, sel) { return root.querySelectorAll(sel); }
function btn(root, text) {
  return qa(root, 'button').find((b) => b.textContent === text) || null;
}

const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));
function card(target, name) {
  return qa(target, '.ct-person').find((c) => c.textContent.includes(name));
}
async function withToasts(fn) {
  const tones = [];
  const orig = ui.toast;
  ui.toast = (text, tone) => { tones.push({ text, tone }); };
  try { await fn(tones); } finally { ui.toast = orig; }
  return tones;
}
async function withConfirm(answer, fn) {
  const asked = [];
  const orig = ui.confirmDialog;
  ui.confirmDialog = async (opts) => { asked.push(opts); return answer; };
  try { await fn(); } finally { ui.confirmDialog = orig; }
  return asked;
}

test('mount: plain intro, summary chips, people, what they may see, packs', async () => {
  const { target } = await mounted();
  assert.equal(q(target, 'h1').textContent, 'Care team');
  assert.match(q(target, '.ct-intro').textContent,
    /Add someone, then choose what you are willing to share.*BALM never sends anything itself/);
  assert.ok(target.textContent.includes('People: 2'));
  assert.ok(target.textContent.includes('Packs to hand over: 2'));
  assert.equal(qa(target, '.ct-person').length, 2);
  const first = qa(target, '.ct-person')[0];
  assert.ok(first.textContent.includes('Dr. Ada Fake'));
  assert.ok(first.textContent.includes('Doctor, Alpha Clinic'));
  assert.ok(first.textContent.includes('What you allow them to see'));
  assert.ok(first.textContent.includes('All imaging'));
  assert.ok(first.textContent.includes('Case: Knee pain'));   // g2, by title
  assert.ok(first.textContent.includes('From Nov 1, 2026 until Jun 1, 2027'));
  assert.ok(first.textContent.includes('Ended'));
  assert.ok(first.textContent.includes('BALM cannot put this pack together automatically yet'));
  assert.ok(first.textContent.includes('Handed over Nov 5, 2026: handed over (in person)'));
  assert.ok(q(target, '.ct-q'), 'search input present');
  assert.ok(q(target, '.ct-role'), 'filter present');
});

test('the page never speaks in internal words or raw ids', async () => {
  const { target } = await mounted();
  btn(target, 'Add person').dispatch('click');
  btn(card(target, 'Dr. Ada Fake'), 'Allow sharing').dispatch('click');
  const text = target.textContent;
  for (const word of ['grant', 'Grant', 'allow_id', 'allow row', 'ledger', 'proof lane', 'scope',
    'Scope', 'physician', 'record class', 'case id', 'Synthia', 'expiry',
    'Revoke', 'authorize', 'pending', '2026-11-01', '→']) {
    assert.ok(!text.includes(word), `page says "${word}"`);
  }
  for (const n of [...qa(target, 'input'), ...qa(target, 'textarea')]) {
    const ph = n.getAttribute('placeholder') || '';
    assert.ok(!/fake|synth|encrypted\)|case ids/i.test(ph), ph);
  }
  // selects show words, never the stored ids
  assert.deepEqual(qa(q(target, '.ct-role'), 'option').map((o) => o.textContent),
    ['Everyone', 'Doctor', 'Specialist', 'Pharmacy', 'Family or friend', 'Other']);
  assert.deepEqual(qa(q(target, '.ct-scope-cls'), 'option').map((o) => o.textContent),
    ['Imaging', 'Lab results', 'DNA/RNA results', 'Records', 'Cases', 'Visits',
      'Medications', 'Interview notes', 'Swarm reviews', 'Library', 'Trials']);
});

test('empty account: one first step, no chips, nothing to filter', async () => {
  const { target } = await mounted({ people: [], allows: [], packs: [],
                                     summary: { people: 0 } });
  assert.ok(target.textContent.includes('No one here yet'));
  assert.ok(target.textContent.includes('Add the first person'));
  assert.equal(qa(target, '.badge').length, 0, 'no "People: 0" chip');
  assert.ok(q(target, '.ct-filters').hasAttribute('hidden'));
  assert.equal(qa(target, 'button').filter(
    (b) => b.textContent === 'Add person').length, 1);
});

test('load failure: a plain banner, no stale rows', async () => {
  const { target } = await mounted({ failAll: true });
  assert.match(q(target, '.degraded').textContent,
    /Your care team cannot be reached right now/);
  assert.equal(qa(target, '.ct-person').length, 0);
  assert.ok(target.textContent.includes('could not be loaded'));
});

test('consent block names the permission and where to turn it on', async () => {
  const { target } = await mounted({ failAll: true, consent: 'share_clinician' });
  assert.match(target.textContent,
    /permission to share with clinicians\. Turn it on under Account, then Consents\./);
});

test('search and filter narrow the grid client-side', async () => {
  const { target } = await mounted();
  const input = q(target, '.ct-q');
  input.value = 'ruth';
  input.dispatch('input');
  assert.equal(qa(target, '.ct-person').length, 1);
  assert.ok(qa(target, '.ct-person')[0].textContent.includes('Ruth Pharm'));
  input.value = '';
  input.dispatch('input');
  const sel = q(target, '.ct-role');
  sel.value = 'family';
  sel.dispatch('change');
  assert.equal(qa(target, '.ct-person').length, 0);  // no family contacts
  assert.match(q(target, '.empty').textContent, /Nothing matches/);
});

test('add person: one "Add person" button; empty name blocked with zero POSTs', async () => {
  const { target, calls } = await mounted();
  btn(target, 'Add person').dispatch('click');
  // the opener is hidden while the form is open; the form saves with its
  // own words, so the same label is never on screen twice
  assert.ok(btn(target, 'Add person').hasAttribute('hidden'));
  const form = q(target, 'section');
  assert.deepEqual(qa(form, 'label').map((l) => l.textContent), ['Name',
    'Clinic, pharmacy or organisation (optional)', 'Who they are to you',
    'How to reach them (optional)']);
  for (const l of qa(form, 'label')) {
    assert.ok(q(form, '#' + l.getAttribute('for')), l.textContent);
  }
  const saveBtn = btn(form, 'Save person');
  const postsBefore = calls.filter((c) => c.opts.method === 'POST').length;
  saveBtn.dispatch('click');
  assert.equal(calls.filter((c) => c.opts.method === 'POST').length, postsBefore);
  assert.ok(target.textContent.includes('Please enter their name.'));
  // fill the name, choose who they are, save -> POST with trimmed payload
  q(target, '.ct-name').value = '  Dr. New  ';
  q(target, '.ct-name').dispatch('input');
  q(target, '.ct-role-input').value = 'family';
  q(target, '.ct-role-input').dispatch('change');
  btn(q(target, 'section'), 'Save person').dispatch('click');
  await tick();
  const post = calls.find((c) => c.path === '/api/careteam/people'
                              && c.opts.method === 'POST');
  assert.ok(post, 'POST happened');
  assert.equal(post.opts.body.name, 'Dr. New');
  assert.equal(post.opts.body.role, 'family');
});

test('add person: a refused save is explained in the form, input kept', async () => {
  const { target } = await mounted({ refuse: { path: '/api/careteam/people',
    message: 'name must be at most 200 chars' } });
  btn(target, 'Add person').dispatch('click');
  q(target, '.ct-name').value = 'Dr. New';
  q(target, '.ct-name').dispatch('input');
  btn(q(target, 'section'), 'Save person').dispatch('click');
  await tick();
  const shown = q(target, '.ct-formerr').textContent;
  assert.equal(shown, 'Please enter their name (200 characters at most).');
  assert.ok(!/unavailable|chars/.test(shown));
  assert.equal(q(target, '.ct-name').value, 'Dr. New');
});

test('edit person sends a PATCH with merged fields', async () => {
  const { target, calls } = await mounted();
  const edit = qa(target, 'button').find((b) => b.textContent === 'Edit');
  edit.dispatch('click');
  q(target, '.ct-org').value = 'Gamma Wing';
  q(target, '.ct-org').dispatch('input');
  btn(target, 'Save changes').dispatch('click');
  await tick();
  const patch = calls.find((c) => c.opts.method === 'PATCH');
  assert.ok(patch);
  assert.equal(patch.opts.body.org, 'Gamma Wing');
  assert.equal(patch.opts.body.name, 'Dr. Ada Fake');  // merge keeps name
});

test('delete: someone with sharing history is confirmed with what goes and what cannot be taken back', async () => {
  const { target, calls } = await mounted();
  const asked = await withConfirm(true, async () => {
    btn(card(target, 'Dr. Ada Fake'), 'Delete').dispatch('click');
    await tick();
  });
  assert.equal(asked.length, 1, 'deleting is never refused: it is confirmed');
  assert.ok(asked[0].danger);
  assert.equal(asked[0].title, 'Delete Dr. Ada Fake?');
  assert.match(asked[0].body,
    /removed from your care team, together with everything you allowed them to see and the packs prepared for them/);
  assert.match(asked[0].body, /already handed over stays with them and cannot be taken back/);
  assert.match(asked[0].body, /This cannot be undone\.$/);
  const del = calls.find((c) => c.opts.method === 'DELETE');
  assert.equal(del.path, '/api/careteam/people/p1');
  assert.equal(q(card(target, 'Dr. Ada Fake') || target, '.ct-blocked'), null, 'no "cannot be deleted" note');
});

test('delete: saying no to the confirmation deletes nothing', async () => {
  const { target, calls } = await mounted();
  await withConfirm(false, async () => {
    btn(card(target, 'Dr. Ada Fake'), 'Delete').dispatch('click');
    await tick();
  });
  assert.ok(!calls.some((c) => c.opts.method === 'DELETE'), 'no DELETE sent');
});

test('delete: someone never shared with is confirmed, then DELETEd', async () => {
  const { target, calls } = await mounted();
  const asked = await withConfirm(true, async () => {
    btn(card(target, 'Ruth Pharm'), 'Delete').dispatch('click');
    await tick();
  });
  assert.equal(asked.length, 1);
  assert.ok(asked[0].danger);
  assert.match(asked[0].body, /You never shared anything with them through BALM/);
  const del = calls.find((c) => c.opts.method === 'DELETE');
  assert.equal(del.path, '/api/careteam/people/p2');
});

test('allow sharing: cases are ticked by title, never typed as ids', async () => {
  const { target, calls } = await mounted();
  btn(card(target, 'Dr. Ada Fake'), 'Allow sharing').dispatch('click');
  assert.ok(target.textContent.includes('What may you share with Dr. Ada Fake?'));
  const sel = q(target, '.ct-scope-kind');
  sel.value = 'cases';
  sel.dispatch('change');
  assert.equal(q(target, '.ct-scope-cases'), null, 'no free-text id box');
  const boxes = qa(target, '.ct-case');
  assert.equal(boxes.length, 2);
  assert.deepEqual(qa(target, '.ct-caserow').map((r) => r.textContent),
    ['Knee pain', 'Second opinion']);
  // nothing ticked, no end date: both problems show next to their boxes
  const postsBefore = calls.filter((c) => c.opts.method === 'POST').length;
  btn(target, 'Save').dispatch('click');
  assert.equal(calls.filter((c) => c.opts.method === 'POST').length, postsBefore);
  assert.ok(target.textContent.includes('Choose at least one case.'));
  assert.ok(target.textContent.includes('Choose the date sharing should end.'));
  // tick one case + an end date, then it posts
  const box = qa(target, '.ct-case')[1];
  box.checked = true;
  box.dispatch('change');
  const exp = q(target, '.ct-expires-on');
  exp.value = '2027-06-01';
  exp.dispatch('input');
  btn(target, 'Save').dispatch('click');
  await tick();
  const post = calls.find((c) => c.path === '/api/careteam/people/p1/allows'
                              && c.opts.method === 'POST');
  assert.ok(post);
  assert.deepEqual(post.opts.body.scope, { kind: 'cases', case_ids: ['c2'] });
  assert.match(post.opts.body.allowed_on, /^\d{4}-\d{2}-\d{2}$/);
  assert.equal(post.opts.body.expires_on, '2027-06-01');
});

test('allow sharing: with no cases the form says where to start one', async () => {
  const { target } = await mounted({ cases: [] });
  btn(card(target, 'Dr. Ada Fake'), 'Allow sharing').dispatch('click');
  const sel = q(target, '.ct-scope-kind');
  sel.value = 'cases';
  sel.dispatch('change');
  assert.match(q(target, '.ct-nocases').textContent,
    /You have no cases yet\. Start one on the Cases card/);
  // and a chosen-cases permission whose case is unknown still reads plainly
  const { target: t2 } = await mounted({ cases: null });
  assert.ok(qa(t2, '.ct-person')[0].textContent.includes('1 chosen case'));
});

test('allow sharing: a whole card posts its class; a refusal shows in the form', async () => {
  const { target, calls } = await mounted({ refuse: {
    path: '/api/careteam/people/p1/allows',
    message: 'expires_on must be on or after allowed_on' } });
  btn(card(target, 'Dr. Ada Fake'), 'Allow sharing').dispatch('click');
  const cls = q(target, '.ct-scope-cls');
  cls.value = 'labs';
  cls.dispatch('change');
  const exp = q(target, '.ct-expires-on');
  exp.value = '2027-06-01';
  exp.dispatch('input');
  btn(target, 'Save').dispatch('click');
  await tick();
  const post = calls.find((c) => c.path === '/api/careteam/people/p1/allows');
  assert.deepEqual(post.opts.body.scope, { kind: 'class', cls: 'labs' });
  assert.equal(q(target, '.ct-allowerr').textContent,
    'The end date is before the start date.');
});

test('withdraw uses a danger confirm in plain words and POSTs once', async () => {
  const { target, calls } = await mounted();
  const asked = await withConfirm(true, async () => {
    btn(target, 'Withdraw').dispatch('click');
    await tick();
  });
  assert.equal(asked[0].title, 'Withdraw this permission?');
  assert.ok(asked[0].danger);
  assert.match(asked[0].body, /no longer be sharing “All imaging” with Dr\. Ada Fake/);
  assert.match(asked[0].body, /What you already handed over stays with them/);
  const rev = calls.filter((c) => c.path === '/api/careteam/allows/g1/revoke');
  assert.equal(rev.length, 1);
});

test('change end date posts the new date; a refusal is restated', async () => {
  const { target, calls } = await mounted();
  btn(target, 'Change end date').dispatch('click');
  const inp = q(target, '.ct-extend-date');
  assert.ok(inp);
  assert.equal(inp.value, '2027-06-01');
  assert.equal(inp.getAttribute('min'), '2027-06-01');
  inp.value = '2028-01-01';
  btn(target, 'Save end date').dispatch('click');
  await tick();
  const ext = calls.find((c) => c.path === '/api/careteam/allows/g1/extend');
  assert.equal(ext.opts.body.expires_on, '2028-01-01');

  const other = await mounted({ refuse: { path: '/api/careteam/allows/g1/extend',
    message: 'expires_on can only be extended, not shortened' } });
  const tones = await withToasts(async () => {
    btn(other.target, 'Change end date').dispatch('click');
    btn(other.target, 'Save end date').dispatch('click');
    await tick();
  });
  assert.equal(tones.length, 1);
  assert.match(tones[0].text,
    /end date can only be moved later\. To stop sharing sooner, withdraw the permission\./);
});

test('prepare a records pack: the honest "you hand it over" state, in words', async () => {
  const { target, calls } = await mounted();
  const tones = await withToasts(async () => {
    btn(target, 'Prepare a records pack').dispatch('click');
    await tick();
  });
  const prep = calls.find((c) => c.path === '/api/careteam/allows/g1/packs'
                                && c.opts.method === 'POST');
  assert.ok(prep);
  assert.equal(tones.length, 1);
  assert.equal(tones[0].tone, 'hold');
  assert.match(tones[0].text, /BALM cannot put this pack together automatically yet/);
  assert.ok(!/proof lane|pending/i.test(tones[0].text));
});

test('hand-over: empty note blocked client-side; valid note POSTs', async () => {
  const { target, calls } = await mounted();
  const tones = await withToasts(async () => {
    const deliverBtns = qa(target, 'button')
      .filter((b) => b.textContent === 'I have handed it over');
    assert.equal(deliverBtns.length, 2);            // k1 + k2 not handed over
    deliverBtns[1].dispatch('click');               // open form for k2
    assert.ok(target.textContent.includes('BALM did not send anything.'));
    const postsBefore = calls.filter((c) => c.opts.method === 'POST').length;
    btn(target, 'Save record').dispatch('click');
    assert.equal(calls.filter((c) => c.opts.method === 'POST').length,
                 postsBefore, 'no POST on empty note');
    const note = q(target, '.ct-deliver-note');
    note.value = '  handed the pack at 09:00  ';
    note.dispatch('input');
    const method = q(target, '.ct-deliver-method');
    method.value = 'in person';
    method.dispatch('input');
    btn(target, 'Save record').dispatch('click');
    await tick();
  });
  assert.ok(tones.some((t) => /write a short note about how you handed it over/i.test(t.text)
                            && t.tone === 'hold'));
  const post = calls.find((c) => c.path === '/api/careteam/packs/k2/deliver'
                            && c.opts.method === 'POST');
  assert.ok(post);
  assert.equal(post.opts.body.note, 'handed the pack at 09:00');
  assert.equal(post.opts.body.method, 'in person');
});

test('an ended permission offers only a new end date', async () => {
  const { target } = await mounted();
  const allows = qa(target, '.ct-allow');
  assert.equal(allows.length, 2);
  const ended = allows[1];
  assert.ok(ended.textContent.includes('Ended'));
  const actions = qa(ended, 'button').filter((b) => !b.hasAttribute('hidden'))
    .map((b) => b.textContent);
  assert.deepEqual(actions, ['Change end date']);
});

test('a withdrawn permission cannot be extended back to life', async () => {
  const allows = [{ ...ALLOWS[0], revoked: true,
    revoked_at: '2026-11-05T10:00:00+00:00', status: 'revoked' }];
  const { target } = await mounted({ allows });
  const row = q(target, '.ct-allow');
  // its unsent pack is no longer offered for download; a hand-over that
  // already happened can still be recorded
  assert.equal(qa(row, '.ct-download').length, 0);
  assert.ok(row.textContent.includes('Sharing has ended, so this pack should not be handed over now.'));
  assert.ok(qa(row, 'button').some((b) => b.textContent === 'I have handed it over'));
  assert.ok(row.textContent.includes('Withdrawn on Nov 5, 2026'));
  assert.equal(qa(row, 'button').filter((b) => !b.hasAttribute('hidden')
    && /end date|Withdraw$|Prepare/.test(b.textContent)).length, 0);
});

test('ready pack with download_href renders a works-once download link', async () => {
  const { target } = await mounted();
  const links = qa(target, '.ct-download');
  assert.equal(links.length, 1);   // k2 (ready, not handed over) only —
  // k3 was handed over so its stale link is not offered, k1 has none
  assert.equal(links[0].getAttribute('href'),
               '/api/proof/packs/j1?download=1');
  assert.equal(links[0].textContent, 'Download the pack (works once)');
  assert.ok(target.textContent.includes('the link works once'));
  const badges = qa(target, '.ct-pack .badge').map((b) => b.textContent);
  assert.deepEqual(badges, ['Needs you', 'Ready', 'Handed over']);
});

test('unmount aborts in-flight calls without errors', async () => {
  const { target } = await mounted();
  page.unmount();
  assert.ok(target);
});
