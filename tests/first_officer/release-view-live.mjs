// Operator-only read check. Runs the release view against /usr/bin/gh and the live sites,
// then compares each open pull request count with an independent `gh pr list`.
// Read-only: no writes, no sends, no registration. With a directory argument it also saves
// the raw gh JSON as fixtures; restricted (ConsoleIQ) rows are redacted before they are saved
// and a main-commit reading is saved as its SHA alone.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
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

function redact(project, args, value) {
  // The view reads the SHA alone from a main-commit reading. Its author address, message
  // and signature are personal or private data and are never saved, for any repository.
  if (args[0] === 'api' && args[1].endsWith('/commits/main')) return { sha: value?.sha };
  if (!project?.restricted) return value;
  if (args[0] === 'api') return { sha: value?.sha }; // a private commit message is never saved
  return value.map((pr) => ({ number: pr.number, title: 'redacted', isDraft: pr.isDraft,
    reviewDecision: pr.reviewDecision, headRefName: 'redacted', url: '' }));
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
  const view = createReleaseView({ gh, live, route: 'minimax/MiniMax-M4' });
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
      if (name) await writeFile(join(save, name), JSON.stringify(redact(project, args, value), null, 1) + '\n');
    }
    console.log('fixtures saved to ' + save);
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
