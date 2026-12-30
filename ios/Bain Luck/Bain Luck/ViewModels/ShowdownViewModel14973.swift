import Combine
import Foundation

/// On-device store for cards already dealt across Rodeo and Showdown (#14964, #14973),
/// so starting a new round deals unseen cards first.
nonisolated struct ShowdownSeenStore14973 {
    static let defaultKey = "bl_14919_seen_card_ids"
    static let maxRetainedIds = 300

    private let defaults: UserDefaults
    private let key: String
    private let roundKey: String

    init(defaults: UserDefaults = .standard, key: String = ShowdownSeenStore14973.defaultKey) {
        self.defaults = defaults
        self.key = key
        let owner = GroupingMachineryGate12288.activeUser.map { String($0.id) } ?? "guest"
        self.roundKey = key + ".showdown." + owner
    }

    fileprivate var savedDeck: SavedShowdownDeck14973? {
        get { defaults.data(forKey: roundKey + ".deck").flatMap { try? JSONDecoder().decode(SavedShowdownDeck14973.self, from: $0) } }
        nonmutating set { defaults.set(newValue.flatMap { try? JSONEncoder().encode($0) }, forKey: roundKey + ".deck") }
    }

    fileprivate var savedRound: SavedShowdownRound14973? {
        get { defaults.data(forKey: roundKey + ".round").flatMap { try? JSONDecoder().decode(SavedShowdownRound14973.self, from: $0) } }
        nonmutating set { defaults.set(newValue.flatMap { try? JSONEncoder().encode($0) }, forKey: roundKey + ".round") }
    }

    func loadSeenIds() -> [String] {
        defaults.stringArray(forKey: key) ?? []
    }

    @discardableResult
    func appendSeenIds(_ newIds: [String]) -> [String] {
        var existing = loadSeenIds()
        var seenSet = Set(existing)
        for id in newIds where !id.isEmpty && !seenSet.contains(id) {
            existing.append(id)
            seenSet.insert(id)
        }
        if existing.count > Self.maxRetainedIds {
            existing = Array(existing.suffix(Self.maxRetainedIds))
        }
        defaults.set(existing, forKey: key)
        return existing
    }
}

/// Saves the dealt deck once; slider and reveal updates only rewrite the small round record.
private nonisolated struct SavedShowdownDeck14973: Codable {
    let id: UUID
    let bank: [RodeoCard14919]
    let positions: [Int]
    let readAt: String?
}

private nonisolated struct SavedShowdownRound14973: Codable {
    let deckID: UUID
    let names: [String]
    let seats: [ShowdownSeat14919]
    let luckGuesses: [Int]
    let index: Int
    let guesses: [Int]
    let history: [[Double]]
    let secondHistory: [[Double]]
    let revealed: Bool
}

/// View model for native Oddly Fun Showdown (`#14973`, `#14919`).
/// Uses `ShowdownRules14919` + `RodeoRules14919` + `GET /api/guess/rodeo/cards`.
final class ShowdownViewModel14973: ObservableObject {
    enum Phase: Equatable {
        case loading
        case failed(String)
        case setup
        case guess
        case reveal
        case final
    }

    static let defaultMonteCarloRounds = 4000

    typealias CardsFetcher = @Sendable () async throws -> RodeoCardsResponse14919
    typealias RandomSource = () -> Double

    @Published private(set) var phase: Phase
    @Published private(set) var bank: [RodeoCard14919]
    @Published private(set) var selectedCardCount: Int
    @Published var typedNames: [String]
    @Published private(set) var seats: [ShowdownSeat14919]
    @Published private(set) var cards: [RodeoCard14919]
    @Published private(set) var currentIndex: Int
    @Published private(set) var guesses: [Int]
    @Published private(set) var luckGuesses: [Int]
    @Published private(set) var history: [[Double]]
    @Published private(set) var secondHistory: [[Double]]
    @Published private(set) var seenIds: [String]
    @Published private(set) var readAt: String?
    @Published private(set) var activeLinkRoundVM: ShowdownLinkRoundViewModel15350?
    @Published private(set) var savedLinkRounds: [ShowdownLinkSavedRound15350]
    @Published private(set) var isStartingLinkRound = false
    @Published private(set) var linkFallbackNotice: String?

