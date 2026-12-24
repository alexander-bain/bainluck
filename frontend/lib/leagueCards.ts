/**
 * League page → shared card system (UX-P074 / #1860, ruling 047).
 *
 * Ruling 047: "Every surface that shows an event or a market renders it through
 * the shared card components. League pages get no bespoke variants." It settles
 * three retrofits on the league page, and the three functions here are what each
 * one needs that is a DECISION rather than a render:
 *
 *   1. events        → `leagueGameToEvent`  (rail brief → the shared card's Event)
 *   2. date ladders  → `dateLadder`        (which markets are ladders, in order)
 *   3. yes/no        → `binaryAnswer`       (which markets are binaries, and the
 *                                            ONE answer each of them has)
 *
 * They live in lib/ and are pure so the classification can be pinned by tests
 * against the real production payload — the classification is the part that can
 * be wrong in a way a screenshot does not show.
 */

import type { LeagueGameBrief, LeagueMarket, LeagueMarketOutcome } from "./api";
import type { QuantityRung } from "@/components/QuantityGroup";
import type { Event } from "./types";
import { SUSPENDED_LABEL, venueSettledSummary } from "./eventState";

// ---------------------------------------------------------------------------
// 1. Events → the standard event card
// ---------------------------------------------------------------------------

function isFiniteNumber(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

/**
 * Map one league-rail game onto the shape the SHARED event card reads.
 *
 * This is a rename, not a computation: every field either comes straight off the
 * envelope (which UX-P074 extended to carry the card's contract) or is absent.
 * Nothing is invented — in particular a missing probability stays missing rather
 * than becoming 0 or 50 (register E2 / #1776's other half), and a missing
 * `current_odds` is left undefined rather than stamped with nulls, because the
 * card's own withholding logic keys off it.
 */
export function leagueGameToEvent(game: LeagueGameBrief): Event {
  const home = game.current_odds?.home_probability ?? game.home_win_probability;
  const away =
    game.current_odds?.away_probability ??
    (game.home_win_probability != null
      ? Number((1 - game.home_win_probability).toFixed(6))
      : null);

  const event: Event = {
    id: game.id,
    external_id: game.external_id ?? `league-game-${game.id}`,
    sport: game.sport ?? null,
    home_team: game.home_team,
    away_team: game.away_team,
    // The card guards an unparseable time itself (it must, since this field is
    // typed nullable here and non-null there); passing "" is how "we have no
    // time for this game" travels, and it renders as no time rather than as
    // "Invalid Date".
    commence_time: game.commence_time ?? "",
    completed_at: game.completed_at ?? null,
    status: (game.status as Event["status"]) ?? "scheduled",
    home_score: game.home_score,
    away_score: game.away_score,
  };

  if (home != null || away != null) {
    // The absent fields are stated as EXPLICIT nulls rather than left off. The
    // shared card asks `projected_home_score !== null` before printing a
    // projection, and an omitted key answers that test with `undefined !== null`
    // → true → `Math.round(undefined)` → the card prints "Proj NaN-NaN". (The
    // card's guard is fixed too — a shared card must not depend on its callers
    // spelling absence one particular way — but a payload that says "we have no
    // projection" out loud is the honest half of that pair.)
    //
    // #11576 — the projected pair the upcoming rail now serves (#11295) travels
    // as served, but only as a PAIR: half a pair, or a half that is not a finite
    // number, is stated as no projection at all. Before this the pair was always
    // nulled here, so an upcoming NFL card printed "Projected final" on
    // /sports and in search and nothing on its league page. The card still
    // makes every printing decision (`cardProjectedFinal`, and
    // `liveCardProjectedFinal` for the in-play object, carried only when served).
    //
    // `captured_at` is the one field genuinely not in this envelope: the league
    // rail carries a blend, not a snapshot, and inventing a capture time would
    // be worse than the cast.
    const served = game.current_odds;
    const pair =
      isFiniteNumber(served?.projected_home_score) && isFiniteNumber(served?.projected_away_score)
        ? { home: served.projected_home_score, away: served.projected_away_score }
        : null;
    const odds: Record<string, unknown> = {
      home_probability: home,
      away_probability: away,
      spread: null,
      over_under: null,
      projected_home_score: pair ? pair.home : null,
      projected_away_score: pair ? pair.away : null,
    };
    if (pair && typeof served?.projection_captured_at === "string") {
      odds.projection_captured_at = served.projection_captured_at;
    }
    if (served?.live_projection != null) odds.live_projection = served.live_projection;
    event.current_odds = odds as unknown as Event["current_odds"];
  }
  if (game.opening_odds) {
    event.opening_odds = game.opening_odds as Event["opening_odds"];
  }
  if (game.prematch_odds) {
    event.prematch_odds = game.prematch_odds;
  }
  if (game.home_team_data) event.home_team_data = game.home_team_data;
  if (game.away_team_data) event.away_team_data = game.away_team_data;
  if (game.espn) event.espn = game.espn as Event["espn"];

  // #7070 — the venue's verdict travels, and its ABSENCE travels too.
  //
  // `in` and not truthiness: the envelope's three states are absent / `false` /
  // `true`, and the middle one ("we asked and nothing graded it") is a real
  // answer that `if (game.venue_settled)` would flatten into the first. The
  // card's own test is a truthiness test, so today the two behave alike — but
  // this function's job is to hand the card what the envelope said, not to
  // decide which of the two absences the card will one day care about.
  //
  // The result rides along on the SAME condition rather than on its own: it is
  // the sentence `venue_settled` licenses, and a payload that carried a result
  // without the flag would be a producer bug, not a row to salvage.
  if ("venue_settled" in game) {
    event.venue_settled = game.venue_settled;
    event.venue_settled_result = game.venue_settled_result ?? null;
  }
  // #5811 — present only when true, so it travels only when present.
  if (game.venue_closed_no_winner === true) event.venue_closed_no_winner = true;
  if (game.score_source_unavailable === true) event.score_source_unavailable = true;

  // #8515 — the provider's doubleheader facts travel as served. The card
  // decides whether they license a "Game N" mark (`providerGameNumber`); this
  // function only refuses to lose them.
  if (game.doubleheader != null) event.doubleheader = game.doubleheader;
  if (game.game_number != null) event.game_number = game.game_number;

  // #11296 — a final's forecast from before the scheduled start travels as
  // served, with its refusal and the actual score's period. The shared card's
  // `finalForecastComparison` decides whether it prints; dropped here, the
  // results rail printed no band while search and the event page did.
  if (game.pregame_projection != null) event.pregame_projection = game.pregame_projection;
  if (game.pregame_projection_unavailable != null) {
    event.pregame_projection_unavailable = game.pregame_projection_unavailable;
  }
  if (game.final_score_period != null) event.final_score_period = game.final_score_period;

  return event;
}

/**
 * The heading over the third games rail — #7070.
 *
 * ── WHY THE HEADING MOVES AT ALL ──
 *
 * The rail's heading was written to be "the same sentence the cards under it
 * print", and that was exactly true while every card denied having a result.
 * Once the venue's grade reaches the cards (#6739), the rail holds a mixture:
 * six `tennis_atp` rows on 2026-09-18 all named a winner, three other leagues
 * named none. A heading reading NO RESULT REPORTED over a card reading
 * "Settled · Sanchez Izquierdo wins" is the page contradicting itself inside
 * one screen — the #7060 defect, in a heading instead of a banner.
 *
 * ── WHY "OTHER GAMES" AND NOT A BETTER WORD ──
 *
 * Every candidate that carries information is false about half the rail. "No
 * score reported" is contradicted by a result string that CONTAINS a score
 * (`"Draw 0-0"`, `"Sabalenka wins 2-0"`) — and the client may not look inside
 * that string to find out, because parsing it is the one thing #6381 forbids a
 * consumer to do. "Results" is false about the ungraded rows; "Awaiting
 * results" is the promise the rail's own comment refuses to make.
 *
 * So the mixed heading claims NOTHING and lets each card speak: the reader
 * learns the state from the card, which is where it is actually known. The
 * denial stays where it is still true of every row, because it is the more
 * informative of the two and this rail is often entirely denials.
 *
 * Keyed on the SUMMARY and not on the result string: a row graded without a
 * named side prints the bare "Settled", which contradicts the denial just as
 * loudly as a named winner does.
 *
 * A function and not a ternary in the JSX, for `lib/eventState.ts`'s standing
 * reason: a Next.js page carries no named exports, so a decision written into
 * its markup is one no test can hold.
 */
export const MIXED_UNREPORTED_RAIL_TITLE = "Other games";

export function unreportedRailTitle(
  games: Pick<LeagueGameBrief, "venue_settled" | "venue_settled_result" | "venue_closed_no_winner">[],
): string {
  const namesAResult = games.some(
    (g) =>
      venueSettledSummary(g.venue_settled, g.venue_settled_result, g.venue_closed_no_winner) !==
      null,
  );
  return namesAResult ? MIXED_UNREPORTED_RAIL_TITLE : SUSPENDED_LABEL;
}

// ---------------------------------------------------------------------------
// 2. Date-ladder props → the existing heatmap card
// ---------------------------------------------------------------------------

export interface DateLadder {
  /** Rungs for the SHARED Quantity kernel (`components/QuantityGroup`). */
  rungs: QuantityRung[];
  /**
   * The direction word, stated ONCE for the whole ladder instead of on every
   * rung — unless the rungs disagree, in which case each keeps its own word and
   * this is null. A ladder whose rungs mix "before" and "after" is not one
   * question asked at eight thresholds, and flattening it into one would be the
   * heatmap asserting a shape the data does not have.
   */
  hint: string | null;
}

/** "Before Nov 1, 2029" / "By Aug 1, 2030" / "After May 1, 2028". */
const LADDER_PREFIX = /^(before|by|on or before|after|on or after)\s+(.{4,})$/i;

/** A ladder needs rungs. Two dates are a pair of props, not a ladder. */
const MIN_LADDER_OUTCOMES = 3;

function parseLadderOutcome(
  o: LeagueMarketOutcome,
): { at: number; direction: string; label: string } | null {
  const m = LADDER_PREFIX.exec((o.name || "").trim());
  if (!m) return null;
  const at = Date.parse(m[2].trim());
  if (!Number.isFinite(at)) return null;
  const word = m[1].toLowerCase();
  return {
    at,
    direction: word.includes("after") ? "after" : "before",
    label: m[2].trim(),
  };
}

/**
 * This market as a date ladder for the SHARED Quantity kernel — or null when it
 * is not one.
 *
 * `components/QuantityGroup` IS the existing heatmap card ruling 047 points at:
 * "the same primitive covers MLB hit props, RT scores, CPI ladders, and
 * temperature buckets", and L2-119 already gave it a `wideLabels` mode built for
 * date/time buckets. So this function produces rungs and produces NOTHING else —
 * no second ladder component. (`components/ThresholdGrid` was the one L2-118
 * replaced. It had no live importer and this queue nearly reused it anyway,
 * believing the name; UX-P075 DELETED it — gotcha #133, Alex ruling 2.)
 *
 * Measured 2026-08-14 on `/api/leagues/baseball_mlb`: six "X: Debut Date"
 * markets, 6–8 outcomes each, shaped "Before Nov 1, 2029". They were rendering
 * as a probability-sorted list truncated to six of eight — a ladder with two
 * rungs missing and the rest in an order a ladder does not have.
 *
 * ALL outcomes must parse. A market where three of five rungs are dates and the
 * rest are something else is not a ladder we understand, and rendering it as one
 * would assert an order over rows we could not read.
 */
export function dateLadder(market: LeagueMarket): DateLadder | null {
  const outcomes = market.top_outcomes || [];
  if (outcomes.length < MIN_LADDER_OUTCOMES) return null;

  const parsed: { o: LeagueMarketOutcome; at: number; direction: string; label: string }[] = [];
  for (const o of outcomes) {
    const p = parseLadderOutcome(o);
    if (!p) return null;
    parsed.push({ o, ...p });
  }

  const directions = new Set(parsed.map((p) => p.direction));
  const uniform = directions.size === 1 ? [...directions][0] : null;

  const rungs: QuantityRung[] = parsed.map((p) => {
    // A date that has been answered says so in words, with 100% or 0% and never
    // its last chance (#14704).
    const verdict = !p.o.settled || p.o.is_winner == null ? null : p.o.is_winner ? "won" : "lost";
    return {
      key: p.o.id,
      // The date alone when the whole ladder shares a direction (the word is
      // printed once in the hint); the full phrase when they differ.
      label: uniform ? p.label : `${p.direction === "after" ? "After" : "Before"} ${p.label}`,
      probability: verdict === "won" ? 1 : verdict === "lost" ? 0 : p.o.probability,
      // Epoch ms. The reader never sees it — QuantityGroup sorts on it, which is
      // what turns eight probability-sorted rows back into a ladder.
      value: p.at,
      verdict,
    };
  });

  return {
    rungs,
    hint: uniform === "before" ? "on or before" : uniform === "after" ? "after" : null,
  };
}

// ---------------------------------------------------------------------------
// 3. Yes/no markets → single-row binary presentation
// ---------------------------------------------------------------------------

export interface BinaryAnswer {
  /** The YES probability — the answer to the question the market's name asks. */
  probability: number | null;
  /** 24h movement of the YES side, sign-corrected when only "No" was priced. */
  movement: number | null;
}

const YES = /^yes$/i;
const NO = /^no$/i;

/**
 * The single answer a yes/no market has — or null when the market is not one.
 *
 * Ruling 047: "Two rows per binary is ruled out. A yes/no market is one question
 * with one answer; rendering it as two rows makes the reader do the arithmetic of
 * noticing that the rows are complements."
 *
 * There is a sharper reason than redundancy, measured on production 2026-08-14:
 * `top_outcomes` is sorted by probability, and 15 of the 21 MLB binaries
 * therefore led with **No**. "Will the Athletics clinch a spot in the 2026 MLB
 * Postseason?" put `No 94.9%` on its first line — so the row a reader takes as
 * the answer was stating the complement of the question. Reading the Yes side by
 * NAME rather than by rank is what fixes that, and it is why this is a function
 * with a test rather than a `top_outcomes[0]`.
 *
 * One-sided binaries count: the same payload carries "Shohei Ohtani: Cy Young and
 * MVP Winner" with a single outcome, `Yes 1%`. One row is already the right
 * number of rows for it, and it must not fall through to a list card.
 */
export function binaryAnswer(market: LeagueMarket): BinaryAnswer | null {
  const outcomes = market.top_outcomes || [];
  if (outcomes.length === 0 || outcomes.length > 2) return null;

  const yes = outcomes.find((o) => YES.test((o.name || "").trim()));
  const no = outcomes.find((o) => NO.test((o.name || "").trim()));

  // Two outcomes that are not a Yes/No pair are two real answers (a playoff
  // series is "Dodgers or Padres", not "yes or no") — those keep both rows.
  if (outcomes.length === 2 && !(yes && no)) return null;
  if (outcomes.length === 1 && !yes && !no) return null;

  if (yes) {
    return { probability: yes.probability, movement: yes.movement_24h };
  }
  // Only the No side is priced: state the Yes side as its complement rather than
  // printing the No number under a Yes-shaped question.
  const p = no?.probability;
  return {
    probability: p == null ? null : Number((1 - p).toFixed(6)),
    movement: no?.movement_24h == null ? null : -no.movement_24h,
  };
}

/** Strip the league prefix and trailing season from a market name. */
export function cleanMarketName(name: string): string {
  return (name || "")
    .replace(/^(NBA|NHL|MLB|NFL|WNBA|MLS)[:\s]+/i, "")
    .replace(/\s*(2024|2025|2026)(-\d+)?\s*$/i, "")
    .trim();
}

// ---------------------------------------------------------------------------
// 4. Partitioning a section's markets — UX-1052 item 8
// ---------------------------------------------------------------------------

/** One yes/no market with the single answer it has. */
export interface LeagueBinary {
  market: LeagueMarket;
  answer: NonNullable<ReturnType<typeof binaryAnswer>>;
}

/** One date-bucket market with its ladder. */
export interface LeagueLadder {
  market: LeagueMarket;
  ladder: NonNullable<ReturnType<typeof dateLadder>>;
}

export interface LeaguePartition {
  cards: LeagueMarket[];
  ladders: LeagueLadder[];
  binaries: LeagueBinary[];
}

/**
 * Split a list of league markets into the three shapes ruling 047 names.
 *
 * Lifted out of `LeagueMarketSection` for UX-1052 item 8. Alex, shopping the
 * MLB league page: *"there is a SECOND Yes/No section at the bottom of the
 * page."* There were three. The partition ran INSIDE each section, so every
 * section that happened to contain a binary grew its own "Yes / no" block —
 * measured on `/api/leagues/baseball_mlb` on 2026-09-03: **55 binaries in
 * `props`, 9 in `more_markets`, and 1 lonely one in `awards`**, which is a
 * header over a single row.
 *
 * "Which markets are yes/no questions" is a question about markets, not about
 * sections, so the page can now ask it once across all of them and render one
 * board. Order within each bucket is preserved, so a caller that partitions a
 * single section still gets the backend's importance sort.
 */
export function partitionLeagueMarkets(markets: LeagueMarket[]): LeaguePartition {
  const cards: LeagueMarket[] = [];
  const ladders: LeagueLadder[] = [];
  const binaries: LeagueBinary[] = [];
  for (const market of markets) {
    const answer = binaryAnswer(market);
    if (answer) {
      binaries.push({ market, answer });
      continue;
    }
    const ladder = dateLadder(market);
    if (ladder) {
      ladders.push({ market, ladder });
      continue;
    }
    cards.push(market);
  }
  return { cards, ladders, binaries };
}

/**
 * The reading order for the merged yes/no board: most likely first.
 *
 * Merging three sections destroys the backend's per-section importance sort —
 * "the 4th most important award prop" and "the 30th most important prop" have
 * no shared scale. Probability does, and on a board of one-line questions it is
 * the thing a reader is scanning for. An unpriced question sorts last rather
 * than being dropped: the question is real even when the price is missing.
 */
export function sortBinariesByAnswer(binaries: LeagueBinary[]): LeagueBinary[] {
  return [...binaries].sort(
    (a, b) => (b.answer.probability ?? -1) - (a.answer.probability ?? -1),
  );
}
