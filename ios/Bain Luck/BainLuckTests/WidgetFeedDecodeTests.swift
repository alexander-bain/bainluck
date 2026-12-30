import SwiftUI
import XCTest
@testable import Bain_Luck

/// L2-182: guards the widget's PRODUCTION tolerant feed decoder — the exact
/// `WidgetFeedResponse`/`WidgetDiscoverFeedResponse` types `WidgetAPIClient` uses,
/// not the main app's `FeedResponse`.
///
/// The regression (L2-179): the widget decoded the items array atomically, so a
/// single concept/tournament card whose `data` matched neither `WidgetEventData`
/// nor `WidgetFuturesData` threw out of the whole decode and blanked the ENTIRE
/// widget. `WidgetFeedDecoding.swift` is compiled into this test bundle via a
/// target membership exception, so these assertions run against the real decoder.
final class WidgetFeedDecodeTests: XCTestCase {

    private func decoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func decodeEvents(_ json: String) throws -> WidgetFeedResponse {
        try decoder().decode(WidgetFeedResponse.self, from: Data(json.utf8))
    }

    private func decodeDiscover(_ json: String) throws -> WidgetDiscoverFeedResponse {
        try decoder().decode(WidgetDiscoverFeedResponse.self, from: Data(json.utf8))
    }

    // MARK: - Events feed: malformed concept/tournament between valid events

