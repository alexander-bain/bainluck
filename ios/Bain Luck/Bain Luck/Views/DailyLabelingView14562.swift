import Combine
import SwiftUI

@MainActor
final class DailyLabelingViewModel14562: ObservableObject {
    @Published var batches: [UnifiedBatchSummaryOption14562] = []
    @Published var selectedBatchId: String?
    @Published var detail: UnifiedBatchDetailResponse14562?
    @Published var remainingItems: [UnifiedLabelItem14562] = []
    @Published var checkScore: CheckScoreSummary14562?
    @Published var dailyStreak: Int = 0
    @Published var flaggedResolvedMessage: String?
    @Published private(set) var flaggedChanges: [LabelObservedChange] = []
    @Published var dailyStatusMessage: String?
    @Published var lastFeedbackLine: String?
    @Published var lastFeedbackCaught: Bool?
    @Published var noteText: String = "" {
        didSet { if noteText != oldValue { readerActed(on: .note) } }
    }
    @Published var fixNoteText: String = "" {
        didSet { if fixNoteText != oldValue { readerActed(on: .fixNote) } }
    }
    @Published var pendingFixChoice: LabelChoiceSpec14562? {
        didSet { if pendingFixChoice != oldValue { readerActed(on: nil) } }
    }
    @Published private(set) var searchText = ""
    @Published private(set) var searchPreview: LabelSearchPreview?
    @Published private(set) var isPreviewing = false
    @Published var showExamples: Bool = false
    @Published var isLoading: Bool = false
    @Published var isSubmitting: Bool = false
    @Published var errorMessage: String?

