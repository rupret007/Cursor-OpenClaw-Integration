// Operator-only read check. Runs the release view against /usr/bin/gh and the live sites,
// then compares each open pull request count with an independent `gh pr list`.
// Read-only: no writes, no sends, no registration. With a directory argument it also saves
// the gh JSON as fixtures. A main-commit reading is saved as its SHA alone, and a restricted
// (ConsoleIQ) reading is saved only as aggregate pull request counts.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { PROJECTS, countPulls, createReleaseView, ghReader, liveReader } from '../../first-officer/release-view.mjs';

const exec = promisify(execFile);
const save = process.argv[2];

function fixtureProject(args) {
  const repository = args[1] === 'list' ? args[3] : 'rupret007/' + args[1].split('/')[2];
  return PROJECTS.find((project) => project.repo === repository);
}

function fixtureName(project, args) {
  const kind = args[0] === 'pr' ? 'pr-list' : args[0] === 'run' ? 'run-list'
    : args[0] === 'live' ? 'live'
    : args[1].endsWith('/commits/main') ? 'commit-main'
    : args[1].endsWith('/pages/builds/latest') ? 'pages-build' : 'compare';
  return project.key + '.' + kind + '.json';
}

// The value to save for one reading, or undefined when the reading must not be saved.
export function redact(project, args, value) {
  if (project?.restricted) {
    return args[0] === 'pr' && args[1] === 'list' ? countPulls(value) ?? undefined : undefined;
  }
  if (args[0] === 'live') return value;
  // The view reads the SHA alone from a main-commit reading. Its author address, message
  // and signature are personal or private data and are never saved, for any repository.
  if (args[0] === 'api' && args[1].endsWith('/commits/main')) return { sha: value?.sha };
  // A comparison also contains commit authors, messages and file patches.
  if (args[0] === 'api' && args[1].includes('/compare/')) {
    const ahead = value?.ahead_by;
    return Number.isSafeInteger(ahead) && ahead >= 0 ? { ahead_by: ahead } : undefined;
  }
  return value;
}

export async function checkOpenCount(project, open, run = exec) {
  let listed;
  try {
    const { stdout } = await run('/usr/bin/gh', ['pr', 'list', '--repo', project.repo, '--state', 'open',
      '--limit', '100', '--json', 'isDraft', '--jq', 'length'], { timeout: 15000, maxBuffer: 4 << 20 });
    listed = JSON.parse(stdout);
    if (!Number.isSafeInteger(listed) || listed < 0) throw new Error('Invalid gh pr list count');
  } catch (error) {
    // Command errors include argv and stderr. Parse errors can quote the response.
    if (project.restricted) throw new Error(project.name + ' open count unavailable');
    throw error;
  }
  const label = project.restricted ? project.name : project.repo;
  assert.equal(open, listed, label + ' open count must match gh pr list');
  return label + ': view ' + open + ' = gh pr list ' + listed;
}

async function main() {
  const raw = ghReader();
  const seen = [];
  function record(project, args, value) {
    if (!save || !project) return;
    const kept = redact(project, args, value);
    if (kept !== undefined) seen.push([fixtureName(project, args), kept]);
  }
  const gh = async (args, signal) => {
    const value = await raw(args, signal);
    record(fixtureProject(args), args, value);
    return value;
  };
  const readLive = liveReader(gh);
  const live = async (project, signal) => {
    const value = await readLive(project, signal);
    record(project, ['live', project.key], value);
    return value;
  };
  const view = createReleaseView({ gh, live });
  const result = await view(AbortSignal.timeout(60000));
  console.log(result.text);
  console.log('');
  for (const project of PROJECTS) {
    const row = result.rows.find((entry) => entry.key === project.key);
    console.log(await checkOpenCount(project, row.counts?.open));
  }
  if (save) {
    await mkdir(save, { recursive: true });
    for (const [name, kept] of seen) {
      await writeFile(join(save, name), JSON.stringify(kept, null, 1) + '\n');
    }
    console.log('fixtures saved to ' + save);
  }
}

// Importing this file (to test the saver and count check) never runs a live read.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
