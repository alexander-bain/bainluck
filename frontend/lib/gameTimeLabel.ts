/**
 * UX-P045 — the single home for "when did this finished game finish", widened by
 * UX-P049 to "when did/does this Discover card's thing happen".
 *
 * THE DRIFT THIS REPLACES. Three surfaces independently answered this question,
 * and the one that mattered most answered it worst:
 *
 *   - `components/FeedCard.tsx`  — a module-private `formatFinishedDate`,
 *     documented "Format a finished game's date for staleness context".
 *     Correct, and unreachable: never exported.
 *   - `components/EventCard.tsx` — its own inline `finishedDateStr`, a compact
 *     month/day with no relative-day wording.
 *   - `components/discover/EventCard.tsx` — nothing at all. Every settled game
 *     collapsed to the bare string "Final", so a game that ended 20 minutes ago
 *     and one that ended 19 hours ago rendered identically. Discover is the
 *     DEFAULT LANDING PAGE; measured 2026-08-10 07:04 PT, 15 of 15 event cards
 *     were finished games and 14 of them were over 12 hours old.
 *
 * This module does NOT unify the two existing visual formats — that would be an
 * unmeasured restyle of two surfaces to fix a defect on a third. It unifies the
 * part that is genuinely one rule (the impossible-state guard and the
 * calendar-day classification) and offers each surface its existing style.
 *
 * PURE: no I/O, no ambient clock. `now` is always injectable so tests never race
 * a date boundary (gotcha #44). The one import is a pure declaration table
 * (`sportVocab`, #6684) and keeps that property; this module must not acquire a
 * dependency that reads a clock, a network or a store.
 */
import { sportVocab } from "@/lib/marketMapUtils";
import { withReaderZone } from "@/lib/readerClock";

/** How the finished-game label reads. Both styles share the guard below. */
export type FinishedLabelStyle =
  /** "Today 1:10 PM" / "Yesterday 1:10 PM" / "Sat, Aug 9" — FeedCard + Discover. */
  | "relative"
  /** "Aug 9" (with year when it differs) — the compact EventCard chip. */
  | "compact";

/**
 * L2-112 Item 2 / gotcha #14 — a FINAL game can never be in the future.
 *
 * `commence_time` sometimes holds a Kalshi close/resolution timestamp rather than
 * a game start, which really can be a future instant on an already-settled event.
 * Rendering that date beside a "Final" badge states an impossible thing, so every
 * caller drops the date entirely rather than printing it.
 *
 * This guard previously existed as two separate copies of the same comment and
 * the same comparison. It now has one home; a fourth surface cannot forget it.
 */
export function isImpossibleFutureFinal(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
): boolean {
  if (!commenceTime) return false;
  const t = new Date(commenceTime).getTime();
  if (Number.isNaN(t)) return false;
  return t > now;
}

/**
 * ux/1053 — HOW MANY LOCAL CALENDAR DAYS AGO A SETTLED GAME FINISHED.
 *
 * `0` = today, `1` = yesterday, `2+` = older. `null` means "this card has no
 * trustworthy finish date", and it is returned for exactly the three cases
 * `formatFinishedGameLabel` returns `""` for — absent, unparseable, and the
 * gotcha #14 impossible future final. That coupling is the point: a card whose
 * date cannot be printed must not be sorted into a section headed by a day
 * either, and two answers to "when did this finish" is how the label and the
 * bucket would come to disagree on one card.
 *
 * Subtracts local midnights rather than raw instants, so a 23- or 25-hour DST
 * day still classifies as one day. Pure, with `now` injectable (gotcha #44).
 */
export function finishedDayOffset(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
): number | null {
  if (!commenceTime) return null;
  const game = new Date(commenceTime);
  if (Number.isNaN(game.getTime())) return null;
  if (isImpossibleFutureFinal(commenceTime, now)) return null;
  const MS_PER_DAY = 24 * 60 * 60 * 1000;
  return Math.round(
    (localMidnight(new Date(now)) - localMidnight(game)) / MS_PER_DAY,
  );
}

function localMidnight(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

/** True when two instants fall on the same local calendar day. */
function sameCalendarDay(a: Date, b: Date): boolean {
  return (
    a.getDate() === b.getDate() &&
    a.getMonth() === b.getMonth() &&
    a.getFullYear() === b.getFullYear()
  );
}

/**
 * The label a settled game shows so the reader can tell WHEN it finished.
 *
 * Returns "" — meaning "render no date" — for a missing/unparseable time and for
 * the impossible future-dated final. "" is a deliberate render instruction, not a
 * failure: the caller shows its "Final" badge with nothing beside it.
 */
export function formatFinishedGameLabel(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
  style: FinishedLabelStyle = "relative",
): string {
  if (!commenceTime) return "";
  const game = new Date(commenceTime);
  if (Number.isNaN(game.getTime())) return "";
  if (isImpossibleFutureFinal(commenceTime, now)) return "";

  const nowDate = new Date(now);

  if (style === "compact") {
    // Preserved byte-for-byte from components/EventCard.tsx so adopting this
    // module is not a restyle of that surface.
    return game.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: game.getFullYear() !== nowDate.getFullYear() ? "numeric" : undefined,
    });
  }

  // Preserved from components/FeedCard.tsx's `formatFinishedDate`, including its
  // default-locale (`[]`) formatting.
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);

  const timeStr = withReaderZone(game.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }), game);

  if (sameCalendarDay(game, nowDate)) return `Today ${timeStr}`;
  if (sameCalendarDay(game, yesterday)) return `Yesterday ${timeStr}`;

  return game.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}

