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
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchInstantAnswerStrip from "@/components/SearchInstantAnswerStrip";
import { marketResults } from "@/app/search/marketResults";
import { drawnSearchMarkets, groupedRowPercentText, instantAnswerDisplay } from "@/lib/searchInstantAnswer";
import { adoptSearchPriceCards, liveSearchMarket, patchSearchFamilies, type SearchPriceBook } from "@/lib/searchFuturesStream";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import type { MarketPreviews } from "@/lib/discover/marketPreview";
import type { FeedItem, FuturesFamily, FuturesMarket, FuturesOutcome, SearchInstantAnswer } from "@/lib/types";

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
    // A served whole percent wins on the card, as on the market's page, and so here (#14071).
    const whole = { ...board(900, CHAMPION, 0.0149), top_outcomes: [row(9000, "Marlow", 0.0149, { rendered_percent: 2 })] };
    expect(instantAnswerDisplay(answer(), [whole, CARDS[1], CARDS[2]])?.rows[0].percentText).toBe("2%");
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
    expect(inside("Marlow")).toBe("2%");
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
    expect(page.slice(at, at + 200)).toContain("markets={instantAnswerDrawn.flat}");
    expect(page.slice(at, at + 200)).toContain("grouped={instantAnswerDrawn.grouped}");
    expect(at).toBeLessThan(page.indexOf("{/* Sport filters */}"));
    // Off the page's own drawn results, which are built from the live cards.
    expect(page).toContain("const markets = marketResults(liveFutures, liveFamilies, Date.now());");
    expect(page).toContain("const instantAnswerDrawn = drawnSearchMarkets(markets);");
    expect(page.slice(at, at + 600)).toContain('result_type: "instant_answer"');
  });
});

// ── The strip and a GROUP's row print one number (#14073) ─────────────────────
//
// The page draws a market one of two ways: on a card of its own (`FuturesCard`),
// or as a row of a group (`SearchFamilyCard`). Both decide a two-sided market
// favourite first, as its own page does (#14071). Before that, the group's row
// decided it from the side it leads with. Checker's replay: a board and two
// yes-or-no markets, the first heading a group; Yes 51 / No 49 re-priced to
// No 51.5 / Yes 48.5. The group's row printed Yes 49%, the strip above it Yes 48%.
//
// Every case goes through the page's own path: adopt, the hook's
// `liveSearchMarket`, `marketResults`, `drawnSearchMarkets`, then the components.

const NOW = Date.parse("2026-03-01T12:00:00Z");
const AT = (minute: number) => `2026-03-01T11:${String(minute).padStart(2, "0")}:00.000000+00:00`;

type Side = { p: number; whole?: number };

const yesNo = (id: number, name: string, yes: Side, no: Side, yesFirst: boolean, source = "kalshi"): FuturesMarket => {
  const y = row(id * 10, "Yes", yes.p, yes.whole === undefined ? {} : { rendered_percent: yes.whole });
  const n = row(id * 10 + 1, "No", no.p, no.whole === undefined ? {} : { rendered_percent: no.whole });
  return {
    id,
    name,
    status: "open",
    source,
    outcome_count: 2,
    resolution_date: null,
    mutually_exclusive: true,
    top_outcomes: yesFirst ? [y, n] : [n, y],
  } as unknown as FuturesMarket;
};

const group = (headline: FuturesMarket, members: FuturesMarket[]): FuturesFamily =>
  ({ family_key: "topic:hoops", label: "College Basketball", headline, members, more_count: 0, member_count: 1 + members.length }) as unknown as FuturesFamily;

type Leg = { id: number; p: number };

const reply = (card: FuturesMarket, legs: Leg[], minute = 10): DiscoverPriceCards =>
  ({
    items: [
      {
        type: "futures",
        data: {
          id: card.id,
          name: card.name,
          source: card.source,
          status: "open",
          outcome_revision_at: Object.fromEntries(legs.map((leg) => [String(leg.id), AT(minute)])),
          top_outcomes: legs.map((leg) => ({
            id: leg.id, name: String(leg.id), probability: leg.p, rank: null, movement: null, price_revision_at: AT(minute),
          })),
        },
      } as unknown as FeedItem,
    ],
    built_at: 1,
    dispositions: { [`futures-${card.id}`]: "updated" },
  }) as unknown as DiscoverPriceCards;

