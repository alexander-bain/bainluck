import { minimalDom } from "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import type {
  OnboardingSubmission,
  TeamSearchResult,
  UserFavoriteItem,
  UserPreferencesResponse,
} from "@/lib/types";
import { FIRST_FOLLOW_NOTE } from "@/lib/firstTapNote13774";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  [extra: string]: unknown;
};

const rawCreateElement = (
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement;
(
  minimalDom.document as unknown as {
    createElement: (tag: string) => DomNode & { focus?: () => void };
  }
).createElement = (tag: string) => {
  const el = rawCreateElement(tag);
  if (!el.focus) el.focus = () => {};
  return el;
};

const mockPush = jest.fn();
const mockFetchUserPreferences = jest.fn<Promise<UserPreferencesResponse>, []>();
const mockSubmitOnboarding = jest.fn<
  Promise<{ status: string; onboarding_completed: boolean }>,
  [OnboardingSubmission, string | null | undefined]
>();
const mockSearchTeams = jest.fn<Promise<TeamSearchResult[]>, [string]>();
const mockAddFavorite = jest.fn<Promise<void>, [number, string]>();
const mockRemoveFavorite = jest.fn<Promise<void>, [number, string]>();

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: mockPush, replace: jest.fn(), prefetch: jest.fn() }),
}));

let currentUserUid = "fb-test-77";

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useAuthContext: () => ({
    user: { id: 77, uid: currentUserUid },
    isAuthenticated: true,
    isLoading: false,
    getToken: jest.fn().mockResolvedValue("test-token"),
    signInWithGoogle: jest.fn(),
  }),
  useOptionalAuthContext: () => ({
    user: { id: 77, uid: currentUserUid },
    isAuthenticated: true,
    isLoading: false,
    getToken: jest.fn().mockResolvedValue("test-token"),
    signInWithGoogle: jest.fn(),
  }),
}));

jest.mock("@/hooks", () => ({
  __esModule: true,
  usePageTracking: () => undefined,
  useScrollDepth: () => undefined,
  useEngagementTime: () => undefined,
  useAnalytics: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/api", () => ({
  __esModule: true,
  fetchUserPreferences: () => mockFetchUserPreferences(),
  submitOnboarding: (
    data: OnboardingSubmission,
    token?: string | null,
  ) => mockSubmitOnboarding(data, token),
  searchTeams: (q: string) => mockSearchTeams(q),
  searchTeamsByLocation: jest.fn().mockResolvedValue([]),
  addFavorite: (teamId: number, relationType: string) =>
    mockAddFavorite(teamId, relationType),
  removeFavorite: (teamId: number, relationType: string) =>
    mockRemoveFavorite(teamId, relationType),
}));

import OnboardingPage from "@/app/onboarding/page";

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function getReactProps(node: DomNode): Record<string, unknown> {
  const propsKey = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return propsKey ? ((node[propsKey] as Record<string, unknown>) ?? {}) : {};
}

function invokeClick(node: DomNode): void {
  const onClick = getReactProps(node).onClick as (() => unknown) | undefined;
  if (!onClick) {
    throw new Error(`Missing React onClick handler on <${node.tagName ?? "?"}>`);
  }
  onClick();
}

function invokeChange(node: DomNode, value: string): void {
  const onChange = getReactProps(node).onChange as
    | ((e: { target: { value: string } }) => unknown)
    | undefined;
  if (!onChange) {
    throw new Error(`Missing React onChange handler on <${node.tagName ?? "?"}>`);
  }
  onChange({ target: { value } });
}

function findButtonByText(container: DomNode, label: string): DomNode {
  const found = walk(container).find(
    (node) => node.tagName === "BUTTON" && node.textContent.trim().includes(label),
  );
  if (!found) {
    throw new Error(`Button "${label}" not found`);
  }
  return found;
}

function findInputByPlaceholder(container: DomNode, fragment: string): DomNode {
  const found = walk(container).find(
    (node) =>
      node.tagName === "INPUT" &&
      String(getReactProps(node).placeholder ?? "").includes(fragment),
  );
  if (!found) {
    throw new Error(`Input matching "${fragment}" not found`);
  }
  return found;
}

