/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type { GamePack } from "@/lib/guess/types";

const recordedSteps: string[] = [];

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
}));

jest.mock("@/lib/funnelCount", () => ({
  __esModule: true,
  recordFunnelStep: (door: string, step: string) => {
    recordedSteps.push(`${door}:${step}`);
  },
  checkAndRecordFunnelReturn: () => undefined,
  recordGuessFirstDayFact: () => false,
  flushFunnelCounts: async () => undefined,
}));

jest.mock("@/lib/firebase", () => ({
  __esModule: true,
  preloadFirebaseAuth: jest.fn().mockResolvedValue(undefined),
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: jest.fn().mockResolvedValue(null),
}));

interface MockAuthState {
  user: null | { uid: string };
  isAuthenticated: boolean;
  isLoading: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

const mockSignInGoogle = jest.fn().mockResolvedValue(undefined);
let mockAuth: MockAuthState = {
  user: null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: mockSignInGoogle,
  signInWithApple: jest.fn().mockResolvedValue(undefined),
  signOut: jest.fn().mockResolvedValue(undefined),
  getToken: jest.fn().mockResolvedValue(null),
};

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuth,
}));

import {
  enqueueFailedCardRating,
  flushPendingCardRatings,
  MAX_RATING_RETRY_ATTEMPTS,
} from "@/lib/guess/ratingRetry";
import ChanceGame from "@/app/guess/ChanceGame";
import {
  BACK_TOMORROW_CHECKLIST_COPY,
  SHOW_WEBSITE_DAILY_EMAIL_REMINDER,
  SHOW_WEBSITE_GET_APP_ROW,
} from "@/app/guess/BackTomorrowChecklist";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SAMPLE_PACK: GamePack = {
  id: "2025-11-15",
  code: "t3",
  asOf: "Afternoon edition",
  perRound: 1,
  steps: [{ name: "Warm-up", how: "Tap above or below 50%." }],
  topics: ["Tech"],
  cards: [
    {
      id: "c-15229",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Tech",
      emoji: "🤖",
      prompt: "Will Apex Robotics ship HomeBot this year?",
      short: "HomeBot ships",
      context: "Apex Robotics is racing two rivals to ship a home assistant.",
      extras: [],
      answer: 62,
    },
  ],
};

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15229 Decision 728 checklist and #15234 solo board rule", () => {
  let container: HTMLDivElement | null = null;
  let root: Root | null = null;
  const origFetch = globalThis.fetch;
  const origMatchMedia = window.matchMedia;
  const origScrollTo = window.scrollTo;
  const origClipboard = navigator.clipboard;
  const origShare = (navigator as unknown as { share?: unknown }).share;
  let mockClipboardWriteText: jest.Mock;

  beforeEach(() => {
    window.localStorage.clear();
    recordedSteps.length = 0;
    mockSignInGoogle.mockClear();
    mockClipboardWriteText = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: mockClipboardWriteText },
    });
    Object.defineProperty(navigator, "share", {
      configurable: true,
      value: undefined,
    });
    mockAuth = {
      user: null,
      isAuthenticated: false,
      isLoading: false,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: mockSignInGoogle,
      signInWithApple: jest.fn().mockResolvedValue(undefined),
      signOut: jest.fn().mockResolvedValue(undefined),
      getToken: jest.fn().mockResolvedValue(null),
    };
    window.matchMedia = (() => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
    })) as unknown as typeof window.matchMedia;
    window.scrollTo = jest.fn();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root!.unmount();
      });
    }
    container?.remove();
    container = null;
    root = null;
    globalThis.fetch = origFetch;
    window.matchMedia = origMatchMedia;
    window.scrollTo = origScrollTo;
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: origClipboard,
    });
    Object.defineProperty(navigator, "share", {
      configurable: true,
      value: origShare,
    });
  });

  function mockPublicBoard(entriesCount: number) {
    const entries = Array.from({ length: entriesCount }, (_, i) => ({
      entry_id: 100 + i,
      rank: i + 1,
      nickname: i === 0 ? "Maya" : `Player ${i + 1}`,
      points: 165 - i * 10,
      step_points: [165 - i * 10],
      step_labels: ["10/10"],
      total_time_seconds: 12 + i,
    }));
    const fetchMock = jest.fn(async (url: string) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: SAMPLE_PACK.id,
            edition_code: SAMPLE_PACK.code,
            steps: SAMPLE_PACK.steps.map((st) => ({ name: st.name })),
            page: 1,
            page_size: 20,
            total_count: entries.length,
            total_pages: 1,
            me: entries[0] ?? null,
            pure_luck: {
              nickname: "Pure Luck",
              is_pure_luck: true,
              rank: 2,
              points: 132,
              step_points: [132],
              step_labels: ["7/10"],
              total_time_seconds: 0,
            },
            entries,
          }),
        };
      }
      if (s.includes("/api/guess/me/games")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ games: [] }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          day: SAMPLE_PACK.id,
          mode: "guest",
          stage: "first_session",
          pct: null,
          basis: "",
          asks_accepted: [],
        }),
      };
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;
  }

  async function finishGameToResults() {
    saveBetCheckAnswer("no");
    const me = {
      ...emptyEntry(SAMPLE_PACK, "Maya", "here"),
      entryId: 100,
      guesses: [fullGuess(SAMPLE_PACK.cards[0])],
      times: [10],
    };
    saveGame({
      packId: SAMPLE_PACK.id,
      phase: "results",
      index: 0,
      turn: 0,
      here: [me],
      link: [],
      groupCode: null,
    });
    await act(async () => {
      root!.render(<ChanceGame pack={SAMPLE_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
  }

  it("keeps the actual link available when first-game sharing fails", async () => {
    const button = (id: string) => container!.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!;
    const share = jest
      .fn()
      .mockRejectedValueOnce(new DOMException("Cancelled", "AbortError"))
      .mockRejectedValue(new DOMException("Unavailable", "NotAllowedError"));
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    mockPublicBoard(1);
    await finishGameToResults();
    const all15Btn = container!.querySelector<HTMLButtonElement>('[data-testid="share-mode-all15"]');
    if (all15Btn) await act(async () => all15Btn.click());
    const panel = container!.querySelector('[data-testid="share-panel"]')!;
    await act(async () => button("share-panel-share").click());
    expect(panel.querySelector("input")).toBeNull();
    await act(async () => button("share-panel-share").click());
    expect(panel.querySelector<HTMLInputElement>("input")?.value).toBe(share.mock.calls[1][0].url);
    await act(async () => button("return-self-yes").click());
    await act(async () => button("checklist-btn-challenge").click());
    const row = container!.querySelector('[data-testid="checklist-row-challenge"]')!;
    expect(row.querySelector<HTMLInputElement>("input")?.value).toBe(share.mock.calls[2][0].url);
    expect(row.getAttribute("data-done")).toBe("no");
    expect(recordedSteps).not.toContain("G:invite_sent");
    Object.defineProperty(navigator, "share", { configurable: true, value: undefined });
    mockClipboardWriteText.mockRejectedValueOnce(new Error("Denied"));
    await act(async () => button("checklist-btn-challenge").click());
    expect(row.querySelector<HTMLInputElement>("input")?.value).toBe(mockClipboardWriteText.mock.calls[0][0]);
  });

  it("gives the finisher a receipt when feedback cannot be delivered", async () => {
    mockPublicBoard(1);
    const normalFetch = globalThis.fetch;
    globalThis.fetch = jest.fn(async (...args: Parameters<typeof fetch>) => {
      if (String(args[0]).includes("/api/guess/rate")) throw new Error("offline");
      return normalFetch(...args);
    });
    enqueueFailedCardRating({ day: SAMPLE_PACK.id, cardId: SAMPLE_PACK.cards[0].id, target: "card", vote: "up" });
    await finishGameToResults();
    expect(container!.querySelector('[data-testid="rating-delivery"]')?.textContent).toContain("waiting to send");
    for (let i = 0; i < MAX_RATING_RETRY_ATTEMPTS; i++) {
      await act(async () => {
        await flushPendingCardRatings(SAMPLE_PACK.id);
      });
    }
    expect(container!.querySelector('[data-testid="rating-delivery"]')?.textContent).toContain("didn’t reach us");
  });

  it("shares the solo player score from both result controls", async () => {
    const button = (id: string) => container!.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!;
    const share = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    mockPublicBoard(1);
    await finishGameToResults();
    await act(async () => button("return-self-yes").click());
    await act(async () => button("checklist-btn-challenge").click());
    const all15Btn = container!.querySelector<HTMLButtonElement>('[data-testid="share-mode-all15"]');
    if (all15Btn) await act(async () => all15Btn.click());
    await act(async () => button("share-panel-share").click());
    expect(share.mock.calls.map(([payload]) => payload.text)).toEqual([
      "I scored 10 on Oddly Fun. Can you beat me?",
      "I scored 10 on Oddly Fun. Can you beat me?",
    ]);
  });

  it("never assigns another guest’s only score to this finisher", async () => {
    const button = (id: string) => container!.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!;
    mockPublicBoard(1);
    const fetchBoard = globalThis.fetch;
    globalThis.fetch = jest.fn(async (...args: Parameters<typeof fetch>) => {
      const response = await fetchBoard(...args);
      if (!String(args[0]).includes("/api/guess/board")) return response;
      const board = await response.json();
      return {
        ...response,
        json: async () => ({
          ...board,
          me: null,
          entries: [{ ...board.entries[0], entry_id: 999, nickname: "Other" }],
        }),
      } as Response;
    });
    await finishGameToResults();
    await act(async () => button("return-self-yes").click());
    const note = container!.querySelector('[data-testid="solo-board-plain-note"]');
    expect(note?.textContent).toBe("One score on the board.");
  });

  it("shows the working share control when previewing a one-person board before finishing", async () => {
    mockPublicBoard(1);
    const me = emptyEntry(SAMPLE_PACK, "You", "here");
    saveGame({ packId: SAMPLE_PACK.id, phase: "play", index: 0, turn: 0, here: [me], link: [] });
    await act(async () => root!.render(<ChanceGame pack={SAMPLE_PACK} autoStartFromDoor />));
    await flushUi();
    expect(container!.querySelector('[data-testid="carry-on"]')).not.toBeNull();
    await act(async () => container!.querySelector<HTMLButtonElement>('[data-testid="start-board-toggle"]')!.click());
    await flushUi();
    const board = container!.querySelector('[data-testid="public-board"]')!;
    expect(board.querySelector('[data-testid="solo-board-invite-button"]')).toBeNull();
    expect(board.textContent).toContain("One score on the board.");
    const share = container!.querySelector<HTMLButtonElement>('[data-testid="home-send-game-panel-copy"]')!;
    await act(async () => share.click());
    expect(mockClipboardWriteText).toHaveBeenCalledTimes(1);
  });

  it("switches Get the app on for Apple devices while leaving non-Apple devices at 2 rows", async () => {
    expect(SHOW_WEBSITE_GET_APP_ROW).toBe(true);
    expect(SHOW_WEBSITE_DAILY_EMAIL_REMINDER).toBe(false);
    mockPublicBoard(2);
    await finishGameToResults();

    // Non-Apple device (default jsdom): stays unchanged — no standalone card, 2-row checklist on Yes.
    expect(container!.querySelector('[data-testid="results-get-app-card"]')).toBeNull();
    expect(container!.querySelector('[data-testid="back-tomorrow-checklist"]')).toBeNull();

    // No does not open the checklist.
    const noBtn = container!.querySelector<HTMLButtonElement>('[data-testid="return-self-no"]')!;
    expect(noBtn).not.toBeNull();
    await act(async () => {
      noBtn.click();
    });
    await flushUi();
    expect(container!.querySelector('[data-testid="back-tomorrow-checklist"]')).toBeNull();

    // Yes opens the 2-row checklist ("0 of 2"), no Get the app row on non-Apple devices.
    const yesBtn = container!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!;
    await act(async () => {
      yesBtn.click();
    });
    await flushUi();

    const checklist = container!.querySelector('[data-testid="back-tomorrow-checklist"]')!;
    expect(checklist).not.toBeNull();
    expect(checklist.querySelector('[data-testid="checklist-row-get-app"]')).toBeNull();
    expect(checklist.querySelector('[data-testid="checklist-row-sign-in"]')?.textContent).toContain("Keeps your scores day to day.");
    expect(checklist.querySelector('[data-testid="checklist-row-sign-in"]')?.textContent).not.toMatch(/unlocks|rodeo|showdown/i);
    expect(checklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("0 of 2");

    // Click Send (copies link when no native share sheet) -> checks off, shows "Link copied", count "1 of 2".
    const sendBtn = checklist.querySelector<HTMLButtonElement>('[data-testid="checklist-btn-challenge"]')!;
    await act(async () => {
      sendBtn.click();
    });
    await flushUi();

    expect(mockClipboardWriteText).toHaveBeenCalledTimes(1);
    expect(container!.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("1 of 2");
    const challengeRow = container!.querySelector('[data-testid="checklist-row-challenge"]')!;
    expect(challengeRow.getAttribute("data-done")).toBe("yes");
    expect(challengeRow.querySelector('[data-testid="checklist-mark-challenge"]')?.getAttribute("class") ?? "").toContain("bg-accent-brand");
    expect(challengeRow.querySelector('[data-testid="checklist-btn-challenge"]')).toBeNull();
    expect(challengeRow.querySelector('[data-testid="checklist-copied-challenge"]')?.textContent).toBe("Link copied");

    // Simulate reload while signed in -> both rows checked ("2 of 2") and zero buttons inside checklist.
    mockAuth = {
      ...mockAuth,
      user: { uid: "u-maya" },
      isAuthenticated: true,
    };
    await act(async () => {
      root!.unmount();
    });
    container!.remove();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    await act(async () => {
      root!.render(<ChanceGame pack={SAMPLE_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const reloadedChecklist = container!.querySelector('[data-testid="back-tomorrow-checklist"]')!;
    expect(reloadedChecklist).not.toBeNull();
    expect(reloadedChecklist.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("2 of 2");
    expect(reloadedChecklist.querySelectorAll('[data-testid^="checklist-btn-"]')).toHaveLength(0);
  });

  it("draws no public board table when only one player is on the board (#15234), showing row 3 invitation once", async () => {
    mockPublicBoard(1);
    await finishGameToResults();

    const boardSection = container!.querySelector('[data-testid="public-board"]')!;
    expect(boardSection).not.toBeNull();
    expect(boardSection.querySelector('[data-testid="public-board-place"]')).toBeNull();
    expect(boardSection.querySelector('[data-testid="public-board-table"]')).toBeNull();

    const soloInvite = boardSection.querySelector('[data-testid="solo-board-invite"]')!;
    expect(soloInvite).not.toBeNull();
    expect(soloInvite.textContent).toContain("Challenge a friend");
    expect(soloInvite.textContent).toContain("Same 15 cards. Bragging rights.");
    expect(soloInvite.querySelector('[data-testid="solo-board-invite-button"]')?.textContent).toBe("Send");

    // Item 2 (#15253 CHANGES): after clicking Yes, solo board replaces duplicate Challenge card with one plain line.
    const yesBtn = container!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!;
    await act(async () => {
      yesBtn.click();
    });
    await flushUi();

    expect(boardSection.querySelector('[data-testid="solo-board-invite"]')).toBeNull();
    expect(boardSection.querySelector('[data-testid="solo-board-invite-button"]')).toBeNull();
    expect(boardSection.querySelector('[data-testid="solo-board-plain-note"]')).not.toBeNull();
    const challengeMatches = (container!.textContent ?? "").match(/Challenge a friend/g) ?? [];
    expect(challengeMatches).toHaveLength(1);
  });

  it("leaves the checklist row unticked when navigator.share is cancelled or rejects", async () => {
    const mockShare = jest.fn().mockRejectedValue(new DOMException("Share canceled", "AbortError"));
    Object.defineProperty(navigator, "share", {
      configurable: true,
      value: mockShare,
    });
    mockPublicBoard(2);
    await finishGameToResults();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-btn-challenge"]')!.click();
    });
    await flushUi();

    expect(mockShare).toHaveBeenCalledTimes(1);
    expect(container!.querySelector('[data-testid="back-tomorrow-checklist-count"]')?.textContent).toBe("0 of 2");
    const challengeRow = container!.querySelector('[data-testid="checklist-row-challenge"]')!;
    expect(challengeRow.getAttribute("data-done")).toBe("no");
    expect(challengeRow.querySelector('[data-testid="checklist-btn-challenge"]')).not.toBeNull();
    expect(challengeRow.querySelector('[data-testid="checklist-copied-challenge"]')).toBeNull();
  });

  it("Call 281 guard: no /guess source string says signing in unlocks, opens, or is needed for Rodeo or Showdown", () => {
    expect(BACK_TOMORROW_CHECKLIST_COPY.signIn.line).toBe("Keeps your scores day to day.");

    const rootDir = path.resolve(__dirname, "../..");
    const sourceFiles: string[] = [];
    for (const rel of ["app/guess", "lib/guess"]) {
      const stack = [path.join(rootDir, rel)];
      while (stack.length > 0) {
        const dir = stack.pop()!;
        for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
          const full = path.join(dir, entry.name);
          if (entry.isDirectory()) stack.push(full);
          else if (/\.(ts|tsx)$/.test(entry.name)) sourceFiles.push(full);
        }
      }
    }

    const forbidden = [
      /\bunlocks?\b[^.\n"']{0,80}\b(?:rodeo|showdown)\b/i,
      /\b(?:sign\s*in|signed\s*in|signing\s*in|account)\b[^.\n"']{0,80}\b(?:unlocks?|opens?|needed(?:\s+for)?|required(?:\s+for)?)\b[^.\n"']{0,80}\b(?:rodeo|showdown)\b/i,
      /\b(?:rodeo|showdown)\b[^.\n"']{0,80}\b(?:requires?|needs?)\s+(?:an?\s+)?(?:account|sign\s*in)\b/i,
    ];

    const violations: string[] = [];
    for (const file of sourceFiles) {
      const text = fs
        .readFileSync(file, "utf8")
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/\/\/.*$/gm, "");
      for (const pattern of forbidden) {
        const match = text.match(pattern);
        if (match) {
          violations.push(`${path.relative(rootDir, file)}: ${match[0]}`);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it("#14822 finding 5: checklist Sign in opens the same Apple or Google choice as the lower Sign in button", async () => {
    mockPublicBoard(2);
    await finishGameToResults();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="return-self-yes"]')!.click();
    });
    await flushUi();

    await act(async () => {
      container!.querySelector<HTMLButtonElement>('[data-testid="checklist-btn-sign-in"]')!.click();
    });
    await flushUi();

    expect(mockSignInGoogle).not.toHaveBeenCalled();
    const choices = container!.querySelector('[data-testid="checklist-sign-in-choices"]');
    expect(choices).not.toBeNull();
    const appleBtn = choices!.querySelector<HTMLButtonElement>('[data-testid="checklist-sign-in-apple"]');
    const googleBtn = choices!.querySelector<HTMLButtonElement>('[data-testid="checklist-sign-in-google"]');
    expect(appleBtn?.textContent).toBe("Continue with Apple");
    expect(googleBtn?.textContent).toBe("Continue with Google");

    await act(async () => {
      appleBtn!.click();
    });
    await flushUi();
    expect(mockAuth.signInWithApple).toHaveBeenCalledTimes(1);

    await act(async () => {
      googleBtn!.click();
    });
    await flushUi();
    expect(mockSignInGoogle).toHaveBeenCalledTimes(1);
  });
});
