import XCTest
@testable import Bain_Luck

final class ThreeWayServedPercent14707Tests: XCTestCase {

    private func decodeEvent(_ json: String) throws -> FeedEventData {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func decodeWidgetEvent(_ json: String) throws -> SavedWidgetEventDetail10875 {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SavedWidgetEventDetail10875.self, from: Data(json.utf8))
    }

    // MARK: - Search / firstNamedSideNumber three-way home integer

    func testThreeWayDrawPricedSportUsesServedHomePercentInsteadOfLocalRounding() {
        // Checker list 46 real fixture: home = 0.669333 -> local rounding gives 67,
        // while the server's three-way tuple carried home_rendered_percent = 68.
        let reading = firstNamedSideNumber(
            away: 0.084292,
            home: 0.669333,
            servedAway: 8,
            servedHome: 68,
            servedDraw: 24,
            sport: "soccer_italy_serie_a"
        )
        XCTAssertEqual(reading?.isHome, true)
        XCTAssertEqual(reading?.percent, 68, "Three-way search row must print served home integer 68, not locally rounded 67")
    }

    func testTwoWayComplementDrawPricedPayloadStillIgnoresComplementPair() {
        // #5363 guard: when servedDraw is nil and servedAway + servedHome == 100, keep ignoring the 2-way complement pair.
        let reading = firstNamedSideNumber(
            away: 0.505,
            home: 0.495,
            servedAway: 50,
            servedHome: 50,
            servedDraw: nil,
            sport: "soccer_epl"
        )
        XCTAssertEqual(reading?.isHome, true)
        XCTAssertEqual(reading?.percent, 50)
    }

    // MARK: - Discover / Compact 3-way game card served tuple

    func testThreeWayCardPrintsExactThreeServerRenderedPercentsWithoutReRounding() throws {
        // home = 0.669333 (67 local vs 68 served), draw = 0.2449 (24 served), away = 0.085767 (8 local vs 8 served).
        // FeedEventData also exercises CurrentOdds decoding of `draw_rendered_percent`.
        let json = """
        {
          "id": 15353053,
          "sport": "soccer_italy_serie_a",
          "sport_name": "Serie A",
          "home_team": "Bologna",
          "away_team": "AS Roma",
          "status": "scheduled",
          "commence_time": "2026-12-10T19:45:00Z",
          "current_odds": {
            "home_probability": 0.669333,
            "away_probability": 0.085767,
            "draw_probability": 0.2449,
            "home_rendered_percent": 68,
            "away_rendered_percent": 8,
            "draw_rendered_percent": 24
          }
        }
        """
        let event = try decodeEvent(json)
        XCTAssertEqual(event.currentOdds?.drawRenderedPercent, 24)

        let model = DiscoverSingleGameCard190C.build(
            event: event,
            prematch: nil,
            showsLiveTenths: false
        )
        let rowPercents = model.rows.compactMap { row -> String? in
            if case .probability(let text) = row.primaryCell { return text }
            return nil
        }
        XCTAssertEqual(rowPercents, ["8%", "24%", "68%"], "Three-way card must print the exact three server integers (away, draw, home)")

        let drawNote = CompactGameCard12616.drawChanceText(
            event: event,
            isScheduled: true,
            isLive: false,
            isFinished: false,
            isSuspended: false
        )
        XCTAssertEqual(drawNote, "24%")
    }

    func testThreeWayCardDrawPercentReflectsServedIntegerEvenWhenRawDrawSitsOnBoundary() throws {
        // Raw draw 0.236375 normally rounds to 24, verify served 23 wins over local rounding.
        let json = """
        {
          "id": 15353054,
          "sport": "soccer_italy_serie_a",
          "sport_name": "Serie A",
          "home_team": "Bologna",
          "away_team": "AS Roma",
          "status": "scheduled",
          "commence_time": "2026-12-10T19:45:00Z",
          "current_odds": {
            "home_probability": 0.669333,
            "away_probability": 0.094292,
            "draw_probability": 0.236375,
            "home_rendered_percent": 68,
            "away_rendered_percent": 9,
            "draw_rendered_percent": 23
          }
        }
        """
        let event = try decodeEvent(json)
        let model = DiscoverSingleGameCard190C.build(event: event, prematch: nil)
        let rowPercents = model.rows.compactMap { row -> String? in
            if case .probability(let text) = row.primaryCell { return text }
            return nil
        }
        XCTAssertEqual(rowPercents, ["9%", "23%", "68%"])
    }

    // MARK: - Saved Widget draw-priced hero uses served three-way home integer

    func testSavedWidgetDrawPricedSportPrintsServedHomeIntegerForThreeWayGame() throws {
        let json = """
        {
          "id": 15353053,
          "sport": "soccer_italy_serie_a",
          "sport_name": "Serie A",
          "home_team": "Bologna",
          "away_team": "AS Roma",
          "status": "live",
          "commence_time": "2026-12-04T20:00:00Z",
          "hero_probability": 0.669333,
          "hero_probability_observed_at": "2026-12-04T21:00:00Z",
          "current_odds": {
            "home_probability": 0.669333,
            "away_probability": 0.084292,
            "draw_probability": 0.246375,
            "home_rendered_percent": 68,
            "away_rendered_percent": 8,
            "draw_rendered_percent": 24
          }
        }
        """
        let event = try decodeWidgetEvent(json)
        XCTAssertEqual(event.currentOdds?.drawRenderedPercent, 24)

        let reading = SavedWidgetReadingRules10875.game(
            event,
            side: nil,
            now: Date(timeIntervalSince1970: 1_796_418_100) // Dec 4, 2026 21:01:40Z
        )
        let homeRow = reading.rows.last
        XCTAssertEqual(homeRow?.figure, "68%", "Widget must print served 3-way home integer 68% instead of locally rounding 0.669333 to 67%")
    }
}
