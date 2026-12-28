// Run in a dedicated Node 24 process. Compiled SDK imports pin this replay to
// OpenClaw 2026.11.5, like calendar-sdk.mjs. No gateway, message transport or LLM.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { classifyRequest } from '../../first-officer/segment1/dispatch.mjs';
import {
  ensureIsolatedVault, inspectVault, loadPhase2Profile, recallBehindQuota,
} from '../../first-officer/memory_phase2.mjs';

const sdk = process.argv[2];
assert.ok(sdk && isAbsolute(sdk), 'Pass the absolute OpenClaw package root');
const profile = loadPhase2Profile();
assert.equal(JSON.parse(readFileSync(join(sdk, 'package.json'))).version, profile.baseline);
const dist = join(sdk, 'dist');
const agentId = profile.owner.agentId;
const owner = { owner: '70007', account: 'default', agent: agentId, scope: profile.owner.scope };
const activeConfig = profile.plugins.entries['active-memory'].config;
const cwd = process.cwd();
const root = mkdtempSync(join(tmpdir(), 'fo-recall-sdk-'));
const home = join(root, 'home'), workspaceDir = join(root, 'workspace');
const cfg = join(root, 'openclaw.json');

// Isolate the SDK before importing it. Never inherit a workspace, vault or credentials.
process.umask(0o077);
try {
  for (const dir of [home, workspaceDir]) mkdirSync(dir);
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, {
    HOME: home, OPENCLAW_HOME: home, OPENCLAW_STATE_DIR: join(root, 'state'),
    OPENCLAW_CONFIG_PATH: cfg, TMPDIR: root, PATH: '/usr/bin:/bin', TZ: 'UTC',
    NODE_TEST_CONTEXT: 'child-v8', FO_MEMORY_TEST_ROOT: root, OPENAI_API_ENABLED: '0',
  });
  process.chdir(root);
  globalThis.fetch = () => { throw Error('Unexpected network request'); };
  await replay(ensureIsolatedVault());
} finally {
  process.chdir(cwd);
  rmSync(root, { recursive: true, force: true });
}

async function replay(vault) {
  const entries = profile.plugins.entries;
  entries['memory-wiki'].config.vault.path = vault;
  writeFileSync(cfg, JSON.stringify({
    logging: { file: join(root, 'offline.log') }, tools: profile.tools,
    agents: { defaults: { workspace: workspaceDir }, entries: { [agentId]: {} } },
    memory: { search: { rememberAcrossConversations: false } },
    plugins: { allow: Object.keys(entries), entries },
  }));
  const snap = await import(dist + '/plugin-sdk/runtime-config-snapshot.js');
  const config = await snap.captureRuntimeConfigAsyncReader()();
  const { a: load } = await import(dist + '/loader-runtime-load-skSHLd6T.mjs');
  const { s: closeDatabases } = await import(dist + '/openclaw-agent-db-lifecycle-Cvcj2Cl-.mjs');
  const registry = await load({ config, workspaceDir, onlyPluginIds: ['memory-wiki'] });
  assert.equal(registry.plugins.find(p => p.id === 'memory-wiki')?.status, 'loaded');
  const wiki = registry.services.find(s => s.pluginId === 'memory-wiki').service;
  await wiki.start({ config });
  try {
    // Fixture for an approved save. Invoke the bundled local import handler in process.
    const fact = 'a violet lantern ' + randomUUID().slice(0, 8);
    const statement = 'Remember that my rehearsal marker is ' + fact;
    const request = classifyRequest(statement, {});
    assert.equal(request.kind, 'remember');
    const inputPath = join(workspaceDir, 'fixture.md');
    writeFileSync(inputPath, request.args);
    let saved;
    await registry.gatewayHandlers['wiki.ingest']({
      context: {}, params: { agentId, inputPath },
      respond(ok, value, error) { assert.ok(ok, error?.message); saved = value; },
    });
    assert.equal(saved.created, true);
    const record = { ...owner };
    rmSync(inputPath);
    console.log('Turn 1 (owner):', statement, '→ saved', saved.pagePath);

    // No turn-one text, chat history or expected answer goes to the replay model.
    const recall = await createRecall(config);
    const page = join(vault, agentId, saved.pagePath);
    const prompt = 'What did I say earlier about my rehearsal marker?';
    const quota = { version: 1, profile: 'openai:jeff-pro', model: activeConfig.model, remaining: 1,
      observed: Date.now(), exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [] };
    let admitted = 0;
    async function ask(actor) {
      try {
        return await recallBehindQuota(async () => {
          admitted++;
          // The SDK can initialize a missing wiki or use a cached answer. Check first.
          inspectVault(vault);
          inspectVault(page);
          return recall(prompt);
        }, { model: quota.model, profile: quota.profile, tool: 'memory_search', actor, record, path: page }, quota);
      } catch (error) {
        if (['route-rejected', 'memory-phase2-rejected'].includes(error.code)) return error.message;
        throw error;
      }
    }

    const answer = await ask(owner);
    assert.equal(answer, fact);
    console.log('Turn 2 (owner):', prompt, '→', answer);
    const denied = await ask({ ...owner, account: 'second' });
    assert.match(denied, /another account/);
    assert.ok(!denied.includes(fact));
    assert.equal(admitted, 1, 'second account must be refused before vault access or cached recall');
    console.log('Second account:', prompt, '→', denied);
    rmSync(vault, { recursive: true });
    const missing = await ask(owner);
    assert.equal(missing, 'The memory vault path is missing.');
    assert.equal(existsSync(vault), false);
    console.log('Owner after vault removal:', missing);
  } finally {
    await wiki.stop();
    await closeDatabases(root);
  }
}