    @Published private(set) var searchSlot: LabelInboxSlot?
    @Published private(set) var discoverSlot: LabelInboxSlot?
    private let fetchBatchesHandler: (() async throws -> UnifiedBatchListResponse14562)?
    private let fetchSummaryHandler: ((String) async throws -> LabelAssignmentSummary)?
    private let fetchBatchDetailHandler: (String) async throws -> UnifiedBatchDetailResponse14562
    private let submitAnswerHandler: (UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562
    // Both operations must be injected together. A local verdict can never
    // fall through to the normal inbox's answer endpoint, including a skip.
    struct SearchHandlers {
        let preview: (LabelSearchRequest) async throws -> LabelSearchPreview
        let answer: (UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562
        var progress: (() async throws -> LabelReviewProgress)? = nil
    }
    private let searchHandlers: SearchHandlers?
    private let searchSession = DailyLabelingStore14562.shared.sessionGeneration
    private var previewGeneration: UInt64 = 0
    private let pacificDayProvider: () -> String
    private(set) var loadedDayPT: String?
    // The owner's linked read starts before load(). Idle alone doesn't mean empty.
    func hasInboxCounts(searches: OwnerSearchReview?) -> Bool {
        guard loadedDayPT != nil, !isLoading, errorMessage == nil else { return false }
        guard let searches else { return true }
        return searches.batch != nil && !searches.busy && !searches.needsRefresh
    }
    private var selectGeneration: UInt64 = 0
    // Includes acknowledged skips. Keep this event counter monotonic for scrolling.
    @Published private(set) var savedAnswers: UInt64 = 0
    @Published private(set) var answerEarnings: LabelEarningDetail?
    @Published private(set) var sessionSaved = 0
    @Published private(set) var sessionSkipped = 0
    var sessionTally: String {
        sessionSkipped == 0 ? "\(sessionSaved) saved" : "\(sessionSaved) saved · \(sessionSkipped) skipped"
    }
    var localProgress: (() async throws -> LabelReviewProgress)? {
        hasLocalSearch ? searchHandlers?.progress : nil
    }
    private var answerClock = LabelAnswerClock()
    private let uptime: () -> TimeInterval
    private var isActive = false

    static func timesAnswer(phase: ScenePhase, intro: Bool, progress: Bool, searches: Bool, discover: Bool) -> Bool {
        phase == .active && !intro && !progress && !searches && !discover
    }

    var isInbox: Bool { detail?.batchId.hasPrefix("label-cu-") == true }

    private var offeredChoices: [LabelChoiceSpec14562] {
        if let detail, let item = currentItem { return detail.effectiveChoices(for: item) }
        return detail?.choices ?? []
    }

    var legacyTextTask: Bool { isInbox && offeredChoices.contains { $0.value == "typed" } }
    var isSearchTask: Bool { isInbox && offeredChoices.contains { $0.value == "preview" } }
    var isLocalInbox: Bool { searchHandlers != nil }
    var hasLocalSearch: Bool { isLocalInbox && searchSession == DailyLabelingStore14562.shared.sessionGeneration }

    static let ratingKeys = ["great", "good", "meh", "bad"]
    static let playedReasons = [
        LabelChoiceSpec14562(value: "unknown_subject", label: "I didn’t know the subject", hint: ""),
        .init(value: "too_hard", label: "Too hard", hint: ""),
        .init(value: "too_obvious", label: "Too obvious", hint: ""),
        .init(value: "confusing", label: "Confusing wording", hint: ""),
        .init(value: "not_interesting", label: "I didn’t care", hint: "")
    ]
    @Published private(set) var pendingRating: LabelChoiceSpec14562?

    // MARK: - Back (#16314)

    /// One answer as it was sent, with what was typed and tapped beside it.
    nonisolated struct SentAnswer: Equatable, Sendable {
        let answer: String
        let note: String
        let fixNote: String
        /// The preset Fix reason that went with it, such as "[name]".
        let reasonTag: String?
        /// The note exactly as the server got it.
        let sentNote: String?

        var isFix: Bool { answer.lowercased() == "fix" }

        /// The server keeps an answer and its note. Two that match in both are one to it.
        func isSameOnServer(as other: SentAnswer) -> Bool {
            answer == other.answer && sentNote == other.sentNote
        }
    }

    /// A card answered in this sitting, and what the server holds for it.
    nonisolated struct AnsweredCard: Equatable, Sendable, Identifiable {
        enum Saved: Equatable, Sendable {
            /// The server said it holds this answer.
            case known(SentAnswer)
            /// A change went out and no reply came back. The server holds one of these, newest first.
            case unsure([SentAnswer])
        }

        let batchId: String
        let item: UnifiedLabelItem14562
        let saved: Saved

        /// The set and the card. Two states of one card have the same id.
        var id: String { "\(batchId)/\(item.itemKey)" }

        /// The choice to mark Current. Nil while nobody knows which answer was kept.
        var answer: String? {
            if case .known(let sent) = saved { return sent.answer }
            return nil
        }

        /// The answers the server may hold, the newest one first.
        var sent: [SentAnswer] {
            switch saved {
            case .known(let one): return [one]
            case .unsure(let several): return several
            }
        }

        var newest: SentAnswer? { sent.first }

        /// The same card with a change on its way. Until the server answers, it may hold either.
        func sending(_ change: SentAnswer) -> AnsweredCard {
            let earlier: [SentAnswer]
            switch saved {
            case .known(let sent):
                if sent.isSameOnServer(as: change) { return with(.known(change)) }
                earlier = [sent]
            case .unsure(let sent):
                earlier = sent.filter { !$0.isSameOnServer(as: change) }
            }
            return with(.unsure([change] + earlier))
        }

        /// The same card once more is known about it.
        func with(_ saved: Saved) -> AnsweredCard {
            AnsweredCard(batchId: batchId, item: item, saved: saved)
        }
    }

    /// A change to an earlier card that the server does not hold, or may not hold. It names its own
    /// card and opens that one, because Back may lead to a later card by now.
    nonisolated struct UnsavedChange: Equatable, Sendable, Identifiable {
        let card: AnsweredCard
        /// True when the server could not say what it holds.
        let isUnknown: Bool

        var id: String { card.id }

        /// What the reader knows the card by.
        private var cardName: String {
            let words = [card.item.card.title, card.item.card.claimText].compactMap {
                $0?.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            guard let name = words.first(where: { !$0.isEmpty }) else { return "an earlier card" }
            return "“\(name)”"
        }

        var message: String {
            isUnknown
                ? "We can’t tell if your change to \(cardName) was saved."
                : "Your change to \(cardName) was not saved."
        }
    }

    /// What was typed on the open card, and its clock, while an earlier card is reopened.
    private struct OpenCardDraft {
        var note = ""
        var fixNote = ""
        var reasonTag: String? = nil
        var pendingFix: LabelChoiceSpec14562? = nil
        var clock = LabelAnswerClock()
    }

    /// A field of a reopened card that the server's word may still fill.
    private enum ReopenedField {
        case note, fixNote, reason
    }

    /// The server refuses an edit to these sets (`post_unified_label_answer`).
    private static let setsWithoutBack: Set<String> = ["label-fun-choice-v1"]

    @Published private(set) var lastAnswered: AnsweredCard?
    /// The saved card Back reopened, or nil while the open card is on screen.
    @Published private(set) var revising: AnsweredCard?
    /// The preset reason that goes with Save Fix, until the reader picks another or clears it.
    @Published private(set) var fixReasonTag: String?
    /// Changes that were lost, each until it is saved or the reader leaves it.
    @Published private var unsavedChanges: [UnsavedChange] = []
    /// The cards the server is being asked about, by id, each with the number of its newest question.
    @Published private var runningChecks: [String: UInt64] = [:]
    /// The cards nobody could be asked about.
    @Published private var unreadCards: Set<String> = []
    static let savedAnswerUnknown =
        "We can’t tell which answer is saved, so none is marked Current. Tap a choice to save it."
    /// The newest question to the server, so a test can wait for it.
    private(set) var savedCheck: Task<Void, Never>?
    private var lastCheckNumber: UInt64 = 0
    private var openCardDraft = OpenCardDraft()
    /// What the reader has typed, tapped or cleared since the card was reopened.
    private var touchedFields: Set<ReopenedField> = []
    /// True while the app itself writes the fields, so that does not count as the reader's doing.
    private var isFillingFields = false
    /// True once the reader has done something after sending a change.
    private var hasActedSinceSending = false

    /// True while the app asks which answer the server kept for the reopened card.
    var isCheckingSaved: Bool { revising.map { runningChecks[$0.id] != nil } ?? false }

    /// True when that could not be found out. Nothing is marked Current then.
    var savedAnswerUnread: Bool { revising.map { unreadCards.contains($0.id) } ?? false }

    /// The lost changes to say so about. On the card itself the page already shows how it stands.
    var unsavedNotices: [UnsavedChange] { unsavedChanges.filter { $0.id != revising?.id } }

    private func readerActed(on field: ReopenedField?) {
        guard !isFillingFields else { return }
        hasActedSinceSending = true
        if let field { touchedFields.insert(field) }
    }

    var canGoBack: Bool {
        lastAnswered != nil && revising == nil && pendingFixChoice == nil
            && !isSubmitting && !isLoading && selectedBatchId == detail?.batchId
    }

    /// Reopens the last answered card with its saved choice. Nothing is sent until a choice is tapped.
    func goBack() {
        guard canGoBack, let lastAnswered else { return }
        reopen(lastAnswered)
    }

    /// Opens exactly the card a notice names, and no other. In another set it goes to that set first.
    func openUnsaved(_ change: UnsavedChange) async {
        guard !isSubmitting, !isLoading else { return }
        if detail?.batchId != change.card.batchId { try? await selectBatch(change.card.batchId) }
        guard !isSubmitting, detail?.batchId == change.card.batchId, selectedBatchId == detail?.batchId,
              let card = unsavedChanges.first(where: { $0.id == change.id })?.card else { return }
        leaveRevision()
        reopen(card)
    }

    /// The reader leaves the saved answer as the server has it.
    func leaveUnsaved(_ change: UnsavedChange) {
        stopAsking(about: change.card)
        unsavedChanges.removeAll { $0.id == change.id }
    }

    private func reopen(_ card: AnsweredCard) {
        answerClock.setActive(false, at: uptime())
        openCardDraft = OpenCardDraft(
            note: noteText, fixNote: fixNoteText, reasonTag: fixReasonTag,
            pendingFix: pendingFixChoice, clock: answerClock
        )
        revising = card
        pendingFixChoice = nil
        // Until the server has spoken, the Fix fields are those of the newest Fix it may hold. A lost
        // change to another choice must not make a saved reason look as if it was never there.
        let fix = card.sent.first { $0.isFix }
        fillFields(note: card.newest?.note, fixNote: fix?.fixNote, reasonTag: fix?.reasonTag)
        touchedFields = []
        lastFeedbackLine = nil
        lastFeedbackCaught = nil
        errorMessage = nil
        restartClock()
        ask(about: card, after: nil)
    }

    private func fillFields(note: String?, fixNote: String?, reasonTag: String?) {
        isFillingFields = true
        noteText = note ?? ""
        fixNoteText = fixNote ?? ""
        fixReasonTag = reasonTag
        isFillingFields = false
    }

    /// Returns to the open card as it was left. The saved answer stays as the server has it.
    func leaveRevision() {
        guard revising != nil else { return }
        revising = nil
        // A message about the reopened card would read as one about the next card.
        errorMessage = nil
        pendingFixChoice = openCardDraft.pendingFix
        fillFields(note: openCardDraft.note, fixNote: openCardDraft.fixNote, reasonTag: openCardDraft.reasonTag)
        answerClock = openCardDraft.clock
        openCardDraft = OpenCardDraft()
        answerClock.setActive(isActive && currentItem != nil && !isSubmitting, at: uptime())
    }

    private var allowsBack: Bool {
        guard let batchId = detail?.batchId else { return false }
        return !isInbox && !isLocalInbox && !Self.setsWithoutBack.contains(batchId)
    }

    // MARK: - After a lost reply (#16314)

    /// Asks once more about the reopened card.
    func checkSavedAnswer() {
        if let revising { ask(about: revising, after: nil) }
    }

    /// Asks the server which of the sent answers it kept. `change` is the one the reader has just
    /// sent and is waiting on. Until there is an answer, nothing is called Current. Each card has its
    /// own question, so going on to another card never drops one.
    private func ask(about card: AnsweredCard, after change: SentAnswer?) {
        guard case .unsure(let sent) = card.saved else { return }
        lastCheckNumber &+= 1
        let number = lastCheckNumber
        let session = DailyLabelingStore14562.shared.sessionGeneration
        runningChecks[card.id] = number
        unreadCards.remove(card.id)
        savedCheck = Task {
            var kept: SentAnswer?
            for one in sent {
                let reply = await serverKeeps(one, for: card.item, in: card.batchId)
                guard runningChecks[card.id] == number else { return }
                if reply == true { kept = one }
                if reply != false { break }
            }
            runningChecks[card.id] = nil
            guard session == DailyLabelingStore14562.shared.sessionGeneration else { return }
            finishSavedCheck(of: card, kept: kept, after: change)
        }
    }

    private func stopAsking(about card: AnsweredCard) {
        runningChecks[card.id] = nil
        unreadCards.remove(card.id)
    }

    /// No good reply came back for a change. A resave of what was already saved risked nothing, so
    /// the reader goes on. Anything else is asked about first.
    private func replyWasLost(for changing: AnsweredCard, change: SentAnswer) {
        if case .known = changing.saved {
            settle(changing)
            if revising == changing { leaveRevision() }
        } else {
            ask(about: changing, after: change)
        }
    }

    /// Does the server hold exactly this answer? It is sent without `revise`, and then a saved
    /// answer can only match or be refused as "already graded": it is never changed. The set's own
    /// reader (`/label/batch/{id}`) lists cards without their answers, so it cannot say. Nil means
    /// no usable reply.
    private func serverKeeps(_ sent: SentAnswer, for item: UnifiedLabelItem14562, in batchId: String) async -> Bool? {
        let ask = UnifiedLabelAnswerRequest14562(
            batchId: batchId, grader: nil, expert: false, position: item.position,
            itemKey: item.itemKey, answer: sent.answer, note: sent.sentNote
        )
        do {
            let reply = try await submitAnswerHandler(ask)
            let matches = reply.status == "ok" && reply.batchId == batchId && reply.itemKey == item.itemKey
                && reply.position == item.position && reply.answer == sent.answer
            return matches ? true : nil
        } catch APIError.httpError(let code, let body) {
            return code == 409 && body?.contains("already graded") == true ? false : nil
        } catch {
            return nil
        }
    }

    private func finishSavedCheck(of card: AnsweredCard, kept: SentAnswer?, after change: SentAnswer?) {
        guard let kept else {
            unreadCards.insert(card.id)
            noteUnsaved(card, isUnknown: true)
            return
        }
        let settled = card.with(.known(kept))
        let isNewest = kept == card.newest
        // An older answer is only what the server holds right now: a slow change may still arrive.
        // Then the card stays unsure, and opening it again asks again.
        if isNewest { settle(settled) } else { noteUnsaved(card, isUnknown: false) }

        guard revising == card else { return }
        if isNewest, change != nil, !hasActedSinceSending {
            // The change was saved. Only its reply was lost.
            leaveRevision()
            return
        }
        revising = settled
        if !isNewest, change != nil { errorMessage = "Could not save that answer. Try again." }
        takeConfirmed(kept, of: card)
    }

    /// The server has said which answer it holds. A field the reader has not touched takes what is
    /// saved, also while the Fix panel is open. One they changed or cleared keeps what they did.
    private func takeConfirmed(_ kept: SentAnswer, of card: AnsweredCard) {
        // Without a saved Fix, one the reader has sent since and lost stays, to be sent again. And an
        // open panel then keeps what it shows: nothing saved is there to take its place.
        let fix = kept.isFix ? kept : card.sent.prefix(while: { $0 != kept }).first(where: { $0.isFix })
        let panelStays = pendingFixChoice != nil && !kept.isFix
        let keepsFixNote = panelStays || touchedFields.contains(.fixNote)
        let keepsReason = panelStays || touchedFields.contains(.reason)
        fillFields(
            note: touchedFields.contains(.note) ? noteText : kept.note,
            fixNote: keepsFixNote ? fixNoteText : fix?.fixNote,
            reasonTag: keepsReason ? fixReasonTag : fix?.reasonTag
        )
    }

    /// The newest state of a card, wherever the reader can reach it from.
    private func remember(_ card: AnsweredCard) {
        if lastAnswered?.id == card.id { lastAnswered = card }
        if let place = unsavedChanges.firstIndex(where: { $0.id == card.id }) {
            unsavedChanges[place] = UnsavedChange(card: card, isUnknown: unsavedChanges[place].isUnknown)
        }
    }

    /// The server holds the newest answer to this card, so there is nothing left to say about it.
    private func settle(_ card: AnsweredCard) {
        remember(card)
        unsavedChanges.removeAll { $0.id == card.id }
    }

    private func noteUnsaved(_ card: AnsweredCard, isUnknown: Bool) {
        let change = UnsavedChange(card: card, isUnknown: isUnknown)
        if let place = unsavedChanges.firstIndex(where: { $0.id == card.id }) {
            unsavedChanges[place] = change
        } else {
            unsavedChanges.append(change)
        }
    }

    /// Could the server have kept a change although no good reply came back? A refusal says no, and
    /// so does a request that never left the phone. Anything else is unknown.
    static func mayHaveSaved(_ error: Error) -> Bool {
        var cause = error
        if let known = error as? APIError {
            switch known {
            case .invalidURL: return false
            case .httpError(let code, _): return code == 408 || !(400...499).contains(code)
            case .decodingError: return true
            case .networkError(let underlying): cause = underlying
            }
        }
        guard let code = (cause as? URLError)?.code else { return true }
        let neverSent: [URLError.Code] = [
            .notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .dnsLookupFailed,
            .dataNotAllowed, .internationalRoamingOff,
        ]
        return !neverSent.contains(code)
    }

    var isPlayedTask: Bool {
        isInbox && (offeredChoices.contains { Self.ratingKeys.contains($0.value) } ||
            ["Daily", "Rodeo"].contains(currentItem?.card.category ?? ""))
    }

    var availablePlay: Bool {
        guard isPlayedTask, hasLocalSearch,
              let item = currentItem, ["assigned_card", "keep_fix_drop"].contains(item.kind),
              ["Daily", "Rodeo"].contains(item.card.category ?? ""),
              item.choices?.map(\.value) == Self.ratingKeys + ["skip"],
              let day = item.card.dateLine, day.count == 10, day < pacificDayProvider() else { return false }
        let parser = DateFormatter()
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.timeZone = TimeZone(secondsFromGMT: 0)
        parser.dateFormat = "yyyy-MM-dd"
        parser.isLenient = false
        guard let date = parser.date(from: day) else { return false }
        return parser.string(from: date) == day
    }

    func requestReason(_ choice: LabelChoiceSpec14562) {
        guard availablePlay, canSubmit(choice), ["meh", "bad"].contains(choice.value) else { return }
        pendingRating = choice
    }

    func changeRating() {
        if !isSubmitting { pendingRating = nil }
    }

    var activeChoices: [LabelChoiceSpec14562] {
        if currentItem?.hasCardWords == false { return [] }
        if isPlayedTask && !availablePlay { return [] }
        if legacyTextTask { return offeredChoices.filter { $0.value == "skip" } }
        guard isSearchTask else { return offeredChoices }
        let skip = LabelChoiceSpec14562(value: "skip", label: "Skip", hint: "")
        guard let preview = searchPreview else { return [skip] }
        var choices: [LabelChoiceSpec14562] = []
        if preview.firstTitle != nil {
            choices.append(.init(value: "fits", label: "First result fits", hint: ""))
        }
        choices.append(.init(value: "nothing", label: "I expected no results", hint: ""))
        let miss = preview.firstTitle == nil ? "I expected a result" : "I expected another result"
        choices.append(.init(value: "miss", label: miss, hint: ""))
        return choices + [skip]
    }

    private var searchRequest: LabelSearchRequest? {
        guard isSearchTask, hasLocalSearch, let item = currentItem,
              let batchId = detail?.batchId, batchId == selectedBatchId else { return nil }
        let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (2...150).contains(trimmed.unicodeScalars.count) else { return nil }
        return LabelSearchRequest(batchId: batchId, itemKey: item.itemKey, position: item.position, query: trimmed)
    }

    var canEditSearch: Bool {
        hasLocalSearch && isSearchTask && currentItem?.hasCardWords == true && searchPreview == nil && !isPreviewing &&
            !isSubmitting && !isLoading && selectedBatchId == detail?.batchId
    }

    var canPreviewSearch: Bool { canEditSearch && searchRequest != nil }

    func editSearch(_ text: String) {
        guard canEditSearch else { return }
        searchText = text
        errorMessage = nil
    }

    private func clearSearch() {
        pendingRating = nil
        previewGeneration &+= 1
        isPreviewing = false
        searchText = ""
        searchPreview = nil
    }

    func previewSearch() async {
        guard canPreviewSearch, let request = searchRequest, let searchHandlers else { return }
        previewGeneration &+= 1
        let token = previewGeneration
        isPreviewing = true
        errorMessage = nil
        answerClock.setActive(false, at: uptime())
        defer {
            if token == previewGeneration {
                isPreviewing = false
                answerClock.setActive(isActive && currentItem != nil && !isSubmitting, at: uptime())
                if !hasLocalSearch { clearSearch() }
            }
        }
        do {
            let result = try await searchHandlers.preview(request)
            guard !Task.isCancelled, token == previewGeneration, request == searchRequest else { return }
            guard result.matches(request) else { throw URLError(.badServerResponse) }
            searchText = request.query
            searchPreview = result
        } catch {
            guard !Task.isCancelled, token == previewGeneration, request == searchRequest else { return }
            errorMessage = "Could not show this search. Try again or skip."
        }
    }

    func canSubmit(_ choice: LabelChoiceSpec14562) -> Bool {
        guard !isSubmitting, !isLoading, currentItem?.hasCardWords == true,
              selectedBatchId == detail?.batchId else { return false }
        if isInbox || currentItem?.choices?.isEmpty == false {
            guard activeChoices.contains(where: { $0.value == choice.value }) else { return false }
        }
        if isSearchTask {
            guard hasLocalSearch else { return false }
            if choice.value == "skip" { return true }
            guard let request = searchRequest else { return false }
            return searchPreview?.matches(request) == true
        }
        return true
    }

    func setActive(_ active: Bool) {
        isActive = active
        answerClock.setActive(active && currentItem != nil && !isSubmitting && !isPreviewing, at: uptime())
    }

    private func restartClock() {
        answerClock = LabelAnswerClock()
        answerClock.setActive(isActive && currentItem != nil && !isSubmitting, at: uptime())
    }

    init(
        searchHandlers: SearchHandlers? = nil,
        uptime: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime },
        fetchBatchesHandler: (() async throws -> UnifiedBatchListResponse14562)? = nil,
        fetchBatchDetailHandler: @escaping (String) async throws -> UnifiedBatchDetailResponse14562 = { batchId in
            try await APIClient.shared.fetchUnifiedLabelBatch14562(batchId: batchId, grader: nil)
        },
        submitAnswerHandler: @escaping (UnifiedLabelAnswerRequest14562) async throws -> UnifiedLabelAnswerResponse14562 = { body in
            try await APIClient.shared.submitUnifiedLabelAnswer14562(body)
        },
        fetchSummaryHandler: ((String) async throws -> LabelAssignmentSummary)? = nil,
        pacificDayProvider: @escaping () -> String = { DailyGameBadge625A.pacificDayString() }
    ) {
        self.fetchSummaryHandler = fetchSummaryHandler
        self.uptime = uptime
        self.searchHandlers = searchHandlers
        self.fetchBatchesHandler = fetchBatchesHandler
        self.fetchBatchDetailHandler = fetchBatchDetailHandler
        self.submitAnswerHandler = submitAnswerHandler
        self.pacificDayProvider = pacificDayProvider
    }

    init(
        preloadedDetail: UnifiedBatchDetailResponse14562,
        batches: [UnifiedBatchSummaryOption14562] = [],
        pacificDayProvider: @escaping () -> String = { DailyGameBadge625A.pacificDayString() }
    ) {
        self.uptime = { ProcessInfo.processInfo.systemUptime }
        self.searchHandlers = nil
        self.fetchSummaryHandler = nil
        self.fetchBatchesHandler = {
            UnifiedBatchListResponse14562(
                grader: "test",
                allowedCategories: nil,
                dailyStreak: preloadedDetail.dailyStreak,
                flaggedResolvedCount: preloadedDetail.flaggedResolvedCount,
                flaggedResolvedMessage: preloadedDetail.flaggedResolvedMessage,
                dailyStatusMessage: nil,
                batches: batches
            )
        }
        self.fetchBatchDetailHandler = { _ in preloadedDetail }
        self.submitAnswerHandler = { req in
            UnifiedLabelAnswerResponse14562(
                status: "ok",
                batchId: req.batchId,
                surface: preloadedDetail.surface,
                itemKey: req.itemKey,
                position: req.position,
                answer: req.answer,
                grader: "test",
                expert: false,
                checkFeedback: nil,
                checkScore: preloadedDetail.checkScore,
                dailyStreak: preloadedDetail.dailyStreak
            )
        }
        self.pacificDayProvider = pacificDayProvider
        self.batches = batches
        self.selectedBatchId = preloadedDetail.batchId
        self.detail = preloadedDetail
        self.remainingItems = preloadedDetail.items
        self.checkScore = preloadedDetail.checkScore
        self.dailyStreak = preloadedDetail.dailyStreak ?? 0
        self.flaggedResolvedMessage = preloadedDetail.flaggedResolvedMessage
        self.flaggedChanges = (preloadedDetail.flaggedChanges ?? []).filter { $0.line != nil }
        self.loadedDayPT = pacificDayProvider()
    }

    /// The card on screen: the one Back reopened, or the first one still open.
    var currentItem: UnifiedLabelItem14562? {
        revising?.item ?? remainingItems.first
    }

    static let feedbackAnchor = "daily-labeling-feedback-14562"

    var answerScrollTarget: String? {
        // Keep the correction above the next card (or the finish screen) in view.
        if let lastFeedbackLine, !lastFeedbackLine.isEmpty { return Self.feedbackAnchor }
        guard isInbox else { return nil }
        return currentItem?.id ?? "finished"
    }

    var completedCount: Int {
        guard let detail else { return 0 }
        return max(detail.alreadyCompleted, detail.totalItems - remainingItems.count)
    }

    var remainingCount: Int {
        remainingItems.count
    }

    func nextSearchCount(owner: Bool, remaining: Int?) -> Int? {
        guard owner, !isLocalInbox, let remaining, remaining > 0,
              let detail, selectedBatchId == detail.batchId, remainingItems.isEmpty,
              !batches.contains(where: { $0.remainingCount > 0 }) else { return nil }
        return remaining
    }

    func recommendation(owner: Bool, searchesLeft: Int?) -> LabelInboxStart? {
        let linked = owner && !isLocalInbox
        return LabelInboxOrder(batches: batches, searchesLeft: linked ? searchesLeft : nil,
                               searchSlot: linked ? searchSlot : nil, discoverSlot: linked ? discoverSlot : nil).start
    }

    func load(preferredBatchId: String? = nil, searchesLeft: Int? = nil, owner: Bool = false) async {
        guard !isLoading, !isSubmitting else { return }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }

        let session = DailyLabelingStore14562.shared.sessionGeneration
        let initialSelectGeneration = selectGeneration
        do {
            let list: UnifiedBatchListResponse14562
            if let fetchBatchesHandler {
                list = try await fetchBatchesHandler()
            } else {
                list = try await APIClient.shared.fetchUnifiedLabelBatches14562(searchesLeft: searchesLeft)
            }
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration else { return }
            if !isLocalInbox { DailyLabelingStore14562.shared.apply(batchList: list) }
            let available = isLocalInbox ? list.batches.filter { $0.batchId.hasPrefix("label-cu-") } : list.batches
            applySlots(list)
            batches = available
            dailyStreak = list.dailyStreak ?? 0
            flaggedResolvedMessage = list.flaggedResolvedMessage
            flaggedChanges = (list.flaggedChanges ?? []).filter { $0.line != nil }
            dailyStatusMessage = list.dailyStatusMessage

            // If the labeler explicitly picked another batch while the batch list was in flight,
            // keep that newer selection instead of overwriting it.
            if selectGeneration != initialSelectGeneration, preferredBatchId == nil {
                return
            }

            let preferred = preferredBatchId.flatMap { id in
                !isLocalInbox || available.contains(where: { $0.batchId == id }) ? id : nil
            }
            let picked = preferred ?? selectedBatchId.flatMap { id in available.contains { $0.batchId == id } ? id : nil }
            let targetId: String?
            if let picked {
                targetId = picked
            } else if let start = recommendation(owner: owner, searchesLeft: searchesLeft) {
                // A linked set opens its own sheet. Do not fetch or time an unrelated card.
                if case .batch(let batch) = start { targetId = batch.batchId } else { targetId = nil }
            } else {
                targetId = DailyLabelingStore14562.nextOpenBatch(from: available)?.batchId
            }

            guard let targetId else {
                leaveRevision()
                lastAnswered = nil
                fixReasonTag = nil
                detail = nil
                selectedBatchId = nil
                noteText = ""
                clearSearch()
                remainingItems = []
                loadedDayPT = pacificDayProvider()
                return
            }

            try await selectBatch(targetId)
        } catch {
            errorMessage = "Could not load today's labeling set."
        }
    }

    private func applySlots(_ list: UnifiedBatchListResponse14562) {
        searchSlot = list.inboxOrder?.first { $0.id == "searches" }
        discoverSlot = isLocalInbox ? nil : list.inboxOrder?.first {
            $0.id == "discover" && !$0.recordOnly && $0.finished != nil && LabelDisplay.hasText($0.title ?? "")
        }
    }

    // Refresh the links after a save or skip without reopening the selected
    // set or discarding a draft note on the card underneath the sheet.
    func refreshSlots(searchesLeft: Int?) async {
        guard !isLocalInbox, !isLoading, !isSubmitting else { return }
        let session = DailyLabelingStore14562.shared.sessionGeneration
        isLoading = true
        defer { isLoading = false }
        do {
            let list: UnifiedBatchListResponse14562
            if let fetchBatchesHandler {
                list = try await fetchBatchesHandler()
            } else {
                list = try await APIClient.shared.fetchUnifiedLabelBatches14562(searchesLeft: searchesLeft)
            }
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration else { return }
            applySlots(list)
            batches = list.batches
        } catch {
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration else { return }
            errorMessage = "Could not refresh your inbox. Pull to try again."
        }
    }

    func reloadIfPacificDayChanged(searchesLeft: Int? = nil, owner: Bool = false) async {
        guard !isLoading, !isSubmitting else { return }
        let todayPT = pacificDayProvider()
        guard loadedDayPT != todayPT else { return }
        selectedBatchId = nil
        await load(preferredBatchId: nil, searchesLeft: searchesLeft, owner: owner)
    }

    func selectBatch(_ batchId: String) async throws {
        if isPreviewing { clearSearch() }
        selectGeneration &+= 1
        let session = DailyLabelingStore14562.shared.sessionGeneration
        let requestToken = selectGeneration
        selectedBatchId = batchId
        lastFeedbackLine = nil
        lastFeedbackCaught = nil
        errorMessage = nil

        let loaded: UnifiedBatchDetailResponse14562
        do {
            loaded = try await fetchBatchDetailHandler(batchId)
        } catch {
            if requestToken == selectGeneration {
                selectedBatchId = detail?.batchId
                errorMessage = "Could not load that set. Try again."
            }
            throw error
        }
        guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration,
              requestToken == selectGeneration, selectedBatchId == batchId else {
            return
        }
        guard loaded.batchId == batchId else {
            selectedBatchId = detail?.batchId
            errorMessage = "Could not verify this set. Pull to refresh."
            return
        }
        leaveRevision()
        if detail?.batchId != loaded.batchId { lastAnswered = nil }
        // Retain an unsaved draft only if a refresh returns the very same prompt.
        let changed = detail?.batchId != loaded.batchId || currentItem != loaded.items.first
        if changed {
            noteText = ""
            fixNoteText = ""
            fixReasonTag = nil
            pendingFixChoice = nil
            clearSearch()
        }
        if detail?.batchId != loaded.batchId || loadedDayPT != pacificDayProvider() {
            sessionSaved = 0
            sessionSkipped = 0
        }
        if let changes = loaded.flaggedChanges { flaggedChanges = changes.filter { $0.line != nil } }
        if let idx = batches.firstIndex(where: { $0.batchId == batchId }) {
            batches[idx].sync(loaded)
        }
        detail = loaded
        remainingItems = loaded.items
        if changed { restartClock() }
        checkScore = loaded.checkScore
        if let streak = loaded.dailyStreak {
            dailyStreak = streak
        }
        if let resolvedMsg = loaded.flaggedResolvedMessage {
            flaggedResolvedMessage = resolvedMsg
        }
        loadedDayPT = pacificDayProvider()
        if !isLocalInbox { DailyLabelingStore14562.shared.syncBatchDetail(loaded) }
        if remainingItems.isEmpty { await refreshCompletion() }
    }

    private func refreshCompletion() async {
        guard isInbox, let detail, let fetchSummaryHandler else { return }
        let selection = selectGeneration
        let session = DailyLabelingStore14562.shared.sessionGeneration
        guard let summary = try? await fetchSummaryHandler(detail.batchId), !Task.isCancelled,
              session == DailyLabelingStore14562.shared.sessionGeneration, selection == selectGeneration,
              selectedBatchId == detail.batchId, remainingItems.isEmpty,
              summary.matches(batch: detail.batchId, completed: detail.totalItems) else { return }
        if let score = summary.checkScore { checkScore = score }
        if let idx = batches.firstIndex(where: { $0.batchId == detail.batchId }) {
            batches[idx].answeredCount = summary.answeredCount
            batches[idx].skippedCount = summary.skippedCount
            batches[idx].checkScore = checkScore
        }
    }

    func triggerChoice(_ choice: LabelChoiceSpec14562) async {
        guard canSubmit(choice) else { return }
        if !isInbox && choice.value.lowercased() == "fix" {
            pendingFixChoice = choice
            return
        }
        await submit(choice: choice)
    }

    func cancelFixPrompt() {
        pendingFixChoice = nil
    }

    /// Save Fix, or a tap on a preset reason. The reason stays with the card until the reader picks
    /// another or clears it, so adding a detail never drops it (#16314).
    func saveFix(_ choice: LabelChoiceSpec14562, reason: FixReasonOption14562? = nil) async {
        guard canSubmit(choice) else { return }
        if let reason {
            fixReasonTag = reason.tag
            readerActed(on: .reason)
        }
        await submit(choice: choice)
    }

    func clearFixReason() {
        guard !isSubmitting else { return }
        fixReasonTag = nil
        readerActed(on: .reason)
    }

    func submit(choice: LabelChoiceSpec14562, playedReason: String? = nil) async {
        guard let detail, let item = currentItem, canSubmit(choice) else { return }
        let session = DailyLabelingStore14562.shared.sessionGeneration
        if let playedReason {
            guard availablePlay, ["meh", "bad"].contains(choice.value),
                  Self.playedReasons.contains(where: { $0.value == playedReason }) else { return }
        }
        let isSearch = isSearchTask
        let revision = revising
        if isSearch && choice.value == "skip" { clearSearch() }
        isSubmitting = true
        answerClock.setActive(false, at: uptime())
        errorMessage = nil
        defer {
            isSubmitting = false
            answerClock.setActive(isActive && currentItem != nil, at: uptime())
        }

        let submittedBatchId = detail.batchId
        let submittedItemKey = item.itemKey
        let outgoingNote: String = {
            if choice.value.lowercased() == "fix" {
                return DailyLabelFixReasons14562.formatFixReasonNote(
                    reasonTag: fixReasonTag,
                    fixText: fixNoteText,
                    optionalText: noteText
                )
            }
            return DailyLabelFixReasons14562.truncateToMaxScalars(
                noteText.trimmingCharacters(in: .whitespacesAndNewlines),
                maxScalars: DailyLabelFixReasons14562.maxNoteLength
            )
        }()
        let sentNote: String? = isInbox || choice.value == "skip" || outgoingNote.isEmpty ? nil : outgoingNote
        let isFix = choice.value.lowercased() == "fix"
        let sent = SentAnswer(
            answer: choice.value,
            note: noteText,
            fixNote: isFix ? fixNoteText : "",
            reasonTag: isFix ? DailyLabelFixReasons14562.tag(in: sentNote) : nil,
            sentNote: sentNote
        )
        let changing = revision?.sending(sent)
        let earlier = lastAnswered
        let earlierNotice = unsavedChanges.first { $0.id == revision?.id }
        if let changing {
            // From here until the server answers, nobody knows which answer it holds.
            stopAsking(about: changing)
            revising = changing
            remember(changing)
            hasActedSinceSending = false
        }
        let req = UnifiedLabelAnswerRequest14562(
            batchId: submittedBatchId,
            grader: nil,
            expert: false,
            position: item.position,
            itemKey: submittedItemKey,
            answer: choice.value,
            note: sentNote,
            elapsedMs: answerClock.milliseconds(at: uptime()),
            previewReceipt: isSearch && choice.value != "skip" ? searchPreview?.receipt : nil,
            playedReason: playedReason,
            revise: revision == nil ? nil : true
        )

        do {
            let res: UnifiedLabelAnswerResponse14562
            if isSearch || isPlayedTask {
                guard let searchHandlers else { return }
                res = try await searchHandlers.answer(req)
            } else {
                res = try await submitAnswerHandler(req)
            }
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration else { return }
            guard res.status == "ok", res.batchId == submittedBatchId, res.itemKey == submittedItemKey,
                  res.position == item.position, res.answer == req.answer else {
                if let changing {
                    replyWasLost(for: changing, change: sent)
                } else {
                    errorMessage = "Could not verify the saved answer. Pull to refresh."
                }
                return
            }
            let answered = AnsweredCard(batchId: submittedBatchId, item: item, saved: .known(sent))
            if changing != nil {
                // A changed answer is the same card: no count, badge or pay moves.
                settle(answered)
                if revising == changing { leaveRevision() }
                if let streak = res.dailyStreak { dailyStreak = streak }
                return
            }
            // Publish before advancing. A write that reaches the limit must warn on the next card.
            if !isLocalInbox {
                answerEarnings = res.earningDetail.flatMap { $0.valid ? $0 : nil }
            }
            savedAnswers &+= 1
            if selectedBatchId == submittedBatchId {
                if isInbox {
                    if choice.value == "skip" { sessionSkipped += 1 } else { sessionSaved += 1 }
                }
                clearSearch()
                // A check card keeps its first answer on the server, so there is nothing to go back to.
                lastAnswered = allowsBack && res.checkFeedback?.isCheck != true ? answered : nil
                remainingItems.removeAll { $0.itemKey == submittedItemKey }
                restartClock()
                noteText = ""
                fixNoteText = ""
                fixReasonTag = nil
                pendingFixChoice = nil
                if let score = res.checkScore {
                    checkScore = score
                }
                if let line = res.checkFeedback?.line, !line.isEmpty {
                    lastFeedbackLine = line
                    lastFeedbackCaught = res.checkFeedback?.caught
                } else {
                    lastFeedbackLine = nil
                    lastFeedbackCaught = nil
                }
            }
            if let streak = res.dailyStreak {
                dailyStreak = streak
            }
            if let idx = batches.firstIndex(where: { $0.batchId == submittedBatchId }) {
                batches[idx].answered(score: res.checkScore, skipped: choice.value == "skip")
            }
            if !isLocalInbox {
                DailyLabelingStore14562.shared.applyAnsweredCard(
                    batchId: submittedBatchId,
                    dailyStreak: res.dailyStreak,
                    score: res.checkScore,
                    skipped: choice.value == "skip"
                )
            }
            if selectedBatchId == submittedBatchId && remainingItems.isEmpty { await refreshCompletion() }
        } catch APIError.httpError(let code, _) where revision != nil && [404, 409, 422].contains(code) {
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration,
                  selectedBatchId == submittedBatchId, currentItem == item else { return }
            // The server has no answer it will change here. Go on with the open card.
            leaveRevision()
            if lastAnswered?.id == revision?.id { lastAnswered = nil }
            unsavedChanges.removeAll { $0.id == revision?.id }
            errorMessage = "That answer can’t be changed."
        } catch APIError.httpError(let code, _) where submittedBatchId.hasPrefix("label-cu-") && [404, 409, 422].contains(code) {
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration,
                  selectedBatchId == submittedBatchId, currentItem == item else { return }
            if req.previewReceipt != nil && [409, 422].contains(code) {
                searchPreview = nil
                errorMessage = "This result expired. Check the search again or skip."
            } else {
                errorMessage = "This set may have changed on another device. Pull to refresh."
            }
        } catch {
            guard !Task.isCancelled, session == DailyLabelingStore14562.shared.sessionGeneration,
                  selectedBatchId == submittedBatchId, currentItem == item else { return }
            if let changing, Self.mayHaveSaved(error) {
                replyWasLost(for: changing, change: sent)
                return
            }
            if let revision {
                // Nothing reached the server, or it said no. It still holds what it held.
                let held = earlier?.id == revision.id ? earlier : earlierNotice?.card
                revising = revision
                remember(held ?? revision)
                noteUnsaved(held ?? revision, isUnknown: earlierNotice?.isUnknown ?? false)
                // The question that was dropped for this change is still open.
                ask(about: revision, after: nil)
            }
            errorMessage = "Could not save that answer. Try again."
        }
    }
}

struct LabelObservedChanges: View {
    let changes: [LabelObservedChange]
    @State var expanded = false

