/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import CuFactLabelCard, {
  CU_FACTS_HREF,
  cuFactsQueueSummaryPath,
  parseCuFactsSummary,
} from "@/app/grade/label/CuFactLabelCard";
import CuFactsLabelPage from "@/app/grade/label/cu-facts/page";
import {
  buildCuLabelPayload,
  buildInitialDraft,
  draftCompletionMissing,
  parseEvidenceNoteAndVerdicts,
  type CuFactQueueItem,
  type CuFactQueueResponse,
} from "@/app/grade/label/cuFactsModel";
import { adminFetchJSON } from "@/lib/adminFetch";

const mockSession = {
  mode: "account",
  accessLevel: "owner",
  secret: "made-up-token",
  email: "tester@example.com",
  displayName: "Maya",
  clearSecret: jest.fn(),
};

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"),
  adminFetchJSON: jest.fn(),
}));

const mockAdminFetchJSON = jest.mocked(adminFetchJSON);

const INVENTED_ITEM_1: CuFactQueueItem = {
  market_id: 900101,
  title: "Harbor City transit line opens above 5 stations in 2024?",
  source: "site_a",
  category: "local",
  rules_text: "Resolves Yes if more than 5 new stations open by June 10, 2024.",
  outcome_names: ["Yes", "No"],
  subject_candidates: ["Harbor City", "Transit Board"],
  date_candidates: ["2024-06-10"],
  own_label: null,
  pair_complete: false,
  peer_labels: [{ rater: "Devon", geography_answer: "global", stakes: 5 }],
};

const INVENTED_ITEM_2: CuFactQueueItem = {
  market_id: 900102,
  title: "Port Lark ferry riders reach 100k in June 2024?",
  source: "site_b",
  category: "economy",
  outcome_names: ["Yes", "No"],
  subject_candidates: ["Port Lark"],
  date_candidates: ["2024-06-10"],
  own_label: null,
  pair_complete: false,
};

function queuePayload(overrides: Partial<CuFactQueueResponse> = {}): CuFactQueueResponse {
  return {
    split: "sealed",
    role: "helper",
    scope: "shared_100",
    rater: "Maya",
    dataset_file_present: true,
    sealed_locked: false,
    own_revision_summary: {
      total_finished: 0,
      flagged_unsure_count: 0,
      cards_revised: 0,
      answers_changed: 0,
    },
    claim_vocabulary: {
      measures: ["event_count", "result", "election_result"],
      comparators: ["eq", "gt", "gte", "lt", "lte", "range"],
      horizon_kinds: ["annual", "daily", "monthly"],
      special_options: ["none_of_these"],
    },
    total_in_scope: 2,
    completed_by_rater: 0,
    remaining: 2,
    items: [INVENTED_ITEM_1, INVENTED_ITEM_2],
    ...overrides,
  };
}

let host: HTMLDivElement;
let root: Root;

async function flush(ticks = 6) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

beforeAll(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
});

