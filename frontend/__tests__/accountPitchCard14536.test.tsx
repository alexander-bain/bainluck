/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let mockPathname = "/discover";

const mockAuthState = {
  user: null,
  isLoading: false,
  isAuthenticated: false,
  isAuthAvailable: true,
  authError: null,
  signInWithGoogle: jest.fn(async () => {}),
  signInWithApple: jest.fn(async () => {}),
  signOut: jest.fn(async () => {}),
  getToken: jest.fn(async () => null),
};

let mockPinnedEventIds: number[] = [];
let mockPinnedFuturesIds: number[] = [];
const mockEventsById: Record<number, Record<string, unknown>> = {
  42: {
    id: 42,
    home_team: "Lakers",
    away_team: "Celtics",
    sport: "basketball_nba",
    status: "scheduled",
    start_time: new Date(Date.now() + 86_400_000).toISOString(),
    home_win_prob: 0.55,
    away_win_prob: 0.45,
  },
};

jest.mock("next/navigation", () => ({
  usePathname: () => mockPathname,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/lib/firebase", () => ({
  preloadFirebaseAuth: jest.fn(),
  BACKEND_AUTH_KEY: "bainluck_backend_auth",
}));

jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => mockAuthState,
  useOptionalAuthContext: () => mockAuthState,
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
  usePinnedEvents: () => ({
    pinnedIds: mockPinnedEventIds,
    isPinned: (id: number) => mockPinnedEventIds.includes(id),
    togglePin: jest.fn(),
    isMaxReached: false,
  }),
  usePinnedFutures: () => ({
    pinnedIds: mockPinnedFuturesIds,
    isPinned: (id: number) => mockPinnedFuturesIds.includes(id),
    togglePin: jest.fn(),
    isMaxReached: false,
  }),
}));

jest.mock("@/lib/api", () => ({
  fetchEventsByIdsSettled: jest.fn(async (ids: number[]) => ({
    items: ids.map((id) => mockEventsById[id]).filter(Boolean),
    failedIds: [],
  })),
  fetchFuturesByIdsSettled: jest.fn(async () => ({ items: [], failedIds: [] })),
  fetchFeed: jest.fn(async () => ({ items: [] })),
  fetchMyTeamFutures: jest.fn(async () => ({ markets: [] })),
}));

jest.mock("@/components/EventCard", () => ({
  __esModule: true,
  default: ({ event }: { event: { id: number; home_team: string; away_team: string } }) => (
    <div data-testid={`mock-event-card-${event.id}`}>
      {event.away_team} at {event.home_team}
    </div>
  ),
}));

jest.mock("@/components/FuturesCard", () => ({
  __esModule: true,
  default: ({ market }: { market: { id: number; name: string } }) => (
    <div data-testid={`mock-futures-card-${market.id}`}>{market.name}</div>
  ),
}));

import AccountPitchCard, {
  ACCOUNT_PITCH_BROWSER_NOTICE,
  ACCOUNT_PITCH_NOT_NOW_LABEL,
} from "@/components/AccountPitchCard";
import FirstPinAccountPitchHost from "@/components/FirstPinAccountPitchHost";
import MyStuffPage from "@/app/my-stuff/page";
import {
  dismissMoment,
  isMomentDismissed,
  notifyAnonymousFirstPin,
} from "@/lib/accountPitchMoments";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

async function flushUi(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
  }
}

