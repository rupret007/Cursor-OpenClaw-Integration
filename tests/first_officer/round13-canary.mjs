// Run against a private, inventory-verified copy of the gateway release.
import assert from 'node:assert/strict';
import { chmod, mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const release = process.env.FO_RELEASE_ROOT;
assert.ok(release, 'Set FO_RELEASE_ROOT to the release under test');
const home = homedir();
assert.equal(process.env.FO_CANARY_HOME, home, 'Use a new private test home');
assert.deepEqual(await readdir(home), [], 'The test home must start empty');
process.umask(0o077);
process.env.OPENCLAW_STATE_DIR = join(home, '.openclaw');
const { default: conductor } = await import(pathToFileURL(
  join(release, 'round6/runtime/first-officer-conductor.mjs'),
));
const hooks = new Map();
const interactive = new Map();
const sent = [];
let typing = 0;
let models = 0;
const owner = '7';
const context = {
  accountId: 'default', agentId: 'main', channel: 'telegram', channelId: 'telegram',
  conversationId: owner, senderId: owner, messageId: '1', sessionKey: 'agent:main:main',
};
const flashModel = 'litellm/minimax-m3.1-flash';
const deliberateModel = 'litellm/minimax-m3';
const researchModel = 'litellm/gemini-3.1-pro';
const alternateModel = 'litellm/fixture-fallback';
const directModel = 'direct/fixture-model';
const noop = () => {};
const api = {
  config: {
    channels: {
      telegram: {
        dmPolicy: 'allowlist', allowFrom: [owner], execApprovals: { approvers: [owner] },
      },
    },
    agents: { defaults: { model: {
      fallbacks: [directModel, researchModel, flashModel, 'litellm/unregistered', alternateModel, deliberateModel],
    } } },
    models: { providers: {
      litellm: { models: [flashModel, deliberateModel, researchModel, alternateModel].map((ref) => ({
        id: ref.split('/')[1],
      })) },
      direct: { models: [{ id: 'fixture-model' }] },
    } },
  },
  logger: { info: noop, warn: noop, debug: noop, error: noop },
  on(name, handler, { priority = 0 } = {}) {
    hooks.set(name, [...(hooks.get(name) ?? []), { handler, priority }]);
  },
  registerCommand: noop,
  registerService: noop,
  registerInteractiveHandler: ({ namespace, handler }) => interactive.set(namespace, handler),
  registerGatewayMethod: noop,
  runtime: {
    channel: {
      telegram: { sendTypingTelegram: async () => { typing += 1; } },
      outbound: { async loadAdapter(channel) {
        assert.equal(channel, 'telegram');
        const send = async (row) => {
          assert.equal(row.to, owner);
          sent.push(row);
          return { target: { id: owner }, messageId: String(sent.length) };
        };
        return { sendText: send, sendPayload: send };
      } },
    },
    llm: { async complete(params) {
      models += 1;
      assert.equal(params.model, 'openai/gpt-6-astra@openai:jeff-pro');
      assert.equal(params.reasoning, 'low');
      assert.equal(params.messages.length, 1);
      return { provider: 'openai', model: 'gpt-6-astra', text: 'A branch is a movable reference to a commit.', stopReason: 'stop' };
    } },
  },
};
conductor.register(api);

let messageSerial = 0;
async function dispatch(content, ctx = context) {
  const event = { content, isGroup: false };
  // Continuity keys one Telegram update by message id. Reusing id "1" makes
  // the next question a duplicate and returns handled with no text.
  const turn = { ...ctx, messageId: String(++messageSerial) };
  for (const { handler } of hooks.get('before_dispatch').sort((a, b) => b.priority - a.priority)) {
    const result = await handler(event, turn);
    if (result?.handled) return result;
  }
}

const modelHook = hooks.get('before_model_resolve').at(-1).handler;
const savedProviderFetch = globalThis.fetch;
let providerFetches = 0;
globalThis.fetch = async () => {
  providerFetches += 1;
  assert.fail('Model selection must not call a provider');
};
try {
  for (const prompt of ['Review this synthetic design', 'Research the sample problem', 'Define a branch']) {
    assert.deepEqual(await modelHook({ prompt }, context), {
      providerOverride: 'openai',
      modelOverride: 'gpt-6-astra',
      fallbacksOverride: [],
    });
  }
  assert.equal(providerFetches, 0);
} finally {
  globalThis.fetch = savedProviderFetch;
}

const request = 'my open PRs and CI';
const reply = await dispatch(request);
const promptHook = hooks.get('before_prompt_build').at(-1).handler;
const callGuard = hooks.get('before_tool_call').find(({ priority }) => priority === 100).handler;
const modelTools = await promptHook({ prompt: request }, context);
assert.deepEqual(modelTools.toolsAllow, [], 'The generic model must remain tool-free');
assert.equal(callGuard({ toolName: 'exec' }, context)?.block, true, 'Unapproved exec must stay blocked');
assert.equal(reply?.handled, true, 'Owner PR summary must be claimed before a tool-free model turn');
// The isolated canary supplies no gh credentials or backend, so the failure must be explicit.
assert.match(reply.text, /GitHub.*(?:failed|unavailable)/i);
assert.equal(await dispatch(request, { ...context, senderId: '8', conversationId: '8' }), undefined);
assert.equal(sent.length, 0, 'No interim Telegram message is sent: the final answer is the only reply');

const sampleAt = Math.floor(Date.now() / 1000);
const stamp = new Date(sampleAt * 1000).toISOString();
const sample = { timestamp: stamp, load1: 3, load5: 2, load15: 1, codex_jobs: 2, test_jobs: 1 };
await mkdir(join(home, 'work/status'), { recursive: true });
const snapshot = {
  v: 1, ts: sampleAt, generated_at: stamp, alerts: [],
  gates: [{ gate: 'running', scope: 'full', sha: 'a'.repeat(40) }],
  lanes: [], lane_counts: { running: 1 },
  gate_counts: { running: 1 },
  host: { heavy_jobs: 1, locks: [{ slot: 'fullgate', held: true, live: true }] },
  nodes: { 'mac-mini': sample, nucbox: sample, 'macbook-pro': sample },
};
await writeFile(join(home, 'work/status/STATUS.json'), JSON.stringify(snapshot));
const fleet = await dispatch("what's running / load on each machine");
for (const node of ['Mac Mini', 'NucBox', 'MacBook Pro']) {
  assert.ok(fleet.text.includes(node + ' · 3.00 / 2.00 / 1.00'), 'Fleet must include each remote reading');
}
assert.match(fleet.text, /Bobserver · [\d.]+ \/ [\d.]+ \/ [\d.]+ at /);
assert.match(fleet.text, /Lane counts at .* · 1 running/);
assert.match((await dispatch('gate status')).text, /full gate was running on aaaaaaaa/);
assert.match((await dispatch('quota status')).text, /Quota checked at /);
assert.match((await dispatch('captain status')).text, /Captain state or evidence is unavailable/);
assert.match((await dispatch('captain this: deploy')).text, /verify CI for PR #33/);

const remember = await dispatch('remember that my segment marker is orange triangle');
assert.equal(remember.handled, true);
assert.equal(remember.text, undefined, 'The approval card is the final reply');
const card = sent.find((row) => row.payload);
assert.match(card.text, /Remember this fact for segment-marker/);
const readFact = () => dispatch('what did I tell you about segment marker?');
assert.match((await readFact()).text, /No verified saved fact/);
let edited;
const callback = card.payload.channelData.telegram.buttons[0][0].callback_data;
assert.match(callback, /^fo-memory-live:/);
await interactive.get('fo-memory-live')({
  auth: { isAuthorizedSender: true },
  accountId: 'default', isGroup: false, senderId: owner,
  callback: { chatId: owner, payload: callback.slice('fo-memory-live:'.length) },
  respond: { editMessage: async (change) => { edited = change.text; } },
});
assert.match(edited, /Fact saved for segment-marker/);
assert.match((await readFact()).text, /Saved fact for segment-marker\norange triangle/);

const andrea = join(home, '.config/openclaw-firstofficer');
await mkdir(andrea, { recursive: true });
const loopback = [127, 0, 0, 1].join('.');
await writeFile(join(andrea, 'andrea-reader.json'), JSON.stringify({
  baseUrl: 'http://' + loopback + ':1717', token: 'a'.repeat(32), selfChat: 'bb:fixture-self',
}));
const savedFetch = globalThis.fetch;
const syntheticPreview = 'Meet tomorrow with the demonstration character';
const reads = [];
globalThis.fetch = async (url, options) => {
  assert.equal(url.hostname, loopback);
  assert.equal(options.method, 'GET');
  assert.equal(options.redirect, 'error');
  reads.push(url.pathname);
  if (url.pathname === '/v1/bluebubbles/chats') return new Response(JSON.stringify({
    chats: [{ chatJid: 'bb:fixture', name: 'fixture contact', lastMessageAt: stamp, isGroup: false }],
  }));
  assert.equal(url.pathname, '/v1/bluebubbles/chats/bb%3Afixture/messages');
  return new Response(JSON.stringify({
    messages: [{ chatJid: 'bb:fixture', preview: syntheticPreview, timestamp: stamp, isBotMessage: false, isFromMe: false }],
  }));
};
try {
  const summaries = [
    'summarize my texts',
    '@andrea summarize my texts',
    '@andrea what are my recent text messages',
  ];
  for (const request of summaries) {
    const summary = await dispatch(request);
    assert.equal(summary?.handled, true, 'Andrea summaries must be claimed before a model turn');
    assert.match(summary.text, /^1 incoming, 0 outgoing across 1 recent conversation\.\nAndrea.*synced[\s\S]*scheduling/);
    assert.equal(summary.text.includes(syntheticPreview), false);
    assert.equal(summary.text.includes('fixture contact'), false);
  }
  const help = await dispatch('@andrea send a text to fixture contact: a fake reminder');
  assert.match(help?.text, /@andrea summarize my texts/);
  const progress = sent.length;
  assert.equal(await dispatch(summaries[1], { ...context, senderId: '8', conversationId: '8' }), undefined);
  assert.equal(sent.length, progress, 'Andrea progress is private to the owner');
  assert.equal(reads.length, summaries.length * 2, 'Only summary requests can read Andrea');
} finally {
  globalThis.fetch = savedFetch;
}
assert.equal(models, 0, 'Operational answers must never reach a model');
// A bobserver model turn reads ~/.local/state/openclaw-firstofficer/quota-evidence.json.
// A missing file fails closed before the paid route. This fixture is fresh; the
// missing, exhausted, and paid-fallback cases stay in continuity.test.mjs.
const quotaHome = join(home, '.local', 'state', 'openclaw-firstofficer');
await mkdir(quotaHome, { recursive: true, mode: 0o700 });
await chmod(quotaHome, 0o700);
const quotaFile = join(quotaHome, 'quota-evidence.json');
await writeFile(quotaFile, JSON.stringify({
  version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12,
  observed: Date.now(), exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [],
}), { mode: 0o600 });
await chmod(quotaFile, 0o600);
assert.match((await dispatch('define a branch')).text, /movable reference/);
assert.equal(models, 1);
assert.equal(sent.filter(({ text }) => text === 'On it.').length, 0, 'No interim "On it." message may be sent');
assert.ok(typing > 0, 'Typing stays visible while the work runs');
assert.equal(sent.length, 1, 'Only the approval card is sent directly; every other final answer is the returned reply');
assert.ok(sent[0].payload, 'The only direct send is the memory approval card');

// Synthetic private turns use the installed hook chain, never the Telegram API.
const receipts = async () => (await readFile(join(home, '.openclaw/logs/conductor/exchanges.jsonl'), 'utf8'))
  .trim().split('\n').map(line => JSON.parse(line));
const notifySend = async (text, success, to = owner) => {
  for (const { handler } of hooks.get('message_sent')) {
    await handler({ content: text, to, success }, context);
  }
};
// Settle the earlier model fixture before queuing two identical responses.
await notifySend('A branch is a movable reference to a commit.', true);
const before = (await receipts()).length;
const [one, two] = await Promise.all([dispatch('Hi'), dispatch('Hi')]);
assert.ok(one.text && one.text === two.text);
await notifySend(one.text, true, '8');
await notifySend('unrelated acknowledgement', true);
const direct = (await receipts()).slice(before);
const starts = direct.filter(row => row.event === 'inbound' && row.intent === 'direct');
assert.equal(starts.length, 2);
assert.notEqual(starts[0].exchange, starts[1].exchange);
assert.equal(direct.filter(row => row.event === 'delivery').length, 0);
await notifySend(one.text, false);
await new Promise(resolve => setTimeout(resolve, 25));
await notifySend(two.text, true);
await notifySend(two.text, true);
const complete = (await receipts()).slice(before);
const deliveries = complete.filter(row => row.event === 'delivery');
assert.deepEqual(deliveries.map(row => row.exchange), starts.map(row => row.exchange));
assert.deepEqual(deliveries.map(row => row.error), ['TELEGRAM_SEND', undefined]);
assert.ok(complete.every(row => !row.firstLine && !row.inbound));

const priorWeatherFetch = globalThis.fetch;
let forecastExchange;
try {
  globalThis.fetch = async url => {
    assert.equal(String(url), 'https://api.weather.gov/gridpoints/FWD/89,104/forecast');
    const now = Date.now();
    const day = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Chicago' }).format(now);
    return Response.json({ properties: { updateTime: new Date(now).toISOString(), periods: [{
      startTime: day + 'T00:00:00Z', endTime: new Date(now + 3600000).toISOString(),
      temperatureUnit: 'F', temperature: 67, shortForecast: 'Sunny', isDaytime: true,
    }] } });
  };
  const offset = (await receipts()).length;
  const forecast = await dispatch('Weather in Dallas today');
  assert.match(forecast.text, /Sunny, high 67/);
  await notifySend(forecast.text, true);
  const weather = (await receipts()).slice(offset);
  assert.deepEqual(weather.map(row => row.event), ['inbound', 'reply', 'delivery']);
  assert.equal(new Set(weather.map(row => row.exchange)).size, 1);
  forecastExchange = weather[0].exchange;
  assert.ok(weather.every(row => !row.error && !row.firstLine && !row.inbound));
} finally {
  globalThis.fetch = priorWeatherFetch;
}

// Feed only synthetic correlation keys to the offline monitor. It reads the
// actual temporary trace and never connects to the gateway or Telegram.
const monitor = spawnSync('python3', ['-ESB', fileURLToPath(new URL('./receipt_canary.py', import.meta.url))], {
  input: JSON.stringify([...starts.map(row => row.exchange), forecastExchange]),
  stdio: ['pipe', 'ignore', 'ignore'], timeout: 10000,
});
assert.equal(monitor.status, 0, 'Packaged shortcut receipts must agree with the offline health monitor');
