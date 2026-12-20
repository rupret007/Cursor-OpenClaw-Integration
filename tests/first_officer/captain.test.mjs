import assert from 'node:assert/strict';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { createCaptain, integrationCI, localState, resolveCaptainStateScript } from '../../first-officer/segment1/captain.mjs';
import { verifyReview } from '../../first-officer/segment1/review-worker.mjs';
import { classifyRequest, createDispatch } from '../../first-officer/segment1/dispatch.mjs';
import { diagnoseMacAndrea, diagnoseMacAndreaSync, runMacAndrea } from '../../first-officer/segment1/andrea-mac.mjs';
import { andreaCommand, parseAndreaSummary } from '../../first-officer/segment1/andrea-ssh.mjs';
import { summarizeAndrea } from '../../first-officer/segment1/tools.mjs';

test('Captain state uses the original pinned release instead of plugin-capture siblings', () => {
  const runtime = '/opt/openclaw-fo/first-officer-' + 'a'.repeat(64) + '/round6/runtime';
  const conductor = runtime + '/first-officer-conductor.mjs';
  const config = (...paths) => ({ plugins: { load: { paths } } });
  assert.equal(resolveCaptainStateScript(config('/another/plugin.mjs', conductor)), runtime + '/segment1/captain-state.py');
  assert.throws(() => resolveCaptainStateScript(config(conductor, conductor.replace('/opt/', '/other/'))),
    /Ambiguous pinned Captain release/);
  assert.match(resolveCaptainStateScript(config(conductor.slice(1))), /\/first-officer\/segment1\/captain-state\.py$/);
});

test('local Captain probes use the interpreter selected by the guarded launcher', async (t) => {
  const directory = await mkdtemp(join(tmpdir(), 'captain-python-'));
  const python = join(directory, 'standalone python');
  const original = process.env.FO_CAPTAIN_PYTHON;
  t.after(async () => {
    if (original === undefined) delete process.env.FO_CAPTAIN_PYTHON;
    else process.env.FO_CAPTAIN_PYTHON = original;
    await rm(directory, { recursive: true });
  });
  await writeFile(python, '#!/bin/sh\n[ "$4" = view ] || exit 1\ncat\n', { mode: 0o700 });
  process.env.FO_CAPTAIN_PYTHON = python;
  assert.deepEqual(await localState('view', { fixture: true }), { fixture: true });
});

test('the decisions reply asks for action only when there is a decision or blocker', async () => {
  const view = { lease: { holder: 'first-officer', state: 'held', epoch: 4 }, armed: false, grant: null, jobs: [] };
  const captain = createCaptain({ state: async () => view });
  const turn = { signal: AbortSignal.timeout(1000) };
  assert.equal(await captain.run({ action: 'decisions' }, turn), 'You don’t need to do anything right now.');
  assert.match(await captain.run({ action: 'role' }, turn), /no active scope grant/i);
  view.unconfirmedProjectDelivery = ['fixture-receipt'];
  assert.match(await captain.run({ action: 'decisions' }, turn), /^1 Captain Telegram delivery is unconfirmed/);
});

const head = 'a'.repeat(40);
const other = 'b'.repeat(40);

test('what needs me separates verified project CI from the final Telegram receipt without retrying', async (t) => {
  const job = { request: { repository: 'example/integration', issue: 17, head },
    commit: other, pr: 39, state: 'verified', delivery: 'delivery-unverified' };
  const view = { lease: { state: 'held' }, jobs: [], recentProjectResults: [job] };
  const state = t.mock.fn(async () => view);
  const captain = createCaptain({ state });
  const resend = t.mock.fn();
  const ask = createDispatch({
    authorize: () => '123456', classify: (text) => classifyRequest(text, {}), acknowledge: async () => {},
    warn: assert.fail, projectDelivery: { reserve: assert.fail, deliver: resend },
    registry: { captain: { run: async (request, turn) => ({ text: await captain.run(request, turn) }) } },
  });
  const question = { content: 'What needs me?' };
  assert.equal((await ask(question, { messageId: '100' })).text,
    'CI verified for PR #39, but the completion delivery is unconfirmed. Check the original Telegram conversation and the private receipt.');
  assert.equal(job.state, 'verified');
  assert.equal(job.delivery, 'delivery-unverified');
  job.delivery = 'reported';
  assert.equal((await ask(question, { messageId: '101' })).text, 'You don’t need to do anything right now.');
  assert.equal(job.state, 'verified');
  assert.equal(resend.mock.callCount(), 0);
  assert.deepEqual(state.mock.calls.map(({ arguments: [op] }) => op), ['view', 'view']);
});

