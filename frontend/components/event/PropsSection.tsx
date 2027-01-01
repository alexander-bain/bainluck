"use client";

/**
 * PropsSection — the archetype-agnostic props body: THE SCRIPT → THE DIVERGENCE
 * → WHAT HIT.
 *
 * Queue L2-118 Phase 1, from strategy_event_page_primitives.md ("The shared
 * body … Props section — three states: THE SCRIPT (pregame expectation set) /
 * THE DIVERGENCE (movement vs pregame marks) / WHAT HIT (graded)"). This is the
 * ONE component under all three heroes (duel / field / container).
 *
 * State machine (the settled-means-settled dimension):
 *   upcoming  → THE SCRIPT      what the market expects before the event
 *   live      → THE DIVERGENCE  how far reality has moved from that script
 *   settled   → WHAT HIT        the script, graded
 *
 * Alex's ruling (The Open 2026): the section stops being a wall of numbers.
 * Marks that carry a `kind` (golf today; any prop-heavy event tomorrow —
 * majors, award shows) route to a SHAPE-appropriate visual:
 *   binary → a divergence bar: the pregame mark is a tick on the track, the
 *            current probability is the fill — the gap IS the story, visible
 *            without reading a number.
 *   field  → a named top-3 mini-race (question + named outcomes with heat
 *            bars). NEVER a probability without a name — the "Top Asian/
 *            Oceanic golfer has a probability but no name" bug class.
 *   ladder → the shared QuantityGroup heat ladder (the same visual as the
 *            Scoring & Records section Alex called out as great).
 * Marks WITHOUT a kind (game props from routes/events.py) render exactly the
 * legacy rows — nothing regresses behind this change.
 *
 * Honesty rules carried forward unchanged: null pregame/graded fields render an
 * explicit quiet "pending" line, never a fabricated number; `pending_label`
 * (L2-123 / #199 — the wide-spread/no-trade capture class) wins over any stray
 * price and renders the honest state, never blank.
 */

import type { ReactNode } from "react";

import QuantityGroup, { type QuantityRung } from "@/components/QuantityGroup";
import { probabilityHeat } from "@/lib/probabilityColors";
import { isLikelyPersonName, isPersonFieldDomain } from "@/lib/eventConceptDisplay";
import EntityImage from "@/components/EntityImage";
import {
  groupByPropFamily,
  propFamilyName,
  stripSharedLabelSuffix,
  type MatchupNames,
  type PropFamilyGroup,
} from "@/lib/propFamily";
import {
  formatGradedLabel,
  propVerdictMark,
  SETTLED_NO_GRADE_LABEL,
} from "@/lib/propGrade";
import { gradedPairDecision } from "@/lib/gradedPropPair";
import { propLabelDisplay } from "@/lib/playerPropsGrouping";
import {
  renderedPercent,
  renderedOutcomeRowPercents,
  renderedDuelMovePoints,
  isComplementPair,
} from "@/lib/renderedPercent";
import { rankEventProps, type EventPropPhase } from "@/lib/eventPropRanking";

export type PropsState = "script" | "divergence" | "graded";

/** A named outcome riding on a field/ladder mark (probability-only). */
export interface PropMarkOutcome {
  name: string | null;
  probability: number | null;
  opening_probability?: number | null;
}

export interface PropMark {
  /** Stable key. */
  key: string | number;
  /** Prop label, e.g. "LeBron James 25+ points". */
  label: string;
  /**
   * Prop archetype — decides the visual (see header). Absent → legacy row
   * rendering (game props that predate the shape contract).
   */
  kind?: "binary" | "ladder" | "field" | null;
  /** The bare question ("Top American Golfer") — `label` may bake the favorite
   *  in for legacy rendering; the visual renderers use this. */
  question?: string | null;
  /** Top priced outcomes: field → top 3, ladder → its rungs, binary → []. */
  outcomes?: PropMarkOutcome[] | null;
  /**
   * THE SCRIPT: pregame expectation as a probability (0–1). #195 field — null
   * until the pregame-mark backend lands.
   */
  pregame_mark: number | null;
  /** Current / live probability (0–1). Available today. */
  current: number | null;
  /**
   * WHAT HIT: settled grade. #195 field — null until graded resolution lands.
   */
  graded_result?: "hit" | "miss" | "push" | null;
  /** Optional human-readable result, e.g. "31 pts — hit". */
  graded_label?: string | null;
  /**
   * The Open 2026 p0 (settled-means-settled): this mark is individually graded
   * even while the section as a whole is live (a completed round on an
   * in-progress tournament). When true the row renders WHAT HIT regardless of
   * the section state — a completed round can never show live odds.
   */
  settled?: boolean | null;
  /**
   * L2-123 / #199 honesty seam: when set, this prop family carries NO honest price
   * (the wide-spread/no-trade capture class — e.g. a not-yet-live round leader). The
   * row renders this quiet label ("Opens after Round 1", "No market yet") instead of
   * a fabricated flat number or an arbitrary crowned leader — and never blank.
   */
  pending_label?: string | null;
}

interface PropsSectionProps {
  items: PropMark[];
  /** Explicit state, or derive from `eventStatus` when omitted. */
  state?: PropsState;
  /** Event status used to derive the state when `state` is omitted. */
  eventStatus?: string | null;
  title?: string;
  /**
   * L2-147 Item 2: event domain. For a person-field domain (golf, MMA, boxing,
   * tennis) the named field cards carry a Wikipedia headshot next to each
   * competitor — the leaderboard's avatar pattern extended to the props section
   * (Alex: "I'm not seeing golfer images on the Props section"). Graceful:
   * EntityImage falls back to an initials chip when no image resolves. Absent /
   * non-person domains render text-only (unchanged).
   */
  domain?: string | null;
  /**
   * #4866: this event's two teams, so a matchup-level family can drop the
   * "<away> vs <home>: " the venue puts in front of it — the matchup the hero
   * one section up already states. Omitted on surfaces that have no two teams
   * (the golf/combat concept page), where every family keeps its name.
   */
  matchup?: MatchupNames | null;
  /**
   * #10340: the page passes this only before kickoff, when the rail and the
   * "All N props" fold above already tell the script. The section then heads
   * itself as the supplemental questions it is (`SUPPLEMENTAL_SCRIPT_META`).
   * Honoured in THE SCRIPT state only; live and final keep their headings.
   */
  supplemental?: boolean;
}

/**
 * #8147 — THE SCRIPT's blurb was the one sentence here that could never be true.
 *
 * `deriveState` below sends "completed"/"closed"/"settled"/"final" to `graded`
 * and "live"/"in_progress" to `divergence`, so `script` is reachable ONLY for an
 * event that has not started — and both production callers pass the real status
 * and no explicit `state` (`app/event/[domain]/[slug]/page.tsx`,
 * `app/events/[id]/page.tsx`). The blurb read "What the market expected before
 * the event.", past tense in both halves, so on `/event/golf/presidents-cup` it
 * sat four rows under the page's own `UPCOMING · STARTS IN 1 DAY` badge telling
 * the reader that the cup starting tomorrow was already over.
 *
 * The present tense is what this file's own state-machine docblock says (line
 * 13, "what the market expects before the event") and what `PropTravelBar`
 * describes the same row as. Only the rendered string had drifted.
 */
const STATE_META: Record<PropsState, { eyebrow: string; blurb: string }> = {
  script: {
    eyebrow: "The script",
    blurb: "What the market expects before the event.",
  },
  divergence: {
    eyebrow: "The divergence",
    blurb: "How far the live number has moved from the pregame script.",
  },
  graded: {
    eyebrow: "What happened",
    blurb: "The pregame script, graded.",
  },
};

/**
 * #1650: the graded blurb ASSERTS the list is graded. On a settled game whose
 * props the backend never graded, it said "The pregame script, graded." over a
 * list where every single row read "grading unavailable" — the header claiming
 * a fourth thing about the same state.
 *
 * The eyebrow ("What hit") is the section's name and stays; only the sentence
 * that makes a claim about the data changes.
 */
const GRADED_BLURB_UNGRADED = "The pregame script. No grades published for these props.";

/**
 * #10340 — before kickoff a game page said "script" twice: the rail's "The
 * script" and this section's own, below the "All N props" fold, whose rows it
 * no longer repeats. The rail keeps the name. Here, what is left is the
 * questions the fold does not cover, so the section is headed as that, in
 * neutral words that claim nothing about price or trading (D111's reasoning
 * for "More props"), and the secondary "Props" title — which would only
 * repeat the eyebrow — is dropped.
 */
const SUPPLEMENTAL_SCRIPT_META = {
  eyebrow: "More props",
  blurb: "Additional markets for this game.",
};

export function deriveState(eventStatus?: string | null): PropsState {
  const s = (eventStatus ?? "").toLowerCase();
  if (s === "completed" || s === "closed" || s === "settled" || s === "final") {
    return "graded";
  }
  if (s === "live" || s === "in_progress" || s === "inprogress") {
    return "divergence";
  }
  return "script";
}

// #3867 (CERT-2224 repair): one rounding rule for every printed probability.
// The em dash for absent data is unchanged — "no number" and "0%" are different
// statements and only one of them is a probability.
function pct(p: number | null | undefined): string {
  const whole = renderedPercent(p);
  return whole == null ? "—" : `${whole}%`;
}

/**
 * #5240 — THE SCRIPT printed 46% of its pairs summing to 101%.
 *
 * `OZZIE ALBIES: TOTAL BASES O/U 3.5` read `Under 92% / Over 9%` on
 * `/events/15309636` at 390px: two complementary answers to one question, adding
 * to more than certainty. Measured across three pre-match MLB games, **38 of 83**
 * families carrying two `pregame_mark` values rendered a sum ≠ 100, every one +1.
 *
 * The legs are EXACT complements on the wire — `_build_props_script` writes the
 * under leg as `1 - over`, so `0.915 + 0.085` is precisely 1.0. The pair was
 * broken at render: `pct` rounds each leg independently, and both land on the
 * same `.5` boundary, which `Math.round` takes upward. Marks are quoted on a
 * half-percent grid, which is why the rate is so high rather than incidental.
 *
 * This is NOT gotcha #23 (independent binaries that legitimately sum past 100).
 * These are two sides of one question, correct on the wire.
 *
 * `renderedPercent.ts` already models exactly this — "a surface prints a CARD and
 * a card has a SUM" (#2060) — so this adds no fourth rounding rule; it routes the
 * family through the contract's existing pair helper. `renderedOutcomeRowPercents`
 * (not `renderedCardPercents`) because THE DIVERGENCE re-ranks rows by movement:
 * the card helper rounds index 0 and derives index 1, so a re-sort would print a
 * different pair for the same numbers. The duel helper anchors on the FAVOURITE
 * whatever position it arrives in, so the printed pair cannot depend on the order.
 *
 * SCOPED TO THE SCRIPT, deliberately. `current` has the same defect (42 of 110
 * pairs, 38%) but THE DIVERGENCE also prints a DELTA, and #2951's rule is that a
 * printed delta must be the difference of the PRINTED levels. Correcting those
 * levels without correcting the badge would make the row contradict itself — the
 * defect #2951 exists to prevent — so that half is its own ship, not a wider grep.
 * THE SCRIPT prints one number and no delta, so it has no such consumer.
 *
 * Only NAMED families pair. The unnamed group is the golf/combat concept page,
 * where each mark is its own market and two rows standing together are two
 * different questions — pairing those would invent a complement.
 */
