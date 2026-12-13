import Foundation
import UserNotifications

/// Decision 624: A — tab bar layout once the native iPhone daily game ships (`ReleaseSurfaces.dailyGameEnabled == true`).
/// Play becomes its own tab, while Browse and Search merge into one Search tab.
nonisolated enum PhoneTabLayout624A {
    static func phoneTabs(
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled
    ) -> [AppTab] {
        if dailyGameEnabled {
            return [.myStuff, .discover, .play, .feed, .search]
        }
        return [.myStuff, .discover, .feed, .leagues, .search]
    }

    static func normalizedTab(
        _ tab: AppTab,
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled
    ) -> AppTab {
        if dailyGameEnabled {
            return tab == .leagues ? .search : tab
        }
        return tab == .play ? .discover : tab
    }
}

/// Decision 625: A — unplayed-today Play tab indicator for everyone and a `"1"` app icon
/// badge strictly for users who opted in to the daily reminder and have not played today.
nonisolated enum DailyGameBadge625A {
    static let dailyReminderEnabledDefaultsName = "bl_12619_daily_reminder_enabled"

    static func pacificDayString(for date: Date = Date()) -> String {
        var calendar = Calendar(identifier: .gregorian)
        let tz = DailyGameReturnPing12619.pacificTimeZone
        calendar.timeZone = tz
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = tz
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    /// Wait for a calendar boundary in Los Angeles (including 23- and 25-hour days).
    static func waitForPacificMidnight(after date: Date = Date()) async throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = DailyGameReturnPing12619.pacificTimeZone
        let midnight = calendar.dateInterval(of: .day, for: date)!.end
        try await Task.sleep(for: .seconds(midnight.timeIntervalSince(date)))
    }

    static func isDailyReminderEnabled(defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: dailyReminderEnabledDefaultsName)
    }

    static func setDailyReminderEnabled(_ enabled: Bool, defaults: UserDefaults = .standard) {
        defaults.set(enabled, forKey: dailyReminderEnabledDefaultsName)
    }

    static func showsPlayTabDot(
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled,
        isPlayedToday: Bool
    ) -> Bool {
        dailyGameEnabled && !isPlayedToday
    }

    static func playTabBadgeText(
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled,
        isPlayedToday: Bool
    ) -> String? {
        showsPlayTabDot(dailyGameEnabled: dailyGameEnabled, isPlayedToday: isPlayedToday) ? "•" : nil
    }

    static func appIconBadgeCount(
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled,
        isPlayedToday: Bool,
        dailyReminderEnabled: Bool
    ) -> Int {
        (dailyGameEnabled && dailyReminderEnabled && !isPlayedToday) ? 1 : 0
    }

    @MainActor
    static func syncAppIconBadge(
        dailyGameEnabled: Bool = ReleaseSurfaces.dailyGameEnabled,
        isPlayedToday: Bool,
        dailyReminderEnabled: Bool,
        applier: (@MainActor (Int) async -> Void)? = nil
    ) async {
        let count = appIconBadgeCount(
            dailyGameEnabled: dailyGameEnabled,
            isPlayedToday: isPlayedToday,
            dailyReminderEnabled: dailyReminderEnabled
        )
        if let applier {
            await applier(count)
            return
        }
        #if os(iOS)
        try? await UNUserNotificationCenter.current().setBadgeCount(count)
        #endif
    }
}
