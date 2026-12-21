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
import { adminAuthAccount, adminAuthRefreshToken } from "@/lib/adminAuthState";
import { loadWaitingAdminGradingRows, probePair } from "@/lib/ranking/otherGradingInbox373";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

interface MockAuthState {
  secret: string;
  mode: "account" | "secret";
  email: string | null;
  accountSessionId: number | null;
  accessLevel: "owner" | "admin" | "token";
  clearSecret: jest.Mock;
}

const mockAuth: MockAuthState = {
  secret: "token-maya",
  mode: "account",
  email: "maya@example.com",
  accountSessionId: 1,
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
    mockAuth.accountSessionId = 1;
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
    mockAuth.accountSessionId = 2;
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

  it("429 retry never crosses an account switch (Checker 7891190166 finding 1)", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    const rateLimitRes = {
      ok: false,
      status: 429,
      headers: { get: () => "0.08" },
      clone: () => ({ json: async () => ({ retry_after: 0.08 }) }),
      text: async () => JSON.stringify({ detail: "busy", retry_after: 0.08 }),
      json: async () => ({ detail: "busy", retry_after: 0.08 }),
    } as unknown as Response;
    mockFetch.mockResolvedValue(rateLimitRes);

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);

    // Switch to Devon before the 429 retry fires.
    mockAuth.secret = "token-devon";
    mockAuth.email = "devon@example.com";
    mockAuth.accountSessionId = 2;
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    // Wait past the retry delay: NO retry may fire under Devon or Maya's old save.
    await act(async () => {
      await new Promise((r) => setTimeout(r, 150));
    });
    await flush();

    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(mockFetch.mock.calls[0][1]).toBe("token-maya");
    expect(container.textContent).not.toContain("Saved:");
    expect(container.textContent).not.toContain("The first pick stands");
    // Devon's buttons remain usable (not stuck disabled).
    await act(async () => {
      clickRadio(container, "Yes");
    });
    const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Left is better"),
    );
    expect(leftBtn?.disabled).toBe(false);
  });

  it("delayed save on A never leaves B stuck saving, and absent emails do not inherit completion (Checker 7891190166 finding 2)", async () => {
    let resolveLateSave: ((r: Response) => void) | null = null;
    mockAuth.email = null;
    mockAuth.secret = "token-account-a";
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
    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });

    // Switch to a second account whose email is also null (new accountSessionId).
    mockAuth.secret = "token-account-b";
    mockAuth.email = null;
    mockAuth.accountSessionId = 2;
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      clickRadio(container, "No");
    });
    const btnB = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Right is better"),
    );
    expect(btnB?.disabled).toBe(false);

    await act(async () => {
      resolveLateSave?.(jsonResponse({ status: "ok" }, 200));
    });
    await flush();
    expect(container.textContent).not.toContain("Saved: Left is better.");
    expect(container.textContent).not.toContain("The first pick stands");
  });

  it("legacy secret mode keeps name input visible while typing beyond first character", async () => {
    mockAuth.mode = "secret";
    mockAuth.secret = "legacy-secret";
    mockAuth.email = null;
    mockAuth.accessLevel = "token";
    localStorage.clear();
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    const input = container.querySelector("input[placeholder='Your name']") as HTMLInputElement | null;
    expect(input).not.toBeNull();
    const nativeSetter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    await act(async () => {
      nativeSetter?.call(input, "M");
      input?.dispatchEvent(new Event("input", { bubbles: true }));
      input?.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(container.querySelector("input[placeholder='Your name']")).not.toBeNull();
    await act(async () => {
      nativeSetter?.call(input, "Maya");
      input?.dispatchEvent(new Event("input", { bubbles: true }));
      input?.dispatchEvent(new Event("change", { bubbles: true }));
    });
    const afterInput = container.querySelector("input[placeholder='Your name']") as HTMLInputElement | null;
    expect(afterInput).not.toBeNull();
    expect(afterInput?.value).toBe("Maya");
  });

  it("same-account token refresh without email keeps selection and completes pending 429 retry (Checker 7891445064)", async () => {
    mockAuth.email = null;
    mockAuth.accountSessionId = 10;
    mockAuth.secret = "token-maya-1";
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    const rateLimitRes = {
      ok: false,
      status: 429,
      headers: { get: () => "0.06" },
      clone: () => ({ json: async () => ({ retry_after: 0.06 }) }),
      text: async () => JSON.stringify({ detail: "busy", retry_after: 0.06 }),
      json: async () => ({ detail: "busy", retry_after: 0.06 }),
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
      clickButton(container, "Left is better");
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);

    // Same account, absent email, rotated bearer token -> accountSessionId unchanged.
    mockAuth.secret = "token-maya-2";
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();
    expect(mockFetchJSON).toHaveBeenCalledTimes(1);

    await act(async () => {
      await new Promise((r) => setTimeout(r, 120));
    });
    await flush();

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain("Saved: Left is better.");
  });

  it("adminAuthRefreshToken preserves accountSessionId while adminAuthAccount increments it", () => {
    const first = adminAuthAccount("tok-1", null, "owner");
    const refreshed = adminAuthRefreshToken(first, "tok-2");
    const second = adminAuthAccount("tok-3", null, "owner");
    expect(typeof first.accountSessionId).toBe("number");
    expect(refreshed.accountSessionId).toBe(first.accountSessionId);
    expect(refreshed.secret).toBe("tok-2");
    expect(second.accountSessionId).not.toBe(first.accountSessionId);
  });

  it("429 retry after same-account token refresh sends the refreshed credential (Checker 7891801282)", async () => {
    mockAuth.email = "maya@example.com";
    mockAuth.accountSessionId = 42;
    mockAuth.secret = "token-maya-expired";
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    const rateLimitRes = {
      ok: false,
      status: 429,
      headers: { get: () => "0.08" },
      clone: () => ({ json: async () => ({ retry_after: 0.08 }) }),
      text: async () => JSON.stringify({ detail: "busy", retry_after: 0.08 }),
      json: async () => ({ detail: "busy", retry_after: 0.08 }),
    } as unknown as Response;
    mockFetch
      .mockResolvedValueOnce(rateLimitRes)
      .mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();
    await act(async () => {
      clickRadio(container, "Yes");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(mockFetch.mock.calls[0][1]).toBe("token-maya-expired");

    // Same account refreshes token before the 429 retry fires.
    mockAuth.secret = "token-maya-fresh";
    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    await act(async () => {
      await new Promise((r) => setTimeout(r, 150));
    });
    await flush();

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(mockFetch.mock.calls[1][1]).toBe("token-maya-fresh");
    expect(container.textContent).toContain("Saved: Left is better.");
  });

  it("prior-exposure radio inputs are locked during held save and after completion (Checker 7891801282)", async () => {
    let resolveSave: ((r: Response) => void) | null = null;
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        }),
    );

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    const radios = () =>
      Array.from(container.querySelectorAll("input[name='opened']")) as HTMLInputElement[];

    expect(radios().every((r) => !r.disabled)).toBe(true);
    await act(async () => {
      clickRadio(container, "No");
    });
    expect(radios()[1].checked).toBe(true);

    // Hold save in flight -> both radios disabled and clicking Yes does not mutate state.
    await act(async () => {
      clickButton(container, "Left is better");
    });
    expect(radios().every((r) => r.disabled)).toBe(true);
    await act(async () => {
      clickRadio(container, "Yes");
    });
    expect(radios()[1].checked).toBe(true);
    expect(radios()[0].checked).toBe(false);

    // Resolve save -> both radios remain disabled and answer stays locked at No.
    await act(async () => {
      resolveSave?.(jsonResponse({ status: "ok" }, 200));
    });
    await flush();
    expect(container.textContent).toContain("Saved: Left is better.");
    expect(radios().every((r) => r.disabled)).toBe(true);
    await act(async () => {
      clickRadio(container, "Yes");
    });
    expect(radios()[1].checked).toBe(true);
    expect(radios()[0].checked).toBe(false);
  });

  it("lost reply followed by changed radio and verified 409 hides unconfirmed exposure beside completion (Checker 7892223923)", async () => {
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch
      .mockRejectedValueOnce(new Error("connection dropped after server commit"))
      .mockResolvedValueOnce(jsonResponse({ detail: "already picked" }, 409));

    await act(async () => {
      root?.render(React.createElement(PairPage));
    });
    await flush();

    // First attempt with Yes loses its reply.
    await act(async () => {
      clickRadio(container, "Yes");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });
    await flush();
    expect(container.textContent).toContain("Not saved: the network dropped. Try again.");

    // Player flips radio to No and retries -> 409 "already picked".
    await act(async () => {
      clickRadio(container, "No");
    });
    await act(async () => {
      clickButton(container, "Left is better");
    });
    await flush();

    expect(container.textContent).toContain("Already picked for this morning. The first pick stands.");
    // No unconfirmed radio may remain displayed beside completion.
    expect(container.querySelectorAll("input[name='opened']").length).toBe(0);
  });

  it("locks legacy name during held save, 429 retry, and confirmation; persists only on verified save or already picked (Coordinator 7896425409, Checker 7896473984)", async () => {
    const setNameValue = (input: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };

    const resetLegacy = () => {
      mockAuth.mode = "secret";
      mockAuth.secret = "legacy-secret";
      mockAuth.email = null;
      mockAuth.accessLevel = "token";
      localStorage.clear();
      mockFetchJSON.mockReset();
      mockFetch.mockReset();
      mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    };

    const remount = async () => {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      await act(async () => {
        root!.render(React.createElement(PairPage));
      });
      await flush();
    };

    // 1) Held first response: input disabled during save & confirmation; cannot mutate A -> B
    resetLegacy();
    let resolveHeld: ((r: Response) => void) | null = null;
    mockFetch.mockImplementationOnce(() => new Promise((r) => { resolveHeld = r; }));
    await remount();
    const input1 = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    expect(input1).not.toBeNull();
    await act(async () => { setNameValue(input1, "Maya"); });
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    expect(input1.disabled).toBe(true);
    expect(localStorage.getItem("bainluck_grader_name")).toBeNull();
    await act(async () => { setNameValue(input1, "Devon"); });
    await act(async () => { resolveHeld?.(jsonResponse({ status: "ok" }, 200)); });
    await flush();
    expect(input1.disabled).toBe(true);
    expect(input1.value).toBe("Maya");
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Maya");
    expect(JSON.parse(String(mockFetch.mock.calls[0][2]?.body)).grader).toBe("Maya");
    expect(container.textContent).toContain("Saved: Left is better.");

    // 2) 80 ms 429 retry: input disabled during wait & after confirmation; both requests carry Maya
    resetLegacy();
    const rl = {
      ok: false,
      status: 429,
      headers: { get: () => "0.08" },
      clone: () => ({ json: async () => ({ retry_after: 0.08 }) }),
      text: async () => JSON.stringify({ detail: "busy", retry_after: 0.08 }),
      json: async () => ({ detail: "busy", retry_after: 0.08 }),
    } as unknown as Response;
    mockFetch.mockResolvedValueOnce(rl).mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));
    await remount();
    const input2 = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    await act(async () => { setNameValue(input2, "Maya"); });
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    expect(input2.disabled).toBe(true);
    await act(async () => { setNameValue(input2, "Devon"); });
    await act(async () => { await new Promise((r) => setTimeout(r, 140)); });
    await flush();
    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(String(mockFetch.mock.calls[0][2]?.body)).grader).toBe("Maya");
    expect(JSON.parse(String(mockFetch.mock.calls[1][2]?.body)).grader).toBe("Maya");
    expect(input2.value).toBe("Maya");
    expect(input2.disabled).toBe(true);
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Maya");

    // 3) Verified 409 "already picked": input disabled, visible value stays Maya, stored Maya
    resetLegacy();
    mockFetch.mockResolvedValueOnce(jsonResponse({ detail: "already picked" }, 409));
    await remount();
    const input3 = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    await act(async () => { setNameValue(input3, "Maya"); });
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(input3.disabled).toBe(true);
    expect(input3.value).toBe("Maya");
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Maya");
    expect(container.textContent).toContain("Already picked for this morning. The first pick stands.");

    // 4) 503 failure does NOT persist attempted name; typing Devon and remounting keeps name field visible
    resetLegacy();
    mockFetch.mockResolvedValueOnce(jsonResponse({ detail: "unavailable" }, 503));
    await remount();
    const input4 = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    await act(async () => { setNameValue(input4, "Maya"); });
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(localStorage.getItem("bainluck_grader_name")).toBeNull();
    expect(input4.disabled).toBe(false);
    await act(async () => { setNameValue(input4, "Devon"); });

    // Remount before resubmitting: input stays visible and X-Grader-Name is NOT stale Maya
    mockFetchJSON.mockReset();
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    await remount();
    const inputAfterRemount = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement | null;
    expect(inputAfterRemount).not.toBeNull();
    expect(mockFetchJSON.mock.calls[0]?.[2]).toBeUndefined();
    mockFetch.mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));
    await act(async () => { setNameValue(inputAfterRemount!, "Devon"); });
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(JSON.parse(String(mockFetch.mock.calls[1][2]?.body)).grader).toBe("Devon");
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Devon");

    // 5) Account mode control: name field stays hidden and sends empty grader
    mockAuth.mode = "account";
    mockAuth.secret = "token-owner";
    mockAuth.email = "maya@example.com";
    mockAuth.accessLevel = "owner";
    mockAuth.accountSessionId = 9;
    localStorage.clear();
    mockFetchJSON.mockReset();
    mockFetch.mockReset();
    mockFetchJSON.mockResolvedValue(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));
    await remount();
    expect(container.querySelector('input[placeholder="Your name"]')).toBeNull();
    await act(async () => { clickRadio(container, "No"); });
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(JSON.parse(String(mockFetch.mock.calls[0][2]?.body)).grader).toBe("");
  });

  it("keeps pre-existing unverified localStorage name visible and editable on upgrade and rechecks deck before attributing a changed name (Checker 7903125414, Coordinator 7903243713)", async () => {
    const setNameValue = (input: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };

    mockAuth.mode = "secret";
    mockAuth.secret = "legacy-secret";
    mockAuth.email = null;
    mockAuth.accessLevel = "token";
    localStorage.setItem("bainluck_grader_name", "Maya");

    mockFetchJSON.mockReset();
    mockFetch.mockReset();
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ already_picked: false }));
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    await act(async () => { root!.render(React.createElement(PairPage)); });
    await flush();

    // Input MUST stay visible and editable with the remembered name pre-filled
    const input = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement | null;
    expect(input).not.toBeNull();
    expect(input?.disabled).toBe(false);
    expect(input?.value).toBe("Maya");

    // Change name to Devon -> rechecks deck with X-Grader-Name: Devon BEFORE POSTing
    await act(async () => { setNameValue(input!, "Devon"); });
    await act(async () => { clickRadio(container, "No"); });
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ already_picked: false }));
    mockFetch.mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(mockFetchJSON).toHaveBeenCalledTimes(2);
    expect(mockFetchJSON.mock.calls[1]?.[2]).toEqual({ headers: { "X-Grader-Name": "Devon" } });
    expect(JSON.parse(String(mockFetch.mock.calls[0][2]?.body)).grader).toBe("Devon");
    expect(input?.disabled).toBe(true);
    expect(localStorage.getItem("bainluck_grader_name")).toBe("Devon");

    // Changed name whose recheck returns already_picked: true shows completion WITHOUT POSTing
    mockFetchJSON.mockReset();
    mockFetch.mockReset();
    localStorage.setItem("bainluck_grader_name", "Maya");
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ already_picked: false }));
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    await act(async () => { root!.render(React.createElement(PairPage)); });
    await flush();
    const inputB = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    expect(inputB.value).toBe("Maya");
    await act(async () => { setNameValue(inputB, "Devon"); });
    await act(async () => { clickRadio(container, "No"); });
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ already_picked: true }));
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();
    expect(mockFetch).toHaveBeenCalledTimes(0);
    expect(container.textContent).toContain("Already picked for this morning. The first pick stands.");
    expect(inputB.disabled).toBe(true);
  });

  it("binds changed-name recheck to displayed slate and pair so a moving latest/today link cannot lock the displayed slate (Checker 7903720297)", async () => {
    const setNameValue = (input: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };

    mockAuth.mode = "secret";
    mockAuth.secret = "legacy-secret";
    mockAuth.email = null;
    mockAuth.accessLevel = "token";
    localStorage.setItem("bainluck_grader_name", "Maya");

    mockFetchJSON.mockReset();
    mockFetch.mockReset();
    // Moving link initially serves slate-1 (no pick yet)
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ slate_id: "slate-1", pair: "a", already_picked: false }));
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    await act(async () => { root!.render(React.createElement(PairPage)); });
    await flush();

    const input = container.querySelector('input[placeholder="Your name"]') as HTMLInputElement;
    await act(async () => { setNameValue(input, "Devon"); });
    await act(async () => { clickRadio(container, "No"); });

    // Even if the recheck reply somehow returns a DIFFERENT slate with already_picked: true,
    // the recheck must request the fixed displayed slate AND refuse to lock slate-1.
    mockFetchJSON.mockResolvedValueOnce(makeDeck({ slate_id: "slate-2", pair: "a", already_picked: true }));
    mockFetch.mockResolvedValueOnce(jsonResponse({ status: "ok" }, 200));
    await act(async () => { clickButton(container, "Left is better"); });
    await flush();

    expect(mockFetchJSON.mock.calls[1]?.[0]).toContain("slate=slate-1");
    expect(mockFetchJSON.mock.calls[1]?.[0]).toContain("pair=a");
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(mockFetch.mock.calls[0][2]?.body))).toMatchObject({
      slate_id: "slate-1",
      pair: "a",
      grader: "Devon",
    });
    expect(container.textContent).toContain("Saved: Left is better.");
    expect(container.textContent).not.toContain("Already picked for this morning.");
  });
});
