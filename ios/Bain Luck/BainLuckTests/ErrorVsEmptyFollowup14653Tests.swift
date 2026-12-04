import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

@MainActor
final class ErrorVsEmptyFollowup14653Tests: XCTestCase {

    private enum MockFollowupError14653: Error {
        case failed
    }

    private final class TraitContainer14653: UIViewController {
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

    private static let mastersJSON = #"""
    {
      "tournament": {
        "name": "The Masters",
        "slug": "the-masters",
        "key": "the_masters",
        "is_major": true,
        "tour": "pga",
        "tour_label": "PGA Tour",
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
        }
      ],
      "evolution_market_id": 9001,
      "markets": [],
      "round_top_groups": []
    }
    """#

    private static let emptyGolfLeaderboardJSON = #"""
    {
      "status": "idle",
      "event_name": null,
      "current_round": null,
      "last_updated": null,
      "tour": "pga",
      "player_count": 0,
      "has_snapshot": false,
      "players": []
    }
    """#

    private static let liveGolfLeaderboardJSON = #"""
    {
      "status": "live",
      "event_name": "The Masters",
      "current_round": 2,
      "last_updated": "2026-04-10T18:55:00Z",
      "tour": "pga",
      "player_count": 90,
      "has_snapshot": true,
      "players": [
        {
          "position": "1",
          "name": "Scottie Scheffler",
          "score": "-8",
          "total_score_raw": -8,
          "today": "-4",
          "today_raw": -4,
          "thru": "14",
          "hole": "15",
          "win_prob": 0.24,
          "current_round": 2
        },
        {
          "position": "T2",
          "name": "Rory McIlroy",
          "score": "-6",
          "total_score_raw": -6,
          "today": "-3",
          "today_raw": -3,
          "thru": "16",
          "hole": "17",
          "win_prob": 0.14,
          "current_round": 2
        }
      ]
    }
    """#

    private static let teamPageJSON = #"""
    {
      "team": {
        "id": 549,
        "slug": "philadelphia-eagles",
        "name": "Philadelphia Eagles",
        "abbreviation": "PHI",
        "location": "Philadelphia",
        "sport_key": "americanfootball_nfl",
        "sport_name": "NFL",
        "primary_color": "#06424d",
        "secondary_color": "#000000",
        "record": "2-0"
      },
      "championship_path": [
        {
          "tier": 2,
          "label": "Division",
          "market_name": "NFC East Division Winner",
          "market_id": 2,
          "probability": 0.665,
          "rank": null,
          "movement": null
        }
      ],
      "upcoming_events": [
        {
          "id": 9239010,
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "away_team": "Dallas Cowboys",
          "home_team": "Philadelphia Eagles",
          "commence_time": "2026-12-20T18:00:00Z",
          "status": "scheduled",
          "is_home": true,
          "win_probability": 0.64
        }
      ],
      "recent_events": [],
      "futures": [
        {
          "outcome_id": 103,
          "outcome_name": "Philadelphia Eagles",
          "market_id": 50,
          "market_name": "Pro Football: 2026-27 Defensive Player of the Year",
          "market_tier": 3,
          "category": "football",
          "source": "kalshi",
          "probability": 0.14,
          "probability_change_24h": null,
          "rank": 2,
          "total_outcomes": 12,
          "resolution_date": null,
          "is_winner": false,
          "matched_team": null,
          "canonical_market_key": null
        }
      ]
    }
    """#

    private func decodeJSON<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(T.self, from: Data(json.utf8))
    }

    private func makeFeed(now: Date, empty: Bool) throws -> FeedResponse {
        if empty {
            return try decodeJSON(FeedResponse.self, json: """
            {
              "items": [],
              "total": 0,
              "limit": 50,
              "offset": 0,
              "has_more": false
            }
            """)
        }
        let upcomingISO = ISO8601DateFormatter().string(from: now.addingTimeInterval(3600))
        return try decodeJSON(FeedResponse.self, json: """
        {
          "items": [
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 15357170,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "home_team": "Boston Celtics",
                "away_team": "New York Knicks",
                "commence_time": "\(upcomingISO)",
                "status": "scheduled",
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

    private func makeEmptyMarkets(sportKey: String) throws -> LeagueMarketsResponse {
        try decodeJSON(LeagueMarketsResponse.self, json: """
        {
          "sport_key": "\(sportKey)",
          "total_markets": 0,
          "sections": {},
          "upcoming_games": [],
          "recent_results": []
        }
        """)
    }

    private func makeNonEmptyMarkets(sportKey: String) throws -> LeagueMarketsResponse {
        try decodeJSON(LeagueMarketsResponse.self, json: """
        {
          "sport_key": "\(sportKey)",
          "total_markets": 1,
          "sections": {
            "championship": [
              {
                "id": 8801,
                "name": "NBA Championship Winner",
                "source": "kalshi",
                "outcome_count": 16,
                "top_outcomes": [{"name": "Boston Celtics", "prob": 31.0}]
              }
            ]
          },
          "upcoming_games": [],
          "recent_results": []
        }
        """)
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

    private func recognizeOCR(_ image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
    }

    private func saveRenderIfRequested(_ image: UIImage, filename: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BL_14653_FOLLOWUP_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14653_FOLLOWUP_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    private func host<Content: View>(
        _ content: Content,
        dynamicTypeSize: DynamicTypeSize,
        height: CGFloat
    ) -> (UIWindow, TraitContainer14653, String) {
        let suiteName = "followup-14653-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let navCoordinator = NavigationCoordinator()
        let authManager = AuthManager(restoreOnInit: false)
        let followManager = FollowManager295A(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})

        let wrapped = content
            .frame(width: 390, height: height, alignment: .topLeading)
            .background(Color(UIColor.systemGroupedBackground))
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environmentObject(pinManager)
            .environmentObject(navCoordinator)
            .environmentObject(authManager)
            .environment(\.followManager295A, followManager)
            .environment(\.gameAlertsPrompt295A, alertsPrompt)

        let hostVC = hostForMeasurement(wrapped, at: dynamicTypeSize)
        hostVC.view.backgroundColor = UIColor.systemGroupedBackground
        let uiSize: UIContentSizeCategory = dynamicTypeSize.isAccessibilitySize
            ? .accessibilityExtraExtraExtraLarge
            : .large
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14653(child: hostVC, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: 390, height: height)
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

    // MARK: - 1. Golf Tournament Live Leaderboard

    func testGolfLiveLeaderboardFailureVsEmptyAndRetryRecovery() async throws {
        let tournament = try decodeJSON(GolfTournamentDetailResponse.self, json: Self.mastersJSON)
        let liveLB = try decodeJSON(GolfLeaderboardResponse.self, json: Self.liveGolfLeaderboardJSON)
        let emptyLB = try decodeJSON(GolfLeaderboardResponse.self, json: Self.emptyGolfLeaderboardJSON)

        // Error case (inject offline fetchers into `loadAtlasData` so unit test makes no network calls)
        var shouldFail = true
        let lbFetcher: @Sendable (String) async throws -> GolfLeaderboardResponse = { _ in
            if shouldFail {
                throw MockFollowupError14653.failed
            }
            return liveLB
        }
        let vm = GolfTournamentViewModel(
            slug: "the-masters",
            tournamentFetchForTest: { _ in tournament },
            atlasDataFetchForTest: { response, slug in
                await GolfTournamentViewModel.loadAtlasData(
                    for: response,
                    tournamentSlug: slug,
                    fetchMarket: { _ in throw MockFollowupError14653.failed },
                    fetchTimeline: { _ in throw MockFollowupError14653.failed },
                    fetchTournamentTimeline: { _ in throw MockFollowupError14653.failed },
                    fetchLeaderboard: lbFetcher
                )
            },
            leaderboardFetchForTest: lbFetcher,
            atlasLoadBudget: .milliseconds(1500)
        )
        await vm.load()
        guard case .loaded = vm.state else {
            return XCTFail("Expected loaded state")
        }
        XCTAssertNil(vm.atlasData.liveLeaderboard)
        XCTAssertTrue(vm.atlasData.liveLeaderboardFailed)

        // Recovery via retryLiveLeaderboard()
        shouldFail = false
        await vm.retryLiveLeaderboard()
        XCTAssertFalse(vm.atlasData.liveLeaderboardFailed)
        XCTAssertEqual(vm.atlasData.liveLeaderboard?.currentRound, 2)
        XCTAssertEqual(vm.atlasData.liveLeaderboard?.rows.first?.parDisplay, "−8")

        // Cancellation is not treated as failure
        let cancelData = await GolfTournamentViewModel.loadAtlasData(
            for: tournament,
            tournamentSlug: "the-masters",
            fetchMarket: { _ in throw CancellationError() },
            fetchTimeline: { _ in throw CancellationError() },
            fetchTournamentTimeline: { _ in throw CancellationError() },
            fetchLeaderboard: { _ in throw CancellationError() }
        )
        XCTAssertNil(cancelData.liveLeaderboard)
        XCTAssertFalse(cancelData.liveLeaderboardFailed)

        // Clean empty 200 response stays empty without retry banner
        let emptyData = await GolfTournamentViewModel.loadAtlasData(
            for: tournament,
            tournamentSlug: "the-masters",
            fetchMarket: { _ in throw MockFollowupError14653.failed },
            fetchTimeline: { _ in throw MockFollowupError14653.failed },
            fetchTournamentTimeline: { _ in throw MockFollowupError14653.failed },
            fetchLeaderboard: { _ in emptyLB }
        )
        XCTAssertNil(emptyData.liveLeaderboard)
        XCTAssertFalse(emptyData.liveLeaderboardFailed)
    }

    func testGolfLiveLeaderboardFailedRowRendersAtDefaultAndLargest390() async throws {
        let response = try decodeJSON(GolfTournamentDetailResponse.self, json: Self.mastersJSON)
        let presentation = GolfTournamentPresentation(response: response)
        var atlas = EventAtlasGolfTournament11666.TournamentAtlasData()
        atlas.liveLeaderboardFailed = true

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1400)),
        ] {
            let view = NavigationStack {
                GolfTournamentView(
                    slug: "the-masters",
                    displayName: "The Masters",
                    loadedPresentationForTest: presentation,
                    atlasDataForTest: atlas
                )
            }
            let (window, container, suiteName) = host(view, dynamicTypeSize: size, height: h)
            defer {
                window.isHidden = true
                window.rootViewController = nil
                UserDefaults.standard.removePersistentDomain(forName: suiteName)
            }
            try? await Task.sleep(for: .milliseconds(80))
            let img = snapshot(container, height: h)
            try saveRenderIfRequested(img, filename: "14653-golf-leaderboard-failed-\(tag)-390.png")
            let ocr = try recognizeOCR(img)
            XCTAssertTrue(ocr.contains("Scheffler"), "Missing golfer row [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Couldn't load live leaderboard."), "Missing retry message [\(tag)]: \(ocr)")
        }
    }

