/** @jest-environment jsdom */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import OnboardingPage from "@/app/onboarding/page";
import { fetchUserPreferences, submitOnboarding } from "@/lib/api";
import type { UserPreferencesResponse } from "@/lib/types";

jest.mock("next/navigation", () => {
  const router = { push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() };
  return { useRouter: () => router };
});
const mockAuth = {
  isAuthenticated: true, isLoading: false,
  getToken: jest.fn(), signInWithGoogle: jest.fn(async () => undefined),
};
jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => mockAuth, useOptionalAuthContext: () => mockAuth,
}));
jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(), useScrollDepth: jest.fn(), useEngagementTime: jest.fn(),
  useAnalytics: () => ({ track: jest.fn() }),
}));
jest.mock("@/lib/api", () => ({
  fetchUserPreferences: jest.fn(), submitOnboarding: jest.fn(),
  searchTeams: jest.fn(async () => []), searchTeamsByLocation: jest.fn(async () => []),
  addFavorite: jest.fn(async () => undefined), removeFavorite: jest.fn(async () => undefined),
}));

const load = jest.mocked(fetchUserPreferences);
const save = jest.mocked(submitOnboarding);
/** What a person set in Preferences: rows the checklist shows, and rows it does not. */
const MINE = {
  nfl: 0.1, politics: 1, weather: -1, esports: -1, motorsports: 1, lacrosse: 0.3, chess: -1,
  golf_pga: 0.1, golf_dp_world: 0.1, golf_lpga: 0.1, golf_liv: 0.1,
};

let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  save.mockReset().mockResolvedValue({ status: "ok", onboarding_completed: true });
  mockAuth.getToken.mockReset().mockResolvedValue("test-token");
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

async function open(sport_affinities: Record<string, number>, onboarding_completed = true) {
  load.mockResolvedValue({
    home_location: null, favorites: [], sport_affinities, onboarding_completed,
  } as unknown as UserPreferencesResponse);
  await act(async () => root.render(<OnboardingPage />));
}
const button = (label: string) =>
  [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(label))!;
const tap = (label: string) => act(async () => button(label).click());
/** From the first step to the last, tapping these on the step with the sports. */
async function walk(...taps: string[]) {
  for (let step = 1; step < 5; step += 1) {
    if (step === 4) for (const label of taps) await tap(label);
    await tap("Continue");
  }
}
const saved = () => save.mock.calls[0][0].sport_affinities;

test("going through the checklist without tapping a sport changes no level", async () => {
  await open({ ...MINE, golf: 0.1 });
  await walk();
  await tap("Done");
  expect(save.mock.calls[0][0].replace).toBe(true);
  expect(saved()).toEqual(MINE);
});

test("a tap changes that sport alone, and a second tap puts Less or Hide back", async () => {
  await open(MINE);
  await walk("Hockey", "NFL", "NFL", "Weather", "Weather");
  await tap("Done");
  expect(saved()).toEqual({ ...MINE, hockey: 1 });
});

test("one golf tour can be liked while the account has one Golf level", async () => {
  await open({ ...MINE, golf: 0.1 });
  await walk("PGA");
  await tap("Done");
  expect(saved()).toEqual({ ...MINE, golf_pga: 1 });
});

test("someone who finished before and set no level is not given five sports", async () => {
  await open({});
  await walk("Tennis");
  await tap("Done");
  expect(saved()).toEqual({ tennis: 1 });
});

test.each([
  ["a returning person", MINE, true, "More of: Politics"],
  ["a new person", {}, false, "More of: NFL, College Football, NBA, College Basketball, Baseball"],
])("the last step tells %s what they like, and nothing they did not pick", async (_who, levels, done, line) => {
  await open(levels, done);
  await walk();
  const summary = [...host.querySelectorAll("p")].map((p) => p.textContent);
  expect(summary).toContain(line);
});

test("when the sign-in has ended, the page promises only what it keeps", async () => {
  await open(MINE);
  await walk("Hockey");
  mockAuth.getToken.mockResolvedValue(null);
  jest.useFakeTimers();
  await act(async () => {
    button("Done").click();
    await jest.advanceTimersByTimeAsync(600);
  });
  jest.useRealTimers();
  const words = host.querySelector('[data-testid="onboarding-error"]')?.textContent;
  expect(words).toBe("Your sign-in has ended. Tap Done to sign in again. Your choices stay here while this page is open.");
  expect(save).not.toHaveBeenCalled();

  mockAuth.getToken.mockResolvedValue("test-token");
  await tap("Done");
  expect(saved()).toEqual({ ...MINE, hockey: 1 });
});

describe("the account's levels could not be read when the page opened", () => {
  async function openAfterAFailedRead() {
    load.mockReset().mockRejectedValueOnce(new Error("made-up"));
    await act(async () => root.render(<OnboardingPage />));
  }
  const account = (sport_affinities: Record<string, number>, onboarding_completed: boolean) =>
    load.mockResolvedValueOnce({
      home_location: null, favorites: [], sport_affinities, onboarding_completed,
    } as unknown as UserPreferencesResponse);

  test.each([
    ["has levels", () => account(MINE, true)],
    ["finished before and set none", () => account({}, true)],
    ["cannot be read the second time either", () => load.mockRejectedValueOnce(new Error("made-up"))],
  ])("an account that %s only gets the likes tapped here", async (_what, second) => {
    await openAfterAFailedRead();
    second();
    await walk("Hockey", "Weather", "Weather");
    await tap("Done");
    expect(save.mock.calls[0][0].replace).toBe(false);
    expect(saved()).toEqual({ hockey: 1 });
  });

  test("a new account still gets the five sports the page shows as picked", async () => {
    await openAfterAFailedRead();
    account({}, false);
    await walk("Hockey");
    await tap("Done");
    expect(saved()).toMatchObject({
      nfl: 1, nba: 1, baseball: 1, college_football: 1, college_basketball: 1, hockey: 1, tennis: 0.3,
    });
  });
});
