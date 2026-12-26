/** @jest-environment jsdom */

// First recorded session fixes (Fable 2:41 PM PT website-only PR):
//   1. 613: A / 279: A — moving `/guess/start` -> `/guess` keeps the privacy
//      banner held until the first result (while shared sets still release on a
//      second non-game page, and leaving `/guess/*` to a non-game page still
//      releases).
//   2. Call 203 — no bare "Sign in" in the site header on `/guess/*`; `/guess/start`
//      carries "Already have an account? Sign in." under the Free/No account line
//      and opens Apple/Google when tapped (hidden once signed in).
//   3. Call 204 — live play board chips say "<N>% to win" and wrap cleanly via
//      `flex-wrap` instead of overflowing horizontally at 360px.

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname: string | null = "/guess/start";

jest.mock("next/navigation", () => ({
  __esModule: true,
  usePathname: () => mockPathname,
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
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

jest.mock("@/lib/firebase", () => ({
  __esModule: true,
  preloadFirebaseAuth: jest.fn().mockResolvedValue(undefined),
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: jest.fn().mockResolvedValue(null),
}));

interface MockAuthState {
  user: null | { uid: string; displayName: string | null; email: string | null; photoURL: string | null };
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

let mockAuth: MockAuthState = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn().mockResolvedValue(undefined),
  signInWithApple: jest.fn().mockResolvedValue(undefined),
  signOut: jest.fn().mockResolvedValue(undefined),
  getToken: jest.fn().mockResolvedValue(null),
};

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => mockAuth,
  useOptionalAuthContext: () => mockAuth,
}));

import { AnalyticsProvider, useAnalyticsContext } from "@/components/Analytics/AnalyticsProvider";
import UserMenu from "@/components/UserMenu";
import ChanceGame from "@/app/guess/ChanceGame";
import StartPage from "@/app/guess/start/StartPageClient";
import {
  GUESS_FIRST_RESULT_EVENT,
  shouldReleaseDeferredBannerOnRouteChange,
} from "@/lib/analytics/consentBanner";
import { __resetTelemetryConsentForTests } from "@/lib/analytics/telemetryConsent";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_PACK: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "p145" };

function BannerProbe() {
  const { showConsentBanner } = useAnalyticsContext();
  return <div data-testid="banner-probe">{showConsentBanner ? "SHOWN" : "HIDDEN"}</div>;
}

