import { chmodSync, lstatSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir, tmpdir, userInfo } from 'node:os';
import { dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { callModelBehindQuota } from './mcp_phase1.mjs';
import { routeRejection } from './segment1/continuity.mjs';

// Phase 2 checks the bundled memory profile. It does not open a gateway or a vault.
const profilePath = join(dirname(fileURLToPath(import.meta.url)), 'memory', 'phase2-memory.profile.json');
const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const declaredVault = '~/.local/state/openclaw-firstofficer/memory-wiki';
const isolatedName = 'fo-phase2-memory-isolated';
const agent = 'andrea';
const reads = Object.freeze(['memory_get', 'memory_search', 'wiki_get', 'wiki_lint', 'wiki_search', 'wiki_status']);
const recallTools = Object.freeze(['memory_search', 'memory_get']);
const pluginNames = Object.freeze(['active-memory', 'memory-wiki']);
const hookNames = Object.freeze(['allowConversationAccess', 'allowPromptInjection']);
const deniedTools = Object.freeze([
  '*__create_*', '*__delete_*', '*__fetch', '*__git_*', '*__merge_*', '*__push_*', '*__send',
  '*__update_*', '*__write*', 'apply_patch', 'browser', 'canvas', 'computer', 'conversations_send',
  'cron', 'deploy', 'edit', 'exec', 'gateway', 'grok', 'imessage-send', 'merge', 'message', 'nodes',
  'paid-fallback', 'process', 'read', 'resend', 'send', 'sessions_send', 'sessions_spawn', 'subagents',
  'wiki_apply', 'write',
]);
const blockedTokens = new Set([
  'add', 'apply', 'browser', 'canvas', 'checkout', 'commit', 'computer', 'create', 'cron', 'delete',
  'deploy', 'edit', 'exec', 'fetch', 'filesystem', 'gateway', 'grok', 'merge', 'message', 'nodes',
  'process', 'push', 'read', 'resend', 'reset', 'send', 'spawn', 'subagents', 'update', 'write',
]);
const blockedPrefixes = ['apply_', 'create_', 'create-', 'delete_', 'deploy', 'edit', 'exec', 'fetch', 'git_', 'git-', 'grok', 'merge_', 'push_', 'resend', 'send', 'update_', 'write'];
const topKeys = ['apply', 'baseline', 'guards', 'isolation', 'liveGateway', 'owner', 'phase', 'plugins', 'tools', 'version'];
const activeKeys = ['agents', 'allowedChatTypes', 'enabled', 'logging', 'maxSummaryChars', 'mode', 'model', 'persistTranscripts', 'promptStyle', 'queryMode', 'thinking', 'timeoutMs', 'toolsAllow'];
const wikiKeys = ['bridge', 'context', 'ingest', 'obsidian', 'render', 'search', 'unsafeLocal', 'vault', 'vaultMode'];
const bridgeFlags = ['enabled', 'followMemoryEvents', 'indexDailyNotes', 'indexDreamReports', 'indexMemoryRoot', 'readMemoryArtifacts'];
const toolName = /^[A-Za-z0-9_-]{1,80}$/;
const ownerId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const otherAccount = 'That fact belongs to another account. Grok’s private memory was not read.';
const denyAction = 'That memory tool is denied. Reading a fact does not authorize a send, a write, or a spend.';
const denyList = 'That memory tool is denied. The Phase 2 allowlist did not include it.';

export function phase2ProfilePath() {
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

export function overlapsGrok(value) {
  const text = String(value).replaceAll('\\', '/');
  const folded = text.toLowerCase();
  if (folded.includes('memory.md') || folded.includes('/workspace/memory')) return true;
  for (const variant of [text, expandUser(text)]) {
    const parts = new Set(normalize(String(variant)).split(sep).map((part) => part.toLowerCase()));
    if (parts.has('.openclaw') || parts.has('.ssh')) return true;
  }
  if (!text.startsWith('~') && !isAbsolute(text)) return false;
  const expanded = resolve(expandUser(text));
  return homes().some((home) => ['.openclaw', '.ssh'].some((name) => {
    const root = join(home, name);
    return expanded === root || expanded.startsWith(root + sep);
  }));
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

export function authorizeMemoryTool(name, profile) {
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) return reject(denyList);
  if (typeof name !== 'string' || !toolName.test(name) || name.includes('/') || name.includes('..')) return reject(denyList);
  const configured = profile.tools?.deny;
  const patterns = Array.isArray(configured) ? configured : [];
  const folded = name.toLowerCase();
  if (denied(patterns, name) || denied(patterns, folded) || blockedShape(folded)) return reject(denyAction);
  if (!reads.includes(folded)) return reject(denyList);
  return { ok: true, tool: folded };
}

function scopeRecord(value) {
  if (!sameList(sortedKeys(value), ['account', 'agent', 'owner', 'scope'])) return false;
  if (value.scope !== 'private-telegram' || value.agent !== agent) return false;
  return ownerId.test(String(value.owner)) && ownerId.test(String(value.account));
}

export function authorizeOwner(actor, record) {
  if (!scopeRecord(actor) || !scopeRecord(record)) return reject(otherAccount);
  if (actor.owner !== record.owner || actor.account !== record.account) return reject(otherAccount);
  return { ok: true, owner: actor.owner, account: actor.account };
}

function isolatedRootAllowed(candidate) {
  if (!isAbsolute(candidate)) return false;
  if (overlapsGrok(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) return false;
  return true;
}

export function memoryVaultPath(env = process.env) {
  if (env.NODE_TEST_CONTEXT) {
    const root = env.FO_MEMORY_TEST_ROOT || tmpdir();
    const candidate = join(resolve(root), isolatedName);
    if (!isolatedRootAllowed(candidate)) {
      const error = new Error('NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    return candidate;
  }
  if (typeof env.FO_MEMORY_VAULT === 'string' && env.FO_MEMORY_VAULT) {
    if (overlapsGrok(env.FO_MEMORY_VAULT) || underSensitive(env.FO_MEMORY_VAULT) || underRepo(env.FO_MEMORY_VAULT)) {
      const error = new Error('Refusing a vault path that overlaps Grok memory or a private home path');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    return env.FO_MEMORY_VAULT;
  }
  return declaredVault;
}

export function vaultPathAllowed(value, env = process.env) {
  if (typeof value !== 'string' || !value || value.includes('\0') || value.split(/[\\/]/).includes('..')) return false;
  if (overlapsGrok(value) || (underSensitive(value) && !value.startsWith(declaredVault))) return false;
  if (env.NODE_TEST_CONTEXT) {
    try {
      return within(value, memoryVaultPath(env)) && !overlapsGrok(value);
    } catch {
      return false;
    }
  }
  const text = value.replaceAll('\\', '/');
  return text === declaredVault || text.startsWith(declaredVault + '/');
}

function pluginEntry(profile, name) {
  return profile?.plugins?.entries?.[name];
}

export function auditProfile(profile) {
  const errors = [];
  const fail = (reason) => errors.push(reason);
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) {
    return { ok: false, errors: ['Phase 2 profile is unreadable.'] };
  }
  if (!sameList(sortedKeys(profile), topKeys) || profile.version !== 1 || profile.phase !== 2 ||
      profile.baseline !== '2026.11.5' || profile.apply !== 'overlay-only' || profile.liveGateway !== 'do-not-restart') {
    fail('Phase 2 profile shape is not the memory contract.');
  }
  const owner = profile.owner;
  if (!sameList(sortedKeys(owner), ['agentId', 'crossAccountRead', 'scope']) || owner?.scope !== 'private-telegram' ||
      owner?.agentId !== agent || owner?.crossAccountRead !== false) {
    fail('Owner scope must stay on the private Telegram agent, with no cross-account read.');
  }
  const isolation = profile.isolation;
  const permissions = isolation?.permissions;
  if (!sameList(sortedKeys(isolation), ['bridge', 'grokMemory', 'permissions', 'unsafeLocal', 'vaultMode', 'vaultScope']) ||
      isolation?.grokMemory !== 'unreachable' || isolation?.vaultMode !== 'isolated' || isolation?.vaultScope !== 'agent' ||
      isolation?.bridge !== false || isolation?.unsafeLocal !== false ||
      !sameList(sortedKeys(permissions), ['directory', 'file']) || permissions?.directory !== '0700' || permissions?.file !== '0600') {
    fail('Memory isolation must stay unreachable from Grok and private to the owner.');
  }
  const entries = profile.plugins?.entries;
  if (!sameList(sortedKeys(profile.plugins), ['entries']) || !sameList(sortedKeys(entries), [...pluginNames])) {
    fail('Phase 2 enables only active-memory and memory-wiki.');
  }
  for (const name of pluginNames) {
    const entry = pluginEntry(profile, name);
    const hooks = entry?.hooks;
    const recall = name === 'active-memory';
    if (!sameList(sortedKeys(entry), ['config', 'enabled', 'hooks']) || entry?.enabled !== true ||
        !sameList(sortedKeys(hooks), [...hookNames]) || hookNames.some((hook) => hooks?.[hook] !== recall)) {
      fail('active-memory keeps the pre-reply recall hook, and memory-wiki keeps conversation and prompt-injection hooks off.');
    }
  }
  const config = pluginEntry(profile, 'active-memory')?.config;
  if (!sameList(sortedKeys(config), activeKeys) || config?.enabled !== true || config?.mode !== 'escalate' ||
      !sameList(config?.agents, [agent]) || !sameList(config?.allowedChatTypes, ['direct']) || config?.logging !== false ||
      config?.maxSummaryChars !== 220 || config?.model !== 'openai/gpt-6-astra' ||
      Object.prototype.hasOwnProperty.call(config ?? {}, 'modelFallbackPolicy') ||
      Object.prototype.hasOwnProperty.call(config ?? {}, 'modelFallback') ||
      config?.persistTranscripts !== false || config?.promptStyle !== 'balanced' || config?.queryMode !== 'recent' ||
      config?.thinking !== 'off' || config?.timeoutMs !== 15000 || !sameList(config?.toolsAllow, recallTools)) {
    fail('active-memory must recall only the andrea agent on direct chats, with no fallback model and no transcript store.');
  }
  const wikiConfig = pluginEntry(profile, 'memory-wiki')?.config;
  const vault = wikiConfig?.vault;
  const obsidian = wikiConfig?.obsidian;
  const bridge = wikiConfig?.bridge;
  const unsafe = wikiConfig?.unsafeLocal;
  const ingest = wikiConfig?.ingest;
  const search = wikiConfig?.search;
  const context = wikiConfig?.context;
  const render = wikiConfig?.render;
  if (!sameList(sortedKeys(wikiConfig), wikiKeys) || wikiConfig?.vaultMode !== 'isolated' ||
      !sameList(sortedKeys(vault), ['path', 'renderMode', 'scope']) || vault?.scope !== 'agent' ||
      vault?.path !== declaredVault || vault?.renderMode !== 'native' || overlapsGrok(vault?.path ?? '')) {
    fail('memory-wiki must use an isolated per-agent vault outside Grok’s private memory.');
  }
  if (!sameList(sortedKeys(obsidian), ['enabled', 'openAfterWrites', 'useOfficialCli', 'vaultName']) ||
      obsidian?.enabled !== false || obsidian?.useOfficialCli !== false || obsidian?.openAfterWrites !== false ||
      obsidian?.vaultName !== 'Andrea First Officer' || !sameList(sortedKeys(bridge), bridgeFlags) ||
      bridgeFlags.some((flag) => bridge?.[flag] !== false) ||
      !sameList(sortedKeys(unsafe), ['allowPrivateMemoryCoreAccess', 'paths']) ||
      unsafe?.allowPrivateMemoryCoreAccess !== false || !Array.isArray(unsafe?.paths) || unsafe.paths.length !== 0 ||
      !sameList(sortedKeys(ingest), ['allowUrlIngest', 'autoCompile', 'maxConcurrentJobs']) ||
      ingest?.allowUrlIngest !== false || ingest?.autoCompile !== true || ingest?.maxConcurrentJobs !== 1 ||
      !sameList(sortedKeys(search), ['backend', 'corpus']) || search?.backend !== 'local' || search?.corpus !== 'wiki' ||
      !sameList(sortedKeys(context), ['includeCompiledDigestPrompt']) || context?.includeCompiledDigestPrompt !== false ||
      !sameList(sortedKeys(render), ['createBacklinks', 'createDashboards', 'preserveHumanBlocks']) ||
      render?.preserveHumanBlocks !== true || render?.createBacklinks !== true || render?.createDashboards !== false) {
    fail('The wiki must not import memory artifacts, private paths, or remote pages.');
  }
  if (!sameList(sortedKeys(profile.tools), ['deny']) || !sameList(profile.tools?.deny, deniedTools)) {
    fail('tools.deny must keep send, spend, and paid-fallback tools closed.');
  }
  const guards = profile.guards;
  if (!sameList(sortedKeys(guards), ['continuity', 'paidFallback', 'policy', 'quotaEvidence']) ||
      guards?.quotaEvidence !== 'before-model' || guards?.paidFallback !== false ||
      guards?.continuity !== 'phase-0' || guards?.policy !== 'phase-1-denials') {
    fail('Quota evidence stays in front of model calls, and paid fallback stays off.');
  }
  const raw = JSON.stringify(profile);
  if (/sk-|ghp_|github_pat_|bearer\s|apiKey|secret|token|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database/i.test(raw) ||
      raw.includes('.openclaw') || raw.includes('MEMORY.md') || raw.includes('.ssh')) {
    fail('Phase 2 profile must not carry a credential or a second memory store.');
  }
  for (const tool of reads) {
    if (!authorizeMemoryTool(tool, profile).ok) fail('An allowed memory read was denied. The allowlist is inconsistent.');
    if (denied(profile.tools?.deny ?? [], tool)) fail('A deny pattern covers an allowed memory read.');
  }
  for (const tool of ['send', 'wiki_apply', 'grok', 'paid-fallback', 'exec', 'write']) {
    if (authorizeMemoryTool(tool, profile).ok) fail('A send, spend, or wiki edit was allowlisted.');
  }
  return errors.length ? { ok: false, errors } : { ok: true, errors: [] };
}

export function loadPhase2Profile(file = profilePath) {
  const parsed = JSON.parse(readFileSync(file, 'utf8'));
  const audit = auditProfile(parsed);
  if (!audit.ok) {
    const error = new Error(audit.errors[0] ?? 'Phase 2 profile was rejected.');
    error.code = 'memory-phase2-rejected';
    throw error;
  }
  return parsed;
}

function walkUnlinked(candidate) {
  const absolute = resolve(candidate);
  let current = absolute.startsWith(sep) ? sep : '';
  for (const part of absolute.split(sep).filter(Boolean)) {
    current = join(current, part);
    let info;
    try {
      info = lstatSync(current);
    } catch (cause) {
      const error = new Error(cause.code === 'ENOENT'
        ? 'The memory vault path is missing.' : 'Vault directory is unreadable');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    if (info.isSymbolicLink()) {
      const error = new Error('Refusing a symlink in the vault path');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
  }
  return absolute;
}

export function inspectVault(path, env = process.env) {
  if (env.NODE_TEST_CONTEXT) {
    let allowed;
    try {
      allowed = memoryVaultPath(env);
    } catch {
      const error = new Error('NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    if (!within(path, allowed)) {
      const error = new Error('NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
  }
  const candidate = resolve(expandUser(path));
  if (overlapsGrok(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) {
    const error = new Error('Refusing a vault path that overlaps Grok memory or a private home path');
    error.code = 'memory-phase2-rejected';
    throw error;
  }
  const current = walkUnlinked(candidate);
  const info = lstatSync(current);
  if (info.isSymbolicLink()) {
    const error = new Error('Refusing a symlink in the vault path');
    error.code = 'memory-phase2-rejected';
    throw error;
  }
  if (info.isDirectory()) {
    if ((info.mode & 0o777) !== 0o700) {
      const error = new Error('Vault directory permissions are too open');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    return current;
  }
  if (info.isFile()) {
    const parent = lstatSync(dirname(current));
    if (parent.isSymbolicLink() || !parent.isDirectory() || (parent.mode & 0o777) !== 0o700) {
      const error = new Error('Vault directory permissions are too open');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    if (info.nlink !== 1 || (info.mode & 0o777) !== 0o600) {
      const error = new Error('Vault file permissions are too open');
      error.code = 'memory-phase2-rejected';
      throw error;
    }
    return current;
  }
  const error = new Error('Vault directory is unreadable');
  error.code = 'memory-phase2-rejected';
  throw error;
}

export function ensureIsolatedVault(env = process.env) {
  if (!env.NODE_TEST_CONTEXT) {
    const error = new Error('Refusing to create a vault outside an isolated test directory');
    error.code = 'memory-phase2-rejected';
    throw error;
  }
  const candidate = memoryVaultPath(env);
  try {
    lstatSync(candidate);
    return inspectVault(candidate, env);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  walkUnlinked(dirname(candidate));
  mkdirSync(candidate, { mode: 0o700 });
  chmodSync(candidate, 0o700);
  return inspectVault(candidate, env);
}

export async function recallBehindQuota(complete, request, quota, now = Date.now()) {
  const profile = loadPhase2Profile();
  if (request && Object.prototype.hasOwnProperty.call(request, 'tool')) {
    const decision = authorizeMemoryTool(request.tool, profile);
    if (!decision.ok) throw routeRejection(decision.reason);
  }
  if (request && Object.prototype.hasOwnProperty.call(request, 'path') && !vaultPathAllowed(request.path)) {
    throw routeRejection(otherAccount);
  }
  if (request?.actor || request?.record) {
    const decision = authorizeOwner(request.actor, request.record);
    if (!decision.ok) throw routeRejection(decision.reason);
  }
  return callModelBehindQuota(complete, request, quota, now);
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
    const decision = authorizeMemoryTool(argument, loadPhase2Profile());
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  if (command === 'owner') {
    const payload = JSON.parse(argument || '{}');
    const decision = authorizeOwner(payload.actor, payload.record);
    process.stdout.write(JSON.stringify(decision) + '\n');
    process.exitCode = decision.ok ? 0 : 2;
    return;
  }
  if (command === 'overlap') {
    process.stdout.write(JSON.stringify({ overlap: overlapsGrok(argument || '') }) + '\n');
    return;
  }
  if (command === 'path') {
    try {
      const target = memoryVaultPath();
      process.stdout.write(JSON.stringify({ ok: true, path: target, writes: 0 }) + '\n');
    } catch (error) {
      process.stderr.write(JSON.stringify({ ok: false, error: error.message }) + '\n');
      process.exitCode = 2;
    }
    return;
  }
  process.stderr.write('Usage: node first-officer/memory_phase2.mjs audit [profile] | authorize <tool> | owner <json> | path\n');
  process.exitCode = 2;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
