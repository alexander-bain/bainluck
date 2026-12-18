/**
 * Game page (/events/[id]) — failed vs truly empty states.
 *
 * - Failed/malformed event response routes cleanly to [data-testid="event-error-state"]
 *   via describeLoadFailure (never crashes or fakes empty).
 * - History error sanitizes raw HTML/JSON transport errors with describeLoadFailure and
 *   offers Retry inside [data-testid="event-history-error"].
 * - Malformed HTTP 200 history payload triggers showHistoryError + Retry instead of "No history data available".
 * - GameNuggetsStrip13511 separates error (with Try again + role="alert") from empty (role="status").
 */
import "../helpers/minimalDom";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("next/navigation", () => ({
  useParams: () => ({ id: "90421" }),
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ replace: () => {}, push: () => {} }),
}));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...rest }: { children: React.ReactNode; href: unknown }) =>
    React.createElement("a", { href: String(href), ...rest }, children),
}));
jest.mock("@/hooks", () => ({
  ...jest.requireActual("@/hooks"),
  usePageTracking: () => {},
  useScrollDepth: () => {},
  useEngagementTime: () => {},
  useAnalytics: () => ({ track: jest.fn(), trackNavigationClick: jest.fn(), recordEvent: jest.fn() }),
  usePinnedEvents: () => ({ isPinned: () => false, togglePin: () => {}, isMaxReached: false }),
}));
jest.mock("@/components/Analytics", () => ({ useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => ({ user: null, isLoading: false, isAuthenticated: false }),
}));
jest.mock("@/hooks/useLiveEventStream", () => ({
  heldFrameAfter: () => null,
  useLiveEventStream: () => ({
    connected: false,
    blendPreview: null,
    blendPreviewNow: null,
    latestFrame: null,
  }),
}));
jest.mock("@/hooks/useGameMarketsStream", () => ({
  useGameMarketsStream: () => ({ data: undefined }),
}));
jest.mock("@/lib/event/ownerNuggetsSwitch", () => ({
  ...jest.requireActual("@/lib/event/ownerNuggetsSwitch"),
  resolveOwnerNuggetsViewState: () => ({ showStrip: false, showLists: true }),
}));
jest.mock("@/hooks/useOwnerNuggetsPreview", () => ({
  useOwnerNuggetsPreview: () => ({
    shouldFetch: false,
    isOwner: false,
    switchOn: false,
    listsOpen: false,
    toggleSwitch: () => {},
    toggleLists: () => {},
    openSection: () => {},
  }),
}));
jest.mock("@/components/OddsChart", () => ({
  __esModule: true,
  default: () => React.createElement("div", { "data-testid": "odds-chart" }, "chart"),
}));

jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchEvent: jest.fn(),
  fetchEventHistory: jest.fn(),
  fetchEventTournament: jest.fn(async () => null),
  fetchEventPublications: jest.fn(async () => []),
  fetchTeamProgression: jest.fn(async () => null),
  fetchRelatedFutures: jest.fn(async () => ({ markets: [] })),
}));

import EventDetailPage from "@/app/events/[id]/page";
import { fetchEvent, fetchEventHistory } from "@/lib/api";
import { attachScoringPlays } from "@/lib/chartGameState";
import { derivePeriodBoundaries, normalizePeriodLabel } from "@/lib/periodMarkers";
import { computeLastChartPoint } from "@/lib/eventKeyStats";

interface FakeEl {
  nodeType?: number;
  tagName?: string;
  childNodes?: FakeEl[];
  textContent?: string;
  [extra: string]: unknown;
}

function findAll(root: FakeEl | null | undefined, pred: (el: FakeEl) => boolean, out: FakeEl[] = []): FakeEl[] {
  if (!root) return out;
  if (root.nodeType === 1 && pred(root)) out.push(root);
  for (const ch of root.childNodes ?? []) findAll(ch, pred, out);
  return out;
}

