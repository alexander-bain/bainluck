import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14341 — Discover & Sports failed-refresh retry banners must dock in a bottom
/// `.safeAreaInset(edge: .bottom)` rather than inserting at row 0 of the
/// feed/list stack, so showing them never shoves visible cards or day/league
/// sections downward under the reader's thumb.
@MainActor
final class DiscoverAndSportsRetryBannerHoldStill14341Tests: XCTestCase {

    // SwiftUI builds its accessibility tree only while a reader such as VoiceOver, or automation, is
    // on. The switch belongs to the whole simulator and stays as the class before this one left it.
    override class func setUp() {
        super.setUp()
        setAutomation(true)
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    // MARK: - Helpers

    private struct TextObservation14341 {
        let text: String
        let topY: CGFloat
    }

    private final class AsyncGate14341: @unchecked Sendable {
        private let lock = NSLock()
        private var opened = false
        private var conts: [CheckedContinuation<Void, Never>] = []

        func open() {
            let waiting: [CheckedContinuation<Void, Never>] = lock.withLock {
                opened = true
                let c = conts
                conts = []
                return c
            }
            waiting.forEach { $0.resume() }
        }

        func wait() async {
            await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                let resumeNow: Bool = lock.withLock {
                    if opened { return true }
                    conts.append(cont)
                    return false
                }
                if resumeNow { cont.resume() }
            }
        }
    }

    private nonisolated final class GatedFailingDiscoverClient: DiscoverFeedProviding, @unchecked Sendable {
        private let gate: AsyncGate14341
        private let arrivalGate: AsyncGate14341
        private let error: Error

        init(gate: AsyncGate14341, arrivalGate: AsyncGate14341, error: Error) {
            self.gate = gate
            self.arrivalGate = arrivalGate
            self.error = error
        }

        nonisolated func fetchDiscoverFeed(
            limit: Int,
            offset: Int,
            eventPct: Double?,
            cacheTTL: TimeInterval?
        ) async throws -> FeedResponse {
            arrivalGate.open()
            await gate.wait()
            throw error
        }
    }

    private nonisolated final class FakeLastGoodReader: DiscoverLastGoodReading, @unchecked Sendable {
        private let payload: CachedDiscoverFeed?
        init(_ payload: CachedDiscoverFeed?) { self.payload = payload }
        nonisolated func loadLastGoodFeed() async -> CachedDiscoverFeed? { payload }
    }

    private nonisolated struct EmptyMachineryLoader14341: MachineryPreviewLoading12288 {
        func loadPreview(user: AuthUser?) async throws -> [MachineryPreviewEntry] { [] }
    }

    private nonisolated final class TwoPhaseSportsClient: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var calls = 0
        private let initialFeed: FeedResponse
        private let grouped: GroupedFeedResponse
        private let refreshError: Error

