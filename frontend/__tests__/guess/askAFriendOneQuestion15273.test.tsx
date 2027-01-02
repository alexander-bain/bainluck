/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

// Ad visitors here are in no half of a test. `shareAtTheSurprise15273` has the button beside "Next card".
jest.mock("@/lib/guess/versions", () => ({ ...jest.requireActual("@/lib/guess/versions"), drawVersion: jest.fn() }));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import GuessPageClient from "@/app/guess/GuessPageClient";
import { resetDailyFunnelAttributionForTests } from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess } from "@/lib/guess/engine";
import {
  comparePicks,
  friendQuestionFrom,
  questionInWords,
  questionShareText,
  todaysGameAfterQuestion,
} from "@/lib/guess/oneQuestion";
import { GUESS_PACK } from "@/lib/guess/pack";
import { buildGuessShareMetadata, ONE_QUESTION_DESCRIPTION } from "@/lib/guess/sharePreview";
import { hasAnsweredBetCheck, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack, PackCard, VersusCard } from "@/lib/guess/types";
import { resetVersionsForTests } from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY = "2025-11-18";
const EARLIER_DAY = "2025-11-17";
const LEAD: VersusCard = {
  id: "lead",
  kind: "versus",
  flavor: "versus",
  ours: true,
  topic: "Odd stuff",
  emoji: "🪁",
  prompt: "Which is more likely?",
  short: "A kite record, or a pie shortage",
  context: "Made up for this test.",
  options: [
    { label: "Someone sets a new kite record before June", short: "A kite record", emoji: "🪁", percent: 71 },
    { label: "The town runs out of pie before June", short: "Pie shortage", emoji: "🥧", percent: 18 },
  ],
};
const PACK: GamePack = { ...GUESS_PACK, id: DAY, code: "p1qtoday", cards: [LEAD, ...GUESS_PACK.cards.slice(1)] };
const EARLIER_PACK: GamePack = { ...PACK, id: EARLIER_DAY, code: "p1qold" };
const TAGS = "utm_content=one_question&utm_source=share&utm_medium=web&utm_campaign=game";
const FRIEND_LINK = `/guess?c=invite&day=${DAY}&ask=1&${TAGS}`;
const BANNED = /\b(bet|odds|books?|bookmakers?|markets?)\b/i;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

