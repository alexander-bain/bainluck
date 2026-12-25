import Combine
import Foundation

/// Manages loading and submitting entries for one `#12619` daily game group board.
@MainActor
final class DailyGameGroupBoardViewModel12619: ObservableObject {
    enum LoadState: Equatable {
        case idle
        case loading
        case loaded(DailyGameGroupBoardResponse12619)
        case failed(String)
    }

    static let dailyPackChangedMessage = "Today's game was updated. Start a fresh run to post to the board."

    @Published private(set) var state: LoadState = .idle
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var lastRefreshedAt: Date?
    @Published private(set) var refreshError: String?
    @Published private(set) var isSubmitting: Bool = false
    @Published private(set) var submissionError: String? {
        didSet {
            if submissionError != nil {
                submissionErrorGeneration += 1
            }
        }
    }
    @Published private(set) var lastSubmitWasNameRefusal: Bool = false
    @Published private(set) var lastSubmitWasPackChanged: Bool = false
    @Published private(set) var lastSubmitVerifiedOwnReceipt555: Bool = false
    @Published private(set) var recoveryGeneration: Int = 0
    nonisolated struct ConfirmedSelfBoardSnapshot545: Equatable, Sendable {
        let groupCode: String
        let day: String
        let packVersion: String?
        let entryId: Int?
        let nickname: String
        let points: Int
        let stepPoints: [Int]
    }

    nonisolated static func isOwnedSubmissionReceipt555(
        board: DailyGameGroupBoardResponse12619,
        submittedNickname: String
    ) -> Bool {
        let expected = (DailyGameChallengeLink639A.cleanNickname(submittedNickname)
            ?? submittedNickname.trimmingCharacters(in: .whitespacesAndNewlines)).lowercased()
        guard !expected.isEmpty else { return false }
        let normalizedName: (DailyGameGroupBoardEntry12619) -> String = { entry in
            (DailyGameChallengeLink639A.cleanNickname(entry.nickname)
                ?? entry.nickname.trimmingCharacters(in: .whitespacesAndNewlines)).lowercased()
        }
        let hasEntryKey = !(board.entryKey?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        if let entryId = board.entryId, entryId > 0 {
            if let matched = board.entries.first(where: { $0.entryId == entryId }) {
                return normalizedName(matched) == expected
            }
            return hasEntryKey
        }
        if board.entries.contains(where: { normalizedName($0) == expected }) {
            return true
        }
        return hasEntryKey && board.entries.isEmpty
    }
    private var lastSubmitHTTPStatusCode: Int?
    private(set) var submitGeneration: Int = 0
    private(set) var submissionErrorGeneration: Int = 0
    private var confirmedSelfSnapshots: [String: ConfirmedSelfBoardSnapshot545] = [:]
    private var rejectedPackVersions545: Set<String> = []
    private var rejectedUnversionedDays545: Set<String> = []

    func isPackVersionRejected545(packVersion: String?, dayPT: String) -> Bool {
        if let version = packVersion?.trimmingCharacters(in: .whitespacesAndNewlines), !version.isEmpty {
            return rejectedPackVersions545.contains(version)
        }
        return rejectedUnversionedDays545.contains(dayPT)
    }

    private func recordRejectedPackVersion545(packVersion: String?, dayPT: String?) {
        if let version = packVersion?.trimmingCharacters(in: .whitespacesAndNewlines), !version.isEmpty {
            rejectedPackVersions545.insert(version)
        } else if let day = dayPT?.trimmingCharacters(in: .whitespacesAndNewlines), !day.isEmpty {
            rejectedUnversionedDays545.insert(day)
        }
    }

    private static func snapshotKey(groupCode: String, day: String) -> String {
        "\(groupCode)|\(day)"
    }

    typealias EntryRenamer = @Sendable (String, Int, String, String) async throws -> DailyGameGroupBoardResponse12619

    private var requestNumber = 0
    private var requestedBoard: (group: String, day: String)?
    private(set) var boardRefreshGeneration: Int = 0
    private let loader: @Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619
    private let submitter: @Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619
    private let renamer: EntryRenamer
    private let nowProvider: @Sendable () -> Date
    private let snapshotStore: DailyGameGroupStore12619

    init(
        loader: (@Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619)? = nil,
        submitter: (@Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619)? = nil,
        renamer: EntryRenamer? = nil,
        nowProvider: @escaping @Sendable () -> Date = { Date() },
        snapshotStore: DailyGameGroupStore12619 = .shared
    ) {
        self.loader = loader ?? { groupCode, day in
            try await APIClient.shared.fetchDailyGameGroupBoard12619(groupCode: groupCode, day: day)
        }
        self.submitter = submitter ?? { groupCode, submission in
            try await APIClient.shared.submitDailyGameGroupEntry12619(groupCode: groupCode, submission: submission)
        }
        self.renamer = renamer ?? { groupCode, entryId, entryKey, nickname in
            try await APIClient.shared.renameDailyGameGroupEntry15642(
                groupCode: groupCode,
                entryId: entryId,
                entryKey: entryKey,
                nickname: nickname
            )
        }
        self.nowProvider = nowProvider
        self.snapshotStore = snapshotStore
    }

    var rankedRows: [DailyGameGroupBoardLogic12619.RankedRow] {
        guard case .loaded(let response) = state else { return [] }
        return DailyGameGroupBoardLogic12619.rankedRows(from: response.entries)
    }

    /// Loads group standings while keeping an already-loaded board on screen during
    /// reloads and when a background reload fails (`#14763` / Piece 6b).
    func load(groupCode: String, day: String? = nil) async {
        requestNumber += 1
        submitGeneration += 1
        boardRefreshGeneration += 1
        isSubmitting = false
        let currentRequest = requestNumber
        let requestedDay = day ?? DailyGameBadge625A.pacificDayString(for: nowProvider())
        requestedBoard = (groupCode, requestedDay)
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            isRefreshing = false
            lastRefreshedAt = nil
            state = .failed("That group link looks invalid.")
            return
        }
        refreshError = nil
        let hasExistingBoardForGroup: Bool = {
            if case .loaded(let existing) = state, existing.groupCode == groupCode, existing.day == requestedDay {
                return true
            }
            return false
        }()
        if hasExistingBoardForGroup {
            isRefreshing = true
        } else {
            state = .loading
            lastRefreshedAt = nil
            isRefreshing = false
        }
        defer { if currentRequest == requestNumber { isRefreshing = false } }
        do {
            // In a task of its own: a pull's task ends when the page redraws under it (#16703).
            let board = try await Task { try await loader(groupCode, requestedDay) }.value
            guard currentRequest == requestNumber else { return }
            let confirmed = confirmedSelfSnapshots[Self.snapshotKey(groupCode: groupCode, day: requestedDay)]
                ?? snapshotStore.confirmedSelfSnapshot(groupCode: groupCode, dayPT: requestedDay)
            if Self.isConflictingLaterBoardRead545(incoming: board, confirmed: confirmed) {
                refreshError = Self.dailyPackChangedMessage
                if !hasExistingBoardForGroup {
                    state = .failed(Self.dailyPackChangedMessage)
                }
                return
            }
            state = .loaded(board)
            lastRefreshedAt = nowProvider()
            refreshError = nil
        } catch {
            guard currentRequest == requestNumber else { return }
            if hasExistingBoardForGroup {
                refreshError = "Could not refresh the board right now."
            } else {
                state = .failed("Could not load this group's board right now.")
            }
        }
    }

