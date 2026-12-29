import { isQuoteStreamStatus } from "./eventQuoteStream";
/**
 * What an OPEN event page still refetches while the push stream is healthy, and
 * what a pushed frame is allowed to overwrite when it lands.
 *
 * Both were inline in `app/events/[id]/page.tsx`. They are here because they are
 * the two halves of one question — *does a value that is not in the frame ever
 * reach a page somebody left open?* — and because that question is answerable
 * without a DOM, which is the only way it gets a test in this repo (no jsdom, no
 * React Testing Library).
 *
 * ═══ THE BUG THAT MOVED THEM (CERT-1994) ═══
 *
 * live/034 S2 shipped SSE push for live events: while the stream delivers,
 * `refreshInterval` is **0** and polling stops entirely. That is right for the
 * probability, which the frame carries.
 *
 * It is wrong for everything the frame does NOT carry. The frame holds one
 * probability, one source and one stamp; the cache update spreads `...prev` for
 * the rest. So on a page left open, every other field is frozen at the moment it
 * was first fetched: the score, the status — and the tennis games line and its
 * `observed_at`, which is what made this visible.
 *
 * The freshness chip (#3242) turned that freeze into a false statement. The
 * server re-confirms the games line against ESPN every ~10 minutes; the page
 * never heard, so the chip counted up from a stamp nobody had refreshed and said
 * `Stale · 40m ago` about a number the server had re-confirmed a minute earlier.
 * A worse failure than the one the chip exists to prevent, because it is the
 * honesty mechanism itself lying.
 */

import { compareFoldRevision, frameFoldOrder, parseFoldRevision } from "./foldRevision";
import { readSourceSnapshot } from "./sourceSnapshot";
import { PROBABILITY_SOURCE_KEYS } from "./confidence";
import { shouldSyncStoryOnLiveFrame, syncStoryWithLivePrice } from "./storyComposerModules";

/**
 * How often an open event page revalidates, given what the stream is doing.
 *
 * `connected` no longer means "never" — it means SLOWLY. The push ship stands:
 * the probability still arrives in ~2s instead of waiting up to 32s, and that
 * was always the point. What changes is that the rest of the payload is
 * reconciled on a bounded background poll instead of never.
 *
 * ═══ WHY 120s AND NOT A TASTE ═══
 *
 * It is derived from the chip it has to keep honest, not chosen. `FreshnessChip`
 * calls a stamp stale past `STALE_MS` (5 min). If the page can go longer than
 * that without refetching, then a page-induced staleness is indistinguishable on
 * screen from a real one, and the chip stops meaning "the data is old" and starts
 * meaning "one of two different things is old". So the interval must sit
 * comfortably under the stale threshold; `SCHEDULED_REFRESH_INTERVAL` (120s)
 * already does, at 2.5x headroom, and reusing it beats inventing a fourth
 * cadence constant. `pushedRefreshIntervalIsHonest` pins that relationship so it
 * cannot be broken by editing either number alone.
 *
 * ═══ BUT 120s IS THE CHIP'S TOLERANCE, NOT THE CLOCK'S (#4889) ═══
 *
 * A LIVE page prints a game clock and period from this payload, and the frame
 * carries neither. While the stream delivered, the clock was re-read every 120s,
 * and the play strip beside it is drawn from `/history`, which keeps its 32s
 * poll. Production, Navy at Air Force (15319770, 2026-10-03 17:06Z): the header
 * read `8:14 - 2nd Quarter` over a strip reading `6:56 - 2nd Quarter`, and the
 * server had been serving 6:56 on this very endpoint since before 17:06:28Z.
 * Two clocks on one screen, 78 game-seconds apart.
 *
 * So a live page keeps the live cadence whether or not the stream delivers —
 * the same 32s every sibling key on the page already polls at. Native made the
 * same call (#9268: detail re-read every 30s between its slow full reads). The
 * stream still delivers the probability in ~2s; only the wait for everything
 * else shrinks. Every non-live status was already 120s either way, so the
 * stream's state no longer changes the answer and is no longer an input.
 */
export function eventRefreshInterval(
  status: string | null | undefined,
  intervals: { live: number; scheduled: number },
): number {
  return status === "live" ? intervals.live : intervals.scheduled;
}

