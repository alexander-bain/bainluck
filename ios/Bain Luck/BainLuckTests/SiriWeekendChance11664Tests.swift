import XCTest
@testable import Bain_Luck

/// #11664: Siri resolves a supported team + "this weekend" request to the
/// dated weekend game in Pacific time (`America/Los_Angeles`), matching the
/// detail page probability/verdict rules and canonical `/events/<id>` routing.
@MainActor
final class SiriWeekendChance11664Tests: XCTestCase {
    private let pacific = TimeZone(identifier: "America/Los_Angeles")!
    private lazy var formatter: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    // MARK: - Spoken aliases & phrase detection

    func testSpokenAliasMatchesPats() {
        XCTAssertEqual(TeamQuery208B.match("the Pats this weekend").map(\.nickname), ["Patriots"])
        XCTAssertEqual(TeamQuery208B.match("Celtics this weekend").map(\.nickname), ["Celtics"])
    }

    func testRequestsWeekendMatchesWeekendPhrasesWithoutFalsePositives() {
        XCTAssertTrue(WeekendWindow11664.requestsWeekend("Ask Bain Luck about the Patriots this weekend"))
        XCTAssertTrue(WeekendWindow11664.requestsWeekend("weekend game?"))
        XCTAssertFalse(WeekendWindow11664.requestsWeekend("Ask Bain Luck about the Patriots"))
        XCTAssertFalse(WeekendWindow11664.requestsWeekend("Patriots game tonight"))
    }

    // MARK: - Pacific Friday-through-Sunday window & DST boundaries

    func testWeekendWindowCoversFridayThroughSundayAcrossAllWeekdaysAndExcludesMondayMidnight() throws {
        // Mon 2026-11-09 10:00 PT -> Fri 2026-11-13 00:00 PT ..< Mon 2026-11-16 00:00 PT
        let expectedStart = try XCTUnwrap(formatter.date(from: "2026-11-13T08:00:00Z"))
        let expectedEnd = try XCTUnwrap(formatter.date(from: "2026-11-16T08:00:00Z"))
        for stamp in [
            "2026-11-09T18:00:00Z", // Monday morning PT
            "2026-11-11T20:00:00Z", // Wednesday afternoon PT
            "2026-11-13T07:59:59Z", // Thursday 23:59:59 PT
            "2026-11-13T08:00:00Z", // Friday 00:00:00 PT (now in weekend)
            "2026-11-14T22:00:00Z", // Saturday afternoon PT
            "2026-11-16T07:59:59Z", // Sunday 23:59:59 PT
        ] {
            let now = try XCTUnwrap(formatter.date(from: stamp))
            let window = WeekendWindow11664.window(at: now, timeZone: pacific)
            XCTAssertEqual(window.start, expectedStart, "Start mismatch at \(stamp)")
            XCTAssertEqual(window.end, expectedEnd, "End mismatch at \(stamp)")
        }

        XCTAssertTrue(WeekendWindow11664.contains(expectedStart, in: DateInterval(start: expectedStart, end: expectedEnd)))
        XCTAssertFalse(WeekendWindow11664.contains(expectedEnd, in: DateInterval(start: expectedStart, end: expectedEnd)),
                       "Monday 00:00 PT belongs to the following week, not this weekend")
    }

    func testWeekendWindowPreservesThreeCalendarDaysAcrossFallBackDST() throws {
        // Fall-back Sunday is 2026-11-01 PT (PDT -07 -> PST -08 at 02:00).
        // Fri 2026-10-30 00:00 PDT = 07:00Z; Mon 2026-11-02 00:00 PST = 08:00Z (73 hours, 3 calendar days).
        let wed = try XCTUnwrap(formatter.date(from: "2026-10-28T19:00:00Z"))
        let window = WeekendWindow11664.window(at: wed, timeZone: pacific)
        XCTAssertEqual(window.start, formatter.date(from: "2026-10-30T07:00:00Z"))
        XCTAssertEqual(window.end, formatter.date(from: "2026-11-02T08:00:00Z"))
        XCTAssertEqual(window.duration, 73 * 3_600, accuracy: 0.1)
    }

    // MARK: - Selection rules

