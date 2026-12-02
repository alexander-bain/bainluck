import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import FeedCard from "@/components/FeedCard";
import { NO_PROBABILITY_YET_250A, NO_RECENT_PROBABILITY_250A } from "@/lib/headlineModel199";
import type { FeedEventData, FeedItem } from "@/lib/types";

jest.mock("next/link", () => ({
  __esModule: true,
  default: ({ children, href, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

jest.mock("@/components/Analytics", () => ({
  useAnalyticsContext: () => ({ track: jest.fn() }),
}));

jest.mock("@/lib/gameCard183AFlag", () => ({
  isWebGameCard183AEnabled: () => false,
}));

const KICKOFF = "2025-11-29T18:00:00+00:00";

function stripText(html: string): string {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

function makeItem(over: Record<string, unknown>): FeedItem {
  return {
    type: "event",
    data: {
      id: 15342172,
      external_id: "feed-11344",
      sport: "soccer_germany_dfb_pokal",
      sport_name: "DFB-Pokal",
      home_team: "VfB Stuttgart",
      away_team: "Dynamo Dresden",
      commence_time: KICKOFF,
      status: "live",
      home_score: 1,
      away_score: 0,
      ...over,
    } as unknown as FeedEventData,
  } as FeedItem;
}

describe("#11344 FeedCard (/sports) three-way live soccer & settled draws", () => {
  it("live 3-way specimen 15342172 renders Home, Draw, and Away chances and 3-segment bar adding to 100", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15342172,
          status: "live",
          home_team: "VfB Stuttgart",
          away_team: "Dynamo Dresden",
          home_score: 1,
          away_score: 0,
          current_odds: {
            home_probability: 0.885,
            draw_probability: 0.082538,
            away_probability: 0.032462,
            home_rendered_percent: 89,
            draw_rendered_percent: 8,
            away_rendered_percent: 3,
          },
        })}
      />,
    );
    expect(html).toContain('data-testid="feed-card-draw-row"');
    expect(html).toContain('data-testid="feed-card-draw-prob"');
    expect(html).not.toContain('data-testid="feed-card-away-withheld"');
    const awayW = html.match(/width:(\d+)%[^>]*data-bar-segment="away"/);
    const drawW = html.match(/width:(\d+)%[^>]*data-bar-segment="draw"/);
    const homeW = html.match(/width:(\d+)%[^>]*data-bar-segment="home"/);
    expect(awayW?.[1]).toBe("3");
    expect(drawW?.[1]).toBe("8");
    expect(homeW?.[1]).toBe("89");
    expect(Number(awayW?.[1]) + Number(drawW?.[1]) + Number(homeW?.[1])).toBe(100);
    const txt = stripText(html);
    expect(txt).toContain("89%");
    expect(txt).toContain("8%");
    expect(txt).toContain("3%");
    expect(txt).toContain("Draw");
  });

  it("served three-way integers win over local rounding when they differ, and drive bar widths to 100", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15390001,
          status: "live",
          current_odds: {
            home_probability: 0.50,
            draw_probability: 0.25,
            away_probability: 0.25,
            home_rendered_percent: 51,
            draw_rendered_percent: 25,
            away_rendered_percent: 24,
          },
        })}
      />,
    );
    const txt = stripText(html);
    expect(txt).toContain("51%");
    expect(txt).toContain("25%");
    expect(txt).toContain("24%");
    const awayW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="away"/)?.[1]);
    const drawW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="draw"/)?.[1]);
    const homeW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="home"/)?.[1]);
    expect([awayW, drawW, homeW]).toEqual([24, 25, 51]);
    expect(awayW + drawW + homeW).toBe(100);
  });

  it("live 3-way specimen 15342171 falls back to atomic renderedThreeWayPercents summing to 100", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15342171,
          status: "live",
          home_team: "Holstein Kiel",
          away_team: "1. FC Köln",
          home_score: 2,
          away_score: 1,
          current_odds: {
            home_probability: 0.525,
            draw_probability: 0.256782,
            away_probability: 0.218218,
          },
        })}
      />,
    );
    const txt = stripText(html);
    expect(txt).toContain("52%");
    expect(txt).toContain("26%");
    expect(txt).toContain("22%");
    const awayW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="away"/)?.[1]);
    const drawW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="draw"/)?.[1]);
    const homeW = Number(html.match(/width:(\d+)%[^>]*data-bar-segment="home"/)?.[1]);
    expect([awayW, drawW, homeW]).toEqual([22, 26, 52]);
    expect(awayW + drawW + homeW).toBe(100);
  });

  it("refuses three-way layout when served three-way probabilities fall outside the sum band (0.5 / 0.4 / 0.4)", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15390002,
          status: "live",
          current_odds: {
            home_probability: 0.5,
            draw_probability: 0.4,
            away_probability: 0.4,
          },
        })}
      />,
    );
    expect(html).not.toContain('data-testid="feed-card-draw-row"');
    expect(html).not.toContain('data-testid="feed-card-draw-prob"');
    expect(html).not.toContain('data-bar-segment="draw"');
  });

  it("draw-withheld live and scheduled cards follow Ruling 250: A start-time rule on their own line without bare dash", () => {
    const liveHtml = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15330338,
          sport: "soccer_uefa_europa_league",
          home_team: "Wolverhampton Wanderers",
          away_team: "PSV Eindhoven",
          status: "live",
          current_odds: { home_probability: 0.61, away_probability: 0.39 },
        })}
      />,
    );
    expect(liveHtml).toContain('data-testid="feed-card-away-withheld"');
    expect(liveHtml).toContain('data-testid="feed-card-away-withheld-note"');
    expect(liveHtml).not.toContain('data-testid="feed-card-prob-unavailable"');
    const withheldSlot = liveHtml.match(/data-testid="feed-card-away-withheld"[^>]*>([\s\S]*?)<\/div>/)?.[1] ?? "";
    expect(withheldSlot).not.toContain("—");
    expect(stripText(liveHtml)).toContain(NO_RECENT_PROBABILITY_250A);
    expect(stripText(liveHtml).split(NO_RECENT_PROBABILITY_250A).length - 1).toBe(1);
    expect(stripText(liveHtml)).toContain("61%");

    // Scheduled game whose kickoff already passed -> "No recent probability"
    const pastStartScheduled = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15355124,
          status: "scheduled",
          commence_time: KICKOFF,
          home_score: null,
          away_score: null,
          current_odds: { home_probability: 0.72, away_probability: 0.28 },
        })}
      />,
    );
    expect(stripText(pastStartScheduled)).toContain(NO_RECENT_PROBABILITY_250A);

    // Scheduled game whose kickoff is in the future -> "No probability yet"
    const futureStartIso = new Date(Date.now() + 86_400_000).toISOString();
    const futureScheduled = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15355125,
          status: "scheduled",
          commence_time: futureStartIso,
          home_score: null,
          away_score: null,
          current_odds: { home_probability: 0.72, away_probability: 0.28 },
        })}
      />,
    );
    expect(stripText(futureScheduled)).toContain(NO_PROBABILITY_YET_250A);
  });

  it("wholly unpriced live and scheduled soccer cards follow Ruling 250: A on their own line below teams", () => {
    const liveBlank = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15333512,
          sport: "soccer_uefa_champs_league",
          home_team: "Wolverhampton Wanderers",
          away_team: "Barcelona",
          status: "live",
          current_odds: null,
        })}
      />,
    );
    expect(liveBlank).toContain('data-testid="feed-card-prob-unavailable"');
    expect(liveBlank).not.toContain('data-testid="feed-card-away-withheld-note"');
    expect(stripText(liveBlank)).toContain(NO_RECENT_PROBABILITY_250A);
    expect(stripText(liveBlank).split(NO_RECENT_PROBABILITY_250A).length - 1).toBe(1);

    const futureStartIso = new Date(Date.now() + 86_400_000).toISOString();
    const schedBlank = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15333176,
          status: "scheduled",
          commence_time: futureStartIso,
          home_score: null,
          away_score: null,
          current_odds: null,
        })}
      />,
    );
    expect(schedBlank).toContain('data-testid="feed-card-prob-unavailable"');
    expect(schedBlank).not.toContain('data-testid="feed-card-away-withheld-note"');
    expect(stripText(schedBlank)).toContain(NO_PROBABILITY_YET_250A);
    expect(stripText(schedBlank).split(NO_PROBABILITY_YET_250A).length - 1).toBe(1);
  });

  it("finished soccer cards print pregame Draw %, mark Draw bold on ties, and print neither Tie nor bare dash", () => {
    const drawFinal = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15330334,
          sport: "soccer_uefa_champs_league",
          home_team: "VfB Stuttgart",
          away_team: "Atlético Madrid",
          status: "completed",
          home_score: 1,
          away_score: 1,
          hero_probability_source: "settled",
          prematch_odds: {
            home_probability: 0.295,
            away_probability: 0.46,
            draw_probability: 0.245,
            home_rendered_percent: 30,
            away_rendered_percent: 46,
            source: "polymarket",
          },
        })}
      />,
    );
    expect(drawFinal).toContain('data-testid="feed-card-prematch-away"');
    expect(drawFinal).toContain('data-testid="feed-card-prematch-home"');
    expect(drawFinal).toContain('data-testid="feed-card-prematch-draw"');
    const drawTxt = stripText(drawFinal);
    expect(drawTxt).toContain("46%");
    expect(drawTxt).toContain("30%");
    expect(drawTxt).toContain("25%");
    expect(drawTxt).not.toContain("Tie");
    const drawScoreCol = drawFinal.match(/data-testid="feed-card-final-score"[^>]*>([\s\S]*?)<\/div>\s*<\/div>/)?.[0] ?? "";
    expect(drawScoreCol).not.toContain("Tie");
    expect(drawScoreCol).not.toContain("—");

    const winFinal = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15353402,
          sport: "soccer_denmark_superliga",
          home_team: "OB Odense BK",
          away_team: "FC Nordsjaelland",
          status: "completed",
          home_score: 2,
          away_score: 1,
          hero_probability_source: "settled",
          prematch_odds: {
            home_probability: 0.245,
            away_probability: 0.525,
            draw_probability: 0.225,
            home_rendered_percent: 25,
            away_rendered_percent: 53,
            source: "kalshi",
          },
        })}
      />,
    );
    expect(winFinal).toContain('data-testid="feed-card-prematch-draw"');
    const winTxt = stripText(winFinal);
    expect(winTxt).not.toContain("Tie");
    const winScoreCol = winFinal.match(/data-testid="feed-card-final-score"[\s\S]*$/)?.[0]?.split("feed-card-prematch-label")[0] ?? "";
    expect(winScoreCol).not.toContain("—");
  });

  it("two-way NBA control ignores a draw_probability field and stays strictly two-way", () => {
    const html = renderToStaticMarkup(
      <FeedCard
        item={makeItem({
          id: 15195693,
          sport: "basketball_nba",
          sport_name: "NBA",
          home_team: "Detroit Pistons",
          away_team: "Boston Celtics",
          status: "live",
          home_score: 88,
          away_score: 96,
          current_odds: {
            home_probability: 0.16,
            away_probability: 0.84,
            draw_probability: 0.05,
            home_rendered_percent: 16,
            away_rendered_percent: 84,
          },
        })}
      />,
    );
    expect(html).not.toContain('data-testid="feed-card-draw-row"');
    expect(html).not.toContain('data-testid="feed-card-draw-prob"');
    expect(html).not.toContain('data-bar-segment="draw"');
    expect(html).not.toContain('data-testid="feed-card-prob-unavailable"');
    expect(stripText(html)).toContain("84%");
    expect(stripText(html)).toContain("16%");
  });
});
