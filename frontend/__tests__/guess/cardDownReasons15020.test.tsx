/** @jest-environment jsdom */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import CardRatingBar from "@/app/guess/CardRatingBar";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { CARD_DOWN_REASONS, loadCardDownReason, loadCardVote } from "@/lib/guess/api";
import { RODEO_TOPICS, type RodeoCard } from "@/lib/guess/rodeo";
import { pacificTodayPackId } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function servedCardsFixture(count = 20): RodeoCard[] {
  return Array.from({ length: count }, (_, i) => ({
    id: `srv-${900 + i}`,
    topic: RODEO_TOPICS[i % RODEO_TOPICS.length],
    prompt: `Harbor ferry schedule card ${i + 1}`,
    sub: "Fictional practice card for UI testing",
    answer: 25 + (i % 50),
  }));
}

describe("#15020 website thumb-down one-tap reasons", () => {
  const origFetch = globalThis.fetch;
  const origScrollTo = window.scrollTo;
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.scrollTo = jest.fn();
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    container?.remove();
    container = null;
    globalThis.fetch = origFetch;
    window.scrollTo = origScrollTo;
  });

  it("keeps the exact four reason labels and codes in one place and uses light-mode tokens only", () => {
    expect(CARD_DOWN_REASONS).toEqual([
      { code: "unknown_subject", label: "Didn't know the subject" },
      { code: "too_hard", label: "Too hard to guess" },
      { code: "confusing", label: "Confusing" },
      { code: "not_interesting", label: "Not interesting" },
    ]);

    const barSrc = fs.readFileSync(path.join(process.cwd(), "app/guess/CardRatingBar.tsx"), "utf-8");
    expect(barSrc).not.toContain("Didn't know the subject");
    expect(barSrc).not.toContain("Too hard to guess");
    expect(barSrc).not.toContain("Not interesting");
    expect(barSrc).not.toMatch(/\bdark:/);
    expect(barSrc).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });

  it("thumb down posts once without reason, shows the four >=44px chips in place, and chip tap sends follow-up reason and shows Thanks.", async () => {
    const rateBodies: Array<Record<string, unknown>> = [];
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      if (String(url).includes("/api/guess/rate")) {
        rateBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return mockJsonResponse(200, { status: "recorded" });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<CardRatingBar day="2025-11-15" cardId="harbor_c1" />);
    });
    await flushUi();

    const downBtn = container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down"]');
    expect(downBtn).not.toBeNull();

    await act(async () => {
      downBtn!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(1);
    expect(rateBodies[0]).toEqual({
      day: "2025-11-15",
      card_id: "harbor_c1",
      target: "card",
      vote: "down",
    });
    expect(rateBodies[0].reason).toBeUndefined();
    expect(loadCardVote("2025-11-15", "harbor_c1", "card")).toBe("down");

    // Thumbs are replaced in place with the four chips in exact order.
    expect(container!.querySelector('[data-testid="rate-card-up"]')).toBeNull();
    expect(container!.querySelector('[data-testid="rate-card-down"]')).toBeNull();
    const chipButtons = Array.from(
      container!.querySelectorAll<HTMLButtonElement>('[data-testid^="rate-card-down-reason-"]'),
    );
    expect(chipButtons.map((b) => b.textContent?.trim())).toEqual(
      CARD_DOWN_REASONS.map((r) => r.label),
    );
    for (const chip of chipButtons) {
      expect(chip.className).toContain("min-h-[44px]");
    }

    // Remounting before tapping a chip still keeps the down vote without double-sending.
    act(() => {
      root!.unmount();
    });
    root = createRoot(container!);
    await act(async () => {
      root!.render(<CardRatingBar day="2025-11-15" cardId="harbor_c1" />);
    });
    await flushUi();
    expect(rateBodies).toHaveLength(1);
    expect(loadCardVote("2025-11-15", "harbor_c1", "card")).toBe("down");

    const confusingChip = container!.querySelector<HTMLButtonElement>(
      '[data-testid="rate-card-down-reason-confusing"]',
    );
    expect(confusingChip).not.toBeNull();

    await act(async () => {
      confusingChip!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(2);
    expect(rateBodies[1]).toEqual({
      day: "2025-11-15",
      card_id: "harbor_c1",
      target: "card",
      vote: "down",
      reason: "confusing",
    });
    expect(loadCardDownReason("2025-11-15", "harbor_c1")).toBe("confusing");
    expect(container!.querySelector('[data-testid="card-rating-bar"]')?.textContent).toBe("Thanks.");
    expect(container!.querySelector('[data-testid^="rate-card-down-reason-"]')).toBeNull();
  });

  it("thumb up sends one request and renders no reason chips", async () => {
    const rateBodies: Array<Record<string, unknown>> = [];
    globalThis.fetch = (async (_url: string, init?: RequestInit) => {
      rateBodies.push(JSON.parse(String(init?.body ?? "{}")));
      return mockJsonResponse(200, { status: "recorded" });
    }) as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<CardRatingBar day="2025-11-15" cardId="harbor_c2" />);
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-up"]')!.click();
    });
    await flushUi();

    expect(rateBodies).toEqual([
      { day: "2025-11-15", card_id: "harbor_c2", target: "card", vote: "up" },
    ]);
    expect(container!.querySelector('[data-testid="card-down-reasons"]')).toBeNull();
  });

  it("failed follow-up leaves the down vote standing and shows nothing alarming", async () => {
    let call = 0;
    globalThis.fetch = (async () => {
      call += 1;
      if (call === 1) return mockJsonResponse(200, { status: "recorded" });
      return mockJsonResponse(500, { detail: "Server error" });
    }) as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<CardRatingBar day="2025-11-15" cardId="harbor_c3" />);
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down"]')!.click();
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down-reason-too_hard"]')!.click();
    });
    await flushUi();

    expect(loadCardVote("2025-11-15", "harbor_c3", "card")).toBe("down");
    expect(loadCardDownReason("2025-11-15", "harbor_c3")).toBeNull();
    const text = container!.textContent ?? "";
    expect(text).not.toContain("Thanks.");
    expect(text.toLowerCase()).not.toContain("error");
    expect(text.toLowerCase()).not.toContain("fail");
    expect(container!.querySelector('[role="alert"]')).toBeNull();
  });

  it("wires thumb-down reason flow on Rodeo served srv-* cards and skips starter cards", async () => {
    const rateBodies: Array<Record<string, unknown>> = [];
    const cards = servedCardsFixture(20);
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      if (String(url).includes("/api/guess/rodeo/cards")) {
        return mockJsonResponse(200, { cards, read_at: "2025-11-15T18:00:00Z" });
      }
      if (String(url).includes("/api/guess/rate")) {
        rateBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return mockJsonResponse(200, { status: "recorded" });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<RodeoPage />);
    });
    await flushUi(6);

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="card-rating-bar"]')).not.toBeNull();
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down"]')!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(1);
    expect(rateBodies[0].day).toBe(pacificTodayPackId());
    expect(String(rateBodies[0].card_id)).toMatch(/^srv-\d+$/);
    expect(rateBodies[0].reason).toBeUndefined();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down-reason-not_interesting"]')!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(2);
    expect(rateBodies[1].card_id).toBe(rateBodies[0].card_id);
    expect(rateBodies[1].vote).toBe("down");
    expect(rateBodies[1].reason).toBe("not_interesting");
    expect(container!.querySelector('[data-testid="card-rating-bar"]')?.textContent).toBe("Thanks.");

    // Unmount and render starter fallback (server error): no rating bar on non-srv-* cards.
    act(() => {
      root!.unmount();
    });
    window.localStorage.clear();
    globalThis.fetch = (async () => mockJsonResponse(503, {})) as typeof fetch;
    root = createRoot(container!);
    await act(async () => {
      root!.render(<RodeoPage />);
    });
    await flushUi(6);
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]')!.click();
    });
    await flushUi();
    expect(container!.querySelector('[data-testid="card-rating-bar"]')).toBeNull();
  });

  it("wires thumb-down reason flow on Showdown served srv-* cards and skips starter cards", async () => {
    const rateBodies: Array<Record<string, unknown>> = [];
    const cards = servedCardsFixture(20);
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
      if (String(url).includes("/api/guess/rodeo/cards")) {
        return mockJsonResponse(200, { cards, read_at: "2025-11-15T18:00:00Z" });
      }
      if (String(url).includes("/api/guess/rate")) {
        rateBodies.push(JSON.parse(String(init?.body ?? "{}")));
        return mockJsonResponse(200, { status: "recorded" });
      }
      return mockJsonResponse(404, {});
    }) as typeof fetch;

    root = createRoot(container!);
    await act(async () => {
      root!.render(<ShowdownPage />);
    });
    await flushUi(6);

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]')!.click();
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]')!.click();
    });
    await flushUi();

    expect(container!.querySelector('[data-testid="card-rating-bar"]')).not.toBeNull();
    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down"]')!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(1);
    expect(String(rateBodies[0].card_id)).toMatch(/^srv-\d+$/);
    expect(rateBodies[0].reason).toBeUndefined();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="rate-card-down-reason-unknown_subject"]')!.click();
    });
    await flushUi();

    expect(rateBodies).toHaveLength(2);
    expect(rateBodies[1].card_id).toBe(rateBodies[0].card_id);
    expect(rateBodies[1].vote).toBe("down");
    expect(rateBodies[1].reason).toBe("unknown_subject");
    expect(container!.querySelector('[data-testid="card-rating-bar"]')?.textContent).toBe("Thanks.");
  });
});
