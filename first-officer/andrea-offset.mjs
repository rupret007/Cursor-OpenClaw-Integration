// One-time, offline handoff. A privileged supervisor must hold both pollers stopped.
// The snapshot reader has no credentials. Never log either stage of the pipe.
import { createHash, createHmac, timingSafeEqual } from 'node:crypto';
import { fstatSync, lstatSync, mkdirSync, readFileSync, readdirSync, realpathSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { pathToFileURL } from 'node:url';

const directory = '/opt/andrea-read-7f46f979/gateway/node_modules/openclaw/dist/';
const files = [
  ['plugin-state-store-BxlrEWfK.mjs', '92c5a85abd278d3030b3519e0e4f981cac17dee12ec3db29f4c516786432f90a'],
  ['runtime-rZq0YYvs.mjs', '83ceb07123c037d8cce040e60d5fe405097e7e9e9b53bfa8aaecc5428a218ce3'],
  ['update-offset-store-DxDxD8C2.mjs', 'b38eecc97cd83106e5103c3bebafbec9fe889a83dd131c86a1e336cf6595f348'],
  ['openclaw-state-db-Bb4Ye1B0.mjs', 'fdf9eb703f625a8fbf87c2975d5f52bf5dbb5cd7f6416d4fab719f9d40d577f7'],
];
function requireSafe(ok) {
  if (!ok) throw new Error('Offset handoff refused');
}
const digest = data => createHash('sha256').update(data).digest('hex');
const sign = (local, body) => createHmac('sha256', local).update('andrea/offset/default/v1\n' + body).digest();
function bot(token) {
  requireSafe(typeof token === 'string' && /^[1-9][0-9]{5,11}:[A-Za-z0-9_-]{30,}$/.test(token));
  return token.split(':')[0];
}
function validId(n) {
  return Number.isSafeInteger(n) && n >= 0 && n < Number.MAX_SAFE_INTEGER;
}

const binding = (body, id, fingerprint) =>
  digest(JSON.stringify(['andrea/source/default/v1', body, id, fingerprint]));

export function snapshot(path, now = Date.now()) {
  const file = lstatSync(path);
  requireSafe(file.isFile() && file.nlink === 1 && realpathSync(path) === path);
  const db = new DatabaseSync(path, { readOnly: true });
  try {
    db.exec('PRAGMA query_only=ON; PRAGMA trusted_schema=OFF; BEGIN');
    const rows = db.prepare("SELECT value_json, created_at, expires_at FROM plugin_state_entries " +
      "WHERE plugin_id='telegram' AND namespace='telegram.update-offsets' AND entry_key='default'").all();
    requireSafe(rows.length === 1);
    const { value_json: json, created_at: created, expires_at: expiry } = rows[0];
    requireSafe(typeof json === 'string' && json.length <= 512 && expiry === null &&
      Number.isSafeInteger(created) && created <= now && now - created < 6 * 86400000);
    const keys = db.prepare('SELECT key FROM json_each(?) ORDER BY key').all(json);
    requireSafe(JSON.stringify(keys.map(row => row.key)) ===
      JSON.stringify(['botId', 'lastUpdateId', 'tokenFingerprint', 'version']));
    const state = JSON.parse(json);
    const cursor = state.lastUpdateId;
    requireSafe(state.version === 3 && validId(cursor) && typeof state.botId === 'string' &&
      /^[1-9][0-9]{5,11}$/.test(state.botId) && typeof state.tokenFingerprint === 'string' &&
      /^[a-f0-9]{16}$/.test(state.tokenFingerprint));
    const queue = db.prepare("SELECT max(event_id) AS newest, " +
      "count(*) FILTER (WHERE status IS NOT 'completed' OR length(event_id) != 16 " +
      "OR event_id GLOB '*[^0-9]*') AS unsafe FROM channel_ingress_events " +
      "WHERE channel_id='telegram' AND account_id='default'").get();
    requireSafe(queue.unsafe === 0 && queue.newest === String(cursor).padStart(16, '0'));
    const body = JSON.stringify([now, cursor]);
    return body + '.' + binding(body, state.botId, state.tokenFingerprint);
  } finally {
    db.close();
  }
}

// The binding checks bot consistency. The supervisor must own the reader pipe.
export function attest(packet, upstream, local, now = Date.now()) {
  requireSafe(bot(upstream) === bot(local) && upstream !== local);
  requireSafe(typeof packet === 'string' && packet.length <= 128 &&
    /^\[[0-9]+,[0-9]+\]\.[a-f0-9]{64}$/.test(packet));
  const [body, proof] = packet.split('.');
  const [issued, cursor] = JSON.parse(body);
  requireSafe(validId(issued) && issued <= now && now - issued < 60000 && validId(cursor));
  requireSafe(timingSafeEqual(Buffer.from(proof, 'hex'),
    Buffer.from(binding(body, bot(upstream), digest(upstream).slice(0, 16)), 'hex')));
  return body + '.' + sign(local, body).toString('hex');
}

export function issue(path, upstream, local, now = Date.now()) {
  return attest(snapshot(path, now), upstream, local, now);
}

export function authenticate(packet, local, now = Date.now()) {
  bot(local);
  requireSafe(typeof packet === 'string' && packet.length <= 128 &&
    /^\[[0-9]+,[0-9]+\]\.[a-f0-9]{64}$/.test(packet));
  const [body, mac] = packet.split('.');
  requireSafe(timingSafeEqual(sign(local, body), Buffer.from(mac, 'hex')));
  const [issued, cursor] = JSON.parse(body);
  requireSafe(Number.isSafeInteger(issued) && issued <= now && now - issued < 60000 && validId(cursor));
  return cursor;
}

export async function seed(packet, local) {
  const cursor = authenticate(packet, local);
  const root = process.env.OPENCLAW_STATE_DIR;
  requireSafe(process.platform === 'linux' && process.getuid() !== 0 && process.getuid() === process.geteuid());
  if (process.env.STATE_DIRECTORY) {
    const parent = realpathSync(process.env.STATE_DIRECTORY);
    const owner = lstatSync(parent);
    requireSafe(root === parent + '/state' && owner.isDirectory() &&
      owner.uid === process.getuid() && !(owner.mode & 0o077));
    mkdirSync(root, { mode: 0o700 });
  }
  const info = lstatSync(root);
  requireSafe(info.isDirectory() && realpathSync(root) === root && info.uid === process.getuid() &&
    !(info.mode & 0o077) && readdirSync(root).length === 0);
  for (const [name, pin] of files) {
    const file = directory + name;
    const s = lstatSync(file);
    requireSafe(s.isFile() && !s.uid && !(s.mode & 0o022) && digest(readFileSync(file)) === pin);
  }
  const [{ i: create }, { r: bind }, { i: save, r: read }, { r: openState }] =
    await Promise.all(files.map(([name]) => import(directory + name)));
  bind({ state: { openKeyedStore: options => create('telegram', options, () => {}) } });
  const config = { accountId: 'default', botToken: local, env: process.env };
  requireSafe(authenticate(packet, local) === cursor);
  // The supervisor holds the poller offline. Fence concurrent seeders even if both
  // observed the same empty directory. Keep the fence on interrupted attempts.
  mkdirSync(root + '/.andrea-offset-seeding', { mode: 0o700 });
  // Initialize the empty schema before the plugin worker tries to open its store.
  openState({ env: process.env });
  requireSafe(realpathSync(root + '/state/openclaw.sqlite') === root + '/state/openclaw.sqlite');
  requireSafe(authenticate(packet, local) === cursor);
  await save({ ...config, updateId: cursor });
  requireSafe(await read(config) === cursor);
  const db = new DatabaseSync(root + '/state/openclaw.sqlite', { readOnly: true });
  try {
    const row = db.prepare("SELECT value_json FROM plugin_state_entries WHERE plugin_id='telegram' " +
      "AND namespace='telegram.update-offsets' AND entry_key='default'").get();
    const value = JSON.parse(row.value_json);
    requireSafe(value.version === 3 && value.botId === bot(local) && value.lastUpdateId === cursor &&
      value.tokenFingerprint === digest(local).slice(0, 16));
  } finally { db.close(); }
}

async function main(mode) {
  requireSafe(process.argv.length === 3 && process.getuid() !== 0 && process.geteuid() === process.getuid());
  const dir = process.env.CREDENTIALS_DIRECTORY;
  if (mode === '--snapshot') {
    requireSafe(!dir && fstatSync(1).isFIFO());
    process.stdout.write(snapshot('/run/andrea-source/openclaw.sqlite'));
    return;
  }
  requireSafe(/^\/run\/credentials\/[a-zA-Z0-9_.@-]+\.service$/.test(dir));
  const credential = name => readFileSync(dir + '/' + name, 'utf8').replace(/\n$/, '');
  const local = credential('telegram-local');
  if (mode === '--export') {
    requireSafe(fstatSync(1).isFIFO());
    const packet = issue('/run/andrea-source/openclaw.sqlite', credential('telegram-upstream'), local);
    process.stdout.write(packet);
  } else {
    requireSafe((mode === '--seed' || mode === '--attest') && fstatSync(0).isFIFO());
    let packet = '';
    for await (const chunk of process.stdin) {
      requireSafe(packet.length + chunk.length <= 128);
      packet += chunk.toString('utf8');
    }
    if (mode === '--attest') {
      requireSafe(fstatSync(1).isFIFO() && readdirSync(dir).length === 2);
      process.stdout.write(attest(packet, credential('telegram-upstream'), local));
    } else {
      requireSafe(readdirSync(dir).length === 1);
      await seed(packet, local);
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv[2]).catch(() => { process.exitCode = 1; });
}
