import { chmodSync, lstatSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir, tmpdir, userInfo } from 'node:os';
import { dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { callModelBehindQuota } from './mcp_phase1.mjs';
import { routeRejection } from './segment1/continuity.mjs';

// Phase 3 checks the bundled policy profile. It does not open a gateway or send.
const profilePath = join(dirname(fileURLToPath(import.meta.url)), 'policy', 'phase3-policy.profile.json');
const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const declaredPolicy = '~/.local/state/openclaw-firstofficer/phase3-policy.jsonc';
const isolatedName = 'fo-phase3-policy-isolated';
const agent = 'andrea';
const bridgeSource = 'first-officer/text_approvals.py';
const bridgeTransport = 'first-officer/text_bridge.py';
const stages = Object.freeze(['draft', 'approve', 'send']);
const pluginName = 'policy';
const hookNames = Object.freeze(['allowConversationAccess', 'allowPromptInjection']);
const model = 'openai/gpt-6-astra';
const deniedTools = Object.freeze([
  '*__create_*', '*__delete_*', '*__fetch', '*__git_*', '*__merge_*', '*__push_*', '*__send',
  '*__update_*', '*__write*', 'apply_patch', 'browser', 'canvas', 'computer', 'conversations_send',
  'deploy', 'edit', 'exec', 'gateway', 'grok', 'imessage-send', 'merge', 'message', 'nodes',
  'paid-fallback', 'process', 'read', 'resend', 'send', 'sessions_send', 'write',
]);
const subagentDeny = Object.freeze([
  'apply_patch', 'browser', 'canvas', 'computer', 'conversations_send', 'cron', 'deploy', 'edit',
  'exec', 'gateway', 'grok', 'imessage-send', 'merge', 'message', 'nodes', 'paid-fallback',
  'process', 'resend', 'send', 'sessions_send', 'sessions_spawn', 'write',
]);
const policyDeny = Object.freeze([
  'deploy', 'grok', 'imessage-send', 'merge', 'paid-fallback', 'resend', 'send', 'write',
]);
const providerAllow = Object.freeze(['minimax', 'openai']);
const providerCatalog = Object.freeze(['litellm']);
const providerDeny = Object.freeze(['copilot', 'deepseek', 'grok', 'openrouter', 'xai']);
const hostAllow = Object.freeze(['gateway', 'sandbox']);
const bindAllow = Object.freeze(['loopback', 'tailnet']);
const profileAllow = Object.freeze(['coding', 'minimal']);
const securityAllow = Object.freeze(['allowlist', 'deny']);
const blockedTokens = new Set([
  'add', 'apply', 'browser', 'canvas', 'checkout', 'commit', 'computer', 'create', 'cron', 'delete',
  'deploy', 'edit', 'exec', 'fetch', 'filesystem', 'gateway', 'grok', 'merge', 'message', 'nodes',
  'process', 'push', 'read', 'resend', 'reset', 'send', 'spawn', 'subagents', 'update', 'write',
]);
const blockedPrefixes = ['apply_', 'create_', 'create-', 'delete_', 'deploy', 'edit', 'exec', 'fetch', 'git_', 'git-', 'grok', 'merge_', 'push_', 'resend', 'send', 'update_', 'write'];
const topKeys = ['agents', 'apply', 'baseline', 'bridge', 'cron', 'guards', 'liveGateway', 'phase', 'plugins', 'policy', 'tools', 'version'];
const bridgeKeys = ['approvalWindowSeconds', 'autoSend', 'draftTtlSeconds', 'exactRecipient', 'exactText', 'freshApproval', 'id', 'modelOnDraft', 'ownerApproval', 'paidFallback', 'source', 'spend', 'stages', 'transport'];
const policyKeys = ['dataHandling', 'execApprovals', 'gateway', 'models', 'network', 'secrets', 'tools'];
const windowMs = 60 * 1000;
const ttlMs = 900 * 1000;
const toolName = /^[A-Za-z0-9_-]{1,80}$/;
const ownerId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const recipientName = /^[A-Za-z0-9:;._+-]{1,512}$/;
const control = /[\u0000-\u0009\u000b-\u001f\u007f\u202a-\u202e\u2066-\u2069]/;
const denyTool = 'That tool is denied. Draft, approval, and send stay separate, and this step does not spend money.';
const denyDraft = 'A draft is not an approval and it does not send.';
const denyApprove = 'Approval has to come from the owner for this exact text and recipient.';
const denySend = 'Send stays on the Andrea_NanoBot bridge and needs a fresh owner approval. Nothing was sent.';
const denyRuntime = 'Sub-agents and automations run only inside the bundled policy guard and behind quota evidence.';
const denySpend = 'That action is denied. Phase 3 does not spend money or use a paid fallback.';

export function phase3ProfilePath() {
  return profilePath;
}

function sameList(actual, expected) {
  return Array.isArray(actual) && actual.length === expected.length && expected.every((item, index) => actual[index] === item);
}

function sortedKeys(value) {
  return value && typeof value === 'object' && !Array.isArray(value) ? Object.keys(value).sort() : null;
}

function homes() {
  const values = [homedir()];
  try {
    values.push(userInfo().homedir);
  } catch {
    // A container without a passwd entry still has HOME.
  }
  return [...new Set(values.map((value) => resolve(value)))];
}

function expandUser(value) {
  const text = String(value);
  if (text === '~') return homedir();
  if (text.startsWith('~/')) return join(homedir(), text.slice(2));
  return text;
}

function within(path, root) {
  const candidate = normalize(resolve(String(path)));
  const base = normalize(resolve(String(root)));
  return candidate === base || candidate.startsWith(base.endsWith(sep) ? base : base + sep);
}

function underHome(value) {
  return homes().some((home) => within(expandUser(value), home));
}

function underRepo(value) {
  return within(value, repo);
}

function underSensitive(value) {
  const candidate = resolve(expandUser(value));
  return homes().some((home) => ['.ssh', '.openclaw', '.local'].some((name) => {
    const root = join(home, name);
    return candidate === root || candidate.startsWith(root + sep);
  }));
}

export function overlapsHost(value) {
  const text = String(value).replaceAll('\\', '/');
  const folded = text.toLowerCase();
  if (folded.includes('.openclaw') || folded.includes('/.ssh') || folded.endsWith('.ssh')) return true;
  for (const variant of [text, expandUser(text)]) {
    const parts = new Set(normalize(String(variant)).split(sep).map((part) => part.toLowerCase()));
    if (parts.has('.openclaw') || parts.has('.ssh')) return true;
  }
  return false;
}

function globMatch(pattern, value) {
  const expression = '^' + String(pattern).replace(/[.+?^${}()|[\]\\]/g, '\\$&').replaceAll('*', '.*') + '$';
  return new RegExp(expression, 'i').test(value);
}

function denied(patterns, value) {
  return patterns.some((pattern) => globMatch(pattern, value));
}

function blockedShape(bare) {
  const lower = bare.toLowerCase();
  if (blockedPrefixes.some((prefix) => lower.startsWith(prefix))) return true;
  return lower.split(/[_-]/).some((token) => blockedTokens.has(token));
}

function reject(reason) {
  return { ok: false, reason };
}

function integer(value) {
  return Number.isSafeInteger(value);
}

function carriesCredential(raw) {
  if (/sk-|ghp_|github_pat_|bearer\s|apiKey|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database|token/i.test(raw)) return true;
  if (raw.includes('.openclaw') || raw.includes('.ssh') || raw.includes('MEMORY.md')) return true;
  return /secret(?!s\b)/i.test(raw);
}

function bridgeFilesOk(source, transport) {
  if (source !== bridgeSource || transport !== bridgeTransport) return false;
  for (const relative of [source, transport]) {
    const candidate = join(repo, relative);
    if (!candidate.startsWith(repo + sep)) return false;
    let info;
    try {
      info = lstatSync(candidate);
    } catch {
      return false;
    }
    if (info.isSymbolicLink() || !info.isFile()) return false;
  }
  return true;
}

function scopeRecord(value) {
  if (!sameList(sortedKeys(value), ['account', 'agent', 'owner', 'scope'])) return false;
  if (value.scope !== 'private-telegram' || value.agent !== agent) return false;
  return ownerId.test(String(value.owner)) && ownerId.test(String(value.account));
}

function cleanText(value) {
  if (typeof value !== 'string' || !value.trim() || value !== value.trim()) return null;
  if (control.test(value) || Buffer.byteLength(value) > 2800) return null;
  return value;
}

function cleanRecipient(value) {
  if (typeof value !== 'string' || !recipientName.test(value)) return null;
  return value;
}

function spends(request) {
  if (!request || typeof request !== 'object') return false;
  if (request.spend === true || request.paidFallback === true || request.autoSend === true) return true;
  if (Object.prototype.hasOwnProperty.call(request, 'amount') || request.bypass === true || request.skipApproval === true) return true;
  return typeof request.delivery === 'string' && request.delivery !== '' && request.delivery !== 'none';
}

function denialsHold(profile) {
  const deny = Array.isArray(profile?.tools?.deny) ? profile.tools.deny : [];
  const ruleDeny = Array.isArray(profile?.policy?.tools?.denyTools) ? profile.policy.tools.denyTools : [];
  return deny.includes('send') && deny.includes('paid-fallback') &&
    ruleDeny.includes('send') && ruleDeny.includes('paid-fallback');
}

function bridgeClosed(profile) {
  const bridge = profile?.bridge;
  if (!bridge || typeof bridge !== 'object') return false;
  return bridge.autoSend === false && bridge.spend === false && bridge.paidFallback === false &&
    bridge.freshApproval === true && bridge.exactText === true && bridge.exactRecipient === true &&
    bridge.ownerApproval === 'explicit' && bridge.modelOnDraft === false &&
    bridge.approvalWindowSeconds === 60 && bridge.draftTtlSeconds === 900 &&
    sameList(bridge.stages, stages) && bridge.id === 'Andrea_NanoBot' &&
    bridgeFilesOk(bridge.source, bridge.transport);
}

function policyClosed(profile) {
  if (!profile || typeof profile !== 'object' || !bridgeClosed(profile)) return false;
  const entry = profile.plugins?.entries?.[pluginName];
  const config = entry?.config;
  const guards = profile.guards ?? {};
  const deny = profile.tools?.deny ?? [];
  const ruleDeny = profile.policy?.tools?.denyTools ?? [];
  const cron = profile.cron ?? {};
  return entry?.enabled === true && config?.enabled === true && config?.workspaceRepairs === false &&
    guards.policy === 'bundled' && guards.quotaEvidence === 'before-model' &&
    guards.subagents === 'inside-policy' && guards.cron === 'inside-policy' && guards.paidFallback === false &&
    deny.includes('send') && deny.includes('paid-fallback') &&
    ruleDeny.includes('send') && ruleDeny.includes('paid-fallback') &&
    cron.enabled === true && cron.delivery === 'none' && cron.model === model &&
    Array.isArray(cron.fallbacks) && cron.fallbacks.length === 0 &&
    Array.isArray(cron.jobs) && cron.jobs.length === 0 && cron.thinking === 'off' && cron.sessionRetention === false;
}

export function authorizeTool(name, profile) {
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) return reject(denyTool);
  if (typeof name !== 'string' || !toolName.test(name) || name.includes('/') || name.includes('..')) return reject(denyTool);
  const patterns = Array.isArray(profile.tools?.deny) ? profile.tools.deny : [];
  const folded = name.toLowerCase();
  if (folded === 'paid-fallback' || folded === 'grok' || folded === 'resend' || folded.includes('spend')) return reject(denySpend);
  if (denied(patterns, name) || denied(patterns, folded) || blockedShape(folded)) return reject(denyTool);
  if (folded === 'cron' || folded === 'subagents' || folded === 'sessions_spawn') return reject(denyRuntime);
  return reject(denyTool);
}

