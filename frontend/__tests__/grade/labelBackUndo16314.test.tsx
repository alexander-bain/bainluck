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

let mockAuthState = {
  secret: "tok-owner",
  mode: "account" as const,
  email: "owner@example.com",
  displayName: "Alex",
  accessLevel: "owner" as const,
  clearSecret: jest.fn(),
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

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

function jsonRes(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers({ "content-type": "application/json" }),
    json: async () => body,
    text: async () => JSON.stringify(body),
  } as unknown as Response;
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

const CHOICES = [
  { value: "great", label: "Great", hint: "Clear and fun" },
  { value: "keep", label: "Keep", hint: "Solid card" },
  { value: "fix", label: "Fix", hint: "Needs an edit" },
  { value: "dull", label: "Dull", hint: "Skip this topic" },
  { value: "drop", label: "Drop", hint: "Do not show" },
];

const INVENTED_BATCH_ID = "label-drafts-invented-back-16314";

function makeItems() {
  return [
    {
      position: 1,
      item_key: "inv-card-1",
      kind: "keep_fix_drop",
      prompt: "Keep, fix, dull, or drop this card?",
      card: {
        kind: "keep_fix_drop",
        headline: "Harbor Ferries On-Time Share",
        title: "Will harbor ferries hit 90% on-time arrival?",
        eyebrow: "Practice Card 1",
        what_to_check: ["Is the question clear and worth guessing?"],
      },
    },
    {
      position: 2,
      item_key: "inv-card-2",
      kind: "keep_fix_drop",
      prompt: "Keep, fix, dull, or drop this card?",
      card: {
        kind: "keep_fix_drop",
        headline: "Orchard Festival Attendance",
        title: "Will attendance pass 25,000?",
        eyebrow: "Practice Card 2",
        what_to_check: ["Is the question clear and worth guessing?"],
      },
    },
  ];
}

function installFetch(
  submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }>,
) {
  const items = makeItems();
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/api/admin/ranking/label/batches")) {
      return jsonRes({
        batches: [
          {
            batch_id: INVENTED_BATCH_ID,
            title: "Practice Drafts",
            short_label: "Practice",
            surface: "label_game_cards",
            question_kind: "keep_fix_drop",
            total_items: items.length,
            completed_count: 0,
            example_count: 0,
          },
        ],
      });
    }
    if (url.includes(`/api/admin/ranking/label/batch/${INVENTED_BATCH_ID}`)) {
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        title: "Practice Drafts",
        intro: "Grade each practice card.",
        surface: "label_game_cards",
        question_kind: "keep_fix_drop",
        total_items: items.length,
        already_completed: 0,
        choices: CHOICES,
        examples: [],
        items,
      });
    }
    if (url.includes("/api/admin/ranking/label/answers")) {
      const body = JSON.parse(String(init?.body || "{}"));
      submitted.push({
        item_key: body.item_key,
        answer: body.answer,
        note: body.note ?? null,
        revise: body.revise,
      });
      return jsonRes({
        status: "ok",
        batch_id: INVENTED_BATCH_ID,
        surface: "label_game_cards",
        item_key: body.item_key,
        position: body.position,
        answer: body.answer,
      });
    }
    if (url.includes("/api/admin/ranking/label/summary")) {
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        title: "Practice Drafts",
        total_items: items.length,
        done_count: items.length,
        answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 1 },
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_right: 0,
        },
      });
    }
    return jsonRes({ batches: [], total: 0, graded: 0, held: 0 });
  }) as typeof fetch;
}

async function openFirstCard(container: HTMLElement) {
  const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.includes("Start cards"),
  );
  expect(startBtn).toBeDefined();
  await act(async () => {
    startBtn!.click();
  });
  await flushEffects();

  const guideBtn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.includes("Start cards"),
  );
  if (guideBtn) {
    await act(async () => {
      guideBtn.click();
    });
    await flushEffects();
  }
}

function findChoiceButton(container: HTMLElement, label: string): HTMLButtonElement {
  const btn = Array.from(container.querySelectorAll("button")).find((b) =>
    b.textContent?.startsWith(label),
  ) as HTMLButtonElement | undefined;
  expect(btn).toBeDefined();
  return btn!;
}