    var body: some View {
        DisclosureGroup("Cards you flagged", isExpanded: $expanded) {
            ForEach(Array(changes.enumerated()), id: \.offset) { _, card in
                if let line = card.line {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(card.title).font(.subheadline.weight(.medium))
                        Text(line).font(.caption).foregroundStyle(DS.textSecondaryReadable)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 6)
                    .accessibilityElement(children: .combine)
                }
            }
        }
        .privacySensitive()
    }
}

struct LabelerDailyReminderPermissionNotice14562: View {
    let onOpenSettings: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(LabelerDailyReminder14562.permissionNotGrantedMessage)
                .font(.caption)
                .foregroundStyle(Color.orange)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("daily-labeling-reminder-denied-14562")

            Button(action: onOpenSettings) {
                Text(LabelerDailyReminder14562.openSettingsButtonTitle)
                    .font(.caption.weight(.semibold))
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .accessibilityIdentifier("daily-labeling-reminder-settings-14562")
        }
        .padding(.horizontal, 4)
    }
}

/// Local per-person, per-set intro dismissal state for Call 371 item 3 (#14562).
/// Stored strictly in local `UserDefaults` (no server field, migration, or user setting).
nonisolated enum DailyLabelingIntroGate371 {
    private static let keyPrefix = "daily_labeling_intro_seen_371_"

    static func storageKey(userId: Int?, batchId: String) -> String {
        let userSegment = userId.map(String.init) ?? "anon"
        return "\(keyPrefix)\(userSegment)_\(batchId)"
    }

    static func hasSeen(userId: Int?, batchId: String, defaults: UserDefaults = .standard) -> Bool {
        defaults.bool(forKey: storageKey(userId: userId, batchId: batchId))
    }

    static func markSeen(userId: Int?, batchId: String, defaults: UserDefaults = .standard) {
        defaults.set(true, forKey: storageKey(userId: userId, batchId: batchId))
    }

    static func shouldShowAutomatically(
        detail: UnifiedBatchDetailResponse14562,
        userId: Int?,
        defaults: UserDefaults = .standard
    ) -> Bool {
        !detail.items.isEmpty
            && detail.alreadyCompleted == 0
            && !hasSeen(userId: userId, batchId: detail.batchId, defaults: defaults)
    }
}

