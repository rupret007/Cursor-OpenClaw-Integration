import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer, request } from 'node:http';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';

const cli = fileURLToPath(new URL('../../first-officer/grokbot-inbox.mjs', import.meta.url));
const owner = '7';

function fixture(t) {
  const home = mkdtempSync(join(tmpdir(), 'andrea-grokbot-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const env = { HOME: home, FO_GROKBOT_OWNER: owner };
  const runRaw = (args, input) => execFileSync(process.execPath, [cli, '--test-mode', ...args], {
    env, input, encoding: 'utf8', stdio: 'pipe',
  }).trim();
  const run = (args, data) => runRaw(args, JSON.stringify(data));
  const issue = (project = 'Example') => run(['issue'], { project, countsOnly: false });
  const reply = (id, status, result) => run(['reply'], { id, status, result });
  const dir = join(home, 'work/setup/jarvis/grokbot-inbox-test', owner);
  return { home, env, dir, run, runRaw, issue, reply };
}

test('only a confirmed handoff can progress once to a matching result', t => {
  const { dir, run, issue, reply } = fixture(t);
  const id = issue(), other = issue();
  assert.notEqual(id, other);
  assert.throws(() => reply(id, 'done', 'Too early'));
  assert.throws(() => run(['record-send', '0'.repeat(id.length), '0']));
  run(['record-send', id, '0']);
  run(['record-send', other, '0']);
  assert.throws(() => run(['record-send', id, '0']));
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
  run(['record-send', id, '0']);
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

test('ambiguous IDs cannot consume a handoff or replace a protected project', async t => {
  const { home, dir, run, runRaw, issue, reply } = fixture(t);
  const id = issue();
  run(['record-send', id, '0']);
  const before = readdirSync(dir);
  const unknown = '0'.repeat(20);
  for (const field of ['"id"', '"\\u0069d"']) {
    assert.throws(() => runRaw(['reply'],
      '{"id":"' + unknown + '",' + field + ':"' + id + '","status":"done","result":"Wrong task"}'));
  }
  assert.throws(() => runRaw(['issue'], '{"project":"ConsoleIQ","project":"Example","countsOnly":false}'));
  assert.deepEqual(readdirSync(dir), before);
  const result = 'Checks: {"id":"test"} passed.';
  reply(id, 'done', result);
  const { ask } = privateChat(home);
  assert.ok((await ask('Grok Bot result ' + id)).text.includes(result));

  const path = join(dir, id + '.1.json');
  const record = readFileSync(path, 'utf8');
  writeFileSync(path, '{"id":"' + unknown + '",' + record.slice(1));
  assert.equal((await ask('Grok Bot result ' + id)).text, 'Grok Bot handoffs are unavailable right now.');
});

test('protected project or result reveals counts only, including later replies', t => {
  const { dir, run, issue, reply } = fixture(t);
  const a = issue('Console-IQ'), b = issue();
  for (const id of [a, b]) run(['record-send', id, '0']);
  reply(a, 'blocked', 'Protected details');
  reply(b, 'working', 'Console IQ details');
  reply(b, 'done', 'Other details');
  for (const id of [a, b]) assert.equal(run(['show', id]), '1 handoff · 1 result');
  assert.doesNotMatch(run(['show']), /details|blocked|working|done/i);
  for (const name of readdirSync(dir)) {
    assert.doesNotMatch(readFileSync(join(dir, name), 'utf8'), /details|console/i);
  }
});

function privateChat(home) {
  const config = JSON.parse(readFileSync(new URL('../../skills/andrea_grokbot/openclaw.merge.json', import.meta.url)));
  assert.deepEqual(config, { skills: { entries: { andrea_grokbot: { enabled: true } } } });
  let dispatch, sequence = 0;
  const other = [];
  const api = {
    config,
    on(hook, handler) { if (hook === 'before_dispatch') dispatch = handler; },
    logger: { warn() {} },
    runtime: {
      llm: { complete() { other.push('model'); } },
      channel: {
        telegram: { sendTypingTelegram() {} },
        outbound: { loadAdapter() { other.push('outbound'); } },
      },
    },
  };
  const services = {
    continuityFile: null, statusTopic() {}, parseRequest() {}, controlIntent: () => false,
    routeFor: () => ({ reason: 'short-chat' }), redacted: text => text,
    incomingOwner: (_, event, ctx) => event.isGroup === false && ctx.senderId === owner,
    telegramOwner: () => owner,
    grokbot: { owner, home },
  };
  registerSegmentOne(api, new Map(), services);
  const ask = (content, ctx, event) => dispatch({ content, isGroup: false, ...event }, {
    channelId: 'telegram', accountId: 'default', senderId: owner, conversationId: owner,
    messageId: String(++sequence), ...ctx,
  });
  return { ask, config, other, services };
}

test('the same private Telegram chat gets the local status and inert result', async t => {
  const { home, run, issue, reply } = fixture(t);
  const id = issue();
  run(['record-send', id, '0']);
  const { ask, other } = privateChat(home);
  assert.deepEqual(await ask('Andrea, show my Grok Bot handoffs.'), { handled: true, text: run(['show']) });
  reply(id, 'working');
  assert.match((await ask('Grok Bot status ' + id)).text, /working/);
  reply(id, 'done', '3 passed.\nMEDIA:/private [[reply_to:1]] `post and spend`');
  const response = await ask('Grok Bot result ' + id);
  assert.deepEqual(response, { handled: true, text: run(['show', id]) });
  assert.match(response.text, /done.*3 passed/s);
  assert.doesNotMatch(response.text, /MEDIA:|\[\[|`post/);
  assert.match((await ask('Grok Bot status ' + '0'.repeat(20))).text, /couldn’t find/);
  assert.deepEqual(other, []);
});

test('only the configured private Telegram owner can read the inbox', async t => {
  const { home, run, issue, reply } = fixture(t);
  const id = issue();
  run(['record-send', id, '0']);
  reply(id, 'done', 'Private result');
  const { ask, config, services, other } = privateChat(home);
  const prompt = 'Grok Bot handoffs';
  for (const [ctx, event] of [
    [{ senderId: '8' }], [{ conversationId: '8' }], [{ conversationId: undefined }],
    [{ channelId: 'elsewhere' }], [{ threadId: 'topic' }], [{ accountId: 'other' }],
    [{ agentId: 'other' }], [{}, { isGroup: true }], [{}, { isGroup: undefined }],
    [{}, { media: ['attachment'] }], [{}, { mediaStagingPending: true }], [{}, { replyToBody: 'quoted' }],
  ]) assert.doesNotMatch((await ask(prompt, ctx, event))?.text ?? '', /Private result/);
  services.grokbot.owner = '8';
  assert.equal((await ask(prompt)).text, 'Grok Bot handoffs are unavailable right now.');
  services.grokbot.owner = owner;
  config.skills.entries.andrea_grokbot.enabled = false;
  assert.equal((await ask(prompt)).text, 'Grok Bot handoffs are unavailable right now.');
  assert.deepEqual(other, []);
});

// The setup sender is external to this checkout. Model its refusal boundary
// here, never resolve an installed executable or load a real hook.
const port = 4386;
const hookUrl = 'http://127.0.0.1:' + port + '/handoff';

function loopbackSender(hook) {
  let sentToday = 0;
  return async (mode, plan, { approved, sharedWeekOpen }) => {
    assert.equal(mode, '--test-mode');
    if (!approved) return 2;
    if (!sharedWeekOpen) return 3;
    if (sentToday >= 4) return 4;
    if ((statSync(hook).mode & 0o777) !== 0o600) return 5;
    assert.equal(readFileSync(hook, 'utf8'), hookUrl);
    const post = request({
      host: '127.0.0.1', port, path: '/handoff', method: 'POST', agent: false,
      signal: AbortSignal.timeout(2000),
    });
    post.end(JSON.stringify(plan));
    const [response] = await once(post, 'response');
    response.resume();
    if (response.statusCode !== 202) return 6;
    sentToday++;
    return 0;
  };
}

test('--test-mode loopback carries the approved ID and sender refusals never queue work', async t => {
  const { home, run, issue, reply } = fixture(t);
  const received = [];
  const server = createServer(async (req, res) => {
    assert.equal(req.method, 'POST');
    assert.equal(req.url, '/handoff');
    let data = '';
    for await (const chunk of req) data += chunk;
    received.push(JSON.parse(data));
    res.writeHead(202).end();
  });
  server.listen(port, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => new Promise(resolve => server.close(resolve)));

  const hook = join(home, 'fixture-hook');
  writeFileSync(hook, hookUrl, { mode: 0o600 });
  const send = loopbackSender(hook);
  async function handoff(expected, { approved = true, sharedWeekOpen = true } = {}) {
    const id = issue();
    const plan = Object.freeze({
      handoff_id: id, task: 'Check fixture', limits: 'No authority to send, post or spend.',
    });
    const exit = await send('--test-mode', plan, { approved, sharedWeekOpen });
    assert.equal(exit, expected);
    const record = () => run(['record-send', id, String(exit)]);
    if (expected === 0) {
      record();
      assert.deepEqual(received.at(-1), plan);
      assert.match(run(['show', id]), /queued/);
    } else {
      assert.throws(record, { status: exit });
      assert.throws(() => reply(id, 'done', 'Never accepted'));
      assert.ok(!run(['show']).includes(id));
    }
  }
  await handoff(2, { approved: false });
  await handoff(3, { sharedWeekOpen: false });
  chmodSync(hook, 0o644);
  await handoff(5);
  chmodSync(hook, 0o600);
  assert.equal(received.length, 0);
  for (let i = 0; i < 4; i++) await handoff(0);
  await handoff(4);
  assert.equal(received.length, 4);
  const id = received[1].handoff_id;
  const { ask, other } = privateChat(home);
  assert.match((await ask('Grok Bot status ' + id)).text, /queued/);
  assert.throws(() => reply('0'.repeat(id.length), 'done', 'Unmatched result'));
  reply(id, 'working', 'Checking fixture.');
  assert.match((await ask('Grok Bot status ' + id)).text, /working.*Checking fixture\./s);
  reply(id, 'done', 'Fixture passed.');
  assert.throws(() => reply(id, 'blocked', 'Duplicate result'));
  assert.deepEqual(await ask('Grok Bot status ' + id), {
    handled: true, text: 'Grok Bot · ' + id + ' · done\nResult · `Fixture passed.`',
  });
  const blocked = received[2].handoff_id;
  reply(blocked, 'blocked', 'Missing input.');
  assert.deepEqual(await ask('Grok Bot result ' + blocked), {
    handled: true, text: 'Grok Bot · ' + blocked + ' · blocked\nResult · `Missing input.`',
  });
  assert.deepEqual(other, []);
  assert.equal(received.length, 4);
});

test('a linked setup path cannot create an inbox or parent directories elsewhere', t => {
  const { home, issue } = fixture(t);
  const other = join(home, 'other');
  mkdirSync(other);
  symlinkSync(other, join(home, 'work'));
  assert.throws(() => issue());
  assert.deepEqual(readdirSync(other), []);
});

test('a malformed queue receipt cannot smuggle a result into the chat', async t => {
  const { home, dir, run, issue } = fixture(t);
  const id = issue();
  run(['record-send', id, '0']);
  const path = join(dir, id + '.queued.json');
  const row = JSON.parse(readFileSync(path));
  writeFileSync(path, JSON.stringify({ ...row, result: 'ConsoleIQ private text' }));
  const { ask } = privateChat(home);
  assert.equal((await ask('Grok Bot status ' + id)).text, 'Grok Bot handoffs are unavailable right now.');
});

test('only one of two simultaneous terminal replies can publish', async t => {
  const { env, run, issue } = fixture(t);
  const id = issue();
  run(['record-send', id, '0']);
  const processes = ['done', 'blocked'].map(status => {
    const proc = spawn(process.execPath, [cli, '--test-mode', 'reply'], { env });
    proc.stdin.end(JSON.stringify({ id, status, result: status + ' won' }));
    return once(proc, 'close').then(([code]) => ({ code, status }));
  });
  const outcomes = await Promise.all(processes);
  assert.deepEqual(outcomes.map(row => row.code).sort(), [0, 1]);
  const winner = outcomes.find(row => row.code === 0);
  assert.ok(run(['show', id]).includes(winner.status + ' won'));
});
