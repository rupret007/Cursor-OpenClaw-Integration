// Operator-only read check. Runs the release view against /usr/bin/gh and the live sites,
// then compares each open pull request count with an independent `gh pr list`.
// Read-only: no writes, no sends, no registration. With a directory argument it also saves
// the gh JSON as fixtures. A main-commit reading is saved as its SHA alone, and a restricted
// (ConsoleIQ) reading is saved as draft and review state alone; every other restricted
// reading is not saved at all.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import { PROJECTS, createReleaseView, ghReader, liveReader } from '../../first-officer/release-view.mjs';

const exec = promisify(execFile);
const save = process.argv[2];

function fixtureName(args) {
  const repository = args[1] === 'list' ? args[3] : 'rupret007/' + args[1].split('/')[2];
  const key = PROJECTS.find((project) => project.repo === repository)?.key;
  const kind = args[0] === 'pr' ? 'pr-list' : args[0] === 'run' ? 'run-list'
    : args[1].endsWith('/commits/main') ? 'commit-main'
    : args[1].endsWith('/pages/builds/latest') ? 'pages-build' : 'compare';
  return key ? key + '.' + kind + '.json' : undefined;
}

// The value to save for one reading, or undefined when the reading must not be saved.
export function redact(project, args, value) {
  if (project?.restricted) {
    // Restricted: counts only. A pull request listing keeps draft and review state and loses
    // its number, title, branch and link; nothing else about the repository is ever saved.
    return args[0] === 'pr' && Array.isArray(value)
      ? value.map((pr) => ({ isDraft: pr.isDraft, reviewDecision: pr.reviewDecision }))
      : undefined;
  }
  if (args[0] === 'live') return value;
  // The view reads the SHA alone from a main-commit reading. Its author address, message
  // and signature are personal or private data and are never saved, for any repository.
  if (args[0] === 'api' && args[1].endsWith('/commits/main')) return { sha: value?.sha };
  return value;
}

async function main() {
  const raw = ghReader();
  const seen = [];
  const gh = async (args, signal) => {
    const value = await raw(args, signal);
    seen.push([args, value]);
    return value;
  };
  const readLive = liveReader(gh);
  const live = async (project, signal) => {
    const value = await readLive(project, signal);
    seen.push([['live', project.key], value]);
    return value;
  };
  const view = createReleaseView({ gh, live });
  const result = await view(AbortSignal.timeout(60000));
  console.log(result.text);
  console.log('');
  for (const project of PROJECTS) {
    const { stdout } = await exec('/usr/bin/gh', ['pr', 'list', '--repo', project.repo, '--state', 'open',
      '--limit', '100', '--json', 'number'], { timeout: 15000, maxBuffer: 4 << 20 });
    const listed = JSON.parse(stdout).length;
    const row = result.rows.find((entry) => entry.key === project.key);
    assert.equal(row.counts?.open, listed, project.repo + ' open count must match gh pr list');
    console.log(project.repo + ': view ' + row.counts?.open + ' = gh pr list ' + listed);
  }
  if (save) {
    await mkdir(save, { recursive: true });
    for (const [args, value] of seen) {
      const project = args[0] === 'live' ? PROJECTS.find((entry) => entry.key === args[1])
        : PROJECTS.find((entry) => entry.repo === (args[1] === 'list' ? args[3] : 'rupret007/' + args[1].split('/')[2]));
      const name = args[0] === 'live' ? args[1] + '.live.json' : fixtureName(args);
      const kept = name ? redact(project, args, value) : undefined;
      if (name && kept !== undefined) await writeFile(join(save, name), JSON.stringify(kept, null, 1) + '\n');
    }
    console.log('fixtures saved to ' + save);
  }
}

// Importing this file (to test the saver) never runs a live read.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
}
