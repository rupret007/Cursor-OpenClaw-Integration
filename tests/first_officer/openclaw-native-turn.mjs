// Node 24, OpenClaw 2026.11.5, trusted *staged* First Officer candidate.
// The compiled module names deliberately pin this integration test to the host build.
import assert from 'node:assert/strict';
import child from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { promisify } from 'node:util';

const [sdk, candidate, mode = 'dispatch', fixture] = process.argv.slice(2);
assert.ok(['dispatch', 'registered', 'withheld'].includes(mode));
const registered = mode !== 'dispatch';
assert.ok(isAbsolute(sdk) && isAbsolute(candidate));
assert.equal(JSON.parse(readFileSync(join(sdk, 'package.json'))).version, '2026.11.5');
const dir = mkdtempSync(join(tmpdir(), 'andrea-turn-'));
const workspaceDir = join(dir, 'workspace');
const home = join(dir, 'home');
const state = join(dir, 'state');
const cfgFile = join(state, 'openclaw.json');
for (const path of [home, state, workspaceDir]) mkdirSync(path, { mode: 0o700 });
const env = {
  PATH: '/usr/bin:/bin', HOME: home, TMPDIR: dir, TZ: 'UTC',
  OPENCLAW_HOME: home, OPENCLAW_STATE_DIR: state, OPENCLAW_CONFIG_PATH: cfgFile,
  OPENCLAW_NO_RESPAWN: '1', ANDREA_SYNC_BACKGROUND_ENABLED: '0', OPENAI_API_ENABLED: '0',
};
const plugin = join(dir, 'plugin');
child.execFileSync(process.execPath, [
  fileURLToPath(new URL('../../first-officer/andrea-evidence/package-offline.mjs', import.meta.url)), plugin,
], { env, cwd: dir, timeout: 10000 });
// Only the temporary test package receives a synthetic host adapter.
if (fixture !== undefined) {
  assert.equal(fixture, 'receipt');
  assert.equal(mode, 'registered');
  const entry = join(plugin, 'index.mjs');
  const source = readFileSync(entry, 'utf8');
  const factory = 'createEvidenceTool(api, toolContext)';
  assert.ok(source.includes(factory));
  writeFileSync(entry, source.replace(factory, `createEvidenceTool(api, toolContext, {
    async readRelease() {
      const id = { repo: 'rupret007/Cursor-OpenClaw-Integration',
        environment: 'bobserver/andrea', commit: 'a'.repeat(40),
        bundle: 'b'.repeat(64), activation: 'c'.repeat(32) };
      return { deployment: { ...id, state: 'active', at: Date.now() - 30000 },
        health: { ...id, healthy: true, at: Date.now() - 1000 }, isCurrent: () => true };
    }
  })`));
}
const tool = 'andrea_project_progress';
const model = 'openai/gpt-6-astra';
const conductor = 'first-officer-conductor';
const guardId = 'first-officer-exec-guard';
const conductorEntry = {
  enabled: true, hooks: mode === 'withheld' ? {} : { allowConversationAccess: true },
  llm: { allowModelOverride: true, allowedModels: [model], allowedCompletionModels: [model] },
};
const ids = ['knowledge', 'andrea-evidence'];
const paths = [plugin];
if (registered) {
  ids.unshift(guardId, conductor);
  paths.unshift(join(candidate, guardId + '.mjs'), join(candidate, 'round6/runtime', conductor + '.mjs'));
}
const telegram = { enabled: false, dmPolicy: 'allowlist', allowFrom: ['70007'], execApprovals: { approvers: ['70007'] } };
writeFileSync(cfgFile, JSON.stringify({
  logging: { file: join(dir, 'offline.log') }, channels: { telegram }, tools: { allow: [tool] },
  auth: { order: { openai: ['openai:jeff-pro'] } },
  agents: {
    defaults: { workspace: workspaceDir, userTimezone: 'America/Chicago',
      model: { primary: model, fallbacks: [] }, modelPolicy: { allow: [model] } },
    entries: { main: { thinkingDefault: 'low' } },
  },
  plugins: {
    allow: ids, slots: { memory: 'knowledge' }, load: { paths },
    entries: {
      knowledge: { enabled: true }, 'andrea-evidence': { enabled: true, config: { enabled: true } },
      ...(registered ? { [guardId]: { enabled: true }, [conductor]: conductorEntry } : {}),
    },
  },
}), { mode: 0o600 });

