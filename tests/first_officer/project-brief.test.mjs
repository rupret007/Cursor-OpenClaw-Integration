
import assert from 'node:assert/strict';
import { createEvidenceTool, definition } from '../../first-officer/andrea-evidence/evidence.mjs';
import test from 'node:test';
import { createProjectBrief } from '../../first-officer/segment1/project-brief.mjs';
import { createFinalReceipts, evidencePolicy, trackDeferred, takeDeferred } from '../../first-officer/segment1/evidence-policy.mjs';
import { createDispatch, deferToAgent } from '../../first-officer/segment1/dispatch.mjs';
import { createCaptain, projectCI } from '../../first-officer/segment1/captain.mjs';
import { readProjectGithub } from '../../first-officer/segment1/tools.mjs';

const integration = {
  repo: 'example/integration', issue: 17, goal: 'Make reviews reliable',
  milestone: 'Add an acceptance check', owner: 'Jeff', acceptance: 'CI records the exact head',
  scope: 'read-only', impact: 3, urgency: 2, risk: 0, dependencies: [],
};
const second = { ...integration, repo: 'example/other', issue: 21, impact: 2 };

function issue(repo, route, state = 'open', extra = {}) {
  return { repository_url: 'https://api.github.com/repos/' + repo, number: Number(route.split('/')[1]),
    state, body: 'This untrusted content must never reach the owner briefing', ...extra };
}