const EMPTY_PAIR_PERCENTS: ReadonlyMap<PropMark["key"], number> = new Map();

/**
 * #5191 — the rung that spends its whole width restating its own header.
 *
 * Decided ONCE per family, here, for the reason #5240 and #5296 are: the rule
 * needs every sibling label in hand, and a row that had to find its own siblings
 * would be a second place this rule lives. The row is handed a finished string.
 *
 * Empty for every family the rule refuses (see `sharedLabelSuffix`) and for
 * the unnamed group, so an absent entry means "render the label as it arrived".
 */
const EMPTY_LABEL_OVERRIDES: ReadonlyMap<PropMark["key"], string> = new Map();

function familyLabelOverrides(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
): Map<PropMark["key"], string> {
  const byKey = new Map<PropMark["key"], string>();
  for (const group of groups) {
    if (group.name == null) continue;
    const labels = group.items.map((i) => i.label);
    const stripped = stripSharedLabelSuffix(labels, group.name);
    group.items.forEach((item, i) => {
      if (stripped[i] !== labels[i]) byKey.set(item.key, stripped[i]);
    });
  }
  return byKey;
}

/**
 * #9131 — the number THE SCRIPT prints: the live price when there is one, the
 * pregame mark only when there is not.
 *
 * THE SCRIPT is reachable only for an event that has not started (`deriveState`),
 * so `current` there IS a pregame price — it is what the market expects before
 * the event, now. `pregame_mark` before kickoff is not the commence-time pin
 * (the poller writes that inside 15 minutes of the start); it is
 * `_resolve_pregame_mark`'s fallback, each outcome's OPENING price, which can be
 * days old and, per #4534, of a different vintage from its own ladder's rungs.
 *
 * MEASURED on `/events/14781701` (Chiefs @ Dolphins, scheduled, 5h out, 390px,
 * 2026-09-27): THE SCRIPT printed `Miami: 4+ 26%` under a rail on the same page
 * reading "opened at 26% — it's 6% now", and `Patrick Mahomes: 300+ 16%` a few
 * rows above `Passing Yards O/U 299.5 · Over 10%` — one question, two numbers,
 * while Kalshi and Polymarket both priced it 9.5% at that moment. 28 of the 210
 * marked rows sat 5+ points off their current price.
 *
 * This REVERSES the reasoning #4530 recorded below ("WHY NOT FALL BACK TO
 * `current`"). That argument's own evidence — the two fields differing by up to
 * 22.5 points on an unstarted event — is the stale opening price, not a reason
 * to print it. THE DIVERGENCE and WHAT HIT still measure from `pregame_mark`;
 * only THE SCRIPT's printed number moves.
 *
 * SCOPED to rows that carry a mark. A row with no mark keeps the em dash and the
 * fold (D102 / D111, and the #5240 / #5408 controls that pin it): whether a
 * folded row should print its live price is a separate question from this one,
 * and this change does not move a single row into or out of the fold.
 */
function scriptNumber(item: PropMark): number | null {
  if (item.pregame_mark == null) return null;
  return item.current ?? item.pregame_mark;
}

function scriptPairPercents(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
): Map<PropMark["key"], number> {
  const byKey = new Map<PropMark["key"], number>();
  for (const group of groups) {
    if (group.name == null) continue;
    const marked = group.items.filter((i) => scriptNumber(i) != null);
    if (marked.length !== 2) continue;
    const [a, b] = renderedOutcomeRowPercents(marked.map(scriptNumber));
    if (a == null || b == null) continue;
    byKey.set(marked[0].key, a);
    byKey.set(marked[1].key, b);
  }
  return byKey;
}

/**
 * #8230 — WHAT HIT prints one row per two-sided question; see `lib/gradedPropPair`.
 *
 * Decided per family, here, for the reason #5240's pair is: both legs must be in
 * hand. Only a family whose every leg renders WHAT HIT is eligible — a settled
 * window inside a live section (`item.settled`) counts, a live leg never does —
 * and a `pending_label` leg is an answer of its own, so its family is left whole.
 */
interface GradedPairs {
  drop: ReadonlySet<PropMark["key"]>;
  /** The survivor's printed pregame percent, when the mark is why it survived. */
  marks: ReadonlyMap<PropMark["key"], number>;
}

const EMPTY_GRADED_PAIRS: GradedPairs = { drop: new Set(), marks: new Map() };

function gradedPairs(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
  state: PropsState,
): GradedPairs {
  const drop = new Set<PropMark["key"]>();
  const marks = new Map<PropMark["key"], number>();
  for (const group of groups) {
    if (group.name == null) continue;
    const legs = group.items;
    if (legs.some((i) => i.pending_label?.trim())) continue;
    if (!legs.every((i) => (i.settled ? "graded" : state) === "graded")) continue;
    const decision = gradedPairDecision(legs);
    if (!decision) continue;
    drop.add(decision.drop);
    if (decision.showMark) {
      const keep = legs.find((i) => i.key === decision.keep)!;
      const other = legs.find((i) => i.key === decision.drop)!;
      // THE SCRIPT's pair rounding (#5240), which normalises a vig-carrying pair
      // (0.925 / 0.08 prints 92, not 93) — so the number graded after the game is
      // the number a reader saw before it.
      const [kept] = renderedOutcomeRowPercents([keep.pregame_mark, other.pregame_mark]);
      if (kept != null) marks.set(decision.keep, kept);
    }
  }
  return drop.size === 0 ? EMPTY_GRADED_PAIRS : { drop, marks };
}

/**
 * #5296 — the half #5240 could not take.
 *
 * #5240 fixed THE SCRIPT's pregame pair and said, in its own diff, why it stopped
 * there: `current` carries the identical defect, but THE DIVERGENCE prints a
 * LEVEL and a MOVE, and #2951's rule is that a printed delta is the difference of
 * the PRINTED levels. Re-rounding the pair without the badge would make the row
 * contradict itself one column to the right — the exact defect #2951 exists to
 * prevent. So the two have to be decided together or not at all.
 *
 * They are decided together here. One family, one pass, three answers that cannot
 * disagree because they come out of the same call:
 *
 *   - the two pregame levels     `renderedOutcomeRowPercents(marks)`
 *   - the two current levels     `renderedOutcomeRowPercents(currents)`
 *   - the two badges             `renderedDuelMovePoints(currents, marks)`
 *
 * `renderedDuelMovePoints` is not new and is not written for this: it is #2951's
 * own helper, already load-bearing in `lib/matchList.ts`, and it derives the delta
 * from the rendered pairs at BOTH ends — so an opening pair is rounded once too,
 * which matters because an opening pair is exactly as capable of summing to 101 as
 * a current one.
 *
 * GATED ON THE PAIR BEING A COMPLEMENT, deliberately, and this is the whole reason
 * the blast radius is the defect and nothing else. For a complement pair the
 * contract changes the levels (that IS the fix) and therefore MUST also own the
 * badge. For a non-complement two-leg family the contract returns the same two
 * independent roundings the rows print today — but `renderedDuelMovePoints` would
 * still re-derive its badge from those levels, which is a different number from
 * the raw rounding `signedDelta` applies to the difference, whenever the two
 * fractions straddle a boundary. (Spelled in prose deliberately: the inline
 * percent inventory guard, #3867, counts LINES matching that expression and does
 * not exempt comments, so writing it out here would have inflated a baseline that
 * is a promise about real call sites.) That would be #2951 reaching a population
 * this ship never measured, on
 * rows that are not summing to 101. Those rows keep today's arithmetic exactly.
 * (#2951's unapplied reach over non-complement rows is real and is filed, not
 * silently widened here.)
 *
 * The move also decides MOVED vs UNCHANGED for these rows, for the same reason the
 * badge does: `isUnchanged` is the raw rounding, so a pair whose printed levels
 * differ by a point while its raw movement rounds to zero would print `↑ 1` from
 * inside the drawer labelled "didn't move" — trading one self-contradiction for
 * another. A paired row is partitioned by the number it prints.
 *
 * Ranking (`absMovement`) is left on the raw value on purpose: it decides ORDER,
 * not a printed number, so it cannot contradict anything on the reader's screen.
 */
/**
 * #5408 widens this from three numbers to "the numbers this family HAS".
 *
 * `mark` and `move` are null TOGETHER or not at all — a family with no baseline
 * on either leg has no opening level to print and no move to claim, which is
 * already what `signedDelta` answers for such a row. They are two views of one
 * absence, never independently null, and the markless branch below is the only
 * thing that produces them.
 */
export type DivergencePair = {
  mark: number | null;
  current: number;
  move: number | null;
};

const EMPTY_DIVERGENCE_PAIRS: ReadonlyMap<PropMark["key"], DivergencePair> = new Map();

