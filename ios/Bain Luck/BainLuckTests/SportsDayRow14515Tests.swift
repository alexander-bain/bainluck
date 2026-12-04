import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SportsDayRow14515Tests: XCTestCase {

    // MARK: - Test Double

    private nonisolated final class FakeSportsDayProvider14515: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private let mainResponse: FeedResponse
        private let backfillResponse: FeedResponse
        private let dayResponses: [String: SportsDayFeedResponse]
        private let dayErrors: [String: Error]
        private let beforeDayReturn: (@Sendable (Int) async -> Void)?
        private var _dayCalls: [(day: String, timezone: String, offsetMinutes: Int)] = []

        var dayCalls: [(day: String, timezone: String, offsetMinutes: Int)] {
            lock.withLock { _dayCalls }
        }

        init(
            mainResponse: FeedResponse,
            backfillResponse: FeedResponse? = nil,
            dayResponses: [String: SportsDayFeedResponse] = [:],
            dayErrors: [String: Error] = [:],
            beforeDayReturn: (@Sendable (Int) async -> Void)? = nil
        ) {
            self.mainResponse = mainResponse
            self.backfillResponse = backfillResponse ?? (try! JSONDecoder().decode(
                FeedResponse.self,
                from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8)
            ))
            self.dayResponses = dayResponses
            self.dayErrors = dayErrors
            self.beforeDayReturn = beforeDayReturn
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            mainResponse
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            backfillResponse
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            try! JSONDecoder().decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8)
            )
        }

        nonisolated func fetchSportsDayFeed(
            day: String,
            timezone: String,
            utcOffsetMinutes: Int,
            sport: String?
        ) async throws -> SportsDayFeedResponse {
            let attempt = lock.withLock { () -> Int in
                _dayCalls.append((day: day, timezone: timezone, offsetMinutes: utcOffsetMinutes))
                return _dayCalls.count
            }
            if let beforeDayReturn {
                await beforeDayReturn(attempt)
            }
            if let err = dayErrors[day] {
                throw err
            }
            if let hit = dayResponses[day] {
                return hit
            }
            return SportsDayFeedResponse(day: day, dayKind: "future", timezone: timezone, items: [])
        }
    }

    // MARK: - Helpers

    private func ptCalendar() -> Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "America/Los_Angeles")!
        return cal
    }

    private func isoDate(_ str: String) throws -> Date {
        let fmt = ISO8601DateFormatter()
        return try XCTUnwrap(fmt.date(from: str))
    }

    private func decodeFeedResponse(_ json: String) throws -> FeedResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(json.utf8))
    }

    private func decodeItem(_ json: String) throws -> FeedItem {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedItem.self, from: Data(json.utf8))
    }

    private func gameNightFeedResponse() throws -> FeedResponse {
        let json = """
        {
          "items": [
            {
              "type": "event",
              "score": 96,
              "data": {
                "id": 1001,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "live",
                "away_team": "Boston Celtics",
                "home_team": "Milwaukee Bucks",
                "away_score": 84,
                "home_score": 81,
                "commence_time": "2026-12-04T01:00:00Z",
                "espn": { "period": "Q3", "game_clock": "4:22" },
                "away_team_data": { "abbreviation": "BOS", "primary_color": "#007A33" },
                "home_team_data": { "abbreviation": "MIL", "primary_color": "#00471B" },
                "current_odds": { "away_probability": 0.58, "home_probability": 0.42, "away_rendered_percent": 58, "home_rendered_percent": 42 }
              }
            },
            {
              "type": "event",
              "score": 91,
              "data": {
                "id": 1002,
                "sport": "americanfootball_nfl",
                "sport_name": "NFL",
                "status": "scheduled",
                "away_team": "Dallas Cowboys",
                "home_team": "Detroit Lions",
                "commence_time": "2026-12-04T01:15:00Z",
                "away_team_data": { "abbreviation": "DAL", "primary_color": "#003594" },
                "home_team_data": { "abbreviation": "DET", "primary_color": "#0076B6" },
                "current_odds": { "away_probability": 0.39, "home_probability": 0.61, "away_rendered_percent": 39, "home_rendered_percent": 61 }
              }
            },
            {
              "type": "futures",
              "score": 94,
              "data": {
                "id": 8801,
                "name": "Super Bowl LX Winner",
                "llm_sport_category": "football",
                "outcome_count": 32,
                "top_outcomes": [
                  { "id": 1, "name": "Detroit Lions", "probability": 0.24, "rank": 1 },
                  { "id": 2, "name": "Kansas City Chiefs", "probability": 0.18, "rank": 2 },
                  { "id": 3, "name": "Buffalo Bills", "probability": 0.15, "rank": 3 }
                ]
              }
            }
          ],
          "total": 3,
          "limit": 50,
          "offset": 0,
          "has_more": false
        }
        """
        return try decodeFeedResponse(json)
    }

    private func sampleGameNightItems() throws -> [FeedItem] {
        try gameNightFeedResponse().items
    }

    private func sampleYesterdayFinals() throws -> [FeedItem] {
        [
            try decodeItem("""
            {
              "type": "event",
              "score": 82,
              "data": {
                "id": 2001,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "completed",
                "away_team": "Denver Nuggets",
                "home_team": "Los Angeles Clippers",
                "away_score": 114,
                "home_score": 108,
                "commence_time": "2026-12-03T03:00:00Z",
                "ended_at": "2026-12-03T05:35:00Z",
                "away_team_data": { "abbreviation": "DEN", "primary_color": "#0E2240" },
                "home_team_data": { "abbreviation": "LAC", "primary_color": "#C8102E" },
                "prematch_odds": { "away_probability": 0.62, "home_probability": 0.38, "away_rendered_percent": 62, "home_rendered_percent": 38 }
              }
            }
            """),
            try decodeItem("""
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 2002,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "completed",
                "away_team": "New York Knicks",
                "home_team": "Philadelphia 76ers",
                "away_score": 121,
                "home_score": 117,
                "commence_time": "2026-12-03T00:30:00Z",
                "ended_at": "2026-12-03T03:00:00Z",
                "away_team_data": { "abbreviation": "NYK", "primary_color": "#006BB6" },
                "home_team_data": { "abbreviation": "PHI", "primary_color": "#006BB6" },
                "prematch_odds": { "away_probability": 0.54, "home_probability": 0.46, "away_rendered_percent": 54, "home_rendered_percent": 46 }
              }
            }
            """),
            try decodeItem("""
            {
              "type": "event",
              "score": 78,
              "data": {
                "id": 2003,
                "sport": "icehockey_nhl",
                "sport_name": "NHL",
                "status": "completed",
                "away_team": "Edmonton Oilers",
                "home_team": "Vancouver Canucks",
                "away_score": 4,
                "home_score": 2,
                "commence_time": "2026-12-03T03:00:00Z",
                "ended_at": "2026-12-03T05:45:00Z",
                "away_team_data": { "abbreviation": "EDM", "primary_color": "#041E42" },
                "home_team_data": { "abbreviation": "VAN", "primary_color": "#00205B" },
                "prematch_odds": { "away_probability": 0.56, "home_probability": 0.44, "away_rendered_percent": 56, "home_rendered_percent": 44 }
              }
            }
            """)
        ]
    }

    private func sampleSundayGames() throws -> [FeedItem] {
        [
            try decodeItem("""
            {
              "type": "event",
              "score": 88,
              "data": {
                "id": 3001,
                "sport": "americanfootball_nfl",
                "sport_name": "NFL",
                "status": "scheduled",
                "away_team": "Baltimore Ravens",
                "home_team": "Buffalo Bills",
                "commence_time": "2026-12-06T21:25:00Z",
                "away_team_data": { "abbreviation": "BAL", "primary_color": "#241773" },
                "home_team_data": { "abbreviation": "BUF", "primary_color": "#00338D" },
                "current_odds": { "away_probability": 0.48, "home_probability": 0.52, "away_rendered_percent": 48, "home_rendered_percent": 52 }
              }
            }
            """),
            try decodeItem("""
            {
              "type": "event",
              "score": 97,
              "data": {
                "id": 3002,
                "sport": "americanfootball_nfl",
                "sport_name": "NFL",
                "status": "scheduled",
                "away_team": "Kansas City Chiefs",
                "home_team": "San Francisco 49ers",
                "commence_time": "2026-12-07T01:20:00Z",
                "away_team_data": { "abbreviation": "KC", "primary_color": "#E31837" },
                "home_team_data": { "abbreviation": "SF", "primary_color": "#AA0000" },
                "current_odds": { "away_probability": 0.55, "home_probability": 0.45, "away_rendered_percent": 55, "home_rendered_percent": 45 }
              }
            }
            """),
            try decodeItem("""
            {
              "type": "event",
              "score": 76,
              "data": {
                "id": 3003,
                "sport": "soccer_epl",
                "sport_name": "EPL",
                "status": "scheduled",
                "away_team": "Arsenal",
                "home_team": "Chelsea",
                "commence_time": "2026-12-06T16:30:00Z",
                "current_odds": { "away_probability": 0.44, "draw_probability": 0.28, "home_probability": 0.28 }
              }
            }
            """)
        ]
    }

    // MARK: - Unit Tests

    func testPillsThroughWeekendAndSundayRollover() throws {
        let cal = ptCalendar()
        // Thu Dec 3, 2026 6:00 PM PST = 2026-12-04T02:00:00Z
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let thuPills = SportsDayRow14515.pills(now: thuNow, calendar: cal)
        XCTAssertEqual(thuPills.map(\.shortLabel), ["Yesterday", "Today", "Tomorrow", "Sat", "Sun"])
        XCTAssertEqual(thuPills.map(\.dayISO), ["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06"])
        XCTAssertEqual(thuPills.map(\.kind), [.past, .today, .future, .future, .future])

        // Sat Dec 5, 2026 12:00 PM PST = 2026-12-05T20:00:00Z
        let satNow = try isoDate("2026-12-05T20:00:00Z")
        let satPills = SportsDayRow14515.pills(now: satNow, calendar: cal)
        XCTAssertEqual(satPills.map(\.shortLabel), ["Yesterday", "Today", "Tomorrow"])
        XCTAssertEqual(satPills.map(\.dayISO), ["2026-12-04", "2026-12-05", "2026-12-06"])

        // Sun Dec 6, 2026 12:00 PM PST -> Yesterday, Today, Tomorrow .. next Sun (+7d, inside server [t-2, t+8])
        let sunNow = try isoDate("2026-12-06T20:00:00Z")
        let sunPills = SportsDayRow14515.pills(now: sunNow, calendar: cal)
        XCTAssertEqual(sunPills.count, 9)
        XCTAssertEqual(sunPills.first?.shortLabel, "Yesterday")
        XCTAssertEqual(sunPills[1].shortLabel, "Today")
        XCTAssertEqual(sunPills[2].shortLabel, "Tomorrow")
        XCTAssertEqual(sunPills.last?.shortLabel, "Sun")
    }

    func testSportsDayFeedOnlyRequestedOnDemandAndCached() async throws {
        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let pills = SportsDayRow14515.pills(now: thuNow, calendar: cal)
        let yesterday = try XCTUnwrap(pills.first(where: { $0.kind == .past }))
        let today = try XCTUnwrap(pills.first(where: \.isToday))
        let sunday = try XCTUnwrap(pills.last)

        let mainFeed = try gameNightFeedResponse()
        let yesterdayResp = SportsDayFeedResponse(day: yesterday.dayISO, dayKind: "past", timezone: "America/Los_Angeles", items: try sampleYesterdayFinals())
        let sundayResp = SportsDayFeedResponse(day: sunday.dayISO, dayKind: "future", timezone: "America/Los_Angeles", items: try sampleSundayGames())

        let provider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayResponses: [yesterday.dayISO: yesterdayResp, sunday.dayISO: sundayResp]
        )
        let vm = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)

        // Initial Today load MUST NOT call /api/feed/sports-day.
        await vm.startLoad()
        XCTAssertTrue(provider.dayCalls.isEmpty)

        // Tapping Today also triggers zero calls.
        await vm.loadSportsDayIfNeeded(today, calendar: cal)
        XCTAssertTrue(provider.dayCalls.isEmpty)

        // Tapping Yesterday requests once, then hits cache on repeat.
        await vm.loadSportsDayIfNeeded(yesterday, calendar: cal)
        await vm.loadSportsDayIfNeeded(yesterday, calendar: cal)
        XCTAssertEqual(provider.dayCalls.count, 1)
        XCTAssertEqual(provider.dayCalls.first?.day, yesterday.dayISO)
        XCTAssertEqual(provider.dayCalls.first?.timezone, "America/Los_Angeles")

        // Explicit force refresh re-requests.
        await vm.loadSportsDayIfNeeded(yesterday, calendar: cal, force: true)
        XCTAssertEqual(provider.dayCalls.count, 2)

        // Sunday loads on demand.
        await vm.loadSportsDayIfNeeded(sunday, calendar: cal)
        XCTAssertEqual(provider.dayCalls.count, 3)
        XCTAssertEqual(provider.dayCalls.last?.day, sunday.dayISO)
    }

    func testNoDayRepeatsOrDropsServerEventsAndGroupsBiggestFirst() throws {
        // Bidirectional set + count guard for Yesterday (including duplicate input item from noisy cache)
        // and Sunday: NBA score 95 precedes 82, NFL score 97 precedes 88.
        let yesterdayServer = try sampleYesterdayFinals()
        let filteredYesterday = SportsDayRow14515.filteredDayItems(yesterdayServer + [yesterdayServer[0]], categoryID: "all")
        let yesterdayGroups = SportsDayRow14515.leagueGroups(items: filteredYesterday)
        let renderedYesterdayIDs = yesterdayGroups.flatMap(\.items).map(\.id)
        let expectedYesterdayIDs = yesterdayServer.map(\.id)
        XCTAssertEqual(Set(renderedYesterdayIDs), Set(expectedYesterdayIDs))
        XCTAssertEqual(renderedYesterdayIDs.count, expectedYesterdayIDs.count)
        XCTAssertEqual(yesterdayGroups.map(\.leagueKey), ["basketball_nba", "icehockey_nhl"])
        XCTAssertEqual(yesterdayGroups.first?.items.compactMap { $0.event?.id }, [2002, 2001])

        let sundayServer = try sampleSundayGames()
        let filteredSunday = SportsDayRow14515.filteredDayItems(sundayServer, categoryID: "all")
        let sundayGroups = SportsDayRow14515.leagueGroups(items: filteredSunday)
        let renderedSundayIDs = sundayGroups.flatMap(\.items).map(\.id)
        let expectedSundayIDs = sundayServer.map(\.id)
        XCTAssertEqual(Set(renderedSundayIDs), Set(expectedSundayIDs))
        XCTAssertEqual(renderedSundayIDs.count, expectedSundayIDs.count)
        XCTAssertEqual(sundayGroups.map(\.leagueKey), ["americanfootball_nfl", "soccer_epl"])
        XCTAssertEqual(sundayGroups.first?.items.compactMap { $0.event?.id }, [3002, 3001])
    }

    func testClosingLineWordingAndResponseDecoding() throws {
        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let pills = SportsDayRow14515.pills(now: thuNow, calendar: cal)

        let yesterday = try XCTUnwrap(pills.first(where: { $0.kind == .past }))
        let today = try XCTUnwrap(pills.first(where: \.isToday))
        let sunday = try XCTUnwrap(pills.last)

        XCTAssertEqual(SportsDayRow14515.closingLine(for: yesterday, count: 18), "That's all for Yesterday · 18 finals")
        XCTAssertEqual(SportsDayRow14515.closingLine(for: yesterday, count: 1), "That's all for Yesterday · 1 final")
        XCTAssertEqual(SportsDayRow14515.closingLine(for: today, count: 6), "That's all for Today · 6 games")
        XCTAssertEqual(SportsDayRow14515.closingLine(for: sunday, count: 24), "That's all for Sunday · 24 games")
        XCTAssertEqual(SportsDayRow14515.closingLine(for: sunday, count: 1), "That's all for Sunday · 1 game")
        XCTAssertNil(SportsDayRow14515.closingLine(for: sunday, count: 300, truncated: true))
        XCTAssertEqual(SportsDayRow14515.searchRowTitle, "Search any team or game")

        let json = """
        {
          "day": "2026-12-02",
          "day_kind": "past",
          "timezone": "America/Los_Angeles",
          "window_start_utc": "2026-12-02T08:00:00+00:00",
          "window_end_utc": "2026-12-03T08:00:00+00:00",
          "total": 1,
          "candidate_count": 342,
          "truncated": true,
          "items": [
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 2001,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "status": "completed",
                "away_team": "Nuggets",
                "home_team": "Clippers"
              }
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let decoded = try dec.decode(SportsDayFeedResponse.self, from: Data(json.utf8))
        XCTAssertEqual(decoded.day, "2026-12-02")
        XCTAssertEqual(decoded.dayKind, "past")
        XCTAssertEqual(decoded.timezone, "America/Los_Angeles")
        XCTAssertEqual(decoded.total, 1)
        XCTAssertEqual(decoded.candidateCount, 342)
        XCTAssertTrue(decoded.truncated)
        XCTAssertEqual(decoded.items.compactMap { $0.event?.id }, [2001])
    }

    func testGameNightTodayOmitsBottomFuturesShelfAndYesterdayRendersFinals() throws {
        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let pills = SportsDayRow14515.pills(now: thuNow, calendar: cal)
        let yesterday = try XCTUnwrap(pills.first(where: { $0.kind == .past }))
        let mainFeed = try gameNightFeedResponse()
        let yesterdayResp = SportsDayFeedResponse(day: yesterday.dayISO, dayKind: "past", timezone: "America/Los_Angeles", items: try sampleYesterdayFinals())

        let provider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayResponses: [yesterday.dayISO: yesterdayResp]
        )

        // Today on a game night: day row shown, games shown, NO bottom "Futures" shelf.
        let vmToday = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)
        let todayView = FeedView(
            viewModel: vmToday,
            dayRowNowOverride: thuNow,
            dayRowCalendarOverride: cal
        )
        let todayNav = NavigationCoordinator()
        let todayImage = try snapshotFeedView(todayView, nav: todayNav, scheme: .light, typeSize: .large, height: 844)
        let todayText = try recognizeText(in: todayImage)
        XCTAssertTrue(todayText.contains("Yesterday"), "Expected day row pill 'Yesterday' in: \(todayText)")
        XCTAssertTrue(todayText.contains("Today"), "Expected day row pill 'Today' in: \(todayText)")
        XCTAssertTrue(todayText.contains("Live Now"), "Expected Live Now section in: \(todayText)")
        XCTAssertFalse(todayText.contains("Super Bowl LX Winner"), "Game night must not render bottom Futures shelf in Today view: \(todayText)")

        // Yesterday: renders finals and closing line.
        let vmYest = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)
        let yestView = FeedView(
            viewModel: vmYest,
            initialSelectedDayID: yesterday.dayISO,
            dayRowNowOverride: thuNow,
            dayRowCalendarOverride: cal
        )
        let yestNav = NavigationCoordinator()
        let yestImage = try snapshotFeedView(yestView, nav: yestNav, scheme: .light, typeSize: .large, height: 1240)
        let yestText = try recognizeText(in: yestImage)
        XCTAssertTrue(yestText.contains("Finals"), "Expected Finals header in Yesterday view: \(yestText)")
        XCTAssertTrue(yestText.contains("Knicks"), "Expected completed NBA game in Yesterday view: \(yestText)")
        XCTAssertTrue(yestText.contains("That's all for Yesterday"), "Expected closing line in Yesterday view: \(yestText)")
        XCTAssertTrue(yestText.contains("Search any team or game"), "Expected Search row in Yesterday view: \(yestText)")
        XCTAssertFalse(yestText.contains("Live Now"), "Yesterday view must never render Today's Live Now band: \(yestText)")

        // Truncated day: never prints "That's all", while preserving Search row and games.
        let sunday = try XCTUnwrap(pills.last)
        let truncatedResp = SportsDayFeedResponse(
            day: sunday.dayISO,
            dayKind: "future",
            timezone: "America/Los_Angeles",
            total: 3,
            candidateCount: 342,
            truncated: true,
            items: try sampleSundayGames()
        )
        let truncProvider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayResponses: [sunday.dayISO: truncatedResp]
        )
        let vmTrunc = FeedViewModel(client: truncProvider, clock: { thuNow }, autoRefreshEnabled: false)
        let truncView = FeedView(
            viewModel: vmTrunc,
            initialSelectedDayID: sunday.dayISO,
            dayRowNowOverride: thuNow,
            dayRowCalendarOverride: cal
        )
        let truncImage = try snapshotFeedView(truncView, nav: NavigationCoordinator(), scheme: .light, typeSize: .large, height: 1240)
        let truncText = try recognizeText(in: truncImage)
        XCTAssertTrue(truncText.contains("Search any team or game"), "Expected Search row on truncated day: \(truncText)")
        XCTAssertFalse(truncText.contains("That's all"), "Truncated day must NOT print \"That's all\": \(truncText)")
    }

    func testFailedDayLoadShowsReaderFriendlyMessageWithoutRawError() throws {
        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let yesterday = try XCTUnwrap(SportsDayRow14515.pills(now: thuNow, calendar: cal).first(where: { $0.kind == .past }))
        let mainFeed = try gameNightFeedResponse()
        let rawErr = NSError(
            domain: "URLError",
            code: 404,
            userInfo: [NSLocalizedDescriptionKey: "HTTP 404 from internal upstream debug"]
        )
        let provider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayErrors: [yesterday.dayISO: rawErr]
        )
        let vm = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)
        let view = FeedView(
            viewModel: vm,
            initialSelectedDayID: yesterday.dayISO,
            dayRowNowOverride: thuNow,
            dayRowCalendarOverride: cal
        )
        let img = try snapshotFeedView(view, nav: NavigationCoordinator(), scheme: .light, typeSize: .large, height: 640)
        let text = try recognizeText(in: img)
        XCTAssertTrue(text.contains("Couldn't load games"), "Expected plain error message: \(text)")
        XCTAssertTrue(text.contains("Retry"), "Expected Retry button: \(text)")
        XCTAssertFalse(text.contains("HTTP 404"), "Raw developer error leaked into reader UI: \(text)")
    }

    func testViewDidStopMidDayLoadClearsLoadingAndAllowsRetryOnReturn() async throws {
        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let yesterday = try XCTUnwrap(SportsDayRow14515.pills(now: thuNow, calendar: cal).first(where: { $0.kind == .past }))
        let mainFeed = try gameNightFeedResponse()
        let yestResp = SportsDayFeedResponse(
            day: yesterday.dayISO,
            dayKind: "past",
            timezone: "America/Los_Angeles",
            items: try sampleYesterdayFinals()
        )

        actor FirstAttemptGate {
            private var startedWaiter: CheckedContinuation<Void, Never>?
            private var releaseWaiter: CheckedContinuation<Void, Never>?
            private var didStart = false

            func waitUntilFirstAttemptStarts() async {
                if didStart { return }
                await withCheckedContinuation { cont in
                    startedWaiter = cont
                }
            }

            func pauseFirstAttempt() async {
                didStart = true
                startedWaiter?.resume()
                startedWaiter = nil
                await withCheckedContinuation { cont in
                    releaseWaiter = cont
                }
            }

            func releaseFirstAttempt() {
                releaseWaiter?.resume()
                releaseWaiter = nil
            }
        }

        let gate = FirstAttemptGate()
        let provider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayResponses: [yesterday.dayISO: yestResp],
            beforeDayReturn: { attempt in
                if attempt == 1 {
                    await gate.pauseFirstAttempt()
                }
            }
        )
        let vm = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)

        let firstTask = Task { @MainActor in
            await vm.loadSportsDayIfNeeded(yesterday, calendar: cal)
        }
        await gate.waitUntilFirstAttemptStarts()
        if case .loading = vm.dayFeedStates[yesterday.dayISO] {
            // Expected while request is in flight.
        } else {
            XCTFail("Expected .loading state while day request is in flight")
        }

        vm.viewDidStop()
        XCTAssertNil(vm.dayFeedStates[yesterday.dayISO], "viewDidStop must clear interrupted .loading state so return re-fetches")

        await gate.releaseFirstAttempt()
        await firstTask.value

        vm.viewDidStart()
        await vm.loadSportsDayIfNeeded(yesterday, calendar: cal)

        XCTAssertEqual(provider.dayCalls.count, 2, "Returning after viewDidStop must trigger a second fetch")
        if case .loaded(let loaded) = vm.dayFeedStates[yesterday.dayISO] {
            XCTAssertEqual(loaded.items.count, yestResp.items.count)
        } else {
            XCTFail("Expected second load after viewDidStop to end in .loaded")
        }
    }

    func testRenders14515BuildPicturesWhenRequested() throws {
        guard let outDir = ProcessInfo.processInfo.environment["RENDER_14515_BUILD_DIR"], !outDir.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let cal = ptCalendar()
        let thuNow = try isoDate("2026-12-04T02:00:00Z")
        let pills = SportsDayRow14515.pills(now: thuNow, calendar: cal)
        let yesterday = try XCTUnwrap(pills.first(where: { $0.kind == .past }))
        let today = try XCTUnwrap(pills.first(where: \.isToday))
        let sunday = try XCTUnwrap(pills.last)

        let mainFeed = try gameNightFeedResponse()
        let yestResp = SportsDayFeedResponse(day: yesterday.dayISO, dayKind: "past", timezone: "America/Los_Angeles", items: try sampleYesterdayFinals())
        let sunResp = SportsDayFeedResponse(day: sunday.dayISO, dayKind: "future", timezone: "America/Los_Angeles", items: try sampleSundayGames())

        let provider = FakeSportsDayProvider14515(
            mainResponse: mainFeed,
            dayResponses: [yesterday.dayISO: yestResp, sunday.dayISO: sunResp]
        )

        let specs: [(name: String, dayID: String, scheme: ColorScheme, typeSize: DynamicTypeSize, height: CGFloat)] = [
            ("14515-today-light-390.png", today.dayISO, .light, .large, 1020),
            ("14515-today-dark-390.png", today.dayISO, .dark, .large, 1020),
            ("14515-yesterday-light-390.png", yesterday.dayISO, .light, .large, 1240),
            ("14515-yesterday-dark-390.png", yesterday.dayISO, .dark, .large, 1240),
            ("14515-sunday-light-390.png", sunday.dayISO, .light, .large, 1240),
            ("14515-sunday-dark-390.png", sunday.dayISO, .dark, .large, 1240),
            ("14515-end-of-day-light-390.png", yesterday.dayISO, .light, .xxxLarge, 1460),
            ("14515-end-of-day-dark-390.png", sunday.dayISO, .dark, .xxxLarge, 1460),
        ]

        for spec in specs {
            let vm = FeedViewModel(client: provider, clock: { thuNow }, autoRefreshEnabled: false)
            let defaults = UserDefaults(suiteName: "test.14515.\(UUID().uuidString)")!
            let view = FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: [:],
                initialSelectedDayID: spec.dayID,
                dayRowNowOverride: thuNow,
                dayRowCalendarOverride: cal
            )
            let img = try snapshotFeedView(view, nav: NavigationCoordinator(), scheme: spec.scheme, typeSize: spec.typeSize, height: spec.height)
            try XCTUnwrap(img.pngData()).write(to: dir.appendingPathComponent(spec.name))
        }
    }

    // MARK: - Hosting & OCR

    private func snapshotFeedView(
        _ view: FeedView,
        nav: NavigationCoordinator,
        scheme: ColorScheme,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        let wrapped = view
            .environmentObject(nav)
            .environmentObject(PinManager())
            .environment(\.colorScheme, scheme)
        let host = hostForMeasurement(wrapped, at: typeSize)
        host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<12 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        let handler = VNImageRequestHandler(cgImage: cg)
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " | ")
    }
}
#endif
