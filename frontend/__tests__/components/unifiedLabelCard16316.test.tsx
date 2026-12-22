/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot } from "react-dom/client";
import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";
import type {
  ClaimTruthCardData,
  ComparePairCardData,
  KeepFixDropCardData,
} from "@/lib/ranking/unifiedLabelSession";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mountCard() {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  return {
    container,
    async render(node: React.ReactElement) {
      await act(async () => {
        root.render(node);
      });
    },
    async unmount() {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    },
  };
}

describe("#16316 playable Game and Discover card faces in UnifiedLabelCard", () => {
  test("versus game card hides spoilers pre-play, shows 'or' divider, plays to reveal with verdict, and Peek omits verdict", async () => {
    const view = mountCard();
    const versusCard: KeepFixDropCardData = {
      title: "Settled by official league standings.",
      headline: "Which club is more likely to lift the trophy?",
      source: "guess",
      category: "Sports · Soccer",
      date_line: "2027-05-15",
      layout: "rows",
      preview_rows: [
        { label: "Harbor United", percent: 58 },
        { label: "Maple Rovers", percent: 24 },
      ],
      footer_note: "Reveal context: Harbor United leads by 34 points.",
      outcomes: ["Harbor United", "Maple Rovers"],
      what_to_check: ["Research instruction that must not appear inside the card."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={versusCard}
        />,
      );

      expect(view.container.querySelector('[data-testid="label-playable-game-card"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("Card check");
      expect(view.container.textContent).not.toContain("Research instruction that must not appear");
      expect(view.container.textContent).not.toContain("58%");
      expect(view.container.textContent).not.toContain("24%");
      expect(view.container.textContent).not.toContain("Reveal context:");
      expect(view.container.textContent).toContain("May 15, 2027");
      expect(view.container.querySelector('[data-testid="label-game-versus"]')).not.toBeNull();
      expect(view.container.textContent).toContain("or");
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')).toBeNull();

      // Tap lower option -> reveals bars, percentages, Missed verdict, and footer_note
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-1"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).not.toBeNull();
      expect(view.container.textContent).toContain("58%");
      expect(view.container.textContent).toContain("24%");
      expect(view.container.textContent).toContain("Reveal context: Harbor United leads by 34 points.");
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("wrong");
      expect(view.container.textContent).toContain("Missed");

      // Hide reveal -> resets to front face
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-front-face"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("58%");

      // Tap winner -> Right call
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-0"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("right");
      expect(view.container.textContent).toContain("Right call");

      // Hide then Peek reveal -> shows bars + percentages + context with NO verdict mark
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).not.toBeNull();
      expect(view.container.textContent).toContain("58%");
      expect(view.container.textContent).toContain("Reveal context: Harbor United leads by 34 points.");
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')).toBeNull();
    } finally {
      await view.unmount();
    }
  });

  test("leader 4-way card uses 2x2 grid, sorts strongest-first on reveal, formats <1%, and resets on card change", async () => {
    const view = mountCard();
    const leaderCard: KeepFixDropCardData = {
      title: "Winner declared at end of festival.",
      headline: "Who is favored to win Best Short Film?",
      source: "guess_daily",
      category: "Entertainment",
      date_line: "Nov 12, 2027",
      layout: "rows",
      preview_rows: [
        { label: "Pine Ridge", percent: 18 },
        { label: "Harbor Song", percent: 47 },
        { label: "Paper Lanterns", percent: 35 },
        { label: "Quiet Station", percent: 0 },
      ],
      footer_note: "Harbor Song holds the festival edge.",
      outcomes: ["Pine Ridge", "Harbor Song", "Paper Lanterns", "Quiet Station"],
      what_to_check: ["Hidden admin instruction."],
    };

    const nextCard: KeepFixDropCardData = {
      title: "Second invented game card.",
      headline: "Will Cedar City open the river walk?",
      source: "guess",
      category: "Weather",
      date_line: "Dec 1, 2027",
      layout: "binary",
      preview_rows: [
        { label: "Yes", percent: 64 },
        { label: "No", percent: 36 },
      ],
      footer_note: "Second reveal note.",
      outcomes: ["Yes", "No"],
      what_to_check: ["Hidden admin instruction."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={leaderCard}
        />,
      );
      const grid = view.container.querySelector('[data-testid="label-game-leader"]');
      expect(grid).not.toBeNull();
      expect(grid?.className).toContain("grid-cols-2");
      expect(view.container.textContent).not.toContain("47%");
      expect(view.container.textContent).not.toContain("<1%");

      // Peek reveal sorts strongest first and renders <1% for 0
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      const revealText = view.container.querySelector('[data-testid="label-game-reveal-face"]')?.textContent ?? "";
      expect(revealText.indexOf("Harbor Song")).toBeLessThan(revealText.indexOf("Paper Lanterns"));
      expect(revealText.indexOf("Paper Lanterns")).toBeLessThan(revealText.indexOf("Pine Ridge"));
      expect(revealText).toContain("<1%");

      // Switch to next card -> must reset back to unrevealed front face
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={nextCard}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-front-face"]')).not.toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-binary"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("64%");
      expect(view.container.textContent).not.toContain("Second reveal note.");

      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-0"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("right");
      expect(view.container.textContent).toContain("64%");
    } finally {
      await view.unmount();
    }
  });

  test("single-answer game card hides The answer and percent until Below/Above 50% tap", async () => {
    const view = mountCard();
    const sideCard: KeepFixDropCardData = {
      title: "Settled at season close.",
      headline: "Maple Ferries reach 90% on-time arrival",
      source: "guess",
      category: "Economics",
      date_line: "2027-06-30",
      layout: "rows",
      preview_rows: [
        { label: "What the player does", percent: null, display_value: "Higher or lower than 50%" },
        { label: "The answer", percent: 62, display_value: null },
      ],
      footer_note: "Based on posted harbor logs.",
      outcomes: ["What the player does", "The answer"],
      what_to_check: ["Check clarity."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={sideCard}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-side"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("62%");
      expect(view.container.textContent).not.toContain("The answer");
      expect(view.container.textContent).not.toContain("Based on posted harbor logs.");

      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-side-above"]') as HTMLButtonElement).click();
      });
      expect(view.container.textContent).toContain("62%");
      expect(view.container.textContent).toContain("Right call");
      expect(view.container.textContent).toContain("Based on posted harbor logs.");
    } finally {
      await view.unmount();
    }
  });

  test("source=discover renders Discover visual grammar with no Card check chrome or research instructions", async () => {
    const view = mountCard();
    const discoverCard: KeepFixDropCardData = {
      title: "Will Northbridge Lab launch its new ferry pass?",
      headline: "Pilot opens in three coastal towns next quarter.",
      source: "discover",
      category: "Economics",
      date_line: "2027-09-01",
      layout: "binary",
      preview_rows: [
        { label: "Yes", percent: 72 },
        { label: "No", percent: 28 },
      ],
      footer_note: "Updates hourly from open markets.",
      outcomes: ["Yes", "No"],
      what_to_check: ["Would you want to see this card in Discover?"],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this card?"
          card={discoverCard}
        />,
      );

      expect(view.container.querySelector('[data-testid="label-discover-face-card"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("Card check");
      expect(view.container.textContent).not.toContain("Would you want to see this card in Discover?");
      expect(view.container.textContent).toContain("Resolves Sep 1, 2027");
      expect(view.container.textContent).toContain("Will Northbridge Lab launch its new ferry pass?");
      expect(view.container.textContent).toContain("72%");
      expect(view.container.textContent).toContain("No 28%");
      expect(view.container.textContent).toContain("Updates hourly from open markets.");

      // Also verify bars layout renders <1% properly
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this card?"
          card={{
            ...discoverCard,
            layout: "bars",
            date_line: "Final · Aug 10, 2026",
            preview_rows: [
              { label: "Harbor Line", percent: 99 },
              { label: "Bay Shuttle", percent: 0 },
            ],
          }}
        />,
      );
      expect(view.container.textContent).toContain("Final · Aug 10, 2026");
      expect(view.container.textContent).not.toContain("Resolves Final");
      expect(view.container.textContent).toContain("<1%");
    } finally {
      await view.unmount();
    }
  });

  test("claim_truth, compare_pair, and fun_pair keep existing card chrome unchanged", async () => {
    const view = mountCard();
    const claimCard: ClaimTruthCardData = {
      market_id: 901,
      title: "Invented Harbor Market",
      category: "Tech",
      date_line: "2027-03-01",
      outcomes: ["Yes", "No"],
      rules_note: "Counts official press release.",
      claim_text: "Opens before summer 2027.",
      what_to_check: ["Check the claim."],
    };
    const funPair: ComparePairCardData = {
      layout: "fun_pair",
      context_line: "Which is more surprising?",
      card_a: { label: "Card A", title: "Alpha event" },
      card_b: { label: "Card B", title: "Beta event" },
      what_to_check: ["Pick the livelier pair."],
    };

    try {
      await view.render(
        <UnifiedLabelCard kind="claim_truth" prompt="Is this claim true?" card={claimCard} />,
      );
      expect(view.container.textContent).toContain("Claim check");
      expect(view.container.textContent).toContain("Claim to check");

      await view.render(
        <UnifiedLabelCard kind="compare_pair" prompt="Which pair is better?" card={funPair} />,
      );
      expect(view.container.textContent).toContain("Fun pairings");
      expect(view.container.textContent).toContain("Alpha event");
      expect(view.container.textContent).toContain("Beta event");
    } finally {
      await view.unmount();
    }
  });
});
