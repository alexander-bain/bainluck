import fs from "fs";
import path from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const mockEvolutionProps: Array<Record<string, unknown>> = [];
jest.mock("@/components/golf/GolfWinnerEvolutionChart", () => ({
  __esModule: true,
  EvolutionViewWithFallback: (props: Record<string, unknown>) => {
    mockEvolutionProps.push(props);
    return (
      <div
        data-testid="mock-evolution-fallback"
        data-market-ids={JSON.stringify(props.marketIds)}
        data-market-names={JSON.stringify(props.marketNames)}
      />
    );
  },
}));

import { GolfLiveLeaderboardView } from "@/components/golf/GolfLiveLeaderboard";
import { generateMetadata } from "@/app/golf/[slug]/layout";
import type { GolfGolfer, GolfTournamentDetailResponse } from "@/lib/types";

function makeGolfer(overrides: Partial<GolfGolfer> = {}): GolfGolfer {
  return {
    name: "Scottie Scheffler",
    probability: 0.34,
    rendered_percent: null,
    american_odds: 200,
    opening_probability: 0.22,
    movement_24h: 0.04,
    rank: 1,
    sources: { datagolf_model: 0.34 },
    top_5_prob: 62,
    top_10_prob: 78,
    top_20_prob: 90,
    make_cut_prob: 96,
    position: "1",
    total_score: -7,
    total_score_display: "-7",
    today_score: -4,
    today_score_display: "-4",
    thru: "15",
    current_round: 2,
    is_cut: false,
    movement_1h: 0.062,
    movement_1h_points: 6.2,
    finish_probabilities: {
      win: 0.34,
      top_5: 0.62,
      top_10: 0.78,
      top_20: 0.9,
      make_cut: 0.96,
    },
    headshot_url: "https://example.com/headshots/golf/scottie-scheffler.png",
    headshot_presentation: "portrait",
    headshot_monogram: null,
    ...overrides,
  };
}

function makePayload(
  overrides: Partial<GolfTournamentDetailResponse> = {},
): GolfTournamentDetailResponse {
  return {
    tournament: {
      name: "Masters Tournament",
      slug: "the-masters",
      key: "masters",
      is_major: true,
      is_womens: false,
      start_date: "2026-04-09T00:00:00+00:00",
      end_date: "2026-04-12T00:00:00+00:00",
      venue: "Augusta National Golf Club",
      location: "Augusta, GA",
      schedule_status: "in-progress",
      champion: null,
      commence_time: "2026-04-09T12:00:00+00:00",
      resolution_date: "2026-04-12T23:59:59+00:00",
      live_state: "in_play",
      current_round: 2,
      cut_line: {
        cut_line_score: 1,
        cut_line_display: "+1",
        cut_line_status: "projected",
        players_making_cut: 2,
        players_missed_cut: 1,
      },
      leaderboard_updated_at: "2026-04-10T20:00:00+00:00",
      play_status: null,
      delay_reason: null,
    },
    golfers: [
      makeGolfer(),
      makeGolfer({
        name: "Brian Harman",
        rank: 2,
        position: "T8",
        probability: 0.004, // active tiny probability -> must render "<1%", never "0%"
        total_score: 0,
        total_score_display: "E",
        today_score: 0,
        today_score_display: "E",
        thru: "12",
        is_cut: false,
        top_10_prob: null,
        make_cut_prob: null,
        finish_probabilities: {
          win: 0.004,
          top_10: null,
          make_cut: null,
        },
        movement_1h: -0.015,
        movement_1h_points: -1.5,
        headshot_url: null,
        headshot_presentation: "monogram",
      }),
      makeGolfer({
        name: "Unlisted Rookie",
        rank: 3,
        position: "T72",
        probability: 0,
        total_score: 3,
        total_score_display: "+3",
        today_score: 2,
        today_score_display: "+2",
        thru: "F",
        is_cut: true,
        top_10_prob: 0,
        make_cut_prob: 0,
        finish_probabilities: {
          win: 0,
          top_10: 0,
          make_cut: 0,
        },
        movement_1h: null,
        movement_1h_points: null,
        headshot_url: "https://images.pexels.com/photos/12345/stock.jpg", // stock photo must never render
        headshot_presentation: "portrait",
      }),
    ],
    markets: [{ type: "win", label: "Winner", market_ids: [101], market_names: ["Masters Tournament - Winner"] }],
    evolution_market_id: 101,
    biggest_movers: [],
    movers_1h: [
      { name: "Scottie Scheffler", probability: 0.34, win_prob: 34, movement_1h: 0.062, movement_1h_points: 6.2 },
      { name: "Brian Harman", probability: 0.004, win_prob: 0.4, movement_1h: -0.015, movement_1h_points: -1.5 },
    ],
    ...overrides,
  };
}

