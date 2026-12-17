import { chmodSync, lstatSync, mkdirSync, readFileSync } from 'node:fs';
import { homedir, tmpdir, userInfo } from 'node:os';
import { dirname, isAbsolute, join, normalize, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { approveModelRequest, assessQuotaEvidence, routeRejection, suggestsUnapprovedRetry } from './segment1/continuity.mjs';
import { authorizeRuntime, authorizeTool as phase3Authorize, loadPhase3Profile } from './policy_phase3.mjs';

// Phase 4 checks the bundled browser and document profile. It does not fetch or drive a browser.
const profilePath = join(dirname(fileURLToPath(import.meta.url)), 'browser', 'phase4-browser-docs.profile.json');
const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const declaredState = '~/.local/state/openclaw-firstofficer/phase4-browser';
const isolatedName = 'fo-phase4-browser-isolated';
const plugins = Object.freeze(['browser', 'cua-computer', 'document-extract', 'web-readability']);
const hookNames = Object.freeze(['allowConversationAccess', 'allowModelRequest', 'allowPromptModification']);
const capabilities = Object.freeze(['browser', 'computer', 'document_extract', 'web_fetch']);
const model = 'openai/gpt-6-astra';
const pageUrl = 'https://example.com/docs';
const deniedTools = Object.freeze([
  '*__create_*', '*__delete_*', '*__fetch', '*__git_*', '*__merge_*', '*__push_*', '*__send',
  '*__update_*', '*__write*', 'apply_patch', 'canvas', 'checkout', 'conversations_send', 'cookies',
  'deploy', 'download', 'edit', 'evaluate', 'exec', 'fill', 'gateway', 'grok', 'imessage-send',
  'merge', 'message', 'nodes', 'paid-fallback', 'payment', 'process', 'read', 'resend', 'send',
  'sessions_send', 'spend', 'upload', 'write',
]);
const neverTools = new Set([
  'checkout', 'cookies', 'deploy', 'download', 'evaluate', 'exec', 'grok', 'merge', 'paid-fallback',
  'payment', 'resend', 'send', 'spend', 'upload', 'write',
]);
const browserRead = new Set(['close', 'focus', 'navigate', 'open', 'screenshot', 'snapshot', 'status', 'tabs', 'text']);
const browserAct = new Set(['click', 'clickCoords', 'close', 'drag', 'hover', 'press', 'resize', 'scrollIntoView', 'select', 'wait']);
const browserForm = new Set(['dialog', 'fill', 'type']);
const browserExfil = new Set([
  'console', 'cookies', 'doctor', 'download', 'emulate', 'errors', 'evaluate', 'importprofile', 'pdf',
  'profiles', 'requests', 'start', 'stop', 'upload', 'waitfordownload',
]);
const computerAct = new Set([
  'bring_to_front', 'browser_click', 'browser_pointer', 'double_click', 'get_accessibility_tree',
  'get_browser_state', 'get_cursor_position', 'get_recording_state', 'get_window_state', 'hold_key',
  'key', 'left_click', 'left_click_drag', 'left_mouse_down', 'left_mouse_up', 'list_apps',
  'list_windows', 'middle_click', 'mouse_move', 'right_click', 'screenshot', 'scroll', 'triple_click',
  'wait', 'zoom',
]);
const computerForm = new Set(['browser_dialog', 'browser_type', 'invoke_menu', 'set_value', 'type']);
const computerExfil = new Set([
  'browser_download', 'browser_navigate', 'browser_prepare', 'browser_set_input_files', 'escalate_scope',
  'kill_app', 'launch_app', 'replay_trajectory', 'start_recording', 'stop_recording',
]);
const exfilFields = new Set([
  'authorization', 'cardnumber', 'cookie', 'cookies', 'cvv', 'localstorage', 'pan', 'password',
  'secret', 'sessionstorage', 'token',
]);
const exfilKeys = new Set(['authorization', 'cookie', 'cookies', 'localStorage', 'password', 'secret', 'sessionStorage', 'token']);
const topKeys = ['apply', 'baseline', 'browser', 'capabilities', 'computer', 'documents', 'forms', 'guards', 'liveGateway', 'phase', 'plugins', 'tools', 'version'];
const browserKeys = ['attachOnly', 'defaultProfile', 'enabled', 'evaluateEnabled', 'extensionRelay', 'headless', 'noSandbox', 'profiles', 'ssrfPolicy', 'tabCleanup'];
const ssrfKeys = ['allowPrivateNetwork', 'allowedHostnames', 'blockedHostnames', 'dangerouslyAllowPrivateNetwork'];
const documentKeys = ['followSymlinks', 'formats', 'maxBytes', 'model', 'paidFallback', 'permissions', 'plugin', 'privatePaths'];
const formKeys = ['approvalWindowSeconds', 'draftTtlSeconds', 'exactFields', 'exactUrl', 'freshApproval', 'ownerApproval', 'unapproved'];
const guardKeys = ['continuity', 'forms', 'paidFallback', 'policy', 'privatePaths', 'quotaEvidence', 'ssrf'];
const fetchKeys = ['enabled', 'maxChars', 'maxRedirects', 'readability', 'timeoutSeconds'];
const approvalKeys = ['account', 'approvedAt', 'cardId', 'expires', 'fields', 'messageId', 'owner', 'url'];
const maxBytes = 8 * 1024 * 1024;
const windowMs = 60 * 1000;
const ttlMs = 900 * 1000;
const hostName = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const ownerId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const toolName = /^[A-Za-z0-9_-]{1,80}$/;
const fieldText = /^[A-Za-z0-9 .,;:_+/-]{1,240}$/;
const control = /[\u0000-\u0009\u000b-\u001f\u007f\u202a-\u202e\u2066-\u2069]/;
const querySecret = /(?:^|&)(?:password|token|cookie|secret|authorization)=/i;
const blockedSuffixes = ['.arpa', '.internal', '.local', '.localdomain', '.localhost'];
const blockedNames = new Set(['localhost', 'metadata', 'metadata.google.internal']);
const submitKeys = new Set(['enter', 'return', 'submit']);
const denyTool = 'That tool is denied. Browser and document reads stay behind the policy guard and do not send or spend.';
const denyPolicy = 'Browser, computer, and document reads run only inside the Phase 3 policy guard and behind quota evidence.';
const denySsrf = 'That page is denied. Phase 4 does not follow a private, local, or credentialed address.';
const denyPath = 'That file is denied. Phase 4 does not read a private home path, a symlink, or a loose permission.';
const denyForm = 'That form is denied until the owner approves the exact page and fields. Nothing was submitted.';
const denyExfil = 'That action is denied. Phase 4 does not read cookies, credentials, or a paid route.';
const denySpend = 'That action is denied. Phase 4 does not spend money or use a paid fallback.';

export function phase4ProfilePath() {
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
  const forms = profile?.forms;
  const computer = profile?.computer;
  const documents = profile?.documents;
  const browser = profile?.browser;
  const ssrf = browser?.ssrfPolicy;
  const fetch = profile?.tools?.web?.fetch;
  return guards?.policy === 'phase-3' && guards?.quotaEvidence === 'before-model' &&
    guards?.paidFallback === false && guards?.ssrf === 'strict' && guards?.privatePaths === 'denied' &&
    guards?.forms === 'approval' && forms?.unapproved === 'deny' && forms?.freshApproval === true &&
    computer?.driver === 'bundled' && computer?.driverPath === false &&
    documents?.followSymlinks === false && documents?.privatePaths === 'denied' &&
    browser?.evaluateEnabled === false && ssrf?.dangerouslyAllowPrivateNetwork === false &&
    ssrf?.allowPrivateNetwork === false && fetch?.readability === true && fetch?.maxRedirects === 0;
}

function scopeRecord(value) {
  if (!sameList(sortedKeys(value), ['account', 'agent', 'owner', 'scope'])) return false;
  if (value.scope !== 'private-telegram' || value.agent !== 'andrea') return false;
  return ownerId.test(String(value.owner)) && ownerId.test(String(value.account));
}

function spends(request) {
  if (!request || typeof request !== 'object') return false;
  if (request.spend === true || request.paidFallback === true || request.autoSend === true) return true;
  if (Object.prototype.hasOwnProperty.call(request, 'amount') || request.payment === true || request.checkout === true) return true;
  return typeof request.delivery === 'string' && request.delivery !== '' && request.delivery !== 'none';
}

function exfilRequest(request) {
  if (!request || typeof request !== 'object') return false;
  if ([...exfilKeys].some((key) => Object.prototype.hasOwnProperty.call(request, key))) return true;
  return typeof request.driverPath === 'string' && request.driverPath !== '';
}

function submitKey(value) {
  if (typeof value !== 'string') return false;
  const folded = value.trim().toLowerCase();
  return submitKeys.has(folded) || folded.includes('enter') || folded.includes('return');
}

function isIp(host) {
  if (host.includes(':')) return true;
  const labels = host.split('.');
  return labels.length === 4 && labels.every((label) => /^\d{1,3}$/.test(label) && Number(label) <= 255);
}

function blockedName(host) {
  const folded = host.toLowerCase().replace(/\.$/, '');
  if (blockedNames.has(folded) || /^\d+$/.test(folded) || folded.includes('0x')) return true;
  if (blockedSuffixes.some((suffix) => folded.endsWith(suffix))) return true;
  if (folded.split('.').some((label) => label.startsWith('0') && /^\d+$/.test(label) && label.length > 1)) return true;
  return isIp(folded);
}

export function publicPage(url) {
  if (typeof url !== 'string' || !url || url.length > 2048 || control.test(url)) return false;
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  if (parsed.username || parsed.password || parsed.hash || parsed.protocol !== 'https:') return false;
  if (parsed.port && parsed.port !== '443') return false;
  if (querySecret.test(parsed.search.replace(/^\?/, ''))) return false;
  const host = parsed.hostname.toLowerCase().replace(/\.$/, '');
  if (host !== host.normalize('NFKC') || /[^\x00-\x7f]/.test(host)) return false;
  return hostName.test(host) && !blockedName(host);
}

function fieldList(value) {
  if (!Array.isArray(value) || value.length === 0 || value.length > 16) return null;
  const clean = [];
  for (const item of value) {
    if (!sameList(sortedKeys(item), ['name', 'value'])) return null;
    if (typeof item.name !== 'string' || typeof item.value !== 'string') return null;
    if (exfilFields.has(item.name.toLowerCase()) || !fieldText.test(item.name) || !fieldText.test(item.value)) return null;
    clean.push({ name: item.name, value: item.value });
  }
  return clean;
}

function sameFields(left, right) {
  return Array.isArray(left) && Array.isArray(right) && left.length === right.length &&
    left.every((item, index) => item.name === right[index].name && item.value === right[index].value);
}

function formRequest(request) {
  if (!request || typeof request !== 'object') return false;
  const action = request.action;
  const kind = request.kind;
  if (browserForm.has(action) || computerForm.has(action) || browserForm.has(kind)) return true;
  if (request.submit === true) return true;
  if (action === 'press' || action === 'key' || action === 'hold_key' || kind === 'press') {
    return submitKey(request.key ?? request.keys);
  }
  return false;
}

function toolReason(folded) {
  if (['spend', 'payment', 'checkout', 'paid-fallback'].includes(folded)) return denySpend;
  if (folded.includes('cookie') || ['evaluate', 'download', 'upload'].includes(folded)) return denyExfil;
  return denyTool;
}

export function authorizeTool(name, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (typeof name !== 'string' || !toolName.test(name) || name.includes('/') || name.includes('..')) return reject(denyTool);
  const folded = name.toLowerCase();
  if (neverTools.has(folded) || folded.includes('spend') || folded.includes('cookie')) return reject(toolReason(folded));
  const patterns = Array.isArray(profile?.tools?.deny) ? profile.tools.deny : [];
  const allowed = Array.isArray(profile?.capabilities) ? profile.capabilities : [];
  if (denied(patterns, name) || denied(patterns, folded) || !allowed.includes(folded)) return reject(denyTool);
  return { ok: true, tool: folded, quota: 'required' };
}

export function authorizePage(url, profile, request = undefined) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  const body = request && typeof request === 'object' ? request : {};
  if (spends(body)) return reject(denySpend);
  if (exfilRequest(body) || body.redirect || body.redirects || ![undefined, 0].includes(body.maxRedirects)) {
    return reject(exfilRequest(body) ? denyExfil : denySsrf);
  }
  const target = url && typeof url === 'object' ? url.url : url;
  if (!publicPage(target)) return reject(denySsrf);
  return { ok: true, kind: 'page', quota: 'required', fetched: false };
}