export function authorizeStage(request, profile) {
  if (!bridgeClosed(profile) || !denialsHold(profile) || spends(request)) {
    return reject(spends(request) ? denySpend : denySend);
  }
  if (!request || typeof request !== 'object') return reject(denyDraft);
  const stage = request.stage;
  if (!stages.includes(stage) || request.kind || request.model ||
      (Object.prototype.hasOwnProperty.call(request, 'approval') && stage !== 'send')) {
    return reject(stage === 'draft' ? denyDraft : denySend);
  }
  if (!scopeRecord(request.actor)) return reject(denyApprove);
  const text = cleanText(request.text);
  const recipient = cleanRecipient(request.recipient);
  if (text === null || recipient === null) {
    return reject(stage === 'approve' ? denyApprove : stage === 'draft' ? denyDraft : denySend);
  }
  if (stage === 'draft') {
    if (Object.prototype.hasOwnProperty.call(request, 'approval') || request.approvedAt) return reject(denyDraft);
    return { ok: true, stage: 'draft', sent: false };
  }
  if (stage === 'approve') {
    if (Object.prototype.hasOwnProperty.call(request, 'approval')) return reject(denyApprove);
    return { ok: true, stage: 'approve', sent: false, owner: request.actor.owner };
  }
  const approval = request.approval;
  const now = request.now;
  if (!sameList(sortedKeys(approval), ['account', 'approvedAt', 'cardId', 'expires', 'messageId', 'owner', 'recipient', 'text'])) {
    return reject(denySend);
  }
  if (approval.owner !== request.actor.owner || approval.account !== request.actor.account ||
      approval.text !== text || approval.recipient !== recipient) {
    return reject(denySend);
  }
  const approvedAt = approval.approvedAt;
  const expires = approval.expires;
  if (typeof approvedAt !== 'number' || typeof expires !== 'number' || typeof now !== 'number' ||
      !Number.isFinite(approvedAt) || !Number.isFinite(expires) || !Number.isFinite(now) ||
      !integer(approval.cardId) || !integer(approval.messageId) || approval.messageId <= approval.cardId ||
      approval.cardId <= 0) {
    return reject(denySend);
  }
  if (!(expires - ttlMs <= approvedAt && approvedAt <= now && now < Math.min(expires, approvedAt + windowMs))) {
    return reject(denySend);
  }
  return { ok: true, stage: 'send', sent: false, dispatched: false };
}

