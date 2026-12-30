import Combine
import Foundation

nonisolated struct ShowdownLinkStandingRow15350: Equatable, Identifiable, Sendable {
    var id: String { seatNumber.map { "seat-\($0)" } ?? "luck" }
    let seatNumber: Int?
    let displayName: String
    let cardsWon: Int
    let totalMiss: Int
    let isLuck: Bool
}

nonisolated struct ShowdownLinkStandingsEvaluation15350: Equatable, Sendable {
    let rows: [ShowdownLinkStandingRow15350]
    let headline: String
    let pureLuckWonMostCardsNote: String?
    let bestPersonLine: String?
    let displayNameBySeatNumber: [Int: String]
}

/// Drives all states of a link-shared Showdown round on iOS (#15350 Step 5, Call 273, 743: A):
/// - Friend invite landing (`GET /rounds/{code}` without a submitted seat token)
/// - Playing all ten public cards blind (`cards[].answer == nil`, draft persisted locally)
/// - Submitting ten guesses with pre-persisted `seat_token` (`POST /entries`)
/// - Maker send/waiting screen (`seats.count == 1`) and shared `743: A` result (with Pure Luck)
/// - Rematch creation & navigation (`POST /rematch`)
@MainActor
final class ShowdownLinkRoundViewModel15350: ObservableObject {
    enum Phase: Equatable {
        case loading
        case failed(String)
        case inviteLanding
        case playing
        case result(ShowdownLinkRoundState15350)
    }

    @Published private(set) var phase: Phase
    @Published var typedNickname: String
    @Published private(set) var roundCode: String
    @Published private(set) var sharePath: String
    @Published private(set) var cards: [ShowdownLinkPublicCard15350]
    @Published private(set) var guesses: [Int]
    @Published private(set) var currentIndex: Int
    @Published private(set) var finishedSeats: [ShowdownLinkSeatView15350]
    @Published private(set) var expiresAt: String
    @Published private(set) var createdAt: String
    @Published private(set) var submissionError: String?
    @Published private(set) var rematchError: String?
    @Published private(set) var refreshError: String?
    @Published private(set) var isSubmitting = false
    @Published private(set) var isRefreshing = false
    @Published private(set) var isCreatingRematch = false
    @Published private(set) var isLoadingRound = false

    private let service: any ShowdownLinkRoundServiceProtocol15350
    private let store: ShowdownLinkStore15350
    private let automaticNicknameProvider: @MainActor () -> String
    private var seatToken: String?
    private var createKey: String
    private var loadGeneration: UInt64 = 0
    private var activeLoadingRoundCode: String?
    private var hasExplicitNicknameEdit: Bool = false
    var onLocalSubmissionSucceeded: ((ShowdownLinkRoundState15350) -> Void)?

    var finishedSeatNames: [String] {
        let names = ShowdownLinkCopy15350.duplicateSafeSeatNames(finishedSeats)
        return finishedSeats.map { names[$0.seatNumber] ?? $0.nickname }
    }

    init(
        roundCode: String = "",
        preloadedCreation: ShowdownLinkRoundCreateResponse15350? = nil,
        initialNickname: String = "",
        isExplicitInitialNickname: Bool = false,
        initialCreateKey: String = UUID().uuidString,
        service: (any ShowdownLinkRoundServiceProtocol15350)? = nil,
        store: ShowdownLinkStore15350? = nil,
        automaticNicknameProvider: (@MainActor () -> String)? = nil
    ) {
        let resolvedStore: ShowdownLinkStore15350
        #if BAINLUCK_MESSAGES_EXTENSION
        self.service = service ?? ShowdownMessagesAPIClient15351.shared
        resolvedStore = store ?? ShowdownLinkStore15350.messagesShared()
        #else
        self.service = service ?? APIClient.shared
        resolvedStore = store ?? ShowdownLinkStore15350()
        #endif
        self.store = resolvedStore
        let resolvedAutoProvider: @MainActor () -> String = automaticNicknameProvider ?? {
            #if os(iOS)
            ShowdownLinkStore15350.signedInPlayerNickname() ?? ""
            #else
            ""
            #endif
        }
        self.automaticNicknameProvider = resolvedAutoProvider
        let trimmedInitial = initialNickname.trimmingCharacters(in: .whitespacesAndNewlines)
        if preloadedCreation == nil,
           !roundCode.isEmpty,
           let saved = resolvedStore.round(code: roundCode),
           !saved.nickname.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let savedName = saved.nickname.trimmingCharacters(in: .whitespacesAndNewlines)
            self.typedNickname = String(savedName.prefix(ShowdownRules14919.maxNameLength))
            self.hasExplicitNicknameEdit = Self.savedNicknameIsExplicit(saved)
        } else if !trimmedInitial.isEmpty {
            self.typedNickname = String(trimmedInitial.prefix(ShowdownRules14919.maxNameLength))
            self.hasExplicitNicknameEdit = isExplicitInitialNickname
        } else {
            let freshAuto = resolvedAutoProvider().trimmingCharacters(in: .whitespacesAndNewlines)
            self.typedNickname = String(freshAuto.prefix(ShowdownRules14919.maxNameLength))
            self.hasExplicitNicknameEdit = false
        }
        self.createKey = initialCreateKey

