/** @jest-environment jsdom */
/**
 * #16276 / Checker 7903254878 / Coordinator 7903301874:
 * Verify identity at the actual write boundary when AdminAuthProvider refreshes
 * the token before React's displayed uid key remounts and while the background
 * listing refresh is still pending.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchDetailPath } from "@/lib/ranking/unifiedLabelSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockAuth = {
  mode: "account" as const,
  accessLevel: "owner" as "owner" | "labeler",
  secret: "tok-acct-1",
  email: null as string | null,
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: "acct-1" } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockAuth,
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

const RETRO_BATCH_ID = "label-pair-retro-2020-01-15-test";
const EXTRA_BATCH_ID = "label-guess-ideas-v1-test";
const SURFACE = "label_triage";
const TEST_ASSIGNMENT_SHA = "a".repeat(64);
const SINGLE_ITEM_KEY = `retro:v1:${"1".padStart(16, "0")}:single:${"a".padStart(24, "a")}`;
const PAIR_ITEM_KEY = `retro:v1:${"101".padStart(16, "0")}:pair:${"b".padStart(24, "b")}`;
const EXTRA_ITEM_KEY = "ideas-item-01";
const CHOICES = [
  { value: "great", label: "Great", hint: "Standout card." },
  { value: "keep", label: "Keep", hint: "Good as it is." },
  { value: "fix", label: "Fix", hint: "Needs better words." },
  { value: "dull", label: "Dull", hint: "Not interesting." },
  { value: "drop", label: "Drop", hint: "Wrong or broken." },
];
const PAIR_CHOICES = [
  { value: "great", label: "Great", hint: "Standout pair." },
  { value: "keep", label: "Keep", hint: "Good together." },
  { value: "fix", label: "Fix", hint: "Needs better words." },
  { value: "dull", label: "Dull", hint: "Not interesting." },
  { value: "drop", label: "Drop", hint: "Wrong or broken." },
];

const flush = async (n = 8) => {
  for (let i = 0; i < n; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
};

function makeSingleItem() {
  return {
    item_key: SINGLE_ITEM_KEY,
    position: 1,
    kind: "keep_fix_drop",
    prompt: "Would this be fun to play?",
    card: {
      title: "Will Harbor Club announce a new arena?",
      category: "sports",
      date_line: "",
      layout: "bare",
      preview_rows: [],
      what_to_check: [],
      footer_note: null,
    },
  };
}

function makePairItem() {
  return {
    item_key: PAIR_ITEM_KEY,
    position: 1,
    kind: "compare_pair",
    prompt: "Would these be fun together?",
    card: {
      layout: "fun_pair",
      context_line: "",
      what_to_check: [],
      card_a: { label: "A", title: "Pair left fixture", layout: "bare", preview_rows: [] },
      card_b: { label: "B", title: "Pair right fixture", layout: "bare", preview_rows: [] },
    },
  };
}

function makeRetroDetail(kind: "single" | "pair") {
  return {
    batch_id: RETRO_BATCH_ID,
    surface: SURFACE,
    question_kind: kind === "single" ? "keep_fix_drop" : "compare_pair",
    title: "Retro test · 1",
    short_label: "Retro test",
    total_items: 1,
    completed_count: 0,
    already_completed: 0,
    example_count: 0,
    used_for: "Test.",
    start_here: true,
    grader: "user:101",
    assignment_sha256: TEST_ASSIGNMENT_SHA,
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: kind === "single" ? CHOICES : PAIR_CHOICES,
    items: [kind === "single" ? makeSingleItem() : makePairItem()],
  };
}

function makeExtraDetail() {
  return {
    batch_id: EXTRA_BATCH_ID,
    surface: SURFACE,
    question_kind: "keep_fix_drop",
    title: "Extra test · 1",
    short_label: "Extra test",
    total_items: 1,
    completed_count: 0,
    already_completed: 0,
    example_count: 0,
    used_for: "Test.",
    start_here: true,
    grader: "user:101",
    examples: [],
    instructions: ["Great and Keep stay separate."],
    choices: CHOICES,
    items: [
      {
        item_key: EXTRA_ITEM_KEY,
        position: 1,
        kind: "keep_fix_drop",
        prompt: "Rate this card.",
        card: {
          title: "Will Pine City host the final?",
          category: "sports",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: null,
        },
      },
    ],
  };
}

function clickButton(container: HTMLElement, text: string) {
  const btn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.trim().startsWith(text),
  );
  if (!btn) {
    throw new Error(
      `Button not found: ${text}. Screen: ${container.textContent?.slice(0, 300)} | Buttons: ${Array.from(
        container.querySelectorAll("button"),
      )
        .map((b) => JSON.stringify(b.textContent?.trim()))
        .join(", ")}`,
    );
  }
  btn.click();
}

async function openBatch(container: HTMLElement, root: Root, batchId: string) {
  window.history.replaceState({}, "", `/grade/label?batch=${batchId}`);
  await act(async () => {
    root.render(React.createElement(LabelPage));
  });
  await flush(10);
  const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
    (b.textContent?.trim() ?? "").startsWith("Start cards"),
  );
  if (!openBtn) {
    throw new Error(
      `Start cards not found for ${batchId}. Screen: ${container.textContent?.slice(0, 300)}`,
    );
  }
  await act(async () => {
    openBtn.click();
  });
  await flush(10);
  for (let i = 0; i < 4; i++) {
    const sb = Array.from(container.querySelectorAll("button")).find((b) =>
      /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
    );
    if (!sb) break;
    await act(async () => {
      sb.click();
    });
    await flush(6);
  }
}

function makeListingReader(
  detailPathMatch: string,
  detailFactory: () => unknown,
  batchSummary: Record<string, unknown>,
) {
  let holdBackground = false;
  let heldResolves: Array<() => void> = [];
  const makeList = (token?: string) => ({
    grader: token === "tok-acct-2" ? "user:202" : "user:101",
    batches: [batchSummary],
  });
  const impl = async (url: string, token?: string) => {
    if (url === detailPathMatch || url.includes(`/batch/${batchSummary.batch_id}`)) {
      return detailFactory();
    }
    if (url.includes("/api/admin/ranking/label/batches") && token === "tok-acct-2" && holdBackground) {
      return new Promise((resolve) => {
        heldResolves.push(() => resolve(makeList(token)));
      });
    }
    return makeList(token);
  };
  return {
    impl,
    armPendingBackgroundSwap: () => {
      holdBackground = true;
    },
    resolveLatestHeld: () => {
      const fn = heldResolves.pop();
      if (fn) fn();
    },
    releaseBackgroundSwaps: () => {
      holdBackground = false;
      const pending = heldResolves;
      heldResolves = [];
      for (const fn of pending) fn();
    },
  };
}

describe("#16276 write-boundary account verification on token change", () => {
  let container: HTMLDivElement;
  let root: Root | null;

  beforeEach(() => {
    mockAuth.secret = "tok-acct-1";
    localStorage.clear();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    jest.clearAllMocks();
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    container.remove();
  });

  it("blocks Extra card POST with 0 writes when token swaps to account 2 while background listing refresh is pending", async () => {
    const reader = makeListingReader(batchDetailPath(EXTRA_BATCH_ID), makeExtraDetail, {
      batch_id: EXTRA_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Extra test · 1",
      short_label: "Extra test",
      total_items: 1,
      completed_count: 0,
      example_count: 0,
      used_for: "Test.",
      start_here: true,
    });
    read.mockImplementation(reader.impl);

    await openBatch(container, root!, EXTRA_BATCH_ID);
    reader.armPendingBackgroundSwap();
    mockAuth.secret = "tok-acct-2";
    await act(async () => {
      root!.render(React.createElement(LabelPage));
    });
    await flush(4);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(4);
    expect(write).toHaveBeenCalledTimes(0);
    await act(async () => {
      reader.resolveLatestHeld();
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(0);
    expect(container.textContent).toContain("Account changed. Reopen this set from your inbox.");
    await act(async () => {
      reader.releaseBackgroundSwaps();
    });
    await flush(2);
  });

  it("blocks retrospective single POST with 0 writes when token swaps to account 2 while listing refresh is pending, and allows same-account token renewal", async () => {
    const reader = makeListingReader(
      batchDetailPath(RETRO_BATCH_ID),
      () => makeRetroDetail("single"),
      {
        batch_id: RETRO_BATCH_ID,
        surface: SURFACE,
        question_kind: "keep_fix_drop",
        title: "Retro test · 1",
        short_label: "Retro test",
        total_items: 1,
        completed_count: 0,
        example_count: 0,
        used_for: "Test.",
        start_here: true,
      },
    );
    read.mockImplementation(reader.impl);

    await openBatch(container, root!, RETRO_BATCH_ID);
    reader.armPendingBackgroundSwap();
    mockAuth.secret = "tok-acct-2";
    await act(async () => {
      root!.render(React.createElement(LabelPage));
    });
    await flush(4);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(4);
    expect(write).toHaveBeenCalledTimes(0);
    await act(async () => {
      reader.resolveLatestHeld();
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(0);
    expect(container.textContent).toContain("Account changed. Reopen this set from your inbox.");
    await act(async () => {
      reader.releaseBackgroundSwaps();
    });
    await flush(2);

    // Same-account token renewal succeeds and sends exactly 1 POST under the renewed token
    mockAuth.secret = "tok-acct-1";
    await openBatch(container, root!, RETRO_BATCH_ID);
    mockAuth.secret = "tok-acct-1-renewed";
    await act(async () => {
      root!.render(React.createElement(LabelPage));
    });
    await flush(4);
    write.mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => "",
      json: async () => ({
        status: "ok",
        batch_id: RETRO_BATCH_ID,
        surface: SURFACE,
        item_key: SINGLE_ITEM_KEY,
        position: 1,
        answer: "keep",
        grader: "user:101",
        expert: true,
      }),
    } as unknown as Response);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(write.mock.calls[0][1]).toBe("tok-acct-1-renewed");
  });

  it("blocks whole pair POST with 0 writes when token swaps to account 2 while background listing refresh is pending", async () => {
    const reader = makeListingReader(
      batchDetailPath(RETRO_BATCH_ID),
      () => makeRetroDetail("pair"),
      {
        batch_id: RETRO_BATCH_ID,
        surface: SURFACE,
        question_kind: "compare_pair",
        title: "Retro test · 1",
        short_label: "Retro test",
        total_items: 1,
        completed_count: 0,
        example_count: 0,
        used_for: "Test.",
        start_here: true,
      },
    );
    read.mockImplementation(reader.impl);

    await openBatch(container, root!, RETRO_BATCH_ID);
    reader.armPendingBackgroundSwap();
    mockAuth.secret = "tok-acct-2";
    await act(async () => {
      root!.render(React.createElement(LabelPage));
    });
    await flush(4);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(4);
    expect(write).toHaveBeenCalledTimes(0);
    await act(async () => {
      reader.resolveLatestHeld();
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(0);
    expect(container.textContent).toContain("Account changed. Reopen this set from your inbox.");
    await act(async () => {
      reader.releaseBackgroundSwaps();
    });
    await flush(2);
  });

  it("blocks obsolete private draft reported by the verification read on same-account renewal and preserves note (Checker 7903916432)", async () => {
    const PD_BATCH_ID = "label-drafts-test-50";
    const makePdDetail = (completed: number) => ({
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · test-50",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: completed,
      already_completed: completed,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: Array.from({ length: 50 - completed }, (_, i) => ({
        item_key: `draft-item-${completed + i + 1}`,
        position: completed + i + 1,
        kind: "keep_fix_drop",
        prompt: "Rate this card.",
        card: {
          title: `Will Harbor Club ${completed + i + 1} announce a new arena?`,
          category: "sports",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: null,
        },
      })),
    });
    const setInputValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    const cases = [
      { completed: 0, verifyBatches: [] },
      { completed: 0, verifyBatches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 50, example_count: 0, used_for: "Private test.", start_here: true }] },
      { completed: 0, verifyBatches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 1, example_count: 0, used_for: "Private test.", start_here: true }] },
      { completed: 24, verifyBatches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 25, example_count: 0, used_for: "Private test.", start_here: true }] },
    ];

    for (const c of cases) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      let returnObsoleteOnVerify = false;
      let holdBg = false;
      let held: Array<() => void> = [];
      read.mockImplementation(async (url: string, token?: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return makePdDetail(c.completed);
        }
        if (url.includes("/api/admin/ranking/label/batches") && token === "tok-acct-1-renewed") {
          if (holdBg) {
            holdBg = false;
            return new Promise((resolve) => {
              held.push(() =>
                resolve({
                  grader: "user:101",
                  batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: c.completed, example_count: 0, used_for: "Private test.", start_here: true }],
                }),
              );
            });
          }
          if (returnObsoleteOnVerify) {
            return { grader: "user:101", batches: c.verifyBatches };
          }
        }
        return {
          grader: "user:101",
          batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: c.completed, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }
      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) { await act(async () => { addLink.click(); }); await flush(4); }
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => { setInputValue(noteInput, "Keep this note"); });

      // Same-account token renewal with background refresh held; verification read returns obsolete batch
      holdBg = true;
      returnObsoleteOnVerify = true;
      mockAuth.secret = "tok-acct-1-renewed";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(0);
      expect(noteInput.value).toBe("Keep this note");
      expect(container.textContent).toContain("Could not verify your account for this set. Reload the inbox before saving.");
      await act(async () => { for (const fn of held) fn(); });
      await flush(2);
    }
  });

  it("blocks write when a second renewal and newer different-grader inbox arrive while verification read is held (Checker 7903916432)", async () => {
    const PD_BATCH_ID = "label-drafts-test-race";
    const pdBatchSummary = {
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · race",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: 0,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
    };
    const pdDetail = {
      ...pdBatchSummary,
      already_completed: 0,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: [
        {
          item_key: "draft-race-1",
          position: 1,
          kind: "keep_fix_drop",
          prompt: "Rate this card.",
          card: {
            title: "Will Harbor Club host a winter race?",
            category: "sports",
            date_line: "",
            layout: "bare",
            preview_rows: [],
            what_to_check: [],
            footer_note: null,
          },
        },
      ],
    };

    let holdToken = "";
    let heldVerify: ((v: unknown) => void) | null = null;
    read.mockImplementation(async (url: string, token?: string) => {
      if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
        return pdDetail;
      }
      if (url.includes("/api/admin/ranking/label/batches") && token === holdToken) {
        return new Promise((resolve) => {
          heldVerify = resolve;
        });
      }
      if (url.includes("/api/admin/ranking/label/batches") && token === "tok-acct-2-after") {
        return { grader: "user:202", batches: [pdBatchSummary] };
      }
      return { grader: "user:101", batches: [pdBatchSummary] };
    });

    window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(10);
    const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent?.trim() ?? "").startsWith("Start cards"),
    );
    await act(async () => { openBtn?.click(); });
    await flush(10);
    for (let i = 0; i < 4; i++) {
      const sb = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
      );
      if (!sb) break;
      await act(async () => { sb.click(); });
      await flush(6);
    }

    // First renewal holds verification read on click
    holdToken = "tok-acct-1-renewed";
    mockAuth.secret = "tok-acct-1-renewed";
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(4);
    await act(async () => { clickButton(container, "Keep"); });
    await flush(4);
    expect(write).toHaveBeenCalledTimes(0);

    // While verification read is held, second renewal swaps to account 2 and newer inbox resolves user:202
    holdToken = "";
    mockAuth.secret = "tok-acct-2-after";
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(8);

    // Release the OLD matching user:101 verification reply -> MUST send 0 POSTs
    await act(async () => {
      heldVerify?.({ grader: "user:101", batches: [pdBatchSummary] });
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(0);
  });

  it("blocks write when ordinary list read removes, resizes to 48, or drops grader while verification read is held at 24/50 (Coordinator 7904523409)", async () => {
    const PD_BATCH_ID = "label-drafts-test-24-50";
    const pdSummary = {
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · 24-50",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: 24,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
    };
    const pdDetail = {
      ...pdSummary,
      already_completed: 24,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: Array.from({ length: 26 }, (_, i) => ({
        item_key: `draft-24-${25 + i}`,
        position: 25 + i,
        kind: "keep_fix_drop",
        prompt: "Rate this card.",
        card: {
          title: `Will Harbor Club ${25 + i} host a winter race?`,
          category: "sports",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: null,
        },
      })),
    };

    const badReplies = [
      { grader: "user:101", batches: [] },
      { grader: "user:101", batches: [{ ...pdSummary, total_items: 48 }] },
      { grader: null, batches: [pdSummary] },
    ];

    for (const badReply of badReplies) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      let holdRenewedList = false;
      let heldRenewed: Array<(v: unknown) => void> = [];
      read.mockImplementation(async (url: string, token?: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return pdDetail;
        }
        if (holdRenewedList && token === "tok-acct-1-renewed" && url.includes("/api/admin/ranking/label/batches")) {
          return new Promise((resolve) => {
            heldRenewed.push(resolve);
          });
        }
        return { grader: "user:101", batches: [pdSummary] };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }

      // Renew same account -> hold ordinary list read; click Keep -> hold independent verification read
      holdRenewedList = true;
      mockAuth.secret = "tok-acct-1-renewed";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(4);
      expect(heldRenewed.length).toBeGreaterThanOrEqual(2);
      const resolveOrdinary = heldRenewed[heldRenewed.length - 2];
      const resolveVerify = heldRenewed[heldRenewed.length - 1];

      // Ordinary list finishes with badReply -> warning appears; then older matching verification resolves at 24/50
      await act(async () => { resolveOrdinary(badReply); });
      await flush(8);
      expect(container.textContent).toContain("This set changed or is no longer open for this account. Return to Labeling to reload.");
      await act(async () => { resolveVerify({ grader: "user:101", batches: [pdSummary] }); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(0);
    }
  });

  it("allows valid next answer at positions 1, 24, and 49 when renewal verification reports new progress before delayed ordinary listing (Coordinator 7904924338, Checker 7905050747)", async () => {
    const PD_BATCH_ID = "label-drafts-test-valid-next";
    for (const savedPos of [1, 24, 49]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      const startCompleted = savedPos - 1;
      const afterCompleted = savedPos;
      const pdSummary = {
        batch_id: PD_BATCH_ID,
        surface: SURFACE,
        question_kind: "keep_fix_drop",
        title: "Daily drafts · next",
        short_label: "Daily drafts",
        total_items: 50,
        completed_count: startCompleted,
        example_count: 0,
        used_for: "Private test.",
        start_here: true,
      };
      const pdDetail = {
        ...pdSummary,
        already_completed: startCompleted,
        grader: "user:101",
        examples: [],
        instructions: [],
        choices: CHOICES,
        items: Array.from({ length: 50 - startCompleted }, (_, i) => ({
          item_key: `draft-next-${savedPos + i}`,
          position: savedPos + i,
          kind: "keep_fix_drop",
          prompt: "Rate this card.",
          card: {
            title: `Will Harbor Club ${savedPos + i} host a race?`,
            category: "sports",
            date_line: "",
            layout: "bare",
            preview_rows: [],
            what_to_check: [],
            footer_note: null,
          },
        })),
      };

      let holdRenewed = false;
      let heldRenewed: Array<(v: unknown) => void> = [];
      read.mockImplementation(async (url: string, token?: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return pdDetail;
        }
        if (holdRenewed && token === "tok-acct-1-renewed" && url.includes("/api/admin/ranking/label/batches")) {
          return new Promise((resolve) => {
            heldRenewed.push(resolve);
          });
        }
        return { grader: "user:101", batches: [pdSummary] };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }

      // 1) Confirm save at savedPos
      write.mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => "",
        json: async () => ({
          status: "ok",
          batch_id: PD_BATCH_ID,
          surface: SURFACE,
          item_key: `draft-next-${savedPos}`,
          position: savedPos,
          answer: "keep",
          grader: "user:101",
          expert: true,
        }),
      } as unknown as Response);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(1);

      // 2) Renew same account (hold ordinary list), click next card (verification held)
      holdRenewed = true;
      mockAuth.secret = "tok-acct-1-renewed";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      write.mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => "",
        json: async () => ({
          status: "ok",
          batch_id: PD_BATCH_ID,
          surface: SURFACE,
          item_key: `draft-next-${savedPos + 1}`,
          position: savedPos + 1,
          answer: "keep",
          grader: "user:101",
          expert: true,
        }),
      } as unknown as Response);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(4);
      expect(heldRenewed.length).toBeGreaterThanOrEqual(2);
      const resolveVerify = heldRenewed[heldRenewed.length - 1];
      const resolveOrdinary = heldRenewed[heldRenewed.length - 2];

      // 3) Verification returns FIRST with correct new progress -> MUST send the valid next answer!
      await act(async () => {
        resolveVerify({
          grader: "user:101",
          batches: [{ ...pdSummary, completed_count: afterCompleted }],
        });
      });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(2);

      // Finish delayed identical listing cleanly
      await act(async () => {
        resolveOrdinary({
          grader: "user:101",
          batches: [{ ...pdSummary, completed_count: afterCompleted }],
        });
      });
      await flush(6);
    }
  });

  it("retains highest confirmed progress through a temporary total shrink (Checker 7905276474)", async () => {
    const PD_BATCH_ID = "label-drafts-test-shrink";
    const cases = [
      { openPos: 50, seenHigh: 50, shrinkCompleted: 48, shrinkTotal: 49 },
      { openPos: 25, seenHigh: 25, shrinkCompleted: 23, shrinkTotal: 24 },
      { openPos: 2, seenHigh: 2, shrinkCompleted: 0, shrinkTotal: 1 },
      { openPos: 50, seenHigh: 50, shrinkCompleted: 49, shrinkTotal: 49 },
      { openPos: 25, seenHigh: 50, shrinkCompleted: 23, shrinkTotal: 24 },
    ];
    for (const c of cases) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      const startCompleted = c.openPos - 1;
      const pdSummary = {
        batch_id: PD_BATCH_ID,
        surface: SURFACE,
        question_kind: "keep_fix_drop",
        title: "Daily drafts · shrink",
        short_label: "Daily drafts",
        total_items: 50,
        completed_count: startCompleted,
        example_count: 0,
        used_for: "Private test.",
        start_here: true,
      };
      const pdDetail = {
        ...pdSummary,
        already_completed: startCompleted,
        grader: "user:101",
        examples: [],
        instructions: [],
        choices: CHOICES,
        items: Array.from({ length: 50 - startCompleted }, (_, i) => ({
          item_key: `draft-shrink-${c.openPos + i}`,
          position: c.openPos + i,
          kind: "keep_fix_drop",
          prompt: "Rate this card.",
          card: {
            title: `Will Harbor Club ${c.openPos + i} host a race?`,
            category: "sports",
            date_line: "",
            layout: "bare",
            preview_rows: [],
            what_to_check: [],
            footer_note: null,
          },
        })),
      };

      let listMode: "normal" | "high" | "shrink" = "normal";
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return pdDetail;
        }
        if (listMode === "high") {
          return { grader: "user:101", batches: [{ ...pdSummary, completed_count: c.seenHigh }] };
        }
        if (listMode === "shrink") {
          return { grader: "user:101", batches: [{ ...pdSummary, completed_count: c.shrinkCompleted, total_items: c.shrinkTotal }] };
        }
        return { grader: "user:101", batches: [pdSummary] };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }

      // 1) Renewal sees higher completion -> blocks
      listMode = "high";
      mockAuth.secret = "tok-acct-1-high";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(8);
      expect(container.textContent).toContain("This set changed or is no longer open for this account. Return to Labeling to reload.");

      // 2) Second renewal temporarily shrinks total below seenHigh -> stays blocked
      listMode = "shrink";
      mockAuth.secret = "tok-acct-1-shrink";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(8);

      // 3) Reload inbox returns stale normal count (startCompleted / 50) -> MUST STAY BLOCKED (0 writes)
      listMode = "normal";
      const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn.click(); });
      await flush(10);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(8);
      expect(write).toHaveBeenCalledTimes(0);
    }
  });

  it("reconciles in-flight matching save receipt and pending final summary when same-account refresh arrives ahead (Checker 7905520759, Coordinator 7905770797)", async () => {
    const PD_BATCH_ID = "label-drafts-test-inflight";
    const makeDetailAt = (completed: number) => ({
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · inflight",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: completed,
      already_completed: completed,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: Array.from({ length: 50 - completed }, (_, i) => ({
        item_key: `draft-inf-${completed + i + 1}`,
        position: completed + i + 1,
        kind: "keep_fix_drop",
        prompt: "Rate this card.",
        card: {
          title: `Will Harbor Club ${completed + i + 1} host a race?`,
          category: "sports",
          date_line: "",
          layout: "bare",
          preview_rows: [],
          what_to_check: [],
          footer_note: null,
        },
      })),
    });

    for (const pos of [1, 24, 49, 50]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      const startCompleted = pos - 1;
      const afterCompleted = pos;
      let listCount = startCompleted;
      let holdList = false;
      let resolveHeldList: ((v: unknown) => void) | null = null;
      let resolveSave: ((v: Response) => void) | null = null;
      let resolveSummary: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return makeDetailAt(startCompleted);
        }
        if (url.includes("/summary")) {
          return new Promise((resolve) => {
            resolveSummary = resolve;
          });
        }
        if (holdList && url.includes("/api/admin/ranking/label/batches")) {
          holdList = false;
          return new Promise((resolve) => {
            resolveHeldList = resolve;
          });
        }
        return {
          grader: "user:101",
          batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · inflight", short_label: "Daily drafts", total_items: 50, completed_count: listCount, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }

      // Hold the save POST, start same-account refresh returning +1 BEFORE receipt resolves
      write.mockImplementationOnce(() => new Promise<Response>((r) => { resolveSave = r; }));
      await act(async () => { clickButton(container, "Keep"); });
      await flush(4);
      listCount = afterCompleted;
      holdList = true;
      mockAuth.secret = "tok-acct-1-renewed";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      await act(async () => {
        resolveHeldList?.({
          grader: "user:101",
          batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · inflight", short_label: "Daily drafts", total_items: 50, completed_count: afterCompleted, example_count: 0, used_for: "Private test.", start_here: true }],
        });
      });
      await flush(6);

      // Now release matching save receipt
      await act(async () => {
        resolveSave?.({
          ok: true,
          status: 200,
          headers: { get: () => null },
          text: async () => "",
          json: async () => ({
            status: "ok",
            batch_id: PD_BATCH_ID,
            surface: SURFACE,
            item_key: `draft-inf-${pos}`,
            position: pos,
            answer: "keep",
            grader: "user:101",
            expert: true,
          }),
        } as unknown as Response);
      });
      await flush(10);

      if (pos === 50) {
        // Simulate same-account refreshes returning 49/50 and 50/50 while final summary is held
        holdList = true;
        mockAuth.secret = "tok-acct-1-renewed-2";
        await act(async () => { root!.render(React.createElement(LabelPage)); });
        await flush(4);
        await act(async () => {
          resolveHeldList?.({
            grader: "user:101",
            batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · inflight", short_label: "Daily drafts", total_items: 50, completed_count: 49, example_count: 0, used_for: "Private test.", start_here: true }],
          });
        });
        await flush(4);
        holdList = true;
        mockAuth.secret = "tok-acct-1-renewed-3";
        await act(async () => { root!.render(React.createElement(LabelPage)); });
        await flush(4);
        await act(async () => {
          resolveHeldList?.({
            grader: "user:101",
            batches: [{ batch_id: PD_BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · inflight", short_label: "Daily drafts", total_items: 50, completed_count: 50, example_count: 0, used_for: "Private test.", start_here: true }],
          });
        });
        await flush(4);
        await act(async () => {
          resolveSummary?.({
            batch_id: PD_BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · inflight",
            short_label: "Daily drafts",
            grader: "user:101",
            grader_expert: true,
            done_count: 50,
            total_items: 50,
            labelers: [{ grader: "user:101", count: 50 }],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            great_count: 0,
            keep_count: 50,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_kept: 0, passed: null },
          });
        });
        await flush(10);
        expect(container.querySelector('[data-testid="label-summary-saved"]')?.textContent).toContain("Saved.");
        expect(write).toHaveBeenCalledTimes(1);
        expect(container.textContent).not.toContain("Could not verify completion.");
      } else {
        expect(container.textContent).toContain(`Will Harbor Club ${pos + 1} host a race?`);
        expect(container.textContent).toContain("1 saved");
        expect(container.textContent).not.toContain("Could not verify your account for this set.");
        expect(container.textContent).not.toContain("This set changed or is no longer open");
      }
    }
  });

  it("preserves unsent note without 'Account changed' when verification read fails or omits grader (Checker 7905706748, Coordinator 7905770797)", async () => {
    const PD_BATCH_ID = "label-drafts-test-verify-outage";
    const pdSummary = {
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · outage",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: 0,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
    };
    const pdDetail = {
      ...pdSummary,
      already_completed: 0,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: [
        {
          item_key: "draft-outage-1",
          position: 1,
          kind: "keep_fix_drop",
          prompt: "Rate this card.",
          card: {
            title: "Will Harbor Club host a summer race?",
            category: "sports",
            date_line: "",
            layout: "bare",
            preview_rows: [],
            what_to_check: [],
            footer_note: null,
          },
        },
      ],
    };
    const setInputValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    for (const mode of ["error", "absent"] as const) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-acct-1";
      let failVerify = false;
      let holdBg = false;
      let resolveBg: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string, token?: string) => {
        if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
          return pdDetail;
        }
        if (token === "tok-acct-1-renewed" && url.includes("/api/admin/ranking/label/batches")) {
          if (holdBg) {
            holdBg = false;
            return new Promise((r) => { resolveBg = r; });
          }
          if (failVerify) {
            if (mode === "error") throw new Error("503 unavailable");
            return { grader: null, batches: [pdSummary] };
          }
        }
        return { grader: "user:101", batches: [pdSummary] };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }
      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) { await act(async () => { addLink.click(); }); await flush(4); }
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => { setInputValue(noteInput, "Preserve unsent note"); });

      holdBg = true;
      failVerify = true;
      mockAuth.secret = "tok-acct-1-renewed";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(0);
      expect(noteInput.value).toBe("Preserve unsent note");
      expect(container.textContent).not.toContain("Account changed.");
      expect(container.textContent).toContain("Could not verify your account for this set. Reload the inbox before saving.");

      // Finish background list and Reload inbox -> verify newly mounted note field & next outgoing POST note
      failVerify = false;
      await act(async () => { resolveBg?.({ grader: "user:101", batches: [pdSummary] }); });
      await flush(4);
      const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn.click(); });
      await flush(10);
      const remountedNote = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      expect(remountedNote).not.toBeNull();
      expect(remountedNote.value).toBe("Preserve unsent note");
      write.mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => "",
        json: async () => ({
          status: "ok",
          batch_id: PD_BATCH_ID,
          surface: SURFACE,
          item_key: "draft-outage-1",
          position: 1,
          answer: "keep",
          grader: "user:101",
          expert: true,
        }),
      } as unknown as Response);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(1);
      expect(JSON.parse(String(write.mock.calls[0][2]?.body)).note).toBe("Preserve unsent note");
    }
  });

  it("refuses summary missing grader/grader_expert and recovers cleanly via Retry summary after transient 503 with session renewal (Coordinator 7906054965, Checker 7906292367)", async () => {
    const PD_BATCH_ID = "label-drafts-test-summary-retry";
    const pdSummary = {
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · final",
      short_label: "Daily drafts",
      total_items: 50,
      completed_count: 49,
      example_count: 0,
      used_for: "Private test.",
      start_here: true,
    };
    const pdDetail = {
      ...pdSummary,
      already_completed: 49,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: [
        {
          item_key: "draft-final-50",
          position: 50,
          kind: "keep_fix_drop",
          prompt: "Rate this card.",
          card: {
            title: "Will Harbor Club host a final race?",
            category: "sports",
            date_line: "",
            layout: "bare",
            preview_rows: [],
            what_to_check: [],
            footer_note: null,
          },
        },
      ],
    };

    const validSummary = {
      batch_id: PD_BATCH_ID,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Daily drafts · final",
      short_label: "Daily drafts",
      grader: "user:101",
      grader_expert: true,
      done_count: 50,
      total_items: 50,
      labelers: [{ grader: "user:101", count: 50 }],
      other_labeler_count: 0,
      peer_overlap_items: 0,
      peer_matched_items: 0,
      peer_agreement_rate: null,
      great_count: 0,
      keep_count: 50,
      answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
      check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_kept: 0, passed: null },
    };

    let summaryCalls = 0;
    let listCompleted = 49;
    let summaryMode: "missing_identity" | "fail_503" | "ok" = "missing_identity";
    read.mockImplementation(async (url: string) => {
      if (url === batchDetailPath(PD_BATCH_ID) || url.includes(`/batch/${PD_BATCH_ID}`)) {
        return pdDetail;
      }
      if (url.includes("/summary")) {
        summaryCalls += 1;
        if (summaryMode === "missing_identity") {
          const { grader: _g, grader_expert: _e, ...rest } = validSummary;
          void _g; void _e;
          return rest;
        }
        if (summaryMode === "fail_503") {
          throw new Error("503 unavailable");
        }
        return validSummary;
      }
      return {
        grader: "user:101",
        batches: [{ ...pdSummary, completed_count: listCompleted }],
      };
    });

    window.history.replaceState({}, "", `/grade/label?batch=${PD_BATCH_ID}`);
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(10);
    const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
    );
    await act(async () => { openBtn?.click(); });
    await flush(10);
    for (let i = 0; i < 4; i++) {
      const sb = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
      );
      if (!sb) break;
      await act(async () => { sb.click(); });
      await flush(6);
    }

    // 1) Final vote returns valid receipt, summary lacks grader/grader_expert -> refused (saved summary absent)
    write.mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => "",
      json: async () => ({
        status: "ok",
        batch_id: PD_BATCH_ID,
        surface: SURFACE,
        item_key: "draft-final-50",
        position: 50,
        answer: "keep",
        grader: "user:101",
        expert: true,
      }),
    } as unknown as Response);
    await act(async () => { clickButton(container, "Keep"); });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("Could not verify completion.");
    expect(container.querySelector('[data-testid="label-summary-saved"]')).toBeNull();
    expect(container.querySelector('[data-testid="private-draft-retry-summary"]')).not.toBeNull();

    // 2) Renew same account + transient 503 stays recoverable with zero extra vote writes
    listCompleted = 50;
    summaryMode = "fail_503";
    mockAuth.secret = "tok-acct-1-renewed";
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(6);
    const retryBtn = container.querySelector('[data-testid="private-draft-retry-summary"]') as HTMLButtonElement;
    await act(async () => { retryBtn.click(); });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("Could not verify completion.");

    // 3) Retry summary succeeds -> Saved., still only 1 vote POST
    summaryMode = "ok";
    const retryBtn2 = container.querySelector('[data-testid="private-draft-retry-summary"]') as HTMLButtonElement;
    await act(async () => { retryBtn2.click(); });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(summaryCalls).toBe(3);
    expect(container.querySelector('[data-testid="label-summary-saved"]')?.textContent).toContain("Saved.");
  });

  test("stale Retry summary from set A does not displace set B, wipe B's note, or leak A's error (7906475338)", async () => {
    const PD_A = "label-drafts-retry-race-a";
    const PD_B = "label-drafts-retry-race-b";
    const makeCard = (key: string, title: string, pos: number) => ({
      item_key: key,
      position: pos,
      kind: "keep_fix_drop",
      prompt: "Rate this card.",
      card: {
        title,
        category: "sports",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: null,
      },
    });
    const detailA = {
      batch_id: PD_A,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Draft set A",
      short_label: "Set A",
      intro: "Rate A",
      total_items: 2,
      already_completed: 1,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: [makeCard("a-card-2", "Harbor row A2", 2)],
    };
    const detailB = {
      batch_id: PD_B,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Draft set B",
      short_label: "Set B",
      intro: "Rate B",
      total_items: 2,
      already_completed: 0,
      grader: "user:101",
      examples: [],
      instructions: [],
      choices: CHOICES,
      items: [
        makeCard("b-card-1", "Harbor row B1", 1),
        makeCard("b-card-2", "Harbor row B2", 2),
      ],
    };
    const summaryA = {
      batch_id: PD_A,
      surface: SURFACE,
      question_kind: "keep_fix_drop",
      title: "Draft set A",
      short_label: "Set A",
      grader: "user:101",
      grader_expert: true,
      done_count: 2,
      total_items: 2,
      labelers: [{ grader: "user:101", count: 2 }],
      other_labeler_count: 0,
      peer_overlap_items: 0,
      peer_matched_items: 0,
      peer_agreement_rate: null,
      great_count: 0,
      keep_count: 2,
      answer_counts: { great: 0, keep: 2, fix: 0, dull: 0, drop: 0 },
      check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_kept: 0, passed: null },
    };

    for (const mode of ["late_success_list", "late_success_summary", "late_wrong_grader_summary"] as const) {
      await act(async () => { root?.unmount(); });
      container.remove();
      localStorage.clear();
      container = document.createElement("div");
      document.body.appendChild(container);
      root = createRoot(container);
      mockAuth.secret = "tok-acct-1";
      mockAuth.mode = "account";
      mockAuth.accessLevel = "owner";
      mockAuth.email = "owner@example.com";
      read.mockReset();
      write.mockReset();

      let listCompletedA = 1;
      let aSummaryCalls = 0;
      let holdNextAList = false;
      let holdNextASummary = false;
      let resolveHeld: ((val: unknown) => void) | null = null;

      read.mockImplementation((url: string) => {
        if (url === batchDetailPath(PD_A) || url.includes(`/batch/${PD_A}`)) {
          return Promise.resolve(detailA);
        }
        if (url === batchDetailPath(PD_B) || url.includes(`/batch/${PD_B}`)) {
          return Promise.resolve(detailB);
        }
        if (url.includes(`/summary?batch_id=${PD_A}`)) {
          aSummaryCalls += 1;
          if (aSummaryCalls === 1) {
            return Promise.reject(Object.assign(new Error("503 unavailable"), { status: 503 }));
          }
          if (holdNextASummary) {
            holdNextASummary = false;
            return new Promise((res) => { resolveHeld = res; });
          }
          return Promise.resolve(
            mode === "late_wrong_grader_summary"
              ? { ...summaryA, grader: "user:999" }
              : summaryA,
          );
        }
        if (holdNextAList) {
          holdNextAList = false;
          return new Promise((res) => { resolveHeld = res; });
        }
        return Promise.resolve({
          grader: "user:101",
          batches: [
            {
              batch_id: PD_A,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Draft set A",
              short_label: "Set A",
              completed_count: listCompletedA,
              total_items: 2,
              example_count: 0,
            },
            {
              batch_id: PD_B,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Draft set B",
              short_label: "Set B",
              completed_count: 0,
              total_items: 2,
              example_count: 0,
            },
          ],
        });
      });

      write.mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => "",
        json: async () => ({
          status: "ok",
          batch_id: PD_A,
          surface: SURFACE,
          item_key: "a-card-2",
          position: 2,
          answer: "keep",
          grader: "user:101",
          expert: true,
        }),
      } as unknown as Response);

      window.history.replaceState({}, "", `/grade/label?batch=${PD_A}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openA = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openA?.click(); });
      await flush(8);
      for (let i = 0; i < 3; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(4);
      }

      // Final vote on set A succeeds, summary 503s -> Retry summary & Back to inbox shown.
      listCompletedA = 2;
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(1);
      expect(container.querySelector('[data-testid="private-draft-retry-summary"]')).not.toBeNull();

      // Hold the retry's listing or summary read, click Retry summary, then Back to inbox.
      if (mode === "late_success_list") {
        holdNextAList = true;
      } else {
        holdNextASummary = true;
      }
      const retryBtn = container.querySelector('[data-testid="private-draft-retry-summary"]') as HTMLButtonElement;
      await act(async () => { retryBtn.click(); });
      await flush(6);
      expect(resolveHeld).not.toBeNull();

      const backBtn = container.querySelector('[data-testid="private-draft-back-to-inbox"]') as HTMLButtonElement;
      await act(async () => { backBtn.click(); });
      await flush(8);

      // Open set B and type a note.
      const rowB = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent ?? "").includes("Draft set B"),
      );
      await act(async () => { rowB?.click(); });
      await flush(4);
      const openB = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openB?.click(); });
      await flush(8);
      for (let i = 0; i < 3; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(4);
      }
      expect(container.textContent).toContain("Harbor row B1");

      const noteToggle = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (noteToggle) {
        await act(async () => { noteToggle.click(); });
        await flush(2);
      }
      const noteInput = container.querySelector("input") as HTMLInputElement | null;
      expect(noteInput).not.toBeNull();
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
        setter.call(noteInput, "Keep B note intact");
        noteInput!.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await flush(2);
      expect(noteInput!.value).toBe("Keep B note intact");

      // Release A's stale read.
      await act(async () => {
        if (mode === "late_success_list") {
          resolveHeld!({
            grader: "user:101",
            batches: [
              {
                batch_id: PD_A,
                surface: SURFACE,
                question_kind: "keep_fix_drop",
                title: "Draft set A",
                short_label: "Set A",
                completed_count: 2,
                total_items: 2,
                example_count: 0,
              },
            ],
          });
        } else if (mode === "late_wrong_grader_summary") {
          resolveHeld!({ ...summaryA, grader: "user:999" });
        } else {
          resolveHeld!(summaryA);
        }
      });
      await flush(10);

      // Set B must remain mounted with its note and no error/summary leak from A.
      expect(container.textContent).toContain("Harbor row B1");
      expect(container.querySelector('[data-testid="label-summary-saved"]')).toBeNull();
      expect(container.textContent).not.toContain("Could not verify completion.");
      expect(container.textContent).not.toContain("Account changed.");
      const noteAfter = container.querySelector("input") as HTMLInputElement | null;
      expect(noteAfter?.value).toBe("Keep B note intact");
      expect(write).toHaveBeenCalledTimes(1);
    }
  });

  test("withdrawn triples reduce actionable remaining count and Start here priority (7906646101)", async () => {
    const cases: Array<{
      completed: number;
      withdrawn: number;
      badge: string;
      startBatch: "retro" | "open";
      withOrder: boolean;
    }> = [
      { completed: 9, withdrawn: 2, badge: "0 left", startBatch: "open", withOrder: true },
      { completed: 9, withdrawn: 2, badge: "0 left", startBatch: "open", withOrder: false },
      { completed: 12, withdrawn: 1, badge: "0 left", startBatch: "open", withOrder: true },
      { completed: 8, withdrawn: 2, badge: "1 left", startBatch: "retro", withOrder: true },
      { completed: 14, withdrawn: 0, badge: "1 left", startBatch: "retro", withOrder: true },
      { completed: 15, withdrawn: 0, badge: "Done", startBatch: "open", withOrder: true },
    ];

    for (const c of cases) {
      await act(async () => { root?.unmount(); });
      container.remove();
      localStorage.clear();
      container = document.createElement("div");
      document.body.appendChild(container);
      root = createRoot(container);
      mockAuth.secret = "tok-acct-1";
      mockAuth.mode = "account";
      mockAuth.accessLevel = "owner";
      mockAuth.email = "owner@example.com";
      read.mockReset();

      const retroId = "label-pair-retro-w-check";
      const openId = "label-open-two-check";
      read.mockImplementation(async (url: string) => {
        if (url.includes("/batches")) {
          const retro = {
            batch_id: retroId,
            surface: "pair_retro",
            question_kind: "compare_pair",
            title: "Retro withdrawn check",
            short_label: "Retro",
            completed_count: c.completed,
            total_items: 15,
            withdrawn_triples: c.withdrawn,
            example_count: 0,
            ...(c.withOrder ? { start_here: c.startBatch === "retro", record_only: false, place: 1 } : {}),
          };
          const open = {
            batch_id: openId,
            surface: "open_two",
            question_kind: "keep_fix_drop",
            title: "Open two set",
            short_label: "Open two",
            completed_count: 0,
            total_items: 2,
            example_count: 0,
            ...(c.withOrder ? { start_here: c.startBatch === "open", record_only: false, place: 2 } : {}),
          };
          return {
            grader: "user:101",
            batches: [retro, open],
            ...(c.withOrder
              ? {
                  inbox_order: [
                    { id: retroId, place: 1, start_here: c.startBatch === "retro", record_only: false },
                    { id: openId, place: 2, start_here: c.startBatch === "open", record_only: false },
                  ],
                }
              : {}),
          };
        }
        return { grader: "user:101", batches: [] };
      });

      window.history.replaceState({}, "", "/grade/label");
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);

      const retroBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent ?? "").includes("Retro withdrawn check"),
      );
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent ?? "").includes("Open two set"),
      );
      expect(retroBtn?.textContent).toContain(c.badge);
      expect(retroBtn?.textContent).not.toContain("6 left");
      expect(retroBtn?.textContent).not.toContain("3 left");
      expect(retroBtn?.textContent).not.toContain("7 left");

      if (c.startBatch === "retro") {
        expect(retroBtn?.textContent).toContain("Start here");
        expect(openBtn?.textContent).not.toContain("Start here");
      } else {
        expect(retroBtn?.textContent).not.toContain("Start here");
        if (c.withOrder) {
          expect(openBtn?.textContent).toContain("Start here");
        }
      }
    }
  });

  test("failed listing refresh after withdrawal updates cached counts and advances primary action for both roles (7907300831 / 7907361175)", async () => {
    const retroId = "label-pair-retro-refresh-fail";
    const openId = "label-open-one-card";
    const makePairCard = () => ({
      item_key: "pair-last-1",
      position: 12,
      kind: "compare_pair",
      prompt: "Which is better?",
      card: {
        layout: "fun_pair",
        context_line: "",
        what_to_check: [],
        card_a: { label: "A", title: "Harbor Alpha", layout: "bare", preview_rows: [] },
        card_b: { label: "B", title: "Harbor Beta", layout: "bare", preview_rows: [] },
      },
    });
    const makeSingleCard = () => ({
      item_key: "open-one-card",
      position: 1,
      kind: "keep_fix_drop",
      prompt: "Rate this card.",
      choices: CHOICES,
      card: {
        title: "Harbor waiting single",
        category: "sports",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: null,
      },
    });

    const cases: Array<{
      role: "owner" | "labeler";
      afterWithdrawn: number;
      afterCompleted: number;
      hasSecondSet: boolean;
    }> = [
      { role: "owner", afterWithdrawn: 2, afterCompleted: 9, hasSecondSet: true },
      { role: "labeler", afterWithdrawn: 2, afterCompleted: 9, hasSecondSet: true },
      { role: "owner", afterWithdrawn: 1, afterCompleted: 12, hasSecondSet: true },
      { role: "labeler", afterWithdrawn: 1, afterCompleted: 12, hasSecondSet: true },
      { role: "labeler", afterWithdrawn: 2, afterCompleted: 9, hasSecondSet: false },
    ];

    for (const c of cases) {
      await act(async () => { root?.unmount(); });
      container.remove();
      localStorage.clear();
      container = document.createElement("div");
      document.body.appendChild(container);
      root = createRoot(container);
      mockAuth.secret = "tok-acct-1";
      mockAuth.mode = "account";
      mockAuth.accessLevel = c.role;
      mockAuth.email = `${c.role}@example.com`;
      read.mockReset();
      write.mockReset();

      let listCall = 0;
      let retroDetailCall = 0;
      const initialRetro = {
        batch_id: retroId,
        surface: "pair_retro",
        question_kind: "compare_pair",
        title: "Retro refresh set",
        short_label: "Retro",
        completed_count: 11,
        total_items: 15,
        withdrawn_triples: 1,
        example_count: 0,
        start_here: true,
        record_only: false,
        place: 1,
      };
      const openRow = {
        batch_id: openId,
        surface: "cu_inbox",
        question_kind: "keep_fix_drop",
        title: "Waiting single set",
        short_label: "Waiting single",
        completed_count: 0,
        total_items: 1,
        example_count: 0,
        start_here: false,
        record_only: false,
        place: 2,
      };
      const initialOrder = c.hasSecondSet
        ? [
            { id: retroId, place: 1, start_here: true, record_only: false },
            { id: openId, place: 2, start_here: false, record_only: false },
          ]
        : [{ id: retroId, place: 1, start_here: true, record_only: false }];
      const refreshedOrder = c.hasSecondSet
        ? [
            { id: retroId, place: 1, start_here: false, record_only: false },
            { id: openId, place: 2, start_here: true, record_only: false },
          ]
        : [{ id: retroId, place: 1, start_here: false, record_only: false }];

      read.mockImplementation(async (url: string) => {
        if (url.includes("/batches")) {
          listCall += 1;
          if (listCall === 1) {
            return {
              grader: "user:101",
              batches: c.hasSecondSet ? [initialRetro, openRow] : [initialRetro],
              inbox_order: initialOrder,
            };
          }
          if (listCall === 2) {
            throw Object.assign(new Error("503 unavailable"), { status: 503 });
          }
          return {
            grader: "user:101",
            batches: c.hasSecondSet
              ? [{ ...initialRetro, completed_count: c.afterCompleted, withdrawn_triples: c.afterWithdrawn, start_here: false }, { ...openRow, start_here: true }]
              : [{ ...initialRetro, completed_count: c.afterCompleted, withdrawn_triples: c.afterWithdrawn, start_here: false }],
            inbox_order: refreshedOrder,
          };
        }
        if (url.includes(`/batch/${retroId}`)) {
          retroDetailCall += 1;
          if (retroDetailCall === 1) {
            return {
              batch_id: retroId,
              surface: "pair_retro",
              question_kind: "compare_pair",
              title: "Retro refresh set",
              short_label: "Retro",
              intro: "Rate pairs.",
              total_items: 15,
              already_completed: 11,
              withdrawn_triples: 1,
              assignment_sha256: "sha-retro-7907300831",
              grader: "user:101",
              examples: [],
              instructions: [],
              choices: PAIR_CHOICES,
              items: [makePairCard()],
            };
          }
          return {
            batch_id: retroId,
            surface: "pair_retro",
            question_kind: "compare_pair",
            title: "Retro refresh set",
            short_label: "Retro",
            intro: "Rate pairs.",
            total_items: 15,
            already_completed: c.afterCompleted,
            withdrawn_triples: c.afterWithdrawn,
            assignment_sha256: "sha-retro-7907300831",
            grader: "user:101",
            examples: [],
            instructions: [],
            choices: PAIR_CHOICES,
            items: [],
          };
        }
        if (url.includes(`/batch/${openId}`)) {
          return {
            batch_id: openId,
            surface: "cu_inbox",
            question_kind: "keep_fix_drop",
            title: "Waiting single set",
            short_label: "Waiting single",
            intro: "Rate.",
            total_items: 1,
            already_completed: 0,
            grader: "user:101",
            examples: [],
            instructions: [],
            choices: CHOICES,
            items: [makeSingleCard()],
          };
        }
        if (url.includes(`/summary?batch_id=${retroId}`)) {
          return {
            batch_id: retroId,
            surface: "pair_retro",
            question_kind: "compare_pair",
            title: "Retro refresh set",
            short_label: "Retro",
            grader: "user:101",
            grader_expert: c.role === "owner",
            done_count: c.afterCompleted,
            total_items: 15,
            labelers: [{ grader: "user:101", done_count: c.afterCompleted }],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            great_count: 0,
            keep_count: c.afterCompleted,
            answer_counts: { great: 0, keep: c.afterCompleted, fix: 0, dull: 0, drop: 0 },
            check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_kept: 0, passed: null },
            retro_summary: {
              total_triples: 5,
              active_triples: 5 - c.afterWithdrawn,
              withdrawn_triples: c.afterWithdrawn,
              complete_triples: 5 - c.afterWithdrawn,
              incomplete_triples: 0,
            },
          };
        }
        return { grader: "user:101", batches: [] };
      });

      write.mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: { get: () => null },
        text: async () => "",
        json: async () => ({
          status: "ok",
          batch_id: retroId,
          surface: "pair_retro",
          item_key: "pair-last-1",
          position: 12,
          answer: "keep",
          grader: "user:101",
          expert: c.role === "owner",
        }),
      } as unknown as Response);

      window.history.replaceState({}, "", "/grade/label");
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      await act(async () => { clickButton(container, "Continue"); });
      await flush(8);
      for (let i = 0; i < 3; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(4);
      }

      // Save last pair -> detail returns items: [] with updated completed/withdrawn -> summary.
      await act(async () => { clickButton(container, "Keep"); });
      await flush(12);
      expect(write).toHaveBeenCalledTimes(1);

      // Return to Labeling with 503 on listing refresh.
      await act(async () => { clickButton(container, "Back to Labeling"); });
      await flush(12);

      // Never advertise stale "3 left" on the exhausted set.
      expect(container.textContent).not.toContain("3 left");
      expect(container.querySelector('[data-testid="label-inbox-retry"]')).not.toBeNull();

      if (c.hasSecondSet) {
        const openRowBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          (b.textContent ?? "").includes("Waiting single set"),
        );
        expect(openRowBtn?.textContent).toContain("Start here");
        // Primary action opens the waiting single set directly even while refresh failed.
        const actionBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Start cards|Start labeling|Continue)/.test(b.textContent?.trim() ?? ""),
        );
        expect(actionBtn).toBeDefined();
        await act(async () => { actionBtn!.click(); });
        await flush(10);
        for (let i = 0; i < 3; i++) {
          const sb = Array.from(container.querySelectorAll("button")).find((b) =>
            /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
          );
          if (!sb) break;
          await act(async () => { sb.click(); });
          await flush(4);
        }
        expect(container.textContent).toContain("Harbor waiting single");
        expect(write).toHaveBeenCalledTimes(1);
      } else {
        expect(container.textContent).toContain("View summary");
        await act(async () => { clickButton(container, "View summary"); });
        await flush(10);
        expect(container.textContent).not.toContain("Could not verify this set.");
        expect(container.textContent).toContain("Not finished");
        expect(write).toHaveBeenCalledTimes(1);
      }
    }
  });

  it("updates visible inbox row and Start here priority after a last-item 409 conflict and repeated 503 listing refreshes (Checker 7909150198)", async () => {
    const PAIR_CHOICES = [
      { id: "keep", label: "Keep", hint: "Keep." },
      { id: "drop", label: "Drop", hint: "Drop." },
    ];
    const makePairCard = () => ({
      item_key: "pair-conflict-last",
      position: 15,
      kind: "compare_pair",
      prompt: "Which is better?",
      card: {
        layout: "fun_pair",
        context_line: "",
        what_to_check: [],
        card_a: { label: "A", title: "Harbor Alpha", layout: "bare", preview_rows: [] },
        card_b: { label: "B", title: "Harbor Beta", layout: "bare", preview_rows: [] },
      },
    });
    const makeSingleCard = () => ({
      item_key: "single-waiting-1",
      position: 1,
      kind: "keep_fix_drop",
      prompt: "Rate this card.",
      choices: CHOICES,
      card: {
        title: "Harbor waiting single",
        category: "sports",
        date_line: "",
        layout: "bare",
        preview_rows: [],
        what_to_check: [],
        footer_note: null,
      },
    });

    const cases = [
      { afterCompleted: 15, afterWithdrawn: 0, hasSecondSet: false, expectedHeading: "15 of 15 cards finished" },
      { afterCompleted: 15, afterWithdrawn: 0, hasSecondSet: true, expectedHeading: "15 of 15 cards finished" },
      { afterCompleted: 9, afterWithdrawn: 2, hasSecondSet: false, expectedHeading: "Not finished" },
      { afterCompleted: 9, afterWithdrawn: 2, hasSecondSet: true, expectedHeading: "Not finished" },
    ];

    for (const c of cases) {
      await act(async () => { root?.unmount(); });
      container.remove();
      localStorage.clear();
      container = document.createElement("div");
      document.body.appendChild(container);
      root = createRoot(container);
      mockAuth.secret = "tok-acct-conflict";
      mockAuth.mode = "account";
      mockAuth.accessLevel = "owner";
      mockAuth.email = "owner@example.com";
      read.mockReset();
      write.mockReset();

      const retroId = "label-pair-retro-2020-01-17";
      const openId = "label-open-waiting-conflict";
      let listCall = 0;
      let retroDetailCall = 0;

      const initialRetro = {
        batch_id: retroId,
        surface: "pair_retro",
        question_kind: "compare_pair",
        title: "Retro conflict set",
        short_label: "Retro",
        total_items: 15,
        completed_count: c.afterWithdrawn === 0 ? 14 : 9,
        withdrawn_triples: c.afterWithdrawn === 0 ? 0 : 1,
        assignment_sha256: "sha-retro-7909150198",
        example_count: 0,
        used_for: "Private test.",
        start_here: true,
      };
      const openRow = {
        batch_id: openId,
        surface: "cu_inbox",
        question_kind: "keep_fix_drop",
        title: "Waiting single set",
        short_label: "Waiting single",
        total_items: 1,
        completed_count: 0,
        example_count: 0,
        used_for: "Private test.",
        start_here: false,
      };
      const initialOrder = c.hasSecondSet
        ? [
            { id: retroId, place: 1, start_here: true, record_only: false },
            { id: openId, place: 2, start_here: false, record_only: false },
          ]
        : [{ id: retroId, place: 1, start_here: true, record_only: false }];

      read.mockImplementation(async (url: string) => {
        if (url.includes("/batches")) {
          listCall += 1;
          if (listCall === 1) {
            return {
              grader: "user:101",
              batches: c.hasSecondSet ? [initialRetro, openRow] : [initialRetro],
              inbox_order: initialOrder,
            };
          }
          throw Object.assign(new Error("503 unavailable"), { status: 503 });
        }
        if (url.includes(`/batch/${retroId}`)) {
          retroDetailCall += 1;
          if (retroDetailCall === 1) {
            return {
              batch_id: retroId,
              surface: "pair_retro",
              question_kind: "compare_pair",
              title: "Retro conflict set",
              short_label: "Retro",
              intro: "Rate pairs.",
              total_items: 15,
              already_completed: initialRetro.completed_count,
              withdrawn_triples: initialRetro.withdrawn_triples,
              assignment_sha256: "sha-retro-7909150198",
              grader: "user:101",
              examples: [],
              instructions: [],
              choices: PAIR_CHOICES,
              items: [makePairCard()],
            };
          }
          return {
            batch_id: retroId,
            surface: "pair_retro",
            question_kind: "compare_pair",
            title: "Retro conflict set",
            short_label: "Retro",
            intro: "Rate pairs.",
            total_items: 15,
            already_completed: c.afterCompleted,
            withdrawn_triples: c.afterWithdrawn,
            assignment_sha256: "sha-retro-7909150198",
            grader: "user:101",
            examples: [],
            instructions: [],
            choices: PAIR_CHOICES,
            items: [],
          };
        }
        if (url.includes(`/batch/${openId}`)) {
          return {
            batch_id: openId,
            surface: "cu_inbox",
            question_kind: "keep_fix_drop",
            title: "Waiting single set",
            short_label: "Waiting single",
            intro: "Rate.",
            total_items: 1,
            already_completed: 0,
            grader: "user:101",
            examples: [],
            instructions: [],
            choices: CHOICES,
            items: [makeSingleCard()],
          };
        }
        if (url.includes(`/summary?batch_id=${retroId}`)) {
          return {
            batch_id: retroId,
            surface: "pair_retro",
            question_kind: "compare_pair",
            title: "Retro conflict set",
            short_label: "Retro",
            grader: "user:101",
            grader_expert: true,
            done_count: c.afterCompleted,
            total_items: 15,
            labelers: [{ grader: "user:101", done_count: c.afterCompleted }],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            great_count: 0,
            keep_count: c.afterCompleted,
            answer_counts: { great: 0, keep: c.afterCompleted, fix: 0, dull: 0, drop: 0 },
            check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_kept: 0, passed: null },
            retro_summary: {
              total_triples: 5,
              active_triples: 5 - c.afterWithdrawn,
              withdrawn_triples: c.afterWithdrawn,
              complete_triples: 5 - c.afterWithdrawn,
              incomplete_triples: 0,
            },
          };
        }
        return { grader: "user:101", batches: [] };
      });

      write.mockResolvedValueOnce({
        ok: false,
        status: 409,
        headers: { get: () => null },
        text: async () => JSON.stringify({ detail: "Already saved as Keep." }),
        json: async () => ({ detail: "Already saved as Keep." }),
      } as unknown as Response);

      window.history.replaceState({}, "", "/grade/label");
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      await act(async () => { clickButton(container, "Continue"); });
      await flush(8);
      for (let i = 0; i < 3; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(4);
      }

      await act(async () => { clickButton(container, "Drop"); });
      await flush(12);
      expect(write).toHaveBeenCalledTimes(1);

      await act(async () => { clickButton(container, "Back to Labeling"); });
      await flush(12);

      // Must NOT show Continue on the exhausted retro set after 409 + 503.
      const primaryAction = Array.from(container.querySelectorAll("button")).find((b) =>
        /^Continue/.test(b.textContent?.trim() ?? ""),
      );
      expect(primaryAction).toBeUndefined();
      expect(container.querySelector('[data-testid="label-inbox-retry"]')).not.toBeNull();

      if (c.hasSecondSet) {
        const openRowBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          (b.textContent ?? "").includes("Waiting single set"),
        );
        expect(openRowBtn?.textContent).toContain("Start here");
        const retroRowBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          (b.textContent ?? "").includes("Retro conflict set"),
        );
        expect(retroRowBtn?.textContent ?? "").not.toContain("Start here");
      } else {
        expect(container.textContent).toContain("View summary");
        await act(async () => { clickButton(container, "View summary"); });
        await flush(10);
        expect(container.textContent).toContain(c.expectedHeading);
      }
      expect(write).toHaveBeenCalledTimes(1);
    }
  });
});
