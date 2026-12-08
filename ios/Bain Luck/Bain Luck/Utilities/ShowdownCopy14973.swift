import Foundation

/// Centralized reader-facing copy for native Showdown (#14973, #14919).
/// Keeps every label, bullet, board header, and state message in one place,
/// matching Builder C's Drawings 4 & 5 and `frontend/app/guess/showdown/page.tsx`
/// without the website prototype footnote.
nonisolated enum ShowdownCopy14973 {
    // MARK: - Navigation & Header
    static let navigationTitle = "Oddly Fun Showdown"
    static let parentBackTitle = "Oddly Fun"
    static let tagline = "Ten sliders. One phone, read aloud. No clock."
    static let quizNote = "Nothing to bet, nothing to buy. Just a fun quiz."

    // MARK: - Loading & Error States
    static let loadingMessage = "Loading live cards..."
    static let loadErrorFallback = "We couldn't load cards right now."
    static let notEnoughCardsMessage = "Not enough live cards are ready for Showdown right now."
    static let retryButton = "Try again"

    // MARK: - Setup Phase
    static let setupBulletGolf = "Every miss goes into your average. The lowest average wins, as in golf."
    static func setupBulletPureLuck(_ guess: Int) -> String {
        "\(ShowdownRules14919.pureLuck) plays too, and always says \(guess)%."
    }
    static let setupBulletPace = "Take your time. Talk it out."
    static let whoIsPlayingHeading = "Who is playing?"
    static func playerPlaceholder(seatIndex: Int) -> String {
        "Player \(seatIndex + 1)"
    }
    static func playerFieldAccessibilityLabel(seatIndex: Int) -> String {
        "Player \(seatIndex + 1) name"
    }
    static let addPlayerButton = "Add a player"
    static let removeLastPlayerButton = "Remove the last player"
    static let dealTenCardsButton = "Deal ten cards"

    // MARK: - Guess & Reveal Phases
    static func cardProgressLabel(current: Int, total: Int) -> String {
        "Card \(current) of \(total)"
    }
    static let guessPrompt = "What chance does the world give this? Set a slider for each player."
    static func sliderAccessibilityLabel(playerName: String) -> String {
        "\(playerName), guess in percent"
    }
    static let showWorldNumberButton = "Show the world's number"
    static let worldGivesLabel = "is what the world gives it"
    static let nextCardButton = "Next card"
    static let seeWhoWonButton = "See who won"
    static func playingFooter(humanCount: Int) -> String {
        let playerWord = humanCount == 1 ? "1 player" : "\(humanCount) players"
        return "Playing: \(playerWord) and \(ShowdownRules14919.pureLuck)."
    }

    // MARK: - Standings Board
    static func standingsDuringGuessTitle(completedCount: Int) -> String {
        let cardWord = completedCount == 1 ? "1 card" : "\(completedCount) cards"
        return "Standings after \(cardWord)"
    }
    static func standingsAfterRevealTitle(cardNumber: Int) -> String {
        "After card \(cardNumber)"
    }
    static let standingsFinalTitle = "Final standings"
    static let columnPlayer = "PLAYER"
    static let columnThisCard = "THIS CARD"
    static let columnAverageMiss = "AVERAGE MISS"
    static let columnChanceToWin = "CHANCE TO WIN"
    static let noAverageYet = "none"
    static func offByLabel(_ miss: Int) -> String {
        "off by \(miss)"
    }
    static func chanceDeltaLabel(_ delta: Int) -> String {
        delta > 0 ? "up \(delta)" : "down \(abs(delta))"
    }

    // MARK: - Final Phase
    static func winnerHeadline(winners: [String], bestAverage: Double?) -> String {
        let names = winners.joined(separator: " and ")
        let verb = winners.count > 1 ? "tie" : "wins"
        if let bestAverage {
            return "\(names) \(verb) with an average miss of \(RodeoRules14919.oneDecimal(bestAverage))"
        }
        return "\(names) \(verb)"
    }
    static let finalLowestAverageWins = "The lowest average wins."
    static let playAgainNewCardsButton = "Same players, ten new cards"
    static let playAgainMoreCardsButton = "Same players, ten more cards"
    static let changePlayersButton = "Change players"

    // MARK: - Privacy & Navigation Footer
    static let localDevicePrivacyNote = "The names and the guesses stay on this device."
    static let backToOddlyFunButton = "Back to Oddly Fun"
}
