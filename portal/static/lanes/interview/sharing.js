/* BALM Interview — the Sharing tab (review finding M1: a allow, not a switch).
 *
 * The person's side: share ONE interview with ONE named clinician for a
 * stated time, see who it is shared with, stop at any time, and see every
 * look (who, what, when). The clinician's side: their own sharing code and
 * the interviews shared with them right now.
 *
 * Kit-only classes (E10); page.css arranges under .lane-interview. All text
 * through h() (text nodes only). No interview id is ever printed. */
import { h, el, ui } from '../../kit/balm.js';
import {
  CODE_HELP, MY_CODE_HELP, SHARE_ACTS, SHARE_CONSENT_OFF, SHARE_INTRO, allowsText, dayChoices,
  allowIsCurrent, allowStatus, lookText, normalizeShareCode, personName, shareErrorText, sharingNoticeText,
} from './model.js';

function freshForm(sessionId) {
  return { sessionId: sessionId || '', code: '', person: null, error: '', busy: false };
}

/* ------------------------------------------------------------------ data */
/* Fills state.sharing (the person's own sharing), and for an account that can
 * be named, state.inbox (shared with it) and state.myCode. Never throws. */
export async function loadSharing(state, call) {
  try {
    state.sharing = await call('/api/interview/sharing');
    state.sharingFailed = false;
  } catch {
    state.sharing = null;
    state.sharingFailed = true;
  }
  state.inbox = [];
  if (state.sharing && state.sharing.can_receive) {
    try {
      const [box, code] = await Promise.all([
        call('/api/interview/shared'), call('/api/interview/sharing/code')]);
      state.inbox = Array.isArray(box && box.shared) ? box.shared : [];
      state.myCode = (code && code.code) || null;
    } catch { state.inbox = []; }
  }
}

/* --------------------------------------------------- the one-time notice */
export function renderNotice(box, state, hooks) {
  el.clear(box);
  const notice = state.sharing && state.sharing.notice;
  if (!notice) return;
  const ok = h('button', { class: 'btn btn-quiet iv-notice-ok', type: 'button' }, 'OK, I have read this');
  const open = h('button', { class: 'btn btn-quiet iv-notice-open', type: 'button' }, 'Open Sharing');
  ok.addEventListener('click', async () => {
    try {
      await hooks.call('/api/interview/sharing/notice/seen', { method: 'POST', body: {} });
      state.sharing.notice = null;
    } catch { /* still shown; they can press again */ }
    renderNotice(box, state, hooks);
  });
  open.addEventListener('click', () => hooks.setTab('share'));
  box.appendChild(h('div', { class: 'callout honest iv-share-notice stack', role: 'note' },
    h('p', null, sharingNoticeText(notice)),
    h('div', { class: 'cluster' }, open, ok)));
}

/* ------------------------------------------------------------- the panel */
export function renderSharing(panel, state, hooks) {
  el.clear(panel);
  if (!state.shareForm) state.shareForm = freshForm();
  const redraw = () => renderSharing(panel, state, hooks);
  const reload = async () => {
    await loadSharing(state, hooks.call);
    hooks.changed();
    redraw();
  };

  panel.appendChild(h('p', { class: 'muted iv-share-intro' }, SHARE_INTRO));
  const said = h('div', { class: 'iv-share-said', role: 'status' });
  if (state.shareSaid) said.appendChild(h('p', { class: 'iv-ok' }, state.shareSaid));
  panel.appendChild(said);

  const sh = state.sharing;
  if (!sh) {
    panel.appendChild(ui.degraded('Your sharing could not be loaded just now. Nothing has changed: '
      + 'what you shared is still shared, and what you stopped is still stopped. Reload the page to try again.'));
    return;
  }
  if (!sh.consent) {
    panel.appendChild(h('div', { class: 'callout honest iv-share-off stack', role: 'note' },
      h('p', null, SHARE_CONSENT_OFF),
      h('div', { class: 'cluster' },
        h('a', { class: 'btn btn-quiet', href: '/app/account' }, 'Open Account'))));
  }

  // "now" = everything the person can still stop (in force, or on hold)
  const live = sh.allows.filter((g) => allowIsCurrent(g));
  const ended = sh.allows.filter((g) => !allowIsCurrent(g));
  // a clinician comes here mostly for what was shared WITH them: that leads
  if (sh.can_receive) panel.appendChild(inboxCard(state, hooks, redraw));
  panel.appendChild(shareCard(state, hooks, redraw, reload));
  panel.appendChild(liveCard(live, state, hooks, reload));
  panel.appendChild(looksCard(sh.looks));
  if (ended.length) panel.appendChild(endedBlock(ended));
}

