import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { inspect } from 'node:util';
import { PROJECTS, createReleaseView, isReadOnlyCommand, liveReader } from '../../first-officer/release-view.mjs';
import { checkOpenCount, redact } from './release-view-live.mjs';

const PR = 'isDraft,reviewDecision';
const IDENTIFYING_PR = 'number,title,isDraft,reviewDecision,headRefName,url';
const RUN = 'headSha,status,conclusion,workflowName,createdAt,url';

const here = dirname(fileURLToPath(import.meta.url));
const fixtures = join(here, '..', 'fixtures', 'release-view');
const tool = join(here, '..', '..', 'first-officer', 'release-view.mjs');
const liveCheck = join(here, 'release-view-live.mjs');

const load = async (name) => JSON.parse(await readFile(join(fixtures, name), 'utf8'));

function kindOf(args) {
  if (args[0] === 'pr') return 'pr-list';
  if (args[0] === 'run') return 'run-list';
  if (args[1].endsWith('/commits/main')) return 'commit-main';
  if (args[1].endsWith('/pages/builds/latest')) return 'pages-build';
  return 'compare';
}

// Saved gh JSON only. An override replaces one saved reading; an Error makes that source fail.
function fakeGh(overrides = {}) {
  return async (args) => {
    const repository = args[1] === 'list' ? args[3] : 'rupret007/' + args[1].split('/')[2];
    const key = PROJECTS.find((project) => project.repo === repository).key;
    const name = key + '.' + kindOf(args);
    if (Object.hasOwn(overrides, name)) {
      if (overrides[name] instanceof Error) throw overrides[name];
      return overrides[name];
    }
    return load(name + '.json');
  };
}

async function fakeLive(overrides = {}) {
  const saved = new Set(await readdir(fixtures));
  return async (project) => {
    if (Object.hasOwn(overrides, project.key)) {
      if (overrides[project.key] instanceof Error) throw overrides[project.key];
      return overrides[project.key];
    }
    return saved.has(project.key + '.live.json') ? load(project.key + '.live.json') : { health: 'unverified', sha: null };
  };
}

// Everything an error carries except its stack, which always names the checkout path. An
// attached error (a cause) is searched the same way.
function exposed(error) {
  return [String(error), ...Reflect.ownKeys(error).filter((key) => key !== 'stack').map((key) =>
    String(key) + ': ' + (error[key] instanceof Error ? exposed(error[key])
      : inspect(error[key], { depth: null, showHidden: true })))].join('\n');
}

const lineFor = (table, name) => table.split('\n').find((line) => line.startsWith(name));

const TABLE = [
  'Project              Open  Ready  Draft  Appr/Chg/Wait  Main CI    Live       Health',
  '------------------  -----  -----  -----  -------------  ---------  ---------  -----------',
  'BandDuder              23      3     20         0/0/23  pass       59ed8ada   healthy',
  'ConsoleIQ              13      2     11         0/0/13  withheld   withheld   withheld',
  'Rad Dad                 3      0      3          0/0/3  pass       c0ab7cda   healthy',
  'Stalemate            100+    62+    38+     0+/0+/100+  pass       —          healthy',
  'Andrea Integration      5      0      5          0/0/5  pass       6ef756b1   healthy',
].join('\n');
const CONSOLEIQ_LINE = 'ConsoleIQ              13      2     11         0/0/13  withheld   withheld   withheld';

test('saved gh JSON renders a stable short table', async () => {
  const view = createReleaseView({ gh: fakeGh(), live: await fakeLive() });
  const first = await view();
  assert.equal(first.table, TABLE);
  assert.deepEqual(first.notes, [
    'Live matches main: BandDuder, Rad Dad, Andrea Integration.',
    'Live is unverified: Stalemate.',
    'Details withheld: ConsoleIQ (counts only).',
    'At least 100 open pull requests: Stalemate.',
  ]);
  assert.deepEqual(await view(), first, 'the same saved readings render identically');
  for (const project of PROJECTS) {
    const saved = await load(project.key + '.pr-list.json');
    const counts = first.rows.find((row) => row.key === project.key).counts;
    if (project.restricted) {
      assert.deepEqual(counts, saved);
      continue;
    }
    assert.equal(counts.open, saved.length);
    // No pull request text, branch name or link from any saved list reaches the reply.
    for (const pr of saved) {
      for (const value of [pr.title, pr.headRefName, pr.url]) {
        if (value && value !== 'redacted') assert.ok(!first.text.includes(value), value + ' must not be shown');
      }
    }
  }
  assert.doesNotMatch(first.text, /rupret007/);
});

