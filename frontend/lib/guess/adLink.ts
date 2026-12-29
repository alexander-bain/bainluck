// A visit that came from one of our paid ads (#15273). The ads' links carry
// `utm_medium=paid` or `utm_medium=paid_social`; nothing else we hand out does.
const PAID_MEDIUM = /^paid(?:[_-]|$)/i;

/** The same test as text, for the few lines that run before the site's code (`earlyTodayPack.ts`). */
export const PAID_MEDIUM_SOURCE = PAID_MEDIUM.source;

export function isPaidAdLink(params: URLSearchParams): boolean {
  return PAID_MEDIUM.test((params.get("utm_medium") ?? "").trim());
}
