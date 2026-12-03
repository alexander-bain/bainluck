import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class FuturesListHoldStill14341Tests: XCTestCase {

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

    private func decodeMarkets() throws -> FacetedFuturesResponse {
        let json = """
        {
          "total": 2,
          "page": 1,
          "per_page": 20,
          "filters": [],
          "markets": [
            {
              "id": 108326,
              "name": "Who will win the 2028 US Presidential Election?",
              "llm_sport_category": "politics",
              "source": "kalshi",
              "resolution_date": "2028-11-07",
              "market_tags": ["politics"],
              "top_outcomes": [
                {"id": 1, "name": "JD Vance", "probability": 0.34, "movement": 0.02}
              ],
              "outcome_count": 12,
              "image_url": null,
              "hook_description": "Early polling leads"
            },
            {
              "id": 52755651,
              "name": "2027 Pro Basketball Champion",
              "llm_sport_category": "basketball_nba",
              "source": "polymarket",
              "resolution_date": "2027-06-20",
              "market_tags": ["basketball_nba"],
              "top_outcomes": [
                {"id": 2, "name": "Boston Celtics", "probability": 0.24, "movement": 0.01}
              ],
              "outcome_count": 30,
              "image_url": null,
              "hook_description": null
            }
          ],
          "facets": {
            "llm_sport_category": [
              {"tag": "politics", "count": 1},
              {"tag": "basketball_nba", "count": 1}
            ]
          }
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FacetedFuturesResponse.self, from: Data(json.utf8))
    }

    private func decodeMovers() throws -> FuturesMoversResponse {
        let json = """
        {
          "timeframe_hours": 24,
          "movers": [
            {
              "outcome_id": 1,
              "name": "JD Vance",
              "market_id": 108326,
              "market_name": "2028 US Presidential Election",
              "current_probability": 0.34,
              "probability_change_24h": 0.06,
              "current_american_odds": 194,
              "rank": 1,
              "rank_change_24h": 1
            },
            {
              "outcome_id": 2,
              "name": "Boston Celtics",
              "market_id": 52755651,
              "market_name": "2027 Pro Basketball Champion",
              "current_probability": 0.24,
              "probability_change_24h": -0.04,
              "current_american_odds": 317,
              "rank": 2,
              "rank_change_24h": -1
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FuturesMoversResponse.self, from: Data(json.utf8))
    }

    private func makeHostedExplore(
        viewModel: FuturesListViewModel,
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 920
    ) -> (UIWindow, TraitContainer14341) {
        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .xxxLarge ? .extraExtraExtraLarge : .large

        let view = NavigationStack {
            FuturesListView(viewModel: viewModel)
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
        .environmentObject(AuthManager(restoreOnInit: false))

        let host = hostForMeasurement(view, at: dynamicTypeSize)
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

    private func snapshot(_ container: UIViewController, height: CGFloat = 920) -> UIImage {
        container.view.setNeedsLayout()
        container.view.layoutIfNeeded()
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrObservations(_ image: UIImage, heightPt: CGFloat = 920) throws -> [TextObservation14341] {
        guard let cg = image.cgImage else { return [] }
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

    private actor AsyncGate14341 {
        private var released = false
        private var waiters: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            if released { return }
            await withCheckedContinuation { cont in
                waiters.append(cont)
            }
        }

        func release() {
            released = true
            for cont in waiters { cont.resume() }
            waiters.removeAll()
        }
    }

    func testDelayedMoversNeverInsertsAboveAllMarketsAndHoldsStillAtDefaultAndLargeText() async throws {
        let marketsResp = try decodeMarkets()
        let moversResp = try decodeMovers()

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(920)),
            (DynamicTypeSize.xxxLarge, "xxxl", CGFloat(1200)),
        ] {
            let marketsGate = AsyncGate14341()
            let moversGate = AsyncGate14341()
            let vm = FuturesListViewModel(
                fetchMarkets: { _, _, _, _ in
                    try? await Task.sleep(for: .milliseconds(30))
                    await marketsGate.release()
                    return marketsResp
                },
                fetchMovers: { _, _ in
                    await moversGate.wait()
                    return moversResp
                },
                moversWaitBudget: .seconds(10)
            )
            let (window, container) = makeHostedExplore(viewModel: vm, dynamicTypeSize: size, height: h)
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            // Deterministically wait for markets fetch to finish while movers is still gated.
            // All markets MUST NOT draw above-less and later get pushed 183pt down when movers land.
            await marketsGate.wait()
            try? await Task.sleep(for: .milliseconds(150))
            let midObs = try ocrObservations(snapshot(container, height: h), heightPt: h)
            let midText = midObs.map { $0.text }.joined(separator: " ")
            XCTAssertFalse(
                midText.localizedCaseInsensitiveContains("All Markets"),
                "All Markets must wait for concurrent movers read rather than painting early and jumping 183pt [\(tag)]: \(midText)"
            )

            // Release movers and wait for both sections to settle, then verify 0.0pt drift.
            await moversGate.release()
            var obsSettled1: [TextObservation14341] = []
            for _ in 0..<20 {
                try? await Task.sleep(for: .milliseconds(100))
                let candidate = try ocrObservations(snapshot(container, height: h), heightPt: h)
                let text = candidate.map { $0.text }.joined(separator: " ")
                if text.localizedCaseInsensitiveContains("Biggest Movers")
                    && text.localizedCaseInsensitiveContains("All Markets") {
                    obsSettled1 = candidate
                    break
                }
            }
            let settled1Text = obsSettled1.map { $0.text }.joined(separator: " ")
            XCTAssertTrue(settled1Text.localizedCaseInsensitiveContains("Biggest Movers"), "Missing Biggest Movers [\(tag)] in \(settled1Text)")
            XCTAssertTrue(settled1Text.localizedCaseInsensitiveContains("All Markets"), "Missing All Markets [\(tag)]")
            let allMarketsY1 = try XCTUnwrap(topY(containing: "All Markets", in: obsSettled1))

            try? await Task.sleep(for: .milliseconds(500))
            let imgSettled2 = snapshot(container, height: h)
            let obsSettled2 = try ocrObservations(imgSettled2, heightPt: h)
            let allMarketsY2 = try XCTUnwrap(topY(containing: "All Markets", in: obsSettled2))
            XCTAssertLessThanOrEqual(abs(allMarketsY2 - allMarketsY1), 1.0, "All Markets moved after settle [\(tag)]")

            if let outDir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14341_EXPLORE_RENDER_DIR"]
                ?? ProcessInfo.processInfo.environment["BL_14341_EXPLORE_RENDER_DIR"], !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                try XCTUnwrap(imgSettled2.pngData()).write(to: dir.appendingPathComponent("futureslist-after-\(tag)-390.png"))
            }
        }
    }

    func testHangingMoversDoesNotBlockAllMarketsPastWaitBudget() async throws {
        let marketsResp = try decodeMarkets()
        let hangingMoversGate = AsyncGate14341()
        defer {
            Task { await hangingMoversGate.release() }
        }

        let vm = FuturesListViewModel(
            fetchMarkets: { _, _, _, _ in
                marketsResp
            },
            fetchMovers: { _, _ in
                await hangingMoversGate.wait()
                return FuturesMoversResponse(movers: [], timeframeHours: 24)
            },
            moversWaitBudget: .milliseconds(250)
        )
        let (window, container) = makeHostedExplore(viewModel: vm, dynamicTypeSize: .large, height: 920)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        var obsSettled1: [TextObservation14341] = []
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(100))
            let candidate = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
            let text = candidate.map { $0.text }.joined(separator: " ")
            if text.localizedCaseInsensitiveContains("All Markets") {
                obsSettled1 = candidate
                break
            }
        }
        let text1 = obsSettled1.map { $0.text }.joined(separator: " ")
        XCTAssertTrue(text1.localizedCaseInsensitiveContains("All Markets"), "Hanging movers must not block All Markets past budget: \(text1)")
        XCTAssertFalse(text1.localizedCaseInsensitiveContains("Biggest Movers"))
        let allMarketsY1 = try XCTUnwrap(topY(containing: "All Markets", in: obsSettled1))

        try? await Task.sleep(for: .milliseconds(400))
        let obsSettled2 = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
        let allMarketsY2 = try XCTUnwrap(topY(containing: "All Markets", in: obsSettled2))
        XCTAssertLessThanOrEqual(abs(allMarketsY2 - allMarketsY1), 1.0, "All Markets moved after timed-out movers (\(allMarketsY1) -> \(allMarketsY2))")
    }

    func testSlowMoversResolvingAfterBudgetStillPopulatesAndFailedLoadRetriesOnRefresh() async throws {
        let marketsResp = try decodeMarkets()
        let moversResp = try decodeMovers()
        let lateMoversGate = AsyncGate14341()
        defer {
            Task { await lateMoversGate.release() }
        }

        let vm = FuturesListViewModel(
            fetchMarkets: { _, _, _, _ in
                marketsResp
            },
            fetchMovers: { _, _ in
                await lateMoversGate.wait()
                return moversResp
            },
            moversWaitBudget: .milliseconds(150)
        )
        let (window, container) = makeHostedExplore(viewModel: vm, dynamicTypeSize: .large, height: 920)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        var textBeforeRelease = ""
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(100))
            let candidate = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
            let joined = candidate.map { $0.text }.joined(separator: " ")
            if joined.localizedCaseInsensitiveContains("All Markets") {
                textBeforeRelease = joined
                break
            }
        }
        XCTAssertTrue(textBeforeRelease.localizedCaseInsensitiveContains("All Markets"), "All Markets should appear after movers budget expires: \(textBeforeRelease)")
        XCTAssertFalse(textBeforeRelease.localizedCaseInsensitiveContains("Biggest Movers"))

        await lateMoversGate.release()

        var textAfterRelease = ""
        for _ in 0..<20 {
            try? await Task.sleep(for: .milliseconds(100))
            if !vm.movers.isEmpty {
                let candidate = try ocrObservations(snapshot(container, height: 920), heightPt: 920)
                let joined = candidate.map { $0.text }.joined(separator: " ")
                if joined.localizedCaseInsensitiveContains("Biggest Movers") {
                    textAfterRelease = joined
                    break
                }
            }
        }
        XCTAssertEqual(vm.movers.count, 2, "Slow movers completing past wait budget must still populate")
        XCTAssertTrue(textAfterRelease.localizedCaseInsensitiveContains("Biggest Movers"), "Late movers must render Biggest Movers: \(textAfterRelease)")

        actor MoversAttempt14341 {
            private var count = 0
            func next() -> Int {
                count += 1
                return count
            }
        }
        enum MoversError14341: Error { case transient }

        let attempt = MoversAttempt14341()
        let retryVM = FuturesListViewModel(
            fetchMarkets: { _, _, _, _ in
                marketsResp
            },
            fetchMovers: { _, _ in
                if await attempt.next() == 1 {
                    throw MoversError14341.transient
                }
                return moversResp
            },
            moversWaitBudget: .seconds(1)
        )

        await retryVM.loadInitial()
        XCTAssertTrue(retryVM.movers.isEmpty, "Initial movers failure should leave movers empty")

        await retryVM.load()
        for _ in 0..<20 {
            if retryVM.movers.count == 2 { break }
            try? await Task.sleep(for: .milliseconds(50))
        }
        XCTAssertEqual(retryVM.movers.count, 2, "Subsequent load() must retry movers when movers is still empty")
    }
}
