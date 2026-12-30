import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
#endif
@testable import Bain_Luck

/// #15292 — a next-team market's page links the second market for the same player,
/// in the website's words. Both directions: the line's words when the reply names a
/// second board, and no board at all when it names none.
@MainActor
final class RelatedNextTeamBoard15292Tests: XCTestCase {

    private func market(_ extra: String) throws -> FuturesMarketDetail {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FuturesMarketDetail.self, from: Data("""
        {"id": 888001, "name": "Jo Fairwater's Next Team", "market_type": "field", "status": "open",
         "source": "kalshi", "mutually_exclusive": true, "outcome_count": 3,
         "outcomes": [{"id": 1, "name": "Harbor Lanterns", "probability": 0.55},
                      {"id": 2, "name": "Ridge Foxes", "probability": 0.27},
                      {"id": 3, "name": "Lakeside Comets", "probability": 0.18}]\(extra)}
        """.utf8))
    }

    func testTheLineSaysWhenTheSecondBoardCloses() throws {
        let board = try XCTUnwrap(
            market(#", "related_board": {"id": 888002, "closes": "2020-07-31T00:00:00+00:00"}"#).relatedBoard)
        XCTAssertEqual(board.id, 888002)
        XCTAssertEqual(FuturesDetailView.relatedBoardLine15292(board),
                       "Related: a second board for this player, closing Jul 31, 2020.")
    }

    func testABoardWithNoClosingDateMakesNoDateUp() throws {
        let board = try XCTUnwrap(market(#", "related_board": {"id": 888002, "closes": null}"#).relatedBoard)
        XCTAssertEqual(FuturesDetailView.relatedBoardLine15292(board), "Related: a second board for this player.")
    }

    func testAMarketWithNoSecondBoardHasNone() throws {
        XCTAssertNil(try market("").relatedBoard)
    }

    #if DEBUG && canImport(UIKit)
    private final class StubStreamHandle15292: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    @MainActor
    private final class StubDetailClient15292: FuturesDetailProviding {
        let market: FuturesMarketDetail
        init(_ market: FuturesMarketDetail) { self.market = market }
        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { market }
    }

    /// The page has two bodies behind a release switch, and a line added to only one of
    /// them can be a line no reader sees. So the page is drawn with the switch as it ships.
    func testThePageReadersGetHasTheLineOnlyWhenThereIsASecondBoard() async throws {
        let with = try await wordsOnThePage(
            market(#", "related_board": {"id": 888002, "closes": "2020-07-31T00:00:00+00:00"}"#))
        XCTAssertTrue(with.contains { $0.contains("Harbor Lanterns") }, "the page did not draw: \(with)")
        XCTAssertTrue(
            with.contains { $0.contains("Related: a second board for this player, closing Jul 31, 2020.") },
            "the page has no Related line: \(with)")

        let without = try await wordsOnThePage(market(""))
        XCTAssertTrue(without.contains { $0.contains("Harbor Lanterns") }, "the page did not draw: \(without)")
        XCTAssertFalse(without.contains { $0.contains("Related:") }, "a line with nothing to open: \(without)")
    }

    private func wordsOnThePage(_ market: FuturesMarketDetail) async throws -> [String] {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let history = try decoder.decode(ProbabilityTimelineResponse.self, from: Data("""
        {"market_id": 888001, "market_name": "Jo Fairwater's Next Team", "hours": 168, "top": 0,
         "bucket_seconds": 3600, "timeline": [], "outcomes": []}
        """.utf8))
        let viewModel = FuturesDetailViewModel(
            marketId: market.id,
            client: StubDetailClient15292(market),
            makeStreamHandle: { _ in StubStreamHandle15292() }
        )
        await viewModel.load()

        let defaults = try XCTUnwrap(UserDefaults(suiteName: "RelatedNextTeamBoard15292Tests"))
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let page = NavigationStack {
            FuturesDetailView(
                marketId: market.id,
                viewModelForTest: viewModel,
                preloadedTimelineForTest: history
            )
        }
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)

        let size = CGSize(width: 390, height: 1020)
        let host = hostForMeasurement(page.frame(width: size.width, height: size.height))
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let window = UIWindow(frame: CGRect(origin: .zero, size: size))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            viewModel.setVisible(false)
        }

        var words: [String] = []
        for _ in 0..<40 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(50))
            words = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            if words.contains(where: { $0.contains("Harbor Lanterns") }) { break }
        }
        return words
    }
    #endif
}
