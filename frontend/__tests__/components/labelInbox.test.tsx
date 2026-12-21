/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { useEngagementTime, usePageTracking, useScrollDepth } from "@/hooks";
import LabelPage from "@/app/grade/label/page";
import LabelProgress from "@/components/admin/LabelProgress";
import { AdminApiError, adminFetchJSON, adminFetch } from "@/lib/adminFetch";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { batchesPath, hasCardWords, hasLabelText, type UnifiedLabelItem } from "@/lib/ranking/unifiedLabelSession";
import { LocalSearchSession } from "@/lib/ranking/localSearchLabel";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockUid = "first";
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: mockUid } }),
}));
let mockAccess = "labeler";
let mockSession = "";
const mockClear = jest.fn();
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: mockAccess, secret: mockSession, email: null, clearSecret: mockClear }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn(),
}));
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
const mockRead = jest.fn();
jest.mock("@/lib/adminFetch", () => ({
  AdminApiError: jest.requireActual("@/lib/adminFetch").AdminApiError,
  adminFetchJSON: (path: string, ...rest: unknown[]) =>
    mockRead(path.replace(/&(?:ideas_wording_digest|retro_assignment_digest)=1/g, ""), ...rest),
  adminFetch: jest.fn(), isAdminAuthError: jest.requireActual("@/lib/adminFetch").isAdminAuthError,
}));
const read = mockRead;
const write = adminFetch as jest.Mock;

const review = {
  label: "Personal", facts: { correct: 4, total: 5 },
  consistency: { correct: 2, total: 3 }, pending: 2, held: 1, earnings: null, settlement_id: null,
  effects: [{ text: "Search match tested", stage: "verified" }, { text: "Clearer chart", stage: "proposed" }],
};
const sample = (kind: string) => ({ cents: kind.length ** 2 });
const helper = {
  ...review,
  label: "Other reviewer",
  settlement_id: "example-receipt",
  earnings: {
    today: sample("today"), week: sample("week"), all_time: sample("overall"),
    since_payment: sample("balance"), unpaid: sample("balance"),
    last_paid_at: "2024-02-08T01:30:00Z",
    by_kind: [{ kind: "Search", count: 5, useful: 3, amount: sample("search") }],
  },
};
const progress = { personal: review, helpers: [helper] };
const payment = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })
  .format(helper.earnings.unpaid.cents / 100);

let root: Root;
let host: HTMLElement;
beforeEach(() => {
  // Just after Pacific midnight. The previous day's cards are now eligible.
  jest.useFakeTimers({ now: new Date("2024-05-02T07:00:00Z"), doNotFake: ["performance", "queueMicrotask"] });
  mockUid = "first";
  mockAccess = "labeler";
  mockSession = "";
  mockClear.mockReset();
  read.mockReset();
  write.mockReset();
  host = document.createElement("main");
  document.body.appendChild(host);
  root = createRoot(host);
  jest.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  jest.restoreAllMocks();
  jest.useRealTimers();
});

function button(label: string) {
  const found = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith(label));
  if (!found) throw Error("Missing button " + label);
  return found;
}
const click = (label: string) => act(async () => { button(label).click(); });
const press = (key: string, target: Window | HTMLInputElement = window) =>
  act(async () => { target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true })); });
function enter(value: string) {
  const input = host.querySelector("input")!;
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  return input;
}

test("accuracy, consistency and impact are distinct and other accounts stay private", async () => {
  read.mockResolvedValue(progress);
  await act(async () => root.render(<LabelProgress expanded />));
  expect(read).toHaveBeenCalledWith("/api/admin/ranking/label/progress", expect.any(String),
    expect.objectContaining({ cache: "no-store" }));
  for (const phrase of ["4 of 5", "2 of 3", "Same answer when asked twice", "does not change what you earn", "We check facts", "Tested", "Suggested", "Earnings are unavailable"]) {
    expect(host.textContent).toContain(phrase);
  }
  expect(host.textContent).not.toContain(helper.label);
  expect(host.textContent).not.toContain("Record as paid");
  expect(host.textContent).not.toContain(payment);
});

const factGroups = "Your last two sets of 10 checks";

test("only personal progress shows both completed groups, including zero and perfect scores", async () => {
  mockAccess = "owner";
  const facts = { total: 20, correct: 10 };
  read.mockResolvedValue({
    personal: { ...review, facts, fact_windows: { recent: 0, previous: 10 } },
    helpers: [{ ...helper, facts, fact_windows: { recent: 4, previous: 6 } }],
  });
  await act(async () => root.render(<LabelProgress expanded />));
  const heading = Array.from(host.querySelectorAll("h3")).filter((h) => h.textContent === factGroups);
  expect(heading).toHaveLength(1);
  const scores = heading[0].nextElementSibling!;
  expect(Array.from(scores.querySelectorAll("dt, dd"), (el) => el.textContent)).toEqual([
    "Most recent", "0 of 10 correct", "Previous", "10 of 10 correct",
  ]);
  expect(host.textContent).toContain("10 of 20 facts correct");
  expect(host.textContent).toContain(helper.label);
  expect(write).not.toHaveBeenCalled();
});

test.each([
  { total: 20, correct: 15, windows: undefined },
  { total: 20, correct: 15, windows: null },
  { total: 20, correct: 15, windows: [8, 7] },
  { total: 20, correct: 15, windows: { recent: 8 } },
  { total: 20, correct: 15, windows: { previous: 7 } },
  { total: 20, correct: 15, windows: { recent: "8", previous: 7 } },
  { total: 20, correct: 15, windows: { recent: 7.5, previous: 7.5 } },
  { total: 20, correct: 15, windows: { recent: 4, previous: 11 } },
  { total: 20, correct: 9, windows: { recent: -1, previous: 10 } },
  { total: 19, correct: 15, windows: { recent: 8, previous: 7 } },
  { total: 23, correct: 14, windows: { recent: 8, previous: 7 } },
  { total: 23, correct: 19, windows: { recent: 8, previous: 7 } },
])("an unusable pair leaves lifetime facts and the rest of progress intact %#", async ({ total, correct, windows }) => {
  read.mockResolvedValue({
    personal: { ...review, facts: { total, correct }, fact_windows: windows },
    helpers: [],
  });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).not.toContain(factGroups);
  expect(host.textContent).toContain(`${correct} of ${total} facts correct`);
  expect(host.textContent).toContain("Same answer when asked twice");
  expect(host.textContent).toContain("Search match tested");
  expect(host.textContent).toContain("Earnings are unavailable");
});

const offlineTests = "Tests of card order and layout";
const trials = { kept: 2, discarded: 0, waiting: 5, excluded: 1 };

test("a helper can see facts and changes without training counts or unlabeled pending work", async () => {
  read.mockResolvedValue({ personal: { ...review, trial_counts: trials }, helpers: [helper] });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).toContain("Search match tested");
  expect(host.textContent).toContain("4 of 5 facts correct");
  expect(host.textContent).not.toMatch(/tests of card order|examples repeated|set aside for testing|pending|awaiting verification|waiting for a second look/i);
});

test("only the owner sees the four offline test counts, separate from earnings and verified changes", async () => {
  mockAccess = "owner";
  read.mockResolvedValue({
    personal: { ...review, trial_counts: trials },
    helpers: [{ ...helper, trial_counts: { ...trials, kept: 12 } }],
  });
  await act(async () => root.render(<LabelProgress expanded />));
  const headings = Array.from(host.querySelectorAll("h3")).filter((h) => h.textContent === offlineTests);
  expect(headings).toHaveLength(1);
  expect(host.textContent).toContain("Answers set aside for testing · 1");
  expect(host.textContent).toContain("1 verified · 1 awaiting verification");
  const section = headings[0].parentElement!;
  expect(Array.from(section.querySelectorAll("dt, dd"), (el) => el.textContent)).toEqual([
    "Worth another look", "2", "Ruled out by the test", "0",
    "Need more votes", "5", "Skipped because examples repeated", "1",
  ]);
  expect(section.textContent).not.toMatch(/paid|earned|verified|live/i);
  expect(host.textContent).toContain(helper.label);
  expect(write).not.toHaveBeenCalled();
});

