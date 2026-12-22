/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchesPath, batchDetailPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";
import { sha256Hex } from "@/lib/sha256";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockAccess = "owner";
let mockUid = "acct-owner";
let mockSecret = "";
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: mockUid } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: mockAccess, secret: mockSecret, email: null }),
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/admin/LabelProgress", () => () => null);
jest.mock("@/lib/discoverInteractions", () => ({ setDiscoverLearningGate: () => {} }));
jest.mock("@/lib/adminFetch", () => ({
  AdminApiError: jest.requireActual("@/lib/adminFetch").AdminApiError,
  adminFetchJSON: jest.fn(),
  adminFetch: jest.fn(),
  isAdminAuthError: () => false,
}));

const read = adminFetchJSON as jest.Mock;
const write = adminFetch as jest.Mock;

const BATCH_ID = "label-pair-retro-v1";
const SURFACE = "label_triage";
const CHOICES = [
  { value: "great", label: "Great", hint: "Standout card." },
  { value: "keep", label: "Keep", hint: "Good as it is." },
  { value: "fix", label: "Fix", hint: "Needs better words." },
  { value: "dull", label: "Dull", hint: "Not interesting." },
  { value: "drop", label: "Drop", hint: "Wrong or broken." },
];

const META = {
  batch_id: BATCH_ID,
  surface: SURFACE,
  question_kind: "keep_fix_drop",
  title: "Pair check · singles then pairs",
  short_label: "Pair check",
  total_items: 15,
  completed_count: 0,
  example_count: 0,
  used_for: "Tests whether a pair feels more fun to play than either market alone.",
  start_here: true,
};

function makeSingles(count = 10) {
  return Array.from({ length: count }, (_, idx) => ({
    item_key: `retro:v1:${String(idx + 1).padStart(16, "0")}:single:${String(idx + 1).padStart(24, "a")}`,
    position: idx + 1,
    kind: "keep_fix_drop",
    prompt: "Would this be fun to play?",
    card: {
      title: `Invented single ${idx + 1}`,
      category: "",
      date_line: "",
      layout: "bare",
      preview_rows: [],
      what_to_check: [],
      footer_note: null,
    },
  }));
}

function makePairs(count = 5) {
  return Array.from({ length: count }, (_, idx) => ({
    item_key: `retro:v1:${String(idx + 101).padStart(16, "0")}:pair:${String(idx + 1).padStart(24, "b")}`,
    position: 11 + idx,
    kind: "compare_pair",
    prompt: "Would these be fun together?",
    card: {
      layout: "fun_pair",
      context_line: "",
      what_to_check: [],
      card_a: { label: "A", title: `Pair left ${idx + 1}`, layout: "bare", preview_rows: [] },
      card_b: { label: "B", title: `Pair right ${idx + 1}`, layout: "bare", preview_rows: [] },
    },
  }));
}

const TEST_ASSIGNMENT_SHA = "a".repeat(64);

function makeDetail(alreadyCompleted: number, items: ReturnType<typeof makeSingles> | ReturnType<typeof makePairs>) {
  return {
    ...META,
    grader: "user:acct-a",
    already_completed: alreadyCompleted,
    assignment_sha256: TEST_ASSIGNMENT_SHA,
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: CHOICES,
    items,
  };
}

function makeSummary() {
  return {
    ...META,
    done_count: 15,
    total_items: 15,
    labelers: [],
    other_labeler_count: 0,
    peer_overlap_items: 0,
    peer_matched_items: 0,
    peer_agreement_rate: null,
    great_count: 5,
    keep_count: 15,
    answer_counts: { great: 5, keep: 15, fix: 0, dull: 0, drop: 0 },
    check_performance: {
      planted_seen: 0,
      planted_caught: 0,
      known_clean_seen: 0,
      known_clean_kept: 0,
      passed: null,
    },
  };
}

function makeReceipt(req: RequestInit) {
  const body = JSON.parse(String(req.body));
  return {
    ok: true,
    json: async () => ({
      ...body,
      surface: SURFACE,
      status: "ok",
      grader: "user:acct-a",
    }),
  };
}

let root: Root;
let host: HTMLElement;

const renderPage = () => act(async () => root.render(<LabelPage />));

async function clickButton(textPrefix: string) {
  const btn = Array.from(host.querySelectorAll("button")).find((b) =>
    b.textContent?.trim().startsWith(textPrefix),
  );
  if (!btn) {
    throw new Error(`Button starting with "${textPrefix}" not found. Screen: ${host.textContent?.slice(0, 240)}`);
  }
  await act(async () => {
    btn.click();
  });
}

async function dismissGuideIfShown() {
  for (let i = 0; i < 4; i++) {
    const startBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
    );
    if (!startBtn) break;
    await act(async () => {
      startBtn.click();
    });
  }
}

beforeEach(() => {
  mockAccess = "owner";
  mockUid = "acct-owner";
  mockSecret = "";
  window.localStorage.clear();
  window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
  host = document.createElement("main");
  document.body.appendChild(host);
  root = createRoot(host);
  jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  read.mockReset();
  write.mockReset();
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  jest.restoreAllMocks();
});

test("fresh 5-case run fetches and continues into all 5 pairs after the 10th single", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let savedCount = 0;
  let detailCalls = 0;
  let summaryCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: savedCount }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (savedCount < 10) return makeDetail(savedCount, singles.slice(savedCount));
      if (savedCount < 15) return makeDetail(savedCount, pairs.slice(savedCount - 10));
      return makeDetail(15, []);
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryCalls += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    savedCount += 1;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 1");
  expect(detailCalls).toBe(1);

  for (let i = 0; i < 10; i++) {
    await clickButton("Keep");
  }

  // Must NOT enter summary after 10 singles; must fetch and display Pair 1
  expect(summaryCalls).toBe(0);
  expect(detailCalls).toBe(11);
  expect(host.textContent).toContain("Pair left 1");
  expect(host.textContent).toContain("Pair right 1");
  expect(host.textContent).not.toContain("15 of 15");

  for (let i = 0; i < 5; i++) {
    await clickButton("Great");
  }

  expect(write).toHaveBeenCalledTimes(15);
  expect(summaryCalls).toBe(1);
});

test("resumed run with 1 single left transitions cleanly into pairs and finishes at pair 5", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let savedCount = 9;
  let summaryCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: savedCount }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      if (savedCount < 10) return makeDetail(savedCount, singles.slice(savedCount));
      return makeDetail(savedCount, pairs.slice(savedCount - 10));
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryCalls += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    savedCount += 1;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 10");

  await clickButton("Keep");
  expect(summaryCalls).toBe(0);
  expect(host.textContent).toContain("Pair left 1");
  expect(host.textContent).toContain("Pair right 1");

  for (let i = 0; i < 5; i++) {
    await clickButton("Great");
  }
  expect(write).toHaveBeenCalledTimes(6);
  expect(summaryCalls).toBe(1);
});

test("failed refresh after last single stays resumable without resubmitting or faking completion", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let savedCount = 9;
  let detailCalls = 0;
  let summaryCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: savedCount }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeDetail(9, singles.slice(9));
      if (detailCalls === 2) throw new Error("network down");
      return makeDetail(10, pairs);
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryCalls += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    savedCount += 1;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(write).toHaveBeenCalledTimes(1);
  expect(summaryCalls).toBe(0);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load.");
  expect(host.textContent).toContain("Load next cards");

  // Retry loads pairs with zero duplicate POST /answers
  await clickButton("Load next cards");
  expect(write).toHaveBeenCalledTimes(1);
  expect(detailCalls).toBe(3);
  expect(host.textContent).toContain("Pair left 1");
  expect(summaryCalls).toBe(0);
});

test("separate graders transition independently through singles into pairs", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  const savedByUid: Record<string, number> = { "acct-owner": 9, "acct-helper": 9 };
  const summaryByUid: Record<string, number> = { "acct-owner": 0, "acct-helper": 0 };

  read.mockImplementation(async (path: string) => {
    const uid = mockUid;
    if (path.startsWith(batchesPath(true))) {
      return { grader: `user:${uid}`, batches: [{ ...META, completed_count: savedByUid[uid] }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      const done = savedByUid[uid];
      if (done < 10) return { ...makeDetail(done, singles.slice(done)), grader: `user:${uid}` };
      return { ...makeDetail(done, pairs.slice(done - 10)), grader: `user:${uid}` };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryByUid[uid] += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    savedByUid[mockUid] += 1;
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({
        ...body,
        surface: SURFACE,
        status: "ok",
        grader: `user:${mockUid}`,
      }),
    };
  });

  // Owner finishes last single -> sees Pair 1
  mockAccess = "owner";
  mockUid = "acct-owner";
  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Pair left 1");
  expect(summaryByUid["acct-owner"]).toBe(0);

  // Switch to helper (separate mount) -> still sees single 10 until helper finishes it
  act(() => root.unmount());
  root = createRoot(host);
  mockAccess = "labeler";
  mockUid = "acct-helper";
  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 10");
  expect(host.textContent).not.toContain("Pair left 1");

  await clickButton("Keep");
  expect(host.textContent).toContain("Pair left 1");
  expect(summaryByUid["acct-helper"]).toBe(0);
});

test("fresh 5-triple set shows 15 cards in guide, Card 10 of 15, then Card 11 of 15", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let saved = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: saved }] };
    if (path === batchDetailPath(BATCH_ID)) {
      if (saved < 10) return makeDetail(saved, singles.slice(saved));
      return makeDetail(saved, pairs.slice(saved - 10));
    }
    if (path === batchSummaryPath(BATCH_ID)) return makeSummary();
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    saved += 1;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Start cards");
  expect(host.querySelector('[data-testid="label-guide-card-count"]')?.textContent).toContain(
    "15 cards in this set",
  );
  await dismissGuideIfShown();

  for (let i = 1; i <= 9; i++) {
    expect(host.textContent).toContain(`Card ${i} of 15`);
    await clickButton("Keep");
  }
  expect(host.textContent).toContain("Card 10 of 15");
  expect(host.textContent).not.toContain("100%");
  await clickButton("Keep");
  expect(host.textContent).toContain("Card 11 of 15");
  expect(host.textContent).not.toContain("Card 1 of 5");
  expect(host.textContent).toContain("Pair left 1");
});

test("resumed at 9/15 shows 6 cards left (15 total) in guide", async () => {
  const singles = makeSingles(10);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(9, singles.slice(9));
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  await clickButton("Continue");
  expect(host.querySelector('[data-testid="label-guide-card-count"]')?.textContent).toContain(
    "6 cards left (15 total)",
  );
});

test("empty refreshed item list at 10/15 shows retryable error and never Finished/Saved", async () => {
  const singles = makeSingles(10);
  let saved = 9;
  let summaryCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: saved }] };
    if (path === batchDetailPath(BATCH_ID)) {
      if (saved < 10) return makeDetail(saved, singles.slice(saved));
      return makeDetail(10, []);
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryCalls += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    saved = 10;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(summaryCalls).toBe(0);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load.");
  expect(host.textContent).toContain("Load next cards");
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
  expect(host.textContent).not.toContain("cards finished");
});

