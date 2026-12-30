/* BALM Conversations panel (CONTRACT §8) — scheduling handoff, voice turns and
 * confirmed review inside the Interview page, as a sibling section.
 *
 * mountConversations(target, ctx) renders into target and returns a SYNCHRONOUS
 * cleanup closure the parent calls when the section is removed.
 *
 * Rules baked in: all traffic rides ctx.api on the two page.js lane paths
 * (GET /api/interview/conversations, POST /api/interview/step); every request
 * except GET, pair, unlink, join and receipt carries the call id. Opaque codes
 * are typed by hand and only ever travel in POST bodies — never in URLs, links
 * or storage. The scheduling service calendar link is portal + '/my/calendar' with
 * rel="noopener noreferrer" and no query. The pairing password is read and
 * cleared synchronously at submit and never kept. Saving always goes through
 * preview -> ticket -> apply(ticket) -> readback; an edit invalidates the
 * ticket. Voice is per-turn opt-in: gate, then spoken prompt, then the page's
 * own microphone; heard words are NEVER auto-submitted. An emergency notice
 * ends the call before any continuation. No raw-HTML sinks, no inline styles,
 * no handlers as attributes, no experiments' globals. */
import { h, el, ui } from '../../kit/balm.js';
import { createMic } from '../../shell/onboard_mic.js';

const CSS_HREF = '/static/lanes/interview/conversations.css';
const LANE_GET = '/api/interview/conversations';
const LANE_POST = '/api/interview/step';
const HEX64_RE = /^[0-9a-f]{64}$/;
const ORIGIN_RE = /^https:\/\/[a-z0-9][a-z0-9.-]*(:\d+)?$/i;
const MODE_WORD = { welcome: 'Welcome', checkin: 'Check-in' };
const NOT_CLINICAL = 'This is not a clinical or emergency service. If you are in danger, contact your local emergency number.';

function ensureCss() {
  if (typeof document === 'undefined' || !document.head) return;
  for (const l of document.head.childNodes || []) {
    if (l.getAttribute && l.getAttribute('href') === CSS_HREF) return;
  }
  const link = document.createElement('link');
  link.setAttribute('rel', 'stylesheet');
  link.setAttribute('href', CSS_HREF);
  document.head.appendChild(link);
}

function sayWhen(epochSec, zone) {
  try {
    const f = new Intl.DateTimeFormat('en-US', { timeZone: zone, dateStyle: 'medium', timeStyle: 'short' });
    return f.format(new Date(epochSec * 1000));
  } catch { return null; }
}

/** The microphone's POST for one clip: exact step wire, call and rev pinned to the
 *  turn that opened the gate. Exported so the wire shape is testable in isolation. */
export function makeHearApi(post, call, rev) {
  return (path, opts) => post(LANE_POST, {
    method: 'POST',
    body: {
      op: 'hear', call, rev,
      audio_b64: (opts && opts.body && opts.body.audio_b64) || '',
      sample_rate: (opts && opts.body && opts.body.sample_rate) || 16000,
    },
  });
}

function fmtSetting(v) {
  if (v == null) return 'Default';
  return Array.isArray(v) ? v.join(', ') : String(v);
}

/** Mount the panel. Returns a synchronous cleanup closure. An optional
 *  {signal} (the page's own AbortController signal) tears the panel down at
 *  once on abort, even while the first status GET or an import is in flight. */
