import Foundation

/// Strictly isolated local `"played today"` tracker and `569: A` Day-N return ping.
///
/// Mirrors `AnonymousLifecycleCounts424A`'s privacy boundary:
/// - Zero user, device, session, install, vendor, or advertising identifier is created, stored, or sent.
/// - Stores ONLY calendar-date strings in Pacific Time (`America/Los_Angeles`) plus the last completed
///   local summary for same-day revisit on this device.
/// - Condition 3 of `#12619` PR 1: `defaultEndpointURL` is `nil` in this PR so the Day-N ping sends
///   nothing over the network until the owner-approved server endpoint exists.
final class DailyGameReturnPing12619: @unchecked Sendable {
    static let shared = DailyGameReturnPing12619()

    /// Held at `nil` until the backend Day-N counter route exists (`569: A` + `#12619` PR 1 condition 3).
    static let defaultEndpointURL: URL? = nil
    static let allowedPayloadKeys: Set<String> = ["first_played_date", "day_n", "event"]
    static let pacificTimeZone = TimeZone(identifier: "America/Los_Angeles")!

    private enum StorageKey {
        static let firstPlayedDayPT = "bl_12619_first_played_day_pt"
        static let playedTodayDayPT = "bl_12619_played_today_day_pt"
        static let lastPingSentDayPT = "bl_12619_last_ping_sent_day_pt"
        static let localAnswersDayPT = "bl_12619_local_answers_day_pt"
        static let inProgress = "bl_12619_unfinished_game"
        static let localAnswersData = "bl_12619_local_answers_json"
        static let betCheckAnswered = "bl_12619_bet_check_answered"
        static let playedDaysHistoryPT = "bl_12619_played_days_pt"
        static let backTomorrowDayPT = "bl_12619_back_tomorrow_day_pt"
        static let backTomorrowChoice = "bl_12619_back_tomorrow_choice"
        static let pendingBackTomorrowDayPT = "bl_12619_pending_back_tomorrow_day_pt"
        static let pendingBackTomorrowChoice = "bl_12619_pending_back_tomorrow_choice"
        static let challengeSentDayPT = "bl_12619_challenge_sent_day_pt"
    }

    typealias PayloadSender = @Sendable (
        _ payload: [String: Any],
        _ url: URL,
        _ completion: @escaping @Sendable (Bool) -> Void
    ) -> Void

    nonisolated struct CompletionSnapshot: Codable, Equatable, Sendable {
        let dayPT: String
        let answers: [Int?]
        let timedOutIndices: [Int]
        let stepTimes: [Int]?
        let packVersion: String?
        let accountUserID: String?

        init(
            dayPT: String,
            answers: [Int?],
            timedOutIndices: [Int],
            stepTimes: [Int]? = nil,
            packVersion: String? = nil,
            accountUserID: String? = nil
        ) {
            self.dayPT = dayPT
            self.answers = answers
            self.timedOutIndices = timedOutIndices
            self.stepTimes = stepTimes
            self.packVersion = packVersion
            self.accountUserID = accountUserID
        }
    }

    private let defaults: UserDefaults
    private let lock = NSLock()
    private let endpointURLProvider: @Sendable () -> URL?
    private let deliveryAllowed: @Sendable () -> Bool
    private let sender: PayloadSender

    private static let ephemeralSession: URLSession = {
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

    init(
        defaults: UserDefaults = .standard,
        endpointURLProvider: @escaping @Sendable () -> URL? = { DailyGameReturnPing12619.defaultEndpointURL },
        deliveryAllowed: @escaping @Sendable () -> Bool = { AnonymousLifecycleCounts424A.isProductionDeliveryAllowed },
        sender: PayloadSender? = nil
    ) {
        self.defaults = defaults
        self.endpointURLProvider = endpointURLProvider
        self.deliveryAllowed = deliveryAllowed
        self.sender = sender ?? { payload, url, completion in
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpShouldHandleCookies = false
            do {
                request.httpBody = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
            } catch {
                completion(false)
                return
            }
            Self.ephemeralSession.dataTask(with: request) { _, response, _ in
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                completion((200...299).contains(status))
            }.resume()
        }
    }

    /// True if this phone already reached the 5-card Easy milestone on `dayPT`,
    /// or has a local completion saved for `dayPT` without network.
    func isPlayedToday(dayPT: String) -> Bool {
        lock.lock()
        defer { lock.unlock() }
        if defaults.string(forKey: StorageKey.playedTodayDayPT) == dayPT {
            return true
        }
        return defaults.string(forKey: StorageKey.localAnswersDayPT) == dayPT
            && defaults.data(forKey: StorageKey.localAnswersData) != nil
    }

    /// True once this device has finished at least one Daily game (`Call 214`).
    func hasFinishedAnyGame() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return defaults.data(forKey: StorageKey.localAnswersData) != nil
    }

