/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchesPath, batchDetailPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let mockAccess = "owner";
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: mockAccess } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: mockAccess, secret: "", email: null }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn(),
}));
jest.mock("@/components/admin/LabelProgress", () => () => null);
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/adminFetch", () => ({
  AdminApiError: jest.requireActual("@/lib/adminFetch").AdminApiError,
  adminFetchJSON: jest.fn(), adminFetch: jest.fn(), isAdminAuthError: () => false,
}));
const read = adminFetchJSON as jest.Mock;
const write = adminFetch as jest.Mock;
const batch_id = "label-fun-choice-v1";
const surface = "label_fun_choice";
const meta = {
  batch_id, surface, question_kind: "compare_pair", title: "Which would you guess?",
  total_items: 4, completed_count: 0, example_count: 0, used_for: "Choose future guesses.",
};
const prompt = "Which would you be more excited to guess?";
const anchor = "Will the paper moon launch before spring?";
const companion = "Will the lilac train reach Sky Pier?";
const third = "Will the cloud museum open a second floor?";
const labels = ["Left", "Right", "Both are great", "Neither"];
const values = ["left", "right", "both", "neither"];
function side(label: string, titles: string[], prompt = "") {
  return { label, layout: "bare", titles, prompt, title: [prompt, ...titles].join("\n").trim() };
}
function fixture() {
  return {
    ...meta, already_completed: 0, examples: [],
    choices: values.map((value, i) => ({ value, label: labels[i], hint: "" })),
    items: [1, 2, 3, 4].map(position => {
      const group = position === 2 || position === 3;
      const swap = position > 2;
      const single = side(swap ? "Right" : "Left", [anchor], group ? "How likely is this?" : "");
      const other = side(swap ? "Left" : "Right", group ? [anchor, companion, third] : [companion],
        group ? "Which is more likely?" : "");
      return {
        item_key: "choice-" + String(position).repeat(64), position, kind: "compare_pair", prompt,
        card: { layout: "fun_choice", comparison_kind: group ? "presentation" : "market",
          card_a: swap ? other : single, card_b: swap ? single : other, what_to_check: [] },
      };
    }),
  };
}

let root: Root;
let host: HTMLElement;
let batch: ReturnType<typeof fixture>;
const render = () => act(async () => root.render(<LabelPage />));
const press = (key: string) => act(async () => {
  window.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
});
function tap(label: string) {
  const button = Array.from(host.querySelectorAll("button")).find(node => node.textContent?.startsWith(label));
  if (!button) throw Error("Missing " + label);
  return act(async () => button.click());
}
const choices = () => Array.from(host.querySelectorAll<HTMLButtonElement>("button[aria-keyshortcuts]"));
function receipt(request: RequestInit, overrides = {}) {
  return { ok: true, json: async () => ({ ...JSON.parse(String(request.body)), surface, status: "ok", ...overrides }) };
}
beforeEach(() => {
  mockAccess = "owner";
  host = document.createElement("main");
  document.body.appendChild(host);
  root = createRoot(host);
  jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  batch = fixture();
  read.mockReset().mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { batches: [{ ...meta, completed_count: batch.already_completed }] };
    if (path === batchDetailPath(batch_id)) return batch;
    if (path === batchSummaryPath(batch_id)) return { ...meta, done_count: 4, consistency: { matched: 1, compared: 2 } };
    throw Error("Unexpected request");
  });
  write.mockReset().mockImplementation(async (_url, _auth, request) => receipt(request));
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  jest.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

test("only the signed-in owner opts in and switching away drops the active pair", async () => {
  await render();
  expect(read.mock.calls[0][0]).toBe(batchesPath(true) + "&fun_compare=1");
  await tap("Start cards");
  expect(host.textContent).toContain(anchor);
  window.history.replaceState({}, "", "/grade/label?batch=" + batch_id);
  mockAccess = "admin";
  await render();
  expect(read.mock.calls.at(-1)[0]).toBe(batchesPath(true));
  expect(host.textContent).not.toContain(anchor);
  expect(host.textContent).not.toContain(meta.title);
  expect(host.textContent).not.toContain("Start cards");
  await press("1");
  expect(write).not.toHaveBeenCalled();
});

