import assert from 'node:assert/strict';
import test from 'node:test';
import { classifyRequest } from '../../first-officer/segment1/dispatch.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';

const owner = '70007';
const body = 'I’ll be there at 6 — really!  Bring A - B.\nPlease send it now. 👋';
const request = 'Draft a text to Sam Lee: ' + body;
const refused = /No matching draft\. Nothing was sent\./;

function privateRoute(t, typing = () => {}, telegram = {}) {
  let dispatch;
  let sequence = 100;
  const calls = [];
  const blocked = name => () => {
    calls.push(name);
    throw new Error('Unexpected ' + name);
  };
  t.mock.method(globalThis, 'fetch', blocked('network'));
  t.after(() => assert.deepEqual(calls, []));
  registerSegmentOne({
    config: { channels: { telegram } },
    on(hook, fn) { if (hook === 'before_dispatch') dispatch = fn; },
    logger: { warn: blocked('warning') },
    runtime: {
      channel: { telegram: { sendTypingTelegram: typing }, outbound: { loadAdapter: blocked('outbound') } },
      llm: { complete: blocked('model') },
    },
  }, new Map(), {
    continuityFile: null, incomingOwner: (_, event, ctx) => event.isGroup === false && ctx.senderId === owner,
    telegramOwner: () => owner, readPrivateConfig: blocked('private reader'), readMacAndrea: blocked('Mac'),
    subscriptionQuota: blocked('quota'), parseRequest: () => undefined, controlIntent: () => false,
    statusTopic: () => undefined, routeFor: () => ({ reason: 'short-chat' }), redacted: String,
  });
  return async (content, ctx = {}, event = {}) => {
    const reply = await dispatch({ content, isGroup: false, ...event }, {
      channelId: 'telegram', accountId: 'default', conversationId: owner, senderId: owner,
      sessionKey: 'agent:main:telegram:direct:' + owner, messageId: String(++sequence), ...ctx,
    });
    return reply?.text;
  };
}

function approval(card) {
  assert.match(card, /^Draft only\. Nothing was sent\./);
  const command = card.match(/“(Approve draft [0-9a-f]{16})”/);
  assert.ok(command);
  return command[1];
}

test('only text-message commands and draft codes take the private draft route', () => {
  const opts = { legacyStatus() {}, legacyRequest() {}, isControl: () => false, isSimple: () => false };
  for (const prompt of ['Draft a text summary of this report', 'Draft text for the website banner',
    'Draft text for the homepage: Welcome', 'Approve draft PR 12']) {
    assert.notEqual(classifyRequest(prompt, opts)?.kind, 'text-draft', prompt);
  }
  for (const prompt of [request, 'Draft text to Sam: Hi', '@andrea please draft a text message for Sam: Hi',
    'Draft a text to Alex:', 'Approve draft 0123456789abcdef and send']) {
    assert.equal(classifyRequest(prompt, opts)?.kind, 'text-draft', prompt);
  }
});

test('private Telegram card preserves the exact recipient and prose and approves once without delivery', async t => {
  const typing = t.mock.fn();
  const ask = privateRoute(t, typing);
  const card = await ask(request);
  const command = approval(card);
  assert.equal(card, 'Draft only. Nothing was sent.\nTo: Sam Lee\n\n' + body +
    '\n\nTo approve within 15 minutes, reply “' + command + '”.');
  assert.equal(await ask(command), 'Draft only. You approved ' + command.slice(8) + '. Nothing was sent.');
  assert.match(await ask(command), refused);
  assert.equal(typing.mock.callCount(), 0, 'draft review must not invoke the Telegram transport');
});

test('editing only the body or only the recipient replaces the card and invalidates the old approval', async t => {
  const ask = privateRoute(t);
  for (const replacement of [request.replace('6', '7'), request.replace('Sam Lee', 'Alex Lee')]) {
    const old = approval(await ask(request));
    const current = approval(await ask('@andrea ' + replacement));
    assert.notEqual(current, old);
    assert.match(await ask(old), refused);
    assert.match(await ask(current), /You approved draft .* Nothing was sent\./);
  }
});

test('approval refuses appended changes and expires at 15 minutes', async t => {
  let now = Date.parse('2026-12-26T22:03:00Z');
  t.mock.method(Date, 'now', () => now);
  const ask = privateRoute(t);
  const command = approval(await ask(request));
  for (const suffix of [' to Alex Lee', ': Changed', ' and send', '\nYes']) {
    assert.match(await ask(command + suffix), refused);
  }
  now += 15 * 60_000;
  assert.match(await ask(command), /draft expired.*Nothing was sent\./i);
  assert.match(await ask(command), refused);
});