    private let cardsFetcher: CardsFetcher
    private let randomSource: RandomSource
    private let winChanceRounds: Int
    private let seenStore: ShowdownSeenStore14973
    private let linkService: any ShowdownLinkRoundServiceProtocol15350
    private let linkStore: ShowdownLinkStore15350
    private var pendingLinkCreateKey = UUID().uuidString
    private var isLoading = false
    private var roundID: UUID?

    init(
        cardsFetcher: @escaping CardsFetcher = { try await APIClient.shared.fetchRodeoCards14919() },
        randomSource: @escaping RandomSource = { Double.random(in: 0..<1) },
        winChanceRounds: Int = ShowdownViewModel14973.defaultMonteCarloRounds,
        seenStore: ShowdownSeenStore14973 = ShowdownSeenStore14973(),
        linkService: any ShowdownLinkRoundServiceProtocol15350 = APIClient.shared,
        linkStore: ShowdownLinkStore15350 = ShowdownLinkStore15350(),
        initialBank: [RodeoCard14919]? = nil,
        initialPhase: Phase? = nil,
        initialReadAt: String? = nil
    ) {
        self.cardsFetcher = cardsFetcher
        self.randomSource = randomSource
        self.winChanceRounds = winChanceRounds
        self.seenStore = seenStore
        self.linkService = linkService
        self.linkStore = linkStore
        let sanitizedInitialBank = initialBank.map(RodeoRules14919.sanitizedCards)
        let resolvedInitialBank = sanitizedInitialBank ?? []
        self.bank = resolvedInitialBank
        self.selectedCardCount = ShowdownRules14919.defaultRoundLength(bankCount: resolvedInitialBank.count)
        self.readAt = initialReadAt
        self.typedNames = ["", ""]
        self.seats = []
        self.cards = []
        self.currentIndex = 0
        self.guesses = []
        self.luckGuesses = []
        self.history = []
        self.secondHistory = []
        self.seenIds = seenStore.loadSeenIds()
        self.savedLinkRounds = linkStore.allRounds()
        if let initialPhase {
            self.phase = initialPhase
        } else if let sanitizedInitialBank, sanitizedInitialBank.count >= ShowdownRules14919.minimumCardsPerRound {
            self.phase = .setup
        } else if sanitizedInitialBank != nil {
            self.phase = .failed(ShowdownCopy14973.notEnoughCardsMessage)
        } else {
            self.phase = .loading
            restoreRound()
        }
    }