/// In-app Daily Labeling page for listed labelers (`labeler` / `admin` / `owner`, #14562).
struct DailyLabelingView14562: View {
    @EnvironmentObject private var authManager: AuthManager
    private let initialBatchId: String?
    private let testModel: DailyLabelingViewModel14562?
    private let permissionDenied: Bool
    private let introDefaults: UserDefaults
    private let initialIntro: Bool?

    init(initialBatchId: String? = nil) {
        self.initialBatchId = initialBatchId
        self.testModel = nil
        self.permissionDenied = false
        self.introDefaults = .standard
        self.initialIntro = nil
    }

    init(
        viewModelForTest: DailyLabelingViewModel14562,
        initialBatchId: String? = nil,
        reminderPermissionNotGrantedForTest: Bool = false,
        introDefaultsForTest: UserDefaults = .standard,
        showIntroForTest: Bool? = nil
    ) {
        self.initialBatchId = initialBatchId
        self.testModel = viewModelForTest
        self.permissionDenied = reminderPermissionNotGrantedForTest
        self.introDefaults = introDefaultsForTest
        self.initialIntro = showIntroForTest
    }

    #if DEBUG
    init(localInbox: LocalLabelSearch) {
        self.initialBatchId = nil
        self.testModel = localInbox.inbox()
        self.permissionDenied = false
        self.introDefaults = .standard
        self.initialIntro = nil
    }
    #endif

    var body: some View {
        // Changing accounts also discards pending sheets, typed text and late responses.
        DailyLabelingSession(
            initialBatchId: initialBatchId,
            testModel: testModel,
            permissionDenied: permissionDenied,
            introDefaults: introDefaults,
            initialIntro: initialIntro
        )
        .id("\(authManager.user?.id ?? -1)-\(authManager.accessLevel ?? "")-\(authManager.isListedLabeler)")
    }

    /// Formats any `YYYY-MM-DD` calendar date inside a Daily Labeling heading as `"Fri Dec 4"`.
    nonisolated static func formattedHeadingTitle(_ rawTitle: String) -> String {
        guard LabelDisplay.hasText(rawTitle) else { return "Assigned reviews" }
        guard let regex = try? NSRegularExpression(pattern: "\\b(\\d{4}-\\d{2}-\\d{2})\\b") else {
            return rawTitle
        }
        let parser = DateFormatter()
        parser.calendar = Calendar(identifier: .gregorian)
        parser.locale = Locale(identifier: "en_US_POSIX")
        parser.timeZone = TimeZone(identifier: "UTC")
        parser.dateFormat = "yyyy-MM-dd"

        let display = DateFormatter()
        display.calendar = Calendar(identifier: .gregorian)
        display.locale = Locale(identifier: "en_US_POSIX")
        display.timeZone = TimeZone(identifier: "UTC")
        display.dateFormat = "EEE MMM d"

        let nsRange = NSRange(rawTitle.startIndex..<rawTitle.endIndex, in: rawTitle)
        let matches = regex.matches(in: rawTitle, range: nsRange)
        guard !matches.isEmpty else { return rawTitle }

        var result = rawTitle
        for match in matches.reversed() {
            guard match.numberOfRanges > 1,
                  let range = Range(match.range(at: 1), in: result) else { continue }
            let iso = String(result[range])
            if let date = parser.date(from: iso) {
                result.replaceSubrange(range, with: display.string(from: date))
            }
        }
        return result
    }

    nonisolated static func choiceColor(for value: String) -> Color {
        switch value.lowercased() {
        case "great":
            return Color(red: 0.04, green: 0.56, blue: 0.50)
        case "keep", "true", "card_a", "shareable", "amazing", "a":
            return .green
        case "fix", "unclear", "tie", "interesting", "fine":
            return .orange
        case "dull":
            return Color(red: 0.44, green: 0.47, blue: 0.54)
        case "drop", "false", "card_b", "neither", "no", "b":
            return .red
        default:
            return Color.accentColor
        }
    }
}

private struct DailyLabelingSession: View {
    @EnvironmentObject private var authManager: AuthManager
    @ObservedObject private var labelingStore = DailyLabelingStore14562.shared
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var vm: DailyLabelingViewModel14562
    @FocusState private var isNoteFieldFocused: Bool
    @FocusState private var isFixNoteFieldFocused: Bool
    @State private var reminderEnabled = false
    @State private var showingProgress = false
    @StateObject private var ownerSearch = OwnerSearchReview()
    @State private var showingSearches = false
    @State private var showingDiscover = false
    @State private var discoverSkips = OwnerDiscoverReview.Skips()
    @State private var showingSearchGuide = false
    @State private var openedSet = 0
    @State private var reminderTime: LabelerDailyReminder14562.ReminderTimeOfDay = .defaultTime
    @State private var reminderPermissionNotGranted = false
    @State private var awaitingReminderSettingsReturn = false
    private let initialBatchId: String?

