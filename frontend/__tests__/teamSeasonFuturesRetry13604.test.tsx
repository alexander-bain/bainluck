/**
 * @jest-environment jsdom
 */

// #13604, on the shipped team page: a futures read that failed says so, "Try
// again" brings the rows, and neither can be mistaken for a team that has none.

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import TeamPage from "../app/sport/[sport]/[league]/team/[team]/page";
import { fetchTeamPage } from "../lib/api";

let mockTeam = "harbor-city-lanterns";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useParams: () => ({ sport: "baseball", league: "mlb", team: mockTeam }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
jest.mock("../hooks", () => ({
  __esModule: true,
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("../hooks/useTeamPropRaces", () => ({
  useTeamPropRaces: () => ({ families: [], coverage: null }),
}));
jest.mock("../hooks/useTeamOutcomeStream", () => ({
  useTeamOutcomeStream: () => (row: unknown) => row,
}));
jest.mock("../hooks/useTeamChampionshipStream", () => ({
  useTeamChampionshipStream: (_id: number, path: unknown) => path,
}));
jest.mock("../lib/api", () => ({
  ...jest.requireActual("../lib/api"),
  fetchTeamPage: jest.fn(),
  fetchChampionshipGrid: jest.fn(() => new Promise(() => {})),
}));

const read = fetchTeamPage as jest.Mock;

const EMPTY = {
  team: { id: 7, name: "Harbor City Lanterns", sport_key: "baseball_mlb" },
  upcoming_events: [],
  recent_events: [],
  futures: [],
  championship_path: [],
  season: null,
};
const row = (id: number, market: string, who: string, probability: number) => ({
  market_id: id,
  outcome_id: id,
  market_name: market,
  outcome_name: who,
  probability,
  market_tier: 3,
});
const ROWS = [
  row(11, "Rookie of the Year", "Avery Longmeadow", 0.31),
  row(12, "Manager of the Year", "Jordan Fairweather", 0.18),
];
const FAILED = { ...EMPTY, futures_unavailable: true };
const LOADED = { ...EMPTY, futures: ROWS };

const COULD_NOT = "Couldn't load season futures.";

describe("#13604 the team page and a futures read that failed", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeAll(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });

  const mount = async (team: string) => {
    mockTeam = team;
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
    await act(async () => root.render(<TeamPage />));
  };
  const leave = () => {
    act(() => root.unmount());
    host.remove();
  };
  const text = () => host.textContent ?? "";
  const retryButton = () =>
    Array.from(host.querySelectorAll("button")).find((b) => b.textContent === "Try again");
  const tapRetry = () => act(async () => retryButton()!.click());

  test("failed, retried in vain, retried for real, and still there after Back", async () => {
    read.mockResolvedValueOnce(FAILED);
    await mount("harbor-city-lanterns");
    expect(text()).toContain("Season Futures");
    expect(text()).toContain(COULD_NOT);
    // No count beside the name: "0 markets tracked" would be the false answer.
    expect(text()).not.toContain("tracked");

    read.mockRejectedValueOnce(new Error("offline"));
    await tapRetry();
    expect(text()).toContain("Harbor City Lanterns");
    expect(text()).toContain(COULD_NOT);

    read.mockResolvedValueOnce(LOADED);
    await tapRetry();
    expect(text()).not.toContain(COULD_NOT);
    expect(retryButton()).toBeUndefined();
    expect(text()).toContain("Avery Longmeadow");
    expect(text()).toContain("Jordan Fairweather");
    expect(text()).toContain("2 markets tracked");
    leave();

    // Back from a game paints the last answer while it asks again (#11484).
    read.mockImplementationOnce(() => new Promise(() => {}));
    await mount("harbor-city-lanterns");
    expect(text()).toContain("Avery Longmeadow");
    expect(text()).not.toContain(COULD_NOT);
    leave();
  });

  test("part of the list arrived: the rows stay and the missing ones are counted", async () => {
    read.mockResolvedValueOnce({ ...LOADED, futures_partial: true, futures_omitted_count: 3 });
    await mount("pine-ridge-otters");
    expect(text()).toContain("Avery Longmeadow");
    expect(text()).toContain("3 more futures couldn't be loaded right now.");
    expect(retryButton()).toBeDefined();
    expect(text()).not.toContain("tracked");
    leave();
  });

  test("a team that truly has none gets no section, no notice and no retry", async () => {
    read.mockResolvedValueOnce(EMPTY);
    await mount("copper-bay-comets");
    expect(text()).not.toContain("Season Futures");
    expect(text()).not.toContain("load");
    expect(retryButton()).toBeUndefined();
    expect(text()).toContain("0 markets tracked");
    leave();
  });
});
