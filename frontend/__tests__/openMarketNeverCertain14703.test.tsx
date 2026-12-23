/**
 * #14703: nothing still open prints a flat "0%" or "100%".
 *
 * A quote sitting exactly on 0 or 1 has hit its floor or its ceiling. The answer
 * has not arrived, so an open market prints "<1%" and ">99%". Once it has
 * settled the same two numbers are the result and print plainly, beside the
 * result's own words.
 *
 * The first half pins the shared formatters at the four values the ruling names.
 * The second half is the guard for the class: a page that writes its own percent
 * is a page that never hears the rule, which is how the category pages kept
 * printing "0%" after the shared formatter was fixed twice.
 */
import { readdirSync, readFileSync, statSync } from "fs";
import { join } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { formatProbability } from "@/lib/api";
import { probabilityCellText } from "@/lib/probabilityCellText";
import {
  formatGroupedProbability,
  formatOpenOneDecimal,
  formatOpenPercent,
  formatProbabilityPercent,
  openPercentParts,
} from "@/lib/probabilityDisplay";
import { formatPlacementCell } from "@/components/PlacementGrid";
import QuantityGroup from "@/components/QuantityGroup";

const visible = (html: string) =>
  html.replace(/<[^>]+>/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/\s+/g, " ").trim();

describe("#14703: the shared formatters, open and settled", () => {
  test.each([
    [0, "<1%", "0%"],
    [0.004, "<1%", "<1%"],
    [0.996, ">99%", ">99%"],
    [1, ">99%", "100%"],
  ])("%p prints %s while open and %s once settled", (p, open, settled) => {
    expect(formatProbabilityPercent(p, { open: true })).toBe(open);
    expect(formatProbabilityPercent(p, { open: false })).toBe(settled);
    expect(formatProbability(p, { open: true })).toBe(open);
    expect(formatProbability(p)).toBe(settled);
    // The percent-scaled twin the category pages use, open only.
    expect(formatOpenPercent(p * 100)).toBe(open);
  });

  test("a whole number the server already chose keeps the rule at both ends", () => {
    expect(formatProbabilityPercent(0, { rendered: 0, open: true })).toBe("<1%");
    expect(formatProbabilityPercent(1, { rendered: 100, open: true })).toBe(">99%");
    expect(openPercentParts(100, 100)).toEqual({ marker: ">", digits: "99" });
  });

  test("ordinary numbers and missing ones do not move", () => {
    for (const p of [0.01, 0.195, 0.5, 0.62, 0.99]) {
      expect(formatProbabilityPercent(p, { open: true })).toBe(formatProbabilityPercent(p));
    }
    expect(formatProbability(null, { open: true })).toBe(formatProbability(null));
  });

  test("the grid's one-decimal cells bound both ends while open", () => {
    expect([probabilityCellText(0, true), probabilityCellText(1, true)]).toEqual(["<0.1%", ">99.9%"]);
    expect([probabilityCellText(0), probabilityCellText(1)]).toEqual(["0%", "100%"]);
  });

  test("the one-decimal boards bound both ends too", () => {
    expect([0, 0.04, 0.05, 41.26, 99.94, 99.95, 100].map(formatOpenOneDecimal)).toEqual([
      "<0.1%",
      "<0.1%",
      "0.1%",
      "41.3%",
      "99.9%",
      ">99.9%",
      ">99.9%",
    ]);
  });

  test("a collection's row is open unless the server marks it out", () => {
    expect(formatGroupedProbability({ probability: 0, rendered_percent: 0 })).toBe("<1%");
    expect(formatGroupedProbability({ probability: 0, rendered_percent: 0, settled_out: true })).toBe("0%");
    // An older payload that carries only the whole number hears the rule too.
    expect(formatGroupedProbability({ rendered_percent: 100 })).toBe(">99%");
  });

  test("a finish still being played for is never certain", () => {
    expect([formatPlacementCell(0), formatPlacementCell(1), formatPlacementCell(0.4)]).toEqual(["<1%", ">99%", "40%"]);
  });
});