test('says plainly when live is behind main and never turns a difference into current', async () => {
  // The saved Rad Dad readings match; move main ahead of the saved live SHA.
  const main = '1'.repeat(40);
  const live = (await load('raddad.live.json')).sha;
  assert.equal((await load('raddad.commit-main.json')).sha, live, 'the saved Rad Dad readings match');
  const behind = await createReleaseView({ gh: fakeGh({
    'raddad.commit-main': { sha: main },
    'raddad.compare': redact(PROJECTS.find((project) => project.key === 'raddad'),
      ['api', 'repos/rupret007/RadDadSite/compare/' + live + '...main'],
      { ahead_by: 2, behind_by: 0, status: 'ahead' }),
  }), live: await fakeLive({ raddad: { health: 'healthy', sha: live } }) })();
  assert.match(behind.notes[0], /^Live is behind main: Rad Dad by 2 commits\.$/);
  assert.match(lineFor(behind.table, 'Rad Dad'), /^Rad Dad\s+3\s+0\s+3\s+0\/0\/3\s+old pass\s+[a-f0-9]{8}\s+healthy$/);

  const unknown = await createReleaseView({ gh: fakeGh({
    'raddad.commit-main': { sha: main },
    'raddad.compare': new Error('comparison unavailable'),
  }), live: await fakeLive({ raddad: { health: 'healthy', sha: live } }) })();
  assert.match(unknown.notes[0], /^Live differs from main: Rad Dad\.$/);
});

test('an unavailable source is reported, never guessed', async () => {
  const view = createReleaseView({ gh: fakeGh({ 'consoleiq.pr-list': new Error('unavailable') }),
    live: await fakeLive({ bandduder: new Error('unreachable') }) });
  const result = await view();
  const row = (key) => result.rows.find((entry) => entry.key === key);
  assert.equal(row('consoleiq').counts, null);
  assert.equal(row('bandduder').health, 'unverified');
  assert.match(result.notes.join('\n'), /Pull requests unavailable: ConsoleIQ\./);
  assert.match(result.notes.join('\n'), /Live is unverified: BandDuder, Stalemate\./);
});

test('ConsoleIQ is counts only on every route, in every output and in every saved reading', async () => {
  const counts = { open: 13, atLeast: false, ready: 2, draft: 11, approved: 0, changes: 0, waiting: 13 };
  const first = await createReleaseView({ gh: fakeGh(), live: await fakeLive() })();
  // A route is not an input at all. Any value a caller passes cannot widen the reply.
  for (const route of [undefined, null, '', 'minimax/MiniMax-M4', 'openai/gpt-6-astra', 'anthropic/claude-opus']) {
    const asked = [];
    const gh = fakeGh();
    const result = await createReleaseView({ gh: async (args) => { asked.push(args); return gh(args); },
      live: await fakeLive(), route })();
    assert.deepEqual(result, first, 'route ' + String(route) + ' must not change the view');
    assert.deepEqual(result.rows.find((row) => row.key === 'consoleiq'),
      { key: 'consoleiq', name: 'ConsoleIQ', restricted: true, counts });
    assert.equal(lineFor(result.table, 'ConsoleIQ'), CONSOLEIQ_LINE);
    // The only command issued for the restricted repository is its pull request listing.
    assert.deepEqual(asked.filter((args) => JSON.stringify(args).includes('consoleIQ')),
      [['pr', 'list', '--repo', 'rupret007/consoleIQ', '--state', 'open', '--limit', '100', '--json', PR]]);
  }
  assert.doesNotMatch(first.text, /consoleIQ|rupret007/);

  const names = (await readdir(fixtures)).filter((name) => name.startsWith('consoleiq.'));
  assert.deepEqual(names, ['consoleiq.pr-list.json'], 'no CI, commit, live or comparison reading is saved');
  assert.deepEqual(await load('consoleiq.pr-list.json'), counts, 'only totals may be stored');
  assert.equal(isReadOnlyCommand(['pr', 'list', '--repo', 'rupret007/consoleIQ',
    '--state', 'open', '--limit', '100', '--json', IDENTIFYING_PR]), false);
});

