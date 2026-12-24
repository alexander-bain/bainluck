/**
 * @jest-environment jsdom
 *
 * #4189 — two rows that are the two sides of one question never add up to more than 100.
 *
 * WHAT A READER SAW (a match page before the start, Additional Markets):
 *
 *     Coco Gauff wins Set 1        60%
 *     Mirra Andreeva wins Set 1    42%      <- 102% for a set exactly one of them wins
 *
 * and on a soccer page `Anytime Goalscorer  No 90% · Yes 24%`, 114% for one question.
 * All names, ids and prices below are made up; the shapes are the reported ones.
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";

import SpecialEventMarkets from "../../components/SpecialEventMarkets";
import type { GameMarketsResponse } from "../../lib/api";
import type { MergedOutcome } from "../../lib/otherMarketGroups";
import { shareTwoSidedQuestions } from "../../lib/twoSidedQuestion";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

type Leg = [outcome: string, probability: number | null, more?: Record<string, unknown>];

function market(name: string, id: number, source: string, legs: Leg[]) {
  return legs.map(([outcome_name, probability, more]) => ({
    market_name: name, outcome_name, probability, source, _market_id: id, ...more,
  }));
}

/** Every row a reader sees, as `label -> what stands beside it`. */
function rows(other: Array<Record<string, unknown>>, eventStatus = "scheduled"): Array<[string, string]> {
  document.body.innerHTML = "<main></main>";
  const root = createRoot(document.querySelector("main") as HTMLElement);
  act(() =>
    root.render(
      <SpecialEventMarkets
        data={{ home_team: "Blake Marsh", away_team: "Avery Stone", other } as unknown as GameMarketsResponse}
        eventStatus={eventStatus}
      />,
    ),
  );
  return [...document.querySelectorAll(".flex-1.text-xs, .text-xs > .flex-1")].map((label) => {
    const row = label.parentElement as HTMLElement;
    const value = row.querySelector("span.font-mono")?.textContent?.trim() ?? "";
    return [label.textContent?.trim() ?? "", value];
  });
}

const total = (shown: Array<[string, string]>) => shown.reduce((sum, [, v]) => sum + parseInt(v, 10), 0);

const SET_1 = "Avery Stone vs Blake Marsh: Set 1 Winner";
const SET_2 = "Avery Stone vs Blake Marsh: Set 2 Winner";

describe("two sides of one question on a match page", () => {
  it("prints a set as 59% and 41%, not 60% and 42%", () => {
    const shown = rows(market(SET_1, 1, "kalshi", [["Blake Marsh", 0.6], ["Avery Stone", 0.42]]));
    expect(shown).toEqual([["Blake Marsh wins Set 1", "59%"], ["Avery Stone wins Set 1", "41%"]]);
  });

  it("does it for every set on the card, each on its own", () => {
    const shown = rows([
      ...market(SET_1, 1, "kalshi", [["Blake Marsh", 0.6], ["Avery Stone", 0.42]]),
      ...market(SET_2, 2, "kalshi", [["Avery Stone", 0.545], ["Blake Marsh", 0.48]]),
    ]);
    expect(shown).toHaveLength(4);
    expect(total(shown.slice(0, 2))).toBe(100); // 102 as quoted
    expect(total(shown.slice(2))).toBe(100); // 103 as quoted
  });

  it("prints Yes and No of one market as two parts of 100", () => {
    const shown = rows(
      market("Harry Lane: Anytime Goalscorer", 3, "polymarket", [["No", 0.895], ["Yes", 0.24]]),
    );
    expect(shown).toEqual([["No", "79%"], ["Yes", "21%"]]);
  });

  it("draws the bar at the printed share", () => {
    rows(market(SET_1, 1, "kalshi", [["Blake Marsh", 0.6], ["Avery Stone", 0.42]]));
    const widths = [...document.querySelectorAll<HTMLElement>("[style*='width']")].map((b) =>
      Math.round(parseFloat(b.style.width)),
    );
    expect(widths).toEqual([59, 41]);
  });
});

describe("rows that keep their own numbers", () => {
  it("a set with one side unpriced", () => {
    const shown = rows(market(SET_1, 1, "kalshi", [["Blake Marsh", 0.75], ["Avery Stone", null]]));
    expect(shown).toEqual([["Blake Marsh wins Set 1", "75%"], ["Avery Stone wins Set 1", ""]]);
  });

  it("two players who can both score", () => {
    const shown = rows(
      market("Goalscorers", 4, "kalshi", [["Harry Lane", 0.45], ["Leo Finch", 0.31], ["Sam Reed", 0.2]]),
    );
    expect(shown.map(([, v]) => v)).toEqual(["45%", "31%", "20%"]);
  });

  it("a set that has been played and graded", () => {
    const graded = { resolution_source: "api_settlement" };
    const shown = rows(
      market(SET_1, 1, "kalshi", [
        ["Blake Marsh", 0.98, { is_winner: true, ...graded }],
        ["Avery Stone", 0.05, { is_winner: false, ...graded }],
      ]),
      "completed",
    );
    expect(shown).toEqual([["Blake Marsh wins Set 1", "Won"], ["Avery Stone wins Set 1", "Lost"]]);
  });
});

describe("shareTwoSidedQuestions", () => {
  const outcome = (label: string, prob: number | null, more: Partial<MergedOutcome> = {}): MergedOutcome => ({
    label, prob, source: "kalshi", sourceCount: 1, ...more,
  });
  const inPeriod = (scope: string, a: number, b: number) =>
    shareTwoSidedQuestions([
      outcome(`Stone wins ${scope}`, a, { winnerParts: { scope, first: "Stone", second: "Marsh" } }),
      outcome(`Marsh wins ${scope}`, b, { winnerParts: { scope, first: "Stone", second: "Marsh" } }),
    ]).rendered;

  it("brings a pair down to 100 and never up", () => {
    expect(inPeriod("1st Half", 0.56, 0.5)).toEqual([53, 47]);
    expect(inPeriod("1st Half", 0.42, 0.31)).toEqual([42, 31]); // the rest is the draw
    expect(inPeriod("Set 1", 0.57, 0.4)).toEqual([57, 40]);
  });

  it("does not share two prices that far exceed one question", () => {
    expect(inPeriod("Set 1", 0.9, 0.8)).toEqual([90, 80]);
  });

  it("does not touch two rows that are not the two sides of one question", () => {
    const lines = [outcome("Over 1.5", 0.62), outcome("Over 2.5", 0.41)];
    expect(shareTwoSidedQuestions(lines)).toEqual({ outcomes: lines, rendered: [62, 41] });
    const sets = [
      outcome("Stone wins Set 1", 0.6, { winnerParts: { scope: "Set 1", first: "Stone", second: "Marsh" } }),
      outcome("Stone wins Set 2", 0.55, { winnerParts: { scope: "Set 2", first: "Stone", second: "Marsh" } }),
    ];
    expect(shareTwoSidedQuestions(sets).outcomes).toEqual(sets);
  });

  it("keeps the rule for a pair that is a hair off 100", () => {
    expect(shareTwoSidedQuestions([outcome("No", 0.525), outcome("Yes", 0.475)]).rendered).toEqual([53, 47]);
  });
});
