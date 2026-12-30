/* BALM admin console — /admin (CONTRACT §5 admin API + §8 account lane).
 * Tabs: Users · Invites · Cards offered · Audit · Anchors · Health.
 * One-time links (invite, password reset) are shown exactly once via the
 * oneTimeSecret guard imported from page.js. Pure helpers exported for tests.
 */
import { h, el, ui, icon } from '../../kit/balm.js';
import { ensureCss, oneTimeSecret, shortHash, validateInvite as validateInviteForm } from './page.js';

export const ROLES = ['member', 'clinician', 'admin'];

/* The §8 card universe the admin can offer; the server validates against
 * installed lanes and rejects kinds that are not present (shown as a toast). */
export const KNOWN_CARDS = ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account'];

/* Preserve the legacy §8 export for existing callers; the production UI must
 * expose the full installed card universe, including cards not now offered. */
export const OFFERABLE_CARDS = [...KNOWN_CARDS, 'meds', 'library', 'case', 'visit',
  'interview', 'records', 'trials', 'watch', 'proof', 'insights', 'careteam', 'advocacy', 'ask'];

/** The cards the offering sheet lists: every kind the server says it has
 * (`installed` of GET /api/admin/cards), so a card added to the server later
 * is on the sheet without this file changing. Saving the sheet switches off
 * whatever it lists unticked, so it must list them all. OFFERABLE_CARDS is the
 * fallback for a server that does not send the list. */
export function offerableCards(payload) {
  const installed = payload && Array.isArray(payload.installed)
    ? [...new Set(payload.installed.filter((kind) => typeof kind === 'string' && /^[a-z][a-z0-9-]*$/.test(kind)))]
    : [];
  return installed.length ? installed : [...OFFERABLE_CARDS];
}

export function validateInvite(form) {
  return validateInviteForm(form);
}

export function inviteStatus(invite, nowIso) {
  if (!invite) return 'unknown';
  if (invite.revoked) return 'revoked';
  if (invite.used) return 'used';
  const now = nowIso !== undefined ? Date.parse(nowIso) : Date.now();
  const exp = Date.parse(invite.expires || '');
  if (!Number.isNaN(exp) && !Number.isNaN(now) && now >= exp) return 'expired';
  return 'open';
}

export const INVITE_TONES = { open: 'pass', used: 'hold', revoked: 'fail', expired: 'hold', unknown: 'hold' };
/** What the list calls each state of an invite (the invited person reads "withdrawn" too). */
export const INVITE_WORDS = { open: 'open', used: 'used', revoked: 'withdrawn', expired: 'expired', unknown: 'unknown' };

/** Which actions exist for a user row, with the self-guards applied.
 *  Destructive actions carry `danger` + confirm copy; blocked actions are
 *  never offered for the signed-in admin themself.
 *  There is no "reset two-factor" here: an administrator cannot replace
 *  somebody's authenticator. Its owner does that with a recovery code, and
 *  when everything is lost the server's operator recovers the account.
 *  A deleted account (the scrubbed row it leaves) is offered nothing, and a
 *  disabled one no reset link: the server refuses both (ERRATA E41). */
export function userRowActions(user, selfId) {
  if (user && user.deleted) return [];
  const self = !user || user.id === selfId;
  const actions = [
    { id: 'role', label: 'Change role', danger: false, blocked: self,
      reason: 'You cannot change your own role' },
    { id: 'disable', label: 'Disable', danger: true, blocked: self,
      reason: 'You cannot disable yourself', confirmBody: 'A disabled account cannot sign in; its sessions end now.' },
    { id: 'enable', label: 'Enable', danger: false, blocked: self,
      reason: 'Not applicable to yourself' },
    { id: 'revoke-sessions', label: 'Revoke sessions', danger: false, blocked: false,
      confirmBody: 'Every signed-in device for this account is signed out immediately.' },
    { id: 'reset-link', label: 'Reset-password link', danger: false, blocked: false,
      confirmBody: 'Generates a one-time link (24 h) to set a new password. It is shown once. The link only works together with the person\'s own authenticator code or one of their recovery codes, and it is written in their access history with your name.' },
  ];
  const disabled = !!user && !!user.disabled;
  return actions.filter((a) => {
    if (a.id === 'disable') return !disabled;
    if (a.id === 'enable') return disabled;
    if (a.id === 'reset-link') return !disabled;
    return true;
  }).map((a) => ({ ...a, self }));
}