async function flushMicrotasks(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const SAMPLE_TEAMS: Record<number, TeamSearchResult> = {
  202: {
    id: 202,
    name: "Kansas City Chiefs",
    abbreviation: "KC",
    sport_key: "americanfootball_nfl",
    location: "Kansas City",
    logo_url: null,
  },
  203: {
    id: 203,
    name: "Denver Broncos",
    abbreviation: "DEN",
    sport_key: "americanfootball_nfl",
    location: "Denver",
    logo_url: null,
  },
};

describe("#13774 onboarding follow persists immediately on tap", () => {
  let host: DomNode;
  let root: Root;
  let persistedFavorites: UserFavoriteItem[];

  let testCounter = 0;

  beforeEach(() => {
    jest.clearAllMocks();
    jest.useFakeTimers();
    testCounter += 1;
    currentUserUid = `fb-test-77-${testCounter}`;
    try {
      window.localStorage.clear();
    } catch {
      // ignore if unavailable
    }

    persistedFavorites = [];
    mockFetchUserPreferences.mockImplementation(async () => ({
      home_location: null,
      onboarding_completed: false,
      sport_affinities: {},
      favorites: [...persistedFavorites],
    }));
    mockSubmitOnboarding.mockResolvedValue({
      status: "ok",
      onboarding_completed: true,
    });
    mockAddFavorite.mockImplementation(async (teamId, relationType) => {
      const team = SAMPLE_TEAMS[teamId];
      if (!persistedFavorites.some((f) => f.team_id === teamId && f.relation_type === relationType)) {
        persistedFavorites.push({
          team_id: teamId,
          team_name: team?.name ?? `Team ${teamId}`,
          relation_type: relationType as UserFavoriteItem["relation_type"],
          sport_key: team?.sport_key ?? null,
          logo_url: team?.logo_url ?? null,
          source: "manual",
        });
      }
    });
    mockRemoveFavorite.mockImplementation(async (teamId, relationType) => {
      persistedFavorites = persistedFavorites.filter(
        (f) => !(f.team_id === teamId && f.relation_type === relationType),
      );
    });

    host = (
      minimalDom.document as unknown as {
        createElement: (tag: string) => DomNode;
      }
    ).createElement("div");
    root = createRoot(host as unknown as Element);
  });

  afterEach(async () => {
    jest.useRealTimers();
    await act(async () => {
      root.unmount();
    });
  });

  async function goToStepFollow(): Promise<void> {
    await act(async () => {
      root.render(React.createElement(OnboardingPage));
    });
    await flushMicrotasks();

    await act(async () => {
      invokeClick(findButtonByText(host, "Continue"));
    });
    await flushMicrotasks();
  }

  async function searchAndTapTeam(team: TeamSearchResult): Promise<void> {
    mockSearchTeams.mockResolvedValueOnce([team]);
    const input = findInputByPlaceholder(host, "Search for a team");
    await act(async () => {
      invokeChange(input, team.name.slice(0, 6));
    });
    await act(async () => {
      jest.advanceTimersByTime(300);
    });
    await flushMicrotasks();

    await act(async () => {
      invokeClick(findButtonByText(host, team.name));
    });
    await flushMicrotasks();
  }

  it("saves the followed team immediately on tap so leaving without Finish still keeps it for My Stuff", async () => {
    await goToStepFollow();
    await searchAndTapTeam(SAMPLE_TEAMS[202]);

    expect(mockAddFavorite).toHaveBeenCalledWith(202, "follow");
    expect(mockSubmitOnboarding).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Kansas City Chiefs");
    expect(host.textContent).toContain(FIRST_FOLLOW_NOTE);

    // Leave onboarding without ever pressing Finish / Done
    await act(async () => {
      root.unmount();
    });

    // Re-mounting root so afterEach unmount stays clean
    root = createRoot(host as unknown as Element);

    const prefsForMyStuff = await mockFetchUserPreferences();
    expect(prefsForMyStuff.favorites).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          team_id: 202,
          team_name: "Kansas City Chiefs",
          relation_type: "follow",
        }),
      ]),
    );
  });

  it("calls removeFavorite when removing a followed team chip", async () => {
    await goToStepFollow();
    await searchAndTapTeam(SAMPLE_TEAMS[202]);

    const chip = walk(host).find(
      (node) => node.tagName === "SPAN" && node.textContent.includes("Kansas City Chiefs"),
    );
    if (!chip) {
      throw new Error("Expected Kansas City Chiefs chip on Step 2");
    }
    const removeBtn = walk(chip).find((node) => node.tagName === "BUTTON");
    if (!removeBtn) {
      throw new Error("Expected remove button inside Kansas City Chiefs chip");
    }

    await act(async () => {
      invokeClick(removeBtn);
    });
    await flushMicrotasks();

    expect(mockRemoveFavorite).toHaveBeenCalledWith(202, "follow");
    expect(persistedFavorites).toEqual([]);
  });

  it("rolls back the chip, shows an error message, and suppresses the Follow note when addFavorite rejects", async () => {
    mockAddFavorite.mockRejectedValueOnce(new Error("save failed"));

    await goToStepFollow();
    await searchAndTapTeam(SAMPLE_TEAMS[203]);

    expect(mockAddFavorite).toHaveBeenCalledWith(203, "follow");
    expect(host.textContent).not.toContain("Denver Broncos");
    expect(host.textContent).not.toContain(FIRST_FOLLOW_NOTE);
    expect(host.textContent).toContain("Could not save that team. Try again.");
    expect(persistedFavorites).toEqual([]);

    await searchAndTapTeam(SAMPLE_TEAMS[202]);
    expect(host.textContent).not.toContain("Could not save that team. Try again.");
    expect(host.textContent).toContain("Kansas City Chiefs");
    expect(host.textContent).toContain(FIRST_FOLLOW_NOTE);
  });
});
