/**
 * @jest-environment jsdom
 */
/**
 * #15642: after a refused name, "Try saving again" asks for a name.
 *
 * The walk, with made-up cards, players and board replies:
 *   1. A guest opens a friend's invite, types a name and finishes the cards.
 *   2. The board refuses that name (409, or 422 with `nickname_refused`).
 *   3. The guest types a replacement. That save fails for a reason that has
 *      nothing to do with the name (an unrelated 422, a 503, a dropped request).
 *   4. The guest taps "Try saving again".
 *
 * Step 4 used to save the score under an automatic "Player NNNN" name without
 * asking. It now reopens the name box, as reopening the page does, and sends
 * nothing until the guest taps "Save name". The words on screen stay as they
 * were: the replacement was not refused, so the page does not say it was.
 *
 * Two more cases ride along:
 *   - Two players on one phone, the second one's name refused: the button used
 *     to send the refused name again. It asks for a name there too.
 *   - No refused name waiting: the button still retries the save at once.
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn(), refresh: jest.fn() }),
  usePathname: () => "/guess",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({
    user: null,
    isAuthenticated: false,
    loading: false,
    signOut: jest.fn(),
  }),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import { emptyEntry } from "@/lib/guess/engine";
import { loadGame, loadLastPlayerName, saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack, PlayerEntry } from "@/lib/guess/types";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const GROUP = "kitefair642";
const FRIEND = "Wexloo";
const FIRST_NAME = "Zorvane";
const SECOND_PLAYER = "Quibbla";
const REPLACEMENT = "Plimsy";
const AUTOMATIC_NAME = /^Player\s+\d+$/i;
const UNRELATED_FAILURE_COPY = "Could not save your finished game right now.";

/** Two made-up cards about a made-up kite club. Nothing here is a real Daily card. */
const MADE_UP_PACK: GamePack = {
  id: "2020-03-14",
  code: "t642",
  asOf: "Made-up edition",
  perRound: 2,
  steps: [{ name: "Easy", how: "Above or below 50%? One tap each." }],
  topics: ["Kites"],
  cards: [
    {
      id: "made-up-15642-a",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Kites",
      emoji: "🪁",
      prompt: "Will the Larkspur kite club fly forty kites at its spring fair?",
      short: "Forty kites",
      context: "A made-up club and a made-up fair.",
      extras: [],
      answer: 62,
    },
    {
      id: "made-up-15642-b",
      kind: "side",
      flavor: "side",
      ours: false,
      topic: "Kites",
      emoji: "🎏",
      prompt: "Will the Larkspur kite club name a new captain by summer?",
      short: "New captain",
      context: "A made-up club and a made-up vote.",
      extras: [],
      answer: 31,
    },
  ],
};

type Reply = { status: number; body: Record<string, unknown> } | "dropped";

const TAKEN_COPY = "That name is already on this board.";
const BY_RULE_COPY = "Pick another name.";
const REFUSED_TAKEN: Reply = { status: 409, body: { detail: TAKEN_COPY } };
const REFUSED_BY_RULE: Reply = { status: 422, body: { detail: BY_RULE_COPY, reason: "nickname_refused" } };
const UNRELATED_422: Reply = { status: 422, body: { detail: "Field formatting error", reason: "validation_error" } };
const SERVICE_BUSY: Reply = { status: 503, body: { detail: "Service busy" } };

