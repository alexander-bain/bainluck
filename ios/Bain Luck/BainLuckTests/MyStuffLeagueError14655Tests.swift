import XCTest
@testable import Bain_Luck

@MainActor
final class MyStuffLeagueError14655Tests: XCTestCase {
    private struct SimulatedFailure: Error {}

    private func makeIsolatedDefaults() -> UserDefaults {
        let suiteName = "MyStuffLeagueError14655Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        return defaults
    }

    private func makeEmptyMarkets(sportKey: String = "basketball_nba") -> LeagueMarketsResponse {
        LeagueMarketsResponse(
            sportKey: sportKey,
            sections: [:],
            totalMarkets: 0,
            droppedMarkets: 0,
            upcomingGames: [],
            recentResults: []
        )
    }

    private func makeEmptyGrid(slug: String = "nba", name: String = "NBA") throws -> ChampionshipGridResponse {
        let json = """
        {
          "league": "\(slug)",
          "name": "\(name)",
          "season": "2026",
          "columns": [],
          "teams": [],
          "grouped_teams": null,
          "movers": [],
          "team_count": 0,
          "last_updated": null,
          "sources_available": [],
          "championship_market_id": null
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(ChampionshipGridResponse.self, from: Data(json.utf8))
    }

    private func makeEmptyFeed() throws -> FeedResponse {
        let json = """
        {
          "items": [],
          "total": 0,
          "limit": 12,
          "offset": 0,
          "has_more": false
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(FeedResponse.self, from: Data(json.utf8))
    }

    func testHealthyEmptyGridDoesNotMaskFailedLeagueMarketsRead() async throws {
        let nba = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")
        let emptyGrid = try makeEmptyGrid()
        let emptyFeed = try makeEmptyFeed()

        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            nba,
            fetchMarkets: { _ in throw SimulatedFailure() },
            fetchGrid: { _ in emptyGrid }
        )

        XCTAssertTrue(pack.didFail, "Healthy empty grid response must not mask a failed league markets read")

        let vm = MyStuffLandingViewModel295A(
            defaults: makeIsolatedDefaults(),
            singleSubjectHydrator: { subject in
                await MyStuffLandingViewModel295A.hydrateLeagueSubject(
                    subject,
                    fetchMarkets: { _ in throw SimulatedFailure() },
                    fetchGrid: { _ in emptyGrid }
                )
            },
            discoverFetcher: { emptyFeed },
            coldOpenSettleWindow: 0
        )

        await vm.refresh(
            followedSubjects: [nba],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )

        XCTAssertTrue(vm.loadFailed, "Failed league markets beside healthy empty grid must surface loadFailed")
    }

    func testHealthyEmptyMarketsDoNotMaskFailedChampionshipGridRead() async throws {
        let nba = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")
        let emptyMarkets = makeEmptyMarkets()
        let emptyFeed = try makeEmptyFeed()

        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            nba,
            fetchMarkets: { _ in emptyMarkets },
            fetchGrid: { _ in throw APIError.httpError(statusCode: 500, body: nil) }
        )

        XCTAssertTrue(pack.didFail, "Healthy empty league markets response must not mask a failed grid read")

        let vm = MyStuffLandingViewModel295A(
            defaults: makeIsolatedDefaults(),
            singleSubjectHydrator: { subject in
                await MyStuffLandingViewModel295A.hydrateLeagueSubject(
                    subject,
                    fetchMarkets: { _ in emptyMarkets },
                    fetchGrid: { _ in throw APIError.httpError(statusCode: 500, body: nil) }
                )
            },
            discoverFetcher: { emptyFeed },
            coldOpenSettleWindow: 0
        )

        await vm.refresh(
            followedSubjects: [nba],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )

        XCTAssertTrue(vm.loadFailed, "Failed grid read beside healthy empty markets must surface loadFailed")
    }

    func testBothHealthyEmptyLeavesPackCleanAndDoesNotSetLoadFailed() async throws {
        let nba = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")
        let emptyMarkets = makeEmptyMarkets()
        let emptyGrid = try makeEmptyGrid()
        let emptyFeed = try makeEmptyFeed()

        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            nba,
            fetchMarkets: { _ in emptyMarkets },
            fetchGrid: { _ in emptyGrid }
        )

        XCTAssertFalse(pack.didFail)

        let vm = MyStuffLandingViewModel295A(
            defaults: makeIsolatedDefaults(),
            singleSubjectHydrator: { subject in
                await MyStuffLandingViewModel295A.hydrateLeagueSubject(
                    subject,
                    fetchMarkets: { _ in emptyMarkets },
                    fetchGrid: { _ in emptyGrid }
                )
            },
            discoverFetcher: { emptyFeed },
            coldOpenSettleWindow: 0
        )

        await vm.refresh(
            followedSubjects: [nba],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )

        XCTAssertFalse(vm.loadFailed, "Genuine empty league responses must not trigger loadFailed")
    }

    func testMissingPlayoffsGrid404WithHealthyEmptyMarketsIsNotAFailure() async {
        let mma = FollowedSubject295A.league(slug: "mma", sportKey: "mma_mixed_martial_arts", name: "MMA")
        let emptyMarkets = makeEmptyMarkets(sportKey: "mma_mixed_martial_arts")

        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            mma,
            fetchMarkets: { _ in emptyMarkets },
            fetchGrid: { _ in throw APIError.httpError(statusCode: 404, body: nil) }
        )

        XCTAssertFalse(pack.didFail, "Leagues without a playoffs grid (404) must not mark the hydration failed")
    }

    func testCancellationDoesNotMarkLeagueHydrationAsFailed() async {
        let nba = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")

        let pack = await MyStuffLandingViewModel295A.hydrateLeagueSubject(
            nba,
            fetchMarkets: { _ in throw CancellationError() },
            fetchGrid: { _ in throw URLError(.cancelled) }
        )

        XCTAssertFalse(pack.didFail, "Cancellation errors must not mark the league hydration as failed")
    }
}