test.each(["wrong_item_key", "unreadable_json"] as const)(
  "final pair (%s) HTTP 200 receipt holds card and never renders Finished/Saved",
  async (mode) => {
    const pairs = makePairs(5);
    let summaryCalls = 0;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
      if (path === batchDetailPath(BATCH_ID)) return makeDetail(14, pairs.slice(4));
      if (path === batchSummaryPath(BATCH_ID)) {
        summaryCalls += 1;
        return { ...makeSummary(), done_count: 14 };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: true,
      status: 200,
      json:
        mode === "unreadable_json"
          ? async () => {
              throw new SyntaxError("Unexpected end of JSON input");
            }
          : async () => ({
              status: "ok",
              batch_id: BATCH_ID,
              position: pairs[4].position,
              item_key: "retro:v1:pair:wrong-item",
              answer: "keep",
              surface: SURFACE,
            }),
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");

    expect(summaryCalls).toBe(0);
    expect(host.textContent).toContain(
      "Could not verify this answer. Try again or reload the inbox.",
    );
    expect(host.textContent).toContain("Pair left 5");
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("All saved");
    expect(host.textContent).not.toContain("cards finished");
  },
);

test("initial Continue at 10/15 with empty items stays on retryable error and never Finished", async () => {
  let summaryCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(10, []);
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryCalls += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  await clickButton("Continue");

  expect(summaryCalls).toBe(0);
  expect(host.textContent).toContain("Your saved answers are safe, but the next cards could not load.");
  expect(host.textContent).toContain("Load next cards");
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
});

test("inconsistent final receipt with incomplete summary (14/15) renders Not finished and Resume set", async () => {
  const pairs = makePairs(5);
  let detailDone = 14;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        done_count: 14,
        total_items: 15,
        great_count: 4,
        keep_count: 14,
        answer_counts: { great: 4, keep: 14, fix: 0, dull: 0, drop: 0 },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    detailDone = 15;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.textContent).toContain("Could not verify these totals.");
  expect(host.querySelector('[data-testid="label-summary-resume"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Finished");
});

test("withdrawal summary (6/9, withdrawn_triples=1) renders Not finished and withdrawal notice", async () => {
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, total_items: 9, completed_count: 6, withdrawn_triples: 1 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return { ...makeDetail(6, []), total_items: 9, withdrawn_triples: 1 };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        total_items: 9,
        done_count: 6,
        great_count: 2,
        keep_count: 6,
        answer_counts: { great: 2, keep: 6, fix: 0, dull: 0, drop: 0 },
        retro_summary: {
          total_triples: 3,
          active_triples: 2,
          withdrawn_triples: 1,
          complete_triples: 2,
          incomplete_triples: 1,
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  expect(host.textContent).toContain("0 left");
  expect(host.textContent).not.toContain("3 left");
  expect(host.textContent).not.toContain("Done");
  expect(host.textContent).not.toContain("Finished");
  await clickButton("View summary");

  expect(host.textContent).toContain("Not finished");
  expect(host.querySelector('[data-testid="label-withdrawn-notice"]')?.textContent).toContain(
    "1 pair is currently withdrawn from this set.",
  );
  expect(host.querySelector('[data-testid="label-summary-resume"]')).toBeNull();
});

test("reopen at 12/15 with withdrawn triple and rejected summary GET never shows Finished/All saved", async () => {
  let summaryAttempts = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, total_items: 15, completed_count: 12, withdrawn_triples: 1 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return { ...makeDetail(12, []), total_items: 15, withdrawn_triples: 1 };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryAttempts += 1;
      if (summaryAttempts === 1) throw new Error("Summary temporarily unavailable");
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        total_items: 15,
        done_count: 12,
        great_count: 4,
        keep_count: 12,
        answer_counts: { great: 4, keep: 12, fix: 0, dull: 0, drop: 0 },
        retro_summary: {
          total_triples: 5,
          active_triples: 4,
          withdrawn_triples: 1,
          complete_triples: 4,
          incomplete_triples: 1,
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  expect(host.textContent).toContain("0 left");
  expect(host.textContent).not.toContain("3 left");
  expect(host.textContent).not.toContain("Done");
  expect(host.textContent).not.toContain("Finished");
  await clickButton("View summary");

  expect(host.textContent).toContain("Not finished");
  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.querySelector('[data-testid="label-withdrawn-notice"]')?.textContent).toContain(
    "1 pair is currently withdrawn from this set.",
  );
  expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");

  await clickButton("Retry summary");
  expect(summaryAttempts).toBe(2);
  expect(host.textContent).toContain("Not finished");
  expect(host.textContent).toContain("12 of 15 cards finished");
});

test("final card HTTP 200 followed by rejected summary GET shows Retry summary and Resume set", async () => {
  const pairs = makePairs(5);
  let detailDone = 14;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
    if (path === batchSummaryPath(BATCH_ID)) throw new Error("Summary fetch failed");
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    detailDone = 15;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("Could not load summary");
  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
  expect(host.querySelector('[data-testid="label-summary-resume"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
});

test("delayed pending retry stays unverified until resolved with 12/15 withdrawal summary", async () => {
  const pairs = makePairs(5);
  let summaryAttempts = 0;
  let resolveRetry!: (value: unknown) => void;
  const retryPromise = new Promise<unknown>((resolve) => {
    resolveRetry = resolve;
  });

  let detailDone = 14;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryAttempts += 1;
      if (summaryAttempts === 1) throw new Error("Summary temporarily unavailable");
      return retryPromise;
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    detailDone = 15;
    return makeReceipt(req);
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();

  await clickButton("Retry summary");
  expect(summaryAttempts).toBe(2);
  expect(host.textContent).toContain("Loading summary…");
  expect(host.querySelector('[data-testid="label-summary-saved"]')?.textContent).toContain(
    "Your saved answers are safe. Checking completion…",
  );
  expect(host.querySelector('[data-testid="label-summary-retry"]')).toBeNull();
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
  expect(host.textContent).not.toContain("Saved.");

  await act(async () => {
    resolveRetry({
      ...makeSummary(),
      grader: "user:acct-a",
      done_count: 12,
      total_items: 15,
      great_count: 4,
      keep_count: 12,
      answer_counts: { great: 4, keep: 12, fix: 0, dull: 0, drop: 0 },
      retro_summary: {
        total_triples: 5,
        active_triples: 4,
        withdrawn_triples: 1,
        complete_triples: 4,
        incomplete_triples: 1,
      },
    });
    await retryPromise;
  });

  expect(host.textContent).toContain("Not finished");
  expect(host.textContent).toContain("12 of 15 cards finished");
  expect(host.querySelector('[data-testid="label-withdrawn-notice"]')?.textContent).toContain(
    "1 pair is currently withdrawn from this set.",
  );
  expect(write).toHaveBeenCalledTimes(1);
});

const INCONSISTENT_RETRY_CASES: Array<{
  name: string;
  batchesGrader?: string;
  detailGrader?: string;
  build: () => Record<string, unknown>;
}> = [
  {
    name: "changed batch_id",
    build: () => ({ ...makeSummary(), batch_id: "label-pair-retro-other" }),
  },
  {
    name: "changed surface",
    build: () => ({ ...makeSummary(), surface: "label_other" }),
  },
  {
    name: "changed grader when batches supplies grader",
    batchesGrader: "user:acct-owner",
    build: () => ({ ...makeSummary(), grader: "user:other" }),
  },
  {
    name: "missing grader when batches supplies grader",
    batchesGrader: "user:acct-owner",
    build: () => {
      const next = { ...makeSummary() } as Record<string, unknown>;
      delete next.grader;
      return next;
    },
  },
  {
    name: "null grader when batches supplies grader",
    batchesGrader: "user:acct-owner",
    build: () => ({ ...makeSummary(), grader: null }),
  },
  {
    name: "changed grader when detail supplies grader",
    detailGrader: "user:acct-owner",
    build: () => ({ ...makeSummary(), grader: "user:other" }),
  },
  {
    name: "injected grader when summary mismatches trusted grader",
    build: () => ({ ...makeSummary(), grader: "other-grader" }),
  },
  {
    name: "omitted done_count",
    build: () => {
      const next = { ...makeSummary() } as Record<string, unknown>;
      delete next.done_count;
      return next;
    },
  },
  {
    name: "done_count 16 of 15",
    build: () => ({ ...makeSummary(), done_count: 16, total_items: 15 }),
  },
  {
    name: "15/15 with incomplete_triples = 1",
    build: () => ({
      ...makeSummary(),
      done_count: 15,
      total_items: 15,
      retro_summary: {
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 4,
        incomplete_triples: 1,
      },
    }),
  },
  {
    name: "empty object",
    build: () => ({}),
  },
  {
    name: "set-only object",
    build: () => ({ batch_id: BATCH_ID }),
  },
];

test.each(INCONSISTENT_RETRY_CASES)(
  "retry returning inconsistent summary ($name) stays unverified and retryable without throwing",
  async ({ batchesGrader, detailGrader, build }) => {
    const pairs = makePairs(5);
    let detailDone = 14;
    let summaryAttempts = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return {
          grader: batchesGrader ?? detailGrader ?? "user:acct-a",
          batches: [{ ...META, completed_count: detailDone }],
        };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        return {
          ...makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4)),
          grader: batchesGrader ?? detailGrader ?? "user:acct-a",
        };
      }
      if (path === batchSummaryPath(BATCH_ID)) {
        summaryAttempts += 1;
        if (summaryAttempts === 1) throw new Error("Summary fetch failed");
        return build();
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      detailDone = 15;
      const expected = batchesGrader ?? detailGrader ?? "user:acct-a";
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({
          ...body,
          surface: SURFACE,
          status: "ok",
          grader: expected,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");

    await clickButton("Retry summary");
    expect(summaryAttempts).toBe(2);
    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).toContain("Could not verify completion.");
    expect(host.textContent).toContain("Could not verify these totals.");
    expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("All saved");
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test("retry returning matching 15/15 summary renders Finished without a second save", async () => {
  const pairs = makePairs(5);
  let detailDone = 14;
  let summaryAttempts = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-owner", batches: [{ ...META, completed_count: detailDone }] };
    }
    if (path === batchDetailPath(BATCH_ID)) return { ...makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4)), grader: "user:acct-owner" };
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryAttempts += 1;
      if (summaryAttempts === 1) throw new Error("Summary fetch failed");
      return { ...makeSummary(), grader: "user:acct-owner", done_count: 15, total_items: 15 };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    detailDone = 15;
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({
        ...body,
        surface: SURFACE,
        status: "ok",
        grader: "user:acct-owner",
      }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  await clickButton("Retry summary");

  expect(summaryAttempts).toBe(2);
  expect(host.textContent).toContain("Finished");
  expect(host.textContent).toContain("15 of 15 cards finished");
  expect(host.querySelector('[data-testid="label-summary-retry"]')).toBeNull();
  expect(write).toHaveBeenCalledTimes(1);
});

test("save receipt claiming a different grader is rejected and never overwrites trusted session grader", async () => {
  const pairs = makePairs(5);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(14, pairs.slice(4));
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-b",
        labelers: [{ grader: "user:acct-b", done_count: 15, total_items: 15 }],
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({
        ...body,
        surface: SURFACE,
        status: "ok",
        grader: "user:acct-b",
      }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("Could not verify this answer");
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
  expect(read).not.toHaveBeenCalledWith(batchSummaryPath(BATCH_ID), expect.anything(), expect.anything());
});

const PAIR_NESTED_MUTATIONS: Array<{
  name: string;
  build: () => Record<string, unknown>;
}> = [
  {
    name: "nested retro_summary.grader mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-b",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 5, keep: 10, fix: 0, dull: 0, drop: 0 },
      },
    }),
  },
  {
    name: "nested retro_summary.batch_id mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      retro_summary: {
        batch_id: "label-pair-retro-other",
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
      },
    }),
  },
  {
    name: "nested retro_summary.counts mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 4, keep: 10, fix: 0, dull: 0, drop: 0 },
      },
    }),
  },
  {
    name: "nested labelers grader mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      labelers: [{ grader: "user:acct-b", done_count: 15, total_items: 15 }],
    }),
  },
  {
    name: "nested labelers done_count mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      labelers: [{ grader: "user:acct-a", done_count: 14, total_items: 15 }],
    }),
  },
  {
    name: "nested answer_counts sum mismatch",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      great_count: 4,
      keep_count: 14,
      answer_counts: { great: 4, keep: 14, fix: 0, dull: 0, drop: 0 },
    }),
  },
  {
    name: "role split 11+4 exceeds 2*active singles",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 0, plain_keep: 15, fix: 0, dull: 0, drop: 0 },
        by_role: {
          single: { great: 0, plain_keep: 11, fix: 0, dull: 0, drop: 0 },
          pair: { great: 0, plain_keep: 4, fix: 0, dull: 0, drop: 0 },
        },
      },
    }),
  },
  {
    name: "role split 9+6 exceeds active pairs",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 0, plain_keep: 15, fix: 0, dull: 0, drop: 0 },
        by_role: {
          single: { great: 0, plain_keep: 9, fix: 0, dull: 0, drop: 0 },
          pair: { great: 0, plain_keep: 6, fix: 0, dull: 0, drop: 0 },
        },
      },
    }),
  },
  {
    name: "role split 12+3 exceeds 2*active singles",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 0, plain_keep: 15, fix: 0, dull: 0, drop: 0 },
        by_role: {
          single: { great: 0, plain_keep: 12, fix: 0, dull: 0, drop: 0 },
          pair: { great: 0, plain_keep: 3, fix: 0, dull: 0, drop: 0 },
        },
      },
    }),
  },
  {
    name: "top answer_counts 0 great/15 keep vs retro_summary 5 great/10 plain_keep",
    build: () => ({
      ...makeSummary(),
      grader: "user:acct-a",
      answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
      retro_summary: {
        batch_id: BATCH_ID,
        grader: "user:acct-a",
        total_triples: 5,
        active_triples: 5,
        withdrawn_triples: 0,
        complete_triples: 5,
        incomplete_triples: 0,
        counts: { great: 5, plain_keep: 10, fix: 0, dull: 0, drop: 0 },
        by_role: {
          single: { great: 3, plain_keep: 7, fix: 0, dull: 0, drop: 0 },
          pair: { great: 2, plain_keep: 3, fix: 0, dull: 0, drop: 0 },
        },
      },
    }),
  },
];

test.each(PAIR_NESTED_MUTATIONS)(
  "pairs retry rejects inconsistent nested payload ($name)",
  async ({ build }) => {
    const pairs = makePairs(5);
    let detailDone = 14;
    let summaryAttempts = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
      }
      if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
      if (path === batchSummaryPath(BATCH_ID)) {
        summaryAttempts += 1;
        if (summaryAttempts === 1) throw new Error("Summary fetch failed");
        return build();
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      detailDone = 15;
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");
    await clickButton("Retry summary");

    expect(summaryAttempts).toBe(2);
    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).toContain("Could not verify completion.");
    expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("All saved");
  },
);

const EXTRA_BATCH_ID = "label-guess-ideas-v1-extra-01";
const EXTRA_META = {
  ...META,
  batch_id: EXTRA_BATCH_ID,
  title: "Extra ideas set",
  short_label: "Extra ideas",
  total_items: 40,
  completed_count: 39,
};

function makeExtraSummary() {
  return {
    ...EXTRA_META,
    grader: "user:acct-a",
    done_count: 40,
    total_items: 40,
    great_count: 10,
    keep_count: 40,
    labelers: [
      {
        grader: "user:acct-a",
        done_count: 40,
        total_items: 40,
        great_count: 10,
        keep_count: 40,
        answer_counts: { great: 10, keep: 40, fix: 0, dull: 0, drop: 0 },
      },
    ],
    other_labeler_count: 0,
    peer_overlap_items: 0,
    peer_matched_items: 0,
    peer_agreement_rate: null,
    answer_counts: { great: 10, keep: 40, fix: 0, dull: 0, drop: 0 },
    ideas_summary: {
      batch_id: EXTRA_BATCH_ID,
      grader: "user:acct-a",
      answered_items: 40,
      total_items: 40,
      counts: { great: 10, plain_keep: 30, fix: 0, dull: 0, drop: 0 },
    },
    check_performance: {
      planted_seen: 0,
      planted_caught: 0,
      known_clean_seen: 0,
      known_clean_kept: 0,
      passed: null,
    },
  };
}

