import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// `#15189`: A rung marked `is_winner: true` prints `"Won"` (never `">99%"`) across every screen
/// that can show it (props/related futures, market detail page, followed/pinned lists, Discover,
/// and Search), decided by the single helper `FuturesRungDisplay`.
@MainActor
final class FuturesWonRungConsistency15189Tests: XCTestCase {

    private nonisolated final class StubFuturesDetailClient: FuturesDetailProviding, @unchecked Sendable {
        let detail: FuturesMarketDetail
        init(detail: FuturesMarketDetail) { self.detail = detail }
        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { detail }
    }

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    func testFuturesRungDisplaySingleDecisionRules() {
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: true,
                resolutionSource: "api_settlement",
                marketResolved: false,
                probability: 1.0
            ),
            .won
        )
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: true,
                resolutionSource: nil,
                marketResolved: false,
                probability: 1.0
            )?.text,
            "Won"
        )
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: false,
                resolutionSource: "api_settlement",
                marketResolved: true,
                probability: 0.0
            )?.text,
            "Lost"
        )
        // Resolved market with isWinner == false and nil/empty resolution_source must NOT print "Lost"
        // (keeps prior percent display unless a real non-retracted source backed the grade).
        XCTAssertEqual(
            FuturesRungDisplay.verdict(
                isWinner: false,
                resolutionSource: nil,
                marketResolved: true
            ),
            nil
        )
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: false,
                resolutionSource: nil,
                marketResolved: true,
                probability: 0.04
            ),
            .percent("4%")
        )
        XCTAssertEqual(
            FuturesRungDisplay.verdict(
                isWinner: false,
                resolutionSource: "   ",
                marketResolved: true
            ),
            nil
        )
        // Open market default false stays numeric percent.
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: false,
                resolutionSource: nil,
                marketResolved: false,
                probability: 0.42
            ),
            .percent("42%")
        )
        // Retracted grade withholds verdict cleanly.
        XCTAssertEqual(
            FuturesRungDisplay.value(
                isWinner: true,
                resolutionSource: OutcomeVerdict.retractedResolutionSource,
                marketResolved: true,
                probability: 1.0
            ),
            .percent(">99%")
        )
    }

    #if canImport(UIKit)
    override class func setUp() { super.setUp(); setAutomation(true) }
    override class func tearDown() { setAutomation(false); super.tearDown() }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func exportDir() -> URL? {
        let env = ProcessInfo.processInfo.environment
        guard let raw = env["BUILDER_C_EXPORT_15189_DIR"] ?? env["SIMCTL_CHILD_BUILDER_C_EXPORT_15189_DIR"],
              !raw.isEmpty else { return nil }
        let url = URL(fileURLWithPath: raw)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func renderAXStrings<V: View>(
        _ view: V,
        width: CGFloat = 390,
        height: CGFloat = 1000,
        fileName: String? = nil
    ) -> [String] {
        let suite = "FuturesWonRungConsistency15189.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        let pinManager = PinManager(defaults: defaults)
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = view
            .environmentObject(pinManager)
            .frame(width: width, height: height, alignment: .top)
            .background(Color.white)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
        let host = hostForMeasurement(wrapped, at: .large)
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
                try? data.write(to: dir.appendingPathComponent(fileName))
            }
        }
        return DailyGameAXTreeCall227.strings(in: host)
    }

    func testSameWonRungReadsWonAcrossAllRenderedSurfacesAt390ptLight() async throws {
        // Synthetic threshold market matching `/api/futures/58836202` shape (`status: "open"`, won lowest rung at 1.0).
        let feedJSON = """
        {
          "id": 991001,
          "name": "Pro Football: Jordan Rivera Regular Season Rushing Yards",
          "llm_sport_category": "football",
          "market_type": "threshold",
          "status": "open",
          "source": "kalshi",
          "outcome_count": 3,
          "top_outcomes": [
            {"id": 9910011, "name": "24.5+ rushing yards", "probability": 1.0, "rank": 1, "is_winner": true, "resolution_source": "api_settlement"},
            {"id": 9910012, "name": "224.5+ rushing yards", "probability": 0.91, "rank": 2, "is_winner": null},
            {"id": 9910013, "name": "424.5+ rushing yards", "probability": 0.04, "rank": 3, "is_winner": null}
          ],
          "matched_outcomes": [
            {"name": "24.5+ rushing yards", "probability": 1.0, "rank": 1, "is_winner": true, "resolution_source": "api_settlement"}
          ]
        }
        """
        let feedFutures = try decoder().decode(FeedFuturesData.self, from: Data(feedJSON.utf8))

        let detailJSON = """
        {
          "id": 991001,
          "name": "Pro Football: Jordan Rivera Regular Season Rushing Yards",
          "category": "football",
          "llm_sport_category": "football",
          "market_type": "threshold",
          "status": "open",
          "source": "kalshi",
          "outcomes": [
            {"id": 9910011, "name": "24.5+ rushing yards", "probability": 1.0, "rank": 1, "is_winner": true, "resolution_source": "api_settlement"},
            {"id": 9910012, "name": "224.5+ rushing yards", "probability": 0.91, "rank": 2, "is_winner": null},
            {"id": 9910013, "name": "424.5+ rushing yards", "probability": 0.04, "rank": 3, "is_winner": null}
          ]
        }
        """
        let detail = try decoder().decode(FuturesMarketDetail.self, from: Data(detailJSON.utf8))

        let relatedJSON = """
        {
          "market_id": 991001,
          "market_name": "Pro Football: Jordan Rivera Regular Season Rushing Yards",
          "outcome_id": 9910011,
          "outcome_name": "24.5+ rushing yards",
          "probability": 1.0,
          "is_winner": true,
          "resolution_source": "api_settlement"
        }
        """
        let related = try decoder().decode(RelatedFuture.self, from: Data(relatedJSON.utf8))

        let searchJSON = """
        {
          "id": 991001,
          "name": "Pro Football: Jordan Rivera Regular Season Rushing Yards",
          "status": "open",
          "source": "kalshi",
          "top_outcomes": [
            {"id": 9910011, "name": "24.5+ rushing yards", "probability": 1.0, "rank": 1, "is_winner": true, "resolution_source": "api_settlement"},
            {"id": 9910012, "name": "224.5+ rushing yards", "probability": 0.91, "rank": 2, "is_winner": null}
          ],
          "outcome_count": 2
        }
        """
        let searchMarket = try decoder().decode(SearchFuturesMarket.self, from: Data(searchJSON.utf8))

        let ungradedOpenJSON = """
        {
          "id": 991002,
          "name": "Pro Football: Jordan Rivera Regular Season Rushing Yards",
          "llm_sport_category": "football",
          "market_type": "threshold",
          "status": "open",
          "source": "kalshi",
          "outcome_count": 3,
          "top_outcomes": [
            {"id": 9910021, "name": "24.5+ rushing yards", "probability": 1.0, "rank": 1, "is_winner": null},
            {"id": 9910022, "name": "224.5+ rushing yards", "probability": 0.91, "rank": 2, "is_winner": null},
            {"id": 9910023, "name": "424.5+ rushing yards", "probability": 0.04, "rank": 3, "is_winner": null}
          ]
        }
        """
        let ungradedFutures = try decoder().decode(FeedFuturesData.self, from: Data(ungradedOpenJSON.utf8))

        // 1. Followed / Browse card (`FuturesCardView`): before (ungraded >99%) vs after (Won)
        do {
            let beforeStrings = renderAXStrings(
                FuturesCardView(futures: ungradedFutures).padding(),
                height: 360,
                fileName: "15189-futures-card-before-390.png"
            )
            XCTAssertTrue(beforeStrings.contains { $0.contains(">99%") }, "Ungraded 1.0 rung shows >99%: \(beforeStrings)")
            let strings = renderAXStrings(
                FuturesCardView(futures: feedFutures).padding(),
                height: 360,
                fileName: "15189-futures-card-after-390.png"
            )
            XCTAssertTrue(strings.contains { $0.contains("Won") }, "FuturesCardView must render Won: \(strings)")
            XCTAssertFalse(strings.contains { $0.contains(">99%") }, "FuturesCardView must never print >99%: \(strings)")
        }

        // 2. Discover Futures Card (`NativeFuturesDiscoverCard`)
        do {
            let strings = renderAXStrings(
                NativeFuturesDiscoverCard(
                    data: feedFutures,
                    feedContext: nil,
                    expandedContext: nil,
                    navigationPath: .constant(NavigationPath())
                )
                .padding(),
                height: 1100
            )
            XCTAssertTrue(strings.contains { $0.contains("Won") }, "NativeFuturesDiscoverCard must render Won: \(strings)")
            XCTAssertFalse(strings.contains { $0.contains(">99%") }, "NativeFuturesDiscoverCard must never print >99%: \(strings)")
        }

        // 3. My Stuff Team Futures Card (`MyTeamFuturesCard`) & Pinned Slot (`MyStuffPinnedSlotCard14337`)
        do {
            let matched = try XCTUnwrap(feedFutures.matchedOutcomes)
            let teamStrings = renderAXStrings(MyTeamFuturesCard(futures: feedFutures, matchedOutcomes: matched).padding())
            XCTAssertTrue(teamStrings.contains { $0.contains("Won") }, "MyTeamFuturesCard must render Won: \(teamStrings)")
            XCTAssertFalse(teamStrings.contains { $0.contains(">99%") }, "MyTeamFuturesCard must never print >99%: \(teamStrings)")

            _ = renderAXStrings(
                MyStuffPinnedSlotCard14337(
                    pin: SavedPin(type: "future", value: 991002),
                    state: .market(ungradedFutures),
                    cardSurface: Color.white,
                    cardBorder: Color.gray.opacity(0.2),
                    onOpenEvent: { _ in },
                    onOpenMarket: { _ in },
                    onRetry: {},
                    onRemove: {}
                )
                .padding(),
                height: 300,
                fileName: "15189-pinned-slot-before-390.png"
            )

            let pinStrings = renderAXStrings(
                MyStuffPinnedSlotCard14337(
                    pin: SavedPin(type: "future", value: 991001),
                    state: .market(feedFutures),
                    cardSurface: Color.white,
                    cardBorder: Color.gray.opacity(0.2),
                    onOpenEvent: { _ in },
                    onOpenMarket: { _ in },
                    onRetry: {},
                    onRemove: {}
                )
                .padding(),
                height: 300,
                fileName: "15189-pinned-slot-after-390.png"
            )
            XCTAssertTrue(pinStrings.contains { $0.contains("Won") }, "MyStuffPinnedSlotCard14337 must render Won: \(pinStrings)")
            XCTAssertFalse(pinStrings.contains { $0.contains(">99%") }, "MyStuffPinnedSlotCard14337 must never print >99%: \(pinStrings)")
        }

        // 4. Related futures / props text helpers (`RelatedFuturesView`)
        XCTAssertEqual(settledProbabilityText(related), "Won")
        XCTAssertEqual(relatedFutureDisplayText(related), "Won")

        // 5. Market Detail page (`FuturesDetailView`)
        do {
            let vm = FuturesDetailViewModel(
                marketId: 991001,
                client: StubFuturesDetailClient(detail: detail)
            )
            await vm.load()
            let detailStrings = renderAXStrings(
                NavigationStack {
                    FuturesDetailView(marketId: 991001, viewModelForTest: vm)
                },
                height: 1200
            )
            XCTAssertTrue(detailStrings.contains { $0.contains("Won") }, "FuturesDetailView must render Won: \(detailStrings)")
            XCTAssertFalse(detailStrings.contains { $0.contains(">99%") }, "FuturesDetailView must never print >99%: \(detailStrings)")
        }

        // 6. Search row (`SearchOutcome.verdict`)
        let searchLeader = try XCTUnwrap(searchMarket.topOutcomes?.first)
        XCTAssertEqual(searchLeader.verdict(in: searchMarket)?.label, "Won")
    }
    #endif
}
