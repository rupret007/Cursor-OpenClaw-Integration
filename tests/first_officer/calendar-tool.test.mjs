import test from 'node:test';
import assert from 'node:assert/strict';
import { createCalendarTool, definition } from '../../first-officer/andrea-calendar.mjs';

const window = { day: 'tomorrow', period: 'afternoon' };
function fixture() {
  const ctx = {
    agentId: 'main', messageChannel: 'telegram', agentAccountId: 'default',
    sessionId: 'session', sessionKey: 'session-key', runId: 'run', requesterSenderId: '70007',
    nativeChannelId: '70007', senderIsOwner: true, inputProvenance: { kind: 'external_user' },
    deliveryContext: { channel: 'telegram', accountId: 'default', to: 'telegram:70007' },
    memoryAudience: { kind: 'owner-private', agentId: 'main' },
    activeModel: { provider: 'openai', modelId: 'gpt-6-astra' },
    assertInvocationCurrent() {}, assertMemoryAudienceCurrent() {},
  };
  const scope = { owner: '70007', account: 'default', sessionId: 'session', sessionKey: 'session-key',
    runId: 'run', privateDirect: true, ...window };
  const state = { reads: 0, grant: Object.freeze(scope) };
  const host = { enabled: true, current: () => state.grant, async read(grant, signal) {
    state.reads++;
    assert.equal(grant, state.grant);
    assert.equal(signal.aborted, false);
    return 'Coverage unknown. Reminder at 9.';
  } };
  return { ctx, host, state, make: () => createCalendarTool(ctx, host) };
}

test('calendar is opt-in with no model-controlled authority', () => {
  const { ctx, host } = fixture();
  assert.equal(definition.optional, true);
  assert.equal(definition.parameters.additionalProperties, false);
  assert.deepEqual(Object.keys(definition.parameters.properties).sort(), ['day', 'period']);
  assert.equal(createCalendarTool(ctx), null);
  assert.equal(createCalendarTool(ctx, { ...host, enabled: false }), null);
  assert.equal(createCalendarTool(ctx, { ...host, current() { throw Error('private'); } }), null);
});

test('owner, delivery, audience, model and fresh private scope must agree', () => {
  for (const bad of [
    { senderIsOwner: false }, { memoryAudience: undefined }, { sessionId: 'wrong' },
    { sessionKey: 'wrong' }, { runId: 'wrong' }, { agentAccountId: 'wrong' },
    { messageChannel: 'other' }, { nativeChannelId: 'other' }, { requesterSenderId: 'other' },
    { inputProvenance: { kind: 'external_user', sourceRole: 'assistant' } },
    { activeModel: { provider: 'other', modelId: 'gpt-6-astra' } },
    { memoryFlush: true }, { oneShotCliRun: true }, { assertInvocationCurrent: undefined },
  ]) {
    const { ctx, host } = fixture();
    assert.equal(createCalendarTool({ ...ctx, ...bad }, host), null);
  }
  for (const bad of [{ to: 'telegram:other' }, { threadId: 1 }, { accountId: 'other' }]) {
    const { ctx, make } = fixture();
    Object.assign(ctx.deliveryContext, bad);
    assert.equal(make(), null);
  }
  for (const bad of [{ privateDirect: false }, { owner: '' }, { sessionKey: '' }, { runId: '' }]) {
    const { state, make } = fixture();
    state.grant = Object.freeze({ ...state.grant, ...bad });
    assert.equal(make(), null);
  }
});

test('missing or unverified scope asks for a self-contained window without a read', async () => {
  for (const args of [{}, { period: 'morning' }, { day: 'today' }, { day: 'today', period: 'morning' }]) {
    const { state, make } = fixture();
    const result = await make().execute('id', args);
    assert.match(result.content[0].text, /day and time/i);
    assert.equal(state.reads, 0);
  }
  const { state, make } = fixture();
  state.grant = Object.freeze({ ...state.grant, day: undefined });
  assert.match((await make().execute('id', window)).content[0].text, /day and time/i);
  assert.equal(state.reads, 0);
});

test('extra fields and malformed inputs cannot reach reader or reuse a grant', async () => {
  for (const args of [null, [], Object.create(window), { day: ['today'] }, { period: 'night' },
    ...['principal', 'zone', 'send', 'path', 'replyToId', 'grant', 'target'].map(k => ({ ...window, [k]: 'bad' }))]) {
    const { state, make } = fixture();
    const tool = make();
    await assert.rejects(tool.execute('bad', args), /Calendar unavailable/);
    await assert.rejects(tool.execute('second', window));
    assert.equal(state.reads, 0);
  }
});

test('competing tools share a single read and preserve coverage warnings', async () => {
  const { state, make } = fixture();
  const tools = Array.from({ length: 16 }, make);
  const results = await Promise.allSettled(tools.map(t => t.execute('id', window)));
  const good = results.filter(r => r.status === 'fulfilled');
  assert.equal(good.length, 1);
  assert.equal(good[0].value.content[0].text, 'Coverage unknown. Reminder at 9.');
  assert.equal(state.reads, 1);
});

test('revocation, cancellation and reader failures suppress results and details', async () => {
  for (const reason of ['stop', 'replace', 'lease', 'abort', 'failure', 'before']) {
    const { ctx, state, host, make } = fixture();
    const controller = new AbortController();
    host.read = async () => {
      state.reads++;
      if (reason === 'stop') state.grant = null;
      if (reason === 'replace') state.grant = Object.freeze({ ...state.grant });
      if (reason === 'lease') ctx.assertMemoryAudienceCurrent = () => { throw Error('private'); };
      if (reason === 'abort') controller.abort();
      if (reason === 'failure') throw Error('private');
      return 'private';
    };
    const tool = make();
    if (reason === 'before') controller.abort();
    await assert.rejects(tool.execute('id', window, controller.signal), { message: 'Calendar unavailable' });
    assert.equal(state.reads, reason === 'before' ? 0 : 1);
  }
});

test('cancellation interrupts even an unresponsive reader', async () => {
  const { make, host } = fixture();
  const controller = new AbortController();
  let stopped;
  host.read = (_, signal) => {
    stopped = signal;
    return new Promise(() => {});
  };
  const result = make().execute('id', window, controller.signal);
  controller.abort();
  await assert.rejects(result, { message: 'Calendar unavailable' });
  assert.equal(stopped.aborted, true);
});

test('grant replacement or disablement before execution prevents reads', async () => {
  for (const change of ['disabled', 'grant', 'route', 'invocation']) {
    const { make, host, state, ctx } = fixture();
    const tool = make();
    if (change === 'disabled') host.enabled = false;
    if (change === 'grant') state.grant = Object.freeze({ ...state.grant });
    if (change === 'route') ctx.deliveryContext.to = 'other';
    if (change === 'invocation') ctx.assertInvocationCurrent = () => { throw Error('stale'); };
    await assert.rejects(tool.execute('id', window), { message: 'Calendar unavailable' });
    assert.equal(state.reads, 0);
  }
});
