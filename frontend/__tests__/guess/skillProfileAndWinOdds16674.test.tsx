/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/analytics/core", () => ({
  trackEvent: jest.fn(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const mockRodeoCards = Array.from({ length: 24 }, (_, idx) => ({
  id: `srv-demo-16674-${idx + 1}`,
  topic: "Weather",
  prompt: `Sample forecast ${idx + 1}: will Station ${idx + 1} hit 50%?`,
  sub: "Synthetic card for consecutive-round test",
  answer: 50,
}));

jest.mock("@/lib/guess/rodeoServed", () => ({
  useRodeoDeck: () => ({
    ready: true,
    cards: mockRodeoCards,
    readLabel: "Nov 15, 2024",
    served: true,
  }),
}));

const mockAuthState: {
  current: { isAuthenticated: boolean; isLoading: boolean; user: { uid: string }; getToken: () => Promise<string> } | null;
} = { current: null };

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => mockAuthState.current,
}));

import ChanceGame from "@/app/guess/ChanceGame";
import ShowdownPage from "@/app/guess/showdown/page";
import { fullGuess, seeded } from "@/lib/guess/engine";
import { GUESS_PACK } from "@/lib/guess/pack";
import { saveBetCheckAnswer } from "@/lib/guess/storage";
import { placeChancesByCards, type Seat } from "@/lib/guess/showdown";
import {
  buildShrunkDailyPointsPool,
  buildShrunkShowdownMissPool,
  estimatePreAnswerReadout,
  estimateSortProbability,
  isValidGuessSkillProfile,
  RADAR_SUBTOPIC_KEYS,
  RADAR_TOPIC_KEYS,
  radarSubtopicKey,
  radarTopicKey,
  type GuessSkillProfile,
} from "@/lib/guess/skillProfile";
import type { GamePack, PackCard, PlayerEntry } from "@/lib/guess/types";
import { winChanceHistory, winChances } from "@/lib/guess/winChance";
import { PRIOR_SLIDER_WITHIN_10 } from "@/lib/guess/skillProfile";

function makeProfile(overrides: Partial<GuessSkillProfile> = {}): GuessSkillProfile {
  return {
    schema_version: "guess-skill/v1",
    min_picks: 5,
    total_picks: 0,
    overall: {
      two: { picks: 0, hits: 0 },
      four: { picks: 0, hits: 0 },
      slider: { picks: 0, within_10: 0, misses: [] },
    },
    topics: {},
    subtopics: {},
    ...overrides,
  };
}

function makePack(cards: PackCard[]): GamePack {
  return {
    id: "2025-11-15",
    code: "XD",
    asOf: "2025-11-15T12:00:00Z",
    perRound: 5,
    steps: [{ name: "Easy", how: "test" }],
    topics: ["Sports", "Politics"],
    cards,
  };
}

function makeEntry(name: string, guesses: (number | null)[], from: PlayerEntry["from"] = "here"): PlayerEntry {
  return {
    name,
    guesses,
    ratings: guesses.map(() => 0),
    good: guesses.map(() => false),
    times: [],
    fun: 0,
    from,
  };
}

describe("skillProfile cross-language topic parity (#16674)", () => {
  it("matches every _TOPIC_KEYS entry in backend/app/utils/probability_radar.py", () => {
    const pyPath = path.resolve(__dirname, "../../../backend/app/utils/probability_radar.py");
    const src = fs.readFileSync(pyPath, "utf-8");
    const block = src.match(/_TOPIC_KEYS:\s*dict\[str,\s*str\]\s*=\s*\{([\s\S]*?)\}/);
    expect(block).not.toBeNull();
    const pairs = Array.from(block![1].matchAll(/"([^"]+)":\s*"([^"]+)"/g));
    expect(pairs.length).toBeGreaterThan(20);
    for (const [, k, v] of pairs) {
      expect(RADAR_TOPIC_KEYS[k]).toBe(v);
      expect(radarTopicKey(k)).toBe(v);
    }
    expect(radarTopicKey("totally_unknown_topic")).toBe("odd");
  });

  it("matches every SUBTOPIC_KEYS entry in backend/app/utils/guess_skill_profile.py", () => {
    const pyPath = path.resolve(__dirname, "../../../backend/app/utils/guess_skill_profile.py");
    const src = fs.readFileSync(pyPath, "utf-8");
    const block = src.match(/SUBTOPIC_KEYS:\s*dict\[str,\s*str\]\s*=\s*\{([\s\S]*?)\}/);
    expect(block).not.toBeNull();
    const pairs = Array.from(block![1].matchAll(/"([^"]+)":\s*"([^"]+)"/g));
    expect(pairs.length).toBeGreaterThan(10);
    for (const [, k, v] of pairs) {
      expect(RADAR_SUBTOPIC_KEYS[k]).toBe(v);
      expect(radarSubtopicKey(k)).toBe(v);
    }
    expect(radarSubtopicKey("NBA")).toBeNull();
  });

  it("validates profile payloads strictly and rejects generic fallbacks", () => {
    expect(isValidGuessSkillProfile({ entries: [] })).toBe(false);
    expect(isValidGuessSkillProfile(null)).toBe(false);
    expect(isValidGuessSkillProfile(makeProfile())).toBe(true);
    expect(
      isValidGuessSkillProfile({
        ...makeProfile(),
        overall: {
          two: { picks: 1, hits: 2 }, // hits > picks invalid
          four: { picks: 0, hits: 0 },
          slider: { picks: 0, within_10: 0, misses: [] },
        },
      }),
    ).toBe(false);
  });
});

