/* P3 (2026-11-09): every lane page mounts inside one shell frame. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installCatalogDom } from './catalog_dom.mjs';

installCatalogDom();
const app = await import('../../../static/shell/app.js');
const home = await import('../../../static/shell/home.js');

test('lane frame: .page (+ wide), Home › shelf crumbs, a body for the lane to mount into', () => {
  const { frame, body } = app.laneFrameEl({ route: 'lane', id: 'labs' });
  for (const cls of ['page', 'lane-page', 'lane-page-labs', 'page-wide']) assert.ok(frame.classList.contains(cls), cls);
  assert.equal(frame.getAttribute('data-lane'), 'labs');
  const a = frame.querySelector('a');
  assert.equal(a.getAttribute('href'), '/home');
  assert.equal(a.getAttribute('data-nav'), '1');
  assert.ok(frame.textContent.includes(home.shelfFor('labs').title));
  assert.equal(body.parentNode, frame);
  assert.equal(frame.querySelectorAll('.lane-body').length, 1);
  assert.equal(body.childNodes.length, 0, 'the lane owns everything inside the body');
});

test('reading lanes are not wide; admin is wide under Trust; hostile ids are inert', () => {
  for (const id of ['case', 'careteam', 'visit', 'watch', 'meds', 'account', 'lit-team']) {
    assert.equal(app.laneFrameEl({ route: 'lane', id }).frame.classList.contains('page-wide'), false, id);
  }
  const adm = app.laneFrameEl({ route: 'admin' });
  assert.ok(adm.frame.classList.contains('page-wide'));
  assert.ok(adm.frame.textContent.includes('Trust'));
  const odd = app.laneFrameEl({ route: 'lane', id: '<script>alert(1)</script>' });
  assert.equal(odd.frame.querySelectorAll('script').length, 0);
  assert.equal(odd.frame.getAttribute('data-lane'), null);
  assert.ok(odd.frame.classList.contains('lane-page-unknown'));
  assert.ok(odd.frame.textContent.includes(home.MORE_SHELF.title));
  for (const kind of app.WIDE_LANES) assert.match(kind, /^[a-z][a-z-]*$/);
});

/* ---------------- QA pass (2026-11-09): crumbs name the page; plain problem pages; drawer focus ---------------- */

test('breadcrumb names the page as the rail names it (catalog title), last crumb marked current', () => {
  const titles = { trials: 'Trials', visit: 'Visits' };
  const { frame } = app.laneFrameEl({ route: 'lane', id: 'trials' }, titles);
  const crumbs = frame.querySelector('.lane-crumbs');
  assert.equal(crumbs.tagName, 'NAV');
  assert.deepEqual(crumbs.childNodes.map((n) => n.textContent), ['Home', home.shelfFor('trials').title, 'Trials']);
  const here = crumbs.querySelector('.lane-here');
  assert.equal(here.getAttribute('aria-current'), 'page');
  assert.equal(app.laneFrameEl({ route: 'lane', id: 'lit-team' }, titles).frame.querySelector('.lane-here').textContent, 'Literature team');
  assert.equal(app.laneFrameEl({ route: 'admin', id: 'account' }, titles).frame.querySelector('.lane-here').textContent, 'Admin');
  // a card the catalog does not name: no invented crumb, and never the raw id
  const odd = app.laneFrameEl({ route: 'lane', id: 'future-lane' }, titles).frame;
  assert.equal(odd.querySelector('.lane-here'), null);
  assert.equal(odd.querySelector('.lane-crumbs').textContent.includes('future-lane'), false);
  assert.equal(app.laneName({ route: 'lane', id: 'constructor' }, titles), '');
});

test('problem pages speak in plain words with a way back; no module paths or exception text', () => {
  const missing = app.problemPageEl('missing', '', () => {});
  assert.equal(missing.querySelector('h1').textContent, 'We could not find that page');
  assert.equal(missing.querySelectorAll('button').length, 0, 'nothing to retry on a wrong address');
  const back = missing.querySelector('a');
  assert.equal(back.getAttribute('href'), '/home');
  assert.equal(back.getAttribute('data-nav'), '1');
  assert.equal(back.textContent, 'Back to home');

  let retried = 0;
  const load = app.problemPageEl('load', 'Visits', () => { retried += 1; });
  assert.equal(load.querySelector('h1').textContent, 'Visits could not be opened');
  const again = load.querySelector('button');
  assert.equal(again.textContent, 'Try again');
  for (const fn of again.listeners.get('click') || []) fn.call(again, {});
  assert.equal(retried, 1);
  assert.equal(load.querySelector('a').getAttribute('href'), '/home');

  const crash = app.problemPageEl('crash', '', () => {});
  assert.equal(crash.querySelector('h1').textContent, 'This card ran into a problem');
  for (const page of [missing, load, crash]) {
    assert.ok(page.textContent.includes('Nothing has happened to your records.'));
    assert.equal(/\/static\/|page\.js|import|module|Error|undefined|null/.test(page.textContent), false, page.textContent);
  }
});

test('drawer focus trap: Tab wraps at both ends and pulls stray focus back in', () => {
  const [a, b, c] = ['a', 'b', 'c'];
  const items = [a, b, c];
  assert.equal(app.railTabTarget(items, c, false), a, 'Tab on the last item wraps to the first');
  assert.equal(app.railTabTarget(items, a, true), c, 'Shift+Tab on the first wraps to the last');
  assert.equal(app.railTabTarget(items, b, false), null, 'in the middle the browser\'s own order is right');
  assert.equal(app.railTabTarget(items, b, true), null);
  assert.equal(app.railTabTarget(items, 'outside', false), a, 'focus that left the drawer comes back to the first item');
  assert.equal(app.railTabTarget(items, undefined, true), c);
  assert.equal(app.railTabTarget([], a, false), null);
  assert.equal(app.railTabTarget(null, a, false), null);
});