const EXTRA_INVALID_CASES: Array<{ name: string; build: () => Record<string, unknown> }> = [
  { name: "changed batch_id", build: () => ({ ...makeExtraSummary(), batch_id: "label-guess-ideas-v1-other" }) },
  { name: "changed surface", build: () => ({ ...makeExtraSummary(), surface: "label_other" }) },
  { name: "changed grader", build: () => ({ ...makeExtraSummary(), grader: "user:acct-b" }) },
  {
    name: "omitted done_count",
    build: () => {
      const next = { ...makeExtraSummary() } as Record<string, unknown>;
      delete next.done_count;
      return next;
    },
  },
  { name: "done_count 41 of 40", build: () => ({ ...makeExtraSummary(), done_count: 41, total_items: 40 }) },
  {
    name: "nested answer_counts 39 under 40/40",
    build: () => ({
      ...makeExtraSummary(),
      great_count: 9,
      keep_count: 39,
      answer_counts: { great: 9, keep: 39, fix: 0, dull: 0, drop: 0 },
    }),
  },
  {
    name: "nested labelers done_count 39 under 40/40",
    build: () => ({
      ...makeExtraSummary(),
      labelers: [{ grader: "user:acct-a", done_count: 39, total_items: 40 }],
    }),
  },
  {
    name: "nested labelers grader mismatch",
    build: () => ({
      ...makeExtraSummary(),
      labelers: [{ grader: "user:acct-b", done_count: 40, total_items: 40 }],
    }),
  },
  {
    name: "nested labelers batch_id mismatch",
    build: () => ({
      ...makeExtraSummary(),
      labelers: [{ grader: "user:acct-a", batch_id: "label-guess-ideas-v1-other", done_count: 40, total_items: 40 }],
    }),
  },
  {
    name: "nested labelers total_items mismatch",
    build: () => ({
      ...makeExtraSummary(),
      labelers: [{ grader: "user:acct-a", done_count: 40, total_items: 39 }],
    }),
  },
  {
    name: "answered_count 39 under 40/40",
    build: () => ({ ...makeExtraSummary(), answered_count: 39 }),
  },
  {
    name: "great_count mismatch",
    build: () => ({ ...makeExtraSummary(), great_count: 2 }),
  },
  {
    name: "keep_count mismatch",
    build: () => ({ ...makeExtraSummary(), keep_count: 39 }),
  },
  {
    name: "nested labelers great_count mismatch",
    build: () => ({
      ...makeExtraSummary(),
      labelers: [
        {
          grader: "user:acct-a",
          done_count: 40,
          total_items: 40,
          great_count: 2,
          keep_count: 40,
          answer_counts: { great: 10, keep: 40, fix: 0, dull: 0, drop: 0 },
        },
      ],
    }),
  },
  {
    name: "great exceeds keep",
    build: () => ({
      ...makeExtraSummary(),
      great_count: 5,
      keep_count: 4,
      answer_counts: { great: 5, keep: 4, fix: 36, dull: 0, drop: 0 },
    }),
  },
  { name: "empty object", build: () => ({}) },
  { name: "batch-only object", build: () => ({ batch_id: EXTRA_BATCH_ID }) },
];

test.each(EXTRA_INVALID_CASES)(
  "Extra retry rejects inconsistent summary ($name) without throwing",
  async ({ build }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let summaryAttempts = 0;
    const item = { ...makeSingles(1)[0], item_key: "idea:extra:40", position: 40 };
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [EXTRA_META] };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (write.mock.calls.length > 0) {
          return {
            ...EXTRA_META,
            grader: "user:acct-a",
            already_completed: 40,
            examples: [],
            instructions: [],
            choices: CHOICES,
            items: [],
            counted_answers: { "idea:extra:40": "keep" },
            counted_title_sha256: { "idea:extra:40": sha256Hex(item.card.title) },
          };
        }
        return { ...EXTRA_META, grader: "user:acct-a", already_completed: 39, examples: [], instructions: [], choices: CHOICES, items: [item] };
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
        summaryAttempts += 1;
        if (summaryAttempts === 1) throw new Error("Summary fetch failed");
        return build();
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");
    await clickButton("Retry summary");

    expect(summaryAttempts).toBe(2);
    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).toContain("Could not verify completion.");
    expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("All saved");
  },
);

test("Extra retry accepts matching 40/40 summary without a second save", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let summaryAttempts = 0;
  const item = { ...makeSingles(1)[0], item_key: "idea:extra:40", position: 40 };
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      if (write.mock.calls.length > 0) {
        return {
          ...EXTRA_META,
          grader: "user:acct-a",
          already_completed: 40,
          examples: [],
          instructions: [],
          choices: CHOICES,
          items: [],
          counted_answers: { "idea:extra:40": "keep" },
          counted_title_sha256: { "idea:extra:40": sha256Hex(item.card.title) },
        };
      }
      return { ...EXTRA_META, grader: "user:acct-a", already_completed: 39, examples: [], instructions: [], choices: CHOICES, items: [item] };
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      summaryAttempts += 1;
      if (summaryAttempts === 1) throw new Error("Summary fetch failed");
      return makeExtraSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  await clickButton("Retry summary");

  expect(summaryAttempts).toBe(2);
  expect(host.textContent).toContain("Finished");
  expect(host.textContent).toContain("40 of 40 cards finished");
  expect(write).toHaveBeenCalledTimes(1);
});

test("valid Great inclusive-keep summary finishes cleanly on both Pairs (5 great + 10 plain_keep) and Extra (1 great + 39 plain_keep)", async () => {
  const pairs = makePairs(5);
  let detailDone = 14;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
    }
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        great_count: 5,
        keep_count: 15,
        answer_counts: { great: 5, keep: 15, fix: 0, dull: 0, drop: 0 },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 15,
            total_items: 15,
            great_count: 5,
            keep_count: 15,
            answer_counts: { great: 5, keep: 15, fix: 0, dull: 0, drop: 0 },
          },
        ],
        retro_summary: {
          batch_id: BATCH_ID,
          grader: "user:acct-a",
          total_triples: 5,
          active_triples: 5,
          withdrawn_triples: 0,
          complete_triples: 5,
          incomplete_triples: 0,
          counts: { great: 5, plain_keep: 10, fix: 0, dull: 0, drop: 0 },
          by_role: {
            single: { great: 3, plain_keep: 7, fix: 0, dull: 0, drop: 0 },
            pair: { great: 2, plain_keep: 3, fix: 0, dull: 0, drop: 0 },
          },
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    detailDone = 15;
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Finished");
  expect(host.textContent).toContain("15 of 15 cards finished");

  act(() => root.unmount());
  host.innerHTML = "";
  root = createRoot(host);
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  const item = { ...makeSingles(1)[0], item_key: "idea:extra:40", position: 40 };
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      if (write.mock.calls.length >= 2) {
        return {
          ...EXTRA_META,
          grader: "user:acct-a",
          already_completed: 40,
          examples: [],
          instructions: [],
          choices: CHOICES,
          items: [],
          counted_answers: { "idea:extra:40": "great" },
          counted_title_sha256: { "idea:extra:40": sha256Hex(item.card.title) },
        };
      }
      return { ...EXTRA_META, grader: "user:acct-a", already_completed: 39, examples: [], instructions: [], choices: CHOICES, items: [item] };
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return {
        ...makeExtraSummary(),
        great_count: 1,
        keep_count: 40,
        answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
        ideas_summary: {
          batch_id: EXTRA_BATCH_ID,
          grader: "user:acct-a",
          answered_items: 40,
          total_items: 40,
          counts: { great: 1, plain_keep: 39, fix: 0, dull: 0, drop: 0 },
        },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 40,
            total_items: 40,
            great_count: 1,
            keep_count: 40,
            answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
          },
        ],
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Finished");
  expect(host.textContent).toContain("40 of 40 cards finished");
});

test("POST /answers sends assignment_sha256 and 409 prompts reload without advancing", async () => {
  const pairs = makePairs(5);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(14, pairs.slice(4));
    throw new Error(`Unexpected GET ${path}`);
  });
  let sentBody: Record<string, unknown> | null = null;
  write.mockImplementationOnce(async (_url, _secret, req) => {
    sentBody = JSON.parse(String(req.body));
    return { ok: false, status: 409, text: async () => "This set changed. Reload the inbox before answering." };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(sentBody).toEqual(expect.objectContaining({ assignment_sha256: TEST_ASSIGNMENT_SHA }));
  expect(host.textContent).toContain("This set changed. Reload the inbox before answering.");
  expect(host.textContent).not.toContain("Finished");
});

test("summary moving an acknowledged session pair Great into singles is rejected", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 + write.mock.calls.length }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      const done = 9 + write.mock.calls.length;
      if (done < 10) return makeDetail(done, singles.slice(done));
      if (done < 15) return makeDetail(done, pairs.slice(done - 10));
      return makeDetail(15, []);
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      // Only the final pair was rated Great in this session; move it to singles in summary.
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        great_count: 1,
        keep_count: 15,
        answer_counts: { great: 1, keep: 15, fix: 0, dull: 0, drop: 0 },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 15,
            total_items: 15,
            great_count: 1,
            keep_count: 15,
            answer_counts: { great: 1, keep: 15, fix: 0, dull: 0, drop: 0 },
          },
        ],
        retro_summary: {
          batch_id: BATCH_ID,
          grader: "user:acct-a",
          total_triples: 5,
          active_triples: 5,
          withdrawn_triples: 0,
          complete_triples: 5,
          incomplete_triples: 0,
          counts: { great: 1, plain_keep: 14, fix: 0, dull: 0, drop: 0 },
          by_role: {
            single: { great: 1, plain_keep: 9, fix: 0, dull: 0, drop: 0 },
            pair: { great: 0, plain_keep: 5, fix: 0, dull: 0, drop: 0 },
          },
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  await clickButton("Keep");
  await clickButton("Keep");
  await clickButton("Keep");
  await clickButton("Keep");
  await clickButton("Great");

  expect(host.textContent).toContain("Could not load summary");
  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
  expect(host.textContent).not.toContain("Finished");
});

test("withdrawal after acknowledging five pairs accepts valid 12/15 summary with 4 pairs and 1 withdrawn", async () => {
  const pairs = makePairs(5);
  read.mockImplementation(async (path: string) => {
    const done = 10 + write.mock.calls.length;
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: done }] };
    }
    if (path === batchDetailPath(BATCH_ID)) return makeDetail(done, done >= 15 ? [] : pairs.slice(done - 10));
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        done_count: 12,
        total_items: 15,
        great_count: 0,
        keep_count: 12,
        answer_counts: { great: 0, keep: 12, fix: 0, dull: 0, drop: 0 },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 12,
            total_items: 15,
            great_count: 0,
            keep_count: 12,
            answer_counts: { great: 0, keep: 12, fix: 0, dull: 0, drop: 0 },
          },
        ],
        retro_summary: {
          batch_id: BATCH_ID,
          grader: "user:acct-a",
          total_triples: 5,
          active_triples: 4,
          withdrawn_triples: 1,
          complete_triples: 4,
          incomplete_triples: 1,
          counts: { great: 0, plain_keep: 12, fix: 0, dull: 0, drop: 0 },
          by_role: {
            single: { great: 0, plain_keep: 8, fix: 0, dull: 0, drop: 0 },
            pair: { great: 0, plain_keep: 4, fix: 0, dull: 0, drop: 0 },
          },
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  for (let i = 0; i < 5; i++) {
    await clickButton("Keep");
  }

  expect(host.textContent).toContain("Not finished");
  expect(host.textContent).toContain("12 of 15 cards finished");
  expect(host.querySelector('[data-testid="label-withdrawn-notice"]')?.textContent).toContain(
    "1 pair is currently withdrawn from this set.",
  );
  expect(host.querySelector('[data-testid="label-summary-retry"]')).toBeNull();
});

test.each(["omitted_retro_summary", "omitted_by_role"] as const)(
  "summary dropping acknowledged final Great is rejected (%s)",
  async (mode) => {
    const pairs = makePairs(5);
    let detailDone = 14;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: detailDone }] };
      }
      if (path === batchDetailPath(BATCH_ID)) return makeDetail(detailDone, detailDone >= 15 ? [] : pairs.slice(4));
      if (path === batchSummaryPath(BATCH_ID)) {
        const base: Record<string, unknown> = {
          ...makeSummary(),
          grader: "user:acct-a",
          great_count: 0,
          keep_count: 15,
          answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
          labelers: [
            {
              grader: "user:acct-a",
              done_count: 15,
              total_items: 15,
              great_count: 0,
              keep_count: 15,
              answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
            },
          ],
        };
        if (mode === "omitted_by_role") {
          base.retro_summary = {
            batch_id: BATCH_ID,
            grader: "user:acct-a",
            total_triples: 5,
            active_triples: 5,
            withdrawn_triples: 0,
            complete_triples: 5,
            incomplete_triples: 0,
            counts: { great: 0, plain_keep: 15, fix: 0, dull: 0, drop: 0 },
          };
        }
        return base;
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      detailDone = 15;
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).toContain("Could not verify completion.");
    expect(host.querySelector('[data-testid="label-summary-retry"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Finished");
  },
);

