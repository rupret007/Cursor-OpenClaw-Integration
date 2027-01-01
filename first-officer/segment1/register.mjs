import {
  acceptPickup, ambiguousTextScope, continuityLedgerPath, createContinuityLedger, createTaskStore, draftReply,
  localReply, openContinuityLedger, resolveQuotaEvidenceForModel, reviewDiff, routeRejection, runRepoStatus,
  telegramSummary, userFacingQuotaReason,
} from './continuity.mjs';
import { observeDirectReplies } from './direct-receipts.mjs';
import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import fs from 'node:fs/promises';
import { homedir } from 'node:os';
import { isIP } from 'node:net';
import { join } from 'node:path';
import { readMacAndrea } from './andrea-mac.mjs';
import { sshAndreaSummary } from './andrea-ssh.mjs';
import { createCaptain, localState, projectCI, resolveCaptainStateScript } from './captain.mjs';
import { createProjectBrief, createProgressReport } from './project-brief.mjs';
import { installedDirectRoute, readHostRelease } from './host-release.mjs';
import { nativeEvidenceOwner, trackDeferred } from './evidence-policy.mjs';
import { classifyRequest, createDispatch, dallasForecast, deferToAgent } from './dispatch.mjs';
import { createTextDrafts, textDraftRequest } from './text-drafts.mjs';
import { driveUnavailable, searchDrive } from './drive.mjs';
import { inboxPath, showHandoffs, unavailable as grokbotUnavailable } from './grokbot.mjs';
import { usCityForecast } from './weather.mjs';
import { renderPrivateText, createQuickChat, isLocalQuickChat, quickFollowUp, standaloneSimple } from './model-router.mjs';
import {
  andreaStatusTopic, fleetStatus, localFleetNode, mixedStatusTopic, openPullRequests, readAndreaStatus, readIntegrationGithub,
  readIntegrationProgress, readProjectGithub, standaloneGateStatus, standaloneQuotaStatus, summarizeAndrea,
} from './tools.mjs';

const account = 'default';
const expectedGithubAccount = 'rupret007';
const readerConfig = join(homedir(), '.config/openclaw-firstofficer/andrea-reader.json');
const plain = (text) => ({ text });

async function telegramSend(api, owner, liveConfig, text, signal, buttons) {
  const cfg = liveConfig(owner);
  const adapter = await api.runtime.channel.outbound.loadAdapter('telegram');
  signal.throwIfAborted();
  const context = { cfg, accountId: account, to: owner, text, signal, abortSignal: signal };
  const receipt = buttons
    ? await adapter.sendPayload({ ...context, payload: { text, channelData: { telegram: { buttons: [buttons] } } } })
    : await adapter.sendText(context);
  if (String(receipt?.target?.id) !== owner || !/^[1-9]\d{0,15}$/.test(String(receipt?.messageId))) {
    throw new Error('Private delivery could not be verified');
  }
}

async function directToken(channel) {
  if (process.env.FO_ANDREA_PRO_SOCKET === undefined) return channel.botToken;
  const dir = process.env.CREDENTIALS_DIRECTORY;
  if (process.env.FO_ANDREA_PRO_SOCKET !== '1' ||
      channel.apiRoot !== 'http://127.0.0.1:38742' || channel.botToken !== undefined ||
      !/^\/run\/credentials\/[A-Za-z0-9_.@-]+\.service$/.test(dir) ||
      channel.tokenFile !== dir + '/telegram-local') throw new Error('Invalid relay configuration');
  try {
    const file = await fs.open(channel.tokenFile, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    try {
      const info = await file.stat();
      if (info.isFile() && info.nlink === 1 && info.size <= 256 && !(info.mode & 0o027) &&
          (info.uid === 0 || (info.uid === process.getuid() && !(info.mode & 0o077)))) {
        const token = (await file.readFile('utf8')).replace(/\n$/, '');
        if (/^[1-9]\d{5,11}:[A-Za-z0-9_-]{40,}$/.test(token)) return token;
      }
    } finally { await file.close(); }
  } catch {
    // Never include the path or credential in transport errors.
  }
  throw new Error('Private relay credential unavailable');
}

async function telegramDirect(owner, liveConfig, method, fields, signal) {
  const channel = liveConfig(owner).channels.telegram;
  const root = new URL(channel.apiRoot ?? 'https://api.telegram.org');
  const official = root.protocol === 'https:' && root.hostname === 'api.telegram.org' && !root.port;
  const loopback = root.protocol === 'http:' && (root.hostname === 'localhost' ||
    isIP(root.hostname) === 4 && root.hostname.startsWith('127.'));
  if ((!official && !loopback) || (process.env.FO_STANDBY_TELEGRAM === '1' && !loopback) ||
      root.username || root.password || root.search || root.hash ||
      root.pathname !== '/' || channel.proxy) {
    throw new Error('Direct Telegram transport is unavailable');
  }
  const token = await directToken(channel);
  if (typeof token !== 'string' || !/^\d{6,12}:[A-Za-z0-9_-]{30,}$/.test(token)) {
    throw new Error('Direct Telegram transport is unavailable');
  }
  const response = await fetch(new URL('/bot' + token + '/' + method, root), {
    method: 'POST', redirect: 'error', signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...fields, chat_id: owner }),
  });
  if (!response.ok) throw new Error('Direct Telegram delivery failed');
  const receipt = await response.json();
  if (receipt.ok !== true) throw new Error('Direct Telegram delivery could not be verified');
  return receipt.result;
}

