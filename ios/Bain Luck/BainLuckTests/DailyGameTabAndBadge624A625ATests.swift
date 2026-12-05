import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class DailyGameTabAndBadge624A625ATests: XCTestCase {

    func testDailyGameSwitchReadsBuildSettingAndFailsClosed() {
        XCTAssertFalse(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": false]))
        XCTAssertTrue(ReleaseSurfaces.isDailyGameEnabled(infoDictionary: ["BLDailyGameEnabled": true]))
        XCTAssertTrue(ReleaseSurfaces.dailyGameEnabled)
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
        XCTAssertFalse(DailyGameBadge625A.dailyReminderEnabledDefaultsName.hasSuffix("Key"))
    }

    func testPhoneUniversalLinkToMarketRoutesThroughNormalizedSearchTab() async throws {
        let coordinator = NavigationCoordinator()
        coordinator.usesSidebarQuickLinks = false
        coordinator.dailyGameEnabledForTabRouting = true

        XCTAssertTrue(coordinator.handleURL(URL(string: "https://bainluck.com/futures/12345")!))
        XCTAssertEqual(coordinator.selectedTab, .search)

        // `navigate(to:tab:)` schedules `pendingRoute` after a 0.1s tab-switch hop.
        for _ in 0..<40 where coordinator.pendingRoute == nil {
            try await Task.sleep(for: .milliseconds(25))
        }
        XCTAssertEqual(coordinator.pendingRoute, .futuresDetail(id: 12345))

        // Cold start: SearchView mounts lazily with `pendingRoute` already queued.
        // Calling `consumePendingRouteIfSelected` (triggered via `.onChange(..., initial: true)`)
        // pushes the market onto Search's NavigationPath and clears `pendingRoute`.
        var coldStartPath = NavigationPath()
        SearchView.consumePendingRouteIfSelected(navCoordinator: coordinator, path: &coldStartPath)
        XCTAssertEqual(coldStartPath.count, 1)
        XCTAssertNil(coordinator.pendingRoute)

        // Verify direct `.leagues` assignment also normalizes to `.search` on phone.
        coordinator.selectedTab = .leagues
        XCTAssertEqual(coordinator.selectedTab, .search)

        // Verify cold-start observation parity with `LeaguesView` (`SearchView` needs `initial: true`
        // because TabView constructs `SearchView` lazily after `handleURL` has already set `pendingRoute`).
        let repoRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let searchViewSource = try String(
            contentsOf: repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/SearchView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(
            searchViewSource.contains(".onChange(of: navCoordinator.pendingRoute, initial: true)"),
            "SearchView must observe pendingRoute with initial: true for cold-start universal links"
        )

        let mainTabSource = try String(
            contentsOf: repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views/MainTabView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(mainTabSource.contains("Label(\"Play\", systemImage: \"percent\")"))
        XCTAssertFalse(mainTabSource.contains("systemImage: \"dice\""))
    }
}