function divergencePairPercents(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
): Map<PropMark["key"], DivergencePair> {
  const byKey = new Map<PropMark["key"], DivergencePair>();
  for (const group of groups) {
    // Only NAMED families pair — #5240's reason, unchanged: the unnamed group is
    // the golf/combat concept page, where two rows standing together are two
    // different questions and pairing them would invent a complement.
    if (group.name == null) continue;

    // #5408 — the cohort #5240 and #5296 could not see.
    //
    // Both of them open by filtering for `pregame_mark != null`, because both
    // were written about the three numbers a BADGE relates. A family with no
    // baseline on either leg therefore never entered, each leg rounded on its
    // own, and the defect survived in the one cohort that shows it most plainly:
    // #5216 removed the `script pending` chip that used to sit between the label
    // and the price, so a reader now sees the two bare percentages side by side.
    // `/events/15309635` (Angels @ Nationals, 2026-09-11 22:50Z, 390px) printed
    // `CADE CAVALLI: STRIKEOUTS O/U 6.5` as `Over 57% / Under 44%` — `0.565` and
    // `0.435`, an exact complement on the wire, both legs on the `.5` boundary
    // `Math.round` takes upward. 7 of that page's 22 named families are markless.
    //
    // A markless pair needs only TWO numbers, which is why it is a branch and not
    // a loosened filter: there is no mark to print and no move to claim, so the
    // #2951 consumer that forced #5240 to stop short has nothing to consume here.
    // The pair is still decided once, by the family, in the same call.
    //
    // `every` and not `some`: a MIXED family — one leg with a baseline, one
    // without — falls through to the marked branch below, where `marked.length`
    // is 1 and it is skipped. That is deliberate. Pairing its two currents would
    // re-round the printed level of the leg that HAS a mark while its badge kept
    // deriving from the raw one, which is #2951's self-contradiction arriving by
    // the back door. A mixed family keeps today's arithmetic exactly.
    if (group.items.every((i) => i.pregame_mark == null)) {
      const priced = group.items.filter((i) => i.current != null);
      if (priced.length !== 2) continue;
      // NO `isComplementPair` GATE HERE, and the asymmetry with the marked
      // branch below is the point rather than an oversight.
      //
      // That branch needs one because it hands the family to
      // `renderedDuelMovePoints`, which OWNS THE BADGE: on a non-complement pair
      // the contract would re-derive a delta that the raw `signedDelta` does not
      // agree with, which is #2951 reaching a population #5296 never measured.
      // A markless family prints no badge, so the branch's only output is the two
      // levels — and for a non-complement pair `renderedOutcomeRowPercents`
      // already returns precisely the two independent roundings the rows print
      // today. A gate here could therefore never change a printed number.
      //
      // MEASURED, not reasoned: removing this gate leaves the suite green, and so
      // does removing it TOGETHER with the clause inside `renderedDuelPercents`
      // that subsumes it — because `renderedCardPercents` self-gates as well. A
      // line that survives its own compound mutation is not a defence, it is a
      // false promise to the next reader that the contract does not self-gate.
      const currentPct = renderedOutcomeRowPercents(priced.map((i) => i.current));
      // Atomic, for the marked branch's reason: a family sets BOTH legs or
      // neither, so a card cannot print one contract-rounded number beside one
      // independently-rounded one.
      if (currentPct.some((p) => p == null)) continue;
      for (const index of [0, 1]) {
        byKey.set(priced[index].key, {
          mark: null,
          current: currentPct[index] as number,
          move: null,
        });
      }
      continue;
    }

    const marked = group.items.filter((i) => i.pregame_mark != null && i.current != null);
    if (marked.length !== 2) continue;

    const currents = marked.map((i) => i.current);
    const marks = marked.map((i) => i.pregame_mark);
    // Both ends must be complements. A family whose marks complement but whose
    // live pair does not (one leg went stale) is not a pair this rule can speak
    // for at both ends, and half a decision is the contradiction we are removing.
    if (!isComplementPair(currents) || !isComplementPair(marks)) continue;

    const currentPct = renderedOutcomeRowPercents(currents);
    const markPct = renderedOutcomeRowPercents(marks);
    const moves = renderedDuelMovePoints(
      [currents[0], currents[1]],
      [marks[0], marks[1]],
    );
    // Atomic: a family sets BOTH legs or neither. Half a pair is how a card ends
    // up printing one contract-rounded number beside one independently-rounded
    // one, which is the defect wearing different clothes.
    if (currentPct.some((p) => p == null) || markPct.some((p) => p == null)) continue;
    if (moves.some((m) => m == null)) continue;
    for (const index of [0, 1]) {
      byKey.set(marked[index].key, {
        mark: markPct[index] as number,
        current: currentPct[index] as number,
        move: moves[index] as number,
      });
    }
  }
  return byKey;
}

/**
 * #1626 — THE DIVERGENCE prints one row per two-sided question.
 *
 * Alex, on the NYY–BOS Wild Card page (2026-09-29): "interesting idea, but
 * currently unreadable", "needs to be way more compact". Every O/U and Yes/No
 * family printed both legs — `SEAN BURKE: STRIKEOUTS O/U 10.5` as
 * `Under 90% → 92% ↑ 2` over `Over 10% → 8% ↓ 2` (CWS @ HOU, 2026-09-30, 390px)
 * — and when the two legs are a complement at both ends the second row is the
 * first one restated upside down.
 *
 * WHAT HIT already prints one leg per question (#8230), and this keeps the SAME
 * leg — `gradedPairDecision`, the pregame favourite (the live one for a
 * markless pair) — so the row a reader follows through the game is the row that
 * is graded at the end.
 *
 * Only where nothing is lost: both legs carry the family's paired numbers
 * (`divergencePairPercents`, which already refuses a marked pair that is not a
 * complement at both ends) and the live pair is a complement. A settled or
 * `pending_label` leg leaves its family whole, as #8230 does.
 */
const EMPTY_DROP: ReadonlySet<PropMark["key"]> = new Set();

function divergenceOneSide(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
  state: PropsState,
  pairs: ReadonlyMap<PropMark["key"], DivergencePair>,
): ReadonlySet<PropMark["key"]> {
  if (state !== "divergence") return EMPTY_DROP;
  const drop = new Set<PropMark["key"]>();
  for (const group of groups) {
    if (group.name == null) continue;
    const legs = group.items;
    if (legs.length !== 2) continue;
    if (legs.some((i) => i.settled || i.pending_label?.trim())) continue;
    if (!legs.every((i) => pairs.has(i.key))) continue;
    if (!isComplementPair(legs.map((i) => i.current))) continue;
    // A markless pair (#5408) has no pregame favourite; it keeps the live one.
    const decision = gradedPairDecision(
      legs.map((i) => ({ key: i.key, label: i.label, pregame_mark: i.pregame_mark ?? i.current })),
    );
    if (decision) drop.add(decision.drop);
  }
  return drop.size === 0 ? EMPTY_DROP : drop;
}

/**
 * #1626 slice 3 — THE SCRIPT prints one row per two-sided question too.
 *
 * Before kickoff the board is the same pair twice: `AARON RODGERS: PASSING
 * YARDS O/U 274.5` as `Under 89%` over `Over 11%` (Browns @ Steelers,
 * `/events/14780550`, 390px, 2026-10-01) — 48 such pairs on one page that is
 * 20,059px tall. When the two printed numbers are a complement, the second row
 * is `100 − first` and tells the reader nothing the first did not.
 *
 * The kept leg is the one the script favours by the number it PRINTS
 * (`scriptNumber`, #9131), which is the leg THE DIVERGENCE keeps once the
 * commence-time pin lands and the leg WHAT HIT grades at the end — one row per
 * question, followed through the whole game.
 *
 * Only where nothing is lost: both legs carry a printed number (a leg with no
 * mark folds, D102, and its family is left whole), the two numbers are a
 * complement, and no leg is settled or `pending_label`.
 */
function scriptOneSide(
  groups: ReadonlyArray<{ name: string | null; items: PropMark[] }>,
  state: PropsState,
): ReadonlySet<PropMark["key"]> {
  if (state !== "script") return EMPTY_DROP;
  const drop = new Set<PropMark["key"]>();
  for (const group of groups) {
    if (group.name == null) continue;
    const legs = group.items;
    if (legs.length !== 2) continue;
    if (legs.some((i) => i.settled || i.pending_label?.trim())) continue;
    const printed = legs.map(scriptNumber);
    if (!isComplementPair(printed)) continue;
    const decision = gradedPairDecision(
      legs.map((i, n) => ({ key: i.key, label: i.label, pregame_mark: printed[n] })),
    );
    if (decision) drop.add(decision.drop);
  }
  return drop.size === 0 ? EMPTY_DROP : drop;
}

/**
 * #1626 slice 4 — THE SCRIPT prints one row per player ladder.
 *
 * After slice 3 the pregame board still spent a row per RUNG: under PASSING
 * YARDS, `Aaron Rodgers: 150+` through `325+` was eight rows, DK Metcalf's
 * receiving yards ten (Browns @ Steelers, `/events/14780550`, 390px,
 * 2026-10-01, a page 16,864px tall). The rungs of one player's ladder are one
 * question — "how far does he get?" — asked at every threshold.
 *
 * So a family's `Name: N+` rungs for one subject, three or more of them, become
 * ONE row: the subject, the highest rung the script favours (its printed number
 * at 50% or above — "at least 200 yards, 58%"), and a disclosure holding every
 * rung in the normal row presentation. Collapsed, never dropped (gotcha #43).
 * A ladder the script favours at no rung shows its lowest rung — the likeliest.
 *
 * Only marked, unsettled, unpending rungs join a ladder; anything else stays
 * its own row exactly as before.
 *
 * Slice 6 — TWO RUNGS ARE A LADDER, AND A LONE RUNG BESIDE LADDERS WEARS THEIR
 * SHAPE. Slice 4 asked for three, so on the same page TOUCHDOWNS read
 * `Jaylen Warren: 1+ 49%` over `Jaylen Warren: 2+ 12%` while RECEIVING YARDS
 * read `Darnell Washington · 15+ · 56% · +4 more` a section above, and
 * `Blake Whiteheart: 15+` / `25+` sat as two `Name: N+` rows inside a list of
 * ladder rows (Browns @ Steelers, `/events/14780550`, 390px, 2026-10-01 22:55Z).
 * Two rungs are the same "how far does he get?" question, so they ladder too.
 * And once a family holds a ladder, its remaining single marked rungs print as
 * `subject · N+ · percent` with no disclosure, so one list does not speak in
 * two row shapes. A family with no ladder at all is untouched.
 */
const LADDER_RUNG = /^(.+?):\s*(\d+(?:\.\d+)?)\+$/;
const LADDER_MIN_RUNGS = 2;

export type ScriptLadder = {
  subject: string;
  rungs: PropMark[];
  headline: PropMark;
  threshold: string;
  /** Printed after the threshold: `+` for an `N+` ladder, nothing for an O/U line. */
  suffix?: string;
  /** #5240: the headline's pair-rounded percent, when it is one leg of a pair. */
  pairedPercent?: number;
};

export function scriptLadders(items: PropMark[]): Array<PropMark | ScriptLadder> {
  const bySubject = new Map<string, Array<{ item: PropMark; at: number; n: string }>>();
  for (const item of items) {
    if (item.settled || item.pending_label?.trim() || scriptNumber(item) == null) continue;
    const m = LADDER_RUNG.exec(item.label.trim());
    if (!m) continue;
    const rungs = bySubject.get(m[1]) ?? [];
    rungs.push({ item, at: Number(m[2]), n: m[2] });
    bySubject.set(m[1], rungs);
  }
  const ladderOf = new Map<PropMark["key"], ScriptLadder>();
  const lone: Array<[string, { item: PropMark; n: string }]> = [];
  for (const [subject, rungs] of bySubject) {
    if (rungs.length < LADDER_MIN_RUNGS) {
      lone.push([subject, rungs[0]]);
      continue;
    }
    const byThreshold = [...rungs].sort((a, b) => a.at - b.at);
    const favoured = byThreshold.filter((r) => (scriptNumber(r.item) ?? 0) >= 0.5);
    const pick = favoured.length > 0 ? favoured[favoured.length - 1] : byThreshold[0];
    const ladder = {
      subject,
      rungs: rungs.map((r) => r.item),
      headline: pick.item,
      threshold: pick.n,
    };
    for (const r of rungs) ladderOf.set(r.item.key, ladder);
  }
  if (ladderOf.size === 0) return items;
  for (const [subject, r] of lone) {
    ladderOf.set(r.item.key, { subject, rungs: [r.item], headline: r.item, threshold: r.n });
  }
  const out: Array<PropMark | ScriptLadder> = [];
  const placed = new Set<ScriptLadder>();
  for (const item of items) {
    const ladder = ladderOf.get(item.key);
    if (!ladder) out.push(item);
    else if (!placed.has(ladder)) {
      placed.add(ladder);
      out.push(ladder);
    }
  }
  return out;
}

