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

import ChanceGame from "@/app/guess/ChanceGame";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import { GAME_STICKY_CTA_CLASS } from "@/app/guess/stickyCta";
import { emptyEntry } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { RODEO_BANK } from "@/lib/guess/rodeoBank";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeInventedPack(): GamePack {
  return {
    ...GUESS_PACK,
    id: "2024-01-15",
    code: "c311",
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `fictional-311-${idx + 1}`,
      prompt: `Invented question ${idx + 1}?`,
      short: `Invented ${idx + 1}`,
      context: `Invented context note ${idx + 1} right under the statement.`,
    })),
  };
}

function mockJsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
}

async function flushUi(rounds = 4): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
}

describe("Call 311 — context under open question across Daily, Rodeo, Showdown", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  const origFetch = global.fetch;
  const origScrollTo = window.scrollTo;

  beforeEach(() => {
    window.scrollTo = jest.fn();
    localStorage.clear();
    sessionStorage.clear();
    saveBetCheckAnswer("no");
    global.fetch = jest.fn(async () => mockJsonResponse(200, { ok: true })) as unknown as typeof fetch;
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
    global.fetch = origFetch;
    window.scrollTo = origScrollTo;
  });

  it("shows context directly under the statement while Daily card is open, removes collapsed summary, and keeps place on reveal", async () => {
    const pack = makeInventedPack();
    const me = emptyEntry(pack, "Maya", "here");
    saveGame({
      packId: pack.id,
      phase: "play",
      index: 0,
      turn: 0,
      here: [me],
      link: [],
    });

    await act(async () => {
      root!.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flushUi();
    const carryBtn = host.querySelector('[data-testid="carry-on"]') as HTMLButtonElement | null;
    if (carryBtn) {
      await act(async () => {
        carryBtn.click();
      });
      await flushUi();
    }

    expect(host.textContent).not.toContain("What is this about?");
    const promptEl = host.querySelector('[data-testid="prompt"]') as HTMLElement;
    const contextEls = host.querySelectorAll('[data-testid="context"]');
    expect(contextEls).toHaveLength(1);
    const contextOpen = contextEls[0] as HTMLElement;
    expect(contextOpen.textContent).toBe(pack.cards[0].context);
    expect(promptEl.compareDocumentPosition(contextOpen) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // Action button stays in sticky container above first-screen controls
    const lockSticky = host.querySelector('[data-testid="lock-button-sticky"]') as HTMLElement;
    expect(lockSticky.className).toBe(GAME_STICKY_CTA_CLASS);

    // Answer the open side card & lock in -> context stays in its exact spot under prompt with no duplicate below slots
    const optBtn = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement;
    await act(async () => {
      optBtn.click();
    });
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement;
    await act(async () => {
      lockBtn.click();
    });
    await flushUi();

    const promptReveal = host.querySelector('[data-testid="prompt"]') as HTMLElement;
    const revealContexts = host.querySelectorAll('[data-testid="context"]');
    expect(revealContexts).toHaveLength(1);
    expect(revealContexts[0].textContent).toBe(pack.cards[0].context);
    expect(promptReveal.compareDocumentPosition(revealContexts[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const slotsEl = host.querySelector('[data-testid="slots"]') as HTMLElement;
    expect(revealContexts[0].compareDocumentPosition(slotsEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps context under open statement and keeps buttons in flow under the sliders in Rodeo and Showdown (Call 317)", async () => {
    await act(async () => {
      root!.render(<RodeoPage />);
    });
    await flushUi();

    const rodeoCard = host.querySelector('[data-testid="rodeo-card"]') as HTMLElement;
    const rodeoContext = host.querySelector('[data-testid="rodeo-context"]') as HTMLElement;
    const rodeoLock = host.querySelector('[data-testid="rodeo-lock"]') as HTMLButtonElement;
    const rodeoSlider = host.querySelector('[data-testid="rodeo-slider"]') as HTMLInputElement;
    expect(rodeoCard).not.toBeNull();
    expect(rodeoContext.textContent).toBeTruthy();
    expect(RODEO_BANK.some((c) => c.sub === rodeoContext.textContent)).toBe(true);
    expect(rodeoContext.className).toContain("text-sm leading-snug text-text-secondary");
    expect(host.querySelector('[data-testid="rodeo-action-sticky"]')).toBeNull();
    expect(rodeoLock.parentElement?.className ?? "").not.toContain("sticky");
    expect(rodeoLock.className).toContain("py-2.5");
    expect(rodeoSlider.compareDocumentPosition(rodeoLock) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    await act(async () => {
      root!.render(<ShowdownPage />);
    });
    await flushUi();

    const startBtn = host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement | null;
    if (startBtn) {
      await act(async () => {
        startBtn.click();
      });
      await flushUi();
    }
    const showdownContext = host.querySelector('[data-testid="showdown-context"]') as HTMLElement;
    const showdownShow = host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement;
    expect(showdownContext).not.toBeNull();
    expect(showdownContext.textContent).toBeTruthy();
    expect(RODEO_BANK.some((c) => c.sub === showdownContext.textContent)).toBe(true);
    expect(showdownContext.className).toContain("text-sm leading-snug text-text-secondary");
    expect(host.querySelector('[data-testid="showdown-action-sticky"]')).toBeNull();
    expect(showdownShow.parentElement?.className ?? "").not.toContain("sticky");
    expect(showdownShow.className).toContain("py-2.5");
    expect(showdownContext.compareDocumentPosition(showdownShow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
