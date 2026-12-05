/**
 * #14758 item 3 + Decision 656: A + Fable's 3:29 AM PT CHANGES:
 *   1. `PageShareControl` (652: A) renders native "Send to a friend" + "Copy link"
 *      on phones (no text box) and toggle + "Copy link" -> auto-growing message box + "Copy"
 *      on desktop, with every outgoing URL built via `buildOutgoingShareUrl`.
 *   2. Game (`/events/[id]`), market (`/futures/[id]`), and set (`/collections/[slug]`)
 *      pages mount `<PageShareControl />` cleanly.
 *   3. Set cards on Discover (`RoundupCard`, `ThemeBundleCard`) route shared links to
 *      the set's own `/collections/<slug>` page with `content_type=collection` and
 *      use the set's short name.
 *   4. Every share sentence uses the Decision 656: A flat table in `lib/share.ts`:
 *      - 3-way game with draw matches exact headline order and values
 *      - 2-way game on rounding edge matches `EventPageHeadline199` (#14707 parity)
 *      - Open games clamp 100% / 0% to `>99%` / `<1%`
 *      - Binary Yes/No market ALWAYS quotes Yes side (never "chance of No")
 *      - Non-question titles take a colon, never an added `?`, zero `—`, zero Follow/Track.
 */

import React from "react";
import { readFileSync } from "fs";
import { join } from "path";
import { renderToStaticMarkup } from "react-dom/server";

const mockBars: { shareUrl: string; shareText?: string; contentType?: string; itemId?: string | number }[] = [];

jest.mock("next/link", () => {
  const ReactLib = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...props }: { href: string; children: React.ReactNode }) =>
      ReactLib.createElement("a", { href, ...props }, children),
  };
});

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
}));

jest.mock("@/components/Analytics", () => ({
  __esModule: true,
  useAnalyticsContext: () => ({ track: () => {} }),
}));

jest.mock("@/components/discover/shared", () => {
  const actual = jest.requireActual("@/components/discover/shared");
  const ReactLib = require("react");
  return {
    ...actual,
    ActionBar: (props: {
      shareUrl: string;
      shareText?: string;
      contentType?: string;
      itemId?: string | number;
    }) => {
      mockBars.push({
        shareUrl: props.shareUrl,
        shareText: props.shareText,
        contentType: props.contentType,
        itemId: props.itemId,
      });
      return ReactLib.createElement("div", { "data-testid": "action-bar-stub" });
    },
  };
});

import PageShareControl from "@/components/PageShareControl";
import { BundleActionBar } from "@/components/discover/BundleActionBar";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { ThemeBundleCard } from "@/components/discover/ThemeBundleCard";
import {
  resolveEventPageHeadline199,
  type ResolveEventPageHeadline199Input,
} from "@/lib/eventPageHeadline199";
import {
  buildBundleShareText,
  buildCollectionPageShareSentence,
  buildEventPageShareSentence,
  buildGameShareSentence,
  buildLadderShareText,
  buildMarketShareSentence,
  isFuturesDataSettled,
  pickMarketShareOutcome,
  resolveOpenMarketSharePercent,
  toBundleShareMemberFromFutures,
} from "@/lib/share";
import { parseCollection } from "@/lib/collections";
import type { EventDetailResponse, FeedFuturesData, FeedItem } from "@/lib/types";

const FRONTEND_ROOT = join(__dirname, "../..");

function makeHeadlineInput(
  overrides: Omit<Partial<ResolveEventPageHeadline199Input>, "event"> & {
    event?: Partial<EventDetailResponse>;
  } = {},
): ResolveEventPageHeadline199Input {
  const { event: eventOverrides, ...rest } = overrides;
  const event = {
    id: 15353047,
    sport: "soccer_spain_la_liga",
    sport_key: "soccer_spain_la_liga",
    home_team: "Real Racing Club de Santander",
    away_team: "Deportivo La Coruña",
    status: "scheduled",
    commence_time: new Date(Date.now() + 86_400_000).toISOString(),
    home_score: null,
    away_score: null,
    current_odds: {
      home_probability: 0.42,
      away_probability: 0.32,
      home_rendered_percent: 42,
      away_rendered_percent: 32,
      draw_probability: 0.26,
      draw_rendered_percent: 26,
      captured_at: null,
      spread: null,
      over_under: null,
      projected_home_score: null,
      projected_away_score: null,
    },
    ...eventOverrides,
  } as EventDetailResponse;

  return {
    event,
    effectivelyLive: false,
    isLive: false,
    isFinished: false,
    isSuspended: false,
    venueVoided: false,
    venueSettledSentence: null,
    stoppageLabel: null,
    sourceStoppageLabel: null,
    silentWithinLive: false,
    startClock: "clock",
    pregameStateLabel: null,
    liveClockLabel: null,
    bestHomeScore: null,
    bestAwayScore: null,
    heroScorePairPresent: false,
    heroScoreIsStoppageFiller: false,
    projectedPairRaw: null,
    projectedPairAdmitted: false,
    homeProb: event.current_odds?.home_probability ?? null,
    servedAwayProb: event.current_odds?.away_probability ?? null,
    homePct: event.current_odds?.home_rendered_percent ?? null,
    servedAwayPct: event.current_odds?.away_rendered_percent ?? null,
    probSourceLabel: null,
    tenthsOptIn: false,
    settledWinnerSide: null,
    gameMarkets: null,
    ...rest,
  };
}