test.each([
  { counts: undefined },
  { counts: null },
  { counts: { kept: 0, discarded: 0, waiting: 0, excluded: 0 } },
  { counts: { kept: 2, discarded: 0, waiting: 1 } },
  { counts: [2, 0, 1, 1] },
  { counts: { ...trials, kept: "2" } },
  { counts: { ...trials, discarded: -1 } },
  { counts: { ...trials, waiting: 0.5 } },
  { counts: { ...trials, excluded: Number.MAX_SAFE_INTEGER + 1 } },
])("absent, empty or invalid test counts leave the rest of progress intact %#", async ({ counts }) => {
  read.mockResolvedValue({
    personal: { ...review, trial_counts: counts },
    helpers: [],
  });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).not.toContain(offlineTests);
  expect(host.textContent).toContain("4 of 5 facts correct");
  expect(host.textContent).toContain("Search match tested");
  expect(host.textContent).toContain("Earnings are unavailable");
});

test("a stale account response cannot restore owner balances or change another user's progress", async () => {
  mockAccess = "owner";
  let complete!: (response: typeof progress) => void;
  read.mockReturnValueOnce(new Promise((resolve) => { complete = resolve; }));
  await act(async () => root.render(<LabelProgress />));
  mockAccess = "labeler";
  mockSession = "different-session";
  read.mockResolvedValue({ personal: { ...review, facts: { correct: 0, total: 0 } }, helpers: [] });
  await act(async () => root.render(<LabelProgress />));
  await act(async () => complete(progress));
  expect(host.textContent).not.toContain("4 of 5");
  expect(host.textContent).not.toContain(helper.label);
  expect(host.textContent).toContain("No checks yet");
});

test("unavailable or malformed private totals never become zero and cannot be recorded", async () => {
  mockAccess = "owner";
  read.mockResolvedValue({ personal: review, helpers: [{ ...helper, earnings: { ...helper.earnings, unpaid: undefined } }] });
  await act(async () => root.render(<LabelProgress />));
  expect(host.textContent).toContain("Progress unavailable");
  expect(host.textContent).not.toContain("Record as paid");
  read.mockResolvedValue({ personal: { ...helper, settlement_id: null }, helpers: [] });
  await click("Try again");
  expect(host.textContent).not.toContain("Progress unavailable");
  expect(host.textContent).not.toContain(payment);
  expect(host.textContent).not.toContain("Earnings are unavailable");
  expect(host.textContent).not.toContain("Record as paid");
});

test.each([200, 409])("settlement needs confirmation and one refresh on HTTP %i", async (status) => {
  mockAccess = "owner";
  read.mockResolvedValueOnce(progress).mockResolvedValue({ personal: review, helpers: [] });
  write.mockResolvedValue({ ok: status === 200, status, json: async () => ({ status: "ok" }) });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).toContain("3 of 5 labels used");
  expect(host.textContent).toContain("Since last payment");
  expect(host.textContent).toContain("Feb 7, 2024 PT");
  await click("Record as paid");
  expect(host.textContent).toContain(`paid ${helper.label} the full ${payment}`);
  await click("Cancel");
  expect(write).not.toHaveBeenCalled();
  await click("Record as paid");
  await click("Yes, record payment");
  expect(write).toHaveBeenCalledTimes(1);
  expect(write).toHaveBeenCalledWith("/api/admin/ranking/label/paid", expect.any(String), expect.objectContaining({
    method: "POST", body: JSON.stringify({ settlement_id: helper.settlement_id }),
  }));
  expect(read).toHaveBeenCalledTimes(2);
  expect(host.textContent).toContain(status === 409 ? "balance changed" : "Payment recorded");
  expect(host.textContent).not.toContain(helper.label);
});

const choice = (value: string) => ({ value, label: value, hint: "" });
const meta = { batch_id: "label-cu-example", title: "Review", example_count: 0, total_items: 3, completed_count: 0 };
const row = { label: "A long place name with an essential qualifier", percent: 43 };
const side = { title: "An example", preview_rows: [row] };
const typing = {
  kind: "keep_fix_drop", choices: [choice("typed"), choice("skip")],
  prompt: "Imagine a trip", card: { title: "When could it rain?", what_to_check: [] },
};
const batch = {
  ...meta, instructions: [], examples: [], choices: [choice("wrong")], items: [
    { ...typing, item_key: "first", position: 1 },
    { ...typing, item_key: "second", position: 2 },
    { item_key: "third", position: 3, kind: "compare_pair", prompt: "Which is easier?",
      choices: ["a","tie","b","neither","skip"].map(choice),
      card: { card_a: { label: "A", ...side, layout: "rows" }, card_b: { label: "B", ...side, layout: "bars" }, what_to_check: [] } },
  ],
};

test("inbox blocks typed text and notes, excludes blur, resets the timer and refreshes progress", async () => {
  let now = 0;
  jest.spyOn(document, "hasFocus").mockReturnValue(true);
  jest.spyOn(performance, "now").mockImplementation(() => now);
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [{ ...meta, batch_id: "label-claim-v1" }, meta] };
    if (path.includes("/batch/")) return batch;
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/summary")) return { ...meta, done_count: 3, answered_count: 1, skipped_count: 2 };
    throw Error("Unexpected read");
  });
  write.mockImplementation(async (_url, _auth, options) => ok({ ...JSON.parse(options.body), status: "ok" }));
  await act(async () => root.render(<LabelPage />));
  expect(batchesPath(true)).toBe("/api/admin/ranking/label/batches?cu_inbox=1");
  expect(batchesPath()).toBe("/api/admin/ranking/label/batches");
  expect(host.textContent).not.toContain("Review 0 practice");
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(host.textContent).not.toContain("typed");
  expect(host.querySelector("input")).toBeNull();
  await press("2");
  expect(write).not.toHaveBeenCalled();
  now = 350;
  window.dispatchEvent(new Event("blur"));
  now += 7200;
  window.dispatchEvent(new Event("focus"));
  now += 950;
  await press("1");
  expect(JSON.parse(write.mock.calls[0][2].body)).toEqual({
    batch_id: meta.batch_id, expert: false, note: null,
    item_key: "first", position: 1, answer: "skip", elapsed_ms: 1300,
  });
  now += 1800;
  await click("skip");
  expect(JSON.parse(write.mock.calls[1][2].body)).toMatchObject({
    note: null, item_key: "second", position: 2, answer: "skip", elapsed_ms: 1800,
  });
  expect(host.textContent).toContain(row.label);
  expect(host.querySelector("input")).toBeNull();
  expect(host.querySelectorAll('span.block[style="width: 43%;"]')).toHaveLength(1);
  expect(host.querySelector(".truncate")).toBeNull();
  now += 90000;
  await press("4");
  expect(JSON.parse(write.mock.calls[2][2].body)).toMatchObject({
    item_key: "third", position: 3, answer: "neither", elapsed_ms: 60000,
  });
  expect(read.mock.calls.filter(([path]) => path.endsWith("/progress"))).toHaveLength(2);
  expect(host.textContent).toContain("Your progress");
});

test("a change of account immediately drops the open card and draft, even for the same role", async () => {
  const normal = { ...meta, batch_id: "label-claim-v1", completed_count: 1 };
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [normal] };
    if (path.includes("/batch/")) return { ...batch, ...normal };
    if (path.endsWith("/progress")) return progress;
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  await click("Continue");
  await click("Start cards");
  const draft = enter("draft the next account must never see");
  expect(draft.isConnected).toBe(true);
  mockUid = "second";
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [meta] };
    return new Promise(() => {});
  });
  await act(async () => root.render(<LabelPage />));
  expect(draft.isConnected).toBe(false);
  expect(host.textContent).not.toContain(typing.prompt);
  expect(host.textContent).not.toContain("4 of 5");
  expect(host.textContent).toContain("Checking your progress");
});

const previewRow = { batch_id: meta.batch_id, item_key: "first", position: 1 };
const preview = { ...previewRow, receipt: "f".repeat(64), first_title: "A rainy weekend?" };
const ok = (data: unknown = {}) => ({ ok: true, status: 200, json: async () => data });
const saved = (answer: string) => ok({ ...previewRow, status: "ok", answer });

function accountAssignment(detail = batch) {
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [meta] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return detail;
    throw Error("Unexpected read");
  });
}

