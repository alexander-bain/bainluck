import Foundation

/// On-device persistence for link-shared Showdown rounds (#15350).
/// Stores per-round draft progress and private seat tokens so:
/// 1. Returning senders see waiting / completed status immediately.
/// 2. Any retry of `POST /entries` reuses the exact pre-persisted `seat_token`.
nonisolated struct ShowdownLinkStore15350: Sendable {
    static let defaultKey = "bl_15350_showdown_link_rounds"
    static let messagesAppGroupIdentifier = "group.com.bainluck.Bain-Luck"
    static let messagesStorageKey = "bl_15351_messages_showdown_rounds"
    static let signedInNicknameKey = "bl_15351_signed_in_player_nickname"
    static let maxRetainedRounds = 12
    static let maxAgeSeconds: TimeInterval = 35 * 24 * 3600

    private let defaults: UserDefaults
    private let storageKey: String

    init(defaults: UserDefaults = .standard, key: String = ShowdownLinkStore15350.defaultKey) {
        self.defaults = defaults
        #if BAINLUCK_MESSAGES_EXTENSION
        self.storageKey = key + ".messages"
        #else
        let owner = GroupingMachineryGate12288.activeUser.map { String($0.id) } ?? "guest"
        self.storageKey = key + "." + owner
        #endif
    }

    static func messagesSharedDefaults() -> UserDefaults {
        UserDefaults(suiteName: messagesAppGroupIdentifier) ?? .standard
    }

    /// Checks all characters of an unclipped token (after control/apostrophe normalization)
    /// so disallowed characters past the 12-character display cap still fail validation.
    private static func isAllowedUnclippedToken(_ raw: String) -> Bool {
        var normalized = ""
        normalized.reserveCapacity(raw.count)
        for scalar in raw.unicodeScalars {
            let v = scalar.value
            if v <= 0x1F || v == 0x7F {
                normalized.append(" ")
            } else {
                normalized.unicodeScalars.append(scalar)
            }
        }
        let folded = normalized
            .precomposedStringWithCanonicalMapping
            .replacingOccurrences(of: "\u{2019}", with: "'")
            .replacingOccurrences(of: "\u{2018}", with: "'")
            .replacingOccurrences(of: "\u{02BC}", with: "'")
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !folded.isEmpty else { return false }
        var hasLetterOrDigit = false
        for scalar in folded.unicodeScalars {
            if scalar == " " || scalar == "." || scalar == "'" || scalar == "-" {
                continue
            }
            if (48...57).contains(scalar.value) || scalar.properties.isAlphabetic {
                hasLetterOrDigit = true
                continue
            }
            return false
        }
        return hasLetterOrDigit
    }

    /// Extracts a clean first-name nickname safe for Showdown seats (excluding `"you"` / `"pure luck"`).
    static func cleanSignedInFirstName(_ displayName: String?) -> String? {
        let trimmed = displayName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty,
              !trimmed.contains("@"),
              let firstToken = trimmed.split(whereSeparator: { $0.isWhitespace }).first.map(String.init),
              isAllowedUnclippedToken(firstToken) else {
            return nil
        }
        let reserved: Set<String> = [
            "you",
            ShowdownRules14919.pureLuck.lowercased(),
            "together",
            "coin",
        ]
        guard !reserved.contains(trimmed.lowercased()) else {
            return nil
        }
        let capped = String(firstToken.prefix(ShowdownRules14919.maxNameLength))
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(capped),
              let cleaned = DailyGameChallengeLink639A.cleanNickname(capped),
              !reserved.contains(cleaned.lowercased()) else {
            return nil
        }
        return cleaned
    }

    static func syncSignedInDisplayName(
        _ displayName: String?,
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        if let cleaned = cleanSignedInFirstName(displayName) {
            defaults.set(cleaned, forKey: signedInNicknameKey)
        } else {
            defaults.removeObject(forKey: signedInNicknameKey)
        }
    }

    static func signedInPlayerNickname(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) -> String? {
        cleanSignedInFirstName(defaults.string(forKey: signedInNicknameKey))
    }

    static func messagesShared(
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) -> ShowdownLinkStore15350 {
        ShowdownLinkStore15350(defaults: defaults, key: messagesStorageKey)
    }

    static func generatePrivateToken() -> String {
        "\(UUID().uuidString.replacingOccurrences(of: "-", with: ""))\(UUID().uuidString.replacingOccurrences(of: "-", with: ""))"
    }

    func allRounds(now: Date = Date()) -> [ShowdownLinkSavedRound15350] {
        guard let data = defaults.data(forKey: storageKey),
              let decoded = try? JSONDecoder().decode([ShowdownLinkSavedRound15350].self, from: data) else {
            return []
        }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let fallbackISO = ISO8601DateFormatter()
        fallbackISO.formatOptions = [.withInternetDateTime]

        return decoded.filter { record in
            let parsed = iso.date(from: record.createdAt) ?? fallbackISO.date(from: record.createdAt)
            guard let parsed else { return true }
            return now.timeIntervalSince(parsed) <= Self.maxAgeSeconds
        }
    }

    func round(code: String) -> ShowdownLinkSavedRound15350? {
        allRounds().first { $0.roundCode == code }
    }

    func seatToken(for roundCode: String) -> String? {
        guard let saved = round(code: roundCode), saved.hasSubmitted else { return nil }
        return saved.seatToken
    }

    func save(_ record: ShowdownLinkSavedRound15350) {
        var existing = allRounds().filter { $0.roundCode != record.roundCode }
        existing.insert(record, at: 0)
        if existing.count > Self.maxRetainedRounds {
            existing = Array(existing.prefix(Self.maxRetainedRounds))
        }
        if let encoded = try? JSONEncoder().encode(existing) {
            defaults.set(encoded, forKey: storageKey)
        }
    }

    func delete(roundCode: String) {
        let filtered = allRounds().filter { $0.roundCode != roundCode }
        if filtered.isEmpty {
            defaults.removeObject(forKey: storageKey)
        } else if let encoded = try? JSONEncoder().encode(filtered) {
            defaults.set(encoded, forKey: storageKey)
        }
    }
}
