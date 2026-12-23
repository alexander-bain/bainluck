import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: a game page whose chance is old, the Sports tab with the small hockey
/// leagues, and a next-team market with a second market for the same player. All made up.
@MainActor
final class SweepPicKOldChanceTests: XCTestCase {
    private let gameNow = ISO8601DateFormatter().date(from: "2026-12-23T18:00:00Z")!

    private struct Page: EventDetailProviding {
        let detail: EventDetail
        let history: EventHistoryResponse
        var markets = ""

        func fetchEvent(id: Int) async throws -> EventDetail { detail }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
            try SweepPicKOldChanceTests.read(
                RelatedFuturesResponse.self,
                #"{"event_id":\#(eventId),"home_team":"\#(detail.homeTeam)","away_team":"\#(detail.awayTeam)","markets":[]}"#)
        }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
            try SweepPicKOldChanceTests.read(TeamProgressionResponse.self, #"{"event_id":\#(eventId),"home":null,"away":null}"#)
        }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            try SweepPicKOldChanceTests.read(
                GameMarketsResponse.self,
                #"{"event_id":\#(eventId),"player_props":[],"period_markets":[],"other":[\#(markets)]}"#)
        }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
            LineMovementResponse(
                eventId: eventId, movements: [], explanation: nil, disagreementExplanation: nil,
                disagreementData: nil, context: nil, cached: nil, createdAt: nil)
        }
    }

    nonisolated static func read<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    private func words(_ shot: SweepShot1223) -> String {
        DailyGameAXTreeCall227.text(in: shot.host)
    }

    // MARK: - A game in two days (#9470)

    private func drawGame(
        lastRead: String, name: String, schemes: [ColorScheme], sport: String = "basketball_nba",
        odds: String = #"{"home_probability": 0.52, "away_probability": 0.48, "home_rendered_percent": 52, "away_rendered_percent": 48}"#,
        markets: String = ""
    ) async throws -> String {
        let event = try Self.read(EventDetail.self, """
        {"id": 94701, "sport": "\(sport)", "home_team": "Harbor Lanterns", "away_team": "Ridge Foxes",
         "commence_time": "2026-12-25T20:00:00Z", "status": "scheduled",
         "home_team_data": {"primary_color": "#1F4E9E", "secondary_color": "#F2C14E", "record": "18-9", "abbreviation": "HAR"},
         "away_team_data": {"primary_color": "#B5541C", "secondary_color": "#2F2F2F", "record": "15-12", "abbreviation": "RDG"},
         "current_odds": \(odds),
         "hero_probability": 0.52, "hero_probability_away": 0.48, "hero_probability_source": "blend",
         "hero_probability_observed_at": "\(lastRead)"}
        """)
        let history = try Self.read(EventHistoryResponse.self, """
        {"event_id": 94701, "home_team": "Harbor Lanterns", "away_team": "Ridge Foxes", "history": [
          {"timestamp": "2026-10-02T18:00:00Z", "home_probability": 0.49, "away_probability": 0.51, "source": "aggregate"},
          {"timestamp": "2026-10-03T18:00:00Z", "home_probability": 0.55, "away_probability": 0.45, "source": "aggregate"},
          {"timestamp": "\(lastRead)", "home_probability": 0.52, "away_probability": 0.48, "source": "aggregate"}]}
        """)
        var seen = ""
        for scheme in schemes {
            let model = EventDetailViewModel(
                eventId: event.id, client: Page(detail: event, history: history, markets: markets), displayAsOf: gameNow)
            await model.load()
            model.stopRefresh()
            let page = NavigationStack { EventDetailView(eventId: event.id, viewModel: model, displayAsOf: gameNow) }
            let shot = SweepShot1223(page, height: 560, scheme: scheme, loops: 6)
            await shot.wait(1.2)
            try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
            seen = words(shot)
            shot.close()
        }
        return seen
    }

    func testAGameInTwoDays() async throws {
        let old = try await drawGame(lastRead: "2026-10-04T18:00:00Z", name: "game-page-chance-80-days-old", schemes: [.dark, .light])
        let fresh = try await drawGame(lastRead: "2026-12-23T15:00:00Z", name: "game-page-chance-3-hours-old", schemes: [.light])
        // The three chances come from the game's own win market, read minutes ago; only the event's number is old.
        let legs = [("Harbor Lanterns", 0.47), ("Draw", 0.28), ("Ridge Foxes", 0.25)].map { name, chance in
            """
            {"_market_id": 7, "market_name": "Match Winner", "outcome_name": "\(name)", "probability": \(chance),
             "source": "kalshi", "observed_at": "2026-12-23T17:56:00Z"}
            """
        }.joined(separator: ",")
        let soccer = try await drawGame(
            lastRead: "2026-10-04T18:00:00Z", name: "game-page-soccer-win-market", schemes: [.light], sport: "soccer_epl",
            odds: #"{"home_probability": 0.52, "away_probability": 0.48}"#, markets: legs)
        try SweepShot1223.saveText([
            "soccer, chances from a win market read 4 minutes ago: the page draws the draw at 28%: \(soccer.contains("28") ? "yes" : "no"), and shows an age: \(soccer.contains("d ago") ? "yes" : "no")",
            "last read 80 days ago: the page says \"80d ago\": \(old.contains("80d ago") ? "yes" : "no")",
            "last read 3 hours ago: the page shows an age: \(fresh.contains("h ago") || fresh.contains("d ago") ? "yes" : "no")",
        ], "game-page-ages")
    }

    // MARK: - The Sports tab with four live hockey leagues (#14727)

    private nonisolated final class Games: SportsFeedProviding, @unchecked Sendable {
        private let feed: FeedResponse
        init(feed: FeedResponse) { self.feed = feed }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse { feed }
        nonisolated func fetchSportsEventBackfill(limit _: Int) async throws -> FeedResponse {
            try JSONDecoder().decode(
                FeedResponse.self,
                from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8))
        }
        nonisolated func fetchSportsGroupedFeed(limit _: Int) async throws -> GroupedFeedResponse {
            try JSONDecoder().decode(
                GroupedFeedResponse.self, from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8))
        }
    }

    private func liveGame(
        _ id: Int, _ sport: String, _ league: String, _ away: (String, String, String), _ home: (String, String, String)
    ) -> String {
        """
        {"type": "event", "score": 82, "data": {
          "id": \(id), "sport": "\(sport)", "sport_name": "\(league)", "status": "live",
          "away_team": "\(away.0)", "home_team": "\(home.0)", "commence_time": "2026-12-03T21:00:00Z",
          "ended_at": null, "start_is_tbd": false, "away_score": null, "home_score": null,
          "away_team_data": {"team_id": \(id * 10 + 1), "abbreviation": "\(away.1)", "primary_color": "\(away.2)"},
          "home_team_data": {"team_id": \(id * 10 + 2), "abbreviation": "\(home.1)", "primary_color": "\(home.2)"},
          "current_odds": {"away_probability": 0.44, "home_probability": 0.56},
          "opening_odds": {"away_probability": 0.48, "home_probability": 0.52}}}
        """
    }

    func testTheSportsTabWithFourLiveHockeyLeagues() async throws {
        try await drawSportsTab([
            liveGame(901, "icehockey_nhl", "NHL", ("Lanterns", "LAN", "#006847"), ("Foxes", "FOX", "#FFB81C")),
            liveGame(902, "icehockey_ahl", "AHL", ("Kettles", "KET", "#0038A8"), ("Pinecones", "PIN", "#CE1126")),
            liveGame(903, "icehockey_liiga", "Liiga", ("Magpies", "MAG", "#003087"), ("Birches", "BIR", "#0051BA")),
            liveGame(904, "icehockey_mestis", "Mestis", ("Otters", "OTT", "#041E42"), ("Herons", "HER", "#154734")),
        ], "sports-tab-four-live-hockey-leagues")
    }

    func testTheSportsTabWithOnlyAnAHLGameLive() async throws {
        try await drawSportsTab([
            liveGame(902, "icehockey_ahl", "AHL", ("Kettles", "KET", "#0038A8"), ("Pinecones", "PIN", "#CE1126")),
        ], "sports-tab-only-an-ahl-game-live")
    }

    private func drawSportsTab(_ games: [String], _ name: String) async throws {
        let at = ISO8601DateFormatter().date(from: "2026-12-03T22:00:00Z")!
        let feed = try Self.read(
            FeedResponse.self,
            #"{"items":[\#(games.joined(separator: ","))],"total":\#(games.count),"limit":50,"offset":0,"has_more":false}"#)
        let suite = "SweepPicK.sports"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }
        let model = FeedViewModel(client: Games(feed: feed), telemetry: nil, clock: { at }, autoRefreshEnabled: false)
        await model.startLoad()
        let tab = FeedView(viewModel: model, leagueExpansionDefaults: defaults, sportAffinitiesOverride: ["hockey": 1.0])
            .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
        let shot = SweepShot1223(tab, height: 900, loops: 8)
        await shot.wait(1)
        try shot.save(name)
        try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken")
        shot.close()
    }

    // MARK: - A next-team market with a second one for the same player (#15292)

    private nonisolated final class Market: FuturesDetailProviding, @unchecked Sendable {
        let detail: FuturesMarketDetail
        init(_ detail: FuturesMarketDetail) { self.detail = detail }
        nonisolated func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { detail }
    }

    private final class Quiet: LiveStreamHandle, @unchecked Sendable {
        var isClosed = false
        func on(_ event: String, _ callback: @escaping @MainActor (String) -> Void) {}
        func close() { isClosed = true }
    }

    func testANextTeamMarketWithASecondOne() async throws {
        let detail = try Self.read(FuturesMarketDetail.self, """
        {"id": 888001, "name": "Jo Fairwater's Next Team", "market_type": "field", "status": "open", "source": "kalshi",
         "outcome_count": 3, "outcomes": [
           {"id": 1, "name": "Harbor Lanterns", "probability": 0.55},
           {"id": 2, "name": "Ridge Foxes", "probability": 0.27},
           {"id": 3, "name": "Lakeside Comets", "probability": 0.18}],
         "related_board": {"id": 888002, "closes": "2027-07-31T00:00:00+00:00"}}
        """)
        let timeline = try Self.read(ProbabilityTimelineResponse.self, """
        {"market_id": 888001, "market_name": "Jo Fairwater's Next Team", "hours": 168, "top": 0, "bucket_seconds": 3600,
         "timeline": [], "outcomes": []}
        """)
        let model = FuturesDetailViewModel(marketId: 888001, client: Market(detail), makeStreamHandle: { _ in Quiet() })
        await model.load()
        let page = NavigationStack {
            FuturesDetailView(marketId: 888001, viewModelForTest: model, preloadedTimelineForTest: timeline)
        }
        let shot = SweepShot1223(page, height: 1000, loops: 6)
        await shot.wait(1.2)
        try shot.save("next-team-market-page")
        let text = words(shot)
        try SweepShot1223.saveText([
            "the page draws its three teams: \(text.contains("Lakeside Comets") ? "yes" : "no")",
            "the page has the line \"Related: a second board for this player\": \(text.contains("Related: a second board") ? "yes" : "no")",
        ], "next-team-market-page-line")
        model.setVisible(false)
        shot.close()
    }
}
