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
const buttons = (label) => {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'BUTTON' && (n.textContent || '') === label) out.push(n);
    for (const c of n.childNodes || []) walk(c);
  };
  walk(target);
  return out;
};
buttons('Anchor proofs')[0].click();
buttons('proof #12')[0].click();
await new Promise((r) => setTimeout(r, 20));
console.log('open:', (target.textContent || '').includes('Inclusion proof'));
const close = buttons('Close')[0];
console.log('close btn listeners:',
  close.listeners ? close.listeners.size : 'none');
close.dispatch('click');
console.log('closed:', !(target.textContent || '').includes('Inclusion proof'));
// locate surviving text
const hits = [];
const walk4 = (n) => {
  if (!n) return;
  if (n.nodeType === 3 && n.data && n.data.includes('Inclusion')) {
    const chain = [];
    for (let a = n; a; a = a.parentNode) {
      chain.unshift((a.tagName || 'txt')
        + (a.getAttribute && a.getAttribute('class')
           ? '.' + a.getAttribute('class').split(' ').join('.') : ''));
    }
    hits.push({ chain: chain.join('>'), data: n.data.slice(0, 60) });
  }
  for (const c of n.childNodes || []) walk4(c);
};
walk4(target);
console.log('hits:', hits);
console.log('body text has it too:',
  (typeof document !== 'undefined' && document.body)
    ? (document.body.textContent || '').includes('Inclusion proof') : 'n/a');
page.unmount();
