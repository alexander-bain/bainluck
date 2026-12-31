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
import {
  CONSENT_BANNER_DELAY_MS,
  GUESS_FIRST_RESULT_EVENT,
  isGuessLandingPath,
  startConsentBannerScheduler,
} from "@/lib/analytics/consentBanner";
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK, LEGACY_PACKS_BY_CODE } from "@/lib/guess/pack";
import { loadGame, loadLastPlayerName, saveBetCheckAnswer, saveGame, saveLastPlayerName } from "@/lib/guess/storage";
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

describe("Decision 613: A — Start without name, deferred consent banner, saved name, Share above surveys", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const boardPosts: { url: string; body: Record<string, unknown> }[] = [];

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-04T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    boardPosts.length = 0;
    window.history.replaceState({}, "", "/guess");
    window.scrollTo = jest.fn();
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: jest.fn(async () => {}) },
    });
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method || "GET").toUpperCase();
      const patchMatch = /\/api\/guess\/groups\/([^/?#]+)\/entries\/(\d+)$/.exec(url);
      if (method === "PATCH" && patchMatch) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        boardPosts.push({ url, body });
        return mockJsonResponse(200, {
          ok: true,
          entry_id: Number(patchMatch[2]),
          entry_key: "test-entry-key-0001",
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          group_code: decodeURIComponent(patchMatch[1]),
          entries: [
            {
              entry_id: Number(patchMatch[2]),
              nickname: String(body.nickname || "Sam"),
              answers: DAILY_PACK.cards.map((c) => fullGuess(c)),
              step_times: [3, 3, 3],
              points: totalPoints(DAILY_PACK, {
                ...emptyEntry(DAILY_PACK, "Sam", "here"),
                guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
              }),
              step_points: [60, 80, 100],
              total_time_seconds: 9,
            },
          ],
        });
      }
      if (method === "POST" && url.includes("/api/guess/")) {
        const body = init?.body ? JSON.parse(String(init.body)) : {};
        boardPosts.push({ url, body });
        return mockJsonResponse(201, {
          ok: true,
          id: 101,
          entry_id: 101,
          entry_key: "test-entry-key-0001",
          day: DAILY_PACK.id,
          edition_code: DAILY_PACK.code,
          entries: [
            {
              entry_id: 101,
              nickname: String(body.nickname || "Sam"),
              answers: body.answers || [],
              step_times: body.step_times || [],
              points: totalPoints(DAILY_PACK, {
                ...emptyEntry(DAILY_PACK, String(body.nickname || "Sam"), "here"),
                guesses: body.answers || [],
              }),
              step_points: [60, 80, 100],
              total_time_seconds: 9,
            },
          ],
        });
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
      return mockJsonResponse(200, { entries: [] });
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

  it("enables Start with no name as You and holds consent banner until Card 1 result", async () => {
    expect(isGuessLandingPath("/guess")).toBe(true);
    expect(isGuessLandingPath("/guess/")).toBe(true);
    expect(isGuessLandingPath("/discover")).toBe(false);

    let bannerVisible = false;
    const stopBanner = startConsentBannerScheduler({
      getConsent: () => null,
      subscribe: () => () => {},
      setVisible: (v) => {
        bannerVisible = v;
      },
      deferUntilEngaged: isGuessLandingPath("/guess"),
      subscribeEngagement: (onEngage) => {
        const handler = () => {
          window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
          onEngage();
        };
        window.addEventListener(GUESS_FIRST_RESULT_EVENT, handler);
        return () => window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
      },
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    expect(startBtn.disabled).toBe(false);

    // Even past CONSENT_BANNER_DELAY_MS on the Start screen, banner stays hidden.
    await act(async () => {
      jest.advanceTimersByTime(CONSENT_BANNER_DELAY_MS + 1000);
    });
    expect(bannerVisible).toBe(false);

    await act(async () => {
      startBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="lock-button"]')).not.toBeNull();
    expect(loadLastPlayerName()).toBe("");
    const saved = loadGame(DAILY_PACK);
    expect(saved?.here.map((p) => p.name)).toEqual(["You"]);

    // Still hidden while choosing card 1.
    expect(bannerVisible).toBe(false);

    // Lock in card 1 -> reaches "reveal" (first result), releasing the banner.
    const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement;
    await act(async () => {
      tapZero.click();
    });
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
    await act(async () => {
      lockBtn.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="reveal"]')).not.toBeNull();
    await act(async () => {
      jest.advanceTimersByTime(CONSENT_BANNER_DELAY_MS + 50);
    });
    expect(bannerVisible).toBe(true);
    stopBanner();
  });

  it("pre-fills returning browser's last name on mount", async () => {
    saveLastPlayerName("Alex");
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    expect(nameInput.value).toBe("Alex");
  });

  // Rewritten from 613: A's deferred-join rule to Call 184 / #15024: unnamed solo finishers
  // now join the board immediately as "Player NNNN" and can rename under the board via PATCH.
  it("Call 184 / #15024 (replacing 613: A deferral): auto-joins unnamed You as Player NNNN, places Share above surveys, and renames via PATCH", async () => {
    const base = emptyEntry(DAILY_PACK, "You", "here");
    const finished = {
      ...base,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: DAILY_PACK.steps.map(() => 3),
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [finished],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(6);
    // Auto-carry-on happens for saved finished daily game — check results screen directly or click carry-on if shown.
    const carryBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryBtn) {
      await act(async () => {
        carryBtn.click();
      });
      await flushUi(6);
    }

    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    // Auto-joins board immediately as "Player NNNN".
    const initialPosts = boardPosts.filter((p) => p.url.includes("/groups/"));
    expect(initialPosts).toHaveLength(1);
    const autoNick = String(initialPosts[0].body.nickname ?? "");
    expect(autoNick).toMatch(/^Player \d{4}$/);

    // Winner leads in "You" voice, Decision 633 challenge card sits before StepTable / unnamed-board-rename / PublicBoard / surveys.
    const winnerEl = host.querySelector('[data-testid="winner"]') as HTMLElement;
    const shareEl = host.querySelector('[data-testid="share"]') as HTMLElement;
    const detailsEl = host.querySelector('[data-testid="results-more-details"]') as HTMLElement;
    const stepTableEl = host.querySelector('[data-testid="step-table"]') as HTMLElement;
    const unnamedRenameEl = host.querySelector('[data-testid="unnamed-board-rename"]') as HTMLElement;
    const publicBoardEl = host.querySelector('[data-testid="public-board"]') as HTMLElement;
    const funVoteEl = host.querySelector('[data-testid="fun-vote"]') as HTMLElement;
    const checkInEl = host.querySelector('[data-testid="daily-check-in"]') as HTMLElement;
    expect(winnerEl.textContent ?? "").toBe("You beat Pure Luck.");
    expect(winnerEl.textContent ?? "").not.toContain("You wins");
    expect(shareEl.textContent).toContain("Send 1 card");
    expect(shareEl.textContent).toContain("Challenge on all 15");
    expect(unnamedRenameEl.textContent).toContain(`You are on this group's board as ${autoNick}`);
    expect(unnamedRenameEl.textContent).toContain("Your name and score show on today's board. Up to 12 characters.");
    expect(unnamedRenameEl.textContent).not.toContain("assigns a separate name");
    expect(Boolean(winnerEl.compareDocumentPosition(shareEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(shareEl.compareDocumentPosition(publicBoardEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(publicBoardEl.compareDocumentPosition(unnamedRenameEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(unnamedRenameEl.compareDocumentPosition(checkInEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(Boolean(checkInEl.compareDocumentPosition(detailsEl) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
    expect(detailsEl.contains(stepTableEl)).toBe(true);
    expect(detailsEl.contains(funVoteEl)).toBe(true);

    // Switch to all-15 challenge mode to inspect the full group share link.
    await act(async () => {
      (host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement).click();
    });
    expect(shareEl.textContent).toMatch(/Which friend could beat \d+\? 🤔/);
    expect(shareEl.textContent).not.toContain("You set the bar. Send it.");
    expect(shareEl.textContent).not.toContain("Send it on.");

    // Call 136 copy & banned-word cleanup.
    expect(shareEl.textContent).toContain("against this group board");
    expect(host.textContent).toContain("Where you did best");
    expect(host.textContent).not.toContain("Where you did best.");
    expect(host.textContent).not.toContain("Where you were sharpest");

    // Share link already carries group, day, n=Player NNNN (never "You"), and Copy works.
    const shareTextarea = host.querySelector('[data-testid="share-panel-text"]') as HTMLTextAreaElement;
    expect(shareTextarea.value).toMatch(/\/guess\b/);
    expect(shareTextarea.value).not.toContain("#g=");
    expect(shareTextarea.value).toContain(`n=${encodeURIComponent(autoNick).replace(/%20/g, "+")}`);
    const copyBtn = host.querySelector('[data-testid="share-panel-copy"]') as HTMLButtonElement;
    await act(async () => {
      copyBtn.click();
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(shareTextarea.value);

    // Enter a nickname in unnamed-board-rename under the board and Save -> remembers name, PATCHes board, updates link.
    const boardInput = host.querySelector('[data-testid="board-name-input"]') as HTMLInputElement;
    const boardSaveBtn = host.querySelector('[data-testid="board-save-button"]') as HTMLButtonElement;
    expect(boardSaveBtn.disabled).toBe(true);

    await act(async () => {
      setInputValue(boardInput, "Sam");
    });
    expect(boardSaveBtn.disabled).toBe(false);
    await act(async () => {
      boardSaveBtn.click();
    });
    await flushUi(6);

    expect(loadLastPlayerName()).toBe("Sam");
    expect(boardPosts.some((p) => p.url.includes("/entries/101") && p.body.nickname === "Sam")).toBe(true);
    expect(host.querySelector('[data-testid="unnamed-board-rename"]')).toBeNull();
    expect(shareEl.textContent).toContain("against this group board");
    const savedShareValue = (host.querySelector('[data-testid="share-panel-text"]') as HTMLTextAreaElement).value;
    const savedUrlMatch = savedShareValue.match(/https?:\/\/\S+/);
    expect(savedUrlMatch).not.toBeNull();
    const savedSentUrl = new URL(savedUrlMatch![0]);
    expect(savedSentUrl.searchParams.get("group")).toBeTruthy();
    expect(savedSentUrl.searchParams.get("day")).toBe(DAILY_PACK.id);
    expect(savedSentUrl.searchParams.get("n")).toBe("Sam");
    expect(savedSentUrl.searchParams.get("s")).toBe(String(totalPoints(DAILY_PACK, finished)));
  });

  // Rewritten from 613: A to Call 184 / #15024: an unnamed finisher's share link carries
  // group, day, s, and n=Player NNNN (never "You") so a second browser never sees "You" as sender.
  it("Call 184 / #15024 (replacing 613: A deferral): unnamed finisher link uses Player NNNN as sender and never prints You as sender", async () => {
    const base = emptyEntry(DAILY_PACK, "You", "here");
    const finished = {
      ...base,
      guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
      times: DAILY_PACK.steps.map(() => 3),
    };
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [finished],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi(6);

    await act(async () => {
      (host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null)?.click();
    });
    const shareValue = (host.querySelector('[data-testid="share-panel-text"]') as HTMLTextAreaElement).value;
    const urlMatch = shareValue.match(/https?:\/\/\S+/);
    expect(urlMatch).not.toBeNull();
    const sentUrl = new URL(urlMatch![0]);
    expect(sentUrl.pathname).toBe("/guess");
    expect(sentUrl.searchParams.get("n")).toMatch(/^Player \d{4}$/);
    expect(sentUrl.searchParams.get("s")).toBe(String(totalPoints(DAILY_PACK, finished)));
    expect(sentUrl.searchParams.get("group")).toBeTruthy();
    expect(sentUrl.searchParams.get("day")).toBe(DAILY_PACK.id);
    expect(sentUrl.searchParams.get("utm_source")).toBe("share");
    expect(sentUrl.searchParams.get("utm_medium")).toBe("web");
    expect(sentUrl.searchParams.get("utm_campaign")).toBe("game");
    expect(sentUrl.searchParams.get("content_type")).toBe("game");
    expect(sentUrl.searchParams.get("item_id")).toBe("2026-12-04");
    expect(sentUrl.hash).toBe("");

    // Open that exact sent URL in a second browser (fresh storage + fresh root).
    await act(async () => {
      root?.unmount();
    });
    localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState({}, "", `${sentUrl.pathname}${sentUrl.search}${sentUrl.hash}`);
    root = createRoot(host);

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} initialGroupCode={sentUrl.searchParams.get("group")} />);
    });
    await flushUi(6);

    // Start screen: no earlier sender named "You".
    expect(host.querySelector('[data-testid="earlier-players"]')).toBeNull();
    expect(host.textContent).not.toContain("You has already played");

    // Second player plays as Pat through all cards -> never sees "You" as a sender on cards or standings.
    const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
    await act(async () => {
      setInputValue(nameInput, "Pat");
    });
    const addBtn = host.querySelector('[data-testid="add-player"]') as HTMLButtonElement | null;
    if (addBtn) {
      await act(async () => {
        addBtn.click();
      });
    }
    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushUi();

    for (let i = 0; i < DAILY_PACK.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
      await act(async () => {
        lockBtn.click();
      });
      await flushUi();

      const revealEl = host.querySelector('[data-testid="reveal"]') as HTMLElement;
      expect(revealEl).not.toBeNull();
      const revealWithoutPlayerVerdict = (revealEl.textContent ?? "").replace(/\bYou got it\.?/g, "");
      expect(revealWithoutPlayerVerdict).not.toMatch(/\bYou\b/);

      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flushUi();
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        await act(async () => {
          roundBtn.click();
        });
        await flushUi();
      }
    }

    const resultsEl = host.querySelector('[data-testid="results"]') as HTMLElement;
    expect(resultsEl).not.toBeNull();
    expect(host.querySelector('[data-testid="winner"]')?.textContent).not.toMatch(/\bYou\b/);
    const standingsText = host.querySelector('[data-testid="public-board"]')?.textContent ?? "";
    expect(standingsText).not.toMatch(/\bYou\b/);
  });

  it("shows 'Your game is waiting on this phone.' instead of 'A game for You' for an unnamed saved game", async () => {
    const base = emptyEntry(DAILY_PACK, "You", "here");
    saveGame({
      packId: DAILY_PACK.id,
      phase: "play",
      index: 1,
      turn: 0,
      here: [
        {
          ...base,
          guesses: [fullGuess(DAILY_PACK.cards[0]), ...Array(DAILY_PACK.cards.length - 1).fill(null)],
        },
      ],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    const savedBanner = host.querySelector('[data-testid="saved-game"]') as HTMLElement;
    expect(savedBanner).not.toBeNull();
    expect(savedBanner.textContent).toContain("Your game is waiting on this phone.");
    expect(savedBanner.textContent).not.toContain("A game for You");
  });

  it("releases analytics consent banner on mount when landing on /guess with a finished game already saved", async () => {
    let bannerVisible = false;
    const stopBanner = startConsentBannerScheduler({
      getConsent: () => null,
      subscribe: () => () => {},
      setVisible: (v) => {
        bannerVisible = v;
      },
      deferUntilEngaged: isGuessLandingPath("/guess"),
      subscribeEngagement: (onEngage) => {
        const handler = () => {
          window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
          onEngage();
        };
        window.addEventListener(GUESS_FIRST_RESULT_EVENT, handler);
        return () => window.removeEventListener(GUESS_FIRST_RESULT_EVENT, handler);
      },
    });

    const base = emptyEntry(DAILY_PACK, "You", "here");
    saveGame({
      packId: DAILY_PACK.id,
      phase: "results",
      index: DAILY_PACK.cards.length - 1,
      turn: 0,
      here: [
        {
          ...base,
          guesses: DAILY_PACK.cards.map((c) => fullGuess(c)),
          times: DAILY_PACK.steps.map(() => 3),
        },
      ],
      link: [],
    });

    expect(bannerVisible).toBe(false);
    await act(async () => {
      root?.render(<ChanceGame pack={DAILY_PACK} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="results"]')).not.toBeNull();
    expect(bannerVisible).toBe(true);
    stopBanner();
  });

  it("Decision 639: A — puts n and s before #g= on finished named legacy share links", async () => {
    const legacy = Object.values(LEGACY_PACKS_BY_CODE)[0];
    const base = emptyEntry(legacy, "Sam", "here");
    const finished = {
      ...base,
      guesses: legacy.cards.map((c) => fullGuess(c)),
      times: legacy.steps.map(() => 3),
    };
    const expectedScore = totalPoints(legacy, finished);
    saveGame({
      packId: legacy.id,
      phase: "results",
      index: legacy.cards.length - 1,
      turn: 0,
      here: [finished],
      link: [],
    });

    await act(async () => {
      root?.render(<ChanceGame pack={legacy} isLegacyPack />);
    });
    await flushUi();

    const carryBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryBtn) {
      await act(async () => {
        carryBtn.click();
      });
      await flushUi();
    }

    await act(async () => {
      (host.querySelector('[data-testid="share-mode-all15"]') as HTMLButtonElement | null)?.click();
    });
    const shareValue = (host.querySelector('[data-testid="share-panel-text"]') as HTMLTextAreaElement).value;
    const urlMatch = shareValue.match(/https?:\/\/\S+/);
    expect(urlMatch).not.toBeNull();
    const sentUrl = new URL(urlMatch![0]);
    expect(sentUrl.pathname).toBe("/guess");
    expect(sentUrl.searchParams.get("n")).toBe("Sam");
    expect(sentUrl.searchParams.get("s")).toBe(String(expectedScore));
    expect(sentUrl.hash).toMatch(/^#g=/);
  });
});
