// CH6 tamper-log — Tamper-evident audit log (Step 9 "Keep watching").
// Renders EzraChain records (contract schema + GENESIS sentinel per ERRATA-1),
// recomputes hashes client-side with a pure-JS SHA-256 over Python-parity
// canonical JSON. No build step, no CDN, no npm. Zone: src/tamper-log.js only.
//
// Hash parity contract (MOCKS.md + ERRATA-1, mirrored from
// ~/balm-suite/l4-swarm/attending/chain.py):
//   record = {case_id, ts, event, payload, prev, hash}
//   hash   = sha256(json.dumps(record_without_hash, sort_keys=True, default=str))
//   first prev = literal "GENESIS"; subsequent prev = previous hash.
// Python json.dumps defaults: separators ", " and ": ", ensure_ascii=True
// (non-ASCII -> lowercase \uXXXX, astral -> surrogate pairs), keys sorted
// recursively by Unicode code point (NOT JS's UTF-16 code-unit order). We
// reproduce those bytes exactly for the JSON-native subset
// (null/boolean/integer/string/array/object) and explicitly flag anything we
// cannot represent with byte-parity (floats, bigint, NaN/Infinity/-0, values
// outside JSON) as "unsupported" rather than emit a misleading hash.

export const GENESIS = 'GENESIS';

// ---------------------------------------------------------------------------
// SHA-256 (pure JS, synchronous, identical in Node and browser). No crypto.*
// so the verify path has no async/CDN surface.
// ---------------------------------------------------------------------------

