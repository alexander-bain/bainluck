/** @jest-environment jsdom */
/**
 * Call 528: Discover pair authenticated grader binding and verified completion.
 *
 * Covers:
 * - probePair in account mode ignores stale/empty local names and only marks remaining: 0
 *   when the authenticated server identity (current_grader or deck.already_picked) confirms it.
 * - /grade/pair in account mode hides "Your name", ignores stale localStorage, sends grader: "",
 *   saves left/right/tie, shows reopened already_picked: true, preserves progress across token refresh,
 *   resets and ignores late replies across account switch.
 * - 409 "RANKING_SNAPSHOTS is off" (0 rows) shows an error and never shows completion;
 *   409 "already picked" shows "Already picked for this morning. The first pick stands."
 * - Retry after a transient network error succeeds once.
 * - Legacy secret mode prompts for a name, remembers it, passes X-Grader-Name, and sends it.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import PairPage from "@/app/grade/pair/page";
import { adminFetch, adminFetchJSON, AdminApiError } from "@/lib/adminFetch";
import { loadWaitingAdminGradingRows, probePair } from "@/lib/ranking/otherGradingInbox373";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

interface MockAuthState {
  secret: string;
  mode: "account" | "secret";
  email: string | null;
  accessLevel: "owner" | "admin" | "token";
  clearSecret: jest.Mock;
}

const mockAuth: MockAuthState = {
  secret: "token-maya",
  mode: "account",
  email: "maya@example.com",
  accessLevel: "owner",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockAuth,
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/DiscoverCard", () => ({
  __esModule: true,
  default: ({ positionIndex }: { positionIndex: number }) =>
    React.createElement("div", { "data-testid": `card-${positionIndex}` }, `Card ${positionIndex}`),
}));
jest.mock("@/components/ranking/GradeUsedForNotice", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "used-for" }, "notice"),
}));
jest.mock("@/lib/discoverInteractions", () => ({
  setDiscoverLearningGate: jest.fn(),
}));
jest.mock("@/lib/adminFetch", () => {
  const actual = jest.requireActual("@/lib/adminFetch");
  return {
    ...actual,
    adminFetch: jest.fn(),
    adminFetchJSON: jest.fn(),
  };
});

const mockFetch = jest.mocked(adminFetch);
const mockFetchJSON = jest.mocked(adminFetchJSON);

const TODAY_ISO = new Date().toISOString();
const makeDeck = (overrides: Record<string, unknown> = {}) => ({
  slate_id: "call528-slate-01",
  pair: "p3",
  captured_at: TODAY_ISO,
  left: [{ card: { id: "l1" } }],
  right: [{ card: { id: "r1" } }],
  ...overrides,
});

const jsonResponse = (body: unknown, status = 200) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  }) as Response;

function mockMatchMedia(isDesktop: boolean) {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: (query: string) => ({
      matches: query.includes("min-width") ? isDesktop : false,
      media: query,
      onchange: null,
      addListener: jest.fn(),
      removeListener: jest.fn(),
      addEventListener: jest.fn(),
      removeEventListener: jest.fn(),
      dispatchEvent: jest.fn(),
    }),
  });
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

function clickButton(container: HTMLElement, text: string) {
  const btn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.includes(text),
  );
  if (!btn) throw new Error(`Button not found: ${text}`);
  btn.click();
}

function clickRadio(container: HTMLElement, labelText: string) {
  const label = Array.from(container.querySelectorAll("label")).find(
    (l) => l.textContent?.trim() === labelText,
  );
  const input = label?.querySelector("input[type='radio']") as HTMLInputElement | null;
  if (!input) throw new Error(`Radio not found: ${labelText}`);
  input.click();
}

describe("Call 528: Discover pair authenticated binding and verified completion", () => {
  let container: HTMLDivElement;
  let root: Root | null;

  beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    mockMatchMedia(true);
    window.history.replaceState({}, "", "/grade/pair");
    mockAuth.secret = "token-maya";
    mockAuth.mode = "account";
    mockAuth.email = "maya@example.com";
    mockAuth.accessLevel = "owner";
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    container.remove();
  });

  it("probePair in account mode ignores stale/empty local names and trusts server identity", async () => {
    mockFetchJSON.mockImplementation(async (url: string) => {
      if (url === "/api/admin/ranking/pair") return makeDeck({ already_picked: false });
      if (url.startsWith("/api/admin/ranking/pair-picks")) {
        return {
          picks: [{ pair: "p3", grader: "Old Local Name" }],
          current_grader: "user:101",
        };
      }
      throw new AdminApiError(404, "not used");
    });

    const staleRes = await loadWaitingAdminGradingRows("token-maya", "owner", "Old Local Name", 500);
    const staleRow = staleRes.rows.find((r) => r.id === "pair");
    expect(staleRow?.remaining).toBe(1);
    const pairCall = mockFetchJSON.mock.calls.find(([u]) => u === "/api/admin/ranking/pair");
    expect(pairCall?.[2]).toBeUndefined();

    // Empty local name also stays remaining: 1 when another grader picked.
    const emptyRes = await loadWaitingAdminGradingRows("token-maya", "owner", "", 500);
    expect(emptyRes.rows.find((r) => r.id === "pair")?.remaining).toBe(1);

    // Matching authenticated current_grader marks remaining: 0.
    mockFetchJSON.mockImplementation(async (url: string) => {
      if (url === "/api/admin/ranking/pair") return makeDeck({ already_picked: true });
      if (url.startsWith("/api/admin/ranking/pair-picks")) {
        return {
          picks: [{ pair: "p3", grader: "user:101" }],
          current_grader: "user:101",
        };
      }
      throw new AdminApiError(404, "not used");
    });
    const matchedRes = await loadWaitingAdminGradingRows("token-maya", "owner", "Old Local Name", 500);
    expect(matchedRes.rows.find((r) => r.id === "pair")?.remaining).toBe(0);

    // Without current_grader in account mode, falls back to deck.already_picked (never local name).
    mockFetchJSON.mockImplementation(async (url: string) => {
      if (url === "/api/admin/ranking/pair") return makeDeck({ already_picked: false });
      if (url.startsWith("/api/admin/ranking/pair-picks")) {
        return { picks: [{ pair: "p3", grader: "Old Local Name" }] };
      }
      throw new AdminApiError(404, "not used");
    });
    const noCurrentRes = await loadWaitingAdminGradingRows("token-maya", "owner", "Old Local Name", 500);
    expect(noCurrentRes.rows.find((r) => r.id === "pair")?.remaining).toBe(1);
  });

  it("account mode hides name input, ignores stale localStorage, sends empty grader, and never writes localStorage", async () => {
    localStorage.setItem("bainluck_grader_name", "Old Local Name");
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValue(jsonResponse({ status: "ok" }));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    expect(container.querySelector("input[placeholder='Your name']")).toBeNull();
    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });
    await flush();

    expect(mockFetch).toHaveBeenCalledTimes(1);
    const body = JSON.parse(String(mockFetch.mock.calls[0][2]?.body));
    expect(body.grader).toBe("");
    expect(body.choice).toBe("left");
    expect(body.opened_discover_today).toBe(false);
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Old Local Name");
    expect(container.textContent).toContain("Saved: Left is better.");
  });

  it("409 RANKING_SNAPSHOTS is off shows error and never shows completion", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValue(jsonResponse({ detail: "RANKING_SNAPSHOTS is off" }, 409));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      clickRadio(container, "Yes");
    });
    await act(async () => {
      clickButton(container, "No difference");
    });
    await flush();

    expect(container.textContent).not.toContain("The first pick stands");
    expect(container.textContent).toContain("Not saved (409): RANKING_SNAPSHOTS is off");
  });

  it("409 already picked shows verified completion notice", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValue(jsonResponse({ detail: "already picked" }, 409));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Right is better");
    });
    await flush();

    expect(container.textContent).toContain("Already picked for this morning. The first pick stands.");
  });

  it("reopened already_picked: true shows completion immediately on load", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: true }));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    expect(container.textContent).toContain("Already picked for this morning. The first pick stands.");
  });

  it("probePair in legacy secret mode with empty graderName never claims another grader's pick", async () => {
    mockFetchJSON.mockImplementation(async (url: string) => {
      if (url === "/api/admin/ranking/pair") return makeDeck();
      if (url.startsWith("/api/admin/ranking/pair-picks")) {
        return {
          picks: [{ pair: "p3", grader: "Maya" }],
          current_grader: null,
        };
      }
      throw new AdminApiError(404, "not used");
    });

    const emptyLegacy = await probePair("legacy-secret", "", false);
    expect(emptyLegacy?.remaining).toBe(1);
    const pairCall = mockFetchJSON.mock.calls.find(([u]) => u === "/api/admin/ranking/pair");
    expect(pairCall?.[2]).toBeUndefined();

    const matchedLegacy = await probePair("legacy-secret", "Maya", false);
    expect(matchedLegacy?.remaining).toBe(0);
    const matchedCall = mockFetchJSON.mock.calls[mockFetchJSON.mock.calls.length - 2];
    expect(matchedCall?.[2]).toEqual({ headers: { "X-Grader-Name": "Maya" } });
  });

  it("retries once on 429 rate-limit and succeeds once", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    const rateLimitRes = {
      ok: false,
      status: 429,
      headers: { get: () => "0.01" },
      clone: () => ({ json: async () => ({ retry_after: 0.01 }) }),
      text: async () => JSON.stringify({ detail: "busy", retry_after: 0.01 }),
      json: async () => ({ detail: "busy", retry_after: 0.01 }),
    } as unknown as Response;
    mockFetch
      .mockResolvedValueOnce(rateLimitRes)
      .mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "No difference");
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80));
    });
    await flush();

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain("Saved: No difference.");
  });

  it("preserves state on account token refresh and resets + drops late save on account switch", async () => {
    let resolveLateSave: ((r: Response) => void) | null = null;
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveLateSave = resolve;
        }),
    );

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();
    expect(mockFetchJSON).toHaveBeenCalledTimes(1);

    await act(async () => {
      clickRadio(container, "Yes");
    });

    // Token refresh on same account keeps deck and selection without re-fetching.
    mockAuth.secret = "token-maya-refreshed";
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();
    expect(mockFetchJSON).toHaveBeenCalledTimes(1);

    // Start save under Maya, then switch account to Devon before it resolves.
    await act(async () => {
      clickButton(container, "Left is better");
    });
    mockAuth.secret = "token-devon";
    mockAuth.email = "devon@example.com";
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();
    expect(mockFetchJSON).toHaveBeenCalledTimes(2);

    await act(async () => {
      resolveLateSave?.(jsonResponse({ status: "ok" }, 200));
    });
    await flush();

    expect(container.textContent).not.toContain("Saved: Left is better.");
    expect(container.textContent).not.toContain("The first pick stands");
  });

  it("legacy secret mode reads/writes localStorage, passes X-Grader-Name, and sends typed name", async () => {
    mockAuth.mode = "secret";
    mockAuth.secret = "legacy-secret";
    mockAuth.email = null;
    mockAuth.accessLevel = "token";
    localStorage.setItem("bainluck_grader_name", "Maya");
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValue(jsonResponse({ status: "ok" }));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    const pairCall = mockFetchJSON.mock.calls[0];
    expect(pairCall?.[2]).toEqual({ headers: { "X-Grader-Name": "Maya" } });

    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Right is better");
    });
    await flush();

    const body = JSON.parse(String(mockFetch.mock.calls[0][2]?.body));
    expect(body.grader).toBe("Maya");
    expect(body.choice).toBe("right");
    expect(container.textContent).toContain("Saved: Right is better.");
  });
});