    private func restoreRound() {
        guard let state = seenStore.savedRound,
              let deck = seenStore.savedDeck,
              state.deckID == deck.id,
              (1...ShowdownRules14919.maxPlayers).contains(state.names.count),
              state.seats.count == state.names.count + 1,
              state.guesses.count == state.names.count,
              ShowdownRules14919.roundLengthOptions.contains(deck.positions.count),
              state.luckGuesses.count == deck.positions.count,
              deck.positions.indices.contains(state.index),
              deck.positions.allSatisfy(deck.bank.indices.contains),
              state.history.count == state.index + (state.revealed ? 2 : 1),
              state.secondHistory.count == state.history.count,
              state.history.allSatisfy({ $0.count == state.seats.count }),
              state.secondHistory.allSatisfy({ $0.count == state.seats.count }) else {
            return
        }

        let savedCount = deck.positions.count
        let validBank = RodeoRules14919.sanitizedCards(deck.bank)
        let rawCards = deck.positions.map { deck.bank[$0] }
        let protectedEnd = state.revealed ? (state.index + 1) : state.index

        // If an already-revealed card lacked readable words, drop the corrupted saved round.
        for idx in 0..<protectedEnd {
            guard RodeoRules14919.hasReadableWords(rawCards[idx].prompt) else {
                clearRound()
                bank = validBank
                syncSelectedCardCountToBank()
                if validBank.count >= ShowdownRules14919.minimumCardsPerRound {
                    readAt = deck.readAt
                    phase = .setup
                }
                return
            }
        }

        var usedIds = Set(
            rawCards.compactMap { RodeoRules14919.hasReadableWords($0.prompt) ? $0.id : nil }
        )
        var resolvedCards: [RodeoCard14919] = []
        resolvedCards.reserveCapacity(savedCount)
        var droppedAny = false

        for slot in 0..<savedCount {
            if let clean = RodeoRules14919.sanitizedCard(rawCards[slot]) {
                resolvedCards.append(clean)
            } else {
                droppedAny = true
                let candidateIndices = RodeoRules14919.dealUnplayedFirst(
                    cards: validBank,
                    playedIds: seenIds + Array(usedIds),
                    random: randomSource
                )
                guard let replacement = candidateIndices
                    .compactMap({ ($0 >= 0 && $0 < validBank.count) ? validBank[$0] : nil })
                    .first(where: { !usedIds.contains($0.id) })
                else {
                    clearRound()
                    bank = validBank
                    syncSelectedCardCountToBank()
                    if validBank.count >= ShowdownRules14919.minimumCardsPerRound {
                        readAt = deck.readAt
                        phase = .setup
                    }
                    return
                }
                usedIds.insert(replacement.id)
                resolvedCards.append(replacement)
            }
        }

        var repairedBank = validBank
        var repairedPositions: [Int] = []
        repairedPositions.reserveCapacity(savedCount)
        for card in resolvedCards {
            if let existingIndex = repairedBank.firstIndex(where: { $0.id == card.id }) {
                repairedPositions.append(existingIndex)
            } else {
                repairedPositions.append(repairedBank.count)
                repairedBank.append(card)
            }
        }

        roundID = deck.id
        bank = repairedBank
        selectedCardCount = savedCount
        readAt = deck.readAt
        cards = resolvedCards
        typedNames = state.names
        seats = state.seats
        luckGuesses = state.luckGuesses
        currentIndex = state.index
        guesses = state.guesses
        history = state.history
        secondHistory = state.secondHistory
        phase = state.revealed ? .reveal : .guess

        if droppedAny {
            if !state.revealed {
                seenIds = seenStore.appendSeenIds([resolvedCards[state.index].id])
            }
            seenStore.savedDeck = SavedShowdownDeck14973(
                id: deck.id,
                bank: repairedBank,
                positions: repairedPositions,
                readAt: deck.readAt
            )
            saveRound()
        }
    }

    private func saveRound() {
        guard let roundID, phase == .guess || phase == .reveal else { return }
        seenStore.savedRound = SavedShowdownRound14973(
            deckID: roundID,
            names: typedNames,
            seats: seats,
            luckGuesses: luckGuesses,
            index: currentIndex,
            guesses: guesses,
            history: history,
            secondHistory: secondHistory,
            revealed: phase == .reveal
        )
    }

    private func clearRound() {
        roundID = nil
        seenStore.savedRound = nil
        seenStore.savedDeck = nil
    }

    // MARK: - Derived State

    var currentCard: RodeoCard14919? {
        guard currentIndex >= 0 && currentIndex < cards.count else { return nil }
        return cards[currentIndex]
    }

    var humanPlayerCount: Int {
        seats.filter { !$0.isLuck }.count
    }

    var bankAnswers: [Int] {
        bank.map(\.answer)
    }

    var currentLuckGuess: Int {
        guard currentIndex >= 0 && currentIndex < luckGuesses.count else {
            return ShowdownRules14919.pureLuckGuess
        }
        return luckGuesses[currentIndex]
    }

