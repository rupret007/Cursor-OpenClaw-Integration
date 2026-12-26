// Build into a new private directory without touching the gateway or installing anything.
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const destination = process.argv[2];
if (!destination || process.argv.length !== 3) throw new Error('Provide one new output directory');
await mkdir(destination, { mode: 0o700 });
await mkdir(join(destination, 'segment1'), { mode: 0o700 });
const write = (file, body) => writeFile(join(destination, file), body, { flag: 'wx', mode: 0o600 });
for (const name of ['dispatch', 'continuity', 'host-release', 'weather', 'project-brief', 'text-drafts', 'tools']) {
  await write('segment1/' + name + '.mjs', await readFile(new URL('../segment1/' + name + '.mjs', import.meta.url)));
}
await write('openclaw.plugin.json', await readFile(new URL('./openclaw.plugin.json', import.meta.url)));
await write('index.mjs', await readFile(new URL('./index.mjs', import.meta.url)));
const entry = await readFile(new URL('./evidence.mjs', import.meta.url), 'utf8');
await write('evidence.mjs', entry.replaceAll("from '../segment1/", "from './segment1/"));
await write('package.json', JSON.stringify({
  name: 'andrea-evidence', private: true, version: '0.1.0', type: 'module',
  peerDependencies: { openclaw: '2026.11.5' },
  openclaw: { extensions: ['./index.mjs'] },
}) + '\n');
