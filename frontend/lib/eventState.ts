/**
 * How a surface reads an event's state — one module, so no two surfaces
 * disagree about what a status MEANS.
 *
 * This exists because `suspended` (live/048) landed in a vocabulary that every
 * card and page had been reading with its own inline `=== "closed"` chain. Each
 * of those chains buckets an unrecognised status into the "upcoming" branch by
 * falling through, and the upcoming branch renders a START TIME — so a match
 * suspended for rain would have advertised itself as about to begin. That is a
 * quieter lie than "Final", not a smaller one.
 *
 * The rule the ladder gives us (EVENT-GRAPH-DOCTRINE §R):
 *
 *   - `live`      — something that watches the match says it is being played.
 *   - `suspended` — the clock ran out and NOTHING that watches it said it
 *                   ended. Asserts no outcome. Never Final, never a start time.
 *   - `completed` / `closed` — something with standing said it is over.
 *
 * Keep this in step with `EventStatus` in `lib/types.ts` and with
 * `SETTLED_STATUSES` in `backend/app/utils/event_completion.py`.
 */

/** Something with standing said this event is over. Renders as Final. */
export function isFinishedStatus(status: string | null | undefined): boolean {
  return status === "completed" || status === "closed";
}

/**
 * The clock ran out and no authority, venue settlement or score feed said the
 * match ended. Non-terminal: it can still go back to `live`, and it can still
 * be settled later by something that actually watched.
 */
export function isSuspendedStatus(status: string | null | undefined): boolean {
  return status === "suspended";
}

/**
 * #10751 — a served body built while the event was still in play: its own
 * status is live/scheduled/suspended and it carries no `completed_at`.
 *
 * The detail and the history are separate reads, so a page can hold a Final
 * detail over a body that predates the finish. Such a body holds no evidence of
 * where the game ended — its score series stops at the last goal, its
 * sportsbooks at the last quote they made — so a finished-game end cut applied
 * to it deletes play that really happened (15333459: the ink ended at 19:27,
 * the line it had just drawn ran to 19:57). A body with no status (an older
 * payload) is not this case and keeps today's behaviour.
 */
export function servedBeforeFinish(
  served: { status?: string | null; completed_at?: string | null } | null | undefined,
): boolean {
  if (!served || served.completed_at) return false;
  return served.status === "live" || served.status === "scheduled" || isSuspendedStatus(served.status);
}

/**
 * How long past its own kickoff a `scheduled` row is still plausibly about to
 * start.
 *
 * 🔴 THIS NUMBER IS ALSO IN PYTHON and the two must not drift:
 * `UPCOMING_GRACE` in `backend/app/utils/event_completion.py` is the bound the
 * rails SELECT on, and this is the bound the card RENDERS on. If the backend's
 * were larger, a row would reach a surface that then printed a start time for
 * it — the exact fall-through this module exists to refuse — and if smaller, a
 * card would say "No result reported" about a fixture the rail still calls
 * upcoming. `__tests__/lib/railGraceMatchesTheBackend3211.test.ts` reads the
 * Python source and fails on any disagreement, because a comment asking two
 * languages to stay in step is not a mechanism.
 */
export const UPCOMING_GRACE_MS = 2 * 60 * 60 * 1000;

/**
 * #14116 / Ruling 504: A — grace window past listed start where a still-scheduled
 * game on Sports & Discover reads "Starting soon" on the card and on its own page.
 *
 * Mirrors `SCHEDULED_TIPOFF_GRACE` in `backend/app/utils/sports_first_page_rails.py`
 * and is pinned against drift by `__tests__/lib/tipoffGraceStartingSoon14116.test.tsx`.
 */
export const SCHEDULED_TIPOFF_GRACE_MS = 25 * 60 * 1000;

const TIPOFF_GRACE_STATUSES = new Set(["scheduled", "upcoming", "pregame"]);

/**
 * True when a row is still pre-live (`scheduled` / `upcoming` / `pregame`) and
 * within `SCHEDULED_TIPOFF_GRACE_MS` (25m) after its listed `commence_time`.
 */
export function isWithinScheduledTipoffGrace(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  nowMs: number = Date.now(),
): boolean {
  const normStatus = (status || "").trim().toLowerCase();
  if (!TIPOFF_GRACE_STATUSES.has(normStatus)) return false;
  if (!commenceTime) return false;
  const commenceMs = Date.parse(commenceTime);
  if (!Number.isFinite(commenceMs) || !Number.isFinite(nowMs)) return false;
  const elapsedMs = nowMs - commenceMs;
  return elapsedMs >= 0 && elapsedMs <= SCHEDULED_TIPOFF_GRACE_MS;
}

