/**
 * #14073 — the named option's words stay true while the page re-prices live.
 *
 * A Search card is re-priced in place while it is open (#10090): `price-cards`
 * answers, `adoptSearchPriceCards` keeps the newest price per option, and
 * `patchSearchFutures` writes those prices onto the rows the reader is looking
 * at. Three things the server stamped from the served price were left as they
 * were, and each printed a stale fact beside a fresh one:
 *
 *   - the option's place (`#2 of 3` after it had moved first, or last);
 *   - its number, restored from the first answer when the newer row said the
 *     price was withheld (null) or had no reading (zero);
 *   - the whole percent the server rounded the old price to (`rendered_percent`),
 *     which outranks the row's price wherever it is read, so a row moved to 3%
 *     went on printing 2%.
 *
 * Every case here goes through the page's own path: adopt, patch,
 * `marketResults`, then the component. Replacing a row by hand skips the patch,
 * which is where all three went wrong. Every name and number is invented.
 */

import { renderToStaticMarkup } from "react-dom/server";
import FuturesCard from "@/components/FuturesCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchMatchedOutcomeLine from "@/components/SearchMatchedOutcomeLine";
import { marketResults } from "@/app/search/marketResults";
import { readFileSync } from "fs";
import { join } from "path";
import {
  adoptSearchPriceCards,
  liveSearchMarket,
  overlaySearchMarketPreview,
  patchSearchFamilies,
  patchSearchFutures,
  type SearchPriceBook,
} from "@/lib/searchFuturesStream";
import type { DiscoverPriceCards } from "@/lib/discover/priceRefresh";
import type { MarketPreviews } from "@/lib/discover/marketPreview";
import type { FeedItem, FuturesFamily, FuturesMarket, FuturesOutcome } from "@/lib/types";

const NOW = Date.parse("2026-03-01T12:00:00Z");
const AT = (minute: number) => `2026-03-01T11:${String(minute).padStart(2, "0")}:00.000000+00:00`;

const row = (id: number, name: string, probability: number | null, more: object = {}) =>
  ({ id, name, probability, movement: null, american_odds: null, is_winner: null, ...more }) as unknown as FuturesOutcome;

const market = (id: number, name: string, rows: FuturesOutcome[], more: object = {}): FuturesMarket =>
  ({
    id,
    name,
    status: "open",
    source: "kalshi",
    outcome_count: rows.length,
    resolution_date: null,
    mutually_exclusive: true,
    top_outcomes: rows,
    ...more,
  }) as unknown as FuturesMarket;

/** A whole board of three: the named option second, as the server leads the card with it. */
const three = (): FuturesMarket =>
  market(
    900,
    "Riverton Cup Winner",
    [
      row(7, "Marlow", 0.3, { query_match: true, matched_rank: 2 }),
      row(1, "Lakeside", 0.45),
      row(2, "Hillside", 0.25),
    ],
    { matched_outcome: { id: 7, name: "Marlow", probability: 0.3, rank: 2, entity_id: null } },
  );

/** Five rows of a board of 74: the named option fourth, three of the rows ahead of it. */
const field = (): FuturesMarket =>
  market(
    901,
    "Men's 2030 College Basketball Champion",
    [
      row(7, "Marlow", 0.07, { query_match: true, matched_rank: 4 }),
      row(1, "Lakeside", 0.265),
      row(2, "Hillside", 0.11),
      row(3, "Eastmere", 0.09),
      row(4, "Northgate", 0.05),
    ],
    { outcome_count: 74, matched_outcome: { id: 7, name: "Marlow", probability: 0.07, rank: 4, entity_id: null } },
  );

/** The card as the server builds it: every row with the whole percent it rounded to. */
const stamped = (id = 902): FuturesMarket =>
  market(
    id,
    "Women's 2030 College Basketball Champion",
    [
      row(7, "Marlow", 0.02173913, { query_match: true, matched_rank: 7, rendered_percent: 2 }),
      row(1, "Lakeside", 0.32608696, { rendered_percent: 33 }),
      row(2, "Hillside", 0.2173913, { rendered_percent: 22 }),
      row(3, "Eastmere", 0.16304348, { rendered_percent: 16 }),
      row(4, "Northgate", 0.10869565, { rendered_percent: 11 }),
    ],
    { outcome_count: 7, matched_outcome: { id: 7, name: "Marlow", probability: 0.02173913, rank: 7, entity_id: null } },
  );

type Leg = { id: number; p: number | null; at?: number };

/**
 * One `price-cards` answer for a card, with the card's own id and source.
 * `dated` is the route's `outcome_revision_at`: the revision minute of options
 * the answer dates without pricing (it prices its top three and dates them all).
 * `ranks` numbers the priced options 1, 2, 3 in the order given, as the route
 * does: that is its statement that these are the board's top options.
 */
const answer = (
  card: FuturesMarket, legs: Leg[], dated: Record<number, number> = {}, ranks = false,
): DiscoverPriceCards => {
  const item = {
    type: "futures",
    data: {
      id: card.id,
      name: card.name,
      source: card.source,
      status: "open",
      outcome_revision_at: Object.fromEntries([
        ...legs.map((leg) => [String(leg.id), AT(leg.at ?? 10)]),
        ...Object.entries(dated).map(([id, minute]) => [String(id), AT(minute)]),
      ]),
      top_outcomes: legs.map((leg, index) => ({
        id: leg.id,
        name: String(leg.id),
        probability: leg.p,
        rank: ranks ? index + 1 : null,
        movement: null,
        price_revision_at: AT(leg.at ?? 10),
      })),
    },
  } as unknown as FeedItem;
  return {
    items: [item],
    built_at: 1,
    dispositions: { [`futures-${card.id}`]: "updated" },
  } as unknown as DiscoverPriceCards;
};

/** A reply in the route's own shape: its top options, ranked 1, 2, 3. */
const ranked = (card: FuturesMarket, legs: Leg[], dated: Record<number, number> = {}): DiscoverPriceCards =>
  answer(card, legs, dated, true);

const family = (headline: FuturesMarket, members: FuturesMarket[] = []): FuturesFamily =>
  ({ family_key: "topic:hoops", label: "College Basketball", headline, members, more_count: 0, member_count: 1 + members.length }) as unknown as FuturesFamily;

const text = (html: string): string =>
  html
    .replace(/<[^>]*>/g, " ")
    .replace(/&gt;/g, ">")
    .replace(/&lt;/g, "<")
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();

/** A page holding these cards, fed these answers in order: what it then draws. */
function page(flat: FuturesMarket[], families: FuturesFamily[], answers: DiscoverPriceCards[]) {
  const all = [...flat, ...families.flatMap((f) => [f.headline, ...f.members])];
  const asked = new Set(all.map((m) => m.id));
  let book: SearchPriceBook = new Map();
  for (const next of answers) book = adoptSearchPriceCards(book, all, next, asked);
  const patch = (m: FuturesMarket) => patchSearchFutures(m, book);
  const drawn = marketResults(flat.map(patch), patchSearchFamilies(families, patch), NOW).open;
  return {
    book,
    drawn,
    /** The line above the flat card of this market. */
    line: (id: number) => {
      const hit = drawn.find((r) => r.market.id === id && !r.family);
      return hit ? text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={hit.market} />)) : null;
    },
    /** What the flat card of this market prints in the row of the named option. */
    inside: (id: number, name: string) => {
      const hit = drawn.find((r) => r.market.id === id && !r.family);
      if (!hit) return null;
      const html = renderToStaticMarkup(<FuturesCard market={hit.market} showSport />);
      const found = html.match(
        new RegExp(`data-outcome-label="true"[^>]*>${name}</span>[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`),
      );
      return found ? text(found[1]) : null;
    },
    /**
     * The flat card's rows in screen order, each with the place badge it prints
     * ("" when it prints none). Read off the badge span's class signature and
     * bound to the row's own label, as #8863's suite does, so the right digits
     * on the wrong rows cannot pass.
     */
    badges: (id: number): [string, string][] => {
      const hit = drawn.find((r) => r.market.id === id && !r.family);
      if (!hit) throw new Error(`no flat card for market ${id}`);
      const html = renderToStaticMarkup(<FuturesCard market={hit.market} showSport />);
      const found = [
        ...html.matchAll(
          /<span class="[^"]*w-5 h-5 flex items-center justify-center text-\[10px\][^"]*">(\d*)<\/span>[\s\S]*?data-outcome-label[^>]*>([^<]+)<\/span>/g,
        ),
      ].map(([, badge, label]) => [label, badge] as [string, string]);
      if (found.length === 0) throw new Error("no badge rows rendered: the extractor is blind");
      return found;
    },
    /** The family card whose headline is this market. */
    card: (id: number) => {
      const hit = drawn.find((r) => r.market.id === id && r.family);
      return hit?.family ? text(renderToStaticMarkup(<SearchFamilyCard family={hit.family} />)) : null;
    },
    market: (id: number) =>
      drawn.flatMap((r) => (r.family ? [r.family.headline, ...r.family.members] : [r.market])).find((m) => m.id === id)!,
  };
}

