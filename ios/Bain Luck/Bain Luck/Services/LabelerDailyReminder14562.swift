import Foundation
import UserNotifications

/// Piece 8 (#14562 / #14725 / #15064 / 698: A): daily reminder for listed labelers.
///
/// Schedules up to seven non-repeating local notifications (`com.bainluck.labeler.dailyReminder.0`..`.6`)
/// at the labeler's chosen time of day on the device's clock (defaulting to 9:15 AM) only when:
///  1. A user is signed in (`userId != nil`),
///  2. The server listed that account as `labeler`, `admin`, or `owner` (`isListedLabeler`),
///  3. That user opted in on this device (`isEnabled(for:)`), and
///  4. System notification authorization is granted.
///
/// Today is included when cards remain and the chosen time has not passed; otherwise the seven
/// mornings start tomorrow. Sign-out, opt-out, or demotion to reader cancels all seven immediately.
final class LabelerDailyReminder14562: @unchecked Sendable {
    struct ReminderTimeOfDay: Equatable, Sendable {
        let hour: Int
        let minute: Int

        static let defaultTime = ReminderTimeOfDay(
            hour: LabelerDailyReminder14562.morningHour,
            minute: LabelerDailyReminder14562.morningMinute
        )
    }

    static let shared = LabelerDailyReminder14562()

