import Foundation

/// #12619 PR 1 — Single centralized reader-facing copy table for the native daily game.
///
/// No UI string lives inside `DailyGameView12619` or `DailyGameViewModel12619` so
/// every label, button, prompt helper, and VoiceOver description can be tuned by the
/// owner in one place without hunting across view builders.
enum DailyGameCopy12619 {
    // MARK: - Navigation & Header
    static let navigationTitle = "Today's Game"
    static let inlineHeaderTitle = "Today's 15 Cards"
    static let loadingMessage = "Loading today's cards..."
    static let retryButton = "Try again"
    static let loadErrorFallback = "We couldn't load today's cards right now."
    static let unscheduledDetailFallback = "No new cards today. Check back tomorrow."
    static let playedTodayBadge = "Played today"
    static let keptOnPhoneNote = "Kept on this phone for now"

    static func editionSubtitle(asOf: String, code: String) -> String {
        if asOf.isEmpty { return "Set \(code)" }
        return "\(asOf) · Set \(code)"
    }

    static func stepProgressLabel(stepIndex: Int, totalSteps: Int) -> String {
        "Step \(stepIndex + 1) of \(totalSteps)"
    }

    static func cardProgressLabel(inStep: Int, perStep: Int) -> String {
        "Card \(inStep) of \(perStep)"
    }

    // MARK: - Steps & 30s Clock (570: A)
    static let stepEasyGoalNote = "Counts as played today"
    static let stepMediumShortHint = "Pick one of four"
    static let stepHardShortHint = "Slide to the %"
    static let clockTitle = "30s card clock"

    static func stepStripHint(stepIndex: Int, serverHow: String) -> String {
        switch stepIndex {
        case 0: return stepEasyGoalNote
        case 1: return stepMediumShortHint
        case 2: return stepHardShortHint
        default: return serverHow
        }
    }
    static let clockNoSpeedBonusHint = "Fast answers don't score extra · locks at 0:00"
    static let clockTimedOutBanner = "Time ran out — guess locked"

    static func clockCountdownLabel(secondsRemaining: Int) -> String {
        let clamped = max(0, secondsRemaining)
        let mins = clamped / 60
        let secs = clamped % 60
        return String(format: "%d:%02d", mins, secs)
    }

    static func clockAccessibilityLabel(secondsRemaining: Int) -> String {
        "\(max(0, secondsRemaining)) seconds remaining"
    }

    // MARK: - Prompts & Answer Controls
    static let sideQuestionHint = "Above or below 50%?"
    static let sideBelowLabel = "Below 50%"
    static let sideAboveLabel = "Above 50%"
    static let versusQuestionHint = "Pick the more likely one"
    static let fourQuestionHint = "Pick the world's chance"
    static let leaderQuestionHint = "Pick the favorite"
    static let chanceSliderHint = "Slide to the world's chance"
    static let countSliderHint = "Slide to how many"
    static let lockInButton = "Lock in"

    // MARK: - Card Reveal
    static let correctHeading = "Right on"
    static let lockedHeading = "The world says"
    static let coinCompareTitle = "The Coin picked"
    static let coinSamePick = "The Coin picked the same"
    static let timedOutNoSelectionLabel = "No pick locked in before 0:00"
    static let nextCardButton = "Next card"

    static func seeStepSummaryButton(stepName: String) -> String {
        "See \(stepName) summary"
    }

    static func seeFinalRecapButton() -> String {
        "See today's result"
    }

    static func pointsEarnedBadge(_ points: Int) -> String {
        "+\(points) pts"
    }

    static func yourPickSummary(_ pickText: String) -> String {
        "Your pick: \(pickText)"
    }

    static func worldAnswerSummary(_ answerText: String) -> String {
        "The world: \(answerText)"
    }

    // MARK: - Step Complete
    static func stepCompleteHeadline(stepName: String) -> String {
        "\(stepName) finished"
    }

    static let easyMilestoneHeadline = "Played today unlocked"
    static let easyMilestoneBody = "You finished the 5 Easy cards. Keep going for Medium and Hard to post a full score."

    static func continueToStepButton(nextStepName: String) -> String {
        "On to \(nextStepName)"
    }

    // MARK: - Finished Recap
    static let finishedTitle = "Today's Result"
    static let finishedSubtitle = "All 15 cards finished"
    static let pointsSuffix = "pts"
    static let stepBreakdownHeading = "Step by step"
    static let topicBreakdownHeading = "Your numbers by topic"
    static let coinComparisonHeading = "You vs The Coin (taps)"

    static func coinComparisonValue(playerTapsCorrect: Int, coinTapsCorrect: Int, tapCardCount: Int) -> String {
        "You \(playerTapsCorrect)/\(tapCardCount) · Coin \(coinTapsCorrect)/\(tapCardCount)"
    }

    static func scoreRatioLabel(points: Int, maxPoints: Int) -> String {
        "\(points) / \(maxPoints) \(pointsSuffix)"
    }

    static func topicScoreValue(points: Int, maxPoints: Int) -> String {
        guard maxPoints > 0 else { return "0%" }
        let pct = Int((Double(points) / Double(maxPoints) * 100.0).rounded())
        return "\(pct)%"
    }

    static func tapScoreRatio(correct: Int, total: Int) -> String {
        "\(correct) of \(total)"
    }

    static func stepScorePoints(_ points: Int) -> String {
        "\(points) pts"
    }
}
