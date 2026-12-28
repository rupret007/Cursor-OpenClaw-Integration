// Trusted local receipt writer. Never invokes grokbot-send, reads a hook or
// modifies an outbox plan. Only the reader module ships in the chat overlay.
import { randomBytes } from 'node:crypto';
import { link, mkdir, open, realpath, unlink } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { checkDirectory, current, inboxPath, issued, parseRecord, protectedText, showHandoffs, validUpdate } from './segment1/grokbot.mjs';

async function createInbox(dir) {
  const root = dirname(dir);
  const jarvis = dirname(root);
  // Check each ancestor before creating anything beneath it.
  const setup = dirname(jarvis);
  const work = dirname(setup);
  if (await realpath(dirname(work)) !== dirname(work)) throw Error('Unsafe home');
  for (const path of [work, setup, jarvis]) {
    await mkdir(path, { recursive: true, mode: 0o700 });
    if (await realpath(path) !== path) throw Error('Unsafe parent');
  }
  for (const path of [root, dir]) {
    await mkdir(path, { recursive: true, mode: 0o700 });
    await checkDirectory(path);
  }
}

// Publish a complete record with no overwrite, even between processes.
async function publish(dir, slot, row) {
  const temp = join(dir, '.' + randomBytes(16).toString('hex'));
  const file = await open(temp, 'wx', 0o600);
  try {
    await file.writeFile(JSON.stringify(row) + '\n');
    await file.sync();
    await link(temp, join(dir, row.id + '.' + slot + '.json'));
  } finally {
    await file.close();
    await unlink(temp);
  }
}

async function input() {
  let data = '';
  process.stdin.setEncoding('utf8');
  for await (const chunk of process.stdin) {
    data += chunk;
    if (data.length > 8192) throw Error('Too large');
  }
  return parseRecord(data);
}

async function main(args) {
  const testMode = args[0] === '--test-mode';
  if (testMode) args.shift();
  const dir = inboxPath(process.env.FO_GROKBOT_OWNER, testMode);
  const [command, id] = args;
  if (command === 'issue' && args.length === 1) {
    const { project, countsOnly } = await input();
    if (typeof project !== 'string' || !project.trim()) throw Error('Missing project');
    // Time prefix sorts recent handoffs without retaining plan text.
    const reference = Date.now().toString(16).padStart(12, '0') + randomBytes(4).toString('hex');
    await createInbox(dir);
    await publish(dir, 'issued', { id: reference, status: 'issued', countsOnly: countsOnly !== false || protectedText(project) });
    return reference;
  }
  if (command === 'show' && args.length <= 2) return showHandoffs(dir, id);
  // The trusted outbox reports the guarded sender's exit. A refusal must
  // propagate unchanged, even if the local receipt directory is unavailable.
  if (command === 'record-send' && args.length === 3 && args[2] !== '0') {
    if (!/^[1-9]\d{0,2}$/.test(args[2]) || Number(args[2]) > 255) throw Error('Invalid exit');
    process.exitCode = Number(args[2]);
    return 'Send unconfirmed. No handoff queued.';
  }
  await checkDirectory(dir);
  if (command === 'record-send' && args.length === 3) {
    // grokbot-send also exits 0 for a held duplicate after a failed attempt.
    // Bind its actual success receipt to the ID in the reviewed outbox plan.
    if (process.stdin.isTTY) throw Error('Missing sender receipt');
    const receipt = await input();
    if (receipt.id !== id || receipt.status !== 'sent' || !Number.isInteger(receipt.http) ||
        receipt.http < 200 || receipt.http >= 300) throw Error('Unconfirmed send');
    const original = await issued(dir, id);
    await publish(dir, 'queued', { id, status: 'queued', countsOnly: original.countsOnly });
    return 'Recorded.';
  }
  if (command === 'reply' && args.length === 1) {
    const update = await input();
    if (Object.keys(update).some(key => !['id', 'status', 'result'].includes(key)) || !validUpdate(update)) {
      throw Error('Invalid reply');
    }
    const state = await current(dir, update.id);
    if (!state || (state.status !== 'queued' && !(state.status === 'working' && update.status !== 'working'))) {
      throw Error('Unknown or duplicate reply');
    }
    const countsOnly = state.countsOnly || protectedText(update.result ?? '');
    await publish(dir, state.status === 'queued' ? 1 : 2, {
      id: state.id, status: update.status, countsOnly, result: countsOnly ? 'Withheld' : update.result,
    });
    return 'Recorded.';
  }
  throw Error('Invalid command');
}

main(process.argv.slice(2)).then(console.log).catch(() => {
  console.error('Grok Bot inbox refused the request.');
  process.exitCode = 1;
});
