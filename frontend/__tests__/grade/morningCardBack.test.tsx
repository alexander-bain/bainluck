/** @jest-environment jsdom */

/**
 * Back in "Morning card grade": look at the last card again, see the grade and the note, and
 * change them. The server below keeps every grade it gets and reads the newest one of a card,
 * as the real one does, so its tally shows whether anything is counted twice. Every card is
 * made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import GradePage from "@/app/grade/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";

const mockSearch = new URLSearchParams("morning=1");
const mockSession = { mode: "account", accessLevel: "owner", secret: "made-up", clearSecret: jest.fn() };
jest.mock("next/navigation", () => ({ useSearchParams: () => mockSearch }));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/components/DiscoverCard", () => ({
  __esModule: true,
  default: ({ groupedItem }: { groupedItem: { item: { name: string } } }) => <h2>{groupedItem.item.name}</h2>,
}));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/adminFetch", () => ({ ...jest.requireActual("@/lib/adminFetch"), adminFetch: jest.fn(), adminFetchJSON: jest.fn() }));

const names = ["Inlet City opens the harbor by spring", "A second ferry comes to Port Lark", "Moonberry wins best short film"];
const deck = () => ({
  switch_on: true, slate_id: "slate-1", surface: "discover", captured_at: new Date().toISOString(), ranker_version: "made-up", mode: "opening",
  items: names.map((name, i) => ({ position: i + 1, item_key: `card-${i + 1}`, title: name, probability: 0.6, card: { name } })),
});

/** Every grade the server was given, oldest first. */
let rows: Array<{ grader: string; item_key: string; grade: string; note: string | null }>;
let trouble: "lost" | "reply lost" | "refused" | "broken" | null;
let hold: (() => void) | null;
let host: HTMLElement;
let root: Root;

const newest = () => [...new Map(rows.map((row) => [`${row.grader} ${row.item_key}`, row])).values()];
const tally = () => [...new Set(rows.map((r) => r.grader))].map((grader) => ({ grader, kid: false, today: newest().filter((r) => r.grader === grader).length }));
const read = () => newest().map((r) => `${r.item_key} ${r.grade}${r.note ? `: ${r.note}` : ""}`).sort();
const reply = (status: number) => ({ ok: status < 400, status, headers: { get: () => null }, clone() { return this; }, json: async () => ({}), text: async () => "no" }) as unknown as Response;

const text = () => host.textContent ?? "";
const buttons = () => Array.from(host.querySelectorAll<HTMLButtonElement>("button"));
const button = (words: string) => {
  const found = buttons().find((b) => b.textContent?.startsWith(words));
  if (!found) throw new Error(`No button says ${words}`);
  return found;
};
const has = (words: string) => buttons().some((b) => b.textContent?.startsWith(words));
const settle = () => act(async () => { for (let i = 0; i < 10; i += 1) await Promise.resolve(); });
const tap = async (words: string) => { await act(async () => button(words).click()); await settle(); };
const field = (placeholder: string) => host.querySelector<HTMLInputElement>(`input[placeholder="${placeholder}"]`)!;
const type = (placeholder: string, words: string) => act(async () => {
  const input = field(placeholder);
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, words);
  input.dispatchEvent(new Event("input", { bubbles: true }));
});
const NOTE = "Note (optional)";
const line = () => host.querySelector('[data-testid="morning-last-grade"]')?.textContent ?? null;
const chosen = () => buttons().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.querySelector("span")?.textContent);
const card = () => host.querySelector("h2")?.textContent;

