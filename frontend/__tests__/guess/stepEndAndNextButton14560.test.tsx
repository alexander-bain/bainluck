/** @jest-environment jsdom */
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

jest.mock("@/lib/guess/winChance", () => ({
  winChances: (_pack: unknown, entries: unknown[]) =>
    entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
  winChanceHistory: (_pack: unknown, entries: unknown[], upTo: number) =>
    Array.from({ length: upTo + 1 }, () =>
      entries.length === 0 ? [] : entries.map(() => 1 / entries.length),
    ),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAILY_PACK: GamePack = { ...GUESS_PACK, id: "2026-12-04", code: "p145" };

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as unknown as Response;
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

function setInputValue(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

function setSliderExtreme(host: HTMLDivElement, idx: number): void {
  const sliders = host.querySelectorAll('input[type="range"]');
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  const val = idx % 2 === 0 ? "0" : "99";
  sliders.forEach((s) => {
    setter?.call(s, val);
    s.dispatchEvent(new Event("input", { bubbles: true }));
    s.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

async function answerAndLock(host: HTMLDivElement, idx: number): Promise<void> {
  const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
  if (tapZero) {
    await act(async () => {
      tapZero.click();
    });
  } else {
    await act(async () => {
      setSliderExtreme(host, idx);
    });
  }
  const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
  await act(async () => {
    lockBtn.click();
  });
}

describe("#14560 step-end clarity, overall 15 progress, and Call 124 Next card button", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const ratingCalls: { target: string; vote: string }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    ratingCalls.length = 0;
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/rate")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        ratingCalls.push({ target: String(body.target || ""), vote: String(body.vote || "") });
        return mockJsonResponse(200, { ok: true });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 0,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [],
          me: null,
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    jest.useRealTimers();
  });

  it("shows overall 15 progress, puts remaining-cards + next-step button first on step 1 & step 2 ends, and keeps Next card in view on rated reveals", async () => {
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    expect(host.textContent).toContain("15 cards in 3 steps.");

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    await act(async () => {
      setInputValue(nameInput, "Alex");
    });
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    // Easy cards (indices 0..4) -> Step 1 end screen
    for (let i = 0; i < 5; i++) {
      expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe(`${i + 1} of 15`);
      await answerAndLock(host, i);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      expect(nextBtn).not.toBeNull();
      expect(nextBtn?.textContent).toBe(i === 4 ? "See how Easy went" : "Next card");
      await act(async () => {
        nextBtn!.click();
      });
    }

    const step1 = host.querySelector('[data-testid="step-end"]') as HTMLElement | null;
    expect(step1?.getAttribute("data-step")).toBe("1");
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toContain("10 cards to go.");
    const roundBtn1 = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement;
    expect(roundBtn1.textContent).toBe("On to Medium");
    // The way on comes first. Under it is one card to dare a friend with, and nothing else to press.
    expect(Array.from(step1?.querySelectorAll("button") ?? [], (button) => button.textContent)).toEqual([
      "On to Medium",
      "Stump a friend on this one",
    ]);
    expect(host.querySelector('[data-testid="your-cards-panel"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-table"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-share"]')).toBeNull();

    await act(async () => {
      roundBtn1.click();
    });

    // Medium cards (indices 5..9) -> Step 2 end screen
    for (let i = 5; i < 10; i++) {
      expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe(`${i + 1} of 15`);
      await answerAndLock(host, i);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      expect(nextBtn).not.toBeNull();
      await act(async () => {
        nextBtn!.click();
      });
    }

    const step2 = host.querySelector('[data-testid="step-end"]') as HTMLElement | null;
    expect(step2?.getAttribute("data-step")).toBe("2");
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toContain("5 cards to go.");
    const roundBtn2 = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement;
    expect(roundBtn2.textContent).toBe("On to Hard");
    expect(step2?.querySelectorAll("button")).toHaveLength(1);
    expect(host.querySelector('[data-testid="your-cards-panel"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-table"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-share"]')).toBeNull();

    await act(async () => {
      roundBtn2.click();
    });

    // Hard card 11 (index 10): has a roast line (`data-testid="line"`).
    expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe("11 of 15");
    await answerAndLock(host, 10);
    const roastLine = host.querySelector('[data-testid="line"]') as HTMLElement | null;
    expect(roastLine).not.toBeNull();
    expect(host.textContent).toContain("How was that line?");
    expect(host.textContent).not.toContain("Tap one to go on.");

    const hardNextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
    const thumbUp = host.querySelector('[data-testid="rate-card-up"]') as HTMLButtonElement;
    const rate1 = host.querySelector('[data-testid="rate-1"]') as HTMLButtonElement;
    expect(hardNextBtn).not.toBeNull();
    expect(hardNextBtn?.textContent).toBe("Next card");
    // Call 124 Done when #7: ratings sit below Next card so button stays in view at 390pt.
    expect(Boolean(hardNextBtn!.compareDocumentPosition(thumbUp) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(hardNextBtn!.compareDocumentPosition(rate1) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);

    const card11Prompt = host.querySelector('[data-testid="prompt"]')?.textContent;
    // Call 124 Done when #8: thumb alone does not advance and does not hide Next card.
    await act(async () => {
      thumbUp.click();
    });
    expect(host.querySelector('[data-testid="reveal"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="next-button"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="rate-card-up"]')?.getAttribute("aria-pressed")).toBe("true");
    expect(host.querySelector('[data-testid="prompt"]')?.textContent).toBe(card11Prompt);

    // Clicking Next card with no face rating advances to card 12.
    await act(async () => {
      (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
    });
    expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe("12 of 15");

    // On card 12, tapping a face still submits the roast vote AND advances to card 13.
    await answerAndLock(host, 11);
    const rate3 = host.querySelector('[data-testid="rate-3"]') as HTMLButtonElement;
    await act(async () => {
      rate3.click();
    });
    expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe("13 of 15");
    expect(ratingCalls.some((c) => c.target === "roast" && c.vote === "good")).toBe(true);
  });

  it("keeps solo Jordan beat Pure Luck heading when someone on the day's board is ahead while keeping the solo Coin line (Call 297)", async () => {
    const jordan = {
      ...emptyEntry(DAILY_PACK, "Jordan", "here"),
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [jordan],
      link: [],
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/board") && method === "POST") {
        return mockJsonResponse(201, {
          entry_id: 202,
          rank: 2,
          nickname: "Jordan",
          points: 200,
          step_points: [60, 70, 70],
          step_labels: ["60", "70", "70"],
          total_time_seconds: 36,
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 101,
              rank: 1,
              nickname: "LeaderPat",
              points: 300,
              step_points: [100, 100, 100],
              step_labels: ["100", "100", "100"],
              total_time_seconds: 30,
            },
            {
              entry_id: 202,
              rank: 2,
              nickname: "Jordan",
              points: 200,
              step_points: [60, 70, 70],
              step_labels: ["60", "70", "70"],
              total_time_seconds: 36,
            },
          ],
          me: {
            entry_id: 202,
            rank: 2,
            nickname: "Jordan",
            points: 200,
            step_points: [60, 70, 70],
            step_labels: ["60", "70", "70"],
            total_time_seconds: 36,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(6);

    expect(host.querySelector('[data-testid="public-board"]')?.textContent).toContain("LeaderPat");
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("Jordan beat Pure Luck.");
    expect(host.textContent).not.toContain("🪙");
    expect(host.textContent).toMatch(/beat Pure Luck by|Pure Luck beat you|You tied Pure Luck/);
  });

  it("keeps solo Jordan beat Pure Luck heading when tied at top with another board player while keeping 1st of N place line (Call 297)", async () => {
    const jordan = {
      ...emptyEntry(DAILY_PACK, "Jordan", "here"),
      entryId: 203,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    const tiedPoints = totalPoints(DAILY_PACK, jordan);
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [jordan],
      link: [],
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/board") && method === "POST") {
        return mockJsonResponse(201, {
          entry_id: 203,
          rank: 1,
          nickname: "Jordan",
          points: tiedPoints,
          step_points: [60, 70, 70],
          step_labels: ["60", "70", "70"],
          total_time_seconds: 36,
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 2,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 101,
              rank: 1,
              nickname: "TiedSam",
              points: tiedPoints,
              step_points: [60, 70, 70],
              step_labels: ["60", "70", "70"],
              total_time_seconds: 30,
            },
            {
              entry_id: 203,
              rank: 1,
              nickname: "Jordan",
              points: tiedPoints,
              step_points: [60, 70, 70],
              step_labels: ["60", "70", "70"],
              total_time_seconds: 36,
            },
          ],
          me: {
            entry_id: 203,
            rank: 1,
            nickname: "Jordan",
            points: tiedPoints,
            step_points: [60, 70, 70],
            step_labels: ["60", "70", "70"],
            total_time_seconds: 36,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(6);

    expect(host.querySelector('[data-testid="public-board-place"]')?.textContent).toBe("You finished 1st of 2.");
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toBe("Jordan beat Pure Luck.");
    expect(host.textContent).not.toContain("🪙");
  });

  it("tags each local player Here and names each in the public board place line when several play on one phone", async () => {
    const jordan = {
      ...emptyEntry(DAILY_PACK, "Jordan", "here"),
      entryId: 201,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [10, 12, 14],
    };
    const sam = {
      ...emptyEntry(DAILY_PACK, "Sam", "here"),
      entryId: 202,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: [11, 13, 15],
    };
    saveGame({
      packId: DAILY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [jordan, sam],
      link: [],
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.includes("/api/guess/groups/")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: "grp12345",
          entries: [
            { entry_id: 201, nickname: "Jordan", answers: jordan.guesses, step_times: [10, 12, 14], points: 250, step_points: [80, 85, 85], total_time_seconds: 36 },
            { entry_id: 202, nickname: "Sam", answers: sam.guesses, step_times: [11, 13, 15], points: 210, step_points: [80, 85, 45], total_time_seconds: 39 },
          ],
        });
      }
      if (url.includes("/api/guess/board") && method === "POST") {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        const isJordan = body.nickname === "Jordan";
        return mockJsonResponse(201, {
          entry_id: isJordan ? 201 : 202,
          rank: isJordan ? 2 : 3,
          nickname: isJordan ? "Jordan" : "Sam",
          points: isJordan ? 250 : 210,
          step_points: [80, 85, isJordan ? 85 : 45],
          step_labels: ["80", "85", isJordan ? "85" : "45"],
          total_time_seconds: 36,
        });
      }
      if (url.includes("/api/guess/board")) {
        return mockJsonResponse(200, {
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          steps: DAILY_PACK.steps.map((s) => ({ name: s.name })),
          total_count: 3,
          page: 1,
          page_size: 20,
          total_pages: 1,
          entries: [
            {
              entry_id: 101,
              rank: 1,
              nickname: "Pat",
              points: 290,
              step_points: [95, 95, 100],
              step_labels: ["95", "95", "100"],
              total_time_seconds: 30,
            },
            {
              entry_id: 201,
              rank: 2,
              nickname: "Jordan",
              points: 250,
              step_points: [80, 85, 85],
              step_labels: ["80", "85", "85"],
              total_time_seconds: 36,
            },
            {
              entry_id: 202,
              rank: 3,
              nickname: "Sam",
              points: 210,
              step_points: [80, 85, 45],
              step_labels: ["80", "85", "45"],
              total_time_seconds: 39,
            },
          ],
          me: {
            entry_id: 201,
            rank: 2,
            nickname: "Jordan",
            points: 250,
            step_points: [80, 85, 85],
            step_labels: ["80", "85", "85"],
            total_time_seconds: 36,
          },
        });
      }
      return mockJsonResponse(200, {});
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(6);

    expect(host.querySelector('[data-testid="public-board-place"]')?.textContent).toBe(
      "Jordan finished 2nd, Sam finished 3rd of 3.",
    );
    const hereBadges = host.querySelectorAll('[data-testid="public-board-here-badge"]');
    expect(hereBadges.length).toBe(2);
    hereBadges.forEach((b) => expect(b.textContent).toBe("Here"));
    expect(host.querySelector('[data-testid="public-board-you-badge"]')).toBeNull();
  });
});