// Set the private environment before loading any application or SDK modules.
for (const key of Object.keys(process.env)) delete process.env[key];
Object.assign(process.env, env);
process.chdir(dir);
globalThis.fetch = () => { throw Error('Unexpected network request'); };
let lookups = 0;
const unexpected = () => { throw Error('Unexpected subprocess'); };
child.execFile = Object.assign(unexpected, { [promisify.custom]: async (file, args) => {
  if (file !== '/usr/bin/nice' || args[3] !== 'api' || args[4] !== 'graphql') unexpected();
  lookups++;
  const mergedAt = new Date(Date.now() - 60000).toISOString().split('.')[0] + 'Z';
  return { stdout: JSON.stringify({ data: {
    viewer: { login: 'rupret007' }, repository: {
      nameWithOwner: 'rupret007/Cursor-OpenClaw-Integration',
      pullRequests: {
        nodes: [{ number: 77, mergedAt, baseRefName: 'main', mergeCommit: { oid: 'a'.repeat(40) } }],
        pageInfo: { hasNextPage: false, endCursor: null },
      },
    },
  } }) };
} });
syncBuiltinESMExports();

const dist = join(sdk, 'dist');
const snap = await import(dist + '/plugin-sdk/runtime-config-snapshot.js');
const ready = await snap.captureRuntimeConfigAsyncReader()();
const { upsertSessionEntry, resolveStorePath, getSessionEntryAsync } = await import(dist + '/plugin-sdk/session-store-runtime.js');
const sessionKey = 'agent:main:telegram:direct:70007', agentId = 'main', sessionId = randomUUID();
const storePath = resolveStorePath(undefined, { agentId });
assert.ok(storePath.startsWith(dir + '/'));
const session = { sessionKey, agentId, storePath };
await upsertSessionEntry({ ...session, entry: { sessionId, updatedAt: Date.now(), chatType: 'direct', channel: 'telegram' } });
const entry = await getSessionEntryAsync(session);
const { a: load } = await import(dist + '/loader-runtime-load-skSHLd6T.mjs');
const registry = await load({ config: ready, workspaceDir, onlyPluginIds: ids });
for (const id of ids) assert.equal(registry.plugins.find(p => p.id === id)?.status, 'loaded', id);
if (registered) {
  const has = name => registry.typedHooks.some(row => row.pluginId === conductor && row.hookName === name);
  for (const name of ['before_dispatch', 'before_tool_call', 'message_sent']) assert.ok(has(name), name);
  for (const name of ['before_agent_run', 'before_prompt_build']) assert.equal(has(name), mode === 'registered', name);
  if (mode === 'withheld') {
    const runtime = join(candidate, 'round6/runtime');
    const { nativeEvidenceOwner } = await import(pathToFileURL(join(runtime, 'segment1/evidence-policy.mjs')));
    const { telegramOwner } = await import(pathToFileURL(join(runtime, 'owner.mjs')));
    const eligible = config => nativeEvidenceOwner({ runtime: { config: { current: () => config } } },
      telegramOwner, () => 'bobserver');
    assert.equal(eligible(ready), undefined);
    const positive = structuredClone(ready);
    positive.plugins.entries[conductor].hooks = { allowConversationAccess: true };
    assert.equal(eligible(positive), '70007');
    assert.equal(lookups, 0);
    console.log('PASS withheld conductor hooks, no offer, positive control');
  }
}
if (mode !== 'withheld') {
  const { t: resolveAudience } = await import(dist + '/attempt-memory-audience-BDhEcMq1.mjs');
  const lease = await resolveAudience({ ...session, sessionId, run: { config: ready, senderIsOwner: true },
    admission: { storePath, entry } });
  assert.equal(lease.memoryAudience?.kind, 'owner-private');
  let checkAfterRelease;
  try {
    checkAfterRelease = await replay(lease);
  } finally {
    lease.release();
  }
  await checkAfterRelease();
  console.log('PASS', mode, 'quota, owner audience, host guard, refusal and one mock read');
}

