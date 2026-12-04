/**
 * #14346 (Decision 548: A) — Your Interests: More · Normal · Less · Hide.
 */

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { mergeInterests } from "@/lib/categoryInterests";
import {
  INTEREST_LEVELS,
  getInterestLabel,
  getLevelLabel,
  isChosenLevel,
  stepDown,
  stepUp,
} from "@/hooks/useCategoryInterests";
import EndOfFeedCard from "@/components/discover/EndOfFeedCard";

describe("#14346 More / Normal / Less / Hide contracts", () => {
  it("exposes the four-tier scale and steps safely without auto-hiding", () => {
    expect(INTEREST_LEVELS).toEqual([-1.0, 0.1, 0.3, 1.0]);
    expect(getLevelLabel(1.0)).toBe("More");
    expect(getLevelLabel(0.3)).toBe("Normal");
    expect(getLevelLabel(0.1)).toBe("Less");
    expect(getLevelLabel(0)).toBe("Less");
    expect(getLevelLabel(-1.0)).toBe("Hide");
    expect(getInterestLabel(undefined)).toBe("Not set");

    expect(stepUp(-1.0)).toBe(0.1);
    expect(stepUp(0)).toBe(0.3);
    expect(stepUp(0.1)).toBe(0.3);
    expect(stepUp(0.3)).toBe(1.0);
    expect(stepDown(1.0)).toBe(0.3);
    expect(stepDown(0.3)).toBe(0.1);
    // Thumbs down never auto-hides to -1.0
    expect(stepDown(0.1)).toBe(0.1);
    expect(stepDown(0)).toBe(0.1);

    expect(isChosenLevel(0, 0.1)).toBe(true);
    expect(isChosenLevel(0, -1.0)).toBe(false);
    expect(isChosenLevel(-1.0, -1.0)).toBe(true);
  });

  it("mergeInterests preserves explicit Hide (-1.0) when the other map lacks the key", () => {
    expect(mergeInterests({ baseball: -1.0 }, {})).toEqual({ baseball: -1.0 });
    expect(mergeInterests({}, { baseball: -1.0 })).toEqual({ baseball: -1.0 });
    // Max still wins when the other side set a higher preference
    expect(mergeInterests({ baseball: -1.0 }, { baseball: 0.3 })).toEqual({
      baseball: 0.3,
    });
  });

  it("EndOfFeedCard displays the hidden-sports notice with a Preferences link when present", () => {
    const html = renderToStaticMarkup(
      React.createElement(EndOfFeedCard, {
        count: 0,
        onRefresh: () => {},
        hiddenSportsNotice: "Some sports are hidden on Discover.",
      }),
    );
    expect(html).toContain("Some sports are hidden on Discover.");
    expect(html).toContain("/preferences");
    expect(html).toContain("Review Your Interests");
  });
});