describe("#14073 — the option's place follows the live order", () => {
  test("as served it is second of three", () => {
    expect(page([three()], [], []).line(900)).toBe("Marlow · 30% #2 of 3");
  });

  test("moved first, no place is printed: the card now leads with it", () => {
    const shown = page([three()], [], [answer(three(), [{ id: 7, p: 0.5, at: 11 }])]);
    expect(shown.line(900)).toBe("Marlow · 50%");
    expect(shown.market(900).matched_outcome).toMatchObject({ probability: 0.5, rank: 1 });
    expect(shown.market(900).top_outcomes![0].matched_rank).toBe(1);
  });

  test("then moved last, it is third of three", () => {
    const shown = page([three()], [], [
      answer(three(), [{ id: 7, p: 0.5, at: 11 }]),
      answer(three(), [{ id: 7, p: 0.1, at: 12 }]),
    ]);
    expect(shown.line(900)).toBe("Marlow · 10% #3 of 3");
    expect(shown.market(900).top_outcomes![0].matched_rank).toBe(3);
  });

  test("an older revision changes nothing", () => {
    const shown = page([three()], [], [
      answer(three(), [{ id: 7, p: 0.1, at: 12 }]),
      answer(three(), [{ id: 7, p: 0.5, at: 11 }]),
    ]);
    expect(shown.line(900)).toBe("Marlow · 10% #3 of 3");
  });

  test("the others moving past it moves its place too, its own price untouched", () => {
    expect(page([three()], [], [answer(three(), [{ id: 1, p: 0.2 }])]).line(900)).toBe("Marlow · 30%");
    expect(page([three()], [], [answer(three(), [{ id: 2, p: 0.4 }])]).line(900)).toBe("Marlow · 30% #3 of 3");
  });

  test("a tie above it is not two places: the server's rule counts only higher prices", () => {
    expect(page([three()], [], [answer(three(), [{ id: 2, p: 0.3 }])]).line(900)).toBe("Marlow · 30% #2 of 3");
  });

  test("an option whose price is withheld is ahead of nothing", () => {
    expect(page([three()], [], [answer(three(), [{ id: 1, p: null }])]).line(900)).toBe("Marlow · 30%");
  });

  test("the family row moves with the same patch", () => {
    const shown = page([], [family(three())], [answer(three(), [{ id: 7, p: 0.5, at: 11 }])]);
    expect(shown.card(900)).toContain("Marlow · 50%");
    expect(shown.card(900)).not.toContain("leads");
  });
});

describe("#14073 — part of a board: the place is corrected when it can be, left out when it cannot", () => {
  test("as served", () => {
    expect(page([field()], [], []).line(901)).toBe("Marlow · 7% #4 of 74");
  });

  test("a leader that moves and stays ahead changes nothing about its place", () => {
    expect(page([field()], [], [answer(field(), [{ id: 1, p: 0.3 }])]).line(901)).toBe("Marlow · 7% #4 of 74");
  });

  test("a row seen to fall behind it lifts it one place; one seen to pass it drops it one", () => {
    expect(page([field()], [], [answer(field(), [{ id: 3, p: 0.06 }])]).line(901)).toBe("Marlow · 7% #3 of 74");
    expect(page([field()], [], [answer(field(), [{ id: 4, p: 0.08 }])]).line(901)).toBe("Marlow · 7% #5 of 74");
    expect(
      page([field()], [], [answer(field(), [{ id: 3, p: 0.06 }, { id: 4, p: 0.08 }])]).line(901),
    ).toBe("Marlow · 7% #4 of 74");
  });

  test("a row whose price is withheld is no longer ahead of it", () => {
    expect(page([field()], [], [answer(field(), [{ id: 2, p: null }])]).line(901)).toBe("Marlow · 7% #3 of 74");
  });

  test("its own price falling leaves the place out: rows the card does not hold may lie between", () => {
    const shown = page([field()], [], [answer(field(), [{ id: 7, p: 0.06 }])]);
    expect(shown.line(901)).toBe("Marlow · 6%");
    expect(shown.market(901).matched_outcome).toMatchObject({ probability: 0.06, rank: null });
    expect(shown.market(901).top_outcomes![0].matched_rank).toBeNull();
  });

  test("its own price rising is a known move when every option ahead of it is on the card", () => {
    // Fourth, with three rows ahead of it on the card: nothing the card does not
    // hold was above its old price, so nothing unseen is above its new one.
    const third = page([field()], [], [answer(field(), [{ id: 7, p: 0.1 }])]);
    expect(third.line(901)).toBe("Marlow · 10% #3 of 74");
    expect(third.market(901).matched_outcome).toMatchObject({ probability: 0.1, rank: 3 });
    expect(page([field()], [], [answer(field(), [{ id: 7, p: 0.12 }])]).line(901)).toBe("Marlow · 12% #2 of 74");
    expect(page([field()], [], [answer(field(), [{ id: 7, p: 0.3 }])]).line(901)).toBe("Marlow · 30%");
    // ... and with another row moving in the same answer.
    expect(
      page([field()], [], [answer(field(), [{ id: 7, p: 0.1 }, { id: 4, p: 0.2 }])]).line(901),
    ).toBe("Marlow · 10% #4 of 74");
  });

  test("its own price rising with unseen options ahead of it leaves the place out", () => {
    // Seventh of seven with four rows on the card ahead of it: two more are not held.
    const shown = page([stamped()], [], [answer(stamped(), [{ id: 7, p: 0.12 }])]);
    expect(shown.line(902)).toBe("Marlow · 12%");
    expect(shown.market(902).matched_outcome).toMatchObject({ rank: null });
  });

  test("and it comes back when the price does: the place is read against the served answer", () => {
    const shown = page([field()], [], [
      answer(field(), [{ id: 7, p: 0.1, at: 11 }]),
      answer(field(), [{ id: 7, p: 0.07, at: 12 }]),
    ]);
    expect(shown.line(901)).toBe("Marlow · 7% #4 of 74");
  });

  test("a provisional preview on top of a committed price keeps the same books", () => {
    const committed = page([field()], [], [answer(field(), [{ id: 3, p: 0.06 }])]);
    const previews = {
      901: { source: "kalshi", legs: { "4": { p: 0.08, observedAt: AT(30), expiresAt: NOW + 60_000 } } },
    } as unknown as MarketPreviews;
    const live = overlaySearchMarketPreview(committed.market(901), previews, NOW, committed.book);
    expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={live} />))).toBe("Marlow · 7% #4 of 74");
    const own = {
      901: { source: "kalshi", legs: { "7": { p: 0.2, observedAt: AT(30), expiresAt: NOW + 60_000 } } },
    } as unknown as MarketPreviews;
    const moved = overlaySearchMarketPreview(committed.market(901), own, NOW, committed.book);
    expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={moved} />))).toBe("Marlow · 20% #2 of 74");
    const fell = {
      901: { source: "kalshi", legs: { "7": { p: 0.055, observedAt: AT(30), expiresAt: NOW + 60_000 } } },
    } as unknown as MarketPreviews;
    const lower = overlaySearchMarketPreview(committed.market(901), fell, NOW, committed.book);
    expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={lower} />))).toBe("Marlow · 6%");
    expect(lower.top_outcomes![0].matched_rank).toBeNull();
  });
});

describe("#14073 — a preview over a committed price reads the place against the served board", () => {
  // The page draws a card in two steps: committed prices, then any provisional
  // preview over them. The second step was handed only the committed card. A row
  // committed from fourth to third and then previewed back at its served price
  // read as a fall from third, a place nothing vouches for, so both fourth-place
  // labels vanished from a board whose ids, prices and order were the served
  // board's again. Every case here goes through `liveSearchMarket`, the one
  // function the page's hook calls for both steps.
  const SERVED: [string, string][] = [
    ["Lakeside", "1"],
    ["Hillside", "2"],
    ["Eastmere", "3"],
    ["Marlow", "4"],
    ["Northgate", "5"],
  ];

  const preview = (legs: { id: number; p: number }[], expiresAt = NOW + 60_000) =>
    ({
      901: {
        source: "kalshi",
        legs: Object.fromEntries(legs.map((leg) => [String(leg.id), { p: leg.p, observedAt: AT(30), expiresAt }])),
      },
    }) as unknown as MarketPreviews;

  /** `field()` with these answers committed and this preview live, as the page draws it. */
  const live = (committed: Leg[], previewed: { id: number; p: number }[], expiresAt?: number) => {
    const served = field();
    let book: SearchPriceBook = new Map();
    if (committed.length) book = adoptSearchPriceCards(book, [served], answer(served, committed), new Set([served.id]));
    const market = liveSearchMarket(served, book, previewed.length ? preview(previewed, expiresAt) : {}, NOW);
    const html = renderToStaticMarkup(<FuturesCard market={market} showSport />);
    const badges = [
      ...html.matchAll(
        /<span class="[^"]*w-5 h-5 flex items-center justify-center text-\[10px\][^"]*">(\d*)<\/span>[\s\S]*?data-outcome-label[^>]*>([^<]+)<\/span>/g,
      ),
    ].map(([, badge, label]) => [label, badge] as [string, string]);
    if (badges.length === 0) throw new Error("no badge rows rendered: the extractor is blind");
    return {
      market,
      line: text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={market} />)),
      badges,
      prices: market.top_outcomes!.map((o) => [o.id, o.probability]),
    };
  };

  const servedPrices = field().top_outcomes!.map((o) => [o.id, o.probability]);

  test.each([
    ["a rise", 0.1, "Marlow · 10% #3 of 74"],
    ["a fall", 0.06, "Marlow · 6%"],
  ])("%s is committed on the named row, then a preview returns it to the served price: fourth again, twice", (_why, p, committedLine) => {
    expect(live([{ id: 7, p, at: 11 }], []).line).toBe(committedLine);
    const back = live([{ id: 7, p, at: 11 }], [{ id: 7, p: 0.07 }]);
    expect(back.prices).toEqual(servedPrices);
    expect(back.line).toBe("Marlow · 7% #4 of 74");
    expect(back.badges).toEqual(SERVED);
    expect(back.market.matched_outcome).toMatchObject({ probability: 0.07, rank: 4 });
  });

  test("the sibling control: a neighbour is committed past it, then previewed back", () => {
    expect(live([{ id: 3, p: 0.06, at: 11 }], []).line).toBe("Marlow · 7% #3 of 74");
    const back = live([{ id: 3, p: 0.06, at: 11 }], [{ id: 3, p: 0.09 }]);
    expect(back.prices).toEqual(servedPrices);
    expect(back.line).toBe("Marlow · 7% #4 of 74");
    expect(back.badges).toEqual(SERVED);
  });

  test("both at once: the named row and a neighbour committed away, both previewed back", () => {
    const back = live([{ id: 7, p: 0.06, at: 11 }, { id: 3, p: 0.2, at: 11 }], [{ id: 7, p: 0.07 }, { id: 3, p: 0.09 }]);
    expect(back.prices).toEqual(servedPrices);
    expect(back.line).toBe("Marlow · 7% #4 of 74");
    expect(back.badges).toEqual(SERVED);
  });

  test.each([
    ["a committed rise previewed below the served price", [{ id: 7, p: 0.1, at: 11 }], [{ id: 7, p: 0.055 }], "Marlow · 6%"],
    ["a committed fall with only a neighbour previewed", [{ id: 7, p: 0.06, at: 11 }], [{ id: 3, p: 0.2 }], "Marlow · 6%"],
    ["nothing committed and a fall previewed", [], [{ id: 7, p: 0.04 }], "Marlow · 4%"],
    ["a committed fall previewed lower still", [{ id: 7, p: 0.06, at: 11 }], [{ id: 7, p: 0.04 }], "Marlow · 4%"],
  ] as [string, Leg[], { id: number; p: number }[], string][])(
    "a place that is truly not known stays blank: %s",
    (_why, committed, previewed, line) => {
      const shown = live(committed, previewed);
      expect(shown.line).toBe(line);
      expect(shown.badges.find(([name]) => name === "Marlow")).toEqual(["Marlow", ""]);
      expect(shown.market.matched_outcome).toMatchObject({ rank: null });
      const digits = shown.badges.map(([, badge]) => badge).filter(Boolean);
      expect(new Set(digits).size).toBe(digits.length);
    },
  );

  test("a committed fall previewed above the served price is a known rise from the served board", () => {
    const shown = live([{ id: 7, p: 0.06, at: 11 }], [{ id: 7, p: 0.1 }]);
    expect(shown.line).toBe("Marlow · 10% #3 of 74");
    expect(shown.badges.find(([name]) => name === "Marlow")).toEqual(["Marlow", "3"]);
  });

  test("a committed rise with a neighbour previewed past it counts both against the served board", () => {
    const shown = live([{ id: 7, p: 0.1, at: 11 }], [{ id: 4, p: 0.2 }]);
    expect(shown.line).toBe("Marlow · 10% #4 of 74");
    expect(shown.badges).toEqual([
      ["Lakeside", "1"],
      ["Northgate", "2"],
      ["Hillside", "3"],
      ["Marlow", "4"],
      ["Eastmere", "5"],
    ]);
  });

  test("when the preview expires the card is the committed card again", () => {
    const expired = live([{ id: 7, p: 0.1, at: 11 }], [{ id: 7, p: 0.07 }], NOW - 1);
    expect(expired.line).toBe("Marlow · 10% #3 of 74");
    expect(expired.badges.find(([name]) => name === "Marlow")).toEqual(["Marlow", "3"]);
  });

  test("a preview older than the committed price it would replace changes nothing", () => {
    // Committed at minute 40, after the preview's minute 30.
    const shown = live([{ id: 7, p: 0.1, at: 40 }], [{ id: 7, p: 0.07 }]);
    expect(shown.line).toBe("Marlow · 10% #3 of 74");
  });

  test("with nothing committed and nothing previewed the card is the served card itself", () => {
    const served = field();
    expect(liveSearchMarket(served, new Map(), {}, NOW)).toBe(served);
  });

  test("the page's hook draws every card through that one function", () => {
    const hook = readFileSync(join(__dirname, "..", "..", "hooks", "useSearchPriceStream.ts"), "utf8");
    expect(hook).toContain("liveSearchMarket(market, marketBook, marketPreviewsState.states, marketPreviewsState.now)");
    // Composing the two steps by hand is how the served card went missing.
    expect(hook).not.toMatch(/overlaySearchMarketPreview|patchSearchFutures\b/);
  });
});

