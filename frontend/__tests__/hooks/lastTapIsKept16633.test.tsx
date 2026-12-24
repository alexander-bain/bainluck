/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { useCategoryInterests } from "@/hooks/useCategoryInterests";
import { fetchUserPreferences, updateSportAffinities } from "@/lib/api";
import type { UserPreferencesResponse } from "@/lib/types";

const mockAuth = {
  user: { uid: "reader-a" } as { uid: string } | null,
  isAuthenticated: true,
  isLoading: false,
};
jest.mock("@/components/AuthProvider", () => ({ useAuthContext: () => ({ ...mockAuth }) }));
jest.mock("@/lib/api", () => ({ fetchUserPreferences: jest.fn(), updateSportAffinities: jest.fn() }));

const save = jest.mocked(updateSportAffinities);
let setInterest: ReturnType<typeof useCategoryInterests>["setInterest"];
function Page() {
  setInterest = useCategoryInterests().setInterest;
  return null;
}

let root: Root;
const draw = () => act(async () => root.render(<Page />));
const leave = () => act(async () => root.unmount());
const tap = (category: string, level: number) => act(async () => void setInterest(category, level));
const signIn = (uid: string | null) => {
  Object.assign(mockAuth, { user: uid ? { uid } : null, isAuthenticated: uid !== null });
  return draw();
};

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  jest.useFakeTimers();
  save.mockReset().mockResolvedValue(undefined as never);
  jest.mocked(fetchUserPreferences).mockResolvedValue({
    sport_affinities: { nfl: 1 },
  } as unknown as UserPreferencesResponse);
  root = createRoot(document.createElement("div"));
  await signIn("reader-a");
});
afterEach(() => jest.useRealTimers());

const wait = (ms: number) => act(async () => void jest.advanceTimersByTime(ms));

test("a level tapped just before leaving is saved, with everything the account had", async () => {
  await tap("hockey", 1);
  expect(save).not.toHaveBeenCalled();
  await leave();
  expect(save.mock.calls).toEqual([[{ nfl: 1, hockey: 1 }]]);
  await wait(5000);
  expect(save).toHaveBeenCalledTimes(1);
});

test("quick taps still go out as one save", async () => {
  await tap("hockey", 1);
  await tap("tennis", 0.1);
  await leave();
  expect(save.mock.calls).toEqual([[{ nfl: 1, hockey: 1, tennis: 0.1 }]]);
});

test.each([
  ["nothing was tapped", async () => {}, 0],
  ["the save has already gone out", async () => { await tap("hockey", 1); await wait(2000); }, 1],
  ["Hide was tapped, which is saved at once", async () => { await tap("hockey", -1); }, 1],
])("leaving sends nothing more when %s", async (_when, before, saves) => {
  await before();
  expect(save).toHaveBeenCalledTimes(saves);
  await leave();
  await wait(5000);
  expect(save).toHaveBeenCalledTimes(saves);
});

test.each([
  ["signs out", null],
  ["is replaced by another account", "reader-b"],
])("a tap is never written when the reader %s before leaving (#1496)", async (_what, next) => {
  await tap("hockey", 1);
  await signIn(next);
  await leave();
  await wait(5000);
  expect(save).not.toHaveBeenCalled();
});

// The account as a server keeps it: a read brings the list as it is when the read arrives, a save
// replaces the whole list when it lands.
describe("the next page, opened while the save is still on its way", () => {
  let account: Record<string, number>;
  const after = (ms: number) => new Promise((done) => setTimeout(done, ms));
  const serve = (saveTakes: number, refused = 0) => {
    account = { nfl: 1 };
    jest.mocked(fetchUserPreferences).mockImplementation(async () => {
      const list = account;
      await after(65);
      return { sport_affinities: list } as unknown as UserPreferencesResponse;
    });
    save.mockImplementation(async (list) => {
      const isRefused = save.mock.calls.length <= refused;
      await after(saveTakes);
      if (isRefused) throw new Error("no connection");
      account = list;
    });
  };
  const nextPage = (name: string) => act(async () => root.render(<Page key={name} />));
  const pass = (ms: number) => act(async () => void (await jest.advanceTimersByTimeAsync(ms)));

  test.each([
    ["More", 1, 40, 100],
    ["More", 1, 250, 0],
    ["More", 1, 250, 250],
    ["More", 1, 450, 100],
    ["More", 1, 450, 450],
    ["More", 1, 450, 3000],
    ["Hide", -1, 450, 100],
    ["Hide", -1, 450, 450],
  ])("%s (%d) stays when the save takes %d ms and the next choice comes %d ms after leaving", async (_name, level, saveTakes, nextTap) => {
    serve(saveTakes);
    await tap("hockey", level);
    await nextPage("sports");
    await pass(nextTap);
    await tap("tennis", 0.1);
    await nextPage("preferences");
    await pass(5000);

    expect(account).toEqual({ nfl: 1, hockey: level, tennis: 0.1 });
    expect(save).toHaveBeenCalledTimes(2);
  });

  test("a choice the account did not take goes out again with the next one", async () => {
    jest.spyOn(console, "warn").mockImplementation(() => {});
    serve(250, 1);
    await tap("hockey", 1);
    await nextPage("sports");
    await pass(400);
    expect(account).toEqual({ nfl: 1 });
    await tap("tennis", 0.1);
    await pass(5000);

    expect(account).toEqual({ nfl: 1, hockey: 1, tennis: 0.1 });
  });

  test("another account that signs in meanwhile gets its own list, not the one on its way (#1496)", async () => {
    serve(450);
    await tap("hockey", 1);
    await leave();
    root = createRoot(document.createElement("div"));
    account = { golf: 1 };
    save.mockReset().mockResolvedValue(undefined as never);
    await signIn("reader-b");
    await pass(100);
    await tap("tennis", 0.1);
    await pass(5000);

    expect(save.mock.calls).toEqual([[{ golf: 1, tennis: 0.1 }]]);
  });
});
