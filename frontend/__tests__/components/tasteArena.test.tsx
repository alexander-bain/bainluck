/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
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
});
