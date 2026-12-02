/**
 * ux/1058 — #2948: A LEAGUE PAGE PUTS THE GAMES YOU CAN STILL WATCH FIRST.
 *
 * ═══ WHAT ALEX SAW, MEASURED ═══
 *
 * `/sports/tennis_atp_us_open`, during the US Open. The header promised
 * "Upcoming games with win probabilities" and the first sixteen cards were
 * finished matches; the LIVE Zverev match was card 17 of 29, at y=1651px. Every
 * card carrying a win probability sat below every card that did not.
 *
 * `app/sports/[key]/page.tsx` was 125 lines and rendered `events.map(...)` over
 * `fetchEvents(...)` with **no sort, no filter and no grouping**. So the render
 * order was `/api/events`'s order, which is `commence_time` ASCENDING — and a
 * finished match's commence_time is in the past while an upcoming one's is in
 * the future, so on that endpoint **every completed game precedes every
 * upcoming game by construction**. Not a bad afternoon's data: a property of
 * the ordering, on every league page, every day that has had a game finish.
 *
 * Re-measured on production 2026-09-04 while building the repair: 32 events,
 * **17 completed then 15 scheduled**, still perfectly ascending. The defect had
 * grown by one card since it was filed.
 *
 * ═══ WHY THIS IMPORTS `eventSectionKey` RATHER THAN ASKING ABOUT STATUS ═══
 *
 * 🔴 THE LOAD-BEARING PARAGRAPH. "Which bucket is this event in" already has an
 * owner — `lib/eventState.ts`, whose docblock says it exists because
 * `suspended` (live/048) landed in a vocabulary that every surface had been
 * reading with its own inline `=== "closed"` chain, and every one of those
 * chains fell through to "upcoming" — so a rain-delayed match advertised itself
 * as about to begin.
 *
 * A census of that authority's callers found exactly two — `lib/feedSections.ts`
 * (which serves `/sports`) and `app/my-stuff/page.tsx` — against a docblock
 * saying it is "Shared by `/sports`, the category grids and My Stuff so the
 * three cannot drift". This page was the surface doing neither. So the repair
 * is to join the authority, not to write a third partition: `suspended` reaches
 * the live bucket here for free, and can never be filed under Finished.
 *
 * ═══ WHY FINISHED SITS LAST, WHEN `/sports` TODAY PUTS IT SECOND ═══
 *
 * ⚠️ #2948 names `/sports` as a control. On master that control is half-wrong on
 * this very axis: `feedSections.ts` pushes "Just Happened" ABOVE "Upcoming".
 * The ordering followed here is Alex's D54 = A — results go below the games
 * still to play — which is what `app/my-stuff/page.tsx` already does
 * (live → upcoming → Recently Completed), what `/tournaments/[slug]` already
 * does ("Finished ones move to Finished, below"), and what ux/1053 built for
 * `/sports` itself. The section is titled "Finished" to match ux/1053's wording
 * exactly, so the two surfaces cannot name one bucket two things.
 *
 * ═══ NO CLOCK, BY CONSTRUCTION — AMENDED BY #3211 ═══
 *
 * This module used to branch on nothing time-dependent, and said so. **It now
 * does**, and pretending otherwise would be the worse of the two.
 *
 * `eventSectionKey`'s newest rung is "a row that still says `scheduled` more
 * than two hours after its own kickoff is not upcoming", and that question has
 * no answer without a clock. So `now` is a PARAMETER with a `Date.now()`
 * default, never a read inside the loop: an injected anchor is what lets a test
 * assert the boundary from both sides, and gotcha #44's rule is *offset from a
 * fixed anchor*, not *never look at the time*.
 *
 * What has NOT changed is the scope: this module still only answers "which
 * bucket, and in what order within it". Ageing a result out remains a different
 * decision with a different owner (`lib/sports/finishedCardGuard.ts`), and this
 * module deliberately does not make it: a league page is where you go to see
 * what the league did.
 *
 * PURE and NON-MUTATING — the caller's array is never sorted in place.
 *
 * ═══ #3016 — A ROW THAT SAYS NOTHING ABOUT THE GAME SITS BELOW UPCOMING ═══
 *
 * The ladder files a match that kicked off and reported nothing under "live",
 * and it is right to: "upcoming" would claim it has not started and "finished"
 * would claim a result. But the page rendered that bucket first, so the cards
 * a reader met first were cards with nothing in them. Production 2026-11-08
 * 05:07Z, `/sports/soccer_other`: the page opened on `Live & Paused 24`. Its
 * first 13 cards were two club names and "No result reported", for games that
 * kicked off 3-5 hours earlier. The 11 games actually being played came after
 * them, and Upcoming after those.
 *
 * So the live bucket is split by what its card can show, not by status. A row
 * with no reported result AND no score
 * ({@link startedWithNothingToShow}) renders in its own section, titled in the
 * card's own words (`SUSPENDED_LABEL`), after Upcoming and before Finished. The
 * BUCKET is unchanged: the row is still the ladder's live row, never filed
 * Finished and never Upcoming, so `leagueHorizon` still reads it as the league
 * playing. Only where the page draws it moves.
 *
 * A paused match that HAS a score stays at the top: its card prints
 * `No result reported · last score 3-2`, it is the rain delay `live/048` made
 * the state for, and #3016 itself says real suspended rows must not be hidden.
 * The discriminator is emptiness, not status.
 */