export function anchorBadges(anchor) {
  if (!anchor) return [];
  const modeTone = anchor.mode === 'mainnet' ? 'pass' : anchor.mode === 'testnet' ? 'run' : 'hold';
  const statusTone = anchor.status === 'broadcast' ? 'pass' : anchor.status === 'failed' ? 'fail' : 'hold';
  return [
    { text: anchor.mode || 'prepare', tone: modeTone },
    { text: anchor.status || 'prepared', tone: statusTone },
  ];
}

export function healthRows(health) {
  const rows = [];
  const h2 = (k, v, tone) => rows.push({ label: k, value: String(v), tone: tone || null });
  if (!health) return rows;
  h2('Database', health.db === 'ok' ? 'ok' : String(health.db), health.db === 'ok' ? 'pass' : 'fail');
  const disk = typeof health.disk_free_mb === 'number';
  h2('Disk free', disk ? `${health.disk_free_mb} MB` : 'unknown', disk && health.disk_free_mb > 1024 ? 'pass' : 'hold');
  h2('AI gate', String(health.gate), health.gate === 'ok' ? 'pass' : health.gate === 'refused' ? 'fail' : 'hold');
  h2('Literature', String(health.litsearch), health.litsearch === 'ok' ? 'pass' : health.litsearch === 'refused' ? 'fail' : 'hold');
  const t = health.transport;
  if (t) {
    // What BALM sends to other machines: encrypted, or said in words when not.
    h2('Network encryption', t.encrypted ? 'encrypted' : 'NOT encrypted', t.encrypted ? 'pass' : 'fail');
    for (const sentence of Array.isArray(t.warnings) ? t.warnings : []) h2('Warning', sentence, null);
  }
  const a = health.anchor || {};
  h2('Anchor mode', String(a.mode || 'unknown'), a.mode === 'mainnet' ? 'pass' : 'hold');
  const last = a.latest || a.last_anchor || null;
  h2('Last anchor', last ? `#${last.id || '?'} → seq ${last.to_seq || last.last_to_seq || '?'} (${last.status || '?'})` : 'none', last ? 'pass' : 'hold');
  return rows;
}

/* ------------------------------------------------------------------ page */

const TABS = [
  { id: 'users', label: 'Users' },
  { id: 'invites', label: 'Invites' },
  { id: 'cards', label: 'Cards offered' },
  { id: 'audit', label: 'Audit' },
  { id: 'anchors', label: 'Anchors' },
  { id: 'health', label: 'Health' },
  { id: 'support', label: 'Support' }, // ERRATA E40: requests from the chat helper
];