describe("#14073 — the card's own place badges say what the line says", () => {
  // The card sorts its rows by price and badges each with its index, except the
  // named option's row, which it badges with `matched_rank`. A row left holding
  // the served digit after its price moved sat third in the list badged "4",
  // above a row badged "4" from its index: two fourth places on one card.
  const digits = (rows: [string, string][]) => rows.map(([, badge]) => badge).filter((badge) => badge !== "");
  const noPlaceTwice = (rows: [string, string][]) => expect(new Set(digits(rows)).size).toBe(digits(rows).length);

  const SERVED: [string, string][] = [
    ["Lakeside", "1"],
    ["Hillside", "2"],
    ["Eastmere", "3"],
    ["Marlow", "4"],
    ["Northgate", "5"],
  ];

  test("as served: fourth on the line and fourth on its row", () => {
    const shown = page([field()], [], []);
    expect(shown.line(901)).toBe("Marlow · 7% #4 of 74");
    expect(shown.badges(901)).toEqual(SERVED);
  });

  test("its price rises past the row above: third on the line, third on its row, one fourth place", () => {
    const shown = page([field()], [], [answer(field(), [{ id: 7, p: 0.1 }])]);
    expect(shown.line(901)).toBe("Marlow · 10% #3 of 74");
    expect(shown.badges(901)).toEqual([
      ["Lakeside", "1"],
      ["Hillside", "2"],
      ["Marlow", "3"],
      ["Eastmere", "4"],
      ["Northgate", "5"],
    ]);
  });

  test("and when the original order returns, so do the line and every badge", () => {
    const shown = page([field()], [], [
      answer(field(), [{ id: 7, p: 0.1, at: 11 }]),
      answer(field(), [{ id: 7, p: 0.07, at: 12 }]),
    ]);
    expect(shown.line(901)).toBe("Marlow · 7% #4 of 74");
    expect(shown.badges(901)).toEqual(SERVED);
  });

  test("its price rises to the top: no place on the line, a 1 on its row", () => {
    const shown = page([field()], [], [answer(field(), [{ id: 7, p: 0.3 }])]);
    expect(shown.line(901)).toBe("Marlow · 30%");
    expect(shown.badges(901)).toEqual([
      ["Marlow", "1"],
      ["Lakeside", "2"],
      ["Hillside", "3"],
      ["Eastmere", "4"],
      ["Northgate", "5"],
    ]);
  });

  test.each([
    [
      "the row above it falls behind",
      [{ id: 3, p: 0.06 }],
      "Marlow · 7% #3 of 74",
      [["Lakeside", "1"], ["Hillside", "2"], ["Marlow", "3"], ["Eastmere", "4"], ["Northgate", "5"]],
    ],
    [
      "the row below it passes it",
      [{ id: 4, p: 0.08 }],
      "Marlow · 7% #5 of 74",
      [["Lakeside", "1"], ["Hillside", "2"], ["Eastmere", "3"], ["Northgate", "4"], ["Marlow", "5"]],
    ],
  ] as [string, Leg[], string, [string, string][]][])(
    "a known crossing by another row (%s) moves the line and the badge together",
    (_why, legs, line, badges) => {
      const shown = page([field()], [], [answer(field(), legs)]);
      expect(shown.line(901)).toBe(line);
      expect(shown.badges(901)).toEqual(badges);
    },
  );

  test.each([0.06, 0.04])(
    "its price falls to %s: the place is not known, so the line prints none and its row prints no digit",
    (p) => {
      const shown = page([field()], [], [answer(field(), [{ id: 7, p }])]);
      expect(shown.line(901)).toBe(`Marlow · ${Math.round(p * 100)}%`);
      const rows = shown.badges(901);
      expect(rows.find(([name]) => name === "Marlow")).toEqual(["Marlow", ""]);
      expect(rows.filter(([name]) => name !== "Marlow").every(([, badge]) => /^\d+$/.test(badge))).toBe(true);
      noPlaceTwice(rows);
    },
  );

  test("and when the original order returns from an unknown place, so do the line and every badge", () => {
    const shown = page([field()], [], [
      answer(field(), [{ id: 7, p: 0.04, at: 11 }]),
      answer(field(), [{ id: 7, p: 0.07, at: 12 }]),
    ]);
    expect(shown.line(901)).toBe("Marlow · 7% #4 of 74");
    expect(shown.badges(901)).toEqual(SERVED);
  });

  test("its price rises with unseen options ahead of it: no place above, no digit on its row", () => {
    const shown = page([stamped()], [], [answer(stamped(), [{ id: 7, p: 0.12 }])]);
    expect(shown.line(902)).toBe("Marlow · 12%");
    const rows = shown.badges(902);
    expect(rows.find(([name]) => name === "Marlow")).toEqual(["Marlow", ""]);
    noPlaceTwice(rows);
  });

  test("a whole board: first, then last, the line and the badges move together", () => {
    const first = page([three()], [], [answer(three(), [{ id: 7, p: 0.5, at: 11 }])]);
    expect(first.line(900)).toBe("Marlow · 50%");
    expect(first.badges(900)).toEqual([["Marlow", "1"], ["Lakeside", "2"], ["Hillside", "3"]]);
    const last = page([three()], [], [
      answer(three(), [{ id: 7, p: 0.5, at: 11 }]),
      answer(three(), [{ id: 7, p: 0.1, at: 12 }]),
    ]);
    expect(last.line(900)).toBe("Marlow · 10% #3 of 3");
    expect(last.badges(900)).toEqual([["Lakeside", "1"], ["Hillside", "2"], ["Marlow", "3"]]);
  });

  test("no card in any of these states prints one place on two rows", () => {
    const moves: Leg[][] = [
      [],
      [{ id: 7, p: 0.1 }],
      [{ id: 7, p: 0.12 }],
      [{ id: 7, p: 0.3 }],
      [{ id: 7, p: 0.06 }],
      [{ id: 7, p: 0.04 }],
      [{ id: 3, p: 0.06 }],
      [{ id: 4, p: 0.08 }],
      [{ id: 7, p: 0.1 }, { id: 4, p: 0.2 }],
      [{ id: 7, p: 0.06 }, { id: 3, p: 0.05 }],
      [{ id: 2, p: null }],
    ];
    for (const legs of moves) noPlaceTwice(page([field()], [], legs.length ? [answer(field(), legs)] : []).badges(901));
  });
});

