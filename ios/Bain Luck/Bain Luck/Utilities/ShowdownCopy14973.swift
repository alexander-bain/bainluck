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
    static let cardRuleLine = ShowdownRules14919.cardRuleLine
    static let setupBulletAllTenCards = "All ten cards always play."
    static let setupBulletPureLuckRandom = "\(ShowdownRules14919.pureLuck) plays too, with a random guess on each card."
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
    static let columnCard = "CARD"
    static let columnCards = "CARDS"
    static let columnThisCard = "THIS CARD"
    static let columnAverageMiss = "AVERAGE MISS"
    static let columnChanceToWin = "CHANCE TO WIN"
    static let columnChance1st = "CHANCE\n1ST"
    static let columnChance2nd = "CHANCE\n2ND"
    static let noAverageYet = "none"
    static func totalMissSubline(_ totalMiss: Int) -> String {
        "miss \(totalMiss)"
    }
    static func offByLabel(_ miss: Int) -> String {
        "off by \(miss)"
    }
    static func chanceDeltaLabel(_ delta: Int) -> String {
        delta > 0 ? "up \(delta)" : "down \(abs(delta))"
    }

    // MARK: - Final Phase
    static func finalHeadline(winners: [ShowdownRules14919.CardStanding]) -> String {
        let names = winners.map(\.name).joined(separator: " and ")
        let verb = winners.count > 1 ? "tie" : "wins"
        let cardsWon = winners.first?.cardsWon ?? 0
        return "\(names) \(verb) with \(cardsWon) of \(ShowdownRules14919.cardsPerRound) cards"
    }

    static func pureLuckTookMostCardsNote(winners: [ShowdownRules14919.CardStanding]) -> String {
        if winners.count == 1, let sole = winners.first, sole.isLuck {
            return "\(ShowdownRules14919.pureLuck) took the most cards with random guesses from 0 to 100."
        }
        if winners.contains(where: \.isLuck) {
            return "\(ShowdownRules14919.pureLuck) tied for first with random guesses from 0 to 100."
        }
        let names = winners.map(\.name).joined(separator: " and ")
        return "\(ShowdownRules14919.pureLuck) matched the top card count with random guesses from 0 to 100, and \(names) won the total-miss tiebreak."
    }

    static func pureLuckGuessesLine(_ guesses: [Int]) -> String {
        let formatted = guesses.prefix(ShowdownRules14919.cardsPerRound).map { "\($0)%" }.joined(separator: ", ")
        return "\(ShowdownRules14919.pureLuck)'s guesses: \(formatted)"
    }

    static func bestPersonLine(bestHumans: [ShowdownRules14919.CardStanding]) -> String? {
        guard let first = bestHumans.first else { return nil }
        let names = bestHumans.map(\.name).joined(separator: " and ")
        let cardWord = first.cardsWon == 1 ? "card" : "cards"
        return "Best person: \(names) (\(first.cardsWon) \(cardWord), miss \(first.totalMiss))"
    }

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