export function authorizeRuntime(request, profile) {
  if (!policyClosed(profile)) return reject(denyRuntime);
  if (!request || typeof request !== 'object' || spends(request) || request.stage) {
    return reject(spends(request) ? denySpend : denyRuntime);
  }
  const kind = request.kind;
  if (kind !== 'subagent' && kind !== 'cron') return reject(denyRuntime);
  const fallbacks = request.fallbacks ?? [];
  if (!Array.isArray(fallbacks) || fallbacks.length !== 0 || request.modelFallback ||
      (request.delivery !== undefined && request.delivery !== 'none')) {
    return reject(fallbacks.length ? denySpend : denyRuntime);
  }
  if (request.model !== undefined && request.model !== model) return reject(denySpend);
  if (request.thinking !== undefined && request.thinking !== 'off') return reject(denySpend);
  const tool = request.tool;
  if (tool !== undefined) {
    if (kind === 'cron' && tool !== 'cron') return reject(denyRuntime);
    if (kind === 'subagent' && tool !== 'subagents') return reject(denyRuntime);
    if (tool === 'send' || tool === 'paid-fallback' || tool === 'grok' || (kind === 'subagent' && tool === 'cron')) {
      return reject(denyTool);
    }
    if (authorizeTool(tool, profile).ok) return reject(denyRuntime);
  }
  if (authorizeTool('send', profile).ok || authorizeTool('paid-fallback', profile).ok) return reject(denyRuntime);
  return { ok: true, kind, quota: 'required', sent: false };
}

