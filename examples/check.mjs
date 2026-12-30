/** Local acceptance checks for the introductory guides and example. Node 24. */
import { mkdtemp, readFile, rm, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { study, indices, side } from './study.mjs';
import { decodePNG } from '../portal/static/lanes/imaging/lut.js';

const root = fileURLToPath(new URL('../', import.meta.url));
const pages = [
  'README.md',
  'CHANGELOG.md',
  'SECURITY.md',
  'CONTRIBUTING.md',
  'CERTIFICATE.md',
  'docs/README.md',
  'docs/start.md',
  'AGENTS.md',
  'docs/RUNBOOK.md',
  'docs/engine.md',
  'docs/CONTRACT-SPINE.md',
  'docs/INTERFACES.md',
  'spine/door/INTERFACES.md',
  'docs/public-data.md',
  'acmg-core/README.md',
  'spine/runtime/vendor/ATTRIBUTION.md',
  'examples/README.md',
  'examples/mri/README.md',
  'docs/architecture.md',
  'docs/self-hosting.md',
  'docs/case-review.md',
  'docs/screenshots/README.md',
  'portal/README.md',
  'casestore/README.md',
  'spine/README.md',
];
let checked = 0;
for (const page of pages) {
  const source = await readFile(join(root, page), 'utf8');
  for (const match of source.matchAll(/\]\(([^)]+)\)|(?:href|src)="([^"]+)"/g)) {
    const target = match[1] || match[2];
    if (target.startsWith('https://')) continue;
    const [path, fragment] = target.split('#');
    const file = path ? resolve(root, dirname(page), path) : join(root, page);
    assert(!relative(root, file).startsWith('..'), `${page}: outside repository: ${target}`);
    const info = await stat(file).catch(() => null);
    assert(
      info && (info.isDirectory() || (info.isFile() && info.size)),
      `${page}: missing ${target}`,
    );
    if (fragment) {
      const content = await readFile(file, 'utf8');
      const ids = Array.from(content.matchAll(/^#{1,6} +(.+)$/gm), (m) =>
        m[1]
          .trim()
          .toLowerCase()
          .replace(/[^\p{L}\p{N}_ -]/gu, '')
          .replaceAll(' ', '-'),
      );
      assert(ids.includes(fragment), `${page}: missing heading ${target}`);
    }
    checked++;
  }
}
console.log(`Guides: ${checked} local references across ${pages.length} pages.`);
const temp = await mkdtemp(join(tmpdir(), 'balm-example-'));
try {
  const file = join(temp, 'demo.html');
  execFileSync(process.execPath, ['examples/tour.mjs', file], { cwd: root });
  const demo = await readFile(file, 'utf8');
  assert.equal(
    demo === (await readFile(join(root, 'examples/BALM.html'), 'utf8')),
    true,
    'Offline download is stale. Rebuild it as described in CONTRIBUTING.md.',
  );
  assert(!/\{\{[A-Z]+\}\}/.test(demo), 'Tour contains an unresolved slot');
  const captures = JSON.parse(demo.match(/^\s*const shots\s*=\s*(\{.*\});/m)[1]);
  assert.equal(Object.keys(captures).length, 10);
  for (const [key, src] of Object.entries(captures)) {
    const original = await readFile(join(root, 'docs/screenshots', `${key}.png`));
    assert(original.equals(Buffer.from(src.split(',')[1], 'base64')), `Wrong capture: ${key}`);
  }
  const images = JSON.parse(demo.match(/^\s*const mriFrames\s*=\s*(\[.*\]);/m)[1]);
  const planes = await study(images, decodePNG);
  const hash = createHash('sha256');
  for (const [i, frame] of planes.entries()) {
    const reference = await readFile(join(root, `examples/mri/axial-${indices[i]}.png`));
    assert(reference.equals(Buffer.from(images[i].split(',')[1], 'base64')));
    assert.equal(frame.length, side * side);
    const pixels = Buffer.alloc(frame.length * 2);
    frame.forEach((value, j) => pixels.writeUInt16LE(value, j * 2));
    hash.update(pixels);
  }
  // Independent reference: extract.py output as little-endian uint16 in series order.
  assert.equal(
    hash.digest('hex'),
    '0d4b6ab4c64a9c79dc0f2dd3743fa3cb94270aea127130a0025cf6624d77b4a6',
  );
  console.log(`All screenshots and ${planes.length} public MRI slices match their sources.`);
} finally {
  await rm(temp, { recursive: true, force: true });
}
execFileSync(
  process.execPath,
  [
    '--test',
    '--test-reporter=dot',
    'tests/js/labs/lens.test.mjs',
    'tests/js/account/native_consent.test.mjs',
    'tests/js/imaging/viewer-core.test.mjs',
    'tests/js/imaging/lut.test.mjs',
    'tests/js/interview/conversations.test.mjs',
  ],
  { cwd: join(root, 'portal'), stdio: 'inherit' },
);
console.log('PASS: introductory guides, tour build and focused portal tests.');
