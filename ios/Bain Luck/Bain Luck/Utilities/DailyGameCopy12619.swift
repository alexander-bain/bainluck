import Foundation

/// #12619 PR 1 — Single centralized reader-facing copy table for the native daily game.
///
/// No UI string lives inside `DailyGameView12619` or `DailyGameViewModel12619` so
/// every label, button, prompt helper, and VoiceOver description can be tuned by the
/// owner in one place without hunting across view builders.
enum DailyGameCopy12619 {
    // MARK: - Navigation & Header
    static let navigationTitle = "Oddly Fun"
    static let inlineHeaderTitle = "Oddly Fun"
    static let loadingMessage = "Loading today's cards..."
    static let retryButton = "Try again"
    static let loadErrorFallback = "We couldn't load today's cards right now."
    static let unscheduledDetailFallback = "No new cards today. Check back tomorrow."
    static let playedTodayBadge = "Played today"
    #if os(macOS)
    static let keptOnPhoneNote = "Kept on this Mac for now"
    #else
    static let keptOnPhoneNote = "Kept on this phone for now"
    #endif
    static let boardSentReadFailedNote = "Your score is on today's board. It could not be loaded just now."
    static let boardSentReadFailedThisGameNote = "Your score is on this game's board. It could not be loaded just now."

    static func boardSentReadFailedNote(isTodaysDaily: Bool, isGroupBoard: Bool = false) -> String {
        (isTodaysDaily && !isGroupBoard) ? boardSentReadFailedNote : boardSentReadFailedThisGameNote
    }

    static func editionSubtitle(asOf: String) -> String {
        let trimmed = asOf.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        if trimmed.lowercased().hasPrefix("numbers as of ") {
            return trimmed
        }
        return "Numbers as of \(trimmed)"
    }

    static func stepProgressLabel(stepIndex: Int, totalSteps: Int) -> String {
        "Step \(stepIndex + 1) of \(totalSteps)"
    }

    static func cardProgressLabel(inStep: Int, perStep: Int) -> String {
        "Card \(inStep) of \(perStep)"
    }

    static func overallCardProgressLabel(stepName: String, cardNumber: Int, totalCards: Int) -> String {
        "\(stepName) · \(cardNumber) of \(totalCards)"
    }

    static func cardProgressMarkAccessibilityLabel(cardNumber: Int, state: String) -> String {
        "Card \(cardNumber): \(state)"
    }

    // MARK: - Steps & 30s Clock (570: A) + In-Play Scoreboard (Decision 670: A)
    static let stepEasyGoalNote = "Counts as played today"
    static let stepMediumShortHint = "Pick one of four"
    static let stepHardShortHint = "Slide to the %"
    static let inPlayPlayerLabel = "You"
    static let inPlayPureLuckLabel = "Pure Luck"

    static func inPlayPlayerScoreText(_ points: Int) -> String {
        "\(inPlayPlayerLabel) \(points)"
    }

    static func inPlayPureLuckScoreText(_ points: Int) -> String {
        "\(inPlayPureLuckLabel) \(points)"
    }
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
    static let coinCompareTitle = "Pure Luck picked"
    static let coinSamePick = "Pure Luck picked the same"
    static let timedOutNoSelectionLabel = "No pick locked in before 0:00"
    static let nextCardButton = "Next card"

    // MARK: - Decision 632 / 653: C / 699: A (Pre-Card-1 Bet Check)
    static let betCheckPrompt = "Quick one before you start: can you bet on anything here?"
    static let betCheckPromptLead = "Quick one before you start: can you "
    static let betCheckPromptBoldWord = "bet"
    static let betCheckPromptTail = " on anything here?"
    static let betCheckBeginButton = "Start card 1"

    static func betCheckOptionLabel(_ choice: DailyGameBetCheckChoice12619) -> String {
        switch choice {
        case .yes:
            return "Yes"
        case .no:
            return "No"
        }
    }