    // MARK: - 2. Sport Category League-Market Shelves

    func testSportCategoryLeagueMarketsFailureVsEmptyAndRetryRecovery() async throws {
        let now = Date()
        let validFeed = try makeFeed(now: now, empty: false)
        let emptyFeed = try makeFeed(now: now, empty: true)
        let nonEmptyMarkets = try makeNonEmptyMarkets(sportKey: "basketball")
        let emptyMarkets = try makeEmptyMarkets(sportKey: "basketball")

        // Failed markets + valid feed
        var failMarkets = true
        let vm = SportCategoryViewModel(
            categoryKey: "basketball",
            clock: { now },
            feedFetch: { _, _, _, _, _ in validFeed },
            leagueMarketsFetch: { _ in
                if failMarkets { throw MockFollowupError14653.failed }
                return nonEmptyMarkets
            }
        )
        await vm.load()
        XCTAssertTrue(vm.leagueMarketsFailed)
        XCTAssertNil(vm.error)
        XCTAssertFalse(vm.drawsNoRows)

        // Retry recovers shelves without dropping feed items
        failMarkets = false
        await vm.retryLeagueMarkets()
        XCTAssertFalse(vm.leagueMarketsFailed)
        XCTAssertEqual(vm.leagueMarkets?.totalMarkets, 1)
        XCTAssertEqual(vm.items.count, 1)

        // Failed markets + empty feed -> must NOT say "No Basketball Right Now"
        let emptyFeedFailedMarketsVM = SportCategoryViewModel(
            categoryKey: "basketball",
            clock: { now },
            feedFetch: { _, _, _, _, _ in emptyFeed },
            leagueMarketsFetch: { _ in throw MockFollowupError14653.failed }
        )
        await emptyFeedFailedMarketsVM.load()
        XCTAssertTrue(emptyFeedFailedMarketsVM.leagueMarketsFailed)
        XCTAssertFalse(emptyFeedFailedMarketsVM.drawsNoRows)

        // Clean empty 200 markets + empty feed -> drawsNoRows == true, leagueMarketsFailed == false
        let cleanEmptyVM = SportCategoryViewModel(
            categoryKey: "basketball",
            clock: { now },
            feedFetch: { _, _, _, _, _ in emptyFeed },
            leagueMarketsFetch: { _ in emptyMarkets }
        )
        await cleanEmptyVM.load()
        XCTAssertFalse(cleanEmptyVM.leagueMarketsFailed)
        XCTAssertTrue(cleanEmptyVM.drawsNoRows)

        // Cancellation does not mark leagueMarketsFailed
        let cancelledVM = SportCategoryViewModel(
            categoryKey: "basketball",
            clock: { now },
            feedFetch: { _, _, _, _, _ in validFeed },
            leagueMarketsFetch: { _ in throw CancellationError() }
        )
        await cancelledVM.load()
        XCTAssertFalse(cancelledVM.leagueMarketsFailed)
    }

