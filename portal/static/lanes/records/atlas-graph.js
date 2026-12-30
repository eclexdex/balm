import {h} from '../../kit/balm.js';

export function graph(rows, edges, active, pick) {
  const el = (tag, cls, ...children) => h(tag, {class: `ax-net-${cls}`}, ...children);
  const root = h('section', {class: 'ax-net', 'aria-label': 'Record relationships'});
  if (!rows.length) {
    root.append(el('p', 'meta', 'No records to map.'));
    return root;
  }

  const center = rows.find(r => r.id === active) || rows[0];
  const near = new Set([center.id]);
  const degree = new Map();
  const direct = edges.filter(e => {
    for (const id of [e.from, e.to]) degree.set(id, (degree.get(id) || 0) + 1);
    if (e.from !== center.id && e.to !== center.id) return false;
    near.add(e.from);
    near.add(e.to);
    return true;
  });
  const ordered = rows.filter(r => r !== center).sort((a, b) =>
    Number(near.has(b.id)) - Number(near.has(a.id)) ||
    (degree.get(b.id) || 0) - (degree.get(a.id) || 0) ||
    (a.id < b.id ? -1 : 1));
  const categories = [...new Set(rows.map(r => r.category))].sort();
  const letter = i => String.fromCharCode(65 + i);
  const title = r => r.title || 'Untitled record';
  const kind = t => t === 'suggested' ? 'proposed' : t === 'echo' ? 'echo' :
    ['question', 'contradicts'].includes(t) ? 'dispute' : 'recorded';
  const button = (label, action) => {
    const b = h('button', {type: 'button', class: 'ax-net-button'}, label);
    b.addEventListener('click', action);
    return b;
  };
  const local = button('Local', () => render(false));
  const all = button('All', () => render(true));
  const status = h('p', {class: 'ax-net-meta', role: 'status'});
  const body = el('div', 'body');
  root.append(el('div', 'tabs', local, all), status, body);

  function settle(nodes, links) {
    const neighbors = nodes.map(() => new Set());
    for (const [a, b] of links) {
      neighbors[a].add(b);
      neighbors[b].add(a);
    }
    const points = nodes.map((_, i) => {
      const angle = (i - 1) * 2 * Math.PI / Math.max(1, nodes.length - 1);
      return i ? [150 + 109 * Math.sin(angle), 150 - 109 * Math.cos(angle)] : [150, 150];
    });
    for (let turn = 0; turn < 90; turn++) {
      for (let i = 1; i < points.length; i++) {
        const p = points[i], pin = nodes[i].pos;
        const next = p.map((v, axis) => {
          const goal = pin ? 34 + pin[axis] * .232 : 150;
          let force = (goal - v) * (pin ? .085 : .024);
          points.forEach((q, j) => {
            if (i === j) return;
            const d = Math.hypot(q[0] - p[0], q[1] - p[1]);
            const spring = neighbors[i].has(j) ? .055 * (d - 78) : 0;
            force += (q[axis] - v) / d * (spring - 14500 / (d * d));
          });
          return Math.max(34, Math.min(266, v + Math.max(-4, Math.min(4, force))));
        });
        if (points.every(([x, y], j) =>
          i === j || Math.hypot(x - next[0], y - next[1]) >= 56)) points[i] = next;
      }
    }
    return points;
  }

  function render(wide) {
    local.setAttribute('aria-pressed', String(!wide));
    all.setAttribute('aria-pressed', String(wide));
    const pool = wide ? ordered : ordered.filter(r => near.has(r.id));
    const nodes = [center, ...pool.slice(0, 9)];
    const index = new Map(nodes.map((r, i) => [r.id, i]));
    const scope = wide ? edges : direct;
    const links = scope.filter(e => index.has(e.from) && index.has(e.to))
      .map(e => [index.get(e.from), index.get(e.to), e]);
    status.textContent = `${nodes.length} of ${pool.length + 1} records · ` +
      `${links.length} of ${scope.length} links · 10-record cap`;
    const points = settle(nodes, links);
    const svg = h('svg', {
      class: 'ax-net-map', viewBox: '0 0 300 300', role: 'group',
      'aria-label': 'Relationship map. Letters match the record key.'
    });
    for (const r of [56, 110]) svg.append(h('circle', {
      cx: 150, cy: 150, r, class: 'ax-net-orbit', 'aria-hidden': 'true'
    }));
    const register = el('ol', 'register');
    const lanes = new Map();
    for (const [from, to, e] of links) {
      const a = Math.min(from, to), b = Math.max(from, to);
      const [x, y] = points[a], [u, v] = points[b];
      const key = `${a}:${b}`, n = lanes.get(key) || 0;
      lanes.set(key, n + 1);
      const dx = u - x, dy = v - y, length = Math.hypot(dx, dy);
      const bend = Math.ceil(n / 2) * (n % 2 ? 32 : -32);
      let d = `M${x} ${y}c-40 -42 40 -42 0 0`;
      if (length) {
        const cx = (x + u) / 2 - dy / length * bend;
        const cy = (y + v) / 2 + dx / length * bend;
        d = `M${x} ${y}Q${cx} ${cy} ${u} ${v}`;
      }
      const type = e.type === 'suggested' ? 'Suggested — not evidence' : e.type;
      const reason = e.why || 'No reason supplied.';
      const name = i => `${letter(i)} · ${title(nodes[i])}`;
      const label = `${name(from)} → ${name(to)}`;
      svg.append(h('path', {d, class: `ax-net-wire ax-net-${kind(e.type)}`},
        h('title', null, `${label}: ${type}. ${reason}`)));
      register.append(el('li', 'entry', el('strong', 'pair', label),
        el('span', 'type', type), el('div', 'reason', reason)));
    }

    const key = el('div', 'key');
    nodes.forEach((r, i) => {
      const [x, y] = points[i], hue = `ax-net-c${categories.indexOf(r.category) % 5}`;
      const name = `${letter(i)} · ${title(r)} · ${r.category || 'Uncategorized'}`;
      const select = () => pick(r.id);
      const g = h('g', {
        class: `ax-net-node ${hue}`, transform: `translate(${x} ${y})`,
        role: 'button', tabindex: '0', 'aria-label': name, 'aria-pressed': String(!i)
      }, h('title', null, name),
      h('circle', {r: 26, fill: 'transparent'}),
      h('circle', {r: 18, class: 'ax-net-disc'}),
      h('text', {x: 0, y: 5, 'text-anchor': 'middle'}, letter(i)));
      g.addEventListener('click', select);
      g.addEventListener('keydown', event => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        event.preventDefault();
        if (!event.repeat) select();
      });
      svg.append(g);
      const row = button([h('b', {class: `ax-net-letter ${hue}`}, letter(i)),
        el('span', 'name', title(r), el('small', 'category', r.category || 'Uncategorized'))], select);
      row.setAttribute('aria-pressed', String(!i));
      key.append(row);
    });
    const legend = el('div', 'legend');
    for (const [line, text] of [['recorded', 'Recorded'], ['proposed', 'Suggested · not evidence'],
      ['echo', 'Echo · matching words'], ['dispute', 'Question / contradiction']]) {
      legend.append(el('span', 'sample', h('svg', {
        width: 28, height: 10, 'aria-hidden': 'true'
      }, h('path', {d: 'M1 5H27', class: `ax-net-wire ax-net-${line}`})), text));
    }
    body.replaceChildren(el('div', 'spread', el('div', 'plate', svg), key), legend,
      el('h3', 'heading', 'Relationships'),
      links.length ? register : el('p', 'meta', 'No links in this view.'));
  }
  render(false);
  return root;
}