async function telegramTyping(api, owner, liveConfig, signal) {
  const cfg = liveConfig(owner);
  const legacyTyping = api.runtime.channel.telegram?.sendTypingTelegram;
  if (typeof legacyTyping === 'function') {
    await legacyTyping(owner, { cfg, accountId: account, signal });
    return;
  }
  if (await telegramDirect(owner, liveConfig, 'sendChatAction', { action: 'typing' }, signal) !== true) {
    throw new Error('Telegram typing failed');
  }
}

function brokerMessage(ctx) {
  const value = String(ctx?.messageId);
  if (!/^[1-9]\d{0,15}$/.test(value) || !Number.isSafeInteger(Number(value))) {
    throw new Error('Brokered Telegram message needs its original ID');
  }
  return Number(value);
}

function projectTelegramDelivery(state, liveConfig, brokered) {
  return {
    async reserve(owner, ctx) {
      const message = String(ctx.messageId);
      if (!/^[1-9]\d{0,15}$/.test(message)) return;
      const key = createHash('sha256').update('fo-project-telegram-v1:' + owner + ':' + message).digest('hex');
      const reservation = await state('reserve-project-telegram', { key });
      if (reservation.result === 'reserved') return key;
      if (reservation.result !== 'duplicate') throw new Error('Project delivery cannot be reserved');
    },
    async deliver(key, owner, text, ctx) {
      let outcome = 'unverified';
      try {
        const body = text.length <= 4096 ? text : text.slice(0, 3800) + '\n\nSee the private handoff for the full record.';
        const fields = { text: body };
        if (brokered) fields.reply_parameters = { message_id: brokerMessage(ctx) };
        const receipt = await telegramDirect(owner, liveConfig, 'sendMessage', fields, AbortSignal.timeout(3000));
        if (String(receipt?.chat?.id) !== owner || !/^[1-9]\d{0,15}$/.test(String(receipt?.message_id))) {
          throw new Error('The project reply has no verified receipt');
        }
        outcome = 'delivered';
      } finally {
        const saved = await state('finish-project-telegram', { key, outcome });
        if (saved.result !== outcome) throw new Error('The project reply receipt could not be saved');
      }
    },
  };
}

// Chat shows only the final answer. Typing is a presence indicator, not a message, so no interim text is sent.
async function acknowledge(api, owner, liveConfig, signal, ctx, brokered) {
  if (brokered) {
    const progress = await telegramDirect(owner, liveConfig, 'foProgress', { fo_message_id: brokerMessage(ctx) }, signal);
    if (progress?.typing !== 'confirmed') {
      throw new Error('Telegram typing indicator incomplete');
    }
    return;
  }
  try {
    await telegramTyping(api, owner, liveConfig, signal);
  } catch {
    throw new Error('Telegram typing indicator incomplete');
  }
}

async function memoryReply(api, commands, liveConfig, request, { owner, signal }) {
  if (typeof request.args !== 'string' || request.args.length > 420) {
    return plain(request.kind === 'remember'
      ? 'Use “remember topic: fact” and tap Remember to save it.'
      : 'Use “what did I tell you about topic?” with one saved topic.');
  }
  const command = commands.get(request.kind);
  signal.throwIfAborted();
  const reply = await command.handler({
    config: liveConfig(owner),
    channel: 'telegram', accountId: account, from: owner, to: owner, senderId: owner,
    isAuthorizedSender: true, args: request.args,
  });
  const buttons = reply.presentation?.blocks?.[0]?.buttons;
  if (!buttons?.length) return plain(reply.text);
  await telegramSend(api, owner, liveConfig, reply.text, signal, buttons.map(({ label, action }) => ({
    text: label, callback_data: action.value,
  })));
  return {};
}

