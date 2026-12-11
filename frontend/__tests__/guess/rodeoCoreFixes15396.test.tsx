/** @jest-environment jsdom */
/**
 * Guards for #15396 rows 2, 11, 21, and 29 (first web Rodeo).
 */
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
  useOptionalAuthContext: () => ({
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: false,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => null),
  }),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import { saveRodeo } from "@/lib/guess/rodeoStorage";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15396 rows 2, 11, 21, 29 — web Rodeo core fixes", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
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
    host.remove();
    globalThis.fetch = origFetch;
    jest.restoreAllMocks();
  });

  it("gives the earliest truthful insight threshold after the first card", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `fixture-${i}`,
      topic: "Sports",
      prompt: `Fixture ${i}`,
      sub: "Example",
      answer: 20,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2025-01-07T12:00:00Z" }),
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const tap = (id: string) =>
      act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!.click();
      });
    const lockSafeHighGuess = async () => {
      const slider = host.querySelector<HTMLInputElement>('[data-testid="rodeo-slider"]')!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(slider, "35");
        slider.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await tap("rodeo-lock");
    };
    await lockSafeHighGuess();
    expect(host.querySelector('[data-testid="rodeo-no-insight"]')?.textContent).toContain("3 similar cards");
    for (let i = 0; i < 2; i += 1) {
      await tap("rodeo-next");
      await lockSafeHighGuess();
    }
    expect(host.querySelector('[data-testid="rodeo-run"]')?.textContent).toBe("3");
    expect(host.querySelector('[data-testid="rodeo-insights"]')?.textContent).toMatch(/overrate unlikely/);
  });

  it("returns to the same Rodeo card, slider and verdict after the tab closes", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `fixture-${i}`,
      topic: "Sports",
      prompt: `Fixture ${i}`,
      sub: "Example",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2025-01-07T12:00:00Z" }),
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const tap = (id: string) =>
      act(async () => {
        host.querySelector<HTMLButtonElement>(`[data-testid="${id}"]`)!.click();
      });
    const prompt = () => host.querySelector('[data-testid="rodeo-card"] h2')?.textContent;
    const reopen = async () => {
      await act(async () => {
        root?.render(null);
      });
      await act(async () => {
        root?.render(<RodeoPage />);
      });
      await flushUi();
    };
    const original = prompt();
    cards.forEach((c, i) => {
      c.id = `interim-${i}`;
      c.prompt = `Interim ${i}`;
    });
    await reopen();
    expect(prompt()).toBe(original);
    await tap("rodeo-step-up");
    cards.forEach((c, i) => {
      c.id = `new-${i}`;
      c.prompt = `Replacement ${i}`;
      c.answer = 90;
    });
    await reopen();
    expect(prompt()).toBe(original);
    expect(host.querySelector('[data-testid="rodeo-guess"]')?.textContent).toBe("51%");
    await tap("rodeo-lock");
    await reopen();
    expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("Safe. Off by 1 point.");
    await tap("rodeo-next");
    expect(prompt()).toMatch(/^Replacement /);
    await tap("rodeo-lock");
    await reopen();
    expect(host.querySelector('[data-testid="rodeo-verdict"]')?.textContent).toContain("the run ends at 1");
    expect(host.querySelector('[data-testid="rodeo-next"]')?.textContent).toBe("Ride again");
    await tap("rodeo-next");
    expect(host.querySelector('[data-testid="rodeo-run"]')?.textContent).toBe("0");
  });

  it("shows both markers when the Rodeo guess exactly matches the answer", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `fixture-${i}`,
      topic: "Sports",
      prompt: `Fixture ${i}`,
      sub: "Example",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2025-01-07T12:00:00Z" }),
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    await act(async () => {
      host.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]')!.click();
    });
    const track = host.querySelector('[data-testid="rodeo-track"]')!;
    expect(track.textContent).toContain("World 50%");
    expect(track.textContent).toContain("You 50%");
    const [world, player] = Array.from(track.querySelectorAll<HTMLElement>(".w-1"));
    expect(world.style.left).toBe(player.style.left);
    expect(world.classList.contains("h-8")).toBe(true);
    expect(player.classList.contains("h-6")).toBe(true);
    expect(player.classList.contains("-top-1")).toBe(true);
  });

  it("breaks down the same twenty cards that set the handicap", async () => {
    const cards = Array.from({ length: 20 }, (_, i) => ({
      id: `fixture-${i}`,
      topic: "Sports",
      prompt: `Fixture ${i}`,
      sub: "Example",
      answer: 50,
    }));
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({ cards, read_at: "2025-01-07T12:00:00Z" }),
    } as Response)) as typeof fetch;
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    const old = Array.from({ length: 3 }, (_, i) => ({
      cardId: `old-${i}`,
      topic: "Space and tech" as const,
      answer: 10,
      guess: 29,
    }));
    const recent = Array.from({ length: 20 }, (_, i) => ({
      cardId: `recent-${i}`,
      topic: "Sports" as const,
      answer: 50,
      guess: 50,
    }));
    saveRodeo({ plays: [...old, ...recent], best: 23 });
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();
    const panel = host.querySelector('[data-testid="rodeo-scorecard"]')!;
    expect(panel.textContent).toContain("Average miss over your last 20 cards: 0.0");
    const rows = Array.from(panel.querySelectorAll("tbody tr"), (r) =>
      Array.from(r.querySelectorAll("td"), (cell) => cell.textContent),
    );
    expect(rows).toEqual([["Sports", "20", "0.0"]]);
    expect(panel.textContent).not.toContain("You overrate unlikely things");
  });
});
