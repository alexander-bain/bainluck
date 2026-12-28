/**
 * #14073 — a Search card says the number of the option the search names.
 *
 * `stanford march madness` reaches a champion board of seventy schools. The
 * card led with the favourite; the school the reader typed was in the last row
 * or under the cut. The server now states which option was meant
 * (`matched_outcome`); these tests pin what the web prints for it: on the
 * family row (the option and the leader beside it) and on the line above a
 * market card (the option and its place on the board).
 *
 * Every name and number here is invented.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "fs";
import { join } from "path";
import FuturesCard from "@/components/FuturesCard";
import SearchFamilyCard from "@/components/SearchFamilyCard";
import SearchMatchedOutcomeLine from "@/components/SearchMatchedOutcomeLine";
import { matchedOutcomeDisplay } from "@/lib/searchMatchedOutcome";
import type { FuturesFamily, FuturesMarket, FuturesOutcome } from "@/lib/types";

const row = (id: number, name: string, probability: number | null, more: object = {}) =>
  ({ id, name, probability, movement: null, american_odds: null, is_winner: null, ...more }) as unknown as FuturesOutcome;

const MARLOW = { id: 7, name: "Marlow", probability: 0.014, rank: 31, entity_id: null };

/** A champion board as Search serves it: the named option first, the leader next. */
const board = (more: object = {}): FuturesMarket =>
  ({
    id: 900,
    name: "Men's 2030 College Basketball Champion",
    status: "open",
    outcome_count: 74,
    resolution_date: null,
    mutually_exclusive: true,
    top_outcomes: [
      row(7, "Marlow", 0.014, { query_match: true, matched_rank: 31 }),
      row(1, "Lakeside", 0.265),
      row(2, "Hillside", 0.11),
      row(3, "Eastmere", 0.09),
      row(4, "Northgate", 0.07),
    ],
    matched_outcome: MARLOW,
    ...more,
  }) as unknown as FuturesMarket;

const text = (html: string): string =>
  html
    .replace(/<[^>]*>/g, " ")
    .replace(/&gt;/g, ">")
    .replace(/&lt;/g, "<")
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ")
    .trim();

const family = (headline: FuturesMarket, members: FuturesMarket[] = []): FuturesFamily =>
  ({ family_key: "topic:hoops", label: "College Basketball", headline, members, more_count: 0, member_count: 1 + members.length }) as unknown as FuturesFamily;