async function brokerMemory(request, { owner, ctx, signal }, liveConfig) {
  if (request.kind === 'recall' && !request.args) return plain('Use “recall topic” with one saved topic.');
  const operation = request.kind === 'memory-confirm' ? 'confirm' : request.kind;
  const result = await telegramDirect(owner, liveConfig, 'foMemory', {
    fo_message_id: brokerMessage(ctx), operation, ...(operation === 'recall' ? { topic: request.args } : {}),
  }, signal);
  switch (result?.state) {
    case 'saved': return plain(`Saved fact for ${result.topic}\n${result.statement}`);
    case 'missing': return plain(`No verified saved fact for ${request.args}.`);
    case 'pending': return plain(`To save this fact for ${result.topic}, reply “confirm memory ${result.code}” within five minutes.`);
    case 'confirmed': return plain(`Fact saved for ${result.topic}.`);
    case 'expired': return plain('That memory confirmation expired or belongs to an earlier Captain. Ask me to remember the fact again.');
    case 'unsafe': return plain('That fact contains material I can’t save.');
    case 'busy': return plain('Too many memory confirmations are waiting. Try again in five minutes.');
    case 'syntax': return plain('Use “remember topic: fact” to open a confirmation.');
    default: throw new Error('Brokered private memory is unavailable');
  }
}

function andreaReader(signal, { readPrivateConfig, createAndreaReader }) {
  const config = readPrivateConfig(readerConfig);
  return createAndreaReader({
    config: () => config,
    transport: (url, options) => fetch(url, { ...options, signal: AbortSignal.any([signal, options.signal]) }),
  });
}

