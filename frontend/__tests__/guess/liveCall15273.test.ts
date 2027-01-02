/**
 * @jest-environment jsdom
 *
 * #15273 — one live call: what is offered, what is kept in this browser, and how it is graded.
 */
import { findBannedCopy } from "@/lib/copyBans";
import {
  calledSide,
  callOutcome,
  callsToTell,
  changeable,
  fetchLiveCall,
  fetchTonightGames,
  LIVE_CALL_STORE,
  liveCallOn,
  makeLiveCall,
  markCallTold,
  matchup,
  offerWords,
  pickForPlayer,
  readLiveCalls,
  resetLiveCallsForTests,
  startWords,
  type LiveCall,
  type LiveCallState,
  type TonightGame,
} from "@/lib/guess/liveCall";
import { GUESS_PACK } from "@/lib/guess/pack";
import type { GamePack, PackCard } from "@/lib/guess/types";

// The suite's clock is UTC, so a reader here is in UTC.
const DAY = "2024-07-15";
const NOW = Date.parse("2024-07-15T18:00:00Z");
const HOUR = 3_600_000;
const at = (hours: number) => new Date(NOW + hours * HOUR).toISOString();

const game = (id: number, home = `Ash ${id}`, away = `Birch ${id}`, more: Partial<TonightGame> = {}): TonightGame => ({
  event_id: id,
  sport_name: "NBA",
  starts_at: at(3),
  home: { name: home, percent: 61, display: "61%" },
  away: { name: away, percent: 39, display: "39%" },
  ...more,
});

const PACK: GamePack = {
  ...GUESS_PACK,
  id: DAY,
  code: "fx1",
  cards: GUESS_PACK.cards.map(
    (card, i) =>
      ({
        ...card,
        id: `${DAY}-c${i + 1}`,
        topic: "Sports",
        prompt: `Synthetic card ${i + 1}`,
        sub: undefined,
        short: `Card ${i + 1}`,
        context: `Context ${i + 1}`,
        ...("options" in card && card.kind !== "four"
          ? { options: card.options.map((option, k) => ({ ...option, label: `Choice ${k + 1}`, short: `C${k + 1}` })) }
          : {}),
      }) as PackCard,
  ),
};
const withPrompt = (index: number, prompt: string): GamePack => ({
  ...PACK,
  cards: PACK.cards.map((card, i) => (i === index ? { ...card, prompt } : card)),
});
const answeredFirst = (count: number) => PACK.cards.map((_, i) => (i < count ? 0 : null));

const state = (more: Partial<LiveCallState>): LiveCallState => ({
  status: "scheduled",
  starts_at: at(3),
  home: { name: "Ash 1", display: "64%" },
  away: { name: "Birch 1", display: "36%" },
  winner: null,
  ...more,
});

const origFetch = globalThis.fetch;
const answer = (body: unknown, ok = true) => {
  const mock = jest.fn(async (..._args: [string, RequestInit?]) => ({ ok, status: ok ? 200 : 503, json: async () => body }));
  globalThis.fetch = mock as unknown as typeof fetch;
  return mock;
};

beforeEach(() => {
  jest.useFakeTimers({ now: NOW });
  window.localStorage.clear();
  resetLiveCallsForTests();
});
afterEach(() => {
  globalThis.fetch = origFetch;
  jest.restoreAllMocks();
  jest.useRealTimers();
});