describe("#14073 — what the card says for the option the search names", () => {
  test("the option, its number, its place, and the leader it trails", () => {
    expect(matchedOutcomeDisplay(board())).toEqual({
      id: 7,
      name: "Marlow",
      percentText: "1%",
      placeText: "#31 of 74",
      leader: { name: "Lakeside", percentText: "27%" },
    });
  });

  test("no field, no words: an older answer and an unmatched card are as they were", () => {
    expect(matchedOutcomeDisplay(board({ matched_outcome: null }))).toBeNull();
    expect(matchedOutcomeDisplay(board({ matched_outcome: undefined }))).toBeNull();
  });

  test("the row's number wins: a live price patch moves the words with the card", () => {
    const patched = board();
    patched.top_outcomes![0] = row(7, "Marlow", 0.031, { query_match: true });
    expect(matchedOutcomeDisplay(patched)?.percentText).toBe("3%");
  });

  test("the field's own number stands in when the rows do not hold the option", () => {
    const market = board({ top_outcomes: [row(1, "Lakeside", 0.265)] });
    expect(matchedOutcomeDisplay(market)).toMatchObject({ percentText: "1%", leader: { name: "Lakeside" } });
  });

  test("a number under half a percent reads <1%, never 0%", () => {
    const market = board({ matched_outcome: { ...MARLOW, probability: 0.002 } });
    market.top_outcomes![0] = row(7, "Marlow", 0.002, { query_match: true });
    expect(matchedOutcomeDisplay(market)?.percentText).toBe("<1%");
  });

  test("the number is rounded the way the card below rounds it, not read from a served whole percent", () => {
    // The card rounds a field's rows from their prices and does not read the
    // row's `rendered_percent`. The line read it, so this fixture printed 2% above
    // a card whose own row said 1%.
    const market = board();
    market.top_outcomes![0] = row(7, "Marlow", 0.0149, { rendered_percent: 2 });
    expect(matchedOutcomeDisplay(market)?.percentText).toBe("1%");
  });

  test.each([
    ["no price to print", { ...MARLOW, probability: null }, row(7, "Marlow", null)],
    ["a zero", { ...MARLOW, probability: 0 }, row(7, "Marlow", 0)],
    // The row is on the card and has gone quiet: the first answer's number is an
    // earlier reading of the same option, and is not put back in its place.
    ["a row whose price is now withheld", MARLOW, row(7, "Marlow", null, { query_match: true })],
    ["a row now at zero", MARLOW, row(7, "Marlow", 0, { query_match: true })],
    ["a graded result", MARLOW, row(7, "Marlow", 1, { is_winner: true, resolution_source: "api_settlement" })],
    ["a graded loss", MARLOW, row(7, "Marlow", 0.014, { resolution_source: "api_settlement" })],
  ])("%s says nothing", (_why, matched, first) => {
    const market = board({ matched_outcome: matched });
    market.top_outcomes![0] = first;
    expect(matchedOutcomeDisplay(market)).toBeNull();
  });

  test("a settled market says nothing: its card shows results", () => {
    expect(matchedOutcomeDisplay(board({ status: "resolved" }))).toBeNull();
  });

  test("the place is left out when it is not known or would mislead", () => {
    const place = (rank: unknown, outcome_count = 74) =>
      matchedOutcomeDisplay(board({ outcome_count, matched_outcome: { ...MARLOW, rank } }))?.placeText;
    expect(place(null)).toBeNull();
    expect(place(1)).toBeNull(); // tied for first: "#1" beside a named leader would be untrue
    expect(place(2.5)).toBeNull();
    expect(place(80)).toBeNull(); // past the count the card prints
    expect(place(2)).toBe("#2 of 74");
  });

  test("with the whole board on the card the place is counted from its rows, not read from the answer", () => {
    const whole = (own: number) =>
      matchedOutcomeDisplay(
        board({
          outcome_count: 3,
          top_outcomes: [row(7, "Marlow", own, { query_match: true }), row(1, "Lakeside", 0.45), row(2, "Hillside", 0.25)],
          matched_outcome: { ...MARLOW, probability: 0.3, rank: 2 },
        }),
      )?.placeText;
    expect(whole(0.3)).toBe("#2 of 3");
    expect(whole(0.5)).toBeNull(); // first: the card leads with it
    expect(whole(0.1)).toBe("#3 of 3");
    expect(whole(0.25)).toBe("#2 of 3"); // tied with the row below: only higher prices are ahead
  });

  test("with part of the board the answer's place is all there is", () => {
    const moved = board();
    moved.top_outcomes![0] = row(7, "Marlow", 0.3, { query_match: true });
    expect(matchedOutcomeDisplay(moved)?.placeText).toBe("#31 of 74");
    // The live patch is what corrects or drops it: `searchMatchedOutcomeLive14073`.
  });

  test("the leader is the highest price among the other rows, whatever their order", () => {
    const market = board();
    market.top_outcomes = [market.top_outcomes![0], row(3, "Eastmere", 0.09), row(1, "Lakeside", 0.265)];
    expect(matchedOutcomeDisplay(market)?.leader).toEqual({ name: "Lakeside", percentText: "27%" });
  });

  test("no leader is named beside an option tied with it, nor a graded row", () => {
    const tied = board({ top_outcomes: [row(7, "Marlow", 0.014), row(1, "Lakeside", 0.014)] });
    expect(matchedOutcomeDisplay(tied)).toMatchObject({ percentText: "1%", leader: null });
    const settled = board({
      top_outcomes: [row(7, "Marlow", 0.014), row(1, "Lakeside", 1, { is_winner: true, resolution_source: "api_settlement" })],
    });
    expect(matchedOutcomeDisplay(settled)?.leader).toBeNull();
  });
});

describe("#14073 — the family row", () => {
  test("prints the named option's number and names the leader beside it", () => {
    const html = renderToStaticMarkup(<SearchFamilyCard family={family(board())} />);
    expect(html).toContain('data-testid="search-answer-matched"');
    expect(text(html)).toContain("Marlow · 1%");
    expect(text(html)).toContain("Lakeside 27% leads");
  });

  test("a card the search names no option of is byte for byte what it was", () => {
    const plain = board({ matched_outcome: null });
    plain.top_outcomes = plain.top_outcomes!.slice(1);
    const html = renderToStaticMarkup(<SearchFamilyCard family={family(plain)} />);
    expect(html).not.toContain("search-answer-matched");
    expect(text(html)).toContain("Lakeside 27%");
    expect(text(html)).not.toContain("leads");
    const absent = { ...plain } as Record<string, unknown>;
    delete absent.matched_outcome;
    expect(renderToStaticMarkup(<SearchFamilyCard family={family(absent as unknown as FuturesMarket)} />)).toBe(html);
  });

  test("a two-sided market keeps its pair: both sides are already printed", () => {
    const duel = board({
      outcome_count: 2,
      top_outcomes: [row(7, "Marlow", 0.35, { query_match: true, matched_rank: 2 }), row(1, "Lakeside", 0.65)],
      matched_outcome: { ...MARLOW, probability: 0.35, rank: 2 },
    });
    const html = renderToStaticMarkup(<SearchFamilyCard family={family(duel)} />);
    expect(html).toContain("search-answer-two-outcome");
    expect(html).not.toContain("search-answer-matched");
  });

  test("each row of a family speaks for its own market", () => {
    const other = board({ id: 901, name: "Men's 2030 College Basketball: Top 4 Seeds", matched_outcome: null });
    other.top_outcomes = other.top_outcomes!.slice(1);
    const html = renderToStaticMarkup(<SearchFamilyCard family={family(board(), [other])} />);
    expect(html.match(/search-answer-matched/g)).toHaveLength(1);
  });

  test("the movement arrow is the named option's own", () => {
    const moved = board();
    moved.top_outcomes![0] = row(7, "Marlow", 0.014, { query_match: true, movement: 0.03 });
    expect(text(renderToStaticMarkup(<SearchFamilyCard family={family(moved)} />))).toMatch(/Marlow · 1% ↑ ?3/);
  });
});