export function page(ctx) {
  ensureCss();
  const api = ctx.api;
  const root = h('div', { class: 'page lane-account lane-admin' });
  root.appendChild(h('div', { class: 'page-head' }, h('h1', null, 'Admin console')));
  if (!ctx.user || ctx.user.role !== 'admin') {
    root.appendChild(ui.emptyState('Administrators only', 'Ask an administrator for access if you believe you need it.'));
    return root;
  }
  const selfId = ctx.user.id;
  const tabBar = h('div', { class: 'tabs', role: 'tablist' });
  const body = h('div', { class: 'stack', 'data-role': 'admin-body' });

  function selectTab(id) {
    el.clear(body);
    for (const b of tabBar.querySelectorAll('button')) {
      b.setAttribute('aria-selected', b.dataset.tab === id ? 'true' : 'false');
    }
    const pane = { users: paneUsers, invites: paneInvites, cards: paneCards, audit: paneAudit, anchors: paneAnchors, health: paneHealth, support: paneSupport }[id];
    if (pane) body.appendChild(pane());
  }
  for (const t of TABS) {
    const b = h('button', { class: 'tab', type: 'button', role: 'tab', 'aria-selected': t.id === 'users' ? 'true' : 'false', 'data-tab': t.id }, t.label);
    b.addEventListener('click', () => selectTab(t.id));
    tabBar.appendChild(b);
  }
  root.append(tabBar, body);

  // The button that confirms says what it does ("Withdraw invite"), never "Do it" or "OK".
  const confirmDanger = async (title, text, does) => ui.confirmDialog({ title, body: text, confirmText: does, danger: true });

  /* ------------------------------- Users ------------------------------- */
  function paneUsers() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Users')), cardBody);
    cardBody.appendChild(inviteFormEl());
    const table = h('table', { class: 'table', 'data-role': 'users-table' });
    const head = h('tr', null, h('th', null, 'Name'), h('th', null, 'Email'), h('th', null, 'Role'), h('th', null, 'Status'), h('th', null, 'Actions'));
    table.appendChild(h('thead', null, head));
    const tbody = h('tbody');
    table.appendChild(tbody);
    cardBody.appendChild(table);
    api('/api/admin/users').then((data) => {
      for (const u of data.users || []) tbody.appendChild(userRow(u));
    }).catch((err) => cardBody.appendChild(ui.degraded(err.message || 'Users unavailable')));
    return pane;
  }

  function userRow(u) {
    const tr = h('tr', { 'data-user': u.id });
    const actions = userRowActions(u, selfId);
    const nameCell = h('td', null, u.display_name + (u.id === selfId ? ' (you)' : ''));
    const emailCell = h('td', { class: 'mono small' }, u.email);
    const roleCell = h('td');
    if (u.deleted) {
      // a deleted account keeps a scrubbed row: nothing on it can be changed
      roleCell.append(u.role);
      tr.append(nameCell, emailCell, roleCell, h('td', null, ui.badge('deleted', 'hold')), h('td'));
      return tr;
    }
    const applyRole = h('button', { class: 'btn btn-quiet small', type: 'button', hidden: '' }, 'Apply');
    const roleSel = h('select', { class: 'select small', 'aria-label': `Role for ${u.display_name}` },
      ROLES.map((r) => h('option', { value: r, selected: r === u.role ? 'selected' : null }, r)));
    roleCell.append(roleSel, applyRole);
    roleSel.addEventListener('change', () => {
      const roleAction = actions.find((a) => a.id === 'role');
      if (roleAction && roleAction.blocked) {
        ui.toast(roleAction.reason, 'fail');
        roleSel.value = u.role;
        applyRole.setAttribute('hidden', '');
        return;
      }
      if (roleSel.value !== u.role) applyRole.removeAttribute('hidden');
      else applyRole.setAttribute('hidden', '');
    });
    applyRole.addEventListener('click', async () => {
      try {
        await api(`/api/admin/users/${encodeURIComponent(u.id)}/role`, { method: 'PUT', body: { role: roleSel.value } });
        u.role = roleSel.value;
        applyRole.setAttribute('hidden', '');
        ui.toast(`Role set to ${roleSel.value}`, 'pass');
      } catch (err) { ui.toast(err.message || 'Role change failed', 'fail'); }
    });
    const statusCell = h('td', null, u.disabled ? ui.badge('disabled', 'fail') : ui.badge('active', 'pass'));
    const actCell = h('td');
    const cluster = h('div', { class: 'cluster' });
    for (const a of actions) {
      if (a.id === 'role') continue; // handled by the select
      if (a.blocked) continue;
      const btn = h('button', {
        class: a.danger ? 'btn btn-danger small' : 'btn btn-quiet small',
        type: 'button', 'data-action': a.id, 'data-user': u.id,
      }, a.label);
      btn.addEventListener('click', () => runUserAction(a, u, btn));
      cluster.appendChild(btn);
    }
    actCell.appendChild(cluster);
    tr.append(nameCell, emailCell, roleCell, statusCell, actCell);
    return tr;
  }

  function runUserAction(action, u, btn) {
    const endpoints = {
      'disable': { method: 'POST', path: `/api/admin/users/${encodeURIComponent(u.id)}/disable` },
      'enable': { method: 'POST', path: `/api/admin/users/${encodeURIComponent(u.id)}/enable` },
      'revoke-sessions': { method: 'POST', path: `/api/admin/users/${encodeURIComponent(u.id)}/revoke-sessions` },
      'reset-link': { method: 'POST', path: `/api/admin/users/${encodeURIComponent(u.id)}/reset-link` },
    };
    const ep = endpoints[action.id];
    if (!ep) return;
    const go = async () => {
      btn.setAttribute('disabled', '');
      try {
        const out = await api(ep.path, { method: ep.method, body: {} });
        // Redraw the list first. Selecting the tab clears everything under it, so
        // a one-time link drawn before the redraw was wiped before anyone saw it.
        selectTab('users');
        if (action.id === 'reset-link' && out && out.link) {
          showOneTime(`Password-reset link for ${u.display_name}`, out.link,
            'Shown once — send it to the user over a channel you trust; it expires in 24 hours. They also need their authenticator code or a recovery code to use it.');
        } else {
          ui.toast(`${action.label} — done`, 'pass');
        }
      } catch (err) {
        btn.removeAttribute('disabled');
        ui.toast(err.message || `${action.label} failed`, 'fail');
      }
    };
    if (action.danger || action.confirmBody) {
      ui.confirmDialog({
        title: `${action.label}: ${u.display_name}?`,
        body: action.confirmBody || 'Are you sure?',
        confirmText: action.label, danger: !!action.danger,
      }).then((yes) => { if (yes) go(); });
    } else go();
  }

  function inviteFormEl() {
    const box = h('details', { class: 'panel' });
    const form = h('form', { class: 'stack' });
    const email = h('input', { class: 'input', type: 'email', 'aria-label': 'Email', placeholder: 'person@example.test' });
    const role = h('select', { class: 'select', 'aria-label': 'Role' },
      ROLES.map((r) => h('option', { value: r }, r)));
    const name = h('input', { class: 'input', type: 'text', maxlength: '80', 'aria-label': 'Display name (optional)' });
    const msg = h('p', { class: 'small', role: 'alert' });
    const send = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create invite');
    const slot = h('div', { class: 'stack' });
    // <summary> must be the first child of <details> itself: inside the form
    // the browser ignored it and printed its own "Details" label
    box.appendChild(h('summary', null, h('span', { class: 'chev', 'aria-hidden': 'true' }, '›'), h('span', null, 'Invite a person')));
    form.append(
      h('label', { class: 'field' }, h('span', null, 'Email'), email),
      h('label', { class: 'field' }, h('span', null, 'Role'), role),
      h('label', { class: 'field' }, h('span', null, 'Display name (optional)'), name),
      send, msg);
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      msg.textContent = '';
      const v = validateInvite({ email: email.value, role: role.value, display_name: name.value });
      if (!v.ok) { msg.textContent = v.msg; return; }
      try {
        const out = await api('/api/admin/invites', { method: 'POST', body: { email: email.value.trim(), role: role.value, display_name: name.value.trim() || null } });
        el.clear(slot);
        showOneTimeIn(slot, `Invite link for ${out.email}`, out.link,
          'Shown once — the link works for 72 hours and accepts one sign-up.');
        form.reset();
      } catch (err) { msg.textContent = err.message || 'Invite failed'; }
    });
    box.append(form, slot);
    return box;
  }

  /* At the top of the tab, above the list, so it is seen without scrolling. */
  function showOneTime(title, value, note) {
    const secret = oneTimeSecret(value, { note });
    const panel = h('div', { class: 'panel stack', 'data-role': 'one-time-link' }, h('h3', null, title), secret.render());
    if (body.firstChild) body.insertBefore(panel, body.firstChild); else body.appendChild(panel);
  }

  function showOneTimeIn(slot, title, value, note) {
    const secret = oneTimeSecret(value, { note });
    const panel = h('div', { class: 'panel stack' }, h('h3', null, title), secret.render());
    slot.appendChild(panel);
  }

  /* ------------------------------ Invites ------------------------------ */
  function paneInvites() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Invites')), cardBody);
    const table = h('table', { class: 'table', 'data-role': 'invites-table' });
    table.appendChild(h('thead', null, h('tr', null,
      h('th', null, 'Email'), h('th', null, 'Role'), h('th', null, 'Created'), h('th', null, 'Expires'), h('th', null, 'Status'), h('th', null, ''))));
    const tbody = h('tbody');
    table.appendChild(tbody);
    cardBody.appendChild(table);
    api('/api/admin/invites').then((data) => {
      const rows = data.invites || [];
      if (rows.length === 0) cardBody.appendChild(ui.emptyState('No invites yet', 'Create one from the Users tab.'));
      for (const inv of rows) {
        const status = inviteStatus(inv);
        const tr = h('tr', null,
          h('td', { class: 'mono small' }, inv.email),
          h('td', null, inv.role),
          h('td', null, ui.fmtDate(inv.created)),
          h('td', null, ui.fmtDate(inv.expires)),
          h('td', null, ui.badge(INVITE_WORDS[status] || 'unknown', INVITE_TONES[status] || 'hold')));
        const act = h('td');
        if (status === 'open') {
          // "withdraw": the word the invited person reads when the link is refused
          const rv = h('button', { class: 'btn btn-danger small', type: 'button' }, 'Withdraw');
          rv.addEventListener('click', async () => {
            const yes = await confirmDanger('Withdraw this invite?',
              `The link for ${inv.email} stops working immediately.`, 'Withdraw invite');
            if (!yes) return;
            try {
              await api(`/api/admin/invites/${encodeURIComponent(inv.id)}`, { method: 'DELETE' });
              ui.toast('Invite withdrawn', 'pass');
              selectTab('invites');
            } catch (err) { ui.toast(err.message || 'The invite could not be withdrawn', 'fail'); }
          });
          act.appendChild(rv);
        }
        tr.appendChild(act);
        tbody.appendChild(tr);
      }
    }).catch((err) => cardBody.appendChild(ui.degraded(err.message || 'Invites unavailable')));
    return pane;
  }

  /* ------------------------------- Cards ------------------------------- */
  function paneCards() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Cards offered')), cardBody);
    cardBody.appendChild(h('p', { class: 'muted' }, 'Choose which cards this server offers on people\'s home pages. Each person can still arrange their own layout.'));
    const box = h('fieldset', { class: 'stack', 'data-role': 'cards-fieldset' });
    const save = h('button', { class: 'btn btn-primary', type: 'button' }, 'Save offering');
    cardBody.append(box, save);
    api('/api/admin/cards').then((data) => {
      const offered = new Set(data.offered || []);
      for (const kind of offerableCards(data)) {
        const id = `card-${kind}`;
        const chk = h('input', { type: 'checkbox', id, value: kind });
        if (offered.has(kind)) chk.setAttribute('checked', '');
        const row = h('label', { class: 'cluster', for: id }, chk, h('span', null, kind));
        box.appendChild(row);
      }
    }).catch((err) => cardBody.appendChild(ui.degraded(err.message || 'Cards unavailable')));
    save.addEventListener('click', async () => {
      const offered = Array.from(box.querySelectorAll('input[type="checkbox"]'))
        .filter((c) => c.checked === true)
        .map((c) => c.value);
      if (offered.length === 0) { ui.toast('Offer at least one card', 'fail'); return; }
      try {
        await api('/api/admin/cards', { method: 'PUT', body: { offered } });
        ui.toast('Card offering saved', 'pass');
      } catch (err) { ui.toast(err.message || 'Save failed', 'fail'); }
    });
    return pane;
  }

  /* ------------------------------- Audit ------------------------------- */
  function paneAudit() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Audit chain')), cardBody);
    cardBody.appendChild(h('p', { class: 'muted' }, 'Re-computes every hash link in the tamper-evident log, plus its on-disk mirror.'));
    const btn = h('button', { class: 'btn btn-primary', type: 'button' }, 'Verify chain');
    const out = h('div', { class: 'stack', 'data-role': 'audit-result' });
    cardBody.append(btn, out);
    btn.addEventListener('click', async () => {
      el.clear(out);
      out.appendChild(h('p', { class: 'muted' }, 'Verifying…'));
      try {
        const res = await api('/api/admin/audit/verify');
        el.clear(out);
        const tone = res.ok ? 'pass' : 'fail';
        out.appendChild(ui.badge(res.ok ? `Intact — ${res.checked} events` : `Broken at #${res.first_bad_seq}`, tone));
        out.appendChild(h('p', { class: 'small muted' },
          res.ok ? 'Every event re-hashed to its stored value and every link to the previous event checked out.' :
            `Event #${res.first_bad_seq} does not match its stored hash. Treat the log as tampered from that point.`));
      } catch (err) {
        el.clear(out);
        out.appendChild(ui.degraded(err.message || 'Verification failed'));
      }
    });
    return pane;
  }

  /* ------------------------------ Anchors ------------------------------ */
  function paneAnchors() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Blockchain anchors')), cardBody);
    const run = h('button', { class: 'btn btn-primary', type: 'button' }, 'Run anchor now');
    const slot = h('div', { class: 'stack', 'data-role': 'anchors-slot' });
    cardBody.append(h('p', { class: 'muted' }, 'Each run folds new audit events into a Merkle tree and records its root (broadcast to BSV when the mode says so).'), run, slot);
    function load() {
      el.clear(slot);
      api('/api/anchor/anchors?limit=50').then((data) => {
        const rows = (data && (data.anchors || data)) || [];
        if (!Array.isArray(rows) || rows.length === 0) {
          slot.appendChild(ui.emptyState('No anchors yet', 'Run one now, or wait for the hourly timer.'));
          return;
        }
        const table = h('table', { class: 'table' });
        table.appendChild(h('thead', null, h('tr', null,
          h('th', null, '#'), h('th', null, 'Seq range'), h('th', null, 'Root'), h('th', null, 'Mode · status'), h('th', null, 'Created'))));
        const tbody = h('tbody');
        for (const a of rows) {
          const badges = h('span', { class: 'cluster' }, anchorBadges(a).map((b) => ui.badge(b.text, b.tone)));
          tbody.appendChild(h('tr', null,
            h('td', null, `#${a.id}`),
            h('td', { class: 'num' }, `${a.from_seq}–${a.to_seq}`),
            h('td', { class: 'mono small', title: a.root_hex || '' }, shortHash(a.root_hex || a.root)),
            h('td', null, badges),
            h('td', null, ui.fmtDate(a.created))));
        }
        table.appendChild(tbody);
        slot.appendChild(table);
      }).catch(() => {
        slot.appendChild(ui.degraded('Anchor service is not installed on this server (the Anchors tab needs the anchor lane).'));
      });
    }
    run.addEventListener('click', async () => {
      run.setAttribute('disabled', '');
      try {
        const res = await api('/api/anchor/run', { method: 'POST', body: {} });
        ui.toast(`Anchor run: created ${res && res.created !== undefined ? res.created : '?'}`, 'pass');
      } catch (err) { ui.toast(err.message || 'Anchor run failed', 'fail'); }
      run.removeAttribute('disabled');
      load();
    });
    load();
    return pane;
  }

  /* ------------------------------ Health ------------------------------- */
  function paneHealth() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Health')), cardBody);
    const table = h('table', { class: 'table', 'data-role': 'health-table' });
    table.appendChild(h('thead', null, h('tr', null, h('th', null, 'Check'), h('th', null, 'State'))));
    const tbody = h('tbody');
    table.appendChild(tbody);
    cardBody.appendChild(table);
    api('/api/admin/health').then((data) => {
      for (const r of healthRows(data.health)) {
        tbody.appendChild(h('tr', null,
          h('td', null, r.label),
          h('td', null, r.tone ? ui.badge(r.value, r.tone) : h('span', null, r.value))));
      }
    }).catch((err) => cardBody.appendChild(ui.degraded(err.message || 'Health unavailable')));
    return pane;
  }

  /* ------------------------------- Support (ERRATA E40) ------------------------------- */
  function paneSupport() {
    const pane = h('div', { class: 'card' });
    const cardBody = h('div', { class: 'card-body stack', 'data-role': 'support-body' });
    pane.append(h('div', { class: 'card-head' }, h('h2', null, 'Support requests')), cardBody);
    cardBody.appendChild(h('p', { class: 'muted' },
      'Sent by people from the chat helper. What they wrote, and the chat when they chose to include it. Your answer shows in their chat panel.'));
    const listEl = h('div', { class: 'stack', 'data-role': 'support-list' });
    cardBody.appendChild(listEl);

    function requestCard(r) {
      const replyBox = h('textarea', { class: 'textarea', rows: '3', 'aria-label': 'Your answer', maxlength: '8000' });
      const note = h('p', { class: 'muted', role: 'status' });
      const sendB = h('button', { class: 'btn primary', type: 'button' }, 'Send answer');
      const closeB = h('button', { class: 'btn quiet', type: 'button' }, 'Close request');
      const replies = h('div', { class: 'stack', 'data-role': 'support-replies' },
        (r.replies || []).map((x) => h('div', { class: 'callout' }, h('strong', null, `${x.by || 'Support'} answered: `), x.text)));
      const chat = (r.chat || []).length
        ? h('details', null, h('summary', null, `Their chat (${r.chat.length} messages)`),
          h('div', { class: 'stack' }, r.chat.map((m) => h('p', null, h('strong', null, m.role === 'user' ? 'Them: ' : 'Helper: '), m.content))))
        : h('p', { class: 'muted' }, 'They did not include the chat.');
      const status = ui.badge(r.status, r.status === 'open' ? 'hold' : r.status === 'answered' ? 'pass' : null);
      const card = h('div', { class: 'card', 'data-role': 'support-request', 'data-status': r.status },
        h('div', { class: 'card-body stack' },
          h('div', { class: 'cluster' }, status, h('strong', null, (r.from && (r.from.name || r.from.email)) || 'Someone'),
            h('span', { class: 'muted' }, `${(r.from && r.from.email) || ''} · ${ui.fmtDate(r.created)}${r.page && r.page.title ? ` · on ${r.page.title}` : ''}`)),
          h('p', null, r.text), chat, replies,
          r.status === 'closed' ? null : h('div', { class: 'stack' }, replyBox, h('div', { class: 'cluster' }, sendB, closeB), note)));
      async function post(body, done) {
        sendB.setAttribute('disabled', ''); closeB.setAttribute('disabled', '');
        try {
          await api(`/api/helper/support/${encodeURIComponent(r.id)}/reply`, { method: 'POST', body });
          note.textContent = done;
          load();
        } catch (err) {
          note.textContent = err.message || 'That did not work. Try again.';
          sendB.removeAttribute('disabled'); closeB.removeAttribute('disabled');
        }
      }
      sendB.addEventListener('click', () => {
        const text = String(replyBox.value || '').trim();
        if (!text) { note.textContent = 'Write an answer first.'; return; }
        post({ text }, 'Sent.');
      });
      closeB.addEventListener('click', () => post({ close: true }, 'Closed.'));
      return card;
    }

    function load() {
      el.clear(listEl);
      api('/api/helper/support/inbox').then((data) => {
        const reqs = (data && data.requests) || [];
        if (!reqs.length) { listEl.appendChild(ui.emptyState('No requests', 'Nobody has asked for a person yet.')); return; }
        for (const r of reqs) listEl.appendChild(requestCard(r));
      }).catch((err) => listEl.appendChild(ui.degraded(err.message || 'Support requests unavailable')));
    }
    load();
    return pane;
  }

  selectTab('users');
  return root;
}

export default {
  mount(elTarget, ctx) {
    elTarget.appendChild(page(ctx));
  },
  unmount() { /* no timers held */ },
};
