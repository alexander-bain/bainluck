// Cross-surface probability invariant (#1003 durable guard).
//
// The standing ruling: "the hero and the chart must show the SAME number" (the
// blend is the product). #1003 was a scale slip (0–1 fraction vs 0–100 axis) at
// the chart boundary that made the live tooltip show ~81% while the headline
// fallback showed ~1%. This suite locks the whole class down at the unit level —
// no live game required — by driving every EVENT-DETAIL surface through the same
// functions the page uses and asserting they reduce to ONE displayed integer %:
//
//   hero (resolveProbability)  ==  at-rest readout (computeLastChartPoint)
//     ==  chart plot/tooltip (homeProbToChartAxis)  ==  scrub-out round-trip
//     (chartAxisToHomeProb) .
//
// A regression — an added/removed *100 or /100, or an orientation flip — fails a
// test here instead of only surfacing as a live visual mismatch.

import {
  chartAxisPercents,
  chartAxisToHomeProb,
  computeLastChartPoint,
  homeProbToChartAxis,
  latestBlendPoint,
  resolveProbability,
} from "../../lib/eventKeyStats";
import { renderedPercent } from "../../lib/renderedPercent";
import type {
  EventHistoryResponse,
  EventDetailResponse,
} from "../../lib/types";

function hist(partial: Partial<EventHistoryResponse>): EventHistoryResponse {
  return { event_id: 1, history: [], ...partial } as unknown as EventHistoryResponse;
}

function evt(partial: Partial<EventDetailResponse>): EventDetailResponse {
  return {
    id: 1,
    home_team: "Home",
    away_team: "Away",
    status: "live",
    commence_time: "2026-07-23T00:00:00Z",
    ...partial,
  } as unknown as EventDetailResponse;
}

// #3892 — THIS SUITE USED TO RE-IMPLEMENT THE RULE IT WAS GUARDING.
//
// `pct` was `Math.round(frac * 100)`, which is not what any of these surfaces
// do: the hero calls `renderedPercent`, whose whole purpose is that
// `probability * 100` is NOT the quoted decimal (`0.575 * 100` is
// `57.49999999999999`). So when #3867 changed the rule in the contract, every
// assertion below kept passing — the model and the chart had BOTH kept the old
// rule, and agreeing with each other is exactly what this file checks.
//
// It went green while production printed a 58% hero over a 57% chart callout on
// `/events/15307463`. A guard that models the function instead of calling it can
// only ever prove the model self-consistent, which is why the displayed integer
// now comes from the contract itself.
const pct = (frac: number | null): number | null =>
  frac === null ? null : renderedPercent(frac);

/**
 * The integer home-% each event-detail surface would DISPLAY for one payload,
 * computed through the real functions + the real chart-axis conversion. The page
 * wires computeLastChartPoint(...) into resolveProbability(...) as the fallback
 * chart point, so we mirror that exactly.
 */