/* -------------------------------------------------- share an interview */
function shareCard(state, hooks, redraw, reload) {
  const form = state.shareForm;
  const sh = state.sharing;
  const body = h('div', { class: 'card-body stack' });
  const card = h('form', { class: 'card iv-share-form', 'aria-label': 'Share an interview' },
    h('div', { class: 'card-head' }, h('h2', null, 'Share an interview')), body);
  if (!state.sessions.length) {
    body.appendChild(ui.emptyState('No interviews to share yet',
      'When you have answered an interview, you can share it with a clinician here.'));
    return card;
  }
  if (!state.sessions.some((s) => s.id === form.sessionId)) form.sessionId = state.sessions[0].id;

  const pick = h('select', { class: 'select iv-share-session', id: 'iv-share-session' },
    ...state.sessions.map((s) => {
      const o = h('option', { value: s.id }, `${s.topic} · ${ui.fmtDate(s.updated)}`);
      if (s.id === form.sessionId) o.setAttribute('selected', '');
      return o;
    }));
  pick.value = form.sessionId;
  pick.addEventListener('change', () => { form.sessionId = pick.value; });
  body.appendChild(h('label', { class: 'field', for: 'iv-share-session' },
    h('span', null, 'Which interview?'), pick));

  const fail = (text) => { form.error = text; form.busy = false; redraw(); };

  if (!form.person) {
    // step 1: the code names the person; the name comes back to be checked
    const code = h('input', {
      class: 'input iv-share-code', id: 'iv-share-code', type: 'text', autocomplete: 'off',
      autocapitalize: 'characters', spellcheck: 'false', maxlength: '20', placeholder: 'ABCD-EFGH-JKMN',
    });
    code.value = form.code;
    code.addEventListener('input', () => { form.code = code.value; });
    const check = h('button', { class: 'btn btn-primary iv-share-check', type: 'submit' }, 'Check the code');
    if (form.busy || !sh.consent) check.setAttribute('disabled', '');
    body.appendChild(h('label', { class: 'field', for: 'iv-share-code' },
      h('span', null, 'The clinician’s sharing code'), code,
      h('small', { class: 'help' }, CODE_HELP)));
    body.appendChild(h('div', { class: 'cluster' }, check));
    card.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (form.busy) return;
      form.code = code.value;
      form.sessionId = pick.value;
      const norm = normalizeShareCode(form.code);
      if (!norm.ok) { fail(norm.error); return; }
      form.busy = true;
      form.error = '';
      state.shareSaid = '';
      try {
        const d = await hooks.call('/api/interview/sharing/lookup', { method: 'POST', body: { code: norm.value } });
        form.person = { name: (d.person && d.person.name) || 'this person', code: norm.value };
        form.busy = false;
        redraw();
      } catch (err) {
        fail(shareErrorText(err, 'The code could not be checked. Please try again.'));
      }
    });
  } else {
    // step 2: how long, what else, and the deliberate act of sharing
    const who = form.person.name;
    const days = h('select', { class: 'select iv-share-days', id: 'iv-share-days' },
      ...dayChoices(sh.limits).map((c) => {
        const o = h('option', { value: c.value }, c.label);
        if (c.selected) o.setAttribute('selected', '');
        return o;
      }));
    days.value = String((sh.limits && sh.limits.default_days) || 14);
    const boxes = SHARE_ACTS.map((a) => {
      const input = h('input', { type: 'checkbox', class: `iv-share-allow iv-allow-${a.key}`, value: a.key });
      return { key: a.key, input, row: h('label', { class: 'checkrow' }, input, h('span', null, a.label)) };
    });
    const go = h('button', { class: 'btn btn-primary iv-share-go', type: 'submit' }, `Share with ${who}`);
    const back = h('button', { class: 'btn btn-quiet iv-share-back', type: 'button' }, 'Use a different code');
    if (form.busy) go.setAttribute('disabled', '');
    back.addEventListener('click', () => { form.person = null; form.error = ''; redraw(); });
    body.appendChild(h('p', { class: 'iv-share-person', role: 'status' },
      h('span', null, 'This code belongs to '), h('strong', null, who),
      h('span', null, '. Share only if that is the person you mean.')));
    body.appendChild(h('label', { class: 'field', for: 'iv-share-days' },
      h('span', null, 'For how long?'), days,
      h('small', { class: 'help' }, 'Sharing ends by itself after this time. You can stop it sooner.')));
    body.appendChild(h('fieldset', { class: 'field iv-share-allows' },
      h('legend', null, `${who} will be able to read the interview. Also let them:`),
      h('div', { class: 'iv-share-ticks' }, ...boxes.map((b) => b.row))));
    body.appendChild(h('div', { class: 'cluster' }, go, back));
    card.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (form.busy) return;
      form.busy = true;
      form.error = '';
      const allow = {};
      for (const b of boxes) allow[b.key] = b.input.checked === true;
      try {
        const d = await hooks.call(`/api/interview/sessions/${encodeURIComponent(pick.value)}/allows`, {
          method: 'POST',
          body: { code: form.person.code, days: parseInt(days.value, 10) || undefined, allow },
        });
        state.shareSaid = `Shared with ${who} until ${ui.fmtDate(d.allow.expires)}. You can stop at any time.`;
        state.shareForm = freshForm(pick.value);
        await reload();
      } catch (err) {
        fail(shareErrorText(err, 'The interview was not shared. Please try again.'));
      }
    });
  }
  if (form.error) body.appendChild(h('p', { class: 'form-error iv-share-error', role: 'alert' }, form.error));
  return card;
}