    /// Stored first-played Pacific calendar day (`YYYY-MM-DD`), if any.
    func firstPlayedDayPT() -> String? {
        lock.lock()
        defer { lock.unlock() }
        return defaults.string(forKey: StorageKey.firstPlayedDayPT)
    }

    /// Whole Pacific-calendar days elapsed between `firstDay` and `currentDay`, clamped to `>= 0`.
    static func dayNumber(firstPlayedDayPT firstDay: String, on currentDay: String) -> Int? {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = pacificTimeZone
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = pacificTimeZone
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"
        guard let d0 = formatter.date(from: firstDay),
              let d1 = formatter.date(from: currentDay) else {
            return nil
        }
        let comps = calendar.dateComponents([.day], from: calendar.startOfDay(for: d0), to: calendar.startOfDay(for: d1))
        return max(0, comps.day ?? 0)
    }

    /// Records `"played today"` on device when 5 Easy cards finish and prepares the
    /// identifier-free `569: A` ping. Sends nothing while `endpointURLProvider()` is `nil`.
    @discardableResult
    func recordPlayedToday(dayPT: String) -> [String: Any]? {
        lock.lock()
        defaults.set(dayPT, forKey: StorageKey.playedTodayDayPT)
        recordPlayedDayHistoryLocked(dayPT)

        let firstDay: String
        if let stored = defaults.string(forKey: StorageKey.firstPlayedDayPT), !stored.isEmpty, stored <= dayPT {
            firstDay = stored
        } else {
            firstDay = dayPT
            defaults.set(dayPT, forKey: StorageKey.firstPlayedDayPT)
        }

        let alreadySentToday = defaults.string(forKey: StorageKey.lastPingSentDayPT) == dayPT
        let dayN = Self.dayNumber(firstPlayedDayPT: firstDay, on: dayPT) ?? 0
        lock.unlock()

        let payload: [String: Any] = [
            "first_played_date": firstDay,
            "day_n": dayN,
            "event": "daily_game_played",
        ]
        guard Set(payload.keys).isSubset(of: Self.allowedPayloadKeys) else { return nil }
        guard !alreadySentToday,
              let url = endpointURLProvider(),
              deliveryAllowed() else {
            return payload
        }

        sender(payload, url) { [weak self] succeeded in
            guard let self, succeeded else { return }
            self.lock.lock()
            self.defaults.set(dayPT, forKey: StorageKey.lastPingSentDayPT)
            self.lock.unlock()
        }
        return payload
    }

    private struct InProgress: Codable {
        let cardIDs: [String]
        let snapshot: CompletionSnapshot
    }

    func saveInProgress(_ snapshot: CompletionSnapshot, cardIDs: [String]) {
        guard let data = try? JSONEncoder().encode(InProgress(cardIDs: cardIDs, snapshot: snapshot)) else { return }
        lock.lock()
        defer { lock.unlock() }
        defaults.set(data, forKey: StorageKey.inProgress)
    }

    func loadInProgress(
        for pack: DailyGamePack12619,
        expectedPackVersion: String? = nil
    ) -> CompletionSnapshot? {
        lock.lock()
        defer { lock.unlock() }
        guard let data = defaults.data(forKey: StorageKey.inProgress),
              let saved = try? JSONDecoder().decode(InProgress.self, from: data),
              saved.snapshot.dayPT == pack.id,
              saved.cardIDs == pack.cards.map(\.id),
              saved.snapshot.packVersion == expectedPackVersion,
              !saved.snapshot.answers.isEmpty,
              saved.snapshot.answers.count < pack.cards.count else { return nil }
        return saved.snapshot
    }

