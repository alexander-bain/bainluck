import Foundation

/// One first-screen live example returned by `GET /api/guess/examples` (`695: A`, #15061, #14966).
nonisolated struct GuessFirstScreenExample14966: Decodable, Sendable, Equatable {
    let percent: Int
    let clause: String

    private struct Envelope: Decodable {
        let examples: [GuessFirstScreenExample14966]
    }

    static func validatedThree(_ items: [GuessFirstScreenExample14966]) -> [GuessFirstScreenExample14966] {
        guard items.count == 3 else { return [] }
        var normalized: [GuessFirstScreenExample14966] = []
        normalized.reserveCapacity(3)
        for item in items {
            let trimmed = item.clause.trimmingCharacters(in: .whitespacesAndNewlines)
            guard (1...99).contains(item.percent), !trimmed.isEmpty else {
                return []
            }
            normalized.append(GuessFirstScreenExample14966(percent: item.percent, clause: trimmed))
        }
        return normalized
    }

    static func decodeExamples(from data: Data) -> [GuessFirstScreenExample14966] {
        let decoder = JSONDecoder()
        if let wrapped = try? decoder.decode(Envelope.self, from: data) {
            return validatedThree(wrapped.examples)
        }
        if let bare = try? decoder.decode([GuessFirstScreenExample14966].self, from: data) {
            return validatedThree(bare)
        }
        return []
    }
}

/// Centralized copy for the Play tab Door (`674: A`, #14973).
nonisolated enum PlayDoorCopy14973 {
    static let navigationTitle = "Play"
    static let title = "Oddly Fun"
    // Decision 678 (#14966): "Just for fun" heavy, rest regular, one paragraph.
    static let subtitleLead = "Just for fun"
    static let subtitleRest = ": guess what the world thinks will happen. Beat Pure Luck, then beat the people you know."
    static let subtitle = subtitleLead + subtitleRest
    // Call 191 (#14966): keep "Fun" once here where it sits directly below Decision 678.
    static let quizNote = "Nothing to bet, nothing to buy."

    /// Returns `"an"` before vowel-sound numbers `8`, `11`, `18`, and `80...89`, and `"a"` otherwise (`#15103` parity).
    static func articleForPercent(_ percent: Int) -> String {
        (percent == 8 || percent == 11 || percent == 18 || (80...89).contains(percent)) ? "an" : "a"
    }

    /// Decision `695: A` (#15061, #14966): returns the owner-form sentence for exactly three
    /// valid live examples, or `nil` when empty or incomplete.
    static func examplesSentence(from examples: [GuessFirstScreenExample14966]) -> String? {
        let valid = GuessFirstScreenExample14966.validatedThree(examples)
        guard valid.count == 3 else { return nil }
        let parts = valid.map { "\(articleForPercent($0.percent)) \($0.percent)% chance that \($0.clause)" }
        return "The world thinks there's \(parts[0]), \(parts[1]), and \(parts[2])."
    }

    static let todayPill = "Today's game"
    static let todayDonePill = "Today's game · Done"
    static let playTodayButton = "Play today's game"
    static let seeTodayButton = "See today's game"
    static let freeNoAccountNote = "Free. No account. A new set every day."

    static let moreWaysHeading = "More ways to play"
    static let rodeoTitle = "Keep going: the Rodeo"
    static let rodeoLine = "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better."
    static let showdownTitle = "Play it with someone: Showdown"
    static let showdownLine = "Ten sliders, one phone, no clock. The lowest average miss wins."

    // Decision 674: A — exact website wording, nothing about saving runs or other devices.
    static let signInBadge = "Sign in"
    static let signInHeadline = "Sign in to play the Rodeo and Showdown"
    static let signInSubheadline = "Free. Two more ways to play."
    static let appleSignInButton = "Continue with Apple"
    static let googleSignInButton = "Continue with Google"
    static let alreadyHaveAccountSignInLine = "Already have an account? Sign in."
    static let signInSheetCancel = "Cancel"
}