test('the live count check uses the restricted display name for matches and mismatches', async () => {
  const project = PROJECTS.find((entry) => entry.restricted);
  const list = async () => ({ stdout: '13\n' });
  assert.equal(await checkOpenCount(project, 13, list), 'ConsoleIQ: view 13 = gh pr list 13');
  await assert.rejects(checkOpenCount(project, 12, list), (error) => {
    assert.match(error.message, /^ConsoleIQ open count must match gh pr list/);
    assert.doesNotMatch(exposed(error), /rupret007|consoleIQ/);
    return true;
  });
});

test('restricted command failures and invalid counts never print command or response data', async () => {
  const project = PROJECTS.find((entry) => entry.restricted);
  const failure = Object.assign(new Error('failed ' + project.repo), { cmd: project.repo, stderr: 'private' });
  for (const run of [async () => { throw failure; }, async () => ({ stdout: 'private' }),
    async () => ({ stdout: '{"private":true}' })]) {
    await assert.rejects(checkOpenCount(project, 13, run), (error) => {
      assert.match(error.message, /^ConsoleIQ open count unavailable$/);
      assert.doesNotMatch(exposed(error), /rupret007|consoleIQ|private/);
      return true;
    });
  }
});

test('the privacy check ignores only the stack and still finds a leak anywhere else', () => {
  const private_ = 'rupret007/consoleIQ';
  const clean = new Error('unavailable');
  clean.stack = 'Error: unavailable\n    at /home/' + private_ + '/file.mjs';
  assert.doesNotMatch(exposed(clean), /rupret007|consoleIQ/);
  for (const leak of [new Error(private_), Object.assign(new Error('x'), { cmd: private_ }),
    Object.assign(new Error('x'), { detail: { argv: [private_] } }),
    new Error('x', { cause: new Error(private_) }),
    new Error('x', { cause: Object.assign(new Error('y'), { stderr: private_ }) })]) {
    assert.match(exposed(leak), /rupret007\/consoleIQ/);
  }
});

test('no live query reaches the NanoBot repository', async () => {
  assert.ok(!PROJECTS.some((project) => /nanobot/i.test(project.repo)), 'NanoBot is not an active project');
  const repository = 'rupret007/Andrea_NanoBot';
  for (const name of [repository, 'rupret007/andrea_nanobot']) {
    for (const args of [
      ['pr', 'list', '--repo', name, '--state', 'open', '--limit', '100', '--json', PR],
      ['pr', 'list', '--repo', name, '--state', 'open', '--limit', '100', '--json', IDENTIFYING_PR],
      ['run', 'list', '--repo', name, '--branch', 'main', '--limit', '30', '--json', RUN],
      ['api', 'repos/' + name + '/commits/main'],
      ['api', 'repos/' + name + '/pages/builds/latest'],
      ['api', 'repos/' + name + '/compare/' + 'a'.repeat(40) + '...main'],
    ]) assert.equal(isReadOnlyCommand(args), false, args.join(' '));
  }
  const runs = [];
  await createReleaseView({ gh: async (args) => { runs.push(args); throw new Error('unavailable'); },
    live: async () => ({ health: 'unverified', sha: null }) })();
  const listed = new Set(PROJECTS.map((project) => project.repo));
  assert.equal(runs.length, 13);
  assert.ok(!JSON.stringify(runs).toLowerCase().includes('nanobot'), 'no command names the NanoBot repository');
  for (const args of runs) {
    const name = args[1] === 'list' ? args[3] : 'rupret007/' + args[1].split('/')[2];
    assert.ok(listed.has(name), name + ' is an active project');
  }
});

