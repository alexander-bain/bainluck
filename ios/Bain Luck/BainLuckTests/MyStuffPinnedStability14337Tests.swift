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
          "away_team_data": {"logo_small": "https://test.invalid/14337/mia.png"},
          "home_team_data": {"logo_small": "https://test.invalid/14337/bos.png"},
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

    private func seedDeterministicLogos14337() async {
        let size = CGSize(width: 56, height: 56)
        let miaImg = UIGraphicsImageRenderer(size: size).image { ctx in
            UIColor.systemRed.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
        }
        let bosImg = UIGraphicsImageRenderer(size: size).image { ctx in
            UIColor.systemGreen.setFill()
            ctx.fill(CGRect(origin: .zero, size: size))
        }
        if let miaURL = URL(string: "https://test.invalid/14337/mia.png") {
            await ImageCache.shared.seedForTesting(miaImg, url: miaURL)
        }
        if let bosURL = URL(string: "https://test.invalid/14337/bos.png") {
            await ImageCache.shared.seedForTesting(bosImg, url: bosURL)
        }
    }

    // MARK: - 2. Cold Open With Saved Pins (Frame 1 Reserve + 0 pt Shift)

    func testColdOpenWithSavedPinsReservesPinnedOnFrame1AndMovesFirstCardBelowZeroPoints() async throws {
        await seedDeterministicLogos14337()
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

        _ = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        _ = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderBefore.minYPoints - 10 }
        )

        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 68
        )
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: firstCardUnderBefore.minYPoints - 4,
            bandHeightPoints: 36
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
        await seedDeterministicLogos14337()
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
        await seedDeterministicLogos14337()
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
        await seedDeterministicLogos14337()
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

        // Now simulate late arrivals AFTER Next for you is already drawn (passive refresh):
        // (1) background server pin arrives, (2) passive refresh discovers Live now, (3) team-futures fails late.
        pinManager.togglePin(type: "event", id: pinnedEvent.id)
        await pinContent.load(pinManager.savedPins)
        includeLateLiveGame.set(true)
        await landingVM.refresh(
            followedSubjects: followManager.subjects,
            savedPins: landingVM.committedPinnedPins ?? pinManager.savedPins,
            pinContent: pinContent.content,
            signedInItems: [],
            signedInTeamFutures: nil,
            userInitiated: false
        )
        landingVM.applyTeamFuturesUpdate(teamFutures: nil, failed: true, loading: false)

        let afterImg = harness.pumpAndSnapshot()
        let afterBoxes = try ocrBoxes(afterImg)

        XCTAssertFalse(afterBoxes.contains { $0.text.contains("Pinned") },
                       "Late pin must not insert Pinned above rendered Next for you")
        XCTAssertFalse(afterBoxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                       "Late live game must not insert Live now above rendered Next for you")
        XCTAssertEqual(landingVM.nextEvents.first?.event.id, nextCeltics.id,
                       "Original Next for you card must stay anchored at index 0")
        XCTAssertTrue(landingVM.nextEvents.contains { $0.event.id == liveKnicks.id },
                      "Late live game must NOT be dropped when Live now cannot insert above")
        XCTAssertTrue(afterBoxes.contains { $0.text.contains("Knicks") || $0.text.contains("76ers") },
                      "Preserved live game must appear on screen rather than vanishing")

        let nextHeaderAfter = try XCTUnwrap(afterBoxes.first { $0.text.contains("Next for you") })
        let cardAfter = try XCTUnwrap(
            afterBoxes.first { ($0.text.contains("Heat") || $0.text.contains("Celtics")) && $0.minYPoints > nextHeaderAfter.minYPoints }
        )
        try assertBandPixelsStationary(
            settledImg,
            afterImg,
            topPoints: cardBefore.minYPoints - 6,
            bandHeightPoints: 40
        )

        let errorBanner = try XCTUnwrap(
            afterBoxes.first { box in
                box.text.contains("Couldn't load your")
                    || box.text.contains("Couldn’t load your")
                    || box.text.contains("teams' futures")
                    || box.text.contains("teams’ futures")
                    || box.text.contains("Your teams are still here")
            },
            "Late team-futures error must still appear below existing sections; saw: \(afterBoxes.map(\.text))"
        )
        XCTAssertGreaterThan(
            errorBanner.minYPoints,
            cardAfter.maxYPoints,
            "Late error banner must sit below already-rendered cards instead of pushing them down"
        )

        // Now perform a user-initiated refresh (pull-to-refresh): natural section order is rebuilt.
        await landingVM.refresh(
            followedSubjects: followManager.subjects,
            savedPins: pinManager.savedPins,
            pinContent: pinContent.content,
            signedInItems: [],
            signedInTeamFutures: nil,
            userInitiated: true
        )
        let rebuiltBoxes = try ocrBoxes(harness.pumpAndSnapshot())
        XCTAssertTrue(rebuiltBoxes.contains { $0.text.contains("Pinned") },
                      "User-initiated refresh should rebuild Pinned in natural order")
        XCTAssertTrue(rebuiltBoxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                      "User-initiated refresh should rebuild Live now in natural order")
    }

    func testFollowedGameGoingLiveWhileScreenOpenStaysOnScreenThenPullToRefreshShowsLiveNow() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let upcomingGame = try makeUpcomingCelticsEvent(id: 1433710)
        let startedGame: FeedEventData = try decodeJSON(FeedEventData.self, """
        {
          "id": 1433710,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Miami Heat",
          "home_team": "Boston Celtics",
          "commence_time": "2026-12-02T19:30:00Z",
          "status": "live",
          "home_score": 54,
          "away_score": 48,
          "espn": {"period": "Q2", "game_clock": "6:12"},
          "current_odds": {"away_probability": 0.25, "home_probability": 0.75}
        }
        """)
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel { _ in .unavailable }

        let gameIsLive = FlagBox14337(false)
        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                let ev = gameIsLive.get() ? startedGame : upcomingGame
                return MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(ev, true)])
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

        var initialImg = harness.pumpAndSnapshot()
        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            initialImg = harness.pumpAndSnapshot(loops: 4)
        }
        let beforeBoxes = try ocrBoxes(initialImg)
        let nextHeaderBefore = try XCTUnwrap(beforeBoxes.first { $0.text.contains("Next for you") })
        XCTAssertTrue(landingVM.liveEvents.isEmpty)
        XCTAssertEqual(landingVM.nextEvents.map(\.event.id), [1433710])

        // Tip-off arrives passively while the reader is viewing My Stuff:
        // game updates in place inside Next for you in its live state (never dropped) with 0 pt header shift.
        gameIsLive.set(true)
        await landingVM.refresh(
            followedSubjects: followManager.subjects,
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil,
            userInitiated: false
        )

        let passiveImg = harness.pumpAndSnapshot()
        let passiveBoxes = try ocrBoxes(passiveImg)
        XCTAssertFalse(passiveBoxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                       "Passive refresh must not insert Live now above already-rendered Next for you")
        XCTAssertEqual(landingVM.nextEvents.first?.event.id, 1433710)
        XCTAssertEqual(landingVM.nextEvents.first?.event.status, "live")
        XCTAssertTrue(passiveBoxes.contains { $0.text.contains("Heat") || $0.text.contains("Celtics") },
                      "Followed game that went live must stay on screen; saw: \(passiveBoxes.map(\.text))")
        XCTAssertTrue(passiveBoxes.contains { $0.text.contains("54") || $0.text.contains("48") || $0.text.contains("Q2") },
                      "In-place card should show updated live state; saw: \(passiveBoxes.map(\.text))")
        try assertBandPixelsStationary(
            initialImg,
            passiveImg,
            topPoints: nextHeaderBefore.minYPoints - 2,
            bandHeightPoints: 26
        )

        // Explicit pull-to-refresh rebuilds sections in natural order: Live now appears with the live game.
        await landingVM.refresh(
            followedSubjects: followManager.subjects,
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil,
            userInitiated: true
        )

        let rebuiltBoxes = try ocrBoxes(harness.pumpAndSnapshot())
        XCTAssertTrue(rebuiltBoxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                      "Pull-to-refresh must reveal Live now; saw: \(rebuiltBoxes.map(\.text))")
        XCTAssertTrue(rebuiltBoxes.contains { $0.text.contains("Heat") || $0.text.contains("Celtics") })
        XCTAssertEqual(landingVM.liveEvents.map(\.event.id), [1433710])
        XCTAssertTrue(landingVM.nextEvents.isEmpty)
    }

    func testReturnToMyStuffTabRebuildsNaturalOrderWhenGameWentLive() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let sampleNow = ISO8601DateFormatter().date(from: "2026-12-02T20:00:00Z")!
        let upcomingGame = try makeUpcomingCelticsEvent(id: 1433720)
        let liveGame: FeedEventData = try decodeJSON(FeedEventData.self, """
        {
          "id": 1433720,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Miami Heat",
          "home_team": "Boston Celtics",
          "commence_time": "2026-12-02T19:30:00Z",
          "status": "live",
          "home_score": 62,
          "away_score": 55,
          "espn": {"period": "Q3", "game_clock": "8:04"},
          "current_odds": {"away_probability": 0.22, "home_probability": 0.78}
        }
        """)
        let emptyDiscover = try makeDiscoverFeedResponse()

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let pinContent = SavedPinContentViewModel { _ in .unavailable }

        let gameIsLive = FlagBox14337(false)
        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                let ev = gameIsLive.get() ? liveGame : upcomingGame
                return MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(ev, true)])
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

        for _ in 0..<25 where !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            _ = harness.pumpAndSnapshot(loops: 4)
        }
        XCTAssertTrue(landingVM.liveEvents.isEmpty)
        XCTAssertEqual(landingVM.nextEvents.map(\.event.id), [1433720])

        // Reader leaves My Stuff for Discover while their game tips off, then returns to My Stuff.
        nav.selectedTab = .discover
        _ = harness.pumpAndSnapshot(loops: 4)
        gameIsLive.set(true)
        nav.selectedTab = .myStuff

        var returnImg = harness.pumpAndSnapshot()
        for _ in 0..<40 where landingVM.liveEvents.isEmpty {
            try? await Task.sleep(for: .milliseconds(40))
            returnImg = harness.pumpAndSnapshot(loops: 4)
        }

        XCTAssertEqual(landingVM.liveEvents.map(\.event.id), [1433720])
        XCTAssertTrue(landingVM.nextEvents.isEmpty)
        let boxes = try ocrBoxes(returnImg)
        XCTAssertTrue(boxes.contains { $0.text.contains("Live Now") || $0.text.contains("Live now") },
                      "Returning to My Stuff must rebuild Live now in natural order; saw: \(boxes.map(\.text))")
        XCTAssertTrue(boxes.contains { $0.text.contains("Heat") || $0.text.contains("Celtics") })
    }

    func testPinnedSlotCardUsesReadableSecondaryInkAndDistinctGameMarketHeights() {
        XCTAssertNotEqual(
            MyStuffPinnedSlotLayout14337.slotHeight(for: "future", dynamicTypeSize: .large),
            MyStuffPinnedSlotLayout14337.slotHeight(for: "event", dynamicTypeSize: .large)
        )
        XCTAssertNotEqual(
            MyStuffPinnedSlotLayout14337.slotHeight(for: "future", dynamicTypeSize: .xxxLarge),
            MyStuffPinnedSlotLayout14337.slotHeight(for: "event", dynamicTypeSize: .xxxLarge)
        )

        func wcagRatio(_ fg: Color, against bg: Color, isDark: Bool) -> Double {
            func rgba(_ color: Color) -> (Double, Double, Double) {
                var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
                let traits = UITraitCollection(userInterfaceStyle: isDark ? .dark : .light)
                UIColor(color).resolvedColor(with: traits).getRed(&r, green: &g, blue: &b, alpha: &a)
                return (Double(r), Double(g), Double(b))
            }
            func lum(_ c: (Double, Double, Double)) -> Double {
                func lin(_ v: Double) -> Double {
                    let s = max(0, min(1, v))
                    return s <= 0.03928 ? s / 12.92 : pow((s + 0.055) / 1.055, 2.4)
                }
                return 0.2126 * lin(c.0) + 0.7152 * lin(c.1) + 0.0722 * lin(c.2)
            }
            let l1 = lum(rgba(fg))
            let l2 = lum(rgba(bg))
            return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
        }

        let lightCard = Color(red: 1.0, green: 1.0, blue: 1.0)
        let darkCard = Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
        let dsDarkCard = Color(hex: "#1A1D24")
        XCTAssertGreaterThanOrEqual(wcagRatio(DS.textSecondaryReadable, against: lightCard, isDark: false), 4.5)
        XCTAssertGreaterThanOrEqual(wcagRatio(DS.textSecondaryReadable, against: darkCard, isDark: true), 4.5)
        XCTAssertGreaterThanOrEqual(wcagRatio(DS.textSecondaryReadable, against: dsDarkCard, isDark: true), 4.5)
    }

    private nonisolated final class LateFuturesFeedClient14341: MyStuffFeedProviding, @unchecked Sendable {
        struct UnavailableError: Error {}
        let feed: FeedResponse
        let futures: TeamFuturesResponse
        let futuresGate: AsyncGate14337?
        let shouldFailFutures: Bool

        init(feed: FeedResponse, futures: TeamFuturesResponse, futuresGate: AsyncGate14337?, shouldFailFutures: Bool = false) {
            self.feed = feed
            self.futures = futures
            self.futuresGate = futuresGate
            self.shouldFailFutures = shouldFailFutures
        }

        nonisolated func fetchMyTeamsFeed() async throws -> FeedResponse {
            try await fetchMyTeamsFeed(bypassCache: false)
        }

        nonisolated func fetchMyTeamsFeed(bypassCache: Bool) async throws -> FeedResponse {
            feed
        }

        nonisolated func fetchMyTeamFuturesSection(limit: Int) async throws -> TeamFuturesResponse {
            if let futuresGate { await futuresGate.wait() }
            if shouldFailFutures { throw UnavailableError() }
            return futures
        }

        nonisolated func currentMyStuffPrincipal() async -> String {
            "user:14341-teamfeed"
        }
    }

    func testTeamFeedViewHoldsAboutRowStationaryWhenTeamFuturesArrivesLate14341() async throws {
        await seedDeterministicLogos14337()
        let feedJSON = """
        {
          "total": 1,
          "limit": 50,
          "offset": 0,
          "has_more": false,
          "items": [
            {
              "type": "event",
              "score": 88,
              "data": {
                "id": 9202,
                "sport": "basketball_nba",
                "home_team": "Harbor Hawks",
                "away_team": "Metro Owls",
                "commence_time": "2026-12-20T01:00:00Z",
                "status": "scheduled",
                "current_odds": { "home_probability": 0.58, "away_probability": 0.42 }
              }
            }
          ]
        }
        """
        let futuresJSON = """
        {
          "team_ids": [2],
          "items": [
            {
              "outcome_id": 1,
              "outcome_name": "Yes",
              "market_id": 92099,
              "market_name": "Harbor Hawks championship futures",
              "probability": 0.25
            }
          ],
          "total_count": 1
        }
        """
        let feedResp = try decodeJSON(FeedResponse.self, feedJSON)
        let futuresResp = try decodeJSON(TeamFuturesResponse.self, futuresJSON)
        let gate = AsyncGate14337()
        let client = LateFuturesFeedClient14341(feed: feedResp, futures: futuresResp, futuresGate: gate)
        let vm = MyStuffViewModel(
            client: client,
            telemetry: nil,
            autoRefreshEnabled: false,
            lateFuturesHoldDelay: .zero
        )

        let defaults = makeIsolatedDefaults()
        let follow = FollowManager295A(defaults: defaults)
        _ = follow.toggle(.team(slug: "harbor-hawks", teamId: 2, name: "Harbor Hawks", sportKey: "basketball_nba"))
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let auth = AuthManager(restoreOnInit: false)
        auth.user = AuthUser(
            id: 999002,
            email: nil,
            displayName: "Maya",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        auth.isLoading = false
        let nav = NavigationCoordinator()

        let harness = mountHarness(
            MyStuffView(viewModelForTest: vm)
                .environment(\.followManager295A, follow)
                .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
                .environmentObject(pins)
                .environmentObject(nav)
                .environmentObject(auth),
            width: 390,
            height: 1000
        )
        defer { harness.tearDown() }

        let loadTask = Task { await vm.startLoad() }
        var beforeImg = harness.pumpAndSnapshot()
        for _ in 0..<40 where vm.loading {
            try? await Task.sleep(for: .milliseconds(20))
            beforeImg = harness.pumpAndSnapshot(loops: 4)
        }
        beforeImg = harness.pumpAndSnapshot(loops: 10)
        for _ in 0..<40 where !vm.suppressLateTeamFutures {
            await Task.yield()
        }
        XCTAssertTrue(vm.suppressLateTeamFutures, "Deterministic .zero delay must arm late-futures hold once list has appeared")
        beforeImg = harness.pumpAndSnapshot(loops: 10)
        let beforeBoxes = try ocrBoxes(beforeImg, canvasHeight: 1000)
        let aboutBefore = try XCTUnwrap(
            beforeBoxes.first { $0.text.contains("About Bain Luck") },
            "Expected About Bain Luck visible before late teamFutures; saw \(beforeBoxes.map(\.text))"
        )

        let gameCardBefore = try XCTUnwrap(
            beforeBoxes.first { $0.text.contains("Harbor") || $0.text.contains("Metro") || $0.text.contains("Hawks") || $0.text.contains("Owls") },
            "Expected game card visible before late teamFutures; saw \(beforeBoxes.map(\.text))"
        )

        gate.open()
        await loadTask.value
        for _ in 0..<30 where vm.teamFutures == nil {
            try? await Task.sleep(for: .milliseconds(20))
        }
        let afterImg = harness.pumpAndSnapshot(loops: 10)
        let afterBoxes = try ocrBoxes(afterImg, canvasHeight: 1000)
        let aboutAfter = try XCTUnwrap(
            afterBoxes.first { $0.text.contains("About Bain Luck") },
            "About Bain Luck missing after late teamFutures; saw \(afterBoxes.map(\.text))"
        )
        XCTAssertLessThanOrEqual(
            abs(aboutAfter.minYPoints - aboutBefore.minYPoints),
            1.0,
            "Late teamFutures pushed About Bain Luck by \(aboutAfter.minYPoints - aboutBefore.minYPoints) pt"
        )
        try assertBandPixelsStationary(
            beforeImg,
            afterImg,
            topPoints: max(0, gameCardBefore.minYPoints),
            bandHeightPoints: 24
        )
        let lateFuturesBox = try XCTUnwrap(
            afterBoxes.first { $0.text.contains("Team Futures") || $0.text.contains("Harbor Hawks championship futures") },
            "Late teamFutures must still appear below About Bain Luck instead of vanishing; saw \(afterBoxes.map(\.text))"
        )
        XCTAssertGreaterThan(
            lateFuturesBox.minYPoints,
            aboutAfter.maxYPoints,
            "Late teamFutures must sit below About Bain Luck while screen is open"
        )

        // Explicit refresh clears the late-futures hold and restores TeamFuturesSection above About Bain Luck.
        vm.prepareForExplicitRefresh()
        await vm.startLoad()
        let refreshedImg = harness.pumpAndSnapshot(loops: 10)
        let refreshedBoxes = try ocrBoxes(refreshedImg, canvasHeight: 1000)
        let refreshedFutures = try XCTUnwrap(
            refreshedBoxes.first { $0.text.contains("Team Futures") || $0.text.contains("Harbor Hawks championship futures") },
            "Explicit refresh must reveal TeamFuturesSection; saw \(refreshedBoxes.map(\.text))"
        )
        let refreshedAbout = try XCTUnwrap(
            refreshedBoxes.first { $0.text.contains("About Bain Luck") },
            "Explicit refresh missing About Bain Luck"
        )
        XCTAssertLessThan(
            refreshedFutures.maxYPoints,
            refreshedAbout.minYPoints,
            "Explicit refresh must restore TeamFuturesSection above About Bain Luck"
        )

        // Failed optional teamFutures under the hold still surfaces the error banner below About Bain Luck without shifting it.
        let failGate = AsyncGate14337()
        let failingClient = LateFuturesFeedClient14341(feed: feedResp, futures: futuresResp, futuresGate: failGate, shouldFailFutures: true)
        let failingVM = MyStuffViewModel(
            client: failingClient,
            telemetry: nil,
            autoRefreshEnabled: false,
            lateFuturesHoldDelay: .zero
        )
        let failHarness = mountHarness(
            MyStuffView(viewModelForTest: failingVM)
                .environment(\.followManager295A, follow)
                .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
                .environmentObject(pins)
                .environmentObject(nav)
                .environmentObject(auth),
            width: 390,
            height: 1000
        )
        defer { failHarness.tearDown() }
        let failLoadTask = Task { await failingVM.startLoad() }
        for _ in 0..<40 where failingVM.loading {
            try? await Task.sleep(for: .milliseconds(20))
            _ = failHarness.pumpAndSnapshot(loops: 4)
        }
        _ = failHarness.pumpAndSnapshot(loops: 8)
        for _ in 0..<40 where !failingVM.suppressLateTeamFutures {
            await Task.yield()
        }
        XCTAssertTrue(failingVM.suppressLateTeamFutures)
        let failBeforeImg = failHarness.pumpAndSnapshot(loops: 8)
        let failBeforeBoxes = try ocrBoxes(failBeforeImg, canvasHeight: 1000)
        let failAboutBefore = try XCTUnwrap(failBeforeBoxes.first { $0.text.contains("About Bain Luck") })

        failGate.open()
        await failLoadTask.value
        for _ in 0..<30 where !failingVM.teamFuturesFailed {
            try? await Task.sleep(for: .milliseconds(20))
        }
        let failAfterImg = failHarness.pumpAndSnapshot(loops: 10)
        let failAfterBoxes = try ocrBoxes(failAfterImg, canvasHeight: 1000)
        let failAboutAfter = try XCTUnwrap(failAfterBoxes.first { $0.text.contains("About Bain Luck") })
        XCTAssertLessThanOrEqual(
            abs(failAboutAfter.minYPoints - failAboutBefore.minYPoints),
            1.0,
            "Failed teamFutures under hold pushed About Bain Luck by \(failAboutAfter.minYPoints - failAboutBefore.minYPoints) pt"
        )
        let failBannerBox = try XCTUnwrap(
            failAfterBoxes.first { $0.text.contains("Couldn't load your teams") || $0.text.contains("Try again") },
            "Failed teamFutures error banner must still render under hold; saw \(failAfterBoxes.map(\.text))"
        )
        XCTAssertGreaterThan(
            failBannerBox.minYPoints,
            failAboutAfter.maxYPoints,
            "Failed teamFutures error banner must render below About Bain Luck under hold"
        )

        // When futures are already settled before initial mount, TeamFuturesSection still renders.
        let fastClient = LateFuturesFeedClient14341(feed: feedResp, futures: futuresResp, futuresGate: nil)
        let preloadedVM = MyStuffViewModel(client: fastClient, telemetry: nil, autoRefreshEnabled: false)
        await preloadedVM.startLoad()
        for _ in 0..<30 where preloadedVM.teamFutures == nil {
            try? await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertNotNil(preloadedVM.teamFutures)
        let settledHarness = mountHarness(
            MyStuffView(viewModelForTest: preloadedVM)
                .environment(\.followManager295A, follow)
                .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
                .environmentObject(pins)
                .environmentObject(nav)
                .environmentObject(auth),
            width: 390,
            height: 1000
        )
        defer { settledHarness.tearDown() }
        let settledImg = settledHarness.pumpAndSnapshot(loops: 10)
        let settledBoxes = try ocrBoxes(settledImg, canvasHeight: 1000)
        XCTAssertTrue(
            settledBoxes.contains { $0.text.contains("Team Futures") || $0.text.contains("Harbor Hawks championship futures") },
            "Pre-settled TeamFuturesSection must still render; saw \(settledBoxes.map(\.text))"
        )
    }

    // MARK: - #16327: a pinned card shows its current number after a return and after a pull

    private final class ReadCount16327: @unchecked Sendable {
        private let lock = NSLock()
        private var count = 0

        func add() {
            lock.lock()
            count += 1
            lock.unlock()
        }

        func value() -> Int {
            lock.lock()
            defer { lock.unlock() }
            return count
        }
    }

    private let cupPin16327 = SavedPin(type: "future", value: 9163271)

    private func makeCupCard16327(chance: Double) throws -> FeedFuturesData {
        let detail = try decodeJSON(FuturesMarketDetail.self, """
        {
          "id": 9163271,
          "name": "Metropolis Cup winner",
          "status": "open",
          "outcome_count": 3,
          "outcomes": [
            {"id": 1, "name": "Northside Hawks", "probability": \(chance)},
            {"id": 2, "name": "Harbor Foxes", "probability": 0.2},
            {"id": 3, "name": "River City Owls", "probability": 0.1}
          ]
        }
        """)
        return FeedFuturesData(savedPinDetail: detail)
    }

    /// The chance the pinned slot draws for the invented market, as the screen picks it.
    private func drawnChance16327(_ model: SavedPinContentViewModel) -> Double? {
        let state = MyStuffPinnedSlotState14337.resolve(pin: cupPin16327, feed: [], content: model.content)
        guard case .market(let card) = state else { return nil }
        return card.topOutcomes?.first?.probability
    }

    /// My Stuff beside another tab, with one pin and nothing else on it.
    private func mountMyStuffTab16327(
        pinned pin: SavedPin,
        content pinContent: SavedPinContentViewModel
    ) throws -> (harness: HostedHarness14337, nav: NavigationCoordinator, landingVM: MyStuffLandingViewModel295A) {
        let emptyDiscover = try makeDiscoverFeedResponse()
        let defaults = makeIsolatedDefaults()
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        pinManager.togglePin(type: pin.type, id: pin.value)
        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in MyStuffLandingViewModel295A.HydratedSubjectPack() },
            discoverFetcher: { emptyDiscover },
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
        .environment(\.followManager295A, FollowManager295A(defaults: defaults))
        .environment(\.firstRunChecklistStore364A, makeDismissedChecklistStore(defaults: defaults))
        .environmentObject(pinManager)
        .environmentObject(nav)
        .environmentObject(AuthManager(restoreOnInit: false))

        return (mountHarness(tabContainer), nav, landingVM)
    }

    func testReturningToMyStuffReadsAPinnedCardAgain16327() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let before = try makeCupCard16327(chance: 0.42)
        let after = try makeCupCard16327(chance: 0.61)
        let hasMoved = FlagBox14337(false)
        let isOffline = FlagBox14337(false)
        let reads = ReadCount16327()
        let pinContent = SavedPinContentViewModel { _ in
            reads.add()
            if isOffline.get() { return .failed }
            return .market(hasMoved.get() ? after : before)
        }

        let (harness, nav, landingVM) = try mountMyStuffTab16327(pinned: cupPin16327, content: pinContent)
        defer { harness.tearDown() }
        for _ in 0..<40 where drawnChance16327(pinContent) == nil || !landingVM.hasSettledInitialLoad {
            try? await Task.sleep(for: .milliseconds(25))
            _ = harness.pumpAndSnapshot(loops: 2)
        }
        XCTAssertEqual(drawnChance16327(pinContent), 0.42)

        // To another tab and back, until the pin has been asked for again.
        func leaveAndReturn() async {
            nav.selectedTab = .discover
            _ = harness.pumpAndSnapshot(loops: 4)
            let readsBefore = reads.value()
            nav.selectedTab = .myStuff
            for _ in 0..<40 where reads.value() == readsBefore {
                try? await Task.sleep(for: .milliseconds(25))
                _ = harness.pumpAndSnapshot(loops: 2)
            }
            XCTAssertGreaterThan(reads.value(), readsBefore, "Coming back must read the pin again")
            _ = harness.pumpAndSnapshot(loops: 4)
        }

        // Nothing has moved: the same card with the same number.
        await leaveAndReturn()
        XCTAssertEqual(drawnChance16327(pinContent), 0.42)

        // The market moves while the reader is away.
        hasMoved.set(true)
        await leaveAndReturn()
        for _ in 0..<40 where drawnChance16327(pinContent) != 0.61 {
            try? await Task.sleep(for: .milliseconds(25))
            _ = harness.pumpAndSnapshot(loops: 2)
        }
        XCTAssertEqual(drawnChance16327(pinContent), 0.61)

        // A read that fails keeps the card and its last number.
        isOffline.set(true)
        await leaveAndReturn()
        XCTAssertEqual(drawnChance16327(pinContent), 0.61)
    }

    /// Each time the screen comes back it also starts a plain load of its own. That load used to
    /// call off a re-read that was still on its way, and the old number stayed up.
    func testAPlainLoadDoesNotCallOffARereadStillOnItsWay16327() async throws {
        let before = try makeCupCard16327(chance: 0.42)
        let after = try makeCupCard16327(chance: 0.61)
        let hasMoved = FlagBox14337(false)
        let gate = AsyncGate14337()
        let reads = ReadCount16327()
        let model = SavedPinContentViewModel { _ in
            reads.add()
            guard hasMoved.get() else { return .market(before) }
            await gate.wait()
            return .market(after)
        }
        await model.load([cupPin16327])
        XCTAssertEqual(drawnChance16327(model), 0.42)

        hasMoved.set(true)
        let pin = cupPin16327
        let reread = Task { await model.load([pin], refresh: true) }
        for _ in 0..<100 where reads.value() < 2 {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertEqual(drawnChance16327(model), 0.42, "The last card stays up while it is read again")
        let plain = Task { await model.load([pin]) }
        for _ in 0..<100 where reads.value() < 3 {
            try? await Task.sleep(for: .milliseconds(10))
        }
        gate.open()
        await reread.value
        await plain.value
        XCTAssertEqual(drawnChance16327(model), 0.61)

        // Once it has answered, a plain load reads nothing again.
        let readsBefore = reads.value()
        await model.load([pin])
        XCTAssertEqual(reads.value(), readsBefore)
    }

    /// The server behind the app's real client. Only the wire is replaced, so the client's own
    /// 15-second copy of a game answers here as it does in the app.
    private nonisolated final class PinnedGameServer16327: URLProtocol, @unchecked Sendable {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var homeScore: Int?
        nonisolated(unsafe) private static var askedFresh: [Bool] = []

        static func makeClient(homeScore: Int) -> APIClient {
            serve(homeScore: homeScore)
            lock.lock()
            askedFresh = []
            lock.unlock()
            let configuration = URLSessionConfiguration.ephemeral
            configuration.protocolClasses = [PinnedGameServer16327.self]
            return APIClient(session: URLSession(configuration: configuration))
        }

        /// The home side's score from now on. Nil is a phone with no connection.
        static func serve(homeScore next: Int?) {
            lock.lock()
            homeScore = next
            lock.unlock()
        }

        /// One entry for each read of the game that left the phone: did it ask for a fresh one?
        static var reads: [Bool] {
            lock.lock()
            defer { lock.unlock() }
            return askedFresh
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func startLoading() {
            Self.lock.lock()
            Self.askedFresh.append(request.url?.query?.contains("fresh=true") == true)
            let score = Self.homeScore
            Self.lock.unlock()
            guard let score else {
                client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
                return
            }
            let body = """
            {"id": 9163273, "sport": "basketball_nba", "status": "live",
             "home_team": "Harbor Herons", "away_team": "Ridge Foxes",
             "commence_time": "2026-12-03T02:00:00Z", "home_score": \(score), "away_score": 60,
             "current_odds": {"home_probability": 0.6, "away_probability": 0.4}}
            """
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                           headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
        override func stopLoading() {}
    }

    private let gamePin16327 = SavedPin(type: "event", value: 9163273)

    /// The home side's score on the card in the pinned slot, as the screen picks it.
    private func drawnScore16327(_ model: SavedPinContentViewModel) -> Int? {
        let state = MyStuffPinnedSlotState14337.resolve(pin: gamePin16327, feed: [], content: model.content)
        guard case .event(let card) = state else { return nil }
        return card.homeScore
    }

    /// The client answers a second read of a game from its own copy for 15 seconds. A pull or a
    /// return inside those seconds used to get that copy, and the old score stayed up.
    func testARereadOfAPinnedGameGoesPastTheClientsOwnCopy16327() async throws {
        let client = PinnedGameServer16327.makeClient(homeScore: 60)
        let model = SavedPinContentViewModel(client: client)
        await model.load([gamePin16327])
        XCTAssertEqual(drawnScore16327(model), 60)

        // The score moves, and an ordinary read still answers with the copy.
        PinnedGameServer16327.serve(homeScore: 62)
        let copy = try await client.fetchEvent(id: gamePin16327.value)
        XCTAssertEqual(copy.homeScore, 60)
        XCTAssertEqual(PinnedGameServer16327.reads, [false], "That read never left the phone")

        await model.load([gamePin16327], refresh: true)
        XCTAssertEqual(drawnScore16327(model), 62)
        XCTAssertEqual(PinnedGameServer16327.reads, [false, true])

        // With no connection the last good card stays up.
        PinnedGameServer16327.serve(homeScore: nil)
        await model.load([gamePin16327], refresh: true)
        XCTAssertEqual(drawnScore16327(model), 62)
        XCTAssertEqual(PinnedGameServer16327.reads, [false, true, true])
    }

    /// The same on the screen itself. `refresh` is what the reader does there.
    private func checkAPinnedGameFollows16327(
        _ name: String,
        refresh: (HostedHarness14337, NavigationCoordinator) throws -> Void
    ) async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }

        let pinContent = SavedPinContentViewModel(client: PinnedGameServer16327.makeClient(homeScore: 60))
        let (harness, nav, landingVM) = try mountMyStuffTab16327(pinned: gamePin16327, content: pinContent)
        defer { harness.tearDown() }

        func pump(until done: () -> Bool) async {
            for turn in 0..<60 where turn < 8 || !done() {
                try? await Task.sleep(for: .milliseconds(25))
                _ = harness.pumpAndSnapshot(loops: 2)
            }
        }
        func picture(_ step: String) throws {
            guard let outDir = renderOutDir() else { return }
            try harness.pumpAndSnapshot(loops: 2).pngData()?
                .write(to: outDir.appendingPathComponent("pinned-game-16327-\(name)-\(step).png"))
        }

        await pump { drawnScore16327(pinContent) == 60 && landingVM.hasSettledInitialLoad }
        XCTAssertEqual(drawnScore16327(pinContent), 60)
        try picture("1-before")
        let opening = PinnedGameServer16327.reads.count

        PinnedGameServer16327.serve(homeScore: 62)
        try refresh(harness, nav)
        await pump { drawnScore16327(pinContent) == 62 && !landingVM.loading }
        XCTAssertEqual(drawnScore16327(pinContent), 62)
        XCTAssertFalse(landingVM.loading, "The page must not be left at Loading your stuff")
        try picture("2-after")

        // With no connection the last good card stays up.
        PinnedGameServer16327.serve(homeScore: nil)
        let answered = PinnedGameServer16327.reads.count
        try refresh(harness, nav)
        await pump { PinnedGameServer16327.reads.count > answered }
        XCTAssertGreaterThan(PinnedGameServer16327.reads.count, answered)
        XCTAssertEqual(drawnScore16327(pinContent), 62)
        try picture("3-no-connection")

        XCTAssertFalse(PinnedGameServer16327.reads.dropFirst(opening).contains(false), "Each asked for a fresh game")
    }

    func testComingBackToMyStuffShowsAPinnedGamesNewScore16327() async throws {
        try await checkAPinnedGameFollows16327("return") { harness, nav in
            nav.selectedTab = .discover
            _ = harness.pumpAndSnapshot(loops: 4)
            nav.selectedTab = .myStuff
        }
    }

    func testPullingMyStuffShowsAPinnedGamesNewScore16327() async throws {
        try await checkAPinnedGameFollows16327("pull") { harness, _ in
            let control = try XCTUnwrap(refreshControl16327(under: harness.window), "My Stuff offers a pull")
            control.sendActions(for: .valueChanged)
        }
    }

    /// SwiftUI hangs its refresh control on the scroll view, and a finger's pull fires its value change.
    private func refreshControl16327(under view: UIView) -> UIRefreshControl? {
        if let control = (view as? UIScrollView)?.refreshControl { return control }
        for child in view.subviews {
            if let control = refreshControl16327(under: child) { return control }
        }
        return nil
    }

    /// A market row prints the whole number the server fitted, as the market's own page does.
    func testAMarketRowPrintsTheServedWholeNumber16327() async throws {
        let item = try decodeJSON(FeedItem.self, """
        {"type": "futures", "score": 80, "reason": "Your team",
         "data": {"id": 9163272, "name": "Metropolis Cup winner", "status": "open", "outcome_count": 3,
          "top_outcomes": [
            {"id": 1, "name": "Northside Hawks", "probability": 0.504, "rendered_percent": 51},
            {"id": 2, "name": "Harbor Foxes", "probability": 0.3, "rendered_percent": 30},
            {"id": 3, "name": "River City Owls", "probability": 0.196, "rendered_percent": 19}
          ]}}
        """)
        let emptyDiscover = try makeDiscoverFeedResponse()
        let landingVM = MyStuffLandingViewModel295A(
            defaults: makeIsolatedDefaults(),
            subjectHydrator: { _ in [] },
            discoverFetcher: { emptyDiscover }
        )
        await landingVM.refresh(
            followedSubjects: [],
            savedPins: [],
            pinContent: [:],
            signedInItems: [item],
            signedInTeamFutures: nil,
            signedInFeedLoaded: true
        )
        let row = try XCTUnwrap(landingVM.nextMarkets.first)
        XCTAssertEqual(row.renderedPercent, 51)
        XCTAssertEqual(formatProbability(row.probability, renderedPercent: row.renderedPercent), "51%")
        XCTAssertEqual(formatProbability(row.probability), "50%", "The number the row used to print")

        // A served whole number belongs to one reading: same name, same chance.
        let outcomes = item.futures?.topOutcomes
        XCTAssertEqual(
            MyStuffLandingViewModel295A.servedPercent16327(name: "Harbor Foxes", probability: 0.3, in: outcomes), 30)
        XCTAssertNil(
            MyStuffLandingViewModel295A.servedPercent16327(name: "Harbor Foxes", probability: 0.36, in: outcomes))
        XCTAssertNil(
            MyStuffLandingViewModel295A.servedPercent16327(name: "Northside Hawks", probability: 0.504, in: nil))

        let view = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/MyStuffLandingView295A.swift")
        let source = try String(contentsOf: view, encoding: .utf8)
        XCTAssertFalse(source.contains("formatProbability(market.probability)"), "A row rounds the number itself")
    }

    #endif
}