test("an assigned set must be the one the signed-in reviewer opened", async () => {
  accountAssignment({ ...batch, batch_id: "label-cu-other" });
  await act(async () => root.render(<LabelPage />));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(host.textContent).toContain("Could not verify this");
  expect(host.textContent).not.toContain(typing.prompt);
  await press("1");
  expect(write).not.toHaveBeenCalled();
});

test("a signed-in reviewer advances only on a matching receipt, including a skip", async () => {
  accountAssignment();
  await act(async () => root.render(<LabelPage />));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  const reply = { ...previewRow, status: "ok", answer: "skip" };
  for (const invalid of [null, {}, { status: "saved" }, { batch_id: "other" },
    { position: 2 }, { item_key: "other" }, { answer: "keep" }]) {
    write.mockResolvedValueOnce(ok(invalid && Object.keys(invalid).length ? {
      ...reply, ...invalid, check_feedback: { is_check: true, line: "Wrong card feedback" },
    } : invalid));
    await press("1");
    expect(host.textContent).toContain("Could not verify this answer");
    expect(host.textContent).toContain("Card 1 of 3");
    expect(host.textContent).not.toMatch(/1 skipped|Wrong card feedback/);
  }
  write.mockResolvedValueOnce(ok(reply));
  await press("1");
  expect(host.textContent).toContain("Card 2 of 3");
  expect(host.textContent).toContain("0 saved · 1 skipped");
});

test.each(["success", "error"])("a late summary %s cannot change a newly opened set", async (outcome) => {
  const first = { ...meta, total_items: 1 };
  const next = { ...meta, title: "Next assignment", batch_id: "label-cu-next" };
  let release!: () => void;
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [first, next] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return path.endsWith(next.batch_id)
      ? { ...batch, ...next } : { ...batch, ...first, items: batch.items.slice(0, 1) };
    if (path.includes("/summary")) {
      await new Promise<void>(resolve => { release = resolve; });
      if (outcome === "error") throw Error("Earlier set unavailable");
      return { ...first, done_count: 1, answered_count: 1, skipped_count: 0,
        check_score: { checks_correct: 1, checks_total: 1, accuracy_pct: 100 } };
    }
    throw Error("Unexpected read");
  });
  write.mockResolvedValueOnce(saved("skip"));
  await act(async () => root.render(<LabelPage />));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  await press("1");
  await click("Back to Labeling");
  await click(next.title);
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(host.textContent).toContain("Card 1 of 3");
  await act(async () => release());
  expect(host.textContent).not.toMatch(/1 of 1 right|Earlier set unavailable|Could not load batch summary/);
});

test.each([
  ["owner", 1, false, true],
  ["owner", 3, false, false],
  ["owner", -1, false, false],
  ["owner", 1.5, false, false],
  ["owner", null, false, false],
  ["owner", 1, true, false],
  ["labeler", 1, false, false],
] as const)("Search is next only for an owner with work left (%s, %s, waiting %s)",
  async (access, graded, waiting, expected) => {
    mockAccess = access;
    mockSession = "signed-in-fixture";
    const current = { ...meta, total_items: 1 };
    const extra = { ...meta, batch_id: "label-claim-v1", title: "More cards" };
    const searches = "/api/admin/ranking/search-eval";
    read.mockImplementation(async (path: string) => {
      if (path === searches) return { total: 3, graded };
      const suffix = access !== "owner" || graded === null || !Number.isInteger(graded) || graded < 0
        ? "" : graded === 3 ? "&finished_links=searches" : "&waiting_links=searches";
      if (path === batchesPath(true) + (access === "owner" ? "&fun_compare=1" : "") + suffix) return { batches: waiting ? [current, extra] : [current] };
      if (path.includes("/batch/")) return { ...batch, ...current, items: batch.items.slice(0, 1) };
      if (path.includes("/summary")) return {
        ...current, done_count: 1, answered_count: 0, skipped_count: 1,
      };
      if (path.endsWith("/progress")) return { personal: review, helpers: [] };
      return {};
    });
    write.mockResolvedValueOnce(saved("skip"));
    await act(async () => root.render(<LabelPage />));
    await click("Start labeling");
    if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
    await press("1");
    expect(host.textContent).toContain("0 answered · 1 skipped");
    const shortcut = host.querySelector('a[href="/grade/search"]');
    expect(Boolean(shortcut)).toBe(expected);
    if (waiting) expect(host.querySelector('[data-testid="label-summary-next-waiting"]')?.textContent).toContain(extra.title);
    if (expected) expect(shortcut?.textContent).toContain("Searches (2 left)");
    if (access !== "owner") expect(read.mock.calls.some(([path]) => path === searches)).toBe(false);
  });

test.each([{ batch_id: "label-cu-other" }, { answered_count: 3 }, { done_count: 2 },
  { skipped_count: -1, answered_count: 4 }, { total_items: 4 },
  { check_score: { checks_correct: 2, checks_total: 1 } },
])("an inconsistent summary cannot replace verified counts %#", async (invalid) => {
  const finished = { ...meta, completed_count: 3 };
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [finished] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return { ...batch, ...finished, already_completed: 3, items: [] };
    if (path.includes("/summary")) return {
      ...finished, done_count: 3, answered_count: 2, skipped_count: 1, used_for: "Unverified purpose",
      ...invalid,
    };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  await click("View summary");
  expect(host.textContent).toContain("Could not verify the totals");
  expect(host.textContent).not.toMatch(/Unverified purpose|2 of 1 right/);
});
const local = { uid: "first", origin: "http://127.0.0.1:8000", bearer: "local-fixture" };
const localPage = (session: typeof local | null) => (
  <LocalSearchSession.Provider value={session}><LabelPage /></LocalSearchSession.Provider>
);
test("practice uses the same page analytics as the signed-in inbox", async () => {
  const hooks = [usePageTracking, useScrollDepth, useEngagementTime];
  for (const hook of hooks) jest.mocked(hook).mockClear();
  read.mockResolvedValue({ batches: [] });
  await act(async () => root.render(localPage(local)));
  for (const hook of hooks) {
    expect(hook).toHaveBeenCalledTimes(1);
    expect(hook).toHaveBeenCalledWith({ pageType: "admin_grade" });
  }
});

