/* Shared fixtures + adversarial pure-reducer checks; no DOM/browser claims. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import * as op from '../../static/shell/onboard_script.js';

const clone = (x) => JSON.parse(JSON.stringify(x));
const dir = new URL('../fixtures/onboard/', import.meta.url);
const fixtures = readdirSync(dir).filter((n) => n.endsWith('.json')).sort().map((n) => JSON.parse(readFileSync(new URL(n, dir), 'utf8')));
function stepStates() {
  let st = op.start();
  const states = {};
  for (const row of fixtures.find((f) => f.name.startsWith('cancer fear')).events) {
    states[st.step] = st;
    st = op.transition(st, row.send);
  }
  return states;
}

// Used by Python for exact JSON state, question, serialization and validator parity.
if (process.argv.includes('--bridge')) {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  process.stdout.write(JSON.stringify({
    pairs: input.pairs.map(({ state, event }) => op.transition(state, event)),
    profiles: input.profiles.map((p) => op.profile_errors(p)),
    samples: input.samples.map((s) => ({ question: op.question(s), serial: op.serialize(s.profile), local_serial: op.serialize(s.profile, { include_local: true }) })),
    opening: op.OPENING, closing: op.CLOSING,
  }));
} else {
  for (const f of fixtures) test(`shared fixture: ${f.name}`, () => {
    let st = op.start();
    for (const row of f.events) {
      assert.equal(st.step, row.at);
      const q = op.question(st);
      assert.equal(q.skippable, true);
      assert.equal((q.text.match(/\?/g) || []).length, 1);
      const before = clone(st), event = clone(row.send), old = st;
      st = op.transition(st, event);
      assert.deepEqual(old, before);
      assert.deepEqual(event, row.send);
      assert.deepEqual(op.profile_errors(st.profile, { allow_local: true }), []);
      const outcome = row.outcome || (event.type === 'skip' ? 'skipped' : 'answered');
      assert.equal(st.outcome, outcome);
      assert.ok(st.ack);
      if (outcome === 'unclear') { assert.equal(st.step, before.step); assert.deepEqual(st.profile, before.profile); }
      if (row.next) assert.equal(st.step, row.next);
    }
    assert.equal(st.step, 'done');
    assert.equal(st.pending_due, null);
    assert.equal(op.question(st), null);
    assert.deepEqual(op.to_shareable(st.profile), f.expected_profile);
    assert.deepEqual(op.deserialize(op.serialize(st.profile)), f.expected_profile);
    assert.deepEqual(op.transition(st, { type: 'answer', text: 'SYN-extra' }), st);
    if (f.focus_prefix) assert.deepEqual(st.profile.focus_cards.slice(0, f.focus_prefix.length), f.focus_prefix);
    for (const marker of f.absent || []) {
      assert.equal(op.serialize(st.profile).includes(marker), false);
      assert.equal(op.serialize(st.profile, { include_local: true }).includes(marker), true);
    }
  });

  for (const step of op.STEPS) test(`opt out of ${step} without mutation`, () => {
    const st = stepStates()[step], saved = clone(st);
    const out = op.transition(st, { type: 'skip' });
    assert.notEqual(out.step, step);
    assert.equal(out.outcome, 'skipped');
    assert.deepEqual(st, saved);
    out.profile.conditions.push('another note');
    assert.deepEqual(st, saved);
  });

  for (const level of [4, 5, 6, 7, 8, 9, 10, 11, 12]) test(`schema accepts grade ${level}`, () => {
    const p = op.blank_profile(); p.comfort.reading_level = level;
    assert.deepEqual(op.profile_errors(p), []);
  });
  for (const level of [null, true, false, 4.5, -1, 3, 13, '4', [], {}, Infinity, NaN]) test(`schema rejects grade ${JSON.stringify(level)} (${typeof level})`, () => {
    const p = op.blank_profile(); p.comfort.reading_level = level;
    assert.ok(op.profile_errors(p).includes('comfort.reading_level'));
  });

  test('flagged raw is exact, opt-in export only, and cannot be disguised with aliases', () => {
    const raw = '  SYN-Ada\nada@example.invalid\tunknown 🧬  ';
    const st = op.transition(op.start(), { type: 'answer', text: raw });
    assert.deepEqual(st.profile.local_only, { flag: 'LOCAL_ONLY', raw: { conditions: [raw] } });
    assert.equal(op.serialize(st.profile).includes('local_only'), false);
    const wire = op.serialize(st.profile, { include_local: true });
    assert.throws(() => op.deserialize(wire), /invalid profile/);
    assert.deepEqual(op.deserialize(wire, { allow_local: true }), st.profile);
    for (const alias of ['raw', 'raw_local', 'transcript', 'localOnly']) {
      const p = { ...op.blank_profile(), [alias]: raw };
      assert.deepEqual(op.profile_errors(p), ['profile.keys']);
      assert.throws(() => op.serialize(p));
    }
  });

  test('unknown prose is withheld rather than partially regex-redacted', () => {
    const raw = 'My name is SYN-Anonymous near Station Nine. Unknown ailment.';
    for (const field of op.LIST_FIELDS) {
      const red = op.redact_free_text(field, raw);
      assert.equal(JSON.stringify(red.summary).includes('SYN-'), false);
      assert.equal(red.local_only.flag, 'LOCAL_ONLY');
      assert.equal(red.local_only.raw, raw);
    }
    assert.deepEqual(op.derive_focus(['diabetes'], ['heart', 'cancer-fear']).slice(0, 2), ['imaging', 'labs']);
    assert.equal(op.derive_focus([], ['no cancer; sleep']).includes('imaging'), false);
  });

  for (const [key, value] of [
    ['version', true], ['version', 2], ['conditions', Array(13).fill('x')],
    ['conditions', ['x'.repeat(81)]], ['conditions', [' ']], ['conditions', ['a\x00b']],
    ['conditions', [null]], ['medications', {}], ['history_notes', 'surgery'],
    ['worries', [['cancer']]], ['comfort', {}], ['focus_cards', ['labs', 'labs']],
    ['focus_cards', ['not_a_card']], ['focus_cards', [{}]], ['reminders', [{}]],
  ]) test(`bad field ${key}: ${JSON.stringify(value)}`, () => {
    const p = op.blank_profile(); p[key] = value;
    assert.ok(op.profile_errors(p).length);
    assert.throws(() => op.serialize(p));
  });

  test('all reminder fields and bounds are validated', () => {
    const changes = [{ due: '2023-02-29' }, { due: '1900-01-01' }, { every: null }, { every: { n: true, unit: 'm' } }, { every: { n: 0, unit: 'd' } }, { every: { n: 121, unit: 'm' } }, { every: { n: 1, unit: [] } }, { title: 'x'.repeat(201) }, { worry: {} }, { category: [] }, { card: { kind: 'labs' } }, { secret: 'SYN-secret' }];
    for (const change of changes) {
      const p = clone(fixtures.find((f) => f.name.startsWith('cancer fear')).expected_profile);
      Object.assign(p.reminders[0], change);
      assert.ok(op.profile_errors(p).length);
    }
  });

  test('choice parsing is exact, not substring matching', () => {
    const states = stepStates();
    for (const value of ['not clinical', 'clinical-ish', 'my first doctor']) assert.equal(op.transition(states.tone, { type: 'answer', text: value }).outcome, 'unclear');
    assert.equal(op.transition(states.reading, { type: 'answer', choice: 7 }).outcome, 'unclear');
    assert.equal(op.transition(states.reading, { type: 'answer', text: 'second' }).profile.comfort.reading_level, 8);
  });

  test('invalid JSON/profile errors do not expose supplied text', () => {
    for (const s of ['{', '[]', 'null', '{}', '{"version":NaN}', 'x'.repeat(300001)]) assert.throws(() => op.deserialize(s), /invalid profile/);
    assert.throws(() => op.transition({ SYN_SECRET: true }, { type: 'skip' }), /invalid consult state/);
  });

  test('bounded seeded fuzz: 6000 answers keep profiles valid and inputs unchanged', () => {
    let seed = 718243;
    const rng = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 4294967296; };
    const leaves = [null, true, false, 0, 4, 8, 12, 1.5, '', ' ', 'none', 'skip', 'cancer-fear', 'diabetes', 'plain', 'clinical', 'yes', 'monthly', '2027-03-12', '2023-02-29', 'SYN-NAME test@example.invalid', '🧬', '\x00', 'x'.repeat(2001)];
    const pick = (seq) => seq[Math.floor(rng() * seq.length)];
    function value(depth = 0) {
      if (depth > 1 || rng() < 0.7) return clone(pick(leaves));
      if (rng() < 0.5) return Array.from({ length: Math.floor(rng() * 4) }, () => value(depth + 1));
      return Object.fromEntries(Array.from({ length: Math.floor(rng() * 4) }, () => [pick(['text', 'choice', 'type', '__proto__', 'tone']), value(depth + 1)]));
    }
    const states = Object.values(stepStates());
    for (let i = 0; i < 6000; i++) {
      const st = states[i % states.length];
      const event = pick([{ type: 'answer', text: value() }, { type: 'answer', choice: value() }, { type: 'skip' }, value()]);
      const before = clone([st, event]);
      const out = op.transition(st, event);
      assert.deepEqual([st, event], before);
      assert.deepEqual(op.profile_errors(out.profile, { allow_local: true }), []);
      assert.deepEqual(op.profile_errors(op.to_shareable(out.profile)), []);
      assert.deepEqual(op.deserialize(op.serialize(out.profile)), op.to_shareable(out.profile));
      assert.deepEqual(out, op.transition(st, event));
    }
  });

  test('copy asks one thing, allows skip, offers three non-advisory reading samples', () => {
    // the opening says what really happens to an answer (posted to this server, saved with the account)
    assert.ok(op.OPENING.includes('goes to this BALM server') && op.OPENING.includes('no place else'));
    assert.ok(op.OPENING.includes('saved with your account'));
    for (const falseClaim of ['leaves this machine', 'this device', 'private space']) assert.equal(op.OPENING.includes(falseClaim), false);
    for (const st of Object.values(stepStates())) {
      const q = op.question(st);
      assert.equal((q.text.match(/\?/g) || []).length, 1);
      assert.equal(q.skippable, true);
      if (q.id === 'focus') assert.equal(q.options.some((o) => op.CARDS.includes(o.value)), false);
    }
    const options = op.question(stepStates().reading).options;
    assert.deepEqual(options.map((o) => o.value), [4, 8, 12]);
    assert.equal(new Set(options.map((o) => o.label)).size, 3);
  });

  test('mirror protocol adapter keeps relay state raw-free', () => {
    const s = op.consult_script();
    let st = s.start();
    for (const row of fixtures.find((f) => f.name.startsWith('cancer fear')).events) {
      const { type, ...answer } = row.send;
      [st] = type === 'skip' ? s.skip(st) : s.answer(st, answer);
      assert.equal(JSON.stringify(st).includes('local_only'), false);
    }
    assert.equal(s.source, 'onboard_profile_v1');
    assert.deepEqual(s.profile(st), fixtures.find((f) => f.name.startsWith('cancer fear')).expected_profile);
  });

  test('bounds, explicit local flags, and tampered branch states fail closed', () => {
    const p = op.blank_profile({ retain_raw: true });
    for (const value of ['false', 1, null]) {
      assert.throws(() => op.serialize(p, { include_local: value }), /boolean/);
      assert.deepEqual(op.profile_errors(p, { allow_local: value }), ['allow_local']);
    }
    for (const change of [{ flag: 'LOCAL' }, { raw: { conditions: ['x'.repeat(2001)] } }, { raw: { other: ['SYN-marker'] } }]) {
      const bad = clone(p); Object.assign(bad.local_only, change);
      assert.ok(op.profile_errors(bad, { allow_local: true }).length);
    }
    for (const [value, valid] of [['x'.repeat(2000), true], ['x'.repeat(2001), false], [['x'.repeat(999), 'y'.repeat(999)], true], [['x'.repeat(1000), 'y'.repeat(1000)], false], [Array(12).fill('x'), true], [Array(13).fill('x'), false], ['\ud800', false]]) assert.equal(op.validate_answer('conditions', { text: value }).ok, valid);
    const st = op.start(); st.step = 'reminder_repeat';
    assert.throws(() => op.transition(st, { type: 'answer', choice: 'monthly' }), /invalid consult state/);
    assert.deepEqual(op.validate_answer('worries', { choice: 'medicine' }).value, ['Medicine worry']);
  });

  test('source has no DOM, network, storage, runtime imports or nondeterministic APIs', () => {
    const src = readFileSync(new URL('../../static/shell/onboard_script.js', import.meta.url), 'utf8');
    assert.doesNotMatch(src, /\b(document|window|navigator|localStorage|sessionStorage|fetch|XMLHttpRequest|WebSocket|setTimeout|setInterval)\b/);
    assert.doesNotMatch(src, /\bimport\s|Math\.random|Date\.now|new Date|console\./);
  });
}
