// One read-only release view for the owner: open pull requests (ready or draft, review
// state), CI on main, live health and the live release SHA. It never changes anything:
// gh is only ever asked for the fixed read commands accepted by isReadOnlyCommand, run
// without a shell. ConsoleIQ shows counts and nothing else, on every route, in every output
// and in every saved reading. The NanoBot repository is outside the owner's boundary and is
// never queried.
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { readHostRelease } from './segment1/host-release.mjs';

const exec = promisify(execFile);
const GH = '/usr/bin/gh';
const PR_FIELDS = 'isDraft,reviewDecision';
const RUN_FIELDS = 'headSha,status,conclusion,workflowName,createdAt,url';
const REPO = /^rupret007\/[A-Za-z0-9_.-]+$/;
const OUTSIDE_BOUNDARY = /^rupret007\/andrea_nanobot$/i;
const API_REPO = /^repos\/(rupret007\/[A-Za-z0-9_.-]+)\/(?:commits\/main|pages\/builds\/latest|compare\/[a-f0-9]{8,40}\.\.\.main)$/;
const LIVE_SHA = /^[a-f0-9]{8}(?:[a-f0-9]{32})?$/;
const DECISIONS = new Set(['', 'APPROVED', 'CHANGES_REQUESTED', 'REVIEW_REQUIRED']);
const LIMIT = 100;
// Several workflows run for one main commit, so one run can never answer for main.
const RUN_LIMIT = 30;
// The same limit verifiedRelease in segment1/project-brief.mjs puts on a monitor sample.
const HEALTH_MAX_AGE = 60_000;

export const PROJECTS = Object.freeze([
  { key: 'bandduder', name: 'BandDuder', repo: 'rupret007/StoryBoard',
    live: { kind: 'health', url: 'https://bandduder.com/api/health', release: 'release' } },
  { key: 'consoleiq', name: 'ConsoleIQ', repo: 'rupret007/consoleIQ', restricted: true,
    live: { kind: 'none' } },
  { key: 'raddad', name: 'Rad Dad', repo: 'rupret007/RadDadSite',
    live: { kind: 'pages', url: 'https://rupret007.github.io/RadDadSite/' } },
  { key: 'stalemate', name: 'Stalemate', repo: 'rupret007/StalemateSite',
    live: { kind: 'site', url: 'https://stalemate.band/' } },
  { key: 'integration', name: 'Andrea Integration', repo: 'rupret007/Cursor-OpenClaw-Integration',
    live: { kind: 'gateway' } },
]);

// A command is in scope only for a listed project repository, and never for the NanoBot
// repository even if a later change lists it again.
const REPOS = new Set(PROJECTS.map((project) => project.repo));
const inScope = (repository) => REPO.test(repository) && REPOS.has(repository) &&
  !OUTSIDE_BOUNDARY.test(repository);

const prList = (repository) => ['pr', 'list', '--repo', repository, '--state', 'open',
  '--limit', String(LIMIT), '--json', PR_FIELDS];
const runList = (repository) => ['run', 'list', '--repo', repository, '--branch', 'main',
  '--limit', String(RUN_LIMIT), '--json', RUN_FIELDS];
const commitMain = (repository) => ['api', 'repos/' + repository + '/commits/main'];
const pagesBuild = (repository) => ['api', 'repos/' + repository + '/pages/builds/latest'];
const compare = (repository, live) => ['api', 'repos/' + repository + '/compare/' + live + '...main'];

// The only gh command lines this module can ever run. Anything else is refused.
export function isReadOnlyCommand(args) {
  if (!Array.isArray(args) || !args.every((value) => typeof value === 'string')) return false;
  const [group, verb, ...rest] = args;
  if (group === 'pr' && verb === 'list') {
    return rest.length === 8 && rest[0] === '--repo' && inScope(rest[1]) && rest[2] === '--state' &&
      rest[3] === 'open' && rest[4] === '--limit' && rest[5] === String(LIMIT) &&
      rest[6] === '--json' && rest[7] === PR_FIELDS;
  }
  if (group === 'run' && verb === 'list') {
    return rest.length === 8 && rest[0] === '--repo' && inScope(rest[1]) && rest[2] === '--branch' &&
      rest[3] === 'main' && rest[4] === '--limit' && rest[5] === String(RUN_LIMIT) &&
      rest[6] === '--json' && rest[7] === RUN_FIELDS;
  }
  if (group === 'api') {
    const match = args.length === 2 ? API_REPO.exec(args[1]) : null;
    return Boolean(match) && inScope(match[1]);
  }
  return false;
}

