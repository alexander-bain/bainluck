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
import StartPageClient from "@/app/guess/start/StartPageClient";
import { _resetFunnelQueueForTest, flushFunnelCounts } from "@/lib/funnelCount";
import { emptyEntry, fullGuess, fullPoints, isTap, pointsFor, totalPoints, coinEntry } from "@/lib/guess/engine";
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

async function answerWithGuessAndAdvanceCard(host: HTMLElement, targetGuess: number, stopAtReveal = false): Promise<void> {
  const tapBtn = host.querySelector<HTMLButtonElement>(`[data-testid="tap-${targetGuess}"]`);
  if (tapBtn) {
    await act(async () => {
      tapBtn.click();
    });
  } else {
    const slider = host.querySelector<HTMLInputElement>('input[type="range"]');
    if (slider) {
      await act(async () => {
        setRangeValue(slider, String(targetGuess));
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
  if (stopAtReveal) return;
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
      root?.render(<StartPageClient examples={[]} />);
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
    expect(reply?.textContent).toBe("Right: nothing to bet, nothing to buy. You just guess.");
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

  it("Call 206 + 702: A: short step screens with totals & cards left, liked cards once at end, and result totals line", async () => {
    saveBetCheckAnswer("no");
    const coin = coinEntry(DAY_PACK);
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();

    // Play cards 0..4 through Easy step summary
    for (let i = 0; i < 5; i += 1) {
      await answerWithGuessAndAdvanceCard(host, isTap(DAY_PACK.cards[i]) ? 0 : 50);
    }
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toMatch(/^Easy: \d+ of 5\. 10 cards to go\.$/);
    const easySummary = host.querySelector('[data-testid="step-running-totals"]');
    expect(easySummary?.textContent).toMatch(/^(?:You lead Pure Luck, \d+ to \d+\.|Pure Luck leads you, \d+ to \d+\.|You and Pure Luck are level at \d+\.)$/);
    // The way on comes first. Under it is one card to dare a friend with, and nothing else to press.
    expect(Array.from(host.querySelector('[data-testid="step-end"]')?.querySelectorAll("button") ?? [], (button) => button.textContent)).toEqual([
      "On to Medium",
      "Stump a friend on this one",
    ]);
    expect(host.querySelector('[data-testid="your-cards-panel"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-table"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-share"]')).toBeNull();

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi();

    // Medium step (cards 5..9)
    for (let i = 5; i < 10; i += 1) {
      await answerWithGuessAndAdvanceCard(host, isTap(DAY_PACK.cards[i]) ? 0 : 50);
    }
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toMatch(/^Medium: \d+ of 5\. 5 cards to go\.$/);
    const medSummary = host.querySelector('[data-testid="step-running-totals"]');
    expect(medSummary?.textContent).toMatch(/^(?:You lead Pure Luck, \d+ to \d+\.|Pure Luck leads you, \d+ to \d+\.|You and Pure Luck are level at \d+\.)$/);
    expect(host.querySelector('[data-testid="step-end"]')?.querySelectorAll("button")).toHaveLength(1);
    expect(host.querySelector('[data-testid="your-cards-panel"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-table"]')).toBeNull();
    expect(host.querySelector('[data-testid="step-share"]')).toBeNull();

    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi();

    // Hard step (cards 10..14) — Call 257 jumps straight from card 15 reveal ("See today's result") to results.
    for (let i = 10; i < 15; i += 1) {
      await answerWithGuessAndAdvanceCard(host, isTap(DAY_PACK.cards[i]) ? 0 : 50);
    }
    expect(host.querySelector('[data-testid="step-end"]')).toBeNull();
    await flushUi(8);

    const coinPts = totalPoints(DAY_PACK, coin);
    const resultLine = host.querySelector('[data-testid="results-totals-line"]')?.textContent ?? "";
    if (!resultLine) {
      throw new Error(`Missing results-totals-line; html: ${host.innerHTML.slice(450, 1400)}`);
    }
    expect(resultLine).toMatch(new RegExp(`^You \\d+ of 225, Pure Luck ${coinPts}\\.`));

    // #15642 Slice 2: "Your 15 cards" replaces bottom good-cards chips, showing 3 initially with Show all 15
    const yourCardsSections = host.querySelectorAll('[data-testid="your-cards-panel"]');
    expect(yourCardsSections).toHaveLength(1);
    expect(host.querySelector('[data-testid="good-cards"]')).toBeNull();
    expect(host.querySelectorAll('[data-testid^="your-card-row-"]')).toHaveLength(3);
    const expandCardsBtn = host.querySelector<HTMLButtonElement>('[data-testid="your-cards-toggle"]');
    expect(expandCardsBtn?.textContent).toBe(`Show all ${DAY_PACK.cards.length}`);
    await act(async () => {
      expandCardsBtn?.click();
    });
    expect(host.querySelectorAll('[data-testid^="your-card-row-"]')).toHaveLength(DAY_PACK.cards.length);
    const firstUpBtn = host.querySelector<HTMLButtonElement>(`[data-testid="good-card-${DAY_PACK.cards[0].id}"]`);
    expect(firstUpBtn?.getAttribute("aria-pressed")).toBe("false");
    await act(async () => {
      firstUpBtn?.click();
    });
    expect(host.querySelector(`[data-testid="good-card-${DAY_PACK.cards[0].id}"]`)?.getAttribute("aria-pressed")).toBe("true");
  });

  it("Call 207: 15 marks in 3 groups of 5 reflect right/missed across Easy, Medium, and Hard (half-points threshold)", async () => {
    saveBetCheckAnswer("no");
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} autoStartFromDoor />);
    });
    await flushUi();

    // Build a deterministic mix of right & missed guesses across all 15 cards
    const rightIndexes = new Set([0, 2, 4, 5, 6, 8, 10, 11, 13]);
    const guesses: number[] = DAY_PACK.cards.map((card, i) => {
      const wantRight = rightIndexes.has(i);
      if (isTap(card)) {
        const rightGuess = fullGuess(card);
        return wantRight ? rightGuess : (rightGuess + 1) % (card.kind === "four" || card.kind === "leader" ? 4 : 2);
      }
      // Hard slider card: test boundary (>= half of fullPoints -> right; < half -> missed)
      if (wantRight && card.kind === "chance") {
        // Find an imperfect guess that still earns >= half points (if available), otherwise exact answer
        const maxPts = fullPoints(card);
        const halfMatch = Array.from({ length: 99 }, (_, idx) => idx + 1).find((v) => {
          const pts = pointsFor(card, v);
          return pts >= maxPts / 2 && pts < maxPts;
        });
        return halfMatch ?? fullGuess(card);
      }
      if (!wantRight && card.kind === "chance") {
        return card.answer >= 50 ? 1 : 99;
      }
      return wantRight ? fullGuess(card) : 1;
    });

    // Sanity check expected mark states directly from pointsFor / fullPoints
    const expectedOutcomes = DAY_PACK.cards.map((c, i) => {
      const pts = pointsFor(c, guesses[i]);
      const max = fullPoints(c);
      return (isTap(c) ? pts === max : pts >= max / 2) ? "right" : "missed";
    });
    expect(expectedOutcomes).toEqual([
      "right", "missed", "right", "missed", "right",
      "right", "right", "missed", "right", "missed",
      "right", "right", "missed", "right", "missed",
    ]);

    // Before locking card 1: 3 groups of 5, card 1 is "in play" (current), cards 2..15 are "not played yet"
    expect(host.querySelectorAll('[data-testid^="card-progress-group-"]')).toHaveLength(3);
    expect(host.querySelector('[data-testid="card-progress-group-1"]')?.querySelectorAll('[role="listitem"]')).toHaveLength(5);
    expect(host.querySelector('[data-testid="card-progress-group-2"]')?.querySelectorAll('[role="listitem"]')).toHaveLength(5);
    expect(host.querySelector('[data-testid="card-progress-group-3"]')?.querySelectorAll('[role="listitem"]')).toHaveLength(5);
    expect(host.querySelector('[data-testid="progress"]')?.textContent).toBe("1 of 15");
    expect(host.querySelector('[data-testid="card-progress-mark-1"]')?.getAttribute("data-state")).toBe("current");
    expect(host.querySelector('[data-testid="card-progress-mark-1"]')?.getAttribute("aria-label")).toBe("Card 1: in play");
    expect(host.querySelector('[data-testid="card-progress-mark-2"]')?.getAttribute("data-state")).toBe("upcoming");
    expect(host.querySelector('[data-testid="card-progress-mark-2"]')?.getAttribute("aria-label")).toBe("Card 2: not played yet");

    // Card 1 reveal: mark 1 immediately fills "right" while 2..15 remain "upcoming"
    await answerWithGuessAndAdvanceCard(host, guesses[0], true);
    const mark1Reveal = host.querySelector('[data-testid="card-progress-mark-1"]') as HTMLElement;
    expect(mark1Reveal.getAttribute("data-state")).toBe("right");
    expect(mark1Reveal.getAttribute("aria-label")).toBe("Card 1: right");
    expect(mark1Reveal.className).toContain("rounded-full");
    expect(mark1Reveal.className).toContain("bg-accent-live");
    expect(host.querySelector('[data-testid="card-progress-mark-2"]')?.getAttribute("data-state")).toBe("upcoming");
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="next-button"]')?.click();
    });
    await flushUi(2);

    // Finish Easy (cards 1..4) and check step-end marks + headline
    for (let i = 1; i < 5; i += 1) {
      await answerWithGuessAndAdvanceCard(host, guesses[i]);
    }
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toBe("Easy: 3 of 5. 10 cards to go.");
    for (let i = 0; i < 5; i += 1) {
      const m = host.querySelector(`[data-testid="card-progress-mark-${i + 1}"]`) as HTMLElement;
      expect(m.getAttribute("data-state")).toBe(expectedOutcomes[i]);
      expect(m.getAttribute("aria-label")).toBe(`Card ${i + 1}: ${expectedOutcomes[i]}`);
      if (expectedOutcomes[i] === "missed") {
        expect(m.className).toContain("rounded-sm");
        expect(m.className).toContain("bg-accent-danger");
      } else {
        expect(m.className).toContain("rounded-full");
        expect(m.className).toContain("bg-accent-live");
      }
    }
    expect(host.querySelector('[data-testid="card-progress-mark-6"]')?.getAttribute("data-state")).toBe("upcoming");

    // On to Medium -> play cards 5..9
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi(2);
    for (let i = 5; i < 10; i += 1) {
      await answerWithGuessAndAdvanceCard(host, guesses[i]);
    }
    expect(host.querySelector('[data-testid="step-headline"]')?.textContent).toBe("Medium: 3 of 5. 5 cards to go.");

    // On to Hard -> play cards 10..14
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="round-button"]')?.click();
    });
    await flushUi(2);
    for (let i = 10; i < 14; i += 1) {
      await answerWithGuessAndAdvanceCard(host, guesses[i]);
    }
    await answerWithGuessAndAdvanceCard(host, guesses[14], true);
    for (let i = 0; i < 15; i += 1) {
      const m = host.querySelector(`[data-testid="card-progress-mark-${i + 1}"]`) as HTMLElement;
      expect(m.getAttribute("data-state")).toBe(expectedOutcomes[i]);
      expect(m.getAttribute("aria-label")).toBe(`Card ${i + 1}: ${expectedOutcomes[i]}`);
    }
  });
});