test.each([
  { name: "great=0 rejected when 2 whole Great pairs and 1 withdrawal", summaryGreat: 0, expectPass: false },
  { name: "great=1 accepted when 2 whole Great pairs and 1 withdrawal", summaryGreat: 1, expectPass: true },
])(
  "omitted by_role bounds pair Great loss to withdrawn_triples: $name",
  async ({ summaryGreat, expectPass }) => {
    const pairs = makePairs(5);
    read.mockImplementation(async (path: string) => {
      const done = 13 + write.mock.calls.length;
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: done }] };
      }
      if (path === batchDetailPath(BATCH_ID)) return makeDetail(done, done >= 15 ? [] : pairs.slice(done - 10));
      if (path === batchSummaryPath(BATCH_ID)) {
        const plainKeep = 12 - summaryGreat;
        return {
          ...makeSummary(),
          grader: "user:acct-a",
          done_count: 12,
          total_items: 15,
          great_count: summaryGreat,
          keep_count: 12,
          answer_counts: { great: summaryGreat, keep: 12, fix: 0, dull: 0, drop: 0 },
          retro_summary: {
            batch_id: BATCH_ID,
            grader: "user:acct-a",
            total_triples: 5,
            active_triples: 4,
            withdrawn_triples: 1,
            complete_triples: 4,
            incomplete_triples: 1,
            counts: { great: summaryGreat, plain_keep: plainKeep, fix: 0, dull: 0, drop: 0 },
          },
          labelers: [
            {
              grader: "user:acct-a",
              done_count: 12,
              total_items: 15,
              great_count: summaryGreat,
              keep_count: 12,
              answer_counts: { great: summaryGreat, keep: 12, fix: 0, dull: 0, drop: 0 },
            },
          ],
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementation(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");
    await clickButton("Great");

    if (expectPass) {
      expect(host.textContent).toContain("Not finished");
      expect(host.textContent).toContain("12 of 15 cards finished");
      expect(host.textContent).toContain("1 pair is currently withdrawn from this set.");
    } else {
      expect(host.textContent).toContain("Could not load summary");
      expect(host.textContent).not.toContain("Finished");
    }
  },
);

test("PAIR_RETRO 409 Already saved distinguishes saved answer from assignment drift", async () => {
  const singles = makeSingles(2);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 13 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1 ? makeDetail(13, singles) : makeDetail(14, singles.slice(1));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Already saved as keep.");
  expect(host.textContent).not.toContain("This set changed.");
  expect(detailCalls).toBe(2);
});

test("PAIR_RETRO 409 Already saved on last whole keeps saved message visible on summary", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1
        ? makeDetail(14, pairs.slice(4))
        : { ...makeDetail(15, []), already_completed: 15, items: [] };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        great_count: 4,
        keep_count: 15,
        answer_counts: { great: 4, keep: 15, fix: 0, dull: 0, drop: 0 },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 15,
            total_items: 15,
            great_count: 4,
            keep_count: 15,
            answer_counts: { great: 4, keep: 15, fix: 0, dull: 0, drop: 0 },
          },
        ],
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Finished");
  expect(host.textContent).toContain("Already saved as keep.");
  expect(host.textContent).not.toContain("This set changed.");
});

test("PAIR_RETRO 409 Already saved as great records bucket so contradictory summary is rejected", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1
        ? makeDetail(14, pairs.slice(4))
        : { ...makeDetail(15, []), already_completed: 15, items: [] };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        grader: "user:acct-a",
        great_count: 0,
        keep_count: 15,
        answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
        labelers: [
          {
            grader: "user:acct-a",
            done_count: 15,
            total_items: 15,
            great_count: 0,
            keep_count: 15,
            answer_counts: { great: 0, keep: 15, fix: 0, dull: 0, drop: 0 },
          },
        ],
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as great." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("Could not load summary");
  expect(host.textContent).not.toContain("Finished");
});

test.each([
  { name: "omitted assignment_sha256", shaField: { assignment_sha256: undefined } },
  { name: "changed assignment_sha256", shaField: { assignment_sha256: "f".repeat(64) } },
])(
  "PAIR_RETRO 409 Already saved refuses refreshed detail with $name",
  async ({ shaField }) => {
    const pairs = makePairs(5);
    let detailCalls = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 14 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        return detailCalls === 1
          ? makeDetail(14, pairs.slice(4))
          : { ...makeDetail(15, []), already_completed: 15, items: [], ...shaField };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(host.textContent).toContain("This set changed. Reload the inbox before answering.");
    expect(host.textContent).not.toContain("Finished");
  },
);

async function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  await act(async () => {
    setter?.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

test("PAIR_RETRO 409 Already saved clears Add a note so it does not leak to the next item", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 13 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1
        ? makeDetail(13, pairs.slice(3))
        : makeDetail(14, pairs.slice(4));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }))
    .mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Add a note");
  const noteInput = host.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
  expect(noteInput).not.toBeNull();
  await setInputValue(noteInput, "invented-note-marker-485");

  await clickButton("Great");
  expect(host.textContent).toContain("Already saved as keep.");
  expect(host.querySelector('input[aria-label="Optional note"]')).toBeNull();
  expect(host.querySelector('[data-testid="label-add-note-link"]')).not.toBeNull();

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
  const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondBody.note).toBeNull();
});

test.each([
  { name: "mismatched grader", detailGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", detailGrader: { grader: undefined } },
])(
  "PAIR_RETRO entry rejects first detail with $name even when assignment_sha256 matches",
  async ({ detailGrader }) => {
    const singles = makeSingles(1);
    const requestedPaths: string[] = [];
    read.mockImplementation(async (path: string) => {
      requestedPaths.push(path);
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        return { ...makeDetail(9, singles), ...detailGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });

    await renderPage();
    expect(requestedPaths.some((p) => p.includes("retro_assignment_digest=1"))).toBe(true);
    await clickButton("Continue");
    await dismissGuideIfShown();

    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Card 10 of 15");
    expect(write).not.toHaveBeenCalled();
  },
);

test.each([
  { name: "mismatched grader", refreshGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", refreshGrader: { grader: undefined } },
])(
  "PAIR_RETRO stage change rejects refreshed detail with $name even when assignment_sha256 matches",
  async ({ refreshGrader }) => {
    const singles = makeSingles(1);
    const pairs = makePairs(5);
    let detailCalls = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        return detailCalls === 1
          ? makeDetail(9, singles)
          : { ...makeDetail(10, pairs), ...refreshGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");

    expect(detailCalls).toBe(2);
    expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load.");
    expect(host.textContent).not.toContain("Pair left 1");
  },
);

test.each([
  { name: "mismatched grader", refreshGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", refreshGrader: { grader: undefined } },
])(
  "PAIR_RETRO 409 Already saved recovery rejects refreshed detail with $name even when assignment_sha256 matches",
  async ({ refreshGrader }) => {
    const pairs = makePairs(5);
    let detailCalls = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        return detailCalls === 1
          ? makeDetail(10, pairs)
          : { ...makeDetail(12, pairs.slice(2)), ...refreshGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(detailCalls).toBe(2);
    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Card 13 of 15");
    expect(host.textContent).not.toContain("Pair left 3");
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test("PAIR_RETRO 409 Already saved closes Fix panel and clears fix note before the next item", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 13 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1
        ? makeDetail(13, pairs.slice(3))
        : makeDetail(14, pairs.slice(4));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }))
    .mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Fix");
  const fixInput = host.querySelector(
    'input[aria-label="What should change? A few words is enough."]',
  ) as HTMLInputElement;
  expect(fixInput).not.toBeNull();
  await setInputValue(fixInput, "invented-fix-marker-485");

  await clickButton("Save Fix");
  expect(host.textContent).toContain("Already saved as keep.");
  expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
  const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondBody.note).toBeNull();
});

test.each([
  { name: "mismatched grader", detailGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", detailGrader: { grader: undefined } },
])(
  "PAIR_RETRO entry rejects first detail with $name even when assignment_sha256 matches",
  async ({ detailGrader }) => {
    const singles = makeSingles(1);
    const requestedPaths: string[] = [];
    read.mockImplementation(async (path: string) => {
      requestedPaths.push(path);
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        return { ...makeDetail(9, singles), ...detailGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });

    await renderPage();
    expect(requestedPaths.some((p) => p.includes("retro_assignment_digest=1"))).toBe(true);
    await clickButton("Continue");
    await dismissGuideIfShown();

    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Card 10 of 15");
    expect(write).not.toHaveBeenCalled();
  },
);

test.each([
  { name: "mismatched grader", refreshGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", refreshGrader: { grader: undefined } },
])(
  "PAIR_RETRO stage change rejects refreshed detail with $name even when assignment_sha256 matches",
  async ({ refreshGrader }) => {
    const singles = makeSingles(1);
    const pairs = makePairs(5);
    let detailCalls = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        return detailCalls === 1
          ? makeDetail(9, singles)
          : { ...makeDetail(10, pairs), ...refreshGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");

    expect(detailCalls).toBe(2);
    expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load.");
    expect(host.textContent).not.toContain("Pair left 1");
  },
);

test.each([
  { name: "mismatched grader", refreshGrader: { grader: "user:acct-b" } },
  { name: "omitted grader", refreshGrader: { grader: undefined } },
])(
  "PAIR_RETRO 409 Already saved recovery rejects refreshed detail with $name even when assignment_sha256 matches",
  async ({ refreshGrader }) => {
    const pairs = makePairs(5);
    let detailCalls = 0;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        return detailCalls === 1
          ? makeDetail(10, pairs)
          : { ...makeDetail(12, pairs.slice(2)), ...refreshGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(detailCalls).toBe(2);
    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Card 13 of 15");
    expect(host.textContent).not.toContain("Pair left 3");
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test.each([
  {
    name: "omitted listing grader",
    listingGrader: {} as { grader?: string },
    detailGrader: "user:acct-b",
    allowed: false,
  },
  {
    name: "whitespace-only listing grader",
    listingGrader: { grader: "   " },
    detailGrader: "user:acct-b",
    allowed: false,
  },
  {
    name: "mismatched listing and detail grader",
    listingGrader: { grader: "user:acct-a" },
    detailGrader: "user:acct-b",
    allowed: false,
  },
  {
    name: "matching listing and detail grader",
    listingGrader: { grader: "user:acct-a" },
    detailGrader: "user:acct-a",
    allowed: true,
  },
])(
  "account entry for PAIR_RETRO batch handles $name (fail closed)",
  async ({ listingGrader, detailGrader, allowed }) => {
    const pairs = makePairs(5);
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { ...listingGrader, batches: [{ ...META, completed_count: 14 }] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        return { ...makeDetail(14, pairs.slice(4)), grader: detailGrader };
      }
      if (path === batchSummaryPath(BATCH_ID)) {
        return { ...makeSummary(), grader: detailGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementation(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        json: async () => ({
          ...body,
          surface: SURFACE,
          status: "ok",
          grader: detailGrader,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    if (allowed) {
      await dismissGuideIfShown();
      expect(host.textContent).toContain("Pair left 5");
      await clickButton("Keep");
      expect(write).toHaveBeenCalledTimes(1);
    } else {
      expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
      expect(host.textContent).not.toContain("Pair left 5");
      expect(write).not.toHaveBeenCalled();
    }
  },
);

test("visibilitychange refresh keeps Continue disabled while detail GET is in flight", async () => {
  mockSecret = "owner-secret";
  const singles = makeSingles(10);
  const deferreds: Array<(value: unknown) => void> = [];
  let detailCalls = 0;
  let listCalls = 0;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 8 }] });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return new Promise((resolve) => {
        deferreds.push(resolve);
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  const initialListCalls = listCalls;
  await clickButton("Continue");
  expect(detailCalls).toBe(1);

  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(listCalls).toBeGreaterThan(initialListCalls);
  const continueBtn = Array.from(host.querySelectorAll("button")).find((b) =>
    b.textContent?.startsWith("Continue"),
  ) as HTMLButtonElement | undefined;
  expect(continueBtn?.disabled).toBe(true);
  expect(detailCalls).toBe(1);

  await act(async () => {
    deferreds[0](makeDetail(8, singles.slice(8)));
  });
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 9");
  expect(write).not.toHaveBeenCalled();
});

test("late detail GET cannot reopen a PAIR_RETRO set omitted by a visibilitychange list refresh", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
  const singles = makeSingles(10);
  let omitBatch = false;
  let listCalls = 0;
  let resolveDetail: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      return Promise.resolve({
        grader: "user:acct-a",
        batches: omitBatch ? [] : [{ ...META, completed_count: 8 }],
      });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return new Promise((resolve) => {
        resolveDetail = resolve;
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  const initialListCalls = listCalls;
  await clickButton("Continue");
  expect(resolveDetail).not.toBeNull();

  omitBatch = true;
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(listCalls).toBeGreaterThan(initialListCalls);
  expect(host.textContent).not.toContain("Continue");

  await act(async () => {
    resolveDetail?.(makeDetail(8, singles.slice(8)));
  });

  expect(host.textContent).not.toContain("Invented single 9");
  expect(host.textContent).not.toContain("Continue");
  expect(write).not.toHaveBeenCalled();
});

test("stale loadNextStageCards detail still holding saved last single shows recovery instead of repeat save", async () => {
  const singles = makeSingles(10);
  const lastSingle = singles[9];
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      // Both initial and refresh erroneously return the already-saved last single.
      return makeDetail(9, [lastSingle]);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Invented single 10");
  expect(write).toHaveBeenCalledTimes(1);
});

test("stale 409 Already saved refresh still holding saved item shows recovery instead of repeat save", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return makeDetail(10, pairs);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("newer visibilitychange list omitting active PAIR_RETRO set closes guide without submitting", async () => {
  mockSecret = "owner-secret";
  const singles = makeSingles(10);
  let resolveDetail: ((value: unknown) => void) | null = null;
  let resolveSecondList: ((value: unknown) => void) | null = null;
  let listCalls = 0;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 8 }] });
      }
      return new Promise((resolve) => {
        resolveSecondList = resolve;
      });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return new Promise((resolve) => {
        resolveDetail = resolve;
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  await clickButton("Continue");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(resolveSecondList).not.toBeNull();

  // Resolve detail to the guide first, then return the refreshed list omitting this set.
  await act(async () => {
    resolveDetail?.(makeDetail(8, singles.slice(8)));
  });
  expect(host.textContent).toContain("How to answer");

  await act(async () => {
    resolveSecondList?.({ grader: "user:acct-a", batches: [] });
  });

  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");
  expect(host.textContent).not.toContain("How to answer");
  expect(host.textContent).not.toContain("Invented single 9");
  expect(write).not.toHaveBeenCalled();
});

test("pair-stage 409 Already saved returning backward 9/15 detail shows recovery instead of single 10", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1 ? makeDetail(10, pairs) : makeDetail(9, singles.slice(9));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Invented single 10");
  expect(write).toHaveBeenCalledTimes(1);
});

test("generic 409 Already saved blocks repeat save even after clicking Load next cards with stale detail", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return makeDetail(10, pairs);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Load next cards");

  await clickButton("Load next cards");
  expect(detailCalls).toBe(3);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("empty detail with withdrawn triples rejects stale 15/15 summary with zero withdrawn", async () => {
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: "user:acct-a",
        batches: [{ ...META, completed_count: 6, withdrawn_triples: 3 }],
      };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return { ...makeDetail(6, []), withdrawn_triples: 3 };
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...makeSummary(),
        done_count: 15,
        total_items: 15,
        retro_summary: {
          batch_id: BATCH_ID,
          grader: "user:acct-a",
          total_triples: 5,
          active_triples: 5,
          withdrawn_triples: 0,
          complete_triples: 5,
          incomplete_triples: 0,
        },
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  expect(host.textContent).toContain("0 left");
  expect(host.textContent).not.toContain("Done");
  expect(host.textContent).not.toContain("Finished");
  await clickButton("View summary");

  expect(host.textContent).toContain("Could not verify completion.");
  expect(host.textContent).not.toContain("Finished");
  expect(host.textContent).not.toContain("All saved");
  expect(write).not.toHaveBeenCalled();
});

test("delayed save receipt after list refresh and reopen to card 9 does not skip card 9", async () => {
  mockSecret = "owner-secret";
  const singles = makeSingles(10);
  let listCount = 0;
  let resolveSecondList: ((value: unknown) => void) | null = null;
  let resolveFirstSave: ((value: unknown) => void) | null = null;
  let resolveFirstDetail: ((value: unknown) => void) | null = null;
  let detailCalls = 0;
  let saveCalls = 0;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCount += 1;
      if (listCount === 1) {
        return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 7 }] });
      }
      if (listCount === 2) {
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 8 }] });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return new Promise((resolve) => {
          resolveFirstDetail = resolve;
        });
      }
      return Promise.resolve(makeDetail(8, singles.slice(8)));
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });
  write.mockImplementation((_url, _secret, req) => {
    saveCalls += 1;
    if (saveCalls === 1) {
      return new Promise((resolve) => {
        resolveFirstSave = resolve;
      });
    }
    return Promise.resolve(makeReceipt(req));
  });

  await renderPage();
  await clickButton("Continue");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    resolveFirstDetail?.(makeDetail(7, singles.slice(7)));
  });
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 8");

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  // Advanced list arrives while save for 8 is still in flight -> closes back to inbox
  await act(async () => {
    resolveSecondList?.({ grader: "user:acct-a", batches: [{ ...META, completed_count: 8 }] });
  });
  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");

  // Reopen at card 9, then release held receipt for card 8 -> must stay on card 9
  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Invented single 9");

  const firstBody = JSON.parse(String(write.mock.calls[0][2].body));
  await act(async () => {
    resolveFirstSave?.({
      ok: true,
      json: async () => ({ ...firstBody, surface: SURFACE, status: "ok", grader: "user:acct-a" }),
    });
  });

  expect(host.textContent).toContain("Invented single 9");
  expect(host.textContent).not.toContain("Invented single 10");

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
  const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondBody.item_key).toBe(singles[8].item_key);
});

