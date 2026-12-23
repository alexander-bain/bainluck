/**
 * THE PLAYOFF GRID — players × rounds, read from the server, computed nowhere.
 *
 * ═══ WHAT UX-P139 CHANGED, AND WHY IT IS A REWRITE ═══
 *
 * UX-P138's grid assembled itself HERE, in the browser, from three unrelated
 * payload sections: the match list for the next round, the curated props for
 * the middle, the board for the title. It refused to compute — that part was
 * right — but its coverage was whatever those three happened to contain, so
 * the middle was holes. Alex read a row with a quarter-final number, a title
 * number, and nothing between them, and named it correctly:
 *
 *     "GRID GAPS ARE A DEALBREAKER ... a blank cell, an improperly blended
 *     cell, or a cell populated from the WRONG future is a linkage defect — no
 *     excuse, no interpolation. The derived-value fallback is retired: a cell
 *     whose direct markets are not linked renders as an ALARM STATE naming the
 *     missing linkage ... The register carries per-player per-round market IDs
 *     from BOTH sources; the grid reads only the register."
 *
 * "The grid reads only the register" is not something a client can promise
 * while stitching three sections together, so the build moved to the server —
 * `backend/app/utils/tournament_grid.py`, which walks `register.reaches` and
 * nothing else. This module is now a TYPED READER plus the display rules, and
 * it holds no cell-resolution logic at all. That absence is the feature: there
 * is no code path here that could put a number in a cell.
 *
 * ═══ WHAT THIS FILE STILL DECIDES ═══
 *
 * How wide the grid is (it scrolls rather than dropping a column — ruling 5),
 * what each state looks like in words, and how the two evals are worded for a
 * reader. Nothing numeric.
 */

/** The five cell states. Mirrors `tournament_grid.py`; there is no sixth. */
export type GridCellState =
  | "live"
  | "stale"
  | "dark"
  | "settled"
  | "no_market"
  /** ALARM: the register pins a market for this cell and it did not price. */
  | "unlinked"
  /** ALARM: no cell registered for this player × round. Nobody censused it. */
  | "unregistered";

import { isMarked, liquidityReveal, readLiquidity } from "./liquidity";
import { probabilityCellText } from "./probabilityCellText";
import type { PlayerImage } from "./slate";

export interface GridCellSource {
  source: string;
  probability?: number | null;
  age_hours?: number | null;
  price_state?: string;
  market_external_id?: string | null;
  state?: string;
}

export interface GridCell {
  state: GridCellState;
  probability: number | null;
  probability_is_live: boolean;
  sources: GridCellSource[];
  source_count: number;
  observed_at: string | null;
  age_hours: number | null;
  blend_rule: string | null;
  divergent: boolean;
  /** What is wrong / what is absent, in words. Always set on a failure state. */
  note: string | null;
  /** When both sources were last asked about this cell. */
  censused_at: string | null;
  is_alarm: boolean;
  freshest_observed_at?: string | null;
  partially_unlinked?: boolean;
  /**
   * #4174. On a `settled` cell the DRAW decided, the round the player went out
   * in — so four dashes in a row can say "lost in the third round" instead of
   * looking like four holes.
   */
  settled_round?: string | null;
  /** UX-P157. How thin the market behind this cell is — see `lib/liquidity`. */
  liquidity?: string | null;
  liquidity_reasons?: string[] | null;
}

export interface GridColumn {
  key: string;
  /** "SF" — the header a phone can fit. */
  short_label: string;
  /** "To reach the semi-finals" — the sentence, for `title=` and sr-only. */
  long_label: string;
  kind: "reach" | "title";
  /** How many players the round admits — the sum check's denominator. */
  slots: number | null;
}

export interface GridRow {
  entityKey: string;
  displayName: string;
  seed: number | null;
  /** Register-pinned face + flag (Alex's ruling 8). Read, never resolved. */
  image: PlayerImage | null;
  rank: number | null;
  /** On the championship board, so the title column is answerable for them. */
  onBoard: boolean;
  cells: Record<string, GridCell>;
}