const K = [
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

const rotr = (x, n) => ((x >>> n) | (x << (32 - n))) >>> 0;

function utf8Encode(str) {
  const out = [];
  for (const ch of str) {
    const cp = ch.codePointAt(0);
    if (cp < 0x80) out.push(cp);
    else if (cp < 0x800) out.push(0xc0 | (cp >> 6), 0x80 | (cp & 0x3f));
    else if (cp < 0x10000) out.push(0xe0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
    else out.push(0xf0 | (cp >> 18), 0x80 | ((cp >> 12) & 0x3f), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
  }
  return out;
}

export function sha256Hex(message) {
  const bytes = typeof TextEncoder !== 'undefined'
    ? Array.from(new TextEncoder().encode(String(message)))
    : utf8Encode(String(message));

  const bitLenHi = Math.floor(bytes.length * 8 / 0x100000000);
  const bitLenLo = (bytes.length * 8) >>> 0;

  const padded = bytes.slice();
  padded.push(0x80);
  while (padded.length % 64 !== 56) padded.push(0);
  padded.push((bitLenHi >>> 24) & 0xff, (bitLenHi >>> 16) & 0xff, (bitLenHi >>> 8) & 0xff, bitLenHi & 0xff);
  padded.push((bitLenLo >>> 24) & 0xff, (bitLenLo >>> 16) & 0xff, (bitLenLo >>> 8) & 0xff, bitLenLo & 0xff);

  const H = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
  const w = new Array(64);

  for (let i = 0; i < padded.length; i += 64) {
    for (let t = 0; t < 16; t++) {
      w[t] = (padded[i + t * 4] << 24) | (padded[i + t * 4 + 1] << 16) | (padded[i + t * 4 + 2] << 8) | padded[i + t * 4 + 3];
    }
    for (let t = 16; t < 64; t++) {
      const s0 = rotr(w[t - 15], 7) ^ rotr(w[t - 15], 18) ^ (w[t - 15] >>> 3);
      const s1 = rotr(w[t - 2], 17) ^ rotr(w[t - 2], 19) ^ (w[t - 2] >>> 10);
      w[t] = (w[t - 16] + s0 + w[t - 7] + s1) >>> 0;
    }
    let a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
    for (let t = 0; t < 64; t++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + K[t] + w[t]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g; g = f; f = e; e = (d + temp1) >>> 0;
      d = c; c = b; b = a; a = (temp1 + temp2) >>> 0;
    }
    H[0] = (H[0] + a) >>> 0; H[1] = (H[1] + b) >>> 0; H[2] = (H[2] + c) >>> 0; H[3] = (H[3] + d) >>> 0;
    H[4] = (H[4] + e) >>> 0; H[5] = (H[5] + f) >>> 0; H[6] = (H[6] + g) >>> 0; H[7] = (H[7] + h) >>> 0;
  }

  return H.map((x) => x.toString(16).padStart(8, '0')).join('');
}

// ---------------------------------------------------------------------------
// Python-parity canonical JSON.
// ---------------------------------------------------------------------------

// Escape a string byte-for-byte like Python json.dumps(..., ensure_ascii=True):
// control chars use short escapes where Python does, non-ASCII -> lowercase
// \uXXXX, astral code points -> surrogate pairs.
export function pyEscape(str) {
  let out = '"';
  for (const ch of str) {
    const cp = ch.codePointAt(0);
    if (ch === '"') out += '\\"';
    else if (ch === '\\') out += '\\\\';
    else if (ch === '\b') out += '\\b';
    else if (ch === '\f') out += '\\f';
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (cp < 0x20) out += '\\u' + cp.toString(16).padStart(4, '0');
    else if (cp >= 0x7f && cp <= 0xffff) out += '\\u' + cp.toString(16).padStart(4, '0');
    else if (cp > 0xffff) {
      const sp = cp - 0x10000;
      const hi = 0xd800 + (sp >> 10);
      const lo = 0xdc00 + (sp & 0x3ff);
      out += '\\u' + hi.toString(16).padStart(4, '0') + '\\u' + lo.toString(16).padStart(4, '0');
    } else out += ch;
  }
  return out + '"';
}

// Python's json.dumps(sort_keys=True) orders keys by Unicode code point.
// JS Array.prototype.sort() orders by UTF-16 code unit, which agrees with
// code-point order for BMP-only keys but NOT for astral keys (an astral char is
// a surrogate pair in UTF-16, so e.g. U+1F600 sorts before U+FFFF). Sort by
// code point so astral/BMP key order matches Python exactly.
function codePointCompare(a, b) {
  const acp = Array.from(a, (c) => c.codePointAt(0));
  const bcp = Array.from(b, (c) => c.codePointAt(0));
  const n = Math.min(acp.length, bcp.length);
  for (let i = 0; i < n; i++) if (acp[i] !== bcp[i]) return acp[i] - bcp[i];
  return acp.length - bcp.length;
}

// Serialize a value with Python json.dumps(sort_keys=True, default=str, sep
// ", "/": ", ensure_ascii=True) parity. ctx.unsupported is set true when we
// meet a value we cannot represent with byte-parity (float, bigint, NaN/Inf,
// -0, unsafe integer, undefined/function/symbol). JSON-native integers,
// booleans, null, strings, arrays and objects are exact.
export function canonicalJson(value, ctx) {
  ctx = ctx || { unsupported: false };
  const t = typeof value;

  if (value === null) return 'null';
  if (value === undefined) { ctx.unsupported = true; return 'null'; }
  if (t === 'boolean') return value ? 'true' : 'false';
  if (t === 'bigint') { ctx.unsupported = true; return String(value); }
  if (t === 'function' || t === 'symbol') { ctx.unsupported = true; return 'null'; }

  if (t === 'number') {
    // -0, NaN, Infinity: no Python json parity.
    if (Object.is(value, -0) || !Number.isFinite(value)) { ctx.unsupported = true; return 'null'; }
    if (Number.isInteger(value)) {
      // Integers beyond 2^53 lose precision in JS numbers; refuse rather than
      // emit a hash Python could not reproduce.
      if (!Number.isSafeInteger(value)) { ctx.unsupported = true; return String(value); }
      return String(value);
    }
    // Non-integer floats: Python repr formatting (1.0, 1e+20, 1e-07, ...)
    // differs from JS String(); we cannot guarantee byte-parity. Disclose.
    // Integral-valued floats (e.g. 2.0) are a separate, un-detectable case:
    // JSON.parse collapses them to integer 2 before we ever see them, so a
    // Python payload that wrote 2.0 would recompute as 2 and could read as a
    // false "broken". Such values never originate from the chain file's
    // JSON-native subset; this viewer does not claim parity for them.
    ctx.unsupported = true;
    return String(value);
  }

  if (t === 'string') return pyEscape(value);

  if (Array.isArray(value)) {
    return '[' + value.map((v) => canonicalJson(v, ctx)).join(', ') + ']';
  }

  if (t === 'object') {
    const keys = Object.keys(value).sort(codePointCompare);
    return '{' + keys.map((k) => pyEscape(k) + ': ' + canonicalJson(value[k], ctx)).join(', ') + '}';
  }

  ctx.unsupported = true;
  return 'null';
}

// ---------------------------------------------------------------------------
// Hash + chain verification (pure; no DOM).
// ---------------------------------------------------------------------------

// The six canonical EzraChain keys, in sorted order, and a lowercase 64-hex
// digest shape (chain.py uses .hexdigest()).
const CANONICAL_KEYS = ['case_id', 'event', 'hash', 'payload', 'prev', 'ts'];
const HEX64 = /^[0-9a-f]{64}$/;

// Validate a record's exact six keys and their types. Returns an error string,
// or null when the record is well-formed. A record missing/adding a canonical
// key, or with a wrong-typed field, is malformed and must fail (not be hashed
// as if valid). prev is GENESIS or a 64-hex hash; hash is a 64-hex digest.
function validateRecord(rec) {
  if (rec == null || typeof rec !== 'object' || Array.isArray(rec)) return 'record-not-object';
  const keys = Object.keys(rec).sort();
  if (keys.length !== 6 || keys.some((k, i) => k !== CANONICAL_KEYS[i])) return 'record-keys';
  if (typeof rec.case_id !== 'string') return 'case_id-not-string';
  if (typeof rec.ts !== 'string') return 'ts-not-string';
  if (typeof rec.event !== 'string') return 'event-not-string';
  if (rec.payload == null || typeof rec.payload !== 'object' || Array.isArray(rec.payload)) return 'payload-not-object';
  if (typeof rec.prev !== 'string' || (rec.prev !== GENESIS && !HEX64.test(rec.prev))) return 'prev-invalid';
  if (typeof rec.hash !== 'string' || !HEX64.test(rec.hash)) return 'hash-invalid';
  return null;
}

// Recompute the hash of a single EzraChain record. Returns {hash, canonical,
// unsupported, error}. hash is null when the record is malformed (error set) or
// when we cannot compute with byte-parity (unsupported set).
export function hashRecord(rec) {
  const verr = validateRecord(rec);
  if (verr) {
    return { hash: null, canonical: null, unsupported: false, error: verr };
  }
  const ctx = { unsupported: false };
  const minusHash = {};
  for (const k of Object.keys(rec)) if (k !== 'hash') minusHash[k] = rec[k];
  const canonical = canonicalJson(minusHash, ctx);
  if (ctx.unsupported) {
    return { hash: null, canonical, unsupported: true, error: 'unsupported-value' };
  }
  return { hash: sha256Hex(canonical), canonical, unsupported: false, error: null };
}

// Verify a full chain. Returns {status, count, results[]}. status is
// 'empty' | 'ok' | 'broken' | 'unsupported'. A record is broken on a malformed
// shape, hash mismatch, or prev mismatch; 'unsupported' when a well-formed
// record contains a value that cannot be hashed with byte-parity (disclosed,
// never asserted as a wrong-hash "broken").
export function verifyChain(records) {
  const list = Array.isArray(records) ? records : [];
  const results = [];
  let broken = false;
  let unsupported = false;

  for (let i = 0; i < list.length; i++) {
    const rec = list[i];
    const hr = hashRecord(rec);
    const expectedPrev = i === 0 ? GENESIS : (list[i - 1] && list[i - 1].hash);
    const prevOk = !!rec && typeof rec === 'object' && rec.prev === expectedPrev;
    const hashOk = !hr.error && !hr.unsupported && hr.hash === (rec && rec.hash);
    const status = hr.error || hr.unsupported ? (hr.unsupported ? 'unsupported' : 'broken')
      : (prevOk && hashOk ? 'ok' : 'broken');
    if (status === 'broken') broken = true;
    if (status === 'unsupported') unsupported = true;
    results.push({
      index: i,
      event: rec && typeof rec === 'object' ? rec.event : null,
      ts: rec && typeof rec === 'object' ? rec.ts : null,
      claimed: rec && typeof rec === 'object' ? rec.hash : null,
      computed: hr.hash,
      prevOk,
      hashOk,
      unsupported: hr.unsupported,
      error: hr.error,
      status,
    });
  }

  const status = list.length === 0 ? 'empty' : broken ? 'broken' : unsupported ? 'unsupported' : 'ok';
  return { status, count: list.length, results };
}

// ---------------------------------------------------------------------------
// Module (render surface). Registers as 'tamper-log' on #tamper-mount.
// ---------------------------------------------------------------------------

function el(doc, tag, attrs, text) {
  const n = doc.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  if (text != null) n.textContent = text;
  return n;
}

const BADGE = {
  ok: { text: 'OK', cls: 'tl-badge tl-ok' },
  broken: { text: 'BROKEN', cls: 'tl-badge tl-broken' },
  unsupported: { text: 'UNSUPPORTED', cls: 'tl-badge tl-unsupported' },
  empty: { text: 'NO RECORDS', cls: 'tl-badge tl-unsupported' },
};

const module = {
  init(ctx) {
    // No fetch, no timers: audit records arrive via shared state (state.events).
    return Promise.resolve();
  },

  render(state, ctx) {
    const mount = ctx && ctx.mount;
    if (!mount) return;
    const doc = ctx.document || (typeof document !== 'undefined' ? document : null);
    if (!doc) return;

    mount.textContent = '';
    const records = Array.isArray(state.events) ? state.events : [];
    const isMock = !!(state && state.mockMode);

    // Scoped styles, contained to this mount only (per V4 notes). Selectors are
    // prefixed with #tamper-mount so they cannot leak into other surfaces.
    const style = el(doc, 'style', null, [
      '#tamper-mount .tl-wrap{font-family:var(--font-ui);color:var(--ink);}',
      '#tamper-mount .tl-h{display:flex;align-items:baseline;justify-content:space-between;gap:8px;margin:0 0 6px;}',
      '#tamper-mount .tl-title{margin:0;font-size:15px;}',
      '#tamper-mount .tl-sub{color:var(--muted);font-size:11px;}',
      '#tamper-mount .tl-row{display:grid;grid-template-columns:28px 1fr auto;gap:6px;padding:7px 8px;border-bottom:1px solid var(--line-subtle);font-size:12px;align-items:start;}',
      '#tamper-mount .tl-idx{color:var(--faint);font-family:var(--font-mono);}',
      '#tamper-mount .tl-event{font-weight:600;}',
      '#tamper-mount .tl-meta{color:var(--muted);font-family:var(--font-mono);font-size:10px;word-break:break-all;}',
      '#tamper-mount .tl-hash{font-family:var(--font-mono);color:var(--muted);font-size:10px;word-break:break-all;}',
      '#tamper-mount .tl-hash.tl-recomputed{color:var(--ink);}',
      '#tamper-mount .tl-hash.tl-bad{color:var(--fail-fg);}',
      '#tamper-mount .tl-badge{font-size:10px;font-weight:700;padding:2px 6px;border-radius:var(--r-pill);text-align:center;}',
      '#tamper-mount .tl-ok{color:var(--pass-fg);background:var(--pass-tint);}',
      '#tamper-mount .tl-broken{color:var(--fail-fg);background:var(--fail-tint);}',
      '#tamper-mount .tl-unsupported{color:var(--hold-fg);background:var(--hold-tint);}',
      '#tamper-mount .tl-verify{margin:8px 0;}',
      '#tamper-mount .tl-summary{font-size:12px;margin-top:6px;}',
      '#tamper-mount .tl-summary.tl-ok{color:var(--pass-fg);}',
      '#tamper-mount .tl-summary.tl-broken{color:var(--fail-fg);}',
      '#tamper-mount .tl-summary.tl-unsupported{color:var(--hold-fg);}',
      '#tamper-mount .tl-note{font-size:11px;color:var(--muted);margin-top:8px;}',
      '#tamper-mount .tl-sample{color:var(--hold-fg);background:var(--hold-tint);font-size:10px;font-weight:700;padding:1px 5px;border-radius:var(--r-pill);}',
    ].join(''));
    mount.appendChild(style);

    const wrap = el(doc, 'div', { class: 'tl-wrap' });

    const head = el(doc, 'div', { class: 'tl-h' });
    const title = el(doc, 'h3', { class: 'tl-title' }, 'Audit log');
    const sub = el(doc, 'span', { class: 'tl-sub' }, 'EzraChain · tamper-evident');
    head.appendChild(title);
    if (isMock) head.appendChild(el(doc, 'span', { class: 'tl-sample' }, 'SAMPLE'));
    head.appendChild(sub);
    wrap.appendChild(head);

    if (records.length === 0) {
      const empty = el(doc, 'p', { class: 'tl-sub' },
        isMock
          ? 'No sample audit records are available.'
          : 'No audit records are published. This runtime does not expose an events feed, so the tamper log is unavailable here — this does not mean no case ran.');
      wrap.appendChild(empty);
      mount.appendChild(wrap);
      return;
    }

    const rows = [];
    for (let i = 0; i < records.length; i++) {
      const rec = records[i];
      const ok = rec && typeof rec === 'object';
      const row = el(doc, 'div', { class: 'tl-row', 'data-row': String(i) });
      const idx = el(doc, 'span', { class: 'tl-idx' }, String(i + 1));
      const body = el(doc, 'div');
      const eventText = ok && typeof rec.event === 'string' ? rec.event : '(no event)';
      const prevText = ok
        ? (rec.prev === GENESIS ? 'GENESIS' : (rec.prev || '(none)').slice(0, 16) + (rec.prev && rec.prev.length > 16 ? '…' : ''))
        : '(none)';
      const hashText = ok
        ? (rec.hash || '(no hash)').slice(0, 24) + (rec.hash && rec.hash.length > 24 ? '…' : '')
        : '(no hash)';
      const event = el(doc, 'div', { class: 'tl-event' }, eventText);
      const meta = el(doc, 'div', { class: 'tl-meta' }, (ok && rec.ts ? rec.ts : '') + '  ·  prev ' + prevText);
      const hash = el(doc, 'div', { class: 'tl-hash' }, hashText);
      body.appendChild(event);
      body.appendChild(meta);
      body.appendChild(hash);
      const badgeCell = el(doc, 'span', { class: 'tl-badge', 'data-badge': String(i) }, '');
      row.appendChild(idx);
      row.appendChild(body);
      row.appendChild(badgeCell);
      wrap.appendChild(row);
      rows.push({ row, body, hash, badge: badgeCell, rec });
    }

    const btn = el(doc, 'button', { type: 'button', class: 'btn primary tl-verify' }, 'Verify integrity');
    wrap.appendChild(btn);

    const summary = el(doc, 'div', { class: 'tl-summary', role: 'status', 'aria-live': 'polite' });
    wrap.appendChild(summary);

    const note = el(doc, 'p', { class: 'tl-note' },
      'Integrity is recomputed in your browser with pure SHA-256 over the canonical record. A BROKEN row means the stored hash or chain link no longer matches the record contents.'
      + (isMock ? ' Sample data only — not a live audit trail.' : ''));
    wrap.appendChild(note);
    mount.appendChild(wrap);

    btn.addEventListener('click', () => {
      const result = verifyChain(records);
      for (const r of result.results) {
        const cell = rows[r.index];
        if (!cell) continue;
        const badge = BADGE[r.status] || BADGE.broken;
        cell.badge.textContent = badge.text;
        cell.badge.className = 'tl-badge ' + badge.cls.split(' ').slice(1).join(' ');
        cell.hash.textContent = r.computed ? ('✓ ' + r.computed.slice(0, 24) + (r.computed.length > 24 ? '…' : '')) : (r.error || 'cannot verify');
        cell.hash.className = r.status === 'broken' ? 'tl-hash tl-recomputed tl-bad' : (r.status === 'ok' ? 'tl-hash tl-recomputed' : 'tl-hash');
      }
      const summaryBadge = BADGE[result.status] || BADGE.broken;
      summary.textContent = result.status === 'ok'
        ? `Integrity verified — ${result.count} record${result.count === 1 ? '' : 's'}, all hashes and chain links match.`
        : result.status === 'broken'
          ? `BROKEN — one or more records failed hash or chain-link verification.`
          : result.status === 'unsupported'
            ? `Could not fully verify — a record contains a value this browser cannot hash with byte-parity.`
            : `No records to verify.`;
      summary.className = 'tl-summary tl-' + result.status;
    });
  },

  destroy(ctx) {
    if (ctx && ctx.mount) ctx.mount.textContent = '';
  },
};

export default module;
export { module };

if (typeof window !== 'undefined' && window.BALMHooks) window.BALMHooks.register('tamper-log', module);
