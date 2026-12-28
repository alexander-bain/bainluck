/** @jest-environment jsdom */

/**
 * Back in "Which would you guess?": see the last pair again with what was chosen, and change
 * it. The server below holds one answer for each pair, as the real one does: the same answer
 * twice is fine, another one is refused, and `revise` puts it in the same place. Every market
 * is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchDetailPath, batchesPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";

jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => ({ user: { uid: "owner" } }) }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: "owner", secret: "", email: null }),
}));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/components/admin/LabelProgress", () => () => null);
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"),
  adminFetchJSON: jest.fn(),
  adminFetch: jest.fn(),
}));

const SET = "label-fun-choice-v1";
const ANSWERS = "/api/admin/ranking/label/comparison-answers";
const meta = {
  batch_id: SET, surface: "label_fun_choice", question_kind: "compare_pair", title: "Which would you guess?",
  total_items: 4, example_count: 0, used_for: "Choose future guesses.",
};
const titles = (pair: number) => [`Will boat ${pair} sail at dawn?`, `Will kite ${pair} land by noon?`, `Will bell ${pair} ring at dusk?`];
const side = (label: string, members: string[], prompt = "") => ({ label, layout: "bare", titles: members, prompt, title: [prompt, ...members].join("\n").trim() });
/** Pairs 2 and 3 set one market beside a group of three. */
const items = [1, 2, 3, 4].map((position) => {
  const group = position === 2 || position === 3;
  return {
    item_key: "choice-" + String(position).repeat(64), position, kind: "compare_pair", prompt: "Which would you be more excited to guess?",
    card: {
      layout: "fun_choice", comparison_kind: group ? "presentation" : "market", what_to_check: [],
      card_a: side("Left", [titles(position)[0]], group ? "How likely is this?" : ""),
      card_b: side("Right", group ? titles(position) : [titles(position)[1]], group ? "Which is more likely?" : ""),
    },
  };
});
const choices = [["left", "Left"], ["right", "Right"], ["both", "Both are good"], ["neither", "Neither"]].map(([value, label]) => ({ value, label, hint: "" }));

/** What the server holds for each pair. */
let stored: Map<number, string>;
let sent: string[];
let trouble: "lost" | "reply lost" | "refused" | "old server" | null;
let hold: (() => void) | null;
let host: HTMLElement;
let root: Root;

const reply = (body: unknown, status = 200) => ({ ok: status < 400, status, headers: { get: () => null }, json: async () => body, text: async () => "private words" }) as unknown as Response;

function save(body: { position: number; answer: string; comparison_omit?: number; revise?: boolean }): Response {
  const now = body.answer + (body.comparison_omit ? ` without ${body.comparison_omit}` : "");
  const before = stored.get(body.position);
  if (before !== undefined && before !== now && !body.revise) return reply({ detail: "no" }, 409);
  stored.set(body.position, now);
  return reply({ ...body, surface: meta.surface, status: "ok", grader: "user:1", expert: true });
}

const text = () => host.textContent ?? "";
const buttons = () => Array.from(host.querySelectorAll<HTMLButtonElement>("button"));
const button = (words: string) => {
  const found = buttons().find((b) => b.textContent?.startsWith(words));
  if (!found) throw new Error(`No button says ${words}`);
  return found;
};
const has = (words: string) => buttons().some((b) => b.textContent?.startsWith(words));
const tap = (words: string) => act(async () => button(words).click());
const key = (name: string) => act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true })); });
const line = () => host.querySelector('[data-testid="comparison-answer"]')?.textContent ?? null;
const alert = () => host.querySelector('[role="alert"]')?.textContent ?? null;
const answers = () => buttons().filter((b) => b.hasAttribute("aria-keyshortcuts"));
const chosen = () => answers().filter((b) => b.getAttribute("aria-pressed") === "true").map((b) => b.textContent?.replace(/\d$/, ""));
const members = () => buttons().filter((b) => b.getAttribute("aria-describedby") === "omit-instruction");
const marked = () => members().findIndex((b) => b.getAttribute("aria-pressed") === "true") + 1;
const mark = (n: number) => act(async () => members()[n - 1].click());
const onPair = (n: number) => expect(host.querySelector("#compare-side-0")?.textContent).toContain(titles(n)[0]);
const all = () => [...stored].sort(([a], [b]) => a - b).map(([pair, answer]) => `${pair} ${answer}`);

