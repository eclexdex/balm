// static/lanes/ask/rewind.js — Rewind: sealed snapshots of what you know NOW.
// Mounted by the Ask page via ctx (api,nav,h,ui,open,user,signal). No raw
// HTML, no localStorage, no URL data, no remote assets, no AI calls. Every
// async fetch is abortable and aborted on cleanup.
const ENDPOINT = '/api/ask/desk/rewind';

export function mount(root, ctx) {
  const h = ctx.h;
  const controllers = new Set();
  const timers = new Set();
  let destroyed = false;
  let rev = '';
  let snapshots = [];

  const panel = h('section', { class: 'ask-rewind', 'aria-labelledby': 'rewind-title' });
  const status = h('p', { class: 'rewind-status', role: 'status' });
  status.textContent = 'Loading Rewind…';

  // A sealed snapshot and the refresh that follows it are one UI action.
  // Don't accept a query against the old snapshot while the list is repainting.
  let reading = false;
  async function call(body) {
    if (reading || destroyed) throw new DOMException('Busy', 'AbortError');
    reading = true;
    panel.setAttribute('aria-busy', 'true');
    for (const b of panel.querySelectorAll('button')) b.disabled = true;
    const ctrl = new AbortController();
    controllers.add(ctrl);
    if (ctx.signal && typeof ctx.signal.addEventListener === 'function') {
      if (ctx.signal.aborted) { ctrl.abort(); }
      else ctx.signal.addEventListener('abort', () => ctrl.abort(), { once: true });
    }
    const payload = { ...body };
    if (rev) payload.rev = rev;
    try {
      const data = await ctx.api(ENDPOINT, {
        method: 'POST', body: payload,
        signal: ctrl.signal,
      });
      return data;
    } finally {
      controllers.delete(ctrl);
      reading = false;
      if (!destroyed) {
        panel.removeAttribute('aria-busy');
        for (const b of panel.querySelectorAll('button')) b.disabled = false;
        cmpBtn.disabled = snapshots.length < 2;
      }
    }
  }

  function say(text) { if (!destroyed) status.textContent = text || ''; }

  async function refresh() {
    try {
      const data = await call({ op: 'view' });
      if (destroyed) return;
      rev = typeof data.rev === 'string' ? data.rev : '';
      snapshots = Array.isArray(data.snapshots) ? data.snapshots : [];
      renderList();
      say('');
    } catch (e) {
      if (destroyed || (e && e.name === 'AbortError')) return;
      say('Rewind could not be reached. Nothing was changed.');
    }
  }

  // ------------------------------------------------------------ snapshots
  const list = h('ul', { class: 'rewind-snaps' });
  const capBtn = h('button', { type: 'button', class: 'rewind-btn' });
  capBtn.textContent = 'Seal what I know now';
  capBtn.addEventListener('click', async () => {
    capBtn.disabled = true;
    try {
      const data = await call({ op: 'capture' });
      if (destroyed) return;
      say(data && data.unchanged
        ? 'Nothing has changed since your last snapshot — no new one was made.'
        : 'Sealed. This snapshot is stamped with the server time of now.');
      await refresh();
    } catch (e) {
      if (!destroyed && !(e && e.name === 'AbortError')) say('The snapshot was not made. Try again.');
    } finally { if (!destroyed) capBtn.disabled = false; }
  });

  const purgeBtn = h('button', { type: 'button', class: 'rewind-btn rewind-danger' });
  purgeBtn.textContent = 'Clear my history';
  let armed = false;
  const disarm = () => { armed = false; purgeBtn.textContent = 'Clear my history'; };
  purgeBtn.addEventListener('click', async () => {
    if (!armed) {
      armed = true;
      purgeBtn.textContent = 'Tap again to clear everything';
      const t = setTimeout(() => { disarm(); timers.delete(t); }, 8000);
      timers.add(t);
      return;
    }
    disarm();
    try {
      await call({ op: 'purge', confirm: true });
      if (destroyed) return;
      say('Your Rewind history was cleared.');
      await refresh();
    } catch (e) {
      if (!destroyed && !(e && e.name === 'AbortError')) say('The history was not cleared. Try again.');
    }
  });

  const stamp = s => String(s).replace(/\.\d+(?=[+Z])/, '').replace('+00:00', ' UTC');
  function renderList() {
    while (list.firstChild) list.removeChild(list.firstChild);
    if (!snapshots.length) {
      const li = h('li', { class: 'rewind-empty' });
      li.textContent = 'No snapshots yet. Sealing one saves what BALM knows right now.';
      list.appendChild(li);
    }
    for (const s of snapshots) {
      const li = h('li', { class: 'rewind-snap' });
      const when = h('span', { class: 'rewind-when' });
      when.textContent = `Sealed ${stamp(s.captured_at)}`;
      const count = h('span', { class: 'rewind-count' });
      count.textContent = ` ${s.records} record(s)`;
      li.appendChild(when); li.appendChild(count);
      const del = h('button', { type: 'button', class: 'rewind-del' });
      del.textContent = 'Delete';
      del.addEventListener('click', async () => {
        try {
          await call({ op: 'delete', snapshot_id: s.id });
          await refresh();
        } catch (e) {
          if (!destroyed && !(e && e.name === 'AbortError')) say('That snapshot was not deleted.');
        }
      });
      li.appendChild(del);
      list.appendChild(li);
    }
    fillPickers();
    slider.disabled = cmpBtn.disabled = snapshots.length < 2;
    slider.max = String(Math.max(0, snapshots.length - 1));
    slider.value = slider.max;
    dateIn.value = '';
    selectedAt = '';
    marker.textContent = snapshots.length>1 ? 'Latest sealed snapshot · slide to choose' : snapshots.length ? 'Seal a second version to compare.' : 'Seal a snapshot to start';
    for (const box of [diffOut,results]) while(box.firstChild)box.removeChild(box.firstChild);
  }

  // --------------------------------------------------------------- compare
  const pickA = h('select', { class: 'rewind-pick', 'aria-label': 'Compare from snapshot' });
  const pickB = h('select', { class: 'rewind-pick', 'aria-label': 'Compare to snapshot' });
  const cmpBtn = h('button', { type: 'button', class: 'rewind-btn' });
  cmpBtn.textContent = 'Compare';
  const diffOut = h('div', { class: 'rewind-diff' });
  function fillPickers() {
    for (const sel of [pickA, pickB]) {
      while (sel.firstChild) sel.removeChild(sel.firstChild);
      snapshots.forEach((s, i) => {
        const opt = h('option', { value: s.id });
        opt.textContent = stamp(s.captured_at).replace('T',' ');
        sel.appendChild(opt);
        if (sel === pickA && i === 0) opt.setAttribute('selected', 'selected');
        if (sel === pickB && i === snapshots.length - 1) opt.setAttribute('selected', 'selected');
      });
    }
  }
  cmpBtn.addEventListener('click', async () => {
    if (!pickA.value || !pickB.value) { say('Pick two snapshots to compare.'); return; }
    try {
      const d = await call({ op: 'diff', a: pickA.value, b: pickB.value });
      if (destroyed) return;
      renderDiff(d);
    } catch (e) {
      if (!destroyed && !(e && e.name === 'AbortError')) say('The comparison failed. Try again.');
    }
  });
  function renderDiff(d) {
    while (diffOut.firstChild) diffOut.removeChild(diffOut.firstChild);
    const counts = h('p', { class: 'rewind-counts' });
    counts.textContent =
      `Newly added: ${d.counts.added} · Corrected: ${d.counts.corrected} · Removed: ${d.counts.removed}`;
    diffOut.appendChild(counts);
    for (const [label, rows] of [['Added', d.added], ['Corrected', d.corrected],
      ['Removed', d.removed]]) {
      if (!Array.isArray(rows) || !rows.length) continue;
      const grp = h('div', { class: 'rewind-grp' });
      const head = h('h4', null); head.textContent = label;
      grp.appendChild(head);
      for (const row of rows) {
        const line = h('p', { class: 'rewind-row' });
        const link = row.href ? h('a', { href: row.href }) : h('span', null);
        link.textContent = `${row.kind}: ${row.title}${row.date ? ` (${row.date})` : ''}`;
        line.appendChild(link);
        grp.appendChild(line);
      }
      diffOut.appendChild(grp);
    }
  }

  // ------------------------------------------------------------- historical
  const dateIn = h('input', { type: 'date', class: 'rewind-date', 'aria-label': 'Ask as of this date' });
  const slider = h('input', {type:'range', class:'rewind-slider', min:'0', step:'1', 'aria-label':'Sealed snapshot'});
  const marker = h('output', {class:'rewind-meta'});
  let selectedAt = '';
  slider.addEventListener('input',()=>{
    const snap = snapshots[Number(slider.value)]; if(!snap) return;
    selectedAt=snap.captured_at; dateIn.value=selectedAt.slice(0,10);
    marker.textContent='As sealed '+selectedAt;slider.setAttribute('aria-valuetext',marker.textContent);
    while(results.firstChild)results.removeChild(results.firstChild);
  });
  dateIn.addEventListener('input',()=>{
    selectedAt=''; marker.textContent=dateIn.value?'Through the end of this date (UTC)':'Latest sealed snapshot';
    while(results.firstChild)results.removeChild(results.firstChild);
  });
  const qIn = h('input', { type: 'text', class: 'rewind-q', 'aria-label': 'Your question', maxlength: '300' });
  const askBtn = h('button', { type: 'button', class: 'rewind-btn' });
  askBtn.textContent = 'Ask what I knew';
  const results = h('div', { class: 'rewind-results' });
  askBtn.addEventListener('click', async () => {
    const q = qIn.value.trim();
    if (!q) { say('Type a question first.'); return; }
    askBtn.disabled = true;
    try {
      const body = { op: 'ask', q };
      if (selectedAt || dateIn.value) body.as_of = selectedAt || dateIn.value;
      const d = await call(body);
      if (destroyed) return;
      if ((body.as_of || '')===(selectedAt || dateIn.value || '') && qIn.value.trim()===q) renderAsk(d);
    } catch (e) {
      if (!destroyed && !(e && e.name === 'AbortError')) say('The question failed. Try again.');
    } finally { if (!destroyed) askBtn.disabled = false; }
  });
  function renderAsk(d) {
    for (const t of timers) { clearTimeout(t); timers.delete(t); }
    while (results.firstChild) results.removeChild(results.firstChild);
    const meta = h('p', { class: 'rewind-meta' });
    meta.textContent =
      `Known by ${stamp(d.as_of).replace('T',' ')}. Excluded — not yet known then: ${d.not_yet_known}; ` +
      `no longer available: ${d.hidden_unavailable}; changed since: ${d.changed_excluded||0}; undated: ${d.undated_excluded}.`;
    results.appendChild(meta);
    if (!d.sources || !d.sources.length) {
      const none = h('p', { class: 'rewind-none' });
      none.textContent = 'Nothing in your records was known to BALM by that date that matched.';
      results.appendChild(none);
    }
    for (const src of d.sources || []) {
      const card = h('article', { class: 'rewind-src' });
      const link = h('a', { class: 'rewind-src-link', href: src.href });
      link.textContent = `${src.key} · ${src.kind}: ${src.title}${src.date ? ` (${src.date})` : ''}`;
      const why = h('p', { class: 'rewind-why' });
      why.textContent = src.why;
      card.appendChild(link); card.appendChild(why);
      if (src.excerpt) {
        const ex = h('p', { class: 'rewind-excerpt' });
        ex.textContent = src.excerpt;
        card.appendChild(ex);
      }
      results.appendChild(card);
    }
    const secs = Math.max(1, Number(d.expires_in_seconds) || 900);
    const t = setTimeout(() => {
      timers.delete(t);
      if (destroyed) return;
      while (results.firstChild) results.removeChild(results.firstChild);
      const gone = h('p', { class: 'rewind-none' });
      gone.textContent = 'This time-limited answer has expired. Ask again to see it fresh.';
      results.appendChild(gone);
    }, secs * 1000);
    timers.add(t);
  }

  // ---------------------------------------------------------------- layout
  const title = h('h2', { id: 'rewind-title' });
  title.textContent = 'Rewind';
  const intro = h('p', { class: 'rewind-intro' });
  intro.textContent = 'Seal what BALM knows right now, compare what changed between two ' +
    'sealed dates, and ask what you knew as of a day in the past. Event dates stay ' +
    'separate from the day BALM first recorded them; nothing is shown as known before ' +
    'the server actually had it. No AI is used.';
  const snapHead = h('h3', null); snapHead.textContent = 'My snapshots';
  const cmpHead = h('h3', null); cmpHead.textContent = 'Compare two dates';
  const askHead = h('h3', null); askHead.textContent = 'Ask what I knew then';
  const actions = h('div', { class: 'rewind-actions' });
  actions.appendChild(capBtn); actions.appendChild(purgeBtn);
  const cmpRow = h('div', { class: 'rewind-rowline' });
  cmpRow.appendChild(pickA); cmpRow.appendChild(pickB); cmpRow.appendChild(cmpBtn);
  const askRow = h('div', { class: 'rewind-rowline' });
  askRow.appendChild(dateIn); askRow.appendChild(qIn); askRow.appendChild(askBtn);

  panel.appendChild(title);
  panel.appendChild(intro);
  panel.appendChild(status);
  panel.appendChild(actions);
  panel.appendChild(snapHead);
  panel.appendChild(list);
  panel.appendChild(cmpHead);
  panel.appendChild(cmpRow);
  panel.appendChild(diffOut);
  panel.appendChild(askHead);
  panel.appendChild(slider); panel.appendChild(marker);
  panel.appendChild(askRow);
  panel.appendChild(results);
  root.appendChild(panel);
  refresh();

  return function cleanup() {
    destroyed = true;
    for (const t of timers) clearTimeout(t);
    timers.clear();
    for (const c of controllers) { try { c.abort(); } catch (_) { /* done */ } }
    controllers.clear();
    if (panel.parentNode) panel.parentNode.removeChild(panel);
  };
}