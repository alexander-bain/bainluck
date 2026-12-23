import Foundation
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// Decision 815: A (`#15829`) — a scheduled game in a league where we project a
/// final score (`americanfootball_*`, `basketball_*`, `soccer_*`) keeps the
/// `Proj.` column with a dash (`—`) on game cards before spread & total arrive,
/// and shows `"No projected final yet. It arrives when a spread and total are
/// posted, usually the day before."` on the game's page. Non-projected sports
/// and live/finished games stay untouched.
@MainActor
final class ProjectedFinalPendingDash815ATests: XCTestCase {

    private let fixedNow = ISO8601DateFormatter().date(from: "2026-11-14T15:00:00Z")!

    private nonisolated struct StaticSportsProvider815A: SportsFeedProviding, @unchecked Sendable {
        let main: FeedResponse
        let backfill: FeedResponse
        let grouped: GroupedFeedResponse

        nonisolated func fetchSportsFeed() async throws -> FeedResponse { main }
        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse { backfill }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse { grouped }
    }

    private struct StubEventDetailProvider815A: EventDetailProviding {
        let detail: EventDetail
        let history: EventHistoryResponse

        func fetchEvent(id: Int) async throws -> EventDetail { detail }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse { history }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse {
            try decodeSnake(#"{"event_id":\#(detail.id),"markets":[]}"#)
        }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse {
            try JSONDecoder().decode(TeamProgressionResponse.self, from: Data(#"{"home":null,"away":null}"#.utf8))
        }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
            try decodeSnake(#"{"event_id":\#(detail.id),"player_props":[],"period_markets":[],"other_markets":[]}"#)
        }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse {
            LineMovementResponse(
                eventId: eventId,
                movements: [],
                explanation: nil,
                disagreementExplanation: nil,
                disagreementData: nil,
                context: nil,
                cached: nil,
                createdAt: nil
            )
        }

        private func decodeSnake<T: Decodable>(_ json: String) throws -> T {
            let decoder = JSONDecoder()
            decoder.keyDecodingStrategy = .convertFromSnakeCase
            return try decoder.decode(T.self, from: Data(json.utf8))
        }
    }

    private final class TraitContainer815A: UIViewController {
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

    private func decodeSnake<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    private func projectedGameJSON(
        id: Int = 9815001,
        sport: String = "basketball_nba",
        sportName: String = "NBA",
        awayTeam: String = "Northport Foxes",
        homeTeam: String = "Harbor Seals",
        awayAbbrev: String = "NPF",
        homeAbbrev: String = "HBS",
        commenceTime: String = "2026-11-15T19:00:00Z",
        status: String = "scheduled",
        awayScore: Int? = nil,
        homeScore: Int? = nil,
        projectedAwayScore: Double? = nil,
        projectedHomeScore: Double? = nil,
        awayProb: Double = 0.42,
        homeProb: Double = 0.58,
        drawProb: Double? = nil,
        winProbabilitySourcesJSON: String? = nil
    ) -> String {
        let scoreFields: String = {
            var parts: [String] = []
            if let awayScore { parts.append(#""away_score": \#(awayScore)"#) }
            if let homeScore { parts.append(#""home_score": \#(homeScore)"#) }
            return parts.isEmpty ? "" : ", " + parts.joined(separator: ", ")
        }()
        let projFields: String = {
            var parts: [String] = []
            if let projectedAwayScore { parts.append(#""projected_away_score": \#(projectedAwayScore)"#) }
            if let projectedHomeScore { parts.append(#""projected_home_score": \#(projectedHomeScore)"#) }
            return parts.isEmpty ? "" : ", " + parts.joined(separator: ", ")
        }()
        let drawField = drawProb.map { #", "draw_probability": \#($0)"# } ?? ""
        let sourcesField = winProbabilitySourcesJSON.map { #", "win_probability_sources": \#($0)"# } ?? ""
        return """
        {
          "id": \(id),
          "sport": "\(sport)",
          "sport_name": "\(sportName)",
          "away_team": "\(awayTeam)",
          "home_team": "\(homeTeam)",
          "commence_time": "\(commenceTime)",
          "status": "\(status)"\(scoreFields),
          "away_team_data": {"team_id": 8151, "slug": "northport-foxes", "abbreviation": "\(awayAbbrev)", "primary_color": "#1D428A"},
          "home_team_data": {"team_id": 8152, "slug": "harbor-seals", "abbreviation": "\(homeAbbrev)", "primary_color": "#007A33"},
          "current_odds": {
            "away_probability": \(awayProb),
            "home_probability": \(homeProb)\(drawField)\(projFields),
            "updated_at": "2026-11-14T14:55:00Z"
          },
          "opening_odds": {
            "away_probability": \(awayProb),
            "home_probability": \(homeProb)\(drawField)
          },
          "hero_probability": \(homeProb),
          "hero_probability_away": \(awayProb),
          "hero_probability_source": "kalshi"\(sourcesField)
        }
        """
    }

    // MARK: - 1. Sport Classification & Game Card Dash Behaviour

    func testScheduledCardKeepsProjColumnWithDashOnlyForProjectedLeagues() throws {
        // Football, basketball, soccer -> project once lines arrive; dash before kickoff while missing.
        for (sport, name, sourcesJSON) in [
            ("basketball_nba", "NBA", nil as String?),
            ("americanfootball_nfl", "NFL", nil as String?),
            ("soccer_epl", "Premier League", #"{"betting":{"value":0.58,"display_name":"Sportsbooks"}}"#),
        ] {
            XCTAssertTrue(ScheduledCardProjectedFinal12616.sportSupportsProjectedFinal(sport), sport)
            let pendingEvent = try decodeSnake(
                FeedEventData.self,
                projectedGameJSON(
                    sport: sport,
                    sportName: name,
                    commenceTime: "2026-11-15T19:00:00Z",
                    winProbabilitySourcesJSON: sourcesJSON
                )
            )
            let pendingModel = DiscoverSingleGameCard190C.build(
                event: pendingEvent,
                prematch: nil,
                now: fixedNow
            )
            XCTAssertEqual(pendingModel.headers.pregame, "Proj.", sport)
            XCTAssertEqual(pendingModel.headers.primary, "Chance", sport)
            XCTAssertEqual(
                pendingModel.rows.first(where: { $0.kind == .away })?.pregameText,
                absentProbabilityMarker,
                sport
            )
            XCTAssertEqual(
                pendingModel.rows.first(where: { $0.kind == .home })?.pregameText,
                absentProbabilityMarker,
                sport
            )

            let postedEvent = try decodeSnake(
                FeedEventData.self,
                projectedGameJSON(
                    sport: sport,
                    sportName: name,
                    commenceTime: "2026-11-15T19:00:00Z",
                    projectedAwayScore: sport.hasPrefix("soccer_") ? 1.1 : 108.0,
                    projectedHomeScore: sport.hasPrefix("soccer_") ? 1.9 : 114.0
                )
            )
            let postedModel = DiscoverSingleGameCard190C.build(
                event: postedEvent,
                prematch: nil,
                now: fixedNow
            )
            XCTAssertEqual(postedModel.headers.pregame, "Proj.", sport)
            XCTAssertNotEqual(
                postedModel.rows.first(where: { $0.kind == .away })?.pregameText,
                absentProbabilityMarker,
                sport
            )
        }

        // Sports that never project a final -> no Proj. column and no dash.
        for (sport, name) in [
            ("tennis_atp_french_open", "ATP"),
            ("mma_mixed_martial_arts", "UFC"),
            ("boxing_boxing", "Boxing"),
            ("golf_pga", "PGA"),
            ("baseball_mlb", "MLB"),
            ("icehockey_nhl", "NHL"),
        ] {
            XCTAssertFalse(ScheduledCardProjectedFinal12616.sportSupportsProjectedFinal(sport), sport)
            let ev = try decodeSnake(
                FeedEventData.self,
                projectedGameJSON(sport: sport, sportName: name, commenceTime: "2026-11-15T19:00:00Z")
            )
            let model = DiscoverSingleGameCard190C.build(event: ev, prematch: nil, now: fixedNow)
            XCTAssertNil(model.headers.pregame, "\(sport) must not draw a Proj. column")
            XCTAssertNil(model.rows.first(where: { $0.kind == .away })?.pregameText, sport)
            XCTAssertNil(model.rows.first(where: { $0.kind == .home })?.pregameText, sport)
        }

        // Live and finished NBA games without projections stay untouched (no scheduled Proj. dash).
        let liveNBA = try decodeSnake(
            FeedEventData.self,
            projectedGameJSON(
                commenceTime: "2026-11-14T13:30:00Z",
                status: "live",
                awayScore: 48,
                homeScore: 53
            )
        )
        let liveModel = DiscoverSingleGameCard190C.build(event: liveNBA, prematch: nil, now: fixedNow)
        XCTAssertNil(liveModel.headers.pregame)

        let finishedNBA = try decodeSnake(
            FeedEventData.self,
            projectedGameJSON(
                commenceTime: "2026-11-13T19:00:00Z",
                status: "completed",
                awayScore: 101,
                homeScore: 109
            )
        )
        let finishedModel = DiscoverSingleGameCard190C.build(event: finishedNBA, prematch: nil, now: fixedNow)
        XCTAssertNil(finishedModel.headers.pregame)
    }

    /// Call 386 rule 4 — pins all five made-up games plus compact VoiceOver labels.
    func testCall386PricingAndSoccerNoticeWithFiveMadeUpGames() throws {
        // 1. Sportsbook-priced non-NBA/NFL game (`betting` or `betting_book_count > 0`) -> dash + full notice.
        let pricedNCAABJSON = projectedGameJSON(
            id: 9815201,
            sport: "basketball_ncaab",
            sportName: "NCAAB",
            commenceTime: "2026-11-15T19:00:00Z",
            winProbabilitySourcesJSON: #"{"betting":{"value":0.58,"display_name":"Sportsbooks"}}"#
        )
        let pricedNCAABFeed = try decodeSnake(FeedEventData.self, pricedNCAABJSON)
        let pricedNCAABDetail = try decodeSnake(EventDetail.self, pricedNCAABJSON)
        let pricedModel = DiscoverSingleGameCard190C.build(event: pricedNCAABFeed, prematch: nil, now: fixedNow)
        XCTAssertEqual(pricedModel.headers.pregame, "Proj.")
        XCTAssertEqual(pricedModel.rows.first(where: { $0.kind == .away })?.pregameText, absentProbabilityMarker)
        XCTAssertEqual(
            EventSportHeadlines12472.resolve(
                event: pricedNCAABDetail, awayFullName: pricedNCAABDetail.awayTeam, homeFullName: pricedNCAABDetail.homeTeam,
                liveStatusText: nil, hasScore: false, numberStreams: false, now: fixedNow
            ).projectedFinalUnavailableNotice,
            "No projected final yet. It arrives when a spread and total are posted, usually the day before."
        )

        let bookCountOnlyJSON = projectedGameJSON(
            id: 9815206,
            sport: "basketball_ncaab",
            sportName: "NCAAB",
            commenceTime: "2026-11-15T19:00:00Z",
            winProbabilitySourcesJSON: #"{"betting_book_count":{"value":6,"display_name":"betting_book_count"}}"#
        )
        let bookCountOnlyFeed = try decodeSnake(FeedEventData.self, bookCountOnlyJSON)
        XCTAssertEqual(
            DiscoverSingleGameCard190C.build(event: bookCountOnlyFeed, prematch: nil, now: fixedNow).headers.pregame,
            "Proj."
        )

        // 2. Prediction market only (`kalshi` / `polymarket`, no sportsbook) -> no column, no sentence.
        let pmOnlyJSON = projectedGameJSON(
            id: 9815202,
            sport: "basketball_ncaab",
            sportName: "NCAAB",
            commenceTime: "2026-11-15T19:00:00Z",
            winProbabilitySourcesJSON: #"{"kalshi":{"value":0.58,"display_name":"Kalshi"},"betting_book_count":{"value":0}}"#
        )
        let pmOnlyFeed = try decodeSnake(FeedEventData.self, pmOnlyJSON)
        let pmOnlyDetail = try decodeSnake(EventDetail.self, pmOnlyJSON)
        let pmOnlyModel = DiscoverSingleGameCard190C.build(event: pmOnlyFeed, prematch: nil, now: fixedNow)
        XCTAssertNil(pmOnlyModel.headers.pregame)
        XCTAssertNil(pmOnlyModel.rows.first(where: { $0.kind == .away })?.pregameText)
        XCTAssertNil(
            EventSportHeadlines12472.resolve(
                event: pmOnlyDetail, awayFullName: pmOnlyDetail.awayTeam, homeFullName: pmOnlyDetail.homeTeam,
                liveStatusText: nil, hasScore: false, numberStreams: false, now: fixedNow
            ).projectedFinalUnavailableNotice
        )

        // 3. `basketball_other` -> no column, no sentence.
        let otherBasketballJSON = projectedGameJSON(
            id: 9815203,
            sport: "basketball_other",
            sportName: "Basketball",
            commenceTime: "2026-11-15T19:00:00Z",
            winProbabilitySourcesJSON: #"{"kalshi":{"value":0.58,"display_name":"Kalshi"}}"#
        )
        let otherBasketFeed = try decodeSnake(FeedEventData.self, otherBasketballJSON)
        let otherBasketDetail = try decodeSnake(EventDetail.self, otherBasketballJSON)
        XCTAssertNil(DiscoverSingleGameCard190C.build(event: otherBasketFeed, prematch: nil, now: fixedNow).headers.pregame)
        XCTAssertNil(
            EventSportHeadlines12472.resolve(
                event: otherBasketDetail, awayFullName: otherBasketDetail.awayTeam, homeFullName: otherBasketDetail.homeTeam,
                liveStatusText: nil, hasScore: false, numberStreams: false, now: fixedNow
            ).projectedFinalUnavailableNotice
        )

        // 4. NBA game with no source yet (`basketball_nba` in SCHEDULED_FULL_MARKET_SPORTS) -> dash + full notice.
        let nbaNoSourceJSON = projectedGameJSON(
            id: 9815204,
            sport: "basketball_nba",
            sportName: "NBA",
            commenceTime: "2026-11-15T19:00:00Z"
        )
        let nbaNoSourceFeed = try decodeSnake(FeedEventData.self, nbaNoSourceJSON)
        let nbaNoSourceDetail = try decodeSnake(EventDetail.self, nbaNoSourceJSON)
        XCTAssertEqual(
            DiscoverSingleGameCard190C.build(event: nbaNoSourceFeed, prematch: nil, now: fixedNow).headers.pregame,
            "Proj."
        )
        XCTAssertEqual(
            EventSportHeadlines12472.resolve(
                event: nbaNoSourceDetail, awayFullName: nbaNoSourceDetail.awayTeam, homeFullName: nbaNoSourceDetail.homeTeam,
                liveStatusText: nil, hasScore: false, numberStreams: false, now: fixedNow
            ).projectedFinalUnavailableNotice,
            "No projected final yet. It arrives when a spread and total are posted, usually the day before."
        )

        // 5. Soccer priced by sportsbook -> dash on card + short sentence on game page (no "usually the day before").
        let pricedSoccerJSON = projectedGameJSON(
            id: 9815205,
            sport: "soccer_epl",
            sportName: "Premier League",
            commenceTime: "2026-11-15T19:00:00Z",
            winProbabilitySourcesJSON: #"{"betting":{"value":0.58,"display_name":"Sportsbooks"}}"#
        )
        let pricedSoccerFeed = try decodeSnake(FeedEventData.self, pricedSoccerJSON)
        let pricedSoccerDetail = try decodeSnake(EventDetail.self, pricedSoccerJSON)
        let pricedSoccerModel = DiscoverSingleGameCard190C.build(event: pricedSoccerFeed, prematch: nil, now: fixedNow)
        XCTAssertEqual(pricedSoccerModel.headers.pregame, "Proj.")
        XCTAssertEqual(pricedSoccerModel.rows.first(where: { $0.kind == .away })?.pregameText, absentProbabilityMarker)
        XCTAssertEqual(
            EventSportHeadlines12472.resolve(
                event: pricedSoccerDetail, awayFullName: pricedSoccerDetail.awayTeam, homeFullName: pricedSoccerDetail.homeTeam,
                liveStatusText: nil, hasScore: false, numberStreams: false, now: fixedNow
            ).projectedFinalUnavailableNotice,
            "No projected final yet. It arrives when a spread and total are posted."
        )

        // Unpriced soccer stays off.
        let unpricedSoccerFeed = try decodeSnake(
            FeedEventData.self,
            projectedGameJSON(id: 9815207, sport: "soccer_epl", sportName: "Premier League", commenceTime: "2026-11-15T19:00:00Z")
        )
        XCTAssertNil(DiscoverSingleGameCard190C.build(event: unpricedSoccerFeed, prematch: nil, now: fixedNow).headers.pregame)

        // Compact card VoiceOver strings:
        // - Both regular and accessibility-arm helpers speak "No projected final yet" for a pending dash
        //   (never "Projected No projected final yet").
        // - At .large, the rendered AX tree carries "No projected final yet"; at .accessibility2, the
        //   scheduled Proj. column is hidden cleanly just like a real projected final.
        let futureCommence = ISO8601DateFormatter().string(from: Date().addingTimeInterval(27 * 3600))
        let liveNBAFutureFeed = try decodeSnake(
            FeedEventData.self,
            projectedGameJSON(id: 9815208, sport: "basketball_nba", sportName: "NBA", commenceTime: futureCommence)
        )
        XCTAssertEqual(
            DiscoverCompactSingleGameCard190CView<EmptyView, EmptyView>.pregameSpokenLabel190C(
                absentProbabilityMarker, isProjColumn: true, isAccessibilityArm: false
            ),
            "No projected final yet"
        )
        XCTAssertEqual(
            DiscoverCompactSingleGameCard190CView<EmptyView, EmptyView>.pregameSpokenLabel190C(
                absentProbabilityMarker, isProjColumn: true, isAccessibilityArm: true
            ),
            "No projected final yet"
        )
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        for dt in [DynamicTypeSize.large, DynamicTypeSize.accessibility2] {
            let compactHost = hostForMeasurement(
                DiscoverCompactSingleGameCard190CView(
                    event: liveNBAFutureFeed,
                    prematch: nil,
                    awayColor: .blue,
                    homeColor: .green,
                    projectionAndSuspendedLines: { EmptyView() },
                    footerRow: { EmptyView() }
                )
                .frame(width: 334),
                at: dt
            )
            let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 350, height: 320))
            window.rootViewController = compactHost
            window.makeKeyAndVisible()
            compactHost.view.frame = CGRect(x: 0, y: 0, width: 350, height: 320)
            compactHost.view.layoutIfNeeded()
            let axJoined = DailyGameAXTreeCall227.strings(in: compactHost.view).joined(separator: " | ")
            window.isHidden = true
            window.rootViewController = nil
            XCTAssertFalse(axJoined.contains("Projected No projected final yet"), "Unexpected 'Projected No projected final yet' at \(dt): \(axJoined)")
            if dt == .large {
                XCTAssertTrue(axJoined.contains("No projected final yet"), "Missing 'No projected final yet' at \(dt): \(axJoined)")
            } else {
                XCTAssertFalse(axJoined.contains("Proj."), "AX2 hides scheduled Proj. column: \(axJoined)")
            }
        }
    }

    func testGamePageShowsPendingNoticeOnlyBeforeKickoffForProjectedLeagues() throws {
        let pendingNBA = try decodeSnake(
            EventDetail.self,
            projectedGameJSON(commenceTime: "2026-11-15T19:00:00Z")
        )
        let pendingHeadline = EventSportHeadlines12472.resolve(
            event: pendingNBA,
            awayFullName: pendingNBA.awayTeam,
            homeFullName: pendingNBA.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertEqual(
            pendingHeadline.projectedFinalUnavailableNotice,
            "No projected final yet. It arrives when a spread and total are posted, usually the day before."
        )

        let postedNBA = try decodeSnake(
            EventDetail.self,
            projectedGameJSON(
                commenceTime: "2026-11-15T19:00:00Z",
                projectedAwayScore: 108.0,
                projectedHomeScore: 114.0
            )
        )
        let postedHeadline = EventSportHeadlines12472.resolve(
            event: postedNBA,
            awayFullName: postedNBA.awayTeam,
            homeFullName: postedNBA.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertNil(postedHeadline.projectedFinalUnavailableNotice)
        XCTAssertEqual(postedHeadline.columns.map(\.header), ["Proj.", "Chance"])

        for (sport, name) in [
            ("tennis_atp_french_open", "ATP"),
            ("mma_mixed_martial_arts", "UFC"),
            ("golf_pga", "PGA"),
            ("baseball_mlb", "MLB"),
        ] {
            let nonProj = try decodeSnake(
                EventDetail.self,
                projectedGameJSON(sport: sport, sportName: name, commenceTime: "2026-11-15T19:00:00Z")
            )
            let headline = EventSportHeadlines12472.resolve(
                event: nonProj,
                awayFullName: nonProj.awayTeam,
                homeFullName: nonProj.homeTeam,
                liveStatusText: nil,
                hasScore: false,
                numberStreams: false,
                now: fixedNow
            )
            XCTAssertNil(headline.projectedFinalUnavailableNotice, sport)
        }

        let liveNBA = try decodeSnake(
            EventDetail.self,
            projectedGameJSON(commenceTime: "2026-11-14T13:30:00Z", status: "live", awayScore: 48, homeScore: 53)
        )
        XCTAssertNil(EventSportHeadlines12472.resolve(
            event: liveNBA, awayFullName: liveNBA.awayTeam, homeFullName: liveNBA.homeTeam,
            liveStatusText: "Q2", hasScore: true, numberStreams: false, now: fixedNow
        ).projectedFinalUnavailableNotice)

        let finishedNBA = try decodeSnake(
            EventDetail.self,
            projectedGameJSON(commenceTime: "2026-11-13T19:00:00Z", status: "completed", awayScore: 101, homeScore: 109)
        )
        XCTAssertNil(EventSportHeadlines12472.resolve(
            event: finishedNBA, awayFullName: finishedNBA.awayTeam, homeFullName: finishedNBA.homeTeam,
            liveStatusText: nil, hasScore: true, numberStreams: false, now: fixedNow
        ).projectedFinalUnavailableNotice)
    }

    func testArrivingProjectionReplacesDashWithoutChangingCardHeight() throws {
        let pendingFeed = try decodeSnake(FeedEventData.self, projectedGameJSON(commenceTime: "2026-11-15T19:00:00Z"))
        let postedFeed = try decodeSnake(
            FeedEventData.self,
            projectedGameJSON(commenceTime: "2026-11-15T19:00:00Z", projectedAwayScore: 108.0, projectedHomeScore: 114.0)
        )
        let pendingDiscoverHost = hostForMeasurement(
            DiscoverCompactSingleGameCard190CView(
                event: pendingFeed,
                prematch: nil,
                awayColor: .blue,
                homeColor: .green,
                projectionAndSuspendedLines: { EmptyView() },
                footerRow: { EmptyView() }
            )
            .frame(width: 334),
            at: .large
        )
        let postedDiscoverHost = hostForMeasurement(
            DiscoverCompactSingleGameCard190CView(
                event: postedFeed,
                prematch: nil,
                awayColor: .blue,
                homeColor: .green,
                projectionAndSuspendedLines: { EmptyView() },
                footerRow: { EmptyView() }
            )
            .frame(width: 334),
            at: .large
        )
        let pendingDSize = pendingDiscoverHost.sizeThatFits(in: CGSize(width: 334, height: 1000))
        let postedDSize = postedDiscoverHost.sizeThatFits(in: CGSize(width: 334, height: 1000))
        XCTAssertEqual(pendingDSize.height, postedDSize.height, accuracy: 0.5)

        let pendingEventHost = hostForMeasurement(
            EventCardView(event: pendingFeed, reason: nil, compactScheduleStyle: true, showsTeamFollowBar: false)
                .environmentObject(PinManager())
                .environmentObject(NavigationCoordinator())
                .frame(width: 358),
            at: .large
        )
        let postedEventHost = hostForMeasurement(
            EventCardView(event: postedFeed, reason: nil, compactScheduleStyle: true, showsTeamFollowBar: false)
                .environmentObject(PinManager())
                .environmentObject(NavigationCoordinator())
                .frame(width: 358),
            at: .large
        )
        let pendingESize = pendingEventHost.sizeThatFits(in: CGSize(width: 358, height: 1000))
        let postedESize = postedEventHost.sizeThatFits(in: CGSize(width: 358, height: 1000))
        XCTAssertEqual(pendingESize.height, postedESize.height, accuracy: 0.5)
    }

    // MARK: - 2. 390pt Light Pictures (Sports, My Stuff, Tomorrow's Game Page)

    func testExport390ptLightPicturesAndOCRVerify() async throws {
        let now = Date()
        let iso = ISO8601DateFormatter()
        let tonightCommence = iso.string(from: now.addingTimeInterval(3 * 3600))
        let tomorrowCommence = iso.string(from: now.addingTimeInterval(27 * 3600))

        let tonightJSON = projectedGameJSON(
            id: 9815101,
            awayTeam: "Riverdale Oaks",
            homeTeam: "Bayside Pines",
            awayAbbrev: "RVO",
            homeAbbrev: "BYP",
            commenceTime: tonightCommence,
            projectedAwayScore: 108.0,
            projectedHomeScore: 114.0,
            awayProb: 0.41,
            homeProb: 0.59
        )
        let tomorrowJSON = projectedGameJSON(
            id: 9815102,
            awayTeam: "Northport Foxes",
            homeTeam: "Harbor Seals",
            awayAbbrev: "NPF",
            homeAbbrev: "HBS",
            commenceTime: tomorrowCommence,
            awayProb: 0.36,
            homeProb: 0.64
        )

        let tonightEv = try decodeSnake(FeedEventData.self, tonightJSON)
        let tomorrowEv = try decodeSnake(FeedEventData.self, tomorrowJSON)
        let tomorrowDetail = try decodeSnake(EventDetail.self, tomorrowJSON)

        let feedJSON = """
        {
          "items": [
            {"type": "event", "score": 95, "data": \(tonightJSON)},
            {"type": "event", "score": 82, "data": \(tomorrowJSON)}
          ],
          "total": 2,
          "limit": 20,
          "offset": 0,
          "has_more": false
        }
        """
        let feed = try decodeSnake(FeedResponse.self, fromJSON: feedJSON)
        let emptyBackfill = try decodeSnake(FeedResponse.self, #"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#)
        let emptyGrouped = try decodeSnake(GroupedFeedResponse.self, #"{"feed":[],"total":0,"limit":20,"offset":0}"#)

        let suite = "ProjectedFinalPendingDash815A.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let followManager = FollowManager295A(defaults: defaults)
        _ = followManager.toggle(.team(slug: "harbor-seals", teamId: 8152, name: "Harbor Seals", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        let authManager = AuthManager(restoreOnInit: false)
        let navCoordinator = NavigationCoordinator()

        let sportsVM = FeedViewModel(
            client: StaticSportsProvider815A(main: feed, backfill: emptyBackfill, grouped: emptyGrouped),
            telemetry: nil,
            autoRefreshEnabled: false
        )
        await sportsVM.startLoad()

        let myStuffSnapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [],
            nextEvents: [(tonightEv, false), (tomorrowEv, false)]
        )

        let sportsImg = await renderViewport(
            view: FeedView(viewModel: sportsVM),
            width: 390,
            height: 620,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )
        let myStuffImg = await renderViewport(
            view: NavigationStack {
                MyStuffLandingView295A(
                    landingVM: MyStuffLandingViewModel295A(preloaded: myStuffSnapshot),
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.large)
            },
            width: 390,
            height: 680,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )

        let emptyHistory = try decodeSnake(
            EventHistoryResponse.self,
            #"{"event_id":9815102,"home_team":"Harbor Seals","away_team":"Northport Foxes","status":"scheduled","history":[]}"#
        )
        let pageVM = EventDetailViewModel(
            eventId: tomorrowDetail.id,
            client: StubEventDetailProvider815A(detail: tomorrowDetail, history: emptyHistory)
        )
        await pageVM.load()
        pageVM.stopRefresh()

        let tomorrowPageImg = await renderViewport(
            view: NavigationStack {
                EventDetailView(eventId: tomorrowDetail.id)
                    .withLoadedEventForTest12278(tomorrowDetail, viewModel: pageVM)
            },
            width: 390,
            height: 844,
            followManager: followManager,
            pinManager: pinManager,
            alertsPrompt: alertsPrompt,
            authManager: authManager,
            navCoordinator: navCoordinator
        )

        let env = ProcessInfo.processInfo.environment
        if let dir = env["BUILDER_C_RENDER_815A_DIR"] ?? env["TEST_RUNNER_BUILDER_C_RENDER_815A_DIR"], !dir.isEmpty {
            try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            let url = URL(fileURLWithPath: dir, isDirectory: true)
            try sportsImg.pngData()?.write(to: url.appendingPathComponent("15829-815a-sports-390.png"))
            try myStuffImg.pngData()?.write(to: url.appendingPathComponent("15829-815a-mystuff-390.png"))
            try tomorrowPageImg.pngData()?.write(to: url.appendingPathComponent("15829-815a-tomorrow-page-390.png"))
        }

        let sportsOCR = try ocrLines(sportsImg).joined(separator: " | ")
        let myStuffOCR = try ocrLines(myStuffImg).joined(separator: " | ")
        let pageOCR = try ocrLines(tomorrowPageImg).joined(separator: " | ")

        XCTAssertTrue(sportsOCR.contains("Proj."), sportsOCR)
        XCTAssertTrue(sportsOCR.contains("108"), sportsOCR)
        XCTAssertTrue(sportsOCR.contains("114"), sportsOCR)
        XCTAssertTrue(myStuffOCR.contains("Proj."), myStuffOCR)
        XCTAssertTrue(myStuffOCR.contains("108"), myStuffOCR)
        XCTAssertTrue(myStuffOCR.contains("114"), myStuffOCR)
        XCTAssertTrue(pageOCR.contains("No projected final yet."), pageOCR)
        XCTAssertTrue(pageOCR.contains("usually the day before."), pageOCR)
    }

    /// Checker #15829 Call 386 follow-up:
    /// 1) A game with status `"suspended"` and a future start time shows neither the Proj. dash nor the waiting sentence.
    /// 2) A college game with an empty `betting: {}` entry (no numeric probability and `betting_book_count: 0`) shows neither.
    func testCall386FutureSuspendedAndEmptyBettingObjectShowNeitherDashNorNotice() throws {
        // Case 1: Suspended game with future start time
        let suspendedFutureJSON = projectedGameJSON(
            id: 98153861,
            sport: "basketball_nba",
            sportName: "NBA",
            commenceTime: "2026-11-15T19:00:00Z",
            status: "suspended"
        )
        let suspendedFeed = try decodeSnake(FeedEventData.self, suspendedFutureJSON)
        let suspendedDetail = try decodeSnake(EventDetail.self, suspendedFutureJSON)
        let suspendedCard = DiscoverSingleGameCard190C.build(event: suspendedFeed, prematch: nil, now: fixedNow)
        XCTAssertNil(suspendedCard.headers.pregame, "Future suspended game must not show Proj. column")
        XCTAssertNil(suspendedCard.rows.first(where: { $0.kind == .away })?.pregameText)
        let suspendedHeadline = EventSportHeadlines12472.resolve(
            event: suspendedDetail,
            awayFullName: suspendedDetail.awayTeam,
            homeFullName: suspendedDetail.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertNil(suspendedHeadline.projectedFinalUnavailableNotice, "Future suspended game must not show waiting sentence")
        XCTAssertFalse(
            ScheduledCardProjectedFinal12616.isPendingBeforeKickoff(
                status: suspendedFeed.status,
                commenceTime: suspendedFeed.commenceTime?.asDate,
                sportKey: suspendedFeed.sport,
                odds: suspendedFeed.currentOdds,
                winProbabilitySources: suspendedFeed.winProbabilitySources,
                hasAdmittedProjection: false,
                now: fixedNow
            )
        )

        // Case 2: College game with empty betting: {} object and no positive book count
        let emptyBettingJSON = projectedGameJSON(
            id: 98153862,
            sport: "basketball_ncaab",
            sportName: "Men's College Basketball",
            commenceTime: "2026-11-15T19:00:00Z",
            status: "scheduled",
            winProbabilitySourcesJSON: #"{"betting":{},"kalshi":{"value":0.54,"display_name":"Kalshi"},"betting_book_count":{"value":0,"display_name":"betting_book_count"}}"#
        )
        let emptyBettingFeed = try decodeSnake(FeedEventData.self, emptyBettingJSON)
        let emptyBettingDetail = try decodeSnake(EventDetail.self, emptyBettingJSON)
        let emptyBettingCard = DiscoverSingleGameCard190C.build(event: emptyBettingFeed, prematch: nil, now: fixedNow)
        XCTAssertNil(emptyBettingCard.headers.pregame, "College game with empty betting: {} must not show Proj. column")
        XCTAssertNil(emptyBettingCard.rows.first(where: { $0.kind == .away })?.pregameText)
        let emptyBettingHeadline = EventSportHeadlines12472.resolve(
            event: emptyBettingDetail,
            awayFullName: emptyBettingDetail.awayTeam,
            homeFullName: emptyBettingDetail.homeTeam,
            liveStatusText: nil,
            hasScore: false,
            numberStreams: false,
            now: fixedNow
        )
        XCTAssertNil(emptyBettingHeadline.projectedFinalUnavailableNotice, "College game with empty betting: {} must not show waiting sentence")

        // Case 3: Future NFL game with empty or whitespace-only status treats non-empty/present non-"scheduled" string as not scheduled (matching web showsMissingPreGameProjDash).
        for (offset, blankStatus) in ["", "   "].enumerated() {
            let blankStatusJSON = projectedGameJSON(
                id: 98153863 + offset,
                sport: "basketball_nba",
                sportName: "NBA",
                commenceTime: "2026-11-15T19:00:00Z",
                status: blankStatus,
                winProbabilitySourcesJSON: #"{"betting":{"value":0.58,"display_name":"Betting"},"betting_book_count":{"value":2,"display_name":"betting_book_count"}}"#
            )
            let blankFeed = try decodeSnake(FeedEventData.self, blankStatusJSON)
            let blankDetail = try decodeSnake(EventDetail.self, blankStatusJSON)
            let blankCard = DiscoverSingleGameCard190C.build(event: blankFeed, prematch: nil, now: fixedNow)
            XCTAssertNil(blankCard.headers.pregame, "Blank status '\(blankStatus)' must not show Proj. column")
            XCTAssertNil(blankCard.rows.first(where: { $0.kind == .away })?.pregameText)
            let blankHeadline = EventSportHeadlines12472.resolve(
                event: blankDetail,
                awayFullName: blankDetail.awayTeam,
                homeFullName: blankDetail.homeTeam,
                liveStatusText: nil,
                hasScore: false,
                numberStreams: false,
                now: fixedNow
            )
            XCTAssertNil(blankHeadline.projectedFinalUnavailableNotice, "Blank status '\(blankStatus)' must not show waiting sentence")
            XCTAssertFalse(
                ScheduledCardProjectedFinal12616.isPendingBeforeKickoff(
                    status: blankStatus,
                    commenceTime: blankFeed.commenceTime?.asDate,
                    sportKey: blankFeed.sport,
                    odds: blankFeed.currentOdds,
                    winProbabilitySources: blankFeed.winProbabilitySources,
                    hasAdmittedProjection: false,
                    now: fixedNow
                )
            )
        }
    }

    private func decodeSnake<T: Decodable>(_ type: T.Type, fromJSON json: String) throws -> T {
        try decodeSnake(type, json)
    }

    private func renderViewport<V: View>(
        view: V,
        width: CGFloat,
        height: CGFloat,
        followManager: FollowManager295A,
        pinManager: PinManager,
        alertsPrompt: GameAlertsPromptController295A,
        authManager: AuthManager,
        navCoordinator: NavigationCoordinator
    ) async -> UIImage {
        let wrapped = view
            .environmentObject(followManager)
            .environmentObject(pinManager)
            .environmentObject(alertsPrompt)
            .environmentObject(authManager)
            .environmentObject(navCoordinator)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .large)

        let host = hostForMeasurement(wrapped, at: .large)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: .large),
        ])
        let container = TraitContainer815A(child: host, traits: traits)
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: width, height: height))
        window.rootViewController = container
        window.makeKeyAndVisible()
        container.view.frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.layoutIfNeeded()
        for _ in 0..<8 {
            try? await Task.sleep(nanoseconds: 50_000_000)
            container.view.layoutIfNeeded()
        }
        let renderer = UIGraphicsImageRenderer(size: CGSize(width: width, height: height))
        let image = renderer.image { _ in
            container.view.drawHierarchy(in: CGRect(x: 0, y: 0, width: width, height: height), afterScreenUpdates: true)
        }
        window.isHidden = true
        window.rootViewController = nil
        return image
    }

    private func ocrLines(_ image: UIImage) throws -> [String] {
        guard let cgImage = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        return (request.results ?? [])
            .sorted { abs($0.boundingBox.minY - $1.boundingBox.minY) > 0.01 ? $0.boundingBox.minY > $1.boundingBox.minY : $0.boundingBox.minX < $1.boundingBox.minX }
            .compactMap { $0.topCandidates(1).first?.string }
    }
}
