import { fullGuess } from "@/lib/guess/engine";
import { fiveCardInvite, INVITE_VERSIONS, scoreSquares, type InviteVersion } from "@/lib/guess/fiveCardInvite";
import { pickInWords, questionInWords } from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";

const CARDS = GUESS_PACK.cards.slice(0, 5);
const offered = { index: 1, why: "miss" } as const;

const invite = (version: InviteVersion, right: number, index = 1) =>
  fiveCardInvite({ version, card: CARDS[index], pick: fullGuess(CARDS[index]), index, offered, right, cards: 5 });

describe("#15273: three ways to offer one card to a friend", () => {
  it("gives each version an offer and a tag of its own", () => {
    const all = INVITE_VERSIONS.map((version) => invite(version, 3));
    expect(all.map(({ look }) => look)).toEqual(["card", "text", "challenge"]);
    expect(all.map(({ tag }) => tag)).toEqual(["five_card_surprise", "five_card_surprise_b", "five_card_surprise_c"]);
    expect(all.map(({ button }) => button)).toEqual(["Ask a friend that one", "Send it to a friend", "Challenge a friend"]);
    expect(all[0].line).toMatch(/^Your biggest miss: /);
    expect(invite("a", 3, 4).line).toMatch(/^Card 5: /);
    // The bubble holds exactly what the friend will read.
    expect(all[1].line).toBe(all[1].message);
  });

  it("asks about the chosen card in every version, with no number that gives it away", () => {
    for (const version of INVITE_VERSIONS) {
      for (let index = 0; index < 5; index += 1) {
        const { look, message, line } = invite(version, 3, index);
        expect(message).toContain(questionInWords(CARDS[index]));
        // The line names the card that will be sent, on every phone.
        expect(line).toContain(look === "text" ? questionInWords(CARDS[index]) : CARDS[index].short.trim().replace(/[.?!]+$/, ""));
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
    const { look, message, line, tag } = invite("c", right);
    expect(look).toBe("card");
    expect(message).toBe(invite("a", right).message);
    expect(line).toBe(invite("a", right).line);
    expect(tag).toBe("five_card_surprise_c");
  });
});
