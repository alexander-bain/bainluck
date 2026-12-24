/**
 * @jest-environment jsdom
 *
 * #12029: one signed-in person is one person in analytics. The iPhone app names a
 * reader by the number of their account; the website named them by the Firebase uid.
 *
 * The analytics rail below is the real one (`lib/analytics/core`), so the tests see
 * what Google would get, and what the consent gate holds back.
 */

import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { initializeAnalytics, updateConsent } from "@/lib/analytics/core";

type Reader = { uid: string; email: string | null; displayName: string | null; photoURL: string | null };
const reader = (uid: string): Reader => ({ uid, email: null, displayName: null, photoURL: null });

let mockUser: Reader | null = null;
let mockConsent: "all" | "analytics" | "none" | null = null;
const mockGetToken = jest.fn(async () => "token-1");

jest.mock("@/lib/analytics/config", () => {
  process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID = "G-MADEUP";
  return jest.requireActual("@/lib/analytics/config");
});
jest.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: mockUser,
    isLoading: false,
    isAuthenticated: !!mockUser,
    isAuthAvailable: true,
    authError: null,
    signInWithGoogle: async () => {},
    signInWithApple: async () => {},
    signOut: async () => {},
    getToken: mockGetToken,
  }),
}));
jest.mock("@/components/Analytics/AnalyticsProvider", () => {
  const core = jest.requireActual("@/lib/analytics/core");
  return {
    useAnalyticsContext: () => ({
      consent: mockConsent,
      track: core.trackEvent,
      setProperties: core.setUserProperties,
      // As in AnalyticsProvider.
      setUser: (id: string | undefined) => {
        core.setUserId(id);
        core.setUserProperties({ login_status: id ? "logged_in" : "anonymous" });
      },
    }),
  };
});

import { AuthProvider } from "@/components/AuthProvider";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const FRONTEND_ROOT = path.join(__dirname, "..");
const gtag = jest.fn();
let root: Root;
let answers: Array<{ status: number; body?: unknown }>;
let asked: Array<{ url: string; auth: string | undefined }>;

const accountIds = () =>
  gtag.mock.calls
    .filter(([command, , params]) => command === "config" && params && "user_id" in params)
    .map(([, , params]) => params.user_id);

async function show() {
  await act(async () => {
    root.render(<AuthProvider><p>page</p></AuthProvider>);
  });
}

async function newPage() {
  if (root) await act(async () => root.unmount());
  root = createRoot(document.createElement("div"));
}

beforeEach(async () => {
  jest.useFakeTimers();
  localStorage.clear();
  gtag.mockClear();
  mockGetToken.mockClear();
  (window as unknown as { gtag: unknown }).gtag = gtag;
  (window as unknown as { dataLayer: unknown[] }).dataLayer = [];
  asked = [];
  answers = [{ status: 200, body: { id: 4021 } }];
  global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
    asked.push({ url: String(url), auth: (init?.headers as Record<string, string> | undefined)?.Authorization });
    const answer = answers.length > 1 ? answers.shift()! : answers[0];
    return { ok: answer.status === 200, status: answer.status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
  mockUser = reader("firebase-uid-a");
  mockConsent = "all";
  initializeAnalytics();
  updateConsent("none"); // drops the last test's reader
  updateConsent("all");
  gtag.mockClear();
  await newPage();
});

afterEach(async () => {
  await act(async () => root.unmount());
  jest.useRealTimers();
});

describe("#12029: the website names a reader as the iPhone app does", () => {
  it("sends the number of the account and never the Firebase uid", async () => {
    await show();
    expect(accountIds()).toEqual(["4021"]);
    expect(asked).toEqual([{ url: expect.stringMatching(/\/api\/auth\/me$/), auth: "Bearer token-1" }]);
    expect(JSON.stringify(gtag.mock.calls)).not.toContain("firebase-uid-a");
  });

  it("asks the server once: the next page already knows the number", async () => {
    await show();
    await newPage();
    await show();
    expect(asked).toHaveLength(1);
    expect(accountIds()).toEqual(["4021", "4021"]);
  });

  it("asks nothing and sends nothing without consent, and sends the number after a later yes", async () => {
    for (const level of [null, "none"] as const) {
      mockConsent = level;
      updateConsent("none");
      await show();
    }
    expect(asked).toHaveLength(0);
    expect(accountIds()).toEqual([]);

    mockConsent = "analytics";
    updateConsent("analytics");
    await show();
    expect(accountIds()).toEqual(["4021"]);
  });

  it("asks nothing when the no comes while the sign-in token is still on its way", async () => {
    let giveToken: (token: string) => void = () => {};
    mockGetToken.mockImplementationOnce(() => new Promise<string>((resolve) => { giveToken = resolve; }));
    await show();
    mockConsent = "none";
    updateConsent("none");
    await show();
    await act(async () => {
      giveToken("token-1");
      await jest.advanceTimersByTimeAsync(30_000);
    });
    expect(mockGetToken).toHaveBeenCalledTimes(1);
    expect(asked).toHaveLength(0);
    expect(accountIds().filter(Boolean)).toEqual([]);
    expect(localStorage.getItem("bainluck_accountId")).toBeNull();
  });

  it("forgets the kept number at a later no, at once and without a reload", async () => {
    await show();
    expect(localStorage.getItem("bainluck_accountId")).toContain("4021");
    mockConsent = "none";
    updateConsent("none");
    await show();
    expect(localStorage.getItem("bainluck_accountId")).toBeNull();
    await newPage();
    await show();
    expect(localStorage.getItem("bainluck_accountId")).toBeNull();
    expect(asked).toHaveLength(1);
  });

  it("keeps the number while a page has not read the choice yet", async () => {
    await show();
    await newPage();
    mockConsent = null;
    await show();
    expect(localStorage.getItem("bainluck_accountId")).toContain("4021");
    mockConsent = "all";
    await show();
    expect(asked).toHaveLength(1);
  });

  it("sends no id at all while the server does not know the account yet, then the number", async () => {
    answers = [{ status: 401 }, { status: 200, body: { id: 77 } }];
    await show();
    expect(accountIds()).toEqual([]);
    expect(gtag).toHaveBeenCalledWith("set", "user_properties", { login_status: "logged_in" });
    await act(async () => {
      await jest.advanceTimersByTimeAsync(2_000);
    });
    expect(accountIds()).toEqual(["77"]);
  });

  it("never uses one reader's number for the next one on the same device", async () => {
    await show();
    answers = [{ status: 200, body: { id: 5555 } }];
    mockUser = reader("firebase-uid-b");
    await show();
    expect(accountIds()).toEqual(["4021", null, "5555"]);

    mockUser = null;
    await show();
    expect(accountIds().at(-1)).toBeNull();
    expect(localStorage.getItem("bainluck_accountId")).toBeNull();
  });
});

describe("#12029: no other place hands the Firebase uid to analytics", () => {
  it("finds no call that names a reader to analytics by uid", () => {
    const walk = (dir: string): string[] =>
      fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) return walk(full);
        return /\.tsx?$/.test(entry.name) ? [full] : [];
      });
    const offenders = ["app", "components", "hooks", "lib"]
      .flatMap((dir) => walk(path.join(FRONTEND_ROOT, dir)))
      .filter((file) => {
        const source = fs.readFileSync(file, "utf8");
        return /(?:analytics\.setUser|setUserId)\([^)]*uid\b/i.test(source) || /user_id:\s*[\w.?]*\buid\b/.test(source);
      })
      .map((file) => path.relative(FRONTEND_ROOT, file));
    expect(offenders).toEqual([]);
  });
});