    nonisolated static let notificationIdentifier = "com.bainluck.labeler.dailyReminder"
    nonisolated static let scheduledMorningCount = 7
    nonisolated static let notificationIdentifiers: [String] = (0..<scheduledMorningCount).map {
        "\(notificationIdentifier).\($0)"
    }
    nonisolated static let routeKey = "daily_labeling"
    nonisolated static let kindKey = "labeler_daily_reminder"
    nonisolated static let morningHour = 9
    nonisolated static let morningMinute = 15
    nonisolated static var toggleSubtitle: String {
        toggleSubtitle(hour: morningHour, minute: morningMinute)
    }
    nonisolated static let permissionNotGrantedMessage = "Notifications are off for Bain Luck."
    nonisolated static let openSettingsButtonTitle = "Open Notification Settings"
    nonisolated static var pacificTimeZone: TimeZone {
        TimeZone(identifier: "America/Los_Angeles") ?? TimeZone(secondsFromGMT: -8 * 3600)!
    }
    nonisolated static var pacificCalendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = pacificTimeZone
        return cal
    }
    private static let enabledDefaultsPrefix = "bl_14562_labeler_daily_reminder_enabled_"
    private static let hourDefaultsPrefix = "bl_14562_labeler_daily_reminder_hour_"
    private static let minuteDefaultsPrefix = "bl_14562_labeler_daily_reminder_minute_"

    typealias AddRequestHandler = @Sendable (UNNotificationRequest) async throws -> Void
    typealias CancelRequestsHandler = @Sendable ([String]) -> Void
    typealias AuthorizationStatusHandler = @Sendable () async -> UNAuthorizationStatus

    private let defaults: UserDefaults
    private let lock = NSLock()
    private let addRequestHandler: AddRequestHandler
    private let cancelRequestsHandler: CancelRequestsHandler
    private let authorizationStatusHandler: AuthorizationStatusHandler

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
        }
    ) {
        self.defaults = defaults
        self.addRequestHandler = addRequestHandler
        self.cancelRequestsHandler = cancelRequestsHandler
        self.authorizationStatusHandler = authorizationStatusHandler
    }

    func isEnabled(for userId: Int?) -> Bool {
        guard let userId else { return false }
        lock.lock()
        defer { lock.unlock() }
        return defaults.bool(forKey: "\(Self.enabledDefaultsPrefix)\(userId)")
    }

    func setEnabled(_ enabled: Bool, for userId: Int?) {
        guard let userId else { return }
        lock.lock()
        defaults.set(enabled, forKey: "\(Self.enabledDefaultsPrefix)\(userId)")
        lock.unlock()
    }

    func reminderTime(for userId: Int?) -> ReminderTimeOfDay {
        guard let userId else { return .defaultTime }
        lock.lock()
        defer { lock.unlock() }
        guard let storedHour = defaults.object(forKey: "\(Self.hourDefaultsPrefix)\(userId)") as? Int,
              let storedMinute = defaults.object(forKey: "\(Self.minuteDefaultsPrefix)\(userId)") as? Int
        else {
            return .defaultTime
        }
        return ReminderTimeOfDay(
            hour: min(max(storedHour, 0), 23),
            minute: min(max(storedMinute, 0), 59)
        )
    }

    func setReminderTime(hour: Int, minute: Int, for userId: Int?) {
        guard let userId else { return }
        let clampedHour = min(max(hour, 0), 23)
        let clampedMinute = min(max(minute, 0), 59)
        lock.lock()
        defaults.set(clampedHour, forKey: "\(Self.hourDefaultsPrefix)\(userId)")
        defaults.set(clampedMinute, forKey: "\(Self.minuteDefaultsPrefix)\(userId)")
        lock.unlock()
    }

    nonisolated static func formattedTime(
        hour: Int,
        minute: Int,
        locale: Locale = .current
    ) -> String {
        let clampedHour = min(max(hour, 0), 23)
        let clampedMinute = min(max(minute, 0), 59)
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(secondsFromGMT: 0)!
        var components = DateComponents(
            year: 2026,
            month: 1,
            day: 1,
            hour: clampedHour,
            minute: clampedMinute,
            second: 0
        )
        components.timeZone = cal.timeZone
        guard let date = cal.date(from: components) else {
            return String(format: "%d:%02d", clampedHour, clampedMinute)
        }
        let formatter = DateFormatter()
        formatter.calendar = cal
        formatter.timeZone = cal.timeZone
        formatter.locale = locale
        formatter.dateStyle = .none
        formatter.timeStyle = .short
        return formatter.string(from: date)
            .replacingOccurrences(of: "\u{202F}", with: " ")
            .replacingOccurrences(of: "\u{00A0}", with: " ")
    }

    nonisolated static func toggleSubtitle(
        hour: Int,
        minute: Int,
        locale: Locale = .current
    ) -> String {
        let time = formattedTime(hour: hour, minute: minute, locale: locale)
        return "One reminder at \(time) that opens Today's Labeling."
    }

    nonisolated static func dateForTimePicker(
        hour: Int,
        minute: Int,
        calendar: Calendar = .current
    ) -> Date {
        let clampedHour = min(max(hour, 0), 23)
        let clampedMinute = min(max(minute, 0), 59)
        var components = calendar.dateComponents([.year, .month, .day], from: Date())
        components.timeZone = calendar.timeZone
        components.hour = clampedHour
        components.minute = clampedMinute
        components.second = 0
        return calendar.date(from: components) ?? Date()
    }

    /// Proposed daily labeling reminder copy (zero ruled words, no snapshot count).
    nonisolated static func notificationContent() -> (title: String, body: String) {
        (
            title: "Today's labeling set is ready",
            body: "Open Bain Luck to review today's cards."
        )
    }

    /// Computes up to `count` consecutive mornings at `(hour, minute)` in `calendar`'s time zone,
    /// starting today when `hasRemainingToday` and `now` is before today's chosen time, otherwise tomorrow.
    nonisolated static func nextFireDateComponentsList(
        now: Date,
        hasRemainingToday: Bool,
        hour: Int = morningHour,
        minute: Int = morningMinute,
        count: Int = scheduledMorningCount,
        calendar: Calendar = .current
    ) -> [DateComponents] {
        guard count > 0 else { return [] }
        let clampedHour = min(max(hour, 0), 23)
        let clampedMinute = min(max(minute, 0), 59)
        let startOfToday = calendar.startOfDay(for: now)
        var todayFire = calendar.dateComponents([.year, .month, .day], from: startOfToday)
        todayFire.timeZone = calendar.timeZone
        todayFire.hour = clampedHour
        todayFire.minute = clampedMinute
        todayFire.second = 0

        let includeToday = hasRemainingToday && (calendar.date(from: todayFire).map { now < $0 } ?? false)
        let firstDayOffset = includeToday ? 0 : 1

        return (0..<count).map { offset in
            let targetDay = calendar.date(byAdding: .day, value: firstDayOffset + offset, to: startOfToday) ?? startOfToday
            var result = calendar.dateComponents([.year, .month, .day], from: targetDay)
            result.timeZone = calendar.timeZone
            result.hour = clampedHour
            result.minute = clampedMinute
            result.second = 0
            return result
        }
    }

    /// Next single fire components (first entry of `nextFireDateComponentsList`).
    nonisolated static func nextFireDateComponents(
        now: Date,
        hasRemainingToday: Bool,
        hour: Int = morningHour,
        minute: Int = morningMinute,
        calendar: Calendar = .current
    ) -> DateComponents {
        if let first = nextFireDateComponentsList(
            now: now,
            hasRemainingToday: hasRemainingToday,
            hour: hour,
            minute: minute,
            count: 1,
            calendar: calendar
        ).first {
            return first
        }
        var fallback = calendar.dateComponents([.year, .month, .day], from: now)
        fallback.timeZone = calendar.timeZone
        fallback.hour = min(max(hour, 0), 23)
        fallback.minute = min(max(minute, 0), 59)
        fallback.second = 0
        return fallback
    }

    @discardableResult
    func sync(
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        now: Date = Date(),
        calendar: Calendar = .current
    ) async -> Bool {
        guard let userId, isListedLabeler, isEnabled(for: userId) else {
            cancelAll()
            return false
        }

        let status = await authorizationStatusHandler()
        guard GameAlertsPreference13083.isNotificationAuthorized(status) else {
            cancelAll()
            return false
        }

        cancelAll()

        let copy = Self.notificationContent()
        let chosenTime = reminderTime(for: userId)
        let fireComponentsList = Self.nextFireDateComponentsList(
            now: now,
            hasRemainingToday: remainingCount > 0,
            hour: chosenTime.hour,
            minute: chosenTime.minute,
            count: Self.scheduledMorningCount,
            calendar: calendar
        )

        for (index, fireComponents) in fireComponentsList.enumerated() {
            guard index < Self.notificationIdentifiers.count else { break }
            let content = UNMutableNotificationContent()
            content.title = copy.title
            content.body = copy.body
            content.sound = .default
            content.userInfo = [
                "route": Self.routeKey,
                "kind": Self.kindKey,
            ]
            let trigger = UNCalendarNotificationTrigger(dateMatching: fireComponents, repeats: false)
            let request = UNNotificationRequest(
                identifier: Self.notificationIdentifiers[index],
                content: content,
                trigger: trigger
            )
            do {
                try await addRequestHandler(request)
            } catch {
                return false
            }
        }
        return !fireComponentsList.isEmpty
    }

    @discardableResult
    static func syncOnSceneActiveIfListed(
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        reminder: LabelerDailyReminder14562 = .shared,
        now: Date = Date(),
        calendar: Calendar = .current
    ) async -> Bool {
        // Unlisted / unresolved at scene activation must never cancel an existing scheduled
        // reminder before `AuthManager.refreshAccessLevel` finishes resolving access (`#14769`).
        // Explicit reader resolution, sign-out, and opt-out cancel on their own paths.
        guard isListedLabeler else { return false }
        return await reminder.sync(
            userId: userId,
            isListedLabeler: true,
            remainingCount: remainingCount,
            now: now,
            calendar: calendar
        )
    }

    func cancelAll() {
        cancelRequestsHandler([Self.notificationIdentifier] + Self.notificationIdentifiers)
    }

    func resetForTests(userId: Int?) {
        if let userId {
            lock.lock()
            defaults.removeObject(forKey: "\(Self.enabledDefaultsPrefix)\(userId)")
            defaults.removeObject(forKey: "\(Self.hourDefaultsPrefix)\(userId)")
            defaults.removeObject(forKey: "\(Self.minuteDefaultsPrefix)\(userId)")
            lock.unlock()
        }
        cancelAll()
    }
}

