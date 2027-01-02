import {
  buildCallSheet,
  callMarkFor,
  highlightShareText,
  isSingleCardShareable,
} from "@/lib/guess/callHighlights";
import {
  comparePicks,
  friendQuestionFrom,
  questionInWords,
  readAsk,
  readCardNumber,
  RESULTS_HIGHLIGHT_TAG,
} from "@/lib/guess/oneQuestion";
import { fullGuess, isTap, pointsFor } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";

const DAY_PACK = { ...GUESS_PACK, id: "2024-01-15" };

describe("callHighlights & single-card sharing across all 15 cards (#15273)", () => {
  test("readAsk and readCardNumber widen cleanly to 0-100 and 1-15 with strict validation", () => {
    expect(readAsk("0")).toBe(0);
    expect(readAsk("50")).toBe(50);
    expect(readAsk("100")).toBe(100);
    expect(readAsk("05")).toBeNull();
    expect(readAsk("101")).toBeNull();
    expect(readAsk("-1")).toBeNull();
    expect(readAsk("abc")).toBeNull();

    expect(readCardNumber(null)).toBe(1);
    expect(readCardNumber("")).toBe(1);
    expect(readCardNumber("1")).toBe(1);
    expect(readCardNumber("15")).toBe(15);
    expect(readCardNumber("0")).toBeNull();
    expect(readCardNumber("16")).toBeNull();
    expect(readCardNumber("01")).toBeNull();
    expect(RESULTS_HIGHLIGHT_TAG).toBe("results_highlight");
  });

  test("friendQuestionFrom accepts tap cards and chance sliders up to card 15, rejects invalid picks", () => {
    const chanceIdx = DAY_PACK.cards.findIndex((c) => c.kind === "chance");
    expect(chanceIdx).toBeGreaterThanOrEqual(0);
    const params = new URLSearchParams({
      day: DAY_PACK.id,
      card: String(chanceIdx + 1),
      ask: "62",
    });
    expect(friendQuestionFrom(params, DAY_PACK)).toEqual({ index: chanceIdx, pick: 62 });

    const outOfRange = new URLSearchParams({
      day: DAY_PACK.id,
      card: String(chanceIdx + 1),
      ask: "101",
    });
    expect(friendQuestionFrom(outOfRange, DAY_PACK)).toBeNull();

    const wrongDay = new URLSearchParams({
      day: "2020-01-01",
      card: String(chanceIdx + 1),
      ask: "62",
    });
    expect(friendQuestionFrom(wrongDay, DAY_PACK)).toBeNull();

    const duoIdx = DAY_PACK.cards.findIndex((c) => c.kind === "duo" || c.kind === "count");
    if (duoIdx >= 0) {
      const nonShareable = new URLSearchParams({
        day: DAY_PACK.id,
        card: String(duoIdx + 1),
        ask: "10",
      });
      expect(friendQuestionFrom(nonShareable, DAY_PACK)).toBeNull();
      expect(isSingleCardShareable(DAY_PACK.cards[duoIdx])).toBe(false);
    }
  });

  test("comparePicks handles both tap cards and chance slider closeness", () => {
    const tapCard = GUESS_PACK.cards.find((c) => isTap(c))!;
    const chanceCard = GUESS_PACK.cards.find((c) => c.kind === "chance")!;
    expect(comparePicks(0, 1, 0, tapCard)).toBe("You got it. Your friend didn't.");
    expect(comparePicks(1, 0, 0, tapCard)).toBe("Your friend got this one.");

    expect(comparePicks(50, 60, 52, chanceCard)).toBe("You were closer.");
    expect(comparePicks(70, 55, 52, chanceCard)).toBe("Your friend was closer.");
    expect(comparePicks(47, 57, 52, chanceCard)).toBe("You and your friend were tied.");
  });

  test("buildCallSheet picks sharpestCall, biggestTwist, 15 spoiler-free marks, and shareableCard", () => {
    const guesses = GUESS_PACK.cards.map((card, i) => {
      const right = fullGuess(card);
      if (isTap(card)) {
        return i === 1 ? (right === 0 ? 1 : 0) : right;
      }
      if (i === GUESS_PACK.cards.findIndex((c) => c.kind === "chance")) {
        return Math.max(0, Math.min(100, right >= 50 ? right - 30 : right + 30));
      }
      return right;
    });

    const sheet = buildCallSheet(GUESS_PACK, guesses);
    expect(sheet.marks).toHaveLength(GUESS_PACK.cards.length);
    expect(sheet.sharpestCall).not.toBeNull();
    expect(sheet.biggestTwist).not.toBeNull();
    expect(sheet.sharpestCall?.index).not.toBe(sheet.biggestTwist?.index);
    expect(sheet.sharpestCall?.points).toBe(pointsFor(sheet.sharpestCall!.card, sheet.sharpestCall!.pick));
    expect(sheet.shareableCard).not.toBeNull();
    expect(isSingleCardShareable(sheet.shareableCard!.card)).toBe(true);

    // Highlight text never exposes the answer, score, the player's pick, or banned "question" wording.
    // The card offered is one they missed, so their pick would say what the answer is not.
    const shared = sheet.shareableCard!;
    expect(shared.pick).not.toBe(fullGuess(shared.card));
    const msg = highlightShareText(shared.card);
    expect(msg.toLowerCase()).not.toContain("question");
    expect(msg).not.toMatch(/[—–]/);
    expect(msg).toBe(`${questionInWords(shared.card)} I made my call. What's yours?`);
  });

  test("buildCallSheet handles all-correct perfect game and empty guesses gracefully", () => {
    const empty = buildCallSheet(GUESS_PACK, GUESS_PACK.cards.map(() => null));
    expect(empty.sharpestCall).toBeNull();
    expect(empty.biggestTwist).toBeNull();
    expect(empty.shareableCard).toBeNull();
    expect(empty.marks.every((m) => m === "miss")).toBe(true);

    const perfectGuesses = GUESS_PACK.cards.map((c) => fullGuess(c));
    const perfect = buildCallSheet(GUESS_PACK, perfectGuesses);
    expect(perfect.sharpestCall).not.toBeNull();
    expect(perfect.biggestTwist).not.toBeNull();
    expect(perfect.marks.every((m) => m === "hit")).toBe(true);
    expect(callMarkFor(GUESS_PACK.cards[0], fullGuess(GUESS_PACK.cards[0]))).toBe("hit");
  });
});