async function startSearch(session: typeof local | null = local) {
  read.mockImplementation(async (path: string) => {
    if (path.endsWith(batchesPath(true))) return { batches: [meta, { ...meta, title: "Other batch", batch_id: "label-claim-v1" }] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return {
      ...batch,
      items: batch.items.map((item) => item.position === 3 ? item : { ...item, choices: ["preview", "skip"].map(choice) }),
    };
    if (path.includes("/summary")) return { ...meta, done_count: 3, answered_count: 2, skipped_count: 1 };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(localPage(session)));
  if (session) expect(host.textContent).not.toContain("Other batch");
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
}

test.each([
  { ...local, origin: "https://example.invalid" },
  { ...local, origin: "http://localhost.example.invalid" },
  { ...local, origin: "http://127.0.0.1:8000/proxy" },
  { ...local, uid: "second" },
  { ...local, bearer: "" },
])("invalid rehearsal blocks all reads and writes %#", async (session) => {
  mockSession = "regular-session";
  await act(async () => root.render(localPage(session)));
  expect(host.querySelector('[role="alert"]')?.textContent).toBe("Practice isn't available on this device right now.");
  expect(read).not.toHaveBeenCalled();
  expect(write).not.toHaveBeenCalled();
});

test("without a separate loopback session no query or skip can reach a regular API", async () => {
  await startSearch(null);
  expect(host.textContent).toContain("These choices are unavailable");
  expect(host.querySelector("input")).toBeNull();
  await press("1");
  await press("2");
  expect(write).not.toHaveBeenCalled();
});

test("the search is typed blind, revealed once, then judged by receipt only", async () => {
  let now = 0;
  jest.spyOn(document, "hasFocus").mockReturnValue(true);
  jest.spyOn(performance, "now").mockImplementation(() => now);
  write.mockImplementationOnce(async () => { now += 4200; return ok(preview); }).mockResolvedValue(saved("fits"));
  await startSearch();
  expect(host.textContent).toContain(typing.prompt);
  expect(host.textContent).toContain("Leave out personal details");
  expect(host.textContent).not.toContain(preview.first_title);
  expect(host.textContent).not.toContain("First result fits");
  for (const invalid of ["  ", " a ", "🌧", "x".repeat(151)]) {
    enter(invalid);
    expect(button("See first result").disabled).toBe(true);
  }
  enter("🌧".repeat(150));
  expect(button("See first result").disabled).toBe(false);
  const query = "how likely is rain";
  const input = enter(`  ${query}  `);
  await press("1", input);
  await press("1");
  await press("2");
  expect(write).not.toHaveBeenCalled();
  now += 900;
  await click("See first result");
  expect(write).toHaveBeenCalledTimes(1);
  expect(write).toHaveBeenCalledWith(`${local.origin}/api/admin/ranking/label/search-preview`, local.bearer,
    expect.objectContaining({ method: "POST", cache: "no-store", redirect: "error", credentials: "omit" }));
  expect(JSON.parse(write.mock.calls[0][2].body)).toEqual({ ...previewRow, query });
  expect(host.querySelector("input")).toBeNull();
  expect(host.textContent).toContain(preview.first_title);
  expect(host.textContent).toContain(query);
  expect(host.textContent).toContain("0 saved");
  now += 1200;
  await click("First result fits");
  expect(write).toHaveBeenNthCalledWith(2, `${local.origin}/api/admin/ranking/label/answers`, local.bearer,
    expect.objectContaining({ method: "POST", cache: "no-store", redirect: "error", credentials: "omit" }));
  expect(JSON.parse(write.mock.calls[1][2].body)).toEqual({
    ...previewRow, note: null, answer: "fits", expert: false,
    elapsed_ms: 2100, preview_receipt: preview.receipt,
  });
  expect(host.textContent).not.toContain(query);
  expect(host.querySelector("input")!.value).toBe("");
  expect(host.textContent).toContain("1 saved");
  expect(JSON.stringify(window.localStorage)).not.toContain(query);
  expect(JSON.stringify(window.sessionStorage)).not.toContain(query);
});

test.each([
  [null, "I expected no results", "nothing"],
  [preview.first_title, "I expected no results", "nothing"],
  [null, "I expected a result", "miss"],
  [preview.first_title, "I expected another result", "miss"],
])("a missing or unsuitable result allows an honest verdict (%s, %s)", async (first_title, label, verdict) => {
  write.mockResolvedValueOnce(ok({ ...preview, first_title })).mockResolvedValue(saved(verdict!));
  await startSearch();
  enter("any clouds");
  await click("See first result");
  if (first_title === null) {
    expect(host.textContent).toContain("No results found");
    expect(host.textContent).not.toContain("First result fits");
  }
  expect(host.textContent).not.toContain("Nothing fits");
  await click(label!);
  expect(JSON.parse(write.mock.calls[1][2].body)).toMatchObject({
    ...previewRow, note: null, answer: verdict, preview_receipt: preview.receipt,
  });
});

test.each([false, true])("skipping before or after reveal sends no note or receipt (revealed %s)", async (reveal) => {
  if (reveal) write.mockResolvedValueOnce(ok(preview));
  write.mockResolvedValue(saved("skip"));
  await startSearch();
  enter("anything goes");
  if (reveal) await click("See first result");
  await click("Skip");
  expect(write).toHaveBeenCalledTimes(reveal ? 2 : 1);
  expect(host.textContent).toContain("0 saved · 1 skipped");
  expect(write.mock.calls[reveal ? 1 : 0][0]).toBe(`${local.origin}/api/admin/ranking/label/answers`);
  expect(JSON.parse(write.mock.calls[reveal ? 1 : 0][2].body)).toEqual({
    ...previewRow, expert: false, note: null, elapsed_ms: expect.any(Number), answer: "skip",
  });
});

test("rejects bad previews and stale receipts without showing error bodies or saving a verdict", async () => {
  await startSearch();
  enter("weekend weather");
  const error = { ok: false, status: 422, text: async () => "private error" };
  for (const response of [
    error, ok({ ...preview, item_key: "other" }), ok({ ...preview, position: 2 }),
    ok({ ...preview, batch_id: "other" }), ok({ ...preview, receipt: "bad" }),
    ok({ ...preview, first_title: "\u200b" }), ok({ ...preview, first_title: "<empty><missing>" }),
    ok({ ...preview, first_title: undefined }), ok({ ...preview, first_title: " " }),
  ]) {
    write.mockResolvedValueOnce(response);
    await click("See first result");
    expect(host.textContent).toContain("Try again or skip");
    expect(host.textContent).not.toContain("private error");
    expect(host.textContent).not.toContain(preview.first_title);
  }
  expect(write.mock.calls.every(([url]) => url.endsWith("/search-preview"))).toBe(true);
  write.mockResolvedValueOnce(ok(preview)).mockResolvedValueOnce({ ...error, status: 409 });
  await click("See first result");
  await click("I expected another result");
  expect(host.textContent).toContain("This result expired");
  expect(host.textContent).not.toContain("First result fits");
  expect(host.textContent).toContain("0 saved");
});

test.each(["skip", "account change"])("ignores a late preview after %s", async (action) => {
  let complete!: (value: unknown) => void;
  write.mockReturnValueOnce(new Promise((resolve) => { complete = resolve; })).mockResolvedValue(saved("skip"));
  await startSearch();
  const input = enter("morning rain");
  await click("See first result");
  expect(input.disabled).toBe(true);
  if (action === "skip") {
    await click("Skip");
  } else {
    mockUid = "second";
    await act(async () => root.render(localPage({ ...local, uid: mockUid })));
  }
  expect(write.mock.calls[0][2].signal.aborted).toBe(true);
  await act(async () => complete(ok(preview)));
  expect(input.isConnected).toBe(false);
  expect(host.textContent).not.toContain(preview.first_title);
});

test("mixed assignments use only local routes and require matching confirmations before advancing", async () => {
  mockSession = "regular-session";
  await startSearch();
  write.mockResolvedValueOnce(ok(preview));
  enter("cloudy tomorrow");
  await click("See first result");
  for (const response of [ok(), ok(null), saved("skip"), ok({ ...previewRow, answer: "fits", position: 2, status: "ok" })]) {
    write.mockResolvedValueOnce(response);
    await click("First result fits");
    expect(host.textContent).toContain("Could not verify this answer");
    expect(host.textContent).toContain("0 saved");
  }
  write.mockResolvedValueOnce(saved("fits"))
    .mockResolvedValueOnce(ok({ ...previewRow, status: "ok", item_key: "second", position: 2, answer: "skip" }))
    .mockResolvedValueOnce(ok({ ...previewRow, status: "ok", item_key: "third", position: 3, answer: "a" }));
  await click("First result fits");
  await click("Skip");
  expect(host.querySelector("input")).toBeNull();
  await press("1");
  expect(host.textContent).toContain("2 answered · 1 skipped");
  expect(host.textContent).not.toContain("coins");
  expect(read.mock.calls.some(([url]) => url.includes("/summary?"))).toBe(true);
  for (const [url, bearer, options] of [...read.mock.calls, ...write.mock.calls]) {
    expect(url.startsWith(local.origin + "/api/admin/ranking/label/")).toBe(true);
    expect(url).not.toContain("/progress");
    expect(bearer).toBe(local.bearer);
    expect(options).toMatchObject({ cache: "no-store", redirect: "error", credentials: "omit" });
  }
});

const pastItem = {
  ...batch.items[0], kind: "keep_fix_drop" as const, prompt: "Review a finished card",
  choices: ["great", "good", "meh", "bad", "skip"].map(choice),
  card: { title: "An invented past play", category: "Daily", date_line: "2024-05-01",
    what_to_check: [], headline: null, outcomes: [] },
};

async function startPlayed(day: string, session: typeof local | null) {
  read.mockImplementation(async (path: string) => {
    if (path.endsWith(batchesPath(true))) return { batches: [meta] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return {
      ...batch, items: [{ ...pastItem, card: { ...pastItem.card, date_line: day } }, ...batch.items.slice(1)],
    };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(localPage(session)));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
}

test.each(["Great", "Good", "Meh", "Bad", "Skip"])("played card saves %s once on loopback", async (label) => {
  await startPlayed("2024-05-01", local);
  write.mockResolvedValue(saved(label.toLowerCase()));
  await press("1");
  expect(write).not.toHaveBeenCalled();
  expect(host.querySelector("input")).toBeNull();
  await click(label);
  if (label === "Bad" || label === "Meh") {
    expect(write).not.toHaveBeenCalled();
    await click("Change rating");
    await click(label);
    await click(label === "Bad" ? "Too obvious" : "Save without a reason");
  }
  expect(write).toHaveBeenCalledTimes(1);
  expect(write.mock.calls[0][0]).toBe(local.origin + "/api/admin/ranking/label/answers");
  expect(JSON.parse(write.mock.calls[0][2].body)).toEqual({
    ...previewRow, note: null, answer: label.toLowerCase(), elapsed_ms: expect.any(Number),
    expert: false, ...(label === "Bad" ? { played_reason: "too_obvious" } : {}),
  });
});

test.each(["2024-05-02", "2024-05-03", "2024-02-30", "", "not a day", "2024-05-01"])("hides unavailable played cards %s", async day => {
  await startPlayed(day, day === "2024-05-01" ? null : local);
  expect(host.textContent).not.toContain(pastItem.card.title);
  expect(host.textContent).toContain("unavailable");
  await press("2");
  expect(write).not.toHaveBeenCalled();
});

test("past means the Pacific day has ended", () => {
  const { pastPlay } = jest.requireActual("@/components/admin/PlayedCardTask");
  expect(pastPlay(pastItem, new Date("2024-05-02T06:59:59Z"))).toBe(false);
  expect(pastPlay(pastItem, new Date("2024-05-02T07:00:00Z"))).toBe(true);
});

test("personal progress shows verification, misses, and unpaid work without assuming a first payment", async () => {
  const personal = {
    ...helper, effects: [...review.effects].reverse(),
    earnings: { ...helper.earnings, last_paid_at: null },
  };
  read.mockResolvedValue({ personal, helpers: [] });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).toContain("1 miss on checked facts");
  expect(host.textContent).not.toContain("awaiting verification");
  expect(host.textContent!.indexOf("Search match tested")).toBeLessThan(host.textContent!.indexOf("Clearer chart"));
  expect(host.textContent).toContain("No payment recorded yet");
  expect(host.textContent).toContain("Unpaid balance");
  expect(host.textContent).not.toContain("Since last payment");
  expect(host.textContent).not.toContain("Record as paid");
});

test.each(["visibility", "history"])("returning by %s refreshes a helper's balance without a write", async (kind) => {
  const before = { ...helper, settlement_id: null };
  const cleared = sample("");
  const after = {
    ...before, earnings: { ...before.earnings, unpaid: cleared, since_payment: cleared },
  };
  read.mockResolvedValueOnce({ personal: before, helpers: [] })
    .mockResolvedValueOnce({ personal: after, helpers: [] })
    .mockRejectedValue(new Error("offline"));
  await act(async () => root.render(<LabelProgress expanded />));
  const heading = () => host.querySelector("summary")?.textContent;
  expect(heading()).toContain(payment);
  const visibility = jest.spyOn(document, "visibilityState", "get");
  const returnToInbox = async () => {
    visibility.mockReturnValue("hidden");
    await act(async () => {
      if (kind === "history") window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true }));
      else document.dispatchEvent(new Event("visibilitychange"));
    });
    visibility.mockReturnValue("visible");
    await act(async () => {
      if (kind === "history") window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
      document.dispatchEvent(new Event("visibilitychange"));
    });
  };
  await returnToInbox();
  expect(read).toHaveBeenCalledTimes(2);
  expect(heading()).not.toContain(payment);
  expect(heading()).toContain(new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" })
    .format(cleared.cents / 100));
  expect(host.textContent).not.toContain("Record as paid");
  await returnToInbox();
  expect(host.textContent).toContain("Progress unavailable");
  expect(heading()).toBeUndefined();
  expect(write).not.toHaveBeenCalled();
});

