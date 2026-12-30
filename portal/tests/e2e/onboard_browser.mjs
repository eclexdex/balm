// Reusable fresh MEMBER browser QA. Real app/routes/auth/stores; no scripted API responses.
// Only the explicit Origin fault injection causes genuine rejected writes (403) for retry tests.
import { createRequire } from 'node:module';
import { mkdirSync, writeFileSync } from 'node:fs';
import { createHmac, randomBytes } from 'node:crypto';
import assert from 'node:assert/strict';

const require = createRequire(new URL('../../tmp/ONB-VOICE/package.json', import.meta.url));
const puppeteer = require('puppeteer-core');
let input = '';
for await (const chunk of process.stdin) input += chunk;
const config = JSON.parse(input);
input = '';
const { base: BASE, directory: DIR } = config;
assert.match(BASE, /^https:\/\/127\.0\.0\.1:\d+$/); // the runner's own spare loopback port, nothing else
const SPEECH = config.speech === 'fake'; // the real adapter with its stand-in backend, or nothing configured
const MASTER = '/static/brand/brand-hero.png';
const MASTER_SHA = '4f3d712a4445531b109d4e4a9bcaaf2e9cd9301090a787207f3111df6514655f';
const EXPECTED_LANES = ['account', 'imaging', 'labs', 'genomics', 'swarm', 'ask', 'timeline', 'anchor',
  'meds', 'library', 'case', 'visit', 'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam',
  'advocacy'];
const EMAIL = 'qa-member@fixture.test';
const PASSWORD = `Synthetic-QA-${randomBytes(18).toString('hex')}`;
const sensitive = new Set([PASSWORD]);
function privateLink(link) {
  const token = new URL(link).pathname.slice('/invite/'.length);
  sensitive.add(token);
  return link;
}
privateLink(config.bootstrap);
function redact(value) {
  let text = String(value).replace(/(\/invite\/)[^\s/?"'<>]+/g, '$1[redacted]');
  for (const secret of sensitive) text = text.split(secret).join('[redacted]');
  return text;
}
const out = { base: BASE, synthetic: true, checks: [], shots: [], errors: [], csp: [], external: [],
  consoleErrors: [], unexpectedConsole: [], expectedRejectedWrites: [], responses: [],
  requestSchemas: [], schemaErrors: [], controls: [], findings: [], browserProcesses: [], shotStates: [],
  liveVoice: SPEECH ? 'page to adapter verified with a stand-in backend; no real speech model' : 'unconfigured',
  liveAI: 'disabled', liveCorpus: 'disabled' };
mkdirSync(`${DIR}/shots`, { recursive: true });
let browser, launchIndex = 0;
const faults = new WeakMap();
const expectedRequests = new WeakSet();
const negativePaths = new WeakMap();
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
/** A response wait that cannot take the whole report down: if an earlier step fails and the
 * page closes while this is still pending, the rejection is already handled here. */
function waitResponse(page, predicate) {
  const pending = page.waitForResponse(predicate);
  pending.catch(() => {});
  return pending;
}
function check(name, value) { assert.ok(value, name); assert.ok(!out.checks.includes(name)); out.checks.push(name); }
function finding(name, value, detail) {
  if (value) check(name, true);
  else out.findings.push({ name, detail }); // Still fails the final gate; continue collecting independent evidence.
}
function requestSchema(request, path) {
  if (!['POST', 'PUT', 'DELETE'].includes(request.method()) || !path.startsWith('/api/')) return;
  const raw = request.postData();
  const body = raw ? JSON.parse(raw) : {};
  const fields = Object.fromEntries(Object.entries(body).map(([key, value]) => [key,
    value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value]));
  const row = { path, method: request.method(), fields };
  const exact = {
    '/api/auth/invite/accept': { token: 'string', password: 'string', display_name: 'string' },
    '/api/auth/login': { email: 'string', password: 'string' },
    '/api/auth/totp': { challenge: 'string', code: 'string' },
    '/api/account/consents': { consents: 'object' },
  }[path];
  if (exact) assert.deepEqual(fields, exact, `${path} accepted API field names/types`);
  if (path === '/api/account/consents') {
    row.consents = body.consents; // Only scope booleans, no account/auth values.
    for (const [scope, allowed] of Object.entries(body.consents)) {
      assert.ok(['store', 'ai_processing', 'literature', 'swarm', 'share_clinician'].includes(scope));
      assert.equal(typeof allowed, 'boolean');
    }
  }
  if (path === '/api/onboard/turn') {
    // The page never sends audio as an answer any more: a turn is typed text, a choice or an action.
    const allowed = { session: 'string', action: 'string', text: 'string', choice: ['string', 'number'] };
    for (const [key, type] of Object.entries(fields)) assert.ok([allowed[key]].flat().includes(type), `canonical turn field ${key}`);
  }
  if (path === '/api/onboard/transcribe') {
    assert.deepEqual(fields, { audio_b64: 'string', sample_rate: 'number' }, 'a clip and its rate, nothing else');
    const wav = Buffer.from(body.audio_b64, 'base64');
    row.clip = { riff: wav.subarray(0, 4).toString('latin1'), channels: wav.readUInt16LE(22), rate: wav.readUInt32LE(24),
      bits: wav.readUInt16LE(34), seconds: Math.round(((wav.length - 44) / 2 / wav.readUInt32LE(24)) * 10) / 10 };
    delete row.fields.audio_b64; // never keep the recording in the evidence
  }
  if (path === '/api/onboard/step') assert.deepEqual(fields, { to: 'string' });
  if (path === '/api/onboard/drafts') assert.deepEqual(fields, { decisions: 'object' });
  // What a kept draft or a first record sends to a card: that card's own fields only.
  const card = { '/api/meds/meds': ['name', 'dose'], '/api/records/items': ['kind', 'display'], '/api/visit/visits': ['visit_date', 'reason'] }[path];
  if (card && request.method() === 'POST') {
    for (const key of Object.keys(fields)) assert.ok(card.includes(key), `${path} field ${key}`);
    row.body = body; // synthetic words typed by this script
  }
  out.requestSchemas.push(row); // Keys/types only; never sealed sessions, challenge/token/password/code values.
}
function code(secret) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
  let bits = '';
  for (const c of secret) bits += alphabet.indexOf(c).toString(2).padStart(5, '0');
  const bytes = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  const step = Math.floor(Date.now() / 30000);
  const counter = Buffer.alloc(8); counter.writeBigUInt64BE(BigInt(step));
  const mac = createHmac('sha1', Buffer.from(bytes)).update(counter).digest();
  const offset = mac[mac.length - 1] & 15;
  return { step, code: String((mac.readUInt32BE(offset) & 0x7fffffff) % 1000000).padStart(6, '0') };
}
async function launch() {
  const launched = await puppeteer.launch({ executablePath: config.chrome, headless: true, pipe: true,
    acceptInsecureCerts: true, // Only the generated synthetic loopback certificate.
    userDataDir: `${DIR}/browser-profile-${process.pid}-${++launchIndex}`,
    env: { ...process.env, MAC_CHROMIUM_TMPDIR: process.env.TMPDIR },
    args: ['--no-sandbox', '--disable-gpu', '--use-mock-keychain', '--password-store=basic',
      '--no-first-run', '--no-default-browser-check', '--disable-background-networking',
      '--disable-component-update', '--disable-sync',
      // Chrome's own fake microphone, fed from a generated tone: no device, no person's voice.
      '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
      `--use-file-for-fake-audio-capture=${config.fakeMicrophone}`] });
  const child = launched.process();
  const record = { pid: child.pid, stopped: false };
  out.browserProcesses.push(record);
  child.once('exit', (exitCode, signal) => Object.assign(record, { stopped: true, exitCode, signal }));
  return launched;
}
async function newPage(context) {
  const page = await context.newPage();
  await page.setViewport({ width: 1280, height: 900, deviceScaleFactor: 1 });
  page.setDefaultTimeout(20000);
  page.on('pageerror', (error) => out.errors.push(redact(error.message)));
  page.on('console', (message) => {
    if (message.type() !== 'error') return;
    const text = redact(message.text());
    out.consoleErrors.push(text);
    // Origin-fault requests intentionally elicit real 403 resource diagnostics.
    if (!/Failed to load resource: the server responded with a status of (?:403|401)\b/.test(text)) out.unexpectedConsole.push(text);
  });
  page.on('response', (response) => {
    if (response.status() < 400) return;
    const path = new URL(response.url()).pathname.replace(/\/invite\/[^/]+/, '/invite/[redacted]');
    out.responses.push({ path, status: response.status(), expected: expectedRequests.has(response.request()) });
  });
  await page.exposeFunction('__qaCsp', (event) => out.csp.push(event));
  await page.evaluateOnNewDocument(() => {
    // What the welcome opening (welcome_opening.js) did on this page: every state it took.
    window.__qaOpening = { states: [] };
    const setAttribute = Element.prototype.setAttribute;
    Element.prototype.setAttribute = function (name, value) {
      if (name === 'data-so-w') window.__qaOpening.states.push({ state: String(value), at: Math.round(performance.now()) });
      return setAttribute.call(this, name, value);
    };
    document.addEventListener('securitypolicyviolation', (event) => {
      void window.__qaCsp({ directive: event.violatedDirective, blocked: event.blockedURI });
    });
  });
  await page.setRequestInterception(true);
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (['http:', 'https:'].includes(url.protocol) && url.origin !== BASE) {
      out.external.push(url.origin); void request.abort(); return;
    }
    try { requestSchema(request, url.pathname); }
    catch (error) { out.schemaErrors.push({ path: url.pathname, message: redact(error.message) }); }
    if (request.method() === 'POST' && negativePaths.get(page) === url.pathname) {
      negativePaths.delete(page); expectedRequests.add(request);
    }
    if (request.method() === 'POST' && faults.get(page) === url.pathname) {
      faults.delete(page);
      expectedRequests.add(request);
      out.expectedRejectedWrites.push(url.pathname);
      void request.continue({ headers: { ...request.headers(), origin: 'http://rejected-origin.fixture.test' } });
    } else void request.continue();
  });
  return page;
}
async function shot(page, name) {
  assert.equal(await page.$$eval('style,[style]', (nodes) => nodes.length), 0, 'no inline style in delivered shell');
  await page.evaluate(() => {
    for (const node of document.querySelectorAll('.qr-box,#in-secret,.rcodes')) {
      node.setAttribute('data-qa-original-hidden', node.hasAttribute('hidden') ? '1' : '0');
      node.setAttribute('hidden', '');
    }
  });
  const path = `${DIR}/shots/${name}.png`;
  const state = () => page.evaluate(() => ({ width: innerWidth,
    stage: document.querySelector('[data-onboard-stage]')?.getAttribute('data-onboard-stage') || null,
    opening: document.querySelector('.so-welcome')?.getAttribute('data-so-w') || null,
    image: document.querySelector('.so-w-art img')?.getAttribute('src') || null }));
  const before = await state();
  try { await page.screenshot({ path, fullPage: true, optimizeForSpeed: true }); }
  finally {
    await page.evaluate(() => {
      for (const node of document.querySelectorAll('[data-qa-original-hidden]')) {
        if (node.getAttribute('data-qa-original-hidden') === '0') node.removeAttribute('hidden');
        node.removeAttribute('data-qa-original-hidden');
      }
    });
  }
  out.shotStates.push({ name, before, after: await state() });
  out.shots.push(path);
}
async function api(page, path, method = 'GET', body) {
  return page.evaluate(async ({ path, method, body }) => {
    const { api } = await import('/static/kit/balm.js');
    return api(path, { method, body });
  }, { path, method, body });
}
async function controls(page, name, selectors) {
  const rows = [];
  for (const selector of selectors) {
    rows.push(await page.$eval(selector, (node) => {
      node.scrollIntoView({ block: 'center' });
      const rect = node.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return { id: node.id, tag: node.tagName, type: node.type, name: node.name, required: node.required,
        minLength: node.minLength, maxLength: node.maxLength, autocomplete: node.autocomplete,
        label: [...(node.labels || [])].map((label) => label.textContent.trim()).join(' ') || node.getAttribute('aria-label'),
        width: rect.width, height: rect.height, reachable: hit === node || node.contains(hit) };
    }));
  }
  out.controls.push({ name, width: page.viewport().width, rows });
  check(`${name} fields are labelled and actually reachable`, rows.every((row) => row.label && row.width > 0 && row.height > 0 && row.reachable));
}
/** A switch is a checkbox inside its own label: named by the heading it points at, and a
 * press anywhere on the switch (the label) reaches it. */