/**
 * A row that still calls itself `scheduled` well after its own kickoff.
 *
 * ── #3211, AND WHY IT IS NOT A NEW STATE ──
 *
 * `suspended` means a source watched the match and stopped reporting. This
 * means nothing ever reported anything — the fixture's clock ran out while the
 * row still said it had not begun. On production 2026-09-05 there were 171 of
 * them across the two US Open tours, all `commence_time_source = kalshi_ticker`
 * and all stamped exactly `00:00:00Z`, because a Kalshi row's commence is the
 * ticker's CLOSE date rather than a start (gotcha #14) and tennis has no ESPN
 * anchor to settle it afterwards (#2700).
 *
 * To the person reading a card those two states are ONE sentence — *this match
 * should have happened and nobody has told us anything* — so they render as one
 * (`SUSPENDED_LABEL`) and bucket as one. Inventing a second badge would ask a
 * reader to care about which of our sources failed.
 *
 * ⚠️ It takes a TIME, so unlike every other predicate here it can change answer
 * without the row changing. `now` is a parameter for that reason: a component
 * that closes over `Date.now()` at render is correct, and a test that pins the
 * clock is the only way to assert the boundary at all (gotcha #44 — offset from
 * an injected anchor, never branch on the real clock).
 *
 * An absent or unparseable `commence_time` is FALSE. A row we cannot place on
 * the clock is one we have no standing to move off the schedule, and `new
 * Date("").getTime()` is `NaN`, which compares false against everything — so
 * the guard is written out rather than left to that accident.
 *
 * ── #9634: THE SERVED ANSWER OUTRANKS THE CLOCK ──
 *
 * `served` is the payload's own `started_without_result`, computed by
 * `event_completion.started_without_result` — the same clock, plus the two
 * things only the server can see: a fresh ESPN "not started" stamp (#9195)
 * and a StatPal later-session hold (#9613). Recomputing from the clock alone
 * threw both away: `/events/15320754` (a China Open doubles match StatPal has
 * at 02:00Z) served `false` and its hero still read "No result reported".
 * So a boolean wins; the clock answers only when the key is ABSENT (the feed,
 * search and league envelopes do not carry it). The status gate still runs
 * first — the server's predicate is `scheduled`-only too, so a `true` on any
 * other status would be a payload we have no reading for.
 */
export function startedWithoutResult(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  now: number = Date.now(),
  served?: boolean | null,
): boolean {
  if (status !== "scheduled") return false;
  if (typeof served === "boolean") return served;
  if (!commenceTime) return false;
  const t = new Date(commenceTime).getTime();
  if (!Number.isFinite(t)) return false;
  return t < now - UPCOMING_GRACE_MS;
}

/**
 * THE DISPLAY QUESTION every card and section actually asks: has this match
 * passed the point of being upcoming without anyone reporting how it went?
 *
 * True for `suspended` and for {@link startedWithoutResult}. This — not
 * `isSuspendedStatus` — is what a SURFACE should call, because a surface is
 * choosing between "print a start time" and "say no result was reported", and
 * that choice has the same right answer for both states.
 *
 * `isSuspendedStatus` stays, and stays narrow: it answers "is the status
 * literally `suspended`", which is the right question for anything reasoning
 * about the ladder's own vocabulary rather than about pixels.
 *
 * `served` is the payload's `started_without_result` — pass it wherever the
 * payload carries it (#9634, see {@link startedWithoutResult}).
 */
export function hasNoReportedResult(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  now: number = Date.now(),
  served?: boolean | null,
): boolean {
  return (
    isSuspendedStatus(status) ||
    startedWithoutResult(status, commenceTime, now, served)
  );
}

/**
 * #9634 — the server holds this `scheduled` row as not started although the
 * clock alone says its time ran out: a fresh ESPN "not started" stamp (#9195)
 * or a StatPal later-session hold (#9613). Only the served `false` PAST the
 * grace says that — inside the grace the server's `false` is the same clock,
 * so it proves nothing and #6031's "Started" stands.
 *
 * #9968 — `authorityNotStarted` is the payload's `authority_not_started`, and
 * it is what speaks INSIDE the grace. BOS@NYY read "Started" at 00:07Z with
 * first pitch ≈00:15Z: the listed time had passed, ESPN still read `pre`, and
 * the served `false` could not say so because it is the clock there. The key
 * is served only when TRUE (ESPN stamped "not begun" within 15 min); absent is
 * "not established" — tennis and unanchored rows — and keeps "Started".
 */
export function serverHeldPastKickoff(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  now: number = Date.now(),
  served?: boolean | null,
  authorityNotStarted?: boolean | null,
): boolean {
  if (status === "scheduled" && authorityNotStarted === true) return true;
  return served === false && startedWithoutResult(status, commenceTime, now);
}

/**
 * The short badge a suspended event wears.
 *
 * Deliberately NOT "Suspended" as a bare word: for a rain-delayed US Open match
 * that reads right, but the same state also covers a fixture whose only source
 * went dark, and telling a user that match is "suspended" invents a stoppage
 * nobody reported. What both cases actually share is that no result was ever
 * reported, so that is what the badge says.
 */
export const SUSPENDED_LABEL = "No result reported";

/**
 * The longer form, for surfaces with room for a sentence.
 *
 * Present tense only, and that is a constraint rather than a style note: the
 * shipped-copy ban rejects "we will update it if a source confirms the finish"
 * as will-populate language, and it is right to. A promise about a future
 * update is not a description of the state, and this state's whole job is to
 * describe exactly what is and is not known right now.
 */
export const SUSPENDED_DESCRIPTION =
  "This match left the live board and no source has reported a result.";

