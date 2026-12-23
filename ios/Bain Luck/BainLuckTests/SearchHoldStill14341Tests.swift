import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SearchHoldStill14341Tests: XCTestCase {

    private final class DelayedDiscoveryService14341: ContainerDiscoveryLoading {
        let delayMs: UInt64
        let response: ContainerDiscoveryResponse

        init(delayMs: UInt64, response: ContainerDiscoveryResponse) {
            self.delayMs = delayMs
            self.response = response
        }

        func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
            if delayMs > 0 {
                try? await Task.sleep(nanoseconds: delayMs * 1_000_000)
            }
            return response
        }
    }

    private enum MockSearchError14341: Error {
        case failed
    }

    private final class DelayedPublicSetsService14341: BrowsePublicSetsLoading {
        let delayMs: UInt64
        let sets: [BrowsePublicSet402A]
        var shouldThrow = false

        init(delayMs: UInt64, sets: [BrowsePublicSet402A]) {
            self.delayMs = delayMs
            self.sets = sets
        }

        func loadPublicSets() async throws -> [BrowsePublicSet402A] {
            if delayMs > 0 {
                try? await Task.sleep(nanoseconds: delayMs * 1_000_000)
            }
            if shouldThrow {
                throw MockSearchError14341.failed
            }
            return sets
        }
    }

    private final class TraitContainer14341: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    private struct TextObservation14341 {
        let text: String
        let topPt: CGFloat
    }

    private func makeEmptyDiscovery() throws -> ContainerDiscoveryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
    }

    private var eightSets: [BrowsePublicSet402A] {
        [
            BrowsePublicSet402A(slug: "machinery-chess", title: "World Chess & Grandmaster", subtitle: "Chess · 4 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-bond", title: "The Next James Bond", subtitle: "Film · 6 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-climate", title: "Climate Shifts", subtitle: "Climate · 4 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-oscars", title: "Oscars 2027 Best Actor", subtitle: "Oscars · 6 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-afc-west", title: "AFC West Title Race", subtitle: "NFL · 4 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-ai", title: "AI & Big Tech Race", subtitle: "Business · 5 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-nba", title: "NBA Slate", subtitle: "NBA · 12 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "machinery-fed", title: "Fed Policy", subtitle: "Economics · 4 markets", imageURL: nil),
        ]
    }

    private func mountSearch(
        _ view: SearchView,
        dynamicTypeSize: DynamicTypeSize,
        height: CGFloat,
        navCoordinator: NavigationCoordinator? = nil
    ) -> (UIWindow, TraitContainer14341) {
        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .xxxLarge ? .extraExtraExtraLarge : .large
        let wrapped = NavigationStack { view }
            .environmentObject(navCoordinator ?? NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))
            .frame(width: width, height: height, alignment: .topLeading)
            .background(DS.surface)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)

        let host = hostForMeasurement(wrapped, at: dynamicTypeSize)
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

    private func snapshot(_ container: UIViewController, height: CGFloat) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat) throws -> [TextObservation14341] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let text = obs.topCandidates(1).first?.string else { return nil }
            let topPt = (1.0 - obs.boundingBox.maxY) * heightPt
            return TextObservation14341(text: text, topPt: topPt)
        }
    }

    private func topY(containing needle: String, in observations: [TextObservation14341]) -> CGFloat? {
        observations.first { $0.text.localizedCaseInsensitiveContains(needle) }?.topPt
    }

    private func changedPixelsCount(
        between beforeImg: UIImage,
        and afterImg: UIImage,
        maxYPoints: CGFloat,
        canvasHeight: CGFloat
    ) throws -> Int {
        let beforeCG = try XCTUnwrap(beforeImg.cgImage)
        let afterCG = try XCTUnwrap(afterImg.cgImage)
        XCTAssertEqual(beforeCG.width, afterCG.width)
        XCTAssertEqual(beforeCG.height, afterCG.height)
        let width = beforeCG.width
        let height = beforeCG.height
        let scale = CGFloat(height) / canvasHeight
        let bandHeight = max(0, min(height, Int(ceil(maxYPoints * scale))))
        guard bandHeight > 0 else { return 0 }
        let cropRect = CGRect(x: 0, y: 0, width: width, height: bandHeight)
        let beforeCrop = try XCTUnwrap(beforeCG.cropping(to: cropRect))
        let afterCrop = try XCTUnwrap(afterCG.cropping(to: cropRect))

        func rgbaBytes(_ cg: CGImage) throws -> [UInt8] {
            var bytes = [UInt8](repeating: 0, count: width * bandHeight * 4)
            let space = CGColorSpaceCreateDeviceRGB()
            let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
            let ctx = try XCTUnwrap(
                CGContext(
                    data: &bytes,
                    width: width,
                    height: bandHeight,
                    bitsPerComponent: 8,
                    bytesPerRow: width * 4,
                    space: space,
                    bitmapInfo: bitmapInfo
                )
            )
            ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: bandHeight))
            return bytes
        }

        let a = try rgbaBytes(beforeCrop)
        let b = try rgbaBytes(afterCrop)
        var diffPixels = 0
        var idx = 0
        while idx < a.count {
            if a[idx] != b[idx] || a[idx + 1] != b[idx + 1] || a[idx + 2] != b[idx + 2] || a[idx + 3] != b[idx + 3] {
                diffPixels += 1
            }
            idx += 4
        }
        return diffPixels
    }

    // MARK: - Tests

    func testColdUncachedEmptyStateHoldsCategoriesSportAndHintStillAtDefaultAndLargeText() async throws {
        let savedRecents = RecentSearches.load()
        RecentSearches.clear()
        defer {
            RecentSearches.clear()
            for q in savedRecents.reversed() {
                RecentSearches.save(q)
            }
        }

        let emptyDiscovery = try makeEmptyDiscovery()
        let trending = [
            TrendingQuery(query: "nba", count: 20),
            TrendingQuery(query: "nba finals", count: 14),
            TrendingQuery(query: "fed rate cut", count: 9),
        ]

        DailyGameAXTreeCall227.ensureAutomationEnabled()
        for (size, tag, height) in [
            (DynamicTypeSize.large, "default", CGFloat(1120)),
            (DynamicTypeSize.xxxLarge, "xxxl", CGFloat(1650)),
        ] {
            let searchView = SearchView(
                discoveryService: DelayedDiscoveryService14341(delayMs: 150, response: emptyDiscovery),
                previewSets: [],
                publicSetsService: DelayedPublicSetsService14341(delayMs: 550, sets: eightSets),
                trendingFetch: {
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    return TrendingSearchesResponse(trending: trending)
                }
            )
            let (window, container) = mountSearch(searchView, dynamicTypeSize: size, height: height)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            try? await Task.sleep(for: .milliseconds(60))
            let img0 = snapshot(container, height: height)
            let obs0 = try ocrObservations(img0, heightPt: height)
            let flat0 = obs0.map(\.text).joined(separator: " ")

            XCTAssertFalse(flat0.localizedCaseInsensitiveContains("EXPLORE"), "Explore fallback must not flash while loading [\(tag)]: \(flat0)")
            _ = try XCTUnwrap(topY(containing: "CATEGORIES", in: obs0), "Missing CATEGORIES at t=0 [\(tag)]: \(flat0)")
            _ = try XCTUnwrap(topY(containing: "Politics", in: obs0), "Missing Politics at t=0 [\(tag)]: \(flat0)")
            _ = try XCTUnwrap(topY(containing: "BROWSE BY SPORT", in: obs0), "Missing BROWSE BY SPORT at t=0 [\(tag)]: \(flat0)")
            _ = try XCTUnwrap(topY(containing: "Try searching for a team name", in: obs0), "Missing hint at t=0 [\(tag)]: \(flat0)")

            let catAX0 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("CATEGORIES") }),
                "Missing CATEGORIES AX at t=0 [\(tag)]"
            ).accessibilityFrame
            let polAX0 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0 == "Politics" }),
                "Missing Politics AX at t=0 [\(tag)]"
            ).accessibilityFrame
            let sportAX0 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("BROWSE BY SPORT") }),
                "Missing BROWSE BY SPORT AX at t=0 [\(tag)]"
            ).accessibilityFrame
            let hintAX0 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("Try searching for a team name") }),
                "Missing hint AX at t=0 [\(tag)]"
            ).accessibilityFrame

            try? await Task.sleep(for: .milliseconds(900))
            let img1 = snapshot(container, height: height)
            let obs1 = try ocrObservations(img1, heightPt: height)
            let flat1 = obs1.map(\.text).joined(separator: " ")

            _ = try XCTUnwrap(topY(containing: "CATEGORIES", in: obs1), "Missing CATEGORIES at t=1 [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "Politics", in: obs1), "Missing Politics at t=1 [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "BROWSE BY SPORT", in: obs1), "Missing BROWSE BY SPORT at t=1 [\(tag)]")
            _ = try XCTUnwrap(topY(containing: "Try searching for a team name", in: obs1), "Missing hint at t=1 [\(tag)]")

            let catAX1 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("CATEGORIES") }),
                "Missing CATEGORIES AX at t=1 [\(tag)]"
            ).accessibilityFrame
            let polAX1 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0 == "Politics" }),
                "Missing Politics AX at t=1 [\(tag)]"
            ).accessibilityFrame
            let sportAX1 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("BROWSE BY SPORT") }),
                "Missing BROWSE BY SPORT AX at t=1 [\(tag)]"
            ).accessibilityFrame
            let hintAX1 = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: container, matchingLabel: { $0.localizedCaseInsensitiveContains("Try searching for a team name") }),
                "Missing hint AX at t=1 [\(tag)]"
            ).accessibilityFrame

            XCTAssertLessThanOrEqual(abs(catAX1.minY - catAX0.minY), 1.0, "CATEGORIES shifted [\(tag)]: \(catAX0.minY) -> \(catAX1.minY)")
            XCTAssertLessThanOrEqual(abs(polAX1.minY - polAX0.minY), 1.0, "Politics shifted [\(tag)]: \(polAX0.minY) -> \(polAX1.minY)")
            XCTAssertLessThanOrEqual(abs(sportAX1.minY - sportAX0.minY), 1.0, "BROWSE BY SPORT shifted [\(tag)]: \(sportAX0.minY) -> \(sportAX1.minY)")
            XCTAssertLessThanOrEqual(abs(hintAX1.minY - hintAX0.minY), 1.0, "Hint shifted [\(tag)]: \(hintAX0.minY) -> \(hintAX1.minY)")

            let staticBottomPt = ceil(hintAX0.maxY)
            let changedAboveHint = try changedPixelsCount(between: img0, and: img1, maxYPoints: staticBottomPt, canvasHeight: height)
            XCTAssertEqual(
                changedAboveHint,
                0,
                "Pixels above Hint bottom (\(staticBottomPt)pt) changed [\(tag)]: \(changedAboveHint)"
            )

            XCTAssertTrue(flat1.contains("SETS"), "Missing SETS at t=1 [\(tag)]: \(flat1)")
            XCTAssertTrue(flat1.contains("World Chess & Grandmaster"), "Missing set pill at t=1 [\(tag)]: \(flat1)")
            XCTAssertTrue(flat1.contains("All sets"), "Missing 'All sets' pill at t=1 [\(tag)]: \(flat1)")
            XCTAssertTrue(flat1.contains("TRENDING"), "Missing TRENDING at t=1 [\(tag)]: \(flat1)")
            XCTAssertTrue(flat1.contains("NBA Finals"), "Missing NBA Finals pill at t=1 [\(tag)]: \(flat1)")
            XCTAssertFalse(flat1.localizedCaseInsensitiveContains("EXPLORE"), "EXPLORE must not appear when TRENDING loaded [\(tag)]: \(flat1)")

            let env = ProcessInfo.processInfo.environment
            if let outDir = env["BL_14341_SEARCH_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14341_SEARCH_RENDER_DIR"],
               !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(img0.pngData()).write(to: dir.appendingPathComponent("search-after-t0-\(tag)-390.png"))
                try XCTUnwrap(img1.pngData()).write(to: dir.appendingPathComponent("search-after-t1-\(tag)-390.png"))
            }
        }
    }

    func testWarmPreloadedSetsAndTrendingStayFrozenOnDifferingBackgroundResponses() async throws {
        let savedRecents = RecentSearches.load()
        RecentSearches.clear()
        defer {
            RecentSearches.clear()
            for q in savedRecents.reversed() {
                RecentSearches.save(q)
            }
        }

        let emptyDiscovery = try makeEmptyDiscovery()
        let warmSets = [
            BrowsePublicSet402A(slug: "warm-set-1", title: "Warm Set One", subtitle: "2 markets", imageURL: nil),
        ]
        let lateSets = [
            BrowsePublicSet402A(slug: "late-set-1", title: "Late Swapped Set", subtitle: "3 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "late-set-2", title: "Second Late Set", subtitle: "4 markets", imageURL: nil),
        ]

        let searchView = SearchView(
            discoveryService: DelayedDiscoveryService14341(delayMs: 120, response: emptyDiscovery),
            previewSets: warmSets,
            publicSetsService: DelayedPublicSetsService14341(delayMs: 250, sets: lateSets),
            preloadedTrendingSearches: [TrendingQuery(query: "Boston Celtics", count: 15)]
        )
        let (window, container) = mountSearch(searchView, dynamicTypeSize: .large, height: 1120)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(60))
        let obs0 = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let catY0 = try XCTUnwrap(topY(containing: "CATEGORIES", in: obs0))
        let hintY0 = try XCTUnwrap(topY(containing: "Try searching for a team name", in: obs0))

        try? await Task.sleep(for: .milliseconds(500))
        let obs1 = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let flat1 = obs1.map(\.text).joined(separator: " ")
        let catY1 = try XCTUnwrap(topY(containing: "CATEGORIES", in: obs1))
        let hintY1 = try XCTUnwrap(topY(containing: "Try searching for a team name", in: obs1))

        XCTAssertLessThanOrEqual(abs(catY1 - catY0), 1.0)
        XCTAssertLessThanOrEqual(abs(hintY1 - hintY0), 1.0)
        XCTAssertTrue(flat1.contains("Warm Set One"))
        XCTAssertFalse(flat1.contains("Late Swapped Set"), "Must not swap warm Sets while Search stays open: \(flat1)")
    }

    func testSearchTrendingCacheRoundTrip() {
        let suite = "SearchHoldStill14341.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        XCTAssertTrue(SearchTrendingCache14341.load(defaults: defaults).isEmpty)
        let sample = [
            TrendingQuery(query: "nba finals", count: 12),
            TrendingQuery(query: "fed rate cut", count: 7),
        ]
        SearchTrendingCache14341.save(sample, defaults: defaults)
        XCTAssertEqual(SearchTrendingCache14341.load(defaults: defaults), sample)
    }

    func testFailedTabReturnRefreshPreservesCommittedSetsAndTrending() async throws {
        let savedRecents = RecentSearches.load()
        RecentSearches.clear()
        defer {
            RecentSearches.clear()
            for q in savedRecents.reversed() {
                RecentSearches.save(q)
            }
        }

        let emptyDiscovery = try makeEmptyDiscovery()
        let publicSets = DelayedPublicSetsService14341(delayMs: 20, sets: eightSets)
        let shouldFailTrending = ManagedAtomicBool14341()
        let trending = [
            TrendingQuery(query: "NBA Finals", count: 42),
            TrendingQuery(query: "Fed Rate Cut", count: 18),
        ]

        let navCoordinator = NavigationCoordinator()
        navCoordinator.selectedTab = .search

        let searchView = SearchView(
            discoveryService: DelayedDiscoveryService14341(delayMs: 20, response: emptyDiscovery),
            previewSets: [],
            publicSetsService: publicSets,
            trendingFetch: {
                if await shouldFailTrending.value {
                    throw MockSearchError14341.failed
                }
                return TrendingSearchesResponse(trending: trending)
            }
        )
        let (window, container) = mountSearch(
            searchView,
            dynamicTypeSize: .large,
            height: 1120,
            navCoordinator: navCoordinator
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        try? await Task.sleep(for: .milliseconds(250))
        let obsBefore = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let flatBefore = obsBefore.map(\.text).joined(separator: " ")
        XCTAssertTrue(flatBefore.contains("World Chess & Grandmaster"), "Initial sets missing: \(flatBefore)")
        XCTAssertTrue(flatBefore.contains("NBA Finals"), "Initial trending missing: \(flatBefore)")
        XCTAssertFalse(flatBefore.localizedCaseInsensitiveContains("EXPLORE"))
        let catYBefore = try XCTUnwrap(topY(containing: "CATEGORIES", in: obsBefore))
        let trendYBefore = try XCTUnwrap(topY(containing: "TRENDING", in: obsBefore))

        publicSets.shouldThrow = true
        await shouldFailTrending.set(true)

        navCoordinator.selectedTab = .feed
        try? await Task.sleep(for: .milliseconds(50))
        navCoordinator.selectedTab = .search
        try? await Task.sleep(for: .milliseconds(250))

        let obsAfter = try ocrObservations(snapshot(container, height: 1120), heightPt: 1120)
        let flatAfter = obsAfter.map(\.text).joined(separator: " ")
        XCTAssertTrue(flatAfter.contains("SETS"), "Failed refresh wiped SETS: \(flatAfter)")
        XCTAssertTrue(flatAfter.contains("World Chess & Grandmaster"), "Failed refresh wiped Sets pills: \(flatAfter)")
        XCTAssertTrue(flatAfter.contains("TRENDING"), "Failed refresh wiped TRENDING: \(flatAfter)")
        XCTAssertTrue(flatAfter.contains("NBA Finals"), "Failed refresh wiped Trending pills: \(flatAfter)")
        XCTAssertFalse(flatAfter.localizedCaseInsensitiveContains("EXPLORE"), "Failed refresh fell back to EXPLORE: \(flatAfter)")

        let catYAfter = try XCTUnwrap(topY(containing: "CATEGORIES", in: obsAfter))
        let trendYAfter = try XCTUnwrap(topY(containing: "TRENDING", in: obsAfter))
        XCTAssertLessThanOrEqual(abs(catYAfter - catYBefore), 1.0, "CATEGORIES shifted after failed refresh")
        XCTAssertLessThanOrEqual(abs(trendYAfter - trendYBefore), 1.0, "TRENDING shifted after failed refresh")
    }
}

private actor ManagedAtomicBool14341 {
    private(set) var value = false
    func set(_ newValue: Bool) { value = newValue }
}
#endif
