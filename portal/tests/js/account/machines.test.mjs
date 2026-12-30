/* State machines for the export and delete-account flows. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from './dom.mjs';

installDom();
const { exportReducer, deleteReducer, deleteGate, DELETE_PHRASE, EXPORT_STATES, DELETE_STATES } =
  await import('../../../static/lanes/account/page.js');

test('export: happy path idle -> starting -> running -> ready -> downloaded', () => {
  let s = 'idle';
  s = exportReducer(s, 'START'); assert.equal(s, 'starting');
  s = exportReducer(s, 'STARTED'); assert.equal(s, 'running');
  s = exportReducer(s, 'PROGRESS'); assert.equal(s, 'running');
  s = exportReducer(s, 'READY'); assert.equal(s, 'ready');
  s = exportReducer(s, 'DOWNLOAD_OK'); assert.equal(s, 'downloaded');
});

test('export: failure from starting or running lands in failed', () => {
  assert.equal(exportReducer('starting', 'FAIL'), 'failed');
  assert.equal(exportReducer('running', 'FAIL'), 'failed');
});

test('export: invalid transitions are ignored, never jump states', () => {
  assert.equal(exportReducer('idle', 'READY'), 'idle');
  assert.equal(exportReducer('downloaded', 'START'), 'downloaded');
  assert.equal(exportReducer('ready', 'START'), 'ready');
  assert.equal(exportReducer('ready', 'PROGRESS'), 'ready');
  assert.equal(exportReducer('failed', 'DOWNLOAD_OK'), 'failed');
});

test('export: RESET returns to idle from anywhere; unknown states read as idle', () => {
  for (const s of EXPORT_STATES) assert.equal(exportReducer(s, 'RESET'), 'idle');
  assert.equal(exportReducer('garbage', 'START'), 'starting');
  assert.equal(exportReducer('idle', 'nonsense'), 'idle');
});

test('delete: idle -> verify -> armed -> submitting -> done', () => {
  let s = 'idle';
  s = deleteReducer(s, 'BEGIN'); assert.equal(s, 'verify');
  s = deleteReducer(s, 'ARM'); assert.equal(s, 'armed');
  s = deleteReducer(s, 'SUBMIT'); assert.equal(s, 'submitting');
  s = deleteReducer(s, 'DONE'); assert.equal(s, 'done');
});

test('delete: cancel paths and disarm', () => {
  assert.equal(deleteReducer('verify', 'CANCEL'), 'idle');
  assert.equal(deleteReducer('armed', 'CANCEL'), 'idle');
  assert.equal(deleteReducer('armed', 'DISARM'), 'verify');
});

test('delete: submit is only legal once armed', () => {
  assert.equal(deleteReducer('idle', 'SUBMIT'), 'idle');
  assert.equal(deleteReducer('verify', 'SUBMIT'), 'verify');
  assert.equal(deleteReducer('armed', 'SUBMIT'), 'submitting');
});

test('delete: failure returns to failed only from submitting', () => {
  assert.equal(deleteReducer('submitting', 'FAIL'), 'failed');
  assert.equal(deleteReducer('armed', 'FAIL'), 'armed');
});

test('delete gate demands password, 6-digit code and the exact DELETE phrase', () => {
  const good = { password: 'correct-horse-9', code: '123456', phrase: 'DELETE' };
  assert.equal(deleteGate(good), true);
  assert.equal(deleteGate({ ...good, phrase: 'delete' }), false);
  assert.equal(deleteGate({ ...good, phrase: 'DELETE MY ACCOUNT' }), false);
  assert.equal(deleteGate({ ...good, code: '12345' }), false);
  assert.equal(deleteGate({ ...good, code: '1234567' }), false);
  assert.equal(deleteGate({ ...good, code: '12 456' }), false);
  assert.equal(deleteGate({ ...good, password: '' }), false);
  assert.equal(deleteGate({ ...good, code: ' 123456 ' }), true); // trimmed
  assert.equal(DELETE_PHRASE, 'DELETE');
});
