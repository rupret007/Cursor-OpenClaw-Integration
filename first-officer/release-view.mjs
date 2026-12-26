// One read-only release view for the owner: open pull requests (ready or draft, review
// state), CI on main, live health and the live release SHA. It never changes anything:
// gh is only ever asked for the fixed read commands accepted by isReadOnlyCommand, run
// without a shell. On the MiniMax route ConsoleIQ shows counts and nothing else.
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { readHostRelease } from './segment1/host-release.mjs';

const exec = promisify(execFile);
const GH = '/usr/bin/gh';
const PR_FIELDS = 'number,title,isDraft,reviewDecision,headRefName,url';
const RUN_FIELDS = 'headSha,status,conclusion,workflowName,createdAt,url';
const REPO = /^rupret007\/[A-Za-z0-9_.-]+$/;
const LIVE_SHA = /^[a-f0-9]{8}(?:[a-f0-9]{32})?$/;
const DECISIONS = new Set(['', 'APPROVED', 'CHANGES_REQUESTED', 'REVIEW_REQUIRED']);
const LIMIT = 100;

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
  { key: 'nanobot', name: 'Andrea NanoBot', repo: 'rupret007/Andrea_NanoBot',
    live: { kind: 'none' } },
]);

const prList = (repository) => ['pr', 'list', '--repo', repository, '--state', 'open',
  '--limit', String(LIMIT), '--json', PR_FIELDS];
const runList = (repository) => ['run', 'list', '--repo', repository, '--branch', 'main',
  '--limit', '1', '--json', RUN_FIELDS];
const commitMain = (repository) => ['api', 'repos/' + repository + '/commits/main'];
const pagesBuild = (repository) => ['api', 'repos/' + repository + '/pages/builds/latest'];
const compare = (repository, live) => ['api', 'repos/' + repository + '/compare/' + live + '...main'];

// The only gh command lines this module can ever run. Anything else is refused.
export function isReadOnlyCommand(args) {
  if (!Array.isArray(args) || !args.every((value) => typeof value === 'string')) return false;
  const [group, verb, ...rest] = args;
  if (group === 'pr' && verb === 'list') {
    return rest.length === 8 && rest[0] === '--repo' && REPO.test(rest[1]) && rest[2] === '--state' &&
      rest[3] === 'open' && rest[4] === '--limit' && rest[5] === String(LIMIT) &&
      rest[6] === '--json' && rest[7] === PR_FIELDS;
  }
  if (group === 'run' && verb === 'list') {
    return rest.length === 8 && rest[0] === '--repo' && REPO.test(rest[1]) && rest[2] === '--branch' &&
      rest[3] === 'main' && rest[4] === '--limit' && rest[5] === '1' &&
      rest[6] === '--json' && rest[7] === RUN_FIELDS;
  }
  if (group === 'api') {
    return args.length === 2 && /^repos\/rupret007\/[A-Za-z0-9_.-]+\/(?:commits\/main|pages\/builds\/latest|compare\/[a-f0-9]{8,40}\.\.\.main)$/.test(args[1]);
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

export function liveReader(gh = ghReader()) {
  return async (project, signal) => {
    const spec = project.live;
    if (spec.kind === 'none') return { health: 'unverified', sha: null };
    if (spec.kind === 'gateway') {
      const snapshot = await readHostRelease(signal);
      return snapshot?.deployment?.commit
        ? { health: 'healthy', sha: snapshot.deployment.commit }
        : { health: 'unverified', sha: null };
    }
    let page;
    try {
      page = await get(spec.url, signal);
    } catch {
      return { health: 'unreachable', sha: null };
    }
    let sha = null;
    let healthy = page.status === 200;
    if (spec.kind === 'health') {
      try {
        const report = JSON.parse(page.body);
        healthy = healthy && report?.status === 'ok';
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
    return { health: healthy ? 'healthy' : 'http ' + page.status, sha };
  };
}

function countPulls(prs) {
  if (!Array.isArray(prs) || !prs.every((pr) => pr && Number.isSafeInteger(pr.number) && pr.number > 0 &&
      typeof pr.isDraft === 'boolean' && DECISIONS.has(pr.reviewDecision) && typeof pr.title === 'string')) {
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

function ciCell(runs, mainSha) {
  const run = Array.isArray(runs) ? runs[0] : undefined;
  if (!run || typeof run.status !== 'string' || typeof run.conclusion !== 'string' ||
      typeof run.headSha !== 'string') return 'none';
  const cell = run.status !== 'completed' ? 'pending'
    : run.conclusion === 'success' ? 'pass' : run.conclusion === 'failure' ? 'fail' : 'other';
  return mainSha && run.headSha !== mainSha ? 'old ' + cell : cell;
}

async function readProject(project, gh, live, signal, countsOnly) {
  const read = (args) => {
    if (!isReadOnlyCommand(args)) throw new Error('Refused: not a read-only gh command');
    return gh(args, signal);
  };
  const [prs, runs, main, now] = await Promise.all([
    read(prList(project.repo)).catch(() => undefined),
    read(runList(project.repo)).catch(() => undefined),
    read(commitMain(project.repo)).catch(() => undefined),
    Promise.resolve(live(project, signal)).catch(() => undefined),
  ]);
  const mainSha = typeof main?.sha === 'string' && /^[a-f0-9]{40}$/.test(main.sha) ? main.sha : null;
  const liveSha = typeof now?.sha === 'string' && LIVE_SHA.test(now.sha) ? now.sha : null;
  const row = {
    key: project.key, name: project.name, repo: project.repo, restricted: countsOnly,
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
      const detail = row.restricted ? 'withheld' : '—';
      return line([row.name, c ? (c.atLeast ? c.open + '+' : c.open) : '—',
        c ? c.ready : '—', c ? c.draft : '—',
        c ? c.approved + '/' + c.changes + '/' + c.waiting : '—',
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
  if (behind.length) notes.push('Live is behind main: ' + behind.map((row) => row.name + ' by ' + row.behind +
    ' commit' + (row.behind === 1 ? '' : 's')).join(', ') + '.');
  if (differs.length) notes.push('Live differs from main: ' + names(differs) + '.');
  if (current.length) notes.push('Live matches main: ' + names(current) + '.');
  if (unverified.length) notes.push('Live is unverified: ' + names(unverified) + '.');
  const unavailable = rows.filter((row) => !row.counts);
  if (unavailable.length) notes.push('Pull requests unavailable: ' + names(unavailable) + '.');
  const capped = rows.filter((row) => row.counts?.atLeast);
  if (capped.length) notes.push('At least ' + LIMIT + ' open pull requests: ' + names(capped) + '.');
  return notes;
}

// An unknown or MiniMax route is treated as the MiniMax route: counts only for ConsoleIQ.
export function createReleaseView({ gh = ghReader(), live = liveReader(gh), route } = {}) {
  const countsOnly = route === undefined || route === null || /minimax/i.test(String(route));
  return async function releaseView(signal) {
    const rows = await Promise.all(PROJECTS.map((project) =>
      readProject(project, gh, live, signal, Boolean(project.restricted) && countsOnly)));
    signal?.throwIfAborted();
    const notes = renderNotes(rows);
    const table = renderTable(rows);
    return { rows, table, notes, text: 'Open pull requests, CI on main and live release · read-only.\n' +
      table + '\n\n' + notes.join('\n') };
  };
}
