/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";

const mockPageTracking = jest.fn();
const mockScrollDepth = jest.fn();
const mockEngagementTime = jest.fn();

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: (arg: unknown) => mockPageTracking(arg),
  useScrollDepth: (arg: unknown) => mockScrollDepth(arg),
  useEngagementTime: (arg: unknown) => mockEngagementTime(arg),
}));

let mockAuthState: {
  secret: string;
  mode: "secret" | "account";
  email: string | null;
  displayName: string | null;
  accessLevel: "reader" | "labeler" | "admin" | "owner" | null;
  clearSecret: jest.Mock;
} = {
  secret: "tok-helper",
  mode: "account",
  email: "helper@example.com",
  displayName: "Helper",
  accessLevel: "labeler",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  ...jest.requireActual("@/lib/ranking/otherGradingInbox373"),
  loadWaitingAdminGradingRows: async () => ({ rows: [], failedCount: 0 }),
}));

import UnifiedLabelPage from "@/app/grade/label/page";

const NO_PRACTICE_BATCH = {
  batch_id: "label-rodeo-pair-v1",
  title: "Rodeo side-by-side",
  short_label: "Pick the stronger Rodeo prompt",
  total_items: 2,
  completed_count: 0,
  example_count: 0,
};

const PRACTICE_BATCH = {
  batch_id: "label-claim-v1",
  title: "Claim Check",
  short_label: "True, false, or can't tell",
  total_items: 4,
  completed_count: 0,
  example_count: 2,
};

async function flushEffects() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