test("returning to the owner tab preserves a confirmation and never records it", async () => {
  mockAccess = "owner";
  read.mockResolvedValue(progress);
  await act(async () => root.render(<LabelProgress expanded />));
  await click("Record as paid");
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
  });
  expect(read).toHaveBeenCalledTimes(1);
  expect(button("Yes, record payment")).toBeTruthy();
  expect(write).not.toHaveBeenCalled();
});

test("a flag update can coexist with no results from assigned work", async () => {
  read.mockImplementation(async (path: string) => {
    if (path.endsWith("/progress")) return { personal: { ...review, effects: [] }, helpers: [] };
    if (path === batchesPath(true)) return { batches: [meta], flagged_changes: [
      { title: "Rain at the harbor", day: "2024-02-29", action: "fix", change: "changed" },
    ] };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).toContain("The card changed later.");
  expect(host.textContent).toContain("No changes from these answers yet.");
  expect(host.textContent).not.toContain("No changes to report yet.");
  expect(write).not.toHaveBeenCalled();
});

test("a real zero is distinct from unknown and empty history", async () => {
  const personal = {
    ...review, facts: { correct: 0, total: 2 }, consistency: { correct: 0, total: 0 },
    earnings: { ...helper.earnings, unpaid: sample(""), since_payment: sample("") },
  };
  read.mockResolvedValue({ personal, helpers: [] });
  await act(async () => root.render(<LabelProgress expanded />));
  expect(host.textContent).toContain("0 of 2 · 0%");
  expect(host.textContent).toContain("No repeats yet");
  expect(host.textContent).toContain("2 misses on checked facts");
  expect(host.textContent).toContain("Since last payment");
  expect(host.textContent).not.toContain("coins");
  expect(host.textContent).not.toContain("Earnings are unavailable");
});

test("local progress is opt-in, personal only, and cannot record a payment or fall through on failure", async () => {
  mockAccess = "owner";
  mockSession = "unused-ordinary";
  const path = local.origin + "/api/admin/ranking/label/progress?personal_only=true";
  let ok = true;
  read.mockImplementation(async (url: string) => {
    if (url.endsWith(batchesPath(true))) return { batches: [meta] };
    if (url === path && ok) return progress;
    throw Error("private error");
  });
  await act(async () => root.render(localPage(local)));
  expect(read.mock.calls).toHaveLength(1);
  expect(host.textContent).not.toContain("Your weekly picks");
  await click("View local progress");
  expect(read.mock.calls).toHaveLength(2);
  expect(read).toHaveBeenLastCalledWith(path, local.bearer, expect.objectContaining({
    cache: "no-store", redirect: "error", credentials: "omit", referrerPolicy: "no-referrer",
  }));
  expect(host.textContent).toContain("4 of 5");
  expect(host.textContent).toContain("Practice on this device is unpaid. Your answers stay here.");
  expect(host.textContent).not.toContain("Earnings");
  expect(host.textContent).not.toContain(helper.label);
  expect(host.textContent).not.toContain(payment);
  expect(host.textContent).not.toContain("Record as paid");
  ok = false;
  await click("Refresh local progress");
  expect(read.mock.calls).toHaveLength(3);
  expect(read.mock.calls[2][0]).toBe(path);
  expect(host.textContent).toContain("Local progress unavailable.");
  expect(host.textContent).not.toContain("private error");
  expect(host.textContent).not.toContain("4 of 5");
  expect(write).not.toHaveBeenCalled();
});

test("practice explains privacy and pay before opening progress and never shows a balance", async () => {
  read.mockResolvedValueOnce({ batches: [meta] }).mockResolvedValueOnce({ personal: helper });
  await act(async () => root.render(localPage(local)));
  expect(host.textContent).toContain("Practice on this device is unpaid. Your answers stay here.");
  await click("View local progress");
  expect(host.textContent).toContain("4 of 5");
  expect(host.textContent).not.toMatch(/Earnings|Unpaid balance|Since last payment|Record as paid/);
  expect(host.textContent).not.toContain(payment);
  expect(write).not.toHaveBeenCalled();
});

test("local progress shows complete groups alongside a partial group and clears old scores on refresh", async () => {
  const personal = { ...review, facts: { correct: 17, total: 23 } };
  read.mockResolvedValueOnce({ batches: [meta] })
    .mockResolvedValueOnce({ personal: { ...personal, fact_windows: { recent: 8, previous: 7 } } })
    .mockResolvedValueOnce({ personal });
  await act(async () => root.render(localPage(local)));
  await click("View local progress");
  expect(host.textContent).toContain(factGroups);
  expect(host.textContent).toContain("8 of 10 correct");
  expect(host.textContent).toContain("7 of 10 correct");
  await click("Refresh local progress");
  expect(host.textContent).not.toContain(factGroups);
  expect(host.textContent).toContain("17 of 23");
  expect(write).not.toHaveBeenCalled();
});

test("local practice stays private even if offline counts are present", async () => {
  read.mockResolvedValueOnce({ batches: [meta] })
    .mockResolvedValueOnce({ personal: { ...review, trial_counts: trials } })
    .mockResolvedValueOnce({ personal: review });
  await act(async () => root.render(localPage(local)));
  expect(host.textContent).not.toContain(offlineTests);
  await click("View local progress");
  expect(host.textContent).not.toContain(offlineTests);
  await click("Refresh local progress");
  expect(host.textContent).not.toContain(offlineTests);
  expect(host.textContent).toContain("4 of 5");
  expect(write).not.toHaveBeenCalled();
});

test("account change discards late local progress", async () => {
  let finish!: (r: typeof progress) => void;
  read.mockImplementation(async (url: string) => {
    if (url.endsWith(batchesPath(true))) return { batches: [meta] };
    return new Promise((resolve) => { finish = resolve; });
  });
  await act(async () => root.render(localPage(local)));
  await click("View local progress");
  mockUid = "second";
  await act(async () => root.render(localPage({ ...local, uid: mockUid })));
  await act(async () => finish(progress));
  expect(host.textContent).not.toContain("4 of 5");
  expect(host.textContent).toContain("View local progress");
});

test.each(["0", "2024-02-31T12:00:00Z", "2024-02-08T00:00:00"])(
  "an invalid or ambiguous payment date cannot authorize a settlement (%s)", async (last_paid_at) => {
    mockAccess = "owner";
    read.mockResolvedValue({ personal: review, helpers: [{ ...helper, earnings: { ...helper.earnings, last_paid_at } }] });
    await act(async () => root.render(<LabelProgress expanded />));
    expect(host.textContent).toContain("Progress unavailable");
    expect(host.textContent).not.toContain("Record as paid");
  },
);

test.each([
  [3, 2, 2, "2 of 2 checks right"],
  [3, 0, 2, "0 of 2 checks right"],
  [2, 1, 1, null],
  [3, 0, 0, null],
  [3, 1, 4, null],
  [3, 2, 1, null],
  [3, -1, 2, null],
  [3, 1, 1.5, null],
  [4, 1, 2, null],
] as const)("only a finished ordinary set shows its own valid hidden checks %#",
  async (completed_count, checks_correct, checks_total, line) => {
    const existing = { ...meta, batch_id: "label-claim-v1", title: "Check a claim", completed_count,
      check_score: { checks_correct, checks_total } };
    read.mockImplementation(async (path: string) => {
      if (path === batchesPath(true)) return { batches: mockUid === "first" ? [existing] : [meta] };
      if (path.endsWith("/progress")) return { personal: { ...review, facts: { correct: 0, total: 0 } }, helpers: [] };
      throw Error("Unexpected read");
    });
    await act(async () => root.render(<LabelPage />));
    const text = button(existing.title).textContent;
    if (line) {
      expect(text).toContain(line);
      expect(host.querySelector("summary")?.textContent).toContain("No checks yet");
    } else expect(text).not.toContain("checks right");
    mockUid = "second";
    await act(async () => root.render(<LabelPage />));
    expect(host.textContent).not.toContain("checks right");
    expect(write).not.toHaveBeenCalled();
  },
);

test("assigned row, final check score and prior flags stay with the signed-in reviewer", async () => {
  const used_for = "Your choices help editors compare collections.";
  const updates = [
    { title: "Port rainfall", day: "2024-02-29", action: "fix", change: "changed" },
    { title: "Ferry delays", day: "2024-03-01", action: "drop", change: "removed" },
    { title: "Invalid date", day: "2024-02-31", action: "fix", change: "changed" },
    { title: "Invalid flag", day: "2024-03-01", action: "dull", change: "changed" },
    { title: "\u200b", day: "2024-03-01", action: "drop", change: "removed" },
    { title: "...", day: "2024-03-01", action: "fix", change: "removed" },
    { title: "<missing>", day: "2024-03-01", action: "fix", change: "removed" },
  ];
  const assigned = { ...meta, used_for, completed_count: 3, answered_count: 2, skipped_count: 1,
    check_score: { checks_correct: 1, checks_total: 1, accuracy_pct: 100 } };
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return mockUid === "first"
      ? { batches: [assigned], flagged_changes: updates }
      : { batches: [meta], flagged_changes: [] };
    if (path.endsWith("/progress")) return { personal: review, helpers: [] };
    if (path.includes("/batch/")) return { ...batch, ...assigned, already_completed: 3, items: [] };
    if (path.includes("/summary")) return {
      ...assigned, done_count: 3, answered_count: 2, skipped_count: 1,
      check_score: { checks_correct: 1, checks_total: 1, accuracy_pct: 100 },
    };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).toContain(used_for);
  expect(button(meta.title).textContent).toContain("2 answered · 1 skipped");
  expect(button(meta.title).textContent).toContain("1 of 1 checks right");
  expect(host.textContent).toContain("Updates on cards you flagged (2)");
  expect(host.textContent).toContain("You chose Fix on Feb 29, 2024. The card changed later.");
  expect(host.textContent).toContain("You chose Drop on Mar 1, 2024. It later left Discover.");
  expect(host.textContent).not.toMatch(/Invalid date|Invalid flag|<missing>/);
  await click("View summary");
  expect(host.textContent).toContain("2 answered · 1 skipped");
  expect(host.textContent).toContain("Fact checks · 1 of 1 right");
  expect(host.textContent).toContain(used_for);
  expect(host.textContent).toContain("Port rainfall");
  expect(host.textContent).toContain("A test can show an improvement before it reaches readers");
  mockUid = "second";
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).not.toMatch(/Port rainfall|Ferry delays|2 answered/);
  expect(write).not.toHaveBeenCalled();
});

