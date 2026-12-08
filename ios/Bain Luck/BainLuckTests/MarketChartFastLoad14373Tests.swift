import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class MarketChartFastLoad14373Tests: XCTestCase {

    // MARK: - Ephemeral HTTP Spy

    private final class Origin14373: URLProtocol {
        nonisolated(unsafe) static var requests: [URLRequest] = []
        private static let lock = NSLock()

        static func reset() {
            lock.lock()
            requests = []
            lock.unlock()
        }

        static func recordedRequests() -> [URLRequest] {
            lock.lock()
            defer { lock.unlock() }
            return requests
        }

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            Self.lock.lock()
            Self.requests.append(request)
            Self.lock.unlock()

            let path = request.url?.path ?? ""
            let body: String
            if path.hasSuffix("/history") {
                body = """
                {"market_id":108326,"market_name":"Who will be inaugurated U.S. president in 2029?","hours":168,"actual_hours":168,"outcomes":[{"outcome_id":1591729,"name":"Jon Ossoff","history":[{"timestamp":"2026-12-01T12:00:00Z","probability":0.165},{"timestamp":"2026-12-02T12:00:00Z","probability":0.17}]}],"coverage_hours":24.0,"observation_times":2}
                """
            } else {
                body = """
                {"market_id":108326,"market_name":"Who will be inaugurated U.S. president in 2029?","hours":168,"top":10,"bucket_seconds":3600,"timeline":[{"timestamp":"2026-12-01T12:00:00Z","outcomes":{"Jon Ossoff":0.165}},{"timestamp":"2026-12-02T12:00:00Z","outcomes":{"Jon Ossoff":0.17}}],"outcomes":[{"id":1591729,"name":"Jon Ossoff","current_probability":0.17,"rendered_percent":17}],"coverage_hours":24.0,"observation_times":2}
                """
            }
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 200,
                httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }

        override func stopLoading() {}
    }

    private func makeTestAPIClient() -> APIClient {
        Origin14373.reset()
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [Origin14373.self]
        return APIClient(session: URLSession(configuration: config))
    }

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func makeMarket(
        id: Int,
        name: String,
        outcomes: [[String: Any]]
    ) throws -> FuturesMarketDetail {
        let dict: [String: Any] = [
            "id": id,
            "name": name,
            "category": "politics",
            "llm_sport_category": "politics",
            "status": "active",
            "source": "kalshi",
            "mutually_exclusive": true,
            "resolution_date": "2029-01-20T17:00:00Z",
            "bookmakers": ["kalshi"],
            "outcomes": outcomes,
        ]
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try makeDecoder().decode(FuturesMarketDetail.self, from: data)
    }

    private func makePresidentialMarket53() throws -> FuturesMarketDetail {
        var outcomes: [[String: Any]] = [
            ["id": 1591729, "name": "Jon Ossoff", "probability": 0.17, "observed_at": "2026-12-03T03:00:00Z"],
            ["id": 1591730, "name": "Alexandria Ocasio-Cortez", "probability": 0.12, "observed_at": "2026-12-03T03:00:00Z"],
            ["id": 1591731, "name": "Marco Rubio", "probability": 0.10, "observed_at": "2026-12-03T03:00:00Z"],
            ["id": 1591732, "name": "J.D. Vance", "probability": 0.10, "observed_at": "2026-12-03T03:00:00Z"],
        ]
        for idx in 5...43 {
            outcomes.append([
                "id": 1591800 + idx,
                "name": "Candidate \(idx)",
                "probability": max(0.005, 0.08 - Double(idx) * 0.0015),
                "observed_at": "2026-12-03T03:00:00Z",
            ])
        }
        for idx in 44...53 {
            outcomes.append([
                "id": 1591900 + idx,
                "name": "Unpriced Candidate \(idx)",
            ])
        }
        return try makeMarket(
            id: 108326,
            name: "Who will be inaugurated U.S. president in 2029?",
            outcomes: outcomes
        )
    }

    private func makeQuantityLadder15With50sOutsideTop10() throws -> FuturesMarketDetail {
        var outcomes: [[String: Any]] = []
        // 10 high-probability rungs (95% down to 80%)
        for idx in 1...10 {
            outcomes.append([
                "id": 8000 + idx,
                "name": "Over \(idx).5",
                "probability": 0.96 - Double(idx) * 0.015,
                "observed_at": "2026-12-03T03:00:00Z",
            ])
        }
        // 4 middle rungs around 50% sit at ranks #11-#14 by probability
        let midProbs = [0.54, 0.51, 0.49, 0.46]
        for (offset, p) in midProbs.enumerated() {
            let idx = 11 + offset
            outcomes.append([
                "id": 8000 + idx,
                "name": "Over \(idx).5",
                "probability": p,
                "observed_at": "2026-12-03T03:00:00Z",
            ])
        }
        outcomes.append([
            "id": 8015,
            "name": "Over 15.5",
            "probability": 0.20,
            "observed_at": "2026-12-03T03:00:00Z",
        ])
        return try makeMarket(
            id: 908326,
            name: "How many inches of rain?",
            outcomes: outcomes
        )
    }

    // MARK: - 1. First-screen top count selection

    func testFirstScreenTimelineTopUses10ForLargeFieldAnd50ForOutOfTop10Ladder() throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
        let presidential = try makePresidentialMarket53()
        let presPresentation = FuturesAtlasPresentation11666.build(market: presidential, selectedOutcomeId: nil, now: now)
        let presHeadline = FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: presPresentation.body)
        XCTAssertEqual(presHeadline.count, 4)
        XCTAssertEqual(
            FuturesAtlasPresentation11666.firstScreenTimelineTop192A(market: presidential, headlineRows: presHeadline),
            10,
            "53-outcome presidential market headline contenders sit inside top 10 and must request top=10 instead of top=50"
        )

        let ladder = try makeQuantityLadder15With50sOutsideTop10()
        let ladderPresentation = FuturesAtlasPresentation11666.build(market: ladder, selectedOutcomeId: nil, now: now)
        XCTAssertEqual(ladderPresentation.body.shape, .quantityLadder)
        let ladderHeadline = FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: ladderPresentation.body)
        XCTAssertEqual(ladderHeadline.count, 4)
        XCTAssertEqual(
            FuturesAtlasPresentation11666.firstScreenTimelineTop192A(market: ladder, headlineRows: ladderHeadline),
            50,
            "Quantity ladder whose 50%-centered headline rows fall outside top 10 must keep top=50"
        )
    }

    // MARK: - 2. Cache bypass vs warm cache flag on APIClient

    func testAPIClientChartReadsAllowCacheWhenFreshFalseAndKeepFreshTrueByDefault() async throws {
        let client = makeTestAPIClient()

        _ = try await client.fetchProbabilityTimeline(
            marketId: 108326,
            top: 10,
            hours: 168,
            representation: .verifiedTitle,
            fresh: false
        )
        _ = try await client.fetchFuturesHistory(
            marketId: 108326,
            hours: 168,
            topN: 10,
            fresh: false
        )
        _ = try await client.fetchProbabilityTimeline(marketId: 108326, hours: 168)
        _ = try await client.fetchFuturesHistory(marketId: 108326, hours: 168)

        let reqs = Origin14373.recordedRequests()
        XCTAssertEqual(reqs.count, 4)

        func queryMap(_ req: URLRequest) -> [String: String] {
            let items = URLComponents(url: req.url!, resolvingAgainstBaseURL: false)?.queryItems ?? []
            return Dictionary(uniqueKeysWithValues: items.compactMap { item in
                item.value.map { (item.name, $0) }
            })
        }

        let initialTimelineQuery = queryMap(reqs[0])
        XCTAssertEqual(initialTimelineQuery["top"], "10")
        XCTAssertEqual(initialTimelineQuery["hours"], "168")
        XCTAssertEqual(initialTimelineQuery["representation"], "verified_title")
        XCTAssertNil(initialTimelineQuery["fresh"], "fresh=false initial load must omit fresh=true so warm server cache is served")

        let initialHistoryQuery = queryMap(reqs[1])
        XCTAssertEqual(initialHistoryQuery["top_n"], "10")
        XCTAssertEqual(initialHistoryQuery["hours"], "168")
        XCTAssertNil(initialHistoryQuery["fresh"], "fresh=false initial history must omit fresh=true so warm server cache is served")

        let defaultTimelineQuery = queryMap(reqs[2])
        XCTAssertEqual(defaultTimelineQuery["top"], "50")
        XCTAssertEqual(defaultTimelineQuery["fresh"], "true")

        let defaultHistoryQuery = queryMap(reqs[3])
        XCTAssertEqual(defaultHistoryQuery["top_n"], "50")
        XCTAssertEqual(defaultHistoryQuery["fresh"], "true")
    }

    // MARK: - 3. Load key & top helper contracts

    func testInitialChartLoadKeyIgnoresEarlyRefreshTokenUntilDataLands() {
        XCTAssertEqual(EvolutionChartView.loadKeyRefreshToken(hasLoadedData: false, refreshToken: 0), 0)
        XCTAssertEqual(EvolutionChartView.loadKeyRefreshToken(hasLoadedData: false, refreshToken: 3), 0)
        XCTAssertEqual(EvolutionChartView.loadKeyRefreshToken(hasLoadedData: true, refreshToken: 3), 3)

        XCTAssertEqual(EvolutionChartView.requestedTopCount(isFirstScreenInline: true, firstScreenLimit: 10), 10)
        XCTAssertEqual(EvolutionChartView.requestedTopCount(isFirstScreenInline: false, firstScreenLimit: 10), 50)
    }

    // MARK: - 4. Centered loading card + loaded Simulator renders at 390pt

    #if os(iOS)
    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["BUILDER_C_RENDER_14373_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    private func mountHarness<V: View>(
        _ view: V,
        typeSize: DynamicTypeSize = .large,
        scheme: ColorScheme = .light,
        width: CGFloat = 390,
        height: CGFloat = 852
    ) -> (host: UIViewController, window: UIWindow, tearDown: () -> Void) {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height, alignment: .top),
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
        return (host, window, {
            window.isHidden = true
            window.rootViewController = nil
        })
    }

    private func snapshot(host: UIViewController, bounds: CGRect, loops: Int = 6) -> UIImage {
        host.view.frame = bounds
        for _ in 0..<loops {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func findActivityIndicatorFrame(in view: UIView, root: UIView) -> CGRect? {
        if let indicator = view as? UIActivityIndicatorView {
            return indicator.convert(indicator.bounds, to: root)
        }
        for child in view.subviews {
            if let found = findActivityIndicatorFrame(in: child, root: root) {
                return found
            }
        }
        return nil
    }

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    func testLoadingStateCentersSpinnerInsideCardAndLoadedRendersCleanlyAt390() throws {
        let market = try makePresidentialMarket53()
        let defaults = UserDefaults(suiteName: "MarketChartFastLoad14373.\(UUID().uuidString)")!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        // 4A. Loading card centers spinner inside 390pt card (never floating on the left margin),
        // with injected stand-in fetchers holding the load open so it never depends on production network.
        let refNow = ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
        let presentation = FuturesAtlasPresentation11666.build(
            market: market,
            selectedOutcomeId: nil,
            now: refNow
        )
        let headlineRows = FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: presentation.body)
        let allFieldLabel = FuturesAtlasPresentation11666.allFieldLinkLabel192A(
            market: market,
            body: presentation.body
        )
        let holdTimelineOpen: EvolutionChartView.TimelineFetcher = { _, _, _, _, _, _ in
            try await Task.sleep(nanoseconds: 60_000_000_000)
            throw CancellationError()
        }
        let holdHistoryOpen: EvolutionChartView.HistoryFetcher = { _, _, _, _, _ in
            try await Task.sleep(nanoseconds: 60_000_000_000)
            throw CancellationError()
        }
        ProductionNetworkBlockerURLProtocol15087.resetRecordedBlockedRequests()
        let loadingRoot = NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    FuturesAtlasHeadlineCard192A(
                        market: market,
                        header: presentation.header,
                        headlineRows: headlineRows,
                        allFieldLabel: allFieldLabel,
                        isNumericallyOrdered: presentation.body.shape.isNumericallyOrdered,
                        timelineOutcomes: nil,
                        onOpenDetails: {},
                        onOpenFullField: {},
                        foldedNames: presentation.body.foldedNames
                    )
                    EvolutionChartView(
                        marketId: 108326,
                        hours: 168,
                        height: EvolutionChartView.defaultFirstScreenHeight192A,
                        refreshToken: 0,
                        representation: .source,
                        expectation: FuturesAtlasPresentation11666.chartExpectation(
                            market: market,
                            presentation: presentation,
                            representation: .source
                        ),
                        withheldCurrentOutcomeIds: FuturesAtlasPresentation11666.withheldCurrentOutcomeIds(
                            presentation: presentation
                        ),
                        firstScreenCompact192A: true,
                        chartTitle192A: FuturesAtlasPresentation11666.chartCardTitle192A(
                            market: market,
                            shape: presentation.body.shape
                        ),
                        headlineContenderNames: headlineRows.map(\.name),
                        footerCaption192A: FuturesAtlasPresentation11666.chartFooterCaption192A(
                            market: market,
                            shape: presentation.body.shape
                        ),
                        allFieldButtonLabel: allFieldLabel,
                        onOpenAllField: allFieldLabel != nil ? {} : nil,
                        preloadedTimeline: nil,
                        referenceNow: refNow,
                        firstScreenOutcomeLimit192A: FuturesAtlasPresentation11666.firstScreenTimelineTop192A(
                            market: market,
                            headlineRows: headlineRows
                        ),
                        timelineFetcher: holdTimelineOpen,
                        historyFetcher: holdHistoryOpen
                    )
                }
                .padding(.horizontal, 16)
                .padding(.top, 10)
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pinManager)

        let bounds = CGRect(x: 0, y: 0, width: 390, height: 852)
        let loadingHarness = mountHarness(loadingRoot, typeSize: .large, scheme: .light)
        let loadingImg = snapshot(host: loadingHarness.host, bounds: bounds, loops: 2)
        let spinnerFrame = try XCTUnwrap(
            findActivityIndicatorFrame(in: loadingHarness.host.view, root: loadingHarness.host.view),
            "Expected UIActivityIndicatorView while chart is loading"
        )
        XCTAssertLessThan(
            abs(spinnerFrame.midX - 195.0),
            6.0,
            "Chart loading spinner must be centered around x=195pt, not left-aligned (got midX=\(spinnerFrame.midX))"
        )
        let loadingOCR = try ocrStrings(loadingImg)
        XCTAssertTrue(loadingOCR.contains { $0.contains("Chance over time") }, "Loading card must keep Chance over time header: \(loadingOCR)")
        if let outDir = renderOutDir() {
            try loadingImg.pngData()?.write(to: outDir.appendingPathComponent("after-14373-loading-large-light-390.png"))
        }
        loadingHarness.tearDown()
        XCTAssertFalse(
            ProductionNetworkBlockerURLProtocol15087.recordedBlockedRequests.contains {
                $0.urlString.contains("/api/futures/108326/")
            },
            "Loading chart state test must use stand-in fetchers rather than hitting production /api/futures/108326/"
        )

        // 4B. Loaded card with 10-outcome presidential timeline renders cleanly at .large & .xxxLarge Light & Dark.
        let timelineJSON = """
        {
          "market_id": 108326,
          "market_name": "Who will be inaugurated U.S. president in 2029?",
          "hours": 168,
          "top": 10,
          "bucket_seconds": 3600,
          "coverage_hours": 167.8,
          "observation_times": 120,
          "outcomes": [
            {"id": 1591729, "name": "Jon Ossoff", "current_probability": 0.17, "rendered_percent": 17},
            {"id": 1591730, "name": "Alexandria Ocasio-Cortez", "current_probability": 0.12, "rendered_percent": 12},
            {"id": 1591731, "name": "Marco Rubio", "current_probability": 0.10, "rendered_percent": 10},
            {"id": 1591732, "name": "J.D. Vance", "current_probability": 0.10, "rendered_percent": 10}
          ],
          "timeline": [
            {"timestamp": "2026-11-26T04:00:00Z", "outcomes": {"Jon Ossoff": 0.18, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.095, "J.D. Vance": 0.10}},
            {"timestamp": "2026-11-29T04:00:00Z", "outcomes": {"Jon Ossoff": 0.165, "Alexandria Ocasio-Cortez": 0.115, "Marco Rubio": 0.10, "J.D. Vance": 0.105}},
            {"timestamp": "2026-12-03T03:00:00Z", "outcomes": {"Jon Ossoff": 0.17, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.10, "J.D. Vance": 0.10}}
          ]
        }
        """
        let timeline = try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(timelineJSON.utf8))
        let loadedRoot = NavigationStack {
            ScrollView {
                FuturesAtlasPageView11666(
                    market: market,
                    marketId: 108326,
                    shareMessage: "Share",
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    preloadedTimeline: timeline,
                    referenceNow: ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
                )
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pinManager)

        let configs: [(DynamicTypeSize, ColorScheme, String)] = [
            (.large, .light, "after-14373-loaded-large-light-390.png"),
            (.large, .dark, "after-14373-loaded-large-dark-390.png"),
            (.xxxLarge, .light, "after-14373-loaded-xxxLarge-light-390.png"),
            (.xxxLarge, .dark, "after-14373-loaded-xxxLarge-dark-390.png"),
        ]
        for (size, scheme, filename) in configs {
            let canvasHeight: CGFloat = (size == .xxxLarge) ? 1040 : 852
            let canvasBounds = CGRect(x: 0, y: 0, width: 390, height: canvasHeight)
            let h = mountHarness(loadedRoot, typeSize: size, scheme: scheme, width: 390, height: canvasHeight)
            let img = snapshot(host: h.host, bounds: canvasBounds, loops: 8)
            let ocr = try ocrStrings(img)
            XCTAssertTrue(ocr.contains { $0.contains("Chance over time") }, "Expected chart header in \(filename): \(ocr)")
            XCTAssertTrue(
                ocr.contains { $0.contains("time range in full chart") || $0.contains("Past 7 da") },
                "Expected chart footer in \(filename): \(ocr)"
            )
            XCTAssertFalse(ocr.contains { $0.contains("…") }, "Unexpected ellipsis in \(filename): \(ocr)")
            if let outDir = renderOutDir() {
                try img.pngData()?.write(to: outDir.appendingPathComponent(filename))
            }
            h.tearDown()
        }
    }
    #endif
}