/**
 * UX-P049 — the same question for a TOURNAMENT card, which never asked it.
 *
 * `components/discover/TournamentCard.tsx` rendered a title, a venue and a
 * leader probability and **no date, in any branch**. `commence_time` was on the
 * wire the whole time and read by nothing. Measured on production 2026-08-10
 * 15:40 PT, when tournaments were 8 of the 20 cards on the default landing page:
 * a tournament starting in 3 days, one that teed off 2 days ago, and one whose
 * timestamp is in 2028 all rendered identically. This is #1677's finding one
 * card type over — there, 15 of 15 settled event cards said only "Final".
 *
 * WHY THIS IS NOT SIMPLY `formatFinishedGameLabel`. That function answers "when
 * did this END" and deliberately returns "" for a future instant (the gotcha #14
 * impossible-future-final guard). A tournament card is mostly NOT finished, so
 * the future is the common case and suppressing it would render nothing on
 * exactly the cards that most need a date.
 *
 * THE TRAP, AND IT IS THE REASON FOR THE WINDOW. Not every tournament card is a
 * tournament. Season-long futures markets ride this card type too — "Golfers To
 * Win A PGA Tour Major In 2026" carried `commence_time: 2026-06-22`, seven weeks
 * stale and never a start date at all. Printing "Started Mon, Jun 22" there
 * would state something false in order to fix a card that was merely silent, so
 * a timestamp more than {@link TOURNAMENT_START_TRUST_DAYS} days past is treated
 * as not-a-start-date and suppressed. On the measured slate that is 5 of 8 cards
 * gaining a correct date and 3 correctly staying silent.
 *
 * UX-P050 — THAT WINDOW WATCHED ONLY ONE SIDE. The trap above is real and the
 * guard against it was backward-only, so the identical lie walked in through the
 * future: "Golfers To Win A PGA Tour Major In 2027" carries `commence_time:
 * 2028-01-14`, which is not a start date either, and the card printed **"Starts
 * Fri, Jan 14, 2028"**. Suppressing a false past date while printing a false
 * future one is the same defect, and only the past half had a bound. Hence
 * {@link TOURNAMENT_START_TRUST_FUTURE_DAYS}: golf schedules are published at
 * most about a year ahead, so a commence_time beyond that is not a start.
 *
 * Reads `commence_time` and states it. It does NOT derive a status — nothing
 * here concludes that a tournament is over, because the wire does not say so
 * (`start_date`, `end_date` and `schedule_status` were null on 8 of 8).
 */
export const TOURNAMENT_START_TRUST_DAYS = 7;

/**
 * How far ahead a `commence_time` can be and still be believed as a start date.
 *
 * Tour schedules are announced roughly a season ahead, so a year is generous for
 * a real tournament and still excludes the season-long futures markets, whose
 * timestamps sit years out. On the measured slate this suppresses exactly one
 * card (+521d) and leaves the two genuine upcoming tournaments (+19d, +9d)
 * untouched — a both-direction guard per gotcha #43.
 */
export const TOURNAMENT_START_TRUST_FUTURE_DAYS = 365;

const MS_PER_DAY = 86_400_000;

export function formatTournamentWhenLabel(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!commenceTime) return "";
  const start = new Date(commenceTime);
  if (Number.isNaN(start.getTime())) return "";

  const deltaMs = start.getTime() - now;
  if (-deltaMs > TOURNAMENT_START_TRUST_DAYS * MS_PER_DAY) return "";
  if (deltaMs > TOURNAMENT_START_TRUST_FUTURE_DAYS * MS_PER_DAY) return "";

  const upcoming = deltaMs >= 0;
  const verb = upcoming ? "Starts" : "Started";
  const nowDate = new Date(now);

  if (sameCalendarDay(start, nowDate)) return `${verb} today`;

  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);
  if (sameCalendarDay(start, tomorrow)) return "Starts tomorrow";

  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (sameCalendarDay(start, yesterday)) return "Started yesterday";

  const dateStr = start.toLocaleDateString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    // A card whose timestamp lands in another year is exactly the case a reader
    // most needs the year for — "Starts Fri, Jan 14" would read as months away
    // when it is seventeen.
    ...(start.getFullYear() !== nowDate.getFullYear() ? { year: "numeric" as const } : {}),
  });
  return `${verb} ${dateStr}`;
}

/**
 * THE formatting authority for "Resolves <date>" on a Discover card.
 *
 * UX-P050 — "Resolves Dec 31, 2026", or "" when the wire cannot honestly say it.
 *
 * THE DISCRIMINATOR #1700 CONCLUDED DID NOT EXIST. That queue found season-long
 * futures markets riding the tournament card and could not tell them apart from
 * real tournaments, because `start_date`, `end_date` and `schedule_status` were
 * null on 8 of 8 cards — so it chose silence over a guess. Correct then, and
 * incomplete: `resolution_date` was present on 8 of 8 the whole time and the card
 * read it in no branch at all. A market that resolves in July 2030 is not a
 * tournament that starts this week, and it can now say so.
 *
 * The year is ALWAYS printed. These are multi-year questions — "Resolves Jan 14"
 * is exactly the string a reader would misread as five months away when it is
 * seventeen — and it matches the shape Alex ratified.
 *
 * A resolution date in the PAST returns "". The card must not print "Resolves
 * <a date that has gone>", and it deliberately does NOT infer settlement from it
 * either: `resolution_date` is the SCHEDULED resolution, not an observed one
 * (`reference_futures_markets_no_transition_timestamp`), so concluding "this is
 * over" from a passed date would be the same class of guess #1700 refused.
 *
 * ── UX-P053 (#1717): WHY IT IS NO LONGER CALLED "Tournament" ──
 *
 * It was never tournament-specific; it was merely written for the card that
 * needed it first. One day later the SAME question — "when does this resolve?" —
 * was being answered two opposite ways on one screen. `resolvesLabel` (the
 * futures/comparison cards) returned "" beyond 7 days, so 49 of 60 futures cards
 * on the production landing page printed NOTHING while the tournament card
 * beside them printed a date. Measured 2026-08-11T01:10Z.
 *
 * Alex's ruling this cycle was not merely "extend it" but "use the IDENTICAL
 * formatter — one formatting authority, so the next drift is unrepresentable
 * rather than refiled." Hence the rename: a `Tournament` in the name is an
 * invitation for the next card type to write its own, which is exactly how this
 * lane arrived at eight instances of the #1620 shape.
 *
 * `__tests__/lib/resolvesLabelAuthority.test.ts` enforces it: a construction of
 * this string anywhere under `components/`, `lib/` or `app/` fails the suite.
 *
 * ── UX-P054 (#1719): THE EXEMPTION LIST IS NOW EMPTY ──
 *
 * UX-P053 shipped the guard with two sites recorded as named debt rather than
 * restyled unmeasured (the UX-P045 rule), and with a scan that did not reach
 * `app/`. Both are closed. `components/FeedCard.tsx` — the Sports tab, where 29
 * of 41 dated futures cards were printing a month-day with no year, so a 2031
 * championship read as this January — now calls `resolvesLabel`. And
 * `app/futures/[id]/page.tsx`, the blind spot the guard named in its own
 * docstring, now calls this function directly.
 *
 * So the assertion strengthened from "no NEW copies" to "no copies": exactly one
 * file in the frontend may build this string, which is what Alex's ruling asked
 * for and what was not yet true when the ruling was banked.
 */