describe("#14703: a ladder, open and over", () => {
  const rungs = [
    { key: 1, label: "Above 3", probability: 1 },
    { key: 2, label: "Above 4", probability: 0.4 },
    { key: 3, label: "Above 5", probability: 0 },
  ];

  test("open: a rung already reached is >99%, one at the floor is <1%", () => {
    const text = visible(renderToStaticMarkup(<QuantityGroup rungs={rungs} />));
    expect(text).toMatch(/>99%/);
    expect(text).toMatch(/<1%/);
    expect(text).not.toMatch(/100%|(^| )0%/);
  });

  test("over: the numbers are plain, and a graded rung says its result", () => {
    const text = visible(
      renderToStaticMarkup(
        <QuantityGroup settled rungs={[{ ...rungs[0], verdict: "won" as const }, rungs[1], { ...rungs[2], verdict: "lost" as const }]} />,
      ),
    );
    expect(text).toMatch(/Won/);
    expect(text).toMatch(/Lost/);
    expect(text).not.toMatch(/>99%|<1%/);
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
 */
const NAMED_LEFT: Record<string, number> = {
  "app/categories/golf/tournaments/[slug]/page.tsx": 2, // a page no link opens
  "app/events/[id]/opengraph-image.tsx": 4, // the chance before the game, on a finished game
  "app/politics/page.tsx": 1, // the president bars' one-decimal number
  "app/search/page.tsx": 2, // the "Around 50%" buttons
  "app/sport/[sport]/[league]/[slug]/page.tsx": 4, // a page no link opens
  "components/EventCard.tsx": 3, // the chance before the game, and where it opened
  "components/EventCard183A.tsx": 1, // the chance before the game
  "components/FeedCard.tsx": 5, // the chance before the game, and where it opened
  "components/OddsChart.tsx": 1, // the ends of the chart's axis
  "components/PlayerPropsGrid.tsx": 1, // drawn on no page
  "components/RelatedByTag.tsx": 1, // the chance before the game
  "components/SourceAggregationBlock.tsx": 1, // drawn on no page
  "components/discover/EventCard.tsx": 2, // the chance before the game
  "components/discover/kit/KitCardRenderer.tsx": 1, // the ring, when the server sent no words
  "components/event/GameNuggetsStrip13511.tsx": 1, // the chance before the game
  "components/tournament/TournamentMatches.tsx": 1, // a match that is decided
};

/** Calls to the shared rule that do not say "open", and why each may stay so. */
const SILENT_LEFT: Record<string, number> = {
  "app/categories/golf/tournaments/[slug]/page.tsx": 2, // a page no link opens
  "app/sport/[sport]/[league]/[slug]/page.tsx": 1, // a page no link opens
  "components/EventHeroProbabilityPair.tsx": 1, // drawn on no page; compares two readings
  "components/FuturesHero.tsx": 2, // where it opened; the last chance before it won
  "components/atlas/AtlasChartMarks.tsx": 2, // a reading tapped on the chart
  "components/atlas/AtlasDetailsSheet.tsx": 2, // where it opened; a reading tapped on the chart
  "components/atlas/CategoryAtlasComponents.tsx": 2, // a reading tapped on the chart; the winner's opening
  "components/collections/CollectionMemberCard.tsx": 2, // the source sheet in #16488, until it says "open"
  "components/event/EventCardReader.tsx": 1, // a dated last quote, on a game that may be over
  "components/event/NFLEventCards.tsx": 3, // chart ticks
  "components/futures/FuturesShapeBody.tsx": 1, // the length of a bar
  "components/futures/OutcomeRow.tsx": 1, // where it opened
  "components/searchFamilyDisplay.ts": 1, // drawn on no page
  "lib/api.ts": 1, // passes the caller's own answer on
  "lib/event/eventHeadlinePhase.ts": 4, // the chance before the game
  "lib/eventConceptShareMeta.ts": 2, // a pair at an end is not shared at all
  "lib/probabilityDisplay.ts": 1, // the rule itself
  "lib/share.ts": 2, // the settled half; `formatOpenShareProbability` is the open one
  "lib/tenthsOptIn.ts": 1, // already a bound
  "lib/tournamentResults.ts": 1, // the chance before the match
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

  /**
   * How many calls to the shared rule in `source` never say whether the thing is
   * open. Such a call prints a plain 0% or 100% at the two ends.
   */
  const silentCalls = (source: string): number => {
    const code = source.replace(BLOCK_COMMENT, "").replace(/^[ \t]*(?:\/\/|\*).*$/gm, "");
    let silent = 0;
    for (const call of code.matchAll(/(function )?\b(?:formatProbabilityPercent|formatProbability|probabilityParts)\(/g)) {
      if (call[1]) continue;
      let end = call.index + call[0].length;
      for (let depth = 1; depth > 0 && end < code.length; end += 1) {
        if (code[end] === "(") depth += 1;
        if (code[end] === ")") depth -= 1;
      }
      if (!/\bopen\b/.test(code.slice(call.index, end))) silent += 1;
    }
    return silent;
  };

  test("the scan can see the fault", () => {
    expect(silentCalls("a(formatProbability(o.probability, { rendered: f(o) }))")).toBe(1);
    expect(silentCalls("formatProbability(o.probability, { rendered, open: !done })")).toBe(0);
    expect(HAND_MADE.test("<b>{Math.round(m.prob)}%</b>")).toBe(true);
    expect(HAND_MADE.test("`${(p * 100).toFixed(0)}%`")).toBe(true);
    expect(HAND_MADE.test("{formatOpenPercent(m.prob)}")).toBe(false);
    expect(NAMED.test("{leader.name} {outcomePercent(leader)}%")).toBe(true);
    expect(NAMED.test("<span>{row.percent}%</span>")).toBe(true);
    expect(NAMED.test("{formatOpenPercent(row.percent, row.percent)}")).toBe(false);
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

  test("every other call to the shared rule says whether the thing is open", () => {
    const paths = [...files("app"), ...files("components"), ...files("lib")].filter((path) => !NOT_A_CHANCE.test(path));
    const found = paths
      .map((path) => [path, silentCalls(readFileSync(join(ROOT, path), "utf8"))] as const)
      .filter(([path, count]) => count > (SILENT_LEFT[path] ?? 0));
    expect(found).toEqual([]);
  });

  test("no other screen puts its own percent sign after a named chance", () => {
    const paths = [...files("app"), ...files("components")].filter((path) => !NOT_A_CHANCE.test(path));
    expect(over(scan(paths, undefined, NAMED), NAMED_LEFT)).toEqual([]);
  });
});
