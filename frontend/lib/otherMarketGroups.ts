/**
 * Grouping and duplicate-merging for the event page's "Additional Markets"
 * section (UX-P037, gaps K10 + K11).
 *
 * Why this module exists — four things measured on SIX live games, 2026-08-09:
 *
 * 1. The category patterns below are NFL/NBA-shaped (coin toss, gatorade,
 *    halftime, MVP) and match nothing MLB emits, so 100% of rows on 6/6 games
 *    fell into one bucket titled "Other Markets". That is gap K11.
 * 2. A single card rendered 34–61 outcome bars, because the old cap limited
 *    CARDS per category, never OUTCOMES per card. That is gap K10.
 * 3. The header counted `market_name` groups, so it read "1 markets grouped by
 *    category" above 34 bars.
 * 4. Worst: outcomes merged by label kept whichever probability was FURTHEST
 *    FROM 0.5. Across the six games there were 92 duplicate label pairs, 86% of
 *    them materially disagreeing, so the page rendered
 *    "Ronald Acuña Jr.: Home Runs O/U 0.5 — 91%" (the wire carried 0.095, 0.125
 *    and 0.905). Preferring the extreme systematically prefers exactly what a
 *    stale or illiquid Polymarket midpoint looks like — gotcha #19.
 *
 * The statistic was on the wire the whole time: every Polymarket prop label is
 * `Player: Statistic O/U Threshold`. Same shape as UX-P036's finding on the
 * divergence section — data we fetched and declined to show.
 *
 * PURE: no I/O, no React, no DB.
 */

import { atLeastLine } from "@/lib/atLeastLine";
import { oldestSourceStamp } from "@/lib/sourceAge";

/**
 * How far two probabilities carrying the SAME label may differ and still be
 * treated as one price.
 *
 * Above this, the client cannot say which is right: `other` rows carry only
 * `market_name`, `outcome_name`, `probability` and `source`, so there is no
 * field that distinguishes them. Showing both would be showing source
 * divergence, which the standing *"the blend is the product"* ruling forbids;
 * showing the extreme is the bug this module exists to remove. So a
 * materially-disagreeing label is WITHHELD and counted — never silently
 * dropped, and never guessed at.
 */
export const AGREEMENT_TOLERANCE = 0.02;

/**
 * Float slack on the tolerance comparison. `0.52 - 0.5` is `0.020000000000000018`
 * in IEEE 754, so a bare `>` withholds a pair that is EXACTLY at tolerance.
 */
const TOLERANCE_EPSILON = 1e-9;

/** Outcome bars shown up-front on one card; the rest sit in a disclosure. */
export const MAX_OUTCOMES_PER_CARD = 8;

/** Cards shown up-front in one category; the rest sit in a disclosure. */
export const MAX_CARDS_PER_CATEGORY = 5;

/** Category that collects rows whose label names a player statistic. */
export const PLAYER_PROPS_CATEGORY = "Player Props";

/**
 * The bucket a row lands in when no `CATEGORY_PATTERNS` entry claims it — "gap
 * K11" in this file's own header. Named rather than spelled out at each of its
 * use sites so the render can ask *"is this the fallback?"* without matching a
 * literal, which is the check #4286 needs.
 */
export const FALLBACK_CATEGORY = "Other Markets";

export interface OtherMarketRow {
  market_name?: string | null;
  outcome_name?: string | null;
  probability?: number | null;
  source?: string | null;
  /**
   * When we last saw this row's price (#4970 card half). Optional AND nullable
   * because production emits both shapes: the key is absent on completed events
   * and present-but-null elsewhere. See the note on `GameMarketsResponse`.
   */
  observed_at?: string | null;
  /**
   * #6138. Who won, and who says so. Carried verbatim to `LabeledRow` and read
   * only by `outcomeRowVerdict` — the three states (grade / served-null /
   * absent) are that function's to discriminate, not this module's. See the
   * note on `GameMarketsResponse["other"][number].is_winner`.
   */
  is_winner?: boolean | null;
  resolution_source?: string | null;
  /** The market this row belongs to (served on every `other` row). */
  _market_id?: number | null;
}

export interface ParsedPropLabel {
  player: string;
  statistic: string;
  /** Kept as the source string so "0.5" never renders as "0.5000000001". */
  threshold: string;
}

/** `Ronald Acuña Jr.: Home Runs O/U 0.5` → player / statistic / threshold. */
const PROP_LABEL_RE = /^(.+?):\s*(.+?)\s+O\/U\s+(\d+(?:\.\d+)?)\s*$/;

/**
 * Separators a child title may be joined to its parent's with, once the parent
 * has been removed: `Parent: Child`, `Parent - Child`, `Parent — Child`,
 * `Parent · Child`, or the tennis case, a bare space.
 */
const PREFIX_JOINERS = /^[\s:·\-–—|]+/;

/** `Total Sets: O/U 2.5` → `Total Sets O/U 2.5`. */
const COLON_BEFORE_OU = /:\s+(?=O\/U\b)/;

