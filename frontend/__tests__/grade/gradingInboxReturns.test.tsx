/** @jest-environment jsdom */

/**
 * Coming back to the grading inbox. What it counts there is what is saved, at once: it does
 * not show the numbers from before until its next list is here. The server below answers
 * from what it has stored, and its list can be held back or fail. Everything is made up.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";

const mockSession = { mode: "account", accessLevel: "owner", displayName: "Sam", email: null, secret: "made-up", clearSecret: jest.fn() };
jest.mock("@/components/AuthProvider", () => ({ useOptionalAuthContext: () => ({ user: { uid: "sam" } }) }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/hooks", () => ({ usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn() }));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/components/admin/LabelProgress", () => ({ __esModule: true, default: () => null, FlagUpdates: () => null, LocalLabelProgress: () => null }));
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"), adminFetch: jest.fn(), adminFetchJSON: jest.fn(),
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchEvalsLadderGrades: async () => ({ daily_cards: { graded: 164 }, rodeo_cards: { graded: 58 } }),
}));
jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  OTHER_GRADING_PROBE_TIMEOUT_MS: 2000,
  loadWaitingAdminGradingRows: async () => ({ rows: [], failedCount: 0 }),
}));

const read = jest.mocked(adminFetchJSON);
const send = jest.mocked(adminFetch);

const PAIRS = "label-fun-choice-v1";
const FERRY = "label-ferry-cards";
const side = (label: string, title: string) => ({ label, layout: "bare", prompt: "", titles: [title], title });
const pair = (position: number) => ({
  item_key: `choice-${position.toString(16).padStart(64, "0")}`, position, kind: "compare_pair", prompt: "Which would you be more excited to guess?",
  card: { layout: "fun_choice", comparison_kind: "market", card_a: side("Left", `Ferry number ${position}`), card_b: side("Right", `Pier number ${position}`), what_to_check: [] },
});
const card = (position: number) => ({
  item_key: `ferry-${position}`, position, kind: "keep_fix_drop", prompt: "Keep it?",
  card: { title: `Will ferry ${position} run late?`, headline: null, category: "Local", date_line: "", outcomes: [], what_to_check: [] },
});
const words = (...labels: string[]) => labels.map((label) => ({ value: label.toLowerCase().split(" ")[0], label, hint: "" }));
const about = {
  [PAIRS]: { title: "Which would you guess?", surface: "label_fun_choice", question_kind: "compare_pair", total_items: 50, choices: words("Left", "Right", "Both are good", "Neither") },
  [FERRY]: { title: "Ferry cards", surface: "label_triage", question_kind: "keep_fix_drop", total_items: 20, choices: words("Keep", "Drop") },
};
type SetId = keyof typeof about;
const made = (id: SetId, n: number) => (id === PAIRS ? pair(n) : blank === n ? { ...card(n), card: { ...card(n).card, title: "" } } : card(n));

/** Which cards of each set the server has an answer for. */
let answered: Record<SetId, Set<number>>;
let discover: "waiting" | "finished" | null;
/** What happens to the next list: it is held back, or it fails. */
let list: "now" | "later" | "fails";
let letGo: () => void;
let lists: number;
/** A card that has lost its wording, by its place in the set. */
let blank: number;
/** The set leaves out how many were done before. */
let silent: boolean;
let clock = 0;
let host: HTMLElement;
let root: Root;

const upTo = (n: number) => new Set(Array.from({ length: n }, (_, i) => i + 1));
const summary = (id: SetId) => ({
  batch_id: id, title: about[id].title, short_label: about[id].title, intro: "Made up.", surface: about[id].surface, question_kind: about[id].question_kind,
  used_for: "A made-up purpose.", example_count: 0, total_items: about[id].total_items, completed_count: answered[id].size,
});
const inbox = () => {
  const sets = (Object.keys(about) as SetId[]).filter((id) => answered[id].size || id === FERRY).map(summary);
  return {
    grader: "user:1", batches: sets,
    inbox_order: [
      ...(discover ? [{ id: "discover", title: "Discover cards", place: 1, start_here: false, record_only: false, finished: discover === "finished" }] : []),
      ...sets.map(({ batch_id }, i) => ({ id: batch_id, place: i + 2, start_here: i === 0, record_only: false })),
    ],
  };
};

