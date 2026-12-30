/**
 * #16554: who finishes #1, #2 and #3 on one list: a chart, a week of shows, a model leaderboard, a
 * division.
 *
 * Each place is a market of its own, so the table puts several markets side by side. It is drawn
 * only from a complete board. When a place, a contender or a number is missing, or the numbers do
 * not fit together, there is no table, and the surface keeps the card that it has for #1.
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
  /** The highest chance that anybody has of this place, in the table or not. */
  highest: number;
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
  /** How many contenders the list has, in the table or not. Leave it out when "Other" stands for some of them. */
  contenders?: number;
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
  /** How much of the list the table shows. */
  shown: string;
}

/** What keeps a board from being a table. */
export type RankBoardGap = "places" | "period" | "contenders" | "chance" | "decided" | "favorite" | "total";

/** Chances are read and rounded one market at a time, so a total may be two points off. */
const MOST_IN_TOTAL = 1.02 + 1e-9;
const LEAST_IN_TOTAL = 0.98 - 1e-9;
/** Two readings of one chance may differ in the last digit that was kept. */
const SAME_CHANCE = 0.0005;

const isChance = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;

const total = (chances: number[]) => chances.reduce((sum, chance) => sum + chance, 0);

const rowKey = (row: RankRow) => [row.name, row.detail ?? ""].map((part) => part.trim().toLowerCase()).join(" · ");

/** The highest chance of each place when somebody outside the table has it, and else null. */
const highestOutside = (places: RankPlace[], chances: number[][]) =>
  places.map(({ highest }, i) => (Math.max(...chances.map((row) => row[i])) > highest - SAME_CHANCE ? null : highest));

/** The first reason why this board can't be a table, or null when it can. */
export function rankBoardGap({ places, rows, contenders }: RankBoard): RankBoardGap | null {
  // #1 alone has a card of its own, and #2 or #3 never stands without the places above it.
  if (places.length < 2 || places.length > 3 || places.some(({ place }, i) => place !== i + 1)) return "places";
  if (places.some(({ period }) => period !== places[0].period)) return "period";
  if (rows.length < 2 || (contenders != null && contenders < rows.length)) return "contenders";
  if (new Set(rows.map(rowKey)).size < rows.length) return "contenders";

  const grid = rows.map((row) => row.chances.map((chance) => chance?.probability));
  if (grid.some((chances) => chances.length !== places.length)) return "chance";
  if (![...grid.flat(), ...places.map(({ highest }) => highest)].every(isChance)) return "chance";
  const chances = grid as number[][];

  // A place that somebody has already won is a result. It has its own words, not 100%.
  if ([...chances.flat(), ...places.map(({ highest }) => highest)].some((chance) => chance === 1)) return "decided";
  const outside = highestOutside(places, chances);
  if (outside[0] !== null) return "favorite";
  // A place goes to one contender, and a contender takes one place. Somebody outside the table who
  // leads a place has a part of it too.
  const inTable = places.map((_, i) => total(chances.map((row) => row[i])));
  const known = inTable.map((sum, i) => sum + (outside[i] ?? 0));
  if ([...known, ...chances.map(total)].some((sum) => sum > MOST_IN_TOTAL)) return "total";
  // The contenders outside the table have at least the rest. None of them has more of a place than
  // its highest chance, and each of them takes one place too.
  const others = (contenders ?? Number.MAX_SAFE_INTEGER) - rows.length;
  const rest = inTable.map((sum, i) => Math.max(outside[i] ?? 0, LEAST_IN_TOTAL - sum));
  if (rest.some((chance, i) => chance > others * places[i].highest)) return "total";
  if (total(rest) > others * MOST_IN_TOTAL) return "total";
  return null;
}

/** An open place never reads 0% or 100%. */
const percentLabel = ({ probability, renderedPercent: sent }: RankChance) =>
  formatProbabilityPercent(Math.max(probability, Number.MIN_VALUE), { rendered: sent });

/** The whole percent behind that label, to tell which one reads highest. */
const wholePercent = ({ probability, renderedPercent: sent }: RankChance) => sent ?? renderedPercent(probability) ?? 0;

/** What the table says, or null when the board is not complete. */
export function rankTable(board: RankBoard): RankTable | null {
  if (rankBoardGap(board)) return null;
  const { title, subject, places, contenders } = board;
  const rows = board.rows
    .map((row) => ({ ...row, chances: row.chances as RankChance[] }))
    .sort((a, b) => b.chances[0].probability - a.chances[0].probability);

  // The highest number that a reader sees in each column, or null when somebody outside the table reads higher.
  const outside = highestOutside(places, rows.map((row) => row.chances.map((chance) => chance.probability)));
  const highest = outside.map((chance, i) => {
    const inTable = Math.max(...rows.map((row) => wholePercent(row.chances[i])));
    return chance !== null && wholePercent({ probability: chance }) > inTable ? null : inTable;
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
        leads: wholePercent(chance) === highest[i],
      })),
    })),
    elsewhere: places.flatMap((place, i) =>
      highest[i] === null ? [{ label: `#${place.place}`, highest: percentLabel({ probability: place.highest }) }] : [],
    ),
    shown:
      contenders == null
        ? "Listed by chance of #1"
        : contenders === rows.length
          ? `All ${rows.length}, by chance of #1`
          : `${rows.length} of ${contenders}, by chance of #1`,
  };
}
