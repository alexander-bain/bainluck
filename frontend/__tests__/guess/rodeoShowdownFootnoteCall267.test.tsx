/** @jest-environment jsdom */
/**
 * #15092 / Call 267 — Signed-in vs signed-out footnotes on Showdown and Rodeo:
 *  - Showdown signed in: "Your finished games are saved to your account. The other players' names and guesses stay on this device."
 *  - Showdown signed out: "The names and the guesses stay on this device."
 *  - Rodeo signed in: "Your finished games are saved to your account. Your handicap stays on this device."
 *  - Rodeo signed out: "Your runs and your handicap are saved on this device."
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

let mockAuthState: {
  user: { uid: string; email?: string | null; displayName?: string | null } | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
} = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "backend_auth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuthState.isAuthenticated ? "tok-call-267" : null,
  ),
}));

import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(rounds = 6): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#15092 / Call 267 — Rodeo and Showdown storage footnotes respect sign-in state", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/guess/rodeo/cards")) {
        return {
          ok: false,
          status: 503,
          json: async () => ({ detail: "use starter bank" }),
        } as unknown as Response;
      }
      if (url.includes("/api/guess/me/games")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day_pt: "2024-11-15",
            daily_played: false,
            daily_game: null,
            games: [],
            daily_days_played: 0,
            daily_streak: 0,
          }),
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({}),
      } as unknown as Response;
    }) as typeof fetch;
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

  it("Showdown: shows device-only copy when signed out and account+other-players copy when signed in", async () => {
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
      isAuthAvailable: false,
      getToken: jest.fn(async () => null),
    };
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const signedOutFootnote = host.querySelector('[data-testid="showdown-footnote"]')?.textContent ?? "";
    expect(signedOutFootnote).toContain(
      "The names and the guesses stay on this device. Games are counted with no name on them.",
    );
    expect(signedOutFootnote).not.toContain("Your finished games are saved to your account.");

    mockAuthState = {
      ...mockAuthState,
      user: { uid: "user-maya", email: "maya@example.com", displayName: "Maya" },
      isAuthenticated: true,
      isAuthAvailable: true,
      getToken: jest.fn(async () => "tok-call-267"),
    };
    await act(async () => {
      root?.render(<ShowdownPage />);
    });
    await flushUi();

    const signedInFootnote = host.querySelector('[data-testid="showdown-footnote"]')?.textContent ?? "";
    expect(signedInFootnote).toContain(
      "Your finished games are saved to your account. The other players' names and guesses stay on this device. Games are counted with no name on them.",
    );
    expect(signedInFootnote).not.toContain("The names and the guesses stay on this device.");
  });

  it("Rodeo: shows device-only copy when signed out and account+handicap copy when signed in", async () => {
    mockAuthState = {
      ...mockAuthState,
      user: null,
      isAuthenticated: false,
      isAuthAvailable: false,
      getToken: jest.fn(async () => null),
    };
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const signedOutFootnote = host.querySelector('[data-testid="rodeo-footnote"]')?.textContent ?? "";
    expect(signedOutFootnote).toContain(
      "Your runs and your handicap are saved on this device. Plays are counted with no name on them.",
    );
    expect(signedOutFootnote).not.toContain("Your finished games are saved to your account.");

    mockAuthState = {
      ...mockAuthState,
      user: { uid: "user-maya", email: "maya@example.com", displayName: "Maya" },
      isAuthenticated: true,
      isAuthAvailable: true,
      getToken: jest.fn(async () => "tok-call-267"),
    };
    await act(async () => {
      root?.render(<RodeoPage />);
    });
    await flushUi();

    const signedInFootnote = host.querySelector('[data-testid="rodeo-footnote"]')?.textContent ?? "";
    expect(signedInFootnote).toContain(
      "Your finished games are saved to your account. Your handicap is saved on this device. Plays are counted with no name on them.",
    );
    expect(signedInFootnote).not.toContain("Your runs and your handicap are saved on this device.");
    expect(signedInFootnote).not.toContain("stays on this device");
  });
});
