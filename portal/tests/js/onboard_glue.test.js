import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { installDom } from './kit/domstub.mjs';
import { h } from '../../static/kit/balm.js';
import { resolveRoute, pathFor, onboardingPath } from '../../static/shell/router.mjs';

const doc = installDom();
doc.addEventListener = () => {};
globalThis.window = { addEventListener() {}, location: { pathname: '/login' } };
const { createOnboarding, onboardPosition, ONBOARD_COPY, ONBOARD_FLOW } = await import('../../static/shell/app.js');
const { loginMachine, initialState } = await import('../../static/shell/login.js');
const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
const next = { art: 'consult', consult: 'tune', tune: 'done', done: null };
// the screens inside each stage, written out by hand (not read from the code under test)
const SCREENS = { art: ['welcome'], consult: ['consent', 'questions'], tune: ['record', 'setup'], done: [] };
const FLOW = [{ stage: 'art', steps: ['welcome'] }, { stage: 'consult', steps: ['consent', 'questions'] }, { stage: 'tune', steps: ['record', 'setup'] }];

// Small transport doubles for failure/lifecycle coverage. The real member path is
// separately exercised by tmp/ONB-GLUE-A/e2e.mjs, with no endpoint interception.
function setup(initial = 'art', options = {}) {
  installDom();
  let state = initial, tuned = !!options.tuned, hooks, settle, destroyed = 0;
  // options.screens: the server names the screen inside the stage (as the real one does).
  // Without it the server names only the stage, as an older one would.
  let step = options.screens ? (options.step || SCREENS[initial][0] || null) : undefined;
  const calls = [], navs = [], states = [], arts = [], asked = [];
  const mounted = { consent: null, record: null, setup: null };
  const root = h('main');
  const stateReply = () => {
    const out = { state, next: next[state], steps: Object.keys(next) };
    if (options.screens) Object.assign(out, { step: SCREENS[state].includes(step) ? step : (SCREENS[state][0] || null), flow: FLOW });
    return out;
  };
  const api = async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (options.before) await options.before(path, opts);
    if (path === '/api/onboard/state') return stateReply();
    if (path === '/api/onboard/advance') {
      if (options.advanceFail) throw new Error('offline');
      assert.ok(opts.body.to === next[state] || opts.body.to === state, 'one step only');
      state = opts.body.to;
      return { state };
    }
    if (path === '/api/onboard/step') {
      if (options.stepFail) throw new Error('offline');
      const screens = SCREENS[state];
      const now = stateReply().step;
      assert.ok(screens.includes(opts.body.to) && Math.abs(screens.indexOf(opts.body.to) - screens.indexOf(now)) <= 1, 'one screen only');
      step = opts.body.to;
      return stateReply();
    }
    if (path === '/api/onboard/skip') {
      if (options.skipFail) throw new Error('offline');
      if (!options.skipNoop) state = 'done';
      if (options.skipLost) throw new Error('lost response after commit');
      return { state: 'done' }; // deliberately misleading in skipNoop test: GET wins
    }
    if (path === '/api/onboard/apply') {
      if (options.applyFail) throw new Error('validation/network failure');
      tuned = true;
      return { changed: true, reminders: { status: 'none' }, state_hash: options.applyHash };
    }
    if (path === '/api/onboard/tuning') return { tuned, state_hash: options.savedHash };
    if (path === '/api/onboard/turn') return { script: options.script || 'onboard_profile_v1' };
    if (path === '/api/onboard/progress') {
      if (!options.savedProfile) throw new Error('nothing saved in this transport double');
      return { consult: { saved: true, done: true, profile: options.savedProfile }, drafts: [] };
    }
    throw new Error(`Unexpected path ${path}`);
  };
  const screen = (name, cls) => (node, opts) => {
    mounted[name] = opts;
    node.appendChild(h('p', { class: `test-${name}` }, `${name} screen`));
    if (cls) {
      const b = h('button', { class: cls, type: 'button' }, 'go');
      b.addEventListener('click', () => opts.onApply());
      node.appendChild(b);
    }
    return { ready: Promise.resolve(), destroy() { destroyed++; } };
  };
  const ctx = { api, nav: (...args) => navs.push(args), onboardState: (v) => states.push(v) };
  if (options.confirm !== undefined) ctx.ui = { confirmDialog: (o) => { asked.push(o); return Promise.resolve(options.confirm); }, toast() {} };
  const controller = createOnboarding(root, ctx, {
    art(node, opts) {
      arts.push(opts);
      return { done: new Promise((r) => { settle = r; }), destroy() { destroyed++; settle({ skipped: true }); } };
    },
    consult(node, opts) {
      hooks = opts;
      node.appendChild(h('p', { class: 'test-consult' }, 'Real consult is mounted here'));
      return { start: () => opts.api('/api/onboard/turn', { method: 'POST', body: {} }), destroy() { destroyed++; } };
    },
    consent: screen('consent'),
    record: screen('record'),
    setup: screen('setup', 'onb-tune-apply'),
  });
  return {
    root, calls, navs, states, arts, options, controller, asked, mounted,
    start: () => controller.start(),
    doneArt: (skipped = false) => settle({ skipped }),
    doneConsult: (profile) => hooks.onDone(profile),
    skipConsult: () => hooks.onSkip(),
    consultOptions: () => hooks,
    setState: (value) => { state = value; },
    get state() { return state; }, get step() { return stateReply().step; }, get destroyed() { return destroyed; },
    click: async (selector) => { const b = root.querySelector(selector); assert.ok(b, selector); b.click(); await flush(); },
    writes: () => calls.filter((c) => c.method === 'POST' && c.path !== '/api/onboard/turn'),
  };
}

