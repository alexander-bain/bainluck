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
    user: { uid: "u1", displayName: "Alex", email: "alex@example.com", photoURL: null },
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
            ],
          },
        },
        mutate: jest.fn(),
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
import { bindToPrincipal } from "@/lib/clientPrincipal";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("#14726 desktop Preferences layout, team disambiguation, and interest choices", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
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

  it("widens desktop container, disambiguates duplicate school names by sport, dedupes Local vs Following, and separates desktop interest rows", async () => {
    await act(async () => {
      root?.render(<PreferencesPage />);
    });

    const shell = host.querySelector('[data-testid="preferences-shell"]') as HTMLElement;
    expect(shell.className).toContain("lg:max-w-none");

    const followGroup = host.querySelector('[data-testid="teams-group-follow"]') as HTMLElement;
    expect(followGroup.textContent).toContain("Michigan · NCAAF");
    expect(followGroup.textContent).toContain("Michigan · NCAAB");

    const localGroup = host.querySelector('[data-testid="teams-group-local"]') as HTMLElement;
    expect(localGroup.textContent).not.toContain("Michigan");
    expect(localGroup.textContent).toContain("Detroit Lions");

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
