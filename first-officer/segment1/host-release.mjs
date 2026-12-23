// Only read the current user's local systemd manager and two fixed journal streams.
// The mapping is reviewed source metadata. Unknown releases never inherit a match.
import { execFile } from 'node:child_process';
import { dirname } from 'node:path';
import { lstat, open } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { constants } from 'node:fs';
import { hostname } from 'node:os';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const unit = 'openclaw-gateway.service';
const monitor = 'andrea-pro-health.service';
const catalogPath = '/opt/openclaw-fo/andrea-releases.v1';
const prefix = 'First Officer installation verified ';

// One transition per row. Never select an old entry by looking up the
// observed digest: a rollback must not be described as a new activation.
export function parseCatalog(text) {
  const invalid = () => { throw Error('Invalid release catalog'); };
  if (typeof text !== 'string' || !text.endsWith('\n') || text.length > 65536) invalid();
  const [header, ...rows] = text.slice(0, -1).split('\n');
  if (!rows.length || !/^andrea-release-v1 (direct|native)$/.test(header)) invalid();
  const seen = new Set();
  let last;
  for (const row of rows) {
    if (!/^[0-9a-f]{64} [0-9a-f]{64} [0-9a-f]{40}$/.test(row)) invalid();
    const [previous, bundle, commit] = row.split(' ');
    if (last && last.bundle !== previous) invalid();
    seen.add(previous);
    if (seen.has(bundle) || seen.has(commit)) invalid();
    seen.add(bundle);
    seen.add(commit);
    last = { previous, bundle, commit, direct: header.endsWith(' direct') };
  }
  return last;
}

const id = /^[a-f0-9]{32}$/;
const timestamp = row => /^[1-9][0-9]{15}$/.test(row.__REALTIME_TIMESTAMP)
  ? Math.trunc(Number(row.__REALTIME_TIMESTAMP) / 1000) : NaN;

export function matchRecords(service, starts, monitorState, sample, catalog) {
  if (!catalog || !sample || starts.length < 2) return;
  const { bundle, previous, commit } = catalog;
  // journalctl -n returns oldest first. Walk back over a bounded sequence
  // of same-build restarts, preserving the time of the original transition.
  const current = starts.at(-1);
  const ids = new Set();
  let activation, prior;
  for (const record of [...starts].reverse()) {
    const invocation = record?._SYSTEMD_INVOCATION_ID;
    if (!id.test(invocation) || ids.has(invocation) ||
        record._SYSTEMD_USER_UNIT !== unit || record._TRANSPORT !== 'stdout' ||
        record._EXE !== '/usr/bin/python3.14' ||
        (activation && !(timestamp(record) < timestamp(activation)))) return;
    ids.add(invocation);
    if (record.MESSAGE !== prefix + bundle) { prior = record; break; }
    activation = record;
  }
  if (!activation || prior?.MESSAGE !== prefix + previous ||
      !(Number(service.ExecMainStartTimestampMonotonic) > 0) ||
      !(Number(monitorState.ExecMainStartTimestampMonotonic) > Number(service.ExecMainStartTimestampMonotonic)) ||
      service.ActiveState !== 'active' || service.SubState !== 'running' ||
      service.NeedDaemonReload !== 'no' || !/^[1-9][0-9]*$/.test(service.MainPID) ||
      !id.test(service.InvocationID) || service.InvocationID !== current._SYSTEMD_INVOCATION_ID ||
      monitorState.Result !== 'success' || monitorState.ActiveState !== 'inactive' ||
      !id.test(monitorState.InvocationID) || monitorState.InvocationID !== sample._SYSTEMD_INVOCATION_ID ||
      sample._BOOT_ID !== current._BOOT_ID || !id.test(current._BOOT_ID) ||
      !(timestamp(sample) >= timestamp(current))) return;
  if (sample._SYSTEMD_USER_UNIT !== monitor || sample._TRANSPORT !== 'stdout' ||
      sample._EXE !== '/usr/bin/python3.14') return;
  const report = JSON.parse(sample.MESSAGE);
  if (report.ok !== true || report.failed_replies !== 0 || report.unconfirmed_replies !== 0 ||
      !['active', 'consistent', 'ready', 'verified_bundle', 'private', 'profile', 'model',
        'runtime_model', 'telegram_connected', 'telegram_fresh', 'polling_started']
        .every(field => report.checks?.[field] === true)) return;
  const identity = { repo: 'rupret007/Cursor-OpenClaw-Integration',
    environment: 'bobserver/andrea', commit, bundle, activation: service.InvocationID };
  return {
    deployment: { ...identity, state: 'active', at: timestamp(activation) },
    health: { ...identity, healthy: true, at: timestamp(sample) },
  };
}

