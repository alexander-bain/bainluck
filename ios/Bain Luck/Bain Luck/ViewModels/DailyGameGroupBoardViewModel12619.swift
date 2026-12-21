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
    @Published private(set) var submissionError: String?
    @Published private(set) var lastSubmitWasNameRefusal: Bool = false
    @Published private(set) var lastSubmitWasPackChanged: Bool = false
    private var lastSubmitHTTPStatusCode: Int?
    private var submitGeneration: Int = 0

    typealias EntryRenamer = @Sendable (String, Int, String, String) async throws -> DailyGameGroupBoardResponse12619

    private var requestNumber = 0
    private var requestedBoard: (group: String, day: String)?
    private(set) var boardRefreshGeneration: Int = 0
    private let loader: @Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619
    private let submitter: @Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619
    private let renamer: EntryRenamer
    private let nowProvider: @Sendable () -> Date

    init(
        loader: (@Sendable (String, String?) async throws -> DailyGameGroupBoardResponse12619)? = nil,
        submitter: (@Sendable (String, DailyGameGroupEntrySubmission12619) async throws -> DailyGameGroupBoardResponse12619)? = nil,
        renamer: EntryRenamer? = nil,
        nowProvider: @escaping @Sendable () -> Date = { Date() }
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
            let board = try await loader(groupCode, requestedDay)
            guard currentRequest == requestNumber else { return }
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
        case failed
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
        submission: DailyGameGroupEntrySubmission12619
    ) async -> SubmitResult15642 {
        submitGeneration += 1
        let currentSubmit = submitGeneration
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
        lastSubmitHTTPStatusCode = nil
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            submissionError = "That group link looks invalid."
            return .failed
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
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            guard Self.responseMatchesSubmittedPackVersion(
                submitted: submission.packVersion,
                returned: board.packVersion
            ) else {
                lastSubmitWasPackChanged = true
                lastSubmitWasNameRefusal = false
                submissionError = Self.dailyPackChangedMessage
                return .failed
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
            return .loaded(board)
        } catch let APIError.httpError(code, body) {
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            lastSubmitHTTPStatusCode = code
            let isPackChanged = Self.isDailyPackChangedResponse(statusCode: code, body: body)
            lastSubmitWasPackChanged = isPackChanged
            lastSubmitWasNameRefusal = !isPackChanged && Self.isNicknameRefusalResponse(statusCode: code, body: body)
            submissionError = Self.readerSafeSubmitError(statusCode: code, body: body)
            return .failed
        } catch {
            guard currentSubmit == submitGeneration else { return .staleIgnored }
            lastSubmitHTTPStatusCode = nil
            lastSubmitWasPackChanged = false
            submissionError = "Could not add your score right now."
            return .failed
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
        let res = await prepareChallengeSendInternal(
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

    private func prepareChallengeSendInternal(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        incomingGroupCode: String?,
        boardName: String,
        store: DailyGameGroupStore12619,
        generator: () -> String,
        packVersion: String?
    ) async -> (groupCode: String, posted: Bool, blockedByNameError: Bool, staleIgnored: Bool) {
        if let incomingGroupCode, DailyGameGroupBoardLogic12619.isValidGroupCode(incomingGroupCode) {
            store.saveKeptGroupCode(incomingGroupCode)
        }
        let code = (incomingGroupCode.flatMap { DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil })
            ?? store.ensureKeptGroupCode(generator: generator)
        let result = await addScoreToBoardInternal(
            dayPT: dayPT,
            answers: answers,
            stepTimes: stepTimes,
            groupCode: code,
            boardName: boardName,
            store: store,
            packVersion: packVersion
        )
        return (code, result.posted, result.blockedByNameError, result.staleIgnored)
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
        let res = await addScoreToBoardInternal(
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

    private func addScoreToBoardInternal(
        dayPT: String,
        answers: [Int],
        stepTimes: [Int],
        groupCode: String,
        boardName: String,
        store: DailyGameGroupStore12619,
        packVersion: String?
    ) async -> (posted: Bool, blockedByNameError: Bool, staleIgnored: Bool) {
        guard DailyGameGroupBoardLogic12619.isValidGroupCode(groupCode) else {
            submissionError = "That group link looks invalid."
            return (false, false, false)
        }
        let trimmedName = boardName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else {
            lastSubmitWasNameRefusal = true
            submissionError = "Please enter a name for the board."
            return (false, true, false)
        }
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(boardName),
              let cleanedName = DailyGameChallengeLink639A.cleanNickname(boardName),
              cleanedName.lowercased() != "you" else {
            lastSubmitWasNameRefusal = true
            submissionError = DailyGameCopy12619.sendNameInvalidError
            return (false, true, false)
        }
        store.saveKeptGroupCode(groupCode)
        if store.hasSubmitted(groupCode: groupCode, dayPT: dayPT) {
            store.saveBoardName(cleanedName)
            store.recordSubmitted(groupCode: groupCode, dayPT: dayPT, nickname: cleanedName)
            submissionError = nil
            return (true, false, false)
        }
        let submitResult = await submitWithBoard15642(
            groupCode: groupCode,
            submission: DailyGameGroupEntrySubmission12619(
                day: dayPT,
                nickname: cleanedName,
                answers: answers,
                stepTimes: stepTimes,
                packVersion: packVersion
            )
        )
        switch submitResult {
        case .staleIgnored:
            return (false, false, true)
        case .loaded(let board):
            store.saveBoardName(cleanedName)
            let submittedEntryId = board.entryId ?? submittedEntryIdInLoadedBoard(groupCode: groupCode, nickname: cleanedName)
            store.recordSubmitted(
                groupCode: groupCode,
                dayPT: dayPT,
                nickname: cleanedName,
                entryId: submittedEntryId,
                entryKey: board.entryKey
            )
            return (true, false, false)
        case .failed:
            let rejectedByClientError = lastSubmitHTTPStatusCode.map { (400..<500).contains($0) } ?? false
            if !lastSubmitWasNameRefusal && !lastSubmitWasPackChanged && !rejectedByClientError {
                store.saveBoardName(cleanedName)
            }
            return (false, lastSubmitWasNameRefusal, false)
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
        codeGenerator: () -> String = DailyGameGroupBoardLogic12619.generateGroupCode,
        playerNumberGenerator: () -> Int = { Int.random(in: 1000...9999) },
        packVersion: String? = nil
    ) async -> (groupCode: String, nickname: String, posted: Bool) {
        if let incomingGroupCode, DailyGameGroupBoardLogic12619.isValidGroupCode(incomingGroupCode) {
            store.saveKeptGroupCode(incomingGroupCode)
        }
        let code = (incomingGroupCode.flatMap { DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil })
            ?? store.ensureKeptGroupCode(generator: codeGenerator)

        if store.hasSubmitted(groupCode: code, dayPT: dayPT) {
            let existingNickname = store.submittedNickname(groupCode: code, dayPT: dayPT)
                ?? store.effectiveBoardName(generator: playerNumberGenerator)
            if case .idle = state {
                await load(groupCode: code, day: dayPT)
            } else if case .loaded(let loaded) = state, loaded.groupCode != code || loaded.day != dayPT {
                await load(groupCode: code, day: dayPT)
            }
            return (code, existingNickname, true)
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
            )
        )
        if case .staleIgnored = submitResult {
            return (code, store.boardName ?? "", false)
        }
        if case .failed = submitResult,
           lastSubmitWasNameRefusal && !lastSubmitWasPackChanged && usingGeneratedDefault {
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
                )
            )
            if case .staleIgnored = submitResult {
                return (code, store.boardName ?? "", false)
            }
        }
        if case .loaded(let board) = submitResult {
            let submittedEntryId = board.entryId ?? submittedEntryIdInLoadedBoard(groupCode: code, nickname: nickname)
            store.recordSubmitted(
                groupCode: code,
                dayPT: dayPT,
                nickname: nickname,
                entryId: submittedEntryId,
                entryKey: board.entryKey
            )
            return (code, nickname, true)
        }
        return (code, nickname, false)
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
        guard DailyGameChallengeLink639A.isAllowedNicknameChars(rawName),
              let cleanedName = DailyGameChallengeLink639A.cleanNickname(rawName),
              cleanedName.lowercased() != "you" else {
            lastSubmitWasNameRefusal = true
            submissionError = DailyGameCopy12619.sendNameInvalidError
            return (incomingGroupCode ?? "", "", false, true)
        }
        if let incomingGroupCode, DailyGameGroupBoardLogic12619.isValidGroupCode(incomingGroupCode) {
            store.saveKeptGroupCode(incomingGroupCode)
        }
        let code = (incomingGroupCode.flatMap { DailyGameGroupBoardLogic12619.isValidGroupCode($0) ? $0 : nil })
            ?? store.ensureKeptGroupCode(generator: generator)

        guard store.hasSubmitted(groupCode: code, dayPT: dayPT) else {
            let res = await prepareChallengeSendInternal(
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
                return (res.groupCode, store.boardName ?? "", false, false)
            }
            if !res.blockedByNameError && !lastSubmitWasPackChanged {
                store.markSendNameAskAnswered()
            }
            return (res.groupCode, store.boardName ?? cleanedName, res.posted, res.blockedByNameError)
        }

        if store.hasSubmitted(groupCode: code, dayPT: dayPT),
           let entryId = store.submittedEntryId(groupCode: code, dayPT: dayPT),
           let entryKey = store.submittedEntryKey(groupCode: code, dayPT: dayPT) {
            return await performEntryRename(
                groupCode: code,
                dayPT: dayPT,
                entryId: entryId,
                entryKey: entryKey,
                cleanedName: cleanedName,
                store: store
            )
        }

        if store.hasSubmitted(groupCode: code, dayPT: dayPT) {
            store.saveBoardName(cleanedName)
            store.markSendNameAskAnswered()
            store.recordSubmitted(groupCode: code, dayPT: dayPT, nickname: cleanedName)
            submissionError = nil
            return (code, cleanedName, true, false)
        }

        return (code, cleanedName, false, false)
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
        store: DailyGameGroupStore12619
    ) async -> (groupCode: String, nickname: String, posted: Bool, blockedByNameError: Bool) {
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
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false)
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
            store.saveBoardName(updatedNick)
            store.markSendNameAskAnswered()
            store.recordSubmitted(
                groupCode: code,
                dayPT: dayPT,
                nickname: updatedNick,
                entryId: entryId,
                entryKey: entryKey
            )
            return (code, updatedNick, true, false)
        } catch let APIError.httpError(statusCode, body) {
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false)
            }
            let isPackChanged = Self.isDailyPackChangedResponse(statusCode: statusCode, body: body)
            lastSubmitWasPackChanged = isPackChanged
            lastSubmitWasNameRefusal = !isPackChanged && Self.isNicknameRefusalResponse(statusCode: statusCode, body: body)
            submissionError = Self.readerSafeSubmitError(
                statusCode: statusCode,
                body: body,
                fallback: "Could not update your name right now."
            )
            return (code, cleanedName, false, lastSubmitWasNameRefusal)
        } catch {
            guard currentSubmit == submitGeneration else {
                return (code, cleanedName, false, false)
            }
            lastSubmitWasPackChanged = false
            submissionError = "Could not update your name right now."
            return (code, cleanedName, false, false)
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

    func invalidatePendingSubmissions() {
        submitGeneration += 1
        boardRefreshGeneration += 1
        isSubmitting = false
        submissionError = nil
        lastSubmitWasNameRefusal = false
        lastSubmitWasPackChanged = false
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
