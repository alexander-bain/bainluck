/**
 * #14073 — the instant answer above the cards of /search.
 *
 * `marlow march madness` names a thing and what about it. Each board under the strip
 * says Marlow's number on its own card; the strip says the first few side by side,
 * each a link to its market. These tests pin what the web prints: the card's own
 * number (live prices and all), and nothing at all when there is no honest strip.
 *
 * Every name and number here is invented.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "fs";
import { join } from "path";
import FuturesCard from "@/components/FuturesCard";
import SearchInstantAnswerStrip from "@/components/SearchInstantAnswerStrip";
import { instantAnswerDisplay } from "@/lib/searchInstantAnswer";
import type { FuturesMarket, FuturesOutcome, SearchInstantAnswer } from "@/lib/types";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, onClick, ...rest }: { href: string; children: React.ReactNode; onClick?: () => void }) => (
    <a href={href} onClick={onClick} {...rest}>
      {children}
    </a>
  ),
}));

const row = (id: number, name: string, probability: number | null, more: object = {}) =>
  ({ id, name, probability, movement: null, american_odds: null, is_winner: null, ...more }) as unknown as FuturesOutcome;

const board = (id: number, name: string, probability: number | null, more: object = {}): FuturesMarket =>
  ({
    id,
    name,
    status: "open",
    outcome_count: 74,
    top_outcomes: [row(id * 10, "Marlow", probability, { query_match: true, matched_rank: 31 }), row(1, "Lakeside", 0.265)],
    ...more,
  }) as unknown as FuturesMarket;

const CHAMPION = "Men's 2030 College Basketball Champion";
const FOUR = "NCAA Tournament 2030: teams to reach the Final Four";
const SEEDS = "Men's College Basketball Tournament: Top 4 Seeds";

const answer = (more: object = {}): SearchInstantAnswer =>
  ({
    label: "Marlow",
    entity_id: null,
    rows: [
      { market_id: 900, outcome_id: 9000, label: CHAMPION, probability: 0.014 },
      { market_id: 901, outcome_id: 9010, label: FOUR, probability: 0.06 },
      { market_id: 902, outcome_id: 9020, label: SEEDS, probability: 0.21 },
    ],
    ...more,
  }) as unknown as SearchInstantAnswer;

const CARDS = [board(900, CHAMPION, 0.014), board(901, FOUR, 0.06), board(902, SEEDS, 0.21)];

const text = (html: string): string =>
  html
    .replace(/<[^>]*>/g, " ")
    .replace(/&gt;/g, ">")
    .replace(/&lt;/g, "<")
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();

describe("#14073 — what the strip prints", () => {
  test("the thing, then each market's title with its number, in the page's order", () => {
    expect(instantAnswerDisplay(answer(), CARDS)).toEqual({
      label: "Marlow",
      rows: [
        { marketId: 900, label: CHAMPION, percentText: "1%", href: "/futures/900" },
        { marketId: 901, label: FOUR, percentText: "6%", href: "/futures/901" },
        { marketId: 902, label: SEEDS, percentText: "21%", href: "/futures/902" },
      ],
    });
  });

  test("a row prints the number its own card prints, so the two can never disagree", () => {
    const moved = [board(900, CHAMPION, 0.031), CARDS[1], CARDS[2]];
    expect(instantAnswerDisplay(answer(), moved)?.rows[0].percentText).toBe("3%");
    // A served whole percent the card does not read for a field is not read here.
    const whole = { ...board(900, CHAMPION, 0.0149), top_outcomes: [row(9000, "Marlow", 0.0149, { rendered_percent: 2 })] };
    expect(instantAnswerDisplay(answer(), [whole, CARDS[1], CARDS[2]])?.rows[0].percentText).toBe("1%");
    // A card that carries its rows only as `outcomes` is read the same way.
    const plain = { ...board(900, CHAMPION, 0.031), top_outcomes: undefined, outcomes: [row(9000, "Marlow", 0.031)] };
    expect(instantAnswerDisplay(answer(), [plain as unknown as FuturesMarket, CARDS[1], CARDS[2]])?.rows[0].percentText).toBe("3%");
  });

  test("the strip and the card under it print one number for the option", () => {
    // What the page draws: the strip, then the cards. Each strip row is set beside
    // the row its own card prints for the same option.
    const field = {
      ...board(900, CHAMPION, 0.0149),
      mutually_exclusive: true,
      top_outcomes: [
        row(9000, "Marlow", 0.0149, { query_match: true, matched_rank: 31, rendered_percent: 2 }),
        row(1, "Lakeside", 0.265, { rendered_percent: 27 }),
        row(2, "Hillside", 0.11, { rendered_percent: 11 }),
      ],
    } as unknown as FuturesMarket;
    const pair = {
      id: 905,
      name: "Will Marlow make the NCAA Tournament?",
      status: "open",
      outcome_count: 2,
      top_outcomes: [row(9050, "Yes", 0.625), row(9051, "No", 0.385)],
    } as unknown as FuturesMarket;
    const served = answer({
      rows: [
        { market_id: 900, outcome_id: 9000, label: CHAMPION, probability: 0.0149 },
        { market_id: 905, outcome_id: 9050, label: pair.name, probability: 0.625 },
      ],
    });
    const html = renderToStaticMarkup(
      <div>
        <SearchInstantAnswerStrip answer={served} markets={[field, pair]} />
        <FuturesCard market={field} showSport />
        <FuturesCard market={pair} showSport />
      </div>,
    );
    const strip = (id: number) =>
      html.match(new RegExp(`data-testid="search-instant-answer-row-${id}"[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`))?.[1];
    const inside = (name: string) =>
      html.match(new RegExp(`data-outcome-label="true"[^>]*>${name}</span>[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`))?.[1];
    expect(inside("Marlow")).toBe("1%");
    expect(strip(900)).toBe(inside("Marlow"));
    expect(inside("Yes")).toBeDefined();
    expect(strip(905)).toBe(inside("Yes"));
  });

  test("a yes-or-no market's row prints its card's Yes, wherever the card lists it", () => {
    const makesIt = {
      id: 905,
      name: "Will Marlow make the NCAA Tournament?",
      status: "open",
      outcome_count: 2,
      top_outcomes: [row(9051, "No", 0.56), row(9050, "Yes", 0.44)],
    } as unknown as FuturesMarket;
    const served = answer({
      rows: [{ market_id: 905, outcome_id: 9050, label: makesIt.name, probability: 0.41 }, ...answer().rows],
    });
    const shown = instantAnswerDisplay(served, [makesIt, ...CARDS]);
    expect(shown?.rows[0]).toEqual({ marketId: 905, label: makesIt.name, percentText: "44%", href: "/futures/905" });
    expect(shown?.rows).toHaveLength(4);
  });

  test("a market the page does not hold falls back to the served number", () => {
    expect(instantAnswerDisplay(answer(), [])?.rows.map((r) => r.percentText)).toEqual(["1%", "6%", "21%"]);
    expect(instantAnswerDisplay(answer())?.rows).toHaveLength(3);
  });

  test("under one percent is said as under one percent, never as zero", () => {
    const tiny = answer({ rows: [{ market_id: 900, outcome_id: 9000, label: CHAMPION, probability: 0.002 }, answer().rows[1]] });
    expect(instantAnswerDisplay(tiny)?.rows[0].percentText).toBe("<1%");
  });

  test("a row whose card closed, was graded or lost its price is dropped", () => {
    const closed = [board(900, CHAMPION, 0.014, { status: "resolved" }), CARDS[1], CARDS[2]];
    expect(instantAnswerDisplay(answer(), closed)?.rows.map((r) => r.marketId)).toEqual([901, 902]);
    const gradedCard = { ...board(900, CHAMPION, 0.014), top_outcomes: [row(9000, "Marlow", 0.014, { is_winner: true })] };
    expect(instantAnswerDisplay(answer(), [gradedCard, CARDS[1], CARDS[2]])?.rows.map((r) => r.marketId)).toEqual([901, 902]);
    const unpriced = [board(900, CHAMPION, null), CARDS[1], CARDS[2]];
    expect(instantAnswerDisplay(answer(), unpriced)?.rows.map((r) => r.marketId)).toEqual([901, 902]);
  });

  test("fewer than two rows left is no strip", () => {
    const two = answer({ rows: answer().rows.slice(0, 2) });
    expect(instantAnswerDisplay(two, CARDS)?.rows).toHaveLength(2);
    expect(instantAnswerDisplay(two, [board(900, CHAMPION, 0.014, { status: "closed" }), CARDS[1]])).toBeNull();
    expect(instantAnswerDisplay(answer({ rows: answer().rows.slice(0, 1) }), CARDS)).toBeNull();
  });

  test("at most four rows, one per market", () => {
    const many = answer({
      rows: [
        ...answer().rows,
        { market_id: 900, outcome_id: 9000, label: CHAMPION, probability: 0.014 },
        { market_id: 903, outcome_id: 9030, label: "Fourth", probability: 0.3 },
        { market_id: 904, outcome_id: 9040, label: "Fifth", probability: 0.4 },
      ],
    });
    expect(instantAnswerDisplay(many)?.rows.map((r) => r.marketId)).toEqual([900, 901, 902, 903]);
  });

  test.each([
    ["absent", undefined],
    ["null", null],
    ["no label", { entity_id: null, rows: answer().rows }],
    ["a blank label", answer({ label: "  " })],
    ["rows that are not a list", answer({ rows: "x" })],
    ["rows with no market", answer({ rows: [{ label: CHAMPION, probability: 0.1 }, { label: FOUR, probability: 0.2 }] })],
    ["rows with no title", answer({ rows: [{ market_id: 900, outcome_id: 1, probability: 0.1 }, { market_id: 901, outcome_id: 2, label: " ", probability: 0.2 }] })],
    ["numbers that are not probabilities", answer({ rows: [{ market_id: 900, outcome_id: 1, label: CHAMPION, probability: 0 }, { market_id: 901, outcome_id: 2, label: FOUR, probability: 14 }] })],
  ])("%s is no strip", (_name, served) => {
    expect(instantAnswerDisplay(served as unknown as SearchInstantAnswer)).toBeNull();
    expect(renderToStaticMarkup(<SearchInstantAnswerStrip answer={served as unknown as SearchInstantAnswer} />)).toBe("");
  });

  test("probabilities only: no betting price is typed, read or printed", () => {
    const priced = answer({
      rows: answer().rows.map((r) => ({ ...r, american_odds: 7000 })),
    });
    const html = renderToStaticMarkup(<SearchInstantAnswerStrip answer={priced} markets={CARDS} />);
    expect(html).not.toMatch(/7000|\+\d{3,}|odds/i);
    for (const file of ["lib/searchInstantAnswer.ts", "components/SearchInstantAnswerStrip.tsx"]) {
      const source = readFileSync(join(__dirname, "..", "..", file), "utf8").replace(/\/\/.*|\/\*[\s\S]*?\*\//g, "");
      expect(source).not.toMatch(/american_odds|moneyline/i);
    }
    const types = readFileSync(join(__dirname, "..", "..", "lib/types.ts"), "utf8");
    const declared = types.slice(types.indexOf("export interface SearchInstantAnswerRow"), types.indexOf("export interface SearchResponse"));
    expect(declared).not.toMatch(/american_odds/);
  });
});

describe("#14073 — the strip on the page", () => {
  const html = renderToStaticMarkup(<SearchInstantAnswerStrip answer={answer()} markets={CARDS} />);

  test("says the thing once and each market with its number", () => {
    expect(text(html)).toBe(`Marlow ${CHAMPION} 1% ${FOUR} 6% ${SEEDS} 21%`);
    expect(html).toContain('data-testid="search-instant-answer"');
    expect(html).toContain('aria-label="Marlow: the numbers"');
  });

  test("each row is a link to its market, tall enough to tap", () => {
    const links = [...html.matchAll(/<a [^>]*href="([^"]+)"[^>]*class="([^"]+)"/g)];
    expect(links.map((m) => m[1])).toEqual(["/futures/900", "/futures/901", "/futures/902"]);
    for (const m of links) expect(m[2]).toContain("min-h-[44px]");
  });

  test("light-mode design tokens only: no hex, no dark classes, no raw palette", () => {
    for (const file of ["components/SearchInstantAnswerStrip.tsx"]) {
      const source = readFileSync(join(__dirname, "..", "..", file), "utf8");
      expect(source).not.toMatch(/#[0-9a-fA-F]{3,8}\b(?!:)/);
      expect(source).not.toMatch(/\bdark:/);
      expect(source).not.toMatch(/\b(bg|text|border)-(gray|slate|zinc|neutral|white|black|red|green|blue)\b/);
    }
  });

  test("a long title wraps inside its row and the number keeps its place", () => {
    expect(html).toMatch(/min-w-0 break-words/);
    expect(html).toMatch(/flex-shrink-0[^"]*tabular-nums/);
  });

  test("the page draws it above the filters, on page one of an unfiltered search, off the live cards", () => {
    const page = readFileSync(join(__dirname, "..", "..", "app/search/page.tsx"), "utf8");
    const at = page.indexOf("<SearchInstantAnswerStrip");
    expect(at).toBeGreaterThan(0);
    expect(page.slice(at - 120, at)).toContain("currentPage === 1 && !sportFilter && !numberSearchSummary");
    expect(page.slice(at, at + 200)).toContain("answer={results.instant_answer}");
    expect(page.slice(at, at + 200)).toContain("markets={instantAnswerMarkets}");
    expect(at).toBeLessThan(page.indexOf("{/* Sport filters */}"));
    expect(page).toContain("searchAnswerMarkets(liveFutures, liveFamilies)");
    expect(page.slice(at, at + 600)).toContain('result_type: "instant_answer"');
  });
});
