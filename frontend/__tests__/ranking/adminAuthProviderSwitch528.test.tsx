/** @jest-environment jsdom */
/**
 * Call 528 (Checker 7891801282): pending account switch immediately unmounts
 * Account A's form and tears down focus/online refresh listeners so a focus
 * event while Account B's whoami is in flight never refreshes A with B's token.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import PairPage from "@/app/grade/pair/page";
import AdminAuthProvider, { useAdminAuth } from "@/components/admin/AdminAuthProvider";

(globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;

let mockUser: { uid: string; email: string } | null = {
  uid: "uid-maya",
  email: "maya@example.com",
};
const mockGetIdTokenAfterAuthReady = jest.fn<Promise<string | null>, []>();
const mockGetIdToken = jest.fn<Promise<string>, []>();
const mockAdminFetchJSON = jest.fn<Promise<unknown>, [string, string]>();
const mockAdminFetch = jest.fn<Promise<Response>, [string, string, RequestInit?]>();

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: mockUser }),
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
jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  getIdTokenAfterAuthReady: () => mockGetIdTokenAfterAuthReady(),
  getIdToken: () => mockGetIdToken(),
}));
jest.mock("@/lib/adminFetch", () => ({
  adminFetchJSON: (url: string, token: string) => mockAdminFetchJSON(url, token),
  adminFetch: (url: string, token: string, init?: RequestInit) => mockAdminFetch(url, token, init),
}));
jest.mock("@/components/admin/AdminSecretPrompt", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "secret-prompt" }, "prompt"),
}));
jest.mock("@/components/admin/LabelAccessGate", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "label-gate" }, "gate"),
}));

function ChildProbe() {
  const auth = useAdminAuth();
  return React.createElement(
    "div",
    { "data-testid": "child-auth", "data-secret": auth.secret, "data-email": auth.email ?? "" },
    `${auth.email}:${auth.secret}`,
  );
}

async function flush() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("Call 528: AdminAuthProvider pending account switch & focus refresh guard", () => {
  let container: HTMLDivElement;
  let root: Root | null;

  beforeEach(() => {
    jest.clearAllMocks();
    mockUser = { uid: "uid-maya", email: "maya@example.com" };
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

  it("unmounts Account A immediately on uid switch and blocks focus refresh during pending whoami", async () => {
    let resolveWhoamiB: ((val: unknown) => void) | null = null;
    mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
    mockGetIdToken.mockResolvedValue("tok-maya");
    mockAdminFetchJSON.mockResolvedValueOnce({
      authorized: true,
      user_id: 101,
      email: "maya@example.com",
      access_level: "owner",
      display_name: "Maya",
    });

    await act(async () => {
      root?.render(
        <AdminAuthProvider allowSecretFallback={false} minLevel="owner">
          <ChildProbe />
        </AdminAuthProvider>,
      );
    });
    await flush();

    const childA = container.querySelector("[data-testid='child-auth']");
    expect(childA).not.toBeNull();
    expect(childA?.getAttribute("data-secret")).toBe("tok-maya");
    expect(childA?.getAttribute("data-email")).toBe("maya@example.com");

    // Switch browser user to Devon while Devon's whoami hangs in flight.
    mockUser = { uid: "uid-devon", email: "devon@example.com" };
    mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
    mockAdminFetchJSON.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveWhoamiB = resolve;
        }),
    );
    mockGetIdToken.mockResolvedValue("tok-devon-focus");

    await act(async () => {
      root?.render(
        <AdminAuthProvider allowSecretFallback={false} minLevel="owner">
          <ChildProbe />
        </AdminAuthProvider>,
      );
    });

    // Account A's form MUST already be unmounted while Devon's whoami is pending.
    expect(container.querySelector("[data-testid='child-auth']")).toBeNull();
    expect(container.textContent).toContain("Checking account...");

    // A focus event during the pending switch must NOT refresh Account A with Devon's token.
    mockGetIdToken.mockClear();
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockGetIdToken).not.toHaveBeenCalled();
    expect(container.querySelector("[data-testid='child-auth']")).toBeNull();

    // Once Devon's whoami resolves, only Devon's session mounts.
    mockGetIdToken.mockResolvedValue("tok-devon");
    await act(async () => {
      resolveWhoamiB?.({
        authorized: true,
        user_id: 202,
        email: "devon@example.com",
        access_level: "owner",
        display_name: "Devon",
      });
    });
    await flush();
    const childB = container.querySelector("[data-testid='child-auth']");
    expect(childB).not.toBeNull();
    expect(childB?.getAttribute("data-secret")).toBe("tok-devon");
    expect(childB?.getAttribute("data-email")).toBe("devon@example.com");
  });

  it("cancels PairPage 429 retry when real AdminAuthProvider unmounts A on switch, pending switch, or sign-out (Checker 7892223923)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });

    try {
      for (const mode of ["completed-switch", "pending-switch", "sign-out"] as const) {
        mockAdminFetch.mockReset();
        mockAdminFetchJSON.mockReset();
        mockGetIdTokenAfterAuthReady.mockReset();
        mockUser = { uid: "uid-maya", email: "maya@example.com" };
        window.history.replaceState({}, "", "/grade/pair");

        const deck = {
          slate_id: "call528-slate-01",
          pair: "p3",
          captured_at: new Date().toISOString(),
          left: [{ card: { id: "l1" } }],
          right: [{ card: { id: "r1" } }],
          already_picked: false,
        };
        const rateLimitRes = {
          ok: false,
          status: 429,
          headers: { get: () => "0.1" },
          clone: () => ({ json: async () => ({ retry_after: 0.1 }) }),
          text: async () => JSON.stringify({ detail: "busy", retry_after: 0.1 }),
          json: async () => ({ detail: "busy", retry_after: 0.1 }),
        } as unknown as Response;

        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
        mockGetIdToken.mockResolvedValue("tok-maya");
        mockAdminFetchJSON.mockImplementation(async (url: string) => {
          if (url === "/api/admin/access-levels/me") {
            return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner", display_name: "Maya" };
          }
          if (url.startsWith("/api/admin/ranking/pair")) return deck;
          throw new Error(`Unexpected url: ${url}`);
        });
        mockAdminFetch.mockResolvedValue(rateLimitRes);

        await act(async () => {
          root?.render(<PairPage />);
        });
        await flush();

        const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
        const noInput = noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null;
        await act(async () => {
          noInput?.click();
        });
        const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          b.textContent?.includes("Left is better"),
        );
        await act(async () => {
          leftBtn?.click();
        });
        expect(mockAdminFetch).toHaveBeenCalledTimes(1);
        expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya");

        if (mode === "sign-out") {
          mockUser = null;
          mockGetIdTokenAfterAuthReady.mockResolvedValueOnce(null);
        } else if (mode === "pending-switch") {
          mockUser = { uid: "uid-devon", email: "devon@example.com" };
          mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
          mockAdminFetchJSON.mockImplementationOnce(() => new Promise(() => {}));
        } else {
          mockUser = { uid: "uid-devon", email: "devon@example.com" };
          mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
          mockGetIdToken.mockResolvedValue("tok-devon");
          mockAdminFetchJSON.mockImplementation(async (url: string) => {
            if (url === "/api/admin/access-levels/me") {
              return { authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner", display_name: "Devon" };
            }
            if (url.startsWith("/api/admin/ranking/pair")) return deck;
            throw new Error(`Unexpected url: ${url}`);
          });
        }

        await act(async () => {
          root?.render(<PairPage />);
        });
        await flush();

        await act(async () => {
          await new Promise((r) => setTimeout(r, 220));
        });
        await flush();

        // Zero retries may fire after unmount in any of the three cases.
        expect(mockAdminFetch).toHaveBeenCalledTimes(1);
      }
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("cross-tab BACKEND_AUTH_KEY storage switch unmounts A, cancels 429 retry, and re-probes B (Checker 7892596442)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });
    try {
      mockAdminFetch.mockReset();
      mockAdminFetchJSON.mockReset();
      mockGetIdTokenAfterAuthReady.mockReset();
      mockGetIdToken.mockReset();
      mockUser = { uid: "uid-maya", email: "maya@example.com" };
      window.history.replaceState({}, "", "/grade/pair");

      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.1" },
        clone: () => ({ json: async () => ({ retry_after: 0.1 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.1 }),
        json: async () => ({ detail: "busy", retry_after: 0.1 }),
      } as unknown as Response;

      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
      mockGetIdToken.mockResolvedValue("tok-maya");
      mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
        if (url === "/api/admin/access-levels/me") {
          return tok === "tok-devon"
            ? { authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" }
            : { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
        }
        if (url.startsWith("/api/admin/ranking/pair")) return deck;
        throw new Error(`Unexpected url: ${url}`);
      });
      mockAdminFetch.mockResolvedValue(rateLimitRes);

      await act(async () => {
        root?.render(<PairPage />);
      });
      await flush();

      const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
      await act(async () => {
        (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
      });
      const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Left is better"),
      );
      await act(async () => {
        leftBtn?.click();
      });
      expect(mockAdminFetch).toHaveBeenCalledTimes(1);
      expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya");

      // Tab 2 switches backend fallback session to Devon and fires storage + focus.
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
      mockGetIdToken.mockResolvedValue("tok-devon");
      await act(async () => {
        window.dispatchEvent(new StorageEvent("storage", { key: "bainluck_backendAuth" }));
        window.dispatchEvent(new Event("focus"));
      });
      await flush();

      await act(async () => {
        await new Promise((r) => setTimeout(r, 220));
      });
      await flush();

      // Zero retries or direct picks attributed to Devon from A's form; fresh blank exposure radio.
      expect(mockAdminFetch).toHaveBeenCalledTimes(1);
      const radios = Array.from(container.querySelectorAll("input[name='opened']")) as HTMLInputElement[];
      expect(radios.every((r) => !r.checked)).toBe(true);
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("focus refresh with another account's token (no storage event) refuses swap and re-probes; same user_id allows retry (Checker 7892596442)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });
    try {
      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.1" },
        clone: () => ({ json: async () => ({ retry_after: 0.1 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.1 }),
        json: async () => ({ detail: "busy", retry_after: 0.1 }),
      } as unknown as Response;

      // Case A: focus returns Devon's token (user_id 202 != 101) WITHOUT storage event.
      mockAdminFetch.mockReset();
      mockAdminFetchJSON.mockReset();
      mockGetIdTokenAfterAuthReady.mockReset();
      mockGetIdToken.mockReset();
      mockUser = { uid: "uid-maya", email: "maya@example.com" };
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
      mockGetIdToken.mockResolvedValue("tok-maya");
      mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
        if (url === "/api/admin/access-levels/me") {
          return tok === "tok-devon"
            ? { authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" }
            : { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
        }
        if (url.startsWith("/api/admin/ranking/pair")) return deck;
        throw new Error(`Unexpected url: ${url}`);
      });
      mockAdminFetch.mockResolvedValue(rateLimitRes);

      await act(async () => {
        root?.render(<PairPage />);
      });
      await flush();

      const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
      await act(async () => {
        (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
      });
      const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Left is better"),
      );
      await act(async () => {
        leftBtn?.click();
      });
      expect(mockAdminFetch).toHaveBeenCalledTimes(1);

      // Focus returns Devon's token (no storage event fired).
      mockGetIdToken.mockResolvedValueOnce("tok-devon");
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
      await act(async () => {
        window.dispatchEvent(new Event("focus"));
      });
      await flush();
      await act(async () => {
        await new Promise((r) => setTimeout(r, 220));
      });
      await flush();

      // Zero retries fired under Devon; fresh blank exposure radio after re-probe.
      expect(mockAdminFetch).toHaveBeenCalledTimes(1);
      expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya");
      const radiosAfterSwap = Array.from(container.querySelectorAll("input[name='opened']")) as HTMLInputElement[];
      expect(radiosAfterSwap.every((r) => !r.checked)).toBe(true);

      // Case B: same-account rotation (user_id 101 === 101) keeps form and retries with rotated token.
      mockAdminFetch.mockReset();
      mockAdminFetchJSON.mockReset();
      mockGetIdTokenAfterAuthReady.mockReset();
      mockGetIdToken.mockReset();
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
      mockGetIdToken.mockResolvedValue("tok-maya-1");
      mockAdminFetchJSON.mockImplementation(async (url: string) => {
        if (url === "/api/admin/access-levels/me") {
          return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
        }
        if (url.startsWith("/api/admin/ranking/pair")) return deck;
        throw new Error(`Unexpected url: ${url}`);
      });
      mockAdminFetch
        .mockResolvedValueOnce(rateLimitRes)
        .mockResolvedValueOnce({
          ok: true,
          status: 200,
          text: async () => JSON.stringify({ status: "ok" }),
          json: async () => ({ status: "ok" }),
        } as Response);

      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      await act(async () => {
        root?.render(<PairPage />);
      });
      await flush();

      const yesLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "Yes");
      await act(async () => {
        (yesLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
      });
      const leftBtn2 = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Left is better"),
      );
      await act(async () => {
        leftBtn2?.click();
      });
      expect(mockAdminFetch).toHaveBeenCalledTimes(1);
      mockGetIdToken.mockResolvedValueOnce("tok-maya-2");
      await act(async () => {
        window.dispatchEvent(new Event("focus"));
      });
      await flush();
      await act(async () => {
        await new Promise((r) => setTimeout(r, 220));
      });
      await flush();

      expect(mockAdminFetch).toHaveBeenCalledTimes(2);
      expect(mockAdminFetch.mock.calls[1][1]).toBe("tok-maya-2");
      expect(container.textContent).toContain("Saved: Left is better.");
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("switch-back or sign-out while B's whoami is in flight discards B cleanly (Checker 7893116766)", async () => {
    for (const scenario of ["switch-back-to-a", "sign-out"] as const) {
      mockAdminFetchJSON.mockReset();
      mockGetIdTokenAfterAuthReady.mockReset();
      mockGetIdToken.mockReset();
      mockUser = { uid: "uid-maya", email: "maya@example.com" };

      let resolvePendingB: ((val: unknown) => void) | null = null;
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
      mockGetIdToken.mockResolvedValue("tok-maya");
      mockAdminFetchJSON.mockResolvedValueOnce({
        authorized: true,
        user_id: 101,
        email: "maya@example.com",
        access_level: "owner",
      });

      await act(async () => {
        root?.render(
          <AdminAuthProvider allowSecretFallback={false} minLevel="owner">
            <ChildProbe />
          </AdminAuthProvider>,
        );
      });
      await flush();
      expect(container.querySelector("[data-testid='child-auth']")?.getAttribute("data-secret")).toBe("tok-maya");

      // Step 1: Tab 2 switches A -> B, B's whoami hangs in flight (checking === true).
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-devon");
      mockGetIdToken.mockResolvedValue("tok-devon");
      mockAdminFetchJSON.mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolvePendingB = resolve;
          }),
      );
      await act(async () => {
        window.dispatchEvent(new StorageEvent("storage", { key: "bainluck_backendAuth" }));
      });
      await flush();
      expect(container.querySelector("[data-testid='child-auth']")).toBeNull();
      expect(container.textContent).toContain("Checking account...");

      // Step 2: While B's whoami is still hanging, Tab 2 switches back to A OR clears sign-in.
      if (scenario === "switch-back-to-a") {
        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya");
        mockGetIdToken.mockResolvedValue("tok-maya");
        mockAdminFetchJSON.mockResolvedValueOnce({
          authorized: true,
          user_id: 101,
          email: "maya@example.com",
          access_level: "owner",
        });
      } else {
        mockUser = null;
        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce(null);
        mockGetIdToken.mockResolvedValue(null as unknown as string);
      }
      await act(async () => {
        window.dispatchEvent(new StorageEvent("storage", { key: scenario === "sign-out" ? null : "bainluck_backendAuth" }));
      });
      await flush();

      // Step 3: Release B's stale whoami — it MUST be discarded.
      await act(async () => {
        resolvePendingB?.({
          authorized: true,
          user_id: 202,
          email: "devon@example.com",
          access_level: "owner",
        });
      });
      await flush();

      const child = container.querySelector("[data-testid='child-auth']");
      if (scenario === "switch-back-to-a") {
        expect(child).not.toBeNull();
        expect(child?.getAttribute("data-secret")).toBe("tok-maya");
        expect(child?.getAttribute("data-email")).toBe("maya@example.com");
      } else {
        expect(child).toBeNull();
        expect(container.querySelector("[data-testid='label-gate']")).not.toBeNull();
      }
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
    }
  });

  it("overlapping focus (same-account A2) and online (account B) refreshes keep B in both reply orders (Checker 7893501574)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });

    try {
      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.18" },
        clone: () => ({ json: async () => ({ retry_after: 0.18 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.18 }),
        json: async () => ({ detail: "busy", retry_after: 0.18 }),
      } as unknown as Response;

      for (const order of ["a2-first", "b-first"] as const) {
        for (const withPendingRetry of [false, true] as const) {
          mockAdminFetch.mockReset();
          mockAdminFetchJSON.mockReset();
          mockGetIdTokenAfterAuthReady.mockReset();
          mockGetIdToken.mockReset();
          mockUser = { uid: "uid-maya", email: "maya@example.com" };
          window.history.replaceState({}, "", "/grade/pair");

          let resolveA2: ((val: unknown) => void) | null = null;
          let resolveB: ((val: unknown) => void) | null = null;
          let resolveReprobeB: ((val: unknown) => void) | null = null;

          mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
          mockGetIdToken.mockResolvedValue("tok-maya-1");
          mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
            if (url === "/api/admin/access-levels/me") {
              if (tok === "tok-maya-1") {
                return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
              }
              if (tok === "tok-maya-2") {
                return new Promise((resolve) => {
                  resolveA2 = resolve;
                });
              }
              if (tok === "tok-devon") {
                if (!resolveB) {
                  return new Promise((resolve) => {
                    resolveB = resolve;
                  });
                }
                if (resolveReprobeB) {
                  return resolveReprobeB;
                }
                return { authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" };
              }
            }
            if (url.startsWith("/api/admin/ranking/pair")) return deck;
            throw new Error(`Unexpected url: ${url} (tok=${tok})`);
          });
          mockAdminFetch.mockResolvedValue(rateLimitRes);

          await act(async () => {
            root?.unmount();
          });
          root = createRoot(container);
          await act(async () => {
            root?.render(<PairPage />);
          });
          await flush();

          const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
          await act(async () => {
            (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
          });

          if (withPendingRetry) {
            const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
              b.textContent?.includes("Left is better"),
            );
            await act(async () => {
              leftBtn?.click();
            });
            expect(mockAdminFetch).toHaveBeenCalledTimes(1);
            expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya-1");
          }

          // Start focus refresh returning same-account A2 (whoami held).
          mockGetIdToken.mockResolvedValueOnce("tok-maya-2");
          await act(async () => {
            window.dispatchEvent(new Event("focus"));
          });
          await flush();
          expect(resolveA2).not.toBeNull();

          // Start overlapping online refresh returning account B (whoami held).
          mockGetIdToken.mockResolvedValue("tok-devon");
          mockGetIdTokenAfterAuthReady.mockResolvedValue("tok-devon");
          await act(async () => {
            window.dispatchEvent(new Event("online"));
          });
          await flush();
          expect(resolveB).not.toBeNull();

          if (order === "a2-first") {
            await act(async () => {
              resolveA2?.({ authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" });
            });
            await flush();
            await act(async () => {
              resolveB?.({ authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" });
            });
          } else {
            await act(async () => {
              resolveB?.({ authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" });
            });
            await flush();
            await act(async () => {
              resolveA2?.({ authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" });
            });
          }
          await flush();

          if (withPendingRetry) {
            await act(async () => {
              await new Promise((r) => setTimeout(r, 260));
            });
            await flush();
            // A's pending 429 retry must NEVER fire after B supersedes.
            expect(mockAdminFetch).toHaveBeenCalledTimes(1);
          } else {
            // Re-probed B renders a fresh blank form; picking sends as B, never A.
            const radiosAfter = Array.from(container.querySelectorAll("input[name='opened']")) as HTMLInputElement[];
            expect(radiosAfter.every((r) => !r.checked)).toBe(true);
            const yesLabelB = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "Yes");
            await act(async () => {
              (yesLabelB?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
            });
            const leftBtnB = Array.from(container.querySelectorAll("button")).find((b) =>
              b.textContent?.includes("Left is better"),
            );
            mockAdminFetch.mockResolvedValueOnce({
              ok: true,
              status: 200,
              text: async () => JSON.stringify({ status: "ok" }),
              json: async () => ({ status: "ok" }),
            } as Response);
            await act(async () => {
              leftBtnB?.click();
            });
            await flush();
            expect(mockAdminFetch).toHaveBeenCalledTimes(1);
            expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-devon");
          }
          resolveReprobeB = null;
        }
      }
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("when focus and online both observe a switch to B, the first B reply immediately unmounts A and cancels retries (Checker 7893968229)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });

    try {
      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.18" },
        clone: () => ({ json: async () => ({ retry_after: 0.18 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.18 }),
        json: async () => ({ detail: "busy", retry_after: 0.18 }),
      } as unknown as Response;

      for (const withPendingRetry of [false, true] as const) {
        mockAdminFetch.mockReset();
        mockAdminFetchJSON.mockReset();
        mockGetIdTokenAfterAuthReady.mockReset();
        mockGetIdToken.mockReset();
        mockUser = { uid: "uid-maya", email: "maya@example.com" };
        window.history.replaceState({}, "", "/grade/pair");

        const resolveBList: Array<(val: unknown) => void> = [];
        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
        mockGetIdToken.mockResolvedValue("tok-maya-1");
        mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
          if (url === "/api/admin/access-levels/me") {
            if (tok === "tok-maya-1") {
              return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
            }
            if (tok === "tok-devon") {
              return new Promise((resolve) => {
                resolveBList.push(resolve);
              });
            }
          }
          if (url.startsWith("/api/admin/ranking/pair")) return deck;
          throw new Error(`Unexpected url: ${url} (tok=${tok})`);
        });
        mockAdminFetch.mockResolvedValue(rateLimitRes);

        await act(async () => {
          root?.unmount();
        });
        root = createRoot(container);
        await act(async () => {
          root?.render(<PairPage />);
        });
        await flush();

        const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
        await act(async () => {
          (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
        });

        if (withPendingRetry) {
          const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
            b.textContent?.includes("Left is better"),
          );
          await act(async () => {
            leftBtn?.click();
          });
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
          expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya-1");
        }

        // Both focus AND online observe the switch to B; both whoami calls are held.
        mockGetIdToken.mockResolvedValue("tok-devon");
        mockGetIdTokenAfterAuthReady.mockResolvedValue("tok-devon");
        await act(async () => {
          window.dispatchEvent(new Event("focus"));
        });
        await flush();
        await act(async () => {
          window.dispatchEvent(new Event("online"));
        });
        await flush();
        expect(resolveBList).toHaveLength(2);

        // Release ONLY the FIRST B reply while the second B reply stays pending.
        await act(async () => {
          resolveBList[0]?.({ authorized: true, user_id: 202, email: "devon@example.com", access_level: "owner" });
        });
        await flush();

        // A's form MUST already be unmounted / unavailable immediately (no stale A submit).
        const buttonsWhileSecondPending = Array.from(container.querySelectorAll("button"));
        expect(buttonsWhileSecondPending.some((b) => b.textContent?.includes("Left is better"))).toBe(false);

        if (withPendingRetry) {
          await act(async () => {
            await new Promise((r) => setTimeout(r, 260));
          });
          await flush();
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
        } else {
          expect(mockAdminFetch).not.toHaveBeenCalled();
        }
      }
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("freezes form and 429 retries while both focus and online whoami replies are pending, and requires status ok receipt (Coordinator 7894513347)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });

    try {
      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.1" },
        clone: () => ({ json: async () => ({ retry_after: 0.1 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.1 }),
        json: async () => ({ detail: "busy", retry_after: 0.1 }),
      } as unknown as Response;

      // Part 1: Both focus & online see changed credential B and stay pending -> direct clicks & retries stay frozen.
      for (const withPendingRetry of [false, true] as const) {
        mockAdminFetch.mockReset();
        mockAdminFetchJSON.mockReset();
        mockGetIdTokenAfterAuthReady.mockReset();
        mockGetIdToken.mockReset();
        mockUser = { uid: "uid-maya", email: "maya@example.com" };
        window.history.replaceState({}, "", "/grade/pair");

        const resolveBList: Array<(val: unknown) => void> = [];
        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
        mockGetIdToken.mockResolvedValue("tok-maya-1");
        mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
          if (url === "/api/admin/access-levels/me") {
            if (tok === "tok-maya-1") {
              return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
            }
            if (tok === "tok-devon") {
              return new Promise((resolve) => {
                resolveBList.push(resolve);
              });
            }
          }
          if (url.startsWith("/api/admin/ranking/pair")) return deck;
          throw new Error(`Unexpected url: ${url} (tok=${tok})`);
        });
        mockAdminFetch.mockResolvedValue(rateLimitRes);

        await act(async () => {
          root?.unmount();
        });
        root = createRoot(container);
        await act(async () => {
          root?.render(<PairPage />);
        });
        await flush();

        const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
        await act(async () => {
          (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
        });
        const leftBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          b.textContent?.includes("Left is better"),
        ) as HTMLButtonElement | undefined;

        if (withPendingRetry) {
          await act(async () => {
            leftBtn?.click();
          });
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
        }

        // Both focus & online observe changed credential B; leave BOTH replies pending.
        mockGetIdToken.mockResolvedValue("tok-devon");
        await act(async () => {
          window.dispatchEvent(new Event("focus"));
        });
        await flush();
        await act(async () => {
          window.dispatchEvent(new Event("online"));
        });
        await flush();
        expect(resolveBList).toHaveLength(2);

        if (withPendingRetry) {
          await act(async () => {
            await new Promise((r) => setTimeout(r, 360));
          });
          await flush();
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
        } else {
          expect(leftBtn?.disabled).toBe(true);
          await act(async () => {
            leftBtn?.click();
          });
          await flush();
          expect(mockAdminFetch).toHaveBeenCalledTimes(0);
        }
      }

      // Part 2: Non-ok / empty / detail / 204 receipts never show Saved and leave form recoverable.
      mockAdminFetch.mockReset();
      mockAdminFetchJSON.mockReset();
      mockGetIdTokenAfterAuthReady.mockReset();
      mockGetIdToken.mockReset();
      mockUser = { uid: "uid-maya", email: "maya@example.com" };
      window.history.replaceState({}, "", "/grade/pair");
      mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
      mockGetIdToken.mockResolvedValue("tok-maya-1");
      mockAdminFetchJSON.mockImplementation(async (url: string) => {
        if (url === "/api/admin/access-levels/me") {
          return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
        }
        if (url.startsWith("/api/admin/ranking/pair")) return deck;
        throw new Error(`Unexpected url: ${url}`);
      });

      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      await act(async () => {
        root?.render(<PairPage />);
      });
      await flush();

      const noLabel2 = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
      await act(async () => {
        (noLabel2?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
      });
      const leftBtn2 = () =>
        Array.from(container.querySelectorAll("button")).find((b) =>
          b.textContent?.includes("Left is better"),
        ) as HTMLButtonElement | undefined;

      const badResponses: Response[] = [
        { ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as Response,
        { ok: true, status: 200, json: async () => ({ status: "error" }), text: async () => '{"status":"error"}' } as Response,
        { ok: true, status: 200, json: async () => ({ status: "ok", detail: "bad" }), text: async () => '{"status":"ok","detail":"bad"}' } as Response,
        { ok: true, status: 204, json: async () => { throw new Error("empty"); }, text: async () => "" } as unknown as Response,
      ];
      for (const bad of badResponses) {
        mockAdminFetch.mockResolvedValueOnce(bad);
        await act(async () => {
          leftBtn2()?.click();
        });
        await flush();
        expect(container.textContent).not.toContain("Saved: Left is better.");
        expect(container.textContent).toContain("Could not verify your pick. Try again.");
      }

      mockAdminFetch.mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ status: "ok" }),
        text: async () => JSON.stringify({ status: "ok" }),
      } as Response);
      await act(async () => {
        leftBtn2()?.click();
      });
      await flush();
      expect(container.textContent).toContain("Saved: Left is better.");
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });

  it("returning to original credential during a same-account refresh restores direct picks and parked 429 retries (Checker 7894986946)", async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      value: (query: string) => ({
        matches: query.includes("min-width"),
        media: query,
        onchange: null,
        addListener: jest.fn(),
        removeListener: jest.fn(),
        addEventListener: jest.fn(),
        removeEventListener: jest.fn(),
        dispatchEvent: jest.fn(),
      }),
    });

    try {
      const deck = {
        slate_id: "call528-slate-01",
        pair: "p3",
        captured_at: new Date().toISOString(),
        left: [{ card: { id: "l1" } }],
        right: [{ card: { id: "r1" } }],
        already_picked: false,
      };
      const rateLimitRes = {
        ok: false,
        status: 429,
        headers: { get: () => "0.1" },
        clone: () => ({ json: async () => ({ retry_after: 0.1 }) }),
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.1 }),
        json: async () => ({ detail: "busy", retry_after: 0.1 }),
      } as unknown as Response;
      const okRes = {
        ok: true,
        status: 200,
        json: async () => ({ status: "ok" }),
        text: async () => JSON.stringify({ status: "ok" }),
      } as Response;

      for (const withPendingRetry of [false, true] as const) {
        mockAdminFetch.mockReset();
        mockAdminFetchJSON.mockReset();
        mockGetIdTokenAfterAuthReady.mockReset();
        mockGetIdToken.mockReset();
        mockUser = { uid: "uid-maya", email: "maya@example.com" };
        window.history.replaceState({}, "", "/grade/pair");

        let resolveA2: ((val: unknown) => void) | null = null;
        mockGetIdTokenAfterAuthReady.mockResolvedValueOnce("tok-maya-1");
        mockGetIdToken.mockResolvedValue("tok-maya-1");
        mockAdminFetchJSON.mockImplementation(async (url: string, tok: string) => {
          if (url === "/api/admin/access-levels/me") {
            if (tok === "tok-maya-1") {
              return { authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" };
            }
            if (tok === "tok-maya-2") {
              return new Promise((resolve) => {
                resolveA2 = resolve;
              });
            }
          }
          if (url.startsWith("/api/admin/ranking/pair")) return deck;
          throw new Error(`Unexpected url: ${url} (tok=${tok})`);
        });
        if (withPendingRetry) {
          mockAdminFetch.mockResolvedValueOnce(rateLimitRes).mockResolvedValueOnce(okRes);
        } else {
          mockAdminFetch.mockResolvedValueOnce(okRes);
        }

        await act(async () => {
          root?.unmount();
        });
        root = createRoot(container);
        await act(async () => {
          root?.render(<PairPage />);
        });
        await flush();

        const noLabel = Array.from(container.querySelectorAll("label")).find((l) => l.textContent?.trim() === "No");
        await act(async () => {
          (noLabel?.querySelector("input[type='radio']") as HTMLInputElement | null)?.click();
        });
        const leftBtn = () =>
          Array.from(container.querySelectorAll("button")).find((b) =>
            b.textContent?.includes("Left is better"),
          ) as HTMLButtonElement | undefined;

        if (withPendingRetry) {
          await act(async () => {
            leftBtn()?.click();
          });
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
        }

        // Step 1: focus observes changed same-account credential A2 (whoami held).
        mockGetIdToken.mockResolvedValueOnce("tok-maya-2");
        await act(async () => {
          window.dispatchEvent(new Event("focus"));
        });
        await flush();
        expect(resolveA2).not.toBeNull();

        // Step 2: online returns original credential A1.
        mockGetIdToken.mockResolvedValue("tok-maya-1");
        await act(async () => {
          window.dispatchEvent(new Event("online"));
        });
        await flush();

        if (withPendingRetry) {
          await act(async () => {
            await new Promise((r) => setTimeout(r, 175));
          });
          await flush();
        }

        // Step 3: resolve A2 to same authorized account, then focus again with A1.
        await act(async () => {
          resolveA2?.({ authorized: true, user_id: 101, email: "maya@example.com", access_level: "owner" });
        });
        await flush();
        await act(async () => {
          window.dispatchEvent(new Event("focus"));
        });
        await flush();

        if (withPendingRetry) {
          expect(mockAdminFetch).toHaveBeenCalledTimes(2);
          expect(mockAdminFetch.mock.calls[1][1]).toBe("tok-maya-1");
        } else {
          expect(leftBtn()?.disabled).toBe(false);
          await act(async () => {
            leftBtn()?.click();
          });
          await flush();
          expect(mockAdminFetch).toHaveBeenCalledTimes(1);
          expect(mockAdminFetch.mock.calls[0][1]).toBe("tok-maya-1");
        }
        expect(container.textContent).toContain("Saved: Left is better.");
      }
    } finally {
      Object.defineProperty(window, "matchMedia", { writable: true, value: origMatchMedia });
    }
  });
});
