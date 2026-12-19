import Foundation

/// One first-screen live example returned by `GET /api/guess/examples` (`695: A`, `709: D/B`, #15061, #14966).
nonisolated struct GuessFirstScreenExample14966: Decodable, Sendable, Equatable {
    let percent: Int
    let clause: String
    let emoji: String?

    init(percent: Int, clause: String, emoji: String? = nil) {
        self.percent = percent
        self.clause = clause
        self.emoji = emoji
    }

    private struct Envelope: Decodable {
        let examples: [GuessFirstScreenExample14966]
    }

    static func validatedThree(_ items: [GuessFirstScreenExample14966]) -> [GuessFirstScreenExample14966] {
        guard items.count == 3 else { return [] }
        var normalized: [GuessFirstScreenExample14966] = []
        normalized.reserveCapacity(3)
        for item in items {
            let trimmedClause = item.clause.trimmingCharacters(in: .whitespacesAndNewlines)
            guard (1...99).contains(item.percent), !trimmedClause.isEmpty else {
                return []
            }
            let trimmedEmoji = item.emoji?.trimmingCharacters(in: .whitespacesAndNewlines)
            let normalizedEmoji = (trimmedEmoji?.isEmpty == false) ? trimmedEmoji : nil
            normalized.append(
                GuessFirstScreenExample14966(
                    percent: item.percent,
                    clause: trimmedClause,
                    emoji: normalizedEmoji
                )
            )
        }
        return normalized
    }

    /// Decision `709: D/B`: draw the symbol column only when all three examples carry `emoji`.
    static func showsEmojiColumn(for examples: [GuessFirstScreenExample14966]) -> Bool {
        let valid = validatedThree(examples)
        guard valid.count == 3 else { return false }
        return valid.allSatisfy { $0.emoji != nil }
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

/// Centralized copy for the Play tab Door (`674: A`, `709: D/B`, #14973).
nonisolated enum PlayDoorCopy14973 {
    static let navigationTitle = "Play"
    static let title = "Oddly Fun"
    static let notGamblingVisible = "Gambling"
    static let notGamblingAccessibility = "Not gambling"
    static let notPredictionMarketVisible = "A prediction market"
    static let notPredictionMarketAccessibility = "Not a prediction market"
    static let freeDailyGuessingGame = "A free daily guessing game"
    static let subtitle = "Guess what the world thinks will happen. Beat Pure Luck, then beat the people you know."
    static let examplesCardTitle = "The world thinks there's…"
    static let exampleChanceBridge = "chance that"
    static let quizNote = "Nothing to bet, nothing to buy."

    static let todayPill = "Today's game"
    static let todayDonePill = "Today's game · Done"
    static let playTodayButton = "Play today's game"
    static let seeTodayButton = "See today's game"
    static let reminderPromptLine = "Want to know when tomorrow's game is ready?"
    static let reminderButton = DailyGameCopy12619.reminderAcceptCTA
    static let freeNoAccountNote = "Free. No account. A new set every day."

    static let moreWaysHeading = "More ways to play"
    static let rodeoEmoji = "🤠"
    static let rodeoShortTitle = "The Rodeo"
    static let rodeoShortLine = "Keep the streak going"
    static let rodeoTitle = "Keep going: the Rodeo"
    static let rodeoLine = "Sliders, one after another. Stay within 20 points of the world's number and the run goes on. Your handicap is your average miss: lower is better."
    static let showdownEmoji = "⚔️"
    static let showdownShortTitle = "Showdown"
    static let showdownShortLine = "Ten cards with friends"
    static let showdownTitle = "Play it with someone: Showdown"
    static let showdownLine = "Ten cards, one phone: closest guess takes each, most cards wins."

    // Decision 748: A — Rodeo and Showdown open signed out; Play door keeps only quiet existing-account sign-in.
    static let appleSignInButton = "Continue with Apple"
    static let googleSignInButton = "Continue with Google"
    static let alreadyHaveAccountSignInLine = "Already have an account? Sign in."
    static let signInSheetCancel = "Cancel"

    // #15310: returning signed-in player welcome back on the Play door.
    static let welcomeBackHeadingPrefix = "Welcome back"
    static let welcomeBackTodayReady = "Today’s 15 cards are ready."
    static let welcomeBackTodayDone = "Today’s game is done."
    static let welcomeBackGamesPlayedLabel = "Games played"
    static let welcomeBackDaysInARowLabel = "Days in a row"

    // #15594: signed-in Daily stats (`GET /api/guess/me/stats`) on the Play door.
    static let dailyStatsHeading = "Your Daily stats"
    static let dailyStatsStreakLabel = "Streak"
    static let dailyStatsBestStreakLabel = "Best streak"
    static let dailyStatsBestScoreLabel = "Best score"
    static let dailyStatsAverageScoreLabel = "Average"
    static let dailyStatsTopicsHeading = "What you are good at"
    static let dailyStatsTopicsEmptyNote = "Play a full day of cards to see accuracy by topic."
    static let dailyStatsUnavailableNote = "Could not load your saved stats right now."
    static let dailyStatsRetryButton = "Try again"

    static func dailyStatsDaysPlayedLabel(_ count: Int) -> String {
        let clamped = max(0, count)
        return "\(clamped) \(clamped == 1 ? "day" : "days") played"
    }

    static func dailyStatsStreakDaysValue(_ count: Int) -> String {
        let clamped = max(0, count)
        return "\(clamped) \(clamped == 1 ? "day" : "days")"
    }

    static func dailyStatsSparseTopicsNote(daysPlayed: Int) -> String {
        let clamped = max(1, daysPlayed)
        return "Early read from \(clamped) \(clamped == 1 ? "day" : "days") played. More days sharpen each topic."
    }

    static func dailyStatsTopicDetail(percent: Int, hits: Int, cards: Int) -> String {
        "\(percent)% (\(hits) of \(cards))"
    }

    static func welcomeBackHeading(givenName: String?) -> String {
        let trimmed = givenName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty else { return welcomeBackHeadingPrefix }
        return "\(welcomeBackHeadingPrefix), \(trimmed)"
    }
}

/// Read-only on-device stats shown on the Play door to signed-in players with finished Daily history (`#15310`).
nonisolated struct PlayDoorWelcomeBackSummary15310: Equatable, Sendable {
    let givenName: String?
    let gamesPlayed: Int
    let streakDays: Int
}
