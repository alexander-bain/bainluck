import Combine
import Foundation

/// Thumbs vote for a revealed Daily card (`#15018`, matching `POST /api/guess/rate`).
nonisolated enum DailyGameCardRatingVote15018: String, Codable, Sendable, Equatable {
    case up
    case down
}

/// Optional one-tap reason sent after a thumb down on a Daily card (`#15020`, Decision `686: A`).
nonisolated enum DailyGameCardDownvoteReason15020: String, CaseIterable, Codable, Sendable, Equatable, Identifiable {
    case unknownSubject = "unknown_subject"
    case tooHard = "too_hard"
    case confusing = "confusing"
    case notInteresting = "not_interesting"

    var id: String { rawValue }
}

/// Exact payload accepted by `POST /api/guess/rate` (`GuessCardRatingRequest`, `extra="forbid"`).
nonisolated struct DailyGameCardRatingRequest15018: Encodable, Sendable, Equatable {
    let day: String
    let cardId: String
    let target: String
    let vote: DailyGameCardRatingVote15018
    let reason: DailyGameCardDownvoteReason15020?

    enum CodingKeys: String, CodingKey {
        case day
        case cardId = "card_id"
        case target
        case vote
        case reason
    }

    init(
        day: String,
        cardId: String,
        target: String = "card",
        vote: DailyGameCardRatingVote15018,
        reason: DailyGameCardDownvoteReason15020? = nil
    ) {
        self.day = day.trimmingCharacters(in: .whitespacesAndNewlines)
        self.cardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        self.target = target
        self.vote = vote
        self.reason = reason
    }
}

/// Response returned by `POST /api/guess/rate`.
nonisolated struct DailyGameCardRatingResponse15018: Decodable, Sendable, Equatable {
    let status: String
    let day: String
    let cardId: String
    let target: String
    let vote: String

    init(status: String, day: String, cardId: String, target: String, vote: String) {
        self.status = status
        self.day = day
        self.cardId = cardId
        self.target = target
        self.vote = vote
    }
}

/// Device-local per-day cache of confirmed card ratings and downvote reasons so voted controls
/// stay marked and locked across revisits on the same device.
final class DailyGameCardRatingStore15018: @unchecked Sendable {
    static let shared = DailyGameCardRatingStore15018()

    private static let voteKeyPrefix = "bainluck_guess_card_rating_v1:"
    private static let reasonKeyPrefix = "bainluck_guess_card_reason_v1:"
    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    private static func storageKey(prefix: String, day: String) -> String? {
        let clean = day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return nil }
        return "\(prefix)\(clean)"
    }

    func vote(forDay day: String, cardId: String) -> DailyGameCardRatingVote15018? {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty,
              let key = Self.storageKey(prefix: Self.voteKeyPrefix, day: day) else { return nil }
        lock.lock()
        let dict = defaults.dictionary(forKey: key) as? [String: String]
        let raw = dict?[cleanCardId]
        lock.unlock()
        guard let raw else { return nil }
        return DailyGameCardRatingVote15018(rawValue: raw)
    }

    /// #16312: the cards whose latest thumb on this device is down. A vote is kept under the day it
    /// was given, so a card thumbed up on a later day is not in the set.
    func votedDownCardIds() -> Set<String> {
        lock.lock()
        let saved = defaults.dictionaryRepresentation().filter { $0.key.hasPrefix(Self.voteKeyPrefix) }
        lock.unlock()
        var latest: [String: String] = [:]
        for key in saved.keys.sorted() {
            guard let votes = saved[key] as? [String: String] else { continue }
            latest.merge(votes) { _, newer in newer }
        }
        let down = DailyGameCardRatingVote15018.down.rawValue
        return Set(latest.filter { $0.value == down }.keys)
    }

    func saveVote(_ vote: DailyGameCardRatingVote15018, day: String, cardId: String) {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty,
              let key = Self.storageKey(prefix: Self.voteKeyPrefix, day: day) else { return }
        lock.lock()
        var dict = defaults.dictionary(forKey: key) as? [String: String] ?? [:]
        dict[cleanCardId] = vote.rawValue
        defaults.set(dict, forKey: key)
        lock.unlock()
    }

    func reason(forDay day: String, cardId: String) -> DailyGameCardDownvoteReason15020? {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty,
              let key = Self.storageKey(prefix: Self.reasonKeyPrefix, day: day) else { return nil }
        lock.lock()
        let dict = defaults.dictionary(forKey: key) as? [String: String]
        let raw = dict?[cleanCardId]
        lock.unlock()
        guard let raw else { return nil }
        return DailyGameCardDownvoteReason15020(rawValue: raw)
    }

    func saveReason(_ reason: DailyGameCardDownvoteReason15020, day: String, cardId: String) {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty,
              let key = Self.storageKey(prefix: Self.reasonKeyPrefix, day: day) else { return }
        lock.lock()
        var dict = defaults.dictionary(forKey: key) as? [String: String] ?? [:]
        dict[cleanCardId] = reason.rawValue
        defaults.set(dict, forKey: key)
        lock.unlock()
    }

    func clearReason(day: String, cardId: String) {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty,
              let key = Self.storageKey(prefix: Self.reasonKeyPrefix, day: day) else { return }
        lock.lock()
        if var dict = defaults.dictionary(forKey: key) as? [String: String] {
            dict.removeValue(forKey: cleanCardId)
            if dict.isEmpty {
                defaults.removeObject(forKey: key)
            } else {
                defaults.set(dict, forKey: key)
            }
        }
        lock.unlock()
    }
}

