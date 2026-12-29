import { fullGuess } from "@/lib/guess/engine";
import { fiveCardInvite, INVITE_VERSIONS, scoreSquares, type InviteVersion } from "@/lib/guess/fiveCardInvite";
import { pickInWords, questionInWords } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";

const CARDS = GUESS_PACK.cards.slice(0, 5);
const offered = { index: 1, why: "miss" } as const;

const invite = (version: InviteVersion, right: number, index = 1) =>
  fiveCardInvite({ version, card: CARDS[index], pick: fullGuess(CARDS[index]), index, offered, right, cards: 5 });

describe("#15273: three ways to offer one card to a friend", () => {
  it("gives each version words of its own and a tag of its own", () => {
    const all = INVITE_VERSIONS.map((version) => invite(version, 3));
    expect(all.map(({ tag }) => tag)).toEqual(["five_card_surprise", "five_card_surprise_b", "five_card_surprise_c"]);
    expect(new Set(all.map(({ button }) => button)).size).toBe(3);
    expect(all[0].line).toMatch(/^Your biggest miss: /);
    expect(invite("a", 3, 4).line).toMatch(/^Card 5: /);
    expect(all[1].extra).toBe("Who do you know who'd get it wrong?");
    expect(all[2].line).toBe("You got 3 of 5. Can a friend beat that?");
    // `extra` is hidden on a short phone, so a card the player chose has to be named in `line`.
    for (const version of INVITE_VERSIONS) {
      expect(invite(version, 3, 4).line).toContain(CARDS[4].short.trim().replace(/[.?!]+$/, ""));
    }
  });

  it("asks about the chosen card in every version, with no number that gives it away", () => {
    for (const version of INVITE_VERSIONS) {
      for (let index = 0; index < 5; index += 1) {
        const { message, line, extra } = invite(version, 3, index);
        expect(message).toContain(questionInWords(CARDS[index]));
        expect(`${line} ${extra}`).toContain(CARDS[index].short.trim().replace(/[.?!]+$/, ""));
        expect(message).not.toMatch(/(?<!50)% chance/);
        expect(message).not.toMatch(/miss|wrong|right|\bbet\b|odds/i);
      }
    }
  });

  it("puts the score in the message without saying which card was missed", () => {
    const { message } = invite("c", 3);
    expect(message).toMatch(/^I got 3 of 5 on Oddly Fun 🟩🟩🟩⬜⬜ Can you beat me\? /);
    // The pick is on the friend's screen. Beside the score it would be a hint in the message too.
    expect(message).not.toContain(pickInWords(CARDS[1], fullGuess(CARDS[1])));
    expect(scoreSquares(1, 5)).toBe("🟩⬜⬜⬜⬜");
  });

  it.each([0, 5])("leaves a score of %i out, since it would say whether the pick is right", (right) => {
    const { message, line, tag } = invite("c", right);
    expect(message).toBe(invite("a", right).message);
    expect(line).toBe(invite("a", right).line);
    expect(tag).toBe("five_card_surprise_c");
  });
});