test.each(["fix", "dull"])("assigned %s sends no text and Skip stays separate", async (answer) => {
  const options = ["keep", "fix", "dull", "drop", "skip"].map(choice);
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [meta] };
    if (path.endsWith("/progress")) return { personal: review, helpers: [] };
    if (path.includes("/batch/")) return {
      ...batch, items: batch.items.map(item => ({ ...item, choices: options })),
    };
    throw Error("Unexpected read");
  });
  write.mockResolvedValue(saved(answer));
  await act(async () => root.render(<LabelPage />));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  expect(button("skip").className).toContain("col-span-2");
  expect(host.querySelector('[data-testid="label-add-note-link"]')).toBeNull();
  await click(answer);
  expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();
  expect(write).toHaveBeenCalledTimes(1);
  expect(JSON.parse(write.mock.calls[0][2].body)).toMatchObject({ answer, note: null });
});

test("unpaid must match the amount since payment and cannot exceed the lifetime total", async () => {
  mockAccess = "owner";
  for (const inconsistent of [{ unpaid: sample("mismatch") }, { all_time: sample("x") }]) {
    read.mockResolvedValueOnce({ personal: review, helpers: [{
      ...helper, earnings: { ...helper.earnings, ...inconsistent },
    }] });
    mockSession += "changed";
    await act(async () => root.render(<LabelProgress expanded />));
    expect(host.textContent).toContain("Progress unavailable");
    expect(host.textContent).not.toContain("Record as paid");
  }
});


test("readable non-English titles and threshold choices are retained", () => {
  expect(hasLabelText("海岸に雨が降る？")).toBe(true);
  expect(hasLabelText("<1%")).toBe(true);
  expect(hasLabelText("<hidden> rain")).toBe(true);
});

