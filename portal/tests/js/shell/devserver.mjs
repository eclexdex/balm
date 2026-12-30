/* BALM dev preview server — serves ROOT/static plus mock JSON for every API the shell
 * uses. Run:  node tests/js/shell/devserver.mjs   (binds 127.0.0.1:18802, Ctrl-C stops)
 * Synthetic data only. */
import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { networkInterfaces } from 'node:os';

const ROOT = join(fileURLToPath(import.meta.url), '..', '..', '..', '..'); // tests/js/shell -> ROOT
const STATIC_DIR = join(ROOT, 'static');
const PORT = Number(process.env.BALM_DEV_PORT || 18802);
const HOST = '127.0.0.1';

const MIME = { '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8', '.html': 'text/html; charset=utf-8', '.svg': 'image/svg+xml', '.json': 'application/json', '.txt': 'text/plain; charset=utf-8', '.png': 'image/png' };

/* ---------------- synthetic fixtures ---------------- */

const NOW = () => new Date();
const iso = (minAgo) => new Date(Date.now() - minAgo * 60000).toISOString();

const MOCK_QR = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 21 21" width="180" height="180"><rect width="21" height="21" fill="#fff"/>${(() => {
  let cells = '';
  for (let y = 0; y < 21; y++) for (let x = 0; x < 21; x++) {
    const corner = (x < 7 && y < 7) || (x > 13 && y < 7) || (x < 7 && y > 13);
    const on = corner ? ((x % 6 === 0 || y % 6 === 0 || (x > 1 && x < 5 && y > 1 && y < 5) || (x > 15 && y > 1 && y < 5 && x < 19) || (x > 1 && x < 5 && y > 15 && y < 19)) && !(x === 5 && y === 5)) : ((x * 7 + y * 13 + x * y) % 3 === 0);
    if (on) cells += `<rect x="${x}" y="${y}" width="1" height="1" fill="#000"/>`;
  }
  return cells;
})()}</svg>`;

const CARDS = [
  {
    kind: 'imaging', title: 'Imaging Review', href: '/app/imaging',
    rows: [
      { label: 'Studies', value: '3' },
      { label: 'Latest', value: 'Chest CT, Oct 12', hint: 'synthetic record' },
      { label: 'AI drafts', value: '2 awaiting review' },
      { label: 'Concordance', value: '1 agreement pending' },
    ],
    badge: { text: 'new read', tone: 'run' },
    source: 'balm imaging lane', as_of: iso(95), stale: false, error: null,
  },
  {
    kind: 'labs', title: 'Labs', href: '/app/labs',
    rows: [
      { label: 'Panels', value: '12' },
      { label: 'Out of range', value: '2', hint: 'LDL high, A1c borderline' },
      { label: 'Needs confirm', value: '1 extraction' },
    ],
    badge: { text: '2 flagged', tone: 'hold' },
    source: 'balm labs lane', as_of: iso(60 * 26), stale: false, error: null,
  },
  {
    kind: 'genomics', title: 'DNA/RNA', href: '/app/genomics',
    rows: [
      { label: 'Variants', value: '4,102' },
      { label: 'Pharmacogenomics', value: 'CYP2C19 *1/*2 — IM' },
      { label: 'ClinVar-style', value: '1 VUS watch' },
    ],
    badge: { text: 'stable', tone: 'pass' },
    source: 'balm genomics lane', as_of: iso(60 * 24 * 9), stale: true, error: null,
  },
  {
    kind: 'swarm', title: 'Review swarm', href: '/app/swarm',
    rows: [
      { label: 'Runs', value: '5' },
      { label: 'Held results', value: '1 awaiting your release' },
      { label: 'Last question', value: '“Trend since March?”' },
    ],
    badge: { text: 'held', tone: 'hold' },
    source: 'balm swarm lane', as_of: iso(60 * 3), stale: false, error: null,
  },
  {
    kind: 'timeline', title: 'Timeline', href: '/app/timeline',
    rows: [
      { label: 'Events', value: '217' },
      { label: 'Anchored', value: 'all (merkle root hourly)' },
    ],
    source: 'balm timeline lane', as_of: iso(35), stale: false, error: null,
  },
  {
    kind: 'account', title: 'Account & audit', href: '/app/account',
    rows: [
      { label: 'Who touched my data', value: 'you + 0 others' },
      { label: 'Proofs', value: '217 anchored events' },
      { label: 'Export', value: 'never run' },
    ],
    badge: { text: 'ok', tone: 'pass' },
    source: 'balm account lane', as_of: iso(10), stale: false, error: null,
  },
  {
    kind: 'broken-example', title: 'Unavailable card (mock)', href: '/app/broken-example',
    rows: [],
    source: 'a lane that is down (mock)', as_of: iso(600), stale: false, error: 'unavailable',
  },
];

const CATALOG = { offered: ['imaging', 'labs', 'genomics', 'swarm', 'timeline', 'account'] };

let savedLayout = null; // kinds array once PUT

/* ---------------- server ---------------- */

function json(res, status, body) {
  const text = JSON.stringify(body);
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
  res.end(text);
}
function ok(res, data) { json(res, 200, { ok: true, data }); }
function err(res, status, code, message) { json(res, status, { ok: false, error: { code, message } }); }

async function readBody(req) {
  let data = '';
  for await (const chunk of req) data += chunk;
  try { return JSON.parse(data); } catch { return {}; }
}

async function serveStatic(req, res, urlPath) {
  const rel = normalize(urlPath).split('?')[0].replace(/^\/static\/+/, '').replace(/^\/+/, '');
  const file = join(STATIC_DIR, rel);
  if (!file.startsWith(STATIC_DIR + sep) && file !== STATIC_DIR) { err(res, 404, 'not_found', 'no such file'); return; }
  try {
    const st = await stat(file);
    if (!st.isFile()) throw new Error('not a file');
    const buf = await readFile(file);
    res.writeHead(200, { 'Content-Type': MIME[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' });
    res.end(buf);
  } catch { err(res, 404, 'not_found', `no such file: ${urlPath}`); }
}

export function startServer(port = PORT, host = HOST) {
  const server = http.createServer(async (req, res) => {
    const u = new URL(req.url, `http://${host}:${port}`);
    const p = u.pathname;
    try {
      if (p.startsWith('/api/')) {
        // mock auth: everything but login needs no cookie; CSRF header accepted, not enforced
        if (req.method === 'GET' && p === '/api/auth/session') {
          ok(res, { user: { id: 'u_synthetic_1', email: 'ava.synthetic@example.test', display_name: 'Ava Synthetic', role: 'member' }, csrf: 'mock-csrf-token', expires: new Date(Date.now() + 30 * 60000).toISOString() });
        } else if (req.method === 'POST' && p === '/api/auth/login') {
          const body = await readBody(req);
          if (!body.email || !body.password) err(res, 400, 'bad_request', 'email and password required');
          else if (body.email === 'first@example.test') ok(res, { step: 'enroll', challenge: 'mock-challenge-enroll', qr_svg: MOCK_QR, secret: 'JBSWY3DPEHPK3PXP' });
          else ok(res, { step: 'totp', challenge: 'mock-challenge-totp' });
        } else if (req.method === 'POST' && p === '/api/auth/totp') {
          const body = await readBody(req);
          if (body.challenge === 'mock-challenge-enroll' || /0{6}|123456/.test(String(body.code || ''))) {
            ok(res, { recovery_codes: ['SYN-7K4Q-2M9W', 'SYN-3F8D-6T1Z', 'SYN-9P2K-4R7X', 'SYN-5N8C-2V3B'] });
          } else if (String(body.code || '').length >= 6) ok(res, { user: { id: 'u_synthetic_1', display_name: 'Ava Synthetic', role: 'member' } });
          else err(res, 401, 'code_rejected', 'invalid code'); // as the real server: a wrong code keeps the challenge
        } else if (req.method === 'POST' && p === '/api/auth/invite/accept') {
          const body = await readBody(req);
          if (!body.token) err(res, 400, 'bad_request', 'token required');
          else ok(res, { step: 'enroll', challenge: 'mock-challenge-enroll', qr_svg: MOCK_QR, secret: 'JBSWY3DPEHPK3PXP' });
        } else if (req.method === 'GET' && /^\/api\/auth\/invite\/[A-Za-z0-9_-]+$/.test(p)) {
          // LOOK-FIX2 mock of the proposed CORE peek endpoint (F-UX-2)
          ok(res, { email: 'new.member@example.test', role: 'member' });
        } else if (req.method === 'POST' && p === '/api/auth/logout') {
          ok(res, { bye: true });
        } else if (req.method === 'GET' && p === '/api/home/cards') {
          const cards = savedLayout ? savedLayout.map((k) => CARDS.find((c) => c.kind === k)).filter(Boolean) : CARDS;
          ok(res, { cards });
        } else if (req.method === 'GET' && p === '/api/home/catalog') {
          ok(res, CATALOG);
        } else if (req.method === 'PUT' && p === '/api/home/layout') {
          const body = await readBody(req);
          const kinds = Array.isArray(body.kinds) ? body.kinds.filter((k) => typeof k === 'string') : null;
          if (!kinds) err(res, 400, 'bad_request', 'kinds array required');
          else if (kinds.length > 12) err(res, 400, 'bad_request', 'too many cards (max 12)');
          else { savedLayout = kinds; ok(res, { kinds }); }
        } else {
          err(res, 404, 'not_found', `no mock for ${req.method} ${p}`);
        }
        return;
      }
      if (p.startsWith('/static/')) { await serveStatic(req, res, p); return; }
      // pages
      if (p === '/login') { await serveStatic(req, res, '/static/shell/login.html'); return; }
      if (p.startsWith('/invite/')) { await serveStatic(req, res, '/static/shell/login.html'); return; }
      if (p === '/' || p === '/home' || p === '/admin' || p.startsWith('/app/')) { await serveStatic(req, res, '/static/shell/app.html'); return; }
      err(res, 404, 'not_found', 'no such page');
    } catch (e) {
      err(res, 500, 'internal', String(e && e.message ? e.message : e));
    }
  });
  return new Promise((resolve) => {
    server.listen(port, host, () => resolve(server));
  });
}

const isMain = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isMain) {
  startServer().then((server) => {
    const a = server.address();
    console.log(`BALM dev preview on http://${a.address}:${a.port}  (static + mock APIs; synthetic data only)`);
    console.log('Try: /home  /login  /invite/AAAA12345678  — Ctrl-C to stop.');
    const shutdown = () => server.close(() => process.exit(0));
    process.on('SIGINT', shutdown);
    process.on('SIGTERM', shutdown);
  });
}