async function flushUi(rounds = 3): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("first recorded session fixes (613: A, Call 203, Call 204)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    __resetTelemetryConsentForTests();
    mockPathname = "/guess/start";
    window.scrollTo = jest.fn();
    mockAuth = {
      user: null,
      isLoading: false,
      isAuthenticated: false,
      isAuthAvailable: true,
      authError: null,
      signInWithGoogle: jest.fn().mockResolvedValue(undefined),
      signInWithApple: jest.fn().mockResolvedValue(undefined),
      signOut: jest.fn().mockResolvedValue(undefined),
      getToken: jest.fn().mockResolvedValue(null),
    };
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    jest.useRealTimers();
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host?.remove();
  });

  it("1a (613: A): moving from /guess/start to /guess keeps the privacy banner hidden until first result", async () => {
    jest.useFakeTimers();

    await act(async () => {
      root?.render(
        <AnalyticsProvider>
          <BannerProbe />
        </AnalyticsProvider>,
      );
    });
    await flushUi();
    expect(host.querySelector('[data-testid="banner-probe"]')?.textContent).toBe("HIDDEN");

    // Navigate from /guess/start to /guess without triggering a result yet.
    mockPathname = "/guess";
    await act(async () => {
      root?.render(
        <AnalyticsProvider>
          <BannerProbe />
        </AnalyticsProvider>,
      );
    });
    await flushUi();
    act(() => {
      jest.advanceTimersByTime(5000);
    });
    expect(host.querySelector('[data-testid="banner-probe"]')?.textContent).toBe("HIDDEN");

    // Reaching the first result releases the banner.
    await act(async () => {
      window.dispatchEvent(new Event(GUESS_FIRST_RESULT_EVENT));
    });
    expect(host.querySelector('[data-testid="banner-probe"]')?.textContent).toBe("SHOWN");
  });

  it("1b (279: A CONTROL): arriving on a shared set and opening a second page still releases the banner, and leaving /guess releases it too", async () => {
    expect(shouldReleaseDeferredBannerOnRouteChange("/guess/start", "/guess")).toBe(false);
    expect(shouldReleaseDeferredBannerOnRouteChange("/guess", "/guess/rodeo")).toBe(false);
    expect(shouldReleaseDeferredBannerOnRouteChange("/guess/start", "/sports")).toBe(true);
    expect(shouldReleaseDeferredBannerOnRouteChange("/collections/weekend", "/sports")).toBe(true);

    mockPathname = "/collections/weekend";
    await act(async () => {
      root?.render(
        <AnalyticsProvider>
          <BannerProbe />
        </AnalyticsProvider>,
      );
    });
    await flushUi();
    expect(host.querySelector('[data-testid="banner-probe"]')?.textContent).toBe("HIDDEN");

    mockPathname = "/sports";
    await act(async () => {
      root?.render(
        <AnalyticsProvider>
          <BannerProbe />
        </AnalyticsProvider>,
      );
    });
    await flushUi();
    expect(host.querySelector('[data-testid="banner-probe"]')?.textContent).toBe("SHOWN");
  });

  it.each([
    ["/grade", "HIDDEN"],
    ["/grade/label", "SHOWN"],
  ])("1c (#16556): a friend's round holds the privacy banner until it ends (%s)", async (path, beforeTheEnd) => {
    jest.useFakeTimers();
    mockPathname = path;
    await act(async () => {
      root?.render(
        <AnalyticsProvider>
          <BannerProbe />
        </AnalyticsProvider>,
      );
    });
    await flushUi();
    act(() => {
      jest.advanceTimersByTime(120_000);
    });
    const banner = () => host.querySelector('[data-testid="banner-probe"]')?.textContent;
    expect(banner()).toBe(beforeTheEnd);
    await act(async () => {
      window.dispatchEvent(new Event(GUESS_FIRST_RESULT_EVENT));
    });
    expect(banner()).toBe("SHOWN");
  });

  it("2a (Call 203): UserMenu hides the bare Sign in button on /guess/* when signed out, keeps it on other pages, and keeps avatar when signed in", async () => {
    // "/grade" is a friend's round (#16556), which asks for the sign-in itself.
    for (const guessPath of ["/guess/start", "/guess", "/guess/rodeo", "/guess/showdown", "/grade"]) {
      mockPathname = guessPath;
      await act(async () => {
        root?.render(<UserMenu />);
      });
      expect(host.textContent).toBe("");
    }

    for (const otherPath of ["/", "/sports", "/grade/label"]) {
      mockPathname = otherPath;
      await act(async () => {
        root?.render(<UserMenu />);
      });
      expect(host.textContent).toContain("Sign in");
    }

    mockPathname = "/guess/start";
    mockAuth = {
      ...mockAuth,
      user: { uid: "u-1", displayName: "Maya", email: "maya@example.com", photoURL: null },
      isAuthenticated: true,
    };
    await act(async () => {
      root?.render(<UserMenu />);
    });
    expect(host.querySelector("button")?.getAttribute("aria-label")).toBe("User menu");
  });

  it("2b (Call 214, updates Call 203): /guess/start hides sign-in when browser has never finished a game, and shows 'Already have an account? Sign in.' after a finished game", async () => {
    await act(async () => {
      root?.render(<StartPage />);
    });
    await flushUi();

    const freeLine = Array.from(host.querySelectorAll("p")).find((p) =>
      p.textContent?.includes("Free. No account. A new set every day."),
    );
    expect(freeLine).toBeTruthy();
    expect(host.querySelector('[data-testid="start-existing-account-sign-in"]')).toBeNull();

    // Unmount, record a finished Daily in browser storage, and re-mount.
    await act(async () => {
      root?.unmount();
    });
    window.localStorage.setItem(
      "bainluck_guess_v1:2025-11-14",
      JSON.stringify({ packId: "2025-11-14", phase: "results", index: 14, turn: 0, here: [], link: [] }),
    );
    await act(async () => {
      root = createRoot(host);
      root.render(<StartPage />);
    });
    await flushUi();

    const prompt = host.querySelector('[data-testid="start-existing-account-sign-in"]') as HTMLButtonElement | null;
    expect(prompt).toBeTruthy();
    expect(prompt?.textContent).toBe("Already have an account? Sign in.");
    expect(host.innerHTML.indexOf("Free. No account. A new set every day.")).toBeLessThan(
      host.innerHTML.indexOf('data-testid="start-existing-account-sign-in"'),
    );
    expect(host.querySelector('[data-testid="start-sign-in-options"]')).toBeNull();

    await act(async () => {
      prompt?.click();
    });
    await flushUi();

    const apple = host.querySelector('[data-testid="start-sign-in-apple"]') as HTMLButtonElement | null;
    const google = host.querySelector('[data-testid="start-sign-in-google"]') as HTMLButtonElement | null;
    expect(apple?.textContent).toBe("Continue with Apple");
    expect(google?.textContent).toBe("Continue with Google");

    await act(async () => {
      apple?.click();
    });
    expect(mockAuth.signInWithApple).toHaveBeenCalledTimes(1);

    await act(async () => {
      google?.click();
    });
    expect(mockAuth.signInWithGoogle).toHaveBeenCalledTimes(1);

    // Hidden once signed in.
    mockAuth = {
      ...mockAuth,
      user: { uid: "u-1", displayName: "Maya", email: "maya@example.com", photoURL: null },
      isAuthenticated: true,
    };
    await act(async () => {
      root?.render(<StartPage />);
    });
    await flushUi();
    expect(host.querySelector('[data-testid="start-existing-account-sign-in"]')).toBeNull();
  });

  it("3 (Call 204): live play board chips say '<N>% to win' and wrap instead of scrolling horizontally", async () => {
    saveBetCheckAnswer("no");
    await act(async () => {
      root?.render(<ChanceGame pack={DAY_PACK} />);
    });
    await flushUi();

    const startBtn = host.querySelector('[data-testid="start-button"]') as HTMLButtonElement | null;
    expect(startBtn).toBeTruthy();
    await act(async () => {
      startBtn?.click();
    });
    await flushUi();

    const board = host.querySelector('[data-testid="board"]');
    expect(board).toBeTruthy();
    expect(board?.className).toContain("flex-wrap");
    expect(board?.className).not.toContain("overflow-x-auto");

    // Call 256: no "to win" estimate is shown at zero answered cards.
    const chipsBefore = Array.from(board?.querySelectorAll("li") ?? []);
    expect(chipsBefore.length).toBeGreaterThanOrEqual(2);
    for (const chip of chipsBefore) {
      expect(chip.textContent).not.toContain("to win");
    }

    // Answer card 1, then verify chips wrap and display "<N>% to win".
    const choiceBtn = host.querySelector('[data-testid="card"] button') as HTMLButtonElement | null;
    expect(choiceBtn).toBeTruthy();
    await act(async () => {
      choiceBtn?.click();
    });
    await flushUi();
    const lockBtn = host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement | null;
    expect(lockBtn).toBeTruthy();
    await act(async () => {
      lockBtn?.click();
    });
    await flushUi();

    const chipsAfter = Array.from(host.querySelectorAll('[data-testid="board"] li'));
    expect(chipsAfter.length).toBeGreaterThanOrEqual(2);
    for (const chip of chipsAfter) {
      expect(chip.textContent).toMatch(/\d+% to win/);
    }
  });
});