test('onboard route and shared login landing retain safe legacy and clinician done behavior', () => {
  assert.equal(resolveRoute('/onboard?resume=1').route, 'onboard');
  assert.equal(resolveRoute('/onboard/').module, '/static/shell/app.js');
  assert.equal(pathFor('onboard'), '/onboard');
  for (const state of ['art', 'consult', 'tune']) assert.equal(onboardingPath(state), '/onboard');
  for (const state of ['done', undefined, null, 'unknown']) assert.equal(onboardingPath(state), '/home');
});

test('literature team has a real reloadable shell route and navigation link, not a missing lane module', () => {
  const route = resolveRoute('/app/lit-team');
  assert.equal(route.module, '/static/shell/lit_team.js');
  assert.equal(route.id, 'lit-team');
  const shell = readFileSync(new URL('../../static/shell/app.js', import.meta.url), 'utf8');
  assert.match(shell, /link\('Literature team', '\/app\/lit-team'/);
});

test('TOTP/recovery-code login and enrollment preserve top-level state through recovery acknowledgement', () => {
  for (const state of ['art', 'consult', 'tune', 'done']) {
    const s = loginMachine(initialState('credentials'), { tag: 'SUBMIT_CODE_OK', data: { onboarding_state: state } });
    assert.equal(s.onboardingState, state);
    assert.equal(s.state, 'done');
    const enrolled = loginMachine(initialState('invite'), { tag: 'SUBMIT_CODE_OK', data: { onboarding_state: state, recovery_codes: ['synthetic'] } });
    assert.equal(enrolled.state, 'recovery');
    assert.equal(loginMachine(enrolled, { tag: 'CONTINUE' }).onboardingState, state);
  }
});

test('art -> consult -> tune -> apply -> verified done/home, profile passed unchanged', async () => {
  const t = setup();
  await t.start();
  assert.equal(t.root.querySelector('.onb-glue').getAttribute('data-onboard-stage'), 'art');
  assert.equal(t.writes().length, 0);
  // the opening is told to leave the heading and Continue to this page, and nothing about motion
  assert.deepEqual(t.arts, [{ heading: false, actions: false }], 'no reduced-motion override');
  t.doneArt(); await flush();
  assert.equal(t.state, 'consult');
  const profile = Object.freeze({ serverOwned: 'opaque in this transport test' });
  await t.doneConsult(profile);
  assert.equal(t.state, 'tune');
  assert.equal(t.navs.length, 0);
  await t.click('.onb-tune-apply');
  assert.deepEqual(t.writes().map((c) => [c.path, c.body]), [
    ['/api/onboard/advance', { to: 'consult' }], ['/api/onboard/advance', { to: 'tune' }],
    ['/api/onboard/apply', profile], ['/api/onboard/advance', { to: 'done' }],
  ]);
  const applyAt = t.calls.findIndex((c) => c.path === '/api/onboard/apply');
  assert.equal(t.calls[applyAt + 1].path, '/api/onboard/tuning');
  assert.equal(t.calls.at(-1).path, '/api/onboard/state');
  assert.deepEqual(t.navs, [['/home', { replace: true }]]);
});

test('every screen in order: welcome, consent, questions, first record, setup; the server keeps the place', async () => {
  const t = setup('art', { screens: true });
  await t.start();
  const page = () => t.root.querySelector('.onb-glue');
  const at = () => [page().getAttribute('data-onboard-stage'), page().getAttribute('data-onboard-step'), t.root.querySelector('.onb-where').textContent];
  assert.deepEqual(at(), ['art', 'welcome', 'Step 1 of 5']);
  t.doneArt(); await flush();
  assert.deepEqual(at(), ['consult', 'consent', 'Step 2 of 5']);
  assert.ok(t.root.querySelector('.test-consent') && !t.root.querySelector('.test-consult'));
  await t.mounted.consent.onContinue(); await flush();
  assert.deepEqual(at(), ['consult', 'questions', 'Step 3 of 5']);
  assert.ok(t.root.querySelector('.test-consult') && !t.root.querySelector('.test-consent'));
  const profile = Object.freeze({ serverOwned: 'opaque in this transport test' });
  await t.doneConsult(profile);
  assert.deepEqual(at(), ['tune', 'record', 'Step 4 of 5']);
  assert.ok(t.root.querySelector('.test-record') && !t.root.querySelector('.onb-tune-apply'));
  await t.mounted.record.onContinue(); await flush();
  assert.deepEqual(at(), ['tune', 'setup', 'Step 5 of 5']);
  assert.equal(t.mounted.setup.profile, profile); // the same object, untouched
  // back to the first-record screen and forward again
  await t.mounted.setup.onBack(); await flush();
  assert.deepEqual(at(), ['tune', 'record', 'Step 4 of 5']);
  await t.mounted.record.onContinue(); await flush();
  await t.click('.onb-tune-apply');
  assert.deepEqual(t.writes().map((c) => [c.path, c.body]), [
    ['/api/onboard/advance', { to: 'consult' }], ['/api/onboard/step', { to: 'questions' }],
    ['/api/onboard/advance', { to: 'tune' }], ['/api/onboard/step', { to: 'setup' }],
    ['/api/onboard/step', { to: 'record' }], ['/api/onboard/step', { to: 'setup' }],
    ['/api/onboard/apply', profile], ['/api/onboard/advance', { to: 'done' }],
  ]);
  assert.deepEqual(t.navs, [['/home', { replace: true }]]);
});

for (const [stage, step, cls] of [['consult', 'consent', '.test-consent'], ['consult', 'questions', '.test-consult'],
  ['tune', 'record', '.test-record']]) {
  test(`coming back at ${stage}/${step} lands on that screen and writes nothing`, async () => {
    const t = setup(stage, { screens: true, step }); await t.start();
    assert.ok(t.root.querySelector(cls), cls);
    assert.equal(t.root.querySelector('.onb-glue').getAttribute('data-onboard-step'), step);
    assert.equal(t.arts.length, 0);
    assert.equal(t.writes().length, 0);
  });
}

test('coming back at the setup screen uses the profile the server kept, exactly, and applies it', async () => {
  const kept = Object.freeze({ fromTheServersSavedCopy: true });
  const t = setup('tune', { screens: true, step: 'setup', savedProfile: kept }); await t.start();
  assert.ok(t.mounted.setup, 'the setup screen is shown, not the "no answers" notice');
  assert.equal(t.mounted.setup.profile, kept);
  assert.doesNotMatch(t.root.textContent, /no answers to set up from/);
  await t.click('.onb-tune-apply');
  assert.equal(t.state, 'done');
  assert.ok(t.calls.filter((c) => c.path === '/api/onboard/apply').every((c) => c.body === kept));
  assert.equal(t.calls.filter((c) => c.path === '/api/onboard/apply').length, 1);
});

test('a failed screen move stays put, says so, and can be retried', async () => {
  const t = setup('consult', { screens: true, stepFail: true }); await t.start();
  await t.mounted.consent.onContinue(); await flush();
  assert.equal(t.step, 'consent');
  assert.ok(t.root.querySelector('.test-consent'));
  assert.match(t.root.textContent, /could not finish/);
  t.options.stepFail = false;
  await t.mounted.consent.onContinue(); await flush();
  assert.equal(t.step, 'questions');
  assert.ok(t.root.querySelector('.test-consult'));
});

test('position text and the built-in flow match the server contract', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(ONBOARD_FLOW)), FLOW);
  assert.equal(onboardPosition(FLOW, 'welcome'), 'Step 1 of 5');
  assert.equal(onboardPosition(FLOW, 'setup'), 'Step 5 of 5');
  assert.equal(onboardPosition(undefined, 'questions'), 'Step 3 of 5'); // a server that sends no flow
  assert.equal(onboardPosition(FLOW, 'nowhere'), '');
  assert.equal(onboardPosition([{ stage: 'art', steps: ['welcome'] }], 'welcome'), 'Step 1 of 1');
});

