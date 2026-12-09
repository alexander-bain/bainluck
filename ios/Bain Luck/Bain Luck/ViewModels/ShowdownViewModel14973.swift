import Combine
import Foundation

/// On-device store for cards already dealt across Rodeo and Showdown (#14964, #14973),
/// so starting a new round deals unseen cards first.
nonisolated struct ShowdownSeenStore14973 {
    static let defaultKey = "bl_14919_seen_card_ids"
    static let maxRetainedIds = 300

    private let defaults: UserDefaults
    private let key: String

    init(defaults: UserDefaults = .standard, key: String = ShowdownSeenStore14973.defaultKey) {
        self.defaults = defaults
        self.key = key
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

    static let minChanceChangeShown = 3
    static let defaultMonteCarloRounds = 4000

    typealias CardsFetcher = @Sendable () async throws -> RodeoCardsResponse14919
    typealias RandomSource = () -> Double

    @Published private(set) var phase: Phase
    @Published private(set) var bank: [RodeoCard14919]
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

    private let cardsFetcher: CardsFetcher
    private let randomSource: RandomSource
    private let winChanceRounds: Int
    private let seenStore: ShowdownSeenStore14973
    private var isLoading = false

    init(
        cardsFetcher: @escaping CardsFetcher = { try await APIClient.shared.fetchRodeoCards14919() },
        randomSource: @escaping RandomSource = { Double.random(in: 0..<1) },
        winChanceRounds: Int = ShowdownViewModel14973.defaultMonteCarloRounds,
        seenStore: ShowdownSeenStore14973 = ShowdownSeenStore14973(),
        initialBank: [RodeoCard14919]? = nil,
        initialPhase: Phase? = nil,
        initialReadAt: String? = nil
    ) {
        self.cardsFetcher = cardsFetcher
        self.randomSource = randomSource
        self.winChanceRounds = winChanceRounds
        self.seenStore = seenStore
        self.bank = initialBank ?? []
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
        if let initialPhase {
            self.phase = initialPhase
        } else if let initialBank, initialBank.count >= ShowdownRules14919.cardsPerRound {
            self.phase = .setup
        } else {
            self.phase = .loading
        }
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

    var cardsRemainForBoard: Bool {
        phase == .guess || currentIndex + 1 < ShowdownRules14919.cardsPerRound
    }

    var showSecondChanceColumn: Bool {
        cardsRemainForBoard && seats.count >= 3
    }

    var showBoardInPlay: Bool {
        phase == .reveal || (phase == .guess && currentIndex > 0)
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

    var winningAverageMiss: Double? {
        standingsRows.first?.average
    }

    var hasTenUnseenAfterRound: Bool {
        ShowdownRules14919.unseenCount(bankIds: bank.map(\.id), seenIds: seenIds) >= ShowdownRules14919.cardsPerRound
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
        return ShowdownRules14919.shownChance(
            percent: latestChances[seatIndex],
            cardsRemain: cardsRemainForBoard
        )
    }

    func displayedSecondChance(forSeat seatIndex: Int) -> Int? {
        guard seatIndex >= 0 && seatIndex < latestSecondChances.count else { return nil }
        return ShowdownRules14919.shownChance(
            percent: latestSecondChances[seatIndex],
            cardsRemain: cardsRemainForBoard
        )
    }

    /// Returns rounded point delta (`>= 3` up or `<= -3` down), or `nil` when smaller than `minChanceChangeShown`.
    func chanceDelta(forSeat seatIndex: Int) -> Int? {
        Self.delta(latest: latestChances, previous: previousChances, seatIndex: seatIndex)
    }

    func secondChanceDelta(forSeat seatIndex: Int) -> Int? {
        Self.delta(latest: latestSecondChances, previous: previousSecondChances, seatIndex: seatIndex)
    }

    private static func delta(latest: [Double], previous: [Double]?, seatIndex: Int) -> Int? {
        guard let before = previous,
              seatIndex >= 0,
              seatIndex < latest.count,
              seatIndex < before.count else {
            return nil
        }
        let value = Int(RodeoRules14919.jsRound(latest[seatIndex] - before[seatIndex]))
        guard abs(value) >= Self.minChanceChangeShown else { return nil }
        return value
    }

    // MARK: - Bank Loading

    @MainActor
    func loadIfNeeded() async {
        if bank.count >= ShowdownRules14919.cardsPerRound {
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
            guard response.cards.count >= ShowdownRules14919.cardsPerRound else {
                phase = .failed(ShowdownCopy14973.notEnoughCardsMessage)
                return
            }
            bank = response.cards
            readAt = response.readAt
            phase = .setup
        } catch {
            let message = (error as? LocalizedError)?.errorDescription ?? ShowdownCopy14973.loadErrorFallback
            phase = .failed(message)
        }
    }

    // MARK: - Setup Actions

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

    func startRound() {
        guard bank.count >= ShowdownRules14919.cardsPerRound else { return }
        let resolvedNames = typedNames.enumerated().map { idx, typed in
            ShowdownRules14919.seatName(typed, seat: idx)
        }
        var freshSeats = resolvedNames.map {
            ShowdownSeat14919(name: $0, misses: [], isLuck: false)
        }
        freshSeats.append(ShowdownSeat14919(name: ShowdownRules14919.pureLuck, misses: [], isLuck: true))

        let bankIds = bank.map(\.id)
        let dealtIndices = ShowdownRules14919.dealRound(
            bankIds: bankIds,
            seenIds: seenIds,
            random: randomSource
        )
        let dealtCards = dealtIndices.compactMap { idx in
            (idx >= 0 && idx < bank.count) ? bank[idx] : nil
        }
        guard dealtCards.count == ShowdownRules14919.cardsPerRound else { return }

        let drawnLuck = ShowdownRules14919.drawPureLuckRound(
            count: ShowdownRules14919.cardsPerRound,
            random: randomSource
        )
        seenIds = seenStore.appendSeenIds(dealtCards.map(\.id))
        seats = freshSeats
        cards = dealtCards
        luckGuesses = drawnLuck
        currentIndex = 0
        guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: resolvedNames.count)
        let initial = ShowdownRules14919.placeChancesByCards(
            seats: freshSeats,
            remaining: ShowdownRules14919.cardsPerRound,
            answers: bankAnswers,
            random: randomSource,
            rounds: winChanceRounds
        )
        history = [initial.first]
        secondHistory = [initial.second]
        phase = .guess
    }

    func setGuess(_ value: Int, forSeat seatIndex: Int) {
        guard phase == .guess, seatIndex >= 0 && seatIndex < guesses.count else { return }
        guesses[seatIndex] = min(99, max(1, value))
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
        let remaining = max(0, ShowdownRules14919.cardsPerRound - (currentIndex + 1))
        let nextChances = ShowdownRules14919.placeChancesByCards(
            seats: updatedSeats,
            remaining: remaining,
            answers: bankAnswers,
            random: randomSource,
            rounds: winChanceRounds
        )
        history.append(nextChances.first)
        secondHistory.append(nextChances.second)
        phase = .reveal
    }

    func advanceAfterReveal() {
        guard phase == .reveal else { return }
        if currentIndex + 1 < ShowdownRules14919.cardsPerRound {
            currentIndex += 1
            guesses = Array(repeating: ShowdownRules14919.pureLuckGuess, count: humanPlayerCount)
            phase = .guess
        } else {
            phase = .final
        }
    }

    func returnToSetup() {
        phase = .setup
    }
}
