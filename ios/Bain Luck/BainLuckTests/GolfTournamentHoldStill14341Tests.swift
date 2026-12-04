import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class GolfTournamentHoldStill14341Tests: XCTestCase {

    private struct TextObservation14341 {
        let text: String
        let topY: CGFloat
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
        required init?(coder: NSCoder) {
            fatalError("init(coder:) has not been implemented")
        }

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

    private static let tournamentJSON = #"""
    {
      "tournament": {
        "name": "The Masters",
        "slug": "the-masters",
        "key": "the_masters",
        "is_major": true,
        "start_date": "2026-04-09",
        "end_date": "2026-04-12",
        "venue": "Augusta National Golf Club",
        "location": "Augusta, GA",
        "schedule_status": "in_progress",
        "commence_time": "2026-04-09T12:00:00Z"
      },
      "golfers": [
        {
          "name": "Scottie Scheffler",
          "probability": 0.24,
          "opening_probability": 0.18,
          "pregame_probability": 0.18,
          "movement_24h": 0.035,
          "rank": 1
        },
        {
          "name": "Rory McIlroy",
          "probability": 0.14,
          "opening_probability": 0.11,
          "pregame_probability": 0.11,
          "movement_24h": 0.022,
          "rank": 2
        },
        {
          "name": "Ludvig Aberg",
          "probability": 0.09,
          "opening_probability": 0.10,
          "pregame_probability": 0.10,
          "movement_24h": -0.015,
          "rank": 3
        },
        {
          "name": "Collin Morikawa",
          "probability": 0.07,
          "opening_probability": 0.06,
          "pregame_probability": 0.06,
          "movement_24h": 0.008,
          "rank": 4
        }
      ],
      "evolution_market_id": 9001,
      "markets": [
        {"type": "winner", "label": "Tournament Winner", "market_ids": [9001], "market_names": ["The Masters Winner"]},
        {"type": "top_5", "label": "Top 5 Finish", "market_ids": [9002], "market_names": ["The Masters Top 5"]},
        {"type": "top_10", "label": "Top 10 Finish", "market_ids": [9003], "market_names": ["The Masters Top 10"]},
        {"type": "top_20", "label": "Top 20 Finish", "market_ids": [9004], "market_names": ["The Masters Top 20"]},
        {"type": "make_cut", "label": "Make the Cut", "market_ids": [9005], "market_names": ["The Masters Make Cut"]}
      ],
      "round_top_groups": [
        {
          "market_id": 9101,
          "market_name": "End of Round 1 Leader",
          "round": 1,
          "kind": "leader",
          "label": "Round Leader",
          "source": "datagolf_model",
          "settled": true,
          "graded_winner": "Scottie Scheffler",
          "outcomes": [
            {"name": "Scottie Scheffler", "probability": 0.32, "opening_probability": 0.12},
            {"name": "Rory McIlroy", "probability": 0.18, "opening_probability": 0.09}
          ]
        }
      ]
    }
    """#

    private func decodeJSON<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(T.self, from: Data(json.utf8))
    }

    private func makeRichAtlasData() throws -> EventAtlasGolfTournament11666.TournamentAtlasData {
        var atlas = EventAtlasGolfTournament11666.TournamentAtlasData()
        atlas.hasMakeCutMarket = true
        atlas.liveLeaderboard = EventAtlasGolfTournament11666.LiveLeaderboardCard(
            eventName: "The Masters",
            currentRound: 2,
            rows: [
                .init(golferName: "Scottie Scheffler", position: "1", parDisplay: "−8", totalScoreRaw: -8),
                .init(golferName: "Rory McIlroy", position: "T2", parDisplay: "−6", totalScoreRaw: -6),
            ]
        )
        let isoNow = ISO8601DateFormatter().string(from: Date())
        let top5JSON = """
        {
          "id": 9002,
          "name": "The Masters Top 5",
          "status": "open",
          "source": "datagolf",
          "updated_at": "\(isoNow)",
          "outcomes": [
            {"id": 1, "name": "Scottie Scheffler", "probability": 0.56, "observed_at": "\(isoNow)"},
            {"id": 2, "name": "Rory McIlroy", "probability": 0.39, "observed_at": "\(isoNow)"}
          ]
        }
        """
        atlas.top5Market = try decodeJSON(FuturesMarketDetail.self, json: top5JSON)
        return atlas
    }

    private func makeHostedGolfTournament(
        tournamentDelayMs: UInt64,
        atlasDelayMs: UInt64,
        atlasBudget: Duration = .milliseconds(1500),
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 1280
    ) throws -> (UIWindow, TraitContainer14341, String) {
        let response = try decodeJSON(GolfTournamentDetailResponse.self, json: Self.tournamentJSON)
        let richAtlas = try makeRichAtlasData()

        let suiteName = "golf-hold-still-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})

        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = {
            switch dynamicTypeSize {
            case .xxxLarge: return .extraExtraExtraLarge
            case .accessibility3: return .accessibilityExtraLarge
            default: return .large
            }
        }()

        let view = NavigationStack {
            GolfTournamentView(
                slug: "the-masters",
                displayName: "The Masters",
                tournamentFetchForTest: { _ in
                    if tournamentDelayMs > 0 {
                        try await Task.sleep(for: .milliseconds(tournamentDelayMs))
                    }
                    return response
                },
                atlasDataFetchForTest: { _, _ in
                    if atlasDelayMs > 0 {
                        try? await Task.sleep(for: .milliseconds(atlasDelayMs))
                    }
                    return richAtlas
                },
                atlasLoadBudget: atlasBudget
            )
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(pinManager)
        .environment(\.followManager295A, followManager)
        .environment(\.gameAlertsPrompt295A, alertsPrompt)

        let host = hostForMeasurement(view, at: dynamicTypeSize)
        host.view.backgroundColor = UIColor.systemGroupedBackground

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
        return (window, container, suiteName)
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

    private func saveRenderIfRequested(_ image: UIImage, filename: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BL_14341_GOLF_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14341_GOLF_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    func testSlowAtlasArrivesBeforeFirstContentPaintHoldStillDefault() async throws {
        let height: CGFloat = 1520
        let (window, container, suiteName) = try makeHostedGolfTournament(
            tournamentDelayMs: 60,
            atlasDelayMs: 240,
            atlasBudget: .milliseconds(1500),
            dynamicTypeSize: .large,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        // While atlasData is in flight (~150ms), screen must remain in .loading
        // rather than painting partial sections that resize when leaderboard/markets arrive.
        try? await Task.sleep(for: .milliseconds(150))
        let obsLoading = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let loadingText = obsLoading.map(\.text).joined(separator: " ")
        XCTAssertFalse(
            loadingText.localizedCaseInsensitiveContains("Round leaders"),
            "Golf tournament painted before atlasData settled: \(loadingText)"
        )

        // Frame 1 after atomic publish (~460ms)
        try? await Task.sleep(for: .milliseconds(310))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "golf-after-default-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Scottie Scheffler"), "Missing contender on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("56%"), "Missing Top 5 atlas market on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Round leaders"), "Missing rounds card on frame 1: \(text0)")

        let schefflerY0 = try XCTUnwrap(topY(containing: "Scottie Scheffler", in: obs0))
        let roundY0 = try XCTUnwrap(topY(containing: "Round leaders", in: obs0))

        try? await Task.sleep(for: .milliseconds(600))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let schefflerY1 = try XCTUnwrap(topY(containing: "Scottie Scheffler", in: obs1))
        let roundY1 = try XCTUnwrap(topY(containing: "Round leaders", in: obs1))
        XCTAssertLessThanOrEqual(abs(schefflerY1 - schefflerY0), 1.0, "Scheffler shifted 0->1s (\(schefflerY0) -> \(schefflerY1))")
        XCTAssertLessThanOrEqual(abs(roundY1 - roundY0), 1.0, "Rounds card shifted 0->1s (\(roundY0) -> \(roundY1))")

        try? await Task.sleep(for: .milliseconds(1900))
        let obs3 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let schefflerY3 = try XCTUnwrap(topY(containing: "Scottie Scheffler", in: obs3))
        let roundY3 = try XCTUnwrap(topY(containing: "Round leaders", in: obs3))
        XCTAssertLessThanOrEqual(abs(schefflerY3 - schefflerY0), 1.0, "Scheffler shifted 0->3s (\(schefflerY0) -> \(schefflerY3))")
        XCTAssertLessThanOrEqual(abs(roundY3 - roundY0), 1.0, "Rounds card shifted 0->3s (\(roundY0) -> \(roundY3))")
    }

    func testSlowAtlasHoldStillXXXLarge() async throws {
        let height: CGFloat = 1900
        let (window, container, suiteName) = try makeHostedGolfTournament(
            tournamentDelayMs: 60,
            atlasDelayMs: 220,
            atlasBudget: .milliseconds(1500),
            dynamicTypeSize: .xxxLarge,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        try? await Task.sleep(for: .milliseconds(460))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "golf-after-xxxl-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Scottie Scheffler"), "Missing Scheffler at XXXLarge: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Round leaders"), "Missing Rounds card at XXXLarge: \(text0)")
        let roundY0 = try XCTUnwrap(topY(containing: "Round leaders", in: obs0))

        try? await Task.sleep(for: .milliseconds(600))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let roundY1 = try XCTUnwrap(topY(containing: "Round leaders", in: obs1))
        XCTAssertLessThanOrEqual(abs(roundY1 - roundY0), 1.0, "XXXLarge Rounds card shifted (\(roundY0) -> \(roundY1))")
    }

    func testAtlasExceedingBudgetDoesNotPostDrawInsertAfterReveal() async throws {
        let height: CGFloat = 1520
        let (window, container, suiteName) = try makeHostedGolfTournament(
            tournamentDelayMs: 40,
            atlasDelayMs: 500,
            atlasBudget: .milliseconds(120),
            dynamicTypeSize: .large,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        try? await Task.sleep(for: .milliseconds(340))
        let obs0 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Scottie Scheffler"), "Stuck after atlas budget timeout: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Round leaders"), "Missing rounds card on timeout: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("56%"), "Timed-out Top 5 market should be omitted: \(text0)")
        let roundY0 = try XCTUnwrap(topY(containing: "Round leaders", in: obs0))

        // Wait past 500ms atlas delay — must not insert 56% / leaderboard post-draw.
        try? await Task.sleep(for: .milliseconds(550))
        let obsLate = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let textLate = obsLate.map(\.text).joined(separator: " ")
        XCTAssertFalse(textLate.localizedCaseInsensitiveContains("56%"), "Timed-out atlas must not insert post-draw: \(textLate)")
        let roundYLate = try XCTUnwrap(topY(containing: "Round leaders", in: obsLate))
        XCTAssertLessThanOrEqual(abs(roundYLate - roundY0), 2.0, "Rounds card shifted after atlas timeout")

        // Cold timeout must surface failed slot / timeline states rather than blank TournamentAtlasData().
        let response = try decodeJSON(GolfTournamentDetailResponse.self, json: Self.tournamentJSON)
        let fallbackAtlas = try makeRichAtlasData()
        let vm = GolfTournamentViewModel(
            slug: "the-masters",
            tournamentFetchForTest: { _ in response },
            atlasDataFetchForTest: { _, _ in
                try? await Task.sleep(for: .milliseconds(400))
                return fallbackAtlas
            },
            atlasLoadBudget: .milliseconds(50)
        )
        await vm.load()
        XCTAssertTrue(vm.atlasData.hasMakeCutMarket)
        XCTAssertTrue(vm.atlasData.winnerTimelineFailed)
        XCTAssertEqual(vm.atlasData.failedMarketSlots, ["win", "top5", "top10", "top20", "makeCut"])
    }

    func testPullToRefreshTimeoutPreservesPriorAtlasData() async throws {
        let response = try decodeJSON(GolfTournamentDetailResponse.self, json: Self.tournamentJSON)
        let richAtlas = try makeRichAtlasData()
        var atlasDelayMs: UInt64 = 10

        let vm = GolfTournamentViewModel(
            slug: "the-masters",
            tournamentFetchForTest: { _ in response },
            atlasDataFetchForTest: { _, _ in
                try? await Task.sleep(for: .milliseconds(atlasDelayMs))
                return richAtlas
            },
            atlasLoadBudget: .milliseconds(80)
        )

        // Initial load succeeds inside budget.
        await vm.load()
        XCTAssertEqual(vm.atlasData.top5Market?.id, 9002)
        XCTAssertNotNil(vm.atlasData.liveLeaderboard)

        // Pull-to-refresh hits budget timeout — must preserve prior loaded atlasData.
        atlasDelayMs = 300
        await vm.load()
        XCTAssertEqual(vm.atlasData.top5Market?.id, 9002, "Pull-to-refresh timeout must keep prior Top 5 market")
        XCTAssertNotNil(vm.atlasData.liveLeaderboard, "Pull-to-refresh timeout must keep prior leaderboard")
        XCTAssertFalse(vm.atlasData.winnerTimelineFailed, "Preserved atlasData must not be overwritten with timeout state")
    }
}
