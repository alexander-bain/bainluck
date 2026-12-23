/**
 * #14703: a small chance never rounds to "0%", and a near-certain one never to "100%".
 *
 * The shared formatter already held that line. What broke it were the screens that
 * rounded for themselves: the search suggestions, the Sports card, the category
 * pages, the finish grid, the picture on a link. A chance of 0.2% printed "0%" there
 * and 99.8% printed "100%". They ask the shared formatter now.
 *
 * An exact 0 or 1 is not rounded, so it prints as it is, "0%" and "100%". That is the
 * older rule (#4963, #6119, #7416, #10955), and its own tests hold it.
 *
 * The first half is the rule and the places. The second half is the guard for the
 * class: a page that writes its own percent is a page that never hears the rule.
 */
import { readdirSync, readFileSync, statSync } from "fs";
import { join } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
  usePathname: () => "/sports",
}));
jest.mock("@/components/Analytics", () => ({ __esModule: true, useAnalyticsContext: () => ({ track: () => {} }) }));

import FeedCard from "@/components/FeedCard";
import { MarketRow } from "@/components/economics/atoms";
import { formatPlacementCell } from "@/components/PlacementGrid";
import { pct as propChance } from "@/components/PropTravelBar";
import {
  formatOneDecimalPercent,
  formatProbabilityPercent,
  formatServedPercent,
  servedPercentParts,
} from "@/lib/probabilityDisplay";
import { formatPropProbability } from "@/lib/tournamentProps";

const visible = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim();
/** The first percent a reader meets. */
const firstPercent = (element: React.ReactElement) => visible(renderToStaticMarkup(element)).match(/[<>]?\d+%/)?.[0];

describe("#14703: only a chance that rounds across the edge becomes a bound", () => {
  const RULE: [number, string][] = [
    [0, "0%"],
    [0.002, "<1%"],
    [0.004, "<1%"],
    [0.005, "1%"],
    [0.5, "50%"],
    [0.99, "99%"],
    [0.996, ">99%"],
    [0.998, ">99%"],
    [1, "100%"],
  ];

  test.each(RULE)("%p prints %s, as a chance and as a served percent", (p, said) => {
    expect(formatProbabilityPercent(p)).toBe(said);
    expect(formatServedPercent(p * 100)).toBe(said);
  });

  test("a whole number the server already chose keeps the rule", () => {
    expect(formatServedPercent(0.2, 0)).toBe("<1%");
    expect(servedPercentParts(99.8, 100)).toEqual({ marker: ">", digits: "99" });
    expect(formatServedPercent(57.5, 57)).toBe("57%");
  });

  test("the one-decimal boards keep it a decimal finer", () => {
    expect([0, 0.04, 0.05, 41.26, 99.94, 99.96, 100].map(formatOneDecimalPercent)).toEqual([
      "0.0%",
      "<0.1%",
      "0.1%",
      "41.3%",
      "99.9%",
      ">99.9%",
      "100.0%",
    ]);
  });

  const sportsCard = (p: number) => {
    const rows = [p, 1 - p].map((probability, i) => ({
      id: i + 1,
      name: ["Riverton", "Lakeside"][i],
      probability,
      rank: i + 1,
      movement: null,
      rendered_percent: Math.round(probability * 100),
    }));
    const data = {
      id: 7,
      name: "Harbour Cup Winner",
      llm_sport_category: "culture",
      source: "kalshi",
      source_count: 1,
      status: "open",
      resolution_date: null,
      top_outcomes: rows,
    };
    return <FeedCard item={{ type: "futures", score: 50, reason: "", headline: null, data } as never} />;
  };

  test.each<[string, (p: number) => string | undefined]>([
    ["the finish grid", (p) => formatPlacementCell(p)],
    ["a tournament prop", (p) => formatPropProbability(p)],
    ["a player prop's bar", (p) => propChance(p)],
    ["a row on /economics", (p) => firstPercent(<MarketRow q="Rates cut" prob={p * 100} src="K" />)],
    ["the Sports and My Stuff card", (p) => firstPercent(sportsCard(p))],
  ])("%s", (_place, print) => {
    expect([0, 0.002, 0.5, 0.998, 1].map(print)).toEqual(["0%", "<1%", "50%", ">99%", "100%"]);
  });
});