/* -------------------------------------------------------- shared now */
function liveCard(live, state, hooks, reload) {
  const body = h('div', { class: 'card-body stack iv-allows' });
  if (!live.length) {
    body.appendChild(h('p', { class: 'muted' }, 'You are not sharing any interview right now.'));
  }
  for (const g of live) {
    const who = personName(g.person);
    const stop = h('button', { class: 'btn btn-danger iv-stop', type: 'button',
      'aria-label': `Stop sharing “${g.topic || 'this interview'}” with ${who}` }, 'Stop sharing');
    stop.addEventListener('click', async () => {
      const go = await ui.confirmDialog({
        title: `Stop sharing with ${who}?`,
        body: `${who} will not be able to open this interview any more, starting now. What they already read or saved cannot be taken back.`,
        confirmText: 'Stop sharing', danger: true,
      });
      if (!go) return;
      try {
        await hooks.call(`/api/interview/allows/${encodeURIComponent(g.id)}/revoke`, { method: 'POST', body: {} });
        state.shareSaid = `Stopped. ${who} can no longer open that interview.`;
      } catch (err) {
        state.shareSaid = '';
        state.shareForm.error = shareErrorText(err, 'Sharing could not be stopped just now. Please try again.');
      }
      await reload();
    });
    body.appendChild(h('div', { class: 'row iv-allow' },
      h('div', { class: 'stack grow' },
        h('strong', null, g.topic || 'An interview'),
        h('span', null, `With ${who}`),
        h('span', { class: 'muted' }, `${allowsText(g.allows)} · since ${ui.fmtDate(g.created)}`)),
      ui.badge(allowStatus(g, ui.fmtDate).text, allowStatus(g, ui.fmtDate).tone),
      stop));
  }
  return h('div', { class: 'card' },
    h('div', { class: 'card-head' }, h('h2', null, 'Shared now')), body);
}