test('generic assent at expiry retires the card instead of prompting for its code', async t => {
  let now = Date.parse('2026-12-26T22:03:00Z');
  t.mock.method(Date, 'now', () => now);
  const typing = t.mock.fn();
  const ask = privateRoute(t, typing);
  const command = approval(await ask(request));
  now += 15 * 60_000 - 1;
  assert.match(await ask('Yes'), /copy the approval command/);
  now += 1;
  assert.equal(await ask('Send it'), 'That draft expired. Request a new draft. Nothing was sent.');
  assert.match(await ask(command), refused);
  assert.equal(typing.mock.callCount(), 0);
});

test('a pending card keeps generic assent and send requests local and requires the displayed code', async t => {
  const ask = privateRoute(t);
  const command = approval(await ask(request));
  for (const prompt of ['Yes', 'Approve it', 'Send it', 'send now', 'Send the draft']) {
    assert.match(await ask(prompt), /Nothing was sent\./);
  }
  assert.match(await ask(command), /You approved draft/);
});

test('an intervening owner instruction or incomplete replacement retires the previous code', async t => {
  const ask = privateRoute(t);
  for (const prompt of ['Actually make that 7.', 'Hi', 'Draft a text to Alex:', 'Draft a text to : Hi']) {
    const command = approval(await ask(request));
    await ask(prompt);
    assert.match(await ask(command), refused);
  }
});

test('only a later plain message in the same private owner session can approve', async t => {
  const ask = privateRoute(t);
  const command = approval(await ask(request));
  for (const ctx of [{ senderId: '8' }, { accountId: 'other' }, { threadId: '1' }]) {
    assert.equal(await ask(command, ctx), undefined);
  }
  assert.equal(await ask(command, {}, { isGroup: true }), undefined);
  for (const ctx of [{ channelId: 'other' }, { conversationId: '8' }, { sessionKey: 'new' },
    { sessionId: 'new' }, { sessionKey: null }, { messageId: undefined }, { messageId: '15' }]) {
    const answer = await ask(command, ctx);
    assert.match(answer, /Nothing was sent\./);
    assert.doesNotMatch(answer, /You approved/);
  }
  for (const event of [{ media: [{}] }, { mediaStagingPending: true }, { forward_origin: {} },
    { edit_date: 1 }, { via_bot: {} }, { quote: {} }]) {
    const answer = await ask(command, {}, event);
    assert.doesNotMatch(answer, /You approved/);
    assert.match(answer, /Nothing was sent\./);
  }
  assert.match(await ask(command), /You approved draft/);
});

test('a correction arriving before draft work starts cannot leave an old code usable', async t => {
  const ask = privateRoute(t);
  const [card] = await Promise.all([ask(request), ask('Actually make that 7.')]);
  assert.match(card, refused);
});

test('a delayed older draft cannot displace a newer recipient', async t => {
  const ask = privateRoute(t);
  const current = approval(await ask(request, { messageId: '100' }));
  assert.match(await ask(request.replace('Sam Lee', 'Casey'), { messageId: '99' }), refused);
  assert.match(await ask(current), /You approved draft/);
});

test('a Telegram reply must match the exact displayed card even with the right approval code', async t => {
  const ask = privateRoute(t);
  const card = await ask(request);
  const command = approval(card);
  let id = 102;
  const reply = replyToBody => ask(command, { messageId: String(++id) }, { replyToId: '102', replyToBody });
  for (const changed of [card.replace('Sam Lee', 'Alex Lee'), card.replace('6', '7'),
    card.replace('  Bring', ' Bring'), card.replace('—', '-'), undefined]) {
    assert.match(await reply(changed), refused);
  }
  assert.match(await reply(card), /You approved draft/);
});

test('editing the original Telegram message retires its card even when the message id stays the same', async t => {
  const ask = privateRoute(t);
  let id = 100;
  for (const [content, event] of [
    [request.replace('Sam Lee', 'Alex Lee'), { isEdited: true }],
    [request.replace('6', '7'), { edit_date: 1 }],
    [request.replace('6', '7'), {}],
  ]) {
    const original = { messageId: String(++id) };
    const command = approval(await ask(request, original));
    assert.equal(await ask(content, original, event), undefined);
    assert.match(await ask(command, { messageId: String(++id) }), refused);
  }
});