async function createRecall(config) {
  const session = await import(dist + '/plugin-sdk/session-store-runtime.js');
  const sessionKey = `agent:${agentId}:telegram:direct:${owner.owner}`;
  const sessionId = randomUUID();
  const storePath = session.resolveStorePath(undefined, { agentId });
  assert.ok(storePath.startsWith(root + '/'));
  const address = { sessionKey, agentId, storePath };
  await session.upsertSessionEntry({ ...address,
    entry: { sessionId, updatedAt: Date.now(), chatType: 'direct', channel: 'telegram' } });
  assert.equal((await session.getSessionEntryAsync(address)).sessionId, sessionId);

  const { default: active } = await import(dist + '/extensions/active-memory/index.js');
  const { createMemorySearchTool, createMemoryGetTool } = await import(dist + '/tools-BfRzQikH.mjs');

  // Stand in for model decisions only. Search the wiki using the hook's query,
  // then read the returned path with the real memory tools. No private corpus.
  async function runEmbeddedAgent(run) {
    assert.deepEqual(run.toolsAllow, activeConfig.toolsAllow);
    const question = run.prompt.match(/Bounded memory search query:\n([^\n]+)/)[1];
    const query = question.match(/about my (.+)\?$/i)[1].replaceAll(' ', '-');
    const opts = { config, agentId, agentSessionKey: run.sessionKey };
    const search = createMemorySearchTool(opts);
    const result = await search.execute('search', { query, corpus: 'wiki' });
    run.onAgentToolResult({ toolName: search.name, result });
    const [hit] = result.details.results;
    assert.equal(hit?.corpus, 'wiki');
    const get = createMemoryGetTool(opts);
    const note = await get.execute('get', { path: hit.path, corpus: 'wiki' });
    run.onAgentToolResult({ toolName: get.name, result: note });
    assert.equal(note.details.status, 'ok');
    const text = note.details.text.split('\n').find(line => line.startsWith(query + ': '));
    assert.ok(text, 'wiki page must contain the requested topic');
    return { payloads: [{ text }], meta: {} };
  }

  let beforePrompt;
  active.register({
    id: active.id, config, pluginConfig: activeConfig, logger: console,
    registerCommand() {},
    on(name, fn) { if (name === 'before_prompt_build') beforePrompt = fn; },
    runtime: {
      config: { current: () => config }, state: { openKeyedStore: () => ({ lookup() {} }) },
      agent: { session, resolveCliBackendDispatchEligibilityAsync: async () => undefined, runEmbeddedAgent },
    },
  });
  return async prompt => {
    const output = await beforePrompt({ prompt, messages: [] }, {
      agentId, sessionKey, sessionId, runId: randomUUID(), trigger: 'user', channelId: 'telegram',
      memoryAudience: { kind: 'owner-private', agentId },
      toolAuthority: { assertActive() {}, allows: name => activeConfig.toolsAllow.includes(name) },
    });
    // The final answer can only come from context injected by active-memory.
    assert.match(output?.prependContext ?? '', /<active_memory_plugin>/);
    return output.prependContext.match(/^rehearsal-marker: (.+)$/m)?.[1];
  };
}
