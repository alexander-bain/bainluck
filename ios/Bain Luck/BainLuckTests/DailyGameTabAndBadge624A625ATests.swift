import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameTabAndBadge624A625ATests: XCTestCase {

    func testDailyGameSwitchStaysOffFor108() {
        XCTAssertFalse(ReleaseSurfaces.dailyGameEnabled)
    }

    func testPhoneTabsAddPlayAndMergeBrowseIntoSearchWhenEnabled() {
        XCTAssertEqual(
            PhoneTabLayout624A.phoneTabs(dailyGameEnabled: false),
            [.myStuff, .discover, .feed, .leagues, .search]
        )
        XCTAssertEqual(
            PhoneTabLayout624A.phoneTabs(dailyGameEnabled: true),
            [.myStuff, .discover, .play, .feed, .search]
        )

        XCTAssertEqual(
            PhoneTabLayout624A.normalizedTab(.leagues, dailyGameEnabled: true),
            .search
        )
        XCTAssertEqual(
            PhoneTabLayout624A.normalizedTab(.leagues, dailyGameEnabled: false),
            .leagues
        )
        XCTAssertEqual(
            PhoneTabLayout624A.normalizedTab(.play, dailyGameEnabled: false),
            .discover
        )
        XCTAssertEqual(
            PhoneTabLayout624A.normalizedTab(.play, dailyGameEnabled: true),
            .play
        )
    }

    func testPlayTabDotShowsForEveryoneUntilPlayedToday() {
        XCTAssertFalse(DailyGameBadge625A.showsPlayTabDot(dailyGameEnabled: false, isPlayedToday: false))
        XCTAssertNil(DailyGameBadge625A.playTabBadgeText(dailyGameEnabled: false, isPlayedToday: false))

        XCTAssertTrue(DailyGameBadge625A.showsPlayTabDot(dailyGameEnabled: true, isPlayedToday: false))
        XCTAssertEqual(DailyGameBadge625A.playTabBadgeText(dailyGameEnabled: true, isPlayedToday: false), "•")

        XCTAssertFalse(DailyGameBadge625A.showsPlayTabDot(dailyGameEnabled: true, isPlayedToday: true))
        XCTAssertNil(DailyGameBadge625A.playTabBadgeText(dailyGameEnabled: true, isPlayedToday: true))
    }

    func testAppIconBadgeIsOneOnlyForDailyReminderOptInWhenUnplayedToday() async {
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(
                dailyGameEnabled: true,
                isPlayedToday: false,
                dailyReminderEnabled: false
            ),
            0
        )
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(
                dailyGameEnabled: true,
                isPlayedToday: false,
                dailyReminderEnabled: true
            ),
            1
        )
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(
                dailyGameEnabled: true,
                isPlayedToday: true,
                dailyReminderEnabled: true
            ),
            0
        )
        XCTAssertEqual(
            DailyGameBadge625A.appIconBadgeCount(
                dailyGameEnabled: false,
                isPlayedToday: false,
                dailyReminderEnabled: true
            ),
            0
        )

        var appliedCounts: [Int] = []
        await DailyGameBadge625A.syncAppIconBadge(
            dailyGameEnabled: true,
            isPlayedToday: false,
            dailyReminderEnabled: true,
            applier: { count in appliedCounts.append(count) }
        )
        await DailyGameBadge625A.syncAppIconBadge(
            dailyGameEnabled: true,
            isPlayedToday: true,
            dailyReminderEnabled: true,
            applier: { count in appliedCounts.append(count) }
        )
        XCTAssertEqual(appliedCounts, [1, 0])
    }

    func testDailyReminderPreferenceRoundTripsInIsolatedDefaults() {
        let suiteName = "DailyGameBadge625A.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suiteName)!
        defaults.removePersistentDomain(forName: suiteName)

        XCTAssertFalse(DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults))
        DailyGameBadge625A.setDailyReminderEnabled(true, defaults: defaults)
        XCTAssertTrue(DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults))
        DailyGameBadge625A.setDailyReminderEnabled(false, defaults: defaults)
        XCTAssertFalse(DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults))
    }
}
