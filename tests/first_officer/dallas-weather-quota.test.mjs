import assert from 'node:assert/strict';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { classifyRequest } from '../../first-officer/segment1/dispatch.mjs';
import { standaloneSimple } from '../../first-officer/segment1/model-router.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';

const short = (prompt) => ({ model: 'gpt-6-astra', reason: 'short-chat', bytes: prompt.length, fallbacks: [] });
const intentHooks = {
  legacyStatus: () => undefined,
  legacyRequest: () => undefined,
  isControl: () => false,
  isSimple: (text) => standaloneSimple(text, short, {}),
};

const weatherPhrases = [
  ['What is the weather going to be like tomorrow in Dallas?', 'tomorrow'],
  ["What's the weather going to be like in Dallas tomorrow?", 'tomorrow'],
  ["How's the weather in Dallas going to be tomorrow?", 'tomorrow'],
  ['Will it rain in Dallas tomorrow?', 'tomorrow'],
  ['Is it going to rain in Dallas?', 'today'],
  ['Dallas forecast for tomorrow', 'tomorrow'],
  ['weather tomorrow dallas', 'tomorrow'],
  ["What's the weather like in Dallas?", 'today'],
  ["What's the weather in Dallas tomorrow?", 'tomorrow'],
  ['What’s the weather in Dallas tomorrow?', 'tomorrow'],
  ['What is the weather in Dallas tomorrow?', 'tomorrow'],
  ['weather in dallas', 'today'],
  ['dallas weather', 'today'],
  ['dallas forecast tomorrow', 'tomorrow'],
  ['check the weather in dallas today', 'today'],
  ['show me the forecast in dallas', 'today'],
  ['weather in Dallas tonight', 'today'],
  ['What is the temperature in Dallas tomorrow?', 'tomorrow'],
  ['Is it cold in Dallas?', 'today'],
  ['Will it be hot in Dallas tomorrow?', 'tomorrow'],
  ["What's the weather right now in Dallas?", 'today'],
  ['Dallas forecast this morning', 'today'],
];

const notWeather = [
  'I need a rain check on dinner',
  "let's wind down",
  'do not check the weather',
  'do not check the weather in Dallas',
  'weather in Austin tomorrow',
  'What is the weather going to be like tomorrow in Austin?',
  'Tell me a joke about the weather in Dallas and then summarize my texts',
  'define an algorithm',
  'I have cold feet about Dallas',
  'do not check if it is cold in Dallas',
];

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

function centralDate(now, offsetDays = 0) {
  const today = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(now);
  const target = new Date(today + 'T12:00:00Z');
  target.setUTCDate(target.getUTCDate() + offsetDays);
  return target.toISOString().slice(0, 10);
}

function forecastProperties(now = Date.now()) {
  const period = (date, startHour, endDate, endHour, isDaytime, temperature, shortForecast) => ({
    startTime: date + 'T' + startHour + ':00:00-06:00',
    endTime: endDate + 'T' + endHour + ':00:00-06:00',
    isDaytime, temperature, temperatureUnit: 'F', shortForecast,
  });
  const today = centralDate(now, 0);
  const tomorrow = centralDate(now, 1);
  const later = centralDate(now, 3);
  return {
    updateTime: new Date(now - 60_000).toISOString(),
    periods: [
      period(today, '06', later, '18', true, 54, 'Sunny'),
      period(today, '18', later, '06', false, 38, 'Clear'),
      period(tomorrow, '06', later, '18', true, 61, 'Partly Sunny'),
      period(tomorrow, '18', later, '06', false, 41, 'Mostly Clear'),
    ],
  };
}

