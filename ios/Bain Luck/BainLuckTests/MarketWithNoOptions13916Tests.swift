import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
import Vision
#endif

/// `#13916` — An open (or withdrawn) market with zero options never renders a
/// blank options area or `"All Outcomes"` + sort chips on iPhone. It displays the
/// same plain-English explanation as Web/server (`NO_OPTIONS_NOTE` from `#16449`),
/// while markets with options keep their normal headline rows and headings.
@MainActor
final class MarketWithNoOptions13916Tests: XCTestCase {

    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-27T18:00:00Z")!

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    private func makeMarket(
        id: Int = 9913916,
        name: String = "Loudest band in June?",
        category: String = "entertainment",
        status: String = "open",
        source: String = "kalshi",
        description: String? = nil,
        outcomes: [[String: Any]] = []
    ) -> FuturesMarketDetail {
        var dict: [String: Any] = [
            "id": id,
            "name": name,
            "category": category,
            "llm_sport_category": category,
            "status": status,
            "source": source,
            "outcomes": outcomes,
        ]
        if let description {
            dict["description"] = description
        }
        let data = try! JSONSerialization.data(withJSONObject: dict)
        return try! makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    private func makePricedOutcomes() -> [[String: Any]] {
        [
            [
                "id": 101,
                "name": "Harbor Brass",
                "probability": 0.62,
                "observed_at": "2026-12-27T17:55:00Z",
                "last_updated": "2026-12-27T17:55:00Z",
            ],
            [
                "id": 102,
                "name": "Pine Trio",
                "probability": 0.38,
                "observed_at": "2026-12-27T17:55:00Z",
                "last_updated": "2026-12-27T17:55:00Z",
            ],
        ]
    }

    func testEmptyOptionsMessageMatchesServerAndWebContract() {
        let openNoDescription = makeMarket(status: "open", description: nil, outcomes: [])
        XCTAssertEqual(
            FuturesAtlasPresentation11666.emptyOptionsMessage(for: openNoDescription),
            "No options are available for this market."
        )

        let openWithVenueDescription = makeMarket(
            status: "open",
            description: "Venue description that lives under Settlement rules.",
            outcomes: []
        )
        XCTAssertEqual(
            FuturesAtlasPresentation11666.emptyOptionsMessage(for: openWithVenueDescription),
            "No options are available for this market."
        )

        let withdrawn = makeMarket(status: "withdrawn", description: nil, outcomes: [])
        XCTAssertEqual(
            FuturesAtlasPresentation11666.emptyOptionsMessage(for: withdrawn),
            "This market is no longer offered."
        )

        let withOptions = makeMarket(status: "open", outcomes: makePricedOutcomes())
        XCTAssertNil(FuturesAtlasPresentation11666.emptyOptionsMessage(for: withOptions))
    }

    #if os(iOS)
    private func renderAndOCR(
        _ view: some View,
        dynamicType: DynamicTypeSize = .large,
        style: UIUserInterfaceStyle = .light,
        fileName: String? = nil
    ) throws -> String {
        let width: CGFloat = 390
        let height: CGFloat = dynamicType >= .accessibility1 ? 844 : 620
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let host = hostForMeasurement(
            view
                .frame(width: width, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, style == .dark ? .dark : .light)
                .environment(\.horizontalSizeClass, .compact),
            at: dynamicType
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.15))

        let renderer = UIGraphicsImageRenderer(size: bounds.size)
        let image = renderer.image { _ in
            _ = host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }

        let env = ProcessInfo.processInfo.environment
        if let fileName,
           let renderDir = env["MARKET_13916_RENDER_DIR"] ?? env["TEST_RUNNER_MARKET_13916_RENDER_DIR"],
           !renderDir.isEmpty,
           let png = image.pngData() {
            let dirURL = URL(fileURLWithPath: renderDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            try png.write(to: dirURL.appendingPathComponent(fileName))
        }

        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.recognitionLanguages = ["en-US"]
        req.automaticallyDetectsLanguage = false
        try VNImageRequestHandler(cgImage: XCTUnwrap(image.cgImage), options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }

    func testAtlasPageShowsNoOptionsExplanationOnFirstScreenAtDefaultAndAX5() throws {
        let emptyMarket = makeMarket(status: "open", description: nil, outcomes: [])
        let atlasEmpty = ScrollView {
            FuturesAtlasPageView11666(
                market: emptyMarket,
                marketId: emptyMarket.id,
                shareMessage: emptyMarket.name,
                onShare: {},
                golfTournamentStart: nil,
                golfTournamentEnd: nil,
                chartRefreshToken: 0,
                representation: .source,
                referenceNow: referenceNow
            )
        }

        let defaultText = try renderAndOCR(atlasEmpty, dynamicType: .large, fileName: "after-13916-atlas-empty-default-390.png")
        XCTAssertTrue(defaultText.contains("No options are available"), "Missing empty-options message at default text: \(defaultText)")
        XCTAssertTrue(defaultText.contains("for this market"), "Empty-options message truncated at default text: \(defaultText)")
        XCTAssertFalse(defaultText.localizedCaseInsensitiveContains("All Outcomes"), "Unexpected All Outcomes header: \(defaultText)")
        XCTAssertFalse(defaultText.localizedCaseInsensitiveContains("No recent probability"), "Unexpected stale-price copy: \(defaultText)")

        let ax5Text = try renderAndOCR(atlasEmpty, dynamicType: .accessibility5, fileName: "after-13916-atlas-empty-ax5-390.png")
        XCTAssertTrue(ax5Text.contains("No options are available"), "Missing empty-options message at AX5: \(ax5Text)")
        XCTAssertTrue(ax5Text.contains("for this market"), "Empty-options message truncated at AX5: \(ax5Text)")
        XCTAssertFalse(ax5Text.localizedCaseInsensitiveContains("All Outcomes"), "Unexpected All Outcomes header at AX5: \(ax5Text)")

        // Withdrawn market with zero options shows "This market is no longer offered."
        let withdrawnMarket = makeMarket(status: "withdrawn", description: nil, outcomes: [])
        let withdrawnText = try renderAndOCR(
            ScrollView {
                FuturesAtlasPageView11666(
                    market: withdrawnMarket,
                    marketId: withdrawnMarket.id,
                    shareMessage: withdrawnMarket.name,
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    referenceNow: referenceNow
                )
            },
            dynamicType: .large,
            fileName: "after-13916-atlas-withdrawn-default-390.png"
        )
        XCTAssertTrue(withdrawnText.contains("This market is no longer offered"), "Missing withdrawn message: \(withdrawnText)")

        // Comparison: market WITH options keeps its normal rows and never shows the empty message.
        let populatedMarket = makeMarket(status: "open", outcomes: makePricedOutcomes())
        let populatedText = try renderAndOCR(
            ScrollView {
                FuturesAtlasPageView11666(
                    market: populatedMarket,
                    marketId: populatedMarket.id,
                    shareMessage: populatedMarket.name,
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    referenceNow: referenceNow
                )
            },
            dynamicType: .large,
            fileName: "after-13916-atlas-with-options-default-390.png"
        )
        XCTAssertTrue(populatedText.contains("Harbor Brass"), "Populated market missing option row: \(populatedText)")
        XCTAssertTrue(populatedText.contains("62%"), "Populated market missing percentage: \(populatedText)")
        XCTAssertFalse(populatedText.contains("No options are available"), "Populated market should not show empty message: \(populatedText)")
    }

    private final class StubStreamHandle13916: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    @MainActor
    private final class StubDetailClient13916: FuturesDetailProviding {
        let market: FuturesMarketDetail
        init(_ market: FuturesMarketDetail) { self.market = market }
        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { market }
    }

    func testLegacyFuturesDetailViewHidesAllOutcomesAndSortChipsWhenEmpty() async throws {
        let emptyMarket = makeMarket(status: "open", description: nil, outcomes: [])
        let vm = FuturesDetailViewModel(
            marketId: emptyMarket.id,
            client: StubDetailClient13916(emptyMarket),
            makeStreamHandle: { _ in StubStreamHandle13916() }
        )
        await vm.load()
        defer { vm.setVisible(false) }

        let suite = "MarketWithNoOptions13916Tests-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )

        let legacyText = try renderAndOCR(
            NavigationStack {
                FuturesDetailView(
                    marketId: emptyMarket.id,
                    viewModelForTest: vm,
                    renderLegacySectionsForTest12312: true
                )
            }
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(NavigationCoordinator())
            .environmentObject(pins)
            .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: [])),
            dynamicType: .large,
            fileName: "after-13916-legacy-empty-default-390.png"
        )
        XCTAssertTrue(legacyText.contains("No options are available"), "Legacy view missing empty-options message: \(legacyText)")
        XCTAssertFalse(legacyText.localizedCaseInsensitiveContains("All Outcomes"), "Legacy view must hide All Outcomes heading: \(legacyText)")
    }
    #endif
}
