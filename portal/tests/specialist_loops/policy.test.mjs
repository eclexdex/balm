import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../js/swarm/domstub.mjs';
installDom();
const { default: page } = await import('../../static/lanes/swarm/page.js');

test('held and released swarm results retain explicit unresolved non-probability policy', () => {
  for (const status of ['held', 'released']) {
    const root = document.createElement('div');
    const instance = Object.create(page);
    instance.root = root;
    instance.ctx = { nav() {}, api: async () => ({}) };
    instance.state = { runId: 'sr_synthetic', run: { id: 'sr_synthetic', status, question: 'Synthetic?',
      records: [], roster: [], claims: [{ text: 'Unverified model claim', agent: 'labs', stance: 'support',
        confidence: 1, cites: [], group: 0 }], groups: [], synthesis: null } };
    instance.renderRun();
    assert.match(root.textContent, /Not resolved — AI draft/);
    assert.match(root.textContent, /may share a model family/);
    assert.match(root.textContent, /not calibrated probabilities/);
    assert.match(root.textContent, /Release shares a draft, not a clinical conclusion/);
    assert.match(root.textContent, /model score 1\.00 \(not a probability\)/);
  }
});
