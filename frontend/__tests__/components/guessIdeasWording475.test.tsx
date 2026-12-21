/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { sha256Hex } from "@/lib/sha256";
import { batchesPath, batchDetailPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: "acct-owner" } }),
}));
let mockAccess = "owner";
let mockSecret = "";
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

const BATCH_ID = "label-guess-ideas-v1-01";
const SURFACE = "label_triage";
const CHOICES = [
  { value: "great", label: "Great", hint: "Standout card." },
  { value: "keep", label: "Keep", hint: "Good as it is." },
  { value: "fix", label: "Fix", hint: "Needs better words." },
  { value: "dull", label: "Dull", hint: "Not interesting." },
  { value: "drop", label: "Drop", hint: "Wrong or broken." },
];
const CANONICAL_KEY = "fun:kalshi:elig-1";
const ORIG_TITLE = "Will it snow at Paperport 1?";
const UPDATED_TITLE = "Will it rain at Paperport 1 updated?";

const META = {
  batch_id: BATCH_ID,
  surface: SURFACE,
  question_kind: "keep_fix_drop",
  title: "Would you play? · Set 1",
  short_label: "Would you play? · Set 1",
  total_items: 1,
  completed_count: 0,
  example_count: 0,
  used_for: "Tests which picks you enjoy.",
  start_here: true,
};

function makeDetail(title: string) {
  return {
    ...META,
    grader: "Helper",
    already_completed: 0,
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: CHOICES,
    items: [
      {
        item_key: CANONICAL_KEY,
        position: 1,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      },
    ],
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

test("sends canonical item_key with displayed_title_sha256 and prompts reload on 409", async () => {
  let currentTitle = ORIG_TITLE;
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [META] };
    if (path === batchDetailPath(BATCH_ID)) {
      detailCalls += 1;
      return makeDetail(currentTitle);
    }
    if (path === batchSummaryPath(BATCH_ID)) {
      return {
        ...META,
        done_count: 1,
        labelers: [],
        other_labeler_count: 0,
        peer_overlap_items: 0,
        peer_matched_items: 0,
        peer_agreement_rate: null,
        answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 0 },
        ideas_summary: {
          batch_id: BATCH_ID,
          grader: null,
          answered_items: 1,
          total_items: 1,
          counts: { great: 0, plain_keep: 1, fix: 0, dull: 0, drop: 0 },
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
    throw new Error(`Unexpected GET ${path}`);
  });

  // First POST gets 409 (card wording changed after open)
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => "This card changed. Reload this set before answering.",
  }));
  // Second POST (after reload) succeeds
  write.mockImplementationOnce(async (_url, _secret, req: RequestInit) => ({
    ok: true,
    json: async () => ({
      ...JSON.parse(String(req.body)),
      surface: SURFACE,
      status: "ok",
    }),
  }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  expect(host.textContent).toContain(ORIG_TITLE);

  await clickButton("Keep");
  const firstPayload = JSON.parse(String(write.mock.calls[0][2].body));
  expect(firstPayload.item_key).toBe(CANONICAL_KEY);
  expect(firstPayload.displayed_title_sha256).toBe(sha256Hex(ORIG_TITLE));
  expect(host.textContent).toContain("This card changed. Reload this set before answering.");
  expect(host.textContent).toContain("Reload set");

  // Reload updates to new title, and second submit sends the updated displayed_title_sha256
  currentTitle = UPDATED_TITLE;
  await clickButton("Reload set");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain(UPDATED_TITLE);

  await clickButton("Keep");
  const secondPayload = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondPayload.item_key).toBe(CANONICAL_KEY);
  expect(secondPayload.displayed_title_sha256).toBe(sha256Hex(UPDATED_TITLE));
  expect(write).toHaveBeenCalledTimes(2);
});

const EXTRA_BATCH_ID = "label-guess-ideas-v1-extra-01";
const EXTRA_META = {
  ...META,
  batch_id: EXTRA_BATCH_ID,
  title: "Would you play? · Extra 1",
  short_label: "Would you play? · Extra 1",
  total_items: 2,
  completed_count: 0,
  start_here: false,
};

function makeExtraDetail(alreadyCompleted: number) {
  return {
    ...EXTRA_META,
    grader: "Helper",
    completed_count: alreadyCompleted,
    already_completed: alreadyCompleted,
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: CHOICES,
    items: [1, 2]
      .filter((pos) => pos > alreadyCompleted)
      .map((pos) => ({
      item_key: `fun:kalshi:extra-${pos}`,
      position: pos,
      kind: "keep_fix_drop",
      prompt: "Would you want to guess the chance?",
      card: {
        title: `Will it snow at Paperport Extra ${pos}?`,
        category: "weather",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: "From the archive.",
      },
    })),
  };
}

test("explicit ?batch= missing from inbox shows notice and never opens another set", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  const requestedPaths: string[] = [];

  read.mockImplementation(async (path: string) => {
    requestedPaths.push(path);
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: "Helper",
        batches: [
          META,
          {
            ...META,
            batch_id: "label-guess-ideas-v1-02",
            title: "Would you play? · Set 2",
            short_label: "Would you play? · Set 2",
            start_here: false,
          },
        ],
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();

  const alert = host.querySelector('[data-testid="missing-picked-batch"]');
  expect(alert).not.toBeNull();
  expect(alert?.textContent).toContain("This requested set is not in your inbox right now.");
  expect(host.textContent).not.toContain("Start cards");
  expect(host.textContent).not.toContain("Continue (");
  expect(requestedPaths.some((p) => p.includes(`/batch/${BATCH_ID}`))).toBe(false);
  expect(write).not.toHaveBeenCalled();
});

test("extra-01 present in inbox opens, saves card 1, pauses, and resumes on card 2", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let doneCount = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: "Helper",
        batches: [
          META,
          { ...EXTRA_META, completed_count: doneCount },
        ],
      };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      if (doneCount === 1) {
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?"),
          },
        };
      }
      return makeExtraDetail(doneCount);
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  write.mockImplementation(async (_url, _secret, req: RequestInit) => {
    doneCount = 1;
    return {
      ok: true,
      json: async () => ({
        ...JSON.parse(String(req.body)),
        surface: SURFACE,
        status: "ok",
        grader: "Helper",
      }),
    };
  });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Will it snow at Paperport Extra 1?");

  await clickButton("Keep");
  expect(host.textContent).toContain("Will it snow at Paperport Extra 2?");
  expect(write).toHaveBeenCalledTimes(1);
  const payload = JSON.parse(String(write.mock.calls[0][2].body));
  expect(payload.batch_id).toBe(EXTRA_BATCH_ID);
  expect(payload.displayed_title_sha256).toBe(sha256Hex("Will it snow at Paperport Extra 1?"));

  // Pause & reopen from inbox: resumes directly on card 2
  act(() => root.unmount());
  host.remove();
  host = document.createElement("main");
  document.body.appendChild(host);
  root = createRoot(host);
  window.history.replaceState({}, "", "/grade/label");

  await renderPage();
  await clickButton("Would you play? · Extra 1");
  await clickButton("Continue (1 left)");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Will it snow at Paperport Extra 2?");
});

test.each([0, 1, 2])(
  "explicit selection restores extra-01 when it returns after omission (%i intermediate started sets)",
  async (startedCount) => {
    mockSecret = "tok";
    window.history.replaceState({}, "", "/grade/label");
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });

    const initialBatches = [
      { ...META, start_here: true },
      EXTRA_META,
    ];
    const initialOrder = [
      { id: BATCH_ID, record_only: false, start_here: true },
      { id: EXTRA_BATCH_ID, record_only: false, start_here: false },
    ];
    const intermediateBatches = [
      {
        ...META,
        completed_count: startedCount >= 1 ? 1 : 0,
        start_here: true,
      },
      {
        ...META,
        batch_id: "label-guess-ideas-v1-02",
        title: "Would you play? · Set 2",
        short_label: "Would you play? · Set 2",
        completed_count: startedCount >= 2 ? 1 : 0,
        start_here: false,
      },
    ];
    const intermediateOrder = [
      { id: BATCH_ID, record_only: false, start_here: true },
      { id: "label-guess-ideas-v1-02", record_only: false, start_here: false },
    ];

    let phase: "initial" | "omitted" | "restored" = "initial";
    const requestedDetails: string[] = [];

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        if (phase === "omitted") {
          return { grader: "Helper", batches: intermediateBatches, inbox_order: intermediateOrder };
        }
        return { grader: "Helper", batches: initialBatches, inbox_order: initialOrder };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        requestedDetails.push(path);
        return makeExtraDetail(0);
      }
      if (path.startsWith("/api/admin/ranking/label/")) {
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0 };
      }
      return { counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
    });

    await renderPage();
    // Explicitly select extra-01 in slot 2
    await clickButton("Would you play? · Extra 1");
    expect(host.textContent).toContain("Start cards");

    // Refresh 1: omit extra-01 with 0/1/2 started numbered sets
    phase = "omitted";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(host.querySelector('[data-testid="missing-picked-batch"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Start cards");
    expect(host.textContent).not.toContain("Continue (");

    // Refresh 2: restore extra-01 in slot 2 -> explicit selection restored automatically
    phase = "restored";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(host.querySelector('[data-testid="missing-picked-batch"]')).toBeNull();
    await clickButton("Start cards");
    await dismissGuideIfShown();
    expect(requestedDetails).toEqual([batchDetailPath(EXTRA_BATCH_ID)]);
    expect(host.textContent).toContain("Will it snow at Paperport Extra 1?");
  },
);

test.each(["wrong_item_key", "unreadable_json"] as const)(
  "final card (%s) HTTP 200 receipt holds card and never renders Finished/Saved",
  async (mode) => {
    window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
    const lastMeta = { ...META, total_items: 40, completed_count: 39 };
    const lastDetail = {
      ...makeDetail(ORIG_TITLE),
      total_items: 40,
      completed_count: 39,
      already_completed: 39,
      items: [
        {
          ...makeDetail(ORIG_TITLE).items[0],
          position: 40,
        },
      ],
    };

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(BATCH_ID)) return lastDetail;
      if (path === batchSummaryPath(BATCH_ID)) {
        return {
          ...lastMeta,
          done_count: 39,
          labelers: [],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 0, keep: 39, fix: 0, dull: 0, drop: 0 },
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            known_clean_seen: 0,
            known_clean_kept: 0,
            passed: null,
          },
        };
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
              position: 40,
              item_key: "fun:kalshi:wrong-item",
              answer: "keep",
              surface: SURFACE,
            }),
    }));

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    expect(host.textContent).toContain(ORIG_TITLE);

    await clickButton("Keep");
    expect(host.textContent).toContain(
      "Nothing was saved for this card. You can try again.",
    );
    expect(host.textContent).toContain(ORIG_TITLE);
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("All saved");
    expect(host.textContent).not.toContain("cards finished");
  },
);

test.each([0, 1, 2])(
  "explicit selection stays protected when omission is followed by failed list refresh (%i started)",
  async (startedCount) => {
    mockSecret = "tok";
    window.history.replaceState({}, "", "/grade/label");
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });

    const initialBatches = [
      { ...META, total_items: 40, completed_count: startedCount >= 1 ? 1 : 0, start_here: true },
      { ...EXTRA_META, total_items: 40, completed_count: 0 },
    ];
    const initialOrder = [
      { id: BATCH_ID, record_only: false, start_here: true },
      { id: EXTRA_BATCH_ID, record_only: false, start_here: false },
    ];
    const omittedBatches = [
      {
        ...META,
        total_items: 40,
        completed_count: startedCount >= 1 ? 1 : 0,
        start_here: true,
      },
      {
        ...META,
        batch_id: "label-guess-ideas-v1-02",
        title: "Would you play? · Set 2",
        short_label: "Would you play? · Set 2",
        total_items: 40,
        completed_count: startedCount >= 2 ? 1 : 0,
        start_here: false,
      },
    ];
    const omittedOrder = [
      { id: BATCH_ID, record_only: false, start_here: true },
      { id: "label-guess-ideas-v1-02", record_only: false, start_here: false },
    ];

    let phase: "initial" | "omitted" | "failed" | "restored" = "initial";
    const requestedDetails: string[] = [];

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        if (phase === "failed") {
          throw new Error("Network temporarily unavailable");
        }
        if (phase === "omitted") {
          return { grader: "Helper", batches: omittedBatches, inbox_order: omittedOrder };
        }
        return { grader: "Helper", batches: initialBatches, inbox_order: initialOrder };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID) || path === batchDetailPath(BATCH_ID)) {
        requestedDetails.push(path);
        return makeExtraDetail(0);
      }
      if (path.startsWith("/api/admin/ranking/label/")) {
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0 };
      }
      return { counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
    });

    await renderPage();
    await clickButton("Would you play? · Extra 1");
    expect(host.textContent).toContain("Start cards");

    // Step 1: successful refresh omits Extra 1
    phase = "omitted";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(host.querySelector('[data-testid="missing-picked-batch"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Start cards");
    expect(host.textContent).not.toContain("Continue (");

    // Step 2: subsequent list refresh fails -> notice stays & no wrong-set button renders
    phase = "failed";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(host.querySelector('[data-testid="missing-picked-batch"]')).not.toBeNull();
    expect(host.textContent).not.toContain("Start cards");
    expect(host.textContent).not.toContain("Continue (");
    expect(requestedDetails).toEqual([]);

    // Step 3: restoring refresh succeeds -> Extra 1 is restored
    phase = "restored";
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(host.querySelector('[data-testid="missing-picked-batch"]')).toBeNull();
    await clickButton("Start cards");
    await dismissGuideIfShown();
    expect(requestedDetails).toEqual([batchDetailPath(EXTRA_BATCH_ID)]);
  },
);

test.each(["network_error", "unreadable_json"] as const)(
  "lost reply (%s) reconciles committed Great answer and finishes without a second POST",
  async (mode) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          already_completed: 40,
          grader: "Helper",
          items: [],
          counted_answers: { [itemKey]: "great" },
          counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
        };
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
        return {
          ...lastMeta,
          surface: SURFACE,
          grader: "Helper",
          done_count: 40,
          total_items: 40,
          great_count: 1,
          keep_count: 40,
          labelers: [
            {
              grader: "Helper",
              done_count: 40,
              total_items: 40,
              great_count: 1,
              keep_count: 40,
              answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
            },
          ],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
          ideas_summary: {
            batch_id: EXTRA_BATCH_ID,
            grader: "Helper",
            answered_items: 40,
            total_items: 40,
            counts: { great: 1, plain_keep: 39, fix: 0, dull: 0, drop: 0 },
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
      throw new Error(`Unexpected GET ${path}`);
    });

    write.mockImplementationOnce(async () => {
      committed = true;
      if (mode === "network_error") {
        throw new Error("Connection reset after commit");
      }
      return {
        ok: true,
        status: 200,
        json: async () => {
          throw new SyntaxError("Unexpected end of JSON input");
        },
      };
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Already saved as Great.");
    expect(host.textContent).toContain("Finished");
    expect(host.textContent).toContain("40 of 40 cards finished");
  },
);

test("failed reconcile GET locks card behind Check saved status with zero second POST until reconciled", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
  const pendingDetail = {
    ...makeExtraDetail(39),
    total_items: 40,
    items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
  };
  const itemKey = pendingDetail.items[0].item_key;
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return pendingDetail;
      if (detailCalls === 2) throw new Error("Temporary read failure");
      return {
        ...pendingDetail,
        already_completed: 40,
        grader: "Helper",
        items: [],
        counted_answers: { [itemKey]: "great" },
        counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
      };
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return {
        ...lastMeta,
        surface: SURFACE,
        grader: "Helper",
        done_count: 40,
        total_items: 40,
        great_count: 1,
        keep_count: 40,
        labelers: [
          {
            grader: "Helper",
            done_count: 40,
            total_items: 40,
            great_count: 1,
            keep_count: 40,
            answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
          },
        ],
        other_labeler_count: 0,
        peer_overlap_items: 0,
        peer_matched_items: 0,
        peer_agreement_rate: null,
        answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
        ideas_summary: {
          batch_id: EXTRA_BATCH_ID,
          grader: "Helper",
          answered_items: 40,
          total_items: 40,
          counts: { great: 1, plain_keep: 39, fix: 0, dull: 0, drop: 0 },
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
    throw new Error(`Unexpected GET ${path}`);
  });

  write.mockImplementationOnce(async () => {
    throw new Error("Connection reset after commit");
  });

  await renderPage();
  await clickButton("Continue (1 left)");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Check saved status");
  expect(host.textContent).not.toContain("Finished");
  // Clicking a choice while uncertain must NOT send a second POST.
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  await clickButton("Check saved status");
  expect(write).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("Already saved as Great.");
  expect(host.textContent).toContain("Finished");
});

