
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
