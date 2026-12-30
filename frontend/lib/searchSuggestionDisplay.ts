/**
 * Search-dropdown row presentation — the SINGLE source of truth for what a
 * typeahead suggestion says, shared by the desktop `SearchBar` and the phone
 * `MobileSearchOverlay` (#1620).
 *
 * Why this module exists: the two dropdowns are mutually exclusive by viewport
 * (`layout.tsx` mounts `MobileSearchTrigger` in a `md:hidden` container and
 * `SearchBar` in a `hidden md:block` one), and their row JSX was duplicated. So
 * #993 Slice A — "lead with the answer" — shipped to desktop and silently never
 * reached a single phone. Logic lives here; each component keeps its own classes
 * and sizing. A guard test asserts neither component re-implements any of this.
 *
 * PURE: no I/O, no React, no DB. `formatEventTime` takes an injectable clock so
 * tests never seed relative to `Date.now()` (gotcha #44).
 */
import type { TypeaheadSuggestion, TypeaheadOutcome, TeamSeasonAnswer, SearchCompletion } from "@/lib/api";
import { getEmojiForLeague, getLeagueDisplay } from "@/lib/sportCategories";
import { hasNoReportedResult, SUSPENDED_LABEL, venueSettledSummary } from "@/lib/eventState";
import { authorityStoppageLabel } from "@/lib/gameTimeLabel";
import { relatedGameListingText } from "@/lib/relatedGameListing";
import { withReaderZone } from "@/lib/readerClock";

/**
 * How many season facts a team row shows (T2-1 / #5058). Two, because two is
 * what the friend's task asks for — the win threshold and the playoff chance —
 * and a third would not survive a 390px row beside a logo and a type chip.
 */
export const TEAM_SEASON_ANSWER_LIMIT = 2;

/**
 * A movement arrow is only worth the pixels at >= 2 percentage points. Matches
 * the desktop threshold shipped with #993 Slice A.
 */
export const MOVEMENT_MIN_ABS = 0.02;

/** Words after which a year finishes the question rather than labelling a season:
 *  "How many Fed rate cuts in 2026?" read "How many Fed rate cuts in" (#8407). */
const YEAR_COMPLETES_AFTER =
  /\b(?:in|before|by|after|until|till|of|for|through|since|from|to|during)$/i;

/** Drop a trailing season label ("Oscars Best Picture 2027", "Premier League
 *  Winner 2026-27") — but keep a year the sentence needs ("…cuts in 2026"). The
 *  optional trailing `?` stays where it was; callers decide about it. */
export function stripSeasonYear(name: string): string {
  const m = name.match(/^(.*?)\s*\d{4}(?:-\d{2,4})?(\s*\??)$/);
  if (!m || YEAR_COMPLETES_AFTER.test(m[1])) return name;
  return m[1] + m[2].trim();
}

/** Strip a league playoff prefix and a trailing season year from a market name. */
export function formatFuturesName(name: string): string {
  const unprefixed = name.replace(/^(?:NBA|NHL|MLB|NFL|MLS|WNBA|PGA)\s+Playoffs?:\s*/i, "");
  // Only a year at the very end (no `?`) is a label here, as before.
  return (/\?\s*$/.test(unprefixed) ? unprefixed : stripSeasonYear(unprefixed)).trim();
}

/**
 * Kickoff, phrased by how soon it is: "Recently" once past, "In 45 min" inside
 * the hour, a bare clock time later TODAY, "Tomorrow 7:10 PM" on the next local
 * calendar day, otherwise a dated clock time.
 *
 * The bare time is gated on the calendar day, not on "under 24 hours": Friday
 * 7:10 PM seen on Thursday evening is under 24 hours away, and printing it as
 * "7:10 PM" beside tonight's live game read as tonight (#8513). Days are counted
 * between local midnights, so a 23- or 25-hour DST day still counts as one.
 *
 * `now` is injectable purely for tests; production callers omit it.
 */
export function formatEventTime(isoString: string, now: Date = new Date()): string {
  const date = new Date(isoString);
  const diffMs = date.getTime() - now.getTime();
  const diffHours = diffMs / (1000 * 60 * 60);

  if (diffHours < 0) return "Recently";
  if (diffHours < 1) return `In ${Math.round(diffHours * 60)} min`;

  const clock = withReaderZone(date.toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
  }), date);
  const dayOffset = Math.round(
    (new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime() -
      new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()) /
      (1000 * 60 * 60 * 24)
  );
  if (dayOffset === 0) return clock;
  if (dayOffset === 1) return `Tomorrow ${clock}`;

  return withReaderZone(date.toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }), date);
}

/**
 * #8538 — the icon a team row shows when it has no logo: its own sport's.
 *
 * Both dropdowns hardcoded 🏀, so Worcester Red Sox (`baseball_milb`) and 638
 * logo-less MLS clubs wore a basketball. The row already carries `sport_key`;
 * a key with no known sport gets the neutral 🏆, never another sport's ball.
 */
