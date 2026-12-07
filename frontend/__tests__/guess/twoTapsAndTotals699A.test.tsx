/** @jest-environment jsdom */

// Ruling 699: A + Call 206 — Two taps to card 1 & totals on steps and result.
//   1. /guess/start "Play today's game" -> /guess?from=start goes straight to
//      the before-you-start question alone (no board chips, no "Up next" list,
//      no second "Oddly Fun" / "Start" / name screen).
//   2. One tap on Yes or No opens card 1 with the answer line printed above
//      card 1 until card 1 is answered (no "Start card 1" tap).
//   3. Returning states ("Your game is waiting", already played today) and a
//      friend's link (with names / group board) stay unchanged.
//   4. Funnel steps (arrived, bet_check_yes/no, first_card_answered) still fire.
//   5. Call 206: result line starts with "You <N>, Pure Luck <M>." and step
//      summaries carry "Your total <N>, Pure Luck <M>." beside the step score.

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

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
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
import GuessPageClient from "@/app/guess/GuessPageClient";
import StartPage from "@/app/guess/start/page";
import { _resetFunnelQueueForTest, flushFunnelCounts } from "@/lib/funnelCount";
import { emptyEntry, fullGuess, totalPoints, coinEntry } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_PACK: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

function setRangeValue(input: HTMLInputElement, val: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, val);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

async function answerAndAdvanceCard(host: HTMLElement): Promise<void> {
  const tap0 = host.querySelector<HTMLButtonElement>('[data-testid="tap-0"]');
  if (tap0) {
    await act(async () => {
      tap0.click();
    });
  } else {
    const slider = host.querySelector<HTMLInputElement>('input[type="range"]');
    if (slider) {
      await act(async () => {
        setRangeValue(slider, "50");
      });
    }
  }
  await flushUi(2);
  const lockBtn = host.querySelector<HTMLButtonElement>('[data-testid="lock-button"]');
  if (!lockBtn) throw new Error("Missing lock-button");
  await act(async () => {
    lockBtn.click();
  });
  await flushUi(2);
  const nextBtn = host.querySelector<HTMLButtonElement>('[data-testid="next-button"]');
  if (!nextBtn) throw new Error("Missing next-button");
  await act(async () => {
    nextBtn.click();
  });
  await flushUi(2);
}

