import { leaderFirstSlice } from "./discover/leaderOrder";

// The whole percent this surface prints for a probability — web's arm of
// `contracts/rendered_percent.json` (#1933).
//
// This was `Math.round(probability * 100)` inline in the Label Pass page, which
// is correct and was never the bug. It is extracted because it is now half of a
// CROSS-RUNTIME contract: the server takes the graded card's fingerprint at this
// exact resolution so that a drift refusal is always explicable to the person
// who was looking at the card, and Swift prints the same number on native. An
// expression inlined in a JSX attribute cannot be driven through a shared table;
// a named function can, and all three arms now are.
//
// UX-P110 shipped the Python side using banker's rounding against this, and the
// test beside it asserted the JavaScript answer in a comment while expecting the
// Python one in the assertion. See the contract file for why a comment was never
// going to hold this together.
//
// #3867 — WHY THE SCALE IS 1000/10 AND NOT 100. `Math.round(p * 100)` is not
// half-up on the number the wire sent; it is half-up on the double that number
// became. The venues quote on a half-percent grid, so `.xx5` is the common case,
// and `p * 100` lands a hair BELOW the boundary for some of those values and
// exactly ON it for others: 0.585 printed 59 while 0.565 printed 56, one half
// rounding up and its neighbour down, for a reason invisible on screen. Scaling
// by 1000 first recovers the quoted decimal, so a half rounds up, always.
//
// Exactly four three-decimal wire values move: 0.145, 0.285, 0.565, 0.575. This
// stays in IEEE 754 double with the same operations as the other two runtimes —
// re-measured against Python over the whole 4-decimal grid with zero
// disagreements — so it is not the "decimal type" the old contract note warned
// would break parity. The rule changed in the CONTRACT, which is the only way it
// is allowed to change.

export function renderedPercent(probability: number | null | undefined): number | null {
  if (probability === null || probability === undefined) return null;
  if (!Number.isFinite(probability)) return null;
  return Math.round((probability * 1000) / 10);
}

// ── The card-level half of the contract (#2060) ──────────────────────────────
//
// Getting each number right is not enough, because a surface prints a CARD and a
// card has a SUM. `Los Angeles D 0.925 / Colorado 0.075` renders 93 and 8 above —
// both correct, 101 together — because Kalshi quotes a complement pair on a
// half-cent grid, so `p * 100` lands on `.5` for both sides at once and half-up
// rounds both up.
//
// See `contracts/rendered_percent.json` for the measured population behind the
// [0.99, 1.01] band and for why `field_coherence`'s much looser [0.5, 1.5] is
// deliberately not the predicate.

const COMPLEMENT_MIN = 0.99;
const COMPLEMENT_MAX = 1.01;

export function isComplementPair(
  probabilities: Array<number | null | undefined> | null | undefined,
): boolean {
  if (!probabilities || probabilities.length !== 2) return false;
  const values = probabilities.filter(
    (p): p is number => p !== null && p !== undefined && Number.isFinite(p),
  );
  if (values.length !== 2) return false;
  const total = values[0] + values[1];
  return total >= COMPLEMENT_MIN && total <= COMPLEMENT_MAX;
}

/**
 * The whole percents this surface prints for ONE CARD's served outcomes.
 *
 * A complement pair is normalized by its true total (removing the vig
 * symmetrically rather than dumping it all on one side), index 0 is rounded once
 * with `renderedPercent`, and index 1 is DERIVED as `100 - index0`. Index 0 is the
 * card's headline, so it is the value that survives untouched.
 *
 * Everything else is rendered exactly as before — that direction is asserted by
 * the contract suite as explicitly as the fixed one.
 */
export function renderedCardPercents(
  probabilities: Array<number | null | undefined> | null | undefined,
): Array<number | null> {
  if (!probabilities || probabilities.length === 0) return [];
  if (!isComplementPair(probabilities)) return probabilities.map(renderedPercent);

  const total = (probabilities[0] as number) + (probabilities[1] as number);
  const leader = renderedPercent((probabilities[0] as number) / total);
  if (leader === null) return probabilities.map(renderedPercent);
  return [leader, 100 - leader];
}

