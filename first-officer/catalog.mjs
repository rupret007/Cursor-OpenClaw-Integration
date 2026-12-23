// Offline operator utility. Emit only a validated next catalog. Never install it.
import { readFile } from 'node:fs/promises';
import { parseCatalog } from './segment1/host-release.mjs';

try {
  const [file, previous, bundle, commit] = process.argv.slice(2);
  if (process.argv.length !== 6 ||
      ![previous, bundle].every(value => /^[0-9a-f]{64}$/.test(value)) ||
      !/^[0-9a-f]{40}$/.test(commit)) throw Error();
  const before = file === '-' ? 'andrea-release-v1 direct\n' : await readFile(file, 'utf8');
  if (file !== '-' && parseCatalog(before).bundle !== previous) throw Error();
  const next = before + [previous, bundle, commit].join(' ') + '\n';
  parseCatalog(next);
  process.stdout.write(next);
} catch {
  console.error('Invalid catalog or transition. Expected prior file (or -), previous inventory, next inventory and full source commit.');
  process.exitCode = 1;
}