test("pair-stage 409 Already saved returning 9/15 keeps trusted progress through Load next cards retry", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return detailCalls === 1 ? makeDetail(10, pairs) : makeDetail(9, singles.slice(9));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Load next cards");

  await clickButton("Load next cards");
  expect(detailCalls).toBe(3);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Invented single 10");
  expect(write).toHaveBeenCalledTimes(1);
});

test("409 Already saved whose reconciliation GET fails locks the card behind recovery panel", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeDetail(10, pairs);
      throw new Error("Transient GET failure");
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Your last answer was saved, but the next cards could not load. Try again.");
  expect(host.textContent).not.toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("partial withdrawal invalidates stale entry detail and closes finished 15/15 summary", async () => {
  mockSecret = "owner-secret";
  let resolveDetail: ((value: unknown) => void) | null = null;
  let resolveSecondList: ((value: unknown) => void) | null = null;
  let listCalls = 0;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({
          grader: "user:acct-a",
          batches: [{ ...META, completed_count: 15, withdrawn_triples: 0 }],
        });
      }
      return new Promise((resolve) => {
        resolveSecondList = resolve;
      });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return new Promise((resolve) => {
        resolveDetail = resolve;
      });
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return Promise.resolve({ ...makeSummary(), grader: "user:acct-a" });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  await clickButton("View summary");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    resolveDetail?.({ ...makeDetail(15, []), withdrawn_triples: 0 });
  });
  expect(host.textContent).toContain("Finished");

  await act(async () => {
    resolveSecondList?.({
      grader: "user:acct-a",
      batches: [{ ...META, completed_count: 12, withdrawn_triples: 1 }],
    });
  });

  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");
  expect(host.textContent).not.toContain("Finished");
  expect(write).not.toHaveBeenCalled();
});

test("entry rejects detail whose withdrawn_triples disagrees with the listing", async () => {
  const singles = makeSingles(10);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: "user:acct-a",
        batches: [{ ...META, completed_count: 0, withdrawn_triples: 1 }],
      };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return { ...makeDetail(0, singles), withdrawn_triples: 0 };
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  await clickButton("Start cards");

  expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
  expect(host.textContent).not.toContain("Invented single 1");
  expect(write).not.toHaveBeenCalled();
});

test("422 on PAIR_RETRO card locks it behind recovery panel without repeating POST", async () => {
  const pairs = makePairs(5);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      return makeDetail(10, pairs);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 422,
    text: async () => "This card is no longer available.",
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("This card is no longer available in this set.");
  expect(host.textContent).toContain("Load next cards");
  expect(host.textContent).not.toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("after 422 rejection, failed Load next cards retry says answer was not saved", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeDetail(10, pairs);
      throw new Error("Reload GET failed");
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 422,
    text: async () => "This card is no longer available.",
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");
  expect(host.textContent).toContain("Load next cards");

  await clickButton("Load next cards");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Your last answer was not saved, and fresh cards could not load.");
  expect(host.textContent).not.toContain("Your last answer was saved");
  expect(write).toHaveBeenCalledTimes(1);
});

test("after 422, empty incomplete Load next cards keeps truthful not-saved wording through second failure and recovers on third", async () => {
  const pairs = makePairs(5);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeDetail(10, pairs);
      if (detailCalls === 2) return makeDetail(10, []);
      if (detailCalls === 3) throw new Error("Second reload failed");
      return makeDetail(10, pairs.slice(1));
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 422,
    text: async () => "This card is no longer available.",
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  // 1st Load next cards: empty incomplete detail
  await clickButton("Load next cards");
  expect(host.textContent).toContain("Your last answer was not saved, and fresh cards could not load.");
  expect(host.textContent).not.toContain("Your last answer was saved");

  // 2nd Load next cards: transport failure
  await clickButton("Load next cards");
  expect(host.textContent).toContain("Your last answer was not saved, and fresh cards could not load.");
  expect(host.textContent).not.toContain("Your last answer was saved");

  // 3rd Load next cards: valid replacement card recovers without repeat POST
  await clickButton("Load next cards");
  expect(host.textContent).toContain("Pair left 2");
  expect(write).toHaveBeenCalledTimes(1);
});

test("after 422 at position 11, valid Load next cards accepts same item_key shifted to position 9 after withdrawal", async () => {
  const pairs = makePairs(5);
  const shiftedKey = pairs[0].item_key;
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 10, withdrawn_triples: 0 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return { ...makeDetail(10, pairs), withdrawn_triples: 0 };
      }
      return {
        ...makeDetail(8, [{ ...pairs[0], item_key: shiftedKey, position: 9 }]),
        withdrawn_triples: 1,
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 422,
    text: async () => "This card changed.",
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");
  expect(host.textContent).toContain("Load next cards");

  await clickButton("Load next cards");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("at 9/15, 409 Already saved for last single accepts valid lower post-withdrawal 8/15 pair detail", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(4);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9, withdrawn_triples: 0 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return { ...makeDetail(9, singles.slice(9)), withdrawn_triples: 0 };
      }
      return { ...makeDetail(8, pairs), withdrawn_triples: 1 };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => JSON.stringify({ detail: "Already saved as keep." }),
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("after saving single 10 and loading pair 11, late list showing 11 done closes obsolete pair 11", async () => {
  mockSecret = "owner-secret";
  const singles = makeSingles(10);
  const pairs = makePairs(5);
  let listCalls = 0;
  let detailCalls = 0;
  let resolveFirstDetail: ((value: unknown) => void) | null = null;
  let resolveSecondList: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 9 }] });
      }
      return new Promise((resolve) => {
        resolveSecondList = resolve;
      });
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return new Promise((resolve) => {
          resolveFirstDetail = resolve;
        });
      }
      return Promise.resolve(makeDetail(10, pairs));
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });
  write.mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    resolveFirstDetail?.(makeDetail(9, singles.slice(9)));
  });
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Pair left 1");

  // Refreshed list reports 11 done (ahead of pair 11's already_completed: 10 + itemIdx: 0 = 10)
  await act(async () => {
    resolveSecondList?.({ grader: "user:acct-a", batches: [{ ...META, completed_count: 11 }] });
  });

  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");
  expect(host.textContent).not.toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("loadNextStageCards accepts lower already_completed when withdrawn_triples increased", async () => {
  const singles = makeSingles(10);
  const pairs = makePairs(4);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [{ ...META, completed_count: 9, withdrawn_triples: 0 }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return { ...makeDetail(9, singles.slice(9)), withdrawn_triples: 0 };
      }
      return { ...makeDetail(8, pairs), withdrawn_triples: 1 };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Pair left 1");
  expect(write).toHaveBeenCalledTimes(1);
});

test("429 retry is cancelled when visibilitychange list closes PAIR_RETRO set during wait", async () => {
  jest.useFakeTimers();
  try {
    mockSecret = "owner-secret";
    const singles = makeSingles(10);
    let listCalls = 0;
    let resolveDetail: ((value: unknown) => void) | null = null;
    let resolveSecondList: ((value: unknown) => void) | null = null;

    read.mockImplementation((path: string) => {
      if (path.startsWith(batchesPath(true))) {
        listCalls += 1;
        if (listCalls === 1) {
          return Promise.resolve({ grader: "user:acct-a", batches: [{ ...META, completed_count: 7 }] });
        }
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      if (path === batchDetailPath(BATCH_ID)) {
        return new Promise((resolve) => {
          resolveDetail = resolve;
        });
      }
      return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
    });
    write.mockImplementation(async () => ({
      ok: false,
      status: 429,
      headers: { get: (k: string) => (k.toLowerCase() === "retry-after" ? "2" : null) },
      clone() {
        return this;
      },
      json: async () => ({ retry_after: 2 }),
      text: async () => "busy",
    }));

    await renderPage();
    await clickButton("Continue");
    await act(async () => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      resolveDetail?.(makeDetail(7, singles.slice(7)));
    });
    await dismissGuideIfShown();
    await clickButton("Keep");
    expect(write).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveSecondList?.({ grader: "user:acct-a", batches: [] });
    });
    expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");

    await act(async () => {
      jest.advanceTimersByTime(5000);
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(write).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});

test("after 422 at 1/33 with withdrawn_triples 1 unchanged, swap to 0/33 recovers and clears raw 422 text", async () => {
  const singles = makeSingles(22);
  const meta33 = { ...META, total_items: 33, completed_count: 1, withdrawn_triples: 1 };
  const raw422 = "Raw server 422: withdrawn card mismatch.";
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [meta33] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return {
          ...makeDetail(1, [singles[1]]),
          total_items: 33,
          withdrawn_triples: 1,
        };
      }
      return {
        ...makeDetail(0, [{ ...singles[0], card: { ...singles[0].card, title: "Restored single 1" } }]),
        total_items: 33,
        withdrawn_triples: 1,
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 422,
    text: async () => raw422,
  }));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Load next cards");

  await clickButton("Load next cards");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Restored single 1");
  expect(host.textContent).not.toContain(raw422);
  expect(write).toHaveBeenCalledTimes(1);
});

