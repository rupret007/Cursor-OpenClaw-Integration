import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('../../first-officer/grokbot-inbox.mjs', import.meta.url));
const owner = '7';

function fixture(t) {
  const home = mkdtempSync(join(tmpdir(), 'andrea-grokbot-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const env = { HOME: home, FO_GROKBOT_OWNER: owner };
  const run = (args, data) => execFileSync(process.execPath, [cli, '--test-mode', ...args], {
    env, input: JSON.stringify(data), encoding: 'utf8', stdio: 'pipe',
  }).trim();
  const issue = (project = 'Example') => run(['issue'], { project, countsOnly: false });
  const reply = (id, status, result) => run(['reply'], { id, status, result });
  const dir = join(home, 'work/setup/jarvis/grokbot-inbox-test', owner);
  return { home, env, dir, run, issue, reply };
}

test('only a confirmed handoff can progress once to a matching result', t => {
  const { dir, run, issue, reply } = fixture(t);
  const id = issue(), other = issue();
  assert.notEqual(id, other);
  assert.throws(() => reply(id, 'done', 'Too early'));
  assert.throws(() => run(['queued', '0'.repeat(id.length)]));
  run(['queued', id]);
  run(['queued', other]);
  assert.throws(() => run(['queued', id]));
  assert.match(run(['show', id]), /queued/);
  reply(id, 'working', 'Checking the fixtures.');
  assert.match(run(['show', id]), /working.*Checking the fixtures\./s);
  assert.throws(() => reply(id, 'working', 'Repeated progress'));
  reply(id, 'done', 'All three passed.');
  const text = run(['show', id]);
  assert.ok(text.includes(id));
  assert.match(text, /done.*All three passed\./s);
  assert.throws(() => reply(id, 'blocked', 'Overwrite'));
  assert.throws(() => reply(id, 'done', 'All three passed.'));
  assert.throws(() => reply(id, 'working'));
  assert.equal(run(['show', id]), text);
  assert.match(run(['show', other]), /queued/);
  reply(other, 'blocked', 'Missing a fixture.');
  assert.match(run(['show']), /blocked.*Missing a fixture\./s);
  assert.ok(run(['show']).includes(text));
  assert.equal(statSync(dir).mode & 0o777, 0o700);
  for (const name of readdirSync(dir)) {
    assert.equal(statSync(join(dir, name)).mode & 0o777, 0o600);
    assert.ok([id, other].includes(JSON.parse(readFileSync(join(dir, name))).id));
  }
});

test('unknown, malformed and action-bearing replies create no files', t => {
  const { dir, run, issue } = fixture(t);
  const id = issue();
  run(['queued', id]);
  const before = readdirSync(dir);
  for (const data of [
    { id: '0'.repeat(id.length), status: 'done', result: 'Unknown' },
    { id: '../handoff', status: 'done', result: 'Outside' },
    { id, status: 'queued' }, { id, status: 'approved' }, { id, status: 'done', result: '  ' },
    { id, status: 'blocked', result: 'x'.repeat(5000) },
    { id, status: 'done', result: 'Ok', send: true },
  ]) assert.throws(() => run(['reply'], data));
  assert.deepEqual(readdirSync(dir), before);
  assert.match(run(['show', id]), /queued/);
});

test('protected project or result reveals counts only, including later replies', t => {
  const { dir, run, issue, reply } = fixture(t);
  const a = issue('Console-IQ'), b = issue();
  for (const id of [a, b]) run(['queued', id]);
  reply(a, 'blocked', 'Protected details');
  reply(b, 'working', 'Console IQ details');
  reply(b, 'done', 'Other details');
  for (const id of [a, b]) assert.equal(run(['show', id]), '1 handoff · 1 result');
  assert.doesNotMatch(run(['show']), /details|blocked|working|done/i);
  for (const name of readdirSync(dir)) {
    assert.doesNotMatch(readFileSync(join(dir, name), 'utf8'), /details|console/i);
  }
});
