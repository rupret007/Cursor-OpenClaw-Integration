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
  auditProfile, authorizeBrowser, authorizeComputer, authorizeDocument, authorizeForm, authorizePage,
  authorizeTool, documentPathAllowed, ensureIsolatedDocuments, inspectDocument, loadPhase4Profile,
  overlapsHost, phase4ProfilePath, policyGuard, publicPage, readBehindQuota, statePath,
} from '../../first-officer/browser_phase4.mjs';

const rejected = [
  'send', 'deploy', 'merge', 'paid-fallback', 'resend', 'payment', 'spend', 'checkout',
  'cookies', 'evaluate', 'download', 'upload', 'write', 'exec', 'read',
];
const page = 'https://example.com/docs';
const declaredState = '~/.local/state/openclaw-firstofficer/phase4-browser';

function dotted(octets) {
  return octets.join('.');
}

function hostUrl(octets) {
  return `https://${dotted(octets)}/docs`;
}

function actor(owner = 'owner-a', account = 'acct', agent = 'andrea') {
  return { account, agent, owner, scope: 'private-telegram' };
}

function fields() {
  return [{ name: 'name', value: 'Ada' }];
}

function approval(now, url = page) {
  return {
    account: 'acct', approvedAt: now, cardId: 10, expires: now + 900_000, fields: fields(),
    messageId: 11, owner: 'owner-a', url,
  };
}

function form(now, extra = {}) {
  return {
    action: 'fill', kind: 'fill', url: page, fields: fields(), actor: actor(),
    approval: approval(now), now: now + 1_000, ...extra,
  };
}

function quotaReading(now, extra = {}) {
  return {
    version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
    exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [], ...extra,
  };
}

test('the phase 4 profile keeps browser and document reads behind policy', () => {
  const profile = loadPhase4Profile();
  const audit = auditProfile(profile);
  assert.equal(audit.ok, true);
  assert.deepEqual(audit.errors, []);
  assert.deepEqual(Object.keys(profile.plugins.entries).sort(), [
    'browser', 'cua-computer', 'document-extract', 'web-readability',
  ]);
  for (const entry of Object.values(profile.plugins.entries)) {
    assert.equal(entry.enabled, true);
    assert.deepEqual(entry.config, {});
    assert.equal(entry.hooks.allowConversationAccess, false);
  }
  assert.equal(profile.browser.evaluateEnabled, false);
  assert.equal(profile.browser.ssrfPolicy.dangerouslyAllowPrivateNetwork, false);
  assert.equal(profile.browser.ssrfPolicy.dangerouslyAllowPrivateNetwork, false);
  assert.equal(Object.hasOwn(profile.browser.ssrfPolicy, 'allowPrivateNetwork'), false);
  assert.equal(profile.computer.driverPath, false);
  assert.equal(profile.documents.followSymlinks, false);
  assert.equal(profile.documents.privatePaths, 'denied');
  assert.equal(profile.tools.web.fetch.readability, true);
  assert.equal(profile.tools.web.fetch.maxRedirects, 0);
  assert.equal(profile.tools.web.search.enabled, false);
  assert.equal(profile.forms.unapproved, 'deny');
  assert.equal(profile.guards.policy, 'phase-3');
  assert.equal(profile.guards.quotaEvidence, 'before-model');
  assert.equal(JSON.stringify(profile).includes('.openclaw'), false);
  assert.equal(JSON.stringify(profile).includes('.ssh'), false);
  assert.equal(policyGuard(), true);
  assert.deepEqual(authorizePage(page, profile), { ok: true, kind: 'page', quota: 'required', fetched: false });
  assert.equal(authorizePage(hostUrl([127, 0, 0, 1]), profile).ok, false);
  assert.equal(authorizePage(hostUrl([10, 1, 2, 3]), profile).ok, false);
  assert.equal(authorizePage(hostUrl([192, 168, 0, 1]), profile).ok, false);
  assert.equal(authorizePage('http://example.com/docs', profile).ok, false);
  assert.equal(authorizePage('https://metadata.google.internal/docs', profile).ok, false);
  assert.equal(authorizeBrowser({ action: 'snapshot' }, profile).performed, false);
  assert.equal(authorizeBrowser({ action: 'navigate', url: page }, profile).ok, true);
  assert.equal(authorizeBrowser({ action: 'act', kind: 'evaluate' }, profile).ok, false);
  assert.equal(authorizeBrowser({ action: 'act', kind: 'click' }, profile).ok, true);
  assert.equal(authorizeComputer({ action: 'list_apps' }, profile).performed, false);
  assert.equal(authorizeComputer({ action: 'browser_download' }, profile).ok, false);
  assert.equal(authorizeComputer({ action: 'list_apps', path: '~/.ssh/id_ed25519' }, profile).ok, false);
  const now = 1_700_000_000_000;
  assert.deepEqual(authorizeForm(form(now), profile), {
    ok: true, action: 'fill', submitted: false, dispatched: false, quota: 'required',
  });
  assert.equal(authorizeBrowser({ action: 'act', kind: 'fill', url: page }, profile).ok, false);
  assert.equal(authorizeForm({ ...form(now), fields: [{ name: 'password', value: 'phrase' }] }, profile).ok, false);
  assert.equal(authorizeForm({ ...form(now), now: now + 60_000 }, profile).ok, false);
  assert.equal(authorizeForm({ ...form(now), spend: true }, profile).ok, false);
  assert.equal(authorizeDocument(`${declaredState}/note.pdf`, profile, {}).ok, false);
  assert.equal(authorizeDocument('~/.openclaw/note.pdf', profile, {}).ok, false);
  for (const tool of rejected) {
    assert.equal(authorizeTool(tool, profile).ok, false, tool);
  }
  for (const tool of ['send', 'deploy', 'merge', 'paid-fallback', 'resend']) {
    assert.equal(standbyAuthorize(tool).ok, false);
    assert.equal(authorizeTool(tool, profile).ok, false);
  }
  assert.equal(publicPage(page), true);
  assert.equal(publicPage(hostUrl([172, 16, 0, 1])), false);
  assert.equal(overlapsHost(declaredState), false);
  assert.equal(documentPathAllowed(`${declaredState}/note.pdf`, {}), false);
});

