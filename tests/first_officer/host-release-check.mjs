// Operator-only read check. No gateway registration, sends or model calls.
import assert from 'node:assert/strict';
import { readHostRelease } from '../../first-officer/segment1/host-release.mjs';
import { readIntegrationProgress } from '../../first-officer/segment1/tools.mjs';
import { createEvidenceTool } from '../../first-officer/andrea-evidence/evidence.mjs';

async function main() {
  const signal = AbortSignal.timeout(25000);
  const snap = await readHostRelease(signal);
  assert.ok(snap);
  const { bundle, commit } = snap.deployment;
  assert.match(bundle, /^[a-f0-9]{64}$/);
  const runtime = '/opt/openclaw-fo/first-officer-' + bundle + '/round6/runtime/';
  assert.ok((await import(runtime + 'segment1/host-release.mjs')).installedDirectRoute());
  const { registerSegmentOne } = await import(runtime + 'segment1/register.mjs');
  const { incomingOwner, telegramOwner } = await import(runtime + 'owner.mjs');
  const data = await readIntegrationProgress(signal);
  const matched = data.data.repository.pullRequests.nodes.filter(row => row.mergeCommit?.oid === commit);
  assert.equal(matched.length, 1);
  const model = 'openai/gpt-6-astra', owner = '7';
  const config = { enabled: true, verifiedReleases: true };
  const cfg = {
    auth: { order: { openai: ['openai:jeff-pro'] } }, tools: { allow: ['andrea_project_progress'] },
    agents: { defaults: { userTimezone: 'America/Chicago', model: { primary: model, fallbacks: [] },
      modelPolicy: { allow: [model] } }, entries: { main: { thinkingDefault: 'low' } } },
    plugins: { slots: { memory: 'knowledge' }, entries: {
      'andrea-evidence': { enabled: true, config },
      'first-officer-conductor': { enabled: true, hooks: { allowConversationAccess: true },
        llm: { allowModelOverride: true, allowedModels: [model], allowedCompletionModels: [model] } },
    } },
    channels: { telegram: { dmPolicy: 'allowlist', allowFrom: [owner], execApprovals: { approvers: [owner] } } },
  };
  let dispatch, n = 0, reads = 0;
  const api = {
    config: cfg, pluginConfig: config,
    on(hook, callback) { if (hook === 'before_dispatch') dispatch = callback; },
    logger: { warn() {} },
    runtime: { config: { current: () => cfg }, channel: { telegram: { sendTypingTelegram() {} } } },
  };
  const read = async () => { reads++; return data; };
  registerSegmentOne(api, new Map(), {
    statusTopic: () => undefined, parseRequest: () => undefined,
    controlIntent: () => false, routeFor: () => ({ model, reason: 'short-chat', fallbacks: [] }),
    redacted: () => '', incomingOwner, telegramOwner, continuityFile: null, readProjectProgress: read,
  });
  const ask = async (content, extra = {}, isGroup = false) =>
    (await dispatch({ content, isGroup }, { channelId: 'telegram', conversationId: owner,
      sessionKey: 'agent:main:telegram:direct:7', senderId: owner, messageId: String(++n), ...extra }))?.text;
  const ctx = {
    agentId: 'main', messageChannel: 'telegram', agentAccountId: 'default',
    senderIsOwner: true, requesterSenderId: owner, nativeChannelId: owner,
    deliveryContext: { channel: 'telegram', accountId: 'default', to: owner },
    memoryAudience: { kind: 'owner-private', agentId: 'main' },
    inputProvenance: { kind: 'external_user' }, activeModel: { provider: 'openai', modelId: 'gpt-6-astra' },
    assertInvocationCurrent() {}, assertMemoryAudienceCurrent() {},
  };
  const age = Date.now() - snap.health.at;
  const expectLive = age >= 0 && age < 45000;
  assert.ok(expectLive || age > 60000);
  const tool = createEvidenceTool(api, ctx, { read });
  const native = (await tool.execute('offline', { period: '48h' }, signal)).content[0].text;
  const query = 'What changed in the last 48 hours?';
  for (const other of [{ senderId: '8' }, { conversationId: '8' }, { threadId: '1' }, { accountId: 'other' }]) {
    assert.equal(await ask(query, other), undefined);
  }
  assert.equal(await ask(query, {}, true), undefined);
  assert.equal(reads, 1);
  const first = await ask(query);
  const live = await ask('What went live?');
  assert.match(await ask('What went live?', { sessionKey: 'agent:main:telegram:direct:other' }), /window/);
  assert.match(await ask("What's still stuck?"), /blockers/);
  for (const answer of [native, first, live]) {
    if (expectLive) {
      assert.ok(answer.includes('#' + matched[0].number + ' (' + commit.slice(0, 8) + ') went live on bobserver'));
      assert.match(answer, /healthy at/);
    } else assert.match(answer, /unverified|can’t verify|can't verify/);
  }
  assert.ok(await snap.confirm() || (await readHostRelease(signal))?.deployment.activation === snap.deployment.activation);
  assert.equal(reads, 3);
  console.log('PASS isolated installed replay', expectLive ? 'matched #' + matched[0].number : 'stale withheld',
    'owner, other session, five denials, blockers and last 48 hours. Health age ms', age);
}
main().catch(error => {
  console.error('Host replay inconclusive', error.name, error.code, error.stack?.match(/host-release-check.mjs:(\d+)/)?.[1]);
  process.exitCode = 1;
});
