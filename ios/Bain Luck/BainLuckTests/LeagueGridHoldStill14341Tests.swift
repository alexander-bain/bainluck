import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class LeagueGridHoldStill14341Tests: XCTestCase {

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

    private enum MockLeagueError14341: Error {
        case failed
    }

    /// A league page in a window. The grid answers at once. The games and markets answer when the test
    /// lets them, so "slow" means an order here and not a number of milliseconds.
    @MainActor
    private struct HostedLeague14341 {
        let window: UIWindow
        let container: TraitContainer14341
        let viewModel: LeagueGridViewModel
        let gridAnswer: HeldAnswer12982
        let marketsAnswer: HeldAnswer12982
        let suiteName: String

        /// Waits until the page has asked for both, and gives it time to draw the grid if it wanted to.
        func waitUntilOnlyTheGridHasAnswered() async {
            let askedForBoth = await waitUntil12982({
                gridAnswer.wasAskedFor && marketsAnswer.wasAskedFor
            }, each: { layOut() })
            XCTAssertTrue(askedForBoth, "The league page never asked for both the grid and the markets")
            await settle()
        }

        /// Lets the games and markets answer, and waits until the page has taken that answer.
        func letTheMarketsAnswer() async {
            marketsAnswer.release()
            let loaded = await waitUntil12982({ !viewModel.loading }, each: { layOut() })
            XCTAssertTrue(loaded, "The league page is still loading although both answers are there")
            await settle()
        }

        func close() {
            marketsAnswer.release()
            window.isHidden = true
            window.rootViewController = nil
            UserDefaults.standard.removePersistentDomain(forName: suiteName)
        }

        private func layOut() {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
        }

        private func settle() async {
            for _ in 0..<12 {
                layOut()
                try? await Task.sleep(for: .milliseconds(25))
            }
        }
    }

    private func decodeJSON<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(T.self, from: Data(json.utf8))
    }

    private func makeGridFixture() throws -> ChampionshipGridResponse {
        try decodeJSON(ChampionshipGridResponse.self, json: """
        {
          "league": "nfl",
          "name": "NFL",
          "season": "2026–27",
          "columns": [
            {"key": "make_playoffs", "label": "Make Playoffs", "order": 1},
            {"key": "division", "label": "Division", "order": 2},
            {"key": "championship", "label": "Super Bowl", "order": 3}
          ],
          "teams": [
            {
              "name": "Philadelphia Eagles",
              "short_name": "PHI",
              "team_id": 549,
              "record": "2-0",
              "conference": "NFC",
              "division": "NFC East",
              "cells": {
                "make_playoffs": {"merged_probability": 0.77, "state": "live"},
                "division": {"merged_probability": 0.67, "state": "live"},
                "championship": {"merged_probability": 0.053, "state": "live"}
              }
            },
            {
              "name": "Detroit Lions",
              "short_name": "DET",
              "team_id": 567,
              "record": "2-1",
              "conference": "NFC",
              "division": "NFC North",
              "cells": {
                "make_playoffs": {"merged_probability": 0.66, "state": "live"},
                "division": {"merged_probability": 0.33, "state": "live"},
                "championship": {"merged_probability": 0.035, "state": "live"}
              }
            }
          ],
          "movers": [],
          "team_count": 2,
          "last_updated": null,
          "sources_available": [],
          "championship_market_id": null
        }
        """)
    }

    private func makeLeagueMarketsFixture() throws -> LeagueMarketsResponse {
        let iso = ISO8601DateFormatter()
        let upcomingISO = iso.string(from: Date().addingTimeInterval(3 * 3600))
        return try decodeJSON(LeagueMarketsResponse.self, json: """
        {
          "sport_key": "americanfootball_nfl",
          "total_markets": 1,
          "sections": {
            "championship": [
              {
                "id": 8801,
                "name": "Super Bowl LX Winner",
                "source": "kalshi",
                "outcome_count": 32,
                "top_outcomes": [
                  {"name": "Detroit Lions", "prob": 22.0},
                  {"name": "Kansas City Chiefs", "prob": 16.0}
                ]
              }
            ]
          },
          "upcoming_games": [
            {
              "id": 14780580,
              "sport": "americanfootball_nfl",
              "home_team": "Houston Texans",
              "away_team": "Indianapolis Colts",
              "commence_time": "\(upcomingISO)",
              "status": "scheduled",
              "current_odds": {
                "home_probability": 0.64,
                "away_probability": 0.36
              }
            }
          ],
          "recent_results": []
        }
        """)
    }

    private func makeHostedLeague(
        marketsShouldFail: Bool = false,
        dynamicTypeSize: DynamicTypeSize = .large,
        height: CGFloat = 1120
    ) throws -> HostedLeague14341 {
        let grid = try makeGridFixture()
        let markets = try makeLeagueMarketsFixture()
        let gridAnswer = HeldAnswer12982()
        gridAnswer.release()
        let marketsAnswer = HeldAnswer12982()

        let suiteName = "league-hold-still-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let navCoordinator = NavigationCoordinator()
        let authManager = AuthManager(restoreOnInit: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})

        let viewModel = LeagueGridViewModel(
            slug: "nfl",
            useSharedCache: false,
            gridFetch: { _ in
                await gridAnswer.wait()
                return grid
            },
            leagueMarketsFetch: { _ in
                await marketsAnswer.wait()
                if marketsShouldFail {
                    throw MockLeagueError14341.failed
                }
                return markets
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
            LeagueGridView(slug: "nfl", preloadedViewModel: viewModel)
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
        return HostedLeague14341(
            window: window,
            container: container,
            viewModel: viewModel,
            gridAnswer: gridAnswer,
            marketsAnswer: marketsAnswer,
            suiteName: suiteName
        )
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
        guard let dir = env["BL_14341_LEAGUE_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14341_LEAGUE_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    func testSlowLeagueMarketsWaitsForAtomicFirstFrameHoldStillDefault() async throws {
        let height: CGFloat = 1120
        let hosted = try makeHostedLeague(dynamicTypeSize: .large, height: height)
        defer { hosted.close() }

        // The grid has answered while leagueMarkets is still in flight.
        // Page must stay on skeleton rather than drawing Championship Probabilities first
        // and shoving it down when games arrive later.
        await hosted.waitUntilOnlyTheGridHasAnswered()
        let obsLoading = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let loadingText = obsLoading.map(\.text).joined(separator: " ")
        XCTAssertFalse(loadingText.localizedCaseInsensitiveContains("Philadelphia Eagles"), "Grid painted before leagueMarkets resolved: \(loadingText)")
        XCTAssertFalse(loadingText.localizedCaseInsensitiveContains("Loading games"), "Transient Loading games row should never appear: \(loadingText)")

        // Both endpoints resolved -> frame 1 reveals Upcoming + Championship Probabilities together.
        await hosted.letTheMarketsAnswer()
        let img0 = snapshot(hosted.container, height: height)
        try saveRenderIfRequested(img0, filename: "league-after-default-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Missing Upcoming on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Championship Probabilities"), "Missing Championship Probabilities on frame 1: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Philadelphia Eagles"), "Missing grid team on frame 1: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("Loading games"), "Transient Loading games row visible on frame 1: \(text0)")

        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))
        let champY0 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))
        let champY1 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs1))

        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "Upcoming shifted 0s->1s (\(upcomingY0) -> \(upcomingY1))")
        XCTAssertLessThanOrEqual(abs(champY1 - champY0), 1.0, "Championship Probabilities shifted 0s->1s (\(champY0) -> \(champY1))")

        try? await Task.sleep(for: .milliseconds(1950))
        let obs3 = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let upcomingY3 = try XCTUnwrap(topY(containing: "Upcoming", in: obs3))
        let champY3 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs3))

        XCTAssertLessThanOrEqual(abs(upcomingY3 - upcomingY0), 1.0, "Upcoming shifted 0s->3s (\(upcomingY0) -> \(upcomingY3))")
        XCTAssertLessThanOrEqual(abs(champY3 - champY0), 1.0, "Championship Probabilities shifted 0s->3s (\(champY0) -> \(champY3))")
    }

    func testSlowLeagueMarketsHoldStillXXXLarge() async throws {
        let height: CGFloat = 1480
        let hosted = try makeHostedLeague(dynamicTypeSize: .xxxLarge, height: height)
        defer { hosted.close() }

        await hosted.waitUntilOnlyTheGridHasAnswered()
        await hosted.letTheMarketsAnswer()
        let img0 = snapshot(hosted.container, height: height)
        try saveRenderIfRequested(img0, filename: "league-after-xxxl-390.png")
        let obs0 = try ocrObservations(img0, heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")

        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Upcoming"), "Missing Upcoming at XXXLarge: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Championship Probabilities"), "Missing Championship Probabilities at XXXLarge: \(text0)")
        let upcomingY0 = try XCTUnwrap(topY(containing: "Upcoming", in: obs0))
        let champY0 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs0))

        try? await Task.sleep(for: .milliseconds(600))
        let obs1 = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let upcomingY1 = try XCTUnwrap(topY(containing: "Upcoming", in: obs1))
        let champY1 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs1))

        XCTAssertLessThanOrEqual(abs(upcomingY1 - upcomingY0), 1.0, "XXXLarge Upcoming shifted (\(upcomingY0) -> \(upcomingY1))")
        XCTAssertLessThanOrEqual(abs(champY1 - champY0), 1.0, "XXXLarge Championship Probabilities shifted (\(champY0) -> \(champY1))")
    }

    func testLeagueMarketsFailureStillRevealsGridWithoutBannerOrShift() async throws {
        let height: CGFloat = 1120
        let hosted = try makeHostedLeague(marketsShouldFail: true, dynamicTypeSize: .large, height: height)
        defer { hosted.close() }

        await hosted.waitUntilOnlyTheGridHasAnswered()
        await hosted.letTheMarketsAnswer()
        let obs0 = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let text0 = obs0.map(\.text).joined(separator: " ")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Championship Probabilities"), "Grid failed to reveal when markets errored: \(text0)")
        XCTAssertTrue(text0.localizedCaseInsensitiveContains("Philadelphia Eagles"), "Grid team missing when markets errored: \(text0)")
        XCTAssertFalse(text0.localizedCaseInsensitiveContains("Loading games"), "Loading games banner leaked on markets error: \(text0)")
        let champY0 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs0))

        try? await Task.sleep(for: .milliseconds(550))
        let obs1 = try ocrObservations(snapshot(hosted.container, height: height), heightPt: height)
        let champY1 = try XCTUnwrap(topY(containing: "Championship Probabilities", in: obs1))
        XCTAssertLessThanOrEqual(abs(champY1 - champY0), 1.0, "Championship Probabilities shifted after markets failure")
    }
}