/** Hand-made chances per file on the day of #14703. See the last test. */
const LEFT: Record<string, number> = {
  "app/calibration/SettledGames.tsx": 1,
  "app/categories/golf/tournaments/[slug]/page.tsx": 11,
  "app/challenge/[id]/page.tsx": 1,
  "app/play/CoolOrBoring.tsx": 1,
  "app/politics/page.tsx": 1,
  "components/BookmakerTable.tsx": 4,
  "components/CombinedMarketCard.tsx": 1,
  "components/FeedCard.tsx": 1,
  "components/MarchMadness/BracketGrid.tsx": 2,
  "components/MarchMadness/BracketView.tsx": 2,
  "components/MarchMadness/ChampionshipOdds.tsx": 1,
  "components/MarchMadness/LiveCommandCenter.tsx": 2,
  "components/MarchMadness/TitleMovers.tsx": 1,
  "components/MarchMadness/UpsetTracker.tsx": 2,
  "components/RelatedFutures.tsx": 2,
  "components/SourceAggregationBlock.tsx": 1,
  "components/ThresholdSparkline.tsx": 2,
  "components/TotalPointsSpectrum.tsx": 3,
  "components/economics/atoms.tsx": 1,
};

/**
 * The same, for a number that was rounded earlier and has a name: `{pct}%`. This
 * is the form the search suggestions used, and the first scan cannot see it.
 * "Whole number only": the chance itself is not at hand where the row is drawn, so
 * a chance under a half percent still reads "0%" there.
 */
const NAMED_LEFT: Record<string, number> = {
  "app/categories/golf/tournaments/[slug]/page.tsx": 2, // a page no link opens
  "app/events/[id]/opengraph-image.tsx": 4, // the chance before the game, on a finished game
  "app/politics/page.tsx": 1, // the president bars' one-decimal number
  "app/search/page.tsx": 2, // the "Around 50%" buttons
  "app/sport/[sport]/[league]/[slug]/page.tsx": 4, // a page no link opens
  "components/EventCard.tsx": 3, // the old card, drawn only when the new one is switched off
  "components/EventCard183A.tsx": 2, // the game card's own rule; the chance before the game
  "components/FeedCard.tsx": 5, // the old game rows, drawn only when the new card is switched off
  "components/MarketMap.tsx": 1, // the margin map's ladder: whole number only
  "components/OddsChart.tsx": 1, // the ends of the chart's axis
  "components/PlayerPropsGrid.tsx": 1, // drawn on no page
  "components/RelatedByTag.tsx": 1, // the chance before the game
  "components/SourceAggregationBlock.tsx": 1, // drawn on no page
  "components/TeamGameCards.tsx": 2, // the old card, drawn only when the new one is switched off
  "components/collections/MachinerySectionRenderer.tsx": 5, // two teams' and a chart's whole numbers only
  "components/discover/ConceptCard.tsx": 1, // a fight's two sides: whole numbers only
  "components/discover/EventCard.tsx": 2, // the chance before the game
  "components/discover/kit/KitCardRenderer.tsx": 1, // the ring, when the server sent no words
  "components/event/CompactMarketMap.tsx": 1, // the margin map's ladder: whole number only
  "components/event/GameNuggetsStrip13511.tsx": 1, // the chance before the game
  "components/moves/BreakingRipplesStrip.tsx": 3, // before and now: whole numbers only
  "components/tournament/TournamentMatches.tsx": 1, // a match's whole number only
};

