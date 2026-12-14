import {
  buildGradePayload,
  cardKindLabel,
  extractOutcomeCounts,
  formatCardMetaLine,
  formatHeadlineShare,
  formatLeagueOrCategory,
  formatPassDay,
  groupLabel,
  keyToSearchEvalAction,
  orderedGroupEntries,
  visibleCardOutcomes,
} from "@/lib/searchEval";

describe("searchEval helpers (#15675 Calls 363 & 368)", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2025-12-14T20:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  test("buildGradePayload enforces Call 363 answer shape for pick, nothing_fits, and unclear", () => {
    expect(buildGradePayload("14", "pick", "event:402")).toEqual({
      item_key: "14",
      answer: "pick",
      chosen_card_id: "event:402",
    });

    expect(buildGradePayload("14", "nothing_fits", "event:402")).toEqual({
      item_key: "14",
      answer: "nothing_fits",
      chosen_card_id: null,
    });

    expect(buildGradePayload("14", "unclear")).toEqual({
      item_key: "14",
      answer: "unclear",
      chosen_card_id: null,
    });

    expect(() => buildGradePayload("14", "pick")).toThrow(
      "chosenCardId is required when answer is pick"
    );
  });

  test("card labels, league display names (zero raw sport keys), PT time/state, and outcome deduping", () => {
    expect(cardKindLabel({ kind: "team" })).toBe("Team");
    expect(cardKindLabel({ kind: "collection" })).toBe("Collection");
    expect(cardKindLabel({ kind: "event_concept" })).toBe("Tournament page");
    expect(cardKindLabel({ kind: "event" })).toBe("Game");
    expect(cardKindLabel({ kind: "market" })).toBe("Market");

    expect(formatLeagueOrCategory("basketball_nba")).toBe("NBA");
    expect(formatPassDay("2025-12-13")).toBe("Dec 13");

    const eventMeta = formatCardMetaLine({
      card_id: "event:1",
      kind: "event",
      id: 1,
      title: "Redwood Stags @ Meadowlark Owls",
      category: "basketball_nba",
      commence_time: "2025-12-14T23:30:00Z",
      status: "scheduled",
    });
    expect(eventMeta).toContain("NBA");
    expect(eventMeta).toContain("PT");
    expect(eventMeta).toContain("Scheduled");
    expect(eventMeta).not.toContain("basketball_nba");

    expect(
      visibleCardOutcomes({
        kind: "event",
        title: "Redwood Stags @ Meadowlark Owls",
        outcomes: ["Meadowlark Owls", "Redwood Stags"],
      })
    ).toEqual([]);

    expect(
      visibleCardOutcomes({
        kind: "market",
        title: "Meadowlark Cup Winner",
        outcomes: ["Meadowlark Owls", "Redwood Stags"],
      })
    ).toEqual(["Meadowlark Owls", "Redwood Stags"]);
  });

  test("keyToSearchEvalAction maps 1-6 within card count and n/c/u shortcuts", () => {
    expect(keyToSearchEvalAction("1", 4)).toEqual({ answer: "pick", cardIndex: 0 });
    expect(keyToSearchEvalAction("4", 4)).toEqual({ answer: "pick", cardIndex: 3 });
    expect(keyToSearchEvalAction("5", 4)).toBeNull();
    expect(keyToSearchEvalAction("7", 6)).toBeNull();
    expect(keyToSearchEvalAction("n", 0)).toEqual({ answer: "nothing_fits" });
    expect(keyToSearchEvalAction("C", 0)).toEqual({ answer: "unclear" });
    expect(keyToSearchEvalAction("u", 2)).toEqual({ answer: "unclear" });
  });

  test("extractOutcomeCounts, formatHeadlineShare, and orderedGroupEntries handle Call 368 outcomes", () => {
    expect(formatHeadlineShare(0, 0)).toBe("0%");
    expect(formatHeadlineShare(37, 50)).toBe("74%");
    expect(groupLabel("zero_result_repeated")).toBe("Repeated empty searches");

    expect(
      extractOutcomeCounts({
        right_first: 10,
        wrong_first: 3,
        nothing_shown_something_fit: 2,
        nothing_shown_nothing_fit: 4,
        unclear: 1,
        not_judged: 5,
      })
    ).toEqual({
      rightFirst: 10,
      wrongFirst: 3,
      nothingShownSomethingFit: 2,
      nothingShownNothingFit: 4,
      unclear: 1,
      notJudged: 5,
    });

    const ordered = orderedGroupEntries({
      zero_result_single: { graded: 4, right_first: 0, wrong_first: 1, unclear: 1 },
      top_20: { graded: 5, right_first: 4, wrong_first: 1, unclear: 0 },
      single_hit: { graded: 3, right_first: 2, wrong_first: 0, unclear: 0 },
    });
    expect(ordered.map(([k]) => k)).toEqual(["top_20", "single_hit", "zero_result_single"]);
  });

  test("formatCardMetaLine aligns cleanly with #15782 served & wide-lookup card fields", () => {
    expect(
      formatCardMetaLine({
        card_id: "event:1",
        kind: "event",
        id: "1",
        title: "Redwood Stags @ Meadowlark Owls",
        subtitle: "Dec 14, 3:30 PM PT · scheduled · NBA",
        category: "NBA",
      })
    ).toBe("Dec 14, 3:30 PM PT · Scheduled · NBA");

    expect(
      formatCardMetaLine({
        card_id: "event:2",
        kind: "event",
        id: "2",
        title: "Cedar Hawks @ Harbor Gulls",
        subtitle: "basketball_nba",
        category: "basketball_nba",
      })
    ).toBe("NBA");

    expect(
      formatCardMetaLine({
        card_id: "collection:slug-1",
        kind: "collection",
        id: "slug-1",
        title: "Playoff Picture",
        subtitle: "4 games · 12 markets",
        category: "Collection",
      })
    ).toBe("4 games · 12 markets");

    expect(
      formatCardMetaLine({
        card_id: "market:99",
        kind: "market",
        id: "99",
        title: "Meadowlark Cup Champion",
        subtitle: "Winner · open",
        category: "",
      })
    ).toBe("Winner · Open");
  });
});