const previewOf = (card: FuturesMarket, legs: Leg[]): MarketPreviews =>
  ({
    [card.id]: {
      source: card.source,
      legs: Object.fromEntries(legs.map((leg) => [String(leg.id), { p: leg.p, observedAt: AT(30), expiresAt: NOW + 60_000 }])),
    },
  }) as unknown as MarketPreviews;

/** What the page draws for these cards after these updates: the strip, then every card. */
function drawnPage(
  served: SearchInstantAnswer, flat: FuturesMarket[], families: FuturesFamily[],
  committed: DiscoverPriceCards[] = [], previews: MarketPreviews = {},
) {
  const all = [...flat, ...families.flatMap((f) => [f.headline, ...f.members])];
  const asked = new Set(all.map((m) => m.id));
  let book: SearchPriceBook = new Map();
  for (const next of committed) book = adoptSearchPriceCards(book, all, next, asked);
  const live = (m: FuturesMarket) => liveSearchMarket(m, book, previews, NOW);
  const results = marketResults(flat.map(live), patchSearchFamilies(families, live), NOW);
  const drawn = drawnSearchMarkets(results);
  const rows = [...results.open, ...results.other, ...results.past];
  const html = renderToStaticMarkup(
    <div>
      <SearchInstantAnswerStrip answer={served} markets={drawn.flat} grouped={drawn.grouped} />
      {rows.map(({ market, family }) =>
        family ? <SearchFamilyCard key={market.id} family={family} /> : <FuturesCard key={market.id} market={market} showSport />,
      )}
    </div>,
  );
  /** The strip's number for this market, or undefined when the strip has no such row. */
  const strip = (id: number) =>
    html.match(new RegExp(`data-testid="search-instant-answer-row-${id}"[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`))?.[1];
  /** The number a group's row prints for this side of this market. */
  const inGroup = (id: number, side: string) => {
    const link = html.match(new RegExp(`<a href="/futures/${id}"[^>]*class="flex flex-wrap[\\s\\S]*?</a>`))?.[0];
    if (!link) return undefined;
    return link.match(new RegExp(`<span class="font-medium">${side}</span>[\\s\\S]*?tabular-nums">([^<]+)</span>`))?.[1];
  };
  /** The number a market's own card prints for this side. */
  const onCard = (side: string) =>
    html.match(new RegExp(`data-outcome-label="true"[^>]*>${side}</span>[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`))?.[1];
  return { html, drawn, strip, inGroup, onCard };
}

const MAKES = "Will Marlow make the NCAA Tournament?";
const REACHES = "Will Marlow reach the NCAA Tournament Final Four?";

const stripOf = (ids: number[]): SearchInstantAnswer =>
  answer({
    rows: [
      { market_id: 900, outcome_id: 9000, label: CHAMPION, probability: 0.014 },
      ...ids.map((id) => ({ market_id: id, outcome_id: id * 10, label: id === 905 ? MAKES : REACHES, probability: 0.5 })),
    ],
  });