/**
 * The same cadence rule, as ONE callback whose identity never changes (#7621).
 *
 * ═══ WHY IDENTITY IS A CORRECTNESS PROPERTY HERE, NOT A PERFORMANCE ONE ═══
 *
 * `eventRefreshInterval` above was passed to swr as an inline arrow:
 *
 *     refreshInterval: (data) => eventRefreshInterval(data?.status, …)
 *
 * which is a NEW function on every render. swr@2.4.1's polling effect,
 * verbatim from `dist/index/index.js`:
 *
 *     useIsomorphicLayoutEffect(() => {
 *       let timer;
 *       function next() {
 *         const interval = isFunction(refreshInterval) ? refreshInterval(getCache().data) : refreshInterval;
 *         if (interval && timer !== -1) timer = setTimeout(execute, interval);
 *       }
 *       …
 *       next();
 *       return () => { if (timer) { clearTimeout(timer); timer = -1; } };
 *     }, [refreshInterval, refreshWhenHidden, refreshWhenOffline, key]);
 *
 * `refreshInterval` is IN THE DEPENDENCY ARRAY and the cleanup CLEARS THE
 * TIMER. So a fresh function identity per render tears the pending timeout down
 * and starts a new one from zero on every render. The event page re-renders
 * about once a second — its countdown ring is a 100ms `setInterval` whose
 * `setCountdown` value changes each second — so a 120,000ms timer was being
 * destroyed and recreated roughly 120 times before it could ever fire.
 *
 * ═══ WHAT THAT COST A READER (the measurement, not the theory) ═══
 *
 * Cowboys–Commanders, production, 2026-09-20, one page held open 480s at 390px,
 * `document.visibilityState === "visible"`, `hasFocus: true`
 * (`tools/quiet-stall-poll-7621.mjs`):
 *
 *     /api/events/14781697/history        30 requests   every ~32s
 *     /api/events/14781697/game-markets   26 requests   every ~32s
 *     /api/feed                            9 requests   every ~60s
 *     /api/events/14781697                 3 requests   t=1, 285, 398
 *     /api/events/14781697/stream          3 opens      t=1, 290, 403
 *
 * Every sibling key on the same page polled perfectly — they pass NUMERIC
 * literals, whose identity is stable. The one key that did not is the one key
 * priced by a function, and its three fetches line up with the three stream
 * reconnects, not with any cadence: the only thing refetching the event payload
 * was the disconnect handler. That is why ux/1399 watched an NFL page read
 * "No result reported · last score 19-23" thirteen minutes after the whistle
 * while a fresh load of the same url in the same minute rendered Final.
 *
 * It is also the missing half of #4861. That issue shipped a detector for this
 * exact silence (`eventFeedIsStalled`) and wired it to withdraw the LIVE badge
 * and the countdown ring. Detection without recovery: the page correctly stopped
 * PROMISING an update it was structurally incapable of making.
 *
 * ═══ WHY IT CLOSES OVER NOTHING ═══
 *
 * A stable identity is only SAFE if the callback has nothing reactive to close
 * over — otherwise stability is just a stale closure wearing a fix's clothes.
 * It has nothing: `status` arrives as the argument (swr calls it with the key's
 * current cache data) and the two cadences are module constants. Until #4889
 * it also read the stream's liveness through a caller-held ref; the cadence no
 * longer depends on the stream (see `eventRefreshInterval`), so the ref went.
 *
 * ═══ NO READ YET IS PRICED AT THE LIVE CADENCE (#4889) ═══
 *
 * swr prices the FIRST timer once, when the polling effect mounts — before the
 * page's first read has landed, so with `data` undefined — and never re-prices
 * it until it fires. Priced as "not live", a live page's first re-read came
 * 120s after open: the shopper's whole walk on 15319770 (open 17:04:47Z, left
 * 17:06:43Z) sat inside that one timer, so the clock never moved once. An
 * unknown is therefore priced at the shorter cadence; a non-live page pays one
 * extra read 32s after open, and that read re-prices it to 120s. A read that
 * landed without a `status` is not unknown — it gets the non-live answer.
 *
 * Built by a factory rather than written inline so the property is testable in
 * a `testEnvironment: 'node'` suite with no DOM: a test can hold ONE reference
 * and assert both that the reference never changes and that its answers still
 * track the status swr hands it.
 */
export function makeEventRefreshInterval(
  intervals: { live: number; scheduled: number },
): (data?: { status?: string | null } | null) => number {
  return (data) =>
    data == null ? intervals.live : eventRefreshInterval(data.status, intervals);
}

