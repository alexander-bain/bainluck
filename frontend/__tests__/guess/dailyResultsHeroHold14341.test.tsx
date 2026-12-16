/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn(), refresh: jest.fn() }),
  usePathname: () => "/guess",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    loading: false,
    signOut: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#14341 /guess Daily result hero holds height across solo->group settlement", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2024-11-15T20:00:00Z") });
    localStorage.clear();
    window.history.replaceState({}, "", "/guess?group=SWP999");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    host.remove();
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  it("keeps results-hero-summary min-h-[176px] both before and after late group entries arrive", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2024-11-15", code: "swp1" };
    const maya = {
      ...emptyEntry(pack, "Maya", "here"),
      guesses: pack.cards.map((c) => fullGuess(c)),
      times: pack.cards.map(() => 3),
    };
    saveGame({
      packId: pack.id,
      groupCode: "SWP999",
      joinedGroups: ["SWP999"],
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [maya],
      link: [],
    });

    let resolveGroup!: (res: Response) => void;
    const groupPromise = new Promise<Response>((resolve) => {
      resolveGroup = resolve;
    });

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/groups/SWP999")) {
        return groupPromise;
      }
      if (url.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ day: "2024-11-15", total: 0, page: 1, page_size: 20, has_more: false, entries: [] }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;

    await act(async () => {
      root?.render(<ChanceGame pack={pack} isToday={true} initialGroupCode="SWP999" />);
    });
    await flushUi();

    const heroBefore = host.querySelector('[data-testid="results-hero-summary"]');
    expect(heroBefore).not.toBeNull();
    expect(heroBefore?.className).toContain("min-h-[176px]");
    expect(host.querySelector('[data-testid="results-totals-line"]')).not.toBeNull();

    // Now resolve the delayed group board with a second player so hero switches from solo to group view
    await act(async () => {
      resolveGroup({
        ok: true,
        status: 200,
        json: async () => ({
          code: "SWP999",
          day: "2024-11-15",
          entries: [
            {
              id: 501,
              nickname: "Devon",
              source: "here",
              answers: maya.guesses.map((g) => g ?? 50),
              step_times: pack.cards.map(() => 3),
            },
            {
              id: 502,
              nickname: "Maya",
              source: "here",
              answers: maya.guesses.map((g) => g ?? 50),
              step_times: pack.cards.map(() => 3),
            },
          ],
        }),
      } as Response);
    });
    await flushUi();

    const heroAfter = host.querySelector('[data-testid="results-hero-summary"]');
    expect(heroAfter).not.toBeNull();
    expect(heroAfter?.className).toContain("min-h-[176px]");
    expect(host.querySelector('[data-testid="winner"]')?.textContent).toContain("group");
  });
});