/** `2026-12-31` — a CALENDAR DATE, carrying no time and no zone. */
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * `2026-12-31T00:00:00+00:00` — a calendar date SERIALISED as an instant.
 *
 * Exactly UTC midnight, with an all-zero fraction if one is present, and a zero
 * offset however it is spelled. `T00:00:00.5Z` and `T00:00:00+05:00` are real
 * instants and are deliberately excluded — that exclusion is what stops this
 * becoming "render every deadline in UTC".
 */
const UTC_MIDNIGHT = /^\d{4}-\d{2}-\d{2}T00:00:00(?:\.0+)?(?:Z|\+00:00)$/i;

/**
 * #4081 — IS THIS VALUE A DECLARED DAY, OR AN INSTANT?
 *
 * ═══ WHAT A READER SAW ═══
 *
 * `/futures/114175` ("Who will be UFC Heavyweight champion at the end of 2026?"),
 * production 2026-09-17 ~18:10Z at 390px: the chip under the hero read **"Resolves
 * Dec 30, 2026"** while four cards further down the same screen were titled "…
 * Title Holder on **Dec 31**, 2026?". The page contradicted itself in one
 * viewport. The wire says `resolution_date: 2026-12-31T00:00:00+00:00`.
 *
 * ═══ WHY C270 P1's GUARD DID NOT REACH IT ═══
 *
 * `DATE_ONLY` matches a BARE `YYYY-MM-DD`, which is what golf's semantic
 * `end_date` is and what C270 P1 measured. Every futures market sends a full
 * timestamp instead, so the test was false and the label fell to local
 * conversion, losing the declared day for every reader west of UTC. The
 * docstring on `formatTournamentWhenLabel` below has named this exact gap since
 * it was written — "the `DATE_ONLY` guard that catches it there does NOT match
 * this value" — and it solved its own case by lifting the declared day out of
 * the string rather than by widening anything.
 *
 * ═══ THE DISCRIMINATOR, AND WHAT IT COSTS ═══
 *
 * A calendar date is a timestamp whose instant is exactly UTC midnight. That is
 * native's rule for the same defect in the app (`CalendarDeadline.swift`, shipped
 * by native/207 this session), and the two clients answer the same question the
 * same way by construction rather than by coincidence.
 *
 * It is a rule about a SHAPE, so state its cost plainly: a deadline that is
 * genuinely an instant AND lands exactly on UTC midnight now prints its UTC day
 * rather than the reader's. The trade is deliberate. This label prints a DATE and
 * no time, so both readings are a whole day wrong or a whole day right; the
 * population that actually exists is "by end of <period>" questions, where the
 * declared day is the only thing the label is for; and a venue that means an
 * instant almost never picks midnight exactly.
 *
 * MEASURED: 2,887 of 34,780 open markets with a resolution date carry exactly
 * `00:00:00` UTC (native/206 on production, 2026-09-17). On the served payloads
 * the same morning: 11 of 112 `/api/entertainment` rows and 17 of 55
 * `/api/feed` rows. Every one of them was printing the wrong day in the Americas.
 *
 * 🔴 CI CANNOT SEE THIS DIFFERENCE. Jest pins `TZ=UTC` for the whole suite, so
 * local IS UTC inside every test and a rendered-string assertion is green on the
 * bug and on the fix alike (gotcha #44 in a new hat, as C270 P1 put it). The
 * guard therefore asserts this PREDICATE and the FORMATTING OPTIONS the label
 * chooses, never a difference the harness is structurally unable to produce.
 */
export function isDeclaredCalendarDay(value: string | null | undefined): boolean {
  if (!value) return false;
  return DATE_ONLY.test(value) || UTC_MIDNIGHT.test(value);
}

/**
 * Shared declared calendar-day formatter (#14700): any bare YYYY-MM-DD or
 * exact UTC midnight timestamp preserves its declared UTC calendar day in all
 * reader timezones (e.g. New York and Los Angeles read the same day). Real
 * non-midnight timestamps format in the caller's timezone.
 */
export function formatDeclaredOrInstantDate(
  value: string | null | undefined,
  options: Intl.DateTimeFormatOptions = {
    month: "short",
    day: "numeric",
    year: "numeric",
  },
  locales?: Intl.LocalesArgument,
): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const zone = isDeclaredCalendarDay(value)
    ? { timeZone: "UTC" as const }
    : {};
  return date.toLocaleDateString(locales, {
    ...options,
    ...zone,
  });
}

export function formatResolvesLabel(
  resolutionDate: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!resolutionDate) return "";
  const end = new Date(resolutionDate);
  if (Number.isNaN(end.getTime())) return "";
  if (end.getTime() <= now) return "";

  const formatted = formatDeclaredOrInstantDate(
    resolutionDate,
    { month: "short", day: "numeric", year: "numeric" },
    [],
  );
  return formatted ? `Resolves ${formatted}` : "";
}

