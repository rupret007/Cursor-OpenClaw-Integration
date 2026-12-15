// One registration owns both the model and shortcut final-send queue. Capture
// the registration at setup so a later reload cannot steal in-flight turns.
const observers = new WeakMap();

export function bindDirectReceipts(api, ownerDm, trace, rememberFinal) {
  observers.set(api, (event, ctx, result) => {
    if (event.isGroup || ctx.threadId != null || !ownerDm(ctx) ||
        result?.handled !== true || typeof result.text !== 'string' || !result.text.trim()) return;
    // Never persist shortcut prompts or answers, even as a first line.
    const turn = trace.start('', 'direct');
    turn.direct = true;
    rememberFinal(turn, result.text);
  });
}

export function observeDirectReplies(api, dispatch) {
  const observe = observers.get(api);
  if (!observe) return dispatch;
  return async (event, ctx) => {
    const result = await dispatch(event, ctx);
    try {
      observe(event, ctx, result);
    } catch {
      api.logger?.warn?.('Direct Telegram receipt tracking unavailable.');
    }
    return result;
  };
}
