import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync } from 'node:fs';
import { chmod, link, mkdtemp, mkdir, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { authorizeTool as standbyAuthorize } from '../../first-officer/segment1/continuity.mjs';
import {
  actBehindQuota, auditProfile, authorizeRuntime, authorizeStage, authorizeTool, ensureIsolatedPolicy,
  inspectPolicy, loadPhase3Profile, overlapsHost, phase3ProfilePath, policyPathAllowed, policyStatePath,
} from '../../first-officer/policy_phase3.mjs';

const rejected = [
  'send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend',
  'write', 'edit', 'exec', 'read', 'browser', 'sessions_send', 'cron', 'subagents', 'sessions_spawn',
];
const text = 'I will be there at 6.';
const recipient = 'bb:iMessage;-;self';
const declaredPolicy = '~/.local/state/openclaw-firstofficer/phase3-policy.jsonc';

function actor(owner = 'owner-a', account = 'acct', agent = 'andrea') {
  return { account, agent, owner, scope: 'private-telegram' };
}

function approval(now, extra = {}) {
  return {
    account: 'acct', approvedAt: now, cardId: 10, expires: now + 900_000, messageId: 11,
    owner: 'owner-a', recipient, text, ...extra,
  };
}

function send(now, extra = {}) {
  return {
    stage: 'send', actor: actor(), text, recipient, approval: approval(now), now: now + 1_000, ...extra,
  };
}

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

function modelRequest(kind) {
  return {
    kind, tool: kind === 'cron' ? 'cron' : 'subagents', delivery: 'none',
    model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
  };
}

test('the phase 3 profile keeps draft, approve, and send apart', () => {
  const profile = loadPhase3Profile();
  const audit = auditProfile(profile);
  assert.equal(audit.ok, true);
  assert.deepEqual(audit.errors, []);
  assert.equal(profile.bridge.id, 'Andrea_NanoBot');
  assert.deepEqual(profile.bridge.stages, ['draft', 'approve', 'send']);
  assert.equal(profile.bridge.autoSend, false);
  assert.equal(profile.bridge.modelOnDraft, false);
  assert.equal(profile.bridge.spend, false);
  assert.equal(profile.plugins.entries.policy.config.workspaceRepairs, false);
  assert.equal(profile.plugins.entries.policy.config.path, declaredPolicy);
  assert.equal(profile.cron.delivery, 'none');
  assert.deepEqual(profile.cron.jobs, []);
  assert.deepEqual(profile.cron.fallbacks, []);
  assert.equal(profile.agents.defaults.subagents.maxConcurrent, 1);
  assert.equal(profile.tools.deny.includes('cron'), false);
  assert.equal(profile.tools.deny.includes('subagents'), false);
  assert.equal(profile.tools.deny.includes('send'), true);
  assert.equal(profile.tools.subagents.tools.deny.includes('send'), true);
  assert.equal(JSON.stringify(profile).includes('.openclaw'), false);
  assert.equal(JSON.stringify(profile).includes('.ssh'), false);
  const now = 1_700_000_000_000;
  assert.deepEqual(authorizeStage({ stage: 'draft', actor: actor(), text, recipient }, profile), {
    ok: true, stage: 'draft', sent: false,
  });
  const approved = authorizeStage({ stage: 'approve', actor: actor(), text, recipient }, profile);
  assert.equal(approved.ok, true);
  assert.equal(approved.sent, false);
  assert.deepEqual(authorizeStage(send(now), profile), { ok: true, stage: 'send', sent: false, dispatched: false });
  assert.equal(authorizeStage({ ...send(now), text: 'Changed.' }, profile).ok, false);
  assert.equal(authorizeStage({ stage: 'draft', actor: actor(), text, recipient, approval: approval(now) }, profile).ok, false);
  assert.equal(authorizeStage({ ...send(now), now: now + 60_000 }, profile).ok, false);
  assert.equal(authorizeStage({ ...send(now), autoSend: true }, profile).ok, false);
  assert.equal(authorizeStage({ ...send(now), spend: true }, profile).ok, false);
  assert.equal(authorizeStage({ ...send(now), actor: actor('owner-b') }, profile).ok, false);
  assert.equal(authorizeRuntime({ kind: 'subagent' }, profile).quota, 'required');
  assert.equal(authorizeRuntime({ kind: 'cron', tool: 'cron' }, profile).ok, true);
  assert.equal(authorizeRuntime({ kind: 'cron', tool: 'send' }, profile).ok, false);
  assert.equal(authorizeRuntime({ kind: 'cron', fallbacks: ['openai/paid'] }, profile).ok, false);
  assert.equal(authorizeRuntime({ kind: 'subagent', delivery: 'announce' }, profile).ok, false);
  for (const tool of rejected) {
    assert.equal(authorizeTool(tool, profile).ok, false, tool);
  }
  for (const tool of ['send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend']) {
    assert.equal(standbyAuthorize(tool).ok, false);
    assert.equal(authorizeTool(tool, profile).ok, false);
  }
  const tampered = structuredClone(profile);
  tampered.tools.deny = [];
  tampered.policy.tools.denyTools = [];
  assert.equal(authorizeTool('send', tampered).ok, false);
  assert.equal(authorizeRuntime({ kind: 'cron' }, tampered).ok, false);
  assert.equal(authorizeStage(send(now), tampered).ok, false);
});

test('quota evidence is checked before a sub-agent or automation model call', async () => {
  const now = Date.now();
  const request = modelRequest('cron');
  for (const [quota, pattern] of [
    [undefined, /missing/],
    [quotaReading(now, { paidFallback: true, fallbacks: ['openai/paid'] }), /Paid or fallback/],
    [quotaReading(now, { remaining: 0, exhausted: true }), /exhausted/],
    [quotaReading(now - 11 * 60 * 1000), /expired/],
  ]) {
    let called = 0;
    await assert.rejects(
      actBehindQuota(() => { called += 1; return 'ran'; }, request, quota, now),
      (error) => error.code === 'route-rejected' && pattern.test(error.message),
    );
    assert.equal(called, 0);
  }
  let called = 0;
  const drafted = await actBehindQuota(
    () => { called += 1; },
    { stage: 'draft', actor: actor(), text, recipient },
    quotaReading(now), now,
  );
  assert.equal(drafted.sent, false);
  const sent = await actBehindQuota(
    () => { called += 1; },
    send(now),
    quotaReading(now), now,
  );
  assert.equal(sent.dispatched, false);
  await assert.rejects(
    actBehindQuota(() => { called += 1; }, { ...request, tool: 'send' }, quotaReading(now), now),
    /policy guard|denied|send/,
  );
  await assert.rejects(
    actBehindQuota(() => { called += 1; }, { ...request, fallbacks: ['openai/paid'] }, quotaReading(now), now),
    /spend|paid|fallback/i,
  );
  assert.equal(called, 0);
  const answer = await actBehindQuota(() => { called += 1; return 'ran'; }, modelRequest('subagent'), quotaReading(now), now);
  assert.equal(answer, 'ran');
  assert.equal(called, 1);
});

test('phase 3 docs name the preflight and the rollback', async () => {
  const roadmap = await readFile(new URL('../../docs/ANDREA_PARITY_ROADMAP.md', import.meta.url), 'utf8');
  const matrix = await readFile(new URL('../../docs/ANDREA_STANDBY_CAPABILITY_MATRIX.md', import.meta.url), 'utf8');
  const card = await readFile(new URL('../../docs/ANDREA_OPERATOR_CARD.md', import.meta.url), 'utf8');
  for (const text of [roadmap, matrix, card]) {
    assert.match(text, /python3 -B first-officer\/policy_phase3\.py check/);
    assert.match(text, /policy-phase3\.test\.mjs/);
    assert.match(text, /git revert/);
  }
  assert.match(roadmap, /Andrea_NanoBot/);
  assert.match(roadmap, /do not restart bobserver/i);
  assert.match(matrix, /policy-action/);
  assert.equal(phase3ProfilePath().endsWith('phase3-policy.profile.json'), true);
});

test('the preflight writes nothing under a home directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-policy-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-policy-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const ssh = join(home, '.ssh');
  const openclaw = join(home, '.openclaw');
  const state = join(home, '.local', 'state', 'openclaw-firstofficer');
  await mkdir(ssh, { recursive: true });
  await mkdir(openclaw, { recursive: true });
  await mkdir(state, { recursive: true });
  await writeFile(join(ssh, 'id_ed25519'), 'sentinel');
  await writeFile(join(openclaw, 'openclaw.json'), '{}\n');
  const script = fileURLToPath(new URL('../../first-officer/policy_phase3.py', import.meta.url));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_POLICY_STATE;
  delete env.FO_POLICY_TEST_ROOT;
  const check = spawnSync('python3', ['-B', script, 'check'], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  assert.equal(await readFile(join(ssh, 'id_ed25519'), 'utf8'), 'sentinel');
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
  assert.deepEqual(await readdir(state), []);
  const refused = spawnSync('python3', ['-B', script, 'overlay', '--root', ssh], { env, encoding: 'utf8' });
  assert.equal(refused.status, 2);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  const written = JSON.parse(await readFile(join(root, 'phase3-policy-overlay.json'), 'utf8'));
  assert.deepEqual(Object.keys(written).sort(), ['agents', 'cron', 'plugins', 'tools']);
  assert.equal(written.cron.sessionRetention, false);
  assert.equal(written.bridge, undefined);
  const link = join(root, 'linked-home');
  await symlink(home, link);
  const linked = spawnSync('python3', ['-B', script, 'overlay', '--root', link], { env, encoding: 'utf8' });
  assert.equal(linked.status, 2);
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
});

test('NODE_TEST_CONTEXT policy paths stay in an isolated temp directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-policy-ctx-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-policy-ctx-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const hostFile = join(home, '.openclaw', 'openclaw.json');
  await mkdir(dirname(hostFile), { recursive: true });
  await writeFile(hostFile, 'sentinel');
  const env = {
    ...process.env,
    HOME: home,
    NODE_TEST_CONTEXT: 'child-v8',
    FO_POLICY_TEST_ROOT: root,
    FO_POLICY_STATE: hostFile,
  };
  const state = policyStatePath(env);
  assert.equal(state, join(root, 'fo-phase3-policy-isolated'));
  assert.equal(existsSync(state), false);
  assert.equal(policyPathAllowed(declaredPolicy, env), false);
  assert.equal(policyPathAllowed(hostFile, env), false);
  assert.equal(policyPathAllowed(state, env), true);
  assert.equal(overlapsHost(hostFile), true);
  const created = ensureIsolatedPolicy(env);
  assert.equal(created, state);
  assert.equal((lstatSync(created).mode & 0o777), 0o700);
  await chmod(created, 0o755);
  assert.throws(() => inspectPolicy(created, env), /too open/);
  await chmod(created, 0o700);
  const file = join(created, 'policy.jsonc');
  await writeFile(file, '{}\n', { mode: 0o644 });
  await chmod(file, 0o644);
  assert.throws(() => inspectPolicy(file, env), /too open/);
  await chmod(file, 0o600);
  assert.equal(inspectPolicy(file, env), file);
  const hard = file + '.link';
  await link(file, hard);
  assert.throws(() => inspectPolicy(file, env), /too open/);
  await rm(hard);
  await rm(created, { recursive: true, force: true });
  const decoy = join(root, 'decoy');
  await mkdir(decoy);
  await writeFile(join(decoy, 'openclaw.json'), 'sentinel');
  await symlink(decoy, state);
  assert.throws(() => inspectPolicy(state, env), /symlink/);
  assert.throws(() => ensureIsolatedPolicy(env), /symlink/);
  assert.equal(await readFile(join(decoy, 'openclaw.json'), 'utf8'), 'sentinel');
  assert.equal(await readFile(hostFile, 'utf8'), 'sentinel');
});

test('a checkout inside the home directory can still read the repo profile', async (t) => {
  const script = fileURLToPath(new URL('../../first-officer/policy_phase3.py', import.meta.url));
  const repo = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
  const home = dirname(repo);
  const root = await mkdtemp(join(tmpdir(), 'fo-policy-home-checkout-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_POLICY_STATE;
  delete env.FO_POLICY_TEST_ROOT;
  const profile = join(repo, 'first-officer', 'policy', 'phase3-policy.profile.json');
  const check = spawnSync('python3', ['-B', script, 'check', '--profile', profile], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  const outside = join(home, 'fo-policy-outside-profile.json');
  for (const path of [outside, join(home, '.ssh', 'phase3-policy.profile.json'), join(repo, '..', '.ssh', 'id_ed25519')]) {
    const refused = spawnSync('python3', ['-B', script, 'check', '--profile', path], { env, encoding: 'utf8' });
    assert.equal(refused.status, 2, path);
    assert.match(refused.stderr, /home directory/);
  }
  assert.equal(existsSync(outside), false);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  assert.equal(existsSync(join(repo, 'phase3-policy-overlay.json')), false);
});
