import { installDom, StubNode } from '../kit/domstub.mjs';
import { h, ui } from '../../../static/kit/balm.js';

installDom();
const page = (await import('../../../static/lanes/proof/page.js')).default;

const AUDIT = { events: [], has_more: false, next_before: null,
  chain: { ok: true, checked: 0, links: 0, gaps: 0, first_bad_seq: null }, total: 0 };
const ANCHORS = { available: true, mode: 'prepare', dev_mode: true, my_events: 1,
  covered: 1, pending: 0, checkpoints: [{ id: 1, from_seq: 1, to_seq: 5,
  root_hex: 'f'.repeat(64), payload_hex: 'ab'.repeat(45), mode: 'prepare',
  status: 'prepared', txid: null, created: '2026-11-07T02:00:00Z',
  my_events: 1, my_first_seq: 12, my_last_seq: 12, my_provable_seqs: [12] }] };
const api = async (p) => {
  if (p.startsWith('/api/proof/audit')) return AUDIT;
  if (p === '/api/proof/anchors') return ANCHORS;
  if (p === '/api/proof/records') return { records: [], count: 0 };
  if (p === '/api/proof/packs') return { packs: [], count: 0 };
  if (p === '/api/proof/proof/12') return { seq: 12, verify_instructions: 'x' };
  throw new Error('nope ' + p);
};
const ctx = { api, h, ui, user: { id: 'u1', role: 'member' }, route: '', params: {}, nav() {} };
const target = new StubNode('div');
await page.mount(target, ctx);
const findButtons = (root, label) => {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'BUTTON' && (n.textContent || '') === label) out.push(n);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(root);
  return out;
};
findButtons(target, 'Anchor proofs')[0].click();
const pb = findButtons(target, 'proof #12');
console.log('proof buttons:', pb.length);
pb[0].click();
await new Promise((r) => setTimeout(r, 20));
console.log('after fetch, Close buttons:', findButtons(target, 'Close').length);
console.log('has proof text:', (target.textContent || '').includes('Inclusion proof'));
findButtons(target, 'Close')[0].click();
await new Promise((r) => setTimeout(r, 5));
console.log('after close, has proof text:', (target.textContent || '').includes('Inclusion proof'));
page.unmount();
const dump = (n, d = 0) => {
  if (!n || d > 3) return;
  const t = (n.textContent || '').slice(0, 40);
  console.log(' '.repeat(d) + (n.tagName || 'text') + ' :: ' + t);
  for (const c of n.childNodes || []) dump(c, d + 1);
};
console.log('--- tree after close ---');
dump(target);
console.log('=== second round ===');
findButtons(target, 'proof #12')[0].click();
await new Promise((r) => setTimeout(r, 20));
console.log('proof open:', (target.textContent || '').includes('Inclusion proof'));
const cb2 = findButtons(target, 'Close')[0];
console.log('close listeners:', (cb2.listeners || new Map()).size);
cb2.dispatch('click');
console.log('immediately after close:', (target.textContent || '').includes('Inclusion proof'));
console.log('=== third round ===');
const origDispatch = cb2.dispatch.bind(cb2);
// find current close button again (fresh render)
const cb3 = findButtons(target, 'Close')[0];
console.log('cb3 === cb2:', cb3 === cb2, 'listeners:', cb3.listeners ? [...cb3.listeners.keys()] : null);
try {
  cb3.dispatch('click');
} catch (e) { console.log('dispatch threw:', e.message); }
console.log('after:', (target.textContent || '').includes('Inclusion proof'));
console.log('=== fourth round: locate the text ===');
const where = [];
const walk4 = (n, path) => {
  if (!n) return;
  if (n.nodeType === 3 && n.data && n.data.includes('Inclusion proof')) {
    const chain = [];
    for (let a = n; a; a = a.parentNode) chain.unshift(a.tagName || 'text');
    where.push({ data: n.data.slice(0, 40), chain: chain.join('>') });
  }
  for (const c of n.childNodes || []) walk4(c, path);
};
walk4(target, []);
console.log(JSON.stringify(where, null, 1));