const readFixture = ({ latest = head, tested = head, conclusion = 'success' } = {}) => {
  let reads = 0;
  return async (path) => {
    if (path.includes('/pulls/')) {
      return { number: 33, state: 'open', head: { sha: ++reads === 1 ? head : latest },
        base: { repo: { full_name: 'rupret007/Cursor-OpenClaw-Integration' } } };
    }
    assert.match(path, new RegExp('/commits/' + head + '/check-runs'));
    const rows = ['first-officer-segment1', 'offline-integration'].map((name) => ({
      name, head_sha: tested, status: 'completed', conclusion, app: { slug: 'github-actions' },
    }));
    return { total_count: rows.length, check_runs: rows };
  };
};

test('captain routing claims exact phrases before legacy control and never sends an arbitrary task to the runner', () => {
  const hooks = { isControl: () => true };
  assert.deepEqual(classifyRequest('What needs me?', hooks), { kind: 'captain', action: 'decisions' });
  assert.deepEqual(classifyRequest('Handoff', hooks), { kind: 'captain', action: 'handoff' });
  assert.deepEqual(classifyRequest('captain this: verify CI for PR #33', hooks), { kind: 'captain', action: 'task', pr: 33 });
  assert.deepEqual(classifyRequest('captain this: deploy', hooks), { kind: 'captain', action: 'help' });
  assert.deepEqual(classifyRequest('captain this: advance Example/Integration #40', hooks),
    { kind: 'captain', action: 'advance-project', repository: 'example/integration', issue: 40 });
  assert.deepEqual(classifyRequest('captain this: advance Example/Integration #40 and publish it', hooks),
    { kind: 'captain', action: 'help' });
});

test('captain CI proof rejects an old tested head and a PR that changes mid-read', async () => {
  assert.deepEqual(await integrationCI(33, readFixture()), { head, ci: 'passing' });
  assert.deepEqual(await integrationCI(33, readFixture({ latest: other })), { head, ci: 'changed' });
  assert.deepEqual(await integrationCI(33, readFixture({ tested: other })), { head, ci: 'unavailable' });
  assert.deepEqual(await integrationCI(33, readFixture({ conclusion: 'failure' })), { head, ci: 'failing' });
});

test('the queue worker independently verifies the queued PR head', async () => {
  const request = { lane: 'fo-ci-' + 'a'.repeat(24), head, pull_request: 33 };
  assert.deepEqual(await verifyReview(request, { read: readFixture() }),
    { lane: request.lane, pr: 33, head, ci: 'passing' });
  await assert.rejects(verifyReview(request, { read: readFixture({ latest: other }) }), /terminal evidence/);
  await assert.rejects(verifyReview({ ...request, execution: 'deploy' }, { read: readFixture() }), /Invalid Captain/);
});

test('captain brief uses live tools and a paused or stale grant cannot reach submission', async () => {
  const view = { lease: { holder: 'first-officer', epoch: 3, state: 'held' }, armed: true,
    grant: { epoch: 2, profile: 1 }, jobs: [] };
  const invoked = new Set();
  const registry = Object.fromEntries(['fleet', 'gate', 'github-open', 'quota'].map((name) =>
    [name, { failure: name + ' unavailable', async run() {
      invoked.add(name);
      if (name === 'gate') throw new Error('offline fixture');
      return { text: name + ' live' };
    } }]));
  const captain = createCaptain({ registry, get: () => assert.fail('GitHub planning is unavailable without a grant'),
    state: async (op) => {
      if (op === 'runner-quota') return null;
      assert.equal(op, 'view');
      return view;
    } });
  const turn = { owner: '123456', ctx: { messageId: '553' }, signal: AbortSignal.timeout(3000) };
  const brief = await captain.run({ action: 'brief' }, turn);
  assert.match(brief, /Captain · OpenClaw · epoch 3/);
  assert.match(brief, /gate unavailable/);
  assert.equal(invoked.size, 4);
  assert.match(await captain.run({ action: 'task', pr: 33 }, turn), /until Jeff grants/);
});

