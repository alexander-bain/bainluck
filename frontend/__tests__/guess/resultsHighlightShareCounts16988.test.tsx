/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockAuthState = {
  user: null,
  isAuthenticated: false,
  isLoading: false,
  isAuthAvailable: false,
  authError: null,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  getToken: jest.fn(async () => null),
};

jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

import ChanceGame from "@/app/guess/ChanceGame";
import {
  recordDailyFunnelStep,
  resetDailyFunnelAttributionForTests,
} from "@/lib/guess/dailyFunnelAttribution";
import { emptyEntry, fullGuess, totalPoints } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { RESULTS_HIGHLIGHT_TAG } from "@/lib/guess/oneQuestion";
import { saveBetCheckAnswer, saveGame } from "@/lib/guess/storage";
import type { GamePack } from "@/lib/guess/types";
import {
  OPENER_SEND_TEST,
  OPENER_SEND_VERSIONS,
  SURPRISE_SEND_TEST,
  SURPRISE_SEND_VERSIONS,
  countVersionStep,
  drawVersion,
  resetVersionsForTests,
} from "@/lib/guess/versions";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DAY_ID = "2024-07-10";

function makePack(): GamePack {
  return {
    ...GUESS_PACK,
    id: DAY_ID,
    code: "hl1",
    cards: GUESS_PACK.cards.map((c, idx) => ({
      ...c,
      id: `hl-${idx + 1}`,
      prompt: `Sample prompt ${idx + 1}`,
      short: `Card ${idx + 1}`,
      context: `Context ${idx + 1}`,
    })),
  };
}

function makeFinishedEntry(pack: GamePack, missIndex = 1) {
  const entry = emptyEntry(pack, "You", "here");
  entry.entryId = 902;
  pack.cards.forEach((c, idx) => {
    const right = fullGuess(c);
    if (idx === missIndex) {
      if (c.kind === "side") entry.guesses[idx] = right === 1 ? 0 : 1;
      else if (c.kind === "versus" || c.kind === "four" || c.kind === "leader") entry.guesses[idx] = right === 0 ? 1 : 0;
      else if (c.kind === "chance") entry.guesses[idx] = right >= 50 ? 10 : 90;
      else entry.guesses[idx] = right;
    } else {
      entry.guesses[idx] = right;
    }
  });
  entry.times = [10, 15, 20];
  return entry;
}

function mockJsonResponse(status: number, body: unknown): Response {
  const text = JSON.stringify(body);
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => text,
    headers: new Headers({ "Content-Type": "application/json" }),
  } as Response;
}

async function flushUi(ticks = 10) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

interface RecordedCalls {
  funnel: Array<Record<string, unknown>>;
  versions: Array<{ test: string; version: string; steps: string[]; utm_source?: string; utm_content?: string }>;
  sharedUrls: string[];
}

function installFetchAndShareSpies(pack: GamePack, myPoints: number): RecordedCalls {
  const calls: RecordedCalls = { funnel: [], versions: [], sharedUrls: [] };

  Object.defineProperty(navigator, "share", {
    configurable: true,
    value: jest.fn(async (data: { url?: string }) => {
      if (data?.url) calls.sharedUrls.push(data.url);
    }),
  });

  globalThis.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const rawBody = typeof init?.body === "string" ? init.body : "";
    if (url.includes("/api/guess/funnel/event") && rawBody) {
      calls.funnel.push(JSON.parse(rawBody));
      return mockJsonResponse(200, { ok: true });
    }
    if (url.includes("/api/guess/versions/step") && rawBody) {
      calls.versions.push(JSON.parse(rawBody));
      return mockJsonResponse(200, { ok: true });
    }
    if (url.includes("/api/guess/board")) {
      return mockJsonResponse(200, {
        day: pack.id,
        edition_code: pack.code,
        steps: pack.steps.map((st) => ({ name: st.name })),
        page: 1,
        page_size: 20,
        total_pages: 1,
        total_count: 10,
        entries: [{ entry_id: 902, rank: 2, nickname: "You", points: myPoints, is_me: true, is_group: false }],
        me: { entry_id: 902, rank: 2, nickname: "You", points: myPoints, is_me: true, is_group: false },
        score_curve: [{ bucket: 0, count: 10 }],
      });
    }
    if (url.includes("/api/guess/groups/")) {
      return mockJsonResponse(200, {
        group_code: "grp1",
        day: pack.id,
        edition_code: pack.code,
        entries: [
          {
            entry_id: 902,
            nickname: "You",
            points: myPoints,
            answers: makeFinishedEntry(pack).guesses,
            step_times: [10, 15, 20],
            created_at: `${DAY_ID}T18:00:00Z`,
          },
        ],
      });
    }
    return mockJsonResponse(200, { ok: true });
  }) as typeof fetch;

  return calls;
}