async function switches(page, name, selectors) {
  const rows = [];
  for (const selector of selectors) {
    rows.push(await page.$eval(selector, (node) => {
      node.scrollIntoView({ block: 'center' });
      const rect = node.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      const named = document.getElementById(node.getAttribute('aria-labelledby') || '');
      const described = document.getElementById(node.getAttribute('aria-describedby') || '');
      return { id: node.id, type: node.type, name: named ? named.textContent.trim() : '', described: !!(described && described.textContent.trim()),
        width: rect.width, height: rect.height,
        reachable: hit === node || [...(node.labels || [])].some((label) => label.contains(hit)) };
    }));
  }
  out.controls.push({ name, width: page.viewport().width, rows });
  check(`${name} switches are named, described and actually reachable`, rows.every((row) => row.type === 'checkbox' && row.name
    && row.described && row.width >= 40 && row.height >= 24 && row.reachable));
}
async function hero(page, name) {
  await page.waitForFunction((master) => {
    const image = document.querySelector('.balm-logo-hero img');
    return image?.getAttribute('src') === master && image.complete && image.naturalWidth === 1024;
  }, {}, MASTER);
  check(`${name} uses full original artwork and original accessible identity`, await page.$eval('.balm-logo-hero img',
    (image) => image.naturalHeight === 1024 && /OPERATION.*TREE OF LIFE.*GENOMICS.*EVIDENCE.*BALM/.test(image.alt)));
}
async function phoneShot(page, name, selectors) {
  await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
  // Shrinking a desktop window slides the card rail out of view; a real phone never shows that slide.
  await pause(400);
  check(`${name} phone width keeps the card list closed until it is asked for`, await page.evaluate(() => {
    const rail = document.getElementById('rail');
    return !rail || (!rail.classList.contains('open') && rail.getBoundingClientRect().right <= 1);
  }));
  check(`${name} phone has no horizontal overflow`, await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  if (selectors) await controls(page, name, selectors);
  await page.evaluate(() => scrollTo(0, 0));
  await shot(page, name);
  await page.setViewport({ width: 1280, height: 900, deviceScaleFactor: 1 });
}
async function enroll(page, link, name, capture = false) {
  await page.goto(privateLink(link), { waitUntil: 'networkidle0' });
  await page.waitForSelector('#f-invite');
  if (capture) {
    await hero(page, 'signup');
    await controls(page, 'signup-desktop', ['#in-name', '#in-pw']);
    await shot(page, '01-member-invite-before-password');
    await phoneShot(page, '01-member-invite-phone-390', ['#in-name', '#in-pw']);
    check('signup identity strip shows exactly the invited member', await page.$eval('.who b', (node) => node.textContent) === EMAIL);
  }
  await page.type('#in-name', name); await page.type('#in-pw', PASSWORD);
  await page.click('#f-invite button[type=submit]');
  await page.waitForSelector('#in-secret');
  if (capture) {
    await hero(page, 'enrollment');
    await controls(page, 'enrollment-desktop', ['#in-code']);
    await shot(page, '02-enrollment-secret-and-qr-hidden');
    await phoneShot(page, '02-enrollment-phone-390', ['#in-code']);
    check('enrollment retains member identity', await page.$eval('.who b', (node) => node.textContent) === EMAIL);
  }
  const secret = await page.$eval('#in-secret', (node) => node.textContent);
  sensitive.add(secret);
  const current = code(secret);
  await page.type('#in-code', current.code); await page.click('#f-enroll button[type=submit]');
  await page.waitForSelector('.rcodes');
  const recovery = await page.$$eval('.rcodes code', (nodes) => nodes.map((node) => node.textContent));
  for (const value of recovery) sensitive.add(value);
  assert.equal(recovery.length, 10);
  if (capture) {
    await hero(page, 'recovery');
    await shot(page, '03-recovery-ack-codes-hidden');
    await phoneShot(page, '03-recovery-phone-390');
    check('recovery retains member identity and ten real one-time codes', await page.$eval('.who b', (node) => node.textContent) === EMAIL);
  }
  // Acknowledgement navigates to the server-owned stage; do not evaluate in the outgoing login document.
  await Promise.all([
    page.waitForNavigation({ waitUntil: 'domcontentloaded' }),
    page.evaluate(() => [...document.querySelectorAll('button')].find((node) => node.textContent === 'I saved my codes').click()),
  ]);
  return { secret, step: current.step, recoveryCode: recovery[0] };
}
async function login(page, email, identity) {
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle0' });
  await page.type('#in-email', email); await page.type('#in-pw', PASSWORD);
  await page.click('#f-cred button[type=submit]'); await page.waitForSelector('#f-totp');
  while (code(identity.secret).step <= identity.step) await pause(200);
  const current = code(identity.secret);
  await page.type('#in-code', current.code); await page.click('#f-totp button[type=submit]');
  identity.step = current.step;
}
async function home(page) {
  await page.waitForFunction(() => location.pathname === '/home' && document.querySelector('.home-cards .tile:not(.skeleton)'));
}
async function consult(page) {
  await page.waitForFunction(() => location.pathname === '/onboard'
    && document.querySelector('.onb-input') && !document.querySelector('.onb-input').disabled);
}
const where = (page) => page.$eval('.onb-glue', (node) => [node.getAttribute('data-onboard-stage'), node.getAttribute('data-onboard-step')].join('/'));
async function consentScreen(page) {
  await page.waitForFunction(() => location.pathname === '/onboard'
    && document.querySelector('.onb-consent-continue') && !document.querySelector('.onb-consent-continue').disabled);
}
/** Leave the switches as they are (or turn one on) and go on to the questions. */
async function passConsent(page, turnOn) {
  await consentScreen(page);
  if (turnOn) await page.click(`#onb-consent-${turnOn}`);
  await page.click('.onb-consent-continue');
  await consult(page);
}
/** "Skip getting started" asks first; answer the dialog. */
async function leave(page, answer = 'confirm') {
  await page.click('.onb-leave');
  await page.waitForSelector('dialog[open]');
  await page.click(`dialog[open] button[value="${answer}"]`);
}
async function answer(page, text) {
  const response = waitResponse(page, (r) => new URL(r.url()).pathname === '/api/onboard/turn' && r.request().method() === 'POST');
  await page.type('.onb-input', text); await page.keyboard.press('Enter');
  const envelope = await (await response).json();
  assert.equal(envelope.ok, true);
  await page.waitForFunction(() => document.querySelector('.onb-count')?.textContent === 'All questions done'
    || (document.querySelector('.onb-input') && !document.querySelector('.onb-input').disabled));
  return envelope.data;
}
async function invite(admin, suffix) {
  const result = await api(admin, '/api/admin/invites', 'POST', {
    email: suffix ? `qa-${suffix}@fixture.test` : EMAIL, role: 'member', display_name: 'Synthetic QA Member' });
  privateLink(result.link);
  assert.equal(result.role, 'member');
  return result;
}
try {
  assert.deepEqual(config.lanes, EXPECTED_LANES);
  check('actual production Settings enable all twenty lanes without fallback mounts', config.runtime.env === 'prod'
    && config.runtime.anchor_mode === 'prepare' && Object.values(config.mount_report).every((value) => value.startsWith('mounted ')));
  out.runtime = config.runtime;
  out.registry = config.lanes;
  browser = await launch();
  let adminContext = await browser.createBrowserContext();
  let admin = await newPage(adminContext);
  const adminIdentity = await enroll(admin, config.bootstrap, 'Synthetic QA Admin');
  config.bootstrap = '';
  await admin.waitForSelector('.onb-art-next'); await admin.waitForSelector('.so-welcome');
  check('Continue on the welcome screen is usable while the animation is still playing',
    await admin.$eval('.onb-art-next', (node) => !node.disabled) && await where(admin) === 'art/welcome');
  await leave(admin, 'cancel');
  check('skipping asks first; No leaves the person in onboarding with nothing written', (await api(admin, '/api/onboard/state')).state !== 'done'
    && !(await admin.$('dialog[open]')) && !out.requestSchemas.some((row) => row.path === '/api/onboard/skip'));
  await leave(admin); await home(admin);
  check('bootstrap admin uses real password/TOTP and recovery acknowledgement', (await api(admin, '/api/auth/session')).user.role === 'admin');
  const invitation = await invite(admin);
  const info = await api(admin, '/api/auth' + new URL(invitation.link).pathname);
  check('admin explicitly creates and reads back MEMBER invite', info.role === 'member' && info.email === EMAIL);
  let context = await browser.createBrowserContext();
  check('fresh isolated member cookie jar is empty', (await context.cookies()).length === 0);
  let member = await newPage(context);
  const memberIdentity = await enroll(member, invitation.link, 'Synthetic QA Member', true);
  out.master = await member.evaluate(async (master) => {
    const bytes = await (await fetch(master)).arrayBuffer();
    return { sha256: [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
      .map((value) => value.toString(16).padStart(2, '0')).join(''), bytes: bytes.byteLength };
  }, MASTER);
  check('actual HTTP-delivered original artwork matches the operator SHA256', out.master.sha256 === MASTER_SHA);
  // ---- the welcome opening: plays once, rests, and never moves on by itself
  await member.waitForSelector('.so-welcome');
  check('the welcome screen has one heading and one Continue (this page\'s own), usable from the first moment', await member.evaluate(() =>
    document.querySelectorAll('.onb-glue h1').length === 1 && document.querySelector('.onb-glue h1').textContent === 'Welcome to BALM'
    && !document.querySelector('.so-w-go') && !document.querySelector('.so-w-skip')
    && document.querySelectorAll('.onb-art-next').length === 1 && !document.querySelector('.onb-art-next').disabled));
  await member.waitForFunction(() => window.__qaOpening.states.some((row) => row.state === 'playing'));
  await shot(member, '04-welcome-opening-playing');
  await member.waitForSelector('.so-welcome[data-so-w="settled"]');
  await member.waitForFunction(() => { const image = document.querySelector('.so-w-art img'); return image && image.complete && image.naturalWidth === 1024; });
  check('the opening shows the full original artwork with its original wording', await member.$eval('.so-w-art img', (image) =>
    image.getAttribute('src') === '/static/brand/brand-hero.png' && image.naturalHeight === 1024
    && /OPERATION.*TREE OF LIFE.*GENOMICS.*EVIDENCE.*BALM/.test(image.alt)));
  await shot(member, '05-welcome-opening-settled');
  await pause(1500);
  check('the opening rests: nothing moves on by itself, and the server still has the person on the welcome screen',
    await where(member) === 'art/welcome' && (await api(member, '/api/onboard/state')).state === 'art'
    && !out.requestSchemas.some((row) => row.path === '/api/onboard/advance'));
  await member.click('.onb-art-next');
  await consentScreen(member);
  out.opening = await member.evaluate(() => window.__qaOpening.states);
  check('the opening played and then settled, once', out.opening.filter((row) => row.state === 'playing').length === 1
    && out.opening.findIndex((row) => row.state === 'playing') < out.opening.findLastIndex((row) => row.state === 'settled'));
  check('Continue reaches the next screen without route replacement', new URL(member.url()).pathname === '/onboard');
  check('member session never reuses admin cookies', (await api(member, '/api/auth/session')).user.role === 'member');
  out.sessionCookieAttributes = (await context.cookies()).map(({ name, secure, httpOnly, sameSite, path }) => ({ name, secure, httpOnly, sameSite, path }));
  check('real production session cookie is Secure HttpOnly Strict and host-scoped', out.sessionCookieAttributes.some((cookie) =>
    cookie.name === '__Host-balm_s' && cookie.secure && cookie.httpOnly && cookie.sameSite === 'Strict' && cookie.path === '/'));

  // ---- consent: asked before any question, in the Account lane's own words, off by default
  check('the consent screen comes right after the welcome, and the server holds the place', await where(member) === 'consult/consent'
    && (await api(member, '/api/onboard/state')).step === 'consent');
  const consentTexts = await api(member, '/api/account/consent-texts');
  out.consentScreen = await member.$$eval('.onb-consent-item', (items) => items.map((li) => ({
    scope: li.getAttribute('data-scope'), title: li.querySelector('h2').textContent,
    plain: li.querySelector('.onb-consent-says').textContent,
    effects: [...li.querySelectorAll('.onb-consent-effect')].map((p) => p.textContent),
    on: li.querySelector('input').checked, locked: li.querySelector('input').disabled })));
  check('every consent is shown in the exact words the Account lane publishes', consentTexts.texts.length >= 5
    && out.consentScreen.length === consentTexts.texts.length
    && consentTexts.texts.every((text, i) => { const row = out.consentScreen[i]; return row.scope === text.scope && row.title === text.title
      && row.plain === text.plain && row.effects[0].endsWith(text.allows) && row.effects[1].endsWith(text.stops); }));
  check('every consent is off except the one the account requires, which is on and not a choice here',
    out.consentScreen.every((row) => row.scope === 'store' ? (row.on && row.locked) : (!row.on && !row.locked)));
  check('showing the screen allowed nothing', Object.entries((await api(member, '/api/account/consents')).consents)
    .every(([scope, allowed]) => allowed === (scope === 'store')));
  await switches(member, 'consent-step-desktop', ['#onb-consent-ai_processing', '#onb-consent-swarm']);
  await shot(member, '08-consent-step-all-off');
  await phoneShot(member, '08-consent-step-phone-390');
  await member.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 }); await pause(400);
  await switches(member, 'consent-step-phone', ['#onb-consent-ai_processing']);
  await member.setViewport({ width: 1280, height: 900, deviceScaleFactor: 1 });
  await member.click('#onb-consent-ai_processing');
  check('flipping a switch saves nothing until the button is pressed', (await api(member, '/api/account/consents')).consents.ai_processing === false);
  let consentSaved = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/account/consents' && r.request().method() === 'PUT');
  await member.click('.onb-consent-continue');
  check('the button saves exactly the switch that was turned on', (await (await consentSaved).json()).data.consents.ai_processing === true
    && out.requestSchemas.filter((row) => row.path === '/api/account/consents').at(-1).consents.ai_processing === true
    && Object.keys(out.requestSchemas.filter((row) => row.path === '/api/account/consents').at(-1).consents).length === 1);
  await consult(member);
  check('after consent come the questions', await where(member) === 'consult/questions');

  // ---- the questions: typed always; a microphone only when the server has speech for this person
  out.capability = await api(member, '/api/onboard/voice');
  check('the canonical SCRIPT loader is selected and no cloud speech exists', out.capability.script === 'onboard_profile_v1'
    && out.capability.cloud === false && out.capability.tts.available === false);
  check('the opening says what really happens to an answer', await member.$eval('.onb-log', (node) =>
    node.textContent.includes('goes to this BALM server and no place else') && node.textContent.includes('saved with your account')
    && !/this machine|this device/.test(node.textContent)));
  check('the hint sits above the answer box and Go back is off on the first question', await member.evaluate(() => {
    const hint = document.querySelector('.onb-hint'), form = document.querySelector('.onb-form');
    return hint.getBoundingClientRect().bottom <= form.getBoundingClientRect().top + 1 && document.querySelector('.onb-back').disabled;
  }));
  if (SPEECH) {
    check('speech is set up and consented: the server offers it', out.capability.asr.available === true
      && out.capability.retention.allowed === false);
    await member.waitForSelector('.onb-mic-btn');
    out.micPrivacy = await member.$eval('.onb-mic-privacy', (node) => node.textContent);
    check('the page says where the recording goes and that it is not kept', /goes to this BALM server/.test(out.micPrivacy)
      && /no place else/.test(out.micPrivacy) && /It is not kept\./.test(out.micPrivacy) && !(await member.$('.onb-mic-keep')));
    check('the microphone is a real, named, reachable button', await member.$eval('.onb-mic-btn', (node) => {
      node.scrollIntoView({ block: 'center' });
      const rect = node.getBoundingClientRect();
      const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
      return node.tagName === 'BUTTON' && node.textContent === 'Speak your answer' && rect.height >= 40 && (hit === node || node.contains(hit));
    }));
    await shot(member, '08-questions-with-microphone');
    const turnsBeforeMic = out.requestSchemas.filter((row) => row.path === '/api/onboard/turn').length;
    await member.type('.onb-input', 'I have ');
    // keyboard only: focus the button and press it with Enter, talk, press Space to stop
    await member.focus('.onb-mic-btn'); await member.keyboard.press('Enter');
    await member.waitForSelector('.onb-mic[data-mic-state="recording"]');
    out.micListening = await member.$eval('.onb-mic', (node) => ({ pressed: node.querySelector('.onb-mic-btn').getAttribute('aria-pressed'),
      status: node.querySelector('.onb-mic-status').textContent, live: node.querySelector('.onb-mic-status').getAttribute('aria-live') }));
    await member.waitForFunction(() => document.querySelector('.onb-mic-clock').textContent === '0:01');
    await shot(member, '08-microphone-listening');
    check('the button keeps keyboard focus while it listens, so the same key that started it can stop it',
      await member.evaluate(() => document.activeElement === document.querySelector('.onb-mic-btn')
        && !document.querySelector('.onb-mic-btn').disabled));
    await member.keyboard.press('Space');
    await member.waitForFunction((spoken) => document.querySelector('.onb-input').value === `I have ${spoken}`, {}, config.spoken);
    check('press, talk, press: the words appear in the answer box after what was typed, and focus is in the box',
      await member.evaluate(() => document.activeElement === document.querySelector('.onb-input'))
      && out.micListening.pressed === 'true' && out.micListening.live === 'polite' && /Listening/.test(out.micListening.status));
    const clip = out.requestSchemas.find((row) => row.path === '/api/onboard/transcribe').clip;
    out.micClip = clip;
    check('the browser sent one uncompressed WAV (mono, 16 kHz, 16-bit) to BALM and nothing else',
      clip.riff === 'RIFF' && clip.channels === 1 && clip.rate === 16000 && clip.bits === 16 && clip.seconds >= 1 && clip.seconds < 12
      && out.requestSchemas.filter((row) => row.path === '/api/onboard/transcribe').length === 1);
    check('speaking sent no answer: the question has not moved', (await member.$eval('.onb-count', (node) => node.textContent)) === 'Question 1 of 10'
      && out.requestSchemas.filter((row) => row.path === '/api/onboard/turn').length === turnsBeforeMic);
    check('the microphone was let go after the recording', await member.$eval('.onb-mic', (node) => node.getAttribute('data-mic-state') === 'idle'
      && node.querySelector('.onb-mic-btn').getAttribute('aria-pressed') === 'false'));
    await shot(member, '08-spoken-words-in-the-box');
    // the person changes the words, then sends them: an ordinary typed turn
    await member.$eval('.onb-input', (node) => { node.focus(); node.select(); });
    await member.keyboard.press('Backspace');
    assert.equal(await member.$eval('.onb-input', (node) => node.value), '');
    out.voiceNotice = 'microphone offered';
  } else {
    check('speech is not set up: the server says so', out.capability.asr.available === false && out.capability.asr.reason === 'not_configured');
    check('speech is not set up: the page shows no microphone and says nothing about one', !(await member.$('.onb-mic'))
      && !(await member.$('.onb-mic-quiet')) && !(await member.$('.onb-mic-btn'))
      && !/mic|microphone|voice|speech|speak/i.test(await member.$eval('.onb-consult', (node) => node.textContent)));
    out.voiceNotice = 'no microphone shown';
    await shot(member, '08-questions-typed-only');
  }
  await controls(member, 'typed-consult-desktop', ['.onb-input']);
  await phoneShot(member, '08-typed-consult-phone-390', ['.onb-input']);
  const firstAnswer = await answer(member, 'diabetes');
  check('the page says back what it wrote down, in the words that were typed', firstAnswer.noted.join() === 'diabetes'
    && await member.$eval('.onb-log', (node) => node.textContent.includes('I wrote down: diabetes.')));
  await answer(member, 'metformin');
  check('server remains consult while answers are in progress, and says it is saving them', (await api(member, '/api/onboard/state')).state === 'consult'
    && (await api(member, '/api/onboard/progress')).consult.answered === 2);

  // Close the ENTIRE browser, not just a tab/context. No client state survives.
  await browser.close(); browser = null;
  browser = await launch();
  context = await browser.createBrowserContext(); member = await newPage(context);
  check('reopened browser also starts with an empty member jar', (await context.cookies()).length === 0);
  await login(member, EMAIL, memberIdentity); await consult(member);
  check('whole-browser closure resumes correct server CONSULT stage, never art',
    (await api(member, '/api/onboard/state')).state === 'consult' && !(await member.$('.so-welcome')));
  await shot(member, '09-consult-resumed-after-browser-close');
  await member.goto(`${BASE}/home`, { waitUntil: 'networkidle0' }); await consult(member);
  check('pending direct home load reconciles to server consult stage', new URL(member.url()).pathname === '/onboard');
  const first = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/onboard/turn');
  await member.reload({ waitUntil: 'networkidle0' });
  let reply = (await (await first).json()).data; await consult(member);
  out.script = reply.script;
  assert.equal(reply.script, 'onboard_profile_v1');
  check('a reload resumes on the question the person was on, with nothing asked twice', reply.outcome === 'resumed'
    && reply.question.id === 'history' && reply.progress.answered.join() === 'conditions,medications'
    && (await member.$eval('.onb-count', (node) => node.textContent)) === 'Question 3 of 10');
  const answers = { conditions: 'diabetes', medications: 'metformin', history: 'surgery', history_date: 'March 12, 2024',
    worries: 'cancer', tone: 'plain', reading: '4', focus: 'yes', reminder_date: '2027-03-12', reminder_repeat: 'monthly' };
  let count = 0;
  while (!reply.done && count < 16) {
    assert.ok(Object.hasOwn(answers, reply.question.id), 'known canonical script prompt');
    if (reply.question.id === 'history_date') {
      check('a date question shows a day picker, and a date typed the way people type one is read', reply.question.input === 'date'
        && await member.$eval('.onb-date-row', (node) => !node.hidden && node.querySelector('input').type === 'date'));
    }
    const asked = reply.question.id;
    reply = await answer(member, answers[asked]); count++;
    if (asked === 'history_date') assert.deepEqual(reply.noted, ['2024-03-12']);
    if (count === 4) await shot(member, '10-four-typed-canonical-answers');
  }
  check('canonical script completes with at least four typed answers and no skips', reply.done && reply.progress.answered.length >= 4 && reply.progress.skipped.length === 0);
  out.answered = reply.progress.answered;
  out.profile = reply.profile; // Synthetic canonical result only, never the sealed relay session token.
  // ---- keep what was typed: listed in the person's own words, saved only when confirmed
  await member.waitForSelector('.onb-draft');
  out.drafts = await member.$$eval('.onb-draft', (rows) => rows.map((row) => ({ kind: row.getAttribute('data-kind'),
    text: row.querySelector('.onb-draft-text').value, ticked: row.querySelector('.onb-draft-tick').checked,
    where: row.querySelector('.onb-draft-where').textContent, day: row.querySelector('.onb-draft-day')?.value || null })));
  check('the medicine, the problem and the past event are offered back in the words that were typed', JSON.stringify(out.drafts.map((d) => [d.kind, d.text, d.day]))
    === JSON.stringify([['medicine', 'metformin', null], ['problem', 'diabetes', null], ['visit', 'surgery', '2024-03-12']])
    && out.drafts.every((d) => d.ticked && /card$/.test(d.where)));
  check('the review shows what the person said, not a label they did not say', await member.$eval('.onb-summary', (node) =>
    /Health problems\s*diabetes/.test(node.textContent) && /Medicines\s*metformin/.test(node.textContent)
    && !/Cancer worry|Diabetes note|kept on this device/.test(node.textContent)));
  check('the answer box and its buttons are gone from the review, and the review has the focus and is in view', await member.evaluate(() =>
    document.querySelector('.onb-form').hidden && document.querySelector('.onb-actions').hidden
    && document.querySelectorAll('.onb-fix').length === 1
    && document.activeElement === document.querySelector('.onb-done-title')
    && document.querySelector('.onb-done-title').getBoundingClientRect().top < innerHeight));
  check('listing is not saving: the cards are still empty', (await api(member, '/api/meds/meds')).count === 0
    && (await api(member, '/api/records/items')).count === 0 && (await api(member, '/api/visit/visits')).visits.length === 0);
  await shot(member, '11-review-and-keep');
  await phoneShot(member, '11-review-and-keep-phone-390', ['.onb-draft-text']);
  await member.click('.onb-finish'); await member.waitForSelector('.onb-record-continue');
  out.kept = { meds: (await api(member, '/api/meds/meds')).meds.map((m) => m.name),
    problems: (await api(member, '/api/records/items')).items.map((item) => [item.kind, item.display]),
    visits: (await api(member, '/api/visit/visits')).visits.map((v) => [v.visit_date, v.reason]) };
  check('each confirmed entry is in its own card, saved through that card\'s own route', JSON.stringify(out.kept)
    === JSON.stringify({ meds: ['metformin'], problems: [['problem', 'diabetes']], visits: [['2024-03-12', 'surgery']] })
    && ['/api/meds/meds', '/api/records/items', '/api/visit/visits'].every((path) =>
      out.requestSchemas.filter((row) => row.path === path && row.method === 'POST').length === 1));
  check('the decisions are recorded, so a reload cannot offer or save them again',
    (await api(member, '/api/onboard/progress')).drafts.every((d) => d.decision === 'kept'));

  // ---- first record: add something through the cards' own routes, or leave it for later
  check('confirming reaches the first-record screen in the real server tune stage', (await api(member, '/api/onboard/state')).state === 'tune'
    && await where(member) === 'tune/record');
  out.recordScreen = await member.$$eval('.onb-record-item', (items) => items.map((li) => li.getAttribute('data-kind')));
  check('the first-record screen offers a file, a visit, a medicine, a problem and the way to scans, and says where to do it later',
    out.recordScreen.join() === 'file,visit,medicine,problem,scan'
    && await member.$eval('.onb-record-continue', (node) => node.textContent === 'Do this later')
    && await member.$eval('.onb-later', (node) => /Records, Imaging, Visits or Medications/.test(node.textContent))
    && await member.$eval('.onb-record-imaging', (node) => node.getAttribute('href') === '/app/imaging'));
  await controls(member, 'first-record-desktop', ['.onb-record-file', '.onb-visit-date', '.onb-med-name', '.onb-problem-name']);
  await shot(member, '11-first-record');
  await phoneShot(member, '11-first-record-phone-390', ['.onb-med-name']);
  await member.reload({ waitUntil: 'networkidle0' }); await member.waitForSelector('.onb-record-continue');
  check('a reload on the first-record screen stays on it', await where(member) === 'tune/record');
  await member.type('.onb-problem-name', 'synthetic sore ankle');
  let added = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/records/items' && r.request().method() === 'POST');
  await member.click('[data-kind="problem"] .onb-record-add'); assert.equal((await added).status(), 200);
  const picture = `${DIR}/synthetic-first-record.png`;
  writeFileSync(picture, Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==', 'base64'));
  await (await member.$('.onb-record-file')).uploadFile(picture);
  added = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/records/documents' && r.request().method() === 'POST');
  await member.click('[data-kind="file"] .onb-record-add'); assert.equal((await added).status(), 200);
  await member.waitForFunction(() => document.querySelectorAll('.onb-added li').length === 2);
  check('a typed problem and an uploaded picture are in Records, and the screen lists them', (await api(member, '/api/records/items')).count === 2
    && (await api(member, '/api/records/documents')).count === 1
    && await member.$eval('.onb-record-continue', (node) => node.textContent === 'Go on'));
  await shot(member, '11-first-record-added');
  await member.click('.onb-record-continue'); await member.waitForSelector('.onb-tune-apply');

  // ---- setup: what will change, before it changes
  check('the setup screen is reached in the real server tune stage', (await api(member, '/api/onboard/state')).state === 'tune'
    && await where(member) === 'tune/setup');
  await member.waitForFunction(() => document.querySelectorAll('.onb-preview dt').length >= 3);
  out.preview = await member.$$eval('.onb-preview dt', (nodes) => nodes.map((dt) => [dt.textContent, dt.nextElementSibling.textContent]));
  check('the setup screen shows the cards, the words and the reminder before anything changes', out.preview.length === 4
    && /^Imaging Review, Labs/.test(out.preview[0][1]) && /Edit cards/.test(out.preview[1][1]) && /Plain words/.test(out.preview[2][1])
    && /Sort my health notes, first on 2027-03-12, then every month/.test(out.preview[3][1])
    && !(await api(member, '/api/onboard/tuning')).tuned && (await api(member, '/api/watch/items')).items.length === 0);
  await shot(member, '11-setup-preview');
  await member.reload({ waitUntil: 'networkidle0' }); await member.waitForSelector('.onb-tune-apply');
  check('a reload on the setup screen keeps the answers (the profile comes back from the server)', await where(member) === 'tune/setup'
    && !(await member.$('.onb-tune-again')));
  faults.set(member, '/api/onboard/apply');
  let applying = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/onboard/apply');
  await member.click('.onb-tune-apply');
  assert.equal((await applying).status(), 403);
  await member.waitForFunction(() => document.querySelector('.onb-glue-status').textContent.includes('Please try again'));
  check('real failed apply stays tune without claiming saved setup', (await api(member, '/api/onboard/state')).state === 'tune'
    && !(await api(member, '/api/onboard/tuning')).tuned);
  await shot(member, '12-failed-apply-can-retry');
  applying = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/onboard/apply');
  await member.click('.onb-tune-apply');
  const applied = await (await applying).json(); assert.equal(applied.ok, true); out.applied = applied.data;
  await home(member);
  const cards = await api(member, '/api/home/cards');
  out.homeOrder = cards.cards.map((card) => card.kind);
  out.domOrder = await member.$$eval('.home-cards .tile', (nodes) => nodes.map((node) => node.dataset.kind));
  out.domQuiet = await member.$$eval('.home-cards .tile.tile-quiet', (nodes) => nodes.map((node) => node.dataset.kind));
  assert.deepEqual(out.homeOrder, out.applied.cards.after);
  // Home lays cards out by its own shelves; inside a shelf a card that holds something is a
  // full tile ahead of the cards with nothing yet, and each group keeps the server's order.
  const quietOnHome = (kind) => out.domQuiet.includes(kind);
  out.expectedDomOrder = await member.evaluate(async ({ order, quiet }) => {
    const { SHELVES, MORE_SHELF, shelfFor } = await import('/static/shell/home.js');
    return [...SHELVES, MORE_SHELF].flatMap((shelf) => {
      const mine = order.filter((kind) => shelfFor(kind) === shelf);
      return [...mine.filter((kind) => !quiet.includes(kind)), ...mine.filter((kind) => quiet.includes(kind))];
    });
  }, { order: out.homeOrder, quiet: out.domQuiet });
  assert.deepEqual([...out.domOrder].sort(), [...out.homeOrder].sort());
  assert.deepEqual(out.domOrder, out.expectedDomOrder);
  check('the cards that received what the person kept are on Home and no longer empty', ['meds', 'records', 'visit'].every((kind) =>
    out.domOrder.includes(kind) && !quietOnHome(kind)));
  check('retry applies exact focus-first server order to actual home DOM', out.homeOrder[0] === reply.profile.focus_cards[0]);
  out.tuning = await api(member, '/api/onboard/tuning');
  check('apply is confirmed by tuning and done readbacks', out.tuning.tuned && (await api(member, '/api/onboard/state')).state === 'done');
  check('finishing deleted what onboarding had saved along the way', (await api(member, '/api/onboard/progress')).consult.saved === false
    && Object.keys((await api(member, '/api/onboard/progress')).said).length === 0);
  if (out.applied.reminders.status === 'ok') {
    const watch = await api(member, '/api/watch/items');
    check('claimed reminder creation has real watch item readback', out.applied.reminders.created > 0 && watch.items.length >= out.applied.reminders.created);
    out.watchCount = watch.items.length;
  } else {
    check('missing watch never claims a reminder created', out.applied.reminders.status === 'watch_unavailable' && out.applied.reminders.created === 0);
  }
  await shot(member, '13-tuned-ordered-home');
  await member.reload({ waitUntil: 'networkidle0' }); await home(member);
  check('home reload stays home after server done', !(await member.$('.onb-glue')));
  await shot(member, '14-home-after-reload');
  await member.goto(`${BASE}/onboard`, { waitUntil: 'networkidle0' }); await home(member);
  check('direct onboard URL for completed member returns home', !(await member.$('.onb-glue')));
  await member.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
  check('phone home has no horizontal overflow', await member.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await shot(member, '15-home-phone-390');
  await member.setViewport({ width: 1280, height: 900, deviceScaleFactor: 1 });

  adminContext = await browser.createBrowserContext(); admin = await newPage(adminContext);
  await login(admin, 'qa-admin@fixture.test', adminIdentity); await home(admin);
  out.mountedLanes = [];
  for (const lane of EXPECTED_LANES) {
    const paths = config.routes.filter((path) => path.startsWith(`/api/${lane}/`) || path === `/api/${lane}`);
    assert.ok(paths.length > 0, `${lane} has actual registered API routes`);
    if (lane === 'anchor') {
      // Real LANE.card=None by design: admin API/member proofs, not an invented twentieth page.
      assert.deepEqual(paths, ['/api/anchor/anchors', '/api/anchor/proof/{seq}', '/api/anchor/run', '/api/anchor/status']);
      const status = await api(admin, '/api/anchor/status');
      assert.equal(status.mode, 'prepare');
      out.mountedLanes.push({ lane, apiRoutes: paths, card: null, actualAdminStatus: status });
      continue;
    }
    const delivered = await member.evaluate(async (id) => {
      const shell = await fetch(`/app/${id}`);
      const module = await fetch(`/static/lanes/${id}/page.js`);
      return { shell: shell.status, module: module.status };
    }, lane);
    assert.deepEqual(delivered, { shell: 200, module: 200 });
    out.mountedLanes.push({ lane, apiRoutes: paths, ...delivered });
  }
  check('all twenty lanes mount real APIs, nineteen native pages and cardless anchor prepare status', out.mountedLanes.length === 20);
  const prodWatch = await api(member, '/api/watch/board');
  check('real production Watch capability is demo OFF', prodWatch.demo_enabled === false);

  // Actual account controls, no synthetic consent endpoint or hidden UI mutation.
  await member.goto(`${BASE}/app/account`, { waitUntil: 'networkidle0' });
  await member.click('[data-tab="consents"]'); await member.waitForSelector('#consent-ai_processing');
  const defaults = await api(member, '/api/account/consents');
  check('Account shows what onboarding asked: the one consent given there is on, the rest are as they started', defaults.consents.store === true
    && defaults.consents.ai_processing === true
    && ['literature', 'swarm', 'share_clinician'].every((scope) => defaults.consents[scope] === false));
  await controls(member, 'consent-desktop', ['#consent-ai_processing', '#consent-store']);
  await shot(member, '15-consent-defaults-desktop');
  let consentResponse = waitResponse(member, (response) => new URL(response.url()).pathname === '/api/account/consents' && response.request().method() === 'PUT');
  await member.click('#consent-literature');
  const allowed = await (await consentResponse).json();
  check('real checkbox sends boolean allow and server reads it back', allowed.ok === true && allowed.data.consents.literature === true
    && (await api(member, '/api/account/consents')).consents.literature === true);
  await member.reload({ waitUntil: 'networkidle0' });
  await member.click('[data-tab="consents"]'); await member.waitForSelector('#consent-ai_processing[checked]');
  await phoneShot(member, '15-consent-allowed-phone-390', ['#consent-ai_processing']);
  consentResponse = waitResponse(member, (response) => new URL(response.url()).pathname === '/api/account/consents' && response.request().method() === 'PUT');
  const consentWritesBeforeCancel = out.requestSchemas.filter((row) => row.path === '/api/account/consents').length;
  await member.click('#consent-ai_processing');
  // A correct withdrawal opens confirmation; the attribute/property defect instead submits immediately.
  await member.waitForFunction(() => document.querySelector('dialog[open]') || [...document.querySelectorAll('[role="status"]')].some((node) => node.textContent.includes('Consent')));
  if (await member.$('dialog[open]')) {
    await member.click('dialog[open] button[value="cancel"]');
    const cancelState = await member.$eval('#consent-ai_processing', (node) => ({ checked: node.checked, initial: node.hasAttribute('checked') }));
    finding('cancelled consent withdrawal restores native checkbox without a write', cancelState.checked === true
      && (await api(member, '/api/account/consents')).consents.ai_processing === true
      && out.requestSchemas.filter((row) => row.path === '/api/account/consents').length === consentWritesBeforeCancel, cancelState);
    await member.click('#consent-ai_processing');
    await member.waitForFunction(() => document.querySelector('dialog[open]') || [...document.querySelectorAll('[role="status"]')].some((node) => node.textContent.includes('Consent')));
    if (await member.$('dialog[open]')) await member.click('dialog[open] button[value="confirm"]');
  } else finding('consent withdrawal asks for actual confirmation before submitting', false, { submittedBeforeConfirmation: true });
  const withdrawal = await (await consentResponse).json();
  const afterWithdrawal = await api(member, '/api/account/consents');
  out.consent = { defaults: defaults.consents, allowed: allowed.data.consents,
    withdrawalResponse: withdrawal.data.consents, afterWithdrawal: afterWithdrawal.consents,
    events: afterWithdrawal.events.map(({ scope, allowed }) => ({ scope, allowed })) };
  finding('real consent withdrawal is persisted and versioned without silent reallow', withdrawal.ok === true
    && withdrawal.data.consents.ai_processing === false && afterWithdrawal.consents.ai_processing === false
    && afterWithdrawal.events.some((event) => event.scope === 'ai_processing' && event.allowed === false), out.consent);
  await shot(member, '15-consent-after-withdrawal');
  await member.goto(`${BASE}/home`, { waitUntil: 'networkidle0' }); await home(member);

  // At desktop width the card list is a column beside the page (the "Cards" button exists only below 1100px).
  check('the card list is beside the page at desktop width', await member.$eval('[aria-label="Switch card"]', (node) => getComputedStyle(node).display === 'none')
    && await member.$eval('#rail a[href="/app/lit-team"]', (node) => node.getBoundingClientRect().width > 0));
  await member.click('#rail a[href="/app/lit-team"]');
  await member.waitForSelector('#lit-team-question');
  check('real shell navigation exposes literature team', new URL(member.url()).pathname === '/app/lit-team');
  await member.type('#lit-team-question', 'What evidence supports metformin in diabetes?');
  const draftResponse = waitResponse(member, (r) => new URL(r.url()).pathname === '/api/lit/team-chat' && r.request().method() === 'POST');
  await member.evaluate(() => [...document.querySelectorAll('button')].find((node) => node.textContent === 'Save question for later').click());
  const draft = (await (await draftResponse).json()).data;
  await member.waitForSelector('[data-draft]');
  check('mounted literature API saves honest draft without inference/corpus claims', draft.status === 'draft' && draft.final === null);
  const replay = await api(member, `/api/lit/team-chat/${draft.id}`);
  check('literature draft has owner-only actual API readback', replay.id === draft.id && replay.status === 'draft' && replay.final === null);
  await shot(member, '16-literature-shell-real-api-draft');

  out.edgeStages = [];
  for (const stage of ['art', 'consult', 'tune']) {
    const edgeInvite = await invite(admin, `retry-${stage}`);
    const edgeContext = await browser.createBrowserContext(); const edge = await newPage(edgeContext);
    if (stage !== 'art') await edge.emulateMediaFeatures([{ name: 'prefers-reduced-motion', value: 'reduce' }]);
    await enroll(edge, edgeInvite.link, 'Synthetic Retry Member');
    await edge.waitForSelector('.so-welcome'); await edge.waitForSelector('.onb-art-next');
    if (stage === 'art') {
      await edge.waitForFunction(() => window.__qaOpening.states.some((row) => row.state === 'playing'));
      check('with normal motion the opening plays', await edge.$eval('.so-welcome', (node) => !node.hidden));
    } else {
      const motion = await edge.evaluate(() => ({ states: window.__qaOpening.states.map((row) => row.state),
        now: document.querySelector('.so-welcome').getAttribute('data-so-w'), veil: !!document.querySelector('.so-veil'),
        risen: document.querySelectorAll('.so-rise, .so-grow').length,
        mediaReduced: matchMedia('(prefers-reduced-motion: reduce)').matches }));
      out.motionChecks ||= []; out.motionChecks.push({ stage, ...motion });
      check(`${stage} reduced motion shows the opening complete and still, never playing`, motion.mediaReduced
        && motion.now === 'settled' && !motion.states.includes('playing') && !motion.veil && motion.risen === 0);
      await edge.click('.onb-art-next'); await consentScreen(edge);
    }
    if (stage === 'consult') {
      // This person leaves every switch off: typing works, and there is no microphone button.
      await passConsent(edge);
      check('leaving the consents off writes nothing', Object.entries((await api(edge, '/api/account/consents')).consents)
        .every(([scope, allowed]) => allowed === (scope === 'store')));
      await edge.waitForFunction((speech) => !speech || document.querySelector('.onb-mic-quiet'), {}, SPEECH);
      out.noConsentMic = await edge.$eval('.onb-mic-slot', (node) => ({ text: node.textContent, buttons: node.querySelectorAll('button').length }));
      check('without the AI consent there is never a microphone button', out.noConsentMic.buttons === 0
        && (SPEECH ? /needs your OK.*Account, under Consents.*You can type/.test(out.noConsentMic.text) : out.noConsentMic.text === ''));
      const empties = out.requestSchemas.filter((row) => row.path === '/api/onboard/turn').length;
      await edge.click('.onb-send');
      check('an empty Send says what to do instead of doing nothing', await edge.$eval('.onb-hint', (node) => /Type an answer first/.test(node.textContent))
        && out.requestSchemas.filter((row) => row.path === '/api/onboard/turn').length === empties);
      await shot(edge, '17-questions-no-consent');
    }
    if (stage === 'tune') {
      // Explicit supplemental server-stage fixture; NOT a substitute for headline canonical answers.
      await api(edge, '/api/onboard/advance', 'POST', { to: 'tune' });
      await api(edge, '/api/onboard/step', 'POST', { to: 'setup' });
      await edge.reload({ waitUntil: 'networkidle0' }); await edge.waitForSelector('.onb-tune-again');
      check('tune reload with no answers offers recollection, never fabricated profile', !(await api(edge, '/api/onboard/tuning')).tuned
        && !(await edge.$('.onb-tune-apply')));
    }
    faults.set(edge, '/api/onboard/skip');
    const failed = waitResponse(edge, (r) => new URL(r.url()).pathname === '/api/onboard/skip');
    await leave(edge); assert.equal((await failed).status(), 403);
    await edge.waitForFunction(() => document.querySelector('.onb-glue-status').textContent.includes('Please try again'));
    check(`failed ${stage} skip retains correct server stage`, (await api(edge, '/api/onboard/state')).state === stage);
    if (stage === 'consult') {
      await edge.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
      check('phone consult has no horizontal overflow', await edge.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await shot(edge, `17-retry-skip-${stage}`);
    await leave(edge); await home(edge);
    check(`${stage} skip retry reads back done with no substitute tuning`, (await api(edge, '/api/onboard/state')).state === 'done'
      && !(await api(edge, '/api/onboard/tuning')).tuned);
    out.edgeStages.push({ stage, state: 'done', tuned: false });
    await edgeContext.close();
  }
  const dataInvite = await invite(admin, 'data-motion');
  const dataContext = await browser.createBrowserContext(); const dataPage = await newPage(dataContext);
  await dataPage.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
  await dataPage.evaluateOnNewDocument(() => {
    function reduce() {
      if (!document.documentElement) return false;
      document.documentElement.setAttribute('data-motion', 'reduce');
      return true;
    }
    if (!reduce()) {
      const observer = new MutationObserver(() => { if (reduce()) observer.disconnect(); });
      observer.observe(document, { childList: true, subtree: true });
    }
  });
  await enroll(dataPage, dataInvite.link, 'Synthetic Data Motion Member');
  await dataPage.waitForSelector('.so-welcome'); await dataPage.waitForSelector('.onb-art-next');
  out.dataMotion = await dataPage.evaluate(() => ({ states: window.__qaOpening.states.map((row) => row.state),
    now: document.querySelector('.so-welcome').getAttribute('data-so-w'), veil: !!document.querySelector('.so-veil'),
    dataReduced: document.documentElement.getAttribute('data-motion') === 'reduce',
    osReduced: matchMedia('(prefers-reduced-motion: reduce)').matches }));
  check('explicit data-motion first-time path shows the opening complete and still', out.dataMotion.dataReduced
    && !out.dataMotion.osReduced && out.dataMotion.now === 'settled' && !out.dataMotion.states.includes('playing') && !out.dataMotion.veil);
  await shot(dataPage, '18-data-motion-welcome-phone-390');
  check('phone welcome has no horizontal overflow', await dataPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await dataPage.click('.onb-art-next'); await consentScreen(dataPage);
  await leave(dataPage); await home(dataPage); await dataContext.close();

  // A separate REAL first-time account stays at phone width for the whole opening.
  const phoneInvite = await invite(admin, 'normal-phone');
  const phoneContext = await browser.createBrowserContext(); const phoneArt = await newPage(phoneContext);
  await phoneArt.setViewport({ width: 390, height: 844, deviceScaleFactor: 1 });
  await enroll(phoneArt, phoneInvite.link, 'Synthetic Phone Artwork Member');
  await phoneArt.waitForFunction(() => window.__qaOpening.states.some((row) => row.state === 'playing'));
  await phoneArt.waitForSelector('.so-welcome[data-so-w="settled"]');
  await phoneArt.waitForFunction(() => { const image = document.querySelector('.so-w-art img'); return image && image.complete && image.naturalWidth === 1024; });
  await shot(phoneArt, '18-welcome-opening-phone-390');
  const phonePaint = out.shotStates.at(-1);
  check('phone screenshot actually contains the settled opening with the full original before and after capture', [phonePaint.before, phonePaint.after]
    .every((state) => state.stage === 'art' && state.opening === 'settled' && state.image === MASTER));
  check('phone opening has no horizontal overflow and Continue is in reach', await phoneArt.evaluate(() => {
    const next = document.querySelector('.onb-art-next');
    next.scrollIntoView({ block: 'center' });
    const rect = next.getBoundingClientRect();
    const hit = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
    return document.documentElement.scrollWidth <= innerWidth && (hit === next || next.contains(hit));
  }));
  await phoneArt.click('.onb-art-next'); await consentScreen(phoneArt);
  check('phone opening also reaches the consent screen', await where(phoneArt) === 'consult/consent');
  await leave(phoneArt); await home(phoneArt); await phoneContext.close();

  const returningContext = await browser.createBrowserContext(); const returning = await newPage(returningContext);
  await returning.goto(`${BASE}/login`, { waitUntil: 'networkidle0' });
  await controls(returning, 'returning-login-desktop', ['#in-email', '#in-pw']);
  await phoneShot(returning, '19-returning-login-phone-390', ['#in-email', '#in-pw']);
  check('returning sign-in has no welcome opening to sit through: its fields are there and usable at once', !(await returning.$('.so-welcome'))
    && await returning.evaluate(() => window.__qaOpening.states.length === 0
      && !document.querySelector('#in-email').disabled && !document.querySelector('#in-pw').disabled));
  await returning.type('#in-email', EMAIL); await returning.type('#in-pw', PASSWORD);
  await returning.click('#f-cred button[type=submit]'); await returning.waitForSelector('#f-totp');
  check('returning two-factor check preserves invited identity', await returning.$eval('.who b', (node) => node.textContent) === EMAIL);
  await returning.type('#in-code', memberIdentity.recoveryCode); await returning.click('#f-totp button[type=submit]'); await home(returning);
  check('real one-time recovery login returns completed member directly home without art',
    (await api(returning, '/api/auth/session')).onboarding_state === 'done' && !(await returning.$('.so-welcome')));
  const replayContext = await browser.createBrowserContext(); const recoveryReplay = await newPage(replayContext);
  await recoveryReplay.goto(`${BASE}/login`, { waitUntil: 'networkidle0' });
  await recoveryReplay.type('#in-email', EMAIL); await recoveryReplay.type('#in-pw', PASSWORD);
  await recoveryReplay.click('#f-cred button[type=submit]'); await recoveryReplay.waitForSelector('#f-totp');
  negativePaths.set(recoveryReplay, '/api/auth/totp');
  const rejectedRecovery = waitResponse(recoveryReplay, (response) => new URL(response.url()).pathname === '/api/auth/totp');
  await recoveryReplay.type('#in-code', memberIdentity.recoveryCode); await recoveryReplay.click('#f-totp button[type=submit]');
  assert.equal((await rejectedRecovery).status(), 401); await recoveryReplay.waitForSelector('.form-error');
  check('the same real recovery code is rejected on replay and leaves sign-in locked', new URL(recoveryReplay.url()).pathname === '/login'
    && !!(await recoveryReplay.$('#f-totp')) && (await replayContext.cookies()).length === 0);
  await replayContext.close(); await returningContext.close();
  // Page limit intentionally exercises more than one real endpoint page and grouped history items.
  const pages = [], events = [];
  let before = null;
  for (let count = 0; count < 100; count++) {
    const payload = await api(member, '/api/account/history?limit=5' + (before ? `&before_seq=${before}` : ''));
    pages.push(payload);
    for (const event of payload.events) events.push(...(event.type === 'group' ? event.items : [event]));
    if (payload.page.has_more === false) break;
    assert.ok(payload.page.next_before_seq && payload.page.next_before_seq !== before, 'history cursor makes progress');
    before = payload.page.next_before_seq;
  }
  check('actual history endpoint paginates to terminal false with unique sequences', pages.length > 1
    && pages.at(-1).page.has_more === false && events.length === new Set(events.map((event) => event.seq)).size);
  writeFileSync(`${DIR}/audit-endpoint.json`, JSON.stringify(pages, null, 2));
  out.audit = events.filter((event) => event.action.startsWith('onboard.')).map(({ seq, ts, action, meta }) => ({ seq, ts, action, meta }));
  check('audit proves actual canonical completion, exactly three stage advances and two screen moves, in order',
    out.audit.filter((event) => event.action === 'onboard.advance').length === 3
    && JSON.stringify(out.audit.filter((event) => event.action === 'onboard.step').map((event) => event.meta.to).sort()) === JSON.stringify(['questions', 'setup'])
    && out.audit.some((event) => event.action === 'onboard.consult_done' && event.meta.src === 'onboard_profile_v1')
    && out.audit.some((event) => event.action === 'onboard.keep' && event.meta.kept === 1)
    && out.audit.filter((event) => event.action === 'onboard.tuned').length === 1);
  if (SPEECH) {
    check('the one spoken clip is in the access history by outcome and length only, and was not kept',
      out.audit.filter((event) => event.action === 'onboard.asr').length === 1
      && out.audit.find((event) => event.action === 'onboard.asr').meta.outcome === 'ok'
      && out.audit.find((event) => event.action === 'onboard.asr').meta.retained === false
      && !JSON.stringify(out.audit).includes(config.spoken));
  } else check('no speech event exists when speech is not set up', out.audit.every((event) => event.action !== 'onboard.asr'));
  out.auditVerify = await api(admin, '/api/admin/audit/verify');
  check('actual admin endpoint verifies global chain covering subject history', out.auditVerify.ok === true && out.auditVerify.checked >= events.length);
  check('all four injected write rejections came from actual 403 endpoint responses', out.expectedRejectedWrites.length === 4
    && out.responses.filter((response) => response.expected && response.status === 403).length === 4);
  check('no unexpected HTTP failures', out.responses.every((response) => response.expected));
  check('zero browser page errors', out.errors.length === 0);
  check('zero unexpected console errors', out.unexpectedConsole.length === 0);
  check('zero CSP violations', out.csp.length === 0);
  check('zero unexpected external requests', out.external.length === 0);
  check('actual submitted fields match the accepted auth consent and canonical turn schemas', out.schemaErrors.length === 0
    && ['/api/auth/invite/accept', '/api/auth/login', '/api/auth/totp', '/api/account/consents', '/api/onboard/turn']
      .every((path) => out.requestSchemas.some((row) => row.path === path))
    && out.requestSchemas.some((row) => row.path === '/api/onboard/transcribe') === SPEECH);
  check('at least eight screenshots including phone width', out.shots.length >= 8 && out.shots.some((path) => path.includes('phone-390')));
  assert.deepEqual(out.findings, [], 'no unresolved application finding may pass this journey');
  out.pass = true;
} catch (error) {
  out.pass = false;
  out.failure = redact(error.stack || error);
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  await pause(50);
  if (!out.browserProcesses.every((record) => record.stopped)) { out.pass = false; process.exitCode = 1; }
  const serialized = JSON.stringify(out, null, 2);
  // Fail rather than write a token/secret-bearing artifact. Only in-memory synthetic values checked.
  if ([...sensitive].some((secret) => secret && serialized.includes(secret))) {
    writeFileSync(`${DIR}/e2e-result.json`, JSON.stringify({ pass: false, failure: 'artifact redaction guard triggered' }));
    process.exitCode = 1;
  } else writeFileSync(`${DIR}/e2e-result.json`, serialized);
  console.log(JSON.stringify({ pass: out.pass, checks: out.checks.length, shots: out.shots.length,
    answered: out.answered?.length, script: out.script, homeOrder: out.homeOrder,
    errors: out.errors, csp: out.csp, external: out.external, failure: out.failure }, null, 2));
}