/* ---------------------------------------------------- who has looked */
function looksCard(looks) {
  const body = h('div', { class: 'card-body stack' });
  if (!looks.length) {
    body.appendChild(h('p', { class: 'muted iv-looks-none' },
      'Nobody has looked at a shared interview yet. Every time someone does, it is listed here.'));
  } else {
    body.appendChild(h('div', { class: 'iv-looks-wrap' },
      h('table', { class: 'table iv-looks', 'aria-label': 'Who has looked at your interviews' },
        h('thead', null, h('tr', null,
          h('th', { scope: 'col' }, 'When'), h('th', { scope: 'col' }, 'Who'),
          h('th', { scope: 'col' }, 'What they did'), h('th', { scope: 'col' }, 'Interview'))),
        h('tbody', null, ...looks.map((look) => {
          const t = lookText(look);
          return h('tr', { class: 'iv-look' },
            h('td', null, ui.fmtDate(look.when)), h('td', null, t.who),
            h('td', null, t.what), h('td', null, look.topic || 'An interview'));
        })))));
    body.appendChild(h('p', { class: 'muted' },
      'The same list, with everything else that touched your records, is under Account → Access history.'));
  }
  return h('div', { class: 'card' },
    h('div', { class: 'card-head' }, h('h2', null, 'Who has looked')), body);
}

/* ------------------------------------------------- sharing that ended */
function endedBlock(ended) {
  return h('details', { class: 'iv-ended' },
    h('summary', null, `Sharing that has ended (${ended.length})`),
    h('div', { class: 'stack' }, ...ended.map((g) => h('div', { class: 'row iv-allow-ended' },
      h('div', { class: 'stack grow' },
        h('strong', null, g.topic || 'An interview'),
        h('span', { class: 'muted' }, `With ${personName(g.person)} · shared ${ui.fmtDate(g.created)}`)),
      h('span', { class: 'muted' }, allowStatus(g, ui.fmtDate).text)))));
}

/* -------------------------------------- the clinician: shared with you */
function inboxCard(state, hooks, redraw) {
  const body = h('div', { class: 'card-body stack' });
  const make = h('button', { class: 'btn btn-quiet iv-code-new', type: 'button' },
    state.myCode ? 'Replace the code' : 'Make a sharing code');
  make.addEventListener('click', async () => {
    if (state.myCode) {
      const go = await ui.confirmDialog({
        title: 'Replace your sharing code?',
        body: 'The old code stops working at once. Interviews already shared with you stay shared.',
        confirmText: 'Replace the code',
      });
      if (!go) return;
    }
    try {
      const d = await hooks.call('/api/interview/sharing/code', { method: 'POST', body: {} });
      state.myCode = d.code;
    } catch { state.shareSaid = 'A sharing code could not be made just now. Please try again.'; }
    redraw();
  });
  body.appendChild(h('div', { class: 'stack iv-mycode' },
    h('span', { class: 'muted' }, 'Your sharing code'),
    state.myCode ? h('strong', { class: 'mono iv-code' }, state.myCode)
      : h('span', { class: 'iv-code-none' }, 'You have no code yet.'),
    h('p', { class: 'muted' }, MY_CODE_HELP),
    h('div', { class: 'cluster' }, make)));

  if (!state.inbox.length) {
    body.appendChild(h('p', { class: 'muted iv-inbox-none' }, 'No interview is shared with you right now.'));
  }
  for (const item of state.inbox) {
    const name = (item.member && item.member.name) || 'Someone';
    const open = h('button', { class: 'btn btn-primary iv-open-shared', type: 'button',
      'aria-label': `Open the interview ${name} shared with you` }, 'Open');
    open.addEventListener('click', () => hooks.openShared(item.session_id));
    body.appendChild(h('div', { class: 'row iv-inbox-row' },
      h('div', { class: 'stack grow' },
        h('strong', null, `${name} shared an interview with you`),
        h('span', { class: 'muted' },
          `On ${ui.fmtDate(item.created)}, until ${ui.fmtDate(item.expires)} · ${allowsText(item.allows).replace('Can', 'You can')}`)),
      open));
  }
  if (state.inbox.length) {
    body.appendChild(h('p', { class: 'muted' },
      'Opening an interview is recorded, and the person who shared it can see that you opened it.'));
  }
  return h('div', { class: 'card iv-inbox' },
    h('div', { class: 'card-head' },
      h('p', { class: 'eyebrow' }, 'Clinician'), h('h2', null, 'Shared with you')), body);
}
