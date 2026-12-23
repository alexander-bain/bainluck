/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(""),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockClearSecret = jest.fn();
const mockAuthState = {
  secret: "tok-labeler",
  mode: "account" as const,
  email: "helper@example.com",
  displayName: "Devon",
  accessLevel: "labeler" as const,
  clearSecret: mockClearSecret,
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

import UnifiedLabelPage from "@/app/grade/label/page";

async function flushEffects() {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#14562 website inbox daily set title formats raw ISO dates", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-15T18:00:00Z"));
    (
      globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }
    ).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  it("formats raw YYYY-MM-DD dates across inbox, guide, practice, and next-set while keeping surrounding intro words intact", async () => {
    const mockFetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/admin/ranking/label/batch/daily_2026-12-15")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "daily_2026-12-15",
            surface: "label_triage",
            question_kind: "keep_fix_drop",
            title: "Today's Discover cards (2026-12-15)",
            short_label: "Daily Discover",
            intro:
              "Today's Discover cards (2026-12-15): decide whether each real card should be kept.",
            used_for: "Helps keep Discover accurate.",
            instructions: ["Keep clear cards."],
            choices: [
              { value: "keep", label: "Keep", hint: "Good for readers" },
              { value: "fix", label: "Fix", hint: "Needs edits" },
              { value: "drop", label: "Drop", hint: "Remove" },
            ],
            total_items: 19,
            already_completed: 18,
            examples: [
              {
                item_key: "ex_1",
                kind: "discover_single",
                prompt: "Worth showing?",
                card: {
                  title: "Harbor ferry schedule update",
                  headline: null,
                  category: "Local",
                  date_line: "2026-12-15",
                  layout: "binary",
                  preview_rows: [
                    { label: "Yes", percent: 60 },
                    { label: "No", percent: 40 },
                  ],
                  outcomes: ["Yes", "No"],
                  what_to_check: ["Check clarity."],
                },
                correct_answer: "keep",
                rule_tip: "Keep clear topics.",
                explanation: "Clear question and odds.",
              },
            ],
            items: [
              {
                item_key: "card_1",
                position: 19,
                kind: "discover_single",
                prompt: "Worth showing?",
                card: {
                  title: "Meadowlark theater renovation grant",
                  headline: null,
                  category: "Local",
                  date_line: "2026-12-15",
                  layout: "binary",
                  preview_rows: [
                    { label: "Yes", percent: 62 },
                    { label: "No", percent: 38 },
                  ],
                  outcomes: ["Yes", "No"],
                  what_to_check: ["Check clarity."],
                },
              },
            ],
          }),
        } as Response;
      }

      if (url.includes("/api/admin/ranking/label/answer")) {
        const body = JSON.parse(String(init?.body || "{}"));
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: body.batch_id,
            surface: "label_triage",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "Devon",
            expert: false,
            saved: true,
            remaining: 0,
          }),
        } as Response;
      }

      if (url.includes("/api/admin/ranking/label/summary")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "daily_2026-12-15",
            surface: "label_triage",
            title: "Today's Discover cards (2026-12-15)",
            short_label: "Daily Discover",
            used_for: "Helps keep Discover accurate.",
            grader: "Devon",
            grader_name: "Devon",
            grader_expert: false,
            done_count: 19,
            total_items: 19,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              catch_rate: 0,
              known_clean_seen: 0,
              false_alarms: 0,
              false_alarm_rate: 0,
              known_total: 0,
              known_exact_matches: 0,
              known_accuracy: 0,
            },
          }),
        } as Response;
      }

      return {
        ok: true,
        status: 200,
        json: async () => ({
          grader: "Devon",
          batches: [
            {
              batch_id: "daily_2026-12-15",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Today's Discover cards (2026-12-15)",
              short_label: "Daily Discover",
              intro:
                "Today's Discover cards (2026-12-15): decide whether each real card should be kept.",
              example_count: 1,
              total_items: 19,
              completed_count: 18,
            },
            {
              batch_id: "daily_2026-12-16",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Follow-up cards (2026-12-16)",
              short_label: "Follow-up",
              intro: "Follow-up cards (2026-12-16): next waiting set.",
              example_count: 0,
              total_items: 10,
              completed_count: 0,
            },
            {
              batch_id: "daily_2026-12-14",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Discover cards (2026-12-14)",
              short_label: "Daily Discover",
              intro: "Discover cards (2026-12-14): finished set.",
              example_count: 0,
              total_items: 19,
              completed_count: 19,
            },
          ],
        }),
      } as Response;
    });

    global.fetch = mockFetch as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);

    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    expect(host.textContent).not.toContain("2026-12-15");
    expect(host.textContent).not.toContain("2026-12-14");
    expect(host.textContent).toContain("Today's Discover cards (Dec 15, 2026)");
    expect(host.textContent).toContain("Discover cards (Dec 14, 2026)");

    const practiceBtn = Array.from(host.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("Review 1 practice examples"),
    );
    expect(practiceBtn).toBeTruthy();

    await act(async () => {
      practiceBtn!.click();
    });
    await flushEffects();

    // First opening opens the pre-card guide (#15816); both title and intro keep surrounding words.
    expect(host.querySelector('[data-testid="label-pre-card-guide"]')).toBeTruthy();
    expect(host.textContent).not.toContain("2026-12-15");
    expect(host.textContent).toContain(
      "Today's Discover cards (Dec 15, 2026): decide whether each real card should be kept.",
    );

    const startPracticeBtn = Array.from(host.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("Start practice"),
    );
    expect(startPracticeBtn).toBeTruthy();
    await act(async () => {
      startPracticeBtn!.click();
    });
    await flushEffects();

    // Practice screen banner keeps surrounding words intact too.
    expect(host.textContent).not.toContain("2026-12-15");
    expect(host.textContent).toContain(
      "Today's Discover cards (Dec 15, 2026): decide whether each real card should be kept.",
    );

    const keepExampleBtn = Array.from(host.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("Keep"),
    );
    expect(keepExampleBtn).toBeTruthy();
    await act(async () => {
      keepExampleBtn!.click();
    });
    await flushEffects();

    const startRealBtn = Array.from(host.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("Start real cards"),
    );
    expect(startRealBtn).toBeTruthy();
    await act(async () => {
      startRealBtn!.click();
    });
    await flushEffects();

    // Finish the single remaining card to reach the summary Next set button.
    const keepCardBtn = Array.from(host.querySelectorAll("button")).find((btn) =>
      btn.textContent?.includes("Keep"),
    );
    expect(keepCardBtn).toBeTruthy();
    await act(async () => {
      keepCardBtn!.click();
    });
    await flushEffects();

    const nextSetBtn = host.querySelector('[data-testid="label-summary-next-waiting"]');
    expect(nextSetBtn?.textContent).toBe("Next set: Follow-up cards (Dec 16, 2026)");

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });
});