describe("GolfLiveLeaderboard (#16770)", () => {
  it("emits self-canonical metadata and route opengraph-image for /golf/[slug]", async () => {
    const meta = await generateMetadata({ params: Promise.resolve({ slug: "the-masters" }) });
    expect(meta.alternates?.canonical).toBe("/golf/the-masters");
    expect(meta.title).toContain("The Masters");
    const ogImages = meta.openGraph?.images;
    const ogFirst = Array.isArray(ogImages) ? ogImages[0] : ogImages;
    const ogUrl =
      typeof ogFirst === "string"
        ? ogFirst
        : ogFirst instanceof URL
          ? ogFirst.toString()
          : String(ogFirst?.url ?? "");
    expect(ogUrl).toContain("/golf/the-masters/opengraph-image");
    const twImages = meta.twitter?.images;
    const twUrl = Array.isArray(twImages) ? twImages[0] : twImages;
    expect(String(twUrl)).toContain("/golf/the-masters/opengraph-image");
  });

  it("renders pre-tournament state with null scoring, no cut divider, and no delay banner", () => {
    const payload = makePayload({
      tournament: {
        ...makePayload().tournament,
        schedule_status: "upcoming",
        live_state: "pre_tournament",
        current_round: null,
        cut_line: {
          cut_line_score: null,
          cut_line_display: null,
          cut_line_status: null,
          players_making_cut: null,
          players_missed_cut: null,
        },
      },
      golfers: [
        makeGolfer({
          position: null,
          total_score: null,
          total_score_display: null,
          today_score: null,
          today_score_display: null,
          thru: null,
          is_cut: null,
          movement_1h: null,
          top_10_prob: null,
          make_cut_prob: null,
          finish_probabilities: { win: 0.34, top_10: null, make_cut: null },
        }),
      ],
      movers_1h: [],
    });

    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView data={payload} slug="the-masters" showChart={false} />,
    );
    expect(html).toContain("Pre-Tournament");
    expect(html).not.toContain('data-testid="golf-cut-line-divider"');
    expect(html).not.toContain('data-testid="golf-delay-banner"');
    expect(html).toContain("—");
    expect(html).toContain("34%");
  });

  it("renders Round 2 projected cut-line divider, <1% formatting, explicit null dashes, and blocks stock photos", () => {
    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView data={makePayload()} slug="the-masters" showChart={false} />,
    );
    expect(html).toContain("Live · R2");
    expect(html).toContain('data-testid="golf-cut-line-divider"');
    expect(html).toContain("Projected cut: +1");
    expect(html).toContain('data-testid="golf-what-just-moved"');
    // Active 0.004 prints "<1%", never "0%".
    expect(html).toContain("&lt;1%");
    // Verified non-stock portrait renders; Pexels stock URL is rejected.
    expect(html).toContain("https://example.com/headshots/golf/scottie-scheffler.png");
    expect(html).not.toContain("pexels.com");
    // Explicit cut player sits after the cut divider in both mobile and desktop views.
    const desktopHtml = html.slice(html.indexOf('data-testid="golf-live-leaderboard-table"'));
    expect(desktopHtml.indexOf("Brian Harman")).toBeLessThan(desktopHtml.indexOf("golf-cut-line-divider"));
    expect(desktopHtml.indexOf("golf-cut-line-divider")).toBeLessThan(desktopHtml.indexOf("Unlisted Rookie"));
    // Official cut label switches when cut_line_status is "final".
    const finalCutHtml = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            cut_line: {
              cut_line_score: 0,
              cut_line_display: "E",
              cut_line_status: "final",
              players_making_cut: 2,
              players_missed_cut: 1,
            },
          },
        })}
        slug="the-masters"
        showChart={false}
      />,
    );
    expect(finalCutHtml).toContain("Official cut: E");
  });

  it("renders Round 4 tight finish with delayed banner and clears delay after resume", () => {
    const delayedHtml = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            live_state: "delayed",
            current_round: 4,
            play_status: "rain_delay",
            delay_reason: "Heavy rain and lightning",
            cut_line: {
              cut_line_score: 1,
              cut_line_display: "+1",
              cut_line_status: "final",
              players_making_cut: 2,
              players_missed_cut: 1,
            },
          },
        })}
        slug="the-masters"
        showChart={false}
      />,
    );
    expect(delayedHtml).toContain("Play Delayed · R4");
    expect(delayedHtml).toContain('data-testid="golf-delay-banner"');
    expect(delayedHtml).toContain("Heavy rain and lightning");
    // Cut-line divider is Rounds 1–2 only.
    expect(delayedHtml).not.toContain('data-testid="golf-cut-line-divider"');

    const resumedHtml = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            live_state: "in_play",
            current_round: 4,
            play_status: "in-play",
            delay_reason: null,
          },
        })}
        slug="the-masters"
        showChart={false}
      />,
    );
    expect(resumedHtml).toContain("Live · R4");
    expect(resumedHtml).not.toContain('data-testid="golf-delay-banner"');
    expect(resumedHtml).not.toContain("Heavy rain and lightning");
  });

  it("renders settled state with champion callout and suppresses delay banner and live today scores", () => {
    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            schedule_status: "completed",
            live_state: "settled",
            champion: "Scottie Scheffler",
            current_round: 4,
            delay_reason: null,
          },
          movers_1h: [],
        })}
        slug="the-masters"
        showChart={false}
      />,
    );
    expect(html).toContain("Final");
    expect(html).toContain('data-testid="golf-champion-callout"');
    expect(html).toContain("Scottie Scheffler");
    expect(html).not.toContain('data-testid="golf-delay-banner"');
    expect(html).not.toContain('data-testid="golf-what-just-moved"');
  });

  it("links directly from /categories/golf and Sports to /golf/[slug] and renders pts unit", () => {
    const golfPageSrc = fs.readFileSync(
      path.join(process.cwd(), "app/categories/golf/page.tsx"),
      "utf8",
    );
    const sportsPageSrc = fs.readFileSync(
      path.join(process.cwd(), "app/sports/page.tsx"),
      "utf8",
    );
    expect(golfPageSrc).toContain('href={`/golf/');
    expect(golfPageSrc).toContain("Live Leaderboard →");
    expect(sportsPageSrc).toContain('href={`/golf/');
    expect(sportsPageSrc).toContain("Live leaderboard →");

    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView data={makePayload()} slug="the-masters" showChart={false} />,
    );
    expect(html).toContain("6.2 pts");
    expect(html).toContain("1.5 pts");
  });

  it("uses probability rank only in pre_tournament and renders — for missing live/delayed position", () => {
    const golfers = [
      makeGolfer({ name: "Leader One", rank: 1, position: "1", total_score: -9, total_score_display: "-9" }),
      makeGolfer({ name: "Tied Two", rank: 2, position: "T2", total_score: -7, total_score_display: "-7" }),
      makeGolfer({ name: "Unknown Place", rank: 3, position: null, total_score: -4, total_score_display: "-4" }),
    ];

    for (const liveState of ["in_play", "delayed"] as const) {
      const html = renderToStaticMarkup(
        <GolfLiveLeaderboardView
          data={makePayload({
            tournament: {
              ...makePayload().tournament,
              live_state: liveState,
              current_round: 2,
              delay_reason: liveState === "delayed" ? "Rain" : null,
            },
            golfers,
          })}
          slug="the-masters"
          showChart={false}
        />,
      );
      // Both mobile row layout and desktop table must keep reported places (1, T2)
      // and show "—" instead of probability rank "3" for Unknown Place.
      const mobileUnknownIdx = html.indexOf("Unknown Place");
      const mobileSlice = html.slice(Math.max(0, mobileUnknownIdx - 420), mobileUnknownIdx);
      expect(mobileSlice).toContain(">—<");
      expect(mobileSlice).not.toContain(">3<");

      const desktopSlice = html.slice(html.indexOf('data-testid="golf-live-leaderboard-table"'));
      expect(desktopSlice).toContain(">1<");
      expect(desktopSlice).toContain(">T2<");
      const desktopUnknownRowStart = desktopSlice.lastIndexOf("<tr", desktopSlice.indexOf("Unknown Place"));
      const desktopUnknownPosCell = desktopSlice.slice(
        desktopUnknownRowStart,
        desktopSlice.indexOf("Unknown Place"),
      );
      expect(desktopUnknownPosCell).toContain(">—<");
      expect(desktopUnknownPosCell).not.toContain(">3<");
    }

    const preHtml = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            schedule_status: "upcoming",
            live_state: "pre_tournament",
            current_round: null,
          },
          golfers,
        })}
        slug="the-masters"
        showChart={false}
      />,
    );
    const preDesktop = preHtml.slice(preHtml.indexOf('data-testid="golf-live-leaderboard-table"'));
    const preUnknownRowStart = preDesktop.lastIndexOf("<tr", preDesktop.indexOf("Unknown Place"));
    const preUnknownPosCell = preDesktop.slice(
      preUnknownRowStart,
      preDesktop.indexOf("Unknown Place"),
    );
    expect(preUnknownPosCell).toContain(">3<");
  });

  it("renders — for omitted null win readings beside explicit 0%, and keeps projected-cut T71 active", () => {
    const golfers = [
      makeGolfer({
        name: "Omitted Leader",
        rank: null as unknown as number,
        position: "1",
        probability: null as unknown as number,
        win_prob: null,
        total_score: -6,
        total_score_display: "-6",
        thru: "10",
        is_cut: null,
        finish_probabilities: { win: null, top_10: null, make_cut: null },
        top_10_prob: null,
        make_cut_prob: null,
      }),
      makeGolfer({
        name: "Below Projected T71",
        rank: 2,
        position: "T71",
        probability: 0.004,
        win_prob: 0.4,
        total_score: 1,
        total_score_display: "+1",
        today_score: 1,
        today_score_display: "+1",
        thru: "7",
        is_cut: null,
      }),
      makeGolfer({
        name: "Confirmed Cut Zero",
        rank: 3,
        position: "CUT",
        probability: 0,
        win_prob: 0,
        total_score: 5,
        total_score_display: "+5",
        today_score: 3,
        today_score_display: "+3",
        thru: "F",
        is_cut: true,
        finish_probabilities: { win: 0, top_10: 0, make_cut: 0 },
        top_10_prob: 0,
        make_cut_prob: 0,
      }),
    ];

    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            live_state: "delayed",
            current_round: 2,
            delay_reason: "Thunderstorms",
            cut_line: {
              cut_line_score: 0,
              cut_line_display: "E",
              cut_line_status: "projected",
              players_making_cut: 0,
              players_missed_cut: 1,
            },
          },
          golfers,
          movers_1h: [],
        })}
        slug="the-masters"
        showChart={false}
      />,
    );

    // Desktop assertions
    const desktop = html.slice(html.indexOf('data-testid="golf-live-leaderboard-table"'));
    const omittedStart = desktop.lastIndexOf("<tr", desktop.indexOf("Omitted Leader"));
    const omittedEnd = desktop.indexOf("</tr>", omittedStart);
    const omittedRow = desktop.slice(omittedStart, omittedEnd);
    expect(omittedRow).toContain(">—<");
    expect(omittedRow).not.toContain("0%");
    expect(omittedRow).toContain('data-cut="false"');

    const t71Start = desktop.lastIndexOf("<tr", desktop.indexOf("Below Projected T71"));
    const t71End = desktop.indexOf("</tr>", t71Start);
    const t71Row = desktop.slice(t71Start, t71End);
    expect(t71Row).toContain(">T71<");
    expect(t71Row).toContain('data-cut="false"');
    expect(t71Row).not.toContain("opacity-65");
    expect(desktop.indexOf("Below Projected T71")).toBeLessThan(
      desktop.indexOf("golf-cut-line-divider"),
    );

    const cutStart = desktop.lastIndexOf("<tr", desktop.indexOf("Confirmed Cut Zero"));
    const cutEnd = desktop.indexOf("</tr>", cutStart);
    const cutRow = desktop.slice(cutStart, cutEnd);
    expect(cutRow).toContain(">0%<");
    expect(cutRow).toContain('data-cut="true"');
    expect(desktop.indexOf("golf-cut-line-divider")).toBeLessThan(
      desktop.indexOf("Confirmed Cut Zero"),
    );

    // Mobile assertions: omitted leader renders "—" (never "0%" or "-") and T71 stays active
    const mobile = html.slice(0, html.indexOf('data-testid="golf-live-leaderboard-table"'));
    const mOmittedIdx = mobile.indexOf("Omitted Leader");
    const mOmittedSlice = mobile.slice(mOmittedIdx, mobile.indexOf("Below Projected T71"));
    expect(mOmittedSlice).toContain(">—<");
    expect(mOmittedSlice).not.toContain("0%");
    const mT71Idx = mobile.indexOf("Below Projected T71");
    const mT71Slice = mobile.slice(Math.max(0, mT71Idx - 420), mT71Idx);
    expect(mT71Slice).toContain(">T71<");
    expect(mT71Slice).toContain('data-cut="false"');
  });

  it.each(["Cam Harbor Jr.", "Cam Harbor III"])(
    "renders suffixed leader %s on a single row (2 -> 2 -> 2) across normal, delay, and resume in mobile and desktop",
    (leaderName) => {
      const states: Array<{
        liveState: "in_play" | "delayed";
        leaderProb: number | null;
        expectedWin: string;
        chaserProb: number;
      }> = [
        { liveState: "in_play", leaderProb: 0.65, expectedWin: "65%", chaserProb: 0.35 },
        { liveState: "delayed", leaderProb: null, expectedWin: "—", chaserProb: 0.85 },
        { liveState: "in_play", leaderProb: 0.4, expectedWin: "40%", chaserProb: 0.6 },
      ];

      for (const s of states) {
        const html = renderToStaticMarkup(
          <GolfLiveLeaderboardView
            data={makePayload({
              tournament: {
                ...makePayload().tournament,
                live_state: s.liveState,
                current_round: 2,
                delay_reason: s.liveState === "delayed" ? "Rain" : null,
              },
              golfers: [
                makeGolfer({
                  name: leaderName,
                  position: "1",
                  total_score: -7,
                  total_score_display: "-7",
                  probability: s.leaderProb as unknown as number,
                  win_prob: s.leaderProb != null ? s.leaderProb * 100 : null,
                  rank: s.leaderProb != null ? 1 : (null as unknown as number),
                  is_cut: null,
                }),
                makeGolfer({
                  name: "Rory McIlroy",
                  position: "2",
                  total_score: -6,
                  total_score_display: "-6",
                  probability: s.chaserProb,
                  win_prob: s.chaserProb * 100,
                  rank: 2,
                  is_cut: null,
                }),
              ],
            })}
            slug="the-masters"
            showChart={false}
          />,
        );

        const tableIdx = html.indexOf('data-testid="golf-live-leaderboard-table"');
        const mobile = html.slice(0, tableIdx);
        const desktop = html.slice(tableIdx);

        // Exactly 2 rows in both mobile and desktop layouts (never duplicated 3 -> 2 -> 3).
        expect((mobile.match(/data-cut=/g) ?? []).length).toBe(2);
        expect((desktop.match(/data-testid="golf-leaderboard-row"/g) ?? []).length).toBe(2);

        // Place, score, and win reading stay on the same row.
        const rowStart = desktop.lastIndexOf("<tr", desktop.indexOf(leaderName));
        const rowEnd = desktop.indexOf("</tr>", rowStart);
        const leaderRow = desktop.slice(rowStart, rowEnd);
        expect(leaderRow).toContain(">1<");
        expect(leaderRow).toContain(">-7<");
        expect(leaderRow).toContain(`>${s.expectedWin}<`);

        const mStart = mobile.lastIndexOf('data-cut=', mobile.indexOf(leaderName));
        const mEnd = mobile.indexOf("Rory McIlroy", mStart);
        const mRow = mobile.slice(mStart, mEnd);
        expect(mRow).toContain(">1<");
        expect(mRow).toContain(">-7<");
        expect(mRow).toContain(`>${s.expectedWin}<`);
      }
    },
  );

  it.each([
    ["[A, B]", [101, 202], ["Market A", "Market B"], 101],
    ["[B, A]", [202, 101], ["Market B", "Market A"], 202],
  ])(
    "passes both winner market IDs and paired names to chart fallback for server type='winner' (%s)",
    (_label, ids, names, evoId) => {
      mockEvolutionProps.length = 0;
      const html = renderToStaticMarkup(
        <GolfLiveLeaderboardView
          data={makePayload({
            evolution_market_id: evoId,
            markets: [
              {
                type: "winner",
                label: "Winner",
                market_ids: ids,
                market_names: names,
                outcome_count: 10,
                sources: ["datagolf"],
                is_winner_market: true,
              } as unknown as GolfTournamentDetailResponse["markets"][number],
            ],
          })}
          slug="the-masters"
          showChart={true}
        />,
      );
      expect(html).toContain('data-testid="mock-evolution-fallback"');
      expect(mockEvolutionProps).toHaveLength(1);
      expect(mockEvolutionProps[0].marketIds).toEqual(ids);
      expect(mockEvolutionProps[0].marketNames).toEqual(names);
    },
  );
});
