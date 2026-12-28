/** @jest-environment jsdom */

/**
 * The way back from the friends and family page to the grading inbox. The round itself
 * says whose it is, so the link is the owner's alone and no friend's browser ever asks
 * an admin address to find out.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import GradePage from "@/app/grade/page";

let mockUser: { uid: string } | null = null;
let mockToken: string | null = null;
jest.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams("") }));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => ({ user: mockUser, isLoading: false }) }));
jest.mock("@/lib/firebase", () => ({
  BACKEND_AUTH_KEY: "bainluck_backendAuth",
  preloadFirebaseAuth: async () => undefined,
  getIdTokenAfterAuthReady: async () => mockToken,
}));

const card = (n: number) => ({
  market_id: n, title: `Made-up market ${n}`, kind: "yes_no", category: null, llm_sport_category: null, image_url: null, resolution_date: null,
  options: [{ id: "yes", label: "Yes" }, { id: "no", label: "No" }],
});
let owner: boolean;
let asked: string[];
let host: HTMLElement;
let root: Root;
const links = () => Array.from(host.querySelectorAll('nav[aria-label="Grading pages"] a'));
const settle = () => act(async () => { for (let i = 0; i < 8; i += 1) await Promise.resolve(); });
const signIn = (uid: string | null) => {
  mockUser = uid ? { uid } : null;
  mockToken = uid ? `token-of-${uid}` : null;
  window.localStorage.clear();
  if (uid) window.localStorage.setItem("bainluck_previouslySignedIn", "true");
};
async function open() {
  await act(async () => root.render(<GradePage />));
  await settle();
}

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.scrollTo = jest.fn();
});
beforeEach(() => {
  owner = true;
  asked = [];
  signIn("sam");
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    asked.push(new URL(String(input)).pathname);
    return { ok: true, status: 200, json: async () => ({
      owner, helper: false, streak: 0,
      round: { id: "round_1", number: 1, result: null, pairs: [{ id: "pair_1", a: card(1), b: card(2), answers: null, verdict: null }] },
    }) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

test("the owner is one tap from the grading inbox, above the round", async () => {
  await open();
  expect(links().map((a) => [a.textContent, a.getAttribute("href"), a.getAttribute("aria-current")])).toEqual([
    ["Grading inbox", "/grade/label", null],
    ["Friends & family", "/grade", "page"],
  ]);
  expect(host.innerHTML.indexOf("Grading inbox")).toBeLessThan(host.innerHTML.indexOf("Made-up market 1"));
  // The round was dealt once: the switch did not start it over.
  expect(asked).toEqual(["/api/auth/friends/round"]);
});

test("a friend sees the round and no sign of an inbox, and asks no admin address", async () => {
  owner = false;
  await open();
  expect(host.textContent).toContain("Made-up market 1");
  expect(links()).toEqual([]);
  expect(host.innerHTML).not.toMatch(/inbox|grade\/label/i);
  expect(asked).toEqual(["/api/auth/friends/round"]);
});

test("somebody signed out sees no link and nothing is asked", async () => {
  signIn(null);
  await open();
  expect(links()).toEqual([]);
  expect(asked).toEqual([]);
});

test("the link leaves with the owner", async () => {
  await open();
  expect(links()).toHaveLength(2);
  signIn(null);
  await open();
  expect(links()).toEqual([]);
  owner = false;
  signIn("maya");
  await open();
  expect(host.textContent).toContain("Made-up market 1");
  expect(links()).toEqual([]);
});
