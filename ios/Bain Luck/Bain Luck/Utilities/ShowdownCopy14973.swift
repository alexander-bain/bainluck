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
    static func tagline(cardCount: Int) -> String {
        let word = ShowdownRules14919.cardWord(cardCount)
        let capitalized = word.prefix(1).uppercased() + word.dropFirst()
        return "\(capitalized) sliders. One phone, read aloud. No clock."
    }
    static let quizNote = "Nothing to bet, nothing to buy. Just a fun quiz."

    // MARK: - Loading & Error States
    static let loadingMessage = "Loading live cards..."
    static let loadErrorFallback = "We couldn't load cards right now."
    static let notEnoughCardsMessage = "Not enough live cards are ready for Showdown right now."
    static let retryButton = "Try again"

    // MARK: - Setup Phase
    static let cardRuleLine = ShowdownRules14919.cardRuleLine
    static func cardRuleLine(cardCount: Int) -> String {
        ShowdownRules14919.cardRuleLine(cardCount: cardCount)
    }
    static let setupBulletAllTenCards = "All ten cards always play."
    static func setupBulletAllCards(count: Int) -> String {
        "All \(ShowdownRules14919.cardWord(count)) cards always play."
    }
    static let howManyCardsHeading = "How many cards?"
    static func cardCountOptionLabel(_ count: Int) -> String {
        "\(count) cards"
    }
    static let setupBulletPureLuckRandom = "\(ShowdownRules14919.pureLuck) plays too: it picks a random whole number from 0 to 100 on every card, and it never sees the answer."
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
    static func dealCardsButton(count: Int) -> String {
        "Deal \(ShowdownRules14919.cardWord(count)) cards"
    }
    static let quitGameButton = "Quit game"
    static let quitConfirmTitle = "Quit this game?"
    static let quitConfirmMessage = "This unfinished round will be discarded and no result will be saved."
    static let quitConfirmAction = "Quit game"
    static let quitCancelAction = "Keep playing"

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
        if completedCount == 0 {
            return "Before card 1"
        }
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
    static let standingsMissRule = "Smaller miss is better: closest wins each card (tied closest players each earn a card), and lower total miss breaks ties."
    static func cardsWonLabel(_ count: Int) -> String {
        "\(count) won"
    }
    static func totalMissSubline(_ totalMiss: Int) -> String {
        "miss \(totalMiss)"
    }
    static func offByLabel(_ miss: Int) -> String {
        "off by \(miss)"
    }
    static func chanceDeltaLabel(_ delta: Int) -> String {
        delta > 0 ? "+\(delta)" : "\(delta)"
    }

    // MARK: - Final Phase
    static func finalHeadline(
        winners: [ShowdownRules14919.CardStanding],
        totalCards: Int = ShowdownRules14919.cardsPerRound
    ) -> String {
        let names = winners.map(\.name).joined(separator: " and ")
        let verb = winners.count > 1 ? "tie" : "wins"
        let cardsWon = winners.first?.cardsWon ?? 0
        return "\(names) \(verb) with \(cardsWon) of \(totalCards) cards"
    }

    /// Explains a human-vs-human win decided on lower total miss when card counts tied (`#16138`, Call 481).
    /// Returns `nil` for clear wins, exact ties, and Pure Luck wins (covered by `pureLuckTookMostCardsNote`).
    static func finalTiebreakNote(
        standings: [ShowdownRules14919.CardStanding],
        winners: [ShowdownRules14919.CardStanding]
    ) -> String? {
        guard let top = winners.first,
              winners.allSatisfy({ !$0.isLuck }) else {
            return nil
        }
        let tiedLowerHumans = standings.filter {
            !$0.isLuck && $0.cardsWon == top.cardsWon && $0.totalMiss > top.totalMiss
        }
        guard !tiedLowerHumans.isEmpty else { return nil }
        let winnerNames = winners.map(\.name).joined(separator: " and ")
        let otherNames = tiedLowerHumans.map(\.name).joined(separator: " and ")
        let loserMisses = Set(tiedLowerHumans.map(\.totalMiss))
        if loserMisses.count == 1, let otherMiss = loserMisses.first {
            return "\(winnerNames) won the tiebreak on total miss (\(top.totalMiss) vs \(otherMiss) for \(otherNames))."
        }
        return "\(winnerNames) won the tiebreak on lower total miss (\(top.totalMiss))."
    }

    /// Explains why total cards won across seats can exceed ten when tied closest players each earn a card (`#16138`, Call 481).
    static func sharedCardNote(
        standings: [ShowdownRules14919.CardStanding],
        totalCards: Int = ShowdownRules14919.cardsPerRound
    ) -> String? {
        let totalAwarded = standings.reduce(0) { $0 + $1.cardsWon }
        guard totalAwarded > totalCards else { return nil }
        return "Cards won add up to \(totalAwarded) because tied closest guesses each earn a card."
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

    static func pureLuckGuessesLine(
        _ guesses: [Int],
        totalCards: Int = ShowdownRules14919.cardsPerRound
    ) -> String {
        let formatted = guesses.prefix(totalCards).map { "\($0)%" }.joined(separator: ", ")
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
    static let playAgainNewCardsButton = "Same players, ten new cards"
    static let playAgainMoreCardsButton = "Same players, ten more cards"
    static func playAgainNewCardsButton(count: Int) -> String {
        "Same players, \(ShowdownRules14919.cardWord(count)) new cards"
    }
    static func playAgainMoreCardsButton(count: Int) -> String {
        "Same players, \(ShowdownRules14919.cardWord(count)) more cards"
    }
    static let changePlayersButton = "Change players"

    // MARK: - Navigation Footer
    static let backToOddlyFunButton = "Back to Oddly Fun"
}

/// Centralized reader-facing copy for link-shared Showdown rounds (#15350 Step 5, Call 273, 743: A).
/// No long dashes, no betting copy, no unverified claims.
nonisolated enum ShowdownLinkCopy15350 {
    static let navigationTitle = "Showdown by link"
    static let playAndSendLinkButton = "Play and send a link"
    static let startingLinkRoundButton = "Starting link round..."
    static let playByLinkDescription = "Play all ten cards first, then share your link in any chat so a friend on any phone can play the same ten."
    static let linkFallbackToLocalNote = "Link rounds are unavailable right now, so these ten cards stay on this phone."
    static let linkShortBankUnavailableNote = "Link rounds need ten cards, so they are unavailable right now. You can still play five cards on this phone."
    static let yourNameHeading = "Your name"
    static let yourNamePlaceholder = "Player 1"
    static let recentLinkRoundsHeading = "Your link rounds"
    static let continuePlayingStatusTag = "Continue playing"
    static let waitingStatusTag = "Waiting for friend"
    static func playedCountTag(_ count: Int) -> String {
        count == 1 ? "1 player finished" : "\(count) players finished"
    }

    static func savedRoundStatusTag(_ saved: ShowdownLinkSavedRound15350) -> String {
        guard saved.hasSubmitted else {
            return continuePlayingStatusTag
        }
        return saved.lastKnownSeatCount <= 1
            ? waitingStatusTag
            : playedCountTag(saved.lastKnownSeatCount)
    }

    static func duplicateSafeSeatNames(_ seats: [ShowdownLinkSeatView15350]) -> [Int: String] {
        var counts: [String: Int] = [:]
        for seat in seats {
            let key = seat.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            counts[key, default: 0] += 1
        }
        var mapped: [Int: String] = [:]
        for seat in seats {
            let key = seat.nickname.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if (counts[key] ?? 0) > 1 {
                mapped[seat.seatNumber] = "\(seat.nickname) (Seat \(seat.seatNumber))"
            } else {
                mapped[seat.seatNumber] = seat.nickname
            }
        }
        return mapped
    }

    // MARK: - Playing (Answers Withheld Until Submit per Call 273)
    static let linkProgressHint = "Answers stay hidden until you submit all ten guesses."
    static let previousCardButton = "Previous card"
    static let nextCardButton = "Next card"
    static let submitGuessesButton = "Submit and see answers"
    static let submittingGuessesButton = "Saving your guesses..."

    // MARK: - Friend Invite Landing
    static let invitedTitle = "You were invited to Showdown"
    static let invitedSubtitle = "Play the same ten cards with no sign-in required."
    static let alreadyFinishedHeading = "Already finished"
    static let playTheseTenButton = "Play these ten cards"

    // MARK: - Maker Wait / Shared Result / Rematch
    static let makerLockedTitle = "Your ten guesses are locked in"
    static let waitingForFriendTitle = "Waiting for a friend to play"
    static let waitingForFriendBody = "Share your link in any chat. When they finish, tap Refresh to see the standings."
    static let sendToFriendButton = "Send to a friend"
    static let refreshResultsButton = "Refresh"
    static let refreshingResultsButton = "Checking..."
    static let rematchButton = "Rematch"
    static let startingRematchButton = "Starting rematch..."
    static let youBadge = "You"
    static let answersAndDrawsHeading = "Card by card"
    static let standingsHeading = "Standings"

    static func shareMessage(roundCode: String, sharePath: String? = nil) -> String {
        let url = ShowdownLinkURL15350.shareURL(roundCode: roundCode, sharePath: sharePath).absoluteString
        return "I played 10 Showdown cards on Bain Luck. Try the same 10:\n\(url)"
    }

    static func winnerHeadline(_ result: ShowdownLinkResult15350) -> String {
        guard !result.winnerSeatNumbers.isEmpty else {
            return "Round finished"
        }
        let winners = result.winnerSeatNumbers.compactMap { seatNum in
            result.rankings.first(where: { $0.seatNumber == seatNum })
        }
        guard let first = winners.first else {
            return "Round finished"
        }
        let names = winners.map(\.nickname).joined(separator: " and ")
        let verb = winners.count > 1 ? "tie" : "wins"
        return "\(names) \(verb) with \(first.cardsWon) of \(ShowdownRules14919.cardsPerRound) cards"
    }

    static func totalMissSubtitle(_ totalMiss: Int) -> String {
        "miss \(totalMiss)"
    }

    static func pureLuckComparisonLine(_ totalMiss: Int) -> String {
        "\(ShowdownRules14919.pureLuck) finished with total miss \(totalMiss) across random guesses from 0 to 100."
    }

    // MARK: - Errors
    static let loadingRoundMessage = "Loading Showdown round..."
    static let expiredMessage = "This Showdown round expired after 7 days."
    static let notFoundMessage = "This Showdown round could not be found."
    static let roundFullMessage = "This Showdown round already has 6 players."
    static let rateLimitedMessage = "Too many requests right now. Please try again shortly."
    static let unavailableMessage = "Could not load this Showdown round right now."
    static let networkErrorMessage = "Could not reach Bain Luck right now."
    static let tryAgainButton = "Try again"
    static let startYourOwnButton = "Start a new round"
}
