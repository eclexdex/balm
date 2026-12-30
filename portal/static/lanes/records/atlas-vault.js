function validDay(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function clause(raw) {
  const op = raw.match(/^(tag|in|type|before|after|is):/);
  const value = raw.slice(op ? op[0].length : 0).replaceAll('"', '');
  if (!value) return () => false;
  const same = text => text.toLowerCase() === value;
  switch (op?.[1]) {
    case 'tag': return r => r.tags.some(same);
    case 'type': return r => same(r.category) || same(r.kind);
    case 'in': return r => r.collections.some(p => same(p) || p.toLowerCase().startsWith(value + '/'));
    case 'before':
    case 'after':
      if (!validDay(value)) return () => false;
      return r => r.date !== '' && (op[1] === 'before' ? r.date < value : r.date > value);
    case 'is':
      if (value === 'favorite') return r => r.favorite;
      if (value === 'review') return r => r.review;
      if (value === 'inbox') return r => r.collections.length === 0;
      if (value === 'unlinked') return r => r.links.length === 0;
      return () => false;
  }
  return r => [r.title, r.note, r.category, r.kind, r.date, ...r.tags, ...r.collections]
    .some(field => field.toLowerCase().includes(value));
}

export function filterRows(rows, query = '') {
  const text = query.trim().toLowerCase()
    .replace(/^(?:show(?:\s+me)?|find|list)\s+/, '')
    .replace(/^(?:all|everything)\s+/, '')
    .replace(/^(?:my\s+)?(?:documents?|files?|records?|reports?)\s+(?=(?:about|needs?|needing|since)\s)/, '')
    .replace(/^about\s+/, '')
    .replace(/^(?:needs?|needing)\s+review(?=\s|$)/, 'is:review');
  const tokens = text.match(/(?:[^\s"]+|"[^"]*"?)+/g) ?? [];
  const checks = [];
  for (let i = 0; i < tokens.length; i++) {
    const term = tokens[i], next = tokens[i + 1] ?? '';
    if (term === 'since' && (/^\d{4}$/.test(next) || validDay(next))) {
      const start = next.length === 4 ? next + '-01-01' : next;
      checks.push(r => r.date !== '' && r.date >= start);
      i++;
    } else if (/^(?:imaging|labs?|laboratory)$/.test(term) && /^reports?$/.test(next)) {
      const family = term === 'imaging' ? /\b(?:imaging|images?)\b/i : /\b(?:labs?|laborator(?:y|ies))\b/i;
      checks.push(r => [r.category, r.kind, r.title, ...r.tags].some(field => family.test(field)));
      i++;
    } else {
      const negative = term.startsWith('-') && term.length > 1;
      const check = clause(negative ? term.slice(1) : term);
      checks.push(negative ? r => !check(r) : check);
    }
  }
  return rows.filter(r => checks.every(check => check(r)));
}

export function folders(rows) {
  const members = new Map();
  for (const row of rows) {
    for (const collection of row.collections) {
      let path = '';
      for (const part of collection.split('/').filter(Boolean)) {
        path = path ? path + '/' + part : part;
        if (!members.has(path)) members.set(path, new Set());
        members.get(path).add(row.id);
      }
    }
  }
  return [...members.keys()].sort().map(path => ({ path, count: members.get(path).size }));
}

export function wikilinks(rows) {
  const titles = new Map();
  const external = /^(?:[a-z][a-z\d+.-]*:\S|(?:https?|javascript|data|file):|[\\/]{2}|www\.)/i;
  for (const row of rows) {
    if (!row.title.trim() || external.test(row.title.trim())) continue;
    titles.set(row.title, titles.has(row.title) ? null : row);
  }
  const edges = [];
  for (const row of rows) {
    const seen = new Set([row.id]);
    for (const [, title] of row.note.matchAll(/\[\[([^\[\]\r\n]+)\]\]/g)) {
      const target = titles.get(title);
      if (!target || seen.has(target.id)) continue;
      seen.add(target.id);
      edges.push({ from: row.id, to: target.id, type: 'wiki', why: 'Written reference' });
    }
  }
  return edges;
}
