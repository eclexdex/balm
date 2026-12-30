'use strict';
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem('balm-door-session') || '';
let currentView = 'welcome';
function message(text, error = false) {
  $('message').textContent = text;
  $('message').classList.toggle('error', error);
  $('message').hidden = !text;
}
function authenticated() {
  $('nav').hidden = !token;
  $('logout').hidden = !token;
}
function view(name) {
  if (!token && !['welcome', 'register'].includes(name)) name = 'register';
  currentView = name;
  document.querySelectorAll('[data-page]').forEach(el => { el.hidden = el.dataset.page !== name; });
  document.querySelectorAll('nav [data-view]').forEach(el => {
    if (el.dataset.view === name) el.setAttribute('aria-current', 'step');
    else el.removeAttribute('aria-current');
  });
  message('');
  if (name === 'status') loadStatus();
  if (name === 'profile') profileStep(false);
  $('main').focus({preventScroll: true});
}
async function api(path, body, admission) {
  const headers = {'Authorization': 'Bearer ' + (admission || token)};
  const options = {method: body === undefined ? 'GET' : 'POST', headers, credentials: 'omit', cache: 'no-store', redirect: 'error'};
  if (body !== undefined) { headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
  let response;
  try { response = await fetch(path, options); }
  catch (_) { throw new Error('The connection is unavailable. We have not assumed this step succeeded. Please try again.'); }
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && !admission) {
      token = ''; sessionStorage.removeItem('balm-door-session'); authenticated();
    }
    throw new Error(typeof result.detail === 'string' ? result.detail : 'Please check your details and try again.');
  }
  return result;
}
function setLocalLink(element, raw, port, path) {
  const url = new URL(raw);
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || url.port !== port || (path && url.pathname !== path) || url.username || url.password) {
    throw new Error('The local service link could not be verified. No handoff was made.');
  }
  element.href = url.href;
  element.removeAttribute('aria-disabled');
}
async function loadMe() {
  const me = await api('/me');
  $('greeting').textContent = 'Saved for ' + me.name + '.';
  $('birth-date').value = me.profile.birth_date || '';
  $('gender').value = me.profile.gender || '';
  $('language').value = me.profile.language || '';
  setLocalLink($('consent-link'), me.consent_url, '18910', '/sign');
}
function profileStep(second) {
  $('profile-first').hidden = second;
  $('profile-second').hidden = !second;
}
async function busy(button, fn) {
  button.disabled = true;
  try { await fn(); } catch (error) { message(error.message, true); }
  finally { button.disabled = false; }
}
document.querySelectorAll('[data-view]').forEach(el => el.addEventListener('click', () => view(el.dataset.view)));
$('register-form').addEventListener('submit', (event) => {
  event.preventDefault();
  busy(event.submitter, async () => {
    message('Saving your demo registration…');
    try {
      const result = await api('/register', {name: $('name').value, email: $('email').value, preferred_contact: $('contact').value}, $('access-code').value);
      token = result.door_token;
      sessionStorage.setItem('balm-door-session', token);
      authenticated();
      await loadMe();
      view('profile');
      message('Your demo registration was saved. No review has started.');
    } finally { $('access-code').value = ''; }
  });
});
$('profile-next').addEventListener('click', () => { profileStep(true); $('language').focus(); });
$('profile-back').addEventListener('click', () => profileStep(false));
$('profile-form').addEventListener('submit', event => {
  event.preventDefault();
  busy(event.submitter, async () => {
    const body = {};
    if ($('birth-date').value) body.birth_date = $('birth-date').value;
    if ($('gender').value) body.gender = $('gender').value;
    if ($('language').value) body.language = $('language').value;
    if (!Object.keys(body).length) { message('No details selected. Choose an answer or skip this step.'); return; }
    await api('/profile', body);
    view('consent');
    message('Your details were saved. Permission is a separate choice.');
  });
});
$('start-interview').addEventListener('click', () => busy($('start-interview'), async () => {
  $('interview-link').hidden = true;
  const result = await api('/start-interview', {});
  setLocalLink($('interview-link'), result.interview_url, '18914');
  $('interview-link').hidden = false;
  message('The local interview page is available. Open the link to continue. No interview has been marked started here.');
}));
function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function renderStatus(data) {
  $('case-list').replaceChildren();
  if (!Array.isArray(data.cases) || data.total !== data.cases.length || data.available !== true) throw new Error('Case history could not be confirmed. No progress has been assumed.');
  $('case-summary').textContent = data.cases.length ? `${data.total} ${data.total === 1 ? 'case' : 'cases'} on your record.` : 'No case yet — nothing has run.';
  $('timeline-note').textContent = data.timeline_note || '';
  for (const item of data.cases) {
    const card = node('article', undefined, 'case-card');
    card.append(node('h2', item.label), node('p', item.notice), node('p', 'Case ' + item.case_id, 'case-id'));
    const list = node('ol', undefined, 'timeline');
    for (const entry of item.timeline) {
      const li = node('li');
      const time = node('time', new Date(entry.ts).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'}));
      time.dateTime = entry.ts;
      li.append(node('span', entry.label), time);
      list.append(li);
    }
    card.append(list); $('case-list').append(card);
  }
}
async function loadStatus() {
  $('case-list').replaceChildren(); $('timeline-note').textContent = '';
  $('case-summary').textContent = 'Checking the case service…';
  await busy($('refresh-status'), async () => {
    try { renderStatus(await api('/status')); }
    catch (error) { $('case-summary').textContent = 'Case history unavailable. No progress has been assumed.'; throw error; }
  });
}
$('refresh-status').addEventListener('click', loadStatus);
$('logout').addEventListener('click', () => busy($('logout'), async () => {
  await api('/logout', {});
  token = ''; sessionStorage.removeItem('balm-door-session'); authenticated();
  $('register-form').reset(); $('profile-form').reset(); $('greeting').textContent = '';
  $('case-list').replaceChildren(); $('case-summary').textContent = '';
  $('consent-link').removeAttribute('href'); $('interview-link').removeAttribute('href'); $('interview-link').hidden = true;
  view('welcome'); message('This demo session has ended.');
}));
authenticated();
if (token) loadMe().then(() => view('status')).catch(error => { view('welcome'); message(error.message, true); });