    var luckPool: [Int] {
        ShowdownRules14919.luckPool(answers: bank.map(\.answer))
    }

    var standingsRows: [ShowdownStanding14919] {
        ShowdownRules14919.standingsByAverage(seats)
    }

    var cardStandings: [ShowdownRules14919.CardStanding] {
        ShowdownRules14919.standingsByCards(seats)
    }

    var latestChances: [Double] {
        history.last ?? []
    }

    var previousChances: [Double]? {
        history.count > 1 ? history[history.count - 2] : nil
    }

    var latestSecondChances: [Double] {
        secondHistory.last ?? []
    }

    var previousSecondChances: [Double]? {
        secondHistory.count > 1 ? secondHistory[secondHistory.count - 2] : nil
    }

    var availableCardCounts: [Int] {
        ShowdownRules14919.availableRoundLengths(bankCount: bank.count)
    }

    var activeRoundCardCount: Int {
        switch phase {
        case .guess, .reveal, .final:
            return cards.isEmpty ? selectedCardCount : cards.count
        case .loading, .failed, .setup:
            return selectedCardCount
        }
    }

    var cardsRemainForBoard: Bool {
        phase == .guess || currentIndex + 1 < activeRoundCardCount
    }

    var showSecondChanceColumn: Bool {
        cardsRemainForBoard && seats.count >= 3
    }

    var showBoardInPlay: Bool {
        phase == .guess || phase == .reveal
    }

    var saidGuessesBySeat: [Int]? {
        guard phase == .reveal, seats.count > 0 else { return nil }
        return seats.enumerated().map { index, seat in
            if seat.isLuck {
                return currentLuckGuess
            }
            return index < guesses.count ? guesses[index] : ShowdownRules14919.pureLuckGuess
        }
    }

    var roundWinners: [String] {
        ShowdownRules14919.winners(seats)
    }

    var endChartModel: ShowdownWinChanceChartModel15315? {
        guard phase == .final else { return nil }
        return ShowdownWinChanceChartModel15315.build(seats: seats, history: history)
    }

    var cardWinners: [ShowdownRules14919.CardStanding] {
        ShowdownRules14919.winnersByCards(seats)
    }

    var bestHumanStandings: [ShowdownRules14919.CardStanding] {
        ShowdownRules14919.bestHumanByCards(seats)
    }

    var pureLuckTookMostCards: Bool {
        guard phase == .final, !seats.isEmpty else { return false }
        let topCards = ShowdownRules14919.cardsWonBySeat(seats).max() ?? 0
        return cardStandings.first(where: \.isLuck)?.cardsWon == topCards
    }

    var finalPureLuckPose: PureLuckPose716A {
        guard let luck = cardStandings.first(where: \.isLuck),
              let bestHuman = cardStandings.first(where: { !$0.isLuck }) else {
            return .idle
        }
        return PureLuckPose716A.showdownFinalResultPose(
            playerCardsWon: bestHuman.cardsWon,
            playerTotalMiss: bestHuman.totalMiss,
            pureLuckCardsWon: luck.cardsWon,
            pureLuckTotalMiss: luck.totalMiss
        )
    }

    var standingsPureLuckPose: PureLuckPose716A {
        switch phase {
        case .guess:
            return .picking
        case .reveal:
            return (cardStandings.first(where: \.isLuck)?.wonLast == true) ? .right : .wrong
        case .final:
            return finalPureLuckPose
        case .setup, .loading, .failed:
            return .idle
        }
    }

    var winningAverageMiss: Double? {
        standingsRows.first?.average
    }

    var hasTenUnseenAfterRound: Bool {
        ShowdownRules14919.unseenCount(bankIds: bank.map(\.id), seenIds: seenIds) >= ShowdownRules14919.cardsPerRound
    }

    var hasEnoughUnseenAfterRound: Bool {
        ShowdownRules14919.unseenCount(bankIds: bank.map(\.id), seenIds: seenIds) >= selectedCardCount
    }