/** True while the pushed-page poll cannot itself cause a false `Stale`. */
export function pushedRefreshIntervalIsHonest(
  pushedInterval: number,
  staleMs: number,
): boolean {
  return pushedInterval > 0 && pushedInterval < staleMs;
}

/**
 * How many of the page's own poll intervals may pass with nothing landing
 * before the header stops promising an update.
 *
 * Two, and it is derived rather than chosen: one missed interval is the
 * ordinary shape of a slow response or a single dropped request, and calling
 * that "stalled" would flicker the header on a healthy page. Two consecutive
 * intervals cannot happen while the poll is working.
 */
export const STALLED_POLL_INTERVALS = 2;

/**
 * Is the open page still being fed the payload it is claiming to show live?
 *
 * ═══ THE BUG (#4861) ═══
 *
 * #5016 established that a failed refresh must not take the page away — SWR
 * keeps `data` when a revalidation fails, and the reader should keep the last
 * good page. This is the other half of that sentence: a page we keep must stop
 * SAYING it is live.
 *
 * Measured on the SF@LAR opener, 2026-09-10, on a tab opened at 6:36pm PT and
 * never touched. From halftime onward the event payload stopped landing, and
 * eleven minutes AFTER the final whistle the header still read
 * `LIVE · Next update: 11` over `48% – 52%`, on a game that had ended 7–27.
 * The server was not at fault: it served `status: completed` and a settled hero
 * throughout, and a fresh load of the same url in the same minute rendered
 * Final correctly.
 *
 * What made it look alive is that the page's OTHER fetches were still landing.
 * The hero's score comes from `historyData` (`lastChartPoint`), not from the
 * event, so the score advanced 7–10 → 7–27 beside a probability frozen at the
 * halftime value. A reader has no way to tell those two apart, and the header
 * actively told them the opposite: a countdown ring driven by a `setInterval`
 * that ticks whether or not anything arrives.
 *
 * ═══ WHY THE ERROR ALONE IS NOT ENOUGH ═══
 *
 * `hasError` catches the loud case (a 429, a refused fetch) the moment it
 * happens. It does not catch the quiet one — a poll whose timer a mobile
 * browser suspended when the tab stopped being frontmost, which is what an iPad
 * left on a page through the end of a game is, and which produces no error at
 * all because no request was ever made. Only the silence itself sees that, so
 * both are asked and either is enough.
 *
 * The caller keeps polling either way. This decides what the header may
 * PROMISE, never whether to try again — and it clears itself the moment
 * anything lands, because `msSinceLastLanding` resets on success.
 */
export function eventFeedIsStalled(args: {
  hasError: boolean;
  msSinceLastLanding: number;
  refreshInterval: number;
}): boolean {
  const { hasError, msSinceLastLanding, refreshInterval } = args;
  if (hasError) return true;
  // A non-positive interval means the caller is not polling on a clock at all,
  // so silence proves nothing about it and this must not invent a verdict.
  if (!(refreshInterval > 0)) return false;
  return msSinceLastLanding > STALLED_POLL_INTERVALS * refreshInterval;
}

/**
 * How old the blend may be before the page stops calling itself live (#5459).
 *
 * NOT a new number. It is the server's own floor in
 * `_pinned_live_probability` — a pinned verdict needs the probability to have
 * held across ≥5 observations spanning **≥60 minutes** measured from kickoff —
 * reused rather than re-chosen, so the two halves of this pair cannot drift into
 * disagreeing about how long is too long. That is the argument
 * `STALE_AFTER_S_BY_FACT` makes inside `LiveAgeStamp`, one module outward.
 *
 * It is deliberately an order of magnitude past the badge's own stale boundary
 * (120s for a price). The badge greying at two minutes is a whisper on a healthy
 * page mid-poll; withdrawing the LIVE pill there would flicker it off and on
 * every poll cycle on every healthy game in the app. Removing a word needs a
 * bound nothing ordinary can reach, and an NFL game on a two-minute beat never
 * comes within thirty times of this one.
 */
export const LIVE_CLAIM_MAX_BLEND_AGE_MS = 60 * 60 * 1000;

