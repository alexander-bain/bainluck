import Foundation
import UserNotifications

/// Piece 7 (#14725 / Strip 7): on-device 9:00 AM daily game reminder.
///
/// Schedules a single non-repeating `UNCalendarNotificationTrigger` at 9:00 AM
/// local time for the next unplayed morning:
/// - If today is not yet played and local time is before 9:00 AM -> today 9:00 AM.
/// - If today is already played (or local time is 9:00 AM or later) -> tomorrow 9:00 AM.
/// Zero server calls or stored backend state; strictly device-local opt-in.
final class DailyGameMorningReminder14725: @unchecked Sendable {
    static let shared = DailyGameMorningReminder14725()

    nonisolated static let notificationIdentifier = "com.bainluck.dailyGame.morningReminder"
    nonisolated static let routeKey = "daily_game"
    nonisolated static let kindKey = "daily_game_morning_reminder"
    nonisolated static let morningHour = 9

    typealias AddRequestHandler = @Sendable (UNNotificationRequest) async throws -> Void
    typealias CancelRequestsHandler = @Sendable ([String]) -> Void
    typealias AuthorizationStatusHandler = @Sendable () async -> UNAuthorizationStatus
    typealias DailyGameEnabledProvider = @Sendable () -> Bool

    private let defaults: UserDefaults
    private let lock = NSLock()
    private let addRequestHandler: AddRequestHandler
    private let cancelRequestsHandler: CancelRequestsHandler
    private let authorizationStatusHandler: AuthorizationStatusHandler
    private let dailyGameEnabledProvider: DailyGameEnabledProvider

    init(
        defaults: UserDefaults = .standard,
        addRequestHandler: @escaping AddRequestHandler = { request in
            try await UNUserNotificationCenter.current().add(request)
        },
        cancelRequestsHandler: @escaping CancelRequestsHandler = { identifiers in
            UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: identifiers)
        },
        authorizationStatusHandler: @escaping AuthorizationStatusHandler = {
            await NotificationManager.shared.notificationAuthorizationStatus()
        },
        dailyGameEnabledProvider: @escaping DailyGameEnabledProvider = {
            ReleaseSurfaces.dailyGameEnabled
        }
    ) {
        self.defaults = defaults
        self.addRequestHandler = addRequestHandler
        self.cancelRequestsHandler = cancelRequestsHandler
        self.authorizationStatusHandler = authorizationStatusHandler
        self.dailyGameEnabledProvider = dailyGameEnabledProvider
    }

    var isEnabled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return DailyGameBadge625A.isDailyReminderEnabled(defaults: defaults)
    }

    func setEnabled(_ enabled: Bool) {
        lock.lock()
        DailyGameBadge625A.setDailyReminderEnabled(enabled, defaults: defaults)
        lock.unlock()
    }

    /// Proposed Strip 7 morning notification copy (zero ruled words).
    nonisolated static func notificationContent(streak: Int) -> (title: String, body: String) {
        let title = "Today's 15 cards are ready"
        let body = streak > 0
            ? "Keep your \(streak)-day streak going."
            : "See what the world thinks today."
        return (title, body)
    }

    /// Computes 9:00 AM local calendar components for either today (if before 9:00 AM
    /// and not yet played) or tomorrow (skipping today when already played).
    nonisolated static func nextFireDateComponents(
        now: Date,
        playedToday: Bool,
        calendar: Calendar = .current
    ) -> DateComponents {
        let startOfToday = calendar.startOfDay(for: now)
        var todayNine = calendar.dateComponents([.year, .month, .day], from: startOfToday)
        todayNine.hour = morningHour
        todayNine.minute = 0
        todayNine.second = 0

        let targetDay: Date
        if playedToday {
            targetDay = calendar.date(byAdding: .day, value: 1, to: startOfToday) ?? startOfToday
        } else if let fireToday = calendar.date(from: todayNine), now < fireToday {
            targetDay = startOfToday
        } else {
            targetDay = calendar.date(byAdding: .day, value: 1, to: startOfToday) ?? startOfToday
        }

        var result = calendar.dateComponents([.year, .month, .day], from: targetDay)
        result.hour = morningHour
        result.minute = 0
        result.second = 0
        return result
    }

    nonisolated static func pacificDayString(from date: Date = Date()) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = DailyGameReturnPing12619.pacificTimeZone
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = DailyGameReturnPing12619.pacificTimeZone
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    /// Reconciles the pending 9:00 AM notification request with device preference,
    /// iOS notification permission, and whether today's game has been played.
    @discardableResult
    func sync(
        playedToday: Bool,
        streak: Int = 0,
        now: Date = Date(),
        calendar: Calendar = .current
    ) async -> Bool {
        guard dailyGameEnabledProvider() else {
            cancelRequestsHandler([Self.notificationIdentifier])
            return false
        }
        guard isEnabled else {
            cancelRequestsHandler([Self.notificationIdentifier])
            return false
        }

        let status = await authorizationStatusHandler()
        guard GameAlertsPreference13083.isNotificationAuthorized(status) else {
            cancelRequestsHandler([Self.notificationIdentifier])
            return false
        }

        cancelRequestsHandler([Self.notificationIdentifier])

        let copy = Self.notificationContent(streak: streak)
        let content = UNMutableNotificationContent()
        content.title = copy.title
        content.body = copy.body
        content.sound = .default
        content.userInfo = [
            "route": Self.routeKey,
            "kind": Self.kindKey,
        ]

        let fireComponents = Self.nextFireDateComponents(
            now: now,
            playedToday: playedToday,
            calendar: calendar
        )
        let trigger = UNCalendarNotificationTrigger(dateMatching: fireComponents, repeats: false)
        let request = UNNotificationRequest(
            identifier: Self.notificationIdentifier,
            content: content,
            trigger: trigger
        )
        do {
            try await addRequestHandler(request)
            return true
        } catch {
            return false
        }
    }

    /// Reads today's local played flag from `DailyGameReturnPing12619` and refreshes the schedule.
    func syncFromDeviceState(now: Date = Date()) async {
        let dayPT = Self.pacificDayString(from: now)
        let playedToday = DailyGameReturnPing12619.shared.isPlayedToday(dayPT: dayPT)
        await sync(playedToday: playedToday, streak: 0, now: now)
    }

    func resetForTests() {
        lock.lock()
        defaults.removeObject(forKey: DailyGameBadge625A.dailyReminderEnabledDefaultsName)
        lock.unlock()
        cancelRequestsHandler([Self.notificationIdentifier])
    }
}