function surfaces(
  event: EventDetailResponse,
  historyData: EventHistoryResponse,
  isLive: boolean,
  isFinished: boolean,
  noReportedResult: boolean = false,
) {
  const lastChartPoint = computeLastChartPoint(historyData, null, null);
  const hero = resolveProbability(
    event,
    historyData,
    lastChartPoint,
    isLive,
    isFinished,
    noReportedResult,
  );

  // The chart's last plotted home value (0–100 axis): the blend when present,
  // else the same at-rest home the readout resolves to (chart's homeDelta path).
  const blend = latestBlendPoint(historyData.aggregate_line);
  const chartHomeFrac = blend ?? lastChartPoint?.homeProb ?? null;
  const chartAxis = chartHomeFrac === null ? null : homeProbToChartAxis(chartHomeFrac);
  // Tooltip renders the axis value directly; scrub hands it back /100.
  const tooltipHome = chartAxis; // already 0–100
  const scrubHomeFrac = chartAxis === null ? null : chartAxisToHomeProb(chartAxis);

  return {
    // #4154 — `homePct`, NOT `pct(hero.homeProb)`. The resolver returns both:
    // `homeProb` is the number to REASON with and `homePct` is, in its own
    // comment, "the number to PRINT". This suite read the former and rounded it
    // itself, so it was still modelling the rule one level up from where #3892
    // caught it doing the same thing — and it went green while production
    // printed a 27% hero over a 28% callout on `/events/15307331`, because
    // `renderedPercent(0.275)` is 28 and the hero DERIVES 27 from a rounded 73.
    hero: hero.homePct,
    atRest: pct(lastChartPoint?.homeProb ?? null),
    // #3892 — the chart arms come back through `chartAxisToHomeProb` before
    // rounding, mirroring what `OddsChart` now does. Rounding the axis value
    // directly is the defect: it rounds `probability * 100` rather than the
    // decimal the venue quoted.
    //
    // #4154 — and they go through `chartAxisPercents`, which is the function
    // `OddsChart` calls. `pct(...)` here was the same re-implementation:
    // it anchors on `home` where the shipped chart now anchors on the pair's
    // larger side, so this arm could disagree with the screen in exactly the
    // case the screen was wrong.
    chartPlot: chartAxis === null ? null : chartAxisPercents(chartAxis).home,
    tooltip:
      tooltipHome === null ? null : chartAxisPercents(tooltipHome).home,
    scrub:
      scrubHomeFrac === null
        ? null
        : chartAxisPercents(homeProbToChartAxis(scrubHomeFrac)).home,
    // Each end rounded INDEPENDENTLY — deliberately not what the page prints.
    // The #3892 case below asserts it as the unpaired value on purpose: 58 + 43
    // is 101, and the pair's derivation is the only reason a reader never sees
    // that. Kept under its own name by #4154 so the printed value can sit
    // beside it rather than replace it.
    heroAway: pct(hero.awayProb),
    // #4154 — what the away end actually PRINTS, paired with `hero` above.
    heroAwayPrinted: hero.awayPct,
  };
}

describe("chart-axis conversion is an exact round-trip (the #1003 boundary)", () => {
  test.each([0, 0.0081, 0.01, 0.2, 0.5, 0.62, 0.81, 0.99, 1])(
    "chartAxisToHomeProb(homeProbToChartAxis(%p)) === input",
    (p) => {
      expect(chartAxisToHomeProb(homeProbToChartAxis(p))).toBeCloseTo(p, 10);
    },
  );

  test("a 0–1 fraction becomes a 0–100 axis value, not left as a fraction", () => {
    expect(homeProbToChartAxis(0.81)).toBeCloseTo(81); // NOT 0.81
    expect(chartAxisToHomeProb(81)).toBeCloseTo(0.81); // NOT 0.0081
  });
});

