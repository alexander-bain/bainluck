/**
 * playerPropsGrouping — the pure grouping behind the Player Props dashboard.
 *
 * UX-P056 (#1722's class, one level down). Cycle 55 stopped one bad prop row
 * from taking the whole event page: eleven sections now carry their own error
 * boundary, so a throw costs a section rather than the route. The section it
 * most often costs is this one, and inside it the blast radius was still total —
 * every player, from any single row.
 *
 * ── WHY THIS IS A MODULE AND NOT A `useMemo` ──
 *
 * The ranked follow-up after cycle 55 was "a per-CARD error boundary", and
 * measuring it first is what changed this queue. **A per-card boundary would not
 * have caught #1722.** That throw happened while GROUPING — three loops over
 * free text (`parsePlayerName` reads `market_name` / `outcome_name`), building
 * all seventeen players — which runs to completion before the first card
 * renders. A boundary around a card cannot catch an exception thrown before any
 * card exists.
 *
 * Gotcha #42's actual prescription is per-ITEM guards inside the loop, and that
 * needs a loop you can reach. Inline in a `useMemo`, this code could not be
 * tested at all: there is no jsdom, no react-test-renderer, and the npm registry
 * is unreachable from here, so the only executable description of the riskiest
 * code on the props path was "render the component and see". Extracting it is
 * what makes both the guard and its proof possible.
 *
 * ── WHAT IS AND IS NOT DIFFERENT ──
 *
 * This is an EXTRACTION. `parsePlayerName`, the `identified` poisoning rule
 * (#1642 P1b), the unpriced-`other` skip and the zero-rung `continue` (both
 * #1722), the sort, and the `readPropGrade` call are all moved unchanged — a
 * grouping that differs from today's cannot be measured against production
 * payloads, which is the whole acceptance. The one addition is the guards.
 *
 * A dropped row or player is recorded on `dropped`, not swallowed. A guard whose
 * failures are invisible is how a section quietly empties and nobody learns why.
 *
 * ── RULING 003 ──
 *
 * This module formats and groups; it never adjudicates. It does not read a box
 * score (`PlayerPropsSettledGrade.test.tsx` pins that path OFF, deliberately),
 * and every settled verdict comes from `readPropGrade` reading a `hit` the
 * backend typed. That matters especially now: #1728 records that the backend
 * publishes a confidently WRONG verdict on `Hits + Runs + RBIs` props, and the
 * correct client behaviour is still to print what it was given.
 *
 * PURE: no I/O, no clock, no React.
 */

import {
  readPropGrade,
  readSettledLadder,
  type PropGrade,
  type PropGradeFields,
  type SettledLadderRead,
} from "./propGrade";
import {
  isScoringRaceMarket,
  isTeamStatOrDefenseLine,
  parsePropLabel,
} from "./otherMarketGroups";
import type { SourceMark } from "./types";

export interface StatRung {
  threshold: number;
  overProb: number;
  sources: number;
  movement: number | null;
  hit?: boolean | null;
}

export interface PlayerStat {
  type: string;
  shape: "ladder" | "line";
  rungs?: StatRung[];
  threshold?: number;
  overProb?: number;
  sources: number;
  movement: number | null;
  actual?: number | null;
  /** Queue #190 Item 3: authoritative settled grade from the server payload. */
  serverActual?: number | null;
  serverHit?: boolean | null;
  serverIsWinner?: boolean | null;
  /** UX-P040 (#1638): the backend's typed grade, or `{graded:false}`. */
  grade?: PropGrade;
  /** #9454: the rungs' split, when `grade` withholds for conflicting rungs. */
  settledLadder?: SettledLadderRead;
  /** #10879: highest typed HIT when every rung of a multi-line group hit. */
  settledAllHitLine?: number;
}

export interface PlayerData {
  name: string;
  team: "home" | "away" | "unknown";
  initials: string;
  color: string;
  headshot?: string;
  stats: PlayerStat[];
}

/** A `player_props[]` row, as much of it as the grouping reads. */
export interface PlayerPropRow extends PropGradeFields {
  market_name?: string | null;
  outcome_name?: string | null;
  threshold?: number | null;
  over_probability?: number | null;
  movement?: number | null;
  source?: string | null;
  source_mark?: SourceMark;
  player_team?: "home" | "away" | "unknown" | null;
  player_headshot?: string | null;
  /** Set by the route on the UNDER leg of an O/U market; its `hit` is the Under's. */
  _inverted?: boolean | null;
}

/** An `other[]` row — the bucket #1722 came out of. */
export interface OtherMarketRow {
  market_name?: string | null;
  outcome_name?: string | null;
  probability?: number | null;
  source?: string | null;
}

export interface BoxScorePlayer {
  name: string;
  team: string;
  stats: Record<string, number>;
}

export interface GroupPlayerPropsInput {
  playerProps?: readonly PlayerPropRow[] | null;
  other?: readonly OtherMarketRow[] | null;
  homeTeam?: string;
  awayTeam?: string;
  homeColor?: string;
  awayColor?: string;
  boxScorePlayers?: readonly BoxScorePlayer[] | null;
}

/** What a guard caught, so a silent drop is never mistaken for absent data. */
export interface DroppedItem {
  kind: "player_prop_row" | "other_row" | "player";
  /** Row index for a row, player name for a player. */
  at: string;
  message: string;
}

export interface GroupPlayerPropsResult {
  players: PlayerData[];
  dropped: DroppedItem[];
  /**
   * UX-P058 Item 2 (C277) — WHY THERE ARE NO PLAYERS, when there are none.
   *
   * `players: []` had two utterly different meanings and one rendering. The
   * caller did `if (players.length === 0) return null`, so a game with no props
   * and a game whose props ALL FAILED TO PARSE both drew nothing — and the
   * "N props couldn't be read" line added in UX-P056 sat AFTER that return,
   * making it unreachable in exactly the case it was written for.
   *
   * This is gotcha #53 in the client: an empty is not an absence, and code that
   * infers a FACT ("this game has no player props") from the emptier reading is
   * inventing it. A poisoned section that renders as a clean absence is the worst
   * of the three states, because nothing anywhere says a thing went wrong.
   *
   *   - `"none"`      — no input rows at all. A genuine absence.
   *   - `"clean"`     — rows existed, nothing threw, nothing grouped (benign:
   *                     no thresholds, unpriced, unmatched stats).
   *   - `"unreadable"`— rows existed and at least one was DROPPED by a guard, and
   *                     nothing survived. The section must say so.
   *
   * Populated on every return, including the early one, so a caller cannot read
   * it as absent.
   */
  emptyReason: "none" | "clean" | "unreadable" | null;
}