describe("#14073 — a row that is there and has no number is not an absent row", () => {
  test.each([
    ["withheld (null)", null],
    ["a zero", 0],
  ])("%s: the line above the card says nothing, and the first answer's number is not restored", (_why, p) => {
    const shown = page([three()], [], [answer(three(), [{ id: 7, p }])]);
    expect(shown.market(900).top_outcomes![0].probability).toBe(p);
    expect(shown.line(900)).toBe("");
    // The answer's own copy says the same: no number, and so no place.
    expect(shown.market(900).matched_outcome).toMatchObject({ probability: p, rank: null });
  });

  test.each([
    ["withheld (null)", null],
    ["a zero", 0],
  ])("%s: the family headline and a family member drop it too", (_why, p) => {
    const other = market(950, "Riverton Cup: Top Scorer", [row(21, "Ashby", 0.6), row(22, "Corwen", 0.4)]);
    const asHeadline = page([], [family(three(), [other])], [answer(three(), [{ id: 7, p }])]);
    expect(asHeadline.card(900)).not.toContain("Marlow ·");
    expect(asHeadline.card(900)).not.toContain("30%");
    const asMember = page([], [family(other, [three()])], [answer(three(), [{ id: 7, p }])]);
    expect(asMember.card(950)).not.toContain("Marlow ·");
    expect(asMember.card(950)).not.toContain("30%");
  });

  test("an absent row still falls back: the answer for a card whose rows do not hold the option", () => {
    const bare = three();
    bare.top_outcomes = bare.top_outcomes!.slice(1);
    bare.outcome_count = 74;
    const shown = page([bare], [], [answer(bare, [{ id: 1, p: 0.5 }])]);
    expect(shown.line(900)).toBe("Marlow · 30% #2 of 74");
  });

  test("a fresh answer that does not carry the option leaves its row, number and place alone", () => {
    const shown = page([three()], [], [answer(three(), [{ id: 1, p: 0.46 }])]);
    expect(shown.line(900)).toBe("Marlow · 30% #2 of 3");
  });
});

describe("#14073 — the whole percent rounded from the old price goes with the old price", () => {
  const other = () => market(950, "Riverton Cup: Top Scorer", [row(21, "Ashby", 0.6), row(22, "Corwen", 0.4)]);

  test("as served, all three print the server's whole percent", () => {
    expect(page([stamped()], [], []).line(902)).toBe("Marlow · 2% #7 of 7");
    expect(page([], [family(stamped(), [other()])], []).card(902)).toContain("Marlow · 2%");
    expect(page([], [family(other(), [stamped()])], []).card(950)).toContain("Marlow · 2%");
  });

  test("patched to 3%: the flat line, the family headline and a family member all say 3%", () => {
    const moved = [answer(stamped(), [{ id: 7, p: 0.03 }])];
    const flat = page([stamped()], [], moved);
    expect(flat.line(902)).toBe("Marlow · 3%");
    const headline = page([], [family(stamped(), [other()])], moved);
    expect(headline.card(902)).toContain("Marlow · 3%");
    expect(headline.card(902)).not.toContain("2%");
    const member = page([], [family(other(), [stamped()])], moved);
    expect(member.card(950)).toContain("Marlow · 3%");
    expect(member.card(950)).not.toContain("2%");
  });

  test("patched to withheld: none of the three goes on printing 2%", () => {
    const gone = [answer(stamped(), [{ id: 7, p: null }])];
    expect(page([stamped()], [], gone).line(902)).toBe("");
    expect(page([], [family(stamped(), [other()])], gone).card(902)).not.toContain("2%");
    expect(page([], [family(other(), [stamped()])], gone).card(950)).not.toContain("2%");
  });

  test("every row of a re-priced card prints from its price: no derived number beside a served one", () => {
    const shown = page([stamped()], [], [answer(stamped(), [{ id: 7, p: 0.03 }])]);
    expect(shown.market(902).top_outcomes!.map((o) => o.rendered_percent)).toEqual([null, null, null, null, null]);
    // The leader named beside the option reads its own price too.
    const beside = page([], [family(stamped())], [answer(stamped(), [{ id: 1, p: 0.4 }])]);
    expect(beside.card(902)).toContain("Lakeside 40% leads");
  });

  test("a card no answer moved keeps every stamp, and is the same object", () => {
    const served = stamped();
    const shown = page([served], [], [answer(served, [{ id: 7, p: 0.02173913 }])]);
    expect(shown.market(902)).toBe(served);
  });

  test("a two-sided family row re-prices both printed sides from their prices", () => {
    const duel = market(
      903,
      "Riverton Cup Final",
      [row(7, "Marlow", 0.35, { rendered_percent: 35 }), row(1, "Lakeside", 0.65, { rendered_percent: 65 })],
    );
    const shown = page([], [family(duel)], [answer(duel, [{ id: 7, p: 0.4 }, { id: 1, p: 0.6 }])]);
    expect(shown.card(903)).toContain("40%");
    expect(shown.card(903)).toContain("60%");
    expect(shown.card(903)).not.toContain("35%");
    expect(shown.card(903)).not.toContain("65%");
  });

  test.each([0.03, 0.0149, 0.025, 0.004, 0.2449])(
    "patched to %s, the line and the card's own row print the same number",
    (p) => {
      const shown = page([stamped()], [], [answer(stamped(), [{ id: 7, p }])]);
      const line = shown.line(902);
      expect(line).toMatch(/^Marlow · /);
      expect(line!.split(" ")[2]).toBe(shown.inside(902, "Marlow"));
    },
  );

  test("as served, and after a patch to a pair, a market of two rows agrees above and inside", () => {
    const duel = (): FuturesMarket =>
      market(
        904,
        "Riverton Cup Final",
        [
          row(7, "Marlow", 0.455, { query_match: true, matched_rank: 2, rendered_percent: 45 }),
          row(1, "Lakeside", 0.545, { rendered_percent: 55 }),
        ],
        { matched_outcome: { id: 7, name: "Marlow", probability: 0.455, rank: 2, entity_id: null } },
      );
    for (const answers of [[], [answer(duel(), [{ id: 7, p: 0.075 }, { id: 1, p: 0.925 }])]]) {
      const shown = page([duel()], [], answers);
      expect(shown.line(904)!.split(" ")[2]).toBe(shown.inside(904, "Marlow"));
    }
  });

  test("a provisional preview drops the stamps the same way", () => {
    const previews = {
      902: { source: "kalshi", legs: { "7": { p: 0.03, observedAt: AT(30), expiresAt: NOW + 60_000 } } },
    } as unknown as MarketPreviews;
    const live = overlaySearchMarketPreview(stamped(), previews, NOW);
    expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={live} />))).toBe("Marlow · 3%");
  });
});

