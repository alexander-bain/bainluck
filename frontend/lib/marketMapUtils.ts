import { AGREEMENT_TOLERANCE } from "./otherMarketGroups";
import { outcomeRowVerdict } from "@/components/futures/OutcomeRow";

export function posOnRail(value: number, min: number, max: number): number {
  return Math.max(0, Math.min(100, ((value - min) / (max - min)) * 100));
}

/**
 * #10171: a number printed ON the rail — a quoted line, an axis tick — says the
 * value it is drawn at. Totals lines are almost always half-points, and
 * `Math.round` printed the 7.5 line as `PRE-GAME 8` beside `FINAL 8 runs`
 * (`/events/15322407`, PHI@ATL 6–2), which reads as a game that landed on its
 * line when it went over. Whole values stay whole; anything else keeps one
 * decimal, as the ladder's own `Over 7.5` does.
 */
export function railNumber(value: number): string {
  return value % 1 === 0 ? String(value) : value.toFixed(1);
}

/**
 * Float slack on the tolerance comparison, matching `otherMarketGroups`:
 * `0.52 - 0.5` is `0.020000000000000018` in IEEE 754, so a bare `>` would
 * withhold a pair sitting EXACTLY at tolerance.
 */
const TOLERANCE_EPSILON = 1e-9;

export interface RungCollapseResult<T> {
  rows: T[];
  /** Redundant rows removed because their duplicates agreed. */
  collapsed: number;
  /** Rungs withheld because their duplicates disagreed beyond tolerance. */
  withheld: number;
}

/**
 * Collapse market-map rows that describe the SAME rung into one row each.
 *
 * Why this exists — measured on production 2026-08-09, event 15191147
 * (Athletics @ Boston Red Sox, final). Its `period_markets` bucket carried 28
 * `half_total` rows spanning only 7 real thresholds, because FOUR different
 * games' Kalshi tickers were linked to one event:
 *
 *   KXMLBF5TOTAL-26JUL27…, -26JUL28…, -26JUL29…, -26JUL30…  on an Aug 9 game.
 *
 * The 1st-half total ladder therefore painted every rung four times, and two
 * of those repeats disagreed outright — `Over 1.5` rendered as 99% immediately
 * above `Over 1.5` at 1%. The corruption is not only cosmetic: the duplicated
 * points are fed to `buildDensityFromThresholds`, which quadruples their
 * weight, and to the closest-to-50% `reduce` that places the pre-game O/U
 * marker, so a wrong line can be picked from a repeated point.
 *
 * The monotonicity filter downstream cannot catch this. It tests
 * `prob <= lastProb`, and equal duplicates pass trivially, so a run of four
 * identical rungs slides straight through the guard meant to keep the ladder
 * sane.
 *
 * Policy is deliberately IDENTICAL to the "Additional Markets" section
 * (UX-P037): duplicates that agree collapse to one row; duplicates that
 * materially disagree are WITHHELD, never averaged and never resolved by
 * picking the more extreme value. The event page gets one agreement rule, not
 * two — hence the shared `AGREEMENT_TOLERANCE` import rather than a second
 * constant. Showing both sides would be showing source divergence, which the
 * standing *"the blend is the product"* ruling forbids.
 *
 * The full-game `totals` path already deduped by threshold (keeping the
 * highest `bookmaker_count`); the period paths and both spread paths never
 * did. This closes that inconsistency rather than inventing a new rule.
 *
 * PURE: no I/O, no React. Input order is preserved.
 */
export function collapseDuplicateRungs<T>(
  rows: T[],
  keyOf: (row: T) => string,
  probOf: (row: T) => number,
): RungCollapseResult<T> {
  const order: string[] = [];
  const byKey = new Map<string, T[]>();

  for (const row of rows) {
    const key = keyOf(row);
    let bucket = byKey.get(key);
    if (!bucket) {
      bucket = [];
      byKey.set(key, bucket);
      order.push(key);
    }
    bucket.push(row);
  }

  const kept: T[] = [];
  let collapsed = 0;
  let withheld = 0;

  for (const key of order) {
    const group = byKey.get(key) as T[];
    if (group.length === 1) {
      kept.push(group[0]);
      continue;
    }

    const probs = group.map(probOf);
    const spread = Math.max(...probs) - Math.min(...probs);

    if (spread > AGREEMENT_TOLERANCE + TOLERANCE_EPSILON) {
      withheld += 1;
      continue;
    }

    kept.push(group[0]);
    collapsed += group.length - 1;
  }

  return { rows: kept, collapsed, withheld };
}

export function rgbaFromIntensity(intensity: number, rgb: string): string {
  const alpha = 0.10 + (intensity / 100) * 0.78;
  return `rgba(${rgb},${alpha.toFixed(2)})`;
}

/**
 * DOES THIS BAND DRAW A SHAPE, OR ONE FLAT COLOUR? (#3210)
 *
 * Alex, from a production LOOK of `/events/15304847` at 390px:
 *
 *   > The band underneath is a single flat purple block — the card promises a
 *   > distribution and draws none.
 *
 * ═══ WHY THE TEST IS THE RENDERED COLOUR AND NOT A RUNG COUNT ═══
 *
 * The obvious rule is "fewer than three rungs cannot describe a shape", and it
 * is true — `buildDensityFromThresholds` turns N thresholds into N−1 PDF
 * points, and with a single point every segment is assigned that same point's
 * density, so the rail comes out mathematically constant. Two rungs are the
 * common tennis case and that is the case in the issue.
 *
 * But a rung count is a PROXY, and the three events measured on production on
 * 2026-09-05 show it is the wrong one. `/events/15304420` had **three**
 * game-total rungs — 36.5, 38.5 and 40.5 — and every one of them was quoted at
 * `over_probability` 0.20. Three rungs, two PDF points, both with `dp = 0`, so
 * the whole band normalises to zero and paints one flat wash. A count-based
 * test calls that card a distribution; the reader sees the same solid block.
 *
 * So the question is asked of the thing the reader actually looks at: the rail
 * paints one `<div>` per segment coloured by `rgbaFromIntensity`, and if every
 * one of those divs gets the SAME colour string then the band is one block, by
 * construction, whatever produced it. No tolerance to tune and no threshold to
 * defend — the predicate is exact about the pixels.
 *
 * ═══ WHAT IT DELIBERATELY DOES NOT CATCH ═══
 *
 * A band with two barely-distinguishable colours (say intensity 96 beside 95)
 * would read solid to a reader and passes this test. That is on purpose: every
 * looser rule needs a perceptual constant nobody has measured, and the cost of
 * being strict here is only that a card keeps a band it could have replaced —
 * never that a card loses one it earned. Widen it when a production LOOK
 * produces the counter-example, not before.
 *
 * PURE: no I/O, no React.
 */
export function densityDrawsShape(density: number[], accentRgb: string): boolean {
  if (density.length < 2) return false;
  const first = rgbaFromIntensity(density[0], accentRgb);
  return density.some((d) => rgbaFromIntensity(d, accentRgb) !== first);
}

/**
 * Spelled out to nine, because these are counts in a sentence and not data:
 * "Two lines quoted" is Alex's own wording in #3210 and "2 lines quoted" is
 * not. Above nine the digits win, as they do in any house style.
 */
const COUNT_WORDS = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"];

/**
 * `"Two lines quoted"` — what a map says INSTEAD of promising a distribution
 * it cannot draw (#3210).
 *
 * Alex listed three options on that issue and this is the sentence from his
 * own text: *"Two lines quoted" with the rungs named is true and useful;
 * "Final games distribution" over a solid bar is not.* The rungs are named
 * directly beneath it — see `MarketMap`'s inline ladder — so the count is not
 * a substitute for the content, it is the heading over it.
 *
 * Note what this deliberately does NOT replace: the live and settled subtitles
 * ("Where it's heading / landed vs what was expected") describe the MARKERS on
 * the rail, which are drawn whether or not the band has a shape. Only the
 * sentences that claim a *distribution* are answerable by this one.
 */
export function quotedLinesPhrase(rungCount: number): string {
  const word = COUNT_WORDS[rungCount] ?? String(rungCount);
  return `${word} ${rungCount === 1 ? "line" : "lines"} quoted`;
}

/**
 * `"Eight lines settled"` — the same sentence for a ladder that has stopped
 * quoting and started grading (#6169).
 *
 * The docstring above is the reason this exists: the count "is not a substitute
 * for the content, it is the heading over it". Once #3769's grading reaches a
 * card, the content underneath is `cleared` / `not cleared` with no percentage
 * anywhere on it, so a heading that calls those eight rows quotes describes
 * something the reader cannot see. One card, one tense — the same rule that
 * makes `ladderGraded` all-or-nothing.
 *
 * "Settled" and not "graded": the house word for this state is settled
 * (CLAUDE.md, *settled means settled*), and it is already what the rest of the
 * page says about a finished market.
 */
export function settledLinesPhrase(rungCount: number): string {
  const word = COUNT_WORDS[rungCount] ?? String(rungCount);
  return `${word} ${rungCount === 1 ? "line" : "lines"} settled`;
}

/**
 * The tense a band's own sentence is in — `"Final"` once the game is over,
 * `"Expected"` while it still has not been played.
 *
 * ═══ #3210 NAMED THREE TENSES AND FIXED TWO ═══
 *
 * That issue's whole finding was that one sentence was serving every tense: a
 * match in play was told where its games `"Final"`-ly landed while an ACTUAL
 * rung sat on the rail beside it counting them as they were played. The fix
 * added a settled arm ("Where it landed vs what was expected") and a live arm
 * ("Where it's heading vs what was expected"), and both are gated on a
 * scoreboard being present.
 *
 * The PRE-GAME arm was never given one. It is the fall-through, so it still
 * reaches the literal `"Final"` — and so does a live or settled card with no
 * score to show. Read on production 2026-09-06 on `/events/15305464`, Phillies
 * vs Braves, status `scheduled`, four hours before first pitch:
 *
 *     RUNS MAP
 *     Runs map                              Projected 8
 *     Final runs distribution
 *     0 ──────────── 6 ──────────── 12+          (8)
 *
 * "Projected 8" and "Final runs distribution" are one card making two claims
 * about the same unplayed game. The margin map directly above it says
 * "Final run-margin distribution" for the same reason and by the same
 * fall-through.
 *
 * This is Alex's *settled means settled* ruling read from the other end: if a
 * finished game must not be described in the future tense, an unstarted one
 * must not be described in the past. Nothing here is a data problem — the band,
 * the rail and the marker are all correct. Only the sentence over them is.
 *
 * `"Expected"` rather than `"Projected"` on purpose, even though the headline
 * beside it reads "Projected 8": this file already established
 * *expected → final* as its settled-language pair ("Total: expected vs final",
 * "Where it landed vs what was expected"). Reusing that pair keeps one
 * vocabulary on the card instead of introducing a third word for the same idea.
 *
 * Takes the map's own `status` so the two call sites cannot drift apart — the
 * margin and totals bands sit on one card, and #3210's own note is that fixing
 * one and leaving the other is *worse than the bug*.
 */
export function distributionTense(status: "pre" | "live" | "done"): "Final" | "Expected" {
  return status === "done" ? "Final" : "Expected";
}

export interface ParsedSpread {
  team: string;
  threshold: number;
  probability: number;
  pregame_mark?: number | null;
  source: string;
  isHome: boolean;
  margin: number;
  /**
   * ═══ #4598: THE NUMBER IS NOT THE QUESTION — THE UNIT IS PART OF IT ═══
   *
   * The unit the venue quoted this rung IN, lower-case and plural as the
   * outcome says it (`"games"`, `"sets"`, `"runs"`), or `null` where the
   * outcome names none (`"Lakers -4.5"`, which is every points sport we
   * carry).
   *
   * It exists because a margin ladder keyed on `(side, threshold)` folded two
   * different questions into one rung. Read off production 2026-09-09 19:29
   * PT, `/api/events/15308439/game-markets`, the US Open men's semi-final
   * Tiafoe (home) vs Shelton:
   *
   *     Ben Shelton wins by over 1.5 sets    0.305   kalshi
   *     Ben Shelton -1.5 games               0.185   kalshi
   *
   * Both parsed to `A|1.5`. `collapseDuplicateRungs` saw one rung quoted at
   * two prices 12 points apart, and did the right thing with what it was told:
   * WITHHELD it. What was left was the OTHER set rung — `Frances Tiafoe wins
   * by over 1.5 sets` at 0.185 — so the game-margin rail drew its projection
   * marker at **`TIA by 1.5+`**, a SET margin printed on a GAMES axis, naming
   * the player the same card's hero gives a **27%** chance of winning.
   *
   * That is the ux/1034 B5 defect from a third direction: not a number we
   * invented and not a score in the wrong unit, but a market rung read in the
   * wrong unit — which looks the most sourced of the three and is the hardest
   * to catch by eye, because 1.5 is a plausible number on either axis.
   */
  unit: string | null;
}

