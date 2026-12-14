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

import ChanceGame from "@/app/guess/ChanceGame";
import GameLoading from "@/app/guess/GameLoading";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { encodeGroup } from "@/lib/guess/link";
import { GUESS_PACK, LEGACY_PACKS_BY_CODE } from "@/lib/guess/pack";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi() {
  for (let i = 0; i < 8; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function makeScore(pack: typeof GUESS_PACK, name: string, from: "here" | "link") {
  const entry = emptyEntry(pack, name, from);
  pack.cards.forEach((card, idx) => {
    entry.guesses[idx] = fullGuess(card);
  });
  entry.times = pack.steps.map(() => 3);
  return entry;
}

describe("#14341: /guess loading and board-context slot hold still", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState(null, "", "/guess");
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
    globalThis.fetch = origFetch;
  });

  it("renders GameLoading with min-h-[85vh] so the footer stays below the viewport fold", () => {
    root = createRoot(host);
    act(() => {
      root!.render(<GameLoading />);
    });
    const el = host.firstElementChild as HTMLElement | null;
    expect(el?.className).toContain("min-h-[85vh]");
  });

  it("reserves board-context-slot (min-h-[20px]) while /api/guess/board is pending and fills it once me resolves", async () => {
    const boardResolvers: Array<() => void> = [];
    const meEntryPayload = {
      entry_id: 901,
      rank: 1,
      nickname: "Player 4821",
      points: 200,
      step_points: GUESS_PACK.steps.map(() => 50),
      step_labels: GUESS_PACK.steps.map(() => "50"),
      total_time_seconds: 12,
    };

    globalThis.fetch = jest.fn((url: string | URL | Request) => {
      const s = String(url);
      if (s.includes("/api/guess/board")) {
        return new Promise<Response>((resolve) => {
          boardResolvers.push(() =>
            resolve({
              ok: true,
              status: 200,
              json: async () => ({
                day: GUESS_PACK.id,
                edition_code: GUESS_PACK.code,
                steps: GUESS_PACK.steps.map((st) => ({ name: st.name })),
                total_count: 1,
                page: 1,
                page_size: 20,
                total_pages: 1,
                entries: [{ ...meEntryPayload, is_self: true }],
                me: meEntryPayload,
              }),
            } as unknown as Response)
          );
        });
      }
      if (s.includes("/api/guess/return-forecast-config")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ pct: 62, basis: "From returning players." }),
        } as unknown as Response);
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) } as unknown as Response);
    }) as typeof fetch;

    const me = { ...makeScore(GUESS_PACK, "You", "here"), entryId: 901 };
    saveGame({
      packId: GUESS_PACK.id,
      phase: "results",
      index: GUESS_PACK.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
      groupCode: "WALK1",
      joinedGroups: ["WALK1"],
      groupEntries: { WALK1: { entryId: 901, entryKey: "ek-901", nickname: "Player 4821" } },
      boardEntryId: 901,
      boardEntryKey: "ek-901",
      boardNickname: "Player 4821",
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame pack={GUESS_PACK} initialGroupCode="WALK1" isLegacyPack={false} isToday={true} />);
    });
    await flushUi();

    const slotWhileLoading = host.querySelector('[data-testid="board-context-slot"]') as HTMLElement | null;
    expect(slotWhileLoading).not.toBeNull();
    expect(slotWhileLoading?.className).toContain("min-h-[20px]");
    expect(host.querySelector('[data-testid="results-board-context"]')).toBeNull();
    expect(boardResolvers.length).toBeGreaterThan(0);

    while (boardResolvers.length > 0) {
      const pending = boardResolvers.splice(0, boardResolvers.length);
      await act(async () => {
        for (const r of pending) r();
      });
      await flushUi();
    }

    const slotAfter = host.querySelector('[data-testid="board-context-slot"]');
    const contextAfter = slotAfter?.querySelector('[data-testid="results-board-context"]');
    expect(contextAfter?.textContent).toBe("Your score is on today's board.");
  });

  it("keeps results-board-context for legacy-pack invite recipients while omitting empty legacy slots", async () => {
    globalThis.fetch = jest.fn(async () => ({ ok: true, status: 200, json: async () => ({}) }) as unknown as Response);

    const legacy = Object.values(LEGACY_PACKS_BY_CODE)[0];
    const me = makeScore(legacy, "Sam", "here");
    const maya = makeScore(legacy, "Maya", "link");
    window.history.replaceState(null, "", `/guess#${encodeGroup(legacy, [maya])}`);
    saveGame({
      packId: legacy.id,
      phase: "results",
      index: legacy.cards.length - 1,
      turn: 0,
      here: [me],
      link: [maya],
    });

    root = createRoot(host);
    await act(async () => {
      root!.render(<ChanceGame key="legacy-invite" pack={legacy} isLegacyPack isToday={false} />);
    });
    await flushUi();

    const carryBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryBtn) {
      await act(async () => {
        carryBtn.click();
      });
      await flushUi();
    }

    expect(host.querySelector('[data-testid="board-context-slot"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="results-board-context"]')?.textContent).toBe("See how you and Maya did.");

    window.history.replaceState(null, "", "/guess");
    saveGame({
      packId: legacy.id,
      phase: "results",
      index: legacy.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root!.render(<ChanceGame key="legacy-solo" pack={legacy} isLegacyPack isToday={false} />);
    });
    await flushUi();

    const carryBtnSolo = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryBtnSolo) {
      await act(async () => {
        carryBtnSolo.click();
      });
      await flushUi();
    }

    expect(host.querySelector('[data-testid="board-context-slot"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-board-context"]')).toBeNull();
  });
});
