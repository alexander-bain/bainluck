/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot } from "react-dom/client";

import { BotsResult } from "@/app/guess/BotsResult";
import * as guessAnalytics from "@/lib/guess/analytics";
import { botsHeadline, botsRecordLine, keepBotsMet, keepsBotsRecord, loadBots, metBotsOn, type BotGame } from "@/lib/guess/bots";
import { fullGuess, packMax } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack } from "@/lib/guess/types";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const PACK: GamePack = { ...GUESS_PACK, id: "2025-11-18", code: "bots01" };
const BEST = PACK.cards.map((card) => fullGuess(card));
const WHY = PACK.cards.map((_, i) => `Reason ${i + 1}.`);
const raw = (key: string, name: string, more: object = {}) => ({ key, name, answers: BEST, reasons: WHY, ...more });
const bot = (name: string, points: number): BotGame => ({ key: name.toLowerCase(), name, points, answers: BEST, reasons: WHY });

describe("#15273: the AI bots are the rivals after card 15", () => {
  const realFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const find = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
  const answerWith = (body: unknown, ok = true) => {
    globalThis.fetch = jest.fn(async () => ({ ok, json: async () => body }) as unknown as Response) as typeof fetch;
  };

  beforeEach(() => {
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    window.localStorage.clear();
    jest.restoreAllMocks();
    globalThis.fetch = realFetch;
  });

  test("a bot is scored like a player, and one that can't be read is left out", async () => {
    answerWith({
      bots: [
        raw("fable", "Fable"),
        raw("astra", "Astra", { answers: BEST.slice(1) }),
        raw("gemini", "Gemini", { answers: BEST.map(() => 9999) }),
        null,
      ],
    });
    const bots = await loadBots(PACK);
    expect(bots.map(({ name, points }) => [name, points])).toEqual([["Fable", packMax(PACK)]]);
    expect(String(jest.mocked(globalThis.fetch).mock.calls[0][0])).toContain("/api/guess/bots?day=2025-11-18");
  });

  test("no reply, a refusal and an odd reply are all no bots", async () => {
    answerWith({}, false);
    expect(await loadBots(PACK)).toEqual([]);
    answerWith({ entries: [] });
    expect(await loadBots(PACK)).toEqual([]);
    globalThis.fetch = jest.fn().mockRejectedValue(new Error("offline")) as typeof fetch;
    expect(await loadBots(PACK)).toEqual([]);
  });

  test("the headline claims only what the scores show", () => {
    const three = [bot("Fable", 150), bot("Astra", 140), bot("Gemini", 130)];
    expect(botsHeadline(151, three)).toBe("You beat all 3 AI bots!");
    expect(botsHeadline(150, three)).toBe("You beat Astra and Gemini.");
    expect(botsHeadline(130, three)).toBe("You tied Gemini.");
    expect(botsHeadline(10, three)).toBe("The AI bots beat you today.");
    expect(botsHeadline(151, three.slice(0, 2))).toBe("You beat both AI bots!");
    expect([151, 150, 149].map((mine) => botsHeadline(mine, three.slice(0, 1)))).toEqual([
      "You beat Fable!",
      "You tied Fable.",
      "Fable beat you today.",
    ]);
  });

  test("scores come highest first, and a tap opens one bot's reasons", async () => {
    await act(async () => root.render(<BotsResult pack={PACK} mine={140} bots={[bot("Fable", 150), bot("Astra", 140)]} />));
    expect([...host.querySelectorAll("ol li")].map((row) => row.textContent)).toEqual(["Fable150", "You140", "Astra140"]);
    expect(find("bots-reasons")).toBeNull();
    await act(async () => find("bots-open-astra")?.click());
    expect(find("bots-reasons")?.children).toHaveLength(15);
    expect(find("bots-reasons")?.textContent).toContain("Reason 15.");
    await act(async () => find("bots-open-astra")?.click());
    expect(find("bots-reasons")).toBeNull();
  });

  test("bots shown in one day's results are kept for that day alone", () => {
    expect(metBotsOn(PACK.id)).toBe(false);
    keepBotsMet(PACK.id);
    expect(metBotsOn(PACK.id)).toBe(true);
    expect(metBotsOn("2025-11-19")).toBe(false);
    expect(keepsBotsRecord()).toBe(false);
  });

  test("someone signed out is offered a record, and a sign-in starts from it", async () => {
    const shown = jest.spyOn(guessAnalytics, "trackGuessSignInGateShown").mockImplementation(() => undefined);
    const tapped = jest.spyOn(guessAnalytics, "trackGuessSignInGateTap").mockImplementation(() => undefined);
    const signIn = { error: null, onApple: jest.fn(), onGoogle: jest.fn() };
    await act(async () => root.render(<BotsResult pack={PACK} mine={140} bots={[bot("Fable", 150)]} signIn={signIn} />));
    expect(find("bots-sign-in-choices")).toBeNull();
    expect(shown).not.toHaveBeenCalled();
    await act(async () => find("bots-sign-in-button")?.click());
    expect(shown).toHaveBeenCalledTimes(1);
    expect(keepsBotsRecord()).toBe(false);
    await act(async () => find("bots-sign-in-google")?.click());
    expect(signIn.onGoogle).toHaveBeenCalledTimes(1);
    expect(signIn.onApple).not.toHaveBeenCalled();
    expect(tapped).toHaveBeenCalledWith({ game: "daily", action: "google" });
    // The bots are there tomorrow too, whatever link that visit opens with.
    expect(keepsBotsRecord()).toBe(true);
  });

  test("someone signed in sees the record in place of the offer", async () => {
    const signIn = { error: null, onApple: jest.fn(), onGoogle: jest.fn() };
    const record = { beat_days: 2, total_days: 3 };
    await act(async () =>
      root.render(<BotsResult pack={PACK} mine={140} bots={[bot("Fable", 130)]} record={record} signIn={signIn} />),
    );
    expect(find("bots-record")?.textContent).toBe("You've beaten every AI bot on 2 of 3 days so far.");
    expect(find("bots-sign-in-ask")).toBeNull();
    expect(keepsBotsRecord()).toBe(true);
    expect(botsRecordLine({ beat_days: 0, total_days: 1 })).toBe("You've beaten every AI bot on 0 of 1 day so far.");
  });

  test("while it isn't known who is playing, there is neither", async () => {
    await act(async () => root.render(<BotsResult pack={PACK} mine={140} bots={[bot("Fable", 150)]} />));
    expect(find("bots-record")).toBeNull();
    expect(find("bots-sign-in-ask")).toBeNull();
    expect(keepsBotsRecord()).toBe(false);
  });

  test("with no bots nothing is drawn, a record included", async () => {
    await act(async () =>
      root.render(<BotsResult pack={PACK} mine={140} bots={[]} record={{ beat_days: 1, total_days: 1 }} />),
    );
    expect(host.innerHTML).toBe("");
    expect(keepsBotsRecord()).toBe(false);
  });
});
