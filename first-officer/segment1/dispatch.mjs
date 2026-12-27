import { chatUnavailableReply, classifyStandby, continuityKey, normalizePunctuation, stripRoutingNotices, userFacingQuotaReason } from './continuity.mjs';
import { centralStatusTimes } from './tools.mjs';
import { formatNwsForecast, resolveUsCity } from './weather.mjs';

const textLimit = 1800;
const device = /\b(?:bobserver|mac[ -]?mini|nuc[ -]?box|mac[ -]?book(?: pro)?)\b/;
const readQuestion = /^(?:(?:please|first officer)[ ,]+)?(?:what|which|is|are|how|any|show|check|list|give|tell|do i|can you)\b/;
// Preserve the read-only route with common vowel and repeated-letter misspellings.
const textSummaryRequest = /^(?:(?:can|could) you )?sum{1,3}[ae]ri[sz]e (?:my )?(?:recent )?(?:texts?|text messages|imessages?|sms)$/;
const andreaAddress = /^@andrea(?=$|[ ,:]|[?!]+$)[,:]? */;
const andreaRecentRequest = /^(?:what (?:are|were)|show(?: me)?|read|catch me up on|what did i miss in) (?:my )?(?:recent )?(?:texts?|text messages|imessages?|sms)$/;
const dallasWeatherFillers = new Set([
  'please', 'can', 'could', 'would', 'you', 'tell', 'show', 'check', 'give', 'get',
  'what', "what's", 'whats', 'how', "how's", 'hows', 'is', 'are', 'will', 'do', 'does',
  'me', 'the', 'a', 'an', 'in', 'for', 'of', 'to', 'on', 'at', 'be', 'going', 'like',
  'it', 'there', 'any', 'look', 'looking', 'about',
  'dallas', 'tx', 'texas',
  'today', 'tomorrow', 'tonight', 'now', 'outside', 'right', 'currently', 'this',
  'morning', 'afternoon', 'evening',
  'weather', 'forecast', 'temperature',
  'rain', 'raining', 'rainy', 'snow', 'snowing', 'snowy', 'wind', 'windy', 'chance',
  'hot', 'cold', 'humid', 'humidity', 'sunny', 'cloudy', 'freezing',
]);
const weatherNouns = new Set(['weather', 'forecast', 'temperature']);
const weatherConditions = new Set([
  'rain', 'raining', 'rainy', 'snow', 'snowing', 'snowy', 'wind', 'windy',
  'hot', 'cold', 'humid', 'sunny', 'cloudy', 'freezing',
]);
const weatherContext = new Set(['will', 'going', 'chance', 'today', 'tomorrow', 'tonight', 'outside', 'is', 'be']);
const weatherExclusion = /\b(?:rain\s*checks?|wind(?:ing)?\s+(?:down|up)|snowballs?|brainstorm\w*|cold\s+feet|cold\s+shoulder)\b/;
const weatherNegation = /\b(?:do not|don't|dont|never|no need to)\b/;

// Dallas-only local lookup. Extra tokens, other cities, negations, and idioms stay off this route.
export function classifyDallasWeather(ask) {
  if (typeof ask !== 'string' || !ask) return;
  if (weatherNegation.test(ask) || weatherExclusion.test(ask)) return;
  const tokens = ask.replace(/,/g, ' ').split(' ').filter(Boolean);
  if (!tokens.length || tokens.some((token) => !dallasWeatherFillers.has(token))) return;
  if (!tokens.includes('dallas')) return;
  const hasNoun = tokens.some((token) => weatherNouns.has(token));
  const hasCondition = tokens.some((token) => weatherConditions.has(token));
  const hasContext = tokens.some((token) => weatherContext.has(token));
  if (!hasNoun && !(hasCondition && hasContext)) return;
  return { kind: 'weather', day: tokens.includes('tomorrow') ? 'tomorrow' : 'today' };
}

// Any other US city, or an explicit miss. Runs after the Dallas fast path.
// Same strictness as Dallas: every token must be a filler, weather word, or
// (when a city resolves) part of that city's name, so a weather mention
// buried in an unrelated or compound sentence is left alone. A single
// leftover token with no recognized city reads as an unknown or non-US
// place; that and a recognized-but-unlisted city both stay off the model
// route with an explicit unavailable reply instead of a guess.
export function classifyUsWeather(ask) {
  if (typeof ask !== 'string' || !ask) return;
  if (weatherNegation.test(ask) || weatherExclusion.test(ask)) return;
  const tokens = ask.replace(/,/g, ' ').split(' ').filter(Boolean);
  if (!tokens.length) return;
  const city = resolveUsCity(ask);
  const cityTokens = city ? new Set(city.split(' ')) : undefined;
  const extra = tokens.filter((token) => !dallasWeatherFillers.has(token) && !cityTokens?.has(token));
  if (city ? extra.length > 0 : extra.length > 1) return;
  const hasNoun = tokens.some((token) => weatherNouns.has(token));
  const hasCondition = tokens.some((token) => weatherConditions.has(token));
  const hasContext = tokens.some((token) => weatherContext.has(token));
  if (!hasNoun && !(hasCondition && hasContext)) return;
  const day = tokens.includes('tomorrow') ? 'tomorrow' : 'today';
  if (city) return { kind: 'weather-us', day, city };
  return { kind: 'weather-unavailable' };
}

export const nodeIds = ['bobserver', 'mac-mini', 'nucbox', 'macbook-pro'];

// Only full, read-only utterances. Do not extract a fragment from an instruction.
function progressRequest(ask) {
  if (['what went live', 'what is still stuck', "what's still stuck", 'and andrea', 'how about andrea',
    'how far did we get on bandduder', 'and bandduder'].includes(ask)) {
    const focus = ask.endsWith('bandduder') ? 'outside' : ask.endsWith('andrea') ? 'andrea'
      : ask.endsWith('live') ? 'live' : 'blocked';
    return { kind: 'project-progress', focus };
  }
  const clean = ask.replace(/^did we make (?:any )?/, '').replace(/^(?:good[,.]? )?(?:i )?just wanted to (?:see|know) if you can /, 'can you ')
    .replace(/^(?:can|could) you (?:summari[sz]e |tell me |show me )?/, '');
  const match = /^(?:what (?:changed|got done|did we (?:finish|get done))|(?:see |show me )?(?:real )?progress (?:in|on) (?:all )?(?:our |my )?projects?(?: work)?|(?:our |my )?project progress) (overnight|overnite|since midnight|(?:in |over )?(?:the )?last 48 hours)(?: and what went live)?$/.exec(clean);
  if (!match) return;
  const period = match[1].endsWith('hours') ? '48h' : match[1] === 'since midnight' ? 'today' : 'overnight';
  return { kind: 'project-progress', period };
}

function driveRequest(raw) {
  if (raw.length > 320 || /[\p{Cc}\p{Zl}\p{Zp}]/u.test(raw)) return;
  const ask = raw.replace(/^@?andrea(?:[,:] *| +)/i, '')
    .replace(/^(?:(?:can|could|would) you )?(?:please )?/i, '').replace(/[?.!]$/, '');
  const named = /^find (?:a |the |my )?file (?:in|on) (?:my )?(?:google )?drive (?:named|called) (.+)$/i.exec(ask);
  const match = named ??
    /^find (.+) (?:in|on) (?:my )?(?:google )?drive$/i.exec(ask) ??
    /^search (?:my )?(?:google )?drive for (.+)$/i.exec(ask);
  if (!match) return;
  const subject = match[1].trim();
  if (!named && /^(?:a |the |my )?file$/i.test(subject)) return { kind: 'drive-search' };
  // Preserve literal titles after "named"/"called" or inside quotes.
  const literal = named?.[1] ?? /^(?:a |the |my )?file (?:named|called) (.+)$/i.exec(subject)?.[1];
  const query = (literal ?? subject.replace(/^(?:(?:the|my|a) file |(?:the|my) )/i, '').replace(/ file$/i, ''))
    .trim().replace(/^["“](.+)["”]$/, '$1').replace(/^['‘](.+)['’]$/, '$1');
  if (!query || query.length > 200 || /(?:\b(?:and|then)\b|[,;]) +(?:send|share|edit|delete|move|rename|forward)\b/i.test(query)) return;
  return { kind: 'drive-search', query };
}

export function captainRequest(raw) {
  const normalized = raw.trim().toLowerCase().replace(/[?.!]+$/, '').replace(/ +/g, ' ');
  const daily = { 'brief me': 'brief', 'what needs me': 'decisions', handoff: 'handoff', 'captain status': 'role' };
  if (Object.hasOwn(daily, normalized)) return { kind: 'captain', action: daily[normalized] };
  const task = /^captain this:\s*(?:verify|review|check) (?:the )?ci for (?:integration )?pr #?([1-9]\d{0,7})$/.exec(normalized);
  if (task) return { kind: 'captain', action: 'task', pr: Number(task[1]) };
  const project = /^captain this: advance ([a-z0-9][a-z0-9_.-]{0,99}\/[a-z0-9_-][a-z0-9_.-]{0,99}) #([1-9]\d{0,7})$/.exec(normalized);
  if (project) return { kind: 'captain', action: 'advance-project', repository: project[1], issue: Number(project[2]) };
  const grant = /^captain grant integration-ci epoch ([1-9]\d{0,12})$/.exec(normalized);
  if (grant) return { kind: 'captain', action: 'grant', epoch: Number(grant[1]) };
  const control = /^captain (pause|handback) epoch ([1-9]\d{0,12})$/.exec(normalized);
  if (control) return { kind: 'captain', action: control[1], epoch: Number(control[2]) };
  if (/^captain\b/.test(normalized)) return { kind: 'captain', action: 'help' };
}

function memoryRequest(raw, ask) {
  const remembering = /^remember\b/.test(ask);
  const prefix = /^(?:please\s+)?(?:remember|what did i tell you about|what do you remember about|do you remember about|recall)\s+/i;
  if (!prefix.test(raw)) return { kind: remembering ? 'remember' : 'recall' };
  const args = raw.replace(prefix, '');
  const topic = (value) => /^[a-z][a-z0-9_ -]{0,62}$/i.test(value ?? '')
    ? value.toLowerCase().trim().replace(/ +/g, '-') : undefined;
  if (!remembering) return { kind: 'recall', args: topic(args.replace(/[?.!]+$/, '')) };
  const fact = /^(?:that\s+)?(?:my\s+)?([a-z][a-z0-9_ -]{0,62}?)\s+(?:is|are)\s+(\S[^\r\n]*)$/i.exec(args);
  const named = /^([a-z][a-z0-9_ -]{0,62})\s*:\s*(\S[^\r\n]*)$/i.exec(args);
  const pair = named ?? fact;
  if (pair) return { kind: 'remember', args: topic(pair[1]) + ': ' + pair[2] };
  const simpleTopic = topic(args);
  return { kind: 'remember', args: simpleTopic ? simpleTopic + ': ' + args : undefined };
}

export function classifyRequest(input, { legacyStatus, legacyRequest, isControl, isSimple }) {
  if (typeof input !== 'string' || !input.trim()) return;
  const raw = input.trim();
  const text = raw.slice(0, textLimit).toLowerCase().replace(/[’‘]/g, "'").replace(/\s+/g, ' ');
  const ask = text.replace(/[?.!]+$/, '').replace(/^please +/, '');
  const progress = raw.length <= 240 && !/[\r\n]/.test(raw) && progressRequest(ask.replace(/^@?andrea(?:[,:] *| +)/, '').replace(/^please +/, ''));
  if (progress) return progress;
  const drive = driveRequest(raw);
  if (drive) return drive;
  const andrea = andreaAddress.exec(text);
  if (andrea) {
    const operation = ask.slice(andrea[0].length).replace(/^please +/, '');
    return { kind: raw.length <= textLimit && (textSummaryRequest.test(operation) || andreaRecentRequest.test(operation))
      ? 'texts' : 'andrea-help' };
  }
  const weather = raw.length <= textLimit ? classifyDallasWeather(ask) : undefined;
  if (weather) return weather;
  const usWeather = raw.length <= textLimit ? classifyUsWeather(ask) : undefined;
  if (usWeather) return usWeather;
  const captain = captainRequest(raw);
  if (captain) return captain;
  if (/^confirm memory [0-9a-f]{16}$/.test(text)) return { kind: 'memory-confirm' };
  if (/^(?:remember|what did i tell you about|(?:what do you|do you) remember about|recall)\b/.test(ask)) {
    return memoryRequest(raw, ask);
  }
  if (isControl(raw) || /^local ci status$/.test(ask)) return;
  if (textSummaryRequest.test(ask)) {
    return { kind: 'texts' };
  }
  const legacy = raw.length <= textLimit ? legacyRequest(raw) : undefined;
  if (legacy?.kind === 'github') return { ...legacy, kind: 'github-pr' };
  if (legacy?.kind === 'draft' || legacy?.kind === 'draft-help') return;
  const standby = classifyStandby(raw);
  if (standby) return standby;

  const question = readQuestion.test(text);
  const github = /\b(?:github|prs?|pull requests?|ci|checks)\b/;
  const openPrs = /\b(?:open (?:prs|pull requests)|(?:prs|pull requests) (?:are )?open|my (?:prs|pull requests))\b/;
  if (openPrs.test(ask) && (question || /^(?:(?:all|my|github) )?open (?:prs|pull requests)\b|^my (?:prs|pull requests)\b/.test(ask))) {
    return { kind: 'github-open' };
  }
  if (question && /\bquotas?\b|\b(?:codex|claude|minimax|gemini) (?:usage|limits)\b/.test(text) ||
      legacy?.kind === 'quota' || /^(?:quotas?|(?:current )?quota status|usage limits)$/.test(ask)) {
    return { kind: 'quota' };
  }

  const subject = raw.length <= textLimit ? legacyStatus(raw) : undefined;
  if (subject === 'all') return { kind: 'overview' };
  if (legacy?.kind === 'gate' || subject === 'gates' ||
      /\b(?:gates?|fullgate)\b/.test(ask) && /\b(?:status|running|current|active)\b/.test(ask) && !/\bdemo\b/.test(ask)) {
    return { kind: 'gate' };
  }
  if (nodeIds.includes(subject)) return { kind: 'fleet', node: subject };
  if (subject === 'load') return { kind: 'fleet', localOnly: true };
  if (legacy?.kind === 'running' || ['cluster', 'lanes'].includes(subject) ||
      /^(?:what(?:'s| is) running|fleet status|fleet load|cluster load|current load)\b/.test(ask) ||
      question && /\b(?:machines?|nodes?|fleet|cluster|load average|cpu load)\b/.test(ask) &&
        /\b(?:load|running|status|busy|health)\b/.test(ask)) {
    return { kind: 'fleet' };
  }
  if (question && device.test(ask) && /\b(?:load|running|busy|status)\b/.test(ask)) return { kind: 'fleet' };
  if (github.test(ask) && /\b(?:current|latest|running|green|passing|failed|failing|status|checks|builds|right now)\b/.test(ask)) {
    return { kind: 'github-help' };
  }
  if (legacy || subject || raw.length > textLimit) return;
  if (/\b(?:gates?|fullgate|fleet|cluster load|quotas?|github|load averages?)\b/.test(ask) &&
      /\b(?:current|latest|status|running|remaining|live|today|update|right now)\b/.test(ask)) {
    return { kind: 'status-help' };
  }
  if (isSimple(raw)) return { kind: 'simple', prompt: raw };
}

export const budgets = Object.freeze({ acknowledgment: 1500, simple: 60_000, status: 18_000 });

export async function bounded(ms, work) {
  const controller = new AbortController();
  let timer;
  try {
    return await Promise.race([
      new Promise((_, reject) => {
        timer = setTimeout(() => {
          const error = new Error('First Officer step exceeded its deadline');
          controller.abort(error);
          reject(error);
        }, ms);
      }),
      Promise.resolve().then(() => work(controller.signal)),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

const statusKinds = new Set(['andrea-status', 'repo', 'github-open', 'github-pr', 'gate', 'fleet', 'overview', 'quota']);

// The reader validates a fixed set of aggregate lines. Keep its wire format
// intact and put missing coverage next to the result on the phone.
function ownerTextSummary(text) {
  const [scope, ...lines] = text.split('\n');
  if (!scope.startsWith('Andrea · ')) return text;
  const index = lines.findIndex(line => /^\d+ incoming, \d+ outgoing across \d+ recent conversations?\.$/.test(line) ||
    line.startsWith('Private text history could not be read.') ||
    line === 'Andrea returned no recent previews in the chats checked.');
  if (index < 0) return text;
  const [result] = lines.splice(index, 1);
  const answer = result.replace('across 1 recent conversations.', 'across 1 recent conversation.')
    .replace('Andrea returned no recent previews in the chats checked.', 'No recent previews in the chats I checked.');
  const coverage = [], details = [];
  for (const line of lines) {
    const failed = /^Andrea could not read ([1-4]) of the selected conversations\.$/.exec(line);
    if (failed) coverage.push(failed[1] + (failed[1] === '1' ? ' unreadable chat' : ' unreadable chats'));
    else if (line === 'Checked the four most recent conversations.') coverage.push('four most recent chats only');
    else if (line === 'Andrea returned a partial chat list.') coverage.push('partial chat list');
    else if (line.startsWith('May need your reply · ')) {
      details.push(line.replace(/ in ([1-4]) conversations?/g, ' ($1)'));
    } else if (details.at(-1)?.startsWith('Latest incoming · ') &&
        /^(?:It came after your last outgoing message|You posted in that conversation)/.test(line)) {
      details[details.length - 1] += ' ' + line.replace('outgoing message in that conversation.', 'outgoing message.');
    } else details.push(line);
  }
  // The reader puts general topics first, then the latest message and
  // possible follow-ups. Keep those and any coverage warning together.
  if (coverage.length) details.push('Limits · ' + coverage.join(', ') + '.');
  const source = scope.replace('activity in approved group chats', 'approved group chats')
    .replace(' from the last 48 hours.', ', last 48 hours.');
  // Five short lines fit the phone. Say so when the general topics do not.
  const omitted = details.slice(0, -3);
  const note = !omitted.length ? '' :
    omitted[0].startsWith('Topics · ') ? ' Topics not shown.' : ' Activity not shown.';
  return [answer, source + note, ...details.slice(-3)].join('\n');
}

function ownerText(kind, text, request) {
  if (kind === 'simple' || statusKinds.has(kind)) {
    text = centralStatusTimes(stripRoutingNotices(text), request, { preserveLiteral: kind === 'simple' });
    if (!text) return kind === 'simple' ? chatUnavailableReply : 'I couldn’t check that status right now.';
    if (kind !== 'simple') text = text.replace(/^GitHub · (\d+ open PRs?) at /, '$1 on GitHub at ');
  }
  if (kind === 'texts') text = ownerTextSummary(text);
  return normalizePunctuation(text);
}

// Internal result only. The downstream agent still owes a final reply.
export const deferToAgent = Symbol('deferToAgent');

export function createDispatch({ authorize, classify, acknowledge, registry, warn, projectDelivery, timing = budgets, continuity, onDeferred } = {}) {
  return async (event, ctx) => {
    const owner = authorize(event, ctx);
    if (!owner || typeof event.content !== 'string' || !event.content.trim()) return;
    const request = classify(event.content, event, ctx);
    let delivery;
    if (projectDelivery && request?.kind === 'captain' && ['advance-project', 'handoff'].includes(request.action)) {
      try {
        delivery = await projectDelivery.reserve(owner, ctx);
      } catch {
        warn('Project Captain delivery reservation could not be verified.');
      }
      if (!delivery) return { handled: true };
    }
    let trackedId;
    let delivered = false;
    if (continuity && request) {
      const key = continuityKey(ctx);
      if (key) {
        let prior;
        try {
          prior = continuity.begin(key.id, { source: key.source });
        } catch {
          warn('Continuity checkpoint unavailable. Request held without retry.');
          return { handled: true };
        }
        if (!prior.fresh) return { handled: true };
        if (prior.tracked) trackedId = key.id;
      }
    }
    // Ack and work start together. Only the ack deadline can delay a fast result.
    const ack = bounded(timing.acknowledgment, (signal) => acknowledge(owner, ctx, signal))
      .catch(() => warn('First Officer Telegram acknowledgment failed or timed out.'));
    if (!request) {
      void ack;
      return;
    }

    const entry = registry[request.kind];
    const progress = request.kind === 'project-progress' ? { ack } : undefined;
    const deadline = request.kind === 'simple' ? timing.simple : timing.status;
    let final;
    try {
      final = entry
        ? await bounded(deadline, (signal) => entry.run(request, { owner, ctx, signal, delivery, progress })).catch((error) => {
          warn('First Officer request failed or timed out (' + request.kind + ').');
          if (error?.code === 'route-rejected' && typeof error.message === 'string') {
            return { text: userFacingQuotaReason(error.message) };
          }
          return { text: progress?.superseded ?? entry.failure ?? 'The live First Officer request failed.' };
        })
        : { text: 'The First Officer tool for this request is unavailable.' };
      await ack;
      if (request.kind === 'simple' && final === deferToAgent) {
        // Leave dispatch pending until the downstream final has a receipt.
        if (trackedId) onDeferred?.(ctx, trackedId, owner);
        return;
      }
      // Private approval cards are rendered separately by the relay.
      if (typeof final?.text === 'string') final = { ...final, text: ownerText(request.kind, final.text, event.content) };
      if (delivery) {
        try {
          await projectDelivery.deliver(delivery, owner, final.text, ctx);
          delivered = true;
        } catch {
          warn('Project Captain final delivery could not be confirmed. Check the original receipt.');
        }
        return { handled: true };
      }
      delivered = typeof final?.text === 'string' && Boolean(final.text.trim());
      return { handled: true, ...final };
    } finally {
      if (trackedId && final !== deferToAgent) {
        continuity.finish(trackedId, final);
        // Acceptance means this process produced or confirmed the final reply.
        // A row left in dispatch or result is still pending and must not be resent.
        if (delivered) continuity.accept(trackedId);
      }
    }
  };
}

// Downtown Dallas. Only the fixed NWS grid is contacted, never a user-supplied URL.
export async function dallasForecast(day, signal, read = fetch, now = Date.now()) {
  const response = await read('https://api.weather.gov/gridpoints/FWD/89,104/forecast', {
    headers: { 'User-Agent': 'Andrea-forecast/1.0 (github.com/rupret007/Cursor-OpenClaw-Integration)' },
    redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
  });
  if (!response.ok) throw new Error('Forecast unavailable');
  const { properties } = await response.json();
  return formatNwsForecast('Dallas', day, properties, now);
}
