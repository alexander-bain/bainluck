import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/link", () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const R = require("react");
  return {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) =>
      R.createElement("a", { href, ...rest }, children),
  };
});
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, prefetch: () => {} }),
}));
jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: () => {} }),
}));
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));

import CollectionHub from "@/components/collections/CollectionHub";
import { MachineryDiscoverCard } from "@/components/collections/MachinerySectionRenderer";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { feedItemHasRenderableContent } from "@/components/discover/utils";
import {
  forgetAcceptedCollections,
  parseCollection,
  settleCollectionPage,
} from "@/lib/collections";

const SAMPLE_LEADERS = [
  {
    player_key: "mara-quill",
    name: "Mara Quill",
    team: "Port City 88ers",
    headshot_url: null,
    event_id: 101,
    commence_time: "2025-12-13T18:00:00Z",
    probability: 0.4312,
    rendered_percent: 43,
    rank: 1,
    tied: true,
  },
  {
    player_key: "iona-vale",
    name: "Iona Vale",
    team: "Cedar Bay Owls",
    headshot_url: null,
    event_id: 102,
    commence_time: "2025-12-13T21:00:00Z",
    probability: 0.4349,
    rendered_percent: 43,
    rank: 1,
    tied: true,
  },
  {
    player_key: "kit-arden",
    name: "Kit Arden",
    team: "Willow Harbor Bells",
    headshot_url: null,
    event_id: 103,
    commence_time: "2025-12-14T01:00:00Z",
    probability: 0.28,
    rendered_percent: 28,
    rank: 3,
    tied: false,
  },
  {
    player_key: "devon-cole",
    name: "Devon Cole",
    team: "Basin Stags",
    headshot_url: null,
    event_id: 104,
    commence_time: "2025-12-14T01:25:00Z",
    probability: 0.22,
    rendered_percent: 22,
    rank: 4,
    tied: false,
  },
  {
    player_key: "theo-moss",
    name: "Theo Moss",
    team: "North Shore Gulls",
    headshot_url: null,
    event_id: 105,
    commence_time: "2025-12-15T01:15:00Z",
    probability: 0.17,
    rendered_percent: 17,
    rank: 5,
    tied: false,
  },
];

function makeSampleGame(id: number, homeTeam: string, awayTeam: string) {
  return {
    type: "event",
    id,
    question_ids: [],
    destination: {
      kind: "event",
      id,
      web: `/events/${id}`,
      api: `/api/events/${id}`,
    },
    card: {
      id,
      external_id: `fixture:${id}`,
      sport: "americanfootball_nfl",
      sport_name: "NFL",
      home_team: homeTeam,
      away_team: awayTeam,
      commence_time: "2025-12-13T18:00:00Z",
      status: "scheduled",
      home_score: null,
      away_score: null,
      current_odds: { home_probability: 0.58, away_probability: 0.42 },
      home_team_data: { primary_color: "#0F766E" },
      away_team_data: { primary_color: "#1D4ED8" },
    },
  };
}

function makeWeekPayload(options?: {
  includeLeaderSection?: boolean;
  weekLeaders?: Record<string, unknown> | null;
}) {
  const includeLeaderSection = options?.includeLeaderSection ?? true;
  const sections: Record<string, unknown>[] = [
    {
      class: "match_winner",
      count: 1,
      members: [makeSampleGame(101, "Port City 88ers", "Cedar Bay Owls")],
    },
  ];
  if (includeLeaderSection) {
    sections.push({
      class: "week_passing_touchdowns",
      title: "3 or more touchdown passes",
      layout: "leader_bars",
      count: SAMPLE_LEADERS.length,
      members: [],
      visual_block: {
        form_id: "leader_bars",
        item_noun: "players",
        initial_visible_limit: 5,
        items: SAMPLE_LEADERS,
      },
    });
  }
  return {
    state: "published",
    slug: "nfl-2025-week-14",
    revision: 12,
    edition: {
      kind: "nfl_week",
      league: "nfl",
      season: 2025,
      stage: "Regular Season",
      week: 14,
    },
    container: {
      id: 914,
      name: "NFL Week 14",
      slug: "nfl-2025-week-14",
    },
    children: [],
    sections,
    member_count: 1,
    withheld: [],
    withheld_count: 0,
    ...(options?.weekLeaders !== undefined && options.weekLeaders !== null
      ? { week_leaders: options.weekLeaders }
      : {}),
  };
}

