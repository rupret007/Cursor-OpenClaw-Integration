import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync } from 'node:fs';
import { chmod, link, mkdtemp, mkdir, readFile, readdir, rm, symlink, truncate, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { authorizeTool as standbyAuthorize } from '../../first-officer/segment1/continuity.mjs';
import {
  auditProfile, authorizeChange, authorizeClip, authorizeTool, authorizeVoice, clipPathAllowed,
  ensureIsolatedClips, inspectClip, loadPhase5Profile, overlapsHost, phase5ProfilePath, policyGuard,
  speakBehindQuota, statePath,
} from '../../first-officer/voice_phase5.mjs';

const rejected = [
  'send', 'call', 'dial', 'phone', 'message', 'paid-fallback', 'elevenlabs', 'xai', 'microsoft',
  'mlx', 'webrtc', 'realtime', 'spend', 'write', 'exec',
];
const declaredState = '~/.local/state/openclaw-firstofficer/phase5-voice';

function actor() {
  return { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' };
}

function approval(now, voice = 'Samantha') {
  return {
    account: 'acct', approvedAt: now, cardId: 10, expires: now + 900_000, messageId: 11,
    owner: 'owner-a', voice,
  };
}

function change(now, extra = {}) {
  return { action: 'set', voice: 'Samantha', actor: actor(), approval: approval(now), now: now + 1_000, ...extra };
}

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

test('the phase 5 profile keeps voice behind policy and quota', () => {
  const profile = loadPhase5Profile();
  const audit = auditProfile(profile);
  assert.equal(audit.ok, true);
  assert.deepEqual(audit.errors, []);
  assert.deepEqual(Object.keys(profile.plugins.entries), ['talk-voice']);
  assert.equal(profile.plugins.entries['talk-voice'].enabled, true);
  assert.deepEqual(profile.plugins.entries['talk-voice'].config, {});
  assert.equal(profile.plugins.entries['talk-voice'].hooks.allowConversationAccess, false);
  assert.equal(profile.plugins.entries['talk-voice'].hooks.allowPromptInjection, false);
  assert.equal(profile.plugins.entries['talk-voice'].hooks.allowModelRequest, undefined);
  assert.equal(profile.talk.provider, 'system');
  assert.deepEqual(profile.talk.providers, { system: {} });
  assert.equal(profile.talk.consultThinkingLevel, 'off');
  assert.equal(Object.hasOwn(profile.talk, 'realtime'), false);
  assert.equal(profile.speech.engine, 'bundled');
  assert.equal(profile.speech.transport, 'bundled');
  assert.equal(profile.speech.realtime, false);
  assert.equal(profile.speech.paidFallback, false);
  assert.deepEqual(profile.speech.fallbacks, []);
  assert.equal(profile.speech.outbound, 'deny');
  assert.equal(profile.speech.messages, 'deny');
  assert.equal(profile.speech.followSymlinks, false);
  assert.equal(profile.speech.privatePaths, 'denied');
  assert.equal(profile.changes.unapproved, 'deny');
  assert.equal(profile.guards.policy, 'phase-3');
  assert.equal(profile.guards.quotaEvidence, 'before-model');
  assert.equal(profile.guards.realtime, 'off');
  assert.equal(JSON.stringify(profile).includes('apiKey'), false);
  assert.equal(JSON.stringify(profile).includes('.openclaw'), false);
  assert.equal(JSON.stringify(profile).includes('.ssh'), false);
  assert.equal(policyGuard(), true);
  assert.deepEqual(authorizeVoice({ action: 'list' }, profile), {
    ok: true, action: 'list', contacted: false, called: false, sent: false, quota: 'required',
  });
  assert.equal(authorizeVoice({ action: 'speak', text: 'Hello.' }, profile).spoken, false);
  assert.equal(authorizeVoice({ action: 'speak', text: 'Hello.', provider: 'elevenlabs' }, profile).ok, false);
  assert.equal(authorizeVoice({ action: 'speak', text: 'Hello.', provider: 'xai' }, profile).ok, false);
  assert.equal(authorizeVoice({ action: 'speak', text: 'Hello.', transport: 'webrtc' }, profile).ok, false);
  assert.equal(authorizeVoice({ action: 'speak', text: 'Hello.', engine: 'custom' }, profile).ok, false);
  assert.equal(authorizeVoice({ action: 'call' }, profile).ok, false);
  assert.equal(authorizeVoice({ action: 'list', path: '~/.ssh/id_ed25519' }, profile).ok, false);
  const now = 1_700_000_000_000;
  assert.deepEqual(authorizeChange(change(now), profile), {
    ok: true, action: 'set', written: false, called: false, sent: false, quota: 'required',
  });
  assert.equal(authorizeVoice({ action: 'set', voice: 'Samantha' }, profile).ok, false);
  assert.equal(authorizeChange({ ...change(now), now: now + 60_000 }, profile).ok, false);
  assert.equal(authorizeChange({ ...change(now), spend: true }, profile).ok, false);
  assert.equal(authorizeClip(`${declaredState}/note.wav`, profile, {}).ok, false);
  assert.equal(authorizeClip('~/.openclaw/note.wav', profile, {}).ok, false);
  for (const tool of rejected) {
    assert.equal(authorizeTool(tool, profile).ok, false, tool);
  }
  for (const tool of ['send', 'deploy', 'merge', 'paid-fallback', 'resend']) {
    assert.equal(standbyAuthorize(tool).ok, false);
    assert.equal(authorizeTool(tool, profile).ok, false);
  }
  assert.equal(authorizeTool('talk_voice', profile).quota, 'required');
  assert.equal(overlapsHost(declaredState), false);
  assert.equal(clipPathAllowed(`${declaredState}/note.wav`, {}), false);
});

test('quota evidence is checked before a voice model call', async () => {
  const now = Date.now();
  const request = {
    action: 'speak', text: 'Hello.', model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro',
    reasoning: 'low', fallbacks: [],
  };
  for (const [quota, pattern] of [
    [undefined, /missing/],
    [quotaReading(now, { paidFallback: true, fallbacks: ['openai/paid'] }), /Paid or fallback/],
    [quotaReading(now, { remaining: 0, exhausted: true }), /exhausted/],
    [quotaReading(now - 11 * 60 * 1000), /expired/],
  ]) {
    let called = 0;
    await assert.rejects(
      speakBehindQuota(() => { called += 1; return 'spoken'; }, request, quota, now),
      (error) => error.code === 'route-rejected' && pattern.test(error.message),
    );
    assert.equal(called, 0);
  }
  let called = 0;
  await assert.rejects(
    speakBehindQuota(() => { called += 1; }, { ...request, provider: 'elevenlabs' }, quotaReading(now), now),
    /paid/i,
  );
  assert.equal(called, 0);
  const listed = await speakBehindQuota(
    () => { called += 1; return 'listed'; },
    { ...request, action: 'list', text: undefined },
    quotaReading(now),
    now,
  );
  assert.equal(listed.contacted, false);
  assert.equal(called, 0);
  const approved = await speakBehindQuota(
    () => { called += 1; },
    {
      ...request, action: 'set', voice: 'Samantha',
      actor: { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' },
      approval: {
        account: 'acct', approvedAt: now, cardId: 10, expires: now + 900_000, messageId: 11,
        owner: 'owner-a', voice: 'Samantha',
      },
      now: now + 1_000,
    },
    quotaReading(now),
    now,
  );
  assert.equal(approved.written, false);
  assert.equal(called, 0);
  const answer = await speakBehindQuota(() => { called += 1; return 'spoken'; }, request, quotaReading(now), now);
  assert.equal(answer, 'spoken');
  assert.equal(called, 1);
  await assert.rejects(
    speakBehindQuota(() => {
      called += 1;
      const error = new Error('switch');
      error.suggestedModel = 'openai/paid';
      throw error;
    }, request, quotaReading(now), now),
    /Unapproved route rejected before retry/,
  );
  assert.equal(called, 2);
});

test('phase 5 docs name the preflight and the rollout', async () => {
  const roadmap = await readFile(new URL('../../docs/ANDREA_PARITY_ROADMAP.md', import.meta.url), 'utf8');
  const matrix = await readFile(new URL('../../docs/ANDREA_STANDBY_CAPABILITY_MATRIX.md', import.meta.url), 'utf8');
  const card = await readFile(new URL('../../docs/ANDREA_OPERATOR_CARD.md', import.meta.url), 'utf8');
  for (const text of [roadmap, matrix, card]) {
    assert.match(text, /python3 -B first-officer\/voice_phase5\.py check/);
    assert.match(text, /voice-phase5\.test\.mjs/);
    assert.match(text, /git revert/);
  }
  assert.match(roadmap, /talk-voice/);
  assert.match(roadmap, /Phase 0/);
  assert.match(roadmap, /Phase 5/);
  assert.match(roadmap, /do not restart bobserver/i);
  assert.match(roadmap, /operator rollout/i);
  assert.match(matrix, /talk-voice/);
  assert.equal(phase5ProfilePath().endsWith('phase5-voice.profile.json'), true);
});

test('the preflight writes nothing under a home directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-voice-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-voice-root-'));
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
  const script = fileURLToPath(new URL('../../first-officer/voice_phase5.py', import.meta.url));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.PYTEST_CURRENT_TEST;
  delete env.FO_PHASE5_STATE;
  delete env.FO_PHASE5_TEST_ROOT;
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
  const written = JSON.parse(await readFile(join(root, 'phase5-voice-overlay.json'), 'utf8'));
  assert.deepEqual(Object.keys(written).sort(), ['plugins', 'talk', 'tools']);
  assert.equal(written.talk.provider, 'system');
  assert.deepEqual(written.plugins.entries['talk-voice'].config, {});
  assert.equal(Object.hasOwn(written.talk, 'realtime'), false);
  const link = join(root, 'linked-home');
  await symlink(home, link);
  const linked = spawnSync('python3', ['-B', script, 'overlay', '--root', link], { env, encoding: 'utf8' });
  assert.equal(linked.status, 2);
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
});

