import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { approveModelRequest, assessQuotaEvidence, routeRejection, suggestsUnapprovedRetry } from './segment1/continuity.mjs';

// Phase 1 checks the bundled MCP profile. It does not open a server or a socket.
const profilePath = join(dirname(fileURLToPath(import.meta.url)), 'mcp', 'phase1-readonly.profile.json');
const relayUrl = 'https://mcp.openclaw.ai';
const readOnlyTools = Object.freeze(['convert_time', 'get_current_time', 'get_time_ago']);
const serverName = 'time';
const serverArgs = Object.freeze(['mcp-server-time', '--local-timezone=America/Chicago']);
const excludedTools = Object.freeze([
  'add_issue_comment', 'create_branch', 'create_issue', 'create_or_update_file', 'create_pull_request',
  'edit', 'fetch', 'fork_repository', 'git_add', 'git_checkout', 'git_commit', 'git_create_branch',
  'git_merge', 'git_reset', 'merge_pull_request', 'prompts_get', 'prompts_list', 'push_files',
  'resources_list', 'resources_read', 'send', 'write',
]);
const deniedTools = Object.freeze([
  '*__create_*', '*__delete_*', '*__fetch', '*__git_*', '*__merge_*', '*__push_*', '*__send',
  '*__update_*', '*__write*', 'apply_patch', 'browser', 'canvas', 'computer', 'conversations_send',
  'cron', 'deploy', 'edit', 'exec', 'gateway', 'grok', 'imessage-send', 'merge', 'message', 'nodes',
  'paid-fallback', 'process', 'read', 'resend', 'send', 'sessions_send', 'sessions_spawn', 'subagents',
  'write',
]);
const blockedTokens = new Set([
  'add', 'browser', 'canvas', 'checkout', 'commit', 'computer', 'create', 'cron', 'delete', 'deploy',
  'edit', 'exec', 'fetch', 'filesystem', 'gateway', 'grok', 'memory', 'merge', 'message', 'nodes',
  'process', 'push', 'read', 'resend', 'reset', 'send', 'spawn', 'subagents', 'update', 'write',
]);
const blockedPrefixes = ['create_', 'create-', 'delete_', 'edit', 'fetch', 'git_', 'git-', 'merge_', 'push_', 'send', 'update_', 'write'];
const toolName = /^[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*(?:__[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*)?$/;
const hookNames = ['allowPromptModification', 'allowConversationAccess', 'allowModelRequest'];
const pluginNames = ['mcp-events', 'mcp-relay'];
const topKeys = ['apply', 'baseline', 'guards', 'liveGateway', 'mcp', 'phase', 'plugins', 'tools', 'version'];

export function phase1ProfilePath() {
  return profilePath;
}

function sameList(actual, expected) {
  return Array.isArray(actual) && actual.length === expected.length && expected.every((item, index) => actual[index] === item);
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

export function authorizeMcpTool(name, profile) {
  const parts = typeof name === 'string' ? name.split('__') : [];
  if (typeof name !== 'string' || !name || name.length > 80 || !toolName.test(name) || parts.length > 2 || parts.some((part) => !part)) {
    return reject('That MCP tool is denied. The Phase 1 allowlist did not include it.');
  }
  const listed = profile?.mcp?.servers?.[serverName]?.toolFilter?.include;
  const include = Array.isArray(listed) ? listed : [];
  const configured = profile?.tools?.deny;
  const patterns = Array.isArray(configured) ? configured : [];
  const [server, bare] = parts.length === 2 ? parts : [serverName, name];
  const folded = bare.toLowerCase();
  if (server.toLowerCase() !== serverName || denied(patterns, name) || denied(patterns, folded) || blockedShape(folded)) {
    return reject('That MCP tool is denied. Drafting or a read does not authorize a write or a send.');
  }
  if (!include.some((tool) => tool.toLowerCase() === folded)) {
    return reject('That MCP tool is denied. The Phase 1 allowlist did not include it.');
  }
  return { ok: true, server: serverName, tool: folded };
}

function pluginEntry(profile, name) {
  return profile?.plugins?.entries?.[name];
}

export function auditProfile(profile) {
  const errors = [];
  const fail = (reason) => errors.push(reason);
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) {
    return { ok: false, errors: ['Phase 1 profile is unreadable.'] };
  }
  const keys = Object.keys(profile).sort();
  if (!sameList(keys, topKeys) || profile.version !== 1 || profile.phase !== 1 ||
      profile.baseline !== '2026.11.5' || profile.apply !== 'overlay-only' ||
      profile.liveGateway !== 'do-not-restart') {
    fail('Phase 1 profile shape is not the read-only contract.');
  }
  const plugins = profile.plugins;
  const entries = plugins?.entries;
  if (!plugins || Object.keys(plugins).join() !== 'entries' || !entries ||
      !sameList(Object.keys(entries).sort(), pluginNames)) {
    fail('Phase 1 enables only mcp-relay and mcp-events.');
  }
  for (const name of pluginNames) {
    const entry = pluginEntry(profile, name);
    const hooks = entry?.hooks;
    if (!entry || entry.enabled !== true || !hooks || !sameList(Object.keys(hooks).sort(), [...hookNames].sort()) ||
        hookNames.some((hook) => hooks[hook] !== false)) {
      fail('Phase 1 plugin ' + name + ' must stay enabled with conversation, prompt, and model hooks off.');
    }
  }
  const relay = pluginEntry(profile, 'mcp-relay');
  if (!relay?.config || Object.keys(relay.config).join() !== 'relayUrl' || relay.config.relayUrl !== relayUrl) {
    fail('mcp-relay must use the bundled relay origin with no credentials or path.');
  }
  const events = pluginEntry(profile, 'mcp-events');
  if (events && Object.prototype.hasOwnProperty.call(events, 'config')) {
    fail('mcp-events has no callback origin in Phase 1, so it cannot receive chat text.');
  }
  const servers = profile.mcp?.servers;
  const time = servers?.[serverName];
  if (!profile.mcp || Object.keys(profile.mcp).join() !== 'servers' || !servers ||
      Object.keys(servers).join() !== serverName || !time) {
    fail('Phase 1 configures one bundled read-only server.');
  }
  if (!time || time.enabled !== true || time.command !== 'uvx' || !sameList(time.args, serverArgs) ||
      Object.keys(time).sort().join() !== 'args,command,enabled,toolFilter' || time.url || time.env || time.headers || time.cwd) {
    fail('The time server must be the stdio reference command with no credentials and no extra arguments.');
  }
  const filter = time?.toolFilter;
  if (!filter || Object.keys(filter).sort().join() !== 'exclude,include' ||
      !sameList(filter.include, readOnlyTools) || !sameList(filter.exclude, excludedTools)) {
    fail('The read-only include list must be the time server tools, and write tools stay excluded.');
  }
  if (!profile.tools || Object.keys(profile.tools).join() !== 'deny' || !sameList(profile.tools?.deny, deniedTools)) {
    fail('tools.deny must keep write, send, and paid-fallback tools closed.');
  }
  const guards = profile.guards;
  if (!guards || Object.keys(guards).sort().join() !== 'continuity,paidFallback,quotaEvidence' ||
      guards.quotaEvidence !== 'before-model' || guards.paidFallback !== false || guards.continuity !== 'phase-0') {
    fail('Quota evidence stays in front of model calls, and paid fallback stays off.');
  }
  const raw = JSON.stringify(profile);
  if (/sk-|ghp_|github_pat_|bearer\s|apiKey|secret|token|password|BEGIN PRIVATE/i.test(raw)) {
    fail('Phase 1 profile must not carry a credential.');
  }
  for (const tool of readOnlyTools) {
    if (!authorizeMcpTool(tool, profile).ok || !authorizeMcpTool(serverName + '__' + tool, profile).ok) {
      fail('An included read tool was denied. The allowlist is inconsistent.');
    }
    if (denied(profile.tools?.deny ?? [], tool) || denied(profile.tools?.deny ?? [], serverName + '__' + tool)) {
      fail('A deny pattern covers an included read tool.');
    }
  }
  return errors.length ? { ok: false, errors } : { ok: true, errors: [] };
}

export function loadPhase1Profile(file = profilePath) {
  const parsed = JSON.parse(readFileSync(file, 'utf8'));
  const audit = auditProfile(parsed);
  if (!audit.ok) {
    const error = new Error(audit.errors[0] ?? 'Phase 1 profile was rejected.');
    error.code = 'mcp-phase1-rejected';
    throw error;
  }
  return parsed;
}

export async function callModelBehindQuota(complete, request, quota, now = Date.now()) {
  const evidence = assessQuotaEvidence(quota, now);
  if (!evidence.ok) throw routeRejection(evidence.reason);
  const decision = approveModelRequest(request, { quota: evidence.evidence, now });
  if (!decision.ok) throw routeRejection(decision.reason);
  if (typeof complete !== 'function') throw routeRejection('Model completion is unavailable. No paid route was contacted.');
  try {
    return await complete(request);
  } catch (error) {
    if (suggestsUnapprovedRetry(error)) throw routeRejection('Unapproved route rejected before retry');
    throw error;
  }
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
    const profile = loadPhase1Profile();
    const decision = authorizeMcpTool(argument, profile);
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  process.stderr.write('Usage: node first-officer/mcp_phase1.mjs audit [profile] | authorize <tool>\n');
  process.exitCode = 2;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
