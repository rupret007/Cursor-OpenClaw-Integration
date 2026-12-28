// Local, read-only side of the Grok Bot return path. No model or sender.
import { constants } from 'node:fs';
import { lstat, open, readdir, realpath } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';

export const unavailable = 'Grok Bot handoffs are unavailable right now.';
const handoffId = /^[0-9a-f]{20}$/;
export const protectedText = text => text.normalize('NFKC').toLowerCase().replace(/[^a-z]/g, '').includes('consoleiq');

export function inboxPath(owner, testMode = false, home = homedir()) {
  if (typeof owner !== 'string' || !/^[1-9]\d{0,15}$/.test(owner)) throw Error('Missing owner');
  return join(home, 'work/setup/jarvis', testMode ? 'grokbot-inbox-test' : 'grokbot-inbox', owner);
}

export async function checkDirectory(dir) {
  const info = await lstat(dir);
  if (!info.isDirectory() || info.uid !== process.getuid() || (info.mode & 0o077) || await realpath(dir) !== dir) {
    throw Error('Unsafe inbox');
  }
}

export function parseRecord(text) {
  const row = JSON.parse(text);
  if (!row || typeof row !== 'object' || Array.isArray(row)) throw Error('Expected a record');
  // All inbox records are flat. JSON.parse silently keeps the last duplicate,
  // so count field separators outside strings before trusting any ID or scope.
  const fields = text.replace(/"(?:[^"\\]|\\.)*"/g, '').split(':').length - 1;
  if (fields !== Object.keys(row).length) throw Error('Ambiguous record');
  return row;
}

export function validUpdate({ status, result }) {
  return ['working', 'done', 'blocked'].includes(status) &&
    ((status === 'working' && result === undefined) ||
      (typeof result === 'string' && result.trim().length > 0 && result.length <= 768));
}

async function read(dir, id, slot) {
  if (typeof id !== 'string' || !handoffId.test(id)) throw Error('Invalid id');
  let file;
  try {
    file = await open(join(dir, id + '.' + slot + '.json'), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  } catch (error) {
    if (error.code === 'ENOENT') return;
    throw error;
  }
  try {
    const info = await file.stat();
    if (!info.isFile() || info.uid !== process.getuid() || info.nlink !== 1 ||
        (info.mode & 0o777) !== 0o600 || info.size > 8192) throw Error('Unsafe record');
    const row = parseRecord(await file.readFile('utf8'));
    const fields = ['id', 'status', 'countsOnly'];
    if (slot === 1 || slot === 2) fields.push('result');
    if (row.id !== id || typeof row.countsOnly !== 'boolean' ||
        Object.keys(row).some(key => !fields.includes(key))) throw Error('Bad record');
    return row;
  } finally {
    await file.close();
  }
}

export async function issued(dir, id) {
  const row = await read(dir, id, 'issued');
  if (!row || row.status !== 'issued') throw Error('Unknown handoff');
  return row;
}

export async function current(dir, id) {
  const queued = await read(dir, id, 'queued');
  if (!queued) return;
  const original = await issued(dir, id);
  if (queued.status !== 'queued' || queued.countsOnly !== original.countsOnly) throw Error('Invalid receipt');
  let state = queued;
  // The first update may itself be terminal. Both terminal outcomes compete
  // for the same slot, so a concurrent writer cannot replace a result.
  for (const slot of [1, 2]) {
    const row = await read(dir, id, slot);
    if (!row) break;
    if (!validUpdate(row) || (slot === 2 && row.status === 'working')) throw Error('Invalid update');
    state = { ...row, countsOnly: state.countsOnly || row.countsOnly || protectedText(row.result ?? '') };
    if (row.status !== 'working') break;
  }
  return state;
}

function render({ id, status, result, countsOnly }) {
  if (countsOnly) return '1 handoff · ' + (['done', 'blocked'].includes(status) ? '1 result' : '0 results');
  // Keep the result inside a single code span and neutralize OpenClaw directives.
  const body = result?.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ')
    .replaceAll('`', '′').replaceAll('[[', '［［').replace(/\bMEDIA\s*:/gi, 'MEDIA：');
  return 'Grok Bot · ' + id + ' · ' + status + '\n' + (body ? 'Result · `' + body + '`' : 'No result yet.');
}

export async function showHandoffs(dir, id, limit = Infinity) {
  await checkDirectory(dir);
  if (id !== undefined) {
    const row = await current(dir, id);
    return row ? render(row) : 'I couldn’t find that Grok Bot handoff.';
  }
  const names = (await readdir(dir)).filter(name => /^[0-9a-f]{20}\.queued\.json$/.test(name)).sort().reverse();
  const lines = [];
  for (const name of names.slice(0, limit)) {
    lines.push(render(await current(dir, name.split('.')[0])));
  }
  if (names.length > limit) lines.push('Ask for an older handoff by ID.');
  return lines.join('\n\n') || 'No Grok Bot handoffs yet.';
}