describe("the two lists", () => {
  const served = (more = {}) => ({ ...game(7), sport: "basketball_nba", href: "/events/7", ...more });

  it("asks without cookies and sends nothing about the player", async () => {
    const mock = answer({ checked_at: at(0), games: [served()] });
    expect(await fetchTonightGames()).toEqual([game(7)]);
    const [url, init] = mock.mock.calls[0];
    expect(url).toMatch(/\/api\/guess\/daily\/live-calls\/tonight$/);
    expect(init).toMatchObject({ method: "GET", credentials: "omit" });
    expect(init).not.toHaveProperty("headers");
    expect(init).not.toHaveProperty("body");

    const one = answer({ event_id: 7, ...state({}) });
    expect(await fetchLiveCall(7)).toEqual(state({}));
    // The address names the game and never the side.
    expect(one.mock.calls[0][0]).toMatch(/\/api\/guess\/daily\/live-calls\/7$/);
    expect(one.mock.calls[0][1]).toMatchObject({ method: "GET", credentials: "omit" });
  });

  it.each([
    ["no number", { event_id: "7" }],
    ["no start", { starts_at: "soon" }],
    ["one side", { away: null }],
    ["no name", { home: { name: " ", percent: 61, display: "61%" } }],
    ["the same team twice", { away: { name: "Ash 7", percent: 39, display: "39%" } }],
    ["a result for a chance", { home: { name: "Ash 7", percent: 100, display: "100%" } }],
    ["a chance with a fraction", { home: { name: "Ash 7", percent: 61.4, display: "61%" } }],
  ])("leaves out a game with %s", async (_what, more) => {
    answer({ games: [served(more), served({ event_id: 8 })] });
    expect((await fetchTonightGames())?.map((one) => one.event_id)).toEqual([8]);
  });

  it("says null, not an empty list, when they can't be read", async () => {
    for (const body of [null, {}, { games: "none" }]) {
      answer(body);
      expect(await fetchTonightGames()).toBeNull();
    }
    answer({ games: [] }, false);
    expect(await fetchTonightGames()).toBeNull();
    answer({ event_id: 7, ...state({}) }, false);
    expect(await fetchLiveCall(7)).toBeNull();
    answer({ games: [] });
    expect(await fetchTonightGames()).toEqual([]);
  });

  it("takes no winner from a game that is not settled, and no result without a winner", async () => {
    answer({ event_id: 7, ...state({ status: "live", winner: "home" }) });
    expect(await fetchLiveCall(7)).toMatchObject({ status: "live", winner: null });
    answer({ event_id: 7, ...state({ status: "settled", winner: null }) });
    expect(await fetchLiveCall(7)).toMatchObject({ status: "unknown", winner: null });
    answer({ event_id: 8, ...state({ status: "settled", winner: "home" }) });
    expect(await fetchLiveCall(7)).toBeNull();
  });
});

describe("the calls kept in this browser", () => {
  it("keeps the side, the chance then, the start and the day, and nothing until there is a call", () => {
    expect(readLiveCalls(NOW)).toEqual([]);
    expect(window.localStorage).toHaveLength(0);
    makeLiveCall(game(1), "away", DAY, NOW);
    expect(JSON.parse(window.localStorage.getItem(LIVE_CALL_STORE)!)).toEqual({
      v: 1,
      calls: [
        {
          event_id: 1,
          side: "away",
          name: "Birch 1",
          other: "Ash 1",
          percent_display: "39%",
          starts_at: at(3),
          day: DAY,
          called_at: at(0),
        },
      ],
    });
    expect(liveCallOn(DAY, NOW)?.name).toBe("Birch 1");
  });

  it("holds one call a day, which can be changed until its game starts", () => {
    makeLiveCall(game(1), "home", DAY, NOW);
    expect(makeLiveCall(game(2), "away", DAY, NOW + HOUR)?.name).toBe("Birch 2");
    expect(readLiveCalls(NOW + HOUR).map((call) => call.event_id)).toEqual([2]);
    expect(JSON.parse(window.localStorage.getItem(LIVE_CALL_STORE)!).calls).toHaveLength(1);
    expect(changeable(game(2), NOW + 3 * HOUR - 1)).toBe(true);
    expect(changeable(game(2), NOW + 3 * HOUR)).toBe(false);
    // Its own game is on, so another game can't take its place.
    const later = game(3, "Ash 3", "Birch 3", { starts_at: at(9) });
    expect(makeLiveCall(later, "home", DAY, NOW + 4 * HOUR)).toBeNull();
    expect(liveCallOn(DAY, NOW + 4 * HOUR)?.event_id).toBe(2);
    // Nor can a game that has started be called.
    window.localStorage.clear();
    expect(makeLiveCall(game(1), "home", DAY, NOW + 4 * HOUR)).toBeNull();
    expect(window.localStorage).toHaveLength(0);
  });

  it("keeps five days' calls, each for seven days", () => {
    for (let back = 6; back >= 0; back -= 1) {
      const then = NOW - back * 24 * HOUR;
      const day = new Date(then).toISOString().slice(0, 10);
      makeLiveCall(game(10 + back, "Ash", "Birch", { starts_at: new Date(then + HOUR).toISOString() }), "home", day, then);
    }
    expect(readLiveCalls(NOW).map((call) => call.event_id)).toEqual([10, 11, 12, 13, 14]);
    expect(JSON.parse(window.localStorage.getItem(LIVE_CALL_STORE)!).calls).toHaveLength(5);
    expect(readLiveCalls(NOW + 3 * 24 * HOUR).map((call) => call.event_id)).toEqual([10, 11, 12, 13, 14]);
    expect(readLiveCalls(NOW + 3 * 24 * HOUR + 1).map((call) => call.event_id)).toEqual([10, 11, 12, 13]);
  });

  it("reads nothing that it did not write", () => {
    makeLiveCall(game(1), "home", DAY, NOW);
    const good = JSON.parse(window.localStorage.getItem(LIVE_CALL_STORE)!).calls[0];
    const bad = [
      { event_id: -1 },
      { side: "draw" },
      { name: "" },
      { other: 5 },
      { percent_display: "100%" },
      { percent_display: null },
      { percent_display: "<b>61%</b>" },
      { starts_at: "soon" },
      { day: "15 July" },
      { called_at: null },
      { called_at: at(48) },
    ];
    for (const change of bad) {
      window.localStorage.setItem(LIVE_CALL_STORE, JSON.stringify({ v: 1, calls: [{ ...good, ...change }] }));
      expect(readLiveCalls(NOW)).toEqual([]);
    }
    for (const text of ["{", "null", "[]", JSON.stringify({ v: 2, calls: [good] }), JSON.stringify({ v: 1, calls: good })]) {
      window.localStorage.setItem(LIVE_CALL_STORE, text);
      expect(readLiveCalls(NOW)).toEqual([]);
    }
    window.localStorage.setItem(LIVE_CALL_STORE, JSON.stringify({ v: 1, calls: [{ ...good, extra: "x", told: "soon" }, null, good] }));
    expect(readLiveCalls(NOW)).toEqual([good]);
  });

  it("lasts as long as the page where nothing can be stored", () => {
    jest.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    jest.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(readLiveCalls(NOW)).toEqual([]);
    expect(makeLiveCall(game(1), "home", DAY, NOW)?.name).toBe("Ash 1");
    expect(liveCallOn(DAY, NOW)?.name).toBe("Ash 1");
    markCallTold(1, NOW);
    expect(liveCallOn(DAY, NOW)?.told).toBe(DAY);
  });
});