export function teamFallbackIcon(s: TypeaheadSuggestion): string {
  return getEmojiForLeague(s.sport_key ?? "");
}

/** The title line. Futures names get cleaned; everything else reads as sent. */
export function suggestionDisplayText(s: TypeaheadSuggestion): string {
  return s.type === "futures" ? formatFuturesName(s.text) : s.text;
}

/** The trailing type chip on the right of every row. */
export function suggestionTypeLabel(s: TypeaheadSuggestion): string {
  switch (s.type) {
    case "team":
      return "Team";
    case "event":
      return "Game";
    case "event_concept":
      return "Event";
    case "hub":
      return "Hub";
    default:
      return "Futures";
  }
}

export function completionTypeLabel(type: SearchCompletion["type"]): string {
  switch (type) {
    case "team":
      return "Team";
    case "event":
      return "Game";
    case "futures":
      return "Market";
  }
}

function normalizeCompletionKey(value: string): string {
  return value.toLowerCase().replace(/\s+/g, " ").trim();
}

/**
 * Keep lightweight catalog title completions that are not already identically
 * surfaced in the active entity suggestions list (840: D, #1620 shared surface).
 */
export function filterCatalogCompletions(
  completions: readonly SearchCompletion[],
  suggestions: readonly TypeaheadSuggestion[],
  limit = 5,
): SearchCompletion[] {
  const shownTitles = new Set(
    suggestions.map((s) => normalizeCompletionKey(suggestionDisplayText(s))),
  );
  const rawTitles = new Set(
    suggestions.map((s) => normalizeCompletionKey(s.text)),
  );
  const seen = new Set<string>();
  const kept: SearchCompletion[] = [];
  for (const item of completions) {
    const key = normalizeCompletionKey(item.text);
    if (!key || seen.has(key) || shownTitles.has(key) || rawTitles.has(key)) {
      continue;
    }
    seen.add(key);
    kept.push(item);
    if (kept.length >= limit) break;
  }
  return kept;
}

/** The answer carried by a futures suggestion (#993 Slice A). */
export interface FuturesAnswer {
  leader: TypeaheadOutcome & { probability: number };
  second: (TypeaheadOutcome & { probability: number }) | null;
  /** 24h move as a fraction; 0 when the payload carries none. */
  movement: number;
}

/**
 * Leader + runner-up for a futures suggestion, or `null` when nothing in the
 * payload is actually priced.
 *
 * Deliberately NOT coherence-checked. The live payload does contain incoherent
 * fields ("MLB: Next Red Sox Manager" returns three outcomes at 100%) — that is
 * gap-list K6, owned by calibration/data, and desktop already displays it.
 * Suppressing it here would also hide legitimate independent-binary fields,
 * which genuinely sum over 100% (gotcha #23).
 */
export function futuresAnswer(s: TypeaheadSuggestion): FuturesAnswer | null {
  // #10298: a game listing beside its own game row answers nothing here, or the
  // dropdown prints two favourites for one game.
  if (relatedGameListingText(s.related_game_listing)) return null;
  const priced = (s.top_outcomes ?? []).filter(
    (o): o is TypeaheadOutcome & { probability: number } => o.probability != null
  );
  if (priced.length === 0) return null;
  return {
    leader: priced[0],
    second: priced[1] ?? null,
    movement: priced[0].movement ?? 0,
  };
}

/**
 * How many rows in a dropdown are actually leading with an answer (#993 Slice A
 * exposure). Shared so the desktop and phone surfaces count the SAME thing —
 * previously only desktop counted at all, which is part of why nobody noticed
 * phones had never received the feature.
 */
export function countAnswersShown(suggestions: TypeaheadSuggestion[]): number {
  return suggestions.filter((s) => s.type === "futures" && futuresAnswer(s) !== null).length;
}

/** Whether a movement value clears the display threshold. */
export function isMovementWorthShowing(movement: number): boolean {
  return Math.abs(movement) >= MOVEMENT_MIN_ABS;
}

/** Percentage integer for display, e.g. 0.6721 -> 67. */
export function toPercent(probability: number): number {
  return Math.round(probability * 100);
}

/**
 * The whole percent to print for a suggested outcome (#14707): the server's
 * own when it sent one, so the dropdown agrees with the page it opens.
 */
export function outcomePercent(o: FuturesAnswer["leader"]): number {
  return o.rendered_percent ?? toPercent(o.probability);
}

/**
 * What the second line of a row should say. `null` means the row has no
 * subtitle and must render no empty line.
 */
export type SuggestionSubtitle =
  | { kind: "event-time"; text: string }
  | { kind: "futures-answer"; answer: FuturesAnswer }
  | { kind: "futures-label"; text: string }
  | { kind: "concept"; text: string }
  | { kind: "hub"; text: string }
  | { kind: "team-season"; answers: TeamSeasonAnswer[] }
  | { kind: "team-league"; text: string };

