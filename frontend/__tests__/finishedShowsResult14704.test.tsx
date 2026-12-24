/**
 * #14704: something that is over never shows a last chance.
 *
 * Four places still did. The golf card kept the winner's last price, the four
 * players behind the winner and the side markets. `/sport/golf/<tour>` filed a
 * tournament with a winner under "Live Now", because it read the dates alone.
 * A round-up row whose market had settled went on printing its old number. And
 * the Sports card printed last chances beside the word "Resolved".
 *
 * Every block has the open twin beside it, which must keep its chances.
 */
import { readFileSync } from "fs";
import { join } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/navigation", () => ({
  __esModule: true,
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => "/sports",
}));
jest.mock("@/components/Analytics", () => ({ __esModule: true, useAnalyticsContext: () => ({ track: () => {} }) }));
jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

import FeedCard from "@/components/FeedCard";
import TournamentCard from "@/components/TournamentCard";
import { TournamentCard as DiscoverTournamentCard } from "@/components/discover/TournamentCard";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import type { LeagueMarket } from "@/lib/api";
import { buildRoundupCardModel } from "@/lib/discover/roundupCard";
import { dateLadder } from "@/lib/leagueCards";
import type {
  FeedRoundupContract,
  FeedRoundupRow,
  FeedTournamentData,
  FeedThemeCollectionRef,
  GolfTournament,
  SourceMark,
} from "@/lib/types";

const visible = (html: string) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const golfer = (name: string, probability: number) => ({ name, probability, rank: 1, movement_24h: 0.05 });

function open(extra: Partial<GolfTournament> = {}): GolfTournament {
  return {
    key: "pine_valley_open",
    slug: "pine-valley-open",
    name: "Pine Valley Open",
    is_major: false,
    market_ids: [1],
    golfers: [golfer("Avery Stone", 0.62), golfer("Blake Rivers", 0.21), golfer("Casey Moor", 0.09)],
    prop_markets: [{ name: "Playoff at the Pine Valley Open?", outcomes: [{ name: "Yes", probability: 0.24 }] }],
    ...extra,
  } as unknown as GolfTournament;
}

function cup(extra: Partial<GolfTournament> = {}): GolfTournament {
  return open({
    key: "presidents_cup",
    slug: "presidents-cup",
    name: "Presidents Cup",
    golfers: [golfer("Team USA", 0.98), golfer("Team International", 0.02)] as GolfTournament["golfers"],
    ...extra,
  });
}