const text = () => host.textContent ?? "";
const part = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
const total = () => part("label-inbox-total")?.textContent ?? null;
const waiting = () => part("label-inbox-waiting")?.textContent ?? "";
const main = () => Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith("Continue") || b.textContent?.startsWith("Start cards"))?.textContent;
const settle = () => act(async () => { for (let i = 0; i < 6; i += 1) await Promise.resolve(); });
const press = async (label: string) => {
  clock += 1000;
  const found = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith(label) || b.firstChild?.textContent === label);
  if (!found) throw new Error(`No button says ${label}`);
  await act(async () => found.click());
  await settle();
};

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.scrollTo = jest.fn();
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
});
beforeEach(async () => {
  jest.spyOn(Date, "now").mockImplementation(() => clock);
  answered = { [PAIRS]: upTo(45), [FERRY]: upTo(20) };
  discover = null;
  list = "now";
  lists = 0;
  blank = 0;
  silent = false;
  read.mockReset().mockImplementation(async (path: string) => {
    if (path.includes("search-eval")) return { total: 0, graded: 0, items: [] };
    if (path.includes("/label/batches")) {
      lists += 1;
      if (list === "fails") throw new Error("down");
      if (list === "later") await new Promise<void>((go) => { letGo = go; });
      return inbox();
    }
    const id = (Object.keys(about) as SetId[]).find((one) => path.includes(one));
    if (id && path.includes("/label/batch/")) {
      const { choices, total_items } = about[id];
      const left = Array.from({ length: total_items }, (_, i) => i + 1).filter((n) => !answered[id].has(n));
      return { ...summary(id), instructions: ["Read it."], choices, already_completed: silent ? undefined : answered[id].size, examples: [], items: left.map((n) => made(id, n)) };
    }
    if (id) return { ...summary(id), grader: "user:1", expert: true, done_count: answered[id].size, counts: {} };
    throw new Error("Not part of this test");
  });
  send.mockReset().mockImplementation(async (path, _secret, init = {}) => {
    const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body, text: async () => "" }) as Response;
    if (path.includes("discover-round")) {
      if (init.method === "POST") {
        discover = "finished";
        return reply({ status: "ok", id: 7, label: JSON.parse(String(init.body)).label, total: 13, held_back: 3 });
      }
      return reply({ total: 12, held_back: 3, choices: ["Great", "Keep", "Fix", "Dull", "Drop"].map((label) => ({ label, value: label.toLowerCase(), hint: "A hint" })), items: [1, 2].map((n) => ({
        name: `Made-up market ${n}`, market_id: n, id: n, card_fingerprint: `stamp-${n}`, selection_reason: "random", rank: n + 30, type: "futures", item_type: "futures",
        category: "News", source: "Archive", hook_description: null, image_url: null, rendered_probability: 0.62, top_outcomes: [{ name: "Yes", probability: 0.62, rendered_percent: 62 }],
      })) });
    }
    const body = JSON.parse(String(init.body));
    const id = body.batch_id as SetId;
    answered[id].add(body.position);
    return reply({ ...body, status: "ok", grader: "user:1", surface: about[id].surface, expert: body.expert });
  });
  window.localStorage.clear();
  host = document.body.appendChild(document.createElement("main"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.restoreAllMocks();
});
async function open() {
  await act(async () => root.render(<LabelPage />));
  await settle();
}
const says = (left: number) => {
  expect(total()).toBe(`${left} to grade in 1 set.`);
  expect(waiting()).toContain(`${left} left`);
  expect(main()).toContain(`(${left} left)`);
};