describe("#14758 item 3 — PageShareControl (652: A)", () => {
  const originalSiteUrl = process.env.NEXT_PUBLIC_SITE_URL;

  beforeEach(() => {
    delete process.env.NEXT_PUBLIC_SITE_URL;
  });

  afterAll(() => {
    if (originalSiteUrl === undefined) {
      delete process.env.NEXT_PUBLIC_SITE_URL;
    } else {
      process.env.NEXT_PUBLIC_SITE_URL = originalSiteUrl;
    }
  });

  it("phone mode shows 'Send to a friend' and small 'Copy link' with no text box", () => {
    const html = renderToStaticMarkup(
      <PageShareControl
        path="/futures/60641373"
        contentType="futures"
        itemId={60641373}
        title="Will Example Co IPO next year?"
        shareSentence="Will Example Co IPO next year? 37% chance."
        sourceSection="futures_page"
        forceCanShare
      />,
    );
    expect(html).toContain('data-mode="native"');
    expect(html).toContain("Send to a friend");
    expect(html).toContain("Copy link");
    expect(html).not.toContain("<textarea");
  });

  it("desktop mode reveals auto-growing message box (no clipping/scroll classes) with tagged page URL", () => {
    const html = renderToStaticMarkup(
      <PageShareControl
        path="/collections/machinery-oscars-best-picture"
        contentType="collection"
        itemId="machinery-oscars-best-picture"
        title="Oscars Best Picture"
        shareSentence="Oscars Best Picture: The Odyssey, 48% chance."
        sourceSection="collection_page"
        forceCanShare={false}
        defaultDesktopOpen
      />,
    );
    expect(html).toContain('data-mode="desktop"');
    expect(html).toContain("Send to a friend");
    expect(html).toContain("Copy link");
    expect(html).toContain("<textarea");
    expect(html).toContain("resize-none overflow-hidden");
    expect(html).toContain("Oscars Best Picture: The Odyssey, 48% chance.");
    expect(html).toContain(
      "https://www.bainluck.com/collections/machinery-oscars-best-picture?utm_source=share&amp;utm_medium=web&amp;utm_campaign=page&amp;content_type=collection&amp;item_id=machinery-oscars-best-picture",
    );
  });

  it("is mounted on the game, market, and set pages", () => {
    const eventPage = readFileSync(join(FRONTEND_ROOT, "app/events/[id]/page.tsx"), "utf8");
    const futuresPage = readFileSync(join(FRONTEND_ROOT, "app/futures/[id]/page.tsx"), "utf8");
    const collectionHub = readFileSync(join(FRONTEND_ROOT, "components/collections/CollectionHub.tsx"), "utf8");

    expect(eventPage).toContain("<PageShareControl");
    expect(eventPage).toContain('sourceSection="event_page"');
    expect(futuresPage).toContain("<PageShareControl");
    expect(futuresPage).toContain('sourceSection="futures_page"');
    expect(collectionHub).toContain("<PageShareControl");
    expect(collectionHub).toContain('sourceSection="collection_page"');
  });
});

