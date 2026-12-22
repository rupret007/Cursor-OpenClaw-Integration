// Disconnected integration replay pinned to the staged SDK. No gateway or model.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const [sdk, python] = process.argv.slice(2);
assert.ok(isAbsolute(sdk) && isAbsolute(python));
assert.equal(JSON.parse(readFileSync(join(sdk, 'package.json'))).version, '2026.11.5');
const home = mkdtempSync(join(tmpdir(), 'calendar-sdk-'));
const plugin = join(home, 'plugin'), workspaceDir = join(home, 'workspace');
for (const path of [plugin, workspaceDir]) mkdirSync(path, { mode: 0o700 });
const cfg = join(home, 'openclaw.json');
for (const key of Object.keys(process.env)) delete process.env[key];
Object.assign(process.env, { HOME: home, OPENCLAW_HOME: home, OPENCLAW_STATE_DIR: home,
  OPENCLAW_CONFIG_PATH: cfg, TMPDIR: home, PATH: '/usr/bin:/bin', TZ: 'UTC',
  OPENCLAW_NO_RESPAWN: '1', OPENAI_API_ENABLED: '0', ANDREA_SYNC_BACKGROUND_ENABLED: '0' });
process.chdir(home);
globalThis.fetch = () => { throw Error('Unexpected network request'); };

const name = 'andrea_calendar_window', id = 'fixture-calendar';
const sessionKey = 'agent:main:telegram:direct:70007', sessionId = randomUUID(), agentId = 'main';
const [complete, incomplete, morning] = [randomUUID(), randomUUID(), randomUUID()];
const grants = [
  { runId: complete, day: 'tomorrow', period: 'afternoon' },
  { runId: incomplete, period: 'morning' },
  { runId: morning, day: 'today', period: 'morning' },
].map(row => ({ ...row, privateDirect: true, owner: '70007', account: 'default', sessionKey, sessionId }));
const fixture = fileURLToPath(new URL('./calendar_reader_fixture.py', import.meta.url));
const write = (path, data) => writeFileSync(path, typeof data === 'string' ? data : JSON.stringify(data),
  { flag: 'wx', mode: 0o600 });
copyFileSync(new URL('../../first-officer/andrea-calendar.mjs', import.meta.url), join(plugin, 'tool.mjs'));
write(join(plugin, 'package.json'), { name: id, private: true, version: '0.0.1',
  type: 'module', openclaw: { extensions: ['./index.mjs'] } });
const configSchema = { type: 'object', additionalProperties: false, properties: {} };
write(join(plugin, 'openclaw.plugin.json'), { id, name: id, version: '0.0.1', configSchema,
  activation: { onStartup: true }, contracts: { tools: [name] }, toolMetadata: { [name]: { optional: true } } });
