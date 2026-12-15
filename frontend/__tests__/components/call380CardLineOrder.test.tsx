/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import UnifiedLabelCard from "@/components/admin/UnifiedLabelCard";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("Call 380 item 2 (#15876): labeling card puts market name first, game prompt first", () => {
  test("market card draws title first in bold and caption second; game card keeps prompt first", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    try {
      await act(async () => {
        root.render(
          <div>
            <section data-testid="market-label-card">
              <UnifiedLabelCard
                kind="keep_fix_drop"
                prompt="Should a reader see this card as-is, fix a detail, or drop it?"
                card={{
                  title: "Meadowlark County Annual Snowfall Winner",
                  headline: "North Ridge leads at 58%; resolves end of season",
                  source: "polymarket, kalshi",
                  category: "Weather",
                  date_line: "Season Finals",
                  layout: "binary",
                  preview_rows: [
                    { label: "Yes", percent: 58 },
                    { label: "No", percent: 42 },
                  ],
                  outcomes: ["Yes", "No"],
                  what_to_check: ["Check whether a reader can scan this quickly."],
                }}
              />
            </section>
            <section data-testid="game-label-card">
              <UnifiedLabelCard
                kind="keep_fix_drop"
                prompt="Keep, fix, or drop this game card?"
                card={{
                  title: "Settled by official league standings at end of season.",
                  headline: "Harbor Falcons clinch the regional championship",
                  source: "guess_rodeo:machine",
                  category: "Rodeo · Sports",
                  date_line: "srv-101 · machine candidate",
                  layout: "rows",
                  preview_rows: [{ label: "The answer", percent: 61 }],
                  outcomes: ["The answer"],
                  what_to_check: ["Check whether the statement is clear."],
                }}
              />
            </section>
          </div>,
        );
      });

      const marketCard = container.querySelector('[data-testid="market-label-card"]')!;
      const marketHeadings = Array.from(marketCard.querySelectorAll("h2"));
      const marketBody = marketHeadings[1];
      const marketSub = marketCard.querySelector("p");
      expect(marketBody.textContent).toBe("Meadowlark County Annual Snowfall Winner");
      expect(marketBody.className).toContain("font-bold");
      expect(marketSub?.textContent).toBe("North Ridge leads at 58%; resolves end of season");
      expect(
        Boolean(marketBody.compareDocumentPosition(marketSub!) & Node.DOCUMENT_POSITION_FOLLOWING),
      ).toBe(true);

      const gameCard = container.querySelector('[data-testid="game-label-card"]')!;
      const gameHeadings = Array.from(gameCard.querySelectorAll("h2"));
      const gameBody = gameHeadings[1];
      const gameSub = gameCard.querySelector("p");
      expect(gameBody.textContent).toBe(
        "Harbor Falcons clinch the regional championship",
      );
      expect(gameBody.className).toContain("font-bold");
      expect(gameSub?.textContent).toBe("Settled by official league standings at end of season.");
      expect(
        Boolean(gameBody.compareDocumentPosition(gameSub!) & Node.DOCUMENT_POSITION_FOLLOWING),
      ).toBe(true);
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