    var canAddPlayer: Bool {
        typedNames.count < ShowdownRules14919.maxPlayers
    }

    var canRemovePlayer: Bool {
        typedNames.count > 1
    }

    var numbersReadLine: String? {
        RodeoRules14919.numbersReadSentence(readAt)
    }

    func guessValue(forSeat seatIndex: Int) -> Int {
        guard seatIndex >= 0 && seatIndex < guesses.count else {
            return ShowdownRules14919.pureLuckGuess
        }
        return guesses[seatIndex]
    }

    func displayedChance(forSeat seatIndex: Int) -> Int? {
        guard seatIndex >= 0 && seatIndex < latestChances.count else { return nil }
        return ShowdownRules14919.displayedChances(latestChances, cardsRemain: cardsRemainForBoard)[seatIndex]
    }

    func displayedSecondChance(forSeat seatIndex: Int) -> Int? {
        guard seatIndex >= 0 && seatIndex < latestSecondChances.count else { return nil }
        return ShowdownRules14919.displayedChances(latestSecondChances, cardsRemain: cardsRemainForBoard)[seatIndex]
    }

    /// Returns each seat's signed point change since the previous card (`current - prior`),
    /// or `nil` before the first card is revealed (`Call 284`).
    func chanceDelta(forSeat seatIndex: Int) -> Int? {
        Self.delta(latest: latestChances, previous: previousChances, cardsRemain: cardsRemainForBoard, seatIndex: seatIndex)
    }

    func secondChanceDelta(forSeat seatIndex: Int) -> Int? {
        Self.delta(latest: latestSecondChances, previous: previousSecondChances, cardsRemain: cardsRemainForBoard, seatIndex: seatIndex)
    }

    private static func delta(latest: [Double], previous: [Double]?, cardsRemain: Bool, seatIndex: Int) -> Int? {
        guard let before = previous,
              seatIndex >= 0,
              seatIndex < latest.count,
              seatIndex < before.count else {
            return nil
        }
        let current = ShowdownRules14919.displayedChances(latest, cardsRemain: cardsRemain)[seatIndex]
        let prior = ShowdownRules14919.displayedChances(before, cardsRemain: true)[seatIndex]
        return current - prior
    }

    // MARK: - Bank Loading

    @MainActor
    func loadIfNeeded() async {
        if bank.count >= ShowdownRules14919.minimumCardsPerRound {
            syncSelectedCardCountToBank()
            if case .loading = phase {
                phase = .setup
            }
            return
        }
        await loadBank()
    }

    @MainActor
    func loadBank() async {
        guard !isLoading else { return }
        isLoading = true
        phase = .loading
        defer { isLoading = false }

        do {
            let response = try await cardsFetcher()
            let validCards = RodeoRules14919.sanitizedCards(response.cards)
            guard validCards.count >= ShowdownRules14919.minimumCardsPerRound else {
                phase = .failed(ShowdownCopy14973.notEnoughCardsMessage)
                return
            }
            bank = validCards
            syncSelectedCardCountToBank()
            readAt = response.readAt
            phase = .setup
        } catch {
            let message = (error as? LocalizedError)?.errorDescription ?? ShowdownCopy14973.loadErrorFallback
            phase = .failed(message)
        }
    }

    // MARK: - Setup Actions

    func selectCardCount(_ count: Int) {
        guard availableCardCounts.contains(count) else { return }
        selectedCardCount = count
    }

    private func syncSelectedCardCountToBank() {
        let available = availableCardCounts
        if !available.contains(selectedCardCount) {
            selectedCardCount = ShowdownRules14919.defaultRoundLength(bankCount: bank.count)
        }
    }

    func addPlayer() {
        guard canAddPlayer else { return }
        typedNames.append("")
    }

    func removeLastPlayer() {
        guard canRemovePlayer else { return }
        typedNames.removeLast()
    }

