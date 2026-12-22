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

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("Call 375 (#14562): Fix asks for its note when tapped", () => {
  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("tapping Fix or pressing its shortcut does not post until Save Fix / Enter; Back returns with nothing saved", async () => {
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
              batch_id: "call375-rodeo",
              surface: "label_rodeo",
              question_kind: "keep_fix_drop",
              title: "Rodeo card check",
              short_label: "Rodeo",
              intro: "Keep, Fix, Dull or Drop each card.",
              example_count: 0,
              total_items: 3,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/call375-rodeo")) {
        return jsonRes({
          batch_id: "call375-rodeo",
          surface: "label_rodeo",
          question_kind: "keep_fix_drop",
          title: "Rodeo card check",
          short_label: "Rodeo",
          intro: "Keep, Fix, Dull or Drop each card.",
          instructions: [],
          choices: fourChoices,
          examples: [],
          total_items: 3,
          already_completed: 0,
          items: [
            {
              item_key: "r-1",
              position: 1,
              kind: "keep_fix_drop",
              prompt: "Keep, Fix, Dull or Drop?",
              card: {
                title: "Meadowlark Cup Semifinals",
                category: "Sports",
                date_line: "Season Finals",
                outcomes: ["Owls 62%", "Hawks 38%"],
                what_to_check: ["Check clarity."],
              },
            },
            {
              item_key: "r-2",
              position: 2,
              kind: "keep_fix_drop",
              prompt: "Keep, Fix, Dull or Drop?",
              card: {
                title: "Cedar Creek Rainfall",
                category: "Weather",
                date_line: "Season Finals",
                outcomes: ["Yes 48%", "No 52%"],
                what_to_check: ["Check threshold."],
              },
            },
            {
              item_key: "r-3",
              position: 3,
              kind: "keep_fix_drop",
              prompt: "Keep, Fix, Dull or Drop?",
              card: {
                title: "Oakridge Marathon Pace",
                category: "Sports",
                date_line: "Season Finals",
                outcomes: ["Yes 30%", "No 70%"],
                what_to_check: ["Check wording."],
              },
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submitted.push({ item_key: body.item_key, answer: body.answer, note: body.note });
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: "label_rodeo",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "Maya",
          expert: false,
        });
      }
      return jsonRes({
        batch_id: "call375-rodeo",
        surface: "label_rodeo",
        grader: "Maya",
        total_items: 3,
        done_count: 3,
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          false_alarms: 0,
          known_total: 0,
          known_exact_matches: 0,
        },
        peer_overlap_items: 0,
        peer_matched_items: 0,
        helper_rows_kept_apart: true,
        grader_expert: false,
        grader_pool: "helper",
        expert_labeler_count: 0,
        helper_labeler_count: 1,
      });
    }) as unknown as typeof fetch;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const startBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement;
    await act(async () => {
      startBtn.click();
    });
    await flushEffects();

    // Pre-card guide appears on first batch open.
    const guideStart = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement;
    await act(async () => {
      guideStart.click();
    });
    await flushEffects();

    // Always-open note field is gone; "Add a note" link sits under the card.
    expect(host.querySelector('input[aria-label="Optional note"]')).toBeNull();
    expect(host.querySelector('[data-testid="label-add-note-link"]')?.textContent).toBe("Add a note");

    // 1. Tapping Fix does NOT post yet; typing a Fix note, tapping Back, and tapping Dull must not leak the Fix note.
    const fixBtn1 = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Fix"),
    ) as HTMLButtonElement;
    await act(async () => {
      fixBtn1.click();
    });
    await flushEffects();
    expect(submitted).toHaveLength(0);
    expect(host.textContent).toContain("Tap a reason to save, or write your own.");
    const fixInput1 = host.querySelector(
      'input[aria-label="What should change? A few words is enough."]',
    ) as HTMLInputElement;
    expect(fixInput1).toBeTruthy();
    expect(document.activeElement).toBe(fixInput1);

    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(fixInput1, "Abandoned fix draft");
      fixInput1.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const backBtn = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Back",
    ) as HTMLButtonElement;
    await act(async () => {
      backBtn.click();
    });
    await flushEffects();
    expect(submitted).toHaveLength(0);
    expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();
    expect(host.textContent).toContain("Card 1 of 3");

    // Re-opening Fix preserves the card's draft, and Escape returns without saving.
    const fixBtn1Again = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Fix"),
    ) as HTMLButtonElement;
    await act(async () => {
      fixBtn1Again.click();
    });
    await flushEffects();
    const fixInput1Again = host.querySelector(
      'input[aria-label="What should change? A few words is enough."]',
    ) as HTMLInputElement;
    expect(fixInput1Again.value).toBe("Abandoned fix draft");
    await act(async () => {
      fixInput1Again.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    await flushEffects();
    expect(host.querySelector('[data-testid="label-fix-note-panel"]')).toBeNull();

    // Tapping Dull on Card 1 after abandoning the Fix note must post note: null (no hidden Fix note leak).
    const dullBtnCard1 = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Dull"),
    ) as HTMLButtonElement;
    await act(async () => {
      dullBtnCard1.click();
    });
    await flushEffects();
    expect(submitted).toEqual([{ item_key: "r-1", answer: "dull", note: null }]);

    // 2. Card 2: Keyboard shortcut "2" opens Fix note without posting (blank initial note); typing + Enter saves Fix.
    expect(host.textContent).toContain("Card 2 of 3");
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "2" }));
    });
    await flushEffects();
    expect(submitted).toHaveLength(1);
    const fixInput2 = host.querySelector(
      'input[aria-label="What should change? A few words is enough."]',
    ) as HTMLInputElement;
    expect(fixInput2.value).toBe("");
    expect(document.activeElement).toBe(fixInput2);
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(fixInput2, "Shorten the lead");
      fixInput2.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      fixInput2.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    await flushEffects();
    expect(submitted).toEqual([
      { item_key: "r-1", answer: "dull", note: null },
      { item_key: "r-2", answer: "fix", note: "Shorten the lead" },
    ]);

    // 3. Card 3: Save Fix with empty note works via Save Fix button (does not carry Card 2's Fix note).
    expect(host.textContent).toContain("Card 3 of 3");
    const fixBtn3 = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Fix"),
    ) as HTMLButtonElement;
    await act(async () => {
      fixBtn3.click();
    });
    await flushEffects();
    expect(submitted).toHaveLength(2);
    const saveFixBtn = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Save Fix",
    ) as HTMLButtonElement;
    await act(async () => {
      saveFixBtn.click();
    });
    await flushEffects();
    expect(submitted).toEqual([
      { item_key: "r-1", answer: "dull", note: null },
      { item_key: "r-2", answer: "fix", note: "Shorten the lead" },
      { item_key: "r-3", answer: "fix", note: null },
    ]);

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });
});