test('quota evidence is checked before a browser or document model call', async () => {
  const now = Date.now();
  const request = {
    kind: 'browser', action: 'snapshot', model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro',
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
      readBehindQuota(() => { called += 1; return 'read'; }, request, quota, now),
      (error) => error.code === 'route-rejected' && pattern.test(error.message),
    );
    assert.equal(called, 0);
  }
  let called = 0;
  await assert.rejects(
    readBehindQuota(() => { called += 1; }, { ...request, action: 'navigate', url: hostUrl([127, 0, 0, 1]) }, quotaReading(now), now),
    /private|denied/,
  );
  const submitted = await readBehindQuota(
    () => { called += 1; },
    { ...form(now), kind: 'form', model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [] },
    quotaReading(now),
    now,
  );
  assert.equal(submitted.submitted, false);
  assert.equal(called, 0);
  const answer = await readBehindQuota(() => { called += 1; return 'read'; }, request, quotaReading(now), now);
  assert.equal(answer, 'read');
  assert.equal(called, 1);
});

test('phase 4 docs name the preflight and the rollback', async () => {
  const roadmap = await readFile(new URL('../../docs/ANDREA_PARITY_ROADMAP.md', import.meta.url), 'utf8');
  const matrix = await readFile(new URL('../../docs/ANDREA_STANDBY_CAPABILITY_MATRIX.md', import.meta.url), 'utf8');
  const card = await readFile(new URL('../../docs/ANDREA_OPERATOR_CARD.md', import.meta.url), 'utf8');
  for (const text of [roadmap, matrix, card]) {
    assert.match(text, /python3 -B first-officer\/browser_phase4\.py check/);
    assert.match(text, /browser-phase4\.test\.mjs/);
    assert.match(text, /git revert/);
  }
  assert.match(roadmap, /web-readability/);
  assert.match(roadmap, /document-extract/);
  assert.match(roadmap, /cua-computer/);
  assert.match(roadmap, /do not restart bobserver/i);
  assert.match(matrix, /browser-docs/);
  assert.equal(phase4ProfilePath().endsWith('phase4-browser-docs.profile.json'), true);
});

test('the preflight writes nothing under a home directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-browser-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-browser-root-'));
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
  const script = fileURLToPath(new URL('../../first-officer/browser_phase4.py', import.meta.url));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_PHASE4_STATE;
  delete env.FO_PHASE4_TEST_ROOT;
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
  const written = JSON.parse(await readFile(join(root, 'phase4-browser-overlay.json'), 'utf8'));
  assert.deepEqual(Object.keys(written).sort(), ['browser', 'plugins', 'tools']);
  assert.equal(written.browser.evaluateEnabled, false);
  assert.deepEqual(written.plugins.entries['cua-computer'].config, {});
  const link = join(root, 'linked-home');
  await symlink(home, link);
  const linked = spawnSync('python3', ['-B', script, 'overlay', '--root', link], { env, encoding: 'utf8' });
  assert.equal(linked.status, 2);
  assert.deepEqual(await readdir(ssh), ['id_ed25519']);
});