    private let allowsProgress: Bool
    private let introDefaults: UserDefaults
    @State private var manualIntroOverride: Bool?

    private var showingIntro: Bool {
        guard !vm.isLocalInbox, let detail = vm.detail, vm.currentItem?.hasCardWords == true else { return false }
        return manualIntroOverride ?? DailyLabelingIntroGate371.shouldShowAutomatically(
            detail: detail, userId: authManager.user?.id, defaults: introDefaults
        )
    }

    private var timingAnswer: Bool {
        DailyLabelingViewModel14562.timesAnswer(
            phase: scenePhase, intro: showingIntro, progress: showingProgress,
            searches: showingSearches, discover: showingDiscover
        )
    }

    private func dismissNoteKeyboard() {
        isNoteFieldFocused = false
        isFixNoteFieldFocused = false
        #if os(iOS)
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        #endif
    }

    init(
        initialBatchId: String?, testModel: DailyLabelingViewModel14562?, permissionDenied: Bool,
        introDefaults: UserDefaults, initialIntro: Bool?
    ) {
        self.introDefaults = introDefaults
        _manualIntroOverride = State(initialValue: initialIntro)
        self.initialBatchId = initialBatchId
        allowsProgress = testModel == nil
        _vm = StateObject(wrappedValue: testModel ?? DailyLabelingViewModel14562(fetchSummaryHandler: { id in
            try await APIClient.shared.fetchLabelAssignmentSummary(batchId: id)
        }))
        _reminderPermissionNotGranted = State(initialValue: permissionDenied)
    }