export const STAT_TYPES = [
  "Points", "Assists", "Rebounds", "Steals", "Blocks",
  "Three Pointers", "3-Pointers", "3PM", "Turnovers",
  "Strikeouts", "Hits", "Runs", "Home Runs", "RBIs",
  "Hits + Runs + RBIs", "Total Bases", "Stolen Bases",
  "Goals", "Saves", "Shots",
  "Passing Yards", "Pass Yds", "Rushing Yards", "Rush Yds",
  "Receiving Yards", "Rec Yds", "Touchdowns", "TDs",
  "Receptions", "Interceptions", "Sacks",
  "Double Doubles", "Triple Doubles",
  "Points Leader", "Assists Leader",
  // #6909 follow-up: Polymarket's football O/U stats outside the list above.
  // Without them "Tyler Shough: Passing Touchdowns O/U 3.5" parsed its
  // stat-and-line as the PLAYER, and the settled rail printed "Passing
  // Touchdowns O/U 3.5's 4+ was marked 5%" beside Kalshi's "Shough's 4+ passing
  // touchdowns" — the same question twice, one of them unnamed. APPENDED, not
  // interleaved: the suffix strip below takes the first entry a name ends
  // with, so an entry here can never outrank "Touchdowns" for a shape that
  // parses today.
  "Passing Touchdowns", "Passing Completions", "Passing Attempts",
  "Longest Reception", "Rushing + Receiving Yards",
];

export const STAT_TO_BOX_SCORE: Record<string, string> = {
  "points": "points",
  "rebounds": "rebounds",
  "assists": "assists",
  "steals": "steals",
  "blocks": "blocks",
  "three pointers": "three_pointers_made",
  "3-pointers": "three_pointers_made",
  "3pm": "three_pointers_made",
  "hits": "hits",
  "home runs": "home_runs",
  "rbis": "rbis",
  "strikeouts": "strikeouts",
  "goals": "goals",
  "passing yards": "passing_yards",
  "pass yds": "passing_yards",
  "rushing yards": "rushing_yards",
  "rush yds": "rushing_yards",
  "receiving yards": "receiving_yards",
  "rec yds": "receiving_yards",
  "receptions": "receptions",
  "interceptions": "interceptions",
  "touchdowns": "touchdowns",
  "tds": "touchdowns",
};

/**
 * #9148: Kalshi names a team defense `<ABBR> <Nickname> D/ST` ("SEA Seahawks
 * D/ST", "WAS Commanders D/ST"). Printed verbatim, the team is named twice, once
 * as a ticker the rest of the page does not use (the margin maps say WSH). The
 * nickname alone names the unit and stays unique where a city is shared
 * (NY Jets / NY Giants, LA Rams / LA Chargers).
 *
 * Only that exact shape is touched: a leading run of 2–3 capitals, at least one
 * more word, and a trailing `D/ST`. A player, a "Team" row, and any subject
 * with no ticker come back unchanged.
 */
const TICKER_DEFENSE = /^[A-Z]{2,3}\s+(\S.*\sD\/ST)$/;

export function propSubjectDisplay(subject: string): string {
  const m = subject.match(TICKER_DEFENSE);
  return m ? m[1] : subject;
}

/**
 * #9148, second surface: THE SCRIPT's prop list (`PropsSection`) prints the
 * served `props_script[].label`, which is the same Kalshi outcome name
 * ("SEA Seahawks D/ST: Over 9.2"). The subject before the first colon gets the
 * same treatment as above; the rest of the label is untouched.
 */
export function propLabelDisplay(label: string): string {
  const colon = label.indexOf(":");
  if (colon <= 0) return label;
  const subject = label.slice(0, colon);
  const shown = propSubjectDisplay(subject.trim());
  return shown === subject.trim() ? label : shown + label.slice(colon);
}

/** #9384 — "A vs. B", "A @ B", "A v B": a matchup, not a person. */
function isMatchupSubject(text: string): boolean {
  return /\bvs?\.?\s|\s@\s/i.test(text);
}

/**
 * The player, statistic and team a prop row is about.
 *
 * `identified` (UX-P044, #1642 P1b) is false when the parse never found a
 * person: `market_name` carries no colon AND no statistic matched, so `player`
 * falls back to the ENTIRE market name — which for MLB/Polymarket is the
 * matchup ("Tampa Bay Rays vs. Seattle Mariners - Player Props"). Every such
 * row hashes to one bucket, and a grade published on any one of them would be
 * attached to all the others. A wrong name against a real stat is worse than a
 * blank, so the caller refuses the group's verdict rather than borrowing it.
 */