/**
 * UX-P267 (#2549) — THE PREMISE THIS MODULE WAS BUILT ON HAS EXPIRED.
 *
 * `formatTournamentWhenLabel` above says, in its own docstring: "It does NOT
 * derive a status — nothing here concludes that a tournament is over, because
 * the wire does not say so (`start_date`, `end_date` and `schedule_status` were
 * null on 8 of 8)." That measurement (#1700) is why the entire design is a pair
 * of TRUST WINDOWS around `commence_time` — a market timestamp being asked to
 * impersonate a schedule, with staleness as the only available tell.
 *
 * The wire says so now. Measured on production 2026-09-02 03:1x PT, `GET
 * /api/golf` over the whole live slate:
 *
 *   omega_european_masters            start_date 2026-09-03  commence 2026-08-31  DIFF -3d
 *   biltmore_championship_asheville   start_date 2026-09-17  commence 2026-09-17  same day
 *   ..._pga_tour_major_in_2027        start_date null        commence 2028-01-14
 *   ..._pga_tour_major_before_2027    start_date null        commence 2026-07-19
 *
 * `start_date` is present on 2 of 4, and on the one where it disagrees the card
 * was printing **"Started Mon, Aug 31"** for a tournament whose own payload
 * carried `start_date: 2026-09-03`, `schedule_status: "upcoming"` and a backend
 * `headline: "Tomorrow"`. Every fact needed to say the true thing was on the
 * card; the reader got the false one. That is #2549's surviving half (its "0%"
 * half resolved separately), still live on the default landing page.
 *
 * WHY THE TRUST WINDOWS COULD NEVER HAVE CAUGHT IT. They bound a timestamp for
 * being too STALE or too FAR OUT. `commence_time` here is a per-market Kalshi
 * open time — the seven markets in this tournament's group carry seven different
 * values spanning 5.5 minutes — so it is always RECENT, which is precisely the
 * region both windows admit. The one class of wrong start date the design cannot
 * see is the one it produces.
 *
 * So the windows are not widened or retuned; they keep guarding the fallback,
 * unchanged, for the two cards that still have no `start_date`. The schedule is
 * simply believed ahead of the market timestamp when the schedule is there.
 */

/**
 * The leading calendar day of an ISO value — `2026-09-03T00:00:00+00:00` -> 3
 * September 2026. Deliberately a STRING parse and not a `Date`: see below.
 */
const ISO_DECLARED_DAY = /^(\d{4})-(\d{2})-(\d{2})/;

/**
 * "Starts Thu, Sep 3" from a scheduled start, or "" when there is not one.
 *
 * ── WHY THIS IS ZONE-INDEPENDENT BY CONSTRUCTION, AND WHY THAT MATTERED ──
 *
 * `start_date` arrives as `2026-09-03T00:00:00+00:00`: a semantic CALENDAR DATE
 * serialised as a UTC-midnight instant. That is exactly the shape `format-
 * ResolvesLabel` documents under C270 P1 — `new Date(...)` then a local
 * `toLocaleDateString` renders the day BEFORE for every reader west of UTC, so
 * the obvious "just read start_date" would have printed "Starts Wed, Sep 2" in
 * Pacific time and swapped a wrong date for a differently wrong one. The
 * `DATE_ONLY` guard that catches it there does NOT match this value: it is a
 * full timestamp, not a bare `YYYY-MM-DD`.
 *
 * Rather than add a second zone special-case, the declared day is lifted out of
 * the string as three integers and never round-tripped through a local `Date` at
 * all. Formatting is pinned to UTC over a UTC-midnight instant built from those
 * integers, so there is no ambient-timezone path through this function to be
 * wrong in. This is not merely a fix that measures correct — it is one that has
 * no failing case to measure.
 *
 * That construction is also the only honest option under this harness: jest
 * pins `process.env.TZ = 'UTC'` for the whole suite (`jest.config.js`, and it
 * must live there — a test file's realm is built before `setupFiles`), so local
 * IS UTC inside every test and an assertion about the local-vs-UTC difference
 * would be green on the fix and green on the bug alike. The guard therefore
 * pins the CONSTRUCTION (the parse never consults a zone) rather than claiming a
 * zone-sensitivity it cannot exercise here.
 *
 * NO TRUST WINDOW, deliberately. The windows on `formatTournamentWhenLabel`
 * exist because a market timestamp is not a start date and staleness is the only
 * tell. `start_date` IS the schedule asserting a start; a tournament that began
 * nine days ago has honestly "Started Sun, Aug 23", and suppressing that would
 * re-introduce the silence #1700 set out to remove.
 *
 * The relative words compare the declared day against the READER's local
 * calendar day, which is the frame the reader is standing in: at 8pm Pacific on
 * Sep 2 a Sep 3 tournament starts "tomorrow", not "today", even though UTC has
 * already turned over. A calendar date carries no time of day, so a start on
 * today's date reads "Starts today" — the past/present distinction within the
 * day is not derivable from the wire and is not guessed.
 */
export function formatDeclaredStartLabel(
  startDate: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!startDate) return "";
  const parts = ISO_DECLARED_DAY.exec(startDate.trim());
  if (!parts) return "";

  const year = Number(parts[1]);
  const month = Number(parts[2]);
  const day = Number(parts[3]);

  const declared = Date.UTC(year, month - 1, day);
  const probe = new Date(declared);
  // `Date.UTC` silently rolls a non-calendar date over (2026-02-31 -> Mar 3).
  // Printing a day the wire did not declare is the defect this function exists
  // to remove, so an impossible date says nothing and lets the fallback run.
  if (
    probe.getUTCFullYear() !== year ||
    probe.getUTCMonth() !== month - 1 ||
    probe.getUTCDate() !== day
  ) {
    return "";
  }

  const nowDate = new Date(now);
  const readerToday = Date.UTC(
    nowDate.getFullYear(),
    nowDate.getMonth(),
    nowDate.getDate(),
  );
  const deltaDays = Math.round((declared - readerToday) / MS_PER_DAY);

  if (deltaDays === 0) return "Starts today";
  if (deltaDays === 1) return "Starts tomorrow";
  if (deltaDays === -1) return "Started yesterday";

  const dateStr = probe.toLocaleDateString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    // Same reasoning as the fallback: a card whose start lands in another year is
    // exactly the case a reader most needs the year for.
    ...(year !== nowDate.getFullYear() ? { year: "numeric" as const } : {}),
    timeZone: "UTC",
  });
  return `${deltaDays > 0 ? "Starts" : "Started"} ${dateStr}`;
}