export interface GridColumnSum {
  key: string;
  short_label: string;
  sum: number;
  /**
   * The places in this round still to be WON — `slots` minus the players the
   * draw has already put there (#4174). It is what the open numbers in the
   * column have to add up to, and it is the target `columnSumSentence` names.
   */
  expected: number | null;
  /** How many places the round holds in total. `expected` before any were won. */
  slots?: number | null;
  ratio: number | null;
  priced_rows: number;
  /** Rows this column is over for: the draw settled them. */
  decided_rows?: number;
  /** Rows still in the draw here that nobody quotes. The honest half of `under`. */
  uncovered_rows?: number;
  total_rows: number;
  /** `settled`: every place is taken, so there is nothing left to check. */
  verdict: "pass" | "over" | "under" | "unchecked" | "settled";
}

export interface GridMonotonicityViolation {
  entity_key: string;
  display_name: string;
  earlier: string;
  later: string;
  earlier_probability: number;
  later_probability: number;
}

/** The server's shape, verbatim. */
export interface PlayoffGridPayload {
  draw: string;
  label: string;
  columns: GridColumn[];
  rows: {
    entity_key: string;
    display_name: string;
    seed: number | null;
    image?: PlayerImage | null;
    rank: number | null;
    on_board: boolean;
    cells: Record<string, GridCell>;
  }[];
  counts: Record<string, number>;
  total_cells: number;
  priced_cells: number;
  no_market_cells: number;
  alarm_cells: number;
  column_sums: GridColumnSum[];
  monotonicity_violations: GridMonotonicityViolation[];
}

export interface PlayoffGrid {
  draw: string;
  label: string;
  columns: GridColumn[];
  rows: GridRow[];
  counts: Record<string, number>;
  totalCells: number;
  pricedCells: number;
  noMarketCells: number;
  alarmCells: number;
  columnSums: GridColumnSum[];
  monotonicityViolations: GridMonotonicityViolation[];
}

/**
 * ALEX'S RULING 3, applied. "Priced to get there" is gambling vocabulary —
 * *priced* is a trading verb and *get there* is a bet's payoff condition. This
 * is the probability sentence for the same fact.
 */
export const GRID_SECTION_LABEL = "Chance of reaching";

/**
 * ═══ #7473: THE SAME SECTION, AFTER THE DRAW HAS BEEN WON ═══
 *
 * `GRID_SECTION_LABEL` was interpolated with no condition, so seven days after
 * the US Open final `/tournaments/us-open` still headed the grid **CHANCE OF
 * REACHING** over a table in which every cell on the first screen was a grey ✓
 * or a `—`. The page does settled well everywhere else — "This draw is done",
 * "Settled. Alexander Zverev won the title.", Won/Out on the board — and this
 * one string survived the draw being decided. A reader who scrolls that far is
 * told they are looking at a forecast and shown a record of what happened.
 *
 * Past tense, the reader's words, and the same question the ✓/— row answers:
 * a row of ticks across R16·QF·SF·F IS how far that player got.
 *
 * ⚠️ IT IS THE HEADING THAT IS WRONG, NOT THE TABLE. The grid is not 100%
 * settled — on the day this was filed 31 men's / 7 women's cells still carried
 * a number — so a change that claimed the table holds no probabilities would
 * be the same defect pointing the other way. Every one of those numeric cells
 * belongs to a row below the collapsed five (first at row 29), each is `stale`
 * or `dark` and each still prints its own number and its own explanation. This
 * changes four words above them and nothing about them. The page footer's
 * "Each probability combines…" is likewise CORRECT and untouched: the finished
 * match rows still print real pre-match percentages.
 *
 * The precedent is `PROPS_HEADING` / `PROPS_HEADING_DECIDED` in
 * `lib/matchDetail.ts` — one section, two names, `decided` the whole switch.
 */
export const GRID_SECTION_LABEL_DECIDED = "How far they got";