function pluginEntry(profile) {
  return profile?.plugins?.entries?.[pluginName];
}

export function auditProfile(profile) {
  const errors = [];
  const fail = (reason) => errors.push(reason);
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) {
    return { ok: false, errors: ['Phase 3 profile is unreadable.'] };
  }
  if (!sameList(sortedKeys(profile), topKeys) || profile.version !== 1 || profile.phase !== 3 ||
      profile.baseline !== '2026.11.5' || profile.apply !== 'overlay-only' || profile.liveGateway !== 'do-not-restart') {
    fail('Phase 3 profile shape is not the policy contract.');
  }
  const entry = pluginEntry(profile);
  const hooks = entry?.hooks;
  const config = entry?.config;
  if (!sameList(sortedKeys(profile.plugins), ['entries']) || !sameList(sortedKeys(profile.plugins?.entries), [pluginName]) ||
      !sameList(sortedKeys(entry), ['config', 'enabled', 'hooks']) || entry?.enabled !== true ||
      !sameList(sortedKeys(hooks), [...hookNames]) || hookNames.some((hook) => hooks?.[hook] !== false) ||
      !sameList(sortedKeys(config), ['enabled', 'path', 'workspaceRepairs']) || config?.enabled !== true ||
      config?.workspaceRepairs !== false || config?.path !== declaredPolicy || overlapsHost(config?.path ?? '')) {
    fail('Phase 3 enables only the bundled policy plugin, with repairs off and no host private path.');
  }
  const rules = profile.policy;
  const providers = rules?.models?.providers;
  const ruleTools = rules?.tools;
  const execRule = ruleTools?.exec;
  const approvals = rules?.execApprovals;
  const gateway = rules?.gateway;
  const secrets = rules?.secrets;
  const data = rules?.dataHandling;
  if (!sameList(sortedKeys(rules), policyKeys) || !sameList(sortedKeys(rules?.models), ['providers']) ||
      !sameList(sortedKeys(providers), ['allow', 'approvedCatalogProviders', 'deny']) ||
      !sameList(providers?.allow, providerAllow) || !sameList(providers?.approvedCatalogProviders, providerCatalog) ||
      !sameList(providers?.deny, providerDeny) ||
      !sameList(sortedKeys(rules?.network), ['privateNetwork']) ||
      !sameList(sortedKeys(rules?.network?.privateNetwork), ['allow']) ||
      rules?.network?.privateNetwork?.allow !== false ||
      !sameList(sortedKeys(ruleTools), ['denyTools', 'elevated', 'exec', 'profiles']) ||
      !sameList(sortedKeys(ruleTools?.profiles), ['allow']) || !sameList(ruleTools?.profiles?.allow, profileAllow) ||
      ruleTools?.elevated?.allow !== false || !sameList(sortedKeys(execRule), ['allowHosts', 'allowSecurity', 'requireAsk']) ||
      !sameList(execRule?.allowSecurity, securityAllow) || !sameList(execRule?.requireAsk, ['always']) ||
      !sameList(execRule?.allowHosts, hostAllow) || !sameList(ruleTools?.denyTools, policyDeny)) {
    fail('Bundled policy rules must deny send, spend, paid fallback, and elevated exec.');
  }
  if (approvals?.requireFile !== true || !sameList(sortedKeys(approvals), ['agents', 'defaults', 'requireFile']) ||
      !sameList(approvals?.defaults?.allowSecurity, securityAllow) ||
      !sameList(sortedKeys(approvals?.agents), ['allowAutoAllowSkills', 'allowSecurity']) ||
      !sameList(approvals?.agents?.allowSecurity, securityAllow) || approvals?.agents?.allowAutoAllowSkills !== false ||
      approvals?.agents?.allowSecurity?.includes('full') ||
      !sameList(sortedKeys(gateway), ['exposure', 'nodes', 'remote']) ||
      !sameList(sortedKeys(gateway?.exposure), ['allowBinds', 'allowNonLoopbackBind', 'allowTailscaleFunnel']) ||
      !sameList(gateway?.exposure?.allowBinds, bindAllow) ||
      gateway?.exposure?.allowNonLoopbackBind !== false || gateway?.exposure?.allowTailscaleFunnel !== false ||
      gateway?.remote?.allow !== false || !sameList(gateway?.nodes?.denyCommands, ['system.run']) ||
      !sameList(sortedKeys(secrets), ['allowInsecureProviders', 'denySources', 'requireManagedProviders']) ||
      secrets?.requireManagedProviders !== true || secrets?.allowInsecureProviders !== false ||
      !sameList(secrets?.denySources, ['exec']) || !sameList(sortedKeys(data), ['memory', 'telemetry']) ||
      data?.telemetry?.denyContentCapture !== true || data?.memory?.denySessionTranscriptIndexing !== true) {
    fail('Bundled policy rules must keep repairs, remote control, and exec approval closed.');
  }
  if (!sameList(sortedKeys(profile.bridge), bridgeKeys) || !bridgeClosed(profile)) {
    fail('Draft, approve, and send stay on the Andrea_NanoBot bridge and stay separate.');
  }
  const subagents = profile.agents?.defaults?.subagents;
  if (!sameList(sortedKeys(profile.agents), ['defaults']) || !sameList(sortedKeys(profile.agents?.defaults), ['subagents']) ||
      !sameList(sortedKeys(subagents), ['maxConcurrent']) || subagents?.maxConcurrent !== 1) {
    fail('Built-in sub-agents stay at one concurrent run inside the policy guard.');
  }
  const cron = profile.cron;
  if (!sameList(sortedKeys(cron), ['delivery', 'enabled', 'fallbacks', 'jobs', 'model', 'sessionRetention', 'thinking']) ||
      cron?.enabled !== true || cron?.sessionRetention !== false || cron?.delivery !== 'none' || cron?.model !== model ||
      !Array.isArray(cron?.fallbacks) || cron.fallbacks.length !== 0 || cron?.thinking !== 'off' ||
      !Array.isArray(cron?.jobs) || cron.jobs.length !== 0) {
    fail('Automations use the approved route, deliver nothing, and schedule no job of their own.');
  }
  const subDeny = profile.tools?.subagents?.tools?.deny;
  if (!sameList(sortedKeys(profile.tools), ['deny', 'subagents']) || !sameList(profile.tools?.deny, deniedTools) ||
      !sameList(sortedKeys(profile.tools?.subagents), ['tools']) ||
      !sameList(sortedKeys(profile.tools?.subagents?.tools), ['deny']) || !sameList(subDeny, subagentDeny)) {
    fail('tools.deny must keep send and paid fallback closed while sub-agents stay inside that list.');
  }
  for (const name of policyDeny) {
    if (!name.startsWith('group:') && !profile.tools?.deny?.includes(name)) {
      fail('A bundled policy denial is missing from tools.deny.');
    }
  }
  const guards = profile.guards;
  if (!sameList(sortedKeys(guards), ['bridge', 'continuity', 'cron', 'paidFallback', 'policy', 'quotaEvidence', 'subagents']) ||
      guards?.quotaEvidence !== 'before-model' || guards?.paidFallback !== false || guards?.continuity !== 'phase-0' ||
      guards?.policy !== 'bundled' || guards?.bridge !== 'draft-approve-send' ||
      guards?.subagents !== 'inside-policy' || guards?.cron !== 'inside-policy') {
    fail('Quota evidence stays in front of model work, and paid fallback stays off.');
  }
  if (carriesCredential(JSON.stringify(profile))) {
    fail('Phase 3 profile must not carry a credential or a second send bridge.');
  }
  if (authorizeTool('send', profile).ok || authorizeRuntime({ kind: 'cron', tool: 'send' }, profile).ok) {
    fail('A send or a paid fallback was allowlisted.');
  }
  if (!authorizeRuntime({ kind: 'subagent' }, profile).ok || !authorizeRuntime({ kind: 'cron' }, profile).ok) {
    fail('A policy-gated sub-agent or automation was rejected. The guard is inconsistent.');
  }
  return errors.length ? { ok: false, errors } : { ok: true, errors: [] };
}