    func testEventFeedKeepsValidEventsAcrossMalformedCards() throws {
        // valid event -> malformed concept -> malformed tournament -> valid event.
        // The two events must survive as usable items; the middle cards drop.
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "event", "headline": "Live now",
              "data": { "id": 11, "home_team": "Celtics", "away_team": "Lakers",
                        "status": "live", "current_odds": { "home_probability": 0.62 } } },
            { "type": "concept",
              "data": { "key": "event:soccer:world-cup-2026", "name": "World Cup 2026" } },
            { "type": "tournament",
              "data": { "slug": "the-open", "rounds": [ { "n": 1 } ] } },
            { "type": "event",
              "data": { "id": 12, "home_team": "Heat", "away_team": "Knicks",
                        "status": "live", "current_odds": { "home_probability": 0.48 } } }
          ],
          "total": 4, "limit": 10, "offset": 0, "has_more": false
        }
        """)

        XCTAssertEqual(feed.items.count, 2, "only the two valid events survive")
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [11, 12])
        XCTAssertEqual(feed.items.first?.headline, "Live now")
    }

    // MARK: - Discover feed: malformed concept/tournament between valid futures

    func testDiscoverFeedKeepsValidFuturesAcrossMalformedCards() throws {
        let feed = try decodeDiscover("""
        {
          "items": [
            { "type": "futures", "headline": "Mover",
              "data": { "id": 200, "name": "2026 NBA Champion",
                        "top_outcomes": [ { "name": "Celtics", "probability": 0.32 } ] } },
            { "type": "concept",
              "data": { "key": "event:cycling:tour-de-france-2026", "name": "Tour de France" } },
            { "type": "tournament", "data": { "slug": "masters", "field": 90 } },
            { "type": "futures",
              "data": { "id": 201, "name": "Next President",
                        "top_outcomes": [ { "name": "Candidate A", "probability": 0.45 } ] } }
          ],
          "total": 4, "limit": 10, "offset": 0, "has_more": false
        }
        """)

        XCTAssertEqual(feed.items.count, 2, "only the two valid futures survive")
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [200, 201])
        XCTAssertEqual(feed.items.last?.data?.topOutcomes?.first?.name, "Candidate A")
    }

    // MARK: - A malformed outcome drops only its own item

    func testMalformedOutcomeDropsOnlyThatItem() throws {
        // The middle futures item has an outcome missing the required `name`, so
        // its `top_outcomes` decode throws and the item drops — its siblings must
        // remain.
        let feed = try decodeDiscover("""
        {
          "items": [
            { "type": "futures",
              "data": { "id": 1, "name": "Good A",
                        "top_outcomes": [ { "name": "Yes", "probability": 0.6 } ] } },
            { "type": "futures",
              "data": { "id": 2, "name": "Bad outcome",
                        "top_outcomes": [ { "probability": 0.5 } ] } },
            { "type": "futures",
              "data": { "id": 3, "name": "Good B",
                        "top_outcomes": [ { "name": "No", "probability": 0.4 } ] } }
          ],
          "total": 3, "limit": 10, "offset": 0, "has_more": false
        }
        """)

        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [1, 3], "only the bad-outcome item drops")
    }

    // MARK: - Null / absent data does not throw (item survives, data is nil)

    func testNullDataItemSurvivesWithNilData() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "event", "data": null },
            { "type": "event",
              "data": { "id": 5, "home_team": "A", "away_team": "B",
                        "status": "live", "current_odds": { "home_probability": 0.5 } } }
          ],
          "total": 2, "limit": 10, "offset": 0, "has_more": false
        }
        """)

        // Both items decode: the first with nil data (filtered downstream), the
        // second populated. The unkeyed loop must advance past every element.
        XCTAssertEqual(feed.items.count, 2)
        XCTAssertNil(feed.items.first?.data)
        XCTAssertEqual(feed.items.last?.data?.id, 5)
    }

    // MARK: - An all-malformed feed decodes to empty, never throws or hangs

    func testAllMalformedFeedDecodesToEmpty() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "concept", "data": { "key": "k1" } },
            { "type": "tournament", "data": { "slug": "s" } },
            { "type": "futures", "data": { "id": 9, "name": "F",
                        "top_outcomes": [ { "name": "Yes", "probability": 0.5 } ] } }
          ],
          "total": 3, "limit": 10, "offset": 0, "has_more": false
        }
        """)

        // None decode as WidgetEventData; the decoder yields an empty list rather
        // than throwing the whole response away or looping forever.
        XCTAssertTrue(feed.items.isEmpty)
    }

    // MARK: - L2-224: position coverage — first and last, not just the middle

    // The L2-182 fixtures only ever put a malformed card BETWEEN two healthy ones.
    // A skip loop can be position-sensitive (a failure that does not advance the
    // unkeyed container's index hangs; one that over-advances eats a neighbour), so
    // the first and last slots need their own fixtures.

    func testMalformedFirstItemDoesNotWipeHealthySiblings() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "concept", "data": { "key": "k", "name": "Tour de France" } },
            { "type": "event",
              "data": { "id": 31, "home_team": "A", "away_team": "B", "status": "live" } },
            { "type": "event",
              "data": { "id": 32, "home_team": "C", "away_team": "D", "status": "live" } }
          ],
          "total": 3, "limit": 10, "offset": 0, "has_more": false
        }
        """)
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [31, 32])
    }

    func testMalformedLastItemDoesNotWipeHealthySiblings() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "event",
              "data": { "id": 41, "home_team": "A", "away_team": "B", "status": "live" } },
            { "type": "event",
              "data": { "id": 42, "home_team": "C", "away_team": "D", "status": "live" } },
            { "type": "tournament", "data": { "slug": "the-open", "field": 156 } }
          ],
          "total": 3, "limit": 10, "offset": 0, "has_more": false
        }
        """)
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [41, 42])
    }

    // MARK: - L2-224: non-object elements must be skipped, never hang

    /// The subtle hazard in the skip loop: `UnkeyedDecodingContainer.decode` does
    /// NOT advance `currentIndex` when it throws, so `while !isAtEnd` spins forever
    /// unless the `WidgetSkipOne` fallback consumes the element. An OBJECT that fails
    /// to decode is the easy case; a `null` / string / number / array / bool element
    /// is the one that would hang. If this test ever times out rather than fails,
    /// that is the regression.
    func testNonObjectElementsAreSkippedWithoutHanging() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            null,
            "garbage",
            { "type": "event",
              "data": { "id": 51, "home_team": "A", "away_team": "B", "status": "live" } },
            42,
            [1, 2, 3],
            { "type": "event",
              "data": { "id": 52, "home_team": "C", "away_team": "D", "status": "live" } },
            true
          ],
          "total": 7, "limit": 10, "offset": 0, "has_more": false
        }
        """)
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [51, 52],
                       "every non-object element is consumed; both real events survive")
    }

    /// An items array made entirely of junk elements is an honest empty list, not a
    /// throw and not a hang.
    func testAllNonObjectElementsDecodeToEmpty() throws {
        let feed = try decodeDiscover("""
        { "items": [ null, null, "x", 7 ], "total": 4, "limit": 10, "offset": 0 }
        """)
        XCTAssertTrue(feed.items.isEmpty)
    }

    // MARK: - #14352: a wrong number or an empty reading never quits the widget

    func testOnlyAPercentFromNoneToAllIsDrawn14352() {
        for bad in [-5, -1, 101, 140] {
            XCTAssertNil(WidgetSafeNumbers14352.percent(bad), "\(bad)")
        }
        XCTAssertNil(WidgetSafeNumbers14352.percent(nil))
        for good in [0, 1, 62, 99, 100] {
            XCTAssertEqual(WidgetSafeNumbers14352.percent(good), good)
        }
    }

    func testAMoveThatIsNoNumberIsLeftOut14352() {
        XCTAssertNil(WidgetSafeNumbers14352.wholePoints(nil))
        XCTAssertNil(WidgetSafeNumbers14352.wholePoints(.infinity))
        XCTAssertNil(WidgetSafeNumbers14352.wholePoints(.nan))
        XCTAssertNil(WidgetSafeNumbers14352.wholePoints(1e300))
        XCTAssertEqual(WidgetSafeNumbers14352.wholePoints(-0.034), -3)
        XCTAssertEqual(WidgetSafeNumbers14352.wholePoints(0.12), 12)
        XCTAssertEqual(WidgetSafeNumbers14352.wholePoints(0), 0)
    }

    func testABarPartIsNeverNarrowerThanNothingOrWiderThanTheBar14352() {
        XCTAssertEqual(SmallLiveGameView.barWidth(120, percent: -5), 0)
        XCTAssertEqual(SmallLiveGameView.barWidth(120, percent: 0), 0)
        XCTAssertEqual(SmallLiveGameView.barWidth(120, percent: 25), 30, accuracy: 0.001)
        XCTAssertEqual(SmallLiveGameView.barWidth(120, percent: 100), 120, accuracy: 0.001)
        XCTAssertEqual(SmallLiveGameView.barWidth(120, percent: 140), 120, accuracy: 0.001)
        XCTAssertEqual(SmallLiveGameView.barWidth(-4, percent: 50), 0)
    }

    /// The feed itself can carry the numbers, and one such card must not cost the others.
    func testAFeedWithImpossibleNumbersStillReads14352() throws {
        let feed = try decodeEvents("""
        {
          "items": [
            { "type": "event",
              "data": { "id": 61, "home_team": "Harbor", "away_team": "Summit", "status": "live",
                        "current_odds": { "home_probability": 0.62,
                                          "home_rendered_percent": 140, "away_rendered_percent": -5 } } },
            { "type": "event",
              "data": { "id": 62, "home_team": "Cedar", "away_team": "Maple", "status": "live",
                        "current_odds": { "home_probability": 0.55,
                                          "home_rendered_percent": 55, "away_rendered_percent": 45 } } }
          ],
          "total": 2, "limit": 10, "offset": 0, "has_more": false
        }
        """)
        XCTAssertEqual(feed.items.compactMap { $0.data?.id }, [61, 62])
        let odds = feed.items.compactMap { $0.data?.currentOdds }
        XCTAssertEqual(odds.map { WidgetSafeNumbers14352.percent($0.homeRenderedPercent) }, [nil, 55])
        XCTAssertEqual(odds.map { WidgetSafeNumbers14352.percent($0.awayRenderedPercent) }, [nil, 45])
    }

    /// A market that is no longer listed has no rows. Its game widget draws blank sides.
    func testAReadingWithNoRowsHasTwoBlankSides14352() {
        let empty = SavedWidgetReading10875(
            phase: .unavailable, subject: "Harbor vs Summit", shortSubject: "HAR vs SUM", status: "",
            rows: [], headline: nil, priceCaption: nil, observedAt: nil, becomesLastRecordedAt: nil,
            spoken: "Harbor vs Summit.", hasNotStartedWithoutNumber: false
        )
        XCTAssertEqual(empty.firstTwoRows.away.label, "")
        XCTAssertEqual(empty.firstTwoRows.home.label, "")
        XCTAssertNil(empty.firstTwoRows.away.figure)

        let summit = SavedWidgetReading10875.Row(
            label: "Summit", shortLabel: "SUM", figure: "38%", verdict: nil, emphasized: false
        )
        let harbor = SavedWidgetReading10875.Row(
            label: "Harbor", shortLabel: "HAR", figure: "62%", verdict: nil, emphasized: true
        )
        let full = SavedWidgetReading10875(
            phase: .unavailable, subject: "Harbor vs Summit", shortSubject: "HAR vs SUM", status: "",
            rows: [summit, harbor], headline: nil, priceCaption: nil, observedAt: nil,
            becomesLastRecordedAt: nil, spoken: "Harbor vs Summit.", hasNotStartedWithoutNumber: false
        )
        XCTAssertEqual(full.firstTwoRows.away, summit)
        XCTAssertEqual(full.firstTwoRows.home, harbor)
    }

    @MainActor
    func testTheSmallGameWidgetDrawsWithAnImpossiblePercent14352() {
        for homeProb in [140, -5] {
            let game = WidgetGame(
                id: 1, homeTeam: "Harbor", awayTeam: "Summit", homeAbbrev: "HAR", awayAbbrev: "SUM",
                homeScore: 2, awayScore: 1, homeProb: homeProb, awayProb: 100 - homeProb, period: "2nd",
                sport: "NHL", homeColor: "#0A84FF", awayColor: "#666666"
            )
            let entry = BainLuckWidgetEntry(
                date: Date(timeIntervalSinceReferenceDate: 816_700_000), liveGames: [game], discoverItems: []
            )
            let view = SmallLiveGameView(entry: entry).frame(width: 158, height: 158)
            XCTAssertNotNil(rendererForMeasurement(view).cgImage, "home percent \(homeProb)")
        }
    }

    /// The widget client and the bundle are not in this test's build, so their source is read.
    func testTheMacBundleHasOnlyTheFeedWidgetAndNoUncheckedNumber14352() throws {
        let widgetFolder = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("BainLuckWidget")
        let bundle = try String(
            contentsOf: widgetFolder.appendingPathComponent("BainLuckWidget.swift"), encoding: .utf8
        )
        let body = try XCTUnwrap(bundle.components(separatedBy: "struct BainLuckWidgetBundle: WidgetBundle {").last)
        let beforePhoneOnly = try XCTUnwrap(body.components(separatedBy: "#if os(iOS)").first)
        XCTAssertTrue(beforePhoneOnly.contains("BainLuckDesktopWidget()"))
        XCTAssertFalse(beforePhoneOnly.contains("SavedItemWidget10875()"), "the saved widget is for the phone only")
        XCTAssertTrue(body.contains("SavedItemWidget10875()"), "the phone keeps it")

        let client = try String(
            contentsOf: widgetFolder.appendingPathComponent("WidgetAPIClient.swift"), encoding: .utf8
        )
        XCTAssertFalse(client.contains("movement.map {"), "a move is read through WidgetSafeNumbers14352")
        XCTAssertTrue(client.contains("(0...1).contains(homeProbability)"))
        XCTAssertTrue(client.contains("(0...1).contains(probability)"))
    }
}