async function readFixed(path) {
  for (let dir = dirname(path); dir !== '/'; dir = dirname(dir)) {
    const parent = await lstat(dir);
    if (!parent.isDirectory() || parent.uid !== 0 || (parent.mode & 0o022)) throw Error('Unsafe parent');
  }
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const info = await file.stat();
    if (!info.isFile() || info.uid !== 0 || info.nlink !== 1 ||
        (info.mode & 0o022) || info.size > 65536) throw Error('Unsafe pin');
    return await file.readFile();
  } finally {
    await file.close();
  }
}

// Never introduce an async boundary before progress.run records arrival
// order and follow-up scope. Consult the catalog inside the bounded read.
export function installedDirectRoute() {
  return hostname().split('.')[0] === 'bobserver' && Boolean(process.getuid?.()) &&
    process.env.FO_STANDBY_TELEGRAM !== '1' && process.env.FO_ANDREA_PRO_SOCKET === undefined &&
    /^file:\/\/\/opt\/openclaw-fo\/first-officer-[0-9a-f]{64}\/round6\/runtime\/segment1\/host-release\.mjs$/.test(import.meta.url);
}

export async function readHostRelease(signal, direct = false) {
  if (hostname().split('.')[0] !== 'bobserver' || !process.getuid?.()) return;
  const started = performance.now();
  const bytes = await readFixed(catalogPath);
  const catalog = parseCatalog(bytes.toString());
  if (direct && (!installedDirectRoute() || !catalog.direct || import.meta.url !==
      'file:///opt/openclaw-fo/first-officer-' + catalog.bundle + '/round6/runtime/segment1/host-release.mjs')) return;
  const { bundle } = catalog;
  const uid = process.getuid();
  const options = { signal, timeout: 1500, killSignal: 'SIGKILL', maxBuffer: 32768,
    env: { PATH: '/usr/bin:/bin', LC_ALL: 'C', XDG_RUNTIME_DIR: '/run/user/' + uid } };
  async function state(name) {
    const { stdout } = await exec('/usr/bin/systemctl', ['--user', 'show', name,
      '--property=ActiveState,SubState,MainPID,ExecMainStartTimestampMonotonic,InvocationID,NeedDaemonReload,Result'], options);
    return Object.fromEntries(stdout.trim().split('\n').map(line => line.split('=')));
  }
  async function journal(name, ...filters) {
    const { stdout } = await exec('/usr/bin/journalctl', ['--user', '--no-pager', '-o', 'json',
      '--output-fields=MESSAGE,_BOOT_ID,_SYSTEMD_USER_UNIT,_SYSTEMD_INVOCATION_ID,_TRANSPORT,_EXE',
      '-u', name, '_TRANSPORT=stdout', ...filters], options);
    return stdout.trim().split('\n').map(line => JSON.parse(line));
  }
  async function identity() {
    const [service, health, pin, inventory, activeCatalog] = await Promise.all([
      state(unit), state(monitor),
      readFixed('/etc/systemd/user/openclaw-gateway.service.d/95-verified-first-officer.conf'),
      readFixed('/opt/openclaw-fo/first-officer-' + bundle + '/SHA256SUMS'), readFixed(catalogPath),
    ]);
    const verifier = 'ExecStartPre=/usr/bin/python3 -I -B /opt/openclaw-fo/verify-install.py ';
    const pins = pin.toString().split('\n').filter(line => line.startsWith(verifier));
    if (!activeCatalog.equals(bytes) || createHash('sha256').update(inventory).digest('hex') !== bundle ||
        pins.length !== 1 || !pins[0].startsWith(verifier + '%h/.openclaw/openclaw.json ' + bundle + ' ')) {
      throw Error('Unverified release');
    }
    return [service, health];
  }
  const before = await identity();
  const [starts, samples] = await Promise.all([
    journal(unit, '-n16', '--grep=^First Officer installation verified '),
    journal(monitor, '-n1'),
  ]);
  const matched = matchRecords(before[0], starts, before[1], samples[0], catalog);
  if (!matched || JSON.stringify(before) !== JSON.stringify(await identity())) return;
  const current = () => !signal.aborted && performance.now() - started < 5000;
  return { ...matched, isCurrent: current, async confirm() {
    return current() && JSON.stringify(before) === JSON.stringify(await identity()) && current();
  } };
}