describe("/grade/label owner-graded batch with no practice (#15676 Call 369)", () => {
  beforeAll(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    mockAuthState = {
      secret: "tok-helper",
      mode: "account",
      email: "helper@example.com",
      displayName: "Helper",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
  });

  test("batch with no practice omits example copy on intro and opens straight on real cards", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batch/label-rodeo-pair-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-rodeo-pair-v1",
            title: "Rodeo side-by-side",
            intro: "Pick the clearer Rodeo card.",
            total_items: 1,
            already_completed: 0,
            instructions: ["Choose A, B, or Tie."],
            choices: [
              { value: "a", label: "Card A", hint: "Left card is sharper" },
              { value: "b", label: "Card B", hint: "Right card is sharper" },
            ],
            examples: [],
            items: [
              {
                item_key: "r1",
                position: 1,
                kind: "compare_pair",
                prompt: "Which Rodeo card asks the sharper question?",
                card: {
                  card_a: {
                    label: "Card A",
                    category: "Sports",
                    eyebrow_date: "2025 Season",
                    title: "Cedar Hawks win finals?",
                    layout: "binary",
                    preview_rows: [
                      { label: "Yes", percent: 54 },
                      { label: "No", percent: 46 },
                    ],
                  },
                  card_b: {
                    label: "Card B",
                    category: "Sports",
                    eyebrow_date: "2025 Season",
                    title: "Harbor Gulls total wins above 42?",
                    layout: "binary",
                    preview_rows: [
                      { label: "Yes", percent: 61 },
                      { label: "No", percent: 39 },
                    ],
                  },
                  what_to_check: ["Check which prompt reads cleaner at a glance."],
                },
                is_check: false,
              },
            ],
            daily_streak: 0,
          }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ batches: [NO_PRACTICE_BATCH] }),
      } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(container.textContent).toContain("One card at a time.");
    expect(container.textContent).not.toContain("Five examples");
    expect(container.textContent).not.toContain("practice examples");
    expect(container.textContent).toContain("2 left");
    expect(container.textContent).not.toContain("0 examples");

    const buttons = Array.from(container.querySelectorAll("button"));
    const startBtn = buttons.find((b) => b.textContent?.includes("Start cards"));
    expect(startBtn).toBeDefined();
    expect(buttons.some((b) => b.textContent?.includes("Review 0"))).toBe(false);

    await act(async () => {
      startBtn?.click();
    });
    await flushEffects();

    // Call 371 item 3: first open for this person shows the pre-card guide
    // (question, button meanings, card count), still keeping zero practice cards (Call 369).
    expect(container.querySelector('[data-testid="label-pre-card-guide"]')).not.toBeNull();
    expect(container.textContent).toContain("Pick the clearer Rodeo card.");
    expect(container.textContent).toContain("1 card");
    expect(container.textContent).toContain("Card A");
    expect(container.textContent).toContain("Left card is sharper");
    expect(container.textContent).not.toContain("Practice 1 of");

    const guideStartBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    expect(guideStartBtn).toBeDefined();

    await act(async () => {
      guideStartBtn?.click();
    });
    await flushEffects();

    expect(container.textContent).toContain("Card 1 of 1");
    expect(container.textContent).not.toContain("Practice 1 of");

    // Returning to inbox and reopening the same set for the same person skips the guide.
    const howToBtn = container.querySelector('[data-testid="label-how-to-answer-link"]') as HTMLButtonElement | null;
    expect(howToBtn).not.toBeNull();

    await act(async () => {
      root.unmount();
    });
    container.remove();

    const container2 = document.createElement("div");
    document.body.appendChild(container2);
    const root2 = createRoot(container2);
    await act(async () => {
      root2.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();
    const startBtn2 = Array.from(container2.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    await act(async () => {
      startBtn2?.click();
    });
    await flushEffects();
    expect(container2.querySelector('[data-testid="label-pre-card-guide"]')).toBeNull();
    expect(container2.textContent).toContain("Card 1 of 1");

    await act(async () => {
      root2.unmount();
    });
    container2.remove();
  });

  test("batch with practice keeps practice intro copy and opens practice step first", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batch/label-claim-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-claim-v1",
            title: "Claim Check",
            intro: "Verify claims against the card.",
            instructions: ["Choose True, False, or Can't tell."],
            total_items: 1,
            already_completed: 0,
            choices: [
              { value: "true", label: "True", hint: "Supported by the card" },
              { value: "false", label: "False", hint: "Contradicted by the card" },
            ],
            examples: [
              {
                kind: "claim_truth",
                prompt: "Is this claim true?",
                card: {
                  market_id: 1,
                  title: "Meadowlark Owls reach the playoffs?",
                  source: "",
                  category: "Basketball",
                  date_line: "Jan 15, 2025",
                  outcomes: ["Yes", "No"],
                  rules_note: "Standard regular season.",
                  claim_text: "Meadowlark Owls at 60%.",
                  what_to_check: ["Check whether the percentage matches the card."],
                },
                correct_answer: "true",
                explanation: "Matches card.",
                rule_tip: "Compare percentages carefully.",
              },
            ],
            items: [
              {
                item_key: "c1",
                position: 1,
                kind: "claim_truth",
                prompt: "Real card 1",
                card: {
                  market_id: 2,
                  title: "Redwood Stags win division?",
                  source: "",
                  category: "Basketball",
                  date_line: "Jan 15, 2025",
                  outcomes: ["Yes", "No"],
                  rules_note: "Division winner.",
                  claim_text: "Listed under Basketball.",
                  what_to_check: ["Check category accuracy."],
                },
                is_check: false,
              },
            ],
            daily_streak: 0,
          }),
        } as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ batches: [PRACTICE_BATCH] }),
      } as Response;
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(container.textContent).toContain("One card at a time. 2 examples first.");
    expect(container.textContent).toContain("4 left");
    const buttons = Array.from(container.querySelectorAll("button"));
    const startPracticeBtn = buttons.find((b) =>
      b.textContent?.includes("Start 2 practice examples"),
    );
    expect(startPracticeBtn).toBeDefined();

    await act(async () => {
      startPracticeBtn?.click();
    });
    await flushEffects();

    const startPracticeGuideBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start practice"),
    );
    if (startPracticeGuideBtn) {
      await act(async () => {
        startPracticeGuideBtn.click();
      });
      await flushEffects();
    }

    expect(container.textContent).toContain("Practice 1 of 1");
    expect(container.textContent).not.toContain("Card 1 of 1");

    await act(async () => {
      root.unmount();
    });
    container.remove();
  });

  it("owner auto-skips forced practice gate while keeping optional practice review reachable", async () => {
    const prev = { ...mockAuthState };
    mockAuthState = {
      ...mockAuthState,
      secret: "tok-owner",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
    };
    try {
      global.fetch = jest.fn(async (url: string | URL | Request) => {
        const s = String(url);
        if (s.includes(`/batch/${PRACTICE_BATCH.batch_id}`)) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              batch_id: PRACTICE_BATCH.batch_id,
              title: PRACTICE_BATCH.title,
              intro: "Verify claims against the card.",
              instructions: ["Choose True, False, or Can't tell."],
              total_items: 1,
              already_completed: 0,
              choices: [
                { value: "true", label: "True", hint: "Supported by the card" },
                { value: "false", label: "False", hint: "Contradicted by the card" },
              ],
              examples: [
                {
                  kind: "claim_truth",
                  prompt: "Is this claim true?",
                  card: {
                    market_id: 1,
                    title: "Meadowlark Owls reach the playoffs?",
                    source: "",
                    category: "Basketball",
                    date_line: "Jan 15, 2025",
                    outcomes: ["Yes", "No"],
                    rules_note: "Standard regular season.",
                    claim_text: "Meadowlark Owls at 60%.",
                    what_to_check: ["Check whether the percentage matches the card."],
                  },
                  correct_answer: "true",
                  explanation: "Matches card.",
                  rule_tip: "Compare percentages carefully.",
                },
              ],
              items: [
                {
                  item_key: "c1",
                  position: 1,
                  kind: "claim_truth",
                  prompt: "Real card 1",
                  card: {
                    market_id: 2,
                    title: "Redwood Stags win division?",
                    source: "",
                    category: "Basketball",
                    date_line: "Jan 15, 2025",
                    outcomes: ["Yes", "No"],
                    rules_note: "Division winner.",
                    claim_text: "Listed under Basketball.",
                    what_to_check: ["Check category accuracy."],
                  },
                  is_check: false,
                },
              ],
              daily_streak: 0,
            }),
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({ batches: [PRACTICE_BATCH] }),
        } as Response;
      }) as unknown as typeof fetch;

      const container = document.createElement("div");
      document.body.appendChild(container);
      const root = createRoot(container);
      await act(async () => {
        root.render(React.createElement(UnifiedLabelPage));
      });
      await flushEffects();

      const buttons = Array.from(container.querySelectorAll("button"));
      const startRealBtn = buttons.find((b) => b.textContent?.includes("Start real cards"));
      const reviewPracticeBtn = buttons.find((b) =>
        b.textContent?.includes("Review 2 practice examples"),
      );
      expect(startRealBtn).toBeDefined();
      expect(reviewPracticeBtn).toBeDefined();
      expect(buttons.some((b) => b.textContent?.includes("Start 2 practice examples"))).toBe(false);
      expect(container.textContent).toContain("One card at a time.");
      expect(container.textContent).toContain("Practice examples are optional below.");
      expect(container.textContent).not.toContain("examples first");
      expect(container.textContent).not.toContain("quick practice examples");

      await act(async () => {
        startRealBtn?.click();
      });
      await flushEffects();

      expect(container.querySelector('[data-testid="label-pre-card-guide"]')).toBeNull();
      expect(container.textContent).toContain("Card 1 of 1");
      expect(container.textContent).not.toContain("Practice 1 of 1");

      await act(async () => {
        root.unmount();
      });
      container.remove();
    } finally {
      mockAuthState = prev;
    }
  });

  it("owner caught up with only an optional 2-example set never sees contradictory examples-first copy", async () => {
    const prev = { ...mockAuthState };
    mockAuthState = {
      ...mockAuthState,
      secret: "tok-owner",
      email: "owner@example.com",
      displayName: "Owner",
      accessLevel: "owner",
    };
    try {
      global.fetch = jest.fn(async (input: string | URL | Request) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("search-eval")) {
          return {
            ok: true,
            status: 200,
            json: async () => ({ slate_id: "s-1", total: 0, graded: 0, items: [] }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batches: [
              {
                ...PRACTICE_BATCH,
                optional: true,
                start_here: false,
                place: 1,
              },
            ],
            inbox_order: [
              {
                id: PRACTICE_BATCH.batch_id,
                place: 1,
                start_here: false,
                record_only: false,
                optional: true,
              },
            ],
          }),
        };
      }) as unknown as typeof fetch;

      const container = document.createElement("div");
      document.body.appendChild(container);
      const root = createRoot(container);
      await act(async () => {
        root.render(React.createElement(UnifiedLabelPage));
      });
      await flushEffects();

      expect(container.textContent).toContain("You’re caught up. Extra grading is optional.");
      expect(container.textContent).not.toContain("2 examples first");
      expect(container.textContent).not.toContain("examples first");
      expect(container.textContent).not.toContain("quick practice examples");
      expect(
        Array.from(container.querySelectorAll("button")).some((b) =>
          b.textContent?.includes("Start 2 practice examples"),
        ),
      ).toBe(false);

      await act(async () => {
        root.unmount();
      });
      container.remove();
    } finally {
      mockAuthState = prev;
    }
  });

  it.each(["labeler", "admin"] as const)(
    "%s control keeps mandatory 2 examples first copy and button",
    async (level) => {
      const prev = { ...mockAuthState };
      mockAuthState = {
        ...mockAuthState,
        secret: `tok-${level}`,
        email: `${level}@example.com`,
        displayName: level,
        accessLevel: level,
      };
      try {
        global.fetch = jest.fn(async () => ({
          ok: true,
          status: 200,
          json: async () => ({ batches: [PRACTICE_BATCH] }),
        })) as unknown as typeof fetch;

        const container = document.createElement("div");
        document.body.appendChild(container);
        const root = createRoot(container);
        await act(async () => {
          root.render(React.createElement(UnifiedLabelPage));
        });
        await flushEffects();

        expect(container.textContent).toContain("One card at a time. 2 examples first.");
        expect(container.textContent).toContain("Start with 2 quick practice examples");
        expect(
          Array.from(container.querySelectorAll("button")).some((b) =>
            b.textContent?.includes("Start 2 practice examples"),
          ),
        ).toBe(true);

        await act(async () => {
          root.unmount();
        });
        container.remove();
      } finally {
        mockAuthState = prev;
      }
    },
  );
});