/** Escape a wire string so it can be spliced into a RegExp as a literal. */
function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * The outcome's own name, with its card's name removed from the front.
 *
 * ── THE WIRE, VERBATIM (live US Open match `15301138`, 2026-09-04 09:58 PT) ──
 *
 *     market_name  US Open WTA: Jessica Pegula vs Leylah Fernandez
 *     outcome_name US Open WTA: Jessica Pegula vs Leylah Fernandez Set 2 Winner
 *     outcome_name US Open WTA: Jessica Pegula vs Leylah Fernandez Set 1 Winner
 *     outcome_name US Open WTA: Jessica Pegula vs Leylah Fernandez Game Spread +/-4.5
 *     outcome_name US Open WTA: Jessica Pegula vs Leylah Fernandez Total Sets: O/U 2.5
 *     outcome_name US Open WTA: Jessica Pegula vs Leylah Fernandez Match O/U 21.5
 *
 * A Polymarket tennis event is a parent market with nested children (gotcha
 * #18), and every child arrives carrying the parent's whole title. Printed
 * unaltered inside a card ALREADY HEADED with that title, each row wrapped over
 * four lines on a phone and the thing that distinguished it — `Set 2 Winner` —
 * came last, after 46 characters the reader had already read on the line above.
 *
 * Two properties that must survive edits here:
 *
 * - **A row never loses its name.** If the child title is nothing but the
 *   parent's, the original string is kept: a blank label is worse than a
 *   repetitive one.
 * - **Only a real prefix is removed.** The match is anchored at position 0 and
 *   compared on collapsed whitespace/case, so `Yes`, `No`, `Jessica Pegula` and
 *   every MLB/NFL prop label — none of which begin with their market's name —
 *   come through byte-identical.
 */
export function stripCardPrefix(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
): string {
  return childTitleRemainder(marketName, outcomeName) ?? (outcomeName ?? "").trim();
}

/**
 * The child market's own title, when this "outcome" is really an undecomposed
 * nested child — otherwise null.
 *
 * This is `stripCardPrefix`'s decision, exposed so a caller can act on the
 * DISTINCTION rather than only on the shortened string. The two answers differ
 * in kind and the section needs both:
 *
 * - non-null → the wire row is a child market's TITLE, so the text names a
 *   QUESTION and no side of it. `Set 1 Winner` does not say for whom.
 * - null → the wire row is a real outcome (`Yes`, `No`, `Iga Swiatek`, every
 *   MLB/NFL prop label), and its text already names a side.
 */
export function childTitleRemainder(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
): string | null {
  const outcome = (outcomeName ?? "").trim();
  const market = (marketName ?? "").trim();
  if (!outcome || !market) return null;

  // Built from the market's own tokens with `\s+` between them, so the match is
  // insensitive to case and to run-length of whitespace while still being
  // anchored: only a genuine prefix is consumed, and the REMAINDER keeps the
  // wire's own casing.
  const prefix = new RegExp(
    `^${market.split(/\s+/).map(escapeRegExp).join("\\s+")}`,
    "i",
  );
  const head = prefix.exec(outcome);
  if (!head) return null;

  const rest = outcome.slice(head[0].length).replace(PREFIX_JOINERS, "").trim();
  // Nothing but the parent's own name is not a child title, it is a row whose
  // name happens to equal its card's. It keeps its original string (a blank
  // label is worse than a repetitive one) and is NOT treated as a question.
  if (!rest) return null;
  return rest.replace(COLON_BEFORE_OU, " ");
}

/**
 * The set a row is about — `Set 1 Winner` → 1 — or null when it names no set.
 *
 * Anchored, so `Set Handicap +/-1.5` (no number) and `Total Sets O/U 2.5` (the
 * word is not first) are both correctly null: neither is about one named set,
 * and neither is decided by a set finishing.
 */
export function setNumberFromLabel(label: string | null | undefined): number | null {
  const match = /^set\s*(\d+)\b/i.exec((label ?? "").trim());
  if (!match) return null;
  const n = Number(match[1]);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * The player, statistic and threshold encoded in a Polymarket prop label, or
 * null when the label carries none.
 *
 * Null is the IMPORTANT case, not the edge case: NFL novelty props, golf and
 * the bare `Yes` / `No` / `NRFI` rows all land here, and every one of them must
 * keep rendering exactly as it does today.
 */
export function parsePropLabel(
  outcomeName: string | null | undefined,
): ParsedPropLabel | null {
  if (typeof outcomeName !== "string") return null;
  const match = PROP_LABEL_RE.exec(outcomeName.trim());
  if (!match) return null;
  const [, player, statistic, threshold] = match;
  if (!player.trim() || !statistic.trim()) return null;
  return { player: player.trim(), statistic: statistic.trim(), threshold };
}

/** Category that collects team stat and team defense/special-teams lines. */
export const TEAM_LINES_CATEGORY = "Team Lines";
const TEAM_STAT_MARKET_RE =
  /(?:^|:\s*|\s[-–—]\s*)team\s+(?!(?:total(?:\s+points)?|points|score)(?:\s*[:(\-–—]|\s+o\/u\b|\s*$))/i;

const CATEGORY_PATTERNS: Array<{ pattern: RegExp; category: string; subtitle: string }> = [
  { pattern: /first\s*(score|td|touchdown|goal|basket)/i, category: "Game Props", subtitle: "scoring & flow" },
  { pattern: /halftime|half\s*time|leader\s*at/i, category: "Game Props", subtitle: "scoring & flow" },
  { pattern: /overtime|OT\b|extra\s*time/i, category: "Game Props", subtitle: "scoring & flow" },
  { pattern: TEAM_STAT_MARKET_RE, category: TEAM_LINES_CATEGORY, subtitle: "team stat lines" },
  { pattern: /coin\s*toss|gatorade|anthem|color/i, category: "Novelty Props", subtitle: "fun markets" },
  { pattern: /mvp|most\s*valuable/i, category: "MVP", subtitle: "game MVP probability" },
  { pattern: /double\s*double|triple\s*double/i, category: "Player Performance", subtitle: "statistical milestones" },
  { pattern: /both\s*teams?\s*(to\s*)?score/i, category: "Game Props", subtitle: "scoring & flow" },
];

export function isTeamDefenseLine(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
): boolean {
  return /\bD\/ST\b/i.test(marketName || "") || /\bD\/ST\s*:\s*\S+/i.test(outcomeName || "");
}

export function isTeamStatOrDefenseLine(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
): boolean {
  return TEAM_STAT_MARKET_RE.test(marketName || "") || isTeamDefenseLine(marketName, outcomeName);
}

/** Unchanged fallback for rows whose label names no statistic. */
export function categorizeMarketName(name: string): { category: string; subtitle: string } {
  for (const { pattern, category, subtitle } of CATEGORY_PATTERNS) {
    if (pattern.test(name)) return { category, subtitle };
  }
  /* #4286: THE FALLBACK'S SUBTITLE WAS THE SECTION HEADING, LOWER-CASED.
     A reader met `Additional Markets` (section), then `Other Markets` (card),
     then `additional markets` (card subtitle) — three names for one idea in
     four lines, before a single market appeared. The first two at least locate
     you; the third carries no information any reader could act on, so it is
     empty and the render skips an empty subtitle.

     Empty rather than removed from the type: every other category has a real
     subtitle that says something its title does not (`scoring & flow`,
     `statistical milestones`), and widening the field to optional would push a
     null check onto every call site to describe one bucket. */
  return { category: FALLBACK_CATEGORY, subtitle: "" };
}

/** `Set 1 Winner: Swiatek vs Zheng` → scope `Set 1`, sides `Swiatek` / `Zheng`. */
const SCOPED_WINNER_MARKET = /^(.+?)\s+winner\s*:\s*(.+?)\s+vs\.?\s+(.+?)\s*$/i;

/**
 * The SAME question with the scope written last — `Phantom Academy vs. Noir
 * Verse: Map 1` → sides `Phantom Academy` / `Noir Verse`, scope `Map 1`.
 *
 * Tennis puts the scope first and the word `winner` before the colon; esports
 * puts the matchup first and the scope after it, with no `winner` anywhere. One
 * question, two grammars, and `SCOPED_WINNER_MARKET` can only read the first —
 * so on `/events/15310602` both map markets were classified as restatements of
 * the hero and the page rendered no Additional Markets section at all (#5555).
 *
 * ── WHY THIS IS NOT THE `:`-GRAMMAR WIDENING THE ISSUE WARNS AGAINST ────────
 *
 * Because the exemption is still granted by `PERIOD_SCOPE`, not by the colon.
 * Measured over every event-linked open market on production (2026-09-12
 * 09:5xZ): **7,926** carry a `vs … :` shape, and of those exactly **151**, in
 * **66** events, have a tail in the period vocabulary — `Map 1` (66), `Map 2`
 * (66), `Map 3` (19) and nothing else. The tails this refuses are the ones it
 * should: `Spread` (390), `Total Sets O/U 2.5` (309), `Total Goals` (246),
 * `BTTS` (208), `Team Total`, `Overtime`, `Total Maps`. A `:` rule would have
 * exempted all 7,926 and put the hero's own number back in the rail (#3575).
 *
 * The near miss is `A vs B: 1st Half Winner` (132) and `First Half Winner`
 * (94), refused here because `PERIOD_SCOPE` has no room for the trailing word.
 * That refusal costs nothing and was checked rather than assumed: **all 226 of
 * those markets serve THREE outcomes** (home/draw/away), so they never match
 * `findWinProbMarkets`' two-sided pair clause and were never being hidden. The
 * 151 map markets all serve exactly TWO, which is why they were.
 *
 * Both sides are bounded by `[^:]` rather than `.+?`, so this reads only the
 * single-colon shape it was measured on — all 151 carry exactly one colon. That
 * also keeps it off `Counter-Strike: G2 vs TYLOO - Map 1 Winner`, whose scope
 * hangs off a DASH and whose rows are a bare `Yes`/`No`: un-hiding that one
 * would print `Yes 50%` at a reader, which is the defect `periodWinnerParts`
 * was narrowed to prevent in the first place. It stays filtered, as before.
 */
const SUFFIX_SCOPED_WINNER_MARKET = /^([^:]+?)\s+vs\.?\s+([^:]+?)\s*:\s*([^:]+?)\s*$/i;

/** A scope that names ONE PERIOD of a match — `Set 1`, `1st Half`, `Map 2`. */
const PERIOD_SCOPE = /^(?:\d+(?:st|nd|rd|th)?\s+)?(?:set|period|quarter|inning|frame|half|map|leg)(?:\s*\d+(?:st|nd|rd|th)?)?$/i;

/**
 * `PERIOD_SCOPE` with the position CAPTURED, from whichever side carries it.
 *
 * Same vocabulary and same shape as `PERIOD_SCOPE` on purpose — it matches
 * exactly the strings that one matches, and adds only the two capture groups.
 * Keep the two in step: a period word added to one belongs in the other, or
 * that period's rows silently lose their ordering. A test walks every word in
 * the vocabulary through both, so the pair cannot drift without going red.
 */
const PERIOD_SEQUENCE = /^(?:(\d+)(?:st|nd|rd|th)?\s+)?(?:set|period|quarter|inning|frame|half|map|leg)(?:\s*(\d+)(?:st|nd|rd|th)?)?$/i;

/**
 * Where a period sits in its match — `Set 3` → 3, `1st Half` → 1 — or null when
 * the scope names no numbered position.
 *
 * This is `setNumberFromLabel`'s general cousin and deliberately a SEPARATE
 * function: that one answers "which tennis set does a finishing set decide?"
 * and is anchored on the word `set` because a `Map 2` never freezes when a
 * tennis set ends. This one answers "what order do these rows go in?", which
 * every period vocabulary has — so it reads the number off either side of the
 * word, because production writes it both ways (`Set 3`, `1st Half`).
 *
 * Null for `Half` and `Period`, which name a period but not WHICH one. A card
 * carrying one of those is not an enumeration this can order, and says so by
 * returning null rather than guessing a position.
 */
export function periodSequenceFromScope(scope: string | null | undefined): number | null {
  const match = PERIOD_SEQUENCE.exec((scope ?? "").trim());
  if (!match) return null;
  const digits = match[1] ?? match[2];
  if (digits === undefined) return null;
  const n = Number(digits);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/**
 * A market asking who wins ONE NAMED PERIOD, **and saying who the two sides
 * are** — `Set 1 Winner: Swiatek vs Zheng`. Null for anything else.
 *
 * It is not the moneyline and it is in none of the maps above: the hero answers
 * the MATCH, the games map answers the TOTALS. Measured on `/events/15305580`
 * (2026-09-06 14:20Z) the payload carried `Set 1 Winner: Swiatek vs Zheng | Yes
 * = 0.735` and `Set 2 Winner: … | Yes = 0.72` — two real, properly sided
 * questions that appear nowhere else on the page.
 *
 * ── WHY THE TEST IS "CAN I NAME IT", NOT "IS IT PERIOD-SHAPED" ──────────────
 *
 * The first cut of this matched the WORDS `<period> winner` anywhere in the
 * name, which spared markets it could not then name. Production has them:
 *
 *     Counter-Strike: G2 vs TYLOO - Map 1 Winner   Yes 0.500 / No 0.500
 *
 * `map 1 winner` matches, but the `vs` comes before the scope so there is no
 * `Winner: A vs B` to read sides out of — the exemption would have un-hidden
 * the market and left the rows reading `Yes 50%` / `No 50%`. That is the exact
 * defect this change exists to remove, newly introduced on esports pages
 * (measured: 186 esports and 84 football `vs` markets carry a bare `Yes`).
 *
 * So the exemption is granted by the SAME function that produces the label. A
 * market we cannot name keeps falling through to the `winner` keyword and stays
 * filtered, exactly as before.
 *
 * `Match Winner: A vs B` parses but its scope is not a period, so it is
 * correctly refused: that one IS the hero.
 */
export function periodWinnerParts(
  marketName: string | null | undefined,
): { scope: string; first: string; second: string } | null {
  const name = (marketName ?? "").trim();
  const prefix = SCOPED_WINNER_MARKET.exec(name);
  if (prefix) {
    const [, scope, first, second] = prefix;
    return winnerParts(scope, first, second);
  }
  const suffix = SUFFIX_SCOPED_WINNER_MARKET.exec(name);
  if (suffix) {
    const [, first, second, scope] = suffix;
    return winnerParts(scope.replace(SET_SCOPE_THEN_WINNER, "$1"), first, second);
  }
  return null;
}

/**
 * #10038 — Kalshi writes the set question `Carlos Alcaraz vs Alex Michelsen: Set
 * 1 Winner`: scope last, as esports does, but with the `Winner` the esports form
 * leaves out. `PERIOD_SCOPE` has no room for that word, so the name parsed as no
 * period at all, the `winner` rule took both Kalshi set markets for the hero's
 * moneyline, and only Polymarket's `Set 2 Winner: …` reached the card — one leg
 * of it, Michelsen 24%, with no Alcaraz row (`/events/15320475`, 2026-10-01).
 *
 * SETS ONLY. Production (2026-10-01, open, event-linked) carries this tail as
 * `set 1 winner` (12) and `set 2 winner` (18) — and as `1st half winner` (115)
 * and `1st`–`4th quarter winner` (50 each). A half or a quarter can be drawn, so
 * those markets carry a third answer that `scopedWinnerLabel` cannot name and the
 * card would drop it; they stay filtered, as before. A set always has a winner.
 */
const SET_SCOPE_THEN_WINNER = /^(set\s*\d+)\s+winner$/i;

/** The shared tail of both grammars: a period scope and two named sides. */
function winnerParts(
  scope: string,
  first: string,
  second: string,
): { scope: string; first: string; second: string } | null {
  if (!PERIOD_SCOPE.test(scope.trim())) return null;
  if (!first.trim() || !second.trim()) return null;
  return { scope: scope.trim(), first: first.trim(), second: second.trim() };
}

/**
 * #5181 — THE CARD NAMED A CLUB THAT DOES NOT EXIST.
 *
 * On `/events/15298474` (Vancouver Whitecaps FC 3–0 LA Galaxy) the card read
 * `Vancouver vs Los Angeles G`. That is the venue's own `market_name`, printed
 * verbatim, while the SAME payload object carried `home_team:
 * "Vancouver Whitecaps FC"` and `away_team: "LA Galaxy"` — so the page
 * contradicted itself within one screen, the hero spelling the club correctly
 * directly above a card that did not (gotcha #16: prefer our own names to a
 * venue's ticker abbreviations).
 *
 * WHY THE TITLE IS RECOMPOSED RATHER THAN REPAIRED. `Los Angeles G` cannot be
 * mapped back to `LA Galaxy` by string work: it is a truncated `Los Angeles
 * Galaxy`, and our name is the *other* short form, so the two share no prefix
 * and no token. There is nothing in the wire text to fix. The only correct
 * name for this question is the one we already hold.
 *
 * WHY IT IS SCOPED TO A BARE MATCHUP, measured before it was written. Of 757
 * open event-linked markets whose name is a bare `A vs B` (no colon), 714
 * carry sides we DO recognise and only 43 do not — all Kalshi
 * (`Seattle vs A's`, `Karlsruhe vs Cottbus`, `Chicago WS vs St. Louis`). So the
 * broken strings are a minority of a population that is mostly harmless, and a
 * rule keyed on "do we recognise the sides?" would leave the page mixing venue
 * names and ours card by card, unpredictably. Keyed on SHAPE instead, every
 * bare matchup names the two teams the way the hero does, and the reader gets
 * one vocabulary per page.
 *
 * A name carrying anything MORE than the matchup keeps every character: a colon
 * suffix is where the venue puts the threshold, the period and the prop subject
 * (`… : Total Goals`, `… : O/U 2.5`), and none of that is reconstructible from
 * two team names. Refusing those is the whole reason this reads the shape.
 *
 * #6417 — THE OTHER VENUE PUTS IT AFTER A DASH, AND THE RULE DELETED IT.
 * `Deportivo Alavés vs. Valencia CF - Halftime Result` splits into exactly two
 * sides, carries no colon, and was therefore re-titled to `Alavés vs Valencia`.
 * On `/events/15305823`, 0–0 at half time, that printed a correct `Draw >99%`
 * under the FULL-MATCH heading, two inches below a hero saying `Alavés 43%` —
 * the reader saw a live match declared a near-certain draw with 45 minutes
 * left. The number was right; the deleted six characters were the lie. The same
 * deletion fused six distinct questions into one card (`cardName` is the
 * grouping key below), which is how one screen came to show three different
 * draw prices.
 *
 * #5181's measurement was taken on Kalshi's naming, where the qualifier always
 * follows a colon, and was blind to the other venue's separator. Measured
 * 2026-09-15 over open, event-linked, matchup-shaped, colon-free rows:
 * polymarket 5,135 of 6,687 carry a ` - ` qualifier, kalshi 0. Every one of the
 * 5,135 holds EXACTLY ONE separator with the matchup in the head, so splitting
 * at the first one is not a heuristic here, it is the shape.
 *
 * WHY THE QUALIFIER IS KEPT RATHER THAN THE WHOLE NAME REFUSED. Refusing on a
 * dash the way we refuse on a colon would also fix both harms — but it would
 * hand 5,135 rows back to the venue's spelling and give up #5181's ship on
 * three quarters of the population it was written for. The matchup part IS
 * reconstructible from two team names; only the qualifier is not. So we
 * canonicalise the half we can and keep the half we cannot, verbatim.
 *
 * The en- and em-dash variants match zero rows today and are admitted anyway:
 * they are the same grammar, and the cost of a venue rename is this defect
 * again, silently.
 *
 * Layout-safe: `PropMiniCard` renders the title in a plain `div` with no
 * `truncate`, so the longer canonical name WRAPS rather than clipping — checked
 * because at 390px the opposite would have traded this defect for #5161's.
 */
export function canonicalMatchupTitle(
  marketName: string | null | undefined,
  homeTeam: string | null | undefined,
  awayTeam: string | null | undefined,
): string | null {
  const name = (marketName ?? "").trim();
  const home = (homeTeam ?? "").trim();
  const away = (awayTeam ?? "").trim();
  // Both names or nothing: half a matchup is worse than the venue's whole one.
  if (!name || !home || !away) return null;
  // A colon means the name carries more than the matchup — leave it alone.
  if (name.includes(":")) return null;
  // #6417: a SPACED dash separates the matchup from the qualifier that says
  // which question this is. Spaced on both sides on purpose — `Saint-Étienne`
  // is one token and must not be cut in half.
  const separator = name.match(/\s+[-–—]\s+/);
  const matchup = separator ? name.slice(0, separator.index) : name;
  const qualifier = separator
    ? name.slice((separator.index ?? 0) + separator[0].length).trim()
    : "";
  // Exactly two sides. `A vs B vs C` is not a matchup this can name. Read on
  // the matchup part alone, so `Group A - Alavés vs. Valencia` — where the
  // extra text comes FIRST and is just as unreconstructible — now refuses
  // instead of being silently trimmed to the two names.
  const parts = matchup.split(/\s+vs\.?\s+/i);
  if (parts.length !== 2) return null;
  if (!parts[0].trim() || !parts[1].trim()) return null;
  // Home first, matching the hero's own order on the same page; the venue's own
  // dash and qualifier ride along untouched.
  if (!qualifier) return `${home} vs ${away}`;
  return `${home} vs ${away} ${separator?.[0].trim()} ${qualifier}`;
}

/**
 * #8344 — the question alone, when a venue name is `<question>?: <A vs B>`.
 *
 * Polymarket titles a game's side questions "Will there be a run scored in the
 * first inning?: Chicago White Sox vs. Kansas City Royals". On the game's own
 * page the matchup after the colon restates the hero, and "?:" reads as a typo,
 * so the card is headed by the question. Anything else — no "?" before the
 * colon, or a tail that is not exactly two `vs` sides — returns null and keeps
 * the venue's string.
 */
export function askedQuestionTitle(marketName: string | null | undefined): string | null {
  const name = (marketName ?? "").trim();
  const colon = name.lastIndexOf("?: ");
  if (colon <= 0) return null;
  const question = name.slice(0, colon + 1).trim();
  const tail = name.slice(colon + 3).trim();
  const sides = tail.split(/\s+vs\.?\s+/i);
  if (sides.length !== 2 || !sides[0].trim() || !sides[1].trim()) return null;
  return question;
}

/**
 * #1627 — the question alone, when a venue name is `<A> vs <B>: <question>`
 * and A and B are THIS game's two teams.
 *
 * Kalshi heads every side question on a game with its own matchup, and
 * Polymarket with its own spelling of it. On Browns @ Steelers
 * (`/events/14780550`, 390px, 2026-10-01) Additional Markets printed
 * `Pittsburgh vs Cleveland: Race to 35 Points`, `… : Safety`, `… : 1st
 * Touchdown` — seventeen cards, each restating the game the hero names one
 * screen up, in the venue's city names and the opposite order — beside
 * `Steelers vs. Browns: Safety?`. The question is the part after the colon.
 *
 * Only when each side is exactly one of the event's teams and the two are
 * different teams (`eventSideForLabel`, the rule the winner card already uses).
 * A side we cannot place — `New York` on a Yankees–Mets page, or a matchup
 * that is not this game — keeps the venue's whole string, so a market linked to
 * the wrong game still says so on its face. `Set 1 Winner: A vs B` (question
 * first) has no `vs` before its colon and is untouched.
 */
export function matchupPrefixedQuestion(
  marketName: string | null | undefined,
  homeTeam: string | null | undefined,
  awayTeam: string | null | undefined,
): string | null {
  const name = (marketName ?? "").trim();
  const colon = name.indexOf(":");
  if (colon <= 0) return null;
  const question = name.slice(colon + 1).trim();
  if (!question) return null;
  const sides = name.slice(0, colon).split(/\s+vs\.?\s+/i);
  if (sides.length !== 2) return null;
  const first = eventSideForLabel(sides[0], homeTeam, awayTeam);
  const second = eventSideForLabel(sides[1], homeTeam, awayTeam);
  if (first === null || second === null || first === second) return null;
  return question;
}

/**
 * Is this market asking the GAME'S OWN question — the one the hero answers?
 *
 * ═══ #6595 — A LIVE GAME PAGE DECLARED A WINNER ═══
 *
 * `/events/15313117` (Twins v Yankees) at 20:56Z 2026-09-16, read at 390px:
 * the hero said `live · Bottom 11th · 3-3 · Twins 38% / Yankees 62%` and one
 * screen below, Additional Markets said `New York Yankees — Won`. A tied game
 * in extra innings, with the page crowning one side of it.
 *
 * ### The row was real and the filter that should have eaten it is shape-keyed
 *
 * `other[]` carried TWO markets for the same question:
 *
 *   | market_name | rows | probs | is_winner |
 *   |---|---|---|---|
 *   | `New York Yankees vs Minnesota`       | 2 | 0.62 / 0.38 | null |
 *   | `New York Yankees vs. Minnesota Twins`| 1 | 1.0         | TRUE |
 *
 * The first is the live moneyline and `findWinProbMarkets` removes it exactly
 * as designed: two complementary rows summing to ~1.0 ⇒ this is the hero's
 * question, already answered above. The second is a stale weekly Polymarket
 * container (`api_settlement`, observed 04:08Z — before the 17:40Z first pitch)
 * whose losing leg is gone, so it arrives as a SINGLE row, `probs.length === 1`
 * fails the `=== 2` test, and it sails through to render.
 *
 * 🔴 THAT IS THE GENERAL SHAPE, NOT A ONE-OFF. The redundancy filter recognises
 * the hero's question by its two-sided PRICE shape, and a fully-settled market
 * collapses to one leg — so precisely the rows that carry a `Won` are the ones
 * least visible to it. Widening `findWinProbMarkets` to eat single legs would
 * DROP the card (#5540's floor is the warning: dropping blanks pages), and a
 * price a venue really is showing is not the lie. The lie is the VERDICT, so
 * the verdict is what gets withheld, one layer up, where the event's status is
 * known.
 *
 * ### Why this is `canonicalMatchupTitle` and not a vocabulary of period words
 *
 * "Narrower than the game" already has an answer in this module and it is the
 * title function directly above: it REFUSES on a colon (`Set 1 Winner: A vs B`,
 * `…: Race to 7 Points` — the name carries more than the matchup), it splits a
 * spaced-dash qualifier off and KEEPS it (`A vs B - 1st Half`), and it demands
 * exactly two `vs` sides. So a market's question is the game's own question
 * exactly when that function yields the BARE matchup — no qualifier, both our
 * names, nothing else. A word list of period nouns would be a second, private
 * definition of narrowness, drifting from the one the cards are titled by; this
 * cannot drift from it, because it IS it.
 *
 * Returns FALSE whenever the title function declines, which is the fail-safe
 * direction: an unrecognised name keeps today's behaviour and a graded prop
 * keeps its verdict mid-game (codex, 19:15Z: "preserve legitimate graded props
 * during a live game; do not blanket suppress all settled markets while live").
 *
 * Says nothing about WHETHER a verdict may stand — that needs the event status,
 * which this module is not told. `SpecialEventMarkets` holds it and makes the
 * call, the same split `isWinner`/`resolutionSource` are carried raw for.
 */
export function marketIsTheGamesOwnQuestion(
  marketName: string | null | undefined,
  homeTeam: string | null | undefined,
  awayTeam: string | null | undefined,
): boolean {
  const canonical = canonicalMatchupTitle(marketName, homeTeam, awayTeam);
  if (canonical === null) return false;
  return canonical === `${(homeTeam ?? "").trim()} vs ${(awayTeam ?? "").trim()}`;
}

/**
 * A SCORING RACE — "…: Race to 14 Points" — which side reaches a score first.
 *
 * The Swift twin is `SpecialEventMarketsView.isScoringRaceMarket` and the
 * server's is `_SCORING_RACE_RE` in `backend/app/routes/events.py`; all three
 * are the same pattern deliberately, because all three answer the same
 * question ("is this row about a team reaching a score, not about a player and
 * not about the final result").
 *
 * Narrower than "race to" on purpose: the SCORE UNIT is required, so a player
 * race ("Race to 5 catches") — a shape nobody has measured — is left out rather
 * than swept in by grammar.
 */
export function isScoringRaceMarket(marketName: string | null | undefined): boolean {
  return /\brace to\s+\d+(?:\.\d+)?\s+points?\b/i.test(marketName ?? "");
}

/**
 * #1627 — the score a scoring race runs to (`…: Race to 21 Points` → 21), or
 * null when the market is not one. Same pattern as `isScoringRaceMarket`, so
 * the two can never disagree about which markets are races.
 */
export function scoringRaceTarget(marketName: string | null | undefined): number | null {
  const m = /\brace to\s+(\d+(?:\.\d+)?)\s+points?\b/i.exec(marketName ?? "");
  return m ? Number(m[1]) : null;
}

/**
 * #1627 — a category's cards in page order, with its scoring races read as ONE
 * ladder: gathered at the slot of the first race the wire sent, lowest target
 * first. Every other card keeps the wire's order and its slot.
 *
 * On Browns @ Steelers (`/events/14780550`, pregame, 2026-10-01 ~09:50Z) Kalshi
 * sent `Race to 35 / 21 / 14 / 10 Points` and then, after twenty unrelated
 * markets, `Race to 28 Points` — so the card read 35, 21, 14, 10 and the 28 sat
 * behind `+12 more`. A ladder read backwards with a rung missing is not a
 * ladder. Two races to the same score keep their wire order (stable sort).
 */
export function orderScoringRaces<T>(cards: T[], targetOf: (card: T) => number | null): T[] {
  const races = cards
    .map((card) => ({ card, target: targetOf(card) }))
    .filter((r): r is { card: T; target: number } => r.target !== null);
  if (races.length < 2) return cards;
  const ladder = races.sort((a, b) => a.target - b.target).map((r) => r.card);
  const raceSet = new Set(ladder);
  const out: T[] = [];
  let placed = false;
  for (const card of cards) {
    if (!raceSet.has(card)) out.push(card);
    else if (!placed) {
      out.push(...ladder);
      placed = true;
    }
  }
  return out;
}

/**
 * A total scoped to ONE PERIOD — `Philadelphia vs Atlanta: 1st Inning Total`,
 * `Set 1 Total Games`, `Map 2 Total Rounds`. No market map draws these: the maps
 * draw the game total and the sport's first half (`First 5 innings`, `1st half`),
 * so `half` is deliberately absent here and `1st 5 Innings Total` does not match.
 *
 * #9849: `game-markets` now serves the threshold label ("Over 1.5 runs in the 1st
 * inning") where it served a bare `Yes`. The word "over" then tripped the total
 * clause below as if the runs map already showed that line, and the market left
 * the page entirely — as its 2nd–8th inning siblings, labelled that way all
 * along, always had.
 */
const PERIOD_TOTAL_MARKET =
  /(?:^|:\s*)(?:\d+(?:st|nd|rd|th)?\s+)?(?:set|period|quarter|inning|frame|map|leg)(?:\s*\d+(?:st|nd|rd|th)?)?\s+total\b/i;

export function isPeriodTotalMarket(marketName: string | null | undefined): boolean {
  return PERIOD_TOTAL_MARKET.test((marketName ?? "").trim());
}

/** Rows already covered by the market maps / hero above this section. */
export function isRedundantWithMarketMaps(m: OtherMarketRow): boolean {
  const lower = (m.market_name || "").toLowerCase();
  const outLower = (m.outcome_name || "").toLowerCase();
  if (lower.includes("spread") || lower.includes("handicap")) return true;
  if (lower.includes("total") && (outLower.includes("over") || outLower.includes("under"))
      && !isPeriodTotalMarket(m.market_name)) return true;
  // `winner` was written for the moneyline. A PERIOD-scoped winner is a
  // different question with a different answer, and swallowing it is how the
  // page came to render the parent's un-sided `Set 1 Winner 74%` while hiding
  // the sided row carrying the very same number (#3575).
  if (periodWinnerParts(m.market_name) !== null) return false;
  if (lower.includes("moneyline") || lower.includes("winner") || lower.includes("match result")) return true;
  return false;
}

/**
 * The label a `Yes` row on a period-winner market should carry — `Swiatek wins
 * Set 1` — or null when this row is not that.
 *
 * **Only the `Yes` side is named.** `No` on `Set 1 Winner: A vs B` is the
 * complement, and by the standing *"the blend is the product"* ruling one
 * question gets one number; rendering `A wins Set 1 — 74%` beside `A does not
 * win Set 1 — 26%` states the same fact twice. Naming `No` as `B wins Set 1`
 * would instead be a GUESS: it is only true where the period cannot be drawn,
 * which this module has no way to know. So `No` is dropped, never renamed.
 */
export function scopedWinnerLabel(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
): string | null {
  const parts = periodWinnerParts(marketName);
  if (!parts) return null;
  const outcome = (outcomeName ?? "").trim();
  if (/^yes$/i.test(outcome)) return `${parts.first} wins ${parts.scope}`;
  // A SIDE-NAMED ROW IS NAMED, NOT GUESSED (#5555).
  //
  // The paragraph above drops `No` because calling it `B wins Set 1` would be
  // an inference this module cannot make. That reasoning does not reach a row
  // the venue has already labelled with a side: `Phantom Academy vs. Noir
  // Verse: Map 1` ships `Noir Verse 0.465` and `Phantom Academy 0.445` as two
  // separately priced, separately named outcomes, so naming both states what
  // the wire says rather than deriving a complement. It is the same two-sided
  // shape the hero itself renders.
  //
  // Matched against the parsed sides rather than accepted verbatim, so a row
  // whose outcome is neither `Yes` nor a side keeps returning null and keeps
  // being dropped by the caller — no raw venue string reaches a reader. That
  // costs two of the 151 map markets measured on 2026-09-12, where one side is
  // written `6666 wins map 2` instead of `6666`; those pages render the side
  // that does resolve instead of nothing at all, which is the direction this
  // ship is going anyway.
  for (const side of [parts.first, parts.second]) {
    if (side.toLowerCase() === outcome.toLowerCase()) return `${side} wins ${parts.scope}`;
  }
  return null;
}

/**
 * Market names that are just the two-sided win probability shown in the hero.
 *
 * TWO ROWS, OR A BARE YES/NO PAIR. The row count alone was the whole test, and
 * a NAME COLLISION defeats it: on `/events/15305580` (2026-09-06 14:20Z) two
 * different `futures_markets` rows both answered to `US Open WTA: Iga Swiatek
 * vs Qinwen Zheng` — an undecomposed parent with 12 outcomes, and the match
 * market with a clean `Yes 0.795 / No 0.205`. Grouped by name that is 14
 * probabilities, never 2, so the hero's own number escaped the filter and was
 * reprinted in the rail as a bare `Yes 80%` (#3575).
 *
 * The added clause looks for the PAIR rather than counting the group, so it
 * survives a collision. It stays narrow deliberately: exactly one `Yes` and one
 * `No`, summing to one. "Some two rows here sum to 1.0" would nuke a 61-bar MLB
 * prop card on a coincidence.
 */
export function findWinProbMarkets(markets: OtherMarketRow[] | undefined | null): Set<string> {
  const byName = new Map<string, number[]>();
  const yesNo = new Map<string, { yes: number[]; no: number[] }>();
  const hasTeamOrDefenseLine = new Set<string>();
  for (const m of markets ?? []) {
    const name = m.market_name || "";
    if (!byName.has(name)) byName.set(name, []);
    if (m.probability != null) byName.get(name)!.push(m.probability);

    if (!yesNo.has(name)) yesNo.set(name, { yes: [], no: [] });
    const side = (m.outcome_name || "").trim().toLowerCase();
    if (m.probability != null && side === "yes") yesNo.get(name)!.yes.push(m.probability);
    if (m.probability != null && side === "no") yesNo.get(name)!.no.push(m.probability);

    if (isTeamStatOrDefenseLine(name, m.outcome_name)) {
      hasTeamOrDefenseLine.add(name);
    }
  }
  const winProb = new Set<string>();
  for (const [name, probs] of byName) {
    // Two complementary rows make a market BINARY, not the hero. `Set 1 Winner:
    // Swiatek vs Zheng` is `Yes 0.735 / No 0.265` — a perfect two-sided pair
    // about a question the hero does not answer. It was being filtered here as
    // well as by `isRedundantWithMarketMaps`, which is why the page had no
    // sided row left to fall back on.
    if (periodWinnerParts(name) !== null) continue;
    // #5133 — and the same reasoning one question further out. A SCORING RACE
    // ("New Orleans vs Detroit: Race to 7 Points") is a two-sided team market
    // that is not the moneyline: the hero answers "who wins", the race answers
    // "who gets there first", and a game can be won by the side that lost the
    // race. The heuristic below cannot tell them apart, because from here they
    // are the same shape.
    //
    // MEASURED, not hypothesised (`GET /api/events/14780145/game-markets`,
    // 2026-09-11): Kalshi ships six races per NFL game, five of which serve
    // THREE rows and survive this rule by accident. `Race to 7 Points` serves
    // TWO — 0.56 / 0.44 — because its third row, "Neither team reaches 7
    // points" at 0.010, is dropped upstream. So one race in six disappears
    // while its five siblings render, which is the worst of both: not a
    // consistent rule a reader could learn, just a gap.
    if (isScoringRaceMarket(name)) continue;
    // #9849 — a one-period total (`…: 2nd Inning Total`, Over 0.5 at 0.99 / Over
    // 1.5 at 0.01) sums to one by coincidence of its two lines, not because it is
    // the moneyline. Without this its 3rd-inning sibling (0.01 / 0.01) renders
    // and it does not.
    if (isPeriodTotalMarket(name)) continue;
    // Team stat lines and defense lines moved out of player_props[] (e.g.
    // Fantasy Points with `NO Saints D/ST: Over 3.7` at 0.505 and `CIN Bengals
    // D/ST: Over 8.4` at 0.395 summing to 0.90) are never moneylines either.
    if (hasTeamOrDefenseLine.has(name)) continue;
    // #8344 — a market whose name ASKS a question is never the hero's. On
    // `/events/15318167` "Will there be a run scored in the first inning?:
    // Chicago White Sox vs. Kansas City Royals" serves `Yes 0.505 / No 0.495`,
    // the pair clause below took it for the moneyline, and the page's only
    // non-moneyline market rendered nowhere.
    //
    // MEASURED over every event-linked market name carrying a "?" (production,
    // 30 days, 2026-09-24): first-inning run 31, fight method / round / distance
    // 12 each, extra innings 10, `<A vs B>: Safety?`, `Total Corners Odd or
    // Even?` (two legs summing to 1 — eaten by the row-count clause too),
    // `Who wins the toss?`, `Jynxzi vs Speed: who wins in Chess?`. Not one is
    // the game's own winner. The moneyline is named as a matchup, never asked.
    if (name.includes("?")) continue;

    if (probs.length === 2 && Math.abs(probs[0] + probs[1] - 1.0) < 0.1) {
      winProb.add(name);
      continue;
    }
    const pair = yesNo.get(name);
    if (pair && pair.yes.length === 1 && pair.no.length === 1
        && Math.abs(pair.yes[0] + pair.no[0] - 1.0) < 0.1) {
      winProb.add(name);
    }
  }
  return winProb;
}

export interface LabeledRow {
  label: string;
  probability: number | null;
  source: string | null;
  /**
   * When we last saw this row's price (#4970 card half). Carried straight from
   * the wire's `observed_at`; absent and null both mean "no observation on
   * record" and are not distinguished anywhere downstream.
   */
  observedAt?: string | null;
  /**
   * The set this row is about, when the LABEL can no longer say so.
   *
   * `setNumberFromLabel` reads the rendered string, which works only while the
   * string still begins `Set 1 …`. A row renamed to `Swiatek wins Set 1` is the
   * same question and must still freeze when set 1 ends, so the number is
   * carried from the market title instead of re-derived from the label.
   */
  setNumber?: number | null;
  /**
   * The market's own two side names and its period scope, carried for the same
   * reason `setNumber` is: the label has been rewritten and no longer contains
   * the losing side at all. Naming the winner of a set that is over needs both
   * sides, because only one of them is in the label.
   */
  winnerParts?: { scope: string; first: string; second: string } | null;
  /** #6138. Carried from the wire; see `OtherMarketRow.is_winner`. */
  isWinner?: boolean | null;
  resolutionSource?: string | null;
  /**
   * #6595. Does this row's market ask the GAME'S own question — the one the
   * hero answers? Computed here because this is where the two team names are;
   * acted on in `SpecialEventMarkets`, which knows whether the game is over.
   * See `marketIsTheGamesOwnQuestion`.
   */
  gamesOwnQuestion?: boolean;
}

export interface MergedOutcome {
  label: string;
  /**
   * The price the contributing rows agree on — or `null` when NOBODY QUOTED
   * THIS OUTCOME (#8067).
   *
   * The wire serves `probability: null` for a leg whose price the venue
   * withdrew, and this field was a bare `number` fed by `probability ?? 0`, so
   * "no price" and "priced at zero" arrived at the renderer as the same fact.
   * On the settled `/events/14780545` 1st Touchdown board that printed
   * `CJ Daniels — last quote 0%`: a runner nobody was pricing, rendered as a
   * runner the market gave no chance.
   *
   * `null` is not a value the renderer can round; it is the absence of one, and
   * `OutcomeBar` answers it with the row's name and no number at all.
   */
  prob: number | null;
  source: string;
  /**
   * How many wire rows agreed on this price. Drives the `Nx` badge.
   *
   * #8067: rows that carried NO price are not counted when any row did — they
   * agreed to nothing. When no row quoted there is no price to have agreed on,
   * and the count falls back to the rows themselves so the badge keeps meaning
   * "venues holding this outcome" rather than dropping to zero.
   */
  sourceCount: number;
  /**
   * When we last saw this outcome's price — the OLDEST observation among the
   * wire rows that merged into it (#4970 card half).
   *
   * ═══ OLDEST, NOT NEWEST, AND THAT IS THE WHOLE DECISION ═══
   *
   * `mergeOutcomes` collapses every row sharing a label into one, so a single
   * printed number can stand for two venues that agree within
   * `AGREEMENT_TOLERANCE`. If Kalshi refreshed two minutes ago and Polymarket
   * has not moved in three days, the merged row is one where a reader is being
   * shown agreement between a current number and a stale one.
   *
   * Taking the NEWEST would let one live contributor vouch for a row that is
   * mostly stale, which is the reassuring answer rather than the true one.
   * Taking the oldest is CERT-411 round 2's rule for the tournament cards —
   * "a two-market card is as OLD as its oldest leg" — applied to the same
   * problem one surface over, and the same rule is why this is not re-derived
   * with a second definition here.
   *
   * Absent when NO contributing row carried a stamp. It is deliberately not
   * defaulted to "now": a price we cannot date must not read as one we just
   * checked (`lib/sourceAge`'s module header, "ABSENT IS NOT ZERO").
   */
  observedAt?: string | null;
  /**
   * The question this row asks is already answered — a set that has been played
   * out — so its number is a last quote, not a chance. The renderer treats it
   * exactly as it treats a row on a finished game (#2086): no bar.
   */
  decided?: boolean;
  /** Carried from `LabeledRow`; see the note there. */
  setNumber?: number | null;
  /** Carried from `LabeledRow`; see the note there. */
  winnerParts?: { scope: string; first: string; second: string } | null;
  /**
   * The set is over AND this view can say who took it — `Noskova won Set 1`.
   *
   * When present the row states that and NOTHING else: no bar, and no number.
   * `decided` alone downgrades the number to a last quote, which is the right
   * answer while the winner is unknown and the wrong one once it is not. See
   * `decidedSetResult`.
   */
  result?: string;
  /**
   * The score this row names can no longer be reached — a `Medvedev 3-0` on a
   * match Medvedev is two sets down in. It carries a `result` like every other
   * answered row, and this flag on top, because the two states read differently:
   * `Tiafoe won Set 2` is news, `Medvedev 3-0 — no longer possible` is a row
   * being struck off, and a struck row must not be the loudest thing on a card.
   */
  unreachable?: boolean;
  /**
   * #6138 — the settlement grade, merged across the rows that share this label.
   *
   * Carried RAW rather than as a `"won" | "lost"`, because the rule that turns
   * these two fields into a verdict is `outcomeRowVerdict` and it needs to know
   * whether the market is resolved — a fact this module is not told. Reading
   * them here would be the second private copy of a rule whose comment block
   * already says, twice, that it must not be copied (#4788/#6082, CERT-2222,
   * CERT-2517). `SpecialEventMarkets` holds the status and makes the call.
   *
   * ABSENT WHEN THE CONTRIBUTING ROWS DISAGREE — see `mergeOutcomes`.
   */
  isWinner?: boolean | null;
  resolutionSource?: string | null;
  /**
   * #6595. True when ANY contributing row's market asks the game's own
   * question. Merged with OR rather than by agreement — unlike the grade pair
   * above, where disagreement means "we cannot say" and carrying nothing is the
   * honest answer. Here the two directions are not symmetric: a wrongly-set
   * flag withholds a verdict and leaves a price, a wrongly-cleared one crowns a
   * team mid-game. So the merge takes the withholding side.
   */
  gamesOwnQuestion?: boolean;
}

export interface OutcomeMergeResult {
  outcomes: MergedOutcome[];
  /** Labels withheld because their duplicates disagreed beyond tolerance. */
  withheld: number;
}

/**
 * Collapse rows sharing a label into one outcome each.
 *
 * Duplicates that AGREE collapse exactly as they always did, keeping the
 * `sourceCount` badge — that is the legitimate multi-source case the badge was
 * built for, and a single row trivially agrees with itself.
 *
 * Duplicates that DISAGREE are withheld and counted. This is the whole point of
 * the module: the old rule picked `Math.abs(p - 0.5)`-maximal, which is how a
 * 9.5% home-run prop came to render as 91%.
 */
export function mergeOutcomes(rows: LabeledRow[]): OutcomeMergeResult {
  const order: string[] = [];
  const byLabel = new Map<string, LabeledRow[]>();

  for (const row of rows) {
    const label = row.label || "Unknown";
    let bucket = byLabel.get(label);
    if (!bucket) {
      bucket = [];
      byLabel.set(label, bucket);
      order.push(label);
    }
    bucket.push(row);
  }

  const outcomes: MergedOutcome[] = [];
  let withheld = 0;

  for (const label of order) {
    const group = byLabel.get(label) as LabeledRow[];
    /* ── #8067: A ROW NOBODY QUOTED ABSTAINS; IT DOES NOT VOTE ZERO ───────────
       This was `group.map((r) => r.probability ?? 0)`, feeding BOTH the
       agreement test and the merged price, and the coercion was wrong in each.

       The price it produced is the defect Alex can see: on the settled
       `/events/14780545` 1st Touchdown board, CJ Daniels, Puka Nacua and
       Jordan Whittington are served `probability: null` — the venue withdrew
       their price — and no grade either, so #6138's verdict path cannot speak
       for them and they fell through to the price. The page said `last quote
       0%` about three runners nobody had priced. `null` and `0` are different
       facts and stop being the same one here, at the only line that conflated
       them.

       The agreement test is the same mistake facing the other way, and it is
       fixed in the same breath rather than left for the next reader: a null row
       beside a quoted 0.62 spread 0.62 and WITHHELD the label, so an outcome
       one venue was actively pricing vanished off the card because a second
       venue had stopped. Silence is not disagreement — exactly as an ungraded
       row abstains from the grade merge below rather than reading as a loss
       (#4788). Measured 0 of 184 `other` rows in that state on the specimen
       page, so this arm is forward-looking; it is here because the line it
       lives on is the one being corrected, and half a correction leaves the
       coercion in the file for the population that does hit it. */
    const quoted = group
      .map((r) => r.probability)
      .filter((p): p is number => p != null);
    const spread =
      quoted.length > 0 ? Math.max(...quoted) - Math.min(...quoted) : 0;

    if (spread > AGREEMENT_TOLERANCE + TOLERANCE_EPSILON) {
      withheld += 1;
      continue;
    }

    // Set only when a row actually carries one, so an outcome's shape is
    // unchanged for every population that never needed it.
    const carried = group.find((r) => r.setNumber != null)?.setNumber;
    const carriedParts = group.find((r) => r.winnerParts != null)?.winnerParts;
    // The oldest stamp among the rows that merged — see `MergedOutcome.observedAt`.
    // `oldestSourceStamp` and not a local reduce: `SpecialEventMarkets` needs
    // the same answer one layer up, and two copies of "which end of the range"
    // is how the two surfaces come to disagree.
    const oldest = oldestSourceStamp(group.map((r) => r.observedAt));
    /* ── #6138: A MERGED GRADE IS ONLY CARRIED WHEN THE GRADED ROWS AGREE ─────
       Two venues can quote the same question, so a merged row can inherit two
       settlements. Rows that carry NO grade abstain — a question Kalshi has
       settled and Polymarket has not is still settled, and dropping the grade
       because a second venue is slow is the false-negative half of the same
       mistake. But two rows that both claim a grade and DISAGREE about who won
       are a truth defect upstream, and the honest render for a contradiction is
       the live one (`outcomeRowVerdict`'s own words about a row that is both
       retracted and crowned). So: one distinct graded winner ⇒ carry it; two
       ⇒ carry nothing and the row keeps its last quote.

       Read off the pair, not off `is_winner` alone: the never-graded cohort is
       exactly `is_winner: false, resolution_source: null` (#4788), so a group of
       one graded loser and one ungraded row would otherwise look like two
       agreeing losers. `resolution_source` is the only field that separates
       them and is therefore the membership test for "this row claims a grade".
       The retraction is deliberately NOT special-cased here — it is a
       `resolution_source` like any other to this function, and refusing it is
       `outcomeRowVerdict`'s first and unconditional line. */
    const gradedRows = group.filter(
      (r) => r.resolutionSource != null && r.isWinner != null,
    );
    const distinctWinners = new Set(gradedRows.map((r) => r.isWinner));
    const grade = distinctWinners.size === 1 ? gradedRows[0] : null;
    outcomes.push({
      label,
      // The first row that actually carried a price, and `null` when none did.
      // Every quoted row agrees within tolerance by the time we are here, so
      // "the first" is the same number as any other — but it must come from the
      // quoted rows and not from `group[0]`, whose price may be the absent one.
      prob: quoted.length > 0 ? quoted[0] : null,
      source: group[0].source || "unknown",
      sourceCount: quoted.length > 0 ? quoted.length : group.length,
      ...(carried != null ? { setNumber: carried } : {}),
      ...(carriedParts != null ? { winnerParts: carriedParts } : {}),
      ...(oldest !== null ? { observedAt: oldest } : {}),
      ...(grade !== null
        ? { isWinner: grade.isWinner, resolutionSource: grade.resolutionSource }
        : {}),
      // #6595, OR not agreement — see the field's own note for why the two
      // merge differently. Omitted entirely when no contributing row set it, so
      // a caller that never passes team names is byte-identical to before.
      ...(group.some((r) => r.gamesOwnQuestion) ? { gamesOwnQuestion: true } : {}),
    });
  }

  return { outcomes, withheld };
}

export interface MarketCard {
  /** The grouping key, and the heading unless `title` says otherwise. */
  name: string;
  /** #1627: the heading printed, when it differs from `name` (`matchupPrefixedQuestion`). */
  title?: string;
  outcomes: MergedOutcome[];
  withheld: number;
}

export interface MarketCategoryGroup {
  title: string;
  subtitle: string;
  cards: MarketCard[];
  withheld: number;
}

export interface MarketSection {
  categories: MarketCategoryGroup[];
  /** Outcome bars reachable on screen — what the header must count. */
  renderedOutcomes: number;
  /**
   * Of those, the ones that still print a PERCENTAGE — i.e. the rows that have
   * no `result` to state instead and a price to state at all (#8067). #3752:
   * the settled section note promises the reader a last quote, and on a settled
   * tennis page most rows deliberately refuse to show one, so the promise has
   * to be counted rather than assumed.
   *
   * Counted here, off the same array the renderer maps over, so it cannot
   * disagree with the screen. Not conditioned on the event being settled: a
   * row with a `result` shows no number in any state, and the caller that
   * cares about settlement already knows whether it is settled.
   */
  quotedOutcomes: number;
  /** Labels withheld across the whole section. */
  withheld: number;
  /**
   * #8596: the market ids behind the cards this section actually draws, so
   * another section on the page can stand down for a market already shown here
   * (Bigger Picture's game props repeated the first-inning question). Built from
   * the cards that SURVIVE, not the wire, since rows eaten as the hero's moneyline
   * or answered by a market map are not drawn here, and hiding their only other
   * copy would delete them.
   */
  drawnMarketIds: number[];
}

const CATEGORY_ORDER = [
  "MVP",
  "Game Props",
  TEAM_LINES_CATEGORY,
  PLAYER_PROPS_CATEGORY,
  "Player Performance",
  "Novelty Props",
  FALLBACK_CATEGORY,
];

/** The most sets a tennis match can contain — five, and only in the men's draw. */
const MAX_SETS_IN_A_MATCH = 5;

/**
 * How many sets are already over, for a tennis event, from the scores the
 * game-markets payload already carries.
 *
 * A tennis event's `home_score`/`away_score` are SETS WON (measured on the live
 * US Open match `15301138`, 09:58 PT 2026-09-04: `0` / `1` while the second set
 * was being played, with Fernandez a set up). Their sum is therefore the number
 * of completed sets, and it is the only fact this needs — not who won them,
 * which these two numbers cannot say once both sides have one.
 *
 * **It refuses rather than guesses.** A sum above five is not a set count in any
 * tennis match ever played, so a payload whose scores turn out to be games or
 * points returns 0 and nothing is marked decided. Every non-tennis sport returns
 * 0 by the same door.
 */
export function completedSetsForTennis(
  sport: string | null | undefined,
  scores: { home_score?: number | null; away_score?: number | null } | null | undefined,
): number {
  if (!/^tennis/i.test((sport ?? "").trim())) return 0;
  const home = scores?.home_score;
  const away = scores?.away_score;
  if (typeof home !== "number" || typeof away !== "number") return 0;
  if (!Number.isFinite(home) || !Number.isFinite(away) || home < 0 || away < 0) return 0;
  const total = Math.floor(home) + Math.floor(away);
  return total > MAX_SETS_IN_A_MATCH ? 0 : total;
}

/**
 * The side that has taken EVERY set already played, plus the names to say it
 * with. Null whenever that side cannot be identified.
 */
export interface DecidedSetsWinner {
  side: "home" | "away";
  homeTeam: string;
  awayTeam: string;
}

/**
 * Who won the sets that are over — when the score can say so on its own.
 *
 * ── WHY THE TEST IS `min === 0` AND NOT SOMETHING CLEVERER ───────────────────
 *
 * A tennis event carries SETS WON, not a per-set line: `0` / `1` says Noskova
 * is a set up, and says nothing about the ORDER. At `1` / `1` either player
 * could have taken set 1, so no row may name a winner and every decided row
 * keeps today's `last quote` wording. But while one side is still on zero,
 * every set that is over went the same way — so set 1, set 2 … set N all have a
 * winner this function can name without guessing.
 *
 * That is not a corner: it is the state a live match is in for most of its
 * length. Measured on production 2026-09-06, the only live tennis match holding
 * `Set N Winner` markets (`15304906`, Kostyuk–Noskova) sat at `0` / `1` with
 * set 1 over and its row reading `Kostyuk wins Set 1 — last quote 0%`.
 *
 * `box_score_data.tennis.sets` DOES carry the per-set line and would answer the
 * mixed case too. It is deliberately not used: it is not on this payload, and
 * the same read showed it lagging the set score (`[[5, 6]]`, a set still in
 * progress, while `home_score`/`away_score` had already banked `0` / `1`). A
 * later fact and an earlier one disagreeing is exactly when to take the fact
 * that cannot be half-written.
 */
export function decidedSetsWinnerFor(
  sport: string | null | undefined,
  scores:
    | {
        home_score?: number | null;
        away_score?: number | null;
        home_team?: string | null;
        away_team?: string | null;
      }
    | null
    | undefined,
): DecidedSetsWinner | null {
  if (completedSetsForTennis(sport, scores) < 1) return null;
  const home = Math.floor(scores?.home_score as number);
  const away = Math.floor(scores?.away_score as number);
  if (Math.min(home, away) !== 0) return null;
  const homeTeam = (scores?.home_team ?? "").trim();
  const awayTeam = (scores?.away_team ?? "").trim();
  if (!homeTeam || !awayTeam) return null;
  return { side: home > 0 ? "home" : "away", homeTeam, awayTeam };
}

/** Sets each side has already banked, plus the names to pair a market side to. */
export interface TennisSetsWon {
  home: number;
  away: number;
  homeTeam: string;
  awayTeam: string;
}

/**
 * The per-side set tally, when the payload can state one.
 *
 * `decidedSetsWinnerFor` answers "who took the sets that are over", which needs
 * `min === 0` and so goes quiet at 1–1. This answers the strictly weaker
 * question "how many has each banked", which the two numbers always say — and
 * 1–1 is exactly the state where it earns its keep, because a match at one set
 * all has already ruled out BOTH 3–0 finishes.
 *
 * Null below one completed set: nothing is unreachable at 0–0, so a caller that
 * gets null has nothing to do.
 */
export function tennisSetsWonFor(
  sport: string | null | undefined,
  scores:
    | {
        home_score?: number | null;
        away_score?: number | null;
        home_team?: string | null;
        away_team?: string | null;
      }
    | null
    | undefined,
): TennisSetsWon | null {
  if (completedSetsForTennis(sport, scores) < 1) return null;
  const homeTeam = (scores?.home_team ?? "").trim();
  const awayTeam = (scores?.away_team ?? "").trim();
  if (!homeTeam || !awayTeam) return null;
  return {
    home: Math.floor(scores?.home_score as number),
    away: Math.floor(scores?.away_score as number),
    homeTeam,
    awayTeam,
  };
}

/**
 * `Frances Tiafoe wins 3-0` / `Frances Tiafoe 3-0` → the side named and the two
 * final set counts, or null for every label that is not a match score.
 *
 * Both dialects are live in ONE payload — measured on `15304939` at 22:05Z
 * 2026-09-06, Kalshi wrote `Frances Tiafoe wins 3-0` and Polymarket wrote
 * `Daniil Medvedev 3-0` for the same six results — so the `wins` is optional.
 *
 * The numeric guards are what keep this off every other ladder: a winner's
 * tally is 2 or 3 in tennis and nothing else, it must exceed the loser's, and
 * the two together cannot exceed a five-set match. `Set 1 Score 6-4` fails on
 * the first, `Match O/U 21.5` never reaches the regex, and every non-tennis
 * sport is already excluded upstream by `tennisSetsWonFor`.
 */
export function parseMatchScoreOutcome(
  label: string | null | undefined,
): { side: string; won: number; lost: number } | null {
  const match = /^(.+?)\s+(?:wins\s+)?(\d)\s*[-–—]\s*(\d)$/i.exec((label ?? "").trim());
  if (!match) return null;
  const side = match[1].trim();
  const won = Number(match[2]);
  const lost = Number(match[3]);
  if (!side) return null;
  if (won !== 2 && won !== 3) return null;
  if (lost >= won || lost < 0) return null;
  if (won + lost > MAX_SETS_IN_A_MATCH) return null;
  return { side, won, lost };
}

/**
 * Can this match score still happen, given the sets already on the board?
 *
 * `false` ONLY when the label parses, its side pairs one-to-one with exactly
 * one of the two competitors, and the finish it names gives a player FEWER sets
 * than that player has already won. Everything else is `true`, because the cost
 * of the two errors is not symmetric: leaving a dead row priced is today's bug,
 * but striking a live one off is worse — it tells a reader a result cannot
 * happen while they are watching it happen.
 *
 * So it fails open at every door `decidedSetResult` fails closed at, and for
 * the same reasons: an unparseable label, a side that matches both competitors
 * or neither, or a name collision all leave the row exactly as it is today.
 */
export function matchScoreStillReachable(
  label: string | null | undefined,
  sets: TennisSetsWon | null | undefined,
): boolean {
  if (!sets) return true;
  const parsed = parseMatchScoreOutcome(label);
  if (!parsed) return true;

  // #3703 — either way round. The event can name the players by surname
  // (`Alcaraz` / `Michelsen`, /events/15320475, 2026-10-01) while Kalshi's
  // ladder writes `Alex Michelsen wins 2-0`; a one-way containment test placed
  // neither side, failed open, and left both 2-0 rows priced at 1% at one set
  // all. `eventSideForLabel` is the both-ways door #5528 already uses, and it
  // keeps the collision door: a side matching both competitors or neither is
  // null, which is "cannot say whose finish this is".
  const side = eventSideForLabel(parsed.side, sets.homeTeam, sets.awayTeam);
  if (side === null) return true;
  const isHome = side === "home";

  const finalHome = isHome ? parsed.won : parsed.lost;
  const finalAway = isHome ? parsed.lost : parsed.won;
  return finalHome >= sets.home && finalAway >= sets.away;
}

/** Comparable name tokens — accent-folded, case-folded, punctuation dropped. */
function nameTokens(value: string): string[] {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter(Boolean);
}

/**
 * Is this market side the same competitor as this event team?
 *
 * The market names surnames (`Kostyuk`) and the event names people
 * (`Marta Kostyuk`), so the test is token CONTAINMENT rather than equality —
 * every token of the side must appear in the team. Doubles work by the same
 * door: `Bolelli/Vavassori` tokenises to two surnames, both of which must be
 * present.
 */
function sideMatchesTeam(side: string, team: string): boolean {
  const sideTokens = nameTokens(side);
  if (sideTokens.length === 0) return false;
  const teamTokens = new Set(nameTokens(team));
  return sideTokens.every((token) => teamTokens.has(token));
}

/**
 * #5528 — which of the two teams a winner-row names: "home", "away" or null.
 *
 * A label that is one spelling of exactly ONE team — every word of the shorter
 * name inside the longer, either way round (`Boston` / `Boston Red Sox`,
 * `Lloyd Harris` / `Harris`) — is that team. Anything else (`Draw`, `A's`,
 * `New York` on a Yankees–Mets card) is null and keeps the venue's words.
 */
export function eventSideForLabel(
  label: string | null | undefined,
  homeTeam: string | null | undefined,
  awayTeam: string | null | undefined,
): "home" | "away" | null {
  const side = (label ?? "").trim();
  const home = (homeTeam ?? "").trim();
  const away = (awayTeam ?? "").trim();
  if (!side || !home || !away) return null;
  const same = (team: string) => sideMatchesTeam(side, team) || sideMatchesTeam(team, side);
  const isHome = same(home);
  const isAway = same(away);
  if (isHome === isAway) return null;
  return isHome ? "home" : "away";
}

/**
 * #5528 — one team, one name, on the game's own winner card.
 *
 * Kalshi titles the side `Boston`, Polymarket `Boston Red Sox`, and
 * `mergeOutcomes` keys on the label, so one club printed as two rows
 * (`Chicago Cubs Won · Boston Lost · Boston Red Sox Lost`, settled
 * `/events/15319741`, 2026-09-28). Every row that asks the game's own question
 * and names one team takes the FULLEST spelling of that team on offer — the
 * rows' own and our event name — so the rows merge, and a surname-only event
 * (`Harris`) never shortens the venue's `Lloyd Harris`. Rows on any other
 * question, and labels that name no single team, pass through untouched.
 */
export function unifyTeamSpellings(
  rows: LabeledRow[],
  homeTeam: string | null | undefined,
  awayTeam: string | null | undefined,
): LabeledRow[] {
  const sides = rows.map((r) =>
    r.gamesOwnQuestion ? eventSideForLabel(r.label, homeTeam, awayTeam) : null,
  );
  if (sides.every((s) => s === null)) return rows;
  const fuller = (a: string, b: string) => {
    const ta = nameTokens(a).length;
    const tb = nameTokens(b).length;
    return tb > ta || (tb === ta && b.length > a.length) ? b : a;
  };
  const best: Record<"home" | "away", string> = {
    home: (homeTeam ?? "").trim(),
    away: (awayTeam ?? "").trim(),
  };
  rows.forEach((r, i) => {
    const side = sides[i];
    if (side) best[side] = fuller(best[side], r.label.trim());
  });
  return rows.map((r, i) => {
    const side = sides[i];
    return side ? { ...r, label: best[side] } : r;
  });
}

/**
 * `Noskova won Set 1`, or null when this view may not say that.
 *
 * **It fails closed at three separate doors**, because a settled row naming the
 * WRONG player is a far worse render than the frozen quote it replaces:
 *
 *   1. The set is not over, or the score cannot name a winner (`min !== 0`).
 *   2. The market's two sides do not pair one-to-one with the event's two teams
 *      — a name collision, a mislinked market, or a side we cannot resolve.
 *   3. Either side matches BOTH teams, or the same team matches both sides.
 *
 * Any of those and the caller keeps the `last quote` wording, which is never
 * wrong, only weak.
 */
export function decidedSetResult(
  parts: { scope: string; first: string; second: string } | null | undefined,
  winner: DecidedSetsWinner | null | undefined,
): string | null {
  if (!parts || !winner) return null;
  const { first, second } = parts;
  // #10048 — either way round, through the door #3703 and #5528 already use.
  // The event can name the players by surname (`Zverev` / `Norrie`,
  // /events/15320811, 2026-10-01) while Polymarket writes `Set 2 Winner:
  // Alexander Zverev vs Cameron Norrie`; a one-way containment test placed
  // neither side and left set 2 reading `last quote >99%` on a 2–0 final.
  // `eventSideForLabel` is null for a side matching BOTH teams or neither,
  // which is what keeps door 3: two Bryans place no side, so no pairing forms
  // and the row keeps its frozen quote.
  const firstSide = eventSideForLabel(first, winner.homeTeam, winner.awayTeam);
  const secondSide = eventSideForLabel(second, winner.homeTeam, winner.awayTeam);

  // A clean pairing, in one direction or the other: each side placed, and on
  // different teams.
  const straight = firstSide === "home" && secondSide === "away";
  const swapped = firstSide === "away" && secondSide === "home";
  if (!straight && !swapped) return null;

  const homeSide = straight ? first : second;
  const awaySide = straight ? second : first;
  const name = winner.side === "home" ? homeSide : awaySide;
  return `${name} won ${parts.scope}`;
}

export interface MarketSectionOptions {
  /**
   * Sets already played out in this match — the caller's number, never read
   * here. A tennis event's `home_score`/`away_score` ARE the sets each side has
   * won, so their sum is the count of sets that are over; every other sport
   * passes nothing and no row is ever marked decided.
   */
  completedSets?: number;
  /**
   * Who took those sets, when the score can say. Absent — and for every sport
   * but tennis it always is — a decided row keeps stating a last quote.
   */
  decidedSetsWinner?: DecidedSetsWinner | null;
  /**
   * The per-side set tally, which strikes exact-match-score rows the board has
   * already ruled out. Absent and no row is ever struck; see
   * `matchScoreStillReachable`, which fails open at every door.
   */
  setsWon?: TennisSetsWon | null;
  /**
   * #5181: our own names for the two sides, used to re-title a card whose venue
   * name is a bare matchup. Absent — and for a caller that has no event context
   * it always is — every card keeps the venue's string, which is the behaviour
   * this had before.
   */
  homeTeam?: string | null;
  awayTeam?: string | null;
}

/**
 * Build the whole section: filter, categorise, merge, and report honest counts.
 *
 * Player-prop rows are grouped by their STATISTIC, so a live MLB game shows
 * "Home Runs" and "Strikeouts" instead of one 61-bar heap named after the
 * matchup. Everything else keeps the original `categorizeMarketName` path, so
 * NFL, golf and novelty payloads are untouched.
 */
export function buildMarketSection(
  rows: OtherMarketRow[] | undefined | null,
  options: MarketSectionOptions = {},
): MarketSection {
  const all = rows ?? [];
  const completedSets = Math.max(0, Math.floor(options.completedSets ?? 0));
  const winProb = findWinProbMarkets(all);
  const kept = all.filter(
    (m) => !isRedundantWithMarketMaps(m) && !winProb.has(m.market_name || ""),
  );

  // ── #5540: THE FLOOR COUNTS A POPULATION THE PAGE'S GATE NEVER SAW ──────────
  // This used to read `kept.length < 3`, mirroring the event page's own
  // `(gameMarkets.other?.length ?? 0) >= 3`. The same number, applied to two
  // different populations: the page counts the WIRE, this counts what survives
  // `findWinProbMarkets` and `isRedundantWithMarketMaps`. So the page mounts the
  // section and the section returns null, and no one is told anything.
  //
  // The gap is not an edge case. Measured by replaying this module over the real
  // `other[]` wire of 22 events (2026-09-12 07:5x–08:0xZ, live + completed):
  // SIX of the seven LIVE events whose payload passes the page's `>= 3` gate
  // rendered nothing. Five of the six are this floor — including three live
  // tennis matches whose only surviving market is `Set 1 Winner`, a question the
  // hero above it does not answer. (The sixth, an esports match, keeps ZERO rows
  // because its `Map 1` / `Map 2` winners are eaten as the hero's own question —
  // a different defect, filed separately; no floor can rescue a kept set of 0.)
  //
  // WHY ZERO IS THE RIGHT FLOOR AND NOT A SMALLER NUMBER. A binary question is
  // TWO rows on the wire and renders as ONE — `scopedWinnerLabel` drops the `No`
  // complement, because one question gets one number. So any floor above zero is
  // counting wire rows to decide whether a READER has enough to look at, and the
  // two are not the same quantity. What survives the filters above is, by
  // construction, a question the rest of the page does not answer; if a card of
  // it survives every filter below, it is worth its heading. Emptiness is still
  // caught — cards that lose all their outcomes are dropped downstream, and
  // `SpecialEventMarkets` renders nothing on zero categories.
  //
  // Settled pages do not move: all ten completed events in that sample keep 3+
  // rows, so this relaxes nothing a finished game shows. The page's own `>= 3`
  // wire gate is deliberately left alone — the two payloads it hides at 1–2 rows
  // are a stray `(-2.5)` handicap and a 99% BTTS row on a finished match, and
  // neither is a market a reader is missing.
  if (kept.length === 0)
    return { categories: [], renderedOutcomes: 0, quotedOutcomes: 0, withheld: 0, drawnMarketIds: [] };

  interface Draft {
    title: string;
    subtitle: string;
    cardOrder: string[];
    cards: Map<string, LabeledRow[]>;
    cardMarketIds: Map<string, Set<number>>;
    cardTitles: Map<string, string>;
    /** #1627: the score each scoring-race card runs to; see `orderScoringRaces`. */
    cardRaceTargets: Map<string, number>;
  }
  const drafts = new Map<string, Draft>();
  const draftOrder: string[] = [];

  for (const row of kept) {
    // An undecomposed Polymarket parent (gotcha #18) lists its CHILD MARKETS in
    // the outcome slot, so `named` here is a question — `Set 1 Winner`, `Match
    // O/U 21.5` — with no side of it anywhere in the string. Printed against a
    // number it reads as an answer and cannot be one: `Set 1 Winner 74%` never
    // says for whom, `Match O/U 21.5 45%` never says over or under.
    //
    // De-prefixing (the previous ship) made those rows SHORTER; it could not
    // make them readable, because the side is not in the wire text to recover.
    // The sided rows exist — the same payload carried `Set 1 Winner: Swiatek vs
    // Zheng | Yes = 0.735` beside the parent's `… Set 1 Winner = 0.735` — so
    // the question is dropped here and answered by its real sibling below.
    //
    // Measured reach, production 2026-09-06 14:20Z, `status='open'` markets
    // linked to an event: tennis 124 parents / 1,022 rows, table_tennis 35/107,
    // basketball 5/5 (all ITF match parents), and soccer, football, baseball
    // and hockey ZERO — the MLB and NFL payloads this module was built on
    // cannot reach this branch.
    if (childTitleRemainder(row.market_name, row.outcome_name) !== null) continue;

    // De-prefix BEFORE parsing, not after. `parsePropLabel` is non-greedy on
    // its first group, so `US Open WTA: … Total Sets: O/U 2.5` parsed to
    // player `US Open WTA` — a TOUR printed in a slot headed "Player Props ·
    // by statistic". Stripping the parent title first leaves `Total Sets O/U
    // 2.5`, which correctly parses as no player prop at all.
    const named = stripCardPrefix(row.market_name, row.outcome_name);
    const teamLine = isTeamStatOrDefenseLine(row.market_name, row.outcome_name);
    const parsed = teamLine ? null : parsePropLabel(named);

    // `Set 1 Winner: Swiatek vs Zheng` + `Yes` → `Swiatek wins Set 1`. The
    // complementary `No` is dropped rather than renamed: see `scopedWinnerLabel`.
    const scopedWinner = parsed ? null : scopedWinnerLabel(row.market_name, row.outcome_name);
    if (!parsed && !scopedWinner && periodWinnerParts(row.market_name) !== null) continue;

    const categoryMatch = teamLine
      ? { category: TEAM_LINES_CATEGORY, subtitle: "team stat lines" }
      : parsed
      ? { category: PLAYER_PROPS_CATEGORY, subtitle: "by statistic" }
      : categorizeMarketName(row.market_name || "");
    const title = categoryMatch.category;
    const subtitle = categoryMatch.subtitle;
    // Every period-winner question in a match belongs on ONE card, headed with
    // the matchup. Left keyed on `market_name` they became a stack of one-row
    // cards each headed `Set 1 Winner: Swiatek vs Zheng` above a row reading
    // `Swiatek wins Set 1` — the repetition `stripCardPrefix` exists to prevent.
    const winnerParts = scopedWinner ? periodWinnerParts(row.market_name) : null;
    const scopedWinnerCard = winnerParts ? `${winnerParts.first} vs ${winnerParts.second}` : null;
    // #5181: the venue's matchup string is replaced by our own two names; a
    // parsed player prop (titled by its statistic) and a scoped period-winner
    // card (already composed from `periodWinnerParts`) both take precedence and
    // are untouched — this is the last fallback, the one that used to print the
    // wire text verbatim.
    const cardName = parsed
      ? parsed.statistic
      : scopedWinnerCard ??
        canonicalMatchupTitle(row.market_name, options.homeTeam, options.awayTeam) ??
        askedQuestionTitle(row.market_name) ??
        (row.market_name || "Unknown");
    // #1627: the heading drops the venue's matchup when it is this game's own.
    // Display only — `cardName` stays the key, so no two cards merge.
    const cardTitle =
      cardName === row.market_name
        ? matchupPrefixedQuestion(row.market_name, options.homeTeam, options.awayTeam)
        : null;
    // Inside a "Home Runs" card the statistic is redundant; the threshold is
    // not, because a statistic carries several (0.5 and 1.5 both occur live).
    const label = parsed
      ? `${parsed.player}: ${atLeastLine(Number(parsed.threshold))}`
      : scopedWinner ?? (named || "Unknown");
    // Read from the MARKET title, which still says `Set 1` after the label has
    // been rewritten to `Swiatek wins Set 1`. Null for every other row, which
    // keeps falling back to reading its own label.
    const setNumber = winnerParts ? setNumberFromLabel(winnerParts.scope) : null;

    let draft = drafts.get(title);
    if (!draft) {
      draft = {
        title,
        subtitle,
        cardOrder: [],
        cards: new Map(),
        cardMarketIds: new Map(),
        cardTitles: new Map(),
        cardRaceTargets: new Map(),
      };
      drafts.set(title, draft);
      draftOrder.push(title);
    }

    let card = draft.cards.get(cardName);
    if (!card) {
      card = [];
      draft.cards.set(cardName, card);
      draft.cardOrder.push(cardName);
      if (cardTitle) draft.cardTitles.set(cardName, cardTitle);
      // Only a card keyed by its own wire name is that market's card; a player
      // prop or a composed period-winner card merely contains it.
      const raceTarget = cardName === row.market_name ? scoringRaceTarget(row.market_name) : null;
      if (raceTarget !== null) draft.cardRaceTargets.set(cardName, raceTarget);
    }
    if (typeof row._market_id === "number") {
      let ids = draft.cardMarketIds.get(cardName);
      if (!ids) {
        ids = new Set();
        draft.cardMarketIds.set(cardName, ids);
      }
      ids.add(row._market_id);
    }
    card.push({
      label,
      probability: row.probability ?? null,
      source: row.source ?? null,
      // `?? null` collapses absent and null, which is correct here: both mean
      // "no observation on record" and the render treats them identically. The
      // wire produces BOTH — the key goes missing on completed events. See the
      // note on `GameMarketsResponse["other"][number].observed_at`.
      observedAt: row.observed_at ?? null,
      setNumber,
      winnerParts,
      // #6138. `?? null` would collapse ABSENT into a served null here, and
      // those two are NOT the same answer downstream: `outcomeRowVerdict`
      // withholds on `=== null` precisely so that a payload with no key at all
      // keeps today's behaviour through a deploy. Carried as-is.
      isWinner: row.is_winner,
      resolutionSource: row.resolution_source,
      // #6595. Read off the WIRE name, not `cardName`: the card title is
      // already canonicalised (and a scoped-winner card is rebuilt from
      // `periodWinnerParts` entirely), so asking the title would be asking a
      // string this module wrote rather than the question the venue posed.
      gamesOwnQuestion: marketIsTheGamesOwnQuestion(
        row.market_name,
        options.homeTeam,
        options.awayTeam,
      ),
    });
  }

  let renderedOutcomes = 0;
  let quotedOutcomes = 0;
  let withheld = 0;
  const drawnMarketIds = new Set<number>();

  const categories: MarketCategoryGroup[] = draftOrder.map((title) => {
    const draft = drafts.get(title) as Draft;
    let categoryWithheld = 0;

    const cards: MarketCard[] = draft.cardOrder.map((name) => {
      const merged = mergeOutcomes(
        unifyTeamSpellings(
          draft.cards.get(name) as LabeledRow[],
          options.homeTeam,
          options.awayTeam,
        ),
      );
      // Is this card an ENUMERATION — set 1/2/3, the four quarters, three maps
      // — rather than a field of rival candidates? Every row must name its own
      // position for the answer to be yes, so a card that mixes `Set 1 Winner`
      // with anything else keeps the price order it has today rather than
      // interleaving a sequence with rows that have no place in one.
      //
      // Read off `winnerParts.scope`, the MARKET's own words, not the rendered
      // label: by this point the label says `Tiafoe wins Set 3`, and a player
      // whose name ends in a digit would otherwise be read as a position.
      const sequence = new Map<string, number>();
      const sequenced =
        merged.outcomes.length > 1 &&
        merged.outcomes.every((o) => {
          const n = periodSequenceFromScope(o.winnerParts?.scope);
          if (n === null) return false;
          sequence.set(o.label, n);
          return true;
        });
      const seenResults = new Set<string>();
      const outcomes = [...merged.outcomes]
        .map((o) => {
          // A score the board has already ruled out is not a long shot, it is
          // not a result: it is a row that must stop carrying a price. Measured
          // on `15304939` at 22:05Z 2026-09-06, with Tiafoe two sets up, the
          // Polymarket ladder still made `Daniil Medvedev 3-0` its LEADING
          // outcome at 39% — bold, bar filled, directly beneath a card on the
          // same page reading `Tiafoe won Set 2`. Struck here rather than
          // dropped, because a reader who came looking for that score is owed
          // the answer, and a silently missing row is not one.
          if (!matchScoreStillReachable(o.label, options.setsWon)) {
            return {
              ...o,
              decided: true,
              unreachable: true,
              result: `${o.label} — no longer possible`,
            };
          }
          // "Settled means settled" applies inside a live match too: set 1 is
          // over the moment either player has banked a set, so its row stops
          // drawing a live bar at 0% and states a last quote instead.
          // The carried number wins where it exists; everything else still
          // reads its own label, exactly as before.
          const setNumber = o.setNumber ?? setNumberFromLabel(o.label);
          if (setNumber === null || setNumber > completedSets) return o;
          // And where the score can name the winner, the row says THAT — the
          // standing "settled means settled" ruling asks cards for results, and
          // `Kostyuk wins Set 1 — last quote 0%` is a result written as a price.
          // `decidedSetResult` returns null unless it is certain, so the
          // fallback below is the only change most decided rows ever see.
          const result = decidedSetResult(o.winnerParts, options.decidedSetsWinner);
          return result ? { ...o, decided: true, result } : { ...o, decided: true };
        })
        // Struck rows sink, and only struck rows do. Rank 0 is the card's
        // emphasised row — bold, and the only violet bar — so leaving a 39%
        // corpse at the top would keep the exact lie this change exists to
        // remove, merely without a percentage beside it. Set-winner rows are
        // deliberately NOT sunk: they are the story of the match so far and
        // belong where the card's own order puts them.
        .sort((a, b) => {
          const strike = Number(a.unreachable === true) - Number(b.unreachable === true);
          if (strike !== 0) return strike;
          // An ENUMERATION goes in its own order, never in price order. On
          // `/events/15306225` at 01:55 PT 2026-09-07 the three set-winner rows
          // priced 0.565 / 0.565 / 0.560 and rendered `Set 3, Set 1, Set 2` —
          // correctly sorted by a quantity the page ROUNDS AWAY, since all
          // three print `56%`. Sorting a field of rival candidates by price is
          // right and is untouched below; sorting sets 1, 2 and 3 by price
          // shows a reader a scrambled sequence and no reason for it (#3861).
          if (sequenced) {
            const seq = (sequence.get(a.label) as number) - (sequence.get(b.label) as number);
            if (seq !== 0) return seq;
          }
          // #8067. A row nobody quoted has no place in a price order, so it
          // sinks below every priced row — but above a STRUCK one, which is the
          // stronger statement and is already sorted out above. Said explicitly
          // rather than left to `b.prob - a.prob`, which would coerce the
          // absence to 0 and put the row in the one position that reads as a
          // price ("last, because it was worth nothing"). Two unpriced rows
          // fall through to the label tiebreak below, as two equal prices do.
          const quotedOrder = Number(b.prob != null) - Number(a.prob != null);
          if (quotedOrder !== 0) return quotedOrder;
          if (a.prob != null && b.prob != null && b.prob !== a.prob) {
            return b.prob - a.prob;
          }
          // Equal prices must not leave the order to the wire. Set 1 and Set 3
          // were BOTH 0.565, so the tie fell through to `Array.sort`'s
          // stability and the payload decided — and the payload reorders on
          // its own (it arrives ranked by a relevance score that moves with
          // the clock), so the top two rows SWAPPED between two loads of the
          // same page 45 minutes apart with no price change at all. Comparing
          // by codepoint rather than `localeCompare` keeps that answer
          // independent of whatever ICU data the runtime happens to carry.
          return a.label < b.label ? -1 : a.label > b.label ? 1 : 0;
        })
        // #10048 — one sentence per decided set. A set market can arrive as one
        // row per PLAYER (Kalshi and Polymarket both write `Set 1 Winner` with
        // outcomes `Alexander Zverev` / `Cameron Norrie`), and `decidedSetResult`
        // answers for the market, so both rows got the same `result`. On
        // /events/15320811 (Zverev 2–0 Norrie, production 10:5xZ 2026-10-01) the
        // card read `Alexander Zverev won Set 1` twice and `… won Set 2` twice.
        // A `result` replaces the whole row, so the repeat says nothing new: keep
        // the first. Struck rows each name a different score and are never folded.
        .filter((o) => {
          if (!o.result || o.unreachable === true) return true;
          if (seenResults.has(o.result)) return false;
          seenResults.add(o.result);
          return true;
        });
      renderedOutcomes += outcomes.length;
      // A row with a `result` renders the result and no number (`OutcomeBar`
      // returns before the percentage in both its remaining branches only when
      // there is none), so it is not a quote the header may promise.
      //
      // #8067 adds the second way a row shows no number: nobody quoted it. The
      // counter's own note says it exists because the promise has to be counted
      // rather than assumed, and a row rendering its name and nothing else is
      // exactly the row a count of quotes may not include.
      quotedOutcomes += outcomes.filter((o) => !o.result && o.prob != null).length;
      categoryWithheld += merged.withheld;
      const cardTitle = draft.cardTitles.get(name);
      return {
        name,
        ...(cardTitle ? { title: cardTitle } : {}),
        outcomes,
        withheld: merged.withheld,
      };
    });

    withheld += categoryWithheld;
    // A card can be emptied entirely by withholding; it must not render as a
    // headed card with no bars.
    const drawnCards = orderScoringRaces(
      cards.filter((c) => c.outcomes.length > 0),
      (c) => draft.cardRaceTargets.get(c.name) ?? null,
    );
    for (const c of drawnCards) {
      for (const id of draft.cardMarketIds.get(c.name) ?? []) drawnMarketIds.add(id);
    }
    return {
      title: draft.title,
      subtitle: draft.subtitle,
      cards: drawnCards,
      withheld: categoryWithheld,
    };
  });

  return {
    categories: categories
      .filter((c) => c.cards.length > 0)
      .sort((a, b) => {
        const ai = CATEGORY_ORDER.indexOf(a.title);
        const bi = CATEGORY_ORDER.indexOf(b.title);
        return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
      }),
    renderedOutcomes,
    quotedOutcomes,
    withheld,
    drawnMarketIds: [...drawnMarketIds].sort((a, b) => a - b),
  };
}
