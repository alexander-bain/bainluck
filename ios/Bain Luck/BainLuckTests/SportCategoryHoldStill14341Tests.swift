import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class SportCategoryHoldStill14341Tests: XCTestCase {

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

    private actor OffsetRecorder14341 {
        private(set) var offsets: [Int] = []
        func record(_ offset: Int) { offsets.append(offset) }
    }

    private enum MockCategoryError14341: Error {
        case failed
    }

    private func decodeJSON<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(T.self, from: Data(json.utf8))
    }

    private func makeTourMarkets(sportKey: String) throws -> LeagueMarketsResponse {
        let iso = ISO8601DateFormatter()
        let upcomingISO = iso.string(from: Date().addingTimeInterval(4 * 3600))
        if sportKey == "tennis_atp" {
            return try decodeJSON(LeagueMarketsResponse.self, json: """
            {
              "sport_key": "tennis_atp",
              "total_markets": 1,
              "sections": {
                "awards": [
                  {
                    "id": 9101,
                    "name": "ATP Finals Winner",
                    "source": "kalshi",
                    "outcome_count": 8,
                    "top_outcomes": [{"name": "Jannik Sinner", "prob": 48.0}]
                  }
                ]
              },
              "upcoming_games": [
                {
                  "id": 15349294,
                  "sport": "tennis_atp",
                  "home_team": "Jannik Sinner",
                  "away_team": "Taylor Fritz",
                  "commence_time": "\(upcomingISO)",
                  "status": "scheduled",
                  "current_odds": {"home_probability": 0.68, "away_probability": 0.32}
                }
              ],
              "recent_results": []
            }
            """)
        }
        return try decodeJSON(LeagueMarketsResponse.self, json: """
        {
          "sport_key": "tennis_wta",
          "total_markets": 1,
          "sections": {
            "awards": [
              {
                "id": 9102,
                "name": "WTA Finals Winner",
                "source": "kalshi",
                "outcome_count": 8,
                "top_outcomes": [{"name": "Aryna Sabalenka", "prob": 36.0}]
              }
            ]
          },
          "upcoming_games": [
            {
              "id": 15349901,
              "sport": "tennis_wta",
              "home_team": "Coco Gauff",
              "away_team": "Iga Swiatek",
              "commence_time": "\(upcomingISO)",
              "status": "scheduled",
              "current_odds": {"home_probability": 0.47, "away_probability": 0.53}
            }
          ],
          "recent_results": []
        }
        """)
    }

    private func makeFeedFixture(now: Date) throws -> FeedResponse {
        let liveISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(-900))
        return try decodeJSON(FeedResponse.self, json: """
        {
          "items": [
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 15357170,
                "sport": "tennis_atp",
                "sport_name": "Tennis",
                "home_team": "Carlos Alcaraz",
                "away_team": "Novak Djokovic",
                "commence_time": "\(liveISO)",
                "status": "live",
                "home_score": 1,
                "away_score": 1,
                "win_probability": 0.62,
                "away_win_probability": 0.38
              }
            }
          ],
          "total": 1,
          "limit": 50,
          "offset": 0,
          "has_more": false
        }
        """)
    }

    private func makeHostedTennis(
        marketsDelayMs: UInt64,
        feedDelayMs: UInt64,
        feedShouldFail: Bool = false,
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 1120,
        recorder: OffsetRecorder14341? = nil
    ) throws -> (UIWindow, TraitContainer14341, String) {
        let now = Date()
        let atp = try makeTourMarkets(sportKey: "tennis_atp")
        let wta = try makeTourMarkets(sportKey: "tennis_wta")
        let feed = try makeFeedFixture(now: now)

        let suiteName = "sport-category-hold-still-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let navCoordinator = NavigationCoordinator()
        let authManager = AuthManager(restoreOnInit: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})

        let vm = SportCategoryViewModel(
            categoryKey: "tennis",
            clock: { now },
            feedFetch: { _, _, _, offset, _ in
                if let recorder {
                    await recorder.record(offset)
                }
                if feedDelayMs > 0 {
                    try await Task.sleep(for: .milliseconds(feedDelayMs))
                }
                if feedShouldFail {
                    throw MockCategoryError14341.failed
                }
                return feed
            },
            leagueMarketsFetch: { sportKey in
                if marketsDelayMs > 0 {
                    try await Task.sleep(for: .milliseconds(marketsDelayMs))
                }
                return sportKey == "tennis_wta" ? wta : atp
            }
        )

        let width: CGFloat = 390
        let uiSize: UIContentSizeCategory = {
            switch dynamicTypeSize {
            case .xxxLarge: return .extraExtraExtraLarge
            case .accessibility3: return .accessibilityExtraLarge
            default: return .large
            }
        }()

        let view = NavigationStack {
            SportCategoryView(
                categoryKey: "tennis",
                categoryName: "Tennis",
                preloadedViewModel: vm,
                runLoadOnAppearForTest: true
            )
        }
        .frame(width: width, height: height, alignment: .topLeading)
        .background(Color(UIColor.systemGroupedBackground))
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, dynamicTypeSize)
        .environmentObject(pinManager)
        .environmentObject(navCoordinator)
        .environmentObject(authManager)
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
        guard let dir = env["BL_14341_SPORT_CATEGORY_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14341_SPORT_CATEGORY_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    func testSlowFeedWithFastTourMarketsWaitsForAtomicFirstFrameDefault() async throws {
        let height: CGFloat = 1120
        let recorder = OffsetRecorder14341()
        let (window, container, suiteName) = try makeHostedTennis(
            marketsDelayMs: 40,
            feedDelayMs: 280,
            dynamicTypeSize: .large,
            height: height,
            recorder: recorder
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        // While feed (280ms) is still in flight after ATP/WTA resolve (40ms),
        // SportCategoryView must remain on SkeletonFeedView and not trigger loadMore(offset: 0).
        try? await Task.sleep(for: .milliseconds(140))
        let obsLoading = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let loadingText = obsLoading.map(\.text).joined(separator: " ")
        XCTAssertFalse(loadingText.localizedCaseInsensitiveContains("Coco Gauff"), "Matches painted before category feed resolved: \(loadingText)")
        XCTAssertFalse(loadingText.localizedCaseInsensitiveContains("ATP Finals"), "Championships painted before category feed resolved: \(loadingText)")
        let earlyOffsets = await recorder.offsets
        XCTAssertEqual(earlyOffsets, [0], "loadMore(offset: 0) must not fire before initial feed settles: \(earlyOffsets)")

        // Both settled -> Live Now + Upcoming + Championships appear atomically in frame 1.
        try? await Task.sleep(for: .milliseconds(320))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "sport-category-after-default-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Live Now"), "Missing Live Now on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Missing Upcoming on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Awards"), "Missing Awards on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("ATP Finals"), "Missing ATP Finals on frame 1: \(text0)")

        let liveY0 = try XCTUnwrap(topY(containing: "Live Now", in: obs0))
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))
        let awardsY0 = try XCTUnwrap(topY(containing: "Awards", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let liveY1 = try XCTUnwrap(topY(containing: "Live Now", in: obs1))
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))
        let awardsY1 = try XCTUnwrap(topY(containing: "Awards", in: obs1))

        XCTAssertLessThanOrEqual(abs(liveY1 - liveY0), 1.0, "Live Now shifted 0s->1s")
        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "Upcoming shifted 0s->1s")
        XCTAssertLessThanOrEqual(abs(awardsY1 - awardsY0), 1.0, "Awards shifted 0s->1s")

        try? await Task.sleep(for: .milliseconds(1950))
        let obs3 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let liveY3 = try XCTUnwrap(topY(containing: "Live Now", in: obs3))
        let upcomingY3 = try XCTUnwrap(topY(containing: "Upcoming", in: obs3))
        let awardsY3 = try XCTUnwrap(topY(containing: "Awards", in: obs3))

        XCTAssertLessThanOrEqual(abs(liveY3 - liveY0), 1.0, "Live Now shifted 0s->3s")
        XCTAssertLessThanOrEqual(abs(upcomingY3 - upcomingY0), 1.0, "Upcoming shifted 0s->3s")
        XCTAssertLessThanOrEqual(abs(awardsY3 - awardsY0), 1.0, "Awards shifted 0s->3s")
    }

    func testSlowFeedWithFastTourMarketsHoldStillXXXLarge() async throws {
        let height: CGFloat = 1480
        let (window, container, suiteName) = try makeHostedTennis(
            marketsDelayMs: 40,
            feedDelayMs: 220,
            dynamicTypeSize: .xxxLarge,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        try? await Task.sleep(for: .milliseconds(450))
        let img0 = snapshot(container, height: height)
        try saveRenderIfRequested(img0, filename: "sport-category-after-xxxl-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Live Now"), "Missing Live Now at XXXLarge: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Missing Upcoming at XXXLarge: \(text0)")
        let liveY0 = try XCTUnwrap(topY(containing: "Live Now", in: obs0))
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let liveY1 = try XCTUnwrap(topY(containing: "Live Now", in: obs1))
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))

        XCTAssertLessThanOrEqual(abs(liveY1 - liveY0), 1.0, "XXXLarge Live Now shifted")
        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "XXXLarge Upcoming shifted")
    }

    func testFeedFailureWithLeagueMarketsStillRevealsMatchesWithoutShift() async throws {
        let height: CGFloat = 1120
        let (window, container, suiteName) = try makeHostedTennis(
            marketsDelayMs: 40,
            feedDelayMs: 220,
            feedShouldFail: true,
            dynamicTypeSize: .large,
            height: height
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        try? await Task.sleep(for: .milliseconds(440))
        let obs0 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Tour matches failed to reveal when feed errored: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("ATP Finals"), "Tour championships missing when feed errored: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("Couldn't Load"), "Error overlay masked valid tour matches: \(text0)")
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(container, height: height), heightPt: height)
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))
        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "Upcoming shifted after feed failure")
    }
}
