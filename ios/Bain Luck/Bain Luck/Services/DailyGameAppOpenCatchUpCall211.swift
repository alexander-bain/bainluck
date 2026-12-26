import Foundation

/// Runs Call 211's app-open catch-up once per updated build open: if the current device already
/// holds a locally finished Daily game for today PT that has not yet been posted to a group/day
/// board, fetches today's pack once and submits it via `DailyGameBoardAutoSenderCall211`.
/// When there is no saved game for today or it was already submitted, makes zero network requests.
@MainActor
enum DailyGameAppOpenCatchUpCall211 {
    typealias PackLoader = @Sendable (_ dayPT: String) async throws -> DailyGameEdition12619

    @discardableResult
    static func runIfNeeded(
        dayPT: String? = nil,
        store: DailyGameGroupStore12619 = .shared,
        tracker: DailyGameReturnPing12619 = .shared,
        sender: DailyGameBoardAutoSenderCall211? = nil,
        isSignedIn: Bool = false,
        accountUserID: String? = nil,
        signedInDisplayName: String? = nil,
        isAuthPending: Bool = false,
        packLoader: @escaping PackLoader = { targetDay in
            try await APIClient.shared.fetchDailyGameToday12619(day: targetDay)
        }
    ) async -> DailyGameBoardSendOutcomeCall211 {
        let targetDay = dayPT ?? DailyGameBadge625A.pacificDayString()
        guard let saved = tracker.loadLocalCompletion(for: targetDay),
              !saved.answers.isEmpty else {
            return .skippedNoSavedGame
        }
        let timedOutSet = Set(saved.timedOutIndices)
        for index in saved.answers.indices {
            if saved.answers[index] == nil && !timedOutSet.contains(index) {
                return .skippedIncomplete
            }
        }
        if let keptCode = store.keptGroupCode,
           store.hasSubmitted(groupCode: keptCode, dayPT: targetDay, packVersion: saved.packVersion) {
            let existingNickname = store.submittedNickname(groupCode: keptCode, dayPT: targetDay)
                ?? store.effectiveBoardName()
            return .alreadySent(groupCode: keptCode, nickname: existingNickname)
        }
        if let submittedCode = store.submittedGroupCodes(dayPT: targetDay).last(where: {
            store.hasSubmitted(groupCode: $0, dayPT: targetDay, packVersion: saved.packVersion)
        }) {
            let existingNickname = store.submittedNickname(groupCode: submittedCode, dayPT: targetDay)
                ?? store.effectiveBoardName()
            return .alreadySent(groupCode: submittedCode, nickname: existingNickname)
        }
        if isAuthPending && saved.accountUserID != nil && !store.hasExplicitBoardName {
            return .staleIgnored
        }

        let edition: DailyGameEdition12619
        do {
            edition = try await packLoader(targetDay)
        } catch {
            return .failed("Could not load today's Daily pack.")
        }

        let inferredSignedInName: String? = {
            guard isSignedIn,
                  !store.hasExplicitBoardName,
                  let activeID = accountUserID?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !activeID.isEmpty,
                  saved.accountUserID == activeID else {
                return nil
            }
            let candidate = store.prefilledChangeName(signedInGivenName: signedInDisplayName)
            return candidate.isEmpty ? nil : candidate
        }()

        let resolvedSender = sender ?? DailyGameBoardAutoSenderCall211(store: store, tracker: tracker)
        return await resolvedSender.catchUpTodayIfNeeded(
            pack: edition.pack,
            dayPT: edition.day ?? edition.pack.id,
            preferredNickname: inferredSignedInName,
            persistPreferredNickname: false,
            expectedPackVersion: edition.packVersion
        )
    }
}
