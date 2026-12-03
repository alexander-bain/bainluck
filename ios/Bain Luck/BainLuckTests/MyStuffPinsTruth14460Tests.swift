import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14460 — My Stuff Pinned slot truth on cold launch and unpin:
/// 1. Cold launch draws one slot per current server-confirmed pin and drops stale
///    cached pins removed on another device or before the update.
/// 2. Unpinning an event via `PinButton` / `PinManager.togglePin` closes its slot
///    immediately with zero empty box left behind.
@MainActor
final class MyStuffPinsTruth14460Tests: XCTestCase {

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "MyStuffPinsTruth14460.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func decodeJSON<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(type, from: Data(json.utf8))
    }

    private func makeDismissedChecklistStore(defaults: UserDefaults) -> FirstRunChecklistStore364A {
        let store = FirstRunChecklistStore364A(defaults: defaults)
        store.dismissFromMyStuff()
        return store
    }

    private func makePinnedEventDetail(
        id: Int,
        homeTeam: String,
        awayTeam: String,
        commenceTime: String = "2026-12-03T02:00:00Z"
    ) throws -> EventDetail {
        try decodeJSON(EventDetail.self, """
        {
          "id": \(id),
          "sport": "basketball_nba",
          "home_team": "\(homeTeam)",
          "away_team": "\(awayTeam)",
          "commence_time": "\(commenceTime)",
          "status": "scheduled",
          "current_odds": {"home_probability": 0.61, "away_probability": 0.39}
        }
        """)
    }

    private func makePinnedMarketDetail(id: Int = 9144603) throws -> FuturesMarketDetail {
        try decodeJSON(FuturesMarketDetail.self, """
        {
          "id": \(id),
          "name": "NBA MVP 2027",
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "open",
          "outcome_count": 2,
          "outcomes": [
            {"id": 1, "name": "Nikola Jokic", "probability": 0.42, "rendered_percent": 42},
            {"id": 2, "name": "Shai Gilgeous-Alexander", "probability": 0.31, "rendered_percent": 31}
          ]
        }
        """)
    }

    private func makeUpcomingCelticsEvent(id: Int = 1446099) throws -> FeedEventData {
        try decodeJSON(FeedEventData.self, """
        {
          "id": \(id),
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Miami Heat",
          "home_team": "Boston Celtics",
          "commence_time": "2026-12-03T04:00:00Z",
          "status": "scheduled",
          "current_odds": {"away_probability": 0.32, "home_probability": 0.68, "away_rendered_percent": 32, "home_rendered_percent": 68}
        }
        """)
    }

    private func makeEmptyDiscoverResponse() throws -> FeedResponse {
        try decodeJSON(FeedResponse.self, """
        {"items": [], "total": 0, "limit": 12, "offset": 0, "has_more": false}
        """)
    }

    #if os(iOS)

    private struct HostedHarness14460 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func pumpAndSnapshot(wait: TimeInterval = 0.03, loops: Int = 8) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(wait))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountHarness<V: View>(
        _ view: V,
        typeSize: DynamicTypeSize = .large,
        scheme: ColorScheme = .light,
        width: CGFloat = 390,
        height: CGFloat = 852
    ) -> HostedHarness14460 {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height),
            at: typeSize
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return HostedHarness14460(host: host, window: window, bounds: bounds)
    }

    private struct OCRBox14460 {
        let text: String
        let minYPoints: CGFloat
    }

    private func ocrBoxes(_ image: UIImage, canvasHeight: CGFloat = 852) throws -> [OCRBox14460] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            let top = (1.0 - obs.boundingBox.maxY) * canvasHeight
            return OCRBox14460(text: text, minYPoints: top)
        }
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["MYSTUFF_14460_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testColdLaunchDrawsOnlyServerConfirmedPinsAndDropsStaleCachedPins() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let currentEvent = try makePinnedEventDetail(id: 9144601, homeTeam: "Denver Nuggets", awayTeam: "Los Angeles Lakers")
        let staleRemovedEvent = try makePinnedEventDetail(id: 9144602, homeTeam: "Golden State Warriors", awayTeam: "San Antonio Spurs")
        let staleRemovedMarket = try makePinnedMarketDetail(id: 9144603)
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeEmptyDiscoverResponse()

        let defaults = makeIsolatedDefaults()
        let userID = "user-14460"
        defaults.set(try JSONEncoder().encode([currentEvent.id, staleRemovedEvent.id]), forKey: "bainluck_pins.user.\(userID).Events")
        defaults.set(try JSONEncoder().encode([staleRemovedMarket.id]), forKey: "bainluck_pins.user.\(userID).Futures")

        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: userID, authenticated: true),
            serverLoad: { PinsResponse(events: [currentEvent.id], futures: []) },
            serverSync: { _, _, _ in }
        )
        XCTAssertEqual(pinManager.loadState, .loading)
        XCTAssertEqual(pinManager.savedPins.count, 3)

        let pinContent = SavedPinContentViewModel { pin in
            if pin.value == currentEvent.id {
                return .event(FeedEventData(savedPinDetail: currentEvent))
            }
            if pin.value == staleRemovedEvent.id {
                return .event(FeedEventData(savedPinDetail: staleRemovedEvent))
            }
            return .market(FeedFuturesData(savedPinDetail: staleRemovedMarket))
        }

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(nextCeltics, true)])
            },
            discoverFetcher: { emptyDiscover },
            nowProvider: { sampleNow },
            coldOpenSettleWindow: 0.05
        )

        let harness = mountHarness(
            MyStuffView(landingVMForTest: landingVM, pinContentForTest: pinContent)
                .environment(\.followManager295A, followManager)
                .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
                .environmentObject(pinManager)
                .environmentObject(NavigationCoordinator())
                .environmentObject(AuthManager(restoreOnInit: false))
        )
        defer { harness.tearDown() }

        // While PinManager is still loading from the server, stale cached pins must not be committed or drawn.
        let loadingImg = harness.pumpAndSnapshot(loops: 6)
        let loadingBoxes = try ocrBoxes(loadingImg)
        XCTAssertNil(landingVM.committedPinnedPins, "Unconfirmed cached pins must not lock before server answers")
        XCTAssertFalse(loadingBoxes.contains { $0.text.contains("Warriors") || $0.text.contains("Spurs") })
        XCTAssertFalse(loadingBoxes.contains { $0.text.contains("NBA MVP") })

        // Server answers with only the 1 currently pinned game.
        await pinManager.loadPins()
        XCTAssertEqual(pinManager.loadState, .loaded)
        XCTAssertEqual(pinManager.savedPins, [SavedPin(type: "event", value: currentEvent.id)])

        var confirmedImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad || (landingVM.committedPinnedPins ?? []).isEmpty {
            try? await Task.sleep(for: .milliseconds(30))
            confirmedImg = harness.pumpAndSnapshot(loops: 4)
        }
        XCTAssertEqual(landingVM.committedPinnedPins, [SavedPin(type: "event", value: currentEvent.id)])

        let boxes = try ocrBoxes(confirmedImg)
        XCTAssertTrue(boxes.contains { $0.text.contains("Pinned") }, "Expected Pinned header in \(boxes.map(\.text))")
        XCTAssertTrue(boxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") },
                      "Expected server-confirmed pinned game in \(boxes.map(\.text))")
        XCTAssertFalse(boxes.contains { $0.text.contains("Warriors") || $0.text.contains("Spurs") },
                       "Removed game pin must not show on My Stuff")
        XCTAssertFalse(boxes.contains { $0.text.contains("NBA MVP") },
                       "Removed market pin must not show on My Stuff")
    }

    func testUnpinningEventClosesSlotWithNoEmptyBoxAndCapturesBeforeAfterLightRenders() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let firstPinned = try makePinnedEventDetail(id: 9144601, homeTeam: "Denver Nuggets", awayTeam: "Los Angeles Lakers")
        let secondPinned = try makePinnedEventDetail(id: 9144602, homeTeam: "Golden State Warriors", awayTeam: "San Antonio Spurs")
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeEmptyDiscoverResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "user-14460-unpin", authenticated: true),
            serverLoad: { PinsResponse(events: [firstPinned.id, secondPinned.id], futures: []) },
            serverSync: { _, _, _ in }
        )
        await pinManager.loadPins()

        let pinContent = SavedPinContentViewModel { pin in
            if pin.value == firstPinned.id {
                return .event(FeedEventData(savedPinDetail: firstPinned))
            }
            return .event(FeedEventData(savedPinDetail: secondPinned))
        }

        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(nextCeltics, true)])
            },
            discoverFetcher: { emptyDiscover },
            nowProvider: { sampleNow },
            coldOpenSettleWindow: 0.05
        )

        let harness = mountHarness(
            MyStuffView(landingVMForTest: landingVM, pinContentForTest: pinContent)
                .environment(\.followManager295A, followManager)
                .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
                .environmentObject(pinManager)
                .environmentObject(NavigationCoordinator())
                .environmentObject(AuthManager(restoreOnInit: false)),
            typeSize: .large,
            scheme: .light,
            width: 390,
            height: 852
        )
        defer { harness.tearDown() }

        var beforeImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad || pinContent.content.count < 2 {
            try? await Task.sleep(for: .milliseconds(30))
            beforeImg = harness.pumpAndSnapshot(loops: 4)
        }
        beforeImg = harness.pumpAndSnapshot(loops: 6)

        let beforeBoxes = try ocrBoxes(beforeImg)
        XCTAssertTrue(beforeBoxes.contains { $0.text.contains("Pinned") })
        XCTAssertTrue(beforeBoxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") })
        XCTAssertTrue(beforeBoxes.contains { $0.text.contains("Warriors") || $0.text.contains("Spurs") })
        let nextBeforeY = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Next for you") }?.minYPoints)

        if let outDir = renderOutDir() {
            try beforeImg.pngData()?.write(to: outDir.appendingPathComponent("before-14460-unpin-light-390.png"))
        }

        // Unpin the first game via the same PinManager path that PinButton triggers.
        let unpinTask = pinManager.togglePin(type: "event", id: firstPinned.id)
        await unpinTask?.value
        XCTAssertEqual(pinManager.savedPins, [SavedPin(type: "event", value: secondPinned.id)])

        var afterImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where (landingVM.committedPinnedPins ?? []).count != 1 {
            try? await Task.sleep(for: .milliseconds(25))
            afterImg = harness.pumpAndSnapshot(loops: 4)
        }
        afterImg = harness.pumpAndSnapshot(loops: 6)

        if let outDir = renderOutDir() {
            try afterImg.pngData()?.write(to: outDir.appendingPathComponent("after-14460-unpin-light-390.png"))
        }

        XCTAssertEqual(landingVM.committedPinnedPins, [SavedPin(type: "event", value: secondPinned.id)])
        let afterBoxes = try ocrBoxes(afterImg)
        XCTAssertFalse(afterBoxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") },
                       "Unpinned game must disappear immediately: \(afterBoxes.map(\.text))")
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Warriors") || $0.text.contains("Spurs") },
                      "Remaining pinned game must stay visible")
        let nextAfterY = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") }?.minYPoints)
        XCTAssertGreaterThan(
            nextBeforeY - nextAfterY,
            100.0,
            "Unpinning must close the 132pt event slot with no empty box left (\(nextBeforeY) -> \(nextAfterY))"
        )

        // Unpinning the last remaining game closes the Pinned section entirely.
        await pinManager.togglePin(type: "event", id: secondPinned.id)?.value
        let emptyImg = harness.pumpAndSnapshot(loops: 6)
        XCTAssertEqual(landingVM.committedPinnedPins, [])
        let emptyBoxes = try ocrBoxes(emptyImg)
        XCTAssertFalse(emptyBoxes.contains { $0.text.contains("Pinned") },
                       "Pinned section must collapse when the last pin is removed: \(emptyBoxes.map(\.text))")
    }
    #endif
}
