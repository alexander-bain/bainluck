import Foundation

/// #14803 Row 1 — fills server-authored Daily Game roast templates matching `frontend/lib/guess/roast.ts`.
///
/// Server `chance` cards carry templates with `{g}`, `{w}`, `{d}`, `{n}`, and grammar helpers
/// (`{has}`, `{is}`, `{was}`, `{s}`). Any line that still holds an unfilled `{...}` token after
/// substitution fails closed (`nil`) rather than showing raw braces to a player.
nonisolated enum DailyGameRoast14803 {

    private static let placeholderPattern = try? NSRegularExpression(pattern: "\\{(\\w+)\\}")

    /// Matches `sayNames` in `frontend/lib/guess/roast.ts`.
    static func sayNames(_ names: [String], everyone: Bool = false) -> String {
        let effective = names.isEmpty ? ["You"] : names
        if everyone && effective.count >= 3 {
            return "all of you"
        }
        if effective.count > 3 {
            return "\(effective[0]), \(effective[1]) and \(effective.count - 2) others"
        }
        switch effective.count {
        case 1:
            return effective[0]
        case 2:
            return "\(effective[0]) and \(effective[1])"
        default:
            return "\(effective[0]), \(effective[1]) and \(effective[2])"
        }
    }

    /// Mirrors `fillLine` in `frontend/lib/guess/roast.ts` (`roastFor`), returning `nil` if any
    /// unknown or malformed `{...}` token remains after substitution.
    static func fillLine(
        _ template: String,
        names: [String],
        values: [String: String] = [:],
        everyone: Bool = false
    ) -> String? {
        let effectiveNames = names.isEmpty ? ["You"] : names
        let said = sayNames(effectiveNames, everyone: everyone)
        let usesPluralVerb = effectiveNames.count > 1
            || (effectiveNames.count == 1 && said.lowercased() == "you")

        var substitutions: [String: String] = [
            "s": usesPluralVerb ? "" : "s",
            "has": usesPluralVerb ? "have" : "has",
            "is": usesPluralVerb ? "are" : "is",
            "was": usesPluralVerb ? "were" : "was",
        ]
        for (key, value) in values {
            substitutions[key] = value
        }

        guard let placeholderPattern else {
            return (template.contains("{") || template.contains("}")) ? nil : template
        }

        let nsTemplate = template as NSString
        let matches = placeholderPattern.matches(
            in: template,
            range: NSRange(location: 0, length: nsTemplate.length)
        )

        var output = ""
        var cursor = 0
        for match in matches {
            let fullRange = match.range(at: 0)
            let keyRange = match.range(at: 1)
            output += nsTemplate.substring(with: NSRange(location: cursor, length: fullRange.location - cursor))

            let key = nsTemplate.substring(with: keyRange)
            if key == "n" {
                let before = nsTemplate.substring(with: NSRange(location: 0, length: fullRange.location))
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                let opensSentence = before.isEmpty || [".", "!", "?"].contains(before.last!)
                if said.lowercased() == "you" {
                    output += opensSentence ? "You" : "you"
                } else if opensSentence, let first = said.first {
                    output += String(first).uppercased() + said.dropFirst()
                } else {
                    output += said
                }
            } else if let replacement = substitutions[key] {
                output += replacement
            } else {
                // Unknown token — fail closed so raw braces never reach a player.
                return nil
            }

            cursor = fullRange.location + fullRange.length
        }
        output += nsTemplate.substring(from: cursor)

        // Malformed or unmatched braces (`{`, `}`) also fail closed.
        if output.contains("{") || output.contains("}") {
            return nil
        }
        let trimmed = output.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    /// Selects and fills a `chance` card's result line when the player's guess is off by at least
    /// 20 points, using their board nickname or `"You"` when playing solo without a name.
    static func renderLine(
        for card: DailyGameCard12619,
        guess: Int?,
        playerName: String?
    ) -> String? {
        guard let guess, card.kind == .chance, let answer = card.answer else { return nil }
        let miss = abs(guess - answer)
        let template: String?
        if guess - answer >= 20 {
            template = card.roastHigh
        } else if answer - guess >= 20 {
            template = card.roastLow
        } else {
            return nil
        }
        guard let rawTemplate = template?.trimmingCharacters(in: .whitespacesAndNewlines),
              !rawTemplate.isEmpty else {
            return nil
        }

        let resolvedName = DailyGameChallengeLink639A.cleanNickname(playerName) ?? "You"
        return fillLine(
            rawTemplate,
            names: [resolvedName],
            values: [
                "g": "\(guess)",
                "w": "\(answer)",
                "d": "\(miss)",
            ],
            everyone: false
        )
    }
}