for (const stage of ['art', 'consult', 'tune']) {
  test(`skip ${stage} POSTS skip and reads back done before navigating`, async () => {
    const t = setup(stage); await t.start();
    await t.click('.onb-leave');
    assert.deepEqual(t.writes().map((c) => c.path), ['/api/onboard/skip']);
    assert.equal(t.calls.at(-1).path, '/api/onboard/state');
    assert.equal(t.navs[0][0], '/home');
  });
  test(`failed skip ${stage} stays at the actual stage and can retry`, async () => {
    const t = setup(stage, { skipFail: true }); await t.start();
    await t.click('.onb-leave');
    assert.equal(t.navs.length, 0);
    assert.equal(t.state, stage);
    assert.match(t.root.textContent, /could not finish/);
    t.options.skipFail = false;
    await t.click('.onb-leave');
    assert.equal(t.navs.length, 1);
  });
}

test('consult skip hook overrides module default that leaves after failure', async () => {
  const t = setup('consult', { skipFail: true }); await t.start();
  await t.skipConsult();
  assert.equal(t.navs.length, 0);
  assert.match(t.root.textContent, /could not finish/);
});

test('server GET wins over optimistic skip response; lost response resyncs actual done', async () => {
  const t = setup('consult', { skipNoop: true }); await t.start();
  await t.click('.onb-leave');
  assert.equal(t.navs.length, 0);
  t.options.skipNoop = false; t.options.skipLost = true;
  await t.click('.onb-leave');
  assert.equal(t.navs.length, 1);
});

