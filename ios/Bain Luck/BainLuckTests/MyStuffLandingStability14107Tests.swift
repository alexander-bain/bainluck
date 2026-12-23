import Combine
import Foundation
import XCTest
@testable import Bain_Luck

/// Regression & behavioral guards for `#14107` (My Stuff landing cold open):
/// 1. Single-settle cold open within `<= 1s` of first content (no post-settle shifts).
/// 2. Zero false sign-in card during auth restore, zero false `"Couldn't load"` flash on cancellation.
/// 3. 6-hour bound past listed start for result-less `suspended` rows (Alex ruling A: omit from My Stuff landing); `#9265` authority stoppages leave Live & Paused immediately.
/// 4. Followed live game sorts FIRST in section 1 (`live` before recent `< 6h` `suspended`), returning signed-in load key reacts when `isAuthenticated` flips with pre-seeded `activeFeedUserId`, teams past index 8 are never dropped, and Discover matches promote out of section 4.
/// 5. Colliding team chips append short sport names (`Stanford Cardinal · NCAAF / NCAAB / WNCAAB`).
@MainActor
final class MyStuffLandingStability14107Tests: XCTestCase {

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "MyStuffLandingStability14107.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    private func decodeEvent(_ json: String) throws -> FeedEventData {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedEventData.self, from: Data(json.utf8))
    }

    nonisolated private static func decodeFeedResponse(_ json: String) throws -> FeedResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FeedResponse.self, from: Data(json.utf8))
    }

    // MARK: - 1. Single-Settle Within <= 1s Budget

    func testColdOpenSettlesWithinBudgetAndPublishesLiveEventsOnce() async throws {
        let defaults = makeIsolatedDefaults()
        let now = ISO8601DateFormatter().date(from: "2026-12-01T01:30:00Z")!

        let liveCeltics = try decodeEvent("""
        {
          "id": 15356451,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Boston Celtics",
          "home_team": "Dallas Mavericks",
          "commence_time": "2026-12-01T01:00:00Z",
          "status": "live",
          "home_score": 52,
          "away_score": 68,
          "current_odds": {"away_probability": 0.78, "home_probability": 0.22}
        }
        """)
        let upcomingGame = try decodeEvent("""
        {
          "id": 15356999,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "away_team": "Boston Celtics",
          "home_team": "Charlotte Hornets",
          "commence_time": "2026-12-03T00:30:00Z",
          "status": "scheduled",
          "current_odds": {"away_probability": 0.72, "home_probability": 0.28}
        }
        """)
        let discoverFeed = try Self.decodeFeedResponse(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#)

        let fastTeam = FollowedSubject295A.team(slug: "fast-team", teamId: 100, name: "Boston Celtics", sportKey: "basketball_nba")
        let slowTeam = FollowedSubject295A.team(slug: "slow-team", teamId: 999, name: "Slow Team", sportKey: "basketball_wncaab")

        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { subject in
                if subject.slug == "slow-team" {
                    try? await Task.sleep(for: .seconds(5))
                    return MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(upcomingGame, true)])
                }
                return MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(liveCeltics, true)])
            },
            discoverFetcher: { discoverFeed },
            nowProvider: { now },
            coldOpenSettleWindow: 0.12
        )

        var livePublications = 0
        var cancellables: Set<AnyCancellable> = []
        vm.$liveEvents
            .dropFirst()
            .sink { events in
                if !events.isEmpty { livePublications += 1 }
            }
            .store(in: &cancellables)

        let startedAt = Date()
        await vm.refresh(
            followedSubjects: [fastTeam, slowTeam],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )
        let elapsed = Date().timeIntervalSince(startedAt)

        XCTAssertLessThan(elapsed, 0.8, "Slow tail request must settle at the cold-open budget instead of holding load for 5s")
        XCTAssertEqual(livePublications, 1, "Live section must publish cleanly in a single settle")
        XCTAssertEqual(vm.liveEvents.map(\.event.id), [15356451])
        XCTAssertTrue(vm.nextEvents.isEmpty, "Tail slow subject cancelled at settle budget must not mutate settled sections")
        XCTAssertFalse(vm.loading)
        XCTAssertFalse(vm.loadFailed)
        XCTAssertTrue(vm.hasSettledInitialLoad)
    }

    // MARK: - 2. False Banner Guards

    func testSignInCardWithheldWhileAuthIsLoadingAndCancellationDoesNotFlashError() async throws {
        XCTAssertFalse(MyStuffView.showsEarnedSignInCard(isLoading: true, isAuthenticated: false))
        XCTAssertFalse(MyStuffView.showsEarnedSignInCard(isLoading: true, isAuthenticated: true))
        XCTAssertFalse(MyStuffView.showsEarnedSignInCard(isLoading: false, isAuthenticated: true))
        XCTAssertTrue(MyStuffView.showsEarnedSignInCard(isLoading: false, isAuthenticated: false))

        let defaults = makeIsolatedDefaults()
        let emptyDiscover = try Self.decodeFeedResponse(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#)
        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in
                try? await Task.sleep(for: .seconds(5))
                return MyStuffLandingViewModel295A.HydratedSubjectPack()
            },
            discoverFetcher: {
                try await Task.sleep(for: .seconds(5))
                return emptyDiscover
            }
        )

        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 100, name: "Boston Celtics", sportKey: "basketball_nba")
        let task = Task {
            await vm.refresh(
                followedSubjects: [celtics],
                savedPins: [],
                pinContent: [:],
                signedInItems: [],
                signedInTeamFutures: nil
            )
        }
        try? await Task.sleep(for: .milliseconds(30))
        task.cancel()
        await task.value

        XCTAssertFalse(vm.loadFailed, "Cancelling an in-flight refresh must never flash 'Couldn't load your stuff'")
    }

    // MARK: - 3. 6-Hour Suspended Bound + Alex Ruling A + #9265 Authority Stoppages

    func testSuspendedSixHourBoundAndAuthorityStoppages() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-01T01:42:00Z")!
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds, 6 * 3600)

        // 1h past start, no result -> still plausible stoppage -> stays in Live & Paused
        let recentPaused = try decodeEvent("""
        {
          "id": 9141071,
          "sport": "basketball_wncaab",
          "home_team": "Team A",
          "away_team": "Team B",
          "commence_time": "2026-12-01T00:42:00Z",
          "status": "suspended"
        }
        """)
        // 6h + 1m past start, scoreless -> aged out -> omitted from My Stuff landing (Alex ruling A)
        let justExpiredSuspended = try decodeEvent("""
        {
          "id": 9141072,
          "sport": "basketball_wncaab",
          "home_team": "Team C",
          "away_team": "Team D",
          "commence_time": "2026-11-30T19:41:00Z",
          "status": "suspended"
        }
        """)
        // 2 days past start with partial score -> still suspended with no result -> omitted (Alex ruling A)
        let twoDaysOldWithScore = try decodeEvent("""
        {
          "id": 15349218,
          "sport": "basketball_wncaab",
          "home_team": "Arkansas State Red Wolves",
          "away_team": "Central Arkansas Bears",
          "commence_time": "2026-11-29T21:30:00Z",
          "status": "suspended",
          "home_score": 50,
          "away_score": 55
        }
        """)
        // Explicit authority stoppage ("Postponed") leaves Live & Paused cleanly (#9265)
        let postponedEvent = try decodeEvent("""
        {
          "id": 9141073,
          "sport": "baseball_mlb",
          "home_team": "Yankees",
          "away_team": "Orioles",
          "commence_time": "2026-12-01T00:05:00Z",
          "status": "suspended",
          "espn": {"period": "Postponed"}
        }
        """)

        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: recentPaused, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: justExpiredSuspended, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: twoDaysOldWithScore, now: now))
        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: postponedEvent, now: now))
        XCTAssertEqual(EventState.section(of: postponedEvent, now: now), .finished)

        let defaults = makeIsolatedDefaults()
        let emptyDiscover = try Self.decodeFeedResponse(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#)
        let wbbTeam = FollowedSubject295A.team(slug: "stanford-wbb", teamId: 2394, name: "Stanford Cardinal", sportKey: "basketball_wncaab")

        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in
                [MyStuffLandingViewModel295A.HydratedSubjectPack(events: [
                    (recentPaused, false),
                    (justExpiredSuspended, false),
                    (twoDaysOldWithScore, false),
                    (postponedEvent, false),
                ])]
            },
            discoverFetcher: { emptyDiscover },
            nowProvider: { now }
        )

        await vm.refresh(
            followedSubjects: [wbbTeam],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )

        XCTAssertEqual(vm.liveEvents.map(\.event.id), [9141071], "Only the recent (<6h) suspended game belongs in Live & Paused")
        let movedIds = vm.movedEntries.compactMap { entry -> Int? in
            if case .event(let ev, _) = entry.payload { return ev.id }
            return nil
        }
        XCTAssertEqual(movedIds, [9141073], "Aged-out result-less suspended rows stay off Moved/Finished on My Stuff landing (Decision 515: A)")
        XCTAssertTrue(vm.nextEvents.isEmpty)
    }

    func testPerSportSuspendedBoundKeepsOvernightAndMultiDayMatchesInLiveHeader() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-03T01:42:00Z")!

        // #14177 (Decision 520: A): silent bounds match SPORT_MAX_DURATIONS (+ 132h cricket Test / 108h golf);
        // source-stoppage bounds keep 30h tennis and 12h other cricket only when a source word is present.
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "basketball_wncaab"), 3.5 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "cricket_test_match"), 132 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "cricket_odi"), 4 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "cricket_odi", authorityPeriod: "Rain Delay"), 12 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "golf_pga"), 108 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "tennis_atp_us_open"), 6 * 3600)
        XCTAssertEqual(EventState.suspendedLiveBoundSeconds(for: "tennis_atp_us_open", authorityPeriod: "Suspended - Darkness"), 30 * 3600)

        // Two-day-old basketball game (48h) leaves Live & Paused and is omitted from My Stuff landing.
        let twoDayOldBasketball = try decodeEvent("""
        {
          "id": 9141081,
          "sport": "basketball_wncaab",
          "home_team": "Team Basketball Home",
          "away_team": "Team Basketball Away",
          "commence_time": "2026-12-01T01:42:00Z",
          "status": "suspended"
        }
        """)
        // Day-3 cricket Test match (72h past start, paused overnight at stumps) stays in Live & Paused.
        let dayThreeTestMatch = try decodeEvent("""
        {
          "id": 9141082,
          "sport": "cricket_test_match",
          "home_team": "Australia",
          "away_team": "India",
          "commence_time": "2026-11-30T01:42:00Z",
          "status": "suspended"
        }
        """)
        // Past 5.5-day bound (144h / 6 days) cricket Test match ages out.
        let weekOldTestMatch = try decodeEvent("""
        {
          "id": 9141083,
          "sport": "cricket_test_match",
          "home_team": "England",
          "away_team": "New Zealand",
          "commence_time": "2026-11-27T01:42:00Z",
          "status": "suspended"
        }
        """)
        // Overnight paused golf event (20h) stays; 5-day-old (120h) leaves.
        let overnightGolf = try decodeEvent("""
        {
          "id": 9141084,
          "sport": "golf_pga",
          "home_team": "Player One",
          "away_team": "Player Two",
          "commence_time": "2026-12-02T05:42:00Z",
          "status": "suspended"
        }
        """)
        let fiveDayOldGolf = try decodeEvent("""
        {
          "id": 9141085,
          "sport": "golf_pga",
          "home_team": "Player Three",
          "away_team": "Player Four",
          "commence_time": "2026-11-28T01:42:00Z",
          "status": "suspended"
        }
        """)
        // Overnight held-over tennis match WITH source stoppage (18h) stays under Rule 5; silent 18h leaves at 6h.
        let heldOverTennis = try decodeEvent("""
        {
          "id": 9141086,
          "sport": "tennis_atp_us_open",
          "home_team": "Alcaraz",
          "away_team": "Sinner",
          "commence_time": "2026-12-02T07:42:00Z",
          "status": "suspended",
          "espn": {"period": "Suspended - Darkness"}
        }
        """)
        let twoDayOldTennis = try decodeEvent("""
        {
          "id": 9141087,
          "sport": "tennis_atp_us_open",
          "home_team": "Player A",
          "away_team": "Player B",
          "commence_time": "2026-12-01T01:42:00Z",
          "status": "suspended"
        }
        """)

        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: twoDayOldBasketball, now: now))
        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: dayThreeTestMatch, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: weekOldTestMatch, now: now))
        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: overnightGolf, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: fiveDayOldGolf, now: now))
        XCTAssertFalse(EventState.isAgedOutSuspendedWithoutResult(of: heldOverTennis, now: now))
        XCTAssertTrue(EventState.isAgedOutSuspendedWithoutResult(of: twoDayOldTennis, now: now))

        let defaults = makeIsolatedDefaults()
        let emptyDiscover = try Self.decodeFeedResponse(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#)
        let followedCricket = FollowedSubject295A.team(slug: "australia-test", teamId: 99001, name: "Australia", sportKey: "cricket_test_match")

        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { _ in
                [MyStuffLandingViewModel295A.HydratedSubjectPack(events: [
                    (twoDayOldBasketball, false),
                    (dayThreeTestMatch, false),
                    (weekOldTestMatch, false),
                    (overnightGolf, false),
                    (fiveDayOldGolf, false),
                    (heldOverTennis, false),
                    (twoDayOldTennis, false),
                ])]
            },
            discoverFetcher: { emptyDiscover },
            nowProvider: { now }
        )

        await vm.refresh(
            followedSubjects: [followedCricket],
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )

        XCTAssertEqual(
            Set(vm.liveEvents.map(\.event.id)),
            Set([9141082, 9141084, 9141086]),
            "Day-3 cricket Test match, overnight golf, and overnight held-over tennis remain in Live & Paused; 2-day basketball and expired multi-day rows leave"
        )
        XCTAssertTrue(vm.movedEntries.isEmpty)
        XCTAssertTrue(vm.nextEvents.isEmpty)
    }

    // MARK: - 4. Followed Live Game First (15356451 Class) & >8 Subjects

    func testSignedInKeyReactAndLiveGameSortsFirstEvenPastEightFollowedTeams() async throws {
        // Pre-seeded `activeFeedUserId` stays identical while `isAuthenticated` flips false -> true on restore.
        let beforeRestore = MyStuffView.signedInLoadTaskKey(isAuthenticated: false, activeFeedUserId: "42")
        let afterRestore = MyStuffView.signedInLoadTaskKey(isAuthenticated: true, activeFeedUserId: "42")
        XCTAssertNotEqual(beforeRestore, afterRestore)

        let now = ISO8601DateFormatter().date(from: "2026-12-01T01:42:00Z")!
        let recentPausedWBB = try decodeEvent("""
        {
          "id": 9141080,
          "sport": "basketball_wncaab",
          "home_team": "Stanford Cardinal",
          "away_team": "Oregon Ducks",
          "commence_time": "2026-12-01T00:00:00Z",
          "status": "suspended"
        }
        """)
        let liveCeltics = try decodeEvent("""
        {
          "id": 15356451,
          "sport": "basketball_nba",
          "away_team": "Boston Celtics",
          "home_team": "Dallas Mavericks",
          "commence_time": "2026-12-01T01:00:00Z",
          "status": "live",
          "away_team_data": {"team_id": 100, "slug": "boston-celtics"}
        }
        """)

        // Build 10 followed teams where Celtics is index 9 (beyond old .prefix(8)), plus server-covered skip check.
        var subjects = (0..<9).map { idx in
            FollowedSubject295A.team(slug: "other-\(idx)", teamId: 700 + idx, name: "Other \(idx)", sportKey: "basketball_nba")
        }
        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 100, name: "Boston Celtics", sportKey: "basketball_nba")
        subjects.append(celtics)

        // Part A: Celtics arrives on Discover while team hydrations only return the <6h paused game -> Celtics promotes out of Discover and sorts FIRST in Live!
        let discoverWithCeltics = try Self.decodeFeedResponse("""
        {
          "items": [
            {
              "type": "event",
              "score": 95.0,
              "data": {
                "id": 15356451,
                "sport": "basketball_nba",
                "away_team": "Boston Celtics",
                "home_team": "Dallas Mavericks",
                "commence_time": "2026-12-01T01:00:00Z",
                "status": "live",
                "away_team_data": {"team_id": 100, "slug": "boston-celtics"}
              }
            }
          ],
          "total": 1, "limit": 12, "offset": 0, "has_more": false
        }
        """)

        let defaults = makeIsolatedDefaults()
        var hydratedCountWhenSignedInFeedLoaded = 0
        let wbbStanford = FollowedSubject295A.team(slug: "stanford-cardinal-wbb", teamId: 2394, name: "Stanford Cardinal", sportKey: "basketball_wncaab")

        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            subjectHydrator: { hydrated in
                hydratedCountWhenSignedInFeedLoaded = hydrated.count
                XCTAssertEqual(hydrated.map(\.slug), ["stanford-cardinal-wbb"], "Server-covered Tier 1/2 teams should not re-fetch /api/teams/{slug} once signed-in feed loaded")
                return [MyStuffLandingViewModel295A.HydratedSubjectPack(events: [(recentPausedWBB, false)])]
            },
            discoverFetcher: { discoverWithCeltics },
            nowProvider: { now }
        )

        await vm.refresh(
            followedSubjects: [wbbStanford] + subjects,
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil,
            signedInFeedLoaded: true
        )

        XCTAssertEqual(hydratedCountWhenSignedInFeedLoaded, 1)
        XCTAssertEqual(vm.liveEvents.map(\.event.id), [15356451, 9141080], "Followed live game must appear FIRST in section 1 ahead of paused games")
        XCTAssertTrue(vm.discoverItems.isEmpty, "Promoted followed game must not duplicate inside From Discover")

        // Also check direct signedInItems delivery when Celtics is item in my_teams_only response:
        let signedInFeed = try Self.decodeFeedResponse("""
        {
          "items": [
            {
              "type": "event",
              "score": 99.0,
              "data": {
                "id": 15356451,
                "sport": "basketball_nba",
                "away_team": "Boston Celtics",
                "home_team": "Dallas Mavericks",
                "commence_time": "2026-12-01T01:00:00Z",
                "status": "live",
                "away_team_data": {"team_id": 100, "slug": "boston-celtics"}
              }
            }
          ],
          "total": 1, "limit": 50, "offset": 0, "has_more": false
        }
        """)
        let feedCelticsItem = try XCTUnwrap(signedInFeed.items.first)
        let vmSignedIn = MyStuffLandingViewModel295A(
            defaults: makeIsolatedDefaults(),
            subjectHydrator: { _ in [] },
            discoverFetcher: { try Self.decodeFeedResponse(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#) },
            nowProvider: { now }
        )
        await vmSignedIn.refresh(
            followedSubjects: subjects,
            savedPins: [],
            pinContent: [:],
            signedInItems: [feedCelticsItem],
            signedInTeamFutures: nil,
            signedInFeedLoaded: true
        )
        XCTAssertEqual(vmSignedIn.liveEvents.first?.event.id, 15356451)
    }

    // MARK: - 5. Colliding Chips Carry Sport Name

    func testCollidingChipsDisambiguateWithShortSportNameWhileUniqueChipsStayConcise() {
        let stanfordFB = FollowedSubject295A.team(slug: "stanford-cardinal-fb", teamId: 301, name: "Stanford Cardinal", sportKey: "americanfootball_ncaaf")
        let stanfordMBB = FollowedSubject295A.team(slug: "stanford-cardinal-mbb", teamId: 302, name: "Stanford Cardinal", sportKey: "basketball_ncaab")
        let stanfordWBB = FollowedSubject295A.team(slug: "stanford-cardinal-wbb", teamId: 303, name: "Stanford Cardinal", sportKey: "basketball_wncaab")
        let celtics = FollowedSubject295A.team(slug: "boston-celtics", teamId: 100, name: "Boston Celtics", sportKey: "basketball_nba")

        let all = [stanfordFB, stanfordMBB, stanfordWBB, celtics]

        XCTAssertEqual(MyStuffLandingView295A.disambiguatedChipLabel(for: stanfordFB, in: all), "Stanford Cardinal · NCAAF")
        XCTAssertEqual(MyStuffLandingView295A.disambiguatedChipLabel(for: stanfordMBB, in: all), "Stanford Cardinal · NCAAB")
        XCTAssertEqual(MyStuffLandingView295A.disambiguatedChipLabel(for: stanfordWBB, in: all), "Stanford Cardinal · WNCAAB")
        XCTAssertEqual(MyStuffLandingView295A.disambiguatedChipLabel(for: celtics, in: all), "Boston Celtics")
    }
}