test("four more saved comparisons are off the total, the row and the button before the next list is here", async () => {
  await open();
  says(5);
  await press("Continue");
  for (let i = 0; i < 4; i += 1) await press("Left");
  expect(text()).toContain("49 of 50 saved");
  list = "later";
  await press("Back to inbox");
  says(1);
  await act(async () => letGo());
  await settle();
  says(1);
  await press("Continue");
  expect(text()).toContain("49 of 50 saved");
  await press("Right");
  await press("Back to Labeling");
  expect(waiting()).not.toContain("Which would you guess?");
  expect(total()).toBeNull();
});

test("when that list fails, the row still counts what is saved, and nothing is added up", async () => {
  await open();
  await press("Continue");
  for (let i = 0; i < 2; i += 1) await press("Neither");
  list = "fails";
  await press("Back to inbox");
  expect(part("label-inbox-error")).not.toBeNull();
  expect(waiting()).toContain("3 left");
  expect(total()).toBeNull();
});

test("coming back without a save changes nothing", async () => {
  await open();
  await press("Continue");
  list = "later";
  await press("Back to inbox");
  says(5);
  await act(async () => letGo());
  await settle();
  says(5);
});

test("a save that failed is not counted", async () => {
  await open();
  await press("Continue");
  await press("Left");
  send.mockResolvedValueOnce({ ok: false, status: 409, headers: new Headers(), text: async () => "" } as Response);
  await press("Left");
  list = "later";
  await press("Back to inbox");
  says(4);
});

test("an ordinary set left halfway is counted too, and a grade changed with Back is not counted again", async () => {
  answered = { [PAIRS]: new Set(), [FERRY]: upTo(15) };
  blank = 18;
  await open();
  says(5);
  await press("Continue");
  if (!part("label-back-button")) await press("Continue");
  await press("Keep");
  await act(async () => part("label-back-button")!.click());
  await press("Drop");
  await press("Keep");
  expect(answered[FERRY].size).toBe(17);
  expect(text()).toContain("This card is missing its wording.");
  const before = lists;
  await press("Back to inbox");
  // This way back reads no list at all, so an old number would stay.
  expect(lists).toBe(before);
  says(3);
});

test("a set that does not say how many were done before never adds to what is left", async () => {
  answered = { [PAIRS]: new Set(), [FERRY]: upTo(15) };
  blank = 17;
  silent = true;
  await open();
  await press("Continue");
  if (!part("label-back-button")) await press("Start cards");
  await press("Keep");
  await press("Back to inbox");
  says(5);
});

test("the last save takes the set off the list", async () => {
  answered = { [PAIRS]: upTo(49), [FERRY]: upTo(16) };
  await open();
  expect(total()).toBe("5 to grade in 2 sets.");
  await press("Continue");
  await press("Left");
  list = "later";
  await press("Back to Labeling");
  says(4);
  expect(waiting()).not.toContain("Which would you guess?");
});

test.each([["Keep", "5 to grade in 1 set."], ["Skip", "5 to grade in 1 set, plus a Discover round."]])(
  "after a Discover round with %s, the total is right before the next list is here", async (tap, after) => {
    discover = "waiting";
    await open();
    expect(total()).toBe("5 to grade in 1 set, plus a Discover round.");
    await act(async () => part("label-inbox-discover")!.click());
    await press("Start round");
    await press(tap);
    await press("Finish now");
    list = "later";
    await act(async () => Array.from(host.querySelectorAll<HTMLButtonElement>("dialog button")).find((b) => b.textContent === "Back to inbox")!.click());
    expect(total()).toBe(after);
    expect(Boolean(part("label-inbox-waiting")!.querySelector('[data-testid="label-inbox-discover"]'))).toBe(tap === "Skip");
    await act(async () => letGo());
    await settle();
    expect(total()).toBe(after);
  },
);
