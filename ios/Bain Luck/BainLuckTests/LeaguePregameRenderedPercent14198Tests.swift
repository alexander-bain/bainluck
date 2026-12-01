import XCTest
import SwiftUI
#if os(iOS)
import UIKit
import Vision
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

    func testFirstRunChecklistExtractorHonorsServedPrematchRenderedPercentWhenCurrentOddsNil() throws {
        // When a search event carries no current_odds and falls back to prematch_odds
        // (0.575 / 0.425 with served 58 / 42), FirstRunChecklistExtractor364A must print
        // 58%, never re-rounding 0.575 -> 57%.
        let json = """
        {
          "query": "Celtics",
          "results": [
            {
              "id": 15356451,
              "sport": "basketball_nba",
              "home_team": "Dallas Mavericks",
              "away_team": "Boston Celtics",
              "status": "completed",
              "commence_time": "2026-12-01T01:00:00Z",
              "completed_at": "2026-12-01T03:29:41Z",
              "home_score": 101,
              "away_score": 125,
              "prematch_odds": {
                "home_probability": 0.425,
                "away_probability": 0.575,
                "home_rendered_percent": 42,
                "away_rendered_percent": 58,
                "source": "kalshi"
              }
            }
          ],
          "futures": []
        }
        """
        let response = try appDecoder().decode(SearchResponse.self, from: Data(json.utf8))
        let rows = FirstRunChecklistExtractor364A.extractLookupResults(from: response)
        let row = try XCTUnwrap(rows.first)
        XCTAssertEqual(row.percent, 58)
        XCTAssertNotEqual(row.percent, 57)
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
            .frame(width: 358)
            .padding(16)
            .background(Color(.systemBackground))
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false)),
            at: .large
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 260)
        let window = UIWindow(frame: host.view.frame)
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer { window.isHidden = true }

        let until = Date().addingTimeInterval(0.2)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.01)))
        } while Date() < until

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        let img = UIGraphicsImageRenderer(size: host.view.bounds.size, format: format).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        let cg = try XCTUnwrap(img.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")

        XCTAssertTrue(joined.contains("58%"), "Expected rendered 58% on finished league card:\n\(joined)")
        XCTAssertTrue(joined.contains("42%"), "Expected rendered 42% on finished league card:\n\(joined)")
        XCTAssertFalse(joined.contains("57%"), "Must not print 57% on finished league card:\n\(joined)")
        XCTAssertFalse(joined.contains("43%"), "Must not print 43% on finished league card:\n\(joined)")
    }
    #endif
}
