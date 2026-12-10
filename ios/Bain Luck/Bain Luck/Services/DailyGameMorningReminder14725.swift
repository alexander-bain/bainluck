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
    private var scheduleGeneration: UInt64 = 0
    private var syncSequence: UInt64 = 0
    private var pendingWrite: Task<Bool, Never>?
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
        scheduleGeneration &+= 1
        lock.unlock()
        if !enabled {
            cancelRequestsHandler([Self.notificationIdentifier])
        }
    }

    private func currentGeneration() -> UInt64 {
        lock.lock()
        defer { lock.unlock() }
        return scheduleGeneration
    }

    @discardableResult
    func optInAndRequestPermission(
        requestPermission: () async -> UNAuthorizationStatus = {
            await NotificationManager.shared.requestStandardPermissionForGameAlerts()
        }
    ) async -> UNAuthorizationStatus {
        let optInGen = currentGeneration()
        let status = await requestPermission()
        guard currentGeneration() == optInGen else {
            cancelRequestsHandler([Self.notificationIdentifier])
            return status
        }
        let authorized = GameAlertsPreference13083.isNotificationAuthorized(status)
        setEnabled(authorized)
        return status
    }

    /// Proposed Strip 7 morning notification copy (zero ruled words).
    nonisolated static func notificationContent(streak: Int) -> (title: String, body: String) {
        let title = "Oddly Fun is ready"
        let body = streak > 0
            ? "Keep your \(streak)-day streak going."
            : "See what the world thinks today."
        return (title, body)
    }

    /// Computes 9:00 AM local calendar components for the next morning after `now`
    /// that falls on a fresh Pacific game day (`America/Los_Angeles`) when `playedToday`
    /// is true, or today/tomorrow 9:00 AM local when `playedToday` is false.
    nonisolated static func nextFireDateComponents(
        now: Date,
        playedToday: Bool,
        calendar: Calendar = .current
    ) -> DateComponents {
        let startOfToday = calendar.startOfDay(for: now)
        let currentPacificDay = pacificDayString(from: now)

        for dayOffset in 0...3 {
            guard let day = calendar.date(byAdding: .day, value: dayOffset, to: startOfToday) else {
                continue
            }
            var candidate = calendar.dateComponents([.year, .month, .day], from: day)
            candidate.hour = morningHour
            candidate.minute = 0
            candidate.second = 0
            guard let candidateDate = calendar.date(from: candidate), candidateDate > now else {
                continue
            }
            if playedToday && pacificDayString(from: candidateDate) <= currentPacificDay {
                continue
            }
            return candidate
        }

        let fallbackDay = calendar.date(byAdding: .day, value: 1, to: startOfToday) ?? startOfToday
        var fallback = calendar.dateComponents([.year, .month, .day], from: fallbackDay)
        fallback.hour = morningHour
        fallback.minute = 0
        fallback.second = 0
        return fallback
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
        let (generation, sequence) = lock.withLock {
            syncSequence &+= 1
            return (scheduleGeneration, syncSequence)
        }
        let status: UNAuthorizationStatus
        if dailyGameEnabledProvider(), isEnabled {
            status = await authorizationStatusHandler()
        } else {
            status = .denied
        }

        // Permission checks can finish in either order. Apply only the latest
        // state, serializing system writes that use the same request identifier.
        let write = lock.withLock {
            let previous = pendingWrite
            let task = Task {
                _ = await previous?.value
                guard lock.withLock({ scheduleGeneration == generation && syncSequence == sequence }) else {
                    // A newer sync or switch change owns the schedule.
                    if !isEnabled { cancelRequestsHandler([Self.notificationIdentifier]) }
                    return false
                }
                guard isEnabled, GameAlertsPreference13083.isNotificationAuthorized(status) else {
                    cancelRequestsHandler([Self.notificationIdentifier])
                    return false
                }
                return await schedule(
                    playedToday: playedToday,
                    streak: streak,
                    now: now,
                    calendar: calendar,
                    syncGen: generation
                )
            }
            pendingWrite = task
            return task
        }
        return await write.value
    }

    private func schedule(
        playedToday: Bool,
        streak: Int,
        now: Date,
        calendar: Calendar,
        syncGen: UInt64
    ) async -> Bool {
        // iOS replaces a pending request with the same identifier when add succeeds,
        // so leave any already-scheduled reminder intact if scheduling fails.

        let copy = Self.notificationContent(streak: streak)
        let content = UNMutableNotificationContent()
        content.title = copy.title
        content.body = copy.body
        content.sound = .default
        content.badge = NSNumber(value: 1)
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
            guard isEnabled, currentGeneration() == syncGen else {
                if !isEnabled { cancelRequestsHandler([Self.notificationIdentifier]) }
                return false
            }
            return true
        } catch {
            if playedToday || !isEnabled {
                cancelRequestsHandler([Self.notificationIdentifier])
            }
            return false
        }
    }

    /// Reads today's local played flag and real streak from `DailyGameReturnPing12619` and refreshes the schedule.
    func syncFromDeviceState(now: Date = Date(), tracker: DailyGameReturnPing12619 = .shared) async {
        let dayPT = Self.pacificDayString(from: now)
        let playedToday = tracker.isPlayedToday(dayPT: dayPT)
        let streak = tracker.currentStreak(on: dayPT)
        await sync(playedToday: playedToday, streak: streak, now: now)
    }

    func resetForTests() {
        lock.lock()
        defaults.removeObject(forKey: DailyGameBadge625A.dailyReminderEnabledDefaultsName)
        lock.unlock()
        cancelRequestsHandler([Self.notificationIdentifier])
    }
}
