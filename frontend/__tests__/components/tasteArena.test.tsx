/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "tok-owner",
    mode: "account",
    email: "owner@example.com",
    userId: 1,
    displayName: "Alex",
    accessLevel: "owner",
    clearSecret: jest.fn(),
  }),
}));

import TasteArenaPage from "@/app/grade/arena/page";
import CloverCompanion from "@/components/grade/CloverCompanion";
import OwnerArenaCockpit from "@/components/grade/OwnerArenaCockpit";
import TasteArenaDuel from "@/components/grade/TasteArenaDuel";
import {
  CLOVER_STAGE_NAMES,
  type CloverState,
  type DuelCard,
  type OwnerOverviewResponse,
  type TurnResponse,
} from "@/lib/tasteArena/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
let dateNowSpy: jest.SpyInstance<number, []>;

beforeEach(() => {
  dateNowSpy = jest.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-21T18:00:00Z"));
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  dateNowSpy.mockRestore();
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

const renderNode = async (node: React.ReactElement) => {
  await act(async () => {
    root.render(node);
  });
};

const makeClover = (stage: 1 | 2 | 3 | 4 | 5, xp: number): CloverState => ({
  xp,
  stage,
  stage_name: CLOVER_STAGE_NAMES[stage],
  min_xp: 0,
  next_stage_xp: stage === 5 ? null : xp + 100,
  streak: 3,
  duels_today: 4,
  duels_total: 12,
  mood: stage === 5 ? "delighted" : "streak",
  last_quip: "Two cards, zero spoilers. Clean read.",
});

const cardA: DuelCard = {
  id: 101,
  title: "Next US Fed rate cut before July?",
  category: "Economics",
  date_line: "Resolves Jun 30",
  kind: "binary",
  options: [{ label: "Yes" }, { label: "No" }],
};

const cardB: DuelCard = {
  id: 102,
  title: "Who wins NBA Sixth Man of the Year?",
  category: "Sports",
  date_line: "Awards night",
  kind: "multi",
  options: [
    { label: "Naz Reid" },
    { label: "Payton Pritchard" },
    { label: "Malik Monk" },
  ],
};

const sampleResult: TurnResponse = {
  actual_a: 62,
  actual_b: 34,
  options_a: [
    { label: "Yes", pct: 62 },
    { label: "No", pct: 38 },
  ],
  options_b: [
    { label: "Naz Reid", pct: 34 },
    { label: "Payton Pritchard", pct: 28 },
    { label: "Malik Monk", pct: 19 },
  ],
  reveal_line_a: "Spot on · 8 pts off — market is 62% Yes.",
  reveal_line_b: "Nailed the favorite · Naz Reid leads at 34%.",
  accuracy_a_pts: 8,
  accuracy_b_pts: 0,
  earned_cents: 25,
  xp_gained: 55,
  stage_up: true,
  clover_state: makeClover(2, 145),
  wallet: {
    rate_cents: 25,
    earned_today_cents: 100,
    unpaid_balance_cents: 250,
    lifetime_paid_cents: 500,
    recent_payouts: [],
  },
  quip: "Dead center — the market barely moved past your read.",
};

const sampleOverview: OwnerOverviewResponse = {
  impact: {
    grades_by_surface: { taste_arena_duel: 18, morning: 40 },
    total_grades: 58,
    duels_completed: 18,
    mean_surprise_pts: 14.2,
    issue_tags: {
      confusing_wording: 2,
      too_niche: 4,
      too_obvious: 1,
      forced_pairing: 0,
      stale_odds: 1,
    },
    pipeline_counts: {
      open_markets: 312,
      tracked_events: 85,
      taste_arena_duels: 18,
    },
  },
  helpers: [
    {
      user_id: 88,
      display_name: "Jamie",
      email_masked: "ja…e@example.com",
      access_level: "labeler",
      duels_today: 5,
      duels_7d: 14,
      duels_total: 18,
      attentiveness_pct: 95,
      rate_cents: 25,
      unpaid_balance_cents: 250,
      lifetime_paid_cents: 500,
      last_active_at: "2026-12-21T18:00:00Z",
      payouts: [],
    },
  ],
};

describe("CloverCompanion", () => {
  it.each([
    [1, 0, "Sprout Scout"],
    [2, 150, "Clover Kit"],
    [3, 350, "Line Hound"],
    [4, 700, "Odds Whisperer"],
    [5, 1200, "Golden Oracle"],
  ] as const)("renders stage %i (%s) with quip and streak", async (stage, xp, label) => {
    await renderNode(
      <CloverCompanion clover={makeClover(stage, xp)} xpGainPulse={30} stageUp={stage === 2} />,
    );
    const companion = container.querySelector('[data-testid="clover-companion"]');
    expect(companion?.getAttribute("data-stage")).toBe(String(stage));
    expect(container.textContent).toContain(label);
    expect(container.querySelector(`svg[aria-label="Clover stage ${stage}"]`)).not.toBeNull();
    expect(container.querySelector('[data-testid="clover-quip"]')?.textContent).toContain(
      "Two cards, zero spoilers.",
    );
    expect(container.textContent).toContain("3 streak");
    expect(container.textContent).toContain("+30 XP");
    if (stage === 2) {
      expect(container.textContent).toContain("Lv up");
    }
  });
});

describe("TasteArenaDuel", () => {
  it("supports play-first guesses, micro-tags, verdict buttons, and keyboard shortcuts", async () => {
    const onGuessA = jest.fn();
    const onGuessB = jest.fn();
    const onToggleTag = jest.fn();
    const onSubmitVerdict = jest.fn();

    await renderNode(
      <TasteArenaDuel
        duelId="duel_abc"
        cardA={cardA}
        cardB={cardB}
        guessA={null}
        guessB={null}
        selectedTags={["too_niche"]}
        result={null}
        submitting={false}
        onGuessA={onGuessA}
        onGuessB={onGuessB}
        onToggleTag={onToggleTag}
        onSubmitVerdict={onSubmitVerdict}
        onNextDuel={jest.fn()}
      />,
    );

    // No probabilities visible before reveal
    expect(container.textContent).not.toContain("62%");
    expect(container.textContent).not.toContain("34%");

    await act(async () => {
      (container.querySelector('[data-testid="guess-a-70"]') as HTMLButtonElement).click();
    });
    expect(onGuessA).toHaveBeenCalledWith(70);

    const nazBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Naz Reid"),
    );
    await act(async () => {
      nazBtn?.click();
    });
    expect(onGuessB).toHaveBeenCalledWith("Naz Reid");

    await act(async () => {
      (container.querySelector('[data-testid="tag-confusing_wording"]') as HTMLButtonElement).click();
    });
    expect(onToggleTag).toHaveBeenCalledWith("confusing_wording");

    // Keyboard shortcut "1" picks Card A was more fun
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "1" }));
    });
    expect(onSubmitVerdict).toHaveBeenCalledWith("a_better");

    await act(async () => {
      (container.querySelector('[data-testid="verdict-both_great"]') as HTMLButtonElement).click();
    });
    expect(onSubmitVerdict).toHaveBeenCalledWith("both_great");
  });

  it("shows animated probability reveal, delta badge, and next duel button after submit", async () => {
    const onNextDuel = jest.fn();
    await renderNode(
      <TasteArenaDuel
        duelId="duel_abc"
        cardA={cardA}
        cardB={cardB}
        guessA={70}
        guessB="Naz Reid"
        selectedTags={[]}
        result={sampleResult}
        submitting={false}
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={onNextDuel}
      />,
    );

    expect(container.textContent).toContain("62%");
    expect(container.querySelector('[data-testid="delta-a"]')?.textContent).toContain(
      "Spot on · 8 pts off",
    );
    expect(container.textContent).toContain("34%");
    expect(container.textContent).toContain("+55 XP · +$0.25");

    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    expect(onNextDuel).toHaveBeenCalledTimes(1);
  });

  it("supports Back button, Z/Backspace shortcuts, prior pick highlight, and 1-click verdict switch", async () => {
    const onBack = jest.fn();
    const onSubmitVerdict = jest.fn();

    await renderNode(
      <TasteArenaDuel
        duelId="duel_abc"
        cardA={cardA}
        cardB={cardB}
        guessA={null}
        guessB={null}
        selectedTags={[]}
        result={null}
        submitting={false}
        canGoBack
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={onSubmitVerdict}
        onNextDuel={jest.fn()}
        onBack={onBack}
      />,
    );

    const backBtn = container.querySelector('[data-testid="back-duel-btn"]') as HTMLButtonElement;
    expect(backBtn).not.toBeNull();
    await act(async () => {
      backBtn.click();
    });
    expect(onBack).toHaveBeenCalledTimes(1);

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "z" }));
    });
    expect(onBack).toHaveBeenCalledTimes(2);

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Backspace" }));
    });
    expect(onBack).toHaveBeenCalledTimes(3);

    // Ignored when typing in an input
    const input = document.createElement("input");
    container.appendChild(input);
    input.focus();
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "z", bubbles: true }));
    });
    expect(onBack).toHaveBeenCalledTimes(3);

    // Revision mode unlocks verdict buttons and highlights prior pick
    await renderNode(
      <TasteArenaDuel
        duelId="duel_abc"
        cardA={cardA}
        cardB={cardB}
        guessA={70}
        guessB="Naz Reid"
        selectedTags={[]}
        result={sampleResult}
        submitting={false}
        isRevising
        priorVerdict="a_better"
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={onSubmitVerdict}
        onNextDuel={jest.fn()}
      />,
    );

    const verdictA = container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement;
    const verdictB = container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement;
    expect(verdictA.getAttribute("data-prior")).toBe("true");
    expect(verdictA.textContent).toContain("Prior");
    expect(verdictB.disabled).toBe(false);

    await act(async () => {
      verdictB.click();
    });
    expect(onSubmitVerdict).toHaveBeenCalledWith("b_better");

    // Updated result badge shows no extra charge
    await renderNode(
      <TasteArenaDuel
        duelId="duel_abc"
        cardA={cardA}
        cardB={cardB}
        guessA={70}
        guessB="Naz Reid"
        selectedTags={[]}
        result={{ ...sampleResult, revised: true, earned_cents: 0, xp_gained: 0 }}
        submitting={false}
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />,
    );
    expect(container.querySelector('[data-testid="round-reward-badge"]')?.textContent).toBe(
      "Updated · no extra charge",
    );
  });

  it("blocks verdict 1-4 and Z/Backspace hotkeys when hotkeysDisabled or an aria-modal dialog is open", async () => {
    const onSubmitVerdict = jest.fn();
    const onBack = jest.fn();

    await renderNode(
      <TasteArenaDuel
        duelId="duel_modal_guard"
        cardA={cardA}
        cardB={cardB}
        guessA={null}
        guessB={null}
        selectedTags={[]}
        result={null}
        submitting={false}
        hotkeysDisabled
        canGoBack
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={onSubmitVerdict}
        onNextDuel={jest.fn()}
        onBack={onBack}
      />,
    );

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "1" }));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "z" }));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Backspace" }));
    });
    expect(onSubmitVerdict).not.toHaveBeenCalled();
    expect(onBack).not.toHaveBeenCalled();

    // Even when hotkeysDisabled is false, an open modal dialog blocks hotkeys.
    await renderNode(
      <div>
        <TasteArenaDuel
          duelId="duel_modal_guard_2"
          cardA={cardA}
          cardB={cardB}
          guessA={null}
          guessB={null}
          selectedTags={[]}
          result={null}
          submitting={false}
          canGoBack
          onGuessA={jest.fn()}
          onGuessB={jest.fn()}
          onToggleTag={jest.fn()}
          onSubmitVerdict={onSubmitVerdict}
          onNextDuel={jest.fn()}
          onBack={onBack}
        />
        <div role="dialog" aria-modal="true" />
      </div>,
    );

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "2" }));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Z" }));
    });
    expect(onSubmitVerdict).not.toHaveBeenCalled();
    expect(onBack).not.toHaveBeenCalled();
  });

  it("renders authentic 2-way versus OR divider and distinguishes 60-char prefix options by index/id", async () => {
    const prefix = "P".repeat(65);
    const versusCard: DuelCard = {
      id: 501,
      title: "Who wins the opener?",
      category: "NBA",
      date_line: "Tonight 7:30 PM",
      kind: "multi",
      options: [
        { index: 0, id: "out_10", label: `${prefix} Celtics` },
        { index: 1, id: "out_20", label: `${prefix} Knicks` },
      ],
    };
    const onGuessA = jest.fn();

    await renderNode(
      <TasteArenaDuel
        duelId="duel_prefix"
        cardA={versusCard}
        cardB={cardA}
        guessA={null}
        guessB={null}
        selectedTags={[]}
        result={null}
        submitting={false}
        onGuessA={onGuessA}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />,
    );

    expect(container.textContent).toContain("or");
    await act(async () => {
      (container.querySelector('[data-testid="opt-a-1"]') as HTMLButtonElement).click();
    });
    expect(onGuessA).toHaveBeenCalledWith("out_20");
  });

  it("renders reordered worker reveal probabilities directly without duplicating leader pct (>100%)", async () => {
    const prefix = "Q".repeat(65);
    const reorderedCard: DuelCard = {
      id: 502,
      title: "Who leads the race?",
      category: "Sports",
      date_line: "Open",
      kind: "multi",
      options: [
        { index: 0, id: "out_a", label: `${prefix} Alpha` },
        { index: 1, id: "out_b", label: `${prefix} Beta` },
        { index: 2, id: "out_c", label: `${prefix} Gamma` },
      ],
    };

    await renderNode(
      <TasteArenaDuel
        duelId="duel_reordered"
        cardA={reorderedCard}
        cardB={cardA}
        guessA="out_a"
        guessB={null}
        selectedTags={[]}
        result={{
          ...sampleResult,
          options_a: [
            { index: 0, id: "out_b", label: `${prefix} Beta`, pct: 53 },
            { index: 1, id: "out_a", label: `${prefix} Alpha`, pct: 28 },
            { index: 2, id: "out_c", label: `${prefix} Gamma`, pct: 19 },
          ],
        }}
        submitting={false}
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />,
    );

    const cardAText = container.querySelector('[data-testid="duel-card-a"]')?.textContent ?? "";
    expect(cardAText.match(/53%/g)).toHaveLength(1);
    expect(cardAText.match(/28%/g)).toHaveLength(1);
    expect(cardAText.match(/19%/g)).toHaveLength(1);
    expect(cardAText).toContain(`${prefix} Alpha`);
    expect(cardAText).toContain(`${prefix} Beta`);
  });
});