const INVALID_IDEAS_SUMMARY_CASES: Array<{ name: string; patch: (base: Record<string, unknown>) => void }> = [
  { name: "missing ideas_summary", patch: (b) => { delete b.ideas_summary; } },
  { name: "null ideas_summary", patch: (b) => { b.ideas_summary = null; } },
  {
    name: "mismatched batch_id",
    patch: (b) => { (b.ideas_summary as Record<string, unknown>).batch_id = "label-guess-ideas-v1-other"; },
  },
  {
    name: "mismatched grader",
    patch: (b) => { (b.ideas_summary as Record<string, unknown>).grader = "Other"; },
  },
  {
    name: "mismatched answered_items",
    patch: (b) => { (b.ideas_summary as Record<string, unknown>).answered_items = 39; },
  },
  {
    name: "mismatched total_items",
    patch: (b) => { (b.ideas_summary as Record<string, unknown>).total_items = 39; },
  },
  {
    name: "counts sum mismatch",
    patch: (b) => {
      (b.ideas_summary as Record<string, unknown>).counts = { great: 1, plain_keep: 38, fix: 0, dull: 0, drop: 0 };
    },
  },
  {
    name: "great allocation mismatch",
    patch: (b) => {
      (b.ideas_summary as Record<string, unknown>).counts = { great: 2, plain_keep: 38, fix: 0, dull: 0, drop: 0 };
    },
  },
];

test.each(INVALID_IDEAS_SUMMARY_CASES)(
  "rejects Extra summary with $name",
  async ({ patch }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (write.mock.calls.length > 0) {
          return {
            ...pendingDetail,
            grader: "Helper",
            already_completed: 40,
            items: [],
            counted_answers: { [itemKey]: "great" },
            counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
          };
        }
        return pendingDetail;
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
        const base: Record<string, unknown> = {
          ...lastMeta,
          surface: SURFACE,
          grader: "Helper",
          done_count: 40,
          total_items: 40,
          great_count: 1,
          keep_count: 40,
          labelers: [
            {
              grader: "Helper",
              done_count: 40,
              total_items: 40,
              great_count: 1,
              keep_count: 40,
              answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
            },
          ],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 1, keep: 40, fix: 0, dull: 0, drop: 0 },
          ideas_summary: {
            batch_id: EXTRA_BATCH_ID,
            grader: "Helper",
            answered_items: 40,
            total_items: 40,
            counts: { great: 1, plain_keep: 39, fix: 0, dull: 0, drop: 0 },
          },
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            known_clean_seen: 0,
            known_clean_kept: 0,
            passed: null,
          },
        };
        patch(base);
        return base;
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: body.grader ?? "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(host.textContent).toContain("Could not verify these totals");
    expect(host.textContent).not.toContain("40 of 40 cards finished");
    expect(host.textContent).not.toContain("Finished");
  },
);

function buildCountedAnswers(count: number, lastKey: string, lastAnswer: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (let i = 1; i <= count; i += 1) {
    out[`fun:kalshi:extra-${i}`] = "keep";
  }
  out[lastKey] = lastAnswer;
  return out;
}

function buildIdeasSummaryPayload(
  lastMeta: typeof EXTRA_META,
  graderName: string,
  greatCount: number,
  totalItems = 40,
  batchId = EXTRA_BATCH_ID,
) {
  const plainKeep = totalItems - greatCount;
  return {
    ...lastMeta,
    batch_id: batchId,
    surface: SURFACE,
    grader: graderName,
    done_count: totalItems,
    total_items: totalItems,
    great_count: greatCount,
    keep_count: totalItems,
    labelers: [
      {
        grader: graderName,
        done_count: totalItems,
        total_items: totalItems,
        great_count: greatCount,
        keep_count: totalItems,
        answer_counts: { great: greatCount, keep: totalItems, fix: 0, dull: 0, drop: 0 },
      },
    ],
    other_labeler_count: 0,
    peer_overlap_items: 0,
    peer_matched_items: 0,
    peer_agreement_rate: null,
    answer_counts: { great: greatCount, keep: totalItems, fix: 0, dull: 0, drop: 0 },
    ideas_summary: {
      batch_id: batchId,
      grader: graderName,
      answered_items: totalItems,
      total_items: totalItems,
      counts: { great: greatCount, plain_keep: plainKeep, fix: 0, dull: 0, drop: 0 },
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

test.each([
  { clicked: "Great", swappedRefreshed: "keep", summaryGreat: 1 },
  { clicked: "Keep", swappedRefreshed: "great", summaryGreat: 0 },
])(
  "reconcile rejects swapped counted_answers ($swappedRefreshed vs summary great=$summaryGreat) without showing Finished",
  async ({ clicked, swappedRefreshed, summaryGreat }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          already_completed: 40,
          grader: "Helper",
          items: [],
          counted_answers: buildCountedAnswers(40, itemKey, swappedRefreshed),
          counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
        };
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
        return buildIdeasSummaryPayload(lastMeta, "Helper", summaryGreat);
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      committed = true;
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton(clicked);

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).not.toContain("Already saved as");
    expect(host.textContent).not.toContain("Finished");
  },
);

test.each([
  {
    name: "crossed summary counts from opposite run",
    buildSummary: (m: typeof EXTRA_META) => buildIdeasSummaryPayload(m, "Helper", 1),
  },
  {
    name: "substituted consistent different grader throughout summary",
    buildSummary: (m: typeof EXTRA_META) => buildIdeasSummaryPayload(m, "OtherHelper", 0),
  },
  {
    name: "inflated summary totals to 110",
    buildSummary: (m: typeof EXTRA_META) => buildIdeasSummaryPayload(m, "Helper", 0, 110),
  },
  {
    name: "different summary batch_id",
    buildSummary: (m: typeof EXTRA_META) =>
      buildIdeasSummaryPayload(m, "Helper", 0, 40, "label-guess-ideas-v1-other"),
  },
])(
  "reconcile rejects $name and never shows Finished",
  async ({ buildSummary }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          already_completed: 40,
          grader: "Helper",
          items: [],
          counted_answers: buildCountedAnswers(40, itemKey, "keep"),
          counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
        };
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) return buildSummary(lastMeta);
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      committed = true;
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Keep");

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Could not load summary");
    expect(host.textContent).toContain("Could not verify these totals");
    expect(host.textContent).not.toContain("Finished");
  },
);

test.each([
  { name: "omitted refreshed key", mapFor: (_k: string) => ({}) },
  { name: "unknown answer string", mapFor: (k: string) => ({ [k]: "mystery" }) },
])(
  "reconcile keeps card uncertain on $name without advancing or showing Finished",
  async ({ mapFor }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          already_completed: 40,
          items: [],
          counted_answers: mapFor(itemKey),
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      committed = true;
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Check saved status");
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("Already saved as");
  },
);

test("immediate first summary read rejects zero Great when counted_answers has five Great", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  const counted: Record<string, string> = {};
  for (let i = 1; i <= 40; i += 1) {
    counted[`fun:kalshi:extra-${i}`] = i <= 5 ? "great" : "keep";
  }
  const doneMeta = { ...EXTRA_META, total_items: 40, completed_count: 40 };
  const doneDetail = {
    ...makeExtraDetail(40),
    total_items: 40,
    already_completed: 40,
    items: [],
    counted_answers: counted,
  };
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [doneMeta] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) return doneDetail;
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return buildIdeasSummaryPayload(doneMeta, "Helper", 0, 40);
    }
    throw new Error(`Unexpected GET ${path}`);
  });

  await renderPage();
  await clickButton("View summary");

  expect(host.textContent).toContain("Could not load summary");
  expect(host.textContent).toContain("Could not verify these totals");
  expect(host.textContent).not.toContain("Finished");
  expect(write).not.toHaveBeenCalled();
});

test.each([
  {
    name: "mismatched saved title digest",
    digestField: (k: string) => ({ counted_title_sha256: { [k]: sha256Hex("Different older title?") } }),
  },
  {
    name: "absent saved title digest",
    digestField: () => ({ counted_title_sha256: {} }),
  },
  {
    name: "omitted digest map",
    digestField: () => ({}),
  },
  {
    name: "null digest map",
    digestField: () => ({ counted_title_sha256: null }),
  },
  {
    name: "array digest map",
    digestField: () => ({ counted_title_sha256: [] }),
  },
])(
  "reconcile refuses $name without showing Finished",
  async ({ digestField }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          grader: "Helper",
          already_completed: 40,
          items: [],
          counted_answers: buildCountedAnswers(40, itemKey, "great"),
          ...digestField(itemKey),
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      committed = true;
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("This card changed since your earlier answer was saved.");
    expect(host.textContent).not.toContain("Finished");
    expect(host.textContent).not.toContain("Already saved as");
  },
);

test("Reload set after stale-wording reconcile clears uncertain lock so button and keyboard submit", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let detailCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeExtraDetail(0);
      if (detailCalls === 2) {
        return {
          ...makeExtraDetail(0),
          grader: "Helper",
          already_completed: 1,
          items: [makeExtraDetail(0).items[1]],
          counted_answers: { "fun:kalshi:extra-1": "great" },
          counted_title_sha256: { "fun:kalshi:extra-1": sha256Hex("Different older title?") },
        };
      }
      return makeExtraDetail(1);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => {
      throw new Error("Connection reset after commit");
    })
    .mockImplementation(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: body.grader ?? "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(host.textContent).toContain("Reload set");
  await clickButton("Reload set");
  expect(host.textContent).toContain("Will it snow at Paperport Extra 2?");
  expect(write).toHaveBeenCalledTimes(1);

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
});

test.each([
  { name: "omitted grader", graderField: { grader: undefined } },
  { name: "mismatched other account grader", graderField: { grader: "OtherHelper" } },
])(
  "reconcile rejects refreshed detail with $name without advancing or showing another account choice",
  async ({ graderField }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const lastMeta = { ...EXTRA_META, total_items: 40, completed_count: 39 };
    const pendingDetail = {
      ...makeExtraDetail(39),
      total_items: 40,
      items: [{ ...makeExtraDetail(0).items[0], position: 40 }],
    };
    const itemKey = pendingDetail.items[0].item_key;
    let committed = false;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [lastMeta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return pendingDetail;
        return {
          ...pendingDetail,
          ...graderField,
          already_completed: 40,
          items: [],
          counted_answers: buildCountedAnswers(40, itemKey, "keep"),
          counted_title_sha256: { [itemKey]: sha256Hex("Will it snow at Paperport Extra 1?") },
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      committed = true;
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Continue (1 left)");
    await dismissGuideIfShown();
    await clickButton("Great");

    expect(write).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Check saved status");
    expect(host.textContent).not.toContain("Already saved as");
    expect(host.textContent).not.toContain("Finished");
  },
);

test("interrupted Reload set GET keeps Reload set visible and blocks button and keyboard POSTs until reload succeeds", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeExtraDetail(0);
      if (detailCalls === 2) {
        return {
          ...makeExtraDetail(0),
          grader: "Helper",
          already_completed: 1,
          items: [makeExtraDetail(0).items[1]],
          counted_answers: { "fun:kalshi:extra-1": "great" },
          counted_title_sha256: { "fun:kalshi:extra-1": sha256Hex("Different older title?") },
        };
      }
      if (detailCalls === 3) {
        throw new Error("Temporary reload GET failure");
      }
      return makeExtraDetail(1);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => {
      throw new Error("Connection reset after commit");
    })
    .mockImplementation(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: body.grader ?? "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Great");
  expect(host.textContent).toContain("Reload set");

  // Fail the Reload set GET.
  await clickButton("Reload set");
  expect(detailCalls).toBe(3);
  expect(host.textContent).toContain("Reload set");
  expect(host.textContent).toContain("Temporary reload GET failure");

  // Neither clicking a choice nor pressing keyboard shortcut "1" may send a POST.
  await clickButton("Keep");
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "1", bubbles: true }));
  });
  expect(write).toHaveBeenCalledTimes(1);

  // Subsequent successful Reload set restores normal submission.
  await clickButton("Reload set");
  expect(detailCalls).toBe(4);
  expect(host.textContent).toContain("Will it snow at Paperport Extra 2?");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
});

test.each([
  { name: "mismatched grader", detailGrader: { grader: "OtherHelper" } },
  { name: "omitted grader", detailGrader: { grader: undefined } },
])(
  "startBatch rejects first detail with $name relative to listing grader",
  async ({ detailGrader }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return { ...makeExtraDetail(0), ...detailGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });

    await renderPage();
    await clickButton("Start cards");
    await dismissGuideIfShown();

    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Will it snow at Paperport Extra 1?");
    expect(host.textContent).not.toContain("Finished");
    expect(write).not.toHaveBeenCalled();
  },
);

test("Reload set rejects refreshed detail with mismatched grader and keeps Reload set visible", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeExtraDetail(0);
      return {
        ...makeExtraDetail(1),
        grader: "OtherHelper",
      };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => "This card changed. Reload this set before answering.",
  }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Great");
  expect(host.textContent).toContain("Reload set");

  await clickButton("Reload set");
  expect(detailCalls).toBe(2);
  expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
  expect(host.textContent).toContain("Reload set");

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);
});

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

test.each([
  { name: "lost reply", mode: "network_error" as const },
  { name: "unreadable JSON", mode: "unreadable_json" as const },
  { name: "409 Already saved", mode: "conflict_409" as const },
])(
  "reconciled advance ($name) clears Add a note and Fix panel before the next card",
  async ({ mode }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let committed = false;
    const requestedPaths: string[] = [];

    read.mockImplementation(async (path: string) => {
      requestedPaths.push(path);
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        if (!committed) return makeExtraDetail(0);
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: { "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?") },
        };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write
      .mockImplementationOnce(async () => {
        committed = true;
        if (mode === "network_error") throw new Error("Connection reset after commit");
        if (mode === "conflict_409") {
          return {
            ok: false,
            status: 409,
            text: async () => JSON.stringify({ detail: "Already saved as keep." }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => {
            throw new SyntaxError("Unexpected end of JSON input");
          },
        };
      })
      .mockImplementationOnce(async (_url, _secret, req) => {
        const body = JSON.parse(String(req.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: EXTRA_BATCH_ID,
            surface: SURFACE,
            grader: "Helper",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
          }),
        };
      });

    await renderPage();
    expect(requestedPaths.some((p) => p.includes("ideas_wording_digest=1"))).toBe(true);
    await clickButton("Start cards");
    await dismissGuideIfShown();

    // Open Add a note + set marker, then open Fix panel + set marker.
    await clickButton("Add a note");
    const noteInput = host.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
    await setInputValue(noteInput, "invented-note-475");
    await clickButton("Fix");
    const fixInput = host.querySelector(
      'input[aria-label="What should change? A few words is enough."]',
    ) as HTMLInputElement;
    await setInputValue(fixInput, "invented-fix-475");

    await clickButton("Save Fix");
    expect(host.textContent).toContain("Already saved as Keep.");
    expect(host.textContent).toContain("Will it snow at Paperport Extra 2?");
    expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();
    expect(host.querySelector('input[aria-label="Optional note"]')).toBeNull();

    await clickButton("Keep");
    expect(write).toHaveBeenCalledTimes(2);
    const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
    expect(secondBody.note).toBeNull();
  },
);

test("reconcile finding nothing saved preserves the unsent note draft", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) return makeExtraDetail(0);
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => {
    throw new Error("Connection reset before commit");
  });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Add a note");
  const noteInput = host.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
  await setInputValue(noteInput, "unsent-draft-marker-475");

  await clickButton("Keep");
  expect(host.textContent).toContain("Nothing was saved for this card.");
  const stillInput = host.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
  expect(stillInput).not.toBeNull();
  expect(stillInput.value).toBe("unsent-draft-marker-475");
});

test.each([
  { completed: 12, expected: "Card 13 of 40" },
  { completed: 39, expected: "Card 40 of 40" },
])(
  "reopening Extra at $completed/40 displays set-wide counter $expected",
  async ({ completed, expected }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    const meta = { ...EXTRA_META, total_items: 40, completed_count: completed };
    const remaining = Array.from({ length: 40 - completed }, (_, i) => ({
      ...makeExtraDetail(0).items[0],
      item_key: `fun:kalshi:extra-${completed + i + 1}`,
      position: completed + i + 1,
      card: {
        ...makeExtraDetail(0).items[0].card,
        title: `Will it snow at Paperport Extra ${completed + i + 1}?`,
      },
    }));
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [meta] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return { ...makeExtraDetail(0), total_items: 40, already_completed: completed, items: remaining };
      }
      throw new Error(`Unexpected GET ${path}`);
    });

    await renderPage();
    await clickButton(`Continue (${40 - completed} left)`);
    await dismissGuideIfShown();
    expect(host.textContent).toContain(expected);
  },
);

