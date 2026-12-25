/**
 * #16675: a signed-in Rodeo or Showdown answer is saved with its real market.
 *
 * A card the Rodeo bank serves is named by its own number: `srv-4501` is CARD 4501.
 * The market it is about is a different number, sent with the card. The website used
 * to read the card number out of the id and save it as the market, so every such
 * answer named the wrong market (and now and then an unrelated real one).
 *
 * These hold that:
 *  - a served card's answer carries the market the server sent with the card;
 *  - it carries nothing when the page does not have that market (the server then
 *    fills it from the card bank), and never the card's own number;
 *  - cards that name their market in their id are saved as before;
 *  - a play kept on the device before this change still saves.
 *
 * Every card, market and number here is made up.
 */
import fs from "fs";
import path from "path";

import type { RodeoCard, RodeoPlay } from "@/lib/guess/rodeo";
import { decodeServedDeck } from "@/lib/guess/rodeoServed";
import { loadRodeo, saveRodeo } from "@/lib/guess/rodeoStorage";
import {
  buildRodeoRunSyncPayload,
  buildShowdownSyncPayload,
  marketIdForSave,
  parseMarketIdFromCardId,
  readMarketId,
} from "@/lib/guess/sync";

const OPTIONS = { dayPt: "2031-03-04", source: "live" as const };

const card = (id: string, extra: Partial<RodeoCard> = {}): RodeoCard => ({
  id,
  topic: "Sports",
  prompt: "A made-up team wins the made-up cup",
  sub: "Made-up cup",
  answer: 40,
  ...extra,
});

const play = (cardId: string, extra: Partial<RodeoPlay> = {}): RodeoPlay => ({
  cardId,
  topic: "Sports",
  answer: 40,
  guess: 45,
  ...extra,
});

const showdownMarkets = (cards: RodeoCard[]) =>
  buildShowdownSyncPayload(cards, cards.map(() => 50), [], "made-up-round", OPTIONS).answers.map((a) => a.market_id);

const rodeoMarkets = (plays: RodeoPlay[]) =>
  buildRodeoRunSyncPayload(plays, 0, "made-up-run", OPTIONS).answers.map((a) => a.market_id);

describe("what a card id says about its market", () => {
  test.each([
    ["srv-4501", null],
    ["SRV-4501", null],
    [" srv-9 ", null],
    ["m-77", 77],
    ["market-77-x", 77],
    ["M-5-extra", 5],
    ["m-0", null],
    ["e1", null],
    ["m1", null],
    ["rodeo-3", null],
    ["", null],
  ])("%j names market %j", (id, market) => {
    expect(parseMarketIdFromCardId(id)).toBe(market);
  });

  test.each([
    [80001, 80001],
    ["80001", 80001],
    [" 80001 ", 80001],
    [2147483647, 2147483647],
    [2147483648, null],
    ["80001x", null],
    ["8e4", null],
    [0, null],
    [-5, null],
    [1.5, null],
    ["", null],
    [null, null],
    [undefined, null],
    [{}, null],
    [true, null],
  ])("a market sent as %j is read as %j", (raw, market) => {
    expect(readMarketId(raw)).toBe(market);
  });

  test("a served card takes the market sent with it, and never its own number", () => {
    expect(marketIdForSave("srv-4501", "80001")).toBe(80001);
    expect(marketIdForSave("srv-4501", 80001)).toBe(80001);
    expect(marketIdForSave("srv-4501", undefined)).toBeNull();
    expect(marketIdForSave("srv-4501", "not a number")).toBeNull();
    // A market that really is number 4501 is still that market when the server says so.
    expect(marketIdForSave("srv-9", 4501)).toBe(4501);
    // A card that names its market in its id does not need one sent, and ignores one.
    expect(marketIdForSave("m-77-x", undefined)).toBe(77);
    expect(marketIdForSave("m-77-x", 80001)).toBe(77);
    expect(marketIdForSave("rodeo-3", 80001)).toBeNull();
  });
});

describe("a Showdown round saved to the account", () => {
  test("each answer names the market that came with its card", () => {
    const cards = [
      card("srv-4501", { marketId: "80001" }), // as the website keeps a served card
      card("srv-4502", { market_id: 80002 }), // the server's own spelling
      card("srv-4503"), // a hosted round's cards come without their market
      card("sports-01"), // one of the page's own cards
      card("m-77-x"),
    ];
    expect(showdownMarkets(cards)).toEqual([80001, 80002, null, null, 77]);
  });

  test("no answer is ever saved under its card's number", () => {
    const numbers = [4501, 4502, 4503, 4504];
    const without = numbers.map((n) => card(`srv-${n}`));
    const withMarket = numbers.map((n) => card(`srv-${n}`, { marketId: String(80000 + n) }));
    for (const market of [...showdownMarkets(without), ...showdownMarkets(withMarket)]) {
      expect(numbers).not.toContain(market);
    }
    // The card itself is still named, so an older reader can find it.
    const payload = buildShowdownSyncPayload(without, without.map(() => 50), [], "r", OPTIONS);
    expect(payload.answers.map((a) => a.card_id)).toEqual(numbers.map((n) => `srv-${n}`));
    expect(payload.game_kind).toBe("showdown");
  });

  test("market 4501 and card 4501 are told apart", () => {
    // Card 4501 is about market 80001. Card 9 is about the market that happens to be 4501.
    expect(showdownMarkets([card("srv-4501", { marketId: "80001" }), card("srv-9", { marketId: "4501" })])).toEqual([
      80001, 4501,
    ]);
  });
});