    func testSelectsWeekendGameOverSoonerThursdayGameAndIgnoresMondayAndNextWeek() throws {
        let now = try XCTUnwrap(formatter.date(from: "2026-11-11T18:00:00Z")) // Wed 10:00 PT
        let window = WeekendWindow11664.window(at: now, timeZone: pacific)
        let games = try Self.events([
            (10, "New England Patriots", "Buffalo Bills", "scheduled", "2026-11-13T01:15:00Z", false, nil), // Thu 5:15 PM PT
            (11, "New England Patriots", "Detroit Lions", "scheduled", "2026-11-15T18:00:00Z", false, nil), // Sun 10:00 AM PT
            (12, "Miami Dolphins", "New England Patriots", "scheduled", "2026-11-17T01:15:00Z", false, nil), // Mon 5:15 PM PT
            (13, "New York Jets", "New England Patriots", "scheduled", "2026-11-22T18:00:00Z", false, nil), // Next Sun
        ])
        let res = WeekendGamePick11664.resolve(team: "New England Patriots", games: games, window: window, now: now)
        guard case .one(let chosen) = res else {
            return XCTFail("Expected single Sunday weekend game, got \(res)")
        }
        XCTAssertEqual(chosen.id, 11)
    }

    func testPostponedCancelledAndTbdWeekendGamesAreExcludedAndByeWeekReportsHonestNoGame() throws {
        let now = try XCTUnwrap(formatter.date(from: "2026-11-11T18:00:00Z"))
        let window = WeekendWindow11664.window(at: now, timeZone: pacific)
        let games = try Self.events([
            (20, "New England Patriots", "Detroit Lions", "postponed", "2026-11-15T18:00:00Z", false, nil),
            (21, "New England Patriots", "Chicago Bears", "suspended", "2026-11-14T20:00:00Z", false, "Canceled"),
            (22, "New England Patriots", "Green Bay Packers", "scheduled", "2026-11-15T20:00:00Z", true, nil), // TBD date
            (23, "Buffalo Bills", "New England Patriots", "scheduled", "2026-11-17T01:15:00Z", false, nil), // Monday
        ])
        let res = WeekendGamePick11664.resolve(team: "New England Patriots", games: games, window: window, now: now)
        guard case .noGame(let next) = res else {
            return XCTFail("Expected .noGame on bye/postponed weekend, got \(res)")
        }
        XCTAssertEqual(next?.id, 23)
        let noGameText = WeekendChanceAnswer11664.noGame(team: "New England Patriots", next: next, timeZone: pacific)
        XCTAssertTrue(noGameText.contains("have no game this weekend"), noGameText)
        XCTAssertTrue(noGameText.contains("Monday, Nov 16"), noGameText)
        XCTAssertTrue(noGameText.contains("New England Patriots vs Buffalo Bills"), noGameText)

        let emptyText = WeekendChanceAnswer11664.noGame(team: "New England Patriots", next: nil, timeZone: pacific)
        XCTAssertEqual(emptyText, "The New England Patriots have no game this weekend, and Bain Luck has no upcoming game listed.")
    }

    func testMultipleWeekendGamesReturnSeveralSortedLiveThenUpcoming() throws {
        let now = try XCTUnwrap(formatter.date(from: "2026-11-14T02:30:00Z")) // Fri evening PT
        let window = WeekendWindow11664.window(at: now, timeZone: pacific)
        let games = try Self.events([
            (31, "Boston Celtics", "Miami Heat", "scheduled", "2026-11-16T00:00:00Z", false, nil), // Sun afternoon
            (32, "Los Angeles Lakers", "Boston Celtics", "live", "2026-11-14T02:00:00Z", false, nil), // Fri night live
        ])
        let res = WeekendGamePick11664.resolve(team: "Boston Celtics", games: games, window: window, now: now)
        guard case .several(let candidates) = res else {
            return XCTFail("Expected .several for 2 weekend games, got \(res)")
        }
        XCTAssertEqual(candidates.map(\.id), [32, 31])
    }

    // MARK: - Detail parity & canonical routing

    func testWeekendAnswerCarriesResolvedDateAndMatchesDetailProbabilityAndSettledVerdict() throws {
        let now = try XCTUnwrap(formatter.date(from: "2026-11-15T17:00:00Z"))
        let upcoming = try Self.detail("""
        {"id":40,"home_team":"Detroit Lions","away_team":"New England Patriots","status":"scheduled",
         "commence_time":"2026-11-15T21:25:00Z","sport":"americanfootball_nfl",
         "current_odds":{"home_probability":0.583,"away_probability":0.417},
         "hero_probability_observed_at":"2026-11-15T16:58:00Z"}
        """)
        let expectedBase = ProbabilityAnswer10873.gameBothSides(upcoming, now: now)
        let weekend = WeekendChanceAnswer11664.game(upcoming, now: now, timeZone: pacific)
        XCTAssertEqual(weekend.kind, expectedBase.kind)
        XCTAssertEqual(weekend.figures, expectedBase.figures)
        XCTAssertEqual(weekend.text, "This weekend (Sunday, Nov 15): " + expectedBase.text)
        XCTAssertTrue(weekend.text.contains("42%"), weekend.text)
        XCTAssertTrue(weekend.text.contains("58%"), weekend.text)

        let finished = try Self.detail("""
        {"id":41,"home_team":"Kansas City Chiefs","away_team":"Denver Broncos","status":"completed",
         "commence_time":"2026-11-15T18:00:00Z","home_score":24,"away_score":17,"hero_settled_result":"home"}
        """)
        let finishedWeekend = WeekendChanceAnswer11664.game(finished, now: now, timeZone: pacific)
        XCTAssertEqual(finishedWeekend.kind, .result)
        XCTAssertEqual(finishedWeekend.text, "This weekend (Sunday, Nov 15): " + ProbabilityAnswer10873.gameBothSides(finished, now: now).text)
        XCTAssertEqual(GameOrMarketCatalog10873.entity(from: upcoming).link, IntentLinks10873.event(id: 40))
    }