/**
 * Has this draw been won?
 *
 * Read off the GRID's own cells rather than taken as a prop, because the
 * heading is a claim about what is in this table and the table is the thing
 * that knows. The signal is the title column's winner: exactly one row per
 * draw carries a `settled` title cell noted `won` (`gridCellGlyph` prints its
 * ✓), and that row existing is what makes every `—` beside it a result instead
 * of a hole.
 *
 * ⚠️ NOT `columnSums`. A title column whose `verdict` is `settled` says the
 * same thing today, but that verdict is the sum-check's arithmetic — #4174's
 * subject, and a grid can be coherent or incoherent for reasons that have
 * nothing to do with whether anybody lifted the trophy. The winning cell is
 * the fact; the column sum is a check over it.
 *
 * ⚠️ AND NOT "every cell is settled". The men's draw was decided on 13
 * September and still carried 31 numbers a week later. A predicate that waited
 * for the last stale quote to fall off would have left the heading wrong for
 * exactly as long as the defect that is being fixed.
 *
 * `kind`, not the `"title"` key, so a grid that names its last column anything
 * else still answers. No title column (a league playoff grid that stops at the
 * final) ⇒ never decided, and the heading is unchanged — which is right: such
 * a grid has no cell that could say who won.
 */
export function gridIsDecided(grid: PlayoffGrid): boolean {
  const titleKeys = (grid.columns ?? [])
    .filter((column) => column.kind === "title")
    .map((column) => column.key);
  if (titleKeys.length === 0) return false;
  return (grid.rows ?? []).some((row) =>
    titleKeys.some((key) => {
      const cell = row.cells?.[key];
      return cell?.state === "settled" && cell.note === "won";
    })
  );
}

/**
 * How wide a numeric column is, and what a name needs beside it.
 *
 * Measured against the layout rather than chosen: `100%` in tabular figures
 * with breathing room needs 46px, and a real surname with a seed badge
 * ("Auger-Aliassime [11]") needs ~118px before it truncates.
 *
 * ═══ #4171: 46 WAS MEASURED FOR THE NUMBER ALONE, AND THE CELL STOPPED BEING
 * ═══ ONLY A NUMBER.
 *
 * UX-P157 later put `LiquidityMark` INSIDE the value track, on the number's own
 * line, and nobody re-took this measurement. Measured on production
 * 2026-09-08 at 390px (`artifacts-ux-1145/grid-fit-4171.mjs`, glyph Ranges, not
 * element boxes — a priced cell is `block w-full` so its rect IS the track and
 * a probe that reads element boxes reports 0 overflow on every row):
 *
 *     "100%" ink            39px
 *     gap-1                  4px
 *     LiquidityMark          8px
 *     ------------------------------
 *     content               51px   in a 46px track
 *
 * A `justify-end` flex whose content overflows spills off its START, so the
 * five extra pixels landed in the 6px column gutter to the LEFT and the number
 * came to rest **0.7px** from the neighbouring column's number: Alcaraz's row
 * printed `93%100%` as one run, and so did Shelton's and Tiafoe's — 3 of the 5
 * rows on screen. Zverev's did not, because his QF cell carries no mark; that
 * is the control, and it is why this reads as a data quirk rather than a layout
 * bug until you measure it.
 *
 * 54 fits the measured 51 with 3px of slack and flips no scroll verdict: a
 * three-column first-week grid is 326 ≤ 332 and still does not scroll, a
 * four-column one is 386 > 332 and still does, and the men's five-column draw
 * grows the scroll floor by 16px (436 → 452). Widening the track was chosen
 * over shrinking the number: the number is the one thing this page exists to
 * show, and the alternative that fits — 12px type with the gap halved — lands
 * on exactly 46 with zero slack.
 */
export const GRID_NAME_WIDTH_PX = 118;
export const GRID_COLUMN_WIDTH_PX = 54;

/**
 * The same two measurements taken again for a desktop window (UX-P145).
 *
 * Alex: the bracket looked "like we only made a mobile version", and it did,
 * because 118/46 are the widths a 390px phone can spare and nothing above ever
 * asked for different ones. In a 1024px+ window they are not thrifty, they are
 * wrong: a five-column table using 348 of 1100 available pixels reads as broken
 * rather than as compact, and it truncates "Auger-Aliassime" to buy space that
 * is already there.
 *
 * 236 is the widest real name plus a seed badge at the desktop type size with
 * nothing clipped; 84 fits "100%" in the larger tabular figures with the same
 * breathing room 46 gives the small ones. They are applied as CSS variables and
 * a `lg:` override rather than by measuring the viewport in JS — a hook would
 * make the first client render disagree with the server's and the capture rig
 * renders through `renderToStaticMarkup`, where no viewport exists at all.
 */