async function registerOwnerTurn(t, servicesExtra = {}) {
  const owner = '7';
  const dir = await mkdtemp(join(tmpdir(), 'fo-dallas-weather-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const calls = { model: 0, quota: 0, fetch: [] };
  let dispatch;
  const api = {
    config: { channels: { telegram: {} } },
    on(hook, fn) { if (hook === 'before_dispatch') dispatch = fn; },
    logger: { warn() {} },
    runtime: {
      llm: { complete() { calls.model += 1; throw new Error('model should not run'); } },
      channel: {
        telegram: { sendTypingTelegram() {} },
        outbound: { loadAdapter() { throw new Error('no interim send'); } },
      },
    },
  };
  const priorNode = process.env.FO_LOCAL_NODE;
  process.env.FO_LOCAL_NODE = 'bobserver';
  t.after(() => {
    if (priorNode === undefined) delete process.env.FO_LOCAL_NODE;
    else process.env.FO_LOCAL_NODE = priorNode;
  });
  const services = {
    statusTopic: intentHooks.legacyStatus, parseRequest: intentHooks.legacyRequest,
    controlIntent: intentHooks.isControl, routeFor: short, redacted: (text) => text,
    incomingOwner: (_cfg, event, ctx) => event.isGroup === false && ctx.senderId === owner,
    telegramOwner: () => owner,
    quotaEvidenceFile: join(dir, 'missing-quota.json'),
    andreaSshDirectory: join(dir, 'missing-ssh'),
    continuityFile: null,
    ...servicesExtra,
  };
  if (typeof services.subscriptionQuota === 'function') {
    const readQuota = services.subscriptionQuota;
    services.subscriptionQuota = async () => {
      calls.quota += 1;
      return readQuota();
    };
  }
  registerSegmentOne(api, new Map(), services);
  let nextId = 1;
  const turn = (content) => dispatch({ content, isGroup: false }, { senderId: owner, messageId: String(nextId++) });
  return { calls, dir, turn };
}

test('everyday Dallas weather phrasing classifies as a local weather lookup', () => {
  for (const [text, day] of weatherPhrases) {
    assert.deepEqual(classifyRequest(text, intentHooks), { kind: 'weather', day }, text);
  }
});

test('negations, other cities, and unrelated weather mentions are not Dallas weather', () => {
  for (const text of notWeather) {
    assert.notEqual(classifyRequest(text, intentHooks)?.kind, 'weather', text);
  }
});

test('Dallas weather dispatch returns an NWS forecast without reading quota evidence', async (t) => {
  const payload = forecastProperties();
  const fetched = [];
  t.mock.method(globalThis, 'fetch', async (url) => {
    fetched.push(String(url));
    assert.equal(String(url), 'https://api.weather.gov/gridpoints/FWD/89,104/forecast');
    return { ok: true, json: async () => ({ properties: payload }) };
  });

  const missingFile = await registerOwnerTurn(t);
  const reply = await missingFile.turn('What is the weather going to be like tomorrow in Dallas?');
  assert.equal(typeof reply?.text, 'string');
  assert.match(reply.text, /National Weather Service/);
  assert.match(reply.text, /Dallas/);
  assert.match(reply.text, /61°F/);
  assert.doesNotMatch(reply.text, /Model quota evidence is missing/);
  assert.equal(missingFile.calls.model, 0);

  const spied = await registerOwnerTurn(t, {
    subscriptionQuota: async () => {
      throw new Error('Dallas weather must not read subscription quota');
    },
  });
  for (const [text, day] of weatherPhrases) {
    const forecast = await spied.turn(text);
    assert.match(forecast.text, /National Weather Service/, text);
    assert.doesNotMatch(forecast.text, /Model quota evidence is missing/, text);
    if (day === 'tomorrow') assert.match(forecast.text, /61°F/, text);
    else assert.match(forecast.text, /54°F/, text);
  }
  assert.equal(spied.calls.quota, 0);
  assert.equal(spied.calls.model, 0);
  assert.equal(fetched.length, 1 + weatherPhrases.length);
});

test('a bobserver model turn still fails closed when quota evidence is missing, exhausted, or paid', async (t) => {
  const missing = await registerOwnerTurn(t);
  const missingReply = await missing.turn('define an algorithm');
  assert.match(missingReply.text, /Everyday chat is paused/);
  assert.doesNotMatch(missingReply.text, /Model quota evidence is missing|No paid route was contacted/);
  assert.equal(missing.calls.model, 0);

  const now = Date.now();
  for (const [label, reading, pattern] of [
    ['exhausted', quotaReading(now, { remaining: 0, exhausted: true }), /allowance is used up/],
    ['paid', quotaReading(now, { paidFallback: true, fallbacks: ['openai/paid'] }), /Everyday chat is paused/],
  ]) {
    const closed = await registerOwnerTurn(t, {
      subscriptionQuota: async () => reading,
    });
    const reply = await closed.turn('define an algorithm');
    assert.match(reply.text, pattern, label);
    assert.doesNotMatch(reply.text, /No paid route was contacted/, label);
    assert.equal(closed.calls.model, 0, label);
  }

  const dir = await mkdtemp(join(tmpdir(), 'fo-dallas-quota-file-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const file = join(dir, 'quota-evidence.json');
  await writeFile(file, JSON.stringify(quotaReading(now, { remaining: 0, exhausted: true })), { mode: 0o600 });
  const fromFile = await registerOwnerTurn(t, {
    quotaEvidenceFile: file,
  });
  const fileReply = await fromFile.turn('define an algorithm');
  assert.match(fileReply.text, /allowance is used up/);
  assert.equal(fromFile.calls.model, 0);
});