import type { Event } from "@/lib/types";
import {
  eventSectionKey,
  hasNoReportedResult,
  isSilentGameWithinLiveWindow,
  liveSectionTitle,
  SUSPENDED_LABEL,
} from "@/lib/eventState";
import { authoritySourceStoppageLabel, authorityStoppageLabel } from "@/lib/gameTimeLabel";

/** The four buckets, in the order they are rendered. */
export type LeagueSectionKey = "live" | "upcoming" | "unreported" | "finished";

export interface LeagueSection {
  key: LeagueSectionKey;
  /** The heading the reader sees. */
  title: string;
  /** Ordered cards. Never empty — an empty bucket emits no section at all. */
  events: Event[];
}

/**
 * Milliseconds for an ISO string, or `null` when there is nothing trustworthy
 * to sort on.
 *
 * `new Date("").getTime()` is `NaN`, and a comparator that returns `NaN`
 * produces an implementation-defined order rather than an error — so an
 * undated row would silently scatter. Undated rows are collected explicitly and
 * placed last in both directions instead.
 */
function timeOf(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = new Date(iso).getTime();
  return Number.isFinite(t) ? t : null;
}

/**
 * When a finished game finished.
 *
 * `completed_at` before `commence_time`, because `lib/types.ts` says so at the
 * field itself: *"Authoritative finished-event date; prefer over commence_time
 * for FINAL cards to avoid rendering a stale/future date beside a Final badge"*
 * (Queue #189 §B). A game that started before midnight and ended after it sorts
 * by when it ENDED, which is what "most recent result" means to a reader.
 */
function finishedAt(event: Event): number | null {
  return timeOf(event.completed_at) ?? timeOf(event.commence_time);
}

/**
 * Compare two possibly-null instants, nulls last in both directions.
 *
 * Returning 0 for a genuine tie is load-bearing: `Array.prototype.sort` is
 * stable (ES2019), so equal-time rows keep the order the payload gave them
 * rather than being reordered by an arbitrary tiebreak. Seven of today's US
 * Open fixtures share one commence_time, so this is the common case, not an
 * edge one.
 */
function compareNullsLast(
  a: number | null,
  b: number | null,
  direction: 1 | -1,
): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return (a - b) * direction;
}