test('the fixture saver keeps a restricted reading to counts and never maps a live snapshot', async () => {
  const restricted = PROJECTS.find((project) => project.restricted);
  const open = PROJECTS.find((project) => !project.restricted);
  const listed = [{ number: 7, title: 'private', isDraft: true, reviewDecision: '',
    headRefName: 'private', url: 'https://example.invalid/7' },
    { isDraft: false, reviewDecision: 'CHANGES_REQUESTED' },
    { isDraft: false, reviewDecision: 'APPROVED' },
    { isDraft: true, reviewDecision: 'REVIEW_REQUIRED' }];
  const args = ['pr', 'list', '--repo', restricted.repo];
  const totals = { open: 4, atLeast: false, ready: 2, draft: 2, approved: 1, changes: 1, waiting: 2 };
  const saved = redact(restricted, args, listed);
  assert.deepEqual(saved, totals);
  assert.deepEqual(redact(restricted, args, [...listed].reverse()), totals);
  assert.equal(redact(restricted, args, [{ isDraft: true, reviewDecision: 'private' }]), undefined);
  for (const reading of [listed, saved, { ...saved, private: listed }, { ...saved, open: 5 }]) {
    const result = await createReleaseView({ gh: fakeGh({ 'consoleiq.pr-list': reading }), live: await fakeLive() })();
    assert.deepEqual(result.rows.find((row) => row.restricted).counts, reading.open === 5 ? null : totals);
  }
  // A live snapshot is an object, never a list. It is not saved for a restricted project.
  assert.equal(redact(restricted, ['live', restricted.key], { health: 'healthy', sha: 'a'.repeat(40) }), undefined);
  assert.equal(redact(restricted, ['run', 'list', '--repo', restricted.repo], [{ status: 'completed' }]), undefined);
  assert.equal(redact(restricted, ['api', 'repos/' + restricted.repo + '/commits/main'], { sha: 'b'.repeat(40) }), undefined);
  assert.deepEqual(redact(open, ['live', open.key], { health: 'healthy', sha: null }), { health: 'healthy', sha: null });
  assert.deepEqual(redact(open, ['api', 'repos/' + open.repo + '/commits/main'],
    { sha: 'c'.repeat(40), commit: { message: 'private' } }), { sha: 'c'.repeat(40) });
});

test('comparison fixtures retain only the number of commits ahead of live', () => {
  const project = PROJECTS.find((entry) => entry.key === 'bandduder');
  const args = ['api', 'repos/' + project.repo + '/compare/abcdef12...main'];
  const response = {
    ahead_by: 2, behind_by: 0, status: 'ahead',
    commits: [{ commit: { author: { email: 'author@example.invalid' }, message: 'private' } }],
    files: [{ filename: 'private.txt', patch: '+private' }],
  };
  assert.deepEqual(redact(project, args, response), { ahead_by: 2 });
  assert.deepEqual(redact(project, args, { ...response, ahead_by: 0 }), { ahead_by: 0 });
  for (const ahead_by of [undefined, -1, 'private', response.commits]) {
    assert.equal(redact(project, args, { ...response, ahead_by }), undefined);
  }
  assert.equal(redact(PROJECTS.find((entry) => entry.restricted), args, response), undefined);
});

test('the saved readings carry no personal data', async () => {
  const address = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
  for (const name of await readdir(fixtures)) {
    const text = await readFile(join(fixtures, name), 'utf8');
    assert.doesNotMatch(text, address, name + ' must hold no email address');
    if (name.endsWith('.commit-main.json')) {
      assert.deepEqual(Object.keys(JSON.parse(text)), ['sha'], name + ' holds the main SHA alone');
    }
    if (name.endsWith('.compare.json')) {
      const comparison = JSON.parse(text);
      assert.deepEqual(Object.keys(comparison), ['ahead_by']);
      assert.ok(Number.isSafeInteger(comparison.ahead_by) && comparison.ahead_by >= 0);
    }
  }
});

