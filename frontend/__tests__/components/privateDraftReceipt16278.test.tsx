/** @jest-environment jsdom */
/**
 * #16278 / Checker 7893024719: private draft batches (`label-drafts-*`) must
 * verify the server's exact receipt before incrementing saved counts, advancing,
 * or marking the batch Done — including after a 429 retry and at position 50.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";
import { batchesPath, batchDetailPath, batchSummaryPath } from "@/lib/ranking/unifiedLabelSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const mockAuth = { mode: "account" as const, accessLevel: "owner" as const, secret: "tok-owner", email: null as string | null };

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: "acct-owner" } }),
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

const BATCH_ID = "label-drafts-test-50";
const SURFACE = "label_triage";
const CHOICES = [
  { value: "great", label: "Great", hint: "Standout card." },
  { value: "keep", label: "Keep", hint: "Good as it is." },
  { value: "fix", label: "Fix", hint: "Needs better words." },
  { value: "dull", label: "Dull", hint: "Not interesting." },
  { value: "drop", label: "Drop", hint: "Wrong or broken." },
];

function makeItem(pos: number) {
  return {
    item_key: `test-draft-${String(pos).padStart(2, "0")}-abcdef012345`,
    position: pos,
    kind: "keep_fix_drop",
    prompt: "Great, keep, fix, dull, or drop this game card?",
    card: {
      title: `Will Harbor Club ${pos} announce a new stadium?`,
      category: "sports",
      date_line: "",
      layout: "bare",
      preview_rows: [],
      what_to_check: [],
      footer_note: null,
    },
  };
}

function makeDetail(startPos: 1 | 50 | "done") {
  // Real server detail shape (private_card_drafts.py -> unified_labeling.py) omits `grader`;
  // the top-level listing response carries `grader`.
  const items =
    startPos === 1
      ? [makeItem(1), makeItem(2)]
      : startPos === 50
      ? [makeItem(50)]
      : [];
  return {
    batch_id: BATCH_ID,
    surface: SURFACE,
    question_kind: "keep_fix_drop",
    title: "Daily drafts · test-50",
    short_label: "Daily drafts",
    total_items: 50,
    completed_count: startPos === 1 ? 0 : startPos === 50 ? 49 : 50,
    already_completed: startPos === 1 ? 0 : startPos === 50 ? 49 : 50,
    example_count: 0,
    used_for: "Private test.",
    start_here: true,
    examples: [],
    instructions: [],
    choices: CHOICES,
    items,
  };
}

const jsonRes = (body: unknown, status = 200) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    text: async () => JSON.stringify(body),
    json: async () => body,
    clone: () => jsonRes(body, status),
  }) as unknown as Response;

const empty200 = () =>
  ({
    ok: true,
    status: 200,
    headers: { get: () => null },
    text: async () => "",
    json: async () => {
      throw new SyntaxError("Unexpected end of JSON input");
    },
    clone: () => empty200(),
  }) as unknown as Response;

const noContent204 = () =>
  ({
    ok: true,
    status: 204,
    headers: { get: () => null },
    text: async () => "",
    json: async () => {
      throw new SyntaxError("Unexpected end of JSON input");
    },
    clone: () => noContent204(),
  }) as unknown as Response;

const malformed200 = () =>
  ({
    ok: true,
    status: 200,
    headers: { get: () => null },
    text: async () => "{bad json",
    json: async () => {
      throw new SyntaxError("Unexpected token b");
    },
    clone: () => malformed200(),
  }) as unknown as Response;

const rateLimit429 = () =>
  ({
    ok: false,
    status: 429,
    headers: { get: (k: string) => (k.toLowerCase() === "retry-after" ? "0.01" : null) },
    text: async () => JSON.stringify({ detail: "busy", retry_after: 0.01 }),
    json: async () => ({ detail: "busy", retry_after: 0.01 }),
    clone: () => rateLimit429(),
  }) as unknown as Response;

const validReceipt = (pos: number, answer = "keep", extra: Record<string, unknown> = {}) => ({
  status: "ok",
  batch_id: BATCH_ID,
  surface: SURFACE,
  item_key: makeItem(pos).item_key,
  position: pos,
  answer,
  grader: "user:101",
  expert: true,
  ...extra,
});

async function flush(n = 6) {
  for (let i = 0; i < n; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function clickButton(container: HTMLElement, text: string) {
  const btn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.trim().startsWith(text),
  );
  if (!btn) throw new Error(`Button not found: ${text}`);
  btn.click();
}

async function openDraftBatch(container: HTMLElement, root: Root, startPos: 1 | 50) {
  read.mockImplementation(async (url: string) => {
    if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
      return {
        batch_id: BATCH_ID,
        surface: SURFACE,
        total_items: 50,
        completed_count: 50,
        done_count: 50,
        grader: "user:101",
        grader_expert: true,
        labelers: [],
        other_labeler_count: 0,
        peer_overlap_items: 0,
        peer_matched_items: 0,
        peer_agreement_rate: null,
        answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_kept: 0,
          passed: null,
        },
      };
    }
    if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
      return makeDetail(startPos);
    }
    if (url.startsWith(batchesPath(true)) || url.includes("/batches")) {
      return {
        grader: "user:101",
        batches: [
          {
            batch_id: BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · test-50",
            short_label: "Daily drafts",
            total_items: 50,
            completed_count: startPos === 1 ? 0 : 49,
            example_count: 0,
            used_for: "Private test.",
            start_here: true,
          },
        ],
      };
    }
    return makeDetail(startPos);
  });

  window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
  await act(async () => {
    root.render(React.createElement(LabelPage));
  });
  await flush(10);
  const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
    (b.textContent?.trim() ?? "").startsWith(startPos === 1 ? "Start cards" : "Continue"),
  );
  if (!openBtn) throw new Error(`Start button not found. Screen: ${container.textContent?.slice(0, 200)}`);
  await act(async () => {
    openBtn.click();
  });
  await flush(10);
  for (let i = 0; i < 4; i++) {
    const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
    );
    if (!startBtn) break;
    await act(async () => {
      startBtn.click();
    });
    await flush(6);
  }
}

describe("#16278 private draft receipt verification", () => {
  let container: HTMLDivElement;
  let root: Root | null;

  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
    window.history.replaceState({}, "", "/grade/label");
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    container.remove();
  });

  const invalidCases: Array<[string, (pos: number) => void]> = [
    ["empty 200", () => write.mockResolvedValueOnce(empty200())],
    ["204 No Content", () => write.mockResolvedValueOnce(noContent204())],
    ["malformed JSON", () => write.mockResolvedValueOnce(malformed200())],
    ["empty object {}", () => write.mockResolvedValueOnce(jsonRes({}))],
    ["wrong status", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { status: "err" })))],
    ["wrong batch_id", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { batch_id: "label-drafts-other" })))],
    ["wrong item_key", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { item_key: "wrong-key" })))],
    ["wrong position", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { position: pos + 1 })))],
    ["wrong answer", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "drop")))],
    ["wrong surface", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { surface: "other" })))],
    ["mismatched grader", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { grader: "user:999" })))],
    ["missing grader", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { grader: undefined })))],
    ["blank grader", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { grader: "  " })))],
    ["expert false", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { expert: false })))],
    ["missing expert", (pos) => write.mockResolvedValueOnce(jsonRes(validReceipt(pos, "keep", { expert: undefined })))],
    [
      "429 followed by empty 200",
      () => {
        write.mockResolvedValueOnce(rateLimit429()).mockResolvedValueOnce(empty200());
      },
    ],
  ];

  for (const startPos of [1, 50] as const) {
    for (const [label, setupMock] of invalidCases) {
      it(`refuses ${label} at position ${startPos} without advancing or marking Done`, async () => {
        setupMock(startPos);
        await openDraftBatch(container, root!, startPos);
        expect(container.textContent).toContain(`Will Harbor Club ${startPos} announce`);

        await act(async () => {
          clickButton(container, "Keep");
        });
        if (label.startsWith("429")) {
          await act(async () => {
            await new Promise((r) => setTimeout(r, 80));
          });
        }
        await flush();

        expect(container.textContent).toContain("Could not verify this answer. Try again or reload the inbox.");
        expect(container.textContent).toContain(`Will Harbor Club ${startPos} announce`);
        if (startPos === 1) {
          expect(container.textContent).not.toContain("Will Harbor Club 2 announce");
        } else {
          expect(container.textContent).not.toContain("All caught up");
          expect(container.textContent).not.toContain("50 of 50");
        }
      });
    }
  }

  it("429 followed by valid receipt advances once at position 1 and completes at position 50", async () => {
    write.mockResolvedValueOnce(rateLimit429()).mockResolvedValueOnce(jsonRes(validReceipt(1, "keep")));
    await openDraftBatch(container, root!, 1);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 80));
    });
    await flush();
    expect(container.textContent).toContain("Will Harbor Club 2 announce");

    await act(async () => {
      root?.unmount();
    });
    root = createRoot(container);
    write.mockReset();
    write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep", { already_saved: true })));
    await openDraftBatch(container, root!, 50);
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush();
    expect(container.textContent).not.toContain("Could not verify this answer");
    expect(container.textContent).toContain("50 of 50 cards finished");
  });

  it("refuses contradictory completion summary (done_count 49 or mismatched grader) at 50 and completes on valid retry (Checker 7893514426)", async () => {
    for (const badSummary of [
      { label: "done_count 49", patch: { completed_count: 49, done_count: 49 } },
      { label: "done_count 51", patch: { completed_count: 51, done_count: 51 } },
      { label: "mismatched grader", patch: { grader: "user:999" } },
      { label: "missing grader", patch: { grader: null } },
      { label: "wrong surface", patch: { surface: "other" } },
      { label: "grader_expert false", patch: { grader_expert: false } },
    ] as const) {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      jest.clearAllMocks();
      await openDraftBatch(container, root!, 50);

      const baseReadImpl = read.getMockImplementation();
      read.mockImplementation(async (url: string, ...rest: unknown[]) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:101",
            grader_expert: true,
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
            ...badSummary.patch,
          };
        }
        return baseReadImpl ? baseReadImpl(url, ...rest) : makeDetail(50);
      });

      write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep")));
      await act(async () => {
        clickButton(container, "Keep");
      });
      await flush();

      expect(container.textContent).toContain("Could not verify completion. Try again or reload the inbox.");
      expect(container.textContent).toContain("Will Harbor Club 50 announce");
      expect(container.textContent).not.toContain("50 of 50 cards finished");

      // Retry with matching summary now completes cleanly.
      read.mockImplementation(async (url: string, ...rest: unknown[]) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:101",
            grader_expert: true,
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
          };
        }
        return baseReadImpl ? baseReadImpl(url, ...rest) : makeDetail(50);
      });
      write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep", { already_saved: true })));
      await act(async () => {
        clickButton(container, "Keep");
      });
      await flush();

      expect(container.textContent).not.toContain("Could not verify completion");
      expect(container.textContent).toContain("50 of 50 cards finished");
      void badSummary.label;
    }
  });

  it("refuses contradictory summary when reopening a completed private draft (Checker 7893939007)", async () => {
    for (const badSummary of [
      { label: "done_count 49", patch: { completed_count: 49, done_count: 49 } },
      { label: "done_count 51", patch: { completed_count: 51, done_count: 51 } },
      { label: "mismatched grader", patch: { grader: "user:999" } },
      { label: "wrong surface", patch: { surface: "other" } },
      { label: "grader_expert false", patch: { grader_expert: false } },
    ] as const) {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      jest.clearAllMocks();
      read.mockImplementation(async (url: string) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:101",
            grader_expert: true,
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
            ...badSummary.patch,
          };
        }
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          return makeDetail("done");
        }
        return {
          grader: "user:101",
          batches: [
            {
              batch_id: BATCH_ID,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Daily drafts · test-50",
              short_label: "Daily drafts",
              total_items: 50,
              completed_count: 50,
              example_count: 0,
              used_for: "Private test.",
              start_here: true,
            },
          ],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => {
        root!.render(React.createElement(LabelPage));
      });
      await flush(10);

      const summaryBtn = container.querySelector(
        `button[data-summary-for="${BATCH_ID}"]`,
      ) as HTMLButtonElement | null;
      if (!summaryBtn) {
        throw new Error(`Completed summary button not found. Screen: ${container.textContent?.slice(0, 200)}`);
      }
      await act(async () => {
        summaryBtn.click();
      });
      await flush(10);

      expect(container.textContent).toContain("Could not verify completion. Try again or reload the inbox.");
      expect(container.textContent).not.toContain("50 of 50 cards finished");
      expect(container.textContent).not.toContain("49 of 50 cards finished");
      expect(container.textContent).not.toContain("51 of 50 cards finished");
      void badSummary.label;
    }
  });

  it("handles omitted or null check_performance safely on finish and reopen (Checker 7894392040)", async () => {
    for (const mode of ["finish", "reopen"] as const) {
      for (const cp of [undefined, null] as const) {
        await act(async () => {
          root?.unmount();
        });
        root = createRoot(container);
        jest.clearAllMocks();

        const summaryPayload: Record<string, unknown> = {
          batch_id: BATCH_ID,
          surface: SURFACE,
          total_items: 50,
          completed_count: 50,
          done_count: 50,
          grader: "user:101",
          grader_expert: true,
          labelers: [],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
        };
        if (cp === null) summaryPayload.check_performance = null;

        read.mockImplementation(async (url: string) => {
          if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
            return summaryPayload;
          }
          if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
            return makeDetail(mode === "finish" ? 50 : "done");
          }
          return {
            grader: "user:101",
            batches: [
              {
                batch_id: BATCH_ID,
                surface: SURFACE,
                question_kind: "keep_fix_drop",
                title: "Daily drafts · test-50",
                short_label: "Daily drafts",
                total_items: 50,
                completed_count: mode === "finish" ? 49 : 50,
                example_count: 0,
                used_for: "Private test.",
                start_here: true,
              },
            ],
          };
        });

        window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
        await act(async () => {
          root!.render(React.createElement(LabelPage));
        });
        await flush(10);

        if (mode === "finish") {
          const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
            (b.textContent?.trim() ?? "").startsWith("Continue"),
          );
          await act(async () => {
            openBtn?.click();
          });
          await flush(10);
          for (let i = 0; i < 4; i++) {
            const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
              /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
            );
            if (!startBtn) break;
            await act(async () => {
              startBtn.click();
            });
            await flush(6);
          }
          write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep")));
          await act(async () => {
            clickButton(container, "Keep");
          });
          await flush(10);
        } else {
          const summaryBtn = container.querySelector(
            `button[data-summary-for="${BATCH_ID}"]`,
          ) as HTMLButtonElement | null;
          await act(async () => {
            summaryBtn?.click();
          });
          await flush(10);
        }

        expect(container.textContent).toContain("50 of 50 cards finished");
        expect(container.textContent).not.toContain("Could not verify completion");
      }
    }
  });

  it("handles non-string used_for safely on finish and reopen (Checker 7894996700)", async () => {
    for (const mode of ["finish", "reopen"] as const) {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      jest.clearAllMocks();

      read.mockImplementation(async (url: string) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:101",
            grader_expert: true,
            used_for: 123,
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
          };
        }
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          return makeDetail(mode === "finish" ? 50 : "done");
        }
        return {
          grader: "user:101",
          batches: [
            {
              batch_id: BATCH_ID,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Daily drafts · test-50",
              short_label: "Daily drafts",
              total_items: 50,
              completed_count: mode === "finish" ? 49 : 50,
              example_count: 0,
              used_for: "Private test.",
              start_here: true,
            },
          ],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => {
        root!.render(React.createElement(LabelPage));
      });
      await flush(10);

      if (mode === "finish") {
        const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          (b.textContent?.trim() ?? "").startsWith("Continue"),
        );
        await act(async () => {
          openBtn?.click();
        });
        await flush(10);
        for (let i = 0; i < 4; i++) {
          const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
            /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
          );
          if (!startBtn) break;
          await act(async () => {
            startBtn.click();
          });
          await flush(6);
        }
        write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep")));
        await act(async () => {
          clickButton(container, "Keep");
        });
        await flush(10);
      } else {
        const summaryBtn = container.querySelector(
          `button[data-summary-for="${BATCH_ID}"]`,
        ) as HTMLButtonElement | null;
        await act(async () => {
          summaryBtn?.click();
        });
        await flush(10);
      }

      expect(container.textContent).toContain("50 of 50 cards finished");
      expect(container.textContent).not.toContain("Could not verify completion");
    }
  });

  it("blocks writes before sending and retrying, preserves note/choice, offers Reload inbox, and fails closed on reopen when grader identity is missing or conflicting (Checker 7895951986, 7896387087; Coordinator 7896332234)", async () => {
    const badListingGraders: unknown[] = [null, undefined, "", "   ", 123];
    const IDENTITY_ERR = "Could not verify your account for this set. Reload the inbox before saving.";

    const setInputValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    const renderSession = async (
      mode: 1 | 50 | "done",
      listingGrader: unknown,
      summaryGrader: unknown,
      detailGrader?: string,
    ) => {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      jest.clearAllMocks();

      const summaryBody: Record<string, unknown> = {
        batch_id: BATCH_ID,
        surface: SURFACE,
        total_items: 50,
        completed_count: 50,
        done_count: 50,
        grader_expert: true,
        used_for: "Private test.",
        labelers: [],
        other_labeler_count: 0,
        peer_overlap_items: 0,
        peer_matched_items: 0,
        peer_agreement_rate: null,
        answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_kept: 0,
          passed: null,
        },
      };
      if (summaryGrader !== "__OMIT__") {
        summaryBody.grader = summaryGrader;
      }

      read.mockImplementation(async (url: string) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return summaryBody;
        }
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          const detail = makeDetail(mode) as Record<string, unknown>;
          if (detailGrader !== undefined) {
            detail.grader = detailGrader;
          }
          return detail;
        }
        const listRes: Record<string, unknown> = {
          batches: [
            {
              batch_id: BATCH_ID,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Daily drafts · test-50",
              short_label: "Daily drafts",
              total_items: 50,
              completed_count: mode === 1 ? 0 : mode === 50 ? 49 : 50,
              example_count: 0,
              used_for: "Private test.",
              start_here: true,
            },
          ],
        };
        if (listingGrader !== undefined) {
          listRes.grader = listingGrader;
        }
        return listRes;
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => {
        root!.render(React.createElement(LabelPage));
      });
      await flush(10);

      if (mode === "done") {
        const summaryBtn = container.querySelector(
          `button[data-summary-for="${BATCH_ID}"]`,
        ) as HTMLButtonElement | null;
        await act(async () => {
          summaryBtn?.click();
        });
        await flush(10);
      } else {
        const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          (b.textContent?.trim() ?? "").startsWith(mode === 1 ? "Start cards" : "Continue"),
        );
        if (!openBtn) {
          throw new Error(`Open button not found (mode=${mode}, grader=${String(listingGrader)}): ${container.textContent?.slice(0, 200)}`);
        }
        await act(async () => {
          openBtn.click();
        });
        await flush(10);
        for (let i = 0; i < 4; i++) {
          const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
            /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
          );
          if (!startBtn) break;
          await act(async () => {
            startBtn.click();
          });
          await flush(6);
        }
      }
    };

    const typeNote = async (text: string) => {
      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) {
        await act(async () => {
          addLink.click();
        });
        await flush(4);
      }
      const input = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
      if (!input) {
        throw new Error(`Note input missing. Screen: ${container.textContent?.slice(0, 260)}`);
      }
      await act(async () => {
        setInputValue(input!, text);
      });
      await flush(2);
      return input!;
    };

    // 1) All 5 bad listing identities + contradictory detail/listing at positions 1 and 50:
    //    ZERO writes sent, note & choice preserved, Reload inbox recovers and saves with note.
    const cases: Array<{ label: string; listing: unknown; detail?: string; recoverTo: string }> = [
      ...badListingGraders.map((g) => ({ label: `listing=${String(g)}`, listing: g, recoverTo: "user:101" })),
      { label: "contradictory detail vs listing", listing: "user:B", detail: "user:A", recoverTo: "user:A" },
    ];
    for (const mode of [1, 50] as const) {
      for (const c of cases) {
        await renderSession(mode, c.listing, c.recoverTo, c.detail);
        const noteInput = await typeNote("Keep this wording note");
        write.mockResolvedValue(jsonRes(validReceipt(mode, "keep", { grader: c.recoverTo })));

        await act(async () => {
          clickButton(container, "Keep");
        });
        await flush(6);
        expect(write).toHaveBeenCalledTimes(0);
        expect(container.textContent).toContain(IDENTITY_ERR);
        expect(noteInput.value).toBe("Keep this wording note");
        const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement | null;
        expect(reloadBtn).not.toBeNull();
        expect(reloadBtn?.getAttribute("data-blocked-choice")).toBe("keep");

        // Changing choice while identity is still unusable still sends ZERO writes
        await act(async () => {
          clickButton(container, "Great");
        });
        await flush(6);
        expect(write).toHaveBeenCalledTimes(0);
        expect(reloadBtn?.getAttribute("data-blocked-choice")).toBe("great");
        expect(noteInput.value).toBe("Keep this wording note");

        // Recover listing identity via Reload inbox -> note preserved, next Keep sends 1 write with note
        const prevRead = read.getMockImplementation()!;
        read.mockImplementation(async (url: string) => {
          if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
            return prevRead(url);
          }
          if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
            return prevRead(url);
          }
          const orig = (await prevRead(url)) as Record<string, unknown>;
          return { ...orig, grader: c.recoverTo };
        });
        await act(async () => {
          reloadBtn!.click();
        });
        await flush(6);
        expect(container.textContent).not.toContain(IDENTITY_ERR);
        expect(noteInput.value).toBe("Keep this wording note");

        await act(async () => {
          clickButton(container, "Keep");
        });
        await flush(10);
        expect(write).toHaveBeenCalledTimes(1);
        const sentBody = JSON.parse(String((write.mock.calls[0][2] as RequestInit).body));
        expect(sentBody.note).toBe("Keep this wording note");
        if (mode === 1) {
          expect(container.textContent).toContain("Will Harbor Club 2 announce");
        } else {
          expect(container.textContent).toContain("50 of 50 cards finished");
        }
      }
    }

    // 2) 429 retry when an in-flight listing refresh loses identity during the retry wait: ZERO retries sent!
    await act(async () => {
      root?.unmount();
    });
    root = createRoot(container);
    jest.clearAllMocks();
    let deferNextListing = false;
    let deferNextDetail = false;
    let resolveInFlightBadListing: ((value: unknown) => void) | null = null;
    let resolveDeferredDetail: ((value: unknown) => void) | null = null;
    read.mockImplementation(async (url: string) => {
      if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
        return {
          batch_id: BATCH_ID,
          surface: SURFACE,
          total_items: 50,
          completed_count: 50,
          done_count: 50,
          grader: "user:101",
          grader_expert: true,
          used_for: "Private test.",
          labelers: [],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            known_clean_seen: 0,
            known_clean_kept: 0,
            passed: null,
          },
        };
      }
      if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
        if (deferNextDetail) {
          deferNextDetail = false;
          return new Promise((resolve) => {
            resolveDeferredDetail = resolve;
          });
        }
        return makeDetail(50);
      }
      if (deferNextListing) {
        deferNextListing = false;
        return new Promise((resolve) => {
          resolveInFlightBadListing = resolve;
        });
      }
      return {
        grader: "user:101",
        batches: [
          {
            batch_id: BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · test-50",
            short_label: "Daily drafts",
            total_items: 50,
            completed_count: 49,
            example_count: 0,
            used_for: "Private test.",
            start_here: true,
          },
        ],
      };
    });
    window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
    await act(async () => {
      root!.render(React.createElement(LabelPage));
    });
    await flush(10);
    // Click Continue (detail deferred), start a listing refresh on intro via visibilitychange, then open the card
    deferNextDetail = true;
    const openBtn429 = Array.from(container.querySelectorAll("button")).find((b) =>
      (b.textContent?.trim() ?? "").startsWith("Continue"),
    );
    await act(async () => {
      openBtn429?.click();
    });
    deferNextListing = true;
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      resolveDeferredDetail?.(makeDetail(50));
    });
    await flush(10);
    for (let i = 0; i < 4; i++) {
      const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
      );
      if (!startBtn) break;
      await act(async () => {
        startBtn.click();
      });
      await flush(6);
    }
    await typeNote("Retry note stays");
    let firstPostStartedResolve: (() => void) | null = null;
    const firstPostStarted = new Promise<void>((r) => {
      firstPostStartedResolve = r;
    });
    write.mockImplementationOnce(async () => {
      firstPostStartedResolve?.();
      return {
        ok: false,
        status: 429,
        headers: { get: (k: string) => (k.toLowerCase() === "retry-after" ? "0.15" : null) },
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.15 }),
        json: async () => ({ detail: "busy", retry_after: 0.15 }),
      } as unknown as Response;
    });
    await act(async () => {
      clickButton(container, "Keep");
    });
    await firstPostStarted;
    await act(async () => {
      resolveInFlightBadListing?.({
        grader: null,
        batches: [
          {
            batch_id: BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · test-50",
            short_label: "Daily drafts",
            total_items: 50,
            completed_count: 49,
            example_count: 0,
            used_for: "Private test.",
            start_here: true,
          },
        ],
      });
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 250));
    });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(container.textContent).not.toContain("50 of 50 cards finished");

    // 3) Reopen of completed listing (0 remaining) with missing/blank/numeric listing identity fails closed
    for (const bad of badListingGraders) {
      for (const badSummaryGrader of ["__OMIT__", "user:C"]) {
        await renderSession("done", bad, badSummaryGrader);
        expect(container.textContent).not.toContain("50 of 50 cards finished");
        expect(container.textContent).toContain("Could not verify completion. Try again or reload the inbox.");
      }
    }

    // 4) Positive control: listing "user:101" rejects "user:999" and accepts "user:101"
    await renderSession(50, "user:101", "user:101");
    write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep", { grader: "user:999" })));
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(10);
    expect(container.textContent).not.toContain("50 of 50 cards finished");
    expect(container.textContent).toContain("Could not verify this answer. Try again or reload the inbox.");

    write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep", { grader: "user:101" })));
    await act(async () => {
      clickButton(container, "Keep");
    });
    await flush(10);
    expect(container.textContent).toContain("50 of 50 cards finished");
    expect(container.textContent).not.toContain("Could not verify completion");
  });

  it("pins original expected grader across A->B/invalid changes during 429 retry, held response, JSON parse, summary read, and blocks stale Reload inbox recovery (Coordinator 7896546328, Checker 7896668989)", async () => {
    const IDENTITY_ERR = "Could not verify your account for this set. Reload the inbox before saving.";
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";

    const openWithPendingListing = async (mode: 1 | 50) => {
      await act(async () => {
        root?.unmount();
      });
      root = createRoot(container);
      jest.clearAllMocks();
      let deferList = false;
      let deferDetail = false;
      let resolvePendingList: ((v: unknown) => void) | null = null;
      let resolvePendingDetail: ((v: unknown) => void) | null = null;
      let summaryImpl: (() => Promise<unknown>) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          if (summaryImpl) return summaryImpl();
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:101",
            grader_expert: true,
            used_for: "Private test.",
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
          };
        }
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (deferDetail) {
            deferDetail = false;
            return new Promise((r) => { resolvePendingDetail = r; });
          }
          return makeDetail(mode);
        }
        if (deferList) {
          deferList = false;
          return new Promise((r) => { resolvePendingList = r; });
        }
        return {
          grader: "user:101",
          batches: [
            {
              batch_id: BATCH_ID,
              surface: SURFACE,
              question_kind: "keep_fix_drop",
              title: "Daily drafts · test-50",
              short_label: "Daily drafts",
              total_items: 50,
              completed_count: mode === 1 ? 0 : 49,
              example_count: 0,
              used_for: "Private test.",
              start_here: true,
            },
          ],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => {
        root!.render(React.createElement(LabelPage));
      });
      await flush(10);
      deferDetail = true;
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent?.trim() ?? "").startsWith(mode === 1 ? "Start cards" : "Continue"),
      );
      await act(async () => { openBtn?.click(); });
      deferList = true;
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      await act(async () => { resolvePendingDetail?.(makeDetail(mode)); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!startBtn) break;
        await act(async () => { startBtn.click(); });
        await flush(6);
      }
      return {
        resolveList: (grader: unknown, batches?: unknown[]) =>
          resolvePendingList?.({
            ...(grader !== undefined ? { grader } : {}),
            batches: batches ?? [
              {
                batch_id: BATCH_ID,
                surface: SURFACE,
                question_kind: "keep_fix_drop",
                title: "Daily drafts · test-50",
                short_label: "Daily drafts",
                total_items: 50,
                completed_count: mode === 1 ? 0 : 49,
                example_count: 0,
                used_for: "Private test.",
                start_here: true,
              },
            ],
          }),
        setSummaryImpl: (fn: (() => Promise<unknown>) | null) => { summaryImpl = fn; },
      };
    };

    // 1) A -> valid B during 429 retry wait: 0 retries sent, never completes
    const s1 = await openWithPendingListing(50);
    let p1Started!: () => void;
    const p1P = new Promise<void>((r) => { p1Started = r; });
    write.mockImplementationOnce(async () => {
      p1Started();
      return {
        ok: false,
        status: 429,
        headers: { get: (k: string) => (k.toLowerCase() === "retry-after" ? "0.15" : null) },
        text: async () => JSON.stringify({ detail: "busy", retry_after: 0.15 }),
        json: async () => ({ detail: "busy", retry_after: 0.15 }),
      } as unknown as Response;
    });
    await act(async () => { clickButton(container, "Keep"); });
    await p1P;
    await act(async () => { s1.resolveList("user:B"); });
    await act(async () => { await new Promise((r) => setTimeout(r, 250)); });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(1);
    expect(container.textContent).not.toContain("50 of 50 cards finished");

    // 2) A -> valid B while initial response is held (no 429): valid B receipt never advances
    const s2 = await openWithPendingListing(1);
    let resolvePost2!: (r: Response) => void;
    write.mockImplementationOnce(() => new Promise((r) => { resolvePost2 = r; }));
    await act(async () => { clickButton(container, "Keep"); });
    await act(async () => { s2.resolveList("user:B"); });
    await act(async () => { resolvePost2(jsonRes(validReceipt(1, "keep", { grader: "user:B" }))); });
    await flush(10);
    expect(container.textContent).not.toContain("Will Harbor Club 2 announce");

    // 3) A -> valid B while res.json() is held (no 429): valid A receipt still never advances
    const s3 = await openWithPendingListing(1);
    let resolveJson3!: (v: unknown) => void;
    write.mockResolvedValueOnce({
      ok: true,
      status: 200,
      headers: { get: () => null },
      text: async () => "",
      json: () => new Promise((r) => { resolveJson3 = r; }),
    } as unknown as Response);
    await act(async () => { clickButton(container, "Keep"); });
    await flush(4);
    await act(async () => { s3.resolveList("user:B"); });
    await act(async () => { resolveJson3(validReceipt(1, "keep", { grader: "user:101" })); });
    await flush(10);
    expect(container.textContent).not.toContain("Will Harbor Club 2 announce");

    // 4) A -> valid B or invalid identity while summary read is held after A's receipt: never completes
    for (const bad of ["user:B", null, undefined, "", "   ", 123] as unknown[]) {
      const s4 = await openWithPendingListing(50);
      let resolveSummary4!: (v: unknown) => void;
      s4.setSummaryImpl(() => new Promise((r) => { resolveSummary4 = r; }));
      write.mockResolvedValueOnce(jsonRes(validReceipt(50, "keep", { grader: "user:101" })));
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      await act(async () => { s4.resolveList(bad); });
      await act(async () => {
        resolveSummary4({
          batch_id: BATCH_ID,
          surface: SURFACE,
          total_items: 50,
          completed_count: 50,
          done_count: 50,
          grader: "user:101",
          grader_expert: true,
          used_for: "Private test.",
          labelers: [],
          other_labeler_count: 0,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            known_clean_seen: 0,
            known_clean_kept: 0,
            passed: null,
          },
        });
      });
      await flush(10);
      expect(container.textContent).not.toContain("50 of 50 cards finished");
    }

    // 5) Reload inbox returning valid grader but empty batches or completed_count=50 keeps clicks blocked (0 writes)
    for (const badBatches of [
      [],
      [{
        batch_id: BATCH_ID,
        surface: SURFACE,
        question_kind: "keep_fix_drop",
        title: "Daily drafts · test-50",
        short_label: "Daily drafts",
        total_items: 50,
        completed_count: 50,
        example_count: 0,
        used_for: "Private test.",
        start_here: true,
      }],
    ]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      let phase: "initial" | "reload" = "initial";
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          return makeDetail(50);
        }
        return phase === "initial"
          ? {
              grader: null,
              batches: [{
                batch_id: BATCH_ID,
                surface: SURFACE,
                question_kind: "keep_fix_drop",
                title: "Daily drafts · test-50",
                short_label: "Daily drafts",
                total_items: 50,
                completed_count: 49,
                example_count: 0,
                used_for: "Private test.",
                start_here: true,
              }],
            }
          : { grader: "user:101", batches: badBatches };
      });
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn5 = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent?.trim() ?? "").startsWith("Continue"),
      );
      await act(async () => { openBtn5?.click(); });
      await flush(10);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
      expect(container.textContent).toContain(IDENTITY_ERR);
      phase = "reload";
      const reloadBtn5 = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn5.click(); });
      await flush(8);
      expect(write).toHaveBeenCalledTimes(0);
      expect(container.textContent).toContain(CHANGED_ERR);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
    }
  });

  it("blocks second click without reload, blocks clicks during in-flight reload, and refuses to unlock A's retained draft for account B (Checker 7903109869)", async () => {
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";
    const setInputValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    const mountAndTriggerSwitch = async (mode: 1 | 50, reloadImpl?: () => Promise<unknown>) => {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      let deferList = false;
      let deferDetail = false;
      let resolvePendingList: ((v: unknown) => void) | null = null;
      let resolvePendingDetail: ((v: unknown) => void) | null = null;
      let useReloadMode = false;
      let reloadListImpl: (() => Promise<unknown>) | null = null;
      let reloadDetailImpl: (() => Promise<unknown>) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchSummaryPath(BATCH_ID) || url.includes("/summary")) {
          return {
            batch_id: BATCH_ID,
            surface: SURFACE,
            total_items: 50,
            completed_count: 50,
            done_count: 50,
            grader: "user:B",
            grader_expert: true,
            used_for: "Private test.",
            labelers: [],
            other_labeler_count: 0,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            answer_counts: { great: 0, keep: 50, fix: 0, dull: 0, drop: 0 },
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              known_clean_seen: 0,
              known_clean_kept: 0,
              passed: null,
            },
          };
        }
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (useReloadMode && reloadDetailImpl) return reloadDetailImpl();
          if (deferDetail) {
            deferDetail = false;
            return new Promise((r) => { resolvePendingDetail = r; });
          }
          return makeDetail(mode);
        }
        if (useReloadMode && reloadListImpl) return reloadListImpl();
        if (useReloadMode && reloadImpl) return reloadImpl();
        if (deferList) {
          deferList = false;
          return new Promise((r) => { resolvePendingList = r; });
        }
        return {
          grader: "user:101",
          batches: [{
            batch_id: BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · test-50",
            short_label: "Daily drafts",
            total_items: 50,
            completed_count: mode === 1 ? 0 : 49,
            example_count: 0,
            used_for: "Private test.",
            start_here: true,
          }],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      deferDetail = true;
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        (b.textContent?.trim() ?? "").startsWith(mode === 1 ? "Start cards" : "Continue"),
      );
      await act(async () => { openBtn?.click(); });
      deferList = true;
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      await act(async () => { resolvePendingDetail?.(makeDetail(mode)); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""),
        );
        if (!startBtn) break;
        await act(async () => { startBtn.click(); });
        await flush(6);
      }
      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) {
        await act(async () => { addLink.click(); });
        await flush(4);
      }
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => { setInputValue(noteInput, "Owner A private note"); });

      let resolvePost!: (r: Response) => void;
      write.mockImplementationOnce(() => new Promise((r) => { resolvePost = r; }));
      await act(async () => { clickButton(container, "Keep"); });
      await act(async () => {
        resolvePendingList?.({
          grader: "user:B",
          batches: [{
            batch_id: BATCH_ID,
            surface: SURFACE,
            question_kind: "keep_fix_drop",
            title: "Daily drafts · test-50",
            short_label: "Daily drafts",
            total_items: 50,
            completed_count: mode === 1 ? 0 : 49,
            example_count: 0,
            used_for: "Private test.",
            start_here: true,
          }],
        });
      });
      await act(async () => { resolvePost(jsonRes(validReceipt(mode, "keep", { grader: "user:B" }))); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(1);
      expect(noteInput.value).toBe("Owner A private note");
      expect(container.textContent).not.toContain("Will Harbor Club 2 announce");
      expect(container.textContent).not.toContain("50 of 50 cards finished");

      return {
        noteInput,
        enterReloadMode: (
          listFn: () => Promise<unknown>,
          detailFn?: () => Promise<unknown>,
        ) => {
          useReloadMode = true;
          reloadListImpl = listFn;
          reloadDetailImpl = detailFn ?? null;
        },
      };
    };

    // 1) Clicking again WITHOUT Reload inbox at pos 1 and pos 50 sends ZERO extra POSTs
    for (const mode of [1, 50] as const) {
      const ctx = await mountAndTriggerSwitch(mode);
      write.mockResolvedValue(jsonRes(validReceipt(mode, "keep", { grader: "user:B" })));
      await act(async () => { clickButton(container, "Keep"); });
      await flush(8);
      expect(write).toHaveBeenCalledTimes(1);
      expect(ctx.noteInput.value).toBe("Owner A private note");
      expect(container.textContent).not.toContain("Will Harbor Club 2 announce");
      expect(container.textContent).not.toContain("50 of 50 cards finished");
    }

    // 2) While Reload inbox is in flight (held listing), clicking sends ZERO extra POSTs
    const ctx2 = await mountAndTriggerSwitch(1);
    let resolveHeldReloadList!: (v: unknown) => void;
    ctx2.enterReloadMode(() => new Promise((r) => { resolveHeldReloadList = r; }));
    const reloadBtn2 = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
    await act(async () => { reloadBtn2.click(); });
    write.mockResolvedValue(jsonRes(validReceipt(1, "keep", { grader: "user:B" })));
    await act(async () => { clickButton(container, "Keep"); });
    await flush(6);
    expect(write).toHaveBeenCalledTimes(1);

    // 3) Completing Reload inbox with valid B and same item_key STILL refuses to unlock A's retained note for B
    await act(async () => {
      resolveHeldReloadList({
        grader: "user:B",
        batches: [{
          batch_id: BATCH_ID,
          surface: SURFACE,
          question_kind: "keep_fix_drop",
          title: "Daily drafts · test-50",
          short_label: "Daily drafts",
          total_items: 50,
          completed_count: 0,
          example_count: 0,
          used_for: "Private test.",
          start_here: true,
        }],
      });
    });
    await flush(10);
    expect(container.textContent).toContain(CHANGED_ERR);
    await act(async () => { clickButton(container, "Keep"); });
    await flush(8);
    expect(write).toHaveBeenCalledTimes(1);
    expect(container.textContent).not.toContain("Will Harbor Club 2 announce");

    // 4) Positive control: intact A recovery (user:101 + same item_key) clears the block and advances cleanly
    const ctx4 = await mountAndTriggerSwitch(1);
    ctx4.enterReloadMode(
      async () => ({
        grader: "user:101",
        batches: [{
          batch_id: BATCH_ID,
          surface: SURFACE,
          question_kind: "keep_fix_drop",
          title: "Daily drafts · test-50",
          short_label: "Daily drafts",
          total_items: 50,
          completed_count: 0,
          example_count: 0,
          used_for: "Private test.",
          start_here: true,
        }],
      }),
      async () => makeDetail(1),
    );
    const reloadBtn4 = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
    await act(async () => { reloadBtn4.click(); });
    await flush(10);
    write.mockResolvedValueOnce(jsonRes(validReceipt(1, "keep", { grader: "user:101" })));
    await act(async () => { clickButton(container, "Keep"); });
    await flush(10);
    expect(write).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain("Will Harbor Club 2 announce");
  });

  it("blocks stale private draft after ordinary listing update, enforces 6-field reload detail match, and refuses stale delayed open (Coordinator 7903255703, Checker 7903306467)", async () => {
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";
    const setInputValue = (el: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    // 1) Ordinary delayed listing update removing/finishing/changing total/advancing count blocks save (0 writes) & preserves note
    for (const badBatches of [
      [],
      [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 50, example_count: 0, used_for: "Private test.", start_here: true }],
      [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 49, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
      [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 1, example_count: 0, used_for: "Private test.", start_here: true }],
    ]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      let deferList = false;
      let deferDetail = false;
      let resolvePendingList: ((v: unknown) => void) | null = null;
      let resolvePendingDetail: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (deferDetail) { deferDetail = false; return new Promise((r) => { resolvePendingDetail = r; }); }
          return makeDetail(1);
        }
        if (deferList) { deferList = false; return new Promise((r) => { resolvePendingList = r; }); }
        return {
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      deferDetail = true;
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) => (b.textContent?.trim() ?? "").startsWith("Start cards"));
      await act(async () => { openBtn?.click(); });
      deferList = true;
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      await act(async () => { resolvePendingDetail?.(makeDetail(1)); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) => /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""));
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }
      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) { await act(async () => { addLink.click(); }); await flush(4); }
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => { setInputValue(noteInput, "Ordinary update note"); });
      await act(async () => { resolvePendingList?.({ grader: "user:101", batches: badBatches }); });
      await flush(10);
      expect(container.textContent).toContain(CHANGED_ERR);
      expect(noteInput.value).toBe("Ordinary update note");
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
    }

    // 2) Reload inbox where freshDetail mismatches batch_id, position, total_items, or already_completed stays blocked (0 writes)
    for (const mutateDetail of [
      (d: ReturnType<typeof makeDetail>) => ({ ...d, batch_id: "label-drafts-other" }),
      (d: ReturnType<typeof makeDetail>) => ({ ...d, items: [{ ...d.items[0], position: 2 }, ...d.items.slice(1)] }),
      (d: ReturnType<typeof makeDetail>) => ({ ...d, total_items: 49 }),
      (d: ReturnType<typeof makeDetail>) => ({ ...d, already_completed: 1 }),
    ]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      let phase: "initial" | "reload" = "initial";
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          const base = makeDetail(1);
          return phase === "reload" ? mutateDetail(base) : base;
        }
        return {
          grader: phase === "initial" ? null : "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) => (b.textContent?.trim() ?? "").startsWith("Start cards"));
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) => /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""));
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
      phase = "reload";
      const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn.click(); });
      await flush(8);
      expect(container.textContent).toContain(CHANGED_ERR);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
    }

    // 3) Stale delayed open arriving after newer completed listing refuses to render the old card (Checker 7903306467)
    await act(async () => { root?.unmount(); });
    root = createRoot(container);
    jest.clearAllMocks();
    let deferList3 = false;
    let deferDetail3 = false;
    let resolveList3: ((v: unknown) => void) | null = null;
    let resolveDetail3: ((v: unknown) => void) | null = null;
    read.mockImplementation(async (url: string) => {
      if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
        if (deferDetail3) { deferDetail3 = false; return new Promise((r) => { resolveDetail3 = r; }); }
        return makeDetail(1);
      }
      if (deferList3) { deferList3 = false; return new Promise((r) => { resolveList3 = r; }); }
      return {
        grader: "user:101",
        batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
      };
    });
    window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
    await act(async () => { root!.render(React.createElement(LabelPage)); });
    await flush(10);
    deferDetail3 = true;
    const openBtn3 = Array.from(container.querySelectorAll("button")).find((b) => (b.textContent?.trim() ?? "").startsWith("Start cards"));
    await act(async () => { openBtn3?.click(); });
    deferList3 = true;
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    // Newer complete listing arrives BEFORE delayed detail
    await act(async () => {
      resolveList3?.({
        grader: "user:101",
        batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 50, example_count: 0, used_for: "Private test.", start_here: true }],
      });
    });
    await flush(8);
    await act(async () => { resolveDetail3?.(makeDetail(1)); });
    await flush(10);
    expect(container.textContent).not.toContain("Will Harbor Club 1 announce");
    expect(container.textContent).toContain("This set changed. Reopen it from the inbox.");
    expect(write).toHaveBeenCalledTimes(0);
  });

  it("retains highest confirmed progress across backward Reload inbox and regressing delayed open (Checker 7903892914)", async () => {
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";
    const makeDetailAt = (completed: number) => ({
      ...makeDetail(1),
      completed_count: completed,
      already_completed: completed,
      grader: "user:101",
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

    // 1) Reload inbox returning an older count after the page already saw a higher count stays blocked (0 writes)
    for (const { startPos, seenHigher } of [
      { startPos: 1, seenHigher: 50 },
      { startPos: 25, seenHigher: 50 },
      { startPos: 50, seenHigher: 50 },
      { startPos: 1, seenHigher: 1 },
      { startPos: 25, seenHigher: 25 },
    ]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      const startCompleted = startPos - 1;
      let deferList = false;
      let deferDetail = false;
      let resolveList: ((v: unknown) => void) | null = null;
      let resolveDetail: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (deferDetail) { deferDetail = false; return new Promise((r) => { resolveDetail = r; }); }
          return makeDetailAt(startCompleted);
        }
        if (deferList) { deferList = false; return new Promise((r) => { resolveList = r; }); }
        return {
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: startCompleted, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      deferDetail = true;
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      deferList = true;
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      await act(async () => { resolveDetail?.(makeDetailAt(startCompleted)); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) => /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""));
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }
      // Higher count arrives first -> blocks
      await act(async () => {
        resolveList?.({
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: seenHigher, example_count: 0, used_for: "Private test.", start_here: true }],
        });
      });
      await flush(8);
      expect(container.textContent).toContain(CHANGED_ERR);

      // Reload inbox returns OLDER count agreeing with displayed card -> MUST STILL BLOCK
      const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn.click(); });
      await flush(10);
      expect(container.textContent).toContain(CHANGED_ERR);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(6);
      expect(write).toHaveBeenCalledTimes(0);
    }

    // 2) Initial open: start with 2, 24, or 49 recorded, then regressing listing + agreeing delayed detail -> MUST BLOCK (0 writes)
    for (const initialCount of [2, 24, 49]) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      let deferList2 = false;
      let deferDetail2 = false;
      let resolveList2: ((v: unknown) => void) | null = null;
      let resolveDetail2: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (deferDetail2) { deferDetail2 = false; return new Promise((r) => { resolveDetail2 = r; }); }
          return makeDetailAt(initialCount);
        }
        if (deferList2) { deferList2 = false; return new Promise((r) => { resolveList2 = r; }); }
        return {
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: initialCount, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });
      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      deferDetail2 = true;
      const openBtn2 = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn2?.click(); });
      deferList2 = true;
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
      await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
      // Regressing listing arrives (initialCount - 1) before delayed detail
      await act(async () => {
        resolveList2?.({
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: initialCount - 1, example_count: 0, used_for: "Private test.", start_here: true }],
        });
      });
      await flush(8);
      await act(async () => { resolveDetail2?.(makeDetailAt(initialCount - 1)); });
      await flush(10);
      expect(container.textContent).toContain("This set changed. Reopen it from the inbox.");
      expect(write).toHaveBeenCalledTimes(0);
    }
  });

  it("keeps reload blocked when an ordinary refresh omits or resizes the set while reload detail is in flight (Coordinator 7904517608)", async () => {
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";
    const makeDetailAt = (completed: number) => ({
      ...makeDetail(1),
      completed_count: completed,
      already_completed: completed,
      grader: "user:101",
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

    for (const startPos of [1, 25, 50]) {
      const completed = startPos - 1;
      for (const badBatches of [
        [],
        [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 51, completed_count: completed, example_count: 0, used_for: "Private test.", start_here: true }],
      ]) {
        await act(async () => { root?.unmount(); });
        root = createRoot(container);
        jest.clearAllMocks();
        mockAuth.secret = "tok-owner";
        let holdToken = "";
        let deferReloadDetail = false;
        let resolveBgList: ((v: unknown) => void) | null = null;
        let resolveReloadDetail: ((v: unknown) => void) | null = null;
        read.mockImplementation(async (url: string, token?: string) => {
          if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
            if (deferReloadDetail) {
              deferReloadDetail = false;
              return new Promise((r) => { resolveReloadDetail = r; });
            }
            return makeDetailAt(completed);
          }
          if (holdToken && token === holdToken && url.includes("/api/admin/ranking/label/batches")) {
            return new Promise((r) => { resolveBgList = r; });
          }
          return {
            grader: "user:101",
            batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: completed, example_count: 0, used_for: "Private test.", start_here: true }],
          };
        });
        window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
        await act(async () => { root!.render(React.createElement(LabelPage)); });
        await flush(10);
        const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
        );
        await act(async () => { openBtn?.click(); });
        await flush(10);
        for (let i = 0; i < 4; i++) {
          const sb = Array.from(container.querySelectorAll("button")).find((b) => /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""));
          if (!sb) break;
          await act(async () => { sb.click(); });
          await flush(6);
        }
        const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
        if (addLink) { await act(async () => { addLink.click(); }); await flush(4); }
        const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
        await act(async () => { setInputValue(noteInput, "Preserve note across race"); });

        // First renewal omits the set to block and show Reload inbox
        holdToken = "tok-owner-r1";
        resolveBgList = null;
        mockAuth.secret = "tok-owner-r1";
        await act(async () => { root!.render(React.createElement(LabelPage)); });
        await flush(4);
        expect(resolveBgList).not.toBeNull();
        await act(async () => { (resolveBgList as ((v: unknown) => void) | null)?.({ grader: "user:101", batches: [] }); });
        await flush(8);
        expect(container.textContent).toContain(CHANGED_ERR);

        // Second renewal keeps ordinary refresh pending while Reload inbox holds freshDetail
        holdToken = "tok-owner-r2";
        resolveBgList = null;
        mockAuth.secret = "tok-owner-r2";
        await act(async () => { root!.render(React.createElement(LabelPage)); });
        await flush(4);
        expect(resolveBgList).not.toBeNull();
        holdToken = "";
        deferReloadDetail = true;
        const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
        await act(async () => { reloadBtn.click(); });
        await flush(6);
        // Ordinary refresh finishes with badBatches BEFORE reload detail resolves
        await act(async () => { (resolveBgList as ((v: unknown) => void) | null)?.({ grader: "user:101", batches: badBatches }); });
        await flush(6);
        // Delayed original detail resolves -> block MUST stay active, note preserved, 0 writes
        await act(async () => { resolveReloadDetail?.(makeDetailAt(completed)); });
        await flush(8);
        expect(container.textContent).toContain(CHANGED_ERR);
        expect(noteInput.value).toBe("Preserve note across race");
        await act(async () => { clickButton(container, "Keep"); });
        await flush(6);
        expect(write).toHaveBeenCalledTimes(0);
      }
    }
  });

  it("allows first intact reload to recover after an early Keep click during reload list or detail wait (Checker 7905011987)", async () => {
    const CHANGED_ERR = "This set changed or is no longer open for this account. Return to Labeling to reload.";
    const makeDetailAt = (completed: number) => ({
      ...makeDetail(1),
      completed_count: completed,
      already_completed: completed,
      grader: "user:101",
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

    for (const waitPhase of ["list", "detail"] as const) {
      await act(async () => { root?.unmount(); });
      root = createRoot(container);
      jest.clearAllMocks();
      mockAuth.secret = "tok-owner";
      let holdToken = "";
      let deferReloadList = false;
      let deferReloadDetail = false;
      let resolveBgList: ((v: unknown) => void) | null = null;
      let resolveReloadList: ((v: unknown) => void) | null = null;
      let resolveReloadDetail: ((v: unknown) => void) | null = null;
      read.mockImplementation(async (url: string, token?: string) => {
        if (url === batchDetailPath(BATCH_ID) || url.includes(`/batches/${BATCH_ID}`)) {
          if (deferReloadDetail) {
            deferReloadDetail = false;
            return new Promise((r) => { resolveReloadDetail = r; });
          }
          return makeDetailAt(0);
        }
        if (url.includes("/api/admin/ranking/label/batches")) {
          if (holdToken && token === holdToken) {
            return new Promise((r) => { resolveBgList = r; });
          }
          if (deferReloadList) {
            deferReloadList = false;
            return new Promise((r) => { resolveReloadList = r; });
          }
        }
        return {
          grader: "user:101",
          batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
        };
      });

      window.history.replaceState({}, "", `/grade/label?batch=${BATCH_ID}`);
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(10);
      const openBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        /^(Start cards|Continue)/.test(b.textContent?.trim() ?? ""),
      );
      await act(async () => { openBtn?.click(); });
      await flush(10);
      for (let i = 0; i < 4; i++) {
        const sb = Array.from(container.querySelectorAll("button")).find((b) => /^(Got it|Start|Continue)/i.test(b.textContent?.trim() ?? ""));
        if (!sb) break;
        await act(async () => { sb.click(); });
        await flush(6);
      }

      // Omission blocks and reveals Reload inbox
      holdToken = "tok-owner-omit";
      mockAuth.secret = "tok-owner-omit";
      await act(async () => { root!.render(React.createElement(LabelPage)); });
      await flush(4);
      await act(async () => { resolveBgList?.({ grader: "user:101", batches: [] }); });
      await flush(8);
      expect(container.textContent).toContain(CHANGED_ERR);
      holdToken = "";

      // Start Reload inbox holding either list or detail; tap Keep during the wait (must send 0 writes)
      if (waitPhase === "list") deferReloadList = true;
      else deferReloadDetail = true;
      const reloadBtn = container.querySelector('[data-testid="private-draft-reload-inbox"]') as HTMLButtonElement;
      await act(async () => { reloadBtn.click(); });
      await flush(4);
      await act(async () => { clickButton(container, "Keep"); });
      await flush(4);
      expect(write).toHaveBeenCalledTimes(0);

      // Resolve intact reload -> first reload MUST recover and next Keep saves once
      const intactList = {
        grader: "user:101",
        batches: [{ batch_id: BATCH_ID, surface: SURFACE, question_kind: "keep_fix_drop", title: "Daily drafts · test-50", short_label: "Daily drafts", total_items: 50, completed_count: 0, example_count: 0, used_for: "Private test.", start_here: true }],
      };
      if (waitPhase === "list") {
        await act(async () => { resolveReloadList?.(intactList); });
      } else {
        await act(async () => { resolveReloadDetail?.(makeDetailAt(0)); });
      }
      await flush(10);
      expect(container.textContent).not.toContain(CHANGED_ERR);

      write.mockResolvedValueOnce(jsonRes({
        status: "ok",
        batch_id: BATCH_ID,
        surface: SURFACE,
        item_key: "draft-item-1",
        position: 1,
        answer: "keep",
        grader: "user:101",
        expert: true,
      }, 200));
      await act(async () => { clickButton(container, "Keep"); });
      await flush(10);
      expect(write).toHaveBeenCalledTimes(1);
    }
  });
});