function versionStepCount(calls: RecordedCalls, test: string, step: string): number {
  return calls.versions
    .filter((body) => body.test === test)
    .flatMap((body) => body.steps)
    .filter((s) => s === step).length;
}

function funnelStepCount(calls: RecordedCalls, step: string): number {
  return calls.funnel.filter((body) => body.step === step).length;
}

function pinRandomForVersion(version: string) {
  // For ["a", "b"], 0.1 -> "a", 0.9 -> "b".
  return jest.spyOn(Math, "random").mockReturnValue(version === "b" ? 0.9 : 0.1);
}

describe("Post-score results highlight share never credits pre-score share_2.question_share (#16988)", () => {
  const origFetch = globalThis.fetch;
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    resetDailyFunnelAttributionForTests();
    resetVersionsForTests();
    saveBetCheckAnswer("no");
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    window.scrollTo = jest.fn();
  });

  afterEach(async () => {
    jest.restoreAllMocks();
    if (root) {
      await act(async () => {
        root!.unmount();
      });
      root = null;
    }
    host.remove();
    globalThis.fetch = origFetch;
  });

  async function renderAndClickHighlightSend(pack: GamePack, search: string) {
    const me = makeFinishedEntry(pack, 1);
    const myPoints = totalPoints(pack, me);
    saveGame({
      packId: pack.id,
      groupCode: "grp1",
      boardEntryId: 902,
      boardEntryKey: "k-902",
      boardNickname: "You",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    window.history.replaceState({}, "", `/guess${search}`);
    const calls = installFetchAndShareSpies(pack, myPoints);

    await act(async () => {
      root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode="grp1" />);
    });
    await flushUi(12);

    const btn = host.querySelector('[data-testid="share-highlight-panel"] [data-testid="ask-a-friend-send"]') as HTMLButtonElement | null;
    expect(btn).not.toBeNull();
    await act(async () => {
      btn!.click();
    });
    await flushUi(8);
    return { calls, me };
  }

  test.each([
    { share2: "a", withOpener: false },
    { share2: "b", withOpener: false },
    { share2: "a", withOpener: true },
    { share2: "b", withOpener: true },
  ])(
    "results-only highlight send (share_2=$share2, opener=$withOpener) logs overall funnel question_share without share_2.question_share",
    async ({ share2, withOpener }) => {
      const pack = makePack();
      const search = `?day=${pack.id}&utm_source=meta&utm_medium=paid&utm_content=ad_1&group=grp1`;
      window.history.replaceState({}, "", `/guess${search}`);
      const randSpy = pinRandomForVersion(share2);
      drawVersion(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, pack.id);
      if (withOpener) {
        drawVersion(OPENER_SEND_TEST, OPENER_SEND_VERSIONS, pack.id);
      }
      randSpy.mockRestore();

      const { calls, me } = await renderAndClickHighlightSend(pack, search);

      expect(funnelStepCount(calls, "question_share")).toBe(1);
      expect(calls.funnel.find((b) => b.step === "question_share")).toMatchObject({
        step: "question_share",
        utm_source: "meta",
        utm_content: "ad_1",
      });
      expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(0);
      expect(versionStepCount(calls, OPENER_SEND_TEST, "rival_share")).toBe(0);

      // Highlight share URL retains the exact card and player's choice.
      expect(calls.sharedUrls).toHaveLength(1);
      const sharedUrl = new URL(calls.sharedUrls[0]);
      expect(sharedUrl.searchParams.get("utm_content")).toBe(RESULTS_HIGHLIGHT_TAG);
      expect(sharedUrl.searchParams.get("day")).toBe(pack.id);
      const cardParam = sharedUrl.searchParams.get("card");
      const cardIdx = cardParam ? Number(cardParam) - 1 : 0;
      expect(sharedUrl.searchParams.get("ask")).toBe(String(me.guesses[cardIdx]));
    },
  );

  test("warm-up rival_share followed by results highlight keeps share_3.rival_share at 1 and share_2.question_share at 0", async () => {
    const pack = makePack();
    const search = `?day=${pack.id}&utm_source=meta&utm_medium=paid&utm_content=ad_2&group=grp1`;
    window.history.replaceState({}, "", `/guess${search}`);
    const randSpy = pinRandomForVersion("b");
    drawVersion(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, pack.id);
    drawVersion(OPENER_SEND_TEST, OPENER_SEND_VERSIONS, pack.id);
    randSpy.mockRestore();

    // Warm-up send before finishing the 15 cards.
    const me = makeFinishedEntry(pack, 1);
    const calls = installFetchAndShareSpies(pack, totalPoints(pack, me));
    expect(
      recordDailyFunnelStep("question_share", {
        roundKey: pack.id,
        search,
        versionStep: "rival_share",
      }),
    ).toBe(true);
    await flushUi(6);

    expect(versionStepCount(calls, OPENER_SEND_TEST, "rival_share")).toBe(1);
    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(0);
    expect(funnelStepCount(calls, "question_share")).toBe(1);

    // Now finish and send the results highlight.
    saveGame({
      packId: pack.id,
      groupCode: "grp1",
      boardEntryId: 902,
      boardEntryKey: "k-902",
      boardNickname: "You",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode="grp1" />);
    });
    await flushUi(12);
    const btn = host.querySelector('[data-testid="share-highlight-panel"] [data-testid="ask-a-friend-send"]') as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    await flushUi(8);

    expect(versionStepCount(calls, OPENER_SEND_TEST, "rival_share")).toBe(1);
    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(0);
    expect(funnelStepCount(calls, "question_share")).toBe(1);
  });

  test("pre-score card send credits share_2.question_share exactly once (including when followed by results highlight)", async () => {
    const pack = makePack();
    const search = `?day=${pack.id}&utm_source=meta&utm_medium=paid&utm_content=ad_3&group=grp1`;
    window.history.replaceState({}, "", `/guess${search}`);
    const randSpy = pinRandomForVersion("b");
    drawVersion(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, pack.id);
    randSpy.mockRestore();

    const me = makeFinishedEntry(pack, 1);
    const calls = installFetchAndShareSpies(pack, totalPoints(pack, me));
    expect(recordDailyFunnelStep("question_share", { roundKey: pack.id, search })).toBe(true);
    await flushUi(6);
    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(1);

    // Following up with a results highlight send keeps share_2.question_share at 1.
    saveGame({
      packId: pack.id,
      groupCode: "grp1",
      boardEntryId: 902,
      boardEntryKey: "k-902",
      boardNickname: "You",
      phase: "results",
      index: pack.cards.length - 1,
      turn: 0,
      here: [me],
      link: [],
    });
    await act(async () => {
      root!.render(<ChanceGame pack={pack} isLegacyPack={false} isToday={true} initialGroupCode="grp1" />);
    });
    await flushUi(12);
    const btn = host.querySelector('[data-testid="share-highlight-panel"] [data-testid="ask-a-friend-send"]') as HTMLButtonElement;
    await act(async () => {
      btn.click();
    });
    await flushUi(8);

    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(1);
    expect(funnelStepCount(calls, "question_share")).toBe(1);
  });

  test("versions.ts defense-in-depth blocks share_2.question_share once card_15_finish is counted", async () => {
    const pack = makePack();
    const search = `?day=${pack.id}&utm_source=meta&utm_medium=paid&utm_content=ad_4`;
    window.history.replaceState({}, "", `/guess${search}`);
    const randSpy = pinRandomForVersion("b");
    drawVersion(SURPRISE_SEND_TEST, SURPRISE_SEND_VERSIONS, pack.id);
    randSpy.mockRestore();

    const calls = installFetchAndShareSpies(pack, 100);
    countVersionStep("card_15_finish", pack.id, { utm_source: "meta", utm_content: "ad_4" });
    await flushUi(6);
    countVersionStep("question_share", pack.id, { utm_source: "meta", utm_content: "ad_4" });
    await flushUi(6);

    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "card_15_finish")).toBe(1);
    expect(versionStepCount(calls, SURPRISE_SEND_TEST, "question_share")).toBe(0);
  });

  test.each([
    { label: "direct", search: `?day=${DAY_ID}&group=grp1`, expectedSource: "direct", expectedContent: "none" },
    {
      label: "friend",
      search: `?day=${DAY_ID}&utm_source=share&utm_content=one_question&group=grp1`,
      expectedSource: "share",
      expectedContent: "one_question",
    },
  ])(
    "$label results highlight control sends zero /versions/step requests and preserves funnel attribution & URL",
    async ({ search, expectedSource, expectedContent }) => {
      const pack = makePack();
      const { calls, me } = await renderAndClickHighlightSend(pack, search);

      expect(calls.versions).toHaveLength(0);
      expect(funnelStepCount(calls, "question_share")).toBe(1);
      expect(calls.funnel.find((b) => b.step === "question_share")).toMatchObject({
        step: "question_share",
        utm_source: expectedSource,
        utm_content: expectedContent,
      });

      expect(calls.sharedUrls).toHaveLength(1);
      const sharedUrl = new URL(calls.sharedUrls[0]);
      expect(sharedUrl.searchParams.get("utm_content")).toBe(RESULTS_HIGHLIGHT_TAG);
      const cardParam = sharedUrl.searchParams.get("card");
      const cardIdx = cardParam ? Number(cardParam) - 1 : 0;
      expect(sharedUrl.searchParams.get("ask")).toBe(String(me.guesses[cardIdx]));
    },
  );
});