test.each([
  { name: "failed automatic reconcile GET", holdGet: false },
  { name: "held automatic reconcile GET", holdGet: true },
])(
  "Fix controls cannot resubmit while save status is unknown ($name)",
  async ({ holdGet }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let detailCalls = 0;
    let resolveHeldDetail!: (v: unknown) => void;
    const heldDetailPromise = new Promise<unknown>((resolve) => {
      resolveHeldDetail = resolve;
    });

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        detailCalls += 1;
        if (detailCalls === 1) return makeExtraDetail(0);
        if (holdGet) return heldDetailPromise;
        throw new Error("Temporary read failure");
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementationOnce(async () => {
      throw new Error("Connection reset after commit");
    });

    await renderPage();
    await clickButton("Start cards");
    await dismissGuideIfShown();
    await clickButton("Fix");

    const fixInput = host.querySelector(
      'input[aria-label="What should change? A few words is enough."]',
    ) as HTMLInputElement;
    expect(fixInput).not.toBeNull();
    await setInputValue(fixInput, "original-fix-marker-7881503640");
    await clickButton("Save Fix");

    expect(write).toHaveBeenCalledTimes(1);
    if (!holdGet) {
      expect(host.textContent).toContain("Check saved status");
    }
    expect(fixInput.readOnly).toBe(true);

    // Attempt reason click, Save Fix click, and Enter key — none may send a second POST.
    const reasonBtn = host.querySelector(
      '[data-testid^="label-fix-reason-"]',
    ) as HTMLButtonElement | null;
    expect(reasonBtn?.disabled).toBe(true);
    await act(async () => {
      reasonBtn?.click();
    });
    await clickButton("Save Fix");
    await act(async () => {
      fixInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    expect(write).toHaveBeenCalledTimes(1);

    if (holdGet) {
      await act(async () => {
        resolveHeldDetail(makeExtraDetail(0));
        await heldDetailPromise;
      });
    }
  },
);

test("Fix panel stays editable after reconcile confirms nothing was saved", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) return { grader: "Helper", batches: [EXTRA_META] };
    if (path === batchDetailPath(EXTRA_BATCH_ID)) return makeExtraDetail(0);
    throw new Error(`Unexpected GET ${path}`);
  });
  write
    .mockImplementationOnce(async () => {
      throw new Error("Connection reset before commit");
    })
    .mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Fix");

  const fixInput = host.querySelector(
    'input[aria-label="What should change? A few words is enough."]',
  ) as HTMLInputElement;
  await setInputValue(fixInput, "unsent-fix-draft-1");
  await clickButton("Save Fix");

  expect(host.textContent).toContain("Nothing was saved for this card.");
  expect(fixInput.readOnly).toBe(false);
  expect(fixInput.value).toBe("unsent-fix-draft-1");

  await setInputValue(fixInput, "unsent-fix-draft-2");
  await clickButton("Save Fix");
  expect(write).toHaveBeenCalledTimes(2);
  const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondBody.note).toContain("unsent-fix-draft-2");
});

test.each([
  {
    name: "omitted listing grader",
    listingGrader: {} as { grader?: string },
    detailGrader: "OtherHelper",
    allowed: false,
  },
  {
    name: "whitespace-only listing grader",
    listingGrader: { grader: "   " },
    detailGrader: "OtherHelper",
    allowed: false,
  },
  {
    name: "mismatched listing and detail grader",
    listingGrader: { grader: "Helper" },
    detailGrader: "OtherHelper",
    allowed: false,
  },
  {
    name: "matching listing and detail grader",
    listingGrader: { grader: "Helper" },
    detailGrader: "Helper",
    allowed: true,
  },
])(
  "account entry for ideas batch handles $name (fail closed)",
  async ({ listingGrader, detailGrader, allowed }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return { ...listingGrader, batches: [EXTRA_META] };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return { ...makeExtraDetail(0), grader: detailGrader };
      }
      throw new Error(`Unexpected GET ${path}`);
    });
    write.mockImplementation(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: detailGrader,
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

    await renderPage();
    await clickButton("Start cards");
    if (allowed) {
      await dismissGuideIfShown();
      expect(host.textContent).toContain("Paperport Extra 1");
      await clickButton("Keep");
      expect(write).toHaveBeenCalledTimes(1);
    } else {
      expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
      expect(host.textContent).not.toContain("Paperport Extra 1");
      expect(write).not.toHaveBeenCalled();
    }
  },
);

test("refused stale-wording reload preserves draft and progress when detail grader mismatches", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let detailCalls = 0;
  let saveCalls = 0;
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeExtraDetail(0);
      if (detailCalls === 2) {
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?"),
          },
        };
      }
      return { ...makeExtraDetail(1), grader: "OtherHelper" };
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementation(async (_url, _secret, req) => {
    saveCalls += 1;
    const body = JSON.parse(String(req.body));
    if (saveCalls === 1) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    }
    return {
      ok: false,
      status: 409,
      text: async () => "This card changed. Reload this set before answering.",
    };
  });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  await clickButton("Fix");
  const fixInput = host.querySelector(
    'input[aria-label="What should change? A few words is enough."]',
  ) as HTMLInputElement;
  await setInputValue(fixInput, "keep-my-draft");

  await clickButton("Save Fix");
  expect(write).toHaveBeenCalledTimes(2);
  expect(host.textContent).toContain("Reload set");

  await clickButton("Reload set");
  expect(detailCalls).toBe(3);
  expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
  expect(host.textContent).toContain("Paperport Extra 2");
  expect(host.textContent).toContain("Card 2 of 2");
  expect(fixInput.value).toBe("keep-my-draft");
  expect(write).toHaveBeenCalledTimes(2);
});

test("visibilitychange refresh keeps Start cards disabled while detail GET is in flight", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  const deferreds: Array<(value: unknown) => void> = [];
  let detailCalls = 0;
  let listCalls = 0;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      return Promise.resolve({ grader: "Helper", batches: [EXTRA_META] });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      return new Promise((resolve) => {
        deferreds.push(resolve);
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  const initialListCalls = listCalls;
  await clickButton("Start cards");
  expect(detailCalls).toBe(1);

  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(listCalls).toBeGreaterThan(initialListCalls);
  const startBtn = Array.from(host.querySelectorAll("button")).find((b) =>
    b.textContent?.startsWith("Start cards"),
  ) as HTMLButtonElement | undefined;
  expect(startBtn?.disabled).toBe(true);
  expect(detailCalls).toBe(1);

  await act(async () => {
    deferreds[0](makeExtraDetail(0));
  });
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 1");
  expect(write).not.toHaveBeenCalled();
});

test("late detail GET cannot reopen an ideas set omitted by a visibilitychange list refresh", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let omitBatch = false;
  let listCalls = 0;
  let resolveDetail: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      return Promise.resolve({
        grader: "Helper",
        batches: omitBatch ? [] : [EXTRA_META],
      });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      return new Promise((resolve) => {
        resolveDetail = resolve;
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });

  await renderPage();
  const initialListCalls = listCalls;
  await clickButton("Start cards");
  expect(resolveDetail).not.toBeNull();

  omitBatch = true;
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(listCalls).toBeGreaterThan(initialListCalls);
  expect(host.querySelector('[data-testid="missing-picked-batch"]')?.textContent).toContain(
    "This requested set is not in your inbox right now.",
  );

  await act(async () => {
    resolveDetail?.(makeExtraDetail(0));
  });

  expect(host.querySelector('[data-testid="missing-picked-batch"]')?.textContent).toContain(
    "This requested set is not in your inbox right now.",
  );
  expect(host.textContent).not.toContain("Paperport Extra 1");
  expect(write).not.toHaveBeenCalled();
});

test("remembered grader A is cleared when listing refreshes with grader B on the same mount", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let listingGrader = "HelperA";
  let detailGrader = "HelperA";
  let listCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      return { grader: listingGrader, batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      return { ...makeExtraDetail(0), grader: detailGrader };
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementation(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: detailGrader,
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    };
  });

  // Open A to guide, then Back to Labeling
  await renderPage();
  await clickButton("Start cards");
  expect(host.textContent).toContain("Back to Labeling");
  await clickButton("Back to Labeling");

  // Refresh listing with B while stale detail returns A -> must be blocked
  const beforeRefresh = listCalls;
  listingGrader = "HelperB";
  detailGrader = "HelperA";
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(listCalls).toBeGreaterThan(beforeRefresh);

  await clickButton("Start cards");
  expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
  expect(host.textContent).not.toContain("Paperport Extra 1");
  expect(write).not.toHaveBeenCalled();

  // Detail matching B opens and saves cleanly
  detailGrader = "HelperB";
  await clickButton("Start cards");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 1");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);
});

test.each([
  {
    name: "omits the active set",
    nextList: { grader: "Helper", batches: [] as typeof EXTRA_META[] },
  },
  {
    name: "changes the listing grader",
    nextList: { grader: "HelperB", batches: [EXTRA_META] },
  },
  {
    name: "moves completed_count ahead of detail",
    nextList: { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] },
  },
])(
  "newer visibilitychange list that $name closes active guide without submitting",
  async ({ nextList }) => {
    mockSecret = "owner-secret";
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let resolveDetail: ((value: unknown) => void) | null = null;
    let resolveSecondList: ((value: unknown) => void) | null = null;
    let listCalls = 0;

    read.mockImplementation((path: string) => {
      if (path.startsWith(batchesPath(true))) {
        listCalls += 1;
        if (listCalls === 1) {
          return Promise.resolve({ grader: "Helper", batches: [EXTRA_META] });
        }
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return new Promise((resolve) => {
          resolveDetail = resolve;
        });
      }
      return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
    });

    await renderPage();
    await clickButton("Start cards");
    await act(async () => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(resolveSecondList).not.toBeNull();

    // Resolve detail to the guide first, then deliver the invalidating list.
    await act(async () => {
      resolveDetail?.(makeExtraDetail(0));
    });
    expect(host.textContent).toContain("How to answer");

    await act(async () => {
      resolveSecondList?.(nextList);
    });

    expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");
    expect(host.textContent).not.toContain("How to answer");
    expect(host.textContent).not.toContain("Paperport Extra 1");
    expect(write).not.toHaveBeenCalled();
  },
);

test.each([
  { name: "ahead of detail", listCompleted: 1, detailCompleted: 0 },
  { name: "complete while detail still has items", listCompleted: 2, detailCompleted: 0 },
])(
  "entry rejects detail when listing is already $name",
  async ({ listCompleted, detailCompleted }) => {
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return {
          grader: "Helper",
          batches: [{ ...EXTRA_META, completed_count: listCompleted }],
        };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return makeExtraDetail(detailCompleted);
      }
      throw new Error(`Unexpected GET ${path}`);
    });

    await renderPage();
    await clickButton(listCompleted >= 2 ? "View summary" : "Continue");

    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Paperport Extra 1");
    expect(write).not.toHaveBeenCalled();
  },
);

test("404 on ideas submit blocks another choice from posting again", async () => {
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      return makeExtraDetail(0);
    }
    throw new Error(`Unexpected GET ${path}`);
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 404,
    text: async () => JSON.stringify({ detail: "Not found" }),
  }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");

  expect(host.textContent).toContain("This set is no longer available. Reopen the inbox to check your sets.");
  expect(write).toHaveBeenCalledTimes(1);

  await clickButton("Drop");
  expect(write).toHaveBeenCalledTimes(1);
});

test("delayed save receipt after list refresh and reopen does not skip the next card", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let listCalls = 0;
  let detailCalls = 0;
  let saveCalls = 0;
  let resolveSecondList: ((value: unknown) => void) | null = null;
  let resolveFirstDetail: ((value: unknown) => void) | null = null;
  let resolveFirstSave: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({ grader: "Helper", batches: [EXTRA_META] });
      }
      if (listCalls === 2) {
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      return Promise.resolve({ grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return new Promise((resolve) => {
          resolveFirstDetail = resolve;
        });
      }
      return Promise.resolve(makeExtraDetail(1));
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });
  write.mockImplementation((_url, _secret, req) => {
    saveCalls += 1;
    const body = JSON.parse(String(req.body));
    if (saveCalls === 1) {
      return new Promise((resolve) => {
        resolveFirstSave = resolve;
      });
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    });
  });

  await renderPage();
  await clickButton("Start cards");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    resolveFirstDetail?.(makeExtraDetail(0));
  });
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 1");

  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  await act(async () => {
    resolveSecondList?.({ grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] });
  });
  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");

  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 2");

  const firstBody = JSON.parse(String(write.mock.calls[0][2].body));
  await act(async () => {
    resolveFirstSave?.({
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        item_key: firstBody.item_key,
        position: firstBody.position,
        answer: firstBody.answer,
      }),
    });
  });

  expect(host.textContent).toContain("Paperport Extra 2");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
  const secondBody = JSON.parse(String(write.mock.calls[1][2].body));
  expect(secondBody.item_key).toBe("fun:kalshi:extra-2");
});

test("delayed 404 from previous account does not lock reopened new account first card", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let listCalls = 0;
  let detailCalls = 0;
  let saveCalls = 0;
  let resolveSecondList: ((value: unknown) => void) | null = null;
  let resolveFirstDetail: ((value: unknown) => void) | null = null;
  let resolveFirstSave: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({ grader: "HelperA", batches: [EXTRA_META] });
      }
      if (listCalls === 2) {
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      return Promise.resolve({ grader: "HelperB", batches: [EXTRA_META] });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) {
        return new Promise((resolve) => {
          resolveFirstDetail = resolve;
        });
      }
      return Promise.resolve({ ...makeExtraDetail(0), grader: "HelperB" });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });
  write.mockImplementation((_url, _secret, req) => {
    saveCalls += 1;
    const body = JSON.parse(String(req.body));
    if (saveCalls === 1) {
      return new Promise((resolve) => {
        resolveFirstSave = resolve;
      });
    }
    return Promise.resolve({
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "HelperB",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    });
  });

  await renderPage();
  await clickButton("Start cards");
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    resolveFirstDetail?.({ ...makeExtraDetail(0), grader: "HelperA" });
  });
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  await act(async () => {
    resolveSecondList?.({ grader: "HelperB", batches: [EXTRA_META] });
  });
  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");

  await clickButton("Start cards");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 1");

  await act(async () => {
    resolveFirstSave?.({
      ok: false,
      status: 404,
      text: async () => JSON.stringify({ detail: "Not found" }),
    });
  });

  expect(host.textContent).not.toContain("This set is no longer available.");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(2);
});

test("auth renewal with unchanged list count does not strand in-flight save as permanently busy", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let resolveSave: ((value: unknown) => void) | null = null;
  let saved = false;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      if (saved) {
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?"),
          },
        };
      }
      return makeExtraDetail(0);
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementation(
    () =>
      new Promise((resolve) => {
        saved = true;
        resolveSave = resolve;
      }),
  );

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);

  // Renew session secret on same mount with unchanged count
  mockSecret = "owner-secret-2";
  await act(async () => {
    root.render(<LabelPage />);
  });

  const firstBody = JSON.parse(String(write.mock.calls[0][2].body));
  await act(async () => {
    resolveSave?.({
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        item_key: firstBody.item_key,
        position: firstBody.position,
        answer: firstBody.answer,
      }),
    });
  });

  expect(host.textContent).toContain("Paperport Extra 2");
  const keepBtn = Array.from(host.querySelectorAll("button")).find((b) =>
    b.textContent?.startsWith("Keep"),
  ) as HTMLButtonElement | undefined;
  expect(keepBtn?.disabled).toBe(false);
});

test("Fix draft after acknowledged save survives visibilitychange refresh matching session progress", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let completed = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: completed }] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      if (completed >= 1) {
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?"),
          },
        };
      }
      return makeExtraDetail(0);
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    completed = 1;
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    };
  });

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Paperport Extra 2");

  await clickButton("Fix");
  const fixInput = host.querySelector(
    'input[aria-label="What should change? A few words is enough."]',
  ) as HTMLInputElement;
  await setInputValue(fixInput, "keep-after-refresh");

  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });

  expect(host.textContent).toContain("Paperport Extra 2");
  expect(fixInput.value).toBe("keep-after-refresh");
});

