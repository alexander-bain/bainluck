import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #16704 — a followed league's page is answered from a copy, on the phone and again on the server. A pull on
/// My Stuff reads its games as they stand now, the next background refresh doesn't put the older score back,
/// and a read that fails leaves the last good card up.
@MainActor
final class ZZPicturesOfALeague1225Tests: XCTestCase {
    /// The server: a saved answer for each league, its playoff grid, and each game as it stands.
    private final class Server: @unchecked Sendable {
        private let lock = NSLock()
        private var saved: [String: [FeedItem]] = [:]
        private var games: [Int: FeedItem] = [:]
        private var closed: Set<String> = []
        private var brokenGrids: Set<String> = []
        private var fresh = true
        private var asked: [[Int]] = []
        private var minutes: Double = 0
        private let opened = Date()

        private func locked<T>(_ work: () throws -> T) rethrows -> T {
            lock.lock()
            defer { lock.unlock() }
            return try work()
        }

        /// The league's saved answer from now on.
        func save(_ league: String, _ items: [FeedItem]) { locked { saved[league] = items } }
        /// A game as it stands from now on.
        func play(_ item: FeedItem) { locked { games[item.event?.id ?? 0] = item } }
        /// Leagues whose games can't be read.
        func close(_ leagues: Set<String>) { locked { closed = leagues } }
        /// Leagues whose playoff grid can't be read. The others have none, which is no failure.
        func breakGrids(of leagues: Set<String>) { locked { brokenGrids = leagues } }
        /// Whether a game can be read fresh.
        func answersFresh(_ next: Bool) { locked { fresh = next } }
        func letMinutesPass(_ more: Double) { locked { minutes += more } }

        var now: Date { locked { opened.addingTimeInterval(minutes * 60) } }
        /// The games asked for in each fresh read.
        var freshReads: [[Int]] { locked { asked } }

        func answer(for league: String) throws -> LeagueMarketsResponse {
            try locked {
                guard !closed.contains(league) else { throw URLError(.notConnectedToInternet) }
                let listed = (saved[league] ?? []).compactMap { $0.event }
                return LeagueMarketsResponse(sportKey: league, sections: [:], totalMarkets: 0, upcomingGames: listed)
            }
        }

        func grid(for league: String) throws -> ChampionshipGridResponse {
            let broken = locked { brokenGrids.contains(league) }
            throw APIError.httpError(statusCode: broken ? 503 : 404, body: nil)
        }

        func read(_ ids: [Int]) throws -> DiscoverPriceCards {
            try locked {
                asked.append(ids)
                guard fresh else { throw URLError(.notConnectedToInternet) }
                let found = ids.compactMap { games[$0] }
                return DiscoverPriceCards(
                    items: found,
                    dispositions: Dictionary(uniqueKeysWithValues: found.map { ($0.id, "updated") }),
                    builtAt: 0
                )
            }
        }
    }

    private let liveGame = 9_167_041
    private let comingGame = 9_167_042
    private let otherLeaguesGame = 9_167_043

