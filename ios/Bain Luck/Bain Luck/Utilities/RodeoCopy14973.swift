import Foundation

/// Exact native copy for Oddly Fun Rodeo (`#14973`, `#14919`), matching `frontend/app/guess/rodeo/page.tsx`
/// while omitting the old prototype/static-bank footnote now that Rodeo reads live stock cards.
nonisolated enum RodeoCopy14973 {
    static let navigationTitle = "The Rodeo"
    static let title = "Oddly Fun Rodeo"
    static let subtitle =
        "One slider after another. Stay within \(RodeoRules14919.window) points of what the world thinks and the run goes on."
    static let quizNote = "Nothing to bet, nothing to buy. Just a fun quiz."

    static let thisRunLabel = "This run"
    static let bestRunLabel = "Best run"
    static let handicapLabel = "Handicap"
    static let handicapNone = "none"

    static let guessPrompt = "What chance does the world give this?"
    static let sliderLowLabel = "1%"
    static let sliderMidLabel = "\(RodeoRules14919.luckGuess)% even chance"
    static let sliderHighLabel = "99%"
    static let lockButton = "Lock it in"
    static let nextCardButton = "Next card"
    static let rideAgainButton = "Ride again"

    static let loadingMessage = "Dealing your cards..."
    static let notEnoughCardsMessage = "Could not load enough cards for the Rodeo right now."
    static let loadErrorFallback = "Couldn't load the Rodeo right now. Check your connection and try again."
    static let noNewCardMessage = "You’ve played the only card available. Try again for a new one."
    static let retryButton = "Try again"

    static let handicapHeading = "Your handicap"
    static let handicapEmpty =
        "Your handicap is your average miss over your last \(RodeoRules14919.handicapCards) cards. Lower is better, as in golf. Play a card to get one."
    static let insightsEarlyNote =
        "After \(RodeoRules14919.minCardsForALean) cards this card can start saying what you do well and what costs you."
    static let insightsNoneYetNote =
        "Nothing stands out yet. Keep playing and this card says so when something does."

    static let topicHeader = "Topic"
    static let cardsHeader = "Cards"
    static let averageMissHeader = "Average miss"

    static let startOverButton = "Start over: clear my runs and handicap"
    static let startOverAlertTitle = "Clear runs and handicap?"
    static let startOverAlertMessage = "This clears your Rodeo plays and best run on this device."
    static let startOverConfirm = "Clear"
    static let cancel = "Cancel"

    static func points(_ miss: Int) -> String {
        miss == 1 ? "1 point" : "\(miss) points"
    }

    static func safeVerdict(miss: Int, run: Int) -> String {
        "Safe. Off by \(points(miss)). The run is \(run)."
    }

    static func endedVerdict(miss: Int, run: Int) -> String {
        "Off by \(points(miss)). That is outside \(RodeoRules14919.window), so the run ends at \(run)."
    }

    static func worldTrackLabel(_ answer: Int) -> String {
        "World \(answer)%"
    }

    static func youTrackLabel(_ guess: Int) -> String {
        "You \(guess)%"
    }

    static func windowRangeLabel(low: Int, high: Int) -> String {
        "Safe window: \(low)% to \(high)%"
    }

    static func handicapSummaryPrefix(counted: Int) -> String {
        let cardPhrase = counted == 1 ? "card" : "\(counted) cards"
        return "Average miss over your last \(cardPhrase):"
    }

    static func handicapSummarySuffix() -> String {
        "Lower is better."
    }
}