        if let created = preloadedCreation {
            let validCards = Self.sanitizedPlayablePublicCards(created.cards)
            self.roundCode = created.roundCode
            self.sharePath = created.sharePath
            self.createdAt = created.createdAt
            self.expiresAt = created.expiresAt
            self.finishedSeats = []
            if validCards.count == ShowdownRules14919.cardsPerRound {
                self.cards = validCards
                self.guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: validCards.count)
                self.currentIndex = 0
                let newToken = ShowdownLinkStore15350.generatePrivateToken()
                self.seatToken = newToken
                self.phase = .playing
                self.persistDraft(hasSubmitted: false)
            } else {
                self.cards = []
                self.guesses = []
                self.currentIndex = 0
                self.seatToken = nil
                self.phase = .failed(ShowdownLinkCopy15350.unavailableMessage)
            }
        } else {
            self.roundCode = roundCode
            self.sharePath = "/guess/showdown/r/\(roundCode)"
            self.cards = []
            self.guesses = []
            self.currentIndex = 0
            self.finishedSeats = []
            self.createdAt = ""
            self.expiresAt = ""
            self.seatToken = nil
            self.phase = .loading
        }
    }

    var currentCard: ShowdownLinkPublicCard15350? {
        guard currentIndex >= 0 && currentIndex < cards.count else { return nil }
        return cards[currentIndex]
    }

    var currentGuess: Int {
        guard currentIndex >= 0 && currentIndex < guesses.count else {
            return ShowdownRules14919.pureLuckGuess
        }
        return guesses[currentIndex]
    }

    var shareURL: URL {
        ShowdownLinkURL15350.shareURL(roundCode: roundCode, sharePath: sharePath)
    }

    /// Evaluates Decision `743: A` standings directly against every human seat AND Pure Luck
    /// from the revealed `cards[].answer`, `seats[].guesses`, and `luck_guesses`, while
    /// disambiguating duplicate human nicknames with their seat number.
    nonisolated static func evaluateStandings(for state: ShowdownLinkRoundState15350) -> ShowdownLinkStandingsEvaluation15350 {
        let names = ShowdownLinkCopy15350.duplicateSafeSeatNames(state.seats)
        let answers = state.cards.compactMap(\.answer)
        let luck = state.luckGuesses ?? []

        if answers.count == ShowdownRules14919.cardsPerRound,
           luck.count == ShowdownRules14919.cardsPerRound,
           !state.seats.isEmpty,
           state.seats.allSatisfy({ ($0.guesses?.count ?? 0) == ShowdownRules14919.cardsPerRound }) {
            var allSeats: [ShowdownSeat14919] = state.seats.map { seat in
                let misses = zip(seat.guesses ?? [], answers).map { abs($0 - $1) }
                return ShowdownSeat14919(
                    name: names[seat.seatNumber] ?? seat.nickname,
                    misses: misses,
                    isLuck: false
                )
            }
            let luckMisses = zip(luck, answers).map { abs($0 - $1) }
            allSeats.append(
                ShowdownSeat14919(
                    name: ShowdownRules14919.pureLuck,
                    misses: luckMisses,
                    isLuck: true
                )
            )

            let standings = ShowdownRules14919.standingsByCards(allSeats)
            let winners = ShowdownRules14919.winnersByCards(allSeats)
            let bestHumans = ShowdownRules14919.bestHumanByCards(allSeats)
            let topCards = standings.first?.cardsWon ?? 0
            let luckRow = standings.first(where: \.isLuck)
            let luckWonNote = (luckRow?.cardsWon == topCards)
                ? ShowdownCopy14973.pureLuckTookMostCardsNote(winners: winners)
                : nil
            let bestHumanText = luckWonNote != nil
                ? ShowdownCopy14973.bestPersonLine(bestHumans: bestHumans)
                : nil

            let rows: [ShowdownLinkStandingRow15350] = standings.map { standing in
                let seatNum: Int? = (!standing.isLuck && standing.seat < state.seats.count)
                    ? state.seats[standing.seat].seatNumber
                    : nil
                return ShowdownLinkStandingRow15350(
                    seatNumber: seatNum,
                    displayName: standing.name,
                    cardsWon: standing.cardsWon,
                    totalMiss: standing.totalMiss,
                    isLuck: standing.isLuck
                )
            }
            return ShowdownLinkStandingsEvaluation15350(
                rows: rows,
                headline: ShowdownCopy14973.finalHeadline(winners: winners),
                pureLuckWonMostCardsNote: luckWonNote,
                bestPersonLine: bestHumanText,
                displayNameBySeatNumber: names
            )
        }

        // Fallback when partial test fixtures omit card answers or luck draws.
        let fallbackRows = (state.result?.rankings ?? []).map { row in
            ShowdownLinkStandingRow15350(
                seatNumber: row.seatNumber,
                displayName: names[row.seatNumber] ?? row.nickname,
                cardsWon: row.cardsWon,
                totalMiss: row.totalMiss,
                isLuck: false
            )
        }
        let fallbackHeadline: String
        if let result = state.result, !result.winnerSeatNumbers.isEmpty {
            let winners = result.winnerSeatNumbers.compactMap { seatNum in
                result.rankings.first(where: { $0.seatNumber == seatNum })
            }
            if let first = winners.first {
                let winNames = winners.map { names[$0.seatNumber] ?? $0.nickname }.joined(separator: " and ")
                let verb = winners.count > 1 ? "tie" : "wins"
                fallbackHeadline = "\(winNames) \(verb) with \(first.cardsWon) of \(ShowdownRules14919.cardsPerRound) cards"
            } else {
                fallbackHeadline = "Round finished"
            }
        } else {
            fallbackHeadline = "Round finished"
        }
        return ShowdownLinkStandingsEvaluation15350(
            rows: fallbackRows,
            headline: fallbackHeadline,
            pureLuckWonMostCardsNote: nil,
            bestPersonLine: nil,
            displayNameBySeatNumber: names
        )
    }

    /// Pre-play starting win chances for a two-player match + Pure Luck (`#15350` + `#15315 step 7`),
    /// computed strictly without card answers.
    var twoPlayerStartingChances: [(name: String, percent: Int, isLuck: Bool)]? {
        guard case .inviteLanding = phase,
              finishedSeats.count == 1 else {
            return nil
        }
        let makerName = finishedSeatNames[0]
        let guestName = Self.resolvedNickname(typedNickname, seatNumber: 2)
        let previewSeats = [
            ShowdownSeat14919(name: makerName, misses: [], isLuck: false),
            ShowdownSeat14919(name: guestName, misses: [], isLuck: false),
            ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [], isLuck: true),
        ]
        let chances = ShowdownRules14919.placeChancesByCards(
            seats: previewSeats,
            remaining: ShowdownRules14919.cardsPerRound,
            answers: [],
            random: ShowdownRules14919.seededChanceRandom(roundKey: roundCode, card: 0),
            rounds: 400
        )
        let displayed = ShowdownRules14919.displayedChances(chances.first, cardsRemain: true)
        guard displayed.count == previewSeats.count else { return nil }
        return zip(previewSeats, displayed).map { seat, pct in
            (name: seat.name, percent: pct, isLuck: seat.isLuck)
        }
    }

    static func resolvedNickname(_ raw: String, seatNumber: Int) -> String {
        if let cleaned = DailyGameChallengeLink639A.cleanNickname(raw),
           cleaned.lowercased() != ShowdownRules14919.pureLuck.lowercased() {
            return cleaned
        }
        return "Player \(max(1, seatNumber))"
    }

    func updateNickname(_ value: String) {
        typedNickname = String(value.prefix(ShowdownRules14919.maxNameLength))
        hasExplicitNicknameEdit = !typedNickname.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        submissionError = nil
        if case .playing = phase {
            persistDraft(hasSubmitted: false)
        }
    }

    /// Updates an untouched automatic signed-in nickname when the extension reactivates
    /// or reselects an already-open round, leaving explicit player edits untouched.
    func refreshAutomaticNickname(_ freshAutomaticNickname: String) {
        guard !hasExplicitNicknameEdit else { return }
        switch phase {
        case .inviteLanding, .playing, .loading, .failed:
            let trimmed = freshAutomaticNickname.trimmingCharacters(in: .whitespacesAndNewlines)
            typedNickname = String(trimmed.prefix(ShowdownRules14919.maxNameLength))
        case .result:
            break
        }
    }

    // MARK: - Loading & Refreshing

    func loadIfNeeded() async {
        guard !roundCode.isEmpty else {
            if case .loading = phase {
                phase = .failed(ShowdownLinkCopy15350.notFoundMessage)
            }
            return
        }
        switch phase {
        case .playing, .result:
            if case .result = phase {
                await refreshResult(silent: true)
            }
            return
        case .inviteLanding:
            return
        case .loading, .failed:
            if isLoadingRound && activeLoadingRoundCode == roundCode {
                return
            }
            await loadRound(roundCode: roundCode)
        }
    }

    func loadRound(roundCode targetCode: String) async {
        if isLoadingRound && activeLoadingRoundCode == targetCode {
            return
        }
        loadGeneration &+= 1
        let generation = loadGeneration
        activeLoadingRoundCode = targetCode
        isLoadingRound = true
        defer {
            if loadGeneration == generation {
                isLoadingRound = false
                activeLoadingRoundCode = nil
            }
        }

        // Clear any prior round's in-memory credential and draft before switching rounds
        // so opening or reopening a rematch never inherits the parent round's seat token.
        roundCode = targetCode
        sharePath = "/guess/showdown/r/\(targetCode)"
        cards = []
        guesses = []
        currentIndex = 0
        finishedSeats = []
        createdAt = ""
        expiresAt = ""
        seatToken = nil
        createKey = UUID().uuidString
        submissionError = nil
        rematchError = nil
        refreshError = nil
        phase = .loading

        let saved = store.round(code: targetCode)
        // Always send the saved seat_token (even when hasSubmitted == false) so a committed
        // entry whose HTTP response dropped recovers immediately, even at capacity or post-expiry.
        let savedToken = saved?.seatToken
        if let saved {
            seatToken = saved.seatToken
            createKey = saved.createKey
            if !saved.nickname.isEmpty {
                typedNickname = saved.nickname
                hasExplicitNicknameEdit = Self.savedNicknameIsExplicit(saved)
            } else if !hasExplicitNicknameEdit {
                let freshAuto = automaticNicknameProvider().trimmingCharacters(in: .whitespacesAndNewlines)
                typedNickname = String(freshAuto.prefix(ShowdownRules14919.maxNameLength))
                hasExplicitNicknameEdit = false
            }
        } else if !hasExplicitNicknameEdit {
            let freshAuto = automaticNicknameProvider().trimmingCharacters(in: .whitespacesAndNewlines)
            typedNickname = String(freshAuto.prefix(ShowdownRules14919.maxNameLength))
        }

        do {
            let state = try await service.fetchShowdownLinkRound15350(
                roundCode: targetCode,
                seatToken: savedToken
            )
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode else { return }
            if case .playing = phase { return }
            if case .result = phase { return }
            applyLoadedState(state, saved: saved)
        } catch let linkError as ShowdownLinkError15350 {
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode else { return }
            if case .playing = phase { return }
            if case .result = phase { return }
            phase = .failed(linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage)
        } catch {
            if error is CancellationError { return }
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode else { return }
            if case .playing = phase { return }
            if case .result = phase { return }
            phase = .failed(ShowdownLinkCopy15350.unavailableMessage)
        }
    }

    func refreshResult(silent: Bool = false) async {
        guard !isRefreshing, !roundCode.isEmpty else { return }
        let targetCode = roundCode
        let generation = loadGeneration
        isRefreshing = true
        if !silent { refreshError = nil }
        defer { isRefreshing = false }

        let activeToken = store.round(code: targetCode)?.seatToken ?? seatToken
        do {
            let state = try await service.fetchShowdownLinkRound15350(
                roundCode: targetCode,
                seatToken: activeToken
            )
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode,
                  case .result = phase else { return }
            if state.viewerSeat != nil {
                seatToken = activeToken
                applyResultState(state)
            } else {
                refreshError = silent ? nil : ShowdownLinkCopy15350.unavailableMessage
            }
        } catch let linkError as ShowdownLinkError15350 {
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode else { return }
            if !silent {
                refreshError = linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage
            }
        } catch {
            if error is CancellationError { return }
            guard !Task.isCancelled,
                  loadGeneration == generation,
                  roundCode == targetCode else { return }
            if !silent {
                refreshError = ShowdownLinkCopy15350.unavailableMessage
            }
        }
    }

    private func applyLoadedState(_ state: ShowdownLinkRoundState15350, saved: ShowdownLinkSavedRound15350?) {
        roundCode = state.roundCode
        sharePath = state.sharePath
        createdAt = state.createdAt
        expiresAt = state.expiresAt
        finishedSeats = state.seats

        if state.viewerSeat != nil {
            seatToken = saved?.seatToken ?? seatToken
            let wasUnsubmittedRecovery = (saved?.hasSubmitted == false)
            applyResultState(state)
            if wasUnsubmittedRecovery {
                onLocalSubmissionSucceeded?(state)
            }
            return
        }

        if state.seatsRemaining <= 0 {
            phase = .failed(ShowdownLinkCopy15350.roundFullMessage)
            return
        }

        let validCards = Self.sanitizedPlayablePublicCards(state.cards)
        guard validCards.count == state.cards.count,
              !validCards.isEmpty else {
            phase = .failed(ShowdownLinkCopy15350.unavailableMessage)
            return
        }

        cards = validCards
        if let saved,
           !saved.hasSubmitted,
           saved.draftGuesses.count == validCards.count {
            seatToken = saved.seatToken
            guesses = saved.draftGuesses
            currentIndex = max(0, min(saved.draftIndex, max(0, validCards.count - 1)))
            if !saved.nickname.isEmpty {
                typedNickname = saved.nickname
                hasExplicitNicknameEdit = Self.savedNicknameIsExplicit(saved)
            } else {
                hasExplicitNicknameEdit = false
            }
            phase = .playing
            return
        }

        guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: validCards.count)
        currentIndex = 0
        seatToken = saved?.seatToken ?? ShowdownLinkStore15350.generatePrivateToken()
        phase = .inviteLanding
    }

    private nonisolated static func sanitizedPlayablePublicCards(
        _ rawCards: [ShowdownLinkPublicCard15350]
    ) -> [ShowdownLinkPublicCard15350] {
        rawCards.compactMap { card in
            guard RodeoRules14919.hasReadableWords(card.prompt) else { return nil }
            let cleanSub = RodeoRules14919.hasReadableWords(card.sub) ? card.sub : ""
            guard cleanSub != card.sub else { return card }
            return ShowdownLinkPublicCard15350(
                id: card.id,
                cardId: card.cardId,
                prompt: card.prompt,
                sub: cleanSub,
                topic: card.topic,
                emoji: card.emoji,
                answer: card.answer
            )
        }
    }

    // MARK: - Playing Cards

    func beginInvitePlay() {
        guard case .inviteLanding = phase, cards.count == ShowdownRules14919.cardsPerRound else { return }
        loadGeneration &+= 1
        isLoadingRound = false
        activeLoadingRoundCode = nil
        if seatToken == nil {
            seatToken = store.round(code: roundCode)?.seatToken ?? ShowdownLinkStore15350.generatePrivateToken()
        }
        guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: cards.count)
        currentIndex = 0
        submissionError = nil
        phase = .playing
        persistDraft(hasSubmitted: false)
    }

    func setCurrentGuess(_ value: Int) {
        guard case .playing = phase, currentIndex >= 0 && currentIndex < guesses.count else { return }
        guesses[currentIndex] = min(99, max(1, value))
        submissionError = nil
        persistDraft(hasSubmitted: false)
    }

    func goToPreviousCard() {
        guard case .playing = phase, currentIndex > 0 else { return }
        currentIndex -= 1
        submissionError = nil
        persistDraft(hasSubmitted: false)
    }

    func advanceOrSubmit() async {
        guard case .playing = phase else { return }
        if currentIndex + 1 < cards.count {
            currentIndex += 1
            submissionError = nil
            persistDraft(hasSubmitted: false)
        } else {
            await submitGuesses()
        }
    }

    func submitGuesses() async {
        guard !isSubmitting,
              cards.count == ShowdownRules14919.cardsPerRound,
              guesses.count == ShowdownRules14919.cardsPerRound else { return }

        let cleanedName = Self.resolvedNickname(typedNickname, seatNumber: finishedSeats.count + 1)
        let activeToken = seatToken ?? store.round(code: roundCode)?.seatToken ?? ShowdownLinkStore15350.generatePrivateToken()
        seatToken = activeToken
        // Persist token BEFORE submitting so retries replay cleanly with the exact same seat credential.
        persistDraft(hasSubmitted: false, forcedToken: activeToken)

        isSubmitting = true
        submissionError = nil
        defer { isSubmitting = false }

        do {
            let submission = ShowdownLinkEntrySubmission15350(
                nickname: cleanedName,
                guesses: guesses,
                seatToken: activeToken
            )
            let state = try await service.submitShowdownLinkEntry15350(
                roundCode: roundCode,
                submission: submission
            )
            typedNickname = cleanedName
            applyResultState(state)
            onLocalSubmissionSucceeded?(state)
        } catch let linkError as ShowdownLinkError15350 {
            switch linkError {
            case .expired, .notFound:
                phase = .failed(linkError.errorDescription ?? ShowdownLinkCopy15350.expiredMessage)
            default:
                submissionError = linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage
            }
        } catch {
            submissionError = ShowdownLinkCopy15350.networkErrorMessage
        }
    }

    // MARK: - Rematch

    func startRematch() async {
        guard !isCreatingRematch,
              case .result(let current) = phase else { return }

        if let existingChild = current.rematchRoundCode, !existingChild.isEmpty {
            await loadRound(roundCode: existingChild)
            return
        }
        guard let activeToken = store.seatToken(for: current.roundCode) ?? seatToken else {
            rematchError = ShowdownLinkCopy15350.unavailableMessage
            return
        }

        isCreatingRematch = true
        rematchError = nil
        defer { isCreatingRematch = false }

        do {
            let rematch = try await service.createShowdownLinkRematch15350(
                roundCode: current.roundCode,
                seatToken: activeToken
            )
            await loadRound(roundCode: rematch.roundCode)
        } catch let linkError as ShowdownLinkError15350 {
            rematchError = linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage
        } catch {
            rematchError = ShowdownLinkCopy15350.networkErrorMessage
        }
    }

    // MARK: - Local State

    private static func isNumberedPlayerPlaceholder(_ raw: String) -> Bool {
        let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard lower.hasPrefix("player ") else { return false }
        let suffix = lower.dropFirst("player ".count)
        return !suffix.isEmpty && suffix.allSatisfy(\.isASCII) && suffix.allSatisfy(\.isNumber)
    }

    private static func savedNicknameIsExplicit(_ saved: ShowdownLinkSavedRound15350) -> Bool {
        let trimmed = saved.nickname.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        if let wasAuto = saved.nicknameWasAutomatic {
            return !wasAuto
        }
        // Pre-upgrade records lacked `nicknameWasAutomatic` and saved `"Player N"` after a
        // blank submission; treat legacy numbered placeholders as automatic while keeping
        // genuine chosen names explicit.
        return !isNumberedPlayerPlaceholder(trimmed)
    }

    private func applyResultState(_ state: ShowdownLinkRoundState15350) {
        loadGeneration &+= 1
        isLoadingRound = false
        activeLoadingRoundCode = nil
        roundCode = state.roundCode
        sharePath = state.sharePath
        createdAt = state.createdAt
        expiresAt = state.expiresAt
        cards = state.cards
        finishedSeats = state.seats
        persistDraft(hasSubmitted: true, seatCount: state.seatCount, seatNames: state.seats.map(\.nickname))
        phase = .result(state)
    }

    private func persistDraft(
        hasSubmitted: Bool,
        seatCount: Int? = nil,
        seatNames: [String]? = nil,
        forcedToken: String? = nil
    ) {
        guard !roundCode.isEmpty else { return }
        let existing = store.round(code: roundCode)
        let resolvedToken = forcedToken ?? existing?.seatToken ?? seatToken ?? ShowdownLinkStore15350.generatePrivateToken()
        self.seatToken = resolvedToken
        let record = ShowdownLinkSavedRound15350(
            roundCode: roundCode,
            sharePath: sharePath,
            createKey: createKey,
            seatToken: resolvedToken,
            hasSubmitted: hasSubmitted,
            nickname: (hasSubmitted || hasExplicitNicknameEdit) ? typedNickname : "",
            cards: cards,
            draftGuesses: guesses,
            draftIndex: currentIndex,
            createdAt: createdAt,
            expiresAt: expiresAt,
            lastKnownSeatCount: seatCount ?? existing?.lastKnownSeatCount ?? finishedSeats.count,
            lastKnownSeatNames: seatNames ?? existing?.lastKnownSeatNames ?? finishedSeatNames,
            nicknameWasAutomatic: !hasExplicitNicknameEdit
        )
        store.save(record)
    }
}