describe("#14073 — the line above a market card", () => {
  test("says the option, its number and its place", () => {
    const html = renderToStaticMarkup(<SearchMatchedOutcomeLine market={board()} />);
    expect(html).toContain('data-testid="search-matched-outcome-900"');
    expect(text(html)).toBe("Marlow · 1% #31 of 74");
  });

  test("renders nothing at all without a matched option", () => {
    expect(renderToStaticMarkup(<SearchMatchedOutcomeLine market={board({ matched_outcome: null })} />)).toBe("");
  });

  test("the page draws it above every flat market card", () => {
    const page = readFileSync(join(__dirname, "../../app/search/page.tsx"), "utf8");
    const line = page.indexOf("<SearchMatchedOutcomeLine market={market} />");
    expect(line).toBeGreaterThan(0);
    expect(page.indexOf("<FuturesCard", line)).toBeGreaterThan(line);
    expect(page.indexOf("<FuturesCard", line) - line).toBeLessThan(120);
  });
});

/** What the Search page draws for one flat market: the line, then the card. */
const together = (market: FuturesMarket) => {
  const html = renderToStaticMarkup(
    <div>
      <SearchMatchedOutcomeLine market={market} />
      <FuturesCard market={market} showSport />
    </div>,
  );
  const line = html.match(/data-testid="search-matched-outcome-\d+"[\s\S]*?tabular-nums[^>]*>([^<]+)<\/span>/);
  const inside = (name: string) =>
    html.match(new RegExp(`data-outcome-label="true"[^>]*>${name}</span>[\\s\\S]*?tabular-nums[^>]*>([^<]+)</span>`));
  return {
    line: line ? text(line[1]) : null,
    card: (name: string) => {
      const hit = inside(name);
      return hit ? text(hit[1]) : null;
    },
  };
};

describe("#14073 — the line and the card under it print one number for the option", () => {
  test("the reviewers' fixture: a served whole percent the card does not read", () => {
    const market = board();
    market.top_outcomes![0] = row(7, "Marlow", 0.0149, { rendered_percent: 2 });
    const drawn = together(market);
    expect(drawn.line).toBe("1%");
    expect(drawn.card("Marlow")).toBe("1%");
  });

  test("a card as the server builds it: the price and its whole percent agree, and so do the two", () => {
    const market = board();
    market.top_outcomes = [
      row(7, "Marlow", 0.02173913, { query_match: true, matched_rank: 31, rendered_percent: 2 }),
      row(1, "Lakeside", 0.32608696, { rendered_percent: 33 }),
      row(2, "Hillside", 0.2173913, { rendered_percent: 22 }),
    ];
    const drawn = together(market);
    expect(drawn.line).toBe("2%");
    expect(drawn.card("Marlow")).toBe("2%");
  });

  test.each([0.002, 0.004, 0.005, 0.0149, 0.015, 0.0249, 0.025, 0.145, 0.155, 0.2449, 0.245])(
    "at a price of %s, with a served whole percent a point off either way or none",
    (price) => {
      const near = Math.round(price * 100);
      for (const served of [undefined, null, near, near + 1, Math.max(0, near - 1)]) {
        const market = board();
        market.top_outcomes![0] = row(7, "Marlow", price, { query_match: true, matched_rank: 31, rendered_percent: served });
        const drawn = together(market);
        expect(drawn.line).not.toBeNull();
        expect(drawn.line).toBe(drawn.card("Marlow"));
      }
    },
  );

  test.each([
    [0.075, 0.925],
    [0.495, 0.505],
    [0.455, 0.545],
    [0.004, 0.996],
  ])("a market of two rows (%s against %s): the pair the card decides is the pair the line reads", (own, other) => {
    const market = board({
      outcome_count: 2,
      top_outcomes: [
        row(7, "Marlow", own, { query_match: true, matched_rank: 2, rendered_percent: 50 }),
        row(1, "Lakeside", other, { rendered_percent: 50 }),
      ],
      matched_outcome: { ...MARLOW, probability: own, rank: 2 },
    });
    const drawn = together(market);
    expect(drawn.line).not.toBeNull();
    expect(drawn.line).toBe(drawn.card("Marlow"));
  });

  test("the pair is decided over the rows the card draws, not a longer list the payload also holds", () => {
    const market = board({
      outcome_count: 5,
      top_outcomes: [row(7, "Marlow", 0.075, { query_match: true, matched_rank: 2 }), row(1, "Lakeside", 0.925)],
      outcomes: [
        row(7, "Marlow", 0.075),
        row(1, "Lakeside", 0.925),
        row(2, "Hillside", null),
        row(3, "Eastmere", null),
        row(4, "Northgate", null),
      ],
      matched_outcome: { ...MARLOW, probability: 0.075, rank: 2 },
    });
    const drawn = together(market);
    expect(drawn.line).toBe("7%");
    expect(drawn.card("Marlow")).toBe("7%");
  });

  test("the leader named beside the option on a family row is rounded from its price too", () => {
    const market = board();
    market.top_outcomes![1] = row(1, "Lakeside", 0.2649, { rendered_percent: 27 });
    expect(matchedOutcomeDisplay(market)?.leader).toEqual({ name: "Lakeside", percentText: "26%" });
    expect(together(market).card("Lakeside")).toBe("26%");
  });
});

