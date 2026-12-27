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
import {
  adoptSearchPriceCards,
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

/** One `price-cards` answer for a card, with the card's own id and source. */
const answer = (card: FuturesMarket, legs: Leg[]): DiscoverPriceCards => {
  const item = {
    type: "futures",
    data: {
      id: card.id,
      name: card.name,
      source: card.source,
      status: "open",
      top_outcomes: legs.map((leg) => ({
        id: leg.id,
        name: String(leg.id),
        probability: leg.p,
        rank: null,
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

  test("its own price moving leaves the place out: rows the card does not hold may lie between", () => {
    const shown = page([field()], [], [answer(field(), [{ id: 7, p: 0.1 }])]);
    expect(shown.line(901)).toBe("Marlow · 10%");
    expect(shown.market(901).matched_outcome).toMatchObject({ probability: 0.1, rank: null });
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
    expect(text(renderToStaticMarkup(<SearchMatchedOutcomeLine market={moved} />))).toBe("Marlow · 20%");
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