describe("#15398 Slice 1 — NFL week leader_bars container & Discover card", () => {
  const origFlag = process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;

  beforeEach(() => {
    forgetAcceptedCollections();
  });

  afterEach(() => {
    if (origFlag === undefined) {
      delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
    } else {
      process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = origFlag;
    }
  });

  it("parses leader_bars sections on an NFL week hub with empty members without marking partial", () => {
    const parsed = parseCollection(
      makeWeekPayload({
        weekLeaders: {
          status: "partial",
          game_count: 6,
          evaluated_game_count: 5,
          unavailable_game_ids: [106],
          omitted: [
            {
              class: "week_rushing_yards",
              reason: "insufficient_game_coverage",
              qualifying_games: 2,
              qualifying_players: 4,
            },
          ],
        },
      }),
      "nfl-2025-week-14",
    );

    expect(parsed.note).toBeNull();
    expect(parsed.sections).toHaveLength(2);
    expect(parsed.sections[1].cls).toBe("week_passing_touchdowns");
    expect(parsed.sections[1].title).toBe("3 or more touchdown passes");
    expect(parsed.sections[1].visualBlock?.form_id).toBe("leader_bars");
    expect(parsed.sections[1].visualBlock?.items).toHaveLength(5);
    expect(parsed.weekLeaders?.status).toBe("partial");
    expect(parsed.weekLeaders?.omitted[0].class).toBe("week_rushing_yards");
  });

  it("accepts absent week_leaders and unavailable snapshots cleanly", () => {
    const absent = parseCollection(makeWeekPayload(), "nfl-2025-week-14");
    expect(absent.note).toBeNull();
    expect(absent.weekLeaders).toBeUndefined();
    expect(absent.sections).toHaveLength(2);

    const unavailable = parseCollection(
      makeWeekPayload({
        includeLeaderSection: false,
        weekLeaders: {
          status: "unavailable",
          game_count: 6,
          evaluated_game_count: null,
          unavailable_game_ids: [],
          omitted: [
            {
              class: "week_passing_touchdowns",
              reason: "snapshot_unavailable",
              qualifying_games: null,
              qualifying_players: null,
            },
          ],
        },
      }),
      "nfl-2025-week-14",
    );
    expect(unavailable.note).toBeNull();
    expect(unavailable.sections).toHaveLength(1);
    expect(unavailable.weekLeaders?.status).toBe("unavailable");
  });

  it("renders games and up to 5 leader_bars rows in order with ties and game links on CollectionHub", () => {
    delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
    const hub = parseCollection(makeWeekPayload(), "nfl-2025-week-14");
    const html = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={hub} />);

    expect(html).toContain("3 or more touchdown passes");
    expect(html).toContain('data-machinery-form="leader_bars"');
    expect(html).toContain("Port City 88ers");
    expect(html).toContain("Mara Quill");
    expect(html).toContain("Iona Vale");
    expect(html).toContain("Theo Moss");
    expect(html).toContain("#1");
    expect(html).toContain("Tied");
    expect(html).not.toContain("T1");
    expect(html).toContain("#3");
    expect(html).toContain("#5");
    expect(html).toContain('href="/events/101"');
    expect(html).toContain('href="/events/105"');
    expect(html.indexOf("Mara Quill")).toBeLessThan(html.indexOf("Iona Vale"));
    expect(html.indexOf("Iona Vale")).toBeLessThan(html.indexOf("Kit Arden"));
    expect(html.indexOf("Kit Arden")).toBeLessThan(html.indexOf("Theo Moss"));
  });

  it("renders a 5-row leader_bars Discover card via MachineryDiscoverCard and RoundupCard even with slice1 flag unset", () => {
    delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;
    const card = {
      slug: "nfl-2025-week-14",
      form_id: "leader_bars",
      kicker: "NFL · WEEK 14 LEADERS",
      title: "Likeliest to throw 3 or more touchdown passes this week",
      subtitle: "Across scheduled Week 14 games.",
      footer: "",
      section_count: 1,
      item_count: 5,
      item_noun: "players",
      destination_href: "/containers/nfl-2025-week-14",
      rows: SAMPLE_LEADERS,
    };

    const cardHtml = renderToStaticMarkup(<MachineryDiscoverCard card={card} />);
    expect(cardHtml).toContain('data-machinery-card-form="leader_bars"');
    expect(cardHtml).toContain("Mara Quill");
    expect(cardHtml).toContain("Theo Moss");
    expect(cardHtml).toContain("#1");
    expect(cardHtml).toContain("Tied");
    expect(cardHtml).not.toContain("T1");
    expect(cardHtml).toContain("43%");
    expect(cardHtml).toContain("See all 5 players");
    expect(cardHtml).toContain('href="/containers/nfl-2025-week-14"');

    const roundupHtml = renderToStaticMarkup(
      <RoundupCard
        title={card.title}
        bundleId="kind-nfl-week-leaders-14"
        items={[]}
        collectionRef={{
          slug: "nfl-2025-week-14",
          name: "NFL Week 14",
          href: "/containers/nfl-2025-week-14",
          revision: 12,
          collection_count: 1,
        }}
        contract={{
          kicker: "NFL · WEEK 14 LEADERS",
          tag: null,
          subtitle: card.subtitle,
          rows: [],
          footer: "Week 14 leaders.",
          machinery_card: card,
        }}
      />,
    );
    expect(roundupHtml).toContain('data-machinery-card-form="leader_bars"');
    expect(roundupHtml).toContain("Mara Quill");
    expect(roundupHtml).toContain("Theo Moss");
    expect(
      feedItemHasRenderableContent({
        type: "bundle",
        data: {
          id: "kind-nfl-week-leaders-14",
          kind: "roundup",
          title: card.title,
          items: [],
          collection_ref: {
            slug: "nfl-2025-week-14",
            name: "NFL Week 14",
            href: "/containers/nfl-2025-week-14",
            revision: 12,
            collection_count: 1,
          },
          roundup: {
            kicker: "NFL · WEEK 14 LEADERS",
            tag: null,
            subtitle: card.subtitle,
            rows: [],
            footer: "Week 14 leaders.",
            machinery_card: card,
          },
        },
      } as unknown as import("@/lib/types").FeedItem),
    ).toBe(true);
  });

  it("preserves leader_bars sections when theme continuation settleCollectionPage merges a later page", () => {
    const first = parseCollection(
      {
        state: "published",
        slug: "oscars-2025",
        revision: 7,
        edition: { kind: "theme_edition", subject: "oscars", edition: 2025 },
        container: { id: 500, name: "Oscars 2025", slug: "oscars-2025" },
        counts: { shown_count: 2, inventory_complete: false },
        page: { next_cursor: "c1" },
        children: [],
        sections: [
          {
            class: "week_passing_touchdowns",
            title: "Leaders",
            layout: "leader_bars",
            count: 3,
            members: [],
            visual_block: {
              form_id: "leader_bars",
              item_noun: "players",
              initial_visible_limit: 5,
              items: SAMPLE_LEADERS.slice(0, 3),
            },
          },
          {
            class: "title",
            count: 1,
            members: [
              {
                type: "market",
                id: 9001,
                destination: { kind: "market", id: 9001, web: "/futures/9001", api: "/api/futures/9001" },
                card: {
                  id: 9001,
                  name: "Sample category A",
                  status: "open",
                  top_outcomes: [{ name: "Film One", probability: 0.5 }],
                },
              },
            ],
          },
        ],
        member_count: 1,
        withheld: [],
        withheld_count: 0,
      },
      "oscars-2025",
    );
    const second = parseCollection(
      {
        state: "published",
        slug: "oscars-2025",
        revision: 7,
        edition: { kind: "theme_edition", subject: "oscars", edition: 2025 },
        container: { id: 500, name: "Oscars 2025", slug: "oscars-2025" },
        counts: { shown_count: 2, inventory_complete: true },
        page: { next_cursor: null },
        children: [],
        sections: [
          {
            class: "title",
            count: 1,
            members: [
              {
                type: "market",
                id: 9002,
                destination: { kind: "market", id: 9002, web: "/futures/9002", api: "/api/futures/9002" },
                card: {
                  id: 9002,
                  name: "Sample category B",
                  status: "open",
                  top_outcomes: [{ name: "Film Two", probability: 0.4 }],
                },
              },
            ],
          },
        ],
        member_count: 1,
        withheld: [],
        withheld_count: 0,
      },
      "oscars-2025",
    );

    const combined = settleCollectionPage("oscars-2025", first, { revision: 7, cursor: "c1" }, second);
    expect(combined.sections[0].visualBlock?.form_id).toBe("leader_bars");
    expect(combined.sections[0].visualBlock?.items).toHaveLength(3);
  });

  it("draws a partial coverage line under leader_bars only when evaluated_game_count < game_count and the section is licensed", () => {
    delete process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;

    const partialHub = parseCollection(
      makeWeekPayload({
        weekLeaders: {
          status: "partial",
          game_count: 14,
          evaluated_game_count: 9,
          unavailable_game_ids: [106],
          omitted: [],
        },
      }),
      "nfl-2025-week-14",
    );
    const partialHtml = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={partialHub} />);
    expect(partialHtml).toContain('data-testid="week-leaders-partial-note"');
    expect(partialHtml).toContain("From 9 of 14 games");
    expect(partialHtml.indexOf('data-machinery-form="leader_bars"')).toBeLessThan(
      partialHtml.indexOf('data-testid="week-leaders-partial-note"'),
    );

    const completeHub = parseCollection(
      makeWeekPayload({
        weekLeaders: {
          status: "ready",
          game_count: 14,
          evaluated_game_count: 14,
          unavailable_game_ids: [],
          omitted: [],
        },
      }),
      "nfl-2025-week-14",
    );
    const completeHtml = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={completeHub} />);
    expect(completeHtml).not.toContain('data-testid="week-leaders-partial-note"');
    expect(completeHtml).not.toContain("From 14 of 14 games");

    const nullCountHub = parseCollection(
      makeWeekPayload({
        weekLeaders: {
          status: "partial",
          game_count: 14,
          evaluated_game_count: null,
          unavailable_game_ids: [106],
          omitted: [],
        },
      }),
      "nfl-2025-week-14",
    );
    const nullCountHtml = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={nullCountHub} />);
    expect(nullCountHtml).not.toContain('data-testid="week-leaders-partial-note"');

    const unlicensedHub = parseCollection(
      makeWeekPayload({
        includeLeaderSection: false,
        weekLeaders: {
          status: "partial",
          game_count: 14,
          evaluated_game_count: 9,
          unavailable_game_ids: [106],
          omitted: [],
        },
      }),
      "nfl-2025-week-14",
    );
    const unlicensedHtml = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={unlicensedHub} />);
    expect(unlicensedHtml).not.toContain('data-testid="week-leaders-partial-note"');
    expect(unlicensedHtml).not.toContain("From 9 of 14 games");

    const fourLeaderPayload = makeWeekPayload({
      includeLeaderSection: true,
      weekLeaders: {
        status: "partial",
        game_count: 14,
        evaluated_game_count: 9,
        unavailable_game_ids: [106],
        omitted: [],
      },
    });
    const baseLeaderSection = fourLeaderPayload.sections[1];
    fourLeaderPayload.sections = [
      fourLeaderPayload.sections[0],
      baseLeaderSection,
      { ...baseLeaderSection, class: "week_rushing_yards", title: "70 or more rushing yards" },
      { ...baseLeaderSection, class: "week_receiving_yards", title: "70 or more receiving yards" },
      { ...baseLeaderSection, class: "week_anytime_touchdowns", title: "Scores a touchdown" },
    ];
    const fourLeadersHub = parseCollection(fourLeaderPayload, "nfl-2025-week-14");
    const fourLeadersHtml = renderToStaticMarkup(<CollectionHub slug="nfl-2025-week-14" initialHub={fourLeadersHub} />);
    expect(fourLeadersHtml.match(/data-testid="week-leaders-partial-note"/g)).toHaveLength(1);
    expect(fourLeadersHtml.match(/From 9 of 14 games/g)).toHaveLength(1);
  });
});