test('a same-id correction before dispatch blocks the original card but a duplicate leaves it usable', async t => {
  const ask = privateRoute(t);
  const original = { messageId: '101' };
  const [stale] = await Promise.all([ask(request, original), ask(request.replace('6', '7'), original)]);
  assert.match(stale, refused);

  const next = { messageId: '103' };
  const command = approval(await ask(request, next));
  assert.equal(await ask(request, next), undefined);
  assert.match(await ask(command), /You approved draft/);
});

test('another chat or channel cannot advance the private message counter or retire a card', async t => {
  const ask = privateRoute(t);
  await ask('Hi', { conversationId: '8', messageId: '500000' });
  const command = approval(await ask(request, { messageId: '101' }));
  await ask('Hi', { channelId: 'other', messageId: '600000' });
  assert.match(await ask(command), /You approved draft/);
  approval(await ask(request));
});

test('a private attachment without text retires the draft without claiming the attachment', async t => {
  const typing = t.mock.fn();
  const ask = privateRoute(t, typing);
  const edited = { messageId: '104' };
  for (const ctx of [{}, edited]) {
    const command = approval(await ask(request, ctx));
    assert.equal(await ask(undefined, ctx, { media: [{}] }), undefined);
    assert.match(await ask(command), refused);
  }
  assert.equal(typing.mock.callCount(), 0);
});

test('Telegram shows literal markup and binds Reply to the visible card', async t => {
  const ask = privateRoute(t);
  const recipient = 'Sam _Lee_';
  const text = 'use **both** doors, _x_ and `code`\n```\n  <b>literal</b> & more  ';
  const source = await ask('Draft a text to ' + recipient + ': ' + text);
  const command = approval(source);
  const footer = '\n\nTo approve within 15 minutes, reply “' + command + '”.';
  const visible = 'Draft only. Nothing was sent.\nTo: ' + recipient + '\n\n' + text + footer;
  // Recheck this fixture against the pinned host without a gateway or a bot.
  if (process.env.FO_TEST_OPENCLAW_DIR) {
    const { pathToFileURL } = await import('node:url');
    const dist = pathToFileURL(process.env.FO_TEST_OPENCLAW_DIR + '/dist/');
    const { b: chunks, t: limit, T: plain } = await import(new URL('text-chunk-limit-1OCPVPq0.mjs', dist));
    const pages = chunks(source, limit);
    assert.equal(pages.length, 1);
    assert.equal(plain(pages[0].html), visible);
    assert.equal(pages[0].text, visible);
  }
  assert.equal(source, 'Draft only. Nothing was sent.\nTo: ` Sam _Lee_ `\n\n````\n' + text + '\n````' + footer);
  const reply = replyToBody => ask(command, {}, { replyToId: '102', replyToBody });
  assert.match(await reply(visible.replace('**both**', 'both')), refused);
  assert.match(await reply(visible.replace('_Lee_', 'Lee')), refused);
  assert.match(await reply(visible), /You approved draft/);
});

test('a card that Telegram would split after HTML escaping cannot be approved', async t => {
  const ask = privateRoute(t);
  const command = approval(await ask(request));
  const answer = await ask('Draft a text to Sam: ' + '&'.repeat(1000));
  assert.match(answer, /shorter.*Nothing was sent/i);
  assert.doesNotMatch(answer, /Approve draft/);
  assert.match(await ask(command), refused);
});

test('a configured pilot cannot claim draft cards, assent or approval commands', async t => {
  const typing = t.mock.fn();
  const ask = privateRoute(t, typing, { apiRoot: 'http://127.0.0.1:38742' });
  const command = approval(await ask('Draft a text to Sam: I’ll be there at 6.'));
  assert.match(await ask('send'), /copy the approval command/);
  assert.match(await ask(command), /You approved draft .* Nothing was sent/);
  assert.match(await ask(command), refused);
  assert.equal(typing.mock.callCount(), 0);
});

test('an intervening instruction handled by the pilot still retires local review', async t => {
  const apiRoot = 'http://127.0.0.1:38742';
  const ask = privateRoute(t, undefined, { apiRoot, botToken: '123456:' + 'x'.repeat(32) });
  const command = approval(await ask(request));
  const relay = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url.origin, apiRoot);
    assert.ok(url.pathname.endsWith('/foPrivateText'));
    assert.deepEqual(JSON.parse(options.body), { chat_id: owner, fo_message_id: 102 });
    return { ok: true, json: async () => ({ ok: true, result: { handled: true } }) };
  });
  assert.equal(await ask('Summarize my texts'), undefined);
  assert.equal(relay.mock.callCount(), 1);
  relay.mock.restore();
  assert.match(await ask(command), refused);
});