test("later same-grader list at 1/2 closes finished 2/2 summary", async () => {
  mockSecret = "owner-secret";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let listCalls = 0;
  let resolveDetail: ((value: unknown) => void) | null = null;
  let resolveSecondList: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return Promise.resolve({
          grader: "Helper",
          batches: [{ ...EXTRA_META, completed_count: 2 }],
        });
      }
      return new Promise((resolve) => {
        resolveSecondList = resolve;
      });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      return new Promise((resolve) => {
        resolveDetail = resolve;
      });
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return Promise.resolve({
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        done_count: 2,
        total_items: 2,
        answer_counts: { great: 0, keep: 2, fix: 0, dull: 0, drop: 0 },
        ideas_summary: {
          batch_id: EXTRA_BATCH_ID,
          grader: "Helper",
          answered_items: 2,
          total_items: 2,
          counts: { great: 0, plain_keep: 2, fix: 0, dull: 0, drop: 0 },
        },
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_kept: 0,
          passed: null,
        },
      });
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
    resolveDetail?.({ ...makeExtraDetail(2), items: [] });
  });
  expect(host.textContent).toContain("Finished");

  await act(async () => {
    resolveSecondList?.({
      grader: "Helper",
      batches: [{ ...EXTRA_META, completed_count: 1 }],
    });
  });
  expect(host.textContent).toContain("This set changed. Reopen it from the inbox.");
  expect(host.textContent).not.toContain("Finished");
});

test("429 retry is cancelled when visibilitychange list closes ideas set during wait", async () => {
  jest.useFakeTimers();
  try {
    mockSecret = "owner-secret";
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let listCalls = 0;
    let resolveDetail: ((value: unknown) => void) | null = null;
    let resolveSecondList: ((value: unknown) => void) | null = null;

    read.mockImplementation((path: string) => {
      if (path.startsWith(batchesPath(true))) {
        listCalls += 1;
        if (listCalls === 1) {
          return Promise.resolve({ grader: "Helper", batches: [EXTRA_META] });
        }
        return new Promise((resolve) => {
          resolveSecondList = resolve;
        });
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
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
    await clickButton("Start cards");
    await act(async () => {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      resolveDetail?.(makeExtraDetail(0));
    });
    await dismissGuideIfShown();
    await clickButton("Keep");
    expect(write).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveSecondList?.({ grader: "Helper", batches: [] });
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

test("auth renewal during in-flight reconcileIdeasSave clears busy state and yields next card", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let detailCalls = 0;
  let resolveReconcile: ((value: unknown) => void) | null = null;

  read.mockImplementation((path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return Promise.resolve({ grader: "Helper", batches: [EXTRA_META] });
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return Promise.resolve(makeExtraDetail(0));
      return new Promise((resolve) => {
        resolveReconcile = resolve;
      });
    }
    return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
  });
  write.mockImplementationOnce(async () => ({
    ok: true,
    status: 200,
    json: async () => {
      throw new Error("Truncated body");
    },
  }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(resolveReconcile).not.toBeNull();

  // Renew session secret while reconcileIdeasSave GET is still in flight
  mockSecret = "owner-secret-2";
  await act(async () => {
    root.render(<LabelPage />);
  });

  await act(async () => {
    resolveReconcile?.(makeExtraDetail(0));
  });

  expect(host.textContent).toContain("Nothing was saved for this card.");
  const keepBtn = Array.from(host.querySelectorAll("button")).find((b) =>
    b.textContent?.startsWith("Keep"),
  ) as HTMLButtonElement | undefined;
  expect(keepBtn?.disabled).toBe(false);
});

test("auth renewal after 404 or stale-wording 409 preserves recovery banner", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [EXTRA_META] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      return makeExtraDetail(0);
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async () => ({
    ok: false,
    status: 409,
    text: async () => "This card changed. Reload this set before answering.",
  }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Reload set");

  mockSecret = "owner-secret-2";
  await act(async () => {
    root.render(<LabelPage />);
  });

  expect(host.textContent).toContain("Reload set");
  expect(host.textContent).toContain("This card changed. Reload this set before answering.");
});

test("after normal save and reconcile, renewing with completed list closes obsolete card", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let completed = 0;
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: completed }] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 1) return makeExtraDetail(0);
      if (detailCalls === 2) {
        return {
          ...makeExtraDetail(1),
          counted_answers: { "fun:kalshi:extra-1": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-1": sha256Hex("Will it snow at Paperport Extra 1?"),
          },
        };
      }
      return makeExtraDetail(1);
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write
    .mockImplementationOnce(async (_url, _secret, req) => {
      completed = 1;
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    })
    .mockImplementationOnce(async () => ({
      ok: true,
      status: 200,
      json: async () => {
        throw new Error("Truncated body");
      },
    }));

  await renderPage();
  await clickButton("Start cards");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("Paperport Extra 2");

  // Second save hits truncated 200 -> reconcile returns still-pending card 2
  await clickButton("Keep");
  expect(host.textContent).toContain("Paperport Extra 2");

  // Now renew with completed list (2/2) -> must close obsolete card 2
  completed = 2;
  mockSecret = "owner-secret-2";
  await act(async () => {
    root.render(<LabelPage />);
  });

  expect(host.textContent).toContain("Past sets (1)");
  expect(host.textContent).toContain("Finished");
  expect(host.textContent).not.toContain("Paperport Extra 2");
  expect(write).toHaveBeenCalledTimes(2);
});

test.each([
  { name: "renewed list is pending", renewedMode: "pending" as const },
  { name: "renewed list fails", renewedMode: "fail" as const },
  { name: "renewed list regresses to 1/2", renewedMode: "regress" as const },
])(
  "same-account renewal preserves completed 2/2 boundary when $name so delayed 1/2 detail stays blocked",
  async ({ renewedMode }) => {
    mockSecret = "owner-secret-1";
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let listCalls = 0;
    let resolveDetail: ((value: unknown) => void) | null = null;

    read.mockImplementation((path: string) => {
      if (path.startsWith(batchesPath(true))) {
        listCalls += 1;
        if (listCalls === 1) {
          return Promise.resolve({
            grader: "Helper",
            batches: [{ ...EXTRA_META, completed_count: 2 }],
          });
        }
        if (renewedMode === "pending") return new Promise(() => {});
        if (renewedMode === "fail") return Promise.reject(new Error("List offline"));
        return Promise.resolve({
          grader: "Helper",
          batches: [{ ...EXTRA_META, completed_count: 1 }],
        });
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        return new Promise((resolve) => {
          resolveDetail = resolve;
        });
      }
      return Promise.resolve({ items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] });
    });

    await renderPage();
    await clickButton("View summary");
    expect(resolveDetail).not.toBeNull();

    // Renew same account secret before delayed initial detail resolves
    mockSecret = "owner-secret-2";
    await act(async () => {
      root.render(<LabelPage />);
    });

    await act(async () => {
      resolveDetail?.(makeExtraDetail(1));
    });

    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Paperport Extra 2");
    expect(write).not.toHaveBeenCalled();
  },
);

test.each([
  { name: "immediate receipt", mode: "receipt" as const },
  { name: "reconcile after network failure", mode: "network" as const },
  { name: "reconcile after unreadable response", mode: "unreadable" as const },
])(
  "after verified 2/2 completion ($mode), Back to Labeling with stale 1/2 list and detail blocks repeat POST",
  async ({ mode }) => {
    mockSecret = "owner-secret-1";
    window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
    let listCalls = 0;
    let detailCalls = 0;
    let finished = false;
    const lastMeta = { ...EXTRA_META, completed_count: 1 };

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        listCalls += 1;
        return { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] };
      }
      if (path === batchDetailPath(EXTRA_BATCH_ID)) {
        detailCalls += 1;
        if (detailCalls === 1) return makeExtraDetail(1);
        if (finished && detailCalls === 2) {
          return {
            ...makeExtraDetail(2),
            counted_answers: { "fun:kalshi:extra-2": "keep" },
            counted_title_sha256: {
              "fun:kalshi:extra-2": sha256Hex("Will it snow at Paperport Extra 2?"),
            },
          };
        }
        return makeExtraDetail(1);
      }
      if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
        return buildIdeasSummaryPayload(lastMeta, "Helper", 0, 2);
      }
      return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      finished = true;
      const body = JSON.parse(String(req.body));
      if (mode === "network") {
        throw new Error("Network disconnected");
      }
      if (mode === "unreadable") {
        return {
          ok: true,
          status: 200,
          json: async () => {
            throw new Error("Truncated body");
          },
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: EXTRA_BATCH_ID,
          surface: SURFACE,
          grader: "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Keep");
    expect(host.textContent).toContain("2 of 2 cards finished");
    expect(host.textContent).not.toContain("first person to label");
    expect(host.textContent).toContain("No shared peer answers to compare against yet.");
    expect(write).toHaveBeenCalledTimes(1);

    await clickButton("Back to Labeling");
    await clickButton("Continue");
    expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
    expect(host.textContent).not.toContain("Paperport Extra 2");
    expect(write).toHaveBeenCalledTimes(1);
    expect(listCalls).toBeGreaterThanOrEqual(1);
  },
);

test("temporary list omission after verified 2/2 keeps stale 1/2 detail blocked across reappear", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let listCalls = 0;
  let detailCalls = 0;
  const lastMeta = { ...EXTRA_META, completed_count: 1 };

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      listCalls += 1;
      if (listCalls === 1) {
        return { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] };
      }
      if (listCalls === 2) {
        return { grader: "Helper", batches: [] };
      }
      return { grader: "Helper", batches: [{ ...EXTRA_META, completed_count: 1 }] };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (detailCalls === 2) {
        return {
          ...makeExtraDetail(2),
          counted_answers: { "fun:kalshi:extra-2": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-2": sha256Hex("Will it snow at Paperport Extra 2?"),
          },
        };
      }
      return makeExtraDetail(1);
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return buildIdeasSummaryPayload(lastMeta, "Helper", 0, 2);
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Keep");
  expect(host.textContent).toContain("2 of 2 cards finished");
  await clickButton("Back to Labeling");

  // Trigger a list refresh that omits the set, then another that brings it back stale at 1/2
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await act(async () => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await clickButton("Continue");
  expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
  expect(host.textContent).not.toContain("Paperport Extra 2");
  expect(write).toHaveBeenCalledTimes(1);
  expect(detailCalls).toBe(3);
});