    var body: some View {
        ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if !authManager.isListedLabeler || (vm.isLocalInbox && !vm.hasLocalSearch) {
                        accessDeniedView
                    } else {
                        listedContent
                    }
                }
                .padding(16)
            }
            .onChange(of: openedSet) { _, _ in
                reader.scrollTo(vm.currentItem?.id ?? "finished", anchor: .top)
            }
            .onChange(of: showingIntro) { _, _ in
                if let id = vm.currentItem?.id { reader.scrollTo(id, anchor: .top) }
            }
            .onChange(of: vm.revising?.item.itemKey) { _, _ in
                reader.scrollTo(vm.currentItem?.id ?? "finished", anchor: .top)
            }
            .onChange(of: vm.savedAnswers) { _, _ in
                if let target = vm.answerScrollTarget {
                    reader.scrollTo(target, anchor: .top)
                }
            }
        }
        .background(
            Color.pageBackground
                .contentShape(Rectangle())
                .onTapGesture {
                    dismissNoteKeyboard()
                }
        )
        #if os(iOS)
        .scrollDismissesKeyboard(.immediately)
        .scrollBounceBehavior(.always)
        .accessibilityIdentifier("daily-labeling-scroll-14562")
        .toolbar {
            ToolbarItemGroup(placement: .keyboard) {
                Spacer()
                Button("Done") {
                    dismissNoteKeyboard()
                }
                .fontWeight(.semibold)
                .accessibilityIdentifier("daily-labeling-keyboard-done-15800")
            }
        }
        #endif
        .safeAreaInset(edge: .top, spacing: 0) {
            if showsHelperEarnings && !dynamicTypeSize.isAccessibilitySize {
                helperEarnings
            }
        }
        .navigationTitle("Labeling")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .onAppear {
            vm.setActive(timingAnswer)
            if !vm.isLocalInbox {
                AnalyticsService.trackScreen(name: "daily_labeling", type: "labeling")
            }
            refreshReminderState()
        }
        .sheet(isPresented: $showingDiscover, onDismiss: {
            guard showsOwnerSets else { return }
            Task { await vm.refreshSlots(searchesLeft: linkedSearchCount) }
        }) {
            if showsOwnerSets { OwnerDiscoverSheet(skips: discoverSkips) }
        }
        .onDisappear { vm.setActive(false) }
        .onChange(of: timingAnswer) { _, active in vm.setActive(active) }
        .onChange(of: authManager.user?.id) { _, _ in
            refreshReminderState()
        }
        .refreshable {
            guard authManager.isListedLabeler else { return }
            await loadInbox()
        }
        .onChange(of: vm.detail?.batchId) { _, _ in
            manualIntroOverride = nil
        }
        .onChange(of: labelingStore.remainingDailyCount) { _, newRemaining in
            guard authManager.isListedLabeler, !vm.isLocalInbox else { return }
            let userId = authManager.user?.id
            Task {
                await LabelerDailyReminder14562.shared.sync(
                    userId: userId,
                    isListedLabeler: true,
                    remainingCount: newRemaining
                )
            }
        }
        .task(id: authManager.isListedLabeler) {
            guard authManager.isListedLabeler else { return }
            if vm.detail == nil {
                await loadInbox(preferredBatchId: initialBatchId)
            } else {
                await vm.reloadIfPacificDayChanged(searchesLeft: linkedSearchCount, owner: showsOwnerSets)
            }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active, authManager.isListedLabeler {
                Task { await vm.reloadIfPacificDayChanged(searchesLeft: linkedSearchCount, owner: showsOwnerSets) }
                if reminderPermissionNotGranted || awaitingReminderSettingsReturn {
                    let userId = authManager.user?.id
                    let remaining = labelingStore.remainingDailyCount
                    let awaiting = awaitingReminderSettingsReturn
                    Task {
                        let refreshed = await LabelerDailyReminder14562.shared.refreshAfterSettingsReturn(
                            userId: userId,
                            isListedLabeler: true,
                            remainingCount: remaining,
                            awaitingSettingsReturn: awaiting
                        )
                        reminderEnabled = refreshed.isEnabled
                        reminderPermissionNotGranted = refreshed.permissionNotGranted
                        if refreshed.resolved {
                            awaitingReminderSettingsReturn = false
                        }
                    }
                }
            }
        }
    }

    // MARK: - Sections

    private var accessDeniedView: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Listed Labelers Only", systemImage: "lock.shield")
                .font(.headline)
                .foregroundStyle(.primary)
            Text("This page is only available to signed-in accounts listed as labelers.")
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.cardBackground))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Color.barTrack.opacity(0.45), lineWidth: 1))
        .accessibilityIdentifier("daily-labeling-gated-14562")
    }

    private var showsHelperEarnings: Bool {
        allowsProgress && !vm.isLocalInbox && authManager.isListedLabeler &&
            authManager.accessLevel != "owner" && authManager.user?.id != nil
    }

    private var helperEarnings: some View {
        LabelProgressPanel(owner: false, savedAnswers: vm.savedAnswers, answerDetail: vm.answerEarnings,
                           compact: vm.currentItem != nil && !showingIntro, expanded: $showingProgress)
            .privacySensitive()
    }

    @ViewBuilder
    private var listedContent: some View {
        statusChipsRow

        if let localRead = vm.localProgress {
            LabelProgressPanel(localRead: localRead, expanded: $showingProgress)
                .id(vm.savedAnswers)
        } else if showsHelperEarnings {
            if dynamicTypeSize.isAccessibilitySize { helperEarnings }
        } else if allowsProgress, !vm.isLocalInbox, authManager.user?.id != nil {
            LabelProgressPanel(
                owner: authManager.accessLevel == "owner",
                savedAnswers: vm.savedAnswers,
                expanded: $showingProgress
            )
        }

        if !vm.isLocalInbox && reminderPermissionNotGranted { reminderOptInCard }
        if !vm.batches.isEmpty || inboxCountsReady || (showsOwnerSets && (ownerSearch.batch != nil || ownerSearch.needsRefresh)) {
            reviewRows
        }

        if let dailyNotice = vm.dailyStatusMessage, !dailyNotice.isEmpty {
            bannerBox(text: dailyNotice, icon: "clock.badge.exclamationmark", tint: .orange)
        }

        if let error = vm.errorMessage, !error.isEmpty {
            bannerBox(text: error, icon: "exclamationmark.triangle.fill", tint: .red)
        }

        currentReview
        observedChanges
        if !vm.isLocalInbox && !reminderPermissionNotGranted { reminderOptInCard }
    }

    private var showsOwnerSets: Bool {
        allowsProgress && !vm.isLocalInbox && authManager.accessLevel == "owner" && authManager.user?.id != nil
    }

    private var inboxCountsReady: Bool {
        vm.hasInboxCounts(searches: showsOwnerSets ? ownerSearch : nil)
    }

    private var linkedSearchCount: Int? {
        guard showsOwnerSets, !ownerSearch.needsRefresh else { return nil }
        return ownerSearch.inboxCount
    }

    private func loadInbox(preferredBatchId: String? = nil) async {
        if showsOwnerSets { await ownerSearch.load(owner: true) }
        guard !Task.isCancelled, authManager.isListedLabeler else { return }
        await vm.load(preferredBatchId: preferredBatchId, searchesLeft: linkedSearchCount, owner: showsOwnerSets)
    }

    private var recommendation: LabelInboxStart? {
        vm.recommendation(owner: showsOwnerSets, searchesLeft: linkedSearchCount)
    }

    private func openRecommendation(_ target: LabelInboxStart) {
        guard !vm.isSubmitting, !vm.isLoading, recommendation?.id == target.id else { return }
        target.open(batch: openSet, searches: openSearches, discover: openDiscover)
    }

    private func startButton(_ target: LabelInboxStart) -> some View {
        Button { openRecommendation(target) } label: {
            Text("Start \(target.title)")
                .frame(maxWidth: .infinity, minHeight: 44)
                .fixedSize(horizontal: false, vertical: true)
        }
        .buttonStyle(.borderedProminent)
        .disabled(vm.isLoading || vm.isSubmitting || ownerSearch.busy)
        .accessibilityIdentifier("label-inbox-start")
    }

    private var nextSearchCount: Int? {
        vm.nextSearchCount(owner: showsOwnerSets, remaining: ownerSearch.needsRefresh ? nil : ownerSearch.inboxCount)
    }

    private func openSearches() {
        guard showsOwnerSets, scenePhase == .active, !showingProgress,
              !vm.isLoading, !vm.isSubmitting, !ownerSearch.busy,
              let account = authManager.user?.id, let set = ownerSearch.batch,
              ownerSearch.inboxCount != nil else { return }
        dismissNoteKeyboard()
        showingSearchGuide = ownerSearch.current != nil && set.needsGuide(for: account)
        showingSearches = true
    }

    private func openSet(_ id: String) {
        dismissNoteKeyboard()
        Task {
            if vm.detail?.batchId != id || vm.selectedBatchId != id {
                try? await vm.selectBatch(id)
            }
            if vm.detail?.batchId == id && vm.selectedBatchId == id { openedSet += 1 }
        }
    }

    private func openDiscover() {
        guard showsOwnerSets, scenePhase == .active, !showingProgress, !showingSearches,
              !vm.isLoading, !vm.isSubmitting else { return }
        dismissNoteKeyboard()
        showingDiscover = true
    }

    private var reviewRows: some View {
        let start: (() -> Void)? = showsOwnerSets ? { openDiscover() } : nil
        return LabelInboxRows(batches: vm.batches, selectedId: vm.selectedBatchId,
                       searchesLeft: linkedSearchCount,
                       searchesHeld: showsOwnerSets ? ownerSearch.held : 0,
                       searchSlot: vm.searchSlot, discoverSlot: showsOwnerSets ? vm.discoverSlot : nil,
                       countsReady: inboxCountsReady, openDiscover: start, open: openSet) {
            if showsOwnerSets {
                let next = vm.recommendation(owner: true, searchesLeft: 0)
                    ?? vm.batches.first { $0.recordOnly != true && $0.remainingCount > 0 }.map { .batch($0) }
                OwnerSearchInboxRow(
                    review: ownerSearch,
                    presented: $showingSearches,
                    showingGuide: $showingSearchGuide,
                    openSearches: openSearches,
                    nextSet: next?.title
                ) {
                    next?.open(batch: openSet, searches: openSearches, discover: openDiscover)
                }
                .disabled(vm.isLoading)
            }
        }
        .disabled(vm.isSubmitting)
    }

    @ViewBuilder private var observedChanges: some View {
        if !vm.flaggedChanges.isEmpty {
            LabelObservedChanges(changes: vm.flaggedChanges)
        } else if let resolvedMsg = vm.flaggedResolvedMessage, LabelDisplay.hasText(resolvedMsg) {
            bannerBox(text: resolvedMsg, icon: "checkmark.seal.fill", tint: .green)
        }
    }

    @ViewBuilder private var currentReview: some View {
        if let feedback = vm.lastFeedbackLine, !feedback.isEmpty {
            let tint: Color = vm.lastFeedbackCaught == true ? .green : (vm.lastFeedbackCaught == false ? .orange : Color.accentColor)
            bannerBox(text: feedback, icon: "sparkles", tint: tint)
                .accessibilityIdentifier(DailyLabelingViewModel14562.feedbackAnchor)
                .id(DailyLabelingViewModel14562.feedbackAnchor)
        }

        if vm.detail == nil && (vm.isLoading || (vm.loadedDayPT == nil && vm.errorMessage == nil)) {
            ProgressView("Loading today's cards...")
                .frame(maxWidth: .infinity, minHeight: 160)
        } else if let detail = vm.detail {
            if showingIntro, let item = vm.currentItem {
                introScreen(detail: detail, reopenedFromCard: manualIntroOverride == true)
                    .id(item.id)
            } else {
                reviewContent(detail: detail)
            }
        } else if let recommendation {
            startButton(recommendation)
        } else if inboxCountsReady && (linkedSearchCount ?? 0) == 0 && !(showsOwnerSets && vm.discoverSlot != nil) {
            VStack(alignment: .leading, spacing: 8) {
                Text("No labeling set ready right now")
                    .font(.headline)
                    .foregroundStyle(.primary)
                Text("Pull to check again when today's Discover set is published.")
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.cardBackground))
        }

        // Under the card: a late notice must not move a choice the reader is about to tap.
        ForEach(vm.unsavedNotices) { change in
            unsavedChangeNotice(change)
        }
    }

    /// A lost change to an earlier card, with its own way to exactly that card (#16314).
    private func unsavedChangeNotice(_ change: DailyLabelingViewModel14562.UnsavedChange) -> some View {
        let place = change.card.item.position
        return VStack(alignment: .leading, spacing: 8) {
            bannerBox(text: change.message, icon: "exclamationmark.triangle.fill", tint: .red)
                .accessibilityIdentifier("daily-labeling-unsaved-\(place)-16314")
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) { unsavedChangeButtons(change) }
                VStack(alignment: .leading, spacing: 8) { unsavedChangeButtons(change) }
            }
        }
    }

    @ViewBuilder
    private func unsavedChangeButtons(_ change: DailyLabelingViewModel14562.UnsavedChange) -> some View {
        let place = change.card.item.position
        turnButton("Open that card", icon: "arrow.uturn.backward", id: "daily-labeling-open-unsaved-\(place)-16314") {
            Task { await vm.openUnsaved(change) }
        }
        turnButton("Leave it", icon: "xmark", id: "daily-labeling-leave-unsaved-\(place)-16314") {
            vm.leaveUnsaved(change)
        }
    }

    @ViewBuilder
    private func localSearchCard(_ item: UnifiedLabelItem14562) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(item.prompt).font(.headline)
            if let scenario = item.card.title, scenario != item.prompt {
                Text(scenario).fixedSize(horizontal: false, vertical: true)
            }
            Text(LabelProgressPanel.practiceNotice)
                .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            if !vm.hasLocalSearch {
                Text("Search practice isn’t available in this inbox.")
            } else if let preview = vm.searchPreview {
                Text("Your search · \(vm.searchText)").foregroundStyle(DS.textSecondaryReadable)
                Text("First result").font(.caption.weight(.bold))
                Text(preview.firstTitle ?? "No results found")
                    .font(.headline)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("label-search-first")
            } else {
                TextField("What would you type in Search?",
                          text: Binding(get: { vm.searchText }, set: vm.editSearch), axis: .vertical)
                    .textFieldStyle(.roundedBorder)
                    .autocorrectionDisabled()
                    .disabled(!vm.canEditSearch)
                    .accessibilityIdentifier("label-search-query")
                Text("Use your own words. Leave out personal details. Use 2 to 150 characters.")
                    .font(.subheadline).foregroundStyle(DS.textSecondaryReadable)
                Button {
                    Task { await vm.previewSearch() }
                } label: {
                    Text(vm.isPreviewing ? "Searching…" : "See first result")
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.borderedProminent)
                .disabled(!vm.canPreviewSearch)
                .accessibilityIdentifier("label-search-preview")
            }
        }
        .privacySensitive()
        .overlay { if scenePhase != .active { Color.pageBackground.ignoresSafeArea() } }
    }

    private func refreshReminderState() {
        let userId = authManager.user?.id
        reminderEnabled = LabelerDailyReminder14562.shared.isEnabled(for: userId)
        reminderTime = LabelerDailyReminder14562.shared.reminderTime(for: userId)
    }

    private var reminderOptInCard: some View {
        LabelerDailyReminderCard14562(
            userId: authManager.user?.id,
            isListedLabeler: authManager.isListedLabeler,
            remainingCount: labelingStore.remainingDailyCount,
            reminderEnabled: $reminderEnabled,
            reminderTime: $reminderTime,
            permissionNotGranted: $reminderPermissionNotGranted,
            awaitingSettingsReturn: $awaitingReminderSettingsReturn,
            cardPadding: 12,
            cornerRadius: 12,
            borderOpacity: 0.45,
            borderWidth: 1,
            titleWeight: .semibold,
            subtitleFont: .caption
        )
    }

    @ViewBuilder
    private var statusChipsRow: some View {
        let hasStreak = vm.dailyStreak > 0
        let hasChecks = !vm.isInbox && vm.checkScore?.line != nil
        if hasStreak || hasChecks {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    if hasStreak { streakPill }
                    if hasChecks, let score = vm.checkScore { checkScorePill(score) }
                }
                VStack(alignment: .leading, spacing: 6) {
                    if hasStreak { streakPill }
                    if hasChecks, let score = vm.checkScore { checkScorePill(score) }
                }
            }
        }
    }

    private var streakPill: some View {
        let dayWord = vm.dailyStreak == 1 ? "day" : "days"
        return Label("\(vm.dailyStreak) \(dayWord) in a row", systemImage: "flame.fill")
            .font(.caption.weight(.semibold))
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.orange.opacity(0.14)))
            .foregroundStyle(Color.orange)
    }

    private func checkScorePill(_ score: CheckScoreSummary14562) -> some View {
        Label("Hidden test cards: \(score.checksCorrect) of \(score.checksTotal) right", systemImage: "checkmark.circle.fill")
            .font(.caption.weight(.semibold))
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.accentColor.opacity(0.12)))
            .foregroundStyle(Color.accentColor)
    }

    @ViewBuilder
    private func answerButtonsRow(choices: [LabelChoiceSpec14562]) -> some View {
        if vm.isSearchTask || dynamicTypeSize.isAccessibilitySize {
            VStack(spacing: 8) {
                ForEach(choices) { choice in
                    choiceButton(choice)
                }
            }
        } else if vm.isInbox, let skip = choices.first(where: { $0.value == "skip" }) {
            let answers = choices.filter { $0.value != "skip" }
            VStack(spacing: 8) {
                LazyVGrid(columns: Array(repeating: GridItem(.flexible()), count: answers.count > 3 ? 2 : max(1, answers.count))) {
                    ForEach(answers) { choice in choiceButton(choice) }
                }
                choiceButton(skip)
            }
        } else if choices.count >= 4 {
            let rows = stride(from: 0, to: choices.count, by: 2).map { start in
                Array(choices[start..<min(start + 2, choices.count)])
            }
            VStack(spacing: 8) {
                ForEach(Array(rows.enumerated()), id: \.offset) { _, rowChoices in
                    HStack(alignment: .top, spacing: 8) {
                        ForEach(rowChoices) { choice in
                            choiceButton(choice)
                        }
                    }
                    .fixedSize(horizontal: false, vertical: true)
                }
            }
        } else {
            HStack(alignment: .top, spacing: 8) {
                ForEach(choices) { choice in
                    choiceButton(choice)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func playedReasonButtons(_ pick: LabelChoiceSpec14562) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(pick.value == "meh" ? "Meh. What could be better?" : "Bad. What went wrong?")
                .font(.headline)
            ForEach(DailyLabelingViewModel14562.playedReasons) { reason in
                Button {
                    Task { await vm.submit(choice: pick, playedReason: reason.value) }
                } label: {
                    Text(reason.label).frame(maxWidth: .infinity, minHeight: 44)
                }
                .buttonStyle(.bordered)
            }
            Button("Save without a reason") {
                Task { await vm.submit(choice: pick) }
            }.frame(minHeight: 44)
            Button("Change rating") { vm.changeRating() }.frame(minHeight: 44)
        }
        .disabled(!vm.canSubmit(pick))
    }

    /// The mark on the choice a reopened card was saved with (#16314).
    private var currentChoiceMark: some View {
        Text("Current")
            .font(.caption2.weight(.bold))
            .foregroundStyle(DS.textPrimary)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
    }

    private func choiceButton(_ choice: LabelChoiceSpec14562) -> some View {
        let tint = choiceColor(for: choice.value)
        let isCurrent = vm.revising?.answer == choice.value
        let borderWidth: CGFloat = isCurrent ? 2.5 : 1
        return Button {
            if !vm.isInbox && choice.value.lowercased() == "fix" {
                vm.pendingFixChoice = choice
                isNoteFieldFocused = false
                isFixNoteFieldFocused = true
            } else {
                dismissNoteKeyboard()
                if vm.availablePlay && ["meh", "bad"].contains(choice.value) {
                    vm.requestReason(choice)
                } else {
                    Task { await vm.submit(choice: choice) }
                }
            }
        } label: {
            VStack(spacing: 2) {
                Text(choice.label)
                    .font(.subheadline.weight(.bold))
                    .fixedSize(horizontal: false, vertical: true)
                    .multilineTextAlignment(.center)
                if isCurrent { currentChoiceMark }
                if !choice.hint.isEmpty {
                    Text(choice.hint)
                        .font(.caption2)
                        .fixedSize(horizontal: false, vertical: true)
                        .multilineTextAlignment(.center)
                }
            }
            .frame(
                maxWidth: .infinity,
                maxHeight: dynamicTypeSize.isAccessibilitySize ? nil : .infinity,
                alignment: .top
            )
            .padding(.horizontal, 8)
            .padding(.vertical, 10)
            .frame(minHeight: 44)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(tint.opacity(colorScheme == .dark ? 0.24 : 0.14))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(tint.opacity(colorScheme == .dark ? 0.65 : 0.45), lineWidth: borderWidth)
            )
            .foregroundStyle(DS.textPrimary)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isCurrent ? .isSelected : [])
        .disabled(!vm.canSubmit(choice))
        .accessibilityIdentifier("daily-labeling-choice-\(choice.value)-14562")
    }

    private func fixNotePanel(pendingFix: LabelChoiceSpec14562) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Tap a reason to save, or write your own.")
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if dynamicTypeSize.isAccessibilitySize {
                VStack(spacing: 8) {
                    ForEach(DailyLabelFixReasons14562.options) { reason in
                        fixReasonButton(reason, pendingFix: pendingFix)
                    }
                }
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        ForEach(DailyLabelFixReasons14562.options) { reason in
                            fixReasonButton(reason, pendingFix: pendingFix)
                        }
                    }
                    VStack(spacing: 8) {
                        ForEach(DailyLabelFixReasons14562.options) { reason in
                            fixReasonButton(reason, pendingFix: pendingFix)
                        }
                    }
                }
            }

            keptReasonRow

            TextField(
                #"e.g., name the team instead of "both sides""#,
                text: $vm.fixNoteText,
                axis: .vertical
            )
            .focused($isFixNoteFieldFocused)
            .lineLimit(1...3)
            .font(.subheadline)
            .padding(12)
            .disabled(vm.isSubmitting)
            .onChange(of: vm.fixNoteText) { _, newValue in
                if newValue.unicodeScalars.count > DailyLabelFixReasons14562.maxFixNoteInputLength {
                    vm.fixNoteText = DailyLabelFixReasons14562.truncateToMaxScalars(
                        newValue,
                        maxScalars: DailyLabelFixReasons14562.maxFixNoteInputLength
                    )
                }
            }
            .onSubmit {
                guard !vm.isSubmitting else { return }
                dismissNoteKeyboard()
                Task { await vm.saveFix(pendingFix) }
            }
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(Color.cardBackground)
            )
            .overlay(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
            )
            .accessibilityIdentifier("daily-labeling-fix-note-field-14562")

            HStack(spacing: 10) {
                Button {
                    dismissNoteKeyboard()
                    vm.cancelFixPrompt()
                } label: {
                    Text("Back")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(Color.cardBackground)
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .stroke(Color.barTrack.opacity(0.55), lineWidth: 1)
                        )
                }
                .buttonStyle(.plain)
                .disabled(vm.isSubmitting)
                .accessibilityIdentifier("daily-labeling-fix-back-14562")

                Button {
                    dismissNoteKeyboard()
                    Task { await vm.saveFix(pendingFix) }
                } label: {
                    Text(vm.isSubmitting ? "Saving..." : "Save Fix")
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(
                            RoundedRectangle(cornerRadius: 10, style: .continuous)
                                .fill(Color.orange)
                        )
                }
                .buttonStyle(.plain)
                .disabled(vm.isSubmitting)
                .accessibilityIdentifier("daily-labeling-save-fix-14562")
            }
        }
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .fill(Color.orange.opacity(colorScheme == .dark ? 0.14 : 0.08))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .stroke(Color.orange.opacity(colorScheme == .dark ? 0.55 : 0.35), lineWidth: 1)
        )
    }

    private func fixReasonButton(
        _ reason: FixReasonOption14562,
        pendingFix: LabelChoiceSpec14562
    ) -> some View {
        let isKept = vm.fixReasonTag == reason.tag
        let borderWidth: CGFloat = isKept ? 2.5 : 1
        return Button {
            dismissNoteKeyboard()
            Task { await vm.saveFix(pendingFix, reason: reason) }
        } label: {
            Text(reason.label)
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 10)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, minHeight: 44)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(Color.cardBackground)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(isKept ? Color.orange : Color.barTrack.opacity(0.55), lineWidth: borderWidth)
                )
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(isKept ? .isSelected : [])
        .disabled(vm.isSubmitting)
        .accessibilityIdentifier("daily-labeling-fix-reason-\(reason.id)-14562")
    }

    /// The reason that goes with Save Fix, and the way to take it off (#16314).
    @ViewBuilder
    private var keptReasonRow: some View {
        if let reason = DailyLabelFixReasons14562.options.first(where: { $0.tag == vm.fixReasonTag }) {
            HStack(spacing: 8) {
                Text("Reason kept: \(reason.label)")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                turnButton("Clear", icon: "xmark", id: "daily-labeling-clear-reason-16314") { vm.clearFixReason() }
            }
        }
    }

    /// After a lost reply: the app is asking which answer was kept, or could not find out (#16314).
    @ViewBuilder
    private var savedAnswerStatus: some View {
        if vm.isCheckingSaved {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small)
                Text("Checking which answer is saved…")
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("daily-labeling-checking-saved-16314")
        } else if vm.savedAnswerUnread {
            VStack(alignment: .leading, spacing: 6) {
                Text(DailyLabelingViewModel14562.savedAnswerUnknown)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("daily-labeling-saved-unknown-16314")
                turnButton("Check again", icon: "arrow.clockwise", id: "daily-labeling-check-again-16314") {
                    vm.checkSavedAnswer()
                }
            }
        }
    }

    private func choiceColor(for value: String) -> Color {
        DailyLabelingView14562.choiceColor(for: value)
    }

    @ViewBuilder
    private func savedAnswerBadge(for item: UnifiedLabelItem14562, choices: [LabelChoiceSpec14562]) -> some View {
        // On a reopened card only the server's own word counts. With no word, there is no badge.
        let savedAnswer = vm.revising == nil ? item.effectiveSavedAnswer : vm.revising?.answer
        if let savedRaw = savedAnswer {
            let label = UnifiedLabelItem14562.formatSavedAnswerLabel(savedRaw, choices: choices)
            let tint = choiceColor(for: savedRaw)
            let pill = Text(label)
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .fill(tint.opacity(colorScheme == .dark ? 0.24 : 0.14))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 6, style: .continuous)
                        .stroke(tint.opacity(colorScheme == .dark ? 0.65 : 0.45), lineWidth: 1)
                )
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    Text("Saved answer:")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: true, vertical: false)
                    pill
                }
                VStack(alignment: .leading, spacing: 4) {
                    Text("Saved answer:")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    pill
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("daily-labeling-saved-answer-14562")
        }
    }

    /// Maps a worked example's internal answer key to the matching choice's reader label.
    nonisolated static func exampleAnswerLabel(
        for ex: UnifiedLabelExample14562,
        detail: UnifiedBatchDetailResponse14562
    ) -> String {
        let target = ex.correctAnswer.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let pool = (ex.choices?.isEmpty == false ? ex.choices : nil) ?? detail.choices
        if let match = pool.first(where: {
            $0.value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == target
        }) {
            let label = match.label.trimmingCharacters(in: .whitespacesAndNewlines)
            if !label.isEmpty {
                return label
            }
        }
        let spaced = ex.correctAnswer
            .replacingOccurrences(of: "_", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return spaced.isEmpty ? ex.correctAnswer : spaced.localizedCapitalized
    }

    private func completedView(detail: UnifiedBatchDetailResponse14562) -> some View {
        let answeredCount = vm.completedCount
        let breakdown = vm.batches.first(where: { $0.batchId == detail.batchId })?.answerBreakdown
        let cardWord = detail.totalItems == 1 ? "card" : "cards"
        let rawUsedFor = detail.usedFor
            ?? vm.batches.first(where: { $0.batchId == detail.batchId })?.usedFor
        let answers = vm.batches.first(where: { $0.batchId == detail.batchId })?.answeredCount
        let usedForText = LabelDisplay.finishPurpose(rawUsedFor, title: detail.title, answered: answers)
        let flaggedText = (detail.flaggedResolvedMessage ?? vm.flaggedResolvedMessage)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let nextWaiting = vm.batches.first {
            $0.batchId != detail.batchId && $0.recordOnly != true && $0.remainingCount > 0
        }

        return VStack(alignment: .leading, spacing: 12) {
            Label("All caught up on \(detail.shortLabel)", systemImage: "checkmark.circle.fill")
                .font(.headline)
                .foregroundStyle(.green)

            if vm.isInbox {
                Text(breakdown ?? "This session · \(vm.sessionTally)")
                    .font(.subheadline.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("daily-labeling-done-answered-371")
            } else {
                Text("You answered \(answeredCount) of \(detail.totalItems) \(cardWord).")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("daily-labeling-done-answered-371")
            }

            if let score = vm.checkScore, score.checksTotal > 0 {
                Text("Hidden test cards: \(score.checksCorrect) of \(score.checksTotal) right.")
                    .font(.subheadline)
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("daily-labeling-done-checks-371")
            }

            VStack(alignment: .leading, spacing: 2) {
                Text("What this set is used for")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                Text(usedForText)
                    .font(.subheadline)
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityIdentifier("daily-labeling-done-used-for-371")

            if let flaggedText, !flaggedText.isEmpty {
                Text("Flags that changed a card: \(flaggedText)")
                    .font(.subheadline)
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("daily-labeling-done-flags-371")
            }

            Text("Saved.")
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .accessibilityIdentifier("daily-labeling-done-saved-371")

            if vm.canGoBack {
                turnButton("Back to last card", icon: "arrow.uturn.backward", id: "daily-labeling-done-back-16314") {
                    vm.goBack()
                }
            }

            if let recommendation {
                startButton(recommendation)
            } else if let nextWaiting {
                Button {
                    Task { try? await vm.selectBatch(nextWaiting.batchId) }
                } label: {
                    Text("Next waiting set: \(nextWaiting.shortLabel) (\(nextWaiting.remainingCount) left)")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 12)
                        .background(
                            RoundedRectangle(cornerRadius: 12, style: .continuous)
                                .fill(Color.accentColor)
                        )
                }
                .buttonStyle(.plain)
                .disabled(vm.isSubmitting)
                .accessibilityIdentifier("daily-labeling-done-next-batch-371")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.cardBackground))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Color.green.opacity(0.35), lineWidth: 1))
        .accessibilityIdentifier("daily-labeling-done-14562")
    }

    @ViewBuilder
    private func reviewContent(detail: UnifiedBatchDetailResponse14562) -> some View {
        if !vm.isSearchTask && !detail.examples.isEmpty {
            DisclosureGroup(isExpanded: $vm.showExamples) {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(detail.instructions, id: \.self) { line in
                        Text("• \(line)")
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    ForEach(detail.examples) { ex in
                        let answerLabel = Self.exampleAnswerLabel(for: ex, detail: detail)
                        let answerTint = choiceColor(for: ex.correctAnswer)
                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 6) {
                                Text(answerLabel)
                                    .font(.caption2.weight(.bold))
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background(Capsule().fill(answerTint.opacity(colorScheme == .dark ? 0.24 : 0.14)))
                                    .overlay(Capsule().stroke(answerTint.opacity(colorScheme == .dark ? 0.65 : 0.45), lineWidth: 1))
                                    .foregroundStyle(answerTint)
                            }
                            UnifiedLabelCard14562(
                                kind: ex.kind,
                                prompt: ex.prompt,
                                card: ex.card
                            )
                            Text(ex.explanation)
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            if !ex.ruleTip.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                Text("Rule: \(ex.ruleTip)")
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .padding(.top, 4)
                    }
                }
                .padding(.top, 8)
            } label: {
                let exampleWord = detail.examples.count == 1 ? "example" : "examples"
                Label("How to label (\(detail.examples.count) worked \(exampleWord))", systemImage: "questionmark.circle")
                    .font(.subheadline.weight(.medium))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(14)
            .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(Color.cardBackground))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Color.barTrack.opacity(0.45), lineWidth: 1))
        }

        if let item = vm.currentItem {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(DailyLabelingView14562.formattedHeadingTitle(detail.title))
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 8)
                    if !dynamicTypeSize.isAccessibilitySize { backControls }
                    Text("\(vm.remainingCount) left")
                        .font(.caption.weight(.bold))
                        .monospacedDigit()
                        .foregroundStyle(Color.accentColor)
                        .accessibilityIdentifier("daily-labeling-remaining-14562")
                }
                .contentShape(Rectangle())
                .onTapGesture {
                    dismissNoteKeyboard()
                }
                if dynamicTypeSize.isAccessibilitySize { backControls }

                if !vm.isLocalInbox && item.hasCardWords {
                    Button {
                        dismissNoteKeyboard()
                        manualIntroOverride = true
                    } label: {
                        Label("How to answer", systemImage: "questionmark.circle")
                            .font(.footnote.weight(.medium))
                            .foregroundStyle(Color.accentColor)
                            .padding(.vertical, 4)
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("daily-labeling-how-to-answer-371")
                }

                if dynamicTypeSize.isAccessibilitySize, showsHelperEarnings,
                   let warning = vm.answerEarnings?.limitNotice {
                    Label(warning, systemImage: "exclamationmark.circle.fill")
                        .fixedSize(horizontal: false, vertical: true)
                }
                if vm.isInbox {
                    Text(vm.sessionTally)
                        .font(.caption).monospacedDigit().foregroundStyle(DS.textSecondaryReadable)
                }
                if !item.hasCardWords {
                    Text("This card is missing its wording. Pull to refresh or choose another set.")
                        .accessibilityIdentifier("label-wording-unavailable")
                } else if vm.isPlayedTask && !vm.availablePlay {
                    Text("This past card is unavailable.")
                } else if vm.legacyTextTask {
                    Text("This task is no longer available. Skip to continue.")
                } else if vm.isSearchTask {
                    localSearchCard(item)
                } else {
                    UnifiedLabelCard14562(
                        kind: item.kind,
                        prompt: detail.effectivePrompt(for: item),
                        card: item.card
                    )
                    .contentShape(Rectangle())
                    .onTapGesture { dismissNoteKeyboard() }

                    if !vm.isInbox {
                        TextField(
                            "Optional note (why fix or drop?)",
                            text: $vm.noteText,
                            axis: .vertical
                        )
                            .focused($isNoteFieldFocused)
                            .lineLimit(1...3)
                            .font(.subheadline)
                            .padding(12)
                            .onChange(of: vm.noteText) { _, newValue in
                                if newValue.unicodeScalars.count > DailyLabelFixReasons14562.maxOptionalNoteInputLength {
                                    vm.noteText = DailyLabelFixReasons14562.truncateToMaxScalars(
                                        newValue,
                                        maxScalars: DailyLabelFixReasons14562.maxOptionalNoteInputLength
                                    )
                                }
                            }
                            .background(
                                RoundedRectangle(cornerRadius: 12, style: .continuous)
                                    .fill(Color.cardBackground)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 12, style: .continuous)
                                    .stroke(Color.barTrack.opacity(0.45), lineWidth: 1)
                            )

                            .accessibilityIdentifier("daily-labeling-note-field-14562")
                            .disabled(vm.isSubmitting || vm.isLoading || vm.selectedBatchId != detail.batchId)
                    }
                }

                if !vm.isInbox {
                    savedAnswerBadge(for: item, choices: vm.activeChoices)
                }
                if vm.revising != nil { savedAnswerStatus }

                if vm.availablePlay, let pick = vm.pendingRating {
                    playedReasonButtons(pick)
                } else if !vm.isInbox, let pendingFix = vm.pendingFixChoice {
                    fixNotePanel(pendingFix: pendingFix)
                } else {
                    answerButtonsRow(choices: vm.activeChoices)
                }
            }
            .id(item.id)
        } else {
            completedView(detail: detail).id("finished")
            if recommendation == nil, let count = nextSearchCount {
                Button {
                    guard nextSearchCount != nil else { return }
                    openSearches()
                } label: {
                    Text("Next set: Searches (\(count) left)")
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .buttonStyle(.borderedProminent)
                .disabled(vm.isLoading || vm.isSubmitting || ownerSearch.busy)
                .accessibilityIdentifier("label-next-searches")
            }
        }
    }

    /// Beside the count: Back reopens the last answered card, and Next leaves it as it was (#16314).
    @ViewBuilder
    private var backControls: some View {
        if vm.canGoBack {
            turnButton("Back", icon: "arrow.uturn.backward", id: "daily-labeling-back-16314") { vm.goBack() }
        } else if vm.revising != nil {
            turnButton("Next", icon: "arrow.right", id: "daily-labeling-next-16314") { vm.leaveRevision() }
        }
    }

    private func turnButton(
        _ title: String, icon: String, id: String, action: @escaping () -> Void
    ) -> some View {
        Button {
            dismissNoteKeyboard()
            action()
        } label: {
            Label(title, systemImage: icon)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: !dynamicTypeSize.isAccessibilitySize, vertical: true)
                .padding(.horizontal, 12)
                .frame(minWidth: 44, minHeight: 44)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(Color.barTrack.opacity(0.55), lineWidth: 1)
                )
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(vm.isSubmitting)
        .accessibilityIdentifier(id)
    }

    private func introScreen(detail: UnifiedBatchDetailResponse14562, reopenedFromCard: Bool) -> some View {
        let activePrompt = vm.currentItem.map {
            detail.effectivePrompt(for: $0).trimmingCharacters(in: .whitespacesAndNewlines)
        } ?? ""
        let headingPrompt = activePrompt.isEmpty ? detail.intro : activePrompt
        let cardCountWord = detail.totalItems == 1 ? "card" : "cards"
        let hasProgress = vm.completedCount > 0 || vm.remainingCount < detail.totalItems
        let countLabel = hasProgress
            ? "\(vm.remainingCount) left of \(detail.totalItems) \(cardCountWord)"
            : "\(detail.totalItems) \(cardCountWord)"

        return VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(DailyLabelingView14562.formattedHeadingTitle(detail.title))
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Text(countLabel)
                    .font(.caption.weight(.bold))
                    .monospacedDigit()
                    .foregroundStyle(Color.accentColor)
                    .accessibilityIdentifier("daily-labeling-intro-count-371")
            }

            VStack(alignment: .leading, spacing: 8) {
                Text(headingPrompt)
                    .font(.title3.weight(.bold))
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)

                if !detail.intro.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                   detail.intro != headingPrompt {
                    Text(detail.intro)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            if !detail.instructions.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(detail.instructions, id: \.self) { line in
                        Text("• \(line)")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                ForEach(vm.activeChoices) { choice in
                    let tint = choiceColor(for: choice.value)
                    HStack(alignment: .top, spacing: 10) {
                        Text(choice.label)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .background(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .fill(tint.opacity(colorScheme == .dark ? 0.24 : 0.14))
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .stroke(tint.opacity(colorScheme == .dark ? 0.65 : 0.45), lineWidth: 1)
                            )
                            .fixedSize()
                        if !choice.hint.isEmpty {
                            Text(choice.hint)
                                .font(.subheadline)
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }

            Button {
                DailyLabelingIntroGate371.markSeen(
                    userId: authManager.user?.id,
                    batchId: detail.batchId,
                    defaults: introDefaults
                )
                manualIntroOverride = false
            } label: {
                Text(reopenedFromCard ? "Back to card" : "Start cards")
                    .font(.headline)
                    .foregroundStyle(.white)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 13)
                    .background(
                        RoundedRectangle(cornerRadius: 12, style: .continuous)
                            .fill(Color.accentColor)
                    )
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("daily-labeling-intro-start-371")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(Color.cardBackground))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).stroke(Color.barTrack.opacity(0.45), lineWidth: 1))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("daily-labeling-intro-371")
    }

    private func bannerBox(text: String, icon: String, tint: Color) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(tint)
            Text(text)
                .font(.caption.weight(.medium))
                .foregroundStyle(.primary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .fill(tint.opacity(0.10))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(tint.opacity(0.35), lineWidth: 1)
        )
    }
}

