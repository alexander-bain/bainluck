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
const labels = ["Left", "Right", "Both are good", "Neither"];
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
  expect(host.textContent).toContain("A market can come back. Choose what you’d rather play each time.");
  expect(choices().map(button => button.firstChild?.textContent)).toEqual(labels);
  expect(choices().every(button => button.className.includes("min-h-[52px]"))).toBe(true);
  const titles = (i: number) => Array.from(host.querySelectorAll(`#compare-side-${i} li`), li => li.textContent);
  expect(titles(0)).toEqual([anchor]);
  expect(titles(1)).toEqual([companion]);
  await tap("Left");
  expect(host.textContent).toContain("1 of 4 saved");
  expect(host.textContent).not.toContain("A market can come back.");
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
    expect(path).toBe("/api/admin/ranking/label/comparison-answers");
    expect(request.method).toBe("POST");
    expect(JSON.parse(request.body)).toEqual({
      batch_id, position: i + 1, item_key: batch.items[i].item_key, answer: values[i],
      comparison_labels: labels, note: null, expert: true,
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

const members = () => Array.from(host.querySelectorAll<HTMLButtonElement>("button[aria-pressed]"));
const mark = (index: number) => act(async () => members()[index].click());
const sent = (index: number) => JSON.parse(write.mock.calls[index][2].body);

test("marking one member is optional, reversible, and sends only its displayed position with a choice", async () => {
  await render();
  await tap("Start cards");
  expect(members()).toHaveLength(0);
  await press("2");
  expect(members()).toHaveLength(3);
  expect(host.querySelector("#compare-side-0 button")).toBeNull();
  expect(host.textContent).toContain("Each market keeps its own dates and rules.");
  expect(members().map(n => n.textContent)).toEqual([anchor, companion, third]);
  await mark(0);
  await mark(2);
  expect(members().map(node => node.getAttribute("aria-pressed"))).toEqual(["false", "false", "true"]);
  expect(write).toHaveBeenCalledTimes(1);
  await press("4");
  expect(sent(1)).toEqual({
    batch_id, item_key: batch.items[1].item_key, position: 2, answer: "neither",
    comparison_omit: 3, comparison_labels: labels, note: null, expert: true,
  });
  expect(host.querySelector("#compare-side-1 button")).toBeNull();
  expect(host.querySelector("[aria-pressed=true]")).toBeNull();
  await mark(1);
  await mark(1);
  expect(host.querySelector("[aria-pressed=true]")).toBeNull();
  await tap("Both are good");
  expect(sent(2)).not.toHaveProperty("comparison_omit");
  expect(sent(2).answer).toBe("both");
  expect(members()).toHaveLength(0);
});

test.each([3, 4, 5])("a group on the left keeps all %i titles, their deadlines and the shared market", async length => {
  const titles = [
    "Will the paper moon team announce a landing by July 4, 2021?",
    "Will the lilac train reach Sky Pier by March 2020?",
    "Will the cloud museum open two new floors by September 2019?",
    "Will Sky Pier accept a kite design in May 2022?",
    anchor,
  ].slice(5 - length);
  batch.items[2].card.card_a = side("Left", titles, "Which is more likely?");
  batch.already_completed = 2;
  batch.items = batch.items.slice(2);
  await render();
  await tap("Continue");
  expect(members().map(node => node.textContent)).toEqual(titles);
  expect(host.textContent).not.toMatch(/%|odds|first|next in time|probability/i);
  await mark(length - 1);
  await tap("Right");
  expect(sent(0)).toMatchObject({ comparison_omit: length, answer: "right" });
  expect(host.querySelector("[aria-pressed=true]")).toBeNull();
  await press("1");
  expect(sent(1)).not.toHaveProperty("comparison_omit");
});

test("a two-market comparison keeps just the usual answers", async () => {
  batch.items[1].card.card_b = side("Right", [anchor, companion], "Which is more likely?");
  await render();
  await tap("Start cards");
  await press("3");
  expect(members()).toHaveLength(0);
  expect(choices()).toHaveLength(4);
  expect(host.textContent).not.toContain("spoils");
  await press("2");
  expect(sent(1)).not.toHaveProperty("comparison_omit");
});

test("a lost mark does not advance the pair and leaving the set clears the unsaved mark", async () => {
  batch.already_completed = 1;
  batch.items = batch.items.slice(1);
  await render();
  await tap("Continue");
  await mark(0);
  write.mockImplementationOnce(async (_path, _auth, request) => receipt(request, { comparison_omit: null }));
  await tap("Left");
  expect(sent(0).comparison_omit).toBe(1);
  expect(host.textContent).toContain("Could not verify this answer");
  expect(members()[0].getAttribute("aria-pressed")).toBe("true");
  await tap("Back to inbox");
  await tap("Continue");
  expect(host.querySelector("[aria-pressed=true]")).toBeNull();
  await press("1");
  expect(sent(1)).not.toHaveProperty("comparison_omit");
});

test("when a save is pending all marked members and answers are locked", async () => {
  await render();
  await tap("Start cards");
  await tap("Left");
  await mark(0);
  let finish!: () => void;
  write.mockImplementationOnce(async (_path, _auth, request) => {
    await new Promise<void>(done => { finish = done; });
    return receipt(request);
  });
  await press("1");
  expect([...members(), ...choices()].every(button => button.disabled)).toBe(true);
  await mark(2);
  await press("3");
  expect(write).toHaveBeenCalledTimes(2);
  await act(async () => finish());
  expect(sent(1).comparison_omit).toBe(1);
  expect(host.querySelector("[aria-pressed=true]")).toBeNull();
});

test.each([
  [anchor, companion, third, "Could a second pier open?", "Could a third pier open?", "Could a fourth pier open?"],
  [anchor, companion, third, "Could the train arrive? ４０％"],
])("a malformed group cannot be marked or graded %#", async (...titles) => {
  batch.items[1].card.card_b = side("Right", titles, "Which is more likely?");
  await render();
  await tap("Start cards");
  await press("1");
  expect(host.textContent).toContain("Could not verify this set");
  expect(host.textContent).not.toMatch(/％|third pier/);
  expect(members()).toHaveLength(0);
  expect(write).not.toHaveBeenCalled();
});

test("returning after the last comparison recommends the next experiment, not the old summary", async () => {
  const idea = { ...meta, batch_id: "label-guess-ideas-v1-01", title: "Would you play?", surface: "label_triage",
    question_kind: "keep_fix_drop", completed_count: 2, total_items: 40 };
  const old = { ...idea, batch_id: "label-outside-test-100-v1", title: "Older sample", start_here: false };
  let done = false;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      const batches = [{ ...meta, completed_count: done ? 4 : 0, start_here: !done }, { ...idea, start_here: done }, old];
      return { batches, inbox_order: batches.map(b => ({ id: b.batch_id, start_here: b.start_here })) };
    }
    if (path === batchDetailPath(batch_id)) return batch;
    if (path === batchSummaryPath(batch_id)) {
      done = true;
      return { ...meta, done_count: 4 };
    }
    throw Error("Unexpected request");
  });
  await render();
  await tap("Start here");
  await tap("Start cards");
  for (let i = 0; i < 4; i++) await press("1");
  await tap("Back to Labeling");
  expect(host.textContent).toContain("Continue (38 left)");
  expect(host.textContent).not.toContain("View summary");
  const waiting = host.querySelector('[data-testid="label-inbox-waiting"]')!;
  expect(waiting.textContent).toContain("Start hereWould you play?");
  expect(waiting.textContent).not.toContain("Older sample");
  expect(host.querySelector('[data-testid="label-inbox-optional"]')?.textContent).toContain("Older sample");
  expect(host.querySelector('[data-testid="label-inbox-archive"]')?.textContent).toContain(meta.title);
});