export function ghReader() {
  return async (args, signal) => {
    if (!isReadOnlyCommand(args)) throw new Error('Refused: not a read-only gh command');
    const { stdout } = await exec(GH, args, { signal, timeout: 15000, killSignal: 'SIGKILL',
      maxBuffer: 4 << 20, env: { PATH: '/usr/bin:/bin', LC_ALL: 'C', HOME: process.env.HOME ?? '',
        GH_PAGER: 'cat', GH_PROMPT_DISABLED: '1', NO_COLOR: '1' } });
    return JSON.parse(stdout);
  };
}

// A plain GET of one fixed public URL. No request body, no credentials, no redirect target
// supplied by anyone but this module.
async function get(url, signal) {
  const timeout = AbortSignal.timeout(8000);
  const stop = signal ? AbortSignal.any([signal, timeout]) : timeout;
  const response = await fetch(url, { method: 'GET', redirect: 'follow', signal: stop });
  return { status: response.status, body: await response.text() };
}

// The gateway is healthy only on a fresh, healthy monitor sample for the confirmed release.
// The live SHA comes from the deployment record, so it survives a stale or missing sample,
// but not an unconfirmed release or a sample that names a different one.
async function gatewayLive(readRelease, now, signal) {
  // The host reader needs a real signal for its reads and for confirm().
  const snapshot = await readRelease(signal ?? AbortSignal.timeout(8000));
  const { deployment, health } = snapshot ?? {};
  const unverified = { health: 'unverified', sha: null };
  if (deployment?.state !== 'active' || !deployment.commit ||
      typeof snapshot.confirm !== 'function' || await snapshot.confirm() !== true) return unverified;
  if (health && !['repo', 'environment', 'commit', 'bundle', 'activation']
    .every((key) => deployment[key] === health[key])) return unverified;
  const sha = deployment.commit;
  // Read the clock after confirmation, which takes time of its own.
  const age = Number.isSafeInteger(health?.at) ? now() - health.at : NaN;
  if (health?.healthy !== true || !(age >= 0)) return { health: 'unverified', sha };
  return { health: age > HEALTH_MAX_AGE ? 'stale' : 'healthy', sha };
}

export function liveReader(gh = ghReader(), { readRelease = readHostRelease, now = Date.now } = {}) {
  return async (project, signal) => {
    const spec = project.live;
    if (spec.kind === 'none') return { health: 'unverified', sha: null };
    if (spec.kind === 'gateway') return gatewayLive(readRelease, now, signal);
    let page;
    try {
      page = await get(spec.url, signal);
    } catch {
      return { health: 'unreachable', sha: null };
    }
    let sha = null;
    let healthy = page.status === 200;
    let stuck = false;
    if (spec.kind === 'health') {
      try {
        const report = JSON.parse(page.body);
        healthy = healthy && report?.status === 'ok';
        // The endpoint reports status ok even when its queue is stuck (see bin/andrea-status).
        stuck = page.status === 200 && Boolean(report?.queue?.stuck);
        if (typeof report?.[spec.release] === 'string' && LIVE_SHA.test(report[spec.release])) sha = report[spec.release];
      } catch {
        healthy = false;
      }
    }
    if (spec.kind === 'pages') {
      try {
        const build = await gh(pagesBuild(project.repo), signal);
        if (build?.status === 'built' && typeof build.commit === 'string' && LIVE_SHA.test(build.commit)) sha = build.commit;
      } catch {
        sha = null;
      }
    }
    return { health: stuck ? 'needs attention' : healthy ? 'healthy' : 'http ' + page.status, sha };
  };
}