/// Shared reminder opt-in + chosen-time card used by both `Today's Labeling` and `Preferences`
/// (#14562 / #15064 / #15086 / Decision 698: A).
struct LabelerDailyReminderCard14562: View {
    let userId: Int?
    let isListedLabeler: Bool
    let remainingCount: Int
    @Binding var reminderEnabled: Bool
    @Binding var reminderTime: LabelerDailyReminder14562.ReminderTimeOfDay
    @Binding var permissionNotGranted: Bool
    @Binding var awaitingSettingsReturn: Bool
    var cardPadding: CGFloat = 12
    var cornerRadius: CGFloat = 12
    var borderOpacity: Double = 0.45
    var borderWidth: CGFloat = 1
    var titleWeight: Font.Weight = .semibold
    var subtitleFont: Font = .caption

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var isUpdatingReminder = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 10) {
                Toggle(isOn: Binding(
                    get: { reminderEnabled },
                    set: { desired in toggleDailyReminder(desired) }
                )) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Daily labeling reminder")
                            .font(.subheadline.weight(titleWeight))
                            .foregroundStyle(.primary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(LabelerDailyReminder14562.toggleSubtitle(
                            hour: reminderTime.hour,
                            minute: reminderTime.minute
                        ))
                        .font(subtitleFont)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .disabled(isUpdatingReminder)
                .accessibilityIdentifier("daily-labeling-reminder-toggle-14562")

                if reminderEnabled {
                    Divider()
                    if dynamicTypeSize.isAccessibilitySize {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("Reminder time")
                                .font(.subheadline)
                                .foregroundStyle(.primary)
                                .fixedSize(horizontal: false, vertical: true)
                            DatePicker(
                                "Reminder time",
                                selection: reminderTimeBinding,
                                displayedComponents: .hourAndMinute
                            )
                            .labelsHidden()
                            .datePickerStyle(.compact)
                            .disabled(isUpdatingReminder)
                            .accessibilityLabel("Reminder time")
                            .accessibilityIdentifier("daily-labeling-reminder-time-picker-14562")
                        }
                    } else {
                        DatePicker(
                            "Reminder time",
                            selection: reminderTimeBinding,
                            displayedComponents: .hourAndMinute
                        )
                        .datePickerStyle(.compact)
                        .font(.subheadline)
                        .disabled(isUpdatingReminder)
                        .accessibilityIdentifier("daily-labeling-reminder-time-picker-14562")
                    }
                }
            }
            .padding(cardPadding)
            .background(RoundedRectangle(cornerRadius: cornerRadius, style: .continuous).fill(Color.cardBackground))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
                    .stroke(Color.barTrack.opacity(borderOpacity), lineWidth: borderWidth)
            )

            if permissionNotGranted {
                LabelerDailyReminderPermissionNotice14562 {
                    awaitingSettingsReturn = true
                    LabelerDailyReminder14562.openNotificationSettings()
                }
            }
        }
    }

    private var reminderTimeBinding: Binding<Date> {
        Binding(
            get: {
                LabelerDailyReminder14562.dateForTimePicker(
                    hour: reminderTime.hour,
                    minute: reminderTime.minute
                )
            },
            set: { newDate in
                let components = Calendar.current.dateComponents([.hour, .minute], from: newDate)
                let hour = components.hour ?? reminderTime.hour
                let minute = components.minute ?? reminderTime.minute
                updateReminderTime(hour: hour, minute: minute)
            }
        )
    }

    private func toggleDailyReminder(_ desired: Bool) {
        guard !isUpdatingReminder, let userId else { return }
        isUpdatingReminder = true
        awaitingSettingsReturn = false
        Task {
            defer { isUpdatingReminder = false }
            let result = await LabelerDailyReminder14562.shared.setReminderEnabledFromToggle(
                desired: desired,
                userId: userId,
                isListedLabeler: isListedLabeler,
                remainingCount: remainingCount
            )
            reminderEnabled = result.isEnabled
            permissionNotGranted = result.permissionNotGranted
            if result.isEnabled {
                reminderTime = LabelerDailyReminder14562.shared.reminderTime(for: userId)
            }
        }
    }

    private func updateReminderTime(hour: Int, minute: Int) {
        guard let userId else { return }
        let updated = LabelerDailyReminder14562.ReminderTimeOfDay(hour: hour, minute: minute)
        guard updated != reminderTime else { return }
        reminderTime = updated
        LabelerDailyReminder14562.shared.setReminderTime(hour: hour, minute: minute, for: userId)
        Task {
            await LabelerDailyReminder14562.shared.sync(
                userId: userId,
                isListedLabeler: isListedLabeler,
                remainingCount: remainingCount
            )
        }
    }
}

