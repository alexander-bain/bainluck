/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn() }),
}));

jest.mock("next/link", () => {
  const ReactLib = jest.requireActual("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

jest.mock("@/hooks", () => ({
  usePinnedEvents: () => ({ pinnedIds: [101], isPinned: () => false, togglePin: jest.fn(), isMaxReached: false }),
  usePinnedFutures: () => ({ pinnedIds: [], isPinned: () => false, togglePin: jest.fn(), isMaxReached: false }),
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => ({
    user: { uid: "u1", displayName: "Jordan", email: "jordan@example.com", photoURL: null },
    isAuthenticated: true,
    isLoading: false,
    signInWithGoogle: jest.fn(async () => {}),
    signInWithApple: jest.fn(async () => {}),
    signOut: jest.fn(async () => {}),
  }),
}));

jest.mock("@/hooks/useCategoryInterests", () => ({
  useCategoryInterests: () => ({
    interests: { nfl: 1.0, chess: 0.1 },
    setInterest: jest.fn(),
    loadError: null,
    retryLoad: jest.fn(),
  }),
  getInterestLabel: (v: number | undefined) => (v === 1.0 ? "More" : v === 0.1 ? "Less" : "Normal"),
  isChosenLevel: (v: number | undefined, opt: number) => (v ?? 0.3) === opt,
}));

const mockRemoveFavorite = jest.fn(async (_teamId: number, _relationType: string) => {});
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  removeFavorite: (teamId: number, relationType: string) => mockRemoveFavorite(teamId, relationType),
}));

const mockTrackFollowTeam = jest.fn();
jest.mock("@/lib/analytics/followPin", () => ({
  trackFollowTeam: (params: unknown) => mockTrackFollowTeam(params),
}));

const mockRefreshPreferences = jest.fn();
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    if (Array.isArray(key) && key[1] === "user-preferences") {
      return {
        data: {
          principal: key[2],
          data: {
            home_location: null,
            sport_affinities: {},
            onboarding_completed: true,
            favorites: [
              { team_id: 1, team_name: "Michigan", relation_type: "follow", sport_key: "americanfootball_ncaaf", logo_url: null, source: "user" },
              { team_id: 2, team_name: "Michigan", relation_type: "follow", sport_key: "basketball_ncaab", logo_url: null, source: "user" },
              { team_id: 1, team_name: "Michigan", relation_type: "local", sport_key: "americanfootball_ncaaf", logo_url: null, source: "geo" },
              { team_id: 3, team_name: "Detroit Lions", relation_type: "local", sport_key: "americanfootball_nfl", logo_url: null, source: "geo" },
              { team_id: 1, team_name: "Michigan", relation_type: "alma_mater", sport_key: "americanfootball_ncaaf", logo_url: null, source: "user" },
              { team_id: 4, team_name: "Oakland", relation_type: "alma_mater", sport_key: "basketball_ncaab", logo_url: null, source: "user" },
              { team_id: 5, team_name: "Ohio State", relation_type: "rival", sport_key: "americanfootball_ncaaf", logo_url: null, source: "user" },
            ],
          },
        },
        mutate: mockRefreshPreferences,
      };
    }
    return { data: undefined, mutate: jest.fn() };
  },
}));

jest.mock("@/components/Analytics/TelemetryPreferences", () => ({
  TelemetryPreferences: () => <section data-testid="telemetry-prefs">Telemetry</section>,
}));

jest.mock("@/components/discover/SignInToPersonalizeInvite", () => ({
  __esModule: true,
  default: () => null,
}));