export function countPulls(prs) {
  // Only draft and review state are read. A pull request number, title, branch or link is
  // never needed for a count, so none of them is required or kept.
  if (!Array.isArray(prs) || !prs.every((pr) => pr && typeof pr.isDraft === 'boolean' &&
      DECISIONS.has(pr.reviewDecision))) {
    return null;
  }
  const count = (test) => prs.filter(test).length;
  return {
    open: prs.length, atLeast: prs.length >= LIMIT,
    ready: count((pr) => !pr.isDraft), draft: count((pr) => pr.isDraft),
    approved: count((pr) => pr.reviewDecision === 'APPROVED'),
    changes: count((pr) => pr.reviewDecision === 'CHANGES_REQUESTED'),
    waiting: count((pr) => pr.reviewDecision === '' || pr.reviewDecision === 'REVIEW_REQUIRED'),
  };
}

const runCell = (run) => run.status !== 'completed' ? 'pending'
  : run.conclusion === 'success' ? 'pass' : run.conclusion === 'failure' ? 'fail' : 'other';

// CI for main is the latest run of every workflow on the current main commit. With no run for
// that commit, the newest run is shown as old.
function ciCell(runs, mainSha) {
  if (!Array.isArray(runs) || !runs.length || !runs.every((run) => run &&
      [run.status, run.conclusion, run.headSha, run.workflowName, run.createdAt]
        .every((value) => typeof value === 'string'))) return 'none';
  // Without the current main SHA, no run can be tied to current main: never report a pass
  // (or any verdict) borrowed from whichever commit the newest run happens to be on.
  if (!mainSha) return 'unverified';
  const newest = runs.toSorted((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));
  const commit = mainSha;
  const matching = newest.filter((run) => run.headSha === commit);
  if (!matching.length) return 'old ' + runCell(newest[0]);
  const latest = new Map();
  for (const run of matching) if (!latest.has(run.workflowName)) latest.set(run.workflowName, run);
  const cells = [...latest.values()].map(runCell);
  for (const cell of ['fail', 'pending', 'other']) if (cells.includes(cell)) return cell;
  // A full page of runs for one commit may have cut off another workflow: never call it a pass.
  return matching.length >= RUN_LIMIT ? 'other' : 'pass';
}

const reader = (gh, signal) => (args) => {
  if (!isReadOnlyCommand(args)) throw new Error('Refused: not a read-only gh command');
  return gh(args, signal);
};

// A restricted project is counts only: one pull request listing, and nothing else is read.
// The row carries no repository, CI, commit, live or health field at all.
async function readCounts(project, gh, signal) {
  const prs = await reader(gh, signal)(prList(project.repo)).catch(() => undefined);
  const counts = Array.isArray(prs) ? countPulls(prs) : savedCounts(prs);
  return { key: project.key, name: project.name, restricted: true, counts };
}

// Restricted fixtures contain totals only. Never forward an untrusted object into the row.
function savedCounts(value) {
  const { open, ready, draft, approved, changes, waiting } = value ?? {};
  if (![open, ready, draft, approved, changes, waiting].every((n) => Number.isSafeInteger(n) && n >= 0) ||
      ready + draft !== open || approved + changes + waiting !== open) return null;
  return { open, atLeast: open >= LIMIT, ready, draft, approved, changes, waiting };
}

async function readProject(project, gh, live, signal) {
  const read = reader(gh, signal);
  const [prs, runs, main, now] = await Promise.all([
    read(prList(project.repo)).catch(() => undefined),
    read(runList(project.repo)).catch(() => undefined),
    read(commitMain(project.repo)).catch(() => undefined),
    Promise.resolve(live(project, signal)).catch(() => undefined),
  ]);
  const mainSha = typeof main?.sha === 'string' && /^[a-f0-9]{40}$/.test(main.sha) ? main.sha : null;
  const liveSha = typeof now?.sha === 'string' && LIVE_SHA.test(now.sha) ? now.sha : null;
  const row = {
    key: project.key, name: project.name, repo: project.repo, restricted: false,
    counts: countPulls(prs), ci: ciCell(runs, mainSha), mainSha, liveSha,
    health: typeof now?.health === 'string' && now.health ? now.health : 'unverified',
    behind: null, relation: 'unverified',
  };
  if (!mainSha) row.relation = 'unknown';
  else if (!liveSha) row.relation = 'unverified';
  else if (mainSha.startsWith(liveSha)) row.relation = 'current';
  else {
    row.relation = 'differs';
    try {
      const diff = await read(compare(project.repo, liveSha));
      if (Number.isSafeInteger(diff?.ahead_by) && diff.ahead_by > 0) {
        row.behind = diff.ahead_by;
        row.relation = 'behind';
      }
    } catch {
      // An unavailable comparison never turns a difference into "current".
    }
  }
  return row;
}