export const GRID_NAME_WIDTH_DESKTOP_PX = 236;
export const GRID_COLUMN_WIDTH_DESKTOP_PX = 84;

/**
 * THE TWO THINGS THE ROW IS ALSO MADE OF (#3072).
 *
 * A grid row is not only its tracks. `PlayoffGrid`'s header and every `<li>`
 * carry `gap-1.5` between tracks and `px-3.5` down each side, and both were
 * missing from `gridWidthPx` below — which is how a five-column men's draw came
 * to be declared a fit inside a box it overflows by 74px.
 *
 * These are the Tailwind classes' own values (`gap-1.5` = 0.375rem = 6px,
 * `px-3.5` = 0.875rem = 14px), so they are a transcription rather than a
 * judgement, and `playoffGrid.test.tsx` pins them against the component's class
 * string in the same way `GRID_SIZING` is pinned.
 */
export const GRID_GAP_PX = 6;
export const GRID_ROW_PADDING_PX = 14;

/**
 * ALEX'S RULING 5: "Wide rounds may scroll horizontally — sparingly, better
 * than excluding data."
 *
 * UX-P138 capped the grid at three reach columns and reported the drop. That
 * cap is what produced the defect in ruling 4 — the second-week grid "jumped
 * QF→title" because SF was the fourth column and did not fit. The ruling
 * overturns the trade: a column is never dropped, and a grid wider than the
 * viewport scrolls.
 *
 * `sparingly` is honoured by the arithmetic rather than by restraint — and the
 * arithmetic has to be RIGHT, which until #3072 it was not. See the correction
 * below `gridScrolls`.
 *
 * ═══ UX-P145: THIS IS A RULE ABOUT PHONES, AND IT SAYS SO NOW ═══
 *
 * Alex: "P138's horizontal-scroll ruling applies to mobile, not a 1400px
 * window." The `358` default is the 390px phone's content box and always was —
 * the ruling was verdicted on that capture. What was missing is that nothing
 * stopped it applying at 1400px too, where a five-column table has a thousand
 * spare pixels and scrolling it is absurd.
 *
 * The fix is not to weaken this function; it stays exactly as measured and its
 * verdict is still what the phone gets. Desktop simply never reaches the
 * question: `PlayoffGrid` sizes its columns with `minmax(var(--grid-col-w),
 * 1fr)`, so above `lg` the grid fills whatever width it is given and there is
 * nothing to scroll. Scroll survives where it was written for and expires where
 * it was not, with no second source of truth about widths.
 */
/**
 * The measured inner width of the grid card at a 390px phone viewport.
 *
 * Not derived from 390 by subtracting guesses — read off production with a
 * pinned viewport (see `gridScrolls`), because every previous attempt to derive
 * it lost a padding somewhere.
 */
export const GRID_CARD_CONTENT_PX = 332;

/**
 * ═══ #3072: BOTH SIDES OF THIS INEQUALITY WERE OPTIMISTIC, AND THE READER PAID
 * ═══ FOR IT WITH THE ONE COLUMN THE PAGE EXISTS TO SHOW.
 *
 * Measured on production, `/tournaments/us-open` → Bracket, pinned 390px
 * viewport (`isMobile: false` — with `isMobile: true` Chromium widens the layout
 * viewport to the content and the page reads clean, so that mode cannot see
 * this class of bug at all):
 *
 *     innerWidth                   390
 *     documentElement.scrollWidth  421     ← the PAGE scrolled sideways by 31px
 *     grid card   clientWidth      332     scrollWidth 392   overflow-x: hidden
 *     "Title" header, right edge   421     — outside its own card, and CLIPPED
 *
 * `overflow-x: hidden` clips without scrolling, so 60px of the men's grid was
 * not merely off-screen, it was UNREACHABLE: no swipe, no scrollbar. The column
 * lost was **Title** — the chance of winning the tournament.
 *
 * The verdict came out wrong because the model of a row was wrong on both sides:
 *
 * - `gridWidthPx` counted TRACKS ONLY. A row is `px-3.5` + track + `gap-1.5` +
 *   track + … so five columns need `118 + 5×46 + 5×6 + 2×14 = 406px`, not 348.
 * - the `358` content box was the phone's page width minus its own padding, but
 *   the grid sits inside a CARD inside that page: the measured client box is
 *   **332**.
 *
 * 406 > 332, so the men's five-column draw scrolls — and so does a four-column
 * one (`354 > 332`), which is the honest answer too: the old formula said a
 * four-column grid had 10px to spare when it was 22px over.
 *
 * ⚠️ RULING 5 IS NOT WEAKENED BY THIS, IT IS APPLIED. Alex ruled *"wide rounds
 * may scroll horizontally — sparingly, better than excluding data."* Clipping a
 * column is excluding data; it is the outcome the ruling forbids, arrived at by
 * arithmetic instead of by choice. "Sparingly" still binds: a three-column grid
 * (`302 ≤ 332`) — the tournament's first week — does not scroll.
 *
 * ⚠️ AND DESKTOP STILL NEVER ASKS. Above `lg` the value tracks are `1fr`, the
 * component sets `lg:overflow-x-visible` and retires the inline floor with
 * `lg:!min-w-0`, so nothing here reaches a wide window.
 */
