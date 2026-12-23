// Operator-only read check. No gateway registration, sends or model calls.
import assert from 'node:assert/strict';
import { readHostRelease } from '../../first-officer/segment1/host-release.mjs';
import { readIntegrationProgress } from '../../first-officer/segment1/tools.mjs';
import { registerSegmentOne } from '../../first-officer/segment1/register.mjs';
import { createEvidenceTool } from '../../first-officer/andrea-evidence/evidence.mjs';

async function main() {
  const signal = AbortSignal.timeout(25000);
  const data = await readIntegrationProgress(signal);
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
    nativeEvidence: true, statusTopic: () => undefined, parseRequest: () => undefined,
    controlIntent: () => false, routeFor: () => ({ model, reason: 'short-chat', fallbacks: [] }),
    redacted: () => '', incomingOwner: (_, event, ctx) => !event.isGroup && ctx.senderId === owner,
    telegramOwner: () => owner, continuityFile: null, readProjectProgress: read,
  });
  const ask = async (content, senderId = owner, conversationId = 'fixture') =>
    (await dispatch({ content, isGroup: false }, { channelId: 'telegram', conversationId,
      senderId, messageId: String(++n) }))?.text;
  const ctx = {
    agentId: 'main', messageChannel: 'telegram', agentAccountId: 'default',
    senderIsOwner: true, requesterSenderId: owner, nativeChannelId: owner,
    deliveryContext: { channel: 'telegram', accountId: 'default', to: owner },
    memoryAudience: { kind: 'owner-private', agentId: 'main' },
    inputProvenance: { kind: 'external_user' }, activeModel: { provider: 'openai', modelId: 'gpt-6-astra' },
    assertInvocationCurrent() {}, assertMemoryAudienceCurrent() {},
  };
  const snap = await readHostRelease(signal);
  assert.ok(snap);
  const age = Date.now() - snap.health.at;
  const expectLive = age >= 0 && age < 50000;
  assert.ok(expectLive || age > 60000);
  const tool = createEvidenceTool(api, ctx, { read });
  const native = (await tool.execute('offline', { period: 'today' }, signal)).content[0].text;
  assert.equal(await ask('Project progress since midnight?', '8'), undefined);
  const today = await ask('Project progress since midnight?');
  const live = await ask('What went live?');
  assert.match(await ask('What went live?', owner, 'other'), /window/);
  assert.match(await ask("What's still stuck?"), /blockers/);
  const overnight = await ask('Good just wanted to see if you can see real progress in all our project work overnight.');
  const follow = await ask('What went live?');
  for (const answer of [native, today, live, overnight, follow]) {
    if (expectLive) assert.match(answer, /#136 \(407b5211\) went live on bobserver.*healthy at/);
    else assert.match(answer, /unverified|can’t verify|can't verify/);
  }
  assert.equal(reads, 5);
  console.log('PASS Dec 23 operator replay', expectLive ? 'matched #136' : 'stale withheld',
    'owner, other chat, denial, blockers, today and overnight. Health age ms', age);
}
main().catch(error => {
  console.error('Host replay inconclusive', error.name, error.code, error.stack?.match(/host-release-check.mjs:(\d+)/)?.[1]);
  process.exitCode = 1;
});