describe("#14536 Website Account Pitch Card (590: A / Call 139)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    localStorage.clear();
    mockPathname = "/discover";
    mockPinnedEventIds = [];
    mockPinnedFuturesIds = [];
    mockAuthState.isAuthenticated = false;
    mockAuthState.isLoading = false;
    mockAuthState.isAuthAvailable = true;
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    host.remove();
  });

  it("renders standard bullet order, normal-text browser notice, no game-record bullet, and Call 139 dismissal", async () => {
    const onDismiss = jest.fn();
    await act(async () => {
      root?.render(
        <AccountPitchCard
          moment="first_guess_finish"
          confirmationText="Pinned."
          onSignInGoogle={mockAuthState.signInWithGoogle}
          onSignInApple={mockAuthState.signInWithApple}
          onDismiss={onDismiss}
        />,
      );
    });

    const items = [...host.querySelectorAll("li")].map((li) => li.textContent?.trim());
    expect(items).toEqual([
      "Your teams and markets, one tap away on every device.",
      "A Discover feed that learns from every swipe.",
      "Coming: how you do by category, and against friends.",
    ]);
    expect(host.textContent).toContain("Make Bain Luck yours");
    expect(host.textContent).toContain("Pinned.");
    const notice = [...host.querySelectorAll("p")].find((p) =>
      p.textContent?.includes(ACCOUNT_PITCH_BROWSER_NOTICE),
    );
    expect(notice?.className).toContain("text-sm");
    expect(notice?.className).toContain("text-text-primary");
    expect(host.textContent).not.toContain("Your game record, kept.");
    expect(host.textContent).not.toContain("7:30 PM ET");

    const notNow = host.querySelector('[data-testid="account-pitch-not-now"]') as HTMLButtonElement;
    expect(notNow.textContent?.trim()).toBe(ACCOUNT_PITCH_NOT_NOW_LABEL);
    await act(async () => {
      notNow.click();
    });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("puts the Discover bullet first for the discover_like moment", async () => {
    await act(async () => {
      root?.render(
        <AccountPitchCard
          moment="discover_like"
          onSignInGoogle={mockAuthState.signInWithGoogle}
          onSignInApple={mockAuthState.signInWithApple}
          onDismiss={() => {}}
        />,
      );
    });

    const items = [...host.querySelectorAll("li")].map((li) => li.textContent?.trim());
    expect(items[0]).toBe("A Discover feed that learns from every swipe.");
    expect(items[1]).toBe("Your teams and markets, one tap away on every device.");
  });

  it("FirstPinAccountPitchHost shows once, closes via Not now / outside tap / route change, and stays closed on later pins", async () => {
    // 1) Close via "Not now · keep in this browser"
    await act(async () => {
      root?.render(<FirstPinAccountPitchHost />);
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();

    await act(async () => {
      notifyAnonymousFirstPin("event");
    });
    const container = host.querySelector('[data-testid="first-pin-account-pitch"]');
    expect(container).not.toBeNull();
    expect(container?.textContent).toContain("Pinned: it stays at the top of My Stuff.");
    expect(container?.textContent).not.toContain("Saved in this browser.");
    expect(isMomentDismissed("first_pin")).toBe(true);

    const notNow = host.querySelector('[data-testid="account-pitch-not-now"]') as HTMLButtonElement;
    await act(async () => {
      notNow.click();
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();
    await act(async () => {
      notifyAnonymousFirstPin("future");
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();

    // 2) Fresh browser -> open on first pin -> tap outside -> second pin opens nothing
    localStorage.clear();
    await act(async () => {
      notifyAnonymousFirstPin("event");
    });
    const backdrop = host.querySelector('[data-testid="first-pin-backdrop"]') as HTMLDivElement;
    expect(backdrop).not.toBeNull();
    await act(async () => {
      backdrop.click();
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();
    expect(isMomentDismissed("first_pin")).toBe(true);
    await act(async () => {
      notifyAnonymousFirstPin("event");
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();

    // 3) Fresh browser -> open on /discover -> navigate to /sports -> closes and stays closed on second pin
    localStorage.clear();
    await act(async () => {
      notifyAnonymousFirstPin("event");
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).not.toBeNull();
    mockPathname = "/sports";
    await act(async () => {
      root?.render(<FirstPinAccountPitchHost />);
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();
    expect(isMomentDismissed("first_pin")).toBe(true);
    await act(async () => {
      notifyAnonymousFirstPin("event");
    });
    expect(host.querySelector('[data-testid="first-pin-account-pitch"]')).toBeNull();

    dismissMoment("my_stuff");
    expect(isMomentDismissed("my_stuff")).toBe(true);
  });

  it("/my-stuff Place 2: shows empty heading, true standalone helper, and unified card", async () => {
    await act(async () => {
      root?.render(<MyStuffPage />);
    });
    await flushUi();

    expect(host.querySelector('[data-testid="mystuff-signed-out-empty"]')).not.toBeNull();
    expect(host.textContent).toContain("Pin a game or a market and it lands here.");
    expect(host.textContent).toContain("Tap the pin on any game or market. No account needed.");
    expect(host.textContent).not.toContain("pick sports you follow in Preferences");
    expect(host.textContent).not.toContain("See your teams in one place");
    expect(host.querySelector('[data-testid="mystuff-account-pitch"]')).not.toBeNull();
  });

  it("/my-stuff Place 3: renders pinned items first on top with the pitch card underneath", async () => {
    mockPinnedEventIds = [42];
    await act(async () => {
      root?.render(<MyStuffPage />);
    });
    await flushUi();

    const pinned = host.querySelector('[data-testid="mystuff-signed-out-pinned"]');
    const pitch = host.querySelector('[data-testid="mystuff-account-pitch"]');
    expect(pinned).not.toBeNull();
    expect(pitch).not.toBeNull();
    expect(pinned?.textContent).toContain("Celtics at Lakers");
    const order = pinned!.compareDocumentPosition(pitch!);
    expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
