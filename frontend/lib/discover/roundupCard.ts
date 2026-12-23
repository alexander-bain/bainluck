/**
 * #10357 — the round-up card's model ("NFL division front-runners").
 *
 * Design reference: Fable's R4 (FABLE-NFL-DIVISION-ROUNDUP-DESIGN-20261007-R4.md)
 * with Alex's Oct 6 rulings. Pure, so every rule below is pinned without a DOM:
 *
 * - Rows run HIGHEST PROBABILITY FIRST. The server already sends them that way;
 *   the card re-sorts anyway, because the order is a ruling, not a hint.
 * - Every row's number is the served blend, formatted by the product's own
 *   formatter (whole percent; 99.7% prints >99%).
 * - A round-up is all-or-nothing: one unreadable row and there is no card. A
 *   division that cannot be blended is a matching defect, not a card state.
 * - Age uses the product's rule unchanged (`lib/sourceAge`, futures cadence =
 *   six hours). Every row old → ONE mark on the footer (the oldest row's age);
 *   some rows old → a mark on each old row; none → no mark. An undatable row is
 *   not old (the product never calls a price it cannot date stale).
 */
import { probabilityParts, type ProbabilityParts } from "@/lib/probabilityDisplay";
import { verifiedFilmPosterUrl, type FilmPosterArt } from "@/lib/discover/filmPosterArt";
import { FUTURES_STALE_AFTER_MS, SOURCE_STALE_AFTER_MS, oldestSourceStamp, sourceIsStale } from "@/lib/sourceAge";
import type { FeedRoundupContract, SourceMark } from "@/lib/types";

/** Over this many characters the headline drops to its long size (R4). */
export const ROUNDUP_LONG_HEADLINE_CHARS = 44;
export const ROUNDUP_MIN_ROWS = 3;
export const ROUNDUP_MAX_ROWS = 5;

export interface RoundupSecondaryBarModel {
  marker: ProbabilityParts["marker"];
  digits: string;
  fill: number;
  primaryLabel: string;
  secondaryLabel: string;
}

/** #14704: a row whose market is over prints its result, in the result's colour. */
export interface RoundupSettledModel {
  result: string;
  tone: "positive" | "negative" | "neutral";
}

const SETTLED_POSITIVE = new Set(["yes", "won", "hit", "happened", "✓ happened"]);
const SETTLED_NEGATIVE = new Set(["no", "lost", "missed", "did not happen", "✗ did not happen"]);

/**
 * The served settlement on a round-up row, or null while the row is open. The
 * same rule the iPhone app's round-up reads (`DiscoverRoundupModels.swift`): the
 * server's own mark decides, never a price near 0 or 1, and a result with no
 * words says "Settled" instead of going back to the last chance.
 */
export function roundupSettled(mark: SourceMark | null | undefined): RoundupSettledModel | null {
  if (mark?.state !== "settled") return null;
  const result = text(mark.settled?.result) || "Settled";
  const key = result.toLowerCase();
  const tone = SETTLED_POSITIVE.has(key) ? "positive" : SETTLED_NEGATIVE.has(key) ? "negative" : "neutral";
  return { result, tone };
}

export interface RoundupRowModel {
  marketId: number;
  kind: "event" | "market";
  cadence: "live" | "futures";
  label: string;
  opponentLabel?: string | null;
  dateLabel?: string | null;
  /** The formatter's boundary marker when rounding would claim a boundary; else null. */
  marker: ProbabilityParts["marker"];
  digits: string;
  /** Bar fill as a share of the track, [0, 1]. */
  fill: number;
  /** Optional second bar for awards category rows (nominated % alongside wins %). */
  secondary?: RoundupSecondaryBarModel | null;
  observedAt: string | null;
  /** This row carries its own age mark (the "some rows old" state). */
  rowMark: boolean;
  /** Vetted TMDB poster art attached by server (#15079, #15083). */
  posterArt?: FilmPosterArt | null;
  /** #14704: the result, once this row's market is over. Null while it is open. */
  settled?: RoundupSettledModel | null;
}