beforeAll(() => { (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
beforeEach(async () => {
  stored = new Map();
  sent = [];
  trouble = null;
  hold = null;
  jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  jest.mocked(adminFetchJSON).mockReset().mockImplementation(async (path) => {
    const url = String(path);
    if (url.startsWith(batchesPath(true))) return { batches: [{ ...meta, completed_count: stored.size }] };
    if (url === batchDetailPath(SET)) return { ...meta, already_completed: stored.size, examples: [], choices, items: items.filter((i) => !stored.has(i.position)) };
    if (url === batchSummaryPath(SET)) return { ...meta, done_count: stored.size, consistency: null };
    throw new Error("Not in this test");
  });
  jest.mocked(adminFetch).mockReset().mockImplementation(async (path, _secret, init = {}) => {
    expect(path).toBe(ANSWERS);
    const body = JSON.parse(String(init.body));
    sent.push(`${body.position} ${body.answer}${body.revise ? " again" : ""}`);
    const plan = trouble;
    trouble = null;
    if (hold) await new Promise<void>((go) => { hold = go; });
    if (plan === "lost") throw new TypeError("Failed to fetch");
    if (plan === "refused") return reply({}, 409);
    if (plan === "old server") return reply({}, 422);
    const answer = save(body);
    if (plan === "reply lost") throw new TypeError("Failed to fetch");
    return answer;
  });
  host = document.body.appendChild(document.createElement("main"));
  root = createRoot(host);
  await act(async () => root.render(<LabelPage />));
  await tap("Start cards");
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  window.localStorage.clear();
  jest.restoreAllMocks();
});

test("goes back a pair, shows what was chosen, and changes it without counting it twice", async () => {
  expect(button("← Back").disabled).toBe(true);
  expect(line()).toBeNull();
  await tap("Left");
  await tap("Right");
  expect(text()).toContain("2 of 4 saved");
  await tap("← Back");
  onPair(2);
  expect(text()).toContain("2 of 4 saved");
  expect(line()).toBe("You chose Right. Tap another to change it.");
  expect(chosen()).toEqual(["Right"]);
  await tap("Both are good");
  onPair(3);
  expect(line()).toBeNull();
  expect(chosen()).toEqual([]);
  expect(text()).toContain("2 of 4 saved");
  expect(sent).toEqual(["1 left", "2 right", "2 both again"]);
  expect(all()).toEqual(["1 left", "2 both"]);
  // And that is what it shows the next time.
  await tap("← Back");
  expect(chosen()).toEqual(["Both are good"]);
});

test("goes back as far as this sitting goes, and Next goes on without saving anything", async () => {
  for (const label of ["Left", "Right", "Neither"]) await tap(label);
  await tap("← Back");
  await tap("← Back");
  await tap("← Back");
  onPair(1);
  expect(button("← Back").disabled).toBe(true);
  expect(chosen()).toEqual(["Left"]);
  await tap("Next →");
  onPair(2);
  expect(chosen()).toEqual(["Right"]);
  await tap("Next →");
  await tap("Next →");
  onPair(4);
  expect(has("Next →")).toBe(false);
  expect(sent).toHaveLength(3);
  expect(text()).toContain("3 of 4 saved");
});

test("the keys that go back in the other sets do it here as well", async () => {
  await key("1");
  await key("z");
  expect(chosen()).toEqual(["Left"]);
  await key("4");
  await key("Backspace");
  expect(chosen()).toEqual(["Neither"]);
  expect(all()).toEqual(["1 neither"]);
});

test("the marked member comes back with its pair, and Next keeps a new mark", async () => {
  await tap("Left");
  await mark(2);
  await tap("Right");
  expect(marked()).toBe(0);
  await tap("← Back");
  expect(marked()).toBe(2);
  await tap("Next →");
  onPair(3);
  expect(marked()).toBe(0);
  expect(sent).toHaveLength(2);
  await tap("← Back");
  await mark(3);
  await tap("Next →");
  onPair(3);
  expect(marked()).toBe(0);
  expect(all()).toEqual(["1 left", "2 right without 3"]);
  await tap("← Back");
  expect(marked()).toBe(3);
  await mark(3);
  await tap("Both are good");
  expect(all()).toEqual(["1 left", "2 both"]);
});

test("a change to one pair goes on to the next with the mark that one has", async () => {
  await tap("Left");
  await mark(2);
  await tap("Right");
  await tap("← Back");
  await tap("← Back");
  expect(members()).toHaveLength(0);
  await tap("Neither");
  onPair(2);
  expect(marked()).toBe(2);
  expect(chosen()).toEqual(["Right"]);
  expect(all()).toEqual(["1 neither", "2 right without 2"]);
});

test("the last pair can change from the end of the set, and the inbox still counts four", async () => {
  for (const label of ["Left", "Left", "Left", "Left"]) await tap(label);
  expect(text()).toContain("4 choices saved");
  await tap("Back to last pair");
  onPair(4);
  expect(text()).toContain("4 of 4 saved");
  expect(chosen()).toEqual(["Left"]);
  await tap("Neither");
  expect(text()).toContain("4 choices saved");
  expect(all()).toEqual(["1 left", "2 left", "3 left", "4 neither"]);
});

test("the inbox counts every pair once after a step back", async () => {
  await tap("Left");
  await tap("Right");
  await tap("← Back");
  await tap("Neither");
  await tap("← Back");
  await tap("Back to inbox");
  expect(text()).toContain("2 to grade in 1 set");
});

test.each(["lost", "reply lost"] as const)("a change that is %s stays in doubt until it is chosen again", async (plan) => {
  await tap("Left");
  await tap("← Back");
  trouble = plan;
  await tap("Neither");
  onPair(1);
  expect(alert()).toBe("Could not save answer");
  expect(line()).toBe("Could not confirm your change to this pair. Choose again.");
  expect(chosen()).toEqual([]);
  // Moving away does not make it certain.
  await tap("Next →");
  await tap("← Back");
  expect(line()).toBe("Could not confirm your change to this pair. Choose again.");
  await tap("Both are good");
  await tap("← Back");
  expect(chosen()).toEqual(["Both are good"]);
  expect(all()).toEqual(["1 both"]);
  expect(text()).toContain("1 of 4 saved");
});

test.each(["lost", "reply lost"] as const)("when a first answer is %s, another one takes its place", async (plan) => {
  trouble = plan;
  await tap("Left");
  onPair(1);
  expect(text()).toContain("0 of 4 saved");
  expect(has("Next →")).toBe(false);
  await tap("Right");
  onPair(2);
  expect(all()).toEqual(["1 right"]);
  expect(text()).toContain("1 of 4 saved");
  // The next pair is a first answer like any other.
  await tap("Left");
  expect(sent.at(-1)).toBe("2 left");
});

test("a pair whose first answer got no reply is still in doubt after a change to the one before is lost", async () => {
  await tap("Left");
  trouble = "reply lost";
  await tap("Left");
  await tap("← Back");
  trouble = "lost";
  await tap("Right");
  await tap("Next →");
  onPair(2);
  await tap("Neither");
  onPair(3);
  expect(all()).toEqual(["1 left", "2 neither"]);
});

test.each([
  ["refused", "This pair changed. Return to your inbox and reopen the set."],
  ["old server", "Could not save (422)"],
] as const)("when a change is %s the old choice stands, and the page says so", async (plan, words) => {
  await tap("Left");
  await tap("← Back");
  trouble = plan;
  await tap("Neither");
  expect(alert()).toBe(words);
  expect(text()).not.toContain("private words");
  expect(chosen()).toEqual(["Left"]);
  expect(all()).toEqual(["1 left"]);
  await tap("Next →");
  onPair(2);
  expect(alert()).toBeNull();
});

test("nothing moves while a change is being saved", async () => {
  await tap("Left");
  await tap("Right");
  await tap("← Back");
  hold = () => {};
  await tap("Neither");
  expect([button("← Back"), button("Next →"), ...answers()].every((b) => b.disabled)).toBe(true);
  await key("z");
  onPair(2);
  const go = hold as () => void;
  hold = null;
  await act(async () => go());
  onPair(3);
  expect(all()).toEqual(["1 left", "2 neither"]);
});

test("a set that is opened again starts with nothing to go back to", async () => {
  await tap("Left");
  await tap("Back to inbox");
  await tap("Continue");
  onPair(2);
  expect(button("← Back").disabled).toBe(true);
  expect(text()).toContain("1 of 4 saved");
});