// Only this private temporary package gets a reader and synthetic grants.
write(join(plugin, 'index.mjs'), `
import { defineToolPlugin } from 'openclaw/plugin-sdk/tool-plugin';
import { execFileSync } from 'node:child_process';
import { definition, createCalendarTool } from './tool.mjs';
const grants = ${JSON.stringify(grants)}.map(Object.freeze);
export default defineToolPlugin({
  id: 'fixture-calendar', name: 'fixture-calendar', description: 'Synthetic calendar',
  configSchema: ${JSON.stringify(configSchema)},
  tools: tool => [tool({ ...definition, factory: ({toolContext: ctx}) => createCalendarTool(ctx, {
    enabled: true,
    current: () => grants.find(g => g.runId === ctx.runId),
    read: g => execFileSync(${JSON.stringify(python)}, ['-IB', ${JSON.stringify(fixture)}, g.day+' '+g.period],
      {encoding:'utf8',timeout:5000,env:{TZ:'UTC',TMPDIR:${JSON.stringify(home)}}}),
  }) })],
});`);
const ids = ['knowledge', id];
write(cfg, {
  logging: { file: join(home, 'offline.log') }, tools: { allow: [name] },
  channels: { telegram: { enabled: false, dmPolicy: 'allowlist', allowFrom: ['70007'] } },
  agents: { defaults: { workspace: workspaceDir, model: { primary: 'openai/gpt-6-astra', fallbacks: [] } } },
  plugins: { allow: ids, slots: { memory: 'knowledge' }, load: { paths: [plugin] },
    entries: { knowledge: {enabled:true}, [id]: {enabled:true} } },
});
const dist = join(sdk, 'dist');
const snap = await import(dist + '/plugin-sdk/runtime-config-snapshot.js');
const config = await snap.captureRuntimeConfigAsyncReader()();
const store = await import(dist + '/plugin-sdk/session-store-runtime.js');
const storePath = store.resolveStorePath(undefined, { agentId });
assert.ok(storePath.startsWith(home + '/'));
const session = { sessionKey, agentId, storePath };
await store.upsertSessionEntry({ ...session, entry: { sessionId, updatedAt: Date.now(), chatType: 'direct', channel: 'telegram' } });
const entry = await store.getSessionEntryAsync(session);
const { a: load } = await import(dist + '/loader-runtime-load-skSHLd6T.mjs');
const registry = await load({ config, workspaceDir, onlyPluginIds: ids });
for (const key of ids) assert.equal(registry.plugins.find(p => p.id === key)?.status, 'loaded', key);
const { t: resolveAudience } = await import(dist + '/attempt-memory-audience-BDhEcMq1.mjs');
const lease = await resolveAudience({ ...session, sessionId, run: { config, senderIsOwner: true },
  admission: { storePath, entry } });
const { t: context } = await import(dist + '/attempt-tool-run-context-BsMGyVOn.mjs');
const { createOpenClawCodingToolsInternalAsync: create } = await import(dist + '/agent-tools.async-D--ffa56.mjs');
const { t: applyAllow } = await import(dist + '/attempt-tool-construction-plan-DjhdqXN_.mjs');
const { i: toolMeta } = await import(dist + '/tool-metadata-DuItvGP9.mjs');
async function inventory(runId, changes = {}) {
  const opts = {
    ...context({ sessionId, sessionKey, agentAccountId: 'default', messageTo: 'telegram:70007',
      chatId: '70007', senderId: '70007', senderIsOwner: true, chatType: 'direct' }),
    runId, trigger: 'user', agentId, sessionKey, runSessionKey: sessionKey, sessionId, config,
    workspaceDir, cwd: workspaceDir, messageChannel: 'telegram', messageProvider: 'telegram',
    modelProvider: 'openai', modelId: 'gpt-6-astra', inputProvenance: { kind: 'external_user' },
    memoryAudience: lease.memoryAudience, assertInvocationCurrent() {},
    disableMessageTool: true, runtimeToolAllowlist: [name], ...changes,
  };
  return applyAllow(await create(opts), opts.runtimeToolAllowlist, { toolMeta });
}
async function ask(run, args) {
  const tools = await inventory(run);
  assert.deepEqual(tools.map(t => t.name), [name]);
  return (await tools[0].execute('fixture', args)).content[0].text;
}
try {
  assert.equal(lease.memoryAudience?.kind, 'owner-private');
  assert.deepEqual(await inventory(randomUUID()), []);
  for (const override of [{senderIsOwner:false}, {memoryAudience:undefined},
    {runtimeToolAllowlist:[]}, {runtimeToolAllowlist:['andrea_project_progress']}]) {
    assert.deepEqual(await inventory(complete, override), []);
  }
  const text = await ask(complete, { day:'tomorrow', period:'afternoon' });
  assert.match(text, /2026-03-08/);
  assert.match(text, /Overlap/);
  assert.match(text, /1:00 PM: Known reminder/);
  assert.doesNotMatch(text, /Foreign|Boundary|9:00 AM/);
  assert.match(await ask(incomplete, { period:'morning' }), /day and time/);
  const partial = await ask(morning, { day:'today', period:'morning' });
  assert.match(partial, /coverage is unknown/);
  assert.match(partial, /9:00 AM: Known reminder/);
  assert.doesNotMatch(partial, /free|open|nothing scheduled|1:00 PM/i);
  console.log('PASS isolated SDK factory, five exclusions, C01, clarification, explicit C02 and coverage');
} finally {
  lease.release();
}
