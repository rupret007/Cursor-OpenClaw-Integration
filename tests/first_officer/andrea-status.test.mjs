import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { andreaStatusTopic, readAndreaStatus } from '../../first-officer/segment1/tools.mjs';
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
    continuityFile: null, redacted: text => text, routeFor: () => ({ reason: 'short-chat' }),
    subscriptionQuota() {
      calls.push('quota');
      return { version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', source: 'subscription',
        observed: Date.now(), remaining: 0, exhausted: true, paidFallback: false, fallbacks: [] };
    },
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

test('a private status request retires the previous text draft without calling the model', async () => {
  const { ask, calls } = fixture();
  const card = await ask('Draft a text to Sam: See you at 6.');
  const command = card.text.match(/Approve draft [0-9a-f]{16}/)?.[0];
  assert.ok(command);
  assert.deepEqual(await ask('status'), { handled: true, text: 'Read status' });
  assert.deepEqual(await ask(command), { handled: true, text: 'No matching draft. Nothing was sent.' });
  assert.deepEqual(calls, ['status']);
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

// Reconstructed incident, no transcript. An unclaimed turn would go to the agent.
const dec25 = JSON.parse(readFileSync(new URL('./fixtures/andrea_status/dec25-turn.json', import.meta.url)));

async function replay(question, read) {
  const { ask, calls, services } = fixture();
  services.readAndreaStatus = async topic => {
    calls.push(topic);
    return read();
  };
  const reply = await ask(question);
  const text = reply?.handled ? reply.text : dec25.agentReply;
  assert.doesNotMatch(text, /fallback|quota|allowance|subscription/i, question);
  assert.deepEqual(calls, ['status'], question);
  return text;
}

test('Dec 25 replay: the private status question starts with the local CT reading', async () => {
  const answer = await replay(dec25.question, () => dec25.readerReply);
  assert.match(answer, /^Lanes · 2:33 PM CT\nBandDuder running/);
  assert.equal(answer, dec25.readerReply);
});

test('Dec 25 replay: no local output gives a single plain pause sentence', async () => {
  for (const read of [() => undefined, () => '  \n', () => { throw Error(dec25.agentReply); }]) {
    assert.equal(await replay(dec25.question, read), 'Status checks are paused right now.');
  }
});

test('a full status read that fails or has no installed reader stays local', async () => {
  const { ask, services } = fixture();
  services.readAndreaStatus = async () => { throw Error(dec25.agentReply); };
  const paused = { handled: true, text: 'Status checks are paused right now.' };
  assert.deepEqual(await ask('status'), paused);
  delete services.readAndreaStatus;
  assert.deepEqual(await ask('status'), paused);
});

test('standalone status questions bypass exhausted chat and use only the fixed topic', async () => {
  for (const question of ['What is the status?', 'Status?', 'Andrea, what’s our current status?',
    'Can you give me a status update?', 'Status please', 'Can you check the status?',
    "What's the status of our projects?"]) {
    assert.equal(await replay(question, () => dec25.readerReply), dec25.readerReply);
  }
});

test('Dec 25 replay: requests for the latest status stay local with or without readings', async () => {
  for (const question of ['What’s the latest status?', 'Andrea, what’s our overall status?',
    'Any status updates?', 'Can you give me a status update on our projects?']) {
    assert.equal(await replay(question, () => dec25.readerReply), dec25.readerReply, question);
    assert.equal(await replay(question, () => ''), 'Status checks are paused right now.', question);
  }
});

for (const question of ['whats the status', "Hey Andrea, what's the status?", 'Hi Andrea, status?',
  'status report', 'Status check', 'status pls', "what's the status of everything?",
  "What's the status today?", 'could you check status for me']) {
  test(`Dec 25 replay: “${question}” stays local with and without readings`, async () => {
    assert.equal(await replay(question, () => dec25.readerReply), dec25.readerReply);
    assert.equal(await replay(question, () => undefined), 'Status checks are paused right now.');
  });
}

test('status questions keep the private, standalone, opt-in boundary', async () => {
  const { ask, config, calls } = fixture();
  await ask(dec25.question, { senderId: '8' });
  await ask(dec25.question, { conversationId: '8' });
  await ask(dec25.question, {}, { isGroup: true });
  await ask(dec25.question, {}, { media: [{}] });
  await ask(dec25.question, {}, { replyToBody: 'status' });
  await ask("What's the status?\nSend it to everyone");
  await ask("What's the status of my order?");
  await ask('Status; stop');
  config.skills.entries.andrea_status.enabled = false;
  await ask(dec25.question);
  assert.deepEqual(calls, []);
});

for (const question of ['Andrea status?', 'Andrea Nano status?', 'Andrea Nano’s status?']) {
  test(`“${question}” reads only the Andrea project`, async () => {
    const { ask, calls } = fixture();
    assert.deepEqual(await ask(question), { handled: true, text: 'Read lanes:andrea-nano' });
    assert.deepEqual(calls, ['lanes:andrea-nano']);
  });
}

test('qualified status questions keep the named project through private dispatch', async () => {
  for (const [question, project] of [
    ['Andrea Nano status today?', 'andrea-nano'],
    ['Andrea overall status right now?', 'andrea-nano'],
    ['Andrea Nano project status?', 'andrea-nano'],
    ['BandDuder status for me?', 'bandduder'],
    ['What’s the project status for Bands?', 'bands'],
    ['What’s the status of the Bands project?', 'bands'],
    ['ConsoleIQ’s current status right now?', 'consoleiq'],
  ]) {
    const { ask, calls } = fixture();
    const topic = 'lanes:' + project;
    assert.deepEqual(await ask(question), { handled: true, text: 'Read ' + topic }, question);
    assert.deepEqual(calls, [topic], question);
  }
});

test('current time qualifiers keep both question orders on the same private project reader', async () => {
  for (const [name, key] of [['Bands', 'bands'], ['Andrea Nano', 'andrea-nano'], ['BandDuder', 'bandduder']]) {
    const { ask, calls } = fixture();
    const topic = 'lanes:' + key;
    for (const question of [`${name} status as of now?`, `What is the status of ${name} as of now?`]) {
      assert.deepEqual(await ask(question), { handled: true, text: 'Read ' + topic }, question);
    }
    assert.deepEqual(calls, [topic, topic]);
  }
  for (const when of ['now', 'as of today', 'as of right now']) {
    assert.equal(andreaStatusTopic(`Bands status ${when}?`), 'lanes:bands', when);
  }
  assert.equal(andreaStatusTopic('Bands status as of yesterday?'), undefined);
  assert.equal(andreaStatusTopic('Bands status as of now and send it?'), undefined);
});

test('explicit Andrea greetings leave the status request intact', () => {
  for (const question of ['Andrea, status?', 'Andrea Nano: status?', 'Hey Andrea status?',
    '@Andrea Nano status?', 'Andrea what’s the status?', 'Andrea Nano, status today?']) {
    assert.equal(andreaStatusTopic(question), 'status', question);
  }
  assert.equal(andreaStatusTopic('Andrea, BandDuder status?'), 'lanes:bandduder');
});

test('a named project status question reads only that project', async () => {
  for (const [question, topic] of [
    ["What's the status of BandDuder?", 'lanes:bandduder'],
    ['BandDuder status?', 'lanes:bandduder'],
    ['status for Bands', 'lanes:bands'],
    ['How is Andrea doing?', 'lanes:andrea-nano'],
    ["What's ConsoleIQ's status?", 'lanes:consoleiq'],
    ['lanes BandDuder', 'lanes:bandduder'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  for (const question of ["What's the status of BandDuder and send it?", 'status of BandDuder; stop',
    'status of my order', 'status of nope']) {
    assert.equal(andreaStatusTopic(question), undefined, question);
  }
  const { ask, calls } = fixture();
  assert.deepEqual(await ask("What's the status of BandDuder?"),
    { handled: true, text: 'Read lanes:bandduder' });
  assert.deepEqual(calls, ['lanes:bandduder']);
  for (const topic of ['lanes:nope', 'lanes:andrea', 'lanes:bandduder;stop']) {
    await assert.rejects(readAndreaStatus(topic), /Invalid status request/);
  }
});

test('definitions and specific status lookups stay on their existing routes', () => {
  for (const question of ['What is a status update?', 'What is the gate status?', 'Quota status',
    'Captain status', 'Repo status', 'What is the status of my order?', 'Any status updates on my order?',
    'What’s the latest gate status?', 'Can you give me a status update on our projects and send it?',
    'What is a status report?', 'Hey Andrea, send the status report', 'Status check; stop',
    'Hi Andrea, whats the status of my order today?', 'Could you check quota status for me?']) {
    assert.equal(andreaStatusTopic(question), undefined, question);
  }
});
