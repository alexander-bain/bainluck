import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { GolfLiveLeaderboardView } from "@/components/golf/GolfLiveLeaderboard";
import {
  selectCutSweat,
  selectExpectationSurprises,
  selectPreTournamentBoard,
} from "@/lib/golfFanStory";
import { rankGolfProps, selectTopGolfProps } from "@/lib/golfPropRanking";
import type {
  GolfGolfer,
  GolfRelatedFutureMarket,
  GolfTournamentDetailResponse,
} from "@/lib/types";

function makeGolfer(overrides: Partial<GolfGolfer> = {}): GolfGolfer {
  return {
    name: "Alpha Leader",
    probability: 0.34,
    rendered_percent: null,
    american_odds: 200,
    opening_probability: 0.2,
    movement_24h: 0.04,
    rank: 1,
    sources: { datagolf_model: 0.34 },
    pre_tournament_win_prob: 20.0,
    pre_tournament_rank: 1,
    vs_expectation_pts: 14.0,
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
    is_cut: null,
    movement_1h: 0.04,
    movement_1h_points: 4.0,
    finish_probabilities: { win: 0.34, top_5: 0.62, top_10: 0.78, top_20: 0.9, make_cut: 0.96 },
    headshot_url: null,
    headshot_presentation: "monogram",
    headshot_monogram: null,
    ...overrides,
  };
}

function makeProp(
  id: number,
  name: string,
  outcomes: GolfRelatedFutureMarket["outcomes"],
  source = "polymarket",
): GolfRelatedFutureMarket {
  return { market_id: id, market_name: name, source, outcomes };
}

function makePayload(
  overrides: Partial<GolfTournamentDetailResponse> = {},
): GolfTournamentDetailResponse {
  return {
    tournament: {
      name: "Harbor Classic",
      slug: "harbor-classic",
      key: "harbor_classic",
      is_major: false,
      is_womens: false,
      start_date: "2026-04-09T00:00:00+00:00",
      end_date: "2026-04-12T00:00:00+00:00",
      venue: "Harbor Links",
      location: "Monterey, CA",
      schedule_status: "in-progress",
      champion: null,
      commence_time: "2026-04-09T12:00:00+00:00",
      resolution_date: "2026-04-12T23:59:59+00:00",
      live_state: "in_play",
      current_round: 2,
      cut_line: {
        cut_line_score: 0,
        cut_line_display: "E",
        cut_line_status: "projected",
        players_making_cut: null,
        players_missed_cut: null,
      },
      leaderboard_updated_at: "2026-04-10T20:00:00+00:00",
      play_status: null,
      delay_reason: null,
      champion_recap: null,
    },
    golfers: [makeGolfer()],
    markets: [{ type: "win", label: "Winner", market_ids: [101], market_names: ["Harbor Classic - Winner"] }],
    related_futures: [],
    evolution_market_id: 101,
    biggest_movers: [],
    movers_1h: [],
    ...overrides,
  };
}