describe("#14758 — set card links open the set page with short name and canonical tags", () => {
  const sampleItem = {
    type: "futures",
    id: 901,
    data: {
      id: 901,
      name: "Oscar Winner: Best Picture",
      status: "open",
      top_outcomes: [{ id: 1, name: "The Odyssey", probability: 0.48, rendered_percent: 48 }],
    },
  } as unknown as FeedItem;

  beforeEach(() => {
    mockBars.length = 0;
  });

  it("RoundupCard shares /collections/<slug> and uses short collectionRef.name rather than long editorial headline", () => {
    renderToStaticMarkup(
      <RoundupCard
        title="Oscars Best Picture"
        bundleId="roundup:machinery-oscars-best-picture"
        storyKey="roundup:machinery-oscars-best-picture"
        items={[sampleItem]}
        contract={{
          title: "The Odyssey leads Best Picture, with 7 films at 75% or better to be nominated",
          kicker: "Oscars",
          rows: [
            { market_id: 901, label: "The Odyssey", probability: 0.48 },
            { market_id: 902, label: "Hamnet", probability: 0.24 },
            { market_id: 903, label: "Sinners", probability: 0.14 },
          ],
          footer: "8 markets",
          paired_metric_set: {
            set_id: "oscars-2027-best-picture",
            title: "The Odyssey leads Best Picture, with 7 films at 75% or better to be nominated",
            entries: [{ subject: "The Odyssey", stage_1_probability: 0.99, stage_2_probability: 0.48 }],
          },
        } as never}
        collectionRef={{
          slug: "machinery-oscars-best-picture",
          name: "Oscars Best Picture",
          short_name: "Oscars Best Picture",
          revision: 1,
          collection_count: 8,
        }}
      />,
    );

    expect(mockBars.length).toBe(1);
    const url = new URL(mockBars[0].shareUrl);
    expect(url.pathname).toBe("/collections/machinery-oscars-best-picture");
    expect(url.searchParams.get("utm_source")).toBe("share");
    expect(url.searchParams.get("utm_medium")).toBe("web");
    expect(url.searchParams.get("utm_campaign")).toBe("card");
    expect(url.searchParams.get("content_type")).toBe("collection");
    expect(url.searchParams.get("item_id")).toBe("machinery-oscars-best-picture");
    expect(mockBars[0].shareText).toBe("Oscars Best Picture: The Odyssey, 48% chance.");

    // Without server `short_name`, a non-question paired roundup falls back to "<Title> on Bain Luck."
    mockBars.length = 0;
    renderToStaticMarkup(
      <RoundupCard
        title="Oscars Best Picture"
        bundleId="roundup:machinery-oscars-best-picture"
        storyKey="roundup:machinery-oscars-best-picture"
        items={[sampleItem]}
        contract={{
          title: "The Odyssey leads Best Picture, with 7 films at 75% or better to be nominated",
          kicker: "Oscars",
          rows: [{ market_id: 901, label: "The Odyssey", probability: 0.48 }],
          footer: "8 markets",
          paired_metric_set: {
            set_id: "oscars-2027-best-picture",
            title: "The Odyssey leads Best Picture, with 7 films at 75% or better to be nominated",
            entries: [{ subject: "The Odyssey", stage_1_probability: 0.99, stage_2_probability: 0.48 }],
          },
        } as never}
        collectionRef={{
          slug: "machinery-oscars-best-picture",
          name: "Oscars Best Picture",
          revision: 1,
          collection_count: 8,
        }}
      />,
    );
    expect(mockBars[0].shareText).toBe("Oscars Best Picture on Bain Luck.");
  });

  it("ThemeBundleCard with admitted collectionRef shares /collections/<slug> using theme fallback", () => {
    renderToStaticMarkup(
      <ThemeBundleCard
        items={[sampleItem]}
        title="Oscars 2027"
        sharedQuestion="Who wins at the Oscars?"
        storyKey="story:oscars_2027"
        bundleId="bundle:oscars_2027"
        collectionRef={{
          slug: "oscars-2027",
          name: "Oscars 2027",
          revision: 2,
          collection_count: 12,
        }}
      />,
    );

    expect(mockBars.length).toBe(1);
    const url = new URL(mockBars[0].shareUrl);
    expect(url.pathname).toBe("/collections/oscars-2027");
    expect(url.searchParams.get("content_type")).toBe("collection");
    expect(url.searchParams.get("item_id")).toBe("oscars-2027");
    expect(mockBars[0].shareText).toBe("Oscars 2027 on Bain Luck.");
  });
});