export function loadPhase3Profile(file = profilePath) {
  const parsed = JSON.parse(readFileSync(file, 'utf8'));
  const audit = auditProfile(parsed);
  if (!audit.ok) {
    const error = new Error(audit.errors[0] ?? 'Phase 3 profile was rejected.');
    error.code = 'policy-phase3-rejected';
    throw error;
  }
  return parsed;
}

function isolatedRootAllowed(candidate) {
  if (!isAbsolute(candidate)) return false;
  if (overlapsHost(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) return false;
  return true;
}

export function policyStatePath(env = process.env) {
  if (env.NODE_TEST_CONTEXT) {
    const root = env.FO_POLICY_TEST_ROOT || tmpdir();
    const candidate = join(resolve(root), isolatedName);
    if (!isolatedRootAllowed(candidate)) {
      const error = new Error('NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    return candidate;
  }
  if (typeof env.FO_POLICY_STATE === 'string' && env.FO_POLICY_STATE) {
    if (overlapsHost(env.FO_POLICY_STATE) || underSensitive(env.FO_POLICY_STATE) ||
        underRepo(env.FO_POLICY_STATE) || underHome(env.FO_POLICY_STATE)) {
      const error = new Error('Refusing a policy path under a home directory or the repository');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    return env.FO_POLICY_STATE;
  }
  return declaredPolicy;
}

export function policyPathAllowed(value, env = process.env) {
  if (typeof value !== 'string' || !value || value.includes('\0') || value.split(/[\\/]/).includes('..')) return false;
  if (overlapsHost(value)) return false;
  if (env.NODE_TEST_CONTEXT) {
    try {
      return within(value, policyStatePath(env)) && !overlapsHost(value);
    } catch {
      return false;
    }
  }
  if (underSensitive(value) && !value.startsWith(declaredPolicy)) return false;
  const text = value.replaceAll('\\', '/');
  return text === declaredPolicy || text.startsWith(declaredPolicy + '/');
}

function walkUnlinked(candidate) {
  const absolute = resolve(candidate);
  let current = absolute.startsWith(sep) ? sep : '';
  for (const part of absolute.split(sep).filter(Boolean)) {
    current = join(current, part);
    let info;
    try {
      info = lstatSync(current);
    } catch {
      const error = new Error('Policy directory is unreadable');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    if (info.isSymbolicLink()) {
      const error = new Error('Refusing a symlink in the policy path');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
  }
  return absolute;
}

export function inspectPolicy(path, env = process.env) {
  if (env.NODE_TEST_CONTEXT) {
    let allowed;
    try {
      allowed = policyStatePath(env);
    } catch {
      const error = new Error('NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    if (!within(path, allowed)) {
      const error = new Error('NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
  }
  const candidate = resolve(expandUser(path));
  if (overlapsHost(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) {
    const error = new Error('Refusing a policy path under a home directory or the repository');
    error.code = 'policy-phase3-rejected';
    throw error;
  }
  const current = walkUnlinked(candidate);
  const info = lstatSync(current);
  if (info.isSymbolicLink()) {
    const error = new Error('Refusing a symlink in the policy path');
    error.code = 'policy-phase3-rejected';
    throw error;
  }
  if (info.isDirectory()) {
    if ((info.mode & 0o777) !== 0o700) {
      const error = new Error('Policy directory permissions are too open');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    return current;
  }
  if (info.isFile()) {
    const parent = lstatSync(dirname(current));
    if (parent.isSymbolicLink() || !parent.isDirectory() || (parent.mode & 0o777) !== 0o700) {
      const error = new Error('Policy directory permissions are too open');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    if (info.nlink !== 1 || (info.mode & 0o777) !== 0o600) {
      const error = new Error('Policy file permissions are too open');
      error.code = 'policy-phase3-rejected';
      throw error;
    }
    return current;
  }
  const error = new Error('Policy directory is unreadable');
  error.code = 'policy-phase3-rejected';
  throw error;
}

export function ensureIsolatedPolicy(env = process.env) {
  if (!env.NODE_TEST_CONTEXT) {
    const error = new Error('Refusing to create a policy directory outside an isolated test directory');
    error.code = 'policy-phase3-rejected';
    throw error;
  }
  const candidate = policyStatePath(env);
  try {
    lstatSync(candidate);
    return inspectPolicy(candidate, env);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  walkUnlinked(dirname(candidate));
  mkdirSync(candidate, { mode: 0o700 });
  chmodSync(candidate, 0o700);
  return inspectPolicy(candidate, env);
}

export async function actBehindQuota(complete, request, quota, now = Date.now()) {
  const profile = loadPhase3Profile();
  if (request?.stage && request?.kind) throw routeRejection(denySend);
  if (request?.stage) {
    const decision = authorizeStage({ ...request, now: request.now ?? now }, profile);
    if (!decision.ok) throw routeRejection(decision.reason);
    return decision;
  }
  if (request?.kind) {
    const decision = authorizeRuntime(request, profile);
    if (!decision.ok) throw routeRejection(decision.reason);
    return callModelBehindQuota(complete, request, quota, now);
  }
  throw routeRejection(denyTool);
}

function main() {
  const [command, argument] = process.argv.slice(2);
  if (command === 'audit') {
    const audit = auditProfile(JSON.parse(readFileSync(argument || profilePath, 'utf8')));
    process.stdout.write(JSON.stringify(audit) + '\n');
    process.exitCode = audit.ok ? 0 : 2;
    return;
  }
  if (command === 'authorize') {
    const decision = authorizeTool(argument, loadPhase3Profile());
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  if (command === 'stage') {
    const decision = authorizeStage(JSON.parse(argument || '{}'), loadPhase3Profile());
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  if (command === 'runtime') {
    const decision = authorizeRuntime(JSON.parse(argument || '{}'), loadPhase3Profile());
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  if (command === 'overlap') {
    process.stdout.write(JSON.stringify({ overlap: overlapsHost(argument || '') }) + '\n');
    return;
  }
  if (command === 'path') {
    try {
      const target = policyStatePath();
      process.stdout.write(JSON.stringify({ ok: true, path: target, writes: 0 }) + '\n');
    } catch (error) {
      process.stderr.write(JSON.stringify({ ok: false, error: error.message }) + '\n');
      process.exitCode = 2;
    }
    return;
  }
  process.stderr.write('Usage: node first-officer/policy_phase3.mjs audit [profile] | authorize <tool> | stage <json> | runtime <json> | path\n');
  process.exitCode = 2;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