    private enum SubmitResult15642 {
        case loaded(DailyGameGroupBoardResponse12619)
        case failed(packChanged: Bool, nameRefusal: Bool, clientError: Bool)
        case staleIgnored
    }

    @discardableResult
    func submit(groupCode: String, submission: DailyGameGroupEntrySubmission12619) async -> Bool {
        if case .loaded = await submitWithBoard15642(groupCode: groupCode, submission: submission) {
            return true
        }
        return false
    }

    private func submitWithBoard15642(
        groupCode: String,
        submission: DailyGameGroupEntrySubmission12619,
        targetStore: DailyGameGroupStore12619? = nil
    ) async -> SubmitResult15642 {
        submitGeneration += 1
        let currentSubmit = submitGeneration
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
        lastSubmitHTTPStatusCode = nil
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            submissionError = "That group link looks invalid."
            return .failed(packChanged: false, nameRefusal: false, clientError: true)
        }
        isSubmitting = true
        submissionError = nil
        defer {
            if currentSubmit == submitGeneration {
                isSubmitting = false
            }
        }
        do {
            let requestAtSubmission = requestNumber
            let board = try await submitter(groupCode, submission)
            let matchesVersion = Self.responseMatchesSubmittedPackVersion(
                submitted: submission.packVersion,
                returned: board.packVersion
            )
            if !matchesVersion {
                recordRejectedPackVersion545(packVersion: submission.packVersion, dayPT: submission.day)
            }
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            guard matchesVersion else {
                lastSubmitWasPackChanged = true
                lastSubmitWasNameRefusal = false
                submissionError = Self.dailyPackChangedMessage
                return .failed(packChanged: true, nameRefusal: false, clientError: true)
            }
            if requestAtSubmission == requestNumber ||
                (requestedBoard?.group == board.groupCode && requestedBoard?.day == board.day) {
                requestNumber += 1
                requestedBoard = (board.groupCode, board.day)
                state = .loaded(board)
                isRefreshing = false
                lastRefreshedAt = nowProvider()
                refreshError = nil
            }
            if Self.isOwnedSubmissionReceipt555(board: board, submittedNickname: submission.nickname) {
                recordConfirmedSelfSnapshot(
                    board: board,
                    entryId: board.entryId,
                    nickname: submission.nickname,
                    targetStore: targetStore
                )
            }
            return .loaded(board)
        } catch let APIError.httpError(code, body) {
            let isPackChanged = Self.isDailyPackChangedResponse(statusCode: code, body: body)
            if isPackChanged {
                recordRejectedPackVersion545(packVersion: submission.packVersion, dayPT: submission.day)
            }
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            lastSubmitHTTPStatusCode = code
            let isNameRefusal = !isPackChanged && Self.isNicknameRefusalResponse(statusCode: code, body: body)
            lastSubmitWasPackChanged = isPackChanged
            lastSubmitWasNameRefusal = isNameRefusal
            submissionError = Self.readerSafeSubmitError(statusCode: code, body: body)
            return .failed(
                packChanged: isPackChanged,
                nameRefusal: isNameRefusal,
                clientError: (400..<500).contains(code)
            )
        } catch {
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            lastSubmitHTTPStatusCode = nil
            lastSubmitWasPackChanged = false
            submissionError = "Could not add your score right now."
            return .failed(packChanged: false, nameRefusal: false, clientError: false)
        }
    }

    /// Ensures the player has a kept group code (`443: A`) and posts today's score once before
    /// opening the share sheet (`654: B`). Refused names surface `blockedByNameError = true`;
    /// other post failures keep `groupCode` valid so sharing can still proceed and "Try again" retries.
    func prepareChallengeSend(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        boardName: String,
        store: DailyGameGroupStore12619,
        generator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        packVersion: String? = nil
    ) async -> (groupCode: String, posted: Bool, blockedByNameError: Bool) {
        let res = await prepareChallengeSendDetailed(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            incomingGroupCode: incomingGroupCode,
            boardName: boardName,
            store: store,
            generator: generator,
            packVersion: packVersion
        )
        return (res.groupCode, res.posted, res.blockedByNameError)
    }

    func prepareChallengeSendDetailed(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        boardName: String,
        store: DailyGameGroupStore12619,
        generator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        packVersion: String? = nil
    ) async -> (groupCode: String, posted: Bool, blockedByNameError: Bool, packChanged: Bool, clientError: Bool, staleIgnored: Bool) {
        if let incomingGroupCode, DailyGameGroupBoardLogic12619.isValidGroupCode(incomingGroupCode) {
            store.saveKeptGroupCode(incomingGroupCode)
        }
        let code = (incomingGroupCode.flatMap { DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil })
            ?? store.ensureKeptGroupCode(generator: generator)
        let result = await addScoreToBoardDetailed(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            groupCode: code,
            boardName: boardName,
            store: store,
            packVersion: packVersion
        )
        return (code, result.posted, result.blockedByNameError, result.packChanged, result.clientError, result.staleIgnored)
    }

    /// Posts today's finished run to a group board once per `(dayPT, groupCode)` and saves `boardName`.
    func addScoreToBoard(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        groupCode: String,
        boardName: String,
        store: DailyGameGroupStore12619,
        packVersion: String? = nil
    ) async -> (posted: Bool, blockedByNameError: Bool) {
        let res = await addScoreToBoardDetailed(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            groupCode: groupCode,
            boardName: boardName,
            store: store,
            packVersion: packVersion
        )
        return (res.posted, res.blockedByNameError)
    }

    func addScoreToBoardDetailed(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        groupCode: String,
        boardName: String,
        store: DailyGameGroupStore12619,
        packVersion: String? = nil
    ) async -> (posted: Bool, blockedByNameError: Bool, packChanged: Bool, clientError: Bool, staleIgnored: Bool) {
        lastSubmitVerifiedOwnReceipt555 = false
        if isPackVersionRejected545(packVersion: packVersion, dayPT: dayPT) {
            lastSubmitWasPackChanged = true
            lastSubmitWasNameRefusal = false
            submissionError = Self.dailyPackChangedMessage
            return (false, false, true, true, false)
        }
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            submissionError = "That group link looks invalid."
            return (false, false, false, true, false)
        }
        let trimmedName = boardName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else {
            lastSubmitWasNameRefusal = true
            submissionError = "Please enter a name for the board."
            return (false, true, false, true, false)
        }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(boardName),
              let cleanedName = DailyGameChallengeLink639A.cleanNickname(boardName),
              cleanedName.lowercased() != "you" else {
            lastSubmitWasNameRefusal = true
            submissionError = DailyGameCopy12619.sendNameInvalidError
            return (false, true, false, true, false)
        }
        store.saveKeptGroupCode(groupCode)
        if store.hasSubmitted(groupCode: groupCode, dayPT: dayPT, packVersion: packVersion) {
            store.saveBoardName(cleanedName)
            store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: cleanedName, packVersion: packVersion, preserveRunGeneration: true)
            submissionError = nil
            return (true, false, false, false, false)
        }
        let submitResult = await submitWithBoard15642(
            groupCode: groupCode,
            submission: DailyGameGroupEntrySubmission12619(
                day: dayPT,
                nickname: cleanedName,
                answers: answers,
                stepTimes: stepTimes,
                packVersion: packVersion
            ),
            targetStore: store
        )
        switch submitResult {
        case .staleIgnored:
            return (false, false, false, false, true)
        case .loaded(let board):
            store.saveBoardName(cleanedName)
            let isOwned = Self.isOwnedSubmissionReceipt555(board: board, submittedNickname: cleanedName)
            lastSubmitVerifiedOwnReceipt555 = isOwned
            if isOwned {
                let submittedEntryId = board.entryId ?? submittedEntryIdInLoadedBoard(groupCode: groupCode, nickname: cleanedName)
                store.recordSubmitted(
                    groupCode: groupCode,
                    dayPT: dayPT,
                    nickname: cleanedName,
                    entryId: submittedEntryId,
                    entryKey: board.entryKey,
                    packVersion: board.packVersion ?? packVersion
                )
            }
            return (true, false, false, false, false)
        case .failed(let packChanged, let nameRefusal, let clientError):
            if !nameRefusal && !packChanged && !clientError {
                store.saveBoardName(cleanedName)
            }
            return (false, nameRefusal, packChanged, clientError, false)
        }
    }

    /// Automatically posts today's finished Daily score with no user tap (`#15024` promise 2).
    /// Call 186: resolves ONLY `explicit boardName -> stable device "Player XXXX"` (never an
    /// unconfirmed account given name) and retries once with a fresh `"Player XXXX"` on a `409`
    /// name conflict (never on `409 daily_pack_changed`).
    @discardableResult
    func autoAddFinishedScore(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        store: DailyGameGroupStore12619,
        persistKeptCodeBeforeSubmit: Bool = true,
        codeGenerator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        playerNumberGenerator: () -> Int = { Int.random(in: 1000...9999) },
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool) {
        let res = await autoAddFinishedScoreDetailed(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            incomingGroupCode: incomingGroupCode,
            store: store,
            persistKeptCodeBeforeSubmit: persistKeptCodeBeforeSubmit,
            codeGenerator: codeGenerator,
            playerNumberGenerator: playerNumberGenerator,
            packVersion: packVersion
        )
        return (res.groupCode, res.nickname, res.posted)
    }

    @discardableResult
    func autoAddFinishedScoreDetailed(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        store: DailyGameGroupStore12619,
        persistKeptCodeBeforeSubmit: Bool = true,
        codeGenerator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        playerNumberGenerator: () -> Int = { Int.random(in: 1000...9999) },
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool, blockedByNameError: Bool, packChanged: Bool, clientError: Bool, staleIgnored: Bool) {
        lastSubmitVerifiedOwnReceipt555 = false
        if isPackVersionRejected545(packVersion: packVersion, dayPT: dayPT) {
            lastSubmitWasPackChanged = true
            lastSubmitWasNameRefusal = false
            submissionError = Self.dailyPackChangedMessage
            return (incomingGroupCode ?? "", "", false, false, true, true, false)
        }
        let validIncoming = incomingGroupCode.flatMap {
            DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil
        }
        let code = validIncoming ?? store.ensureKeptGroupCode(generator: codeGenerator)

        if store.hasSubmitted(groupCode: code, dayPT: dayPT, packVersion: packVersion) {
            if persistKeptCodeBeforeSubmit, let validIncoming {
                store.saveKeptGroupCode(validIncoming)
            }
            let existingNickname = store.submittedNickname(groupCode: code, dayPT: dayPT)
                ?? store.effectiveBoardName(generator: playerNumberGenerator)
            if case .idle = state {
                await load(groupCode: code, day: dayPT)
            } else if case .loaded(let loaded) = state, loaded.groupCode != code || loaded.day != dayPT {
                await load(groupCode: code, day: dayPT)
            }
            return (code, existingNickname, true, false, false, false, false)
        }

        let usingGeneratedDefault = (store.boardName == nil)
        var nickname = store.effectiveBoardName(generator: playerNumberGenerator)

        var submitResult = await submitWithBoard15642(
            groupCode: code,
            submission: DailyGameGroupEntrySubmission12619(
                day: dayPT,
                nickname: nickname,
                answers: answers,
                stepTimes: stepTimes,
                packVersion: packVersion
            ),
            targetStore: store
        )
        if case .staleIgnored = submitResult {
            return (code, store.boardName ?? "", false, false, false, false, true)
        }
        if case .failed(let packChanged, let nameRefusal, _) = submitResult,
           nameRefusal && !packChanged && usingGeneratedDefault {
            nickname = store.regenerateDefaultPlayerName(
                excluding: nickname,
                generator: playerNumberGenerator
            )
            submitResult = await submitWithBoard15642(
                groupCode: code,
                submission: DailyGameGroupEntrySubmission12619(
                    day: dayPT,
                    nickname: nickname,
                    answers: answers,
                    stepTimes: stepTimes,
                    packVersion: packVersion
                ),
                targetStore: store
            )
            if case .staleIgnored = submitResult {
                return (code, store.boardName ?? "", false, false, false, false, true)
            }
        }
        switch submitResult {
        case .loaded(let board):
            if persistKeptCodeBeforeSubmit, let validIncoming {
                store.saveKeptGroupCode(validIncoming)
            }
            let isOwned = Self.isOwnedSubmissionReceipt555(board: board, submittedNickname: nickname)
            lastSubmitVerifiedOwnReceipt555 = isOwned
            if isOwned {
                let submittedEntryId = board.entryId ?? submittedEntryIdInLoadedBoard(groupCode: code, nickname: nickname)
                store.recordSubmitted(
                    groupCode: code,
                    dayPT: dayPT,
                    nickname: nickname,
                    entryId: submittedEntryId,
                    entryKey: board.entryKey,
                    packVersion: board.packVersion ?? packVersion
                )
            }
            return (code, nickname, true, false, false, false, false)
        case .failed(let packChanged, let nameRefusal, let clientError):
            return (code, nickname, false, nameRefusal, packChanged, clientError, false)
        case .staleIgnored:
            return (code, store.boardName ?? "", false, false, false, false, true)
        }
    }

    /// Saves a name typed in the `#15642` Slice 4 Send ask:
    /// - If today's group score was already auto-submitted with `(entryId, entryKey)`, patches it via `PATCH /api/guess/groups/{code}/entries/{entry_id}`.
    /// - Otherwise submits cleanly under the chosen name or records locally.
    func commitSendName15642(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        rawName: String,
        store: DailyGameGroupStore12619,
        generator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool, blockedByNameError: Bool) {
        let res = await commitSendName15642Detailed(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            incomingGroupCode: incomingGroupCode,
            rawName: rawName,
            store: store,
            generator: generator,
            packVersion: packVersion
        )
        return (res.groupCode, res.nickname, res.posted, res.blockedByNameError)
    }

    func commitSendName15642Detailed(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        rawName: String,
        store: DailyGameGroupStore12619,
        generator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool, blockedByNameError: Bool, packChanged: Bool, clientError: Bool, staleIgnored: Bool, wasRename: Bool) {
        if isPackVersionRejected545(packVersion: packVersion, dayPT: dayPT) {
            lastSubmitWasPackChanged = true
            lastSubmitWasNameRefusal = false
            submissionError = Self.dailyPackChangedMessage
            return (incomingGroupCode ?? "", "", false, false, true, true, false, false)
        }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(rawName),
              let cleanedName = DailyGameChallengeLink639A.cleanNickname(rawName),
              cleanedName.lowercased() != "you" else {
            lastSubmitWasNameRefusal = true
            submissionError = DailyGameCopy12619.sendNameInvalidError
            return (incomingGroupCode ?? "", "", false, true, false, true, false, false)
        }
        let validIncoming = incomingGroupCode.flatMap {
            DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil
        }
        let code = validIncoming ?? store.ensureKeptGroupCode(generator: generator)

        guard store.hasSubmitted(groupCode: code, dayPT: dayPT, packVersion: packVersion) else {
            let res = await prepareChallengeSendDetailed(
                dayPT: dayPT,
                answers: answers,
                stepTimes: stepTimes,
                incomingGroupCode: code,
                boardName: cleanedName,
                store: store,
                generator: generator,
                packVersion: packVersion
            )
            if res.staleIgnored {
                return (res.groupCode, store.boardName ?? "", false, false, false, false, true, false)
            }
            if res.posted {
                store.markSendNameAskAnswered()
            }
            return (res.groupCode, store.boardName ?? cleanedName, res.posted, res.blockedByNameError, res.packChanged, res.clientError, false, false)
        }

        lastSubmitVerifiedOwnReceipt555 = false

        if store.hasSubmitted(groupCode: code, dayPT: dayPT),
           let entryId = store.submittedEntryId(groupCode: code, dayPT: dayPT),
           let entryKey = store.submittedEntryKey(groupCode: code, dayPT: dayPT) {
            let rename = await performEntryRename(
                groupCode: code,
                dayPT: dayPT,
                entryId: entryId,
                entryKey: entryKey,
                cleanedName: cleanedName,
                store: store,
                packVersion: packVersion
            )
            return (rename.groupCode, rename.nickname, rename.posted, rename.blockedByNameError, rename.packChanged, rename.clientError, rename.staleIgnored, true)
        }

        if store.hasSubmitted(groupCode: code, dayPT: dayPT, packVersion: packVersion) {
            store.saveBoardName(cleanedName)
            store.markSendNameAskAnswered()
            store.recordSubmitted(groupCode: code, dayPT: dayPT, nickname: cleanedName, packVersion: packVersion, preserveRunGeneration: true)
            submissionError = nil
            return (code, cleanedName, true, false, false, false, false, true)
        }

        return (code, cleanedName, false, false, false, false, false, true)
    }

    /// Renames today's existing stand-in entry inline (`You are on this group's board as Player XXXX` -> `Save`, Ruling `858: A`).
    func renameBoardEntry(
        groupCode: String,
        dayPT: String,
        rawName: String,
        store: DailyGameGroupStore12619
    ) async -> (groupCode: String, nickname: String, renamed: Bool, blockedByNameError: Bool) {
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(rawName),
              let cleanedName = DailyGameChallengeLink639A.cleanNickname(rawName),
              cleanedName.lowercased() != "you" else {
            lastSubmitWasNameRefusal = true
            submissionError = DailyGameCopy12619.sendNameInvalidError
            return (groupCode, "", false, true)
        }
        guard let entryId = store.submittedEntryId(groupCode: groupCode, dayPT: dayPT),
              let entryKey = store.submittedEntryKey(groupCode: groupCode, dayPT: dayPT) else {
            submissionError = "Could not update your name right now."
            return (groupCode, cleanedName, false, false)
        }
        let result = await performEntryRename(
            groupCode: groupCode,
            dayPT: dayPT,
            entryId: entryId,
            entryKey: entryKey,
            cleanedName: cleanedName,
            store: store
        )
        return (result.groupCode, result.nickname, result.posted, result.blockedByNameError)
    }

    private func performEntryRename(
        groupCode code: String,
        dayPT: String,
        entryId: Int,
        entryKey: String,
        cleanedName: String,
        store: DailyGameGroupStore12619,
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool, blockedByNameError: Bool, packChanged: Bool, clientError: Bool, staleIgnored: Bool) {
        submitGeneration += 1
        let currentSubmit = submitGeneration
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
        isSubmitting = true
        submissionError = nil
        defer {
            if currentSubmit == submitGeneration {
                isSubmitting = false
            }
        }
        do {
            let requestAtSubmission = requestNumber
            let board = try await renamer(code, entryId, entryKey, cleanedName)
            let confirmed = confirmedSelfSnapshots[Self.snapshotKey(groupCode: code, day: dayPT)]
                ?? store.confirmedSelfSnapshot(groupCode: code, dayPT: dayPT)
                ?? snapshotStore.confirmedSelfSnapshot(groupCode: code, dayPT: dayPT)
            let expectedPackVersion = packVersion ?? confirmed?.packVersion ?? store.submittedPackVersion(groupCode: code, dayPT: dayPT)
            if Self.isConflictingRenameResponse545(
                board: board,
                entryId: entryId,
                expectedPackVersion: expectedPackVersion,
                confirmed: confirmed
            ) {
                recordRejectedPackVersion545(packVersion: expectedPackVersion, dayPT: dayPT)
                if let confirmedVersion = confirmed?.packVersion {
                    recordRejectedPackVersion545(packVersion: confirmedVersion, dayPT: dayPT)
                }
                guard currentSubmit == submitGeneration else {
                    return (code, cleanedName, false, false, true, true, true)
                }
                lastSubmitWasPackChanged = true
                lastSubmitWasNameRefusal = false
                submissionError = Self.dailyPackChangedMessage
                return (code, cleanedName, false, false, true, true, false)
            }
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false, false, false, true)
            }
            if requestAtSubmission == requestNumber ||
                (requestedBoard?.group == board.groupCode && requestedBoard?.day == board.day) {
                requestNumber += 1
                requestedBoard = (board.groupCode, board.day)
                state = .loaded(board)
                isRefreshing = false
                lastRefreshedAt = nowProvider()
                refreshError = nil
            }
            let updatedNick = DailyGameChallengeLink639A.cleanNickname(
                board.entries.first(where: { $0.entryId == entryId })?.nickname
            ) ?? cleanedName
            recordConfirmedSelfSnapshot(board: board, entryId: entryId, nickname: updatedNick, targetStore: store)
            store.saveBoardName(updatedNick)
            store.markSendNameAskAnswered()
            store.recordSubmitted(
                groupCode: code,
                dayPT: dayPT,
                nickname: updatedNick,
                entryId: entryId,
                entryKey: entryKey,
                packVersion: board.packVersion,
                preserveRunGeneration: true
            )
            return (code, updatedNick, true, false, false, false, false)
        } catch let APIError.httpError(statusCode, body) {
            let isPackChanged = Self.isDailyPackChangedResponse(statusCode: statusCode, body: body)
            if isPackChanged {
                recordRejectedPackVersion545(packVersion: packVersion, dayPT: dayPT)
                if let storedVersion = store.submittedPackVersion(groupCode: code, dayPT: dayPT) {
                    recordRejectedPackVersion545(packVersion: storedVersion, dayPT: dayPT)
                }
            }
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false, false, false, true)
            }
            let isNameRefusal = !isPackChanged && Self.isNicknameRefusalResponse(statusCode: statusCode, body: body)
            lastSubmitWasPackChanged = isPackChanged
            lastSubmitWasNameRefusal = isNameRefusal
            submissionError = Self.readerSafeSubmitError(
                statusCode: statusCode,
                body: body,
                fallback: "Could not update your name right now."
            )
            return (code, cleanedName, false, isNameRefusal, isPackChanged, (400..<500).contains(statusCode), false)
        } catch {
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false, false, false, true)
            }
            lastSubmitWasPackChanged = false
            submissionError = "Could not update your name right now."
            return (code, cleanedName, false, false, false, false, false)
        }
    }

    private func submittedEntryIdInLoadedBoard(groupCode: String, nickname: String) -> Int? {
        guard case .loaded(let board) = state, board.groupCode == groupCode else { return nil }
        return board.entries.first {
            $0.nickname.caseInsensitiveCompare(nickname) == .orderedSame
        }?.entryId
    }

    func clearSubmissionError() {
        submitGeneration += 1
        boardRefreshGeneration += 1
        isSubmitting = false
        submissionError = nil
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
    }

    func clearRejectedPackVersions545() {
        rejectedPackVersions545.removeAll()
        rejectedUnversionedDays545.removeAll()
    }

    func clearSubmissionErrorIfMatching(errorGeneration expectedGeneration: Int) {
        guard submissionErrorGeneration == expectedGeneration else { return }
        submissionError = nil
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
    }

    func recordRecoveredPost() {
        recoveryGeneration += 1
    }

    func invalidatePendingSubmissions() {
        submitGeneration += 1
        boardRefreshGeneration += 1
        isSubmitting = false
        submissionError = nil
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
        rejectedPackVersions545.removeAll()
        rejectedUnversionedDays545.removeAll()
        for snapshot in confirmedSelfSnapshots.values {
            snapshotStore.clearConfirmedSelfSnapshot(groupCode: snapshot.groupCode, dayPT: snapshot.day)
        }
        confirmedSelfSnapshots.removeAll()
    }

    static func isConflictingRenameResponse545(
        board: DailyGameGroupBoardResponse12619,
        entryId: Int,
        expectedPackVersion: String?,
        confirmed: ConfirmedSelfBoardSnapshot545?
    ) -> Bool {
        if !responseMatchesSubmittedPackVersion(submitted: expectedPackVersion, returned: board.packVersion) {
            return true
        }
        guard let confirmed else { return false }
        if !responseMatchesSubmittedPackVersion(submitted: confirmed.packVersion, returned: board.packVersion) {
            return true
        }
        guard let matched = board.entries.first(where: { $0.entryId == entryId }) else {
            return false
        }
        if matched.points != confirmed.points {
            return true
        }
        if !confirmed.stepPoints.isEmpty && matched.stepPoints != confirmed.stepPoints {
            return true
        }
        return false
    }

    func recordConfirmedSelfSnapshot(
        board: DailyGameGroupBoardResponse12619,
        entryId: Int?,
        nickname: String,
        targetStore: DailyGameGroupStore12619? = nil
    ) {
        let matched = board.entries.first { entry in
            if let entryId {
                return entry.entryId == entryId
            }
            return entry.nickname.caseInsensitiveCompare(nickname) == .orderedSame
        }
        guard let matched else { return }
        let key = Self.snapshotKey(groupCode: board.groupCode, day: board.day)
        let resolvedStore = targetStore ?? snapshotStore
        if let existing = confirmedSelfSnapshots[key] ?? resolvedStore.confirmedSelfSnapshot(groupCode: board.groupCode, dayPT: board.day),
           existing.entryId == matched.entryId {
            if !Self.responseMatchesSubmittedPackVersion(submitted: existing.packVersion, returned: board.packVersion) {
                return
            }
            if existing.points != matched.points {
                return
            }
            if !existing.stepPoints.isEmpty && matched.stepPoints != existing.stepPoints {
                return
            }
        }
        let snapshot = ConfirmedSelfBoardSnapshot545(
            groupCode: board.groupCode,
            day: board.day,
            packVersion: board.packVersion,
            entryId: matched.entryId,
            nickname: matched.nickname,
            points: matched.points,
            stepPoints: matched.stepPoints
        )
        confirmedSelfSnapshots[key] = snapshot
        resolvedStore.saveConfirmedSelfSnapshot(snapshot)
        if case .loaded(let existing) = state,
           existing.groupCode == board.groupCode,
           existing.day == board.day,
           Self.isConflictingLaterBoardRead545(incoming: existing, confirmed: snapshot) {
            requestNumber += 1
            requestedBoard = (board.groupCode, board.day)
            state = .loaded(board)
            isRefreshing = false
            lastRefreshedAt = nowProvider()
            refreshError = nil
        }
    }

    /// Detects a later group board read that conflicts with the player's already-confirmed self row
    /// (either mismatched explicit `pack_version`, changed total points, or changed step breakdown
    /// even at an equal total).
    static func isConflictingLaterBoardRead545(
        incoming: DailyGameGroupBoardResponse12619,
        confirmed: ConfirmedSelfBoardSnapshot545?
    ) -> Bool {
        guard let confirmed,
              incoming.groupCode == confirmed.groupCode,
              incoming.day == confirmed.day else {
            return false
        }
        if let cv = confirmed.packVersion, let iv = incoming.packVersion, cv != iv {
            return true
        }
        guard let matched = incoming.entries.first(where: { entry in
            if let cid = confirmed.entryId {
                return entry.entryId == cid
            }
            return entry.nickname.caseInsensitiveCompare(confirmed.nickname) == .orderedSame
        }) else {
            return false
        }
        if matched.points != confirmed.points {
            return true
        }
        if !confirmed.stepPoints.isEmpty,
           !matched.stepPoints.isEmpty,
           matched.stepPoints != confirmed.stepPoints {
            return true
        }
        return false
    }

    /// Checks that a board response carrying `pack_version` agrees with the submitted `pack_version`.
    static func responseMatchesSubmittedPackVersion(submitted: String?, returned: String?) -> Bool {
        guard let submitted, let returned else { return true }
        return submitted == returned
    }

    /// Recognizes a `409 daily_pack_changed` response with either top-level `{"reason": ...}`
    /// or nested `{"detail": {"reason": ...}}`.
    static func isDailyPackChangedResponse(statusCode: Int, body: String?) -> Bool {
        guard statusCode == 409,
              let data = body?.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return false
        }
        return jsonReason(from: json) == "daily_pack_changed"
    }

    private static func jsonReason(from json: [String: Any]) -> String? {
        if let reason = json["reason"] as? String {
            return reason
        }
        if let detail = json["detail"] as? [String: Any],
           let reason = detail["reason"] as? String {
            return reason
        }
        return nil
    }

    private static func isNicknameRefusalResponse(statusCode: Int, body: String?) -> Bool {
        if isDailyPackChangedResponse(statusCode: statusCode, body: body) {
            return false
        }
        guard statusCode == 409 || statusCode == 422,
              let data = body?.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return statusCode == 409
        }
        let reason = jsonReason(from: json)
        return statusCode == 409 || reason == "nickname_refused"
    }

    /// Preserves only clean server validation messages (`409` duplicate name / `422` nickname refusal);
    /// `409 daily_pack_changed` maps to `dailyPackChangedMessage`; all other server/network failures
    /// fall back to a plain reader-safe line (`api.ts:readerSafeBoardError`).
    static func readerSafeSubmitError(
        statusCode: Int,
        body: String?,
        fallback: String = "Could not add your score right now."
    ) -> String {
        if isDailyPackChangedResponse(statusCode: statusCode, body: body) {
            return dailyPackChangedMessage
        }
        guard isNicknameRefusalResponse(statusCode: statusCode, body: body),
              let data = body?.data(using: .utf8),
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let detail = json["detail"] as? String,
              !detail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return fallback
        }
        return detail
    }
}