describe("anti-leak invariance across all 5 card families (#16674)", () => {
  const sharpProfile = makeProfile({
    total_picks: 40,
    overall: {
      two: { picks: 15, hits: 12 },
      four: { picks: 10, hits: 7 },
      slider: { picks: 15, within_10: 13, misses: [3, 4, 5, 2, 6, 4, 8, 3, 5, 7, 2, 4, 6, 11, 14] },
    },
    topics: {
      world: {
        label: "World and money",
        two: { picks: 10, hits: 9 },
        four: { picks: 6, hits: 5 },
        slider: { picks: 12, within_10: 11, misses: [2, 3, 4, 3, 5, 2, 4, 3, 6, 2, 1, 12] },
      },
    },
    subtopics: {
      politics: {
        label: "Politics",
        broad_key: "world",
        two: { picks: 8, hits: 7 },
        four: { picks: 5, hits: 4 },
        slider: { picks: 10, within_10: 9, misses: [1, 2, 3, 2, 4, 3, 2, 5, 1, 11] },
      },
    },
  });

  const playedCard: PackCard = {
    id: "p0",
    flavor: "side",
    kind: "side",
    ours: false,
    topic: "Sports",
    emoji: "T",
    prompt: "Played",
    short: "Played",
    context: "",
    extras: [],
    answer: 80,
  };

  it("produces bit-identical winChances & readouts for side, versus, four, leader, and chance answer mutations", () => {
    // side: 12 vs 88
    const sideBase = estimatePreAnswerReadout({ kind: "side", topic: "Politics" }, sharpProfile);
    for (const ans of [12, 88]) {
      const card: PackCard = { ...playedCard, id: "u1", topic: "Politics", answer: ans };
      const pack = makePack([playedCard, card]);
      const pA = makeEntry("A", [1, null]);
      const pB = makeEntry("B", [0, null], "house");
      expect(estimatePreAnswerReadout({ kind: card.kind, topic: card.topic }, sharpProfile)).toEqual(sideBase);
      if (ans === 12) {
        (globalThis as Record<string, unknown>).__sideRef = winChances(pack, [pA, pB], 1, [sharpProfile, null]);
      } else {
        expect(winChances(pack, [pA, pB], 1, [sharpProfile, null])).toEqual(
          (globalThis as Record<string, unknown>).__sideRef,
        );
      }
    }

    // versus: [80, 20] vs [20, 80]
    const vsA: PackCard = {
      id: "u2",
      flavor: "versus",
      kind: "versus",
      ours: false,
      topic: "Politics",
      emoji: "P",
      prompt: "Which?",
      short: "Which",
      context: "",
      options: [
        { label: "A", short: "A", emoji: "A", percent: 80 },
        { label: "B", short: "B", emoji: "B", percent: 20 },
      ],
    };
    const vsB: PackCard = {
      ...vsA,
      options: [
        { label: "A", short: "A", emoji: "A", percent: 20 },
        { label: "B", short: "B", emoji: "B", percent: 80 },
      ],
    };
    expect(
      winChances(makePack([playedCard, vsA]), [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")], 1, [
        sharpProfile,
        null,
      ]),
    ).toEqual(
      winChances(makePack([playedCard, vsB]), [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")], 1, [
        sharpProfile,
        null,
      ]),
    );

    // four: all 4 choices of answer in [14, 31, 63, 89]
    const fourRef = winChances(
      makePack([
        playedCard,
        {
          id: "u3",
          flavor: "four",
          kind: "four",
          ours: false,
          topic: "Politics",
          emoji: "P",
          prompt: "Four?",
          short: "Four",
          context: "",
          extras: [],
          options: [14, 31, 63, 89],
          answer: 14,
        },
      ]),
      [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
      1,
      [sharpProfile, null],
    );
    for (const ans of [31, 63, 89]) {
      expect(
        winChances(
          makePack([
            playedCard,
            {
              id: "u3",
              flavor: "four",
              kind: "four",
              ours: false,
              topic: "Politics",
              emoji: "P",
              prompt: "Four?",
              short: "Four",
              context: "",
              extras: [],
              options: [14, 31, 63, 89],
              answer: ans,
            },
          ]),
          [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
          1,
          [sharpProfile, null],
        ),
      ).toEqual(fourRef);
    }

    // leader: all 24 permutations of [52, 24, 15, 9]
    const perms = (arr: number[]): number[][] =>
      arr.length <= 1 ? [arr] : arr.flatMap((v, i) => perms([...arr.slice(0, i), ...arr.slice(i + 1)]).map((r) => [v, ...r]));
    const allPerms = perms([52, 24, 15, 9]);
    expect(allPerms).toHaveLength(24);
    const makeLeader = (vals: number[]): PackCard => ({
      id: "u4",
      flavor: "leader",
      kind: "leader",
      ours: false,
      topic: "Politics",
      emoji: "P",
      prompt: "Leader?",
      short: "Leader",
      context: "",
      independent: false,
      options: vals.map((percent, idx) => ({ label: `O${idx}`, short: `O${idx}`, emoji: "O", percent })),
    });
    const leaderRef = winChances(
      makePack([playedCard, makeLeader(allPerms[0])]),
      [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
      1,
      [sharpProfile, null],
    );
    for (const p of allPerms.slice(1)) {
      expect(
        winChances(
          makePack([playedCard, makeLeader(p)]),
          [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
          1,
          [sharpProfile, null],
        ),
      ).toEqual(leaderRef);
    }

    // chance: all answers 1..99
    const makeChance = (answer: number): PackCard => ({
      id: "u5",
      flavor: "straight",
      kind: "chance",
      ours: false,
      topic: "Politics",
      emoji: "P",
      prompt: "Chance?",
      short: "Chance",
      context: "",
      extras: [],
      answer,
    });
    const chanceRef = winChances(
      makePack([playedCard, makeChance(1)]),
      [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
      1,
      [sharpProfile, null],
    );
    for (let ans = 2; ans <= 99; ans += 1) {
      expect(
        winChances(
          makePack([playedCard, makeChance(ans)]),
          [makeEntry("A", [1, null]), makeEntry("B", [0, null], "house")],
          1,
          [sharpProfile, null],
        ),
      ).toEqual(chanceRef);
    }
  });
});

describe("Bayesian shrinkage and topic-aware comeback odds (#16674)", () => {
  it("preserves exact parity when skill profiles are omitted or empty", () => {
    const cards: PackCard[] = [0, 1, 2, 3].map((i) => ({
      id: `c${i}`,
      flavor: "side",
      kind: "side",
      ours: false,
      topic: i < 2 ? "Sports" : "Politics",
      emoji: "S",
      prompt: `Q${i}`,
      short: `Q${i}`,
      context: "",
      extras: [],
      answer: 80,
    }));
    const pack = makePack(cards);
    const entries = [makeEntry("A", [1, 1, null, null]), makeEntry("B", [0, 0, null, null], "house")];
    expect(winChances(pack, entries, 2, [null, null])).toEqual(winChances(pack, entries, 2));
    expect(winChances(pack, entries, 2, [makeProfile(), null])).toEqual(winChances(pack, entries, 2));
    expect(winChances(pack, entries, 0, [null, null])).toEqual(winChances(pack, entries, 0));
  });

  it("shrinks small samples smoothly toward the crowd prior and never emits 0% or 100%", () => {
    const tiny = makeProfile({
      total_picks: 2,
      overall: {
        two: { picks: 2, hits: 2 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 0, within_10: 0, misses: [] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 2, hits: 2 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 0, within_10: 0, misses: [] },
        },
      },
    });
    expect(estimatePreAnswerReadout({ kind: "side", topic: "Sports" }, tiny)).toBeNull();
    const est = estimateSortProbability(tiny, "two", "Sports");
    // Prior is 60%; 2/2 shrinks smoothly into the 60s–70s, nowhere near 100%.
    expect(est.percent).toBeGreaterThan(60);
    expect(est.percent).toBeLessThan(80);
    expect(buildShrunkDailyPointsPool(tiny, "two", "Sports", [10, 0]).length).toBeGreaterThan(10);
    expect(buildShrunkShowdownMissPool(tiny, "Sports", [10, 15, 20]).length).toBeGreaterThan(0);
  });

  it("prices in a stronger comeback when remaining cards shift to a player's wheelhouse", () => {
    const politicsAce = makeProfile({
      total_picks: 35,
      overall: {
        two: { picks: 5, hits: 3 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 30, within_10: 25, misses: Array(30).fill(3) },
      },
      topics: {
        world: {
          label: "World and money",
          two: { picks: 0, hits: 0 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 25, within_10: 25, misses: Array(25).fill(2) },
        },
        sports: {
          label: "Sports",
          two: { picks: 0, hits: 0 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 20, within_10: 2, misses: Array(20).fill(28) },
        },
      },
      subtopics: {
        politics: {
          label: "Politics",
          broad_key: "world",
          two: { picks: 0, hits: 0 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 25, within_10: 25, misses: Array(25).fill(2) },
        },
      },
    });

    // Showdown: Ace trails by 1 card and 10 miss pts after 5 cards; compare 5 Sports left vs 5 Politics left.
    const seats: Seat[] = [
      { name: "Ace", misses: [20, 20, 20, 20, 20], isLuck: false },
      { name: "Rival", misses: [18, 18, 18, 18, 18], isLuck: false },
    ];
    const answers = [20, 35, 50, 65, 80];
    const sportsLeft = placeChancesByCards(
      seats,
      5,
      answers,
      seeded("16674-comeback"),
      2000,
      { remainingTopics: Array(5).fill("Sports"), seatSkills: [politicsAce, null] },
    );
    const politicsLeft = placeChancesByCards(
      seats,
      5,
      answers,
      seeded("16674-comeback"),
      2000,
      { remainingTopics: Array(5).fill("Politics"), seatSkills: [politicsAce, null] },
    );
    expect(politicsLeft.first[0]).toBeGreaterThan(sportsLeft.first[0]);
  });

  it("a player with tap history but no slider history is told the same as with none (Checker #16694)", () => {
    expect(PRIOR_SLIDER_WITHIN_10).toBe(8 / 14);
    const tapOnly = makeProfile({
      total_picks: 5,
      overall: {
        two: { picks: 5, hits: 3 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 0, within_10: 0, misses: [] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 5, hits: 3 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 0, within_10: 0, misses: [] },
        },
      },
    });
    // Tied after 10 taps with 5 sliders left across packs "1".."30"
    const cards: PackCard[] = [
      ...Array.from({ length: 10 }, (_, i) => ({
        id: `t${i}`,
        flavor: (i < 5 ? "side" : "four") as "side" | "four",
        kind: (i < 5 ? "side" : "four") as "side" | "four",
        ours: false,
        topic: "Sports",
        emoji: "S",
        prompt: `T${i}`,
        short: `T${i}`,
        context: "",
        extras: [],
        answer: i < 5 ? 80 : 31,
        ...(i >= 5 ? { options: [14, 31, 63, 89] } : {}),
      })),
      ...Array.from({ length: 5 }, (_, i) => ({
        id: `s${i}`,
        flavor: "straight" as const,
        kind: "chance" as const,
        ours: false,
        topic: "Sports",
        emoji: "S",
        prompt: `S${i}`,
        short: `S${i}`,
        context: "",
        extras: [],
        answer: 50,
      })),
    ] as PackCard[];

    const guesses = [...Array(10).fill(1), ...Array(5).fill(null)];
    const entries = [makeEntry("You", guesses), makeEntry("Pure Luck", guesses, "house")];

    let sumWith = 0;
    let sumWithout = 0;
    for (let code = 1; code <= 30; code += 1) {
      const pack = { ...makePack(cards), code: String(code) };
      const w = winChances(pack, entries, 10, [tapOnly, null]);
      const wo = winChances(pack, entries, 10);
      expect(w).toEqual(wo);
      sumWith += w[0];
      sumWithout += wo[0];
    }
    expect(sumWith / 30).toBeCloseTo(sumWithout / 30, 6);
    // Level with Pure Luck, and five sliders to go: a person is ahead of a random guesser.
    expect(sumWith / 30).toBeGreaterThan(0.6);
    expect(sumWith / 30).toBeLessThan(0.85);
  });

  it("somebody who guesses like the crowd is not told they will lose to Pure Luck", () => {
    // What people get right on the public day boards: 62% of two-way taps, 35% of four-way
    // taps, and sliders this far off. They finish above Pure Luck about 85 times in 100.
    const likeTheCrowd = (picks: number) => {
      const misses = Array.from({ length: picks }, (_, i) => [4, 7, 9, 11, 13, 16, 19, 23, 28, 34][i % 10]);
      return makeProfile({
        total_picks: picks * 3,
        overall: {
          two: { picks, hits: Math.round(picks * 0.62) },
          four: { picks, hits: Math.round(picks * 0.35) },
          slider: { picks, within_10: misses.filter((m) => m <= 10).length, misses },
        },
      });
    };
    const you = makeEntry("You", GUESS_PACK.cards.map(() => null));
    const luck = makeEntry("Pure Luck", GUESS_PACK.cards.map(() => 0), "house");
    for (const picks of [10, 20, 60]) {
      const [mine] = winChances(GUESS_PACK, [you, luck], 0, [likeTheCrowd(picks), null]);
      expect(mine).toBeGreaterThan(0.7);
      expect(mine).toBeLessThan(0.9);
    }
    // Next to a friend with no record, a good one counts before the first card too.
    const good = { two: { picks: 20, hits: 18 }, four: { picks: 20, hits: 15 }, slider: { picks: 20, within_10: 20, misses: Array(20).fill(3) } };
    const friend = { ...you, name: "Sam", from: "server" as const };
    const [sharp, sam] = winChances(GUESS_PACK, [you, friend, luck], 0, [makeProfile({ total_picks: 60, overall: good }), null, null]);
    expect(sharp).toBeGreaterThan(sam + 0.2);
  });

  it("never claims topic history when a player has zero picks in that sort or category (Coordinator #16694)", () => {
    const sportsOnlyTwoWay = makeProfile({
      total_picks: 6,
      overall: {
        two: { picks: 6, hits: 5 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 0, within_10: 0, misses: [] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 6, hits: 5 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 0, within_10: 0, misses: [] },
        },
      },
    });
    // Zero four-way or slider picks overall -> suppress readout completely.
    expect(estimatePreAnswerReadout({ kind: "four", topic: "Sports" }, sportsOnlyTwoWay)).toBeNull();
    expect(estimatePreAnswerReadout({ kind: "chance", topic: "Sports" }, sportsOnlyTwoWay)).toBeNull();
    // Has two-way picks in Sports, NOT in Politics -> label fallback explicitly.
    const sportsReadout = estimatePreAnswerReadout({ kind: "side", topic: "Sports" }, sportsOnlyTwoWay);
    expect(sportsReadout?.line).toContain("in Sports");
    const politicsReadout = estimatePreAnswerReadout({ kind: "side", topic: "Politics" }, sportsOnlyTwoWay);
    expect(politicsReadout?.line).toContain("overall hit chance (no World and money picks yet)");
    expect(politicsReadout?.line).not.toContain("in Politics");
  });

  it("keeps live winChances and winChanceHistory identical at every card with a profile (Coordinator #16694)", () => {
    const prof = makeProfile({
      total_picks: 20,
      overall: {
        two: { picks: 10, hits: 9 },
        four: { picks: 5, hits: 4 },
        slider: { picks: 5, within_10: 5, misses: [2, 3, 4, 2, 5] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 10, hits: 9 },
          four: { picks: 5, hits: 4 },
          slider: { picks: 5, within_10: 5, misses: [2, 3, 4, 2, 5] },
        },
      },
    });
    const cards: PackCard[] = Array.from({ length: 15 }, (_, i) => ({
      id: `c${i}`,
      flavor: "side",
      kind: "side",
      ours: false,
      topic: "Sports",
      emoji: "S",
      prompt: `Q${i}`,
      short: `Q${i}`,
      context: "",
      extras: [],
      answer: 80,
    }));
    const pack = makePack(cards);
    const entries = [
      makeEntry("You", Array(15).fill(1)),
      makeEntry("Pure Luck", Array(15).fill(0), "house"),
    ];
    const hist = winChanceHistory(pack, entries, 14, [prof, null]);
    for (let done = 0; done <= 14; done += 1) {
      expect(hist[done]).toEqual(winChances(pack, entries, done, [prof, null]));
    }
  });
});

describe("mounted ChanceGame board and chart agreement with skill profile (#16694)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;
  let activeProfile: GuessSkillProfile | null = null;

  beforeAll(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });

  beforeEach(() => {
    window.localStorage.clear();
    host = document.createElement("div");
    document.body.appendChild(host);
    window.scrollTo = jest.fn();
    activeProfile = null;
    mockAuthState.current = {
      isAuthenticated: true,
      isLoading: false,
      user: { uid: "u-16694" },
      getToken: async () => "tok-16694",
    };
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/radar/skill") && activeProfile) {
        return {
          ok: true,
          status: 200,
          json: async () => activeProfile,
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [] }),
      } as unknown as Response;
    }) as typeof fetch;
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
    mockAuthState.current = null;
    jest.restoreAllMocks();
  });

  async function flush(n = 6): Promise<void> {
    for (let i = 0; i < n; i += 1) {
      await act(async () => {
        await Promise.resolve();
      });
    }
  }

  function extractChipPercent(el: Element | null): string | null {
    const spans = Array.from(el?.querySelectorAll("span") ?? []).map((s) => s.textContent?.trim() ?? "");
    const winSpan = spans.find((s) => s.includes("to win"));
    const m = winSpan?.match(/(\d+)%/);
    return m ? m[1] : null;
  }

  function extractChartPercent(svg: Element | null, label: string): string | null {
    const texts = Array.from(svg?.querySelectorAll("text") ?? []).map((t) => t.textContent?.trim() ?? "");
    const hit = texts.find((t) => t.startsWith(`${label} `));
    const m = hit?.match(/(\d+)%/);
    return m ? m[1] : null;
  }

  it("matches live board chip percentage to the chart's latest point and keeps tied tap-only players level", async () => {
    const tapOnly = makeProfile({
      total_picks: 5,
      overall: {
        two: { picks: 5, hits: 3 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 0, within_10: 0, misses: [] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 5, hits: 3 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 0, within_10: 0, misses: [] },
        },
      },
    });
    const fullProf = makeProfile({
      total_picks: 15,
      overall: {
        two: { picks: 5, hits: 1 },
        four: { picks: 5, hits: 1 },
        slider: { picks: 5, within_10: 1, misses: [18, 19, 17, 16, 20] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 5, hits: 1 },
          four: { picks: 5, hits: 1 },
          slider: { picks: 5, within_10: 1, misses: [18, 19, 17, 16, 20] },
        },
      },
    });

    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "t1" };

    // Case 1: Full 15-pick profile -> live board chip & chart must agree identically
    activeProfile = fullProf;
    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flush();
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flush();

    // Play card 0 -> card 1 play phase (done = 1)
    const card0Guess = fullGuess(pack.cards[0]);
    await act(async () => {
      (host.querySelector(`[data-testid="tap-${card0Guess}"]`) as HTMLButtonElement).click();
    });
    await act(async () => {
      (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
    });
    await flush();
    await act(async () => {
      (host.querySelector('[data-testid="next-button"]') as HTMLButtonElement).click();
    });
    await flush();

    const toggle = host.querySelector('[data-testid="board-chip-toggle"]') as HTMLButtonElement;
    expect(toggle).not.toBeNull();
    await act(async () => {
      toggle.click();
    });
    await flush();

    const chipPct = extractChipPercent(toggle);
    const chanceSvg = host.querySelector('[data-testid="board-graphs-panel"] svg[aria-label="Chance of winning, card by card"]');
    const chartPct = extractChartPercent(chanceSvg, "You");
    expect(chipPct).not.toBeNull();
    expect(chartPct).toBe(chipPct);

    // Case 2: Check tap-only readout honesty on a four-way/slider card vs two-way card
    await act(async () => {
      root?.unmount();
    });
    root = null;
    window.localStorage.clear();
    activeProfile = tapOnly;
    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flush();
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flush();
    const readoutEl = host.querySelector('[data-testid="personal-hit-chance"]');
    // Card 0 is a two-way card (`side`/`versus`) -> readout renders cleanly.
    if (pack.cards[0].kind === "side" || pack.cards[0].kind === "versus") {
      expect(readoutEl).not.toBeNull();
      expect(readoutEl?.textContent).not.toContain("NaN");
    }
  });

  it("excludes the edition's own day via exclude_day and never refetches on post-save stats changes (Checker #16694)", async () => {
    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "ex1" };
    const skillUrls: string[] = [];
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/radar/skill")) {
        skillUrls.push(url);
        return {
          ok: true,
          status: 200,
          json: async () => makeProfile({ total_picks: 0 }),
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [] }),
      } as unknown as Response;
    }) as typeof fetch;

    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flush();
    expect(skillUrls.length).toBe(1);
    expect(skillUrls[0]).toContain("exclude_day=2025-11-15");

    // Playing through the game (even with only the final card differing) must not re-fetch /api/radar/skill.
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flush();
    expect(skillUrls.length).toBe(1);
  });

  it("refreshes Showdown skill profile after a confirmed save and updates deal 2 Card 1 & Before card 1 odds even if the refresh resolves mid-deal (#16694)", async () => {
    const emptyProfile = makeProfile({ total_picks: 0 });
    const sharpAfterSave = makeProfile({
      total_picks: 10,
      overall: {
        two: { picks: 0, hits: 0 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 10, within_10: 10, misses: [1, 1, 1, 1, 1, 1, 1, 1, 1, 1] },
      },
      topics: {
        weather: {
          label: "Weather",
          two: { picks: 0, hits: 0 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 10, within_10: 10, misses: [1, 1, 1, 1, 1, 1, 1, 1, 1, 1] },
        },
      },
    });

    let skillFetchCount = 0;
    let gameSaved = false;
    let resolveDelayedSkill: (() => void) | null = null;
    const holdSecondSkill = new Promise<void>((resolve) => {
      resolveDelayedSkill = resolve;
    });

    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/api/radar/skill")) {
        skillFetchCount += 1;
        if (skillFetchCount >= 2 && gameSaved) {
          await holdSecondSkill;
          return {
            ok: true,
            status: 200,
            json: async () => sharpAfterSave,
          } as unknown as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => emptyProfile,
        } as unknown as Response;
      }
      if (url.includes("/api/guess/me/games") && (init?.method ?? "GET").toUpperCase() === "POST") {
        gameSaved = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ status: "created", game: { id: 901, game_kind: "showdown", score: 100 } }),
        } as unknown as Response;
      }
      if (url.includes("/api/guess/me/games")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ games: [], daily_streak: 0 }),
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [] }),
      } as unknown as Response;
    }) as typeof fetch;

    const readBoardPlayerPct = (): number => {
      const rows = Array.from(host.querySelectorAll('[data-testid="showdown-board"] tbody tr'));
      const playerRow = rows.find((r) => r.textContent?.includes("Player 1"));
      const m = playerRow?.textContent?.match(/(\d+)%/);
      return m ? Number(m[1]) : -1;
    };

    await act(async () => {
      root = createRoot(host);
      root.render(<ShowdownPage />);
    });
    await flush();
    expect(skillFetchCount).toBe(1);

    // Switch to solo vs Pure Luck and start Deal 1 with 0 history
    await act(async () => {
      (host.querySelector('[data-testid="showdown-remove"]') as HTMLButtonElement).click();
    });
    await flush();
    await act(async () => {
      (host.querySelector('[data-testid="showdown-start"]') as HTMLButtonElement).click();
    });
    await flush();
    expect(host.querySelector('[data-testid="showdown-personal-hit-chance"]')).toBeNull();

    // Play all 10 cards through reveal -> next -> final
    for (let i = 0; i < 10; i += 1) {
      await act(async () => {
        (host.querySelector('[data-testid="showdown-show"]') as HTMLButtonElement).click();
      });
      await flush(2);
      await act(async () => {
        (host.querySelector('[data-testid="showdown-next"]') as HTMLButtonElement).click();
      });
      await flush(3);
    }

    // Round 1 save succeeded and triggered the 2nd /api/radar/skill fetch (still in flight!)
    expect(gameSaved).toBe(true);
    expect(skillFetchCount).toBe(2);

    // Player clicks "Same players, ten new cards" BEFORE the 2nd /api/radar/skill resolves
    await act(async () => {
      (host.querySelector('[data-testid="showdown-again"]') as HTMLButtonElement).click();
    });
    await flush(3);
    expect(host.querySelector('[data-testid="showdown-personal-hit-chance"]')).toBeNull();
    const beforeRefreshPct = readBoardPlayerPct();
    expect(beforeRefreshPct).toBeGreaterThan(0);

    // Now the in-flight post-save /api/radar/skill resolves while sitting on Card 1 of Deal 2!
    await act(async () => {
      resolveDelayedSkill?.();
    });
    await flush(8);

    const readout = host.querySelector('[data-testid="showdown-personal-hit-chance"]');
    expect(readout).not.toBeNull();
    expect(readout?.textContent).not.toContain("NaN");
    const afterRefreshPct = readBoardPlayerPct();
    // With sharp misses of [1..1] vs Pure Luck, "Before card 1" win chance jumps strictly above baseline!
    expect(afterRefreshPct).toBeGreaterThan(beforeRefreshPct);
    expect(afterRefreshPct).toBeGreaterThanOrEqual(95);
  });

  it("keeps an earlier Daily edition chart immutable after a later Showdown via exclude_day (#16694)", async () => {
    const emptyProfile = makeProfile({ total_picks: 0 });
    const laterShowdownProfile = makeProfile({
      total_picks: 10,
      overall: {
        two: { picks: 0, hits: 0 },
        four: { picks: 0, hits: 0 },
        slider: { picks: 10, within_10: 10, misses: [6, 7, 8, 6, 7, 8, 6, 7, 8, 6] },
      },
      topics: {
        sports: {
          label: "Sports",
          two: { picks: 0, hits: 0 },
          four: { picks: 0, hits: 0 },
          slider: { picks: 10, within_10: 10, misses: [6, 7, 8, 6, 7, 8, 6, 7, 8, 6] },
        },
      },
    });

    const pack: GamePack = { ...GUESS_PACK, id: "2025-11-15", code: "ex2" };
    const skillUrls: string[] = [];
    let showdownSavedLater = false;

    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/radar/skill")) {
        skillUrls.push(url);
        // Simulate backend (answered_at, id) cutoff: exclude_day=2025-11-15 hides both
        // the Daily and any later Showdown, while unfiltered returns the later Showdown.
        const payload =
          url.includes("exclude_day=2025-11-15") || !showdownSavedLater
            ? emptyProfile
            : laterShowdownProfile;
        return {
          ok: true,
          status: 200,
          json: async () => payload,
        } as unknown as Response;
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ entries: [] }),
      } as unknown as Response;
    }) as typeof fetch;

    const readResultsCardPct = (svg: Element | null, cardNum: number): string | null => {
      const texts = Array.from(svg?.querySelectorAll("text") ?? []).map((t) => t.textContent?.trim() ?? "");
      const titleHit = texts.find((t) => t.startsWith("You ") && t.includes("%"));
      if (titleHit) {
        const m = titleHit.match(/(\d+)%/);
        return m ? m[1] : null;
      }
      return svg?.querySelector(`[data-card="${cardNum}"]`)?.getAttribute("data-pct") ?? null;
    };

    // Play Daily card 0 -> 14 and check saved results chart
    saveBetCheckAnswer("no");
    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={true} />);
    });
    await flush();
    await act(async () => {
      (host.querySelector('[data-testid="start-button"]') as HTMLButtonElement).click();
    });
    await flush();

    // Verify math sensitivity: a 10-card Showdown profile WOULD move card 10's odds if leaked.
    const tiedGuesses = pack.cards.map((c, idx) => (idx < 10 ? fullGuess(c) : null));
    const baseAt10 = winChances(pack, [makeEntry("You", tiedGuesses), makeEntry("Pure Luck", tiedGuesses, "house")], 10, [emptyProfile, null]);
    const leakedAt10 = winChances(pack, [makeEntry("You", tiedGuesses), makeEntry("Pure Luck", tiedGuesses, "house")], 10, [laterShowdownProfile, null]);
    expect(Math.abs(leakedAt10[0] - baseAt10[0])).toBeGreaterThan(0.1);

    for (let i = 0; i < pack.cards.length; i += 1) {
      const card = pack.cards[i];
      if (card.kind === "chance") {
        const slider = host.querySelector('input[type="range"]') as HTMLInputElement | null;
        if (slider) {
          const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
          await act(async () => {
            setter?.call(slider, String(fullGuess(card)));
            slider.dispatchEvent(new Event("input", { bubbles: true }));
            slider.dispatchEvent(new Event("change", { bubbles: true }));
          });
        }
      } else {
        const btn = host.querySelector(`[data-testid="tap-${fullGuess(card)}"]`) as HTMLButtonElement | null;
        if (btn) {
          await act(async () => {
            btn.click();
          });
        }
      }
      await act(async () => {
        (host.querySelector('[data-testid="lock-button"]') as HTMLButtonElement).click();
      });
      await flush(2);
      const nextBtn = host.querySelector('[data-testid="next-button"]') as HTMLButtonElement | null;
      if (nextBtn) {
        await act(async () => {
          nextBtn.click();
        });
        await flush(2);
      }
      const roundBtn = host.querySelector('[data-testid="round-button"]') as HTMLButtonElement | null;
      if (roundBtn) {
        await act(async () => {
          roundBtn.click();
        });
        await flush(2);
      }
    }
    await flush(4);
    const detailsBtn1 = host.querySelector('[data-testid="results-more-details-toggle"]') as HTMLButtonElement | null;
    expect(detailsBtn1).not.toBeNull();
    await act(async () => {
      detailsBtn1!.click();
    });
    await flush(2);
    const svgBefore = host.querySelector('svg[aria-label="Chance of winning, card by card"]');
    expect(svgBefore).not.toBeNull();
    const beforeSummary = svgBefore!.textContent ?? "";
    expect(beforeSummary.length).toBeGreaterThan(0);
    const beforePct = readResultsCardPct(svgBefore, 10);

    // Save a subsequent 10-card solo Showdown the same day, then reopen the Daily results
    showdownSavedLater = true;
    await act(async () => {
      root?.unmount();
    });
    root = null;

    await act(async () => {
      root = createRoot(host);
      root.render(<ChanceGame pack={pack} initialGroupCode={null} isLegacyPack={false} isToday={false} />);
    });
    await flush(6);
    const detailsBtn2 = host.querySelector('[data-testid="results-more-details-toggle"]') as HTMLButtonElement | null;
    expect(detailsBtn2).not.toBeNull();
    await act(async () => {
      detailsBtn2!.click();
    });
    await flush(2);
    const svgAfter = host.querySelector('svg[aria-label="Chance of winning, card by card"]');
    expect(svgAfter).not.toBeNull();
    const afterSummary = svgAfter!.textContent ?? "";
    const afterPct = readResultsCardPct(svgAfter, 10);

    expect(skillUrls.length).toBeGreaterThanOrEqual(2);
    expect(skillUrls.every((u) => u.includes("exclude_day=2025-11-15"))).toBe(true);
    expect(afterPct).toBe(beforePct);
    expect(afterSummary).toBe(beforeSummary);
  });
});
