/**
 * #16554: who finishes #1, #2 and #3 on one list: a chart, a week of shows, a model leaderboard, a
 * division.
 *
 * Each place is a market of its own, so the table puts several markets side by side. It is drawn
 * only from a complete board. When a place, the favorite for #1 or a number is missing, or the
 * numbers cannot all be true, there is no table, and the surface keeps the card that it has for #1.
 *
 * It does not say how many contenders there are. That would be a claim about chances that it never
 * sees: "6 of 8" is false when the other two cannot have what is missing from the table.
 */

import type { ReactNode } from "react";

import { formatProbabilityPercent } from "@/lib/probabilityDisplay";
import { renderedPercent } from "@/lib/renderedPercent";

/** A chance, and the whole percent that the server sends for it. */
export interface RankChance {
  probability: number;
  renderedPercent?: number | null;
}

/** One place on the list. */
export interface RankPlace {
  /** 1 for #1, 2 for #2, 3 for #3. */
  place: number;
  /** The list's own period, in a reader's words: "This week", "End of January". One table has one period. */
  period: string;
  /** The market about this place. */
  marketId: number | string;
  /**
   * The highest chance that anybody has of this place, in the table or not. In the table it is that
   * row's own. When two are level, it is the one whose page reads higher.
   */
  highest: RankChance | null;
  /** Everybody's chances of this place together, also of those who are not in the table. */
  total?: number;
}

export interface RankRow {
  name: string;
  /** A second line that tells two apart: the artist, the lab, the record. */
  detail?: string;
  /** A verified logo, cover or portrait, drawn by the surface. */
  art?: ReactNode;
  /** The chance of each place, in the order of `places`. */
  chances: (RankChance | null)[];
}

export interface RankBoard {
  title: string;
  /** What a row is: "Song", "Show", "Model", "Team". */
  subject: string;
  places: RankPlace[];
  rows: RankRow[];
  /** The most that one contender who is not in the table has over all places together. */
  mostOutside?: number;
}

export interface RankTable {
  title: string;
  subject: string;
  period: string;
  columns: { label: string; marketId: number | string }[];
  rows: {
    key: string;
    name: string;
    detail?: string;
    art?: ReactNode;
    cells: { label: string; percent: number; leads: boolean }[];
  }[];
  /** The places whose highest chance belongs to somebody who is not in the table. */
  elsewhere: { label: string; highest: string }[];
}

/** What keeps a board from being a table. */
export type RankBoardGap = "places" | "period" | "contenders" | "chance" | "decided" | "favorite" | "total";

/** Chances are read and rounded one market at a time, so a total may be two points over. */
const MOST_IN_TOTAL = 1.02 + 1e-9;

const isChance = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;

const total = (chances: number[]) => chances.reduce((sum, chance) => sum + chance, 0);

const rowKey = (row: RankRow) => [row.name, row.detail ?? ""].map((part) => part.trim().toLowerCase()).join(" · ");

/** An open place never reads 0% or 100%. */
const percentLabel = ({ probability, renderedPercent: sent }: RankChance) =>
  formatProbabilityPercent(Math.max(probability, Number.MIN_VALUE), { rendered: sent });

/** The whole percent behind that label, to tell which one reads highest. */
const wholePercent = ({ probability, renderedPercent: sent }: RankChance) => sent ?? renderedPercent(probability) ?? 0;

/** The chances of a complete board, one place at a time, and whether its leader is outside the table. */
const byPlace = ({ places, rows }: RankBoard) =>
  places.map((place, i) => {
    const highest = place.highest as RankChance;
    const chances = rows.map((row) => row.chances[i] as RankChance);
    const isLeader = (chance: RankChance) =>
      chance.probability >= highest.probability &&
      (highest.renderedPercent == null || wholePercent(chance) >= highest.renderedPercent);
    return { highest, chances, outside: !chances.some(isLeader) };
  });

/** The first reason why this board can't be a table, or null when it can. */
export function rankBoardGap(board: RankBoard): RankBoardGap | null {
  const { places, rows } = board;
  // #1 alone has a card of its own, and #2 or #3 never stands without the places above it.
  if (places.length < 2 || places.length > 3 || places.some(({ place }, i) => place !== i + 1)) return "places";
  if (places.some(({ period }) => period !== places[0].period)) return "period";
  if (rows.length < 2 || new Set(rows.map(rowKey)).size < rows.length) return "contenders";

  const chances = rows.map((row) => row.chances.map((chance) => chance?.probability)) as number[][];
  const highest = places.map((place) => place.highest?.probability) as number[];
  if (chances.some((row) => row.length !== places.length)) return "chance";
  if (![...chances.flat(), ...highest].every(isChance)) return "chance";
  // Somebody takes each place, so a highest chance of 0 is a number that nobody sent.
  if (highest.includes(0)) return "chance";

  // A place that somebody has already won is a result. It has its own words, not 100%.
  if ([...chances.flat(), ...highest].includes(1)) return "decided";
  const columns = byPlace(board);
  if (columns[0].outside) return "favorite";
  // A place goes to one contender, and a contender takes one place. Somebody outside the table who
  // leads a place has a part of it too.
  const inOnePlace = columns.map(({ outside }, i) => total(chances.map((row) => row[i])) + (outside ? highest[i] : 0));
  // The rows are only a part of the list, so a sender that knows the rest sends its totals too.
  const sent = [board.mostOutside ?? 0, ...places.map((place) => place.total ?? 0)];
  if ([...inOnePlace, ...chances.map(total), ...sent].some((sum) => sum > MOST_IN_TOTAL)) return "total";
  return null;
}

/** What the table says, or null when the board is not complete. */
export function rankTable(board: RankBoard): RankTable | null {
  if (rankBoardGap(board)) return null;
  const { title, subject, places } = board;
  const rows = board.rows
    .map((row) => ({ ...row, chances: row.chances as RankChance[] }))
    .sort(({ chances: [a] }, { chances: [b] }) => b.probability - a.probability || wholePercent(b) - wholePercent(a));

  // The highest number that a reader sees in each column, or null when somebody outside the table reads higher.
  const columns = byPlace(board).map(({ highest, chances, outside }) => {
    const inTable = Math.max(...chances.map(wholePercent));
    return { highest, reads: outside && wholePercent(highest) > inTable ? null : inTable };
  });

  return {
    title,
    subject,
    period: places[0].period,
    columns: places.map(({ place, marketId }) => ({ label: `#${place}`, marketId })),
    rows: rows.map((row) => ({
      key: rowKey(row),
      name: row.name,
      detail: row.detail,
      art: row.art,
      cells: row.chances.map((chance, i) => ({
        label: percentLabel(chance),
        percent: chance.probability * 100,
        leads: wholePercent(chance) === columns[i].reads,
      })),
    })),
    elsewhere: columns.flatMap(({ highest, reads }, i) =>
      reads === null ? [{ label: `#${places[i].place}`, highest: percentLabel(highest) }] : [],
    ),
  };
}