    func saveLocalCompletion(_ snapshot: CompletionSnapshot) {
        guard let data = try? JSONEncoder().encode(snapshot) else { return }
        lock.lock()
        defaults.removeObject(forKey: StorageKey.inProgress)
        defaults.set(snapshot.dayPT, forKey: StorageKey.localAnswersDayPT)
        defaults.set(data, forKey: StorageKey.localAnswersData)
        recordPlayedDayHistoryLocked(snapshot.dayPT)
        lock.unlock()
    }

    func loadLocalCompletion(for dayPT: String) -> CompletionSnapshot? {
        lock.lock()
        let storedDay = defaults.string(forKey: StorageKey.localAnswersDayPT)
        let data = defaults.data(forKey: StorageKey.localAnswersData)
        lock.unlock()
        guard storedDay == dayPT, let data else { return nil }
        return try? JSONDecoder().decode(CompletionSnapshot.self, from: data)
    }

    /// Clears only the specified day's stale local completion and in-progress snapshot
    /// (e.g. after a `409 daily_pack_changed` when starting a fresh run), leaving prior days'
    /// played history untouched.
    func clearLocalCompletion(for dayPT: String) {
        lock.lock()
        if defaults.string(forKey: StorageKey.localAnswersDayPT) == dayPT {
            defaults.removeObject(forKey: StorageKey.localAnswersDayPT)
            defaults.removeObject(forKey: StorageKey.localAnswersData)
        }
        if let data = defaults.data(forKey: StorageKey.inProgress),
           let saved = try? JSONDecoder().decode(InProgress.self, from: data),
           saved.snapshot.dayPT == dayPT {
            defaults.removeObject(forKey: StorageKey.inProgress)
        }
        lock.unlock()
    }

    var hasAnsweredBetCheck: Bool {
        lock.lock()
        defer { lock.unlock() }
        return defaults.bool(forKey: StorageKey.betCheckAnswered)
    }

    func recordBetCheckAnswered() {
        lock.lock()
        defaults.set(true, forKey: StorageKey.betCheckAnswered)
        lock.unlock()
    }

    func saveBackTomorrowChoice(_ choice: DailyGameBackTomorrowChoice12619, for dayPT: String) {
        lock.lock()
        defaults.set(dayPT, forKey: StorageKey.backTomorrowDayPT)
        defaults.set(choice.rawValue, forKey: StorageKey.backTomorrowChoice)
        lock.unlock()
    }

    func loadBackTomorrowChoice(for dayPT: String) -> DailyGameBackTomorrowChoice12619? {
        lock.lock()
        let storedDay = defaults.string(forKey: StorageKey.backTomorrowDayPT)
        let raw = defaults.string(forKey: StorageKey.backTomorrowChoice)
        lock.unlock()
        guard storedDay == dayPT, let raw else { return nil }
        return DailyGameBackTomorrowChoice12619(rawValue: raw)
    }

    func savePendingBackTomorrowChoice(_ choice: DailyGameBackTomorrowChoice12619, for dayPT: String) {
        lock.lock()
        defaults.set(dayPT, forKey: StorageKey.pendingBackTomorrowDayPT)
        defaults.set(choice.rawValue, forKey: StorageKey.pendingBackTomorrowChoice)
        lock.unlock()
    }

    func loadPendingBackTomorrowChoice(for dayPT: String) -> DailyGameBackTomorrowChoice12619? {
        lock.lock()
        let storedDay = defaults.string(forKey: StorageKey.pendingBackTomorrowDayPT)
        let raw = defaults.string(forKey: StorageKey.pendingBackTomorrowChoice)
        lock.unlock()
        guard storedDay == dayPT, let raw else { return nil }
        return DailyGameBackTomorrowChoice12619(rawValue: raw)
    }

