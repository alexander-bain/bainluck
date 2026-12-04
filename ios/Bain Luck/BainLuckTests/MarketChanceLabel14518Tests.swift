import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

@MainActor
final class MarketChanceLabel14518Tests: XCTestCase {

    // MARK: - Unit Guards (592: A)

    func testActiveMarketsAppendChanceAndPreserveSubOneAndAbove99Guards() {
        XCTAssertEqual(
            MarketChanceLabel14518.heroChanceText(probability: 0.74, renderedPercent: nil),
            "74% chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroAccessibilityLabel(probability: 0.74, renderedPercent: nil),
            "74 percent chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroChanceText(probability: 0.004, renderedPercent: nil),
            "<1% chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroAccessibilityLabel(probability: 0.004, renderedPercent: nil),
            "less than 1 percent chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroChanceText(probability: 0.996, renderedPercent: nil),
            ">99% chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroAccessibilityLabel(probability: 0.996, renderedPercent: nil),
            "more than 99 percent chance"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroChanceText(probability: 0.595, renderedPercent: 60),
            "60% chance"
        )
    }

    func testResolvedWinnerOmitsChanceAndKeepsWholeResult() {
        XCTAssertEqual(
            MarketChanceLabel14518.heroChanceText(probability: 1.0, renderedPercent: 100, isResolved: true),
            "100%"
        )
        XCTAssertEqual(
            MarketChanceLabel14518.heroAccessibilityLabel(probability: 1.0, renderedPercent: 100, isResolved: true),
            "100 percent"
        )
    }

    // MARK: - 390pt Light / Dark & Default / xxxLarge Renders

    #if DEBUG && canImport(UIKit)
    private final class StubStreamHandle14518: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    @MainActor
    private final class StubDetailClient14518: FuturesDetailProviding {
        let market: FuturesMarketDetail
        init(_ market: FuturesMarketDetail) { self.market = market }
        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { market }
    }

    func testCardAndDetailHeroRender74PercentChanceInLightDarkDefaultAndLargeText() async throws {
        let renderDir = ProcessInfo.processInfo.environment["TEST_RUNNER_CHANCE_14518_RENDER_DIR"]
            .flatMap { $0.isEmpty ? nil : $0 } ?? "/tmp/renders-14518"
        try FileManager.default.createDirectory(
            atPath: renderDir,
            withIntermediateDirectories: true,
            attributes: nil
        )

        let configs: [(name: String, scheme: ColorScheme, typeSize: DynamicTypeSize)] = [
            ("light-default", .light, .large),
            ("dark-default", .dark, .large),
            ("light-xxxlarge", .light, .xxxLarge),
            ("dark-xxxlarge", .dark, .xxxLarge),
        ]

        for config in configs {
            let cardImage = try renderDiscoverCard(scheme: config.scheme, typeSize: config.typeSize)
            let cardHeroText = try recognizeText(in: cardImage, maxHeight: cardImage.size.height)
            XCTAssertTrue(
                cardHeroText.localizedCaseInsensitiveContains("chance"),
                "Discover card hero missing 'chance' for \(config.name): \(cardHeroText)"
            )
            XCTAssertTrue(
                cardHeroText.contains("74"),
                "Discover card hero missing '74' for \(config.name): \(cardHeroText)"
            )
            try savePNG(cardImage, to: "\(renderDir)/14518-card-\(config.name)-390.png")

            let detailImage = try await renderDetailTop(scheme: config.scheme, typeSize: config.typeSize)
            let detailHeroText = try recognizeText(in: detailImage, maxHeight: detailImage.size.height)
            XCTAssertTrue(
                detailHeroText.localizedCaseInsensitiveContains("chance"),
                "Market detail hero missing 'chance' for \(config.name): \(detailHeroText)"
            )
            XCTAssertTrue(
                detailHeroText.contains("74"),
                "Market detail hero missing '74' for \(config.name): \(detailHeroText)"
            )
            try savePNG(detailImage, to: "\(renderDir)/14518-detail-\(config.name)-390.png")
        }
    }

