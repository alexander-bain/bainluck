import Foundation
import UserNotifications

/// Piece 8 (#14562 / #14725): daily reminder for listed labelers at 9:15 AM Pacific Time.
///
/// Schedules a single non-repeating local notification (`com.bainluck.labeler.dailyReminder`)
/// at 9:15 AM PT (`America/Los_Angeles`, after the 7:15 AM PT set capture) only when:
///  1. A user is signed in (`userId != nil`),
///  2. The server listed that account as `labeler`, `admin`, or `owner` (`isListedLabeler`),
///  3. That user opted in on this device (`isEnabled(for:)`), and
///  4. System notification authorization is granted.
///
/// Sign-out or demotion immediately cancels pending notifications. Zero server calls tonight.
final class LabelerDailyReminder14562: @unchecked Sendable {
    static let shared = LabelerDailyReminder14562()

    nonisolated static let notificationIdentifier = "com.bainluck.labeler.dailyReminder"
    nonisolated static let routeKey = "daily_labeling"
    nonisolated static let kindKey = "labeler_daily_reminder"
    nonisolated static let morningHour = 9
    nonisolated static let morningMinute = 15
    nonisolated static let toggleSubtitle = "One reminder at 9:15 AM PT that opens Today's Labeling."
    nonisolated static let permissionNotGrantedMessage = "Notification permission isn't granted."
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

    /// Proposed daily labeling reminder copy (zero ruled words, no snapshot count).
    nonisolated static func notificationContent() -> (title: String, body: String) {
        (
            title: "Today's labeling set is ready",
            body: "Open Bain Luck to review today's cards."
        )
    }

    /// Schedules 9:15 AM PT today when before 9:15 AM PT with remaining cards;
    /// otherwise schedules tomorrow at 9:15 AM PT.
    nonisolated static func nextFireDateComponents(
        now: Date,
        hasRemainingToday: Bool,
        calendar: Calendar = LabelerDailyReminder14562.pacificCalendar
    ) -> DateComponents {
        var ptCal = calendar
        ptCal.timeZone = Self.pacificTimeZone
        let startOfToday = ptCal.startOfDay(for: now)
        var todayFire = ptCal.dateComponents([.year, .month, .day], from: startOfToday)
        todayFire.timeZone = Self.pacificTimeZone
        todayFire.hour = morningHour
        todayFire.minute = morningMinute
        todayFire.second = 0

        let targetDay: Date
        if hasRemainingToday, let fireToday = ptCal.date(from: todayFire), now < fireToday {
            targetDay = startOfToday
        } else {
            targetDay = ptCal.date(byAdding: .day, value: 1, to: startOfToday) ?? startOfToday
        }

        var result = ptCal.dateComponents([.year, .month, .day], from: targetDay)
        result.timeZone = Self.pacificTimeZone
        result.hour = morningHour
        result.minute = morningMinute
        result.second = 0
        return result
    }

    @discardableResult
    func sync(
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        now: Date = Date(),
        calendar: Calendar = LabelerDailyReminder14562.pacificCalendar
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
            hasRemainingToday: remainingCount > 0,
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

    @discardableResult
    static func syncOnSceneActiveIfListed(
        userId: Int?,
        isListedLabeler: Bool,
        remainingCount: Int,
        reminder: LabelerDailyReminder14562 = .shared,
        now: Date = Date(),
        calendar: Calendar = LabelerDailyReminder14562.pacificCalendar
    ) async -> Bool {
        // Unlisted / unresolved at scene activation must never cancel an existing 9:15 AM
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
        cancelRequestsHandler([Self.notificationIdentifier])
    }

    func resetForTests(userId: Int?) {
        if let userId {
            lock.lock()
            defaults.removeObject(forKey: "\(Self.enabledDefaultsPrefix)\(userId)")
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
