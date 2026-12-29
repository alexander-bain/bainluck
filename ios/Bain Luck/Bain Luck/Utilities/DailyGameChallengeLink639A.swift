import Foundation

/// Builds `/guess` challenge links carrying `n` and `s` query parameters (`Decision 639: A` / `#14649`).
nonisolated enum DailyGameChallengeLink639A {
    static let baseURLString = "https://www.bainluck.com/guess"

    /// Mirrors `cleanDailyNickname` (`frontend/lib/guess/api.ts`) and suppresses empty/`"you"` names
    /// so unnamed or placeholder senders omit `n` from challenge links.
    static func cleanNickname(_ raw: String?) -> String? {
        guard let raw else { return nil }

        var replacedControls = ""
        replacedControls.reserveCapacity(raw.count)
        for scalar in raw.unicodeScalars {
            let v = scalar.value
            if v <= 0x1F || v == 0x7F {
                replacedControls.append(" ")
            } else {
                replacedControls.unicodeScalars.append(scalar)
            }
        }

        let nfc = replacedControls.precomposedStringWithCanonicalMapping
        let foldedQuotes = nfc
            .replacingOccurrences(of: "\u{2019}", with: "'")
            .replacingOccurrences(of: "\u{2018}", with: "'")
            .replacingOccurrences(of: "\u{02BC}", with: "'")

        let collapsed = foldedQuotes
            .components(separatedBy: .whitespacesAndNewlines)
            .filter { !$0.isEmpty }
            .joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)

        guard !collapsed.isEmpty else { return nil }

        let cappedScalars = String.UnicodeScalarView(collapsed.unicodeScalars.prefix(12))
        let capped = String(cappedScalars).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !capped.isEmpty, capped.lowercased() != "you" else {
            return nil
        }
        return capped
    }

    static func isAllowedUnclippedNicknameChars(_ raw: String?) -> Bool {
        guard let raw else { return false }
        var replacedControls = ""
        replacedControls.reserveCapacity(raw.count)
        for scalar in raw.unicodeScalars {
            let v = scalar.value
            if v <= 0x1F || v == 0x7F {
                replacedControls.append(" ")
            } else {
                replacedControls.unicodeScalars.append(scalar)
            }
        }
        let folded = replacedControls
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

    static func isAllowedNicknameChars(_ raw: String?) -> Bool {
        guard let normalized = cleanNickname(raw) else { return false }
        return isAllowedUnclippedNicknameChars(normalized)
    }

    /// Extracts only the first word (given name) from an account display name and
    /// validates the full display name and unclipped first word BEFORE clipping to 12 characters.
    static func givenName(from displayName: String?) -> String? {
        let trimmed = displayName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let reserved: Set<String> = ["you", "pure luck", "together", "coin"]
        guard !trimmed.isEmpty,
              !trimmed.contains("@"),
              !reserved.contains(trimmed.lowercased()),
              let firstWord = trimmed.split(whereSeparator: { $0.isWhitespace }).first.map(String.init),
              isAllowedUnclippedNicknameChars(firstWord),
              let cleaned = cleanNickname(firstWord),
              !reserved.contains(cleaned.lowercased()) else {
            return nil
        }
        return cleaned
    }

    /// Builds `https://www.bainluck.com/guess` with optional `group`, `day`, `n`, and valid `s` query fields
    /// plus `#14758` outgoing share attribution (`utm_source=share`, `utm_medium=native`, `utm_campaign=game`,
    /// `content_type=game`, `item_id=<day|daily>` — never a group code).
    static func buildURL(
        score: Int,
        maxScore: Int,
        playerName: String? = nil,
        day: String? = nil,
        groupCode: String? = nil
    ) -> URL {
        var params: [(String, String?)] = []
        let trimmedGroup = groupCode?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let trimmedGroup, !trimmedGroup.isEmpty {
            params.append(("group", trimmedGroup))
        }
        let trimmedDay = day?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let trimmedDay, !trimmedDay.isEmpty {
            params.append(("day", trimmedDay))
        }
        if let cleanedName = cleanNickname(playerName) {
            params.append(("n", cleanedName))
        }
        if score >= 0 && (maxScore <= 0 || score <= maxScore) {
            params.append(("s", String(score)))
        }

        let itemId: String
        if let trimmedDay, !trimmedDay.isEmpty {
            itemId = trimmedDay
        } else {
            itemId = "daily"
        }

        return buildOutgoingShareURL14758(
            path: "/guess",
            surface: .game,
            contentType: .game,
            itemId: itemId,
            params: params
        )
    }
}
