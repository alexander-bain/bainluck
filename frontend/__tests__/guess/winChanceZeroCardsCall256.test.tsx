/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import StartPageClient from "@/app/guess/start/StartPageClient";
import ChanceGame from "@/app/guess/ChanceGame";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const INVENTED_PACK: GamePack = {
  ...GUESS_PACK,
  id: "2024-11-15",
  code: "t256",
  cards: GUESS_PACK.cards.map((card, i) => ({
    ...card,
    id: `c256-${i + 1}`,
    prompt: i === 0 ? "Do the Harbor Gulls reach the 2027 playoffs?" : `Invented forecast ${i + 1}?`,
    short: `Invented ${i + 1}`,
  })),
};

async function flushUi() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });
}

describe("#15273 Call 256 — hide N% to win at zero answered cards", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    globalThis.fetch = jest.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ok: true }),
    })) as unknown as typeof fetch;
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
  });

  it("can start and finish a guest game when the browser refuses access to storage", async () => {
    const descriptor = Object.getOwnPropertyDescriptor(window, "localStorage")!;
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      get() {
        throw new DOMException("Blocked by the browser", "SecurityError");
      },
    });
    try {
      await act(async () => root?.render(<StartPageClient />));
      expect(host.querySelector('[data-testid="start-today"]')?.getAttribute("href")).toBe("/guess?from=start");
      const pack = {
        ...INVENTED_PACK,
        cards: INVENTED_PACK.cards.slice(0, 1),
        steps: INVENTED_PACK.steps.slice(0, 1),
        perRound: 1,
      };
      await act(async () => root?.render(<ChanceGame pack={pack} autoStartFromDoor />));
      await flushUi();
      expect(host.querySelector('[data-testid="bet-check-gate"]')).toBeNull();
      for (const selector of [
        '[data-testid="card"] button',
        '[data-testid="lock-button"]',
        '[data-testid="next-button"]',
        '[data-testid="return-self-yes"]',
      ]) {
        const control = host.querySelector<HTMLButtonElement>(selector);
        expect(control).not.toBeNull();
        await act(async () => control!.click());
      }
      expect(host.querySelector('[data-testid="back-tomorrow-checklist"]')).not.toBeNull();
    } finally {
      Object.defineProperty(window, "localStorage", descriptor);
    }
  });

  it("exposes the first reveal points exactly once to a screen reader", async () => {
    saveBetCheckAnswer("no");
    await act(async () => root?.render(<ChanceGame pack={INVENTED_PACK} autoStartFromDoor />));
    await flushUi();
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="card"] button')!.click());
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')!.click());
    const verdict = host.querySelector('[data-testid="reveal-verdict"]')!.cloneNode(true) as HTMLElement;
    verdict.querySelectorAll('[aria-hidden="true"]').forEach((node) => node.remove());
    expect(verdict.textContent).toMatch(/^(Right|Missed), \+\d+ points$/);
  });

  it("shows no 'to win' text at 0 answered cards, then shows it after card 1 is answered", async () => {
    saveBetCheckAnswer("no");

    await act(async () => {
      root?.render(<ChanceGame pack={INVENTED_PACK} />);
    });
    await flushUi();

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    expect(startBtn).toBeTruthy();
    await act(async () => {
      startBtn?.click();
    });
    await flushUi();

    // At 0 answered cards (card 1 unsubmitted), no "to win" text appears anywhere.
    expect(host.textContent).not.toContain("to win");

    // Answer card 1 and lock in -> "to win" appears on the board chips.
    const optionBtn = host.querySelector('[data-testid="card"] button') as HTMLButtonElement | null;
    expect(optionBtn).toBeTruthy();
    await act(async () => {
      optionBtn?.click();
    });
    await flushUi();

    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
    expect(lockBtn).toBeTruthy();
    await act(async () => {
      lockBtn?.click();
    });
    await flushUi();

    const chips = Array.from(host.querySelectorAll('[data-testid="board"] li'));
    expect(chips.length).toBeGreaterThanOrEqual(2);
    expect(chips.some((chip) => /\d+% to win/.test(chip.textContent ?? ""))).toBe(true);
  });
});
