import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14337 — My Stuff Pinned first-frame stability & class-level section ordering guard:
/// 1. Cold open with saved pins reserves Pinned's exact slots on Frame 1 (`0.0 pt` shift below).
/// 2. Same hold holds when pin content is slow (5 seconds) and when it fails / is gone.
/// 3. Same holds on return to the My Stuff tab and on pull-to-refresh.
/// 4. Class guard prevents any My Stuff section (`Pinned`, `Live now`, `Moved`, banners) from
///    inserting above content that is already on screen.
@MainActor
final class MyStuffPinnedStability14337Tests: XCTestCase {

    // MARK: - Helpers

    private final class AsyncGate14337: @unchecked Sendable {
        private let lock = NSLock()
        private var opened = false
        private var continuations: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            await withCheckedContinuation { cont in
                lock.lock()
                if opened {
                    lock.unlock()
                    cont.resume()
                    return
                }
                continuations.append(cont)
                lock.unlock()
            }
        }

        func open() {
            lock.lock()
            opened = true
            let pending = continuations
            continuations.removeAll()
            lock.unlock()
            for cont in pending {
                cont.resume()
            }
        }
    }

    private final class FlagBox14337: @unchecked Sendable {
        private let lock = NSLock()
        private var value: Bool

        init(_ initial: Bool = false) {
            self.value = initial
        }

        func get() -> Bool {
            lock.lock()
            defer { lock.unlock() }
            return value
        }

        func set(_ newValue: Bool) {
            lock.lock()
            value = newValue
            lock.unlock()
        }
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "MyStuffPinnedStability14337.\(UUID().uuidString)"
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

    private func makePinnedEventDetail(id: Int = 9143371) throws -> EventDetail {
        try decodeJSON(EventDetail.self, """
        {
          "id": \(id),
          "sport": "basketball_nba",
          "home_team": "Denver Nuggets",
          "away_team": "Los Angeles Lakers",
          "commence_time": "2026-12-03T02:00:00Z",
          "status": "scheduled",
          "current_odds": {"home_probability": 0.61, "away_probability": 0.39}
        }
        """)
    }

    private func makePinnedMarketDetail(id: Int = 9143372) throws -> FuturesMarketDetail {
        try decodeJSON(FuturesMarketDetail.self, """
        {
          "id": \(id),
          "name": "NBA Championship 2027",
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "open",
          "outcome_count": 3,
          "outcomes": [
            {"id": 1, "name": "Boston Celtics", "probability": 0.28, "rendered_percent": 28},
            {"id": 2, "name": "Oklahoma City Thunder", "probability": 0.24, "rendered_percent": 24},
            {"id": 3, "name": "Denver Nuggets", "probability": 0.14, "rendered_percent": 14}
          ]
        }
        """)
    }

    private func makeUpcomingCelticsEvent(id: Int = 1433701) throws -> FeedEventData {
        try decodeJSON(FeedEventData.self, """
        {
          "id": \(id),
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Miami Heat",
          "home_team": "Boston Celtics",
          "commence_time": "2026-12-03T00:30:00Z",
          "status": "scheduled",
          "current_odds": {"away_probability": 0.32, "home_probability": 0.68, "away_rendered_percent": 32, "home_rendered_percent": 68}
        }
        """)
    }

    private func makeLiveKnicksEvent(id: Int = 1433702) throws -> FeedEventData {
        try decodeJSON(FeedEventData.self, """
        {
          "id": \(id),
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Philadelphia 76ers",
          "home_team": "New York Knicks",
          "commence_time": "2026-12-02T23:00:00Z",
          "status": "live",
          "home_score": 88,
          "away_score": 82,
          "espn": {"period": "Q3", "game_clock": "4:15"},
          "current_odds": {"away_probability": 0.36, "home_probability": 0.64}
        }
        """)
    }

    private func makeDiscoverFeedResponse(itemsJSON: String = "[]") throws -> FeedResponse {
        try decodeJSON(FeedResponse.self, """
        {"items": \(itemsJSON), "total": 1, "limit": 12, "offset": 0, "has_more": false}
        """)
    }

    // MARK: - 1. Unit Tests for Class-Level Stability Guard

    func testClassStabilityGuardBlocksAnySectionAboveCommittedContent() {
        var guardState = MyStuffSectionStabilityGuard14337()

        // Empty state permits reserving initial frame-1 slots.
        XCTAssertTrue(guardState.canDisplayAtNaturalPosition(.pinned))
        guardState.reserveInitialSlots([.topStrip, .nextForYou, .fromDiscover])

        // Re-evaluating already committed sections is allowed; inserting ABOVE lowest is blocked.
        XCTAssertTrue(guardState.canDisplayAtNaturalPosition(.topStrip))
        XCTAssertTrue(guardState.canDisplayAtNaturalPosition(.nextForYou))
        XCTAssertTrue(guardState.canDisplayAtNaturalPosition(.fromDiscover))

        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.checklistBanner))
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.pinned))
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.loadErrorBanner))
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.teamFuturesBanner))
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.liveNow))
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.moved))

        let admitted = guardState.admit([.pinned, .loadErrorBanner, .liveNow, .nextForYou, .moved, .fromDiscover])
        XCTAssertEqual(admitted, [.nextForYou, .fromDiscover])

        // Cold open with Pinned reserved first admits sections strictly below Pinned later.
        guardState.resetForFreshPresentation()
        guardState.reserveInitialSlots([.topStrip, .pinned])
        XCTAssertEqual(guardState.lowestCommittedSection, .pinned)
        let afterSettle = guardState.admit([.liveNow, .nextForYou, .fromDiscover])
        XCTAssertEqual(afterSettle, [.liveNow, .nextForYou, .fromDiscover])
        XCTAssertFalse(guardState.canDisplayAtNaturalPosition(.moved))
    }

    #if os(iOS)

    private struct HostedHarness14337 {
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
    ) -> HostedHarness14337 {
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
        return HostedHarness14337(host: host, window: window, bounds: bounds)
    }

    private struct OCRBox14337 {
        let text: String
        let minYPoints: CGFloat
        let maxYPoints: CGFloat
    }

    private func ocrBoxes(_ image: UIImage, canvasHeight: CGFloat = 852) throws -> [OCRBox14337] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            let top = (1.0 - obs.boundingBox.maxY) * canvasHeight
            let bottom = (1.0 - obs.boundingBox.minY) * canvasHeight
            return OCRBox14337(text: text, minYPoints: top, maxYPoints: bottom)
        }
    }

    private func assertBandPixelsStationary(
        _ before: UIImage,
        _ after: UIImage,
        topPoints: CGFloat,
        bandHeightPoints: CGFloat = 68,
        canvasHeightPoints: CGFloat = 852,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        let cgBefore = try XCTUnwrap(before.cgImage, file: file, line: line)
        let cgAfter = try XCTUnwrap(after.cgImage, file: file, line: line)
        XCTAssertEqual(cgBefore.width, cgAfter.width, file: file, line: line)
        XCTAssertEqual(cgBefore.height, cgAfter.height, file: file, line: line)

        let scale = CGFloat(cgBefore.height) / canvasHeightPoints
        let y0 = max(0, Int((topPoints * scale).rounded(.down)))
        let y1 = min(cgBefore.height, Int(((topPoints + bandHeightPoints) * scale).rounded(.down)))
        let rect = CGRect(x: 0, y: y0, width: cgBefore.width, height: max(1, y1 - y0))
        let cropBefore = try XCTUnwrap(cgBefore.cropping(to: rect), file: file, line: line)
        let cropAfter = try XCTUnwrap(cgAfter.cropping(to: rect), file: file, line: line)

        let dataBefore = try XCTUnwrap(UIImage(cgImage: cropBefore).pngData(), file: file, line: line)
        let dataAfter = try XCTUnwrap(UIImage(cgImage: cropAfter).pngData(), file: file, line: line)
        XCTAssertEqual(dataBefore, dataAfter, "Rendered pixels below Pinned shifted within band \(rect)", file: file, line: line)
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BUILDER_C_RENDER_14337_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    // MARK: - 2. Cold Open With Saved Pins (Frame 1 Reserve + 0 pt Shift)

    func testColdOpenWithSavedPinsReservesPinnedOnFrame1AndMovesFirstCardBelowZeroPoints() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let pinnedEvent = try makePinnedEventDetail()
        let pinnedMarket = try makePinnedMarketDetail()
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pinManager.togglePin(type: "event", id: pinnedEvent.id)
        pinManager.togglePin(type: "future", id: pinnedMarket.id)
        XCTAssertEqual(pinManager.savedPins.count, 2)

        let pinGate = AsyncGate14337()
        let pinContent = SavedPinContentViewModel { pin in
            await pinGate.wait()
            if pin.type == "event" {
                return .event(FeedEventData(savedPinDetail: pinnedEvent))
            }
            return .market(FeedFuturesData(savedPinDetail: pinnedMarket))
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

        let checklistStore = makeDismissedChecklistStore(defaults: defaults)
        let view = MyStuffView(landingVMForTest: landingVM, pinContentForTest: pinContent)
            .environment(\.followManager295A, followManager)
            .environment(\.firstRunChecklistStore364A, checklistStore)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())
            .environmentObject(AuthManager(restoreOnInit: false))

        let harness = mountHarness(view, typeSize: .large, scheme: .light, width: 390, height: 852)
        defer { harness.tearDown() }

        // Pump until landing settles WHILE pinContent is still pending behind `pinGate`.
        var beforeImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(30))
            beforeImg = harness.pumpAndSnapshot(loops: 4)
        }
        XCTAssertTrue(landingVM.hasSettledInitialLoad)
        XCTAssertTrue(pinContent.content.isEmpty, "Pin reads must still be pending for the before snapshot")

        let beforeBoxes = try ocrBoxes(beforeImg)
        XCTAssertTrue(beforeBoxes.contains { $0.text.contains("Pinned") }, "Pinned section must draw on frame 1")
        let nextHeaderBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Next for you") })
        let firstCardUnderBefore = try XCTUnwrap(
            beforeBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderBefore.minYPoints },
            "Expected first card under Pinned in \(beforeBoxes.map(\.text))"
        )

        // Release pin content and verify Pinned populates in-place with 0 pt shift below.
        pinGate.open()
        for _ in 0..<25 where pinContent.content.count < 2 {
            try? await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertEqual(pinContent.content.count, 2)
        let afterImg = harness.pumpAndSnapshot()
        let afterBoxes = try ocrBoxes(afterImg)

        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") },
                      "Expected loaded pinned game inside Pinned: \(afterBoxes.map(\.text))")
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("NBA Championship") },
                      "Expected loaded pinned market inside Pinned: \(afterBoxes.map(\.text))")
        XCTAssertFalse(afterBoxes.contains { $0.text.contains("…") }, "Unexpected ellipsis truncation in \(afterBoxes.map(\.text))")

        let nextHeaderAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        let firstCardUnderAfter = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderAfter.minYPoints }
        )

        XCTAssertLessThan(
            abs(nextHeaderAfter.minYPoints - nextHeaderBefore.minYPoints),
            1.0,
            "Next for you header moved from \(nextHeaderBefore.minYPoints) to \(nextHeaderAfter.minYPoints)"
        )
        XCTAssertLessThan(
            abs(firstCardUnderAfter.minYPoints - firstCardUnderBefore.minYPoints),
            1.0,
            "First card under Pinned moved from \(firstCardUnderBefore.minYPoints) to \(firstCardUnderAfter.minYPoints)"
        )
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 68
        )

        if let outDir = renderOutDir() {
            try beforeImg.pngData()?.write(to: outDir.appendingPathComponent("after-14337-cold-before-large-light-390.png"))
            try afterImg.pngData()?.write(to: outDir.appendingPathComponent("after-14337-cold-after-large-light-390.png"))

            let darkHarness = mountHarness(
                MyStuffView(landingVMForTest: landingVM, pinContentForTest: pinContent)
                    .environment(\.followManager295A, followManager)
                    .environment(\.firstRunChecklistStore364A, checklistStore)
                    .environmentObject(pinManager)
                    .environmentObject(NavigationCoordinator())
                    .environmentObject(AuthManager(restoreOnInit: false)),
                typeSize: .large,
                scheme: .dark,
                width: 390,
                height: 852
            )
            defer { darkHarness.tearDown() }
            try darkHarness.pumpAndSnapshot().pngData()?.write(to: outDir.appendingPathComponent("after-14337-cold-after-large-dark-390.png"))

            // Large standard text size (.xxxLarge, per Call 91 1:38 PM PT) — light & dark + 0 pt check.
            let xxxHarnessLight = mountHarness(
                MyStuffView(
                    landingVMForTest: MyStuffLandingViewModel295A(
                        defaults: makeIsolatedDefaults(),
                        preloaded: MyStuffLandingViewModel295A.PreloadedSnapshot(
                            pinnedPins: pinManager.savedPins,
                            nextEvents: [(nextCeltics, true)]
                        )
                    ),
                    pinContentForTest: pinContent
                )
                    .environment(\.followManager295A, followManager)
                    .environment(\.firstRunChecklistStore364A, checklistStore)
                    .environmentObject(pinManager)
                    .environmentObject(NavigationCoordinator())
                    .environmentObject(AuthManager(restoreOnInit: false)),
                typeSize: .xxxLarge,
                scheme: .light,
                width: 390,
                height: 1120
            )
            defer { xxxHarnessLight.tearDown() }
            let xxxLightImg = xxxHarnessLight.pumpAndSnapshot()
            let xxxOCR = try ocrBoxes(xxxLightImg, canvasHeight: 1120)
            XCTAssertTrue(xxxOCR.contains { $0.text.contains("Pinned") })
            XCTAssertTrue(xxxOCR.contains { $0.text.contains("68%") || $0.text.contains("28%") })
            try xxxLightImg.pngData()?.write(to: outDir.appendingPathComponent("after-14337-cold-after-xxxLarge-light-390.png"))

            let xxxHarnessDark = mountHarness(
                MyStuffView(
                    landingVMForTest: MyStuffLandingViewModel295A(
                        defaults: makeIsolatedDefaults(),
                        preloaded: MyStuffLandingViewModel295A.PreloadedSnapshot(
                            pinnedPins: pinManager.savedPins,
                            nextEvents: [(nextCeltics, true)]
                        )
                    ),
                    pinContentForTest: pinContent
                )
                    .environment(\.followManager295A, followManager)
                    .environment(\.firstRunChecklistStore364A, checklistStore)
                    .environmentObject(pinManager)
                    .environmentObject(NavigationCoordinator())
                    .environmentObject(AuthManager(restoreOnInit: false)),
                typeSize: .xxxLarge,
                scheme: .dark,
                width: 390,
                height: 1120
            )
            defer { xxxHarnessDark.tearDown() }
            try xxxHarnessDark.pumpAndSnapshot().pngData()?.write(to: outDir.appendingPathComponent("after-14337-cold-after-xxxLarge-dark-390.png"))

            // Spot-check .accessibility5 for cut-off numbers / unreachable controls (Call 91).
            let ax5Harness = mountHarness(
                MyStuffView(
                    landingVMForTest: MyStuffLandingViewModel295A(
                        defaults: makeIsolatedDefaults(),
                        preloaded: MyStuffLandingViewModel295A.PreloadedSnapshot(
                            pinnedPins: pinManager.savedPins,
                            nextEvents: [(nextCeltics, true)]
                        )
                    ),
                    pinContentForTest: pinContent
                )
                    .environment(\.followManager295A, followManager)
                    .environment(\.firstRunChecklistStore364A, checklistStore)
                    .environmentObject(pinManager)
                    .environmentObject(NavigationCoordinator())
                    .environmentObject(AuthManager(restoreOnInit: false)),
                typeSize: .accessibility5,
                scheme: .light,
                width: 390,
                height: 1350
            )
            defer { ax5Harness.tearDown() }
            let ax5OCR = try ocrBoxes(ax5Harness.pumpAndSnapshot(), canvasHeight: 1350)
            XCTAssertTrue(ax5OCR.contains { $0.text.contains("Pinned") })
            XCTAssertTrue(ax5OCR.contains { $0.text.contains("61%") || $0.text.contains("28%") },
                          "Numbers must not be cut off at .accessibility5: \(ax5OCR.map(\.text))")
        }
    }

    // MARK: - 3. Slow 5-Second Pin Load & Failed Pin Load

    func testSlow5SecondPinLoadMovesFirstCardBelowZeroPoints() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let pinnedEvent = try makePinnedEventDetail()
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pinManager.togglePin(type: "event", id: pinnedEvent.id)

        let pinContent = SavedPinContentViewModel { _ in
            try? await Task.sleep(for: .seconds(5))
            return .event(FeedEventData(savedPinDetail: pinnedEvent))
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

        let started = Date()
        var beforeImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            beforeImg = harness.pumpAndSnapshot(loops: 4)
        }
        XCTAssertLessThan(Date().timeIntervalSince(started), 1.5, "Cold open must draw before slow 5s pin load completes")
        XCTAssertTrue(pinContent.content.isEmpty)

        let beforeBoxes = try ocrBoxes(beforeImg)
        let nextHeaderBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Next for you") })
        let cardBefore = try XCTUnwrap(
            beforeBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderBefore.minYPoints }
        )

        // Wait for the real 5-second pin read to finish and populate.
        let deadline = Date().addingTimeInterval(7.0)
        while pinContent.content.isEmpty && Date() < deadline {
            try? await Task.sleep(for: .milliseconds(100))
            _ = harness.pumpAndSnapshot(loops: 2)
        }
        XCTAssertEqual(pinContent.content.count, 1)

        let afterImg = harness.pumpAndSnapshot()
        let afterBoxes = try ocrBoxes(afterImg)
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") })
        let nextHeaderAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        let cardAfter = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderAfter.minYPoints }
        )
        XCTAssertLessThan(abs(cardAfter.minYPoints - cardBefore.minYPoints), 1.0)
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 68
        )
    }

    func testFailedAndUnavailablePinLoadMoveFirstCardBelowZeroPoints() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pinManager.togglePin(type: "event", id: 9143371)
        pinManager.togglePin(type: "future", id: 9143372)

        let pinGate = AsyncGate14337()
        let pinContent = SavedPinContentViewModel { pin in
            await pinGate.wait()
            return pin.type == "event" ? .failed : .unavailable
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

        var beforeImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            beforeImg = harness.pumpAndSnapshot(loops: 4)
        }
        let beforeBoxes = try ocrBoxes(beforeImg)
        let nextHeaderBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Next for you") })
        let cardBefore = try XCTUnwrap(
            beforeBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderBefore.minYPoints }
        )

        pinGate.open()
        for _ in 0..<25 where pinContent.content.count < 2 {
            try? await Task.sleep(for: .milliseconds(30))
        }
        let afterImg = harness.pumpAndSnapshot()
        let afterBoxes = try ocrBoxes(afterImg)
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Couldn't load this pin.") })
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Try again") })
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Remove") })

        let nextHeaderAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        let cardAfter = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderAfter.minYPoints }
        )
        XCTAssertLessThan(abs(cardAfter.minYPoints - cardBefore.minYPoints), 1.0)
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 68
        )

        if let outDir = renderOutDir() {
            try afterImg.pngData()?.write(to: outDir.appendingPathComponent("after-14337-failed-large-light-390.png"))
        }
    }

    // MARK: - 4. Return to Tab & Pull-to-Refresh Hold Zero Shift

    func testReturnToTabAndPullToRefreshMoveFirstCardBelowZeroPoints() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let pinnedEvent = try makePinnedEventDetail()
        let nextCeltics = try makeUpcomingCelticsEvent()
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pinManager.togglePin(type: "event", id: pinnedEvent.id)

        let pinGate = AsyncGate14337()
        let refreshGate = AsyncGate14337()
        let waitForRefreshGate = FlagBox14337(false)
        let pinContent = SavedPinContentViewModel { _ in
            if waitForRefreshGate.get() {
                await refreshGate.wait()
            } else {
                await pinGate.wait()
            }
            return .event(FeedEventData(savedPinDetail: pinnedEvent))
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
        let nav = NavigationCoordinator()
        nav.selectedTab = .myStuff

        let tabContainer = TabView(selection: Binding(get: { nav.selectedTab }, set: { nav.selectedTab = $0 })) {
            MyStuffView(landingVMForTest: landingVM, pinContentForTest: pinContent)
                .tag(AppTab.myStuff)
                .tabItem { Label("My Stuff", systemImage: "person.fill") }
            Text("Discover Placeholder")
                .tag(AppTab.discover)
                .tabItem { Label("Discover", systemImage: "safari") }
        }
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
        .environmentObject(pinManager)
        .environmentObject(nav)
        .environmentObject(AuthManager(restoreOnInit: false))

        let harness = mountHarness(tabContainer)
        defer { harness.tearDown() }

        var settledBeforePinImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            settledBeforePinImg = harness.pumpAndSnapshot(loops: 4)
        }
        let baselineBoxes = try ocrBoxes(settledBeforePinImg)
        let baselineNextHeader = try XCTUnwrap(baselineBoxes.first { $0.text.contains("Next for you") })
        let baselineCardY = try XCTUnwrap(
            baselineBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > baselineNextHeader.minYPoints }?.minYPoints
        )

        // Return to tab while pin lookup resolves -> 0 pt shift on return and post-resolution.
        nav.selectedTab = .discover
        _ = harness.pumpAndSnapshot(loops: 4)
        nav.selectedTab = .myStuff
        let returnBeforeImg = harness.pumpAndSnapshot()
        let returnBeforePinBoxes = try ocrBoxes(returnBeforeImg)
        let returnBeforeY = try XCTUnwrap(
            returnBeforePinBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > baselineNextHeader.minYPoints - 4 }?.minYPoints
        )
        XCTAssertLessThan(abs(returnBeforeY - baselineCardY), 1.0)

        pinGate.open()
        for _ in 0..<25 where pinContent.content.isEmpty {
            try? await Task.sleep(for: .milliseconds(25))
        }
        let returnAfterImg = harness.pumpAndSnapshot()
        let returnAfterPinBoxes = try ocrBoxes(returnAfterImg)
        XCTAssertTrue(returnAfterPinBoxes.contains { $0.text.contains("Nuggets") || $0.text.contains("Lakers") })
        let returnAfterY = try XCTUnwrap(
            returnAfterPinBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > baselineNextHeader.minYPoints - 4 }?.minYPoints
        )
        XCTAssertLessThan(abs(returnAfterY - baselineCardY), 1.0)
        try assertBandPixelsStationary(
            returnBeforeImg,
            returnAfterImg,
            topPoints: baselineNextHeader.minYPoints - 2,
            bandHeightPoints: 68
        )

        // Pull-to-refresh on the live view's pinContent + landingVM -> 0 pt shift during & after.
        waitForRefreshGate.set(true)
        let pullTask = Task {
            let lockedPins = landingVM.committedPinnedPins ?? pinManager.savedPins
            async let reloaded: Void = pinContent.load(lockedPins, refresh: true)
            await landingVM.refresh(
                followedSubjects: followManager.subjects,
                savedPins: lockedPins,
                pinContent: pinContent.content,
                signedInItems: [],
                signedInTeamFutures: nil,
                userInitiated: true
            )
            await reloaded
        }
        let duringImg = harness.pumpAndSnapshot(loops: 5)
        let duringBoxes = try ocrBoxes(duringImg)
        let duringY = try XCTUnwrap(
            duringBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > baselineNextHeader.minYPoints - 4 }?.minYPoints
        )
        XCTAssertLessThan(abs(duringY - baselineCardY), 1.0)

        refreshGate.open()
        await pullTask.value
        let postRefreshImg = harness.pumpAndSnapshot()
        let postRefreshBoxes = try ocrBoxes(postRefreshImg)
        let postRefreshY = try XCTUnwrap(
            postRefreshBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > baselineNextHeader.minYPoints - 4 }?.minYPoints
        )
        XCTAssertLessThan(abs(postRefreshY - baselineCardY), 1.0)
        try assertBandPixelsStationary(
            returnAfterImg,
            postRefreshImg,
            topPoints: baselineNextHeader.minYPoints - 2,
            bandHeightPoints: 68
        )
    }

    // MARK: - 5. End-to-End Class Guard on Rendered 390pt My Stuff

    func testNoSectionAppearsAboveAlreadyRenderedContentOnMyStuff() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let nextCeltics = try makeUpcomingCelticsEvent()
        let liveKnicks = try makeLiveKnicksEvent()
        let pinnedEvent = try makePinnedEventDetail()
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel { _ in .event(FeedEventData(savedPinDetail: pinnedEvent)) }

        let includeLateLiveGame = FlagBox14337(false)
        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                let events = includeLateLiveGame.get()
                    ? [(nextCeltics, true), (liveKnicks, true)]
                    : [(nextCeltics, true)]
                return MyStuffLandingViewModel295A.HydratedSubjectPack(events: events)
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

        var settledImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            settledImg = harness.pumpAndSnapshot(loops: 4)
        }

        let initialBoxes = try ocrBoxes(settledImg)
        let nextHeaderBefore = try XCTUnwrap(initialBoxes.first { $0.text.contains("Next for you") })
        let cardBefore = try XCTUnwrap(
            initialBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderBefore.minYPoints }
        )

        // Now simulate late arrivals AFTER Next for you is already drawn:
        // (1) background server pin arrives, (2) refresh discovers Live now, (3) team-futures fails late.
        pinManager.togglePin(type: "event", id: pinnedEvent.id)
        await pinContent.load(pinManager.savedPins)
        includeLateLiveGame.set(true)
        await landingVM.refresh(
            followedSubjects: followManager.subjects,
            savedPins: landingVM.committedPinnedPins ?? pinManager.savedPins,
            pinContent: pinContent.content,
            signedInItems: [],
            signedInTeamFutures: nil,
            userInitiated: true
        )
        landingVM.applyTeamFuturesUpdate(teamFutures: nil, failed: true, loading: false)

        let afterImg = harness.pumpAndSnapshot()
        let afterBoxes = try ocrBoxes(afterImg)

        XCTAssertFalse(afterBoxes.contains { $0.text.contains("Pinned") },
                       "Late pin must not insert Pinned above rendered Next for you")
        XCTAssertFalse(afterBoxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                       "Late live game must not insert Live now above rendered Next for you")

        let nextHeaderAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        let cardAfter = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderAfter.minYPoints }
        )
        XCTAssertLessThan(
            abs(cardAfter.minYPoints - cardBefore.minYPoints),
            1.0,
            "Next for you card shifted after late Pinned / Live now / error banner arrivals"
        )
        try assertBandPixelsStationary(
            settledImg,
            afterImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 68
        )

        let errorBanner = try XCTUnwrap(
            afterBoxes.first { box in
                box.text.contains("Couldn't load your")
                    || box.text.contains("Couldn’t load your")
                    || box.text.contains("teams' futures")
                    || box.text.contains("teams’ futures")
                    || box.text.contains("Your teams are still saved")
            },
            "Late team-futures error must still appear below existing sections; saw: \(afterBoxes.map(\.text))"
        )
        XCTAssertGreaterThan(
            errorBanner.minYPoints,
            cardAfter.maxYPoints,
            "Late error banner must sit below already-rendered cards instead of pushing them down"
        )
    }

    #endif
}