describe("which calls a returning player is told about", () => {
  const called = (day: string, startsAt: string, id: number): LiveCall => ({
    event_id: id,
    side: "home",
    name: "Ash",
    other: "Birch",
    percent_display: "61%",
    starts_at: startsAt,
    day,
    called_at: `${day}T18:00:00.000Z`,
  });
  const keep = (...calls: LiveCall[]) => window.localStorage.setItem(LIVE_CALL_STORE, JSON.stringify({ v: 1, calls }));
  const told = (today: string, now = NOW) => callsToTell(today, now).map((call) => call.event_id);

  it("tells an earlier call until its result has been on a screen, and then for the rest of that day", () => {
    keep(called("2024-07-12", "2024-07-14T02:00:00.000Z", 5));
    expect(told("2024-07-13", Date.parse("2024-07-13T18:00:00Z"))).toEqual([5]);
    expect(told(DAY)).toEqual([5]);
    // Noted again later that day, and the next: the first day is the one that stays.
    for (const hours of [0, 5, 24]) markCallTold(5, NOW + hours * HOUR);
    expect(readLiveCalls(NOW)[0].told).toBe(DAY);
    expect(told(DAY, NOW + 5 * HOUR)).toEqual([5]);
    expect(told("2024-07-16", NOW + 24 * HOUR)).toEqual([]);
  });

  it("notes the Pacific day, for that game and no other", () => {
    keep(called("2024-07-14", at(-20), 5), called("2024-07-13", at(-40), 4));
    // Ten in the evening on the 15th there, and already the 16th in UTC.
    markCallTold(5, Date.parse("2024-07-16T05:00:00Z"));
    markCallTold(99, NOW);
    expect(readLiveCalls(NOW).map((call) => [call.event_id, call.told])).toEqual([[5, DAY], [4, undefined]]);
  });

  it("drops a call after seven days, told or not", () => {
    keep(called("2024-07-08", at(-160), 5));
    expect(told(DAY)).toEqual([5]);
    expect(told(DAY, NOW + 1)).toEqual([]);
  });

  it("tells every earlier call they have not been told about, newest first", () => {
    // Called on the 13th for the evening of the 14th, then another on the 14th for that evening.
    keep(called("2024-07-14", "2024-07-15T02:30:00.000Z", 8), called("2024-07-13", "2024-07-15T02:00:00.000Z", 7), called("2024-07-12", "2024-07-13T02:00:00.000Z", 6));
    expect(told(DAY)).toEqual([8, 7, 6]);
    markCallTold(7, NOW - 24 * HOUR);
    expect(told(DAY)).toEqual([8, 6]);
  });

  it("tells a game called on two days once, by the later call", () => {
    keep(called("2024-07-14", "2024-07-15T02:00:00.000Z", 7), called("2024-07-13", "2024-07-15T02:00:00.000Z", 7));
    expect(callsToTell(DAY, NOW).map((call) => call.day)).toEqual(["2024-07-14"]);
    // One result, so the earlier call is not news the day after.
    markCallTold(7, NOW);
    expect(told("2024-07-16", NOW + 24 * HOUR)).toEqual([]);
  });

  it("tells today's own call first, and only once its game has started", () => {
    keep(called(DAY, at(1), 6), called("2024-07-14", at(-20), 5));
    expect(told(DAY)).toEqual([5]);
    expect(told(DAY, NOW + HOUR)).toEqual([6, 5]);
  });
});