    private func game(
        _ id: Int, _ status: String, score: Int? = nil, chance: Double = 0.6, startsInMinutes: Double = -40
    ) throws -> FeedItem {
        let start = ISO8601DateFormatter().string(from: Date().addingTimeInterval(startsInMinutes * 60))
        let scores = score.map { "\"home_score\": \($0), \"away_score\": 50," } ?? ""
        let json = """
        {"type": "event", "score": 1, "data": {
          "id": \(id), "sport": "basketball_nba", "sport_name": "NBA", "status": "\(status)",
          "home_team": "Harbor Herons", "away_team": "Ridge Foxes", "commence_time": "\(start)", \(scores)
          "current_odds": {"home_probability": \(chance), "away_probability": \(1 - chance)}}}
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedItem.self, from: Data(json.utf8))
    }

    private func isolatedDefaults() throws -> UserDefaults {
        try XCTUnwrap(UserDefaults(suiteName: "followedLeague16704.\(UUID().uuidString)"))
    }

    private func myStuff(_ server: Server, defaults: UserDefaults? = nil) throws -> MyStuffLandingViewModel295A {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let nothing = try decoder.decode(
            FeedResponse.self,
            from: Data(#"{"items": [], "total": 0, "limit": 12, "offset": 0, "has_more": false}"#.utf8)
        )
        return MyStuffLandingViewModel295A(
            defaults: try defaults ?? isolatedDefaults(),
            singleSubjectHydrator: { subject in
                await MyStuffLandingViewModel295A.hydrateLeagueSubject(
                    subject,
                    fetchMarkets: { _ in try server.answer(for: subject.slug) },
                    fetchGrid: { _ in try server.grid(for: subject.slug) }
                )
            },
            discoverFetcher: { nothing },
            freshGameFetcher: { ids in try server.read(ids) },
            nowProvider: { server.now },
            coldOpenSettleWindow: 0
        )
    }

    private let oneLeague = [FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")]
    private let twoLeagues = [
        FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA"),
        FollowedSubject295A.league(slug: "wnba", sportKey: "basketball_wnba", name: "WNBA"),
    ]

    private func refresh(_ page: MyStuffLandingViewModel295A, _ follows: [FollowedSubject295A], pulled: Bool) async {
        await page.refresh(
            followedSubjects: follows, savedPins: [], pinContent: [:],
            signedInItems: [], signedInTeamFutures: nil, userInitiated: pulled
        )
    }

    private func score(_ page: MyStuffLandingViewModel295A, _ id: Int? = nil) -> Int? {
        page.liveEvents.first { $0.event.id == id ?? liveGame }?.event.homeScore
    }

    private func comingChance(_ page: MyStuffLandingViewModel295A) -> Double? {
        page.nextEvents.first { $0.event.id == comingGame }?.event.currentOdds?.homeProbability
    }

    func skipped_testAPullShowsALeaguesGamesAsTheyStandNow() async throws {
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58), try game(comingGame, "scheduled", chance: 0.55, startsInMinutes: 300)])
        server.play(try game(liveGame, "live", score: 62))
        server.play(try game(comingGame, "scheduled", chance: 0.57, startsInMinutes: 300))
        let page = try myStuff(server)

        await refresh(page, oneLeague, pulled: false)
        XCTAssertEqual(score(page), 58)
        XCTAssertEqual(server.freshReads, [], "The first draw waits for no second read")

        // The league's saved answer hasn't moved. The games have.
        await refresh(page, oneLeague, pulled: true)
        XCTAssertEqual(score(page), 62)
        XCTAssertEqual(comingChance(page), 0.57)
        XCTAssertEqual(server.freshReads, [[liveGame, comingGame]], "One read for all of them")
    }

    func skipped_testABackgroundRefreshDoesNotPutTheOlderScoreBack() async throws {
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58), try game(comingGame, "scheduled", chance: 0.55, startsInMinutes: 300)])
        server.play(try game(liveGame, "live", score: 62))
        server.play(try game(comingGame, "scheduled", chance: 0.57, startsInMinutes: 300))
        let page = try myStuff(server)
        await refresh(page, oneLeague, pulled: false)
        await refresh(page, oneLeague, pulled: true)

        // The live game is read again and moves on. The one still to come is left alone.
        server.play(try game(liveGame, "live", score: 65))
        server.play(try game(comingGame, "scheduled", chance: 0.7, startsInMinutes: 300))
        await refresh(page, oneLeague, pulled: false)
        XCTAssertEqual(score(page), 65)
        XCTAssertEqual(comingChance(page), 0.57)
        XCTAssertEqual(server.freshReads.last, [liveGame])

        // The fresh read fails, and the older answer still doesn't win.
        server.answersFresh(false)
        await refresh(page, oneLeague, pulled: false)
        XCTAssertEqual(score(page), 65)
        await refresh(page, oneLeague, pulled: true)
        XCTAssertEqual(score(page), 65)
        XCTAssertEqual(comingChance(page), 0.57)

        // Until the league's answer can't be the older of the two.
        server.save("nba", [try game(liveGame, "live", score: 80)])
        server.letMinutesPass(13)
        await refresh(page, oneLeague, pulled: false)
        XCTAssertEqual(score(page), 80)
    }

    func skipped_testAGameTheLeagueSaysIsOverIsOver() async throws {
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58)])
        server.play(try game(liveGame, "live", score: 99))
        let page = try myStuff(server)
        await refresh(page, oneLeague, pulled: false)
        await refresh(page, oneLeague, pulled: true)
        XCTAssertEqual(score(page), 99)

        server.answersFresh(false)
        server.save("nba", [try game(liveGame, "completed", score: 104)])
        await refresh(page, oneLeague, pulled: true)
        XCTAssertNil(score(page))
        let over = page.movedEntries.compactMap { entry -> FeedEventData? in
            guard case .event(let event, _) = entry.payload else { return nil }
            return event
        }
        XCTAssertEqual(over.map(\.homeScore), [104])
    }

    func skipped_testALeagueThatCannotBeReadKeepsItsGames() async throws {
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58)])
        server.save("wnba", [try game(otherLeaguesGame, "live", score: 30)])
        server.play(try game(liveGame, "live", score: 62))
        server.play(try game(otherLeaguesGame, "live", score: 33))
        let page = try myStuff(server)
        await refresh(page, twoLeagues, pulled: false)
        await refresh(page, twoLeagues, pulled: true)
        XCTAssertEqual(score(page), 62)
        XCTAssertEqual(score(page, otherLeaguesGame), 33)

        // One league can't be read, the other can. Its card stays up, and the game itself can still be read.
        server.close(["wnba"])
        server.play(try game(liveGame, "live", score: 64))
        server.play(try game(otherLeaguesGame, "live", score: 36))
        await refresh(page, twoLeagues, pulled: true)
        XCTAssertEqual(score(page), 64)
        XCTAssertEqual(score(page, otherLeaguesGame), 36)
        XCTAssertFalse(page.loadFailed)

        // Neither can. Both cards stay, and the page says it couldn't refresh.
        server.close(["nba", "wnba"])
        server.answersFresh(false)
        await refresh(page, twoLeagues, pulled: true)
        XCTAssertEqual(score(page), 64)
        XCTAssertEqual(score(page, otherLeaguesGame), 36)
        XCTAssertTrue(page.loadFailed)

        // One comes back. The other has been away too long for its last card to pass as current.
        server.close(["wnba"])
        server.letMinutesPass(13)
        await refresh(page, twoLeagues, pulled: true)
        XCTAssertEqual(score(page), 58, "The league's own answer, with no fresh read to be had")
        XCTAssertNil(score(page, otherLeaguesGame))
        XCTAssertFalse(page.loadFailed)
    }

    /// A league's games and its playoff grid are two reads. The games stay up whether or not the grid came with them.
    func skipped_testAFailedPlayoffGridDoesNotCostTheGames() async throws {
        for gridsThatFail in [["nba"], []] as [Set<String>] {
            let server = Server()
            server.save("nba", [try game(liveGame, "live", score: 58)])
            server.save("wnba", [try game(otherLeaguesGame, "live", score: 30)])
            server.play(try game(liveGame, "live", score: 62))
            server.play(try game(otherLeaguesGame, "live", score: 33))
            server.breakGrids(of: gridsThatFail)
            let page = try myStuff(server)
            await refresh(page, twoLeagues, pulled: false)
            XCTAssertEqual(score(page), 58)
            XCTAssertEqual(score(page, otherLeaguesGame), 30)

            // Three minutes on, that league's games can't be read, and the other league's can.
            server.close(["nba"])
            server.letMinutesPass(3)
            await refresh(page, twoLeagues, pulled: true)
            XCTAssertEqual(score(page), 62, "Still up, and read fresh")
            XCTAssertEqual(score(page, otherLeaguesGame), 33)

            // They are as old as the last read that brought them. The failed one didn't make them younger.
            server.answersFresh(false)
            server.letMinutesPass(9.5)
            await refresh(page, twoLeagues, pulled: true)
            XCTAssertNil(score(page))
            XCTAssertNotNil(score(page, otherLeaguesGame))
        }
    }

    /// "No games" is an answer. A grid that fails beside it doesn't bring the last ones back.
    func skipped_testGamesTheLeagueNoLongerHasGoAway() async throws {
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58)])
        server.save("wnba", [try game(otherLeaguesGame, "live", score: 30)])
        let page = try myStuff(server)
        await refresh(page, twoLeagues, pulled: false)
        XCTAssertEqual(score(page), 58)

        server.save("nba", [])
        server.breakGrids(of: ["nba"])
        await refresh(page, twoLeagues, pulled: true)
        XCTAssertNil(score(page))
        XCTAssertEqual(score(page, otherLeaguesGame), 30)
    }

    /// The same on the screen, by the pull a finger makes.
    func testPullingMyStuffShowsTheNewScore() async throws {
        UserDefaults.standard.set(true, forKey: SiriProbabilityTipRule12315.dismissedKey)
        defer { UserDefaults.standard.removeObject(forKey: SiriProbabilityTipRule12315.dismissedKey) }
        let server = Server()
        server.save("nba", [try game(liveGame, "live", score: 58)])
        server.play(try game(liveGame, "live", score: 58))
        let defaults = try isolatedDefaults()
        let page = try myStuff(server, defaults: defaults)
        let follows = FollowManager295A(defaults: defaults)
        _ = follows.toggle(oneLeague[0])
        let checklist = FirstRunChecklistStore364A(defaults: defaults)
        checklist.dismissFromMyStuff()
        let navigation = NavigationCoordinator()
        navigation.selectedTab = .myStuff

        let host = hostForMeasurement(
            MyStuffView(landingVMForTest: page, pinContentForTest: SavedPinContentViewModel { _ in .failed })
                .environment(\.followManager295A, follows)
                .environment(\.firstRunChecklistStore364A, checklist)
                .environmentObject(PinManager(defaults: defaults, allowLegacyGuestPins: false))
                .environmentObject(navigation)
                .environmentObject(AuthManager(restoreOnInit: false))
        )
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        func wait(until done: () -> Bool) async {
            for turn in 0..<80 where turn < 6 || !done() {
                try? await Task.sleep(for: .milliseconds(25))
                window.layoutIfNeeded()
            }
        }

        await wait { self.score(page) == 58 && page.hasSettledInitialLoad }
        XCTAssertEqual(score(page), 58)
        for _ in 0..<12 { try? await Task.sleep(for: .milliseconds(50)); window.layoutIfNeeded() }
        shoot(window, "league-16704-1-before")
        server.play(try game(liveGame, "live", score: 62))
        let control = try XCTUnwrap(refreshControl(under: window), "My Stuff offers a pull")
        control.sendActions(for: .valueChanged)
        await wait { self.score(page) == 62 }
        XCTAssertEqual(score(page), 62)
        XCTAssertFalse(page.loading)
        for _ in 0..<30 { try? await Task.sleep(for: .milliseconds(50)); window.layoutIfNeeded() }
        shoot(window, "league-16704-2-after")
    }

    /// Scratch only: a picture for the pull request.
    private func shoot(_ window: UIWindow, _ name: String) {
        guard let dir = ProcessInfo.processInfo.environment["PINNED_GAME_16702_DIR"], !dir.isEmpty else { return }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2
        let image = UIGraphicsImageRenderer(size: window.bounds.size, format: format).image { _ in
            _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        try? image.pngData()?.write(to: URL(fileURLWithPath: dir).appendingPathComponent(name + ".png"))
    }

    private func refreshControl(under view: UIView) -> UIRefreshControl? {
        if let control = (view as? UIScrollView)?.refreshControl { return control }
        for child in view.subviews {
            if let control = refreshControl(under: child) { return control }
        }
        return nil
    }
}
