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
import {
  FIX_NOTE_MAX_LENGTH,
  FIX_REASON_OPTIONS,
  MAX_FIX_NOTE_INPUT_LENGTH,
  MAX_OPTIONAL_NOTE_INPUT_LENGTH,
  formatFixReasonNote,
} from "@/lib/ranking/fixReasons";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function setInputValue(el: HTMLInputElement, val: string) {
  const nativeSetter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )?.set;
  nativeSetter?.call(el, val);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

describe("Call 380 item 3 (#15876, revised): three one-tap Fix reasons store short tags in note", () => {
  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("FIX_REASON_OPTIONS, formatFixReasonNote, and max-length room never drop or cut off typed notes", () => {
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
    expect(formatFixReasonNote("[second]", "Fix text", "Optional text")).toBe(
      "[second] Fix text Optional text",
    );
    expect(formatFixReasonNote(null, "Fix text", "Optional text")).toBe(
      "Fix text Optional text",
    );

    const maxFix = "a".repeat(MAX_FIX_NOTE_INPUT_LENGTH);
    const maxOpt = "b".repeat(MAX_OPTIONAL_NOTE_INPUT_LENGTH);
    const combined = formatFixReasonNote("[second]", maxFix, maxOpt);
    expect(combined.length).toBeLessThanOrEqual(FIX_NOTE_MAX_LENGTH);
    expect(combined).toBe(`[second] ${maxFix} ${maxOpt}`);
  });

  test("tapping each reason, combining Fix + optional notes, and Save Fix with both notes keep all words intact", async () => {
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
              total_items: 6,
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
          total_items: 6,
          already_completed: 0,
          items: [1, 2, 3, 4, 5, 6].map((pos) => ({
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
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: "label_discover",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "Maya",
          expert: false,
        });
      }
      return jsonRes({
        batch_id: "call380-fix-reasons",
        surface: "label_discover",
        grader: "Maya",
        grader_expert: false,
        total_items: 6,
        done_count: 6,
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_right: 0,
        },
        counts: { keep: 0, fix: 6, dull: 0, drop: 0 },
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

      const addOptionalNote = async (text: string) => {
        const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
        if (addLink) {
          await act(async () => {
            addLink.click();
          });
          await flushEffects(2);
        }
        const optInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
        expect(optInput).not.toBeNull();
        expect(optInput.maxLength).toBe(MAX_OPTIONAL_NOTE_INPUT_LENGTH);
        await act(async () => {
          setInputValue(optInput, text);
        });
      };

      // Cards 1-3: tap each of the 3 one-tap reasons directly, checking prompt copy & field maxLength/placeholder.
      for (const reason of FIX_REASON_OPTIONS) {
        await tapFix();
        const panel = container.querySelector('[data-testid="label-fix-note-panel"]')!;
        expect(panel.textContent).toContain("Tap a reason to save, or write your own.");
        const fixInput = panel.querySelector(
          'input[aria-label="What should change? A few words is enough."]',
        ) as HTMLInputElement;
        expect(fixInput.placeholder).toContain("e.g.,");
        expect(fixInput.maxLength).toBe(MAX_FIX_NOTE_INPUT_LENGTH);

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

      // Card 4: both optional note AND Fix field filled + tap a reason -> tag + Fix text + optional note, nothing dropped.
      await addOptionalNote("From morning walk");
      await tapFix();
      const preview4 = container.querySelector('[data-testid="label-fix-optional-note-preview"]');
      expect(preview4?.textContent).toContain("From morning walk");
      const fixInput4 = container.querySelector(
        'input[aria-label="What should change? A few words is enough."]',
      ) as HTMLInputElement;
      await act(async () => {
        setInputValue(fixInput4, "Clarify league");
      });
      await act(async () => {
        (container.querySelector('[data-testid="label-fix-reason-second"]') as HTMLButtonElement).click();
      });
      await flushEffects();

      // Card 5: both optional note AND Fix field filled + Save Fix -> keeps Fix text + optional note in order.
      await addOptionalNote("Seen on phone");
      await tapFix();
      const fixInput5 = container.querySelector(
        'input[aria-label="What should change? A few words is enough."]',
      ) as HTMLInputElement;
      await act(async () => {
        setInputValue(fixInput5, "Trim title");
      });
      const saveFix5 = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Save Fix",
      )!;
      await act(async () => {
        saveFix5.click();
      });
      await flushEffects();

      // Card 6: custom Fix note alone keeps plain custom text.
      await tapFix();
      const fixInput6 = container.querySelector(
        'input[aria-label="What should change? A few words is enough."]',
      ) as HTMLInputElement;
      await act(async () => {
        setInputValue(fixInput6, "Devon's league label is stale");
      });
      const saveFix6 = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Save Fix",
      )!;
      await act(async () => {
        saveFix6.click();
      });
      await flushEffects();

      expect(submitted).toEqual([
        { item_key: "d-1", answer: "fix", note: "[name]" },
        { item_key: "d-2", answer: "fix", note: "[second]" },
        { item_key: "d-3", answer: "fix", note: "[fact]" },
        { item_key: "d-4", answer: "fix", note: "[second] Clarify league From morning walk" },
        { item_key: "d-5", answer: "fix", note: "Trim title Seen on phone" },
        { item_key: "d-6", answer: "fix", note: "Devon's league label is stale" },
      ]);
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Fix input becomes readOnly while a slow save is in flight and keeps the note preview intact", async () => {
    window.localStorage.setItem("bainluck_grader_name", "Devon");
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;
    let resolveAnswer: (() => void) | null = null;
    const submitted: Array<{ item_key: string; answer: string; note: string }> = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Devon",
          batches: [
            {
              batch_id: "b-slow",
              surface: "label_discover",
              question_kind: "keep_fix_drop",
              title: "Daily Discover",
              short_label: "Daily Discover",
              intro: "Keep, Fix, or Drop.",
              example_count: 0,
              total_items: 2,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/b-slow")) {
        return jsonRes({
          batch_id: "b-slow",
          surface: "label_discover",
          question_kind: "keep_fix_drop",
          title: "Daily Discover",
          short_label: "Daily Discover",
          intro: "Keep, Fix, or Drop.",
          instructions: [],
          total_items: 2,
          already_completed: 0,
          examples: [],
          choices: [
            { value: "keep", label: "Keep", hint: "Good" },
            { value: "fix", label: "Fix", hint: "Needs edit" },
            { value: "drop", label: "Drop", hint: "Remove" },
          ],
          items: [
            {
              item_key: "s-1",
              position: 1,
              kind: "keep_fix_drop",
              prompt: "Synthetic card one",
              card: { title: "Synthetic card one", category: "Sports", outcomes: ["A 55%", "B 45%"], what_to_check: ["Check."] },
            },
            {
              item_key: "s-2",
              position: 2,
              kind: "keep_fix_drop",
              prompt: "Synthetic card two",
              card: { title: "Synthetic card two", category: "Sports", outcomes: ["A 45%", "B 55%"], what_to_check: ["Check."] },
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submitted.push({
          item_key: String(body.item_key ?? ""),
          answer: String(body.answer ?? ""),
          note: String(body.note ?? ""),
        });
        await new Promise<void>((resolve) => {
          resolveAnswer = resolve;
        });
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: "label_discover",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "Devon",
          expert: false,
        });
      }
      return jsonRes({
        batch_id: "b-slow",
        surface: "label_discover",
        grader: "Devon",
        grader_expert: false,
        total_items: 2,
        done_count: 1,
        check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
        counts: { keep: 0, fix: 1, dull: 0, drop: 0 },
      });
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    try {
      await act(async () => {
        root.render(React.createElement(UnifiedLabelPage));
      });
      await flushEffects();

      const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Start cards"),
      ) as HTMLButtonElement;
      expect(startBtn).toBeDefined();
      await act(async () => {
        startBtn.click();
      });
      await flushEffects();

      const guideStartBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Start cards"),
      ) as HTMLButtonElement | undefined;
      if (guideStartBtn) {
        await act(async () => {
          guideStartBtn.click();
        });
        await flushEffects();
      }

      const addLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      if (addLink) {
        await act(async () => {
          addLink.click();
        });
        await flushEffects(2);
      }
      const optInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => {
        setInputValue(optInput, "Wait note");
      });

      const fixBtn = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.includes("Fix") && !b.textContent?.includes("Save"),
      ) as HTMLButtonElement;
      await act(async () => {
        fixBtn.click();
      });
      await flushEffects(3);

      const preview = container.querySelector('[data-testid="label-fix-optional-note-preview"]');
      expect(preview?.textContent).toContain("Wait note");

      const fixInput = container.querySelector(
        'input[aria-label="What should change? A few words is enough."]',
      ) as HTMLInputElement;
      await act(async () => {
        setInputValue(fixInput, "Clarify team");
      });

      const saveFixBtn = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Save Fix",
      ) as HTMLButtonElement;
      await act(async () => {
        saveFixBtn.click();
      });
      await flushEffects(2);

      // While save is in flight, input is readOnly and further onChange edits are ignored.
      expect(fixInput.readOnly).toBe(true);
      await act(async () => {
        setInputValue(fixInput, "Ignored late typing");
      });
      expect(fixInput.value).toBe("Clarify team");
      expect(container.querySelector('[data-testid="label-fix-optional-note-preview"]')?.textContent).toContain(
        "Wait note",
      );

      expect(resolveAnswer).not.toBeNull();
      await act(async () => {
        resolveAnswer?.();
      });
      await flushEffects(6);

      expect(submitted).toEqual([{ item_key: "s-1", answer: "fix", note: "Clarify team Wait note" }]);
      expect(container.textContent).toContain("Synthetic card two");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