/**
 * The badge a match wears when a source that carried its markets has settled
 * them, while nothing has reported a score to us (#6381).
 *
 * NOT "Final". `completed`/`closed` mean something with standing said the match
 * ended, and this row's status still says otherwise — the ladder's word would
 * be a claim we cannot make. "Settled" is the word the rest of the app already
 * uses for a question whose answer is in (`eventConceptDisplay`,
 * `propDivergence`), and it is the honest one here: the markets are graded, the
 * scoreboard never arrived.
 */
export const VENUE_SETTLED_LABEL = "Settled";

/**
 * #5811 — what a card says when the venue CLOSED the contest with no winner:
 * a draw, a no contest, a split settlement. Production 2026-09-30, `/sports`
 * at 390px: Visconde v Bulaid (15320964, UFC, `suspended`, no score) sat under
 * "Live & Paused" reading "No result reported" hours after Kalshi finalized
 * both fight markets as `scalar`. Nothing named a winner, so `venue_settled`
 * was rightly false, and the card had no end state to give.
 *
 * Read off the producer's `venue_closed_no_winner` (live's PR #9821: every
 * market on a scoreless row carries #7035's `venue_voided` stamp and no
 * outcome from any source is a winner). The key is PRESENT ONLY WHEN TRUE —
 * absent means "not established", never "still going".
 */
export const VENUE_CLOSED_NO_WINNER_LABEL = "Ended · no winner";

/**
 * The sentence behind {@link VENUE_SETTLED_LABEL}, on the `title` where
 * `SUSPENDED_DESCRIPTION` sits — standing notice 34 keeps the explanation off
 * the page body, and this state needs one more than most: a reader who watched
 * the badge say "No result reported" yesterday is owed the reason it no longer
 * does.
 */
export const VENUE_SETTLED_DESCRIPTION =
  "The markets on this match have been settled.";

/**
 * What the hero says INSTEAD of {@link SUSPENDED_LABEL} when the venue has
 * already graded the match — or `null` when it has not, which is the caller's
 * signal to keep the sentence it was printing.
 *
 * ── #6381: THE PAGE DENIED A RESULT IT WAS DRAWING ONE SCREEN BELOW ──
 *
 * `/events/15310639` (Liverpool FC v Fulham FC, tier 1) served `scheduled`,
 * both scores null and the hero badge "No result reported", while its own
 * markets on the same payload read `Correct Score · Draw 0-0 · Won`, graded
 * three days earlier. 1,471 events all-time make that contradiction; 68 of them
 * also hold the score.
 *
 * ⚠️ THIS DOES NOT TOUCH {@link hasNoReportedResult}, AND THAT IS THE DESIGN.
 * That predicate is shared card vocabulary keyed on status and time alone
 * (#3211), and the producer's guard reddens if it grows a fourth arm. Every
 * other consumer of the page's `isSuspended` — the suppressed countdown
 * (#3211), the suppressed projected final (#5257), the map's past-tense marks
 * (#5206) — is still RIGHT about a venue-settled match: there is nothing left
 * to forecast and no update to promise. Only the SENTENCE was wrong, so only
 * the sentence moves.
 *
 * The result is printed VERBATIM. It is an outcome name, not a score, and its
 * shape is the sport's: `"Draw 0-0"`, `"Brighton & Hove Albion wins 5-0"`,
 * `"Aryna Sabalenka wins 2-0"` (sets). The producer already refused the
 * lookalikes — `1st Half Correct Score`, `First Team to Score` — by
 * segment-exact market name, and both of those were live on the specimen event
 * itself, so a client that re-derived anything here would be the second place
 * that judgement lives and the first place it drifts.
 *
 * #6739 — A MATCH WITH NO GRADED SCORE STILL NAMES ITS WINNER, where the venue
 * settled one outright: the producer falls back to the graded full-scope
 * moneyline and sends `"Fiona Crawley wins"`, so the tennis shape reads
 * "Settled · Fiona Crawley wins" rather than the badge alone. That shape is
 * the majority — 265 of the 1,121 graded `suspended` events name a winner and
 * only 56 name a score.
 *
 * The badge STILL stands alone when nothing graded the whole contest: 16 prop
 * grades settle an event without ever saying who won it. Deliberately not
 * "Settled · no result": on a page whose sibling states print real scorelines,
 * "no result" invites the reader to supply one. Saying less is the only way to
 * say nothing false.
 */
export function venueSettledSummary(
  venueSettled: boolean | null | undefined,
  venueSettledResult: string | null | undefined,
  /** #5811 — {@link VENUE_CLOSED_NO_WINNER_LABEL}. A graded winner wins. */
  venueClosedNoWinner?: boolean | null,
): string | null {
  if (!venueSettled) {
    return venueClosedNoWinner === true ? VENUE_CLOSED_NO_WINNER_LABEL : null;
  }
  const result = venueSettledResult?.trim();
  return result ? `${VENUE_SETTLED_LABEL} · ${result}` : VENUE_SETTLED_LABEL;
}

/**
 * #9798 — did the venue close this match with NO winner (a void: walkover,
 * withdrawal, a match never played)? The same rule {@link venueSettledSummary}
 * applies to pick {@link VENUE_CLOSED_NO_WINNER_LABEL}: a graded winner wins.
 *
 * Its own answer, not `venueSettledSummary(...) !== null`, because the two
 * mean opposite things to a market row. A venue-settled match's legs carry
 * their grades; a voided match's legs were paid out at the void price
 * (`is_winner=false` on BOTH sides, probability 0.5), so reading them as
 * graded prints "Lost" beside every player — `/events/15321431` did exactly
 * that at 390px on 2026-09-30, four "Lost"s under an "Ended · no winner" pill.
 */