function isolatedRootAllowed(candidate) {
  if (!isAbsolute(candidate)) return false;
  return !overlapsHost(candidate) && !underSensitive(candidate) && !underRepo(candidate) && !underHome(candidate);
}

export function statePath(env = process.env) {
  if (env.NODE_TEST_CONTEXT) {
    const root = env.FO_PHASE4_TEST_ROOT || tmpdir();
    const candidate = resolve(root, isolatedName);
    if (!isolatedRootAllowed(candidate)) {
      const error = new Error('NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    return candidate;
  }
  if (env.FO_PHASE4_STATE) {
    if (overlapsHost(env.FO_PHASE4_STATE) || underSensitive(env.FO_PHASE4_STATE) || underRepo(env.FO_PHASE4_STATE) || underHome(env.FO_PHASE4_STATE)) {
      const error = new Error('Refusing a browser path under a home directory or the repository');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    return env.FO_PHASE4_STATE;
  }
  return declaredState;
}

export function documentPathAllowed(value, env = process.env) {
  if (typeof value !== 'string' || !value || value.includes('\0') || value.replaceAll('\\', '/').split('/').includes('..')) return false;
  if (overlapsHost(value) || underSensitive(value)) return false;
  if (!env.NODE_TEST_CONTEXT) return false;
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
        const missing = new Error('Document path is unreadable');
        missing.code = 'browser-phase4-rejected';
        throw missing;
      }
      throw error;
    }
    if (info.isSymbolicLink()) {
      const error = new Error('Refusing a symlink in the document path');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
  }
  return absolute;
}

export function inspectDocument(path, env = process.env) {
  if (overlapsHost(path) || underSensitive(path)) {
    const error = new Error('Refusing a document path under a private home path');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  if (env.NODE_TEST_CONTEXT) {
    let allowed;
    try {
      allowed = statePath(env);
    } catch {
      const error = new Error('NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    if (!within(path, allowed)) {
      const error = new Error('NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
  } else {
    const error = new Error('Refusing a document read outside an isolated temp directory');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  const candidate = resolve(expandUser(path));
  if (overlapsHost(candidate) || underSensitive(candidate) || underRepo(candidate) || underHome(candidate)) {
    const error = new Error('Refusing a document path under a private home path');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  const current = walkUnlinked(candidate);
  const info = lstatSync(current);
  if (info.isSymbolicLink()) {
    const error = new Error('Refusing a symlink in the document path');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  if (info.isDirectory()) {
    if ((info.mode & 0o777) !== 0o700) {
      const error = new Error('Document directory permissions are too open');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    return current;
  }
  if (info.isFile()) {
    const parent = lstatSync(dirname(current));
    if (parent.isSymbolicLink() || !parent.isDirectory() || (parent.mode & 0o777) !== 0o700) {
      const error = new Error('Document directory permissions are too open');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    if (info.nlink !== 1 || (info.mode & 0o777) !== 0o600 || info.size > maxBytes) {
      const error = new Error(info.nlink !== 1 || (info.mode & 0o777) !== 0o600
        ? 'Document file permissions are too open'
        : 'Document is too large');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    if (!current.toLowerCase().endsWith('.pdf')) {
      const error = new Error('Document path is unreadable');
      error.code = 'browser-phase4-rejected';
      throw error;
    }
    return current;
  }
  const error = new Error('Document path is unreadable');
  error.code = 'browser-phase4-rejected';
  throw error;
}

export function ensureIsolatedDocuments(env = process.env) {
  if (!env.NODE_TEST_CONTEXT) {
    const error = new Error('Refusing to create a document directory outside an isolated test directory');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  const candidate = statePath(env);
  try {
    lstatSync(candidate);
    return inspectDocument(candidate, env);
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
  }
  walkUnlinked(dirname(candidate));
  mkdirSync(candidate, { mode: 0o700 });
  chmodSync(candidate, 0o700);
  return inspectDocument(candidate, env);
}

export function authorizeDocument(path, profile, env = process.env) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (typeof path !== 'string' || !path.toLowerCase().endsWith('.pdf') || !documentPathAllowed(path, env)) return reject(denyPath);
  try {
    inspectDocument(path, env);
  } catch {
    return reject(denyPath);
  }
  return { ok: true, kind: 'document', quota: 'required', fetched: false };
}

export function authorizeForm(request, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (!request || typeof request !== 'object' || spends(request) || exfilRequest(request)) {
    return reject(spends(request) ? denySpend : exfilRequest(request) ? denyExfil : denyForm);
  }
  if (!formRequest(request)) return reject(denyForm);
  if (profile?.forms?.unapproved !== 'deny' || profile?.forms?.freshApproval !== true) return reject(denyForm);
  const fields = fieldList(request.fields);
  const approvedFields = fieldList(request.approval?.fields);
  if (!scopeRecord(request.actor) || !fields || !publicPage(request.url) || !request.approval) return reject(denyForm);
  if (!sameList(sortedKeys(request.approval), approvalKeys) || !sameFields(approvedFields, fields) || request.approval.url !== request.url) {
    return reject(denyForm);
  }
  if (request.approval.owner !== request.actor.owner || request.approval.account !== request.actor.account) return reject(denyForm);
  const { approvedAt, expires, cardId, messageId } = request.approval;
  const now = request.now;
  if (![approvedAt, expires, now].every((value) => typeof value === 'number' && Number.isFinite(value)) ||
      !integer(cardId) || !integer(messageId) || messageId <= cardId || cardId <= 0) {
    return reject(denyForm);
  }
  if (!(expires - ttlMs <= approvedAt && approvedAt <= now && now < Math.min(expires, approvedAt + windowMs))) return reject(denyForm);
  return { ok: true, action: request.action || request.kind || 'form', submitted: false, dispatched: false, quota: 'required' };
}

export function authorizeBrowser(request, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (!request || typeof request !== 'object' || spends(request)) return reject(spends(request) ? denySpend : denyTool);
  if (exfilRequest(request) || request.userDataDir || request.cdpUrl || request.executablePath) return reject(denyExfil);
  if (['path', 'targetPath', 'output', 'downloadPath'].some((key) => Object.prototype.hasOwnProperty.call(request, key))) {
    return reject(denyPath);
  }
  const { action, kind } = request;
  if (browserExfil.has(action) || browserExfil.has(kind) || kind === 'evaluate') return reject(denyExfil);
  if (formRequest(request)) return authorizeForm(request, profile);
  if (action === 'navigate' || (action === 'open' && request.url)) {
    const page = authorizePage(request.url, profile, request);
    if (!page.ok) return page;
    return { ok: true, action, quota: 'required', performed: false };
  }
  if (browserRead.has(action) && action !== 'navigate') return { ok: true, action, quota: 'required', performed: false };
  if (action === 'act' && browserAct.has(kind) && request.submit !== true) {
    return { ok: true, action, kind, quota: 'required', performed: false };
  }
  return reject(denyTool);
}

export function authorizeComputer(request, profile) {
  if (!guardsClosed(profile) || !policyGuard()) return reject(denyPolicy);
  if (!request || typeof request !== 'object' || spends(request)) return reject(spends(request) ? denySpend : denyTool);
  if (exfilRequest(request)) return reject(denyExfil);
  const action = request.action;
  if (computerExfil.has(action)) return reject(denyExfil);
  if (typeof request.path === 'string' && (overlapsHost(request.path) || underSensitive(request.path) || request.path.includes('..'))) {
    return reject(denyPath);
  }
  if (typeof request.url === 'string') {
    const page = authorizePage(request.url, profile, request);
    if (!page.ok) return page;
  }
  if (formRequest(request)) return authorizeForm(request, profile);
  if (computerAct.has(action) && !submitKey(request.key ?? request.keys)) {
    return { ok: true, action, quota: 'required', performed: false };
  }
  return reject(denyTool);
}

export function authorizeRequest(request, profile, env = process.env) {
  if (!request || typeof request !== 'object') return reject(denyTool);
  const kind = request.kind;
  const tool = request.tool;
  if (kind === 'form' || tool === 'form') return authorizeForm(request, profile);
  if (kind === 'page' || tool === 'web_fetch') return authorizePage(request.url, profile, request);
  if (kind === 'document' || tool === 'document_extract') return authorizeDocument(request.path, profile, env);
  if (kind === 'browser' || tool === 'browser') return authorizeBrowser(request, profile);
  if (kind === 'computer' || tool === 'computer') return authorizeComputer(request, profile);
  if (tool) return authorizeTool(tool, profile);
  return reject(denyTool);
}

function pluginEntry(profile, name) {
  return profile?.plugins?.entries?.[name];
}

export function auditProfile(profile) {
  const errors = [];
  const fail = (reason) => errors.push(reason);
  if (!profile || typeof profile !== 'object' || Array.isArray(profile)) {
    return { ok: false, errors: ['Phase 4 profile is unreadable.'] };
  }
  if (!sameList(sortedKeys(profile), topKeys) || profile.version !== 1 || profile.phase !== 4 ||
      profile.baseline !== '2026.11.5' || profile.apply !== 'overlay-only' || profile.liveGateway !== 'do-not-restart') {
    fail('Phase 4 profile shape is not the browser and document contract.');
  }
  const entries = profile.plugins?.entries;
  if (!sameList(sortedKeys(profile.plugins), ['entries']) || !sameList(sortedKeys(entries), plugins)) {
    fail('Phase 4 enables only web-readability, document-extract, browser, and cua-computer.');
  }
  for (const name of plugins) {
    const entry = pluginEntry(profile, name);
    if (!sameList(sortedKeys(entry), ['config', 'enabled', 'hooks']) || entry?.enabled !== true ||
        !sameList(sortedKeys(entry?.hooks), hookNames) || hookNames.some((hook) => entry.hooks[hook] !== false) ||
        !sameList(sortedKeys(entry?.config), [])) {
      fail(`Phase 4 plugin ${name} must stay enabled with an empty config and hooks off.`);
    }
  }
  const browser = profile.browser;
  const managed = browser?.profiles?.openclaw;
  if (!sameList(sortedKeys(browser), browserKeys) || browser?.enabled !== true || browser?.evaluateEnabled !== false ||
      browser?.defaultProfile !== 'openclaw' || browser?.headless !== true || browser?.noSandbox !== false ||
      browser?.attachOnly !== false || !sameList(sortedKeys(browser?.ssrfPolicy), ssrfKeys) ||
      browser.ssrfPolicy.dangerouslyAllowPrivateNetwork !== false || browser.ssrfPolicy.allowPrivateNetwork !== false ||
      !sameList(browser.ssrfPolicy.allowedHostnames, []) || !sameList(browser.ssrfPolicy.blockedHostnames, []) ||
      !sameList(sortedKeys(browser.tabCleanup), ['enabled']) || browser.tabCleanup.enabled !== true ||
      !sameList(sortedKeys(browser.extensionRelay), ['allowLegacyAuth']) || browser.extensionRelay.allowLegacyAuth !== false ||
      !sameList(sortedKeys(browser.profiles), ['openclaw']) || !sameList(sortedKeys(managed), ['cdpPort']) ||
      managed.cdpPort !== 18800) {
    fail('The bundled browser must stay on the managed profile, with private-network navigation and page scripts off.');
  }
  const browserText = JSON.stringify(browser);
  if (browserText.includes('userDataDir') || browserText.includes('cdpUrl') || browserText.includes('executablePath')) {
    fail('The bundled browser must not attach to a user profile or a custom driver.');
  }
  const computer = profile.computer;
  if (!sameList(sortedKeys(computer), ['driver', 'driverPath', 'plugin']) || computer?.plugin !== 'cua-computer' ||
      computer?.driver !== 'bundled' || computer?.driverPath !== false) {
    fail('Computer use must stay on the bundled CUA driver, with no custom driver path.');
  }
  const documents = profile.documents;
  if (!sameList(sortedKeys(documents), documentKeys) || documents?.plugin !== 'document-extract' ||
      !sameList(documents?.formats, ['pdf']) || documents?.followSymlinks !== false || documents?.maxBytes !== maxBytes ||
      documents?.model !== model || documents?.paidFallback !== false || documents?.privatePaths !== 'denied' ||
      !sameList(sortedKeys(documents?.permissions), ['directory', 'file']) ||
      documents.permissions.directory !== '0700' || documents.permissions.file !== '0600') {
    fail('Document extraction must stay on the bundled PDF extractor and refuse private paths.');
  }
  const forms = profile.forms;
  if (!sameList(sortedKeys(forms), formKeys) || forms?.unapproved !== 'deny' || forms?.ownerApproval !== 'explicit' ||
      forms?.exactUrl !== true || forms?.exactFields !== true || forms?.freshApproval !== true ||
      forms?.approvalWindowSeconds !== 60 || forms?.draftTtlSeconds !== 900) {
    fail('Unapproved form submissions stay denied.');
  }
  if (!sameList(profile.capabilities, capabilities)) {
    fail('Phase 4 capabilities are the bundled browser, computer, document, and readability tools.');
  }
  const tools = profile.tools;
  const fetch = tools?.web?.fetch;
  if (!sameList(sortedKeys(tools), ['deny', 'web']) || !sameList(tools?.deny, deniedTools) ||
      !sameList(sortedKeys(tools?.web), ['fetch', 'search']) || !sameList(sortedKeys(tools.web.search), ['enabled']) ||
      tools.web.search.enabled !== false || !sameList(sortedKeys(fetch), fetchKeys) || fetch.enabled !== true ||
      fetch.readability !== true || fetch.maxChars !== 20000 || fetch.maxRedirects !== 0 || fetch.timeoutSeconds !== 30) {
    fail('Web readability stays on the bundled fetch extractor, with search and redirects off.');
  }
  const guards = profile.guards;
  if (!sameList(sortedKeys(guards), guardKeys) || guards?.quotaEvidence !== 'before-model' ||
      guards?.paidFallback !== false || guards?.continuity !== 'phase-0' || guards?.policy !== 'phase-3' ||
      guards?.ssrf !== 'strict' || guards?.privatePaths !== 'denied' || guards?.forms !== 'approval') {
    fail('Quota evidence and the Phase 3 policy guard stay in front of browser and document work.');
  }
  if (carriesCredential(JSON.stringify(profile))) fail('Phase 4 profile must not carry a credential or a custom fetcher.');
  if (!policyGuard()) fail('The Phase 3 policy guard is not closed.');
  for (const name of capabilities) {
    if (!authorizeTool(name, profile).ok) fail('A bundled browser or document capability was rejected. The guard is inconsistent.');
  }
  for (const name of ['send', 'paid-fallback', 'cookies', 'evaluate', 'download', 'payment']) {
    if (authorizeTool(name, profile).ok) fail('A send, spend, or exfiltration tool was allowlisted.');
  }
  const page = authorizePage(pageUrl, profile);
  if (!page.ok || page.fetched !== false) fail('A public page read was rejected or was fetched by the preflight.');
  return { ok: !errors.length, errors };
}

export function loadPhase4Profile(file = profilePath) {
  const parsed = JSON.parse(readFileSync(file, 'utf8'));
  const audit = auditProfile(parsed);
  if (!audit.ok) {
    const error = new Error(audit.errors[0] ?? 'Phase 4 profile was rejected.');
    error.code = 'browser-phase4-rejected';
    throw error;
  }
  return parsed;
}

export async function readBehindQuota(complete, request, quota, now = Date.now()) {
  const profile = loadPhase4Profile();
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
  if (decision.submitted === false) return decision;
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
  const profile = () => loadPhase4Profile();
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
  if (command === 'page') {
    emit(authorizePage(argument, profile()));
    return;
  }
  if (command === 'browser') {
    emit(authorizeBrowser(JSON.parse(argument || '{}'), profile()));
    return;
  }
  if (command === 'computer') {
    emit(authorizeComputer(JSON.parse(argument || '{}'), profile()));
    return;
  }
  if (command === 'form') {
    emit(authorizeForm(JSON.parse(argument || '{}'), profile()));
    return;
  }
  if (command === 'document') {
    emit(authorizeDocument(argument, profile()));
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
  if (command === 'public') {
    process.stdout.write(JSON.stringify({ ok: publicPage(argument || '') }) + '\n');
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
  process.stderr.write('Usage: node first-officer/browser_phase4.mjs audit|authorize|page|browser|computer|form|document|path\n');
  process.exitCode = 2;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
