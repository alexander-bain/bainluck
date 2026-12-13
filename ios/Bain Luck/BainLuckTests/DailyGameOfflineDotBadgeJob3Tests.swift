import XCTest
@testable import Bain_Luck

/// #14822 A6 · Job 3: With no network, the Play tab's dot and app icon badge match today's
/// saved completion (before any network load finishes or when load fails).
@MainActor
final class DailyGameOfflineDotBadgeJob3Tests: XCTestCase {

    func testOfflineLoadWithTodayLocalCompletionMarksPlayedAndClearsDotAndBadge() async {
        let suiteName = "DailyGameOfflineJob3.Completed.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let todayPT = DailyGameBadge625A.pacificDayString()
        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: todayPT,
                answers: Array(repeating: 0, count: 15),
                timedOutIndices: []
            )
        )

        XCTAssertTrue(tracker.isPlayedToday(dayPT: todayPT))
        XCTAssertFalse(DailyGameBadge625A.showsPlayTabDot(dailyGameEnabled: true, isPlayedToday: tracker.isPlayedToday(dayPT: todayPT)))
        XCTAssertNil(DailyGameBadge625A.playTabBadgeText(dailyGameEnabled: true, isPlayedToday: tracker.isPlayedToday(dayPT: todayPT)))
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(dailyGameEnabled: true, isPlayedToday: tracker.isPlayedToday(dayPT: todayPT), dailyReminderEnabled: true),
            0
        )

        let vm = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: tracker,
            runClockLoop: false
        )
        await vm.load(expectedDayPT: todayPT)

        XCTAssertTrue(vm.isPlayedToday)

        let nav = NavigationCoordinator()
        nav.dailyGameEnabledForTabRouting = true
        await nav.refreshDailyGamePlayedToday625A(tracker: tracker)
        XCTAssertTrue(nav.isDailyGamePlayedToday625A)
    }

    func testOfflineDayRolloverResetsPlayedTodayAndRestoresDotAndBadge() async {
        let suiteName = "DailyGameOfflineJob3.Rollover.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, sender: nil)
        tracker.saveLocalCompletion(
            DailyGameReturnPing12619.CompletionSnapshot(
                dayPT: "2026-12-03",
                answers: Array(repeating: 0, count: 15),
                timedOutIndices: []
            )
        )

        let vm = DailyGameViewModel12619(
            loader: { throw URLError(.notConnectedToInternet) },
            tracker: tracker,
            runClockLoop: false
        )
        await vm.load(expectedDayPT: "2026-12-03")
        XCTAssertTrue(vm.isPlayedToday)

        await vm.load(expectedDayPT: "2026-12-04")
        XCTAssertFalse(vm.isPlayedToday)
        XCTAssertTrue(DailyGameBadge625A.showsPlayTabDot(dailyGameEnabled: true, isPlayedToday: vm.isPlayedToday))
        XCTAssertEqual(DailyGameBadge625A.playTabBadgeText(dailyGameEnabled: true, isPlayedToday: vm.isPlayedToday), "•")
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(dailyGameEnabled: true, isPlayedToday: vm.isPlayedToday, dailyReminderEnabled: true),
            1
        )
    }
}