/**
 * The single timing line a Discover tournament card prints — the scheduled start
 * when the wire declares one, else the start date `commence_time` can be trusted
 * to imply, else the resolution date.
 *
 * FALLBACK, NOT A SECOND LINE. A card with a good start date does not also get a
 * resolution line: "Starts Thu, Aug 13" already answers the reader's question and
 * "Resolves Aug 30" beside it is noise on the biggest slot of the landing page.
 * The resolution line exists for the cards that today say NOTHING.
 *
 * Composed here rather than in the card so the rules cannot drift apart — the
 * #1620 shape this lane has now found six times, and the reason `formatTournament-
 * WhenLabel` and this function share a module instead of a component.
 *
 * `startDate` has NO DEFAULT, and that is load-bearing rather than pedantic. A
 * `startDate = null` default would keep all five existing call sites compiling
 * while letting the next one silently re-acquire #2549 with every test still
 * green. There is exactly one production call site, so requiring it costs
 * nothing; a guard asserts the parameter stays required.
 */
export function formatTournamentTimingLabel(
  startDate: string | null | undefined,
  commenceTime: string | null | undefined,
  resolutionDate: string | null | undefined,
  now: number = Date.now(),
): string {
  return (
    formatDeclaredStartLabel(startDate, now) ||
    formatTournamentWhenLabel(commenceTime, now) ||
    formatResolvesLabel(resolutionDate, now)
  );
}

/**
 * UX-P051 (#1710) — the LIVE clock, which is the same question a fourth time and
 * the first one where the wire actively lies.
 *
 * `Event.espn.period` is ESPN's `status.type.detail`. For a game ESPN still
 * considers SCHEDULED it is not a period at all — it is a full sentence:
 * `"Mon, August 10th at 8:00 PM EDT"`, shipped alongside `game_clock: "0.0"`.
 * Our own `status` flips to `live` on `commence_time`, so every game passes
 * through a window where we say LIVE and ESPN still says scheduled — which is
 * exactly the minutes people open the app to watch it start.
 *
 * FOUR renderers read that field and each guarded it differently, so one payload
 * painted four different wrong strings. Production specimen, event 15192197
 * (Toronto Tempo @ Atlanta Dream, 2026-08-10 ~17:00 PT, `status: "live"`, 0–0):
 *
 *   - `components/discover/EventCard.tsx`  "Mon, August 10th at 8:00 PM EDT"
 *   - `app/events/[id]/page.tsx`           "Mon, August 10th at 8:00 PM EDT · 0.0"
 *   - `components/EventCard.tsx`           "Mon, August 10th at 8:00 PM EDT 0.0"
 *   - `components/FeedCard.tsx`            "0.0"
 *
 * The first is the default landing page; the second is the event detail page.
 *
 * THE ANSWER ALREADY EXISTED SOMEWHERE ELSE, AGAIN. `FeedCard` alone knew the
 * string could be junk — via a bare `period.length <= 10` heuristic, module-
 * private, on the one surface that guessed. Seventh instance of the #1620 shape
 * on this lane. And that heuristic failed in the OTHER direction too: it silently
 * dropped legitimate long labels ("1st Quarter" 11, "End of 1st Half" 15, "End of
 * Regulation" 17), leaving those games with a bare clock and no period.
 *
 * WHAT THIS DOES NOT DO. It unifies the TRUST DECISION — which of ESPN's two
 * clock fields may be believed — and nothing else. It does not unify the four
 * surfaces' wording or separators; each caller keeps composing its own line, so
 * adopting this module is not an unmeasured restyle of three surfaces to fix a
 * defect on a fourth (the UX-P045 rule). And it derives no new fact (ruling 003):
 * every card here already claims LIVE in its own badge, so suppressing a false
 * clock removes a claim rather than adding one.
 */

/**
 * The one shape that cannot occur in an in-game label: a clock time with a
 * meridiem, introduced by "at". Real details are "Bottom 1st", "Q3 4:22",
 * "4:22 - 3rd Quarter", "Halftime", "End of 3rd", "Rain Delay", "Final/OT" —
 * none of which can contain "at 8:00 PM".
 *
 * Deliberately narrow. Suppression is the sharp edge on this lane, and the cost
 * of a false negative here is the status quo while the cost of a false positive
 * is hiding a real period.
 */
const PREGAME_START_SENTENCE_RE = /\bat\s+\d{1,2}:\d{2}\s*(?:a\.?m\.?|p\.?m\.?)\b/i;

/**
 * True when ESPN's detail string describes a game that has not started.
 *
 * Two branches, and they are NOT equally evidenced — say so rather than let a
 * future reader assume both were measured:
 *   1. the start-sentence shape above, which is the live production specimen;
 *   2. the bare word "Scheduled", ESPN's own state name. No specimen was
 *      observed, but it is the same pre-game state and a card that has already
 *      painted a LIVE badge can never truthfully follow it with "Scheduled", so
 *      it cannot make anything worse in either direction.
 */
export function isPregameStatusDetail(period: string | null | undefined): boolean {
  if (!period) return false;
  const trimmed = period.trim();
  if (!trimmed) return false;
  if (/^scheduled$/i.test(trimmed)) return true;
  return PREGAME_START_SENTENCE_RE.test(trimmed);
}

