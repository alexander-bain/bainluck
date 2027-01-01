/** @jest-environment jsdom */
/**
 * #15642 Slice 2 ("Your 15 cards"):
 *  - Placed directly below "Your group" and above the get-app / return-forecast /
 *    other-ways / stats / details sections; replaces bottom `good-cards` chips.
 *  - Shows 3 rows first with "Show all 15" toggle to show all rows and "Show first 3"
 *    to collapse back.
 *  - Each row shows statement, player's guess, real world number, integer points,
 *    thumbs up/down (+ four one-tap reasons on down, shared with reveal state),
 *    and "Open market →" to `/futures/<market_id>` when a single market exists.
 *  - Counts taps with `guess_results_tap` and passes `sanitizeEvent`.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockTrackEvent = jest.fn();

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

jest.mock("next/navigation", () => ({
  useRouter: () => ({
    back: jest.fn(),
    forward: jest.fn(),
    prefetch: jest.fn(),
    push: jest.fn(),
    refresh: jest.fn(),
    replace: jest.fn(),
  }),
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: (...args: unknown[]) => mockTrackEvent(...args),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { sanitizeEvent } from "@/lib/analytics/sanitize";
import { saveCardDownReason, saveCardVote } from "@/lib/guess/api";
import { cardAnswerLabel, emptyEntry, fullGuess, resolveCardMarketId } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack, PackCard } from "@/lib/guess/types";

function flushUi(rounds = 10): Promise<void> {
  return (async () => {
    for (let i = 0; i < rounds; i += 1) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 0));
      });
    }
  })();
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

function makePackWithFollowTargets(): GamePack {
  const cards = GUESS_PACK.cards.map((c, idx) => {
    const prompt = `Made-up market ${idx + 1} settles higher than expected?`;
    const short = `Market ${idx + 1}`;
    const base = {
      ...c,
      id: `fictional-card-${idx + 1}`,
      prompt,
      short,
      context: `Sample context for market ${idx + 1}.`,
    };
    if (idx === 0) {
      return {
        ...base,
        ours: false,
        follow_targets: [{ market_id: 900101, short, topic: c.topic }],
      } as PackCard;
    }
    if (idx === 1) {
      return {
        ...base,
        ours: true,
        follow_targets: [],
      } as PackCard;
    }
    if (idx === 2) {
      return {
        ...base,
        ours: false,
        follow_targets: [{ market_id: 900103, short, topic: c.topic }],
      } as PackCard;
    }
    return {
      ...base,
      ours: idx % 2 === 0,
      follow_targets: idx % 2 === 0 ? undefined : [{ market_id: 900100 + idx + 1, short, topic: c.topic }],
    } as PackCard;
  });
  return {
    ...GUESS_PACK,
    id: "2024-01-15",
    code: "fic15",
    cards,
  };
}

describe("#15642 Slice 2 — Your 15 cards on Daily results", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let rateRequests: Array<Record<string, unknown>> = [];
  let holdRateDeferred: ((fail: boolean) => void) | null = null;
  let holdNextRate = false;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    mockTrackEvent.mockClear();
    rateRequests = [];
    holdRateDeferred = null;
    holdNextRate = false;
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    saveBetCheckAnswer("no");

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/rate") && method === "POST") {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
        rateRequests.push(body);
        if (holdNextRate) {
          holdNextRate = false;
          return await new Promise<Response>((resolve) => {
            holdRateDeferred = (fail: boolean) =>
              resolve(fail ? mockJsonResponse(500, { detail: "fail" }) : mockJsonResponse(200, { ok: true }));
          });
        }
        return mockJsonResponse(200, { ok: true });
      }
      if (url.includes("/api/guess/day/") && url.includes("/board")) {
        return mockJsonResponse(200, {
          day: "2024-01-15",
          entry_count: 1,
          players: [],
          score_curve: [],
        });
      }
      if (url.includes("/api/guess/return-forecast")) {
        return mockJsonResponse(200, { shown: true, pct: 64, basis: "Sample basis." });
      }
      return mockJsonResponse(200, { ok: true });
    }) as typeof fetch;

    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("renders directly under Your group, collapses to 3 rows, toggles all 15, and removes bottom good-cards", async () => {
    const pack = makePackWithFollowTargets();
    const me = emptyEntry(pack, "Maya", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(6);

    expect(host.querySelector('[data-testid="good-cards"]')).toBeNull();
    const panel = host.querySelector('[data-testid="your-cards-panel"]') as HTMLElement;
    expect(panel).not.toBeNull();
    expect(host.querySelector('[data-testid="your-cards-heading"]')?.textContent).toBe("Your 15 cards");

    // Placement (solo Beat 3): directly below inline public board (step-table folded inside details)
    // and above return-forecast / daily check-in / details.
    const publicBoard = host.querySelector('[data-testid="public-board"]') as HTMLElement;
    const stepTable = host.querySelector('[data-testid="step-table"]') as HTMLElement;
    const returnCard = host.querySelector(
      '[data-testid="return-forecast-card"], [data-testid="return-self-forecast"]',
    ) as HTMLElement;
    const checkIn = host.querySelector('[data-testid="daily-check-in"]') as HTMLElement;
    const details = host.querySelector('[data-testid="results-more-details"]') as HTMLElement;
    expect(publicBoard.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(panel.compareDocumentPosition(returnCard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(panel.compareDocumentPosition(checkIn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(panel.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(details.contains(stepTable)).toBe(true);

    // First 3 rows visible initially
    expect(host.querySelectorAll('[data-testid^="your-card-row-"]')).toHaveLength(3);
    const toggleBtn = host.querySelector('[data-testid="your-cards-toggle"]') as HTMLButtonElement;
    expect(toggleBtn.textContent).toBe("Show all 15");

    // Market links match follow_targets presence
    const row0 = host.querySelector('[data-testid="your-card-row-fictional-card-1"]') as HTMLElement;
    expect(row0.textContent).toContain("Made-up market 1 settles higher than expected?");
    expect(row0.textContent).toContain("You ");
    expect(row0.textContent).toContain("World ");
    expect(row0.textContent).toContain("pts");
    const link0 = host.querySelector('[data-testid="your-card-market-fictional-card-1"]') as HTMLAnchorElement;
    expect(link0.getAttribute("href")).toBe("/futures/900101");

    // Row 2 has no follow_targets -> no market link
    expect(host.querySelector('[data-testid="your-card-market-fictional-card-2"]')).toBeNull();

    // Tapping Open market tracks guess_results_tap (prevent jsdom anchor navigation warning)
    link0.addEventListener("click", (e) => e.preventDefault(), { once: true });
    await act(async () => {
      link0.click();
    });
    expect(mockTrackEvent).toHaveBeenCalledWith(
      "guess_results_tap",
      expect.objectContaining({
        guess_day: "2024-01-15",
        tap_target: "open_market",
        card_index: 0,
        market_id: 900101,
      }),
    );

    // Expanding shows all 15 rows and collapses cleanly back to 3
    await act(async () => {
      toggleBtn.click();
    });
    expect(host.querySelectorAll('[data-testid^="your-card-row-"]')).toHaveLength(15);
    expect(toggleBtn.textContent).toBe("Show first 3");

    await act(async () => {
      toggleBtn.click();
    });
    expect(host.querySelectorAll('[data-testid^="your-card-row-"]')).toHaveLength(3);
    expect(toggleBtn.textContent).toBe("Show all 15");
  });

  it("handles thumbs up, thumbs down -> 4 reasons -> Thanks, pre-existing reveal ratings, and failed follow-up", async () => {
    const pack = makePackWithFollowTargets();
    // Card 1 already rated down + reason during reveal before reaching results
    saveCardVote(pack.id, pack.cards[2].id, "card", "down");
    saveCardDownReason(pack.id, pack.cards[2].id, "too_hard");

    const me = emptyEntry(pack, "Devon", "here");
    me.guesses = pack.cards.map((c) => fullGuess(c));
    saveGame({
      packId: pack.id,
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi(6);

    // Pre-existing reveal down + reason carries straight through
    const downBtn2 = host.querySelector('[data-testid="down-card-fictional-card-3"]') as HTMLButtonElement;
    expect(downBtn2.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector('[data-testid="your-card-thanks-fictional-card-3"]')?.textContent).toBe("Thanks.");

    // Thumbs down on card 0 reveals the four one-tap reasons
    const downBtn0 = host.querySelector('[data-testid="down-card-fictional-card-1"]') as HTMLButtonElement;
    await act(async () => {
      downBtn0.click();
    });
    await flushUi();
    expect(downBtn0.getAttribute("aria-pressed")).toBe("true");
    expect(rateRequests.some((r) => r.card_id === "fictional-card-1" && r.vote === "down" && !("reason" in r))).toBe(true);

    const reasonsWrap = host.querySelector('[data-testid="your-card-reasons-fictional-card-1"]') as HTMLElement;
    expect(reasonsWrap).not.toBeNull();
    const reasonButtons = Array.from(reasonsWrap.querySelectorAll("button")).map((b) => b.textContent);
    expect(reasonButtons).toEqual([
      "Didn't know the subject",
      "Too hard to guess",
      "Confusing",
      "Not interesting",
    ]);

    // Tapping a reason while server answer is held back shows "Thanks." immediately (no late shift)
    holdNextRate = true;
    const confusingBtn = host.querySelector('[data-testid="your-card-reason-fictional-card-1-confusing"]') as HTMLButtonElement;
    await act(async () => {
      confusingBtn.click();
    });
    expect(rateRequests.some((r) => r.card_id === "fictional-card-1" && r.reason === "confusing")).toBe(true);
    expect(host.querySelector('[data-testid="your-card-reasons-fictional-card-1"]')).toBeNull();
    expect(host.querySelector('[data-testid="your-card-thanks-fictional-card-1"]')?.textContent).toBe("Thanks.");
    expect(holdRateDeferred).not.toBeNull();
    holdRateDeferred!(false);
    await flushUi();
    expect(host.querySelector('[data-testid="your-card-thanks-fictional-card-1"]')?.textContent).toBe("Thanks.");

    // Card 1 down then held + failed reason follow-up places RatingDeliveryStatus inside panel below toggle (never above rows)
    const downBtn1 = host.querySelector('[data-testid="down-card-fictional-card-2"]') as HTMLButtonElement;
    await act(async () => {
      downBtn1.click();
    });
    await flushUi();
    holdNextRate = true;
    const hardBtn = host.querySelector('[data-testid="your-card-reason-fictional-card-2-too_hard"]') as HTMLButtonElement;
    await act(async () => {
      hardBtn.click();
    });
    expect(host.querySelector('[data-testid="your-card-thanks-fictional-card-2"]')?.textContent).toBe("Thanks.");
    holdRateDeferred!(true);
    await flushUi();
    expect(downBtn1.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector('[data-testid="your-card-reasons-fictional-card-2"]')).toBeNull();
    const deliveryEl = host.querySelector('[data-testid="rating-delivery"]') as HTMLElement;
    const panelEl = host.querySelector('[data-testid="your-cards-panel"]') as HTMLElement;
    const toggleBtn = host.querySelector('[data-testid="your-cards-toggle"]') as HTMLElement;
    expect(deliveryEl).not.toBeNull();
    expect(panelEl.contains(deliveryEl)).toBe(true);
    expect(toggleBtn.compareDocumentPosition(deliveryEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("formats cardAnswerLabel and resolveCardMarketId cleanly and passes sanitizeEvent for guess_results_tap", () => {
    const side: PackCard = {
      id: "srv-81122-0",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Tech",
      emoji: "💡",
      prompt: "Sample side?",
      short: "Side",
      extras: [],
      answer: 64,
      context: "Context.",
    };
    const versus: PackCard = {
      id: "vs-1",
      kind: "versus",
      flavor: "versus",
      ours: true,
      topic: "Sports",
      emoji: "🏆",
      prompt: "Which?",
      short: "Vs",
      options: [
        { label: "Team Alpha wins", short: "Alpha", emoji: "🔵", percent: 42 },
        { label: "Team Bravo wins", short: "Bravo", emoji: "🟢", percent: 58 },
      ],
      context: "Context.",
    };
    const count: PackCard = {
      id: "cnt-1",
      kind: "count",
      flavor: "count",
      ours: false,
      topic: "Movies",
      emoji: "🎬",
      prompt: "How many?",
      short: "Cnt",
      max: 6,
      step: 5,
      noun: "films",
      answer: 3,
      context: "Context.",
    };
    const duo: PackCard = {
      id: "duo-1",
      kind: "duo",
      flavor: "duo",
      ours: true,
      topic: "Economy",
      emoji: "📈",
      prompt: "Two?",
      short: "Duo",
      parts: [
        { label: "North?", short: "North", emoji: "🟦", answer: 25 },
        { label: "South?", short: "South", emoji: "🟨", answer: 75 },
      ],
      roastFar: "Sample duo roast.",
      context: "Context.",
    };
    expect(cardAnswerLabel(side)).toBe("64%");
    expect(cardAnswerLabel(versus)).toBe("Bravo 58%");
    expect(cardAnswerLabel(count)).toBe("3 of 6");
    expect(cardAnswerLabel(duo)).toBe("25% and 75%");
    expect(resolveCardMarketId(side)).toBeNull();
    expect(resolveCardMarketId({ ...side, id: "market-81122" })).toBeNull();
    expect(resolveCardMarketId({ ...side, follow_targets: [{ market_id: 99911, short: "S", topic: "Tech" }] })).toBe(99911);
    expect(
      resolveCardMarketId({
        ...side,
        follow_targets: [
          { market_id: 99911, short: "S1", topic: "Tech" },
          { market_id: 99912, short: "S2", topic: "Tech" },
        ],
      }),
    ).toBeNull();
    expect(resolveCardMarketId(versus)).toBeNull();
    expect(
      resolveCardMarketId({
        ...versus,
        follow_targets: [
          { market_id: 70001, short: "Alpha", topic: "Sports" },
          { market_id: 70002, short: "Bravo", topic: "Sports" },
        ],
      }),
    ).toBe(70002);

    const sanitized = sanitizeEvent("guess_results_tap", {
      guess_day: "2024-01-15",
      tap_target: "open_market",
      card_index: 2,
      market_id: 99911,
      has_group: false,
      is_legacy_pack: false,
    });
    expect(sanitized).toEqual({
      name: "guess_results_tap",
      params: {
        guess_day: "2024-01-15",
        tap_target: "open_market",
        card_index: 2,
        market_id: 99911,
        has_group: false,
        is_legacy_pack: false,
      },
    });
  });
});
