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
        grader: "user:owner-1",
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
        grader: "user:owner-1",
        expert: true,
      });
    }
    if (url.includes("/api/admin/ranking/label/summary")) {
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        surface: "label_game_cards",
        grader: "user:owner-1",
        grader_expert: true,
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
          grader: "user:owner-1",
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
          surface: "label_game_cards",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "user:owner-1",
          expert: true,
          ...(body.item_key === "inv-card-1"
            ? { check_feedback: { is_check: true, caught: true, line: "Good catch." } }
            : {}),
        });
      }
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        surface: "label_game_cards",
        grader: "user:owner-1",
        grader_expert: true,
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
      expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
      expect(findChoiceButton(container, "Keep").getAttribute("aria-pressed")).toBe("false");
      expect(findChoiceButton(container, "Keep").textContent).not.toContain("Current");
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

  test("Lost-reply check retries: keeps server saved note on Back and shows Next on mismatched choice", async () => {
    const items = makeItems();
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "user:owner-1",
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
        if (body.item_key === "inv-card-1") {
          // Server kept first answer "keep" and original note "Original note".
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: "keep",
            note: "Original note",
            grader: "user:owner-1",
            expert: true,
            check_feedback: { is_check: true, caught: false, line: "Locked check card." },
          });
        }
        return jsonRes({
          status: "ok",
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "user:owner-1",
          expert: true,
        });
      }
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        surface: "label_game_cards",
        grader: "user:owner-1",
        grader_expert: true,
        title: "Practice Drafts",
        total_items: items.length,
        done_count: items.length,
        answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 1 },
        check_performance: { planted_seen: 1, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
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

      // Case A: User opens the REAL Optional note input, enters a replacement note, and retries locked check with a different choice ("drop").
      const noteToggleA = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
      expect(noteToggleA).not.toBeNull();
      await act(async () => {
        noteToggleA!.click();
      });
      await flushEffects();
      const noteInputA = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
      expect(noteInputA).not.toBeNull();
      await act(async () => {
        setInputValue(noteInputA!, "Unsaved replacement note");
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("This check card was already locked with your first answer.");
      // Immediately (BEFORE Next/Back), visible note must be the server's saved note and locked!
      const lockedInputA = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
      expect(lockedInputA).not.toBeNull();
      expect(lockedInputA!.value).toBe("Original note");
      expect(lockedInputA!.readOnly).toBe(true);
      expect(lockedInputA!.disabled).toBe(true);
      const nextBtn = container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement | null;
      expect(nextBtn).not.toBeNull();
      // Advance then step Back -> saved note stays "Original note" and locked.
      await act(async () => {
        nextBtn!.click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      const backInputA = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
      expect(backInputA).not.toBeNull();
      expect(backInputA!.value).toBe("Original note");
      expect(backInputA!.disabled).toBe(true);

      // Case B: Reload and submit matching choice "keep" with unsaved optional note -> Back displays "Original note".
      await act(async () => {
        root.unmount();
      });
      const container2 = document.createElement("div");
      document.body.appendChild(container2);
      const root2 = createRoot(container2);
      try {
        await act(async () => {
          root2.render(<UnifiedLabelPage />);
        });
        await flushEffects();
        await openFirstCard(container2);
        const noteToggle = container2.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement | null;
        expect(noteToggle).not.toBeNull();
        await act(async () => {
          noteToggle!.click();
        });
        await flushEffects();
        const noteArea = container2.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
        expect(noteArea).not.toBeNull();
        await act(async () => {
          setInputValue(noteArea!, "Unsaved replacement note");
        });
        await flushEffects();
        await act(async () => {
          findChoiceButton(container2, "Keep").click();
        });
        await flushEffects();
        await act(async () => {
          (container2.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        const restoredNoteEl = container2.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
        expect(restoredNoteEl).not.toBeNull();
        expect(restoredNoteEl!.value).toBe("Original note");
        expect(restoredNoteEl!.disabled).toBe(true);
        expect(container2.textContent).not.toContain("Unsaved replacement note");
      } finally {
        await act(async () => {
          root2.unmount();
        });
        container2.remove();
      }
    } finally {
      try {
        await act(async () => {
          root.unmount();
        });
      } catch {
        // Already unmounted in Case B transition.
      }
      container.remove();
    }
  });

  test("Summary GET retries once on 401 after mid-flight token renewal and rejects wrong-batch 200", async () => {
    const items = makeItems();
    let releaseFirstSummary: (() => void) | null = null;
    const firstSummaryGate = new Promise<void>((resolve) => {
      releaseFirstSummary = resolve;
    });
    let summaryCalls = 0;
    let returnWrongBatch = false;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "user:owner-1",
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
        return jsonRes({
          status: "ok",
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "user:owner-1",
          expert: true,
        });
      }
      if (url.includes("/api/admin/ranking/label/summary")) {
        summaryCalls += 1;
        if (returnWrongBatch) {
          return jsonRes({
            batch_id: "other-unrelated-batch",
            surface: "label_game_cards",
            grader: "user:owner-1",
            grader_expert: true,
            title: "Unrelated Batch",
            total_items: 99,
            done_count: 99,
            peer_overlap_items: 12,
            peer_matched_items: 11,
            answer_counts: { great: 99, keep: 0, fix: 0, dull: 0, drop: 0 },
            check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
          });
        }
        if (summaryCalls === 1) {
          await firstSummaryGate;
          return jsonRes({ detail: "Expired token" }, 401);
        }
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Practice Drafts",
          total_items: items.length,
          done_count: items.length,
          peer_overlap_items: 2,
          peer_matched_items: 2,
          answer_counts: { great: 0, keep: 2, fix: 0, dull: 0, drop: 0 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
        });
      }
      return jsonRes({ batches: [], total: 0, graded: 0, held: 0 });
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
      // Answer both cards to trigger summary GET #1 (held).
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(summaryCalls).toBe(1);

      // Renew token while GET #1 is in flight, then reject GET #1 with 401 -> must retry with fresh token.
      mockAuthState = { ...mockAuthState, secret: "tok-owner-renewed-summary" };
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      if (releaseFirstSummary) (releaseFirstSummary as () => void)();
      await flushEffects(6);
      expect(summaryCalls).toBe(2);
      expect(container.textContent).toContain("Saved.");

      // Wrong-batch 200 on summary GET must be rejected and never show unrelated results.
      returnWrongBatch = true;
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(6);
      expect(container.textContent).toContain("Could not verify these totals");
      expect(container.textContent).not.toContain("11 of 12");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Rejects malformed/missing grader fields when verified grader is known and preserves verified grader across same-account renewal", async () => {
    const items = makeItems();
    let listGrader = "user:alpha";
    let answerPayloadOverride: Record<string, unknown> | null = null;
    let summaryPayloadOverride: Record<string, unknown> | null = null;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: listGrader,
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
        if (answerPayloadOverride) {
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            expert: true,
            ...answerPayloadOverride,
          });
        }
        return jsonRes({
          status: "ok",
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "user:alpha",
          expert: true,
        });
      }
      if (url.includes("/api/admin/ranking/label/summary")) {
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          title: "Practice Drafts",
          total_items: items.length,
          done_count: items.length,
          peer_overlap_items: 2,
          peer_matched_items: 2,
          grader: "user:alpha",
          grader_expert: true,
          answer_counts: { great: 0, keep: 2, fix: 0, dull: 0, drop: 0 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
          ...(summaryPayloadOverride ?? {}),
        });
      }
      return jsonRes({ batches: [], total: 0, graded: 0, held: 0 });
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

      // Malformed grader types (null, number, object, omitted) must be rejected.
      for (const bad of [{ grader: null }, { grader: 123 }, { grader: {} }, { grader: undefined }]) {
        answerPayloadOverride = bad;
        await act(async () => {
          findChoiceButton(container, "Keep").click();
        });
        await flushEffects();
        expect(container.textContent).toContain("Could not verify this answer");
        expect(container.textContent).toContain("Harbor Ferries On-Time Share");
      }

      // Same-account token refresh where renewed list claims grader B -> must preserve original verified grader A!
      listGrader = "user:beta";
      mockAuthState = { ...mockAuthState, secret: "tok-owner-renewed-keep-a" };
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      answerPayloadOverride = { grader: "user:beta" };
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Could not verify this answer");
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");

      // Matching grader A advances cleanly; bad summary grader_expert/surface/total_items rejected.
      answerPayloadOverride = null;
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      summaryPayloadOverride = { grader_expert: false };
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(4);
      expect(container.textContent).toContain("Could not verify these totals");
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("Two-surface Next set after same-account renewal uses active detail.surface, rejects total_items < detail.total_items, and rejects answers/summaries when initial list omits grader", async () => {
    const setA = makeItems().slice(0, 1);
    const setB = makeItems().slice(1, 2);
    let setBTotalOverride = 1;
    let omitInitialGrader = false;

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          ...(omitInitialGrader ? {} : { grader: "user:owner-1" }),
          batches: [
            {
              batch_id: "batch-surf-a",
              title: "Set One",
              short_label: "Set One",
              surface: "label_rodeo",
              question_kind: "keep_fix_drop",
              total_items: 1,
              completed_count: 0,
              example_count: 0,
            },
            {
              batch_id: "batch-surf-b",
              title: "Set Two",
              short_label: "Set Two",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              total_items: 1,
              completed_count: 0,
              example_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/batch-surf-a")) {
        return jsonRes({
          batch_id: "batch-surf-a",
          title: "Set One",
          intro: "One.",
          surface: "label_rodeo",
          question_kind: "keep_fix_drop",
          total_items: 1,
          already_completed: 0,
          choices: CHOICES,
          examples: [],
          items: setA,
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/batch-surf-b")) {
        return jsonRes({
          batch_id: "batch-surf-b",
          title: "Set Two",
          intro: "Two.",
          surface: "label_triage",
          question_kind: "keep_fix_drop",
          total_items: 1,
          already_completed: 0,
          choices: CHOICES,
          examples: [],
          items: setB,
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: body.batch_id === "batch-surf-b" ? "label_triage" : "label_rodeo",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "user:owner-1",
          expert: true,
        });
      }
      if (url.includes("/api/admin/ranking/label/summary?batch_id=batch-surf-a")) {
        return jsonRes({
          batch_id: "batch-surf-a",
          surface: "label_rodeo",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Set One",
          total_items: 1,
          done_count: 1,
          peer_overlap_items: 1,
          peer_matched_items: 1,
          answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 0 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
        });
      }
      if (url.includes("/api/admin/ranking/label/summary?batch_id=batch-surf-b")) {
        return jsonRes({
          batch_id: "batch-surf-b",
          surface: "label_triage",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Set Two",
          total_items: setBTotalOverride,
          done_count: 1,
          peer_overlap_items: 1,
          peer_matched_items: 1,
          answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 0 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
        });
      }
      return jsonRes({ batches: [], total: 0, graded: 0, held: 0 });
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
      // Renew same signed-in account while Set One (label_rodeo) is open.
      mockAuthState = { ...mockAuthState, secret: "tok-owner-renewed-two-surf" };
      await act(async () => {
        root.render(<UnifiedLabelPage />);
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(4);
      const nextBtn = container.querySelector('[data-testid="label-summary-next-waiting"]') as HTMLButtonElement | null;
      expect(nextBtn).not.toBeNull();
      await act(async () => {
        nextBtn!.click();
      });
      await flushEffects(4);
      const startSetTwo = Array.from(container.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Start cards") || b.textContent?.trim() === "Continue",
      ) as HTMLButtonElement | undefined;
      if (startSetTwo) {
        await act(async () => {
          startSetTwo.click();
        });
        await flushEffects(4);
      }
      // Set Two (label_triage) must accept its own surface summary (uses detail.surface, not stale Set One surface).
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(4);
      expect(container.textContent).not.toContain("Could not verify these totals");
      expect(container.textContent).toContain("Saved.");

      // total_items < detail.total_items (0 < 1) must be rejected.
      setBTotalOverride = 0;
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(4);
      expect(container.textContent).toContain("Could not verify these totals");

      // Missing grader on initial /batches must refuse locally and send zero POST /answers requests.
      await act(async () => {
        root.unmount();
      });
      omitInitialGrader = true;
      let postsAfterMissingGrader = 0;
      const prevFetch = global.fetch;
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/answers")) postsAfterMissingGrader += 1;
        return prevFetch(input, init);
      }) as typeof fetch;
      const container2 = document.createElement("div");
      document.body.appendChild(container2);
      const root2 = createRoot(container2);
      try {
        await act(async () => {
          root2.render(<UnifiedLabelPage />);
        });
        await flushEffects();
        await openFirstCard(container2);
        await act(async () => {
          findChoiceButton(container2, "Keep").click();
        });
        await flushEffects(4);
        expect(postsAfterMissingGrader).toBe(0);
        expect(container2.textContent).toContain("Could not verify this answer");
      } finally {
        await act(async () => {
          root2.unmount();
        });
        container2.remove();
      }
    } finally {
      try {
        await act(async () => {
          root.unmount();
        });
      } catch {
        // Already unmounted in missing-grader subcase.
      }
      container.remove();
    }
  });

  test("Summary rejects missing total_items and invalid done_count values", async () => {
    const items = makeItems();
    const badSummaries: Array<Record<string, unknown>> = [
      { done_count: 2 }, // missing total_items
      { total_items: 2 }, // missing done_count
      { total_items: 2, done_count: -1 },
      { total_items: 2, done_count: 1.5 },
      { total_items: 2, done_count: 0 },
      { total_items: 2, done_count: 1, answer_counts: { keep: 1 } }, // contradicts 2 acknowledged cards
      { total_items: 2, done_count: 3 },
      { total_items: 4, done_count: 3, answer_counts: { keep: 3 } }, // exceeds known eligible count
      { total_items: 4, done_count: 4, answer_counts: { keep: 4 } }, // exceeds known eligible count
      { total_items: 1, done_count: 1 }, // smaller than eligible count
    ];
    for (const override of badSummaries) {
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({
            grader: "user:owner-1",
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
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "user:owner-1",
            expert: true,
          });
        }
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Practice Drafts",
          answer_counts: { keep: 2 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
          ...override,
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
        await act(async () => {
          findChoiceButton(container, "Keep").click();
        });
        await flushEffects();
        await act(async () => {
          findChoiceButton(container, "Keep").click();
        });
        await flushEffects(4);
        const text = container.textContent || "";
        expect(text).toContain("Could not verify these totals");
        expect(text).toContain("Totals unverified");
        expect(text).toContain("Answers saved. Totals could not be verified.");
        expect(text).toContain("Your answers were acknowledged, but the set totals could not be verified yet.");
        expect(text).not.toContain("Finished");
        expect(text).not.toContain("All saved");
        expect(text).not.toContain("Saved.");
        expect(text).not.toContain("undefined of NaN");
        expect(text).not.toContain("-1 of 2");
        expect(text).not.toContain("1.5 of 2");
        expect(text).not.toContain("1 of 2");
        expect(text).not.toContain("3 of 2");
        expect(text).not.toContain("3 of 3");
        expect(text).not.toContain("4 of 4");
        expect(text).not.toContain("No saved answers yet");
        expect(container.querySelector('[data-testid="label-summary-back-button"]')).not.toBeNull();
      } finally {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      }
    }

    // Reopening a completed 2/2 set via View summary rejects 0/2, 1/2, 3/4, and 4/4, accepts raw 4/2 as "2 of 2".
    for (const reopenCase of [
      { total_items: 2, done_count: 0, expectOk: false },
      { total_items: 2, done_count: 1, expectOk: false },
      { total_items: 4, done_count: 3, expectOk: false },
      { total_items: 4, done_count: 4, expectOk: false },
      { total_items: 4, done_count: 2, expectOk: true },
    ]) {
      global.fetch = jest.fn(async (input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({
            grader: "user:owner-1",
            batches: [
              {
                batch_id: INVENTED_BATCH_ID,
                title: "Practice Drafts",
                short_label: "Practice",
                surface: "label_game_cards",
                question_kind: "keep_fix_drop",
                total_items: 2,
                completed_count: 2,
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
            total_items: 2,
            already_completed: 2,
            choices: CHOICES,
            examples: [],
            items: [],
          });
        }
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Practice Drafts",
          total_items: reopenCase.total_items,
          done_count: reopenCase.done_count,
          answer_counts: { keep: reopenCase.done_count },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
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
        const pastBtn = Array.from(container.querySelectorAll("button")).find((b) =>
          b.textContent?.includes("View summary"),
        ) as HTMLButtonElement | undefined;
        expect(pastBtn).toBeDefined();
        await act(async () => {
          pastBtn!.click();
        });
        await flushEffects(4);
        const text = container.textContent || "";
        if (reopenCase.expectOk) {
          expect(text).toContain("Finished");
          expect(text).toContain("2 of 2 cards finished");
          expect(text).not.toContain("Could not verify these totals");
        } else {
          expect(text).toContain("Totals unverified");
          expect(text).toContain("Could not verify set totals.");
          expect(text).toContain("Could not verify these totals");
          expect(text).not.toContain("Finished");
          expect(text).not.toContain("All saved");
          expect(text).not.toContain("Saved.");
        }
      } finally {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      }
    }
  });

  test("Pending summary GET never shows Finished, All saved, or Saved. for active or reopened sets", async () => {
    const items = makeItems();
    for (const mode of ["active", "reopen"] as const) {
      let resolveSummary!: (res: Response) => void;
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({
            grader: "user:owner-1",
            batches: [
              {
                batch_id: INVENTED_BATCH_ID,
                title: "Practice Drafts",
                short_label: "Practice",
                surface: "label_game_cards",
                question_kind: "keep_fix_drop",
                total_items: 2,
                completed_count: mode === "reopen" ? 2 : 0,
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
            total_items: 2,
            already_completed: mode === "reopen" ? 2 : 0,
            choices: CHOICES,
            examples: [],
            items: mode === "reopen" ? [] : items,
          });
        }
        if (url.includes("/api/admin/ranking/label/answers")) {
          const body = JSON.parse(String(init?.body || "{}"));
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "user:owner-1",
            expert: true,
          });
        }
        if (url.includes("/api/admin/ranking/label/summary")) {
          return new Promise<Response>((resolve) => {
            resolveSummary = resolve;
          });
        }
        return jsonRes({});
      }) as typeof fetch;

      const container = document.createElement("div");
      document.body.appendChild(container);
      const root = createRoot(container);
      try {
        await act(async () => {
          root.render(<UnifiedLabelPage />);
        });
        await flushEffects();
        if (mode === "active") {
          await openFirstCard(container);
          await act(async () => {
            findChoiceButton(container, "Keep").click();
          });
          await flushEffects();
          await act(async () => {
            findChoiceButton(container, "Keep").click();
          });
          await flushEffects(3);
        } else {
          const viewBtn = Array.from(container.querySelectorAll("button")).find((b) =>
            b.textContent?.includes("View summary"),
          ) as HTMLButtonElement | undefined;
          expect(viewBtn).toBeDefined();
          await act(async () => {
            viewBtn!.click();
          });
          await flushEffects(3);
        }
        const pendingText = container.textContent || "";
        expect(pendingText).toContain("Checking totals");
        expect(pendingText).toContain(
          mode === "active" ? "Answers saved. Checking totals…" : "Checking set totals…",
        );
        expect(pendingText).not.toContain("Finished");
        expect(pendingText).not.toContain("All saved");
        expect(pendingText).not.toContain("Saved.");

        await act(async () => {
          resolveSummary(
            jsonRes({
              batch_id: INVENTED_BATCH_ID,
              surface: "label_game_cards",
              grader: "user:owner-1",
              grader_expert: true,
              title: "Practice Drafts",
              total_items: 2,
              done_count: 2,
              answer_counts: { keep: 2 },
              check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
            }),
          );
        });
        await flushEffects(4);
        const doneText = container.textContent || "";
        expect(doneText).toContain("Finished");
        expect(doneText).toContain("2 of 2 cards finished");
        expect(doneText).toContain("Saved.");
      } finally {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      }
    }
  });

  test("Non-boolean check_feedback.is_check values do not lock the card", async () => {
    const items = makeItems();
    for (const nonBool of ["false", 1, {}]) {
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({
            grader: "user:owner-1",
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
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "user:owner-1",
            expert: true,
            check_feedback: { is_check: nonBool, caught: true, line: "Should not lock." },
          });
        }
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Practice Drafts",
          total_items: items.length,
          done_count: items.length,
          answer_counts: { keep: 2 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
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
        await act(async () => {
          findChoiceButton(container, "Keep").click();
        });
        await flushEffects();
        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-locked-check-banner"]')).toBeNull();
        expect(findChoiceButton(container, "Drop").disabled).toBe(false);
      } finally {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      }
    }
  });

  test("Held Next set detail keeps verified summary intact, disables double-click, handles 500 cleanly, and discards reply after Back to Labeling", async () => {
    const items = makeItems();
    const secondBatchId = "label-triage-invented-next-16314";
    for (const outcome of ["exit", "fail500"] as const) {
      let resolveSecondDetail!: (res: Response) => void;
      global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/ranking/label/batches")) {
          return jsonRes({
            grader: "user:owner-1",
            batches: [
              {
                batch_id: INVENTED_BATCH_ID,
                title: "Practice Claim",
                short_label: "Claim",
                surface: "label_game_cards",
                question_kind: "keep_fix_drop",
                total_items: 1,
                completed_count: 0,
                example_count: 0,
              },
              {
                batch_id: secondBatchId,
                title: "Practice Triage",
                short_label: "Triage",
                surface: "label_triage",
                question_kind: "keep_fix_drop",
                total_items: 1,
                completed_count: 0,
                example_count: 0,
              },
            ],
          });
        }
        if (url.includes(`/api/admin/ranking/label/batch/${INVENTED_BATCH_ID}`)) {
          return jsonRes({
            batch_id: INVENTED_BATCH_ID,
            title: "Practice Claim",
            intro: "Grade this claim.",
            surface: "label_game_cards",
            question_kind: "keep_fix_drop",
            total_items: 1,
            already_completed: 0,
            choices: CHOICES,
            examples: [],
            items: [items[0]],
          });
        }
        if (url.includes(`/api/admin/ranking/label/batch/${secondBatchId}`)) {
          return new Promise<Response>((resolve) => {
            resolveSecondDetail = resolve;
          });
        }
        if (url.includes("/api/admin/ranking/label/answers")) {
          const body = JSON.parse(String(init?.body || "{}"));
          return jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "user:owner-1",
            expert: true,
          });
        }
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          surface: "label_game_cards",
          grader: "user:owner-1",
          grader_expert: true,
          title: "Practice Claim",
          total_items: 1,
          done_count: 1,
          answer_counts: { keep: 1 },
          check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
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
        await act(async () => {
          findChoiceButton(container, "Keep").click();
        });
        await flushEffects(4);
        expect(container.textContent).toContain("1 of 1 cards finished");
        expect(container.querySelector('[data-testid="label-summary-back-button"]')).not.toBeNull();

        const nextBtn = container.querySelector('[data-testid="label-summary-next-waiting"]') as HTMLButtonElement;
        expect(nextBtn).not.toBeNull();
        await act(async () => {
          nextBtn.click();
        });
        await flushEffects(2);

        // While second detail GET is held: verified summary stays intact, Back stays visible, Next set is disabled.
        const heldText = container.textContent || "";
        expect(heldText).toContain("1 of 1 cards finished");
        expect(heldText).not.toContain("Waiting for the set summary.");
        expect(container.querySelector('[data-testid="label-summary-back-button"]')).not.toBeNull();
        const heldNextBtn = container.querySelector('[data-testid="label-summary-next-waiting"]') as HTMLButtonElement;
        expect(heldNextBtn.disabled).toBe(true);
        expect(heldNextBtn.textContent).toContain("Opening next set");

        if (outcome === "exit") {
          const backToInbox = Array.from(container.querySelectorAll("button")).find((b) =>
            b.textContent?.includes("Back to Labeling"),
          ) as HTMLButtonElement;
          await act(async () => {
            backToInbox.click();
          });
          await flushEffects(3);
          await act(async () => {
            resolveSecondDetail(
              jsonRes({
                batch_id: secondBatchId,
                title: "Practice Triage",
                intro: "Grade this triage card.",
                surface: "label_triage",
                question_kind: "keep_fix_drop",
                total_items: 1,
                already_completed: 0,
                choices: CHOICES,
                examples: [],
                items: [items[1]],
              }),
            );
          });
          await flushEffects(4);
          // Late detail reply must NOT pull the grader out of the inbox.
          expect(container.textContent).not.toContain("Orchard Festival Attendance");
          expect(container.textContent).toContain("Start cards");
        } else {
          await act(async () => {
            resolveSecondDetail(jsonRes({ detail: "boom" }, 500));
          });
          await flushEffects(4);
          // Detail 500 keeps prior verified summary + Back and avoids blaming totals verification.
          const errText = container.textContent || "";
          expect(errText).toContain("1 of 1 cards finished");
          expect(container.querySelector('[data-testid="label-summary-back-button"]')).not.toBeNull();
          expect(errText).toContain("Admin API error 500");
          expect(errText).not.toContain("Could not verify these totals");
        }
      } finally {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      }
    }
  });

  test("Back during held Next set cancels stale detail and isolates revision POST from set 2", async () => {
    const items = makeItems();
    const secondBatchId = "label-triage-invented-iso-16314";
    let resolveSecondDetail!: (res: Response) => void;
    let resolveRevisionPost!: (res: Response) => void;
    let holdRevision = false;
    const submitted: Array<{ batch_id: string; item_key: string; note: string | null; revise?: boolean }> = [];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "user:owner-1",
          batches: [
            {
              batch_id: INVENTED_BATCH_ID,
              title: "Practice Claim",
              short_label: "Claim",
              surface: "label_game_cards",
              question_kind: "keep_fix_drop",
              total_items: 1,
              completed_count: 0,
              example_count: 0,
            },
            {
              batch_id: secondBatchId,
              title: "Practice Triage",
              short_label: "Triage",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              total_items: 2,
              completed_count: 0,
              example_count: 0,
            },
          ],
        });
      }
      if (url.includes(`/api/admin/ranking/label/batch/${INVENTED_BATCH_ID}`)) {
        return jsonRes({
          batch_id: INVENTED_BATCH_ID,
          title: "Practice Claim",
          intro: "Grade this claim.",
          surface: "label_game_cards",
          question_kind: "keep_fix_drop",
          total_items: 1,
          already_completed: 0,
          choices: CHOICES,
          examples: [],
          items: [items[0]],
        });
      }
      if (url.includes(`/api/admin/ranking/label/batch/${secondBatchId}`)) {
        return new Promise<Response>((resolve) => {
          resolveSecondDetail = resolve;
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submitted.push({
          batch_id: body.batch_id,
          item_key: body.item_key,
          note: body.note ?? null,
          revise: body.revise,
        });
        if (holdRevision) {
          return new Promise<Response>((resolve) => {
            resolveRevisionPost = resolve;
          });
        }
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: body.batch_id === secondBatchId ? "label_triage" : "label_game_cards",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          note: body.note ?? null,
          grader: "user:owner-1",
          expert: true,
        });
      }
      return jsonRes({
        batch_id: INVENTED_BATCH_ID,
        surface: "label_game_cards",
        grader: "user:owner-1",
        grader_expert: true,
        title: "Practice Claim",
        total_items: 1,
        done_count: 1,
        answer_counts: { keep: 1 },
        check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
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
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects(4);
      expect(container.textContent).toContain("1 of 1 cards finished");

      // Click Next set and hold its detail GET.
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-next-waiting"]') as HTMLButtonElement).click();
      });
      await flushEffects(2);

      // Step back to set 1's last card, add a note, and submit a revision (held).
      await act(async () => {
        (container.querySelector('[data-testid="label-summary-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects(2);
      await act(async () => {
        (container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement).click();
      });
      await flushEffects(2);
      const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
      await act(async () => {
        setInputValue(noteInput, "Set 1 note only");
      });
      holdRevision = true;
      await act(async () => {
        findChoiceButton(container, "Drop").click();
      });
      await flushEffects(2);

      // Release stale Next set detail FIRST: must be discarded cleanly!
      await act(async () => {
        resolveSecondDetail(
          jsonRes({
            batch_id: secondBatchId,
            title: "Practice Triage",
            intro: "Grade triage cards.",
            surface: "label_triage",
            question_kind: "keep_fix_drop",
            total_items: 2,
            already_completed: 0,
            choices: CHOICES,
            examples: [],
            items,
          }),
        );
      });
      await flushEffects(4);
      expect(container.textContent).toContain("Harbor Ferries On-Time Share");
      expect(container.textContent).not.toContain("Orchard Festival Attendance");

      // Release set 1 revision POST: completes set 1 cleanly without leaking note or skipping set 2 card 1.
      await act(async () => {
        resolveRevisionPost(
          jsonRes({
            status: "ok",
            batch_id: INVENTED_BATCH_ID,
            surface: "label_game_cards",
            item_key: "inv-card-1",
            position: 1,
            answer: "drop",
            note: "Set 1 note only",
            grader: "user:owner-1",
            expert: true,
          }),
        );
      });
      await flushEffects(4);
      expect(container.textContent).toContain("1 of 1 cards finished");
      expect(submitted[1]).toMatchObject({
        batch_id: INVENTED_BATCH_ID,
        item_key: "inv-card-1",
        note: "Set 1 note only",
        revise: true,
      });
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});

describe("#16314 Web Back unconfirmed revision stays visible across Next and Back", () => {
  const BATCH_3 = "label-drafts-invented-unconfirmed-16314";

  function makeThreeItems() {
    return [
      ...makeItems(),
      {
        position: 3,
        item_key: "inv-card-3",
        kind: "keep_fix_drop",
        prompt: "Keep, fix, dull, or drop this card?",
        card: {
          kind: "keep_fix_drop",
          headline: "Canal Bridge Opening Date",
          title: "Will the canal bridge open before September?",
          eyebrow: "Practice Card 3",
          what_to_check: ["Is the question clear and worth guessing?"],
        },
      },
    ];
  }

  function installScenarioFetch(
    onAnswer: (
      body: { item_key: string; position: number; answer: string; note: string | null; revise?: boolean },
      attempt: number,
    ) => Promise<Response>,
  ) {
    const items = makeThreeItems();
    const calls: Array<{ item_key: string; position: number; answer: string; note: string | null; revise?: boolean }> = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "user:grader-a",
          batches: [
            {
              batch_id: BATCH_3,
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
      if (url.includes(`/api/admin/ranking/label/batch/${BATCH_3}`)) {
        return jsonRes({
          batch_id: BATCH_3,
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
        calls.push({
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          note: body.note ?? null,
          revise: body.revise,
        });
        return onAnswer(body, calls.length);
      }
      if (url.includes("/api/admin/ranking/label/summary")) {
        return jsonRes({
          batch_id: BATCH_3,
          surface: "label_game_cards",
          grader: "user:grader-a",
          grader_expert: true,
          title: "Practice Drafts",
          total_items: items.length,
          done_count: items.length,
          answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 2 },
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
    return calls;
  }

  function okAnswer(body: { item_key: string; position: number; answer: string }) {
    return jsonRes({
      status: "ok",
      batch_id: BATCH_3,
      surface: "label_game_cards",
      item_key: body.item_key,
      position: body.position,
      answer: body.answer,
      grader: "user:grader-a",
      expert: true,
    });
  }

  async function mountAndOpen() {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(<UnifiedLabelPage />);
    });
    await flushEffects();
    await openFirstCard(container);
    return {
      container,
      unmount: async () => {
        await act(async () => {
          root.unmount();
        });
        container.remove();
      },
    };
  }

  function pressKey(key: string) {
    window.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  }

  function expectNoChoiceMarkedCurrent(container: HTMLElement) {
    for (const choice of CHOICES) {
      const btn = findChoiceButton(container, choice.label);
      expect(btn.getAttribute("aria-pressed")).toBe("false");
      expect(btn.textContent).not.toContain("Current");
    }
  }

  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
    mockAuthState = {
      secret: "tok-grader-a",
      mode: "account" as const,
      email: "grader-a@example.com",
      displayName: "Morgan",
      accessLevel: "owner" as const,
      clearSecret: jest.fn(),
    };
  });

  test.each([
    { mode: "click" as const, failure: "lost-reply" as const },
    { mode: "keys" as const, failure: "lost-reply" as const },
    { mode: "click" as const, failure: "interrupted-body" as const },
    { mode: "keys" as const, failure: "interrupted-body" as const },
    { mode: "click" as const, failure: "truncated-body" as const },
  ])(
    "keeps revision visibly unconfirmed across Next and Back after $failure via $mode, then confirms on retry",
    async ({ mode, failure }) => {
      // Simulate server committing the revision even when the reply is lost/interrupted.
      const serverState: Record<string, string> = {};
      const calls = installScenarioFetch(async (body, attempt) => {
        if (attempt === 2) {
          serverState[body.item_key] = body.answer;
          if (failure === "lost-reply") {
            throw new TypeError("Failed to fetch");
          }
          if (failure === "interrupted-body") {
            return {
              ok: true,
              status: 200,
              headers: new Headers({ "content-type": "application/json" }),
              json: async () => {
                throw new Error("Body stream interrupted");
              },
              text: async () => "",
            } as unknown as Response;
          }
          return {
            ok: true,
            status: 200,
            headers: new Headers({ "content-type": "application/json" }),
            json: async () => null,
            text: async () => "",
          } as unknown as Response;
        }
        serverState[body.item_key] = body.answer;
        return okAnswer(body);
      });

      const { container, unmount } = await mountAndOpen();
      try {
        // Save card 1 as Great (key "1" or click)
        await act(async () => {
          if (mode === "keys") pressKey("1");
          else findChoiceButton(container, "Great").click();
        });
        await flushEffects();
        expect(container.textContent).toContain("Orchard Festival Attendance");
        expect(serverState["inv-card-1"]).toBe("great");

        // Go Back to card 1 (key "z" or Back button)
        await act(async () => {
          if (mode === "keys") pressKey("z");
          else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(findChoiceButton(container, "Great").textContent).toContain("Current");

        // Attempt revision to Drop (key "5" or click); server commits but reply fails/breaks
        await act(async () => {
          if (mode === "keys") pressKey("5");
          else findChoiceButton(container, "Drop").click();
        });
        await flushEffects();
        expect(serverState["inv-card-1"]).toBe("drop");
        expect(container.textContent).toContain("Harbor Ferries On-Time Share");
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
        expectNoChoiceMarkedCurrent(container);

        // Navigate Next to card 2, then Back to card 1: unconfirmed warning MUST persist
        await act(async () => {
          (container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.textContent).toContain("Orchard Festival Attendance");

        await act(async () => {
          if (mode === "keys") pressKey("Backspace");
          else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.textContent).toContain("Harbor Ferries On-Time Share");
        const banner = container.querySelector('[data-testid="label-unconfirmed-revision-banner"]');
        expect(banner).not.toBeNull();
        expect(banner?.textContent).toContain("Drop");
        expect(banner?.textContent).toContain("unconfirmed");
        expect(container.querySelector('[data-testid="label-revising-banner"]')).toBeNull();
        expectNoChoiceMarkedCurrent(container);

        // Retry Drop and receive confirmed ok reply -> warning clears, Drop becomes Current on Back
        await act(async () => {
          if (mode === "keys") pressKey("5");
          else findChoiceButton(container, "Drop").click();
        });
        await flushEffects();
        expect(container.textContent).toContain("Orchard Festival Attendance");
        expect(calls[2]).toMatchObject({ item_key: "inv-card-1", answer: "drop", revise: true });

        await act(async () => {
          if (mode === "keys") pressKey("z");
          else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
        expect(container.querySelector('[data-testid="label-revising-banner"]')?.textContent).toContain("Drop");
        const dropBtn = findChoiceButton(container, "Drop");
        expect(dropBtn.getAttribute("aria-pressed")).toBe("true");
        expect(dropBtn.textContent).toContain("Current");
      } finally {
        await unmount();
      }
    },
  );

  test.each([400, 422])(
    "definite refusal before save (HTTP %i) preserves the earlier confirmed Current answer",
    async (status) => {
      installScenarioFetch(async (body, attempt) => {
        if (attempt === 2) {
          return jsonRes({ detail: "Invalid revision" }, status);
        }
        return okAnswer(body);
      });

      const { container, unmount } = await mountAndOpen();
      try {
        await act(async () => {
          findChoiceButton(container, "Great").click();
        });
        await flushEffects();
        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();

        // Revision fails with definite 4xx refusal before save
        await act(async () => {
          findChoiceButton(container, "Drop").click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
        expect(findChoiceButton(container, "Great").textContent).toContain("Current");

        // Navigating Next and Back still shows the confirmed Great answer
        await act(async () => {
          (container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
        expect(container.querySelector('[data-testid="label-revising-banner"]')?.textContent).toContain("Great");
        expect(findChoiceButton(container, "Great").getAttribute("aria-pressed")).toBe("true");
        expect(findChoiceButton(container, "Great").textContent).toContain("Current");
      } finally {
        await unmount();
      }
    },
  );

  test.each([
    { status: 500, mode: "click" as const, committed: true },
    { status: 500, mode: "keys" as const, committed: false },
    { status: 502, mode: "click" as const, committed: true },
    { status: 502, mode: "keys" as const, committed: true },
  ])(
    "ambiguous HTTP $status (committed=$committed) via $mode marks revision unconfirmed across Next and Back",
    async ({ status, mode, committed }) => {
      const realSetTimeout = globalThis.setTimeout;
      jest.spyOn(globalThis, "setTimeout").mockImplementation(((fn: TimerHandler) => {
        if (typeof fn === "function") fn();
        return 0 as unknown as ReturnType<typeof setTimeout>;
      }) as unknown as typeof setTimeout);
      const serverState: Record<string, string> = {};
      let failRevision = false;
      try {
        installScenarioFetch(async (body) => {
          if (failRevision) {
            if (committed) serverState[body.item_key] = body.answer;
            return jsonRes({ detail: "Server or gateway fault" }, status);
          }
          serverState[body.item_key] = body.answer;
          return okAnswer(body);
        });

        const { container, unmount } = await mountAndOpen();
        try {
          await act(async () => {
            if (mode === "keys") pressKey("1");
            else findChoiceButton(container, "Great").click();
          });
          await flushEffects();
          await act(async () => {
            if (mode === "keys") pressKey("z");
            else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
          });
          await flushEffects();

          // Revise to Drop -> ambiguous 500/502 (both before and after commit look identical to browser)
          failRevision = true;
          await act(async () => {
            if (mode === "keys") pressKey("5");
            else findChoiceButton(container, "Drop").click();
          });
          await flushEffects(12);
          expect(serverState["inv-card-1"]).toBe(committed ? "drop" : "great");
          expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
          expectNoChoiceMarkedCurrent(container);

          // Navigate Next and Back -> unconfirmed warning persists and old choice stays unmarked
          await act(async () => {
            (container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement).click();
          });
          await flushEffects();
          await act(async () => {
            if (mode === "keys") pressKey("Backspace");
            else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
          });
          await flushEffects();
          expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')?.textContent).toContain("Drop");
          expect(container.querySelector('[data-testid="label-revising-banner"]')).toBeNull();
          expectNoChoiceMarkedCurrent(container);

          // Retry succeeds -> clears uncertainty and marks Drop as Current
          failRevision = false;
          await act(async () => {
            if (mode === "keys") pressKey("5");
            else findChoiceButton(container, "Drop").click();
          });
          await flushEffects();
          await act(async () => {
            if (mode === "keys") pressKey("z");
            else (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
          });
          await flushEffects();
          expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
          expect(findChoiceButton(container, "Drop").getAttribute("aria-pressed")).toBe("true");
          expect(findChoiceButton(container, "Drop").textContent).toContain("Current");
        } finally {
          await unmount();
        }
      } finally {
        globalThis.setTimeout = realSetTimeout;
      }
    },
  );

  test.each([
    { initialNote: "", editedNote: "New review note", expectedRetryNote: "New review note" },
    { initialNote: "Old note", editedNote: "Updated note", expectedRetryNote: "Updated note" },
    { initialNote: "Old note", editedNote: "", expectedRetryNote: null },
  ])(
    "retains attempted optional note ($initialNote -> $editedNote) across Next and Back and sends it on retry",
    async ({ initialNote, editedNote, expectedRetryNote }) => {
      const calls = installScenarioFetch(async (body, attempt) => {
        if (attempt === 2) throw new TypeError("Failed to fetch");
        return okAnswer(body);
      });

      const { container, unmount } = await mountAndOpen();
      try {
        if (initialNote) {
          await act(async () => {
            (container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement).click();
          });
          await flushEffects(2);
          await act(async () => {
            setInputValue(container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement, initialNote);
          });
        }
        await act(async () => {
          findChoiceButton(container, "Great").click();
        });
        await flushEffects();
        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();

        // Open note if empty, then apply editedNote (including deliberate clearing to "")
        if (!initialNote) {
          await act(async () => {
            (container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement).click();
          });
          await flushEffects(2);
        }
        await act(async () => {
          setInputValue(container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement, editedNote);
        });
        await act(async () => {
          findChoiceButton(container, "Drop").click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();

        // Navigate Next and Back -> unconfirmed draft note must come back verbatim
        await act(async () => {
          (container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
        const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement | null;
        if (editedNote) {
          expect(noteInput).not.toBeNull();
          expect(noteInput!.value).toBe(editedNote);
        } else {
          expect(noteInput === null || noteInput.value === "").toBe(true);
        }

        // Retry sends the exact attempted note (never reverting to empty or old note)
        await act(async () => {
          findChoiceButton(container, "Drop").click();
        });
        await flushEffects();
        expect(calls[2]).toMatchObject({
          item_key: "inv-card-1",
          answer: "drop",
          note: expectedRetryNote,
          revise: true,
        });

        await act(async () => {
          (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
        });
        await flushEffects();
        expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
        expect(findChoiceButton(container, "Drop").textContent).toContain("Current");
      } finally {
        await unmount();
      }
    },
  );

  test("retains Fix text and reason tag across Next and Back after lost reply and sends both on retry", async () => {
    const calls = installScenarioFetch(async (body, attempt) => {
      if (attempt === 2) throw new TypeError("Failed to fetch");
      return okAnswer(body);
    });

    const { container, unmount } = await mountAndOpen();
    try {
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();

      // Open Fix panel, type Fix text, tap first Fix reason chip -> lost reply
      await act(async () => {
        findChoiceButton(container, "Fix").click();
      });
      await flushEffects(2);
      const fixInput = container.querySelector('input[aria-label="What should change? A few words is enough."]') as HTMLInputElement;
      expect(fixInput).not.toBeNull();
      await act(async () => {
        setInputValue(fixInput, "Clarify dates");
      });
      const firstReasonBtn = container.querySelector('[data-testid="label-fix-reasons"] button') as HTMLButtonElement;
      expect(firstReasonBtn).not.toBeNull();
      await act(async () => {
        firstReasonBtn.click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
      const firstAttemptNote = calls[1].note;
      expect(firstAttemptNote).toContain("Clarify dates");
      expect(firstAttemptNote).toContain("[");

      // Exit Fix panel, step Next, step Back -> banner persists; reopen Fix panel -> text & tag restored
      await act(async () => {
        const fixBackBtn = Array.from(container.querySelectorAll("button")).find(
          (b) => b.textContent?.trim() === "Back",
        ) as HTMLButtonElement | undefined;
        expect(fixBackBtn).toBeDefined();
        fixBackBtn!.click();
      });
      await flushEffects(2);
      await act(async () => {
        (container.querySelector('[data-testid="label-forward-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')?.textContent).toContain("Fix");
      expectNoChoiceMarkedCurrent(container);

      await act(async () => {
        findChoiceButton(container, "Fix").click();
      });
      await flushEffects(2);
      const restoredFixInput = container.querySelector('input[aria-label="What should change? A few words is enough."]') as HTMLInputElement;
      expect(restoredFixInput.value).toBe("Clarify dates");

      // Save Fix retry must send the exact same formatted note (tag + text) and clear uncertainty
      await act(async () => {
        findChoiceButton(container, "Save Fix").click();
      });
      await flushEffects();
      expect(calls[2]).toMatchObject({
        item_key: "inv-card-1",
        answer: "fix",
        note: firstAttemptNote,
        revise: true,
      });

      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
      expect(findChoiceButton(container, "Fix").textContent).toContain("Current");
    } finally {
      await unmount();
    }
  });

  test.each([422, 500])(
    "failed retry (HTTP %i) after a lost reply keeps the revision unconfirmed",
    async (retryStatus) => {
      const realSetTimeout = globalThis.setTimeout;
      jest.spyOn(globalThis, "setTimeout").mockImplementation(((fn: TimerHandler) => {
        if (typeof fn === "function") fn();
        return 0 as unknown as ReturnType<typeof setTimeout>;
      }) as unknown as typeof setTimeout);
      try {
        installScenarioFetch(async (body, attempt) => {
          if (attempt === 2) throw new TypeError("Failed to fetch");
          if (attempt >= 3) return jsonRes({ detail: "Still unavailable" }, retryStatus);
          return okAnswer(body);
        });

        const { container, unmount } = await mountAndOpen();
        try {
          await act(async () => {
            findChoiceButton(container, "Great").click();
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
          expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
          expectNoChoiceMarkedCurrent(container);

          // Retry fails with 422 or 500: must stay unconfirmed with no Current badge
          await act(async () => {
            findChoiceButton(container, "Drop").click();
          });
          await flushEffects(12);
          expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).not.toBeNull();
          expectNoChoiceMarkedCurrent(container);
        } finally {
          await unmount();
        }
      } finally {
        globalThis.setTimeout = realSetTimeout;
      }
    },
  );

  test("normal revision success updates Current cleanly with no unconfirmed banner", async () => {
    installScenarioFetch(async (body) => okAnswer(body));
    const { container, unmount } = await mountAndOpen();
    try {
      await act(async () => {
        findChoiceButton(container, "Keep").click();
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
      await act(async () => {
        (container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-unconfirmed-revision-banner"]')).toBeNull();
      expect(container.querySelector('[data-testid="label-revising-banner"]')?.textContent).toContain("Drop");
      expect(findChoiceButton(container, "Drop").textContent).toContain("Current");
    } finally {
      await unmount();
    }
  });

  test("distinguishes step-back Back, Fix-panel Back, and owner Back to inbox controls", async () => {
    installScenarioFetch(async (body) => okAnswer(body));
    const { container, unmount } = await mountAndOpen();
    try {
      const inboxBtn = container.querySelector('[data-testid="label-back-to-inbox-link"]') as HTMLButtonElement | null;
      expect(inboxBtn).not.toBeNull();
      expect(inboxBtn!.textContent?.trim()).toBe("Back to inbox");
      expect(inboxBtn!.disabled).toBe(false);

      // Card 1: step-back is disabled while Back to inbox is enabled.
      const stepBack1 = container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement;
      expect(stepBack1.disabled).toBe(true);

      // Answer card 1 to reach card 2, open Fix panel, and exit only the Fix panel via exact "Back".
      await act(async () => {
        findChoiceButton(container, "Keep").click();
      });
      await flushEffects();
      await act(async () => {
        findChoiceButton(container, "Fix").click();
      });
      await flushEffects(2);
      const exactBackBtn = Array.from(container.querySelectorAll("button")).find(
        (b) => b.textContent?.trim() === "Back",
      ) as HTMLButtonElement | undefined;
      expect(exactBackBtn).toBeDefined();
      expect(exactBackBtn).not.toBe(inboxBtn);
      await act(async () => {
        exactBackBtn!.click();
      });
      await flushEffects();
      // Still on card 2 after closing Fix panel.
      expect(container.textContent).toContain("Card 2 of 3");

      // Step-back returns to card 1 (not inbox).
      const stepBack2 = container.querySelector('[data-testid="label-back-button"]') as HTMLButtonElement;
      expect(stepBack2.disabled).toBe(false);
      await act(async () => {
        stepBack2.click();
      });
      await flushEffects();
      expect(container.textContent).toContain("Card 1 of 3");

      // Back to inbox exits to the inbox view.
      await act(async () => {
        (container.querySelector('[data-testid="label-back-to-inbox-link"]') as HTMLButtonElement).click();
      });
      await flushEffects();
      expect(container.querySelector('[data-testid="label-inbox-waiting"]')).not.toBeNull();
    } finally {
      await unmount();
    }
  });

  test.each(["network", 422, 503] as const)(
    "disables Back to inbox while answer save is in flight and surfaces %s failure for retry",
    async (failureKind) => {
      const realSetTimeout = globalThis.setTimeout;
      jest.spyOn(globalThis, "setTimeout").mockImplementation(((fn: TimerHandler) => {
        if (typeof fn === "function") fn();
        return 0 as unknown as ReturnType<typeof setTimeout>;
      }) as unknown as typeof setTimeout);
      try {
        let answerCalls = 0;
        let failAttempt = true;
        let batchRefreshes = 0;
        let settleFirst!: () => void;
        const firstHeld = new Promise<void>((res) => {
          settleFirst = res;
        });
        const items = [makeItems()[0]];
        global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
          const url = typeof input === "string" ? input : input.toString();
          if (url.includes("/api/admin/ranking/label/batches")) {
            batchRefreshes += 1;
            return jsonRes({
              grader: "user:owner-1",
              batches: [
                {
                  batch_id: INVENTED_BATCH_ID,
                  title: "Invented Save Guard Set",
                  short_label: "Save guard",
                  surface: "label_triage",
                  question_kind: "keep_fix_drop",
                  intro: "Grade this card.",
                  total_items: 1,
                  completed_count: 0,
                  example_count: 0,
                },
              ],
              inbox_order: [
                { id: INVENTED_BATCH_ID, place: 1, start_here: true, record_only: false, optional: false },
              ],
            });
          }
          if (url.includes(`/api/admin/ranking/label/batch/${INVENTED_BATCH_ID}`)) {
            return jsonRes({
              batch_id: INVENTED_BATCH_ID,
              title: "Invented Save Guard Set",
              short_label: "Save guard",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              intro: "Grade this card.",
              instructions: ["Tap one choice."],
              choices: CHOICES,
              total_items: 1,
              already_completed: 0,
              examples: [],
              items,
              daily_streak: 0,
            });
          }
          if (url.includes("/api/admin/ranking/label/answers")) {
            const body = JSON.parse(String(init?.body ?? "{}"));
            answerCalls += 1;
            if (answerCalls === 1) {
              await firstHeld;
            }
            if (failAttempt) {
              if (failureKind === "network") throw new TypeError("Failed to fetch");
              return { ok: false, status: failureKind, text: async () => "" } as unknown as Response;
            }
            return jsonRes({
              status: "ok",
              batch_id: INVENTED_BATCH_ID,
              surface: "label_triage",
              item_key: body.item_key,
              position: body.position,
              answer: body.answer,
              grader: "user:owner-1",
              expert: true,
            });
          }
          if (url.includes("/api/admin/ranking/label/summary")) {
            return jsonRes({
              batch_id: INVENTED_BATCH_ID,
              title: "Invented Save Guard Set",
              grader: "user:owner-1",
              grader_expert: true,
              surface: "label_triage",
              total_items: 1,
              done_count: 1,
              answer_counts: { great: 0, keep: 1, fix: 0, dull: 0, drop: 0 },
              check_performance: { planted_seen: 0, planted_caught: 0, known_clean_seen: 0, known_clean_right: 0 },
            });
          }
          return jsonRes({ batches: [], total: 0, graded: 0, held: 0 });
        }) as typeof fetch;

        const { container, unmount } = await mountAndOpen();
        try {
          const refreshesBeforeSave = batchRefreshes;
          await act(async () => {
            findChoiceButton(container, "Keep").click();
          });
          await flushEffects(2);

          // While save is held open, Back to inbox must be disabled and busy.
          const exitBtn = container.querySelector('[data-testid="label-back-to-inbox-link"]') as HTMLButtonElement;
          expect(exitBtn).not.toBeNull();
          expect(exitBtn.disabled).toBe(true);
          expect(exitBtn.getAttribute("aria-busy")).toBe("true");
          await act(async () => {
            exitBtn.click();
          });
          await flushEffects(2);
          expect(batchRefreshes).toBe(refreshesBeforeSave);
          expect(container.textContent).toContain("Card 1 of 1");

          // Settle held save with failure -> error stays visible on card, Back to inbox re-enables.
          await act(async () => {
            settleFirst();
          });
          await flushEffects(12);
          expect(container.textContent).toContain("Card 1 of 1");
          const errorEl = container.querySelector("p.text-accent-danger");
          expect(errorEl).not.toBeNull();
          expect(errorEl!.textContent).toMatch(/could not save|failed to fetch/i);
          expect((container.querySelector('[data-testid="label-back-to-inbox-link"]') as HTMLButtonElement).disabled).toBe(false);

          // Retrying by tapping the choice again succeeds.
          failAttempt = false;
          await act(async () => {
            findChoiceButton(container, "Keep").click();
          });
          await flushEffects(6);
          expect(container.querySelector("p.text-accent-danger")).toBeNull();
          expect(container.textContent).toContain("Back to Labeling");
        } finally {
          await unmount();
        }
      } finally {
        globalThis.setTimeout = realSetTimeout;
      }
    },
  );
});
