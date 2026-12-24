/** @jest-environment jsdom */
/**
 * #16312: a card a person voted down does not come back in the solo Rodeo
 * while at least ten other cards are left. The bank itself keeps its length:
 * the order holds positions in it.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({ trackEvent: jest.fn() }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import { loadVotedDownCardIds, saveCardVote } from "@/lib/guess/api";
import { dealUnplayedFirst, resumeRodeo } from "@/lib/guess/rodeo";
import { saveRodeo } from "@/lib/guess/rodeoStorage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

const bankOf = (count: number): string[] => Array.from({ length: count }, (_, i) => `card-${i}`);
const dealtIds = (bank: string[], order: number[]): string[] => order.map((position) => bank[position]);

describe("the deal leaves out cards voted down (#16312)", () => {
  it("30 cards, all seen, five voted down: none of the five is dealt, every other card once", () => {
    const bank = bankOf(30);
    const down = ["card-2", "card-9", "card-14", "card-21", "card-29"];
    const dealt = dealtIds(bank, dealUnplayedFirst(bank, bank, makeRng(11), undefined, [], down));
    expect([...dealt].sort()).toEqual(bank.filter((id) => !down.includes(id)).sort());
  });

  it("12 cards with five voted down: fewer than ten would remain, so all 12 are dealt", () => {
    const bank = bankOf(12);
    const down = bank.slice(0, 5);
    const dealt = dealtIds(bank, dealUnplayedFirst(bank, bank, makeRng(12), undefined, [], down));
    expect([...dealt].sort()).toEqual([...bank].sort());
  });

  it("a card voted down so long ago that its play was dropped still stays out", () => {
    const bank = bankOf(30);
    const dealt = dealtIds(bank, resumeRodeo([], 0, bank, makeRng(13), [], undefined, ["card-7"]).order);
    expect(dealt).toHaveLength(29);
    expect(dealt).not.toContain("card-7");
  });

  it("no votes: the same order as before", () => {
    const bank = bankOf(30);
    const seen = bank.slice(0, 20);
    expect(dealUnplayedFirst(bank, seen, makeRng(14), "card-3", ["card-3"], [])).toEqual(
      dealUnplayedFirst(bank, seen, makeRng(14), "card-3", ["card-3"]),
    );
  });
});

describe("the votes this device remembers (#16312)", () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => jest.restoreAllMocks());

  it("reads the card thumbs over all days, and the latest one wins", () => {
    saveCardVote("2020-01-05", "srv-1", "card", "down");
    saveCardVote("2020-01-05", "srv-2", "card", "up");
    saveCardVote("2020-01-09", "srv-3", "card", "down");
    saveCardVote("2020-01-05", "srv-3", "card", "up");
    saveCardVote("2020-01-05", "srv-4", "card", "down");
    saveCardVote("2020-01-09", "srv-4", "card", "up");
    saveCardVote("2020-01-05", "srv-5", "roast", "no");
    window.localStorage.setItem("guess_vote_reason:2020-01-05:srv-2", "confusing");
    expect(loadVotedDownCardIds().sort()).toEqual(["srv-1", "srv-3"]);
  });

  it("a blocked store reads as no votes", () => {
    saveCardVote("2020-01-05", "srv-1", "card", "down");
    jest.spyOn(Storage.prototype, "key").mockImplementation(() => {
      throw new Error("storage is blocked");
    });
    expect(loadVotedDownCardIds()).toEqual([]);
  });
});

describe("the Rodeo page deals by them (#16312)", () => {
  const origFetch = globalThis.fetch;
  // Twenty is the fewest served cards the page deals from.
  const cards = Array.from({ length: 20 }, (_, i) => ({
    id: `srv-${i}`,
    topic: "Sports",
    prompt: `Harbor City wins match ${i}`,
    sub: "Harbor Cup",
    answer: 50,
  }));
  let host: HTMLDivElement;
  let root: Root | null = null;

  async function flushUi(rounds = 6): Promise<void> {
    for (let i = 0; i < rounds; i += 1) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  const shownId = (): string =>
    cards.find((c) => c.prompt === host.querySelector('[data-testid="rodeo-card"] h2')!.textContent)!.id;

  async function playOne(): Promise<string> {
    const id = shownId();
    for (const testId of ["rodeo-lock", "rodeo-next"]) {
      await act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)!.click();
      });
    }
    return id;
  }

  async function open(): Promise<void> {
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
  }

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2020-01-07T12:00:00Z" }),
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    host.remove();
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  it("the first deal of a visit leaves them out", async () => {
    jest.spyOn(Math, "random").mockReturnValue(0.9999);
    saveRodeo({ plays: cards.map((c) => ({ cardId: c.id, topic: "Sports", answer: 50, guess: 50 })), best: 20 });
    // With this draw the deal keeps the bank's order, so card 0 would be first.
    saveCardVote("2020-01-05", "srv-0", "card", "down");
    saveCardVote("2020-01-05", "srv-1", "card", "down");
    await open();
    expect(shownId()).toBe("srv-2");
  });

  it("so does the deal after the last card, which starts at its own first card and deals each other card once", async () => {
    await open();
    const firstRound: string[] = [];
    for (let i = 0; i < cards.length; i += 1) {
      const id = shownId();
      if (id === "srv-3" || id === "srv-8" || id === "srv-11") saveCardVote("2020-01-05", id, "card", "down");
      firstRound.push(await playOne());
    }
    expect(new Set(firstRound).size).toBe(20);
    const secondRound: string[] = [];
    for (let i = 0; i < 17; i += 1) secondRound.push(await playOne());
    expect([...secondRound].sort()).toEqual(
      cards.map((c) => c.id).filter((id) => !["srv-3", "srv-8", "srv-11"].includes(id)).sort(),
    );
  });
});
