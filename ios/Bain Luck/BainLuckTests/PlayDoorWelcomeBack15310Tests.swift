import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#15310` — Returning signed-in player sees a short welcome-back Play door with
/// their own on-device stats instead of repeating the first-run onboarding screen,
/// while signed-out players and signed-in players with zero finished games keep `736: C`.
@MainActor
final class PlayDoorWelcomeBack15310Tests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    #if os(iOS)
    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    func testReturningPlayDoorSummaryRequiresFinishedGameAndReadsExistingStats() {
        let suite = "PlayDoorWelcomeBackSummary.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults)
        let vm = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)

        let calendar = Calendar(identifier: .gregorian)
        var comps = DateComponents()
        comps.timeZone = DailyGameReturnPing12619.pacificTimeZone
        comps.year = 2026
        comps.month = 12
        comps.day = 9
        comps.hour = 12
        let dec9 = calendar.date(from: comps)!

        // 0 finished games -> nil summary (keeps 736: C first-run screen).
        XCTAssertEqual(tracker.playedDaysCount(), 0)
        XCTAssertNil(vm.returningPlayDoorSummary(date: dec9, playerGivenName: "Jordan"))

        // Finish 3 days (Dec 7, Dec 8, Dec 9) via existing tracker APIs only.
        tracker.recordPlayedToday(dayPT: "2026-12-07")
        tracker.recordPlayedToday(dayPT: "2026-12-08")
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-09",
                answers: Array(repeating: 55, count: 15),
                timedOutIndices: []
            )
        )

        let summary = vm.returningPlayDoorSummary(date: dec9, playerGivenName: "Jordan")
        XCTAssertEqual(
            summary,
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 3, streakDays: 3)
        )
    }

    #if os(iOS)
    func testSignedOutAndNewSignedInPlayersKeepFirstRunWhileReturningSignedInGetsWelcomeBack() throws {
        let returning = PlayDoorWelcomeBackSummary15310(
            givenName: "Jordan",
            gamesPlayed: 12,
            streakDays: 4
        )
        let syntheticExamples: [GuessFirstScreenExample14966] = [
            GuessFirstScreenExample14966(percent: 18, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
            GuessFirstScreenExample14966(percent: 27, clause: "a mild winter hits the valley", emoji: "❄️"),
            GuessFirstScreenExample14966(percent: 44, clause: "Cedar Valley wins Best Picture", emoji: "🎬"),
        ]

        func renderAndCheck(
            view: PlayDoorView14973<Text, Text, Text>,
            fileName: String?,
            height: CGFloat = 844,
            expected: [String],
            forbidden: [String]
        ) throws {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
            let wrapped = NavigationStack { view }
                .frame(width: 390, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)

            let host = hostForMeasurement(wrapped, at: .large)
            host.safeAreaRegions = []
            host.overrideUserInterfaceStyle = .light
            host.traitOverrides.horizontalSizeClass = .compact

            let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
            let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
            window.frame = bounds
            window.overrideUserInterfaceStyle = .light
            window.rootViewController = host
            window.isHidden = false
            window.makeKeyAndVisible()
            defer {
                window.isHidden = true
                window.rootViewController = nil
            }

            host.view.frame = bounds
            for _ in 0..<8 {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }

            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
                if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                    host.view.layer.render(in: ctx.cgContext)
                }
            }

            if let fileName,
               let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15310_DIR"]
                ?? ProcessInfo.processInfo.environment["EXPORT_15310_DIR"],
               !outRaw.isEmpty,
               let png = image.pngData() {
                let dirURL = URL(fileURLWithPath: outRaw, isDirectory: true)
                try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
                try png.write(to: dirURL.appendingPathComponent(fileName))
            }

            let ellipsisLines = try DailyGameAXTreeCall227.drawnEllipsisLines(
                in: image,
                ignoringLinePrefixes: ["The world thinks there"]
            )
            XCTAssertTrue(ellipsisLines.isEmpty, "Unexpected truncation ellipses in \(fileName ?? "view"): \(ellipsisLines)")

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            for word in expected {
                XCTAssertTrue(strings.localizedCaseInsensitiveContains(word), "Missing '\(word)' in: \(strings)")
            }
            for bad in forbidden {
                XCTAssertFalse(strings.localizedCaseInsensitiveContains(bad), "Forbidden '\(bad)' appeared in: \(strings)")
            }
        }

        // Guard 1: Signed-out player (even with finished local history) keeps 736: C first-run screen.
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: true,
                isSignedIn: false,
                returningSummary: returning,
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            expected: ["Gambling", "A prediction market", "A free daily guessing game", "Play today's game"],
            forbidden: ["Welcome back", "Games played", "Days in a row"]
        )

        // Guard 2: Signed-in player with 0 finished games keeps 736: C first-run screen.
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: false,
                isSignedIn: true,
                returningSummary: nil,
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            expected: ["Gambling", "A prediction market", "A free daily guessing game", "Play today's game"],
            forbidden: ["Welcome back", "Games played", "Days in a row"]
        )

        // Signed-in returning player before today's game -> Welcome back + one Play button.
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: returning,
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: "15310-welcome-back-before-daily-390.png",
            expected: [
                "Welcome back, Jordan",
                "Today’s 15 cards are ready.",
                "Games played",
                "12",
                "Days in a row",
                "4",
                "Play today's game",
            ],
            forbidden: [
                "Gambling",
                "A prediction market",
                "Free. No account.",
                "Harbor City Comets",
            ]
        )

        // Signed-in returning player after finishing today's game -> Welcome back + See today's game.
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: true,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: returning,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: "15310-welcome-back-after-daily-390.png",
            expected: [
                "Welcome back, Jordan",
                "Today’s game is done.",
                "Games played",
                "12",
                "Days in a row",
                "4",
                "See today's game",
            ],
            forbidden: [
                "Gambling",
                "A prediction market",
                "Free. No account.",
            ]
        )

        // Signed-in returning player back after a gap (streak == 0) hides "Days in a row".
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: PlayDoorWelcomeBackSummary15310(
                    givenName: "Jordan",
                    gamesPlayed: 8,
                    streakDays: 0
                ),
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: "15310-welcome-back-zero-streak-390.png",
            expected: [
                "Welcome back, Jordan",
                "Today’s 15 cards are ready.",
                "Games played",
                "8",
                "Play today's game",
            ],
            forbidden: [
                "Days in a row",
                "Gambling",
                "A prediction market",
                "Free. No account.",
            ]
        )
    }
    #endif

    private func makeSyntheticEdition(day: String) throws -> DailyGameEdition12619 {
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "W1",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "W1",
            "asOf": "Dec 10, 6:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."}
            ],
            "coinTaps": [0],
            "topics": ["Odd stuff"],
            "cards": [
              {"id":"c1","kind":"side","flavor":"side","ours":false,"topic":"Odd stuff","emoji":"🛰️","extras":["🚀"],"prompt":"Launch occurs before Friday","short":"Rocket launch","context":"Manifest.","answer":42}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    func testSignedInAccountHistoryFromGetMeGamesDrivesWelcomeBackOnNewPhone() async throws {
        let suite = "PlayDoorWelcomeBackAccount.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let edition = try makeSyntheticEdition(day: "2026-12-10")
        let dec10 = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T20:00:00Z"))

        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [AccountWelcomeBackStubProtocol15310.self]
        let api = APIClient(session: URLSession(configuration: cfg))
        await api.setAuthTokenProvider { "stub-session-token" }

        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)

        // 1. Brand-new phone (0 local games), signed-in account has 14 prior Daily games + 3-day streak.
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 14,
            "daily_streak": 3,
        ]
        await vm.refreshForPlayDoor(accountUserID: "acct-web-history", date: dec10, api: api)
        XCTAssertFalse(vm.hasFinishedAnyGameOnDevice(date: dec10))
        XCTAssertTrue(vm.hasFinishedAnyGame(date: dec10))
        XCTAssertEqual(
            vm.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 14, streakDays: 3)
        )

        // 2. Signed-in account back after a gap (`daily_streak == 0`, `daily_days_played == 8`).
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 8,
            "daily_streak": 0,
        ]
        await vm.refreshForPlayDoor(accountUserID: "acct-gap", date: dec10, api: api)
        XCTAssertTrue(vm.hasFinishedAnyGame(date: dec10))
        XCTAssertEqual(
            vm.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 8, streakDays: 0)
        )

        // 3. Brand-new signed-in account with 0 finished games keeps 736: C first-run screen.
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 0,
            "daily_streak": 0,
        ]
        await vm.refreshForPlayDoor(accountUserID: "acct-fresh", date: dec10, api: api)
        XCTAssertFalse(vm.hasFinishedAnyGame(date: dec10))
        XCTAssertNil(vm.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"))

        // 4. Sign out clears account history on an empty phone.
        await vm.refreshForPlayDoor(accountUserID: "acct-web-history", date: dec10, api: api)
        await vm.refreshForPlayDoor(accountUserID: nil, date: dec10, api: api)
        XCTAssertNil(vm.restoredAccountDaysPlayed)
        XCTAssertFalse(vm.hasFinishedAnyGame(date: dec10))
        XCTAssertNil(vm.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"))

        // 5. Account summary still loads even when today's edition fetch fails on launch.
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 9,
            "daily_streak": 0,
        ]
        let offlinePackVM = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: tracker,
            runClockLoop: false
        )
        await offlinePackVM.refreshForPlayDoor(accountUserID: "acct-offline-pack", date: dec10, api: api)
        XCTAssertTrue(offlinePackVM.hasFinishedAnyGame(date: dec10))
        XCTAssertEqual(
            offlinePackVM.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 9, streakDays: 0)
        )

        // 5b (Checker finding 3): Even when today's edition is unavailable and cached count is non-empty,
        // moving to the next Pacific day still refreshes the account summary rather than staying stale.
        let dec11 = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-11T20:00:00Z"))
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-11",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 10,
            "daily_streak": 1,
        ]
        await offlinePackVM.refreshForPlayDoor(accountUserID: "acct-offline-pack", date: dec11, api: api)
        XCTAssertEqual(
            offlinePackVM.returningPlayDoorSummary(date: dec11, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 10, streakDays: 1)
        )

        // 6 (Checker finding 2): a game finished on this phone counts at once, while its save is still on
        // the way, and it is not counted a second time when the account holds it.
        let raceTracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        raceTracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(dayPT: "2026-12-10", answers: [0], timedOutIndices: [])
        )
        let raceVM = DailyGameViewModel12619(loader: { edition }, tracker: raceTracker, runClockLoop: false)
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 3,
            "daily_streak": 3,
        ]
        await raceVM.refreshForPlayDoor(accountUserID: "acct-race", date: dec10, api: api)
        XCTAssertEqual(
            raceVM.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 4, streakDays: 4)
        )
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": true,
            "daily_game": [
                "day_pt": "2026-12-10",
                "client_game_id": "ios-daily-2026-12-10",
                "edition_code": "W1",
                "step_times": [0],
                "answers": [["card_index": 0, "card_id": "c1", "guess_value": 0]],
            ],
            "daily_days_played": 4,
            "daily_streak": 4,
        ]
        await raceVM.refreshForPlayDoor(accountUserID: "acct-race", date: dec10, api: api)
        XCTAssertEqual(
            raceVM.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 4, streakDays: 4)
        )

        // 7 (Checker finding 4): An unusable saved result for today must not inflate Games played or
        // Days in a row while the Play door cannot restore today's result.
        let unusableSuite = "PlayDoorUnusable.\(UUID().uuidString)"
        let unusableDefaults = try XCTUnwrap(UserDefaults(suiteName: unusableSuite))
        unusableDefaults.removePersistentDomain(forName: unusableSuite)
        defer { unusableDefaults.removePersistentDomain(forName: unusableSuite) }
        let emptyTracker = DailyGameReturnPing12619(defaults: unusableDefaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let unusableVM = DailyGameViewModel12619(loader: { edition }, tracker: emptyTracker, runClockLoop: false)
        AccountWelcomeBackStubProtocol15310.replyJSON = [
            "day_pt": "2026-12-10",
            "daily_played": true,
            "daily_game": [
                "day_pt": "2026-12-10",
                "client_game_id": "web-daily-2026-12-10",
                "edition_code": "OLD",
                "step_times": [10],
                "answers": [["card_index": 0, "card_id": "c1", "guess_value": 0]],
            ],
            "daily_days_played": 1,
            "daily_streak": 1,
        ]
        await unusableVM.refreshForPlayDoor(accountUserID: "acct-unusable-only", date: dec10, api: api)
        XCTAssertFalse(unusableVM.hasCompletedTodayOnDevice(date: dec10))
        XCTAssertFalse(unusableVM.hasFinishedAnyGame(date: dec10))
        XCTAssertNil(unusableVM.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"))

        AccountWelcomeBackStubProtocol15310.replyJSON["daily_days_played"] = 4
        AccountWelcomeBackStubProtocol15310.replyJSON["daily_streak"] = 4
        await unusableVM.refreshForPlayDoor(accountUserID: "acct-unusable-prior", date: dec10, api: api)
        XCTAssertFalse(unusableVM.hasCompletedTodayOnDevice(date: dec10))
        XCTAssertEqual(
            unusableVM.returningPlayDoorSummary(date: dec10, playerGivenName: "Jordan"),
            PlayDoorWelcomeBackSummary15310(givenName: "Jordan", gamesPlayed: 3, streakDays: 3)
        )
    }
}

private nonisolated final class AccountWelcomeBackStubProtocol15310: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var replyJSON: [String: Any] = [:]

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let isExpected = request.httpMethod == "GET" && request.url?.path == "/api/guess/me/games"
        let status = isExpected ? 200 : 400
        let data = (try? JSONSerialization.data(withJSONObject: Self.replyJSON)) ?? Data("{}".utf8)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
