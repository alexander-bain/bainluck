import Combine
import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#15594` — Signed-in player's streak, best score, and accuracy by topic on the Play tab
/// from `GET /api/guess/me/stats`, hidden when signed out or before a first finished game.
@MainActor
final class PlayDoorStats15594Tests: XCTestCase {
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

    func testDecodeSortingAndFormattingMatchWebsiteContract() throws {
        let json = """
        {
          "available": true,
          "error": null,
          "days_played": 6,
          "current_streak": 4,
          "best_streak": 5,
          "best_score": 264,
          "average_score": 218.5,
          "accuracy_by_topic": {
            "Sports": {
              "hits": 16,
              "cards": 20,
              "earned_points": 280,
              "max_points": 400,
              "accuracy": 0.8
            },
            "Weather": {
              "hits": 14,
              "cards": 16,
              "earned_points": 240,
              "max_points": 320,
              "accuracy": 0.875
            },
            "Culture": {
              "hits": 8,
              "cards": 10,
              "earned_points": 140,
              "max_points": 200,
              "accuracy": 0.8
            },
            "Pop Culture": {
              "hits": 0,
              "cards": 0,
              "earned_points": 0,
              "max_points": 0,
              "accuracy": 0.0
            },
            "Science": {
              "hits": 2,
              "cards": 2,
              "earned_points": 40,
              "max_points": 40,
              "accuracy": 1.0
            },
            "Tech": {
              "hits": 3,
              "cards": 4,
              "earned_points": 60,
              "max_points": 80,
              "accuracy": 0.75
            }
          },
          "recent_plays": [
            { "day": "2026-12-12", "score": 264, "correct_count": 12 }
          ]
        }
        """

        let stats = try DailyGameMyStats15594.decode(from: Data(json.utf8))
        XCTAssertTrue(stats.available)
        XCTAssertEqual(stats.daysPlayed, 6)
        XCTAssertEqual(stats.currentStreak, 4)
        XCTAssertEqual(stats.bestStreak, 5)
        XCTAssertEqual(stats.bestScore, 264)
        XCTAssertEqual(stats.formattedBestScore, "264")
        XCTAssertEqual(stats.formattedAverageScore, "218.5")
        XCTAssertFalse(stats.isSparseTopicSample)

        // Topics with >= 5 cards sort first (Weather 0.875, then Sports 20 cards / Culture 10 cards at 0.8);
        // topics with < 5 cards sort strictly below them even at 100% (Science 2/2, then Tech 3/4);
        // Pop Culture (0 cards) excluded.
        XCTAssertEqual(stats.rankedTopics.map(\.topic), ["Weather", "Sports", "Culture", "Science", "Tech"])
        XCTAssertEqual(stats.rankedTopics.map(\.percent), [88, 80, 80, 100, 75])
    }

    func testSparseSampleIntegerAverageAndUnavailableDecode() throws {
        let sparseJSON = """
        {
          "available": true,
          "error": null,
          "days_played": 1,
          "current_streak": 1,
          "best_streak": 1,
          "best_score": 210,
          "average_score": 210.0,
          "accuracy_by_topic": {
            "Politics": {
              "hits": 4,
              "cards": 5,
              "earned_points": 80,
              "max_points": 100,
              "accuracy": 0.8
            }
          },
          "recent_plays": []
        }
        """
        let sparse = try DailyGameMyStats15594.decode(from: Data(sparseJSON.utf8))
        XCTAssertTrue(sparse.isSparseTopicSample)
        XCTAssertEqual(sparse.formattedAverageScore, "210")

        let zeroJSON = """
        {
          "available": true,
          "error": null,
          "days_played": 0,
          "current_streak": 0,
          "best_streak": 0,
          "best_score": null,
          "average_score": null,
          "accuracy_by_topic": {},
          "recent_plays": []
        }
        """
        let empty = try DailyGameMyStats15594.decode(from: Data(zeroJSON.utf8))
        XCTAssertEqual(empty.formattedBestScore, "--")
        XCTAssertEqual(empty.formattedAverageScore, "--")
        XCTAssertTrue(empty.rankedTopics.isEmpty)
    }