test('the tool contains no write gh subcommand and refuses one at run time', async () => {
  const write = /\b(?:pr|issue|release|repo|run)(?:\s+|['"`]\s*,\s*['"`])(?:merge|close|comment|edit|create|delete|reopen|review|ready)\b|--method\b|-X\b/;
  for (const verb of ['merge', 'close', 'comment', 'edit']) {
    assert.match('gh pr ' + verb, write);
    assert.match("['pr', '" + verb + "']", write);
    assert.match(JSON.stringify(['pr', verb]), write);
  }
  for (const file of [tool, liveCheck]) {
    const source = await readFile(file, 'utf8');
    assert.doesNotMatch(source, write, file + ' must not contain a write gh subcommand');
  }
  const repository = 'rupret007/StoryBoard';
  const refused = [
    ['pr', 'merge', '1', '--repo', repository],
    ['pr', 'close', '1', '--repo', repository],
    ['pr', 'comment', '1', '--repo', repository, '--body', 'text'],
    ['pr', 'edit', '1', '--repo', repository],
    ['pr', 'review', '1', '--repo', repository],
    ['pr', 'ready', '1', '--repo', repository],
    ['issue', 'comment', '1', '--repo', repository, '--body', 'text'],
    ['release', 'create', 'v1', '--repo', repository],
    ['repo', 'edit', repository],
    ['api', 'repos/' + repository + '/pulls/1/merge', '-X', 'PUT'],
    ['api', '-X', 'PATCH', 'repos/' + repository + '/pulls/1'],
    ['api', 'repos/' + repository + '/issues/1/comments'],
    ['pr', 'list', '--repo', repository, '--state', 'closed', '--limit', '100', '--json', IDENTIFYING_PR],
    ['pr', 'list', '--repo', 'someone/else', '--state', 'open', '--limit', '100', '--json', IDENTIFYING_PR],
    ['pr', 'list', '--repo', repository, '--state', 'closed', '--limit', '100', '--json', PR],
    ['pr', 'list', '--repo', 'someone/else', '--state', 'open', '--limit', '100', '--json', PR],
    ['api', 'repos/' + repository + '/commits/main', '--jq', '.sha'],
  ];
  for (const args of refused) assert.equal(isReadOnlyCommand(args), false, args.join(' '));
  const runs = [];
  const view = createReleaseView({ gh: async (args) => { runs.push(args); throw new Error('unavailable'); },
    live: async () => ({ health: 'unverified', sha: null }) });
  await view();
  assert.equal(runs.length, 13);
  assert.ok(runs.every(isReadOnlyCommand));
});

const HEAD = '1'.repeat(40);
const run = (workflowName, conclusion, minute, extra = {}) => ({ workflowName, conclusion,
  status: conclusion ? 'completed' : 'in_progress', headSha: HEAD,
  createdAt: '2026-12-27T10:' + String(minute).padStart(2, '0') + ':00Z', url: 'redacted', ...extra });

test('main CI is judged across every workflow on the current main commit', async () => {
  const old = { headSha: '2'.repeat(40) };
  const cases = [
    ['a later success never hides a failed workflow', 'fail', [run('B', 'success', 9), run('A', 'failure', 8)]],
    ['a failure outranks a running workflow', 'fail', [run('B', '', 9), run('A', 'failure', 8)]],
    ['a running workflow is pending', 'pending', [run('B', 'success', 9), run('A', '', 8)]],
    ['a cancelled workflow is not a pass', 'other', [run('B', 'success', 9), run('A', 'cancelled', 8)]],
    ['all workflows passed', 'pass', [run('B', 'success', 9), run('A', 'success', 8)]],
    ['a later run of the same workflow replaces its failure', 'pass', [run('A', 'success', 9), run('A', 'failure', 8)]],
    ['a later failure replaces a success in any listing order', 'fail', [run('A', 'success', 8), run('A', 'failure', 9)]],
    ['a failure on an older commit does not count', 'pass', [run('B', 'success', 9), run('A', 'failure', 8, old)]],
    ['a newer run for another commit does not count', 'pass', [run('A', 'failure', 9, old), run('A', 'success', 8)]],
    ['with no run for main, the newest run is old', 'old pass', [run('B', 'success', 9, old), run('A', 'failure', 8, old)]],
    ['a full page may hide a workflow', 'other', Array.from({ length: 30 }, (_, n) => run('A', 'success', n))],
    ['a full page with an older commit may still hide a failed main workflow', 'other', [
      ...Array.from({ length: 29 }, (_, n) => run('workflow-' + n, 'success', n + 1)),
      run('A', 'success', 0, old),
    ]],
    ['no runs', 'none', []],
    ['an unreadable run is not skipped', 'none', [run('B', 'success', 9), null]],
  ];
  for (const [label, expected, runs] of cases) {
    const result = await createReleaseView({ gh: fakeGh({ 'raddad.commit-main': { sha: HEAD },
      'raddad.run-list': runs, 'raddad.compare': { ahead_by: 1 } }), live: await fakeLive() })();
    assert.equal(result.rows.find((row) => row.key === 'raddad').ci, expected, label);
  }
  // Without a readable main commit, CI is unverified: a successful run of some older commit
  // must not read as a pass for current main, and an unreadable main SHA is never guessed.
  for (const main of [new Error('unavailable'), {}, { sha: 'not-a-sha' }, { sha: null }]) {
    for (const runs of [[run('B', 'success', 9)], [run('B', 'success', 9), run('A', 'failure', 8)],
      [run('A', 'failure', 9), run('B', 'success', 8)]]) {
      const unknown = await createReleaseView({ gh: fakeGh({ 'raddad.commit-main': main,
        'raddad.run-list': runs }), live: await fakeLive() })();
      const row = unknown.rows.find((entry) => entry.key === 'raddad');
      assert.equal(row.ci, 'unverified', 'main SHA unavailable: ' + JSON.stringify(main));
      assert.equal(row.mainSha, null);
    }
  }
});

test('the run listing is accepted only with its exact limit', () => {
  const list = (limit) => ['run', 'list', '--repo', 'rupret007/StoryBoard', '--branch', 'main',
    '--limit', limit, '--json', RUN];
  assert.equal(isReadOnlyCommand(list('30')), true);
  for (const limit of ['1', '20', '29', '31', '100', '030', ' 30', '']) {
    assert.equal(isReadOnlyCommand(list(limit)), false, 'limit ' + limit);
  }
});

test('gateway health needs a fresh, healthy sample of the confirmed release', async () => {
  const now = 1_800_000_000_000;
  const sha = 'a'.repeat(40);
  const identity = { repo: 'rupret007/Cursor-OpenClaw-Integration', environment: 'bobserver/andrea',
    commit: sha, bundle: 'b'.repeat(64), activation: 'c'.repeat(32) };
  const deployment = { ...identity, state: 'active', at: now - 3_600_000 };
  const sample = (extra) => ({ ...identity, healthy: true, at: now, ...extra });
  const snapshot = (health, extra) => ({ deployment, health, confirm: async () => true, ...extra });
  const project = PROJECTS.find((entry) => entry.live.kind === 'gateway');
  const none = { health: 'unverified', sha: null };
  const cases = [
    ['fresh', snapshot(sample()), { health: 'healthy', sha }],
    ['exactly 60 s old', snapshot(sample({ at: now - 60_000 })), { health: 'healthy', sha }],
    ['older than 60 s', snapshot(sample({ at: now - 60_001 })), { health: 'stale', sha }],
    ['in the future', snapshot(sample({ at: now + 1 })), { health: 'unverified', sha }],
    ['no time', snapshot(sample({ at: undefined })), { health: 'unverified', sha }],
    ['not healthy', snapshot(sample({ healthy: false })), { health: 'unverified', sha }],
    ['missing sample', snapshot(undefined), { health: 'unverified', sha }],
    ['sample of another release', snapshot(sample({ activation: 'd'.repeat(32) })), none],
    ['release changed', snapshot(sample(), { confirm: async () => false }), none],
    ['no confirmation', snapshot(sample(), { confirm: undefined }), none],
    ['not active', snapshot(sample(), { deployment: { ...deployment, state: 'failed' } }), none],
    ['no snapshot', undefined, none],
  ];
  for (const [label, value, expected] of cases) {
    const read = liveReader(fakeGh(), { now: () => now, readRelease: async (signal) => {
      assert.ok(signal instanceof AbortSignal, 'the host reader always gets a signal');
      return value;
    } });
    assert.deepEqual(await read(project), expected, label);
  }
});

test('BandDuder with a stuck queue needs attention even when its status is ok', async (t) => {
  const project = PROJECTS.find((entry) => entry.key === 'bandduder');
  const cases = [
    [200, { status: 'ok', queue: { stuck: true } }, 'needs attention'],
    [200, { status: 'ok', queue: { stuck: false } }, 'healthy'],
    [200, { status: 'ok' }, 'healthy'],
    [200, { status: 'down', queue: { stuck: false } }, 'http 200'],
    [503, { status: 'ok', queue: { stuck: true } }, 'http 503'],
  ];
  for (const [status, report, health] of cases) {
    t.mock.method(globalThis, 'fetch', async () =>
      new Response(JSON.stringify({ ...report, release: '59ed8ada' }), { status }));
    assert.deepEqual(await liveReader(fakeGh())(project), { health, sha: '59ed8ada' });
  }
});

test('every count from a capped list is shown as a lower bound', async () => {
  const pulls = (length) => Array.from({ length }, (_, n) => ({ isDraft: n >= 60,
    reviewDecision: n < 10 ? 'APPROVED' : n < 15 ? 'CHANGES_REQUESTED' : '' }));
  const lineOf = async (key, name, value) => lineFor((await createReleaseView({
    gh: fakeGh({ [key + '.pr-list']: value }), live: await fakeLive() })()).table, name);
  assert.match(await lineOf('raddad', 'Rad Dad', pulls(100)), /^Rad Dad\s+100\+\s+60\+\s+40\+\s+10\+\/5\+\/85\+\s/);
  assert.match(await lineOf('raddad', 'Rad Dad', pulls(99)), /^Rad Dad\s+99\s+60\s+39\s+10\/5\/84\s/);
  assert.match(await lineOf('consoleiq', 'ConsoleIQ', pulls(100)), /^ConsoleIQ\s+100\+\s+60\+\s+40\+\s+10\+\/5\+\/85\+\s/);
});
