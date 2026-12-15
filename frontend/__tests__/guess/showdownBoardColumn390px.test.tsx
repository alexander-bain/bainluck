import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ShowdownBoard } from "@/app/guess/showdown/ShowdownSharedResult";

describe("ShowdownBoard 390px Player column width", () => {
  it("keeps fixed numeric columns compact on mobile so Player has room in a 5-column reveal", () => {
    const html = renderToStaticMarkup(
      <ShowdownBoard
        title="After card 1"
        seats={[
          { name: "Player 4821", isLuck: false, misses: [18] },
          { name: "Devon", isLuck: false, misses: [28] },
          { name: "Pure Luck", isLuck: true, misses: [14] },
        ]}
        chances={[0.54, 0.16, 0.3]}
        secondChances={[0.24, 0.44, 0.32]}
        before={[0.34, 0.26, 0.18]}
        beforeSecond={[0.33, 0.34, 0.2]}
        said={[52, 96, 41]}
        cardsRemain={true}
      />
    );

    expect(html).toContain("whitespace-nowrap\">Player</th>");
    expect(html).toContain('class="w-[56px] sm:w-20"');
    expect(html).toContain('class="w-[62px] sm:w-20"');
    expect(html).toContain("0 won");
    expect(html).toContain("Smaller miss is better");
    expect(html).toContain('text-xs font-normal text-text-secondary"><span class="whitespace-nowrap">off by 18</span>');
    expect(html).toContain("text-[11px] sm:text-xs font-normal text-text-primary");
  });
});