test("preserves both snapshots, all four choices, and the shared anchor even with sides swapped", async () => {
  Object.assign(batch.items[0], { prior_answer: "hidden", owner_answer: "hidden" });
  Object.assign(batch.items[0].card.card_a, { source: "hidden", subtitle: "hidden", preview_rows: [{ percent: 47 }] });
  await render();
  await tap("Start cards");
  expect(read).toHaveBeenCalledWith(batchDetailPath(batch_id), "", { cache: "no-store" });
  expect(host.querySelector("h1")?.textContent).toBe(prompt);
  expect(host.querySelector("input, textarea")).toBeNull();
  expect(host.querySelector(".sentry-block")).not.toBeNull();
  expect(host.textContent).not.toMatch(/hidden|47|%|repeat|check card/i);
  expect(choices().map(button => button.firstChild?.textContent)).toEqual(labels);
  expect(choices().every(button => button.className.includes("min-h-[52px]"))).toBe(true);
  const titles = (i: number) => Array.from(host.querySelectorAll(`#compare-side-${i} li`), li => li.textContent);
  expect(titles(0)).toEqual([anchor]);
  expect(titles(1)).toEqual([companion]);
  await tap("Left");
  expect(host.textContent).toContain("1 of 4 saved");
  expect(host.textContent).toContain("How likely is this?");
  expect(host.textContent).toContain("Which is more likely?");
  expect(titles(0)).toEqual([anchor]);
  expect(titles(1)).toEqual([anchor, companion, third]);
  await press("2");
  expect(titles(0)).toEqual([anchor, companion, third]);
  expect(titles(1)).toEqual([anchor]);
  await press("3");
  expect(titles(0)).toEqual([companion]);
  expect(host.textContent).not.toMatch(/repeat/i);
  await tap("Neither");
  expect(write).toHaveBeenCalledTimes(4);
  write.mock.calls.forEach(([path, , request], i) => {
    expect(path).toBe("/api/admin/ranking/label/answers");
    expect(request.method).toBe("POST");
    expect(JSON.parse(request.body)).toEqual({
      batch_id, position: i + 1, item_key: batch.items[i].item_key, answer: values[i], note: null, expert: true,
    });
  });
  expect(read).toHaveBeenCalledWith(batchSummaryPath(batch_id), "", { cache: "no-store" });
  expect(host.textContent).toContain("4 choices saved");
  expect(host.textContent).toContain("You made the same choice on 1 of 2 repeats with the sides swapped.");
  expect(host.textContent).not.toMatch(/peer|correct|test cards/i);
});

test("resuming keeps original positions and closing without a choice restores the inbox", async () => {
  batch.already_completed = 2;
  batch.items = batch.items.slice(2);
  await render();
  await tap("Continue");
  expect(host.textContent).toContain("2 of 4 saved");
  await tap("Back to inbox");
  await press("4");
  expect(write).not.toHaveBeenCalled();
  await tap("Continue");
  await press("1");
  expect(JSON.parse(write.mock.calls[0][2].body)).toMatchObject({ position: 3, item_key: batch.items[0].item_key });
});

test.each(["blank", "placeholder", "chance", "hint", "anchor", "snapshot", "choices", "position", "key", "total"])(
  "rejects malformed %s before taps or shortcuts can submit", async (fault) => {
    const card = batch.items[0].card;
    if (fault === "blank") card.card_a = side("Left", [" "]);
    if (fault === "placeholder") card.card_b = side("Right", ["ＴＢＤ"]);
    if (fault === "chance") card.card_b = side("Right", [companion + " 50%"]);
    if (fault === "hint") card.card_b = side("Right", [companion], "Unrelated hint");
    if (fault === "anchor") batch.items[1].card.card_b = side("Right", [companion, third], "Which is more likely?");
    if (fault === "snapshot") card.card_a.title = third;
    if (fault === "choices") batch.choices.reverse();
    if (fault === "position") batch.items[1].position = 1;
    if (fault === "key") batch.items[0].item_key = "stale";
    if (fault === "total") batch.total_items++;
    await render();
    await tap("Start cards");
    await press("1");
    expect(host.textContent).toContain("Could not verify this set");
    expect(host.textContent).not.toContain(anchor);
    expect(choices()).toHaveLength(0);
    expect(write).not.toHaveBeenCalled();
  },
);

test.each(["surface", "item_key", "position", "answer", "batch_id", "status"])("wrong %s receipt cannot advance", async field => {
  write.mockImplementationOnce(async (_url, _auth, request) => receipt(request, { [field]: "wrong" }));
  await render();
  await tap("Start cards");
  await press("1");
  expect(host.textContent).toContain("Could not verify this answer.");
  expect(host.textContent).toContain("0 of 4 saved");
  await press("1");
  expect(host.textContent).toContain("1 of 4 saved");
});

test("a retired snapshot never reveals a server error body", async () => {
  const text = jest.fn(async () => "hidden");
  write.mockResolvedValueOnce({ ok: false, status: 409, text });
  await render();
  await tap("Start cards");
  await tap("Right");
  expect(host.textContent).toContain("This pair changed");
  expect(text).not.toHaveBeenCalled();
  expect(host.textContent).toContain("0 of 4 saved");
});

test("reopening a completed set rejects stale totals", async () => {
  batch.already_completed = 4;
  batch.items = [];
  await render();
  read.mockResolvedValueOnce(batch).mockResolvedValueOnce({ ...meta, done_count: 2, consistency: { matched: 1, compared: 1 } });
  await tap("View summary");
  expect(host.textContent).toContain("Could not verify these totals");
  expect(host.textContent).not.toContain("same choice");
});

test.each(["detail", "write", "summary"])("raw %s errors stay off the page", async where => {
  await render();
  const failure = new Error("hidden server detail");
  if (where === "detail") read.mockRejectedValueOnce(failure);
  await tap("Start cards");
  if (where === "write") {
    write.mockRejectedValue(failure);
    await tap("Left");
  }
  if (where === "summary") {
    read.mockRejectedValueOnce(failure);
    for (const key of ["1", "2", "3", "4"]) await press(key);
  }
  expect(host.textContent).not.toContain(failure.message);
  expect(host.textContent).toContain("Could not");
});
