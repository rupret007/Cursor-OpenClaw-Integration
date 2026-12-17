import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { chmod, mkdtemp, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { authorizeTool, readQuotaEvidence } from '../../first-officer/segment1/continuity.mjs';
import {
  auditProfile, authorizeMcpTool, callModelBehindQuota, loadPhase1Profile, phase1ProfilePath,
} from '../../first-officer/mcp_phase1.mjs';

const readOnly = ['convert_time', 'get_current_time', 'get_time_ago'];
const rejected = [
  'send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend',
  'git_commit', 'git_add', 'git_reset', 'git_checkout', 'git_merge', 'git_create_branch',
  'fetch', 'write', 'edit', 'read', 'exec', 'browser', 'create_or_update_file', 'push_files',
  'merge_pull_request', 'add_issue_comment', 'resources_read', 'prompts_get',
  'time__git_commit', 'time__send', 'filesystem__get_current_time', 'git__git_status',
  '', 'get_current_time/../../.ssh/id_ed25519', 'time__get_current_time__extra',
];

function approvedRequest() {
  return {
    model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
  };
}

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

test('the phase 1 profile allowlists only the reference time reads', () => {
  const profile = loadPhase1Profile();
  const audit = auditProfile(profile);
  assert.equal(audit.ok, true);
  assert.deepEqual(audit.errors, []);
  assert.deepEqual(profile.mcp.servers.time.toolFilter.include, readOnly);
  assert.equal(profile.plugins.entries['mcp-relay'].config.relayUrl, 'https://mcp.openclaw.ai');
  assert.equal(profile.plugins.entries['mcp-events'].config, undefined);
  assert.equal(profile.guards.quotaEvidence, 'before-model');
  assert.equal(profile.guards.paidFallback, false);
  for (const tool of readOnly) {
    assert.equal(authorizeMcpTool(tool, profile).ok, true);
    assert.equal(authorizeMcpTool('time__' + tool, profile).ok, true);
    assert.equal(authorizeMcpTool('TIME__' + tool.toUpperCase(), profile).ok, true);
  }
  for (const tool of rejected) {
    assert.equal(authorizeMcpTool(tool, profile).ok, false, tool);
  }
  for (const tool of ['send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend']) {
    assert.equal(authorizeTool(tool).ok, false);
    assert.equal(authorizeMcpTool(tool, profile).ok, false);
  }
});

test('a tampered include cannot admit a write or a send', () => {
  const profile = structuredClone(loadPhase1Profile());
  profile.mcp.servers.time.toolFilter.include.push('git_commit', 'send', 'fetch');
  profile.tools.deny = [];
  profile.mcp.servers.time.toolFilter.exclude = [];
  for (const tool of ['git_commit', 'send', 'fetch', 'time__git_merge', 'write']) {
    assert.equal(authorizeMcpTool(tool, profile).ok, false, tool);
  }
  assert.equal(authorizeMcpTool('get_current_time', profile).ok, true);
  profile.tools.deny = ['*'];
  assert.equal(auditProfile(profile).ok, false);
  assert.equal(authorizeMcpTool('get_current_time', profile).ok, false);
});

test('quota evidence is checked before any model call', async () => {
  const now = Date.now();
  const request = approvedRequest();
  for (const [quota, pattern] of [
    [undefined, /missing/],
    [quotaReading(now, { paidFallback: true, fallbacks: ['openai/paid'] }), /Paid or fallback/],
    [quotaReading(now, { remaining: 0, exhausted: true }), /exhausted/],
    [quotaReading(now - 11 * 60 * 1000), /expired/],
    [quotaReading(now, { source: 'guess' }), /approved subscription/],
    [{ ...quotaReading(now), note: 'extra' }, /unreadable/],
  ]) {
    let called = 0;
    await assert.rejects(
      callModelBehindQuota(() => { called += 1; return 'answer'; }, request, quota, now),
      (error) => error.code === 'route-rejected' && pattern.test(error.message),
    );
    assert.equal(called, 0);
  }
  let called = 0;
  await assert.rejects(
    callModelBehindQuota(() => { called += 1; return 'answer'; }, { ...request, fallbacks: ['minimax'] }, quotaReading(now), now),
    (error) => error.code === 'route-rejected' && /Paid or fallback/.test(error.message),
  );
  assert.equal(called, 0);
  const answer = await callModelBehindQuota(() => { called += 1; return 'local answer'; }, request, quotaReading(now), now);
  assert.equal(answer, 'local answer');
  assert.equal(called, 1);
  await assert.rejects(
    callModelBehindQuota(() => {
      called += 1;
      const error = new Error('try another model');
      error.suggestedModel = 'minimax/paid';
      throw error;
    }, request, quotaReading(now), now),
    (error) => error.code === 'route-rejected' && /retry/.test(error.message),
  );
  assert.equal(called, 2);
});

test('a quota file outside the temp directory is not required for the gate', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'fo-mcp-quota-'));
  t.after(() => rm(dir, { recursive: true, force: true }));
  await chmod(dir, 0o700);
  const file = join(dir, 'quota-evidence.json');
  const now = Date.now();
  let called = 0;
  const missing = readQuotaEvidence(file, now);
  await assert.rejects(
    callModelBehindQuota(() => { called += 1; }, approvedRequest(), missing.ok ? missing.evidence : undefined, now),
    /missing/,
  );
  assert.equal(called, 0);
  await writeFile(file, JSON.stringify(quotaReading(now)), { mode: 0o600 });
  const allowed = readQuotaEvidence(file, now);
  assert.equal(allowed.ok, true);
  const answer = await callModelBehindQuota(
    () => { called += 1; return 'from evidence'; }, approvedRequest(), allowed.evidence, now,
  );
  assert.equal(answer, 'from evidence');
  assert.equal(called, 1);
  const names = await readdir(dir);
  assert.deepEqual(names, ['quota-evidence.json']);
});