test('captain monitor reports lane failure and verifies current CI before reporting success', async () => {
  const job = { lane: 'fo-ci-fixture', pr: 33, head, ci: 'passing', state: 'running', started: 100, owner: '123456' };
  let worker = { worker: 'missing-result' };
  const calls = [];
  const messages = [];
  const state = async (op, req) => {
    calls.push(op);
    if (op === 'view') return { active: job };
    if (op === 'poll') return worker;
    if (op === 'finish') return { job: { ...job, state: req.state } };
    assert.equal(op, 'reported');
  };
  const deliver = async (reply, owner) => {
    assert.equal(owner, job.owner);
    messages.push(reply);
  };
  await createCaptain({ state, get: () => assert.fail('Failed lane has no result to verify'), now: () => 110_000 }).tick(deliver);
  assert.match(messages.pop(), /The lane failed/);
  worker = { worker: 'settled', head, ci: 'passing' };
  await createCaptain({ state, get: readFixture(), now: () => 110_000 }).tick(deliver);
  assert.match(messages.pop(), /Required CI passed for that exact head/);
  await createCaptain({ state, get: readFixture({ latest: other }), now: () => 110_000 }).tick(deliver);
  assert.match(messages.pop(), /PR head changed/);
  assert.deepEqual(calls.slice(-4), ['view', 'poll', 'finish', 'reported']);
});

