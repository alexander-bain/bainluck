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
    }
    #endif
}