    func testRefreshForPlayDoorFetchesAndClearsAccountStatsSafely() async throws {
        let suite = "PlayDoorStats15594.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, endpointURLProvider: { nil }, deliveryAllowed: { false })
        let edition = try makeSyntheticEdition(day: "2026-12-12")
        let dec12 = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-12T20:00:00Z"))

        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [PlayDoorStatsStubProtocol15594.self]
        let api = APIClient(session: URLSession(configuration: cfg))
        await api.setAuthTokenProvider { "stub-token" }

        PlayDoorStatsStubProtocol15594.reset()
        PlayDoorStatsStubProtocol15594.gamesReply = [
            "day_pt": "2026-12-12",
            "daily_played": false,
            "daily_game": NSNull(),
            "daily_days_played": 6,
            "daily_streak": 4,
        ]
        PlayDoorStatsStubProtocol15594.statsStatus = 200
        PlayDoorStatsStubProtocol15594.statsReply = [
            "available": true,
            "error": NSNull(),
            "days_played": 6,
            "current_streak": 4,
            "best_streak": 5,
            "best_score": 264,
            "average_score": 218.5,
            "accuracy_by_topic": [
                "Sports": ["hits": 16, "cards": 20, "earned_points": 280, "max_points": 400, "accuracy": 0.8],
                "Weather": ["hits": 14, "cards": 16, "earned_points": 240, "max_points": 320, "accuracy": 0.875],
            ],
            "recent_plays": [
                ["day": "2026-12-12", "score": 264, "correct_count": 12],
            ],
        ]

        let vm = DailyGameViewModel12619(loader: { edition }, tracker: tracker, runClockLoop: false)
        await vm.refreshForPlayDoor(accountUserID: "acct-jordan", date: dec12, api: api)
        XCTAssertEqual(PlayDoorStatsStubProtocol15594.lastAuthHeaderForStats, "Bearer stub-token")
        XCTAssertEqual(vm.restoredAccountStats15594?.daysPlayed, 6)
        XCTAssertEqual(vm.restoredAccountStats15594?.bestScore, 264)
        XCTAssertFalse(vm.accountStatsLoadFailed15594)

        // Switching to signed-out clears stats immediately.
        await vm.refreshForPlayDoor(accountUserID: nil, date: dec12, api: api)
        XCTAssertNil(vm.restoredAccountStats15594)
        XCTAssertFalse(vm.accountStatsLoadFailed15594)

        // Failed stats fetch sets error flag; force retry recovers cleanly.
        PlayDoorStatsStubProtocol15594.statsStatus = 503
        await vm.refreshForPlayDoor(accountUserID: "acct-jordan", date: dec12, api: api)
        XCTAssertNil(vm.restoredAccountStats15594)
        XCTAssertTrue(vm.accountStatsLoadFailed15594)

        PlayDoorStatsStubProtocol15594.statsStatus = 200
        await vm.refreshAccountStats15594(dayPT: "2026-12-12", force: true)
        XCTAssertEqual(vm.restoredAccountStats15594?.bestScore, 264)
        XCTAssertFalse(vm.accountStatsLoadFailed15594)
    }

