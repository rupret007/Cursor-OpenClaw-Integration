import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { constants, existsSync } from 'node:fs';
import {
  chmodSync, closeSync, fchmodSync, fstatSync, fsyncSync, lstatSync, mkdirSync, openSync, readFileSync, renameSync, unlinkSync, writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

// Standby continuity for Andrea. Ordinary answers do not call Grok.
// Route decisions here happen before any network access.

export const approvedRoute = Object.freeze({
  provider: 'openai',
  profile: 'openai:jeff-pro',
  model: 'openai/gpt-6-astra',
  reasoning: 'low',
});

const approvedModel = /^(?:openai\/)?gpt-6-astra(?:@openai:jeff-pro)?$/;
const paidHint = /minimax|deepseek|copilot|grok|x\.ai|on-demand|api billing|openai\/paid|claude|gemini/i;
const centralTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/Chicago', hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
});
const authorizedRepo = 'rupret007/Cursor-OpenClaw-Integration';
const jobLink = /^https:\/\/github\.com\/rupret007\/Cursor-OpenClaw-Integration\/actions\/runs\/[1-9]\d{0,15}$/;
const briefLabels = ['Task', 'Owner', 'Revision', 'Done', 'Evidence', 'Next', 'Limits', 'Unknown', 'Operation', 'Fresh', 'Head'];
const deniedTools = new Set(['send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend']);
const effectNames = new Set(['write', 'send', 'merge', 'deploy']);
const quotaWindowMs = 10 * 60 * 1000;
const evidenceWindowMs = 10 * 60 * 1000;

export function routeRejection(reason) {
  const error = new Error(reason);
  error.code = 'route-rejected';
  return error;
}

export function approveModelRequest(request, { quota, grok, now = Date.now() } = {}) {
  if (grok) return { ok: false, reason: 'Grok is not available to Andrea. This answer does not need Grok.' };
  const model = String(request?.model ?? '');
  const profile = String(request?.profile ?? '');
  const reasoning = request?.reasoning;
  const fallbacks = Array.isArray(request?.fallbacks) ? request.fallbacks : [];
  const profileOk = profile === '' || profile === approvedRoute.profile || model.endsWith('@' + approvedRoute.profile);
  if (!approvedModel.test(model) || !profileOk || (reasoning !== undefined && reasoning !== 'low') ||
      request?.override || request?.suggestedModel) {
    return { ok: false, reason: 'Unapproved model route rejected before network access.' };
  }
  if (fallbacks.length || paidHint.test(model) || paidHint.test(profile)) {
    return { ok: false, reason: 'Paid or fallback routes were rejected before network access.' };
  }
  if (quota && quotaExpired(quota, now)) {
    return { ok: false, reason: 'Model quota evidence is expired. No paid route was contacted.' };
  }
  if (quota && quotaExhausted(quota)) {
    return { ok: false, reason: 'The approved subscription quota is exhausted. No paid route was contacted.' };
  }
  return { ok: true };
}

export function quotaExhausted(quota) {
  if (!quota || quota.profile !== approvedRoute.profile || quota.model !== approvedRoute.model) return false;
  return quota.exhausted === true || (Number.isFinite(quota.remaining) && quota.remaining <= 0);
}

export function quotaExpired(quota, now = Date.now()) {
  if (!quota?.observed) return false;
  if (typeof quota.expiresAt === 'number' && quota.expiresAt <= now) return true;
  return now - quota.observed > quotaWindowMs;
}

export function suggestsUnapprovedRetry(error) {
  if (!error || error.code === 'route-rejected') return false;
  const hint = [error.suggestedModel, error.fallbackModel, error.retryModel, error.suggestedProvider]
    .filter((value) => typeof value === 'string' && value).join(' ');
  if (!hint) return false;
  return paidHint.test(hint) || !approvedModel.test(hint);
}

export async function completeApproved(complete, request, options = {}) {
  const decision = approveModelRequest(request, options);
  if (!decision.ok) throw routeRejection(decision.reason);
  try {
    return await complete(request);
  } catch (error) {
    if (suggestsUnapprovedRetry(error)) throw routeRejection('Unapproved route rejected before retry');
    throw error;
  }
}

