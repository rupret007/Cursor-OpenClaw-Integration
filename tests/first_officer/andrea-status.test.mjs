import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { andreaStatusTopic, mixedStatusTopic, readAndreaStatus, validStatusTopic } from '../../first-officer/segment1/tools.mjs';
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

test('replay: a fictional project gets a short clarification with no project summary', async () => {
  for (const question of ['What’s the status of Project Zephyr?', 'Zephyr status?',
    'How is Project Zephyr doing?', 'Status for Project Zephyr', 'lanes Zephyr',
    'What’s Zephyr’s status?']) {
    const { ask, calls, services } = fixture();
    services.readAndreaStatus = async (topic) => {
      calls.push(topic);
      return dec25.readerReply;
    };
    const reply = await ask(question);
    assert.equal(andreaStatusTopic(question), 'unknown-project', question);
    assert.deepEqual(reply, { handled: true,
      text: 'I don’t recognize that project. Which project do you mean?' }, question);
    assert.deepEqual(calls, [], question);
    assert.doesNotMatch(reply.text, /Lanes|BandDuder|ConsoleIQ|Open PRs|running|waiting|unavailable/i, question);
  }
  for (const name of ['BandDuder', 'Bands', 'Andrea', 'ConsoleIQ']) {
    assert.notEqual(andreaStatusTopic(`What is the status of ${name}?`), 'unknown-project', name);
  }
});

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

test('project status questions match mixed-case project names identically', async () => {
  const variants = [
    "What's the status of BandDuder?",
    "What's the status of bandduder?",
    "What's the status of BANDDUDER?",
  ];
  const answers = [];
  for (const question of variants) {
    const { ask, calls } = fixture();
    answers.push(await ask(question));
    assert.deepEqual(calls, ['lanes:bandduder'], question);
  }
  assert.deepEqual(answers, Array(3).fill({ handled: true, text: 'Read lanes:bandduder' }));
  for (const question of ['BandDuder status?', 'BANDDUDER status?', "ConsoleIQ's status?", 'CONSOLEIQ status?']) {
    assert.equal(andreaStatusTopic(question), question.toLowerCase().startsWith('console') ? 'lanes:consoleiq' : 'lanes:bandduder', question);
  }
});

for (const question of ['Andrea status?', 'Andrea status today?', 'Andrea status right now?',
  'Andrea Nano status?', 'Andrea Nano’s status?']) {
  test(`“${question}” reads only the Andrea project`, async () => {
    const { ask, calls } = fixture();
    assert.deepEqual(await ask(question), { handled: true, text: 'Read lanes:andrea-nano' });
    assert.deepEqual(calls, ['lanes:andrea-nano']);
  });
}

test('Andrea joined to another project keeps its place in the status reply', async () => {
  const { ask, calls } = fixture();
  for (const [question, topic] of [
    ['Andrea and Bands status?', 'lanes:andrea-nano,bands'],
    ['Andrea Nano and Bands status?', 'lanes:andrea-nano,bands'],
    ['Bands and Andrea status?', 'lanes:bands,andrea-nano'],
  ]) {
    assert.deepEqual(await ask(question), { handled: true, text: 'Read ' + topic }, question);
  }
  assert.deepEqual(calls, ['lanes:andrea-nano,bands', 'lanes:andrea-nano,bands', 'lanes:bands,andrea-nano']);
});

test('explicit Andrea greetings leave the status request intact', () => {
  for (const question of ['Andrea, status?', 'Andrea, status today?', 'Andrea Nano: status?', 'Hey Andrea status?',
    '@Andrea Nano status?', 'Andrea what’s the status?']) {
    assert.equal(andreaStatusTopic(question), 'status', question);
  }
  assert.equal(andreaStatusTopic('Andrea, BandDuder status?'), 'lanes:bandduder');
});

