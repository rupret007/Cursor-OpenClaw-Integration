// Used only in an explicitly staged native evidence candidate. OpenClaw
// independently verifies the tool factory's audience and invocation.
import { hostname } from 'node:os';
import { quotaEvidencePath, readQuotaEvidence } from './continuity.mjs';

const tool = 'andrea_project_progress';
const blocked = Object.freeze({ block: true, blockReason: 'No current private evidence turn.' });
const present = value => typeof value === 'string' && value.trim() !== '' && value.length <= 512;
const matches = (value, id) => typeof value === 'string' &&
  [id, 'tg:' + id, 'telegram:' + id].includes(value);

const only = (list, value) => Array.isArray(list) && list.length === 1 && list[0] === value;
const model = 'openai/gpt-6-astra';
const pinned = route => route?.primary === model &&
  Array.isArray(route.fallbacks) && route.fallbacks.length === 0;

export function nativeEvidenceOwner(api, resolveOwner, host = hostname) {
  if (host().split('.')[0] !== 'bobserver' || process.env.FO_STANDBY_TELEGRAM === '1' ||
      process.env.FO_ANDREA_PRO_SOCKET !== undefined) return;
  const config = api.runtime?.config?.current?.();
  const entry = config?.plugins?.entries?.['andrea-evidence'];
  const conductor = config?.plugins?.entries?.['first-officer-conductor'];
  const defaults = config?.agents?.defaults;
  const main = config?.agents?.entries?.main;
  if (entry?.enabled !== true || entry.config?.enabled !== true ||
      config.plugins.slots?.memory !== 'knowledge' || !only(config.tools?.allow, tool) ||
      // A loaded external plugin can still lack the prompt and pre-run hooks.
      conductor?.enabled !== true || conductor.hooks?.allowConversationAccess !== true ||
      conductor.hooks.allowPromptInjection === false || conductor.llm?.allowModelOverride !== true ||
      !only(conductor.llm.allowedModels, model) || !only(conductor.llm.allowedCompletionModels, model) ||
      !pinned(defaults?.model) || !pinned(main?.model === undefined ? defaults.model : main.model) ||
      !only(defaults.modelPolicy?.allow, model) || main?.thinkingDefault !== 'low' ||
      !only(config.auth?.order?.openai, 'openai:jeff-pro')) return;
  const id = resolveOwner(config, 'default');
  if (typeof id === 'string' && /^[1-9][0-9]*$/.test(id)) return id;
}

export function evidencePolicy(api, resolveOwner, { host = hostname, now = () => performance.now(),
  quota = () => readQuotaEvidence(quotaEvidencePath()).ok } = {}) {
  const turns = new Map();
  const owner = () => nativeEvidenceOwner(api, resolveOwner, host);
  return {
    beforeRun(event, ctx) {
      const record = turns.get(ctx.runId);
      const eligible = ctx.agentId === 'main' && ctx.channel === 'telegram' &&
        ctx.trigger === 'user' && ctx.accountId === 'default';
      const id = eligible && owner();
      if (record && (record.id !== id || record.sessionKey !== ctx.sessionKey ||
          record.sessionId !== ctx.sessionId || !matches(ctx.senderId, id) ||
          event.senderIsOwner !== true || !matches(ctx.chatId, id))) {
        record.used = true;
        return { outcome: 'block', reason: 'Private evidence turn changed before inference.' };
      }
      if (record) record.assertCurrent();
      if (id && !quota()) return { outcome: 'block', reason: 'Subscription quota evidence unavailable or exhausted.' };
    },
    offer(ctx, allowedOwner) {
      const { runId, sessionId, sessionKey } = ctx;
      if (!present(runId)) return [];
      const at = now();
      for (const [key, record] of turns) if (at >= record.forget) turns.delete(key);
      const prior = turns.get(runId);
      const consumed = prior?.used;
      // Invalidate on mismatch. A matching prompt rebuild can keep its
      // original grant but cannot extend, replace or replenish it.
      if (prior) prior.used = true;
      try {
        if (!allowedOwner || consumed || (!prior && turns.size >= 64) || ctx.agentId !== 'main' || !present(sessionId) ||
            !present(sessionKey) || !sessionKey.startsWith('agent:main:') ||
            /:(?:group|channel|topic):/i.test(sessionKey) || ctx.trigger !== 'user' || ctx.channel !== 'telegram' ||
            ctx.accountId !== 'default' || ctx.inputProvenance?.kind !== 'external_user' ||
            ctx.inputProvenance.sourceRole || ctx.modelProviderId !== 'openai' || ctx.modelId !== 'gpt-6-astra' ||
            ctx.memoryAudience?.kind !== 'owner-private' || ctx.memoryAudience.agentId !== 'main') return [];
        const id = owner();
        if (!id || !matches(ctx.senderId, id) || !matches(ctx.chatId, id) || !quota()) return [];
        ctx.assertMemoryAudienceCurrent();
        if (prior) {
          if (at >= prior.until || prior.id !== id || prior.sessionId !== sessionId ||
              prior.sessionKey !== sessionKey) return [];
          prior.assertCurrent();
          prior.used = false;
          return [tool];
        }
        turns.set(runId, { id, sessionId, sessionKey, until: at + 60_000, forget: at + 180_000, used: false,
          assertCurrent: ctx.assertMemoryAudienceCurrent });
        return [tool];
      } catch {
        return [];
      }
    },
    check(event, ctx, hasApproval) {
      const record = turns.get(ctx.runId);
      const requester = ctx.requester;
      try {
        if (!record || hasApproval || record.used || now() >= record.until || ctx.agentId !== 'main' ||
            ctx.abortSignal?.aborted || ctx.trigger !== 'user' || ctx.sessionKey !== record.sessionKey ||
            ctx.sessionId !== record.sessionId || event.runId !== ctx.runId ||
            !present(ctx.toolCallId) || ctx.toolCallId !== event.toolCallId ||
            event.toolName !== tool || ctx.toolName !== tool || event.toolKind || ctx.toolKind ||
            requester?.channel !== 'telegram' || requester.accountId !== 'default' ||
            requester.senderIsOwner !== true || !matches(requester.senderId, record.id) ||
            owner() !== record.id || !quota() || !event.params || Object.keys(event.params).length !== 1 ||
            !Object.hasOwn(event.params, 'period') ||
            !['overnight', 'today', '48h'].includes(event.params.period)) return blocked;
        record.assertCurrent();
        record.used = true;
        return { params: { period: event.params.period } };
      } catch {
        return blocked;
      }
    },
    end(runId) { turns.delete(runId); },
  };
}

// Match only within this registration, the private session and the original
// incoming message. Missing, failed or ambiguous receipts remain pending.
const pending = new WeakMap();
export function trackDeferred(api, ctx, id, owner, ledger) {
  const entries = pending.get(api) ?? new Map();
  pending.set(api, entries);
  const session = ctx.sessionKey;
  entries.set(id, (event, current) => {
    if (event.success !== true || event.sessionKey !== session || !present(event.messageId) ||
        current.accountId !== 'default' || current.channelId !== 'telegram' ||
        !matches(String(event.to), owner)) return;
    try { ledger.accept(id); }
    catch { api.logger.warn('Deferred Telegram delivery checkpoint unavailable. Do not resend.'); }
  });
  setTimeout(() => entries.delete(id), 120_000).unref();
}

export function takeDeferred(api, ctx) {
  const entries = pending.get(api);
  const id = String(ctx.messageId);
  const confirm = entries?.get(id);
  entries?.delete(id);
  return confirm;
}