/**
 * The shared ladder, fed everything a league page's row can tell it.
 *
 * One function so `buildLeagueSections` and `needsWiderHorizon` cannot drift:
 * the horizon's docblock requires its partition to be the one the page renders.
 *
 * #9265 — the stoppage LABEL rides along with the row: a game ESPN called off
 * (`espn.period` "Postponed"/"Canceled") is not "Live & Paused". It is resolved
 * here through `authorityStoppageLabel`, the one home for reading
 * `espn.period`, and handed to the ladder as a label, never as a raw period.
 */
export function leagueSectionKey(
  event: Event,
  now: number = Date.now(),
): "live" | "finished" | "upcoming" {
  return eventSectionKey(event.status, event.commence_time, now, {
    ...event,
    stoppage: authorityStoppageLabel(event.espn?.period),
    source_stoppage: authoritySourceStoppageLabel(event.espn?.period),
  });
}

/**
 * #3016 — a row whose card can say nothing about the game: no result reported
 * and no score. See the module docblock.
 *
 * #14177 (520: A Rule 3): silent games WITHIN their sport's plausible length stay
 * under "Live Now" and draw like live games with no score, and active source-
 * reported stoppages stay under "Live Now". Rows PAST their sport length already
 * file into "finished" via `leagueSectionKey`.
 */
export function startedWithNothingToShow(
  event: Event,
  now: number = Date.now(),
): boolean {
  const stoppage = authorityStoppageLabel(event.espn?.period);
  const sourceStoppage = authoritySourceStoppageLabel(event.espn?.period);
  if (
    isSilentGameWithinLiveWindow(event.status, event.commence_time, event.sport, now, {
      servedStartedWithoutResult: event.started_without_result,
      stoppage,
      sourceStoppage,
      venueSettled: event.venue_settled,
      venueSettledResult: event.venue_settled_result,
      venueClosedNoWinner: event.venue_closed_no_winner,
    })
  ) {
    return false;
  }
  if (sourceStoppage) return false;
  return (
    hasNoReportedResult(event.status, event.commence_time, now, event.started_without_result) &&
    (event.home_score == null || event.away_score == null)
  );
}

/**
 * Split a league's events into the sections the page renders.
 *
 * Live keeps payload order — there is no "sooner" among games already being
 * played. Upcoming runs soonest-first; Finished runs most-recent-first. Both
 * match `app/my-stuff/page.tsx`, which is the closest sibling that partitions a
 * list of events on a page rather than sectioning a feed. #3016's unreported
 * rows run most-recent-kickoff-first, as Finished does: the game that just
 * happened is the one a reader is most likely looking for.
 *
 * An empty bucket emits no section, so a league with only scheduled games gets
 * exactly one heading rather than two empty ones.
 *
 * `now` is INJECTED — see the amended "no clock" note in the module docblock.
 */
export function buildLeagueSections(
  events: Event[],
  now: number = Date.now(),
): LeagueSection[] {
  const live: Event[] = [];
  const upcoming: Event[] = [];
  const unreported: Event[] = [];
  const finished: Event[] = [];

  for (const event of events) {
    // The shared ladder (live/048 + CERT-786 + #3211), not a third copy of it.
    // The TIME is passed because the ladder's newest rung needs it: a row that
    // still says `scheduled` hours after its own kickoff is not upcoming.
    //
    // #7112 — and the EVENT is passed for the rung after that: a row the venue
    // graded belongs under Finished, because the card above the heading is
    // already printing `Settled · Blanch wins`. The row is handed over whole so
    // the ladder reads the two raw keys itself; a boolean computed here would
    // be the second predicate whose drift from the card's is this issue.
    const section = leagueSectionKey(event, now);
    // #3016 — still the ladder's live row; only where the page draws it moves.
    if (section === "live" && startedWithNothingToShow(event, now)) unreported.push(event);
    else if (section === "live") live.push(event);
    else if (section === "finished") finished.push(event);
    else upcoming.push(event);
  }

  const upcomingSorted = [...upcoming].sort((a, b) =>
    compareNullsLast(timeOf(a.commence_time), timeOf(b.commence_time), 1),
  );
  const unreportedSorted = [...unreported].sort((a, b) =>
    compareNullsLast(timeOf(a.commence_time), timeOf(b.commence_time), -1),
  );
  const finishedSorted = [...finished].sort((a, b) =>
    compareNullsLast(finishedAt(a), finishedAt(b), -1),
  );

  const sections: LeagueSection[] = [];
  if (live.length > 0) {
    sections.push({
      key: "live",
      // The header reads the bucket rather than asserting "Live Now" over a
      // rain-delayed match — the same shared rule `/sports` and My Stuff use.
      // #3211: and over a match nobody ever reported starting, which reaches
      // this bucket for the same reason and must move the heading for it too.
      title: liveSectionTitle(
        live.some((e) => hasNoReportedResult(e.status, e.commence_time, now)),
      ),
      events: live,
    });
  }
  if (upcomingSorted.length > 0) {
    sections.push({ key: "upcoming", title: "Upcoming", events: upcomingSorted });
  }
  if (unreportedSorted.length > 0) {
    sections.push({ key: "unreported", title: SUSPENDED_LABEL, events: unreportedSorted });
  }
  if (finishedSorted.length > 0) {
    sections.push({ key: "finished", title: "Finished", events: finishedSorted });
  }
  return sections;
}