export function gridScrolls(columnCount: number, contentWidthPx = GRID_CARD_CONTENT_PX): boolean {
  return gridWidthPx(columnCount) > contentWidthPx;
}

/** Everything a row occupies: side padding, the name track, the value tracks, and the gaps between them. */
export function gridWidthPx(columnCount: number): number {
  return (
    2 * GRID_ROW_PADDING_PX +
    GRID_NAME_WIDTH_PX +
    columnCount * GRID_COLUMN_WIDTH_PX +
    columnCount * GRID_GAP_PX
  );
}

/**
 * ═══ #3087: THE SCROLL END HAS TO BE A SNAP POINT, OR SNAPPING DOES NOTHING
 * ═══ ABOUT THE POSITION THE READER ACTUALLY SWIPES TO.
 *
 * `PlayoffGrid` snaps its scroller (`scroll-padding-left: 138px`, every value
 * cell a `snap-start` target), which puts the rest positions at multiples of one
 * column plus its gap: 0, 52, 104… A browser will ALWAYS also let the scroll
 * rest at the end of its content, snap point or not, and measured on production
 * with a real wheel gesture that is exactly where a swipe lands:
 *
 *     wheel +20  → scrollLeft   0    (snapped back)
 *     wheel +40  → scrollLeft  52    ✓ a snap point, whole columns
 *     wheel +70  → scrollLeft  74    ✗ the END — QF half under the name box
 *     wheel +120 → scrollLeft  74    ✗ same
 *
 * At 74 the men's grid printed `Carlos Alcaraz  5%  67%  62%  43%` with his real
 * QF number (75%) behind the frozen name. Snapping fixed every position but the
 * one a reader reaches by swiping as far as it goes.
 *
 * So the scroll floor rounds the OVERFLOW up to a whole number of column steps.
 * Five columns overflow a 332px card by 74; 74 rounds to 104; the floor becomes
 * 436 and the scroll range becomes 104 — which IS a snap point, so every resting
 * position shows whole columns and the last one leaves a small gutter instead of
 * half a number. Four columns overflow by 22, which rounds to 52 the same way.
 *
 * A grid that fits is untouched and returns its own width: there is no scroll,
 * no snapping, and nothing to round.
 *
 * ⚠️ THIS ONLY HOLDS IF THE EXTRA PIXELS STAY OUT OF THE TRACKS. The first
 * version of this shipped against value tracks that were `minmax(46px, 1fr)`,
 * and a `min-width` above the natural width is FREE SPACE, which the grid
 * algorithm hands to flexible tracks. Measured on production: the columns grew
 * 46 -> 52, the step grew 52 -> 58, and 104 stopped being a multiple of the
 * step — so the rounding fed the very thing it was meant to align, and a 6px
 * sliver of the hidden column survived beside the sticky name. The phone's
 * value tracks are therefore FIXED while the grid scrolls
 * (`GRID_COL_TRACK_FIXED` in `PlayoffGrid.tsx`); this function is only correct
 * beside that. A guard in `playoffGrid.test.tsx` pins the pair together.
 */
