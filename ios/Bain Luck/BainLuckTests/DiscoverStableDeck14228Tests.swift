import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14228: Discover cards keep their drawn seat, first-page order, and reserved
/// height across background updates until the reader explicitly pulls to refresh.
@MainActor
final class DiscoverStableDeck14228Tests: XCTestCase {
    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func futuresItem(_ id: Int, score: Int, name: String? = nil) throws -> FeedItem {
        let payload: [String: Any] = [
            "type": "futures",
            "score": score,
            "data": [
                "id": id,
                "name": name ?? "Will market \(id) happen in 2027?",
                "llm_sport_category": id.isMultiple(of: 2) ? "politics" : "economics",
                "status": "open",
                "top_outcomes": [
                    ["id": id * 10, "name": "Yes", "probability": 0.55]
                ]
            ]
        ]
        return try decoder().decode(FeedItem.self, from: JSONSerialization.data(withJSONObject: payload))
    }

    // MARK: - 1. Policy unit tests (auth restore, account isolation, machinery preview)

    func testStartupAuthResolutionDoesNotResetPaintedDeckWhileAccountChangeDoes() {
        let userA = DiscoverGuestFeedbackGate.AuthState.signedIn(userId: "user-a")
        let userB = DiscoverGuestFeedbackGate.AuthState.signedIn(userId: "user-b")

        // Before first paint, auth initialization may update epoch/ordering cleanly.
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: .resolving,
                current: userA,
                hasPaintedCards: false
            )
        )
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: .resolving,
                current: .signedOut,
                hasPaintedCards: false
            )
        )

        // Once cards are painted, startup `.resolving -> .signedIn` / `.signedOut` MUST NOT reshuffle.
        XCTAssertFalse(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: .resolving,
                current: userA,
                hasPaintedCards: true
            )
        )
        XCTAssertFalse(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: .resolving,
                current: .signedOut,
                hasPaintedCards: true
            )
        )
        XCTAssertFalse(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: userA,
                current: userA,
                hasPaintedCards: true
            )
        )

        // True logout or account switch resets immediately for account isolation.
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: userA,
                current: .signedOut,
                hasPaintedCards: true
            )
        )
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange(
                previous: userA,
                current: userB,
                hasPaintedCards: true
            )
        )
    }

    func testMachineryPreviewNeverPrependsOnceFeedIsPaintedUntilExplicitPullToRefresh() {
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview(
                hasPaintedFeedCards: false,
                isExplicitRefresh: false,
                currentlyDisplayedCount: 0
            )
        )
        XCTAssertFalse(
            DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview(
                hasPaintedFeedCards: true,
                isExplicitRefresh: false,
                currentlyDisplayedCount: 0
            )
        )
        XCTAssertFalse(
            DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview(
                hasPaintedFeedCards: true,
                isExplicitRefresh: false,
                currentlyDisplayedCount: 4
            )
        )
        XCTAssertTrue(
            DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview(
                hasPaintedFeedCards: true,
                isExplicitRefresh: true,
                currentlyDisplayedCount: 0
            )
        )

        struct DummyEntry: Equatable {
            let id: String
            let label: String
        }
        let existing = [DummyEntry(id: "a", label: "old-a"), DummyEntry(id: "b", label: "old-b")]
        let incoming = [
            DummyEntry(id: "new-head", label: "prepended"),
            DummyEntry(id: "b", label: "new-b"),
            DummyEntry(id: "a", label: "new-a")
        ]
        let updated = DiscoverDeckStabilityPolicy14228.updateMachineryPreviewInPlace(
            existing: existing,
            incoming: incoming,
            key: \.id
        )
        XCTAssertEqual(updated, [DummyEntry(id: "a", label: "new-a"), DummyEntry(id: "b", label: "new-b")])
    }

    // MARK: - 2. Both-directions guard on DiscoverView.resolveGroupedPresentation

    func testFirstPageOrderHoldsAcrossBackgroundUpdatesAndUpdatesOnExplicitPullToRefresh() throws {
        let anchor = Date(timeIntervalSince1970: 1_796_100_000)
        let first10 = try (1...10).map { try futuresItem(100 + $0, score: 100 - $0) }
        let page1 = DiscoverView.resolveGroupedPresentation(
            rawItems: first10,
            cached: nil,
            pullEpoch: 0,
            dismissVersion: 0,
            dismissedAt: [:],
            profile: nil,
            now: anchor
        )
        let firstPaintIds = page1.items.map(\.id)
        XCTAssertEqual(firstPaintIds.count, 10)

        // Background updates (reordered existing items + newly arrived higher-score item + refreshed titles)
        // when `pullEpoch` and `dismissVersion` stay unchanged (as startup `.resolving -> .signedIn` now guarantees).
        let updatedFirst10 = try (1...10).reversed().map {
            try futuresItem(100 + $0, score: 50 + $0, name: "Updated market \(100 + $0)?")
        }
        let higherScoredNewcomer = try futuresItem(999, score: 99, name: "Breaking market 999?")
        let afterBg1 = DiscoverView.resolveGroupedPresentation(
            rawItems: [higherScoredNewcomer] + updatedFirst10,
            cached: page1,
            pullEpoch: 0,
            dismissVersion: 0,
            dismissedAt: [:],
            profile: nil,
            now: anchor.addingTimeInterval(5)
        )
        XCTAssertEqual(
            Array(afterBg1.items.prefix(firstPaintIds.count)).map(\.id),
            firstPaintIds,
            "Background update must keep the drawn first page's seat order identical."
        )

        let anotherHigherNewcomer = try futuresItem(998, score: 98, name: "Second breaking market 998?")
        let afterBg2 = DiscoverView.resolveGroupedPresentation(
            rawItems: [anotherHigherNewcomer, higherScoredNewcomer] + updatedFirst10,
            cached: afterBg1,
            pullEpoch: 0,
            dismissVersion: 0,
            dismissedAt: [:],
            profile: nil,
            now: anchor.addingTimeInterval(15)
        )
        XCTAssertEqual(
            Array(afterBg2.items.prefix(firstPaintIds.count)).map(\.id),
            firstPaintIds,
            "Subsequent background updates must continue preserving drawn seats."
        )

        // Other direction: explicit pull-to-refresh bumps `pullEpoch` and brings the new order.
        let afterPullToRefresh = DiscoverView.resolveGroupedPresentation(
            rawItems: [anotherHigherNewcomer, higherScoredNewcomer] + updatedFirst10,
            cached: afterBg2,
            pullEpoch: 1,
            dismissVersion: 0,
            dismissedAt: [:],
            profile: nil,
            now: anchor.addingTimeInterval(20)
        )
        XCTAssertNotEqual(
            afterPullToRefresh.items.first?.id,
            firstPaintIds.first,
            "Explicit pull-to-refresh (`pullEpoch` bump) must still surface the newly ranked order."
        )
        XCTAssertTrue(
            Array(afterPullToRefresh.items.prefix(3)).map(\.id).contains("futures-999"),
            "Pull-to-refresh must admit the higher-scored fresh item into the new top order."
        )
    }

    // MARK: - 3. Hosted 390pt height reservation guard (no 173pt .failure collapse)

    private func measureCardHeight<V: View>(_ view: V, cardWidth: CGFloat = 358) -> CGFloat {
        let host = hostForMeasurement(view.frame(width: cardWidth), at: .large)
        host.view.frame = CGRect(x: 0, y: 0, width: cardWidth, height: 1400)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: cardWidth, height: 1400))
        window.rootViewController = host
        window.isHidden = false
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }
        let fitted = host.sizeThatFits(in: CGSize(width: cardWidth, height: UIView.layoutFittingExpandedSize.height))
        window.isHidden = true
        return fitted.height
    }

    func testMachineryCardHeroImageFailureKeepsReservedHeightAndNeverCollapses() throws {
        let cardWithImageJSON = """
        {
          "slug": "machinery-stable-hero-test",
          "form_id": "paired_stage_bars",
          "kicker": "Awards · Oscars",
          "title": "Oscars Best Picture",
          "subtitle": "99th Academy Awards",
          "section_count": 4,
          "footer": "",
          "image_url": "https://nonexistent.invalid/oscars-missing-hero.jpg"
        }
        """
        let cardNoImageJSON = """
        {
          "slug": "machinery-stable-no-hero-test",
          "form_id": "paired_stage_bars",
          "kicker": "Awards · Oscars",
          "title": "Oscars Best Picture",
          "subtitle": "99th Academy Awards",
          "section_count": 4,
          "footer": ""
        }
        """
        let cardWithImage = try decoder().decode(MachineryCardContract.self, from: Data(cardWithImageJSON.utf8))
        let cardNoImage = try decoder().decode(MachineryCardContract.self, from: Data(cardNoImageJSON.utf8))

        let renderer = UIGraphicsImageRenderer(size: CGSize(width: 400, height: 200))
        let preloaded = renderer.image { ctx in
            UIColor.systemBlue.setFill()
            ctx.fill(CGRect(x: 0, y: 0, width: 400, height: 200))
        }

        let noImageHeight = measureCardHeight(MachineryDiscoverCardView(card: cardNoImage))
        let preloadedHeight = measureCardHeight(
            MachineryDiscoverCardView(card: cardWithImage)
                .environment(\.machineryPreloadedImages12288, [
                    "https://nonexistent.invalid/oscars-missing-hero.jpg": preloaded
                ])
        )

        // Host with failing URL so AsyncImage enters .empty and then transitions to .failure.
        let host = hostForMeasurement(
            MachineryDiscoverCardView(card: cardWithImage).frame(width: 358),
            at: .large
        )
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 358, height: 1400))
        window.rootViewController = host
        window.isHidden = false
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }
        let initialEmptyHeight = host.sizeThatFits(
            in: CGSize(width: 358, height: UIView.layoutFittingExpandedSize.height)
        ).height
        RunLoop.main.run(until: Date().addingTimeInterval(0.35))
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }
        let asyncAfterFailHeight = host.sizeThatFits(
            in: CGSize(width: 358, height: UIView.layoutFittingExpandedSize.height)
        ).height
        window.isHidden = true

        XCTAssertGreaterThan(preloadedHeight - noImageHeight, 150, "Sanity check: 2:1 hero slot adds >150pt at 390pt width.")
        XCTAssertEqual(
            initialEmptyHeight,
            preloadedHeight,
            accuracy: 2.0,
            "First-paint loading AsyncImage hero must hold the full 2:1 reserved height (\(preloadedHeight)pt), not collapse to \(noImageHeight)pt."
        )
        XCTAssertEqual(
            asyncAfterFailHeight,
            initialEmptyHeight,
            accuracy: 1.0,
            "Failed AsyncImage hero must keep first-paint height (\(initialEmptyHeight)pt) with 0pt collapse."
        )
        XCTAssertEqual(
            asyncAfterFailHeight,
            preloadedHeight,
            accuracy: 2.0,
            "Failed/loading AsyncImage hero must hold the full 2:1 reserved height (\(preloadedHeight)pt), not collapse to \(noImageHeight)pt."
        )
    }

    // MARK: - 4. Source contract checks

    func testDiscoverAndMachinerySourcesKeepDeckStabilityWiring() throws {
        let testsDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let appRoot = testsDir.deletingLastPathComponent().appendingPathComponent("Bain Luck")
        let discoverSource = try String(
            contentsOf: appRoot.appendingPathComponent("Views/DiscoverView.swift"),
            encoding: .utf8
        )
        let machinerySource = try String(
            contentsOf: appRoot.appendingPathComponent("Components/GroupingMachineryViews12288.swift"),
            encoding: .utf8
        )

        XCTAssertTrue(discoverSource.contains("DiscoverDeckStabilityPolicy14228.shouldResetPaintedDeckOnAuthChange"))
        XCTAssertTrue(discoverSource.contains("DiscoverDeckStabilityPolicy14228.shouldAdoptMachineryPreview"))
        XCTAssertTrue(discoverSource.contains("await reloadMachineryPreviewIfAuthorized(isExplicitRefresh: true)"))
        XCTAssertTrue(discoverSource.contains(".accessibilityIdentifier(\"discover.ownerMachineryPreview\")"))

        let heroStart = try XCTUnwrap(machinerySource.range(of: "private func cardHeroImage(url: URL)"))
        let heroEnd = try XCTUnwrap(machinerySource.range(of: "private func fittedCardHeroFrame", range: heroStart.upperBound..<machinerySource.endIndex))
        let heroBody = String(machinerySource[heroStart.lowerBound..<heroEnd.lowerBound])
        XCTAssertFalse(
            heroBody.contains("EmptyView()"),
            "MachineryDiscoverCardView.cardHeroImage must keep fittedCardHeroFrame(nil) on .failure instead of collapsing to EmptyView()"
        )
    }
}
