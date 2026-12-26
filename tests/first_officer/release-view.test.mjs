import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { PROJECTS, createReleaseView, isReadOnlyCommand } from '../../first-officer/release-view.mjs';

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
  'Andrea NanoBot          1      0      1          0/0/1  fail       —          unverified',
].join('\n');

test('saved gh JSON renders a stable short table with counts only for ConsoleIQ on the MiniMax route', async () => {
  const view = createReleaseView({ gh: fakeGh(), live: await fakeLive(), route: 'minimax/MiniMax-M4' });
  const first = await view();
  assert.equal(first.table, TABLE);
  assert.deepEqual(first.notes, [
    'Live matches main: BandDuder, Rad Dad, Andrea Integration.',
    'Live is unverified: ConsoleIQ, Stalemate, Andrea NanoBot.',
    'At least 100 open pull requests: Stalemate.',
  ]);
  assert.deepEqual(await view(), first, 'the same saved readings render identically');
  for (const project of PROJECTS) {
    const saved = await load(project.key + '.pr-list.json');
    assert.equal(first.rows.find((row) => row.key === project.key).counts.open, saved.length);
  }
  // No pull request text, branch name or link from any saved list reaches the reply.
  for (const project of PROJECTS) {
    for (const pr of await load(project.key + '.pr-list.json')) {
      for (const value of [pr.title, pr.headRefName, pr.url]) {
        if (value && value !== 'redacted') assert.ok(!first.text.includes(value), value + ' must not be shown');
      }
    }
  }
  assert.doesNotMatch(first.text, /rupret007\/(StoryBoard|consoleIQ|RadDadSite|StalemateSite)/);

  const owner = await createReleaseView({ gh: fakeGh(), live: await fakeLive(), route: 'openai/gpt-6-astra' })();
  assert.match(lineFor(owner.table, 'ConsoleIQ'), /^ConsoleIQ\s+13\s+2\s+11\s+0\/0\/13 {2}\S/);
  assert.doesNotMatch(lineFor(owner.table, 'ConsoleIQ'), /withheld/);
  const unknown = await createReleaseView({ gh: fakeGh(), live: await fakeLive() })();
  assert.equal(lineFor(unknown.table, 'ConsoleIQ'), lineFor(TABLE, 'ConsoleIQ'), 'an unknown route is treated as MiniMax');
});

test('says plainly when live is behind main and never turns a difference into current', async () => {
  // The saved Rad Dad readings match; move main ahead of the saved live SHA.
  const main = '1'.repeat(40);
  const live = (await load('raddad.live.json')).sha;
  assert.equal((await load('raddad.commit-main.json')).sha, live, 'the saved Rad Dad readings match');
  const behind = await createReleaseView({ gh: fakeGh({
    'raddad.commit-main': { sha: main },
    'raddad.compare': { ahead_by: 2, behind_by: 0, status: 'ahead' },
  }), live: await fakeLive({ raddad: { health: 'healthy', sha: live } }), route: 'minimax' })();
  assert.match(behind.notes[0], /^Live is behind main: Rad Dad by 2 commits\.$/);
  assert.match(lineFor(behind.table, 'Rad Dad'), /^Rad Dad\s+3\s+0\s+3\s+0\/0\/3\s+old pass\s+[a-f0-9]{8}\s+healthy$/);

  const unknown = await createReleaseView({ gh: fakeGh({
    'raddad.commit-main': { sha: main },
    'raddad.compare': new Error('comparison unavailable'),
  }), live: await fakeLive({ raddad: { health: 'healthy', sha: live } }), route: 'minimax' })();
  assert.match(unknown.notes[0], /^Live differs from main: Rad Dad\.$/);
});

test('an unavailable source is reported, never guessed', async () => {
  const view = createReleaseView({ gh: fakeGh({ 'consoleiq.pr-list': new Error('unavailable') }),
    live: await fakeLive({ bandduder: new Error('unreachable') }), route: 'minimax' });
  const result = await view();
  const row = (key) => result.rows.find((entry) => entry.key === key);
  assert.equal(row('consoleiq').counts, null);
  assert.equal(row('bandduder').health, 'unverified');
  assert.match(result.notes.join('\n'), /Pull requests unavailable: ConsoleIQ\./);
  assert.match(result.notes.join('\n'), /Live is unverified: BandDuder, ConsoleIQ, Stalemate, Andrea NanoBot\./);
});

test('the saved readings carry no personal data', async () => {
  const address = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
  for (const name of await readdir(fixtures)) {
    const text = await readFile(join(fixtures, name), 'utf8');
    assert.doesNotMatch(text, address, name + ' must hold no email address');
    if (name.endsWith('.commit-main.json')) {
      assert.deepEqual(Object.keys(JSON.parse(text)), ['sha'], name + ' holds the main SHA alone');
    }
  }
});

test('the tool contains no write gh subcommand and refuses one at run time', async () => {
  const write = /\b(?:pr|issue|release|repo|run)\s+(?:merge|close|comment|edit|create|delete|reopen|review|ready)\b|--method\b|-X\b/;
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
    ['pr', 'list', '--repo', repository, '--state', 'closed', '--limit', '100', '--json', 'number,title,isDraft,reviewDecision,headRefName,url'],
    ['pr', 'list', '--repo', 'someone/else', '--state', 'open', '--limit', '100', '--json', 'number,title,isDraft,reviewDecision,headRefName,url'],
    ['api', 'repos/' + repository + '/commits/main', '--jq', '.sha'],
  ];
  for (const args of refused) assert.equal(isReadOnlyCommand(args), false, args.join(' '));
  const runs = [];
  const view = createReleaseView({ gh: async (args) => { runs.push(args); throw new Error('unavailable'); },
    live: async () => ({ health: 'unverified', sha: null }), route: 'minimax' });
  await view();
  assert.equal(runs.length, 18);
  assert.ok(runs.every(isReadOnlyCommand));
});
