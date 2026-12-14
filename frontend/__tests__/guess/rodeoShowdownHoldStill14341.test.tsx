/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import ShowdownLinkRound from "@/app/guess/showdown/r/[roundCode]/ShowdownLinkRound";
import { SERVED_WAIT_MS } from "@/lib/guess/rodeoServed";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/guess/analytics", () => ({
  __esModule: true,
  trackGuessRodeoCardLock: jest.fn(),
  trackGuessRodeoRunEnd: jest.fn(),
  trackGuessRodeoStartOver: jest.fn(),
  trackGuessShowdownStart: jest.fn(),
  trackGuessShowdownFinish: jest.fn(),
  trackGuessSignInGateShown: jest.fn(),
  trackGuessSignInGateTap: jest.fn(),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => ({
    user: { uid: "uid-maya", displayName: "Maya" },
    isLoading: false,
    isAuthenticated: true,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: jest.fn(),
    signInWithApple: jest.fn(),
    signOut: jest.fn(),
    getToken: jest.fn(async () => "tok-maya"),
  }),
}));

describe("#14341 — Rodeo and Showdown hold their slot while opening", () => {
  const originalFetch = global.fetch;
  let host: HTMLElement;
  let root: Root;

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-13T18:00:00Z") });
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    host.remove();
    global.fetch = originalFetch;
    jest.useRealTimers();
  });

  it("reserves the Rodeo slot height before the deck is ready so Back to Oddly Fun stays put", async () => {
    global.fetch = jest.fn(() => new Promise(() => undefined)) as unknown as typeof fetch;
    await act(async () => {
      root.render(<RodeoPage />);
    });

    const slotWhileOpening = host.querySelector('[data-testid="rodeo-table-slot"]') as HTMLElement;
    expect(slotWhileOpening).not.toBeNull();
    expect(slotWhileOpening.className).toContain("min-h-[680px]");
    expect(slotWhileOpening.className).toContain("space-y-1.5 sm:space-y-4");
    const stat0 = host.querySelector('[data-testid="rodeo-opening-stat-0"]') as HTMLElement;
    expect(stat0).not.toBeNull();
    expect(stat0.className).toContain("px-2 py-1");
    expect(stat0.className).not.toContain("h-[52px]");
    expect(host.querySelector('[data-testid="rodeo-opening-card"]')).not.toBeNull();
    expect(host.querySelector('[data-testid="guess-deck-opening"]')?.textContent).toBe("Opening.");
    const backLinkBefore = host.querySelector('a[href="/guess/start"]') as HTMLAnchorElement;
    expect(backLinkBefore.textContent).toBe("Back to Oddly Fun");

    await act(async () => {
      jest.advanceTimersByTime(SERVED_WAIT_MS + 1);
      await Promise.resolve();
      await Promise.resolve();
    });

    const slotAfterReady = host.querySelector('[data-testid="rodeo-table-slot"]') as HTMLElement;
    expect(slotAfterReady.className).toContain("min-h-[680px]");
    expect(host.querySelector('[data-testid="guess-deck-opening"]')).toBeNull();
    expect(host.querySelector('[data-testid="rodeo-card"]')).not.toBeNull();
    expect(
      Boolean(
        slotAfterReady.compareDocumentPosition(backLinkBefore) & Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ).toBe(true);
  });

  it("reserves the Showdown slot height before the deck is ready so Back to Oddly Fun stays put", async () => {
    global.fetch = jest.fn(() => new Promise(() => undefined)) as unknown as typeof fetch;
    await act(async () => {
      root.render(<ShowdownPage />);
    });

    const slotWhileOpening = host.querySelector('[data-testid="showdown-table-slot"]') as HTMLElement;
    expect(slotWhileOpening).not.toBeNull();
    expect(slotWhileOpening.className).toContain("min-h-[580px]");
    expect(host.querySelector('[data-testid="guess-deck-opening"]')?.textContent).toBe("Opening.");
    const backLinkBefore = host.querySelector('a[href="/guess/start"]') as HTMLAnchorElement;
    expect(backLinkBefore.textContent).toBe("Back to Oddly Fun");

    await act(async () => {
      jest.advanceTimersByTime(SERVED_WAIT_MS + 1);
      await Promise.resolve();
      await Promise.resolve();
    });

    const slotAfterReady = host.querySelector('[data-testid="showdown-table-slot"]') as HTMLElement;
    expect(slotAfterReady.className).toContain("min-h-[580px]");
    expect(host.querySelector('[data-testid="guess-deck-opening"]')).toBeNull();
    expect(host.querySelector('[data-testid="showdown-start"]')).not.toBeNull();
    expect(
      Boolean(
        slotAfterReady.compareDocumentPosition(backLinkBefore) & Node.DOCUMENT_POSITION_FOLLOWING,
      ),
    ).toBe(true);
  });

  it("reserves the shared-link Showdown round slot height while loading", async () => {
    global.fetch = jest.fn(() => new Promise(() => undefined)) as unknown as typeof fetch;
    await act(async () => {
      root.render(<ShowdownLinkRound initialRoundCode="abc123" />);
    });

    const slotWhileOpening = host.querySelector('[data-testid="showdown-link-slot"]') as HTMLElement;
    expect(slotWhileOpening).not.toBeNull();
    expect(slotWhileOpening.className).toContain("min-h-[580px]");
    expect(host.querySelector('[data-testid="guess-deck-opening"]')?.textContent).toBe("Opening.");
  });
});