export function parsePlayerName(
  marketName: string,
  outcomeName: string,
): { player: string; stat: string; team: string; identified: boolean } | null {
  const colonIdx = marketName.indexOf(":");
  const afterColon = colonIdx >= 0 ? marketName.slice(colonIdx + 1).trim() : marketName;
  const beforeColon = colonIdx >= 0 ? marketName.slice(0, colonIdx) : "";

  let player = "";
  let stat = "";

  // UX-P097 (#1976 §5): Polymarket names the market "<Player>: <Stat> O/U <line>"
  // — the person is BEFORE the colon and the stat is followed by the LINE. Both
  // branches below assume Kalshi's opposite shape (matchup before the colon, a
  // bare stat after it), so this one parsed the stat-and-line as the person and
  // produced players literally called "Home Runs O/U 0.5".
  //
  // It only surfaced now because these rows never reached the client: the
  // endpoint was classifying every one of them as a game total and dropping
  // them for want of a threshold, so a Polymarket-only game served six empty
  // sections. Fixing the payload exposed the second half of the same wrong
  // assumption, one layer up.
  //
  // Strictly additive (gotcha #43): requires a colon, a trailing "O/U <line>",
  // and a KNOWN stat in between, so no shape that parses today changes.
  //
  // #9384: THE PLAYER IS BEFORE THE COLON WHATEVER THE STAT IS CALLED. Requiring
  // the stat to be in STAT_TYPES threw the name away for every stat the list
  // lacks — "Sam Darnold: Passing Touchdowns O/U 3.5" parsed as a player called
  // "Passing Touchdowns O/U 3.5", so #9178's cross-venue collapse could not pair
  // it with Kalshi's "Sam Darnold: 4+" and the settled rail printed the question
  // twice, once with no player. Measured over 14 days of linked Polymarket
  // markets: Outs Recorded, Hits Allowed, Earned Runs Allowed, Walks Allowed,
  // Passing Touchdowns, Total Touchdowns, Passing Completions/Attempts, Longest
  // Reception — 1,935 markets. An unknown phrase is kept whole, the way the
  // Kalshi branch below keeps "Passing Touchdowns", so both venues key alike.
  // The one shape where the text before the colon is NOT a person is the
  // matchup ("Norway vs. Denmark: 1st Half O/U 1.5", "Army vs. Temple: 1Q") —
  // every non-player O/U in the captured payloads — and it keeps today's parse.
  if (colonIdx > 0) {
    const ou = afterColon.match(/^(.*?)\s*O\/U\s*\d+(?:\.\d+)?$/i);
    const phrase = ou ? ou[1].trim().replace(/\s+/g, " ") : "";
    const known = phrase
      ? STAT_TYPES.find((st) => st.toLowerCase() === phrase.toLowerCase()) ??
        (/[a-z]/i.test(phrase) && !isMatchupSubject(beforeColon) ? phrase : undefined)
      : undefined;
    if (known) {
      // `team` is left blank deliberately: for this shape the text before the
      // colon is the PLAYER, not the matchup, and handing it to detectTeam()
      // would be a confident wrong answer. The row's own `player_team` (which
      // the caller prefers anyway) is the honest source.
      return { player: beforeColon.trim(), stat: known, team: "", identified: true };
    }
    // #6909 follow-up, the same person-first shape without a line: Polymarket's
    // "Juwan Johnson: 2+ Touchdowns" (Yes/No). The suffix strip below made the
    // rung the PLAYER, and the settled rail printed "2+: 2+ touchdowns". Same
    // guard as above — a colon, a leading "<n>+" and a KNOWN stat — and Kalshi
    // never writes a rung after its matchup colon, so no shape that parses
    // today changes (fixture census: 2 of 1,840 pairs, both this market).
    //
    // #9608: and, as #9384 ruled for the O/U shape, whatever the stat is called.
    // "Shea Charles: 1+ goals + assists" failed the STAT_TYPES lookup, fell to the
    // suffix strip, and the settled rail printed "1+ goals +: 1+ assists". An
    // unknown phrase is kept whole; a matchup subject keeps today's parse.
    const rung = afterColon.match(/^\d+\+\s+(.+)$/);
    const rungPhrase = rung ? rung[1].trim().replace(/\s+/g, " ") : "";
    const rungStat = rungPhrase
      ? STAT_TYPES.find((st) => st.toLowerCase() === rungPhrase.toLowerCase()) ??
        (/[a-z]/i.test(rungPhrase) && !isMatchupSubject(beforeColon) ? rungPhrase : undefined)
      : undefined;
    if (rungStat) {
      return { player: beforeColon.trim(), stat: rungStat, team: "", identified: true };
    }
  }

  const exactStatMatch = STAT_TYPES.find(
    (st) => afterColon.toLowerCase() === st.toLowerCase(),
  );
  // #6210: THE SUBJECT IS WHOEVER THE OUTCOME NAMES. It is never whatever is
  // left over after a statistic is stripped off the market's own phrase.
  //
  // Kalshi writes these rows as `<matchup>: <stat phrase>` / `<subject>: <line>`,
  // so the person, team or defense is in `outcome_name` and the market's
  // after-colon text is the STAT, whole. This branch already trusted exactly
  // that — but only when the stat phrase appeared in STAT_TYPES verbatim. Every
  // other phrase fell to the suffix strip below, which leaves the market's
  // QUALIFIER standing where the subject belongs: on Broncos@Chiefs that made
  // people called "Team", "Fantasy", "Passing" and "Rushing +" — 131 of 374 rows
  // and 19 of 46 cards. "Team's 4+ touchdowns" on a two-team page cannot even say
  // which team, and `outcome_name` said "Denver" the whole time.
  //
  // Widening the rule beats blocklisting the words: "Team Touchdowns", "Fantasy
  // Points", "Team Corners" and "Player Longest Rush" are one shape with many
  // spellings, so a vocabulary fix re-opens on the next venue phrase. Measured
  // over 7,208 distinct (market_name, outcome_name) pairs from 15 live events
  // across NFL, NCAAF, MLB, NBA, soccer and NHL: 326 rows change, every one
  // replacing a fabricated subject with a real team or player, and NO row where
  // a real person's name is replaced.
  //
  // `stat` becomes the market's full phrase ("Passing Touchdowns", not
  // "Touchdowns") because the strip also MERGED distinct markets — Walker's
  // "Rushing + Receiving Yards" rungs would otherwise land in his "Receiving
  // Yards" ladder, and a QB's "Passing Interceptions" in a defense's
  // "Interceptions". STAT_TO_BOX_SCORE is unaffected: that path is dead in
  // production under ruling 003 and pinned off.
  //
  // The guard keeps every shape that parses today: `exactStatMatch` preserves
  // the colon-less market this branch used to serve, and requiring a colon
  // otherwise leaves #1639's matchup rows (no colon, no stat) to the
  // `parsePropLabel` fall-through below.
  const outcomeColon = (outcomeName || "").indexOf(":");
  const subjectFromOutcome =
    outcomeColon > 0 ? propSubjectDisplay(outcomeName.slice(0, outcomeColon).trim()) : "";

  if (subjectFromOutcome && afterColon && (exactStatMatch || colonIdx >= 0)) {
    player = subjectFromOutcome;
    stat = exactStatMatch ?? afterColon;
  } else if (exactStatMatch) {
    stat = exactStatMatch;
  } else {
    player = afterColon;
    for (const st of STAT_TYPES) {
      if (afterColon.toLowerCase().endsWith(st.toLowerCase())) {
        player = afterColon.slice(0, -st.length).trim();
        stat = st;
        break;
      }
    }
  }

  // #1639: MLB/Polymarket rows encode the player in `outcome_name`, not
  // `market_name`. `market_name` is the MATCHUP ("Tampa Bay Rays vs. Seattle
  // Mariners - Player Props"), which has no colon and matches no STAT_TYPE — so
  // every row hashed to the same key and 17 distinct players collapsed into ONE
  // card, titled with the matchup and wearing whichever headshot arrived first.
  //
  // Only consulted when the logic above found NO statistic, so this is strictly
  // additive: any row that parses today keeps its existing parse (gotcha #43).
  if (!stat) {
    const fromOutcome = parsePropLabel(outcomeName);
    if (fromOutcome) {
      return {
        player: fromOutcome.player,
        stat: fromOutcome.statistic,
        team: beforeColon,
        identified: true,
      };
    }
  }

  if (!player) return null;
  // No colon to split on AND no statistic found → `player` is the whole market
  // name, i.e. a matchup, not a person. See the docblock.
  const identified = colonIdx >= 0 || stat !== "";
  return { player, stat, team: beforeColon, identified };
}

interface StatAccumulator {
  rungs: StatRung[];
  sources: Set<string>;
  movement: number | null;
  /**
   * UX-P060 (C281 B1): the magnitude of `movement`, stored so the commit phase can
   * pick the largest move by COMPARING two primitives it already holds. Commit used
   * to recompute `Math.abs(c.movement)`, which is a coercion — and a coercion is a
   * read, and a read can throw. See the read phase's normalization comment.
   */
  movementAbs: number | null;
  serverActual?: number | null;
  serverIsWinner?: boolean | null;
  gradeRows: PropGradeFields[];
  identified: boolean;
}

/**
 * #9454: the split, attached only when there is one, so a stat without a split
 * is byte-identical to what this module produced before it.
 */
function splitOf(statData: StatAccumulator, rungs: readonly StatRung[]): { settledLadder?: SettledLadderRead } {
  if (!statData.identified) return {};
  const split = readSettledLadder(rungs, statData.gradeRows);
  return split ? { settledLadder: split } : {};
}

/** Keep the upper result even when a two-rung group uses the one-line layout.
 * This reads typed verdicts only; a missing rung grade is not a HIT. The
 * renderer still requires the authoritative group grade before using it. */
function allHitLineOf(statData: StatAccumulator, rungs: readonly StatRung[]): { settledAllHitLine?: number } {
  if (!statData.identified || rungs.length < 2 ||
      !rungs.every((r) => r.hit === true && Number.isFinite(r.threshold))) return {};
  return { settledAllHitLine: Math.max(...rungs.map((r) => r.threshold)) };
}