test("after 422 on card 21 at 20/33 with withdrawn_triples 1 unchanged, swap to 18/33 with card 21 behind two restored singles recovers and clears raw 422 text", async () => {
  const singles = makeSingles(22);
  const whole21 = {
    ...singles[20],
    position: 21,
    card: { ...singles[20].card, title: "Whole card 21" },
  };
  const restored19 = {
    ...singles[18],
    position: 19,
    card: { ...singles[18].card, title: "Restored single 19" },
  };
  const restored20 = {
    ...singles[19],
    position: 20,
    card: { ...singles[19].card, title: "Restored single 20" },
  };
  const meta33 = { ...META, total_items: 33, completed_count: 20, withdrawn_triples: 1 };
  const raw422 = "Raw server 422: queue changed behind withdrawal.";
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [meta33] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return {
          ...makeDetail(20, [whole21]),
          total_items: 33,
          withdrawn_triples: 1,
        };
      }
      const savedAfterSwap = Math.max(0, write.mock.calls.length - 1);
      const afterItems = [restored19, restored20, whole21].slice(savedAfterSwap);
      return {
        ...makeDetail(18 + savedAfterSwap, afterItems),
        total_items: 33,
        withdrawn_triples: 1,
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => ({
      ok: false,
      status: 422,
      text: async () => raw422,
    }))
    .mockImplementation(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain(
    "This card is no longer available in this set. Load fresh cards or return to the inbox.",
  );

  await clickButton("Load next cards");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Restored single 19");
  expect(host.textContent).not.toContain(raw422);

  await clickButton("Keep");
  expect(host.textContent).toContain("Restored single 20");
  await clickButton("Keep");
  expect(host.textContent).toContain("Whole card 21");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(4);
});

test.each([
  { name: "rejects drop of 3 (10 -> 7)", nextCompleted: 7, shouldAccept: false },
  { name: "accepts drop of 2 (10 -> 8)", nextCompleted: 8, shouldAccept: true },
])("0 -> 1 withdrawal after 10 singles $name", async ({ nextCompleted, shouldAccept }) => {
  const singles = makeSingles(12);
  const meta33 = { ...META, total_items: 33, completed_count: 9, withdrawn_triples: 0 };
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "user:acct-a", batches: [meta33] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return {
          ...makeDetail(9, [singles[9]]),
          total_items: 33,
          withdrawn_triples: 0,
        };
      }
      return {
        ...makeDetail(nextCompleted, [
          { ...singles[0], card: { ...singles[0].card, title: "Replacement after withdrawal" } },
        ]),
        total_items: 33,
        withdrawn_triples: 1,
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(detailCalls).toBe(2);
  if (shouldAccept) {
    expect(host.textContent).toContain("Replacement after withdrawal");
  } else {
    expect(host.textContent).not.toContain("Replacement after withdrawal");
    expect(host.textContent).toContain(
      "Your last answer was saved, but the next cards could not load. Try again.",
    );
  }
  expect(write).toHaveBeenCalledTimes(1);
});