    func updateTypedName(at index: Int, value: String) {
        guard index >= 0 && index < typedNames.count else { return }
        typedNames[index] = String(value.prefix(ShowdownRules14919.maxNameLength))
    }

    // MARK: - Gameplay Actions

    func startRound(cardCount: Int? = nil, preserveLinkFallbackNotice: Bool = false) {
        let requestedCount = cardCount ?? selectedCardCount
        let count: Int
        if availableCardCounts.contains(requestedCount) {
            count = requestedCount
        } else {
            count = ShowdownRules14919.defaultRoundLength(bankCount: bank.count)
        }
        guard count >= ShowdownRules14919.minimumCardsPerRound, bank.count >= count else { return }
        if !preserveLinkFallbackNotice {
            linkFallbackNotice = nil
        }
        selectedCardCount = count

        let resolvedNames = ShowdownRules14919.tableNames(typedNames)
        var freshSeats = resolvedNames.map {
            ShowdownSeat14919(name: $0, misses: [], isLuck: false)
        }
        freshSeats.append(ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [], isLuck: true))

        let dealtIndices = ShowdownRules14919.dealRound(
            cards: bank,
            seenIds: seenIds,
            priorRoundCards: cards,
            count: count,
            random: randomSource
        )
        let dealtCards = dealtIndices.compactMap { idx in
            (idx >= 0 && idx < bank.count) ? bank[idx] : nil
        }
        guard dealtCards.count == count else { return }

