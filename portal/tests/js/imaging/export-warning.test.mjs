/* "Download (name removed)" is honest about what it cannot do.
 * The download strips fields of the file; a name written into a picture (usual
 * on ultrasound) is still there. The page says so wherever the download is
 * offered, and warns beside the button of a study where it is likely.
 * Synthetic data only. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { installDom } from '../kit/domstub.mjs';

installDom();
const page = await import('../../../static/lanes/imaging/page.js');
const kit = await import('../../../static/kit/balm.js');
const { h, ui } = kit;
const { EXPORT_LABEL, EXPORT_NOTE, EXPORT_TITLE, EXPORT_WARNING, EXPORT_WARNING_HEAD, picturesMayShowNames } = page;

const study = (id, modalities, extra = {}) => ({
  id, study_date: '2026-03-01', modalities, body_part: 'ABDOMEN',
  series_count: 1, instance_count: 2, frame_count: 2, pending_drafts: 0, ...extra,
});

async function mountList(studies) {
  const ctx = {
    api: async (path) => {
      if (path === '/api/imaging/studies') return { studies };
      throw new Error('unexpected api path ' + path);
    },
    upload: async () => ({ job_id: null, accepted: 0, rejected: [] }),
    h, ui, user: { id: 'u1', role: 'member' }, route: 'imaging', params: {}, nav: () => {},
  };
  const root = h('div');
  const handle = page.mount(root, ctx);
  await new Promise((r) => setTimeout(r, 5));
  return { root, handle };
}

const cardOf = (root, id) => root.querySelectorAll('.card').find((c) => c.getAttribute('data-study') === id);
const linkOf = (card) => card.querySelectorAll('a').find((a) => (a.getAttribute('href') || '').endsWith('/export'));

test('the wording says plainly what the download cannot do', () => {
  assert.equal(EXPORT_LABEL, 'Download (name removed)');
  for (const text of [EXPORT_NOTE, EXPORT_TITLE]) {
    assert.match(text, /your name, ID and hospital .* the data of each file/, 'what is removed, and from where');
    assert.match(text, /may still be visible inside the pictures/);
    assert.match(text, /before you share/i);
  }
  assert.match(EXPORT_NOTE, /especially ultrasound/);
  assert.match(EXPORT_NOTE, /Look through the pictures before you share a download\./);
  assert.match(EXPORT_WARNING, /a name, a date or an ID written into the picture itself/);
  assert.match(EXPORT_WARNING, /cannot take that out/);
  assert.match(EXPORT_WARNING, /look through the pictures before you share/);
  // nothing here claims the pictures are cleaned
  for (const text of [EXPORT_NOTE, EXPORT_TITLE, EXPORT_WARNING]) assert.doesNotMatch(text, /anonym|redact/i);
});

test('the list says it once, above the cards, and every download link carries it', async () => {
  const { root, handle } = await mountList([study('st-ct', ['CT']), study('st-mr', ['MR'])]);
  const notes = root.querySelectorAll('#im-export-note');
  assert.equal(notes.length, 1, 'said once, not on every card');
  assert.equal(notes[0].textContent, EXPORT_NOTE);
  const grid = root.querySelector('#im-body .grid');
  assert.equal(notes[0].parentNode, grid.parentNode);
  assert.ok(grid.parentNode.childNodes.indexOf(notes[0]) < grid.parentNode.childNodes.indexOf(grid), 'above the cards');
  for (const id of ['st-ct', 'st-mr']) {
    const link = linkOf(cardOf(root, id));
    assert.equal(link.textContent, EXPORT_LABEL);
    assert.equal(link.getAttribute('title'), EXPORT_TITLE);
    assert.equal(link.getAttribute('aria-describedby'), 'im-export-note');
    assert.equal(link.getAttribute('href'), `/api/imaging/studies/${id}/export`);
  }
  assert.equal(root.querySelectorAll('.im-export-warn').length, 0, 'no warning on a CT or an MRI that nothing flags');
  handle.unmount();
});

test('an ultrasound study shows the warning beside its download button', async () => {
  const { root, handle } = await mountList([study('st-us', ['US']), study('st-ct', ['CT'])]);
  const card = cardOf(root, 'st-us');
  const warn = card.querySelector('.im-export-warn');
  assert.ok(warn, 'the ultrasound card carries the warning');
  assert.equal(warn.getAttribute('role'), 'note');
  assert.ok(warn.classList.contains('callout') && warn.classList.contains('honest'));
  const badge = warn.querySelector('.badge');
  assert.equal(badge.textContent, EXPORT_WARNING_HEAD);
  assert.ok(badge.classList.contains('hold'));
  assert.match(warn.textContent, /likely to have a name, a date or an ID written into the picture itself/);
  assert.ok(warn.textContent.includes(EXPORT_WARNING));
  // beside the button: in the same card body, straight after the buttons
  const rows = card.querySelector('.card-body');
  const cluster = rows.querySelector('.cluster');
  assert.equal(rows.childNodes.indexOf(warn), rows.childNodes.indexOf(cluster) + 1);
  // and tied to the link for a screen reader
  const link = linkOf(card);
  assert.equal(link.getAttribute('aria-describedby'), `${warn.getAttribute('id')} im-export-note`);
  // the buttons of the card still work as before
  assert.deepEqual(card.querySelectorAll('button').map((b) => b.textContent), ['Open', 'Delete']);
  assert.equal(cardOf(root, 'st-ct').querySelector('.im-export-warn'), null);
  handle.unmount();
});

test('a study the server flagged is warned about whatever kind of scan it is', async () => {
  // e.g. an X-ray whose file header says text is burned into the picture
  const { root, handle } = await mountList([
    study('st-flagged', ['CR'], { pictures_may_show_identifiers: true }),
    study('st-plain', ['CR'], { pictures_may_show_identifiers: false }),
    study('st-old', ['CR']),                       // a server that does not send the field
  ]);
  assert.ok(cardOf(root, 'st-flagged').querySelector('.im-export-warn'));
  assert.equal(cardOf(root, 'st-plain').querySelector('.im-export-warn'), null);
  assert.equal(cardOf(root, 'st-old').querySelector('.im-export-warn'), null);
  assert.equal(root.querySelectorAll('.im-export-warn').length, 1);
  handle.unmount();
});

test('which studies get the warning', () => {
  assert.equal(picturesMayShowNames({ modalities: ['US'] }), true);
  assert.equal(picturesMayShowNames({ modalities: ['CT', 'us'] }), true, 'a study can hold more than one kind');
  assert.equal(picturesMayShowNames({ modalities: ['CT'], pictures_may_show_identifiers: true }), true);
  assert.equal(picturesMayShowNames({ modalities: ['CT'], pictures_may_show_identifiers: false }), false);
  assert.equal(picturesMayShowNames({ modalities: ['CT'], pictures_may_show_identifiers: 'yes' }), false, 'only a real true');
  assert.equal(picturesMayShowNames({ modalities: ['MR'] }), false);
  assert.equal(picturesMayShowNames({}), false);
  assert.equal(picturesMayShowNames(null), false);
});

test('an account with no scans shows no download wording at all', async () => {
  const { root, handle } = await mountList([]);
  assert.match(root.textContent || '', /No scans here yet/);
  assert.equal(root.querySelector('#im-export-note'), null);
  assert.doesNotMatch(root.textContent || '', /name removed/);
  handle.unmount();
});