describe("cross-surface invariant: hero == readout == chart == tooltip == scrub", () => {
  test("live with blend — every surface shows the blend %", () => {
    const s = surfaces(
      evt({
        status: "live",
        // A lagging sportsbook consensus that must NOT win over the blend.
        current_odds: { home_probability: 0.57, away_probability: 0.43, bookmaker_count: 9 } as never,
      }),
      hist({
        blend_edge_pinned: true,
        aggregate_line: [
          { timestamp: "2026-07-23T00:10:00Z", home_probability: 0.24 },
          { timestamp: "2026-07-23T00:17:00Z", home_probability: 0.2 },
        ],
      }),
      true,
      false,
    );
    expect(new Set([s.hero, s.atRest, s.chartPlot, s.tooltip, s.scrub])).toEqual(
      new Set([20]),
    );
  });

  test("#3892 — a half-percent blend: every surface prints 58, and none prints 57", () => {
    // The value this suite was blind to. `0.575 * 100` is `57.49999999999999`,
    // so the arms that rounded the AXIS printed 57 while the hero printed 58 —
    // and both were green here because the model rounded the same wrong way.
    //
    // This case is the reason the case list matters as much as the assertion:
    // every other blend in this file (0.2, 0.81, 0.01) rounds identically under
    // both rules, so the suite had no input that could tell them apart.
    const s = surfaces(
      evt({ status: "live" }),
      hist({
        blend_edge_pinned: true,
        aggregate_line: [
          { timestamp: "2026-09-08T09:00:00Z", home_probability: 0.575 },
        ],
      }),
      true,
      false,
    );
    expect(new Set([s.hero, s.atRest, s.chartPlot, s.tooltip, s.scrub])).toEqual(
      new Set([58]),
    );
    expect(s.chartPlot).not.toBe(57); // the value production drew on 2026-09-08

    // `heroAway` is each end rounded INDEPENDENTLY, which is what this helper
    // measures — 0.425 -> 43. It is NOT what the page prints: the hero pair
    // derives its second end (`renderedCardPercents`), so the screen reads
    // 58 / 42. Asserted here as the unpaired value on purpose, because that is
    // what makes the derivation load-bearing rather than decorative — 58 + 43
    // is 101, and the deriving is the only reason the reader never sees it.
    expect(s.heroAway).toBe(43);

    // #4154 — and the paired value, which is what the screen reads. Both are
    // asserted because the gap between them IS the derivation: 43 is the number
    // the away end would print on its own, 42 is the number it prints beside a
    // rounded 58.
    expect(s.heroAwayPrinted).toBe(42);
    expect(s.hero! + s.heroAwayPrinted!).toBe(100);
  });

  test("#1003 case — no blend, no win_prob_history: history FRACTION shows as 81, never 1", () => {
    // The exact reported bug: cricket/soccer live, win_prob_history empty. The
    // headline fallback used to divide the 0–1 history by 100 (→ ~1%) while the
    // chart multiplied it by 100 (→ 81%). Now every surface agrees on 81.
    const s = surfaces(
      evt({ status: "live", commence_time: "2026-07-09T14:00:00Z", current_odds: undefined as never }),
      hist({
        win_prob_history: {},
        history: [
          { timestamp: "2026-07-09T10:00:00Z", home_probability: 0.54 },
          { timestamp: "2026-07-09T16:00:00Z", home_probability: 0.81 },
        ] as never,
        bookmaker_history: { book: [
          { timestamp: "2026-07-09T16:00:00Z", kind: "recorded", observed_at: "2026-07-09T16:00:12Z" },
        ] } as never,
      }),
      true,
      false,
    );
    expect(s.hero).toBe(81);
    expect(new Set([s.hero, s.atRest, s.chartPlot, s.tooltip, s.scrub])).toEqual(
      new Set([81]),
    );
    expect(s.hero).not.toBe(1); // the #1003 regression value
  });

  test("orientation holds — an asymmetric blend can't silently 1-x flip", () => {
    const s = surfaces(
      evt({ status: "live" }),
      hist({
        blend_edge_pinned: true,
        aggregate_line: [{ timestamp: "2026-07-23T02:00:00Z", home_probability: 0.01 }],
        // An oppositely-oriented single source must NOT override the blend.
        win_prob_history: {
          espn: [{ timestamp: "2026-07-23T03:00:00Z", home_probability: 0.99 }],
        } as never,
      }),
      true,
      false,
    );
    expect(new Set([s.hero, s.atRest, s.chartPlot, s.tooltip, s.scrub])).toEqual(
      new Set([1]),
    );
    expect(s.heroAway).toBe(99); // away = 1 - home, consistently
  });

  test("finished — hero shows pregame opening; readout/chart agree on the frozen blend", () => {
    // Different surfaces legitimately answer different questions when finished
    // (hero = pregame expectation), so we assert each surface is internally
    // scale-correct rather than mutually equal here.
    const s = surfaces(
      evt({
        status: "completed",
        opening_odds: { home_probability: 0.35, away_probability: 0.65 } as never,
      }),
      hist({ aggregate_line: [{ timestamp: "t", home_probability: 0.98 }] }),
      false,
      true,
    );
    expect(s.hero).toBe(35); // pregame opening, scale-correct (not 0 or 3500)
    // The chart/readout still round-trip the frozen blend cleanly.
    expect(s.chartPlot).toBe(s.tooltip);
    expect(s.chartPlot).toBe(s.scrub);
    expect(s.scrub).toBe(98);
  });
});

