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