describe("which games are offered", () => {
  const ids = (games: TonightGame[]) => games.map((one) => one.event_id);

  it("puts a team on an answered card first, then its league, then the server's order", () => {
    const games = [
      game(1, "Ash 1", "Birch 1", { sport_name: "MLB" }),
      game(2),
      game(3, "Harbor Gulls", "Birch 3", { sport_name: "MLB" }),
      game(4, "Ash 4", "Birch 4", { sport_name: "MLB" }),
    ];
    expect(ids(pickForPlayer(games, PACK, answeredFirst(5)))).toEqual([1, 2, 3]);
    const pack = withPrompt(1, "Do the Gulls' rivals win the NBA title?");
    expect(ids(pickForPlayer(games, pack, answeredFirst(5)))).toEqual([3, 2, 1]);
    // Card 2 has no answer yet, so it says nothing about the player.
    expect(ids(pickForPlayer(games, pack, answeredFirst(1)))).toEqual([1, 2, 3]);
  });

  it("finds a team only by its whole name or its own last word", () => {
    const games = [game(1), game(2, "Salt City"), game(3, "Oak Hens"), game(4, "Green Suns")];
    const pack = withPrompt(0, "Is the City warmer than Hensley on most sunsets?");
    expect(ids(pickForPlayer(games, pack, answeredFirst(5)))).toEqual([1, 2, 3]);
    const named = withPrompt(0, "Does Salt City beat the Suns?");
    expect(ids(pickForPlayer(games, named, answeredFirst(5)))).toEqual([2, 4, 1]);
  });

  it("never offers two games between the same teams", () => {
    const games = [game(1, "Ash", "Birch"), game(2, "Birch", "Ash"), game(3, "Ash", "Birch"), game(4)];
    expect(ids(pickForPlayer(games, PACK, answeredFirst(5)))).toEqual([1, 4]);
  });

  it("always offers the game already called, while the server still lists it", () => {
    const games = [game(1), game(2), game(3), game(4), game(5, "Ash 1", "Birch 1")];
    expect(ids(pickForPlayer(games, PACK, answeredFirst(5), 4))).toEqual([4, 1, 2]);
    // Also where it is the second game between the same teams.
    expect(ids(pickForPlayer(games, PACK, answeredFirst(5), 5))).toEqual([5, 2, 3]);
    expect(ids(pickForPlayer(games, PACK, answeredFirst(5), 9))).toEqual([1, 2, 3]);
  });
});

