import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class SportsFollowedTeamOpensLeague14514Tests: XCTestCase {

    private nonisolated final class StubSportsProvider14514: SportsFeedProviding, @unchecked Sendable {
        private let feed: FeedResponse

        init(feed: FeedResponse) {
            self.feed = feed
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            feed
        }

        nonisolated func fetchSportsEventBackfill(limit _: Int) async throws -> FeedResponse {
            try JSONDecoder().decode(
                FeedResponse.self,
                from: Data(#"{"items":[],"total":0,"limit":200,"offset":0,"has_more":false}"#.utf8)
            )
        }

        nonisolated func fetchSportsGroupedFeed(limit _: Int) async throws -> GroupedFeedResponse {
            try JSONDecoder().decode(
                GroupedFeedResponse.self,
                from: Data(#"{"feed":[],"total":0,"limit":20,"offset":0}"#.utf8)
            )
        }
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "bainluck.tests.14514.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        addTeardownBlock {
            defaults.removePersistentDomain(forName: suite)
        }
        return defaults
    }

    private func makeFeedResponse(itemsJSON: [String]) throws -> FeedResponse {
        let raw = #"{"items":[\#(itemsJSON.joined(separator: ","))],"total":\#(itemsJSON.count),"limit":50,"offset":0,"has_more":false}"#
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(raw.utf8))
    }

    private func makeEventJSON(
        id: Int,
        sport: String,
        sportName: String,
        status: String = "scheduled",
        away: String,
        home: String,
        commenceISO: String,
        awayTeamId: Int,
        homeTeamId: Int,
        awayAbbrev: String,
        homeAbbrev: String,
        awayHex: String,
        homeHex: String
    ) -> String {
        """
        {
          "type": "event",
          "score": 82,
          "data": {
            "id": \(id),
            "sport": "\(sport)",
            "sport_name": "\(sportName)",
            "status": "\(status)",
            "away_team": "\(away)",
            "home_team": "\(home)",
            "commence_time": "\(commenceISO)",
            "ended_at": null,
            "start_is_tbd": false,
            "away_score": null,
            "home_score": null,
            "away_team_data": { "team_id": \(awayTeamId), "abbreviation": "\(awayAbbrev)", "primary_color": "\(awayHex)" },
            "home_team_data": { "team_id": \(homeTeamId), "abbreviation": "\(homeAbbrev)", "primary_color": "\(homeHex)" },
            "current_odds": {
              "away_probability": 0.44,
              "home_probability": 0.56
            },
            "opening_odds": {
              "away_probability": 0.48,
              "home_probability": 0.52
            }
          }
        }
        """
    }

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    // MARK: - Guard Tests (#14514)

    func testFollowedTeamOpensItsLeagueWithNoGameListedWhileUnfollowedLeaguesStayShut() throws {
        let upISO = "2026-12-04T01:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 101, sport: "americanfootball_nfl", sportName: "NFL", away: "Bills", home: "Chiefs", commenceISO: upISO, awayTeamId: 11, homeTeamId: 12, awayAbbrev: "BUF", homeAbbrev: "KC", awayHex: "#00338D", homeHex: "#E31837"),
            makeEventJSON(id: 102, sport: "basketball_nba", sportName: "NBA", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
            makeEventJSON(id: 103, sport: "basketball_nba", sportName: "NBA", away: "Lakers", home: "Nuggets", commenceISO: upISO, awayTeamId: 13, homeTeamId: 7, awayAbbrev: "LAL", homeAbbrev: "DEN", awayHex: "#552583", homeHex: "#0E2240"),
            makeEventJSON(id: 104, sport: "icehockey_nhl", sportName: "NHL", away: "Stars", home: "Bruins", commenceISO: upISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
        ])

        let groups = SportsLeagueBands401B.grouped(feed.items, band: .upcoming)
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )

        let state = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: groups,
            followedSubjects: [celtics],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )

        XCTAssertEqual(state["basketball_nba"], true, "Followed team's league must open even when that team has no game listed")
        XCTAssertEqual(state["americanfootball_nfl"], false, "Unfollowed league without interest or pin must stay shut")
        XCTAssertEqual(state["icehockey_nhl"], false, "Unfollowed league without interest or pin must stay shut")
    }

    func testFollowedLeagueAliasAndUnfollowedNegativeDirection() throws {
        let upISO = "2026-12-04T01:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 201, sport: "americanfootball_nfl", sportName: "NFL", away: "Bills", home: "Chiefs", commenceISO: upISO, awayTeamId: 11, homeTeamId: 12, awayAbbrev: "BUF", homeAbbrev: "KC", awayHex: "#00338D", homeHex: "#E31837"),
            makeEventJSON(id: 202, sport: "basketball_nba", sportName: "NBA", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
            makeEventJSON(id: 203, sport: "basketball_ncaab", sportName: "NCAAB", away: "Duke", home: "Kansas", commenceISO: upISO, awayTeamId: 50, homeTeamId: 51, awayAbbrev: "DUK", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
        ])
        let groups = SportsLeagueBands401B.grouped(feed.items, band: .upcoming)

        // League follow using alias slug/sportKey opens basketball_nba, never basketball_ncaab.
        let nbaLeagueAlias = FollowedSubject295A.league(slug: "nba", sportKey: "NBA", name: "NBA")
        let withLeague = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: groups,
            followedSubjects: [nbaLeagueAlias],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(withLeague["basketball_nba"], true)
        XCTAssertEqual(withLeague["basketball_ncaab"], false)
        XCTAssertEqual(withLeague["americanfootball_nfl"], false)

        // Generic "basketball" affinityCategory on a team follow never opens NCAAB or unrelated leagues.
        var celticsNoSportKey = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: nil
        )
        celticsNoSportKey.affinityCategory = "basketball"
        XCTAssertNil(SportsLeagueVisibility14338.resolvedLeagueKey(for: celticsNoSportKey))

        // Negative direction: following only an NFL team leaves NBA shut.
        let patriots = FollowedSubject295A.team(
            slug: "new-england-patriots",
            teamId: 17,
            name: "New England Patriots",
            sportKey: "americanfootball_nfl"
        )
        let nflOnly = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: groups,
            followedSubjects: [patriots],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(nflOnly["americanfootball_nfl"], true)
        XCTAssertEqual(nflOnly["basketball_nba"], false)
    }

    func testExistingFollowWithoutSportKeyIsBackfilledViaServerFavoritesAndTeamLookupAndPersists() async throws {
        let defaults = makeIsolatedDefaults()
        let legacyCeltics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: nil
        )
        let encodedLegacy = try JSONEncoder().encode([legacyCeltics])
        defaults.set(encodedLegacy, forKey: FollowManager295A.subjectsPrefName)

        // 1. Server favorites sync fills missing sportKey even when teamId > 0 already existed.
        let managerA = FollowManager295A(defaults: defaults)
        XCTAssertNil(managerA.subjects.first?.sportKey)
        let favJSON = #"[{"team_id":2,"team_name":"Boston Celtics","relation_type":"follow","sport_key":"basketball_nba","logo_url":null,"source":null}]"#
        let favs = try makeDecoder().decode([FavoriteItem].self, from: Data(favJSON.utf8))
        managerA.mergeServerFavorites(favs)
        XCTAssertEqual(managerA.subjects.first?.sportKey, "basketball_nba")

        let reloadedFromFavorites = FollowManager295A(defaults: defaults)
        XCTAssertEqual(reloadedFromFavorites.subjects.first?.sportKey, "basketball_nba")

        // 2. Without server favorites (e.g. guest user with legacy numeric-slug follow), lookup backfills and persists.
        let defaultsB = makeIsolatedDefaults()
        let legacyNumericFollow = FollowedSubject295A.team(
            slug: "2",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: nil
        )
        defaultsB.set(try JSONEncoder().encode([legacyNumericFollow]), forKey: FollowManager295A.subjectsPrefName)

        let managerB = FollowManager295A(defaults: defaultsB)
        let revBefore = managerB.userActionRevision
        let searchJSON = """
        {
          "query": "Boston Celtics",
          "results": [],
          "futures": [],
          "teams": [
            {"id": 2, "name": "Boston Celtics", "slug": "boston-celtics", "abbreviation": "BOS", "logo": null, "record": null, "sport_key": "basketball_nba", "query_names_team": true}
          ]
        }
        """
        let searchResponse = try makeDecoder().decode(SearchResponse.self, from: Data(searchJSON.utf8))

        await managerB.backfillMissingTeamSportKeys14514(
            teamPageLoader: { _ in throw URLError(.badURL) },
            searchLoader: { _ in searchResponse }
        )

        XCTAssertEqual(managerB.subjects.first?.sportKey, "basketball_nba")
        XCTAssertGreaterThan(managerB.userActionRevision, revBefore)

        let reloadedAfterLookup = FollowManager295A(defaults: defaultsB)
        XCTAssertEqual(reloadedAfterLookup.subjects.first?.sportKey, "basketball_nba")

        // 3. Stability state opens NBA once backfilled unless reader explicitly closed it.
        let upISO = "2026-12-04T01:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 301, sport: "basketball_nba", sportName: "NBA", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
            makeEventJSON(id: 302, sport: "icehockey_nhl", sportName: "NHL", away: "Stars", home: "Bruins", commenceISO: upISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
        ])
        let groups = SportsLeagueBands401B.grouped(feed.items, band: .upcoming)

        var stability = SportsTabSessionStability14338()
        stability.reconcile(
            liveGroups: [],
            upcomingGroups: groups,
            justHappenedGroups: [],
            followedSubjects: [legacyNumericFollow],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:],
            freshShelfCards: [],
            freshShelfLeads: false,
            siblingsPending: false,
            mainAnswered: true
        )
        XCTAssertEqual(stability.leagueOpenState["basketball_nba"], false)

        stability.applyNewlyResolvedFollows14514(
            allGroupsAcrossBands: groups,
            followedSubjects: reloadedAfterLookup.subjects,
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(stability.leagueOpenState["basketball_nba"], true)
        XCTAssertEqual(stability.leagueOpenState["icehockey_nhl"], false)
    }

    // MARK: - 390pt Simulator Render + OCR

    private struct Harness14514 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func snapshot(loops: Int = 10) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountSports(_ view: some View, scheme: ColorScheme, height: CGFloat = 960) -> Harness14514 {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: height)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return Harness14514(host: host, window: window, bounds: bounds)
    }

    private struct OCRBox14514 {
        let text: String
        let minYPoints: CGFloat
    }

    private func ocrBoxes(_ image: UIImage, height: CGFloat) throws -> [OCRBox14514] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let top = obs.topCandidates(1).first?.string else { return nil }
            let yTop = (1.0 - obs.boundingBox.maxY) * height
            return OCRBox14514(text: top, minYPoints: yTop)
        }
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["SPORTS_14514_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testFollowedNBATeamWithNoListedGameShowsOpenNBAUpcomingAt390LightAndDark() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-03T22:00:00Z")!
        let upISO = "2026-12-04T01:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 501, sport: "americanfootball_nfl", sportName: "NFL", away: "Bills", home: "Chiefs", commenceISO: upISO, awayTeamId: 11, homeTeamId: 12, awayAbbrev: "BUF", homeAbbrev: "KC", awayHex: "#00338D", homeHex: "#E31837"),
            makeEventJSON(id: 502, sport: "basketball_nba", sportName: "NBA", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
            makeEventJSON(id: 503, sport: "basketball_nba", sportName: "NBA", away: "Lakers", home: "Nuggets", commenceISO: upISO, awayTeamId: 13, homeTeamId: 7, awayAbbrev: "LAL", homeAbbrev: "DEN", awayHex: "#552583", homeHex: "#0E2240"),
            makeEventJSON(id: 504, sport: "icehockey_nhl", sportName: "NHL", away: "Stars", home: "Bruins", commenceISO: upISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
        ])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let outDir = renderOutDir()

        for (scheme, filename) in [
            (ColorScheme.light, "14514-sports-followed-team-open-light-390.png"),
            (ColorScheme.dark, "14514-sports-followed-team-open-dark-390.png"),
        ] {
            let vm = FeedViewModel(
                client: StubSportsProvider14514(feed: feed),
                telemetry: nil,
                clock: { now },
                autoRefreshEnabled: false
            )
            await vm.startLoad()

            let view = FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: [:]
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())

            let harness = mountSports(view, scheme: scheme, height: 960)
            let img = harness.snapshot(loops: 10)
            harness.tearDown()

            let boxes = try ocrBoxes(img, height: 960)
            let text = boxes.map(\.text).joined(separator: "\n")

            XCTAssertTrue(text.contains("Heat") && text.contains("Knicks"), "Open NBA card 1 missing in \(filename): \(text)")
            XCTAssertTrue(text.contains("Lakers") && text.contains("Nuggets"), "Open NBA card 2 missing in \(filename): \(text)")
            XCTAssertFalse(text.contains("Celtics"), "Fixture must contain no Celtics game in \(filename): \(text)")
            XCTAssertFalse(text.contains("Bills"), "Shut NFL game leaked in \(filename): \(text)")
            XCTAssertFalse(text.contains("Stars"), "Shut NHL game leaked in \(filename): \(text)")

            let nflClosed = try XCTUnwrap(boxes.first { $0.text.contains("NFL") && $0.text.contains("1 game") }, "Shut NFL row missing in \(filename): \(text)")
            let nbaCard = try XCTUnwrap(boxes.first { $0.text.contains("Lakers") }, "Open NBA card missing in \(filename): \(text)")
            XCTAssertGreaterThan(nflClosed.minYPoints, nbaCard.minYPoints, "Shut NFL must sit below open NBA games in \(filename)")

            if let outDir, let png = img.pngData() {
                try png.write(to: outDir.appendingPathComponent(filename), options: .atomic)
            }
        }
    }

    // MARK: - Ruling 585: A (#14526) Live Now Is Never Empty

    func testLiveNowOpensLeagueWithMostLiveGamesOr544TieBreakWhenEveryLiveLeagueWouldBeShut() throws {
        let liveISO = "2026-12-03T21:00:00Z"
        let upISO = "2026-12-04T01:00:00Z"
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )

        // 1. Reader follows NBA Celtics (no live NBA game); NCAAB has 2 live, NHL has 1 live -> NCAAB opens.
        let feedMostLive = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 601, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Duke", home: "Kansas", commenceISO: liveISO, awayTeamId: 50, homeTeamId: 51, awayAbbrev: "DUK", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 602, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Gonzaga", home: "Baylor", commenceISO: liveISO, awayTeamId: 52, homeTeamId: 53, awayAbbrev: "GONZ", homeAbbrev: "BAY", awayHex: "#041E42", homeHex: "#154734"),
            makeEventJSON(id: 603, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Stars", home: "Bruins", commenceISO: liveISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
            makeEventJSON(id: 604, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
        ])
        let liveItemsA = feedMostLive.items.filter { EventState.section($0.event?.status) == .live }
        let upItemsA = feedMostLive.items.filter { EventState.section($0.event?.status) == .upcoming }
        let allGroupsA = SportsLeagueBands401B.grouped(liveItemsA, band: .live) + SportsLeagueBands401B.grouped(upItemsA, band: .upcoming)

        let stateA = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: allGroupsA,
            followedSubjects: [celtics],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(stateA["basketball_ncaab"], true, "585: A must open the live league with the most live games when all live leagues would be shut")
        XCTAssertEqual(stateA["icehockey_nhl"], false, "Other unfollowed live league must remain shut")
        XCTAssertEqual(stateA["basketball_nba"], true, "#14514 followed team league must stay open in Upcoming")

        // 2. Tie-break: NHL has 2 live games, NCAAB has 2 live games -> NHL wins 544 big-leagues order (rank 3 < rank 5).
        let feedTie = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 611, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Stars", home: "Bruins", commenceISO: liveISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
            makeEventJSON(id: 612, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Rangers", home: "Devils", commenceISO: liveISO, awayTeamId: 3, homeTeamId: 1, awayAbbrev: "NYR", homeAbbrev: "NJD", awayHex: "#0038A8", homeHex: "#CE1126"),
            makeEventJSON(id: 613, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Duke", home: "Kansas", commenceISO: liveISO, awayTeamId: 50, homeTeamId: 51, awayAbbrev: "DUK", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 614, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Gonzaga", home: "Baylor", commenceISO: liveISO, awayTeamId: 52, homeTeamId: 53, awayAbbrev: "GONZ", homeAbbrev: "BAY", awayHex: "#041E42", homeHex: "#154734"),
            makeEventJSON(id: 615, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
        ])
        let allGroupsTie = SportsLeagueBands401B.grouped(
            feedTie.items.filter { EventState.section($0.event?.status) == .live },
            band: .live
        ) + SportsLeagueBands401B.grouped(
            feedTie.items.filter { EventState.section($0.event?.status) == .upcoming },
            band: .upcoming
        )

        let stateTie = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: allGroupsTie,
            followedSubjects: [celtics],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(stateTie["icehockey_nhl"], true, "Tie in live counts must open higher-ordered league per 544")
        XCTAssertEqual(stateTie["basketball_ncaab"], false)
        XCTAssertEqual(stateTie["basketball_nba"], true)
    }

    func testLiveNowChangesNothingWhenFollowedLiveLeagueIsAlreadyOpen() throws {
        let liveISO = "2026-12-03T21:00:00Z"
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        // NBA has 1 live game (open via Celtics follow); NCAAB has 3 live games -> NCAAB must remain shut.
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 701, sport: "basketball_nba", sportName: "NBA", status: "live", away: "Heat", home: "Knicks", commenceISO: liveISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
            makeEventJSON(id: 702, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Duke", home: "Kansas", commenceISO: liveISO, awayTeamId: 50, homeTeamId: 51, awayAbbrev: "DUK", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 703, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Gonzaga", home: "Baylor", commenceISO: liveISO, awayTeamId: 52, homeTeamId: 53, awayAbbrev: "GONZ", homeAbbrev: "BAY", awayHex: "#041E42", homeHex: "#154734"),
            makeEventJSON(id: 704, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "UConn", home: "Villanova", commenceISO: liveISO, awayTeamId: 54, homeTeamId: 55, awayAbbrev: "CONN", homeAbbrev: "VILL", awayHex: "#000E2F", homeHex: "#00205B"),
        ])
        let groups = SportsLeagueBands401B.grouped(feed.items, band: .live)
        let state = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: groups,
            followedSubjects: [celtics],
            pinnedEventIDs: [],
            sportAffinities: [:],
            userOverrides: [:]
        )
        XCTAssertEqual(state["basketball_nba"], true)
        XCTAssertEqual(state["basketball_ncaab"], false, "When at least one live league is already open, 585: A must change nothing")
    }

    // MARK: - Ruling 645 (#14727) AHL, Liiga and Mestis Never Open By Themselves

    func testLeaguesTheProductDoesNotPromoteStayShutUntilTheReaderAsks14727() throws {
        let liveISO = "2026-12-03T21:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 901, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Lanterns", home: "Foxes", commenceISO: liveISO, awayTeamId: 11, homeTeamId: 12, awayAbbrev: "LAN", homeAbbrev: "FOX", awayHex: "#006847", homeHex: "#FFB81C"),
            makeEventJSON(id: 902, sport: "icehockey_ahl", sportName: "AHL", status: "live", away: "Kettles", home: "Pinecones", commenceISO: liveISO, awayTeamId: 21, homeTeamId: 22, awayAbbrev: "KET", homeAbbrev: "PIN", awayHex: "#0038A8", homeHex: "#CE1126"),
            makeEventJSON(id: 903, sport: "icehockey_liiga", sportName: "Liiga", status: "live", away: "Magpies", home: "Birches", commenceISO: liveISO, awayTeamId: 31, homeTeamId: 32, awayAbbrev: "MAG", homeAbbrev: "BIR", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 904, sport: "icehockey_mestis", sportName: "Mestis", status: "live", away: "Otters", home: "Herons", commenceISO: liveISO, awayTeamId: 41, homeTeamId: 42, awayAbbrev: "OTT", homeAbbrev: "HER", awayHex: "#041E42", homeHex: "#154734"),
        ])
        let allFour = SportsLeagueBands401B.grouped(feed.items, band: .live)
        let ahlOnly = allFour.filter { $0.leagueKey == "icehockey_ahl" }

        func openLeagues(
            _ groups: [SportsLeagueGroup401B],
            follows: [FollowedSubject295A] = [],
            pinned: Set<Int> = [],
            affinities: [String: Double] = [:],
            overrides: [String: Bool] = [:]
        ) -> Set<String> {
            let state = SportsLeagueVisibility14338.resolvedOpenState(
                allGroupsAcrossBands: groups,
                followedSubjects: follows,
                pinnedEventIDs: pinned,
                sportAffinities: affinities,
                userOverrides: overrides
            )
            return Set(state.filter { $0.value }.map { $0.key })
        }

        // The three ways a league opens by itself: first five, a loved sport, Live Now never empty.
        XCTAssertEqual(openLeagues(allFour), ["icehockey_nhl"], "A reader who has told us nothing sees the NHL open and the three shut")
        XCTAssertEqual(
            openLeagues(allFour, affinities: ["hockey": AffinityLevel.loveIt.rawValue]),
            ["icehockey_nhl"],
            "Hockey: Love it is a wish for the NHL, not for the three"
        )
        XCTAssertEqual(openLeagues(ahlOnly), [], "Only AHL games live: the row stays shut")
        let partitioned = SportsLeagueVisibility14338.partitionedForBand(ahlOnly, openStateByLeague: [:])
        XCTAssertEqual(
            partitioned.closed.map { SportsLeagueVisibility14338.closedRowSummary(for: $0) },
            ["AHL · 1 game · 1 live"],
            "The game is not dropped: its league keeps a row to open"
        )

        // The three ways a reader asks.
        let kettles = FollowedSubject295A.team(slug: "kettles", teamId: 21, name: "Kettles", sportKey: "icehockey_ahl")
        XCTAssertEqual(openLeagues(allFour, follows: [kettles]), ["icehockey_ahl"], "A followed team opens its league")
        XCTAssertEqual(openLeagues(allFour, pinned: [903]), ["icehockey_liiga"], "A pinned game opens its league")
        XCTAssertEqual(
            openLeagues(allFour, overrides: ["icehockey_mestis": true]),
            ["icehockey_nhl", "icehockey_mestis"],
            "The reader's own tap opens a league"
        )
    }

    func testLiveNowOpensMostLiveLeagueAt390LightAndDarkWhenFollowedTeamLeagueHasNoLiveGame() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-03T22:00:00Z")!
        let liveISO = "2026-12-03T21:00:00Z"
        let upISO = "2026-12-04T01:00:00Z"
        let feed = try makeFeedResponse(itemsJSON: [
            makeEventJSON(id: 801, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Duke", home: "Kansas", commenceISO: liveISO, awayTeamId: 50, homeTeamId: 51, awayAbbrev: "DUK", homeAbbrev: "KU", awayHex: "#003087", homeHex: "#0051BA"),
            makeEventJSON(id: 802, sport: "basketball_ncaab", sportName: "NCAAB", status: "live", away: "Gonzaga", home: "Baylor", commenceISO: liveISO, awayTeamId: 52, homeTeamId: 53, awayAbbrev: "GONZ", homeAbbrev: "BAY", awayHex: "#041E42", homeHex: "#154734"),
            makeEventJSON(id: 803, sport: "icehockey_nhl", sportName: "NHL", status: "live", away: "Stars", home: "Bruins", commenceISO: liveISO, awayTeamId: 25, homeTeamId: 6, awayAbbrev: "DAL", homeAbbrev: "BOS", awayHex: "#006847", homeHex: "#FFB81C"),
            makeEventJSON(id: 804, sport: "basketball_nba", sportName: "NBA", status: "scheduled", away: "Heat", home: "Knicks", commenceISO: upISO, awayTeamId: 14, homeTeamId: 18, awayAbbrev: "MIA", homeAbbrev: "NYK", awayHex: "#98002E", homeHex: "#006BB6"),
        ])

        let defaults = makeIsolatedDefaults()
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        _ = followManager.toggle(.team(slug: "boston-celtics", teamId: 2, name: "Boston Celtics", sportKey: "basketball_nba"))
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let outDir = renderOutDir()

        for (scheme, filename) in [
            (ColorScheme.light, "14526-live-now-never-empty-light-390.png"),
            (ColorScheme.dark, "14526-live-now-never-empty-dark-390.png"),
        ] {
            let vm = FeedViewModel(
                client: StubSportsProvider14514(feed: feed),
                telemetry: nil,
                clock: { now },
                autoRefreshEnabled: false
            )
            await vm.startLoad()

            let view = FeedView(
                viewModel: vm,
                leagueExpansionDefaults: defaults,
                sportAffinitiesOverride: [:]
            )
            .environment(\.followManager295A, followManager)
            .environmentObject(pinManager)
            .environmentObject(NavigationCoordinator())

            let harness = mountSports(view, scheme: scheme, height: 1120)
            let img = harness.snapshot(loops: 10)
            harness.tearDown()

            let boxes = try ocrBoxes(img, height: 1120)
            let text = boxes.map(\.text).joined(separator: "\n")

            XCTAssertTrue(text.contains("Live Now"), "Live Now heading missing in \(filename): \(text)")
            XCTAssertTrue(text.contains("Duke") && text.contains("Kansas"), "585: A must open NCAAB live game 1 in \(filename): \(text)")
            XCTAssertTrue(text.contains("Gonzaga") && text.contains("Baylor"), "585: A must open NCAAB live game 2 in \(filename): \(text)")
            XCTAssertFalse(text.contains("Stars"), "Unselected live NHL game must stay shut in \(filename): \(text)")
            XCTAssertTrue(boxes.contains { $0.text.contains("NHL") && $0.text.contains("1 live") }, "Shut NHL live summary row missing in \(filename): \(text)")
            XCTAssertTrue(text.contains("Heat") && text.contains("Knicks"), "Followed NBA Upcoming game must stay open in \(filename): \(text)")

            if let outDir, let png = img.pngData() {
                try png.write(to: outDir.appendingPathComponent(filename), options: .atomic)
            }
        }
    }
}
#endif