import PreferencesPage from "@/app/preferences/page";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("#14726 desktop Preferences layout, team disambiguation, and interest choices", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    mockRemoveFavorite.mockReset().mockResolvedValue(undefined);
    mockTrackFollowTeam.mockReset();
    mockRefreshPreferences.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    if (root) {
      await act(async () => {
        root?.unmount();
      });
      root = null;
    }
    host.remove();
  });

  const chipNames = (group: string) =>
    Array.from(host.querySelectorAll(`[data-testid="teams-group-${group}"] button[title="Remove"]`)).map(
      (button) => button.parentElement?.textContent?.replace("×", ""),
    );
  const removeButton = (name: string) =>
    Array.from(host.querySelectorAll<HTMLButtonElement>('button[title="Remove"]')).find((button) =>
      button.parentElement?.textContent?.startsWith(name),
    )!;

  it("widens desktop container, disambiguates duplicate school names by sport, and separates desktop interest rows", async () => {
    await act(async () => {
      root?.render(<PreferencesPage />);
    });

    const shell = host.querySelector('[data-testid="preferences-shell"]') as HTMLElement;
    expect(shell.className).toContain("lg:max-w-none");

    // Two teams, one name: each says its sport. A name used once does not.
    expect(chipNames("teams")).toEqual(["Michigan · NCAAF", "Michigan · NCAAB", "Detroit Lions", "Oakland"]);

    const sportsGroup = host.querySelector('[data-testid="interests-group-sports"]') as HTMLElement;
    const otherGroup = host.querySelector('[data-testid="interests-group-other"]') as HTMLElement;
    expect(sportsGroup.querySelector('[data-testid="interest-desktop-choices-nfl"]')).not.toBeNull();
    expect(sportsGroup.querySelector('[data-testid="interest-desktop-choices-chess"]')).toBeNull();
    expect(otherGroup.querySelector('[data-testid="interest-desktop-choices-chess"]')).not.toBeNull();

    const desktopChoices = sportsGroup.querySelector('[data-testid="interest-desktop-choices-nfl"]') as HTMLElement;
    expect(desktopChoices.className).toContain("hidden md:flex");
    expect(Array.from(desktopChoices.querySelectorAll("button")).map((b) => b.textContent)).toEqual([
      "More",
      "Normal",
      "Less",
      "Hide",
    ]);
  });

  it("#15323: draws one Teams list with each team once, and keeps rivals apart", async () => {
    await act(async () => {
      root?.render(<PreferencesPage />);
    });

    const section = host.querySelector('[data-testid="preferences-teams-section"]') as HTMLElement;
    expect(
      Array.from(section.querySelectorAll('[data-testid^="teams-group-"]')).map((el) => el.getAttribute("data-testid")),
    ).toEqual(["teams-group-teams", "teams-group-rival"]);
    // Football Michigan is on three lists and is drawn once, in the followed place.
    expect(chipNames("teams").filter((name) => name === "Michigan · NCAAF")).toHaveLength(1);
    expect(chipNames("rival")).toEqual(["Ohio State"]);
    for (const gone of ["Following", "Local", "Alma maters"]) expect(section.textContent).not.toContain(gone);
    expect(section.textContent).toContain("Rivals");
  });

  it("#15323: removing a team takes it off every list it is on, then refreshes once", async () => {
    await act(async () => {
      root?.render(<PreferencesPage />);
    });

    await act(async () => {
      removeButton("Michigan · NCAAF").click();
    });

    expect(mockRemoveFavorite.mock.calls).toEqual([[1, "follow"], [1, "local"], [1, "alma_mater"]]);
    expect(mockTrackFollowTeam.mock.calls.map(([params]) => params.relation_type)).toEqual(["follow", "local", "alma_mater"]);
    expect(mockRefreshPreferences).toHaveBeenCalledTimes(1);

    mockRemoveFavorite.mockClear();
    await act(async () => {
      removeButton("Ohio State").click();
    });
    expect(mockRemoveFavorite.mock.calls).toEqual([[5, "rival"]]);
  });

  it("#15323: a list that fails does not keep the team on the others, and the page still refreshes", async () => {
    const quiet = jest.spyOn(console, "error").mockImplementation(() => {});
    mockRemoveFavorite.mockImplementation(async (_teamId, relationType) => {
      if (relationType === "follow") throw new Error("made-up outage");
    });
    try {
      await act(async () => {
        root?.render(<PreferencesPage />);
      });
      await act(async () => {
        removeButton("Michigan · NCAAF").click();
      });

      expect(mockRemoveFavorite.mock.calls.map(([, relationType]) => relationType)).toEqual(["follow", "local", "alma_mater"]);
      expect(mockTrackFollowTeam.mock.calls.map(([params]) => params.relation_type)).toEqual(["local", "alma_mater"]);
      expect(mockRefreshPreferences).toHaveBeenCalledTimes(1);
      expect(removeButton("Michigan · NCAAF").disabled).toBe(false);
    } finally {
      quiet.mockRestore();
    }
  });

  it("keeps phone DOM order (Teams, Interests, Pinned, Account, Telemetry) and places columns only at lg", async () => {
    await act(async () => {
      root?.render(<PreferencesPage />);
    });

    const layout = host.querySelector('[data-testid="preferences-layout"]') as HTMLElement;
    const orderedChildren = Array.from(layout.children) as HTMLElement[];
    expect(orderedChildren.map((el) => el.getAttribute("data-testid"))).toEqual([
      "preferences-teams-section",
      "preferences-interests-section",
      "preferences-pinned-section",
      "preferences-account-section",
      "preferences-telemetry-section",
    ]);

    for (const el of orderedChildren) {
      const classes = el.className.split(/\s+/);
      expect(classes.some((c) => /^order-/.test(c))).toBe(false);
    }

    expect(layout.querySelector('[data-testid="preferences-teams-section"]')?.className).toContain("lg:col-start-1 lg:col-span-5 lg:row-start-1");
    expect(layout.querySelector('[data-testid="preferences-account-section"]')?.className).toContain("lg:col-start-1 lg:col-span-5 lg:row-start-2");
    expect(layout.querySelector('[data-testid="preferences-telemetry-section"]')?.className).toContain("lg:col-start-1 lg:col-span-5 lg:row-start-3");
    expect(layout.querySelector('[data-testid="preferences-interests-section"]')?.className).toContain("lg:col-start-6 lg:col-span-7 lg:row-start-1");
    expect(layout.querySelector('[data-testid="preferences-pinned-section"]')?.className).toContain("lg:col-start-6 lg:col-span-7 lg:row-start-4");
  });
});
