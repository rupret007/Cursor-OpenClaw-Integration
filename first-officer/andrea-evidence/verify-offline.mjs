// Usage with Node 24: node verify-offline.mjs /absolute/path/to/openclaw.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir, mkdtemp, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const cli = process.argv[2];
if (!cli || !isAbsolute(cli)) throw new Error('Supply the trusted absolute OpenClaw CLI entry path');
const root = await mkdtemp(join(tmpdir(), 'andrea-evidence-check-'));
const output = join(root, 'plugin');
const home = join(root, 'home');
const state = join(root, 'state');
await mkdir(home, { mode: 0o700 });
await mkdir(state, { mode: 0o700 });
const config = join(state, 'openclaw.json');
const env = {
  HOME: home, TMPDIR: root, PATH: '/usr/bin:/bin', OPENCLAW_HOME: home,
  OPENCLAW_STATE_DIR: state, OPENCLAW_CONFIG_PATH: config, OPENCLAW_NO_RESPAWN: '1',
};
function run(...args) {
  return execFileSync(process.execPath, args, {
    env, cwd: root, encoding: 'utf8', timeout: 60_000, stdio: ['ignore', 'pipe', 'pipe'],
  });
}
run(fileURLToPath(new URL('./package-offline.mjs', import.meta.url)), output);
const id = 'andrea-evidence';
await writeFile(config, JSON.stringify({ plugins: {
  allow: [id], load: { paths: [output] }, entries: { [id]: { enabled: true, config: { enabled: true } } },
} }), { flag: 'wx', mode: 0o600 });
const validation = JSON.parse(run(cli, 'plugins', 'validate', '--root', output, '--json'));
assert.equal(validation.valid, true);
assert.equal(validation.pluginId, id);
const { plugin } = JSON.parse(run(cli, 'plugins', 'inspect', id, '--runtime', '--json'));
assert.equal(plugin.id, id);
assert.equal(plugin.status, 'loaded');
assert.deepEqual(plugin.toolNames, ['andrea_project_progress']);
assert.deepEqual(plugin.contracts.tools, plugin.toolNames);
console.log('Verified isolated OpenClaw plugin and one declared tool. No chat or provider test.');
