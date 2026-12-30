import {h} from '../../kit/balm.js';

export function drawMap(rows, echo, active, onPick) {
  const total = rows.length;
  if (!total) return h('p', {class: 'bc-sky'}, '0 mentions in view.');
  const groups = echo.groups;
  const chosen = groups.find(g => g.members.includes(active));
  const first = kind => groups.find(g => g.kind === kind);
  const sizes = new Map();
  const limit = 12;
  let room = limit;

  // Keep exact pairs together, then distribute remaining space across groups.
  for (const g of new Set([chosen, first('exact'), first('single'), ...groups])) {
    if (!g) continue;
    const n = Math.min(2, g.members.length);
    if (n <= room) {
      sizes.set(g, n);
      room -= n;
    }
  }
  for (let n = 3; room && n <= total; n++) {
    for (const g of groups) {
      if (!room || !sizes.has(g) || g.members.length < n) continue;
      sizes.set(g, n);
      room--;
    }
  }

  const count = limit - room;
  const viewBox = count === 1 ? '-86 -55 300 110'
    : count === 2 ? '-150 -54 300 156' : '-150 -150 300 300';
  const wires = h('g', {'aria-hidden': 'true'});
  const pins = [];
  const point = (r, a) => [r * Math.cos(a), r * Math.sin(a)];
  const ring = 72;
  const edge = (d, guide, lit) => wires.append(h('path', {
    d, class: `bc-ray${guide ? ' bc-guide' : ''}${lit ? ' bc-lit' : ''}`
  }));
  const spoke = (a, r, s, guide, lit) =>
    edge(`M${point(r, a)} L${point(s, a)}`, guide, lit);
  const arc = (a, b, lit) => {
    if (Math.abs(a - b) < 0.00001) return;
    const flags = `${Math.abs(b - a) > Math.PI ? 1 : 0} ${b > a ? 1 : 0}`;
    edge(`M${point(ring, a)} A${ring} ${ring} 0 ${flags} ${point(ring, b)}`, false, lit);
  };

  function pin(i, r, a, g) {
    const detail = g.kind === 'exact'
      ? `Matching passage in ${g.documents} records.`
      : 'Not grouped across records.';
    const node = h('g', {
      class: g===chosen && g.kind==='exact' && i!==active ? 'bc-pin bc-sibling' : 'bc-pin', role: 'button', tabindex: '0',
      transform: `translate(${point(r, a)})`,
      'aria-current': String(i === active),
      'aria-label': `Open mention ${i + 1} of ${total}. ${detail}`
    },
      h('circle', {class: 'bc-hit', r: 22}),
      h('circle', {class: 'bc-orbit', r: 19}),
      h('circle', {class: 'bc-pearl', r: 16}),
      h('text', {y: 5, 'text-anchor': 'middle'}, String(i + 1))
    );
    node.addEventListener('click', () => onPick(i));
    node.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      if (!event.repeat) onPick(i);
    });
    return node;
  }

  // Disjoint angular sectors keep each wording group's branches together.
  const pitch = 2 * Math.PI / (count + 0.3 * sizes.size);
  let slot = 0.65;
  for (const g of groups) {
    const n = sizes.get(g);
    if (!n) continue;
    const ids = g.members.slice(0, n);
    if (g === chosen && !ids.includes(active)) ids[n - 1] = active;
    const exact = g.kind === 'exact';
    const start = count === 1 ? 0 : slot * pitch - Math.PI / 2;
    const end = start + (n - 1) * pitch;
    const mid = (start + end) / 2;
    spoke(mid, 26, ring, true, g === chosen);
    if (exact) arc(start, end, false);
    ids.forEach((i, j) => {
      const a = start + j * pitch;
      const r = 120 + 6 * Math.cos(3 * a + 0.35);
      if (exact && i === active) arc(mid, a, true);
      spoke(a, ring, r, !exact, i === active);
      pins.push(pin(i, r, a, g));
    });
    wires.append(h('circle', {
      transform: `translate(${point(ring, mid)})`, r: exact ? 5 : 3.5,
      class: `bc-hub${exact ? ' bc-shared' : ''}${g === chosen ? ' bc-lit' : ''}`
    }));
    slot += n + 0.3;
  }
  wires.append(
    h('circle', {class: 'bc-corona', r: 26}),
    h('circle', {class: 'bc-sun', r: 20}),
    h('path', {class: 'bc-star', d: 'M0 -15 Q2 -2 13 0 Q2 2 0 15 Q-2 2 -13 0 Q-2 -2 0 -15Z'}),
    h('circle', {class: 'bc-glint', r: 2.5})
  );

  return h('figure', {class: 'bc-sky'},
    h('svg', {
      viewBox, role: 'group',
      'aria-label': 'Mentions around the search term. Solid branches join matching passages. Dotted lines are layout guides. Choose a number to open its passage.'
    }, wires, ...pins),
    h('figcaption', {class: 'bc-sky-key'},
      h('strong', null, `${count} of ${total} ${total === 1 ? 'mention' : 'mentions'} in view`),
      h('span', {class: 'bc-key-line'}, 'Matching passage'),
      h('span', {class: 'bc-key-line bc-key-guide'}, 'Layout guide')
    )
  );
}