/**
 * #1626 slice 5 — THE SCRIPT prints one row per player O/U ladder too.
 *
 * Slice 3 left one leg per Over/Under question, but a player with three lines
 * still got three families, each a header over one row: `MICHAEL PITTMAN JR.:
 * RECEIVING YARDS O/U 59.5 · Under 88%`, then `… O/U 69.5 · Under 91%`, then
 * `… O/U 79.5 · Under 93%` (Browns @ Steelers, `/events/14780550`, 390px,
 * 2026-10-01). The lines are one question — "how far does he get?" — asked at
 * every line, the same as slice 4's `N+` ladder.
 *
 * So a subject's O/U families on one statistic, two or more of them, become ONE
 * family (`… RECEIVING YARDS O/U`) holding ONE row: the headline line with the
 * leg slice 3 kept there, and a disclosure listing every line ("Under 59.5",
 * "Under 69.5", …). Collapsed, never dropped (gotcha #43). The headline is
 * picked by slice 4's rule read on the Over: the highest line the script gives
 * the Over at 50% or more, else the lowest line.
 *
 * A family joins only when it is down to a single marked, unsettled, unpending
 * `Over`/`Under` leg — a pair slice 3 left whole, or anything else, stays its
 * own family exactly as before.
 */
const OU_FAMILY = /^(.+?)\s+O\/U\s+(\d+(?:\.\d+)?)$/i;
const OU_SIDE = /^(over|under)$/i;
const OU_LADDER_MIN_LINES = 2;

export type ScriptFamilyGroup = PropFamilyGroup<PropMark> & { ladder?: ScriptLadder };

export function scriptOverUnderLadders(
  groups: ReadonlyArray<PropFamilyGroup<PropMark>>,
  pairPercents: ReadonlyMap<PropMark["key"], number> = EMPTY_PAIR_PERCENTS,
): ScriptFamilyGroup[] {
  type Line = { index: number; leg: PropMark; at: number; n: string; side: string };
  const byQuestion = new Map<string, Line[]>();
  groups.forEach((group, index) => {
    if (group.name == null || group.items.length !== 1) return;
    const leg = group.items[0];
    if (leg.settled || leg.pending_label?.trim() || scriptNumber(leg) == null) return;
    const side = leg.label.trim();
    if (!OU_SIDE.test(side)) return;
    const m = OU_FAMILY.exec(propFamilyName(leg.key) ?? "");
    if (!m) return;
    const lines = byQuestion.get(m[1]) ?? [];
    lines.push({ index, leg, at: Number(m[2]), n: m[2], side });
    byQuestion.set(m[1], lines);
  });
  const merged = new Map<number, ScriptFamilyGroup>();
  const absorbed = new Set<number>();
  for (const lines of byQuestion.values()) {
    if (lines.length < OU_LADDER_MIN_LINES) continue;
    const byLine = [...lines].sort((a, b) => a.at - b.at);
    const over = (l: Line) => {
      const p = scriptNumber(l.leg) ?? 0;
      return /^over$/i.test(l.side) ? p : 1 - p;
    };
    const favoured = byLine.filter((l) => over(l) >= 0.5);
    const pick = favoured.length > 0 ? favoured[favoured.length - 1] : byLine[0];
    const rungs = byLine.map((l) => ({ ...l.leg, label: `${l.side} ${l.n}` }));
    const first = Math.min(...lines.map((l) => l.index));
    const name = (groups[first].name ?? "").replace(/\s+\d+(?:\.\d+)?$/, "");
    merged.set(first, {
      name,
      items: rungs,
      ladder: {
        subject: pick.side,
        rungs,
        headline: rungs[byLine.indexOf(pick)],
        threshold: pick.n,
        suffix: "",
        pairedPercent: pairPercents.get(pick.leg.key),
      },
    });
    for (const l of lines) if (l.index !== first) absorbed.add(l.index);
  }
  if (merged.size === 0) return [...groups];
  return groups.flatMap((g, i) => (absorbed.has(i) ? [] : [merged.get(i) ?? g]));
}

/**
 * Absolute movement of a prop from its pregame mark to the current number, or
 * null when either endpoint is missing (a forward-only mark that can't yet
 * diverge). Used to rank THE DIVERGENCE biggest-mover-first.
 */
function absMovement(item: PropMark): number | null {
  if (item.pregame_mark == null || item.current == null) return null;
  return Math.abs(item.current - item.pregame_mark);
}

/**
 * THE DIVERGENCE ranking: biggest mover (|current − pregame_mark|) first. Rows
 * with no computable movement (missing mark or current) sink to the bottom,
 * keeping their original relative order (stable). Non-mutating — returns a copy.
 */
function rankByDivergence(items: PropMark[]): PropMark[] {
  return items
    .map((item, i) => ({ item, i, mv: absMovement(item) }))
    .sort((a, b) => {
      if (a.mv == null && b.mv == null) return a.i - b.i;
      if (a.mv == null) return 1;
      if (b.mv == null) return -1;
      if (b.mv !== a.mv) return b.mv - a.mv;
      return a.i - b.i;
    })
    .map((x) => x.item);
}

function signedDelta(from: number | null | undefined, to: number | null | undefined): string | null {
  if (from == null || to == null) return null;
  return signedMovePoints(Math.round((to - from) * 100));
}

/**
 * #5296: the same badge, from a move already expressed in WHOLE POINTS.
 *
 * Split out rather than reimplemented so a paired row and an unpaired one cannot
 * drift in wording or in the `±0` / `↑` / `↓` shapes the styling above branches
 * on — `signedDelta` is now this function plus its own rounding, which is the one
 * thing a paired row does differently.
 */
function signedMovePoints(points: number): string {
  if (points === 0) return "±0";
  return points > 0 ? `↑ ${points}` : `↓ ${Math.abs(points)}`;
}

/**
 * UX-P036 (K14): a row that has BOTH endpoints and rounds to zero movement —
 * the "84% → 84% ±0" row. On the measured live game these were 36 of 81 rows
 * (44%) in a section subtitled "how far the live number has moved".
 *
 * A row missing an endpoint is NOT unchanged — it renders an honest pending
 * chip and must stay in plain sight.
 */
function isUnchanged(item: PropMark): boolean {
  return printedMovePoints(item.pregame_mark, item.current) === 0;
}

/**
 * #8754 — the unpaired row's move, read off the two numbers it PRINTS.
 *
 * #5296 gave complement pairs #2951's rule (a printed delta is the difference
 * of the printed levels) and left every other row on the raw difference. Marks
 * sit on a half-point grid, so the two disagree exactly at `.5`: Indiana's
 * `2+ team receiving touchdowns` on `/events/15315945` (2026-09-26 00:40Z,
 * 390px) served `0.665 → 0.67` and printed `67% → 67% ↑ 1`: both levels round
 * up to 67, and so does the half-point raw move. Same row, `0.425 → 0.43`, for
 * `43% → 43% ↑ 1`. Reading the move off `renderedPercent` (the rule `pct`
 * prints with) makes a badge between two equal numbers unprintable, and the
 * same answer decides the "didn't move" drawer so the two cannot disagree.
 *
 * Null when either end is missing: no mark, no move to claim.
 */
function printedMovePoints(
  from: number | null | undefined,
  to: number | null | undefined,
): number | null {
  const a = renderedPercent(from);
  const b = renderedPercent(to);
  return a == null || b == null ? null : b - a;
}

/**
 * D102 / #4530 — THE SCRIPT's fold.
 *
 * Alex, 2026-09-09: "Untraded or vanished props go behind a collapsed toggle
 * ('Untraded props (3)') — present, openable, taking no real estate when
 * closed." Fable-5 ruled the option explicitly the same morning: D102 = D, a
 * collapsed section — not a tooltip, not a deletion.
 *
 * WHY THE LABEL IS NOT "Untraded props". Measured on the payload before this
 * was built (`/api/events/14780138/game-markets`, Seahawks–Patriots, 390px):
 * 89 of 298 script rows printed the chip `pregame mark pending`, and **all 89
 * carried a live `current` price**. Those props are traded; "Untraded" would be
 * a false statement about every one of them. What is actually missing is the
 * baseline: `_resolve_pregame_mark` (`routes/events.py`) prefers the pinned
 * commence-time mark and falls back to `opening_over_probability`, so a null
 * mark means neither a pin nor an opening price exists. "No opening price" is
 * that state in the reader's own words. Same ruled shape, true words.
 *
 * WHY NOT FALL BACK TO `current` — the fix this looked like from the outside.
 * On the 209 rows carrying both, on an event that had NOT started, the two
 * fields differ by a median of 4pts and by up to 22.5pts (George Holani 30+:
 * script 36.5%, current 59%). Printing the live price under a section that
 * says "What the market expects before the event" would fabricate the script.
 * (#8147 moved that sentence off the past tense; the argument is unchanged —
 * the heading promises the pregame baseline either way.)
 *
 * D111 (Alex, 2026-09-10 10:35am PT) OVERRULES THE WORDING, NOT THE REASONING.
 * The label is now "More props (N)". Everything above still holds and is why
 * this is a rename rather than a re-litigation of #4530: "More props" is
 * deliberately NEUTRAL — it claims nothing about whether the rows are traded or
 * priced, which is exactly what sank "Untraded props" (false: 89 of 89 folded
 * rows carried a live price) and what made "No opening price" accurate but
 * diagnostic. A reader is told there are more props and how many; the reason
 * they are folded is not their problem. The `current` fallback stays forbidden.
 *
 * #9131 (2026-09-27): a row that HAS a mark now prints its live price before
 * kickoff (`scriptNumber`, which answers the argument above). A row without one
 * still folds and still prints the em dash; this block's rule for it is untouched.
 */
const MORE_PROPS_LABEL = "More props";

