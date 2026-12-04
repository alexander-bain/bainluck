/**
 * Guards for #14566 item 2: landing UTM campaign tags survive delayed analytics Accept.
 */

export {};

type GtagCall = unknown[];

const ORIGINAL_ENV = process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID;

function setup(search = "") {
  jest.resetModules();
  process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID = "G-TEST14566";

  const localStore: Record<string, string> = {};
  const sessionStore: Record<string, string> = {};
  const calls: GtagCall[] = [];
  const gtag = (...args: unknown[]) => {
    calls.push(args);
  };

  const win = {
    dataLayer: [],
    gtag,
    navigator: { userAgent: "node" },
    location: {
      href: `https://www.bainluck.com/${search}`,
      pathname: "/",
      search,
    },
    sessionStorage: {
      getItem: (k: string) => (k in sessionStore ? sessionStore[k] : null),
      setItem: (k: string, v: string) => {
        sessionStore[k] = v;
      },
      removeItem: (k: string) => {
        delete sessionStore[k];
      },
    },
  };

  (global as unknown as { window: unknown }).window = win;
  (global as unknown as { localStorage: unknown }).localStorage = {
    getItem: (k: string) => (k in localStore ? localStore[k] : null),
    setItem: (k: string, v: string) => {
      localStore[k] = v;
    },
    removeItem: (k: string) => {
      delete localStore[k];
    },
  };
  (global as unknown as { document: unknown }).document = { title: "Bain Luck", referrer: "" };

  const core = require("@/lib/analytics/core") as typeof import("@/lib/analytics/core");
  const consent = require("@/lib/analytics/telemetryConsent") as typeof import("@/lib/analytics/telemetryConsent");
  return {
    core,
    consent,
    win,
    sessionStore,
    calls,
    pageViewEvents: () => calls.filter((c) => c[0] === "event" && c[1] === "page_view"),
    eventCalls: () => calls.filter((c) => c[0] === "event"),
  };
}

afterEach(() => {
  delete (global as unknown as { window?: unknown }).window;
  delete (global as unknown as { localStorage?: unknown }).localStorage;
  delete (global as unknown as { document?: unknown }).document;
});

afterAll(() => {
  if (ORIGINAL_ENV === undefined) delete process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID;
  else process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID = ORIGINAL_ENV;
});

describe("Landing UTM attribution across delayed analytics consent (#14566)", () => {
  it("land tagged -> move to second page -> accept: first page_view carries the three values", () => {
    const h = setup("?utm_source=x&utm_medium=social&utm_campaign=family&extra=ignored_url_param");
    h.consent.initTelemetryConsent();
    h.core.initializeAnalytics();
    h.core.trackPageView({
      page_type: "guess",
      page_path: "/guess",
      page_title: "Daily Guess",
    });

    // Nothing emitted before Accept.
    expect(h.eventCalls()).toHaveLength(0);
    // Stored value keeps ONLY the three clean tags, never full URL or unrelated params.
    expect(JSON.parse(h.sessionStore["bl_644_landing_utm"])).toEqual({
      campaign_source: "x",
      campaign_medium: "social",
      campaign_name: "family",
    });

    // Navigate to a second untagged page while still undecided.
    h.win.location = {
      href: "https://www.bainluck.com/discover",
      pathname: "/discover",
      search: "",
    };
    h.core.trackPageView({
      page_type: "discover",
      page_path: "/discover",
      page_title: "Discover",
    });
    expect(h.eventCalls()).toHaveLength(0);

    // Accept on page 2 -> first emitted page_view carries the three landing tags.
    h.consent.setTelemetryConsent("all");
    const pageViews = h.pageViewEvents();
    expect(pageViews).toHaveLength(1);
    expect(pageViews[0][2]).toMatchObject({
      page_type: "discover",
      page_path: "/discover",
      campaign_source: "x",
      campaign_medium: "social",
      campaign_name: "family",
    });

    // Consumed after the first page view: next navigation omits them.
    h.core.trackPageView({
      page_type: "sports",
      page_path: "/sports",
      page_title: "Sports",
    });
    const secondView = h.pageViewEvents()[1][2] as Record<string, unknown>;
    expect(secondView).not.toHaveProperty("campaign_source");
    expect(secondView).not.toHaveProperty("campaign_medium");
    expect(secondView).not.toHaveProperty("campaign_name");
  });

  it("land tagged -> decline: nothing is sent and kept values are cleared", () => {
    const h = setup("?utm_source=x&utm_medium=social&utm_campaign=family");
    h.consent.initTelemetryConsent();
    h.core.initializeAnalytics();
    h.core.trackPageView({
      page_type: "guess",
      page_path: "/guess",
      page_title: "Daily Guess",
    });
    expect(h.sessionStore["bl_644_landing_utm"]).toBeDefined();

    h.consent.setTelemetryConsent("none");
    expect(h.eventCalls()).toHaveLength(0);
    expect(h.sessionStore["bl_644_landing_utm"]).toBeUndefined();

    // Even if consent is later granted on another page, declined visit's tags do not reappear.
    h.win.location = {
      href: "https://www.bainluck.com/discover",
      pathname: "/discover",
      search: "",
    };
    h.core.trackPageView({
      page_type: "discover",
      page_path: "/discover",
      page_title: "Discover",
    });
    h.consent.setTelemetryConsent("all");
    const pv = h.pageViewEvents()[0][2] as Record<string, unknown>;
    expect(pv).not.toHaveProperty("campaign_source");
    expect(pv).not.toHaveProperty("campaign_medium");
    expect(pv).not.toHaveProperty("campaign_name");
  });

  it("land untagged: nothing stored and no campaign keys added on accept", () => {
    const h = setup("");
    h.consent.initTelemetryConsent();
    h.core.initializeAnalytics();
    h.core.trackPageView({
      page_type: "home",
      page_path: "/",
      page_title: "Home",
    });
    expect(h.sessionStore["bl_644_landing_utm"]).toBeUndefined();

    h.consent.setTelemetryConsent("all");
    const pv = h.pageViewEvents()[0][2] as Record<string, unknown>;
    expect(pv).not.toHaveProperty("campaign_source");
    expect(pv).not.toHaveProperty("campaign_medium");
    expect(pv).not.toHaveProperty("campaign_name");
  });

  it("drops values >40 chars or with disallowed characters while keeping valid tags", () => {
    const tooLong = "a".repeat(41);
    const h = setup(`?utm_source=news_1-ok&utm_medium=${tooLong}&utm_campaign=bad/slash%20space`);
    h.consent.initTelemetryConsent();
    h.core.initializeAnalytics();
    h.core.trackPageView({
      page_type: "home",
      page_path: "/",
      page_title: "Home",
    });

    expect(JSON.parse(h.sessionStore["bl_644_landing_utm"])).toEqual({
      campaign_source: "news_1-ok",
    });

    h.consent.setTelemetryConsent("all");
    const pv = h.pageViewEvents()[0][2] as Record<string, unknown>;
    expect(pv).toHaveProperty("campaign_source", "news_1-ok");
    expect(pv).not.toHaveProperty("campaign_medium");
    expect(pv).not.toHaveProperty("campaign_name");
  });
});