describe("Golf 2027 Wave 2 (#16771)", () => {
  it("ranks competitive phase-relevant props above foregone and unpriced markets", () => {
    const props: GolfRelatedFutureMarket[] = [
      makeProp(1, "Will there be a Hole in One?", [
        { name: "Yes", probability: 0.98, american_odds: null, probability_change_24h: 0.01 },
        { name: "No", probability: 0.02, american_odds: null, probability_change_24h: -0.01 },
      ]),
      makeProp(2, "Unpriced Round 4 Special", [
        { name: "Yes", probability: null, american_odds: null, probability_change_24h: null },
        { name: "No", probability: null, american_odds: null, probability_change_24h: null },
      ]),
      makeProp(3, "Round 1 Leader", [
        { name: "Alpha Leader", probability: 0.45, american_odds: null, probability_change_24h: 0.05 },
        { name: "Beta Chaser", probability: 0.42, american_odds: null, probability_change_24h: -0.03 },
      ]),
      makeProp(4, "Will the tournament go to a playoff?", [
        { name: "Yes", probability: 0.48, american_odds: null, probability_change_24h: 0.06 },
        { name: "No", probability: 0.52, american_odds: null, probability_change_24h: -0.06 },
      ]),
      makeProp(5, "Make the Cut — Bubble Spotlight", [
        { name: "Yes", probability: 0.51, american_odds: null, probability_change_24h: 0.04 },
        { name: "No", probability: 0.49, american_odds: null, probability_change_24h: -0.04 },
      ]),
    ];

    const golfers = [makeGolfer({ name: "Alpha Leader", rank: 1, pre_tournament_rank: 1 })];

    const preRanked = rankGolfProps(props, { liveState: "pre_tournament", currentRound: null, golfers });
    expect(preRanked.find((p) => p.market.market_id === 2)).toBeUndefined();
    expect(preRanked[0].market.market_id).toBe(3); // Round 1 Leader leads pre-tournament
    expect(preRanked[preRanked.length - 1].market.market_id).toBe(1); // 98% foregone sits last

    const r4Top = selectTopGolfProps(props, { liveState: "in_play", currentRound: 4, golfers }, 4);
    expect(r4Top[0].market.market_id).toBe(4); // Playoff leads Round 4
    expect(r4Top.some((p) => p.market.market_id === 1)).toBe(false); // foregone omitted when competitive exist
    expect(r4Top.some((p) => p.market.market_id === 3)).toBe(false); // past Round 1 Leader filtered out in R4
    expect(r4Top.some((p) => p.market.market_id === 5)).toBe(false); // Make the Cut filtered out in R4

    // Round 2 with final cut filters out Make the Cut and past Round 1 Leader.
    const r2FinalCut = rankGolfProps(props, {
      liveState: "in_play",
      currentRound: 2,
      cutLine: { cut_line_score: 0, cut_line_display: "E", cut_line_status: "final", players_making_cut: 65, players_missed_cut: 55 },
      golfers,
    });
    expect(r2FinalCut.some((p) => p.market.market_id === 3)).toBe(false);
    expect(r2FinalCut.some((p) => p.market.market_id === 5)).toBe(false);

    // Settled tournament hides open mid-tournament percentage props and keeps only resolved outcomes.
    const settledOnlyOpen = rankGolfProps(props, { liveState: "settled", currentRound: 4, golfers });
    expect(settledOnlyOpen).toHaveLength(0);

    const resolvedPlayoff = makeProp(6, "Will the tournament go to a playoff?", [
      { name: "Yes", probability: 0.0, american_odds: null, probability_change_24h: null, is_winner: false },
      { name: "No", probability: 1.0, american_odds: null, probability_change_24h: null, is_winner: true },
    ]);
    const settledWithResolved = selectTopGolfProps(
      [...props, resolvedPlayoff],
      { liveState: "settled", currentRound: 4, golfers },
      6,
    );
    expect(settledWithResolved.map((p) => p.market.market_id)).toEqual([6]);
    expect(settledWithResolved[0].leadOutcomeName).toBe("No");
    expect(settledWithResolved[0].isResolved).toBe(true);

    // Checker #8169974376: both outcome orders and leading sides; graded 1/0 stays
    // visible as Final, while ungraded 0.999/0.001, 0.99996/0.00004, 1/0, and 0.98/0.02 stay hidden.
    for (const [winnerName, loserName] of [
      ["Yes", "No"],
      ["No", "Yes"],
    ] as const) {
      for (const outcomes of [
        [
          { name: winnerName, probability: 1.0, american_odds: null, probability_change_24h: null, is_winner: true },
          { name: loserName, probability: 0.0, american_odds: null, probability_change_24h: null, is_winner: false },
        ],
        [
          { name: loserName, probability: 0.0, american_odds: null, probability_change_24h: null, is_winner: false },
          { name: winnerName, probability: 1.0, american_odds: null, probability_change_24h: null, is_winner: true },
        ],
      ]) {
        const picked = selectTopGolfProps(
          [makeProp(70, "Will the tournament go to a playoff?", outcomes)],
          { liveState: "settled", currentRound: 4, golfers },
          4,
        );
        expect(picked).toHaveLength(1);
        expect(picked[0].leadOutcomeName).toBe(winnerName);
        expect(picked[0].isResolved).toBe(true);
      }

      for (const [hi, lo] of [
        [0.999, 0.001],
        [0.99996, 0.00004],
        [1.0, 0.0],
        [0.98, 0.02],
      ] as const) {
        for (const isWinnerVal of [null, undefined] as const) {
          for (const ungradedOutcomes of [
            [
              { name: winnerName, probability: hi, american_odds: null, probability_change_24h: null, is_winner: isWinnerVal },
              { name: loserName, probability: lo, american_odds: null, probability_change_24h: null, is_winner: isWinnerVal },
            ],
            [
              { name: loserName, probability: lo, american_odds: null, probability_change_24h: null, is_winner: isWinnerVal },
              { name: winnerName, probability: hi, american_odds: null, probability_change_24h: null, is_winner: isWinnerVal },
            ],
          ]) {
            const picked = selectTopGolfProps(
              [makeProp(71, "Will the tournament go to a playoff?", ungradedOutcomes)],
              { liveState: "settled", currentRound: 4, golfers },
              4,
            );
            expect(picked).toHaveLength(0);
          }
        }
      }
    }

    const r2Label = rankGolfProps(
      [makeProp(9, "Round 2 Leader", [{ name: "Alpha Leader", probability: 0.4, american_odds: null, probability_change_24h: 0.02 }])],
      { liveState: "in_play", currentRound: 2, golfers },
    )[0];
    expect(r2Label.sectionId).toBe("round_leaders");
    expect(r2Label.sectionLabel).toBe("Round Leader");
  });

  it("renders pre-tournament Favorites & Sleepers with no vs Pre, Cut Sweat, or recap", () => {
    const golfers = [
      makeGolfer({ name: "Fav One", probability: 0.25, pre_tournament_win_prob: 25.0, pre_tournament_rank: 1, vs_expectation_pts: null }),
      makeGolfer({ name: "Fav Two", probability: 0.14, pre_tournament_win_prob: 14.0, pre_tournament_rank: 2, vs_expectation_pts: null }),
      makeGolfer({ name: "Fav Three", probability: 0.1, pre_tournament_win_prob: 10.0, pre_tournament_rank: 3, vs_expectation_pts: null }),
      makeGolfer({ name: "Fav Four", probability: 0.085, pre_tournament_win_prob: 8.5, pre_tournament_rank: 4, vs_expectation_pts: null }),
      makeGolfer({ name: "Sleeper Pick", probability: 0.03, pre_tournament_win_prob: 3.0, pre_tournament_rank: 5, vs_expectation_pts: null }),
    ];
    const board = selectPreTournamentBoard(golfers);
    expect(board.favorites).toHaveLength(4);
    expect(board.sleepers.map((g) => g.name)).toEqual(["Sleeper Pick"]);

    const html = renderToStaticMarkup(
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
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(html).toContain('data-testid="golf-favorites-sleepers"');
    expect(html).toContain("Sleeper Pick");
    expect(html).not.toContain('data-testid="golf-cut-sweat"');
    expect(html).not.toContain('data-testid="golf-surprises-vs-expectations"');
    expect(html).not.toContain('data-testid="golf-how-it-was-won"');
    expect(html).not.toContain(">vs Pre<");
  });

  it("renders Round 2 Cut Sweat, Surprises vs. Expectations, vs Pre delta, and safe missing baseline", () => {
    const golfers = [
      makeGolfer({
        name: "Surprise Leader",
        position: "1",
        probability: 0.24,
        pre_tournament_win_prob: 4.0,
        pre_tournament_rank: 8,
        vs_expectation_pts: 20.0,
        make_cut_prob: 99,
        finish_probabilities: { win: 0.24, make_cut: 0.99 },
      }),
      makeGolfer({
        name: "Star In Trouble",
        position: "T68",
        total_score: 1,
        total_score_display: "+1",
        thru: "9",
        probability: 0.015,
        pre_tournament_win_prob: 18.0,
        pre_tournament_rank: 1,
        vs_expectation_pts: -16.5,
        make_cut_prob: 42,
        finish_probabilities: { win: 0.015, make_cut: 0.42 },
      }),
      makeGolfer({
        name: "Bubble Grinder",
        position: "T62",
        total_score: 0,
        total_score_display: "E",
        thru: "11",
        probability: 0.004,
        pre_tournament_win_prob: null,
        pre_tournament_rank: null,
        vs_expectation_pts: null,
        make_cut_prob: 50,
        finish_probabilities: { win: 0.004, make_cut: 0.5 },
      }),
    ];

    const cutSweat = selectCutSweat(golfers, "in_play", 2, makePayload().tournament.cut_line);
    expect(cutSweat?.favoritesInDanger.map((c) => c.golfer.name)).toEqual(["Star In Trouble"]);
    expect(cutSweat?.bubbleGrinders.map((c) => c.golfer.name)).toEqual(["Bubble Grinder"]);

    const surprises = selectExpectationSurprises(golfers, "in_play");
    expect(surprises.risers.map((g) => g.name)).toEqual(["Surprise Leader"]);
    expect(surprises.fallers.map((g) => g.name)).toEqual(["Star In Trouble"]);

    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({ golfers })}
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(html).toContain('data-testid="golf-cut-sweat"');
    expect(html).toContain("Favorites in Danger");
    expect(html).toContain("Star In Trouble");
    expect(html).toContain("On the Bubble");
    expect(html).toContain("Bubble Grinder");
    expect(html).toContain('data-testid="golf-surprises-vs-expectations"');
    expect(html).toContain("+20.0 pts");
    expect(html).toContain("-16.5 pts");
    expect(html).toContain(">vs Pre<");
    // Missing pre-tournament baseline on Bubble Grinder shows "—", never "Pre 0%".
    expect(html).not.toContain("Pre 0%");
    expect(html).toContain("&lt;1%");
  });

  it("hides Cut Sweat in Round 4 and renders ranked Top Tournament Props linking to /futures/[id]", () => {
    const golfers = [
      makeGolfer({ name: "Leader One", position: "1", current_round: 4, make_cut_prob: 50, finish_probabilities: { win: 0.5, make_cut: 0.5 } }),
    ];
    const props = [
      makeProp(501, "Will the tournament go to a playoff?", [
        { name: "Yes", probability: 0.44, american_odds: null, probability_change_24h: 0.08 },
        { name: "No", probability: 0.56, american_odds: null, probability_change_24h: -0.08 },
      ]),
      makeProp(502, "Winning Score Over/Under 271.5", [
        { name: "Under 271.5", probability: 0.52, american_odds: null, probability_change_24h: 0.03 },
        { name: "Over 271.5", probability: 0.48, american_odds: null, probability_change_24h: -0.03 },
      ]),
      makeProp(503, "Make the Cut", [
        { name: "Yes", probability: 0.5, american_odds: null, probability_change_24h: 0.0 },
        { name: "No", probability: 0.5, american_odds: null, probability_change_24h: 0.0 },
      ]),
      makeProp(504, "Round 2 Leader", [
        { name: "Leader One", probability: 0.41, american_odds: null, probability_change_24h: 0.05 },
        { name: "Chaser Two", probability: 0.35, american_odds: null, probability_change_24h: -0.02 },
      ]),
      makeProp(505, "Third Round Leader", [
        { name: "Leader One", probability: 0.48, american_odds: null, probability_change_24h: 0.04 },
        { name: "Chaser Two", probability: 0.32, american_odds: null, probability_change_24h: -0.01 },
      ]),
    ];

    expect(selectCutSweat(golfers, "in_play", 4, { cut_line_score: 0, cut_line_display: "E", cut_line_status: "final", players_making_cut: 1, players_missed_cut: 0 })).toBeNull();

    const html = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            current_round: 4,
            cut_line: { cut_line_score: 0, cut_line_display: "E", cut_line_status: "final", players_making_cut: 1, players_missed_cut: 0 },
          },
          golfers,
          related_futures: props,
        })}
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(html).not.toContain('data-testid="golf-cut-sweat"');
    expect(html).toContain('data-testid="golf-top-props"');
    expect(html).toContain('href="/futures/501"');
    expect(html).toContain('href="/futures/502"');
    // Past-round leaders and Make the Cut must be filtered out completely in Round 4.
    expect(html).not.toContain("Make the Cut");
    expect(html).not.toContain("Round 2 Leader");
    expect(html).not.toContain("Third Round Leader");
  });

  it("renders How It Was Won on settled tournaments with recap, omits open live props, and hides recap when null", () => {
    const openMidTournamentProps = [
      makeProp(601, "Round 2 Leader", [
        { name: "Underdog Champ", probability: 0.41, american_odds: null, probability_change_24h: 0.04 },
        { name: "Runner Up", probability: 0.35, american_odds: null, probability_change_24h: -0.02 },
      ]),
      makeProp(602, "Make the Cut — Bubble Spotlight", [
        { name: "Yes", probability: 0.48, american_odds: null, probability_change_24h: 0.02 },
        { name: "No", probability: 0.52, american_odds: null, probability_change_24h: -0.02 },
      ]),
      makeProp(603, "Will the tournament go to a playoff?", [
        { name: "Yes", probability: 0.44, american_odds: null, probability_change_24h: 0.03 },
        { name: "No", probability: 0.56, american_odds: null, probability_change_24h: -0.03 },
      ]),
    ];
    const withRecap = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            schedule_status: "completed",
            live_state: "settled",
            champion: "Underdog Champ",
            current_round: 4,
            champion_recap: {
              champion: "Underdog Champ",
              pre_tournament_win_prob: 4.0,
              pre_tournament_rank: 12,
              lowest_in_play_win_prob: 1.2,
              top_outperformers: [
                { name: "Longshot Five", position: "T5", total_score_display: "-10", pre_tournament_win_prob: 1.5, pre_tournament_rank: 35 },
              ],
            },
          },
          related_futures: openMidTournamentProps,
        })}
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(withRecap).toContain('data-testid="golf-how-it-was-won"');
    expect(withRecap).toContain("4%");
    expect(withRecap).toContain("#12 fav");
    expect(withRecap).toContain("1%");
    expect(withRecap).toContain("Longshot Five");
    expect(withRecap).not.toContain('data-testid="golf-cut-sweat"');
    expect(withRecap).not.toContain('data-testid="golf-surprises-vs-expectations"');
    // Unresolved open mid-tournament props must NEVER display on a settled tournament.
    expect(withRecap).not.toContain('data-testid="golf-top-props"');
    expect(withRecap).not.toContain("Round 2 Leader");
    expect(withRecap).not.toContain("Make the Cut — Bubble Spotlight");
    expect(withRecap).not.toContain("Will the tournament go to a playoff?");

    const withoutRecap = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            schedule_status: "completed",
            live_state: "settled",
            champion: "Unknown Champ",
            current_round: 4,
            champion_recap: null,
          },
        })}
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(withoutRecap).not.toContain('data-testid="golf-how-it-was-won"');

    // Ambiguous colliding champion: opening/rank are omitted (null), never printed as 10%/50% or #1/#2 fav.
    const ambiguousRecap = renderToStaticMarkup(
      <GolfLiveLeaderboardView
        data={makePayload({
          tournament: {
            ...makePayload().tournament,
            schedule_status: "completed",
            live_state: "settled",
            champion: "Cam Harbor",
            current_round: 4,
            champion_recap: {
              champion: "Cam Harbor",
              pre_tournament_win_prob: null,
              pre_tournament_rank: null,
              lowest_in_play_win_prob: null,
              top_outperformers: [
                { name: "Longshot Five", position: "T5", total_score_display: "-10", pre_tournament_win_prob: 1.5, pre_tournament_rank: 35 },
              ],
            },
          },
        })}
        slug="harbor-classic"
        showChart={false}
      />,
    );
    expect(ambiguousRecap).toContain('data-testid="golf-how-it-was-won"');
    expect(ambiguousRecap).not.toContain("Pre-Tournament");
    expect(ambiguousRecap).not.toContain("fav");
    expect(ambiguousRecap).toContain("Longshot Five");
  });

  it("displays <1% and >99% for extreme unrounded champion lows in HowItWasWonPanel (Checker #8173561735)", () => {
    for (const p of [0.0001, 0.0002, 0.0003, 0.0004]) {
      const html = renderToStaticMarkup(
        <GolfLiveLeaderboardView
          data={makePayload({
            tournament: {
              ...makePayload().tournament,
              schedule_status: "completed",
              live_state: "settled",
              champion: "Champ One",
              current_round: 4,
              champion_recap: {
                champion: "Champ One",
                pre_tournament_win_prob: null,
                pre_tournament_rank: null,
                lowest_in_play_win_prob: 0.0,
                lowest_in_play_win_prob_raw: p,
                top_outperformers: [],
              },
            },
          })}
          slug="test-open"
          showChart={false}
        />,
      );
      expect(html).toContain("&lt;1%");
      expect(html).not.toContain(">0%<");
    }

    for (const p of [0.9996, 0.9997, 0.9998, 0.9999]) {
      const html = renderToStaticMarkup(
        <GolfLiveLeaderboardView
          data={makePayload({
            tournament: {
              ...makePayload().tournament,
              schedule_status: "completed",
              live_state: "settled",
              champion: "Champ One",
              current_round: 4,
              champion_recap: {
                champion: "Champ One",
                pre_tournament_win_prob: null,
                pre_tournament_rank: null,
                lowest_in_play_win_prob: 100.0,
                lowest_in_play_win_prob_raw: p,
                top_outperformers: [],
              },
            },
          })}
          slug="test-open"
          showChart={false}
        />,
      );
      expect(html).toContain("&gt;99%");
      expect(html).not.toContain(">100%<");
    }
  });
});
