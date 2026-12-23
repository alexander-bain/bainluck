/**
 * @jest-environment jsdom
 */

// #11484: Back from a game remounted the team page behind "Loading team...", so
// the browser restored scroll against a short page and landed on the footer. A
// page already read this session must paint its game rows on the first render.

import React from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import TeamPage from "../app/sport/[sport]/[league]/team/[team]/page";
import { fetchTeamPage } from "../lib/api";

let mockTeam = "chicago-bears";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useParams: () => ({ sport: "football", league: "nfl", team: mockTeam }),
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
jest.mock("../components/TeamGameCards", () => ({
  UpcomingGameCard: () => null,
  RecentGameCard: ({ game }: { game: { id: number } }) => <div data-row={game.id} />,
}));
jest.mock("../lib/api", () => ({
  ...jest.requireActual("../lib/api"),
  fetchTeamPage: jest.fn(),
  fetchChampionshipGrid: jest.fn(() => new Promise(() => {})),
}));

const read = fetchTeamPage as jest.Mock;

const PAYLOAD = {
  team: { id: 1, name: "Chicago Bears", sport_key: "americanfootball_nfl" },
  upcoming_events: [],
  recent_events: [{ id: 14780564 }],
  futures: [],
  championship_path: [],
  season: null,
};

describe("#11484 team page keeps its rows across Back", () => {
  let container: HTMLDivElement;
  let root: Root;

  const mount = async () => {
    container = document.createElement("div");
    root = createRoot(container);
    await act(async () => root.render(<TeamPage />));
  };
  const leave = () => act(() => root.unmount());
  const rows = () => container.querySelectorAll("[data-row]").length;

  beforeAll(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });

  test("a return visit paints rows before the refresh answers, and keeps them if it fails", async () => {
    read.mockResolvedValue(PAYLOAD);
    await mount();
    expect(rows()).toBe(1);
    leave();

    let fail: (reason: Error) => void = () => {};
    read.mockImplementation(
      () => new Promise((_resolve, reject) => { fail = reject; }),
    );
    await mount();
    expect(rows()).toBe(1);
    expect(container.textContent).not.toContain("Loading team");

    await act(async () => fail(new Error("offline")));
    expect(rows()).toBe(1);
    expect(container.textContent).not.toContain("Team not found");
    leave();
  });

  test("another team never borrows those rows", async () => {
    mockTeam = "green-bay-packers";
    read.mockImplementation(() => new Promise(() => {}));
    await mount();
    expect(rows()).toBe(0);
    expect(container.textContent).toContain("Loading team");
    leave();
  });
});
