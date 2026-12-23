/**
 * #13604: a season-futures read that failed, or only partly finished, must not
 * look like a team with no futures.
 */
import { readFileSync } from "fs";
import { join } from "path";

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { TeamSeasonFutures } from "../components/TeamSeasonFutures";
import type { TeamFutureItem } from "../lib/api";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

const row = {
  market_id: 214,
  outcome_id: 1549,
  market_name: "MLB: AL Rookie of the Year",
  outcome_name: "Munetaka Murakami",
  probability: 0.2,
  market_tier: 3,
} as TeamFutureItem;

const text = (props: Partial<React.ComponentProps<typeof TeamSeasonFutures>>) =>
  renderToStaticMarkup(
    <TeamSeasonFutures futures={[]} championshipPath={[]} color={null} onRetry={() => {}} {...props} />,
  ).replace(/&#x27;/g, "'");

describe("#13604 team page season futures", () => {
  test("unavailable says it could not load, with a retry", () => {
    const html = text({ unavailable: true });
    expect(html).toContain("Season Futures");
    expect(html).toContain("Couldn't load season futures.");
    expect(html).toContain("Try again");
  });

  test("partial keeps the rows and counts what is missing", () => {
    const html = text({ futures: [row], partial: true, omittedCount: 3 });
    expect(html).toContain("Munetaka Murakami");
    expect(html).toContain("3 more futures couldn't be loaded right now.");
    expect(html).toContain("Try again");
  });

  test("partial wording for one and for an unknown count", () => {
    expect(text({ partial: true, omittedCount: 1 })).toContain(
      "1 more future couldn't be loaded right now.",
    );
    expect(text({ partial: true })).toContain("Some season futures couldn't be loaded");
  });

  test("a complete read has no notice, and a complete empty one no section", () => {
    expect(text({ futures: [row] })).not.toContain("loaded");
    expect(text({})).toBe("");
  });

  test("the team page passes the served flags through", () => {
    const page = readFileSync(
      join(__dirname, "..", "app/sport/[sport]/[league]/team/[team]/page.tsx"),
      "utf8",
    );
    expect(page).toContain("unavailable={data.futures_unavailable}");
    expect(page).toContain("partial={data.futures_partial}");
    expect(page).toContain("omittedCount={data.futures_omitted_count}");
  });
});