// ── Why a card's two numbers do not add up (#2088) ───────────────────────────
//
// `renderedCardPercents` fixed the pair that SHOULD total 100 and left alone the
// pair that should not — correctly, because normalizing a pair summing to 0.97
// would invent three points of probability. But it left the reader a card reading
// `57 / 40` with nothing saying why, which looks exactly like the `93 / 8` bug it
// had just fixed. #2088: an unexplained non-100 is the defect, a labelled one is a
// fact.
//
// THE SERVER DECIDES THIS (`card_sum_reason` on both labeling serializers). These
// are the FALLBACK for a payload minted before that field existed, and they are in
// the contract so the fallback cannot drift from the served answer — the same role
// `renderedPercent` plays for a pre-#2060 payload.
//
// See `contracts/rendered_percent.json` (`card_sum_cases`) for the measured
// population, for why the reason is NOT an illiquidity mark (the exemplar's book
// grades `traded`), and for why arity other than two is null.

/** A served outcome has no price at all, so there is no total to check. */
export const SUM_UNPRICED_OUTCOME = "unpriced_outcome";
/** Both sides priced, outside the complement band — two independent questions. */
export const SUM_INDEPENDENT_PRICES = "independent_prices";

/**
 * The integer total this surface prints for one card, or null if it prints nothing.
 *
 * An unpriced outcome contributes nothing rather than a zero — "no price" and "0%"
 * are different cards — so `[57, null]` totals 57 and is explained by
 * `cardSumReason` rather than reported as a 43-point miss.
 */
export function cardSum(
  probabilities: Array<number | null | undefined> | null | undefined,
): number | null {
  const percents = renderedCardPercents(probabilities).filter(
    (p): p is number => p !== null,
  );
  if (percents.length === 0) return null;
  return percents.reduce((a, b) => a + b, 0);
}

/**
 * Why this card's printed percents do not total 100, or null if they do.
 *
 * Taken over `renderedCardPercents` rather than the raw floats, so it answers for
 * THE PICTURE. A complement pair is normalized, rounded once and derived, so it
 * totals 100 by construction and can never earn a reason.
 *
 * null for any arity other than two: it means "no claim about a total is made
 * here", never "checked and fine", and a surface must not render it as one.
 */
export function cardSumReason(
  probabilities: Array<number | null | undefined> | null | undefined,
): string | null {
  if (!probabilities || probabilities.length !== 2) return null;
  const percents = renderedCardPercents(probabilities);
  if (percents.some((p) => p === null)) return SUM_UNPRICED_OUTCOME;
  const total = percents.reduce((a, b) => (a ?? 0) + (b ?? 0), 0);
  return total === 100 ? null : SUM_INDEPENDENT_PRICES;
}

// ── The duel: the same question in FIXED positions (UX-P114) ─────────────────
//
// `renderedCardPercents` assumes served order, where index 0 is the headline. The
// Discover event card does not sort — away is always left, home is always right —
// yet it is the most exact complement pair in the product, because the feed derives
// the away side as `1 - home`. So whenever `home * 100` lands on `.5`, both sides
// round up and the strip prints 101. Measured 2026-08-21: 34 of 414 live/upcoming
// events (8.2%), all 101, never 99.
//
// THE SERVER NOW DECIDES THIS (`current_odds.{away,home}_rendered_percent`), because
// four surfaces draw this strip and only one of them is this file. This function is
// the local FALLBACK for a payload from before that field existed — and it is in the
// contract so the fallback cannot drift from the served answer.
//
// See `contracts/rendered_percent.json` (`duel_cases`) for why the FAVOURITE is the
// side that survives rather than the away side.

export function renderedDuelPercents(
  awayProbability: number | null | undefined,
  homeProbability: number | null | undefined,
): Array<number | null> {
  const pair = [awayProbability, homeProbability];
  if (!isComplementPair(pair)) {
    return [renderedPercent(awayProbability), renderedPercent(homeProbability)];
  }

  const away = awayProbability as number;
  const home = homeProbability as number;
  if (away >= home) return renderedCardPercents([away, home]);
  const [homePct, awayPct] = renderedCardPercents([home, away]);
  return [awayPct, homePct];
}