export function gridScrollFloorPx(
  columnCount: number,
  contentWidthPx = GRID_CARD_CONTENT_PX
): number {
  const width = gridWidthPx(columnCount);
  const overflow = width - contentWidthPx;
  if (overflow <= 0) return width;
  const step = GRID_COLUMN_WIDTH_PX + GRID_GAP_PX;
  return contentWidthPx + Math.ceil(overflow / step) * step;
}

/**
 * How many cells wear an illiquidity mark (UX-P157).
 *
 * Counted rather than assumed, and it is what gates the legend: a grid with no
 * marked cell must not print a key explaining a symbol that is not on screen —
 * the same rule the `no mkt` clause beside it already follows. It is also the
 * honest denominator for the report, because "the signal is live" and "the
 * signal fires on this draw" are two different claims.
 */
export function markedCellCount(grid: PlayoffGrid): number {
  let marked = 0;
  for (const row of grid.rows) {
    for (const cell of Object.values(row.cells ?? {})) {
      if (isMarked(readLiquidity(cell?.liquidity))) marked += 1;
    }
  }
  return marked;
}

/** The server payload, in this module's own casing. No logic, no defaults. */
export function readPlayoffGrid(payload: PlayoffGridPayload | null | undefined): PlayoffGrid | null {
  if (!payload) return null;
  return {
    draw: payload.draw,
    label: payload.label,
    columns: payload.columns ?? [],
    rows: (payload.rows ?? []).map((row) => ({
      entityKey: row.entity_key,
      displayName: row.display_name,
      seed: row.seed ?? null,
      image: row.image ?? null,
      rank: row.rank ?? null,
      onBoard: row.on_board !== false,
      cells: row.cells ?? {},
    })),
    counts: payload.counts ?? {},
    totalCells: payload.total_cells ?? 0,
    pricedCells: payload.priced_cells ?? 0,
    noMarketCells: payload.no_market_cells ?? 0,
    alarmCells: payload.alarm_cells ?? 0,
    columnSums: payload.column_sums ?? [],
    monotonicityViolations: payload.monotonicity_violations ?? [],
  };
}

/**
 * What a cell PRINTS, or `null` when it prints a word instead of a number.
 *
 * There is deliberately no "·" case any more. UX-P138 printed a middle dot for
 * a hole and explained it in a legend; a hole is now one of four named,
 * differently-styled states, each of which says what it is in the cell itself.
 */
export function formatGridCell(cell: GridCell): string | null {
  if (cell.probability === null || !Number.isFinite(cell.probability)) return null;
  // #7670: this was a bare `Math.round`, so it printed `100%` at a served
  // 0.9972 AND `0%` at the 0.0005 that seventeen clubs' championship cells
  // carried the same minute — an absolute claimed at both ends from a number
  // that stated neither. Shared with `TournamentProgressionTable.formatProb`,
  // which prints the same vocabulary for the same quantity.
  return probabilityCellText(cell.probability, true);
}

/**
 * The short word a non-numeric cell shows, or `""` when it shows nothing.
 *
 * ═══ #4171 item 2 / NOTICE 34: A `no_market` CELL NOW SHOWS NOTHING ═══
 *
 * It said `NO MKT`. Alex, on this exact page (2026-09-08 4:00pm PT): *"If a
 * number cannot be shown honestly, leave the space empty; do not explain the
 * emptiness in a paragraph."* An abbreviation of our own shop talk is that
 * paragraph compressed to six characters — the Khachanov row printed it four
 * times across five columns, which tells a reader nothing except that we have
 * a word for it.
 *
 * ⚠️ THIS OVERTURNS UX-P137's RULING 2, AND ONLY BECAUSE THE THING THAT RULING
 * RELIED ON NOW EXISTS. Its argument was that *"'no market' is a fact about the
 * world; a punctuation mark is a fact about the layout, and the reader could
 * not tell them apart"* — true when the cell was silent otherwise. Since
 * UX-P157 every cell carries `gridCellExplanation` on its own `title` and in an
 * `sr-only` span, so the fact about the world is still there, on the cell, for
 * anyone who asks it: *"Semi-final. Nobody is answering this question."* What
 * came off the screen is the jargon, not the answer.
 *
 * ⚠️ AND IT IS NOT THE `settled` DASH. A lost `settled` cell prints `—`, which
 * is a RESULT; reusing it here would say "this player is out" about a cell that
 * means "nobody quoted this". Empty and `—` are different states and stay so.
 *
 * `""`, not a space: the caller decides how an empty cell keeps its box (see
 * `Cell` in `PlayoffGrid.tsx`, which pads it to a line so the tooltip still has
 * something to hover).
 */
