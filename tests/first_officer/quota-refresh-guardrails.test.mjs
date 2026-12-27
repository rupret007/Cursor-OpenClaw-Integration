import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { chmod, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { classifyRequest } from '../../first-officer/segment1/dispatch.mjs';
import { fastProvider, standaloneSimple } from '../../first-officer/segment1/model-router.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';
import { standaloneGateStatus, standaloneQuotaStatus } from '../../first-officer/segment1/tools.mjs';

const repo = fileURLToPath(new URL('../..', import.meta.url));
const probe = join(repo, 'scripts/andrea_quota_probe_openclaw.py');
const short = (prompt) => ({ model: 'gpt-6-astra', reason: 'short-chat', bytes: prompt.length, fallbacks: [] });
const intentHooks = {
  legacyStatus: () => undefined,
  legacyRequest: () => undefined,
  isControl: () => false,
  isSimple: (text) => standaloneSimple(text, short, {}),
};

const everydayLocal = [
  'What is the weather going to be like tomorrow in Dallas?',
  'What time is it?',
  'Hi',
  'Hello Andrea',
  'What time is it now?',
  'repo status',
  'review this diff',
];

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

function usageSnapshot(now, extra = {}) {
  return {
    usage: {
      updatedAt: now,
      providers: [{
        provider: 'openai',
        displayName: 'OpenAI',
        plan: 'pro',
        windows: [{ label: '168h', usedPercent: 3, resetAt: now + 86_400_000 }],
        billing: [{ type: 'balance', amount: 0, unit: 'credits' }],
        ...extra,
      }],
    },
  };
}

async function registerOwnerTurn(t, servicesExtra = {}, complete) {
  const owner = '7';
  const dir = await mkdtemp(join(tmpdir(), 'fo-quota-guard-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  assert.equal(fastProvider, 'openai', 'Run the quota suite with FO_LOCAL_NODE=bobserver before module import');
  const socket = process.env.FO_ANDREA_PRO_SOCKET;
  delete process.env.FO_ANDREA_PRO_SOCKET;
  t.after(() => { if (socket !== undefined) process.env.FO_ANDREA_PRO_SOCKET = socket; });
  const calls = { model: 0, quota: 0, refresh: 0, evidenceLookups: 0, reasons: [] };
  let dispatch;
  const api = {
    config: { channels: { telegram: {} } },
    on(hook, fn) { if (hook === 'before_dispatch') dispatch = fn; },
    logger: { warn(message) {
      if (message.startsWith('Quota gate closed:')) calls.reasons.push(message);
    } },
    runtime: {
      llm: {
        complete(request) {
          calls.model += 1;
          if (complete) return complete(request);
          throw new Error('model should not run');
        },
      },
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
    readRepoStatus: async () => ({
      kind: 'pulls', text: 'Repo status is local.', observed: Date.now(),
    }),
    ...servicesExtra,
  };
  if (typeof services.subscriptionQuota === 'function') {
    const readQuota = services.subscriptionQuota;
    services.subscriptionQuota = async () => {
      calls.quota += 1;
      return readQuota();
    };
  }
  if (typeof services.refreshQuota === 'function') {
    const refresh = services.refreshQuota;
    services.refreshQuota = async () => {
      calls.refresh += 1;
      return refresh();
    };
  }
  const evidencePath = services.quotaEvidenceFile;
  Object.defineProperty(services, 'quotaEvidenceFile', {
    get() { calls.evidenceLookups += 1; return evidencePath; },
  });
  registerSegmentOne(api, new Map(), services);
  let nextId = 1;
  const turn = (content) => dispatch({ content, isGroup: false }, { senderId: owner, messageId: String(nextId++) });
  return { calls, dir, turn };
}

test('everyday local queries never return Model quota evidence is missing', async (t) => {
  t.mock.method(globalThis, 'fetch', async (url) => {
    assert.equal(String(url), 'https://api.weather.gov/gridpoints/FWD/89,104/forecast');
    const now = Date.now();
    const today = new Intl.DateTimeFormat('sv-SE', {
      timeZone: 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(now);
    const tomorrowDate = new Date(today + 'T12:00:00Z');
    tomorrowDate.setUTCDate(tomorrowDate.getUTCDate() + 1);
    const tomorrow = tomorrowDate.toISOString().slice(0, 10);
    return {
      ok: true,
      json: async () => ({
        properties: {
          updateTime: new Date(now - 60_000).toISOString(),
          periods: [
            {
              startTime: today + 'T06:00:00-06:00', endTime: today + 'T18:00:00-06:00',
              isDaytime: true, temperature: 54, temperatureUnit: 'F', shortForecast: 'Sunny',
            },
            {
              startTime: tomorrow + 'T06:00:00-06:00', endTime: tomorrow + 'T18:00:00-06:00',
              isDaytime: true, temperature: 61, temperatureUnit: 'F', shortForecast: 'Partly Sunny',
            },
          ],
        },
      }),
    };
  });
  const turn = await registerOwnerTurn(t, {
    subscriptionQuota: async () => {
      throw new Error('local tools must not read subscription quota');
    },
  });
  for (const text of everydayLocal) {
    const reply = await turn.turn(text);
    assert.equal(typeof reply?.text, 'string', text);
    assert.doesNotMatch(reply.text, /Model quota evidence is missing/, text);
    assert.doesNotMatch(reply.text, /No paid route was contacted/, text);
  }
  assert.equal(turn.calls.quota, 0);
  assert.equal(turn.calls.model, 0);
});

test('internal gate text is not shown for local tools', async (t) => {
  assert.equal(classifyRequest('Hi', intentHooks)?.kind, 'local');
  assert.equal(classifyRequest('What time is it now?', intentHooks)?.kind, 'local');
  assert.equal(classifyRequest('repo status', intentHooks)?.kind, 'repo');
  assert.equal(classifyRequest('review this diff', intentHooks)?.kind, 'review');
  const turn = await registerOwnerTurn(t, {
    subscriptionQuota: async () => {
      throw new Error('local tools must not read subscription quota');
    },
  });
  for (const text of ['Hi', 'What time is it?', 'repo status', 'review this diff']) {
    const reply = await turn.turn(text);
    assert.doesNotMatch(reply.text, /quota evidence|No paid route was contacted|approved subscription route/i, text);
  }
  assert.equal(turn.calls.quota, 0);
  assert.equal(turn.calls.model, 0);
});

test('requested gate and quota readings survive adjacent routing notices', async t => {
  const observed = Date.parse('2027-01-01T01:15:00Z') / 1000;
  const now = () => observed * 1000;
  const gate = await standaloneGateStatus({
    now, local: 'bobserver', read: async () => ({ node: 'bobserver', hold: true, running: false, observed }),
  });
  const usage = await standaloneQuotaStatus({
    now, read: async () => ({ observed, session: { used: 25, reset: observed + 3600 } }),
  });
  const { calls, turn } = await registerOwnerTurn(t, {
    gateStatus: async () => 'Quota gate closed: Model quota evidence is missing.\n' + gate,
    quotaStatus: async () => usage + '\nModel quota evidence is missing. No paid route was contacted.',
  });
  assert.equal((await turn('gate status')).text, 'HOLD is active · observed Dec 31, 2026, 7:15 PM CT.');
  assert.equal((await turn('quota status')).text, [
    '5-hour · 25% used · resets Dec 31, 2026, 8:15 PM CT', 'weekly · unavailable',
    'Local Codex only · checked Dec 31, 2026, 7:15 PM CT.',
  ].join('\n'));
  assert.equal(calls.evidenceLookups, 0);
  assert.equal(calls.model, 0);
});

test('refresh never invents remaining and never uses a paid fallback', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'fo-quota-probe-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const now = Date.now();
  const good = join(dir, 'usage.json');
  await writeFile(good, JSON.stringify(usageSnapshot(now)));
  const mapped = spawnSync('python3', ['-B', probe], {
    encoding: 'utf8',
    env: { ...process.env, QUOTA_USAGE_JSON: good, CODEX_HOME: join(dir, '.codex-jeff') },
  });
  assert.equal(mapped.status, 0, mapped.stderr);
  const reading = JSON.parse(mapped.stdout);
  assert.equal(reading.remaining, 97);
  assert.equal(reading.paidFallback, false);
  assert.deepEqual(reading.fallbacks, []);
  assert.equal(reading.profile, 'openai:jeff-pro');
  assert.equal(reading.model, 'openai/gpt-6-astra');
  assert.doesNotMatch(mapped.stdout, /codex-jeff|accountEmail|token/i);

  const missingWindow = join(dir, 'missing-window.json');
  await writeFile(missingWindow, JSON.stringify({
    usage: { updatedAt: now, providers: [{ provider: 'openai', plan: 'pro', windows: [] }] },
  }));
  const refusedWindow = spawnSync('python3', ['-B', probe], {
    encoding: 'utf8', env: { ...process.env, QUOTA_USAGE_JSON: missingWindow },
  });
  assert.equal(refusedWindow.status, 2);
  assert.equal(refusedWindow.stdout.trim(), '');

  const paid = join(dir, 'paid.json');
  await writeFile(paid, JSON.stringify(usageSnapshot(now, {
    billing: [{ type: 'balance', amount: 12, unit: 'credits' }],
  })));
  const refusedPaid = spawnSync('python3', ['-B', probe], {
    encoding: 'utf8', env: { ...process.env, QUOTA_USAGE_JSON: paid },
  });
  assert.equal(refusedPaid.status, 2);

  const jeff = spawnSync('python3', ['-B', probe, join(dir, '.codex-jeff', 'auth.json')], {
    encoding: 'utf8', env: { ...process.env, QUOTA_USAGE_JSON: good },
  });
  assert.equal(jeff.status, 2);
});

test('a missing simple turn refreshes once from a real reading, then proceeds', async (t) => {
  const now = Date.now();
  const dir = await mkdtemp(join(tmpdir(), 'fo-quota-refresh-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const file = join(dir, 'quota-evidence.json');
  const turn = await registerOwnerTurn(t, {
    quotaEvidenceFile: file,
    refreshQuota: async () => {
      await writeFile(file, JSON.stringify(quotaReading(now, { remaining: 97 })), { mode: 0o600 });
    },
  });
  const reply = await turn.turn('define an algorithm');
  assert.equal(turn.calls.refresh, 1);
  assert.equal(turn.calls.model, 1);
  // The stub model still throws, so the user sees the model failure copy, not a quota gate.
  assert.doesNotMatch(reply.text ?? '', /Model quota evidence is missing|Everyday chat is paused/);
});

test('exhausted, stale, unreadable, or paid-fallback evidence still fails closed', async (t) => {
  const now = Date.now();
  for (const [label, extra] of [
    ['exhausted', { remaining: 0, exhausted: true }],
    ['stale', { observed: now - 11 * 60 * 1000 }],
    ['paid', { paidFallback: true, fallbacks: ['openai/paid'] }],
  ]) {
    const closed = await registerOwnerTurn(t, {
      subscriptionQuota: async () => quotaReading(now, extra),
    });
    const reply = await closed.turn('define an algorithm');
    assert.match(reply.text, /Everyday chat is paused/, label);
    assert.equal(closed.calls.model, 0, label);
    assert.equal(closed.calls.refresh, 0, label);
  }

  const dir = await mkdtemp(join(tmpdir(), 'fo-quota-unreadable-'));
  await chmod(dir, 0o700);
  t.after(() => rm(dir, { recursive: true, force: true }));
  const file = join(dir, 'quota-evidence.json');
  await writeFile(file, '{', { mode: 0o600 });
  const unreadable = await registerOwnerTurn(t, {
    quotaEvidenceFile: file,
    refreshQuota: async () => {
      throw new Error('unreadable evidence must not refresh');
    },
  });
  const reply = await unreadable.turn('define an algorithm');
  assert.match(reply.text, /Everyday chat is paused/);
  assert.equal(unreadable.calls.model, 0);
  assert.equal(unreadable.calls.refresh, 0);
});

const paused = 'Everyday chat is paused. I can’t check your usage right now.';
const exhausted = 'Everyday chat is paused because your allowance is used up.';

for (const [outcome, replacement, expectedPause] of [
  ['throws', null, paused],
  ['leaves the file untouched', null, paused],
  ['rewrites stale evidence', { observed: Date.now() - 15 * 60_000 }, paused],
  ['writes paid evidence', { paidFallback: true, fallbacks: ['openai/paid'] }, paused],
  ['writes exhausted evidence', { remaining: 0, exhausted: true }, exhausted],
  ['writes fresh subscription evidence', {}, null],
]) {
  test(`expired quota file when refresh ${outcome}`, async (t) => {
    const dir = await mkdtemp(join(tmpdir(), 'fo-expired-quota-'));
    t.after(() => rm(dir, { recursive: true, force: true }));
    await chmod(dir, 0o700);
    const file = join(dir, 'quota-evidence.json');
    const writeReading = (reading) => writeFile(file, JSON.stringify(reading), { mode: 0o600 });
    await writeReading(quotaReading(Date.now() - 11 * 60_000));

    const { calls, turn } = await registerOwnerTurn(t, {
      quotaEvidenceFile: file,
      refreshQuota: async () => {
        if (outcome === 'throws') throw new Error('synthetic refresh failure');
        if (replacement) await writeReading(quotaReading(Date.now(), replacement));
        // Only the file can authorize chat, even when refresh reports success.
        return expectedPause ? quotaReading(Date.now()) : false;
      },
    }, (request) => {
      assert.equal(request.model, 'openai/gpt-6-astra@openai:jeff-pro');
      assert.ok(!Object.hasOwn(request, 'fallbacks') || (Array.isArray(request.fallbacks) && request.fallbacks.length === 0));
      return { provider: 'openai', model: 'gpt-6-astra', stopReason: 'stop', text: 'A fixture answer.' };
    });

    const reply = await turn('define an algorithm');
    assert.equal(calls.refresh, 1);
    assert.equal(calls.model, expectedPause ? 0 : 1);
    assert.equal(reply.text, expectedPause ?? 'A fixture answer.');
    assert.ok(calls.evidenceLookups > 0);
    if (expectedPause) {
      const reason = replacement?.paidFallback ? /Paid or fallback routes/
        : replacement?.exhausted ? /quota is exhausted/ : /evidence is expired/;
      assert.equal(calls.reasons.length, 1);
      assert.match(calls.reasons[0], reason);
      const lookups = calls.evidenceLookups;
      assert.equal((await turn('Hi')).text, 'Hi.');
      assert.match((await turn('What time is it?')).text, /^It's .*C[SD]T\.$/);
      assert.equal(calls.evidenceLookups, lookups);
      assert.equal(calls.refresh, 1);
      assert.equal(calls.model, 0);
    }
    const next = await turn('define a function');
    assert.equal(next.text, expectedPause ?? 'A fixture answer.');
    assert.equal(calls.refresh, expectedPause && !replacement?.exhausted && !replacement?.paidFallback ? 2 : 1);
    assert.equal(calls.model, expectedPause ? 0 : 2);
  });
}
