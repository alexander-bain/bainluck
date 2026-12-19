/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchesPath, batchDetailPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let mockAccess = "owner";
let mockUid = "acct-owner";
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: mockUid } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => ({ mode: "account", accessLevel: mockAccess, secret: "", email: null }),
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

function makeDetail(alreadyCompleted: number, items: ReturnType<typeof makeSingles> | ReturnType<typeof makePairs>) {
  return {
    ...META,
    already_completed: alreadyCompleted,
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
    answer_counts: { great: 5, keep: 10, fix: 0, dull: 0, drop: 0 },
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
      return { batches: [{ ...META, completed_count: savedCount }] };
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
  expect(detailCalls).toBe(2);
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
      return { batches: [{ ...META, completed_count: savedCount }] };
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
      return { batches: [{ ...META, completed_count: savedCount }] };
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
      return { batches: [{ ...META, completed_count: savedByUid[uid] }] };
    }
    if (path === batchDetailPath(BATCH_ID)) {
      const done = savedByUid[uid];
      if (done < 10) return makeDetail(done, singles.slice(done));
      return makeDetail(done, pairs.slice(done - 10));
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      summaryByUid[uid] += 1;
      return makeSummary();
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    savedByUid[mockUid] += 1;
    return makeReceipt(req);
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