test('NODE_TEST_CONTEXT clip paths stay in an isolated temp directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-voice-ctx-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-voice-ctx-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const hostFile = join(home, '.openclaw', 'openclaw.json');
  await mkdir(dirname(hostFile), { recursive: true });
  await writeFile(hostFile, 'sentinel');
  const env = {
    ...process.env,
    HOME: home,
    NODE_TEST_CONTEXT: 'child-v8',
    FO_PHASE5_TEST_ROOT: root,
    FO_PHASE5_STATE: hostFile,
  };
  const state = statePath(env);
  assert.equal(state, join(root, 'fo-phase5-voice-isolated'));
  assert.equal(existsSync(state), false);
  assert.equal(clipPathAllowed(`${declaredState}/note.wav`, env), false);
  assert.equal(clipPathAllowed(hostFile, env), false);
  assert.equal(clipPathAllowed(join(state, 'note.wav'), env), true);
  const created = ensureIsolatedClips(env);
  assert.equal(created, state);
  assert.equal((lstatSync(created).mode & 0o777), 0o700);
  await chmod(created, 0o755);
  await assert.rejects(async () => inspectClip(created, env), /too open/);
  await chmod(created, 0o700);
  const file = join(created, 'note.wav');
  await writeFile(file, 'RIFF', { mode: 0o644 });
  await chmod(file, 0o644);
  await assert.rejects(async () => inspectClip(file, env), /too open/);
  await chmod(file, 0o600);
  assert.equal(inspectClip(file, env), file);
  const profile = loadPhase5Profile();
  assert.equal(authorizeClip(file, profile, env).read, false);
  const hard = file + '.link';
  await link(file, hard);
  await assert.rejects(async () => inspectClip(file, env), /too open/);
  await rm(hard);
  const big = join(created, 'big.wav');
  await writeFile(big, 'RIFF');
  await chmod(big, 0o600);
  await truncate(big, (8 * 1024 * 1024) + 1);
  await assert.rejects(async () => inspectClip(big, env), /too large/);
  await rm(created, { recursive: true, force: true });
  const decoy = join(root, 'decoy');
  await mkdir(decoy);
  await writeFile(join(decoy, 'note.wav'), 'sentinel');
  await symlink(decoy, state);
  await assert.rejects(async () => inspectClip(state, env), /symlink/);
  await assert.rejects(async () => ensureIsolatedClips(env), /symlink/);
  assert.equal(await readFile(join(decoy, 'note.wav'), 'utf8'), 'sentinel');
  assert.equal(await readFile(hostFile, 'utf8'), 'sentinel');
});

test('a checkout inside the home directory can still read the repo profile', async (t) => {
  const script = fileURLToPath(new URL('../../first-officer/voice_phase5.py', import.meta.url));
  const repo = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
  const home = dirname(repo);
  const root = await mkdtemp(join(tmpdir(), 'fo-voice-home-checkout-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.PYTEST_CURRENT_TEST;
  delete env.FO_PHASE5_STATE;
  delete env.FO_PHASE5_TEST_ROOT;
  const profile = join(repo, 'first-officer', 'voice', 'phase5-voice.profile.json');
  const check = spawnSync('python3', ['-B', script, 'check', '--profile', profile], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  const outside = join(home, 'fo-voice-outside-profile.json');
  for (const path of [outside, join(home, '.ssh', 'phase5-voice.profile.json'), join(repo, '..', '.ssh', 'id_ed25519')]) {
    const refused = spawnSync('python3', ['-B', script, 'check', '--profile', path], { env, encoding: 'utf8' });
    assert.equal(refused.status, 2, path);
    assert.match(refused.stderr, /home directory/);
  }
  assert.equal(existsSync(outside), false);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  assert.equal(existsSync(join(repo, 'phase5-voice-overlay.json')), false);
});