describe("Decision 656: A & Fable CHANGES — game draw, rounding edges, market Yes, and sentence table", () => {
  it("quotes three-way soccer game in exact headline row order with lowercase draw", () => {
    const model = resolveEventPageHeadline199(
      makeHeadlineInput({
        event: {
          id: 15353047,
          sport: "soccer_spain_la_liga",
          home_team: "Real Racing Club de Santander",
          away_team: "Deportivo La Coruña",
          current_odds: {
            home_probability: 0.42,
            away_probability: 0.32,
            home_rendered_percent: 42,
            away_rendered_percent: 32,
            draw_probability: 0.26,
            draw_rendered_percent: 26,
          } as EventDetailResponse["current_odds"],
        },
        gameMarkets: {
          event_id: 15353047,
          game_question_matrix: {
            home_draw_away: {
              home_probability: 0.42,
              draw_probability: 0.26,
              away_probability: 0.32,
            },
          },
          other: [],
        } as never,
      }),
    );

    const sentence = buildEventPageShareSentence(model, {
      awayLabel: "Deportivo La Coruña",
      homeLabel: "Santander",
      isFinished: false,
    });

    expect(model.rows.map((r) => `${r.shortName}:${r.cells[r.cells.length - 1]}`)).toEqual([
      "Santander:42%",
      "Deportivo La Coruña:32%",
      "Draw:26%",
    ]);
    expect(sentence).toBe("Santander 42% chance, Deportivo La Coruña 32%, draw 26%.");
  });

  it("matches headline rounding on a .5 edge (#14707 class — headline 53/47 stays 53/47 in share sentence)", () => {
    const model = resolveEventPageHeadline199(
      makeHeadlineInput({
        event: {
          id: 9001,
          sport: "basketball_nba",
          home_team: "Boston Celtics",
          away_team: "New York Knicks",
          current_odds: {
            home_probability: 0.525,
            away_probability: 0.475,
            home_rendered_percent: 53,
            away_rendered_percent: 47,
          } as EventDetailResponse["current_odds"],
        },
      }),
    );

    const sentence = buildEventPageShareSentence(model, {
      awayLabel: "Knicks",
      homeLabel: "Celtics",
      isFinished: false,
    });

    expect(sentence).toBe("Knicks 47% chance, Celtics 53%.");
  });

  it("clamps open game 100% and 0% edges to >99% and <1% (never 100% or 0%)", () => {
    const model = resolveEventPageHeadline199(
      makeHeadlineInput({
        event: {
          id: 9002,
          sport: "basketball_nba",
          home_team: "Boston Celtics",
          away_team: "New York Knicks",
          current_odds: {
            home_probability: 1,
            away_probability: 0,
            home_rendered_percent: 100,
            away_rendered_percent: 0,
          } as EventDetailResponse["current_odds"],
        },
      }),
    );

    const pageSentence = buildEventPageShareSentence(model, {
      awayLabel: "Knicks",
      homeLabel: "Celtics",
      isFinished: false,
    });
    const helperSentence = buildGameShareSentence({
      awayLabel: "Knicks",
      homeLabel: "Celtics",
      awayPct: 0,
      homePct: 100,
    });

    for (const sentence of [pageSentence, helperSentence]) {
      expect(sentence).toContain("<1%");
      expect(sentence).toContain(">99%");
      expect(sentence).not.toMatch(/\b100%\b|\b0%\b/);
    }
  });

  it("always quotes the Yes side of a binary Yes/No market (even when No leads at 63%)", () => {
    const outcomes = [
      { id: 1, name: "No", probability: 0.63 },
      { id: 2, name: "Yes", probability: 0.37 },
    ];
    const pick = pickMarketShareOutcome(outcomes, outcomes[0]);
    expect(pick.isBinaryYesNo).toBe(true);
    expect(pick.outcome?.name).toBe("Yes");

    const sentence = buildMarketShareSentence({
      name: "Will Example Co IPO next year?",
      leaderName: pick.outcome?.name,
      percent: "37%",
      isBinaryYesNo: pick.isBinaryYesNo,
    });
    expect(sentence).toBe("Will Example Co IPO next year? 37% chance.");
    expect(sentence).not.toContain("chance of No");
  });

  it("formats every remaining Decision 656: A shape with colon for non-question titles and zero Follow/Track/—", () => {
    const samples = [
      buildMarketShareSentence({
        name: "Who wins the NBA Finals?",
        leaderName: "Boston Celtics",
        percent: "74%",
      }),
      buildMarketShareSentence({
        name: "NBA Champion",
        resolved: true,
        winner: "Boston Celtics",
      }),
      buildLadderShareText("Microsoft closes above ___?", "$490", 0.74, 5, "threshold"),
      buildBundleShareText(
        "Oscars Best Picture",
        [{ name: "Oscar Winner: Best Picture", leaderLabel: "The Odyssey", percent: "48%" }],
        8,
        undefined,
        { isSingleComparison: true },
      ),
      buildMarketShareSentence({
        name: "Hero World Challenge",
        leaderName: "Scottie Scheffler",
        percent: "53%",
      }),
      buildMarketShareSentence({
        name: "Tour de France",
        resolved: true,
        winner: "Tadej Pogačar",
      }),
      buildGameShareSentence({
        awayLabel: "Knicks",
        homeLabel: "Celtics",
        isFinished: true,
        winnerName: "Celtics",
      }),
      buildGameShareSentence({
        awayLabel: "Deportivo La Coruña",
        homeLabel: "Santander",
      }),
    ];

    expect(samples).toEqual([
      "Who wins the NBA Finals? Boston Celtics, 74% chance.",
      "NBA Champion: Boston Celtics won.",
      "Microsoft closes above ___? $490, 74% chance.",
      "Oscars Best Picture: The Odyssey, 48% chance.",
      "Hero World Challenge: Scottie Scheffler, 53% chance.",
      "Tour de France: Tadej Pogačar won.",
      "Knicks at Celtics: Celtics won.",
      "Deportivo La Coruña vs Santander on Bain Luck.",
    ]);

    for (const s of samples) {
      expect(s).not.toContain("—");
      expect(s).not.toContain("?.");
      expect(s).not.toMatch(/\b(Follow|Track)\b/);
    }
  });
});

