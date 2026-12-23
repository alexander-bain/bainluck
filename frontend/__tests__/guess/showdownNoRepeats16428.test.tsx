/** @jest-environment jsdom */
/**
 * #16428: the server can only leave out cards a device has seen if the device
 * says which those are. One list, kept on the device, feeds a new link round,
 * a friend's entry, and a rematch from either side. No sign-in anywhere.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockDeckCards = Array.from({ length: 24 }, (_, i) => ({
  id: `srv-${i + 1}`,
  topic: "Sports",
  prompt: `Made up card ${i + 1} happens.`,
  sub: "Made up context.",
  answer: 40,
}));
jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({ ready: true, cards: mockDeckCards, readLabel: "noon", served: true }),
}));

import ShowdownPage from "@/app/guess/showdown/page";
import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";
import { loadCardsSeenHere, rememberShowdownCard, saveRodeo, SHOWDOWN_KEPT_SEEN, saveShowdownSeen } from "@/lib/guess/rodeoStorage";
import { createShowdownRematch, createShowdownRound, serverCardIds, submitShowdownEntry } from "@/lib/guess/showdownApi";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const CODE = "ab12cd34ef56";
const DEALT = Array.from({ length: 10 }, (_, i) => 101 + i);
const PUBLIC = DEALT.map((n) => ({ id: `srv-${n}`, card_id: n, prompt: `Made up link card ${n} happens.`, sub: "", topic: "Sports" }));
const TIMES = { created_at: "2024-11-15T10:00:00Z", expires_at: "2024-11-22T10:00:00Z" };
const SHARE = { round_code: CODE, share_path: `/guess/showdown/r/${CODE}`, ...TIMES };

function submitted(viewerSeat: number) {
  const seat = (n: number) => ({ seat_number: n, nickname: `P${n}`, guesses: Array(10).fill(50), submitted_at: TIMES.created_at });
  const row = (n: number) => ({ seat_number: n, nickname: `P${n}`, cards_won: 10, total_miss: 100 });
  return {
    ...SHARE,
    seat_count: 2,
    seats_remaining: 4,
    viewer_seat: viewerSeat,
    cards: PUBLIC.map((c) => ({ ...c, answer: 40 })),
    luck_guesses: Array(10).fill(90),
    seats: [seat(1), seat(2)],
    result: { rankings: [row(1), row(2)], winner_seat_numbers: [1, 2], is_tie: true, pure_luck: { total_miss: 500 } },
    rematch_round_code: null,
  };
}

let sent: Record<string, Record<string, unknown>>;
let host: HTMLDivElement;
let root: Root;
const originalFetch = global.fetch;

beforeEach(() => {
  window.localStorage.clear();
  window.scrollTo = jest.fn();
  jest.spyOn(window.history, "replaceState").mockImplementation(() => {});
  sent = {};
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const kind = url.endsWith("/rounds") ? "create" : url.endsWith("/entries") ? "entry" : url.endsWith("/rematch") ? "rematch" : "read";
    if (method === "POST") sent[kind] = JSON.parse(String(init?.body));
    const body =
      kind === "create"
        ? { ...SHARE, cards: PUBLIC }
        : kind === "entry"
          ? submitted(2)
          : kind === "rematch"
            ? { ...SHARE, round_code: "rm99xy88zw77", share_path: "/x", parent_round_code: CODE }
            : { ...SHARE, seat_count: 1, seats_remaining: 5, cards: PUBLIC, seats: [{ seat_number: 1, nickname: "P1", submitted_at: TIMES.created_at }] };
    return { ok: true, status: 200, json: async () => body } as Response;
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

async function click(testId: string) {
  await act(async () => {
    (host.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement).click();
  });
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("the numbers sent to the server", () => {
  it("are the server's own cards, in order", () => {
    expect(serverCardIds(["srv-3", "starter-nba", "srv-12", "srv-", "srv-0", "srv-1x", " srv-4", "srv-9999999999", "12"])).toEqual([3, 12]);
  });

  it("are the most recent 300", () => {
    const ids = Array.from({ length: 400 }, (_, i) => `srv-${i + 1}`);
    expect(serverCardIds(ids)).toHaveLength(300);
    expect(serverCardIds(ids)[299]).toBe(400);
  });

  it("are left out when there are none, so a new device sends what it always did", async () => {
    await createShowdownRound("key-1");
    await submitShowdownEntry(CODE, { nickname: "P", guesses: Array(10).fill(50), seatToken: "x".repeat(16) });
    await createShowdownRematch(CODE, "x".repeat(16), ["starter-nba"]);
    expect(sent.create).toEqual({ create_key: "key-1" });
    expect(sent.entry).toEqual({ nickname: "P", guesses: Array(10).fill(50), seat_token: "x".repeat(16) });
    expect(sent.rematch).toEqual({});
  });
});

describe("the list on the device", () => {
  it("moves a card shown again to the recent end", () => {
    for (const id of ["srv-1", "srv-2", "srv-1"]) rememberShowdownCard(id);
    expect(loadCardsSeenHere()).toEqual(["srv-2", "srv-1"]);
  });

  it("stays within its limit", () => {
    saveShowdownSeen(Array.from({ length: SHOWDOWN_KEPT_SEEN }, (_, i) => `srv-${i + 1}`));
    rememberShowdownCard("srv-900");
    expect(loadCardsSeenHere()).toHaveLength(SHOWDOWN_KEPT_SEEN);
    expect(loadCardsSeenHere()[0]).toBe("srv-2");
  });

  it("counts Rodeo cards too", () => {
    saveRodeo({ plays: [{ cardId: "srv-7", topic: "Sports", guess: 40, answer: 50 }], best: 1 });
    rememberShowdownCard("srv-8");
    expect(loadCardsSeenHere()).toEqual(["srv-7", "srv-8"]);
  });
});

describe("playing", () => {
  it("a new link round tells the server what this device has seen", async () => {
    saveShowdownSeen(["srv-5", "srv-6"]);
    await act(async () => root.render(<ShowdownPage />));
    await click("showdown-start-link");
    expect(sent.create.seen_card_ids).toEqual([5, 6]);
    for (let i = 0; i < 9; i += 1) await click("showdown-next-card");
    await click("showdown-submit");
    expect(sent.entry.seen_card_ids).toEqual([5, 6, ...DEALT]);
  });

  it("a friend's device remembers each card as it is shown, and sends the list with the entry and the rematch", async () => {
    saveShowdownSeen(["srv-9"]);
    await act(async () => root.render(<ShowdownLinkRound initialRoundCode={CODE} />));
    await act(async () => {
      await Promise.resolve();
    });
    // Opening the invite shows no card, so nothing is remembered yet.
    expect(loadCardsSeenHere()).toEqual(["srv-9"]);
    await click("showdown-link-start");
    expect(loadCardsSeenHere()).toEqual(["srv-9", "srv-101"]);
    await click("showdown-next-card");
    expect(loadCardsSeenHere()).toEqual(["srv-9", "srv-101", "srv-102"]);
    for (let i = 0; i < 8; i += 1) await click("showdown-next-card");
    await click("showdown-submit");
    expect(sent.entry.seen_card_ids).toEqual([9, ...DEALT]);
    await click("showdown-rematch");
    expect(sent.rematch).toEqual({ seen_card_ids: [9, ...DEALT] });
  });
});
