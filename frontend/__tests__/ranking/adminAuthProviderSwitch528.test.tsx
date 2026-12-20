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
  BACKEND_AUTH_KEY: "bainluck_backend_auth",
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
    mockAdminFetchJSON.mockResolvedValueOnce({
      authorized: true,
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
    await act(async () => {
      window.dispatchEvent(new Event("focus"));
    });
    await flush();
    expect(mockGetIdToken).not.toHaveBeenCalled();
    expect(container.querySelector("[data-testid='child-auth']")).toBeNull();

    // Once Devon's whoami resolves, only Devon's session mounts.
    await act(async () => {
      resolveWhoamiB?.({
        authorized: true,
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
        mockAdminFetchJSON.mockImplementation(async (url: string) => {
          if (url === "/api/admin/access-levels/me") {
            return { authorized: true, email: "maya@example.com", access_level: "owner", display_name: "Maya" };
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
          mockAdminFetchJSON.mockImplementation(async (url: string) => {
            if (url === "/api/admin/access-levels/me") {
              return { authorized: true, email: "devon@example.com", access_level: "owner", display_name: "Devon" };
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
});