beforeAll(() => { (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
beforeEach(async () => {
  rows = [];
  trouble = null;
  hold = null;
  window.localStorage.clear();
  window.history.replaceState({}, "", "/grade?morning=1");
  jest.mocked(adminFetchJSON).mockReset().mockImplementation(async (path) => (String(path).includes("/grades?") ? { tally: tally() } : deck()));
  jest.mocked(adminFetch).mockReset().mockImplementation(async (path, _secret, init = {}) => {
    expect(path).toBe("/api/admin/ranking/grades");
    const plan = trouble;
    trouble = null;
    if (hold) await new Promise<void>((go) => { hold = go; });
    if (plan === "lost") throw new TypeError("Failed to fetch");
    if (plan === "refused") return reply(422);
    if (plan === "broken") return reply(503);
    rows.push(JSON.parse(String(init.body)));
    if (plan === "reply lost") throw new TypeError("Failed to fetch");
    return reply(200);
  });
  host = document.body.appendChild(document.createElement("main"));
  root = createRoot(host);
  await act(async () => root.render(<GradePage />));
  await settle();
  await type("Your name", "Sam");
  await tap("Start");
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  window.history.replaceState({}, "", "/");
});

test("goes back a card, shows its grade and note, and a change does not count it twice", async () => {
  expect(button("← Back").disabled).toBe(true);
  expect(has("Next →")).toBe(false);
  await tap("Interesting");
  await type(NOTE, "Nice picture");
  await tap("Neither");
  expect(field(NOTE).value).toBe("");
  await tap("← Back");
  expect(card()).toBe(names[1]);
  expect(text()).toContain("card 2 of 3");
  expect(line()).toBe("You chose Neither. Tap another to change it.");
  expect(chosen()).toEqual(["Neither"]);
  expect(field(NOTE).value).toBe("Nice picture");
  await tap("Shareable");
  expect(card()).toBe(names[2]);
  expect(line()).toBeNull();
  expect(chosen()).toEqual([]);
  expect(field(NOTE).value).toBe("");
  expect(text()).toContain("2 graded");
  expect(text()).toContain("Sam 2 today");
  expect(read()).toEqual(["card-1 interesting", "card-2 shareable: Nice picture"]);
  await tap("← Back");
  expect(chosen()).toEqual(["Shareable"]);
});

test("the same grade again, or Next, sends nothing", async () => {
  await tap("Interesting");
  await tap("Neither");
  await tap("← Back");
  await tap("← Back");
  expect(card()).toBe(names[0]);
  expect(button("← Back").disabled).toBe(true);
  await tap("Interesting");
  expect(card()).toBe(names[1]);
  await tap("Next →");
  expect(card()).toBe(names[2]);
  expect(has("Next →")).toBe(false);
  expect(rows).toHaveLength(2);
  expect(text()).toContain("2 graded");
});

test("a new note is kept by going on, or by the same grade", async () => {
  await tap("Interesting");
  await tap("← Back");
  await type(NOTE, "  On second look ");
  await tap("Next →");
  expect(card()).toBe(names[1]);
  expect(read()).toEqual(["card-1 interesting: On second look"]);
  await tap("← Back");
  await type(NOTE, "");
  await tap("Interesting");
  expect(read()).toEqual(["card-1 interesting"]);
  expect(text()).toContain("1 graded");
});

test("the last card can change from the end", async () => {
  for (const grade of ["Interesting", "Neither", "Neither"]) await tap(grade);
  expect(text()).toContain("All 3 graded. Thanks, Sam!");
  await tap("Back to last card");
  expect(card()).toBe(names[2]);
  expect(chosen()).toEqual(["Neither"]);
  await tap("Shareable");
  expect(text()).toContain("All 3 graded. Thanks, Sam!");
  expect(text()).toContain("Sam 3 today");
  expect(read()).toEqual(["card-1 interesting", "card-2 neither", "card-3 shareable"]);
});

test.each([["lost", "network"], ["reply lost", "network"], ["broken", "503"]] as const)(
  "a change whose save is %s stays in doubt until it is chosen again", async (plan, words) => {
    await tap("Interesting");
    await tap("← Back");
    trouble = plan;
    await tap("Neither");
    expect(card()).toBe(names[0]);
    expect(text()).toContain("Not saved");
    expect(text()).toContain(words);
    const doubt = "Could not confirm your change to this card. Choose again.";
    expect(line()).toBe(doubt);
    expect(chosen()).toEqual([]);
    // Moving away does not make it certain.
    await tap("Next →");
    expect(text()).not.toContain("Not saved");
    await tap("← Back");
    expect(line()).toBe(doubt);
    await tap("Interesting");
    await tap("← Back");
    expect(chosen()).toEqual(["Interesting"]);
    expect(read()).toEqual(["card-1 interesting"]);
    expect(text()).toContain("1 graded");
  },
);

test("when a change is refused the old grade stands", async () => {
  await tap("Interesting");
  await tap("← Back");
  trouble = "refused";
  await tap("Neither");
  expect(text()).toContain("Not saved (422)");
  expect(chosen()).toEqual(["Interesting"]);
  await tap("Next →");
  await tap("← Back");
  expect(line()).toBe("You chose Interesting. Tap another to change it.");
});

test("a card whose first grade was lost is still ungraded", async () => {
  await tap("Interesting");
  trouble = "lost";
  await tap("Neither");
  expect(line()).toBeNull();
  expect(has("Next →")).toBe(false);
  expect(text()).toContain("1 graded");
  await tap("Shareable");
  expect(read()).toEqual(["card-1 interesting", "card-2 shareable"]);
});

test("nothing moves while a change is being saved", async () => {
  await tap("Interesting");
  await tap("Interesting");
  await tap("← Back");
  hold = () => {};
  await tap("Neither");
  expect([button("← Back"), button("Next →"), button("Shareable"), button("Interesting"), button("Neither")].every((b) => b.disabled)).toBe(true);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  await settle();
  expect(card()).toBe(names[2]);
  expect(read()).toEqual(["card-1 interesting", "card-2 neither"]);
});

test("the next grader starts with no one else's grades", async () => {
  for (const grade of ["Interesting", "Neither", "Neither"]) await tap(grade);
  await tap("Next grader");
  await type("Your name", "Maya");
  await tap("Start");
  expect(card()).toBe(names[0]);
  expect(text()).toContain("0 graded");
  expect(line()).toBeNull();
  expect(button("← Back").disabled).toBe(true);
  await tap("Shareable");
  expect(text()).toContain("Sam 3 · Maya 1 today");
});