describe("the words", () => {
  const starting = (...hours: number[]) => hours.map((hour, i) => game(i + 1, undefined, undefined, { starts_at: at(hour) }));

  it("says tonight or tomorrow only when it is true of every game", () => {
    const words = (...hours: number[]) => offerWords(starting(...hours), NOW).heading;
    expect(words(3, 5.9)).toBe("Put 1 live call on tonight");
    expect(words(6)).toBe("Put 1 live call on tomorrow");
    expect(words(20, 29)).toBe("Put 1 live call on tomorrow");
    expect(words(3, 20)).toBe("Put 1 live call on a game");
    expect(words(31)).toBe("Put 1 live call on a game");
    // One this afternoon is not tonight.
    const noon = Date.parse("2024-07-15T12:00:00Z");
    expect(offerWords([game(1, undefined, undefined, { starts_at: "2024-07-15T13:00:00Z" })], noon).heading).toBe("Put 1 live call on a game");
    expect(offerWords(starting(3), NOW).line).toBe("Tap who you think wins. Come back tomorrow to see how you did.");
    expect(offerWords(starting(20), NOW).line).toBe("Tap who you think wins. Come back after the game to see how you did.");
  });

  it("gives a start its day and its zone", () => {
    expect(startWords(at(3), NOW)).toBe("9:00\u00a0PM\u00a0UTC");
    expect(startWords(at(6), NOW)).toBe("tomorrow 12:00\u00a0AM\u00a0UTC");
    expect(startWords("2024-07-18T19:30:00Z", NOW)).toBe("Thu 7:30\u00a0PM\u00a0UTC");
    expect(startWords("2024-07-25T19:30:00Z", NOW)).toBe("Jul 25 7:30\u00a0PM\u00a0UTC");
    expect(startWords("2024-07-14T19:30:00Z", NOW)).toBe("Jul 14 7:30\u00a0PM\u00a0UTC");
  });

  it("says what came of a call, and never guesses at a loss", () => {
    const call = makeLiveCall(game(1), "home", DAY, NOW)!;
    const says = (more: Partial<LiveCallState> | null) => callOutcome(call, more && state(more), NOW);
    expect(says({ status: "settled", winner: "home" })).toBe("They won.");
    expect(says({ status: "settled", winner: "away" })).toBe("Birch 1 won.");
    expect(says({ status: "settled", winner: "draw" })).toBe("It ended in a draw.");
    expect(says({ status: "live" })).toBe("Now 64%.");
    expect(says({ status: "live", home: { name: "Ash 1", display: null } })).toBe("The game is on.");
    expect(says({})).toBe("Starts 9:00\u00a0PM\u00a0UTC.");
    expect(says({ starts_at: null })).toBe("It has no start time yet.");
    expect(says({ status: "unknown" })).toBeNull();
    expect(says(null)).toBeNull();
    // The side that was called, and not the home team.
    const visitors: LiveCall = { ...call, side: "away", name: "Birch 1", other: "Ash 1" };
    expect(callOutcome(visitors, state({ status: "live" }), NOW)).toBe("Now 36%.");
    expect(callOutcome(visitors, state({ status: "settled", winner: "away" }), NOW)).toBe("They won.");
    // After both teams' names, "they" could be either.
    const named = (more: Partial<LiveCallState>) => callOutcome(visitors, state(more), NOW, true);
    expect(named({ status: "live" })).toBe("Birch 1 now 36%.");
    expect(named({ status: "settled", winner: "away" })).toBe("Birch 1 won.");
    expect(named({ status: "settled", winner: "home" })).toBe("Ash 1 won.");
    expect(named({ status: "settled", winner: "draw" })).toBe("It ended in a draw.");
    expect(matchup(call, null)).toBe("Birch 1 vs Ash 1");
    expect(matchup({ ...call, side: "away", name: "Birch 1", other: "Ash 1" }, null)).toBe("Birch 1 vs Ash 1");
    const all = [
      ...(["scheduled", "live"] as const).map((status) => says({ status })),
      ...(["home", "away", "draw"] as const).map((winner) => says({ status: "settled", winner })),
      ...[starting(3), starting(20), starting(31)].flatMap((games) => Object.values(offerWords(games, NOW))),
    ].join(" ");
    expect(findBannedCopy(all)).toEqual([]);
    expect(all).not.toMatch(/[–—!]|\b(?:bet|odds|stake|wager|payout|question)/i);
  });
});