/**
 * Is this page's LIVE claim backed by anything? (#5459, consumer half of #5077)
 *
 * ═══ WHAT THE READER SAW ═══
 *
 * Jeanjean v Liu, production, 2026-09-12 03:26Z
 * (`artifacts/ux-1204/BEFORE-15310172-390-top.png`). A **LIVE** chip, a **20s**
 * refresh ticker beside it, a second **20s** beside "Win Probability" — and two
 * centimetres above all three, the page's own age badge reading a grey
 * `146m ago`. Hero 1% – 99%, no score anywhere, chart dead flat at 1% for three
 * hours. The match was long over and Liu had won; 1%/99% is the settled-market
 * signature (bid 0.00 / ask 1.00 on every rung), not a forecast.
 *
 * The page already contained its own refutation. `LiveAgeStamp` had computed
 * that the number was two and a half hours old and had greyed itself and dropped
 * the word "live" accordingly, while the element beside it promised a fresh one
 * in twenty seconds. That is the #4469/#5069 lesson — *a second copy of the
 * comparison is how a dot and its caption come to disagree* — reaching one more
 * element outward, and it is why this is one predicate and not three JSX
 * conditions.
 *
 * ═══ TWO DISQUALIFIERS, BECAUSE THEY SEE DIFFERENT ROWS ═══
 *
 * `pinned` is the server's verdict and is the authoritative one: it is the only
 * thing that can see a value the polls keep rewriting UNCHANGED, where the stamp
 * is genuinely fresh and no age rule could ever fire. It is also rare — live/162
 * measured the shipped rule firing on **2–3 of the 39** rows in #5077's target
 * shape, because 28 of them have no probability series in the window at all.
 *
 * `blendAgeMs` is this page's own reading and covers most of the rest: a blend
 * an hour old cannot back a twenty-second promise, whatever the server managed
 * to work out. Alex's MiLB specimen (15310413, `234m ago` under a 20s ticker) is
 * one of the 24 rows #5469 says the backend rule currently cannot reach, and is
 * the argument these are complementary rather than redundant.
 *
 * Neither is a claim about the MATCH — we are not asserting it ended. It is a
 * claim about our own number, which is the only thing we are entitled to speak
 * about. Under standing notice 34 the remedy is to stop making the claim, not to
 * explain on the page why it was withdrawn.
 *
 * An absent or unparseable stamp is NOT unbacked. "We cannot say how old this
 * is" and "this is old" are different claims, and only the second earns the
 * removal of a word — the same rule `heroStampIsStale` is written to.
 *
 * Pure and exported because a Next.js page may not carry named exports, so this
 * is the only seam a guard can hold.
 */
export function liveClaimIsUnbacked(args: {
  /** `Event.live_probability_pinned` — present ONLY when the server says so. */
  pinned: unknown;
  /**
   * Age of the freshest write across the blend's sources, in ms. `null` when
   * nothing on the page is stamped.
   *
   * The BLEND's age (`freshestSourceStamp`, a max across sources) and not the
   * glance's (`heroStamp`, a min across facts) — deliberately the same input
   * #5069's caption reads, because both are claims about the number rather than
   * about the whole hero. Using the glance here would strip "LIVE" off a
   * ten-second-old probability whenever a score on a ten-minute beat happened to
   * be the older fact.
   */
  blendAgeMs: number | null;
  maxBlendAgeMs?: number;
}): boolean {
  const { pinned, blendAgeMs } = args;
  if (pinned) return true;
  if (blendAgeMs === null || !Number.isFinite(blendAgeMs)) return false;
  return blendAgeMs > (args.maxBlendAgeMs ?? LIVE_CLAIM_MAX_BLEND_AGE_MS);
}

/**
 * The EVENT PAGE's answer to the same question — the one the hero, the phase
 * badge, the age stamp and the refresh ring all read. (#5885)
 *
 * ═══ WHY IT IS NOT `liveClaimIsUnbacked` ═══
 *
 * A claim of liveness cannot be unbacked on a page that has not made one. The
 * predicate above is keyed on the blend alone and must stay that way — it is a
 * statement about our number's age and nothing else — but the page composes it
 * with `hasNoReportedResult` into `isSuspended`, and a bare age rule reaching
 * that disjunct put the suspended badge on a game that had not kicked off.
 *
 * Measured on production 2026-09-13 10:09Z, /events/14780147: `status
 * "scheduled"`, kickoff 20:25Z — ten hours away — sources at 08:52:40Z,
 * 09:06:12Z and 09:08:03Z, so a 61-minute blend, so "No result reported" over a
 * hero that had read "Starts in 10h 34m" twenty minutes before. It also deleted
 * `Projected final: 28 – 19`, which the same flag gates under #5257.
 *
 * `LIVE_CLAIM_MAX_BLEND_AGE_MS` is not wrong; it was being asked the wrong
 * question. Its own reasoning is about a live game on a two-minute beat. A
 * pregame market is polled slowly by design, so an hour-old blend hours before
 * kickoff is the ordinary state of a healthy page.
 */