test("secondary owner work remains selectable without an automatic assignment", async () => {
  const batches = ["label-game-cards-v1", "label-triage-daily-dated", "label-outside-test-100-v1"].map((id, i) => ({
    ...meta, batch_id: id, title: "Sample " + i, surface: "label_triage", question_kind: "keep_fix_drop",
    start_here: i === 0, completed_count: i,
  }));
  read.mockResolvedValue({ batches, inbox_order: batches.map(b => ({ id: b.batch_id, start_here: b.start_here })) });
  await render();
  expect(host.textContent).not.toContain("Start here");
  expect(host.textContent).not.toContain("Start cards");
  const optional = host.querySelector<HTMLDetailsElement>('[data-testid="label-inbox-optional"]')!;
  expect(optional.open).toBe(false);
  expect(optional.querySelectorAll("button")).toHaveLength(3);
  await act(async () => optional.querySelector("summary")!.click());
  await tap("Sample 1");
  expect(host.textContent).toContain("Continue (3 left)");
  expect(write).not.toHaveBeenCalled();
});

test("renames the both choice consistently and rejects the retired server label", async () => {
  await render();
  await tap("Start cards");
  expect(host.textContent).toContain("Both are good");
  expect(host.textContent).not.toContain("Both are great");

  batch.choices = values.map((value, i) => ({
    value,
    label: value === "both" ? "Both are great" : labels[i],
    hint: "",
  }));
  await act(async () => root.unmount());
  root = createRoot(host);
  await render();
  await tap("Start cards");
  expect(host.textContent).toContain("Could not verify this set");
  expect(host.textContent).not.toContain("Both are great");
  expect(write).not.toHaveBeenCalled();
});

test("rollback 404 on comparison-answers prompts refresh and stays on current card", async () => {
  write.mockResolvedValue({ ok: false, status: 404, headers: new Headers(), text: async () => "" });
  await render();
  await tap("Start cards");
  expect(host.textContent).toContain("Both are good");
  await tap("Both are good");
  expect(write).toHaveBeenCalledTimes(1);
  expect(write.mock.calls[0][0]).toBe("/api/admin/ranking/label/comparison-answers");
  expect(host.textContent).toContain("This pair changed. Return to your inbox and reopen the set.");
  expect(host.textContent).toContain("Both are good");
});
