// A visit that came from one of our paid ads (#15273). The ads' links carry
// `utm_medium=paid` or `utm_medium=paid_social`; nothing else we hand out does.
const PAID_MEDIUM = /^paid(?:[_-]|$)/i;

/** The same test as text, for the few lines that run before the site's code (`earlyTodayPack.ts`). */
export const PAID_MEDIUM_SOURCE = PAID_MEDIUM.source;

export function isPaidAdLink(params: URLSearchParams): boolean {
  return PAID_MEDIUM.test((params.get("utm_medium") ?? "").trim());
}

/**
 * The ad whose picture is the three AI bots and says that their scores show after card 15 (#15273).
 * Everyone who comes from it gets them, so the ad stays true. The others get them by a draw (`RIVALS_TEST`).
 */
const BOTS_AD = "rival_ai_bots";

/** Takes the ad's `utm_content`, as the day's counts keep it. */
export function adPromisesBots(content: string | null | undefined): boolean {
  return content === BOTS_AD;
}
