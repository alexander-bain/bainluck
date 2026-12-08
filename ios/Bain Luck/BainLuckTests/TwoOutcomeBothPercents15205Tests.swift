import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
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
        guard let raw = env["BUILDER_C_EXPORT_15205_DIR"] ?? env["SIMCTL_CHILD_BUILDER_C_EXPORT_15205_DIR"],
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
    }
    #endif
}