describe("#14073 — the strip and a group's row print one number for one outcome", () => {
  describe.each(["kalshi", "polymarket"])("%s", (source) => {
    describe.each([
      ["Yes listed first", true],
      ["No listed first", false],
    ])("%s", (_name, yesFirst) => {
      const cards = () => {
        const head = yesNo(905, MAKES, { p: 0.51 }, { p: 0.49 }, yesFirst, source);
        const member = yesNo(906, REACHES, { p: 0.51 }, { p: 0.49 }, yesFirst, source);
        return { head, member, board: board(900, CHAMPION, 0.014) };
      };
      const moved = (card: FuturesMarket) => [{ id: card.id * 10 + 1, p: 0.515 }, { id: card.id * 10, p: 0.485 }];

      test("Checker's replay: Yes 51 / No 49 re-priced to No 51.5 / Yes 48.5, on the group's headline and its member", () => {
        const { head, member, board: champion } = cards();
        const shown = drawnPage(
          stripOf([905, 906]), [champion], [group(head, [member])],
          [reply(head, moved(head)), reply(member, moved(member))],
        );
        for (const id of [905, 906]) {
          expect(shown.inGroup(id, "Yes")).toBeDefined();
          expect(shown.strip(id)).toBe(shown.inGroup(id, "Yes"));
          // The two sides the group prints are a whole.
          expect(parseInt(shown.inGroup(id, "Yes")!, 10) + parseInt(shown.inGroup(id, "No")!, 10)).toBe(100);
        }
      });

      test("the same re-pricing arriving as a preview, and as a preview over a committed price", () => {
        const { head, member, board: champion } = cards();
        const previewed = drawnPage(
          stripOf([905, 906]), [champion], [group(head, [member])], [],
          { ...previewOf(head, moved(head)), ...previewOf(member, moved(member)) },
        );
        const over = drawnPage(
          stripOf([905, 906]), [champion], [group(head, [member])],
          [reply(head, [{ id: 9051, p: 0.535 }, { id: 9050, p: 0.465 }])],
          previewOf(head, moved(head)),
        );
        for (const shown of [previewed, over]) {
          expect(shown.inGroup(905, "Yes")).toBeDefined();
          expect(shown.strip(905)).toBe(shown.inGroup(905, "Yes"));
          expect(shown.strip(906)).toBe(shown.inGroup(906, "Yes"));
        }
      });

      test("as served, before any update", () => {
        const { head, member, board: champion } = cards();
        const shown = drawnPage(stripOf([905, 906]), [champion], [group(head, [member])]);
        expect(shown.inGroup(905, "Yes")).toBe("51%");
        expect(shown.strip(905)).toBe("51%");
        expect(shown.strip(906)).toBe("51%");
      });

      test("every half point from 0.5% to 99.5%, re-priced after serving: the strip is the group's Yes", () => {
        const seen = new Set<string>();
        for (let half = 1; half < 200; half += 1) {
          const yes = half / 200;
          const no = Math.round((1 - yes) * 1000) / 1000;
          const { head, member, board: champion } = cards();
          const shown = drawnPage(
            stripOf([905, 906]), [champion], [group(head, [member])],
            [
              reply(head, [{ id: 9050, p: yes }, { id: 9051, p: no }]),
              reply(member, [{ id: 9060, p: yes }, { id: 9061, p: no }]),
            ],
          );
          for (const id of [905, 906]) {
            const printed = shown.inGroup(id, "Yes");
            if (printed === undefined) throw new Error(`no two-sided row for ${id} at ${yes}`);
            expect([yes, id, shown.strip(id)]).toEqual([yes, id, printed]);
            seen.add(printed);
          }
        }
        // The sweep printed the whole range, not one clamped value.
        expect(seen.size).toBeGreaterThan(90);
      });

      test("served whole percents on both sides are what the group prints, and so what the strip prints", () => {
        // 0.485 the server rounded to 48 with its own pair rule: the group reads it.
        const head = yesNo(905, MAKES, { p: 0.485, whole: 48 }, { p: 0.515, whole: 52 }, yesFirst, source);
        const shown = drawnPage(stripOf([905]), [board(900, CHAMPION, 0.014)], [group(head, [])]);
        expect(shown.inGroup(905, "Yes")).toBe("48%");
        expect(shown.strip(905)).toBe("48%");
        // On one side only, the group derives the pair, and the strip with it.
        const half = yesNo(905, MAKES, { p: 0.485, whole: 48 }, { p: 0.515 }, yesFirst, source);
        const derived = drawnPage(stripOf([905]), [board(900, CHAMPION, 0.014)], [group(half, [])]);
        expect(derived.inGroup(905, "Yes")).toBeDefined();
        expect(derived.strip(905)).toBe(derived.inGroup(905, "Yes"));
      });

      test("the same market on a card of its own keeps the card's number: every half point", () => {
        for (let half = 1; half < 200; half += 1) {
          const yes = half / 200;
          const no = Math.round((1 - yes) * 1000) / 1000;
          const flat = yesNo(905, MAKES, { p: 0.51 }, { p: 0.49 }, yesFirst, source);
          const shown = drawnPage(
            stripOf([905]), [board(900, CHAMPION, 0.014), flat], [],
            [reply(flat, [{ id: 9050, p: yes }, { id: 9051, p: no }])],
          );
          const printed = shown.onCard("Yes");
          if (printed === undefined) throw new Error(`no card row at ${yes}`);
          expect([yes, shown.strip(905)]).toEqual([yes, printed]);
        }
      });

      test.each([
        ["sent with whole percents", 51, 49],
        ["sent without them", undefined, undefined],
      ])("a card of its own, a group's row and the strip say one number after a live price, %s: every half point, both sides (#14071)", (_sent, wholeYes, wholeNo) => {
        for (let half = 1; half < 200; half += 1) {
          const yes = half / 200;
          const no = Math.round((1 - yes) * 1000) / 1000;
          const served = (id: number, name: string) => yesNo(id, name, { p: 0.51, whole: wholeYes }, { p: 0.49, whole: wholeNo }, yesFirst, source);
          const [head, member, champion] = [served(905, MAKES), served(906, REACHES), board(900, CHAMPION, 0.014)];
          const priced = (card: FuturesMarket) => reply(card, [{ id: card.id * 10, p: yes }, { id: card.id * 10 + 1, p: no }]);
          const alone = drawnPage(stripOf([905]), [champion, head], [], [priced(head)]);
          const said = [alone.onCard("Yes"), alone.onCard("No")];
          if (said.includes(undefined)) throw new Error(`no card rows at ${yes}`);
          expect([yes, alone.strip(905)]).toEqual([yes, said[0]]);
          const grouped = drawnPage(stripOf([905, 906]), [champion], [group(head, [member])], [priced(head), priced(member)]);
          for (const id of [905, 906]) {
            expect([yes, id, grouped.inGroup(id, "Yes"), grouped.inGroup(id, "No")]).toEqual([yes, id, ...said]);
            expect([yes, id, grouped.strip(id)]).toEqual([yes, id, said[0]]);
          }
        }
      });
    });
  });

  test("a board drawn as a group's row: the strip prints the number the row prints for the named option", () => {
    const champion = {
      ...board(900, CHAMPION, 0.0149),
      mutually_exclusive: true,
      top_outcomes: [
        row(9000, "Marlow", 0.0149, { query_match: true, matched_rank: 31, rendered_percent: 2 }),
        row(1, "Lakeside", 0.265, { rendered_percent: 27 }),
        row(2, "Hillside", 0.11, { rendered_percent: 11 }),
      ],
      matched_outcome: { id: 9000, name: "Marlow", probability: 0.0149, rank: 31, entity_id: null },
    } as unknown as FuturesMarket;
    const four = board(901, FOUR, 0.06);
    const shown = drawnPage(answer({ rows: answer().rows.slice(0, 2) }), [], [group(champion, [four])]);
    const row900 = shown.html.match(/<a href="\/futures\/900"[^>]*class="flex flex-wrap[\s\S]*?<\/a>/)?.[0] ?? "";
    const named = row900.match(/data-testid="search-answer-matched"[\s\S]*?tabular-nums[^>]*>([^<]+)<\/span>/)?.[1];
    expect(named).toBeDefined();
    expect(shown.strip(900)).toBe(named);
  });

  test("which rule a market gets is which card draws it", () => {
    const head = yesNo(905, MAKES, { p: 0.485 }, { p: 0.515 }, true);
    const member = yesNo(906, REACHES, { p: 0.485 }, { p: 0.515 }, true);
    const champion = board(900, CHAMPION, 0.014);
    // In a group: both are the group's rows, and the board is a card of its own.
    const grouped = drawnSearchMarkets(marketResults([champion, head], [group(head, [member])], NOW));
    expect(grouped.flat.map((m) => m.id)).toEqual([900]);
    expect(grouped.grouped.map((m) => m.id)).toEqual([905, 906]);
    // A group the page cannot draw as one (a member already closed) is drawn as cards.
    const closed = { ...member, status: "closed" } as FuturesMarket;
    const apart = drawnSearchMarkets(marketResults([champion], [group(head, [closed])], NOW));
    expect(apart.grouped).toEqual([]);
    expect(apart.flat.map((m) => m.id).sort()).toEqual([900, 905, 906]);
    // A pair reads the same in a group and on a card (#14071), and the strip with it.
    expect(instantAnswerDisplay(stripOf([905]), [champion], [head])?.rows[1].percentText).toBe("48%");
    expect(instantAnswerDisplay(stripOf([905]), [champion, head], [])?.rows[1].percentText).toBe("48%");
    expect(groupedRowPercentText(head, 9050)).toBe("48%");
    expect(groupedRowPercentText(head, 9051)).toBe("52%");
    // So does a pair served with whole percents: both print what was served.
    const odd = yesNo(905, MAKES, { p: 0.485, whole: 49 }, { p: 0.515, whole: 51 }, true);
    expect(instantAnswerDisplay(stripOf([905]), [champion], [odd])?.rows[1].percentText).toBe("49%");
    expect(instantAnswerDisplay(stripOf([905]), [champion, odd], [])?.rows[1].percentText).toBe("49%");
    // A percent served on one side only still tells the two apart: the group's row
    // shares one hundred from it. The strip follows the card that draws the market.
    const half = yesNo(905, MAKES, { p: 0.485, whole: 49 }, { p: 0.515 }, true);
    const [first, second] = stripOf([905]).rows;
    const aboutNo = answer({ rows: [first, { ...second, outcome_id: 9051 }] });
    expect(instantAnswerDisplay(aboutNo, [champion], [half])?.rows[1].percentText).toBe("51%");
    expect(instantAnswerDisplay(aboutNo, [champion, half], [])?.rows[1].percentText).toBe("52%");
  });

  test("a two-rung ladder in a group leads with its answer rung, and the function reads the same pair", () => {
    // The group's row leads a threshold ladder with the rung nearest even (#8834),
    // not its first row, and prints that side first.
    const ladder = {
      id: 907,
      name: "Marlow wins by how many?",
      status: "open",
      source: "kalshi",
      outcome_count: 2,
      resolution_date: null,
      mutually_exclusive: true,
      top_outcomes: [row(9070, "Above 3.5", 0.485), row(9071, "Above 4.5", 0.515)],
    } as unknown as FuturesMarket;
    const html = renderToStaticMarkup(<SearchFamilyCard family={group(ladder, [])} />);
    const printed = (side: string) =>
      html.match(new RegExp(`<span class="font-medium">${side}</span>[\\s\\S]*?tabular-nums">([^<]+)</span>`))?.[1];
    expect(printed("Above 3.5")).toBeDefined();
    expect(groupedRowPercentText(ladder, 9070)).toBe(printed("Above 3.5"));
    expect(groupedRowPercentText(ladder, 9071)).toBe(printed("Above 4.5"));
    expect(parseInt(printed("Above 3.5")!, 10) + parseInt(printed("Above 4.5")!, 10)).toBe(100);
  });

  test("a group's row that prints no pair gives the strip the card's rule, never a blank", () => {
    // Three options: the group prints the leader, not a pair.
    const three = { ...board(901, FOUR, 0.06), outcome_count: 3 } as FuturesMarket;
    expect(groupedRowPercentText(three, 9010)).toBe("6%");
    // An option the row does not hold has no number.
    expect(groupedRowPercentText(three, 424242)).toBeNull();
  });
});