export function isVenueVoided(
  venueSettled: boolean | null | undefined,
  venueClosedNoWinner: boolean | null | undefined,
): boolean {
  return !venueSettled && venueClosedNoWinner === true;
}

/**
 * Which side a surface paints FIRST when it prints a pair of scores.
 *
 * Not a preference and not a style token — a fact about a specific component,
 * which each caller reads off its own markup and passes in.
 */
export type ScoreOrder = "away-home" | "home-away";

/**
 * The one line every card prints for a suspended event — ONE function, because
 * CERT-786 blocked on four surfaces reading this state four different ways and
 * three of them not reading it at all.
 *
 * It carries the LAST SCORE when there is one, and that is the substance of the
 * fix rather than a decoration. The badge alone says what is not known; the
 * score says what is, and the pair is the whole honest statement a suspended
 * match can make: play reached 1-2 and nothing since has spoken. A card that
 * printed only "No result reported" beside two visible team crests invites the
 * reader to supply the missing half themselves.
 *
 * SIDE ORDER FOLLOWS THE SURFACE, and is therefore an argument (#2786).
 *
 * It was a hardcoded away-home, justified as "matching every card in the app".
 * That premise was measured and is FALSE for three of the four callers: the
 * shared `EventCard` prints home-away in its FINAL block, its live scores and
 * its `Proj` footer; `FeedCard` prints `{home} - {away}` in the very SAME SLOT
 * this string occupies, so a live 3-6 became "last score 6-3" the moment the
 * match stopped, with no change in play; and the event page's hero stacks home
 * above away. Only the Discover card paints away first, and it still does.
 *
 * On production 2026-09-03 that shipped an inverted score: event 15293347
 * (`home_score=3`, `away_score=6`) rendered "last score 6-3" on a card listing
 * the HOME team directly above it, one glance from its settled twin's "3 – 6".
 *
 * So the shared string is still one string — but the ORDER it prints is the
 * order the surface around it already uses, because the alternative is a
 * function that standardises the wrong half and makes each card contradict
 * itself. The state exists to refuse a quiet lie; an inverted score is one.
 *
 * The parameter is REQUIRED on purpose: a new caller must state what its own
 * card does rather than inherit a default that may not be true of it.
 *
 * A partial line (one side scored, the other null) prints the badge alone. Half
 * a score under a "last score" label is the same partial-line trap that graded
 * the CERT-752 specimen 1.0/0.0, told smaller.
 */
export function suspendedSummary(
  awayScore: number | null | undefined,
  homeScore: number | null | undefined,
  order: ScoreOrder,
  stoppage?: string | null,
): string {
  // #8810 — the authority's own word outranks our silence, the way the venue's
  // grade does (#6381). `stoppage` is `authorityStoppageLabel`'s answer
  // (`lib/gameTimeLabel`, the one home for reading ESPN's detail string), never
  // a raw period: callers resolve it there and pass the label.
  const label = stoppage || SUSPENDED_LABEL;
  if (awayScore == null || homeScore == null) return label;
  // #8960 — ESPN publishes 0-0 for both sides of a postponed fixture. Under a
  // stoppage word that pair is filler, not a last score; a non-zero pair
  // (stopped mid-match) is real and still prints.
  if (stoppage && !scoresShowPlay(awayScore, homeScore)) return label;
  const [first, second] =
    order === "home-away" ? [homeScore, awayScore] : [awayScore, homeScore];
  return `${label} · last score ${first}-${second}`;
}

/** Either side has scored — the scores-only play evidence (#8960's refusal). */
export function scoresShowPlay(
  awayScore: number | null | undefined,
  homeScore: number | null | undefined,
): boolean {
  return (awayScore ?? 0) > 0 || (homeScore ?? 0) > 0;
}


/**
 * The sentence behind a stoppage label (`authorityStoppageLabel`), where
 * `SUSPENDED_DESCRIPTION` would sit — which says no source reported anything,
 * and is false about a match its authority reported stopped. `null` when there
 * is no stoppage label.
 */
export function authorityStoppageDescription(
  stoppage: string | null | undefined,
): string | null {
  return stoppage ? `This match has been ${stoppage.toLowerCase()}.` : null;
}