export async function mountConversations(target, ctx, opts = {}) {
  ensureCss();
  const S = {
    alive: true, busy: false, status: null, failed: false,
    starter: null, pairing: false,
    joinNote: '',
    homeNote: '',
    call: null, callStopped: false, view: null,
    draft: '', voiceOn: false, voiceToken: 0, statusMsg: '',
    mic: null, env: ctx && ctx.env,
    reviewCtl: [], ticket: null, receipt: null, notice: null,
    controller: typeof AbortController === 'function' ? new AbortController() : null,
  };
  const root = h('div', { class: 'lane-conversations stack', 'aria-label': 'Private conversations' });
  el.clear(target);
  target.appendChild(root);

  /* Outer-abort seam: the page can unmount while the first status GET (or a
   * late import of this module) is still in flight. An abort must tear the
   * panel down at once — and a reply that lands afterwards must draw nothing. */
  function outerTeardown() {
    if (!S.alive) return;
    S.alive = false;
    S.voiceToken += 1;
    if (S.call && !S.callStopped) { S.callStopped = true; stepFire({ op: 'stop', call: S.call }); }
    dropMic();
    stopAudio();
    if (S.controller) { try { S.controller.abort(); } catch { /* gone */ } }
    try { el.clear(target); } catch { /* gone */ }
  }
  const outerSignal = opts && opts.signal;


  const callApi = (path, opts) => {
    const merged = Object.assign({}, opts);
    if (S.controller) merged.signal = S.controller.signal;
    return ctx.api(path, merged);
  };
  /* Fire-and-forget step POSTs that must survive the panel going away. */
  const stepFire = (body) => {
    try { Promise.resolve(ctx.api(LANE_POST, { method: 'POST', body })).catch(() => {}); } catch { /* gone */ }
  };
  const step = (body) => callApi(LANE_POST, { method: 'POST', body });

  /* A server notice (emergency) outranks every continuation: it closes the call. */
  function takeNotice(d) {
    if (!d || !d.notice) return false;
    S.notice = {
      headline: String(d.notice.headline || 'Please stop here.'),
      lines: Array.isArray(d.notice.lines) ? d.notice.lines.map(String) : [],
    };
    S.call = null; S.callStopped = true;
    S.voiceToken += 1; // anything still in flight from this call is dropped
    S.draft = ''; S.voiceOn = false; S.ticket = null; S.reviewCtl = [];
    dropMic();
    stopAudio();
    return true;
  }

  async function loadStatus() {
    try {
      const d = await callApi(LANE_GET);
      // the native ctx.api terminal shape: a plain object or nothing usable
      if (!d || typeof d !== 'object' || Array.isArray(d)) throw new Error('malformed status');
      S.status = d;
      S.failed = false;
    } catch {
      S.status = null;
      S.failed = true;
    }
    render();
  }

  /* Native speech playback through AudioContext only — the packaged BALM CSP is
   * default-src 'self', so media never rides a data or object URL of any kind.
   * Decoded from base64 bytes via decodeAudioData; resume() happens inside the
   * person's click (user gesture). Interrupt and teardown stop the source and
   * close the context; no CSP relaxation is needed or asked for. */
  let actx = null, srcNode = null, finishPlayback = null;
  function stopAudio() {
    const resolve = finishPlayback;
    finishPlayback = null;
    try { if (srcNode) { srcNode.onended = null; srcNode.stop(); } } catch { /* gone */ }
    srcNode = null;
    try { if (actx && actx.state !== 'closed') actx.close(); } catch { /* gone */ }
    actx = null;
    if (resolve) resolve(false);
  }
  function prepareAudio() {
    stopAudio();
    const AC = typeof AudioContext === 'function' ? AudioContext : null;
    if (!AC || typeof atob !== 'function') return null;
    try {
      const ctx = new AC();
      actx = ctx;
      // Resume synchronously in the user's click, before either HTTP request.
      const ready = Promise.resolve(ctx.resume?.()).then(() => true, () => false);
      return { ctx, ready };
    } catch { stopAudio(); return null; }
  }
  async function playWavB64(b64, audio) {
    if (!audio || actx !== audio.ctx) return false;
    const { ctx, ready } = audio;
    try {
      const bin = atob(String(b64).replace(/\s+/g, ''));
      if (!bin.length || bin.length > 2 * 1024 * 1024) return false;
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
      if (!(await ready) || actx !== ctx) return false;
      const buf = await new Promise((res, rej) => { ctx.decodeAudioData(bytes.buffer, res, rej); });
      if (actx !== ctx) return false;
      srcNode = ctx.createBufferSource();
      srcNode.buffer = buf;
      srcNode.connect(ctx.destination);
      return await new Promise((resolve) => {
        finishPlayback = resolve;
        srcNode.onended = () => resolve(true);
        srcNode.start(0);
      });
    } catch {
      return false;
    } finally {
      if (actx === ctx) stopAudio();
    }
  }

  /* The browser sends clips only to BALM. A disclosed SOCII processor may transcribe them.
   * words come back into the answer box for review; the person always presses Send. */
  function dropMic() {
    if (S.mic) { try { S.mic.destroy(); } catch { /* gone */ } } // releases any track, even one allowed late
    S.mic = null;
  }

  /* ------------------------------------------------------------- chrome */
  const head = () => h('div', { class: 'card-head' },
    h('h2', null, 'Private conversations'),
    h('p', { class: 'muted' }, 'Scheduled one-to-one conversations with your BALM, booked in the scheduling service.'));

  const statusLine = () => h('p', { class: 'ivc-status muted', role: 'status' }, S.statusMsg || '');

  const calendarLink = () => {
    const portal = S.status && S.status.portal;
    if (typeof portal !== 'string' || !ORIGIN_RE.test(portal)) return null;
    return h('div', { class: 'cluster' },
      h('a', {
        class: 'btn btn-quiet ivc-calendar', href: portal + '/my/calendar',
        target: '_blank', rel: 'noopener noreferrer',
      }, 'Open your scheduling calendar'),
      h('span', { class: 'muted' }, 'Booking happens in the scheduling service. A code is never sent in a link.'));
  };

  function noticeCard() {
    if (!S.notice) return null;
    return h('div', { class: 'card callout ivc-notice stack', role: 'alert' },
      h('div', { class: 'card-body stack' },
        h('h3', null, S.notice.headline),
        ...S.notice.lines.map((l) => h('p', null, l)),
        h('p', { class: 'muted' }, 'The conversation was closed. Nothing that was not approved was saved.'),
        (() => {
          const home = h('button', { class: 'btn btn-quiet ivc-home', type: 'button' }, 'Back to appointments');
          home.addEventListener('click', () => { S.notice = null; loadStatus(); });
          return h('div', { class: 'cluster' }, home);
        })()));
  }

  /* ---------------------------------------------------------------- home */
  function renderHome(note) {
    if (note === undefined) { note = S.homeNote; S.homeNote = ''; }
    el.clear(root);
    root.appendChild(head());
    const nc = noticeCard();
    if (nc) { root.appendChild(nc); return; }
    const body = h('div', { class: 'card-body stack' });
    if (S.failed) {
      // own banner class, never kit .degraded: the Interview page owns that signal
      body.appendChild(h('div', { class: 'callout ivc-degraded', role: 'alert' },
        h('p', null, 'Your conversation status could not be loaded.')));
      const retry = h('button', { class: 'btn btn-quiet ivc-retry', type: 'button' }, 'Try again');
      retry.addEventListener('click', () => { if (!S.busy) { S.busy = true; loadStatus().finally(() => { S.busy = false; }); } });
      body.appendChild(retry);
    } else if (!S.status || !S.status.enabled) {
      body.appendChild(h('p', null, 'Scheduled private conversations are not turned on for this BALM yet. Nothing here is active.'));
    } else if (!S.status.linked) {
      renderPairing(body);
    } else {
      renderLinked(body, note);
    }
    root.appendChild(h('div', { class: 'card' }, h('div', { class: 'card-body stack' },
      statusLine(), h('p', { class: 'muted ivc-disclaimer' }, NOT_CLINICAL))));
    root.appendChild(h('div', { class: 'card' }, body));
  }

  /* ------------------------------------------------------------- pairing */
  function renderPairing(body) {
    body.appendChild(h('p', null, 'BALM is not linked with the scheduling service yet.'));
    body.appendChild(h('ol', { class: 'ivc-guide' },
      h('li', null, 'Start pairing here and a random starter code appears on this screen only.'),
      h('li', null, 'While signed in to both apps, type that starter into the private booking page in the scheduling service.'),
      h('li', null, 'The scheduling service gives you a one-use return code. Type it back here with your BALM password and confirm.'),
      h('li', null, 'Codes are carried by hand and never travel in links or URLs.')));
    if (!S.starter) {
      const go = h('button', { class: 'btn btn-primary ivc-pair-start', type: 'button' }, 'Start pairing');
      go.addEventListener('click', async () => {
        if (S.busy) return;
        S.busy = true; S.pairing = true; render();
        try {
          const d = await step({ op: 'pair_start' });
          if (!S.alive) return;
          S.starter = d && typeof d.starter === 'string' && HEX64_RE.test(d.starter) ? d.starter : null;
          if (!S.starter) S.statusMsg = 'The starter code could not be prepared. Please try again.';
        } catch (err) {
          if (!S.alive) return;
          S.statusMsg = (err && err.message) || 'The starter code could not be prepared.';
        } finally {
          S.busy = false; S.pairing = false;
          if (S.alive) render();
        }
      });
      body.appendChild(go);
    } else {
      body.appendChild(h('div', { class: 'ivc-starter-box stack' },
        h('p', { class: 'muted' }, 'Type this starter into the private booking page in the scheduling service:'),
        h('code', { class: 'ivc-starter' }, S.starter)));
      const code = h('input', {
        class: 'input ivc-code', type: 'text', inputmode: 'text', spellcheck: 'false',
        autocomplete: 'off', placeholder: 'Return code from the scheduling service', 'aria-label': 'Return code from the scheduling service',
      });
      const pw = h('input', {
        class: 'input ivc-pw', type: 'password', autocomplete: 'off',
        placeholder: 'Your BALM password', 'aria-label': 'Your BALM password to confirm',
      });
      const confirm = h('input', { class: 'ivc-confirm', type: 'checkbox' });
      const errEl = h('p', { class: 'ivc-pair-error', role: 'alert', hidden: '' });
      const go = h('button', { class: 'btn btn-primary ivc-pair-go', type: 'submit' }, 'Pair and confirm');
      const form = h('form', { class: 'stack ivc-pair-form' },
        h('label', { class: 'field' }, h('span', null, 'Return code'), code),
        h('label', { class: 'field' }, h('span', null, 'Confirm it is you'), pw),
        h('label', { class: 'ivc-checkline' }, confirm,
          h('span', null, 'I checked both codes and I confirm I want to link BALM with my scheduling service account.')),
        errEl, go);
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        if (S.busy) return;
        const typed = String(code.value || '').trim();
        const password = String(pw.value || '');
        // the password is read once and dropped from the DOM synchronously
        pw.value = '';
        if (!confirm.checked) {
          errEl.textContent = 'Tick the confirm box before pairing.';
          errEl.removeAttribute('hidden');
          return;
        }
        if (!HEX64_RE.test(typed)) {
          errEl.textContent = 'That does not look like a return code from the scheduling service. Type it exactly as the service showed it.';
          errEl.removeAttribute('hidden');
          return;
        }
        errEl.setAttribute('hidden', '');
        S.busy = true; go.disabled = true;
        try {
          const d = await step({ op: 'pair_finish', code: typed, password, confirm: true });
          if (!S.alive) return;
          S.starter = null;
          S.status = Object.assign({}, S.status, { linked: true }, d && d.slots ? { slots: d.slots } : {});
          S.statusMsg = 'Linked with the scheduling service.';
          render();
        } catch (err) {
          if (!S.alive) return;
          // keep what was typed so it can be fixed; the password stays cleared
          errEl.textContent = (err && err.message) || 'Pairing failed. Please try again.';
          errEl.removeAttribute('hidden');
        } finally {
          S.busy = false;
          if (S.alive) go.disabled = false;
        }
      });
      body.appendChild(form);
    }
  }

  /* ------------------------------------------------------------ linked */
  function renderLinked(body, note) {
    if (note) body.appendChild(h('p', { class: 'ivc-note' }, note));
    body.appendChild(h('p', null, 'Linked with the scheduling service.'));
    const link = calendarLink();
    if (link) body.appendChild(link);
    // status.unavailable means the scheduling calendar could NOT be reached —
    // that is not the same as having no bookings, and must not read as one
    if (S.status && S.status.unavailable === true) {
      body.appendChild(h('div', { class: 'callout ivc-degraded', role: 'alert' },
        h('p', null, 'Your scheduling calendar could not be reached right now. Your appointments may still be there — try again in a moment.')));
      const retry = h('button', { class: 'btn btn-quiet ivc-retry', type: 'button' }, 'Try again');
      retry.addEventListener('click', () => { if (!S.busy) { S.busy = true; loadStatus().finally(() => { S.busy = false; }); } });
      body.appendChild(retry);
    } else {
      const slots = S.status && Array.isArray(S.status.slots) ? S.status.slots : [];
      if (!slots.length) {
        body.appendChild(h('p', { class: 'muted' }, 'No upcoming appointments. Book one in the scheduling service.'));
      }
      const nowSec = Math.floor(Date.now() / 1000);
      for (const sl of slots) {
        const when = sayWhen(sl.start, sl.zone);
        const open = sl.open === true;
        // open=false with the window still ahead means Upcoming, not Ended;
        // joining is not offered before the window opens, and a Refresh is
        const upcoming = !open && typeof sl.end === 'number' && sl.end > nowSec;
        const row = h('div', { class: 'row ivc-slot cluster' },
          h('div', { class: 'stack' },
            h('strong', null, MODE_WORD[sl.mode] || 'Appointment'),
            h('span', { class: 'muted' },
              `${when ? when : 'Time unavailable'} · ${sl.zone || 'your time zone'}`),
            open ? null : h('span', { class: 'muted' },
              upcoming ? 'This appointment has not opened yet — come back when the time is near.'
                       : 'This appointment window has ended.')),
          ui.badge(open ? 'Open' : upcoming ? 'Upcoming' : 'Ended',
            open ? 'pass' : upcoming ? 'hold' : 'hold'));
        if (upcoming) {
          const refresh = h('button', { class: 'btn btn-quiet ivc-refresh', type: 'button' }, 'Refresh');
          refresh.addEventListener('click', () => { if (!S.busy) { S.busy = true; loadStatus().finally(() => { S.busy = false; }); } });
          row.appendChild(refresh);
        }
        const receiptBtn = h('button', { class: 'btn btn-quiet ivc-receipt', type: 'button' }, 'What BALM kept');
        receiptBtn.addEventListener('click', async () => {
          if (S.busy || typeof sl.slot !== 'string' || !HEX64_RE.test(sl.slot)) return;
          S.busy = true;
          try {
            const d = await step({ op: 'receipt', slot: sl.slot }); // slot id only: no binding, no call
            if (!S.alive) return;
            // a missing receipt (null reply or a 404) means nothing was saved
            // for this slot — that is an outcome, not an error
            if (d && typeof d === 'object' && Array.isArray(d.entries)) {
              S.receipt = { slot: sl.slot, entries: d.entries };
            } else {
              S.receipt = { slot: sl.slot, entries: [] };
            }
          } catch (err) {
            if (!S.alive) return;
            if (err && err.status === 404) {
              S.receipt = { slot: sl.slot, entries: [] };
            } else {
              S.statusMsg = (err && err.message) || 'The saved outcome could not be read.';
            }
          } finally {
            S.busy = false;
            if (S.alive) render();
          }
        });
        row.appendChild(receiptBtn);
        if (S.receipt && S.receipt.slot === sl.slot) {
          row.appendChild(h('div', { class: 'ivc-readback stack' },
            h('strong', null, 'What BALM kept from this appointment:'),
            ...(S.receipt.entries.length
              ? S.receipt.entries.map((e) => h('p', null, `${e.label || 'Item'}: ${e.value || '—'}`))
              : [h('p', { class: 'muted' }, 'Nothing was approved for saving.')])));
        }
        body.appendChild(row);
      }
    }
    const unlink = h('button', { class: 'btn btn-danger ivc-unlink', type: 'button' }, 'Unlink from the scheduling service');
    unlink.addEventListener('click', async () => {
      if (S.busy) return;
      const okGo = await ui.confirmDialog({
        title: 'Unlink BALM from the scheduling service?',
        body: 'Unlinking stops every scheduled private conversation and revokes the link. Your booking history stays with the scheduling service.',
        confirmText: 'Unlink', danger: true,
      });
      if (!okGo || !S.alive) return;
      S.busy = true;
      try {
        await step({ op: 'unlink', confirm: true });
        if (!S.alive) return;
        S.status = Object.assign({}, S.status, { linked: false });
        S.starter = null; S.receipt = null;
        S.statusMsg = 'Unlinked from the scheduling service.';
      } catch (err) {
        if (!S.alive) return;
        S.statusMsg = (err && err.message) || 'Unlinking failed. Please try again.';
      } finally {
        S.busy = false;
        if (S.alive) render();
      }
    });
    body.appendChild(unlink);
    renderJoin(body);
  }

  /* -------------------------------------------------------------- join */
  function renderJoin(body) {
    const code = h('input', {
      class: 'input ivc-join-code', type: 'text', spellcheck: 'false', autocomplete: 'off',
      placeholder: '60-second join code from the scheduling service', 'aria-label': 'Join code from the scheduling service',
    });
    const agree = h('input', { class: 'ivc-agree', type: 'checkbox' });
    const note = h('p', { class: 'ivc-join-note muted', role: 'status' }, S.joinNote || '');
    const go = h('button', { class: 'btn btn-primary ivc-join-go', type: 'submit' }, 'Join now');
    const form = h('form', { class: 'stack ivc-join' },
      h('h3', null, 'Join a conversation that is open now'),
      h('label', { class: 'field' }, h('span', null, 'Join code'), code),
      h('label', { class: 'ivc-checkline' }, agree,
        h('span', null, 'I agree to join this AI conversation. It is not recorded, and nothing is saved without my review.')),
      note, go);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (S.busy) return;
      const typed = String(code.value || '').trim();
      if (!agree.checked) {
        note.textContent = 'Tick the agreement first — joining is always your choice.';
        return;
      }
      if (!HEX64_RE.test(typed)) {
        note.textContent = 'That does not look like a join code from the scheduling service. Ask the service for a fresh one.';
        return;
      }
      note.textContent = '';
      S.busy = true; go.disabled = true;
      try {
        const d = await step({ op: 'join', code: typed, agree: true });
        if (!S.alive) return;
        if (takeNotice(d)) { render(); return; }
        // the native terminal shape: the call id must be a 64-hex string
        if (!d || typeof d.call !== 'string' || !HEX64_RE.test(d.call)) {
          throw new Error('The call could not be opened.');
        }
        S.call = d.call; S.callStopped = false; S.view = d;
        S.draft = ''; S.voiceOn = false; S.statusMsg = ''; S.reviewCtl = []; S.ticket = null;
        render();
      } catch (err) {
        if (!S.alive) return;
        note.textContent = (err && err.message) || 'Joining failed. The code may have expired — ask the service for a fresh one.';
      } finally {
        S.busy = false;
        if (S.alive) go.disabled = false;
      }
    });
    body.appendChild(form);
  }

  /* -------------------------------------------------------------- call */
  function callChrome(v) {
    const kids = [statusLine()];
    if (v && v.deadline) {
      const f = ui.fmtDate(new Date(v.deadline * 1000).toISOString());
      kids.push(h('p', { class: 'muted ivc-expiry' }, `This private call ends at ${f}. Anything you have not approved is discarded.`));
    }
    kids.push(h('p', { class: 'muted ivc-disclaimer' }, NOT_CLINICAL));
    const stop = h('button', { class: 'btn btn-quiet ivc-stop', type: 'button' }, 'Stop and leave this conversation');
    stop.addEventListener('click', () => {
      const c = S.call;
      // the token bump drops any voice chain, playback or late reply still in
      // flight from this call: nothing late reaches the stopped view
      S.busy = false;
      S.voiceToken += 1;
      if (c && !S.callStopped) { S.callStopped = true; stepFire({ op: 'stop', call: c }); }
      S.call = null; S.view = null; S.draft = ''; S.voiceOn = false; S.reviewCtl = []; S.ticket = null; S.receipt = null;
      S.statusMsg = '';
      dropMic();
      stopAudio();
      // Remove private words immediately, even if the calendar is slow.
      el.clear(root);
      root.appendChild(h('p', { role: 'status' }, 'You left the conversation. Refreshing appointments…'));
      S.homeNote = 'You left the conversation. Nothing that was not approved was saved.';
      loadStatus();
    });
    kids.push(h('div', { class: 'cluster' }, stop));
    return kids;
  }

  /* ---------------------------------------------------------------- talk */
  function renderTalk(body, v) {
    body.appendChild(h('h3', null, v.prompt || 'Your turn'));
    // only the server-approved prior is shown; nothing is invented client-side
    if (v.prior) body.appendChild(h('p', { class: 'muted' }, `Last time: ${v.prior}`));
    const box = h('textarea', {
      class: 'textarea ivc-answer', rows: '4', maxlength: '400',
      placeholder: 'Type your answer in your own words.', 'aria-label': 'Your answer',
    });
    box.value = S.draft || '';
    box.addEventListener('input', () => { S.draft = box.value || ''; });
    const send = h('button', { class: 'btn btn-primary ivc-send', type: 'submit' }, 'Send answer');
    const formNote = h('p', { class: 'ivc-formnote muted', role: 'status' }, '');
    const voiceNote = h('p', { class: 'muted ivc-voice-note', role: 'status' }, '');
    const micSlot = h('div', { class: 'ivc-mic' });
    const voice = h('button', { class: 'btn btn-quiet ivc-voice', type: 'button' }, 'Use voice for this answer');
    const speechOnSociiHost = v.speech_scope === 'socii-v1';
    const voiceAllowed = speechOnSociiHost || !Object.hasOwn(v, 'speech_scope');
    const disclosure = speechOnSociiHost ? h('p', { class:'muted ivc-voice-privacy', id:'ivc-speech-notice' },
      'Voice is optional. BALM sends each recording to the voice host, a separate server on the protected SOCII network. The voice host returns the words and keeps no copy. You can type instead.') : null;
    if (speechOnSociiHost) voice.setAttribute('aria-describedby','ivc-speech-notice');
    const int = h('button', { class: 'btn btn-quiet ivc-interrupt', type: 'button', hidden: '' }, 'Interrupt listening');

    voice.addEventListener('click', async () => {
      if (S.busy || S.voiceOn || !voiceAllowed) return;
      const mine = ++S.voiceToken;
      const audio = prepareAudio();
      const call = S.call;
      S.busy = true;
      voice.setAttribute('aria-disabled', 'true');
      try {
        // 1) per-turn gate: {op:'voice',call,allow,rev} -> {enabled}
        const gate = await step({ op: 'voice', call: S.call, allow: true, rev: v.rev,
          ...(speechOnSociiHost ? { speech_scope: 'socii-v1' } : {}) });
        if (!S.alive || mine !== S.voiceToken) return;
        if (!gate || gate.enabled !== true) {
          voiceNote.textContent = 'Voice is not available right now. You can still type.';
          return;
        }
        // 2) the question spoken to the person: {op:'speak',call,rev} -> WAV bytes
        const said = await step({ op: 'speak', call: S.call, rev: v.rev });
        if (!S.alive || mine !== S.voiceToken) return;
        if (!said || said.outcome !== 'ok' || said.mime !== 'audio/wav' || !said.audio_b64) {
          try { await step({ op: 'voice', call: S.call, allow: false, rev: v.rev }); } catch { /* off anyway */ }
          if (!S.alive || mine !== S.voiceToken) return;
          voiceNote.textContent = 'Local speech unavailable. Type instead.';
          return;
        }
        int.removeAttribute('hidden');
        const played = await playWavB64(said.audio_b64, audio);
        if (!S.alive || mine !== S.voiceToken) return;
        // 3) the page's own microphone: one clip at a time, never kept, never sent
        dropMic();
        S.mic = createMic({
          api: makeHearApi(async (p, o) => {
            const heard = await callApi(p, o);
            if (!S.alive || mine !== S.voiceToken || S.call !== call || S.view !== v) return null;
            if (takeNotice(heard)) { render(); return null; }
            return heard;
          }, call, v.rev),
          h, env: S.env, input: box, interviewSpeech: v.speech_scope,
          retention: { allowed: false }, limits: { max_audio_s: 20 },
          onInsert: () => { S.draft = box.value || ''; },
        });
        micSlot.replaceChildren(S.mic.node);
        micSlot.__ivcMic = S.mic; // seam the page's own tests drive
        S.voiceOn = true;
        int.removeAttribute('hidden');
        voiceNote.textContent = played
          ? 'Press the mic and speak. Your words appear as a draft. Review them, then press Send answer.'
          : 'Playback is not available on this device, but you can still speak your answer. Review the words, then press Send answer.';
      } catch (err) {
        if (S.alive && mine === S.voiceToken) {
          voiceNote.textContent = (err && err.message) || 'Voice could not start. You can still type.';
        }
      } finally {
        if (audio && actx === audio.ctx) stopAudio();
        if (mine === S.voiceToken || !S.call) S.busy = false;
        if (S.alive && mine === S.voiceToken) voice.removeAttribute('aria-disabled');
      }
    });

    int.addEventListener('click', async () => {
      if (S.busy && S.voiceOn) return;
      const mine = ++S.voiceToken;
      S.busy = true;
      dropMic(); // stops live and late-allowed microphone tracks
      stopAudio();
      S.voiceOn = false;
      try {
        await step({ op: 'voice', call: S.call, allow: false, rev: v.rev });
      } catch { /* the listening stops either way */ }
      if (!S.alive || mine !== S.voiceToken) return;
      S.busy = false;
      S.statusMsg = 'Voice off. You can still type.';
      render();
    });

    const form = h('form', { class: 'stack' }, box, formNote,
      h('p', { class: 'muted' }, 'Press Send answer when you are happy with the words.'),
      disclosure, h('div', { class: 'cluster' }, send, voiceAllowed ? voice : null, voiceAllowed ? int : null),
      voiceNote, micSlot);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (S.busy) return;
      const words = String(box.value || '').trim();
      if (!words) { formNote.textContent = 'Type an answer first.'; return; }
      formNote.textContent = '';
      const call = S.call; // pin the call this answer belongs to
      S.busy = true;
      try {
        const d = await step({ op: 'turn', call, rev: v.rev, words });
        // a late reply from a stopped or replaced call never reaches the view
        if (!S.alive || S.callStopped || S.call !== call) return;
        if (takeNotice(d)) { render(); return; }
        S.view = d; S.draft = ''; S.voiceOn = false; S.statusMsg = ''; S.reviewCtl = []; S.ticket = null;
        dropMic();
      } catch (err) {
        if (!S.alive || S.callStopped || S.call !== call) return;
        // a dead room (closed/expired/permission change) must never be told to
        // retry — there is nothing to retry into; leave and check the receipt
        const deadRoom = err && ['closed', 'expired', 'permission_changed', 'changed'].includes(err.code);
        S.statusMsg = deadRoom
          ? ((err && err.message) || 'This conversation has ended. You can leave — nothing more here will be saved.')
          : ((err && err.message) || 'That could not be sent. Your words are kept — try again.');
      } finally {
        if (S.call === call || !S.call) S.busy = false;
        // only redraw while this answer's call is still the open one: a late
        // reply after Stop must not wipe the "you left" note
        if (S.alive && S.call === call) render();
      }
    });
    body.appendChild(form);
  }

  function renderWaiting(body, v) {
    body.appendChild(h('h3', null, v.prompt || 'One moment please'));
    body.appendChild(h('p', { class: 'muted' }, 'You can stop at any time. Nothing is saved while you wait.'));
  }

  /* -------------------------------------------------------------- review */
  function renderReview(body, v) {
    body.appendChild(h('h3', null, v.prompt || 'Here is what I understood.'));
    const items = Array.isArray(v.items) ? v.items : [];
    S.reviewCtl = [];
    // Only the mounted, unchanged preview may retry the original ticket.
    S.ticket = null;
    const reviewCall = S.call;
    const currentReview = () => S.alive && !S.callStopped && S.call === reviewCall && S.view === v;
    if (!items.length) body.appendChild(h('p', { class: 'muted' }, 'Nothing was proposed. You can leave whenever you like.'));
    const diff = h('div', { class: 'ivc-diff stack', role: 'status', 'aria-live': 'polite' });
    const reviewNote = h('p', { class: 'ivc-formnote muted', role: 'status' }, '');
    const applyRow = h('div', { class: 'cluster ivc-applyrow', hidden: '' });
    let generation = 0;
    const confirm = h('input', { class: 'ivc-confirm', type: 'checkbox' });
    confirm.disabled = !S.ticket;
    /* Any decision change after a preview makes the ticket stale: nothing half-reviewed is ever saved. */
    const invalidate = () => {
      generation += 1;
      confirm.checked = false;
      confirm.disabled = true;
      if (S.ticket) { stepFire({ op: 'unpreview', call: S.call, ticket: S.ticket }); S.ticket = null; }
      diff.replaceChildren();
      applyRow.setAttribute('hidden', '');
    };
    for (const it of items) {
      const sel = h('select', { class: 'select ivc-decision', 'aria-label': `Decision for ${it.kind || 'item'}` },
        h('option', { value: '' }, 'Choose what happens…'),
        h('option', { value: 'defer' }, 'Decide later'),
        h('option', { value: 'keep' }, 'Keep'),
        h('option', { value: 'edit' }, 'Correct'),
        h('option', { value: 'reject' }, 'Leave out'));
      const fix = h('input', {
        class: 'input ivc-fix', type: 'text', maxlength: '400', autocomplete: 'off', spellcheck: 'false',
        value: String(it.value ?? ''), 'aria-label': `Corrected words for ${it.kind || 'item'}`,
      });
      fix.disabled = true;
      sel.addEventListener('change', () => { fix.disabled = sel.value !== 'edit'; invalidate(); });
      fix.addEventListener('input', invalidate);
      S.reviewCtl.push({ item: it, sel, fix });
      body.appendChild(h('fieldset', { class: 'ivc-item stack' },
        h('legend', null, it.kind || 'Item'),
        h('p', null, `You said: ${it.source || '—'}`),
        h('div', { class: 'cluster' }, sel, fix)));
    }
    const buildChoices = () => {
      const choices = {};
      let usable = false;
      for (const { item, sel, fix } of S.reviewCtl) {
        const dec = String(sel.value || '');
        if (!dec) continue; // nothing preselected: an untouched item is never sent
        choices[item.id] = [dec, dec === 'edit' ? String(fix.value || '').trim() : ''];
        if (dec === 'keep' || dec === 'edit') usable = true;
      }
      return { choices, usable };
    };
    const previewBtn = h('button', { class: 'btn btn-primary ivc-preview', type: 'button' }, 'Preview changes');
    previewBtn.addEventListener('click', async () => {
      if (!currentReview() || S.busy || previewBtn.disabled) return;
      const { choices, usable } = buildChoices();
      if (!usable) {
        reviewNote.textContent = 'Choose Keep or Correct on at least one item, or leave without saving.';
        return;
      }
      reviewNote.textContent = '';
      invalidate();
      const current = generation, call = S.call;
      S.busy = true; previewBtn.disabled = true;
      try {
        const d = await step({ op: 'preview', call, choices });
        if (!S.alive || S.call !== call || S.view !== v) return;
        if (!d || typeof d.ticket !== 'string' || !d.ticket) throw new Error('The preview could not be prepared.');
        if (current !== generation) {
          stepFire({ op: 'unpreview', call, ticket: d.ticket });
          reviewNote.textContent = 'Your choices changed. Preview them again before saving.';
          return;
        }
        S.ticket = d.ticket;
        confirm.checked = false;
        confirm.disabled = false;
        diff.replaceChildren();
        diff.appendChild(h('strong', null, 'Only these changes will be saved'));
        for (const k of (Array.isArray(d.keep) ? d.keep : [])) {
          diff.appendChild(h('p', null, `${k.kind || 'Item'}: ${k.value ?? '—'}`));
        }
        const before = d.before || {};
        const after = d.after || {};
        for (const key of Object.keys(after)) {
          if (String(before[key]) !== String(after[key])) {
            diff.appendChild(h('p', null, `${key}: ${fmtSetting(before[key])} → ${fmtSetting(after[key])}`));
          }
        }
        applyRow.removeAttribute('hidden');
      } catch (err) {
        if (!currentReview()) return;
        S.ticket = null;
        reviewNote.textContent = (err && err.message) || 'The preview could not be prepared. Nothing was saved.';
      } finally {
        if (currentReview()) { S.busy = false; previewBtn.disabled = false; }
      }
    });
    const apply = h('button', { class: 'btn btn-primary ivc-apply', type: 'submit' }, 'Apply selected changes');
    applyRow.appendChild(apply);

    const form = h('form', { class: 'stack ivc-review-form' },
      previewBtn, diff,
      h('label', { class: 'ivc-checkline' }, confirm,
        h('span', null, 'I have read the preview above and I confirm these are my own words to keep.')),
      reviewNote, applyRow);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (S.busy) return;
      if (!confirm.checked) {
        reviewNote.textContent = 'Tick the confirm box first — saving is always a deliberate act.';
        return;
      }
      if (!S.ticket) {
        reviewNote.textContent = 'Preview the changes first — you approve exactly what the preview showed.';
        return;
      }
      if (!currentReview() || apply.disabled || confirm.disabled) return;
      S.busy = true; apply.disabled = true; confirm.disabled = true;
      previewBtn.disabled = true;
      for (const { sel, fix } of S.reviewCtl) { sel.disabled = true; fix.disabled = true; }
      const call = S.call; // pin the call this save belongs to
      const ticket = S.ticket;
      let res = null;
      let applyErr = null;
      try {
        res = await step({ op: 'apply', call, ticket, confirm: true });
      } catch (err) {
        applyErr = err;
      }
      if (!currentReview()) return;
      if (!applyErr && takeNotice(res)) { S.busy = false; render(); return; }
      // A save is only confirmed by a well-formed 'applied' reply. A lost ack
      // (the reply went missing) or a malformed reply is UNACKNOWLEDGED: the
      // server may already have committed, so preserve the exact preview and
      // the SAME ticket, freeze edits/re-preview, and keep Apply offered for an
      // explicit retry — never a false Saved.
      const confirmed = !applyErr && res && typeof res === 'object' && !Array.isArray(res)
        && res.phase === 'applied' && typeof res.settings_changed === 'boolean';
      if (!confirmed) {
        confirm.checked = false;
        const terminal = [400, 401, 403, 404, 409, 410, 422].includes(applyErr?.status)
          || ['closed', 'expired', 'stale', 'changed', 'already_applied', 'permission_changed', 'calendar_unavailable'].includes(applyErr?.code);
        if (terminal || S.ticket !== ticket) {
          S.ticket = null;
          applyRow.setAttribute('hidden', '');
          reviewNote.textContent = 'This preview is no longer available. Leave the conversation and open “What BALM kept” on the appointment to check the saved outcome.';
        } else {
          confirm.disabled = false; apply.disabled = false;
          reviewNote.textContent = 'The save was not confirmed — check the box and press Apply again to retry with the same preview, or leave the conversation and open “What BALM kept” on the appointment to see what was saved.';
        }
        S.busy = false; return;
      }
      S.ticket = null; S.reviewCtl = [];
      S.view = { phase: 'done', settings_changed: !!(res && res.settings_changed) };
      S.statusMsg = '';
      // the readback is a SEPARATE step: if it fails, the save still happened —
      // never call a failed readback a failed save
      try {
        const state = await step({ op: 'readback', call });
        if (!S.alive || S.callStopped || S.call !== call) return;
        Object.assign(S.view, state && typeof state === 'object' ? state : {});
      } catch {
        if (!S.alive || S.callStopped || S.call !== call) return;
        S.view.readback_failed = true;
        S.statusMsg = 'Saved. The read-back could not be loaded — open “What BALM kept” on the appointment to see it.';
      }
      S.busy = false; apply.disabled = false;
      render();
    });
    body.appendChild(form);
  }

  function renderDone(body, v) {
    body.appendChild(h('h3', null, v.undone ? 'Settings restored.' : 'Saved.'));
    const lines = Array.isArray(v.report) ? v.report : [];
    body.appendChild(h('div', { class: 'ivc-readback stack' },
      h('strong', null, v.readback_failed
        ? (v.undone ? 'Settings restored — the read-back could not be loaded:' : 'Saved — the read-back could not be loaded:')
        : 'What BALM kept (read back from your account):'),
      ...(lines.length
        ? lines.map((e) => h('p', null, `${e.kind || e.label || 'Item'}: ${e.value ?? '—'}`))
        : [v.readback_failed
            ? h('p', { class: 'muted' }, 'Open “What BALM kept” on the appointment to see the saved outcome.')
            : h('p', { class: 'muted' }, 'Nothing new was approved — only what you kept above.')])));
    if (Array.isArray(v.cards) || v.tone) {
      body.appendChild(h('p', { class: 'muted' },
        `Cards: ${(v.cards || []).map((c) => c).join(' → ') || '—'} · Language: ${v.tone || '—'}`));
    }
    const kids = [];
    if (v.settings_changed && !v.undone) {
      const undo = h('button', { class: 'btn btn-quiet ivc-undo', type: 'button' }, 'Undo settings');
      undo.addEventListener('click', async () => {
        if (S.busy || !S.call || S.callStopped || S.view !== v) return;
        const call = S.call;
        const current = () => S.alive && !S.callStopped && S.call === call;
        S.busy = true; undo.disabled = true;
        try {
          const ack = await step({ op: 'undo', call, confirm: true });
          if (!current()) return;
          if (ack?.phase !== 'undone') throw new Error('Restore not confirmed. Check your settings.');
          S.view = { phase: 'done', settings_changed: false, undone: true, readback_failed: true };
          S.statusMsg = '';
          try {
            const state = await step({ op: 'readback', call });
            if (!current()) return;
            if (Array.isArray(state?.cards) && Array.isArray(state?.report)) {
              Object.assign(S.view, { cards: state.cards, report: state.report, tone: state.tone, readback_failed: false });
            }
          } catch { /* Undo succeeded. Never display the superseded settings. */ }
        } catch (err) {
          if (current()) S.statusMsg = err?.message || 'Restore not confirmed. Check your settings.';
        } finally {
          if (current()) { S.busy = false; render(); }
        }
      });
      kids.push(undo);
    }
    const home = h('button', { class: 'btn btn-quiet ivc-home', type: 'button' }, 'Back to appointments');
    home.addEventListener('click', () => {
      // leaving from Done stops the call explicitly — the server keeps the
      // room alive until it is told to stop, so do not lean on cleanup
      const c = S.call;
      S.busy = false;
      S.voiceToken += 1;
      if (c && !S.callStopped) { S.callStopped = true; stepFire({ op: 'stop', call: c }); }
      S.call = null; S.view = null; S.draft = ''; S.voiceOn = false; S.reviewCtl = []; S.ticket = null;
      S.statusMsg = '';
      dropMic();
      stopAudio();
      loadStatus();
    });
    kids.push(home);
    body.appendChild(h('div', { class: 'cluster' }, ...kids));
  }

  function renderEnded(body, v) {
    body.appendChild(h('h3', null, 'This appointment window has ended.'));
    body.appendChild(h('p', { class: 'muted' }, 'Nothing you had not approved was kept.'));
    const home = h('button', { class: 'btn btn-quiet ivc-home', type: 'button' }, 'Back to appointments');
    home.addEventListener('click', () => { S.call = null; S.view = null; loadStatus(); });
    body.appendChild(h('div', { class: 'cluster' }, home));
  }

  function renderCall() {
    el.clear(root);
    root.appendChild(head());
    const nc = noticeCard();
    if (nc) { root.appendChild(nc); return; }
    const v = S.view || {};
    const body = h('div', { class: 'card-body stack' });
    const phase = v.phase || 'talk';
    if (phase === 'waiting') renderWaiting(body, v);
    else if (phase === 'review') renderReview(body, v);
    else if (phase === 'done') renderDone(body, v);
    else if (phase === 'ended' || phase === 'closed') renderEnded(body, v);
    else renderTalk(body, v); // 'talk' (and the server's 'question' alias)
    for (const k of callChrome(v)) body.appendChild(k);
    root.appendChild(h('div', { class: 'card ivc-call' }, body));
    if (phase === 'done') {
      // A long review collapses on save. Move the member to the result, not
      // to the unrelated Interview form at the old scroll offset.
      const saved = body.querySelector('.ivc-readback');
      saved.setAttribute('tabindex', '-1');
      saved.setAttribute('role', 'status');
      saved.focus({ preventScroll: true });
      saved.scrollIntoView?.({ block: 'center', behavior: 'instant' });
    }
  }

  function render() {
    if (!S.alive) return;
    if (S.notice) { renderHome(); return; }
    if (S.call) renderCall();
    else renderHome();
  }

  if (outerSignal?.aborted) { outerTeardown(); return () => {}; }
  outerSignal?.addEventListener?.('abort', outerTeardown, { once: true });
  render(); // skeleton while the first GET is in flight
  await loadStatus();

  /* Synchronous cleanup: stops an open call exactly once and releases everything. */
  return function cleanup() {
    if (!S.alive) return;
    S.alive = false;
    S.voiceToken += 1;
    if (S.call && !S.callStopped) { S.callStopped = true; stepFire({ op: 'stop', call: S.call }); }
    dropMic();
    stopAudio();
    S.call = null; S.view = null; S.draft = ''; S.starter = null; S.reviewCtl = []; S.ticket = null; S.receipt = null;
    if (S.controller) { try { S.controller.abort(); } catch { /* gone */ } S.controller = null; }
    try { el.clear(target); } catch { /* gone */ }
  };
}

export default { mount: mountConversations };
