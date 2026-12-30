import {h} from '../../kit/balm.js';

export function board(rows, edges, active, pick, savePosition, link) {
  const root = h('section', {class:'ax-board', 'aria-label':'Investigation pinboard'});
  const shown = rows.slice(0, 24);
  const selected = rows.find(r => r.id === active);
  if (selected && !shown.includes(selected)) shown[23] = selected;
  if (!shown.length) {
    root.append(h('p', null, 'No pins. Pin a record in its inspector to begin.'));
    return root;
  }

  const last = 2 * Math.floor((shown.length - 1) / 3) + +(shown.length % 3 === 0);
  const nodes = shown.map((r, i) => {
    const slot = 2 * Math.floor(i / 3) + +(i % 3 === 2);
    const x = shown.length === 1 ? 500 : [0, 1000, 500][i % 3];
    const y = last ? Math.round(1000 * slot / last) : 500;
    const name = r.title.trim() || 'Untitled record';
    return {r, name, label:`#${i + 1} · ${name}`, number:i + 1,
      pos:r.pos ? [...r.pos] : [x, y], marks:[]};
  });
  const byId = new Map(nodes.map(n => [n.r.id, n]));
  const current = byId.get(active);
  const visible = edges.filter(e => byId.has(e.from) && byId.has(e.to));
  const plot = h('svg', {class:'ax-board-plot', width:'100%',
    height:Math.max(250, last * 76), role:'group', 'aria-label':'Movable pins'});
  const choose = h('select', {'aria-label':'Select a pin'},
    h('option', {value:''}, 'Select a pin'),
    nodes.map(n => h('option', {value:n.number}, n.label)));
  choose.value = current ? String(current.number) : '';
  choose.addEventListener('change', () => {
    const n = nodes[Number(choose.value) - 1];
    if (n) pick(n.r.id);
  });
  const type = h('select', {'aria-label':'Connection type'},
    ['related', 'supports', 'contradicts', 'question', 'research']
      .map(t => h('option', {value:t}, t)));
  const bar = h('div', {class:'ax-board-bar'},
    h('strong', null, `${nodes.length} of ${rows.length} pins`), choose);
  if (current && nodes.length > 1) {
    bar.append(h('label', null, `Link #${current.number} as `, type));
  }
  root.append(bar, h('p', {class:'ax-board-guide'},
    'Drag to move · Arrows to nudge · Shift for larger steps · Enter to select.',
    current && nodes.length > 1 ? ' Press + on another pin to connect.' : ''),
    h('div', {class:'ax-board-field'}, plot));

  function paint(n, pos) {
    for (const [el, suffix] of n.marks) {
      el.setAttribute('x' + suffix, `${pos[0] / 10}%`);
      el.setAttribute('y' + suffix, `${pos[1] / 10}%`);
    }
  }

  const list = h('ol', {class:'ax-board-links'});
  for (const e of visible) {
    const a = byId.get(e.from), b = byId.get(e.to);
    const suggested = e.type === 'suggested';
    const kind = suggested ? 'suggested · not evidence' : e.type;
    const caption = `#${a.number} → #${b.number} · ${kind}`;
    const thread = h('line', {class:suggested ? 'ax-board-guess' : 'ax-board-thread'},
      h('title', null, caption));
    a.marks.push([thread, '1']);
    b.marks.push([thread, '2']);
    plot.append(thread);
    list.append(h('li', null, h('strong', null, caption),
      ` — ${a.name} → ${b.name}`, e.why ? ` · ${e.why}` : ''));
  }
  root.append(h('details', {class:'ax-board-index'},
    h('summary', null, `Connections in view (${visible.length})`), list));
  if (visible.some(e => e.type === 'suggested')) {
    root.append(h('p', {class:'ax-board-guide'}, 'Dashed: suggested, not evidence.'));
  }

  function button(cls, label, action, ...children) {
    const g = h('g', {class:cls, tabindex:0, role:'button', 'aria-label':label},
      h('title', null, label), children);
    g.addEventListener('click', action);
    g.addEventListener('keydown', e => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      e.preventDefault();
      if (!e.repeat) action(e);
    });
    return g;
  }

  for (const n of [...nodes.filter(n => n !== current), ...(current ? [current] : [])]) {
    let drag = null, moved = false;
    const anchor = h('svg', {width:120, height:62, overflow:'visible'});
    const frame = h('g', {transform:'translate(-60 -31)'});
    const pin = button('ax-board-pin', `${n.label}. Arrow keys move this pin.`,
      e => { if (!moved || !e.detail) pick(n.r.id); },
      h('rect', {width:120, height:62, rx:4}),
      h('circle', {cx:12, cy:15, r:4}),
      h('text', {x:22, y:20, class:'ax-board-number'}, `#${n.number}`),
      h('svg', {x:7, y:30, width:106, height:26, overflow:'hidden'},
        h('text', {x:0, y:18}, n.name)));
    pin.setAttribute('aria-pressed', String(n === current));
    frame.append(pin);
    if (current && n !== current) {
      frame.append(button('ax-board-add',
        `Connect #${current.number} to ${n.label} using chosen type`,
        () => link(current.r.id, n.r.id, type.value),
        h('rect', {x:86, y:0, width:34, height:31, rx:4}),
        h('text', {x:103, y:23, 'text-anchor':'middle'}, '+')));
    }
    anchor.append(frame);
    plot.append(anchor);
    n.marks.push([anchor, '']);
    paint(n, n.pos);

    const shift = (dx, dy) => [dx, dy].map((d, i) =>
      Math.max(0, Math.min(1000, Math.round(n.pos[i] + d))));
    const save = p => {
      if (p.some((v, i) => v !== n.pos[i])) savePosition(n.r.id, p);
    };
    pin.addEventListener('keydown', e => {
      const d = {ArrowLeft:[-1,0], ArrowRight:[1,0],
        ArrowUp:[0,-1], ArrowDown:[0,1]}[e.key];
      if (!Array.isArray(d) || drag) return;
      e.preventDefault();
      const step = e.shiftKey ? 50 : 10;
      save(shift(d[0] * step, d[1] * step));
    });
    pin.addEventListener('pointerdown', e => {
      if (e.button !== 0 || !e.isPrimary || drag) return;
      const {width, height} = plot.getBoundingClientRect();
      if (!width || !height) return;
      moved = false;
      drag = {id:e.pointerId, x:e.clientX, y:e.clientY, width, height, pos:n.pos};
      pin.setPointerCapture(e.pointerId);
    });
    const move = e => {
      if (!drag || e.pointerId !== drag.id) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!moved && Math.hypot(dx, dy) < 4) return;
      moved = true;
      drag.pos = shift(dx * 1000 / drag.width, dy * 1000 / drag.height);
      paint(n, drag.pos);
    };
    pin.addEventListener('pointermove', move);
    pin.addEventListener('pointerup', e => {
      if (!drag || e.pointerId !== drag.id) return;
      move(e);
      const p = drag.pos;
      drag = null;
      if (moved) save(p);
    });
    const cancel = e => {
      if (!drag || e.pointerId !== drag.id) return;
      drag = null;
      moved = true;
      paint(n, n.pos);
    };
    pin.addEventListener('pointercancel', cancel);
    pin.addEventListener('lostpointercapture', cancel);
  }
  return root;
}
