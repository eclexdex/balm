/* upload(): XHR-based with progress, CSRF, ApiError mapping. */
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

const { upload, ApiError, _resetCsrf } = await import('../../../static/kit/balm.js');

beforeEach(() => { _resetCsrf(); });

function stubCsrfFetch() {
  globalThis.location = { pathname: '/home', assign() {} };
  globalThis.fetch = async () => ({ ok: true, status: 200, statusText: '', json: async () => ({ ok: true, data: { csrf: 'tok-up' } }) });
}

class StubXHR {
  constructor() {
    this.requestHeaders = {};
    this.upload = { listeners: {}, addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); } };
    this.listeners = {};
  }
  open(m, u) { this.method = m; this.url = u; }
  setRequestHeader(k, v) { this.requestHeaders[k] = v; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  send(body) { this.sentBody = body; globalThis.__lastXHR = this; }
  abort() { this.dispatch('abort'); }
  dispatch(t, ev) { (this.listeners[t] || []).forEach((f) => f(ev)); }
  respond(status, body) { this.status = status; this.responseText = JSON.stringify(body); this.dispatch('load'); }
  fireProgress(loaded, total) { (this.upload.listeners.progress || []).forEach((f) => f({ lengthComputable: true, loaded, total })); }
}

test('upload posts FormData with CSRF header and resolves envelope data', async () => {
  stubCsrfFetch();
  globalThis.XMLHttpRequest = StubXHR;
  const p = upload('/api/imaging/upload', [new Blob(['x'], { type: 'application/dicom' })], {});
  await new Promise((r) => setTimeout(r, 5));
  const xhr = globalThis.__lastXHR;
  assert.equal(xhr.method, 'POST');
  assert.equal(xhr.url, '/api/imaging/upload');
  assert.equal(xhr.requestHeaders['X-BALM-CSRF'], 'tok-up');
  assert.ok(xhr.sentBody && typeof xhr.sentBody.append === 'function');
  xhr.respond(200, { ok: true, data: { study: 'synthetic-1' } });
  assert.equal((await p).study, 'synthetic-1');
});

test('upload reports progress as percent', async () => {
  stubCsrfFetch();
  globalThis.XMLHttpRequest = StubXHR;
  const seen = [];
  const p = upload('/api/x', [new Blob(['y'])], { onProgress: (l, t, pct) => seen.push([l, t, pct]) });
  await new Promise((r) => setTimeout(r, 5));
  const xhr = globalThis.__lastXHR;
  xhr.fireProgress(25, 100);
  xhr.fireProgress(100, 100);
  xhr.respond(200, { ok: true, data: {} });
  await p;
  assert.deepEqual(seen, [[25, 100, 25], [100, 100, 100]]);
});

test('upload error envelope rejects with ApiError', async () => {
  stubCsrfFetch();
  globalThis.XMLHttpRequest = StubXHR;
  const p = upload('/api/x', [new Blob(['y'])]);
  await new Promise((r) => setTimeout(r, 5));
  const xhr = globalThis.__lastXHR;
  xhr.respond(413, { ok: false, error: { code: 'too_large', message: 'over 512MB' } });
  await assert.rejects(p, (e) => e instanceof ApiError && e.code === 'too_large' && e.status === 413);
});

test('upload with no files rejects immediately', async () => {
  stubCsrfFetch();
  await assert.rejects(upload('/api/x', []), (e) => e instanceof ApiError && e.code === 'bad_request');
});

/* QA pass (2026-11-09): the labs page once passed [["files", file]] pairs; FormData
 * threw inside the promise and every upload failed with a TypeError. */
test('upload refuses entries that are not files with an ApiError, before any request', async () => {
  stubCsrfFetch();
  let sent = 0;
  globalThis.XMLHttpRequest = class extends StubXHR { send(body) { sent += 1; super.send(body); } };
  const file = new Blob(['x'], { type: 'application/pdf' });
  for (const bad of [[['files', file]], ['a string'], 'abc', [file, null], [{ name: 'x.pdf', size: 3 }], 42, true]) {
    await assert.rejects(upload('/api/x', bad), (e) => {
      assert.ok(e instanceof ApiError, `ApiError for ${JSON.stringify(bad)}`);
      assert.equal(e.code, 'bad_request');
      assert.match(e.message, /Only files can be uploaded/);
      return true;
    });
  }
  assert.equal(sent, 0);
});

test('upload still takes one Blob, an array of them, or a FileList-like', async () => {
  stubCsrfFetch();
  globalThis.XMLHttpRequest = StubXHR;
  const a = new Blob(['a']); const b = new Blob(['b']);
  for (const good of [a, [a, b], { 0: a, 1: b, length: 2 }]) {
    const p = upload('/api/x', good);
    await new Promise((r) => setTimeout(r, 5));
    globalThis.__lastXHR.respond(200, { ok: true, data: { n: 1 } });
    assert.equal((await p).n, 1);
  }
});

test('upload names the browser time zone too', async () => {
  stubCsrfFetch();
  globalThis.XMLHttpRequest = StubXHR;
  const p = upload('/api/x', [new Blob(['y'])]);
  await new Promise((r) => setTimeout(r, 5));
  const xhr = globalThis.__lastXHR;
  assert.equal(xhr.requestHeaders['X-BALM-TZ'], Intl.DateTimeFormat().resolvedOptions().timeZone);
  xhr.respond(200, { ok: true, data: {} });
  await p;
});

/* ERRATA E38: a server busy taking in other uploads is asked again before its message is shown. */
test('a busy server (503 upload_busy) is asked again, then the upload goes through', async () => {
  stubCsrfFetch();
  const sent = [];
  globalThis.XMLHttpRequest = class extends StubXHR { send(body) { sent.push(body); super.send(body); } };
  const p = upload('/api/x', [new Blob(['y'])], { busyRetryMs: [1, 1] });
  for (let i = 0; i < 2; i++) {
    await new Promise((r) => setTimeout(r, 10));
    globalThis.__lastXHR.respond(503, { ok: false, error: { code: 'upload_busy', message: 'BALM is taking in other uploads right now.' } });
  }
  await new Promise((r) => setTimeout(r, 10));
  globalThis.__lastXHR.respond(200, { ok: true, data: { done: true } });
  assert.equal((await p).done, true);
  assert.equal(sent.length, 3);
});

test('a server still busy after the retries says so in its own words; other errors are not retried', async () => {
  stubCsrfFetch();
  let sent = 0;
  globalThis.XMLHttpRequest = class extends StubXHR { send(body) { sent += 1; super.send(body); } };
  const p = upload('/api/x', [new Blob(['y'])], { busyRetryMs: [1] });
  for (let i = 0; i < 2; i++) {
    await new Promise((r) => setTimeout(r, 10));
    globalThis.__lastXHR.respond(503, { ok: false, error: { code: 'upload_busy', message: 'BALM is taking in other uploads right now.' } });
  }
  await assert.rejects(p, (e) => e.code === 'upload_busy' && /other uploads/.test(e.message));
  assert.equal(sent, 2);
  sent = 0;
  const q = upload('/api/x', [new Blob(['y'])], { busyRetryMs: [1, 1] });
  await new Promise((r) => setTimeout(r, 10));
  globalThis.__lastXHR.respond(503, { ok: false, error: { code: 'ai_unavailable', message: 'down' } });
  await assert.rejects(q, (e) => e.code === 'ai_unavailable');
  assert.equal(sent, 1);
});