describe("#15273: one question sent to a friend, with the sender's own pick", () => {
  const realFetch = globalThis.fetch;
  const realScrollTo = window.scrollTo;
  const realShare = (navigator as { share?: unknown }).share;
  const realClipboard = (navigator as { clipboard?: unknown }).clipboard;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot> | null = null;

  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);

  async function settle(done: () => boolean): Promise<void> {
    for (let i = 0; i < 35 && !done(); i++) {
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });
    }
  }

  async function click(el: HTMLElement | null): Promise<void> {
    if (!el) throw new Error("Nothing to click");
    await act(async () => el.click());
  }

  async function open(address: string): Promise<void> {
    window.history.replaceState(null, "", address);
    root = createRoot(host);
    await act(async () => root?.render(<GuessPageClient />));
    await settle(() => ["card", "bet-check-gate", "guess-home-container", "friend-already-answered"].some((id) => find(id) !== null));
  }

  function counted(): { step: string; utm_source: string; utm_content: string }[] {
    return jest
      .mocked(globalThis.fetch)
      .mock.calls.filter(([input]) => String(input).includes("/api/guess/funnel/event"))
      .map(([, init]) => JSON.parse(String(init?.body)));
  }
  const steps = () => counted().map((event) => event.step);

  function setSharing(share: unknown, clipboard: unknown): void {
    Object.defineProperty(navigator, "share", { configurable: true, value: share });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: clipboard });
  }

  beforeEach(() => {
    jest.useFakeTimers({
      doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"],
      now: new Date("2025-11-18T19:00:00Z"),
    });
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    resetVersionsForTests();
    window.scrollTo = jest.fn();
    globalThis.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/guess/today") && url.includes(EARLIER_DAY)) {
        return reply(200, { day: EARLIER_DAY, today_day: DAY, is_today: false, edition_code: EARLIER_PACK.code, pack: EARLIER_PACK });
      }
      if (url.includes("/api/guess/today")) {
        return reply(200, { day: DAY, today_day: DAY, is_today: true, edition_code: PACK.code, pack: PACK });
      }
      return reply(200, { entries: [] });
    }) as typeof fetch;
    host = document.body.appendChild(document.createElement("div"));
  });

  afterEach(async () => {
    if (root) await act(async () => root?.unmount());
    root = null;
    host.remove();
    globalThis.fetch = realFetch;
    window.scrollTo = realScrollTo;
    setSharing(realShare, realClipboard);
    window.localStorage.clear();
    window.sessionStorage.clear();
    window.history.replaceState(null, "", "/");
    jest.useRealTimers();
  });

  it("sends card 1 with a link to the player's pick, and words that say nothing about them or the answer", async () => {
    const share = jest
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error("closed"), { name: "AbortError" }))
      .mockResolvedValue(undefined);
    setSharing(share, undefined);
    saveBetCheckAnswer("no");
    await open("/guess?from=start");
    expect(find("ask-a-friend")).toBeNull();
    await click(find("tap-0"));
    await click(find("lock-button"));
    jest.setSystemTime(Date.now() + 1000);

    // Only a friend who was sent the question has the button beside a comparison.
    expect(find("friend-pass-on")).toBeNull();
    expect(find("ask-a-friend-send")?.textContent).toBe("Ask a friend this one");
    await click(find("ask-a-friend-send"));
    expect(steps()).not.toContain("question_share");
    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("question_share"));
    expect(counted().at(-1)?.step).toBe("question_share");

    const sent = share.mock.calls[1][0] as { text: string; url: string };
    expect(sent.text).toBe("Which is more likely? A kite record, or a pie shortage. I made my call. What's yours?");
    expect(sent.text).not.toMatch(BANNED);
    expect(sent.text).not.toMatch(/71|18|right|wrong/);
    const link = new URL(sent.url);
    expect(link.hash).toBe("");
    expect([...link.searchParams.keys()].sort()).toEqual(
      ["ask", "c", "content_type", "day", "item_id", "rival", "utm_campaign", "utm_content", "utm_medium", "utm_source"],
    );
    // A new board for the two of them, which nobody is on yet.
    expect(link.searchParams.get("rival")).toMatch(/^[a-z0-9]{10}$/);
    expect(friendQuestionFrom(link.searchParams, PACK)).toEqual({ index: 0, pick: 0 });

    // Only the lead question is sent on its own.
    await click(find("next-button"));
    jest.setSystemTime(Date.now() + 1000);
    await click(host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]'));
    await click(find("lock-button"));
    expect(find("reveal")).not.toBeNull();
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("ask-a-friend")).toBeNull();
  });

  it("copies the message where there is no share sheet, and shows the link when copying is blocked", async () => {
    const writeText = jest.fn().mockRejectedValueOnce(new Error("blocked")).mockResolvedValue(undefined);
    setSharing(undefined, { writeText });
    saveBetCheckAnswer("no");
    await open("/guess?from=start");
    await click(find("tap-0"));
    await click(find("lock-button"));
    await click(find("ask-a-friend-send"));
    await settle(() => (find("ask-a-friend")?.textContent ?? "").includes("Sharing is blocked here."));
    expect(find("ask-a-friend")?.querySelector("input")?.value).toContain("ask=0");
    expect(steps()).not.toContain("question_share");

    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("question_share"));
    expect(find("ask-a-friend-send")?.textContent).toBe("Copied. Now paste it to a friend");
    expect(writeText).toHaveBeenLastCalledWith(expect.stringMatching(/I made my call\. What's yours\?\nhttps:\/\//));
  });

  it("doesn't ask an ad visitor to send card 1, right or wrong", async () => {
    for (const [pick, tag] of [["tap-0", "right"], ["tap-1", "wrong"]]) {
      window.localStorage.clear();
      window.sessionStorage.clear();
      resetVersionsForTests();
      await open(`/guess?utm_source=meta&utm_medium=paid_social&utm_campaign=made_up&utm_content=${tag}`);
      // One of card 1's versions takes no tap in its first moment.
      jest.setSystemTime(Date.now() + 1000);
      await click(find(pick));
      expect(find("reveal")).not.toBeNull();
      expect(find("next-button")).not.toBeNull();
      expect(find("ask-a-friend")).toBeNull();
      expect(find("send-row-button")).toBeNull();
      await act(async () => root?.unmount());
      root = null;
    }
  });

  it("opens a friend on the question, compares the two answers, and carries on into the game", async () => {
    await open(FRIEND_LINK);
    expect(find("guess-home-container")).toBeNull();
    expect(find("bet-check-gate")).toBeNull();
    expect(find("prompt")?.textContent).toBe(LEAD.prompt);
    expect(find("friend-ask")?.textContent).toContain("Your friend made a call on this one. What's yours?");
    expect(find("friend-ask")?.textContent).not.toContain("Pie shortage");
    expect(find("friend-ask")?.textContent).not.toMatch(BANNED);
    expect(find("ad-visitor-identity")).toBeNull();
    expect(host.textContent).not.toContain("71%");

    await click(find("tap-0"));
    jest.setSystemTime(Date.now() + 1000);
    expect(find("friend-compare")?.textContent).toBe("You won by 10 points.");
    expect(find("reveal")?.textContent).toContain("Your friend");
    expect(hasAnsweredBetCheck()).toBe(false);

    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    await click(host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]'));
    await click(find("lock-button"));
    expect(find("friend-compare")).toBeNull();
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_2"]);
    for (const event of counted()) expect(event).toMatchObject({ utm_source: "share", utm_content: "one_question" });
  });

  it("lets a friend pass the question on with their own pick, before the next card, counted apart", async () => {
    const share = jest.fn().mockResolvedValue(undefined);
    setSharing(share, undefined);
    await open(FRIEND_LINK);
    await click(find("tap-0"));
    const button = find("ask-a-friend-send");
    expect(button?.textContent).toBe("Ask another friend");
    expect(host.querySelectorAll('[data-testid="ask-a-friend-send"]')).toHaveLength(1);
    // It stands under the answer and the button for the next card: who won comes first.
    const isAfter = (el: HTMLElement | null) =>
      Boolean(button!.compareDocumentPosition(el!) & Node.DOCUMENT_POSITION_FOLLOWING);
    for (const earlier of ["friend-compare", "prompt", "next-button"]) expect(isAfter(find(earlier))).toBe(false);
    expect(isAfter(find("pure-luck-intro"))).toBe(true);

    // The second half of a double tap on the answer sends nothing.
    jest.setSystemTime(Date.now() + 200);
    await click(button);
    expect(share).not.toHaveBeenCalled();
    jest.setSystemTime(Date.now() + 1000);
    await click(find("ask-a-friend-send"));
    await settle(() => steps().includes("question_share"));
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "question_share"]);
    expect(counted().at(-1)).toMatchObject({ utm_source: "share", utm_content: "one_question" });

    const sent = share.mock.calls[0][0] as { text: string; url: string };
    // The friend's own pick travels, not the one they were sent.
    expect(sent.text).toContain("I said “A kite record.”");
    const link = new URL(sent.url);
    expect(friendQuestionFrom(link.searchParams, PACK)).toEqual({ index: 0, pick: 0 });
    expect(link.searchParams.get("utm_content")).toBe("one_question_passed_on");
    expect(link.hash).toBe("");

    // Nobody else's card 2 changes, and the friend goes on as before.
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("ask-a-friend-send")).toBeNull();
  });

  it("gives a friend the ordinary game after the question, not the five-card game for ad visitors", async () => {
    await open(FRIEND_LINK);
    await click(find("tap-0"));
    for (let i = 1; i < PACK.perRound; i++) {
      jest.setSystemTime(Date.now() + 1000);
      await click(find("next-button"));
      expect(find("prompt")?.textContent).toBe(PACK.cards[i].prompt);
      await click(host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]'));
      await click(find("lock-button"));
    }
    jest.setSystemTime(Date.now() + 1000);
    await click(find("next-button"));
    expect(find("step-end-screen")).not.toBeNull();
    expect(find("five-card-result")).toBeNull();
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5"]);
  });

  it("answers a question from an earlier day, then goes on to today's game", async () => {
    await open(`/guess?c=invite&day=${EARLIER_DAY}&ask=0&${TAGS}`);
    expect(find("friend-ask")?.textContent).toContain("Your friend made a call on this one. What's yours?");
    await click(find("tap-0"));
    expect(find("friend-compare")?.textContent).toBe("You and your friend both got it.");
    expect(find("next-button")).toBeNull();
    expect(find("ask-a-friend-send")?.textContent).toBe("Ask another friend");
    expect(find("todays-game-link")?.getAttribute("href")).toBe(todaysGameAfterQuestion());
    const next = new URL(todaysGameAfterQuestion(), "https://example.test");
    expect(next.host).toBe("example.test");
    expect(next.pathname).toBe("/guess");
    expect(Object.fromEntries(next.searchParams)).toMatchObject({
      from: "start",
      c: "invite",
      utm_source: "share",
      utm_campaign: "game",
      utm_content: "one_question_next",
    });
    expect(steps()).toEqual(["landing", "card_1_tap", "card_1"]);
  });

  test.each(["a reload before the next card", "a reload before any answer"])("still says there is no betting after %s", async (when) => {
    await open(FRIEND_LINK);
    if (when.includes("next card")) await click(find("tap-0"));
    await act(async () => root?.unmount());
    root = null;

    await open(FRIEND_LINK);
    await click(find("carry-on"));
    expect(find("bet-check-gate")).toBeNull();
    if (find("reveal") === null) await click(find("tap-0"));
    jest.setSystemTime(Date.now() + 1000);
    await click(find("next-button"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    expect(find("no-betting-note")).not.toBeNull();
    // A friend's game is not an ad visitor's.
    const kept = Array.from({ length: window.localStorage.length }, (_, i) =>
      window.localStorage.getItem(window.localStorage.key(i) ?? ""),
    ).join(" ");
    expect(kept).toContain("fromFriendQuestion");
    expect(kept).not.toContain("betCheckBeforeCardTwo");
  });

  it("keeps a returning friend's game, compares the answer they had given, and counts them apart", async () => {
    await open("/guess?utm_medium=paid");
    // One of card 1's versions takes no tap in its first moment.
    jest.setSystemTime(Date.now() + 1000);
    await click(find("tap-1"));
    jest.setSystemTime(Date.now() + 1000);
    await click(find("next-button"));
    await act(async () => root?.unmount());
    root = null;
    resetDailyFunnelAttributionForTests();
    jest.mocked(globalThis.fetch).mockClear();

    await open(`/guess?c=invite&day=${DAY}&ask=0&${TAGS}`);
    const banner = find("friend-already-answered")?.textContent;
    expect(banner).toContain("Your friend said “A kite record.” You said “Pie shortage.”");
    expect(banner).toContain("Your friend got this one.");
    expect(find("friend-ask")).toBeNull();

    await click(find("carry-on"));
    expect(find("prompt")?.textContent).toBe(PACK.cards[1].prompt);
    jest.setSystemTime(Date.now() + 1000);
    await click(host.querySelector<HTMLElement>('[data-testid="card"] [data-testid^="tap-"]'));
    expect(steps()).toEqual(["landing", "card_2"]);
    for (const event of counted()) expect(event).toMatchObject({ utm_source: "share", utm_content: "one_question_back" });
  });

  it("shows a friend who had finished the game how the two answers compare", async () => {
    const here = [{ ...emptyEntry(PACK, "You", "here"), guesses: PACK.cards.map(() => 0) }];
    saveGame({ packId: DAY, phase: "results", index: PACK.cards.length - 1, turn: 0, here, link: [] });
    await open(`/guess?c=invite&day=${DAY}&ask=0&${TAGS}`);
    expect(find("friend-already-answered")?.textContent).toContain("You and your friend both got it.");
    expect(find("card")).toBeNull();
    expect(counted()).toEqual([expect.objectContaining({ step: "landing", utm_content: "one_question_back" })]);
  });

  test.each([
    ["no answer in it", `/guess?c=invite&day=${DAY}&${TAGS}`],
    ["an answer that is not on the card", `/guess?c=invite&day=${DAY}&ask=7&${TAGS}`],
    ["words where the answer goes", `/guess?c=invite&day=${DAY}&ask=hello&${TAGS}`],
    ["no day", `/guess?c=invite&ask=1&${TAGS}`],
  ])("a link with %s opens the usual first screen", async (_name, address) => {
    await open(address);
    expect(find("guess-home-container")).not.toBeNull();
    expect(find("friend-ask")).toBeNull();
  });

  it("previews the question without the answer or the sender's pick", () => {
    const params = new URL(FRIEND_LINK, "https://example.test").searchParams;
    const meta = buildGuessShareMetadata({
      pack: PACK,
      rawDay: DAY,
      rawAsk: params.get("ask"),
      rawUtmContent: params.get("utm_content"),
    });
    expect(meta.openGraph?.title).toBe("Which is more likely? A kite record, or a pie shortage.");
    expect(meta.openGraph?.description).toBe(ONE_QUESTION_DESCRIPTION);
    expect(meta.openGraph?.images).toEqual([expect.objectContaining({ url: `/guess/share-image?q=1&day=${DAY}` })]);
    expect(String(meta.openGraph?.url)).toContain("ask=1");
    expect(`${meta.openGraph?.title} ${ONE_QUESTION_DESCRIPTION}`).not.toMatch(/71|18|I said/);

    const plain = buildGuessShareMetadata({ pack: PACK, rawDay: DAY, rawAsk: "9" });
    expect(plain.openGraph?.description).not.toBe(ONE_QUESTION_DESCRIPTION);
  });

  it("says every kind of tap card in plain words", () => {
    const side = { ...LEAD, kind: "side", prompt: "The kite lands by noon", answer: 80, extras: [] } as unknown as PackCard;
    const leader = { ...LEAD, kind: "leader", prompt: "Who bakes the pie?" } as unknown as PackCard;
    expect(questionShareText(side, 1)).toBe(
      "The kite lands by noon: above or below a 50% chance? I said above 50%. What do you think?",
    );
    expect(questionInWords(leader)).toBe("Who bakes the pie?");
    // A pair with no line of its own falls back to the names on its two buttons.
    expect(questionInWords({ ...LEAD, short: "Kites vs pies" })).toBe("Which is more likely? A kite record, or Pie shortage.");
    expect(fullGuess(LEAD)).toBe(0);
  });

  test.each([
    [0, 0, 0, "You and your friend both got it."],
    [1, 1, 0, "You and your friend both missed it."],
    [0, 1, 0, "You got it. Your friend didn't."],
    [1, 0, 0, "Your friend got this one."],
    [1, 2, 0, "Neither of you got it."],
  ])("%s against %s, with %s right", (mine, theirs, right, line) => {
    expect(comparePicks(mine, theirs, right)).toBe(line);
  });
});