/**
 * #8833 — WHAT HIT's bound.
 *
 * WHAT HIT used to list every graded row, grouped but uncollapsed. That was fine
 * at 25 props (#8230's page). On a finished MLB game carrying 1,051 props
 * (Astros @ Athletics, `/events/15318645`, 390px, 2026-09-26) it was 549 rows and
 * 43,828px, 89% of the page: about fifty screens of `Over 0.0 — miss` before the
 * footer. One family, the venue's `1+ … 5+` ladder for a single stat, held 90
 * rows by itself, so capping families alone would not bound it. Two caps are
 * needed:
 *   - a family prints its first WHAT_HIT_FAMILY_ROWS rows (payload order, which
 *     is the endpoint's prominence order). The rest fold inside the family.
 *   - the section prints its first WHAT_HIT_FAMILIES families. The rest fold
 *     behind one disclosure at the foot of the section.
 * The disclosure markup and the D111 wording are the same as THE SCRIPT's fold.
 * Nothing is dropped (gotcha #43, D102): each folded row is in the DOM behind a
 * `<details>` that states its count. A fold of one row is never drawn, because
 * it would take a line to hide a line. So a page under the caps (plus one)
 * renders exactly as it did before.
 */
const WHAT_HIT_FAMILIES = 6;
const WHAT_HIT_FAMILY_ROWS = 3;

/**
 * #1626 slice 8 — THE DIVERGENCE's per-family bound, the same shape as WHAT HIT's.
 *
 * Live Steelers @ Browns (`/events/14780550`, 390px, 2026-10-02 00:2xZ, Q1):
 * the moved rows alone were ~230, RUSHING YARDS 42 of them, and the page was
 * ~24,000px — the section that answers "what moved?" buried its own answer.
 * Rows are already ranked biggest mover first (`rankByDivergence`), so a family
 * prints its first DIVERGENCE_FAMILY_ROWS moved rows and the rest fold behind
 * THE SCRIPT's "More props (N)" disclosure, above the family's "N unchanged".
 * Nothing is dropped (gotcha #43); a fold of one row is never drawn.
 */
const DIVERGENCE_FAMILY_ROWS = 5;

/**
 * #9914 — THE DIVERGENCE's section-level fold for families that moved nothing.
 *
 * UX-P036 folds a family's unchanged rows inside that family, which leaves the
 * family header standing over its own "N unchanged" drawer whenever NONE of its
 * rows moved. On a live Wild Card game (PHI @ ATL, `/events/15321782`, 390px,
 * 2026-09-30 19:11Z) that was about 41 headers in a row, each carrying only
 * "▸ 2 unchanged": roughly 4,000px, five phone screens, of nothing before
 * Bigger Picture, and some were mixed in among the movers. The section's claim
 * is movement, so those families leave the list and go behind ONE disclosure at
 * its foot. Inside it, each renders with its header and rows, and none is
 * dropped (gotcha #43).
 *
 * Two or more, because one wholly unchanged family already costs one disclosure.
 * Moving it would change nothing but its position, so that page renders as before.
 */
const UNCHANGED_FAMILIES_FOLD = 2;
const UNCHANGED_PROPS_LABEL = "Unchanged props";

/**
 * The row prints no movement, read the way its badge is (#5296 / #5408). A
 * complement pair's own decision wins; any other row asks `isUnchanged`. A
 * markless pair (`move == null`) makes no claim, so it is never unchanged.
 * One definition for the family drawer and the section fold (#9914).
 */
function rowDidNotMove(
  item: PropMark,
  divergencePairs: ReadonlyMap<PropMark["key"], DivergencePair>,
): boolean {
  const pair = divergencePairs.get(item.key);
  return pair?.move != null ? pair.move === 0 : isUnchanged(item);
}

/**
 * A row with no pregame mark — THE SCRIPT's fold (D102 / D111). THE SCRIPT holds
 * no number for it (`scriptNumber` returns null), so it can say nothing about it.
 *
 * A `pending_label` row is NOT this: it carries a deliberate, plain-English,
 * family-level sentence ("Opens after Round 1" — L2-123 / #199) that is an
 * answer rather than a hole, and it stays in plain sight in every state.
 */
function hasNoPregameMark(item: PropMark): boolean {
  if (item.pending_label?.trim()) return false;
  return item.pregame_mark == null;
}

/**
 * Partition THE SCRIPT's rows into the ones that carry a mark and the ones
 * folded behind the disclosure. Any other state passes through untouched — only
 * THE SCRIPT promises a pregame number, so only THE SCRIPT has this hole.
 *
 * One function for both render paths (grouped families and the single unnamed
 * group the golf/combat concept pages build), so the two cannot drift into
 * different behaviour — notice 35's one-family rule applied to a disclosure.
 */
function partitionScript(
  items: PropMark[],
  state: PropsState,
): { listed: PropMark[]; folded: PropMark[] } {
  if (state !== "script") return { listed: items, folded: [] };
  return {
    listed: items.filter((i) => !hasNoPregameMark(i)),
    folded: items.filter(hasNoPregameMark),
  };
}

/** A card mark carries a shape-appropriate visual: a field or ladder with ≥2
 *  named outcomes and no pending state. Everything else renders as a row. */
function isCardMark(item: PropMark): boolean {
  if (item.pending_label?.trim()) return false;
  if (item.kind !== "field" && item.kind !== "ladder") return false;
  const outs = (item.outcomes ?? []).filter(
    (o) => o.name && typeof o.probability === "number",
  );
  return outs.length >= 2;
}

/** A binary mark with a live number renders the divergence-bar row. */
function isBinaryBarMark(item: PropMark): boolean {
  return (
    item.kind === "binary" && !item.pending_label?.trim() && item.current != null
  );
}

