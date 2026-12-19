/** @jest-environment jsdom */
/**
 * #15369 (Decision 748: A, Rows 2 and 3) - Website Rodeo and Showdown open to
 * signed-out players, without changing signed-in save behaviour.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import ResultsMoreWaysPanel from "@/app/guess/ResultsMoreWaysPanel";
import SignedInStatsPanel from "@/app/guess/SignedInStatsPanel";
import RodeoPage from "@/app/guess/rodeo/page";
import ShowdownPage from "@/app/guess/showdown/page";
import type { RodeoCard } from "@/lib/guess/rodeo";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "backend_auth",
  preloadFirebaseAuth: jest.fn(async () => {}),
  getIdTokenAfterAuthReady: jest.fn(async () =>
    mockAuth?.isAuthenticated ? "tok-748a-test" : null,
  ),
}));

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const MOCK_DECK: RodeoCard[] = Array.from({ length: 12 }, (_, idx) => ({
  id: `test-card-${idx + 1}`,
  topic: "Sports",
  prompt: `Will Harbor City take series game ${idx + 1}?`,
  sub: "League series",
  // Default slider starts at 50, so answer=10 misses cleanly (miss=40 > 20) to finish a run.
  answer: 10,
}));

jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: MOCK_DECK,
    readLabel: "3:00 PM PT",
    served: true,
  }),
}));

interface MockAuth {
  user: { uid: string; email?: string | null; displayName?: string | null } | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isAuthAvailable: boolean;
  authError: string | null;
  signInWithGoogle: jest.Mock;
  signInWithApple: jest.Mock;
  signOut: jest.Mock;
  getToken: jest.Mock;
}

let mockAuth: MockAuth | null = null;

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuth,
}));

function makeAuth(over: Partial<MockAuth> = {}): MockAuth {
  return {
    user: null,
    isLoading: false,
    isAuthenticated: false,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: jest.fn(async () => {}),
    signInWithApple: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
    getToken: jest.fn(async () => (over.isAuthenticated ? "tok-748a-test" : null)),
    ...over,
  };
}

async function flushUi(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));
  });
}

describe("#15369 Rows 2 & 3 (Decision 748: A): Rodeo and Showdown open signed out", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let fetchCalls: Array<{ url: string; method: string; body: string }> = [];

  beforeEach(() => {
    window.localStorage.clear();
    fetchCalls = [];
    mockAuth = makeAuth({ isAuthenticated: false });
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      const body = typeof init?.body === "string" ? init.body : "";
      fetchCalls.push({ url, method, body });
      return new Response(JSON.stringify({ ok: true, id: 101 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as unknown as typeof fetch;

    host = document.createElement("div");
    document.body.appendChild(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  it("signed-out Rodeo opens directly at card 1, plays without a gate, stores locally, and makes zero /api/guess/me calls", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(<RodeoPage />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="guess-gate-ask"]')).toBeNull();
    const lockBtn = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]');
    expect(lockBtn).not.toBeNull();

    await act(async () => {
      lockBtn!.click();
    });
    await flushUi();

    const stored = window.localStorage.getItem("bainluck:guess:rodeo:v1");
    expect(stored).not.toBeNull();
    expect(JSON.parse(stored!).plays).toHaveLength(1);
    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/me"))).toHaveLength(0);
  });

  it("signed-out Showdown opens directly and starts card 1 with no sign-in gate", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(<ShowdownPage />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="guess-gate-ask"]')).toBeNull();
    const startBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]');
    expect(startBtn).not.toBeNull();

    await act(async () => {
      startBtn!.click();
    });
    await flushUi();

    expect(host.querySelector('[data-testid="showdown-card"]')).not.toBeNull();
    expect(fetchCalls.filter((c) => c.url.includes("/api/guess/me"))).toHaveLength(0);
  });

  it("signed-in Rodeo still saves finished runs to /api/guess/me/games", async () => {
    mockAuth = makeAuth({
      isAuthenticated: true,
      user: { uid: "u-maya-748", displayName: "Maya" },
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<RodeoPage />);
    });
    await flushUi();

    const lockBtn = host.querySelector<HTMLButtonElement>('[data-testid="rodeo-lock"]');
    expect(lockBtn).not.toBeNull();

    await act(async () => {
      lockBtn!.click();
    });
    await flushUi();

    const saves = fetchCalls.filter(
      (c) => c.url.includes("/api/guess/me/games") && c.method === "POST",
    );
    expect(saves).toHaveLength(1);
    expect(JSON.parse(saves[0].body).game_kind).toBe("rodeo");
  });

  it("signed-in Showdown still saves finished round to /api/guess/me/games", async () => {
    mockAuth = makeAuth({
      isAuthenticated: true,
      user: { uid: "u-devon-748", displayName: "Devon" },
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<ShowdownPage />);
    });
    await flushUi();

    const startBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-start"]');
    await act(async () => {
      startBtn!.click();
    });
    await flushUi();

    for (let cardIdx = 0; cardIdx < 10; cardIdx += 1) {
      const showBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-show"]');
      expect(showBtn).not.toBeNull();
      await act(async () => {
        showBtn!.click();
      });
      await flushUi();

      const nextBtn = host.querySelector<HTMLButtonElement>('[data-testid="showdown-next"]');
      expect(nextBtn).not.toBeNull();
      await act(async () => {
        nextBtn!.click();
      });
      await flushUi();
    }

    const saves = fetchCalls.filter(
      (c) => c.url.includes("/api/guess/me/games") && c.method === "POST",
    );
    expect(saves).toHaveLength(1);
    expect(JSON.parse(saves[0].body).game_kind).toBe("showdown");
  });

  it("ResultsMoreWaysPanel links both games and SignedInStatsPanel signedOutAsk uses the set possessive without claiming sign-in is needed to play", async () => {
    await act(async () => {
      root = createRoot(host);
      root.render(
        <>
          <ResultsMoreWaysPanel />
          <SignedInStatsPanel
            isAuthenticated={false}
            stats={null}
            loading={false}
            error={null}
            signedOutAsk={{
              visible: true,
              dayPossessive: "today's",
              authError: null,
              onApple: jest.fn(),
              onGoogle: jest.fn(),
            }}
          />
        </>,
      );
    });
    await flushUi();

    expect(host.querySelector('[data-testid="results-way-rodeo"]')?.getAttribute("href")).toBe("/guess/rodeo");
    expect(host.querySelector('[data-testid="results-way-showdown"]')?.getAttribute("href")).toBe("/guess/showdown");
    expect(host.querySelector('[data-testid="results-sign-in-play-line"]')).toBeNull();
    expect(host.querySelector('[data-testid="results-sign-in-profile-line"]')?.textContent).toBe(
      "Add today's answers to your profile. Free.",
    );
    expect(host.textContent).not.toContain("Sign in to play");
    expect(host.textContent).toContain("Free.");

    // Earlier day edition uses the non-today possessive instead of "today's" (#14822 finding 7).
    await act(async () => {
      root!.render(
        <SignedInStatsPanel
          isAuthenticated={false}
          stats={null}
          loading={false}
          error={null}
          signedOutAsk={{
            visible: true,
            dayPossessive: "this game's",
            authError: null,
            onApple: jest.fn(),
            onGoogle: jest.fn(),
          }}
        />,
      );
    });
    await flushUi();
    const datedProfileLine =
      host.querySelector('[data-testid="results-sign-in-profile-line"]')?.textContent ?? "";
    expect(datedProfileLine).toBe("Add this game's answers to your profile. Free.");
    expect(datedProfileLine).not.toMatch(/today's/i);
  });
});
