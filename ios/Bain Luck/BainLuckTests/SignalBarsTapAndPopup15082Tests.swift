import Darwin
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Call 216 (#15082, amended): `SignalBarsView` owns a >= 44pt tap target that
/// never expands compact card rows, never reaches neighboring controls (`Like`),
/// shows no label beside the bars, and opens a compact `#10830`-style popup
/// saying the tier once in the headline and one plain sentence underneath in main ink.
final class SignalBarsTapAndPopup15082Tests: XCTestCase {

    override class func setUp() {
        super.setUp()
        setAccessibilityAutomation(true)
    }

    override class func tearDown() {
        setAccessibilityAutomation(false)
        super.tearDown()
    }

    private static func setAccessibilityAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    private func repoRoot(file: StaticString = #filePath) -> URL {
        URL(fileURLWithPath: "\(file)")
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .deletingLastPathComponent() // ios/Bain Luck
            .deletingLastPathComponent() // repo root
    }

    private func decoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private let expectedSentence = "More bars mean more sources, more activity and a more recent number."

    // MARK: - Copy, ink & zero-label guarantees

    func testAmendedCall216CopySaysTierOnceInMainInkAndNoLiquidity() throws {
        XCTAssertEqual(Confidence.tooltip, expectedSentence)
        for tier in ConfidenceTier.allCases {
            XCTAssertEqual(tier.explanation15082, expectedSentence)
            XCTAssertFalse(tier.explanation15082.localizedCaseInsensitiveContains("confidence"))
            XCTAssertFalse(tier.label.localizedCaseInsensitiveContains("liquidity"))
            XCTAssertFalse(tier.explanation15082.localizedCaseInsensitiveContains("liquidity"))
        }

        let signalBarsURL = repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck/Components/SignalBarsView.swift")
        let source = try String(contentsOf: signalBarsURL, encoding: .utf8)
        XCTAssertFalse(source.localizedCaseInsensitiveContains("liquidity"))

        let popoverRange = try XCTUnwrap(source.range(of: "struct SignalBarsPopoverView15082: View"))
        let popoverBodyEnd = try XCTUnwrap(source.range(of: "struct SignalBarsView: View"))
        let popoverSource = String(source[popoverRange.lowerBound..<popoverBodyEnd.lowerBound])
        XCTAssertTrue(popoverSource.contains(".foregroundStyle(DS.textPrimary)"), "Amended Call 216 popup line uses main ink (DS.textPrimary)")
        XCTAssertFalse(popoverSource.contains("DS.textSecondary"), "Amended Call 216 popup must not use pale secondary ink")
    }

    func testSignalBarsButtonHasNoLabelBesideBars() throws {
        let signalBarsURL = repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck/Components/SignalBarsView.swift")
        let source = try String(contentsOf: signalBarsURL, encoding: .utf8)
        let viewRange = try XCTUnwrap(source.range(of: "struct SignalBarsView: View"))
        let glyphSource = String(source[viewRange.lowerBound...])
        XCTAssertFalse(glyphSource.contains("Text("), "No text label may sit beside SignalBarsView's three bars")
    }

    func testEveryCardWithSignalBarsUsesInteractiveSignalBarsView() throws {
        let componentsDir = repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck/Components")
        let coveredCards = [
            "DiscoverFuturesCard.swift",
            "ComparisonCardView.swift",
            "DistributionCardView.swift",
            "HeatMapCardView.swift",
            "FuturesCardView.swift",
        ]
        for fileName in coveredCards {
            let text = try String(contentsOf: componentsDir.appendingPathComponent(fileName), encoding: .utf8)
            XCTAssertTrue(text.contains("SignalBarsView(tier:"), "\(fileName) must keep rendering SignalBarsView(tier:)")
        }

        let appDir = repoRoot().appendingPathComponent("ios/Bain Luck/Bain Luck")
        let enumerator = FileManager.default.enumerator(at: appDir, includingPropertiesForKeys: nil)
        var discoveredCallers: Set<String> = []
        while let url = enumerator?.nextObject() as? URL {
            guard url.pathExtension == "swift", url.lastPathComponent != "SignalBarsView.swift" else { continue }
            let text = try String(contentsOf: url, encoding: .utf8)
            if text.contains("SignalBarsView(") {
                discoveredCallers.insert(url.lastPathComponent)
            }
        }
        XCTAssertEqual(discoveredCallers, Set(coveredCards))
    }

    // MARK: - Guard: four compact-row cards do not grow taller than on master

    @MainActor
    func testFourCompactRowCardsDoNotGrowTallerWithSignalBarsTapTarget() async throws {
        // 1. FuturesCardView (header row)
        let futuresWith = try decodeMarket(tier: "high")
        let futuresWithout = try decodeMarket(tier: nil)
        let hFuturesWith = try measureCardHeight(FuturesCardView(futures: futuresWith).padding(16))
        let hFuturesWithout = try measureCardHeight(FuturesCardView(futures: futuresWithout).padding(16))
        XCTAssertEqual(hFuturesWith, hFuturesWithout, accuracy: 0.5, "FuturesCardView row grew taller with SignalBarsView")

        // 2. ComparisonCardView (count row)
        let hCompWith = try measureCardHeight(ComparisonCardView(data: futuresWith, navigationPath: .constant(NavigationPath())))
        let hCompWithout = try measureCardHeight(ComparisonCardView(data: futuresWithout, navigationPath: .constant(NavigationPath())))
        XCTAssertEqual(hCompWith, hCompWithout, accuracy: 0.5, "ComparisonCardView row grew taller with SignalBarsView")

        // 3. DistributionCardView (footer row)
        let distWith = try decodeDistributionMarket(tier: "high")
        let distWithout = try decodeDistributionMarket(tier: nil)
        let hDistWith = try measureCardHeight(DistributionCardView(data: distWith, navigationPath: .constant(NavigationPath())))
        let hDistWithout = try measureCardHeight(DistributionCardView(data: distWithout, navigationPath: .constant(NavigationPath())))
        XCTAssertEqual(hDistWith, hDistWithout, accuracy: 0.5, "DistributionCardView row grew taller with SignalBarsView")

        // 4. HeatMapCardView (footer row)
        let heatWith = try decodeHeatMapMarket(tier: "high")
        let heatWithout = try decodeHeatMapMarket(tier: nil)
        let hHeatWith = try measureCardHeight(HeatMapCardView(data: heatWith, navigationPath: .constant(NavigationPath())))
        let hHeatWithout = try measureCardHeight(HeatMapCardView(data: heatWithout, navigationPath: .constant(NavigationPath())))
        XCTAssertEqual(hHeatWith, hHeatWithout, accuracy: 0.5, "HeatMapCardView row grew taller with SignalBarsView")
    }

    // MARK: - Hosted 44pt target separation & mutual isolation

    @MainActor
    func testDiscoverFuturesCardBarsAndLikeHaveSeparate44ptTargetsAndTappingBarsLeavesLikeUnchanged() async throws {
        let market = try decodeMarket(tier: "high")
        let harness = try await mountDiscoverFuturesCard(market: market)
        defer { harness.teardown() }

        let barsControl = try await waitForAccessibilityControl(exactLabel: "High confidence", in: harness.host)
        let likeControl = try await waitForAccessibilityControl(exactLabel: "Like", in: harness.host)

        let barsFrame = barsControl.accessibilityFrame
        let likeFrame = likeControl.accessibilityFrame

        XCTAssertGreaterThanOrEqual(barsFrame.width, 44, "SignalBarsView tap width must be >= 44pt")
        XCTAssertGreaterThanOrEqual(barsFrame.height, 44, "SignalBarsView tap height must be >= 44pt")
        XCTAssertGreaterThanOrEqual(likeFrame.width, 44, "Like tap width must be >= 44pt")
        XCTAssertGreaterThanOrEqual(likeFrame.height, 44, "Like tap height must be >= 44pt")
        XCTAssertFalse(
            barsFrame.intersects(likeFrame),
            "SignalBarsView target \(barsFrame) must never intersect Like target \(likeFrame)"
        )

        XCTAssertTrue(barsControl.accessibilityActivate(), "SignalBarsView must accept tap activation")

        let openedPopup = await waitForCondition(on: harness.host) {
            self.windowHierarchyContainsText(self.expectedSentence, from: harness.host, window: harness.window)
        }
        XCTAssertTrue(openedPopup, "Tapping SignalBarsView must open the Call 216 explanation popup")
        XCTAssertEqual(harness.state.likeToggleCount, 0, "Tapping SignalBarsView must never trigger Like")
        XCTAssertFalse(harness.state.isLiked)
        XCTAssertEqual(harness.state.navRoutesCount, 0, "Tapping SignalBarsView must not open card detail")
    }

    @MainActor
    func testTappingLikeOnDiscoverFuturesCardDoesNotOpenBarsPopup() async throws {
        let market = try decodeMarket(tier: "high")
        let harness = try await mountDiscoverFuturesCard(market: market)
        defer { harness.teardown() }

        let likeControl = try await waitForAccessibilityControl(exactLabel: "Like", in: harness.host)
        XCTAssertTrue(likeControl.accessibilityActivate(), "Like control must accept tap activation")

        let likedUpdated = await waitForCondition(on: harness.host) {
            harness.state.likeToggleCount == 1 && harness.state.isLiked
        }
        XCTAssertTrue(likedUpdated, "Tapping Like should toggle liked state")

        try? await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertNil(harness.host.presentedViewController, "Tapping Like must never open the SignalBarsView popover")
        XCTAssertFalse(
            windowHierarchyContainsText(expectedSentence, from: harness.host, window: harness.window, ignoring: harness.baselineWindows)
        )
        XCTAssertEqual(harness.state.navRoutesCount, 0)
    }

    @MainActor
    func testPopupOpensAcrossCompactCardsWith44ptOverlayTarget() async throws {
        let comparisonMarket = try decodeMarket(tier: "moderate")
        var compNavCount = 0
        let compNav = Binding<NavigationPath>(
            get: { NavigationPath() },
            set: { compNavCount = $0.count }
        )
        let compHarness = try await mountView(
            ComparisonCardView(data: comparisonMarket, navigationPath: compNav)
        )
        defer { compHarness.teardown() }

        let moderateBars = try await waitForAccessibilityControl(exactLabel: "Moderate confidence", in: compHarness.host)
        XCTAssertGreaterThanOrEqual(moderateBars.accessibilityFrame.width, 44)
        XCTAssertGreaterThanOrEqual(moderateBars.accessibilityFrame.height, 44)
        XCTAssertTrue(moderateBars.accessibilityActivate())
        let moderateOpened = await waitForCondition(on: compHarness.host) {
            self.windowHierarchyContainsText(self.expectedSentence, from: compHarness.host, window: compHarness.window)
        }
        XCTAssertTrue(moderateOpened, "ComparisonCardView bars must open Moderate confidence popup")
        XCTAssertEqual(compNavCount, 0)
    }

    @MainActor
    func testPopoverViewRendersCleanlyForAllTiersWithoutLiquidity() async throws {
        for tier in ConfidenceTier.allCases {
            let harness = try await mountView(SignalBarsPopoverView15082(tier: tier).frame(width: 280))
            let hasTitle = await waitForCondition(on: harness.host) {
                self.windowHierarchyContainsText(tier.label, from: harness.host, window: harness.window)
            }
            let hasSentence = await waitForCondition(on: harness.host) {
                self.windowHierarchyContainsText(self.expectedSentence, from: harness.host, window: harness.window)
            }
            harness.teardown()
            XCTAssertTrue(hasTitle, "Popover missing tier label for \(tier)")
            XCTAssertTrue(hasSentence, "Popover missing sentence for \(tier)")
            XCTAssertFalse(tier.explanation15082.localizedCaseInsensitiveContains("liquidity"))
        }
    }

    // MARK: - Helpers

    private final class DiscoverHarnessState {
        var isLiked = false
        var likeToggleCount = 0
        var navRoutesCount = 0
    }

    private struct MountedHarness {
        let host: UIViewController
        let window: UIWindow
        let previous: UIWindow?
        let baselineWindows: Set<ObjectIdentifier>
        let state: DiscoverHarnessState

        @MainActor
        func teardown() {
            host.dismiss(animated: false)
            window.isHidden = true
            previous?.makeKey()
        }
    }

    @MainActor
    private func measureCardHeight<V: View>(_ view: V) throws -> CGFloat {
        let defaults = UserDefaults(suiteName: "SignalBarsHeight15082.\(UUID().uuidString)")!
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let host = hostForMeasurement(
            view
                .frame(width: 358)
                .fixedSize(horizontal: false, vertical: true)
                .environmentObject(pins)
                .environment(\.colorScheme, .light)
        )
        let targetSize = CGSize(width: 358, height: UIView.layoutFittingCompressedSize.height)
        return host.view.systemLayoutSizeFitting(
            targetSize,
            withHorizontalFittingPriority: .required,
            verticalFittingPriority: .fittingSizeLevel
        ).height
    }

    private func decodeMarket(tier: String?) throws -> FeedFuturesData {
        let tierLine = tier.map { "\"confidence_tier\": \"\($0)\"," } ?? ""
        return try decoder().decode(FeedFuturesData.self, from: Data("""
        {
          "id": 915082,
          "name": "Who wins the 2026 championship?",
          "sport": null,
          "sport_name": "Sports",
          "llm_sport_category": "nba",
          "source": "both",
          "source_count": 2,
          "status": "open",
          \(tierLine)
          "top_outcomes": [
            {"id": 1, "name": "Boston Celtics", "probability": 0.44, "rendered_percent": 44},
            {"id": 2, "name": "Oklahoma City Thunder", "probability": 0.31, "rendered_percent": 31}
          ]
        }
        """.utf8))
    }

    private func decodeDistributionMarket(tier: String?) throws -> FeedFuturesData {
        let tierLine = tier.map { "\"confidence_tier\": \"\($0)\"," } ?? ""
        return try decoder().decode(FeedFuturesData.self, from: Data("""
        {
          "id": 915083,
          "name": "Next leader in the standings?",
          "sport": null,
          "sport_name": "Sports",
          "llm_sport_category": "nba",
          "source": "kalshi",
          "source_count": 1,
          "status": "open",
          \(tierLine)
          "discover_card": {
            "suggested_format": "outcome_distribution",
            "distribution_outcomes": [
              {"label": "Boston Celtics", "probability": 0.55, "rendered_percent": 55},
              {"label": "New York Knicks", "probability": 0.30, "rendered_percent": 30}
            ],
            "remaining_outcome_count": 2
          }
        }
        """.utf8))
    }

    private func decodeHeatMapMarket(tier: String?) throws -> FeedFuturesData {
        let tierLine = tier.map { "\"confidence_tier\": \"\($0)\"," } ?? ""
        return try decoder().decode(FeedFuturesData.self, from: Data("""
        {
          "id": 915084,
          "name": "How many points will they score?",
          "sport": null,
          "sport_name": "Sports",
          "llm_sport_category": "nba",
          "source": "kalshi",
          "source_count": 1,
          "status": "open",
          \(tierLine)
          "discover_card": {
            "suggested_format": "threshold_heatmap",
            "threshold_points": [
              {"label": "100+", "probability": 0.72, "rendered_percent": 72},
              {"label": "110+", "probability": 0.45, "rendered_percent": 45},
              {"label": "120+", "probability": 0.21, "rendered_percent": 21}
            ]
          }
        }
        """.utf8))
    }

    @MainActor
    private func mountDiscoverFuturesCard(market: FeedFuturesData) async throws -> MountedHarness {
        let state = DiscoverHarnessState()
        let navBinding = Binding<NavigationPath>(
            get: { NavigationPath() },
            set: { state.navRoutesCount = $0.count }
        )
        let cardWrapper = DiscoverFuturesHarnessWrapper(market: market, navBinding: navBinding, state: state)
        return try await mountView(cardWrapper, state: state)
    }

    @MainActor
    private func mountView<V: View>(
        _ view: V,
        state: DiscoverHarnessState = DiscoverHarnessState()
    ) async throws -> MountedHarness {
        let defaults = UserDefaults(suiteName: "SignalBars15082.\(UUID().uuidString)")!
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let scene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first
        let baselineWindows = Set((scene?.windows ?? []).map(ObjectIdentifier.init))
        let previous = scene?.windows.first { $0.isKeyWindow }
        let host = hostForMeasurement(
            view
                .frame(width: 390)
                .environmentObject(pins)
                .environment(\.colorScheme, .light)
        )
        host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = scene.map(UIWindow.init(windowScene:)) ?? UIWindow(frame: host.view.frame)
        window.frame = host.view.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        return MountedHarness(
            host: host,
            window: window,
            previous: previous,
            baselineWindows: baselineWindows,
            state: state
        )
    }

    private struct DiscoverFuturesHarnessWrapper: View {
        let market: FeedFuturesData
        let navBinding: Binding<NavigationPath>
        let state: DiscoverHarnessState
        @State private var isLiked = false

        var body: some View {
            NativeFuturesDiscoverCard(
                data: market,
                feedContext: "Two top contenders separate in late odds.",
                expandedContext: nil,
                navigationPath: navBinding
            )
            .environment(
                \.discoverCardLikeAction420D,
                DiscoverCardLikeAction420D(
                    itemKey: "futures:\(market.id)",
                    isLiked: isLiked,
                    pinType: "future",
                    pinId: market.id,
                    shareURL: URL(string: "https://bainluck.com/futures/\(market.id)"),
                    shareTitle: market.name,
                    onToggle: {
                        isLiked.toggle()
                        state.isLiked = isLiked
                        state.likeToggleCount += 1
                    }
                )
            )
        }
    }

    @MainActor
    private func waitForAccessibilityControl(exactLabel label: String, in host: UIViewController) async throws -> NSObject {
        var found: NSObject?
        let ok = await waitForCondition(on: host) {
            found = self.findAccessibilityControl(exactLabel: label, in: host.view)
            return found != nil && (found?.accessibilityFrame.width ?? 0) > 0
        }
        XCTAssertTrue(ok, "Expected accessibility control '\(label)'")
        return try XCTUnwrap(found)
    }

    private func findAccessibilityControl(exactLabel target: String, in root: NSObject) -> NSObject? {
        if root.accessibilityLabel == target { return root }
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        for child in children {
            if let found = findAccessibilityControl(exactLabel: target, in: child) { return found }
        }
        return nil
    }

    @MainActor
    private func windowHierarchyContainsText(
        _ needle: String,
        from host: UIViewController,
        window: UIWindow,
        ignoring baselineWindows: Set<ObjectIdentifier> = []
    ) -> Bool {
        var roots: [NSObject] = [host.view, window]
        if let presented = host.presentedViewController?.view {
            roots.append(presented)
        }
        if let scene = window.windowScene {
            for w in scene.windows where !baselineWindows.contains(ObjectIdentifier(w)) {
                roots.append(w)
                if let p = w.rootViewController?.presentedViewController?.view {
                    roots.append(p)
                }
            }
        }
        return roots.contains { containsText(needle, in: $0) }
    }

    private func containsText(_ needle: String, in root: NSObject) -> Bool {
        if let label = root.accessibilityLabel, label.contains(needle) { return true }
        if let value = root.accessibilityValue, value.contains(needle) { return true }
        if let uiLabel = root as? UILabel, let t = uiLabel.text, t.contains(needle) { return true }
        var children: [NSObject] = []
        if let elements = root.accessibilityElements as? [NSObject] { children += elements }
        let count = root.accessibilityElementCount()
        if count != NSNotFound, count > 0 {
            children += (0..<count).compactMap { root.accessibilityElement(at: $0) as? NSObject }
        }
        if let view = root as? UIView { children += view.subviews }
        return children.contains { containsText(needle, in: $0) }
    }

    @MainActor
    private func waitForCondition(
        on host: UIViewController,
        timeout: TimeInterval = 3,
        condition: () -> Bool
    ) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if condition() { return true }
            try? await Task.sleep(nanoseconds: 20_000_000)
        } while Date() < deadline
        return condition()
    }
}