export function gridCellGlyph(cell: GridCell): string {
  switch (cell.state) {
    case "settled":
      // #4174: `reached` joins `won`. A player who is IN the semi-final is not
      // a player who lost, and the dash was saying the second thing about the
      // first — the same two-states-one-mark confusion the note above is
      // about, one row over.
      return cell.note === "won" || cell.note === "reached" ? "✓" : "—";
    case "no_market":
      return "";
    case "unlinked":
    case "unregistered":
      return "!";
    default:
      return "—";
  }
}

/**
 * The sentence behind the glyph, for `title=` and for screen readers.
 *
 * Since UX-P157 the illiquidity reveal is APPENDED here rather than living only
 * on the mark itself. A grid value track is 46px on a phone: the mark inside it
 * is eight pixels wide and is not a hover target anybody can reliably find, so
 * the cell's own tooltip — which covers the whole cell — has to carry the
 * answer too. Appended and not substituted: "0.8% to reach the quarter-final"
 * and "barely traded" are two different things the reader needs, and the
 * second one is only interesting because the first one is on screen.
 */
export function gridCellExplanation(cell: GridCell, columnLabel: string): string {
  const base = gridCellStateExplanation(cell, columnLabel);
  const reveal = liquidityReveal(
    { liquidity: cell.liquidity, liquidity_reasons: cell.liquidity_reasons },
    cell.observed_at
  );
  return reveal === null ? base : `${base} ${reveal}`;
}

/**
 * The round a player went out in, in words a reader uses (#4174).
 *
 * The register's keys and nothing else — an unknown key yields `null` and the
 * sentence stays short rather than printing `R64` at somebody.
 */
const EXIT_ROUND_WORDS: Record<string, string> = {
  qualifying: "in qualifying",
  R128: "in the first round",
  R64: "in the second round",
  R32: "in the third round",
  R16: "in the round of 16",
  QF: "in the quarter-finals",
  SF: "in the semi-finals",
  F: "in the final",
};

/**
 * What a `settled` cell says, for `title=` and for screen readers.
 *
 * Three kinds reach here and they mean different things: the market resolved
 * (the note is the venue's own terminal word), the DRAW decided it (#4174 —
 * `reached` or `out`), or the board handed over a non-live state. Only the
 * second knows where a player went out, and it says so when it does.
 */
function settledSentence(cell: GridCell): string {
  if (cell.note === "reached") return "Reached.";
  if (cell.note === "won") return "Won it.";
  if (cell.note === "out") {
    const where = cell.settled_round ? EXIT_ROUND_WORDS[cell.settled_round] : null;
    return where ? `Out ${where}.` : "Out of the tournament.";
  }
  return `Settled: ${cell.note ?? "decided"}.`;
}

/**
 * The exit round in the grid's own column vocabulary (#4793) — `R16`, `QF`,
 * `SF` are what the header prints, so the row's line reads in the same words.
 * The same keys as `EXIT_ROUND_WORDS` and nothing else.
 */
const EXIT_ROUND_SHORT: Record<string, string> = {
  qualifying: "Qualifying",
  R128: "R128",
  R64: "R64",
  R32: "R32",
  R16: "R16",
  QF: "QF",
  SF: "SF",
  F: "Final",
};

export interface GridRowExit {
  /** What the row prints under the name: `Out · R64`, or `Out` alone. */
  text: string;
  /** The same fact for a screen reader: `Out in the second round.` */
  spoken: string;
  /** The served round key, or `null` when the line names no round. */
  round: string | null;
}

/**
 * Where a player went out, for the line under their name (#4793).
 *
 * A player out in the first week used to be five dashes and nothing else — a
 * row that read as a loading failure while every one of its cells carried
 * `note: "out"` and the round. Read ONLY from the draw's own `out` cells: a
 * zero or missing probability is not an exit and never makes one. A round the
 * register has no words for, or cells that disagree on the round, print `Out`
 * without one rather than a guess.
 */