    static func betCheckReply(_ choice: DailyGameBetCheckChoice12619, yesPercent: Int? = nil) -> String {
        switch choice {
        case .yes:
            if let yesPercent, (10...100).contains(yesPercent) {
                return "Many people say yes (\(yesPercent)% so far). Nope: nothing to bet, nothing to buy. You just guess."
            }
            return "Nope: nothing to bet, nothing to buy. You just guess."
        case .no:
            return "Right: nothing to bet, nothing to buy. You just guess."
        }
    }

    static func seeStepSummaryButton(stepName: String) -> String {
        "See \(stepName) summary"
    }

    static func seeFinalRecapButton(isTodaysDaily: Bool = true) -> String {
        isTodaysDaily ? "See today's result" : "See your result"
    }

    static func pointsEarnedBadge(_ points: Int) -> String {
        "+\(points) pts"
    }

    // Draft D3 / Call 290 (#15465): show how far off a non-exact .chance guess was beside the points earned.
    // Count, two-slider (.duo), and tap cards show earned points alone, matching ChanceGame.tsx.
    static func revealScoreLine(points: Int, miss: Int?, isChance: Bool, isExact: Bool) -> String {
        let earned = pointsEarnedBadge(points)
        guard isChance, let miss, !isExact, miss > 0 else { return earned }
        let unit = miss == 1 ? "point" : "points"
        return "\(miss) \(unit) away. \(earned)"
    }

    static func yourPickSummary(_ pickText: String) -> String {
        "Your pick: \(pickText)"
    }

    static func worldAnswerSummary(_ answerText: String) -> String {
        "The world: \(answerText)"
    }

    // MARK: - Step Complete (`702: A`, Call 206)
    static func stepCompleteHeadline(stepName: String) -> String {
        "\(stepName) finished"
    }

    static func stepCompleteShortHeadline(stepName: String, scoreText: String, cardsLeft: Int) -> String {
        cardsLeft > 0
            ? "\(stepName): \(scoreText). \(cardsLeft) cards to go."
            : "\(stepName): \(scoreText)."
    }

    static let pureLuckCard1Intro = "You're up against Pure Luck, which picks at random. Beat it."

    static func stepRunningTotalsLine(yourTotal: Int, pureLuckTotal: Int) -> String {
        if yourTotal > pureLuckTotal {
            return "You lead Pure Luck, \(yourTotal) to \(pureLuckTotal)."
        } else if yourTotal < pureLuckTotal {
            return "Pure Luck leads you, \(pureLuckTotal) to \(yourTotal)."
        } else {
            return "You and Pure Luck are level at \(yourTotal)."
        }
    }

    static let likedCardsHeading = "Which of these were good? Tap any you liked."

    // MARK: - Your 15 Cards (`#15642` Slice 2)
    static func yourCardsHeading(count: Int) -> String {
        "Your \(count) \(count == 1 ? "card" : "cards")"
    }

    static func yourCardsVisibleCount(visible: Int, total: Int) -> String {
        "\(visible) of \(total)"
    }

    static func yourCardsShowAll(total: Int) -> String {
        "Show all \(total)"
    }

    static let yourCardsShowFirstThree = "Show first 3"
    static let yourCardsOpenMarket = "Open market"
    static let yourCardsYouLabel = "You"
    static let yourCardsWorldLabel = "World"

    static func yourCardsPoints(_ points: Int) -> String {
        "\(points) points"
    }

    static func finishedTotalsSummaryLine(yourTotal: Int, pureLuckTotal: Int, maxPoints: Int) -> String {
        let comparison: String
        if yourTotal > pureLuckTotal {
            comparison = "You beat Pure Luck by \(yourTotal - pureLuckTotal)."
        } else if yourTotal < pureLuckTotal {
            comparison = "Pure Luck beat you by \(pureLuckTotal - yourTotal)."
        } else {
            comparison = "You tied Pure Luck."
        }
        return "You \(yourTotal) of \(maxPoints), Pure Luck \(pureLuckTotal). \(comparison)"
    }