function toolRegistry(api, commands, liveConfig, services, state, chat) {
  const { quotaStatus, githubReply } = services;
  const statusFleet = (request) => fleetStatus(request, {
    capacity: localFleetNode() === 'bobserver' ? undefined : () => state('local-capacity'),
  });
  const gateStatus = () => localFleetNode() === 'bobserver' ? services.gateStatus() : standaloneGateStatus({ read: () => state('local-gate') });
  const memory = (request, turn) => memoryReply(api, commands, liveConfig, request, turn);
  return {
    fleet: {
      run: async (request) => plain(await statusFleet(request)),
      failure: 'The live fleet status check failed. Current load and jobs are unavailable.',
    },
    gate: {
      run: async () => plain(await gateStatus()),
      failure: 'The live gate status check failed. Current gate state is unavailable.',
    },
    overview: {
      run: async () => {
        const [fleet, gate] = await Promise.allSettled([statusFleet({}), gateStatus()]);
        return plain([
          fleet.status === 'fulfilled' ? fleet.value : 'The live fleet status check failed.',
          gate.status === 'fulfilled' ? gate.value : 'The live gate status check failed.',
        ].join('\n\n'));
      },
      failure: 'The live fleet and gate status check timed out.',
    },
    quota: {
      run: async () => {
        if (localFleetNode() !== 'bobserver') return plain(await standaloneQuotaStatus({ read: () => state('local-quota') }));
        let profile = 0;
        return plain((await quotaStatus()).replace(/^Codex [^·\r\n]+·/gm, () => 'Codex profile ' + ++profile + ' ·'));
      },
      failure: 'The live quota check failed. Current quota is unavailable.',
    },
    'github-open': {
      run: async (_, { signal }) => plain(await openPullRequests(signal, { expectedLogin: expectedGithubAccount })),
      failure: 'The live GitHub check failed. Open PR and CI status are unavailable.',
    },
    'github-pr': {
      run: async (request) => plain(await githubReply(request)),
      failure: 'The live GitHub check failed. Current PR or CI status is unavailable.',
    },
    'github-help': {
      run: () => plain('I couldn’t identify the live GitHub lookup. Ask for “my open PRs and CI” or give a repository and PR number.'),
    },
    'status-help': {
      run: () => plain('I couldn’t identify the live status lookup. Ask for fleet load, gate status, quota status, or GitHub PR and CI status.'),
    },
    remember: { run: memory, failure: 'The private memory request failed. The fact wasn’t confirmed as saved.' },
    'memory-confirm': { run: () => plain('Use the Remember button on this Captain to confirm a fact.') },
    recall: { run: memory, failure: 'The private memory lookup failed. I couldn’t verify a saved fact.' },
    local: {
      run: async (request) => {
        const text = localReply(request.prompt);
        if (!text) throw new Error('Local answer unavailable');
        return plain(text);
      },
      failure: 'I couldn’t answer that locally.',
    },
    repo: {
      run: async (_request, { signal }) => {
        const read = services.readRepoStatus ?? (async () => ({
          kind: 'pulls',
          text: await openPullRequests(signal, { expectedLogin: expectedGithubAccount }),
          observed: Date.now(),
        }));
        return plain(await runRepoStatus({ read, signal }));
      },
      failure: 'Repository status is unavailable. I did not guess at the head or CI.',
    },
    review: {
      run: async (request) => plain(reviewDiff(request.prompt)),
      failure: 'I couldn’t review that diff.',
    },
    'text-draft': createTextDrafts(),
    draft: {
      run: async (request) => plain(draftReply(request.prompt)),
      failure: 'I couldn’t prepare a draft.',
    },
    pickup: {
      run: async (request, turn) => plain(acceptPickup(request.prompt, {
        store: services.taskStore,
        channelOwner: turn.owner,
        now: Date.now(),
        head: typeof services.currentHead === 'function' ? services.currentHead() : undefined,
        activeWorker: services.activeWorker ?? 'stopped',
        executionPath: services.executionPath,
      })),
      failure: 'I couldn’t verify that project brief.',
    },
    handback: {
      run: async () => plain('Handback needs the task id and confirmation that the previous worker has stopped. I did not change ownership.'),
      failure: 'I could not complete that handback.',
    },
    telegram: {
      run: async () => plain(telegramSummary(typeof services.telegramActivity === 'function' ? await services.telegramActivity() : undefined)),
      failure: 'Telegram activity is unavailable. That is not an empty inbox.',
    },
    'texts-ask': {
      run: async () => plain(ambiguousTextScope()),
      failure: 'I couldn’t tell which messages you meant.',
    },
    texts: {
      run: async (_, { signal }) => {
        const local = localFleetNode();
        if (local === 'mac-mini') return plain(await (services.readMacAndrea ?? readMacAndrea)(signal));
        const summary = await sshAndreaSummary(signal, typeof services.andreaSshDirectory === 'string'
          ? { directory: services.andreaSshDirectory } : {});
        if (summary !== undefined) return plain(summary);
        if (local === 'nucbox') throw new Error('The local Andrea reader route is unavailable');
        return plain(await summarizeAndrea(andreaReader(signal, services)));
      },
      failure: 'The live read through Andrea failed. Your recent text activity is unavailable. That is not an empty inbox.',
    },
    'andrea-help': {
      run: () => plain('Andrea’s messaging access here is read-only. Try “@andrea summarize my texts” for recent activity in your approved chats.'),
    },
    weather: {
      run: async ({ day }, { signal }) => plain(await dallasForecast(day, signal)),
      failure: 'I couldn’t verify the Dallas forecast from the National Weather Service. Please try again shortly.',
    },
    'weather-us': {
      run: async ({ day, city }, { signal }) => plain(await usCityForecast(city, day, signal)),
      failure: 'I couldn’t verify that forecast from the National Weather Service. Please try again shortly.',
    },
    'weather-unavailable': {
      run: async () => plain('I can check Dallas and a handful of other US cities for weather. Name the city, or I may not have a local lookup for it yet.'),
    },
    simple: {
      run: async (request, turn) => {
        let quota;
        if (localFleetNode() === 'bobserver') {
          const decision = await resolveQuotaEvidenceForModel(services);
          if (!decision.ok) {
            api.logger.warn('Quota gate closed: ' + decision.reason);
            throw routeRejection(userFacingQuotaReason(decision.reason));
          }
          quota = decision.evidence;
          if (services.nativeEvidence === true && turn.ctx.channelId === 'telegram' &&
              nativeEvidenceOwner(api, services.telegramOwner) === turn.owner) {
            turn.signal.throwIfAborted();
            return deferToAgent;
          }
        }
        const answer = await chat.answer(request, turn, liveConfig(turn.owner), quota);
        if (!answer) throw new Error('Fast answer unavailable');
        return plain(answer);
      },
      failure: localFleetNode() === 'bobserver' ? 'The fast model didn’t return an answer in time or the request failed.' :
        'The local Qwen route couldn’t answer. Check LiteLLM and the local model service.'
    },
  };
}

async function prepareTelegramSessionRecorder(api, cfg) {
  try {
    const agent = 'main';
    const session = api.runtime.channel.session;
    let failed = false;
    await session.recordInboundSession({
      storePath: session.resolveStorePath(cfg.session?.store, { agentId: agent }),
      sessionKey: 'agent:main:fo-startup-' + randomUUID(),
      ctx: {},
      createIfMissing: false,
      onRecordError() { failed = true; },
    });
    if (failed) throw new Error('Session startup preparation failed');
    api.logger.info('First Officer Telegram session writer ready.');
  } catch {
    api.logger.warn('First Officer could not prepare the Telegram session writer during startup.');
  }
}

