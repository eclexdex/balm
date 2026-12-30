const rules = [
  ['Imaging', /\b(?:imaging|radiology|dicom|dcm|mri|ct|x ray|xray|ultrasound|mammogram|sonogram)\b/],
  ['Labs', /\b(?:labs?|laboratory|cbc|cmp|bmp|blood ?work|blood test|lipid panel|metabolic panel|urinalysis)\b/],
  ['Pathology', /\b(?:pathology|histology|biopsy|cytology)\b/],
  ['Visits', /\b(?:visits?|appointments?|encounter|consultation|discharge summary|avs)\b/],
  ['Medications', /\b(?:medications?|prescriptions?|pharmacy|refills?|rx)\b/],
  ['Insurance', /\b(?:insurance|claims?|eob|explanation of benefits)\b/],
  ['Research', /\b(?:research|preprint|journal article|clinical trial|pubmed|literature review)\b/],
  ['Letters', /\b(?:letters?|correspondence|referral)\b/],
  ['Vaccines', /\b(?:vaccines?|vaccinations?|immuni[sz]ations?)\b/],
  ['Notes', /\b(?:notes?|diary|memo|journal entry)\b/]
];

const clean = s => s.normalize('NFKC').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
const uncertain = /\b(?:ambiguous|unknown|unclear|uncertain|unsure|maybe|possibly|possible|mixed|misc|or|vs|versus|not|unidentified|untitled)\b/;
export function suggest({ title = '', kind = '' }) {
  const name = clean(title).replace(/\bvisit notes?\b/g, 'visit'), family = clean(kind);
  if (/[?？]/.test(title) || uncertain.test(name)) return null;
  const hits = rules.filter(([, rx]) => rx.test(name) || rx.test(family));
  if (hits.length !== 1) return null;
  const [category, rx] = hits[0];
  const match = rx.exec(name);
  const cue = (match || rx.exec(family))[0];
  return { category, why: `${match ? 'Title' : 'File kind'} contains “${cue}”.`, tags: [cue] };
}

const noise = new Set((
  'the and for from with this that these those are was were has had have been being into ' +
  'you your their our not but can could would should may about also all any some more ' +
  'there here when what how out over after before please see follow review new date ' +
  'file files document documents record records report reports patient health medical ' +
  'note notes results result test tests lab labs visit scan page pages copy final draft ' +
  'untitled unknown pdf jpg jpeg png doc docx txt html http https www com'
).split(' '));

function terms(row) {
  const words = new Map();
  function add(text, weight, limit) {
    for (const w of text.slice(0, 4096).toLowerCase().match(/[\p{L}\p{N}]+/gu) || []) {
      if (words.size >= limit) break;
      if (/^\p{L}[\p{L}\p{N}]{2,31}$/u.test(w) && !noise.has(w) && !words.has(w)) words.set(w, weight);
    }
  }
  add(row.tags.slice(0, 16).join(' '), 4, 16);
  add(row.title, 3, 32);
  add(row.note, 1, 64);
  return words;
}

export function connections(rows, edges = []) {
  const docs = new Map(), index = new Map(), best = [];
  const sorted = [...rows].sort((a, b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
  for (const r of sorted) {
    const words = terms(r);
    docs.set(r.id, { id: r.id, words, blocked: new Set(r.links.map(l => l.to)), degree: 0 });
    for (const w of words.keys()) {
      if (!index.has(w)) index.set(w, { df: 0, tail: [] });
      index.get(w).df++;
    }
  }
  for (const { from, to } of edges) docs.get(from)?.blocked.add(to);

  const rank = (x, y) => y.score - x.score;
  for (const b of docs.values()) {
    const scores = new Map();
    for (const [w, bw] of b.words) {
      const { df, tail } = index.get(w);
      if (df < 2) continue;
      const idf = 1 + Math.log(docs.size / df);
      for (const a of tail) {
        if (a.blocked.has(b.id) || b.blocked.has(a.id)) continue;
        let hit = scores.get(a);
        if (!hit) {
          hit = { a, b, score: 0, count: 0, labels: [] };
          scores.set(a, hit);
        }
        const aw = a.words.get(w);
        hit.score += Math.sqrt(aw * bw) * idf;
        hit.count++;
        if (aw > 1 && bw > 1 && hit.labels.length < 2) hit.labels.push(w);
      }
      tail.push(b);
      if (tail.length > 12) tail.shift();
    }
    best.push(...[...scores.values()].filter(h => h.count >= 2).sort(rank).slice(0, 4));
  }

  const result = [];
  for (const { a, b, count, labels } of best.sort(rank)) {
    if (a.degree >= 3 || b.degree >= 3) continue;
    a.degree++; b.degree++;
    const detail = labels.length ? ` including ${labels.join(', ')}` : ' involving notes';
    const why = `${count} shared terms${detail}. Text similarity only.`;
    result.push({ from: a.id, to: b.id, type: 'suggested', why });
    if (result.length === 256) break;
  }
  return result;
}