test.each([
  { kind: "keep_fix_drop", card: { title: "\u200b", headline: "..." } },
  { kind: "compare_pair", card: { card_a: side, card_b: { title: "<empty>\u200b<missing>" } } },
  { kind: "compare_pair", card: { card_a: { title: "..." }, card_b: side } },
])("a stale card with no words cannot be answered by a tap or shortcut %#", async ({ kind, card }) => {
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [meta] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return {
      ...batch, items: [{ ...batch.items[0], kind, card: { ...card, what_to_check: [], outcomes: [] }, choices: [choice("keep")] }],
    };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  await press("1");
  expect(write).not.toHaveBeenCalled();
  expect(host.textContent).toContain("This card is missing its wording");
  expect(host.textContent).not.toContain("<empty>");
  await click("Back to inbox");
  expect(host.textContent).toContain(meta.title);
});

test.each([
  { query: "<empty>", titles: [], held: true },
  { query: "When is <missing> due?", titles: [], held: true },
  // Count the same playable titles as the Searches page after it strips the markers.
  { query: "Harbor arrival", titles: ["Arrival of <missing>"], held: false },
  { query: "Harbor arrival", titles: ["<missing> T.B.D."], held: true },
  { query: "Harbor arrival", titles: ["ＴＢＤ"], held: true },
  { query: "Harbor arrival", titles: ["TBD Harbor opens"], held: false },
  { query: "Harbor arrival", titles: ["<skipped>"], held: true },
  { query: "Harbor arrival", titles: ["Mist forecast", "<skipped>"], held: false },
  { query: "Harbor arrival", titles: [], held: false },
])("withheld searches do not count as waiting or answered %#", async ({ query, titles, held }) => {
  mockAccess = "owner";
  mockSession = "signed-in-fixture";
  const current = { ...meta, total_items: 1 };
  const items = [
    { item_key: "one", query: "<empty>", cards: [] },
    { item_key: "two", query, cards: titles.map((title, id) => ({ title, id, card_id: String(id), kind: "market" })) },
  ];
  read.mockImplementation(async (path: string) => {
    if (path === "/api/admin/ranking/search-eval") return { total: 3, graded: 1, items };
    if (path === batchesPath(true) + "&fun_compare=1" + (held ? "" : "&waiting_links=searches")) return { batches: [current] };
    if (path.includes("/batch/")) return { ...batch, ...current, items: batch.items.slice(0, 1) };
    if (path.includes("/summary")) return { ...current, done_count: 1, answered_count: 0, skipped_count: 1 };
    if (path.endsWith("/progress")) return { personal: review, helpers: [] };
    return {};
  });
  write.mockResolvedValueOnce(saved("skip"));
  await act(async () => root.render(<LabelPage />));
  const row = host.querySelector('[data-testid="label-inbox-searches-row"]');
  expect(row?.textContent).toContain(held ? "2 on hold" : "1 on hold");
  expect(row?.textContent).not.toContain("Done");
  expect(row?.closest('[data-testid="label-inbox-finished"]')).toBeNull();
  if (held) expect(row?.textContent).not.toContain("left");
  else expect(row?.textContent).toContain("1 left");
  expect(host.textContent).not.toContain("Harbor arrival");
  await click("Start labeling");
  if (host.querySelector('[data-testid="label-pre-card-guide"]')) await click("Start cards");
  await press("1");
  expect(host.textContent).toContain("0 answered · 1 skipped");
  if (held) expect(host.querySelector('a[href="/grade/search"]')).toBeNull();
  else expect(host.textContent).toContain("Searches (1 left)");
  expect(write).toHaveBeenCalledTimes(1);
});

test("an inbox with only withheld searches has no empty set to start", async () => {
  mockAccess = "owner";
  mockSession = "signed-in-fixture";
  read.mockImplementation(async (path: string) => {
    if (path === "/api/admin/ranking/search-eval") {
      return { total: 2, graded: 1, items: [{ item_key: "one", query: "<empty>", cards: [] }] };
    }
    if (path === batchesPath(true) + "&fun_compare=1") return { batches: [] };
    if (path.endsWith("/progress")) return { personal: review, helpers: [] };
    return {};
  });
  await act(async () => root.render(<LabelPage />));
  const row = host.querySelector('[data-testid="label-inbox-searches-row"]');
  expect(row?.textContent).toContain("1 on hold");
  expect(row?.closest('[data-testid="label-inbox-waiting"]')).toBeNull();
  expect(host.querySelector('a[href="/grade/search"]')).toBeNull();
  expect(host.textContent).not.toContain("Start cards");
  expect(write).not.toHaveBeenCalled();
});


test("the first marked set leads even when an assignment is waiting", async () => {
  const batches = ["label-game-cards-v1", "label-cu-sample"].map((batch_id, i) => ({
    ...meta, batch_id, title: i ? "Assigned set" : "Game cards", used_for: "Which cards to keep.",
    total_items: 4, completed_count: 0, place: i + 1, record_only: false, start_here: !i,
  }));
  read.mockImplementation(async (path: string) => path === batchesPath(true)
    ? { batches, inbox_order: batches.map(({ batch_id, ...marks }) => ({ ...marks, id: batch_id })) }
    : progress);
  await act(async () => root.render(<LabelPage />));
  const rows = host.querySelectorAll('[data-testid="label-inbox-waiting"] button');
  expect(rows).toHaveLength(2);
  expect(rows[0].textContent).toContain("Start here");
  expect(rows[0].textContent).toContain("Game cards");
  expect(rows[0].textContent).toContain("Which cards to keep.");
  expect(rows[1].textContent).toContain("Assigned set");
  expect(host.textContent?.match(/Start here/g)).toHaveLength(1);
  expect(host.textContent).not.toContain("Searches");
  expect(host.textContent).not.toContain("Rodeo cards in play");
});

function ownerQueue(ids: string[]) {
  mockAccess = "owner";
  mockSession = ids.includes("searches") ? "signed-in-fixture" : "";
  const optional = { ...meta, batch_id: "label-game-cards-v1", title: "Extra cards", completed_count: 1, start_here: true };
  const past = { ...meta, batch_id: "completed", title: "Old cards", completed_count: 3 };
  const ordinary = { ...meta, batch_id: "label-guess-ideas-v1-01", title: "Fresh cards" };
  // The order also includes links, and can differ from the list of batches.
  const batches = [optional, past, meta, ordinary].filter(b => ids.includes(b.batch_id));
  read.mockImplementation(async (path: string) => {
    if (path === "/api/admin/ranking/search-eval") return { total: 2, graded: 1, items: [] };
    if (path.includes("/batches")) return {
      grader: "owner-1",
      batches,
      inbox_order: ids.map((id, i) => ({ id, place: i + 1, start_here: i === 0, record_only: false })),
    };
    if (path.includes("/batch/")) return { ...batch, grader: "owner-1", batch_id: path.split("/").pop() };
    return path.endsWith("/progress") ? progress : {};
  });
  return { optional, past };
}

test.each([
  ["label-cu-example", "Review", "Start labeling"],
  ["label-guess-ideas-v1-01", "Fresh cards", "Start cards"],
])("an optional first row passes its marker and action to %s", async (id, title, action) => {
  ownerQueue(["label-game-cards-v1", "completed", id, "searches"]);
  await act(async () => root.render(<LabelPage />));
  expect(host.querySelector('[data-testid="label-inbox-waiting"]')?.textContent).toContain("Start here" + title);
  expect(host.textContent?.match(/Start here/g)).toHaveLength(1);
  await click(action);
  expect(read.mock.calls.filter(([path]) => path.includes("/batch/")).map(([path]) => path))
    .toEqual(["/api/admin/ranking/label/batch/" + id]);
  expect(write).not.toHaveBeenCalled();
});

test("an optional first row can yield to a link and still be selected deliberately", async () => {
  const { optional, past } = ownerQueue(["label-game-cards-v1", "searches", "label-cu-example", "completed"]);
  await act(async () => root.render(<LabelPage />));
  expect(host.querySelector('[data-testid="label-inbox-searches-row"]')?.textContent).toContain("Start hereSearches");
  expect(host.querySelector('[data-testid="label-linked-start"]')?.getAttribute("href")).toBe("/grade/search");
  await click(optional.title);
  expect(host.querySelector('[data-testid="label-linked-start"]')).toBeNull();
  expect(button("Continue (2 left)")).toBeTruthy();
  await click(past.title);
  expect(button("View summary").dataset.summaryFor).toBe(past.batch_id);
  expect(write).not.toHaveBeenCalled();
});