    func clearPendingBackTomorrowChoice(for dayPT: String? = nil) {
        lock.lock()
        let shouldClear: Bool
        if let dayPT {
            shouldClear = defaults.string(forKey: StorageKey.pendingBackTomorrowDayPT) == dayPT
        } else {
            shouldClear = true
        }
        if shouldClear {
            defaults.removeObject(forKey: StorageKey.pendingBackTomorrowDayPT)
            defaults.removeObject(forKey: StorageKey.pendingBackTomorrowChoice)
        }
        lock.unlock()
    }

    func saveChallengeInviteSent(for dayPT: String) {
        let trimmed = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        lock.lock()
        defaults.set(trimmed, forKey: StorageKey.challengeSentDayPT)
        lock.unlock()
    }

    func hasSentChallengeInvite(for dayPT: String) -> Bool {
        lock.lock()
        let storedDay = defaults.string(forKey: StorageKey.challengeSentDayPT)
        lock.unlock()
        return storedDay == dayPT
    }

    /// Distinct Pacific calendar days recorded as played on this device (`#15310`).
    func playedDaysCount() -> Int {
        lock.lock()
        let count = playedDaysSetLocked().count
        lock.unlock()
        return count
    }

    /// Current consecutive Pacific-day streak ending today (`referenceDayPT`) or still active from yesterday.
    func currentStreak(on referenceDayPT: String = DailyGameBadge625A.pacificDayString()) -> Int {
        lock.lock()
        let playedDays = playedDaysSetLocked()
        lock.unlock()

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = Self.pacificTimeZone
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = Self.pacificTimeZone
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd"

        guard let refDate = formatter.date(from: referenceDayPT) else { return 0 }
        let startAnchor: Date
        if playedDays.contains(referenceDayPT) {
            startAnchor = refDate
        } else if let yesterday = calendar.date(byAdding: .day, value: -1, to: refDate),
                  playedDays.contains(formatter.string(from: yesterday)) {
            startAnchor = yesterday
        } else {
            return 0
        }

        var streak = 0
        var cursor = startAnchor
        while playedDays.contains(formatter.string(from: cursor)) {
            streak += 1
            guard let prev = calendar.date(byAdding: .day, value: -1, to: cursor) else { break }
            cursor = prev
        }
        return streak
    }

    private func playedDaysSetLocked() -> Set<String> {
        var playedDays = Set(defaults.stringArray(forKey: StorageKey.playedDaysHistoryPT) ?? [])
        if let today = defaults.string(forKey: StorageKey.playedTodayDayPT), !today.isEmpty {
            playedDays.insert(today)
        }
        if let local = defaults.string(forKey: StorageKey.localAnswersDayPT),
           !local.isEmpty,
           defaults.data(forKey: StorageKey.localAnswersData) != nil {
            playedDays.insert(local)
        }
        return playedDays
    }

    private func recordPlayedDayHistoryLocked(_ dayPT: String) {
        let trimmed = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        var history = defaults.stringArray(forKey: StorageKey.playedDaysHistoryPT) ?? []
        if !history.contains(trimmed) {
            history.append(trimmed)
            history.sort()
            if history.count > 400 {
                history.removeFirst(history.count - 400)
            }
            defaults.set(history, forKey: StorageKey.playedDaysHistoryPT)
        }
    }

    func resetForTests() {
        lock.lock()
        defaults.removeObject(forKey: StorageKey.firstPlayedDayPT)
        defaults.removeObject(forKey: StorageKey.playedTodayDayPT)
        defaults.removeObject(forKey: StorageKey.lastPingSentDayPT)
        defaults.removeObject(forKey: StorageKey.localAnswersDayPT)
        defaults.removeObject(forKey: StorageKey.localAnswersData)
        defaults.removeObject(forKey: StorageKey.inProgress)
        defaults.removeObject(forKey: StorageKey.betCheckAnswered)
        defaults.removeObject(forKey: StorageKey.playedDaysHistoryPT)
        defaults.removeObject(forKey: StorageKey.backTomorrowDayPT)
        defaults.removeObject(forKey: StorageKey.backTomorrowChoice)
        defaults.removeObject(forKey: StorageKey.pendingBackTomorrowDayPT)
        defaults.removeObject(forKey: StorageKey.pendingBackTomorrowChoice)
        defaults.removeObject(forKey: StorageKey.challengeSentDayPT)
        lock.unlock()
    }
}
