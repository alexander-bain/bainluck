import Combine
import Foundation

/// Thumbs vote for a revealed Daily card (`#15018`, matching `POST /api/guess/rate`).
nonisolated enum DailyGameCardRatingVote15018: String, Codable, Sendable, Equatable {
    case up
    case down
}

/// Exact payload accepted by `POST /api/guess/rate` (`GuessCardRatingRequest`, `extra="forbid"`).
nonisolated struct DailyGameCardRatingRequest15018: Encodable, Sendable, Equatable {
    let day: String
    let cardId: String
    let target: String
    let vote: DailyGameCardRatingVote15018

    enum CodingKeys: String, CodingKey {
        case day
        case cardId = "card_id"
        case target
        case vote
    }

    init(
        day: String,
        cardId: String,
        target: String = "card",
        vote: DailyGameCardRatingVote15018
    ) {
        self.day = day.trimmingCharacters(in: .whitespacesAndNewlines)
        self.cardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        self.target = target
        self.vote = vote
    }
}

/// Response returned by `POST /api/guess/rate`.
nonisolated struct DailyGameCardRatingResponse15018: Decodable, Sendable, Equatable {
    let status: String
    let day: String
    let cardId: String
    let target: String
    let vote: String

    enum CodingKeys: String, CodingKey {
        case status
        case day
        case cardId = "card_id"
        case target
        case vote
    }

    init(status: String, day: String, cardId: String, target: String, vote: String) {
        self.status = status
        self.day = day
        self.cardId = cardId
        self.target = target
        self.vote = vote
    }
}

/// Device-local per-day cache of confirmed card ratings so a voted card stays marked and locked.
final class DailyGameCardRatingStore15018: @unchecked Sendable {
    static let shared = DailyGameCardRatingStore15018()

    private static let keyPrefix = "bainluck_guess_card_rating_v1:"
    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    private static func storageKey(for day: String) -> String? {
        let clean = day.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return nil }
        return "\(keyPrefix)\(clean)"
    }

    func vote(forDay day: String, cardId: String) -> DailyGameCardRatingVote15018? {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty, let key = Self.storageKey(for: day) else { return nil }
        lock.lock()
        let dict = defaults.dictionary(forKey: key) as? [String: String]
        let raw = dict?[cleanCardId]
        lock.unlock()
        guard let raw else { return nil }
        return DailyGameCardRatingVote15018(rawValue: raw)
    }

    func saveVote(_ vote: DailyGameCardRatingVote15018, day: String, cardId: String) {
        let cleanCardId = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanCardId.isEmpty, let key = Self.storageKey(for: day) else { return }
        lock.lock()
        var dict = defaults.dictionary(forKey: key) as? [String: String] ?? [:]
        dict[cleanCardId] = vote.rawValue
        defaults.set(dict, forKey: key)
        lock.unlock()
    }
}

/// Coordinates `"Was this a good card?"` voting on each Daily reveal (`#15018`).
///
/// One tap sends `POST /api/guess/rate` in the background without blocking `"Next card"`.
/// On success, the chosen thumb stays marked and both thumbs lock for that card.
/// On failure, no error is shown over the game and the thumb stays unmarked so it can be tapped again.
@MainActor
final class DailyGameCardRatingController15018: ObservableObject {
    @Published private(set) var votesByKey: [String: DailyGameCardRatingVote15018] = [:]
    @Published private(set) var sendingKeys: Set<String> = []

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

    func submitVote(
        day: String,
        cardId: String,
        vote: DailyGameCardRatingVote15018
    ) async {
        guard let k = Self.key(day: day, cardId: cardId) else { return }
        guard self.vote(forDay: day, cardId: cardId) == nil, !sendingKeys.contains(k) else { return }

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
            votesByKey[k] = vote
        } catch {
            // Acceptance 2 (#15018): a failed send shows no error over the game;
            // the thumb stays unmarked and can be tapped again.
        }
    }
}