    func testSportCategoryLeagueMarketsFailedRowRendersAtDefaultAndLargest390() async throws {
        let now = Date()
        let feed = try makeFeed(now: now, empty: false)

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1400)),
        ] {
            let vm = SportCategoryViewModel(
                categoryKey: "basketball",
                clock: { now },
                feedFetch: { _, _, _, _, _ in feed },
                leagueMarketsFetch: { _ in throw MockFollowupError14653.failed }
            )
            let view = NavigationStack {
                SportCategoryView(
                    categoryKey: "basketball",
                    categoryName: "Basketball",
                    preloadedViewModel: vm,
                    runLoadOnAppearForTest: true
                )
            }
            let (window, container, suiteName) = host(view, dynamicTypeSize: size, height: h)
            defer {
                window.isHidden = true
                window.rootViewController = nil
                UserDefaults.standard.removePersistentDomain(forName: suiteName)
            }
            try? await Task.sleep(for: .milliseconds(160))
            let img = snapshot(container, height: h)
            try saveRenderIfRequested(img, filename: "14653-sport-markets-failed-\(tag)-390.png")
            let ocr = try recognizeOCR(img)
            XCTAssertTrue(ocr.contains("Boston") || ocr.contains("Celtics"), "Missing game row [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Couldn't load league markets."), "Missing league markets retry text [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Try again"), "Missing Try again button [\(tag)]: \(ocr)")
        }
    }

    // MARK: - 3. Team Page Division Race

    func testTeamDivisionRaceFailedRowRendersAndPreservesSurroundingSections390() async throws {
        let teamPage = try decodeJSON(TeamPageResponse.self, json: Self.teamPageJSON)

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(920)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(2000)),
        ] {
            let view = NavigationStack {
                TeamDetailView(
                    slug: "philadelphia-eagles",
                    teamPageFetchForTest: { _ in teamPage },
                    championshipGridFetchForTest: { _ in throw MockFollowupError14653.failed },
                    futuresDetailFetchForTest: { id in throw APIError.httpError(statusCode: 404, body: "unused \(id)") },
                    gridLoadBudget: .milliseconds(500)
                )
            }
            let (window, container, suiteName) = host(view, dynamicTypeSize: size, height: h)
            defer {
                window.isHidden = true
                window.rootViewController = nil
                UserDefaults.standard.removePersistentDomain(forName: suiteName)
            }
            try? await Task.sleep(for: .milliseconds(220))
            let img = snapshot(container, height: h)
            try saveRenderIfRequested(img, filename: "14653-team-division-race-failed-\(tag)-390.png")
            let ocr = try recognizeOCR(img)
            XCTAssertTrue(ocr.contains("Upcoming"), "Missing Upcoming section [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Division Race"), "Missing Division Race section [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Couldn't load Division Race."), "Missing Division Race retry copy [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Try again"), "Missing Try again button [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Season Futures"), "Missing Season Futures section [\(tag)]: \(ocr)")
        }
    }
}