describe("#14073 — an option the card does not list, priced past the named one by the live book", () => {
  // Checker's replay. A six-option board of 25, 20, 18, 15, 12, 10; Search lists
  // five rows with the 20 named and second. A newer same-source answer carries the
  // feed's top three: the leader, the former sixth option (never listed) and the
  // named one. The book held all three legs, the card patched only its own rows,
  // and the line and the row went on saying second with two options priced above.
  const SIX = (source: string): FuturesMarket =>
    market(
      903,
      "Riverton League Winner",
      [
        row(1, "Lakeside", 0.25, { rendered_percent: 25 }),
        row(7, "Marlow", 0.2, { query_match: true, matched_rank: 2, rendered_percent: 20 }),
        row(2, "Hillside", 0.18, { rendered_percent: 18 }),
        row(3, "Eastmere", 0.15, { rendered_percent: 15 }),
        row(4, "Northgate", 0.12, { rendered_percent: 12 }),
      ],
      {
        source,
        outcome_count: 6,
        mutually_exclusive: false,
        matched_outcome: { id: 7, name: "Marlow", probability: 0.2, rank: 2, entity_id: null },
      },
    );
  const SERVED: [string, string][] = [
    ["Lakeside", "1"],
    ["Marlow", "2"],
    ["Hillside", "3"],
    ["Eastmere", "4"],
    ["Northgate", "5"],
  ];
  const UNLISTED = 6; // the former sixth option: on the board, not on the card
  const digits = (rows: [string, string][]) => rows.map(([, badge]) => badge).filter((badge) => badge !== "");
  const noPlaceTwice = (rows: [string, string][]) => expect(new Set(digits(rows)).size).toBe(digits(rows).length);

  /** The page's own path: the hook's `liveSearchMarket` over the book, no preview. */
  const live = (card: FuturesMarket, answers: DiscoverPriceCards[]) => {
    let book: SearchPriceBook = new Map();
    for (const next of answers) book = adoptSearchPriceCards(book, [card], next, new Set([card.id]));
    const drawn = liveSearchMarket(card, book, {}, NOW);
    return { drawn, line: text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={drawn} />)) };
  };

  describe.each(["kalshi", "polymarket"])("%s", (source) => {
    test("as served: second on the line and on its row", () => {
      const shown = page([SIX(source)], [], []);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
    });

    test.each([
      ["the named price rising", 0.21, "21%"],
      ["the named price unchanged", 0.2, "20%"],
    ])("two successive updates put the unlisted option ahead, %s: third on the line and on its row", (_label, named, percent) => {
      const answers = [
        answer(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: UNLISTED, p: 0.23, at: 11 }, { id: 7, p: 0.2, at: 11 }]),
        answer(SIX(source), [{ id: 1, p: 0.25, at: 12 }, { id: UNLISTED, p: 0.23, at: 12 }, { id: 7, p: named, at: 12 }]),
      ];
      const shown = page([SIX(source)], [], answers);
      expect(shown.line(903)).toBe(`Marlow · ${percent} #3 of 6`);
      // The served rows stay; each is badged with its place on the whole board.
      expect(shown.badges(903)).toEqual([
        ["Lakeside", "1"],
        ["Marlow", "3"],
        ["Hillside", "4"],
        ["Eastmere", "5"],
        ["Northgate", "6"],
      ]);
      noPlaceTwice(shown.badges(903));
      expect(shown.market(903).matched_outcome).toMatchObject({ probability: named, rank: 3 });
      // And through the function the page's hook calls, with no preview active.
      expect(live(SIX(source), answers).line).toBe(`Marlow · ${percent} #3 of 6`);
      expect(live(SIX(source), answers).drawn.top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBe(3);
    });

    test("after the first update alone, with no listed row moved, it is already third", () => {
      const first = [answer(SIX(source), [{ id: 1, p: 0.25 }, { id: UNLISTED, p: 0.23 }, { id: 7, p: 0.2 }])];
      const shown = page([SIX(source)], [], first);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "3", "4", "5", "6"]);
      // No listed row moved, so every row keeps what the server stamped on it.
      expect(shown.market(903).top_outcomes?.map((o) => o.probability)).toEqual([0.25, 0.2, 0.18, 0.15, 0.12]);
      expect(shown.market(903).top_outcomes?.map((o) => o.rendered_percent)).toEqual([25, 20, 18, 15, 12]);
    });

    test.each([
      ["rising", 0.21, "21%"],
      ["unchanged", 0.2, "20%"],
    ])("the control: a listed option moves ahead instead, named price %s: third, and the rows renumber", (_label, named, percent) => {
      const shown = page([SIX(source)], [], [
        answer(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: 4, p: 0.23, at: 11 }, { id: 7, p: 0.2, at: 11 }]),
        answer(SIX(source), [{ id: 1, p: 0.25, at: 12 }, { id: 4, p: 0.23, at: 12 }, { id: 7, p: named, at: 12 }]),
      ]);
      expect(shown.line(903)).toBe(`Marlow · ${percent} #3 of 6`);
      expect(shown.badges(903)).toEqual([
        ["Lakeside", "1"],
        ["Northgate", "2"],
        ["Marlow", "3"],
        ["Hillside", "4"],
        ["Eastmere", "5"],
      ]);
    });

    test("the unlisted option falls back behind it: second again, the served badges again", () => {
      const shown = page([SIX(source)], [], [
        answer(SIX(source), [{ id: UNLISTED, p: 0.23, at: 11 }]),
        answer(SIX(source), [{ id: UNLISTED, p: 0.1, at: 12 }]),
      ]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
    });

    test("an unlisted option priced between two lower rows moves only the rows under it", () => {
      const shown = page([SIX(source)], [], [answer(SIX(source), [{ id: UNLISTED, p: 0.16 }])]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "2", "3", "5", "6"]);
    });

    test("an unlisted option tied with it is not ahead of it, only of the rows below", () => {
      const shown = page([SIX(source)], [], [answer(SIX(source), [{ id: UNLISTED, p: 0.2 }])]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "2", "4", "5", "6"]);
    });

    test("an unlisted option whose price is withheld is ahead of nothing", () => {
      const shown = page([SIX(source)], [], [answer(SIX(source), [{ id: UNLISTED, p: null }])]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
    });

    test("an older revision of the unlisted option does not undo a newer one", () => {
      const shown = page([SIX(source)], [], [
        answer(SIX(source), [{ id: UNLISTED, p: 0.23, at: 12 }]),
        answer(SIX(source), [{ id: UNLISTED, p: 0.1, at: 11 }]),
      ]);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
    });

    test("a preview on a listed row keeps the unlisted option counted", () => {
      const card = SIX(source);
      let book: SearchPriceBook = new Map();
      book = adoptSearchPriceCards(book, [card], answer(card, [{ id: UNLISTED, p: 0.23, at: 11 }]), new Set([903]));
      const previews = {
        903: {
          source,
          legs: { 3: { p: 0.17, observedAt: "2026-03-01T11:59:59Z", expiresAt: NOW + 1000 } },
        },
      } as unknown as MarketPreviews;
      const drawn = liveSearchMarket(card, book, previews, NOW);
      expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={drawn} />))).toBe("Marlow · 20% #3 of 6");
      expect(drawn.top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBe(3);
    });
  });

  describe.each(["kalshi", "polymarket"])("%s: the unlisted option leaves the answer's top three", (source) => {
    // Coordinator's replay of the real reply shape. The route prices three
    // options and dates every one. The former sixth crosses above the named
    // option; the next answers price the leader, the named option and the next
    // runner, and only DATE the sixth, later than the price held for it.
    const crossed = () => answer(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: UNLISTED, p: 0.23, at: 11 }, { id: 7, p: 0.2, at: 11 }]);
    const departed = (minute: number) =>
      answer(
        SIX(source),
        [{ id: 1, p: 0.25, at: minute }, { id: 7, p: 0.2, at: minute }, { id: 2, p: 0.18, at: minute }],
        { [UNLISTED]: minute },
      );
    const NO_PLACES: [string, string][] = SERVED.map(([label]) => [label, ""]);

    test.each([
      ["one reply", [12]],
      ["two replies", [12, 13]],
    ])("after %s that dates it later without a price, the stale third is gone and nothing states a place", (_label, minutes) => {
      const answers = [crossed(), ...minutes.map(departed)];
      const shown = page([SIX(source)], [], answers);
      expect(shown.line(903)).toBe("Marlow · 20%");
      expect(shown.badges(903)).toEqual(NO_PLACES);
      expect(shown.market(903).matched_outcome).toMatchObject({ probability: 0.2, rank: null });
      expect(shown.market(903).live_unlisted_prices).toEqual([]);
      expect(shown.book.get(903)?.get(UNLISTED)).toMatchObject({ probability: null, unpriced: true });
      // The same through the function the page's hook calls.
      expect(live(SIX(source), answers).line).toBe("Marlow · 20%");
    });

    test("starting from that final reply alone, the served place stands", () => {
      const shown = page([SIX(source)], [], [departed(12)]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
      expect(shown.book.get(903)?.has(UNLISTED)).toBe(false);
    });

    test("a reply that dates it no later than the price held keeps that price", () => {
      const same = answer(
        SIX(source),
        [{ id: 1, p: 0.25, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: 2, p: 0.18, at: 12 }],
        { [UNLISTED]: 11 },
      );
      for (const next of [same, answer(SIX(source), [{ id: 1, p: 0.25, at: 12 }])]) {
        const shown = page([SIX(source)], [], [crossed(), next]);
        expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
        expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "3", "4", "5", "6"]);
      }
    });

    test("when it is priced again the places come back, counted from that price", () => {
      const back = (p: number) => answer(SIX(source), [{ id: UNLISTED, p, at: 14 }]);
      const below = page([SIX(source)], [], [crossed(), departed(12), back(0.1)]);
      expect(below.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(below.badges(903)).toEqual(SERVED);
      const above = page([SIX(source)], [], [crossed(), departed(12), back(0.22)]);
      expect(above.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(above.badges(903).map(([, badge]) => badge)).toEqual(["1", "3", "4", "5", "6"]);
    });

    test("a price older than the date it left with does not bring the stale place back", () => {
      const shown = page([SIX(source)], [], [
        crossed(),
        departed(13),
        answer(SIX(source), [{ id: UNLISTED, p: 0.23, at: 12 }]),
      ]);
      expect(shown.line(903)).toBe("Marlow · 20%");
      expect(shown.badges(903)).toEqual(NO_PLACES);
    });

    test("a listed row the answer dates without pricing keeps the price it shows and states no place", () => {
      // The listed-row control. The two rows stay, each at the last price it was
      // sent; that price is of an earlier moment, so no place is counted from it.
      const shown = page([SIX(source)], [], [
        answer(SIX(source), [{ id: 4, p: 0.13, at: 11 }, { id: 3, p: 0.15, at: 11 }]),
        answer(SIX(source), [{ id: 1, p: 0.26, at: 12 }], { 4: 12, 3: 12 }),
      ]);
      expect(shown.line(903)).toBe("Marlow · 20%");
      expect(shown.badges(903)).toEqual(NO_PLACES);
      expect(shown.inside(903, "Northgate")).toBe("13%");
      expect(shown.market(903).live_place_unknown).toBe(true);
    });

    test("a listed row the book never priced is not known to have moved: the served places stand", () => {
      const shown = page([SIX(source)], [], [answer(SIX(source), [{ id: 1, p: 0.26, at: 12 }], { 4: 12, 3: 12 })]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
      expect(shown.market(903).live_place_unknown).toBeUndefined();
    });

    test("an option the answer prices is taken at that price, whatever date the answer also gives it", () => {
      const shown = page([SIX(source)], [], [
        crossed(),
        answer(SIX(source), [{ id: UNLISTED, p: 0.22, at: 12 }, { id: 7, p: 0.2, at: 12 }], { [UNLISTED]: 13 }),
      ]);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "3", "4", "5", "6"]);
    });
  });

  describe.each(["kalshi", "polymarket"])("%s: a displayed option crosses above and then leaves the answer's top three", (source) => {
    // Checker's and Coordinator's replay. Hillside is a row of the card (third, at
    // 18). An answer prices it past the named option (23) or past the leader (29);
    // the next answers price the leader, the named option and the next runner,
    // and only DATE Hillside, later than the price held for it. The row stays on
    // the card. The price on it is of an earlier moment, so it places nobody.
    const DISPLAYED = 2;
    const crossed = (p: number) =>
      answer(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: DISPLAYED, p, at: 11 }, { id: 7, p: 0.2, at: 11 }]);
    const departed = (minute: number) =>
      answer(
        SIX(source),
        [{ id: 1, p: 0.25, at: minute }, { id: 7, p: 0.2, at: minute }, { id: 3, p: 0.15, at: minute }],
        { [DISPLAYED]: minute },
      );
    const back = (p: number, minute: number) => answer(SIX(source), [{ id: DISPLAYED, p, at: minute }]);
    const blank = (rows: [string, string][]) => {
      expect(rows.map(([label]) => label).sort()).toEqual(["Eastmere", "Hillside", "Lakeside", "Marlow", "Northgate"]);
      expect(rows.map(([, badge]) => badge)).toEqual(["", "", "", "", ""]);
    };

    test("while it is priced above the named option, the named option is third", () => {
      const shown = page([SIX(source)], [], [crossed(0.23)]);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(shown.badges(903)).toEqual([
        ["Lakeside", "1"],
        ["Hillside", "2"],
        ["Marlow", "3"],
        ["Eastmere", "4"],
        ["Northgate", "5"],
      ]);
    });

    describe.each([
      ["above the named option", 0.23, "23%"],
      ["above the leader", 0.29, "29%"],
    ])("crossing %s", (_crossing, price, percent) => {
      test.each([
        ["one reply", [12]],
        ["two replies", [12, 13]],
        ["three replies", [12, 13, 14]],
      ])("after %s that dates it later without a price, the row stays and nothing states a place", (_label, minutes) => {
        const answers = [crossed(price), ...minutes.map(departed)];
        const shown = page([SIX(source)], [], answers);
        expect(shown.line(903)).toBe("Marlow · 20%");
        blank(shown.badges(903));
        // The row is still drawn, at the last price it was sent.
        expect(shown.inside(903, "Hillside")).toBe(percent);
        expect(shown.market(903).matched_outcome).toMatchObject({ probability: 0.2, rank: null });
        expect(shown.market(903).top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBeNull();
        expect(shown.market(903).live_place_unknown).toBe(true);
        expect(shown.book.get(903)?.get(DISPLAYED)).toMatchObject({ probability: price, unpriced: true });
        // The same through the function the page's hook calls.
        expect(live(SIX(source), answers).line).toBe("Marlow · 20%");
        expect(live(SIX(source), answers).drawn.top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBeNull();
      });

      test("priced again below the named option, second again", () => {
        const shown = page([SIX(source)], [], [crossed(price), departed(12), departed(13), back(0.19, 14)]);
        expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
        expect(shown.badges(903)).toEqual(SERVED);
        expect(shown.inside(903, "Hillside")).toBe("19%");
        expect(shown.market(903).live_place_unknown).toBeUndefined();
        expect(shown.book.get(903)?.get(DISPLAYED)?.unpriced).toBeUndefined();
      });

      test("priced again above the named option, third again, counted from that price", () => {
        const shown = page([SIX(source)], [], [crossed(price), departed(12), back(0.22, 13)]);
        expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
        expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "2", "3", "4", "5"]);
        expect(shown.inside(903, "Hillside")).toBe("22%");
      });

      test("priced again at the very price and date it left with, the places come back", () => {
        const shown = page([SIX(source)], [], [crossed(price), departed(12), back(price, 12)]);
        expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
        expect(shown.book.get(903)?.get(DISPLAYED)?.unpriced).toBeUndefined();
      });

      test("a price older than the date it left with does not bring the place back", () => {
        const shown = page([SIX(source)], [], [crossed(price), departed(13), back(0.19, 12)]);
        expect(shown.line(903)).toBe("Marlow · 20%");
        blank(shown.badges(903));
        expect(shown.inside(903, "Hillside")).toBe(percent);
      });

      test("a reply that dates it no later than the price held keeps that price and the place", () => {
        const same = answer(
          SIX(source),
          [{ id: 1, p: 0.25, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: 3, p: 0.15, at: 12 }],
          { [DISPLAYED]: 11 },
        );
        const shown = page([SIX(source)], [], [crossed(price), same]);
        expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
        expect(shown.market(903).live_place_unknown).toBeUndefined();
      });

      const other = (id: number): FuturesMarket =>
        market(id, "Riverton Cup Winner", [row(11, "Ashby", 0.6), row(12, "Brook", 0.4)], { source });
      const positions: [string, (card: FuturesMarket) => FuturesFamily, (shown: ReturnType<typeof page>) => string | null][] = [
        ["headline", (card) => family(card), (shown) => shown.card(903)],
        ["member", (card) => family(other(950), [card]), (shown) => shown.card(950)],
      ];
      const leaderWhileAhead = price > 0.25 ? `Hillside ${percent} leads` : "Lakeside 25% leads";

      describe.each(positions)("as the family's %s", (_position, build, read) => {
        test("while it is priced there, the family row names the leader the prices give", () => {
          expect(read(page([], [build(SIX(source))], [crossed(price)]))).toContain(leaderWhileAhead);
        });

        test.each([
          ["one reply", [12]],
          ["three replies", [12, 13, 14]],
        ])("after %s that dates it later without a price, nobody is said to lead", (_label, minutes) => {
          const text = read(page([], [build(SIX(source))], [crossed(price), ...minutes.map(departed)])) ?? "";
          expect(text).toContain("Marlow · 20%");
          expect(text).not.toContain("leads");
          expect(text).not.toContain(`Hillside ${percent}`);
          expect(text).not.toContain("Lakeside 25%");
          expect(text).not.toContain("#");
        });

        test("priced again below the leader, the old leader leads again", () => {
          const shown = page([], [build(SIX(source))], [crossed(price), departed(12), back(0.19, 13)]);
          expect(read(shown)).toContain("Lakeside 25% leads");
        });
      });
    });

    test("a preview on the row it left does not bring a place back, and an older preview is not drawn", () => {
      // #16821 is the preview's own matter. Here: a provisional price on that row
      // is drawn, and the card still states no place from it.
      const card = SIX(source);
      let book: SearchPriceBook = new Map();
      for (const next of [crossed(0.23), departed(12)]) book = adoptSearchPriceCards(book, [card], next, new Set([903]));
      const preview = (observedAt: string) =>
        ({ 903: { source, legs: { [DISPLAYED]: { p: 0.19, observedAt, expiresAt: NOW + 1000 } } } }) as unknown as MarketPreviews;
      const newer = liveSearchMarket(card, book, preview("2026-03-01T11:59:59Z"), NOW);
      expect(newer.top_outcomes?.find((o) => o.id === DISPLAYED)?.probability).toBe(0.19);
      expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={newer} />))).toBe("Marlow · 20%");
      expect(newer.top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBeNull();
      const older = liveSearchMarket(card, book, preview("2026-03-01T11:11:30Z"), NOW);
      expect(older.top_outcomes?.find((o) => o.id === DISPLAYED)?.probability).toBe(0.23);
      expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={older} />))).toBe("Marlow · 20%");
    });

    test("the departing reply alone, ranked as the route ranks it, is the first-poll case: no place", () => {
      // 25, 20 and 15 are the board's top three, so the displayed 18 is not 18.
      const alone = ranked(
        SIX(source),
        [{ id: 1, p: 0.25, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: 3, p: 0.15, at: 12 }],
        { [DISPLAYED]: 12 },
      );
      const shown = page([SIX(source)], [], [alone]);
      expect(shown.line(903)).toBe("Marlow · 20%");
      blank(shown.badges(903));
      expect(shown.inside(903, "Hillside")).toBe("18%");
    });

    test("the named option itself leaves the same way: its line and its row print one number, and no place", () => {
      const shown = page([SIX(source)], [], [
        answer(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: 7, p: 0.21, at: 11 }, { id: DISPLAYED, p: 0.18, at: 11 }]),
        answer(
          SIX(source),
          [{ id: 1, p: 0.25, at: 12 }, { id: DISPLAYED, p: 0.18, at: 12 }, { id: 3, p: 0.15, at: 12 }],
          { 7: 12 },
        ),
      ]);
      expect(shown.line(903)).toBe("Marlow · 21%");
      expect(shown.inside(903, "Marlow")).toBe("21%");
      blank(shown.badges(903));
    });
  });

  describe("a card that holds its whole board, with a row the answer dates without pricing", () => {
    // Three of three: the place is counted from the rows. One of them is at a
    // price of an earlier moment, so the count would rest on it.
    const up = answer(three(), [{ id: 2, p: 0.35, at: 11 }]);
    const gone = answer(three(), [{ id: 1, p: 0.45, at: 12 }, { id: 7, p: 0.3, at: 12 }], { 2: 12 });

    test("priced above the named option it is counted: third of three", () => {
      expect(page([three()], [], [up]).line(900)).toBe("Marlow · 30% #3 of 3");
    });

    test("dated later without a price, no place is counted from the price it left with", () => {
      const shown = page([three()], [], [up, gone]);
      expect(shown.line(900)).toBe("Marlow · 30%");
      expect(shown.market(900).matched_outcome).toMatchObject({ probability: 0.3, rank: null });
      expect(shown.badges(900).map(([, badge]) => badge)).toEqual(["", "", ""]);
      expect(shown.inside(900, "Hillside")).toBe("35%");
      const card = text(renderToStaticMarkup(<SearchFamilyCard family={family(shown.market(900))} />));
      expect(card).toContain("Marlow · 30%");
      expect(card).not.toContain("leads");
      expect(card).not.toContain("#");
    });

    test("priced again, it is counted again", () => {
      const shown = page([three()], [], [up, gone, answer(three(), [{ id: 2, p: 0.2, at: 13 }])]);
      expect(shown.line(900)).toBe("Marlow · 30% #2 of 3");
    });
  });

  describe.each(["kalshi", "polymarket"])("%s: the first reply after a search omits a displayed row it should hold", (source) => {
    // Checker's and Coordinator's replay. A fresh search starts with an empty
    // book, so no date is held for any row. Six options at 21, 20, 19, 18, 12 and
    // 10; five shown, the second named. Before the first poll the leader falls to
    // 17. The first reply is the board's top three, ranked 1 to 3: 20, 19, 18. It
    // dates the old leader and does not price it. Shown at 21, it cannot be 21.
    const CLOSE = (): FuturesMarket =>
      market(
        904,
        "Riverton League Winner",
        [
          row(1, "Lakeside", 0.21, { rendered_percent: 21 }),
          row(7, "Marlow", 0.2, { query_match: true, matched_rank: 2, rendered_percent: 20 }),
          row(2, "Hillside", 0.19, { rendered_percent: 19 }),
          row(3, "Eastmere", 0.18, { rendered_percent: 18 }),
          row(4, "Northgate", 0.12, { rendered_percent: 12 }),
        ],
        {
          source,
          outcome_count: 6,
          mutually_exclusive: false,
          matched_outcome: { id: 7, name: "Marlow", probability: 0.2, rank: 2, entity_id: null },
        },
      );
    const SERVED_CLOSE: [string, string][] = [
      ["Lakeside", "1"],
      ["Marlow", "2"],
      ["Hillside", "3"],
      ["Eastmere", "4"],
      ["Northgate", "5"],
    ];
    /** The first reply: the pinned option first, the old leader and the fifth row only dated. */
    const first = (minute: number, datedAt = minute) =>
      ranked(
        CLOSE(),
        [{ id: 7, p: 0.2, at: minute }, { id: 2, p: 0.19, at: minute }, { id: 3, p: 0.18, at: minute }],
        { 1: datedAt, 4: datedAt },
      );
    const blank = (rows: [string, string][]) => {
      expect(rows.map(([label]) => label).sort()).toEqual(["Eastmere", "Hillside", "Lakeside", "Marlow", "Northgate"]);
      expect(rows.map(([, badge]) => badge)).toEqual(["", "", "", "", ""]);
    };
    const other = (id: number): FuturesMarket =>
      market(id, "Riverton Cup Winner", [row(11, "Ashby", 0.6), row(12, "Brook", 0.4)], { source });
    const positions: [string, (card: FuturesMarket) => FuturesFamily, (shown: ReturnType<typeof page>) => string | null][] = [
      ["headline", (card) => family(card), (shown) => shown.card(904)],
      ["member", (card) => family(other(951), [card]), (shown) => shown.card(951)],
    ];
    const REPEATS: [string, DiscoverPriceCards[]][] = [
      ["the first reply", [first(12)]],
      ["the same reply twice", [first(12), first(12)]],
      ["the same reply three times", [first(12), first(12), first(12)]],
      ["three replies a minute apart", [first(12), first(13), first(14)]],
      ["three replies a minute apart that date it the same", [first(12, 12), first(13, 12), first(14, 12)]],
    ];

    test("as served: second on the line and on its row, and the old leader leads", () => {
      const shown = page([CLOSE()], [], []);
      expect(shown.line(904)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(904)).toEqual(SERVED_CLOSE);
    });

    test.each(REPEATS)("after %s: the rows stay, and nothing states the old second place", (_label, answers) => {
      const shown = page([CLOSE()], [], answers);
      expect(shown.line(904)).toBe("Marlow · 20%");
      blank(shown.badges(904));
      // The old leader's row is still drawn, at the price the search served.
      expect(shown.inside(904, "Lakeside")).toBe("21%");
      expect(shown.market(904).top_outcomes?.map((o) => o.probability)).toEqual([0.21, 0.2, 0.19, 0.18, 0.12]);
      expect(shown.market(904).matched_outcome).toMatchObject({ probability: 0.2, rank: null });
      expect(shown.market(904).top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBeNull();
      expect(shown.market(904).live_place_unknown).toBe(true);
      expect(shown.book.get(904)?.get(1)).toMatchObject({ probability: 0.21, unpriced: true });
      // The fifth row is dated too, but nothing the reply prices contradicts it.
      expect(shown.book.get(904)?.has(4)).toBe(false);
      // The same through the function the page's hook calls.
      expect(live(CLOSE(), answers).line).toBe("Marlow · 20%");
      expect(live(CLOSE(), answers).drawn.top_outcomes?.find((o) => o.id === 7)?.matched_rank).toBeNull();
    });

    describe.each(positions)("as the family's %s", (_position, build, read) => {
      test("as served the old leader leads", () => {
        expect(read(page([], [build(CLOSE())], []))).toContain("Lakeside 21% leads");
      });

      test.each(REPEATS)("after %s nobody is said to lead", (_label, answers) => {
        const text = read(page([], [build(CLOSE())], answers)) ?? "";
        expect(text).toContain("Marlow · 20%");
        expect(text).not.toContain("leads");
        expect(text).not.toContain("Lakeside 21%");
        expect(text).not.toContain("#");
      });

      test("the old leader priced again on its return is the leader the prices give", () => {
        const back = ranked(CLOSE(), [{ id: 1, p: 0.22, at: 15 }, { id: 7, p: 0.2, at: 15 }, { id: 2, p: 0.19, at: 15 }]);
        expect(read(page([], [build(CLOSE())], [first(12), first(13), first(14), back]))).toContain("Lakeside 22% leads");
      });
    });

    test("the old leader priced again above the named option: second again, counted from that price", () => {
      const back = ranked(CLOSE(), [{ id: 1, p: 0.22, at: 15 }, { id: 7, p: 0.2, at: 15 }, { id: 2, p: 0.19, at: 15 }]);
      const shown = page([CLOSE()], [], [first(12), first(13), first(14), back]);
      expect(shown.line(904)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(904)).toEqual(SERVED_CLOSE);
      expect(shown.inside(904, "Lakeside")).toBe("22%");
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("the old leader priced again below the named option: the named option leads its card", () => {
      const back = ranked(CLOSE(), [{ id: 7, p: 0.2, at: 15 }, { id: 1, p: 0.195, at: 15 }, { id: 2, p: 0.19, at: 15 }]);
      const shown = page([CLOSE()], [], [first(12), first(13), first(14), back]);
      expect(shown.market(904).matched_outcome).toMatchObject({ probability: 0.2, rank: 1 });
      expect(shown.badges(904)).toEqual([
        ["Marlow", "1"],
        ["Lakeside", "2"],
        ["Hillside", "3"],
        ["Eastmere", "4"],
        ["Northgate", "5"],
      ]);
    });

    test("a price older than the date it was first given does not bring the place back", () => {
      const old = ranked(CLOSE(), [{ id: 1, p: 0.22, at: 11 }, { id: 7, p: 0.2, at: 15 }, { id: 2, p: 0.19, at: 15 }]);
      const shown = page([CLOSE()], [], [first(12), old]);
      expect(shown.line(904)).toBe("Marlow · 20%");
      blank(shown.badges(904));
    });

    test("with one earlier reply that priced the old leader, the same replies are caught by its date", () => {
      const before = ranked(CLOSE(), [{ id: 1, p: 0.21, at: 11 }, { id: 7, p: 0.2, at: 11 }, { id: 2, p: 0.19, at: 11 }]);
      const shown = page([CLOSE()], [], [before, first(12), first(13), first(14)]);
      expect(shown.line(904)).toBe("Marlow · 20%");
      blank(shown.badges(904));
    });

    test("a first reply that agrees with the rows leaves the served places standing", () => {
      const agrees = ranked(CLOSE(), [{ id: 1, p: 0.21, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: 2, p: 0.19, at: 12 }], { 3: 12, 4: 12 });
      const shown = page([CLOSE()], [], [agrees]);
      expect(shown.line(904)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(904)).toEqual(SERVED_CLOSE);
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("a displayed row level with the lowest price the reply sends is not contradicted", () => {
      // 21, 20 and an unlisted option at 19: Hillside, shown at 19, may be level with it.
      const level = ranked(CLOSE(), [{ id: 1, p: 0.21, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: UNLISTED, p: 0.19, at: 12 }], { 2: 12 });
      const shown = page([CLOSE()], [], [level]);
      expect(shown.line(904)).toBe("Marlow · 20% #2 of 6");
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("the named row itself, omitted from a reply it should be in: its line and row print one number, no place", () => {
      const without = ranked(CLOSE(), [{ id: 1, p: 0.21, at: 12 }, { id: 2, p: 0.19, at: 12 }, { id: 3, p: 0.18, at: 12 }], { 7: 12 });
      const shown = page([CLOSE()], [], [without]);
      expect(shown.line(904)).toBe("Marlow · 20%");
      expect(shown.inside(904, "Marlow")).toBe("20%");
      blank(shown.badges(904));
    });

    test("a row that prints a result is not a price for the reply to contradict", () => {
      const card = CLOSE();
      card.top_outcomes = card.top_outcomes!.map((o) => (o.id === 1 ? { ...o, resolution_source: "api_settlement" } : o));
      const shown = page([card], [], [first(12)]);
      expect(shown.book.get(904)?.has(1)).toBe(false);
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("a ranked reply that carries no dates: its own options stand, the omitted leader does not", () => {
      const undated = (reply: DiscoverPriceCards): DiscoverPriceCards => {
        const copy = JSON.parse(JSON.stringify(reply));
        for (const item of copy.items) {
          delete item.data.outcome_revision_at;
          for (const leg of item.data.top_outcomes) delete leg.price_revision_at;
        }
        return copy as DiscoverPriceCards;
      };
      const shown = page([CLOSE()], [], [undated(first(12)), undated(first(12))]);
      expect(shown.line(904)).toBe("Marlow · 20%");
      blank(shown.badges(904));
      expect(shown.book.get(904)?.get(1)).toMatchObject({ probability: 0.21, revision: null, unpriced: true });
      expect(shown.book.get(904)?.get(7)?.unpriced).toBeUndefined();
      expect(shown.book.get(904)?.get(2)?.unpriced).toBeUndefined();
      // Priced again, with or without a date, it is counted again.
      const back = undated(ranked(CLOSE(), [{ id: 1, p: 0.22 }, { id: 7, p: 0.2 }, { id: 2, p: 0.19 }]));
      expect(page([CLOSE()], [], [undated(first(12)), back]).line(904)).toBe("Marlow · 20% #2 of 6");
    });

    test("a reply with no ranks is not the route's top list and contradicts nothing", () => {
      const loose = answer(CLOSE(), [{ id: 7, p: 0.2, at: 12 }, { id: 2, p: 0.19, at: 12 }, { id: 3, p: 0.18, at: 12 }], { 1: 12 });
      const shown = page([CLOSE()], [], [loose]);
      expect(shown.line(904)).toBe("Marlow · 20% #2 of 6");
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("a reply that prices none of its options contradicts nothing", () => {
      const empty = ranked(CLOSE(), [{ id: 7, p: null, at: 12 }, { id: 2, p: null, at: 12 }], { 1: 12 });
      const shown = page([CLOSE()], [], [empty]);
      expect(shown.book.get(904)?.has(1)).toBe(false);
      expect(shown.market(904).live_place_unknown).toBeUndefined();
    });

    test("a card that lists its whole board: the first reply omits the row that led it", () => {
      // Three of three: Lakeside 45, Marlow 30 (named, second), Hillside 25.
      const reply = () => ranked(three(), [{ id: 7, p: 0.3, at: 12 }, { id: 2, p: 0.25, at: 12 }], { 1: 12 });
      for (const answers of [[reply()], [reply(), reply(), reply()]]) {
        const shown = page([three()], [], answers);
        expect(shown.line(900)).toBe("Marlow · 30%");
        expect(shown.badges(900).map(([, badge]) => badge)).toEqual(["", "", ""]);
        expect(shown.inside(900, "Lakeside")).toBe("45%");
        const card = text(renderToStaticMarkup(<SearchFamilyCard family={family(shown.market(900))} />));
        expect(card).toContain("Marlow · 30%");
        expect(card).not.toContain("leads");
      }
    });
  });

  describe.each(["kalshi", "polymarket"])("%s: the earlier journeys with the route's ranks on every reply", (source) => {
    // The cases above this block hand the book loose replies. These are the same
    // journeys in the route's shape, to show the first-reply check leaves them be.
    test("an unlisted option crosses above the named one: third, the rows renumbered", () => {
      const reply = (minute: number) =>
        ranked(SIX(source), [{ id: 1, p: 0.25, at: minute }, { id: UNLISTED, p: 0.23, at: minute }, { id: 7, p: 0.2, at: minute }]);
      const shown = page([SIX(source)], [], [reply(11), reply(12)]);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(shown.badges(903).map(([, badge]) => badge)).toEqual(["1", "3", "4", "5", "6"]);
      expect(shown.market(903).live_place_unknown).toBeUndefined();
    });

    test("a first reply of the served top three changes nothing", () => {
      const reply = ranked(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: 7, p: 0.2, at: 11 }, { id: 2, p: 0.18, at: 11 }], { 3: 11, 4: 11, [UNLISTED]: 11 });
      const shown = page([SIX(source)], [], [reply, reply]);
      expect(shown.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(shown.badges(903)).toEqual(SERVED);
    });

    test("a row the book holds a date for is judged by its date, not by the reply's list", () => {
      // Hillside priced at 23 and dated; the next reply leaves it out and dates it
      // the same. The route's own date says its price has not been rewritten.
      const crossed = ranked(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: 2, p: 0.23, at: 11 }, { id: 7, p: 0.2, at: 11 }]);
      const same = ranked(SIX(source), [{ id: 1, p: 0.25, at: 12 }, { id: 7, p: 0.2, at: 12 }, { id: 3, p: 0.15, at: 12 }], { 2: 11 });
      const shown = page([SIX(source)], [], [crossed, same]);
      expect(shown.line(903)).toBe("Marlow · 20% #3 of 6");
      expect(shown.market(903).live_place_unknown).toBeUndefined();
    });

    test("a displayed option crosses above, leaves with a later date, and returns", () => {
      const crossed = ranked(SIX(source), [{ id: 1, p: 0.25, at: 11 }, { id: 2, p: 0.23, at: 11 }, { id: 7, p: 0.2, at: 11 }]);
      const departed = (minute: number) =>
        ranked(SIX(source), [{ id: 1, p: 0.25, at: minute }, { id: 7, p: 0.2, at: minute }, { id: 3, p: 0.15, at: minute }], { 2: minute });
      const back = ranked(SIX(source), [{ id: 1, p: 0.25, at: 15 }, { id: 7, p: 0.2, at: 15 }, { id: 2, p: 0.19, at: 15 }]);
      expect(page([SIX(source)], [], [crossed]).line(903)).toBe("Marlow · 20% #3 of 6");
      const gone = page([SIX(source)], [], [crossed, departed(12), departed(13), departed(14)]);
      expect(gone.line(903)).toBe("Marlow · 20%");
      expect(gone.badges(903).map(([, badge]) => badge)).toEqual(["", "", "", "", ""]);
      const returned = page([SIX(source)], [], [crossed, departed(12), departed(13), departed(14), back]);
      expect(returned.line(903)).toBe("Marlow · 20% #2 of 6");
      expect(returned.badges(903)).toEqual(SERVED);
    });
  });

  describe.each(["kalshi", "polymarket"])("%s: the family row names a leader only when it leads the board", (source) => {
    // Coordinator's replay. Two successive committed answers move the unlisted
    // sixth above the old leader and keep it first. The flat card badged the old
    // leader second; the family row went on saying the old leader "leads".
    const first = (minute: number, sixth: number) =>
      answer(SIX(source), [{ id: UNLISTED, p: sixth, at: minute }, { id: 1, p: 0.25, at: minute }, { id: 7, p: 0.2, at: minute }]);
    const other = (id: number): FuturesMarket =>
      market(id, "Riverton Cup Winner", [row(11, "Ashby", 0.6), row(12, "Brook", 0.4)], { source });
    const positions: [string, (card: FuturesMarket) => FuturesFamily, (shown: ReturnType<typeof page>) => string | null][] = [
      ["headline", (card) => family(card), (shown) => shown.card(903)],
      ["member", (card) => family(other(950), [card]), (shown) => shown.card(950)],
    ];

    describe.each(positions)("as the family's %s", (_position, build, read) => {
      test("as served the old leader leads", () => {
        expect(read(page([], [build(SIX(source))], []))).toContain("Lakeside 25% leads");
      });

      test("after two answers with the unlisted option first, nobody is said to lead", () => {
        const shown = page([], [build(SIX(source))], [first(11, 0.27), first(12, 0.28)]);
        const text = read(shown) ?? "";
        expect(text).toContain("Marlow · 20%");
        expect(text).not.toContain("leads");
        expect(text).not.toContain("Lakeside 25%");
        // The flat card of the same market agrees: the old leader is second.
        const flat = page([SIX(source)], [], [first(11, 0.27), first(12, 0.28)]);
        expect(flat.badges(903).map(([, badge]) => badge)).toEqual(["2", "3", "4", "5", "6"]);
        expect(flat.line(903)).toBe("Marlow · 20% #3 of 6");
      });

      test("the return crossing: back below the old leader, the old leader leads again", () => {
        const shown = page([], [build(SIX(source))], [first(11, 0.27), first(12, 0.28), first(13, 0.22)]);
        expect(read(shown)).toContain("Lakeside 25% leads");
        const below = page([], [build(SIX(source))], [first(11, 0.27), first(12, 0.28), first(13, 0.1)]);
        expect(read(below)).toContain("Lakeside 25% leads");
      });

      test("level with the old leader it is not ahead of it", () => {
        expect(read(page([], [build(SIX(source))], [first(11, 0.25)]))).toContain("Lakeside 25% leads");
      });

      test("when it leaves with a later date and no price, nobody is said to lead", () => {
        const gone = answer(
          SIX(source),
          [{ id: 1, p: 0.25, at: 13 }, { id: 7, p: 0.2, at: 13 }, { id: 2, p: 0.18, at: 13 }],
          { [UNLISTED]: 13 },
        );
        const text = read(page([], [build(SIX(source))], [first(11, 0.27), first(12, 0.28), gone])) ?? "";
        expect(text).toContain("Marlow · 20%");
        expect(text).not.toContain("leads");
      });
    });
  });

  test("with unseen options ahead of it, a re-priced unlisted option leaves the place out, above and on the row", () => {
    // Fourth of 74 as the server counted it, but only two of the three ahead are
    // listed here: the unlisted one may or may not be the third.
    const deep = (): FuturesMarket =>
      market(
        904,
        "Men's 2030 College Basketball Champion",
        [
          row(1, "Lakeside", 0.265),
          row(2, "Hillside", 0.11),
          row(7, "Marlow", 0.07, { query_match: true, matched_rank: 4 }),
          row(4, "Northgate", 0.05),
        ],
        { outcome_count: 74, matched_outcome: { id: 7, name: "Marlow", probability: 0.07, rank: 4, entity_id: null } },
      );
    for (const p of [0.09, 0.03]) {
      const shown = page([deep()], [], [answer(deep(), [{ id: 50, p }])]);
      expect(shown.line(904)).toBe("Marlow · 7%");
      expect(shown.badges(904).find(([label]) => label === "Marlow")).toEqual(["Marlow", ""]);
      noPlaceTwice(shown.badges(904));
    }
    // With nothing unlisted in the book the served place stands,
    expect(page([deep()], [], [answer(deep(), [{ id: 1, p: 0.3 }])]).line(904)).toBe("Marlow · 7% #4 of 74");
    // and is corrected by the listed rows seen to cross it: one passing it,
    expect(page([deep()], [], [answer(deep(), [{ id: 4, p: 0.08 }])]).line(904)).toBe("Marlow · 7% #5 of 74");
    // one falling behind it,
    expect(page([deep()], [], [answer(deep(), [{ id: 2, p: 0.06 }])]).line(904)).toBe("Marlow · 7% #3 of 74");
    // and one whose price is withheld, which is ahead of nothing.
    expect(page([deep()], [], [answer(deep(), [{ id: 2, p: null }])]).line(904)).toBe("Marlow · 7% #3 of 74");
    const passed = page([deep()], [], [answer(deep(), [{ id: 4, p: 0.08 }])]);
    expect(passed.badges(904).find(([label]) => label === "Marlow")).toEqual(["Marlow", "5"]);
  });

  test("a card the book holds nothing unlisted for is the same object, with no new field", () => {
    const card = SIX("kalshi");
    const book = adoptSearchPriceCards(new Map(), [card], answer(card, [{ id: 1, p: 0.25 }]), new Set([903]));
    const drawn = patchSearchFutures(card, book);
    expect(drawn).toBe(card);
    expect("live_unlisted_prices" in drawn).toBe(false);
  });
});