/**
 * The season answers a team row should print (T2-1 / #5058), or `[]`.
 *
 * The server has already elected which threshold to name and in what order the
 * two facts read; this only drops what cannot be rendered honestly — a missing
 * label, or a probability that is not a number in 0..1. An answer that fails
 * that test is omitted rather than shown as "NaN%" or "0%", because a reader
 * cannot tell a broken number from a real one and both look like our opinion.
 */
export function teamSeasonAnswers(s: TypeaheadSuggestion): TeamSeasonAnswer[] {
  if (s.type !== "team") return [];
  return (s.season_answers ?? [])
    .filter(
      (a) =>
        !!a &&
        typeof a.label === "string" &&
        a.label.length > 0 &&
        typeof a.probability === "number" &&
        Number.isFinite(a.probability) &&
        a.probability >= 0 &&
        a.probability <= 1
    )
    .slice(0, TEAM_SEASON_ANSWER_LIMIT);
}

/**
 * #9226: the result a finished event row prints beside "Final", or `null`.
 *
 * AWAY first, because the row's text reads "{away} at {home}" and the numbers
 * must line up under the names they belong to. The server sends the pair only
 * on a finished row with both sides reported; a half score, or one that is not
 * a number, is not a result, so the row keeps its bare "Final" rather than
 * printing a number a reader cannot trust. `0` is a score.
 */
export function finalScoreText(s: TypeaheadSuggestion): string | null {
  const { home_score: home, away_score: away } = s;
  if (typeof home !== "number" || !Number.isFinite(home)) return null;
  if (typeof away !== "number" || !Number.isFinite(away)) return null;
  return `${away} – ${home}`;
}

export function suggestionSubtitle(
  s: TypeaheadSuggestion,
  now?: Date
): SuggestionSubtitle | null {
  if (s.type === "event") {
    // A game with no commence_time gets no second line rather than a blank one.
    if (!s.commence_time) return null;
    // #4411: the dropdown answers a player's name with their NEXT match, or
    // their LAST one when nothing is upcoming. A finished match carrying only
    // a date is unreadable in a list whose other rows are all upcoming — "Sep 9"
    // beside "Sep 11" looks like a fixture, not a result. Say which it is.
    // NOT `Final · ${formatEventTime(...)}`: that helper collapses every past
    // instant to the single word "Recently", so the composed line reads
    // "Final · Recently" — two vague words where one precise one will do.
    if (s.status === "completed" || s.status === "closed") {
      const score = finalScoreText(s);
      return { kind: "event-time", text: score ? `Final · ${score}` : "Final" };
    }
    // #9493: a `suspended` match, or one still `scheduled` hours past its own
    // kickoff, fell through to formatEventTime and read "Recently" — a time
    // word for a match that has no result. It wears the event page's badge.
    // No score beside it: a suspended row's score is partial, not a result.
    // #9550: unless the venue has graded it — then the row says the event
    // page's "Settled · Pereira wins", not a denial one tap from the answer.
    // Same conjunction as EventCard / eventSectionKey (#7112), inside this arm.
    // #9208: ungraded but called off — ESPN's "Canceled" / "Postponed", read
    // through the cards' allowlist, says why there is no result.
    if (hasNoReportedResult(s.status, s.commence_time, now?.getTime())) {
      return {
        kind: "event-time",
        text:
          venueSettledSummary(s.venue_settled, s.venue_settled_result, s.venue_closed_no_winner) ??
          authorityStoppageLabel(s.stoppage) ??
          SUSPENDED_LABEL,
      };
    }
    return {
      kind: "event-time",
      text: s.status === "live" ? "Live now" : formatEventTime(s.commence_time, now),
    };
  }

  if (s.type === "event_concept") {
    return { kind: "concept", text: `Event${s.sport_key ? ` · ${s.sport_key}` : ""}` };
  }

  if (s.type === "hub") {
    return { kind: "hub", text: "Browse all markets" };
  }

  if (s.type === "futures") {
    const listing = relatedGameListingText(s.related_game_listing);
    if (listing) return { kind: "futures-label", text: listing };
    const answer = futuresAnswer(s);
    if (answer) return { kind: "futures-answer", answer };
    return s.market_type_label
      ? { kind: "futures-label", text: s.market_type_label }
      : null;
  }

  if (s.type === "team") {
    const answers = teamSeasonAnswers(s);
    if (answers.length > 0) return { kind: "team-season", answers };
    // #9245: a team with no season answers names its league. Without it,
    // 'cowboys' listed "McNeese" and "McNeese Cowboys" under one crest with
    // no second line: baseball and basketball read as one school twice.
    // No sport_key, no line — never an empty one.
    return s.sport_key
      ? { kind: "team-league", text: getLeagueDisplay(s.sport_key) }
      : null;
  }

  return null;
}
