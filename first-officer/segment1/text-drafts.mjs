import { createHash, randomBytes } from 'node:crypto';
import { normalizeContinuityId } from './continuity.mjs';

const ttl = 15 * 60_000;
const fingerprint = text => createHash('sha256').update(text).digest('hex');
const refused = 'No matching draft. Nothing was sent.';
const help = 'Use “Draft a text to Sam: I’ll be there at 6.” with a recipient and the exact text. Nothing was sent.';
const genericAssent = /^(?:yes|looks good|approve(?: it| the draft)?|send(?: it| the draft)?(?: now)?)[.!]?$/i;
const controls = /[\u0000-\u0009\u000b-\u001f\u007f\u2028-\u202e\u2066-\u2069]/;

// Recognize the command before ordinary chat, @andrea help or legacy draft handling.
// Only the command is case-insensitive. Never normalize the recipient or body.
export function textDraftRequest(input) {
  const prompt = input.trimStart().replace(/^@?andrea[ ,:]+/i, '');
  // Keep a code with appended instructions local so it fails the exact match.
  if (/^approve draft(?:$| [0-9a-f]{16})/i.test(prompt)) {
    return { kind: 'text-draft', approval: /^approve draft ([0-9a-f]{16})$/i.exec(prompt)?.[1] ?? '' };
  }
  const draft = /^(?:(?:can|could) you )?(?:please )?draft (?:a )?text( message)?\b/i.exec(prompt);
  if (!draft) return;
  const fields = prompt.slice(draft[0].length);
  // “Draft text for …” is also an ordinary writing request.
  if (!fields || /^ to\b/i.test(fields) || (draft[1] && /^ for\b/i.test(fields))) {
    return { kind: 'text-draft', fields };
  }
}

// Normalized hooks do not guarantee full Telegram provenance. Reject contrary
// evidence when present. Local review can never authorize bridge delivery.
function plainMessage(event) {
  return event.isGroup === false && !event.media?.length && !event.mediaStagingPending &&
    !event.isForwarded && !event.isEdited && !event.forwardOrigin && !event.viaBot &&
    !['edit_date', 'forward_origin', 'forward_date', 'forward_from', 'forward_sender_name',
      'forward_from_chat', 'via_bot', 'sender_chat', 'business_connection_id', 'external_reply',
      'is_automatic_forward', 'sender_business_bot', 'quote', 'reply_to_story', 'message_thread_id']
      .some(key => Object.hasOwn(event, key));
}

function privateScope(owner, ctx) {
  const matches = value => [owner, 'telegram:' + owner, 'tg:' + owner].includes(value);
  if (ctx.channelId !== 'telegram' || !matches(ctx.senderId) || !matches(ctx.conversationId) ||
      ![ctx.sessionKey, ctx.sessionId].every(value => value === undefined ||
        (typeof value === 'string' && value.trim() && value.length <= 512))) return;
  return JSON.stringify([owner, ctx.conversationId, ctx.sessionKey, ctx.sessionId]);
}