/**
 * The units a spread outcome can name, longest first so `"sets"` is not eaten
 * by a substring of something else and a singular never shadows its plural.
 * A rung whose outcome names none of them is `unit: null` — the shape of every
 * points-sport line (`"Lakers -4.5"`) — and a consumer must treat `null` as
 * "not stated", never as "not this unit", or every basketball rail goes blank.
 */
const SPREAD_UNIT_WORDS = ["games", "game", "sets", "set", "points", "point", "runs", "run", "goals", "goal"];

/** Plural, so it can be compared with `SportScoringVocab.unit` directly. */
function spreadUnitOf(outcomeName: string): string | null {
  const lower = ` ${outcomeName.toLowerCase()} `;
  for (const word of SPREAD_UNIT_WORDS) {
    if (lower.includes(` ${word} `) || lower.includes(` ${word},`)) {
      return word.endsWith("s") ? word : `${word}s`;
    }
  }
  return null;
}

/**
 * Does a rung belong on a rail measured in `railUnit`?
 *
 * The three cases, and the middle one is the one that keeps the points sports
 * working: a rung that STATES a different unit is refused; a rung that states
 * nothing is kept (that is `"Lakers -4.5"`, and refusing it would empty every
 * NBA and NFL margin map); and a rail whose sport declares no unit of its own
 * (`UNSCORED_IN_POINTS`) keeps everything a venue quoted, because that
 * vocabulary exists precisely to show only what was quoted and to invent
 * nothing.
 */
export function spreadRungMatchesRail(rung: ParsedSpread, railUnit: string): boolean {
  if (rung.unit == null) return true;
  if (!railUnit) return true;
  return rung.unit === railUnit;
}

/**
 * Every spread row a rail may draw: parsed, and filtered to the rail's unit.
 *
 * ONE function rather than the rule written at each parse site. `MarketMapSection`
 * parses spreads twice — the full-game rail and the two half rails — and the
 * defect this fixes was one rail knowing something its twin did not. A drift
 * guard over two copies would only demand the duplication back; a single seam
 * means the second rail cannot fall behind because there is nothing there to
 * fall behind with.
 */
export function parseSpreadRungs(
  rows: Array<{
    outcome_name?: string | null;
    market_name?: string | null;
    probability?: number | null;
    pregame_mark?: number | null;
    source?: string | null;
  }>,
  homeTeam: string,
  awayTeam: string,
  railUnit: string,
  opts: { keepUnpriced?: boolean; readsHalfTitles?: boolean } = {}
): ParsedSpread[] {
  const halfTitles = opts.readsHalfTitles === true;
  /* #8739: a Polymarket market's uncovered leg is read as its cover rung at
     1 − p. Where the cover leg itself is served, that leg IS the reading and
     the complement only adds the other token's midpoint noise (Dodgers −2.5:
     Dodgers 0.500, Giants 0.505 → 0.495), which `collapseDuplicateRungs` can
     then keep as the row it prints. So the complement is used only for a
     market whose cover leg is absent. */
  /* #8811: on a QUOTING ladder a rung the venue has never priced
     (`probability: null`) is not a 0% rung. Read as 0 it printed `0%` six times
     on a WNBA 1st half card, and its fake zero sorted ahead of the one priced
     rung, which the monotonicity pass then dropped. Filtered first, so an
     unpriced cover leg is also absent for the complement rule above.
     `keepUnpriced` is for a GRADED ladder (#6203): it grades each rung against
     the final score, prints no percentage, and a settled venue serves `null`
     for rungs it lost — those rows are the "not cleared" half of the card. */
  const priced = rows
    .filter((s) => opts.keepUnpriced || (typeof s.probability === "number" && Number.isFinite(s.probability)))
    .map((s) => ({ ...s, probability: s.probability ?? 0 }));
  const coverServed = new Set(
    priced
      .filter((s) => polymarketLegRole(s.market_name, s.outcome_name, halfTitles) === "cover")
      .map((s) => s.market_name)
  );
  return priced
    .filter(
      (s) => !(polymarketLegRole(s.market_name, s.outcome_name, halfTitles) === "other" && coverServed.has(s.market_name))
    )
    .map((s) => {
      const parsed = parseSpreadOutcome(
        s.outcome_name ?? "",
        s.probability,
        s.source ?? "",
        homeTeam,
        awayTeam,
        s.market_name ?? "",
        halfTitles
      );
      if (!parsed) return null;
      const rawPre =
        typeof s.pregame_mark === "number" && Number.isFinite(s.pregame_mark)
          ? s.pregame_mark
          : null;
      if (rawPre != null) {
        const isOther =
          polymarketLegRole(s.market_name, s.outcome_name, halfTitles) === "other";
        parsed.pregame_mark = isOther ? 1 - rawPre : rawPre;
      }
      return parsed;
    })
    .filter((p): p is ParsedSpread => p != null)
    .filter((p) => spreadRungMatchesRail(p, railUnit));
}

/**
 * One side's rungs can only fall: P(team wins by X) >= P(team wins by X+Y).
 *
 * Each side is walked from the smallest margin up, and a rung priced ABOVE the
 * last rung kept is withheld. This was the half rails' private pass; #8773
 * lifted it here because the full-game rail had none. Since #8739 that rail
 * also reads Polymarket, whose far end is thinly traded and runs backwards:
 * `/events/14781134` (Chargers @ Bills) printed `LAC by 21.5+ 9%` above
 * `LAC by 17.5+ 4%`, which contradicts itself. The totals ladders were
 * already forced monotone (`selectGameTotalRungs`, `selectHalfTotalRungs`).
 *
 * Run it after `collapseDuplicateRungs`, not before: equal duplicates pass
 * `<=` trivially, so this pass cannot remove them.
 */
export function monotoneSpreadRungs(rungs: ParsedSpread[]): ParsedSpread[] {
  const side = (items: ParsedSpread[]): ParsedSpread[] => {
    const sorted = [...items].sort((a, b) => a.threshold - b.threshold);
    const clean: ParsedSpread[] = [];
    let lastProb = 1.0;
    for (const s of sorted) {
      if (s.probability <= lastProb) {
        clean.push(s);
        lastProb = s.probability;
      }
    }
    return clean;
  };
  return [...side(rungs.filter((p) => p.isHome)), ...side(rungs.filter((p) => !p.isHome))];
}

/**
 * An outcome naming a BAND of margins — "wins by 7 to 14 points".
 *
 * Anchored on `by <digits>` at the left and a digit at the right so it cannot
 * reach a signed spread (`"Lakers -4.5"` has no digit before the sign) or a
 * date inside a market name. One shape, three spellings: `to` is the form
 * production serves today, the dashes are the same claim written differently.
 */
const NAMES_A_MARGIN_BAND = /\bby\s+\d+(?:\.\d+)?\s*(?:to|-|–|—)\s*\d/i;

/**
 * #9286: a team name compared across providers, accents folded.
 *
 * The event row and the venue spell one club two ways — the event stores
 * `León`, Kalshi writes `"Leon wins the 1H by more than 1.5 goals"` — and a
 * bare `toLowerCase()` makes `"león"` no substring of `"leon …"`. The side
 * check then matched neither team, the rung returned `null`, and on settled
 * `/events/15316429` (León 2–1 FC Juárez) every León half-margin rung was
 * dropped: the 1H band leaned Juárez off one Juárez rung and the 2H ladder
 * listed only "JUA by 1.5+". Both sides of every team comparison below go
 * through this, so the fold is symmetric (Polymarket's `FC Juárez` against a
 * stored `FC Juarez` is the same defect the other way round).
 */