export function gridRowExit(row: GridRow): GridRowExit | null {
  const outs = Object.values(row.cells).filter(
    (cell) => cell?.state === "settled" && cell.note === "out"
  );
  if (outs.length === 0) return null;
  const rounds = new Set(outs.map((cell) => cell.settled_round ?? null));
  const round = rounds.size === 1 ? [...rounds][0] : null;
  const short = round ? EXIT_ROUND_SHORT[round] : undefined;
  if (!round || !short) return { text: "Out", spoken: "Out of the tournament.", round: null };
  return { text: `Out · ${short}`, spoken: `Out ${EXIT_ROUND_WORDS[round]}.`, round };
}

function gridCellStateExplanation(cell: GridCell, columnLabel: string): string {
  switch (cell.state) {
    case "live":
      // UX-P146: was "Live price." Alex's product-wide ruling on the noun.
      return `${columnLabel}. Live number.`;
    case "stale":
      return `${columnLabel}. Last seen ${formatAge(cell.age_hours)} ago.`;
    case "dark":
      return `${columnLabel}. No reading in over two days.`;
    case "settled":
      return `${columnLabel}. ${settledSentence(cell)}`;
    case "no_market":
      // UX-P145: the fallback said "Neither source prices this question" —
      // *prices* as a verb, and *source* is our word for the venues.
      // UX-P150, ruling 141: naming the venues instead was the wrong fix. What
      // the reader needs is that the QUESTION has no answer anywhere, which is
      // the same admission without our sourcing in it.
      return `${columnLabel}. ${cell.note ?? "No market is open for this round."}`;
    case "unlinked":
    case "unregistered":
      return `${columnLabel}. ${cell.note ?? "Market not linked."} This is a fault on our side.`;
    default:
      return columnLabel;
  }
}

export function formatAge(hours: number | null | undefined): string {
  if (hours === null || hours === undefined || !Number.isFinite(hours)) return "an unknown time";
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))}m`;
  if (hours < 48) return `${Math.round(hours)}h`;
  return `${Math.round(hours / 24)}d`;
}

/**
 * The sum check, in a sentence a reader can act on (Alex's ruling 4).
 *
 * "8 for QF, 4 for SF, 2 for F, 1 for title" is the arithmetic; this is what it
 * MEANS when it misses, and the two directions mean different things. Under is
 * usually coverage — the field is bigger than the market prices. Over is the
 * market disagreeing with arithmetic, which is a real property of thin binaries
 * and not something the page is entitled to correct.
 *
 * #4174: the target is the places STILL TO BE WON, not the round's full slot
 * count, because once a round has been played its places are taken and asking
 * what is left to add up to sixteen is asking yesterday's question. `slots`
 * travels beside it so the reduction is stated rather than assumed, and an
 * `under` counts only the players still in the draw who have no market — an
 * eliminated player is not a coverage hole.
 */
export function columnSumSentence(check: GridColumnSum): string {
  const target = check.expected ?? 0;
  const total = check.sum.toFixed(1);
  // "1 places" is the kind of thing a reader files under "nobody looked at
  // this", which is the opposite of what a check is for.
  const places = `${target} place${target === 1 ? "" : "s"}`;
  const uncovered = check.uncovered_rows ?? check.total_rows - check.priced_rows;
  switch (check.verdict) {
    case "settled":
      return `${check.short_label} is decided — every place has been won.`;
    case "pass":
      return `${check.short_label} adds to ${total} against ${places} still to be won — as it should.`;
    case "under":
      return `${check.short_label} adds to ${total}, under the ${places} still to be won: ${uncovered} ${
        uncovered === 1 ? "player has" : "players have"
      } no market for it.`;
    case "over":
      return `${check.short_label} adds to ${total} against ${places} still to be won. The market is giving out more chances than can happen; we show what it quotes rather than scaling it down.`;
    default:
      return `${check.short_label} has no numbers to check yet.`;
  }
}

export function gridEvalVerdict(grid: PlayoffGrid): "green" | "red" {
  // ALARMS ARE RED, and nothing else is. A column that does not sum and a
  // monotonicity break are the MARKET's incoherence, reported; an alarm is
  // OURS, and Alex's amendment says so in as many words.
  return grid.alarmCells > 0 ? "red" : "green";
}