export interface RoundupCardModel {
  kicker: string;
  title: string;
  subtitle?: string | null;
  tag: string | null;
  footer: string;
  countLine: string | null;
  longHeadline: boolean;
  presentation?: "rows" | "strip";
  order?: "probability" | "sequence";
  rows: RoundupRowModel[];
  cadence: "live" | "futures";
  /** The footer's age mark (the "every row old" state), or null. */
  cardMarkObservedAt: string | null;
}

export type RoundupRefusal =
  | "no_contract"
  | "no_title"
  | "no_kicker"
  | "no_footer"
  | "row_count"
  | "bad_row"
  | "duplicate_market";

const isPositiveInt = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v) && v > 0;
const text = (v: unknown): string => (typeof v === "string" ? v.trim() : "");

/** Shorten "Sat Nov 21" -> "Sat 21" so 3-box strip cards never truncate dates at 288 px (#13189). */
export function compactStripDateLabel(raw: string | null | undefined): string {
  const s = text(raw);
  if (!s) return "";
  const m = s.match(/^([A-Za-z]{3})\s+[A-Za-z]{3,9}\s+(\d{1,2})$/);
  if (m) return `${m[1]} ${m[2]}`;
  return s;
}

export function buildRoundupCardModel(
  title: string | null | undefined,
  contract: FeedRoundupContract | null | undefined,
  nowMs: number = Date.now(),
): { model: RoundupCardModel | null; refusal: RoundupRefusal | null } {
  if (!contract || typeof contract !== "object") return { model: null, refusal: "no_contract" };
  const headline = text(title);
  if (!headline) return { model: null, refusal: "no_title" };
  const kicker = text(contract.kicker);
  if (!kicker) return { model: null, refusal: "no_kicker" };
  const footer = text(contract.footer);
  if (!footer) return { model: null, refusal: "no_footer" };
  const served = Array.isArray(contract.rows) ? contract.rows : [];
  const upperKicker = kicker.toUpperCase();
  const isYardstickPair = upperKicker === "FOR SCALE";
  const isSequenceOrder =
    text(contract.order).toLowerCase() === "sequence";
  const isStripPresentation =
    text(contract.presentation).toLowerCase() === "strip";
  const isTwoRowPair =
    isYardstickPair || upperKicker.startsWith("HEAD TO HEAD");
  const isWeekEvents =
    upperKicker.endsWith("THIS WEEK") || upperKicker.endsWith("THIS WEEKEND");
  const isCompleteGroup = Boolean(contract.complete_group);
  const minRows = isTwoRowPair || isWeekEvents ? 2 : ROUNDUP_MIN_ROWS;
  const maxRows = isTwoRowPair ? 2 : isWeekEvents ? 4 : isCompleteGroup ? 8 : ROUNDUP_MAX_ROWS;
  if (served.length < minRows || served.length > maxRows) {
    return { model: null, refusal: "row_count" };
  }

  const seen = new Set<number>();
  const readable: {
    row: (typeof served)[number];
    rowId: number;
    kind: "event" | "market";
    cadence: "live" | "futures";
    label: string;
    index: number;
  }[] = [];
  for (const [index, row] of served.entries()) {
    const label = text(row?.label);
    const p = row?.probability;
    const hasMarket = row != null && row.market_id !== undefined && row.market_id !== null;
    const hasEvent = row != null && row.event_id !== undefined && row.event_id !== null;
    const hasOutcome = row != null && row.outcome_id !== undefined && row.outcome_id !== null;
    const baseId = hasMarket ? row.market_id : hasEvent ? row.event_id : undefined;
    const rowId = hasOutcome ? row.outcome_id : baseId;
    const hasSecondary =
      row != null &&
      row.secondary_probability !== undefined &&
      row.secondary_probability !== null;
    const sp = row?.secondary_probability;
    if (
      !row ||
      hasMarket === hasEvent ||
      (hasOutcome && !hasMarket) ||
      !isPositiveInt(baseId) ||
      !isPositiveInt(rowId) ||
      !label ||
      typeof p !== "number" ||
      !Number.isFinite(p) ||
      p < 0 ||
      p > 1 ||
      (hasSecondary &&
        (typeof sp !== "number" || !Number.isFinite(sp) || sp < 0 || sp > 1))
    ) {
      return { model: null, refusal: "bad_row" };
    }
    if (seen.has(rowId)) return { model: null, refusal: "duplicate_market" };
    seen.add(rowId);
    readable.push({
      row,
      rowId,
      kind: hasEvent ? "event" : "market",
      cadence: hasEvent ? "live" : "futures",
      label,
      index,
    });
  }

  // Highest first; a tie keeps the served order. Yardstick pairs ("FOR SCALE")
  // and subject_sequence ("NEXT 3 GAMES", order: "sequence") preserve their
  // served order so the rows match the headline and schedule sequence.
  if (!isYardstickPair && !isSequenceOrder) {
    readable.sort((a, b) => b.row.probability - a.row.probability || a.index - b.index);
  }

  const stamps = readable.map(({ row }) => (typeof row.observed_at === "string" ? row.observed_at : null));
  const stale = readable.map(({ cadence }, i) =>
    sourceIsStale(stamps[i], nowMs, cadence === "live" ? SOURCE_STALE_AFTER_MS : FUTURES_STALE_AFTER_MS),
  );
  // Age is about chances. A finished row has a result, not an old price, so the
  // "every row old" mark asks only the rows that are still open (#14704).
  const settledRows = readable.map(({ row }) => roundupSettled(row.source_mark));
  const openRows = readable.map((_, i) => i).filter((i) => settledRows[i] === null);
  const allOld = openRows.length > 0 && openRows.every((i) => stale[i]);
  const cardCadence: "live" | "futures" = readable.some((r) => r.cadence === "live") ? "live" : "futures";

  const rows: RoundupRowModel[] = readable.map(({ row, rowId, kind, cadence, label }, i) => {
    const settled = settledRows[i];
    const parts = probabilityParts(row.probability, {
      rendered: row.unfloored_percent ?? row.rendered_percent,
      open: settled === null,
    });
    let secondary: RoundupSecondaryBarModel | null = null;
    if (settled === null && typeof row.secondary_probability === "number") {
      const secParts = probabilityParts(row.secondary_probability, {
        rendered: row.secondary_unfloored_percent ?? row.secondary_rendered_percent,
        open: true,
      });
      secondary = {
        marker: secParts.marker,
        digits: secParts.digits,
        fill: row.secondary_probability,
        primaryLabel: text(row.primary_bar_label) || "Wins",
        secondaryLabel: text(row.secondary_bar_label) || "Nominated",
      };
    }
    const splitParts = label.includes(" · ") ? label.split(" · ", 2) : null;
    const opponentLabel = text(row.opponent_label) || (splitParts ? splitParts[0].trim() : null);
    const dateLabel = text(row.date_label) || (splitParts ? splitParts[1].trim() : null);
    const rawPosterArt = row.box_office_card?.art ?? row.art ?? null;
    const posterArt = verifiedFilmPosterUrl(rawPosterArt) ? rawPosterArt : null;
    return {
      marketId: rowId,
      kind,
      cadence,
      label,
      opponentLabel,
      dateLabel,
      marker: parts.marker,
      digits: parts.digits,
      fill: settled ? 0 : row.probability,
      secondary,
      observedAt: stamps[i],
      // A result does not get old, so it carries no age mark.
      rowMark: !settled && !allOld && stale[i],
      posterArt,
      settled,
    };
  });

  return {
    model: {
      kicker,
      title: headline,
      subtitle: text(contract.subtitle) || null,
      tag: text(contract.tag) || null,
      footer,
      countLine: text(contract.count_line) || null,
      longHeadline: headline.length > ROUNDUP_LONG_HEADLINE_CHARS,
      presentation: isStripPresentation ? "strip" : "rows",
      order: isSequenceOrder ? "sequence" : "probability",
      rows,
      cadence: cardCadence,
      cardMarkObservedAt: allOld ? oldestSourceStamp(openRows.map((i) => stamps[i])) : null,
    },
    refusal: null,
  };
}