// ── A DUEL's MOVEMENT, in the same arithmetic as the two numbers it sits
//    between (#2951) ────────────────────────────────────────────────────────
//
// `renderedDuelPercents` above fixed the LEVEL: a card could not print 101,
// because the pair is rounded once, together. The DELTA never got the same
// treatment. It was `Math.round(move * 100)` on the raw difference, computed
// from one side alone — so the badge and the two percentages beside it were
// three independent roundings of one relationship, and they disagree whenever
// their fractional parts straddle a boundary.
//
// Measured on the US Open hub, 2026-09-03, rendered and read from the DOM:
// **6 of 10 rows contradicted themselves** (`Carlos Alcaraz +6 93%`, "opened at
// 88%" — 93 − 88 is 5). Still live 2026-09-08 on the Women's quarter-finals:
// `Coco Gauff +1 63%` over "opened at 63%", a badge claiming a move between two
// identical printed numbers (now `0.6300`, open `0.6250`; both levels round to
// 63, the delta rounds to +1).
//
// THE RULE: the printed delta is the DIFFERENCE OF THE PRINTED LEVELS. Not the
// rounded difference — the difference of the roundings. That is the only
// definition under which `shown − badge = opened` is true on the reader's
// screen, which is the whole reason the row prints all three.
//
// It follows that a real but sub-point move renders as no badge at all rather
// than as `+1` between two equal numbers. That is the correct trade: the row's
// job is to be arithmetically honest about what it shows, and a half-point move
// the levels cannot express is a move the row cannot claim. The DEAD BAND in
// `moveDirection` is a separate, looser question (is this worth colouring) and
// is deliberately left alone.
//
// Both pairs go through `renderedDuelPercents`, so a complement pair is rounded
// once at BOTH ends — an opening pair is as capable of summing to 101 as a
// current one, and rounding it any other way would reintroduce the same defect
// one step back.

export function renderedDuelMovePoints(
  currentPair: [number | null | undefined, number | null | undefined],
  openingPair: [number | null | undefined, number | null | undefined],
): Array<number | null> {
  const now = renderedDuelPercents(currentPair[0], currentPair[1]);
  const open = renderedDuelPercents(openingPair[0], openingPair[1]);
  return [0, 1].map((index) => {
    const a = now[index];
    const b = open[index];
    if (a === null || b === null) return null;
    return a - b;
  });
}

// ── A MARKET's own outcome rows, when there are exactly two of them (#2831) ──
//
// UX-P114 fixed the duel for surfaces that print a GAME's two teams. It reached
// none that print a MARKET's Yes/No, and that is precisely why no event card has
// ever summed to 101 while a two-outcome futures card always could.
//
// MEASURED 2026-09-03 over every open two-outcome market whose sides fall inside
// the complement band — 876 distinct pairs covering 17,125 markets, a COMPLETE
// census rather than a sample, replayed through the functions below in JS float
// semantics because Postgres `numeric` is half-away-from-zero and the browser is
// what the reader sees:
//
//     rendered today   100: 10,030   101: 6,954   99: 104   102: 37
//     through here     100: 17,125   (everything else: 0)
//
// and no side moves by more than one point. Note the 99s and the 102s: the issue
// that found this reported "101, never 99", which is true of an EXACT complement
// and not of the band this predicate actually uses. `0.5/0.49` prints 99 today.
//
// WHY THE DUEL HELPER AND NOT `renderedCardPercents` DIRECTLY: the futures detail
// page lets the reader sort the rows, so index 0 is whatever they last clicked.
// `renderedCardPercents` rounds index 0 and derives index 1, so on `0.925/0.075`
// it prints 93/7 sorted by probability and 8/92 sorted by name — the same market,
// two answers, one click apart. `renderedDuelPercents` picks the FAVOURITE
// whatever position it arrives in, so the printed pair cannot depend on the sort.
//
// Any arity other than two yields all-nulls, meaning "no override" — the caller
// keeps `formatProbabilityPercent`'s own rounding and renders exactly as before.
// It is not a claim that the list was checked and found fine.

export function renderedOutcomeRowPercents(
  probabilities: Array<number | null | undefined> | null | undefined,
): Array<number | null> {
  const values = probabilities ?? [];
  if (values.length !== 2) return values.map(() => null);
  return renderedDuelPercents(values[0], values[1]);
}

