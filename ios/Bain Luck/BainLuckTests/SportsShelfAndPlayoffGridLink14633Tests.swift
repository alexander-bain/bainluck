import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SportsShelfAndPlayoffGridLink14633Tests: XCTestCase {

    // MARK: - Test Doubles

    private nonisolated final class FakeSportsFeedProvider14633: SportsFeedProviding, @unchecked Sendable {
        let mainResponse: FeedResponse

        init(mainResponse: FeedResponse) {
            self.mainResponse = mainResponse
        }

        func fetchSportsFeed() async throws -> FeedResponse { mainResponse }

        func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            try! JSONDecoder().decode(FeedResponse.self, from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8))
        }

        func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            try! JSONDecoder().decode(GroupedFeedResponse.self, from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8))
        }

        func fetchSportsDayFeed(day: String, timezone: String, utcOffsetMinutes: Int, sport: String?) async throws -> SportsDayFeedResponse {
            SportsDayFeedResponse(day: day, dayKind: "future", timezone: timezone, items: [])
        }
    }

    private nonisolated struct FakeEventClient14633: EventDetailProviding {
        let event: EventDetail
        let historyJSON: String

        func fetchEvent(id: Int) async throws -> EventDetail { event }

        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(EventHistoryResponse.self, from: Data(historyJSON.utf8))
        }

        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            let json = """
            {
              "event_id": \(event.id),
              "home_team": "\(event.homeTeam)",
              "away_team": "\(event.awayTeam)",
              "home_team_futures": [
                {
                  "market_id": 8802,
                  "market_name": "NBA Regular Season Wins",
                  "display_category": "season_stat",
                  "outcome_id": 902,
                  "outcome_name": "\(event.homeTeam)",
                  "probability": 0.55
                }
              ],
              "away_team_futures": [
                {
                  "market_id": 8803,
                  "market_name": "NBA MVP",
                  "display_category": "award",
                  "outcome_id": 903,
                  "outcome_name": "\(event.awayTeam)",
                  "probability": 0.18
                }
              ]
            }
            """
            return try dec.decode(RelatedFuturesResponse.self, from: Data(json.utf8))
        }

        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(TeamProgressionResponse.self, from: Data(#"{"event_id":\#(event.id)}"#.utf8))
        }

        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            let json = """
            {"event_id": \(event.id), "home_team": "\(event.homeTeam)", "away_team": "\(event.awayTeam)", "status": "\(event.status ?? "scheduled")"}
            """
            return try dec.decode(GameMarketsResponse.self, from: Data(json.utf8))
        }

        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(LineMovementResponse.self, from: Data(#"{"event_id":\#(event.id),"movements":[]}"#.utf8))
        }
    }

    // MARK: - Helpers

    private func ptCalendar() -> Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    private func decodeSnake<T: Decodable>(_ type: T.Type, json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(type, from: Data(json.utf8))
    }

    private func snapshot<V: View>(_ view: V, height: CGFloat) -> UIImage {
        let host = hostForMeasurement(
            view
                .frame(width: 390, height: height, alignment: .topLeading)
                .environment(\.horizontalSizeClass, .compact)
                .environment(\.colorScheme, .light)
                .environment(\.dynamicTypeSize, .large),
            at: .large
        )
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let frame = CGRect(x: 0, y: 0, width: 390, height: height)
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        host.view.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<12 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.04))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func ocrLines(_ image: UIImage) throws -> [String] {
        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func saveRenderIfRequested(_ image: UIImage, filename: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BL_14633_RENDER_DIR"] ?? env["TEST_RUNNER_BL_14633_RENDER_DIR"],
              !dir.isEmpty,
              let png = image.pngData() else {
            return
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(filename)
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try png.write(to: url)
    }

    private func makeEventDetail(isPlayoff: Bool, stakesRaceOnly: Bool = false) throws -> (EventDetail, String) {
        let tagsJSON: String
        let importanceJSON: String
        let seriesJSON: String
        if isPlayoff {
            tagsJSON = #"["importance:playoff"]"#
            importanceJSON = #""playoff""#
            seriesJSON = """
            "series_best_of": 7,
            "home_series_wins": 2,
            "away_series_wins": 1,
            """
        } else {
            tagsJSON = stakesRaceOnly ? #"["stakes:playoff_race"]"# : #"[]"#
            importanceJSON = #""regular""#
            seriesJSON = ""
        }

        let eventJSON = """
        {
          "id": \(isPlayoff ? 9146332 : 9146331),
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "home_team": "Atlanta Hawks",
          "away_team": "Philadelphia 76ers",
          "commence_time": "2026-12-05T00:00:00Z",
          "status": "scheduled",
          "event_tags": \(tagsJSON),
          \(seriesJSON)
          "metadata": {
            "league": "NBA",
            "importance": \(importanceJSON)
          },
          "current_odds": {
            "home_probability": 0.44,
            "away_probability": 0.56
          },
          "espn": {
            "broadcast": "NBA LP"
          }
        }
        """
        let histJSON = """
        {
          "event_id": \(isPlayoff ? 9146332 : 9146331),
          "home_team": "Atlanta Hawks",
          "away_team": "Philadelphia 76ers",
          "status": "scheduled",
          "commence_time": "2026-12-05T00:00:00Z",
          "history": [
            {"timestamp": "2026-12-04T10:00:00Z", "home_probability": 0.45, "away_probability": 0.55, "source": "betting"},
            {"timestamp": "2026-12-04T12:00:00Z", "home_probability": 0.44, "away_probability": 0.56, "source": "betting"}
          ]
        }
        """
        let detail = try decodeSnake(EventDetail.self, json: eventJSON)
        return (detail, histJSON)
    }

    // MARK: - Part 1: Sports Tab Futures Shelf Order (#14633 / 256: B + 584: B)

    func testSportsTabWithGamesFartherThanSixHoursAwayOmitsFuturesShelf() async throws {
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T12:30:00Z")) // 4:30 AM PT
        let gameTonightISO = "2026-12-05T00:00:00Z" // 4:00 PM PT (11.5h later -> >6h)
        let finishedEarlierISO = "2026-12-04T06:00:00Z"

        let feedWithUpcoming = try decodeSnake(FeedResponse.self, json: """
        {
          "items": [
            {
              "type": "futures",
              "score": 96,
              "data": {
                "id": 8801,
                "name": "NBA Championship Winner",
                "llm_sport_category": "basketball",
                "outcome_count": 30,
                "top_outcomes": [
                  {"id": 1, "name": "Oklahoma City Thunder", "probability": 0.34, "rank": 1}
                ]
              }
            },
            {
              "type": "event",
              "score": 88,
              "data": {
                "id": 15355265,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "scheduled",
                "away_team": "Philadelphia 76ers",
                "home_team": "Atlanta Hawks",
                "commence_time": "\(gameTonightISO)",
                "current_odds": {"away_probability": 0.56, "home_probability": 0.44}
              }
            }
          ],
          "total": 2,
          "limit": 200,
          "offset": 0,
          "has_more": false
        }
        """)

        let vmGames = FeedViewModel(client: FakeSportsFeedProvider14633(mainResponse: feedWithUpcoming), clock: { now }, autoRefreshEnabled: false)
        await vmGames.startLoad()
        XCTAssertFalse(vmGames.futuresShelfLeads(for: "all"), "Upcoming games >6h out must suppress leading Futures shelf")

        let defaults = UserDefaults(suiteName: "test.14633.\(UUID().uuidString)")!
        let viewGames = FeedView(
            viewModel: vmGames,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: [:],
            dayRowNowOverride: now,
            dayRowCalendarOverride: ptCalendar()
        )
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))

        let imgGames = snapshot(viewGames, height: 900)
        try saveRenderIfRequested(imgGames, filename: "14633-sports-games-day-390.png")
        let flatGames = try ocrLines(imgGames).joined(separator: " ")
        XCTAssertTrue(flatGames.localizedCaseInsensitiveContains("Upcoming"), "Sports tab must show Upcoming games: \(flatGames)")
        XCTAssertFalse(flatGames.localizedCaseInsensitiveContains("Futures"), "Sports tab must omit Futures shelf on a game night: \(flatGames)")

        // Finished games only also suppress leading Futures shelf.
        let feedFinished = try decodeSnake(FeedResponse.self, json: """
        {
          "items": [
            {
              "type": "futures",
              "score": 96,
              "data": {
                "id": 8801,
                "name": "NBA Championship Winner",
                "llm_sport_category": "basketball",
                "outcome_count": 30,
                "top_outcomes": [
                  {"id": 1, "name": "Oklahoma City Thunder", "probability": 0.34, "rank": 1}
                ]
              }
            },
            {
              "type": "event",
              "score": 88,
              "data": {
                "id": 15355266,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "completed",
                "away_team": "Los Angeles Lakers",
                "home_team": "Boston Celtics",
                "away_score": 102,
                "home_score": 110,
                "commence_time": "\(finishedEarlierISO)"
              }
            }
          ],
          "total": 2,
          "limit": 200,
          "offset": 0,
          "has_more": false
        }
        """)
        let vmFinished = FeedViewModel(client: FakeSportsFeedProvider14633(mainResponse: feedFinished), clock: { now }, autoRefreshEnabled: false)
        await vmFinished.startLoad()
        XCTAssertFalse(vmFinished.futuresShelfLeads(for: "all"), "Finished games must also suppress leading Futures shelf")
    }

    func testSportsTabWithNoGamesIsNotEmptyAndLeadsWithFuturesShelf() async throws {
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T12:30:00Z"))
        let feedQuiet = try decodeSnake(FeedResponse.self, json: """
        {
          "items": [
            {
              "type": "futures",
              "score": 96,
              "data": {
                "id": 8801,
                "name": "NBA Championship Winner",
                "llm_sport_category": "basketball",
                "outcome_count": 30,
                "top_outcomes": [
                  {"id": 1, "name": "Oklahoma City Thunder", "probability": 0.34, "rank": 1}
                ]
              }
            }
          ],
          "total": 1,
          "limit": 200,
          "offset": 0,
          "has_more": false
        }
        """)

        let vmQuiet = FeedViewModel(client: FakeSportsFeedProvider14633(mainResponse: feedQuiet), clock: { now }, autoRefreshEnabled: false)
        await vmQuiet.startLoad()
        XCTAssertTrue(vmQuiet.futuresShelfLeads(for: "all"), "A day with zero games must still surface Futures shelf")

        let defaults = UserDefaults(suiteName: "test.14633.quiet.\(UUID().uuidString)")!
        let viewQuiet = FeedView(
            viewModel: vmQuiet,
            leagueExpansionDefaults: defaults,
            sportAffinitiesOverride: [:],
            dayRowNowOverride: now,
            dayRowCalendarOverride: ptCalendar()
        )
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))

        let imgQuiet = snapshot(viewQuiet, height: 900)
        try saveRenderIfRequested(imgQuiet, filename: "14633-sports-quiet-day-390.png")
        let flatQuiet = try ocrLines(imgQuiet).joined(separator: " ")
        XCTAssertTrue(flatQuiet.localizedCaseInsensitiveContains("Futures"), "Zero-game day must render Futures shelf: \(flatQuiet)")
        XCTAssertTrue(flatQuiet.localizedCaseInsensitiveContains("NBA Championship"), "Missing futures card on zero-game day: \(flatQuiet)")
    }

    // MARK: - Part 2: Call 135 — Championship Grid Link Only for Playoff Games

    func testChampionshipGridLinkPolicyMatchesPlayoffSignalsOnly() throws {
        let (regular, _) = try makeEventDetail(isPlayoff: false, stakesRaceOnly: false)
        let (regularRace, _) = try makeEventDetail(isPlayoff: false, stakesRaceOnly: true)
        let (playoff, _) = try makeEventDetail(isPlayoff: true)

        XCTAssertFalse(EventDetailView.ChampionshipGridLinkPolicy14633.showsChampionshipGridLink(for: regular))
        XCTAssertFalse(EventDetailView.ChampionshipGridLinkPolicy14633.showsChampionshipGridLink(for: regularRace), "Regular-season playoff_race stakes must not show Championship Grid link")
        XCTAssertTrue(EventDetailView.ChampionshipGridLinkPolicy14633.showsChampionshipGridLink(for: playoff))
    }

    func testGamePageFooterShowsChampionshipGridLinkOnlyForPlayoffGameAt390Light() async throws {
        let (regular, regularHist) = try makeEventDetail(isPlayoff: false, stakesRaceOnly: true)
        let (playoff, playoffHist) = try makeEventDetail(isPlayoff: true)
        let auth = AuthManager(restoreOnInit: false)
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-04T12:40:00Z"))

        let regularVM = EventDetailViewModel(
            eventId: regular.id,
            client: FakeEventClient14633(event: regular, historyJSON: regularHist)
        )
        await regularVM.load(fresh: false, awaitingOptionalSections: true)
        defer { regularVM.stopRefresh() }

        let regularView = NavigationStack {
            EventDetailView(eventId: regular.id, viewModel: regularVM, displayAsOf: now)
                .withLoadedEventForTest12278(regular, viewModel: regularVM)
        }
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
        .environmentObject(auth)

        let regularImg = snapshot(regularView, height: 1550)
        try saveRenderIfRequested(regularImg, filename: "14633-regular-season-foot-390.png")
        let regularText = try ocrLines(regularImg).joined(separator: " ")
        XCTAssertTrue(regularText.localizedCaseInsensitiveContains("Browse related markets"), "Missing Browse related markets on regular-season foot: \(regularText)")
        XCTAssertTrue(regularText.localizedCaseInsensitiveContains("Game Info"), "Missing Game Info on regular-season foot: \(regularText)")
        XCTAssertFalse(regularText.localizedCaseInsensitiveContains("Championship Grid"), "Regular-season game must NOT show Championship Grid link: \(regularText)")

        let playoffVM = EventDetailViewModel(
            eventId: playoff.id,
            client: FakeEventClient14633(event: playoff, historyJSON: playoffHist)
        )
        await playoffVM.load(fresh: false, awaitingOptionalSections: true)
        defer { playoffVM.stopRefresh() }

        let playoffView = NavigationStack {
            EventDetailView(eventId: playoff.id, viewModel: playoffVM, displayAsOf: now)
                .withLoadedEventForTest12278(playoff, viewModel: playoffVM)
        }
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
        .environmentObject(auth)

        let playoffImg = snapshot(playoffView, height: 1550)
        try saveRenderIfRequested(playoffImg, filename: "14633-playoff-foot-390.png")
        let playoffText = try ocrLines(playoffImg).joined(separator: " ")
        XCTAssertTrue(playoffText.localizedCaseInsensitiveContains("Browse related markets"), "Missing Browse related markets on playoff foot: \(playoffText)")
        XCTAssertTrue(playoffText.localizedCaseInsensitiveContains("NBA Championship Grid"), "Playoff game MUST show NBA Championship Grid link: \(playoffText)")
        XCTAssertTrue(playoffText.localizedCaseInsensitiveContains("Game Info"), "Missing Game Info on playoff foot: \(playoffText)")
    }
}
#endif