describe("#14704: the golf card", () => {
  const text = (t: GolfTournament, props: { finished?: boolean; whatHit?: boolean } = {}) =>
    visible(renderToStaticMarkup(<TournamentCard tournament={t} {...props} />));

  test("a winner is named, and no chance is left on the card", () => {
    const t = text(open({ champion: "Blake Rivers" }));
    expect(t).toMatch(/Final/);
    expect(t).toMatch(/Blake Rivers Won Champion/);
    expect(t).not.toContain("%");
    // Neither the players behind the winner nor the side market stay.
    expect(t).not.toMatch(/Stone|Moor|Playoff/);
  });

  test.each([
    ["the page lists it as finished", open(), { finished: true }],
    ["the schedule says completed", open({ schedule_status: "completed" }), {}],
  ])("over with no winner yet (%s): it waits for the result", (_why, tournament, props) => {
    const t = text(tournament as GolfTournament, props as { finished?: boolean });
    expect(t).toContain("Final");
    expect(t).toContain("Awaiting the final result.");
    expect(t).not.toContain("%");
    // The price leader is not a result, so no player is named at all.
    expect(t).not.toMatch(/Stone|Rivers|Moor|Leader|Champion|Playoff/);
  });

  test("a finished cup crowns its side with no numbers", () => {
    const t = text(cup({ champion: "USA" }));
    expect(t).toMatch(/Team USA Won/);
    expect(t).toContain("Team International");
    expect(t).not.toContain("%");
    expect(t).not.toContain("Awaiting");
  });

  test("a finished cup with no winner yet waits too, and draws no bar", () => {
    const html = renderToStaticMarkup(<TournamentCard tournament={cup()} finished />);
    expect(visible(html)).toContain("Awaiting the final result.");
    expect(visible(html)).not.toContain("%");
    expect(html).not.toMatch(/style="width/);
  });

  test("control: an open tournament keeps its chances", () => {
    const t = text(open());
    expect(t).toMatch(/62\.0 % Avery Stone/);
    expect(t).toMatch(/Rivers 21\.0%/);
    expect(t).toMatch(/Playoff/);
    expect(t).not.toMatch(/Final|Won|Awaiting/);
    expect(text(cup())).toMatch(/98\.0 %/);
  });
});

describe("#14704: the Discover golf card", () => {
  const draw = (extra: Partial<FeedTournamentData>) =>
    visible(
      renderToStaticMarkup(
        <DiscoverTournamentCard
          data={{ ...open(), source_count: 1, ...extra } as unknown as FeedTournamentData}
          liked={false}
          setLiked={() => {}}
        />,
      ),
    );

  test("the served champion is the result, not the price leader", () => {
    const t = draw({ champion: "Blake Rivers" });
    expect(t).toContain("Blake Rivers Champion · Won");
    expect(t).not.toContain("Avery Stone");
  });

  test("control: no champion, no result", () => {
    const t = draw({});
    expect(t).toContain("Avery Stone");
    expect(t).not.toMatch(/Champion|Won|Final/);
  });
});

describe("#14704: a market on the Sports and My Stuff card", () => {
  const draw = (over: object) => {
    const rows = [
      ["Riverton", 0.97],
      ["Lakeside", 0.03],
    ].map(([name, probability], i) => ({ id: i + 1, name, probability, rank: i + 1, movement: null, rendered_percent: i ? 3 : 97 }));
    const data = {
      id: 7,
      name: "Harbour Cup Winner",
      llm_sport_category: "culture",
      source: "kalshi",
      source_count: 1,
      status: "open",
      resolution_date: null,
      top_outcomes: rows,
      ...over,
    };
    return visible(
      renderToStaticMarkup(<FeedCard item={{ type: "futures", score: 50, reason: "", headline: null, data } as never} />),
    );
  };

  test("over: Won and Lost, and no last chance", () => {
    const t = draw({ resolved: true, winner: "Riverton" });
    expect(t).toMatch(/Riverton Won Lakeside Lost/);
    expect(t).not.toContain("%");
  });

  test("a winner that is not among the rows marks nobody as lost", () => {
    expect(draw({ resolved: true, winner: "Somebody Else" })).not.toMatch(/Won|Lost/);
  });

  test("control: an open market keeps its chances", () => {
    expect(draw({})).toMatch(/Riverton 97% Lakeside 3%/);
  });
});

test("#14704: a league's date ladder says Won or Lost on the dates that are answered", () => {
  const row = (id: number, name: string, probability: number, answer?: boolean) => ({
    id,
    name,
    probability,
    ...(answer === undefined ? {} : { settled: true, is_winner: answer }),
  });
  const ladder = dateLadder({
    top_outcomes: [
      row(1, "Before Jan 1, 2019", 0.31, false),
      row(2, "Before Jun 1, 2019", 0.74, true),
      row(3, "Before Jan 1, 2020", 0.8),
    ],
  } as unknown as LeagueMarket);
  // An answered date prints 100% or 0%, never the chance it last traded at.
  expect(ladder?.rungs.map((rung) => [rung.verdict, rung.probability])).toEqual([["lost", 0], ["won", 1], [null, 0.8]]);
});

describe("#14704: which list a tournament is under", () => {
  const page = readFileSync(join(process.cwd(), "app/sport/[sport]/[league]/page.tsx"), "utf8");

  test("the tour page asks the same deciders as the card", () => {
    const body = page.slice(page.indexOf("function tournamentStatus"));
    const fn = body.slice(0, body.indexOf("\n}\n"));
    expect(fn).toMatch(/isTournamentDecided\(t\)[\s\S]*return "completed"/);
    expect(fn.indexOf("isTournamentDecided")).toBeLessThan(fn.indexOf("isTournamentLive"));
    expect(fn).not.toContain('now <= new Date');
    expect(page).toMatch(/import \{ isTournamentDecided, isTournamentLive \} from "@\/lib\/tournamentLive"/);
  });

  test("its finished list draws finished cards, and never offers old odds", () => {
    const list = page.slice(page.indexOf("Recently Completed</h2>"));
    expect(list.slice(0, list.indexOf("</section>"))).toMatch(/<TournamentCard[\s\S]*finished/);
    expect(page).not.toContain("Showing pre-tournament odds");
  });
});

describe("#14704: the old golf tournament page", () => {
  const { pathToRegexp } = require("next/dist/compiled/path-to-regexp");
  const config = readFileSync(join(process.cwd(), "next.config.mjs"), "utf8");
  const source = config.match(/source: "(\/sport\/golf\/:tour\/:slug[^"]*)",\s*destination: "\/event\/golf\/:slug",\s*permanent: true/)?.[1];
  const matches = (path: string) => pathToRegexp(source).test(path);

  test("opens the tournament's one page, which prints the result", () => {
    expect(source).toBeDefined();
    expect(matches("/sport/golf/pga/pine-valley-open")).toBe(true);
    expect(matches("/sport/golf/dpworld/harbour-classic")).toBe(true);
  });

  test("control: the tour page, its share picture and other sports stay where they are", () => {
    expect(matches("/sport/golf/pga")).toBe(false);
    expect(matches("/sport/golf/pga/opengraph-image")).toBe(false);
    expect(matches("/sport/golf/pga/opengraph-image-1a2b3c")).toBe(false);
    expect(matches("/sport/tennis/atp/pine-valley-open")).toBe(false);
  });
});

