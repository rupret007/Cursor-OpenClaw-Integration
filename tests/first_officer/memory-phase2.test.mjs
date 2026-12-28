import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync } from 'node:fs';
import { chmod, link, mkdtemp, mkdir, readFile, readdir, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { classifyRequest, createDispatch } from '../../first-officer/segment1/dispatch.mjs';
import { authorizeTool } from '../../first-officer/segment1/continuity.mjs';
import {
  auditProfile, authorizeMemoryTool, authorizeOwner, ensureIsolatedVault, inspectVault, loadPhase2Profile,
  memoryVaultPath, overlapsGrok, phase2ProfilePath, recallBehindQuota, vaultPathAllowed,
} from '../../first-officer/memory_phase2.mjs';

const reads = ['memory_get', 'memory_search', 'wiki_get', 'wiki_lint', 'wiki_search', 'wiki_status'];
const rejected = [
  'send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend',
  'wiki_apply', 'write', 'edit', 'exec', 'read', 'browser', 'sessions_send', 'memory_recall',
  '', '../.ssh/id_ed25519', 'wiki_get/../../.openclaw/workspace/MEMORY.md',
];
const declaredVault = '~/.local/state/openclaw-firstofficer/memory-wiki';

function scope(owner, account = 'acct', agent = 'andrea') {
  return { account, agent, owner, scope: 'private-telegram' };
}

function approvedRequest() {
  return {
    model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
    tool: 'memory_search', actor: scope('owner-a'), record: scope('owner-a'),
  };
}

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

test('the phase 2 profile enables only bundled owner memory', () => {
  const profile = loadPhase2Profile();
  const audit = auditProfile(profile);
  assert.equal(audit.ok, true);
  assert.deepEqual(audit.errors, []);
  const active = profile.plugins.entries['active-memory'].config;
  const wiki = profile.plugins.entries['memory-wiki'].config;
  assert.deepEqual(active.agents, ['andrea']);
  assert.deepEqual(active.allowedChatTypes, ['direct']);
  assert.equal(active.model, 'openai/gpt-6-astra');
  assert.equal(active.modelFallback, undefined);
  assert.equal(active.modelFallbackPolicy, undefined);
  assert.equal(active.persistTranscripts, false);
  assert.equal(wiki.vaultMode, 'isolated');
  assert.equal(wiki.vault.scope, 'agent');
  assert.equal(wiki.vault.path, declaredVault);
  assert.deepEqual(profile.plugins.entries['active-memory'].hooks, {
    allowConversationAccess: true, allowPromptInjection: true,
  });
  assert.deepEqual(profile.plugins.entries['memory-wiki'].hooks, {
    allowConversationAccess: false, allowPromptInjection: false,
  });
  assert.equal(wiki.bridge.enabled, false);
  assert.equal(wiki.bridge.readMemoryArtifacts, false);
  assert.equal(wiki.unsafeLocal.allowPrivateMemoryCoreAccess, false);
  assert.deepEqual(wiki.unsafeLocal.paths, []);
  assert.equal(wiki.search.backend, 'local');
  assert.equal(wiki.search.corpus, 'wiki');
  assert.equal(overlapsGrok(wiki.vault.path), false);
  assert.equal(JSON.stringify(profile).includes('.openclaw'), false);
  assert.equal(JSON.stringify(profile).includes('sqlite'), false);
  for (const tool of reads) {
    assert.equal(authorizeMemoryTool(tool, profile).ok, true, tool);
    assert.equal(authorizeMemoryTool(tool.toUpperCase(), profile).ok, true, tool);
  }
  for (const tool of rejected) {
    assert.equal(authorizeMemoryTool(tool, profile).ok, false, tool);
  }
  for (const tool of ['send', 'deploy', 'merge', 'imessage-send', 'grok', 'paid-fallback', 'resend']) {
    assert.equal(authorizeTool(tool).ok, false);
    assert.equal(authorizeMemoryTool(tool, profile).ok, false);
  }
  assert.equal(authorizeOwner(scope('owner-a'), scope('owner-a')).ok, true);
  assert.equal(authorizeOwner(scope('owner-a'), scope('owner-b')).ok, false);
  assert.equal(authorizeOwner(scope('owner-a', 'one'), scope('owner-a', 'two')).ok, false);
  assert.equal(authorizeOwner(scope('owner-a', 'acct', 'grok'), scope('owner-a', 'acct', 'grok')).ok, false);
});

test('a tampered allowlist cannot admit a send or a wiki edit', () => {
  const profile = structuredClone(loadPhase2Profile());
  profile.tools.deny = [];
  profile.plugins.entries['active-memory'].config.toolsAllow.push('wiki_apply', 'send');
  for (const tool of ['send', 'wiki_apply', 'grok', 'write', 'memory_recall']) {
    assert.equal(authorizeMemoryTool(tool, profile).ok, false, tool);
  }
  assert.equal(authorizeMemoryTool('memory_get', profile).ok, true);
  profile.plugins.entries['memory-wiki'].config.vault.path = '~/.openclaw/workspace/MEMORY.md';
  profile.plugins.entries['memory-wiki'].config.bridge.readMemoryArtifacts = true;
  assert.equal(auditProfile(profile).ok, false);
});

test('quota evidence is checked before a recall model call', async () => {
  const now = Date.now();
  const request = approvedRequest();
  for (const [quota, pattern] of [
    [undefined, /missing/],
    [quotaReading(now, { paidFallback: true, fallbacks: ['openai/paid'] }), /Paid or fallback/],
    [quotaReading(now, { remaining: 0, exhausted: true }), /exhausted/],
    [quotaReading(now - 11 * 60 * 1000), /expired/],
  ]) {
    let called = 0;
    await assert.rejects(
      recallBehindQuota(() => { called += 1; return 'answer'; }, request, quota, now),
      (error) => error.code === 'route-rejected' && pattern.test(error.message),
    );
    assert.equal(called, 0);
  }
  let called = 0;
  await assert.rejects(
    recallBehindQuota(() => { called += 1; }, { ...request, tool: 'send' }, quotaReading(now), now),
    (error) => error.code === 'route-rejected' && /send/.test(error.message),
  );
  await assert.rejects(
    recallBehindQuota(() => { called += 1; }, { ...request, tool: 'wiki_apply' }, quotaReading(now), now),
    /write|spend|denied/,
  );
  await assert.rejects(
    recallBehindQuota(
      () => { called += 1; },
      { ...request, path: '~/.openclaw/workspace/MEMORY.md' },
      quotaReading(now), now,
    ),
    /private memory/,
  );
  await assert.rejects(
    recallBehindQuota(
      () => { called += 1; },
      { ...request, record: scope('owner-b') },
      quotaReading(now), now,
    ),
    /another account/,
  );
  assert.equal(called, 0);
  const answer = await recallBehindQuota(() => { called += 1; return 'remembered'; }, request, quotaReading(now), now);
  assert.equal(answer, 'remembered');
  assert.equal(called, 1);
});

test('offline replay returns the saved owner fact, refuses another account and reports a missing vault', async (t) => {
  const root = await mkdtemp(join(tmpdir(), 'fo-recall-'));
  const priorRoot = process.env.FO_MEMORY_TEST_ROOT;
  process.env.FO_MEMORY_TEST_ROOT = root;
  t.after(async () => {
    if (priorRoot === undefined) delete process.env.FO_MEMORY_TEST_ROOT;
    else process.env.FO_MEMORY_TEST_ROOT = priorRoot;
    await rm(root, { recursive: true, force: true });
  });
  const vault = ensureIsolatedVault();
  const script = fileURLToPath(new URL('../../first-officer/memory_phase2.py', import.meta.url));
  const source = join(root, 'synthetic-user.md');
  // This private vault belongs to the configured owner, never the last writer.
  const record = scope('7', 'default');

  // Stand in for the plugin and model with a literal lookup in the seeded wiki.
  // Only the topic is supplied on recall. No previous messages go to this reader.
  const lookup = t.mock.fn(async ({ path, topic }) => {
    inspectVault(vault);
    const note = await readFile(inspectVault(path), 'utf8');
    return { text: note.split('\n').find(line => line.startsWith(topic + ': ')) };
  });
  const dispatch = createDispatch({
    authorize: (event, ctx) => !event.isGroup && ctx.senderId,
    classify: text => classifyRequest(text, {}),
    acknowledge() {},
    warn() {},
    registry: {
      remember: {
        async run({ args }, { owner, ctx }) {
          const decision = authorizeOwner(scope(owner, ctx.accountId, ctx.agentId), record);
          if (!decision.ok) return { text: decision.reason };
          // Only this synthetic source exists in the fixture workspace.
          await writeFile(source, args, { mode: 0o600 });
          const seeded = spawnSync('python3', ['-B', script, 'seed', '--apply',
            '--agent', ctx.agentId, '--vault', vault, '--user', source], {
            encoding: 'utf8', env: { PATH: process.env.PATH, HOME: join(root, 'home'), ANDREA_WORKSPACE: root },
          });
          if (seeded.status !== 0) return { text: seeded.stderr };
          const { writes } = JSON.parse(seeded.stdout);
          return { text: `Notes saved: ${writes}` };
        },
      },
      recall: {
        async run({ args }, { owner, ctx }) {
          const request = {
            ...approvedRequest(), actor: scope(owner, ctx.accountId, ctx.agentId), record,
            tool: 'wiki_get', path: join(vault, record.agent, 'user.md'), topic: args,
          };
          try {
            return await recallBehindQuota(lookup, request, quotaReading(Date.now()));
          } catch (error) {
            if (error.code === 'memory-phase2-rejected') return { text: error.message };
            throw error;
          }
        },
      },
    },
  });
  const turn = (content, accountId = 'default') => dispatch({ content, isGroup: false },
    { senderId: '7', agentId: 'andrea', accountId });

  const saved = await turn('Remember that my rehearsal marker is a violet lantern');
  assert.equal(saved.text, 'Notes saved: 1');
  await rm(source);
  const question = 'What did I tell you about rehearsal marker?';
  const answer = await turn(question);
  assert.equal(answer.text, 'rehearsal-marker: a violet lantern');
  assert.equal(lookup.mock.callCount(), 1);

  const refused = await turn(question, 'second');
  assert.match(refused.text, /another account/);
  assert.doesNotMatch(refused.text, /violet lantern/);
  assert.equal(lookup.mock.callCount(), 1, 'refuse before opening the note');

  // A rejected save must not transfer the existing note to the caller.
  const attempted = await turn('Remember bike lock: teal heron', 'second');
  const retried = await turn(question, 'second');
  assert.equal(retried.text, refused.text);
  assert.equal(attempted.text, refused.text);
  assert.equal(existsSync(source), false, 'refuse before staging a new source');
  assert.equal(lookup.mock.callCount(), 1);
  assert.equal((await turn(question)).text, answer.text);

  // The seeder preserves an existing note, including on an owner retry.
  const unchanged = await turn('Remember rehearsal marker: a red kite');
  assert.equal(unchanged.text, 'Notes saved: 0');
  await rm(source);
  assert.equal((await turn(question)).text, answer.text);
  assert.equal((await turn(question, 'second')).text, refused.text);

  await rm(vault, { recursive: true });
  const missing = await turn(question);
  assert.equal(missing.text, 'The memory vault path is missing.');
  assert.equal(existsSync(vault), false);
  for (const reply of [saved, answer, refused, missing]) t.diagnostic(reply.text);
});

test('phase 2 docs name the preflight and the rollback', async () => {
  const roadmap = await readFile(new URL('../../docs/ANDREA_PARITY_ROADMAP.md', import.meta.url), 'utf8');
  const matrix = await readFile(new URL('../../docs/ANDREA_STANDBY_CAPABILITY_MATRIX.md', import.meta.url), 'utf8');
  const card = await readFile(new URL('../../docs/ANDREA_OPERATOR_CARD.md', import.meta.url), 'utf8');
  for (const text of [roadmap, matrix, card]) {
    assert.match(text, /python3 -B first-officer\/memory_phase2\.py check/);
    assert.match(text, /memory-phase2\.test\.mjs/);
    assert.match(text, /git revert/);
  }
  assert.match(roadmap, /active-memory/);
  assert.match(roadmap, /memory-wiki/);
  assert.match(roadmap, /do not restart bobserver/i);
  assert.match(matrix, /owner-memory/);
  assert.equal(phase2ProfilePath().endsWith('phase2-memory.profile.json'), true);
});

test('the preflight writes nothing under a home directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-mem-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-mem-root-'));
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
  await writeFile(join(openclaw, 'MEMORY.md'), 'grok-memory');
  const script = fileURLToPath(new URL('../../first-officer/memory_phase2.py', import.meta.url));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_MEMORY_VAULT;
  delete env.FO_MEMORY_TEST_ROOT;
  const check = spawnSync('python3', ['-B', script, 'check'], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  assert.equal(await readFile(join(ssh, 'id_ed25519'), 'utf8'), 'sentinel');
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
  assert.deepEqual((await readdir(openclaw)).sort(), ['MEMORY.md', 'openclaw.json']);
  assert.deepEqual(await readdir(state), []);
  const refused = spawnSync('python3', ['-B', script, 'overlay', '--root', ssh], { env, encoding: 'utf8' });
  assert.equal(refused.status, 2);
  assert.equal(await readFile(join(openclaw, 'MEMORY.md'), 'utf8'), 'grok-memory');
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  const written = JSON.parse(await readFile(join(root, 'phase2-memory-overlay.json'), 'utf8'));
  assert.deepEqual(Object.keys(written).sort(), ['plugins', 'tools']);
  assert.equal(written.plugins.entries['memory-wiki'].config.vault.path, declaredVault);
  assert.equal(written.guards, undefined);
  const link = join(root, 'linked-home');
  await symlink(home, link);
  const linked = spawnSync('python3', ['-B', script, 'overlay', '--root', link], { env, encoding: 'utf8' });
  assert.equal(linked.status, 2);
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
});

