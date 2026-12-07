import Foundation

/// All 13 closed aggregate step names matching `backend/app/routes/funnel.py` (`#14566`, Ruling `608: A`).
nonisolated enum AnonymousFunnelStep608A: String, Codable, Sendable, CaseIterable {
    case arrived = "arrived"
    case firstCardAnswered = "first_card_answered"
    case easyFinished = "easy_finished"
    case allFifteenFinished = "all_fifteen_finished"
    case marketTapThrough = "market_tap_through"
    case firstFollow = "first_follow"
    case reminderYes = "reminder_yes"
    case reminderNo = "reminder_no"
    case accountYes = "account_yes"
    case accountNo = "account_no"
    case inviteSent = "invite_sent"
    case openedNextDay = "opened_next_day"
    case openedWithinWeek = "opened_within_week"
    case d1BackYes = "d1_back_yes"
    case d1BackMaybe = "d1_back_maybe"
    case d1BackNo = "d1_back_no"
}

/// Strictly closed aggregate increment payload (`extra="forbid"` on `POST /api/funnel/count`).
nonisolated struct FunnelCountItem608A: Codable, Equatable, Sendable {
    let step: AnonymousFunnelStep608A
    let door: String
    let dayPt: String
    let appVersion: String
    let count: Int

    private enum CodingKeys: String, CodingKey {
        case step
        case door
        case dayPt = "day_pt"
        case appVersion = "app_version"
        case count
    }

    init(step: AnonymousFunnelStep608A, dayPt: String, appVersion: String) {
        self.step = step
        self.door = AnonymousFunnelCounts608A.appDoor
        self.dayPt = dayPt
        self.appVersion = appVersion
        self.count = 1
    }
}

/// Persisted pending record so offline launches retry on next session while within `±1` Pacific day.
nonisolated private struct PendingFunnelEntry608A: Codable {
    let item: FunnelCountItem608A
    var attempts: Int
}

