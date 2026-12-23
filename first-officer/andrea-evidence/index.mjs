import { defineToolPlugin } from 'openclaw/plugin-sdk/tool-plugin';
import { createEvidenceTool, definition } from './evidence.mjs';

export default defineToolPlugin({
  id: 'andrea-evidence',
  name: 'Andrea evidence',
  description: 'Read-only Integration project evidence for the private Telegram owner.',
  configSchema: {
    type: 'object', additionalProperties: false,
    properties: { enabled: { type: 'boolean', default: false }, verifiedReleases: { type: 'boolean', default: false } },
  },
  tools: tool => [tool({
    ...definition,
    factory: ({ api, toolContext }) => createEvidenceTool(api, toolContext),
  })],
});