const COLUMNS = [['Project', 18, 'left'], ['Open', 5, 'right'], ['Ready', 5, 'right'],
  ['Draft', 5, 'right'], ['Appr/Chg/Wait', 13, 'right'], ['Main CI', 9, 'left'],
  ['Live', 9, 'left'], ['Health', 11, 'left']];

function renderTable(rows) {
  const line = (cells) => cells.map((cell, index) => {
    const [, width, side] = COLUMNS[index];
    return side === 'right' ? String(cell).padStart(width) : String(cell).padEnd(width);
  }).join('  ').trimEnd();
  return [
    line(COLUMNS.map(([title]) => title)),
    line(COLUMNS.map(([, width]) => '-'.repeat(width))),
    ...rows.map((row) => {
      const c = row.counts;
      // Every count from a capped list is a lower bound, not only the total.
      const shown = (n) => c.atLeast ? n + '+' : n;
      const detail = row.restricted ? 'withheld' : '—';
      return line([row.name, c ? shown(c.open) : '—',
        c ? shown(c.ready) : '—', c ? shown(c.draft) : '—',
        c ? [c.approved, c.changes, c.waiting].map(shown).join('/') : '—',
        row.restricted ? detail : row.ci,
        row.restricted ? detail : (row.liveSha ? row.liveSha.slice(0, 8) : '—'),
        row.restricted ? detail : row.health]);
    }),
  ].join('\n');
}

function renderNotes(rows) {
  const names = (list) => list.map((row) => row.name).join(', ');
  const notes = [];
  const behind = rows.filter((row) => row.relation === 'behind');
  const differs = rows.filter((row) => row.relation === 'differs');
  const current = rows.filter((row) => row.relation === 'current');
  const unverified = rows.filter((row) => row.relation === 'unverified' || row.relation === 'unknown');
  const withheld = rows.filter((row) => row.restricted);
  if (behind.length) notes.push('Live is behind main: ' + behind.map((row) => row.name + ' by ' + row.behind +
    ' commit' + (row.behind === 1 ? '' : 's')).join(', ') + '.');
  if (differs.length) notes.push('Live differs from main: ' + names(differs) + '.');
  if (current.length) notes.push('Live matches main: ' + names(current) + '.');
  if (unverified.length) notes.push('Live is unverified: ' + names(unverified) + '.');
  if (withheld.length) notes.push('Details withheld: ' + names(withheld) + ' (counts only).');
  const unavailable = rows.filter((row) => !row.counts);
  if (unavailable.length) notes.push('Pull requests unavailable: ' + names(unavailable) + '.');
  const capped = rows.filter((row) => row.counts?.atLeast);
  if (capped.length) notes.push('At least ' + LIMIT + ' open pull requests: ' + names(capped) + '.');
  return notes;
}

// There is no route argument: counts only for a restricted project is the only behaviour, so
// no caller, route or model can widen it.
export function createReleaseView({ gh = ghReader(), live = liveReader(gh) } = {}) {
  return async function releaseView(signal) {
    const rows = await Promise.all(PROJECTS.map((project) => project.restricted
      ? readCounts(project, gh, signal)
      : readProject(project, gh, live, signal)));
    signal?.throwIfAborted();
    const notes = renderNotes(rows);
    const table = renderTable(rows);
    return { rows, table, notes, text: 'Open pull requests, CI on main and live release · read-only.\n' +
      table + '\n\n' + notes.join('\n') };
  };
}