/// Isolated `608: A` aggregate funnel counter for Door `S` (`#14566`).
///
/// Separate by construction from `APIClient`, `AuthManager`, `AnalyticsService`, `TelemetryConsent`,
/// and Firebase: uses an ephemeral `URLSession` with no cookies, no caches, no auth/session headers,
/// and sends ONLY `{step, door: "S", day_pt, app_version, count: 1}`.
nonisolated final class AnonymousFunnelCounts608A: @unchecked Sendable {
    static let shared = AnonymousFunnelCounts608A()

    static let appDoor = "S"
    static let endpointURL = URL(string: "https://api.bainluck.com/api/funnel/count")!
    static let allowedPayloadKeys: Set<String> = ["step", "door", "day_pt", "app_version", "count"]
    static let maxDeliveryAttempts = 3

    private enum StorageKey {
        static let initialized = "bl_608a_s_init"
        static let preexistingInstallExcluded = "bl_608a_s_preexisting_excluded"
        static let firstOpenDayPt = "bl_608a_s_first_open_day_pt"
        static let pendingQueue = "bl_608a_s_pending_queue"
        static func sentFlag(for step: AnonymousFunnelStep608A) -> String {
            "bl_608a_s_sent_\(step.rawValue)"
        }
    }

    /// Invokes `completion(true)` only when the server returns HTTP 2xx.
    typealias RequestSender = @Sendable (
        _ body: Data,
        _ url: URL,
        _ completion: @escaping @Sendable (Bool) -> Void
    ) -> Void

    static var isProductionDeliveryAllowed: Bool {
        #if DEBUG || targetEnvironment(simulator)
        return false
        #else
        return ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] == nil
        #endif
    }

    private static let pacificTimeZone = TimeZone(identifier: "America/Los_Angeles") ?? TimeZone(secondsFromGMT: -8 * 3600)!

    private static let defaultSession: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieAcceptPolicy = .never
        config.httpCookieStorage = nil
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        config.timeoutIntervalForRequest = 5
        config.timeoutIntervalForResource = 5
        return URLSession(configuration: config)
    }()

    private static let defaultSender: RequestSender = { body, url, completion in
        guard isProductionDeliveryAllowed else {
            completion(false)
            return
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpShouldHandleCookies = false
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        defaultSession.dataTask(with: request) { _, response, error in
            let statusCode = (response as? HTTPURLResponse)?.statusCode ?? 0
            completion(error == nil && (200...299).contains(statusCode))
        }.resume()
    }

    private let defaults: UserDefaults
    private let lock = NSLock()
    private let nowProvider: @Sendable () -> Date
    private let appVersionProvider: @Sendable () -> String?
    private let deliveryAllowed: @Sendable () -> Bool
    private let sender: RequestSender
    private var recordedInMemory: Set<AnonymousFunnelStep608A> = []
    private var pendingEntries: [AnonymousFunnelStep608A: PendingFunnelEntry608A] = [:]
    private var inFlightSteps: Set<AnonymousFunnelStep608A> = []

    init(
        defaults: UserDefaults = .standard,
        now: @escaping @Sendable () -> Date = { Date() },
        appVersionProvider: @escaping @Sendable () -> String? = {
            Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String
        },
        deliveryAllowed: @escaping @Sendable () -> Bool = {
            AnonymousFunnelCounts608A.isProductionDeliveryAllowed
        },
        sender: RequestSender? = nil
    ) {
        self.defaults = defaults
        self.nowProvider = now
        self.appVersionProvider = appVersionProvider
        self.deliveryAllowed = deliveryAllowed
        self.sender = sender ?? Self.defaultSender

        if let data = defaults.data(forKey: StorageKey.pendingQueue),
           let decoded = try? JSONDecoder().decode([PendingFunnelEntry608A].self, from: data) {
            for entry in decoded {
                pendingEntries[entry.item.step] = entry
            }
        }
    }

    // MARK: - Formatting helpers matching backend/app/routes/funnel.py

    static func pacificDayString(from date: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = pacificTimeZone
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.string(from: date)
    }

    static func pacificDayDelta(from earlierDayPt: String, to currentDayPt: String) -> Int? {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = pacificTimeZone
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        guard let earlier = formatter.date(from: earlierDayPt),
              let current = formatter.date(from: currentDayPt) else {
            return nil
        }
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = pacificTimeZone
        return cal.dateComponents([.day], from: cal.startOfDay(for: earlier), to: cal.startOfDay(for: current)).day
    }

    /// Strict `^\d{1,4}\.\d{1,4}\.\d{1,4}$` version string matching `_APP_VERSION_RE` on the backend.
    static func sanitizedAppVersion(_ raw: String?) -> String {
        guard let raw else { return "0.0.0" }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = trimmed.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 3,
              parts.allSatisfy({ part in
                  (1...4).contains(part.count) && part.unicodeScalars.allSatisfy { CharacterSet.decimalDigits.contains($0) }
              }) else {
            return "0.0.0"
        }
        return trimmed
    }

    static func encodeBatchBody(_ items: [FunnelCountItem608A]) -> Data? {
        guard !items.isEmpty else { return nil }
        if items.count == 1 {
            return try? JSONEncoder().encode(items[0])
        }
        struct Batch: Encodable {
            let items: [FunnelCountItem608A]
        }
        return try? JSONEncoder().encode(Batch(items: Array(items.prefix(AnonymousFunnelStep608A.allCases.count))))
    }

    // MARK: - Public Lifecycle & Step API

    /// Records `arrived` once per fresh install, evaluates `opened_next_day` / `opened_within_week`
    /// from the device's first-open Pacific calendar day, and flushes due counts.
    /// Pre-existing installs (detected on first `608: A` init before `424: A` initializes) are excluded
    /// so update-day opens never inflate the Door `S` funnel denominator.
    func handleAppLaunch(appVersion: String? = nil, date: Date? = nil) {
        let resolvedDate = date ?? nowProvider()
        let todayPt = Self.pacificDayString(from: resolvedDate)

        lock.lock()
        if !defaults.bool(forKey: StorageKey.initialized) {
            defaults.set(true, forKey: StorageKey.initialized)
            if isPreexistingInstallMarkerPresentLocked() {
                defaults.set(true, forKey: StorageKey.preexistingInstallExcluded)
            }
        }
        if defaults.bool(forKey: StorageKey.preexistingInstallExcluded) {
            lock.unlock()
            return
        }
        let firstDayPt: String
        if let existing = defaults.string(forKey: StorageKey.firstOpenDayPt), !existing.isEmpty {
            firstDayPt = existing
        } else {
            defaults.set(todayPt, forKey: StorageKey.firstOpenDayPt)
            firstDayPt = todayPt
        }
        let deltaDays = Self.pacificDayDelta(from: firstDayPt, to: todayPt)
        lock.unlock()

        _ = enqueueStep(.arrived, appVersion: appVersion, date: resolvedDate)

        if let deltaDays, deltaDays >= 1 {
            if deltaDays == 1 {
                _ = enqueueStep(.openedNextDay, appVersion: appVersion, date: resolvedDate)
            }
            if deltaDays <= 7 {
                _ = enqueueStep(.openedWithinWeek, appVersion: appVersion, date: resolvedDate)
            }
        }

        flush(date: resolvedDate)
    }

    @discardableResult
    func recordStep(
        _ step: AnonymousFunnelStep608A,
        flushImmediately: Bool = false,
        appVersion: String? = nil,
        date: Date? = nil
    ) -> Bool {
        let resolvedDate = date ?? nowProvider()
        let enqueued = enqueueStep(step, appVersion: appVersion, date: resolvedDate)
        if enqueued && flushImmediately {
            flush(date: resolvedDate)
        }
        return enqueued
    }

    func recordFirstCardAnswered() { _ = recordStep(.firstCardAnswered) }
    func recordEasyFinished() { _ = recordStep(.easyFinished, flushImmediately: true) }
    func recordAllFifteenFinished() { _ = recordStep(.allFifteenFinished, flushImmediately: true) }
    func recordMarketTapThrough() { _ = recordStep(.marketTapThrough) }
    func recordFirstFollow() { _ = recordStep(.firstFollow) }
    func recordReminderChoice(accepted: Bool) {
        _ = recordStep(accepted ? .reminderYes : .reminderNo, flushImmediately: true)
    }
    func recordAccountChoice(accepted: Bool) {
        _ = recordStep(accepted ? .accountYes : .accountNo, flushImmediately: true)
    }
    func recordInviteSent() { _ = recordStep(.inviteSent, flushImmediately: true) }
    func recordBackTomorrowChoice(_ choice: DailyGameBackTomorrowChoice12619) {
        let step: AnonymousFunnelStep608A
        switch choice {
        case .yes: step = .d1BackYes
        case .maybe: step = .d1BackMaybe
        case .no: step = .d1BackNo
        }
        _ = recordStep(step, flushImmediately: true)
    }

    /// Flushes any due queued steps for Door `S` whose `day_pt` is still within `±1` Pacific day.
    func flush(date: Date? = nil) {
        let resolvedDate = date ?? nowProvider()
        let todayPt = Self.pacificDayString(from: resolvedDate)

        lock.lock()
        // Drop entries older than ±1 Pacific day (server rejects older day_pt) or over attempt cap.
        var removedStale = false
        for (step, entry) in pendingEntries {
            let delta = Self.pacificDayDelta(from: entry.item.dayPt, to: todayPt)
            if delta == nil || abs(delta!) > 1 || entry.attempts >= Self.maxDeliveryAttempts {
                pendingEntries.removeValue(forKey: step)
                removedStale = true
            }
        }
        if removedStale {
            persistPendingLocked()
        }

        guard deliveryAllowed() else {
            lock.unlock()
            return
        }

        var dispatchItems: [FunnelCountItem608A] = []
        for step in AnonymousFunnelStep608A.allCases {
            guard !inFlightSteps.contains(step),
                  !defaults.bool(forKey: StorageKey.sentFlag(for: step)),
                  var entry = pendingEntries[step],
                  entry.attempts < Self.maxDeliveryAttempts else {
                continue
            }
            entry.attempts += 1
            pendingEntries[step] = entry
            inFlightSteps.insert(step)
            dispatchItems.append(entry.item)
        }
        if !dispatchItems.isEmpty {
            persistPendingLocked()
        }
        lock.unlock()

        guard !dispatchItems.isEmpty,
              let body = Self.encodeBatchBody(dispatchItems) else {
            if !dispatchItems.isEmpty {
                finishBatch(steps: dispatchItems.map(\.step), succeeded: false)
            }
            return
        }

        let steps = dispatchItems.map(\.step)
        sender(body, Self.endpointURL) { [weak self] succeeded in
            self?.finishBatch(steps: steps, succeeded: succeeded)
        }
    }

    // MARK: - Internals

    private func isPreexistingInstallMarkerPresentLocked() -> Bool {
        defaults.bool(forKey: FirstRunStorageKeys212A.onboardedKey)
            || defaults.string(forKey: TelemetryConsent.storageKey) != nil
            || defaults.integer(forKey: AnonymousLifecycleCounts424A.sessionCountStorageName) > 0
            || defaults.bool(forKey: "bl_424a_init")
    }

    private func enqueueStep(
        _ step: AnonymousFunnelStep608A,
        appVersion: String?,
        date: Date
    ) -> Bool {
        let todayPt = Self.pacificDayString(from: date)
        let version = Self.sanitizedAppVersion(appVersion ?? appVersionProvider())

        lock.lock()
        defer { lock.unlock() }

        if defaults.bool(forKey: StorageKey.preexistingInstallExcluded)
            || recordedInMemory.contains(step)
            || defaults.bool(forKey: StorageKey.sentFlag(for: step))
            || pendingEntries[step] != nil
            || inFlightSteps.contains(step) {
            return false
        }

        recordedInMemory.insert(step)
        let item = FunnelCountItem608A(step: step, dayPt: todayPt, appVersion: version)
        pendingEntries[step] = PendingFunnelEntry608A(item: item, attempts: 0)
        persistPendingLocked()
        return true
    }

    private func finishBatch(steps: [AnonymousFunnelStep608A], succeeded: Bool) {
        lock.lock()
        for step in steps {
            inFlightSteps.remove(step)
            if succeeded {
                defaults.set(true, forKey: StorageKey.sentFlag(for: step))
                pendingEntries.removeValue(forKey: step)
            } else if let entry = pendingEntries[step], entry.attempts >= Self.maxDeliveryAttempts {
                pendingEntries.removeValue(forKey: step)
            }
        }
        persistPendingLocked()
        lock.unlock()
    }

    private func persistPendingLocked() {
        let ordered = AnonymousFunnelStep608A.allCases.compactMap { pendingEntries[$0] }
        if ordered.isEmpty {
            defaults.removeObject(forKey: StorageKey.pendingQueue)
        } else if let encoded = try? JSONEncoder().encode(ordered) {
            defaults.set(encoded, forKey: StorageKey.pendingQueue)
        }
    }

    func resetForTests() {
        lock.lock()
        recordedInMemory.removeAll()
        pendingEntries.removeAll()
        inFlightSteps.removeAll()
        defaults.removeObject(forKey: StorageKey.initialized)
        defaults.removeObject(forKey: StorageKey.preexistingInstallExcluded)
        defaults.removeObject(forKey: StorageKey.firstOpenDayPt)
        defaults.removeObject(forKey: StorageKey.pendingQueue)
        for step in AnonymousFunnelStep608A.allCases {
            defaults.removeObject(forKey: StorageKey.sentFlag(for: step))
        }
        lock.unlock()
    }
}