export default function PropsSection({
  items: servedItems,
  state,
  eventStatus,
  title = "Props",
  domain = null,
  matchup = null,
  supplemental = false,
}: PropsSectionProps) {
  if (!servedItems || servedItems.length === 0) return null;

  // #9148: "SEA Seahawks D/ST: 1+" reads "Seahawks D/ST: 1+", decided before
  // any family, pair or card rule reads a label so they all see one string.
  const items = servedItems.map((item) => {
    const label = propLabelDisplay(item.label);
    return label === item.label ? item : { ...item, label };
  });

  const activeState = state ?? deriveState(eventStatus);
  const baseMeta = STATE_META[activeState];
  // #1650: never claim "graded" over a list on which nothing is.
  const anyGraded = items.some((i) => i.graded_result != null);
  /**
   * #6129 — and when the blurb states it, the ROW has nothing left to add.
   *
   * This is the same boolean #1650 already computed to choose the blurb; naming
   * it is the whole change. `GRADED_BLURB_UNGRADED` says "No grades published
   * for these props." once, for the section, and every row underneath then
   * repeated the same fact in a 198px monospace chip — see `GradedValue`.
   */
  const blurbStatesNoGrades = activeState === "graded" && !anyGraded;
  // #10340: supplemental is a pregame presentation; any other state ignores it.
  const asSupplemental = supplemental && activeState === "script";
  const meta = asSupplemental
    ? SUPPLEMENTAL_SCRIPT_META
    : blurbStatesNoGrades
      ? { ...baseMeta, blurb: GRADED_BLURB_UNGRADED }
      : baseMeta;
  // L2-147 Item 2: the field cards name real competitors → give them headshots
  // for a person-field domain (golf today). Ladders ("Under 63.5") never do.
  const withAvatars = isPersonFieldDomain(domain);

  // Phase-aware deterministic prop ranking via `lib/eventPropRanking.ts`:
  // - script  (pregame): headline stat & star salience × competitive tension
  // - divergence (live): biggest live swing |current - pregame_mark|, fallback pregame score
  // - graded    (final): settled biggest story/upset first, unsettled separated below
  const phase: EventPropPhase =
    activeState === "divergence"
      ? "live"
      : activeState === "graded"
        ? "final"
        : "pregame";
  const ranked = rankEventProps(
    items,
    (item) => {
      const family = propFamilyName(item.key);
      const label =
        family && !item.label.toLowerCase().includes(family.toLowerCase())
          ? `${family}: ${item.label}`
          : item.label;
      return {
        label,
        current: item.current,
        pregame_mark: item.pregame_mark,
        graded_result: item.graded_result ?? null,
        settled: item.settled ?? null,
      };
    },
    { phase, scale: "01" },
  );
  const cards = ranked.filter(isCardMark);
  const rows = ranked.filter((item) => !isCardMark(item));

  // UX-P036 (K14): recover the prop family the backend encodes in the key and
  // drops from the label, so a row reading "Tommy White: 4+" sits under a header
  // that says 4+ WHAT. Marks whose key carries no family — the golf/combat
  // concept page builds them with a numeric market id — collapse to one unnamed
  // group and render through the ORIGINAL markup path below, unchanged.
  const groups = groupByPropFamily(rows, (item) => item.key, matchup);
  const grouped = !(groups.length === 1 && groups[0].name === null);

  // #5296: the same decision for THE DIVERGENCE, which needs three numbers rather
  // than one — see `divergencePairPercents`. Computed here for the same reason
  // #5240's is: once, where both legs are in hand, so the row, the badge and the
  // moved/unchanged partition all read one answer.
  const divergencePairs =
    activeState === "divergence" ? divergencePairPercents(groups) : EMPTY_DIVERGENCE_PAIRS;

  // #8230: a graded two-sided question keeps one leg. Decided on the whole
  // families; every per-family decision below still reads the full `groups`.
  // #1626: and so does a live one in THE DIVERGENCE — see `divergenceOneSide` —
  // and a pregame one in THE SCRIPT — see `scriptOneSide`.
  const graded = gradedPairs(groups, activeState);
  const oneSide =
    activeState === "script"
      ? scriptOneSide(groups, activeState)
      : divergenceOneSide(groups, activeState, divergencePairs);
  const oneSideGroups =
    graded.drop.size === 0 && oneSide.size === 0
      ? groups
      : groups.map((g) => ({
          ...g,
          items: g.items.filter((i) => !graded.drop.has(i.key) && !oneSide.has(i.key)),
        }));

  // #5240: decided ONCE for the whole family, here, where both legs are in hand.
  // The row is handed the finished number, not the pair — a row that had to find
  // its own sibling would be a second place this rule lives.
  const pairPercents =
    activeState === "script" ? scriptPairPercents(groups) : EMPTY_PAIR_PERCENTS;

  // #1626 slice 5: a player's O/U lines, each one leg after slice 3, become one
  // family with one row — see `scriptOverUnderLadders`.
  const shownGroups: ScriptFamilyGroup[] =
    activeState === "script"
      ? scriptOverUnderLadders(oneSideGroups, pairPercents)
      : oneSideGroups;

  // #5191: the same "decide it where the whole family is in hand" shape, for the
  // words rather than the numbers. State-independent — a rung restates its header
  // in THE SCRIPT, THE DIVERGENCE and WHAT HIT alike.
  const labelOverrides = grouped ? familyLabelOverrides(groups) : EMPTY_LABEL_OVERRIDES;

  // #8833: WHAT HIT's section-level bound. See WHAT_HIT_FAMILIES.
  const boundFamilies =
    activeState === "graded" && shownGroups.length > WHAT_HIT_FAMILIES + 1;
  // #9914: THE DIVERGENCE's families that moved nothing. See UNCHANGED_FAMILIES_FOLD.
  const stillCandidates =
    activeState === "divergence"
      ? shownGroups.filter(
          (g) => g.items.length > 0 && g.items.every((i) => rowDidNotMove(i, divergencePairs)),
        )
      : [];
  const stillGroups = stillCandidates.length >= UNCHANGED_FAMILIES_FOLD ? stillCandidates : [];
  const stillCount = stillGroups.reduce((n, g) => n + g.items.length, 0);
  const listedGroups =
    stillGroups.length > 0 ? shownGroups.filter((g) => !stillGroups.includes(g)) : shownGroups;

  const leadGroups = boundFamilies ? shownGroups.slice(0, WHAT_HIT_FAMILIES) : listedGroups;
  const restGroups = boundFamilies ? shownGroups.slice(WHAT_HIT_FAMILIES) : [];
  const restCount = restGroups.reduce((n, g) => n + g.items.length, 0);

  const renderRow = (item: PropMark) =>
    isBinaryBarMark(item) ? (
      <BinaryBarRow
        key={item.key}
        item={item}
        state={activeState}
        displayLabel={labelOverrides.get(item.key)}
        blurbStatesNoGrades={blurbStatesNoGrades}
      />
    ) : (
      <PropRow
        key={item.key}
        item={item}
        state={activeState}
        pairedPercent={pairPercents.get(item.key)}
        pairedDivergence={divergencePairs.get(item.key)}
        displayLabel={labelOverrides.get(item.key)}
        gradedMark={graded.marks.get(item.key)}
        blurbStatesNoGrades={blurbStatesNoGrades}
      />
    );

  return (
    <section id="props-script" className="bg-surface-card rounded-card shadow-card p-6">
      <div className="flex items-baseline gap-2.5 mb-1">
        <span className="text-[11px] font-bold uppercase tracking-[0.1em] text-text-primary">
          {meta.eyebrow}
        </span>
        {!asSupplemental && <span className="text-sm text-text-secondary">{title}</span>}
      </div>
      <p className="text-xs text-text-muted mb-4">{meta.blurb}</p>

      {rows.length > 0 &&
        (grouped ? (
          <div>
            <div className="space-y-4">
              {leadGroups.map((group, i) => (
                <PropFamilyBlock
                  // Index-qualified: #4866 strips per family, so two distinct
                  // families can now collapse to the same display name and a
                  // bare name would be a duplicate React key.
                  key={`${group.name ?? "unnamed"}-${i}`}
                  group={group}
                  state={activeState}
                  renderRow={renderRow}
                  divergencePairs={divergencePairs}
                />
              ))}
            </div>
            {restGroups.length > 0 && (
              <details className="mt-4">
                <summary className="cursor-pointer select-none py-1 text-[11px] text-text-muted">
                  {MORE_PROPS_LABEL} ({restCount})
                </summary>
                <div className="mt-3 space-y-4">
                  {restGroups.map((group, i) => (
                    <PropFamilyBlock
                      key={`${group.name ?? "unnamed"}-${i + leadGroups.length}`}
                      group={group}
                      state={activeState}
                      renderRow={renderRow}
                      divergencePairs={divergencePairs}
                    />
                  ))}
                </div>
              </details>
            )}
            {stillGroups.length > 0 && (
              <details className={leadGroups.length > 0 ? "mt-4" : ""}>
                <summary className="cursor-pointer select-none py-1 text-[11px] text-text-muted">
                  {UNCHANGED_PROPS_LABEL} ({stillCount})
                </summary>
                <div className="mt-3 space-y-4">
                  {stillGroups.map((group, i) => (
                    <PropFamilyBlock
                      key={`${group.name ?? "unnamed"}-still-${i}`}
                      group={group}
                      state={activeState}
                      renderRow={renderRow}
                      divergencePairs={divergencePairs}
                      insideUnchangedFold
                    />
                  ))}
                </div>
              </details>
            )}
          </div>
        ) : (
          (() => {
            // The single unnamed group (golf / combat concept pages, whose marks
            // are keyed by a numeric market id and carry no family). Same fold,
            // same helper — see partitionScript.
            const { listed, folded } = partitionScript(rows, activeState);
            return (
              <div>
                {listed.length > 0 && <div className="space-y-2">{listed.map(renderRow)}</div>}
                <ScriptFold
                  items={folded}
                  renderRow={renderRow}
                  className={listed.length > 0 ? "mt-1.5" : ""}
                />
              </div>
            );
          })()
        ))}

      {cards.length > 0 && (
        <div className={`grid gap-3 sm:grid-cols-2 ${rows.length > 0 ? "mt-4" : ""}`}>
          {cards.map((item) =>
            item.kind === "ladder" ? (
              <LadderPropCard key={item.key} item={item} />
            ) : (
              <FieldPropCard key={item.key} item={item} withAvatars={withAvatars} />
            ),
          )}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Family block (UX-P036 / K14) — one named prop family, and, in THE DIVERGENCE,
// the rows that did NOT move folded behind a disclosure that names its own count.
//
// Collapsed, never dropped (gotcha #43): the section's whole claim is that it
// shows movement, so a row with zero movement is noise in the list and evidence
// in the drawer. Every mark stays reachable, and the count is stated out loud.
// ---------------------------------------------------------------------------

function PropFamilyBlock({
  group,
  state,
  renderRow,
  divergencePairs = EMPTY_DIVERGENCE_PAIRS,
  insideUnchangedFold = false,
}: {
  group: ScriptFamilyGroup;
  state: PropsState;
  renderRow: (item: PropMark) => ReactNode;
  /** #9914: rendered inside THE DIVERGENCE's section-level "Unchanged props"
   *  disclosure. The family then lists its rows directly. */
  insideUnchangedFold?: boolean;
  /** #5296: the family's own decision, so the partition below splits rows by the
   *  badge they PRINT. Empty outside THE DIVERGENCE, and empty for any row that
   *  is not half of a complement pair — those keep the raw test. */
  divergencePairs?: ReadonlyMap<PropMark["key"], DivergencePair>;
}) {
  // Only THE DIVERGENCE has a notion of "didn't move". THE SCRIPT lists
  // everything, grouped but uncollapsed — except its own hole, the rows it has
  // no mark for, which fold (D102 / #4530). WHAT HIT prints a bounded head of
  // each family and folds the rest (#8833, WHAT_HIT_FAMILY_ROWS).
  // #9914: inside the section's "Unchanged props" fold, every row is unchanged
  // by construction, so a second drawer per family would hide what the reader
  // just opened.
  const collapsible = state === "divergence" && !insideUnchangedFold;
  const { listed, folded } = partitionScript(group.items, state);
  // #5296: a paired row is "unchanged" when the badge it prints is absent, not
  // when its raw movement rounds to zero. Those two answers differ whenever the
  // printed levels straddle a boundary the raw difference does not, and the row
  // would otherwise show `↑ 1` from inside the drawer that says it did not move.
  // #5408: `move === 0` and not `move == null`, spelled out because the type
  // now admits null. A markless pair makes no claim about movement, so it is
  // not evidence of "didn't move" and must stay in plain sight — which is also
  // what `isUnchanged` answers for it (a null mark is never unchanged). Encode
  // such a pair as `move: 0` and its live row would vanish into the drawer.
  const didNotMove = (item: PropMark) => rowDidNotMove(item, divergencePairs);
  const moved = collapsible ? listed.filter((i) => !didNotMove(i)) : listed;
  const unchanged = collapsible ? listed.filter(didNotMove) : [];
  // #8833: WHAT HIT's per-family bound. `moved` is the whole family outside THE
  // DIVERGENCE, and THE SCRIPT's fold is empty in WHAT HIT, so the overflow and
  // `folded` are never both non-empty.
  // Slice 8: THE DIVERGENCE takes the same bound, outside the unchanged fold.
  const familyRows = collapsible ? DIVERGENCE_FAMILY_ROWS : WHAT_HIT_FAMILY_ROWS;
  const boundRows =
    (state === "graded" || collapsible) && moved.length > familyRows + 1;
  const head = boundRows ? moved.slice(0, familyRows) : moved;
  const overflow = boundRows ? moved.slice(familyRows) : [];

  // #5241: when the fold takes the WHOLE family — the common case for a two-leg
  // O/U family with no baseline on either leg, 27 of 110 families across three
  // MLB pages — the header was left standing over nothing but the toggle. Two
  // lines to say what one can, and D102's own cost model is "taking no real
  // estate when closed". So the family name becomes the disclosure's own label
  // ("Ozzie Albies: Home Runs O/U 0.5 (2)") instead of a caption above it.
  // Nothing is dropped, nothing is promoted, and a family with any listed row
  // renders exactly as before.
  const foldIsWholeFamily =
    moved.length === 0 && unchanged.length === 0 && folded.length > 0;

  return (
    <div>
      {group.name && !foldIsWholeFamily && (
        <div className="text-[11px] font-semibold uppercase tracking-wide text-text-secondary mb-1">
          {group.name}
        </div>
      )}
      {head.length > 0 && (
        <div className="space-y-2">
          {state === "script" && group.ladder ? (
            <ScriptLadderRow ladder={group.ladder} renderRow={renderRow} />
          ) : state === "script"
            ? scriptLadders(head).map((entry) =>
                "rungs" in entry ? (
                  <ScriptLadderRow
                    key={`ladder-${entry.subject}`}
                    ladder={entry}
                    renderRow={renderRow}
                  />
                ) : (
                  renderRow(entry)
                ),
              )
            : head.map(renderRow)}
        </div>
      )}
      {/* Slice 8: the fold holds rows that MOVED, so it sits above the drawer
          of rows that did not. THE SCRIPT and WHAT HIT never have both. */}
      <ScriptFold
        items={overflow.length > 0 ? overflow : folded}
        renderRow={renderRow}
        className={moved.length > 0 ? "mt-1.5" : ""}
        familyName={foldIsWholeFamily ? group.name : null}
      />
      {unchanged.length > 0 && (
        <details className={moved.length > 0 ? "mt-1.5" : ""}>
          <summary className="cursor-pointer select-none py-1 text-[11px] text-text-muted">
            {unchanged.length} unchanged
          </summary>
          <div className="mt-1 space-y-2">{unchanged.map(renderRow)}</div>
        </details>
      )}
    </div>
  );
}

/**
 * The disclosure itself (D102 / #4530): closed it costs one row of height and
 * names its own count; open it shows every folded prop in the normal row
 * presentation. Collapsed, never dropped (gotcha #43) — the props stay reachable.
 *
 * The markup is the "N unchanged" disclosure's, deliberately: this file already
 * had one collapse pattern and notice 35 says a second problem of the same shape
 * does not get a second component.
 */
function ScriptFold({
  items,
  renderRow,
  className = "",
  familyName = null,
}: {
  items: PropMark[];
  renderRow: (item: PropMark) => ReactNode;
  className?: string;
  /** #5241: set only when the fold IS the whole family, so the family name is
   *  the disclosure's label rather than a header standing over it. Null keeps
   *  the neutral D111 wording for every partially-folded family. */
  familyName?: string | null;
}) {
  if (items.length === 0) return null;
  return (
    <details className={className}>
      <summary
        className={`cursor-pointer select-none py-1 text-[11px] ${
          familyName
            ? "font-semibold uppercase tracking-wide text-text-secondary"
            : "text-text-muted"
        }`}
      >
        {familyName ?? MORE_PROPS_LABEL} ({items.length})
      </summary>
      <div className="mt-1 space-y-2">{items.map(renderRow)}</div>
    </details>
  );
}

/**
 * #1626 slices 4/5: one player's ladder as one row — see `scriptLadders` and
 * `scriptOverUnderLadders`. The row
 * markup is `PropRow`'s, so the closed ladder reads like any other row; open, it
 * lists every rung through the section's own `renderRow`.
 */
function ScriptLadderRow({
  ladder,
  renderRow,
}: {
  ladder: ScriptLadder;
  renderRow: (item: PropMark) => ReactNode;
}) {
  const cells = (
    <>
      <span className="flex-1 min-w-0 text-sm text-text-primary line-clamp-2">
        {ladder.subject}
      </span>
      <span className="text-xs text-text-secondary tabular-nums shrink-0">
        {`${ladder.threshold}${ladder.suffix ?? "+"}`}
      </span>
      <ScriptValue item={ladder.headline} pairedPercent={ladder.pairedPercent} />
    </>
  );
  // Slice 7: the "+N more" slot is one fixed width on every row, and a lone rung
  // keeps it empty, so the percentages stand in one column. Sized to content it
  // put DK Metcalf's 30% ~55px right of Jaylen Warren's 48% in one TOUCHDOWNS
  // list (/events/14780550, 10/1), and "+10 more" vs "+8 more" nudged it too.
  const moreSlot = "w-14 shrink-0 text-[11px] text-text-muted tabular-nums";
  // Slice 6: a lone rung has nothing behind it, so it is a row, not a disclosure.
  if (ladder.rungs.length === 1) {
    return (
      <div
        data-testid="script-lone-rung"
        className="flex items-center gap-3 py-2 border-b border-surface-elevated last:border-0"
      >
        {cells}
        <span aria-hidden="true" data-script-more-slot="" className={moreSlot} />
      </div>
    );
  }
  return (
    <details className="border-b border-surface-elevated last:border-0">
      <summary className="flex items-center gap-3 py-2 cursor-pointer select-none">
        {cells}
        <span data-script-more-slot="" className={moreSlot}>
          +{ladder.rungs.length - 1} more
        </span>
      </summary>
      <div className="pl-3 pb-1 space-y-2">{ladder.rungs.map(renderRow)}</div>
    </details>
  );
}

// ---------------------------------------------------------------------------
// Rows — legacy contract, unchanged (game props + pending + no-price marks).
// ---------------------------------------------------------------------------

function PropRow({
  item,
  state,
  pairedPercent,
  pairedDivergence,
  displayLabel,
  gradedMark,
  blurbStatesNoGrades = false,
}: {
  item: PropMark;
  state: PropsState;
  /** #5240: this leg's whole percent, decided with its sibling. Absent for any
   *  row that is not half of a two-leg family — those round as they always did. */
  pairedPercent?: number;
  /** #5296: the same, for THE DIVERGENCE's three numbers — the two levels and the
   *  badge between them, decided together so they cannot contradict each other. */
  pairedDivergence?: DivergencePair;
  /** #5191: the label with the words its own header already says removed. Absent
   *  whenever the family rule refuses, and absence means "print `item.label`". */
  displayLabel?: string;
  /** #8230: this row is the surviving leg of a graded two-sided question, chosen
   *  because the script favoured it — the pregame percent that made it the pick. */
  gradedMark?: number;
  /** #6129: the section's own blurb already states that nothing here is graded,
   *  so `GradedValue` owes the reader no sentence. Defaults false — a row is only
   *  quiet when the thing it would have said is written above it. */
  blurbStatesNoGrades?: boolean;
}) {
  // L2-123 / #199: a family with no honest price renders one quiet pending label
  // ("Opens after Round N" / "No market yet") in every state — never a fabricated
  // number, never a crowned arbitrary leader, never blank.
  const pending = item.pending_label?.trim();
  // The Open 2026 p0: a mark that is individually settled (a completed round on a
  // still-live tournament) renders WHAT HIT even though the section is otherwise
  // live — settled-means-settled, no live odds for a concluded round.
  const rowState: PropsState = item.settled ? "graded" : state;
  return (
    <div className="flex items-center gap-3 py-2 border-b border-surface-elevated last:border-0">
      {/* #6798 — THE ROW'S OWN QUESTION IS THE CONTENT, so it is not the thing that yields.
          `line-clamp-2`, NEVER `truncate`: #6496/#4342's precedent on exactly this shape — a
          `min-w-0` text column squeezed by `shrink-0` siblings — and the two cannot be
          combined, because `truncate` sets `white-space: nowrap` and silently defeats the
          clamp. See `GamePlayCard.tsx`, where that is written out.

          MEASURED on `/events/14638444` (Bills 41 — Lions 31) at 390px, live bundle
          `06d4ceb5`, 2026-09-18: 379 rows, 324 graded, 55 withheld. The withheld rows carry
          `SETTLED_NO_GRADE_LABEL` at a `shrink-0` **198px**, which leaves this span **108px**
          against the 268px every graded row gets — so on that page the ONLY clipped labels
          were withheld ones, 8 of them, and the clip landed on the digits that tell them
          apart: `Jameson Williams: 3+ / 4+ / 9+` all read `Jameson Willia`. 13 distinct
          labels reached the reader as 9.

          WHY NOT DROP THE CHIP, which is what #6129 did. #6129's narrowing is right and is
          untouched: it fires only when the blurb already states it (`graded && !anyGraded`).
          Here the list is MIXED — the header claims grades — so the chip is the only place a
          reader learns this row was not graded, and #1650 forbids inventing a shorter second
          phrase for one backend state. Neither the chip nor the question may go, so the
          label wraps instead. The clamp bounds it at two lines, which every measured label
          fits with room; nothing on the page reaches the clamp. */}
      <span className="flex-1 min-w-0 text-sm text-text-primary line-clamp-2">
        {displayLabel ?? item.label}
      </span>
      {pending ? (
        <Pending note={pending} />
      ) : (
        <>
          {rowState === "script" && (
            <ScriptValue item={item} pairedPercent={pairedPercent} />
          )}
          {rowState === "divergence" && (
            <DivergenceValue item={item} paired={pairedDivergence} />
          )}
          {rowState === "graded" && (
            <>
              {gradedMark != null && (
                <span className="font-mono text-sm font-semibold text-text-primary tabular-nums shrink-0">
                  {gradedMark}%
                </span>
              )}
              <GradedValue item={item} blurbStatesNoGrades={blurbStatesNoGrades} />
            </>
          )}
        </>
      )}
    </div>
  );
}

/** Honest "pending" chip for a #195 field that hasn't shipped yet. */
function Pending({ note }: { note: string }) {
  return (
    <span className="font-mono text-[11px] text-text-muted tabular-nums shrink-0">{note}</span>
  );
}

/**
 * This file's ONE mark for a value slot with nothing true to put in it.
 *
 * Was a literal inside `ScriptValue` (D102 / #4530). #6129 gives `GradedValue`
 * the same slot for the same reason, and notice 35's rule — a second problem of
 * the same shape does not get a second component — applies to a second copy of
 * one span just as much. See `pct`: "no number" and "0%" are different
 * statements, and only one of them is a probability.
 */
function AbsentValue() {
  return (
    <span className="font-mono text-sm font-semibold text-text-muted tabular-nums shrink-0">
      —
    </span>
  );
}

function ScriptValue({
  item,
  pairedPercent,
}: {
  item: PropMark;
  pairedPercent?: number;
}) {
  const value = scriptNumber(item);
  if (value == null) {
    // #195 seam: no live price, and neither a pinned commence-time mark nor an
    // opening price (#9131: the live price is printed first — see `scriptNumber`).
    //
    // D102 / #4530: this used to print the chip `pregame mark pending` — grey
    // monospace on 89 of 298 rows of one NFL event page. "Pregame mark" is our
    // word for it, not a reader's, and notice 34 bans exactly that sentence on
    // a reader's screen. The row now reaches the screen only inside the fold,
    // whose summary states the reason ONCE for the whole group; repeating it per
    // row is the diagnostic prose the notice is about. The value slot gets this
    // file's existing mark for absent data — see `pct`, where "no number" and
    // "0%" are deliberately different statements.
    return <AbsentValue />;
  }
  return (
    <span className="font-mono text-sm font-semibold text-text-primary tabular-nums shrink-0">
      {/* #5240: the family's decision when this row is half of a pair, this
          row's own rounding when it is not. */}
      {pairedPercent != null ? `${pairedPercent}%` : pct(value)}
    </span>
  );
}

function DivergenceValue({
  item,
  paired,
}: {
  item: PropMark;
  paired?: DivergencePair;
}) {
  // #5296: when this row is half of a complement pair the family has already
  // decided all three numbers together, and the row prints what it was handed.
  // Otherwise every line below is exactly what it was.
  // #5408: `paired.move` is null exactly when the family had no baseline, and
  // `printedMovePoints` on a null mark is null too — so the markless row falls through
  // to the same "no badge" answer it already gave, and the marked row takes the
  // #5296 branch unchanged.
  // #8754: an unpaired row's badge is the difference of its printed levels too.
  const move = paired?.move != null ? paired.move : printedMovePoints(item.pregame_mark, item.current);
  const delta = move != null ? signedMovePoints(move) : null;
  const up = delta?.startsWith("↑");
  const flat = delta === "±0";
  return (
    <div className="flex items-center gap-2 shrink-0">
      {item.pregame_mark != null ? (
        <span className="font-mono text-[11px] text-text-muted tabular-nums">
          {/* #5408: keyed on the paired MARK rather than on `paired`, so a
              markless pair (whose `mark` is null by construction) can never
              reach the template and print `null%`. */}
          {paired?.mark != null ? `${paired.mark}%` : pct(item.pregame_mark)} →
        </span>
      ) : (
        // #5216: NOTHING, not `script pending`.
        //
        // "Script pending" is our word for a hole in our own data, and standing
        // notice 34 bans exactly that class of string from a reader's screen:
        // "if a number cannot be shown honestly, leave the space empty; do not
        // explain the emptiness". The row keeps the thing a reader came for —
        // its live price, one slot to the right — and simply has no arrow into
        // it. There is no delta either, because `printedMovePoints` on a null mark is
        // already null, so the row is complete and says only true things.
        //
        // THE DECISION IS #4530's, ONE FUNCTION UP, not a new one. `ScriptValue`
        // dropped the identical chip (`pregame mark pending`) for the identical
        // reason under D102. This is that ruling reaching the state it could not
        // reach then: THE SCRIPT folds a markless row away, and THE DIVERGENCE
        // cannot — an open window mid-game has a live price a reader wants, so
        // folding it would hide real information. #4530's own answer is wrong
        // here, which is why this is its own issue and not a wider grep.
        //
        // Newly worth doing because #5088 made it REACHABLE: measured on
        // `/api/events/15308050/game-markets`, all 64 window rows carry
        // `pregame_mark: null`, and until #5088 those rows only surfaced after
        // full time, by which point the section is `graded` and this branch
        // never ran. The ship put them on a LIVE page beside their settled
        // siblings, where the section state is `divergence` and it does.
        null
      )}
      <span className="font-mono text-sm font-semibold text-text-primary tabular-nums">
        {paired ? `${paired.current}%` : pct(item.current)}
      </span>
      {delta && (
        <span
          className={[
            "font-mono text-[11px] font-bold tabular-nums px-1.5 py-0.5 rounded-full",
            flat
              ? "text-text-muted"
              : up
                ? "text-accent-brand bg-accent-brand/15"
                : "text-accent-danger bg-accent-danger/15",
          ].join(" ")}
        >
          {delta}
        </span>
      )}
    </div>
  );
}

function GradedValue({
  item,
  blurbStatesNoGrades = false,
}: {
  item: PropMark;
  /** #6129: the section's blurb has already said it, once. */
  blurbStatesNoGrades?: boolean;
}) {
  if (item.graded_result == null) {
    /**
     * ── #6129 — 85 ROWS PAYING 198px EACH TO REPEAT THE HEADER'S OWN SENTENCE ──
     *
     * Measured on `/events/14637256` (Giants 28 — Cowboys 20, SNF) at 390px, in
     * the live DOM on 2026-09-14: the backend graded 0 of 85 player props, so the
     * blurb read `The pregame script. No grades published for these props.` and
     * then **85 of 85 rows** carried this chip, each **198px wide on a 390px
     * phone**. That left the label span **108px**, and:
     *
     *   · **77 of 85 labels (91%) were clipped**;
     *   · the 85 rows collapsed to **35 distinct visible strings** — ten rows
     *     reading `Malachi Fields:…`, nine `Jake Ferguson…`, seven `CeeDee
     *     Lamb:…` — with **63 rows sharing their visible text with a sibling**.
     *
     * Every one of these labels ends in the number that distinguishes it
     * (`Najee Harris: 10+` … `: 80+`), so the clip lands exactly on the only
     * part a reader needs. The section therefore said one thing 85 times and
     * its 85 questions zero times.
     *
     * D102 / #4530 already ruled this for the sibling branch one function up —
     * `pregame mark pending`, on 89 of 298 rows of an NFL page: *"the summary
     * states the reason ONCE for the whole group; repeating it per row is the
     * diagnostic prose the notice is about."* That ruling reaches this branch
     * unchanged; it was only ever applied to THE SCRIPT's half.
     *
     * NARROW, both directions (gotcha #43). The chip is dropped ONLY when the
     * blurb above it makes the statement — `activeState === "graded" &&
     * !anyGraded`, the same boolean #1650 computes to choose that blurb. On a
     * MIXED list the header claims grades, so an ungraded row is the only place
     * the reader can learn this one was not graded and the chip stays; the same
     * goes for a settled row inside a live section (`item.settled`), whose
     * section blurb is THE DIVERGENCE's and says nothing about grading.
     *
     * #1650's own fix is untouched: `SETTLED_NO_GRADE_LABEL` remains the single
     * phrase for this backend state wherever the phrase is still owed, still
     * imported from the module that decides it.
     */
    if (blurbStatesNoGrades) return <AbsentValue />;
    // #1650: this used to say "grading pending" while the Player Props card
    // above it said "Resolved · grading unavailable" about the SAME prop, under
    // a header asserting the list was graded. Those say opposite things to a
    // reader — one means "we are done and could not grade it", the other means
    // "wait, it is coming". One backend state now gets one phrase, imported
    // from the module that decides it rather than restated here.
    return <Pending note={SETTLED_NO_GRADE_LABEL} />;
  }
  const isHit = item.graded_result === "hit";
  const isPush = item.graded_result === "push";
  return (
    <span
      className={[
        "font-mono text-xs font-bold tabular-nums px-2 py-0.5 rounded-full shrink-0",
        isPush
          ? "text-text-muted bg-surface-elevated"
          : isHit
            ? "text-accent-brand bg-accent-brand/15"
            : "text-accent-danger bg-accent-danger/15",
      ].join(" ")}
    >
      {!isPush ? `${propVerdictMark(isHit)} ` : ""}
      {formatGradedLabel(item.graded_label, item.graded_result)}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Binary — the divergence bar. The pregame mark is a tick on the track, the
// current probability is the fill: the gap between them IS the divergence,
// visible without reading a number.
// ---------------------------------------------------------------------------

function BinaryBarRow({
  item,
  state,
  displayLabel,
  blurbStatesNoGrades = false,
}: {
  item: PropMark;
  state: PropsState;
  /** #5191, as PropRow. `question` still wins where a mark carries one — that row
   *  never printed its label, so the family rule has nothing to say about it. */
  displayLabel?: string;
  /** #6129, as PropRow. */
  blurbStatesNoGrades?: boolean;
}) {
  const cur = item.current;
  const mark = item.pregame_mark;
  const heat = probabilityHeat(cur);
  const fillPct = cur != null ? Math.max(2, Math.round(cur * 100)) : 0;
  const tickPct = mark != null ? Math.round(mark * 100) : null;
  return (
    <div className="py-2 border-b border-surface-elevated last:border-0">
      <div className="flex items-center gap-3">
        {/* #6798, as `PropRow` — this row renders the same `GradedValue`, so it carries the
            same 198px chip and the same 108px label, and it is the same defect by
            construction. The card-outcome name further down is deliberately NOT changed:
            it sits beside a shrinkable badge, not the chip, and no measured row clips. */}
        <span className="flex-1 min-w-0 text-sm text-text-primary line-clamp-2">
          {item.question ?? displayLabel ?? item.label}
        </span>
        {state === "graded" ? (
          <GradedValue item={item} blurbStatesNoGrades={blurbStatesNoGrades} />
        ) : (
          <DivergenceValue item={item} />
        )}
      </div>
      <div className="relative mt-1.5 h-2 rounded-full bg-surface-elevated overflow-hidden">
        <div
          className={`absolute inset-y-0 left-0 rounded-full ${heat.bar}`}
          style={{ width: `${fillPct}%` }}
        />
        {tickPct != null && (
          <div
            className="absolute inset-y-0 w-0.5 bg-text-muted"
            style={{ left: `${Math.min(99, Math.max(0, tickPct))}%` }}
            aria-hidden
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Field — a named top-3 mini-race. The question is the header; every number
// sits NEXT TO its name (the "probability with no name" bug class can't
// recur). The favorite carries the opening → current arc.
// ---------------------------------------------------------------------------

function FieldPropCard({
  item,
  withAvatars = false,
}: {
  item: PropMark;
  withAvatars?: boolean;
}) {
  const outs = (item.outcomes ?? []).filter(
    (o) => o.name && typeof o.probability === "number",
  );
  return (
    <div className="rounded-lg border border-surface-elevated p-3">
      <div className="text-xs font-semibold uppercase tracking-wide text-text-secondary mb-2">
        {item.question ?? item.label}
      </div>
      <div className="space-y-1.5">
        {outs.map((o, i) => {
          const heat = probabilityHeat(o.probability);
          const w = Math.max(2, Math.round((o.probability ?? 0) * 100));
          const delta =
            i === 0 ? signedDelta(o.opening_probability, o.probability) : null;
          const up = delta?.startsWith("↑");
          const flat = delta === "±0";
          return (
            <div key={`${o.name}-${i}`}>
              <div className="flex items-center gap-2">
                {withAvatars && o.name && isLikelyPersonName(o.name) && (
                  // L2-147 Item 2: golfer headshot (Wikipedia) next to the name —
                  // graceful initials fallback when no image resolves.
                  // UX-P032 (#1600): the domain gate alone let every prop OUTCOME
                  // through ("Over 16.5 games", "Adrian Mannarino -1.5 games"), so a
                  // tennis draw fired ~600 Wikipedia lookups that could never resolve.
                  <EntityImage type="wikipedia" name={o.name} size={20} />
                )}
                <span className="flex-1 min-w-0 text-sm text-text-primary truncate">
                  {o.name}
                </span>
                {delta && !flat && (
                  <span
                    className={[
                      "font-mono text-[10px] font-bold tabular-nums px-1 py-0.5 rounded-full",
                      up
                        ? "text-accent-brand bg-accent-brand/15"
                        : "text-accent-danger bg-accent-danger/15",
                    ].join(" ")}
                  >
                    {delta}
                  </span>
                )}
                <span
                  className={`font-mono text-sm font-semibold tabular-nums shrink-0 ${heat.text}`}
                >
                  {pct(o.probability)}
                </span>
              </div>
              <div className="mt-0.5 h-1.5 rounded-full bg-surface-elevated overflow-hidden">
                <div
                  className={`h-full rounded-full ${heat.bar}`}
                  style={{ width: `${w}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Ladder — the shared QuantityGroup heat ladder (same visual language as the
// Scoring & Records section): one question, its rungs, heat top-to-bottom.
// ---------------------------------------------------------------------------

/** First number in an outcome label ("Under 63.5" → 63.5, "2+ …" → 2) for the
 *  ladder's ascending sort. */
function rungValue(name: string): number | undefined {
  const m = name.match(/-?\d+(?:\.\d+)?/);
  return m ? Number(m[0]) : undefined;
}

function LadderPropCard({ item }: { item: PropMark }) {
  const rungs: QuantityRung[] = (item.outcomes ?? [])
    .filter((o) => o.name && typeof o.probability === "number")
    .map((o) => ({
      key: o.name as string,
      label: o.name as string,
      probability: o.probability,
      value: rungValue(o.name as string),
    }));
  return (
    <div className="rounded-lg border border-surface-elevated p-3">
      <div className="text-xs font-semibold uppercase tracking-wide text-text-secondary mb-1">
        {item.question ?? item.label}
      </div>
      <QuantityGroup bare rungs={rungs} wideLabels />
    </div>
  );
}
