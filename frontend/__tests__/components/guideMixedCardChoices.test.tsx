/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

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

describe("#14562 guide shows choices and live count left for the active card", () => {
  beforeAll(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("mixed set with two card kinds shows each card's own choices in How to answer and decrements live count left", async () => {
    const jsonRes = (body: unknown, ok = true, status = 200) =>
      ({ ok, status, json: async () => body, text: async () => JSON.stringify(body) }) as unknown as Response;

    const batchChoices = [
      { value: "shareable", label: "Shareable", hint: "You would send this to someone." },
      { value: "interesting", label: "Interesting", hint: "You would stop and read it." },
      { value: "neither", label: "Neither", hint: "You would scroll past." },
    ];
    const secondCardChoices = [
      { value: "amazing", label: "Amazing", hint: "Sharp and clear card." },
      { value: "fine", label: "Fine", hint: "Accurate enough to keep." },
      { value: "no", label: "No", hint: "Broken or not useful." },
    ];

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/ranking/label/batches")) {
        return jsonRes({
          grader: "Maya",
          batches: [
            {
              batch_id: "mixed-set-100",
              surface: "label_mixed",
              question_kind: "rodeo_quality",
              title: "Mixed 100-Card Set",
              short_label: "Mixed card checks",
              intro: "Check each card as drawn.",
              example_count: 0,
              total_items: 10,
              completed_count: 8,
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/batch/mixed-set-100")) {
        return jsonRes({
          batch_id: "mixed-set-100",
          surface: "label_mixed",
          question_kind: "rodeo_quality",
          title: "Mixed 100-Card Set",
          short_label: "Mixed card checks",
          intro: "Check each card as drawn.",
          instructions: [],
          choices: batchChoices,
          examples: [],
          total_items: 10,
          already_completed: 8,
          items: [
            {
              item_key: "mix-9",
              position: 9,
              kind: "discover_quality",
              prompt: "Check this card",
              choices: batchChoices,
              card: {
                market_id: 901,
                title: "Meadowlark Owls title odds?",
                category: "Sports",
                date_line: "Season Finals",
                outcomes: ["Yes", "No"],
                rules_note: "Market settles after finals.",
                what_to_check: ["Check wording."],
              },
            },
            {
              item_key: "mix-10",
              position: 10,
              kind: "rodeo_card",
              prompt: "Grade this statement",
              choices: secondCardChoices,
              card: {
                title: "Cedar Creek snow total hits 10 inches",
                category: "Weather",
                statement: "Cedar Creek snow total hits 10 inches",
                what_to_check: ["Check card quality."],
              },
            },
          ],
        });
      }
      if (url.includes("/api/admin/ranking/label/answers")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          batch_id?: string;
          item_key?: string;
          position?: number;
          answer?: string;
        };
        return jsonRes({
          status: "ok",
          batch_id: body.batch_id,
          surface: "label_mixed",
          item_key: body.item_key,
          position: body.position,
          answer: body.answer,
          grader: "Maya",
          expert: false,
        });
      }
      return jsonRes({
        batch_id: "mixed-set-100",
        surface: "label_mixed",
        grader: "Maya",
        total_items: 10,
        done_count: 10,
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

    const continueBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Continue (2 left)"),
    ) as HTMLButtonElement | undefined;
    expect(continueBtn).toBeTruthy();

    await act(async () => {
      continueBtn!.click();
    });
    await flushEffects();

    // First-time guide before Card 1 (2 of 10 left, Shareable / Interesting / Neither).
    expect(host.querySelector('[data-testid="label-guide-card-count"]')?.textContent).toContain("2 cards left (10 total)");
    expect(host.querySelector('[data-testid="label-guide-choices"]')?.textContent).toContain("Shareable");

    const startCardsBtn = Array.from(host.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Continue" || b.textContent?.includes("Start cards"),
    ) as HTMLButtonElement;
    await act(async () => {
      startCardsBtn.click();
    });
    await flushEffects();

    // Re-open How to answer on Card 1 (index 0): still 2 left, Shareable / Interesting / Neither.
    const guideLink1 = host.querySelector('[data-testid="label-how-to-answer-link"]') as HTMLButtonElement;
    await act(async () => {
      guideLink1.click();
    });
    await flushEffects();
    expect(host.querySelector('[data-testid="label-guide-card-count"]')?.textContent).toContain("2 cards left (10 total)");
    expect(host.querySelector('[data-testid="label-guide-choices"]')?.textContent).toContain("You would send this to someone.");

    const backBtn1 = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Back to card"),
    ) as HTMLButtonElement;
    await act(async () => {
      backBtn1.click();
    });
    await flushEffects();

    // Answer Card 1 -> advances to Card 2 (1 left, Amazing / Fine / No).
    const shareableBtn = Array.from(host.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Shareable"),
    ) as HTMLButtonElement;
    await act(async () => {
      shareableBtn.click();
    });
    await flushEffects();

    const guideLink2 = host.querySelector('[data-testid="label-how-to-answer-link"]') as HTMLButtonElement;
    await act(async () => {
      guideLink2.click();
    });
    await flushEffects();

    const countText2 = host.querySelector('[data-testid="label-guide-card-count"]')?.textContent ?? "";
    const choicesText2 = host.querySelector('[data-testid="label-guide-choices"]')?.textContent ?? "";
    expect(countText2).toContain("1 card left (10 total)");
    expect(countText2).not.toContain("2 cards left");
    expect(choicesText2).toContain("Amazing");
    expect(choicesText2).toContain("Sharp and clear card.");
    expect(choicesText2).toContain("Fine");
    expect(choicesText2).toContain("No");
    expect(choicesText2).not.toContain("Shareable");

    await act(async () => {
      root.unmount();
    });
    host.remove();
  });
});
