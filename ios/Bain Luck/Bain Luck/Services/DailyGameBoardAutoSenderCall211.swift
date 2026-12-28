import Foundation

/// Reads Pure Luck's slider guess from `coinSliders[index]` when present and valid for that card,
/// falling back to the card's middle guess (`DailyGameWinChanceA9.coinSliderStartGuess`), while
/// delegating tap cards to `DailyGameWinChanceA9.coinGuess` (`Call 212`).
nonisolated enum DailyGamePureLuckSliderCall211 {
    static func coinGuess(
        pack: DailyGamePack12619,
        index: Int,
        coinSliders: [Int?]?
    ) -> Int {
        guard pack.cards.indices.contains(index) else { return 0 }
        let card = pack.cards[index]
        if !DailyGameScoring12619.isTap(card) {
            if let sliders = coinSliders,
               sliders.indices.contains(index),
               let drawn = sliders[index],
               DailyGameScoring12619.isValidGuess(card, guess: drawn) {
                return drawn
            }
            return DailyGameWinChanceA9.coinSliderStartGuess(for: card)
        }
        return DailyGameWinChanceA9.coinGuess(pack: pack, index: index)
    }
}

nonisolated enum DailyGameBoardSendOutcomeCall211: Equatable, Sendable {
    case sent(groupCode: String, nickname: String, entryId: Int?)
    case alreadySent(groupCode: String, nickname: String)
    case skippedIncomplete
    case skippedNoSavedGame
    case staleIgnored
    case packChanged(String)
    case failed(String)
}

/// Sends every finished iOS Daily game to the day's board (signed in or not, once per game)
/// and catches up a finished game already saved on the device for the current day when the
/// updated build opens (`Call 211`).
@MainActor
final class DailyGameBoardAutoSenderCall211 {
    typealias Submitter = @Sendable (
        _ groupCode: String,
        _ submission: DailyGameGroupEntrySubmission12619
    ) async throws -> DailyGameGroupBoardResponse12619

    static let shared = DailyGameBoardAutoSenderCall211()

    private let store: DailyGameGroupStore12619
    private let tracker: DailyGameReturnPing12619
    private let submitter: Submitter
    private let codeGenerator: () -> String
    private let playerNumberGenerator: () -> Int
    private var inFlightKeys: Set<String> = []
    private var sendGeneration: Int = 0
    private(set) var lastAcceptedBoard: DailyGameGroupBoardResponse12619?

    func invalidatePendingSubmissions() {
        sendGeneration += 1
        inFlightKeys.removeAll()
        lastAcceptedBoard = nil
    }

    init(
        store: DailyGameGroupStore12619 = .shared,
        tracker: DailyGameReturnPing12619 = .shared,
        submitter: @escaping Submitter = { groupCode, submission in
            try await APIClient.shared.submitDailyGameGroupEntry12619(
                groupCode: groupCode,
                submission: submission
            )
        },
        codeGenerator: @escaping () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        playerNumberGenerator: @escaping () -> Int = { Int.random(in: 1000...9999) }
    ) {
        self.store = store
        self.tracker = tracker
        self.submitter = submitter
        self.codeGenerator = codeGenerator
        self.playerNumberGenerator = playerNumberGenerator
    }