describe("#16314 Back / Undo on /grade/label", () => {
  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    mockAuthState = {
      secret: "tok-owner",
      mode: "account" as const,
      email: "owner@example.com",
      displayName: "Alex",
      accessLevel: "owner" as const,
      clearSecret: jest.fn(),
    };
  });

  test("Back button starts disabled, steps back with previous grade highlighted, sends revise=true, and keeps saved count steady", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }> = [];
    installFetch(submitted);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await openFirstCard(container);

      const backBtn = container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement;
      expect(backBtn).not.toBeNull();
      expect(backBtn.disabled).toBe(true);
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");

      // Grade card 1 as Great
      await act(async () => {
        findChoiceButton(container, "Great").click();
      });
      await flushEffects();

      expect(submitted).toEqual([
        { item_key: "inv-card-1", answer: "great", note: null, revise: undefined },
      ]);
      expect(container.textContent).toContain("Orchard Festival Attendance");
      expect(container.textContent).toContain("1 saved");
      expect((container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).disabled).toBe(false);

      // Step back to card 1
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();

      expect(container.textContent).toContain("Harbor Ferries On-Time Share");
      const banner = container.querySelector('[data-testid="label-revising-banner"]');
      expect(banner).not.toBeNull();
      expect(banner?.textContent).toContain("Revising previous grade:");
      expect(banner?.textContent).toContain("Great");
      const greatBtn = findChoiceButton(container, "Great");
      expect(greatBtn.getAttribute("aria-pressed")).toBe("true");
      expect(greatBtn.textContent).toContain("Current");

      // Replace grade with Drop
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects();

      expect(submitted[1]).toEqual({
        item_key: "inv-card-1",
        answer: "drop",
        note: null,
        revise: true,
      });
      expect(container.textContent).toContain("Orchard Festival Attendance");
      expect(container.textContent).toContain("1 saved");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Backspace and Z step back outside inputs but are ignored while typing a note", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }> = [];
    installFetch(submitted);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await openFirstCard(container);

      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");

      // Open optional note input and ensure Backspace / z do not step back while focused inside it
      await act(async () => {
        (container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement).click();
      });
      await flushEffects(2);
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      expect(noteInput).not.toBeNull();
      await act(async () => {
        setInputValue(noteInput, "quiz");
        noteInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Backspace", bubbles: true }));
        noteInput.dispatchEvent(new KeyboardEvent("keydown", { key: "z", bubbles: true }));
      });
      await flushEffects(2);
      expect(container.textContent).toContain("Orchard Festival Attendance");

      // Pressing z outside the input steps back to card 1
      await act(async () => {
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "z", bubbles: true }));
      });
      await flushEffects(2);
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");
      expect(findChoiceButton(container, "Keep").getAttribute("aria-pressed")).toBe("true");

      // Re-submit card 1 and step back again with Backspace
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");
      await act(async () => {
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "Backspace", bubbles: true }));
      });
      await flushEffects(2);
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Multi-step Back works across summary back to last card and back to first card", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }> = [];
    installFetch(submitted);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await openFirstCard(container);

      await act(async () => {
        findChoiceButton(container, "Great").click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();

      // Now on summary after final card
      const summaryBackBtn = container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement;
      expect(summaryBackBtn).not.toBeNull();
      await act(async () => {
        summaryBackBtn.click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");
      expect(findChoiceButton(container, "Keep").getAttribute("aria-pressed")).toBe("true");

      // Step back a second time to card 1
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");
      expect(findChoiceButton(container, "Great").getAttribute("aria-pressed")).toBe("true");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Fix reason tag never duplicates or stacks on repeat or switch, and preserves trailing note text", async () => {
    const { formatFixReasonNote } = await import("@/lib/ranking/fixReasons");
    expect(formatFixReasonNote("[name]", "[name] Clarify team", "")).toBe("[name] Clarify team");
    expect(formatFixReasonNote("[fact]", "[name] Clarify team", "[second] Extra detail")).toBe(
      "[fact] Clarify team Extra detail",
    );
    const longOpt = "a".repeat(120);
    const longFix = "b".repeat(120);
    const combined = formatFixReasonNote("[second]", `[name] ${longFix}`, longOpt);
    expect(combined.startsWith("[second] ")).toBe(true);
    expect(combined).not.toContain("[name]");
    expect(combined.endsWith(longOpt)).toBe(true);
  });

  test("Back twice, revise card 1, advance to card 2, and repeat highlighted non-Fix answer preserves card 2 note", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }> = [];
    installFetch(submitted);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await openFirstCard(container);

      // Card 1: Great (no note)
      await act(async () => {
        findChoiceButton(container, "Great").click();
      });
      await flushEffects();

      // Card 2: add note and save Keep
      await act(async () => {
        (container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement).click();
      });
      await flushEffects(2);
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => {
        setInputValue(noteInput, "keep this context");
      });
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(submitted[1].note).toBe("keep this context");

      // Summary -> Back to card 2 -> Back to card 1 -> revise card 1 to Drop
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects();

      // Card 2 must restore its saved note and send it (never null) when repeating Keep
      expect(container.textContent).toContain("Orchard Festival Attendance");
      const restoredInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      expect(restoredInput).not.toBeNull();
      expect(restoredInput.value).toBe("keep this context");
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(submitted[3]).toEqual({
        item_key: "inv-card-2",
        answer: "keep",
        note: "keep this context",
        revise: true,
      });
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Locked check card disables choices on Back and advances via Next without resubmitting; mismatched 200 echo blocks advance", async () => {
    const items = makeItems();
    const submitted: Array<{ item_key: string; answer: string; revise?: boolean }> = [];
    let mismatchEcho = false;
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          batches: [
            {
              batch_id: INVENTED_BATCH_ID,
              title: "Practice Drafts",
              short_label: "Practice",
              surface: "label_game_cards",
              question_kind: "keep_fix_drop",
              total_items: items.length,
              completed_count: 0,
              example_count: 0,
            },
          ],
        });
      }
      if (url.includes(`/api/admin/ranking/label/batch/${INVENTED_BATCH_ID}`)) {
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          title: "Practice Drafts",
          intro: "Grade each practice card.",
          surface: "label_game_cards",
          question_kind: "keep_fix_drop",
          total_items: items.length,
          already_completed: 0,
          choices: CHOICES,
          examples: [],
          items,
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submitted.push({ item_key: body.item_key, answer: body.answer, revise: body.revise });
        if (mismatchEcho) {
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            item_key: body.item_key,
            position: body.position,
            answer: "wrong-answer",
          });
        }
        return jsonRes({
          status: "ok",
          batch_id: INVENTED_BATCH_ID,
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          ...(body.item_key === "inv-card-1"
            ? { check_feedback: { is_check: true, caught: true, line: "Good catch." } }
            : {}),
        });
      }
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        total_items: items.length,
        done_count: items.length,
        answer_counts: {},
        check_performance: {
          planted_seen: 0,
          planted_caught: 0,
          known_clean_seen: 0,
          known_clean_right: 0,
        },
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
      await openFirstCard(container);

      // Card 1 is a check card
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");

      // Step back to locked check card 1 -> choices disabled, locked banner shown, Next advances without resubmitting
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-locked-check-banner"]')).not.toBeNull();
      expect(findChoiceButton(container, "Great").disabled).toBe(true);
      const nextBtn = container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement;
      expect(nextBtn).not.toBeNull();
      await act(async () => {
        nextBtn.click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");
      expect(submitted).toHaveLength(1);

      // Initial save on card 2 succeeds; then step back and test mismatched 200 echo on revision (revise=true)
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      mismatchEcho = true;
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Orchard Festival Attendance");
      expect(container.textContent).toContain("Could not verify this answer");
      expect(findChoiceButton(container, "Keep").getAttribute("aria-pressed")).toBe("true");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Same-account secret token refresh preserves Back/Next, highlight, and locked state; Fix reason tag survives Back + Save Fix", async () => {
    const submitted: Array<{ item_key: string; answer: string; note: string | null; revise?: boolean }> = [];
    installFetch(submitted);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await openFirstCard(container);

      // Select Fix reason [name] on card 1
      await act(async () => {
        findChoiceButton(container, "Fix").click();
      });
      await flushEffects(2);
      await act(async () => {
        (container.querySelector('[data-testid="label-fix-reason-name"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(submitted[0]).toEqual({ item_key: "inv-card-1", answer: "fix", note: "[name]", revise: undefined });

      // Step back to card 1 and simulate same-account token refresh (new secret string)
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      mockAuthState = { ...mockAuthState, secret: "tok-owner-refreshed-2" };
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();

      // Highlight and Next button must survive the same-account token refresh
      expect(findChoiceButton(container, "Fix").getAttribute("aria-pressed")).toBe("true");
      expect(container.querySelector('[data-testid="label-forward-button"]')).not.toBeNull();

      // Reopen Fix and press Save Fix without editing text -> must preserve [name] tag
      await act(async () => {
        findChoiceButton(container, "Fix").click();
      });
      await flushEffects(2);
      const saveFixBtn = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Save Fix"),
      ) as HTMLButtonElement;
      await act(async () => {
        saveFixBtn.click();
      });
      await flushEffects();
      expect(submitted[1]).toEqual({ item_key: "inv-card-1", answer: "fix", note: "[name]", revise: true });
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
