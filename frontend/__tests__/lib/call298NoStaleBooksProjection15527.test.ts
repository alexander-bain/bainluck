/**
 * Call 298 (#15527, Checker Finding 2, comment 7621222406):
 * When the server withholds the live sportsbook projected score because
 * sportsbooks sit out of the live blend, the event page must not fall back
 * to an older sportsbook projection from retained `/history` data, while a
 * current projection built from live prediction markets alone may stay.
 */
import { eventPageProjectedPair } from "@/lib/projectedFinalPair";

describe("Call 298 (#15527) — withheld live projection never falls back to retained sportsbook pair", () => {
  const commenceTime = "2024-11-15T17:00:00Z";

  it("returns null instead of a retained sportsbook pair when detail withholds live projection", () => {
    // Detail reply after withhold_live_projected_score: projected scores nulled, no live_projection
    const withheldDetailOdds = {
      projected_home_score: null,
      projected_away_score: null,
    };

    expect(
      eventPageProjectedPair({
        odds: withheldDetailOdds,
        sportKey: "americanfootball_nfl",
        commenceTime,
        isLive: true,
        booksSittingOut: true,
        ladderPair: {
          home_score: 17.5,
          away_score: 13.5,
          spread_source: "sportsbook",
          total_source: "sportsbook",
        },
      }),
    ).toBeNull();

    // Blended ladder pair that still includes sportsbooks must also be refused when books sit out.
    expect(
      eventPageProjectedPair({
        odds: withheldDetailOdds,
        sportKey: "basketball_nba",
        commenceTime,
        isLive: true,
        booksSittingOut: true,
        ladderPair: {
          home_score: 112.0,
          away_score: 108.0,
          spread_source: "blended",
          total_source: "kalshi",
          spread_sources: ["sportsbook", "kalshi"],
          total_sources: ["kalshi"],
        },
      }),
    ).toBeNull();

    // Without explicit booksSittingOut boolean, nulled detail projected scores still block older sportsbook pair.
    expect(
      eventPageProjectedPair({
        odds: withheldDetailOdds,
        sportKey: "americanfootball_nfl",
        commenceTime,
        isLive: true,
        ladderPair: {
          home_score: 24.0,
          away_score: 20.0,
          spread_source: "sportsbook",
          total_source: "polymarket",
        },
      }),
    ).toBeNull();
  });

  it("keeps a current projection from live prediction markets alone while books sit out", () => {
    const marketOnlyPair = {
      home_score: 21.2,
      away_score: 14.8,
      spread_source: "kalshi",
      total_source: "polymarket",
      spread_sources: ["kalshi"],
      total_sources: ["polymarket"],
    };

    expect(
      eventPageProjectedPair({
        odds: {
          projected_home_score: null,
          projected_away_score: null,
        },
        sportKey: "americanfootball_nfl",
        commenceTime,
        isLive: true,
        booksSittingOut: true,
        ladderPair: marketOnlyPair,
      }),
    ).toEqual(marketOnlyPair);
  });
});
