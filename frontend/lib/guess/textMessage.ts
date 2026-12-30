// Opening the phone's own Messages with a message already written (#15273).

/**
 * Whether a tap on an `sms:` link is safe to offer here. On an iPhone a browser that doesn't know the
 * link does nothing, and `TextAFriend` notices. Not in Instagram, where links that leave the app are
 * reported dead, and not inside an Android app's own browser, where an unknown link can put an error
 * page over the game.
 */
export function canOpenMessages(nav?: { userAgent?: string }): boolean {
  const agent = (nav ?? (typeof navigator !== "undefined" ? navigator : undefined))?.userAgent ?? "";
  if (/\binstagram\b/i.test(agent)) return false;
  if (/\biphone\b/i.test(agent)) return true;
  return /\bandroid\b/i.test(agent) && /\bmobile\b/i.test(agent) && !/;\s*wv\)|\bFB_IAB\b|\bFBAN\b/i.test(agent);
}

/** `?&body=` is the form both iPhones and Android phones read. No number: the player picks the person. */
export function messagesHref(text: string, url: string): string {
  return `sms:?&body=${encodeURIComponent(`${text}\n${url}`)}`;
}