test('Escape on the welcome animation ends the animation only: the next screen, never a skip of everything', async () => {
  const t = setup(); await t.start(); t.doneArt(true); await flush();
  assert.deepEqual(t.writes().map((c) => [c.path, c.body]), [['/api/onboard/advance', { to: 'consult' }]]);
  assert.equal(t.state, 'consult'); assert.equal(t.navs.length, 0);
});

test('Continue on the welcome screen works at once; nobody has to sit through the animation', async () => {
  const t = setup(); await t.start();
  const next = t.root.querySelector('.onb-art-next');
  assert.equal(next.hasAttribute('disabled'), false);
  await t.click('.onb-art-next');
  assert.equal(t.state, 'consult');
  assert.deepEqual(t.writes().map((c) => c.path), ['/api/onboard/advance']);
});

test('skipping asks first and says what is lost and where to do it later; No changes nothing', async () => {
  const no = setup('consult', { confirm: false }); await no.start();
  await no.click('.onb-leave');
  assert.equal(no.asked.length, 1);
  assert.equal(no.asked[0].title, ONBOARD_COPY.leaveTitle);
  assert.match(no.asked[0].body, /did not keep is deleted/);
  assert.match(no.asked[0].body, /Account, under Consents/);
  assert.equal(no.writes().length, 0); assert.equal(no.navs.length, 0); assert.equal(no.state, 'consult');
  const yes = setup('consult', { confirm: true }); await yes.start();
  await yes.click('.onb-leave');
  assert.deepEqual(yes.writes().map((c) => c.path), ['/api/onboard/skip']);
  assert.equal(yes.navs[0][0], '/home');
  // there is one way out, on the bar, on every screen (the questions no longer carry a second one)
  assert.equal(yes.consultOptions().hideSkipAll, true);
});