/**
 * ux/1282 — #3246: THE SUBTITLE NAMES ONLY THE SECTIONS THAT ARE ACTUALLY THERE.
 *
 * The header sentence was unconditional prose — "Win probabilities for live and
 * upcoming games. Finished games below." — beside a section list that has been
 * conditional since #2948. Measured on production at 390px, 2026-09-14:
 * `/sports/soccer_uefa_nations_league` printed the clause over `Upcoming 30` and
 * no finished section at all.
 *
 * ⚠️ THE TWO ARMS ARE DIFFERENT DEFECTS WITH ONE SYMPTOM, and only this one
 * covers both. #3246 was filed off tennis, where the finished bucket exists and
 * `/api/events` clips it at yesterday 00:00 — widening that floor (the issue's
 * option 2) fixes that arm. The soccer arm has nothing to widen TO: the league
 * holds 2 completed rows, both 2026-03-26, so it renders zero finished cards at
 * every floor short of six months. Any league in an off-season or between
 * international windows is in that state. Option 2 remains worth having for the
 * tennis arm and for reuniting this page with `/sport/{sport}/{league}`; it is
 * not what makes the sentence true.
 *
 * The #2948 comment on the sentence it replaced records the reasoning: the old
 * subtitle "was false of 17 of the 32 cards below it", so it was replaced with
 * one true of "every composition". The compositions that reasoning did not reach
 * are the ones where a promised bucket is EMPTY — which is most of the calendar
 * for most leagues.
 *
 * Derived from `sections` rather than from the raw events, deliberately: the
 * page renders `sections`, so reading the same value is the only way the
 * sentence and the headings cannot disagree. A second partition of `events`
 * here would be a third copy of the bucket rule (the module docblock's
 * load-bearing paragraph) and could drift from what is on screen.
 *
 * Returns "" when there is nothing to describe — an empty payload emits no
 * sections, and the empty state below it already says what the page is for.
 */
export function leagueSubtitle(sections: LeagueSection[]): string {
  // The card count, not just the key: `LeagueSection` documents that a section
  // is never emitted empty, and this function is the one place where trusting
  // that would put a promise on screen with nothing behind it. The predicate
  // that decides a sentence should not be the one borrowing an invariant.
  const has = (key: LeagueSectionKey) =>
    sections.some((s) => s.key === key && s.events.length > 0);
  const sentences: string[] = [];
  // One sentence for both, because they render as one list of games you can
  // still watch or still wait for, and a league mid-round has both.
  if (has("live") || has("upcoming")) {
    sentences.push("Win probabilities for live and upcoming games.");
  }
  if (has("finished")) {
    sentences.push("Finished games below.");
  }
  return sentences.join(" ");
}