test('Andrea checks bounded previews when the chat metadata is stale and emits metadata-only diagnostics', async () => {
  const now = Date.now();
  const fallback = {
    chats: async () => ({ complete: true, chats: [{ chatJid: 'bb:fixture', lastMessageAt: '1999-01-01T01:00:00Z' }] }),
    messages: async () => [{ timestamp: new Date(now).toISOString(), preview: 'Appointment at the demo bakery', isFromMe: false }],
  };
  assert.match(await summarizeAndrea(fallback, now), /1 incoming, 0 outgoing/);
  const settings = { BLUEBUBBLES_CONTROL_TOKEN: 'x'.repeat(24), BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:owner' };
  const counts = await diagnoseMacAndrea(() => settings, async (url) => {
    if (url.pathname.endsWith('/chats')) return Response.json(await fallback.chats().then(({ chats }) => ({
      chats: [{ chatJid: 'bb:owner', isGroup: false }, { ...chats[0], isGroup: false }],
    })));
    const messages = await fallback.messages();
    return Response.json({ messages: [{ ...messages[0], chatJid: 'bb:fixture', isBotMessage: false }] });
  }, now);
  assert.equal(counts.listedChats, 2);
  assert.equal(counts.excludedChats, 1);
  assert.equal(counts.freshChatMetadata, 0);
  assert.equal(counts.recentTextPreviews, 1);
  assert.ok(Object.values(counts).every(Number.isInteger));
});

test('Andrea diagnostics classify settings and API failures without returning response data', async () => {
  const settings = { BLUEBUBBLES_CONTROL_TOKEN: 'x'.repeat(24), BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:owner' };
  await assert.rejects(diagnoseMacAndrea(() => { throw new Error('private fixture path'); }),
    { code: 'settings-unavailable', message: 'settings-unavailable' });
  await assert.rejects(diagnoseMacAndrea(() => ({})),
    { code: 'settings-invalid', message: 'settings-invalid' });
  await assert.rejects(diagnoseMacAndrea(() => settings, async () => new Response('private fixture data', { status: 403 })),
    { code: 'api-authentication', message: 'api-authentication' });
  await assert.rejects(diagnoseMacAndrea(() => settings, async () => { throw new Error('private fixture address'); }),
    { code: 'api-unreachable', message: 'api-unreachable' });
});

test('Andrea upstream diagnostic returns only allowed status labels and age categories', async () => {
  const now = Date.now();
  const settings = { BLUEBUBBLES_CONTROL_TOKEN: 'x'.repeat(24), BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:owner' };
  const result = await diagnoseMacAndreaSync(() => settings, async (url, request) => {
    assert.equal(url.pathname, '/v1/bluebubbles/status');
    assert.equal(request.method, 'GET');
    return Response.json({ status: {
      connected: true, chatScope: 'allowlist', transportState: 'reachable',
      webhookRegistrationState: 'private fixture detail',
      shadowPollLastOkAt: new Date(now - 1000).toISOString(),
      lastInboundAt: new Date(now - 3 * 24 * 60 * 60_000).toISOString(),
      lastInboundChatJid: 'private fixture detail',
    } });
  }, now);
  assert.deepEqual(result, { channel: 'connected', scope: 'allowlist', transport: 'reachable',
    webhook: 'unknown', shadowPoll: 'recent', lastInbound: 'older' });
});

test('the fixed Andrea summary reads an exact allowlisted thread missing from the cache and excludes self', async () => {
  const today = Date.now();
  const allowed = 'iMessage;-;sample-thread';
  const other = 'iMessage;-;other-thread';
  const settings = {
    BLUEBUBBLES_CONTROL_TOKEN: 'x'.repeat(24),
    BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:iMessage;-;self-thread',
    BLUEBUBBLES_BASE_URL: 'https://fixture.invalid',
    BLUEBUBBLES_PASSWORD: 'fixture-password',
    BLUEBUBBLES_ALLOWED_CHAT_GUIDS: allowed + ',SMS;-;SELF-THREAD,iMessage;+;group-thread',
  };
  const examined = [];
  const read = async (url, options, scope) => {
    assert.equal(options.method, 'GET');
    assert.equal(options.redirect, 'error');
    if (url.pathname.endsWith('/status')) return Response.json({ status: { chatScope: scope } });
    if (url.pathname.endsWith('/chats')) return Response.json({ chats: [other].map((guid) => ({
      chatJid: 'bb:' + guid, isGroup: false, lastMessageAt: '2020-01-01T00:00:00Z',
    })) });
    if (url.pathname.endsWith('/messages')) return Response.json({ messages: [] });
    examined.push(url.pathname);
    assert.equal(url.hostname, 'fixture.invalid');
    assert.equal(options.headers, undefined, 'The Andrea control credential stays on loopback');
    assert.equal(decodeURIComponent(url.pathname), '/api/v1/chat/' + allowed + '/message');
    assert.equal(url.searchParams.get('limit'), '20');
    return Response.json({ data: [{
      guid: 'fixture-one', text: 'Meet tomorrow at the demonstration library', dateCreated: today,
      isFromMe: false, chats: [{ guid: allowed }],
    }, {
      guid: 'fixture-wrong-thread', text: 'fixture', dateCreated: today, isFromMe: false, chats: [{ guid: other }],
    }] });
  };
  const denied = await runMacAndrea(andreaCommand, () => settings, (url, options) => read(url, options, 'contacts_only'), today);
  assert.equal(denied.source, 'scope-unverified');
  const unavailable = parseAndreaSummary(JSON.stringify(denied));
  assert.match(unavailable, /couldn’t verify the approved chat scope/);
  assert.match(unavailable, /checked sync cache had no recent previews/);
  assert.deepEqual(examined, []);
  const result = await runMacAndrea(andreaCommand, () => settings, (url, options) => read(url, options, 'allowlist'), today);
  assert.equal(examined.length, 1);
  assert.equal(result.source, 'live-provider');
  assert.match(result.summary, /1 incoming, 0 outgoing across 1 recent conversations\./);
  assert.match(parseAndreaSummary(JSON.stringify(result)), /1 incoming, 0 outgoing across 1 recent conversation\./);
  assert.doesNotMatch(JSON.stringify(result), /sample-thread|demonstration library|fixture-password/);
});

test('the Andrea reader returns a separate approved-group aggregate and preserves the legacy one-to-one summary', async () => {
  const now = Date.now();
  const group = 'iMessage;+;approved-group';
  const settings = {
    BLUEBUBBLES_CONTROL_TOKEN: 'x'.repeat(24),
    BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:iMessage;-;owner',
    BLUEBUBBLES_BASE_URL: 'https://fixture.invalid',
    BLUEBUBBLES_PASSWORD: 'fixture-password',
    BLUEBUBBLES_ALLOWED_CHAT_GUIDS: group + ',SMS;-;OWNER',
  };
  const read = async (url, options, scope = 'allowlist') => {
    assert.equal(options.method, 'GET');
    if (url.pathname.endsWith('/status')) return Response.json({ status: { chatScope: scope } });
    if (url.pathname.endsWith('/chats')) throw new Error('Fixture cache timeout');
    assert.equal(decodeURIComponent(url.pathname), '/api/v1/chat/' + group + '/message');
    return Response.json({ data: [{ guid: 'fixture-group-row', text: 'Meet tomorrow at the demonstration library',
      dateCreated: now, isFromMe: false, chats: [{ guid: group, isGroup: true }] }] });
  };
  await assert.rejects(runMacAndrea(andreaCommand, () => settings,
    (url, options) => read(url, options, 'contacts_only'), now), { code: 'api-unreachable' });
  const result = await runMacAndrea(andreaCommand, () => settings, read, now);
  assert.equal(result.source, 'live-provider');
  assert.match(result.summary, /one-to-one.*\nAndrea returned no recent previews/);
  assert.match(result.groupSummary, /approved group chats.*\n1 incoming/);
  const rendered = parseAndreaSummary(JSON.stringify(result));
  assert.match(rendered, /approved group chats.*\nTopics · scheduling\./);
  assert.match(rendered, /1 incoming, 0 outgoing across 1 recent conversation\./);
  assert.doesNotMatch(JSON.stringify(result), /approved-group|demonstration library|fixture-password/);
  assert.throws(() => parseAndreaSummary(JSON.stringify({ ...result, groupSummary: result.summary })), /invalid/);
});


test('Andrea flags distinct possible follow-ups from approved recent chats', async () => {
  const now = Date.parse('2026-11-20T15:00:00Z');
  const alpha = 'bb:iMessage;-;fixture-alpha';
  const bravo = 'bb:iMessage;-;fixture-bravo';
  const charlie = 'bb:iMessage;-;fixture-charlie';
  const excluded = 'bb:iMessage;-;fixture-excluded';
  const chats = [alpha, bravo, charlie, excluded].map((chatJid) => ({ chatJid, isGroup: false }));
  const row = (chatJid, offset, preview, isFromMe = false) => ({
    chatJid, timestamp: new Date(now - offset * 60_000).toISOString(), preview, isFromMe, isBotMessage: false,
  });
  const messages = new Map([
    [alpha, [row(alpha, 1, 'What time should we meet?'), row(alpha, 2, 'Which day would work?')]],
    [bravo, [row(bravo, 3, 'Could you confirm the meeting?')]],
    [charlie, [row(charlie, 4, 'Where should we meet?'), row(charlie, 2, 'Sounds good', true)]],
  ]);
  const settings = {
    BLUEBUBBLES_CONTROL_BASE_URL: 'http://localhost:4315',
    BLUEBUBBLES_CONTROL_TOKEN: 'fixture-control-input',
    BLUEBUBBLES_CANONICAL_SELF_THREAD_JID: 'bb:iMessage;-;fixture-self',
    BLUEBUBBLES_ALLOWED_CHAT_GUIDS: [alpha, bravo, charlie].map((id) => id.slice(3)).join(','),
  };
  const reads = [];
  const result = await runMacAndrea(andreaCommand, async () => settings, async (url) => {
    if (url.pathname.endsWith('/chats')) return Response.json({ chats });
    const chat = decodeURIComponent(url.pathname.split('/').at(-2));
    reads.push(chat);
    return Response.json({ messages: messages.get(chat) });
  }, now);
  assert.deepEqual(new Set(reads), new Set([alpha, bravo, charlie]));
  assert.deepEqual(result.followUps, [
    { intent: 'ask-time', conversations: 1 }, { intent: 'ask-confirmation', conversations: 1 },
  ]);
  const reply = parseAndreaSummary(JSON.stringify(result));
  assert.match(reply, /May need your reply · timing questions in 1 conversation, confirmation requests in 1 conversation/);
  assert.doesNotMatch(reply, /What time should we meet|fixture-alpha|location questions/);
  const injected = { ...result, followUps: [{ intent: 'free text must not pass', conversations: 1 }] };
  assert.doesNotMatch(parseAndreaSummary(JSON.stringify(injected)), /free text must not pass|May need your reply/);
  const exaggerated = { ...result, followUps: [{ intent: 'ask-time', conversations: 4 }] };
  assert.doesNotMatch(parseAndreaSummary(JSON.stringify(exaggerated)), /May need your reply/);
});
