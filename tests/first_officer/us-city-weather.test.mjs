import assert from 'node:assert/strict';
import { chmod, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { classifyRequest } from '../../first-officer/segment1/dispatch.mjs';
import { standaloneSimple } from '../../first-officer/segment1/model-router.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';
import { _resetGridCacheForTests } from '../../first-officer/segment1/weather.mjs';

const short = (prompt) => ({ model: 'gpt-6-astra', reason: 'short-chat', bytes: prompt.length, fallbacks: [] });
const intentHooks = {
  legacyStatus: () => undefined,
  legacyRequest: () => undefined,
  isControl: () => false,
  isSimple: (text) => standaloneSimple(text, short, {}),
};

const usCityPhrases = [
  ['What is the weather in Austin tomorrow?', 'austin', 'tomorrow'],
  ["What's the weather in Austin?", 'austin', 'today'],
  ['weather in Houston tomorrow', 'houston', 'tomorrow'],
  ['What is the weather in San Antonio tomorrow?', 'san antonio', 'tomorrow'],
  ['Will it rain in Seattle tomorrow?', 'seattle', 'tomorrow'],
  ['Is it cold in Chicago?', 'chicago', 'today'],
  ['What is the temperature in Miami tomorrow?', 'miami', 'tomorrow'],
];

const unavailablePhrases = [
  'What is the weather in Paris tomorrow?',
  "What's the weather in London?",
  'weather in Tokyo tomorrow',
];

const staysSafe = [
  'I need a rain check on visiting Austin',
  "let's wind down before the Houston trip",
  'do not check the weather in Austin',
  'My friend just moved to Austin',
  'Tell me a joke about the weather in Austin and then summarize my texts',
  'What is my schedule in Austin tomorrow?',
  'define an algorithm',
];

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
      period(today, '06', later, '18', true, 71, 'Sunny'),
      period(today, '18', later, '06', false, 58, 'Clear'),
      period(tomorrow, '06', later, '18', true, 75, 'Partly Cloudy'),
      period(tomorrow, '18', later, '06', false, 60, 'Mostly Clear'),
    ],
  };
}

async function registerOwnerTurn(t, servicesExtra = {}) {
  const owner = '7';
  const dir = await mkdtemp(join(tmpdir(), 'fo-us-weather-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const calls = { model: 0, quota: 0 };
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

test('everyday US city weather phrasing resolves to the local NWS lookup', () => {
  for (const [text, city, day] of usCityPhrases) {
    assert.deepEqual(classifyRequest(text, intentHooks), { kind: 'weather-us', day, city }, text);
  }
});

test('non-US or unknown places classify as an explicit weather-unavailable turn', () => {
  for (const text of unavailablePhrases) {
    assert.deepEqual(classifyRequest(text, intentHooks), { kind: 'weather-unavailable' }, text);
  }
});

test('negations, idioms, and other cities in unrelated sentences stay safe', () => {
  for (const text of staysSafe) {
    const kind = classifyRequest(text, intentHooks)?.kind;
    assert.notEqual(kind, 'weather-us', text);
    assert.notEqual(kind, 'weather-unavailable', text);
  }
});

test('US city weather dispatch returns an NWS forecast with zero model calls and zero quota reads', async (t) => {
  _resetGridCacheForTests();
  const payload = forecastProperties();
  const fetched = [];
  t.mock.method(globalThis, 'fetch', async (url) => {
    fetched.push(String(url));
    const target = new URL(String(url));
    assert.equal(target.protocol, 'https:');
    assert.equal(target.hostname, 'api.weather.gov');
    if (target.pathname.startsWith('/points/')) {
      return { ok: true, json: async () => ({ properties: { gridId: 'EWX', gridX: 50, gridY: 60 } }) };
    }
    assert.equal(target.pathname, '/gridpoints/EWX/50,60/forecast');
    return { ok: true, json: async () => ({ properties: payload }) };
  });

  const spied = await registerOwnerTurn(t, {
    subscriptionQuota: async () => {
      throw new Error('US city weather must not read subscription quota');
    },
  });
  const reply = await spied.turn('What is the weather in Austin tomorrow?');
  assert.equal(typeof reply?.text, 'string');
  assert.match(reply.text, /National Weather Service/);
  assert.match(reply.text, /Austin, TX/);
  assert.match(reply.text, /75°F/);
  assert.doesNotMatch(reply.text, /Model quota evidence is missing/);
  assert.equal(spied.calls.model, 0);
  assert.equal(spied.calls.quota, 0);
  assert.equal(fetched.length, 2);

  // A second city question reuses the cached grid: no repeat /points call.
  const again = await spied.turn('What is the weather in Austin?');
  assert.match(again.text, /71°F/);
  assert.equal(fetched.length, 3);
  assert.ok(fetched[2].includes('/gridpoints/EWX/50,60/forecast'));
});

test('an unknown place gets an explicit unavailable reply with zero network calls', async (t) => {
  const fetched = [];
  t.mock.method(globalThis, 'fetch', async (url) => {
    fetched.push(String(url));
    throw new Error('weather-unavailable must not contact the network');
  });
  const spied = await registerOwnerTurn(t);
  const reply = await spied.turn('What is the weather in Paris tomorrow?');
  assert.match(reply.text, /don.t have a local lookup|may not have a local lookup/);
  assert.equal(spied.calls.model, 0);
  assert.equal(fetched.length, 0);
});