test('NODE_TEST_CONTEXT document paths stay in an isolated temp directory', async (t) => {
  const home = await mkdtemp(join(tmpdir(), 'fo-browser-ctx-home-'));
  const root = await mkdtemp(join(tmpdir(), 'fo-browser-ctx-root-'));
  t.after(() => rm(home, { recursive: true, force: true }));
  t.after(() => rm(root, { recursive: true, force: true }));
  const hostFile = join(home, '.openclaw', 'openclaw.json');
  await mkdir(dirname(hostFile), { recursive: true });
  await writeFile(hostFile, 'sentinel');
  const env = {
    ...process.env,
    HOME: home,
    NODE_TEST_CONTEXT: 'child-v8',
    FO_PHASE4_TEST_ROOT: root,
    FO_PHASE4_STATE: hostFile,
  };
  const state = statePath(env);
  assert.equal(state, join(root, 'fo-phase4-browser-isolated'));
  assert.equal(existsSync(state), false);
  assert.equal(documentPathAllowed(`${declaredState}/note.pdf`, env), false);
  assert.equal(documentPathAllowed(hostFile, env), false);
  assert.equal(documentPathAllowed(join(state, 'note.pdf'), env), true);
  const created = ensureIsolatedDocuments(env);
  assert.equal(created, state);
  assert.equal((lstatSync(created).mode & 0o777), 0o700);
  await chmod(created, 0o755);
  await assert.rejects(async () => inspectDocument(created, env), /too open/);
  await chmod(created, 0o700);
  const file = join(created, 'note.pdf');
  await writeFile(file, '%PDF-1.4\n', { mode: 0o644 });
  await chmod(file, 0o644);
  await assert.rejects(async () => inspectDocument(file, env), /too open/);
  await chmod(file, 0o600);
  assert.equal(inspectDocument(file, env), file);
  const profile = loadPhase4Profile();
  assert.equal(authorizeDocument(file, profile, env).fetched, false);
  const hard = file + '.link';
  await link(file, hard);
  await assert.rejects(async () => inspectDocument(file, env), /too open/);
  await rm(hard);
  const big = join(created, 'big.pdf');
  await writeFile(big, '%PDF');
  await chmod(big, 0o600);
  await truncate(big, (8 * 1024 * 1024) + 1);
  await assert.rejects(async () => inspectDocument(big, env), /too large/);
  await rm(created, { recursive: true, force: true });
  const decoy = join(root, 'decoy');
  await mkdir(decoy);
  await writeFile(join(decoy, 'note.pdf'), 'sentinel');
  await symlink(decoy, state);
  await assert.rejects(async () => inspectDocument(state, env), /symlink/);
  await assert.rejects(async () => ensureIsolatedDocuments(env), /symlink/);
  assert.equal(await readFile(join(decoy, 'note.pdf'), 'utf8'), 'sentinel');
  assert.equal(await readFile(hostFile, 'utf8'), 'sentinel');
});

test('a checkout inside the home directory can still read the repo profile', async (t) => {
  const script = fileURLToPath(new URL('../../first-officer/browser_phase4.py', import.meta.url));
  const repo = dirname(dirname(dirname(fileURLToPath(import.meta.url))));
  const home = dirname(repo);
  const root = await mkdtemp(join(tmpdir(), 'fo-browser-home-checkout-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const env = { ...process.env, HOME: home, PYTHONDONTWRITEBYTECODE: '1' };
  delete env.NODE_TEST_CONTEXT;
  delete env.FO_PHASE4_STATE;
  delete env.FO_PHASE4_TEST_ROOT;
  const profile = join(repo, 'first-officer', 'browser', 'phase4-browser-docs.profile.json');
  const check = spawnSync('python3', ['-B', script, 'check', '--profile', profile], { env, encoding: 'utf8' });
  assert.equal(check.status, 0, check.stderr);
  assert.equal(JSON.parse(check.stdout).writes, 0);
  const outside = join(home, 'fo-browser-outside-profile.json');
  for (const path of [outside, join(home, '.ssh', 'phase4-browser-docs.profile.json'), join(repo, '..', '.ssh', 'id_ed25519')]) {
    const refused = spawnSync('python3', ['-B', script, 'check', '--profile', path], { env, encoding: 'utf8' });
    assert.equal(refused.status, 2, path);
    assert.match(refused.stderr, /home directory/);
  }
  assert.equal(existsSync(outside), false);
  const overlay = spawnSync('python3', ['-B', script, 'overlay', '--root', root], { env, encoding: 'utf8' });
  assert.equal(overlay.status, 0, overlay.stderr);
  assert.equal(existsSync(join(repo, 'phase4-browser-overlay.json')), false);
});