// ── A SETTLED ZERO IS NOT ONE OF THE TWO (#7796) ─────────────────────────────
//
// #5961 moved the pair rule onto the rows a reader is actually shown, which is
// right and is why `renderedOutcomeRowPercents` exists. Its caller reaches that
// arity by dropping outcomes with no price — and the test it uses is
// `typeof probability === "number"`, which **`0.0` passes**.
//
// So a knockout market narrowed to two live finalists, which also carries a
// graded-out player at zero, is printed at arity THREE, the pair rule refuses
// it, and the card rounds the two live legs independently again. Measured on
// production 2026-09-21 over 80 futures cards in `GET /api/feed`:
//
//     61264062  WTA Sao Paulo Winner   printed [55, 46, 0]  sum 101
//                                      the two live legs total 1.005
//
// A sixteen-name draw in which two players own 101% — #5961's exact picture,
// one row wider.
//
// THE RULE: a zero is not a member of the complement. `0.545 + 0.46` is the pair
// whether or not an eliminated player is printed beneath it, so the pair rule is
// taken over the LIVE legs and the zero rows keep the zero they were served.
//
// This does not breach "whole or not at all" (#2279), which forbids a card
// printing a derived number beside a served one. `renderedPercent(0)` is `0` and
// the server's `rendered_percent` for such a row is `0`, so the two paths agree
// by construction rather than by luck — and the test beside this asserts that,
// rather than taking it on trust.
//
// The zero row itself STAYS on the card. #6195's doctrine is that a `0.0` which
// is a verdict is a fact and belongs on the page, while a `0.0` which is an
// absent price is noise; here the four zero rows carry `is_winner=false`, so
// they are verdicts. Dropping them would also fix the total, and would be the
// wrong fix for the same reason #6195 was filed.
//
// Any shape but "exactly two live legs" yields all-nulls — the same "no override"
// answer, and never a claim that the list was checked and found fine.
//
// NOT A SWAP FOR THE OTHER CALLERS, and deliberately so. `FuturesCard` keys the
// pair over the WHOLE shipped outcome set rather than its printed five, because
// "two rows out of a longer field are not a duel and `slice` must not be able to
// manufacture one" (#2831). That set carries the market's unpriced outcomes as
// `null`, which this function refuses on sight, so pointing it there would change
// nothing — and it is the caller whose list has ALREADY been filtered to the
// printed rows that needs this, which is `RelatedByTag` and only `RelatedByTag`.

export function renderedFieldRowPercents(
  probabilities: Array<number | null | undefined> | null | undefined,
): Array<number | null> {
  const values = probabilities ?? [];
  const refuse = values.map(() => null);
  if (values.length === 2) return renderedDuelPercents(values[0], values[1]);

  const live: number[] = [];
  for (const v of values) {
    // A row this function cannot place is a card it must not answer for.
    if (typeof v !== "number" || !Number.isFinite(v) || v < 0) return refuse;
    if (v > 0) live.push(v);
  }
  if (live.length !== 2) return refuse;

  const [firstPercent, secondPercent] = renderedDuelPercents(live[0], live[1]);
  if (firstPercent === null || secondPercent === null) return refuse;

  const pair = [firstPercent, secondPercent];
  let taken = 0;
  return values.map((v) => ((v as number) > 0 ? pair[taken++] : 0));
}