/**
 * #8810 — what a suspended match says INSTEAD of "No result reported" when the
 * authority that watches it has said it was stopped before it could be played —
 * or `null`, which is the caller's signal to keep the sentence it had.
 *
 * ── #8810: THE AUTHORITY SAID POSTPONED AND THE PAGE SAID "NO RESULT" ──
 *
 * `/events/15315470` (Crawley Town v Barnet, League Two) is `suspended` with
 * ESPN anchor 401881358, and ESPN reads it `STATUS_POSTPONED`. The page printed
 * "No result reported · last score 0-0" over a big 22%, which is the sentence
 * for a match whose sources went dark. This one's source did not go dark: it
 * told us. ESPN sync stores that as `suspended` by design, and the word it
 * writes into `period` (served as `espn.period`) is the only served difference.
 *
 * It lives HERE, beside `isPregameStatusDetail`, because this module is the one
 * home for reading `espn.period` (UX-P051's anti-drift guard): every card that
 * prints the suspended summary passes its raw period through this function.
 *
 * It takes the PERIOD, not the status: callers reach this only on a row that is
 * already suspended, so the ladder (`espn_stopped_without_result` — an allowlist
 * on ESPN's closed `state`) has already decided the state. The word only picks
 * the label, so an exact allowlist is the right shape here: a word not listed
 * keeps the old label, and a live period ("2nd Half", "End 9th") left on a row
 * that went dark can never print as a stoppage.
 */
const AUTHORITY_STOPPAGE_WORDS: Record<string, string> = {
  postponed: "Postponed",
  canceled: "Canceled",
  cancelled: "Canceled",
};

export function authorityStoppageLabel(
  authorityPeriod: string | null | undefined,
): string | null {
  if (typeof authorityPeriod !== "string") return null;
  return AUTHORITY_STOPPAGE_WORDS[authorityPeriod.trim().toLowerCase()] ?? null;
}

/**
 * #14177 (Decision 520: A + Fable call 67) — source-reported resumable play
 * stoppages that read "Paused" on a card under "Live Now".
 *
 * Kept as one lowercase/trimmed lookup table here alongside `AUTHORITY_STOPPAGE_WORDS`
 * so live play periods ("2nd Half", "Top 5th", "Q3") can never match and trigger "Paused".
 */
const AUTHORITY_PAUSED_WORDS = new Set([
  "suspended",
  "play suspended",
  "suspended - weather",
  "suspended - rain",
  "suspended - darkness",
  "interrupted",
]);

/**
 * #14177 (Fable call 67 inside 520: A) — source-reported in-play delays and
 * Test-cricket close-of-day ("Stumps") that keep printing the source's own word
 * rather than collapsing to "Paused".
 */
const AUTHORITY_DELAY_WORDS: Record<string, string> = {
  "rain delay": "Rain Delay",
  "weather delay": "Weather Delay",
  "lightning delay": "Lightning Delay",
  delayed: "Delayed",
  stumps: "Stumps",
};

export function authorityPausedLabel(
  authorityPeriod: string | null | undefined,
): string | null {
  if (typeof authorityPeriod !== "string") return null;
  const key = authorityPeriod.trim().toLowerCase();
  return AUTHORITY_PAUSED_WORDS.has(key) ? "Paused" : null;
}

export function authorityDelayLabel(
  authorityPeriod: string | null | undefined,
): string | null {
  if (typeof authorityPeriod !== "string") return null;
  return AUTHORITY_DELAY_WORDS[authorityPeriod.trim().toLowerCase()] ?? null;
}

/**
 * #14177 — any resumable stoppage reported by the score source: `"Paused"`
 * for the suspended/interrupted family, or the canonical source delay/"Stumps"
 * word. Returns `null` for silent rows, called-off games, and normal live periods.
 */
export function authoritySourceStoppageLabel(
  authorityPeriod: string | null | undefined,
): string | null {
  return authorityPausedLabel(authorityPeriod) ?? authorityDelayLabel(authorityPeriod);
}

/** The believable half of ESPN's live clock. Empty string means "say nothing". */
export interface TrustedLiveClock {
  period: string;
  gameClock: string;
}

/**
 * A clock-shaped token — "10:00", "4:22", "0.0". Used only to decide whether the
 * clock is already spelled inside the period, so it is deliberately strict: a
 * loose test would let a bare "1" match the "1" in "Bottom 1st" and delete a real
 * field on a coincidence.
 */
const CLOCK_TOKEN_RE = /^\d{1,2}[:.]\d{1,2}$/;

/**
 * A period that names a stoppage between periods, not a period in play (rule 6):
 * "Halftime", "End of 3rd Quarter", "End of 2nd Period", "End of 1st Half",
 * "End of Regulation", "End of OT", "Intermission", "1st Intermission". Anchored at both ends
 * so a running period that merely mentions a half ("0:45 - 2nd Half") is not one.
 */
const BREAK_PERIOD_RE =
  /^(?:half\s*time|(?:\d(?:st|nd|rd|th)\s+)?intermission|end\s+of\s+(?:regulation|overtime|\d?ot|(?:the\s+)?\d(?:st|nd|rd|th)(?:\s+(?:quarter|period|half|inning))?))$/i;

/**
 * A clock that reads zero (rule 7): "0.0", "0:00", "00:00". Whole-token, so
 * "10:00" and "0.4" are not zero.
 */
const ZERO_CLOCK = "0{1,2}[:.]0{1,2}(?:\\.0+)?";
const ZERO_CLOCK_RE = new RegExp(`^${ZERO_CLOCK}$`);
/** A period the composer led with a zero clock: "0.0 - 2nd Quarter". Group 1 is the period. */
const ZERO_LED_PERIOD_RE = new RegExp(`^${ZERO_CLOCK}\\s+-\\s+(\\S.*)$`);