test('unmounting art resolves its promise but never skips or advances the user', async () => {
  const t = setup(); await t.start(); t.controller.destroy(); await flush();
  assert.equal(t.destroyed, 1);
  assert.equal(t.writes().length, 0);
  assert.equal(t.navs.length, 0);
});

test('the real welcome opening: this page keeps the heading and Continue, the scene plays and rests and never moves on by itself', async () => {
  const { mountWelcomeOpening } = await import('../../static/shell/welcome_opening.js');
  const src = readFileSync(new URL('../../static/shell/app.js', import.meta.url), 'utf8');
  assert.match(src, /import \{ mountWelcomeOpening \} from '\.\/welcome_opening\.js';/);
  assert.match(src, /const art = engines\.art \|\| mountWelcomeOpening;/);
  assert.doesNotMatch(src, /onboard_art/);
  installDom();
  const calls = [];
  let state = 'art';
  const api = async (path, opts = {}) => {
    calls.push({ path, ...opts });
    if (path === '/api/onboard/state') return { state, next: next[state], steps: Object.keys(next), step: SCREENS[state][0], flow: FLOW };
    if (path === '/api/onboard/advance') { state = opts.body.to; return { state }; }
    throw new Error(`Unexpected path ${path}`);
  };
  const root = h('main');
  const made = [];
  const controller = createOnboarding(root, { api, nav() {}, onboardState() {} }, {
    art: (node, opts) => { const scene = mountWelcomeOpening(node, opts); made.push(scene); return scene; },
    consent: (node) => { node.append(h('h1', null, 'What BALM may do'), h('p', { class: 'test-consent' }, 'consent')); return { ready: Promise.resolve(), destroy() {} }; },
  });
  await controller.start(); await flush();
  assert.ok(!root.querySelector('h1').focused, 'the first draw leaves focus to the shell');
  // one heading and one Continue, both this page's; the scene drew neither
  assert.equal(root.querySelectorAll('h1').length, 1);
  assert.equal(root.querySelector('h1').textContent, 'Welcome to BALM');
  assert.ok(root.querySelector('.so-welcome'), 'the opening is on the page');
  assert.equal(root.querySelector('.so-w-go'), null);
  assert.equal(root.querySelector('.so-w-skip'), null);
  assert.equal(root.querySelectorAll('.onb-art-next').length, 1);
  // it rests; nothing was written, and the person is still on the welcome screen
  assert.equal(calls.filter((c) => c.method === 'POST').length, 0);
  assert.equal(state, 'art');
  // Continue is the way on; leaving takes the scene away
  root.querySelector('.onb-art-next').click(); await flush();
  assert.equal(state, 'consult');
  assert.equal(root.querySelector('.so-welcome'), null);
  assert.ok(root.querySelector('.test-consent'));
  // a new screen is announced: focus moves to its heading
  assert.equal(root.querySelector('.onb-stage h1').textContent, 'What BALM may do');
  assert.equal(root.querySelector('.onb-stage h1').focused, true);
  assert.equal(root.querySelector('.onb-stage h1').getAttribute('tabindex'), '-1');
  assert.equal((await made[0].done).destroyed, true);
  assert.deepEqual(calls.filter((c) => c.method === 'POST').map((c) => c.body), [{ to: 'consult' }]);
  controller.destroy();
});

