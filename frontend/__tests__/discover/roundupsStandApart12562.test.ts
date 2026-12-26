/**
 * #12562 — the last step of Discover's order: from the eleventh card on, a round-up never
 * stands beside another grouped card, whatever moved the cards before. Made-up cards.
 */
import { keepRoundupsApart, OPENING_PLACES, roundupsTouch } from "@/lib/discover/roundupsApart";
import type { FeedItem } from "@/lib/types";

/** `g` a game, `m` a market, `R` a round-up, `B` a themed bundle, `W` a week's collection. */
const card = (letter: string, id: string): FeedItem =>
  ({
    g: { type: "event", data: { id, sport: "americanfootball_nfl" } },
    m: { type: "futures", data: { id, llm_sport_category: "politics" } },
    R: { type: "bundle", data: { id, kind: "roundup", items: [] } },
    B: { type: "bundle", data: { id, kind: "theme", items: [] } },
    W: { type: "collection", id, name: "NFL Week 5", slug: "nfl-week-5", data: { id } },
  })[letter] as unknown as FeedItem;

const TEN = "RRRRmRRRRR"; // nine grouped cards in the first ten, as the opening mix deals them
const cards = (letters: string) => [...letters].map((letter, i) => card(letter, `${letter}${i}`));
const letters = (list: FeedItem[]) =>
  list.map((c) => (c.type === "event" ? "g" : c.type === "futures" ? "m" : c.type === "collection" ? "W" : (c.data as { kind: string }).kind === "roundup" ? "R" : "B")).join("");
const after = (rest: string) => letters(keepRoundupsApart(cards(TEN + rest), (c) => c)).slice(TEN.length);
const id = (c: FeedItem) => (c.data as { id: string }).id;
const touches = (list: FeedItem[]) =>
  list.some((c, i) => i > OPENING_PLACES && roundupsTouch(list[i - 1], c));

describe("a round-up beside another grouped card", () => {
  it.each([
    ["above the week's collection: it goes below the game the collection leads", "gRWgmg", "gWgRmg"],
    ["below the collection's game: apart already", "gWgRmg", "gWgRmg"],
    ["two round-ups in a row: the second takes the next gap", "gRRmgm", "gRmRgm"],
    ["three in a row keep their order", "gRRRmgmg", "gRmRgRmg"],
    ["beside a themed bundle", "gBRmg", "gBmRg"],
    ["right after the opening, which ends with a grouped card", "Rgmg", "gRmg"],
    ["at the end of the list there is no next gap: it takes the last one", "gmgmRW", "gmgRmW"],
  ])("%s", (_what, before, now) => {
    expect(after(before)).toBe(now);
  });

  it("leaves the first ten as the server dealt them", () => {
    expect(letters(keepRoundupsApart(cards(TEN + "gmg"), (c) => c)).slice(0, 10)).toBe(TEN);
  });

  it("leaves a bundle beside a collection: the rule is about round-ups", () => {
    expect(after("gBWgm")).toBe("gBWgm");
  });

  it("keeps every card when there is no room at all", () => {
    expect(after("RRR")).toBe("RRR");
  });
});

it("holds for 2,000 random lists: apart, nothing lost, every other card in its order, no round-up earlier while cards follow", () => {
  let seed = 12562;
  const next = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  for (let n = 0; n < 2000; n += 1) {
    const length = 20 + Math.floor(next() * 80);
    const list = cards(TEN + Array.from({ length }, () => "gggmmgmgmmgRRBW"[Math.floor(next() * 15)]).join(""));
    const shown = keepRoundupsApart(list, (c) => c);

    expect(touches(shown)).toBe(false);
    expect([...shown.map(id)].sort()).toEqual([...list.map(id)].sort());
    const others = (cs: FeedItem[]) => cs.filter((c) => letters([c]) !== "R").map(id);
    expect(others(shown)).toEqual(others(list));
    const rounds = (cs: FeedItem[]) => cs.filter((c) => letters([c]) === "R").map(id);
    expect(rounds(shown).length).toBe(rounds(list).length);
  }
});
