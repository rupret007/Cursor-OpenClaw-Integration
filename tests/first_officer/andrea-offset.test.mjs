import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { createHash, randomBytes } from 'node:crypto';
import { mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { issue, authenticate, snapshot, attest } from '../../first-officer/andrea-offset.mjs';

const token = (bot = '123456') => bot + ':' + randomBytes(32).toString('hex');
const upstream = token();
const local = token();
const now = Date.now();
const cursor = 101;

function fixture(t) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'handoff-')));
  const path = join(root, 'offset.sqlite');
  const db = new DatabaseSync(path);
  t.after(() => { db.close(); rmSync(root, { recursive: true, force: true }); });
  db.exec('CREATE TABLE plugin_state_entries(plugin_id, namespace, entry_key, value_json, created_at, expires_at);' +
    'CREATE TABLE channel_ingress_events(channel_id, account_id, event_id, status)');
  const state = { version: 3, lastUpdateId: cursor, botId: '123456',
    tokenFingerprint: createHash('sha256').update(upstream).digest('hex').slice(0, 16) };
  for (const key of ['default', 'other']) {
    db.prepare('INSERT INTO plugin_state_entries VALUES (?,?,?,?,?,NULL)').run(
      'telegram', 'telegram.update-offsets', key, JSON.stringify(state), now);
    db.prepare('INSERT INTO channel_ingress_events VALUES (?,?,?,?)').run(
      'telegram', key, String(key === 'default' ? cursor : 200).padStart(16, '0'),
      key === 'default' ? 'completed' : 'pending');
  }
  return { db, path, state };
}

test('handoff authenticates only the completed default cursor without touching the source', t => {
  const { db, path } = fixture(t);
  const version = db.prepare('PRAGMA data_version').get().data_version;
  const packet = issue(path, upstream, local, now);
  assert.equal(authenticate(packet, local, now), cursor);
  assert.equal(db.prepare('PRAGMA data_version').get().data_version, version);
  assert.throws(() => authenticate(packet, token(), now));
  assert.throws(() => authenticate(packet.replace(',101]', ',102]'), local, now));
  assert.throws(() => authenticate(packet, local, now - 1));
  assert.throws(() => authenticate(packet, local, now + 60000));
  assert.throws(() => issue(path, upstream, upstream, now));
  assert.throws(() => issue(path, token(), local, now));
  assert.throws(() => issue(path, upstream, token('555555'), now));
  assert.throws(() => issue(path, upstream, local, now + 6 * 86400000));
});

test('unknown, stale, out-of-order or incomplete ingress is never advanced', t => {
  for (const sql of [
    "UPDATE channel_ingress_events SET status='failed'",
    "UPDATE channel_ingress_events SET status='pending'",
    "UPDATE channel_ingress_events SET event_id='0000000000000102'",
    "UPDATE channel_ingress_events SET event_id='0000000000000100'",
    "UPDATE channel_ingress_events SET event_id='invalid'",
    'DELETE FROM channel_ingress_events',
    "UPDATE plugin_state_entries SET entry_key='other'",
    'UPDATE plugin_state_entries SET expires_at=1',
    'UPDATE plugin_state_entries SET created_at=created_at+1',
    "UPDATE plugin_state_entries SET value_json='{}'",
    "UPDATE plugin_state_entries SET value_json=replace(value_json,'{','{\"version\":1,')",
    "UPDATE plugin_state_entries SET value_json=json_set(value_json,'$.version',2)",
    "UPDATE plugin_state_entries SET value_json=json_set(value_json,'$.botId','555555')",
    'INSERT INTO plugin_state_entries SELECT * FROM plugin_state_entries',
  ]) {
    const { db, path } = fixture(t);
    db.exec(sql);
    assert.throws(() => issue(path, upstream, local, now));
  }
});

test('separate snapshot and verifier preserve the original cursor without exposing identity', t => {
  const { path, state } = fixture(t);
  const record = snapshot(path, now);
  assert.equal(record.split('.')[0], JSON.stringify([now, cursor]));
  assert.equal(record.split('.')[1].length, 64);
  assert.equal(record.includes(state.tokenFingerprint), false);
  assert.equal(attest(record, upstream, local, now), issue(path, upstream, local, now));
  assert.throws(() => authenticate(record, local, now));
  assert.throws(() => attest(record, token(), local, now));
  assert.throws(() => attest(record, upstream, upstream, now));
  assert.throws(() => attest(record, upstream, token('555555'), now));
  assert.throws(() => attest(record, upstream, local, now - 1));
  assert.throws(() => attest(record, upstream, local, now + 60000));
  assert.throws(() => attest(record.replace(',101]', ',102]'), upstream, local, now));
  assert.throws(() => attest(record + 'x', upstream, local, now));
  const packet = attest(record, upstream, local, now + 59999);
  assert.throws(() => authenticate(packet, local, now + 60000));
});
