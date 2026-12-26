/** @jest-environment jsdom */
/**
 * #15481: three Showdown cards in four came from a past Daily, so people who play
 * the Daily met cards they knew, with their numbers. The server marks those cards
 * and deals the ones a player knows last; a device that has finished a Daily now
 * tells it which those are.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import { decodeServedDeck, SERVED_ASK } from "@/lib/guess/rodeoServed";
import { loadCardsMetInDaily, saveCardsFromDaily } from "@/lib/guess/rodeoStorage";
import { createShowdownRematch, submitShowdownEntry } from "@/lib/guess/showdownApi";
import { saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const TOPICS = ["Sports", "Screen and music", "Space and tech", "World and money"];
/** 30 cards from past Dailies, then 12 that were never in one. */
const SERVED = Array.from({ length: 42 }, (_, i) => ({
  id: `srv-${i + 1}`,
  topic: TOPICS[i % 4],
  prompt: `Made up card ${i + 1} happens.`,
  sub: "Made up context.",
  answer: 40,
  market_id: 1000 + i,
  source: i < 30 ? "daily_stock" : "machine",
}));
const BODY = { read_at: "2024-11-15T20:00:00Z", cards: SERVED };
const FROM_DAILY = SERVED.slice(0, 30).map((c) => c.id);

const finishADaily = () =>
  saveGame({ packId: "2024-11-14", phase: "results", index: 0, turn: 0, here: [], link: [] });

let host: HTMLDivElement;
let root: Root;
let sent: Array<{ seen_card_ids?: number[] }>;
const originalFetch = global.fetch;

beforeEach(() => {
  window.localStorage.clear();
  window.scrollTo = jest.fn();
  jest.spyOn(window.history, "replaceState").mockImplementation(() => {});
  sent = [];
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes("/rodeo/cards")) return { ok: true, status: 200, json: async () => BODY } as Response;
    sent.push(JSON.parse(String(init?.body ?? "{}")));
    return { ok: false, status: 503, json: async () => ({}) } as Response;
  }) as jest.Mock;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  global.fetch = originalFetch;
  jest.restoreAllMocks();
});

const at = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
async function click(testId: string) {
  await act(async () => at(testId)!.click());
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function openShowdown() {
  await act(async () => root.render(<ShowdownPage />));
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("#15481: a Daily player's link round starts with the cards that were never in a Daily", () => {
  it("reads which served cards were in a Daily, and asks for the whole bank", () => {
    expect(decodeServedDeck(BODY)?.fromDaily).toEqual(FROM_DAILY);
    expect(SERVED_ASK).toBe(200);
  });

  it("knows them only where a Daily has been finished", () => {
    saveCardsFromDaily(["srv-1", "srv-2"]);
    expect(loadCardsMetInDaily()).toEqual([]);
    finishADaily();
    expect(loadCardsMetInDaily()).toEqual(["srv-1", "srv-2"]);
  });

  it("names them to the server when a link round is dealt", async () => {
    finishADaily();
    await openShowdown();
    await click("showdown-start-link");
    expect(sent[0].seen_card_ids).toEqual(FROM_DAILY.map((id) => Number(id.slice(4))));
  });

  it("names them with a friend's entry and a rematch, before the cards dealt here", async () => {
    saveCardsFromDaily(["srv-1", "srv-2", "srv-3"]);
    finishADaily();
    const seen = ["srv-2", "srv-40"];
    await submitShowdownEntry("ab12cd34ef56", { nickname: "P", guesses: Array(10).fill(50), seatToken: "x".repeat(16), seenIds: seen }).catch(() => {});
    await createShowdownRematch("ab12cd34ef56", "x".repeat(16), seen).catch(() => {});
    expect(sent.map((body) => body.seen_card_ids)).toEqual([[1, 3, 2, 40], [1, 3, 2, 40]]);
  });

  it("sends nothing about the Daily for someone who never finished one", async () => {
    await openShowdown();
    await click("showdown-start-link");
    expect(sent[0]).not.toHaveProperty("seen_card_ids");
  });
});