    private func renderDiscoverCard(scheme: ColorScheme, typeSize: DynamicTypeSize) throws -> UIImage {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = """
        {
          "id": 914518,
          "name": "Who will win the 2026 Presidency?",
          "sport": "politics",
          "llm_sport_category": "politics",
          "source": "polymarket",
          "source_count": 2,
          "sources": ["kalshi", "polymarket"],
          "status": "open",
          "mutually_exclusive": true,
          "outcome_count": 3,
          "top_outcomes": [
            {"id": 1, "name": "Candidate A", "probability": 0.74, "probability_change_24h": 0.03},
            {"id": 2, "name": "Candidate B", "probability": 0.21, "probability_change_24h": -0.02},
            {"id": 3, "name": "Candidate C", "probability": 0.05, "probability_change_24h": -0.01}
          ]
        }
        """
        let data = try decoder.decode(FeedFuturesData.self, from: Data(json.utf8))
        let suite = "MarketChanceLabel14518Tests.card.\(scheme).\(typeSize)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let view = NativeFuturesDiscoverCard(
            data: data,
            feedContext: nil,
            expandedContext: nil,
            navigationPath: .constant(NavigationPath())
        )
        .padding(16)
        .frame(width: 390, alignment: .top)
        .background(Color(.systemGroupedBackground))
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
        .environment(\.colorScheme, scheme)

        let controller = hostForMeasurement(view, at: typeSize)
        controller.overrideUserInterfaceStyle = scheme == ColorScheme.dark ? UIUserInterfaceStyle.dark : UIUserInterfaceStyle.light
        controller.view.backgroundColor = UIColor.clear
        let targetSize = controller.sizeThatFits(in: CGSize(width: 390, height: 1200))
        controller.view.bounds = CGRect(origin: .zero, size: CGSize(width: 390, height: max(targetSize.height, 420)))
        controller.view.layoutIfNeeded()

        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        return UIGraphicsImageRenderer(size: controller.view.bounds.size, format: format).image { _ in
            controller.view.drawHierarchy(in: controller.view.bounds, afterScreenUpdates: true)
        }
    }

    private func renderDetailTop(scheme: ColorScheme, typeSize: DynamicTypeSize) async throws -> UIImage {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let marketJSON = """
        {
          "id": 914518,
          "name": "Will Candidate A win the 2026 Presidency?",
          "status": "open",
          "source": "polymarket",
          "sources": ["kalshi", "polymarket"],
          "llm_sport_category": "politics",
          "mutually_exclusive": true,
          "outcome_count": 1,
          "outcomes": [
            {"id": 1, "name": "Candidate A", "probability": 0.74, "probability_change_24h": 0.03}
          ]
        }
        """
        let historyJSON = """
        {
          "market_id": 914518,
          "market_name": "Will Candidate A win the 2026 Presidency?",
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
            client: StubDetailClient14518(market),
            makeStreamHandle: { _ in StubStreamHandle14518() }
        )
        await viewModel.load()

        let suite = "MarketChanceLabel14518Tests.\(scheme).\(typeSize)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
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
        .environment(\.colorScheme, scheme)

        let size = CGSize(width: 390, height: 640)
        let host = hostForMeasurement(page.frame(width: size.width, height: size.height), at: typeSize)
        host.overrideUserInterfaceStyle = scheme == ColorScheme.dark ? UIUserInterfaceStyle.dark : UIUserInterfaceStyle.light
        host.traitOverrides.horizontalSizeClass = .compact
        let window = UIWindow(frame: CGRect(origin: .zero, size: size))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            viewModel.setVisible(false)
        }
        host.view.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(75))
        host.view.layoutIfNeeded()

        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        return UIGraphicsImageRenderer(size: size, format: format).image { _ in
            _ = host.view.drawHierarchy(in: CGRect(origin: .zero, size: size), afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage, maxHeight: CGFloat) throws -> String {
        let frame = try XCTUnwrap(image.cgImage)
        let cropHeight = min(CGFloat(frame.height), maxHeight * image.scale)
        let crop = try XCTUnwrap(frame.cropping(to: CGRect(x: 0, y: 0, width: CGFloat(frame.width), height: cropHeight)))
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: crop).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }

    private func savePNG(_ image: UIImage, to path: String) throws {
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: URL(fileURLWithPath: path))
    }
    #endif
}