interface PlayerAccumulator {
  name: string;
  team: "home" | "away" | "unknown";
  headshot?: string;
  stats: Map<string, StatAccumulator>;
}

function messageOf(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/**
 * UX-P058 Item 3 (C277) — a player is a NAME **and a side**, not a name.
 *
 * The bucket key was `parsed.player.toLowerCase()` alone, so two different people
 * who share a name — a Will Smith on each roster, a father/son, the very common
 * MLB/NFL surname collisions — merged into ONE card and pooled their stats. The
 * card then shows one person's line under the other's team colour, and
 * `readPropGrade` adjudicates over a `gradeRows` array spanning two humans.
 * That is a data-corruption shape, not a cosmetic one: it is silently wrong and
 * self-consistent, which is the class this lane's ordering rule makes
 * priority-eligible at any likelihood.
 *
 * Normalization is deliberately UNCHANGED (`toLowerCase()`, nothing else). This
 * queue adds the team dimension and touches nothing about how names fold —
 * widening normalization is how you MERGE players that were correctly separate,
 * the inverse defect, and the candidate-base work already recorded that trap.
 *
 * ── ONLY AN *AUTHORITATIVE* SIDE MAY KEY, AND THIS WAS MEASURED THE HARD WAY ──
 *
 * The first draft of this repair keyed on the side the row RESOLVED to, which is
 * `p.player_team ?? detectTeam(...)`. Held against the production oracle it
 * FRAGMENTED REAL PEOPLE: on event 15187845, `Mike Trout` and `Zach Neto` each
 * split into a home card and an away card, and the payload's player count went
 * 23 -> 26.
 *
 * The cause is that `detectTeam` reads a market name which NAMES BOTH TEAMS
 * ("Angels vs Athletics: Hits"), so its answer depends on word order and can
 * differ between two rows about the same person. It is a display-time heuristic,
 * never an identity.
 *
 * That inverse defect is strictly worse than the one being fixed: a same-name
 * collision needs two same-named players in one game, while fragmentation would
 * have hit ordinary games immediately and split a star's card in half.
 *
 * So identity uses `player_team` ONLY — a side the backend typed — and treats a
 * merely-detected side as unknown for keying while still using it for the card's
 * colour. STATED LIMITATION, not an oversight: when the backend supplies no side,
 * two same-named opponents still merge. We separate where we have authority and
 * refuse to guess where we do not, because the guess is what broke Mike Trout.
 */
type TeamSide = "home" | "away" | "unknown";

/**
 * The separator is a NUL (`\u0000`) because it is the one character a player name
 * cannot contain. A printable separator (`|`, `:`, `-`) is a character some name
 * eventually DOES contain, and then two different identities collide into one key
 * — the exact bug this function exists to prevent, reintroduced by its own
 * encoding. Written as an escape, never as a literal byte: a raw NUL in a source
 * file makes git treat it as binary and stops the diff being reviewable.
 */
function identityKey(name: string, team: TeamSide): string {
  return `${name.toLowerCase()}\u0000${team}`;
}

/**
 * THE UNKNOWN-TEAM POLICY — decided from the WHOLE payload, never from arrival order.
 *
 * A row whose side we could not detect carries no evidence about which of two
 * same-named people it belongs to. Insertion order must not decide that, because
 * it is a property of the payload's ordering, not of the world.
 *
 * Given the set of AUTHORITATIVE sides (`player_team`) seen for a name across every
 * accepted row:
 *
 *   - a KNOWN-team row always claims `name|team`;
 *   - an UNKNOWN-team row joins that side when EXACTLY ONE exists — the ordinary
 *     case, one real player with some rows missing a side;
 *   - with ZERO known sides, all unknown rows for the name share one bucket;
 *   - with TWO known sides the row is genuinely ambiguous and stands alone in
 *     `name|unknown`. Assigning it would be a coin flip, and a borrowed stat is
 *     worse than an unattributed one.
 *
 * ── WHY THIS IS A BARRIER AND NOT AN ALIAS TABLE (UX-P060, C281 B1) ──
 *
 * The first repair kept an alias table and resolved EAGERLY, row by row, so the
 * policy above was only true for payloads that happened to arrive in a helpful
 * order. C281 executed the real function and measured it: the same three rows gave
 * TWO cards ordered `unknown -> home -> away` (the unknown row was permanently
 * aliased into `home`, and `away` could no longer be separated from it) and THREE
 * ordered `home -> away -> unknown`. An unknown row arriving first silently became
 * evidence for whichever side appeared next.
 *
 * The fix is not a cleverer alias rule — no rule evaluated one row at a time can
 * be order-independent, because the information needed to decide arrives later.
 * Every row is read first, the side sets are learned, and only then is any row
 * committed. `resolveBucketSide` is now a PURE FUNCTION of (name, side, side-set):
 * it holds no state, so there is nothing left for order to perturb.
 *
 * ── THE ORDERING LESSON THAT STILL APPLIES ──
 *
 * Absorbing was once written as `playerMap.set(newKey, entry); delete(oldKey)`.
 * That is correct about grouping and WRONG about order: deleting and re-inserting
 * moves a key to the END of a Map, the final `sort` is stable, so cards with an
 * equal stat count silently REORDERED on screen. The oracle caught it — same set
 * of players, different sequence. **`playerMap` is still never deleted from**, and
 * buckets are still created in row order, so card order is unchanged by all of this.
 */
function resolveBucketSide(
  knownSidesByName: ReadonlyMap<string, ReadonlySet<"home" | "away">>,
  name: string,
  team: TeamSide,
): TeamSide {
  const knownSides = knownSidesByName.get(name.toLowerCase());
  const knownCount = knownSides ? knownSides.size : 0;

  if (team !== "unknown") return team;

  // Unknown side. The decision depends ONLY on how many authoritative sides exist
  // for this name across the WHOLE payload — never on what has been seen so far —
  // which is what makes it permutation-invariant.
  //
  //   0 known sides  → every unknown row for this name shares one bucket.
  //   1 known side   → unambiguous; join it (the pre-existing rule).
  //   2 known sides  → genuinely ambiguous; stand alone. Attaching the row to
  //                    either same-named opponent would be a coin flip, and a
  //                    borrowed stat is worse than an unattributed one.
  if (knownCount === 1) {
    return [...knownSides!][0];
  }
  return "unknown";
}

/**
 * Group raw prop rows into the player cards the dashboard renders.
 *
 * Guarded per item (gotcha #42): one row that throws costs that row, one player
 * that throws costs that player, and every healthy sibling still renders.
 */
export function groupPlayerProps(input: GroupPlayerPropsInput): GroupPlayerPropsResult {
  return groupPlayerPropsTraced(input, null);
}

/**
 * #10340 — WHICH SCRIPT QUESTIONS THE DASHBOARD ACTUALLY DRAWS.
 *
 * A pregame page drew one family three times: the rail, the "All N props" fold
 * (this grouping), and THE SCRIPT below it. Suppressing a script row is only
 * honest when the dashboard really shows that question, and "the row is in
 * `player_props`" does not prove it: a row with no threshold or an unreadable
 * name is rejected here, a stat with no rungs is dropped, and a 1–2 rung "line"
 * draws only its lowest rung. So the trace is built from what is EMITTED:
 *
 *   - `representedScriptKeys` holds the exact `${market_name}|${outcome_name}`
 *     (the key `_build_props_script` writes, unnormalized) of every accepted
 *     `player_props` row behind a rung a card draws — every rung of a ladder,
 *     only the drawn rung of a line;
 *   - `other[]` rows, rows missing either name, rows in an unidentified stat
 *     (#1642 P1b) and rows whose side is genuinely ambiguous (two same-named
 *     opponents) contribute nothing, so their script rows stay visible;
 *   - a player that throws while being built contributes nothing.
 *
 * `players`, `dropped` and `emptyReason` are exactly what `groupPlayerProps`
 * returns for the same input — the trace is bookkeeping beside the grouping,
 * never an input to it.
 */
export function groupPlayerPropsWithCoverage(
  input: GroupPlayerPropsInput,
): GroupPlayerPropsResult & { representedScriptKeys: ReadonlySet<string> } {
  const representedScriptKeys = new Set<string>();
  const result = groupPlayerPropsTraced(input, representedScriptKeys);
  return { ...result, representedScriptKeys };
}

/**
 * #15366 Row 2 — Count the prop rungs that `groupPlayerProps` emits.
 *
 * A ladder emits every rung (`rungs.length`); a 1–2 rung "line" emits one rung.
 * Because both Over and inverted-Under rows of a two-sided market fold onto the
 * same rung (`commitPlayerPropRow`), each two-sided prop counts once and an
 * Under-only prop also counts once.
 */
export function countDrawnPlayerPropRungs(
  players: readonly PlayerData[],
): number {
  let total = 0;
  for (const player of players) {
    for (const stat of player.stats) {
      total += stat.shape === "ladder" ? (stat.rungs?.length ?? 0) : 1;
    }
  }
  return total;
}

/** Convenience wrapper counting the rungs drawn for a raw `GameMarketsResponse` slice. */
export function countDrawnPlayerProps(input: GroupPlayerPropsInput): number {
  return countDrawnPlayerPropRungs(groupPlayerProps(input).players);
}

function groupPlayerPropsTraced(
  input: GroupPlayerPropsInput,
  representedOut: Set<string> | null,
): GroupPlayerPropsResult {
  const {
    playerProps,
    other,
    homeTeam,
    awayTeam,
    homeColor,
    awayColor,
    boxScorePlayers,
  } = input;

  const dropped: DroppedItem[] = [];
  const rows = playerProps ?? [];
  const otherRows = other ?? [];

  const hasPlayerProps = rows.length > 0;
  const hasOtherProps = otherRows.length > 0;
  // No rows at all is the one honest absence, and it is decided BEFORE any
  // parsing so it can never be confused with "everything we had was unreadable".
  if (!hasPlayerProps && !hasOtherProps) {
    return { players: [], dropped, emptyReason: "none" };
  }

  const playerMap = new Map<string, PlayerAccumulator>();
  /**
   * UX-P060 (C281 B1) — name -> the set of AUTHORITATIVE sides seen for it across
   * the whole payload. Populated after every row has been read and before any row
   * is committed, which is what makes identity permutation-invariant. The alias
   * table this replaces resolved eagerly, so `unknown -> home -> away` produced two
   * cards while `home -> away -> unknown` produced three from identical rows.
   */
  const knownSidesByName = new Map<string, Set<"home" | "away">>();
  /** #10340: rung -> the script keys of the rows behind it. Trace only. */
  const rungScriptKeys = representedOut ? new Map<StatRung, string[]>() : null;

  const homeLower = homeTeam?.toLowerCase() ?? "";
  const awayLower = awayTeam?.toLowerCase() ?? "";
  const homeWords = homeLower.split(/\s+/).filter((w) => w.length >= 3);
  const awayWords = awayLower.split(/\s+/).filter((w) => w.length >= 3);

  function detectTeam(marketContext: string): "home" | "away" | "unknown" {
    const ctx = marketContext.toLowerCase();
    const homeMatch = homeWords.some((w) => ctx.includes(w)) || ctx.includes(homeLower);
    const awayMatch = awayWords.some((w) => ctx.includes(w)) || ctx.includes(awayLower);
    if (homeMatch && !awayMatch) return "home";
    if (awayMatch && !homeMatch) return "away";
    // Both match (e.g., "NYY vs BOS") — check ordering: first team mentioned is typically away (visitor)
    if (homeMatch && awayMatch) {
      const homeIdx = homeWords.reduce((min, w) => { const i = ctx.indexOf(w); return i >= 0 && i < min ? i : min; }, 999);
      const awayIdx = awayWords.reduce((min, w) => { const i = ctx.indexOf(w); return i >= 0 && i < min ? i : min; }, 999);
      return homeIdx < awayIdx ? "home" : "away";
    }
    return "unknown";
  }

  /**
   * UX-P058 Item 1 (C277) — THE ROW COMMIT IS ATOMIC, and this is a repair of the
   * guard itself, not a new feature.
   *
   * The per-item `try` (gotcha #42) contained the blast radius of a throw to one
   * row. It did NOT contain the row's PARTIAL WRITES: `playerMap.set` and
   * `stats.set` ran near the top, and a dozen further reads followed — the grade
   * fields, `p.source`, `Math.abs(p.movement)`, any of which can throw on a
   * hostile payload (a throwing getter, a Proxy, a poisoned prototype). A late
   * throw therefore left a player entry, and a stat bucket, ALREADY COMMITTED —
   * with ZERO RUNGS pushed.
   *
   * A zero-rung stat is exactly #1722's precondition. The downstream `continue`
   * added in UX-P056 stops it killing the page, but the guard meant to contain
   * #1722 could still manufacture #1722's input, and a phantom player card with
   * no stats is a claim we never had data for.
   *
   * So the row is read into an immutable candidate FIRST — every field, including
   * the constructed grade row — and only a fully-read row is committed. The read
   * phase can throw and costs exactly one row; the commit phase touches nothing
   * that can throw, because every value in it has already been read.
   */
  interface RowCandidate {
    readonly playerName: string;
    /** Display side; may be a heuristic. */
    readonly team: TeamSide;
    /** Identity side; authoritative (`player_team`) or "unknown". */
    readonly keyTeam: TeamSide;
    readonly headshot: string | undefined;
    readonly statKey: string;
    readonly identified: boolean;
    readonly threshold: number;
    readonly overProb: number;
    readonly movement: number | null;
    /** `Math.abs(movement)`, computed ONCE here so commit never coerces. */
    readonly movementAbs: number | null;
    readonly hit: boolean | null;
    readonly actual: number | null;
    readonly isWinner: boolean | null;
    readonly gradeRow: PropGradeFields;
    readonly sources: readonly string[];
    /** #10340: the row's exact script key, or null when either name is missing. */
    readonly scriptKey: string | null;
  }

  /** PURE READ. Returns null for a benign skip; throws only on a hostile row. */
  function readPlayerPropRow(p: PlayerPropRow): RowCandidate | null {
    const parsed = parsePlayerName(p.market_name || "", p.outcome_name || "");
    if (!parsed || !parsed.player) return null;
    if (p.threshold == null) return null;

    // `team` is for DISPLAY (card colour, team filter) and may be a heuristic.
    // `keyTeam` is for IDENTITY and is authoritative-or-nothing — see the header.
    // #6210: when the subject the outcome names IS one of the two teams — a
    // "Team Sacks" / "Team Total Touchdowns" row — it states its side outright.
    // The matchup string the fallback reads cannot: detectTeam("Denver vs Kansas
    // City") answers "away" for BOTH teams' rows, by first-mention ordering, so
    // once those cards stopped all being called "Team" they would all still have
    // worn the visitor's colour. Measured over the same 15 events: no player's
    // personal name resolves to a side, so every player row takes the "unknown"
    // path and keeps exactly its previous colour; `keyTeam` is untouched, so
    // bucketing is unchanged.
    // Only a subject the OUTCOME supplied may name its own side. A subject taken
    // from the market name can be a matchup ("Set 1 Winner: Bosio vs Cabrera"
    // parses to "Bosio vs Cabrera"), and handing that to detectTeam picks a side
    // by mention order for a card that names both — the one drift this guard
    // removes, measured across the same 15 events.
    const outcomeColon = (p.outcome_name || "").indexOf(":");
    const subjectSide =
      outcomeColon > 0 &&
      parsed.player === propSubjectDisplay((p.outcome_name || "").slice(0, outcomeColon).trim())
        ? detectTeam(parsed.player)
        : "unknown";
    const team: TeamSide =
      p.player_team ??
      (subjectSide !== "unknown"
        ? subjectSide
        : detectTeam(parsed.team || p.market_name || ""));
    const keyTeam: TeamSide =
      p.player_team === "home" || p.player_team === "away" ? p.player_team : "unknown";
    // UX-P060 (C281 B1) — NORMALIZE TO A PRIMITIVE EXACTLY ONCE.
    //
    // The previous repair read `p.movement` here and then merely PROBED it with a
    // discarded `Math.abs(...)`, still carrying the RAW value onto the candidate.
    // Commit then coerced the same value a second time, outside the guard, AFTER
    // it had already mutated the player, stat, rung, grade and source. A value
    // whose first coercion succeeds and whose second throws — a stateful getter or
    // a Proxy — therefore aborted the entire grouping instead of recording one
    // drop. The probe proved the value was coercible ONCE; it is the SECOND
    // coercion that had no guard.
    //
    // `Number()` here is that single coercion, inside the try. Both the value and
    // its magnitude are carried as primitives, so nothing downstream re-reads the
    // caller's object. For an ordinary number this is the identity, so the
    // production oracle is unchanged; a NaN still compares false exactly as before.
    const rawMovement = p.movement ?? null;
    const movement = rawMovement == null ? null : Number(rawMovement);
    const movementAbs = movement == null ? null : Math.abs(movement);
    // #9454: a card is an OVER ladder, and the Under leg's typed `hit` is the
    // Under's verdict. Pooled, every O/U line served with both legs carried one
    // hit and one miss, so `readPropGrade` withheld it (60 of 102 cards on
    // /events/14780548), and `rung.hit` was whichever leg arrived first
    // (Ferguson, 1 catch: `1.5+` read HIT). The Over leg of the same market
    // already states the verdict, so the Under leg keeps its `actual` and
    // contributes no verdict. Not flipped: complementing a verdict is the
    // client adjudicating, and a push has no complement.
    const underLeg = p._inverted === true;
    const verdict = underLeg ? null : (p.hit ?? null);
    // #10340: only a row that names BOTH halves has a key the server and this
    // page spell the same way (`pp.get(k, '')` vs `?? ""` part on a null).
    const marketName = p.market_name;
    const outcomeName = p.outcome_name;
    const scriptKey =
      typeof marketName === "string" && marketName !== "" &&
      typeof outcomeName === "string" && outcomeName !== ""
        ? `${marketName}|${outcomeName}`
        : null;
    const candidate: RowCandidate = {
      playerName: parsed.player,
      team,
      keyTeam,
      headshot: p.player_headshot ?? undefined,
      statKey: (parsed.stat || "prop").toLowerCase(),
      identified: parsed.identified,
      threshold: p.threshold,
      overProb: p.over_probability as number,
      movement,
      hit: verdict,
      actual: p.actual ?? null,
      isWinner: underLeg ? null : (p.is_winner ?? null),
      // Constructed HERE, in the read phase, so a throwing grade field cannot
      // leave a half-built player behind.
      gradeRow: {
        actual: p.actual ?? null,
        hit: verdict,
        is_winner: underLeg ? null : (p.is_winner ?? null),
        resolution_source: p.resolution_source ?? null,
      },
      // A compatibility key is not a venue. Read all fields before committing
      // so malformed provenance cannot leave a partially mutated player card.
      sources: Object.freeze(p.source_mark
        ? p.source_mark.sources.map((source) => source.key)
        : p.source === "bainluck" ? [] : [p.source as string]),
      // Both `movement` and `movementAbs` are primitives normalized above, inside
      // this guarded read. The commit phase must never coerce anything.
      movementAbs,
      scriptKey,
    };
    return Object.freeze(candidate);
  }

  /** MUTATION ONLY. Every value here was already read; nothing here can throw. */
  function commitPlayerPropRow(c: RowCandidate): void {
    const bucketSide = resolveBucketSide(knownSidesByName, c.playerName, c.keyTeam);
    const playerKey = identityKey(c.playerName, bucketSide);
    if (!playerMap.has(playerKey)) {
      playerMap.set(playerKey, {
        name: c.playerName,
        team: c.team,
        headshot: c.headshot,
        stats: new Map(),
      });
    }

    const playerEntry = playerMap.get(playerKey)!;
    // #10126 — a bucket keyed to an authoritative side shows under THAT side.
    // The card's display team used to be whichever row created the bucket, so
    // when one of Deshaun Watson's untagged rows came first (11 of 43 on
    // /events/14780550 carry no `player_team`) his Browns card read "unknown"
    // and the dashboard's team filter, which keeps an unknown card under both
    // teams, showed him under the Steelers too. The bucket already knew his side.
    if (bucketSide !== "unknown") playerEntry.team = bucketSide;
    if (c.headshot && !playerEntry.headshot) playerEntry.headshot = c.headshot;

    if (!playerEntry.stats.has(c.statKey)) {
      playerEntry.stats.set(c.statKey, { rungs: [], sources: new Set(), movement: null, movementAbs: null, gradeRows: [], identified: true });
    }

    const statEntry = playerEntry.stats.get(c.statKey)!;
    // #1642 P1b: one unidentified row poisons the bucket for all of them —
    // the bucket is only a person if every row that landed in it named one.
    if (!c.identified) statEntry.identified = false;
    const existingRung = statEntry.rungs.find((r) => r.threshold === c.threshold);
    let rung: StatRung;
    if (existingRung) {
      if (c.overProb != null && (existingRung.overProb == null || c.overProb > existingRung.overProb)) {
        existingRung.overProb = c.overProb;
      }
      if (c.hit != null && existingRung.hit == null) existingRung.hit = c.hit;
      rung = existingRung;
    } else {
      rung = {
        threshold: c.threshold,
        overProb: c.overProb,
        sources: 1,
        movement: c.movement,
        hit: c.hit,
      };
      statEntry.rungs.push(rung);
    }
    // #10340: a row whose side is genuinely ambiguous (two same-named
    // opponents, see `resolveBucketSide`) carries no coverage claim.
    const ambiguous = bucketSide === "unknown" && (knownSidesByName.get(c.playerName.toLowerCase())?.size ?? 0) >= 2;
    if (rungScriptKeys && c.scriptKey != null && !ambiguous) {
      const keys = rungScriptKeys.get(rung);
      if (keys) keys.push(c.scriptKey);
      else rungScriptKeys.set(rung, [c.scriptKey]);
    }
    // Queue #190 Item 3: carry the server-side settled grade (actual stat +
    // is_winner) at the player+stat level (same actual across all thresholds).
    if (c.actual != null) statEntry.serverActual = c.actual;
    if (c.isWinner != null && statEntry.serverIsWinner == null) statEntry.serverIsWinner = c.isWinner;
    // UX-P040 (#1638): keep the raw grading fields so `readPropGrade` can tell
    // "graded a loser" from "never graded" — `is_winner` alone cannot, being a
    // non-nullable column defaulted to false.
    statEntry.gradeRows.push(c.gradeRow);
    c.sources.forEach((source) => statEntry.sources.add(source));
    // UX-P060 (C281 B1): a comparison of two stored primitives — no coercion, so
    // this line cannot throw after the mutations above it.
    if (c.movementAbs != null && (statEntry.movementAbs == null || c.movementAbs > statEntry.movementAbs)) {
      statEntry.movement = c.movement;
      statEntry.movementAbs = c.movementAbs;
    }
  }

  // ── READ EVERY ROW, THEN LEARN THE SIDES, THEN COMMIT ──
  //
  // UX-P060 (C281 B1). The read/commit split already existed for atomicity; this
  // adds a BARRIER between the two so identity is decided with full knowledge.
  // A row's bucket must not depend on which rows happen to precede it.
  //
  // Commit order is unchanged — `candidates` preserves row order and dropped rows
  // are skipped in both versions — so `playerMap` insertion order, and therefore
  // card order among equal-stat players, is exactly what it was.
  const candidates: RowCandidate[] = [];
  rows.forEach((p, index) => {
    try {
      const candidate = readPlayerPropRow(p);
      if (candidate) candidates.push(candidate);
    } catch (err) {
      dropped.push({ kind: "player_prop_row", at: String(index), message: messageOf(err) });
    }
  });

  // Only ACCEPTED rows teach us a side. A row that was dropped by the guard is not
  // evidence about the world — counting it would let a hostile row change how a
  // healthy one is attributed, which is the blast radius this whole module exists
  // to close.
  for (const c of candidates) {
    if (c.keyTeam !== "home" && c.keyTeam !== "away") continue;
    const nameKey = c.playerName.toLowerCase();
    let sides = knownSidesByName.get(nameKey);
    if (!sides) {
      sides = new Set();
      knownSidesByName.set(nameKey, sides);
    }
    sides.add(c.keyTeam);
  }

  for (const candidate of candidates) commitPlayerPropRow(candidate);

  // Scan "other" markets for player props (double/triple doubles, etc.)
  interface OtherCandidate {
    readonly playerName: string;
    readonly team: TeamSide;
    readonly statKey: string;
    /**
     * `null` for an unpriced row. The row still names a PLAYER, and the player
     * bucket is still created for it — see `commitOtherRow`.
     */
    readonly probability: number | null;
    readonly source: string;
    /**
     * The row's real line, when its label carries one. `null` keeps the old
     * 0.5 default — see `commitOtherRow`.
     */
    readonly threshold: number | null;
  }

  /**
   * UX-P058 Item 1, the `other[]` half. Same rule: read everything, then commit.
   * This pass is where #1722 came from, so it is the last place a partial write
   * belongs — and note the ORDER below is load-bearing. The unpriced check
   * (`probability == null`) must happen in the READ phase, because that is the
   * check UX-P056 added to stop an unpriced row creating a zero-rung stat; doing
   * it after a commit would restore the original bug exactly.
   */
  function readOtherRow(o: OtherMarketRow): OtherCandidate | null {
    // #6217 — a scoring race ("Pittsburgh vs Cleveland: Race to 21 Points") is a
    // TEAM market and names no player, so it never becomes a card here. Without
    // this, the suffix strip below takes "Points" off "Race to 21 Points", keeps
    // "Race to 21" as the person, and "Points" passes the STAT_TYPES check: on
    // Steelers @ Browns (/events/14780550, 2026-10-01) the PIT filter ended with
    // five "Race to N" player cards. Decided by the market's own name, before
    // any stat word is read out of it — the server's `_is_scoring_race_market`
    // order. The races already have their real home: the Additional Markets
    // race ladder (#1627) reads them with this same predicate.
    if (isScoringRaceMarket(o.market_name)) return null;
    if (isTeamStatOrDefenseLine(o.market_name, o.outcome_name)) return null;
    const parsed = parsePlayerName(o.market_name || "", o.outcome_name || "");
    if (!parsed || !parsed.player || !parsed.stat) return null;
    const statLower = parsed.stat.toLowerCase();
    if (!STAT_TYPES.some((st) => st.toLowerCase() === statLower)) return null;
    // UX-P097: the label's own line, which `parsePropLabel` has always parsed
    // and this pass has always discarded — so every `other`-derived rung
    // rendered at 0.5 whatever its real line was ("Bubba Chandler: Strikeouts
    // O/U 4.5" showed as Strikeouts 0.5). Wrong numbers, not missing ones.
    const label = parsePropLabel(o.outcome_name);
    const parsedThreshold = label ? Number(label.threshold) : NaN;
    return Object.freeze({
      playerName: parsed.player,
      team: detectTeam(parsed.team || o.market_name || ""),
      statKey: statLower,
      probability: o.probability ?? null,
      source: o.source as string,
      threshold: Number.isFinite(parsedThreshold) ? parsedThreshold : null,
    });
  }

  function commitOtherRow(c: OtherCandidate): void {
    // `other[]` rows carry no `player_team`, so identity is always unknown here
    // and this pass groups exactly as it did before.
    const bucketSide = resolveBucketSide(knownSidesByName, c.playerName, "unknown");
    const playerKey = identityKey(c.playerName, bucketSide);
    if (!playerMap.has(playerKey)) {
      playerMap.set(playerKey, {
        name: c.playerName,
        team: c.team,
        stats: new Map(),
      });
    }
    // #10126 — same rule as `commitPlayerPropRow`.
    if (bucketSide !== "unknown") playerMap.get(playerKey)!.team = bucketSide;
    // UNPRICED ROWS STOP HERE, and the placement of this line is load-bearing
    // twice over.
    //
    // It must come AFTER the player bucket exists, because that is what the
    // pre-change code did and the bucket's creation order decides CARD ORDER: on
    // event 15191146 an unpriced Rhys Hoskins row at `other[43]` creates his
    // bucket before Angel Genao's at `other[55]`, and skipping the row outright
    // moved Hoskins to `other[57]` and swapped two cards on screen. The oracle
    // caught that; it is a real if small user-visible change, and this is a
    // repair queue, not a re-ranking of the dashboard.
    //
    // It must come BEFORE the STAT is created, because that is #1722 itself: a
    // row with no price cannot contribute a rung, and a stat with zero rungs is
    // what dereferenced `sortedRungs[0]` and killed the page.
    //
    // So: an unpriced row names a player and nothing more. `sources` is credited
    // only for rows that made it in — counting a source for a price we never got
    // would overstate the card.
    if (c.probability == null) return;

    const playerEntry = playerMap.get(playerKey)!;
    if (!playerEntry.stats.has(c.statKey)) {
      playerEntry.stats.set(c.statKey, { rungs: [], sources: new Set(), movement: null, movementAbs: null, gradeRows: [], identified: true });
    }
    const statEntry = playerEntry.stats.get(c.statKey)!;
    // 0.5 stays the fallback for labels that carry no line (the Yes/No/NRFI
    // rows), so nothing that renders today changes shape.
    statEntry.rungs.push({ threshold: c.threshold ?? 0.5, overProb: c.probability, sources: 1, movement: null });
    statEntry.sources.add(c.source);
  }

  otherRows.forEach((o, index) => {
    let candidate: OtherCandidate | null;
    try {
      candidate = readOtherRow(o);
    } catch (err) {
      dropped.push({ kind: "other_row", at: String(index), message: messageOf(err) });
      return;
    }
    if (candidate) commitOtherRow(candidate);
  });

  // Build player data with box score actuals
  const boxPlayers = boxScorePlayers ?? [];
  const result: PlayerData[] = [];

  for (const [, entry] of playerMap) {
    try {
      const stats: PlayerStat[] = [];
      /** #10340: keys behind the rungs this card draws; kept only if the card is. */
      const drawnKeys: string[] = [];
      const traceDrawn = (rungs: readonly StatRung[]) => {
        if (!rungScriptKeys) return;
        for (const r of rungs) drawnKeys.push(...(rungScriptKeys.get(r) ?? []));
      };

      for (const [statKey, statData] of entry.stats) {
        const sortedRungs = statData.rungs.sort((a, b) => a.threshold - b.threshold);
        // #1722 — THE INVARIANT, kept separate from the cause on purpose.
        //
        // `shape` is "line" whenever there are fewer than 3 rungs, and that
        // INCLUDES ZERO — so the else-branch below reads `sortedRungs[0]` on an
        // empty array. The sibling ladder branch was already written defensively
        // (`sortedRungs[0]?.hit`); the branch that could actually be reached
        // empty was not, which is the whole bug.
        //
        // Fixing only the upstream cause would leave that dereference one future
        // caller away from killing the page again. A stat with no rungs is not a
        // stat, so it never reaches the shape decision.
        if (sortedRungs.length === 0) continue;
        const shape: "ladder" | "line" = sortedRungs.length >= 3 ? "ladder" : "line";

        // Find actual from box score — match by meaningful last name (skip Jr/Sr/III)
        //
        // Dead in production TODAY and deliberately so: `box_score_data.players`
        // is a dict keyed by player name, `.length` on it is undefined, and the
        // caller's `hasBoxScore` therefore never lets this path run. That is
        // ruling 003 — grading a prop by matching player names is adjudication —
        // and `PlayerPropsSettledGrade.test.tsx` pins it OFF. Carried unchanged
        // rather than deleted, because deleting it would hide the decision.
        let actual: number | null = null;
        const boxKey = STAT_TO_BOX_SCORE[statKey];
        if (boxKey && boxPlayers.length > 0) {
          const suffixes = new Set(["jr", "jr.", "sr", "sr.", "ii", "iii", "iv"]);
          const parts = entry.name.split(" ").filter(w => !suffixes.has(w.toLowerCase()));
          const lastName = (parts.pop() || "").toLowerCase();
          if (lastName.length >= 2) {
            const match = boxPlayers.find((bp) => {
              const bpParts = bp.name.split(" ").filter(w => !suffixes.has(w.toLowerCase()));
              const bpLast = (bpParts.pop() || "").toLowerCase();
              return bpLast === lastName;
            });
            if (match?.stats?.[boxKey] != null) {
              actual = match.stats[boxKey];
            }
          }
        }

        if (shape === "ladder") {
          stats.push({
            type: statKey.replace(/\b\w/g, (c) => c.toUpperCase()),
            shape: "ladder",
            rungs: sortedRungs,
            sources: statData.sources.size,
            movement: statData.movement,
            actual,
            serverActual: statData.serverActual ?? null,
            serverHit: sortedRungs[0]?.hit ?? null,
            serverIsWinner: statData.serverIsWinner ?? null,
            grade: readPropGrade(statData.gradeRows, { samePlayerStat: statData.identified }),
            ...splitOf(statData, sortedRungs),
            ...allHitLineOf(statData, sortedRungs),
          });
          if (statData.identified) traceDrawn(sortedRungs);
        } else {
          const best = sortedRungs[0];
          stats.push({
            type: statKey.replace(/\b\w/g, (c) => c.toUpperCase()),
            shape: "line",
            threshold: best.threshold,
            overProb: best.overProb,
            sources: statData.sources.size,
            movement: statData.movement,
            actual,
            serverActual: statData.serverActual ?? null,
            serverHit: best.hit ?? null,
            serverIsWinner: statData.serverIsWinner ?? null,
            grade: readPropGrade(statData.gradeRows, { samePlayerStat: statData.identified }),
            // A two-rung "line" (Nix TDs: HIT 1+, MISS 2+) splits the same way.
            ...splitOf(statData, sortedRungs),
            ...allHitLineOf(statData, sortedRungs),
          });
          // A line draws ONE rung; a second threshold is not on the card.
          if (statData.identified) traceDrawn([best]);
        }
      }

      if (stats.length === 0) continue;

      const initials = entry.name
        .split(" ")
        .map((w) => w[0])
        .join("")
        .slice(0, 2)
        .toUpperCase();

      const color = entry.team === "home" ? (homeColor || "#3B82F6") :
                    entry.team === "away" ? (awayColor || "#EF4444") :
                    (homeColor || awayColor || "#3B82F6");

      result.push({
        name: entry.name,
        team: entry.team,
        initials,
        color,
        headshot: entry.headshot,
        stats,
      });
      if (representedOut) for (const k of drawnKeys) representedOut.add(k);
    } catch (err) {
      dropped.push({ kind: "player", at: entry.name, message: messageOf(err) });
    }
  }

  // Sort by most props (interesting players first)
  result.sort((a, b) => b.stats.length - a.stats.length);

  // UX-P058 Item 2: decided from what actually happened, not guessed at by the
  // caller. `dropped` non-empty with nothing surviving means a guard ate the
  // section — POISON, and the surface must say so rather than draw a blank.
  // Note the drop can come from any of the three kinds, including `player`:
  // a throw while BUILDING the last surviving card empties the section just as
  // completely as a row that never parsed.
  const emptyReason: GroupPlayerPropsResult["emptyReason"] =
    result.length > 0 ? null : dropped.length > 0 ? "unreadable" : "clean";

  return { players: result, dropped, emptyReason };
}