// ---------------------------------------------------------------------------
// UX-P003 — the THIRD surface: the Discover card.
//
// Standing ruling #1 applied across pages: "the card is bound to the same
// aggregate/blend probability the hero renders — no separate card-only
// probability path may diverge from it" (Alex, 2026-08-05).
//
// The card (components/discover/EventCard.tsx:28) renders
// `data.current_odds.home_probability`, which the feed fills with
// `compute_aggregate_probability(event)` (routes/feed.py:4592). The event hero
// renders `hero_probability`, which is the SAME backend call. So for one event
// the backend hands both surfaces one number, and the frontend's job is simply
// not to re-derive a different one.
//
// It used to. The live hero read `latestBlendPoint(aggregate_line)` — the
// TIME-SERIES blend, built from different inputs, with per-bucket staleness
// decay and an α=0.3 EMA on top. Measured on production 2026-08-05 (live MLB):
//
//     Giants @ Rangers    card 60%   hero/chart 78%   (18.8 pts apart)
//     Dodgers @ Cubs      card 89%   hero/chart 99%   (10.6 pts apart)
//     Blue Jays @ Astros  card 99%   hero/chart 100%
//
// A user tapping the card saw the number change under them. These tests fail if
// that path is ever restored.
// ---------------------------------------------------------------------------

/** What the Discover card displays (EventCard.tsx:28 → formatProbability). */
function cardPercent(feedCurrentOdds: { home_probability: number | null }) {
  return pct(feedCurrentOdds.home_probability);
}