    func sendFinishedGame(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        preferredNickname: String? = nil,
        persistPreferredNickname: Bool = true,
        incomingGroupCode: String? = nil,
        packVersion: String? = nil
    ) async -> DailyGameBoardSendOutcomeCall211 {
        let trimmedDay = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedDay.isEmpty, !answers.isEmpty else {
            return .skippedIncomplete
        }

        if let incomingGroupCode,
           DailyGameGroupBoardLogic12619.isValidGroupCode(incomingGroupCode) {
            store.saveKeptGroupCode(incomingGroupCode)
        }
        let code = (incomingGroupCode.flatMap { DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil })
            ?? store.ensureKeptGroupCode(generator: codeGenerator)

        if store.hasSubmitted(groupCode: code, dayPT: trimmedDay, packVersion: packVersion) {
            let existing = store.submittedNickname(groupCode: code, dayPT: trimmedDay)
                ?? store.effectiveBoardName(generator: playerNumberGenerator)
            return .alreadySent(groupCode: code, nickname: existing)
        }

        let dedupKey = "\(trimmedDay)|\(code)|\(packVersion ?? "")"
        if inFlightKeys.contains(dedupKey) {
            let pendingName = store.effectiveBoardName(generator: playerNumberGenerator)
            return .alreadySent(groupCode: code, nickname: pendingName)
        }
        inFlightKeys.insert(dedupKey)
        let generation = sendGeneration
        defer {
            if generation == sendGeneration {
                inFlightKeys.remove(dedupKey)
            }
        }

        let cleanedPreferred: String? = {
            guard let cleaned = DailyGameChallengeLink639A.cleanNickname(preferredNickname),
                  cleaned.caseInsensitiveCompare("you") != .orderedSame else {
                return nil
            }
            return cleaned
        }()

        let explicitName = cleanedPreferred ?? store.boardName
        let usingGeneratedDefault = (explicitName == nil)
        let usingInferredNickname = (cleanedPreferred != nil && !persistPreferredNickname && store.boardName == nil)
        let shouldPersistBoardName = (cleanedPreferred != nil && persistPreferredNickname) || store.boardName != nil
        var candidateNickname = explicitName ?? store.effectiveBoardName(generator: playerNumberGenerator)

        let maxAttempts = (usingGeneratedDefault || usingInferredNickname) ? 5 : 1
        var lastErrorMessage = "Could not add your score right now."

        for attempt in 0..<maxAttempts {
            let submission = DailyGameGroupEntrySubmission12619(
                day: trimmedDay,
                nickname: candidateNickname,
                answers: answers.map { Optional($0) },
                stepTimes: stepTimes,
                packVersion: packVersion
            )
            do {
                let board = try await submitter(code, submission)
                guard generation == sendGeneration else {
                    return .staleIgnored
                }
                guard DailyGameGroupBoardViewModel12619.responseMatchesSubmittedPackVersion(
                    submitted: submission.packVersion,
                    returned: board.packVersion
                ) else {
                    return .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
                }
                let isOwned = DailyGameGroupBoardViewModel12619.isOwnedSubmissionReceipt555(
                    board: board,
                    submittedNickname: candidateNickname
                )
                guard isOwned else {
                    return .sent(
                        groupCode: code,
                        nickname: candidateNickname,
                        entryId: nil
                    )
                }
                let matched = board.entries.first {
                    $0.nickname.caseInsensitiveCompare(candidateNickname) == .orderedSame
                }
                let finalNickname = DailyGameChallengeLink639A.cleanNickname(matched?.nickname)
                    ?? candidateNickname
                let resolvedEntryId = matched?.entryId ?? board.entryId
                lastAcceptedBoard = board
                if let snapshotRow = board.entries.first(where: { entry in
                    if let resolvedEntryId {
                        return entry.entryId == resolvedEntryId
                    }
                    return entry.nickname.caseInsensitiveCompare(finalNickname) == .orderedSame
                }) {
                    store.saveConfirmedSelfSnapshot(
                        DailyGameGroupBoardViewModel12619.ConfirmedSelfBoardSnapshot545(
                            groupCode: board.groupCode,
                            day: board.day,
                            packVersion: board.packVersion,
                            entryId: snapshotRow.entryId,
                            nickname: snapshotRow.nickname,
                            points: snapshotRow.points,
                            stepPoints: snapshotRow.stepPoints
                        )
                    )
                }
                store.recordSubmitted(
                    groupCode: code,
                    dayPT: trimmedDay,
                    nickname: finalNickname,
                    entryId: resolvedEntryId,
                    entryKey: board.entryKey,
                    packVersion: board.packVersion ?? submission.packVersion
                )
                if shouldPersistBoardName {
                    store.saveBoardName(finalNickname)
                }
                return .sent(
                    groupCode: code,
                    nickname: finalNickname,
                    entryId: resolvedEntryId
                )
            } catch let APIError.httpError(statusCode, body) {
                guard generation == sendGeneration else {
                    return .staleIgnored
                }
                if DailyGameGroupBoardViewModel12619.isDailyPackChangedResponse(
                    statusCode: statusCode,
                    body: body
                ) {
                    return .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
                }
                if (usingGeneratedDefault || usingInferredNickname) && statusCode == 409 && attempt + 1 < maxAttempts {
                    candidateNickname = store.regenerateDefaultPlayerName(
                        excluding: candidateNickname,
                        generator: playerNumberGenerator
                    )
                    continue
                }
                lastErrorMessage = DailyGameGroupBoardViewModel12619.readerSafeSubmitError(
                    statusCode: statusCode,
                    body: body
                )
                break
            } catch {
                guard generation == sendGeneration else {
                    return .staleIgnored
                }
                lastErrorMessage = "Could not add your score right now."
                break
            }
        }

        return .failed(lastErrorMessage)
    }

    func catchUpTodayIfNeeded(
        pack: DailyGamePack12619,
        dayPT: String? = nil,
        preferredNickname: String? = nil,
        persistPreferredNickname: Bool = true,
        incomingGroupCode: String? = nil,
        expectedPackVersion: String? = nil
    ) async -> DailyGameBoardSendOutcomeCall211 {
        let targetDay = dayPT ?? pack.id
        guard let saved = tracker.loadLocalCompletion(for: targetDay) else {
            return .skippedNoSavedGame
        }
        guard !pack.cards.isEmpty, saved.answers.count >= pack.cards.count else {
            return .skippedIncomplete
        }
        let timedOutSet = Set(saved.timedOutIndices)
        for index in pack.cards.indices {
            if saved.answers[index] == nil && !timedOutSet.contains(index) {
                return .skippedIncomplete
            }
        }
        if let savedVersion = saved.packVersion,
           let expectedPackVersion,
           savedVersion != expectedPackVersion {
            return .packChanged(DailyGameGroupBoardViewModel12619.dailyPackChangedMessage)
        }

        let normalizedAnswers = DailyGameScoring12619.submissionAnswers(
            pack: pack,
            answers: saved.answers
        )
        let stepCount = max(1, pack.steps.count)
        let rawStepTimes = saved.stepTimes ?? []
        let maxPerStep = max(1, pack.perRound) * DailyGameScoring12619.maxReportedSecondsPerCard
        let normalizedStepTimes: [Int] = (0..<stepCount).map { idx in
            let raw = idx < rawStepTimes.count ? rawStepTimes[idx] : 0
            return max(0, min(maxPerStep, raw))
        }

        return await sendFinishedGame(
            dayPT: targetDay,
            answers: normalizedAnswers,
            stepTimes: normalizedStepTimes,
            preferredNickname: preferredNickname,
            persistPreferredNickname: persistPreferredNickname,
            incomingGroupCode: incomingGroupCode,
            packVersion: saved.packVersion
        )
    }
}