/**
 * The word the phase badge prints when an event is NOT live, NOT final and NOT
 * {@link hasNoReportedResult} — i.e. the branch that speaks about its START.
 *
 * ── #6031: THE TWO-HOUR HOLE ──
 *
 * `startedWithoutResult` only fires past {@link UPCOMING_GRACE_MS}, so a
 * `scheduled` row between its own kickoff and the two-hour mark is neither live
 * nor "no result reported" — and the badge's old inline ternary
 * (`countdown && !hasStarted ? … : "Pregame"`) sent it to the literal word
 * **Pregame**. #3211 had already fixed the louder half of that lie by
 * suppressing the countdown, which left the page suppressing a countdown to a
 * moment in the past while still calling the match pregame, directly above a
 * chart labelled "Since Start". Measured on production 2026-09-13: event
 * 15308588 (Barcelona v Delfin), 77 minutes past its served kickoff
 * (`artifacts/live-216/barcelona-delfin-pregame-0010Z.png`).
 *
 * EVERY match passes through this window — a row is `scheduled` until a source
 * flips it to `live` — so this is the badge a reader sees when they tap a card
 * at kickoff, not a rare tail state. It lasts seconds where ESPN anchors the
 * fixture and up to the full two hours where nothing does (tennis, #2700).
 *
 * ⚠️ THE GRACE IS NOT THE BUG AND MUST NOT BE WIDENED TO CLOSE THIS. Making
 * `startedWithoutResult` fire sooner would print "No result reported" over a
 * match twenty minutes in, which is false and is the precise claim the grace
 * exists to refuse. The repair is the WORD, and only the word.
 *
 * "Started" and not "Underway"/"In progress": `hasStarted` is
 * `commence_time <= now` and nothing more, so the only thing this branch has
 * standing to say is that the scheduled start has passed. The stronger words
 * assert play is happening, which is exactly what no source has told us — that
 * is why the row is still `scheduled` and why the badge is amber rather than
 * the live branch's pulsing emerald.
 *
 * Lives here rather than inline for the reason #5885 moved `hasStarted` into
 * `pageLiveClaimIsUnbacked`: a Next.js page carries no named exports, so a
 * ternary in the JSX is a decision no test can hold.
 *
 * #9634 — `heldByServer` ({@link serverHeldPastKickoff}): the server has said
 * this match has NOT begun though its stamp is hours past, so "Started" would
 * trade "No result reported" for a different false claim. It is not started;
 * it is pregame.
 */
export function startBadgeLabel(
  hasStarted: boolean,
  countdown: string | null | undefined,
  heldByServer: boolean = false,
  playedBeforeClock: boolean = false,
  withinTipoffGrace: boolean = false,
): string {
  if (hasStarted && !heldByServer) {
    return withinTipoffGrace ? "Starting soon" : "Started";
  }
  // #9780 — games already on the board: only print "Paused" when an authority stoppage says so.
  if (playedBeforeClock) return countdown ? `Resumes in ${countdown}` : "Resumes soon";
  return countdown ? `Starts in ${countdown}` : "Pregame";
}

/**
 * #9780 — AN INTERRUPTED MATCH: THE CLOCK SAYS LATER, THE BOARD SAYS PLAYED.
 *
 * Lehecka v Bergs (`/events/15320485`, 2026-09-30) played a set, 6-3, and was
 * stopped; ESPN moved the rest of it to Oct 1 05:00Z. The row carried that
 * future `commence_time` beside a linescore of `[[6, 3]]`, and the hero read
 * "Starts in 14h 13m" with no score — a match a set in, announced as not begun.
 *
 * A game on the board is evidence the match has been played; a future clock on
 * such a row can only be the resumption. Same "has it produced a game at all"
 * test as `liveHeroGamesLine`: `[[0, 0]]` is not play. A finished match is
 * never interrupted — it has a result.
 */
export function playedBeforeItsClock(input: {
  hasStarted: boolean;
  isFinished: boolean;
  linescore?: { sets?: [number, number][] | null } | null;
}): boolean {
  if (input.hasStarted || input.isFinished) return false;
  const sets = input.linescore?.sets ?? [];
  return sets.some(([home, away]) => home > 0 || away > 0);
}

/**
 * Whether the hero's blend caption must drop the word "Live" (#2800).
 *
 * ── WHY AN AGE TEST ALONE CANNOT ANSWER THIS ──
 *
 * #5069 removed "Live" from a blend past its own freshness boundary, and the
 * boundary it spends is an AGE (`heroStampIsStale(stamp, "price")`, 120s). That
 * is the right test for a source that went dark. It cannot see the other way a
 * number stops being current: a price that is rewritten punctually with an
 * IDENTICAL value.
 *
 * Measured on production 2026-09-14 07:26Z, `/events/15312054` (Peliwo v
 * Ziegann, ATP): `live_probability_pinned` read `{pinned: true, probability:
 * 0.99, observations: 84, span_seconds: 5247}` — 84 reads over 87 minutes, all
 * 0.99, over a chart flat at 99% for the whole match. The page's own age badge
 * said `1m ago`, so `heroStampIsStale` was FALSE and the caption said
 * "Live · Bain Luck blend" — one line under a phase badge that already said
 * "No result reported". A frozen price that is refreshed on schedule is new and
 * unchanging at once, so it is permanently fresh to an age test.
 *
 * ── THE RULE IS ALREADY WRITTEN, ONE CONSUMER OVER ──
 *
 * `LiveAgeStamp` takes `claimWithdrawn` and comments it "#5459 — a withdrawn
 * claim takes the stale presentation whatever the age says. OR rather than a
 * replacement: an old number is still old when nobody withdrew anything." This
 * is that same OR, for the caption, which `page.tsx:356` should already have
 * covered: `effectivelyLive` exists so that "everything on this page that
 * ASSERTS motion reads this", and "Live · Bain Luck blend" asserts motion. The
 * caption was simply not on that list.
 *
 * ── WHAT THIS DELIBERATELY DOES NOT DO ──
 *
 * It does not withdraw the number. Standing notice 34 and #5069 both say the
 * repair is removing a word rather than adding a sentence, and a pinned match
 * is not the same state as a `suspended` one: the venue still lists it and the
 * book is still quoted at 0.99, so blanking the hero would assert LESS than we
 * know. `status='suspended'` keeps its own `No price` answer, reached through
 * `isLive === false`, and is untouched here.
 *
 * Lives here rather than inline for the same reason as {@link startBadgeLabel}:
 * a Next.js page carries no named exports, so a conjunction spelled in the call
 * is a decision no test can hold.
 */