describe("UX-P003: card == hero == chart on a live game", () => {
  // The backend blend for this event. ONE number, handed to every surface.
  const BLEND = 0.5956;
  // What the un-pinned time-series blend used to end on for the same game.
  const STALE_SERIES_EDGE = 0.7837;

  test("card and hero show the same % even when the series edge disagrees", () => {
    const s = surfaces(
      evt({
        status: "live",
        hero_probability: BLEND,
        hero_probability_away: 1 - BLEND,
        hero_probability_source: "blend",
        current_odds: { home_probability: BLEND, away_probability: 1 - BLEND } as never,
      }),
      // A payload whose series edge still lags (an older cached history response,
      // or a bucket the pin has not reached yet). The hero must not follow it.
      hist({
        aggregate_line: [
          { timestamp: "2026-07-23T00:10:00Z", home_probability: 0.81 },
          { timestamp: "2026-07-23T00:17:00Z", home_probability: STALE_SERIES_EDGE },
        ],
      }),
      true,
      false,
    );

    expect(cardPercent({ home_probability: BLEND })).toBe(60);
    expect(s.hero).toBe(60);
    expect(s.hero).toBe(cardPercent({ home_probability: BLEND }));
    // The regression it guards: following the series edge would read 78%.
    expect(s.hero).not.toBe(78);
  });

  test("with the backend pin applied, all three surfaces are one number", () => {
    // This is the shipped shape: `_pin_live_blend_edge` sets the last point of
    // aggregate_line to the same blend, so chart == hero == card by construction.
    const s = surfaces(
      evt({
        status: "live",
        hero_probability: BLEND,
        hero_probability_away: 1 - BLEND,
        hero_probability_source: "blend",
        current_odds: { home_probability: BLEND, away_probability: 1 - BLEND } as never,
      }),
      hist({
        aggregate_line: [
          { timestamp: "2026-07-23T00:10:00Z", home_probability: 0.81 },
          { timestamp: "2026-07-23T00:17:00Z", home_probability: BLEND },
        ],
      }),
      true,
      false,
    );

    expect(cardPercent({ home_probability: BLEND })).toBe(60);
    expect(s.hero).toBe(60);
    expect(s.chartPlot).toBe(60);
    expect(s.tooltip).toBe(60);
    expect(s.scrub).toBe(60);
    expect(s.heroAway).toBe(40);
  });

  test("the Dodgers @ Cubs shape — a 10-point card/chart gap collapses to zero", () => {
    const blend = 0.887;
    const s = surfaces(
      evt({
        status: "live",
        hero_probability: blend,
        hero_probability_away: 1 - blend,
        hero_probability_source: "blend",
        current_odds: { home_probability: blend, away_probability: 1 - blend } as never,
      }),
      hist({ aggregate_line: [{ timestamp: "t", home_probability: blend }] }),
      true,
      false,
    );
    expect(cardPercent({ home_probability: blend })).toBe(89);
    expect(s.hero).toBe(89);
    expect(s.chartPlot).toBe(89);
  });

  test("an OPENING-sourced hero_probability is not mistaken for the blend", () => {
    // hero_probability degrades to the opening line when no blend exists. That
    // is not a live blend: the live branch must fall through to its sportsbook
    // cross-check instead of labelling an opening number "Bain Luck blend".
    const lastChartPoint = computeLastChartPoint(hist({}), null, null);
    const r = resolveProbability(
      evt({
        status: "live",
        hero_probability: 0.35,
        hero_probability_source: "opening",
        current_odds: {
          home_probability: 0.62,
          away_probability: 0.38,
          bookmaker_count: 9,
        } as never,
      }),
      hist({}),
      lastChartPoint,
      true,
      false,
    );
    expect(pct(r.homeProb)).toBe(62); // the live consensus, not the opening 35
    expect(r.probSourceLabel).not.toBe("Live · Combined probability");
  });

  test("a detail response without a hero can use the pinned blend edge", () => {
    const s = surfaces(
      evt({ status: "live" }),
      hist({
        blend_edge_pinned: true,
        aggregate_line: [{ timestamp: "2026-07-23T00:17:00Z", home_probability: 0.2 }],
      }),
      true,
      false,
    );
    expect(s.hero).toBe(20);
  });

  test("scheduled and finished surfaces are unchanged by the live binding", () => {
    const scheduled = surfaces(
      evt({
        status: "scheduled",
        hero_probability: 0.44,
        hero_probability_source: "blend",
        current_odds: {
          home_probability: 0.44,
          away_probability: 0.56,
          bookmaker_count: 12,
        } as never,
      }),
      hist({}),
      false,
      false,
    );
    expect(scheduled.hero).toBe(44);

    const finished = surfaces(
      evt({
        status: "completed",
        hero_probability: 0.98,
        hero_probability_source: "blend",
        opening_odds: { home_probability: 0.35, away_probability: 0.65 } as never,
      }),
      hist({ aggregate_line: [{ timestamp: "t", home_probability: 1 }] }),
      false,
      true,
    );
    // Finished still answers "what was expected pregame" (ruling #2 language).
    expect(finished.hero).toBe(35);
  });
});