    #if os(iOS)
    func testPlayDoorStatsVisibilityAnd390PlusAX5Render() throws {
        let returning = PlayDoorWelcomeBackSummary15310(
            givenName: "Jordan",
            gamesPlayed: 6,
            streakDays: 4
        )
        let populatedStats = try DailyGameMyStats15594.decode(from: Data("""
        {
          "available": true,
          "error": null,
          "days_played": 6,
          "current_streak": 4,
          "best_streak": 5,
          "best_score": 264,
          "average_score": 218.5,
          "accuracy_by_topic": {
            "Weather": { "hits": 14, "cards": 16, "earned_points": 240, "max_points": 320, "accuracy": 0.875 },
            "Sports": { "hits": 16, "cards": 20, "earned_points": 280, "max_points": 400, "accuracy": 0.8 },
            "Odd stuff": { "hits": 11, "cards": 15, "earned_points": 210, "max_points": 300, "accuracy": 0.7333 }
          },
          "recent_plays": [
            { "day": "2026-12-12", "score": 264, "correct_count": 12 }
          ]
        }
        """.utf8))
        let zeroGamesStats = try DailyGameMyStats15594.decode(from: Data("""
        {
          "available": true,
          "error": null,
          "days_played": 0,
          "current_streak": 0,
          "best_streak": 0,
          "best_score": null,
          "average_score": null,
          "accuracy_by_topic": {},
          "recent_plays": []
        }
        """.utf8))
        let sparseNoTopicsStats = try DailyGameMyStats15594.decode(from: Data("""
        {
          "available": true,
          "error": null,
          "days_played": 1,
          "current_streak": 1,
          "best_streak": 1,
          "best_score": 205,
          "average_score": 205,
          "accuracy_by_topic": {},
          "recent_plays": []
        }
        """.utf8))

        let syntheticExamples: [GuessFirstScreenExample14966] = [
            GuessFirstScreenExample14966(percent: 18, clause: "the Harbor City Comets win the North Cup", emoji: "🏒"),
            GuessFirstScreenExample14966(percent: 27, clause: "a mild winter hits the valley", emoji: "❄️"),
            GuessFirstScreenExample14966(percent: 44, clause: "Cedar Valley wins Best Picture", emoji: "🎬"),
        ]

        func renderAndCheck(
            view: PlayDoorView14973<Text, Text, Text>,
            fileName: String?,
            dynamicType: DynamicTypeSize = .large,
            height: CGFloat = 940,
            expected: [String],
            forbidden: [String]
        ) throws {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
            let wrapped = NavigationStack { view }
                .frame(width: 390, height: height, alignment: .top)
                .background(DS.surface)
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)

            let host = hostForMeasurement(wrapped, at: dynamicType)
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
               let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15594_DIR"]
                ?? ProcessInfo.processInfo.environment["EXPORT_15594_DIR"],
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
            XCTAssertFalse(strings.contains("—"), "Long dash found in: \(strings)")
        }