/* ---------------- links that name a record ("#open=<type>:<id>", 2026-11-10) ---------------- */

test('a link to a record on the card already showing is followed; the same link twice is not', async () => {
  const go = app.leadsElsewhere;
  assert.equal(go('/app/visit', '/app/ask', ''), true);
  assert.equal(go('/app/visit#open=visit:v1', '/app/ask', ''), true);
  assert.equal(go('/app/visit', '/app/visit', ''), false, 'the page already showing');
  assert.equal(go('/app/visit/', '/app/visit', '#open=visit:v1'), false);
  assert.equal(go('/app/visit#open=visit:v1', '/app/visit', ''), true, 'a record on this card');
  assert.equal(go('/app/visit#open=visit:v2', '/app/visit', '#open=visit:v1'), true, 'another record on this card');
  assert.equal(go('/app/visit#open=visit:v1', '/app/visit', '#open=visit:v1'), false, 'the record already asked for');
  assert.equal(go('/app/visit#section', '/app/visit', ''), false, 'any other fragment is not a record');
  // the card page is handed the record the address names, and only a card page is
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('../../../static/shell/app.js', import.meta.url), 'utf8');
  assert.match(src, /open: res\.route === 'lane' \? openTarget\(location\.hash\) : null,/);
});

/* ---------------- security review 2026-11-10: Back after sign-out must not re-show a card ---------------- */

test('a page restored from the back/forward cache is hidden until the session is confirmed', async () => {
  const { ApiError } = await import('../../../static/kit/balm.js');
  const viewEl = { hidden: false };
  let reloads = 0;
  const reload = () => { reloads += 1; };

  // an ordinary page show (not a restore) asks nothing and hides nothing
  let asked = 0;
  assert.equal(app.recheckOnRestore({ persisted: false }, { viewEl, ask: () => { asked += 1; return Promise.resolve({}); }, reload }), null);
  assert.equal(asked, 0);
  assert.equal(viewEl.hidden, false);

  // restored with the sign-in the page was built for: hidden while asking, shown after
  const built = { userId: 'u_one', csrf: 'token-one' };
  let release;
  const pending = app.recheckOnRestore({ persisted: true }, { viewEl, built, ask: () => new Promise((ok) => { release = ok; }), reload });
  assert.equal(viewEl.hidden, true, 'hidden before the server has answered');
  release({ user: { id: 'u_one' }, csrf: 'token-one' });
  assert.equal(await pending, 'shown');
  assert.equal(viewEl.hidden, false);
  assert.equal(reloads, 0);

  // bug scan 2026-11-22 (S9): one person signed out and ANOTHER signed in on this browser,
  // then Back. A session answers, but it is not the one this page was built for: the first
  // person's card stays hidden and the page reloads for whoever is signed in now.
  const other = () => Promise.resolve({ user: { id: 'u_two' }, csrf: 'token-two' });
  assert.equal(await app.recheckOnRestore({ persisted: true }, { viewEl, built, ask: other, reload }), 'reload');
  assert.equal(viewEl.hidden, true, "the first person's page is never shown to the second");
  assert.equal(reloads, 1);

  // the same person signed in afresh: the page's request token is dead, so reload as well
  viewEl.hidden = false;
  const afresh = () => Promise.resolve({ user: { id: 'u_one' }, csrf: 'token-new' });
  assert.equal(await app.recheckOnRestore({ persisted: true }, { viewEl, built, ask: afresh, reload }), 'reload');
  assert.equal(viewEl.hidden, true);
  assert.equal(reloads, 2);

  // an answer that names no account or no token, or a page that never knew its own: reload
  for (const [b, answer] of [
    [built, {}], [built, { user: { id: 'u_one' } }], [built, { user: {}, csrf: 'token-one' }],
    [{ userId: null, csrf: null }, { user: { id: 'u_one' }, csrf: 'token-one' }],
    [undefined, { user: { id: 'u_one' }, csrf: 'token-one' }], // default: the shell never booted here
  ]) {
    viewEl.hidden = false;
    const got = await app.recheckOnRestore({ persisted: true }, { viewEl, built: b, ask: () => Promise.resolve(answer), reload });
    assert.equal(got, 'reload', JSON.stringify(answer));
    assert.equal(viewEl.hidden, true);
  }
  reloads = 0;
  viewEl.hidden = false;

  // restored after sign-out: stays hidden (api() redirects to sign-in), no reload
  const gone = new ApiError('unauthorized', 401, 'Sign in');
  assert.equal(gone.status, 401);
  assert.equal(await app.recheckOnRestore({ persisted: true }, { viewEl, ask: () => Promise.reject(gone), reload }), 'signin');
  assert.equal(viewEl.hidden, true);
  assert.equal(reloads, 0);

  // by default it is the whole page that is hidden, not only the card area: the top bar
  // and the card menu show the person's name and their cards
  const whole = app.recheckOnRestore({ persisted: true }, { ask: () => Promise.reject(gone), reload });
  assert.equal(document.body.hidden, true, 'the whole page is hidden on a restore');
  assert.equal(await whole, 'signin');
  document.body.hidden = false;

  // server unreachable: nothing stale stays up; the page reloads
  viewEl.hidden = false;
  assert.equal(await app.recheckOnRestore({ persisted: true }, { viewEl, ask: () => Promise.reject(new Error('offline')), reload }), 'reload');
  assert.equal(viewEl.hidden, true);
  assert.equal(reloads, 1);
});