describe("#4015 — a match that went dark does not print a hero older than its own chart", () => {
  /**
   * Production payload, /events/15300276 (Jodar v Bu), read 2026-09-08.
   *
   * The two numbers come from THE SAME SOURCE, 21 hours apart. `current_odds`
   * is the frozen `win_probability_sources` blob the live poller stopped
   * rewriting when the match went dark; the Kalshi candlestick backfill went on
   * extending the SERIES behind the chart for another 21 hours.
   *
   *   win_probability_sources.kalshi  0.895  @ 2026-09-02T00:00:54Z
   *   win_prob_history.kalshi (last)  0.01   @ 2026-09-02T21:03:00Z
   *
   * `aggregate_line` is null on this payload — there is no blend line to hide
   * behind, which is exactly why the hero fell through to `current_odds`.
   */
  const darkMatch = () =>
    evt({
      status: "suspended",
      commence_time: "2026-09-01T00:00:00Z",
      // #5890 — THE BAG, which this payload always had and this fixture omitted
      // because nothing read it: the docblock above records
      // `win_probability_sources.kalshi 0.895 @ 2026-09-02T00:00:54Z` as the
      // frozen blob the hero was reading. The chart fallback is now gated on the
      // event still HAVING a source (an emptied bag is a withdrawal, not an
      // absence), so the field has to be present for this fixture to still be
      // the payload it describes. Adding it does not soften the #4015 assertions
      // below — it is why they are reachable.
      win_probability_sources: {
        kalshi: {
          value: 0.895,
          display_name: "Kalshi",
          type: "prediction_market",
          color: "#000",
          updated_at: "2026-09-02T00:00:54Z",
        },
      },
      hero_probability: 0.895,
      hero_probability_away: 0.105,
      hero_probability_source: "blend",
      current_odds: {
        home_probability: 0.895,
        away_probability: 0.105,
        home_rendered_percent: 90,
        away_rendered_percent: 10,
        source: "aggregate",
        bookmaker_count: 0,
      } as never,
    });

  const darkHistory = () =>
    hist({
      aggregate_line: null as never,
      win_prob_history: {
        kalshi: [
          { timestamp: "2026-09-01T15:56:00Z", home_probability: 0.465 },
          { timestamp: "2026-09-02T20:55:00Z", home_probability: 0.015 },
          { timestamp: "2026-09-02T21:03:00Z", home_probability: 0.01 },
        ],
      } as never,
      win_prob_sources: { kalshi: { display_name: "Kalshi" } } as never,
    });

  test("the hero reads the chart's last point, not the frozen blob above it", () => {
    const s = surfaces(darkMatch(), darkHistory(), false, false, true);

    // The whole ship: ONE number on the page.
    expect(new Set([s.hero, s.atRest, s.chartPlot, s.tooltip, s.scrub])).toEqual(
      new Set([1]),
    );
    // And the pair is oriented — 1/99, not 1/1.
    expect(s.heroAway).toBe(99);
  });

  test("it is the 90 that goes away — the pre-fix reading is gone, not merely joined", () => {
    // A remedy-as-regression guard: asserting only `hero === 1` would also pass
    // if the hero printed both. 90 was the defect; it must not survive anywhere
    // in the resolved pair.
    const s = surfaces(darkMatch(), darkHistory(), false, false, true);
    expect(s.hero).not.toBe(90);
    expect(s.heroAway).not.toBe(10);
  });

  test("the label attributes the source rather than asserting a verdict", () => {
    const lastChartPoint = computeLastChartPoint(darkHistory(), null, null);
    const hero = resolveProbability(
      darkMatch(),
      darkHistory(),
      lastChartPoint,
      false,
      false,
      true,
    );
    // "Kalshi", never "Live · …" — the match is not being played, and never
    // "Aggregate", which is what it wrongly said while reading the frozen blob.
    expect(hero.probSourceLabel).toBe("Kalshi");
    expect(hero.probSourceLabel).not.toMatch(/Live/);
  });

  test("THE CONTROL: the same payload without the flag still shows the stale 90", () => {
    // Pins the fix to the flag rather than to something else that changed in
    // this file. If this ever reads 1, the new branch is firing for events it
    // was never scoped to and the blast radius is wider than the ship.
    const s = surfaces(darkMatch(), darkHistory(), false, false, false);
    expect(s.hero).toBe(90);
  });

  test("with no usable chart point, a dark match keeps its current_odds hero", () => {
    // The branch is gated on there BEING a series to fall back to. Blanking the
    // hero for want of one would be a bigger regression than the staleness.
    const s = surfaces(
      darkMatch(),
      hist({ aggregate_line: null as never, win_prob_history: {} as never }),
      false,
      false,
      true,
    );
    expect(s.hero).toBe(90);
  });
});
