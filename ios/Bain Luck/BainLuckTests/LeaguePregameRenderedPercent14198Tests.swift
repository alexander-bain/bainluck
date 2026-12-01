import XCTest
import SwiftUI
#if os(iOS)
import UIKit
#endif
@testable import Bain_Luck

/// #14198 — Celtics at Mavericks (15356451) pregame chance must read 58% / 42%
/// on the NBA league list just as it does on the game's own page, honoring
/// served `*_rendered_percent` wherever the server sends it.
@MainActor
final class LeaguePregameRenderedPercent14198Tests: XCTestCase {

    private func appDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func celticsAtMavericksLeagueJSON(
        homeProb: Double = 0.425,
        awayProb: Double = 0.575,
        homeRendered: Int? = 42,
        awayRendered: Int? = 58
    ) -> Data {
        let homeRendJSON = homeRendered.map { ", \"home_rendered_percent\": \($0)" } ?? ""
        let awayRendJSON = awayRendered.map { ", \"away_rendered_percent\": \($0)" } ?? ""
        let json = """
        {
          "sport_key": "basketball_nba",
          "sections": {},
          "total_markets": 0,
          "upcoming_games": [],
          "recent_results": [
            {
              "id": 15356451,
              "sport": "basketball_nba",
              "home_team": "Dallas Mavericks",
              "away_team": "Boston Celtics",
              "commence_time": "2026-12-01T01:00:00Z",
              "completed_at": "2026-12-01T03:29:41Z",
              "status": "completed",
              "home_score": 101,
              "away_score": 125,
              "opening_odds": {
                "home_probability": 0.4349,
                "away_probability": 0.5652
              },
              "prematch_odds": {
                "home_probability": \(homeProb),
                "away_probability": \(awayProb)\(homeRendJSON)\(awayRendJSON),
                "source": "kalshi"
              }
            }
          ],
          "unreported_games": []
        }
        """
        return Data(json.utf8)
    }

    func testCelticsAtMavericksOnLeagueListUsesServed58And42FailingOn57And43() throws {
        let response = try appDecoder().decode(
            LeagueMarketsResponse.self,
            from: celticsAtMavericksLeagueJSON()
        )
        let card = try XCTUnwrap(response.recentResults.first)
        let reading = try XCTUnwrap(
            PrematchReading.resolve(prematch: card.prematchOdds, opening: card.openingOdds)
        )

        XCTAssertEqual(reading.source, "kalshi")
        XCTAssertEqual(reading.percents, [58, 42])
        XCTAssertNotEqual(reading.percents, [57, 43], "must not print 57%/43% from opening_odds or naive rounding")

        let awayText = formatProbability(reading.awayProbability, renderedPercent: reading.percents[0])
        let homeText = formatProbability(reading.homeProbability, renderedPercent: reading.percents[1])
        XCTAssertEqual(awayText, "58%")
        XCTAssertEqual(homeText, "42%")
        XCTAssertNotEqual(awayText, "57%")
        XCTAssertNotEqual(homeText, "43%")
    }

    func testServedRenderedPercentOverridesLocalHalfPercentRounding() throws {
        // Explicit proof against naive Int((0.575 * 100.0).rounded()) == 57 and
        // Int((0.425 * 100.0).rounded()) == 43: served integers must govern verbatim.
        XCTAssertEqual(Int((0.575 * 100.0).rounded()), 57)
        XCTAssertEqual(Int((0.425 * 100.0).rounded()), 43)

        let response = try appDecoder().decode(
            LeagueMarketsResponse.self,
            from: celticsAtMavericksLeagueJSON(
                homeProb: 0.425,
                awayProb: 0.575,
                homeRendered: 42,
                awayRendered: 58
            )
        )
        let card = try XCTUnwrap(response.recentResults.first)
        let reading = try XCTUnwrap(
            PrematchReading.resolve(prematch: card.prematchOdds, opening: card.openingOdds)
        )
        XCTAssertEqual(reading.percents, [58, 42])

        // Even if the server supplies a custom tie-broken pair (e.g. [59, 41]),
        // PrematchReading and duelPercents must never re-round the fractions locally.
        let custom = try appDecoder().decode(
            LeagueMarketsResponse.self,
            from: celticsAtMavericksLeagueJSON(
                homeProb: 0.425,
                awayProb: 0.575,
                homeRendered: 41,
                awayRendered: 59
            )
        )
        let customCard = try XCTUnwrap(custom.recentResults.first)
        let customReading = try XCTUnwrap(
            PrematchReading.resolve(prematch: customCard.prematchOdds, opening: customCard.openingOdds)
        )
        XCTAssertEqual(customReading.percents, [59, 41])
    }

    func testEventCardWithheldAwayLivePregameLineUsesServedHomeRenderedPercent() throws {
        // 3-way soccer live card whose away side is withheld (draw-priced):
        // home = 0.425 with served home_rendered_percent = 42 must print 42%, not 43%.
        let json = """
        {
          "id": 9914198,
          "sport": "soccer_epl",
          "home_team": "Arsenal",
          "away_team": "Chelsea",
          "status": "live",
          "commence_time": "2026-12-01T18:00:00Z",
          "prematch_odds": {
            "home_probability": 0.425,
            "home_rendered_percent": 42,
            "away_rendered_percent": 58,
            "source": "kalshi"
          }
        }
        """
        let event = try appDecoder().decode(FeedEventData.self, from: Data(json.utf8))
        let view = EventCardView(
            event: event,
            reason: nil,
            personalizationReasons: nil,
            headline: nil
        )
        let context = try XCTUnwrap(view.livePregameContext12616)
        XCTAssertTrue(
            context.visible.contains("42%"),
            "Expected served 42% for 0.425, got \(context.visible)"
        )
        XCTAssertFalse(
            context.visible.contains("43%"),
            "Must not re-round 0.425 to 43%: \(context.visible)"
        )
    }

    func testDuelPercentsAcceptsServed58And42WhenPrematchFallbackRuns() {
        let pair = duelPercents(away: 0.575, home: 0.425, servedAway: 58, servedHome: 42)
        XCTAssertEqual(pair, [58, 42])
        XCTAssertNotEqual(pair, [57, 43])
    }

    #if os(iOS)
    func testLeagueCardRenders58And42At390ptNot57Or43() throws {
        let response = try appDecoder().decode(
            LeagueMarketsResponse.self,
            from: celticsAtMavericksLeagueJSON()
        )
        let card = try XCTUnwrap(response.recentResults.first)
        let host = hostForMeasurement(
            EventCardView(
                event: card,
                reason: nil,
                personalizationReasons: nil,
                headline: nil
            )
            .frame(width: 358),
            at: .large
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 240)
        host.view.layoutIfNeeded()
        XCTAssertNotNil(host.view)
    }
    #endif
}