// ── TWO ROWS OF ONE RACE MAY NOT OWN MORE THAN THE RACE (#8033) ──────────────
//
// Production `/discover` at 390px, 2026-09-22: the **Brazil Presidential Election**
// board printed `1 Flávio Bolsonaro 60% · 2 Luiz Inácio Lula da Silva 41%` — 101%
// of a mutually exclusive race across its top two rows, which any reader refutes by
// adding two numbers. Re-measured off `GET /api/feed?limit=200` at 17:00Z the same
// day the raw legs were `0.5955 / 0.405`, a pair summing to **1.0005**: so **0.95 of
// the point the reader sees is OURS** and 0.05 is the venue's over-round. `0.405`
// lands exactly on the `.5` grid and rounds up, and `0.5955` rounds up beside it.
//
// WHY NOT THE OBVIOUS FIX. "Round the board once, largest remainders against its own
// total" is the natural repair and it is measurably WRONG HERE: replayed over the 41
// `outcome_distribution` boards in that pass it moves **23 boards and 25 rows to fix
// one card**, because a board prints four rows out of a field of thirty-two and the
// total of those four is not a number any reader can check. Nor is it always closer
// to the data — `Presidents Cup` (raw `6.11 / 4.25 / 3.19 / 3.02`) is pushed from 4
// to 5, three quarters of a point further from its own leg, to satisfy a sum nobody
// can see. The claim a reader CAN check is the one #7844 half two already names: on
// a field the route calls a race, exactly one row can win.
//
// THE RULE, and every clause of it is a refusal:
//
//   1. the field must be a RACE (`field_is_a_race`, taken off the venue's
//      `mutually_exclusive` flag). On a coalition board 269% is the honest answer and
//      scaling it would be the defect (#7844), so nothing fires there;
//   2. the top two must be a COMPLEMENT PAIR by this contract's own predicate, so a
//      `slice` can never manufacture a duel out of a long field (#2831). Two legs of a
//      mutually exclusive race summing to 1.00 ± 0.01 ARE that race;
//   3. their independent roundings must ALREADY exceed 100. A pair printing 99 or 100
//      is not a defect and renders exactly as it does today;
//   4. the LEADER NEVER MOVES. `renderedCardPercents` normalizes index 0 and is right
//      to for a card that IS the pair; this board's leader is also the market's
//      headline on surfaces that do not normalize (`renderedLeaderPercent` falls to
//      plain rounding at arity 3+), so normalizing here would make one market print
//      two different favourites. The leader keeps `renderedPercent`'s answer and only
//      the second row is derived, as `100 - leader`;
//   5. that derivation may move the row by at most ONE POINT — the rounding it is
//      repairing. `0.505 / 0.505` prints 51/51 today; deriving 49 beneath a 51 would
//      print two different numbers for two identical legs, and absorbing two points of
//      venue over-round into one row is renormalization, not rounding (#7844). Such a
//      pair is refused;
//   6. the caller must be leader-first, and that is CHECKED rather than assumed: a
//      list whose index 0 is not the larger leg is refused outright, because anchoring
//      "the leader" on an unsorted list would derive the wrong row.
//
// Rows three and beyond are NEVER touched, so the field beneath the pair reads as it
// does today, and the override is an INTEGER rather than a string: `probabilityParts`
// still runs UX-P046's boundary rule on the PROBABILITY, so a live leg can never be
// argued down to a flat `0%` by anything decided here.
//
// MEASURED over the same 41 boards: **1 board moves and 1 row moves**, it is the
// specimen, the leader does not move, and no row below the pair moves.
//
// `null` at a position means "no override" — the caller keeps
// `formatProbabilityPercent`'s own rounding — and never "checked and found fine".

export function renderedRaceBoardPercents(
  probabilities: Array<number | null | undefined> | null | undefined,
  fieldIsARace: boolean,
): Array<number | null> {
  const values = probabilities ?? [];
  const refuse: Array<number | null> = values.map(() => null);
  if (!fieldIsARace || values.length < 2) return refuse;

  const [first, second] = values;
  if (!isComplementPair([first, second])) return refuse;
  // Clause 6 — `isComplementPair` has already proved both are finite numbers.
  if ((first as number) < (second as number)) return refuse;

  const leader = renderedPercent(first as number);
  const runnerUp = renderedPercent(second as number);
  if (leader === null || runnerUp === null) return refuse;
  if (leader + runnerUp <= 100) return refuse;

  const derived = 100 - leader;
  if (Math.abs(derived - runnerUp) > 1) return refuse;

  return values.map((_value, index) => {
    if (index === 0) return leader;
    if (index === 1) return derived;
    return null;
  });
}

// ── The HEADLINE percent, so two surfaces cannot headline one market twice ───
//
// UX-P162. `renderedCardPercents` answers for a LIST; a card's hero prints ONE
// number out of that list, and picking it correctly is three separate decisions
// that were spelled out longhand in `FeedCard` and not at all in Discover:
//
//   1. the served percent wins, keyed on the KEY BEING ABSENT rather than on the
//      value being falsy — `?? derive()` re-derives on every correct card and
//      makes the server's answer decorative;
//   2. the rule is anchored on the LEADER-FIRST slice, because
//      `renderedCardPercents` leaves index 0 untouched and derives index 1, so
//      whichever row is first is the one that survives rounding. Anchoring on
//      served order would let two surfaces normalize a pair around opposite ends
//      and disagree by a point — the exact failure this function prevents;
//   3. the hero is then found BY IDENTITY, not by position, because the headline
//      is `top_outcomes[0]` (served order) while the slice is leader-first, so
//      the two indices are not the same list.
//
// Null means "no override" — the caller keeps `formatProbabilityPercent`'s own
// rounding — and that is also the answer when the headline is not among the
// printed rows at all, rather than inventing a number for it.
//
// MEASURED on the deployed feed 2026-08-29 (114 unique futures cards across
// `/api/feed` plus the politics, economics, entertainment and sports surfaces):
// 7 are two-outcome and 0 disagree today, so this is a LATENT fix, not a visible
// one. It is still real — a pair summing to 1.005 shifts the leader by a point
// under the rule and not under raw rounding — and 1 of the 103 multi-outcome
// cards already ships `top_outcomes[0]` that is NOT the maximum, which is what
// makes decision 3 load-bearing rather than defensive.

