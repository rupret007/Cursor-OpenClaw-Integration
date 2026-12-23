// Only read the current user's local systemd manager and two fixed journal streams.
// The mapping is reviewed source metadata. Unknown releases never inherit a match.
import { execFile } from 'node:child_process';
import { readFile, lstat } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { hostname } from 'node:os';
import { promisify } from 'node:util';

const exec = promisify(execFile);
const unit = 'openclaw-gateway.service';
const monitor = 'andrea-pro-health.service';
const bundle = '48dade52d9bb75e9fab40103fded509363b63c2843ff19eb27aa443cc242579d';
const commit = '407b5211ecb035f6ddc7ce3150b4f45104e99770';
const prefix = 'First Officer installation verified ';
const previous = '8ca247adb8d92e104557082a6e6d9b926291945bc9cdf9a236b69a33c87bd020';
const id = /^[a-f0-9]{32}$/;
const timestamp = row => /^[1-9][0-9]{15}$/.test(row.__REALTIME_TIMESTAMP)
  ? Math.trunc(Number(row.__REALTIME_TIMESTAMP) / 1000) : NaN;

export function matchRecords(service, starts, monitorState, sample) {
  const [current, prior] = starts;
  if (starts.length !== 2 || !current || !prior || !sample ||
      service.ActiveState !== 'active' || service.SubState !== 'running' ||
      service.NeedDaemonReload !== 'no' || !/^[1-9][0-9]*$/.test(service.MainPID) ||
      !id.test(service.InvocationID) || service.InvocationID !== current._SYSTEMD_INVOCATION_ID ||
      !id.test(prior._SYSTEMD_INVOCATION_ID) || prior._SYSTEMD_INVOCATION_ID === service.InvocationID ||
      current.MESSAGE !== prefix + bundle || prior.MESSAGE !== prefix + previous ||
      !(timestamp(prior) < timestamp(current)) ||
      monitorState.Result !== 'success' || monitorState.ActiveState !== 'inactive' ||
      !id.test(monitorState.InvocationID) || monitorState.InvocationID !== sample._SYSTEMD_INVOCATION_ID ||
      sample._BOOT_ID !== current._BOOT_ID || !id.test(current._BOOT_ID) ||
      !(timestamp(sample) >= timestamp(current))) return;
  for (const item of [current, prior, sample]) {
    if (item._SYSTEMD_USER_UNIT !== (item === sample ? monitor : unit) ||
        item._TRANSPORT !== 'stdout' || item._EXE !== '/usr/bin/python3.14') return;
  }
  const report = JSON.parse(sample.MESSAGE);
  if (report.ok !== true || report.failed_replies !== 0 || report.unconfirmed_replies !== 0 ||
      !['active', 'consistent', 'ready', 'verified_bundle', 'private', 'profile', 'model',
        'runtime_model', 'telegram_connected', 'telegram_fresh', 'polling_started']
        .every(field => report.checks?.[field] === true)) return;
  const identity = { repo: 'rupret007/Cursor-OpenClaw-Integration',
    environment: 'bobserver/andrea', commit, bundle, activation: service.InvocationID };
  return {
    deployment: { ...identity, state: 'active', at: timestamp(current) },
    health: { ...identity, healthy: true, at: timestamp(sample) },
  };
}

async function readFixed(path) {
  const info = await lstat(path);
  if (!info.isFile() || info.uid !== 0 || (info.mode & 0o022) || info.size > 65536) throw Error('Unsafe pin');
  return readFile(path);
}

export async function readHostRelease(signal) {
  if (hostname().split('.')[0] !== 'bobserver' || !process.getuid?.()) return;
  const started = performance.now();
  const uid = process.getuid();
  const options = { signal, timeout: 1500, killSignal: 'SIGKILL', maxBuffer: 32768,
    env: { PATH: '/usr/bin:/bin', LC_ALL: 'C', XDG_RUNTIME_DIR: '/run/user/' + uid } };
  async function state(name) {
    const { stdout } = await exec('/usr/bin/systemctl', ['--user', 'show', name,
      '--property=ActiveState,SubState,MainPID,InvocationID,NeedDaemonReload,Result'], options);
    return Object.fromEntries(stdout.trim().split('\n').map(line => line.split('=')));
  }
  async function journal(name, ...filters) {
    const { stdout } = await exec('/usr/bin/journalctl', ['--user', '--no-pager', '-o', 'json',
      '-u', name, '_TRANSPORT=stdout', ...filters], options);
    return stdout.trim().split('\n').map(line => JSON.parse(line));
  }
  async function identity() {
    const [service, health, pin, inventory] = await Promise.all([
      state(unit), state(monitor),
      readFixed('/etc/systemd/user/openclaw-gateway.service.d/95-verified-first-officer.conf'),
      readFixed('/opt/openclaw-fo/first-officer-' + bundle + '/SHA256SUMS'),
    ]);
    if (createHash('sha256').update(inventory).digest('hex') !== bundle ||
        !pin.toString().split('\n').some(line => line.startsWith('ExecStartPre=/usr/bin/python3 -I -B /opt/openclaw-fo/verify-install.py ') &&
          line.split(' ').includes(bundle))) throw Error('Unverified release');
    return [service, health];
  }
  const before = await identity();
  const [starts, samples] = await Promise.all([
    journal(unit, '-n2', '--grep=^First Officer installation verified '),
    journal(monitor, '-n1'),
  ]);
  const matched = matchRecords(before[0], starts, before[1], samples[0]);
  if (!matched || JSON.stringify(before) !== JSON.stringify(await identity())) return;
  const current = () => !signal.aborted && performance.now() - started < 5000;
  return { ...matched, isCurrent: current, async confirm() {
    return current() && JSON.stringify(before) === JSON.stringify(await identity()) && current();
  } };
}