export function blendCaptionIsStale(
  stampIsStale: boolean,
  liveClaimUnbacked: boolean,
): boolean {
  return stampIsStale || liveClaimUnbacked;
}

/**
 * The section a status belongs to on every grid surface that groups events.
 *
 * `suspended` returns "live" — NOT because a suspended match is being played,
 * but because the three buckets answer "has this happened yet?" and the honest
 * answer for a suspended row is the same as a live one: it started, it has not
 * finished. Filing it under "upcoming" (which is where every surface put it by
 * falling through) claims it has not started; filing it under "finished" claims
 * a result. Both are the lie this state exists to refuse.
 *
 * The section TITLE changes when the bucket holds one — see
 * `liveSectionTitle` — so the header does not claim "Live Now" over a match
 * nobody is watching.
 *
 * ── #3211: `commenceTime` IS OPTIONAL AND THAT IS A COMPROMISE, NOT A DEFAULT ──
 *
 * A `scheduled` row past its own kickoff belongs in the same bucket for exactly
 * the reason `suspended` does: "upcoming" claims it has not started, and it
 * has. But answering that needs the row's TIME, which the original signature
 * did not take.
 *
 * Callers that omit it get the old behaviour — such a row falls through to
 * "upcoming" — and that is deliberately not an error, because the surfaces
 * whose backend window cannot yet return one of these rows (Discover and the
 * feed sections, whose candidate window is unchanged by #3211) would otherwise
 * be forced to pass a time in order to enable a branch nothing can reach. The
 * three surfaces that CAN reach one pass it: `lib/sports/leagueSections`,
 * `app/my-stuff` and this module's own guard.
 *
 * ⚠️ So the omission is a live edge: when the feed's window is widened, its
 * `eventSectionKey` call is the second half of that change.
 * `__tests__/lib/startedWithoutResultIsNotUpcoming3211.test.ts` pins BOTH arms
 * so neither can be altered by accident.
 *
 * ── #7112: THE PREMISE ABOVE EXPIRED FOR ONE ROW, AND ONLY THAT ONE ──
 *
 * "Filing it under finished claims a result" is the sentence this function
 * opens with, and it was true of every row it could see. It stopped being true
 * of the rows #6381/#6739/#7070 taught the CARD to speak for: the venue graded
 * the full contest, and the card is already printing `Settled · Blanch wins`
 * over the reader's head. Filing THAT row under "finished" claims nothing the
 * page is not already saying out loud.
 *
 * Measured on production 2026-09-19 03:03Z, `/sports/tennis_atp` at 390px:
 * four such rows sat under a heading reading `Live & Paused 6`, ABOVE the two
 * matches actually being played, and the page rendered no Finished section at
 * all. The card read `venue_settled`; the bucket read `status`. Two predicates
 * for one question, which is how they came to disagree (#7112).
 *
 * 🔴 THE ARM IS `EventCard`'s OWN CONJUNCTION, NOT A SECOND READING OF IT:
 * `hasNoReportedResult(...) && venueSettledSummary(...) !== null`, the pair
 * `EventCard.tsx` computes to decide whether to print the sentence. It is
 * evaluated HERE — from the two raw fields — rather than taking a caller's
 * boolean, so a surface cannot pass its own idea of "settled" and reintroduce
 * the drift this fixes.
 *
 * ⚠️ `venueSettledSummary(…) !== null` is, TODAY, exactly `!!venue_settled` —
 * the result string only decides whether the sentence carries a winner, never
 * whether there is one. So a mutant that collapses it to the boolean survives,
 * and that is an equivalence rather than a hole in the suite. It is written the
 * long way on purpose: the claim this rung makes is "the bucket is whatever the
 * CARD's sentence says", and that stays true for free if
 * `venueSettledSummary` ever gains a rung (a contradicted grade returning null
 * is the obvious one). Do not "simplify" it to the flag — that is the second
 * predicate coming back.
 *
 * The `hasNoReportedResult` half is what keeps the arm off every other row:
 * a `status === "live"` row is false there and cannot be moved by a stray flag,
 * and a `scheduled` row inside the grace window is false there too. The bare
 * ladder is therefore UNCHANGED for every caller that passes no settlement —
 * `suspendedIsFirstClassCert786.test.ts` and
 * `startedWithoutResultIsNotUpcoming3211.test.ts` pin that, and neither moved.
 *
 * Passed by the two LEAGUE-PAGE callers, which read `Event` and so can carry
 * the keys: `lib/sports/leagueSections` (the bucket a reader sees) and
 * `lib/sports/leagueHorizon` (whose docblock states it must agree with that
 * bucket — a settled match is not "the league is playing right now"). #5811:
 * `FeedEventData` gained the keys (live's #9728), and the feed's two callers
 * now pass them through `feedEventSectionKey` in `lib/feedSections` — the
 * second half named here. My Stuff still passes nothing and is unaffected.
 *
 * ── #9265: A CALLED-OFF GAME WAS NEVER STARTED, SO IT IS NOT "PAUSED" ──
 *
 * The opening premise — a suspended row "started, it has not finished" — is
 * false for the row whose authority told us it was called off. Production
 * 2026-09-28 02:2xZ, `/sports/baseball_mlb` at 390px: the page opened on
 * `Live & Paused 1`, and the one card under it (Orioles @ Yankees, 15319530,
 * `espn.period: "Postponed"`, no score) read `Postponed · Sep 27`. Nothing on
 * the page was live or paused.
 *
 * `settlement.stoppage` is `authorityStoppageLabel`'s answer (the #8810
 * allowlist in `lib/gameTimeLabel`, the one home for reading `espn.period`),
 * resolved by the caller and passed as the LABEL — the same contract
 * `suspendedSummary` takes, and the reason this module still imports nothing.
 * A labelled suspended row files under "finished": the question is settled
 * for today, and the card above the heading already says why in the
 * authority's own word, so the bucket claims no result the card does not.
 *
 * Keyed on `isSuspendedStatus` so the label can only re-file a row the ladder
 * already put in the live bucket for want of an answer: a stray word on a
 * `live` row cannot move it. Passed by the same two league-page callers as
 * #7112's settlement; the feed and My Stuff pass nothing and are unaffected.
 */