    static let easyMilestoneHeadline = "Played today unlocked"
    static let easyMilestoneBody = "You finished the 5 Easy cards. Keep going for Medium and Hard to post a full score."

    static func continueToStepButton(nextStepName: String) -> String {
        "On to \(nextStepName)"
    }

    /// Call 158 (#14803 Row 2): pairs the next round's name with its lowercase server instruction.
    static func nextRoundInstruction(nextStepName: String, serverHow: String) -> String {
        let trimmed = serverHow.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let first = trimmed.first else {
            return "Next round, \(nextStepName)."
        }
        let lowercasedStart = String(first).lowercased() + trimmed.dropFirst()
        return "Next round, \(nextStepName): \(lowercasedStart)"
    }

    // MARK: - Finished Recap
    static let finishedTitle = "Today's Result"
    static let finishedEarlierTitle = "Your Result"
    static func finishedTitle(isTodaysDaily: Bool) -> String {
        isTodaysDaily ? finishedTitle : finishedEarlierTitle
    }
    static let finishedSubtitle = "All 15 cards finished"
    // #15642 Slice 1: whole-hours countdown (never a time zone).
    static func hoursUntilNextDailyCards(now: Date = Date()) -> String {
        let pacific = DailyGameReturnPing12619.pacificTimeZone
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = pacific
        let hour = calendar.component(.hour, from: now)
        let minute = calendar.component(.minute, from: now)
        let minutesRemaining = max(1, 24 * 60 - (hour * 60 + minute))
        let hours = max(1, Int((Double(minutesRemaining) / 60.0).rounded()))
        return hours == 1 ? "New cards in 1 hour." : "New cards in \(hours) hours."
    }

    static func pureLuckBeatSentence(pack: DailyGamePack12619, targetScore: Int) -> String {
        let n = DailyGameScoring12619.pureLuckBeatChancePerHundred(pack: pack, targetScore: targetScore)
        if n <= 0 {
            return "Pure Luck beats \(targetScore) less than once in 100."
        }
        return "Pure Luck beats \(targetScore) about \(n) \(n == 1 ? "time" : "times") in 100."
    }

    static func challengeSendFriendSubtitle(score: Int) -> String {
        "Same 15 cards. A friend tries to beat \(score)."
    }

    static let moreDetailsHeading = "More details"
    static let moreDetailsCollapsedHint = "Steps, topics, charts, and everyone"
    static let moreDetailsHideHint = "Hide"
    static let selfRowLabel = "You"
    static let pureLuckName = "Pure Luck"
    static let firstToPlayToday = "You are the first to play today."
    static let typedNamesVisibilityCutoffDay = "2026-12-15"

    static func dayRankEveryoneTodayLink(rank: Int, totalCount: Int, noun: String) -> String {
        "\(DailyGamePublicBoardLogic12619.ordinal(rank)) of \(totalCount) \(noun) · See everyone"
    }