test.each([
  { name: "1->1 swap at 9/15 accepts 6/15", beforeW: 1, afterW: 1, beforeC: 9, afterC: 6, shouldAccept: true },
  { name: "1->1 swap at 9/15 rejects 5/15", beforeW: 1, afterW: 1, beforeC: 9, afterC: 5, shouldAccept: false },
  { name: "2->1 swap at 6/15 accepts 4/15", beforeW: 2, afterW: 1, beforeC: 6, afterC: 4, shouldAccept: true },
  { name: "2->1 swap at 6/15 rejects 2/15", beforeW: 2, afterW: 1, beforeC: 6, afterC: 2, shouldAccept: false },
  { name: "2->1 swap at 8/15 accepts 5/15", beforeW: 2, afterW: 1, beforeC: 8, afterC: 5, shouldAccept: true },
  { name: "2->1 swap at 8/15 rejects 4/15", beforeW: 2, afterW: 1, beforeC: 8, afterC: 4, shouldAccept: false },
  { name: "1->2 swap at 11/15 accepts 5/15", beforeW: 1, afterW: 2, beforeC: 11, afterC: 5, shouldAccept: true },
  { name: "1->2 swap at 11/15 rejects 4/15", beforeW: 1, afterW: 2, beforeC: 11, afterC: 4, shouldAccept: false },
])(
  "five-triple 422 recovery $name",
  async ({ beforeW, afterW, beforeC, afterC, shouldAccept }) => {
    const singles = makeSingles(10);
    const pairs = makePairs(5);
    const staleCard = {
      ...pairs[1],
      position: beforeC + 1,
      card: {
        ...pairs[1].card,
        card_a: { ...pairs[1].card.card_a, title: "Stale whole A" },
        card_b: { ...pairs[1].card.card_b, title: "Stale whole B" },
      },
    };
    const restoredSingle = {
      ...singles[0],
      position: afterC + 1,
      card: { ...singles[0].card, title: "Newly restored single 1" },
    };
    const meta15 = { ...META, total_items: 15, completed_count: beforeC, withdrawn_triples: beforeW };
    const raw422 = "Raw server 422: triple swapped after completion.";
    let detailCalls = 0;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [meta15] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        if (detailCalls === 1) {
          return {
            ...makeDetail(beforeC, [staleCard]),
            total_items: 15,
            withdrawn_triples: beforeW,
          };
        }
        return {
          ...makeDetail(afterC, [restoredSingle]),
          total_items: 15,
          withdrawn_triples: afterW,
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 422,
      text: async () => raw422,
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");
    expect(host.textContent).toContain("Load next cards");

    await clickButton("Load next cards");
    expect(detailCalls).toBe(2);
    if (shouldAccept) {
      expect(host.textContent).toContain("Newly restored single 1");
      expect(host.textContent).not.toContain(raw422);
    } else {
      expect(host.textContent).not.toContain("Newly restored single 1");
      expect(host.textContent).toContain(
        "Your last answer was not saved, and fresh cards could not load. Return to the inbox and reopen this set.",
      );
    }
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test.each([
  { name: "0->1 at 9/15 accepts 6/15 (route witness)", beforeW: 0, afterW: 1, beforeC: 9, afterC: 6, shouldAccept: true },
  { name: "0->1 at 9/15 rejects 5/15", beforeW: 0, afterW: 1, beforeC: 9, afterC: 5, shouldAccept: false },
  { name: "0->0 at 9/15 rejects 8/15", beforeW: 0, afterW: 0, beforeC: 9, afterC: 8, shouldAccept: false },
  { name: "1->0 at 9/15 rejects 8/15", beforeW: 1, afterW: 0, beforeC: 9, afterC: 8, shouldAccept: false },
])(
  "five-triple 422 recovery after restored singles $name",
  async ({ beforeW, afterW, beforeC, afterC, shouldAccept }) => {
    const singles = makeSingles(10);
    const staleSingle = {
      ...singles[6],
      position: 7,
      card: { ...singles[6].card, title: "Stale restored single 7" },
    };
    const nextSingle = {
      ...singles[5],
      position: 6,
      card: { ...singles[5].card, title: "Refreshed single 6" },
    };
    const meta15 = { ...META, total_items: 15, completed_count: beforeC, withdrawn_triples: beforeW };
    const raw422 = "Raw server 422: withdrawn after restore.";
    let detailCalls = 0;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [meta15] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        if (detailCalls === 1) {
          return {
            ...makeDetail(beforeC, [staleSingle, { ...singles[9], position: 10 }]),
            total_items: 15,
            withdrawn_triples: beforeW,
          };
        }
        return {
          ...makeDetail(afterC, [nextSingle]),
          total_items: 15,
          withdrawn_triples: afterW,
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 422,
      text: async () => raw422,
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");
    await clickButton("Load next cards");
    expect(detailCalls).toBe(2);
    if (shouldAccept) {
      expect(host.textContent).toContain("Refreshed single 6");
      expect(host.textContent).not.toContain(raw422);
    } else {
      expect(host.textContent).not.toContain("Refreshed single 6");
      expect(host.textContent).toContain(
        "Your last answer was not saved, and fresh cards could not load. Return to the inbox and reopen this set.",
      );
    }
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test.each([
  { name: "10/15 w=0 -> 5/15 w=2 accepted", beforeW: 0, afterW: 2, beforeC: 10, afterC: 5, shouldAccept: true },
  { name: "10/15 w=0 -> 4/15 w=2 rejected", beforeW: 0, afterW: 2, beforeC: 10, afterC: 4, shouldAccept: false },
  { name: "8/15 w=2 -> 3/15 w=2 accepted", beforeW: 2, afterW: 2, beforeC: 8, afterC: 3, shouldAccept: true },
  { name: "8/15 w=2 -> 2/15 w=2 rejected", beforeW: 2, afterW: 2, beforeC: 8, afterC: 2, shouldAccept: false },
])(
  "409 Already saved after restored singles $name",
  async ({ beforeW, afterW, beforeC, afterC, shouldAccept }) => {
    const singles = makeSingles(10);
    const currentSingle = {
      ...singles[8],
      position: beforeC + 1,
      card: { ...singles[8].card, title: "Pending restored single" },
    };
    const remainingSingle = {
      ...singles[9],
      position: afterC + 1,
      card: { ...singles[9].card, title: "Remaining single after 409" },
    };
    const meta15 = { ...META, total_items: 15, completed_count: beforeC, withdrawn_triples: beforeW };
    let detailCalls = 0;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: "user:acct-a", batches: [meta15] };
      }
      if (path === batchDetailPath(BATCH_ID)) {
        detailCalls += 1;
        if (detailCalls === 1) {
          return {
            ...makeDetail(beforeC, [currentSingle, { ...singles[7], position: beforeC + 2 }]),
            total_items: 15,
            withdrawn_triples: beforeW,
          };
        }
        return {
          ...makeDetail(afterC, [remainingSingle]),
          total_items: 15,
          withdrawn_triples: afterW,
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => ({
      ok: false,
      status: 409,
      text: async () => JSON.stringify({ detail: "Already saved as keep." }),
    }));

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Great");
    expect(detailCalls).toBe(2);
    if (shouldAccept) {
      expect(host.textContent).toContain("Remaining single after 409");
      expect(host.textContent).toContain("Already saved as keep.");
    } else {
      expect(host.textContent).not.toContain("Remaining single after 409");
      expect(host.textContent).toContain("Load next cards");
    }
    expect(write).toHaveBeenCalledTimes(1);
  },
);

test.each([
  { role: "owner" as const, phase: "single" as const },
  { role: "labeler" as const, phase: "single" as const },
  { role: "owner" as const, phase: "whole" as const },
  { role: "labeler" as const, phase: "whole" as const },
])(
  "after saving in-session card then 409 Already saved on next card ($role, $phase), stale detail at prior count is rejected",
  async ({ role, phase }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const isWhole = phase === "whole";
      const startCompleted = isWhole ? 10 : 8;
      const items = isWhole ? pairs.slice(0, 2) : singles.slice(8, 10);
      const staleItem = isWhole ? { ...pairs[0], position: 11 } : { ...singles[0], position: 1 };
      const meta15 = { ...META, total_items: 15, completed_count: startCompleted, withdrawn_triples: 0 };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(startCompleted, items), total_items: 15, withdrawn_triples: 0 };
          }
          if (detailCalls === 2) {
            return { ...makeDetail(startCompleted + 1, items.slice(1)), total_items: 15, withdrawn_triples: 0 };
          }
          // Stale reply at startCompleted + 1 instead of startCompleted + 2
          return {
            ...makeDetail(startCompleted + 1, [staleItem] as ReturnType<typeof makeSingles> | ReturnType<typeof makePairs>),
            total_items: 15,
            withdrawn_triples: 0,
          };
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req))
        .mockImplementationOnce(async () => ({
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as keep." }),
        }));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Keep");
      await clickButton("Great");

      expect(detailCalls).toBe(3);
      expect(host.textContent).toContain("Load next cards");
      expect(host.textContent).not.toContain("Invented single 1");
      expect(write).toHaveBeenCalledTimes(2);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, nextCompleted: 7, shouldAccept: false },
  { role: "labeler" as const, nextCompleted: 7, shouldAccept: false },
  { role: "owner" as const, nextCompleted: 8, shouldAccept: true },
  { role: "labeler" as const, nextCompleted: 8, shouldAccept: true },
])(
  "with all 5 wholes pending at 10/15, 422 then 0->1 withdrawal ($role -> $nextCompleted/15)",
  async ({ role, nextCompleted, shouldAccept }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 10, withdrawn_triples: 0 };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(10, pairs), total_items: 15, withdrawn_triples: 0 };
          }
          return {
            ...makeDetail(nextCompleted, [
              { ...singles[0], position: 1, card: { ...singles[0].card, title: "Old single 1" } },
            ]),
            total_items: 15,
            withdrawn_triples: 1,
          };
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => ({
        ok: false,
        status: 422,
        text: async () => "This card changed.",
      }));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Keep");
      await clickButton("Load next cards");

      expect(detailCalls).toBe(2);
      if (shouldAccept) {
        expect(host.textContent).toContain("Old single 1");
      } else {
        expect(host.textContent).not.toContain("Old single 1");
        expect(host.textContent).toContain(
          "Your last answer was not saved, and fresh cards could not load. Return to the inbox and reopen this set.",
        );
      }
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, noteKind: "optional" as const, mismatch: "grader" as const },
  { role: "labeler" as const, noteKind: "optional" as const, mismatch: "sha" as const },
  { role: "owner" as const, noteKind: "fix" as const, mismatch: "sha" as const },
  { role: "labeler" as const, noteKind: "fix" as const, mismatch: "grader" as const },
])(
  "409 with $noteKind note followed by $mismatch mismatch then Load next cards clears note ($role)",
  async ({ role, noteKind, mismatch }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 9, withdrawn_triples: 0 };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(9, [singles[9]]), total_items: 15, withdrawn_triples: 0 };
          }
          if (detailCalls === 2) {
            const bad =
              mismatch === "grader"
                ? { grader: "user:acct-other" }
                : { assignment_sha256: "b".repeat(64) };
            return { ...makeDetail(10, pairs), total_items: 15, withdrawn_triples: 0, ...bad };
          }
          return { ...makeDetail(10, pairs), total_items: 15, withdrawn_triples: 0 };
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write
        .mockImplementationOnce(async () => ({
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as keep." }),
        }))
        .mockImplementationOnce(async (_url, _secret, req) => makeReceipt(req));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      if (noteKind === "optional") {
        await clickButton("Add a note");
        const input = host.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
        await setInputValue(input, "stale-optional-note");
        await clickButton("Great");
      } else {
        await clickButton("Fix");
        const input = host.querySelector(
          'input[aria-label="What should change? A few words is enough."]',
        ) as HTMLInputElement;
        await setInputValue(input, "stale-fix-note");
        await clickButton("Save Fix");
      }

      expect(detailCalls).toBe(2);
      expect(host.textContent).toContain("Load next cards");

      await clickButton("Load next cards");
      expect(detailCalls).toBe(3);
      expect(host.textContent).toContain("Pair left 1");
      await clickButton("Keep");
      expect(write).toHaveBeenCalledTimes(2);
      const secondPayload = JSON.parse(String(write.mock.calls[1][2].body));
      expect(secondPayload.note).toBeNull();
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, followUp: "stale" as const, reentry: "stale" as const },
  { role: "labeler" as const, followUp: "lost" as const, reentry: "stale" as const },
  { role: "owner" as const, followUp: "stale" as const, reentry: "current" as const },
  { role: "labeler" as const, followUp: "lost" as const, reentry: "current" as const },
  { role: "owner" as const, followUp: "stale" as const, reentry: "different_sha" as const },
])(
  "after 409 Already saved ($role, $followUp follow-up), Back to inbox -> Continue with $reentry detail",
  async ({ role, followUp, reentry }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const staleDetail = {
        ...makeDetail(8, singles.slice(8, 10)),
        total_items: 15,
        withdrawn_triples: 0,
      };
      const currentDetail = {
        ...makeDetail(9, [
          { ...singles[9], card: { ...singles[9].card, title: "Current next single 10" } },
          ...pairs,
        ] as ReturnType<typeof makeSingles> | ReturnType<typeof makePairs>),
        total_items: 15,
        withdrawn_triples: 0,
      };
      const differentShaDetail = {
        ...staleDetail,
        assignment_sha256: "c".repeat(64),
      };
      let phase: "initial" | "followup" | "reentry" = "initial";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: "user:acct-a",
            batches: [
              {
                ...META,
                total_items: 15,
                completed_count: phase === "reentry" && reentry === "current" ? 9 : 8,
                withdrawn_triples: 0,
              },
            ],
          };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          if (phase === "initial") return staleDetail;
          if (phase === "followup") {
            if (followUp === "lost") throw new Error("Network disconnected");
            return staleDetail;
          }
          if (reentry === "current") return currentDetail;
          if (reentry === "different_sha") return differentShaDetail;
          return staleDetail;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => {
        phase = "followup";
        return {
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as keep." }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(host.textContent).toContain("Back to inbox");
      expect(write).toHaveBeenCalledTimes(1);

      phase = "reentry";
      await clickButton("Back to inbox");
      await clickButton("Continue");

      if (reentry === "stale") {
        expect(host.textContent).toContain(
          "Could not verify this set. Reopen the inbox and try again.",
        );
        expect(host.textContent).not.toContain("Invented single 9");
        expect(write).toHaveBeenCalledTimes(1);
      } else if (reentry === "current") {
        expect(host.textContent).toContain("Current next single 10");
        expect(host.textContent).not.toContain("Invented single 9");
      } else {
        expect(host.textContent).toContain("Invented single 9");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, outcome: "409" as const, nextCompleted: 7, shouldAccept: false },
  { role: "labeler" as const, outcome: "409" as const, nextCompleted: 7, shouldAccept: false },
  { role: "owner" as const, outcome: "200" as const, nextCompleted: 7, shouldAccept: false },
  { role: "labeler" as const, outcome: "200" as const, nextCompleted: 8, shouldAccept: true },
])(
  "singles screen 9/15 with 1 pending single ($role, $outcome -> w=0->1, $nextCompleted/15)",
  async ({ role, outcome, nextCompleted, shouldAccept }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 9, withdrawn_triples: 0 };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(9, [singles[9]]), total_items: 15, withdrawn_triples: 0 };
          }
          return {
            ...makeDetail(
              nextCompleted,
              nextCompleted === 7
                ? [{ ...singles[0], position: 1, card: { ...singles[0].card, title: "Old single 1" } }]
                : pairs.slice(0, 4),
            ),
            total_items: 15,
            withdrawn_triples: 1,
          };
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        if (outcome === "409") {
          return {
            ok: false,
            status: 409,
            text: async () => JSON.stringify({ detail: "Already saved as keep." }),
          };
        }
        return makeReceipt(req);
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");

      expect(detailCalls).toBe(2);
      if (shouldAccept) {
        expect(host.textContent).toContain("Pair left 1");
      } else {
        expect(host.textContent).not.toContain("Old single 1");
        expect(host.textContent).toContain("Load next cards");
      }
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, firstRead: "direct" as const },
  { role: "labeler" as const, firstRead: "direct" as const },
  { role: "owner" as const, firstRead: "lost" as const },
  { role: "labeler" as const, firstRead: "wrong_grader" as const },
])(
  "generic 409 Already saved on whole 11 at 10/15 accepts valid 8/15 after withdrawal ($role, $firstRead)",
  async ({ role, firstRead }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 10, withdrawn_triples: 0 };
      const validDetail = {
        ...makeDetail(
          8,
          pairs.slice(1).map((p, idx) => ({
            ...p,
            position: 9 + idx,
            card: {
              ...p.card,
              card_a: { ...p.card.card_a, title: `Valid whole ${idx + 1}` },
            },
          })),
        ),
        total_items: 15,
        withdrawn_triples: 1,
      };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(10, pairs), total_items: 15, withdrawn_triples: 0 };
          }
          if (detailCalls === 2 && firstRead === "lost") {
            throw new Error("Network disconnected");
          }
          if (detailCalls === 2 && firstRead === "wrong_grader") {
            return { ...validDetail, grader: "user:acct-other" };
          }
          return validDetail;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => ({
        ok: false,
        status: 409,
        text: async () => JSON.stringify({ detail: "Already saved." }),
      }));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");

      if (firstRead !== "direct") {
        expect(host.textContent).toContain("Load next cards");
        await clickButton("Load next cards");
      }
      expect(host.textContent).toContain("Valid whole 1");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, mode: "double_stale" as const },
  { role: "labeler" as const, mode: "double_stale" as const },
  { role: "owner" as const, mode: "stale_then_current" as const },
  { role: "labeler" as const, mode: "stale_then_current" as const },
])(
  "rejected 409 detail keeps trusted withdrawal baseline for retries (History 1 singles: $role, $mode)",
  async ({ role, mode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 9, withdrawn_triples: 0 };
      const stale7 = {
        ...makeDetail(7, [{ ...singles[8], position: 8, card: { ...singles[8].card, title: "Old single 9" } }]),
        total_items: 15,
        withdrawn_triples: 1,
      };
      const current8 = {
        ...makeDetail(
          8,
          pairs.slice(1).map((p, idx) => ({
            ...p,
            position: 9 + idx,
            card: { ...p.card, card_a: { ...p.card.card_a, title: `Current whole ${idx + 1}` } },
          })),
        ),
        total_items: 15,
        withdrawn_triples: 1,
      };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(9, [singles[9]]), total_items: 15, withdrawn_triples: 0 };
          }
          if (detailCalls === 2) return stale7;
          return mode === "double_stale" ? stale7 : current8;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => ({
        ok: false,
        status: 409,
        text: async () => JSON.stringify({ detail: "Already saved as keep." }),
      }));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(detailCalls).toBe(2);
      expect(host.textContent).toContain("Load next cards");

      await clickButton("Load next cards");
      expect(detailCalls).toBe(3);
      if (mode === "double_stale") {
        expect(host.textContent).not.toContain("Old single 9");
        expect(host.textContent).toContain("Load next cards");
      } else {
        expect(host.textContent).toContain("Current whole 1");
      }
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([{ role: "owner" as const }, { role: "labeler" as const }])(
  "rejected 409 detail keeps trusted withdrawal baseline for retries (History 2 wholes: $role)",
  async ({ role }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const meta15 = { ...META, total_items: 15, completed_count: 10, withdrawn_triples: 0 };
      const stale7 = {
        ...makeDetail(7, [{ ...singles[0], position: 1, card: { ...singles[0].card, title: "Old single 1" } }]),
        total_items: 15,
        withdrawn_triples: 1,
      };
      const current8 = {
        ...makeDetail(
          8,
          pairs.slice(1).map((p, idx) => ({
            ...p,
            position: 9 + idx,
            card: { ...p.card, card_a: { ...p.card.card_a, title: `Current whole ${idx + 1}` } },
          })),
        ),
        total_items: 15,
        withdrawn_triples: 1,
      };
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: "user:acct-a", batches: [meta15] };
        }
        if (path === batchDetailPath(BATCH_ID)) {
          detailCalls += 1;
          if (detailCalls === 1) {
            return { ...makeDetail(10, pairs), total_items: 15, withdrawn_triples: 0 };
          }
          if (detailCalls === 2) return stale7;
          return current8;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => ({
        ok: false,
        status: 409,
        text: async () => JSON.stringify({ detail: "Already saved as keep." }),
      }));

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(detailCalls).toBe(2);
      expect(host.textContent).toContain("Load next cards");

      await clickButton("Load next cards");
      expect(detailCalls).toBe(3);
      expect(host.textContent).toContain("Current whole 1");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, history: "singles" as const, reentry: "stale" as const },
  { role: "labeler" as const, history: "singles" as const, reentry: "stale" as const },
  { role: "owner" as const, history: "wholes" as const, reentry: "stale" as const },
  { role: "labeler" as const, history: "wholes" as const, reentry: "current" as const },
])(
  "Back to inbox after 409 withdrawal blocks stale 7/15 list+detail ($role, $history, $reentry)",
  async ({ role, history, reentry }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const singles = makeSingles(10);
      const pairs = makePairs(5);
      const batchId = `label-pair-retro-back-${history}-${role}-${reentry}`;
      const startC = history === "singles" ? 9 : 10;
      const startItems = history === "singles" ? [singles[9]] : pairs;
      const stale7 = {
        ...makeDetail(7, [{ ...singles[7], position: 8, card: { ...singles[7].card, title: "Old single 8" } }]),
        batch_id: batchId,
        total_items: 15,
        withdrawn_triples: 1,
      };
      const current8 = {
        ...makeDetail(
          8,
          pairs.slice(1).map((p, idx) => ({
            ...p,
            position: 9 + idx,
            card: { ...p.card, card_a: { ...p.card.card_a, title: `Valid next whole ${idx + 1}` } },
          })),
        ),
        batch_id: batchId,
        total_items: 15,
        withdrawn_triples: 1,
      };
      window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
      let phase: "open" | "followup" | "reentry" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          const done = phase === "open" ? startC : reentry === "current" ? 8 : 7;
          const w = phase === "open" ? 0 : 1;
          return {
            grader: "user:acct-a",
            batches: [{ ...META, batch_id: batchId, total_items: 15, completed_count: done, withdrawn_triples: w }],
          };
        }
        if (path === batchDetailPath(batchId)) {
          if (phase === "open") {
            return { ...makeDetail(startC, startItems), batch_id: batchId, total_items: 15, withdrawn_triples: 0 };
          }
          if (phase === "followup") return stale7;
          return reentry === "current" ? current8 : stale7;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async () => {
        phase = "followup";
        return {
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as keep." }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(host.textContent).toContain("Back to inbox");

      phase = "reentry";
      await clickButton("Back to inbox");
      await clickButton("Continue");

      if (reentry === "stale") {
        expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
        expect(host.textContent).not.toContain("Old single 8");
        expect(write).toHaveBeenCalledTimes(1);
      } else {
        expect(host.textContent).toContain("Valid next whole 1");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, outcome: "409" as const, quota: false },
  { role: "labeler" as const, outcome: "200" as const, quota: false },
  { role: "owner" as const, outcome: "409" as const, quota: true },
  { role: "labeler" as const, outcome: "200" as const, quota: true },
])(
  "full unmount and remount blocks stale opening list+detail ($role, $outcome, quota=$quota)",
  async ({ role, outcome, quota }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    const origSetItem = Storage.prototype.setItem;
    const spy = quota
      ? jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (
          this: Storage,
          key: string,
          value: string,
        ) {
          if (key === "bainluck_retro_guard_v1") {
            throw new DOMException("Quota exceeded", "QuotaExceededError");
          }
          return origSetItem.call(this, key, value);
        })
      : null;
    try {
      const singles = makeSingles(10);
      const batchId = `label-pair-retro-remount-${role}-${outcome}-${quota}`;
      const staleOpening = {
        ...makeDetail(1, [{ ...singles[1], position: 2, card: { ...singles[1].card, title: "Opening single 2" } }]),
        batch_id: batchId,
        total_items: 15,
        withdrawn_triples: 0,
      };
      window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
      let remounted = false;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: "user:acct-a",
            batches: [{ ...META, batch_id: batchId, total_items: 15, completed_count: 1, withdrawn_triples: 0 }],
          };
        }
        if (path === batchDetailPath(batchId)) {
          if (!remounted && write.mock.calls.length === 1) throw new Error("Network dropped");
          return staleOpening;
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        if (outcome === "409") {
          return {
            ok: false,
            status: 409,
            text: async () => JSON.stringify({ detail: "Already saved as keep." }),
          };
        }
        return makeReceipt(req);
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(write).toHaveBeenCalledTimes(1);

      if (!quota) {
        const rawGuard = localStorage.getItem("bainluck_retro_guard_v1") ?? "";
        expect(rawGuard.length).toBeGreaterThan(0);
        expect(rawGuard).not.toContain("user:acct-a");
        expect(rawGuard).not.toContain("great");
        expect(rawGuard).not.toContain("keep");
        expect(rawGuard).not.toContain("Opening single 2");
        const parsed = JSON.parse(rawGuard) as Record<string, { exp: number }>;
        expect(Object.values(parsed)[0].exp).toBeGreaterThan(Date.now());
      }

      await act(async () => {
        root.unmount();
      });
      remounted = true;
      root = createRoot(host);
      await renderPage();
      await clickButton("Continue");

      expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
      expect(host.textContent).not.toContain("Opening single 2");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      spy?.mockRestore();
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, startDone: 7, bSavedDone: 9, stage: "singles" as const, quota: false, lostSecond: false },
  { role: "labeler" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, quota: false, lostSecond: false },
  { role: "owner" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, quota: false, lostSecond: true },
  { role: "labeler" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, quota: true, lostSecond: false },
])(
  "two-view matching retry 200 reconciles instead of offering already-saved item ($role, $stage, $startDone->$bSavedDone, lostSecond=$lostSecond, quota=$quota)",
  async ({ role, startDone, bSavedDone, stage, quota, lostSecond }) => {
    const prevAccess = mockAccess;
    const prevUid = mockUid;
    mockAccess = role;
    mockUid = `acct-tv-${role}-${stage}-${lostSecond ? "ls" : "ok"}-${quota ? "q" : "w"}`;
    const graderName = `user:${mockUid}`;
    const singles = makeSingles(10);
    const pairs = makePairs(5);
    const batchId = `label-pair-retro-v1-tv-${role}-${stage}-${lostSecond ? "ls" : "ok"}-${quota ? "q" : "w"}`;
    const sha = "c".repeat(64);
    const makeTvDetail = (done: number) => ({
      ...makeDetail(done, done < 10 ? singles.slice(done) : pairs.slice(done - 10)),
      batch_id: batchId,
      grader: graderName,
      assignment_sha256: sha,
    });
    const origSetItem = Storage.prototype.setItem;
    let spy: jest.SpyInstance | null = null;
    if (quota) {
      spy = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
        if (k === "bainluck_retro_guard_v1") {
          const err = new Error("QuotaExceededError");
          err.name = "QuotaExceededError";
          throw err;
        }
        return origSetItem.call(this, k, v);
      });
    }

    try {
      window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
      let serverDone = startDone;
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...META, batch_id: batchId, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(batchId)) {
          detailCalls += 1;
          return makeTvDetail(serverDone);
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        serverDone = bSavedDone;
        const body = JSON.parse(String(req.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: graderName }),
        };
      });

      // Open View A first while server and storage are at startDone.
      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      const firstExpectedLabel = stage === "singles" ? `Invented single ${startDone + 1}` : `Pair left ${startDone - 9}`;
      const secondAlreadySavedLabel = stage === "singles" ? `Invented single ${bSavedDone}` : `Pair left ${bSavedDone - 10}`;
      const nextUnsavedLabel = stage === "singles" ? `Invented single ${bSavedDone + 1}` : `Pair left ${bSavedDone - 9}`;
      expect(host.textContent).toContain(firstExpectedLabel);
      expect(detailCalls).toBe(1);

      if (!quota) {
        const scopeHash = sha256Hex(`${graderName}\0${batchId}\0${sha}`);
        const prevRaw = localStorage.getItem("bainluck_retro_guard_v1");
        const parsed = prevRaw ? JSON.parse(prevRaw) : {};
        if (lostSecond) {
          // Simulate B having saved startDone+1 (delivered) and startDone+2 (receipt lost), then reopening at bSavedDone.
          const firstKey = stage === "singles" ? singles[startDone].item_key : pairs[startDone - 10].item_key;
          parsed[scopeHash] = {
            exp: Date.now() + 24 * 60 * 60 * 1000,
            floor: startDone + 1,
            total: 15,
            withdrawn: 0,
            pendingPairs: null,
            pendingSingles: null,
            keyHashes: [sha256Hex(`${scopeHash}\0${firstKey}`)],
          };
          localStorage.setItem("bainluck_retro_guard_v1", JSON.stringify(parsed));

          // Simulate B reopening at bSavedDone via startBatch (writes floor: bSavedDone).
          const prevServer = serverDone;
          serverDone = bSavedDone;
          const bRootEl = document.createElement("div");
          document.body.appendChild(bRootEl);
          const bRoot = createRoot(bRootEl);
          try {
            await act(async () => {
              bRoot.render(<LabelPage />);
            });
            const bBtn = Array.from(bRootEl.querySelectorAll("button")).find((b) =>
              b.textContent?.startsWith("Continue"),
            ) as HTMLButtonElement | undefined;
            expect(bBtn).toBeDefined();
            await act(async () => {
              bBtn?.click();
            });
          } finally {
            await act(async () => {
              bRoot.unmount();
            });
            bRootEl.remove();
            serverDone = prevServer;
          }
          const updatedGuard = JSON.parse(localStorage.getItem("bainluck_retro_guard_v1") || "{}")[scopeHash];
          expect(updatedGuard.floor).toBe(bSavedDone);
        } else {
          // Both receipts delivered into shared guard storage while View A stayed open.
          const k1 = stage === "singles" ? singles[startDone].item_key : pairs[startDone - 10].item_key;
          const k2 = stage === "singles" ? singles[startDone + 1].item_key : pairs[startDone - 9].item_key;
          parsed[scopeHash] = {
            exp: Date.now() + 24 * 60 * 60 * 1000,
            floor: bSavedDone,
            total: 15,
            withdrawn: 0,
            pendingPairs: null,
            pendingSingles: null,
            keyHashes: [sha256Hex(`${scopeHash}\0${k1}`), sha256Hex(`${scopeHash}\0${k2}`)],
          };
          localStorage.setItem("bainluck_retro_guard_v1", JSON.stringify(parsed));
        }
      }

      const callsBeforeSave = detailCalls;
      await clickButton("Keep");

      // Must reconcile via GET instead of advancing locally onto the already-saved second item.
      expect(detailCalls).toBe(callsBeforeSave + 1);
      expect(host.textContent).not.toContain(secondAlreadySavedLabel);
      expect(host.textContent).toContain(nextUnsavedLabel);
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      spy?.mockRestore();
      mockAccess = prevAccess;
      mockUid = prevUid;
    }
  },
);

