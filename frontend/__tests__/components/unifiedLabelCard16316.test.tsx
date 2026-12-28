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
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-22T12:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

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
      expect(view.container.textContent).toMatch(/May 15, 2027|15 May 2027/);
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
        { label: "Telecommunications", percent: 0 },
      ],
      footer_note: "Harbor Song holds the festival edge.",
      outcomes: ["Pine Ridge", "Harbor Song", "Paper Lanterns", "Telecommunications"],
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
      const lastOptBtn = view.container.querySelector('[data-testid="label-game-option-3"]')!;
      expect(lastOptBtn.className).toContain("min-w-0");
      expect(lastOptBtn.innerHTML).toContain("[overflow-wrap:anywhere]");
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

  test("consecutive variants sharing identical face text reset immediately when footer_note, percent, or itemKey differs", async () => {
    const view = mountCard();
    const base: KeepFixDropCardData = {
      title: "Same subtitle line.",
      headline: "Same headline question?",
      source: "guess",
      category: "Sports",
      date_line: "2027-08-01",
      layout: "rows",
      preview_rows: [
        { label: "Alpha FC", percent: 55 },
        { label: "Beta SC", percent: 45 },
      ],
      footer_note: "First reveal footer.",
      outcomes: ["Alpha FC", "Beta SC"],
      what_to_check: ["Check clarity."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={base}
        />,
      );
      // Play card 1 -> revealed
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-0"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).not.toBeNull();
      expect(view.container.textContent).toContain("First reveal footer.");

      // Variant differing ONLY in footer_note -> must start face down immediately
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={{ ...base, footer_note: "Second reveal footer." }}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-front-face"]')).not.toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).toBeNull();
      expect(view.container.textContent).not.toContain("Second reveal footer.");
      expect(view.container.textContent).not.toContain("55%");

      // Peek variant 2, then move to variant 3 differing ONLY in percents
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).not.toBeNull();

      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={{
            ...base,
            footer_note: "Second reveal footer.",
            preview_rows: [
              { label: "Alpha FC", percent: 38 },
              { label: "Beta SC", percent: 62 },
            ],
          }}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-front-face"]')).not.toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).toBeNull();
      expect(view.container.textContent).not.toContain("38%");
      expect(view.container.textContent).not.toContain("62%");

      // Peek variant 3, then move to distinct itemKey with identical card fields
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).not.toBeNull();

      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          itemKey="draft-second-id"
          card={{
            ...base,
            footer_note: "Second reveal footer.",
            preview_rows: [
              { label: "Alpha FC", percent: 38 },
              { label: "Beta SC", percent: 62 },
            ],
          }}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-front-face"]')).not.toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).toBeNull();
    } finally {
      await view.unmount();
    }
  });

  test("four-number and chance slider cards render their native controls and score accurately", async () => {
    const view = mountCard();
    const fourCard: KeepFixDropCardData = {
      title: "Pick the world's number.",
      headline: "What chance do the Harbor Owls reach finals?",
      source: "guess",
      category: "Sports",
      date_line: "2027-04-10",
      layout: "rows",
      preview_rows: [
        { label: "What the player does", percent: null, display_value: "20% · 40% · 60% · 80%" },
        { label: "The answer", percent: 60, display_value: null },
      ],
      footer_note: "Four-number reveal note.",
      outcomes: ["What the player does", "The answer"],
      what_to_check: ["Check clarity."],
    };

    const sliderCard: KeepFixDropCardData = {
      title: "Slide to guess.",
      headline: "How likely is a late spring frost?",
      source: "guess",
      category: "Weather",
      date_line: "2027-04-20",
      layout: "rows",
      preview_rows: [
        { label: "What the player does", percent: null, display_value: "Slide 0–100%" },
        { label: "The answer", percent: 35, display_value: null },
      ],
      footer_note: "Slider reveal note.",
      outcomes: ["What the player does", "The answer"],
      what_to_check: ["Check clarity."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={fourCard}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-four"]')).not.toBeNull();
      expect(view.container.textContent).toContain("One of these four is what the world says.");
      expect(view.container.textContent).not.toContain("Four-number reveal note.");

      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-four-option-2"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("right");
      expect(view.container.textContent).toContain("60%");
      expect(view.container.textContent).toContain("Four-number reveal note.");

      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={sliderCard}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-chance"]')).not.toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-slider"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("35%");
      expect(view.container.textContent).not.toContain("Slider reveal note.");

      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-slider-lock"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-slider-miss"]')?.textContent).toContain("15 points away");
      expect(view.container.textContent).toContain("35%");
      expect(view.container.textContent).toContain("Slider reveal note.");
    } finally {
      await view.unmount();
    }
  });

  test("side answer of exactly 50 credits Below 50% (matching engine.ts)", async () => {
    const view = mountCard();
    const side50: KeepFixDropCardData = {
      title: "Coin flip line.",
      headline: "River City wins opener",
      source: "guess",
      category: "Sports",
      date_line: "2027-06-30",
      layout: "rows",
      preview_rows: [
        { label: "What the player does", percent: null, display_value: "Higher or lower than 50%" },
        { label: "The answer", percent: 50, display_value: null },
      ],
      footer_note: "Even odds.",
      outcomes: ["What the player does", "The answer"],
      what_to_check: ["Check clarity."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={side50}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-game-side"]')).not.toBeNull();
      expect(view.container.textContent).not.toContain("Even odds.");

      // Above 50% must miss on exact 50
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-side-above"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("wrong");

      // Hide and tap Below 50% -> must win on exact 50
      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-side-below"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("right");
    } finally {
      await view.unmount();
    }
  });

  test("tied versus options credit only the first maximum; unresolved drafts and empty singles avoid fake verdicts/blank peeks", async () => {
    const view = mountCard();
    const tiedCard: KeepFixDropCardData = {
      title: "Tie test.",
      headline: "Which option comes first in engine.ts?",
      source: "guess",
      category: "Sports",
      date_line: "2027-07-01",
      layout: "rows",
      preview_rows: [
        { label: "First Side", percent: 57 },
        { label: "Second Side", percent: 57 },
      ],
      footer_note: "Both rounded to 57.",
      outcomes: ["First Side", "Second Side"],
      what_to_check: ["Check clarity."],
    };

    const unresolvedCard: KeepFixDropCardData = {
      title: "Draft with no numbers.",
      headline: "Unresolved draft matchup?",
      source: "guess",
      category: "Sports",
      date_line: "2027-07-02",
      layout: "rows",
      preview_rows: [
        { label: "Option A", percent: null, display_value: "Unresolved option" },
        { label: "Option B", percent: null, display_value: "Unresolved option" },
      ],
      footer_note: "Draft note.",
      outcomes: ["Option A", "Option B"],
      what_to_check: ["Check clarity."],
    };

    const emptySingleCard: KeepFixDropCardData = {
      title: "No rows or footer.",
      headline: "Bare game single card",
      source: "guess",
      category: "Sports",
      date_line: "2027-07-03",
      layout: "rows",
      preview_rows: [],
      footer_note: null,
      outcomes: [],
      what_to_check: ["Check clarity."],
    };

    try {
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={tiedCard}
        />,
      );
      // Second tied option must lose (first maximum wins, matching engine.ts)
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-1"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("wrong");

      await act(async () => {
        (view.container.querySelector('[data-testid="label-card-peek-toggle"]') as HTMLButtonElement).click();
      });
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-0"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')?.getAttribute("data-outcome")).toBe("right");

      // Unresolved draft -> no verdict mark
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={unresolvedCard}
        />,
      );
      await act(async () => {
        (view.container.querySelector('[data-testid="label-game-option-0"]') as HTMLButtonElement).click();
      });
      expect(view.container.querySelector('[data-testid="label-game-verdict"]')).toBeNull();
      expect(view.container.textContent).toContain("Draft note.");

      // Empty single card -> no Peek reveal and no fake Below/Above 50% buttons
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this game card?"
          card={emptySingleCard}
        />,
      );
      expect(view.container.querySelector('[data-testid="label-card-peek-toggle"]')).toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-side"]')).toBeNull();
      expect(view.container.querySelector('[data-testid="label-game-reveal-face"]')).toBeNull();
    } finally {
      await view.unmount();
    }
  });

  test.each(["Super Bowl", "Oscars", "NFL Playoffs", "PGA opener"])(
    "#12288 shows the %s capture time as a snapshot at 390px",
    async (headline) => {
      const view = mountCard();
      const viewport = jest.replaceProperty(window, "innerWidth", 390);
      view.container.style.width = `${window.innerWidth}px`;
      // This is the date_line from the synthetic flagship replay in Pacific time.
      const captured = "As it looked Jan 8, 2032 · 12:00 PM PT";
      const card: KeepFixDropCardData = {
        title: "Five markets",
        headline,
        source: "discover",
        category: "Synthetic collection",
        date_line: captured,
        layout: "rows",
        preview_rows: [{ label: "Pilot field · Harbor", percent: 38 }],
        outcomes: ["Pilot field · Harbor"],
        footer_note: null,
        what_to_check: [],
      };

      try {
        await view.render(
          <UnifiedLabelCard
            kind="keep_fix_drop"
            prompt="Great, keep, fix, dull, or drop this card?"
            card={card}
          />,
        );

        const face = view.container.querySelector('[data-testid="label-discover-face-card"]');
        expect(face?.querySelector("h2")?.textContent).toBe(headline);
        expect(face?.textContent).toContain(captured);
        expect(face?.textContent).not.toMatch(/\bResolves\b/i);
      } finally {
        viewport.restore();
        await view.unmount();
      }
    },
  );

  test("source=discover puts headline question bold above title subtext, drops admin chrome, and wraps long labels at 320px", async () => {
    const view = mountCard();
    const discoverCard: KeepFixDropCardData = {
      title: "Pilot opens in three coastal towns next quarter.",
      headline: "Will Northbridge Lab launch its new ferry pass?",
      source: "discover",
      category: "Economics",
      date_line: "2027-09-01",
      layout: "binary",
      preview_rows: [
        { label: "Yes", percent: 72 },
        { label: "Telecommunications", percent: 28 },
      ],
      footer_note: "Updates hourly from open markets.",
      outcomes: ["Yes", "Telecommunications"],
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
      expect(view.container.textContent).toMatch(/Resolves (?:Sep 1, 2027|1 Sept? 2027)/);
      const h2 = view.container.querySelector('[data-testid="label-discover-face-card"] h2')!;
      const sub = view.container.querySelector('[data-testid="label-discover-face-card"] p')!;
      expect(h2.textContent).toBe("Will Northbridge Lab launch its new ferry pass?");
      expect(sub.textContent).toBe("Pilot opens in three coastal towns next quarter.");
      expect(view.container.textContent).toContain("72%");
      expect(view.container.textContent).toContain("Telecommunications 28%");
      expect(view.container.innerHTML).toContain("[overflow-wrap:anywhere]");
      expect(view.container.innerHTML).toContain("flex-wrap");
      expect(view.container.textContent).toContain("Updates hourly from open markets.");

      // Bars layout renders <1% properly and preserves Final prefix
      await view.render(
        <UnifiedLabelCard
          kind="keep_fix_drop"
          prompt="Great, keep, fix, dull, or drop this card?"
          card={{
            ...discoverCard,
            headline: null,
            title: "Harbor shuttle ridership award",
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