// before_dispatch forwards only Markdown text. Keep simple prose unchanged,
// and protect punctuation, indentation and blank lines from the Telegram renderer.
function literal(value, block) {
  const prose = /^\p{L}[\p{L}\p{N}\p{Extended_Pictographic} .,!?'"’—-]*$/u;
  if (value.split('\n').every(line => prose.test(line) && !/ $|\.\S/.test(line))) return value;
  let width = block ? 3 : 1;
  for (const run of value.matchAll(/`+/g)) width = Math.max(width, run[0].length + 1);
  const fence = '`'.repeat(width);
  const pad = block ? '\n' : ' ';
  return fence + pad + value + pad + fence;
}

// One in-memory review per owner registration. No message contents, contact
// lookup, delivery grant or transport survive in the pending state.
export function createTextDrafts() {
  let pending;
  let latestChange = 0;
  let latestDraftHash;
  return {
    failure: 'I couldn’t verify the draft. Nothing was sent.',
    route(request, event, ctx, owner) {
      const draft = request?.kind === 'text-draft';
      // Message IDs are comparable only inside the owner's private chat.
      if (event.isGroup !== false || !privateScope(owner, ctx)) {
        return draft ? { kind: 'text-draft', unavailable: true } : request;
      }
      // Record changes in inbound order, before asynchronous dispatch. An
      // older draft must not be revived by delayed work or a reordered update.
      const content = typeof event.content === 'string' ? event.content : '';
      const message = Number(normalizeContinuityId(ctx.messageId));
      const valid = Number.isSafeInteger(message) && message > 0;
      // Telegram edits reuse the original id. Retire the card before the
      // continuity ledger drops that id, but leave exact retries alone.
      if (message === latestChange && latestDraftHash && fingerprint(content) !== latestDraftHash) {
        latestDraftHash = undefined;
        pending = undefined;
        return { kind: 'text-draft', unavailable: true };
      }
      if (!draft && pending && genericAssent.test(content.trim())) {
        return { kind: 'text-draft', reminder: true };
      }
      if (request?.approval === undefined && (!valid || message > latestChange)) {
        if (valid) latestChange = message;
        latestDraftHash = valid && draft ? fingerprint(content) : undefined;
        pending = undefined;
      }
      if (!draft) return request;
      if (!valid || !plainMessage(event)) return { kind: 'text-draft', unavailable: true };
      // A standalone command carries the code. A Telegram reply must also
      // identify the entire original card, never a partial or edited quote.
      if (request.approval && (event.replyToId != null || event.replyToBody != null)) {
        if (typeof event.replyToBody !== 'string' || fingerprint(event.replyToBody) !== pending?.cardHash) {
          return { kind: 'text-draft', approval: '' };
        }
      }
      return { ...request, message };
    },
    run(request, { owner, ctx }) {
      const scope = privateScope(owner, ctx);
      const { message } = request;
      if (request.unavailable || !scope) {
        return { text: 'Use a plain message in your private Telegram chat. Nothing was sent.' };
      }
      const now = Date.now();
      if (request.reminder || request.approval !== undefined) {
        const card = pending;
        if (!card || card.scope !== scope) return { text: refused };
        if (!request.reminder && (message <= card.message || card.code !== request.approval)) {
          return { text: refused };
        }
        if (now < card.created || now - card.created >= ttl) {
          pending = undefined;
          return { text: 'That draft expired. Request a new draft. Nothing was sent.' };
        }
        if (request.reminder) {
          return { text: 'Draft only. Nothing was sent. To approve the wording, copy the approval command from the card.' };
        }
        pending = undefined;
        return { text: `Draft only. You approved draft ${card.code}. Nothing was sent.` };
      }

      if (message !== latestChange || !latestDraftHash) return { text: refused };
      const match = /^ (?:to|for) ([^:\n]+): ?([\s\S]+)$/i.exec(request.fields);
      if (!match || controls.test(request.fields)) return { text: help };
      const [, recipient, text] = match;
      if (!recipient.trim() || recipient !== recipient.trim() || !text.trim() ||
          Buffer.byteLength(recipient) > 256 || Buffer.byteLength(text) > 2800) return { text: help };

      // Bind the code to the exact displayed pair and distinguish even identical re-drafts.
      const code = createHash('sha256').update(randomBytes(16))
        .update(JSON.stringify([recipient, text])).digest('hex').slice(0, 16);
      const card = (to, body) => `Draft only. Nothing was sent.\nTo: ${to}\n\n${body}\n\n` +
        `To approve within 15 minutes, reply “Approve draft ${code}”.`;
      const visible = card(recipient, text);
      const markdown = card(literal(recipient, false), literal(text, true));
      // OpenClaw budgets 4000 characters per chunk including escaped HTML and tags.
      const escaped = visible.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
      if (markdown.length > 4000 || escaped.length + '<code></code><pre><code></code></pre>'.length > 4000) {
        return { text: 'Please request a shorter draft so it fits on one card. Nothing was sent.' };
      }
      // Telegram quotes the visible text, without the Markdown delimiters.
      pending = { scope, message, created: now, code, cardHash: fingerprint(visible) };
      return { text: markdown };
    },
  };
}