/**
 * #14177 (Decision 520: A + Fable call 67) — mirrors `SPORT_MAX_DURATIONS` in
 * `backend/app/tasks/config.py` so a game we have stopped hearing about ages out
 * of "Live Now" at its sport's longest plausible length. Kept sorted by prefix
 * match + fallback key and verified by `noFakePaused520A_14177.test.tsx`.
 */
export const SPORT_MAX_DURATION_HOURS: Record<string, number> = {
  tennis: 6.0,
  basketball: 3.5,
  baseball: 5.0,
  americanfootball: 4.5,
  icehockey: 3.5,
  mma: 4.0,
  boxing: 3.0,
  golf: 8.0,
  lacrosse: 3.0,
  default: 4.0,
};

/** Multi-day silent lengths retained from #14134 / 520: A Rule 3 (hours). */
export const SILENT_CRICKET_TEST_HOURS = 132;
export const SILENT_GOLF_HOURS = 108;

/** Source-reported stoppage lengths under 520: A Rule 5 (hours). */
export const SOURCE_STOPPAGE_TENNIS_HOURS = 30;
export const SOURCE_STOPPAGE_CRICKET_OTHER_HOURS = 12;
export const SOURCE_STOPPAGE_DEFAULT_HOURS = 6;

const HOUR_MS = 60 * 60 * 1000;

function matchSportDurationPrefix(sportKey: string | null | undefined): string {
  const normalized = (sportKey ?? "").trim().toLowerCase();
  if (!normalized) return "default";
  if (normalized.startsWith("americanfootball")) return "americanfootball";
  if (normalized.startsWith("icehockey")) return "icehockey";
  if (normalized.startsWith("basketball")) return "basketball";
  if (normalized.startsWith("baseball")) return "baseball";
  if (normalized.startsWith("tennis")) return "tennis";
  if (normalized.startsWith("mma")) return "mma";
  if (normalized.startsWith("boxing")) return "boxing";
  if (normalized.startsWith("golf")) return "golf";
  if (normalized.startsWith("lacrosse")) return "lacrosse";
  return "default";
}

/** Longest plausible length (ms) for a game with NO score-source stoppage word. */
export function silentGameMaxDurationMs(sportKey?: string | null): number {
  const normalized = (sportKey ?? "").trim().toLowerCase();
  if (normalized.startsWith("cricket") && normalized.includes("test")) {
    return SILENT_CRICKET_TEST_HOURS * HOUR_MS;
  }
  if (normalized.startsWith("golf")) {
    return SILENT_GOLF_HOURS * HOUR_MS;
  }
  const key = matchSportDurationPrefix(normalized);
  return (SPORT_MAX_DURATION_HOURS[key] ?? SPORT_MAX_DURATION_HOURS.default) * HOUR_MS;
}

/** Longest live-section length (ms) when a score source reported a resumable stoppage (#14134 / Rule 5). */
export function sourceStoppageMaxDurationMs(sportKey?: string | null): number {
  const normalized = (sportKey ?? "").trim().toLowerCase();
  if (normalized.startsWith("cricket")) {
    return normalized.includes("test")
      ? SILENT_CRICKET_TEST_HOURS * HOUR_MS
      : SOURCE_STOPPAGE_CRICKET_OTHER_HOURS * HOUR_MS;
  }
  if (normalized.startsWith("golf")) {
    return SILENT_GOLF_HOURS * HOUR_MS;
  }
  if (normalized.startsWith("tennis")) {
    return SOURCE_STOPPAGE_TENNIS_HOURS * HOUR_MS;
  }
  const silentMs = silentGameMaxDurationMs(normalized);
  return Math.max(SOURCE_STOPPAGE_DEFAULT_HOURS * HOUR_MS, silentMs);
}

