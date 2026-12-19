/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import { findBannedCopy } from "@/lib/copyBans";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const INVENTED_DAILY: GamePack = {
  ...GUESS_PACK,
  id: "2024-11-15",
  code: "t40",
  steps: [GUESS_PACK.steps[0]],
  perRound: 1,
  cards: [
    {
      ...GUESS_PACK.cards[0],
      id: "d4-c1",
      prompt: "Do the Harbor Gulls reach the spring finals?",
      short: "Harbor Gulls finals",
    },
  ],
};

async function flushUi() {
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });
}

describe("DRAFT D4 — New cards at midnight Pacific on finished Daily", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    saveBetCheckAnswer("no");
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

  it('shows hour countdown without timezone on finished Daily results and passes copy bans', async () => {
    await act(async () => root?.render(<ChanceGame pack={INVENTED_DAILY} autoStartFromDoor />));
    await flushUi();

    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="card"] button')?.click());
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="lock-button"]')?.click());
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="next-button"]')?.click());
    await flushUi();

    const note = host.querySelector<HTMLElement>('[data-testid="daily-next-cards-note"]');
    expect(note).not.toBeNull();
    expect(note?.textContent).toMatch(/^New cards in \d+ hours?\.$/);
    expect(note?.textContent?.toLowerCase()).not.toContain("pacific");
    expect(note?.className).toContain("text-text-primary");
    expect(note?.className).not.toContain("text-text-muted");
    expect(findBannedCopy(note?.textContent ?? "")).toEqual([]);
  });
});