test.each([
  { role: "owner" as const, startDone: 7, bSavedDone: 9, stage: "singles" as const, mode: "firstReceiptOnly" as const },
  { role: "labeler" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, mode: "firstReceiptOnly" as const },
  { role: "owner" as const, startDone: 7, bSavedDone: 9, stage: "singles" as const, mode: "serverAlreadySaved" as const },
  { role: "labeler" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, mode: "serverAlreadySaved" as const },
])(
  "two-view matching retry 200 reconciles from first receipt or server already_saved ($role, $stage, $mode)",
  async ({ role, startDone, bSavedDone, stage, mode }) => {
    const prevAccess = mockAccess;
    const prevUid = mockUid;
    mockAccess = role;
    mockUid = `acct-as-${role}-${stage}-${mode}`;
    const graderName = `user:${mockUid}`;
    const singles = makeSingles(10);
    const pairs = makePairs(5);
    const batchId = `label-pair-retro-v1-as-${role}-${stage}-${mode}`;
    const sha = "d".repeat(64);
    const makeAsDetail = (done: number) => ({
      ...makeDetail(done, done < 10 ? singles.slice(done) : pairs.slice(done - 10)),
      batch_id: batchId,
      grader: graderName,
      assignment_sha256: sha,
    });

    try {
      window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
      let serverDone = startDone;
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...META, batch_id: batchId, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(batchId)) {
          detailCalls += 1;
          return makeAsDetail(serverDone);
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        serverDone = bSavedDone;
        const body = JSON.parse(String(req.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ...body,
            surface: SURFACE,
            status: "ok",
            grader: graderName,
            ...(mode === "serverAlreadySaved" ? { already_saved: true } : {}),
          }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      const firstExpectedLabel = stage === "singles" ? `Invented single ${startDone + 1}` : `Pair left ${startDone - 9}`;
      const secondAlreadySavedLabel = stage === "singles" ? `Invented single ${bSavedDone}` : `Pair left ${bSavedDone - 10}`;
      const nextUnsavedLabel = stage === "singles" ? `Invented single ${bSavedDone + 1}` : `Pair left ${bSavedDone - 9}`;
      expect(host.textContent).toContain(firstExpectedLabel);

      if (mode === "firstReceiptOnly") {
        // B received only the 1st receipt (no floor past startDone+1, no 2nd key) and closed without reopening.
        const scopeHash = sha256Hex(`${graderName}\0${batchId}\0${sha}`);
        const firstKey = stage === "singles" ? singles[startDone].item_key : pairs[startDone - 10].item_key;
        const prevRaw = localStorage.getItem("bainluck_retro_guard_v1");
        const parsed = prevRaw ? JSON.parse(prevRaw) : {};
        parsed[scopeHash] = {
          exp: Date.now() + 24 * 60 * 60 * 1000,
          floor: startDone + 1,
          total: 15,
          withdrawn: 0,
          pendingPairs: null,
          pendingSingles: null,
          keyHashes: [sha256Hex(`${scopeHash}\0${firstKey}`)],
        };
        localStorage.setItem("bainluck_retro_guard_v1", JSON.stringify(parsed));
      }

      const callsBeforeSave = detailCalls;
      await clickButton("Keep");

      expect(detailCalls).toBe(callsBeforeSave + 1);
      expect(host.textContent).not.toContain(secondAlreadySavedLabel);
      expect(host.textContent).toContain(nextUnsavedLabel);
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
      mockUid = prevUid;
    }
  },
);

test.each([
  { role: "owner" as const, startDone: 7, bSavedDone: 9, stage: "singles" as const, finish: false },
  { role: "labeler" as const, startDone: 10, bSavedDone: 12, stage: "wholes" as const, finish: false },
  { role: "owner" as const, startDone: 13, bSavedDone: 15, stage: "wholes" as const, finish: true },
])(
  "delayed fresh save 200 reconciles against current server progress ($role, $startDone->$bSavedDone, finish=$finish)",
  async ({ role, startDone, bSavedDone, stage, finish }) => {
    const prevAccess = mockAccess;
    const prevUid = mockUid;
    mockAccess = role;
    mockUid = `acct-df-${role}-${startDone}`;
    const graderName = `user:${mockUid}`;
    const singles = makeSingles(10);
    const pairs = makePairs(5);
    const batchId = `label-pair-retro-v1-df-${role}-${startDone}`;
    const sha = "e".repeat(64);
    const makeDfDetail = (done: number) => ({
      ...makeDetail(done, done < 10 ? singles.slice(done) : pairs.slice(done - 10)),
      batch_id: batchId,
      grader: graderName,
      assignment_sha256: sha,
    });

    try {
      window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
      let serverDone = startDone;
      let detailCalls = 0;
      let resolveFirstSave: ((val: unknown) => void) | null = null;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return { grader: graderName, batches: [{ ...META, batch_id: batchId, completed_count: serverDone }] };
        }
        if (path === batchDetailPath(batchId)) {
          detailCalls += 1;
          return makeDfDetail(serverDone);
        }
        if (path === batchSummaryPath(batchId)) {
          return { ...makeSummary(), grader: graderName, batch_id: batchId, done_count: 15, total_items: 15 };
        }
        throw new Error(`Unexpected GET ${path}`);
      });
      write.mockImplementationOnce(
        (_url, _secret, req) =>
          new Promise((resolve) => {
            serverDone = bSavedDone;
            const body = JSON.parse(String(req.body));
            resolveFirstSave = () =>
              resolve({
                ok: true,
                status: 200,
                json: async () => ({ ...body, surface: SURFACE, status: "ok", grader: graderName }),
              });
          }),
      );

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      const callsBeforeSave = detailCalls;

      // Start fresh save (delayed); meanwhile another browser advances to bSavedDone without writing A's storage.
      await clickButton("Keep");
      expect(write).toHaveBeenCalledTimes(1);

      await act(async () => {
        resolveFirstSave?.(undefined);
      });

      expect(detailCalls).toBe(callsBeforeSave + 1);
      if (finish) {
        expect(host.textContent).not.toContain("Pair left 5");
        expect(host.textContent).toContain("Finished");
      } else {
        const secondSaved = stage === "singles" ? `Invented single ${bSavedDone}` : `Pair left ${bSavedDone - 10}`;
        const nextUnsaved = stage === "singles" ? `Invented single ${bSavedDone + 1}` : `Pair left ${bSavedDone - 9}`;
        expect(host.textContent).not.toContain(secondSaved);
        expect(host.textContent).toContain(nextUnsaved);
      }
    } finally {
      mockAccess = prevAccess;
      mockUid = prevUid;
    }
  },
);

test("note_not_saved retry warns grader and does not increment saved count on PAIR_RETRO", async () => {
  const prevUid = mockUid;
  mockUid = "acct-nns-retro";
  const graderName = `user:${mockUid}`;
  const singles = makeSingles(10);
  const batchId = "label-pair-retro-v1-nns";
  const sha = "a".repeat(64);
  try {
    window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
    let serverDone = 7;
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { grader: graderName, batches: [{ ...META, batch_id: batchId, completed_count: serverDone }] };
      }
      if (path === batchDetailPath(batchId)) {
        return {
          ...makeDetail(serverDone, singles.slice(serverDone)),
          batch_id: batchId,
          grader: graderName,
          assignment_sha256: sha,
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      serverDone = 8;
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ...body,
          surface: SURFACE,
          status: "ok",
          grader: graderName,
          already_saved: true,
          note_not_saved: true,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");

    expect(host.textContent).toContain("Already saved. Your new note was not saved.");
    expect(host.textContent).toContain("0 saved");
    expect(host.textContent).toContain("Invented single 9");
  } finally {
    mockUid = prevUid;
  }
});