function foldName(text: string): string {
  return text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

export function parseSpreadOutcome(
  outcomeName: string,
  probability: number,
  source: string,
  homeTeam: string,
  awayTeam: string,
  marketName = "",
  readsHalfTitles = false
): ParsedSpread | null {
  const lower = foldName(outcomeName);
  const homeWords = foldName(homeTeam).split(" ");
  const awayWords = foldName(awayTeam).split(" ");
  const isHome = homeWords.some((w) => w.length >= 3 && lower.includes(w));
  const isAway = awayWords.some((w) => w.length >= 3 && lower.includes(w));
  if (!isHome && !isAway) return null;

  /* #3788's rule, web half. A `ParsedSpread` makes ONE claim — this side by
     more than `threshold`, at this probability. `P(margin is 7 to 14)` is not
     that claim: it is bounded at BOTH ends, and the upper bound is the entire
     point of the market.

     Kalshi serves each NFL game a `…: Spread` cover ladder AND a separate
     `…: Winning Margin` band market; the backend files both under `spreads`
     and `isFullGameSpread` excludes halves and nothing else, so they arrive on
     one rail. Below, `threshold` is the LAST number in the name, so the band's
     UPPER edge became the line — and on a settled game the band row served is
     the WINNING one at probability 1.0. Measured 2026-09-14 over the eight
     completed NFL events: four rails printed a rung at 100% for a margin that
     did not happen — `/events/14637256` "New York Giants by 14+" on a game won
     by 8, and `/events/14780150` "Philadelphia Eagles by 6+" on a game won by
     2, where it was one of only TWO rungs on the rail.

     Dropped rather than re-pointed at the band's lower edge: `7 to 14` is not
     the claim `7+` either, and this rail has no way to draw "inside".

     DELIBERATELY NOT REFUSED, exactly as #3788 ruled it for iOS: "wins by 15
     or more points" is bounded at one end only, which IS a cover claim, so it
     stays a rung. The two shapes come from the same market, so a guard on the
     market NAME would drop the honest one with the dishonest one — which is
     why this reads the outcome's shape instead. */
  if (NAMES_A_MARGIN_BAND.test(outcomeName)) return null;

  const matches = outcomeName.match(/(\d+\.?\d*)/g);
  if (!matches || matches.length === 0) {
    return parseLineFromMarketName(marketName, outcomeName, probability, source, homeTeam, awayTeam, readsHalfTitles);
  }
  const threshold = parseFloat(matches[matches.length - 1]);

  const team = isHome ? homeTeam : awayTeam;
  const margin = isHome ? threshold : -threshold;

  return { team, threshold, probability, source, isHome, margin, unit: spreadUnitOf(outcomeName) };
}

/**
 * #8739: POLYMARKET PUTS THE LINE IN THE MARKET, NOT THE OUTCOME.
 *
 * Kalshi names the rung in the outcome (`"Texas -7.5"`). Polymarket names it
 * in the market and leaves only a team in each leg:
 *
 *   market_name "Spread: Texas (-7.5)"   outcome "Texas"      p 0.405
 *   market_name "Spread: Texas (-7.5)"   outcome "Tennessee"  p 0.595
 *
 * Reading the outcome alone, every row had no number, so a college football
 * page carrying 52 priced Polymarket spread rows (`/events/14870011`, Texas @
 * Tennessee) drew no margin map at all.
 *
 * The market asks ONE question: does Texas win by more than 7.5? The Texas
 * leg is that rung. The Tennessee leg is NOT a "Tennessee by 7.5+" rung — it
 * is Tennessee +7.5, "Texas does not cover" — so it is read as the same rung
 * at `1 − p` — used only when the Texas leg is not served (live Polymarket
 * often serves one leg; see `parseSpreadRungs`).
 *
 * Fails closed: only a `-N` line is read (a `+N` market is a different
 * question and none is served today); a leg must name exactly one of the two
 * teams (Texas vs Texas Tech would match both); and a leg must be either the
 * named team or the other one.
 */
const POLYMARKET_SPREAD_MARKET = /^\s*spread:\s*(.+?)\s*\(\s*-\s*(\d+(?:\.\d+)?)\s*\)\s*$/i;

/**
 * #10830: a half rail's twin. Polymarket titles a half the same way
 * (`1H Spread: Indiana (-9.5)`, legs `Nebraska` / `Indiana`), and the anchor
 * above dropped every leg, so `/events/15322373` (live, priced only on
 * Polymarket) drew no 1st or 2nd half margin card. Only a half prefix, and only
 * where the caller is a half rail (`readsHalfTitles`): `1st 5 Innings Spread:`
 * stays refused, and the full-game rail never reads a half's title.
 */
const POLYMARKET_HALF_SPREAD_MARKET =
  /^\s*(?:(?:1h|2h|1st half|2nd half|first half|second half)\s+)?spread:\s*(.+?)\s*\(\s*-\s*(\d+(?:\.\d+)?)\s*\)\s*$/i;

/** The cover team and line a Polymarket spread title states, or null. */
function polymarketSpreadTitle(
  marketName: string | null | undefined,
  readsHalfTitles = false
): RegExpMatchArray | null {
  return (marketName ?? "").match(readsHalfTitles ? POLYMARKET_HALF_SPREAD_MARKET : POLYMARKET_SPREAD_MARKET);
}

/** Which leg of a `Spread: <Team> (-N)` market a numberless outcome is, if any. */
function polymarketLegRole(
  marketName: string | null | undefined,
  outcomeName: string | null | undefined,
  readsHalfTitles = false
): "cover" | "other" | null {
  const outcome = foldName((outcomeName ?? "").trim());
  if (!outcome || /\d/.test(outcome)) return null;
  const m = polymarketSpreadTitle(marketName, readsHalfTitles);
  if (!m) return null;
  return foldName(m[1].trim()) === outcome ? "cover" : "other";
}

function namesTeam(text: string, team: string): boolean {
  const lower = foldName(text);
  return foldName(team)
    .split(" ")
    .some((w) => w.length >= 3 && lower.includes(w));
}

function parseLineFromMarketName(
  marketName: string,
  outcomeName: string,
  probability: number,
  source: string,
  homeTeam: string,
  awayTeam: string,
  readsHalfTitles = false
): ParsedSpread | null {
  const m = polymarketSpreadTitle(marketName, readsHalfTitles);
  if (!m) return null;
  const coverTeam = foldName(m[1].trim());
  const threshold = parseFloat(m[2]);
  const outcome = foldName(outcomeName.trim());
  if (!outcome || !Number.isFinite(threshold)) return null;

  const outcomeIsHome = namesTeam(outcome, homeTeam);
  const outcomeIsAway = namesTeam(outcome, awayTeam);
  if (outcomeIsHome === outcomeIsAway) return null;

  let isHome: boolean;
  let p: number;
  if (outcome === coverTeam) {
    isHome = outcomeIsHome;
    p = probability;
  } else if (namesTeam(coverTeam, outcomeIsHome ? awayTeam : homeTeam)) {
    isHome = !outcomeIsHome;
    p = 1 - probability;
  } else {
    return null;
  }

  const team = isHome ? homeTeam : awayTeam;
  return {
    team,
    threshold,
    probability: p,
    source,
    isHome,
    margin: isHome ? threshold : -threshold,
    unit: spreadUnitOf(outcomeName),
  };
}

export function isFullGameSpread(marketName: string): boolean {
  const lower = (marketName || "").toLowerCase();
  return (
    !lower.includes("1h") &&
    !lower.includes("1st half") &&
    !lower.includes("first half") &&
    !lower.includes("2h") &&
    !lower.includes("2nd half") &&
    !lower.includes("second half") &&
    !lower.includes("first 5")
  );
}

export function isGameTotal(outcomeName: string): boolean {
  return !outcomeName.includes(":");
}

/* ── WILL A TOTALS MAP ACTUALLY RENDER? ─────────────────────────────────────
 *
 * #3240. `ScoreDifferentialChart` told a tennis reader "the games played are
 * on the games map below" whenever the page HELD the games, while the games
 * map renders only when a game-total market gave it a rail to draw. Those are
 * two different facts and on 2026-09-05 they disagreed on three live US Open
 * pages at once: `/events/15304382` (Keys–Zheng) carried `sets [[2,1]]` and no
 * `quantity` row, so the sentence pointed at a card that was not on the page.
 *
 * The cure is NOT a second copy of the gate — a second copy is how the two
 * came apart in the first place, and it is the same class `playedUnits` exists
 * for. These selectors ARE the gate: `MarketMapSection`'s `totalData` and
 * `halfTotalMaps` are built from them and bail on exactly the empty results,
 * so a caller asking `totalsMapRenders()` gets the renderer's own answer
 * rather than a reconstruction of it that can drift.
 */

/** A full-game totals row as `GameMarketsResponse.totals` serves it. */
export interface GameTotalRow {
  threshold: number;
  over_probability: number;
  pregame_mark?: number | null;
  market_type: string;
  outcome_name: string;
  bookmaker_count?: number;
  /** #2555: the venue's title, the only place a Polymarket row states its unit. */
  market_name?: string | null;
}

/**
 * #2555: WHAT A TOTALS ROW COUNTS, READ FROM THE VENUE'S OWN TITLE.
 *
 * Polymarket serves a tennis match's `Total Sets O/U 2.5` and its
 * `Set 1 Games O/U 9.5` as `game_total` rows with `outcome_name` "Over"/"Under"
 * and `period: null`, so nothing but the title says either is not the match's
 * game count. On `/events/15322596` (2026-10-01) the Games map drew all four
 * — a sets line and three first-set lines — as one ladder headed "PRE-GAME 3".
 *
 * The unit is the word in front of `O/U` or after `Total`, never a unit word
 * found anywhere in the title: a postseason `Game 3: Total Runs O/U 7.5`
 * carries "game" and counts runs.
 */
const TOTAL_UNIT_BEFORE_OU_RE = /\b(games?|sets?|points?|runs?|goals?)\s+o\/u\b/i;
const TOTAL_UNIT_AFTER_TOTAL_RE = /\btotal\s+(games?|sets?|points?|runs?|goals?)\b/i;
const SCOPES_ONE_SET_RE =
  /\bset\s*\d+\b|\b(?:1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth)\s+set\b/i;

export function gameTotalUnitOf(marketName: string | null | undefined): string | null {
  const name = marketName || "";
  const m = TOTAL_UNIT_BEFORE_OU_RE.exec(name) ?? TOTAL_UNIT_AFTER_TOTAL_RE.exec(name);
  if (!m) return null;
  const word = m[1].toLowerCase();
  return word.endsWith("s") ? word : `${word}s`;
}

/**
 * Does a full-game totals row belong on this sport's match rail?
 *
 * A row scoped to one set is never the match's total. A row that states a
 * unit other than the rail's is refused only where the sport is quoted in TWO
 * units — its scoreboard counts one (`scoreboardUnit`, tennis's sets) and its
 * rail another — because that is where a venue's two kinds of line land in one
 * pool. A single-unit sport keeps every row, exactly as before; a row that
 * states no unit is always kept.
 */
export function gameTotalFitsMatchRail(
  marketName: string | null | undefined,
  rail?: Pick<SportScoringVocab, "unit" | "scoreboardUnit">
): boolean {
  if (SCOPES_ONE_SET_RE.test(marketName || "")) return false;
  if (!rail?.scoreboardUnit || !rail.unit) return true;
  const unit = gameTotalUnitOf(marketName);
  return unit == null || unit === rail.unit;
}

/** A period totals row as `GameMarketsResponse.period_markets` serves it. */
export interface PeriodTotalRow {
  market_name: string;
  outcome_name: string;
  threshold: number | null;
  probability: number | null;
  market_type: string;
  over_probability?: number;
  period?: string | null;
  /** #5527: the row's own grade, read only through `outcomeRowVerdict`. */
  is_winner?: boolean | null;
  resolution_source?: string | null;
}

/**
 * #10850: a period row whose window has closed and that the venue has not
 * graded yet, as `GameMarketsResponse.closed_period_markets` serves it. It
 * never carries a price; `period_score` is that period's evidenced score.
 */
export interface ClosedPeriodRow extends PeriodTotalRow {
  source?: string | null;
  window_closed?: boolean | null;
  period_score?: { home: number; away: number } | null;
}

/** The closed half rows the server serves (#10850), all sharing one score. */
const CLOSED_HALF_TYPES = new Set(["half_spread", "half_total", "half_winner"]);

/**
 * The closed rows one half card may draw, and the score it grades them by.
 *
 * #10850. At halftime the server stops quoting a finished half (#1588), so the
 * 1st half cards vanished just as the half had a result. Their rows now come
 * back under their own key, unpriced, beside the score the server evidenced.
 * The card grades every rung against that score. It never reads a price here
 * and never infers a half score from the scoreboard: a row without the
 * contract's fields, or a half whose rows disagree on the score, draws nothing.
 * A half still quoting in `period_markets` keeps that card; a row is never in
 * both lists, and if it were, the quoting list wins.
 *
 * A row the venue has already resolved (`is_winner` set) is not quoting. A
 * Polymarket 1H Over resolves the moment the total passes it, so it stays in
 * `period_markets` graded while the rest of the half comes back closed. Bills @
 * Rams at halftime (`/events/14780558`, 13–7, 01:37Z 10/13) had exactly two:
 * `1H O/U 16.5` and `19.5`, both `is_winner: true`. Counted as quoting, they
 * refused the closed card; and the live card has no line to draw from two
 * resolved rungs, so the 1st half points card vanished anyway.
 *
 * Those resolved rows join the card, graded from the same score like every
 * closed row; their price and venue grade are never read. The venue grades a
 * half in pieces after the break, and each graded row leaves the closed key for
 * `period_markets`. Same game, 4th quarter (03:04Z): all 24 1H total rows and
 * 51 of 61 spread rows were back in `period_markets`, graded. Only 10 closed
 * spread rows remained. The points card was gone again, and the margin card was
 * down from 15 lines to 5. A resolved row needs the closed rows' score to draw,
 * so a half with no closed row left still draws nothing.
 *
 * The score is one per half, so it is checked across EVERY closed row of the
 * half before the card's own type is picked out: a margin card and a points
 * card graded from two different "finals" of the same half is the defect.
 * A total rung's line is the row's own number — never a parsed title, never a
 * default — so a closed total row without a finite threshold refuses its card
 * rather than becoming an invented "Over 0".
 */
export function closedHalfRows(
  closedRows: ClosedPeriodRow[] | null | undefined,
  quotingRows:
    | Array<Partial<PeriodTotalRow> & { market_type: string; outcome_name: string; market_name: string }>
    | null
    | undefined,
  marketType: "half_spread" | "half_total",
  half: string
): { rows: ClosedPeriodRow[]; score: { home: number; away: number } } | null {
  const sameCard = (quotingRows || []).filter((r) => r.market_type === marketType && derivePeriod(r) === half);
  if (sameCard.some((r) => r.is_winner == null)) return null;
  const halfRows = (closedRows || []).filter((r) => CLOSED_HALF_TYPES.has(r.market_type) && r.period === half);
  let score: { home: number; away: number } | null = null;
  for (const r of halfRows) {
    const s = r.period_score;
    if (!s || !Number.isInteger(s.home) || !Number.isInteger(s.away) || s.home < 0 || s.away < 0) return null;
    if (score && (score.home !== s.home || score.away !== s.away)) return null;
    score = { home: s.home, away: s.away };
  }
  if (!score) return null;
  const served = halfRows.filter((r) => r.market_type === marketType);
  for (const r of served) {
    if (r.window_closed !== true || r.probability != null || r.over_probability != null) return null;
  }
  const graded: ClosedPeriodRow[] = sameCard.map((r) => ({
    ...r,
    threshold: r.threshold ?? null,
    probability: null,
    over_probability: undefined,
    is_winner: undefined,
    resolution_source: undefined,
    window_closed: true,
    period_score: score,
  }));
  const rows = [...served, ...graded];
  if (rows.length === 0) return null;
  for (const r of rows) {
    if (marketType === "half_total" && !(typeof r.threshold === "number" && Number.isFinite(r.threshold))) return null;
  }
  return { rows, score };
}


/**
 * The period a half market belongs to: the backend's own field where it has
 * one, text otherwise. Lifted out of `MarketMapSection` for #3240 so the
 * half-total selector below and the card that draws it read one definition.
 */
export function derivePeriod(item: {
  period?: string | null;
  outcome_name: string;
  market_name: string;
}): string {
  if (item.period) return item.period;
  const text = `${item.outcome_name} ${item.market_name || ""}`.toLowerCase();
  if (text.includes("1h") || text.includes("1st") || text.includes("first")) return "1H";
  // #8483: "F5 Innings Total" is the backend's own `half_total` pattern and
  // carries none of the words above, so it fell to the "2H" default — a
  // first-five-innings line drawn as the second period.
  if (/\bf5\b/.test(text)) return "1H";
  if (text.includes("2h") || text.includes("2nd") || text.includes("second")) return "2H";
  return "2H"; // default
}

/**
 * The rungs a full-game totals map is drawn from — deduped by threshold
 * (highest bookmaker count wins), resolved thresholds dropped, then forced
 * monotonic. Empty means the card does not render.
 */
/**
 * The lifecycle the market-map cards GRADE on, in one place.
 *
 * #6218. `MarketMapSection` graded on `eventStatus === "completed" || "closed"`
 * while the selector below had no idea what the status was, and the moment the
 * selector needed the same answer that expression had to exist twice. It is
 * deliberately NOT `isSettledStatus`, which also accepts "settled", "final" and
 * "resolved": a card whose selector kept its 0% rungs on a status the component
 * does not grade would print a bare "0%" with no verdict beside it. One
 * predicate, so the two halves of one card cannot disagree about which it is.
 */
export function marketMapIsGraded(eventStatus?: string | null): boolean {
  return eventStatus === "completed" || eventStatus === "closed";
}

export function selectGameTotalRungs<T extends GameTotalRow>(
  totals: T[] | null | undefined,
  eventStatus?: string | null,
  /** #2555: the sport's vocab; see `gameTotalFitsMatchRail`. */
  rail?: Pick<SportScoringVocab, "unit" | "scoreboardUnit">
): T[] {
  const rawTotals = (totals || [])
    .filter(
      (t) =>
        t.market_type === "game_total" &&
        isGameTotal(t.outcome_name) &&
        gameTotalFitsMatchRail(t.market_name, rail)
    )
    .sort((a, b) => a.threshold - b.threshold);

  if (rawTotals.length === 0) return [];

  const byThresh = new Map<number, T>();
  for (const t of rawTotals) {
    const existing = byThresh.get(t.threshold);
    if (!existing || (t.bookmaker_count ?? 0) > (existing.bookmaker_count ?? 0)) {
      byThresh.set(t.threshold, t);
    }
  }
  // Filter out resolved/stale thresholds (0% over probability) — but ONLY while
  // the card is still quoting.
  //
  // #6218, the render half of #6196. On a SETTLED card the 0% rungs are not
  // stale, they are the authoritative losing half of the answer: /events/14637256
  // finished 28-20 and the payload serves nine rungs at 1.0 (27.5 through 47.5)
  // and eleven at 0.0 (48.5 through 69.5). Dropping the zeros left a card headed
  // "EACH LINE VS THE FINAL" that listed only the lines that CLEARED — a ladder
  // that is a highlight reel, and an axis that stopped at 47.5 so the FINAL 48
  // marker pinned to the right edge of its own band.
  //
  // lane1b's backend half (#6196) is what makes this safe: the payload now
  // suppresses live, ungraded, tier-1 and void zeroes and lets only authoritative
  // ones through. The filter is kept for every non-graded card anyway, because a
  // dead quote rendering as "Over 60.5 — 0%" on a live game is the defect this
  // line was written for and defence in depth costs nothing here.
  const graded = marketMapIsGraded(eventStatus);
  const deduped = [...byThresh.values()]
    .filter((t) => graded || t.over_probability > 0)
    .sort((a, b) => a.threshold - b.threshold);

  // Over probability must decrease as threshold increases. Use a loop so each
  // item is compared against the *corrected* previous value, not the original.
  const gameTotals: T[] = [];
  for (const t of deduped) {
    if (gameTotals.length === 0) {
      gameTotals.push(t);
    } else {
      const prevProb = gameTotals[gameTotals.length - 1].over_probability;
      if (t.over_probability > prevProb) {
        gameTotals.push({ ...t, over_probability: prevProb } as T);
      } else {
        gameTotals.push(t);
      }
    }
  }
  return gameTotals;
}

/**
 * `"Norway vs. Denmark: Denmark 1st Half O/U 1.5"` — a ONE-TEAM half total.
 *
 * #5527. The backend files these as `half_total` (its team test is the word
 * "team", which Polymarket's names do not carry), so they arrived in the same
 * pool as the game's own `"Norway vs. Denmark: 1st Half O/U 1.5"` and competed
 * for its rung. On `/events/15194200` (Norway 3-2 Denmark, 2026-09-24) the 1H
 * 1.5 threshold held the game row at 0.999 and Denmark's at 0.0045; the
 * collapse below correctly refused to pick between prices that far apart, and
 * withheld the rung — so the card showed two of the four lines it was served.
 * Where a team row is ALONE at a threshold nothing refuses it, and Denmark's
 * half is drawn as the match's.
 *
 * Narrow on purpose: it fires only when the scope in front of the half names
 * one of the two sides the market's own title names. A name without that
 * `A vs B:` shape is never touched.
 */
const TEAM_SCOPED_HALF_RE =
  /^(.+?)\s+(?:vs\.?|v\.?|at|@)\s+(.+?):\s*(.+?)\s+(?:1st|2nd|first|second)\s+half\b/i;

export function isTeamScopedHalfTotal(marketName: string | null | undefined): boolean {
  const m = TEAM_SCOPED_HALF_RE.exec((marketName || "").trim());
  if (!m) return false;
  const scope = m[3].trim().toLowerCase();
  return scope === m[1].trim().toLowerCase() || scope === m[2].trim().toLowerCase();
}

/** Whether a settled half rung was cleared, decided by the rows' own grades. */
export type HalfRungGrade = "cleared" | "missed";

/**
 * One threshold's verdict, from the grades its own rows carry. #5527.
 *
 * The half card graded ONLY against a half score derived from ESPN's play
 * history (#6169), and a match with no history — `/events/15194200`,
 * `espn_history` empty — printed `LAST QUOTE FOR GOING OVER` over rows the
 * venue had already called: 1H O/U 0.5, 1.5, 2.5 Over `is_winner: true`, 3.5
 * Over `false`, every one `resolution_source: "clean_resolution"`. The same
 * page's Additional Markets section printed `Halftime Result: Norway — Won`
 * off rows of exactly that shape.
 *
 * So this asks `outcomeRowVerdict` — the rule that section uses, not a second
 * copy of it (#6138) — with the card's settled state as `isResolved`, the same
 * argument `SpecialEventMarkets` passes. That keeps every refusal the rule
 * owns: the retraction, a SERVED null source (#4788's never-graded cohort) and
 * a null `is_winner` all abstain.
 *
 * A row that is neither `Over…` nor `Under…` abstains rather than being
 * guessed at; both kinds vote on the over axis the route already put them on. Rows that abstain
 * do not vote, and rows that vote must agree — a threshold whose graded rows
 * disagree is a contradiction upstream and gets no verdict (#6138's rule for a
 * merged grade).
 *
 * PURE: no I/O, no React.
 */
export function halfRungRowGrade(
  rows: PeriodTotalRow[],
  settled: boolean
): HalfRungGrade | undefined {
  const votes = new Set<HalfRungGrade>();
  for (const row of rows) {
    const verdict = outcomeRowVerdict(row, settled);
    if (verdict == null) continue;
    const side = /^\s*(over|under)\b/i.exec(row.outcome_name || "")?.[1]?.toLowerCase();
    if (side == null) continue;
    // The route serves a totals row's grade on the OVER axis whichever leg the
    // row came from (#6239, `_settled_over_verdict`), exactly as it does its
    // `over_probability`, so an `Under` row's `won` already says the over won.
    // Flipping it again inverted every Polymarket Under leg: on settled
    // `/events/15316429` (1H 0-0) "1st Half O/U 3.5 · Under" read "cleared",
    // no split of the final survived, and both half margin cards lost FINAL.
    votes.add(verdict === "won" ? "cleared" : "missed");
  }
  return votes.size === 1 ? [...votes][0] : undefined;
}

/**
 * The half's total as its graded rungs pin it, or `null` when they do not.
 * #5527.
 *
 * `Over 2.5` cleared and `Over 3.5` missed leave exactly one total: 3. That is
 * one of the two deductions made — two ADJACENT rungs one unit apart, the lower
 * cleared and the upper missed. The other is the floor: `Over 0.5` missed is a
 * scoreless half (Rennes 1-0 Marseille's 1H, this issue's first specimen).
 * Anything short of that (a ladder that cleared every rung, a gap of two) pins
 * nothing and draws no marker, and a ladder whose grades are not monotone is
 * not asked at all (`selectHalfTotalRungs` withholds its grades).
 *
 * PURE: no I/O, no React.
 */
export function halfTotalPinnedByGrades(
  rungs: Array<{ threshold: number; rowGrade?: HalfRungGrade }>
): number | null {
  if (rungs.length === 0 || rungs.some((r) => r.rowGrade == null)) return null;
  if (rungs[0].threshold === 0.5 && rungs[0].rowGrade === "missed") return 0;
  for (let i = 0; i + 1 < rungs.length; i++) {
    const lo = rungs[i];
    const hi = rungs[i + 1];
    if (lo.rowGrade === "cleared" && hi.rowGrade === "missed") {
      if (hi.threshold - lo.threshold !== 1) return null;
      const total = lo.threshold + 0.5;
      return Number.isInteger(total) ? total : null;
    }
  }
  return null;
}

/**
 * Each half's total on a finished game, as the half ladders' OWN grades pin it
 * — the fallback for a match whose play history carries no halftime row.
 * #5527.
 *
 * The card keeps #6169's rule: it grades a ladder only against a NUMBER it
 * draws, never rung-by-rung off `is_winner`. That rule is load-bearing —
 * `/events/14637256` served eight Kalshi 2H rows ALL `is_winner: true,
 * api_settlement`, including `Over 38.5` on a 27-point half — so a row grade is
 * used here only to find the number, and every number is checked against the
 * game's own final before the card may draw it:
 *
 *   - a half the grades pin (`halfTotalPinnedByGrades`) counts;
 *   - both halves pinned must sum to the final, or neither counts;
 *   - one half pinned gives the other as `final − pinned`, which counts only if
 *     that half's own graded rungs agree with it (a half with no graded rung
 *     has nothing to disagree with). A pin above the final counts for neither.
 *
 * On Norway 3-2 Denmark the 1H rows pin 3 (`2.5` in, `3.5` out) and the 2H
 * rows (`0.5`, `1.5` both in) agree with 5 − 3 = 2.
 *
 * PURE: no I/O, no React.
 */
export function settledHalfTotalsFromGrades(
  periodMarkets: PeriodTotalRow[] | null | undefined,
  eventStatus: string | null | undefined,
  gameFinalTotal: number | null
): Record<(typeof TOTAL_MAP_HALVES)[number], number | null> {
  const none = { "1H": null, "2H": null };
  if (!marketMapIsGraded(eventStatus) || gameFinalTotal == null) return none;

  const rungs = {
    "1H": selectHalfTotalRungs(periodMarkets, "1H", eventStatus),
    "2H": selectHalfTotalRungs(periodMarkets, "2H", eventStatus),
  };
  const pinned = {
    "1H": halfTotalPinnedByGrades(rungs["1H"]),
    "2H": halfTotalPinnedByGrades(rungs["2H"]),
  };
  const agrees = (half: "1H" | "2H", total: number) =>
    rungs[half].every(
      (r) => r.rowGrade == null || (r.rowGrade === "cleared") === total > r.threshold
    );

  if (pinned["1H"] != null && pinned["2H"] != null) {
    return pinned["1H"] + pinned["2H"] === gameFinalTotal ? pinned : none;
  }
  for (const [known, other] of [["1H", "2H"], ["2H", "1H"]] as const) {
    const total = pinned[known];
    if (total == null) continue;
    if (total > gameFinalTotal) return none;
    const rest = gameFinalTotal - total;
    return { [known]: total, [other]: agrees(other, rest) ? rest : null } as Record<
      "1H" | "2H",
      number | null
    >;
  }
  return none;
}

/** A graded half row as a claim a candidate half score either meets or does not. */
type HalfScoreVote = {
  half: "1H" | "2H";
  won: boolean;
  holds: (home: number, away: number) => boolean;
};

/**
 * Each half's SCORE on a finished game, from the grades on its half rows, or
 * `null` unless those grades leave exactly one possibility. #9108.
 *
 * `/events/15315795`, Cruz Azul 3-3 Toluca: `espn_history` empty, so the half
 * MARGIN cards had no halftime row to grade against and drew a bare forecast
 * band, while the half GOALS cards below them printed `FINAL 2` / `FINAL 4`
 * off #5527's grades. The venue had graded the margin rows too: `Cruz Azul
 * wins the 1H by more than 1.5 goals` and `Toluca wins the 2H by more than
 * 1.5 goals` both `is_winner: true, api_settlement`.
 *
 * This keeps #6169's rule the way `settledHalfTotalsFromGrades` does: a grade
 * is used only to find a NUMBER, never to grade a rung on its own. Every way
 * the final can split into two halves (`1H + 2H = final`, per side) is a
 * candidate, and a candidate survives only if it agrees with every graded half
 * row — totals (`halfRungRowGrade`), margins (`parseSpreadRungs`) and half
 * winners. One survivor is the answer. None means the grades contradict each
 * other or the final (`/events/14637256`'s eight all-`true` Kalshi 2H rows),
 * and two or more means they do not decide it; both draw nothing.
 *
 * On Cruz Azul 3-3 Toluca the 1H total is 2 (`1.5` in, `2.5` out) and Cruz
 * Azul won the 1H by 2 or more, which leaves 2-0 — and the 2H's 1-3 agrees
 * with every 2H row.
 *
 * Fails closed on every row it cannot read one way only: an integer line (a
 * push, where `>` and `>=` disagree), a row naming both sides or neither, and
 * a Polymarket leg that names the side opposite its own line.
 *
 * PURE: no I/O, no React.
 */
export function settledHalfScoresFromGrades(
  periodMarkets: PeriodTotalRow[] | null | undefined,
  eventStatus: string | null | undefined,
  finalHome: number | null,
  finalAway: number | null,
  homeTeam: string,
  awayTeam: string,
  railUnit: string
): { h1Home: number; h1Away: number; h2Home: number; h2Away: number } | null {
  if (!marketMapIsGraded(eventStatus) || finalHome == null || finalAway == null) return null;
  if (finalHome < 0 || finalAway < 0) return null;

  const onALine = (threshold: number) => Number.isFinite(threshold) && !Number.isInteger(threshold);
  const namesOnly = (text: string, side: "home" | "away") =>
    namesTeam(text, side === "home" ? homeTeam : awayTeam) &&
    !namesTeam(text, side === "home" ? awayTeam : homeTeam);

  const votes: HalfScoreVote[] = [];
  for (const half of TOTAL_MAP_HALVES) {
    const rows = (periodMarkets || []).filter((p) => derivePeriod(p) === half);

    // Totals: one verdict per line, from the same row rule the goals card uses.
    const totals = rows.filter(
      (p) => p.market_type === "half_total" && isGameTotal(p.outcome_name) && !isTeamScopedHalfTotal(p.market_name)
    );
    for (const threshold of new Set(totals.map((p) => p.threshold ?? NaN))) {
      if (!onALine(threshold)) continue;
      const grade = halfRungRowGrade(
        totals.filter((p) => p.threshold === threshold),
        true
      );
      if (grade == null) continue;
      votes.push({ half, won: grade === "cleared", holds: (h, a) => h + a > threshold });
    }

    for (const row of rows) {
      const verdict = outcomeRowVerdict(row, true);
      if (verdict == null) continue;
      const won = verdict === "won";
      const outcome = row.outcome_name || "";

      if (row.market_type === "half_spread") {
        const [rung] = parseSpreadRungs([row], homeTeam, awayTeam, railUnit, { keepUnpriced: true });
        if (!rung || !onALine(rung.threshold)) continue;
        if (!namesOnly(outcome, rung.isHome ? "home" : "away")) continue;
        const { isHome, threshold } = rung;
        votes.push({ half, won, holds: (h, a) => (isHome ? h - a : a - h) > threshold });
      } else if (row.market_type === "half_winner") {
        if (/^\s*(tie|draw)\b/i.test(outcome)) {
          votes.push({ half, won, holds: (h, a) => h === a });
        } else if (namesOnly(outcome, "home")) {
          votes.push({ half, won, holds: (h, a) => h > a });
        } else if (namesOnly(outcome, "away")) {
          votes.push({ half, won, holds: (h, a) => a > h });
        }
      }
    }
  }
  if (votes.length === 0) return null;

  let found: { h1Home: number; h1Away: number; h2Home: number; h2Away: number } | null = null;
  for (let h1Home = 0; h1Home <= finalHome; h1Home++) {
    for (let h1Away = 0; h1Away <= finalAway; h1Away++) {
      const h2Home = finalHome - h1Home;
      const h2Away = finalAway - h1Away;
      const agrees = votes.every((v) =>
        v.half === "1H" ? v.holds(h1Home, h1Away) === v.won : v.holds(h2Home, h2Away) === v.won
      );
      if (!agrees) continue;
      if (found) return null;
      found = { h1Home, h1Away, h2Home, h2Away };
    }
  }
  return found;
}

/**
 * The rungs one half's totals map is drawn from. A rail needs two rungs to be
 * a rail, so fewer than two — before or after the monotonicity pass — means
 * that half's card does not render.
 *
 * #5527: on a graded card (`marketMapIsGraded(eventStatus)`) each rung also
 * carries `rowGrade`, its own rows' verdict (`halfRungRowGrade`). Grades that
 * contradict each other across the ladder — a cleared rung ABOVE a missed one —
 * are withheld from every rung, so the card quotes rather than printing an
 * impossible result. Without `eventStatus` no rung carries a grade.
 */
export function selectHalfTotalRungs(
  periodMarkets: PeriodTotalRow[] | null | undefined,
  halfKey: string,
  eventStatus?: string | null,
  opts: { keepUnpriced?: boolean } = {}
): Array<{ threshold: number; overProbability: number; rowGrade?: HalfRungGrade }> {
  const halfItemsRaw = (periodMarkets || []).filter(
    (p) =>
      p.market_type === "half_total" &&
      isGameTotal(p.outcome_name) &&
      !isTeamScopedHalfTotal(p.market_name) &&
      derivePeriod(p) === halfKey &&
      // #8811: on a quoting card an unpriced rung is absent, not a 0% rung
      // (see parseSpreadRungs); a graded card keeps it for its row grade, and
      // #10850's closed half keeps it to grade against the half's score.
      (opts.keepUnpriced || marketMapIsGraded(eventStatus) || Number.isFinite(p.over_probability ?? p.probability))
  );

  // One rung per threshold, before the monotonicity pass and before the
  // density/O-U reduce that duplicated points would skew.
  const halfItems = collapseDuplicateRungs(
    halfItemsRaw,
    (t) => String(t.threshold ?? 0),
    (t) => t.over_probability ?? t.probability ?? 0
  ).rows;
  if (halfItems.length < 2) return [];

  const sorted = [...halfItems].sort((a, b) => (a.threshold ?? 0) - (b.threshold ?? 0));

  const cleaned: Array<{ threshold: number; overProbability: number; rowGrade?: HalfRungGrade }> = [];
  let lastProb = 1.0;
  for (const t of sorted) {
    const prob = t.over_probability ?? t.probability ?? 0;
    if (prob <= lastProb) {
      cleaned.push({ threshold: t.threshold ?? 0, overProbability: prob });
      lastProb = prob;
    }
  }
  if (cleaned.length < 2) return [];

  if (marketMapIsGraded(eventStatus)) {
    const graded = cleaned.map((rung) => ({
      ...rung,
      rowGrade: halfRungRowGrade(
        halfItemsRaw.filter((p) => (p.threshold ?? 0) === rung.threshold),
        true
      ),
    }));
    const firstMissed = graded.findIndex((r) => r.rowGrade === "missed");
    const contradicted =
      firstMissed >= 0 && graded.slice(firstMissed).some((r) => r.rowGrade === "cleared");
    if (!contradicted) return graded;
  }
  return cleaned;
}

/**
 * The band a rung has to reach for the ladder holding it to be quoting a line.
 *
 * #5013. On the SF@LAR opener the 2nd half points map printed "O/U 11" beside a
 * 1st half of 25 and a projected game total of 48 — halves twelve points short
 * of their own game, the marker jammed against the left edge of a 2 → 48+ axis
 * and the whole band's weight in the leftmost bucket.
 *
 * The line under these cards is the rung whose over-probability is CLOSEST to
 * 50%, and closest is not the same as crossing. A book that has emptied does
 * not stop quoting — pricing falls through to the last trade, which prints
 * ~0.99 under the step and ~0.01 above it. Every rung of such a ladder is 49
 * points from a coin flip, so "closest to 50%" returns whichever rung the step
 * happens to sit on, and the card prints it with exactly the confidence of a
 * real line. Nothing downstream can tell the two apart: a dead ladder is
 * monotone, spans the same thresholds, and fills the same axis.
 *
 * So the test is not the chosen rung, it is whether the ladder has an INTERIOR.
 * A live ladder passes through the middle on its way down. Measured on the
 * served payloads 2026-09-11: Denver@Kansas City's 2nd half runs 0.76, 0.71,
 * 0.67, 0.54, 0.50, 0.48, 0.36, 0.30, and the SF@LAR 2nd half the venue itself
 * held at kickoff runs 0.93 → 0.12 (snapshot 00:33:31Z, crossing at 24.5). A
 * ladder with no rung between these bounds is a step function, and a step
 * function does not know where the line is.
 */
export const LADDER_INTERIOR_MIN = 0.15;
export const LADDER_INTERIOR_MAX = 0.85;

/**
 * The interior test itself, over bare probabilities.
 *
 * #5488 gave this rule a second ladder to answer for — the half MARGIN map,
 * whose rungs carry `probability` rather than `overProbability`. It is the same
 * question about the same kind of ladder, so it is the same CALL and not the
 * rule written twice: the two exported wrappers below and beside it are
 * adapters over this one body, which is the only place the bounds are read.
 *
 * PURE: no I/O, no React.
 */
export function countInteriorRungs(probabilities: number[]): number {
  return probabilities.filter(
    (p) => p >= LADDER_INTERIOR_MIN && p <= LADDER_INTERIOR_MAX
  ).length;
}

export function probabilitiesQuoteALine(probabilities: number[]): boolean {
  return countInteriorRungs(probabilities) >= 1;
}

/**
 * How many interior rungs a ladder whose game has FINISHED needs before the
 * card may call its closest-to-50% rung a Pre-game line. #5502.
 *
 * One is not enough once the whistle has gone. Settlement does not land on
 * every rung at once: Rennes 1-0 Marseille (`/events/15303008`, Ligue 1,
 * settled) served a 2nd half of `0.5→0.99`, `1.5→0.20`, `2.5→0.01` — the ends
 * are graded correctly against a one-goal half, and the 0.20 is Over 1.5
 * resolved FALSE still carrying a tradeable-looking price. That lone rung
 * satisfies the interior test above, `ouLine` elects it as closest to a coin
 * flip, and the card prints `PRE-GAME 2` for a line nobody ever quoted.
 *
 * A line that was really there passes THROUGH the middle, so it leaves more
 * than one rung inside the band: Como 4-1 Leipzig's 1st half (`0.5→0.785`,
 * `2.5→0.185`) and PSV 1-1 Shakhtar's (`0.5→0.785`, `2.5→0.195`) both do.
 * Measured over every completed event of the previous three days
 * (2026-09-12, 170 events, 76 rendering half cards): 72 have no interior rung
 * and already print no tile, 2 have exactly one and are the defect, 2 have
 * two or more and are genuine. The count splits that population exactly, and
 * it is decidable from the ladder alone — no second tuned constant, unlike the
 * monotone-with-neighbours rule that reaches the same two rows here.
 *
 * Scoped to settled cards on purpose. A LIVE ladder with one interior rung is
 * quoting, and #5143's own control — "a finished game whose ladders DID quote
 * keeps its Pre-game" — is why dropping the tile on `isDone` outright stays
 * rejected.
 */
export const SETTLED_INTERIOR_RUNGS_REQUIRED = 2;

export function probabilitiesQuoteASettledLine(probabilities: number[]): boolean {
  return countInteriorRungs(probabilities) >= SETTLED_INTERIOR_RUNGS_REQUIRED;
}

/**
 * Whether a totals ladder is quoting a line, rather than echoing a book that
 * has stopped. Fewer than two rungs is not this function's call — the
 * selectors above already refuse those — and an empty ladder answers false.
 *
 * PURE: no I/O, no React.
 */
export function ladderQuotesALine(
  rungs: Array<{ overProbability: number }>
): boolean {
  return probabilitiesQuoteALine(rungs.map((r) => r.overProbability));
}

/**
 * The same question asked of a totals ladder whose game is OVER, where one
 * interior rung is a settlement leftover rather than a line. #5502; the
 * reasoning is on `SETTLED_INTERIOR_RUNGS_REQUIRED` above.
 *
 * PURE: no I/O, no React.
 */
export function settledLadderQuotesALine(
  rungs: Array<{ overProbability: number }>
): boolean {
  return probabilitiesQuoteASettledLine(rungs.map((r) => r.overProbability));
}

/** The halves a totals map is ever built for, in the order the section draws them. */
export const TOTAL_MAP_HALVES = ["1H", "2H"] as const;

/**
 * Whether `MarketMapSection` mounts at all. The page gates the section on a
 * spread or a total existing; a payload holding neither renders nothing, so
 * no map below can be pointed at however good its period markets are.
 */
export function marketMapSectionMounts(gameMarkets: {
  spreads?: unknown[] | null;
  totals?: unknown[] | null;
}): boolean {
  return (gameMarkets.spreads?.length ?? 0) > 0 || (gameMarkets.totals?.length ?? 0) > 0;
}

/**
 * **Is there a totals map on this page to point at?** The one question #3240's
 * note has to ask, answered from the selectors the card itself is built on.
 */
export function totalsMapRenders(
  gameMarkets:
    | {
        spreads?: unknown[] | null;
        totals?: GameTotalRow[] | null;
        period_markets?: PeriodTotalRow[] | null;
      }
    | null
    | undefined,
  /**
   * #6218: the selector's answer now depends on the lifecycle, so this one must
   * ask the same question with the same argument. Without it a settled card
   * whose rungs are ALL 0% — a final below every line — would render while this
   * said it did not, which is exactly the divergence #3240 exists to prevent.
   */
  eventStatus?: string | null,
  /** #2555: the same vocab the card selects with, for the same reason. */
  rail?: Pick<SportScoringVocab, "unit" | "scoreboardUnit">
): boolean {
  if (!gameMarkets) return false;
  if (!marketMapSectionMounts(gameMarkets)) return false;
  if (selectGameTotalRungs(gameMarkets.totals, eventStatus, rail).length > 0) return true;
  return TOTAL_MAP_HALVES.some(
    (half) => selectHalfTotalRungs(gameMarkets.period_markets, half).length > 0
  );
}

export function buildDensityFromSpreads(
  spreads: ParsedSpread[],
  rangeMin: number,
  rangeMax: number,
  segments: number = 14
): number[] {
  if (spreads.length === 0) return new Array(segments).fill(5);

  const density = new Array(segments).fill(0);
  const step = (rangeMax - rangeMin) / segments;

  for (const s of spreads) {
    const segIdx = Math.floor((s.margin - rangeMin) / step);
    const clampedIdx = Math.max(0, Math.min(segments - 1, segIdx));
    density[clampedIdx] += s.probability;
  }

  const peak = Math.max(...density, 0.01);
  return density.map((d) => Math.round((d / peak) * 96));
}

export function buildDensityFromThresholds(
  thresholds: Array<{ threshold: number; overProbability: number }>,
  rangeMin: number,
  rangeMax: number,
  segments: number = 12
): number[] {
  if (thresholds.length < 2) return new Array(segments).fill(8);

  const sorted = [...thresholds].sort((a, b) => a.threshold - b.threshold);

  const rawPdf: Array<{ mid: number; density: number }> = [];
  for (let i = 0; i < sorted.length - 1; i++) {
    const dt = sorted[i + 1].threshold - sorted[i].threshold;
    if (dt <= 0) continue;
    const dp = sorted[i].overProbability - sorted[i + 1].overProbability;
    rawPdf.push({
      mid: (sorted[i].threshold + sorted[i + 1].threshold) / 2,
      density: Math.max(0, dp / dt),
    });
  }

  if (rawPdf.length === 0) return new Array(segments).fill(8);

  const step = (rangeMax - rangeMin) / segments;
  const density = new Array(segments).fill(0);

  for (let i = 0; i < segments; i++) {
    const x = rangeMin + (i + 0.5) * step;
    let d = 0;

    if (rawPdf.length === 1) {
      d = rawPdf[0].density;
    } else if (x <= rawPdf[0].mid) {
      d = rawPdf[0].density * Math.max(0, 1 - (rawPdf[0].mid - x) / (step * 3));
    } else if (x >= rawPdf[rawPdf.length - 1].mid) {
      d = rawPdf[rawPdf.length - 1].density * Math.max(0, 1 - (x - rawPdf[rawPdf.length - 1].mid) / (step * 3));
    } else {
      for (let j = 0; j < rawPdf.length - 1; j++) {
        if (x >= rawPdf[j].mid && x <= rawPdf[j + 1].mid) {
          const t = (x - rawPdf[j].mid) / (rawPdf[j + 1].mid - rawPdf[j].mid);
          d = rawPdf[j].density * (1 - t) + rawPdf[j + 1].density * t;
          break;
        }
      }
    }
    density[i] = d;
  }

  // Smooth: simple 3-point moving average to reduce choppiness
  const smoothed = density.map((_, i) => {
    const prev = i > 0 ? density[i - 1] : density[i];
    const next = i < density.length - 1 ? density[i + 1] : density[i];
    return (prev + density[i] * 2 + next) / 4;
  });

  const peak = Math.max(...smoothed, 0.001);
  return smoothed.map((d) => Math.round((d / peak) * 96));
}

/**
 * HOW A SPORT IS SCORED — DECLARED, NEVER ASSUMED (#2441).
 *
 * ═══ THE DEFECT ═══
 *
 * Alex, on `/events/15293846` (a US Open match) on 2026-08-31: the page showed
 * **`PRE-GAME BER +4.5`**, **`Total: expected vs final — PRE-GAME 40`**,
 * **`Margin: expected vs final`** and a rail reading **`WAW by 18+ / BER by
 * 18+`**. *"Tennis has no point spread and no 40-point total. This is a generic
 * event template applied to a sport it does not fit, and it is the clearest
 * single tell that the page was not built for tennis."*
 *
 * Every one of those numbers came from here. The old `sportVocab` named three
 * sports and **fell through to points for everything else** — so tennis,
 * cricket, golf, darts, chess and every sport we have not yet met inherited
 * basketball's furniture by default, and the ±18 rail inherited basketball's
 * scale.
 *
 * ═══ WHY A REGISTRY AND NOT A FOURTH `if` ═══
 *
 * A fallthrough default is a claim about every sport that has not been written
 * down yet, made by whoever wrote the default. Adding `tennis` to the chain
 * fixes the page Alex read and leaves the next sport to be discovered the same
 * way — by him.
 *
 * So the polarity is inverted: **a sport gets scoring furniture only by being
 * NAMED, with its unit and its scale.** `UNSCORED_IN_POINTS` is what an
 * unrecognised sport gets, and it declares `hasDerivedSpread: false`, which
 * SUPPRESSES the derived-spread marker rather than inventing one. Silence now
 * means "we have not said", not "assume basketball". Same shape as the
 * win-prob blend's declared prefix registry (CERT-636), and for the same
 * reason: the previous version there was also a spelling test standing in for
 * a semantic one.
 *
 * ═══ WHAT `hasDerivedSpread` ACTUALLY GATES ═══
 *
 * Not the ladder — the MARKER. A tennis match really does have a game-spread
 * market (Kalshi quotes `Berrettini -1.5 games`) and a game total (`Over 34.5
 * games`), and those are true things worth showing in their own units. What is
 * NOT true is `current_odds.home_spread`, which is a POINTS figure derived from
 * the moneyline by a model that assumes interchangeable points. On the
 * Berrettini match that model produced **-4.3**, and the page printed it as
 * `BER +4.5` over a sport with no points at all.
 *
 * So a sport that declares `hasDerivedSpread: false` keeps every market a
 * bookmaker or exchange actually quoted, and loses only the number we made up.
 */
export interface SportScoringVocab {
  marginTitle: string;
  totalTitle: string;
  /** Plural, as the axis and the tiles say it: "points", "runs", "games". */
  unit: string;
  unitSingular: string;
  /**
   * How far the margin rail reaches, in THIS sport's units. Was `18` for
   * everything that was not baseball/hockey/soccer, which is how a tennis rail
   * came to be labelled `by 18+`.
   */
  marginRange: number;
  /**
   * May the page draw a spread it DERIVED from the win probability?
   *
   * True only where the sport is scored in interchangeable points and an
   * expected margin is a real quantity. `false` is the default an unnamed sport
   * inherits, because the failure it prevents (a fabricated margin in a unit
   * the sport does not have) is worse than the one it causes (a marker missing
   * from a sport that could have had one, which is one line to add here).
   */
  hasDerivedSpread: boolean;
  /**
   * ═══ ux/1034 B5: DOES THE SCOREBOARD COUNT THE THING THE MARKET QUOTES? ═══
   *
   * Alex, on `/events/15293830` (Marozsan–Zheng, US Open) on 2026-09-02: the
   * Score Differential widget's *"Actual Score Diff"* line *"sits flat"* beside
   * a fluid win-probability chart, and *"the green projection is the books'
   * game spread"*.
   *
   * He had the diagnosis exactly right, and it is one bug in three places. Our
   * `events.home_score` / `away_score` for a tennis match are **SETS** — that
   * match ended `0 — 3`. Everything the market quotes for it is in **GAMES**:
   * `over_under` 34.8, `projected_home_score` 15.1 / `projected_away_score`
   * 19.7, `Zheng -1.5 games`. So three widgets were plotting one unit against
   * the other and printing the result as a fact:
   *
   *   - the Score Differential chart drew a ±3 set line under a ±5 game axis;
   *   - the margin map graded `FINAL ZHE by 3+` (three SETS) against
   *     `PRE-GAME ZHE by 1.5+` (one and a half GAMES);
   *   - the totals map graded `FINAL 3 games` (three SETS, summed) against
   *     `PRE-GAME 35` (thirty-five GAMES).
   *
   * `#2441` already stopped this page inventing a tennis POINT spread. This is
   * the same defect from the other side: not a number we made up, but a real
   * number read in the wrong unit — which is worse, because it looks sourced.
   *
   * ⚠️ **THE DEFAULT HERE IS `true`, UNLIKE `hasDerivedSpread`, AND THAT IS ON
   * PURPOSE.** #2441's polarity is right for furniture we might invent: an
   * unnamed sport should inherit no spread model. It is wrong for this
   * question, because "the scoreboard counts what the market quotes" is true of
   * very nearly every sport there is — rugby, cricket, AFL, handball — and
   * false only where play is scored in nested units and the market quotes the
   * inner one. Defaulting false would silently delete a true, useful line from
   * every sport nobody has got round to declaring; defaulting true leaves the
   * status quo everywhere except the case that was measured. The RARE thing is
   * named, which is the same principle applied to a different distribution.
   */
  scoreboardCountsTheUnit: boolean;
  /**
   * What the scoreboard counts INSTEAD, plural, when it does not count `unit`.
   *
   * Empty where the question does not arise. It exists so the suppressed
   * widgets can say which two units they are refusing to mix — "the scoreboard
   * reports sets" is the whole explanation, and a widget that just goes quiet
   * reads as broken.
   */
  scoreboardUnit: string;
  /**
   * Does this sport's match-winner market price a DRAW as a third outcome?
   *
   * #6238, the web twin of #5271. Every probability this site draws for a match
   * comes from one pair, and the pair is `home` and `1 − home` — `routes/feed.py`
   * derives `current_odds.away_probability` as `round(1.0 - current_home_prob, 6)`,
   * and `renderedDuelPercents` is built on the two summing to one.
   *
   * `1 − P(home)` is **"the home team does not win"**. In soccer that is *away
   * win **or** draw*, so the figure printed under the away crest silently
   * absorbs the entire draw probability.
   *
   * Photographed on production 2026-09-14 by authority/322, `/events/15301234`
   * (León v Atlético San Luis, Liga MX, 2h pre-match): the hero printed
   * **`68% – 32%`** while the page's own correct-score card put 0-0 at 22% and
   * 1-1 at 10%. The books behind it were nowhere near a two-way split —
   * draftkings −115/+285 implies 53.5%/26.0%, summing to **79.5%**. We divide by
   * that sum to strip vig, which is right for a two-way market and wrong here,
   * because the missing ~20 points are mostly the draw. León was overstated by
   * ~14pp.
   *
   * ⚠️ **THE DEFAULT IS `false`, LIKE `hasDerivedSpread` AND UNLIKE
   * `scoreboardCountsTheUnit`.** Withholding a number is only right where the
   * complement is provably wrong, and that has been measured for soccer and
   * nowhere else. An undeclared sport keeps its two-sided reading, so widening
   * this rule is one `true` and a test — by someone who has measured the sport,
   * not by whoever wrote a default.
   */
  winnerMarketPricesADraw: boolean;
  /**
   * Can a game in this sport END with the two sides level?
   *
   * #8156, on `/events/15316961` (Padres @ Dodgers, LIVE, score frozen at
   * 0 – 0, Bottom 2nd), 390px, production 2026-09-23. Two frames four minutes
   * apart, nothing happening in the game:
   *
   *     02:39Z   54% – 46% Dodgers      Projected final: 3 – 3
   *     02:43Z   55% – 45% Dodgers      Projected final: 4 – 3
   *
   * and the 02:40Z payload (`2.5 / 3.5`) would have rendered `3 – 4`, the
   * Padres. Three named outcomes in four minutes — and the middle one is not a
   * poor estimate, it is an **impossible** one. **MLB has no ties.** The hero
   * stated a final score the sport cannot produce, directly under its own
   * "someone wins" probability.
   *
   * The mechanism is one line of arithmetic: `Math.round` is applied to each
   * side of the pair independently, so ANY pair less than a run apart lands on
   * one integer. `2.9 / 3.1` prints `3 – 3`. On this one event's own history
   * that was 17 of 164 projection rows (10.4%) — the near-pick'em window, which
   * is where a large share of live baseball sits.
   *
   * ⚠️ **THIS IS NOT `winnerMarketPricesADraw`, AND AMERICAN FOOTBALL IS THE
   * PROOF.** That field asks whether the winner MARKET quotes a third outcome;
   * this asks whether the SPORT can produce one. An NFL moneyline is two-sided
   * and pushes on a tie — `winnerMarketPricesADraw: false` — yet an NFL
   * regular-season game really can finish level, so `24 – 24` is a legal result
   * and stays on the page. The two fields agree on five of six rows and
   * disagree on the one that matters, which is exactly why binding them would
   * be wrong.
   *
   * ⚠️ **THE DEFAULT IS `true`, with `scoreboardCountsTheUnit`'s and
   * `gameHasAClock`'s polarity and not `hasDerivedSpread`'s.** This field
   * DELETES a line the page would otherwise draw, so an undeclared sport must
   * keep drawing it: rugby, cricket and chess all draw, and defaulting `false`
   * would silently withhold a legal scoreline from every sport nobody has got
   * round to declaring. Only a sport measured to be unable to tie says `false`.
   *
   * What it gates is a SUPPRESSION, never a narration — notice 34: if a number
   * cannot be shown honestly the space is left empty, not explained.
   */
  canEndInATie: boolean;
  /**
   * Is this sport's game governed by a running CLOCK at all?
   *
   * #6684. ESPN ships `period` and `game_clock` from one status payload for
   * every sport, including the ones that have no clock to report — and it does
   * not send an empty field, it sends a placeholder. So the chart readout on
   * every live MLB game printed:
   *
   *     Bottom 8th 0:00      CR 3 - 9 SD
   *
   * Baseball has no clock. "0:00" beside a half-inning reads as an expired
   * timer on a game still being played — the most natural reading is "this is
   * over", directly above a live chart (`/events/15313145`, 390px, 03:25Z
   * 2026-09-17).
   *
   * Measured on production, `events.game_clock` over 14 days: `baseball_mlb`
   * carries **187 rows, ONE distinct value, and it is `0:00`** — 100%. Soccer
   * is the control and runs the other way (`soccer_usa_mls` 43 rows / 13
   * distinct, `soccer_spain_la_liga` 28 / 10, all non-zero): a real clock. The
   * ESPN snapshot series behind the chart says the same thing more loudly —
   * 292 of 292 MLB rows are the placeholder across 38 events, against 90
   * distinct values for NFL.
   *
   * ⚠️ **THE DEFAULT IS `true`, like `scoreboardCountsTheUnit` and unlike
   * `winnerMarketPricesADraw`,** and the polarity is the whole safety argument.
   * This field DELETES a field the wire really sent, so an undeclared sport
   * must keep painting its clock; defaulting `false` would silently blank a
   * genuine clock off every sport nobody has got round to declaring.
   *
   * 🔴 **`americanfootball_*` reads 100% `0:00` in the same table and is
   * declared `true` anyway** — deliberately, and this is the trap the
   * measurement nearly walked into. Football's zeros are FINISHED games, where
   * the clock really did run out; 16 NFL rows all at `0:00` is a population of
   * completed fixtures, not a placeholder. The distinguishing fact is the
   * DISTINCT count on the live series, not the share of zeros. Anyone widening
   * this must check the live snapshots, not `events.game_clock`.
   */
  gameHasAClock: boolean;
  /**
   * What the page calls the first of the two periods a `half_total` /
   * `half_spread` market is priced on (#8483).
   *
   * The backend files "1st 5 Innings O/U" under `half_total` on purpose (#3951)
   * — it IS the early-game total a baseball market quotes — and the card then
   * printed a fixed "1st half" over it. Baseball has no halves, so Reds at
   * Braves read "1st half runs map" over five-inning lines. Declared on every
   * row so a sport states its own word rather than inheriting basketball's.
   * The second period keeps "2nd half" everywhere: no baseball market quotes
   * one, and a row that says "2nd half" is using the market's own words.
   */
  firstHalfLabel: string;
  /**
   * The inning whose END closes this sport's first period, or `null` for a
   * sport whose first period ends at halftime.
   *
   * #8557: the half cards found their boundary with `halftime|^ht$|end of 2nd`
   * on ESPN's `period`. Baseball's first-five boundary is ESPN's `End 5th`, so
   * a FINAL Mariners–Angels page drew its First 5 innings card with no FINAL
   * marker and five last quotes, over a history that served `End 5th 4-3`.
   * Declared beside `firstHalfLabel` because it is the same fact: the label
   * names the period, this says where it stops.
   */
  firstHalfEndsAfterInning: number | null;
  /**
   * Is the sportsbooks' spread POINT this sport's expected margin? (#8617)
   *
   * The Score Differential chart's "Projected margin" line is the served
   * `projected_home_score - projected_away_score`, which the backend solves
   * from each sportsbook's spread point and total (`project_scores`). That
   * difference IS the spread point, so it is a margin only where the point is
   * the book's fair line and the price sits near even.
   *
   * Baseball's spread is the run line: pinned at ±1.5 whatever the matchup,
   * with the price doing the work. `/events/15318166` (Mets @ Rangers, priced
   * 55% pregame) served 5.0 – 3.5 from every sportsbook, so the green line sat
   * flat at +1.5 from the first pitch — "Rangers by 1.5" for a coin flip. The
   * stat model read the same run line as a margin (#8613, fixed in its own
   * path); this is the chart's half.
   *
   * `false` withholds the sportsbook projection lines. It does NOT touch the
   * played-score line or prediction-market implied spreads, which are read off
   * a threshold ladder and are real margins. Defaults `true` — the status quo
   * for every sport not measured. Hockey's puck line has the same shape
   * (#8231's note) but no page specimen yet, so its row is not changed here.
   */
  sportsbookSpreadIsAMargin: boolean;
}

/**
 * The declared sports. A prefix/substring match against the sport key, in
 * order, so `basketball_nba` and `basketball_ncaab` share one entry.
 *
 * Ranges are the sport's own realistic spread of outcomes, not a round number:
 * an NBA game is decided by up to ~18, a baseball game by ~5, a best-of-five
 * tennis match by ~6 games in the margin the market actually quotes.
 */
const SPORT_SCORING: { match: string[]; vocab: SportScoringVocab }[] = [
  {
    match: ["baseball", "mlb"],
    // THE ONE ROW THAT SAYS NO TO A CLOCK (#6684). An inning is not a timed
    // period; ESPN's `game_clock` for this sport is the constant `0:00`.
    // #8156's subject: extra innings run until somebody is ahead, so a level
    // scoreline is not a rare result here, it is not a result at all.
    vocab: { marginTitle: "Run margin map", totalTitle: "Runs map", unit: "runs", unitSingular: "run", marginRange: 5, hasDerivedSpread: true, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: false, canEndInATie: false, gameHasAClock: false, firstHalfLabel: "First 5 innings", firstHalfEndsAfterInning: 5, sportsbookSpreadIsAMargin: false },
  },
  {
    match: ["hockey", "nhl"],
    // A regular-season game level after overtime is decided by a shootout, so
    // the winner market has two outcomes and the complement is honest — and by
    // the same fact (#8156) the final scoreboard is never level either.
    vocab: { marginTitle: "Goal margin map", totalTitle: "Goals map", unit: "goals", unitSingular: "goal", marginRange: 5, hasDerivedSpread: true, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: false, canEndInATie: false, gameHasAClock: true, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: true },
  },
  {
    match: ["soccer", "mls", "epl", "uefa", "fifa"],
    // THE ONE ROW THAT SAYS YES (#6238, mirroring native's #5271). A league
    // draw prices around 20-30% pre-match and the site held no slot for it.
    // The same row says yes to #8156: a league draw is a result, so `1 – 1` is
    // a projection this page may print.
    vocab: { marginTitle: "Goal margin map", totalTitle: "Goals map", unit: "goals", unitSingular: "goal", marginRange: 5, hasDerivedSpread: true, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: true, canEndInATie: true, gameHasAClock: true, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: true },
  },
  {
    // #2441's subject. A tennis match is scored in games inside sets; the
    // market quotes a game spread and a game total, and NEITHER is a point.
    // `hasDerivedSpread: false` is what stops `BER +4.5` being drawn from a
    // points model over a sport with no points.
    match: ["tennis"],
    // `canEndInATie: false` is a true statement about the sport that #8156
    // cannot reach: the projection this page prints is already withheld here by
    // `hasDerivedSpread`, one gate earlier. Declared anyway so the row states a
    // fact rather than an absence.
    vocab: { marginTitle: "Game margin map", totalTitle: "Games map", unit: "games", unitSingular: "game", marginRange: 6, hasDerivedSpread: false, scoreboardCountsTheUnit: false, scoreboardUnit: "sets", winnerMarketPricesADraw: false, canEndInATie: false, gameHasAClock: false, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: true },
  },
  {
    match: ["basketball", "nba", "wnba", "ncaab"],
    // Overtime repeats until one side is ahead (#8156), so a level final is not
    // a basketball result at any level of the sport.
    vocab: { marginTitle: "Margin map", totalTitle: "Points map", unit: "points", unitSingular: "point", marginRange: 18, hasDerivedSpread: true, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: false, canEndInATie: false, gameHasAClock: true, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: true },
  },
  {
    match: ["americanfootball", "nfl", "ncaaf"],
    // 🔴 THE ROW THAT SAYS `canEndInATie: true` WITH A TWO-SIDED WINNER MARKET,
    // and the trap #8156 nearly walked into. An NFL regular-season game that is
    // level after one overtime period IS recorded as a tie — rare, and real. So
    // `24 – 24` here is a legal result and the page keeps printing it; the
    // suppression is for impossible scorelines, not unlikely ones. NCAAF shares
    // this row and cannot tie (its overtime runs until somebody wins), which is
    // a reason to SPLIT the row on measured evidence, never a reason to flip it
    // and delete a legal NFL scoreline. Same discipline as `gameHasAClock`'s
    // football note: the rare thing is named by someone who measured it.
    vocab: { marginTitle: "Margin map", totalTitle: "Points map", unit: "points", unitSingular: "point", marginRange: 18, hasDerivedSpread: true, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: false, canEndInATie: true, gameHasAClock: true, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: true },
  },
  {
    match: ["mma", "boxing"],
    // #9006: A FIGHT HAS NO POINTS SCORE. Every field is `UNSCORED_IN_POINTS`'s
    // verbatim except `sportsbookSpreadIsAMargin`. The backend solves
    // `projected_*_score` from a spread point and a total, and on a fight the
    // total is a ROUNDS line and the spread is no margin of anything:
    // `/api/events/search?q=ufc` row 15314292 (Rosas Jr v Barcelos) served
    // spread −7.5, total 3.7 → 5.8 / −1.8, and the card printed "Proj 6--2".
    // Declaring the fact here withholds it wherever the sportsbooks'
    // projection is read (card, table, Score Differential gate), in one place.
    vocab: { marginTitle: "Margin map", totalTitle: "Scoring map", unit: "", unitSingular: "", marginRange: 6, hasDerivedSpread: false, scoreboardCountsTheUnit: true, scoreboardUnit: "", winnerMarketPricesADraw: false, canEndInATie: true, gameHasAClock: true, firstHalfLabel: "1st half", firstHalfEndsAfterInning: null, sportsbookSpreadIsAMargin: false },
  },
];

/**
 * What a sport we have not declared gets.
 *
 * Deliberately NOT basketball's entry under another name. The titles avoid
 * naming a unit at all, the rail is narrow, and no derived spread is drawn —
 * so an undeclared sport renders only what a market actually quoted, in the
 * market's own words, and nothing this file invented.
 */
export const UNSCORED_IN_POINTS: SportScoringVocab = {
  marginTitle: "Margin map",
  totalTitle: "Scoring map",
  unit: "",
  unitSingular: "",
  marginRange: 6,
  hasDerivedSpread: false,
  // `true`, and see the field's own note for why this default runs the other
  // way from `hasDerivedSpread`'s: an unnamed sport almost certainly does
  // score in the unit its market quotes, and defaulting false would delete a
  // true line from every sport nobody has declared yet.
  scoreboardCountsTheUnit: true,
  scoreboardUnit: "",
  // An undeclared sport keeps its two-sided reading. See the field's own note:
  // this default is what makes withholding the away number opt-in.
  winnerMarketPricesADraw: false,
  // `true`, with `scoreboardCountsTheUnit`'s polarity and not
  // `winnerMarketPricesADraw`'s, even though the two look like one question
  // (they are not — see the field's own note, and the football row). This field
  // DELETES a scoreline, and rugby, cricket and chess all draw, so an
  // undeclared sport keeps printing a level projection until somebody measures
  // it. In practice nothing undeclared reaches the gate anyway:
  // `hasDerivedSpread: false` above withholds the projection one step earlier.
  canEndInATie: true,
  // `true`, with `scoreboardCountsTheUnit`'s polarity and not
  // `winnerMarketPricesADraw`'s: this field DELETES a field the wire really
  // sent, so an undeclared sport keeps painting its clock. Defaulting false
  // would blank a genuine clock off every sport nobody has declared yet.
  gameHasAClock: true,
  firstHalfLabel: "1st half",
  firstHalfEndsAfterInning: null,
  // `true`: the status quo for a sport nobody has measured. In practice the
  // chart's gate is the only reader, and it withholds only what was measured.
  sportsbookSpreadIsAMargin: true,
};

export function sportVocab(sportKey: string | undefined): SportScoringVocab {
  const key = (sportKey || "").toLowerCase();
  if (!key) return UNSCORED_IN_POINTS;
  for (const entry of SPORT_SCORING) {
    if (entry.match.some((m) => key.includes(m))) return entry.vocab;
  }
  return UNSCORED_IN_POINTS;
}

/**
 * `"33 games"`, or just `"33"` for a sport whose unit we have not declared.
 *
 * `UNSCORED_IN_POINTS.unit` is deliberately the empty string — an undeclared
 * sport should print the number a market quoted and NOT a unit this file
 * guessed. Every template that interpolates the unit therefore has to survive
 * it being absent, and doing that inline produces `"33 "` and
 * `"Final  distribution"`. One helper, so a new call site cannot reintroduce
 * the double space.
 */
export function withUnit(value: string | number, vocab: SportScoringVocab): string {
  if (!vocab.unit) return String(value);
  // #2555 item 3: `1 games`. The vocab has carried `unitSingular` since #2441 —
  // this helper simply never read it, so every card that reached exactly one
  // printed the plural. `Number()` rather than `=== 1` because callers pass
  // both numbers and pre-formatted strings; a non-numeric string yields NaN and
  // falls through to the plural, which is the right default for a label this
  // file did not compute.
  const unit = Number(value) === 1 && vocab.unitSingular ? vocab.unitSingular : vocab.unit;
  return `${value} ${unit}`;
}

/** `"Final games distribution"` / `"Final distribution"`. Same reason. */
/** The name of one half-market period on this sport's card (#8483). */
export function halfLabel(half: "1H" | "2H", vocab: SportScoringVocab): string {
  return half === "1H" ? vocab.firstHalfLabel : "2nd half";
}

export function unitPhrase(prefix: string, vocab: SportScoringVocab, suffix: string): string {
  return [prefix, vocab.unit, suffix].filter(Boolean).join(" ");
}

/**
 * How a widget admits it does not hold the played count — IN THE TENSE THE
 * MATCH IS ACTUALLY IN.
 *
 * #3136, Alex, on `/events/15301243` (Wu 0–3 Alcaraz, FINAL the day before):
 *
 *   > "we do not hold the games played **yet**" — the *yet* is a promise about
 *   > a match still in progress. This one is complete.
 *
 * He is right, and the promise is one nothing will keep. Re-measured on that
 * event 2026-09-05: `/api/events/15301243/history` returns `espn_history` with
 * **0** entries and `score_history` with **4**, every one of them a SET count
 * (`0-0, 0-1, 0-2, 0-3`); `/api/events/15301243` carries `home_score` /
 * `away_score` and nothing per-set. No payload this page fetches has ever held
 * a game count for this match, and none will now that it is over. "Yet" on a
 * FINAL page is therefore not optimism, it is a false claim about our roadmap.
 *
 * ── WHY THIS IS A SHARED HELPER AND NOT TWO STRING LITERALS ──────────────────
 *
 * TWO widgets on that one page owe the reader this sentence — the Games map and
 * the Score Differential note directly above it — and they owe it about the same
 * missing number for the same reason. The tense is the part that goes stale, so
 * it is the part that must not be written twice: the day one of them learns that
 * a finished match is finished and the other does not, the page tells a reader
 * both that the count is coming and that it never came. `sportVocab` is already
 * shared between these two for exactly this reason ("two answers to it is how
 * one of them comes to disagree with the other"); this is that rule applied to
 * the clause rather than to the unit.
 *
 * Each surface keeps its own sentence AROUND the clause, because a card subtitle
 * and a chart footnote are not the same sentence — only the claim is.
 */
export function playedCountAbsence(unit: string, isDone: boolean): string {
  const what = unit ? `the ${unit} played` : "the played count";
  return isDone ? `we did not record ${what}` : `we do not hold ${what} yet`;
}

/** The per-period line the API serves beside a set score. `Event["linescore"]`. */
export interface PlayedLinescore {
  sets: [number, number][];
  home_games: number;
  away_games: number;
  source?: string;
  /** When we last confirmed this against ESPN, while in play (#3242). */
  observed_at?: string;
}

/**
 * THE TWO NUMBERS IN THE UNIT THE MARKET QUOTES — or `null` if we hold none.
 *
 * live/073.  ux/1034 B5 nulled the scoreboard on a tennis page because
 * `home_score` is SETS and every rail on it is drawn in GAMES, and that was
 * right: a real number read in the wrong unit is worse than an absent one.
 * What it left behind is a page that says `PRE-GAME 29` on a match that
 * finished, under "we did not record the games played" — measured over the 207
 * anchored settled tennis rows of 2026-09-05, all of them.
 *
 * The games ARE recorded now.  `Event.linescore` carries the per-set line the
 * tennis authority writes off ESPN's board, in our home/away order, and its
 * totals are exactly the quantity the game-total market quotes.  So the rule
 * this helper states is not "trust the scoreboard" but *"count the unit"*:
 *
 *   1. the scoreboard, where it counts the unit (every sport but tennis);
 *   2. the linescore, where it does not and we have one;
 *   3. `null`, and the widgets say so in the sport's own words.
 *
 * ONE HELPER, because the answer is asked for by four maps and a chart on one
 * page, and the failure mode ux/1034 B5 was fixing is precisely two of them
 * answering it differently.  A caller that reaches past this into
 * `gameMarkets.home_score` is reintroducing that bug.
 */
export function playedUnits(
  vocab: SportScoringVocab,
  scoreboard: { home: number | null | undefined; away: number | null | undefined },
  linescore?: PlayedLinescore | null
): { home: number; away: number } | null {
  if (vocab.scoreboardCountsTheUnit) {
    const { home, away } = scoreboard;
    return home != null && away != null ? { home, away } : null;
  }
  // NOT `home_games != null` alone: a line with no sets in it is an absence
  // wearing a shape, and `0 – 0` beside a finished match is the empty-card
  // class all over again.
  if (
    linescore &&
    linescore.sets?.length > 0 &&
    typeof linescore.home_games === "number" &&
    typeof linescore.away_games === "number"
  ) {
    return { home: linescore.home_games, away: linescore.away_games };
  }
  return null;
}

/**
 * `"6-3, 6-4, 6-1"` — the line as a reader says it.
 *
 * The API serves `sets` in OUR home/away order, which is the order everything
 * else on the response is in and is NOT the order a result is spoken in.
 * `reversed` prints the away side first, because a scoreline read the other way
 * up asks the reader to reverse it in their head and half of them will not —
 * the rule `espn_tennis.format_score` states on the backend, applied to the
 * same data.
 *
 * WHO WON IS THE CALLER'S TO KNOW, and it is deliberately not inferred from the
 * games here: a tennis match is won on SETS and the loser can finish with more
 * games than the winner (6-7, 6-4, 6-2 is 18 games to 19 in the wrong
 * direction). The caller holds the set score; it passes the answer in.
 */
export function formatLinescore(
  sets: [number, number][] | undefined | null,
  { reversed = false }: { reversed?: boolean } = {}
): string {
  if (!sets || sets.length === 0) return "";
  return sets
    .map(([home, away]) => (reversed ? `${away}-${home}` : `${home}-${away}`))
    .join(", ");
}

/**
 * The heading over a column of market maps, counted rather than assumed.
 *
 * #3136, Alex: *"The section heading is `GAMES MAPS`, plural, over a single
 * card."* The column heading has been unconditionally plural since #2442 wrote
 * it, which is right on an NFL page (a full-game map plus 1H and 2H) and wrong
 * on the very common page that has exactly one — a tennis match has no halves,
 * so its totals column has always held one card under a heading announcing
 * several.
 *
 * The singular form is the sport's DECLARED title, not the plural with its `s`
 * removed, so a vocabulary whose title does not happen to end in " map" cannot
 * be mangled into one. The plural keeps #2442's construction verbatim for the
 * multi-card case that was already correct.
 */
export function mapColumnHeading(title: string, cardCount: number): string {
  return cardCount > 1 ? `${title.replace(/ map$/i, "")} maps` : title;
}

/* ── THE LIVE PROJECTED TOTAL ────────────────────────────────────────────────
 *
 * #9944. `pace.projected_total` is the score so far run forward over the whole
 * game (`routes/events.py::_estimate_game_pace`, `round(scored / elapsed)`), and
 * the producer's only floor is `elapsed > 0.05`. A baseball bottom-1st is 3 of
 * the model's 54 minutes (0.056), so on `/events/15321836` (White Sox @ Astros,
 * 2026-09-30 21:47Z, Bottom 1st, 4 – 1) the runs map headlined "Projected 90"
 * and stretched its rail to 103+ — while the same page's sportsbook live total
 * read 12.5 and the game opened at 7.5.
 *
 * #6831 (nothing scored) and #9930 (no time left) each refused the run-forward
 * on one axis. This is the axis underneath both: a tally divided by a small
 * fraction is not a forecast at any score. With a pre-game total the card
 * projects what is already on the board plus the pre-game expectation for the
 * time that is left — `scored + (1 − elapsed) × pregame` — which starts at the
 * opening line and ends at the final tally, and read 12 on the specimen. With
 * no pre-game total there is nothing to anchor the early game to, so the bare
 * run-forward is printed only once half the game is played.
 *
 * #6831 and #9930 are kept as they were: nothing scored or no time left is
 * still no projection.
 */
export const RUN_FORWARD_MIN_ELAPSED = 0.5;

export function liveProjectedTotal(
  pace:
    | { total_scored: number; projected_total: number | null; fraction_elapsed: number }
    | null
    | undefined,
  pregameTotal: number | null | undefined
): number | null {
  if (!pace) return null;
  const runForward =
    pace.projected_total != null && pace.projected_total > 0 ? pace.projected_total : null;
  const elapsed = pace.fraction_elapsed;
  // A payload with no fraction has nothing to anchor or refuse on, and reads as
  // it always did (#9930's own clause). The producer always serves one.
  if (elapsed == null || !Number.isFinite(elapsed)) return runForward;
  // #9930: no time left.
  if (elapsed <= 0 || elapsed >= 1) return null;
  // #6831: nothing scored.
  if (!(pace.total_scored > 0)) return null;
  if (pregameTotal != null && pregameTotal > 0) {
    return pace.total_scored + (1 - elapsed) * pregameTotal;
  }
  return elapsed < RUN_FORWARD_MIN_ELAPSED ? null : runForward;
}