    static func isStandInBoardNickname(_ raw: String?) -> Bool {
        let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if trimmed.isEmpty { return true }
        if trimmed.caseInsensitiveCompare(selfRowLabel) == .orderedSame { return true }
        return trimmed.range(of: #"^Player\s+\d+$"#, options: [.regularExpression, .caseInsensitive]) != nil
    }

    static func boardDisplayName(forEntryNickname nickname: String?, isSelf: Bool) -> String {
        let trimmed = nickname?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard isSelf else {
            return trimmed.isEmpty ? selfRowLabel : trimmed
        }
        if isStandInBoardNickname(trimmed) {
            return selfRowLabel
        }
        return trimmed.isEmpty ? selfRowLabel : trimmed
    }

    static func dayPossessiveLabel(dayPT: String?, isToday: Bool) -> String {
        if isToday { return "today's" }
        let trimmed = dayPT?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty else { return "this game's" }
        return "\(formattedBoardDay(trimmed))'s"
    }

    static func typedNamesVisibilitySentence(dayPT: String?, isToday: Bool = true) -> String? {
        if isToday {
            return "Your name and score show on today's board."
        }
        let trimmed = dayPT?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !trimmed.isEmpty, trimmed >= typedNamesVisibilityCutoffDay else {
            return nil
        }
        return "Your name and score show on that day's board."
    }

    static func firstToPlayLine(dayPT: String?, isToday: Bool) -> String {
        if isToday { return firstToPlayToday }
        let trimmed = dayPT?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let dayLabel = trimmed.isEmpty ? "that day" : formattedBoardDay(trimmed)
        return "You were the first on \(dayLabel)."
    }

    static func postResultBoardContext(dayPT: String?, isToday: Bool) -> String {
        if isToday { return postResultBoardSoloContext }
        return "Your score is on \(dayPossessiveLabel(dayPT: dayPT, isToday: false)) board."
    }
    static let groupBoardHeading = "Your group"
    static let newCardsMidnightPacificLine = "New cards at midnight Pacific."
    static let pointsSuffix = "pts"
    static let stepBreakdownHeading = "Step by step"

    /// "Ann", "Ann and Bo", "Ann, Bo and Cy" (matches website `joinNames`).
    static func joinNames(_ names: [String]) -> String {
        switch names.count {
        case 0:
            return ""
        case 1:
            return names[0]
        case 2:
            return "\(names[0]) and \(names[1])"
        default:
            return "\(names.dropLast().joined(separator: ", ")) and \(names[names.count - 1])"
        }
    }
    static let topicBreakdownHeading = "Your numbers by topic"
    static func cardByCardSummaryLine(playerBetter: Int, pureLuckBetter: Int, level: Int) -> String {
        "Card by card: you did better on \(playerBetter), Pure Luck on \(pureLuckBetter), level on \(level)."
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

    // MARK: - Post-Result (`627: A` & `633`)
    static let backTomorrowPrompt = "Back tomorrow?"

    static func backTomorrowChoiceLabel(_ choice: DailyGameBackTomorrowChoice12619) -> String {
        switch choice {
        case .yes:
            return "Yes"
        case .maybe:
            return "Maybe"
        case .no:
            return "No"
        }
    }

    static func backTomorrowConfirmation(for choice: DailyGameBackTomorrowChoice12619) -> String {
        switch choice {
        case .yes:
            return "Saved. See you tomorrow."
        case .maybe:
            return "Saved. We'll be here if you stop by."
        case .no:
            return "Saved. Thanks for playing today."
        }
    }

    static func returnForecastText(percent: Int) -> String {
        "Chance you're back tomorrow: \(percent)%"
    }

    // MARK: - Decision 728 (Post-Result Checklist & Solo Board Invitation)
    static let backTomorrowChecklistHeading = "Get set for tomorrow"

    static func backTomorrowChecklistCount(done: Int, total: Int = 3) -> String {
        "\(done) of \(total)"
    }

    static let checklistSignInTitle = "Sign in"
    // Call 281: Rodeo and Showdown are open signed out (#15376); signed-in Daily score sync landed in #15290 / #15437.
    static let checklistSignInLine = "Keeps your scores day to day."
    static let checklistSignInCTA = "Sign in"

    static let checklistNotificationsTitle = "Turn on notifications"
    static let checklistNotificationsLine = "Know when a new game is ready."
    static let checklistNotificationsCTA = "Turn on"

    static let checklistChallengeTitle = "Challenge a friend"
    static let checklistChallengeLine = "Same 15 cards. Bragging rights."
    static let checklistChallengeCTA = "Send"
    static let soloBoardWaitingLine = "You're the first score on today's board."

    static func challengeHeading(score: Int) -> String {
        "Which friend could beat \(score)? 🤔"
    }

    static let challengeBody = "Send today's Oddly Fun run to a friend and see how their picks compare."
    static let challengeShareCTA = "Send challenge"

    static func challengeShareText(
        score: Int,
        maxScore: Int,
        playerName: String? = nil,
        day: String? = nil,
        groupCode: String? = nil
    ) -> String {
        let url = DailyGameChallengeLink639A.buildURL(
            score: score,
            maxScore: maxScore,
            playerName: playerName,
            day: day,
            groupCode: groupCode
        )
        return "I scored \(score) / \(maxScore) on Oddly Fun. Think you can beat it?\n\(url.absoluteString)"
    }

    static let followBridgeHeading = "Follow what you picked"
    static let followBridgeBody = "Keep up to three topics from today's run on My Stuff as their odds move."
    static let followActionLabel = "Follow"
    static let followingActionLabel = "Following"
    static let reminderHeading = "Play again tomorrow"
    static let reminderBody = "One reminder at 9:00 AM on days you have not played."
    static let reminderAcceptCTA = "Remind me tomorrow"
    static let accountHeading = "Save your score"
    static let accountBody = "Sign in to keep today's plays and follows synced across devices."
    static let accountSignInCTA = "Sign in"
    static let continueCTA = "Continue"
    static let notNowCTA = "Not now"
    static let postResultDoneNote = "You're all set for today."

    // MARK: - Group Board Name Prompt & Actions (`654: B` + `#15024` promise 2)
    static let boardNameSheetTitle = "Choose your board name"
    static let boardNameSheetBody = "Your name and score show on today's board. Up to 12 characters."
    static let boardNameFieldPlaceholder = "Your name"
    static let boardNameCancelCTA = "Cancel"
    static let boardAddMyScoreCTA = "Add my game to this board"
    static let boardTryAgainCTA = "Try again"
    static let boardChangeNameCTA = "Change name"
    static let boardSaveNameCTA = "Save name"
    static let boardRenameSaveCTA = "Save"
    static let boardRenameSavingCTA = "Saving…"
    static let boardSenderBadge = "sent the link"
    static let boardJoinHeading = "Join a friend's board"
    static let boardJoinPlaceholder = "Paste friend's link or code"
    static let boardJoinCTA = "Join"
    static let boardJoinInvalidError = "Paste a challenge link or group code from a friend."
    static let alreadyFinishedDayBody = "Add your game to this group's board so everyone here sees your score."

    static func alreadyFinishedDayHeading(playerName: String?) -> String {
        if let cleaned = DailyGameChallengeLink639A.cleanNickname(playerName),
           !isStandInBoardNickname(cleaned) {
            return "You already finished this day's cards as \(cleaned)."
        }
        return "You already finished this day's cards."
    }

    static func unnamedBoardRenameHeading(_ standInName: String) -> String {
        "You are on this group's board as \(standInName)"
    }

    static func unnamedBoardRenameSubtitle(dayPT: String?, isToday: Bool) -> String {
        if let notice = typedNamesVisibilitySentence(dayPT: dayPT, isToday: isToday) {
            return "\(notice) Up to 12 characters."
        }
        return "\(dayPossessiveLabel(dayPT: dayPT, isToday: isToday)) public board assigns a separate name."
    }

    static func boardCurrentNameLine(_ nickname: String) -> String {
        "On today's board as \(nickname)"
    }

    static func boardSavedForNextNote(_ nickname: String) -> String {
        "Saved as \(nickname) for your next board."
    }

    static func boardNameConfirmCTA(forChallenge: Bool) -> String {
        forChallenge ? challengeShareCTA : boardSaveNameCTA
    }

    // MARK: - Decision 640: A (Crown Home Screen Icon Offer)
    static let crownOfferTitle = "Top of the board."
    static let crownOfferBody = "Wear the crown on your Home Screen."
    static let crownOfferButton = "Wear the crown"
    static let crownOfferAppliedNote = "Wearing the crown."
    static let crownOfferFootnote = "Change it any time in Preferences."
    static let crownOfferError = "Couldn't switch the app icon right now."

    // MARK: - Public Board (`GET /api/guess/board`)
    static let publicBoardHeading = "Everyone today"
    static let yourGroupRowPill = "your group"

    static func publicBoardHeading(isToday: Bool, dayPT: String?) -> String {
        if isToday { return publicBoardHeading }
        if let dayPT, !dayPT.isEmpty {
            return "Everyone on \(formattedBoardDay(dayPT))"
        }
        return publicBoardHeading
    }

    static func formattedBoardDay(_ dayPT: String) -> String {
        let pacific = DailyGameReturnPing12619.pacificTimeZone
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = pacific
        let parser = DateFormatter()
        parser.calendar = calendar
        parser.timeZone = pacific
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.dateFormat = "yyyy-MM-dd"
        guard let date = parser.date(from: dayPT) else { return dayPT }
        let out = DateFormatter()
        out.calendar = calendar
        out.timeZone = pacific
        out.locale = Locale(identifier: "en_US")
        out.dateFormat = "MMM d"
        return out.string(from: date)
    }
    static let publicBoardSheetTitle = "Today's board"
    static let publicBoardSeeButton = "See today's board"
    static let publicBoardHideButton = "Hide today's board"
    static let publicBoardLoading = "Loading today's board..."
    static let publicBoardEmpty = "No finished games saved on today's public board yet."
    static let boardAllRowsHidden = "All entries on this page are hidden on this device."
    static let publicBoardLoadError = "Could not load today's board right now."
    static let publicBoardRefreshError = "Couldn't refresh today's board. Showing the last saved list."
    static let publicBoardYouBadge = "You"
    static let publicBoardPrevious = "Previous"
    static let publicBoardNext = "Next"
    static let publicBoardDone = "Done"
    static let publicBoardRetry = "Try again"

    static func publicBoardGamesCount(_ count: Int) -> String {
        "\(count) \(count == 1 ? "game" : "games")"
    }

    static func publicBoardPlaceSummary(rank: Int, totalCount: Int) -> String {
        "You finished \(DailyGamePublicBoardLogic12619.ordinal(rank)) of \(totalCount)."
    }

    static func publicBoardPageLabel(page: Int, totalPages: Int) -> String {
        "Page \(page) of \(totalPages)"
    }

    // MARK: - First Run Post-Result (`#14966`, Decisions `679: A`, `692: C`, Calls 192 & 196)
    static let postResultBoardSoloContext = "Your score is on today's board."
    static func postResultBoardInviteContext(sender: String) -> String {
        "See how you and \(sender) did."
    }
    static let postResultMoreWaysHeading = "More to play"
    static let postResultRodeoTitle = "The Rodeo"
    static let postResultRodeoLine = "Stay within 20 points and keep going."
    static let postResultShowdownTitle = "Showdown"
    static let postResultShowdownLine = "Ten cards, one phone. Closest wins."
    static let postResultAddAnswersProfileLine = "Add today's answers to your profile. Free."

    // MARK: - Come-Back Reminder & What Bain Luck Is (`#15642` Slice 3)
    static let comeBackReminderHeading = "Tomorrow's game, on time."
    static let comeBackReminderReasons = [
        "A reminder at 9:00 AM when the cards are ready",
        "A 1 on the icon until the day is played",
        "The crown icon for winning a group",
    ]
    static let comeBackReminderCTA = "Remind me at 9:00 AM"
    static let comeBackReminderNoThanks = "No thanks"
    static let comeBackReminderDoneNote = "Reminder set for 9:00 AM."

    static let whatBainLuckIsHeading = "Every card was a live number"
    static let whatBainLuckIsBody = "Bain Luck shows what the world thinks will happen, as one clear percentage. Nothing to bet, nothing to buy."
    static let whatBainLuckIsExploreCTA = "See what is moving today"

    // MARK: - Name Asked at Send (`#15642` Slice 4, Call 312 item 2)
    static let sendNameHeading = "What should we call you?"
    static let sendNameBody = "Your friend sees this on the invite. Your name and score show on today's board."
    static let sendNamePlaceholder = "Your name"
    static let sendNameSaveCTA = "Save and send"
    static let sendNameSavingCTA = "Saving…"
    static let sendNameSkipCTA = "Skip"
    static let sendNameInvalidError = "Letters, numbers, spaces, periods, apostrophes, and hyphens only."

    static func sendNameBody(dayPT: String?, isToday: Bool = true) -> String {
        if let notice = typedNamesVisibilitySentence(dayPT: dayPT, isToday: isToday) {
            return "Your friend sees this on the invite. \(notice)"
        }
        return "Your friend sees this on the invite and the group board."
    }

    // MARK: - You, over time (`#15642` Slice 5)
    static let statsSlotHeading = "You, over time"
    static let statsSlotLoadingBadge = "Loading"
    static let statsSlotLoadingBody = "Reading your record across recent days."
    static let statsSlotUnavailableFallback = "Could not load your saved stats right now."
    static let statsSlotRetryCTA = "Try again"
    static let statsSlotEmptyBody = "Your Daily stats appear after your first finished day."
    static let statsSlotTopicsEmptyBody = "Play a full day of cards to see accuracy by topic."
    static let statsSlotStreakTile = "Streak"
    static let statsSlotBestTile = "Best"
    static let statsSlotAverageTile = "Average"

    static func statsSlotAddAnswersLine(dayPossessive: String) -> String {
        "Add \(dayPossessive) answers to your profile. Free."
    }

    static func statsSlotSparseNote(daysPlayed: Int) -> String {
        let unit = daysPlayed == 1 ? "day" : "days"
        return "Early read from \(daysPlayed) \(unit) played."
    }

    // MARK: - Board Name Report & Device Block (`#15010` / `#15642` Call 366, Decisions `666: A` & `806: A`)
    static let boardReportButton = "Report"
    static let boardReportConfirmPrompt = "Report this name?"
    static let boardReportConfirmAction = "Report name"
    static let boardReportCancel = "Cancel"
    static let boardReportSending = "Sending…"
    static let boardReportConfirmed = "Reported and hidden."
    static let boardReportError = "Could not send that report right now."
    static let boardReportRateLimitedError = "Too many reports right now. Please try again later."
    static let boardReportRetry = "Try again"

    static let boardBlockButton = "Block"
    static let boardBlockUndo = "Undo"
    static let boardUnblockButton = "Unblock"

    static func boardBlockedConfirmed(_ name: String) -> String {
        "Blocked \(name). Hidden on this device."
    }

    static func boardBlockedListToggle(count: Int) -> String {
        count == 1 ? "1 blocked name on this device" : "\(count) blocked names on this device"
    }

    // MARK: - Daily Reveal Card Rating (`#15018`, `#15020`, Decision `691: A`)
    static let cardRatingPrompt = "Was this a good card?"
    static let cardRatingUpAccessibilityLabel = "Good card"
    static let cardRatingDownAccessibilityLabel = "Not a good card"
    static let cardRatingReasonUnknownSubject = "Didn't know the subject"
    static let cardRatingReasonTooHard = "Too hard to guess"
    static let cardRatingReasonConfusing = "Confusing"
    static let cardRatingReasonNotInteresting = "Not interesting"
    static let cardRatingReasonThanks = "Thanks."
    static let cardRatingNotSaved = "Not saved. Tap again."

    static func cardRatingReasonTitle(_ reason: DailyGameCardDownvoteReason15020) -> String {
        switch reason {
        case .unknownSubject: return cardRatingReasonUnknownSubject
        case .tooHard: return cardRatingReasonTooHard
        case .confusing: return cardRatingReasonConfusing
        case .notInteresting: return cardRatingReasonNotInteresting
        }
    }
}
