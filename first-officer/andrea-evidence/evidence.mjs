import { readHostRelease } from '../segment1/host-release.mjs';
import { hostname } from 'node:os';
import { bounded } from '../segment1/dispatch.mjs';
import { createProgressReport } from '../segment1/project-brief.mjs';
import { readIntegrationProgress } from '../segment1/tools.mjs';

function configuredOwner(cfg) {
  const telegram = cfg?.channels?.telegram;
  const allowed = telegram?.allowFrom;
  const approvers = telegram?.execApprovals?.approvers;
  if (telegram?.dmPolicy !== 'allowlist' || !Array.isArray(allowed) || allowed.length !== 1 ||
      !Array.isArray(approvers) || approvers.length !== 1) return;
  const normalize = value => typeof value === 'string' || Number.isSafeInteger(value)
    ? String(value).replace(/^(?:telegram|tg):/, '') : undefined;
  const id = normalize(allowed[0]);
  if (id === normalize(approvers[0])) return id;
}

const name = 'andrea_project_progress';
const periods = ['overnight', 'today', '48h'];
export const definition = {
  name, label: 'Andrea project evidence',
  description: 'Read verified Integration main merge counts and PR references for a project update. ' +
    'Use conversational context to choose the requested local window. Overnight is 6 PM to 6 AM. ' +
    'Ask if unclear. Preserve partial coverage and uncertainty. Never infer deployment or completion from a merge.',
  parameters: {
    type: 'object', additionalProperties: false, required: ['period'],
    properties: { period: { type: 'string', enum: [...periods] } },
  },
  optional: true, workspaceAccess: false,
};
export function createEvidenceTool(api, ctx, { host = hostname, read = readIntegrationProgress, readRelease } = {}) {
  const enabled = () => api.pluginConfig?.enabled === true && host().split('.')[0] === 'bobserver' &&
    process.env.FO_STANDBY_TELEGRAM !== '1' && typeof api.runtime?.config?.current === 'function';
  if (!enabled()) return null;
  const current = () => api.runtime.config.current();
  const owner = () => {
    const cfg = current();
    const entry = cfg?.plugins?.entries?.['andrea-evidence'];
    if (entry?.enabled === true && entry.config?.enabled === true) return configuredOwner(cfg);
  };
  const timezone = () => current()?.agents?.defaults?.userTimezone;

  // OpenClaw chooses the window from the conversation. Authority and repository
  // are never model arguments. Each call is independent of the fast-path cache.
  const matches = (value, id) => typeof value === 'string' &&
    [id, 'telegram:' + id, 'tg:' + id].includes(value);
  function allowed(ctx, id) {
    const route = ctx?.deliveryContext;
    return typeof id === 'string' && /^[1-9][0-9]*$/.test(id) &&
      ctx?.agentId === 'main' && ctx.senderIsOwner === true && !ctx.oneShotCliRun &&
      !ctx.memoryFlush && ctx.inputProvenance?.kind === 'external_user' && !ctx.inputProvenance.sourceRole &&
      ctx.messageChannel === 'telegram' && ctx.agentAccountId === 'default' &&
      route?.channel === 'telegram' && route.accountId === 'default' && route.threadId == null &&
      matches(ctx.requesterSenderId, id) && matches(ctx.nativeChannelId, id) && matches(route.to, id) &&
      ctx.memoryAudience?.kind === 'owner-private' && ctx.memoryAudience.agentId === ctx.agentId &&
      ctx.activeModel?.provider === 'openai' && ctx.activeModel.modelId === 'gpt-6-astra' &&
      typeof ctx.assertInvocationCurrent === 'function' && typeof ctx.assertMemoryAudienceCurrent === 'function';
  }
  const releaseEnabled = () => api.pluginConfig?.verifiedReleases === true &&
    current()?.plugins?.entries?.['andrea-evidence']?.config?.verifiedReleases === true;
  if (!readRelease && releaseEnabled()) {
    readRelease = async signal => {
      if (!releaseEnabled()) return;
      const snapshot = await readHostRelease(signal);
      if (!snapshot) return;
      return { ...snapshot, isCurrent: () => releaseEnabled() && snapshot.isCurrent() };
    };
  }
  const id = owner();
  if (!allowed(ctx, id)) return null;
  return {
    name, label: definition.label, description: definition.description, parameters: definition.parameters,
    async execute(_callId, args, signal) {
      const unavailable = () => new Error('Project evidence unavailable');
      if (!args || typeof args !== 'object' || Array.isArray(args) ||
            Object.keys(args).length !== 1 || !Object.hasOwn(args, 'period') ||
            !periods.includes(args.period)) {
        throw new Error('Project evidence unavailable. Supply only period, one of overnight, today or 48h.');
      }
      try {
        const period = args.period;
        const zone = timezone();
        function check() {
          signal?.throwIfAborted();
          if (!enabled() || owner() !== id || timezone() !== zone || !allowed(ctx, id)) throw unavailable();
          ctx.assertInvocationCurrent();
          ctx.assertMemoryAudienceCurrent();
        }
        check();
        let stillCurrent;
        const text = await bounded(18_000, deadline => {
          check();
          const release = readRelease && (async readSignal => {
            check();
            const snapshot = await readRelease(readSignal);
            check();
            if (typeof snapshot?.isCurrent !== 'function') return;
            return { ...snapshot, isCurrent() {
              if (snapshot.isCurrent() !== true) return false;
              const at = snapshot.health.at;
              stillCurrent = () => {
                const now = Date.now();
                return now >= at && now - at <= 60_000 && snapshot.isCurrent() === true;
              };
              return true;
            } };
          });
          return createProgressReport({ read, timezone: () => zone, readRelease: release }).run(
            { period }, { owner: id, ctx: {}, signal: signal ? AbortSignal.any([signal, deadline]) : deadline });
        });
        check();
        if (stillCurrent && !stillCurrent()) throw unavailable();
        return { content: [{ type: 'text', text }], details: {} };
      } catch {
        throw unavailable();
      }
    },
  };
}