describe("#14703: nobody writes a chance by hand", () => {
  const ROOT = process.cwd();
  /** The owner's own tools and the design previews, which no reader opens. */
  const NOT_READER = /(?:^|\/)(?:admin|grade|kernels|[\w-]*preview)(?:\/|$)/;
  const files = (dir: string): string[] =>
    readdirSync(join(ROOT, dir)).flatMap((name) => {
      const path = join(dir, name);
      if (NOT_READER.test(path)) return [];
      if (statSync(join(ROOT, path)).isDirectory()) return files(path);
      return /\.tsx?$/.test(name) ? [path] : [];
    });

  /**
   * A number rounded on the spot and followed by a `%` the reader sees: JSX text
   * `{Math.round(x)}%`, or a template that is not a CSS length.
   */
  const HAND_MADE = /(?:\{|\$\{)\s*(?:Math\.round\([^{}]*\)|[^{}]*\.toFixed\(\d\))\s*\}\s*%/;
  /** A named chance and a `%`: `{pct}%`, `{row.percent}%`, `{outcomePercent(leader)}%`. */
  const NAMED = /\{\s*(?!Math\.)[\w.?!]*(?:pct|percent|prob)[\w.?!]*(?:\([^(){}]*\))?\s*\}\s*%/i;
  /** The games, the accuracy records and the design sheets: frozen answers and scores. */
  const NOT_A_CHANCE =
    /(?:^|\/)(?:guess|daily|play|challenge|calibration|evals|stats|scorecard|story|MarchMadness)(?:\/|$)|LookSheet|Guess|Resolution|Calibration/;
  /** Lengths, not claims: bar widths and offsets. */
  const GEOMETRY = /\b(?:width|height|left|right|top|bottom|minWidth|maxWidth|flexBasis|transform|background|gridTemplateColumns)\b\s*[:=]/;
  const COMMENT = /^\s*(?:\*|\/\/|\{?\/\*)/;

  /** A block comment, blanked with its line breaks kept so the line numbers hold. */
  const BLOCK_COMMENT = /(^|\{)\s*\/\*[\s\S]*?\*\//gm;

  /** `{ file: [line, ...] }` for every hand-made percent `keep` lets through. */
  const scan = (paths: string[], keep: (line: string) => boolean = () => true, form = HAND_MADE) => {
    const found: Record<string, string[]> = {};
    for (const path of paths) {
      readFileSync(join(ROOT, path), "utf8")
        .replace(BLOCK_COMMENT, (comment) => comment.replace(/[^\n]/g, ""))
        .split("\n")
        .forEach((line, i) => {
          if (COMMENT.test(line) || !form.test(line) || GEOMETRY.test(line) || !keep(line)) return;
          (found[path] ??= []).push(`${i + 1}: ${line.trim()}`);
        });
    }
    return found;
  };
  /** The files that print more of them than the list below allows. */
  const over = (found: Record<string, string[]>, allowed: Record<string, number>) =>
    Object.entries(found).filter(([name, lines]) => lines.length > (allowed[name] ?? 0));

  test("the scan can see the fault", () => {
    expect(HAND_MADE.test("<b>{Math.round(m.prob)}%</b>")).toBe(true);
    expect(HAND_MADE.test("`${(p * 100).toFixed(0)}%`")).toBe(true);
    expect(HAND_MADE.test("{formatServedPercent(m.prob)}")).toBe(false);
    expect(NAMED.test("{leader.name} {outcomePercent(leader)}%")).toBe(true);
    expect(NAMED.test("<span>{row.percent}%</span>")).toBe(true);
    expect(NAMED.test("{formatServedPercent(row.percent)}")).toBe(false);
  });

  test("the category pages print every percent through the shared formatter", () => {
    const paths = ["economics", "entertainment", "politics", "weather"].flatMap((name) =>
      ["app", "components"].flatMap((root) => {
        try {
          return files(join(root, name));
        } catch {
          return []; // a category with no components folder of its own
        }
      }),
    );
    expect(paths.length).toBeGreaterThan(10);
    expect(
      over(scan(paths), {
        "app/entertainment/page.tsx": 1, // how far a price moved
        "app/politics/page.tsx": 2, // how far a price moved; the president bars' one-decimal number
        "components/economics/atoms.tsx": 1, // the Fed grid cell, bounded at both ends just above
      }),
    ).toEqual([]);
  });

  /**
   * The rest of the website. What is listed is what was left on the day the rule
   * landed: finished games and their records, one-decimal source and model
   * tables, pages no link opens any more, and the spring bracket. The list may
   * get shorter. A new line that rounds a chance for itself fails here.
   */
  test("no other screen starts rounding a chance for itself", () => {
    const found = scan([...files("app"), ...files("components")], (line) => /prob/i.test(line));
    expect(over(found, LEFT)).toEqual([]);
  });

  test("no other screen puts its own percent sign after a named chance", () => {
    const paths = [...files("app"), ...files("components")].filter((path) => !NOT_A_CHANCE.test(path));
    expect(over(scan(paths, undefined, NAMED), NAMED_LEFT)).toEqual([]);
  });
});
