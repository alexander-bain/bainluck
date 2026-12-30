/** @jest-environment jsdom */
/**
 * An admin screen that could not read something says so (#16556). These four drew
 * the failure as an answer: "0/0 … Critical", "Healthy, 0 new", "No signed-in
 * accounts found", and a red group under a green "Healthy".
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({ usePathname: () => "/admin", useSearchParams: () => new URLSearchParams() }));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/hooks/usePageTracking", () => ({ usePageTracking: jest.fn() }));
jest.mock("@/hooks/useScrollDepth", () => ({ useScrollDepth: jest.fn() }));
jest.mock("@/hooks/useEngagementTime", () => ({ useEngagementTime: jest.fn() }));
jest.mock("firebase/auth", () => ({ getAuth: () => ({ currentUser: null }) }));
const mockAuth = { secret: "s", mode: "secret", accessLevel: "owner", email: "owner@example.com", clearSecret: jest.fn() };
jest.mock("@/components/admin/AdminAuthProvider", () => ({ useAdminAuth: () => mockAuth }));

import AccessPage from "@/app/admin/access/page";
import BugReportsPage from "@/app/admin/bug-reports/page";
import GroupAccuracyView from "@/app/admin/_views/GroupAccuracyView";
import MatchingView from "@/app/admin/_views/MatchingView";
import PairsView from "@/app/admin/_views/PairsView";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let respond: (path: string) => { status: number; json: unknown };
let asked: string[] = [];
let host: HTMLDivElement;
let root: Root;
const text = () => host.textContent ?? "";
const settle = async (turns = 6) => {
  for (let i = 0; i < turns; i += 1) await act(async () => new Promise((r) => setTimeout(r, 0)));
};
const open = async (screen: React.ReactElement) => {
  await act(async () =>
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>{screen}</SWRConfig>,
    ),
  );
  await settle();
};

beforeEach(() => {
  asked = [];
  respond = () => ({ status: 500, json: { detail: "boom" } });
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const { pathname } = new URL(String(input));
    asked.push(pathname);
    const { status, json } = respond(pathname);
    return { ok: status < 400, status, json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

it("Matching: a failed request is an error, not zero of zero games", async () => {
  await open(<MatchingView />);
  expect(text()).toContain("Admin API error 500");
  expect(text()).toContain("Matured linkage, the headline number, could not be loaded.");
  expect(text()).not.toContain("0/0 Tier 1 events");
});

it("Bug Reports: a failed request is not a clean inbox, and can be tried again", async () => {
  await open(<BugReportsPage />);
  expect(text()).toContain("The reports could not be loaded.");
  expect(text()).not.toContain("Healthy");
  expect(text()).not.toContain("No bug reports");

  respond = () => ({ status: 200, json: { reports: [] } });
  const again = Array.from(host.querySelectorAll("button")).find((b) => b.textContent === "Try again");
  await act(async () => again?.click());
  await settle();
  expect(text()).toContain("No bug reports");
  expect(text()).not.toContain("could not be loaded");
});

it("Access: accounts that could not be read are not reported as nobody", async () => {
  await open(<AccessPage />);
  expect(text()).toContain("The accounts could not be loaded.");
  expect(text()).not.toContain("No signed-in accounts found.");
});

it("Accuracy by group: one red group is enough to lose the green badge", async () => {
  const group = (verdict: string) => ({
    source: "kalshi",
    league_category: "NBA",
    market_type: "winner",
    n: 500,
    independent_questions: 90,
    ece: 0.08,
    signed_error: 0.05,
    verdict,
  });
  const answer = (verdict: string) => () => ({
    status: 200,
    json: { rows: 1, cohorts: 1, sufficient: 1, by_ece: [group(verdict)], generated_at: Date.now() / 1000 },
  });
  respond = answer("RED miss");
  await open(<GroupAccuracyView />);
  expect(text()).toContain("Needs attention");
  expect(text()).not.toContain("Healthy");

  await act(async () => root.unmount());
  root = createRoot(host);
  respond = answer("GREEN ok");
  await open(<GroupAccuracyView />);
  expect(text()).toContain("Healthy");
});

it("A or B: asks for one pair and waits, instead of asking without end", async () => {
  respond = (path) => (path.includes("pair") ? { status: 404, json: {} } : { status: 500, json: {} });
  await open(<PairsView />);
  const settled = asked.length;
  await settle(20);
  expect(asked.length).toBe(settled);
  expect(settled).toBeLessThan(6);
});