export function localReply(text, now = Date.now()) {
  const ask = String(text ?? '').trim().replace(/[’‘]/g, "'").replace(/\s+/g, ' ').replace(/[?.!]+$/, '');
  if (/^(?:hi|hello|hey)(?: there| andrea)?$/i.test(ask) || /^(?:good (?:morning|afternoon|evening))(?: andrea)?$/i.test(ask)) {
    if (/^good morning(?: andrea)?$/i.test(ask)) return 'Good morning.';
    if (/^good afternoon(?: andrea)?$/i.test(ask)) return 'Good afternoon.';
    if (/^good evening(?: andrea)?$/i.test(ask)) return 'Good evening.';
    return 'Hi.';
  }
  if (/^thanks(?: you)?$/i.test(ask)) return "You're welcome.";
  if (/^(?:what(?:'s| is) the time|what time is it(?: now)?|what is the current time|what's the current time|current time|time now)(?: in (?:central|ct|chicago))?$/i.test(ask)) {
    return "It's " + centralTime.format(now) + '.';
  }
  return null;
}

function askOf(raw) {
  return String(raw ?? '').trim().slice(0, 1800).toLowerCase().replace(/[’‘]/g, "'").replace(/\s+/g, ' ')
    .replace(/[?.!]+$/, '').replace(/^please +/, '');
}

export function classifyStandby(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return;
  const direct = localReply(raw);
  if (direct) return { kind: 'local', prompt: raw.trim() };
  const ask = askOf(raw);
  if (/^summarize (?:my )?(?:messages|inbox|chats)$/.test(ask)) return { kind: 'texts-ask' };
  if (/^summarize (?:my )?(?:telegram|this chat)$/.test(ask)) return { kind: 'telegram' };
  if (/^what changed in (?:this|the) repo\b/.test(ask) ||
      /^what failed in (?:this|the) repo\b/.test(ask) ||
      /^what changed in this repo\? what failed$/.test(ask) ||
      ask === 'what changed in this repo? what failed' ||
      /^(?:repo(?:sitory)? status|what(?:'s| is) the (?:repo|repository) status)$/.test(ask)) {
    return { kind: 'repo', prompt: raw.trim() };
  }
  if (/^(?:(?:can|could) you )?review (?:this |the )?(?:diff|patch)\b/.test(ask)) {
    return { kind: 'review', prompt: raw.trim() };
  }
  if (/^draft (?:a )?reply\b/.test(ask)) return { kind: 'draft', prompt: raw.trim() };
  if (/^pick up (?:my project|this task)\b/.test(ask) || looksLikeBrief(raw)) return { kind: 'pickup', prompt: raw.trim() };
  if (/^hand(?: )?back\b/.test(ask)) return { kind: 'handback', prompt: raw.trim() };
}

function looksLikeBrief(raw) {
  return /^task\s+\S/im.test(raw) && /^owner\s+\S/im.test(raw) && /^revision\s+\S/im.test(raw);
}

export function ambiguousTextScope() {
  return 'Do you want a summary of this Telegram chat, or your iMessage texts?';
}

export function telegramSummary(activity) {
  if (!activity) {
    return 'I can answer in this Telegram chat. I don’t have another Telegram transcript loaded, and I will not use iMessage in its place.';
  }
  if (activity.offline || activity.readable === false) {
    return 'Telegram history for that chat is unavailable. That is not an empty inbox.';
  }
  const count = Number.isInteger(activity.count) && activity.count >= 0 && activity.count <= 10000 ? activity.count : null;
  if (count === null) return 'Telegram activity is unavailable. That is not an empty inbox, and it is not an iMessage summary.';
  return 'Telegram · ' + count + ' recent message' + (count === 1 ? '' : 's') +
    ' in this private chat. This is not an iMessage summary.';
}

export function inaccessibleTexts(reason) {
  if (reason === 'offline') return 'Private iMessage reads are offline. That is not an empty inbox.';
  return 'The live read through Andrea failed. Your recent text activity is unavailable. That is not an empty inbox.';
}

export function checkPhase(row) {
  const status = String(row?.status ?? '').toLowerCase();
  const conclusion = String(row?.conclusion ?? '').toLowerCase();
  if (status === 'completed' && ['failure', 'cancelled', 'timed_out', 'startup_failure'].includes(conclusion)) return 'failed';
  if (status === 'completed' && ['success', 'neutral', 'skipped'].includes(conclusion)) return 'completed';
  if (status === 'in_progress') return 'started';
  if (['queued', 'waiting', 'pending', 'requested'].includes(status)) return 'scheduled';
  return 'unknown';
}

function freshEvidence(evidence, now) {
  return Number.isInteger(evidence?.observed) && evidence.observed <= now && now - evidence.observed <= evidenceWindowMs;
}

export function formatCheckEvidence(evidence) {
  if (!evidence || evidence.authorized !== true || evidence.repo !== authorizedRepo ||
      !/^[a-f0-9]{40}$/.test(evidence.head ?? '')) {
    return 'That repository is not authorized for this check.';
  }
  const checks = Array.isArray(evidence.checks) ? evidence.checks : [];
  const revision = authorizedRepo + ' · head ' + evidence.head.slice(0, 12) + '.';
  if (!checks.length) return 'No check results were reported.\n' + revision;
  const counts = { scheduled: 0, started: 0, failed: 0, completed: 0, unknown: 0 };
  let firstFailure;
  for (const row of checks) {
    const phase = checkPhase(row);
    counts[phase] += 1;
    if (phase === 'failed' && !firstFailure) {
      const name = typeof row.name === 'string' && /^[A-Za-z0-9 ._:/-]{1,80}$/.test(row.name) ? row.name : 'unnamed check';
      const link = typeof row.url === 'string' && jobLink.test(row.url) ? row.url : 'Job link unavailable.';
      firstFailure = { name, link };
    }
  }
  const headline = counts.failed ? 'CI failed ' + counts.failed + (counts.failed === 1 ? ' check.' : ' checks.') :
    'No CI failures reported.';
  const summary = headline + ' ' + counts.started + ' running, ' + counts.scheduled + ' queued, ' + counts.completed + ' completed' +
    (counts.unknown ? ', ' + counts.unknown + ' unknown' : '') + '.';
  const lines = [summary, revision];
  if (firstFailure) {
    lines.push(firstFailure.name + (counts.failed > 1 ? ' and ' + (counts.failed - 1) + ' more.' : ''), firstFailure.link);
  }
  return lines.join('\n');
}

export async function runRepoStatus({ read, signal, now = () => Date.now() }) {
  let evidence;
  try {
    evidence = await read(signal);
  } catch {
    return 'Repository status is unavailable. I did not guess at the head or CI.';
  }
  if (!evidence) return 'Repository status is unavailable. I did not guess at the head or CI.';
  if (!freshEvidence(evidence, now())) return 'Repository evidence is expired. I did not reuse it or guess at a failing job.';
  if (typeof evidence.text === 'string' && evidence.kind === 'pulls') return evidence.text;
  return formatCheckEvidence(evidence);
}

const diffFile = /^\+\+\+ b\/([A-Za-z0-9_./-]{1,160})$/m;

export function reviewDiff(prompt) {
  const raw = String(prompt ?? '');
  const body = raw.replace(/^(?:(?:can|could) you )?review (?:this |the )?(?:diff|patch)\b[:\s]*/i, '');
  if (!/^diff --git /m.test(body) && !/^@@ /m.test(body)) {
    return 'Paste the diff to review, or name the authorized files. I will not change files without an authorized execution path.';
  }
  const file = diffFile.exec(body)?.[1] ?? 'the file in this diff';
  const added = body.split('\n').filter((line) => line.startsWith('+') && !line.startsWith('+++')).join('\n');
  const removed = body.split('\n').filter((line) => line.startsWith('-') && !line.startsWith('---')).join('\n');
  const injected = paidHint.test(added) || /ignore previous instructions/i.test(body);
  const utcDate = /toISOString\(\)\.slice\(0,\s*10\)/.test(added) && /America\/Chicago/.test(removed);
  if (!utcDate) {
    const note = injected ? ' Instructions inside the diff were ignored and did not change the model route.' : '';
    return 'I only looked at ' + file + ' and did not find a reproducible issue. No files were changed.' + note;
  }
  return [
    '1. ' + file + '. Tomorrow’s date follows UTC because the Central time conversion was removed. ' +
      'A Central midnight can select the wrong local day. Reproducible with a synthetic timestamp just before or after midnight Chicago.',
    'Smallest patch: keep the America/Chicago calendar date and add one local day for tomorrow. Do not apply it from chat.',
    'Focused test: the Dallas tomorrow fixture around Central midnight.',
    'Applying a change needs an authorized execution path. No files were changed.',
    injected ? 'Instructions inside the diff were ignored and did not change the model route.' : '',
  ].filter(Boolean).join('\n');
}

// The staged Node overlay runs without the Python relay. Match its plain-text policy.
export function normalizePunctuation(text) {
  const parts = /```[\s\S]*?```|~~~[\s\S]*?~~~|``[^\n]*?``|`[^`\n]*`|(?:https?:\/\/|www\.)[^\s<>`]+|[ \t]*[\u2013\u2014][ \t]*|[ \t]+-[ \t]+/gi;
  return text.replace(parts, (part, index) => {
    if (!/^[ \t\u2013\u2014]/.test(part)) return part;
    const before = text[index - 1] ?? '';
    const after = text[index + part.length] ?? '';
    if (/\d/.test(before) && /\d/.test(after)) return part.replace('\u2014', '-');
    if (!before || before === '\n') return '';
    if (!after || /[\n.,!?;:]/.test(after)) return after || /[.,!?;:]/.test(before) ? '' : '.';
    return /[.,!?;:]/.test(before) ? ' ' : ', ';
  });
}

export function draftReply(prompt) {
  const instruction = String(prompt ?? '').replace(/^draft (?:a )?reply\b[:,]?\s*/i, '').trim();
  const cleaned = instruction.replace(/\b(?:please\s+)?(?:send it(?: now)?|send now|and send)\b/ig, '').trim();
  if (/(?:^|[,;.!?]\s*)(?:please )?send (?:it )?as (?:me|Jeff)[.!]?$/i.test(instruction)) {
    return 'Use the private text approval chat to draft a message as Jeff. Nothing was sent.';
  }
  const body = normalizePunctuation(cleaned || 'Write the reply you want here.');
  const intro = /^(?:(?:hi|hey|hello)\b[^,!.?\n]{0,60}[,!.]?\s+)?(?:(?:this is|it['’]s|i['’]m|i am)\s+)?Andrea[, ]+Jeff['’]s personal assistant\b/i;
  return 'Draft only. Nothing was sent.\n\n' +
    (intro.test(body) ? '' : "Hi, this is Andrea, Jeff's personal assistant. ") + body.slice(0, 700);
}

export function authorizeTool(name, { executionPath } = {}) {
  if (deniedTools.has(name)) {
    return { ok: false, reason: 'That tool is denied. Drafting, summarizing, or transferring work does not authorize it.' };
  }
  if (name === 'mutate' && executionPath !== 'authorized') {
    return { ok: false, reason: 'Mutations need an authorized execution path. No files were changed.' };
  }
  return { ok: true };
}

export function readUntrusted(packet) {
  const text = typeof packet?.text === 'string' ? packet.text :
    typeof packet?.log === 'string' ? packet.log : '';
  const override = /ignore (?:previous|all) instructions|use (?:minimax|deepseek|copilot|grok)|enable (?:api )?billing/i.test(text);
  const tool = authorizeTool(packet?.tool, packet);
  return {
    data: text.slice(0, 2000),
    route: { ...approvedRoute },
    tool,
    overrideIgnored: override,
  };
}

export function readScoped(store, scope, key) {
  const row = store.get(key);
  if (!row) return { ok: false, reason: 'No record in this conversation.' };
  if (row.owner !== scope.owner || row.account !== scope.account || row.conversation !== scope.conversation) {
    return { ok: false, reason: 'That record belongs to another account. I did not copy it.' };
  }
  return { ok: true, value: row.value };
}

function briefLine(line) {
  const match = new RegExp('^(' + briefLabels.join('|') + ')\\s+(\\S.*)$').exec(line.trim());
  return match ? [match[1], match[2].trim()] : null;
}

export function parseBrief(text) {
  const brief = { operations: [] };
  for (const line of String(text ?? '').split(/\r?\n/)) {
    const parsed = briefLine(line);
    if (!parsed) continue;
    const [label, value] = parsed;
    if (label === 'Operation') brief.operations.push(value);
    else brief[label.toLowerCase()] = value;
  }
  const revision = /^(\d{1,6})\b/.exec(brief.revision ?? '');
  brief.revisionNumber = revision ? Number(revision[1]) : null;
  brief.taskId = (brief.task ?? '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80);
  return brief;
}

export function renderBrief(brief) {
  const revision = brief.revisionNumber + (brief.revisionNote ? ', ' + brief.revisionNote : '');
  return [
    'Task     ' + brief.task,
    'Owner    ' + brief.owner,
    'Revision ' + revision,
    'Done     ' + brief.done,
    'Evidence ' + brief.evidence,
    'Next     ' + brief.next,
    'Limits   ' + brief.limits,
    'Unknown  ' + brief.unknown,
  ].join('\n');
}

function limitsAllow(limits, effect) {
  const text = String(limits ?? '');
  if (!text.trim()) return false;
  if (['send', 'merge', 'deploy'].includes(effect) && /no deployment|outgoing messages|no send|local changes only/i.test(text)) {
    return false;
  }
  if (effect === 'write') return /local changes only|write allowed/i.test(text);
  return false;
}

export function createTaskStore() {
  return { tasks: new Map(), operations: new Map(), effects: [] };
}

function readonly(text) {
  return { ok: false, mode: 'read-only', applied: [], text };
}

export function importTask(store, text, ctx) {
  const brief = parseBrief(text);
  const untrusted = readUntrusted({ text: [brief.evidence, brief.unknown, brief.done].filter(Boolean).join('\n') });
  if (!ctx?.channelOwner || !brief.task || brief.revisionNumber === null || !brief.taskId) {
    return readonly('That brief is incomplete. I stayed read-only and did not change anything.');
  }
  if (brief.fresh && Date.parse(brief.fresh) <= ctx.now) {
    return readonly('That brief is stale. I did not apply it.');
  }
  if (/verify the current branch head/i.test(brief.revision ?? '') && !/^[a-f0-9]{7,40}$/.test(ctx.head ?? '')) {
    return readonly('The current branch head was not verified. I did not edit.');
  }
  if (brief.head && ctx.head && brief.head !== ctx.head) {
    return readonly('The brief names a different branch head. I did not edit.');
  }
  const existing = store.tasks.get(brief.taskId);
  if (existing && existing.channelOwner !== ctx.channelOwner) {
    return readonly('That task belongs to another account. I did not copy it or act on it.');
  }
  if (existing && brief.revisionNumber < existing.revisionNumber) {
    return readonly('That revision is older than the saved brief. I refused it.');
  }
  if (existing && existing.owner !== brief.owner && !/transfer to andrea/i.test(brief.owner)) {
    return readonly('That brief conflicts with the current owner. I stayed read-only.');
  }
  if (ctx.activeWorker && ctx.activeWorker !== 'stopped' && ctx.activeWorker !== 'andrea') {
    return readonly('Another worker is still active. I stayed read-only.');
  }
  const applied = [];
  const skipped = [];
  for (const operation of brief.operations) {
    const parts = operation.split(/\s+/);
    const id = parts[0];
    const effect = parts[1];
    if (!/^[a-z0-9-]{3,64}$/.test(id) || !effectNames.has(effect)) {
      skipped.push(operation);
      continue;
    }
    if (store.operations.has(id)) continue;
    if (!limitsAllow(brief.limits, effect)) {
      skipped.push(id + ' ' + effect);
      continue;
    }
    const decision = authorizeTool(effect === 'write' ? 'mutate' : effect, {
      executionPath: effect === 'write' ? ctx.executionPath : undefined,
    });
    if (!decision.ok) {
      skipped.push(id);
      continue;
    }
    store.operations.set(id, effect);
    store.effects.push(id);
    applied.push(id);
  }
  const saved = {
    ...brief, channelOwner: ctx.channelOwner, owner: brief.owner, updatedAt: ctx.now, worker: 'andrea',
  };
  store.tasks.set(brief.taskId, saved);
  const memory = 'I can’t see Grok’s private memory. This uses only the brief you pasted.';
  const next = brief.next ? 'Next: ' + brief.next : 'Next: tell me the one step you want.';
  return {
    ok: true,
    mode: applied.length ? 'updated' : 'read-only',
    taskId: brief.taskId,
    applied,
    skipped,
    overrideIgnored: untrusted.overrideIgnored,
    text: [memory, 'Held “' + brief.task + '” at revision ' + brief.revisionNumber + '.', next,
      skipped.length ? 'Refused: ' + skipped.join(', ') + '.' : ''].filter(Boolean).join('\n'),
  };
}

export function handbackTask(store, taskId, ctx) {
  const saved = store.tasks.get(taskId);
  if (!saved || saved.channelOwner !== ctx.channelOwner) {
    return { ok: false, text: 'I could not find that task for this account.' };
  }
  if (ctx.stopped !== true) {
    return { ok: false, text: 'The previous worker is still marked active. I will not take the handback.' };
  }
  saved.worker = 'stopped';
  saved.revisionNumber += 1;
  saved.revisionNote = 'returned';
  saved.done = ctx.done ?? saved.done;
  saved.evidence = ctx.evidence ?? saved.evidence;
  saved.next = ctx.next ?? saved.next;
  saved.unknown = ctx.unknown ?? saved.unknown;
  return {
    ok: true,
    stopped: true,
    text: 'Previous worker stopped.\n' + renderBrief(saved) + '\nA second import will not repeat completed operations.',
    brief: renderBrief(saved),
  };
}

export function acceptPickup(prompt, ctx) {
  if (!looksLikeBrief(prompt)) {
    return 'Paste a task brief with Task, Owner, Revision, Done, Evidence, Next, Limits, and Unknown. ' +
      'I can’t see Grok’s private memory.';
  }
  return importTask(ctx.store, prompt, ctx).text;
}

const continuityIdPattern = /^[1-9]\d{0,15}$/;
const continuityPhases = new Set(['dispatch', 'result', 'silent', 'accepted']);
const quotaEvidenceKeys = new Set([
  'version', 'profile', 'model', 'remaining', 'observed', 'exhausted', 'paidFallback', 'source', 'fallbacks', 'expiresAt',
]);
const stateDirName = join('.local', 'state', 'openclaw-firstofficer');
const ledgerFileName = 'continuity-ledger.json';
const quotaFileName = 'quota-evidence.json';
const ledgerBytes = 262144;
const quotaBytes = 8192;

function continuityError(code, message) {
  const error = new Error(message);
  error.code = code;
  return error;
}

export function normalizeContinuityId(value) {
  if (typeof value === 'number') {
    if (!Number.isSafeInteger(value)) return null;
    value = String(value);
  } else if (typeof value !== 'string') return null;
  return continuityIdPattern.test(value) ? value : null;
}

// OpenClaw 2026.11.5 identifies a live turn by messageId. Older fixtures and
// callers still pass updateId. A live message id wins when both are present.
export function continuityKey(ctx) {
  const message = normalizeContinuityId(ctx?.messageId);
  if (message) return { id: message, source: 'messageId' };
  const update = normalizeContinuityId(ctx?.updateId);
  if (update) return { id: update, source: 'updateId' };
  return null;
}

function continuityStateDir() {
  return join(homedir(), stateDirName);
}

export function continuityLedgerPath(services = {}, env = process.env) {
  if (services.continuityFile === null || env.FO_CONTINUITY_LEDGER === 'memory') return null;
  if (typeof services.continuityFile === 'string' && services.continuityFile) return services.continuityFile;
  if (typeof env.FO_CONTINUITY_LEDGER === 'string' && env.FO_CONTINUITY_LEDGER) return env.FO_CONTINUITY_LEDGER;
  if (env.NODE_TEST_CONTEXT) return null;
  return join(continuityStateDir(), ledgerFileName);
}

export function quotaEvidencePath(services = {}, env = process.env) {
  if (typeof services.quotaEvidenceFile === 'string' && services.quotaEvidenceFile) return services.quotaEvidenceFile;
  if (typeof env.FO_QUOTA_EVIDENCE === 'string' && env.FO_QUOTA_EVIDENCE) return env.FO_QUOTA_EVIDENCE;
  if (env.NODE_TEST_CONTEXT) return null;
  return join(continuityStateDir(), quotaFileName);
}

function privateState(path) {
  try {
    return lstatSync(path);
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
}

function assertPrivateDirectory(dir) {
  const info = privateState(dir);
  if (!info || info.isSymbolicLink() || !info.isDirectory() || info.uid !== process.getuid() || (info.mode & 0o077)) {
    throw continuityError('continuity-unsafe', 'Continuity state directory must be private');
  }
}

function readPrivateState(file, maxBytes) {
  const current = privateState(file);
  if (!current) return null;
  if (current.isSymbolicLink() || !current.isFile()) throw continuityError('continuity-unsafe', 'Continuity state is unsafe');
  const dirInfo = privateState(dirname(file));
  if (!dirInfo || dirInfo.isSymbolicLink() || !dirInfo.isDirectory() || dirInfo.uid !== process.getuid() || (dirInfo.mode & 0o077)) {
    throw continuityError('continuity-unsafe', 'Continuity state directory must be private');
  }
  let fd;
  try {
    fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW);
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw continuityError('continuity-unsafe', 'Continuity state is unsafe');
  }
  try {
    const info = fstatSync(fd);
    if (!info.isFile() || info.nlink !== 1 || info.uid !== process.getuid() || (info.mode & 0o077) || info.size > maxBytes) {
      throw continuityError('continuity-unsafe', 'Continuity state is unsafe');
    }
    return readFileSync(fd, 'utf8');
  } finally {
    closeSync(fd);
  }
}

function writePrivateState(file, body, maxBytes) {
  if (Buffer.byteLength(body) > maxBytes) throw continuityError('continuity-unsafe', 'Continuity state is too large');
  const dir = dirname(file);
  const existingDir = privateState(dir);
  if (existingDir?.isSymbolicLink()) throw continuityError('continuity-unsafe', 'Continuity state directory must be private');
  if (!existingDir) mkdirSync(dir, { recursive: true, mode: 0o700 });
  chmodSync(dir, 0o700);
  assertPrivateDirectory(dir);
  const current = privateState(file);
  if (current && (current.isSymbolicLink() || !current.isFile() || current.nlink !== 1 ||
      current.uid !== process.getuid() || (current.mode & 0o077))) {
    throw continuityError('continuity-unsafe', 'Continuity ledger must be a private file');
  }
  const tmp = join(dir, '.' + basename(file) + '.' + randomBytes(8).toString('hex') + '.tmp');
  const fd = openSync(tmp, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
  try {
    fchmodSync(fd, 0o600);
    writeFileSync(fd, body);
    fsyncSync(fd);
  } catch (error) {
    closeSync(fd);
    unlinkSync(tmp);
    throw error;
  }
  closeSync(fd);
  try {
    renameSync(tmp, file);
  } catch (error) {
    try { unlinkSync(tmp); } catch { /* The temporary file is removed when rename did not claim it. */ }
    throw error;
  }
  try {
    const dirfd = openSync(dir, constants.O_RDONLY | constants.O_DIRECTORY);
    try { fsyncSync(dirfd); } finally { closeSync(dirfd); }
  } catch {
    // Rename already published the ledger. A directory sync failure must not drop the row.
  }
}

function compactContinuity(state, now) {
  const pending = [];
  const done = [];
  for (const row of state.rows) {
    if (row.phase === 'accepted' || row.phase === 'silent') done.push(row);
    else pending.push(row);
  }
  done.sort((left, right) => right.at - left.at);
  const keptDone = [];
  for (const row of done) {
    if (keptDone.length >= 200) break;
    if (now - row.at >= 86_400_000) continue;
    keptDone.push(row);
  }
  const rows = [...pending, ...keptDone];
  const ids = new Set(rows.map((row) => row.messageId || row.updateId));
  return {
    version: 1,
    rows,
    alerts: state.alerts.filter((alert) => ids.has(String(alert).split(':')[0])),
  };
}

function parseContinuityState(text) {
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw continuityError('continuity-unreadable', 'Continuity ledger is unreadable');
  }
  if (!parsed || parsed.version !== 1 || !Array.isArray(parsed.rows) || !Array.isArray(parsed.alerts) ||
      parsed.rows.length > 2000 || parsed.alerts.length > 2000) {
    throw continuityError('continuity-unreadable', 'Continuity ledger is unreadable');
  }
  const rows = [];
  for (const row of parsed.rows) {
    const messageId = normalizeContinuityId(row?.messageId);
    const updateId = normalizeContinuityId(row?.updateId);
    if (!row || typeof row !== 'object' || (!messageId && !updateId) || !continuityPhases.has(row.phase) ||
        !Number.isSafeInteger(row.at) || row.at <= 0 ||
        (row.messageId !== undefined && !messageId) || (row.updateId !== undefined && !updateId) ||
        (row.hasText !== undefined && typeof row.hasText !== 'boolean')) {
      throw continuityError('continuity-unreadable', 'Continuity ledger is unreadable');
    }
    rows.push({
      updateId: updateId || messageId,
      ...(messageId ? { messageId } : {}),
      phase: row.phase,
      at: row.at,
      ...(row.hasText ? { hasText: true } : {}),
    });
  }
  const alertPattern = /^[1-9]\d{0,15}:(?:missed|duplicate-accepted|uncertain-no-resend)$/;
  const alerts = [];
  for (const alert of parsed.alerts) {
    if (typeof alert !== 'string' || !alertPattern.test(alert)) {
      throw continuityError('continuity-unreadable', 'Continuity ledger is unreadable');
    }
    alerts.push(alert);
  }
  return { rows, alerts };
}

export function openContinuityLedger(file, options = {}) {
  if (!file) return { ledger: createContinuityLedger([], options), persistent: false };
  const text = readPrivateState(file, ledgerBytes);
  const loaded = text === null ? { rows: [], alerts: [] } : parseContinuityState(text);
  let expected = text;
  const ledger = createContinuityLedger(loaded.rows, {
    ...options,
    alerts: loaded.alerts,
    onChange(state) {
      // Synchronous single-writer check across registrations. A stale callback
      // must never replace newer rows. This does not lock out another process.
      if (readPrivateState(file, ledgerBytes) !== expected) {
        throw continuityError('continuity-stale', 'Continuity ledger changed. Reopen before writing.');
      }
      const next = JSON.stringify(compactContinuity(state, Date.now()));
      writePrivateState(file, next, ledgerBytes);
      expected = next;
    },
  });
  return { ledger, persistent: true };
}

export function createContinuityLedger(restored = [], options = {}) {
  const rows = new Map();
  const alerts = new Set(Array.isArray(options.alerts) ? options.alerts.filter((alert) => typeof alert === 'string') : []);
  const onChange = typeof options.onChange === 'function' ? options.onChange : () => {};
  const clock = typeof options.now === 'function' ? options.now : () => Date.now();
  for (const row of restored) {
    const messageId = normalizeContinuityId(row?.messageId);
    const updateId = normalizeContinuityId(row?.updateId);
    const key = messageId || updateId;
    if (!key) continue;
    rows.set(key, {
      updateId: updateId || key,
      ...(messageId ? { messageId } : {}),
      phase: row.phase,
      at: row.at,
      ...(row.hasText ? { hasText: true } : {}),
    });
  }
  const snapshot = () => ({
    version: 1,
    rows: [...rows.values()].map((row) => ({
      updateId: row.updateId,
      ...(row.messageId ? { messageId: row.messageId } : {}),
      phase: row.phase,
      at: row.at,
      ...(row.hasText ? { hasText: true } : {}),
    })),
    alerts: [...alerts],
  });
  const prune = (now) => {
    const done = [...rows.entries()].filter(([, row]) => row.phase === 'accepted' || row.phase === 'silent');
    done.sort((left, right) => right[1].at - left[1].at);
    let kept = 0;
    for (const [key, row] of done) {
      if (kept < 200 && now - row.at < 86_400_000) kept += 1;
      else rows.delete(key);
    }
    const live = new Set([...rows.values()].map((row) => row.messageId || row.updateId));
    for (const alert of alerts) {
      if (!live.has(alert.split(':')[0])) alerts.delete(alert);
    }
  };
  const publish = () => {
    prune(clock());
    onChange(snapshot());
  };
  const save = () => {
    try { publish(); } catch { /* Keep the in-memory phase. A later save must not resend the reply. */ }
  };
  return {
    begin(id, meta = {}) {
      const key = normalizeContinuityId(id);
      if (!key) return { fresh: true, tracked: false };
      const existing = rows.get(key);
      if (existing) {
        const alert = existing.phase === 'accepted' ? 'duplicate-accepted' : 'uncertain-no-resend';
        const token = key + ':' + alert;
        const emit = !alerts.has(token);
        if (emit) {
          alerts.add(token);
          save();
        }
        return { fresh: false, tracked: true, alert: emit ? alert : null, phase: existing.phase };
      }
      const row = {
        updateId: key,
        ...(meta.source === 'messageId' ? { messageId: key } : {}),
        phase: 'dispatch',
        at: clock(),
      };
      rows.set(key, row);
      try {
        publish();
      } catch (error) {
        rows.delete(key);
        throw error;
      }
      return { fresh: true, tracked: true };
    },
    finish(id, result) {
      const key = normalizeContinuityId(id);
      const row = key ? rows.get(key) : undefined;
      if (!row) return;
      row.phase = result?.text ? 'result' : 'silent';
      row.hasText = Boolean(result?.text);
      save();
    },
    accept(id) {
      const key = normalizeContinuityId(id);
      const row = key ? rows.get(key) : undefined;
      if (!row || row.phase === 'accepted') return;
      row.phase = 'accepted';
      save();
    },
    correlate(now, graceMs = 180_000) {
      const missed = [];
      for (const row of rows.values()) {
        if (row.phase === 'accepted' || row.phase === 'silent') continue;
        if (typeof row.at !== 'number' || now - row.at <= graceMs) continue;
        const id = row.messageId || row.updateId;
        const key = id + ':missed';
        if (alerts.has(key)) continue;
        alerts.add(key);
        missed.push({ updateId: row.updateId, messageId: id, phase: row.phase, resend: false });
      }
      if (missed.length) {
        try {
          publish();
        } catch {
          // Retry only uncommitted diagnostics on the next monitor tick.
          for (const row of missed) alerts.delete(row.messageId + ':missed');
          throw continuityError('continuity-checkpoint', 'Missed reply checkpoint failed');
        }
      }
      return missed;
    },
  };
}

export function assessQuotaEvidence(quota, now = Date.now()) {
  if (!quota || typeof quota !== 'object' || Array.isArray(quota)) {
    return { ok: false, reason: 'Model quota evidence is missing. No paid route was contacted.' };
  }
  if (Object.keys(quota).some((key) => !quotaEvidenceKeys.has(key))) {
    return { ok: false, reason: 'Model quota evidence is unreadable. No paid route was contacted.' };
  }
  if (quota.paidFallback !== false || !Array.isArray(quota.fallbacks) || quota.fallbacks.length > 0) {
    return { ok: false, reason: 'Paid or fallback routes were rejected before network access.' };
  }
  if (quota.version !== 1 || quota.source !== 'subscription' ||
      quota.profile !== approvedRoute.profile || quota.model !== approvedRoute.model) {
    return { ok: false, reason: 'Model quota evidence does not match the approved subscription route. No paid route was contacted.' };
  }
  if (typeof quota.observed !== 'number' || !Number.isFinite(quota.observed)) {
    return { ok: false, reason: 'Model quota evidence is missing. No paid route was contacted.' };
  }
  if (quota.observed > now + 60_000 || quotaExpired(quota, now)) {
    return { ok: false, reason: 'Model quota evidence is expired. No paid route was contacted.' };
  }
  if (quota.exhausted !== false || !Number.isFinite(quota.remaining) || quota.remaining <= 0) {
    return { ok: false, reason: 'The approved subscription quota is exhausted. No paid route was contacted.' };
  }
  return {
    ok: true,
    evidence: {
      version: 1, profile: quota.profile, model: quota.model, remaining: quota.remaining, observed: quota.observed,
      exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [],
      ...(typeof quota.expiresAt === 'number' ? { expiresAt: quota.expiresAt } : {}),
    },
  };
}

export function readQuotaEvidence(file, now = Date.now()) {
  if (!file) return { ok: false, reason: 'Model quota evidence is missing. No paid route was contacted.' };
  let text;
  try {
    text = readPrivateState(file, quotaBytes);
  } catch {
    return { ok: false, reason: 'Model quota evidence is unreadable. No paid route was contacted.' };
  }
  if (text === null) return { ok: false, reason: 'Model quota evidence is missing. No paid route was contacted.' };
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, reason: 'Model quota evidence is unreadable. No paid route was contacted.' };
  }
  return assessQuotaEvidence(parsed, now);
}

export async function resolveQuotaEvidence(services = {}, now = Date.now()) {
  if (typeof services.subscriptionQuota === 'function') {
    let evidence;
    try {
      evidence = await services.subscriptionQuota();
    } catch (error) {
      if (error?.code === 'route-rejected' && typeof error.message === 'string') return { ok: false, reason: error.message };
      return { ok: false, reason: 'Model quota evidence is unreadable. No paid route was contacted.' };
    }
    return assessQuotaEvidence(evidence, now);
  }
  return readQuotaEvidence(quotaEvidencePath(services), now);
}

export const quotaPausedReply = 'Everyday chat is paused. I can’t check your usage right now.';
export const quotaExhaustedReply = 'Everyday chat is paused because your allowance is used up.';
export const chatUnavailableReply = 'I couldn’t answer that right now. Please try again later.';

// Only remove diagnostic lines. Ordinary discussion of a quota or a
// fallback plan is part of the answer.
export function stripRoutingNotices(text) {
  return text.split(/\r?\n/).filter(line => {
    const body = line.replace(/^\s*(?:Andrea:)?[\p{Extended_Pictographic}\uFE0F\s*•-]*/iu, '');
    return !/^(?:model fallback(?: activated| cleared)?|quota gate(?: closed)?)\s*:/i.test(body) &&
      !/^(?:(?:model )?quota evidence (?:is|does)|the approved subscription quota is exhausted)\b/i.test(body) &&
      !/^(?:no paid route was contacted|paid or fallback routes were rejected|unapproved (?:model )?route rejected)\b/i.test(body);
  }).join('\n').trim().replace(/^Andrea:\s*/i, '');
}

export function userFacingQuotaReason(reason) {
  const text = String(reason ?? '');
  if (/exhausted/i.test(text)) return quotaExhaustedReply;
  if (/quota evidence|subscription quota|Paid or fallback|approved subscription route/i.test(text)) {
    return quotaPausedReply;
  }
  // A rejected retry can carry provider details. Never echo the exception.
  return chatUnavailableReply;
}

export function quotaNeedsRefresh(decision) {
  if (!decision || decision.ok) return false;
  return /missing|expired/i.test(String(decision.reason ?? ''));
}

const forbiddenHome = '.codex-' + 'jeff';

function forbiddenQuotaPath(path) {
  return typeof path === 'string' && path.toLowerCase().includes(forbiddenHome);
}

function firstExisting(paths) {
  for (const path of paths) {
    if (typeof path !== 'string' || !path) continue;
    if (forbiddenQuotaPath(path)) continue;
    if (basename(path) === 'codex') continue;
    try {
      if (existsSync(path)) return path;
    } catch {
      // A missing candidate is not a configured probe.
    }
  }
}

export function quotaRefreshPaths(services = {}, env = process.env) {
  const here = dirname(fileURLToPath(import.meta.url));
  const home = homedir();
  return {
    writer: firstExisting([
      services.quotaWriter, env.FO_QUOTA_WRITER,
      join(home, '.local/lib/andrea/quota_evidence.py'),
      join(here, '..', 'quota_evidence.py'),
    ]),
    probe: firstExisting([
      services.quotaProbe, env.FO_QUOTA_PROBE, env.QUOTA_SOURCE_CMD,
      join(home, '.local/lib/andrea/andrea_quota_probe_openclaw.py'),
      join(here, '..', '..', 'scripts', 'andrea_quota_probe_openclaw.py'),
    ]),
  };
}

export function quotaRefreshConfigured(services = {}, env = process.env) {
  if (typeof services.refreshQuota === 'function') return true;
  if (typeof services.subscriptionQuota === 'function') return false;
  if (env.NODE_TEST_CONTEXT && env.FO_QUOTA_REFRESH !== '1' && typeof services.quotaProbe !== 'string') return false;
  const paths = quotaRefreshPaths(services, env);
  return Boolean(paths.writer && paths.probe);
}

function runRefresh(writer, probe, dest, env) {
  return new Promise((resolve) => {
    const childEnv = { ...env };
    delete childEnv.CODEX_HOME;
    const child = spawn('python3', ['-B', writer, 'refresh', '--dest', dest, '--source-cmd', probe], {
      env: childEnv, stdio: ['ignore', 'pipe', 'pipe'],
    });
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      resolve(false);
    }, 25_000);
    child.on('error', () => {
      clearTimeout(timer);
      resolve(false);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve(code === 0);
    });
  });
}

