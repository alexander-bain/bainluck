import {
  buildGradePayload,
  formatHeadlineShare,
  groupLabel,
  keyToSearchEvalAction,
  orderedGroupEntries,
} from "@/lib/searchEval";

describe("searchEval helpers (#15675 Call 363)", () => {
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

  test("keyToSearchEvalAction maps 1-6 within card count and n/c/u shortcuts", () => {
    expect(keyToSearchEvalAction("1", 4)).toEqual({ answer: "pick", cardIndex: 0 });
    expect(keyToSearchEvalAction("4", 4)).toEqual({ answer: "pick", cardIndex: 3 });
    expect(keyToSearchEvalAction("5", 4)).toBeNull();
    expect(keyToSearchEvalAction("7", 6)).toBeNull();
    expect(keyToSearchEvalAction("n", 0)).toEqual({ answer: "nothing_fits" });
    expect(keyToSearchEvalAction("C", 0)).toEqual({ answer: "unclear" });
    expect(keyToSearchEvalAction("u", 2)).toEqual({ answer: "unclear" });
  });

  test("formatHeadlineShare and orderedGroupEntries keep canonical order and handle zero weights", () => {
    expect(formatHeadlineShare(0, 0)).toBe("0%");
    expect(formatHeadlineShare(37, 50)).toBe("74%");
    expect(groupLabel("zero_result_repeated")).toBe("Repeated empty searches");

    const ordered = orderedGroupEntries({
      zero_result_single: { graded: 4, right_first: 0, wrong_first: 1, nothing_shown: 2, unclear: 1 },
      top_20: { graded: 5, right_first: 4, wrong_first: 1, nothing_shown: 0, unclear: 0 },
      single_hit: { graded: 3, right_first: 2, wrong_first: 0, nothing_shown: 1, unclear: 0 },
    });
    expect(ordered.map(([k]) => k)).toEqual(["top_20", "single_hit", "zero_result_single"]);
  });
});