const until = async (pred: () => boolean, what: string) => {
  const deadline = Date.now() + 2500;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for: ${what}`);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
  }
};

async function clickButton(btn: FakeEl | undefined) {
  await act(async () => {
    if (!btn) return;
    const propsKey = Object.keys(btn).find((k) => k.startsWith("__reactProps$"));
    const props = propsKey ? (btn[propsKey] as { onClick?: (e?: unknown) => void }) : undefined;
    if (typeof props?.onClick === "function") props.onClick({ preventDefault() {}, stopPropagation() {} });
  });
}

const EVENT = {
  id: 90421,
  sport: "basketball_nba",
  sport_title: "NBA",
  home_team: "Harbor Hawks",
  away_team: "Valley Foxes",
  status: "scheduled",
  commence_time: new Date(Date.now() + 3600_000).toISOString(),
  has_price_history: true,
  win_probability_sources: {},
  current_odds: { home_probability: 0.56, away_probability: 0.44 },
};

describe("Game page (/events/[id]) — failed vs truly empty states", () => {
  const mockEvent = fetchEvent as jest.Mock;
  const mockHistory = fetchEventHistory as jest.Mock;

  beforeEach(() => {
    jest.clearAllMocks();
    Object.assign(window as unknown as Record<string, unknown>, {
      history: { state: null, replaceState: jest.fn() },
      location: { hostname: "localhost", href: "http://localhost/events/90421" },
      setTimeout,
      clearTimeout,
      setInterval,
      clearInterval,
    });
    Object.assign(document as unknown as Record<string, unknown>, {
      referrer: "",
    });
    (document.body as unknown as FakeEl).childNodes = [];
  });

  it("malformed HTTP 200 event reply lands on event-error-state instead of crashing", async () => {
    mockEvent.mockResolvedValueOnce({ ok: true });
    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-error-state").length > 0,
      "malformed event error",
    );

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "event-error-state")).toHaveLength(1);
    expect(h.textContent).not.toContain("Event not found");

    await act(async () => root.unmount());
  });

  it("history failure sanitizes raw JSON/transport errors and recovers to OddsChart on Retry", async () => {
    mockEvent.mockResolvedValue(EVENT);
    mockHistory
      .mockRejectedValueOnce(Object.assign(new Error("Unexpected token '<', \"<html>\" is not valid JSON"), { status: 502 }))
      .mockResolvedValueOnce({ history: [], win_prob_history: [], espn_history: [], bookmaker_history: {} });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
      "history error state",
    );

    const h = host as unknown as FakeEl;
    const errBox = findAll(h, (el) => el["data-testid"] === "event-history-error")[0];
    expect(errBox).toBeDefined();
    expect(errBox?.role).toBe("alert");
    expect(h.textContent).toContain("Unable to load history");
    expect(h.textContent).not.toContain("Unexpected token");
    expect(h.textContent).not.toContain("not valid JSON");

    const retry = findAll(errBox, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Retry"))[0];
    expect(retry).toBeDefined();
    await clickButton(retry);
    await until(() => findAll(h, (el) => el["data-testid"] === "odds-chart").length > 0, "history recovered");

    expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);
    await act(async () => root.unmount());
  });

  it("null history reply and history array containing a null reading on finished or scheduled game both show retryable history error without crashing", async () => {
    for (const fixtureEvent of [
      EVENT,
      {
        ...EVENT,
        status: "completed",
        home_score: 102,
        away_score: 98,
        commence_time: "2025-11-15T00:00:00+00:00",
      },
    ]) {
      mockEvent.mockResolvedValue(fixtureEvent);
      for (const badHistory of [
        null,
        { history: [null], win_prob_history: [], espn_history: [], bookmaker_history: {} },
      ]) {
        mockHistory.mockResolvedValueOnce(badHistory);

        const host = document.createElement("div");
        const root: Root = createRoot(host);
        await act(async () => {
          root.render(
            <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
              <EventDetailPage params={{ id: "90421" }} />
            </SWRConfig>,
          );
        });
        await until(
          () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
          "malformed history error",
        );

        const h = host as unknown as FakeEl;
        expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(1);
        expect(h.textContent).toContain("Win Probability");
        expect(h.textContent).toContain("Unable to load history");
        expect(h.textContent).not.toContain("No history data available");
        await act(async () => root.unmount());
      }
    }
  });

  it.each([
    [404, "History not found"],
    [410, "This history is no longer listed"],
  ])("history HTTP %i shows %s with role=status and no Retry button", async (status, expectedTitle) => {
    mockEvent.mockResolvedValue(EVENT);
    mockHistory.mockRejectedValueOnce(Object.assign(new Error(`Missing (${status})`), { status }));

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
      `history ${status} state`,
    );

    const h = host as unknown as FakeEl;
    const errBox = findAll(h, (el) => el["data-testid"] === "event-history-error")[0];
    expect(errBox?.role).toBe("status");
    expect(h.textContent).toContain(expectedTitle);
    expect(h.textContent).not.toContain("Unable to load history");
    expect(findAll(errBox, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Retry"))).toHaveLength(0);
    await act(async () => root.unmount());
  });

  it("object in place of history array alongside valid espn_history shows retryable history error instead of blanking completed or scheduled game", async () => {
    const completedEvent = {
      ...EVENT,
      status: "completed",
      home_score: 102,
      away_score: 98,
      commence_time: "2025-11-15T00:00:00+00:00",
    };
    mockEvent.mockResolvedValue(completedEvent);
    mockHistory
      .mockResolvedValueOnce({ history: {}, espn_history: [], win_prob_history: [], bookmaker_history: {} })
      .mockResolvedValueOnce({ history: [], espn_history: [], win_prob_history: [], bookmaker_history: {} });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(
      () => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
      "object-shaped history field error",
    );

    const h = host as unknown as FakeEl;
    expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(1);
    expect(h.textContent).toContain("Unable to load history");

    const retry = findAll(h, (el) => el.tagName === "BUTTON" && (el.textContent ?? "").includes("Retry"))[0];
    expect(retry).toBeDefined();
    await clickButton(retry);
    await until(() => findAll(h, (el) => el["data-testid"] === "odds-chart").length > 0, "history recovers from object history");
    expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);

    await act(async () => root.unmount());
  });

  it("populated chart rejects win_prob_history null series, empty history objects, and timestamp-less aggregate_line points", async () => {
    mockEvent.mockResolvedValue(EVENT);
    const validHistory = {
      history: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }],
      espn_history: [],
      win_prob_history: { test: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }] },
      aggregate_line: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }],
      bookmaker_history: {},
    };
    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce({ ...validHistory, win_prob_history: { test: null } })
      .mockResolvedValueOnce({ ...validHistory, history: [{}] })
      .mockResolvedValueOnce({ ...validHistory, aggregate_line: [{ home_probability: 0.55 }] })
      .mockResolvedValueOnce(validHistory);

    const { useSWRConfig } = await import("swr");
    let scopedMutate: ((key: [string, number, boolean]) => Promise<unknown>) | null = null;
    function CaptureMutate() {
      const { mutate } = useSWRConfig();
      scopedMutate = (k: [string, number, boolean]) => mutate(k);
      return null;
    }

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CaptureMutate />
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(() => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "odds-chart").length > 0, "initial populated game chart");

    const h = host as unknown as FakeEl;
    for (const label of ["win_prob_history null series", "empty object in history", "timestamp-less aggregate_line"]) {
      await act(async () => {
        try {
          await scopedMutate?.(["history", 90421, false]);
        } catch {
          // expected 502 validation error
        }
      });
      await until(
        () => findAll(h, (el) => el["data-testid"] === "odds-chart").length === 1,
        `chart preserved after ${label}`,
      );
      expect(findAll(h, (el) => el["data-testid"] === "odds-chart")).toHaveLength(1);
      expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);
    }

    await act(async () => {
      await scopedMutate?.(["history", 90421, false]);
    });
    expect(findAll(h, (el) => el["data-testid"] === "odds-chart")).toHaveLength(1);
    await act(async () => root.unmount());

    // Initial load with win_prob_history: { test: null }, empty history object, or timestamp-less aggregate_line fails cleanly with Retry
    for (const badInit of [
      { ...validHistory, win_prob_history: { test: null } },
      { ...validHistory, history: [{}] },
      { ...validHistory, aggregate_line: [{ home_probability: 0.55 }] },
    ]) {
      mockHistory.mockResolvedValueOnce(badInit);
      const errHost = document.createElement("div");
      const errRoot: Root = createRoot(errHost);
      await act(async () => {
        errRoot.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
            <EventDetailPage params={{ id: "90421" }} />
          </SWRConfig>,
        );
      });
      await until(
        () => findAll(errHost as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
        "initial load malformed series shows Retry",
      );
      const eh = errHost as unknown as FakeEl;
      expect(findAll(eh, (el) => el["data-testid"] === "event-history-error")).toHaveLength(1);
      await act(async () => errRoot.unmount());
    }
  });

  it("populated chart rejects out-of-range aggregate_line/history probabilities and probability-less points", async () => {
    mockEvent.mockResolvedValue(EVENT);
    const validHistory = {
      history: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }],
      espn_history: [],
      win_prob_history: { test: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }] },
      aggregate_line: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 0.55 }],
      bookmaker_history: {},
    };
    const outOfRangeAgg = {
      ...validHistory,
      aggregate_line: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: 1.3 }],
    };
    const negHistoryProb = {
      ...validHistory,
      history: [{ timestamp: "2025-11-15T00:00:00+00:00", home_probability: -0.3 }],
    };
    const missingProbFields = {
      ...validHistory,
      aggregate_line: [{ timestamp: "2025-11-15T00:00:00+00:00" }],
      history: [{ timestamp: "2025-11-15T00:00:00+00:00" }],
    };

    mockHistory
      .mockResolvedValueOnce(validHistory)
      .mockResolvedValueOnce(outOfRangeAgg)
      .mockResolvedValueOnce(negHistoryProb)
      .mockResolvedValueOnce(missingProbFields)
      .mockResolvedValueOnce(validHistory);

    const { useSWRConfig } = await import("swr");
    let scopedMutate: ((key: [string, number, boolean]) => Promise<unknown>) | null = null;
    function CaptureMutate() {
      const { mutate } = useSWRConfig();
      scopedMutate = (k: [string, number, boolean]) => mutate(k);
      return null;
    }

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <CaptureMutate />
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(() => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "odds-chart").length > 0, "initial populated chart for prob bounds");

    const h = host as unknown as FakeEl;
    for (const label of ["aggregate_line 1.3", "history -0.3", "missing probability fields"]) {
      await act(async () => {
        try {
          await scopedMutate?.(["history", 90421, false]);
        } catch {
          // expected 502 validation error
        }
      });
      await until(
        () => findAll(h, (el) => el["data-testid"] === "odds-chart").length === 1,
        `chart preserved after ${label}`,
      );
      expect(findAll(h, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);
    }

    await act(async () => {
      await scopedMutate?.(["history", 90421, false]);
    });
    expect(findAll(h, (el) => el["data-testid"] === "odds-chart")).toHaveLength(1);
    await act(async () => root.unmount());

    for (const badInit of [outOfRangeAgg, negHistoryProb, missingProbFields]) {
      mockHistory.mockResolvedValueOnce(badInit);
      const errHost = document.createElement("div");
      const errRoot: Root = createRoot(errHost);
      await act(async () => {
        errRoot.render(
          <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
            <EventDetailPage params={{ id: "90421" }} />
          </SWRConfig>,
        );
      });
      await until(
        () => findAll(errHost as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error").length > 0,
        "initial load invalid probability shows Retry",
      );
      await act(async () => errRoot.unmount());
    }
  });

  it("skips null and unusable optional scoring_plays entries instead of throwing on the chart", async () => {
    const validPlay1 = {
      timestamp: "2025-11-15T00:10:00+00:00",
      period: "Q1",
      clock: "08:00",
      team: "Home",
      description: "Opening goal",
      home_score: 1,
      away_score: 0,
      scoring_team: "home" as const,
      is_home: true,
      type: "score",
    };
    const validPlay2 = {
      timestamp: "2025-11-15T00:25:00+00:00",
      period: "Q2",
      clock: "12:00",
      team: "Away",
      description: "Equalizer",
      home_score: 1,
      away_score: 1,
      scoring_team: "away" as const,
      is_home: false,
      type: "score",
    };
    const mixedPlays = [
      null,
      {},
      { period: "Q1", timestamp: null },
      { period: "Q1", timestamp: "not-a-timestamp" },
      validPlay1,
      validPlay2,
    ] as unknown as Array<typeof validPlay1>;

    const chartPoints: Array<{
      timestamp: string;
      home_probability: number;
      _scoringPlay?: typeof validPlay1;
    }> = [
      { timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 },
      { timestamp: "2025-11-15T00:25:00+00:00", home_probability: 0.5 },
    ];
    const attached = attachScoringPlays(
      chartPoints.map((p) => ({ ...p })),
      mixedPlays,
    );
    expect(attached[0]._scoringPlay).toEqual(validPlay1);
    expect(attached[1]._scoringPlay).toEqual(validPlay2);

    const boundaries = derivePeriodBoundaries(undefined, undefined, mixedPlays, undefined, "basketball_nba");
    expect(boundaries.map((b) => b.label)).toEqual(["Q1", "Q2"]);

    const lastPoint = computeLastChartPoint(
      {
        scoring_plays: mixedPlays,
        espn_history: [],
        win_prob_history: {},
        history: [{ timestamp: "2025-11-15T00:25:00+00:00", home_probability: 0.5 }],
        aggregate_line: [],
        bookmaker_history: {},
      } as unknown as Parameters<typeof computeLastChartPoint>[0],
      1,
      1,
    );
    expect(lastPoint?.scoringPlay?.description).toBe("Equalizer");

    mockEvent.mockResolvedValue({
      id: 90421,
      home_team: "Alpha Cubs",
      away_team: "Beta Foxes",
      sport: "basketball_nba",
      status: "live",
      commence_time: "2025-11-15T00:00:00+00:00",
      home_score: 1,
      away_score: 1,
      win_probability_sources: { test: { home_prob: 0.5 } },
    });
    mockHistory.mockResolvedValue({
      history: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }],
      espn_history: [],
      win_prob_history: { test: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }] },
      aggregate_line: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }],
      bookmaker_history: {},
      scoring_plays: mixedPlays,
    });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(() => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "odds-chart").length > 0, "chart rendered with mixed scoring_plays");
    expect(findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);
    await act(async () => root.unmount());
  });

  it("skips non-string number or object period labels in scoring_plays and periodMarkers without blanking the page", async () => {
    expect(normalizePeriodLabel(2 as unknown as string, "basketball_nba")).toBe("");
    expect(normalizePeriodLabel({} as unknown as string, "basketball_nba")).toBe("");

    const playsWithNumberPeriod = [
      {
        timestamp: "2025-11-15T00:10:00+00:00",
        period: "1",
        clock: "08:00",
        team: "Home",
        description: "First period goal",
        home_score: 1,
        away_score: 0,
        scoring_team: "home" as const,
        is_home: true,
        type: "score",
      },
      {
        timestamp: "2025-11-15T00:25:00+00:00",
        period: 2 as unknown as string,
        clock: "12:00",
        team: "Away",
        description: "Numeric period play",
        home_score: 1,
        away_score: 1,
        scoring_team: "away" as const,
        is_home: false,
        type: "score",
      },
      {
        timestamp: "2025-11-15T00:35:00+00:00",
        period: {} as unknown as string,
        clock: "15:00",
        team: "Away",
        description: "Object period play",
        home_score: 1,
        away_score: 2,
        scoring_team: "away" as const,
        is_home: false,
        type: "score",
      },
    ];

    const boundaries = derivePeriodBoundaries(undefined, undefined, playsWithNumberPeriod, undefined, "basketball_nba");
    expect(boundaries.map((b) => b.label)).toEqual(["Q1"]);

    mockEvent.mockResolvedValue({
      id: 90421,
      home_team: "Alpha Cubs",
      away_team: "Beta Foxes",
      sport: "basketball_nba",
      status: "live",
      commence_time: "2025-11-15T00:00:00+00:00",
      home_score: 1,
      away_score: 1,
      win_probability_sources: { test: { home_prob: 0.5 } },
    });
    mockHistory.mockResolvedValue({
      history: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }],
      espn_history: [],
      win_prob_history: { test: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }] },
      aggregate_line: [{ timestamp: "2025-11-15T00:10:00+00:00", home_probability: 0.6 }],
      bookmaker_history: {},
      scoring_plays: playsWithNumberPeriod,
    });

    const host = document.createElement("div");
    const root: Root = createRoot(host);
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
          <EventDetailPage params={{ id: "90421" }} />
        </SWRConfig>,
      );
    });
    await until(() => findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "odds-chart").length > 0, "chart rendered with numeric/object scoring_plays.period");
    expect(findAll(host as unknown as FakeEl, (el) => el["data-testid"] === "event-history-error")).toHaveLength(0);
    await act(async () => root.unmount());
  });
});
