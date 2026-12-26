
import { bounded } from './dispatch.mjs';

const repository = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}$/;
const number = (value) => Number.isSafeInteger(value) && value > 0 && value < 100_000_000;
const label = (value) => typeof value === 'string' && /^[\p{L}\p{N}][\p{L}\p{N} .,'()/&_-]{0,119}$/u.test(value);
const rank = (value) => Number.isInteger(value) && value >= 0 && value <= 3;
const sha = /^[a-f0-9]{40}$/;
const nextActions = {
  investigate: 'Inspect acceptance checks and propose a bounded change',
  fix: 'Inspect the failing checks and propose a bounded fix',
  verify: 'Verify the milestone’s acceptance checks against the current commit',
  wait: 'Wait for terminal CI on the current commit',
  refresh: 'Refresh the GitHub issue, PR, or CI evidence',
  blocked: 'Resolve the open dependency',
  closed: 'Confirm the milestone outcome and set the next one',
  working: 'Continue the existing coding run through verification',
  review: 'Review the verified patch against the milestone’s acceptance checks',
  stale: 'Candidate evidence is stale or unavailable. Refresh the issue, candidate commit and base before proceeding',
};

function validChecks(checks) {
  return Array.isArray(checks) && checks.length > 0 && checks.length <= 6 &&
    checks.every(label) && new Set(checks).size === checks.length;
}

function validProject(project) {
  return project && repository.test(project.repo ?? '') && number(project.issue) &&
    [project.goal, project.milestone, project.owner, project.acceptance].every(label) &&
    ['impact', 'urgency', 'risk'].every((key) => rank(project[key])) &&
    (project.pr === undefined || number(project.pr) && validChecks(project.checks)) &&
    Array.isArray(project.dependencies) && project.dependencies.length <= 3 &&
    project.dependencies.every((id) => number(id) && id !== project.issue) &&
    new Set(project.dependencies).size === project.dependencies.length &&
    project.scope === 'read-only';
}

async function issueState(read, repo, id, signal) {
  const row = await read(repo, 'issues/' + id, signal);
  if (row?.number !== id || row.pull_request ||
      row.repository_url?.toLowerCase() !== 'https://api.github.com/repos/' + repo.toLowerCase() ||
      !['open', 'closed'].includes(row.state)) throw new Error('Issue identity unavailable');
  return row.state;
}

async function inspectWork(project, job, check, get, verifyCandidate) {
  if (['reserved', 'running'].includes(job.state)) return { project, action: 'working' };
  const stale = { project, action: 'stale' };
  const { request, commit } = job;
  if (request.issue !== project.issue || !sha.test(request.head) || !sha.test(commit) || commit === request.head ||
      !['patch-ready', 'ci-pending', 'verified'].includes(job.state)) return stale;

  // A brokered worker only supplies a commit. The private verifier binds it to the issue and current base.
  if (!project.pr && job.state === 'patch-ready') {
    const proof = await verifyCandidate?.({ request, commit });
    if (!verifyCandidate || proof?.state === 'patch-ready') return { project, action: 'verify', commit };
    if (!number(proof?.pr) || !['verified', 'ci-pending'].includes(proof.state)) return stale;
    const passed = proof.state === 'verified';
    return { project: { ...project, pr: proof.pr }, head: commit,
      action: passed ? 'review' : 'verify', ci: passed ? 'passing' : 'pending' };
  }

  // Recheck the configured PR or the local verifier’s receipt, even after a saved pass.
  if (project.pr && job.pr && job.pr !== project.pr) return stale;
  const target = project.pr ? project : { ...project, pr: job.pr, checks: job.checks };
  if (!number(target.pr) || !validChecks(target.checks)) return stale;
  const result = await check(target, get);
  const row = { project: target, ...result };
  if (result.head !== commit || result.base !== request.head || job.branch && result.branch !== job.branch) {
    return { ...row, action: 'stale' };
  }
  return { ...row, action: result.ci === 'passing' ? 'review' : result.ci === 'pending' ? 'verify' : 'stale' };
}

async function inspect(project, read, check, signal, job, verifyCandidate) {
  const { repo, issue, pr, dependencies } = project;
  const [state, ...blockers] = await Promise.all([
    issueState(read, repo, issue, signal),
    ...dependencies.map((id) => issueState(read, repo, id, signal)),
  ]);
  if (state === 'closed') return { project, action: 'closed' };
  const open = dependencies.filter((_, index) => blockers[index] === 'open');
  if (open.length) return { project, action: 'blocked', open };
  const get = (route) => read(repo, route, signal);
  if (job) return inspectWork(project, job, check, get, verifyCandidate);
  if (!pr) return { project, action: 'investigate' };
  const result = await check(project, get);
  const action = { passing: 'verify', failing: 'fix', pending: 'wait' }[result.ci] ?? 'refresh';
  return { project, action, ...result };
}

const actionable = new Set(['investigate', 'fix', 'verify', 'review']);
const needsJeff = new Set(['closed', 'investigate', 'fix', 'review', 'stale']);

export function createProjectBrief({ config, read, check, record }) {
  return async function projectBrief(signal, activeWork = [], { recent = [], verifyCandidate } = {}) {
    const projects = await config();
    if (projects === null) return null;
    if (!Array.isArray(projects) || projects.length < 1 || projects.length > 2 ||
        !projects.every(validProject) ||
        new Set(projects.map(({ repo }) => repo.toLowerCase())).size !== projects.length) {
      throw new Error('Captain project profile is invalid');
    }
    const rows = await Promise.all(projects.map((project) => {
      const matches = (job) => job.request.repository.toLowerCase() === project.repo.toLowerCase();
      const last = recent.findLast(matches);
      const job = activeWork.find(matches) ?? (last?.request.issue === project.issue &&
        ['verified', 'stale-base', 'stale-candidate', 'ci-unavailable'].includes(last.state) ? last : undefined);
      return bounded(8000, (deadline) =>
        inspect(project, read, check, AbortSignal.any([signal, deadline]), job, verifyCandidate))
        .catch(() => ({ project, action: job ? 'stale' : 'refresh' }));
    }));
    signal.throwIfAborted();
    const compare = (a, b) => Number(b.action === 'review') - Number(a.action === 'review') ||
      b.project.impact - a.project.impact ||
      b.project.urgency - a.project.urgency || a.project.risk - b.project.risk ||
      a.project.repo.toLowerCase().localeCompare(b.project.repo.toLowerCase());
    const best = rows.filter(({ action }) => actionable.has(action)).sort(compare)[0];
    const identify = ({ project }) => project.repo + ' #' + project.issue;
    const decisions = rows.filter(({ action }) => needsJeff.has(action)).sort(compare).map((row) => {
      if (row.action === 'review' || row.action === 'stale') return identify(row) + ' · ' + nextActions[row.action] + '.';
      return identify(row) + (row.action === 'closed'
        ? ' · Confirm the outcome and choose the next milestone.'
        : ' · Approve a bounded assignment if you want Bob to proceed.');
    });
    let journalUnavailable = false;
    if (best && record) {
      const { project, head = best.commit } = best;
      const action = best.action === 'review' ? 'verify' : best.action;
      try {
        await record({ repo: project.repo, issue: project.issue, action, ...(head ? { head } : {}) });
      } catch {
        journalUnavailable = true;
      }
    }
    signal.throwIfAborted();
    const evidence = rows.map(({ project, action, head, ci }) => ({
      repository: project.repo.toLowerCase(), issue: project.issue, action, ...(head ? { head, ci } : {}),
    }));
    return {
      snapshot: { projects: evidence, recommended: best ? evidence[rows.indexOf(best)] : null },
      summary: [
        'Projects · live GitHub read · read-only scope.',
        ...rows.map((row) => {
          const { project, action, open, head, ci } = row;
          return [
            identify(row) + ' · ' + project.milestone + '.',
            'Goal · ' + project.goal + ' · Owner · ' + project.owner + '.',
            'Acceptance · ' + project.acceptance + '.',
            open ? 'Open dependencies · ' + open.map((id) => '#' + id).join(', ') + '.' : '',
            row.commit ? 'Unverified candidate · ' + row.commit.slice(0, 8) + '.' : '',
            head ? 'PR #' + project.pr + ' · ' + head.slice(0, 8) + ' · CI ' + ci + '.' : '',
            nextActions[action] + '.',
          ].filter(Boolean).join('\n');
        }),
        best ? 'Recommended next · ' + identify(best) + ' · ' + nextActions[best.action] + '.' :
          'No actionable project work could be verified.',
        ...(journalUnavailable ? ['The recommendation could not be recorded in the Captain ledger.'] : []),
      ].join('\n\n'),
      decisions: rows.some(({ action }) => action === 'refresh')
        ? [...decisions, 'Project decisions could not be fully verified.'] : decisions,
    };
  };
}

// Compare local calendar parts, not elapsed hours, across changes of UTC offset.
function reportingWindow(period, zone, now) {
  if (typeof zone !== 'string' || !/^(?:UTC|[A-Za-z_]+(?:\/[A-Za-z_+-]+)+)$/.test(zone)) return;
  let clock;
  try {
    clock = new Intl.DateTimeFormat('sv-SE', { timeZone: zone, hourCycle: 'h23',
      year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
  } catch { return; }
  const local = (ms) => clock.format(ms);
  const end = local(now);
  const today = end.slice(0, 10);
  if (period === '48h') {
    const start = now - 48 * 3600_000;
    return { label: 'Last 48 hours, ' + local(start) + ' to ' + end, includes: ms => ms >= start && ms <= now };
  }
  if (period === 'today') {
    return { label: today + ' 00:00 to ' + end.slice(11), includes: ms => local(ms).startsWith(today) && ms <= now };
  }
  const yesterday = new Date(Date.parse(today + 'T00:00:00Z') - 86400_000).toISOString().slice(0, 10);
  const start = yesterday + ' 18:00';
  const stop = today + ' 06:00';
  return { label: start + ' to ' + (end < stop ? end : stop),
    includes: ms => ms <= now && local(ms) >= start && local(ms) < stop };
}

// The window already contains local calendar parts. Keep its original
// minute-level key for overlapping checks and only change the display.
const calendarDay = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric' });
function displayWindow(label) {
  return label.replace(/(?:(\d{4}-\d\d-\d\d) )?(\d\d):(\d\d)/g, (_, day, hour, minute) => {
    const date = day ? calendarDay.format(Date.parse(day + 'T00:00:00Z')) + ', ' : '';
    return date + (Number(hour) % 12 || 12) + ':' + minute + (Number(hour) < 12 ? ' AM' : ' PM');
  });
}

function progressRows(result, window, now) {
  const repo = result?.data?.repository;
  const pulls = repo?.pullRequests;
  if (result?.errors || typeof result?.data?.viewer?.login !== 'string' || result.data.viewer.login.toLowerCase() !== 'rupret007' ||
      repo?.nameWithOwner !== 'rupret007/Cursor-OpenClaw-Integration' ||
      !Number.isSafeInteger(result?.observed) || result.observed > now || now - result.observed > 60_000 ||
      !Array.isArray(pulls?.nodes) || pulls.nodes.length > 90 ||
      typeof pulls.pageInfo?.hasNextPage !== 'boolean') return;
  const seen = new Map();
  for (const row of pulls.nodes) {
    const at = Date.parse(row?.mergedAt);
    const oid = row?.mergeCommit?.oid;
    if (!number(row?.number) || row.baseRefName !== 'main' || typeof oid !== 'string' ||
        !/^[a-f0-9]{40}$/.test(oid) || !Number.isFinite(at) || at > result.observed ||
        new Date(at).toISOString().replace('.000Z', 'Z') !== row.mergedAt) return;
    const prior = seen.get(row.number);
    if (prior && (prior.oid !== oid || prior.at !== at)) return;
    seen.set(row.number, { number: row.number, at, oid });
  }
  return [...seen.values()].filter(row => window.includes(row.at)).sort((a, b) => b.at - a.at);
}

// Only the trusted host can supply this snapshot. No deployment data comes
// from the prompt, tool arguments, CI conclusion or untrusted PR text.
function verifiedRelease(snapshot, rows, window, landed, now) {
  const deployment = snapshot?.deployment;
  const health = snapshot?.health;
  const hex = (value, length) => typeof value === 'string' &&
    value.length === length && /^[0-9a-f]+$/.test(value);
  if (deployment?.state !== 'active' || health?.healthy !== true ||
      deployment.repo !== 'rupret007/Cursor-OpenClaw-Integration' ||
      deployment.environment !== 'bobserver/andrea' ||
      !hex(deployment.bundle, 64) || !hex(deployment.activation, 32) ||
      !['repo', 'environment', 'commit', 'bundle', 'activation'].every(k => deployment[k] === health[k]) ||
      !Number.isSafeInteger(deployment.at) || !Number.isSafeInteger(health.at) ||
      deployment.at > health.at || health.at > now || now - health.at > 60_000 ||
      !window.includes(deployment.at)) return;
  // progressRows has already checked full commit IDs, merge times and main.
  const matches = rows.filter(row => row.oid === deployment.commit);
  if (matches.length !== 1 || matches[0].at > deployment.at ||
      typeof snapshot.isCurrent !== 'function' || snapshot.isCurrent() !== true) return;
  return '#' + matches[0].number + ' (' + deployment.commit.slice(0, 8) +
    ') went live on bobserver at ' + landed.format(deployment.at) +
    '.\nThat build was healthy at ' + landed.format(health.at) +
    '. Other deployments are unverified.';
}

export function createProgressReport({ read, timezone, readRelease }) {
  // One short-lived scope per registration. Never retain project data or message text.
  let prior;
  // Track only concurrent reads. Never retain the report or forward it to a different turn.
  const pending = new Set();
  let sequence = 0;
  return {
    clear() { prior = undefined; },
    async run(request, { owner, ctx, signal, progress = {} }, releaseReader = readRelease) {
      signal?.throwIfAborted();
      const now = Date.now();
      const zone = timezone();
      const conversation = ctx.conversationId;
      const { sessionId, sessionKey } = ctx;
      // OpenClaw may omit session identifiers. A malformed value is not an absent one.
      const canScope = typeof conversation === 'string' && conversation.trim() && conversation.length <= 160 &&
        [sessionId, sessionKey].every(value => value === undefined ||
          (typeof value === 'string' && value.trim() && value.length <= 512));
      const previous = prior;
      if (request.focus === 'outside') return 'BandDuder isn’t in my verified project scope. I can check Andrea’s Integration repository.';
      const same = canScope && previous && previous.owner === owner && previous.conversation === conversation &&
        previous.sessionId === sessionId && previous.sessionKey === sessionKey &&
        previous.zone === zone && now >= previous.at && now - previous.at < 300_000;
      const period = request.period ?? (same && previous.period);
      if (!period) return 'Which project and time window should I check? Try “What changed overnight?”';
      const anchor = request.period ? now : previous.at;
      const window = reportingWindow(period, zone, anchor);
      if (!window) return 'I need a verified time zone before I can check a project window.';
      const label = displayWindow(window.label) + ' (' + zone + ')';
      if (canScope) {
        prior = { owner, conversation, sessionId, sessionKey, zone, period, at: anchor };
      }
      if (request.focus === 'live' && !releaseReader) return 'I can’t verify what went live for Integration during ' + label + '. I need deployment and health receipts.';
      if (request.focus === 'blocked') return 'I can’t confirm blockers for Integration during ' + label + '. I need current issue and CI evidence.';
      const scope = canScope
        ? JSON.stringify([owner, conversation, sessionId, sessionKey, zone, period, window.label, request.focus])
        : null;
      const turn = { scope, order: ++sequence, progress };
      const forget = () => pending.delete(turn);
      if (scope && !signal?.aborted) pending.add(turn);
      signal?.addEventListener('abort', forget, { once: true });
      let result, failed = false;
      try {
        try {
          result = await read(signal);
        } catch {
          failed = true;
        }
        // Keep the turn pending until the dispatcher's bounded typing wait ends.
        await progress.ack;
      } finally {
        signal?.removeEventListener('abort', forget);
        forget();
      }
      signal?.throwIfAborted();
      const rows = failed ? undefined : progressRows(result, window, Date.now());
      // Request order alone cannot establish which source snapshot is newer.
      if (progress.superseded && (!rows || result.observed <= turn.latestObserved)) return progress.superseded;
      if (failed) return 'Integration history is unavailable for ' + label + '. I can’t verify which changes merged.';
      if (!rows) return 'I couldn’t verify Integration merges for ' + label + '. The project evidence is unavailable.';
      if (scope && !signal?.aborted && !result.data.repository.pullRequests.pageInfo.hasNextPage) {
        for (const other of pending) {
          if (other.order < turn.order && other.scope === scope) {
            other.latestObserved = Math.max(other.latestObserved ?? -Infinity, result.observed);
            other.progress.superseded = 'A newer Integration check finished first. Please use that report.';
          }
        }
      }
      // The UTC merge timestamp has passed progressRows validation. Include
      // the day and zone so two occurrences of a repeated hour stay distinct.
      const landed = new Intl.DateTimeFormat('en-US', {
        timeZone: zone, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
        hour12: true, timeZoneName: 'short',
      });
      const incomplete = result.data.repository.pullRequests.pageInfo.hasNextPage;
      const latest = rows.slice(0, 2);
      const report = rows.length
        ? (incomplete ? 'At least ' : '') + rows.length + ' PR' + (rows.length === 1 ? '' : 's') + ' merged. ' +
          latest.map(row => '#' + row.number + ' (' + row.oid.slice(0, 8) +
            ') · ' + landed.format(row.at)).join(' / ') +
          (rows.length > latest.length ? ' and ' + (rows.length - latest.length) + ' more.' : '.')
        : 'I found no Integration merges in the records checked.';
      let status;
      if (releaseReader && rows.length) {
        try {
          const snapshot = await releaseReader(signal);
          if (snapshot?.confirm && await snapshot.confirm() !== true) throw Error('Release changed');
          const checkedAt = Date.now();
          if (checkedAt >= now && checkedAt - result.observed <= 60_000) {
            status = verifiedRelease(snapshot, rows, window, landed, checkedAt);
          }
        } catch {
          // An unavailable receipt cannot invalidate independently verified merges.
        }
        signal?.throwIfAborted();
      }
      if (request.focus === 'live') return status ??
        'I can’t verify what went live for Integration during ' + label + '. I need deployment and health receipts.';
      const limit = incomplete ? ' More records may exist.' : '';
      const scopeNote = request.focus === 'andrea' ? ' I couldn’t check NanoBot.' : '';
      return [
        report,
        'Integration main only. Partial coverage.' + limit + scopeNote,
        label + '.',
        status ?? 'Live status is unverified.',
      ].join('\n');
    },
  };
}