// A better schedule can correct which team is at home after the call, on the same game.
describe("a game that changed after the call", () => {
  const call: LiveCall = {
    event_id: 1, side: "home", name: "Ash", other: "Birch", percent_display: "61%",
    starts_at: at(-3), day: DAY, called_at: at(-5),
  };
  const sides = (home: string | null, away: string | null) => ({
    home: home === null ? null : { name: home, display: "72%" },
    away: away === null ? null : { name: away, display: "28%" },
  });
  const ends = [
    { status: "live" },
    ...(["home", "away", "draw"] as const).map((winner) => ({ status: "settled" as const, winner })),
  ] as Partial<LiveCallState>[];

  it("follows the team they called to the other side", () => {
    const swapped = sides("Birch", "Ash");
    const says = (more: Partial<LiveCallState>, named = false) => callOutcome(call, state({ ...swapped, ...more }), NOW, named);
    expect(calledSide(call, swapped)).toBe("away");
    expect(says({ status: "live" })).toBe("Now 28%.");
    expect(says({ status: "settled", winner: "home" })).toBe("Birch won.");
    expect(says({ status: "settled", winner: "away" })).toBe("They won.");
    expect(says({ status: "settled", winner: "draw" })).toBe("It ended in a draw.");
    expect(says({ status: "live" }, true)).toBe("Ash now 28%.");
    expect(says({ status: "settled", winner: "home" }, true)).toBe("Birch won.");
    expect(says({ status: "settled", winner: "away" }, true)).toBe("Ash won.");

    const visitors: LiveCall = { ...call, side: "away", name: "Birch", other: "Ash" };
    expect(calledSide(visitors, swapped)).toBe("home");
    expect(callOutcome(visitors, state({ ...swapped, status: "live" }), NOW)).toBe("Now 72%.");
    expect(callOutcome(visitors, state({ ...swapped, status: "settled", winner: "home" }), NOW)).toBe("They won.");
    expect(callOutcome(visitors, state({ ...swapped, status: "settled", winner: "away" }), NOW)).toBe("Ash won.");
  });

  it.each([
    ["the called team plays somebody else", "Ash", "Cedar"],
    ["the called team plays somebody else, away", "Cedar", "Ash"],
    ["only the other team is there", "Cedar", "Birch"],
    ["neither team is there", "Cedar", "Dogwood"],
    ["one name could be either team", "Ash Birch", "Birch"],
    ["both sides have the called team's name", "Ash", "Ash"],
    ["neither team is known yet", "TBD", "TBD"],
    ["the called team's side has no name", null, "Birch"],
    ["the other side has no name", "Ash", null],
    ["no side has a name", null, null],
  ])("gives no chance, winner or start when %s", (_why, home, away) => {
    const now = sides(home, away);
    expect(calledSide(call, now)).toBeNull();
    for (const end of [...ends, { status: "scheduled" } as const]) {
      for (const named of [false, true]) expect(callOutcome(call, state({ ...now, ...end }), NOW, named)).toBeNull();
    }
  });

  it("gives nothing for a call whose two teams can't be told apart", () => {
    expect(calledSide({ ...call, other: "ash" }, sides("Ash", "ash"))).toBeNull();
    expect(calledSide({ ...call, name: "-", other: "*" }, sides("-", "*"))).toBeNull();
  });

  it("knows a team by its name however its accents, capitals and stops are written", () => {
    const written: LiveCall = { ...call, name: "St. Élan A&M", other: "Birch (OH)" };
    expect(calledSide(written, sides("st elan a & m", "BIRCH OH"))).toBe("home");
    expect(calledSide(written, sides("Birch OH", "St. E\u0301lan A&M"))).toBe("away");
  });

  // The server itself respells a team this way, on the same game.
  it.each([
    ["Elani Hens", "Elan'i Hens"],
    ["St Josephs Hens", "St. Joseph\u2019s Hens"],
    ["DC Hens", "D.C. Hens"],
    ["DePaul Hens", "De Paul Hens"],
    ["Ash-Oak Hens", "Ash Oak Hens"],
  ])("still tells the result of %s once the site writes %s", (before, after) => {
    for (const [then, now] of [[before, after], [after, before]]) {
      const kept: LiveCall = { ...call, name: then };
      expect(callOutcome(kept, state({ ...sides(now, "Birch"), status: "settled", winner: "home" }), NOW)).toBe("They won.");
      expect(callOutcome(kept, state({ ...sides("Birch", now), status: "settled", winner: "home" }), NOW)).toBe("Birch won.");
    }
  });

  it("names the visitors first as the game stands, and as it was called when that is not known", () => {
    expect(matchup(call, null)).toBe("Birch vs Ash");
    expect(matchup(call, state(sides("Ash", "Birch")))).toBe("Birch vs Ash");
    expect(matchup(call, state(sides("Birch", "Ash")))).toBe("Ash vs Birch");
    expect(matchup(call, state(sides("Cedar", "Ash")))).toBe("Birch vs Ash");
  });
});
