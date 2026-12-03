import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import SharedMyOddsPage from "@/app/share/my-odds/page";
import { ABOUT_PROBABILITY_COPY } from "@/lib/story-content";
import type { SharedTeamFuturesResponse } from "@/lib/types";

let payload: SharedTeamFuturesResponse;

jest.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams("teams=1"),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("swr", () => ({
  __esModule: true,
  default: () => ({ data: payload, isLoading: false }),
}));

const sourceCredit = "Bain Luck uses algorithms, prediction markets, and sportsbooks";
const team = { id: 1, name: "Aces", logo_small: null, primary_color: null };
const outcome = {
  market_id: 1,
  market_tier: 1,
  outcome_id: 1,
  outcome_name: "Aces",
  market_name: "Championship Winner",
  probability: 0.6,
  probability_change_24h: null,
  category: "championship",
  resolution_date: null,
  rank: null,
  source: "polymarket",
};

it("shares the ordered source credit beside a team's market", () => {
  payload = {
    teams: [team],
    items: [{ ...outcome, matched_team: team, total_outcomes: 2 }],
    total_count: 1,
  };
  const html = renderToStaticMarkup(<SharedMyOddsPage />);
  expect(html).toContain(`${sourceCredit}.`);
  expect(html).toContain('href="/futures/1"');
});

it("uses the same source order and outcome language in the README", () => {
  const readme = readFileSync(path.resolve(__dirname, "../../README.md"), "utf8");
  const { lead, body } = ABOUT_PROBABILITY_COPY;
  expect(readme).toContain(`\n${lead} ${body}\n`);
  expect(readme).not.toMatch(/\bquestions?\b/i);
});
