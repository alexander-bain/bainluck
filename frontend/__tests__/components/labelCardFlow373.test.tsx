/**
 * @jest-environment jsdom
 */

import fs from "node:fs";
import path from "node:path";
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
  secret: "tok-maya",
  mode: "account",
  email: "maya@example.com",
  displayName: "Maya",
  accessLevel: "labeler",
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => mockAuthState,
}));

import UnifiedLabelPage from "@/app/grade/label/page";

async function flushEffects() {
  for (let i = 0; i < 6; i += 1) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

describe("Call 371 items 3-4 & Call 373 items 1, 3: guide, 2x2 server choices, ordered finish", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
    localStorage.clear();
    mockAuthState = {
      secret: "tok-maya",
      mode: "account",
      email: "maya@example.com",
      displayName: "Maya",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
  });

  afterEach(() => {
    global.fetch = originalFetch;
    jest.restoreAllMocks();
  });

  test("source has no hardcoded button copy and removes legacy pool save wording", () => {
    const src = fs.readFileSync(
      path.resolve(__dirname, "../../app/grade/label/page.tsx"),
      "utf8",
    );
    expect(src).not.toContain("Saved under owner / gold answers.");
    expect(src).not.toContain("Saved in the separate helper pool (never mixed into owner gold).");
    expect(src).not.toContain("Nothing wrong with it, but not interesting.");
    expect(src).not.toContain("Wrong or broken. Not worth fixing.");
    expect(src).toContain('CHOICE_KEY_HINTS = ["1", "2", "3", "4", "5"]');
    expect(src).toContain("grid grid-cols-2 gap-2");
  });

  test("4 server-sent choices render 2x2, guide opens once per person and reopens from How to answer, and summary renders in strict order", async () => {
    const submittedAnswers: Array<{ batch_id: string; answer: string; note: string | null }> = [];

    const batchesPayload = {
      grader: "Maya",
      daily_streak: 2,
      flagged_resolved_message: "1 card you flagged was fixed.",
      batches: [
        {
          batch_id: "label-rodeo-v1",
          surface: "label_rodeo",
          question_kind: "keep_fix_drop",
          title: "Rodeo Card Quality",
          short_label: "Rate today's deck",
          intro: "Is this card strong enough to deal in the Rodeo?",
          used_for: "Decides which cards reach tomorrow's Rodeo deck.",
          example_count: 0,
          total_items: 2,
          completed_count: 0,
        },
        {
          batch_id: "label-next-v1",
          surface: "label_claim",
          question_kind: "claim_truth",
          title: "Next Waiting Set",
          short_label: "True, false, or can't tell",
          intro: "Check whether the headline claim matches the market.",
          used_for: "",
          example_count: 0,
          total_items: 1,
          completed_count: 0,
        },
      ],
    };

    const fourChoices = [
      { value: "alpha_opt", label: "Choice One", hint: "First server line." },
      { value: "beta_opt", label: "Choice Two", hint: "Second server line." },
      { value: "gamma_opt", label: "Choice Three", hint: "Third server line." },
      { value: "delta_opt", label: "Choice Four", hint: "Fourth server line." },
    ];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return { ok: true, status: 200, json: async () => batchesPayload } as Response;
      }
      if (url.includes("/api/admin/ranking/label/batch/label-rodeo-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-rodeo-v1",
            surface: "label_rodeo",
            question_kind: "keep_fix_drop",
            title: "Rodeo Card Quality",
            short_label: "Rate today's deck",
            intro: "Is this card strong enough to deal in the Rodeo?",
            used_for: "Decides which cards reach tomorrow's Rodeo deck.",
            instructions: ["Check whether facts and wording make sense."],
            choices: fourChoices,
            examples: [],
            total_items: 2,
            already_completed: 0,
            check_score: { checks_correct: 1, checks_total: 1, accuracy_pct: 100 },
            daily_streak: 2,
            flagged_resolved_message: "1 card you flagged was fixed.",
            items: [
              {
                item_key: "r-1",
                position: 1,
                kind: "keep_fix_drop",
                prompt: "Rate this Rodeo card",
                card: {
                  title: "Harbor Owls clinch a top seed?",
                  headline: "Harbor Owls hold 61% odds.",
                  category: "Basketball",
                  date_line: "Jan 18, 2025",
                  layout: "binary",
                  preview_rows: [
                    { label: "Yes", percent: 61 },
                    { label: "No", percent: 39 },
                  ],
                  outcomes: ["Yes", "No"],
                  what_to_check: ["Check clarity and odds."],
                },
              },
              {
                item_key: "r-2",
                position: 2,
                kind: "keep_fix_drop",
                prompt: "Rate this Rodeo card",
                card: {
                  title: "Pinewood Hawks sweep home stand?",
                  headline: "Pinewood Hawks sit at 44%.",
                  category: "Basketball",
                  date_line: "Jan 19, 2025",
                  layout: "binary",
                  preview_rows: [
                    { label: "Yes", percent: 44 },
                    { label: "No", percent: 56 },
                  ],
                  outcomes: ["Yes", "No"],
                  what_to_check: ["Check clarity and odds."],
                },
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/batch/label-next-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-next-v1",
            surface: "label_claim",
            question_kind: "claim_truth",
            title: "Next Waiting Set",
            short_label: "True, false, or can't tell",
            intro: "Check whether the headline claim matches the market.",
            used_for: "",
            instructions: [],
            choices: [
              { value: "true", label: "True", hint: "Supported." },
              { value: "false", label: "False", hint: "Contradicted." },
              { value: "cant_tell", label: "Can't tell", hint: "Not clear." },
            ],
            examples: [],
            total_items: 1,
            already_completed: 0,
            items: [
              {
                item_key: "n-1",
                position: 1,
                kind: "claim_truth",
                prompt: "Check claim",
                card: {
                  market_id: 999,
                  title: "River Cities Cup winner?",
                  category: "Soccer",
                  date_line: "Feb 2, 2025",
                  outcomes: ["Yes", "No"],
                  rules_note: "Tournament winner.",
                  claim_text: "Favorite sits at 55%.",
                  what_to_check: ["Verify percentage."],
                },
              },
            ],
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body || "{}"));
        submittedAnswers.push({ batch_id: body.batch_id, answer: body.answer, note: body.note });
        return {
          ok: true,
          status: 200,
          json: async () => ({
            status: "ok",
            batch_id: body.batch_id,
            surface: body.batch_id === "label-next-v1" ? "label_claim" : "label_rodeo",
            item_key: body.item_key,
            position: body.position,
            answer: body.answer,
            grader: "Maya",
            expert: false,
            check_score: { checks_correct: 1, checks_total: 1, accuracy_pct: 100 },
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/summary?batch_id=label-rodeo-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-rodeo-v1",
            surface: "label_rodeo",
            question_kind: "keep_fix_drop",
            title: "Rodeo Card Quality",
            used_for: "Decides which cards reach tomorrow's Rodeo deck.",
            total_items: 2,
            grader: "Maya",
            grader_expert: false,
            grader_pool: "helper_separate",
            done_count: 2,
            peer_overlap_items: 2,
            peer_matched_items: 2,
            peer_agreement_rate: 1,
            other_labeler_count: 1,
            check_performance: {
              planted_seen: 1,
              planted_caught: 1,
              catch_rate: 1,
              known_clean_seen: 0,
              false_alarms: 0,
              false_alarm_rate: 0,
              known_total: 1,
              known_exact_matches: 1,
              known_accuracy: 1,
            },
            helper_rows_kept_apart: true,
            expert_labeler_count: 0,
            helper_labeler_count: 1,
          }),
        } as Response;
      }
      if (url.includes("/api/admin/ranking/label/summary?batch_id=label-next-v1")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            batch_id: "label-next-v1",
            surface: "label_claim",
            question_kind: "claim_truth",
            title: "Next Waiting Set",
            used_for: null,
            total_items: 1,
            grader: "Maya",
            grader_expert: false,
            grader_pool: "helper_separate",
            done_count: 1,
            peer_overlap_items: 0,
            peer_matched_items: 0,
            peer_agreement_rate: null,
            other_labeler_count: 0,
            check_performance: {
              planted_seen: 0,
              planted_caught: 0,
              catch_rate: null,
              known_clean_seen: 0,
              false_alarms: 0,
              false_alarm_rate: null,
              known_total: 0,
              known_exact_matches: 0,
              known_accuracy: null,
            },
            helper_rows_kept_apart: true,
            expert_labeler_count: 0,
            helper_labeler_count: 1,
          }),
        } as Response;
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    }) as unknown as typeof fetch;

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const startBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    expect(startBtn).toBeDefined();
    await act(async () => {
      startBtn?.click();
    });
    await flushEffects();

    // Pre-card guide appears once before card 1
    const guide = container.querySelector('[data-testid="label-pre-card-guide"]');
    expect(guide).not.toBeNull();
    expect(guide?.textContent).toContain("Is this card strong enough to deal in the Rodeo?");
    expect(guide?.textContent).toContain("2 cards");
    expect(guide?.textContent).toContain("Choice Three");
    expect(guide?.textContent).toContain("Third server line.");

    const continueBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    expect(continueBtn).toBeDefined();
    await act(async () => {
      continueBtn?.click();
    });
    await flushEffects();

    expect(container.textContent).toContain("Card 1 of 2");
    const grid = container.querySelector('[data-testid="label-choices-container"]');
    expect(grid?.className).toContain("grid-cols-2");
    expect(grid?.textContent).toContain("Choice Four");

    // Reopen guide via "How to answer" link while keeping optional note intact (opened via "Add a note")
    const addNoteLink = container.querySelector('[data-testid="label-add-note-link"]') as HTMLButtonElement;
    expect(addNoteLink).not.toBeNull();
    expect(container.querySelector('input[aria-label="Optional note"]')).toBeNull();
    await act(async () => {
      addNoteLink.click();
    });
    const noteInput = container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(noteInput, "needs tighter lead");
      noteInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const howToLink = container.querySelector('[data-testid="label-how-to-answer-link"]') as HTMLButtonElement;
    expect(howToLink).not.toBeNull();
    await act(async () => {
      howToLink.click();
    });
    await flushEffects();
    expect(container.querySelector('[data-testid="label-pre-card-guide"]')).not.toBeNull();

    const backToCard = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Back to card"),
    );
    await act(async () => {
      backToCard?.click();
    });
    await flushEffects();
    expect(container.textContent).toContain("Card 1 of 2");
    expect(
      (container.querySelector('input[aria-label="Optional note"]') as HTMLInputElement).value,
    ).toBe("needs tighter lead");

    // Answer card 1 using keyboard shortcut "4"
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "4" }));
    });
    await flushEffects();
    expect(container.textContent).toContain("Card 2 of 2");

    // Answer card 2 by clicking choice 3
    const choice3Btn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Choice Three"),
    );
    await act(async () => {
      choice3Btn?.click();
    });
    await flushEffects();

    expect(submittedAnswers).toEqual([
      { batch_id: "label-rodeo-v1", answer: "delta_opt", note: "needs tighter lead" },
      { batch_id: "label-rodeo-v1", answer: "gamma_opt", note: null },
    ]);

    // Ordered summary check: count -> hidden test cards -> feedback -> used_for -> Saved. -> next waiting button
    const summaryText = container.textContent || "";
    const idxCount = summaryText.indexOf("2 of 2 cards finished, Maya.");
    const idxChecks = summaryText.indexOf("Hidden test cards: 1 of 1 right");
    const idxFeedback = summaryText.indexOf("1 card you flagged was fixed.");
    const idxUsedFor = summaryText.indexOf("Decides which cards reach tomorrow's Rodeo deck.");
    const idxSaved = summaryText.indexOf("Saved.");
    const nextBtn = container.querySelector('[data-testid="label-summary-next-waiting"]') as HTMLButtonElement;
    expect(idxCount).toBeGreaterThanOrEqual(0);
    expect(idxChecks).toBeGreaterThan(idxCount);
    expect(idxFeedback).toBeGreaterThan(idxChecks);
    expect(idxUsedFor).toBeGreaterThan(idxFeedback);
    expect(idxSaved).toBeGreaterThan(idxUsedFor);
    expect(nextBtn).not.toBeNull();
    expect(nextBtn.textContent).toContain("Next Waiting Set");

    // Next waiting set opens cleanly and finishes with plain fallback when used_for is empty
    await act(async () => {
      nextBtn.click();
    });
    await flushEffects();
    const contNext = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    await act(async () => {
      contNext?.click();
    });
    await flushEffects();
    const gridNext = container.querySelector('[data-testid="label-choices-container"]');
    expect(gridNext?.className).not.toContain("grid-cols-2");

    const trueBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("True"),
    );
    await act(async () => {
      trueBtn?.click();
    });
    await flushEffects();

    const fallbackUsedFor = container.querySelector('[data-testid="label-summary-used-for"]');
    expect(fallbackUsedFor?.textContent?.trim().length).toBeGreaterThan(25);
    expect(container.textContent).toContain("What this set is used for is not listed yet");

    // A second labeler on the same browser still gets the first set's pre-card guide once.
    mockAuthState = {
      secret: "tok-devon",
      mode: "account",
      email: "devon@example.com",
      displayName: "Devon",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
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
    const devonStart = Array.from(container2.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    await act(async () => {
      devonStart?.click();
    });
    await flushEffects();
    expect(container2.querySelector('[data-testid="label-pre-card-guide"]')).not.toBeNull();

    await act(async () => {
      root2.unmount();
    });
    container2.remove();
  });

  test("Call 387 Rule 7 (#14562): renders five choices cleanly, accepts shortcut 5, and displays stored great as Great", async () => {
    const jsonResponse = (data: unknown) =>
      ({ ok: true, status: 200, json: async () => data }) as Response;
    mockAuthState = {
      secret: "tok-maya",
      mode: "account",
      email: "maya@example.com",
      displayName: "Maya",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
    const submitted: Array<{ answer: string }> = [];
    const fiveChoices = [
      { value: "great", label: "Great", hint: "One of the best. A card you would show a friend." },
      { value: "keep", label: "Keep", hint: "Good as it is." },
      { value: "fix", label: "Fix", hint: "Needs a wording or detail fix." },
      { value: "dull", label: "Dull", hint: "Nothing wrong with it, but not interesting." },
      { value: "drop", label: "Drop", hint: "Wrong or broken. Not worth fixing." },
    ];
    localStorage.setItem(
      "bainluck_unified_label_guide_seen",
      JSON.stringify({ "label-rodeo-v1::maya": true }),
    );

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonResponse({
          grader: "Maya",
          batches: [
            {
              batch_id: "label-rodeo-v1",
              surface: "label_rodeo",
              question_kind: "keep_fix_drop",
              title: "Rodeo Card Quality",
              short_label: "Rate today's deck",
              intro: "Pick one of the five.",
              example_count: 0,
              total_items: 1,
              completed_count: 0,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/label-rodeo-v1")) {
        return jsonResponse({
          batch_id: "label-rodeo-v1",
          surface: "label_rodeo",
          question_kind: "keep_fix_drop",
          title: "Rodeo Card Quality",
          short_label: "Rate today's deck",
          intro: "Pick one of the five.",
          instructions: [],
          choices: fiveChoices,
          examples: [],
          total_items: 1,
          already_completed: 0,
          items: [
            {
              item_key: "rodeo:sample-1",
              position: 1,
              kind: "keep_fix_drop",
              prompt: "Great, keep, fix, dull, or drop this card?",
              prior_answer: "great",
              card: {
                title: "Owls win Spring Conference Championship",
                headline: "Owls clinch conference crown",
                category: "Basketball",
                date_line: "As it looked Mar 1, 2025",
                layout: "binary",
                preview_rows: [
                  { label: "Yes", percent: 64 },
                  { label: "No", percent: 36 },
                ],
                outcomes: ["Yes", "No"],
                what_to_check: ["Check whether players would want to guess on this card."],
              },
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as { answer: string };
        submitted.push({ answer: body.answer });
        return jsonResponse({
          status: "ok",
          batch_id: "label-rodeo-v1",
          surface: "label_rodeo",
          item_key: "rodeo:sample-1",
          position: 1,
          answer: body.answer,
          grader: "Maya",
          expert: false,
        });
      }
      if (url.includes("/api/admin/ranking/label/summary")) {
        return jsonResponse({
          batch_id: "label-rodeo-v1",
          surface: "label_rodeo",
          question_kind: "keep_fix_drop",
          title: "Rodeo Card Quality",
          total_items: 1,
          grader: "Maya",
          grader_expert: false,
          grader_pool: "helper_separate",
          done_count: 1,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          other_labeler_count: 0,
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            catch_rate: null,
            known_clean_seen: 0,
            false_alarms: 0,
            false_alarm_rate: null,
            known_total: 0,
            known_exact_matches: 0,
            known_accuracy: null,
          },
          helper_rows_kept_apart: true,
          expert_labeler_count: 0,
          helper_labeler_count: 1,
        });
      }
      return jsonResponse({});
    }) as jest.Mock;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const startBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Start cards"),
    );
    await act(async () => {
      startBtn?.click();
    });
    await flushEffects();

    const priorBadge = host.querySelector('[data-testid="label-prior-answer"]');
    expect(priorBadge?.textContent).toContain("Saved answer:");
    expect(priorBadge?.textContent).toContain("Great");

    const grid = host.querySelector('[data-testid="label-choices-container"]');
    expect(grid).not.toBeNull();
    const choiceButtons = Array.from(grid!.querySelectorAll("button"));
    expect(choiceButtons).toHaveLength(5);
    expect(choiceButtons.map((b) => b.textContent)).toEqual([
      expect.stringContaining("Great"),
      expect.stringContaining("Keep"),
      expect.stringContaining("Fix"),
      expect.stringContaining("Dull"),
      expect.stringContaining("Drop"),
    ]);
    expect(choiceButtons[4].className).toContain("col-span-2");

    // Keyboard shortcut "5" triggers the 5th choice ("drop")
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "5" }));
    });
    await flushEffects();
    expect(submitted).toEqual([{ answer: "drop" }]);

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });

  it("uses eligible batch total on finish and reopened summary when raw summary deck is larger", async () => {
    const jsonResponse = (data: unknown) =>
      ({ ok: true, status: 200, json: async () => data }) as Response;
    mockAuthState = {
      secret: "tok-maya",
      mode: "account",
      email: "maya@example.com",
      displayName: "Maya",
      accessLevel: "labeler",
      clearSecret: jest.fn(),
    };
    const fiveChoices = [
      { value: "great", label: "Great", hint: "One of the best. A card you would show a friend." },
      { value: "keep", label: "Keep", hint: "Good as it is." },
      { value: "fix", label: "Fix", hint: "Needs a wording or detail fix." },
      { value: "dull", label: "Dull", hint: "Nothing wrong with it, but not interesting." },
      { value: "drop", label: "Drop", hint: "Wrong or broken. Not worth fixing." },
    ];
    localStorage.setItem(
      "bainluck_unified_label_guide_seen",
      JSON.stringify({ "game_cards_triage::maya": true }),
    );
    let reopenCompleted = false;
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonResponse({
          grader: "Maya",
          batches: [
            {
              batch_id: "game_cards_triage",
              surface: "label_triage",
              question_kind: "keep_fix_drop",
              title: "Game Cards",
              short_label: "Game cards",
              intro: "Review each card.",
              example_count: 0,
              total_items: 199,
              completed_count: reopenCompleted ? 199 : 198,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/game_cards_triage")) {
        return jsonResponse({
          batch_id: "game_cards_triage",
          surface: "label_triage",
          question_kind: "keep_fix_drop",
          title: "Game Cards",
          short_label: "Game cards",
          intro: "Review each card.",
          instructions: [],
          choices: fiveChoices,
          examples: [],
          total_items: 199,
          already_completed: reopenCompleted ? 199 : 198,
          items: reopenCompleted
            ? []
            : [
                {
                  item_key: "triage:last-eligible",
                  position: 200,
                  kind: "keep_fix_drop",
                  prompt: "Great, keep, fix, dull, or drop this card?",
                  card: {
                    title: "Stags win Spring Invitational",
                    headline: "Stags clinch title",
                    category: "Basketball",
                    date_line: "As it looked Mar 2, 2025",
                    layout: "binary",
                    preview_rows: [
                      { label: "Yes", percent: 58 },
                      { label: "No", percent: 42 },
                    ],
                    outcomes: ["Yes", "No"],
                    what_to_check: ["Check card clarity."],
                  },
                },
              ],
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        reopenCompleted = true;
        return jsonResponse({
          status: "ok",
          batch_id: "game_cards_triage",
          surface: "label_triage",
          item_key: "triage:last-eligible",
          position: 200,
          answer: "keep",
          grader: "Maya",
          expert: false,
        });
      }
      if (url.includes("/api/admin/ranking/label/summary")) {
        return jsonResponse({
          batch_id: "game_cards_triage",
          surface: "label_triage",
          question_kind: "keep_fix_drop",
          title: "Game Cards",
          total_items: 200,
          grader: "Maya",
          grader_expert: false,
          grader_pool: "helper_separate",
          done_count: 199,
          peer_overlap_items: 0,
          peer_matched_items: 0,
          peer_agreement_rate: null,
          other_labeler_count: 0,
          check_performance: {
            planted_seen: 0,
            planted_caught: 0,
            catch_rate: null,
            known_clean_seen: 0,
            false_alarms: 0,
            false_alarm_rate: null,
            known_total: 0,
            known_exact_matches: 0,
            known_accuracy: null,
          },
          helper_rows_kept_apart: true,
          expert_labeler_count: 0,
          helper_labeler_count: 1,
        });
      }
      return jsonResponse({});
    }) as jest.Mock;

    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(React.createElement(UnifiedLabelPage));
    });
    await flushEffects();

    const resumeBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Continue"),
    );
    await act(async () => {
      resumeBtn?.click();
    });
    await flushEffects();

    const contBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Continue"),
    );
    if (contBtn) {
      await act(async () => {
        contBtn.click();
      });
      await flushEffects();
    }

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "2" }));
    });
    await flushEffects();

    expect(host.textContent).toContain("199 of 199 cards finished, Maya.");
    expect(host.textContent).not.toContain("199 of 200");

    const backBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Back to Labeling"),
    );
    await act(async () => {
      backBtn?.click();
    });
    await flushEffects();

    const summaryBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("View summary"),
    );
    expect(summaryBtn).toBeDefined();
    await act(async () => {
      summaryBtn?.click();
    });
    await flushEffects();

    expect(host.textContent).toContain("199 of 199 cards finished, Maya.");
    expect(host.textContent).not.toContain("199 of 200");

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });
});