describe("#14704: a settled round-up row", () => {
  const mark = (result: string): SourceMark => ({
    state: "settled",
    sources: [],
    settled: { source: "Kalshi", result, at: null },
  });
  const row = (n: number, label: string, extra: Partial<FeedRoundupRow> = {}): FeedRoundupRow =>
    ({ market_id: n, label, probability: 0.5 - n / 100, rendered_percent: 50 - n, ...extra }) as FeedRoundupRow;
  const contract = (rows: FeedRoundupRow[], extra: Partial<FeedRoundupContract> = {}): FeedRoundupContract => ({
    kicker: "SNOW · THIS MONTH",
    footer: "Each city is its own market.",
    rows,
    ...extra,
  });
  const three = (first: Partial<FeedRoundupRow>) => [
    row(1, "Riverton", { probability: 0.97, rendered_percent: 97, ...first }),
    row(2, "Lakeside"),
    row(3, "Hillview"),
  ];
  const collectionRef = { slug: "snow", name: "Snow", revision: 1, collection_count: 3 } as FeedThemeCollectionRef;
  const card = (c: FeedRoundupContract) =>
    renderToStaticMarkup(
      <RoundupCard title="Will it snow?" contract={c} collectionRef={collectionRef} items={[]} bundleId="snow" previewOnly nowMs={0} />,
    );

  test.each([
    ["Yes", "positive"],
    ["Did not happen", "negative"],
    ["Riverton", "neutral"],
  ])("%s prints as the result, in the %s ink", (result, tone) => {
    const { model } = buildRoundupCardModel("Will it snow?", contract(three({ source_mark: mark(result) })), 0);
    expect(model!.rows[0]).toMatchObject({ label: "Riverton", settled: { result, tone }, fill: 0, rowMark: false });
    expect(model!.rows[1].settled).toBeNull();
  });

  test("a settlement with no words says Settled, never the last chance", () => {
    const html = card(contract(three({ source_mark: mark(" ") })));
    expect(visible(html)).toContain("Settled");
    expect(html).not.toContain("97");
  });

  test.each([["rows", {}], ["strip", { presentation: "strip" }]])(
    "drawn as %s: the result replaces the number, the bar and the spoken chance",
    (_shape, extra) => {
      const html = card(contract(three({ source_mark: mark("Yes") }), extra as Partial<FeedRoundupContract>));
      expect(visible(html)).toContain("Yes");
      expect(html).not.toContain("97");
      expect(html).toMatch(/aria-label="[^"]*Riverton, Yes;/);
      // The two rows still open keep their numbers and their bars.
      expect(html.match(/data-testid="roundup-row-bar"/g)).toHaveLength(2);
      expect(html).toMatch(/aria-label="[^"]*Lakeside, 48%/);
    },
  );

  test("a second bar goes with the first", () => {
    const { model } = buildRoundupCardModel(
      "Best song",
      contract(three({ source_mark: mark("Won"), secondary_probability: 0.9 })),
      0,
    );
    expect(model!.rows[0].secondary).toBeNull();
  });

  test("a finished row does not make the open rows look old", () => {
    const old = "2020-01-01T00:00:00Z";
    const now = Date.parse("2020-01-05T00:00:00Z");
    const fresh = "2020-01-04T23:59:00Z";
    const rows = [
      row(1, "Riverton", { source_mark: mark("Yes"), observed_at: old }),
      row(2, "Lakeside", { observed_at: fresh }),
      row(3, "Hillview", { observed_at: fresh }),
    ];
    const fine = buildRoundupCardModel("Will it snow?", contract(rows), now).model!;
    expect(fine.cardMarkObservedAt).toBeNull();
    expect(fine.rows.map((r) => r.rowMark)).toEqual([false, false, false]);
  });

  test("control: near-certain is not settled", () => {
    const html = card(contract(three({ probability: 0.999, rendered_percent: 100 })));
    expect(html).toMatch(/aria-label="[^"]*Riverton, over 99%/);
    expect(html).not.toContain("roundup-row-result");
  });
});