test('late state response after unmount never remounts a child', async () => {
  let release;
  const t = setup('consult', { before: () => new Promise((r) => { release = r; }) });
  const started = t.start(); t.controller.destroy(); release(); await started;
  assert.equal(t.root.childNodes.length, 0);
  assert.equal(t.calls.length, 1);
});

test('resume consult never replays art or advances automatically', async () => {
  const t = setup('consult'); await t.start();
  assert.equal(t.arts.length, 0);
  assert.ok(t.root.querySelector('.test-consult'));
  assert.equal(t.writes().length, 0);
});

test('resume tune uses saved server tuning, without making up or reapplying a profile', async () => {
  const t = setup('tune', { tuned: true }); await t.start();
  assert.match(t.root.textContent, /setup was saved/);
  await t.click('.onb-tune-apply');
  assert.deepEqual(t.writes().map((c) => c.path), ['/api/onboard/advance']);
});

test('resume tune without answers offers recollection at tune, never a fake profile', async () => {
  const t = setup('tune'); await t.start();
  assert.match(t.root.textContent, /no answers to set up from/);
  assert.equal(t.writes().length, 0);
  await t.click('.onb-tune-again');
  await t.doneConsult({ fromServer: true });
  assert.equal(t.state, 'tune');
  await t.click('.onb-tune-apply');
  assert.equal(t.state, 'done');
});

test('done skips all modules and replaces /onboard with home', async () => {
  const t = setup('done'); await t.start();
  assert.equal(t.arts.length, 0);
  assert.equal(t.calls.length, 1);
  assert.deepEqual(t.navs, [['/home', { replace: true }]]);
});

test('failed art advance keeps a working continue button; retry advances once', async () => {
  const t = setup('art', { advanceFail: true }); await t.start(); t.doneArt(); await flush();
  assert.equal(t.state, 'art'); assert.equal(t.navs.length, 0);
  assert.match(t.root.textContent, /could not finish/);
  t.options.advanceFail = false;
  await t.click('.onb-art-next');
  assert.equal(t.state, 'consult');
});

test('failed apply stays at tune with no done transition; retry uses same profile', async () => {
  const t = setup('consult', { applyFail: true }); await t.start();
  const profile = { canonicalServerReply: true };
  await t.doneConsult(profile); await t.click('.onb-tune-apply');
  assert.equal(t.state, 'tune'); assert.equal(t.navs.length, 0);
  assert.match(t.root.textContent, /could not finish/);
  t.options.applyFail = false; await t.click('.onb-tune-apply');
  assert.equal(t.state, 'done');
  assert.ok(t.calls.filter((c) => c.path === '/api/onboard/apply').every((c) => c.body === profile));
});

test('concurrent tab completion wins over stale art or tune actions', async () => {
  const t = setup(); await t.start(); t.setState('done'); t.doneArt(); await flush();
  assert.equal(t.writes().length, 0); assert.equal(t.navs.length, 1);
  const u = setup('consult'); await u.start(); await u.doneConsult({ fromServer: true });
  u.setState('done'); await u.click('.onb-tune-apply');
  assert.equal(u.calls.filter((c) => c.path === '/api/onboard/apply').length, 0);
  assert.equal(u.navs.length, 1);
});

test('double clicks serialize the skip request', async () => {
  let release;
  const t = setup('consult', { before: (p) => p === '/api/onboard/skip' ? new Promise((r) => { release = r; }) : null });
  await t.start(); t.root.querySelector('.onb-leave').click(); t.root.querySelector('.onb-leave').click();
  release(); await flush();
  assert.equal(t.writes().length, 1); assert.equal(t.navs.length, 1);
});

