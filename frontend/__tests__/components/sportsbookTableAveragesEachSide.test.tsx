/**
 * The last row of the sportsbook table is the average of the rows above it.
 *
 * The away side used to be printed as "100 minus the home side". In a soccer
 * match that hands the whole chance of a draw to the away team: a line that read
 * 50% stood under sportsbooks that all said 24% or 25%.
 *
 * Teams and numbers are made up.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import BookmakerTable from "@/components/BookmakerTable";
import type { BookmakerOddsDetail } from "@/lib/types";

const minutesAgo = (n: number) => new Date(Date.now() - n * 60_000).toISOString();

const book = (bookmaker: string, home: number, away: number, age = 5) =>
  ({
    bookmaker,
    home_probability: home,
    away_probability: away,
    captured_at: minutesAgo(age),
  }) as BookmakerOddsDetail;

/** The percentages of the last row, home side first. */
function averages(rows: BookmakerOddsDetail[], sportKey: string): string[] {
  const html = renderToStaticMarkup(
    <BookmakerTable
      bookmakerOdds={rows}
      homeTeam="Harbor Town"
      awayTeam="Mill City"
      sportKey={sportKey}
    />
  );
  const last = /<tfoot>[\s\S]*<\/tfoot>/.exec(html)?.[0] ?? "";
  return last.match(/\d+\.\d%/g) ?? [];
}

it("averages the away side from the sportsbooks' own away numbers when a draw is possible", () => {
  const rows = [
    book("betmgm", 0.5, 0.24),
    book("fanduel", 0.51, 0.25),
    // Not updated for hours, so it counts for neither side.
    book("draftkings", 0.9, 0.05, 180),
  ];
  expect(averages(rows, "soccer_epl")).toEqual(["50.5%", "24.5%"]);
});

it("still adds up to 100% when there are only two results", () => {
  const rows = [book("betmgm", 0.6, 0.4), book("fanduel", 0.64, 0.36)];
  expect(averages(rows, "basketball_nba")).toEqual(["62.0%", "38.0%"]);
});

it("prints no average when no sportsbook is up to date", () => {
  expect(averages([book("betmgm", 0.5, 0.24, 180)], "soccer_epl")).toEqual([]);
});
