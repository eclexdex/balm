/** Build a self-contained, disconnected tour using the portal's Lens and imaging modules.
 * Usage from the repository root: node examples/tour.mjs [output.html]
 * No server, package installation, account, or network access required.
 */
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { indices } from './study.mjs';

const root = new URL('../', import.meta.url);
const bytes = (path) => readFile(new URL(path, root));
const text = async (path) => (await bytes(path)).toString('utf8');
const uri = (type, body) => `data:${type};base64,${Buffer.from(body).toString('base64')}`;
const image = async (name) =>
  uri(name.endsWith('.jpg') ? 'image/jpeg' : 'image/png', await bytes(name));
const labs = 'portal/static/lanes/labs/';
const vendor = uri('text/javascript', await bytes(labs + 'vendor/lens-engines.js'));
const model = await text(labs + 'lens-model.js');
const dependency = "'./vendor/lens-engines.js'";
if (model.split(dependency).length !== 2) throw Error('Review the Lens import before bundling.');
const lens = uri('text/javascript', model.replace(dependency, `'${vendor}'`));
const screens = [
  'labs',
  'timeline',
  'imaging-viewer',
  'consents',
  'home',
  'records',
  'imaging-list',
  'onboarding',
  'account',
  'login',
];
const shots = {};
for (const name of screens) shots[name] = await image(`docs/screenshots/${name}.png`);
const slots = {
  LENS: lens,
  IMAGING: uri('text/javascript', await bytes('portal/static/lanes/imaging/lut.js')),
  STUDY: uri('text/javascript', await bytes('examples/study.mjs')),
  MRI: JSON.stringify(await Promise.all(indices.map((z) => image(`examples/mri/axial-${z}.png`)))),
  SCREENS: JSON.stringify(shots),
  SEAL: await image('docs/art/seal.png'),
  LAKE: await image('portal/static/shell/stillwater.png'),
  LICENSES: ((await text('LICENSE')) + '\n' + (await text(labs + 'vendor/THIRD-PARTY.txt')))
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;'),
};
const template = await text('examples/tour.template.html');
for (const key of Object.keys(slots))
  if (!template.includes(`{{${key}}}`)) throw Error(`Missing ${key}`);
const html = template.replace(/\{\{(\w+)\}\}/g, (_, k) => {
  if (!Object.hasOwn(slots, k)) throw Error(`Unknown slot: ${k}`);
  return slots[k];
});
const output = resolve(process.argv[2] || 'balm-tour.html');
if (
  !output.endsWith('.html') ||
  output === fileURLToPath(new URL('examples/tour.template.html', root))
) {
  throw Error('Choose a new .html file for the tour.');
}
try {
  await writeFile(output, html, { flag: 'wx' });
  console.log(`Open ${output} in a browser. The tour runs offline.`);
} catch (error) {
  if (error.code !== 'EEXIST') throw error;
  if ((await readFile(output, 'utf8')) === html) console.log(`Up to date. Open ${output}`);
  else {
    console.error('File already exists. Choose a new name: node examples/tour.mjs new-tour.html');
    process.exitCode = 1;
  }
}