test('script fallback is explicitly visible; canonical script has no fallback warning', async () => {
  const t = setup('consult', { script: 'fallback' }); await t.start();
  assert.match(t.root.textContent, /basic six-question setup/);
  const u = setup('consult'); await u.start(); assert.doesNotMatch(u.root.textContent, /basic six-question setup/);
});

test('a refreshed art mount ignores the previous animation destroy completion', async () => {
  const t = setup(); await t.start(); await t.start(); await flush();
  assert.equal(t.arts.length, 2);
  assert.equal(t.writes().length, 0);
  assert.equal(t.state, 'art');
  t.controller.destroy();
});

test('failed state read offers retry without assuming a stage or issuing writes', async () => {
  let fail = true;
  const t = setup('consult', { before: (p) => { if (fail && p === '/api/onboard/state') throw new Error('offline'); } });
  await t.start();
  assert.equal(t.arts.length, 0); assert.equal(t.writes().length, 0);
  assert.match(t.root.textContent, /could not load your place/);
  fail = false; await t.click('.onb-glue-retry');
  assert.ok(t.root.querySelector('.test-consult'));
});

test('readback mismatch stops completion even after a successful apply response', async () => {
  const t = setup('consult', { applyHash: 'server-write', savedHash: 'different-server-state' });
  await t.start(); await t.doneConsult({ fromServer: true }); await t.click('.onb-tune-apply');
  assert.equal(t.state, 'tune'); assert.equal(t.navs.length, 0);
  assert.match(t.root.textContent, /could not finish/);
  t.options.savedHash = 'server-write'; await t.click('.onb-tune-apply');
  assert.equal(t.state, 'done');
});

test('finish clicked during a pending skip rejects, so consult cannot display false success', async () => {
  let release;
  const t = setup('consult', { skipFail: true, before: (p) => p === '/api/onboard/skip' ? new Promise((r) => { release = r; }) : null });
  await t.start(); t.root.querySelector('.onb-leave').click();
  await assert.rejects(t.doneConsult({ fromServer: true }), /still saving/);
  release(); await flush();
  assert.equal(t.state, 'consult'); assert.equal(t.navs.length, 0);
  await t.doneConsult({ fromServer: true }); assert.equal(t.state, 'tune');
});

test('destroyed consult callbacks cannot write or navigate', async () => {
  const t = setup('consult'); await t.start(); t.controller.destroy();
  await t.doneConsult({ fromServer: true }); await t.skipConsult();
  assert.equal(t.writes().length, 0); assert.equal(t.navs.length, 0);
});

test('applied tuning survives failed done advance and a new page mount', async () => {
  const t = setup('consult'); await t.start(); await t.doneConsult({ fromServer: true });
  t.options.advanceFail = true; await t.click('.onb-tune-apply');
  assert.equal(t.state, 'tune'); assert.equal(t.navs.length, 0);
  t.controller.destroy();
  const resumed = setup('tune', { tuned: true }); await resumed.start(); await resumed.click('.onb-tune-apply');
  assert.equal(resumed.state, 'done');
  assert.equal(resumed.calls.filter((c) => c.path === '/api/onboard/apply').length, 0);
});

test('glue source guards: no persistence, unsafe markup/style, or substituted profile schema', () => {
  const src = readFileSync(new URL('../../static/shell/app.js', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /(?:innerHTML|outerHTML)\s*=|\.style\.|setAttribute\(['"]style|localStorage|sessionStorage|indexedDB/);
  assert.doesNotMatch(src, /conditions\s*:|focus_cards\s*:|reading_level\s*:/);
  assert.match(src, /state\.onboardingState = session && session\.onboarding_state/);
  assert.match(src, /render\(pending \? '\/onboard'/);
  assert.match(src, /generation !== renderEpoch/);
});
