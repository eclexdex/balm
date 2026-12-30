import {h} from '../../kit/balm.js';

export function sky(rows, edges, active, pick) {
  const el = (tag, cls, ...children) => h(tag, {class: `ax-sky-${cls}`}, ...children);
  const root = h('section', {class: 'ax-sky', 'aria-label': 'Spatial record atlas'});
  if (!rows.length) {
    root.append(el('p', 'empty', 'No records to plot.'));
    return root;
  }

  const categories = [...new Set(rows.map(r => r.category))];
  const district = h('select', {class: 'ax-sky-select', 'aria-label': 'Focus district'},
    h('option', {value: ''}, 'All districts'),
    categories.map((c, i) => h('option', {value: i}, c || 'Uncategorized')));
  const chart = h('svg', {
    class: 'ax-sky-chart', viewBox: '-210 -166 420 332',
    role: 'group', 'aria-label': 'Record projection. Drag the background to rotate.'
  });
  const count = h('span', {class: 'ax-sky-count', 'aria-live': 'polite'});
  const directory = el('div', 'directory');
  const level = el('span', 'level');
  let yaw = -0.35, zoom = 1, drag = null;
  let points = [], districts = [], links = [];

  function button(text, label, action) {
    const b = h('button', {
      type: 'button', class: 'ax-sky-tool', 'aria-label': label, title: label
    }, text);
    b.addEventListener('click', action);
    return b;
  }

  function turn(amount) {
    yaw += amount;
    draw();
  }

  function magnify(amount) {
    zoom = Math.max(0.7, Math.min(1.7, zoom + amount));
    draw();
  }

  function rebuild() {
    const scope = district.value === '' ? rows :
      rows.filter(r => r.category === categories[Number(district.value)]);
    const visible = scope.slice(0, 100);
    const chosen = scope.find(r => r.id === active);
    if (chosen && !visible.includes(chosen)) visible[99] = chosen;
    count.textContent = `${visible.length} of ${scope.length} records` +
      (scope.length > 100 ? ' · projection limit 100' : '');
    const groups = new Map();
    points = visible.map((row, i) => {
      const p = {row, n: i + 1};
      if (!groups.has(row.category)) groups.set(row.category, []);
      groups.get(row.category).push(p);
      return p;
    });
    const byId = new Map(points.map(p => [p.row.id, p]));
    links = edges.filter(e => byId.has(e.from) && byId.has(e.to))
      .map(e => ({a: byId.get(e.from), b: byId.get(e.to), type: e.type}));
    const size = groups.size;
    districts = [...groups.values()].map((group, i) => {
      const a = i * Math.PI * 2 / size;
      const radius = size === 1 ? 0 : 109;
      const x = radius * Math.cos(a), z = radius * Math.sin(a);
      const spread = size === 1 ? 132 : Math.min(52, 215 / size);
      group.forEach((p, j) => {
        const angle = j * 2.39996 + a;
        const d = group.length === 1 ? 0 : spread * Math.sqrt((j + 0.5) / group.length);
        p.x = x + d * Math.cos(angle);
        p.z = z + d * Math.sin(angle);
        p.y = 8 + (j % 3) * 13;
      });
      return {x, z, r: group.length === 1 ? 17 : spread + 5};
    });
    directory.replaceChildren(...points.map(p => {
      const b = h('button', {
        type: 'button', class: 'ax-sky-entry',
        'aria-current': p.row.id === active ? 'true' : 'false'
      }, el('span', 'number', String(p.n)),
      el('span', 'caption', p.row.title || 'Untitled record',
        el('small', 'category', p.row.category || 'Uncategorized')));
      b.addEventListener('click', () => pick(p.row.id));
      return b;
    }));
    draw();
  }

  function draw() {
    level.textContent = `${Math.round(zoom * 100)}%`;
    const c = Math.cos(yaw), s = Math.sin(yaw);
    function project(x, y, z) {
      const u = x * c - z * s, v = x * s + z * c;
      const depth = v * 0.8 + y * 0.6;
      const k = 600 / (600 - depth);
      return {x: u * k * zoom, y: (v * 0.6 - y * 0.8) * k * zoom, k};
    }
    const line = (a, b, cls) => h('line', {
      class: `ax-sky-${cls}`, x1: a.x, y1: a.y, x2: b.x, y2: b.y
    });
    function ring(x, z, r, cls) {
      const path = Array.from({length: 65}, (_, i) => {
        const a = i * Math.PI / 32;
        const p = project(x + r * Math.cos(a), -32, z + r * Math.sin(a));
        return `${p.x},${p.y}`;
      });
      return h('polygon', {class: `ax-sky-${cls}`, points: path.join(' ')});
    }
    const marks = [54, 109, 164].map(r => ring(0, 0, r, 'orbit'));
    for (let i = 0; i < 24; i++) {
      const a = Math.PI * i / 12;
      const at = r => project(r * Math.cos(a), -32, r * Math.sin(a));
      marks.push(line(at(i % 6 ? 157 : 0), at(164), 'grid'));
    }
    districts.forEach(d => marks.push(ring(d.x, d.z, d.r, 'district')));
    points.forEach(p => {
      p.at = project(p.x, p.y, p.z);
      p.scale = Math.min(1.22, Math.max(1, p.at.k)) * Math.max(0.49, Math.min(1, Math.sqrt(18 / points.length)));
    });
    // Depth projection alone can put one pick target on top of another.
    // Separate labels in screen space; their stems retain the spatial anchors.
    for (let pass=0;pass<35;pass++) {
      let moved=false;
      for(let i=0;i<points.length;i++){
        const a=points[i];
        for(let j=i+1;j<points.length;j++){
          const b=points[j], dx=b.at.x-a.at.x, dy=b.at.y-a.at.y;
          const dist=Math.hypot(dx,dy), gap=23*(a.scale+b.scale)-dist;
          if(gap<0.01)continue;
          const mx=dist ? dx/dist : 1, my=dist ? dy/dist : 0;
          const shift=gap*.51;
          a.at.x-=mx*shift;a.at.y-=my*shift;b.at.x+=mx*shift;b.at.y+=my*shift;moved=true;
        }
      }
      for(const p of points){
        const rim=23*p.scale;
        const x=Math.max(rim-210,Math.min(210-rim,p.at.x));
        const y=Math.max(rim-166,Math.min(166-rim,p.at.y));
        if(x!==p.at.x||y!==p.at.y)moved=true;
        p.at.x=x;p.at.y=y;
      }
      if(!moved)break;
    }
    for(const p of points)marks.push(line(project(p.x,-32,p.z),p.at,'stem'));
    links.forEach(e => marks.push(line(e.a.at, e.b.at,
      ['suggested', 'echo'].includes(e.type) ? 'suggested' : 'link')));
    const order = [...points].sort((a, b) =>
      Number(a.row.id === active) - Number(b.row.id === active) || a.at.k - b.at.k);
    order.forEach(p => {
      const selected = p.row.id === active;
      const g = h('g', {
        class: `ax-sky-hit${selected ? ' ax-sky-active' : ''}`,
        transform: `translate(${p.at.x} ${p.at.y}) scale(${p.scale})`,
        role: 'button', tabindex: '0',
        'aria-label': `${p.n}. ${p.row.title || 'Untitled record'}`,
        'aria-current': selected ? 'true' : 'false'
      }, h('title', null, p.row.title || 'Untitled record'),
      h('circle', {class: 'ax-sky-halo', r: 22}),
      h('circle', {class: 'ax-sky-disc', r: 18}),
      h('text', {class: 'ax-sky-digit', y: 6, 'text-anchor': 'middle'}, String(p.n)));
      g.addEventListener('click', () => pick(p.row.id));
      g.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          pick(p.row.id);
        }
      });
      marks.push(g);
    });
    chart.replaceChildren(...marks);
  }

  chart.addEventListener('pointerdown', e => {
    if (!e.isPrimary || e.button !== 0 || e.target.closest('.ax-sky-hit')) return;
    chart.setPointerCapture(e.pointerId);
    drag = {id: e.pointerId, x: e.clientX, yaw};
  });
  chart.addEventListener('pointermove', e => {
    if (!drag || drag.id !== e.pointerId) return;
    yaw = drag.yaw + (e.clientX - drag.x) * 0.012;
    draw();
  });
  chart.addEventListener('lostpointercapture', () => { drag = null; });
  district.addEventListener('change', () => { zoom = 1; rebuild(); });
  root.append(el('div', 'bar', district, count),
    el('div', 'tools',
      button('↶', 'Rotate left', () => turn(-Math.PI / 8)),
      button('↷', 'Rotate right', () => turn(Math.PI / 8)),
      button('−', 'Zoom out', () => magnify(-0.15)), level,
      button('+', 'Zoom in', () => magnify(0.15)),
      button('Reset', 'Reset view and district', () => {
        district.value = ''; yaw = -0.35; zoom = 1; rebuild();
      })),
    el('div', 'layout', el('div', 'plate', chart,
      el('p', 'key', 'Numbers: records · Tinted rings: districts · Lines: links · ',
        'Dashes: word matches or suggestions, not evidence.')),
    directory));
  rebuild();
  return root;
}
