import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// `#15205` (Decision 659):
/// Every card or row with two outcomes prints both percentages, each beside
/// its outcome, using fitted whole percents without re-rounding.
@MainActor
final class TwoOutcomeBothPercents15205Tests: XCTestCase {

    private func decodeSearchMarket(_ json: String) throws -> SearchFuturesMarket {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(SearchFuturesMarket.self, from: Data(json.utf8))
    }

    private func decodeFeedMarket(_ json: String) throws -> FeedFuturesData {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(FeedFuturesData.self, from: Data(json.utf8))
    }

    private func renderedPercentCount(in strings: [String]) -> Int {
        let joined = strings.joined(separator: " ")
        guard let regex = try? NSRegularExpression(pattern: #"(?:<1|>99|\d{1,3})%"#) else {
            return 0
        }
        let range = NSRange(joined.startIndex..<joined.endIndex, in: joined)
        return regex.numberOfMatches(in: joined, range: range)
    }

    func testPairHelperPreservesServedFittedPercentsAndRejectsNonBinary() throws {
        // 1. Served rendered_percent pair is preserved verbatim without re-rounding.
        let servedBinary = try decodeSearchMarket(#"""
        {
          "id": 995001,
          "name": "Will Northbay Ferry keep winter night service?",
          "category": "Politics",
          "llm_sport_category": "politics",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9950011, "name": "Yes", "probability": 0.455, "rendered_percent": 46},
            {"id": 9950012, "name": "No", "probability": 0.545, "rendered_percent": 54}
          ]
        }
        """#)
        let pair1 = TwoOutcomePairDisplay15205.pair(for: servedBinary)
        XCTAssertNotNil(pair1)
        XCTAssertEqual(pair1?.first.name, "Yes")
        XCTAssertEqual(pair1?.first.renderedPercent, 46)
        XCTAssertEqual(pair1?.second.name, "No")
        XCTAssertEqual(pair1?.second.renderedPercent, 54)

        // 2. Half-percent complement without rendered_percent fits cleanly to 100 (45 + 55, never 101).
        let unservedBinary = try decodeSearchMarket(#"""
        {
          "id": 995002,
          "name": "Will Alder County pass the transit bond?",
          "category": "Politics",
          "llm_sport_category": "politics",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9950021, "name": "Pass", "probability": 0.455},
            {"id": 9950022, "name": "Fail", "probability": 0.545}
          ]
        }
        """#)
        let pair2 = TwoOutcomePairDisplay15205.pair(for: unservedBinary)
        XCTAssertNotNil(pair2)
        XCTAssertEqual((pair2?.first.renderedPercent ?? 0) + (pair2?.second.renderedPercent ?? 0), 100)

        // 3. Multi-outcome market sliced to 2 items must NOT be treated as a 2-outcome market.
        let multiSliced = try decodeSearchMarket(#"""
        {
          "id": 995003,
          "name": "2028 Harbor Sailing Cup Champion",
          "category": "Sailing",
          "status": "open",
          "outcome_count": 6,
          "top_outcomes": [
            {"id": 9950031, "name": "Silver Tern", "probability": 0.42},
            {"id": 9950032, "name": "Harbor Fox", "probability": 0.28}
          ]
        }
        """#)
        XCTAssertNil(TwoOutcomePairDisplay15205.pair(for: multiSliced))

        // 4. Non-complementary / two-rung ladder prices (0.63 & 0.94) return nil in BOTH directions.
        let rungForward = try decodeSearchMarket(#"""
        {
          "id": 995004,
          "name": "Will Harbor Rain exceed seasonal thresholds?",
          "category": "Weather",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9950041, "name": "Above 12 inches", "probability": 0.63, "rendered_percent": 63},
            {"id": 9950042, "name": "Above 8 inches", "probability": 0.94, "rendered_percent": 94}
          ]
        }
        """#)
        let rungReversed = try decodeSearchMarket(#"""
        {
          "id": 995005,
          "name": "Will Harbor Rain exceed seasonal thresholds?",
          "category": "Weather",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9950051, "name": "Above 8 inches", "probability": 0.94, "rendered_percent": 94},
            {"id": 9950052, "name": "Above 12 inches", "probability": 0.63, "rendered_percent": 63}
          ]
        }
        """#)
        XCTAssertNil(TwoOutcomePairDisplay15205.pair(for: rungForward))
        XCTAssertNil(TwoOutcomePairDisplay15205.pair(for: rungReversed))

        // Direct pair() helper also rejects 0.63 & 0.94 regardless of order or labels.
        XCTAssertNil(TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "a", name: "Rung A", probability: 0.63, renderedPercent: nil, sourceMark: nil),
                (id: "b", name: "Rung B", probability: 0.94, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        ))
        XCTAssertNil(TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "b", name: "Rung B", probability: 0.94, renderedPercent: nil, sourceMark: nil),
                (id: "a", name: "Rung A", probability: 0.63, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        ))

        // 5. Canonical order invariance:
        // Yes/No always puts Yes first and No second regardless of served order or probability.
        let noFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "n", name: "No", probability: 0.73, renderedPercent: nil, sourceMark: nil),
                (id: "y", name: "Yes", probability: 0.27, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        let yesFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "y", name: "Yes", probability: 0.27, renderedPercent: nil, sourceMark: nil),
                (id: "n", name: "No", probability: 0.73, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        XCTAssertEqual(noFirst, yesFirst)
        XCTAssertEqual(noFirst?.first.name, "Yes")
        XCTAssertEqual(noFirst?.first.renderedPercent, 27)
        XCTAssertEqual(noFirst?.second.name, "No")
        XCTAssertEqual(noFirst?.second.renderedPercent, 73)

        // Half-cent Yes/No produces identical fitted percents in either input order.
        let halfNoFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "n", name: "No", probability: 0.555, renderedPercent: nil, sourceMark: nil),
                (id: "y", name: "Yes", probability: 0.445, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        let halfYesFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "y", name: "Yes", probability: 0.445, renderedPercent: nil, sourceMark: nil),
                (id: "n", name: "No", probability: 0.555, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        XCTAssertEqual(halfNoFirst, halfYesFirst)
        XCTAssertEqual(halfNoFirst?.first.name, "Yes")

        // Non-Yes/No market puts the likelier side first regardless of input order; exact tie keeps served order.
        let underdogFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "a", name: "Falcon Harbor", probability: 0.38, renderedPercent: nil, sourceMark: nil),
                (id: "b", name: "Cedar Crest", probability: 0.62, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        let favoriteFirst = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "b", name: "Cedar Crest", probability: 0.62, renderedPercent: nil, sourceMark: nil),
                (id: "a", name: "Falcon Harbor", probability: 0.38, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        XCTAssertEqual(underdogFirst, favoriteFirst)
        XCTAssertEqual(underdogFirst?.first.name, "Cedar Crest")
        XCTAssertEqual(underdogFirst?.second.name, "Falcon Harbor")

        let exactTie = TwoOutcomePairDisplay15205.pair(
            outcomes: [
                (id: "1", name: "Side One", probability: 0.50, renderedPercent: nil, sourceMark: nil),
                (id: "2", name: "Side Two", probability: 0.50, renderedPercent: nil, sourceMark: nil)
            ],
            declaredCount: 2
        )
        XCTAssertEqual(exactTie?.first.name, "Side One")
        XCTAssertEqual(exactTie?.second.name, "Side Two")
    }

    func testWatchTargetsCarryBothOutcomesForOpenBinaryMarket() throws {
        // Watch Discover decoder preserves both outcomes & fitted rendered_percent on 2-outcome open markets.
        let json = #"""
        {
          "items": [
            {
              "type": "futures",
              "data": {
                "id": 995101,
                "name": "Will Cedar Valley light rail open on time?",
                "status": "open",
                "outcome_count": 2,
                "top_outcomes": [
                  {"name": "Yes", "probability": 0.62, "rendered_percent": 62, "price_observed_at": "2026-10-05T12:00:00Z"},
                  {"name": "No", "probability": 0.38, "rendered_percent": 38, "price_observed_at": "2026-10-05T12:00:00Z"}
                ]
              }
            }
          ]
        }
        """#
        let readings = try WatchDiscoveryDecoder.decode(Data(json.utf8))
        XCTAssertEqual(readings.count, 1)
        XCTAssertEqual(readings[0].outcomeName, "Yes")
        XCTAssertEqual(readings[0].secondaryOutcomeName, "No")
        XCTAssertEqual(readings[0].renderedPercent, 62)
        XCTAssertEqual(readings[0].secondaryRenderedPercent, 38)

        // Watch Home Marquee builds split percentages for both sides of a 2-outcome futures market.
        let feedJSON = #"""
        {
          "items": [
            {
              "id": "futures-995102",
              "type": "futures",
              "data": {
                "id": 995102,
                "name": "Will Pinewood Bridge finish before November?",
                "llm_sport_category": "politics",
                "status": "open",
                "outcome_count": 2,
                "top_outcomes": [
                  {"name": "Yes", "probability": 0.64, "rendered_percent": 64},
                  {"name": "No", "probability": 0.36, "rendered_percent": 36}
                ]
              }
            }
          ]
        }
        """#
        let feedDecoder = JSONDecoder()
        feedDecoder.keyDecodingStrategy = .convertFromSnakeCase
        let feed = try feedDecoder.decode(WatchFeedResponse.self, from: Data(feedJSON.utf8))
        let story = WatchMarquee.story(from: feed.items[0])
        XCTAssertNotNil(story?.split)
        XCTAssertEqual(story?.split?.showsMarketPercents, true)
        XCTAssertEqual(story?.split?.leftPercentText, "64%")
        XCTAssertEqual(story?.split?.rightPercentText, "36%")
    }

    #if canImport(UIKit)
    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["TEST_RUNNER_BUILDER_C_EXPORT_15205_DIR"] ?? env["BUILDER_C_EXPORT_15205_DIR"] ?? env["SIMCTL_CHILD_BUILDER_C_EXPORT_15205_DIR"],
              !raw.isEmpty else { return nil }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderStrings<V: View>(
        _ content: V,
        width: CGFloat = 390,
        height: CGFloat = 220,
        dynamicType: DynamicTypeSize = .large,
        fileName: String? = nil
    ) throws -> [String] {
        let wrapped = content
            .padding(16)
            .frame(width: width, height: height, alignment: .topLeading)
            .background(Color.white)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        if let fileName, let dir = exportDir() {
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
            if let data = image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        return DailyGameAXTreeCall227.strings(in: host)
    }

    func testClassGuardTwoOutcomeCardsAndRowsNeverRenderOnePercentAndRenderAtAX5() async throws {
        let searchMarket = try decodeSearchMarket(#"""
        {
          "id": 995201,
          "name": "Will Northline Ferry open a winter pier route by Dec 31, 2027?",
          "category": "Politics",
          "llm_sport_category": "politics",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9952011, "name": "No", "probability": 0.73, "rendered_percent": 73, "rank": 1},
            {"id": 9952012, "name": "Yes", "probability": 0.27, "rendered_percent": 27, "rank": 2}
          ]
        }
        """#)

        // 1. Search Futures Row (default + AX5)
        let searchRowStrings = try renderStrings(
            SearchView.SearchFuturesRowView15205(market: searchMarket),
            height: 180,
            dynamicType: .large,
            fileName: "15205-search-futures-row-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: searchRowStrings), 1, "Search futures row rendered only 1%: \(searchRowStrings)")
        XCTAssertTrue(searchRowStrings.joined(separator: " ").contains("73%") && searchRowStrings.joined(separator: " ").contains("27%"))
        XCTAssertTrue(searchRowStrings.joined(separator: " ").contains("No") && searchRowStrings.joined(separator: " ").contains("Yes"))

        // Verify non-complementary 0.63 & 0.94 rungs keep prior single-row display on Search.
        let nonCompSearch = try decodeSearchMarket(#"""
        {
          "id": 995209,
          "name": "Will Harbor Reservoir pass seasonal milestones?",
          "category": "Weather",
          "llm_sport_category": "weather",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9952091, "name": "Stage Two", "probability": 0.63, "rendered_percent": 63, "rank": 1},
            {"id": 9952092, "name": "Stage One", "probability": 0.94, "rendered_percent": 94, "rank": 2}
          ]
        }
        """#)
        let nonCompStrings = try renderStrings(
            SearchView.SearchFuturesRowView15205(market: nonCompSearch),
            height: 160,
            dynamicType: .large
        )
        XCTAssertEqual(renderedPercentCount(in: nonCompStrings), 1, "Non-complementary pair must keep single-row display: \(nonCompStrings)")

        let searchAXStrings = try renderStrings(
            SearchView.SearchFuturesRowView15205(market: searchMarket),
            height: 620,
            dynamicType: .accessibility5,
            fileName: "15205-search-futures-row-ax5-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: searchAXStrings), 1)
        XCTAssertTrue(searchAXStrings.joined(separator: " ").contains("73%") && searchAXStrings.joined(separator: " ").contains("27%"))
        XCTAssertFalse(searchAXStrings.contains { $0.contains("…") || $0.contains("...") }, "AX5 Search row truncated: \(searchAXStrings)")

        // 2. Search Family Row (default)
        let familyStrings = try renderStrings(
            SearchView.SearchFamilyMarketRowView15205(market: searchMarket, prominent: true, isAccessibilitySize: false),
            height: 170,
            dynamicType: .large,
            fileName: "15205-search-family-row-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: familyStrings), 1, "Search family row rendered only 1%: \(familyStrings)")
        XCTAssertTrue(familyStrings.joined(separator: " ").contains("73%") && familyStrings.joined(separator: " ").contains("27%"))

        // 3. My Stuff Landing Market Row (default + AX5)
        let feedMarket = try decodeFeedMarket(#"""
        {
          "id": 995202,
          "name": "Will Alder County build Pier 4 rail station by 2028?",
          "sport": "politics",
          "sport_name": "Civic",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9952021, "name": "Yes", "probability": 0.455, "rendered_percent": 46, "rank": 1},
            {"id": 9952022, "name": "No", "probability": 0.545, "rendered_percent": 54, "rank": 2}
          ]
        }
        """#)
        let pairRows = try XCTUnwrap(TwoOutcomePairDisplay15205.pair(for: feedMarket)?.rows)
        let myStuffItem = MyStuffMarketItem295A(
            id: "995202:yes",
            marketId: 995202,
            marketTitle: feedMarket.name,
            outcomeLabel: "Yes",
            subjectName: "Civic Watch",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.455,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            twoOutcomeRows: pairRows
        )
        let pinSuite = "test.15205.mystuff.\(UUID().uuidString)"
        let pinDefaults = UserDefaults(suiteName: pinSuite)!
        defer { pinDefaults.removePersistentDomain(forName: pinSuite) }
        let pinManager = PinManager(defaults: pinDefaults)

        let myStuffStrings = try renderStrings(
            MyStuffMarketRowCardContent15205(market: myStuffItem)
                .environmentObject(pinManager),
            height: 200,
            dynamicType: .large,
            fileName: "15205-mystuff-market-row-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: myStuffStrings), 1, "My Stuff row rendered only 1%: \(myStuffStrings)")
        XCTAssertTrue(myStuffStrings.joined(separator: " ").contains("46%") && myStuffStrings.joined(separator: " ").contains("54%"))
        XCTAssertTrue(myStuffStrings.joined(separator: " ").contains("Yes") && myStuffStrings.joined(separator: " ").contains("No"))

        let myStuffAXStrings = try renderStrings(
            MyStuffMarketRowCardContent15205(market: myStuffItem)
                .environmentObject(pinManager),
            height: 680,
            dynamicType: .accessibility5,
            fileName: "15205-mystuff-market-row-ax5-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: myStuffAXStrings), 1)
        XCTAssertTrue(myStuffAXStrings.joined(separator: " ").contains("46%") && myStuffAXStrings.joined(separator: " ").contains("54%"))
        XCTAssertFalse(myStuffAXStrings.contains { $0.contains("…") || $0.contains("...") }, "AX5 My Stuff row truncated: \(myStuffAXStrings)")

        // 4. Widget Medium Discover row
        let widgetItem = WidgetDiscoverItem(
            id: 995203,
            name: "Will Harbor Lock reopen before June?",
            category: "Civic",
            leader: "Yes",
            probability: 61,
            movement: nil,
            hookDescription: nil,
            headline: nil,
            rawProbability: 0.61,
            secondaryLeader: "No",
            secondaryProbability: 39,
            secondaryRawProbability: 0.39
        )
        let widgetSummary = LiveGamesWidgetVoiceOver13662.discoverSummary(widgetItem)
        XCTAssertTrue(widgetSummary.contains("Yes 61%") && widgetSummary.contains("No 39%"), "Widget summary must name both sides: \(widgetSummary)")
        let widgetEntry = BainLuckWidgetEntry(date: Date(), liveGames: [], discoverItems: [widgetItem])
        let widgetStrings = try renderStrings(
            MediumLiveGamesView(entry: widgetEntry)
                .frame(width: 329, height: 155)
                .background(Color(.systemBackground))
                .clipShape(RoundedRectangle(cornerRadius: 20)),
            height: 200,
            dynamicType: .large,
            fileName: "15205-widget-medium-390.png"
        )
        XCTAssertNotEqual(renderedPercentCount(in: widgetStrings), 1, "Widget Discover rendered only 1%: \(widgetStrings)")
        XCTAssertTrue(widgetStrings.joined(separator: " ").contains("61%") && widgetStrings.joined(separator: " ").contains("39%"))

        // 5. Long outcome names wrap cleanly at 390pt light in both Search & My Stuff (zero ellipsis).
        let longName1 = "Northern Harbor Ferry Terminal Winter Night Route"
        let longName2 = "Southern Pier Express Daytime Shuttle Extension"
        let longSearch = try decodeSearchMarket("""
        {
          "id": 995204,
          "name": "Which transit corridor opens first in 2027?",
          "category": "Civic",
          "llm_sport_category": "politics",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9952041, "name": "\(longName1)", "probability": 0.62, "rendered_percent": 62, "rank": 1},
            {"id": 9952042, "name": "\(longName2)", "probability": 0.38, "rendered_percent": 38, "rank": 2}
          ]
        }
        """)
        let longSearchStrings = try renderAndOCR(
            SearchView.SearchFuturesRowView15205(market: longSearch),
            width: 390,
            height: 210,
            colorScheme: .light,
            dynamicType: .large,
            fileName: "15205-search-long-names-390.png"
        )
        XCTAssertFalse(longSearchStrings.ocr.contains { $0.contains("…") || $0.contains("...") }, "Long names truncated in Search OCR: \(longSearchStrings.ocr)")
        XCTAssertTrue(longSearchStrings.ocr.joined(separator: " ").contains("62%") && longSearchStrings.ocr.joined(separator: " ").contains("38%"))

        let longFeed = try decodeFeedMarket("""
        {
          "id": 995205,
          "name": "Which transit corridor opens first in 2027?",
          "sport": "politics",
          "sport_name": "Civic",
          "status": "open",
          "outcome_count": 2,
          "top_outcomes": [
            {"id": 9952051, "name": "\(longName2)", "probability": 0.38, "rendered_percent": 38, "rank": 2},
            {"id": 9952052, "name": "\(longName1)", "probability": 0.62, "rendered_percent": 62, "rank": 1}
          ]
        }
        """)
        let longPairRows = try XCTUnwrap(TwoOutcomePairDisplay15205.pair(for: longFeed)?.rows)
        XCTAssertEqual(longPairRows.first?.name, longName1)
        let longMyStuffItem = MyStuffMarketItem295A(
            id: "995205:route",
            marketId: 995205,
            marketTitle: longFeed.name,
            outcomeLabel: longName1,
            subjectName: "Civic Watch",
            logoUrl: nil,
            primaryColor: nil,
            probability: 0.62,
            changePoints: nil,
            movementNote: nil,
            sourceMark: nil,
            twoOutcomeRows: longPairRows
        )
        let longMyStuffStrings = try renderAndOCR(
            MyStuffMarketRowCardContent15205(market: longMyStuffItem)
                .environmentObject(pinManager),
            width: 390,
            height: 220,
            colorScheme: .light,
            dynamicType: .large,
            fileName: "15205-mystuff-long-names-390.png"
        )
        XCTAssertFalse(longMyStuffStrings.ocr.contains { $0.contains("…") || $0.contains("...") }, "Long names truncated in My Stuff OCR: \(longMyStuffStrings.ocr)")
        XCTAssertTrue(longMyStuffStrings.ocr.joined(separator: " ").contains("62%") && longMyStuffStrings.ocr.joined(separator: " ").contains("38%"))

        // 6. Two 40mm Watch pictures (162x197 pt, dark scheme): Glance card & Discover story card.
        let watchFeedJSON = #"""
        {
          "items": [
            {
              "id": "futures-995301",
              "type": "futures",
              "data": {
                "id": 995301,
                "name": "Will Harbor Ferry keep late night runs?",
                "llm_sport_category": "politics",
                "status": "open",
                "outcome_count": 2,
                "top_outcomes": [
                  {"name": "No", "probability": 0.68, "rendered_percent": 68},
                  {"name": "Yes", "probability": 0.32, "rendered_percent": 32}
                ]
              }
            }
          ]
        }
        """#
        let watchDecoder = JSONDecoder()
        watchDecoder.keyDecodingStrategy = .convertFromSnakeCase
        let watchFeed = try watchDecoder.decode(WatchFeedResponse.self, from: Data(watchFeedJSON.utf8))
        let watchFutures = try XCTUnwrap(watchFeed.items.first?.futures)
        let glanceMarket = try XCTUnwrap(WatchMarquee.glanceMarket(from: watchFutures))
        XCTAssertEqual(glanceMarket.leader, "Yes")
        XCTAssertEqual(glanceMarket.secondaryLeader, "No")
        let glanceOCR = try renderAndOCR(
            WatchGlanceRowView15205(market: glanceMarket),
            width: 162,
            height: 197,
            colorScheme: .dark,
            padding: 6,
            dynamicType: .large,
            fileName: "15205-watch-glance-40mm.png"
        )
        let glanceJoined = glanceOCR.ax.joined(separator: " ") + " " + glanceOCR.ocr.joined(separator: " ")
        XCTAssertTrue(glanceJoined.contains("Yes") && glanceJoined.contains("32%"), "Watch Glance missing Yes 32%: \(glanceOCR)")
        XCTAssertTrue(glanceJoined.contains("No") && glanceJoined.contains("68%"), "Watch Glance missing No 68%: \(glanceOCR)")
        XCTAssertFalse(glanceOCR.ocr.contains { $0.contains("…") || $0.contains("...") }, "Watch Glance truncated at 40mm: \(glanceOCR.ocr)")

        let watchDiscoverJSON = #"""
        {
          "items": [
            {
              "type": "futures",
              "data": {
                "id": 995302,
                "name": "Will Northline Rail add weekend service?",
                "status": "open",
                "outcome_count": 2,
                "top_outcomes": [
                  {"name": "No", "probability": 0.41, "rendered_percent": 41, "price_observed_at": "2026-10-05T12:00:00Z"},
                  {"name": "Yes", "probability": 0.59, "rendered_percent": 59, "price_observed_at": "2026-10-05T12:00:00Z"}
                ]
              }
            }
          ]
        }
        """#
        let watchReadings = try WatchDiscoveryDecoder.decode(Data(watchDiscoverJSON.utf8))
        let reading = try XCTUnwrap(watchReadings.first)
        XCTAssertEqual(reading.outcomeName, "Yes")
        XCTAssertEqual(reading.renderedPercent, 59)
        XCTAssertEqual(reading.secondaryOutcomeName, "No")
        XCTAssertEqual(reading.secondaryRenderedPercent, 41)
        let discoverNow = Date(timeIntervalSince1970: 1_791_115_260)
        let discoverOCR = try renderAndOCR(
            WatchDiscoveryStoryContentView15205(reading: reading, now: discoverNow),
            width: 162,
            height: 197,
            colorScheme: .dark,
            padding: 6,
            dynamicType: .large,
            fileName: "15205-watch-discover-40mm.png"
        )
        let discoverJoined = discoverOCR.ax.joined(separator: " ") + " " + discoverOCR.ocr.joined(separator: " ")
        XCTAssertTrue(discoverJoined.contains("59%") && discoverJoined.contains("41%"), "Watch Discover missing both %: \(discoverOCR)")
        XCTAssertFalse(discoverOCR.ocr.contains { $0.contains("…") || $0.contains("...") }, "Watch Discover truncated at 40mm: \(discoverOCR.ocr)")
    }

    private func renderAndOCR<V: View>(
        _ content: V,
        width: CGFloat,
        height: CGFloat,
        colorScheme: ColorScheme,
        padding: CGFloat = 16,
        dynamicType: DynamicTypeSize = .large,
        fileName: String? = nil
    ) throws -> (ax: [String], ocr: [String]) {
        let wrapped = content
            .padding(padding)
            .frame(width: width, height: height, alignment: .topLeading)
            .background(colorScheme == .dark ? Color.black : Color.white)
            .environment(\.colorScheme, colorScheme)
            .environment(\.horizontalSizeClass, .compact)

        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = host.overrideUserInterfaceStyle
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        if let fileName, let dir = exportDir() {
            if let data = image.pngData() {
                try data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage), options: [:]).perform([req])
        let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return (DailyGameAXTreeCall227.strings(in: host), ocr)
    }
    #endif
}