export function pageLiveClaimIsUnbacked(args: {
  /** `commence_time` is in the past. The page already computes this. */
  hasStarted: boolean;
  pinned: unknown;
  blendAgeMs: number | null;
  maxBlendAgeMs?: number;
}): boolean {
  if (!args.hasStarted) return false;
  return liveClaimIsUnbacked(args);
}

export interface LiveFrame {
  p: number;
  source: string;
  source_value?: number | null;
  updated_at: string;
  /** #9051: the written row's revision — see `lib/foldRevision.ts`. */
  rev?: Record<string, number> | null;
  status?: string | null;
  /** #10090: the frame's event and its optional same-commit source map (`lib/sourceSnapshot.ts`). */
  event_id?: number;
  source_snapshot?: unknown;
}

/**
 * A pushed frame applied to whatever the cache currently holds.
 *
 * The spread is the important part and it runs in this order on purpose: `prev`
 * first, then only the fields the frame actually speaks for. A frame knows one
 * probability. It must never be able to reinstate an older copy of anything
 * else — so when the background poll above lands a newer games line, the next
 * frame carries it forward rather than reverting it.
 */
type HeldHero = {
  status?: string;
  hero_probability_source?: string;
  hero_probability?: number | null;
  hero_probability_observed_at?: string | null;
  blend_fold_revision?: unknown;
};

function holdsLiveBlend(held: HeldHero): boolean {
  return isQuoteStreamStatus(held.status) && held.hero_probability_source === "blend" &&
    typeof held.hero_probability === "number" && Number.isFinite(held.hero_probability);
}

type FoldedQuote = {
  event_id: number;
  hero_probability: number | null;
  hero_probability_away: number | null;
  hero_probability_source: string | null;
  hero_probability_observed_at: string | null;
  blend_fold_revision: Record<string, number>;
  win_probability_sources: Record<string, Record<string, unknown>>;
  hero_sportsbook_count: number | null;
  status: string | null;
  sport: string | null;
  hero_settled_result: string | null;
};

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function nullableProbability(value: unknown): boolean {
  return value === null || (typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1);
}

function readFoldedQuote(value: unknown, eventId: number): FoldedQuote | null {
  if (!record(value) || value.event_id !== eventId || !Number.isSafeInteger(value.event_id) ||
      !nullableProbability(value.hero_probability) || !nullableProbability(value.hero_probability_away) ||
      !parseFoldRevision(value.blend_fold_revision) || !record(value.win_probability_sources)) return null;
  for (const key of ["hero_probability_source", "status", "sport", "hero_settled_result"]) {
    if (value[key] !== null && typeof value[key] !== "string") return null;
  }
  const clock = value.hero_probability_observed_at;
  if (clock !== null && (typeof clock !== "string" || !Number.isFinite(Date.parse(clock)))) return null;
  const count = value.hero_sportsbook_count;
  if (count !== null && (typeof count !== "number" || !Number.isSafeInteger(count) || count < 0)) return null;
  for (const [key, source] of Object.entries(value.win_probability_sources)) {
    if (!record(source) || typeof source.value !== "number" ||
        ["display_name", "type", "color"].some(field => typeof source[field] !== "string")) return null;
    // The public rail deliberately carries the sportsbook count as numeric
    // metadata; it is not a probability source.
    if (key === "betting_book_count") {
      if (!Number.isSafeInteger(source.value) || source.value < 0) return null;
    } else if (!nullableProbability(source.value)) return null;
  }
  const quote = value as FoldedQuote;
  // Copy only the declared fields; an additive payload must not overwrite
  // unrelated detail (scores, game clocks, or event identity).
  return {
    event_id: quote.event_id,
    hero_probability: quote.hero_probability,
    hero_probability_away: quote.hero_probability_away,
    hero_probability_source: quote.hero_probability_source,
    hero_probability_observed_at: quote.hero_probability_observed_at,
    blend_fold_revision: quote.blend_fold_revision,
    win_probability_sources: quote.win_probability_sources,
    hero_sportsbook_count: quote.hero_sportsbook_count,
    status: quote.status,
    sport: quote.sport,
    hero_settled_result: quote.hero_settled_result,
  };
}