export async function privateTextTurn(api, owner, liveConfig, ctx, call = telegramDirect, quota) {
  const cfg = liveConfig(owner);
  if (cfg.channels?.telegram?.apiRoot !== 'http://127.0.0.1:38742') throw new Error('Private relay missing');
  const fields = { fo_message_id: brokerMessage(ctx) };
  const signal = AbortSignal.timeout(64000);
  const request = async (extra) => {
    signal.throwIfAborted();
    return call(owner, () => cfg, 'foPrivateText', { ...fields, ...extra }, signal);
  };
  let result = await request({});
  if (result?.task && /^[0-9a-f]{32}$/.test(result.challenge)) {
    let prose = '';
    try {
      const evidence = typeof quota === 'function' ? await quota() : quota;
      prose = await renderPrivateText(api.runtime, result.task,
        AbortSignal.any([signal, AbortSignal.timeout(30000)]), evidence);
    } catch {
      // Resolve the waiting turn without supplying a usable draft.
    }
    result = await request({ challenge: result.challenge, prose });
  }
  if (result?.handled === false) return;
  if (result?.handled !== true || result.uncertain) throw new Error('Private reply unconfirmed');
  return { handled: true };
}

export function registerSegmentOne(api, commands, services) {
  const { incomingOwner, telegramOwner, statusTopic, parseRequest, controlIntent, routeFor } = services;
  const brokered = process.env.FO_STANDBY_TELEGRAM === '1';
  const stagedStandby = brokered && Boolean(process.env.FO_STANDBY_EPOCH);
  const currentConfig = () => api.runtime.config?.current?.() ?? api.config;
  const liveConfig = (owner) => {
    const cfg = currentConfig();
    if (telegramOwner(cfg, account) !== owner) throw new Error('Private owner is unavailable');
    return cfg;
  };
  const cfg = currentConfig();
  if (localFleetNode() === 'nucbox' && isLocalQuickChat(cfg) &&
      !cfg.agents?.list?.length && typeof api.registerService === 'function') {
    api.registerService({
      id: 'fo-telegram-session-prepare', start: () => prepareTelegramSessionRecorder(api, cfg), stop() {},
    });
  }
  const script = resolveCaptainStateScript(currentConfig());
  const verifyBrokerCandidate = async (job, owner) => {
    try {
      const current = await telegramDirect(owner, liveConfig, 'foProjectInspect', { request: job.request }, AbortSignal.timeout(4000));
      if (current?.request?.lane !== job.request.lane) throw new Error('Candidate identity changed');
      if (current.state !== 'patch-ready') return current;
      if (current.commit !== job.commit) return { ...job, state: 'invalid-artifact' };
      const result = await localState('verify-brokered-project', { request: current.request, commit: current.commit }, script);
      return { ...current, ...result };
    } catch {
      return { ...job, state: 'ci-unavailable' };
    }
  };
  const state = async (operation, data, turn) => {
    if (stagedStandby && ['project-daily-due', 'save-project-daily'].includes(operation)) {
      const owner = telegramOwner(currentConfig(), account);
      const method = operation === 'project-daily-due' ? 'foProjectDailyDue' : 'foProjectDailySave';
      return telegramDirect(owner, liveConfig, method, data ?? {}, AbortSignal.timeout(2500));
    }
    if (stagedStandby && operation === 'dispatch-project') {
      return telegramDirect(turn.owner, liveConfig, 'foProjectSubmit', {
        ...data, fo_message_id: brokerMessage(turn.ctx),
      }, turn.signal);
    }
    const view = await localState(operation, data, script);
    if (!stagedStandby || !['view', 'handoff'].includes(operation)) return view;
    try {
      const owner = telegramOwner(currentConfig(), account);
      const status = await telegramDirect(owner, liveConfig, 'foProjectStatus', {}, AbortSignal.timeout(2500));
      if (typeof status?.enabled !== 'boolean' || !Array.isArray(status?.jobs)) throw new Error('Unknown shared coding status');
      let jobs = status.jobs;
      if (operation === 'handoff') {
        const targets = jobs.filter((job) => job.state === 'patch-ready').slice(0, 2);
        const verified = await Promise.all(targets.map((job) => verifyBrokerCandidate(job, owner)));
        jobs = jobs.map((job) => verified.find((item) => item.request.lane === job.request.lane) ?? job);
      }
      return { ...view, activeProjectJobs: jobs, lastProjectDaily: status.lastDaily,
        sharedProjectStatus: status.enabled ? 'ready' : 'disabled' };
    } catch {
      return { ...view, sharedProjectStatus: 'unavailable' };
    }
  };
  const chat = createQuickChat(api.runtime, services.redacted, { requireLocal: localFleetNode() !== 'bobserver' });
  const taskStore = services.taskStore ?? createTaskStore();
  services.taskStore = taskStore;
  let continuity;
  try {
    continuity = openContinuityLedger(continuityLedgerPath(services)).ledger;
  } catch {
    services.nativeEvidence = false;
    continuity = createContinuityLedger();
    api.logger.warn('Continuity ledger could not be restored. Pending replies were left in place and were not resent.');
  }
  const registry = toolRegistry(api, commands, liveConfig, services, state, chat);
  const receiptOwner = () => services.nativeEvidence === true && !brokered &&
    currentConfig().plugins?.entries?.['andrea-evidence']?.config?.verifiedReleases === true
    ? nativeEvidenceOwner(api, telegramOwner) : undefined;
  const progress = createProgressReport({
    timezone: () => currentConfig().agents?.defaults?.userTimezone,
    read: services.readProjectProgress ?? readIntegrationProgress,
  });
  registry['grokbot-status'] = {
    async run(request, { owner, ctx }) {
      const allowed = () => !brokered && localFleetNode() === 'bobserver' &&
        (ctx.agentId ?? 'main') === 'main' && ctx.channelId === 'telegram' &&
        ctx.senderId === owner && ctx.conversationId === owner &&
        (ctx.accountId ?? account) === account && ctx.threadId == null &&
        liveConfig(owner).skills?.entries?.andrea_grokbot?.enabled === true &&
        (services.grokbot ? services.grokbot.owner === owner :
          installedDirectRoute() && process.env.FO_GROKBOT_OWNER === owner);
      if (request.unavailable || !allowed()) return plain(grokbotUnavailable);
      const dir = inboxPath(owner, Boolean(services.grokbot), services.grokbot?.home);
      const text = await showHandoffs(dir, request.id, 4);
      return plain(allowed() ? text : grokbotUnavailable);
    },
    failure: grokbotUnavailable,
  };
  const statusEnabled = () => !brokered && localFleetNode() === 'bobserver' &&
    currentConfig().skills?.entries?.andrea_status?.enabled === true;
  const statusUnavailable = 'Status is unavailable right now.';
  const statusPaused = 'Status checks are paused right now.';
  const statusClarification = 'I don’t recognize that project. Which project do you mean?';
  const statusAmbiguous = 'That project name matches more than one project. Which project do you mean?';
  const statusEmpty = 'Which project do you want the status for? Please name a project.';
  registry['andrea-status'] = {
    async run(request, { owner, ctx, signal }) {
      const allowed = () => statusEnabled() && telegramOwner(currentConfig(), account) === owner &&
        (ctx.agentId ?? 'main') === 'main' && ctx.channelId === 'telegram' &&
        ctx.senderId === owner && ctx.conversationId === owner &&
        (ctx.accountId ?? account) === account && ctx.threadId == null;
      if (request.unavailable || !allowed()) return plain(statusUnavailable);
      if (request.topic === 'unknown-project') return plain(statusClarification);
      if (request.topic === 'ambiguous-project') return plain(statusAmbiguous);
      if (request.topic === 'empty-project') return plain(statusEmpty);
      const mixed = request.topic.includes('+unknown') ? mixedStatusTopic(request.topic) : undefined;
      if (request.topic.includes('+unknown') && !mixed) return plain(statusUnavailable);
      const read = services.readAndreaStatus ?? (installedDirectRoute() && readAndreaStatus);
      const missing = request.topic === 'status' ? statusPaused : statusUnavailable;
      if (!read) return plain(missing);
      let answer;
      try {
        answer = await read(mixed ?? request.topic, signal);
      } catch {
        api.logger.warn('Andrea status reader failed.');
      }
      if (!allowed()) return plain(statusUnavailable);
      if (typeof answer === 'string' && answer.trim()) {
        return plain(mixed ? answer + '\n\n' + statusClarification : answer);
      }
      return plain(missing);
    },
    failure: statusPaused,
  };
  registry['drive-search'] = {
    async run(request, { owner, ctx, signal }) {
      const allowed = () => !brokered && localFleetNode() === 'bobserver' &&
        (ctx.agentId ?? 'main') === 'main' && ctx.channelId === 'telegram' &&
        ctx.senderId === owner && ctx.conversationId === owner &&
        (ctx.accountId ?? account) === account && ctx.threadId == null &&
        liveConfig(owner).skills?.entries?.andrea_drive?.enabled === true;
      if (request.unavailable || !allowed()) return plain(driveUnavailable);
      // Bind the host's Drive grant to a specific owner independently of the
      // Telegram allowlist. No credentials or transport come from the request.
      const drive = services.drive ?? (installedDirectRoute() && {
        owner: process.env.FO_DRIVE_OWNER, token: process.env.FO_DRIVE_METADATA_TOKEN,
        detailFolderIds: process.env.FO_DRIVE_DETAIL_FOLDER_IDS,
      });
      if (!drive || drive.owner !== owner || !drive.token) return plain(driveUnavailable);
      if (!request.query) return plain('Which file name should I search for in Drive? Send a new message like “Find Lease in Drive”.');
      let hint = '';
      const text = await searchDrive(request.query, signal, drive.token, drive.read, {
        detailFolderIds: drive.detailFolderIds,
        onMore() { hint = '\n\nThere may be more matches. Try a longer file name.'; },
      });
      return plain(allowed() && drive.owner === owner ? text + hint : driveUnavailable);
    },
    failure: driveUnavailable,
  };
  registry['project-progress'] = {
    async run(request, turn) {
      if (request.unavailable) return plain('Project evidence is unavailable in this session.');
      // The regular gateway keeps the existing private dispatch and does not
      // expose any new tool to the model. Only root can enable this path.
      const direct = !brokered && services.nativeEvidence !== true &&
        turn.owner && installedDirectRoute();
      const authorized = () => turn.owner && (direct
        ? telegramOwner(currentConfig(), account) === turn.owner
        : receiptOwner() === turn.owner);
      if (direct && !authorized()) throw new Error('Project permission changed');
      if (!direct && !authorized()) return plain(await progress.run(request, turn));
      const answer = await progress.run(request, turn, async signal => {
        if (!authorized()) return;
        return readHostRelease(signal, direct);
      });
      if (!authorized()) throw new Error('Project permission changed');
      return plain(answer);
    },
    failure: 'Project evidence is unavailable. I couldn’t verify the requested changes.',
  };
  if (stagedStandby) {
    for (const kind of ['remember', 'recall', 'memory-confirm']) {
      registry[kind] = {
        run: (request, turn) => brokerMemory(request, turn, liveConfig),
        failure: 'Shared private memory is unavailable. I couldn’t verify this request.',
      };
    }
    registry.standby = { run: async () => plain(
      'This standby session can answer chat and live status. Interactive approvals and dispatch need the primary project state.',
    ) };
  }
  if (services.getGithub) {
    const readCI = localFleetNode() === 'bobserver' ? services.getGithub : readIntegrationGithub;
    const projectBrief = localFleetNode() === 'bobserver' ? undefined : createProjectBrief({
      config: () => state('local-projects'),
      read: readProjectGithub,
      record: stagedStandby ? undefined : (recommendation) => state('record-project-recommendation', recommendation),
      check(project, get) {
        const repository = 'repos/' + project.repo;
        return projectCI(repository, project.pr, project.checks,
          (path) => get(path.slice(repository.length + 1)));
      },
    });
    const captain = createCaptain({
      registry, get: readCI, state, projectBrief, dailyProjects: Boolean(projectBrief), inspectProjectJobs: !stagedStandby,
    });
    registry.captain = {
      run: async (request, turn) => plain(await captain.run(request, turn)),
      failure: 'Captain state or evidence is unavailable. Check “captain status” before retrying.',
    };
    let monitor;
    let checking = false;
    api.registerService({
      id: 'fo-captain-monitor',
      start() {
        if (monitor) return;
        monitor = setInterval(async () => {
          if (checking) return;
          checking = true;
          try {
            await captain.tick((text, owner) => telegramSend(api, owner, liveConfig, text, AbortSignal.timeout(4000)));
          } catch {
            api.logger.warn('Captain monitor could not verify its current state or delivery.');
          } finally {
            checking = false;
          }
        }, 5000);
        monitor.unref();
      },
      stop() {
        clearInterval(monitor);
        monitor = undefined;
      },
    });
    let projectMonitor;
    api.registerService({
      id: 'fo-captain-project-monitor',
      start() {
        if (projectMonitor) return;
        projectMonitor = setInterval(() => captain.tickProject().catch(() =>
          api.logger.warn('Project Captain could not verify the current worker result.')), 15_000);
        projectMonitor.unref();
      },
      stop() {
        clearInterval(projectMonitor);
        projectMonitor = undefined;
      },
    });
  }
  const dispatch = createDispatch({
    authorize(event, ctx) {
      const cfg = currentConfig();
      if ((ctx.accountId ?? account) === account && ctx.threadId == null && incomingOwner(cfg, event, ctx)) {
        return telegramOwner(cfg, account);
      }
    },
    classify(text, event, ctx, owner) {
      const topic = andreaStatusTopic(text);
      let followUp = false;
      const classified = topic && statusEnabled() ? {
        kind: 'andrea-status', topic, unavailable: event.isGroup !== false ||
          Boolean(event.media?.length || event.mediaStagingPending || event.replyToBody),
      } : classifyRequest(text, {
        legacyStatus: statusTopic, legacyRequest: parseRequest, isControl: controlIntent,
        isSimple(raw) {
          followUp = isLocalQuickChat(currentConfig()) && quickFollowUp(raw, routeFor, event);
          return followUp || standaloneSimple(raw, routeFor, event);
        },
      });
      const request = registry['text-draft'].route(classified, event, ctx, owner);
      if (request?.kind !== 'project-progress') progress.clear();
      else if (brokered || localFleetNode() !== 'bobserver' || ctx.channelId !== 'telegram' ||
          event.isGroup !== false || event.media?.length || event.mediaStagingPending) {
        progress.clear();
        return { ...request, unavailable: true };
      }
      if (request?.kind === 'grokbot-status' && (event.isGroup !== false || event.media?.length ||
          event.mediaStagingPending || event.replyToId || event.replyToBody)) request.unavailable = true;
      if (request?.kind === 'drive-search') {
        if (event.isGroup !== false || event.media?.length || event.mediaStagingPending) request.unavailable = true;
        if (event.replyToBody) request.query = undefined;
      }
      if (stagedStandby && (!request ||
          request.kind === 'captain' && !['role', 'brief', 'decisions', 'handoff', 'help', 'advance-project'].includes(request.action))) {
        return { kind: 'standby' };
      }
      if (request?.kind !== 'simple') {
        chat.clear();
        return request;
      }
      return { ...request, followUp };
    },
    acknowledge: (owner, ctx, signal) => acknowledge(api, owner, liveConfig, signal, ctx, brokered),
    projectDelivery: !stagedStandby && ['nucbox', 'mac-mini'].includes(localFleetNode())
      ? projectTelegramDelivery(state, liveConfig, brokered) : undefined,
    registry,
    warn: (line) => api.logger.warn(line),
    continuity,
    onDeferred: (ctx, id, owner) => trackDeferred(api, ctx, id, owner, continuity),
  });
  // The existing inbound safety hook runs at 250. Guarded operations retain
  // their handlers because control requests pass through to them.
  const ordinary = observeDirectReplies(api, dispatch);
  if (!brokered && localFleetNode() === 'bobserver' && cfg.channels?.telegram?.apiRoot === 'http://127.0.0.1:38742') {
    api.on('before_dispatch', async (event, ctx) => {
      const config = currentConfig();
      if ((ctx.accountId ?? account) !== account || ctx.threadId != null || event.isGroup ||
          !incomingOwner(config, event, ctx) || typeof event.content !== 'string' || !event.content.trim() ||
          event.media?.length || event.mediaStagingPending) return ordinary(event, ctx);
      const owner = telegramOwner(config, account);
      // The optional pilot also recognizes “Draft a text to …”. Reserve local
      // reviews and reminders before it can look up a chat. Other owner turns
      // retire the card even if the pilot handles them without falling through.
      if (textDraftRequest(event.content) || registry['text-draft'].route(undefined, event, ctx, owner)) {
        return ordinary(event, ctx);
      }
      try {
        const quota = async () => {
          const decision = await resolveQuotaEvidenceForModel(services);
          if (!decision.ok) throw routeRejection(userFacingQuotaReason(decision.reason));
          return decision.evidence;
        };
        const result = await privateTextTurn(api, owner, liveConfig, ctx, undefined, quota);
        if (result) return result;
      } catch {
        api.logger.warn('Private Telegram turn could not be verified.');
        return { handled: true, text: 'I couldn’t verify the request. Check Messages before trying again.' };
      }
      return ordinary(event, ctx);
    }, { priority: 240, timeoutMs: 135_000 });
  } else {
    api.on('before_dispatch', ordinary, { priority: 240, timeoutMs: 65_000 });
  }
  const reportMissed = (rows) => {
    for (const row of rows) {
      api.logger.warn('Missed reply ' + (row.messageId || row.updateId) + ' during ' + row.phase + '. Not resent.');
    }
  };
  try {
    reportMissed(continuity.correlate(Date.now()));
  } catch {
    api.logger.warn('Continuity missed-reply check failed. Pending replies were not resent.');
  }
  if (typeof api.registerService === 'function') {
    let timer;
    api.registerService({
      id: 'fo-continuity-monitor',
      start() {
        if (timer) return;
        timer = setInterval(() => {
          try { reportMissed(continuity.correlate(Date.now())); }
          catch { api.logger.warn('Continuity missed-reply check failed. Pending replies were not resent.'); }
        }, 30_000);
        timer.unref?.();
      },
      stop() {
        clearInterval(timer);
        timer = undefined;
      },
    });
  }
}