describe("Fable 3:54 AM PT CHANGES (#14800)", () => {
  it("1(c) theme and mixed sets send the fallback (never a member row's Yes/No chance)", () => {
    const aiHubSentence = buildCollectionPageShareSentence({
      title: "AI",
      isTheme: true,
      isPairedComparison: false,
      members: [{ name: "Will Kimi IPO next year?", leaderLabel: "Yes", percent: "37%" }],
      totalMarkets: 50,
    });
    expect(aiHubSentence.sentence).toBe("AI on Bain Luck.");
    expect(aiHubSentence.sentence).not.toContain("37%");

    const aiCardSentence = buildBundleShareText(
      "AI",
      [{ name: "Will Kimi IPO next year?", leaderLabel: "Yes", percent: "37%" }],
      50,
    );
    expect(aiCardSentence).toBe("AI on Bain Luck.");

    const mixedSetSentence = buildBundleShareText(
      "By year end",
      [
        { name: "Next Claude Opus (5.6+) released", leaderLabel: "Yes", percent: "89%" },
        { name: "Trump meets with Putin", leaderLabel: "Yes", percent: "83%" },
      ],
      6,
    );
    expect(mixedSetSentence).toBe("By year end on Bain Luck.");
  });

  it("1(b) question-named sets quote their leader clamped as an open market", () => {
    const nhlQuestion = "Which team will make the 2026-27 NHL Playoffs?";
    const open = buildCollectionPageShareSentence({
      title: nhlQuestion,
      isTheme: false,
      isPairedComparison: false,
      members: [{ name: "Colorado Avalanche", leaderLabel: "Colorado Avalanche", percent: "92%" }],
      totalMarkets: 32,
    });
    expect(open.sentence).toBe(`${nhlQuestion} Colorado Avalanche, 92% chance.`);

    // Team rows backed by binary Yes/No markets quote the team name cleanly, clamped to >99% / <1%.
    const clampedTop = buildBundleShareText(
      nhlQuestion,
      [{ name: "Colorado Avalanche", leaderLabel: "Yes", percent: "100%" }],
      32,
    );
    expect(clampedTop).toBe(`${nhlQuestion} Colorado Avalanche, >99% chance.`);

    const clampedBottom = buildBundleShareText(
      nhlQuestion,
      [{ name: "San Jose Sharks", leaderLabel: "Yes", percent: "0%" }],
      32,
    );
    expect(clampedBottom).toBe(`${nhlQuestion} San Jose Sharks, <1% chance.`);
  });

  it("1(a) single-comparison sets use server short_name verbatim or parent-name fallback (no client re-casing)", () => {
    const withServerShortName = buildCollectionPageShareSentence({
      title: "The Odyssey leads Best Picture",
      shortName: "Oscars Best Picture",
      parentName: "Oscars 2027",
      isTheme: false,
      isPairedComparison: true,
      members: [{ name: "Oscar Winner: Best Picture", leaderLabel: "The Odyssey", percent: "48%" }],
      totalMarkets: 8,
    });
    expect(withServerShortName).toEqual({
      title: "Oscars Best Picture",
      sentence: "Oscars Best Picture: The Odyssey, 48% chance.",
    });

    // Until the server carries `short_name`, a paired comparison falls back cleanly to `parent.name`.
    const withoutServerShortName = buildCollectionPageShareSentence({
      title: "The Odyssey leads Best Picture",
      shortName: null,
      parentName: "Oscars 2027",
      isTheme: false,
      isPairedComparison: true,
      members: [{ name: "Oscar Winner: Best Picture", leaderLabel: "The Odyssey", percent: "48%" }],
      totalMarkets: 8,
    });
    expect(withoutServerShortName).toEqual({
      title: "Oscars 2027",
      sentence: "Oscars 2027 on Bain Luck.",
    });

    // Container parser reads `short_name` verbatim in server casing without client re-casing.
    const parsedHub = parseCollection(
      {
        state: "published",
        slug: "machinery-nfl-week-14",
        revision: 1,
        container: {
          id: 1,
          kind: "roundup",
          name: "Chiefs and Bills lead Week 14",
          short_name: "NFL · Week 14",
          slug: "machinery-nfl-week-14",
        },
        sections: [],
        member_count: 0,
        withheld_count: 0,
        withheld: [],
      },
      "machinery-nfl-week-14",
    );
    expect(parsedHub.shortName).toBe("NFL · Week 14");

    const hubSource = readFileSync(join(FRONTEND_ROOT, "components/collections/CollectionHub.tsx"), "utf8");
    expect(hubSource).not.toContain("shortCollectionShareTitle");
  });

  it("preserves all-capitals set names (AI, NFL, UFC 310) verbatim without lower/title re-casing", () => {
    expect(
      buildCollectionPageShareSentence({
        title: "AI",
        isTheme: true,
        isPairedComparison: false,
        members: [],
        totalMarkets: 50,
      }).sentence,
    ).toBe("AI on Bain Luck.");

    expect(
      buildCollectionPageShareSentence({
        title: "NFL",
        isTheme: false,
        isPairedComparison: false,
        members: [{ name: "Chiefs", leaderLabel: "Yes", percent: "60%" }],
        totalMarkets: 10,
      }).sentence,
    ).toBe("NFL on Bain Luck.");

    expect(
      buildCollectionPageShareSentence({
        title: "UFC 310 main card",
        shortName: "UFC 310",
        isTheme: false,
        isPairedComparison: false,
        members: [{ name: "Main Event", leaderLabel: "Pantoja", percent: "71%" }],
        totalMarkets: 5,
      }).sentence,
    ).toBe("UFC 310: Pantoja, 71% chance.");

    expect(
      buildCollectionPageShareSentence({
        title: "NFL · WEEK 14",
        shortName: "NFL · WEEK 14",
        isTheme: false,
        isPairedComparison: false,
        members: [{ name: "Top matchup", leaderLabel: "Chiefs", percent: "64%" }],
        totalMarkets: 4,
      }).sentence,
    ).toBe("NFL · WEEK 14: Chiefs, 64% chance.");
  });

  it("2. market page share uses rendered_percent on a rounding edge (#14707 parity)", () => {
    // Raw 0.484 rounds to 48%, while page hero `rendered_percent: 49` prints 49%.
    expect(resolveOpenMarketSharePercent(0.484, 49)).toBe("49%");
    // Boundary clamping still applies to open-market rendered_percent.
    expect(resolveOpenMarketSharePercent(0.996, 100)).toBe(">99%");
    expect(resolveOpenMarketSharePercent(0.002, 0)).toBe("<1%");
    // Unpriced / zero probability never leaks a stale rendered integer.
    expect(resolveOpenMarketSharePercent(0, 0)).toBeNull();
    expect(resolveOpenMarketSharePercent(null, 50)).toBeNull();

    const futuresSource = readFileSync(join(FRONTEND_ROOT, "app/futures/[id]/page.tsx"), "utf8");
    expect(futuresSource).toContain("renderedById.get(shareOutcome.id)?.current");
    expect(futuresSource).toContain("resolveOpenMarketSharePercent(shareOutcome.probability, shareRenderedPct)");
  });

  it("3. settled market with no winner name sends fallback (never 'settled.')", () => {
    const sentence = buildMarketShareSentence({
      name: "NBA Champion",
      resolved: true,
      winner: null,
    });
    expect(sentence).toBe("NBA Champion on Bain Luck.");
    expect(sentence.toLowerCase()).not.toContain("settled");
  });

  it("Call 159: question title with no number sends the question alone (not '…? on Bain Luck.')", () => {
    const unpricedQuestionMarket = buildMarketShareSentence({
      name: "Will Example Co IPO next year?",
      leaderName: "Yes",
      percent: null,
    });
    expect(unpricedQuestionMarket).toBe("Will Example Co IPO next year?");

    const settledQuestionNoWinner = buildMarketShareSentence({
      name: "Will Example Co IPO next year?",
      resolved: true,
      winner: null,
    });
    expect(settledQuestionNoWinner).toBe("Will Example Co IPO next year?");

    const unpricedQuestionSet = buildBundleShareText(
      "Which team will make the 2026-27 NHL Playoffs?",
      [{ name: "Colorado Avalanche", leaderLabel: "Colorado Avalanche", percent: null }],
      32,
    );
    expect(unpricedQuestionSet).toBe("Which team will make the 2026-27 NHL Playoffs?");

    const unpricedNonQuestion = buildMarketShareSentence({
      name: "NBA Champion",
      percent: null,
    });
    expect(unpricedNonQuestion).toBe("NBA Champion on Bain Luck.");
  });

  it("Job 3 (#14758): parses server short_name and row short_label into ruled share sentences", () => {
    const oscarsHub = parseCollection(
      {
        state: "published",
        slug: "roundup-oscars-best-picture",
        revision: 123,
        container: {
          slug: "roundup-oscars-best-picture",
          name: "Best Picture: who gets nominated, who wins",
          short_name: "Oscars Best Picture",
          kind: "roundup",
          category: "entertainment",
          status: "open",
        },
        sections: [
          {
            class: "title",
            title: "Best Picture",
            layout: "field",
            count: 1,
            members: [
              {
                type: "market",
                id: 9001,
                destination: {
                  kind: "market",
                  id: 9001,
                  web: "/futures/9001",
                  api: "/api/futures/9001",
                },
                card: {
                  id: 9001,
                  name: "Oscars Best Picture Winner",
                  status: "open",
                  top_outcomes: [
                    { name: "The Odyssey", probability: 0.48, rendered_percent: 48 },
                  ],
                },
              },
            ],
          },
        ],
      },
      "roundup-oscars-best-picture",
    );
    expect(oscarsHub.shortName).toBe("Oscars Best Picture");
    const oscarsShare = buildCollectionPageShareSentence({
      title: oscarsHub.title,
      shortName: oscarsHub.shortName,
      members: [
        {
          name: "Oscars Best Picture Winner",
          leaderLabel: "The Odyssey",
          percent: "48%",
        },
      ],
      totalMarkets: 1,
    });
    expect(oscarsShare.sentence).toBe("Oscars Best Picture: The Odyssey, 48% chance.");

    const nhlHub = parseCollection(
      {
        state: "published",
        slug: "nhl-playoffs-2026-27",
        revision: 456,
        container: {
          slug: "nhl-playoffs-2026-27",
          name: "Which team will make the 2026-27 NHL Playoffs?",
          kind: "roundup",
          category: "hockey",
          status: "open",
        },
        sections: [
          {
            class: "deadline_2027_04_20",
            title: "2026-27 season",
            layout: "field",
            count: 1,
            members: [
              {
                type: "market",
                id: 101,
                short_label: "Colorado Avalanche",
                destination: {
                  kind: "market",
                  id: 101,
                  web: "/futures/101",
                  api: "/api/futures/101",
                },
                card: {
                  id: 101,
                  name: "Will the Colorado Avalanche make the 2026-27 NHL Playoffs?",
                  short_label: "Colorado Avalanche",
                  status: "open",
                  top_outcomes: [
                    { name: "Yes", probability: 0.92, rendered_percent: 92 },
                    { name: "No", probability: 0.08, rendered_percent: 8 },
                  ],
                },
              },
            ],
          },
        ],
      },
      "nhl-playoffs-2026-27",
    );
    expect(nhlHub.shortName).toBeNull();
    const parsedShortLabel = nhlHub.sections[0]?.members[0]?.shortLabel;
    expect(parsedShortLabel).toBe("Colorado Avalanche");

    const nhlPageSentence = buildCollectionPageShareSentence({
      title: nhlHub.title,
      shortName: nhlHub.shortName,
      members: [
        {
          name: "Will the Colorado Avalanche make the 2026-27 NHL Playoffs?",
          shortLabel: parsedShortLabel ?? null,
          leaderLabel: "Yes",
          percent: "92%",
        },
      ],
      totalMarkets: 32,
    });
    expect(nhlPageSentence.sentence).toBe(
      "Which team will make the 2026-27 NHL Playoffs? Colorado Avalanche, 92% chance.",
    );

    const nhlCardSentence = buildBundleShareText(
      nhlHub.title ?? "",
      [
        {
          name: "Will the Colorado Avalanche make the 2026-27 NHL Playoffs?",
          shortLabel: "Colorado Avalanche",
          leaderLabel: "Yes",
          percent: "92%",
        },
      ],
      32,
    );
    expect(nhlCardSentence).toBe(
      "Which team will make the 2026-27 NHL Playoffs? Colorado Avalanche, 92% chance.",
    );
  });

  it("Call 162: settled binary Yes/No markets end Happened. or Did not happen., leaving named outcomes unchanged", () => {
    expect(
      buildMarketShareSentence({
        name: "Will Kimi (Moonshot AI) IPO by December 31, 2025?",
        resolved: true,
        winner: "No",
      }),
    ).toBe("Will Kimi (Moonshot AI) IPO by December 31, 2025? Did not happen.");

    expect(
      buildMarketShareSentence({
        name: "Will Example Co IPO next year?",
        resolved: true,
        winner: "Yes",
      }),
    ).toBe("Will Example Co IPO next year? Happened.");

    expect(
      buildMarketShareSentence({
        name: "NBA Champion",
        resolved: true,
        winner: "Boston Celtics",
      }),
    ).toBe("NBA Champion: Boston Celtics won.");
  });

  it("skips settled members and picks the highest-probability open member for set share sentences", () => {
    const settledMember = toBundleShareMemberFromFutures({
      id: 1,
      name: "Will New York Islanders make the playoffs?",
      short_label: "New York Islanders",
      status: "settled",
      settled_winner: "No",
      sport: null,
      sport_name: null,
      llm_sport_category: null,
      source: "kalshi",
      source_count: 1,
      market_tier: 1,
      resolution_date: null,
      top_outcomes: [
        { id: 1, name: "No", probability: 1.0, rendered_percent: 100 },
        { id: 2, name: "Yes", probability: 0.0, rendered_percent: 0 },
      ],
    } as unknown as FeedFuturesData & { settled_winner?: string });
    const trailingOpen = toBundleShareMemberFromFutures({
      id: 2,
      name: "Will Boston Bruins make the playoffs?",
      short_label: "Boston Bruins",
      status: "open",
      sport: null,
      sport_name: null,
      llm_sport_category: null,
      source: "kalshi",
      source_count: 1,
      market_tier: 1,
      resolution_date: null,
      top_outcomes: [
        { id: 3, name: "Yes", probability: 0.18, rendered_percent: 18 },
        { id: 4, name: "No", probability: 0.82, rendered_percent: 82 },
      ],
    } as unknown as FeedFuturesData);
    const leadingOpen = toBundleShareMemberFromFutures({
      id: 3,
      name: "Will Colorado Avalanche make the playoffs?",
      short_label: "Colorado Avalanche",
      status: "open",
      sport: null,
      sport_name: null,
      llm_sport_category: null,
      source: "kalshi",
      source_count: 1,
      market_tier: 1,
      resolution_date: null,
      top_outcomes: [
        { id: 5, name: "Yes", probability: 0.92, rendered_percent: 92 },
        { id: 6, name: "No", probability: 0.08, rendered_percent: 8 },
      ],
    } as unknown as FeedFuturesData);

    expect(settledMember.settled).toBe(true);
    expect(isFuturesDataSettled({ status: "open" })).toBe(false);
    expect(isFuturesDataSettled({ status: "settled" })).toBe(true);

    const setSentence = buildCollectionPageShareSentence({
      title: "Which team will make the 2026-27 NHL Playoffs?",
      members: [settledMember, trailingOpen, leadingOpen],
      totalMarkets: 3,
    });
    expect(setSentence.sentence).toBe(
      "Which team will make the 2026-27 NHL Playoffs? Colorado Avalanche, 92% chance.",
    );

    const allSettled = buildCollectionPageShareSentence({
      title: "Oscars Best Picture",
      shortName: "Oscars Best Picture",
      members: [settledMember],
      totalMarkets: 1,
    });
    expect(allSettled.sentence).toBe("Oscars Best Picture on Bain Luck.");

    mockBars.length = 0;
    renderToStaticMarkup(
      <BundleActionBar
        title="NHL Playoffs"
        sharedQuestion="Which team will make the 2026-27 NHL Playoffs?"
        storyKey="roundup:nhl-playoffs-2026-27"
        sharePath="/collections/nhl-playoffs-2026-27"
        shareContentType="collection"
        shareItemId="nhl-playoffs-2026-27"
        items={[
          {
            type: "futures",
            id: 1,
            data: {
              id: 1,
              name: "Settled team",
              short_label: "Settled Team",
              status: "resolved",
              top_outcomes: [{ id: 1, name: "Yes", probability: 0.99, rendered_percent: 99 }],
            },
          } as unknown as FeedItem,
          {
            type: "futures",
            id: 2,
            data: {
              id: 2,
              name: "Trailing team",
              short_label: "Boston Bruins",
              status: "open",
              top_outcomes: [{ id: 2, name: "Yes", probability: 0.18, rendered_percent: 18 }],
            },
          } as unknown as FeedItem,
          {
            type: "futures",
            id: 3,
            data: {
              id: 3,
              name: "Leading team",
              short_label: "Colorado Avalanche",
              status: "open",
              top_outcomes: [{ id: 3, name: "Yes", probability: 0.92, rendered_percent: 92 }],
            },
          } as unknown as FeedItem,
        ]}
      />,
    );
    expect(mockBars[0]?.shareText).toBe(
      "Which team will make the 2026-27 NHL Playoffs? Colorado Avalanche, 92% chance.",
    );
  });
});