/// Coordinates `"Was this a good card?"` voting and follow-up thumb-down reasons (`#15018`, `#15020`).
///
/// Both taps mark the choice optimistically on tap and send `POST /api/guess/rate` in the
/// background without blocking `"Next card"`. On failure, the optimistic mark reverts and
/// `"Not saved. Tap again."` appears below the bar so the player can try again.
@MainActor
final class DailyGameCardRatingController15018: ObservableObject {
    @Published private(set) var votesByKey: [String: DailyGameCardRatingVote15018] = [:]
    @Published private(set) var sendingKeys: Set<String> = []
    @Published private(set) var voteErrorsByKey: [String: String] = [:]
    @Published private(set) var reasonsByKey: [String: DailyGameCardDownvoteReason15020] = [:]
    @Published private(set) var sendingReasonKeys: Set<String> = []
    @Published private(set) var reasonErrorsByKey: [String: String] = [:]

    private let store: DailyGameCardRatingStore15018
    private let submitter: @MainActor (DailyGameCardRatingRequest15018) async throws -> DailyGameCardRatingResponse15018

    init(
        store: DailyGameCardRatingStore15018? = nil,
        submitter: (@MainActor (DailyGameCardRatingRequest15018) async throws -> DailyGameCardRatingResponse15018)? = nil
    ) {
        self.store = store ?? .shared
        self.submitter = submitter ?? { body in
            try await APIClient.shared.submitDailyGameCardRating(body)
        }
    }

    private static func key(day: String, cardId: String) -> String? {
        let cleanDay = day.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanCard = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanDay.isEmpty, !cleanCard.isEmpty else { return nil }
        return "\(cleanDay)|\(cleanCard)"
    }

    func vote(forDay day: String, cardId: String) -> DailyGameCardRatingVote15018? {
        guard let k = Self.key(day: day, cardId: cardId) else { return nil }
        if let cached = votesByKey[k] {
            return cached
        }
        return store.vote(forDay: day, cardId: cardId)
    }

    func isSending(day: String, cardId: String) -> Bool {
        guard let k = Self.key(day: day, cardId: cardId) else { return false }
        return sendingKeys.contains(k)
    }

    func isLocked(day: String, cardId: String) -> Bool {
        vote(forDay: day, cardId: cardId) != nil || isSending(day: day, cardId: cardId)
    }

    func reason(forDay day: String, cardId: String) -> DailyGameCardDownvoteReason15020? {
        guard let k = Self.key(day: day, cardId: cardId) else { return nil }
        if let cached = reasonsByKey[k] {
            return cached
        }
        return store.reason(forDay: day, cardId: cardId)
    }

    func isSendingReason(day: String, cardId: String) -> Bool {
        guard let k = Self.key(day: day, cardId: cardId) else { return false }
        return sendingReasonKeys.contains(k)
    }

    func errorMessage(forDay day: String, cardId: String) -> String? {
        guard let k = Self.key(day: day, cardId: cardId) else { return nil }
        return voteErrorsByKey[k] ?? reasonErrorsByKey[k]
    }

    func submitVote(
        day: String,
        cardId: String,
        vote: DailyGameCardRatingVote15018
    ) async {
        guard let k = Self.key(day: day, cardId: cardId) else { return }
        guard self.vote(forDay: day, cardId: cardId) == nil, !sendingKeys.contains(k) else { return }

        let previousVote = votesByKey[k]
        voteErrorsByKey[k] = nil
        votesByKey[k] = vote
        sendingKeys.insert(k)
        defer { sendingKeys.remove(k) }

        let request = DailyGameCardRatingRequest15018(
            day: day,
            cardId: cardId,
            target: "card",
            vote: vote
        )
        do {
            _ = try await submitter(request)
            store.saveVote(vote, day: day, cardId: cardId)
        } catch {
            votesByKey[k] = previousVote
            reasonsByKey[k] = nil
            reasonErrorsByKey[k] = nil
            store.clearReason(day: day, cardId: cardId)
            voteErrorsByKey[k] = DailyGameCopy12619.cardRatingNotSaved
        }
    }

    func submitReason(
        day: String,
        cardId: String,
        reason: DailyGameCardDownvoteReason15020
    ) async {
        guard let k = Self.key(day: day, cardId: cardId) else { return }
        guard vote(forDay: day, cardId: cardId) == .down,
              self.reason(forDay: day, cardId: cardId) == nil,
              !sendingKeys.contains(k),
              !sendingReasonKeys.contains(k) else {
            return
        }

        let previousReason = reasonsByKey[k]
        reasonErrorsByKey[k] = nil
        reasonsByKey[k] = reason
        sendingReasonKeys.insert(k)
        defer { sendingReasonKeys.remove(k) }

        let request = DailyGameCardRatingRequest15018(
            day: day,
            cardId: cardId,
            target: "card",
            vote: .down,
            reason: reason
        )
        do {
            _ = try await submitter(request)
            store.saveReason(reason, day: day, cardId: cardId)
        } catch {
            reasonsByKey[k] = previousReason
            reasonErrorsByKey[k] = DailyGameCopy12619.cardRatingNotSaved
        }
    }
}
