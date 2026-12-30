import {h} from '../../kit/balm.js';

export function historyView(mode, rows, edges, active, pick) {
  const box = (name, ...kids) => h('div', {class: `ax-time-${name}`}, kids);
  const button = (kids, fn, attrs = {}) => {
    const b = h('button', {type: 'button', ...attrs}, kids);
    b.addEventListener('click', fn);
    return b;
  };
  const count = n => `${n} record${n === 1 ? '' : 's'}`;
  const category = r => r.category || 'Uncategorized';
  const group = (items, key) => {
    const out = new Map();
    for (const item of items) {
      const k = key(item);
      if (!out.has(k)) out.set(k, []);
      out.get(k).push(item);
    }
    return out;
  };
  const root = h('section', {class: 'ax-time-view'});
  if (!rows.length) {
    root.append(box('hint', 'No records in this selection.'));
    return root;
  }
  const index = new Map(rows.map(r => [r.id, r]));
  const current = index.get(active);
  const detail = box('detail');
  const stage = box('stage');
  let selected, highlighted;
  function bucket(label, items, content, arc) {
    const b = button(content, () => {
      selected?.setAttribute('aria-pressed', 'false');
      highlighted?.classList.remove('ax-time-lit');
      selected = b;
      highlighted = arc;
      b.setAttribute('aria-pressed', 'true');
      arc?.classList.add('ax-time-lit');
      const list = box('list', items.map(r => button([
        h('span', null, r.title || 'Untitled record'),
        h('small', null, `${r.date || 'Undated'} · ${category(r)}`)
      ], () => pick(r.id), {
        'aria-current': r.id === active ? 'true' : 'false'
      })));
      detail.replaceChildren(
        h('strong', null, `${label} · ${count(items.length)}`), list
      );
    }, {'aria-pressed': 'false', 'aria-label': `${label}, ${count(items.length)}`});
    b.disabled = !items.length;
    return b;
  }
  function browse(labels, start, draw) {
    let i = start;
    const menu = h('select', {'aria-label': 'Displayed period or pairs'},
      labels.map(s => h('option', null, s)));
    const prev = button('‹', () => render(i - 1), {'aria-label': 'Previous'});
    const next = button('›', () => render(i + 1), {'aria-label': 'Next'});
    function render(n) {
      i = n;
      menu.selectedIndex = i;
      prev.disabled = !i;
      next.disabled = i === labels.length - 1;
      stage.replaceChildren();
      detail.replaceChildren();
      draw(i);
    }
    menu.addEventListener('change', () => render(menu.selectedIndex));
    root.append(box('nav', prev, menu, next), stage);
    render(start);
  }

  if (mode === 'chord') {
    const map = new Map();
    for (const e of edges) {
      const a = index.get(e.from), b = index.get(e.to);
      if (!a || !b || e.type === 'suggested') continue;
      const cats = [category(a), category(b)].sort();
      const key = JSON.stringify(cats);
      if (!map.has(key)) map.set(key, {cats, records: new Set(), links: 0});
      const p = map.get(key);
      p.links++;
      p.records.add(a).add(b);
    }
    const pairs = [...map.values()].sort((a, b) => b.links - a.links);
    if (!pairs.length) {
      root.append(box('hint', 'No non-suggested connections in this selection.'));
      return root;
    }
    const initial = Math.max(0, pairs.findIndex(p => p.records.has(current)));
    const pages = Array.from({length: Math.ceil(pairs.length / 5)}, (_, i) =>
      `Pairs ${i * 5 + 1}–${Math.min(i * 5 + 5, pairs.length)} of ${pairs.length}`);
    root.append(box('hint', 'Category pairs · both directions combined. Suggestions excluded; word matches included.'));
    browse(pages, Math.floor(initial / 5), i => {
      const page = pairs.slice(i * 5, i * 5 + 5);
      const names = [...new Set(page.flatMap(p => p.cats))];
      const points = names.map((_, j) => {
        const a = j * 2 * Math.PI / names.length - Math.PI / 2;
        return [130 + 104 * Math.cos(a), 130 + 104 * Math.sin(a)];
      });
      const letter = j => String.fromCharCode(65 + j);
      const svg = h('svg', {
        viewBox: '0 0 260 260', class: 'ax-time-wheel', 'aria-hidden': 'true'
      }, h('circle', {cx: 130, cy: 130, r: 104, class: 'ax-time-ring'}));
      const controls = box('pairs');
      let first;
      for (const p of page) {
        const [a, b] = p.cats.map(c => names.indexOf(c));
        const [x, y] = points[a];
        const [u, v] = points[b];
        const dx = (x - 130) / 104, dy = (y - 130) / 104;
        const curve = a === b
          ? `C${x - 80 * dx + 45 * dy} ${y - 80 * dy - 45 * dx}
              ${x - 80 * dx - 45 * dy} ${y - 80 * dy + 45 * dx} ${x} ${y}`
          : `Q130 130 ${u} ${v}`;
        const arc = h('path', {
          d: `M${x} ${y}${curve}`, class: 'ax-time-arc',
          'stroke-width': Math.min(10, 3 + Math.sqrt(p.links))
        });
        const label = `${names[a]} ↔ ${names[b]}`;
        const items = [...p.records];
        const links = `${p.links} link${p.links === 1 ? '' : 's'}`;
        const btt = bucket(`${label} · ${links}`, items, [
          h('span', null, `${letter(a)} ${names[a]} ↔ ${letter(b)} ${names[b]}`),
          h('small', null, `${links} · ${count(items.length)}`)
        ], arc);
        arc.addEventListener('click', () => btt.click());
        svg.append(arc);
        controls.append(btt);
        if (!first || p === pairs[initial]) first = btt;
      }
      points.forEach(([x, y], j) => svg.append(h('g', null,
        h('circle', {cx: x, cy: y, r: 13, class: 'ax-time-node'}),
        h('text', {x, y: y + 5, 'text-anchor': 'middle'}, letter(j))
      )));
      stage.append(box('chord', svg, controls));
      first.click();
    });
  } else {
    const river = mode === 'river';
    const period = r => r.date.slice(0, river ? 4 : 7);
    const dated = rows.filter(r => r.date);
    const loose = rows.filter(r => !r.date);
    const periods = group(dated, period);
    const keys = [...periods.keys()].sort();
    const months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
    const pad = n => String(n).padStart(2, '0');
    root.append(box('hint', `${count(rows.length)} · populated ${river ? 'years' : 'months'} only`));
    if (keys.length) {
      const at = current?.date ? keys.indexOf(period(current)) : keys.length - 1;
      browse(keys, at, i => {
        const key = keys[i], items = periods.get(key);
        const bins = group(items, r => Number(r.date.slice(river ? 5 : 8, river ? 7 : 10)));
        const peak = Math.max(...[...bins.values()].map(a => a.length));
        let chosen;
        if (river) {
          const cats = [...group(items, category)].sort((a, b) => b[1].length - a[1].length);
          const names = cats.slice(0, 5).map(([name]) => name);
          const legend = [...names];
          if (cats.length > 5) legend.push(`Remaining ${cats.length - 5} categories`);
          stage.append(box('legend', legend.map((name, j) =>
            h('span', null, h('b', {class: `ax-time-k${j}`}, '■ '), name))));
          const bars = box('bars');
          months.forEach((month, j) => {
            const bin = bins.get(j + 1) || [];
            const totals = legend.map(() => 0);
            for (const r of bin) {
              const k = names.indexOf(category(r));
              totals[k < 0 ? 5 : k]++;
            }
            let x = 0;
            const bar = h('svg', {
              viewBox: '0 0 100 12', preserveAspectRatio: 'none', 'aria-hidden': 'true'
            }, totals.map((n, k) => {
              const width = n * 100 / peak;
              const rect = h('rect', {x, y: 0, width, height: 12, class: `ax-time-k${k}`});
              x += width;
              return rect;
            }));
            const b = bucket(`${month} ${key}`, bin, [
              h('span', null, month), bar, h('span', null, String(bin.length))
            ]);
            bars.append(b);
            if (bin.length && (!chosen || bin.includes(current))) chosen = b;
          });
          stage.append(bars);
        } else {
          const date = new Date(`${key}-01T00:00:00Z`);
          const offset = (date.getUTCDay() + 6) % 7;
          date.setUTCMonth(date.getUTCMonth() + 1, 0);
          const grid = box('days', 'Mo Tu We Th Fr Sa Su'.split(' ').map(s => h('span', null, s)));
          for (let j = 0; j < offset; j++) grid.append(h('span', null));
          for (let d = 1; d <= date.getUTCDate(); d++) {
            const bin = bins.get(d) || [], n = bin.length;
            const b = bucket(`${key}-${pad(d)}`, bin, [
              h('span', null, String(d)), h('small', null, n ? String(n) : '–')
            ]);
            b.setAttribute('data-heat', n >= 5 ? '3' : n >= 2 ? '2' : String(n));
            grid.append(b);
            if (n && (!chosen || bin.includes(current))) chosen = b;
          }
          stage.append(box('hint', 'Day / records · copper bands: 1, 2–4, 5+'), grid);
        }
        chosen?.click();
      });
    }
    if (loose.length) {
      const undated = bucket('Undated', loose, `Undated · ${count(loose.length)}`);
      root.append(undated);
      if (!keys.length || loose.includes(current)) undated.click();
    }
  }
  root.append(detail);
  return root;
}
