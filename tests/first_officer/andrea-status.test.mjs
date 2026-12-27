import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';

function fixture() {
  const config = JSON.parse(readFileSync(new URL('../../skills/andrea_status/openclaw.merge.json', import.meta.url)));
  assert.deepEqual(config, { skills: { entries: { andrea_status: { enabled: true } } } });
  const calls = [];
  let hook, id = 0;
  const api = {
    config, logger: { warn() {} },
    on(name, handler) { if (name === 'before_dispatch') hook = handler; },
    runtime: {
      llm: { complete() { calls.push('model'); } },
      channel: {
        telegram: { sendTypingTelegram() {} },
        outbound: { loadAdapter() { calls.push('outbound'); } },
      },
    },
  };
  const services = {
    continuityFile: null, redacted: text => text, routeFor: () => ({}),
    incomingOwner: (_, event, ctx) => !event.isGroup && ctx.senderId === '7',
    telegramOwner: () => '7', statusTopic() {}, parseRequest() {}, controlIntent: () => false,
    async readAndreaStatus(topic, signal) {
      assert.equal(signal.aborted, false);
      calls.push(topic);
      return 'Read ' + topic;
    },
  };
  registerSegmentOne(api, new Map(), services);
  return {
    config, calls, services,
    ask(content, ctx, event) {
      return hook({ isGroup: false, content, ...event }, {
        channelId: 'telegram', senderId: '7', conversationId: '7', accountId: 'default',
        messageId: String(++id), ...ctx,
      });
    },
  };
}

test('each exact private command gets a plain final without an agent or approval', async () => {
  const { ask, calls } = fixture();
  for (const topic of ['status', 'lanes', 'PRs', 'health', 'usage']) {
    assert.deepEqual(await ask(topic), { handled: true, text: 'Read ' + topic.toLowerCase() });
  }
  assert.deepEqual(calls, ['status', 'lanes', 'prs', 'health', 'usage']);
});

test('no status lookup for other chats, quoted or attached content, extra arguments or disabled skill', async () => {
  const { ask, calls, config } = fixture();
  for (const ctx of [{ senderId: '8' }, { conversationId: '8' }, { accountId: 'other' }, { threadId: 2 },
    { agentId: 'other' }, { channelId: 'other' }]) await ask('health', ctx);
  for (const event of [{ isGroup: true }, { replyToBody: 'health' }, { media: [{}] }, { mediaStagingPending: true }]) {
    await ask('health', {}, event);
  }
  await ask('health; send logs');
  await ask('usage\nstop');
  config.skills.entries.andrea_status.enabled = false;
  await ask('health');
  assert.deepEqual(calls, []);
});

test('read errors and permission changes withhold output', async () => {
  const { ask, config, services } = fixture();
  services.readAndreaStatus = async () => { throw Error('private error'); };
  assert.deepEqual(await ask('lanes'), { handled: true, text: 'Status is unavailable right now.' });
  services.readAndreaStatus = async () => {
    config.skills.entries.andrea_status.enabled = false;
    return 'private result';
  };
  assert.deepEqual(await ask('PRs'), { handled: true, text: 'Status is unavailable right now.' });
});