async function replay(lease) {
  const { t: makeHook } = await import(dist + '/hook-context-CkCsMAKa.mjs');
  const { a: initialize, n: getRunner } = await import(dist + '/hook-runner-global-VvN_L987.mjs');
  const { t: context } = await import(dist + '/attempt-tool-run-context-BsMGyVOn.mjs');
  const { createOpenClawCodingToolsInternalAsync: create } = await import(dist + '/agent-tools.async-D--ffa56.mjs');
  const quotaHome = join(home, '.local/state/openclaw-firstofficer');
  mkdirSync(quotaHome, { recursive: true, mode: 0o700 });
  function quota(remaining) {
    writeFileSync(join(quotaHome, 'quota-evidence.json'), JSON.stringify({
      version: 1, profile: 'openai:jeff-pro', model, remaining, observed: Date.now(),
      exhausted: remaining === 0, paidFallback: false, source: 'subscription', fallbacks: [],
    }), { mode: 0o600 });
  }
  const ctx = makeHook({
    sessionId, sessionKey, agentId, runId: randomUUID(), trigger: 'user', channel: 'telegram',
    channelId: 'telegram', accountId: 'default', senderId: '70007', chatId: '70007',
    modelId: 'gpt-6-astra', modelProviderId: 'openai', inputProvenance: { kind: 'external_user' },
    memoryAudience: lease.memoryAudience,
  });
  const prompt = 'Could you walk me through our last two days of work?';
  let allowedCalls = 0, deniedCalls = 0;
  const cfg = structuredClone(ready);
  let guard;
  if (registered) {
    quota(12);
    initialize(registry);
  } else {
    const lib = await import(pathToFileURL(join(candidate, 'round6/runtime/first-officer-conductor.mjs')));
    cfg.plugins.entries[conductor] = conductorEntry;
    const hooks = new Map();
    const noop = () => {};
    let completions = 0;
    lib.default.register({
      config: cfg, logger: { warn: noop, info: noop, debug: noop, error: noop },
      runtime: { config: { current: () => cfg }, channel: { telegram: { sendTypingTelegram: noop } },
        llm: { complete() { completions++; throw Error('No model allowed'); } } },
      registerCommand: noop, registerInteractiveHandler: noop, registerService: noop, registerGatewayMethod: noop,
      on(name, handler, opts = {}) {
        hooks.set(name, [...hooks.get(name) ?? [], { handler, priority: opts.priority ?? 0 }]);
      },
    });
    async function intercepted(content, messageId) {
      const start = performance.now();
      let handled = false;
      for (const { handler } of hooks.get('before_dispatch').sort((a, b) => b.priority - a.priority)) {
        if ((await handler({ content, isGroup: false }, { ...ctx, conversationId: '70007', messageId }))?.handled) {
          handled = true;
          break;
        }
      }
      console.log('fixture', messageId, handled ? 'held or handled' : 'agent path', Math.round(performance.now() - start), 'ms');
      return handled;
    }
    const ask = 'What is our progress since yesterday?';
    quota(0);
    assert.equal(await intercepted(ask, '101'), true, 'exhausted quota');
    quota(12);
    cfg.plugins.entries[conductor].hooks = {};
    assert.equal(await intercepted(ask, '100'), true, 'no conversation grant must keep quick chat in control');
    assert.equal(completions, 1, 'only the synthetic quick completion was attempted');
    cfg.plugins.entries[conductor].hooks = { allowConversationAccess: true };
    assert.equal(await intercepted(ask, '102'), false, 'quick chat must yield to the agent');
    assert.equal(await intercepted(ask, '102'), true, 'duplicate must stay held');
    assert.equal(await intercepted('How much actually landed while I slept?', '103'), false);
    assert.equal(await intercepted('Which PRs since midnight?', '104'), false);
    assert.equal(await intercepted('Did any of that go live?', '105'), false);
    assert.equal(completions, 1);
    const modelHook = hooks.get('before_model_resolve').at(-1).handler;
    const receiptCtx = { ...ctx, runId: randomUUID() };
    const route = await modelHook({ prompt: ask }, receiptCtx);
    const phase = (id = '102') => JSON.parse(readFileSync(join(quotaHome, 'continuity-ledger.json'))).rows
      .find(row => row.messageId === id)?.phase;
    assert.equal(phase(), 'dispatch');
    const progress = { channel: 'telegram', kind: 'block', payload: { text: 'Synthetic progress' } };
    const sendHooks = hooks.get('reply_payload_sending');
    const interim = await Promise.all(sendHooks.map(({ handler }) => handler(progress, receiptCtx)));
    assert.ok(interim.some(result => result?.cancel), 'only the final is eligible for delivery');
    const reply = { channel: 'telegram', kind: 'final', payload: { text: 'Synthetic final' } };
    for (const hook of hooks.get('reply_payload_sending')) await hook.handler(reply, receiptCtx);
    assert.equal(phase(), 'dispatch', 'producing text is not delivery');
    // Project sent events through the installed Telegram mapper. This path
    // normally omits runId even when an inbound run was available.
    const { t: canonical, d: sent, l: sentContext } = await import(dist + '/message-hook-mappers-CW_TdsCT.mjs');
    async function observed(messageId, content, extra = {}, context = {}) {
      const item = canonical({ messageId, content, sessionKey, success: true, channelId: 'telegram',
        accountId: 'default', to: '70007', conversationId: '70007', ...extra });
      assert.equal(sent(item).runId, extra.runId);
      for (const hook of hooks.get('message_sent')) await hook.handler(sent(item), { ...sentContext(item), ...context });
    }
    async function another(id, text) {
      assert.equal(await intercepted(ask, id), false);
      const run = { ...ctx, runId: randomUUID() };
      await modelHook({ prompt: ask }, run);
      for (const hook of sendHooks) await hook.handler({ ...reply, payload: { text } }, run);
      assert.equal(phase(id), 'dispatch');
      return run.runId;
    }
    await observed('200', progress.payload.text);
    assert.equal(phase(), 'dispatch', 'successful unrelated text must never confirm a final');
    await observed('201', reply.payload.text);
    assert.equal(phase(), 'accepted');
    assert.equal(await intercepted(ask, '102'), true);

    await another('107', reply.payload.text);
    await observed('991', 'Different text from an unrelated send');
    await observed('992', progress.payload.text);
    assert.equal(phase('107'), 'dispatch', 'a different final hash cannot consume the queued turn');
    await observed('201', reply.payload.text);
    assert.equal(phase('107'), 'dispatch', 'an earlier receipt must not close a new question');
    await observed('202', reply.payload.text, { sessionKey: sessionKey + ':different' });
    await observed('203', reply.payload.text, { runId: 'different-run' });
    await observed('0', reply.payload.text);
    await observed('210', reply.payload.text, {}, { sessionId: 'replacement-session' });
    assert.equal(phase('107'), 'dispatch', 'conflicting identity or zero ID');
    await observed('204', reply.payload.text);
    assert.equal(phase('107'), 'accepted', 'valid receipt still finds its final');

    const same = 'Two indistinguishable finals';
    const first = await another('108', same);
    const second = await another('109', same);
    await observed('205', same);
    assert.deepEqual([phase('108'), phase('109')], ['dispatch', 'dispatch']);
    await observed('206', same, { runId: second });
    assert.deepEqual([phase('108'), phase('109')], ['dispatch', 'accepted']);
    await observed('207', same);
    assert.equal(phase('108'), 'dispatch', 'prior ambiguity persists without run evidence');
    await observed('208', same, { runId: first });
    assert.equal(phase('108'), 'accepted');
    assert.equal(completions, 1);
    assert.equal(route.modelOverride, 'gpt-6-astra');
    assert.equal(route.providerOverride, 'openai');
    assert.deepEqual(route.fallbacksOverride, []);
    // Register the staged prompt and guard in this synthetic process. Let OpenClaw
    // construct the actual tool-call context and enforce its decision.
    guard = hooks.get('before_tool_call').find(h => h.priority === 100).handler;
    const typedHooks = ['before_agent_run', 'before_prompt_build', 'before_tool_call'].flatMap(hookName =>
      hooks.get(hookName).map(({ handler, priority }) => ({
        hookName, pluginId: 'first-officer-conductor', priority,
        handler: handler === guard ? (event, turn) => {
          const decision = guard(event, turn);
          if (decision?.block) deniedCalls++;
          else allowedCalls++;
          return decision;
        } : handler,
      })));
    initialize({ ...registry, typedHooks });
    assert.equal(await intercepted(prompt, '106'), false, 'evidence question must reach the agent');
  }
  const promptHook = (event, context) => getRunner().runBeforePromptBuild({ ...event, messages: [] }, context);
  const denied = await promptHook({ prompt }, { ...ctx, runId: randomUUID(), senderId: '70008' });
  assert.deepEqual(denied.toolsAllow, []);
  const gate = () => getRunner().runBeforeAgentRun({ prompt, senderIsOwner: true }, ctx);
  quota(0);

  assert.equal((await gate())?.decision?.outcome, 'block');
  assert.deepEqual((await promptHook({ prompt }, ctx)).toolsAllow, []);
  quota(12);
  assert.equal(await gate(), undefined);
  const allowed = await promptHook({ prompt }, ctx);
  assert.deepEqual(allowed.toolsAllow, [tool]);
  assert.equal(await gate(), undefined);
  assert.deepEqual((await promptHook({ prompt }, ctx)).toolsAllow, [tool]);
  const opts = {
    ...context({ sessionId, sessionKey, agentAccountId: 'default', messageTo: 'telegram:70007',
      chatId: '70007', senderId: '70007', senderIsOwner: true, chatType: 'direct' }),
    runId: ctx.runId, trigger: ctx.trigger, agentId, sessionKey, runSessionKey: sessionKey, sessionId, config: ready, workspaceDir, cwd: workspaceDir,
    messageChannel: 'telegram', messageProvider: 'telegram', modelProvider: 'openai', modelId: 'gpt-6-astra',
    inputProvenance: ctx.inputProvenance, memoryAudience: lease.memoryAudience, assertInvocationCurrent() {},
    disableMessageTool: true, runtimeToolAllowlist: allowed.toolsAllow,
  };
  // The raw factory can still contain tools. Apply the embedded runner's
  // final runtime intersection before evaluating model visibility.
  const { t: applyAllow } = await import(dist + '/attempt-tool-construction-plan-DjhdqXN_.mjs');
  const { i: toolMeta } = await import(dist + '/tool-metadata-DuItvGP9.mjs');
  const inventory = async options => applyAllow(await create(options), options.runtimeToolAllowlist, { toolMeta });
  assert.deepEqual(await inventory({ ...opts, runtimeToolAllowlist: denied.toolsAllow }), []);
  const unauthorized = await create({ ...opts, senderIsOwner: false });
  assert.ok(!unauthorized.some(t => t.name === tool));
  const tools = await inventory(opts);
  assert.deepEqual(tools.map(t => t.name), [tool]);
  if (!registered) {
    // A separate approval turn can still propose only its exact command.
    // The synthetic grant is never executed and the host inventory stays read-only.
    const authority = join(home, '.local/state/openclaw-conductor');
    mkdirSync(join(authority, 'authority'), { recursive: true, mode: 0o700 });
    writeFileSync(join(authority, 'takeover.enabled'), 'ON');
    writeFileSync(join(authority, 'authority/lease.json'), JSON.stringify({ holder: 'first-officer', state: 'held', epoch: 1 }));
    const proposal = { ...ctx, runId: randomUUID() };
    const request = ['propose request-gn', 'a'.repeat(40), 'offline', 'b'.repeat(40)].join(' ');
    const plan = await promptHook({ prompt: request }, proposal);
    assert.deepEqual(plan.toolsAllow, ['exec']);
    assert.equal(guard({ toolName: tool, params: { period: '48h' } }, proposal).block, true);
    assert.equal(guard({ toolName: 'exec', params: { command: 'other' } }, proposal).block, true);
    const command = join(home, 'work/lanes/openclaw-backup2-20261118-1340/conductor-action') +
      ' --fence 1 ' + request.slice('propose '.length);
    const exact = { toolName: 'exec', params: { command } };
    assert.deepEqual(guard(exact, proposal).params, { command, ask: 'always', host: 'gateway' });
    assert.equal(guard(exact, proposal).block, true);
  }

  // Explicit synthetic selection. Never infer live model behavior from this test.
  const answer = await tools[0].execute('call1', { period: '48h' });
  assert.match(answer.content[0].text, /#77/);
  assert.match(answer.content[0].text, /partial/i);
  if (fixture) assert.match(answer.content[0].text, /#77 .*went live on bobserver/);
  else assert.match(answer.content[0].text, /Live status is unverified/);
  if (!registered) assert.equal(allowedCalls, 1);
  const duplicate = await tools[0].execute('call2', { period: '48h' })
    .then(r => r.content[0].text, e => e.message);
  assert.match(duplicate, /No current private evidence turn/);
  if (!registered) assert.equal(deniedCalls, 1);
  assert.equal(lookups, 1);
  if (!registered) {
    assert.equal(guard({ toolName: 'exec', params: {} }, ctx).block, true);
    const next = { ...ctx, runId: randomUUID() };
    const again = await promptHook({ prompt }, next);
    assert.deepEqual(again.toolsAllow, [tool]);
    const revoked = await inventory({ ...opts, runId: next.runId, runtimeToolAllowlist: again.toolsAllow });
    cfg.channels.telegram.allowFrom = ['70008'];
    const refused = await revoked[0].execute('call3', { period: '48h' })
      .then(r => r.content[0].text, e => e.message);
    assert.match(refused, /No current private evidence turn/);
    assert.equal(deniedCalls, 2);
    cfg.channels.telegram.allowFrom = ['70007'];
  }
  return async () => {
    assert.throws(() => ctx.assertMemoryAudienceCurrent());
    const stale = await promptHook({ prompt }, { ...ctx, runId: randomUUID() });
    assert.deepEqual(stale.toolsAllow, []);
    assert.equal(lookups, 1);
  };
}