test('NODE_TEST_CONTEXT vault paths stay in an isolated temp directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-mem-ctx-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-mem-ctx-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const grok = join(home, '.openclaw', 'workspace', 'MEMORY.md');
  await mkdir(dirname(grok), { recursive: true });
  await writeFile(grok, 'sentinel');
  const env = {
    ...process.env,
    HOME: home,
    NODE_TEST_CONTEXT: 'child-v8',
    FO_MEMORY_TEST_ROOT: root,
    FO_MEMORY_VAULT: grok,
  };
  const vault = memoryVaultPath(env);
  assert.equal(vault, join(root, 'fo-phase2-memory-isolated'));
  assert.equal(existsSync(vault), false);
  assert.throws(() => inspectVault(vault, env), {
    code: 'memory-phase2-rejected', message: 'The memory vault path is missing.',
  });
  assert.equal(vaultPathAllowed(declaredVault, env), false);
  assert.equal(vaultPathAllowed(grok, env), false);
  assert.equal(vaultPathAllowed(vault, env), true);
  assert.equal(overlapsGrok(grok), true);
  const created = ensureIsolatedVault(env);
  assert.equal(created, vault);
  assert.equal((lstatSync(created).mode & 0o777), 0o700);
  await chmod(created, 0o755);
  assert.throws(() => inspectVault(created, env), /too open/);
  await chmod(created, 0o700);
  const fact = join(created, 'fact.json');
  await writeFile(fact, 'owner-a', { mode: 0o644 });
  await chmod(fact, 0o644);
  assert.throws(() => inspectVault(fact, env), /too open/);
  await chmod(fact, 0o600);
  assert.equal(inspectVault(fact, env), fact);
  const hard = fact + '.link';
  await link(fact, hard);
  assert.throws(() => inspectVault(fact, env), /too open/);
  await rm(hard);
  await rm(created, { recursive: true, force: true });
  const decoy = join(root, 'decoy');
  await mkdir(decoy);
  await writeFile(join(decoy, 'MEMORY.md'), 'sentinel');
  await symlink(decoy, vault);
  assert.throws(() => inspectVault(vault, env), /symlink/);
  assert.throws(() => ensureIsolatedVault(env), /symlink/);
  assert.equal(await readFile(join(decoy, 'MEMORY.md'), 'utf8'), 'sentinel');
  assert.equal(await readFile(grok, 'utf8'), 'sentinel');
});

test('a checkout inside the home directory can still read the repo profile', async (t) => {
  const script = fileURLToPath(new URL('../../first-officer/memory_phase2.py', import.meta.url));
  const repo = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
  const home = dirname(repo);
  const root = await mkdtemp(join(tmpdir(), 'fo-mem-home-checkout-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_MEMORY_VAULT;
  delete env.FO_MEMORY_TEST_ROOT;
  const profile = join(repo, 'first-officer', 'memory', 'phase2-memory.profile.json');
  const check = spawnSync('python3', ['-B', script, 'check', '--profile', profile], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  const outside = join(home, 'fo-mem-outside-profile.json');
  for (const path of [outside, join(home, '.ssh', 'phase2-memory.profile.json'), join(repo, '..', '.ssh', 'id_ed25519')]) {
    const refused = spawnSync('python3', ['-B', script, 'check', '--profile', path], { env, encoding: 'utf8' });
    assert.equal(refused.status, 2, path);
    assert.match(refused.stderr, /home directory/);
  }
  assert.equal(existsSync(outside), false);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  assert.equal(existsSync(join(repo, 'phase2-memory-overlay.json')), false);
});