describe("OwnerArenaCockpit", () => {
  it("switches between impact pipeline and helpers payout tabs with 1-tap controls", async () => {
    const onUpdateRate = jest.fn().mockResolvedValue(undefined);
    const onMarkPaid = jest.fn().mockResolvedValue(undefined);

    await renderNode(
      <OwnerArenaCockpit
        open
        overview={sampleOverview}
        loading={false}
        error={null}
        onClose={jest.fn()}
        onUpdateRate={onUpdateRate}
        onMarkPaid={onMarkPaid}
      />,
    );

    expect(container.textContent).toContain("312");
    expect(container.textContent).toContain("14.2 pts");
    expect(container.textContent).toContain("Too niche");

    await act(async () => {
      (container.querySelector('[data-testid="cockpit-tab-helpers"]') as HTMLButtonElement).click();
    });
    expect(container.textContent).toContain("Jamie");
    expect(container.textContent).toContain("$2.50 owed");
    expect(container.textContent).toContain("$5.00 paid lifetime");

    await act(async () => {
      (container.querySelector('[data-testid="rate-88-50"]') as HTMLButtonElement).click();
    });
    expect(onUpdateRate).toHaveBeenCalledWith(88, 50);

    await act(async () => {
      (container.querySelector('[data-testid="mark-paid-88"]') as HTMLButtonElement).click();
    });
    expect(onMarkPaid).toHaveBeenCalledWith(sampleOverview.helpers[0], 250);
  });

  it("treats 9 pts off as Spot on and supports 1%-99% fine-tune slider", async () => {
    const onGuessA = jest.fn();
    await renderNode(
      <TasteArenaDuel
        duelId="duel_slider_test"
        cardA={cardA}
        cardB={cardB}
        guessA={10}
        guessB={null}
        selectedTags={[]}
        result={null}
        submitting={false}
        onGuessA={onGuessA}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />,
    );
    const slider = container.querySelector('[data-testid="guess-slider-a"]') as HTMLInputElement;
    expect(slider).not.toBeNull();
    expect(container.querySelector('[data-testid="guess-readout-a"]')?.textContent).toBe("10%");
    await act(async () => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set?.call(slider, "2");
      slider.dispatchEvent(new Event("input", { bubbles: true }));
      slider.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(onGuessA).toHaveBeenCalledWith(2);

    await renderNode(
      <TasteArenaDuel
        duelId="duel_hit_9"
        cardA={cardA}
        cardB={cardB}
        guessA={10}
        guessB={0}
        selectedTags={[]}
        result={{
          ...sampleResult,
          actual_a: 1,
          accuracy_a_pts: 9,
          reveal_line_a: "Spot on · 9 pts off — market is 1% Yes.",
        }}
        submitting={false}
        onGuessA={jest.fn()}
        onGuessB={jest.fn()}
        onToggleTag={jest.fn()}
        onSubmitVerdict={jest.fn()}
        onNextDuel={jest.fn()}
      />,
    );
    expect(container.querySelector('[data-testid="delta-a"]')?.textContent).toContain("Spot on · 9 pts off");
  });

  it("renders Wave 9 progress bar and Wave 9 complete stop state switching to live markets", async () => {
    const requestedUrls: string[] = [];
    let duelStep = 0;

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      requestedUrls.push(url);
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user_id: 1,
            clover: makeClover(1, 20),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
            is_owner: true,
            has_previous_duel: false,
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        duelStep += 1;
        if (duelStep === 1) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              duel_id: "duel_w9_1",
              card_a: cardA,
              card_b: cardB,
              deck: {
                mode: "staged_wave",
                wave_label: "Wave 9",
                batch_id: "label-drafts-w9-combos-20261221",
                batch_label: "Wave 9 · Combos",
                completed_cards: 2,
                total_cards: 10,
                remaining_cards: 8,
                wave_complete: false,
              },
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        if (duelStep === 2) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              duel_id: "wave_done_1",
              card_a: cardA,
              card_b: cardB,
              deck: {
                mode: "wave_complete",
                wave_label: "Wave 9",
                batch_id: null,
                batch_label: "Wave 9 Complete",
                completed_cards: 10,
                total_cards: 10,
                remaining_cards: 0,
                wave_complete: true,
              },
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: "duel_free_1",
            card_a: cardA,
            card_b: cardB,
            deck: {
              mode: "live_pool",
              wave_label: null,
              batch_id: null,
              batch_label: "Open Practice · Live Markets",
              completed_cards: null,
              total_cards: null,
              remaining_cards: null,
              wave_complete: false,
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            ...sampleResult,
            earned_cents: 0,
            clover_state: makeClover(1, 40),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({}),
        text: async () => "{}",
      } as unknown as Response);
    }) as unknown as typeof fetch;

    const flush = async () => {
      for (let i = 0; i < 6; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    await renderNode(<TasteArenaPage />);
    await flush();

    // The first staged wave request carries its key (#16313) and never free_play=true.
    const firstDeal = requestedUrls.find((u) => u.includes("/api/admin/taste-arena/next-duel"));
    expect(firstDeal).toContain("/next-duel?client_request_id=next-");
    expect(firstDeal).not.toContain("free_play");
    const progress = container.querySelector('[data-testid="arena-wave-progress"]');
    expect(progress?.textContent).toContain("Wave 9 · Combos");
    expect(progress?.textContent).toContain("2 of 10 answered · 8 pairable");

    // Complete duel -> Next duel hits Wave 9 complete stop card
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flush();
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    const stopCard = container.querySelector('[data-testid="arena-wave-complete"]');
    expect(stopCard?.textContent).toContain("Wave 9 complete!");
    expect(container.querySelector('[data-testid="taste-arena-duel"]')).toBeNull();

    // Tap "Practice on live markets" -> calls ?free_play=true and shows Open Practice pill
    await act(async () => {
      (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    expect(requestedUrls.some((u) => u.includes("/api/admin/taste-arena/next-duel?free_play=true"))).toBe(true);
    expect(container.querySelector('[data-testid="arena-open-practice-pill"]')?.textContent).toContain(
      "Open Practice · Live Markets",
    );
    expect(container.querySelector('[data-testid="taste-arena-duel"]')).not.toBeNull();
  });

  it("renders distinct no_pairs_left stop card with answered, unpaired, and unanswered-offer counts", async () => {
    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user_id: 1,
            clover: makeClover(1, 20),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
            is_owner: true,
            has_previous_duel: true,
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: "wave_stop_1",
            card_a: cardA,
            card_b: cardB,
            deck: {
              mode: "no_pairs_left",
              wave_label: "Wave 9",
              batch_id: null,
              batch_label: "Wave 9 · No pairs left",
              completed_cards: 48,
              answered_cards: 48,
              offered_unanswered_cards: 1,
              unpaired_cards: 1,
              total_cards: 50,
              remaining_cards: 0,
              all_answered: false,
              no_pairs_available: true,
              wave_complete: false,
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({}),
        text: async () => "{}",
      } as unknown as Response);
    }) as unknown as typeof fetch;

    const flush = async () => {
      for (let i = 0; i < 6; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    await renderNode(<TasteArenaPage />);
    await flush();

    expect(container.querySelector('[data-testid="arena-wave-complete"]')).toBeNull();
    const noPairs = container.querySelector('[data-testid="arena-no-pairs-left"]');
    expect(noPairs).not.toBeNull();
    expect(noPairs?.textContent).toContain("No compatible pairs left in Wave 9");
    expect(noPairs?.textContent).toContain("48 of 50 cards answered.");
    expect(noPairs?.textContent).toContain("left without a partner");
    expect(noPairs?.textContent).toContain("previously offered without a saved answer (may not have reached your screen)");
    expect(noPairs?.textContent).not.toContain("previously opened");
    expect(container.querySelector('[data-testid="no-pairs-back-btn"]')).not.toBeNull();
  });

  it.each(["wave_complete", "no_pairs_left"] as const)(
    "keeps %s stop card visible on free_play 503 with zero turns sent",
    async (stopMode) => {
      let freePlayAttempts = 0;
      let turnCalls = 0;

      global.fetch = jest.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/taste-arena/turn")) {
          turnCalls += 1;
          return Promise.resolve({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as unknown as Response);
        }
        if (url.includes("/api/admin/taste-arena/state")) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              user_id: 1,
              clover: makeClover(1, 20),
              wallet: {
                rate_cents: 0,
                earned_today_cents: 0,
                unpaid_balance_cents: 0,
                lifetime_paid_cents: 0,
                recent_payouts: [],
              },
              is_owner: true,
              has_previous_duel: false,
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        if (url.includes("/api/admin/taste-arena/next-duel?free_play=true")) {
          freePlayAttempts += 1;
          if (freePlayAttempts === 1) {
            return Promise.resolve({
              ok: false,
              status: 503,
              json: async () => ({ detail: "temporary outage" }),
              text: async () => "temporary outage",
            } as unknown as Response);
          }
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              duel_id: "duel_practice_recovered",
              card_a: cardA,
              card_b: cardB,
              deck: {
                mode: "live_pool",
                wave_label: null,
                batch_id: null,
                batch_label: "Open Practice · Live Markets",
                completed_cards: null,
                total_cards: null,
                remaining_cards: null,
                wave_complete: false,
              },
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: `stop_${stopMode}`,
            card_a: cardA,
            card_b: cardB,
            deck: {
              mode: stopMode,
              wave_label: "Wave 9",
              batch_id: null,
              batch_label: stopMode === "wave_complete" ? "Wave 9 Complete" : "Wave 9 · No pairs left",
              completed_cards: stopMode === "wave_complete" ? 50 : 48,
              answered_cards: stopMode === "wave_complete" ? 50 : 48,
              offered_unanswered_cards: stopMode === "wave_complete" ? 0 : 2,
              unpaired_cards: 0,
              total_cards: 50,
              remaining_cards: 0,
              all_answered: stopMode === "wave_complete",
              no_pairs_available: stopMode === "no_pairs_left",
              wave_complete: stopMode === "wave_complete",
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }) as unknown as typeof fetch;

      const flush = async () => {
        for (let i = 0; i < 6; i++) {
          await act(async () => {
            await Promise.resolve();
          });
        }
      };

      await renderNode(<TasteArenaPage />);
      await flush();

      const stopTestId = stopMode === "wave_complete" ? "arena-wave-complete" : "arena-no-pairs-left";
      expect(container.querySelector(`[data-testid="${stopTestId}"]`)).not.toBeNull();

      // First Practice click fails with 503 -> stop card stays visible, zero duel mounted, zero turns sent!
      await act(async () => {
        (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
      });
      await flush();
      expect(container.querySelector(`[data-testid="${stopTestId}"]`)).not.toBeNull();
      expect(container.querySelector('[data-testid="taste-arena-duel"]')).toBeNull();
      expect(turnCalls).toBe(0);

      // Retry succeeds with 200 live_pool -> transitions cleanly into Practice duel!
      await act(async () => {
        (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
      });
      await flush();
      expect(container.querySelector('[data-testid="arena-open-practice-pill"]')).not.toBeNull();
      expect(container.querySelector('[data-testid="taste-arena-duel"]')).not.toBeNull();
      expect(turnCalls).toBe(0);
    }
  );

  it("renders practice_exhausted stop card and Back restores completed round without stashing stop_", async () => {
    let nextCall = 0;
    const practiceTurnRes: TurnResponse = {
      actual_a: 62,
      actual_b: 12,
      options_a: [
        { label: "Yes", pct: 62 },
        { label: "No", pct: 38 },
      ],
      options_b: [
        { label: "Yes", pct: 12 },
        { label: "No", pct: 88 },
      ],
      reveal_line_a: "Close read · 12 pts off — market is 62% Yes.",
      reveal_line_b: "Plot twist · 38 pts off — market is 12% Yes.",
      accuracy_a_pts: 12,
      accuracy_b_pts: 38,
      earned_cents: 0,
      xp_gained: 30,
      stage_up: false,
      revised: false,
      clover_state: makeClover(1, 50),
      wallet: {
        rate_cents: 0,
        earned_today_cents: 0,
        unpaid_balance_cents: 0,
        lifetime_paid_cents: 0,
        recent_payouts: [],
      },
      quip: "Logged.",
    };

    global.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user_id: 1,
            clover: makeClover(1, 20),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
            is_owner: true,
            has_previous_duel: false,
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/turn")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => practiceTurnRes,
          text: async () => "{}",
        } as unknown as Response);
      }
      nextCall += 1;
      if (nextCall === 1) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: "duel_practice_1",
            card_a: cardA,
            card_b: cardB,
            deck: {
              mode: "live_pool",
              wave_label: null,
              batch_id: null,
              batch_label: "Open Practice · Live Markets",
              completed_cards: null,
              total_cards: null,
              remaining_cards: null,
              wave_complete: false,
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({
          duel_id: "stop_exhausted1",
          card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
          card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
          deck: {
            mode: "practice_exhausted",
            wave_label: "Open Practice",
            batch_id: null,
            batch_label: "Open Practice · No eligible pairs left",
            completed_cards: null,
            answered_cards: null,
            offered_unanswered_cards: null,
            unpaired_cards: null,
            total_cards: null,
            remaining_cards: 0,
            all_answered: false,
            no_pairs_available: true,
            wave_complete: false,
          },
        }),
        text: async () => "{}",
      } as unknown as Response);
    }) as unknown as typeof fetch;

    const flush = async () => {
      for (let i = 0; i < 6; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    await renderNode(<TasteArenaPage />);
    await flush();

    // Submit the live practice duel
    await act(async () => {
      (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
    });
    await flush();

    // Next duel returns stop_exhausted1 / practice_exhausted
    await act(async () => {
      (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    const exhausted = container.querySelector('[data-testid="arena-practice-exhausted"]');
    expect(exhausted).not.toBeNull();
    expect(exhausted?.textContent).toContain("No eligible live market pairs left right now");
    expect(container.querySelector('[data-testid="taste-arena-duel"]')).toBeNull();
    expect(container.querySelector('[data-testid="verdict-a_better"]')).toBeNull();

    // Back restores completed round for revision without stashing stop_exhausted1
    await act(async () => {
      (container.querySelector('[data-testid="practice-exhausted-back-btn"]') as HTMLButtonElement).click();
    });
    await flush();
    expect(container.querySelector('[data-testid="arena-practice-exhausted"]')).toBeNull();
    expect(container.querySelector('[data-testid="taste-arena-duel"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="verdict-a_better"]')).not.toBeNull();
  });

  it.each(["wave_complete", "no_pairs_left"] as const)(
    "Check again after %s -> practice_exhausted (and initial 503) always passes free_play=true",
    async (stopMode) => {
      const nextUrls: string[] = [];
      let freePlayAttempt = 0;

      global.fetch = jest.fn((input: RequestInfo | URL) => {
        const url = typeof input === "string" ? input : input.toString();
        if (url.includes("/api/admin/taste-arena/state")) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              user_id: 1,
              clover: makeClover(1, 20),
              wallet: {
                rate_cents: 0,
                earned_today_cents: 0,
                unpaid_balance_cents: 0,
                lifetime_paid_cents: 0,
                recent_payouts: [],
              },
              is_owner: true,
              has_previous_duel: false,
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        if (url.includes("/api/admin/taste-arena/next-duel")) {
          nextUrls.push(url);
          if (url.includes("free_play=true")) {
            freePlayAttempt += 1;
            if (freePlayAttempt === 1) {
              return Promise.resolve({
                ok: false,
                status: 503,
                json: async () => ({ detail: "temporary outage" }),
                text: async () => "temporary outage",
              } as unknown as Response);
            }
            if (freePlayAttempt === 2) {
              return Promise.resolve({
                ok: true,
                status: 200,
                json: async () => ({
                  duel_id: "stop_empty_practice",
                  card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
                  card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
                  deck: {
                    mode: "practice_exhausted",
                    wave_label: "Open Practice",
                    batch_id: null,
                    batch_label: "Open Practice · No eligible pairs left",
                    completed_cards: null,
                    answered_cards: null,
                    offered_unanswered_cards: null,
                    unpaired_cards: null,
                    total_cards: null,
                    remaining_cards: 0,
                    all_answered: false,
                    no_pairs_available: true,
                    wave_complete: false,
                  },
                }),
                text: async () => "{}",
              } as unknown as Response);
            }
            return Promise.resolve({
              ok: true,
              status: 200,
              json: async () => ({
                duel_id: "duel_replenished_practice",
                card_a: cardA,
                card_b: cardB,
                deck: {
                  mode: "live_pool",
                  wave_label: null,
                  batch_id: null,
                  batch_label: "Open Practice · Live Markets",
                  completed_cards: null,
                  total_cards: null,
                  remaining_cards: null,
                  wave_complete: false,
                },
              }),
              text: async () => "{}",
            } as unknown as Response);
          }
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              duel_id: `stop_${stopMode}`,
              card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
              card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
              deck: {
                mode: stopMode,
                wave_label: "Wave 9",
                batch_id: null,
                batch_label: stopMode === "wave_complete" ? "Wave 9 Complete" : "Wave 9 · No pairs left",
                completed_cards: 50,
                answered_cards: 50,
                offered_unanswered_cards: 0,
                unpaired_cards: 0,
                total_cards: 50,
                remaining_cards: 0,
                all_answered: stopMode === "wave_complete",
                no_pairs_available: stopMode === "no_pairs_left",
                wave_complete: stopMode === "wave_complete",
              },
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        return Promise.resolve({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as unknown as Response);
      }) as unknown as typeof fetch;

      const flush = async () => {
        for (let i = 0; i < 6; i++) {
          await act(async () => {
            await Promise.resolve();
          });
        }
      };

      await renderNode(<TasteArenaPage />);
      await flush();

      const stopTestId = stopMode === "wave_complete" ? "arena-wave-complete" : "arena-no-pairs-left";
      expect(container.querySelector(`[data-testid="${stopTestId}"]`)).not.toBeNull();

      // 1st click: 503 keeps the wave stop card visible.
      await act(async () => {
        (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
      });
      await flush();
      expect(container.querySelector(`[data-testid="${stopTestId}"]`)).not.toBeNull();

      // 2nd click: 200 practice_exhausted renders arena-practice-exhausted.
      await act(async () => {
        (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
      });
      await flush();
      expect(container.querySelector('[data-testid="arena-practice-exhausted"]')).not.toBeNull();

      // 3rd click ("Check again"): MUST send ?free_play=true and render Practice duel!
      await act(async () => {
        (container.querySelector('[data-testid="practice-retry-btn"]') as HTMLButtonElement).click();
      });
      await flush();
      expect(container.querySelector('[data-testid="arena-open-practice-pill"]')).not.toBeNull();
      expect(container.querySelector('[data-testid="taste-arena-duel"]')).not.toBeNull();
      expect(nextUrls.length).toBe(4);
      expect(nextUrls[1]).toContain("free_play=true");
      expect(nextUrls[2]).toContain("free_play=true");
      expect(nextUrls[3]).toContain("free_play=true");
    }
  );

  it("toggles the How it works explainer guide and shows clear Wave complete waiting copy", async () => {
    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user_id: 1,
            clover: makeClover(2, 145),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
            is_owner: true,
            has_previous_duel: false,
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: "stop_wave_complete",
            card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
            card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
            deck: {
              mode: "wave_complete",
              wave_label: "Wave 9",
              batch_id: null,
              batch_label: "Wave 9 Complete",
              completed_cards: 100,
              answered_cards: 100,
              total_cards: 100,
              remaining_cards: 0,
              all_answered: true,
              no_pairs_available: false,
              wave_complete: true,
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as unknown as Response);
    }) as unknown as typeof fetch;

    const flush = async () => {
      for (let i = 0; i < 6; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    await renderNode(<TasteArenaPage />);
    await flush();

    // Wave complete waiting copy
    const waveCard = container.querySelector('[data-testid="arena-wave-complete"]');
    expect(waveCard).not.toBeNull();
    expect(waveCard?.textContent).toContain("You answered all 100 staged cards in this wave.");
    expect(waveCard?.textContent).toContain(
      "Tap Check for new wave to look for the next staged wave — or practice on live markets in the meantime.",
    );
    expect(waveCard?.textContent).not.toContain("will appear here automatically");
    expect(container.querySelector('[data-testid="wave-complete-check-new-btn"]')).not.toBeNull();

    // How it works toggle closed by default
    expect(container.querySelector('[data-testid="arena-how-it-works-panel"]')).toBeNull();
    const toggleBtn = container.querySelector('[data-testid="arena-how-it-works-btn"]') as HTMLButtonElement;
    expect(toggleBtn).not.toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");

    await act(async () => {
      toggleBtn.click();
    });
    const panel = container.querySelector('[data-testid="arena-how-it-works-panel"]');
    expect(panel).not.toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
    expect(panel?.textContent).toContain("Play both cards first:");
    expect(panel?.textContent).toContain("Pick which card belongs higher:");
    expect(panel?.textContent).toContain("Waves, Live Practice & Rewards:");
    expect(panel?.textContent).toContain("Practice on live markets");
    expect(panel?.textContent?.toLowerCase()).not.toContain("question");

    await act(async () => {
      (container.querySelector('[data-testid="arena-how-it-works-close"]') as HTMLButtonElement).click();
    });
    expect(container.querySelector('[data-testid="arena-how-it-works-panel"]')).toBeNull();
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");
  });

  it("refetches without free_play when clicking Check for new wave and surfaces a newly staged wave", async () => {
    const nextUrls: string[] = [];
    let callCount = 0;

    globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/admin/taste-arena/state")) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            user_id: 1,
            clover: makeClover(2, 145),
            wallet: {
              rate_cents: 0,
              earned_today_cents: 0,
              unpaid_balance_cents: 0,
              lifetime_paid_cents: 0,
              recent_payouts: [],
            },
            is_owner: true,
            has_previous_duel: false,
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      if (url.includes("/api/admin/taste-arena/next-duel")) {
        nextUrls.push(url);
        callCount += 1;
        if (callCount === 1) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({
              duel_id: "stop_wave_complete",
              card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
              card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
              deck: {
                mode: "wave_complete",
                wave_label: "Wave 9",
                batch_id: null,
                batch_label: "Wave 9 Complete",
                completed_cards: 100,
                answered_cards: 100,
                total_cards: 100,
                remaining_cards: 0,
                all_answered: true,
                no_pairs_available: false,
                wave_complete: true,
              },
            }),
            text: async () => "{}",
          } as unknown as Response);
        }
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            duel_id: "duel_wave_10_start",
            card_a: cardA,
            card_b: cardB,
            deck: {
              mode: "staged_wave",
              wave_label: "Wave 10",
              batch_id: "label-drafts-w10",
              batch_label: "Wave 10 · Blind Cards",
              completed_cards: 0,
              answered_cards: 0,
              total_cards: 100,
              remaining_cards: 100,
              wave_complete: false,
            },
          }),
          text: async () => "{}",
        } as unknown as Response);
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as unknown as Response);
    }) as unknown as typeof fetch;

    const flush = async () => {
      for (let i = 0; i < 6; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    await renderNode(<TasteArenaPage />);
    await flush();

    expect(container.querySelector('[data-testid="arena-wave-complete"]')).not.toBeNull();
    expect(nextUrls).toHaveLength(1);

    await act(async () => {
      (container.querySelector('[data-testid="wave-complete-check-new-btn"]') as HTMLButtonElement).click();
    });
    await flush();

    expect(nextUrls).toHaveLength(2);
    expect(nextUrls[1]).not.toContain("free_play=true");
    expect(container.querySelector('[data-testid="arena-wave-complete"]')).toBeNull();
    expect(container.querySelector('[data-testid="arena-wave-progress"]')?.textContent).toContain("Wave 10");
    expect(container.querySelector('[data-testid="taste-arena-duel"]')).not.toBeNull();
  });

  it("cancels sticky Practice intent when Check for new wave succeeds directly or after an empty check, and keeps Retry/intentional Practice on free_play", async () => {
    const flush = async () => {
      for (let i = 0; i < 8; i++) {
        await act(async () => {
          await Promise.resolve();
        });
      }
    };

    const makeStopWave = (label = "Wave 9") => ({
      duel_id: "stop_wave_complete",
      card_a: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
      card_b: { id: 0, title: "", category: "", date_line: "", kind: "binary", options: [] },
      deck: {
        mode: "wave_complete",
        wave_label: label,
        batch_id: null,
        batch_label: `${label} Complete`,
        completed_cards: 100,
        answered_cards: 100,
        total_cards: 100,
        remaining_cards: 0,
        all_answered: true,
        no_pairs_available: false,
        wave_complete: true,
      },
    });

    const makeStagedDuel = (id: string) => ({
      duel_id: id,
      card_a: cardA,
      card_b: cardB,
      deck: {
        mode: "staged_wave",
        wave_label: "Wave 10",
        batch_id: "label-drafts-w10",
        batch_label: "Wave 10 · Blind Cards",
        completed_cards: 0,
        answered_cards: 0,
        total_cards: 100,
        remaining_cards: 100,
        wave_complete: false,
      },
    });

    const makePracticeDuel = (id: string) => ({
      duel_id: id,
      card_a: cardA,
      card_b: cardB,
      deck: {
        mode: "live_pool",
        wave_label: null,
        batch_id: null,
        batch_label: "Open Practice · Live Markets",
        completed_cards: null,
        total_cards: null,
        remaining_cards: null,
        wave_complete: false,
      },
    });

    const stateRes = {
      user_id: 1,
      clover: makeClover(2, 145),
      wallet: {
        rate_cents: 0,
        earned_today_cents: 0,
        unpaid_balance_cents: 0,
        lifetime_paid_cents: 0,
        recent_payouts: [],
      },
      is_owner: true,
      has_previous_duel: false,
    };

    const runScenario = async (
      nextResponses: Array<{ status: number; body: unknown }>,
      steps: (nextUrls: string[]) => Promise<void>,
    ) => {
      const nextUrls: string[] = [];
      let idx = 0;
      globalThis.fetch = jest.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/admin/taste-arena/state")) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => stateRes,
            text: async () => "{}",
          } as unknown as Response);
        }
        if (url.includes("/api/admin/taste-arena/turn")) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => sampleResult,
            text: async () => "{}",
          } as unknown as Response);
        }
        if (url.includes("/api/admin/taste-arena/next-duel")) {
          nextUrls.push(url);
          const item = nextResponses[Math.min(idx++, nextResponses.length - 1)];
          return Promise.resolve({
            ok: item.status >= 200 && item.status < 300,
            status: item.status,
            json: async () => item.body,
            text: async () => JSON.stringify(item.body),
          } as unknown as Response);
        }
        return Promise.resolve({ ok: true, status: 200, json: async () => ({}), text: async () => "{}" } as unknown as Response);
      }) as unknown as typeof fetch;

      await renderNode(<TasteArenaPage />);
      await flush();
      await steps(nextUrls);
      await act(async () => {
        root.unmount();
      });
      root = createRoot(container);
    };

    // Case A: Wave complete -> Practice 503 -> Check loads staged -> save duel 1 -> Next omits free_play
    await runScenario(
      [
        { status: 200, body: makeStopWave() },
        { status: 503, body: { detail: "outage" } },
        { status: 200, body: makeStagedDuel("duel_w10_1") },
        { status: 200, body: makeStagedDuel("duel_w10_2") },
      ],
      async (nextUrls) => {
        await act(async () => {
          (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="wave-complete-check-new-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        expect(nextUrls).toHaveLength(4);
        expect(nextUrls[1]).toContain("free_play=true");
        expect(nextUrls[2]).not.toContain("free_play=true");
        expect(nextUrls[3]).not.toContain("free_play=true");
      },
    );

    // Case B: Wave complete -> Practice 503 -> 1st Check returns wave_complete -> 2nd Check loads staged -> save -> Next omits free_play
    await runScenario(
      [
        { status: 200, body: makeStopWave() },
        { status: 503, body: { detail: "outage" } },
        { status: 200, body: makeStopWave("Wave 9") },
        { status: 200, body: makeStagedDuel("duel_w10_a") },
        { status: 200, body: makeStagedDuel("duel_w10_b") },
      ],
      async (nextUrls) => {
        await act(async () => {
          (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="wave-complete-check-new-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        expect(container.querySelector('[data-testid="arena-wave-complete"]')).not.toBeNull();
        await act(async () => {
          (container.querySelector('[data-testid="wave-complete-check-new-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="verdict-b_better"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        expect(nextUrls).toHaveLength(5);
        expect(nextUrls[1]).toContain("free_play=true");
        expect(nextUrls[2]).not.toContain("free_play=true");
        expect(nextUrls[3]).not.toContain("free_play=true");
        expect(nextUrls[4]).not.toContain("free_play=true");
      },
    );

    // Case C: Control — intentional Practice (200) keeps subsequent Next on free_play=true
    await runScenario(
      [
        { status: 200, body: makeStopWave() },
        { status: 200, body: makePracticeDuel("duel_p1") },
        { status: 200, body: makePracticeDuel("duel_p2") },
      ],
      async (nextUrls) => {
        await act(async () => {
          (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        expect(nextUrls).toHaveLength(3);
        expect(nextUrls[1]).toContain("free_play=true");
        expect(nextUrls[2]).toContain("free_play=true");
      },
    );

    // Case D: Control — Practice 503 then retry via Practice button stays on free_play=true and subsequent Next stays free_play=true
    await runScenario(
      [
        { status: 200, body: makeStopWave() },
        { status: 503, body: { detail: "outage" } },
        { status: 200, body: makePracticeDuel("duel_r1") },
        { status: 200, body: makePracticeDuel("duel_r2") },
      ],
      async (nextUrls) => {
        await act(async () => {
          (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="practice-live-markets-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="verdict-a_better"]') as HTMLButtonElement).click();
        });
        await flush();
        await act(async () => {
          (container.querySelector('[data-testid="next-duel-btn"]') as HTMLButtonElement).click();
        });
        await flush();
        expect(nextUrls).toHaveLength(4);
        expect(nextUrls[1]).toContain("free_play=true");
        expect(nextUrls[2]).toContain("free_play=true");
        expect(nextUrls[3]).toContain("free_play=true");
      },
    );
  });
});