#if DEBUG
/// Synthetic `#if DEBUG` fixture host for UI testing keyboard dismissal in `Today's Labeling` (`#15800`)
/// inside a real `TabView` + `NavigationStack` without network calls.
struct DailyLabelingKeyboardFixtureHost15800: View {
    @StateObject private var fixtureAuth: AuthManager = {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 99015800,
                email: "fixture-labeler@example.com",
                displayName: "Fixture Labeler",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "labeler"
        )
        return auth
    }()
    @StateObject private var fixtureVM = DailyLabelingViewModel14562(
        preloadedDetail: UnifiedBatchDetailResponse14562(
            batchId: "label-triage-daily-fixture-15800",
            surface: "label_triage",
            questionKind: "keep_fix_drop",
            title: "Today's Discover Cards",
            shortLabel: "Today's set",
            intro: "Check whether these made-up sample cards read clearly.",
            instructions: ["Read the headline and percentages, then choose Keep, Fix, or Drop."],
            choices: [
                LabelChoiceSpec14562(value: "keep", label: "Keep", hint: "Clear and accurate"),
                LabelChoiceSpec14562(value: "fix", label: "Fix", hint: "Needs an edit"),
                LabelChoiceSpec14562(value: "drop", label: "Drop", hint: "Off-topic or unclear"),
            ],
            examples: [],
            totalItems: 2,
            alreadyCompleted: 0,
            checkScore: nil,
            dailyStreak: 2,
            flaggedResolvedCount: 0,
            flaggedResolvedMessage: nil,
            items: [
                UnifiedLabelItem14562(
                    itemKey: "fixture-15800-card-1",
                    position: 1,
                    kind: "keep_fix_drop",
                    prompt: "Should a casual fan see this card on Discover today?",
                    card: UnifiedCardPayload14562(
                        marketId: nil,
                        title: "Metro Eagles vs. Harbor Hawks",
                        headline: "Metro Eagles 62% favorite at home",
                        source: "blended",
                        category: "Basketball",
                        dateLine: "Sat · 7:00 PM PT",
                        layout: "binary",
                        previewRows: [
                            ReaderCardRow14562(label: "Metro Eagles", percent: 62, displayValue: nil),
                            ReaderCardRow14562(label: "Harbor Hawks", percent: 38, displayValue: nil),
                        ],
                        footerNote: "Blended across sportsbooks and prediction markets",
                        probabilityText: nil,
                        outcomes: nil,
                        rulesNote: nil,
                        claimText: nil,
                        issueContext: nil,
                        contextLine: nil,
                        cardA: nil,
                        cardB: nil,
                        whatToCheck: nil
                    )
                ),
                UnifiedLabelItem14562(
                    itemKey: "fixture-15800-card-2",
                    position: 2,
                    kind: "keep_fix_drop",
                    prompt: "Should a casual fan see this card on Discover today?",
                    card: UnifiedCardPayload14562(
                        marketId: nil,
                        title: "Oakridge Film Festival Best Picture",
                        headline: "Aurora Leading at 54%",
                        source: "blended",
                        category: "Culture",
                        dateLine: "Sun · 5:00 PM PT",
                        layout: "binary",
                        previewRows: [
                            ReaderCardRow14562(label: "Aurora", percent: 54, displayValue: nil),
                            ReaderCardRow14562(label: "Northwind", percent: 46, displayValue: nil),
                        ],
                        footerNote: "Blended across prediction markets",
                        probabilityText: nil,
                        outcomes: nil,
                        rulesNote: nil,
                        claimText: nil,
                        issueContext: nil,
                        contextLine: nil,
                        cardA: nil,
                        cardB: nil,
                        whatToCheck: nil
                    )
                ),
            ]
        )
    )

    var body: some View {
        TabView {
            NavigationStack {
                DailyLabelingView14562(viewModelForTest: fixtureVM)
            }
            .tabItem {
                Label("My Stuff", systemImage: "person.fill")
            }

            NavigationStack {
                Text("Discover Fixture")
            }
            .tabItem {
                Label("Discover", systemImage: "safari")
            }
        }
        .environmentObject(fixtureAuth)
    }
}
#endif
