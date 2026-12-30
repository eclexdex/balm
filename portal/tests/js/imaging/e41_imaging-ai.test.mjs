/* ERRATA E41, imaging-ai: how soon the AI suggests being seen. When its answer
 * is not one BALM can name ("cannot say"), the page still shows what the AI said
 * about it: an answer such as "Emergency" with "It could be an abscess." used to
 * be shown only as "The AI could not say how soon you should be seen."
 * Invented content throughout. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const tr = await import('../../../static/lanes/imaging/thread-read.js');

test('the reason the AI gave is shown even when how soon could not be named', () => {
  assert.equal(tr.howSoonText({ how_soon: 'cannot say', why_that_soon: 'It could be an abscess.' }),
    'The AI could not say how soon you should be seen. It could be an abscess.');
  assert.equal(tr.howSoonText({ how_soon: 'soonish', why_that_soon: '  The pictures do not settle it.  ' }),
    'The AI could not say how soon you should be seen. The pictures do not settle it.');
  // without a reason, as before
  for (const v of [{ how_soon: 'cannot say' }, { how_soon: 'cannot say', why_that_soon: '   ' }, {}, null]) {
    assert.equal(tr.howSoonText(v), 'The AI could not say how soon you should be seen.');
  }
  assert.equal(tr.howSoonText({ how_soon: 'emergency today', why_that_soon: 'It could be an abscess.' }),
    'How soon the AI suggests being seen: today, as an emergency. It could be an abscess.');
});
