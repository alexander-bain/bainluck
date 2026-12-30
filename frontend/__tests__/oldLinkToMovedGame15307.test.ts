/**
 * #15307: an old link to a game that was merged into another row opens that game.
 *
 * Seen on production: `/events/15316409` said "Event not found" while the game
 * was on the site as 15318575. The server now names the surviving game at
 * `/api/events/{id}/moved`, from the merge's own record. This drives the real
 * route metadata, where the 404 is first known.
 */

import { generateMetadata } from "@/app/events/[id]/layout";

const redirect = jest.fn((to: string): never => {
  // Next's own `redirect` never returns either.
  throw new Error(`REDIRECT ${to}`);
});

jest.mock("next/navigation", () => ({
  redirect: (to: string) => redirect(to),
}));

const OLD = 15316409;
const GAME = 15318575;

type Answer = { status: number; body?: unknown } | "down";

/** The two addresses, answered apart; records what was asked. */
function serve(game: Answer, moved: Answer): string[] {
  const asked: string[] = [];
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const isMoved = url.endsWith("/moved");
    asked.push(isMoved ? "moved" : "game");
    const answer = isMoved ? moved : game;
    if (answer === "down") throw new Error("socket hang up");
    return {
      ok: answer.status >= 200 && answer.status < 300,
      status: answer.status,
      json: async () => answer.body ?? null,
    } as Response;
  }) as unknown as typeof fetch;
  return asked;
}

const open = (id: string | number) =>
  generateMetadata({ params: Promise.resolve({ id: String(id) }) });

beforeEach(() => redirect.mockClear());

it("sends an old link to the game that replaced it", async () => {
  const asked = serve({ status: 404 }, { status: 200, body: { event_id: OLD, moved_to: GAME } });
  await expect(open(OLD)).rejects.toThrow(`REDIRECT /events/${GAME}`);
  expect(asked).toEqual(["game", "moved"]);
});

it.each<[string, Answer]>([
  ["no merge on record", { status: 404, body: { detail: "No newer address for this game" } }],
  ["a server error", { status: 500 }],
  ["no answer", "down"],
  ["an empty body", { status: 200, body: null }],
  ["itself", { status: 200, body: { moved_to: OLD } }],
  ["a word", { status: 200, body: { moved_to: "15318575" } }],
  ["zero", { status: 200, body: { moved_to: 0 } }],
])("keeps today's dead link when the record says %s", async (_name, moved) => {
  serve({ status: 404 }, moved);
  const metadata = await open(OLD);
  expect(redirect).not.toHaveBeenCalled();
  expect(metadata.robots).toMatchObject({ index: false });
  expect(String(metadata.alternates?.canonical)).toContain(`/events/${OLD}`);
});

it.each<[string, Answer]>([
  ["a busy server", { status: 429 }],
  ["a server error", { status: 500 }],
  ["no answer", "down"],
  ["a game taken off the schedule", { status: 410 }],
])("never asks where a game went on %s", async (_name, game) => {
  const asked = serve(game, { status: 200, body: { moved_to: GAME } });
  await open(OLD);
  expect(asked).toEqual(["game"]);
  expect(redirect).not.toHaveBeenCalled();
});

it("never asks for a game that is here", async () => {
  const asked = serve(
    {
      status: 200,
      body: { id: GAME, home_team: "Harbor", away_team: "Summit", status: "scheduled" },
    },
    { status: 200, body: { moved_to: 1 } },
  );
  await open(GAME);
  expect(asked).toEqual(["game"]);
  expect(redirect).not.toHaveBeenCalled();
});

it.each(["orioles", "-4", "0"])("never asks for %s, which is no game id", async (id) => {
  const asked = serve({ status: 404 }, { status: 200, body: { moved_to: GAME } });
  await open(id);
  expect(asked).toEqual([]);
  expect(redirect).not.toHaveBeenCalled();
});
