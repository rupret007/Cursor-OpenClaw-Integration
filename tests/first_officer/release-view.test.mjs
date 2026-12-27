import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { inspect } from 'node:util';
import { PROJECTS, createReleaseView, isReadOnlyCommand } from '../../first-officer/release-view.mjs';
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

const lineFor = (table, name) => table.split('\n').find((line) => line.startsWith(name));

const TABLE = [
  'Project              Open  Ready  Draft  Appr/Chg/Wait  Main CI    Live       Health',
  '------------------  -----  -----  -----  -------------  ---------  ---------  -----------',
  'BandDuder              23      3     20         0/0/23  pass       59ed8ada   healthy',
  'ConsoleIQ              13      2     11         0/0/13  withheld   withheld   withheld',
  'Rad Dad                 3      0      3          0/0/3  pass       c0ab7cda   healthy',
  'Stalemate            100+     62     38        0/0/100  pass       —          healthy',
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
    assert.doesNotMatch(inspect(error), /rupret007|consoleIQ/);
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
      assert.doesNotMatch(inspect(error), /rupret007|consoleIQ|private/);
      return true;
    });
  }
});

test('no live query reaches the NanoBot repository', async () => {
  assert.ok(!PROJECTS.some((project) => /nanobot/i.test(project.repo)), 'NanoBot is not an active project');
  const repository = 'rupret007/Andrea_NanoBot';
  for (const name of [repository, 'rupret007/andrea_nanobot']) {
    for (const args of [
      ['pr', 'list', '--repo', name, '--state', 'open', '--limit', '100', '--json', PR],
      ['pr', 'list', '--repo', name, '--state', 'open', '--limit', '100', '--json', IDENTIFYING_PR],
      ['run', 'list', '--repo', name, '--branch', 'main', '--limit', '1', '--json', RUN],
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
