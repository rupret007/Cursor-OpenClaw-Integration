import { chmodSync, lstatSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir, tmpdir, userInfo } from 'node:os';
import { dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { approveModelRequest, assessQuotaEvidence, routeRejection, suggestsUnapprovedRetry } from './segment1/continuity.mjs';
import { authorizeRuntime, authorizeTool as phase3Authorize, loadPhase3Profile } from './policy_phase3.mjs';

// Phase 5 checks the bundled talk-voice profile. It does not synthesize speech or open a transport.
const profilePath = join(dirname(fileURLToPath(import.meta.url)), 'voice', 'phase5-voice.profile.json');
const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const declaredState = '~/.local/state/openclaw-firstofficer/phase5-voice';
const isolatedName = 'fo-phase5-voice-isolated';
const plugin = 'talk-voice';
const hookNames = Object.freeze(['allowConversationAccess', 'allowModelRequest', 'allowPromptModification']);
const capabilities = Object.freeze(['talk_voice']);
const model = 'openai/gpt-6-astra';
const spoken = 'Hello.';
const deniedTools = Object.freeze([
  '*__create_*', '*__delete_*', '*__fetch', '*__git_*', '*__merge_*', '*__push_*', '*__send',
  '*__update_*', '*__write*', 'apply_patch', 'call', 'canvas', 'checkout', 'conversations_send',
  'deploy', 'dial', 'edit', 'elevenlabs', 'exec', 'gateway', 'grok', 'imessage-send', 'merge',
  'message', 'microsoft', 'mlx', 'nodes', 'paid-fallback', 'payment', 'phone', 'process', 'read',
  'realtime', 'resend', 'send', 'sessions_send', 'spend', 'webrtc', 'write', 'xai',
]);
const calls = new Set([
  'call', 'conversations_send', 'dial', 'imessage-send', 'message', 'phone', 'send', 'sessions_send',
]);
const paid = new Set([
  'checkout', 'copilot', 'deepseek', 'elevenlabs', 'grok', 'microsoft', 'minimax', 'mlx', 'openai',
  'openrouter', 'paid-fallback', 'payment', 'realtime', 'spend', 'webrtc', 'xai',
]);
const paidProviders = new Set([
  'copilot', 'deepseek', 'elevenlabs', 'grok', 'microsoft', 'minimax', 'mlx', 'openai', 'openrouter', 'xai',
]);
const secretKeys = new Set([
  'apikey', 'authorization', 'baseurl', 'cookie', 'cookies', 'credential', 'password', 'secret', 'token',
]);
const pathKeys = new Set(['clip', 'downloadpath', 'file', 'output', 'path', 'targetpath']);
const topKeys = ['apply', 'baseline', 'capabilities', 'changes', 'guards', 'liveGateway', 'phase', 'plugins', 'speech', 'talk', 'tools', 'version'];
const talkKeys = ['consultFastMode', 'consultThinkingLevel', 'interruptOnSpeech', 'provider', 'providers', 'silenceTimeoutMs', 'speechLocale'];
const speechKeys = ['engine', 'fallbacks', 'followSymlinks', 'maxBytes', 'messages', 'model', 'outbound', 'paidFallback', 'paidProviders', 'permissions', 'plugin', 'privatePaths', 'provider', 'providers', 'realtime', 'transport'];
const changeKeys = ['approvalWindowSeconds', 'draftTtlSeconds', 'exactVoice', 'freshApproval', 'ownerApproval', 'unapproved'];
const guardKeys = ['continuity', 'outbound', 'paidFallback', 'policy', 'privatePaths', 'quotaEvidence', 'realtime', 'voiceChange'];
const approvalKeys = ['account', 'approvedAt', 'cardId', 'expires', 'messageId', 'owner', 'voice'];
const maxBytes = 8 * 1024 * 1024;
const windowMs = 60 * 1000;
const ttlMs = 900 * 1000;
const ownerId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const toolName = /^[A-Za-z0-9_-]{1,80}$/;
const voiceIdPattern = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const fieldText = /^[A-Za-z0-9 .,;:_+/-]{1,240}$/;
const control = /[\u0000-\u0009\u000b-\u001f\u007f\u202a-\u202e\u2066-\u2069]/;
const valueSecret = /sk-|ghp_|github_pat_|bearer\s|BEGIN PRIVATE/i;
const denyTool = 'That tool is denied. Voice stays behind the policy guard and does not send, call, or spend.';
const denyPolicy = 'Voice runs only inside the Phase 3 policy guard and behind quota evidence.';
const denyPaid = 'That voice is denied. Phase 5 does not use a paid voice API or a paid fallback.';
const denyCall = 'That call is denied. Phase 5 does not place an outbound call or send a message.';
const denyPath = 'That file is denied. Phase 5 does not read a private home path, a symlink, or a loose permission.';
const denyChange = 'That voice change is denied until the owner approves the exact voice. Nothing was written.';
const denyTransport = 'That voice request is denied. Phase 5 does not open a custom transport.';

export function phase5ProfilePath() {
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

function testing(env) {
  return Boolean(env.NODE_TEST_CONTEXT || env.PYTEST_CURRENT_TEST);
}

function globMatch(pattern, value) {
  const expression = '^' + String(pattern).replace(/[.+?^${}()|[\]\\]/g, '\\$&').replaceAll('*', '.*') + '$';
  return new RegExp(expression, 'i').test(value);
}

function denied(patterns, value) {
  return patterns.some((pattern) => globMatch(pattern, value));
}

function reject(reason) {
  return { ok: false, reason };
}

function integer(value) {
  return Number.isSafeInteger(value);
}

function finite(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function carriesCredential(raw) {
  if (/sk-|ghp_|github_pat_|bearer\s|apiKey|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database|token/i.test(raw)) return true;
  if (raw.includes('.openclaw') || raw.includes('.ssh') || raw.includes('MEMORY.md')) return true;
  return /secret(?!s\b)/i.test(raw);
}

export function policyGuard() {
  try {
    const profile = loadPhase3Profile();
    if (phase3Authorize('send', profile).ok || phase3Authorize('paid-fallback', profile).ok) return false;
    const runtime = authorizeRuntime({ kind: 'subagent' }, profile);
    return runtime.ok === true && runtime.quota === 'required' && runtime.sent === false &&
      profile.guards?.policy === 'bundled' && profile.guards?.quotaEvidence === 'before-model' &&
      profile.guards?.paidFallback === false && profile.bridge?.autoSend === false &&
      profile.bridge?.freshApproval === true && Array.isArray(profile.cron?.fallbacks) &&
      profile.cron.fallbacks.length === 0 && profile.cron?.delivery === 'none' &&
      profile.plugins?.entries?.policy?.enabled === true &&
      profile.plugins.entries.policy.config?.workspaceRepairs === false;
  } catch {
    return false;
  }
}

function guardsClosed(profile) {
  const guards = profile?.guards;
  const speech = profile?.speech;
  const talk = profile?.talk;
  const changes = profile?.changes;
  const providers = talk?.providers;
  return guards?.policy === 'phase-3' && guards?.quotaEvidence === 'before-model' &&
    guards?.paidFallback === false && guards?.privatePaths === 'denied' && guards?.outbound === 'deny' &&
    guards?.realtime === 'off' && guards?.voiceChange === 'approval' && speech?.provider === 'system' &&
    speech?.engine === 'bundled' && speech?.transport === 'bundled' && speech?.realtime === false &&
    speech?.paidFallback === false && speech?.outbound === 'deny' && speech?.messages === 'deny' &&
    speech?.followSymlinks === false && speech?.privatePaths === 'denied' && talk?.provider === 'system' &&
    sameList(sortedKeys(providers), ['system']) && sameList(sortedKeys(providers?.system), []) &&
    changes?.unapproved === 'deny' && changes?.freshApproval === true && changes?.exactVoice === true;
}

function scopeRecord(value) {
  if (!sameList(sortedKeys(value), ['account', 'agent', 'owner', 'scope'])) return false;
  if (value.scope !== 'private-telegram' || value.agent !== 'andrea') return false;
  return ownerId.test(String(value.owner)) && ownerId.test(String(value.account));
}

function nestedSecret(value) {
  if (Array.isArray(value)) return value.some((item) => nestedSecret(item));
  if (value && typeof value === 'object') {
    return Object.entries(value).some(([key, item]) => secretKeys.has(String(key).toLowerCase()) || nestedSecret(item));
  }
  if (typeof value === 'string') return valueSecret.test(value) || overlapsHost(value) || underSensitive(value);
  return false;
}

function spends(request) {
  if (!request || typeof request !== 'object') return false;
  if (request.spend === true || request.payment === true || request.checkout === true) return true;
  if (Array.isArray(request.fallbacks) && request.fallbacks.length > 0) return true;
  if (typeof request.model === 'string' && request.model !== '' && request.model !== model) return true;
  return request.reasoning !== undefined && request.reasoning !== 'low';
}

function paidVoice(request) {
  if (!request || typeof request !== 'object') return false;
  if (request.paidFallback === true || (request.realtime !== undefined && request.realtime !== false)) return true;
  if (typeof request.provider === 'string' && request.provider.toLowerCase() !== 'system') return true;
  if (request.providers === undefined) return false;
  return !sameList(sortedKeys(request.providers), ['system']) || !sameList(sortedKeys(request.providers.system), []);
}

function transportRequest(request) {
  if (!request || typeof request !== 'object') return false;
  if (request.transport !== undefined && request.transport !== 'bundled') return true;
  if (request.engine !== undefined && request.engine !== 'bundled') return true;
  if (request.binary || request.driverPath || request.enginePath || request.executablePath) return true;
  return typeof request.mode === 'string' && ['realtime', 'stt-tts', 'transcription'].includes(request.mode);
}

function callRequest(request) {
  if (!request || typeof request !== 'object') return false;
  const action = String(request.action || request.kind || '').toLowerCase();
  if (calls.has(action)) return true;
  if (request.call === true || request.dial === true || request.phone === true || request.send === true) return true;
  if (typeof request.recipient === 'string' && request.recipient) return true;
  return typeof request.message === 'string' && request.message !== '';
}

function pathRequest(request) {
  if (!request || typeof request !== 'object') return false;
  return Object.entries(request).some(([key, value]) => pathKeys.has(key.toLowerCase()) && typeof value === 'string' && value);
}

function voiceId(value) {
  return typeof value === 'string' && voiceIdPattern.test(value) && !overlapsHost(value);
}

function speakText(value) {
  return typeof value === 'string' && fieldText.test(value) && !control.test(value);
}

function toolReason(name) {
  const folded = name.toLowerCase();
  if (calls.has(folded) || folded.includes('send') || folded.includes('message') || ['dial', 'phone', 'call'].includes(folded)) {
    return denyCall;
  }
  if (paid.has(folded) || folded.includes('spend') || folded.includes('paid') || paidProviders.has(folded)) return denyPaid;
  return denyTool;
}

export function authorizeTool(name, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (typeof name !== 'string' || !toolName.test(name) || name.includes('/') || name.includes('..')) return reject(denyTool);
  const folded = name.toLowerCase();
  if (calls.has(folded) || paid.has(folded) || folded.includes('spend') || folded.includes('send') || folded.includes('paid')) {
    return reject(toolReason(name));
  }
  const patterns = Array.isArray(profile?.tools?.deny) ? profile.tools.deny : [];
  const allowed = Array.isArray(profile?.capabilities) ? profile.capabilities : [];
  if (denied(patterns, name) || denied(patterns, folded) || !allowed.includes(folded)) return reject(toolReason(name));
  return { ok: true, tool: folded, quota: 'required' };
}

export function authorizeChange(request, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (!request || typeof request !== 'object' || Array.isArray(request)) return reject(denyChange);
  if (pathRequest(request)) return reject(denyPath);
  if (spends(request) || paidVoice(request) || nestedSecret(request)) return reject(denyPaid);
  if (callRequest(request)) return reject(denyCall);
  if (transportRequest(request)) return reject(denyTransport);
  const changes = profile?.changes;
  if (changes?.unapproved !== 'deny' || changes?.freshApproval !== true || changes?.exactVoice !== true) return reject(denyChange);
  const actor = request.actor;
  const chosen = request.voice;
  const approval = request.approval;
  if (!scopeRecord(actor) || !voiceId(chosen) || !approval || typeof approval !== 'object' || Array.isArray(approval)) {
    return reject(denyChange);
  }
  if (!sameList(sortedKeys(approval), approvalKeys) || approval.voice !== chosen) return reject(denyChange);
  if (approval.owner !== actor.owner || approval.account !== actor.account) return reject(denyChange);
  const now = request.now;
  const approvedAt = approval.approvedAt;
  const expires = approval.expires;
  if (!finite(approvedAt) || !finite(expires) || !finite(now) || !integer(approval.cardId) || !integer(approval.messageId)) {
    return reject(denyChange);
  }
  if (approval.messageId <= approval.cardId || approval.cardId <= 0) return reject(denyChange);
  if (!(expires - ttlMs <= approvedAt && approvedAt <= now && now < Math.min(expires, approvedAt + windowMs))) {
    return reject(denyChange);
  }
  return { ok: true, action: 'set', written: false, called: false, sent: false, quota: 'required' };
}

export function authorizeVoice(request, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (!request || typeof request !== 'object' || Array.isArray(request)) return reject(denyTool);
  if (pathRequest(request)) return reject(denyPath);
  if (spends(request) || paidVoice(request) || nestedSecret(request)) return reject(denyPaid);
  if (callRequest(request)) return reject(denyCall);
  if (transportRequest(request)) return reject(denyTransport);
  const action = request.action || request.kind;
  if (action === 'list' || action === 'status') {
    return { ok: true, action, contacted: false, called: false, sent: false, quota: 'required' };
  }
  if (action === 'speak') {
    if (!speakText(request.text)) return reject(denyTool);
    return { ok: true, action: 'speak', contacted: false, spoken: false, sent: false, quota: 'required' };
  }
  if (action === 'set') return authorizeChange(request, profile);
  return reject(denyTool);
}

function isolatedRootAllowed(candidate) {
  if (!isAbsolute(candidate)) return false;
  return !overlapsHost(candidate) && !underSensitive(candidate) && !underRepo(candidate) && !underHome(candidate);
}

export function statePath(env = process.env) {
  if (testing(env)) {
    const root = env.FO_PHASE5_TEST_ROOT || tmpdir();
    const candidate = resolve(root, isolatedName);
    if (!isolatedRootAllowed(candidate)) {
      const error = new Error('NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    return candidate;
  }
  if (env.FO_PHASE5_STATE) {
    if (overlapsHost(env.FO_PHASE5_STATE) || underSensitive(env.FO_PHASE5_STATE) || underRepo(env.FO_PHASE5_STATE) || underHome(env.FO_PHASE5_STATE)) {
      const error = new Error('Refusing a voice path under a home directory or the repository');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    return env.FO_PHASE5_STATE;
  }
  return declaredState;
}

export function clipPathAllowed(value, env = process.env) {
  if (typeof value !== 'string' || !value || value.includes('\0') || value.replaceAll('\\', '/').split('/').includes('..')) return false;
  if (overlapsHost(value) || underSensitive(value)) return false;
  if (!testing(env)) return false;
  let root;
  try {
    root = statePath(env);
  } catch {
    return false;
  }
  const candidate = resolve(expandUser(value));
  return within(candidate, root) && candidate !== resolve(root) && !overlapsHost(candidate);
}

function walkUnlinked(candidate) {
  const absolute = resolve(candidate);
  let current = absolute.startsWith(sep) ? sep : '';
  for (const part of absolute.split(sep).filter(Boolean)) {
    current = join(current, part);
    let info;
    try {
      info = lstatSync(current);
    } catch (error) {
      if (error.code === 'ENOENT') {
        const missing = new Error('Voice path is unreadable');
        missing.code = 'voice-phase5-rejected';
        throw missing;
      }
      throw error;
    }
    if (info.isSymbolicLink()) {
      const error = new Error('Refusing a symlink in the voice path');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
  }
  return absolute;
}

export function inspectClip(path, env = process.env) {
  if (overlapsHost(path) || underSensitive(path)) {
    const error = new Error('Refusing a voice path under a private home path');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  if (testing(env)) {
    let allowed;
    try {
      allowed = statePath(env);
    } catch {
      const error = new Error('NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    if (!within(path, allowed)) {
      const error = new Error('NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
  } else {
    const error = new Error('Refusing a voice read outside an isolated temp directory');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  const candidate = resolve(expandUser(path));
  if (overlapsHost(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) {
    const error = new Error('Refusing a voice path under a private home path');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  const current = walkUnlinked(candidate);
  const info = lstatSync(current);
  if (info.isSymbolicLink()) {
    const error = new Error('Refusing a symlink in the voice path');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  if (info.isDirectory()) {
    if ((info.mode & 0o777) !== 0o700) {
      const error = new Error('Voice directory permissions are too open');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    return current;
  }
  if (info.isFile()) {
    const parent = lstatSync(dirname(current));
    if (parent.isSymbolicLink() || !parent.isDirectory() || (parent.mode & 0o777) !== 0o700) {
      const error = new Error('Voice directory permissions are too open');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    if (info.nlink !== 1 || (info.mode & 0o777) !== 0o600 || info.size > maxBytes) {
      const error = new Error(info.nlink !== 1 || (info.mode & 0o777) !== 0o600
        ? 'Voice file permissions are too open'
        : 'Voice file is too large');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    if (!current.toLowerCase().endsWith('.wav')) {
      const error = new Error('Voice path is unreadable');
      error.code = 'voice-phase5-rejected';
      throw error;
    }
    return current;
  }
  const error = new Error('Voice path is unreadable');
  error.code = 'voice-phase5-rejected';
  throw error;
}

export function ensureIsolatedClips(env = process.env) {
  if (!testing(env)) {
    const error = new Error('Refusing to create a voice directory outside an isolated test directory');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  const candidate = statePath(env);
  try {
    lstatSync(candidate);
    return inspectClip(candidate, env);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  walkUnlinked(dirname(candidate));
  mkdirSync(candidate, { mode: 0o700 });
  chmodSync(candidate, 0o700);
  return inspectClip(candidate, env);
}

export function authorizeClip(path, profile, env = process.env) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (typeof path !== 'string' || !path.toLowerCase().endsWith('.wav') || !clipPathAllowed(path, env)) return reject(denyPath);
  try {
    inspectClip(path, env);
  } catch {
    return reject(denyPath);
  }
  return { ok: true, kind: 'clip', quota: 'required', read: false };
}

export function authorizeRequest(request, profile, env = process.env) {
  if (!request || typeof request !== 'object' || Array.isArray(request)) return reject(denyTool);
  const tool = request.tool;
  if (typeof tool === 'string' && !['change', 'clip', 'talk_voice', 'voice'].includes(tool)) return authorizeTool(tool, profile);
  const kind = request.kind;
  const action = request.action;
  if (kind === 'clip' || tool === 'clip') return authorizeClip(request.path, profile, env);
  if (action === 'set' || kind === 'change' || tool === 'change') return authorizeChange(request, profile);
  if (['list', 'speak', 'status'].includes(action) || ['list', 'speak', 'voice'].includes(kind) || ['talk_voice', 'voice'].includes(tool)) {
    return authorizeVoice(request, profile);
  }
  if (tool) return authorizeTool(tool, profile);
  return reject(denyTool);
}

function pluginEntry(profile) {
  return profile?.plugins?.entries?.[plugin];
}

export function auditProfile(profile) {
  const errors = [];
  const fail = (reason) => errors.push(reason);
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) {
    return { ok: false, errors: ['Phase 5 profile is unreadable.'] };
  }
  if (!sameList(sortedKeys(profile), topKeys) || profile.version !== 1 || profile.phase !== 5 ||
      profile.baseline !== '2026.11.5' || profile.apply !== 'overlay-only' || profile.liveGateway !== 'do-not-restart') {
    fail('Phase 5 profile shape is not the voice contract.');
  }
  const entry = pluginEntry(profile);
  if (!sameList(sortedKeys(profile.plugins), ['entries']) || !sameList(sortedKeys(profile.plugins?.entries), [plugin]) ||
      !sameList(sortedKeys(entry), ['config', 'enabled', 'hooks']) || entry?.enabled !== true ||
      !sameList(sortedKeys(entry?.hooks), hookNames) || hookNames.some((hook) => entry.hooks[hook] !== false) ||
      !sameList(sortedKeys(entry?.config), [])) {
    fail('Phase 5 enables only the bundled talk-voice plugin, with an empty config and hooks off.');
  }
  const talk = profile.talk;
  if (!sameList(sortedKeys(talk), talkKeys) || talk?.provider !== 'system' ||
      !sameList(sortedKeys(talk?.providers), ['system']) || !sameList(sortedKeys(talk?.providers?.system), []) ||
      talk?.speechLocale !== 'en-US' || talk?.interruptOnSpeech !== false || talk?.consultThinkingLevel !== 'off' ||
      talk?.consultFastMode !== false || talk?.silenceTimeoutMs !== 700) {
    fail('Talk stays on the bundled system voice, with realtime and paid providers off.');
  }
  const talkText = JSON.stringify(talk ?? {});
  if (talkText.includes('realtime') || talkText.includes('apiKey') || talkText.includes('webrtc')) {
    fail('Talk must not select a realtime session, a paid provider, or a custom transport.');
  }
  const speech = profile.speech;
  if (!sameList(sortedKeys(speech), speechKeys) || speech?.plugin !== plugin || speech?.engine !== 'bundled' ||
      speech?.transport !== 'bundled' || speech?.provider !== 'system' || !sameList(speech?.providers, ['system']) ||
      speech?.paidProviders !== 'denied' || speech?.realtime !== false || speech?.outbound !== 'deny' ||
      speech?.messages !== 'deny' || speech?.model !== model || speech?.paidFallback !== false ||
      !sameList(speech?.fallbacks, []) || speech?.followSymlinks !== false || speech?.maxBytes !== maxBytes ||
      speech?.privatePaths !== 'denied' || !sameList(sortedKeys(speech?.permissions), ['directory', 'file']) ||
      speech.permissions.directory !== '0700' || speech.permissions.file !== '0600') {
    fail('Speech must stay on the bundled talk-voice plugin and refuse paid voice APIs.');
  }
  const changes = profile.changes;
  if (!sameList(sortedKeys(changes), changeKeys) || changes?.unapproved !== 'deny' ||
      changes?.ownerApproval !== 'explicit' || changes?.exactVoice !== true || changes?.freshApproval !== true ||
      changes?.approvalWindowSeconds !== 60 || changes?.draftTtlSeconds !== 900) {
    fail('Unapproved voice changes stay denied.');
  }
  if (!sameList(profile.capabilities, capabilities)) fail('Phase 5 capabilities are the bundled talk_voice tool.');
  if (!sameList(sortedKeys(profile.tools), ['deny']) || !sameList(profile.tools?.deny, deniedTools)) {
    fail('Voice tool denies must keep send, calls, and paid providers closed.');
  }
  const guards = profile.guards;
  if (!sameList(sortedKeys(guards), guardKeys) || guards?.quotaEvidence !== 'before-model' ||
      guards?.paidFallback !== false || guards?.continuity !== 'phase-0' || guards?.policy !== 'phase-3' ||
      guards?.privatePaths !== 'denied' || guards?.outbound !== 'deny' || guards?.realtime !== 'off' ||
      guards?.voiceChange !== 'approval') {
    fail('Quota evidence and the Phase 3 policy guard stay in front of voice.');
  }
  if (carriesCredential(JSON.stringify(profile))) fail('Phase 5 profile must not carry a credential or a custom voice engine.');
  if (!policyGuard()) fail('The Phase 3 policy guard is not closed.');
  for (const name of capabilities) {
    if (!authorizeTool(name, profile).ok) fail('The bundled talk-voice tool was rejected. The guard is inconsistent.');
  }
  for (const name of ['send', 'call', 'phone', 'paid-fallback', 'elevenlabs', 'xai', 'webrtc', 'realtime']) {
    if (authorizeTool(name, profile).ok) fail('A send, call, or paid voice tool was allowlisted.');
  }
  const listed = authorizeVoice({ action: 'list' }, profile);
  if (!listed.ok || listed.contacted !== false || listed.called !== false) {
    fail('A voice list was rejected or contacted a provider.');
  }
  const said = authorizeVoice({ action: 'speak', text: spoken }, profile);
  if (!said.ok || said.spoken !== false || said.sent !== false) {
    fail('A local speak was rejected or was performed by the preflight.');
  }
  return { ok: !errors.length, errors };
}

export function loadPhase5Profile(file = profilePath) {
  const parsed = JSON.parse(readFileSync(file, 'utf8'));
  const audit = auditProfile(parsed);
  if (!audit.ok) {
    const error = new Error(audit.errors[0] ?? 'Phase 5 profile was rejected.');
    error.code = 'voice-phase5-rejected';
    throw error;
  }
  return parsed;
}

export async function speakBehindQuota(complete, request, quota, now = Date.now()) {
  const profile = loadPhase5Profile();
  const decision = authorizeRequest(request, profile);
  if (!decision.ok) throw routeRejection(decision.reason);
  const evidence = assessQuotaEvidence(quota, now);
  if (!evidence.ok) throw routeRejection(evidence.reason);
  const modelRequest = {
    model: request?.model ?? model,
    profile: request?.profile ?? 'openai:jeff-pro',
    reasoning: request?.reasoning ?? 'low',
    fallbacks: Array.isArray(request?.fallbacks) ? request.fallbacks : [],
  };
  const approved = approveModelRequest(modelRequest, { quota: evidence.evidence, now });
  if (!approved.ok) throw routeRejection(approved.reason);
  if (decision.written === false || decision.action === 'list' || decision.action === 'status') return decision;
  return callModel(complete, request);
}

async function callModel(complete, request) {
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
  const profile = () => loadPhase5Profile();
  const emit = (decision) => {
    process.stdout.write(JSON.stringify(decision) + '\n');
    if (decision && decision.ok === false) process.exitCode = 2;
  };
  if (command === 'audit') {
    const audit = auditProfile(JSON.parse(readFileSync(argument || profilePath, 'utf8')));
    process.stdout.write(JSON.stringify(audit) + '\n');
    process.exitCode = audit.ok ? 0 : 2;
    return;
  }
  if (command === 'authorize') {
    emit(authorizeTool(argument, profile()));
    return;
  }
  if (command === 'voice') {
    emit(authorizeVoice(JSON.parse(argument || '{}'), profile()));
    return;
  }
  if (command === 'change') {
    emit(authorizeChange(JSON.parse(argument || '{}'), profile()));
    return;
  }
  if (command === 'clip') {
    emit(authorizeClip(argument, profile()));
    return;
  }
  if (command === 'overlap') {
    process.stdout.write(JSON.stringify({ overlap: overlapsHost(argument || '') }) + '\n');
    return;
  }
  if (command === 'guard') {
    process.stdout.write(JSON.stringify({ ok: policyGuard() }) + '\n');
    return;
  }
  if (command === 'path') {
    try {
      const target = statePath();
      process.stdout.write(JSON.stringify({ ok: true, path: target, writes: 0 }) + '\n');
    } catch (error) {
      process.stderr.write(JSON.stringify({ ok: false, error: error.message }) + '\n');
      process.exitCode = 2;
    }
    return;
  }
  process.stderr.write('Usage: node first-officer/voice_phase5.mjs audit|authorize|voice|change|clip|path\n');
  process.exitCode = 2;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
