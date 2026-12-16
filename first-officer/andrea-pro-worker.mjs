import { Socket } from 'node:net';
import { fstatSync } from 'node:fs';
import { answerSimple, renderPrivateText } from './segment1/model-router.mjs';
import { serveOne } from './segment1/pro-socket.mjs';

async function run() {
  if (process.platform !== 'linux' || !process.getuid() || process.getuid() !== process.geteuid() ||
      process.env.FO_LOCAL_NODE !== 'bobserver' || process.env.FO_ANDREA_PRO_SOCKET !== undefined ||
      process.env.CREDENTIALS_DIRECTORY !== undefined || !fstatSync(0).isSocket()) {
    throw new Error('Worker isolation required');
  }
  const socket = new Socket({ fd: 0, readable: true, writable: true, allowHalfOpen: true });
  socket.on('error', () => socket.destroy());
  await serveOne(socket, async (task, signal) => {
    const { createRuntimeLlm } = await import('/opt/andrea-read-7f46f979/gateway/node_modules/openclaw/dist/runtime-llm.runtime.js');
    const allowed = ['openai/gpt-6-astra'];
    const authority = { allowModelOverride: true, allowedModels: allowed, allowedCompletionModels: allowed };
    const id = 'first-officer-conductor';
    const cfg = {
      agents: { defaults: { model: { primary: allowed[0], fallbacks: [] }, thinkingDefault: 'low' } },
      auth: { profiles: { 'openai:jeff-pro': { provider: 'openai', mode: 'oauth' } },
        order: { openai: ['openai:jeff-pro'] } },
      plugins: { entries: { [id]: { llm: authority } } },
    };
    const runtime = { llm: createRuntimeLlm({ getConfig: () => cfg,
      authority: { ...authority, caller: { kind: 'plugin', id } } }) };
    return task.mode === 'quick' ? answerSimple(runtime, task.prompt, signal, cfg)
      : renderPrivateText(runtime, task, signal);
  });
}

run().catch(() => { process.exitCode = 1; });