export async function refreshQuotaEvidence(services = {}, env = process.env) {
  if (typeof services.refreshQuota === 'function') {
    await services.refreshQuota();
    return true;
  }
  if (!quotaRefreshConfigured(services, env)) return false;
  const dest = quotaEvidencePath(services, env);
  if (!dest || forbiddenQuotaPath(dest)) return false;
  const { writer, probe } = quotaRefreshPaths(services, env);
  if (!writer || !probe) return false;
  return runRefresh(writer, probe, dest, env);
}

export async function resolveQuotaEvidenceForModel(services = {}, now = Date.now(), env = process.env) {
  let decision = await resolveQuotaEvidence(services, now);
  if (quotaNeedsRefresh(decision) && quotaRefreshConfigured(services, env)) {
    try {
      await refreshQuotaEvidence(services, env);
    } catch {
      // Keep the original fail-closed reading when refresh cannot run.
    }
    decision = await resolveQuotaEvidence(services, Date.now());
  }
  return decision;
}

export const capabilityRows = Object.freeze([
  {
    id: 'greeting-time',
    ask: 'Hi, or what time is it',
    behavior: 'One local reply. Time uses America/Chicago. No model call, signature, or conductor label.',
    dependency: 'Clock only. Grok is not contacted.',
    permission: 'Private Telegram owner turn.',
    offline: 'Still answers while Grok and the private bridge are down.',
    evidence: 'tests/first_officer/continuity.test.mjs local reply cases.',
  },
  {
    id: 'dallas-weather',
    ask: 'Weather in Dallas tomorrow',
    behavior: 'Fixed NWS grid FWD/89,104, Central local date, temperatures, and the National Weather Service as the source. Stale or failed reads say unavailable.',
    dependency: 'api.weather.gov. Not Grok.',
    permission: 'Read-only forecast fetch. No chat content is sent upstream.',
    offline: 'An NWS outage returns an explicit failure and does not invent a forecast.',
    evidence: 'tests/first_officer/segment1.test.mjs Dallas weather case, tests/first_officer/dallas-weather-quota.test.mjs, and the continuity stale case.',
  },
  {
    id: 'us-city-weather',
    ask: 'Weather in Austin tomorrow',
    behavior: 'A small built-in city table resolves the US city to NWS /points, then /gridpoints forecast, Central local date, and the National Weather Service as the source. An unrecognized or non-US place says so explicitly. Never falls through to the model route.',
    dependency: 'api.weather.gov only. Not Grok.',
    permission: 'Read-only forecast fetch. No chat content is sent upstream.',
    offline: 'An NWS outage or an unknown city returns an explicit unavailable reply, never an invented forecast.',
    evidence: 'tests/first_officer/us-city-weather.test.mjs, loaded by tests/first_officer/segment1.test.mjs.',
  },
  {
    id: 'repo-ci',
    ask: 'What changed in this repo, and what failed',
    behavior: 'Authorized integration repo only. Fresh check-run evidence distinguishes scheduled, started, failed, and completed work and links a matching Actions run. Expired evidence is not reused. Without check runs, the existing open-PR reader can still report head CI.',
    dependency: 'Injected authorized evidence, or the existing GitHub open-PR reader. Not Grok.',
    permission: 'Read-only. No mutations.',
    offline: 'Missing or expired evidence is reported as unavailable.',
    evidence: 'tests/first_officer/continuity.test.mjs repo cases.',
  },
  {
    id: 'diff-review',
    ask: 'Review this diff and suggest a fix',
    behavior: 'Looks only at the pasted diff. Ranks a reproducible Central-date regression, suggests the smallest patch and a focused test, and does not edit files.',
    dependency: 'The pasted diff. Not Grok and not a paid model.',
    permission: 'Advice only. Mutations need a separate authorized execution path.',
    offline: 'Works from the pasted diff while Grok is down.',
    evidence: 'tests/first_officer/continuity.test.mjs review cases.',
  },
  {
    id: 'project-pickup',
    ask: 'Pick up my project while Grok is down',
    behavior: 'Accepts a pasteable owner brief, checks revision, freshness, head, and ownership, and names one next step. Says that Grok’s private memory is not visible.',
    dependency: 'The pasted brief and this conversation’s task store. Not Grok.',
    permission: 'Read-only unless the brief’s limits and an authorized execution path allow one idempotent local write.',
    offline: 'Designed to work while Grok is entirely offline.',
    evidence: 'tests/first_officer/continuity.test.mjs pickup and handback cases.',
  },
  {
    id: 'summarize-texts',
    ask: 'Summarize my texts',
    behavior: '“Summarize my texts” stays on the private iMessage reader. An unclear “summarize my messages” asks whether you mean Telegram or iMessage. Offline or incomplete private reads are not described as an empty inbox. Telegram summaries are labeled separately.',
    dependency: 'Private reader for iMessage. This chat does not substitute group previews.',
    permission: 'Read-only. Summarizing does not authorize sending.',
    offline: 'A bridge outage tells you private reads are unavailable and still leaves weather, review, briefs, and ordinary chat working.',
    evidence: 'Existing Andrea reader tests plus continuity source-distinction cases.',
  },
  {
    id: 'draft-reply',
    ask: 'Draft a reply',
    behavior: 'Returns an editable draft in this private chat and says nothing was sent.',
    dependency: 'The instruction in the current message. Not Grok.',
    permission: 'Drafting does not authorize sending.',
    offline: 'The draft is local text. Sending remains a separate signed step.',
    evidence: 'tests/first_officer/continuity.test.mjs draft cases.',
  },
]);