function setInputValue(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

async function flushUi(rounds = 10) {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

describe("#15642 Try saving again asks for a name after a refused one", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;
  /** Every nickname the page tried to save, in order. */
  let postNicknames: string[];
  /** What the made-up board answers to the next save: one reply, or one per name. */
  let nextReply: Reply | "accept" | ((nickname: string) => Reply | "accept");
  /** The made-up board: the friend's row, then every row it accepted. */
  let boardRows: Array<Record<string, unknown>>;

  const friendRow = {
    entry_id: 101,
    nickname: FRIEND,
    answers: [1, 0],
    step_times: [4],
    points: 0,
    step_points: [0],
    total_time_seconds: 4,
  };

  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2020-03-14T20:00:00Z") });
    localStorage.clear();
    saveBetCheckAnswer("no");
    window.history.replaceState({}, "", `/guess?g=${GROUP}`);
    window.scrollTo = jest.fn();
    host = document.createElement("div");
    document.body.appendChild(host);
    postNicknames = [];
    nextReply = "accept";
    boardRows = [friendRow];

    globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = (init?.method ?? "GET").toUpperCase();

      if (url.includes("/api/guess/board")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: MADE_UP_PACK.id,
            edition_code: MADE_UP_PACK.code,
            steps: MADE_UP_PACK.steps.map((s) => ({ name: s.name })),
            total_count: 0,
            page: 1,
            page_size: 20,
            total_pages: 0,
            entries: [],
            me: null,
          }),
        } as Response;
      }
      if (url.includes(`/api/guess/groups/${GROUP}/entries`) && method === "POST") {
        const sent = JSON.parse(String(init?.body ?? "{}")) as {
          nickname: string;
          answers: number[];
          step_times: number[];
        };
        postNicknames.push(sent.nickname);
        const reply = typeof nextReply === "function" ? nextReply(sent.nickname) : nextReply;
        if (reply === "dropped") {
          throw new TypeError("Failed to fetch");
        }
        if (reply !== "accept") {
          return { ok: false, status: reply.status, json: async () => reply.body } as Response;
        }
        const entryId = 700 + boardRows.length;
        boardRows = [
          ...boardRows,
          {
            entry_id: entryId,
            nickname: sent.nickname,
            answers: sent.answers,
            step_times: sent.step_times,
            points: 0,
            step_points: [0],
            total_time_seconds: 2,
          },
        ];
        return {
          ok: true,
          status: 201,
          json: async () => ({
            day: MADE_UP_PACK.id,
            edition_code: MADE_UP_PACK.code,
            group_code: GROUP,
            entry_id: entryId,
            entry_key: `made-up-key-${entryId}`,
            entries: boardRows,
          }),
        } as Response;
      }
      if (url.includes(`/api/guess/groups/${GROUP}`)) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            day: MADE_UP_PACK.id,
            edition_code: MADE_UP_PACK.code,
            group_code: GROUP,
            entries: boardRows,
          }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({}) } as Response;
    }) as unknown as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
    jest.useRealTimers();
    jest.restoreAllMocks();
  });

  /** Opens the friend's invite, starts under `typedName` (or no name), and plays every card. */
  async function finishTheCards(typedName: string | null) {
    root = createRoot(host);
    await act(async () => {
      root!.render(
        <ChanceGame pack={MADE_UP_PACK} initialGroupCode={GROUP} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    if (typedName) {
      const nameInput = host.querySelector('[data-testid="name-input"]') as HTMLInputElement;
      await act(async () => {
        setInputValue(nameInput, typedName);
      });
    }
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flushUi();

    for (let i = 0; i < MADE_UP_PACK.cards.length; i += 1) {
      const tapZero = host.querySelector('[data-testid="tap-0"]') as HTMLButtonElement | null;
      if (tapZero) {
        await act(async () => {
          tapZero.click();
        });
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await flushUi(4);
      await act(async () => {
        (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
      });
      await flushUi(8);
    }
  }

  const savePanel = () => host.querySelector('[data-testid="save-error"]');
  const retryButton = () => host.querySelector('[data-testid="save-retry-button"]') as HTMLButtonElement | null;
  const nameBox = () => host.querySelector('[data-testid="conflict-name-input"]') as HTMLInputElement | null;
  const saveNameButton = () =>
    host.querySelector('[data-testid="conflict-save-button"]') as HTMLButtonElement | null;

  it.each<{ label: string; refusal: Reply; refusalCopy: string; unrelated: Reply }>([
    {
      label: "409 name taken, then an unrelated 422",
      refusal: REFUSED_TAKEN,
      refusalCopy: TAKEN_COPY,
      unrelated: UNRELATED_422,
    },
    {
      label: "422 nickname_refused, then a 503",
      refusal: REFUSED_BY_RULE,
      refusalCopy: BY_RULE_COPY,
      unrelated: SERVICE_BUSY,
    },
    {
      label: "409 name taken, then a dropped request",
      refusal: REFUSED_TAKEN,
      refusalCopy: TAKEN_COPY,
      unrelated: "dropped",
    },
  ])(
    "opens the name box and saves nothing under an automatic name ($label)",
    async ({ refusal, refusalCopy, unrelated }) => {
      // 1 + 2. The typed name is refused: the page says why and asks for another one.
      nextReply = refusal;
      await finishTheCards(FIRST_NAME);
      expect(postNicknames).toEqual([FIRST_NAME]);
      expect(savePanel()?.textContent).toContain(refusalCopy);
      expect(nameBox()).not.toBeNull();
      expect(retryButton()).toBeNull();

      // 3. The replacement fails for a reason that is not about the name.
      nextReply = unrelated;
      await act(async () => {
        setInputValue(nameBox()!, REPLACEMENT);
      });
      await act(async () => {
        saveNameButton()!.click();
      });
      await flushUi();
      expect(postNicknames).toEqual([FIRST_NAME, REPLACEMENT]);
      expect(savePanel()?.textContent).toContain(UNRELATED_FAILURE_COPY);
      expect(retryButton()?.textContent).toBe("Try saving again");
      expect(nameBox()).toBeNull();

      // 4. "Try saving again" asks for a name. Nothing is sent, least of all "Player NNNN".
      nextReply = "accept";
      await act(async () => {
        retryButton()!.click();
      });
      await flushUi();
      expect(postNicknames).toEqual([FIRST_NAME, REPLACEMENT]);
      expect(postNicknames.some((n) => AUTOMATIC_NAME.test(n))).toBe(false);
      expect(retryButton()).toBeNull();
      expect(nameBox()).not.toBeNull();
      // The replacement the guest typed is still there, and the page does not say it was refused.
      expect(nameBox()!.value).toBe(REPLACEMENT);
      expect(savePanel()?.textContent).toContain(UNRELATED_FAILURE_COPY);
      expect(savePanel()?.textContent).not.toContain(refusalCopy);
      expect(saveNameButton()!.textContent).toBe("Save name");
      expect(saveNameButton()!.disabled).toBe(false);
      // Nothing was saved on this device under either name while the save is still open.
      expect(loadLastPlayerName()).toBe("");
      expect(loadGame(MADE_UP_PACK)?.here[0]?.name).toBe("You");

      // The guest's own tap on "Save name" is what sends the score, under the name they chose.
      await act(async () => {
        saveNameButton()!.click();
      });
      await flushUi();
      expect(postNicknames).toEqual([FIRST_NAME, REPLACEMENT, REPLACEMENT]);
      expect(savePanel()).toBeNull();
      expect(nameBox()).toBeNull();
      expect(loadLastPlayerName()).toBe(REPLACEMENT);
      const saved = loadGame(MADE_UP_PACK);
      expect(saved?.here[0]?.name).toBe(REPLACEMENT);
      expect(saved?.here[0]?.guesses).toHaveLength(MADE_UP_PACK.cards.length);
      expect(saved?.refusedBoardName).toBeUndefined();
    },
  );

  it.each<{ label: string; typedName: string | null }>([
    { label: "a typed name", typedName: FIRST_NAME },
    { label: "no typed name", typedName: null },
  ])("still retries the save at once when no name was refused ($label)", async ({ typedName }) => {
    nextReply = SERVICE_BUSY;
    await finishTheCards(typedName);
    expect(postNicknames).toHaveLength(1);
    expect(savePanel()?.textContent).toContain(UNRELATED_FAILURE_COPY);
    expect(nameBox()).toBeNull();
    expect(retryButton()).not.toBeNull();

    nextReply = "accept";
    await act(async () => {
      retryButton()!.click();
    });
    await flushUi();

    // One tap, one more save, under the same name as the first try.
    expect(postNicknames).toHaveLength(2);
    expect(postNicknames[1]).toBe(postNicknames[0]);
    if (typedName) {
      expect(postNicknames[0]).toBe(typedName);
    } else {
      // A guest who never typed a name keeps the automatic one: nobody refused anything.
      expect(postNicknames[0]).toMatch(AUTOMATIC_NAME);
    }
    expect(savePanel()).toBeNull();
    expect(nameBox()).toBeNull();
  });

  it("does not send a refused second player's name again (two players on one phone)", async () => {
    // Two people finished on one phone, then opened a friend's invite.
    const finished = (name: string, guesses: number[], seconds: number): PlayerEntry => ({
      ...emptyEntry(MADE_UP_PACK, name, "here"),
      guesses,
      times: [seconds],
    });
    saveGame({
      packId: MADE_UP_PACK.id,
      phase: "results",
      index: MADE_UP_PACK.cards.length - 1,
      turn: 0,
      here: [finished(FIRST_NAME, [1, 0], 3), finished(SECOND_PLAYER, [0, 1], 5)],
      link: [],
    });
    root = createRoot(host);
    await act(async () => {
      root!.render(
        <ChanceGame pack={MADE_UP_PACK} initialGroupCode={GROUP} isLegacyPack={false} isToday={true} />,
      );
    });
    await flushUi();

    // The board takes the first player and refuses the second player's name.
    nextReply = (nickname) => (nickname === SECOND_PLAYER ? REFUSED_TAKEN : "accept");
    await act(async () => {
      (host.querySelector('[data-testid="add-my-game-btn"]') as HTMLButtonElement).click();
    });
    await flushUi();
    expect(postNicknames).toEqual([FIRST_NAME, SECOND_PLAYER]);
    expect(nameBox()).not.toBeNull();

    // The replacement fails for a reason that is not about the name.
    nextReply = SERVICE_BUSY;
    await act(async () => {
      setInputValue(nameBox()!, REPLACEMENT);
    });
    await act(async () => {
      saveNameButton()!.click();
    });
    await flushUi();
    expect(postNicknames).toEqual([FIRST_NAME, SECOND_PLAYER, REPLACEMENT]);
    expect(retryButton()).not.toBeNull();

    // "Try saving again" asks for the name again. The refused one is not sent a second time.
    nextReply = (nickname) => (nickname === SECOND_PLAYER ? REFUSED_TAKEN : "accept");
    await act(async () => {
      retryButton()!.click();
    });
    await flushUi();
    expect(postNicknames).toEqual([FIRST_NAME, SECOND_PLAYER, REPLACEMENT]);
    expect(retryButton()).toBeNull();
    expect(nameBox()!.value).toBe(REPLACEMENT);

    await act(async () => {
      saveNameButton()!.click();
    });
    await flushUi();
    expect(postNicknames).toEqual([FIRST_NAME, SECOND_PLAYER, REPLACEMENT, REPLACEMENT]);
    expect(savePanel()).toBeNull();
    expect(loadGame(MADE_UP_PACK)?.here.map((p) => p.name)).toEqual([FIRST_NAME, REPLACEMENT]);
  });
});