test('phase 1 docs name the preflight and the rollback', async () => {
  const roadmap = await readFile(new URL('../../docs/ANDREA_PARITY_ROADMAP.md', import.meta.url), 'utf8');
  const matrix = await readFile(new URL('../../docs/ANDREA_STANDBY_CAPABILITY_MATRIX.md', import.meta.url), 'utf8');
  const card = await readFile(new URL('../../docs/ANDREA_OPERATOR_CARD.md', import.meta.url), 'utf8');
  for (const text of [roadmap, matrix, card]) {
    assert.match(text, /python3 -B first-officer\/mcp_phase1\.py check/);
    assert.match(text, /mcp-phase1\.test\.mjs/);
    assert.match(text, /git revert/);
  }
  assert.match(roadmap, /mcp-server-time/);
  assert.match(roadmap, /get_current_time/);
  assert.match(roadmap, /do not restart bobserver/i);
  assert.match(matrix, /mcp-time/);
  assert.equal(phase1ProfilePath().endsWith('phase1-readonly.profile.json'), true);
});

test('the preflight writes nothing under a home directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-mcp-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-mcp-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const ssh = join(home, '.ssh');
  const openclaw = join(home, '.openclaw');
  const state = join(home, '.local', 'state', 'openclaw-firstofficer');
  await mkdirAll(ssh);
  await mkdirAll(openclaw);
  await mkdirAll(state);
  await writeFile(join(ssh, 'id_ed25519'), 'sentinel');
  await writeFile(join(openclaw, 'openclaw.json'), '{}\n');
  const script = new URL('../../first-officer/mcp_phase1.py', import.meta.url);
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  const check = spawnSync('python3', ['-B', script.pathname, 'check'], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  assert.equal(await readFile(join(ssh, 'id_ed25519'), 'utf8'), 'sentinel');
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
  assert.deepEqual(await readdir(openclaw), ['openclaw.json']);
  assert.deepEqual(await readdir(state), []);
  const refused = spawnSync('python3', ['-B', script.pathname, 'overlay', '--root', ssh, '--output', 'phase1-mcp-overlay.json'], { env, encoding: 'utf8' });
  assert.equal(refused.status, 2);
  assert.equal(await readFile(join(ssh, 'id_ed25519'), 'utf8'), 'sentinel');
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
  const overlay = spawnSync('python3', ['-B', script.pathname, 'overlay', '--root', root, '--output', 'phase1-mcp-overlay.json'], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  const written = JSON.parse(await readFile(join(root, 'phase1-mcp-overlay.json'), 'utf8'));
  assert.deepEqual(Object.keys(written).sort(), ['mcp', 'plugins', 'tools']);
  assert.deepEqual(written.mcp.servers.time.toolFilter.include, readOnly);
  assert.equal(written.guards, undefined);
  const link = join(root, 'linked-home');
  await symlink(home, link);
  const linked = spawnSync('python3', ['-B', script.pathname, 'overlay', '--root', link], { env, encoding: 'utf8' });
  assert.equal(linked.status, 2);
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
});

test('a checkout inside the home directory can still read the repo profile', async (t) => {
  const script = fileURLToPath(new URL('../../first-officer/mcp_phase1.py', import.meta.url));
  const repo = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
  const home = dirname(repo);
  const root = await mkdtemp(join(tmpdir(), 'fo-mcp-home-checkout-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  const profile = join(repo, 'first-officer', 'mcp', 'phase1-readonly.profile.json');
  const check = spawnSync('python3', ['-B', script, 'check', '--profile', profile], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  const outside = join(home, 'fo-mcp-outside-profile.json');
  for (const path of [outside, join(home, '.ssh', 'phase1-readonly.profile.json'), join(repo, '..', '.ssh', 'id_ed25519')]) {
    const refused = spawnSync('python3', ['-B', script, 'check', '--profile', path], { env, encoding: 'utf8' });
    assert.equal(refused.status, 2, path);
    assert.match(refused.stderr, /home directory/);
  }
  assert.equal(existsSync(outside), false);
  const writeRoot = join(home, 'fo-mcp-write-target');
  const refusedWrite = spawnSync('python3', ['-B', script, 'overlay', '--root', writeRoot], { env, encoding: 'utf8' });
  assert.equal(refusedWrite.status, 2);
  assert.equal(existsSync(writeRoot), false);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  assert.equal(existsSync(join(repo, 'phase1-mcp-overlay.json')), false);
});

async function mkdirAll(path) {
  const { mkdir } = await import('node:fs/promises');
  await mkdir(path, { recursive: true });
}