/**
 * Which of ESPN's clock fields a card may paint.
 *
 * TWO RULES, BOTH MEASURED ON THE SAME EVENT 20 MINUTES APART — 15192197 flipped
 * from one to the other mid-cycle, which is also the proof that every game passes
 * through the first state.
 *
 * 1. WHEN THE PERIOD SAYS PRE-GAME, THE CLOCK IS NOT A CLOCK EITHER. Both fields
 *    come from the same ESPN status payload, so a `period` of "Mon, August 10th
 *    at 8:00 PM EDT" ships `game_clock: "0.0"` — a default, not a countdown.
 *    Dropping only the period is what left the Sports tab rendering a bare "0.0".
 *
 * 2. THE PERIOD OFTEN ALREADY CONTAINS THE CLOCK. Once the same game tipped off
 *    it reported `period: "10:00 - 1st Quarter"` with `game_clock: "10:00"` —
 *    ESPN's basketball detail embeds the clock. Two surfaces have been printing
 *    "10:00 - 1st Quarter · 10:00" the whole time; a third only escaped it
 *    because its character-count heuristic threw the period away instead. Joining
 *    them unconditionally would have spread the duplicate rather than fixed it.
 *
 * 3. WHEN THE GAME IS OVER, THE CLOCK IS NOT A CLOCK — IT IS THE PERIOD AGAIN
 *    (live/055, #2815). Rule 2 is gated on {@link CLOCK_TOKEN_RE}, deliberately,
 *    so a bare "1" cannot match the "1" in "Bottom 1st" and delete a real field
 *    on a coincidence. That gate is why it could not see the settled case:
 *    production event 15293206 ships `period: "Final"` with `game_clock:
 *    "Final"` — the same word in both fields, neither of them clock-shaped — and
 *    the event page's chart footer printed **"Final Final 3 - 8"**.
 *
 *    An exact repeat needs no shape gate because it has no coincidence to guard
 *    against: two fields carrying the identical string can never be two facts.
 *    Compared case-insensitively and trimmed, and nothing wider than equality —
 *    a substring test over arbitrary strings would re-open exactly the false
 *    positive rule 2's gate exists to prevent.
 *
 * 4. A SPORT WHOSE GAME HAS NO CLOCK NEVER PAINTS ONE (#6684, ux/1307). Every
 *    live MLB game's chart readout said `Bottom 8th 0:00`. Baseball has no
 *    clock; ESPN sends the field anyway, as the constant `0:00`, and "0:00"
 *    beside a half-inning reads as an expired timer on a game still being
 *    played — directly above a live chart.
 *
 *    🔴 THE FIRST THREE RULES ARE ALL ABOUT THE TWO STRINGS, AND THAT IS WHY
 *    NONE OF THEM CAN REACH IT. `"Bottom 8th"` is not pregame; `"0:00"` is not
 *    a substring of it; `"0:00"` does not equal it. The fourth rule is about
 *    the SPORT, so it needs a fact the two strings do not carry, and the fact
 *    is DECLARED in {@link sportVocab} rather than sniffed here. A
 *    `sportKey.startsWith("baseball")` in this function would be the same
 *    defect one layer down — the spelling of a key is not a claim about a
 *    sport, and `baseball_kbo` would have to re-earn it.
 *
 *    `sportKey` is OPTIONAL and an absent one changes nothing: it resolves to
 *    `UNSCORED_IN_POINTS`, whose `gameHasAClock` is `true`. So every existing
 *    caller keeps today's behaviour exactly, and this can never blank a clock
 *    on a sport nobody declared.
 *
 * 5. A CLOCK THE PERIOD LEADS WITH IS SPELLED OUT, WHATEVER ITS SHAPE (#8322).
 *    Every live NHL badge read `13 - 2nd Period 13`: StatPal's hockey clock is
 *    bare minutes, the stored period is `${clock} - ${status}`, and a bare `13`
 *    fails rule 2's shape gate. The shape gate guards a coincidental SUBSTRING;
 *    an exact leading `"<clock> - "` is not a coincidence, it is the composer's
 *    own format. So "Bottom 1st" / "1" still keeps its clock — "Bottom 1st"
 *    does not start with "1 - ".
 *
 * 6. A BREAK HAS NO RUNNING CLOCK (#8937). Every college game at a break printed
 *    one: `Halftime 0:00`, `End of 2nd Quarter 0:00`, and on 15313789
 *    `End of 3rd Quarter 10:45` — a stopped reading from mid-quarter, printed as
 *    if it described the game. While the period names a break the clock is not
 *    running, so whatever ESPN sends beside it is either the zero default or a
 *    stale value; neither is a fact about the game. The period is kept — it is
 *    the true half of the badge. Matched on the whole period, so
 *    "0:45 - 2nd Half" (a running half) keeps its clock.
 *
 * 7. A ZERO CLOCK LEADING A PERIOD IS NOT PRINTED (#11566). An open Knicks @
 *    Celtics page (15195972) read `0.0 - 2nd Quarter` as the second quarter
 *    began: the first quarter's last reading under the new quarter's name,
 *    while a fresh load read `10:33 - 2nd Quarter`. A period led by a zero
 *    clock is either that stale pair or the instant before the break label
 *    arrives; the two strings cannot say which, and one of the two is false.
 *    So the zero is dropped and the period printed alone, which is true in
 *    both, and a separate clock that also reads zero goes with it. Where the
 *    pair came from is not established; this is the label's half of #11566.
 *
 *    Only the composed lead. A separate zero beside a bare period is a real
 *    reading on a scoring play's own moment (`Q2 0:00`, a kick as the half
 *    expires), and `0.4 - 4th Quarter` is a clock still running.
 */
export function trustedLiveClock(
  period: string | null | undefined,
  gameClock: string | null | undefined,
  sportKey?: string | null,
): TrustedLiveClock {
  if (isPregameStatusDetail(period)) return { period: "", gameClock: "" };
  const sourceStoppage = authoritySourceStoppageLabel(period);
  if (sourceStoppage) return { period: sourceStoppage, gameClock: "" };
  // Rule 4, taken BEFORE the two string rules — not for speed, but because it
  // answers a different question. Rules 1-3 ask "is this clock string
  // trustworthy?"; this asks "is there a clock at all?", and where the answer
  // is no there is no string worth testing. The period is kept: `Bottom 8th`
  // is the real and useful half of the badge, and dropping it would trade a
  // false timer for a blank.
  if (!sportVocab(sportKey || undefined).gameHasAClock) {
    return { period: (period || "").trim(), gameClock: "" };
  }
  // Rule 7. `spelledPeriod` keeps the lead, so rules 2 and 5 below still see a
  // separate "0.0" as the reading the period spelled; `trimmedPeriod` is the
  // period a reader is shown.
  const spelledPeriod = (period || "").trim();
  const zeroLed = ZERO_LED_PERIOD_RE.exec(spelledPeriod);
  const trimmedPeriod = zeroLed ? zeroLed[1] : spelledPeriod;
  const trimmedClock = (gameClock || "").trim();
  if (BREAK_PERIOD_RE.test(trimmedPeriod)) {
    return { period: trimmedPeriod, gameClock: "" };
  }
  const alreadySpelledOut =
    trimmedClock !== "" &&
    CLOCK_TOKEN_RE.test(trimmedClock) &&
    spelledPeriod.includes(trimmedClock);
  const ledByClock =
    trimmedClock !== "" && spelledPeriod.startsWith(`${trimmedClock} - `);
  const repeatsPeriod =
    trimmedClock !== "" &&
    trimmedClock.toLowerCase() === trimmedPeriod.toLowerCase();
  const sameZero = zeroLed !== null && ZERO_CLOCK_RE.test(trimmedClock);
  return {
    period: trimmedPeriod,
    gameClock:
      alreadySpelledOut || ledByClock || repeatsPeriod || sameZero ? "" : trimmedClock,
  };
}