/** An explicit server fold can replace a held blend without a detail read.
 * Raw row prices still go through the legacy refusal/refetch path. The full
 * vector dates the whole quote, including source removals and an older clock.
 * Opening/phase transitions and incomparable membership keep the paired read.
 */
export function adoptFoldedQuote<T>(
  prev: T | undefined,
  frame: { event_id: number; status?: string | null; folded_quote?: unknown; folded_quote_pending?: boolean },
  eventId: number,
): { handled: boolean; next: T | undefined } {
  const fallback = { handled: false, next: prev };
  if (!prev || frame.event_id !== eventId) return fallback;
  const held = prev as HeldHero & { id?: number; sport?: string; completed_at?: string | null };
  if (held.id !== eventId || held.completed_at || !holdsLiveBlend(held)) return fallback;
  const heldRevision = parseFoldRevision(held.blend_fold_revision);
  if (!heldRevision) return fallback;
  // Only the raw promise can defer the read. The bounded producer always
  // follows it with object/null; explicit null must reach the legacy fallback.
  if (frame.folded_quote_pending === true && !("folded_quote" in frame) &&
      (frame.status === undefined || frame.status === held.status) && Object.keys(heldRevision).length > 1) {
    return { handled: true, next: prev };
  }
  const quote = readFoldedQuote(frame.folded_quote, eventId);
  if (!quote ||
      quote.hero_probability_source !== "blend" || quote.hero_probability === null ||
      quote.status !== held.status || quote.sport !== held.sport) return fallback;
  const order = compareFoldRevision(quote.blend_fold_revision, heldRevision);
  if (order === "incomparable") return fallback;
  if (order !== "newer") return { handled: true, next: prev };
  const { event_id: target, ...fields } = quote;
  // Keep unrelated score/clock/detail data, but replace the complete public
  // rail. Never derive away, invent an observation stamp, or retain a removed
  // source from the previous snapshot.
  void target;
  const shouldSync = shouldSyncStoryOnLiveFrame(
    prev as Record<string, unknown>,
    quote.hero_probability,
    quote.hero_probability_observed_at ?? "",
  );
  const storySync = shouldSync
    ? syncStoryWithLivePrice(
        { ...(prev as Record<string, unknown>), hero_probability_source: quote.hero_probability_source },
        quote.hero_probability,
        quote.hero_probability_observed_at ?? "",
      )
    : {};
  return { handled: true, next: { ...prev, ...fields, ...storySync } as T };
}

/**
 * #9051: true when the held live blend refuses `frame` because the two cannot
 * be ordered — above all a FOLDED hero (canonical + twins), which no raw-row
 * frame computed, and a frame with no vector on a versioned hero. The frame
 * still says the blend moved, so the page refetches the paired detail instead
 * of waiting out a stream-connected poll.
 */
export function frameInvalidatesFoldedBlend(held: unknown, frame: Pick<LiveFrame, "rev" | "status"> & { p?: number | null }): boolean {
  if (!held) return false;
  const hero = held as HeldHero;
  if (!isQuoteStreamStatus(hero.status)) return false;
  if (frame.p === null || (frame.status && frame.status !== hero.status) ||
      !holdsLiveBlend(hero)) return true;
  return holdsLiveBlend(hero) && frameFoldOrder(hero.blend_fold_revision, frame.rev) === "incomparable";
}

export function applyLiveFrame<T>(prev: T | undefined, frame: LiveFrame): T | undefined {
  return applyLiveFrameRail(prev, frame).next;
}

/**
 * `applyLiveFrame`, also saying whether the write replaced the rail with the
 * frame's `source_snapshot` (#10090) rather than merging its one source.
 */
