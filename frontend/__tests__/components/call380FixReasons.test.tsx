/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/label",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const MOCK_AUTH = {
  secret: "tok-labeler",
  mode: "account" as const,
  email: "maya@example.com",
  displayName: "Maya",
  accessLevel: "labeler" as const,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => MOCK_AUTH,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

import UnifiedLabelPage from "@/app/grade/label/page";
import { FIX_REASON_OPTIONS, formatFixReasonNote } from "@/lib/ranking/fixReasons";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 380 item 3 (#15876, revised): three one-tap Fix reasons store short tags in note", () => {
  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("FIX_REASON_OPTIONS and formatFixReasonNote match the three reasons and prefix tags", () => {
    expect(FIX_REASON_OPTIONS.map((r) => r.label)).toEqual([
      "Name unclear",
      "Second line unclear",
      "Wrong fact",
    ]);
    expect(FIX_REASON_OPTIONS.map((r) => r.tag)).toEqual([
      "[name]",
      "[second]",
      "[fact]",
    ]);
    expect(formatFixReasonNote("[name]", "")).toBe("[name]");
    expect(formatFixReasonNote("[second]", "Too vague")).toBe("[second] Too vague");
    expect(formatFixReasonNote("[fact]", "[fact] Already tagged")).toBe("[fact] Already tagged");
    expect(formatFixReasonNote(null, "  Custom wording  ")).toBe("Custom wording");
  });

  test("tapping each of the three Fix reasons sends answer fix with the tag prefix at the start of note", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null }> = [];
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    const fourChoices = [
      { value: "keep", label: "Keep", hint: "Good as it is." },
      { value: "fix", label: "Fix", hint: "Good subject, wrong words." },
      { value: "dull", label: "Dull", hint: "Not interesting." },
      { value: "drop", label: "Drop", hint: "Not worth fixing." },
    ];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Maya",
          batches: [
            {
              batch_id: "call380-fix-reasons",
              surface: "label_discover",
              question_kind: "keep_fix_drop",
              title: "Discover cards",
              short_label: "Discover",
              intro: "Keep, Fix, Dull or Drop each card.",
              example_count: 0,
              total_items: 4,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/call380-fix-reasons")) {
        return jsonRes({
          batch_id: "call380-fix-reasons",
          surface: "label_discover",
          question_kind: "keep_fix_drop",
          title: "Discover cards",
          short_label: "Discover",
          intro: "Keep, Fix, Dull or Drop each card.",
          instructions: [],
          choices: fourChoices,
          examples: [],
          total_items: 4,
          already_completed: 0,
          items: [1, 2, 3, 4].map((pos) => ({
            item_key: `d-${pos}`,
            position: pos,
            kind: "keep_fix_drop",
            prompt: "Keep, Fix, Dull or Drop?",
            card: {
              title: `Meadowlark Matchup ${pos}`,
              category: "Sports",
              date_line: "Season Finals",
              outcomes: ["Owls 62%", "Hawks 38%"],
              what_to_check: ["Check clarity."],
            },
          })),
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submitted.push({ item_key: body.item_key, answer: body.answer, note: body.note });
        return jsonRes({ status: "ok" });
      }
      return jsonRes({
        batch_id: "call380-fix-reasons",
        total_items: 5,
        done_count: 5,
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_right: 0,
        },
        counts: { keep: 0, fix: 5, dull: 0, drop: 0 },
      });
    }) as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();

      const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Start cards"),
      );
      expect(startBtn).toBeDefined();
      await act(async () => {
        startBtn!.click();
      });
      await flushEffects();

      const guideStartBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Start cards"),
      );
      if (guideStartBtn) {
        await act(async () => {
          guideStartBtn.click();
        });
        await flushEffects();
      }

      const tapFix = async () => {
        const fixBtn = Array.from(container.querySelectorAll("button")).find(
          (b) => b.textContent?.includes("Fix") && !b.textContent?.includes("Save"),
        );
        expect(fixBtn).toBeDefined();
        await act(async () => {
          fixBtn!.click();
        });
        await flushEffects(3);
      };

      // Cards 1-3: tap each of the 3 one-tap reasons directly.
      for (const reason of FIX_REASON_OPTIONS) {
        await tapFix();
        const reasonBtn = container.querySelector(
          `[data-testid="label-fix-reason-${reason.id}"]`,
        ) as HTMLButtonElement | null;
        expect(reasonBtn).not.toBeNull();
        expect(reasonBtn!.textContent).toBe(reason.label);
        await act(async () => {
          reasonBtn!.click();
        });
        await flushEffects();
      }

      // Card 4: custom note typed without tapping a reason keeps the plain custom text.
      await tapFix();
      const input = container.querySelector(
        'input[aria-label="What should change? A few words is enough."]',
      ) as HTMLInputElement;
      await act(async () => {
        const nativeSetter = Object.getOwnPropertyDescriptor(
          window.HTMLInputElement.prototype,
          "value",
        )?.set;
        nativeSetter?.call(input, "Devon's league label is stale");
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      });
      const saveFixBtn = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Save Fix",
      );
      expect(saveFixBtn).toBeDefined();
      await act(async () => {
        saveFixBtn!.click();
      });
      await flushEffects();

      expect(submitted).toEqual([
        { item_key: "d-1", answer: "fix", note: "[name]" },
        { item_key: "d-2", answer: "fix", note: "[second]" },
        { item_key: "d-3", answer: "fix", note: "[fact]" },
        { item_key: "d-4", answer: "fix", note: "Devon's league label is stale" },
      ]);
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