/**
 * The trusted parts joined. Returns "" when there is nothing honest to show,
 * which is a render instruction: the caller falls back to its own existing word
 * ("LIVE" / "Live" / its highlight label).
 *
 * The separator is the caller's, not this module's — the four surfaces space,
 * dot-separate and single-field their labels differently, and unifying that would
 * be an unmeasured restyle of three surfaces to fix a defect on a fourth
 * (the UX-P045 rule). Only the trust decision is shared.
 */
export function formatLiveClockLabel(
  period: string | null | undefined,
  gameClock: string | null | undefined,
  separator: string = " ",
  sportKey?: string | null,
): string {
  const trusted = trustedLiveClock(period, gameClock, sportKey);
  return [trusted.period, trusted.gameClock].filter(Boolean).join(separator);
}

/**
 * #8841 — the start line of a game whose start time has not been announced:
 * "Today · TBD", "Tomorrow · TBD", "Sep 29 · TBD". Returns "" (render nothing)
 * for an absent or unparseable time.
 *
 * THE DAY IS REAL, THE CLOCK IS NOT. StatPal lists MLB postseason games before
 * MLB sets their times and stamps them on the hour (the Red Sox @ Yankees Wild
 * Card games sat at 20:00Z and printed "Sep 29 1:00 PM"). The server says so in
 * `start_is_tbd`; this is the one wording the card, the search result and the
 * team page print for it — the same `<day> · TBD` form as the tournament slate's
 * `formatMatchTime` and the event hero's `formatEventStartLabel`.
 *
 * THE DAY IS READ IN UTC, NOT THE READER'S ZONE (#4344's rule, `placeholderDayKey`
 * in `lib/slate.ts`). A placeholder is not an instant, so there is nothing to
 * localise: ESPN's midnight-in-the-venue placeholder lands on the previous day
 * for a Pacific reader if it is carried west. "Today"/"Tomorrow" still compare
 * against the READER's calendar day, which is the frame they are standing in.
 */
export function formatTbdStartLabel(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!commenceTime) return "";
  const at = new Date(commenceTime);
  if (Number.isNaN(at.getTime())) return "";
  const placeholderDay = Date.UTC(
    at.getUTCFullYear(),
    at.getUTCMonth(),
    at.getUTCDate(),
  );
  const nowDate = new Date(now);
  const readerToday = Date.UTC(
    nowDate.getFullYear(),
    nowDate.getMonth(),
    nowDate.getDate(),
  );
  const deltaDays = Math.round((placeholderDay - readerToday) / MS_PER_DAY);
  if (deltaDays === 0) return "Today · TBD";
  if (deltaDays === 1) return "Tomorrow · TBD";
  const day = at.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
  return `${day} · TBD`;
}

/**
 * #8954 — the start line of an upcoming game with an announced start: "Today 4:30 PM",
 * "Tomorrow 7:05 PM", "Wed 7:05 PM" inside the week, else "Oct 3 7:05 PM". Returns ""
 * (render nothing) for a start already past or unparseable.
 *
 * MOVED UNCHANGED FROM `FeedCard` (its module-private `formatGameTime`), so the Discover
 * card and the related rail under a game page print one wording for the same game. The
 * rail printed no start at all — "Oregon @ USC 63% / 37%" an hour before kickoff, which a
 * reader cannot tell from a game next month. Only the `now` parameter (for clock-free
 * tests) and the unparseable guard are new; the old body printed "Invalid Date".
 *
 * A start the venue has NOT announced is `formatTbdStartLabel`'s, never this function's.
 */
export function formatScheduledGameLabel(
  commenceTime: string | null | undefined,
  now: number = Date.now(),
): string {
  if (!commenceTime) return "";
  const game = new Date(commenceTime);
  if (Number.isNaN(game.getTime())) return "";
  const nowDate = new Date(now);
  const diffMs = game.getTime() - now;
  const diffHours = diffMs / (1000 * 60 * 60);

  // Already started or in the past
  if (diffMs <= 0) return "";

  const timeStr = withReaderZone(game.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }), game);

  // Same calendar day
  const isToday =
    game.getDate() === nowDate.getDate() &&
    game.getMonth() === nowDate.getMonth() &&
    game.getFullYear() === nowDate.getFullYear();
  if (isToday) return `Today ${timeStr}`;

  // Next calendar day
  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);
  const isTomorrow =
    game.getDate() === tomorrow.getDate() &&
    game.getMonth() === tomorrow.getMonth() &&
    game.getFullYear() === tomorrow.getFullYear();
  if (isTomorrow) return `Tomorrow ${timeStr}`;

  // Within the week — show day name
  if (diffHours < 168) {
    const dayName = game.toLocaleDateString([], { weekday: "short" });
    return `${dayName} ${timeStr}`;
  }

  // Further out — show date
  const dateStr = game.toLocaleDateString([], { month: "short", day: "numeric" });
  return `${dateStr} ${timeStr}`;
}