test('Captain recommends the highest-impact actionable milestone and reads each issue live', async () => {
  const reads = [];
  const project = { ...integration, dependencies: [30] };
  let dependency = 'open';
  const brief = createProjectBrief({
    config: async () => [second, project],
    read: async (repo, route) => {
      reads.push([repo, route]);
      return issue(repo, route, route === 'issues/30' ? dependency : 'open');
    },
  });
  const signal = AbortSignal.timeout(3000);
  const blocked = await brief(signal);
  assert.match(blocked.summary, /Open dependencies · #30/);
  assert.match(blocked.summary, /Recommended next · example\/other #21/);
  assert.doesNotMatch(blocked.summary, /untrusted content/);
  assert.deepEqual(blocked.decisions, ['example/other #21 · Approve a bounded assignment if you want Bob to proceed.']);
  dependency = 'closed';
  assert.match((await brief(signal)).summary, /Recommended next · example\/integration #17/);
  assert.equal(reads.length, 6);
  const active = await brief(signal, [{ request: { repository: integration.repo, issue: integration.issue }, state: 'running' }]);
  assert.match(active.summary, /Continue the existing coding run/);
  assert.match(active.summary, /Recommended next · example\/other #21/);
});

const request = { repository: integration.repo, issue: integration.issue, head: 'a'.repeat(40) };
const candidate = { request, commit: 'b'.repeat(40), state: 'patch-ready' };
const verified = { ...candidate, state: 'verified', pr: 39, checks: ['candidate-ci'], branch: 'main' };

function candidateBrief({ projects = [integration, second], base = request.head, head = candidate.commit,
  finalBase = base, ci = 'success', record } = {}) {
  let pulls = 0;
  return createProjectBrief({
    config: async () => projects, record,
    read: async (repo, route) => {
      if (route.startsWith('issues/')) return issue(repo, route);
      if (route === 'pulls/39') return { number: 39, state: 'open', head: { sha: head },
        base: { repo: { full_name: repo }, ref: 'main', sha: ++pulls === 1 ? base : finalBase } };
      if (route === 'commits/' + head + '/check-runs?per_page=100&filter=latest') {
        return { total_count: 1, check_runs: [{ name: 'candidate-ci', head_sha: head, app: { slug: 'github-actions' },
          status: ci === 'pending' ? 'in_progress' : 'completed', conclusion: ci }] };
      }
      throw new Error('GitHub evidence unavailable');
    },
    check: (project, get) => projectCI('repos/' + project.repo, project.pr, project.checks,
      (path) => get(path.slice(('repos/' + project.repo + '/').length))),
  });
}

test('two-project triage distinguishes a running reservation, candidate, verified patch and stale base', async () => {
  const signal = AbortSignal.timeout(3000);
  const brief = candidateBrief();
  const running = await brief(signal, [{ request, state: 'running' }]);
  assert.equal(running.snapshot.projects[0].action, 'working');
  assert.equal(running.snapshot.recommended.repository, second.repo);

  const raw = await brief(signal, [{ ...candidate, output: { state: 'verified', ci: 'passing' } }]);
  assert.equal(raw.snapshot.projects[0].action, 'verify');
  assert.equal(raw.snapshot.recommended.repository, integration.repo);
  assert.match(raw.summary, /Unverified candidate · bbbbbbbb/);
  assert.doesNotMatch(raw.summary, /Review the verified patch/);

  const ready = await brief(signal, [verified]);
  assert.equal(ready.snapshot.projects[0].action, 'review');
  assert.equal(ready.snapshot.recommended, ready.snapshot.projects[0]);
  assert.match(ready.summary, /Recommended next · example\/integration #17 · Review the verified patch/);
  assert.match(ready.decisions[0], /Review the verified patch/);

  const stale = await candidateBrief({ finalBase: 'c'.repeat(40) })(signal, [verified]);
  assert.equal(stale.snapshot.projects[0].action, 'stale');
  assert.match(stale.summary, /stale or unavailable.*Refresh/);
  assert.match(stale.decisions[0], /Refresh/);
  for (const result of [running, raw, ready, stale]) {
    assert.doesNotMatch(result.decisions.join('\n'), /integration #17 · Approve/);
  }
});

test('review requires independent checks on the exact issue, candidate and current approved base', async () => {
  const signal = AbortSignal.timeout(3000);
  const project = { ...integration, pr: verified.pr, checks: verified.checks, impact: 1 };
  const projects = [second, project];
  const ready = await candidateBrief({ projects })(signal, [candidate]);
  assert.equal(ready.snapshot.recommended.action, 'review', 'review takes priority over a new assignment');
  for (const [job, options] of [
    [{ ...verified, request: { ...request, issue: 99 } }, {}],
    [verified, { head: 'c'.repeat(40) }], [verified, { base: 'c'.repeat(40) }],
    [verified, { base: null }], [verified, { ci: 'cancelled' }],
    [{ ...verified, branch: 'other' }, {}], [{ ...verified, state: 'ci-unavailable' }, {}],
    [{ ...verified, state: 'stale-candidate' }, {}],
  ]) {
    const result = await candidateBrief({ projects, ...options })(signal, [job]);
    assert.equal(result.snapshot.projects[1].action, 'stale');
    assert.doesNotMatch(result.summary, /Review the verified patch/);
  }
  const pending = await candidateBrief({ projects, ci: 'pending' })(signal, [candidate]);
  assert.equal(pending.snapshot.projects[1].action, 'verify');
});

test('Captain reads the latest verified result until a new reservation takes precedence, without dispatch', async (t) => {
  const view = { lease: { state: 'held' }, jobs: [], recentProjectResults: [verified], activeProjectJobs: [] };
  const state = t.mock.fn(async () => view);
  const captain = createCaptain({ state, projectBrief: candidateBrief() });
  const ask = () => captain.run({ action: 'decisions' }, { signal: AbortSignal.timeout(3000) });
  assert.match(await ask(), /Review the verified patch/);
  view.activeProjectJobs.push({ request, state: 'reserved' });
  assert.doesNotMatch(await ask(), /Review the verified patch|integration #17 · Approve/);
  assert.deepEqual(state.mock.calls.map(({ arguments: [op] }) => op), ['view', 'view']);
});

test('a brokered candidate needs independent verification before the brief asks for review', async () => {
  const view = { lease: { state: 'held' }, jobs: [], sharedProjectStatus: 'ready', activeProjectJobs: [candidate] };
  let proof = { state: 'patch-ready' };
  const captain = createCaptain({ projectBrief: candidateBrief(), state: async (op, payload) => {
    if (op === 'view') return view;
    assert.equal(op, 'verify-brokered-project');
    assert.deepEqual(payload, { request, commit: candidate.commit });
    if (!proof) throw new Error('Verifier offline');
    return proof;
  } });
  const ask = () => captain.run({ action: 'decisions' }, { signal: AbortSignal.timeout(3000) });
  assert.match(await ask(), /authorize publication/);
  proof = { state: 'verified', pr: 39 };
  const ready = await ask();
  assert.match(ready, /Review the verified patch/);
  assert.doesNotMatch(ready, /authorize publication/);
  proof = null;
  const unavailable = await ask();
  assert.match(unavailable, /stale or unavailable.*Refresh/);
  assert.doesNotMatch(unavailable, /Review the verified patch|authorize publication/);
  view.sharedProjectStatus = 'unavailable';
  view.activeProjectJobs = [];
  assert.doesNotMatch(await ask(), /Approve a bounded assignment/);
});

test('the existing recommendation and daily ledgers receive compatible actions for review and stale evidence', async () => {
  const recorded = [];
  const projectBrief = candidateBrief({ record: (row) => recorded.push(row) });
  const captain = createCaptain({ projectBrief, dailyProjects: true, inspectProjectJobs: false,
    state: async (op, payload) => {
      if (op === 'view') return { lease: { holder: 'first-officer', state: 'held' }, recentProjectResults: [verified],
        activeProjectJobs: [{ request: { repository: second.repo, issue: second.issue }, state: 'unresolved' }] };
      if (op === 'project-daily-due') return { date: '2026-11-23', epoch: 2 };
      assert.equal(op, 'save-project-daily');
      assert.deepEqual(payload.snapshot.projects.map((row) => row.action), ['verify', 'refresh']);
      assert.deepEqual(payload.snapshot.recommended, payload.snapshot.projects[0]);
    },
  });
  await captain.tickProject();
  assert.deepEqual(recorded, [{ repo: integration.repo, issue: integration.issue, action: 'verify', head: candidate.commit }]);
});

test('Invalid profiles make no reads and unavailable live evidence cannot recommend work', async () => {
  const signal = AbortSignal.timeout(3000);
  const rejectProfile = createProjectBrief({
    config: async () => [{ ...integration, scope: 'write' }],
    read: () => assert.fail('Invalid scope must make no GitHub call'),
  });
  await assert.rejects(rejectProfile(signal), /profile is invalid/);
  for (const invalid of [
    { pull_request: {} }, { repository_url: 'https://api.github.com/repos/example/wrong' },
  ]) {
    const brief = createProjectBrief({
      config: async () => [integration],
      read: async (repo, route) => issue(repo, route, 'open', invalid),
    });
    const result = await brief(signal);
    assert.match(result.summary, /No actionable project work could be verified/);
    assert.deepEqual(result.decisions, ['Project decisions could not be fully verified.']);
  }
  assert.throws(() => readProjectGithub('example/integration', 'issues/17/comments'), /outside/);
  assert.throws(() => readProjectGithub('example/..', 'issues/17'), /outside/);
});

test('An uncertain Captain reply is delivered once without a native retry or duplicate acknowledgment', async () => {
  let reserved = false;
  const calls = [];
  const dispatch = createDispatch({
    authorize: () => '123456',
    classify: () => ({ kind: 'captain', action: 'handoff' }),
    warn: () => {},
    acknowledge: async () => calls.push('ack'),
    registry: { captain: { run: async (_request, turn) => {
      assert.equal(turn.delivery, 'key');
      calls.push('work');
      return { text: 'Fixture handoff' };
    } } },
    projectDelivery: {
      async reserve() {
        if (reserved) return;
        reserved = true;
        return 'key';
      },
      async deliver(key, owner, text) {
        assert.deepEqual([key, owner, text], ['key', '123456', 'Fixture handoff']);
        calls.push('send');
        throw new Error('Response lost after send');
      },
    },
  });
  assert.deepEqual(await dispatch({ content: 'handoff' }, { messageId: '100' }), { handled: true });
  assert.deepEqual(await dispatch({ content: 'handoff' }, { messageId: '100' }), { handled: true });
  assert.deepEqual(calls, ['ack', 'work', 'send']);
});


test('Daily briefing saves one read-only snapshot and resumes from the persisted day', async () => {
  const next = { repository: 'example/integration', issue: 40, action: 'investigate' };
  const snapshot = { projects: [next], recommended: next };
  const due = { date: '2026-11-23', epoch: 2 };
  let saved;
  let reads = 0;
  const active = [{ request: { repository: 'example/other' }, state: 'unresolved' }];
  const params = {
    dailyProjects: true,
    now: () => Date.UTC(2026, 10, 23, 13),
    projectBrief: async (_signal, work) => {
      assert.equal(work, active);
      reads += 1;
      return { snapshot };
    },
    state: async (operation, payload) => {
      if (operation === 'view') return {
        lease: { holder: 'first-officer', state: 'held', epoch: 2 }, activeProjectJobs: active,
      };
      if (operation === 'project-daily-due') return saved ? null : due;
      assert.equal(operation, 'save-project-daily');
      assert.deepEqual(payload, { ...due, snapshot });
      saved = payload;
    },
  };
  const captain = createCaptain(params);
  await captain.tickProject();
  await captain.tickProject();
  await createCaptain(params).tickProject();
  assert.equal(reads, 1);
});


test('brokered daily tick records the snapshot without inspecting local jobs', async () => {
  const calls = [];
  const project = { repository: 'fixture/integration', issue: 40, action: 'investigate' };
  const snapshot = { projects: [project], recommended: project };
  const captain = createCaptain({ dailyProjects: true, inspectProjectJobs: false,
    projectBrief: async () => ({ snapshot }),
    state: async (op, payload) => {
      calls.push(op);
      if (op === 'view') return { lease: { holder: 'first-officer', state: 'held', epoch: 2 },
        activeProjectJobs: [{ state: 'running', request: { repository: 'fixture/dashboard' } }] };
      if (op === 'project-daily-due') return { date: '2026-11-23', epoch: 2 };
      assert.equal(op, 'save-project-daily');
      assert.deepEqual(payload.snapshot, snapshot);
      return { result: 'saved' };
    },
  });
  await captain.tickProject();
  assert.deepEqual(calls, ['view', 'project-daily-due', 'save-project-daily']);
});


test('Captain dispatch routes a scoped project identity and reports an explicit missing grant', async () => {
  const calls = [];
  const captain = createCaptain({ state: async (op, payload) => {
    calls.push([op, payload]);
    return { result: 'scope-denied' };
  } });
  const result = await captain.run({ action: 'advance-project', repository: 'example/integration', issue: 40 },
    { signal: AbortSignal.timeout(2000) });
  assert.match(result, /approve the exact issue, base commit, and authority epoch/);
  assert.deepEqual(calls, [['dispatch-project', { repository: 'example/integration', issue: 40 }]]);
  const job = {
    request: { repository: 'example/integration', issue: 40, head: 'a'.repeat(40), epoch: 2 },
    state: 'verified', commit: 'b'.repeat(40),
  };
  const verified = createCaptain({ state: async (op, payload) => {
    if (op === 'dispatch-project') return { result: 'duplicate', job };
    assert.equal(op, 'inspect-project');
    assert.deepEqual(payload, job.request);
    return { result: 'stale-candidate', job: { ...job, state: 'stale-candidate' } };
  } });
  const repeat = await verified.run({ action: 'advance-project', repository: 'example/integration', issue: 40 },
    { signal: AbortSignal.timeout(2000) });
  assert.match(repeat, /already has a receipt/);
  assert.match(repeat, /PR head or its base changed/);
  assert.doesNotMatch(repeat, /matched all required CI checks/);
  const unavailable = createCaptain({ state: async (op) => op === 'dispatch-project'
    ? { result: 'duplicate', job } : { result: 'verification-unavailable', job } });
  const unknown = await unavailable.run({ action: 'advance-project', repository: 'example/integration', issue: 40 },
    { signal: AbortSignal.timeout(2000) });
  assert.match(unknown, /couldn’t verify the current PR head and CI/);
  assert.doesNotMatch(unknown, /matched all required CI checks/);
});

test('The background monitor checks one admitted job and reports a candidate as an approval decision', async () => {
  const request = { repository: 'example/integration', issue: 40, head: 'a'.repeat(40), epoch: 2, lane: 'fixture' };
  const job = { request, state: 'running' };
  const view = {
    lease: { epoch: 2, holder: 'first-officer', state: 'held' },
    grant: { epoch: 2 }, armed: true, jobs: [], activeProjectJobs: [job],
  };
  const calls = [];
  const captain = createCaptain({ state: async (op, payload) => {
    if (op === 'view') return view;
    assert.equal(op, 'inspect-project');
    calls.push(payload);
    job.state = 'patch-ready';
    job.commit = 'b'.repeat(40);
    job.observed = 120;
  }, now: () => 120_000 });
  await captain.tickProject();
  await captain.tickProject();
  assert.deepEqual(calls, [{ repository: request.repository, issue: 40, head: request.head, epoch: 2 }]);
  const text = await captain.run({ action: 'decisions' }, { signal: AbortSignal.timeout(2000) });
  assert.match(text, /Candidate bbbbbbbb/);
  assert.match(text, /Jeff can review the patch and authorize publication/);
});


test('the monitor revisits a past verdict once it is due and reports a moved PR head', async () => {
  const request = { repository: 'example/integration', issue: 40, head: 'a'.repeat(40), epoch: 2, lane: 'fixture' };
  const job = { request, state: 'verified', commit: 'b'.repeat(40), checked: 100 };
  const view = { lease: { epoch: 2, holder: 'first-officer', state: 'held' },
                 grant: { epoch: 2 }, armed: true, jobs: [], recentProjectResults: [job] };
  const calls = [];
  let clock = 399_000;
  const captain = createCaptain({ state: async (op, payload) => {
    if (op === 'view') return view;
    assert.equal(op, 'inspect-project');
    calls.push(payload);
    job.state = 'stale-candidate';
    job.observed = 400;
    return { result: job.state, job };
  }, now: () => clock });
  await captain.tickProject();
  assert.deepEqual(calls, []);
  clock = 400_000;
  await captain.tickProject();
  await captain.tickProject();
  assert.deepEqual(calls, [{ repository: request.repository, issue: 40, head: request.head, epoch: 2 }]);
  const decisions = await captain.run({ action: 'decisions' }, { signal: AbortSignal.timeout(1500) });
  assert.match(decisions, /PR head or its base changed/);
});

test('Stale PR heads cannot be recommended and private Captain replies expose project decisions', async () => {
  const projectBrief = createProjectBrief({
    config: async () => [{ ...integration, pr: 39, checks: ['offline-integration'] }, second],
    read: async (repo, route) => issue(repo, route),
    check: async () => ({ head: 'a'.repeat(40), ci: 'changed' }),
  });
  const signal = AbortSignal.timeout(3000);
  const project = await projectBrief(signal);
  assert.match(project.summary, /CI changed/);
  assert.match(project.summary, /Recommended next · example\/other #21/);
  const registry = Object.fromEntries(['fleet', 'gate', 'github-open', 'quota'].map((name) =>
    [name, { run: async () => ({ text: name + ' live' }) }]));
  const captain = createCaptain({
    registry, projectBrief, state: async (operation) => {
      if (operation === 'runner-quota') return null;
      assert.equal(operation, 'view');
      return { lease: { epoch: 2, holder: 'first-officer', state: 'held' },
        grant: { epoch: 2 }, armed: true, jobs: [] };
    },
  });
  assert.match(await captain.run({ action: 'brief' }, { signal }), /Recommended next · example\/other #21/);
  const decisions = await captain.run({ action: 'decisions' }, { signal });
  assert.match(decisions, /example\/other #21 · Approve a bounded assignment/);
  assert.match(decisions, /Project decisions could not be fully verified/);
  assert.doesNotMatch(decisions, /No captain decisions/);
});

function nativeProject(t, read, enabled = true, host = 'bobserver', readRelease) {
  const previous = process.env.FO_STANDBY_TELEGRAM;
  delete process.env.FO_STANDBY_TELEGRAM;
  t.after(() => {
    if (previous === undefined) delete process.env.FO_STANDBY_TELEGRAM;
    else process.env.FO_STANDBY_TELEGRAM = previous;
  });
  const config = {
    agents: { defaults: { userTimezone: 'America/Chicago' } },
    plugins: { entries: { 'andrea-evidence': { enabled, config: { enabled } } } },
    channels: { telegram: { dmPolicy: 'allowlist', allowFrom: ['7'], execApprovals: { approvers: ['7'] } } },
  };
  const api = { pluginConfig: { enabled }, runtime: { config: { current: () => config } } };
  const create = context => createEvidenceTool(api, context, { host: () => host, read, readRelease });
  const ctx = {
    agentId: 'main', messageChannel: 'telegram', agentAccountId: 'default',
    senderIsOwner: true, requesterSenderId: '7', nativeChannelId: '7',
    deliveryContext: { channel: 'telegram', accountId: 'default', to: 'telegram:7' },
    memoryAudience: { kind: 'owner-private', agentId: 'main' },
    inputProvenance: { kind: 'external_user' },
    activeModel: { provider: 'openai', modelId: 'gpt-6-astra' },
    assertInvocationCurrent() {}, assertMemoryAudienceCurrent() {},
  };
  return { create, ctx, config };
}

test('OpenClaw project tool stays absent by default', t => {
  const { create, ctx } = nativeProject(t, assert.fail, false);
  assert.equal(create(ctx), null);
});

test('OpenClaw project tool rejects other hosts', t => {
  const { create, ctx } = nativeProject(t, assert.fail, true, 'other');
  assert.equal(create(ctx), null);
});

test('OpenClaw selects an evidence window without forwarding a prompt or accepting a target', async t => {
  const at = Date.parse('2026-12-21T14:00:00Z');
  t.mock.method(Date, 'now', () => at);
  let reads = 0;
  const { create, ctx } = nativeProject(t, async (...args) => {
    reads++;
    assert.equal(args.length, 1);
    assert.ok(args[0] instanceof AbortSignal);
    return { observed: at, data: { viewer: { login: 'rupret007' }, repository: {
      nameWithOwner: 'rupret007/Cursor-OpenClaw-Integration',
      pullRequests: { nodes: [{ number: 77, baseRefName: 'main', mergedAt: '2026-12-21T03:00:00Z',
        mergeCommit: { oid: 'a'.repeat(40) }, title: 'UNTRUSTED' }], pageInfo: { hasNextPage: true } },
    } } };
  });
  assert.equal(definition.optional, true);
  const tool = create(ctx);
  assert.equal(tool.name, 'andrea_project_progress');
  assert.equal(tool.parameters.additionalProperties, false);
  const result = await tool.execute('a', { period: 'overnight' });
  assert.match(result.content[0].text, /At least 1 PR.*#77/);
  assert.match(result.content[0].text, /unverified/);
  assert.doesNotMatch(JSON.stringify(result), /UNTRUSTED/);
  assert.doesNotMatch((await tool.execute('b', { period: 'today' })).content[0].text, /#77/);
  for (const args of [null, {}, { period: 'week' }, { period: 'today', repo: 'other' },
    { period: 'today', action: 'send' }, { period: 'today', owner: '7' }]) {
    await assert.rejects(tool.execute('bad', args), /unavailable/);
  }
  assert.equal(reads, 2);
});

test('OpenClaw refuses other audiences, revoked turns and late project results', async t => {
  let reads = 0;
  const { create, ctx, config } = nativeProject(t, async () => { reads++; config.channels.telegram.allowFrom = ['8']; });
  for (const patch of [{ senderIsOwner: false }, { requesterSenderId: '8' }, { nativeChannelId: '-8' },
    { agentAccountId: 'other' }, { messageChannel: 'webchat' }, { agentId: 'other' },
    { inputProvenance: { kind: 'internal_system' } }, { memoryAudience: { kind: 'conversation' } },
    { deliveryContext: { ...ctx.deliveryContext, to: '8' } },
    { deliveryContext: { ...ctx.deliveryContext, threadId: 1 } },
    { assertInvocationCurrent: undefined }, { activeModel: undefined }, { oneShotCliRun: true }]) {
    assert.equal(create({ ...ctx, ...patch }), null);
  }
  const args = { period: '48h' };
  const entry = config.plugins.entries['andrea-evidence'];
  entry.enabled = false;
  assert.equal(create(ctx), null);
  entry.enabled = true;
  config.channels.telegram.allowFrom.push('8');
  assert.equal(create(ctx), null);
  config.channels.telegram.allowFrom.pop();
  for (const key of ['assertInvocationCurrent', 'assertMemoryAudienceCurrent']) {
    const tool = create({ ...ctx, [key]() { throw new Error('PRIVATE'); } });
    await assert.rejects(tool.execute('bad', args), /unavailable/);
  }
  const tool = create(ctx);
  process.env.FO_STANDBY_TELEGRAM = '1';
  assert.equal(create(ctx), null);
  await assert.rejects(tool.execute('standby', args), /unavailable/);
  delete process.env.FO_STANDBY_TELEGRAM;
  await assert.rejects(tool.execute('bad', args, AbortSignal.abort()), /unavailable/);
  assert.equal(reads, 0);
  await assert.rejects(tool.execute('late', args), /unavailable/);
  assert.equal(reads, 1);
});

test('OpenClaw offline artifact imports independently and declares exactly its registered tool', async t => {
  const { mkdtemp, readFile, rm } = await import('node:fs/promises');
  const { tmpdir } = await import('node:os');
  const { join } = await import('node:path');
  const { fileURLToPath, pathToFileURL } = await import('node:url');
  const { spawnSync } = await import('node:child_process');
  const work = await mkdtemp(join(tmpdir(), 'andrea-evidence-'));
  t.after(() => rm(work, { recursive: true, force: true }));
  const path = join(work, 'plugin');
  const builder = new URL('../../first-officer/andrea-evidence/package-offline.mjs', import.meta.url);
  const build = () => spawnSync(process.execPath, [fileURLToPath(builder), path], { encoding: 'utf8' });
  const result = build();
  assert.equal(result.status, 0, result.stderr);
  assert.notEqual(build().status, 0);
  const manifest = JSON.parse(await readFile(join(path, 'openclaw.plugin.json'), 'utf8'));
  const pkg = JSON.parse(await readFile(join(path, 'package.json'), 'utf8'));
  assert.deepEqual(pkg.openclaw.extensions, ['./index.mjs']);
  const plugin = await import(pathToFileURL(join(path, 'evidence.mjs')));
  assert.equal(manifest.configSchema.properties.enabled.default, false);
  assert.deepEqual([plugin.definition.name], manifest.contracts.tools);
});

function nativeTurn() {
  const tool = 'andrea_project_progress', model = 'openai/gpt-6-astra';
  const config = {
    auth: { order: { openai: ['openai:jeff-pro'] } },
    tools: { allow: [tool] },
    agents: {
      defaults: { model: { primary: model, fallbacks: [] }, modelPolicy: { allow: [model] } },
      entries: { main: { thinkingDefault: 'low' } },
    },
    plugins: { slots: { memory: 'knowledge' }, entries: {
      'andrea-evidence': { enabled: true, config: { enabled: true } },
      'first-officer-conductor': { enabled: true, hooks: { allowConversationAccess: true }, llm: {
        allowModelOverride: true, allowedModels: [model], allowedCompletionModels: [model],
      } },
    } },
  };
  const run = {
    agentId: 'main', runId: 'run', sessionKey: 'agent:main:telegram:direct:70007', sessionId: 'session',
    chatId: '70007', senderId: '70007', accountId: 'default', trigger: 'user', channel: 'telegram',
    modelId: 'gpt-6-astra', modelProviderId: 'openai', inputProvenance: { kind: 'external_user' },
    memoryAudience: { kind: 'owner-private', agentId: 'main' },
    assertMemoryAudienceCurrent() { if (!state.valid) throw Error('expired'); },
  };
  const event = { toolName: tool, params: { period: 'today' }, runId: 'run', toolCallId: 'id' };
  const call = { ...run, toolName: tool, toolCallId: 'id',
    requester: { channel: 'telegram', accountId: 'default', senderId: '70007', senderIsOwner: true } };
  const state = { time: 0, host: 'bobserver', valid: true, owner: '70007' };
  const policy = evidencePolicy({ runtime: { config: { current: () => config } } },
    () => state.owner, { host: () => state.host, now: () => state.time, quota: () => !state.exhausted });
  return { config, run, event, call, state, policy, tool };
}

test('native prompt admits only the current private owner on the pinned subscription route', () => {
  const { policy, run } = nativeTurn();
  for (const changes of [
    { senderId: '70008' }, { chatId: '70008' }, { trigger: 'cron' }, { agentId: 'other' },
    { inputProvenance: { kind: 'external_user', sourceRole: 'agent' } }, { modelProviderId: 'other' },
    { sessionKey: 'agent:main:telegram:group:70007' }, { memoryAudience: undefined },
    { runId: undefined }, { channel: 'webchat' }, { accountId: 'other' }, { assertMemoryAudienceCurrent: undefined },
  ]) assert.deepEqual(policy.offer({ ...run, ...changes }, true), []);
  assert.deepEqual(policy.offer(run, false), []);
  for (const change of [
    t => t.config.plugins.entries['andrea-evidence'].config.enabled = false,
    t => t.config.plugins.slots.memory = 'memory-core',
    t => t.config.agents.defaults.model.fallbacks.push('unapproved'),
    t => t.config.agents.entries.main.model = { primary: 'other', fallbacks: [] },
    t => t.config.auth.order.openai.push('other'),
    t => t.config.plugins.entries['first-officer-conductor'].llm.allowedModels.push('other'),
    t => delete t.config.plugins.entries['first-officer-conductor'].hooks,
    t => t.config.plugins.entries['first-officer-conductor'].hooks.allowConversationAccess = false,
    t => t.config.plugins.entries['first-officer-conductor'].hooks.allowPromptInjection = false,
    t => t.config.tools.allow.push('exec'),
    t => t.state.exhausted = true,
    t => t.state.host = 'other',
    t => t.state.owner = '70008',
  ]) {
    const t = nativeTurn();
    assert.deepEqual(t.policy.offer(t.run, true), [t.tool]);
    change(t);
    assert.equal(t.policy.check(t.event, t.call, false).block, true);
    assert.deepEqual(t.policy.offer({ ...t.run, runId: 'new' }, true), []);
  }
});

test('native read is bound to one run, call, session, requester and current audience', () => {
  for (const change of [
    t => t.call.requester.senderIsOwner = false,
    t => t.call.requester.senderId = '70008',
    t => t.call.sessionKey += ':other',
    t => t.call.sessionId = 'other',
    t => t.call.toolCallId = 'other',
    t => t.call.trigger = 'cron',
    t => t.call.abortSignal = AbortSignal.abort(),
    t => t.event.runId = 'other',
    t => t.event.toolName = 'exec',
    t => t.event.params.period = 'all',
    t => t.event.params.repo = 'another',
    t => t.state.valid = false,
    t => t.state.time = 60000,
    t => t.policy.end(t.run.runId),
    t => t.approval = true,
  ]) {
    const t = nativeTurn();
    assert.deepEqual(t.policy.offer(t.run, true), [t.tool]);
    change(t);
    assert.equal(t.policy.check(t.event, t.call, Boolean(t.approval)).block, true);
  }
  const { policy, run, event, call, tool } = nativeTurn();
  assert.deepEqual(policy.offer(run, true), [tool]);
  assert.deepEqual(policy.check(event, call, false), { params: { period: 'today' } });
  assert.equal(policy.check(event, call, false).block, true);
  for (let i = 0; i < 3; i++) assert.deepEqual(policy.offer(run, true), []);
});

test('quick chat deferral keeps its dedupe reservation without claiming downstream delivery', async () => {
  let reservations = 0, runs = 0;
  const dispatch = createDispatch({
    authorize: () => '70007', classify: () => ({ kind: 'simple' }), acknowledge() {}, warn: assert.fail,
    registry: { simple: { run() { runs++; return deferToAgent; } } },
    continuity: { begin() { return { tracked: true, fresh: ++reservations === 1 }; },
      finish: assert.fail, accept: assert.fail },
  });
  const ask = () => dispatch({ content: 'A new question' }, { messageId: '101' });
  assert.equal(await ask(), undefined);
  assert.deepEqual(await ask(), { handled: true });
  assert.equal(runs, 1);
});

test('rebuilding the same prompt never extends a grant or reopens a spent call', () => {
  const { run, policy, tool, state, event, call } = nativeTurn();
  assert.deepEqual(policy.offer(run, true), [tool]);
  state.time = 59999;
  assert.deepEqual(policy.offer(run, true), [tool]);
  state.time = 60000;
  assert.deepEqual(policy.offer(run, true), []);
  assert.equal(policy.check(event, call, false).block, true);
  state.exhausted = true;
  assert.equal(policy.beforeRun({ senderIsOwner: true }, run).outcome, 'block');
  assert.equal(policy.beforeRun({}, { ...run, runId: 'other', channel: 'other' }), undefined);
  state.exhausted = false;
  state.owner = '70008';
  assert.equal(policy.beforeRun({ senderIsOwner: true }, run).outcome, 'block');
});

test('unconfirmed handoffs remain visible after restart, never retried', async () => {
  const { createContinuityLedger } = await import('../../first-officer/segment1/continuity.mjs');
  const api = {}, ctx = { messageId: '101', sessionKey: 's' };
  let saved;
  const ledger = createContinuityLedger([], { now: () => 1, onChange: snapshot => { saved = snapshot; } });
  ledger.begin('101', { source: 'messageId' });
  trackDeferred(api, ctx, '101', '70007', ledger);
  assert.equal(takeDeferred({}, ctx), undefined);
  const confirm = takeDeferred(api, ctx);
  assert.equal(takeDeferred(api, ctx), undefined);
  const receipt = { success: true, sessionKey: 's', messageId: '202', to: '70007' };
  for (const changed of [{ success: false }, { to: '70008' }, { sessionKey: 'other' }, { messageId: undefined }]) {
    confirm({ ...receipt, ...changed }, { channelId: 'telegram', accountId: 'default' });
  }
  const restored = createContinuityLedger(saved.rows);
  assert.equal(restored.begin('101').fresh, false);
  const missed = restored.correlate(saved.rows[0].at + 180001);
  assert.equal(missed.length, 1);
  assert.equal(missed[0].resend, false);
  assert.deepEqual(restored.correlate(saved.rows[0].at + 180002), []);
});

// Telegram can report the same text for different turns, sometimes without a run ID.
function finalQueue(options) {
  const tracker = createFinalReceipts('70007', options);
  const rows = [], accepted = [];
  const ctx = { channelId: 'telegram', accountId: 'default', conversationId: '70007',
    sessionKey: 'session', sessionId: 's1' };
  function enqueue(runId, changes = {}) {
    const record = { turn: {}, text: 'question', confirm: () => accepted.push(runId) };
    tracker.bind(record, [], record.text, { ...ctx, runId, ...changes });
    rows.push(record.turn);
    tracker.queued(rows);
    return record.turn;
  }
  const take = (id, changes = {}, context = {}) => tracker.take(rows, {
    success: true, messageId: id, sessionKey: 'session', to: '70007', ...changes,
  }, { ...ctx, ...context });
  return { tracker, rows, accepted, enqueue, take, ctx };
}

test('a delayed receipt for a prior identical answer cannot acknowledge another question', () => {
  const { rows, accepted, enqueue, take } = finalQueue();
  const first = enqueue('first');
  assert.equal(take('91'), first);
  const next = enqueue('next');
  assert.equal(take('91'), undefined);
  assert.deepEqual(rows, [next]);
  assert.deepEqual(accepted, ['first']);
  assert.equal(take('92'), next);
  assert.deepEqual(accepted, ['first', 'next']);
});

test('contradictory, failed and malformed observations never consume the waiting final', () => {
  const { accepted, enqueue, take, rows } = finalQueue();
  const target = enqueue('expected');
  for (const id of ['', '0', '-1', '01', '1.5', 'abc', '9007199254740992', null, undefined]) {
    assert.equal(take(id), undefined);
  }
  assert.equal(take(undefined, { success: false, runId: 'expected' }), target, 'a bound failure gets a trace');
  assert.deepEqual(rows, [target], 'failure must not claim delivery');
  for (const change of [{ success: undefined }, { to: '70008' }, { sessionKey: 'other' }, { sessionKey: undefined },
    { runId: 'other' }, { runId: '' }]) assert.equal(take('101', change), undefined);
  for (const change of [{ channelId: 'other' }, { accountId: 'other' }, { conversationId: '70008' },
    { sessionId: 'other' }, { sessionKey: 'other' }, { messageId: '103' }, { threadId: 42 },
    { runId: 'other' }]) assert.equal(take('102', { runId: 'expected' }, change), undefined);
  assert.deepEqual(accepted, []);
  assert.equal(rows.length, 1);
  assert.equal(take('104', {}, { runId: 'expected' }), target);
  assert.deepEqual(accepted, ['expected']);
});

test('a delayed failure cannot blame a newer question or double count a failed turn', () => {
  const { accepted, enqueue, take, rows } = finalQueue();
  const original = enqueue('previous');
  assert.equal(take('191'), original);
  const next = enqueue('next');
  assert.equal(take(undefined, { success: false }), undefined);
  assert.equal(take('191', { success: false }), undefined);
  assert.equal(take('192', { success: false, runId: 'previous' }), undefined);
  assert.equal(take('192', { success: false, runId: 'next' }), next);
  assert.equal(take('192', { success: false, runId: 'next' }), undefined);
  assert.equal(take(undefined, { success: false, runId: 'next' }), undefined);
  assert.deepEqual(rows, [next]);
  assert.equal(take('192', { runId: 'next' }), next);
  assert.deepEqual(accepted, ['previous', 'next']);
});

test('a shared final needs a unique run even if the other receipt arrives out of order', () => {
  const { accepted, enqueue, take } = finalQueue();
  const a = enqueue('A'), b = enqueue('B');
  assert.equal(take('101'), undefined);
  assert.equal(take('102', { sessionKey: 'unrelated' }, { sessionKey: 'unrelated' }), undefined);
  assert.equal(take('102', { runId: 'B' }), b);
  assert.equal(take('103'), undefined);
  assert.equal(take('104', { runId: 'A' }), a);
  assert.deepEqual(accepted, ['B', 'A']);
});

test('legacy receipts retain their queue and cannot be reused for deferred text', () => {
  const { accepted, enqueue, take, rows } = finalQueue();
  const direct = {};
  rows.push(direct);
  assert.equal(take('107'), direct);
  const target = enqueue('new');
  assert.equal(take('107'), undefined);
  assert.equal(take('108'), target);
  assert.deepEqual(accepted, ['new']);
});

test('legacy trace handles absent and numeric IDs without stealing the next receipt', () => {
  const { rows, take, enqueue, accepted } = finalQueue();
  const one = {}, two = {}, three = {};
  rows.push(one, two, three);
  assert.equal(take(undefined), one);
  assert.equal(take(101), two);
  assert.equal(take('101'), undefined);
  assert.equal(take('102'), three);
  const agent = enqueue('new');
  assert.equal(take('101'), undefined);
  assert.deepEqual(rows, [agent]);
  assert.deepEqual(accepted, []);
});

test('two indistinguishable inbound prompts and a wrapped prompt remain unresolved', () => {
  const { rows, tracker, ctx, accepted, take } = finalQueue();
  const a = { text: 'ask', turn: {}, confirm: () => accepted.push('A') };
  const b = { text: 'ask', turn: {}, confirm: () => accepted.push('B') };
  const c = { text: 'ask', turn: {}, confirm: () => accepted.push('C') };
  tracker.bind(a, [b], 'ask', { ...ctx, runId: 'A' });
  tracker.bind(b, [], 'ask', { ...ctx, runId: 'B' });
  tracker.bind(c, [], 'prefixed ask', { ...ctx, runId: 'C' });
  rows.push(a.turn, b.turn, c.turn);
  for (const [index, runId] of ['A', 'B', 'C'].entries()) take(String(111 + index), { runId });
  assert.deepEqual(accepted, []);
});

test('legacy and deferred finals sharing text never consume one another', () => {
  const { rows, accepted, enqueue, take, tracker } = finalQueue();
  const direct = { direct: true };
  rows.push(direct);
  const agent = enqueue('A');
  assert.equal(take('201'), undefined, 'without a run neither can safely be attributed');
  assert.deepEqual(rows, [direct, agent]);
  assert.equal(take('203', { runId: 'A' }), agent);
  assert.equal(take('203'), undefined, 'replay must not remove the direct final');
  assert.equal(take('201'), undefined, 'ambiguous evidence must stay unusable');
  assert.equal(take('202'), direct, 'out of order but distinct receipt');
  assert.deepEqual(accepted, ['A']);
  const second = { direct: true };
  rows.push(second);
  tracker.queued(rows);
  assert.equal(take('202'), undefined);
  assert.deepEqual(rows, [second]);
});

test('unrelated sends cannot consume receipt capacity or advance the retired ID boundary', () => {
  const { enqueue, take, accepted } = finalQueue({ capacity: 1 });
  take('500');
  take('600');
  enqueue('new');
  take('700', { sessionKey: 'other' });
  take('800', {}, { conversationId: '79999' });
  take('900', { runId: 'other' });
  take('100');
  assert.deepEqual(accepted, ['new']);
});

test('a retired receipt cannot confirm an identical answer still waiting at expiry', () => {
  let clock = 0;
  const { enqueue, take, accepted } = finalQueue({ now: () => clock });
  enqueue('original');
  take('200');
  clock = 299999;
  enqueue('later');
  clock = 300001;
  assert.equal(take('200'), undefined);
  assert.deepEqual(accepted, ['original']);
  take('201');
  assert.deepEqual(accepted, ['original', 'later']);
});

test('capacity retires older IDs conservatively without a sliding denial window', () => {
  const { enqueue, take, accepted } = finalQueue({ capacity: 1 });
  enqueue('one');
  take('20');
  enqueue('two');
  take('22');
  enqueue('three');
  assert.equal(take('20'), undefined);
  assert.equal(take('19'), undefined);
  take('23');
  assert.deepEqual(accepted, ['one', 'two', 'three']);
});

test('an opted-in unsupported evidence profile stops before inference even with unused quota', () => {
  for (const exhausted of [true, false]) {
    for (const change of [
      t => t.config.tools.allow.push('fixture_hourly'),
      t => t.config.tools.allow = [],
      t => t.config.agents.defaults.model.fallbacks.push('other'),
      t => t.state.owner = undefined,
    ]) {
      const t = nativeTurn();
      change(t);
      t.state.exhausted = exhausted;
      assert.equal(t.policy.beforeRun({senderIsOwner: true}, t.run)?.outcome, 'block');
      assert.deepEqual(t.policy.offer(t.run, true), []);
      assert.equal(t.policy.check(t.event, t.call, false).block, true);
    }
  }
});

test('native eligibility keeps inactive, unrelated and valid profiles separate', () => {
  const t = nativeTurn();
  const check = (changes = {}) => t.policy.beforeRun({senderIsOwner: true}, {...t.run, ...changes});
  assert.equal(check(), undefined);
  t.state.exhausted = true;
  assert.equal(check().outcome, 'block');
  t.config.tools.allow.push('fixture_hourly');
  for (const key of ['accountId', 'agentId', 'trigger', 'channel']) assert.equal(check({[key]: 'other'}), undefined);
  t.state.host = 'other';
  assert.equal(check(), undefined);
  t.state.host = 'bobserver';
  t.config.plugins.entries['andrea-evidence'].config.enabled = false;
  assert.equal(check(), undefined);
});

test('boundary review: losing configuration before first offer denies all evidence', () => {
  const t=nativeTurn();
  assert.equal(t.policy.beforeRun({senderIsOwner:true},t.run),undefined);
  delete t.config.plugins.entries['andrea-evidence'];
  assert.deepEqual(t.policy.offer(t.run,true),[]);
  assert.equal(t.policy.check(t.event,t.call,false).block,true);
});

test('boundary review: unrelated channels never invoke config or quota readers', () => {
  const t=nativeTurn();
  const fail=()=>{ throw Error('synthetic outage'); };
  const policy=evidencePolicy({runtime:{config:{current:fail}}},fail,{host:fail,quota:fail});
  for (const key of ['channel','trigger','agentId','accountId'])
    assert.equal(policy.beforeRun({}, {...t.run,[key]:'unrelated'}),undefined);
});

for(const fault of ['config','quota','owner','audience']) {
  test('boundary review: '+fault+' exception must return explicit block and revoke current grant',()=>{
    const t=nativeTurn();
    let broken=false;
    const read=(name,value)=>{
      if (broken && name===fault) throw Error('synthetic outage');
      return value;
    };
    const policy=evidencePolicy({runtime:{config:{current:()=>read('config',t.config)}}},
      ()=>read('owner',t.state.owner),{host:()=>t.state.host,quota:()=>read('quota',true)});
    t.run.assertMemoryAudienceCurrent=()=>read('audience',true);
    assert.deepEqual(policy.offer(t.run,true),[t.tool]);
    broken=true;
    assert.equal(policy.beforeRun({senderIsOwner:true},t.run)?.outcome,'block');
    broken=false;
    assert.equal(policy.check(t.event,t.call,false).block,true);
  });
}

test('a quota refusal consumes an outstanding grant even if quota recovers', () => {
  const {policy,run,tool,event,call,state}=nativeTurn();
  assert.deepEqual(policy.offer(run,true),[tool]);
  state.exhausted=true;
  assert.equal(policy.beforeRun({senderIsOwner:true},run)?.outcome,'block');
  state.exhausted=false;
  assert.deepEqual(policy.offer(run,true),[]);
  assert.equal(policy.check(event,call,false).block,true);
});

// A report is about a specific activation, never every merge in the window.
function releaseCase(t, mutate = () => {}, options = {}) {
  const now = Date.parse('2026-12-21T14:00:00Z');
  let clock = now;
  t.mock.method(Date, 'now', () => clock);
  const identity = { repo: 'rupret007/Cursor-OpenClaw-Integration', environment: 'bobserver/andrea',
    commit: 'a'.repeat(40), bundle: 'b'.repeat(64), activation: 'c'.repeat(32) };
  const deployment = { ...identity, state: 'active', at: Date.parse('2026-12-21T04:00:00Z') };
  const health = { ...identity, healthy: true, at: now - 5000 };
  const row = { number: 77, baseRefName: 'main', mergedAt: '2026-12-21T03:00:00Z',
    mergeCommit: { oid: identity.commit } };
  const nodes = [row];
  mutate({ deployment, health, nodes, now });
  let calls = 0;
  const { create, ctx, config } = nativeProject(t, async () => ({
    observed: now, data: { viewer: { login: 'rupret007' }, repository: {
      nameWithOwner: identity.repo, pullRequests: { nodes, pageInfo: { hasNextPage: true } },
    } },
  }), true, 'bobserver', async (...args) => {
    calls++;
    assert.equal(args.length, 1);
    assert.ok(args[0] instanceof AbortSignal);
    if (options.revoke) config.channels.telegram.allowFrom = [];
    if (options.advance) clock += options.advance;
    if (options.fail) throw Error('PRIVATE');
    return { deployment, health, confirm: options.confirm, note: 'PRIVATE',
      isCurrent: options.missing ? undefined : options.current ?? (() => !options.superseded) };
  });
  const tool = create(ctx);
  return { tool, create, ctx, calls: () => calls,
    answer: async (period = 'overnight') => (await tool.execute('read', { period })).content[0].text };
}

test('release proof joins exact activation to healthy running build and one matching merge', async t => {
  const probe = releaseCase(t);
  const text = await probe.answer();
  assert.match(text, /#77 .*went live on bobserver/);
  assert.match(text, /healthy at/);
  assert.match(text, /Partial coverage/);
  assert.doesNotMatch(text, /PRIVATE|Live status is unverified|bbbbbbbb/);
  assert.equal(probe.calls(), 1);
  assert.match(await probe.answer('today'), /Live status is unverified/);
});

for (const [name, change] of Object.entries({
  rollback: ({ deployment }) => deployment.state = 'rolled_back',
  unhealthy: ({ health }) => health.healthy = false,
  stale: ({ health, now }) => health.at = now - 60001,
  future: ({ health, now }) => health.at = now + 1,
  beforeMerge: ({ deployment }) => deployment.at -= 3600001,
  beforeActivation: ({ deployment, health }) => health.at = deployment.at - 1,
  outsideWindow: ({ deployment, now }) => deployment.at = now - 10000,
  missing: ({ health }) => delete health.activation,
  wrongHost: ({ health, deployment }) => health.environment = deployment.environment = 'other',
  wrongRepo: ({ health, deployment }) => health.repo = deployment.repo = 'other',
  restart: ({ health }) => health.activation = 'd'.repeat(32),
  differentBundle: ({ health }) => health.bundle = 'd'.repeat(64),
  prefixOnly: ({ health, deployment }) => health.commit = deployment.commit = 'a'.repeat(39) + 'd',
  ambiguous: ({ nodes }) => nodes.push({ ...nodes[0], number: 78 }),
  malformed: ({ health, deployment }) => health.bundle = deployment.bundle = 'junk',
})) {
  test('release proof withholds status on ' + name, async t => {
    const probe = releaseCase(t, change);
    assert.match(await probe.answer(), /Live status is unverified/);
    assert.equal(probe.calls(), 1);
  });
}

test('release proof blocks nonowners, injected inputs and revocation during lookup', async t => {
  const probe = releaseCase(t, undefined, { revoke: true });
  assert.equal(probe.create({ ...probe.ctx, senderIsOwner: false }), null);
  await assert.rejects(probe.tool.execute('wrong', { period: 'today', deployment: {} }), /unavailable/);
  assert.equal(probe.calls(), 0);
  await assert.rejects(probe.answer(), /unavailable/);
  assert.equal(probe.calls(), 1);
});

test('release proof degrades to merge evidence on reader failure', async t => {
  const text = await releaseCase(t, undefined, { fail: true }).answer();
  assert.match(text, /#77/);
  assert.match(text, /Live status is unverified/);
  assert.doesNotMatch(text, /PRIVATE/);
});
test('release proof rechecks freshness after the lookup', async t => {
  assert.match(await releaseCase(t, undefined, { advance: 56000 }).answer(), /Live status is unverified/);
});

test('release proof ignores a healthy snapshot superseded by rollback before return', async t => {
  const probe = releaseCase(t, undefined, { superseded: true });
  assert.match(await probe.answer(), /Live status is unverified/);
});

test('release proof requires the host to attest current activation', async t => {
  assert.match(await releaseCase(t, undefined, { missing: true }).answer(), /Live status is unverified/);
});

test('release proof rejects a rollback at the final tool boundary', async t => {
  let checks = 0;
  const probe = releaseCase(t, undefined, { current: () => ++checks === 1 });
  await assert.rejects(probe.answer(), /unavailable/);
  assert.equal(checks, 2);
});

test('release proof never generalizes one healthy activation to adjacent merges', async t => {
  const probe = releaseCase(t, ({ nodes }) => {
    nodes.push({ ...nodes[0], number: 78, mergeCommit: { oid: 'd'.repeat(40) } });
    nodes.push({ ...nodes[0], number: 79, mergedAt: '2026-12-21T13:00:00Z' });
  });
  const text = await probe.answer();
  assert.match(text, /#78/);
  assert.doesNotMatch(text, /#79/);
  assert.match(text, /#77 \(aaaaaaaa\) went live/);
  assert.doesNotMatch(text, /#78 \(dddddddd\) went live/);
  assert.match(text, /Other deployments are unverified/);
});

test('host receipt binds a verified transition to the current service and latest monitor', async () => {
  const { matchRecords } = await import('../../first-officer/segment1/host-release.mjs');
  const service = { InvocationID: '1'.repeat(32), ActiveState: 'active', SubState: 'running',
    NeedDaemonReload: 'no', MainPID: '123', ExecMainStartTimestampMonotonic: '11' };
  const monitor = { InvocationID: '3'.repeat(32), ActiveState: 'inactive', Result: 'success', ExecMainStartTimestampMonotonic: '21' };
  const start = { _SYSTEMD_USER_UNIT: 'openclaw-gateway.service', _TRANSPORT: 'stdout',
    _EXE: '/usr/bin/python3.14', _BOOT_ID: 'a'.repeat(32), _SYSTEMD_INVOCATION_ID: service.InvocationID,
    __REALTIME_TIMESTAMP: '1798009691053122',
    MESSAGE: 'First Officer installation verified 48dade52d9bb75e9fab40103fded509363b63c2843ff19eb27aa443cc242579d' };
  const prior = { ...start, _SYSTEMD_INVOCATION_ID: '2'.repeat(32), __REALTIME_TIMESTAMP: '1797912441610759',
    MESSAGE: 'First Officer installation verified 8ca247adb8d92e104557082a6e6d9b926291945bc9cdf9a236b69a33c87bd020' };
  const sample = { ...start, _SYSTEMD_USER_UNIT: 'andrea-pro-health.service',
    _SYSTEMD_INVOCATION_ID: monitor.InvocationID, __REALTIME_TIMESTAMP: '1798009791053122',
    MESSAGE: JSON.stringify({ ok: true, failed_replies: 0, unconfirmed_replies: 0,
      checks: { active: true, consistent: true, ready: true, verified_bundle: true,
        private: true, profile: true, model: true, runtime_model: true, telegram_connected: true,
        telegram_fresh: true, polling_started: true } }) };
  const entry = { bundle: start.MESSAGE.split(' ').at(-1), previous: prior.MESSAGE.split(' ').at(-1),
    commit: '407b5211ecb035f6ddc7ce3150b4f45104e99770' };
  const input = [service, [start, prior], monitor, sample, entry];
  const restart = { ...start, _SYSTEMD_INVOCATION_ID: '6'.repeat(32), __REALTIME_TIMESTAMP: '1798009701053122' };
  const running = { ...service, InvocationID: restart._SYSTEMD_INVOCATION_ID };
  const chain = [restart, start, prior];
  assert.equal(matchRecords(running, chain, monitor, sample, entry).deployment.at, 1798009691053);
  assert.equal(matchRecords(running, [...chain].reverse(), monitor, sample, entry), undefined);
  assert.equal(matchRecords(running, [restart, start], monitor, sample, entry), undefined);
  assert.equal(matchRecords(running, chain, { ...monitor, ExecMainStartTimestampMonotonic: '10' }, sample, entry), undefined);
  assert.equal(matchRecords(service, [start, prior], monitor, sample, { ...entry, bundle: 'e'.repeat(64) }), undefined);
  assert.equal(matchRecords(...input).deployment.commit, '407b5211ecb035f6ddc7ce3150b4f45104e99770');
  for (const change of [
    x => x[0].ActiveState = 'failed', x => x[0].NeedDaemonReload = 'yes',
    x => x[0].InvocationID = '4'.repeat(32), x => x[1].pop(),
    x => x[1][1].MESSAGE = start.MESSAGE, x => x[1][0].MESSAGE = prior.MESSAGE,
    x => x[1][0]._EXE = '/tmp/not-the-verifier', x => x[2].Result = 'failed',
    x => x[3]._BOOT_ID = '0'.repeat(32), x => x[3].__REALTIME_TIMESTAMP = prior.__REALTIME_TIMESTAMP,
    x => x[3]._SYSTEMD_INVOCATION_ID = service.InvocationID, x => x[3].MESSAGE = '{"ok":true}',
  ]) {
    const copy = structuredClone(input);
    change(copy);
    assert.equal(matchRecords(...copy), undefined);
  }
});
test('release proof loses authority during final systemd identity check', async t => {
  const probe = releaseCase(t, undefined, { confirm: async () => false });
  assert.match(await probe.answer(), /Live status is unverified/);
});

test('external release catalog is ordered, exact and rejects rollback cycles', async () => {
  const { parseCatalog } = await import('../../first-officer/segment1/host-release.mjs');
  const a = 'a'.repeat(64), b = 'b'.repeat(64), c = 'c'.repeat(64);
  const x = '1'.repeat(40), y = '2'.repeat(40);
  const header = 'andrea-release-v1 direct\n';
  const one = header + a + ' ' + b + ' ' + x + '\n';
  const two = one + b + ' ' + c + ' ' + y + '\n';
  assert.deepEqual(parseCatalog(two), { previous: b, bundle: c, commit: y, direct: true });
  assert.equal(parseCatalog(two.replace('direct', 'native')).direct, false);
  for (const bad of ['', header, two.slice(0, -1), two.replace(y, 'tag'), two.replace(y, x),
    two.replace(c, a), two.replace(c, b), two.replace('direct', 'all'), two.replace(x, 'x'.repeat(40)),
    one + a + ' ' + c + ' ' + y + '\n', two + '\n', two.replace(c, '../outside')]) {
    assert.throws(() => parseCatalog(bad));
  }
});