test("different account switching in after Helper finished 2/2 can open and answer 1/2", async () => {
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${EXTRA_BATCH_ID}`);
  let activeGrader = "Helper";
  let detailCalls = 0;

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: activeGrader,
        batches: [{ ...EXTRA_META, completed_count: activeGrader === "Helper" ? 2 : 1 }],
      };
    }
    if (path === batchDetailPath(EXTRA_BATCH_ID)) {
      detailCalls += 1;
      if (activeGrader === "Helper") {
        return { ...makeExtraDetail(2), grader: "Helper" };
      }
      if (write.mock.calls.length > 0) {
        return {
          ...makeExtraDetail(2),
          grader: "Helper B",
          counted_answers: { "fun:kalshi:extra-2": "keep" },
          counted_title_sha256: {
            "fun:kalshi:extra-2": sha256Hex("Will it snow at Paperport Extra 2?"),
          },
        };
      }
      return { ...makeExtraDetail(1), grader: "Helper B" };
    }
    if (path === batchSummaryPath(EXTRA_BATCH_ID)) {
      return buildIdeasSummaryPayload(
        { ...EXTRA_META, completed_count: 2 },
        activeGrader,
        0,
        2,
      );
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: EXTRA_BATCH_ID,
        surface: SURFACE,
        grader: "Helper B",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    };
  });

  await renderPage();
  await clickButton("View summary");
  expect(host.textContent).toContain("2 of 2 cards finished");

  // Switch to Helper B (still at 1/2)
  activeGrader = "Helper B";
  mockSecret = "owner-secret-2";
  await act(async () => {
    root.render(<LabelPage />);
  });
  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).toContain("Paperport Extra 2");
  await clickButton("Keep");
  expect(write).toHaveBeenCalledTimes(1);
  expect(detailCalls).toBe(3);
});

test.each([
  { role: "owner" as const, failMode: "network" as const },
  { role: "labeler" as const, failMode: "unreadable" as const },
  { role: "owner" as const, failMode: "conflict" as const },
])(
  "stale status reply losing acknowledged card keeps lost save uncertain ($role, $failMode)",
  async ({ role, failMode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCH4 = "label-guess-ideas-v1-stale-4";
      const make4Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCH4,
        grader: "Helper",
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:stale4-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Stale ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      const openingDetail = make4Detail(1);
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH4}`);
      let statusMode: "opening" | "stale" | "fresh_unsaved" | "fresh_saved" = "opening";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: "Helper",
            batches: [{ ...EXTRA_META, batch_id: BATCH4, total_items: 4, completed_count: 1 }],
          };
        }
        if (path === batchDetailPath(BATCH4)) {
          if (statusMode === "opening" || statusMode === "stale") {
            if (write.mock.calls.length === 1 && statusMode === "opening") {
              return {
                ...make4Detail(2),
                counted_answers: { "fun:kalshi:stale4-2": "keep" },
                counted_title_sha256: {
                  "fun:kalshi:stale4-2": sha256Hex("Will it snow at Paperport Stale 2?"),
                },
              };
            }
            return openingDetail;
          }
          if (statusMode === "fresh_unsaved") return make4Detail(2);
          return {
            ...make4Detail(3),
            counted_answers: {
              "fun:kalshi:stale4-2": "keep",
              "fun:kalshi:stale4-3": "great",
            },
            counted_title_sha256: {
              "fun:kalshi:stale4-2": sha256Hex("Will it snow at Paperport Stale 2?"),
              "fun:kalshi:stale4-3": sha256Hex("Will it snow at Paperport Stale 3?"),
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => {
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCH4,
              surface: SURFACE,
              grader: "Helper",
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        })
        .mockImplementationOnce(async () => {
          statusMode = "stale";
          if (failMode === "network") throw new Error("Network dropped");
          if (failMode === "conflict") {
            return {
              ok: false,
              status: 409,
              text: async () => JSON.stringify({ detail: "Already saved as great." }),
            };
          }
          return {
            ok: true,
            status: 200,
            json: async () => {
              throw new Error("Truncated body");
            },
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      // Acknowledge card 2 (progress 1 -> 2)
      await clickButton("Keep");
      expect(host.textContent).toContain("Paperport Stale 3");

      // Card 3 loses reply / returns unreadable / 409, then status replays stale 1/4 detail
      await clickButton("Great");
      expect(host.textContent).toContain(
        "Could not confirm whether your answer saved. Check saved status before trying again.",
      );
      expect(host.textContent).not.toContain("Nothing was saved for this card.");
      expect(host.textContent).toContain("Check saved status");
      expect(write).toHaveBeenCalledTimes(2);

      // Clicking a choice while uncertain must NOT send another POST
      await clickButton("Drop");
      expect(write).toHaveBeenCalledTimes(2);

      if (failMode === "network") {
        // Fresh unsaved 2/4 allows retry cleanly
        statusMode = "fresh_unsaved";
        await clickButton("Check saved status");
        expect(host.textContent).toContain("Nothing was saved for this card. You can try again.");
      } else {
        // Fresh saved 3/4 advances cleanly to card 4
        statusMode = "fresh_saved";
        await clickButton("Check saved status");
        expect(host.textContent).toContain("Paperport Stale 4");
        expect(host.textContent).toContain("Already saved as Great.");
      }
      expect(write).toHaveBeenCalledTimes(2);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, scenario: "same_count_stale" as const },
  { role: "labeler" as const, scenario: "same_count_stale" as const },
  { role: "owner" as const, scenario: "omit_then_relist" as const },
  { role: "labeler" as const, scenario: "omit_then_relist" as const },
])(
  "409 Already saved on card 3 stays blocked against unchanged 2/4 stale reply ($role, $scenario)",
  async ({ role, scenario }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCH4 = "label-guess-ideas-v1-conflict-4";
      const make4Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCH4,
        grader: "Helper",
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:conflict4-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Conflict ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH4}`);
      let phase: "open" | "after_conflict" | "omitted" | "relisted" | "fresh_saved" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          if (phase === "omitted") return { grader: "Helper", batches: [] };
          const listCount = phase === "open" ? 1 : 2;
          return {
            grader: "Helper",
            batches: [{ ...EXTRA_META, batch_id: BATCH4, total_items: 4, completed_count: listCount }],
          };
        }
        if (path === batchDetailPath(BATCH4)) {
          if (phase === "open") {
            if (write.mock.calls.length === 1) {
              return {
                ...make4Detail(2),
                counted_answers: { "fun:kalshi:conflict4-2": "keep" },
                counted_title_sha256: {
                  "fun:kalshi:conflict4-2": sha256Hex("Will it snow at Paperport Conflict 2?"),
                },
              };
            }
            return make4Detail(1);
          }
          if (phase === "after_conflict") {
            if (scenario === "omit_then_relist") throw new Error("Network disconnected");
            return make4Detail(2);
          }
          if (phase === "fresh_saved") {
            return {
              ...make4Detail(3),
              counted_answers: {
                "fun:kalshi:conflict4-2": "keep",
                "fun:kalshi:conflict4-3": "great",
              },
              counted_title_sha256: {
                "fun:kalshi:conflict4-2": sha256Hex("Will it snow at Paperport Conflict 2?"),
                "fun:kalshi:conflict4-3": sha256Hex("Will it snow at Paperport Conflict 3?"),
              },
            };
          }
          return make4Detail(2);
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => {
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCH4,
              surface: SURFACE,
              grader: "Helper",
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        })
        .mockImplementationOnce(async () => {
          phase = "after_conflict";
          return {
            ok: false,
            status: 409,
            text: async () => JSON.stringify({ detail: "Already saved as great." }),
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Keep");
      expect(host.textContent).toContain("Paperport Conflict 3");

      // Card 3 returns 409 Already saved; status replays unchanged 2/4 or fails
      await clickButton("Great");
      expect(host.textContent).toContain(
        "Could not confirm whether your answer saved. Check saved status before trying again.",
      );
      expect(host.textContent).not.toContain("Nothing was saved for this card.");
      expect(write).toHaveBeenCalledTimes(2);

      await clickButton("Drop");
      expect(write).toHaveBeenCalledTimes(2);

      if (scenario === "omit_then_relist") {
        phase = "omitted";
        mockSecret = "owner-secret-2";
        await act(async () => {
          root.render(<LabelPage />);
        });
        phase = "relisted";
        mockSecret = "owner-secret-3";
        await act(async () => {
          root.render(<LabelPage />);
        });
        await clickButton("Continue");
        expect(host.textContent).toContain("Could not verify this set. Reopen the inbox and try again.");
        expect(host.textContent).not.toContain("Paperport Conflict 3");
        expect(write).toHaveBeenCalledTimes(2);
      } else {
        phase = "fresh_saved";
        await clickButton("Check saved status");
        expect(host.textContent).toContain("Paperport Conflict 4");
        expect(host.textContent).toContain("Already saved as Great.");
        expect(write).toHaveBeenCalledTimes(2);
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, mode: "stale_reentry" as const },
  { role: "labeler" as const, mode: "stale_reentry" as const },
  { role: "owner" as const, mode: "fresh_reentry" as const },
  { role: "labeler" as const, mode: "other_account" as const },
])(
  "full unmount and remount after 409 Already saved persists conflict protection ($role, $mode)",
  async ({ role, mode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCH4 = "label-guess-ideas-v1-restart-4";
      const make4Detail = (done: number, grader = "Helper") => ({
        ...EXTRA_META,
        batch_id: BATCH4,
        grader,
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:restart4-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Restart ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH4}`);
      let remounted = false;
      const staleOpening = make4Detail(1, "Helper");

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          if (remounted && mode === "other_account") {
            return {
              grader: "Helper B",
              batches: [{ ...EXTRA_META, batch_id: BATCH4, total_items: 4, completed_count: 1 }],
            };
          }
          return {
            grader: "Helper",
            batches: [
              {
                ...EXTRA_META,
                batch_id: BATCH4,
                total_items: 4,
                completed_count: remounted && mode === "fresh_reentry" ? 2 : 1,
              },
            ],
          };
        }
        if (path === batchDetailPath(BATCH4)) {
          if (!remounted) {
            return staleOpening;
          }
          if (mode === "other_account") return make4Detail(1, "Helper B");
          if (mode === "fresh_reentry") return make4Detail(2, "Helper");
          return staleOpening;
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async () => {
        throw new Error("should not be used first");
      });
      write.mockReset();
      write.mockImplementationOnce(async () => ({
        ok: false,
        status: 409,
        text: async () => JSON.stringify({ detail: "Already saved as keep." }),
      }));
      // Fail the follow-up status read so the card locks before unmount
      const origImpl = read.getMockImplementation()!;
      read.mockImplementation(async (path: string) => {
        if (path === batchDetailPath(BATCH4) && write.mock.calls.length === 1 && !remounted) {
          throw new Error("Network dropped");
        }
        return origImpl(path);
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(write).toHaveBeenCalledTimes(1);
      expect(host.textContent).toContain("Check saved status");

      // Full unmount and remount
      await act(async () => {
        root.unmount();
      });
      remounted = true;
      mockSecret = mode === "other_account" ? "owner-secret-2" : "owner-secret-1";
      root = createRoot(host);
      await renderPage();
      await clickButton("Continue");

      if (mode === "stale_reentry") {
        expect(host.textContent).toContain(
          "Could not verify this set. Reopen the inbox and try again.",
        );
        expect(host.textContent).not.toContain("Paperport Restart 2");
        expect(write).toHaveBeenCalledTimes(1);
      } else if (mode === "fresh_reentry") {
        expect(host.textContent).toContain("Paperport Restart 3");
      } else {
        expect(host.textContent).toContain("Paperport Restart 2");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([{ role: "owner" as const }, { role: "labeler" as const }])(
  "contradictory explicit 409 grade vs counted_answers stays uncertain ($role)",
  async ({ role }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCH4 = "label-guess-ideas-v1-contra-4";
      const make4Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCH4,
        grader: "Helper",
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:contra4-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Contra ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH4}`);
      let statusPhase: "open" | "contradictory" | "consistent" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: "Helper",
            batches: [{ ...EXTRA_META, batch_id: BATCH4, total_items: 4, completed_count: 1 }],
          };
        }
        if (path === batchDetailPath(BATCH4)) {
          if (statusPhase === "open") return make4Detail(1);
          return {
            ...make4Detail(2),
            counted_answers: {
              "fun:kalshi:contra4-2": statusPhase === "contradictory" ? "keep" : "great",
            },
            counted_title_sha256: {
              "fun:kalshi:contra4-2": sha256Hex("Will it snow at Paperport Contra 2?"),
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async () => {
        statusPhase = "contradictory";
        return {
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as great." }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Keep");

      expect(host.textContent).toContain("Check saved status");
      expect(host.textContent).not.toContain("Already saved as Keep.");
      expect(host.textContent).not.toContain("Paperport Contra 3");
      expect(write).toHaveBeenCalledTimes(1);

      statusPhase = "consistent";
      await clickButton("Check saved status");
      expect(host.textContent).toContain("Paperport Contra 3");
      expect(host.textContent).toContain("Already saved as Great.");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([{ role: "owner" as const }, { role: "labeler" as const }])(
  "ordinary 200 then omit and re-list substituting acknowledged key stays blocked ($role)",
  async ({ role }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCH4 = "label-guess-ideas-v1-subst-4";
      const make4Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCH4,
        grader: "Helper",
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:subst4-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Subst ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH4}`);
      let phase: "open" | "omitted" | "substituted" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          if (phase === "omitted") return { grader: "Helper", batches: [] };
          return {
            grader: "Helper",
            batches: [
              {
                ...EXTRA_META,
                batch_id: BATCH4,
                total_items: 4,
                completed_count: phase === "open" ? 1 : 2,
              },
            ],
          };
        }
        if (path === batchDetailPath(BATCH4)) {
          if (phase === "open") {
            if (write.mock.calls.length === 1) {
              return {
                ...make4Detail(2),
                counted_answers: { "fun:kalshi:subst4-2": "keep" },
                counted_title_sha256: {
                  "fun:kalshi:subst4-2": sha256Hex("Will it snow at Paperport Subst 2?"),
                },
              };
            }
            return make4Detail(1);
          }
          // Substitutes card 3 for acknowledged card 2 and puts card 2 back in pending
          const openItems = make4Detail(1).items;
          return {
            ...make4Detail(2),
            items: [openItems[0], openItems[2]],
            counted_answers: { "fun:kalshi:subst4-3": "keep" },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        const body = JSON.parse(String(req.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: BATCH4,
            surface: SURFACE,
            grader: "Helper",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
          }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Keep");
      expect(host.textContent).toContain("Paperport Subst 3");

      phase = "omitted";
      mockSecret = "owner-secret-2";
      await act(async () => {
        root.render(<LabelPage />);
      });
      phase = "substituted";
      mockSecret = "owner-secret-3";
      await act(async () => {
        root.render(<LabelPage />);
      });
      await clickButton("Continue");
      expect(host.textContent).toContain(
        "Could not verify this set. Reopen the inbox and try again.",
      );
      expect(host.textContent).not.toContain("Paperport Subst 2");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, mode: "stale_reentry" as const },
  { role: "labeler" as const, mode: "stale_reentry" as const },
  { role: "owner" as const, mode: "fresh_reentry" as const },
  { role: "labeler" as const, mode: "other_account" as const },
])(
  "QuotaExceededError on bainluck_ideas_guard_v1 still blocks stale remount ($role, $mode)",
  async ({ role, mode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    const origSetItem = Storage.prototype.setItem;
    const spy = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (
      this: Storage,
      key: string,
      value: string,
    ) {
      if (key === "bainluck_ideas_guard_v1") {
        throw new DOMException("Quota exceeded", "QuotaExceededError");
      }
      return origSetItem.call(this, key, value);
    });
    try {
      const BATCHQ = `label-guess-ideas-v1-quota-${role}-${mode}`;
      const make4Detail = (done: number, grader = "Helper") => ({
        ...EXTRA_META,
        batch_id: BATCHQ,
        grader,
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:quota-${role}-${mode}-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport Quota ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHQ}`);
      let remounted = false;
      const staleOpening = make4Detail(1, "Helper");

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          if (remounted && mode === "other_account") {
            return {
              grader: "Helper B",
              batches: [{ ...EXTRA_META, batch_id: BATCHQ, total_items: 4, completed_count: 1 }],
            };
          }
          return {
            grader: "Helper",
            batches: [
              {
                ...EXTRA_META,
                batch_id: BATCHQ,
                total_items: 4,
                completed_count: remounted && mode === "fresh_reentry" ? 2 : 1,
              },
            ],
          };
        }
        if (path === batchDetailPath(BATCHQ)) {
          if (!remounted) {
            if (write.mock.calls.length === 1) throw new Error("Network dropped");
            return staleOpening;
          }
          if (mode === "other_account") return make4Detail(1, "Helper B");
          if (mode === "fresh_reentry") return make4Detail(2, "Helper");
          return staleOpening;
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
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
      expect(write).toHaveBeenCalledTimes(1);
      expect(host.textContent).toContain("Check saved status");

      await act(async () => {
        root.unmount();
      });
      remounted = true;
      mockSecret = mode === "other_account" ? "owner-secret-2" : "owner-secret-1";
      root = createRoot(host);
      await renderPage();
      await clickButton("Continue");

      if (mode === "stale_reentry") {
        expect(host.textContent).toContain(
          "Could not verify this set. Reopen the inbox and try again.",
        );
        expect(host.textContent).not.toContain("Paperport Quota 2");
        expect(write).toHaveBeenCalledTimes(1);
      } else if (mode === "fresh_reentry") {
        expect(host.textContent).toContain("Paperport Quota 3");
      } else {
        expect(host.textContent).toContain("Paperport Quota 2");
      }
    } finally {
      spy.mockRestore();
      mockAccess = prevAccess;
    }
  },
);

test("stored ideas guard omits plaintext grader identity and raw choices and carries TTL exp", async () => {
  const BATCHP = "label-guess-ideas-v1-privacy-1";
  const make4Detail = (done: number) => ({
    ...EXTRA_META,
    batch_id: BATCHP,
    grader: "Helper",
    total_items: 4,
    completed_count: done,
    already_completed: done,
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: CHOICES,
    items: [1, 2, 3, 4]
      .filter((pos) => pos > done)
      .map((pos) => ({
        item_key: `fun:kalshi:priv-${pos}`,
        position: pos,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport Privacy ${pos}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      })),
  });
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${BATCHP}`);

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: "Helper",
        batches: [{ ...EXTRA_META, batch_id: BATCHP, total_items: 4, completed_count: 1 }],
      };
    }
    if (path === batchDetailPath(BATCHP)) return make4Detail(1);
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: BATCHP,
        surface: SURFACE,
        grader: "Helper",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Great");

  expect(localStorage.getItem("bainluck_ideas_confirmed_v1")).toBeNull();
  const rawGuard = localStorage.getItem("bainluck_ideas_guard_v1") ?? "";
  expect(rawGuard.length).toBeGreaterThan(0);
  expect(rawGuard).not.toContain("Helper");
  expect(rawGuard).not.toContain("great");
  expect(rawGuard).not.toContain("keep");
  expect(rawGuard).not.toContain("Paperport Privacy");
  const parsed = JSON.parse(rawGuard) as Record<string, { exp: number; floor: number; total: number; keyHashes: string[] }>;
  const entries = Object.values(parsed);
  expect(entries).toHaveLength(1);
  expect(entries[0].exp).toBeGreaterThan(Date.now());
  expect(entries[0].floor).toBe(2);
});

test.each([
  { role: "owner" as const, failMode: "conflict" as const },
  { role: "labeler" as const, failMode: "unreadable" as const },
])(
  "after wrong-digest status read, successful Check saved status clears staleWordingReload and enables next card ($role, $failMode)",
  async ({ role, failMode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHW = `label-guess-ideas-v1-wording-retry-${role}-${failMode}`;
      const make4Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCHW,
        grader: "Helper",
        total_items: 4,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [1, 2, 3, 4]
          .filter((pos) => pos > done)
          .map((pos) => ({
            item_key: `fun:kalshi:wretry-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport WRetry ${pos}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          })),
      });
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHW}`);
      let statusMode: "open" | "wrong_digest" | "right_digest" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: "Helper",
            batches: [{ ...EXTRA_META, batch_id: BATCHW, total_items: 4, completed_count: 1 }],
          };
        }
        if (path === batchDetailPath(BATCHW)) {
          if (statusMode === "open") return make4Detail(1);
          if (write.mock.calls.length >= 2) {
            return {
              ...make4Detail(3),
              counted_answers: {
                "fun:kalshi:wretry-2": "great",
                "fun:kalshi:wretry-3": "keep",
              },
              counted_title_sha256: {
                "fun:kalshi:wretry-2": sha256Hex("Will it snow at Paperport WRetry 2?"),
                "fun:kalshi:wretry-3": sha256Hex("Will it snow at Paperport WRetry 3?"),
              },
            };
          }
          return {
            ...make4Detail(2),
            counted_answers: { "fun:kalshi:wretry-2": "great" },
            counted_title_sha256: {
              "fun:kalshi:wretry-2":
                statusMode === "wrong_digest"
                  ? "0".repeat(64)
                  : sha256Hex("Will it snow at Paperport WRetry 2?"),
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async () => {
          statusMode = "wrong_digest";
          if (failMode === "conflict") {
            return {
              ok: false,
              status: 409,
              text: async () => JSON.stringify({ detail: "Already saved as great." }),
            };
          }
          return {
            ok: true,
            status: 200,
            json: async () => {
              throw new Error("Truncated body");
            },
          };
        })
        .mockImplementationOnce(async (_url, _secret, req) => {
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHW,
              surface: SURFACE,
              grader: "Helper",
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(host.textContent).toContain("Check saved status");

      statusMode = "right_digest";
      await clickButton("Check saved status");
      expect(host.textContent).toContain("Paperport WRetry 3");
      const choiceBtn = Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.startsWith("Keep"),
      ) as HTMLButtonElement | undefined;
      expect(choiceBtn?.disabled).toBe(false);
      await clickButton("Keep");
      expect(write).toHaveBeenCalledTimes(2);
      expect(host.textContent).toContain("Paperport WRetry 4");
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { startDone: 7, bSavedDone: 9, expectedNextPos: 10, outcome: "conflict" as const },
  { startDone: 37, bSavedDone: 39, expectedNextPos: 40, outcome: "conflict" as const },
  { startDone: 7, bSavedDone: 9, expectedNextPos: 10, outcome: "idempotent200" as const },
  { startDone: 37, bSavedDone: 39, expectedNextPos: 40, outcome: "idempotent200" as const },
])(
  "cross-tab save does not inflate floor or offer already-saved card ($startDone -> $bSavedDone, $outcome)",
  async ({ startDone, bSavedDone, expectedNextPos, outcome }) => {
    const BATCHC = `label-guess-ideas-v1-crosstab-${startDone}-${outcome}`;
    const graderName = "Helper";
    const total = 40;
    const makeItem = (pos: number) => ({
      item_key: `fun:kalshi:xtab-${pos}`,
      position: pos,
      kind: "keep_fix_drop",
      prompt: "Would you want to guess the chance?",
      card: {
        title: `Will it snow at Paperport XTab ${pos}?`,
        category: "weather",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: "From the archive.",
      },
    });
    const make40Detail = (done: number) => ({
      ...EXTRA_META,
      batch_id: BATCHC,
      grader: graderName,
      total_items: total,
      completed_count: done,
      already_completed: done,
      examples: [],
      instructions: ["Great and Keep stay separate."],
      choices: CHOICES,
      items: Array.from({ length: total - done }, (_, i) => makeItem(done + 1 + i)),
      ...(done > 0
        ? {
            counted_answers: Object.fromEntries(
              Array.from({ length: done }, (_, i) => [`fun:kalshi:xtab-${i + 1}`, "great"]),
            ),
            counted_title_sha256: Object.fromEntries(
              Array.from({ length: done }, (_, i) => [
                `fun:kalshi:xtab-${i + 1}`,
                sha256Hex(`Will it snow at Paperport XTab ${i + 1}?`),
              ]),
            ),
          }
        : {}),
    });

    mockSecret = "owner-secret-1";
    window.history.replaceState({}, "", `/grade/label?batch=${BATCHC}`);
    let serverDone = startDone;

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return {
          grader: graderName,
          batches: [{ ...EXTRA_META, batch_id: BATCHC, total_items: total, completed_count: serverDone }],
        };
      }
      if (path === batchDetailPath(BATCHC)) {
        return make40Detail(serverDone);
      }
      return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
    });

    write.mockImplementationOnce(async (_url, _secret, req) => {
      const body = JSON.parse(String(req.body));
      serverDone = bSavedDone;
      if (outcome === "conflict") {
        return {
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as great." }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: BATCHC,
          surface: SURFACE,
          grader: graderName,
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
        }),
      };
    });

    // Open Page A first while server & storage are still at startDone.
    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    expect(host.textContent).toContain(`Paperport XTab ${startDone + 1}`);

    // Now simulate Page B having saved startDone+1 (receipt lost), remounted at startDone+1,
    // and saved startDone+2 into shared guard storage while Page A stayed open.
    const scopeHash = sha256Hex(`${graderName}\0${BATCHC}`);
    const bSavedKey = `fun:kalshi:xtab-${bSavedDone}`;
    const bSavedTitleSha = sha256Hex(`Will it snow at Paperport XTab ${bSavedDone}?`);
    const existingRaw = localStorage.getItem("bainluck_ideas_guard_v1");
    const existingMap = existingRaw ? JSON.parse(existingRaw) : {};
    existingMap[scopeHash] = {
      exp: Date.now() + 24 * 60 * 60 * 1000,
      floor: bSavedDone,
      total,
      keyHashes: [sha256Hex(`${scopeHash}\0${bSavedKey}\0${bSavedTitleSha}`)],
      digestHashes: {
        [sha256Hex(`${scopeHash}\0${bSavedKey}`)]: sha256Hex(
          `${scopeHash}\0${bSavedKey}\0${bSavedTitleSha}`,
        ),
      },
    };
    localStorage.setItem("bainluck_ideas_guard_v1", JSON.stringify(existingMap));

    await clickButton(outcome === "conflict" ? "Keep" : "Great");

    // Stored floor must never inflate past the server's true count.
    const storedAfter = JSON.parse(localStorage.getItem("bainluck_ideas_guard_v1") || "{}")[scopeHash];
    expect(storedAfter.floor).toBe(bSavedDone);
    expect(host.textContent).toContain(`Paperport XTab ${expectedNextPos}`);
    expect(host.textContent).not.toContain(`Paperport XTab ${bSavedDone}?`);

    // Full remount with the accurate server reply must also succeed.
    await act(async () => {
      root.unmount();
    });
    host.remove();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    expect(host.textContent).toContain(`Paperport XTab ${expectedNextPos}`);
    expect(host.textContent).not.toContain("Could not verify this set");
  },
);

test.each([
  { pos: 8, total: 40, quotaFail: false },
  { pos: 40, total: 40, quotaFail: false },
  { pos: 8, total: 40, quotaFail: true },
])(
  "Reload set and full remount reject repeated wrong counted_title_sha256 (pos $pos/$total, quotaFail=$quotaFail)",
  async ({ pos, total, quotaFail }) => {
    const BATCHD = `label-guess-ideas-v1-digest-remount-${pos}-${quotaFail ? "q" : "ok"}`;
    const graderName = "Helper";
    const startDone = pos - 1;
    const itemKey = `fun:kalshi:dig-${pos}`;
    const rightTitle = `Will it snow at Paperport Dig ${pos}?`;
    const rightSha = sha256Hex(rightTitle);
    const wrongSha = "f".repeat(64);
    const makeItem = (p: number) => ({
      item_key: `fun:kalshi:dig-${p}`,
      position: p,
      kind: "keep_fix_drop",
      prompt: "Would you want to guess the chance?",
      card: {
        title: `Will it snow at Paperport Dig ${p}?`,
        category: "weather",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: "From the archive.",
      },
    });
    const makeDetail = (done: number, digestOverride?: string) => ({
      ...EXTRA_META,
      batch_id: BATCHD,
      grader: graderName,
      total_items: total,
      completed_count: done,
      already_completed: done,
      examples: [],
      instructions: ["Great and Keep stay separate."],
      choices: CHOICES,
      items: Array.from({ length: total - done }, (_, i) => makeItem(done + 1 + i)),
      ...(done >= pos
        ? {
            counted_answers: { [itemKey]: "great" },
            counted_title_sha256: { [itemKey]: digestOverride ?? rightSha },
          }
        : {}),
    });

    const origSetItem = Storage.prototype.setItem;
    let setItemSpy: jest.SpyInstance | null = null;
    if (quotaFail) {
      setItemSpy = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
        if (k === "bainluck_ideas_guard_v1") {
          const err = new Error("QuotaExceededError");
          err.name = "QuotaExceededError";
          throw err;
        }
        return origSetItem.call(this, k, v);
      });
    }

    try {
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHD}`);
      let statusMode: "open" | "wrong" | "right" = "open";

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{
              ...EXTRA_META,
              batch_id: BATCHD,
              total_items: total,
              completed_count: statusMode === "open" ? startDone : Math.min(total - 1, pos),
            }],
          };
        }
        if (path === batchDetailPath(BATCHD)) {
          if (statusMode === "open") return makeDetail(startDone);
          return makeDetail(pos, statusMode === "wrong" ? wrongSha : rightSha);
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async () => {
        statusMode = "wrong";
        return {
          ok: false,
          status: 409,
          text: async () => JSON.stringify({ detail: "Already saved as great." }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Great");
      expect(host.textContent).toContain("Reload set");

      // Repeating identical wrong digest on Reload set must remain rejected.
      await clickButton("Reload set");
      expect(host.textContent).toContain("Reload set");
      expect(host.textContent).not.toContain(`Paperport Dig ${pos + 1}`);
      expect(host.textContent).not.toContain("Finished");

      // Full remount with repeated wrong digest must also reject.
      await act(async () => {
        root.unmount();
      });
      host.remove();
      host = document.createElement("div");
      document.body.appendChild(host);
      root = createRoot(host);
      await renderPage();
      await clickButton("Continue");
      expect(host.textContent).toContain("Could not verify this set");
      expect(host.textContent).not.toContain(`Paperport Dig ${pos + 1}`);
      expect(host.textContent).not.toContain("Finished");

      // Privacy check: no raw choice, plaintext grader, or card wording in localStorage.
      const rawGuard = localStorage.getItem("bainluck_ideas_guard_v1") ?? "";
      expect(rawGuard).not.toContain("great");
      expect(rawGuard).not.toContain("Helper");
      expect(rawGuard).not.toContain("Paperport Dig");
      expect(rawGuard).not.toContain(itemKey);

      // Returning the matching digest allows clean recovery.
      statusMode = "right";
      await clickButton("Continue");
      if (pos === total) {
        expect(host.textContent).not.toContain("Could not verify this set");
      } else {
        expect(host.textContent).toContain(`Paperport Dig ${pos + 1}`);
      }
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      setItemSpy?.mockRestore();
    }
  },
);

test.each([
  { role: "owner" as const, startDone: 7, bSavedDone: 9, expectedNextPos: 10, quota: false },
  { role: "labeler" as const, startDone: 37, bSavedDone: 39, expectedNextPos: 40, quota: false },
  { role: "owner" as const, startDone: 7, bSavedDone: 9, expectedNextPos: 10, quota: true },
  { role: "labeler" as const, startDone: 37, bSavedDone: 39, expectedNextPos: 40, quota: true },
])(
  "matching retry 200 reconciles after lost second receipt or QuotaExceededError ($role, $startDone->$bSavedDone, quota=$quota)",
  async ({ role, startDone, bSavedDone, expectedNextPos, quota }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    const origSetItem = Storage.prototype.setItem;
    let setItemSpy: jest.SpyInstance | null = null;
    if (quota) {
      setItemSpy = jest.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
        if (k === "bainluck_ideas_guard_v1") {
          const err = new Error("QuotaExceededError");
          err.name = "QuotaExceededError";
          throw err;
        }
        return origSetItem.call(this, k, v);
      });
    }

    try {
      const BATCHL = `label-guess-ideas-v1-lost2-${role}-${startDone}-${quota ? "q" : "w"}`;
      const graderName = "Helper";
      const total = 40;
      const makeItem = (pos: number) => ({
        item_key: `fun:kalshi:lost2-${pos}`,
        position: pos,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport Lost2 ${pos}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      const make40Detail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCHL,
        grader: graderName,
        total_items: total,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: Array.from({ length: total - done }, (_, i) => makeItem(done + 1 + i)),
        ...(done > 0
          ? {
              counted_answers: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [`fun:kalshi:lost2-${i + 1}`, "great"]),
              ),
              counted_title_sha256: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [
                  `fun:kalshi:lost2-${i + 1}`,
                  sha256Hex(`Will it snow at Paperport Lost2 ${i + 1}?`),
                ]),
              ),
            }
          : {}),
      });

      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHL}`);
      let serverDone = startDone;
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHL, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHL)) {
          detailCalls += 1;
          return make40Detail(serverDone);
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        const body = JSON.parse(String(req.body));
        serverDone = bSavedDone;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: BATCHL,
            surface: SURFACE,
            grader: graderName,
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
          }),
        };
      });

      // Open Page A first at startDone.
      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      expect(host.textContent).toContain(`Paperport Lost2 ${startDone + 1}`);
      expect(detailCalls).toBe(1);

      if (!quota) {
        // Simulate B having persisted floor=startDone+1, then losing receipt on startDone+2,
        // then reopening at bSavedDone (startBatch must persist floor=bSavedDone).
        const scopeHash = sha256Hex(`${graderName}\0${BATCHL}`);
        const firstKey = `fun:kalshi:lost2-${startDone + 1}`;
        const firstSha = sha256Hex(`Will it snow at Paperport Lost2 ${startDone + 1}?`);
        const existingRaw = localStorage.getItem("bainluck_ideas_guard_v1");
        const existingMap = existingRaw ? JSON.parse(existingRaw) : {};
        existingMap[scopeHash] = {
          exp: Date.now() + 24 * 60 * 60 * 1000,
          floor: startDone + 1,
          total,
          keyHashes: [sha256Hex(`${scopeHash}\0${firstKey}\0${firstSha}`)],
          digestHashes: {
            [sha256Hex(`${scopeHash}\0${firstKey}`)]: sha256Hex(
              `${scopeHash}\0${firstKey}\0${firstSha}`,
            ),
          },
        };
        localStorage.setItem("bainluck_ideas_guard_v1", JSON.stringify(existingMap));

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
        const storedAfterB = JSON.parse(localStorage.getItem("bainluck_ideas_guard_v1") || "{}")[scopeHash];
        expect(storedAfterB.floor).toBe(bSavedDone);
      }

      const callsBeforeSave = detailCalls;
      await clickButton("Great");

      expect(detailCalls).toBe(callsBeforeSave + 1);
      expect(host.textContent).not.toContain(`Paperport Lost2 ${bSavedDone}?`);
      expect(host.textContent).toContain(`Paperport Lost2 ${expectedNextPos}`);
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      setItemSpy?.mockRestore();
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, total: 4, startDone: 1, bSavedDone: 3, expectedNextPos: 4, mode: "firstReceiptOnly" as const },
  { role: "labeler" as const, total: 4, startDone: 1, bSavedDone: 3, expectedNextPos: 4, mode: "firstReceiptOnly" as const },
  { role: "owner" as const, total: 40, startDone: 7, bSavedDone: 9, expectedNextPos: 10, mode: "serverAlreadySaved" as const },
  { role: "labeler" as const, total: 40, startDone: 37, bSavedDone: 39, expectedNextPos: 40, mode: "serverAlreadySaved" as const },
])(
  "matching retry 200 reconciles from first receipt or server already_saved ($role, $startDone/$total->$bSavedDone, $mode)",
  async ({ role, total, startDone, bSavedDone, expectedNextPos, mode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHA = `label-guess-ideas-v1-as-${role}-${startDone}-${total}-${mode}`;
      const graderName = "Helper";
      const makeItem = (pos: number) => ({
        item_key: `fun:kalshi:as-${pos}`,
        position: pos,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport AS ${pos}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      const makeAsDetail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCHA,
        grader: graderName,
        total_items: total,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: Array.from({ length: total - done }, (_, i) => makeItem(done + 1 + i)),
        ...(done > 0
          ? {
              counted_answers: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [`fun:kalshi:as-${i + 1}`, "great"]),
              ),
              counted_title_sha256: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [
                  `fun:kalshi:as-${i + 1}`,
                  sha256Hex(`Will it snow at Paperport AS ${i + 1}?`),
                ]),
              ),
            }
          : {}),
      });

      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHA}`);
      let serverDone = startDone;
      let detailCalls = 0;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHA, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHA)) {
          detailCalls += 1;
          return makeAsDetail(serverDone);
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        const body = JSON.parse(String(req.body));
        serverDone = bSavedDone;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: BATCHA,
            surface: SURFACE,
            grader: graderName,
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            ...(mode === "serverAlreadySaved" ? { already_saved: true } : {}),
          }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      expect(host.textContent).toContain(`Paperport AS ${startDone + 1}`);

      if (mode === "firstReceiptOnly") {
        // B received only the 1st receipt and closed without reopening.
        const scopeHash = sha256Hex(`${graderName}\0${BATCHA}`);
        const firstKey = `fun:kalshi:as-${startDone + 1}`;
        const firstSha = sha256Hex(`Will it snow at Paperport AS ${startDone + 1}?`);
        const existingRaw = localStorage.getItem("bainluck_ideas_guard_v1");
        const existingMap = existingRaw ? JSON.parse(existingRaw) : {};
        existingMap[scopeHash] = {
          exp: Date.now() + 24 * 60 * 60 * 1000,
          floor: startDone + 1,
          total,
          keyHashes: [sha256Hex(`${scopeHash}\0${firstKey}\0${firstSha}`)],
          digestHashes: {
            [sha256Hex(`${scopeHash}\0${firstKey}`)]: sha256Hex(
              `${scopeHash}\0${firstKey}\0${firstSha}`,
            ),
          },
        };
        localStorage.setItem("bainluck_ideas_guard_v1", JSON.stringify(existingMap));
      }

      const callsBeforeSave = detailCalls;
      await clickButton("Great");

      expect(detailCalls).toBe(callsBeforeSave + 1);
      expect(host.textContent).not.toContain(`Paperport AS ${bSavedDone}?`);
      expect(host.textContent).toContain(`Paperport AS ${expectedNextPos}`);
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, total: 4, startDone: 1, bSavedDone: 3, expectedNextPos: 4, finish: false },
  { role: "labeler" as const, total: 40, startDone: 7, bSavedDone: 9, expectedNextPos: 10, finish: false },
  { role: "owner" as const, total: 40, startDone: 38, bSavedDone: 40, expectedNextPos: 40, finish: true },
])(
  "delayed fresh save 200 reconciles against current server progress ($role, $startDone/$total->$bSavedDone, finish=$finish)",
  async ({ role, total, startDone, bSavedDone, expectedNextPos, finish }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHDF = `label-guess-ideas-v1-df-${role}-${startDone}-${total}`;
      const graderName = "Helper";
      const makeItem = (pos: number) => ({
        item_key: `fun:kalshi:df-${pos}`,
        position: pos,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport DF ${pos}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      const makeDfDetail = (done: number) => ({
        ...EXTRA_META,
        batch_id: BATCHDF,
        grader: graderName,
        total_items: total,
        completed_count: done,
        already_completed: done,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: Array.from({ length: total - done }, (_, i) => makeItem(done + 1 + i)),
        ...(done > 0
          ? {
              counted_answers: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [`fun:kalshi:df-${i + 1}`, "great"]),
              ),
              counted_title_sha256: Object.fromEntries(
                Array.from({ length: done }, (_, i) => [
                  `fun:kalshi:df-${i + 1}`,
                  sha256Hex(`Will it snow at Paperport DF ${i + 1}?`),
                ]),
              ),
            }
          : {}),
      });

      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHDF}`);
      let serverDone = startDone;
      let detailCalls = 0;
      let resolveFirstSave: (() => void) | null = null;

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHDF, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHDF)) {
          detailCalls += 1;
          return makeDfDetail(serverDone);
        }
        if (path === batchSummaryPath(BATCHDF)) {
          return buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHDF, total_items: total, completed_count: total },
            graderName,
            total,
            total,
            BATCHDF,
          );
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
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
                json: async () => ({
                  status: "ok",
                  batch_id: BATCHDF,
                  surface: SURFACE,
                  grader: graderName,
                  item_key: body.item_key,
                  position: body.position,
                  answer: body.answer,
                }),
              });
          }),
      );

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      const callsBeforeSave = detailCalls;

      await clickButton("Great");
      expect(write).toHaveBeenCalledTimes(1);

      await act(async () => {
        resolveFirstSave?.();
      });

      expect(detailCalls).toBe(callsBeforeSave + 1);
      if (finish) {
        expect(host.textContent).not.toContain(`Paperport DF ${total}?`);
        expect(host.textContent).toContain(`${total} of ${total} cards finished`);
      } else {
        expect(host.textContent).not.toContain(`Paperport DF ${bSavedDone}?`);
        expect(host.textContent).toContain(`Paperport DF ${expectedNextPos}`);
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test("note_not_saved retry warns grader and does not increment saved count on IDEAS batch", async () => {
  const BATCHN = "label-guess-ideas-v1-nns";
  const graderName = "Helper";
  const makeItem = (pos: number) => ({
    item_key: `fun:kalshi:nns-${pos}`,
    position: pos,
    kind: "keep_fix_drop",
    prompt: "Would you want to guess the chance?",
    card: {
      title: `Will it snow at Paperport NNS ${pos}?`,
      category: "weather",
      date_line: "",
      layout: "bare",
      preview_rows: [],
      what_to_check: [],
      footer_note: "From the archive.",
    },
  });
  let serverDone = 7;
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${BATCHN}`);

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: graderName,
        batches: [{ ...EXTRA_META, batch_id: BATCHN, total_items: 40, completed_count: serverDone }],
      };
    }
    if (path === batchDetailPath(BATCHN)) {
      return {
        ...EXTRA_META,
        batch_id: BATCHN,
        grader: graderName,
        total_items: 40,
        completed_count: serverDone,
        already_completed: serverDone,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [makeItem(serverDone + 1), makeItem(serverDone + 2)],
        counted_answers: serverDone >= 8 ? { "fun:kalshi:nns-8": "fix" } : {},
        counted_title_sha256:
          serverDone >= 8
            ? { "fun:kalshi:nns-8": sha256Hex("Will it snow at Paperport NNS 8?") }
            : {},
      };
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    serverDone = 8;
    const body = JSON.parse(String(req.body));
    return {
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: BATCHN,
        surface: SURFACE,
        grader: graderName,
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
        already_saved: true,
        note_not_saved: true,
      }),
    };
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Fix");
  await clickButton("Name unclear");

  expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
  expect(host.textContent).toContain("0 saved");
  expect(host.textContent).toContain("Paperport NNS 9");
});

test.each([
  { role: "owner" as const, pos: 8, total: 40, failReads: 1, finish: false },
  { role: "labeler" as const, pos: 8, total: 40, failReads: 2, finish: false },
  { role: "owner" as const, pos: 40, total: 40, failReads: 1, finish: true },
  { role: "labeler" as const, pos: 40, total: 40, failReads: 2, finish: true },
])(
  "note_not_saved warning survives interrupted status check and clears on next unflagged save ($role, pos $pos/$total, fails=$failReads)",
  async ({ role, pos, total, failReads, finish }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHR = `label-guess-ideas-v1-nns-retry-${role}-${pos}-${failReads}`;
      const graderName = "Helper";
      const makeItem = (p: number) => ({
        item_key: `fun:kalshi:nnsr-${p}`,
        position: p,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport NNSR ${p}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      const startDone = pos - 1;
      let serverDone = startDone;
      let remainingFails = 0;
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHR}`);

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHR, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHR)) {
          if (remainingFails > 0) {
            remainingFails -= 1;
            throw new Error("Interrupted detail read");
          }
          const items =
            serverDone >= total
              ? []
              : [makeItem(serverDone + 1), ...(serverDone + 2 <= total ? [makeItem(serverDone + 2)] : [])];
          const counted: Record<string, string> = {};
          const digests: Record<string, string> = {};
          if (serverDone >= pos) {
            counted[`fun:kalshi:nnsr-${pos}`] = "fix";
            digests[`fun:kalshi:nnsr-${pos}`] = sha256Hex(`Will it snow at Paperport NNSR ${pos}?`);
          }
          if (serverDone >= pos + 1) {
            counted[`fun:kalshi:nnsr-${pos + 1}`] = "keep";
            digests[`fun:kalshi:nnsr-${pos + 1}`] = sha256Hex(`Will it snow at Paperport NNSR ${pos + 1}?`);
          }
          return {
            ...EXTRA_META,
            batch_id: BATCHR,
            grader: graderName,
            total_items: total,
            completed_count: serverDone,
            already_completed: serverDone,
            examples: [],
            instructions: ["Great and Keep stay separate."],
            choices: CHOICES,
            items,
            counted_answers: counted,
            counted_title_sha256: digests,
          };
        }
        if (path === batchSummaryPath(BATCHR)) {
          const baseSummary = buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHR, total_items: total, completed_count: total },
            graderName,
            0,
            total,
            BATCHR,
          );
          return {
            ...baseSummary,
            keep_count: total - 1,
            answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            labelers: baseSummary.labelers.map((row) => ({
              ...row,
              keep_count: total - 1,
              answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            })),
            ideas_summary: {
              ...baseSummary.ideas_summary,
              counts: { great: 0, plain_keep: total - 1, fix: 1, dull: 0, drop: 0 },
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => {
          serverDone = pos;
          remainingFails = failReads;
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHR,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
              already_saved: true,
              note_not_saved: true,
            }),
          };
        })
        .mockImplementationOnce(async (_url, _secret, req) => {
          serverDone = pos + 1;
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHR,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Fix");
      await clickButton("Name unclear");

      expect(host.textContent).toContain("Check saved status");
      for (let i = 0; i < failReads; i += 1) {
        await clickButton("Check saved status");
      }

      expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
      expect(write).toHaveBeenCalledTimes(1);
      if (finish) {
        expect(host.textContent).toContain(`${total} of ${total} cards finished`);
      } else {
        expect(host.textContent).toContain(`Paperport NNSR ${pos + 1}`);
        // Subsequent fresh unflagged save must clear the revised-note warning.
        await clickButton("Keep");
        expect(write).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Your new note was not saved.");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { role: "owner" as const, pos: 8, total: 40, mode: "failed" as const },
  { role: "owner" as const, pos: 8, total: 40, mode: "pending" as const },
  { role: "owner" as const, pos: 40, total: 40, mode: "failed" as const },
  { role: "owner" as const, pos: 40, total: 40, mode: "pending" as const },
  { role: "labeler" as const, pos: 8, total: 40, mode: "failed" as const },
  { role: "labeler" as const, pos: 8, total: 40, mode: "pending" as const },
  { role: "labeler" as const, pos: 40, total: 40, mode: "failed" as const },
  { role: "labeler" as const, pos: 40, total: 40, mode: "pending" as const },
])(
  "note_not_saved warning survives same-account session renewal ($role, pos $pos/$total, detail=$mode)",
  async ({ role, pos, total, mode }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHN = `label-guess-ideas-v1-nns-renew-${role}-${pos}-${mode}`;
      const graderName = "Helper";
      const makeItem = (p: number) => ({
        item_key: `fun:kalshi:nnsrn-${p}`,
        position: p,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport NNSRN ${p}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      let serverDone = pos - 1;
      let interceptPostSaveDetail = false;
      const pendingDetailHolder: { resolve: ((val: unknown) => void) | null } = { resolve: null };
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHN}`);

      const buildDetail = (done: number) => {
        const items =
          done >= total
            ? []
            : [makeItem(done + 1), ...(done + 2 <= total ? [makeItem(done + 2)] : [])];
        const counted: Record<string, string> = {};
        const digests: Record<string, string> = {};
        if (done >= pos) {
          counted[`fun:kalshi:nnsrn-${pos}`] = "fix";
          digests[`fun:kalshi:nnsrn-${pos}`] = sha256Hex(`Will it snow at Paperport NNSRN ${pos}?`);
        }
        if (done >= pos + 1) {
          counted[`fun:kalshi:nnsrn-${pos + 1}`] = "keep";
          digests[`fun:kalshi:nnsrn-${pos + 1}`] = sha256Hex(`Will it snow at Paperport NNSRN ${pos + 1}?`);
        }
        return {
          ...EXTRA_META,
          batch_id: BATCHN,
          grader: graderName,
          total_items: total,
          completed_count: done,
          already_completed: done,
          examples: [],
          instructions: ["Great and Keep stay separate."],
          choices: CHOICES,
          items,
          counted_answers: counted,
          counted_title_sha256: digests,
        };
      };

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHN, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHN)) {
          if (interceptPostSaveDetail) {
            interceptPostSaveDetail = false;
            if (mode === "failed") {
              throw new Error("Interrupted detail read");
            }
            return new Promise((resolve) => {
              pendingDetailHolder.resolve = resolve;
            });
          }
          return buildDetail(serverDone);
        }
        if (path === batchSummaryPath(BATCHN)) {
          const baseSummary = buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHN, total_items: total, completed_count: total },
            graderName,
            0,
            total,
            BATCHN,
          );
          return {
            ...baseSummary,
            keep_count: total - 1,
            answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            labelers: baseSummary.labelers.map((row) => ({
              ...row,
              keep_count: total - 1,
              answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            })),
            ideas_summary: {
              ...baseSummary.ideas_summary,
              counts: { great: 0, plain_keep: total - 1, fix: 1, dull: 0, drop: 0 },
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => {
          serverDone = pos;
          interceptPostSaveDetail = true;
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHN,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
              already_saved: true,
              note_not_saved: true,
            }),
          };
        })
        .mockImplementationOnce(async (_url, _secret, req) => {
          serverDone = pos + 1;
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHN,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Fix");
      await clickButton("Name unclear");

      if (mode === "failed") {
        expect(host.textContent).toContain("Check saved status");
      }

      // Ordinary 10-minute session renewal for the same account and role.
      mockSecret = "owner-secret-2";
      await renderPage();

      // List invalidation returned the player to the inbox.
      expect(host.textContent).toContain(pos === total ? "View summary" : "Continue");

      // Reopen via Continue or View summary.
      await clickButton(pos === total ? "View summary" : "Continue");

      // Resolve any stale pre-renewal detail promise to prove it cannot overwrite state.
      if (pendingDetailHolder.resolve) {
        const settle = pendingDetailHolder.resolve;
        await act(async () => {
          settle(buildDetail(pos - 1));
        });
      }

      expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
      expect(write).toHaveBeenCalledTimes(1);
      if (pos === total) {
        expect(host.textContent).toContain(`${total} of ${total} cards finished`);
      } else {
        expect(host.textContent).toContain(`Paperport NNSRN ${pos + 1}`);
        await clickButton("Keep");
        expect(write).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Your new note was not saved.");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([
  { caseName: "different_grader" as const },
  { caseName: "different_batch" as const },
  { caseName: "mismatched_digest" as const },
])(
  "note_not_saved warning is dropped on renewal when guard fails ($caseName)",
  async ({ caseName }) => {
    const BATCH_A = `label-guess-ideas-v1-nns-neg-a-${caseName}`;
    const BATCH_B = `label-guess-ideas-v1-nns-neg-b-${caseName}`;
    let activeGrader = "Helper";
    let serverDoneA = 7;
    let failNextDetail = false;
    let corruptDigest = false;
    mockSecret = "owner-secret-1";
    window.history.replaceState({}, "", `/grade/label?batch=${BATCH_A}`);

    const makeItem = (prefix: string, p: number) => ({
      item_key: `fun:kalshi:${prefix}-${p}`,
      position: p,
      kind: "keep_fix_drop",
      prompt: "Would you want to guess the chance?",
      card: {
        title: `Will it snow at Paperport ${prefix} ${p}?`,
        category: "weather",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: "From the archive.",
      },
    });

    read.mockImplementation(async (path: string) => {
      if (path.startsWith(batchesPath(true))) {
        return {
          grader: activeGrader,
          batches: [
            { ...EXTRA_META, batch_id: BATCH_A, total_items: 40, completed_count: serverDoneA },
            ...(caseName === "different_batch"
              ? [{ ...EXTRA_META, batch_id: BATCH_B, title: "Other Set", short_label: "Other Set", start_here: false, total_items: 40, completed_count: 2 }]
              : []),
          ],
        };
      }
      if (path === batchDetailPath(BATCH_A)) {
        if (failNextDetail) {
          failNextDetail = false;
          throw new Error("Interrupted detail read");
        }
        return {
          ...EXTRA_META,
          batch_id: BATCH_A,
          grader: activeGrader,
          total_items: 40,
          completed_count: serverDoneA,
          already_completed: serverDoneA,
          examples: [],
          instructions: ["Great and Keep stay separate."],
          choices: CHOICES,
          items: [makeItem("nega", serverDoneA + 1)],
          counted_answers: serverDoneA >= 8 ? { "fun:kalshi:nega-8": "fix" } : {},
          counted_title_sha256:
            serverDoneA >= 8
              ? {
                  "fun:kalshi:nega-8": corruptDigest
                    ? sha256Hex("Different card wording?")
                    : sha256Hex("Will it snow at Paperport nega 8?"),
                }
              : {},
        };
      }
      if (path === batchDetailPath(BATCH_B)) {
        return {
          ...EXTRA_META,
          batch_id: BATCH_B,
          grader: activeGrader,
          total_items: 40,
          completed_count: 2,
          already_completed: 2,
          examples: [],
          instructions: ["Great and Keep stay separate."],
          choices: CHOICES,
          items: [makeItem("negb", 3)],
          counted_answers: {},
          counted_title_sha256: {},
        };
      }
      return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
    });
    write.mockImplementationOnce(async (_url, _secret, req) => {
      serverDoneA = 8;
      failNextDetail = true;
      const body = JSON.parse(String(req.body));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          status: "ok",
          batch_id: BATCH_A,
          surface: SURFACE,
          grader: "Helper",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          already_saved: true,
          note_not_saved: true,
        }),
      };
    });

    await renderPage();
    await clickButton("Continue");
    await dismissGuideIfShown();
    await clickButton("Fix");
    await clickButton("Name unclear");
    expect(host.textContent).toContain("Check saved status");

    if (caseName === "different_grader") {
      activeGrader = "OtherHelper";
    } else if (caseName === "mismatched_digest") {
      corruptDigest = true;
    }

    mockSecret = "owner-secret-2";
    await renderPage();

    if (caseName === "different_batch") {
      const otherBtn = Array.from(host.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Other Set"),
      );
      if (!otherBtn) throw new Error("Other Set selector not found");
      await act(async () => {
        otherBtn.click();
      });
    }
    await clickButton("Continue");
    await dismissGuideIfShown();

    expect(host.textContent).not.toContain("Your new note was not saved.");
  },
);

test.each([
  { role: "owner" as const, pos: 8, total: 40, timing: "before_reopen" as const },
  { role: "owner" as const, pos: 8, total: 40, timing: "after_reopen" as const },
  { role: "owner" as const, pos: 38, total: 40, timing: "before_reopen" as const },
  { role: "owner" as const, pos: 38, total: 40, timing: "after_reopen" as const },
  { role: "owner" as const, pos: 40, total: 40, timing: "before_reopen" as const },
  { role: "owner" as const, pos: 40, total: 40, timing: "after_reopen" as const },
  { role: "labeler" as const, pos: 8, total: 40, timing: "before_reopen" as const },
  { role: "labeler" as const, pos: 8, total: 40, timing: "after_reopen" as const },
  { role: "labeler" as const, pos: 38, total: 40, timing: "before_reopen" as const },
  { role: "labeler" as const, pos: 38, total: 40, timing: "after_reopen" as const },
  { role: "labeler" as const, pos: 40, total: 40, timing: "before_reopen" as const },
  { role: "labeler" as const, pos: 40, total: 40, timing: "after_reopen" as const },
])(
  "held note_not_saved save reply arriving after same-account renewal keeps warning ($role, pos $pos/$total, $timing)",
  async ({ role, pos, total, timing }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHH = `label-guess-ideas-v1-nns-held-${role}-${pos}-${timing}`;
      const graderName = "Helper";
      const makeItem = (p: number) => ({
        item_key: `fun:kalshi:nnsh-${p}`,
        position: p,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport NNSH ${p}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      let serverDone = pos - 1;
      const heldHolder: { resolve: ((val: unknown) => void) | null } = { resolve: null };
      let firstSubmittedBody: { item_key: string; position: number; answer: string } | null = null;
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHH}`);

      const buildDetail = (done: number) => {
        const items =
          done >= total
            ? []
            : [makeItem(done + 1), ...(done + 2 <= total ? [makeItem(done + 2)] : [])];
        const counted: Record<string, string> = {};
        const digests: Record<string, string> = {};
        if (done >= pos) {
          counted[`fun:kalshi:nnsh-${pos}`] = "fix";
          digests[`fun:kalshi:nnsh-${pos}`] = sha256Hex(`Will it snow at Paperport NNSH ${pos}?`);
        }
        if (done >= pos + 1) {
          counted[`fun:kalshi:nnsh-${pos + 1}`] = "keep";
          digests[`fun:kalshi:nnsh-${pos + 1}`] = sha256Hex(`Will it snow at Paperport NNSH ${pos + 1}?`);
        }
        return {
          ...EXTRA_META,
          batch_id: BATCHH,
          grader: graderName,
          total_items: total,
          completed_count: done,
          already_completed: done,
          examples: [],
          instructions: ["Great and Keep stay separate."],
          choices: CHOICES,
          items,
          counted_answers: counted,
          counted_title_sha256: digests,
        };
      };

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHH, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHH)) {
          return buildDetail(serverDone);
        }
        if (path === batchSummaryPath(BATCHH)) {
          const baseSummary = buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHH, total_items: total, completed_count: total },
            graderName,
            0,
            total,
            BATCHH,
          );
          return {
            ...baseSummary,
            keep_count: total - 1,
            answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            labelers: baseSummary.labelers.map((row) => ({
              ...row,
              keep_count: total - 1,
              answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            })),
            ideas_summary: {
              ...baseSummary.ideas_summary,
              counts: { great: 0, plain_keep: total - 1, fix: 1, dull: 0, drop: 0 },
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write
        .mockImplementationOnce(async (_url, _secret, req) => {
          firstSubmittedBody = JSON.parse(String(req.body));
          serverDone = pos;
          return new Promise((resolve) => {
            heldHolder.resolve = resolve;
          });
        })
        .mockImplementationOnce(async (_url, _secret, req) => {
          serverDone = pos + 1;
          const body = JSON.parse(String(req.body));
          return {
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHH,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
            }),
          };
        });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Fix");
      await clickButton("Name unclear");

      expect(heldHolder.resolve).not.toBeNull();
      expect(firstSubmittedBody).not.toBeNull();

      // Ordinary 10-minute session renewal arrives while the save POST is still held.
      mockSecret = "owner-secret-2";
      await renderPage();
      if (pos === total) {
        const archive = host.querySelector('[data-testid="label-inbox-archive"] summary') as HTMLElement | null;
        if (archive) {
          await act(async () => {
            archive.click();
          });
        }
        const finishedBtn = Array.from(host.querySelectorAll('[data-testid="label-inbox-finished"] button')).find(
          (b) => (b.textContent ?? "").includes("Done"),
        ) as HTMLButtonElement | undefined;
        expect(finishedBtn).toBeDefined();
        await act(async () => {
          finishedBtn!.click();
        });
      }
      expect(host.textContent).toContain(pos === total ? "View summary" : "Continue");

      const deliverHeld200 = async () => {
        const settle = heldHolder.resolve!;
        const body = firstSubmittedBody!;
        await act(async () => {
          settle({
            ok: true,
            status: 200,
            json: async () => ({
              status: "ok",
              batch_id: BATCHH,
              surface: SURFACE,
              grader: graderName,
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
              already_saved: true,
              note_not_saved: true,
            }),
          });
        });
      };

      if (timing === "before_reopen") {
        await deliverHeld200();
        await clickButton(pos === total ? "View summary" : "Continue");
      } else {
        await clickButton(pos === total ? "View summary" : "Continue");
        await deliverHeld200();
      }

      expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
      expect(write).toHaveBeenCalledTimes(1);
      if (pos === total) {
        expect(host.textContent).toContain(`${total} of ${total} cards finished`);
      } else {
        expect(host.textContent).toContain(`Paperport NNSH ${pos + 1}`);
        await clickButton("Keep");
        expect(write).toHaveBeenCalledTimes(2);
        expect(host.textContent).not.toContain("Your new note was not saved.");
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test.each([{ role: "owner" as const }, { role: "labeler" as const }])(
  "stale 39 summary rejection keeps note_not_saved warning for Retry summary ($role)",
  async ({ role }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const BATCHS = `label-guess-ideas-v1-nns-sumretry-${role}`;
      const graderName = "Helper";
      const total = 40;
      const makeItem = (p: number) => ({
        item_key: `fun:kalshi:nnss-${p}`,
        position: p,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport NNSS ${p}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      let serverDone = 39;
      let summaryAttempts = 0;
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHS}`);

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHS, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHS)) {
          return {
            ...EXTRA_META,
            batch_id: BATCHS,
            grader: graderName,
            total_items: total,
            completed_count: serverDone,
            already_completed: serverDone,
            examples: [],
            instructions: ["Great and Keep stay separate."],
            choices: CHOICES,
            items: serverDone >= total ? [] : [makeItem(total)],
            counted_answers: serverDone >= total ? { "fun:kalshi:nnss-40": "fix" } : {},
            counted_title_sha256:
              serverDone >= total
                ? { "fun:kalshi:nnss-40": sha256Hex("Will it snow at Paperport NNSS 40?") }
                : {},
          };
        }
        if (path === batchSummaryPath(BATCHS)) {
          summaryAttempts += 1;
          if (summaryAttempts === 1) {
            return buildIdeasSummaryPayload(
              { ...EXTRA_META, batch_id: BATCHS, total_items: total, completed_count: 39 },
              graderName,
              0,
              39,
              BATCHS,
            );
          }
          const baseSummary = buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHS, total_items: total, completed_count: total },
            graderName,
            0,
            total,
            BATCHS,
          );
          return {
            ...baseSummary,
            keep_count: total - 1,
            answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            labelers: baseSummary.labelers.map((row) => ({
              ...row,
              keep_count: total - 1,
              answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            })),
            ideas_summary: {
              ...baseSummary.ideas_summary,
              counts: { great: 0, plain_keep: total - 1, fix: 1, dull: 0, drop: 0 },
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });
      write.mockImplementationOnce(async (_url, _secret, req) => {
        serverDone = 40;
        const body = JSON.parse(String(req.body));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: BATCHS,
            surface: SURFACE,
            grader: graderName,
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            already_saved: true,
            note_not_saved: true,
          }),
        };
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Fix");
      await clickButton("Name unclear");

      expect(host.textContent).toContain("Could not verify completion.");
      expect(host.textContent).toContain("Retry summary");

      await clickButton("Retry summary");
      expect(summaryAttempts).toBe(2);
      expect(host.textContent).toContain("40 of 40 cards finished");
      expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
      expect(write).toHaveBeenCalledTimes(1);
    } finally {
      mockAccess = prevAccess;
    }
  },
);

test("held note_not_saved save reply is dropped when renewal changes account", async () => {
  const BATCHG = "label-guess-ideas-v1-nns-held-other-grader";
  let activeGrader = "Helper";
  let serverDone = 7;
  const heldHolder: { resolve: ((val: unknown) => void) | null } = { resolve: null };
  let firstBody: { item_key: string; position: number; answer: string } | null = null;
  mockSecret = "owner-secret-1";
  window.history.replaceState({}, "", `/grade/label?batch=${BATCHG}`);

  read.mockImplementation(async (path: string) => {
    if (path.startsWith(batchesPath(true))) {
      return {
        grader: activeGrader,
        batches: [{ ...EXTRA_META, batch_id: BATCHG, total_items: 40, completed_count: serverDone }],
      };
    }
    if (path === batchDetailPath(BATCHG)) {
      return {
        ...EXTRA_META,
        batch_id: BATCHG,
        grader: activeGrader,
        total_items: 40,
        completed_count: serverDone,
        already_completed: serverDone,
        examples: [],
        instructions: ["Great and Keep stay separate."],
        choices: CHOICES,
        items: [
          {
            item_key: `fun:kalshi:nnshg-${serverDone + 1}`,
            position: serverDone + 1,
            kind: "keep_fix_drop",
            prompt: "Would you want to guess the chance?",
            card: {
              title: `Will it snow at Paperport NNSHG ${serverDone + 1}?`,
              category: "weather",
              date_line: "",
              layout: "bare",
              preview_rows: [],
              what_to_check: [],
              footer_note: "From the archive.",
            },
          },
        ],
        counted_answers: serverDone >= 8 ? { "fun:kalshi:nnshg-8": "fix" } : {},
        counted_title_sha256:
          serverDone >= 8
            ? { "fun:kalshi:nnshg-8": sha256Hex("Will it snow at Paperport NNSHG 8?") }
            : {},
      };
    }
    return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
  });
  write.mockImplementationOnce(async (_url, _secret, req) => {
    firstBody = JSON.parse(String(req.body));
    serverDone = 8;
    return new Promise((resolve) => {
      heldHolder.resolve = resolve;
    });
  });

  await renderPage();
  await clickButton("Continue");
  await dismissGuideIfShown();
  await clickButton("Fix");
  await clickButton("Name unclear");

  activeGrader = "OtherHelper";
  mockSecret = "owner-secret-2";
  await renderPage();

  const settle = heldHolder.resolve!;
  const body = firstBody!;
  await act(async () => {
    settle({
      ok: true,
      status: 200,
      json: async () => ({
        status: "ok",
        batch_id: BATCHG,
        surface: SURFACE,
        grader: "Helper",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
        already_saved: true,
        note_not_saved: true,
      }),
    });
  });

  await clickButton("Continue");
  await dismissGuideIfShown();
  expect(host.textContent).not.toContain("Your new note was not saved.");
});

test.each([
  { role: "owner" as const, pos: 8, timing: "late_before_reopen" as const, attr: "wrong_grader" as const },
  { role: "owner" as const, pos: 8, timing: "late_after_reopen" as const, attr: "omitted_grader" as const },
  { role: "owner" as const, pos: 8, timing: "late_after_reopen" as const, attr: "wrong_surface" as const },
  { role: "labeler" as const, pos: 40, timing: "late_before_reopen" as const, attr: "wrong_grader" as const },
  { role: "labeler" as const, pos: 40, timing: "late_after_reopen" as const, attr: "omitted_grader" as const },
  { role: "labeler" as const, pos: 40, timing: "late_before_reopen" as const, attr: "wrong_surface" as const },
  { role: "owner" as const, pos: 8, timing: "immediate" as const, attr: "wrong_grader" as const },
  { role: "labeler" as const, pos: 40, timing: "immediate" as const, attr: "omitted_grader" as const },
  { role: "owner" as const, pos: 40, timing: "immediate" as const, attr: "wrong_surface" as const },
  { role: "labeler" as const, pos: 8, timing: "late_after_reopen" as const, attr: "matching_valid" as const },
])(
  "receipt attribution check gates note_not_saved ($role, pos $pos/40, $timing, $attr)",
  async ({ role, pos, timing, attr }) => {
    const prevAccess = mockAccess;
    mockAccess = role;
    try {
      const total = 40;
      const BATCHA = `label-guess-ideas-v1-attr-${role}-${pos}-${timing}-${attr}`;
      const graderName = "Helper";
      const makeItem = (p: number) => ({
        item_key: `fun:kalshi:attr-${p}`,
        position: p,
        kind: "keep_fix_drop",
        prompt: "Would you want to guess the chance?",
        card: {
          title: `Will it snow at Paperport ATTR ${p}?`,
          category: "weather",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: "From the archive.",
        },
      });
      let serverDone = pos - 1;
      const heldHolder: { resolve: ((val: unknown) => void) | null } = { resolve: null };
      let firstBody: { item_key: string; position: number; answer: string } | null = null;
      mockSecret = "owner-secret-1";
      window.history.replaceState({}, "", `/grade/label?batch=${BATCHA}`);

      read.mockImplementation(async (path: string) => {
        if (path.startsWith(batchesPath(true))) {
          return {
            grader: graderName,
            batches: [{ ...EXTRA_META, batch_id: BATCHA, total_items: total, completed_count: serverDone }],
          };
        }
        if (path === batchDetailPath(BATCHA)) {
          const items =
            serverDone >= total
              ? []
              : [makeItem(serverDone + 1), ...(serverDone + 2 <= total ? [makeItem(serverDone + 2)] : [])];
          const counted: Record<string, string> = {};
          const digests: Record<string, string> = {};
          if (serverDone >= pos) {
            counted[`fun:kalshi:attr-${pos}`] = "fix";
            digests[`fun:kalshi:attr-${pos}`] = sha256Hex(`Will it snow at Paperport ATTR ${pos}?`);
          }
          return {
            ...EXTRA_META,
            batch_id: BATCHA,
            grader: graderName,
            total_items: total,
            completed_count: serverDone,
            already_completed: serverDone,
            examples: [],
            instructions: ["Great and Keep stay separate."],
            choices: CHOICES,
            items,
            counted_answers: counted,
            counted_title_sha256: digests,
          };
        }
        if (path === batchSummaryPath(BATCHA)) {
          const baseSummary = buildIdeasSummaryPayload(
            { ...EXTRA_META, batch_id: BATCHA, total_items: total, completed_count: total },
            graderName,
            0,
            total,
            BATCHA,
          );
          return {
            ...baseSummary,
            keep_count: total - 1,
            answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            labelers: baseSummary.labelers.map((row) => ({
              ...row,
              keep_count: total - 1,
              answer_counts: { great: 0, keep: total - 1, fix: 1, dull: 0, drop: 0 },
            })),
            ideas_summary: {
              ...baseSummary.ideas_summary,
              counts: { great: 0, plain_keep: total - 1, fix: 1, dull: 0, drop: 0 },
            },
          };
        }
        return { items: [], counts: { total: 0, graded: 0, held: 0 }, total: 0, graded: 0, rows: [] };
      });

      const makeReceiptPayload = (body: { item_key: string; position: number; answer: string }) => {
        const base: Record<string, unknown> = {
          status: "ok",
          batch_id: BATCHA,
          surface: attr === "wrong_surface" ? "other_surface" : SURFACE,
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          already_saved: true,
          note_not_saved: true,
        };
        if (attr === "wrong_grader") {
          base.grader = "OtherHelper";
        } else if (attr !== "omitted_grader") {
          base.grader = graderName;
        }
        return base;
      };

      write.mockImplementationOnce(async (_url, _secret, req) => {
        firstBody = JSON.parse(String(req.body));
        serverDone = pos;
        if (timing === "immediate") {
          return {
            ok: true,
            status: 200,
            json: async () => makeReceiptPayload(firstBody!),
          };
        }
        return new Promise((resolve) => {
          heldHolder.resolve = resolve;
        });
      });

      await renderPage();
      await clickButton("Continue");
      await dismissGuideIfShown();
      await clickButton("Fix");
      await clickButton("Name unclear");

      if (timing !== "immediate") {
        mockSecret = "owner-secret-2";
        await renderPage();
        const settle = async () => {
          const resolve = heldHolder.resolve!;
          await act(async () => {
            resolve({
              ok: true,
              status: 200,
              json: async () => makeReceiptPayload(firstBody!),
            });
          });
        };
        if (timing === "late_before_reopen") {
          await settle();
          await clickButton(pos === total ? "View summary" : "Continue");
        } else {
          await clickButton(pos === total ? "View summary" : "Continue");
          await settle();
        }
      }

      expect(write).toHaveBeenCalledTimes(1);
      if (attr === "matching_valid") {
        expect(host.textContent).toContain("Already saved as Fix. Your new note was not saved.");
      } else {
        expect(host.textContent).not.toContain("Your new note was not saved.");
      }
      if (timing === "immediate") {
        // Standalone reconciles via verified GET without warning; combined with #16276 rejects the receipt outright.
        const rejected = host.textContent?.includes("Could not verify this answer.") ?? false;
        const reconciled =
          pos === total
            ? host.textContent?.includes(`${total} of ${total} cards finished`) ?? false
            : host.textContent?.includes(`Paperport ATTR ${pos + 1}`) ?? false;
        expect(rejected || reconciled).toBe(true);
      } else if (pos === total) {
        expect(host.textContent).toContain(`${total} of ${total} cards finished`);
      } else {
        expect(host.textContent).toContain(`Paperport ATTR ${pos + 1}`);
      }
    } finally {
      mockAccess = prevAccess;
    }
  },
);
