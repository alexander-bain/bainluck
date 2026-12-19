/** @jest-environment jsdom */
import { TextDecoder, TextEncoder } from "node:util";
import React, { act } from "react";
import { createRoot, hydrateRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { FIRST_SCREEN_STICKY_CTA_CLASS } from "@/app/guess/FirstScreenHero";
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { LATEST_PACK } from "@/lib/guess/packs";
import { clearGame, hasAnsweredBetCheck, loadGame, saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi() {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function setDesktopMatchMedia(matches: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: (query: string) => ({
      matches: query === "(min-width: 1024px)" ? matches : false,
      media: query,
      onchange: null,
      addListener: jest.fn(),
      removeListener: jest.fn(),
      addEventListener: jest.fn(),
      removeEventListener: jest.fn(),
      dispatchEvent: jest.fn(),
    }),
  });
}

describe("#15153 saved-game Carry on pinned above fold", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    setDesktopMatchMedia(false);
    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(() => {
    if (root) {
      act(() => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("resumes the latest same-tab answer when a durable write fails", async () => {
    const entry = emptyEntry(LATEST_PACK, "You", "here");
    const first = { packId: LATEST_PACK.id, phase: "play" as const, index: 0, turn: 0, here: [entry], link: [] };
    expect(saveGame(first)).toBe(true);
    const setItem = Storage.prototype.setItem;
    const quota = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (this === window.localStorage) throw new DOMException("Quota exceeded", "QuotaExceededError");
      setItem.call(this, key, value);
    });
    try {
      entry.guesses[0] = fullGuess(LATEST_PACK.cards[0]);
      saveGame({ ...first, phase: "reveal" });
      expect(loadGame(LATEST_PACK)?.here[0].guesses[0]).toBe(entry.guesses[0]);
      expect(loadGame(LATEST_PACK)?.phase).toBe("reveal");
      clearGame(LATEST_PACK.id);
      expect(loadGame(LATEST_PACK)).toBeNull();
    } finally {
      quota.mockRestore();
      window.sessionStorage.clear();
    }
  });

  it("returns true from saveGame when the durable write succeeds even if the secondary marker write throws", () => {
    const entry = emptyEntry(LATEST_PACK, "You", "here");
    const finished = { packId: LATEST_PACK.id, phase: "results" as const, index: 14, turn: 0, here: [entry], link: [] };
    const setItem = Storage.prototype.setItem;
    const markerQuota = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
      if (this === window.localStorage && key === "bainluck_guess_finished_any_v1") {
        throw new DOMException("Quota exceeded", "QuotaExceededError");
      }
      setItem.call(this, key, value);
    });
    try {
      expect(saveGame(finished)).toBe(true);
      expect(loadGame(LATEST_PACK)?.phase).toBe("results");
    } finally {
      markerQuota.mockRestore();
    }
  });

  it("pins Carry on with waiting sentence in FIRST_SCREEN_STICKY_CTA_CLASS, keeps Start over lower, and resumes at card 3 on tap", async () => {
    const entry = emptyEntry(LATEST_PACK, "You", "here");
    entry.guesses[0] = fullGuess(LATEST_PACK.cards[0]);
    entry.guesses[1] = fullGuess(LATEST_PACK.cards[1]);
    const savedScore = totalPoints(LATEST_PACK, entry);

    saveGame({
      packId: LATEST_PACK.id,
      phase: "play",
      index: 2,
      turn: 0,
      here: [entry],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} />);
    });

    // Already on the very first paint before async effects settle, Carry on is rendered cleanly.
    const stickyWrap = host.querySelector('[data-testid="carry-on-sticky"]');
    const notice = host.querySelector('[data-testid="saved-game-notice"]');
    const carryOnBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    const startOverPanel = host.querySelector('[data-testid="start-over-panel"]');
    const startOverBtn = host.querySelector('[data-testid="start-over"]') as HTMLButtonElement | null;

    expect(stickyWrap?.className).toBe(FIRST_SCREEN_STICKY_CTA_CLASS);
    expect(notice?.textContent).toBe("Your game is waiting on this phone.");
    expect(carryOnBtn?.textContent).toBe("Carry on");
    expect(stickyWrap?.contains(carryOnBtn!)).toBe(true);
    expect(stickyWrap?.contains(startOverBtn!)).toBe(false);
    expect(startOverPanel?.contains(startOverBtn!)).toBe(true);
    expect(
      Boolean(stickyWrap!.compareDocumentPosition(startOverPanel!) & Node.DOCUMENT_POSITION_FOLLOWING),
    ).toBe(true);
    expect(host.querySelector('[data-testid="start-button-sticky"]')).toBeNull();

    await flushUi();
    // Tapping Carry on resumes at card 3 with the saved score and never re-asks the bet check
    await act(async () => {
      carryOnBtn!.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="card-progress"]')?.textContent ?? host.textContent).toContain(
      "3 of 15",
    );
    expect(host.querySelector('[data-testid="board"]')?.textContent).toContain(`You${savedScore}`);
    expect(host.querySelector('[data-testid="bet-check-ask"]')).toBeNull();
    expect(hasAnsweredBetCheck()).toBe(false);
  });

  it("says 'in this browser' on desktop for waiting copy, and leaves the fresh start screen unchanged", async () => {
    setDesktopMatchMedia(true);
    const entry = emptyEntry(LATEST_PACK, "You", "here");
    entry.guesses[0] = fullGuess(LATEST_PACK.cards[0]);
    saveGame({
      packId: LATEST_PACK.id,
      phase: "play",
      index: 1,
      turn: 0,
      here: [entry],
      link: [],
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="saved-game-notice"]')?.textContent).toBe(
      "Your game is waiting in this browser.",
    );
    expect(host.textContent).not.toMatch(/this phone/i);

    // No saved game leaves fresh first screen unchanged (start-button-sticky present, no carry-on-sticky)
    window.localStorage.clear();
    await act(async () => {
      root!.render(<ChanceGame key="fresh" pack={LATEST_PACK} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="carry-on-sticky"]')).toBeNull();
    expect(host.querySelector('[data-testid="start-button-sticky"]')).not.toBeNull();
  });

  it("hydrates SSR html into a saved-game returning view before paint with zero recoverable hydration errors", async () => {
    Object.assign(globalThis, { TextEncoder, TextDecoder });
    const { renderToString } = await import("react-dom/server");
    window.localStorage.clear();
    const ssrHtml = renderToString(
      <ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} />,
    );
    expect(ssrHtml).toContain('data-testid="start-button-sticky"');

    const entry = emptyEntry(LATEST_PACK, "You", "here");
    entry.guesses[0] = fullGuess(LATEST_PACK.cards[0]);
    saveGame({
      packId: LATEST_PACK.id,
      phase: "play",
      index: 1,
      turn: 0,
      here: [entry],
      link: [],
    });

    host.innerHTML = ssrHtml;
    const recoverableErrors: unknown[] = [];
    await act(async () => {
      root = hydrateRoot(
        host,
        <ChanceGame pack={LATEST_PACK} isLegacyPack={false} isToday={true} />,
        {
          onRecoverableError: (err) => {
            recoverableErrors.push(err);
          },
        },
      );
    });
    await flushUi();

    expect(recoverableErrors).toEqual([]);
    expect(host.querySelector('[data-testid="carry-on-sticky"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="saved-game-notice"]')?.textContent).toBe(
      "Your game is waiting on this phone.",
    );
    expect(host.querySelector('[data-testid="carry-on"]')?.textContent).toBe("Carry on");
    expect(host.querySelector('[data-testid="start-button-sticky"]')).toBeNull();
  });
});