/** The shape both feed serializers give an outcome the card can print. */
type RenderableOutcome = {
  probability?: number | null;
  rendered_percent?: number | null;
};

export function renderedLeaderPercent(
  topOutcomes: ReadonlyArray<RenderableOutcome> | null | undefined,
  leader: RenderableOutcome | null | undefined,
  printedCount = 3,
): number | null {
  if (!leader) return null;
  if ("rendered_percent" in leader) return leader.rendered_percent ?? null;

  const printed = leaderFirstSlice(topOutcomes ?? [], printedCount);
  const index = printed.indexOf(leader);
  if (index < 0) return null;
  return renderedCardPercents(printed.map((o) => o.probability))[index] ?? null;
}

/**
 * #9321: labels for a chart/blend carrying one probability and its complement.
 * Reconstruct the opposite side AFTER scaling, as the scalar contract does.
 * Bare `1 - .445` is .5549999999999999 and prints 55 instead of the server's
 * .555 -> 56. This changes display operands only, never the observed value.
 * Independent served pairs must keep using renderedDuelPercents.
 */
export function renderedComplementPercents(home: number): Array<number | null> {
  return renderedDuelPercents((1000 - home * 1000) / 1000, home);
}

/**
 * #14707: the two whole numbers for a served blend (`hero_probability` and its
 * away side). A side derived as "one minus home" is rounded with its twin; two
 * independently served sides keep the duel rule. The event page's hero, the
 * words of a shared link and its picture all ask here, so one game cannot show
 * two numbers a point apart.
 */
export function renderedBlendPercents(away: number, home: number): Array<number | null> {
  // The server keeps six decimals, so a derived side can differ in the last one.
  return Math.abs(1 - home - away) < 1e-6
    ? renderedComplementPercents(home)
    : renderedDuelPercents(away, home);
}

/**
 * #13131 / #13597 — mirror `draw_priced_winner.py::rendered_three_way_percents`
 * so a 3-way game card always prints three whole percents summing to 100 even
 * when server `*_rendered_percent` fields are absent.
 */
export function renderedThreeWayPercents(
  home: number,
  draw: number,
  away: number,
): [number, number, number] {
  const drawPct = Math.max(0, Math.min(100, Math.floor(draw * 100.0 + 0.5)));
  const remaining = 100 - drawPct;
  const hRaw = home * 100.0;
  const aRaw = away * 100.0;
  let hFloor = Math.max(0, Math.floor(hRaw));
  let aFloor = Math.max(0, Math.floor(aRaw));

  const total = hFloor + aFloor;
  if (total === remaining) {
    return [hFloor, drawPct, aFloor];
  }
  const hFrac = hRaw - hFloor;
  const aFrac = aRaw - aFloor;
  if (total < remaining) {
    const diff = remaining - total;
    if (diff === 1) {
      if (hFrac >= aFrac) hFloor += 1;
      else aFloor += 1;
    } else {
      const addH =
        hRaw + aRaw > 0
          ? Math.floor(diff * (hRaw / (hRaw + aRaw)) + 0.5)
          : Math.floor(diff / 2);
      hFloor += addH;
      aFloor += diff - addH;
    }
    return [hFloor, drawPct, aFloor];
  }

  const excess = total - remaining;
  if (excess === 1) {
    if (hFrac <= aFrac && hFloor > 0) hFloor -= 1;
    else if (aFloor > 0) aFloor -= 1;
    else hFloor -= 1;
  } else {
    const subH = Math.min(hFloor, Math.floor(excess / 2));
    hFloor -= subH;
    aFloor -= excess - subH;
  }
  return [hFloor, drawPct, aFloor];
}