describe("#14073 — a pinned row whose place is not known prints no digit", () => {
  /** [label, badge] per row of the card, in screen order; "" for a row with no digit. */
  const badges = (market: FuturesMarket): [string, string][] =>
    [
      ...renderToStaticMarkup(<FuturesCard market={market} showSport />).matchAll(
        /<span class="[^"]*w-5 h-5 flex items-center justify-center text-\[10px\][^"]*">(\d*)<\/span>[\s\S]*?data-outcome-label[^>]*>([^<]+)<\/span>/g,
      ),
    ].map(([, badge, label]) => [label, badge] as [string, string]);

  const pinned = (more: object) =>
    board({
      top_outcomes: [row(1, "Lakeside", 0.265), row(2, "Hillside", 0.11), row(7, "Marlow", 0.1, more), row(3, "Eastmere", 0.09)],
    });

  test("null is 'print none', and the row's index is not a fallback for it", () => {
    expect(badges(pinned({ query_match: true, matched_rank: null }))).toEqual([
      ["Lakeside", "1"],
      ["Hillside", "2"],
      ["Marlow", ""],
      ["Eastmere", "4"],
    ]);
  });

  test("a known place is printed, and a row that was never stamped still counts its index", () => {
    expect(badges(pinned({ query_match: true, matched_rank: 3 })).map(([, badge]) => badge)).toEqual(["1", "2", "3", "4"]);
    expect(badges(pinned({ query_match: true })).map(([, badge]) => badge)).toEqual(["1", "2", "3", "4"]);
    // Only the row that answered the search is ever withheld.
    expect(badges(pinned({ matched_rank: null })).map(([, badge]) => badge)).toEqual(["1", "2", "3", "4"]);
  });
});

describe("#14073 — the house rules these two surfaces keep", () => {
  const sources = ["components/SearchMatchedOutcomeLine.tsx", "lib/searchMatchedOutcome.ts"].map((file) =>
    readFileSync(join(__dirname, "../..", file), "utf8"),
  );

  test("probabilities only: no betting price is typed, read or printed", () => {
    for (const source of sources) expect(source.replace(/\/\/.*|\/\*[\s\S]*?\*\//g, "")).not.toContain("american_odds");
    const types = readFileSync(join(__dirname, "../../lib/types.ts"), "utf8");
    const shape = types.slice(types.indexOf("export interface SearchMatchedOutcome {"));
    expect(shape.slice(0, shape.indexOf("\n}\n"))).not.toMatch(/odds/i);
    // An answer from an older server that still carries one: nothing prints it.
    const older = { ...MARLOW, american_odds: 7300 } as unknown as FuturesMarket["matched_outcome"];
    const html = renderToStaticMarkup(<SearchMatchedOutcomeLine market={board({ matched_outcome: older })} />);
    expect(html).not.toContain("7300");
  });

  test("light-mode tokens only: no dark class and no hex colour", () => {
    for (const source of sources) {
      expect(source).not.toMatch(/\bdark:/);
      expect(source).not.toMatch(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b(?![0-9])/);
    }
  });

  test("no percent is rounded here: the one formatter prints it", () => {
    for (const source of sources) expect(source).not.toMatch(/Math\.round|toFixed/);
  });
});
