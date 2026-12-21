// Round 14 guardrail: replay recorded Telegram turns through the real classifier
// and dispatch path with stubbed tools, so a known-good conversation stays a
// permanent CI invariant instead of living only in ad hoc assertions.
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { chmod, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { classifyRequest, createDispatch } from '../../first-officer/segment1/dispatch.mjs';
import { standaloneSimple } from '../../first-officer/segment1/model-router.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const fixturesDir = join(here, 'replay');

const short = (prompt) => ({ model: 'gpt-6-astra', reason: 'short-chat', bytes: prompt.length, fallbacks: [] });
const intentHooks = {
  legacyStatus: () => undefined,
  legacyRequest: () => undefined,
  isControl: () => false,
  isSimple: (text) => standaloneSimple(text, short, {}),
};

function loadFixtures() {
  return readdirSync(fixturesDir)
    .filter((name) => name.endsWith('.json'))
    .map((name) => ({ file: name, fixture: JSON.parse(readFileSync(join(fixturesDir, name), 'utf8')) }));
}

function assertReply(reply, turn, label) {
  assert.equal(typeof reply?.text, 'string', label + ': expected a text reply');
  for (const pattern of turn.replyMatches ?? []) {
    assert.match(reply.text, new RegExp(pattern), label + ': reply should match ' + pattern);
  }
  for (const pattern of turn.replyNotMatches ?? []) {
    assert.doesNotMatch(reply.text, new RegExp(pattern), label + ': reply should not match ' + pattern);
  }
}

// "dispatch" mode: classify through the real classifier, then dispatch through a
// stubbed registry. Good for everyday local-tool turns whose live implementation
// talks to a subprocess or network the harness must not contact.
async function replayDispatchFixture(fixture) {
  const owner = '7';
  const registry = {};
  for (const [kind, text] of Object.entries(fixture.registry ?? {})) {
    registry[kind] = { run: async () => ({ text }) };
  }
  const dispatch = createDispatch({
    authorize: () => owner,
    classify: (text) => classifyRequest(text, intentHooks),
    acknowledge: async () => {},
    registry,
    warn: () => {},
  });
  let nextId = 1;
  for (const turn of fixture.turns) {
    const label = fixture.name + ': ' + turn.text;
    const classified = classifyRequest(turn.text, intentHooks);
    if (turn.expectKind !== undefined) assert.equal(classified?.kind, turn.expectKind, label);
    const reply = await dispatch({ content: turn.text, isGroup: false }, { senderId: owner, messageId: String(nextId++) });
    assertReply(reply, turn, label);
  }
}

// "register" mode: the real registerSegmentOne wiring, including continuity and
// the quota gate, so the Round 11 incident and its fail-closed model gate stay
// exercised end to end. Only the NWS forecast fetch and the model completion are
// stubbed; nothing leaves this process.
const quotaReadingFor = (shape, now) => {
  if (shape === 'missing') return undefined;
  const base = {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 40, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [],
  };
  if (shape === 'fresh') return base;
  if (shape === 'expired') return { ...base, observed: now - 11 * 60_000 };
  if (shape === 'exhausted') return { ...base, remaining: 0, exhausted: true };
  if (shape === 'paid') return { ...base, paidFallback: true, fallbacks: ['openai/paid'] };
  throw new Error('Unknown replay quota shape: ' + shape);
};

function forecastPayload(now) {
  const centralDate = (offsetDays) => {
    const today = new Intl.DateTimeFormat('sv-SE', {
      timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(now);
    const target = new Date(today + 'T12:00:00Z');
    target.setUTCDate(target.getUTCDate() + offsetDays);
    return target.toISOString().slice(0, 10);
  };
  const period = (date, startHour, endDate, endHour, isDaytime, temperature, shortForecast) => ({
    startTime: date + 'T' + startHour + ':00:00-06:00',
    endTime: endDate + 'T' + endHour + ':00:00-06:00',
    isDaytime, temperature, temperatureUnit: 'F', shortForecast,
  });
  const today = centralDate(0);
  const tomorrow = centralDate(1);
  const later = centralDate(3);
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

async function replayRegisterFixture(t, fixture) {
  const owner = '7';
  const dir = await mkdtemp(join(tmpdir(), 'fo-replay-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const calls = { model: 0, quota: 0 };
  const pauses = [];
  let dispatch;
  const api = {
    config: { channels: { telegram: {} } },
    on(hook, fn) { if (hook === 'before_dispatch') dispatch = fn; },
    logger: { warn(message) {
      if (message.startsWith('Quota gate closed:')) pauses.push(message);
    } },
    runtime: {
      llm: { complete() { calls.model += 1; throw new Error('Replay fixtures never reach a real model'); } },
      channel: {
        telegram: { sendTypingTelegram() {} },
        outbound: { loadAdapter() { throw new Error('Replay fixtures never send an interim message'); } },
      },
    },
  };
  const priorNode = process.env.FO_LOCAL_NODE;
  process.env.FO_LOCAL_NODE = 'bobserver';
  t.after(() => {
    if (priorNode === undefined) delete process.env.FO_LOCAL_NODE;
    else process.env.FO_LOCAL_NODE = priorNode;
  });
  // Keep the injected reading and the local forecast on one side of Central midnight.
  // At Central noon, UTC today differs from Central tomorrow, guarding against a UTC-today fallback.
  const now = Date.parse(fixture.quota === 'paid' ? '2026-12-20T18:00:00Z' : '2026-12-21T05:59:59.999Z');
  t.mock.method(Date, 'now', () => now);
  const forecastUrl = 'https://api.weather.gov/gridpoints/FWD/89,104/forecast';
  const requests = [];
  t.mock.method(globalThis, 'fetch', async (url) => {
    requests.push(String(url));
    assert.equal(String(url), forecastUrl);
    return { ok: true, json: async () => ({ properties: forecastPayload(now) }) };
  });
  const reading = quotaReadingFor(fixture.quota ?? 'missing', now);
  const services = {
    statusTopic: intentHooks.legacyStatus, parseRequest: intentHooks.legacyRequest,
    controlIntent: intentHooks.isControl, routeFor: short, redacted: (text) => text,
    incomingOwner: (_cfg, event, ctx) => event.isGroup === false && ctx.senderId === owner,
    telegramOwner: () => owner,
    quotaEvidenceFile: join(dir, 'missing-quota.json'),
    andreaSshDirectory: join(dir, 'missing-ssh'),
    continuityFile: null,
    ...(reading !== undefined ? {
      subscriptionQuota: async () => {
        calls.quota += 1;
        return reading;
      },
    } : {}),
  };
  const expectedRequests = [];
  registerSegmentOne(api, new Map(), services);
  let nextId = 1;
  for (const turn of fixture.turns) {
    const label = fixture.name + ': ' + turn.text;
    const classified = classifyRequest(turn.text, intentHooks);
    if (turn.expectKind !== undefined) assert.equal(classified?.kind, turn.expectKind, label);
    const reply = await dispatch({ content: turn.text, isGroup: false }, { senderId: owner, messageId: String(nextId++) });
    assertReply(reply, turn, label);
    if (recoveryQuotas.has(fixture.name)) {
      const reason = { paid: /Paid or fallback routes/, expired: /evidence is expired/, exhausted: /quota is exhausted/ };
      assert.equal(pauses.length, 1, label + ': expected one quota hold');
      assert.match(pauses[0], reason[fixture.quota], label);
      if (turn.expectKind === 'weather') {
        assert.match(reply.text, /National Weather Service/);
        assert.match(reply.text, /Dallas, Monday, Dec 21/);
        assert.match(reply.text, /Partly Sunny/);
        assert.doesNotMatch(reply.text, /Everyday chat is paused|Model quota evidence|No paid route|Paid or fallback routes/);
        assert.match(reply.text, /61\u00b0F/);
      } else {
        const exhausted = fixture.quota === 'exhausted';
        assert.match(reply.text, /Everyday chat is paused/);
        assert.match(reply.text, exhausted ? /allowance is used up/ : /reading is current/);
        assert.doesNotMatch(reply.text, exhausted ? /reading is current/ : /allowance is used up/);
        assert.doesNotMatch(reply.text, /Model quota evidence|No paid route|Paid or fallback routes/);
      }
    }
    if (turn.expectKind === 'weather') expectedRequests.push(forecastUrl);
    assert.deepEqual(requests, expectedRequests, label + ': forecast requests');
    assert.equal(calls.model, turn.expectModelCalls, label + ': model calls');
    if (turn.expectQuotaReads !== undefined) assert.equal(calls.quota, turn.expectQuotaReads, label + ': quota reads');
  }
}

const fixtures = loadFixtures();
const recoveryQuotas = new Map([
  ['exhausted-quota-recovery', 'exhausted'],
  ['paid-fallback-quota-recovery', 'paid'],
  ['expired-quota-recovery', 'expired'],
]);

test('every replay fixture file is well-formed', () => {
  const names = new Set();
  for (const { file, fixture } of fixtures) {
    assert.equal(fixture.name, file.replace(/\.json$/, ''), file + ': name must match its filename');
    assert.ok(!names.has(fixture.name), 'duplicate fixture name ' + fixture.name);
    names.add(fixture.name);
    assert.ok(['dispatch', 'register'].includes(fixture.mode), file + ': unknown mode');
    assert.ok(Array.isArray(fixture.turns) && fixture.turns.length > 0, file + ': needs at least one turn');
    if (recoveryQuotas.has(fixture.name)) {
      assert.equal(fixture.mode, 'register', file);
      assert.equal(fixture.quota, recoveryQuotas.get(fixture.name), file);
      assert.deepEqual(fixture.turns.map(turn => turn.expectKind), ['simple', 'weather'], file);
      for (const turn of fixture.turns) {
        assert.equal(turn.expectModelCalls, 0, file);
        assert.equal(turn.expectQuotaReads, 1, file);
      }
    }
  }
  for (const name of [
    'dallas-weather-incident', 'missing-quota-model-turn', 'greeting',
    'github-open-prs', 'texts-summary', 'send-approval-deny', ...recoveryQuotas.keys(),
  ]) {
    assert.ok(names.has(name), 'missing required replay fixture: ' + name);
  }
});

for (const { fixture } of fixtures) {
  test('replay: ' + fixture.name, async (t) => {
    if (fixture.mode === 'dispatch') {
      await replayDispatchFixture(fixture);
    } else {
      await replayRegisterFixture(t, fixture);
    }
  });
}