export function applyLiveFrameRail<T>(
  prev: T | undefined, frame: LiveFrame,
): { next: T | undefined; snapshotRail: boolean; sourceAdded?: boolean } {
  const refused = { next: prev, snapshotRail: false };
  if (!prev) return refused;
  // #10090: a valid snapshot with no real source says this `p` is the
  // producer's fallback (opening or ESPN), not a blend: no hero, clock or rail.
  const snapshot = readSourceSnapshot(frame);
  if (snapshot.state === "valid" && !snapshot.priced) return refused;
  // #8749: history or detail can reach this cache before an older SSE frame.
  // Arrival order is not observation order. Keep the newer paired value/clock
  // and its source metadata; the transport still records the frame separately.
  const current = prev as HeldHero;
  if (!isQuoteStreamStatus(current.status) ||
      (current.hero_probability_source !== undefined && current.hero_probability_source !== "blend") ||
      (frame.status && frame.status !== current.status) ||
      !Number.isFinite(frame.p) || frame.p < 0 || frame.p > 1) return refused;
  const currentAt = Date.parse(current.hero_probability_observed_at ?? "");
  const frameAt = Date.parse(frame.updated_at);
  const liveBlend = holdsLiveBlend(current);
  // #9051: when the held blend carries its fold revision, commit order decides,
  // not a clock: a frame from before a source removal still folds the removed
  // source into its `p` (and would recreate its entry below), and a frame on a
  // FOLDED hero is a raw-row value that hero never was. Only a strictly newer
  // write to the one row the hero reads lands; a frame with no vector cannot be
  // ordered against a held one. No held vector: the clocks decide.
  const foldOrder = liveBlend ? frameFoldOrder(current.blend_fold_revision, frame.rev) : null;
  if (foldOrder !== null && foldOrder !== "newer") return refused;
  if (foldOrder === null && liveBlend && Number.isFinite(currentAt) && Number.isFinite(frameAt) &&
      frameAt < currentAt) {
    return refused;
  }
  // The revision travels with the value it dates: the applied frame's own, or
  // none. Never the held one — that dated the value this frame replaces.
  const revision = parseFoldRevision(frame.rev);
  const heldRevision = parseFoldRevision(current.blend_fold_revision);
  // A source entry carries display metadata (`display_name`, `type`, `color`)
  // that a frame cannot know, so the merge is structural and the type is
  // asserted at this one boundary — the same escape the inline version made
  // with `as never`, named instead of scattered. What actually guarantees the
  // spread preserves everything else is the behavioural test, not this cast.
  const sources = ((prev as { win_probability_sources?: Record<string, Record<string, unknown>> })
    .win_probability_sources ?? {}) as Record<string, Record<string, unknown>>;
  const existing = sources[frame.source] ?? {};
  // #10090: a strictly newer write to the one row the held blend reads, whose
  // snapshot is that write's complete map, replaces the rail WHOLE — a
  // withdrawn source leaves with the price that no longer folds it, and every
  // entry's metadata (price_evidence included) is the snapshot's, never a held
  // stamp kept because a value looks the same. Singleton only: a folded hero
  // never orders a raw frame as newer, and a refused snapshot is legacy.
  const snapshotRail = snapshot.state === "valid" && foldOrder === "newer" &&
    (prev as { id?: unknown }).id === frame.event_id;
  const shouldSync = shouldSyncStoryOnLiveFrame(
    prev as Record<string, unknown>,
    frame.p,
    frame.updated_at,
  );
  const storySync = shouldSync
    ? syncStoryWithLivePrice(prev as Record<string, unknown>, frame.p, frame.updated_at)
    : {};
  const next = {
    ...prev,
    // `resolveProbability` reads `hero_probability` first on the live branch, so
    // this is the number the hero actually renders.
    hero_probability: frame.p,
    hero_probability_away: 1 - frame.p,
    // #8749: the frame's blend is dated by the write that produced it — the
    // detail payload's clock belonged to the value this replaces.
    hero_probability_observed_at: frame.updated_at,
    // #9051: the held blend is now this write's; keep its revision with it.
    ...(revision || heldRevision ? { blend_fold_revision: revision ?? undefined } : {}),
    ...storySync,
    win_probability_sources: snapshotRail ? { ...snapshot.sources } : {
      ...sources,
      [frame.source]: {
        ...existing,
        value: frame.source_value ?? frame.p,
        updated_at: frame.updated_at,
      },
    },
  } as unknown as T;
  // A valid adopted membership change can reveal a source with no served
  // history yet. It authorizes a fresh history read, never a synthetic series.
  const sourceAdded = snapshotRail && Object.keys(snapshot.sources).some(
    key => key !== "final_result" && PROBABILITY_SOURCE_KEYS.has(key) && !(key in sources),
  );
  return { next, snapshotRail, ...(sourceAdded ? { sourceAdded: true } : {}) };
}