test('a named project status question reads only that project', async () => {
  for (const [question, topic] of [
    ["What's the status of BandDuder?", 'lanes:bandduder'],
    ['BandDuder status?', 'lanes:bandduder'],
    ['status for Bands', 'lanes:bands'],
    ['status for Bands right now?', 'lanes:bands'],
    ['How is Andrea doing?', 'lanes:andrea-nano'],
    ["What's ConsoleIQ's status?", 'lanes:consoleiq'],
    ['lanes BandDuder', 'lanes:bandduder'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  for (const question of ["What's the status of BandDuder and send it?", 'status of BandDuder; stop',
    'status of my order', 'status of \tBands?', 'lanes:\nBandDuder?']) {
    assert.equal(andreaStatusTopic(question), undefined, question);
  }
  assert.equal(andreaStatusTopic('status of nope'), 'unknown-project');
  const { ask, calls } = fixture();
  assert.deepEqual(await ask('status of nope'), { handled: true,
    text: 'I don’t recognize that project. Which project do you mean?' });
  assert.deepEqual(calls, []);
  assert.deepEqual(await ask("What's the status of BandDuder?"),
    { handled: true, text: 'Read lanes:bandduder' });
  assert.deepEqual(calls, ['lanes:bandduder']);
  for (const topic of ['lanes:nope', 'lanes:andrea', 'lanes:bandduder;stop']) {
    await assert.rejects(readAndreaStatus(topic), /Invalid status request/);
  }
});

test('a status question naming two projects reads only those two', async () => {
  for (const [question, topic] of [
    ["What's the status of BandDuder and Bands?", 'lanes:bandduder,bands'],
    ['BandDuder and ConsoleIQ status?', 'lanes:bandduder,consoleiq'],
    ['status for Bands, ConsoleIQ', 'lanes:bands,consoleiq'],
    ['lanes Andrea and BandDuder', 'lanes:andrea-nano,bandduder'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  for (const question of ["What's the status of BandDuder, Bands and ConsoleIQ?",
    'status of BandDuder and Bands and send it', 'status of BandDuder and Bands; stop']) {
    assert.equal(andreaStatusTopic(question), undefined, question);
  }
  const { ask, calls } = fixture();
  assert.deepEqual(await ask("What's the status of BandDuder and Bands?"),
    { handled: true, text: 'Read lanes:bandduder,bands' });
  assert.deepEqual(calls, ['lanes:bandduder,bands']);
  for (const topic of ['lanes:bandduder,bands,consoleiq',
    'lanes:bandduder,nope', 'lanes:bandduder,']) {
    await assert.rejects(readAndreaStatus(topic), /Invalid status request/);
  }
});

test('a status question naming two projects keeps the requested order', async () => {
  const forward = "What's the status of BandDuder and ConsoleIQ?";
  const reverse = "What's the status of ConsoleIQ and BandDuder?";
  assert.equal(andreaStatusTopic(forward), 'lanes:bandduder,consoleiq');
  assert.equal(andreaStatusTopic(reverse), 'lanes:consoleiq,bandduder');
  const first = fixture();
  const firstReply = await first.ask(forward);
  assert.deepEqual(firstReply, { handled: true, text: 'Read lanes:bandduder,consoleiq' });
  const second = fixture();
  const secondReply = await second.ask(reverse);
  assert.deepEqual(secondReply, { handled: true, text: 'Read lanes:consoleiq,bandduder' });
  assert.deepEqual(first.calls, ['lanes:bandduder,consoleiq']);
  assert.deepEqual(second.calls, ['lanes:consoleiq,bandduder']);
});

test('a status question repeating a project name returns it only once', async () => {
  for (const [question, topic] of [
    ["What's the status of BandDuder and BandDuder?", 'lanes:bandduder'],
    ['BandDuder, BandDuder status?', 'lanes:bandduder'],
    ["What's the status of Andrea and Andrea Nano?", 'lanes:andrea-nano'],
    ['status of BandDuder, Bands and BandDuder', 'lanes:bandduder,bands'],
    ['lanes Bands and Bands', 'lanes:bands'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  assert.equal(andreaStatusTopic("What's the status of BandDuder, Bands and ConsoleIQ?"), undefined);
  assert.equal(validStatusTopic('lanes:bandduder,bandduder'), true);
  const { ask, calls } = fixture();
  assert.deepEqual(await ask("What's the status of BandDuder and BandDuder?"),
    { handled: true, text: 'Read lanes:bandduder' });
  assert.deepEqual(calls, ['lanes:bandduder']);
});

test('replay: a shorthand matching two fixture projects asks which one without selecting either', async () => {
  const three = JSON.parse(readFileSync(
    new URL('./fixtures/andrea_status/three-projects.json', import.meta.url)));
  const names = three.status.map(line => /^- ([a-z0-9-]+):/.exec(line)?.[1]).filter(Boolean);
  assert.deepEqual(names.filter(name => name.startsWith('band')), ['bandduder', 'bands']);

  const { ask, calls, services } = fixture();
  services.readAndreaStatus = async topic => {
    calls.push(topic);
    return 'Read ' + topic;
  };
  const questions = ["What's the status of band?", 'band status?', 'band status today?', 'How is band doing?'];
  for (const question of questions) {
    assert.equal(andreaStatusTopic(question), 'ambiguous-project', question);
    const reply = await ask(question);
    assert.deepEqual(reply, { handled: true,
      text: 'That project name matches more than one project. Which project do you mean?' }, question);
    assert.doesNotMatch(reply.text, /BandDuder|Bands|Lanes|running|waiting|Read /i, question);
  }
  assert.deepEqual(calls, []);
  assert.equal(andreaStatusTopic('status of bandd'), 'lanes:bandduder');
  assert.equal(andreaStatusTopic('status of console'), 'lanes:consoleiq');
});

test('an exact project name wins over a longer project sharing its prefix', () => {
  const atlas = JSON.parse(readFileSync(
    new URL('./fixtures/andrea_status/atlas-projects.json', import.meta.url)));
  const projects = new Map(atlas.aliases);
  for (const [question, topic] of [
    ["What's the status of Atlas?", 'lanes:atlas'],
    ['Atlas status?', 'lanes:atlas'],
    ["What's the status of Atlas Blue?", 'lanes:atlas-blue'],
    ['status for atlas blue', 'lanes:atlas-blue'],
    ['status of atl', 'ambiguous-project'],
    ['status of atlas b', 'lanes:atlas-blue'],
  ]) {
    assert.equal(andreaStatusTopic(question, projects), topic, question);
  }
  assert.equal(validStatusTopic('lanes:atlas', projects), true);
  assert.equal(validStatusTopic('lanes:atlas-blue', projects), true);
});

test('replay: a whitespace-only project filter asks for a project name', async () => {
  const { ask, calls, services } = fixture();
  services.readAndreaStatus = async topic => {
    calls.push(topic);
    return 'Read ' + topic;
  };
  for (const question of ['lanes:   ', "What's the status of   ?", 'status for   ', '   status on  ',
    'lanes:', 'What is the status of \t?', 'lanes:\t ?', 'status for \n?']) {
    const reply = await ask(question);
    assert.deepEqual(reply, { handled: true,
      text: 'Which project do you want the status for? Please name a project.' }, question);
    assert.equal(andreaStatusTopic(question), 'empty-project', question);
    assert.doesNotMatch(reply.text, /Lanes|BandDuder|ConsoleIQ|running|waiting|Read /i, question);
  }
  assert.deepEqual(calls, []);
  assert.equal(andreaStatusTopic('lanes'), 'lanes');
  assert.equal(andreaStatusTopic('status'), 'status');
  assert.equal(andreaStatusTopic('status of BandDuder'), 'lanes:bandduder');
  assert.equal(andreaStatusTopic('Could you check status for me?'), 'status');
});

test('padded project status questions replay identically to unpadded ones', async () => {
  const [heading, ...rows] = dec25.readerReply.split('\n');
  for (const [base, padded, topic, project] of [
    ["What's the status of BandDuder?", [
      "  What's the status of BandDuder?  ",
      "What's the status of   BandDuder?",
      "What's the status of BandDuder   ?",
      "What's   the status of   BandDuder?",
    ], 'lanes:bandduder', 'BandDuder'],
    ['BandDuder status?', ['  BandDuder   status?  ', '  BandDuder   status   ?  '],
      'lanes:bandduder', 'BandDuder'],
    ['What’s ConsoleIQ’s status?', ['  What’s   ConsoleIQ’s status?  ', 'What’s   ConsoleIQ   ’s status?'],
      'lanes:consoleiq', 'ConsoleIQ'],
  ]) {
    const { ask, calls, services } = fixture();
    const reading = rows.find(row => row.startsWith(project + ' '));
    assert.ok(reading);
    const text = `${heading}\n${reading}`;
    services.readAndreaStatus = async key => {
      calls.push(key);
      return text;
    };
    const reply = await ask(base);
    assert.deepEqual(reply, { handled: true, text }, base);
    assert.deepEqual(calls, [topic], base);
    for (const question of padded) {
      calls.length = 0;
      assert.deepEqual(await ask(question), reply, question);
      assert.deepEqual(calls, [topic], question);
    }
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

test('a hyphenated project name stays intact as one project in status lookups', async () => {
  for (const [question, topic] of [
    ['status of andrea-nano', 'lanes:andrea-nano'],
    ['andrea-nano status?', 'lanes:andrea-nano'],
    ['How is andrea-nano doing?', 'lanes:andrea-nano'],
    ["What's the status of Andrea-Nano and Bands?", 'lanes:andrea-nano,bands'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  assert.equal(validStatusTopic('lanes:andrea-nano'), true);
  assert.equal(validStatusTopic('lanes:andrea-nano,bands'), true);
  assert.equal(mixedStatusTopic('lanes:andrea-nano+unknown'), 'lanes:andrea-nano');
  const { ask, calls, services } = fixture();
  services.readAndreaStatus = async (topic) => {
    calls.push(topic);
    return 'Read ' + topic;
  };
  assert.deepEqual(await ask('status of andrea-nano'),
    { handled: true, text: 'Read lanes:andrea-nano' });
  assert.deepEqual(calls, ['lanes:andrea-nano']);
});

test('extra instructions stay off the project status route', async () => {
  const { ask, calls } = fixture();
  for (const question of [
    'Status of Bands and archive logs',
    'Status of Bands and archive files',
    'Status of Bands, BandDuder, and rotate logs',
    'Status of band and archive logs',
    'status of Bands and restart gateway',
    'status of Bands and immediately restart gateway',
    'status of Bands and shut down gateway',
    'lanes Bands, delete logs',
    'status of BandDuder, Bands and deploy',
    'status for run tests and Bands',
    'status of Bands and Zephyr and reboot',
    'Bands and email Sam status?',
  ]) {
    assert.equal(andreaStatusTopic(question), undefined, question);
    assert.equal(await ask(question), undefined, question);
  }
  assert.deepEqual(calls, []);
});

test('a serial comma keeps both requested statuses and the unknown-project clarification', async () => {
  for (const [question, topic] of [
    ['Status of Bands, BandDuder, and Zephyr?', 'lanes:bands,bandduder'],
    ['Status of Zephyr, BandDuder, and Andrea?', 'lanes:bandduder,andrea-nano'],
  ]) {
    const { ask, calls } = fixture();
    assert.deepEqual(await ask(question), { handled: true,
      text: 'Read ' + topic + '\n\nI don’t recognize that project. Which project do you mean?' }, question);
    assert.deepEqual(calls, [topic], question);
  }
});

test('a status question naming a known and an unknown project keeps both outcomes', async () => {
  for (const [question, topic] of [
    ["What's the status of BandDuder and Zephyr?", 'lanes:bandduder+unknown'],
    ['status for Zephyr and Bands', 'lanes:bands+unknown'],
    ['status of Bands and Game Night', 'lanes:bands+unknown'],
    ["What's the status of Andrea and Project Zephyr?", 'lanes:andrea-nano+unknown'],
    ['BandDuder and nope status?', 'lanes:bandduder+unknown'],
  ]) {
    assert.equal(andreaStatusTopic(question), topic, question);
  }
  assert.equal(mixedStatusTopic('lanes:bandduder+unknown'), 'lanes:bandduder');
  assert.equal(mixedStatusTopic('lanes:bandduder,nope+unknown'), undefined);
  const { ask, calls } = fixture();
  const reply = await ask("What's the status of BandDuder and Zephyr?");
  assert.equal(reply.handled, true);
  assert.match(reply.text, /Read lanes:bandduder/);
  assert.match(reply.text, /I don’t recognize that project\. Which project do you mean\?/);
  assert.deepEqual(calls, ['lanes:bandduder']);
});


test('a project name inside another word does not match a known project', async () => {
  const data = JSON.parse(readFileSync(new URL('./fixtures/andrea_status/bands-only.json', import.meta.url)));
  const bandsRow = data.status.find(line => line.startsWith('- bands:'));
  assert.ok(bandsRow);
  for (const question of ["What's the status of headbands?", 'headbands status?',
    'How is headbands doing?', 'status for headbands', 'lanes headbands']) {
    assert.equal(andreaStatusTopic(question), 'unknown-project', question);
  }
  assert.equal(validStatusTopic('lanes:headbands'), false);
  assert.equal(validStatusTopic('lanes:headbands,bands'), false);
  assert.equal(validStatusTopic('lanes:bands'), true);
  const { ask, calls, services } = fixture();
  services.readAndreaStatus = async (topic) => {
    calls.push(topic);
    if (topic !== 'lanes:bands') throw Error('unexpected topic');
    return 'Lanes · 11:42 PM CT\n' + bandsRow.slice(2);
  };
  assert.deepEqual(await ask("What's the status of headbands?"), {
    handled: true, text: 'I don’t recognize that project. Which project do you mean?',
  });
  assert.deepEqual(calls, []);
  const matched = await ask('status for bands');
  assert.equal(matched.handled, true);
  assert.match(matched.text, /^Lanes · 11:42 PM CT\nbands: running/);
  assert.deepEqual(calls, ['lanes:bands']);
});

test('a project name containing digits keeps its full identity in status lookups', () => {
  const data = JSON.parse(readFileSync(
    new URL('./fixtures/andrea_status/numeric-projects.json', import.meta.url)));
  const projects = new Map(data.aliases);
  for (const [question, topic] of [
    ["What's the status of Studio2?", 'lanes:studio2'],
    ['Studio2 status?', 'lanes:studio2'],
    ['status for studio2', 'lanes:studio2'],
    ['How is Studio2 doing?', 'lanes:studio2'],
    ["What's the status of Studio20?", 'lanes:studio20'],
    ['Studio20 status?', 'lanes:studio20'],
    ['status for studio20', 'lanes:studio20'],
    ['How is Studio20 doing?', 'lanes:studio20'],
    ["What's the status of Studio2 and Studio20?", 'lanes:studio2,studio20'],
  ]) {
    assert.equal(andreaStatusTopic(question, projects), topic, question);
  }
  // A longer numeric name is never shortened to a shorter known project.
  for (const name of ['studio200', 'studio', 'studio2x']) {
    assert.equal(andreaStatusTopic(`status of ${name}`, projects), 'unknown-project', name);
    assert.equal(validStatusTopic(`lanes:${name}`, projects), false, name);
  }
  assert.equal(validStatusTopic('lanes:studio2', projects), true);
  assert.equal(validStatusTopic('lanes:studio20', projects), true);
  assert.equal(validStatusTopic('lanes:studio2,studio20', projects), true);
  assert.equal(mixedStatusTopic('lanes:studio20+unknown', projects), 'lanes:studio20');
  assert.equal(mixedStatusTopic('lanes:studio200+unknown', projects), undefined);
  // The fixed production aliases are unchanged: no numeric key is accepted.
  assert.equal(validStatusTopic('lanes:studio2'), false);
  assert.equal(andreaStatusTopic("What's the status of Studio2?"), 'unknown-project');
});

test('a multiword project name resolves as one project in status lookups', () => {
  const data = JSON.parse(readFileSync(
    new URL('./fixtures/andrea_status/multiword-projects.json', import.meta.url)));
  const projects = new Map(data.aliases);
  for (const [question, topic] of [
    ["What's the status of Game Night?", 'lanes:game-night'],
    ['Game Night status?', 'lanes:game-night'],
    ['status for Game Night', 'lanes:game-night'],
    ['How is Game Night doing?', 'lanes:game-night'],
    ["What's the status of Game?", 'lanes:game'],
    ['Game status?', 'lanes:game'],
    ["What's the status of Game Night and Game?", 'lanes:game-night,game'],
    ['Game and Game Night status?', 'lanes:game,game-night'],
  ]) {
    assert.equal(andreaStatusTopic(question, projects), topic, question);
  }
  assert.equal(validStatusTopic('lanes:game-night', projects), true);
  assert.equal(validStatusTopic('lanes:game', projects), true);
  assert.equal(validStatusTopic('lanes:game-night,game', projects), true);
  assert.equal(mixedStatusTopic('lanes:game-night+unknown', projects), 'lanes:game-night');
  // The fixed production aliases stay closed: Game Night is not a live project.
  assert.equal(validStatusTopic('lanes:game-night'), false);
  assert.equal(andreaStatusTopic("What's the status of Game Night?"), 'unknown-project');
});