test("when only optional work and past summaries remain there is no assignment", async () => {
  const { past } = ownerQueue(["label-game-cards-v1", "completed"]);
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).toContain("Extra grading is optional.");
  expect(host.textContent).not.toMatch(/Start here|Continue \(|Start cards|View summary/);
  await click(past.title);
  expect(button("View summary").dataset.summaryFor).toBe(past.batch_id);
  expect(write).not.toHaveBeenCalled();
});

test("a linked Search set stays between ordinary sets in the order the server sent", async () => {
  mockAccess = "owner";
  mockSession = "signed-in-fixture";
  const batches = ["first", "second"].map(id => ({
    ...meta, batch_id: id, title: id, completed_count: 0, total_items: 2,
  }));
  read.mockImplementation(async (path: string) => {
    if (path === "/api/admin/ranking/search-eval") return { total: 3, graded: 2, items: [] };
    if (path === batchesPath(true) + "&fun_compare=1&waiting_links=searches") return {
      batches,
      inbox_order: ["second", "searches", "discover", "first"].map((id, i) => ({
        id, place: i + 1, start_here: i === 0, record_only: false,
        ...(id === "discover" ? { title: "Discover cards", finished: false } : {}),
      })),
    };
    return path.endsWith("/progress") ? progress : {};
  });
  await act(async () => root.render(<LabelPage />));
  const group = host.querySelector('[data-testid="label-inbox-waiting"]')!;
  const rows = group.querySelectorAll("button,a");
  expect(rows).toHaveLength(4);
  expect(rows[2].textContent).toContain("Discover cards");
  expect(rows[0].textContent).toContain("second");
  expect(rows[0].textContent).toContain("Start here");
  expect(rows[1].getAttribute("href")).toBe("/grade/search");
  expect(rows[3].textContent).toContain("first");
  expect(group.textContent?.match(/Start here/g)).toHaveLength(1);
});


test("assigned and paired titles follow every shared no-words case", () => {
  const cases = JSON.parse(readFileSync(resolve(__dirname, "../../../shared/text/no_words_cases_call379.json"), "utf8"));
  expect(cases.length).toBeGreaterThanOrEqual(53);
  for (const { subject, no_words } of cases) {
    expect(hasLabelText(subject)).toBe(!no_words);
    for (const item of [
      { kind: "assigned_card", card: { title: subject } },
      { kind: "compare_pair", card: { card_a: side, card_b: { title: subject } } },
    ]) expect(hasCardWords(item as UnifiedLabelItem)).toBe(!no_words);
  }
  expect(hasLabelText("<3.5>")).toBe(true);
});

test("a reopened all-skip wording set explains the purpose without claiming any wording", async () => {
  const complete = { ...meta, title: "Search wording", completed_count: 3, answered_count: 0,
    skipped_count: 3, used_for: "Your wording helps test Search." };
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true)) return { batches: [complete] };
    if (path.endsWith("/progress")) return progress;
    if (path.includes("/batch/")) return { ...batch, ...complete, already_completed: 3, items: [] };
    if (path.includes("/summary")) return { ...complete, done_count: 3 };
    throw Error("Unexpected read");
  });
  await act(async () => root.render(<LabelPage />));
  await click("View summary");
  expect(host.textContent).toContain("0 answered · 3 skipped");
  expect(host.textContent).toContain("No wording was submitted.");
  expect(host.textContent).not.toContain(complete.used_for);
  expect(host.textContent).toContain("Skips saved.");
});

test("a linked recommendation takes precedence over default cards until the reviewer selects a set", async () => {
  mockAccess = "owner";
  mockSession = "signed-in-fixture";
  read.mockImplementation(async (path: string) => {
    if (path === "/api/admin/ranking/search-eval") return { total: 1, graded: 0, items: [] };
    if (path.includes("/batches")) return { batches: [meta], inbox_order: [
      { id: "searches", place: 1, record_only: false, start_here: true },
      { id: meta.batch_id, place: 2, record_only: false, start_here: false },
    ] };
    return path.endsWith("/progress") ? progress : {};
  });
  await act(async () => root.render(<LabelPage />));
  expect(host.querySelector('[data-testid="label-linked-start"]')?.getAttribute("href")).toBe("/grade/search");
  await click(meta.title);
  expect(host.querySelector('[data-testid="label-linked-start"]')).toBeNull();
  expect(button("Start labeling")).toBeTruthy();
});

test("weekly reports survive a session renewal and close on an account switch", async () => {
  mockAccess = "owner";
  read.mockImplementation(async (path: string) => path.includes("/batches") ? { batches: [] } : progress);
  await act(async () => root.render(<LabelPage />));
  const requests = read.mock.calls.length;
  await click("Your weekly picks");
  const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { value: [{ size: 180, text: async () => JSON.stringify({
    version: 1, week_start: "2024-04-01", as_of: "2024-04-04", great: 21, judgments: 53,
    lessons: [], comparison: null,
  }) }] });
  await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
  expect(host.textContent).toContain("21 Great");
  expect(read.mock.calls).toHaveLength(requests);
  mockSession = "renewed-fixture";
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).toContain("21 Great");
  expect(host.querySelector('input[type="file"]')).toBe(input);
  expect(write).not.toHaveBeenCalled();
  mockUid = "second";
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).not.toContain("21 Great");
  mockAccess = "admin";
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).not.toContain("Your weekly picks");
});

test.each([401, 403, 503, 200])("an old list response (%i) cannot close or replace the renewed inbox", async (status) => {
  mockSession = "older";
  mockAccess = "owner";
  let finish!: () => void;
  read.mockImplementation(async (path: string, token: string) => {
    if (!path.includes("/batches")) return progress;
    if (token === "older") {
      return new Promise((resolve, reject) => {
        finish = () => status === 200 ? resolve({ batches: [] }) : reject(new AdminApiError(status, ""));
      });
    }
    return { batches: [{ ...meta, title: "Renewed fixture list" }] };
  });
  await act(async () => root.render(<LabelPage />));
  expect(finish).toBeDefined();
  mockSession = "newer";
  await act(async () => root.render(<LabelPage />));
  expect(host.textContent).toContain("Renewed fixture list");
  await act(async () => finish());
  expect(mockClear).not.toHaveBeenCalled();
  expect(host.textContent).toContain("Renewed fixture list");
  expect(host.textContent).not.toContain("Could not load labeling sets");
});

test.each([401, 403])("a rejection (%i) of the current inbox still clears access", async (status) => {
  mockSession = "current";
  read.mockImplementation(async (path: string) => {
    if (path.includes("/batches")) throw new AdminApiError(status, "");
    return progress;
  });
  await act(async () => root.render(<LabelPage />));
  expect(mockClear).toHaveBeenCalledWith({ rejected: true });
});


test("a damaged comparison set stays visible with a retry and never looks finished", async () => {
  mockAccess = "owner";
  mockSession = "signed-in-fixture";
  let restored = false;
  const title = "Which would you guess?";
  const batch_id = "label-fun-choice-v1";
  read.mockImplementation(async (path: string) => {
    if (path === batchesPath(true) + "&fun_compare=1") return {
      batches: [{
        ...meta, batch_id, title, surface: "label_fun_choice",
        total_items: restored ? 50 : 0, completed_count: restored ? 3 : 0,
        unavailable_reason: restored ? undefined : "Could not restore today's comparisons.",
      }],
      inbox_order: [{ id: batch_id, start_here: restored, record_only: false, place: 1 }],
    };
    return path.endsWith("/progress") ? progress : {};
  });
  await act(async () => root.render(<LabelPage />));
  const held = host.querySelector('[data-testid="comparison-unavailable"]');
  expect(held?.textContent).toContain(title);
  expect(held?.textContent).toContain("saved answers");
  expect(host.textContent).not.toContain("Nothing waiting");
  expect(host.textContent).not.toContain("Start cards");
  expect(host.textContent).not.toContain("0 left");
  restored = true;
  await act(async () => held!.querySelector("button")!.click());
  expect(host.querySelector('[data-testid="comparison-unavailable"]')).toBeNull();
  expect(host.textContent).toContain("47 left");
  expect(write).not.toHaveBeenCalled();
});
