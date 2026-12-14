import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { ShowdownBoard } from "@/app/guess/showdown/ShowdownSharedResult";

describe("ShowdownBoard 390px Player column width", () => {
  it("keeps fixed numeric columns compact on mobile so Player has room in a 5-column reveal", () => {
    const html = renderToStaticMarkup(
      <ShowdownBoard
        title="After card 1"
        seats={[
          { name: "Maya", isLuck: false, misses: [3] },
          { name: "Devon", isLuck: false, misses: [8] },
          { name: "Pure Luck", isLuck: true, misses: [14] },
        ]}
        chances={[0.55, 0.25, 0.2]}
        secondChances={[0.25, 0.45, 0.3]}
        before={[0.34, 0.33, 0.33]}
        beforeSecond={[0.33, 0.34, 0.33]}
        said={[52, 47, 41]}
        cardsRemain={true}
      />
    );

    expect(html).toContain("whitespace-nowrap\">Player</th>");
    expect(html).toContain('class="w-[58px] sm:w-20"');
    expect(html).toContain('class="w-[54px] sm:w-16"');
  });
});