describe("699: A (two taps to card 1) + Call 206 (totals on result and step summary)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const funnelSteps: string[] = [];

  beforeEach(() => {
    localStorage.clear();
    _resetFunnelQueueForTest();
    funnelSteps.length = 0;
    window.scrollTo = jest.fn();
    window.history.replaceState(null, "", "/guess/start");

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/funnel/count")) {
        const parsed = init?.body ? JSON.parse(String(init.body)) : {};
        const items = Array.isArray(parsed.items) ? parsed.items : parsed.step ? [parsed] : [];
        for (const item of items) {
          funnelSteps.push(String(item.step));
        }
        return { ok: true, status: 200, json: async () => ({ ok: true }) } as Response;
      }
      if (url.includes("/api/guess/today")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: DAY_PACK.id, is_today: true, pack: DAY_PACK }),
        } as Response;
      }
      if (url.includes("/api/guess/groups/")) {
        const method = (init?.method || "GET").toUpperCase();
        if (method === "POST") {
          const body = init?.body ? JSON.parse(String(init.body)) : {};
          return {
            ok: true,
            status: 201,
            json: async () => ({
              entry_id: 99,
              entry_key: "test-key",
              day: DAY_PACK.id,
              edition_code: DAY_PACK.code,
              group_code: "solo-g",
              entries: [
                {
                  entry_id: 99,
                  nickname: String(body.nickname || "Sam"),
                  answers: body.answers || [],
                  step_times: body.step_times || [5, 5, 5],
                },
              ],
            }),
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: DAY_PACK.id,
            edition_code: DAY_PACK.code,
            group_code: "testgrp1",
            entries: [
              {
                entry_id: 71,
                nickname: "Maya",
                answers: DAY_PACK.cards.map((c) => fullGuess(c)),
                step_times: [8, 9, 10],
              },
            ],
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as typeof fetch;

    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
  });

  it("two taps from /guess/start to card 1, question alone on screen, answer line leaves after card 1, funnel steps fire", async () => {
    await act(async () => {
      root?.render(<StartPage />);
    });
    await flushUi();

    // Tap 1: "Play today's game" carries /guess?from=start
    const startLink = host.querySelector<HTMLAnchorElement>('[data-testid="start-today"]');
    expect(startLink?.getAttribute("href")).toBe("/guess?from=start");

    // Simulate navigating to /guess?from=start via GuessPageClient
    window.history.replaceState(null, "", "/guess?from=start&c=friends");
    await act(async () => {
      root?.render(<GuessPageClient />);
    });
    await flushUi(6);

    // /guess own start screen never showed, and question screen has ONLY the question
    expect(host.querySelector('[data-testid="start-button"]')).toBeNull();
    expect(host.querySelector('[data-testid="bet-check-gate"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="board"]')).toBeNull();
    expect(host.querySelector('[data-testid="bet-check-steps"]')).toBeNull();
    expect(host.textContent).not.toContain("Up next");
    expect(host.textContent).not.toContain("Your name on the board");

    // Tap 2: Yes or No goes straight to card 1 (no "Start card 1" tap) with reply above card 1
    const noBtn = host.querySelector<HTMLButtonElement>('[data-testid="bet-check-no"]');
    expect(noBtn).not.toBeNull();
    await act(async () => {
      noBtn?.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="bet-check-gate"]')).toBeNull();
    expect(host.querySelector('[data-testid="bet-check-begin"]')).toBeNull();
    const card = host.querySelector('[data-testid="card"]');
    const reply = host.querySelector('[data-testid="bet-check-reply"]');
    expect(card).not.toBeNull();
    expect(reply?.textContent).toBe("Right. Nothing to bet, nothing to buy.");
    expect((reply!.compareDocumentPosition(card!) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0).toBe(true);

    // Lock in card 1 -> reply disappears, funnel steps recorded
    const tap0 = host.querySelector<HTMLButtonElement>('[data-testid="tap-0"]');
    await act(async () => {
      tap0?.click();
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')?.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="bet-check-reply"]')).toBeNull();
    expect(host.querySelector('[data-testid="reveal"]')).not.toBeNull();
    await act(async () => {
      await flushFunnelCounts();
    });
    expect(funnelSteps).toContain("arrived");
    expect(funnelSteps).toContain("bet_check_no");
    expect(funnelSteps).toContain("first_card_answered");
  });

  it("keeps friend's link landing with names and keeps returning-player states unchanged", async () => {
    // 1) Friend's link preserves start screen + names even with group link
    window.history.replaceState(null, "", "/guess?group=testgrp1&day=2025-11-15");
    await act(async () => {
      root?.render(<GuessPageClient />);
    });
    await flushUi(12);
    expect(host.querySelector('[data-testid="start-button"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="earlier-players"]')?.textContent).toContain("Maya");
    expect(host.querySelector('[data-testid="bet-check-gate"]')).toBeNull();

    // 2) Returning in-progress game shows "Carry on" / "Your game is waiting" unchanged
    const inProgress = emptyEntry(DAY_PACK, "You", "here");
    inProgress.guesses[0] = 0;
    saveGame({
      packId: DAY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      boardNickname: null,
      boardEntryId: null,
      boardEntryKey: null,
      linkSenderName: null,
      phase: "play",
      index: 1,
      turn: 0,
      here: [inProgress],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="saved-game"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="carry-on"]')).not.toBeNull();

    // 3) Returning completed game restores results unchanged (fresh mount)
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(host);
    const done = { ...inProgress, guesses: DAY_PACK.cards.map((c) => fullGuess(c)) };
    saveGame({
      packId: DAY_PACK.id,
      groupCode: null,
      joinedGroups: [],
      boardNickname: null,
      boardEntryId: null,
      boardEntryKey: null,
      linkSenderName: null,
      phase: "results",
      index: DAY_PACK.cards.length - 1,
      turn: 0,
      here: [done],
      link: [],
    });
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
  });

  it("Call 206: shows running totals beside step scores and opens the result line with both totals", async () => {
    saveBetCheckAnswer("no");
    const entry = emptyEntry(DAY_PACK, "You", "here");
    // Pre-seed cards 0..13 answered so we hit step 3 end & results cleanly
    const coin = coinEntry(DAY_PACK);
    for (let i = 0; i < 4; i += 1) {
      entry.guesses[i] = fullGuess(DAY_PACK.cards[i]);
    }
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();

    // Play cards 0..4 through Easy step summary
    for (let i = 0; i < 5; i += 1) {
      await answerAndAdvanceCard(host);
    }
    const easySummary = host.querySelector('[data-testid="step-running-totals"]');
    expect(easySummary?.textContent).toMatch(/^Easy: \d+ of 5 \(\d+ of \d+ points\)\. Your total \d+, Pure Luck \d+\.$/);

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi();

    // Medium step (cards 5..9)
    for (let i = 5; i < 10; i += 1) {
      await answerAndAdvanceCard(host);
    }
    const medSummary = host.querySelector('[data-testid="step-running-totals"]');
    expect(medSummary?.textContent).toMatch(/^Medium: \d+ of 5 \(\d+ of \d+ points\)\. Your total \d+, Pure Luck \d+\.$/);

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi();

    // Hard step (cards 10..14)
    for (let i = 10; i < 15; i += 1) {
      await answerAndAdvanceCard(host);
    }
    const hardSummary = host.querySelector('[data-testid="step-running-totals"]');
    expect(hardSummary?.textContent).toMatch(/^Hard: \d+ of 100 points\. Your total \d+, Pure Luck \d+\.$/);

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi(8);

    const coinPts = totalPoints(DAY_PACK, coin);
    const resultLine = host.querySelector('[data-testid="results-totals-line"]')?.textContent ?? "";
    if (!resultLine) {
      throw new Error(`Missing results-totals-line; html: ${host.innerHTML.slice(450, 1400)}`);
    }
    expect(resultLine).toMatch(new RegExp(`^You \\d+, Pure Luck ${coinPts}\\.`));
  });
});