        // 1. Signed-out player -> shows nothing for stats (even if myStats / hasFinishedAnyGame passed).
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: true,
                isSignedIn: false,
                returningSummary: returning,
                myStats: populatedStats,
                myStatsLoadFailed: true,
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            expected: ["Oddly Fun", "Play today's game"],
            forbidden: ["Your Daily stats", "Best score", "What you are good at", "Could not load your saved stats"]
        )

        // 2. Signed-in player before a first finished game -> shows nothing for stats (even if zero stats / error flag present).
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: false,
                isSignedIn: true,
                returningSummary: nil,
                myStats: zeroGamesStats,
                myStatsLoadFailed: true,
                preloadedExamples: syntheticExamples,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            expected: ["Oddly Fun", "Play today's game"],
            forbidden: ["Your Daily stats", "Best score", "What you are good at", "Could not load your saved stats"]
        )

        // 3. Signed-in player with finished games (390pt default text size).
        let signedInPopulatedView = PlayDoorView14973(
            isPlayedToday: false,
            hasFinishedAnyGame: true,
            isSignedIn: true,
            returningSummary: returning,
            myStats: populatedStats,
            preloadedExamples: syntheticExamples,
            dailyDestination: { Text("Daily") },
            rodeoDestination: { Text("Rodeo") },
            showdownDestination: { Text("Showdown") }
        )
        try renderAndCheck(
            view: signedInPopulatedView,
            fileName: "15594-play-door-stats-390.png",
            dynamicType: .large,
            height: 1180,
            expected: [
                "Welcome back, Jordan",
                "Games played",
                "Days in a row",
                "Your Daily stats",
                "Best streak",
                "5 days",
                "Best score",
                "264",
                "Average",
                "218.5",
                "What you are good at",
                "Weather",
                "88% (14 of 16)",
                "Sports",
                "80% (16 of 20)",
                "Odd stuff",
                "73% (11 of 15)",
            ],
            forbidden: ["Could not load", "Play a full day of cards", "6 days played"]
        )

        // 4. Signed-in player with finished games (390pt AX5 largest text size).
        try renderAndCheck(
            view: signedInPopulatedView,
            fileName: "15594-play-door-stats-ax5-390.png",
            dynamicType: .accessibility5,
            height: 4100,
            expected: [
                "Welcome back, Jordan",
                "Your Daily stats",
                "Best streak",
                "5 days",
                "Best score",
                "264",
                "Average",
                "218.5",
                "Weather",
                "88% (14 of 16)",
                "Sports",
                "80% (16 of 20)",
                "Odd stuff",
                "73% (11 of 15)",
            ],
            forbidden: ["Could not load", "6 days played"]
        )

        // 5. Empty topics + fetch unavailable states while signed in after a finished game.
        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: true,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: returning,
                myStats: sparseNoTopicsStats,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            height: 1220,
            expected: [
                "Your Daily stats",
                "205",
                "Play a full day of cards to see accuracy by topic.",
            ],
            forbidden: []
        )

        try renderAndCheck(
            view: PlayDoorView14973(
                isPlayedToday: true,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: returning,
                myStats: nil,
                myStatsLoadFailed: true,
                onRetryMyStats: {},
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            ),
            fileName: nil,
            height: 1220,
            expected: [
                "Your Daily stats",
                "Could not load your saved stats right now.",
                "Try again",
            ],
            forbidden: []
        )
    }

    func testStatsArrivalDoesNotMoveRodeoOrShowdownRows() throws {
        let returning = PlayDoorWelcomeBackSummary15310(
            givenName: "Jordan",
            gamesPlayed: 6,
            streakDays: 4
        )
        let populatedStats = try DailyGameMyStats15594.decode(from: Data("""
        {
          "available": true,
          "error": null,
          "days_played": 6,
          "current_streak": 4,
          "best_streak": 5,
          "best_score": 264,
          "average_score": 218.5,
          "accuracy_by_topic": {
            "Weather": { "hits": 14, "cards": 16, "earned_points": 240, "max_points": 320, "accuracy": 0.875 }
          },
          "recent_plays": []
        }
        """.utf8))

        func measureWayFrames(myStats: DailyGameMyStats15594?, myStatsLoadFailed: Bool) -> (rodeoMinY: CGFloat, showdownMinY: CGFloat)? {
            let bounds = CGRect(x: 0, y: 0, width: 390, height: 1200)
            let view = PlayDoorView14973(
                isPlayedToday: false,
                hasFinishedAnyGame: true,
                isSignedIn: true,
                returningSummary: returning,
                myStats: myStats,
                myStatsLoadFailed: myStatsLoadFailed,
                dailyDestination: { Text("Daily") },
                rodeoDestination: { Text("Rodeo") },
                showdownDestination: { Text("Showdown") }
            )
            let wrapped = NavigationStack { view }
                .frame(width: 390, height: 1200, alignment: .top)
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

            guard let rodeoEl = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Keep going: the Rodeo") }),
                  let showdownEl = DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Play it with someone: Showdown") }) else {
                return nil
            }
            return (rodeoEl.accessibilityFrame.minY, showdownEl.accessibilityFrame.minY)
        }

        let beforeFrames = try XCTUnwrap(measureWayFrames(myStats: nil, myStatsLoadFailed: false))
        let afterPopulated = try XCTUnwrap(measureWayFrames(myStats: populatedStats, myStatsLoadFailed: false))
        let afterFailed = try XCTUnwrap(measureWayFrames(myStats: nil, myStatsLoadFailed: true))

        XCTAssertEqual(afterPopulated.rodeoMinY, beforeFrames.rodeoMinY, accuracy: 0.5)
        XCTAssertEqual(afterPopulated.showdownMinY, beforeFrames.showdownMinY, accuracy: 0.5)
        XCTAssertEqual(afterFailed.rodeoMinY, beforeFrames.rodeoMinY, accuracy: 0.5)
        XCTAssertEqual(afterFailed.showdownMinY, beforeFrames.showdownMinY, accuracy: 0.5)
    }

    func testLateReturningSummaryAndStatsArrivalDoesNotMovePlayDoorButtons14341() throws {
        final class LateStatsState14341: ObservableObject {
            @Published var isPlayedToday: Bool = true
            @Published var isSignedIn: Bool = true
            @Published var hasFinishedAnyGame: Bool = true
            @Published var returningSummary: PlayDoorWelcomeBackSummary15310? = nil
            @Published var myStats: DailyGameMyStats15594? = nil
        }

        struct LateStatsHost14341: View {
            @ObservedObject var state: LateStatsState14341

            var body: some View {
                NavigationStack {
                    PlayDoorView14973(
                        isPlayedToday: state.isPlayedToday,
                        hasFinishedAnyGame: state.hasFinishedAnyGame,
                        isSignedIn: state.isSignedIn,
                        returningSummary: state.returningSummary,
                        myStats: state.myStats,
                        dailyDestination: { Text("Daily") },
                        rodeoDestination: { Text("Rodeo") },
                        showdownDestination: { Text("Showdown") }
                    )
                }
            }
        }

        let populatedStats = try DailyGameMyStats15594.decode(from: Data("""
        {
          "available": true,
          "error": null,
          "days_played": 6,
          "current_streak": 4,
          "best_streak": 5,
          "best_score": 264,
          "average_score": 218.5,
          "accuracy_by_topic": {
            "Weather": { "hits": 14, "cards": 16, "earned_points": 240, "max_points": 320, "accuracy": 0.875 }
          },
          "recent_plays": []
        }
        """.utf8))

        for (label, dynamicType, height) in [
            ("390-default", DynamicTypeSize.large, CGFloat(1400)),
            ("390-ax5", DynamicTypeSize.accessibility5, CGFloat(3800)),
        ] {
            let state = LateStatsState14341()
            let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
            let host = hostForMeasurement(
                LateStatsHost14341(state: state)
                    .frame(width: 390, height: height, alignment: .top)
                    .background(DS.surface)
                    .environment(\.colorScheme, .light)
                    .environment(\.horizontalSizeClass, .compact),
                at: dynamicType
            )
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

            func settle() {
                host.view.frame = bounds
                for _ in 0..<8 {
                    host.view.setNeedsLayout()
                    host.view.layoutIfNeeded()
                    RunLoop.current.run(until: Date().addingTimeInterval(0.03))
                }
            }

            settle()
            let beforeSeeToday = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("See today's game") })
            ).accessibilityFrame.minY
            let beforeRodeo = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Keep going: the Rodeo") })
            ).accessibilityFrame.minY

            state.returningSummary = PlayDoorWelcomeBackSummary15310(
                givenName: "Jordan",
                gamesPlayed: 6,
                streakDays: 4
            )
            state.myStats = populatedStats
            settle()

            let afterSeeToday = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("See today's game") })
            ).accessibilityFrame.minY
            let afterRodeo = try XCTUnwrap(
                DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0.contains("Keep going: the Rodeo") })
            ).accessibilityFrame.minY

            XCTAssertEqual(afterSeeToday, beforeSeeToday, accuracy: 0.5, "See today's game shifted on \(label)")
            XCTAssertEqual(afterRodeo, beforeRodeo, accuracy: 0.5, "Rodeo shifted on \(label)")

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
            XCTAssertTrue(strings.localizedCaseInsensitiveContains("Your Daily stats"), "Stats missing on \(label)")
        }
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
            "asOf": "Dec 12, 6:00 AM PT",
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
}

private nonisolated final class PlayDoorStatsStubProtocol15594: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var gamesReply: [String: Any] = [:]
    nonisolated(unsafe) static var statsReply: [String: Any] = [:]
    nonisolated(unsafe) static var statsStatus: Int = 200
    nonisolated(unsafe) static var lastAuthHeaderForStats: String?

    static func reset() {
        gamesReply = [:]
        statsReply = [:]
        statsStatus = 200
        lastAuthHeaderForStats = nil
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let path = request.url?.path ?? ""
        let status: Int
        let payload: [String: Any]
        if path == "/api/guess/me/games" {
            status = 200
            payload = Self.gamesReply
        } else if path == "/api/guess/me/stats" {
            Self.lastAuthHeaderForStats = request.value(forHTTPHeaderField: "Authorization")
            status = Self.statsStatus
            payload = Self.statsReply
        } else {
            status = 404
            payload = [:]
        }
        let data = (try? JSONSerialization.data(withJSONObject: payload)) ?? Data("{}".utf8)
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