    // MARK: - Shortcuts wiring & tip usage contract

    func testWeekendIntentIsRegisteredInShortcutsMarksTipUsedAndOpensEventViaCanonicalIntent() throws {
        let shortcuts = try String(contentsOf: Self.repoFile("Bain Luck/Intents/BainLuckIntents10873.swift"), encoding: .utf8)
        XCTAssertTrue(shortcuts.contains("intent: TeamWeekendChanceIntent11664()"))
        XCTAssertTrue(shortcuts.contains(#""Ask \(.applicationName) about the \(\.$team) this weekend""#))
        XCTAssertTrue(shortcuts.contains(#""Ask \(.applicationName) if the \(\.$team) win this weekend""#))

        let weekendSource = try String(contentsOf: Self.repoFile("Bain Luck/Intents/WeekendChance11664.swift"), encoding: .utf8)
        XCTAssertTrue(weekendSource.contains("SiriProbabilityTipRule12315.markUsed()"))
        XCTAssertTrue(weekendSource.contains("OpenGameOrMarketIntent10873"))
    }

    @MainActor
    func testSharedSearchKeepsWeekendMarketsAfterWeekendGamesWhenNoTeamIsNamed() async throws {
        // Friday Nov 13, 2026 10:00 AM PT -> weekend [Fri Nov 13 00:00 PT ..< Mon Nov 16 00:00 PT).
        let fridayMorning = Date(timeIntervalSince1970: 1_794_592_800)

        let mixedPayload = """
        {
          "query": "opening weekend",
          "teams": [],
          "results": [
            {"id": 41, "home_team": "Eagles", "away_team": "Commanders", "status": "scheduled", "commence_time": "2026-11-12T20:15:00-05:00"},
            {"id": 40, "home_team": "Bears", "away_team": "Packers", "status": "scheduled", "commence_time": "2026-11-15T18:00:00Z"}
          ],
          "futures": [
            {"id": 901, "name": "Film X opening weekend box office", "status": "open", "category": "culture"}
          ]
        }
        """
        let mixedResponse = try Self.decoder().decode(SearchResponse.self, from: Data(mixedPayload.utf8))
        let mixedEntities = try await GameOrMarketCatalog10873.search(
            "opening weekend",
            now: fridayMorning,
            responseFetcher: { _ in mixedResponse }
        )
        XCTAssertEqual(mixedEntities.map(\.id), ["game-40", "market-901"])

        let marketOnlyPayload = """
        {
          "query": "opening weekend",
          "teams": [],
          "results": [],
          "futures": [
            {"id": 902, "name": "Box office opening weekend record", "status": "open", "category": "culture"}
          ]
        }
        """
        let marketOnlyResponse = try Self.decoder().decode(SearchResponse.self, from: Data(marketOnlyPayload.utf8))
        let marketOnlyEntities = try await GameOrMarketCatalog10873.search(
            "opening weekend",
            now: fridayMorning,
            responseFetcher: { _ in marketOnlyResponse }
        )
        XCTAssertEqual(marketOnlyEntities.map(\.id), ["market-902"])
    }

    // MARK: - Fixtures

    private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private static func events(
        _ rows: [(Int, String, String, String, String, Bool, String?)]
    ) throws -> [SearchEvent] {
        let items = rows.map { id, home, away, status, stamp, tbd, period in
            let espn = period.map { #","espn":{"period":"\#($0)"}"# } ?? ""
            return """
            {"id":\(id),"home_team":"\(home)","away_team":"\(away)","status":"\(status)","commence_time":"\(stamp)","start_is_tbd":\(tbd)\(espn)}
            """
        }.joined(separator: ",")
        let payload = #"{"query":"Patriots","results":[\#(items)],"futures":[]}"#
        return try decoder().decode(SearchResponse.self, from: Data(payload.utf8)).results
    }

    private static func detail(_ json: String) throws -> EventDetail {
        try decoder().decode(EventDetail.self, from: Data(json.utf8))
    }

    private static func repoFile(_ relativePath: String) -> URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent(relativePath)
    }
}