        let drawnLuck = ShowdownRules14919.drawPureLuckRound(
            count: count,
            random: randomSource
        )
        seenIds = seenStore.appendSeenIds([dealtCards[0].id])
        seats = freshSeats
        cards = dealtCards
        luckGuesses = drawnLuck
        currentIndex = 0
        guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: resolvedNames.count)
        let newRoundID = UUID()
        roundID = newRoundID
        let roundKey = ShowdownRules14919.roundKey(
            cardIds: dealtCards.map(\.id),
            fallbackId: newRoundID.uuidString
        )
        let initial = ShowdownRules14919.placeChancesByCards(
            seats: freshSeats,
            remaining: count,
            answers: bankAnswers,
            random: ShowdownRules14919.seededChanceRandom(roundKey: roundKey, card: 0),
            rounds: winChanceRounds
        )
        history = [initial.first]
        secondHistory = [initial.second]
        phase = .guess
        seenStore.savedDeck = SavedShowdownDeck14973(
            id: newRoundID,
            bank: bank,
            positions: dealtIndices,
            readAt: readAt
        )
        saveRound()
    }

    func setGuess(_ value: Int, forSeat seatIndex: Int) {
        guard phase == .guess, seatIndex >= 0 && seatIndex < guesses.count else { return }
        guesses[seatIndex] = min(99, max(1, value))
        saveRound()
    }

    func revealCurrentCard() {
        guard phase == .guess, let card = currentCard else { return }
        let luckGuess = currentLuckGuess
        let updatedSeats: [ShowdownSeat14919] = seats.enumerated().map { seatIndex, seat in
            let guess = seat.isLuck
                ? luckGuess
                : (seatIndex < guesses.count ? guesses[seatIndex] : ShowdownRules14919.pureLuckGuess)
            let miss = RodeoRules14919.missOf(answer: card.answer, guess: guess)
            return ShowdownSeat14919(
                name: seat.name,
                misses: seat.misses + [miss],
                isLuck: seat.isLuck
            )
        }
        seats = updatedSeats
        let remaining = max(0, activeRoundCardCount - (currentIndex + 1))
        let roundKey = ShowdownRules14919.roundKey(
            cardIds: cards.map(\.id),
            fallbackId: roundID?.uuidString ?? "round"
        )
        let nextChances = ShowdownRules14919.placeChancesByCards(
            seats: updatedSeats,
            remaining: remaining,
            answers: bankAnswers,
            random: ShowdownRules14919.seededChanceRandom(roundKey: roundKey, card: currentIndex + 1),
            rounds: winChanceRounds
        )
        history.append(nextChances.first)
        secondHistory.append(nextChances.second)
        phase = .reveal
        saveRound()
    }

    func advanceAfterReveal() {
        guard phase == .reveal else { return }
        if currentIndex + 1 < activeRoundCardCount {
            currentIndex += 1
            seenIds = seenStore.appendSeenIds([cards[currentIndex].id])
            guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: humanPlayerCount)
            phase = .guess
            saveRound()
        } else {
            phase = .final
            clearRound()
        }
    }

    func quitRound() {
        guard phase == .guess || phase == .reveal else { return }
        clearRound()
        seats = []
        cards = []
        currentIndex = 0
        guesses = []
        luckGuesses = []
        history = []
        secondHistory = []
        linkFallbackNotice = nil
        syncSelectedCardCountToBank()
        refreshSavedLinkRounds()
        phase = .setup
    }

    func returnToSetup() {
        clearRound()
        linkFallbackNotice = nil
        syncSelectedCardCountToBank()
        refreshSavedLinkRounds()
        phase = .setup
    }

    @MainActor
    func refreshSavedLinkRounds() {
        savedLinkRounds = linkStore.allRounds()
    }

    /// Asks the server for a stored link round (`POST /api/guess/showdown/rounds`).
    /// Under Call 273, if the server refuses (`429`, `503`) or is unreachable,
    /// deals locally on this phone with no share button.
    @MainActor
    func startLinkRound() async {
        guard !isStartingLinkRound else { return }
        isStartingLinkRound = true
        linkFallbackNotice = nil
        defer { isStartingLinkRound = false }

        do {
            let created = try await linkService.createShowdownLinkRound15350(createKey: pendingLinkCreateKey)
            guard created.cards.count == ShowdownRules14919.cardsPerRound,
                  created.cards.allSatisfy({ RodeoRules14919.hasReadableWords($0.prompt) }) else {
                throw ShowdownLinkError15350.unavailable(nil)
            }
            let usedCreateKey = pendingLinkCreateKey
            pendingLinkCreateKey = UUID().uuidString
            let setupName = (typedNames.first ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let linkVM = ShowdownLinkRoundViewModel15350(
                preloadedCreation: created,
                initialNickname: setupName,
                isExplicitInitialNickname: !setupName.isEmpty,
                initialCreateKey: usedCreateKey,
                service: linkService,
                store: linkStore
            )
            activeLinkRoundVM = linkVM
            refreshSavedLinkRounds()
        } catch {
            pendingLinkCreateKey = UUID().uuidString
            if bank.count >= ShowdownRules14919.cardsPerRound {
                linkFallbackNotice = ShowdownLinkCopy15350.linkFallbackToLocalNote
                startRound(cardCount: ShowdownRules14919.cardsPerRound, preserveLinkFallbackNotice: true)
            } else {
                await loadBank()
                if bank.count >= ShowdownRules14919.cardsPerRound {
                    linkFallbackNotice = ShowdownLinkCopy15350.linkFallbackToLocalNote
                    startRound(cardCount: ShowdownRules14919.cardsPerRound, preserveLinkFallbackNotice: true)
                } else if phase == .setup {
                    linkFallbackNotice = ShowdownLinkCopy15350.linkShortBankUnavailableNote
                }
            }
        }
    }

    @MainActor
    func openSavedLinkRound(roundCode: String) {
        let setupName = (typedNames.first ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        activeLinkRoundVM = ShowdownLinkRoundViewModel15350(
            roundCode: roundCode,
            initialNickname: setupName,
            isExplicitInitialNickname: !setupName.isEmpty,
            service: linkService,
            store: linkStore
        )
    }

    @MainActor
    func closeLinkRound() {
        activeLinkRoundVM = nil
        refreshSavedLinkRounds()
    }
}
