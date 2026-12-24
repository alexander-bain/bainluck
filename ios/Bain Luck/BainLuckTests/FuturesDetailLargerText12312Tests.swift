import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

@MainActor
final class FuturesDetailLargerText12312Tests: XCTestCase {

    func testFuturesDetailViewHasNoFixedSystemFontSizes() throws {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let sourceURL = repoRoot
            .appendingPathComponent("ios/Bain Luck/Bain Luck/Views/FuturesDetailView.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)

        let fixedRegex = try NSRegularExpression(pattern: #"\.font\(\.system\(size:\s*\d+"#)
        let fullRange = NSRange(source.startIndex..<source.endIndex, in: source)
        let matches = fixedRegex.matches(in: source, range: fullRange)
        XCTAssertTrue(
            matches.isEmpty,
            "FuturesDetailView.swift must scale all custom fonts via @ScaledMetric (#12312); found \(matches.count) fixed .font(.system(size: <number>)) calls."
        )
        XCTAssertTrue(
            source.contains("@ScaledMetric(relativeTo: .largeTitle) private var heroChanceSize12312"),
            "Expected @ScaledMetric heroChanceSize12312 in FuturesDetailView.swift"
        )
        XCTAssertTrue(
            source.contains("@Environment(\\.dynamicTypeSize) private var dynamicTypeSize"),
            "Expected @Environment(\\.dynamicTypeSize) in FuturesDetailView.swift"
        )
    }

    #if DEBUG && canImport(UIKit)
    private final class StubStreamHandle12312: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    @MainActor
    private final class StubDetailClient12312: FuturesDetailProviding {
        let market: FuturesMarketDetail
        init(_ market: FuturesMarketDetail) { self.market = market }
        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { market }
    }

    func testFuturesDetailViewRendersUnclippedAt390PtAccessibility5() async throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let marketJSON = """
        {
          "id": 912312,
          "name": "Who will win the 2027 Coastal League Championship?",
          "status": "open",
          "source": "kalshi",
          "sources": ["kalshi", "polymarket"],
          "llm_sport_category": "sports",
          "mutually_exclusive": true,
          "outcome_count": 3,
          "hook_description": "Consensus across prediction venues favors Harbor Falcons entering the final stretch.",
          "outcomes": [
            {"id": 1, "name": "Harbor Falcons", "probability": 0.62, "probability_change_24h": 0.03},
            {"id": 2, "name": "Bay Pelicans", "probability": 0.30, "probability_change_24h": -0.02},
            {"id": 3, "name": "River Otters", "probability": 0.08, "probability_change_24h": -0.01}
          ]
        }
        """
        let historyJSON = """
        {
          "market_id": 912312,
          "market_name": "Who will win the 2027 Coastal League Championship?",
          "hours": 168,
          "top": 0,
          "bucket_seconds": 3600,
          "timeline": [],
          "outcomes": []
        }
        """
        let market = try decoder.decode(FuturesMarketDetail.self, from: Data(marketJSON.utf8))
        let history = try decoder.decode(ProbabilityTimelineResponse.self, from: Data(historyJSON.utf8))

        let viewModel = FuturesDetailViewModel(
            marketId: market.id,
            client: StubDetailClient12312(market),
            makeStreamHandle: { _ in StubStreamHandle12312() }
        )
        await viewModel.load()

        let suite = "FuturesDetailLargerText12312Tests.ax5"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )

        let detailView = FuturesDetailView(
            marketId: market.id,
            viewModelForTest: viewModel,
            preloadedTimelineForTest: history
        )

        // 1. Live FuturesDetailView (NavigationStack + toolbar + Atlas page) at 390pt AX5.
        let page = NavigationStack { detailView }
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(NavigationCoordinator())
            .environmentObject(pins)
            .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)

        let pageImg = try await renderAX5(root: page, width: 390, height: 1800) {
            viewModel.setVisible(false)
        }
        if FileManager.default.fileExists(atPath: "/tmp/bf-12312-futures-renders/.capture"),
           let png = pageImg.pngData() {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-12312-futures-renders/futures-detail-ax5-390.png"))
        }
        let pageOCR = try ocrText(in: pageImg)
        for expected in ["Market Details", "Harbor Falcons", "62%", "Bay Pelicans", "30%", "River Otters", "8%"] {
            XCTAssertTrue(pageOCR.contains(expected), "AX5 FuturesDetailView page missing '\(expected)' in OCR: \(pageOCR)")
        }
        XCTAssertFalse(pageOCR.contains("…"), "AX5 FuturesDetailView page truncated text in OCR: \(pageOCR)")

        // 2. FuturesDetailView scaled hero + metadata + outcomes sections at 390pt AX5 (mounted inside ScrollView).
        let sectionsRoot = NavigationStack {
            FuturesDetailView(
                marketId: market.id,
                viewModelForTest: viewModel,
                preloadedTimelineForTest: history,
                renderLegacySectionsForTest12312: true
            )
        }
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)

        // Two pictures of a page that scrolls: its top, and the page scrolled down. #14887 put a title,
        // the range in words and three choices over an empty chart, so at this text size the second row
        // starts below the first picture. One taller picture stays blank: the simulator draws nothing
        // over 8,192 px, about 2,700 pt at 3x.
        let sectionsImg = try await renderAX5(root: sectionsRoot, width: 390, height: 2600) {
            viewModel.setVisible(false)
        }
        let lowerImg = try await renderAX5(root: sectionsRoot, width: 390, height: 2600, scrolledDown: 2000) {
            viewModel.setVisible(false)
        }
        if FileManager.default.fileExists(atPath: "/tmp/bf-12312-futures-renders/.capture"),
           let png = sectionsImg.pngData() {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-12312-futures-renders/futures-detail-sections-ax5-390.png"))
        }
        let sectionsOCR = try ocrText(in: sectionsImg) + " " + ocrText(in: lowerImg)
        for expected in ["SPORTS", "62%", "chance", "Harbor Falcons", "All Outcomes", "Bay Pelicans", "30%"] {
            XCTAssertTrue(sectionsOCR.contains(expected), "AX5 FuturesDetailView sections missing '\(expected)' in OCR: \(sectionsOCR)")
        }
        XCTAssertFalse(sectionsOCR.contains("…"), "AX5 FuturesDetailView sections truncated text in OCR: \(sectionsOCR)")
    }

    private func renderAX5<V: View>(
        root: V,
        width: CGFloat,
        height: CGFloat,
        scrolledDown: CGFloat = 0,
        cleanup: () -> Void
    ) async throws -> UIImage {
        let size = CGSize(width: width, height: height)
        let host = hostForMeasurement(root.frame(width: size.width, height: size.height, alignment: .top), at: .accessibility5)
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let window = UIWindow(frame: CGRect(origin: .zero, size: size))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            cleanup()
        }
        host.view.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(75))
        host.view.layoutIfNeeded()
        if scrolledDown > 0 {
            let page = try XCTUnwrap(DailyGameAXTreeCall227.firstScrollView(in: host.view))
            let end = max(0, page.contentSize.height + page.adjustedContentInset.bottom - page.bounds.height)
            page.setContentOffset(CGPoint(x: 0, y: min(scrolledDown, end)), animated: false)
            host.view.layoutIfNeeded()
            try await Task.sleep(for: .milliseconds(300))
            host.view.layoutIfNeeded()
        }

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        return UIGraphicsImageRenderer(size: size, format: format).image { _ in
            _ = host.view.drawHierarchy(in: CGRect(origin: .zero, size: size), afterScreenUpdates: true)
        }
    }

    private func ocrText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }
    #endif
}