struct LabelerDailyReminderToggleResult14562: Equatable, Sendable {
    let isEnabled: Bool
    let permissionNotGranted: Bool
}

struct LabelerDailyReminderRefreshResult14562: Equatable, Sendable {
    let isEnabled: Bool
    let permissionNotGranted: Bool
    let resolved: Bool
}

extension LabelerDailyReminder14562 {
    @MainActor
    static func openNotificationSettings(open: (URL) -> Void) {
        #if os(iOS) || os(macOS)
        GameAlertsPreference13083.openAppNotificationSettings(open: open)
        #endif
    }

    @MainActor
    static func openNotificationSettings() {
        #if os(iOS) || os(macOS)
        GameAlertsPreference13083.openAppNotificationSettings()
        #endif
    }

    @MainActor
    @discardableResult
    func setReminderEnabledFromToggle(
        desired: Bool,
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        requestPermission: () async -> UNAuthorizationStatus = {
            await NotificationManager.shared.requestStandardPermissionForGameAlerts()
        }
    ) async -> LabelerDailyReminderToggleResult14562 {
        guard let userId else {
            return LabelerDailyReminderToggleResult14562(isEnabled: false, permissionNotGranted: false)
        }
        if desired {
            let status = await requestPermission()
            let granted = GameAlertsPreference13083.isNotificationAuthorized(status)
            setEnabled(granted, for: userId)
            await sync(
                userId: userId,
                isListedLabeler: isListedLabeler,
                remainingCount: remainingCount
            )
            return LabelerDailyReminderToggleResult14562(
                isEnabled: granted,
                permissionNotGranted: !granted
            )
        } else {
            setEnabled(false, for: userId)
            await sync(
                userId: userId,
                isListedLabeler: isListedLabeler,
                remainingCount: remainingCount
            )
            return LabelerDailyReminderToggleResult14562(
                isEnabled: false,
                permissionNotGranted: false
            )
        }
    }

    @MainActor
    func refreshAfterSettingsReturn(
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        awaitingSettingsReturn: Bool,
        authorizationStatus: () async -> UNAuthorizationStatus = {
            await NotificationManager.shared.notificationAuthorizationStatus()
        }
    ) async -> LabelerDailyReminderRefreshResult14562 {
        let status = await authorizationStatus()
        let authorized = GameAlertsPreference13083.isNotificationAuthorized(status)
        if awaitingSettingsReturn {
            if authorized, let userId {
                setEnabled(true, for: userId)
                await sync(
                    userId: userId,
                    isListedLabeler: isListedLabeler,
                    remainingCount: remainingCount
                )
                return LabelerDailyReminderRefreshResult14562(
                    isEnabled: true,
                    permissionNotGranted: false,
                    resolved: true
                )
            }
            if let userId {
                setEnabled(false, for: userId)
            }
            return LabelerDailyReminderRefreshResult14562(
                isEnabled: false,
                permissionNotGranted: !authorized,
                resolved: authorized
            )
        } else {
            return LabelerDailyReminderRefreshResult14562(
                isEnabled: isEnabled(for: userId),
                permissionNotGranted: !authorized,
                resolved: false
            )
        }
    }
}