beforeEach(() => {
  mockSession.accessLevel = "owner";
  mockSession.displayName = "Maya";
  mockAdminFetchJSON.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe("cuFactsModel", () => {
  test("never reads peer_labels into initial draft (blind isolation)", () => {
    const draft = buildInitialDraft(INVENTED_ITEM_1);
    expect(draft.geography).toBe("");
    expect(draft.stakes).toBeNull();
    expect(draft.subjectMode).toBeNull();
  });

  test("validates required slots and builds API-compatible payload", () => {
    const empty = buildInitialDraft(INVENTED_ITEM_1);
    expect(draftCompletionMissing(empty)).toEqual([
      "who or what",
      "event day or window",
      "region",
      "stakes (1-5)",
      "breadth (1-5)",
    ]);
    const payload = buildCuLabelPayload({
      split: "sealed",
      role: "helper",
      rater: "Maya",
      marketId: 900101,
      draft: {
        ...empty,
        subjectMode: "candidate",
        selectedSubjects: ["Harbor City"],
        dateMode: "date",
        eventDate: "2024-06-10",
        geography: "local",
        structure: "neither",
        measure: "event_count",
        comparator: "gt",
        thresholdValue: "5",
        thresholdUnit: "stations",
        horizonKind: "annual",
        windowDate: "2024-06-10",
        stakes: 2,
        breadth: 3,
        factVerdicts: {
          subject: "right",
          measure: "right",
          window: "right",
          threshold: "abstain",
        },
      },
    });
    expect(payload.flagged_unsure).toBe(true);
    expect(payload.geography_answer).toBe("local");
    expect(payload.subjects_answer).toEqual({
      selection_kind: "candidate",
      selected: ["Harbor City"],
    });
    expect(String(payload.evidence_note)).toContain("threshold:abstain");
  });

  test("round-trips save and reopen using selection_kind/selected across all 3 choices, 2 roles, and 2 splits", () => {
    const choices: Array<{
      subjectMode: "candidate" | "none_of_these" | "not_sure";
      selectedSubjects: string[];
      expected: { selection_kind: string; selected: string[] };
    }> = [
      {
        subjectMode: "candidate",
        selectedSubjects: ["Harbor City", "Transit Board"],
        expected: { selection_kind: "candidate", selected: ["Harbor City", "Transit Board"] },
      },
      {
        subjectMode: "none_of_these",
        selectedSubjects: [],
        expected: { selection_kind: "none_of_these", selected: [] },
      },
      {
        subjectMode: "not_sure",
        selectedSubjects: [],
        expected: { selection_kind: "not_sure", selected: [] },
      },
    ];
    const roles: Array<"helper" | "primary"> = ["helper", "primary"];
    const splits: Array<"sealed" | "dev"> = ["sealed", "dev"];

    for (const split of splits) {
      for (const role of roles) {
        for (const choice of choices) {
          const base = buildInitialDraft(INVENTED_ITEM_1);
          const payload = buildCuLabelPayload({
            split,
            role,
            rater: "Maya",
            marketId: INVENTED_ITEM_1.market_id,
            draft: {
              ...base,
              subjectMode: choice.subjectMode,
              selectedSubjects: choice.selectedSubjects,
              dateMode: "date",
              eventDate: "2024-06-10",
              geography: "local",
              stakes: 2,
              breadth: 3,
            },
          });
          expect(payload.dataset_split).toBe(split);
          expect(payload.role).toBe(role);
          expect(payload.subjects_answer).toEqual(choice.expected);
          expect(payload.subjects_answer).not.toHaveProperty("mode");
          expect(payload.subjects_answer).not.toHaveProperty("names");

          const reopened = buildInitialDraft({
            ...INVENTED_ITEM_1,
            own_label: payload as CuFactQueueItem["own_label"],
          });
          expect(reopened.subjectMode).toBe(choice.subjectMode);
          expect(reopened.selectedSubjects).toEqual(choice.expected.selected);
          expect(reopened.eventDate).toBe("2024-06-10");
          expect(reopened.geography).toBe("local");
          expect(reopened.stakes).toBe(2);
          expect(reopened.breadth).toBe(3);
        }
      }
    }

    // Custom server answers reopen with selected names preserved.
    const customReopened = buildInitialDraft({
      ...INVENTED_ITEM_1,
      own_label: {
        subjects_answer: { selection_kind: "custom", selected: ["Metro Authority"] },
      },
    });
    expect(customReopened.subjectMode).toBe("candidate");
    expect(customReopened.selectedSubjects).toEqual(["Metro Authority"]);
  });

  test("restores saved verdict chips alongside free text and rebuilds facts= cleanly", () => {
    const rawNote = "Checked rules | mentions facts=2 already | facts=subject:right,threshold:wrong";
    const parsed = parseEvidenceNoteAndVerdicts(rawNote);
    expect(parsed.evidenceNote).toBe("Checked rules | mentions facts=2 already");
    expect(parsed.factVerdicts).toEqual({
      subject: "right",
      measure: null,
      window: null,
      threshold: "wrong",
    });

    const reopened = buildInitialDraft({
      ...INVENTED_ITEM_1,
      own_label: {
        subjects_answer: { selection_kind: "candidate", selected: ["Harbor City"] },
        event_date_answer: "2024-06-10",
        geography_answer: "local",
        stakes: 2,
        breadth: 3,
        evidence_note: rawNote,
      },
    });
    expect(reopened.evidenceNote).toBe("Checked rules | mentions facts=2 already");
    expect(reopened.factVerdicts).toEqual({
      subject: "right",
      measure: null,
      window: null,
      threshold: "wrong",
    });

    // Updating one chip keeps free text + untouched chip and never duplicates facts=.
    const updated = buildCuLabelPayload({
      split: "sealed",
      role: "helper",
      rater: "Maya",
      marketId: INVENTED_ITEM_1.market_id,
      draft: {
        ...reopened,
        factVerdicts: { ...reopened.factVerdicts, threshold: "right" },
      },
    });
    expect(updated.evidence_note).toBe(
      "Checked rules | mentions facts=2 already | facts=subject:right,threshold:right",
    );
    expect(String(updated.evidence_note).match(/facts=subject:/g)).toHaveLength(1);

    // Clearing all chips preserves free text and omits serialized facts=.
    const cleared = buildCuLabelPayload({
      split: "sealed",
      role: "helper",
      rater: "Maya",
      marketId: INVENTED_ITEM_1.market_id,
      draft: {
        ...reopened,
        evidenceNote: rawNote,
        factVerdicts: { subject: null, measure: null, window: null, threshold: null },
      },
    });
    expect(cleared.evidence_note).toBe("Checked rules | mentions facts=2 already");
  });
});

describe("CuFactLabelCard", () => {
  test("renders count, practice badge, and link cleanly", async () => {
    expect(cuFactsQueueSummaryPath("Maya")).toContain("split=sealed");
    expect(cuFactsQueueSummaryPath("Maya")).toContain("role=helper");
    expect(parseCuFactsSummary({ dataset_file_present: false })).toMatchObject({
      datasetPresent: false,
    });

    await act(async () => {
      root.render(
        <CuFactLabelCard
          summary={{ remaining: 14, total: 100, sealedLocked: false, datasetPresent: true }}
        />,
      );
    });
    const card = host.querySelector<HTMLAnchorElement>('[data-testid="label-inbox-cu-facts-card"]');
    expect(card?.getAttribute("href")).toBe(CU_FACTS_HREF);
    expect(card?.textContent).toContain("14 left");

    await act(async () => {
      root.render(
        <CuFactLabelCard
          summary={{ remaining: 0, total: 100, sealedLocked: true, datasetPresent: true }}
        />,
      );
    });
    expect(host.textContent).toContain("Practice first");
  });
});

describe("CuFactsLabelPage", () => {
  test("supports 1-tap grading, blind isolation, save, and Back/undo revision", async () => {
    mockAdminFetchJSON.mockImplementation(async (path: string) => {
      if (path.includes("/cu-labeling/queue")) return queuePayload();
      if (path.includes("/cu-labeling/label")) return { ok: true };
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    // Blind badge present; peer answer ("Devon" / "global") is NEVER shown.
    expect(host.querySelector('[data-testid="cu-blind-badge"]')?.textContent).toContain(
      "Blind: peer hidden",
    );
    expect(host.textContent).not.toContain("Devon");
    expect(host.textContent).toContain("Harbor City transit line");

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };

    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-verdict-subject-right");
    await click("cu-verdict-threshold-wrong");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();

    const saveCall = mockAdminFetchJSON.mock.calls.find(([p]) =>
      String(p).includes("/cu-labeling/label"),
    );
    expect(saveCall).toBeDefined();
    const sentBody = JSON.parse(String(saveCall?.[2]?.body));
    expect(sentBody.market_id).toBe(900101);
    expect(sentBody.role).toBe("helper");
    expect(sentBody.subjects_answer).toEqual({
      selection_kind: "candidate",
      selected: ["Harbor City"],
    });
    expect(sentBody.geography_answer).toBe("local");
    expect(sentBody.stakes).toBe(2);
    expect(sentBody.breadth).toBe(3);

    // Advances to card 2
    expect(host.textContent).toContain("Port Lark ferry riders");

    // Back / undo restores card 1 with prior selection intact
    await click("cu-facts-back");
    await flush();
    expect(host.textContent).toContain("Harbor City transit line");
    expect(host.querySelector('[data-testid="cu-geo-local"]')?.getAttribute("aria-pressed")).toBe(
      "true",
    );
    expect(host.querySelector('[data-testid="cu-facts-notice"]')?.textContent).toContain(
      "Restored previous card",
    );
  });

  test("shows practice CTA when sealed set is locked", async () => {
    mockAdminFetchJSON.mockImplementation(async () =>
      queuePayload({ sealed_locked: true, items: [], remaining: 0 }),
    );
    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    expect(host.querySelector('[data-testid="cu-sealed-locked"]')).not.toBeNull();
    expect(host.textContent).toContain("Start practice round");
  });

  test("preserves free text and saves verdict edits through two Review completed reopens", async () => {
    let savedLabel: CuFactQueueItem["own_label"] = {
      evidence_note: "Checked rules text",
    };
    const queuePaths: string[] = [];
    const savedBodies: Array<Record<string, unknown>> = [];

    mockAdminFetchJSON.mockImplementation(async (path: string, _secret: string, init?: RequestInit) => {
      if (path.includes("/cu-labeling/queue")) {
        queuePaths.push(path);
        const isReview = path.includes("include_completed=true");
        const items =
          isReview || savedBodies.length === 0
            ? [{ ...INVENTED_ITEM_1, own_label: savedLabel }]
            : [];
        return queuePayload({
          total_in_scope: 1,
          completed_by_rater: savedBodies.length === 0 ? 0 : 1,
          remaining: savedBodies.length === 0 ? 1 : 0,
          items,
        });
      }
      if (path.includes("/cu-labeling/label")) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        savedBodies.push(body);
        savedLabel = body as CuFactQueueItem["own_label"];
        return { ok: true };
      }
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };
    const pressed = (testId: string) =>
      host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)?.getAttribute("aria-pressed");

    // 1. Initial save with free text + two verdict chips.
    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-verdict-subject-right");
    await click("cu-verdict-threshold-wrong");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();

    expect(savedBodies).toHaveLength(1);
    expect(savedBodies[0].evidence_note).toBe(
      "Checked rules text | facts=subject:right,threshold:wrong",
    );
    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();

    // 2. Reopen #1 via Review completed: both chips restored.
    await click("cu-facts-review-completed");
    await flush();

    const reviewFetchesAfterFirst = queuePaths.filter((p) => p.includes("include_completed=true"));
    expect(reviewFetchesAfterFirst).toHaveLength(1);
    expect(pressed("cu-verdict-subject-right")).toBe("true");
    expect(pressed("cu-verdict-threshold-wrong")).toBe("true");
    expect(pressed("cu-verdict-threshold-right")).toBe("false");

    // 3. Edit threshold verdict only and save again.
    await click("cu-verdict-threshold-right");
    await click("cu-facts-save");
    await flush();

    expect(savedBodies).toHaveLength(2);
    expect(savedBodies[1].evidence_note).toBe(
      "Checked rules text | facts=subject:right,threshold:right",
    );
    expect(String(savedBodies[1].evidence_note).match(/facts=/g)).toHaveLength(1);
    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();

    // 4. Reopen #2 via Review completed: MUST re-fetch queue and show updated chip.
    await click("cu-facts-review-completed");
    await flush();

    const reviewFetchesAfterSecond = queuePaths.filter((p) => p.includes("include_completed=true"));
    expect(reviewFetchesAfterSecond).toHaveLength(2);
    expect(pressed("cu-verdict-subject-right")).toBe("true");
    expect(pressed("cu-verdict-threshold-right")).toBe("true");
    expect(pressed("cu-verdict-threshold-wrong")).toBe("false");
  });

  test("keeps distinct completion count at 1 of 2 across Back -> edit -> save twice, then finishes and reopens", async () => {
    const savedByMarket = new Map<number, CuFactQueueItem["own_label"]>();
    const savedBodies: Array<Record<string, unknown>> = [];

    mockAdminFetchJSON.mockImplementation(async (path: string, _secret: string, init?: RequestInit) => {
      if (path.includes("/cu-labeling/queue")) {
        const isReview = path.includes("include_completed=true");
        const baseItems = [INVENTED_ITEM_1, INVENTED_ITEM_2].map((it) => ({
          ...it,
          own_label: savedByMarket.get(it.market_id) ?? null,
        }));
        const items = isReview
          ? baseItems
          : baseItems.filter((it) => !savedByMarket.has(it.market_id));
        return queuePayload({
          total_in_scope: 2,
          completed_by_rater: savedByMarket.size,
          remaining: Math.max(0, 2 - savedByMarket.size),
          items,
        });
      }
      if (path.includes("/cu-labeling/label")) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        savedBodies.push(body);
        savedByMarket.set(Number(body.market_id), body as CuFactQueueItem["own_label"]);
        return { ok: true };
      }
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };
    const pressed = (testId: string) =>
      host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)?.getAttribute("aria-pressed");

    // Save item 1 -> 1 of 2 done
    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-verdict-subject-right");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();
    expect(host.textContent).toContain("1 of 2 done");

    // Back -> edit -> save (edit 1) -> still 1 of 2 done
    await click("cu-facts-back");
    await flush();
    await click("cu-geo-us");
    await click("cu-facts-save");
    await flush();
    expect(host.textContent).toContain("1 of 2 done");
    expect(host.textContent).not.toContain("2 of 2 done");

    // Back -> edit -> save (edit 2) -> still 1 of 2 done (never 3 of 2)
    await click("cu-facts-back");
    await flush();
    await click("cu-geo-global");
    await click("cu-facts-save");
    await flush();
    expect(host.textContent).toContain("1 of 2 done");
    expect(host.textContent).not.toContain("2 of 2 done");
    expect(host.textContent).not.toContain("3 of 2 done");

    // Finish item 2 -> summary shows 2 Finished and header 2 of 2 done
    expect(host.textContent).toContain("Port Lark ferry riders");
    await click("cu-subject-Port Lark");
    await click("cu-date-2024-06-10");
    await click("cu-geo-us");
    await click("cu-stakes-3");
    await click("cu-breadth-4");
    await click("cu-facts-save");
    await flush();

    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();
    expect(host.textContent).toContain("2 of 2 done");
    expect(host.textContent).not.toContain("3 of 2 done");

    // Reopen via Review completed -> item 1 shows latest edited region ("global")
    await click("cu-facts-review-completed");
    await flush();
    expect(host.textContent).toContain("2 of 2 done");
    expect(pressed("cu-geo-global")).toBe("true");
    expect(pressed("cu-verdict-subject-right")).toBe("true");
    expect(savedBodies).toHaveLength(4);
  });

  test("preserves item 2 saved region and verdict on screen after finishing both, Back x2 from summary, and revising item 1", async () => {
    const savedByMarket = new Map<number, CuFactQueueItem["own_label"]>();
    const savedBodies: Array<Record<string, unknown>> = [];

    mockAdminFetchJSON.mockImplementation(async (path: string, _secret: string, init?: RequestInit) => {
      if (path.includes("/cu-labeling/queue")) {
        const isReview = path.includes("include_completed=true");
        const baseItems = [INVENTED_ITEM_1, INVENTED_ITEM_2].map((it) => ({
          ...it,
          own_label: savedByMarket.get(it.market_id) ?? null,
        }));
        const items = isReview
          ? baseItems
          : baseItems.filter((it) => !savedByMarket.has(it.market_id));
        return queuePayload({
          total_in_scope: 2,
          completed_by_rater: savedByMarket.size,
          remaining: Math.max(0, 2 - savedByMarket.size),
          items,
        });
      }
      if (path.includes("/cu-labeling/label")) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        savedBodies.push(body);
        savedByMarket.set(Number(body.market_id), body as CuFactQueueItem["own_label"]);
        return { ok: true };
      }
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };
    const pressed = (testId: string) =>
      host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)?.getAttribute("aria-pressed");

    // 1. Finish item 1 (local + subject:right)
    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-verdict-subject-right");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();

    // 2. Finish item 2 (us + measure:wrong) -> summary
    await click("cu-subject-Port Lark");
    await click("cu-date-2024-06-10");
    await click("cu-geo-us");
    await click("cu-verdict-measure-wrong");
    await click("cu-stakes-4");
    await click("cu-breadth-5");
    await click("cu-facts-save");
    await flush();

    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();
    expect(host.textContent).toContain("2 of 2 done");

    // 3. Back x2 from summary -> item 2 -> item 1
    await click("cu-facts-back-summary");
    await flush();
    expect(host.textContent).toContain("Port Lark ferry riders");
    expect(pressed("cu-geo-us")).toBe("true");
    expect(pressed("cu-verdict-measure-wrong")).toBe("true");

    await click("cu-facts-back");
    await flush();
    expect(host.textContent).toContain("Harbor City transit line");
    expect(pressed("cu-geo-local")).toBe("true");
    expect(pressed("cu-verdict-subject-right")).toBe("true");

    // 4. Revise item 1 (local -> global) and save -> advances to item 2 with saved region & verdict intact
    await click("cu-geo-global");
    await click("cu-facts-save");
    await flush();

    expect(savedBodies).toHaveLength(3);
    expect(host.textContent).toContain("Port Lark ferry riders");
    expect(host.textContent).toContain("2 of 2 done");
    expect(host.textContent).not.toContain("3 of 2 done");
    expect(pressed("cu-geo-us")).toBe("true");
    expect(pressed("cu-verdict-measure-wrong")).toBe("true");

    // 5. Save item 2 -> back to summary with 2 of 2 done, then reopen via Review completed
    await click("cu-facts-save");
    await flush();
    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();
    expect(host.textContent).toContain("2 of 2 done");
    expect(host.textContent).not.toContain("3 of 2 done");

    await click("cu-facts-review-completed");
    await flush();
    expect(host.textContent).toContain("2 of 2 done");
    expect(pressed("cu-geo-global")).toBe("true");
    expect(pressed("cu-verdict-subject-right")).toBe("true");
  });

  test("counts hidden Practice retries once (stays 10 of 10) and refreshes Unsure and Revised on save", async () => {
    const retryItems: CuFactQueueItem[] = [
      { ...INVENTED_ITEM_1, market_id: 900201, own_label: null, is_retry: true },
      { ...INVENTED_ITEM_2, market_id: 900202, own_label: null, is_retry: true },
      {
        ...INVENTED_ITEM_1,
        market_id: 900203,
        title: "Cedar Bay bridge tolls change in 2024?",
        own_label: null,
        is_retry: true,
      },
    ];
    const savedRows = new Map<number, { flagged_unsure: boolean; revision_count: number }>();
    for (let i = 0; i < 7; i += 1) {
      savedRows.set(900300 + i, { flagged_unsure: false, revision_count: 0 });
    }
    for (const item of retryItems) {
      savedRows.set(item.market_id, { flagged_unsure: false, revision_count: 0 });
    }

    mockAdminFetchJSON.mockImplementation(async (path: string, _secret: string, init?: RequestInit) => {
      if (path.includes("/cu-labeling/queue")) {
        const all = Array.from(savedRows.values());
        return queuePayload({
          split: "practice",
          scope: "all",
          total_in_scope: 10,
          completed_by_rater: savedRows.size,
          remaining: retryItems.length,
          own_revision_summary: {
            total_finished: savedRows.size,
            flagged_unsure_count: all.filter((r) => r.flagged_unsure).length,
            cards_revised: all.filter((r) => r.revision_count > 0).length,
            answers_changed: 0,
          },
          items: retryItems.map((it) => ({ ...it, own_label: null, is_retry: true })),
        });
      }
      if (path.includes("/cu-labeling/label")) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        const mid = Number(body.market_id);
        const prev = savedRows.get(mid) ?? { flagged_unsure: false, revision_count: 0 };
        const updated = {
          flagged_unsure: Boolean(body.flagged_unsure),
          revision_count: prev.revision_count + 1,
        };
        savedRows.set(mid, updated);
        return {
          saved: true,
          label: {
            ...body,
            flagged_unsure: updated.flagged_unsure,
            revision_count: updated.revision_count,
          },
        };
      }
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };

    expect(host.textContent).toContain("10 of 10 done");

    // Submit all 3 hidden retries (flagging the 2nd unsure) -> stays 10 of 10 throughout
    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();
    expect(host.textContent).toContain("10 of 10 done");
    expect(host.textContent).not.toContain("11 of 10 done");

    await click("cu-subject-Port Lark");
    await click("cu-date-2024-06-10");
    await click("cu-geo-us");
    await click("cu-stakes-3");
    await click("cu-breadth-4");
    await click("cu-flag-unsure");
    await click("cu-facts-save");
    await flush();
    expect(host.textContent).toContain("10 of 10 done");
    expect(host.textContent).not.toContain("12 of 10 done");

    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-global");
    await click("cu-stakes-4");
    await click("cu-breadth-4");
    await click("cu-facts-save");
    await flush();

    expect(host.querySelector('[data-testid="cu-facts-summary"]')).not.toBeNull();
    expect(host.textContent).toContain("10 of 10 done");
    expect(host.textContent).not.toContain("13 of 10 done");
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("1");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");
  });

  test("reconciles hidden Practice retry Unsure and Revised totals without doubling or revealing hidden answers", async () => {
    const retryItems: CuFactQueueItem[] = [
      { ...INVENTED_ITEM_1, market_id: 900211, own_label: null, is_retry: true },
      { ...INVENTED_ITEM_2, market_id: 900212, own_label: null, is_retry: true },
      {
        ...INVENTED_ITEM_1,
        market_id: 900213,
        title: "Cedar Bay bridge tolls change in 2024?",
        own_label: null,
        is_retry: true,
      },
    ];

    const runScenario = async (initialUnsureIds: number[], toggleUnsureOnFirstPass: boolean[]) => {
      const savedRows = new Map<number, { flagged_unsure: boolean; revision_count: number }>();
      for (let i = 0; i < 7; i += 1) {
        savedRows.set(900400 + i, { flagged_unsure: false, revision_count: 0 });
      }
      for (const item of retryItems) {
        savedRows.set(item.market_id, {
          flagged_unsure: initialUnsureIds.includes(item.market_id),
          revision_count: 1,
        });
      }
      const queuePaths: string[] = [];

      mockAdminFetchJSON.mockReset();
      mockAdminFetchJSON.mockImplementation(
        async (path: string, _secret: string, init?: RequestInit) => {
          if (path.includes("/cu-labeling/queue")) {
            queuePaths.push(path);
            const all = Array.from(savedRows.values());
            return queuePayload({
              split: "practice",
              scope: "all",
              total_in_scope: 10,
              completed_by_rater: savedRows.size,
              remaining: retryItems.length,
              own_revision_summary: {
                total_finished: savedRows.size,
                flagged_unsure_count: all.filter((r) => r.flagged_unsure).length,
                cards_revised: all.filter((r) => r.revision_count > 0).length,
                answers_changed: 0,
              },
              // Hidden prior answers stay null when include_completed is absent.
              items: retryItems.map((it) => ({ ...it, own_label: null, is_retry: true })),
            });
          }
          if (path.includes("/cu-labeling/label")) {
            const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
            const mid = Number(body.market_id);
            const prev = savedRows.get(mid) ?? { flagged_unsure: false, revision_count: 0 };
            const updated = {
              flagged_unsure: Boolean(body.flagged_unsure),
              revision_count: prev.revision_count + 1,
            };
            savedRows.set(mid, updated);
            return {
              saved: true,
              label: {
                ...body,
                flagged_unsure: updated.flagged_unsure,
                revision_count: updated.revision_count,
              },
            };
          }
          return null;
        },
      );

      act(() => root.unmount());
      root = createRoot(host);
      await act(async () => root.render(<CuFactsLabelPage />));
      await flush();

      const click = async (testId: string) => {
        const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
        if (!btn) throw new Error(`Missing button ${testId}`);
        await act(async () => btn.click());
      };

      const subjects = ["cu-subject-Harbor City", "cu-subject-Port Lark", "cu-subject-Harbor City"];
      const geos = ["cu-geo-local", "cu-geo-us", "cu-geo-global"];
      for (let i = 0; i < 3; i += 1) {
        await click(subjects[i]);
        await click("cu-date-2024-06-10");
        await click(geos[i]);
        await click("cu-stakes-2");
        await click("cu-breadth-3");
        if (toggleUnsureOnFirstPass[i]) await click("cu-flag-unsure");
        await click("cu-facts-save");
        await flush();
        expect(host.textContent).toContain("10 of 10 done");
      }

      // Reconciliation fetches must NEVER pass include_completed=true (keep hidden answers hidden).
      expect(queuePaths.some((p) => p.includes("include_completed=true"))).toBe(false);
      expect(queuePaths.length).toBeGreaterThanOrEqual(4);
      return { click, queuePaths };
    };

    // Case A: 3 already-revised retries, retry #1 previously Unsure -> clear all flags -> 10, 0, 3 (never 10, 1, 6).
    const { click } = await runScenario([900211], [false, false, false]);
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("0");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");

    // Back x2 from summary -> toggle Unsure ON for retry #2 -> save retry #2 and #3 -> 10, 1, 3.
    await click("cu-facts-back-summary");
    await flush();
    await click("cu-facts-back");
    await flush();
    await click("cu-flag-unsure");
    await click("cu-facts-save");
    await flush();
    await click("cu-facts-save");
    await flush();
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("1");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");

    // Fresh mount / reopen matches the saved queue identically (10, 1, 3).
    act(() => root.unmount());
    root = createRoot(host);
    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();
    expect(host.textContent).toContain("10 of 10 done");

    // Case B: all 3 retries previously Unsure -> re-flag all 3 -> stays 10, 3, 3 (never 10, 6, 3).
    await runScenario([900211, 900212, 900213], [true, true, true]);
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("3");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");

    // Case C: all 3 retries previously Unsure -> clear all 3 -> 10, 0, 3.
    await runScenario([900211, 900212, 900213], [false, false, false]);
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("0");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");
  });

  test("refreshes Unsure and Revised on summary to match fresh reopen after Back edit and unsure flag", async () => {
    const savedByMarket = new Map<number, CuFactQueueItem["own_label"]>();
    const revCounts = new Map<number, number>();

    mockAdminFetchJSON.mockImplementation(async (path: string, _secret: string, init?: RequestInit) => {
      if (path.includes("/cu-labeling/queue")) {
        const isReview = path.includes("include_completed=true");
        const baseItems = [INVENTED_ITEM_1, INVENTED_ITEM_2].map((it) => ({
          ...it,
          own_label: savedByMarket.get(it.market_id) ?? null,
        }));
        const allSaved = Array.from(savedByMarket.values());
        return queuePayload({
          total_in_scope: 2,
          completed_by_rater: savedByMarket.size,
          remaining: Math.max(0, 2 - savedByMarket.size),
          own_revision_summary: {
            total_finished: savedByMarket.size,
            flagged_unsure_count: allSaved.filter((r) => Boolean(r?.flagged_unsure)).length,
            cards_revised: allSaved.filter((r) => (r?.revision_count ?? 0) > 0).length,
            answers_changed: 0,
          },
          items: isReview
            ? baseItems
            : baseItems.filter((it) => !savedByMarket.has(it.market_id)),
        });
      }
      if (path.includes("/cu-labeling/label")) {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        const mid = Number(body.market_id);
        const prior = savedByMarket.get(mid);
        const prevRev = revCounts.get(mid) ?? 0;
        const nextRev =
          prior && prior.geography_answer !== body.geography_answer ? prevRev + 1 : prevRev;
        revCounts.set(mid, nextRev);
        const stored: CuFactQueueItem["own_label"] = {
          ...(body as CuFactQueueItem["own_label"]),
          revision_count: nextRev,
        };
        savedByMarket.set(mid, stored);
        return { saved: true, label: stored };
      }
      return null;
    });

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };

    // Save item 1, go Back, change region, save again (revised = 1)
    await click("cu-subject-Harbor City");
    await click("cu-date-2024-06-10");
    await click("cu-geo-local");
    await click("cu-stakes-2");
    await click("cu-breadth-3");
    await click("cu-facts-save");
    await flush();

    await click("cu-facts-back");
    await flush();
    await click("cu-geo-us");
    await click("cu-facts-save");
    await flush();

    // Fill item 2, flag unsure, save (unsure = 1)
    await click("cu-subject-Port Lark");
    await click("cu-date-2024-06-10");
    await click("cu-geo-global");
    await click("cu-stakes-4");
    await click("cu-breadth-4");
    await click("cu-flag-unsure");
    await click("cu-facts-save");
    await flush();

    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("2");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("1");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("1");

    // Fresh mount without edits shows the exact same 2, 1, 1 summary
    act(() => root.unmount());
    root = createRoot(host);
    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("2");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("1");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("1");
  });

  test("marks summary unavailable when hidden-retry queue reconciliation fails, retries read only without resubmitting, and matches reopen", async () => {
    const retryItems: CuFactQueueItem[] = [
      { ...INVENTED_ITEM_1, market_id: 900311, own_label: null, is_retry: true },
      { ...INVENTED_ITEM_2, market_id: 900312, own_label: null, is_retry: true },
      {
        ...INVENTED_ITEM_1,
        market_id: 900313,
        title: "Cedar Bay bridge tolls change in 2024?",
        own_label: null,
        is_retry: true,
      },
    ];
    const savedRows = new Map<number, { flagged_unsure: boolean; revision_count: number }>();
    for (let i = 0; i < 7; i += 1) {
      savedRows.set(900500 + i, { flagged_unsure: false, revision_count: 0 });
    }
    for (const item of retryItems) {
      savedRows.set(item.market_id, { flagged_unsure: true, revision_count: 1 });
    }

    let postCount = 0;
    let queueGetCount = 0;
    let failNextQueueGet = false;
    const queuePaths: string[] = [];

    mockAdminFetchJSON.mockImplementation(
      async (path: string, _secret: string, init?: RequestInit) => {
        if (path.includes("/cu-labeling/queue")) {
          queueGetCount += 1;
          queuePaths.push(path);
          if (failNextQueueGet) {
            failNextQueueGet = false;
            throw new Error("Queue temporarily unavailable (503)");
          }
          const all = Array.from(savedRows.values());
          return queuePayload({
            split: "practice",
            scope: "all",
            total_in_scope: 10,
            completed_by_rater: savedRows.size,
            remaining: retryItems.length,
            own_revision_summary: {
              total_finished: savedRows.size,
              flagged_unsure_count: all.filter((r) => r.flagged_unsure).length,
              cards_revised: all.filter((r) => r.revision_count > 0).length,
              answers_changed: 0,
            },
            items: retryItems.map((it) => ({ ...it, own_label: null, is_retry: true })),
          });
        }
        if (path.includes("/cu-labeling/label")) {
          postCount += 1;
          const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
          const mid = Number(body.market_id);
          const prev = savedRows.get(mid) ?? { flagged_unsure: false, revision_count: 0 };
          const updated = {
            flagged_unsure: Boolean(body.flagged_unsure),
            revision_count: prev.revision_count + 1,
          };
          savedRows.set(mid, updated);
          if (postCount === 3) {
            // Fail ONLY the follow-up queue GET after the 3rd successful save.
            failNextQueueGet = true;
          }
          return {
            saved: true,
            label: {
              ...body,
              flagged_unsure: updated.flagged_unsure,
              revision_count: updated.revision_count,
            },
          };
        }
        return null;
      },
    );

    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();

    const click = async (testId: string) => {
      const btn = host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
      if (!btn) throw new Error(`Missing button ${testId}`);
      await act(async () => btn.click());
    };

    const subjects = ["cu-subject-Harbor City", "cu-subject-Port Lark", "cu-subject-Harbor City"];
    const geos = ["cu-geo-local", "cu-geo-us", "cu-geo-global"];
    for (let i = 0; i < 3; i += 1) {
      await click(subjects[i]);
      await click("cu-date-2024-06-10");
      await click(geos[i]);
      await click("cu-stakes-2");
      await click("cu-breadth-3");
      await click("cu-facts-save");
      await flush();
    }

    // All 3 saves succeeded once; the 3rd follow-up reconciliation read failed.
    expect(postCount).toBe(3);
    expect(host.querySelector('[data-testid="cu-facts-notice"]')?.textContent).toContain("Revised.");
    expect(host.querySelector('[data-testid="cu-summary-unavailable"]')).not.toBeNull();
    expect(host.textContent).toContain("Totals unavailable");
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("—");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("—");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("—");

    // Retry totals performs a read-only GET (no POST resubmit, no include_completed=true) and recovers to 10, 0, 3.
    const getsBeforeRetry = queueGetCount;
    await click("cu-summary-retry-refresh");
    await flush();
    expect(postCount).toBe(3);
    expect(queueGetCount).toBe(getsBeforeRetry + 1);
    expect(queuePaths.some((p) => p.includes("include_completed=true"))).toBe(false);
    expect(host.querySelector('[data-testid="cu-summary-unavailable"]')).toBeNull();
    expect(host.querySelector('[data-testid="cu-summary-finished"]')?.textContent).toBe("10");
    expect(host.querySelector('[data-testid="cu-summary-unsure"]')?.textContent).toBe("0");
    expect(host.querySelector('[data-testid="cu-summary-revised"]')?.textContent).toBe("3");

    // Reopen via fresh mount matches the exact recovered totals (10, 0, 3) with zero extra POSTs.
    act(() => root.unmount());
    root = createRoot(host);
    await act(async () => root.render(<CuFactsLabelPage />));
    await flush();
    expect(postCount).toBe(3);
    expect(host.textContent).toContain("10 of 10 done");
  });
});