describe("a Rodeo run saved to the account", () => {
  test("each answer names the market kept with its play", () => {
    const plays = [
      play("srv-4501", { marketId: "80001" }),
      play("srv-4502", { marketId: 80002 }),
      play("srv-4503"), // kept on the device before this change: no market with it
      play("sports-01"),
      play("srv-4504", { marketId: "garbage" }),
    ];
    const payload = buildRodeoRunSyncPayload(plays, 2, "made-up-run", OPTIONS);
    expect(payload.answers.map((a) => a.market_id)).toEqual([80001, 80002, null, null, null]);
    expect(payload.answers.map((a) => a.card_id)).toEqual(plays.map((p) => p.cardId));
    expect(payload.game_kind).toBe("rodeo");
    for (const market of payload.answers.map((a) => a.market_id)) {
      expect([4501, 4502, 4503, 4504]).not.toContain(market);
    }
  });

  test("the rest of the saved answer is what it was", () => {
    const before = buildRodeoRunSyncPayload([play("srv-4501")], 1, "run", OPTIONS).answers[0];
    const after = buildRodeoRunSyncPayload([play("srv-4501", { marketId: "80001" })], 1, "run", OPTIONS).answers[0];
    expect({ ...after, market_id: null }).toEqual(before);
    expect(Object.keys(after).sort()).toEqual(
      [
        "abs_error", "answer_value", "card_id", "card_index", "card_kind", "categories_snapshot",
        "guess_value", "is_correct", "market_id", "outcome_id", "points", "signed_bias", "topic",
      ].sort(),
    );
  });
});

describe("from the server's card to the saved answer", () => {
  const body = {
    read_at: "2031-03-04T12:00:00+00:00",
    cards: Array.from({ length: 30 }, (_, i) => ({
      id: `srv-${4501 + i}`,
      card_id: 4501 + i,
      market_id: 80001 + i,
      outcome_id: 9001 + i,
      topic: "Sports",
      cluster: `made-up-cluster-${i}`,
      prompt: `A made-up team number ${i} wins the made-up cup`,
      sub: "Made-up cup",
      answer: 40,
      source: "bank",
    })),
  };

  test("the market the server sends with a card is the one that is saved", () => {
    const deck = decodeServedDeck(body);
    expect(deck).not.toBeNull();
    const cards = deck!.cards.slice(0, 10);
    expect(showdownMarkets(cards)).toEqual(cards.map((_, i) => 80001 + i));
    // The Rodeo page keeps the card's market on the play (see the page test below).
    const plays = cards.map((c) => play(c.id, c.marketId !== undefined ? { marketId: c.marketId } : {}));
    expect(rodeoMarkets(plays)).toEqual(cards.map((_, i) => 80001 + i));
  });
});

describe("plays kept on the device", () => {
  const store: Record<string, string> = {};
  const realWindow = (global as unknown as { window?: unknown }).window;

  beforeEach(() => {
    for (const key of Object.keys(store)) delete store[key];
    (global as unknown as { window: unknown }).window = {
      localStorage: {
        getItem: (k: string) => store[k] ?? null,
        setItem: (k: string, v: string) => void (store[k] = v),
        removeItem: (k: string) => void delete store[k],
      },
    };
  });
  afterEach(() => {
    (global as unknown as { window?: unknown }).window = realWindow;
  });

  test("a play keeps its market through a reload, and an older play still loads", () => {
    const plays = [play("srv-4501", { marketId: "80001" }), play("srv-4502")];
    saveRodeo({ plays, best: 1, run: 1 });
    const back = loadRodeo().plays;
    expect(back).toEqual(plays);
    expect(rodeoMarkets(back)).toEqual([80001, null]);
  });
});

describe("the Rodeo page", () => {
  test("keeps the card's market on the play it records", () => {
    const page = fs
      .readFileSync(path.resolve(__dirname, "..", "..", "app", "guess", "rodeo", "page.tsx"), "utf8")
      .replace(/\s+/g, " ");
    expect(page).toContain("...(card.marketId !== undefined ? { marketId: card.marketId } : {}),");
    // And it has only the one place where a play is made.
    expect(page.match(/const play: RodeoPlay = \{/g)).toHaveLength(1);
  });
});