        init(initialFeed: FeedResponse, grouped: GroupedFeedResponse, refreshError: Error) {
            self.initialFeed = initialFeed
            self.grouped = grouped
            self.refreshError = refreshError
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            let callIndex: Int = lock.withLock {
                calls += 1
                return calls
            }
            if callIndex == 1 {
                return initialFeed
            }
            throw refreshError
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            initialFeed
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            grouped
        }
    }

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let customTraits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.customTraits = traits
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(customTraits, forChild: child)
        }
    }

    private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func snapshot(_ container: UIViewController, width: CGFloat = 390, height: CGFloat) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first else { return nil }
            let topNormalized = 1.0 - (obs.boundingBox.origin.y + obs.boundingBox.size.height)
            return TextObservation14341(text: top.string, topY: topNormalized * heightPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations
            .filter { $0.text.localizedCaseInsensitiveContains(needle) }
            .map(\.topY)
            .min()
    }

    private func accessibilityButtonExists(labeled label: String, in root: NSObject) -> Bool {
        var visited = Set<ObjectIdentifier>()
        var stack: [NSObject] = [root]
        while let current = stack.popLast() {
            let oid = ObjectIdentifier(current)
            guard visited.insert(oid).inserted else { continue }
            let a11yID = (current as? UIAccessibilityIdentification)?.accessibilityIdentifier ?? ""
            let combined = [current.accessibilityLabel, current.accessibilityHint, a11yID]
                .compactMap { $0 }
                .joined(separator: " ")
            if combined.localizedCaseInsensitiveContains(label),
               current.accessibilityFrame.width > 0,
               current.accessibilityFrame.height > 0 {
                return true
            }
            if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                stack.append(contentsOf: elements)
            }
            let count = current.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<count {
                    if let child = current.accessibilityElement(at: i) as? NSObject {
                        stack.append(child)
                    }
                }
            }
            if let view = current as? UIView {
                stack.append(contentsOf: view.subviews)
            }
        }
        return false
    }

    private func makeHostedWindow<V: View>(
        rootView: V,
        dynamicTypeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 844
    ) -> (UIWindow, TraitContainer14341) {
        let uiSize: UIContentSizeCategory
        if dynamicTypeSize.isAccessibilitySize {
            uiSize = .accessibilityExtraExtraExtraLarge
        } else if dynamicTypeSize == .xxxLarge {
            uiSize = .extraExtraExtraLarge
        } else {
            uiSize = .large
        }
        let styled = rootView
            .frame(width: width, height: height, alignment: .topLeading)
            .background(Color(UIColor.systemGroupedBackground))
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)

        let host = hostForMeasurement(styled, at: dynamicTypeSize)
        host.safeAreaRegions = []
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14341(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        return (window, container)
    }

    private func saveRender(_ image: UIImage, name: String) throws {
        let dir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14341_RETRY_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_14341_RETRY_RENDER_DIR"]
        guard let dir, !dir.isEmpty else { return }
        let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
        try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
        if let png = image.pngData() {
            try png.write(to: dirURL.appendingPathComponent(name))
        }
    }

    private func sampleCachedDiscoverFeed() throws -> CachedDiscoverFeed {
        let json = """
        {
          "items": [
            {
              "type": "futures",
              "score": 98,
              "data": {
                "id": 98101,
                "name": "NBA Championship 2026 winner",
                "llm_sport_category": "basketball",
                "source": "kalshi",
                "source_count": 2,
                "sources": ["kalshi", "polymarket"],
                "top_outcomes": [
                  { "id": 981011, "name": "Oklahoma City Thunder", "probability": 0.42, "rank": 1, "movement": 0.03 },
                  { "id": 981012, "name": "Boston Celtics", "probability": 0.24, "rank": 2, "movement": -0.01 }
                ],
                "outcome_count": 16
              }
            },
            {
              "type": "futures",
              "score": 96,
              "data": {
                "id": 98102,
                "name": "Federal Reserve rate cut in December?",
                "llm_sport_category": "economics",
                "source": "kalshi",
                "top_outcomes": [
                  { "id": 981021, "name": "Yes", "probability": 0.64, "rank": 1, "movement": 0.02 }
                ],
                "outcome_count": 2
              }
            }
          ],
          "total": 2,
          "limit": 20,
          "offset": 0,
          "has_more": false
        }
        """
        let response = try Self.decoder().decode(FeedResponse.self, from: Data(json.utf8))
        return CachedDiscoverFeed(
            response: response,
            storedAt: Date().addingTimeInterval(-600),
            ttlSeconds: 5,
            identity: "anon:s1"
        )
    }

    private func sampleSportsFeed() throws -> FeedResponse {
        let isoNow = ISO8601DateFormatter().string(from: Date())
        let json = """
        {
          "items": [
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 77101,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "away_team": "Boston Celtics",
                "home_team": "New York Knicks",
                "away_score": 88,
                "home_score": 85,
                "commence_time": "\(isoNow)",
                "status": "live",
                "current_odds": {
                  "away_probability": 0.58,
                  "home_probability": 0.42,
                  "away_rendered_percent": 58,
                  "home_rendered_percent": 42
                }
              }
            }
          ],
          "total": 1,
          "limit": 50,
          "offset": 0,
          "has_more": false
        }
        """
        return try Self.decoder().decode(FeedResponse.self, from: Data(json.utf8))
    }

    private func emptyGroupedSportsResponse() throws -> GroupedFeedResponse {
        try Self.decoder().decode(GroupedFeedResponse.self, from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8))
    }

    // MARK: - Tests

    func testDiscoverFailedRefreshBannerHoldsCardsStill() async throws {
        let prevOnboarded = UserDefaults.standard.object(forKey: "discover_onboarded")
        let prevSwipeHinted = UserDefaults.standard.object(forKey: "discover_swipe_hinted")
        UserDefaults.standard.set(true, forKey: "discover_onboarded")
        UserDefaults.standard.set(true, forKey: "discover_swipe_hinted")
        defer {
            if let prevOnboarded {
                UserDefaults.standard.set(prevOnboarded, forKey: "discover_onboarded")
            } else {
                UserDefaults.standard.removeObject(forKey: "discover_onboarded")
            }
            if let prevSwipeHinted {
                UserDefaults.standard.set(prevSwipeHinted, forKey: "discover_swipe_hinted")
            } else {
                UserDefaults.standard.removeObject(forKey: "discover_swipe_hinted")
            }
        }

        let cached = try sampleCachedDiscoverFeed()
        let renderHeight: CGFloat = 844

        for (size, tag) in [
            (DynamicTypeSize.large, "default"),
            (DynamicTypeSize.xxxLarge, "xxxl"),
        ] {
            let gate = AsyncGate14341()
            let arrivalGate = AsyncGate14341()
            let client = GatedFailingDiscoverClient(
                gate: gate,
                arrivalGate: arrivalGate,
                error: URLError(.notConnectedToInternet)
            )
            let vm = DiscoverViewModel(
                client: client,
                lastGood: FakeLastGoodReader(cached),
                telemetry: nil,
                retryBudget: 0,
                seededRetryBudget: 0,
                retryBackoff: 0,
                autoRecoveryDelays: [],
                monitorNetworkPath: false
            )
            let place = MacReadingPlace<DiscoverViewModel>()
            _ = place.models(orMake: { vm })

            let root = NavigationStack {
                DiscoverView(macPlace: place, machineryPreviewLoader: EmptyMachineryLoader14341())
            }
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())
            .environmentObject(AuthManager())

            let (window, container) = makeHostedWindow(
                rootView: root,
                dynamicTypeSize: size,
                height: renderHeight
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            // Wait until DiscoverView's initial load reaches the gated network request
            // after painting the seeded last-good cache (so cards are painted, banner is hidden).
            await arrivalGate.wait()
            try? await Task.sleep(for: .milliseconds(250))

            XCTAssertFalse(vm.items.isEmpty, "Cached items should be painted before refresh settles [\(tag)]")
            XCTAssertFalse(vm.refreshFailedShowingCache, "Retry banner must still be hidden at frame 0 [\(tag)]")

            let img0 = snapshot(container, height: renderHeight)
            let obs0 = try ocrObservations(img0, heightPt: renderHeight)
            let topCardY0 = try XCTUnwrap(
                topY(containing: "NBA Championship", in: obs0),
                "Missing top card text at frame 0 [\(tag)] in \(obs0.map(\.text))"
            )

            // Let refresh fail -> bottom retry banner appears.
            gate.open()
            for _ in 0..<200 where !vm.refreshFailedShowingCache {
                try? await Task.sleep(for: .milliseconds(15))
            }
            try? await Task.sleep(for: .milliseconds(250))

            XCTAssertTrue(vm.refreshFailedShowingCache, "Expected refreshFailedShowingCache = true [\(tag)]")

            let img1 = snapshot(container, height: renderHeight)
            try saveRender(img1, name: "discover-retry-after-\(tag)-390.png")

            let obs1 = try ocrObservations(img1, heightPt: renderHeight)
            let t1Text = obs1.map(\.text).joined(separator: " ")
            XCTAssertTrue(
                t1Text.localizedCaseInsensitiveContains("Showing recent markets"),
                "Bottom retry banner missing on Discover [\(tag)]: \(t1Text)"
            )
            XCTAssertTrue(
                accessibilityButtonExists(labeled: "Retry", in: container.view)
                    || t1Text.localizedCaseInsensitiveContains("Retry"),
                "Bottom Retry button missing on Discover [\(tag)]: \(t1Text)"
            )

            let topCardY1 = try XCTUnwrap(
                topY(containing: "NBA Championship", in: obs1),
                "Missing top card text at frame 1 [\(tag)] in \(obs1.map(\.text))"
            )
            XCTAssertLessThanOrEqual(
                abs(topCardY1 - topCardY0),
                1.0,
                "Discover top card shifted by \(abs(topCardY1 - topCardY0))pt when retry banner appeared [\(tag)]"
            )
        }
    }

    func testSportsFailedRefreshBannerHoldsTopContentStill() async throws {
        let initialFeed = try sampleSportsFeed()
        let emptyGrouped = try emptyGroupedSportsResponse()
        let renderHeight: CGFloat = 844

        for (size, tag) in [
            (DynamicTypeSize.large, "default"),
            (DynamicTypeSize.xxxLarge, "xxxl"),
            (DynamicTypeSize.accessibility5, "ax5"),
        ] {
            let suite = "SportsRetryHoldStill14341.\(UUID())"
            let defaults = UserDefaults(suiteName: suite)!
            defer { defaults.removePersistentDomain(forName: suite) }

            let client = TwoPhaseSportsClient(
                initialFeed: initialFeed,
                grouped: emptyGrouped,
                refreshError: URLError(.notConnectedToInternet)
            )
            let vm = FeedViewModel(
                client: client,
                telemetry: nil,
                autoRefreshEnabled: false,
                siblingDeadline: 0.2
            )

            let root = FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: ["basketball_nba": 1.0]
            )
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())

            let (window, container) = makeHostedWindow(
                rootView: root,
                dynamicTypeSize: size,
                height: renderHeight
            )
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            // Frame 0: initial load succeeds with NBA game rendered.
            for _ in 0..<200 where !(vm.mainAnswered && !vm.siblingsPending) {
                try? await Task.sleep(for: .milliseconds(15))
            }
            try? await Task.sleep(for: .milliseconds(500))

            XCTAssertFalse(vm.refreshFailed, "Initial load should not fail [\(tag)]")

            let img0 = snapshot(container, height: renderHeight)
            let obs0 = try ocrObservations(img0, heightPt: renderHeight)
            let dayY0 = try XCTUnwrap(
                topY(containing: "Today", in: obs0),
                "Missing Today pill at frame 0 [\(tag)] in \(obs0.map(\.text))"
            )
            let visibleAnchor = size.isAccessibilitySize ? "Live Now" : "Celtics"
            let gameY0 = try XCTUnwrap(
                topY(containing: visibleAnchor, in: obs0),
                "Missing \(visibleAnchor) anchor at frame 0 [\(tag)] in \(obs0.map(\.text))"
            )

            // Frame 1: refresh fails -> bottom retry banner appears.
            await vm.startLoad()
            for _ in 0..<200 where !vm.refreshFailed {
                try? await Task.sleep(for: .milliseconds(15))
            }
            try? await Task.sleep(for: .milliseconds(500))

            XCTAssertTrue(vm.refreshFailed, "Expected refreshFailed = true after failing refresh [\(tag)]")

            let img1 = snapshot(container, height: renderHeight)
            try saveRender(img1, name: "sports-retry-after-\(tag)-390.png")

            let obs1 = try ocrObservations(img1, heightPt: renderHeight)
            let t1Text = obs1.map(\.text).joined(separator: " ")
            XCTAssertTrue(
                t1Text.localizedCaseInsensitiveContains("Showing recent games"),
                "Bottom retry banner missing on Sports [\(tag)]: \(t1Text)"
            )
            XCTAssertTrue(
                t1Text.localizedCaseInsensitiveContains("pull down or retry"),
                "Two-line retry subtitle missing on Sports [\(tag)]: \(t1Text)"
            )
            XCTAssertTrue(
                t1Text.localizedCaseInsensitiveContains("Retry"),
                "Bottom Retry button missing on Sports [\(tag)]: \(t1Text)"
            )
            XCTAssertFalse(
                t1Text.contains("...") || t1Text.contains("…"),
                "Sports retry banner text truncated with ellipsis [\(tag)]: \(t1Text)"
            )

            let dayY1 = try XCTUnwrap(
                topY(containing: "Today", in: obs1),
                "Missing Today pill at frame 1 [\(tag)]"
            )
            let gameY1 = try XCTUnwrap(
                topY(containing: visibleAnchor, in: obs1),
                "Missing \(visibleAnchor) anchor at frame 1 [\(tag)]"
            )
            XCTAssertLessThanOrEqual(
                abs(dayY1 - dayY0),
                2.0,
                "Sports day row shifted by \(abs(dayY1 - dayY0))pt when retry banner appeared [\(tag)]"
            )
            XCTAssertLessThanOrEqual(
                abs(gameY1 - gameY0),
                2.0,
                "Sports first game shifted by \(abs(gameY1 - gameY0))pt when retry banner appeared [\(tag)]"
            )
        }
    }
}