/**
 * #14177 (520: A) — has a silent or source-stopped row aged out of "Live Now"?
 */
export function isAgedOutWithoutResult(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  sportKey?: string | null,
  now: number = Date.now(),
  opts?: {
    servedStartedWithoutResult?: boolean | null;
    stoppage?: string | null;
    sourceStoppage?: string | null;
    venueSettled?: boolean | null;
    venueSettledResult?: string | null;
    venueClosedNoWinner?: boolean | null;
  } | null,
): boolean {
  if (!hasNoReportedResult(status, commenceTime, now, opts?.servedStartedWithoutResult)) {
    return false;
  }
  if (opts?.stoppage && isSuspendedStatus(status)) return false;
  const venue_closed_no_winner = opts?.venueClosedNoWinner;
  if (
    opts &&
    venueSettledSummary(
      opts.venueSettled,
      opts.venueSettledResult,
      venue_closed_no_winner,
    ) !== null
  ) {
    return false;
  }
  if (!commenceTime) return false;
  const startedMs = new Date(commenceTime).getTime();
  if (!Number.isFinite(startedMs)) return false;
  const elapsedMs = now - startedMs;
  const boundMs = opts?.sourceStoppage
    ? sourceStoppageMaxDurationMs(sportKey)
    : silentGameMaxDurationMs(sportKey);
  return elapsedMs > boundMs;
}

/**
 * #14177 (520: A Rule 3) — true when a row with no score/result has NO source-reported
 * stoppage word and is still within its sport's longest plausible length: sits
 * under "Live Now" and draws as live with no score (never "Paused").
 */
export function isSilentGameWithinLiveWindow(
  status: string | null | undefined,
  commenceTime: string | null | undefined,
  sportKey?: string | null,
  now: number = Date.now(),
  opts?: {
    servedStartedWithoutResult?: boolean | null;
    stoppage?: string | null;
    sourceStoppage?: string | null;
    venueSettled?: boolean | null;
    venueSettledResult?: string | null;
    venueClosedNoWinner?: boolean | null;
    awayScore?: number | null;
    homeScore?: number | null;
  } | null,
): boolean {
  if (!hasNoReportedResult(status, commenceTime, now, opts?.servedStartedWithoutResult)) {
    return false;
  }
  if (scoresShowPlay(opts?.awayScore, opts?.homeScore)) return false;
  if (opts?.stoppage || opts?.sourceStoppage) return false;
  const venue_closed_no_winner = opts?.venueClosedNoWinner;
  if (
    opts &&
    venueSettledSummary(
      opts.venueSettled,
      opts.venueSettledResult,
      venue_closed_no_winner,
    ) !== null
  ) {
    return false;
  }
  if (!commenceTime) return false;
  const startedMs = new Date(commenceTime).getTime();
  if (!Number.isFinite(startedMs)) return false;
  const elapsedMs = now - startedMs;
  if (elapsedMs < 0) return false;
  return elapsedMs <= silentGameMaxDurationMs(sportKey);
}

export function eventSectionKey(
  status: string | null | undefined,
  commenceTime?: string | null,
  now: number = Date.now(),
  settlement?: {
    venue_settled?: boolean | null;
    venue_settled_result?: string | null;
    /** #5811 — see {@link VENUE_CLOSED_NO_WINNER_LABEL}. */
    venue_closed_no_winner?: boolean | null;
    stoppage?: string | null;
    /** #14177 — resumable stoppage word from `authoritySourceStoppageLabel`. */
    source_stoppage?: string | null;
    /** #14177 — sport key used for `SPORT_MAX_DURATION_HOURS` silent-game aging. */
    sport?: string | null;
    /** #9634 — the served `started_without_result`, when the payload has it. */
    started_without_result?: boolean | null;
  } | null,
): "live" | "finished" | "upcoming" {
  const served = settlement?.started_without_result;
  if (settlement?.stoppage && isSuspendedStatus(status)) return "finished";
  if (
    settlement &&
    hasNoReportedResult(status, commenceTime, now, served) &&
    venueSettledSummary(
      settlement.venue_settled,
      settlement.venue_settled_result,
      settlement.venue_closed_no_winner,
    ) !== null
  ) {
    return "finished";
  }
  if (isFinishedStatus(status)) return "finished";
  if (
    isAgedOutWithoutResult(status, commenceTime, settlement?.sport, now, {
      servedStartedWithoutResult: served,
      stoppage: settlement?.stoppage,
      sourceStoppage: settlement?.source_stoppage,
      venueSettled: settlement?.venue_settled,
      venueSettledResult: settlement?.venue_settled_result,
      venueClosedNoWinner: settlement?.venue_closed_no_winner,
    })
  ) {
    return "finished";
  }
  if (status === "live" || isSuspendedStatus(status)) return "live";
  if (startedWithoutResult(status, commenceTime, now, served)) return "live";
  return "upcoming";
}

/**
 * #14177 (Decision 520: A Rule 1) — no section anywhere is named for paused
 * games. Any section-level distinction belongs on the individual card that
 * received a score-source stoppage word.
 */
export function liveSectionTitle(_hasSuspended: boolean = false): string {
  return "Live Now";
}
