/**
 * #15396 row 36: a Rodeo run of more than 200 answers could not be saved to the
 * account. The server refused it every time, so the page said "Not saved. Tap
 * again." for good and the run waited on the device.
 */
import fs from "fs";
import path from "path";
import type { RodeoPlay } from "@/lib/guess/rodeo";
import {
  buildRodeoRunSyncPayload,
  carryInMyGuessGames,
  enqueuePendingGuessSave,
  flushPendingGuessSaves,
  loadPendingGuessSaves,
  SAVED_ANSWERS_PER_GAME,
  saveMyGuessGame,
  type GuessUserGameSavePayload,
} from "@/lib/guess/sync";

const USER = "made-up-user";
const store: Record<string, string> = {};
let bodies: GuessUserGameSavePayload[];

/** A run of `safe` near answers and then the miss that ends it. */
function run(safe: number): GuessUserGameSavePayload {
  const plays: RodeoPlay[] = Array.from({ length: safe + 1 }, (_, i) => ({
    cardId: `srv-${i + 1}`,
    topic: "Sports",
    answer: 50,
    guess: i < safe ? 52 : 95,
  }));
  return buildRodeoRunSyncPayload(plays, safe, "r-made-up", { dayPt: "2024-11-15", source: "live" });
}

beforeEach(() => {
  for (const key of Object.keys(store)) delete store[key];
  const localStorage = {
    getItem: (k: string) => store[k] ?? null,
    setItem: (k: string, v: string) => void (store[k] = v),
    removeItem: (k: string) => void delete store[k],
  };
  (global as unknown as { window: unknown }).window = { localStorage };
  bodies = [];
  // The server's own limits: more answers than it keeps, or an index beyond them, is refused.
  global.fetch = jest.fn(async (_url: string, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body));
    const games: GuessUserGameSavePayload[] = body.games ?? [body];
    const ok = games.every((g) => g.answers.length <= 200 && g.answers.every((a) => a.card_index <= 200));
    if (ok) bodies.push(...games);
    return { ok, status: ok ? 200 : 422, json: async () => ({ status: "saved", game: { id: 1 }, results: [] }) } as Response;
  }) as unknown as typeof fetch;
});

afterEach(() => {
  delete (global as unknown as { window?: unknown }).window;
});

const getToken = async () => "token";

describe("#15396 row 36: a long Rodeo run is saved to the account", () => {
  it.each([200, 201, 480])("saves a run of %i with its newest answers and its whole length", async (safe) => {
    expect(await saveMyGuessGame(run(safe), { getToken })).toMatchObject({ status: "saved" });
    const [sent] = bodies;
    expect(sent).toMatchObject({ score: safe, correct_count: safe, cards_count: safe + 1 });
    expect(sent.answers.map((a) => a.card_index)).toEqual(Array.from({ length: 200 }, (_, i) => i));
    expect(sent.answers[199]).toMatchObject({ card_id: `srv-${safe + 1}`, guess_value: 95, is_correct: false });
    expect(sent.avg_miss).toBe(Math.round(((safe * 2 + 45) / (safe + 1)) * 10) / 10);
  });

  it("sends a shorter run as it is", async () => {
    const short = run(199);
    await saveMyGuessGame(short, { getToken });
    expect(bodies[0]).toEqual(short);
  });

  it("lets a long run go that has been waiting on the device", async () => {
    enqueuePendingGuessSave(USER, run(320));
    await flushPendingGuessSaves(USER, { getToken });
    expect(bodies[0]).toMatchObject({ score: 320, cards_count: 321 });
    expect(loadPendingGuessSaves(USER)).toEqual([]);
  });

  it("carries a long run in at sign-in", async () => {
    expect(await carryInMyGuessGames([run(12), run(240)], { getToken })).not.toBeNull();
    expect(bodies.map((b) => b.answers.length)).toEqual([13, 200]);
  });

  it("keeps as many answers as the server does", () => {
    const server = fs.readFileSync(path.join(__dirname, "../../../backend/app/routes/guess_sync.py"), "utf8");
    const limit = /answers: list\[GuessUserAnswerIn\] = Field\([^)]*max_length=(\d+)/.exec(server)?.[1];
    expect(Number(limit)).toBe(SAVED_ANSWERS_PER_GAME);
  });
});
