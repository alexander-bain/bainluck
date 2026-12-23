import Combine
import Foundation

nonisolated struct RodeoSavedReveal14973: Codable, Equatable, Sendable {
    let card: RodeoCard14919
    let run: Int
    let readAt: String?
}

nonisolated struct RodeoSavedProgress14973: Codable, Equatable, Sendable {
    let plays: [RodeoPlay14919]
    let best: Int
    var reveal: RodeoSavedReveal14973?
    var currentRun: Int? = nil
}

/// On-device Rodeo progress store (`plays` capped to `RodeoRules14919.keptPlays`, plus `best`),
/// separate from shared seen-card tracking (`ShowdownSeenStore14973`).
nonisolated struct RodeoProgressStore14973: Sendable {
    static let defaultKey = "bl_14919_rodeo_progress_v1"

    private let defaults: UserDefaults
    private let key: String

    init(defaults: UserDefaults = .standard, key: String = RodeoProgressStore14973.defaultKey) {
        self.defaults = defaults
        self.key = key
    }

    func load() -> RodeoSavedProgress14973 {
        guard let data = defaults.data(forKey: key),
              let decoded = try? JSONDecoder().decode(RodeoSavedProgress14973.self, from: data) else {
            return RodeoSavedProgress14973(plays: [], best: 0)
        }
        return RodeoSavedProgress14973(
            plays: Array(decoded.plays.suffix(RodeoRules14919.keptPlays)),
            best: max(0, decoded.best),
            reveal: decoded.reveal,
            currentRun: decoded.currentRun.map { max(0, $0) }
        )
    }

    func save(
        plays: [RodeoPlay14919],
        best: Int,
        reveal: RodeoSavedReveal14973? = nil,
        currentRun: Int? = nil
    ) {
        let payload = RodeoSavedProgress14973(
            plays: Array(plays.suffix(RodeoRules14919.keptPlays)),
            best: max(0, best),
            reveal: reveal,
            currentRun: currentRun
        )
        guard let encoded = try? JSONEncoder().encode(payload) else { return }
        defaults.set(encoded, forKey: key)
    }

    fileprivate func loadDraft() -> RodeoDraft14973? {
        guard let data = defaults.data(forKey: key + ".draft") else { return nil }
        return try? JSONDecoder().decode(RodeoDraft14973.self, from: data)
    }

    fileprivate func saveDraft(card: RodeoCard14919, guess: Int) {
        guard let data = try? JSONEncoder().encode(RodeoDraft14973(card: card, guess: guess)) else { return }
        defaults.set(data, forKey: key + ".draft")
    }

    fileprivate func clearDraft() {
        defaults.removeObject(forKey: key + ".draft")
    }

    func clear() {
        defaults.removeObject(forKey: key)
        clearDraft()
    }
}

private nonisolated struct RodeoDraft14973: Codable {
    let card: RodeoCard14919
    let guess: Int
}

nonisolated enum RodeoPhase14973: Equatable, Sendable {
    case loading
    case failed(String)
    case guess
    case reveal
}

/// View model for native Oddly Fun Rodeo (`#14973`, `#14919`).
/// Uses `RodeoRules14919`, `GET /api/guess/rodeo/cards`, and shares `ShowdownSeenStore14973`
/// (`bl_14919_seen_card_ids`) with Showdown so neither game deals cards the player just saw.
final class RodeoViewModel14973: ObservableObject {
    typealias CardsFetcher = @Sendable () async throws -> RodeoCardsResponse14919
    typealias RandomSource = @Sendable () -> Double

    @Published private(set) var phase: RodeoPhase14973
    @Published private(set) var bank: [RodeoCard14919]
    @Published private(set) var order: [Int]
    @Published private(set) var position: Int
    @Published private(set) var plays: [RodeoPlay14919]
    @Published private(set) var best: Int
    @Published private(set) var run: Int
    @Published var guess: Int
    @Published private(set) var readAt: String?

    private let cardsFetcher: CardsFetcher
    private let progressStore: RodeoProgressStore14973
    private let seenStore: ShowdownSeenStore14973
    private let randomSource: RandomSource
    private var seenIds: [String]
    private var isLoading = false
    private var restoredReveal: RodeoSavedReveal14973?

    init(
        cardsFetcher: @escaping CardsFetcher = { try await APIClient.shared.fetchRodeoCards14919(limit: 200) },
        progressStore: RodeoProgressStore14973 = RodeoProgressStore14973(),
        seenStore: ShowdownSeenStore14973 = ShowdownSeenStore14973(),
        randomSource: @escaping RandomSource = { Double.random(in: 0..<1) },
        initialBank: [RodeoCard14919]? = nil,
        initialPhase: RodeoPhase14973? = nil,
        initialGuess: Int = RodeoRules14919.sliderStart,
        initialReadAt: String? = nil
    ) {
        self.cardsFetcher = cardsFetcher
        self.progressStore = progressStore
        self.seenStore = seenStore
        self.randomSource = randomSource

        let saved = progressStore.load()
        let loadedSeenIds = seenStore.loadSeenIds()
        self.plays = saved.plays
        self.seenIds = loadedSeenIds
        self.position = 0
        self.guess = min(99, max(1, initialGuess))
        self.readAt = initialReadAt

        if let initialBank {
            let cleanBank = RodeoRules14919.sanitizedCards(initialBank)
            if !cleanBank.isEmpty {
                let resumed = RodeoRules14919.resumeRodeo(
                    plays: saved.plays,
                    savedBest: saved.best,
                    cards: cleanBank,
                    random: randomSource,
                    alsoSeenIds: loadedSeenIds
                )
                self.bank = cleanBank
                self.order = resumed.order
                self.run = saved.currentRun ?? resumed.run
                self.best = resumed.best
                self.phase = initialPhase ?? .guess
            } else {
                self.bank = []
                self.order = []
                self.run = saved.currentRun ?? RodeoRules14919.currentRun(saved.plays)
                self.best = max(saved.best, RodeoRules14919.currentRun(saved.plays))
                self.phase = initialPhase ?? .failed(RodeoCopy14973.notEnoughCardsMessage)
            }
        } else {
            self.bank = []
            self.order = []
            self.run = saved.currentRun ?? RodeoRules14919.currentRun(saved.plays)
            self.best = max(saved.best, RodeoRules14919.currentRun(saved.plays))
            self.phase = initialPhase ?? .loading
        }
        if initialPhase == nil, let reveal = saved.reveal, let play = saved.plays.last,
           reveal.card.id == play.cardId, reveal.card.answer == play.answer,
           let cleanRevealCard = RodeoRules14919.sanitizedCard(reveal.card) {
            restoredReveal = RodeoSavedReveal14973(
                card: cleanRevealCard,
                run: reveal.run,
                readAt: reveal.readAt
            )
            run = reveal.run
            guess = play.guess
            phase = .reveal
        } else {
            if initialPhase == nil, saved.reveal != nil {
                progressStore.save(plays: saved.plays, best: saved.best, reveal: nil, currentRun: saved.currentRun)
            }
            if phase == .guess {
                restoreOrBeginDraft()
            }
        }
    }

    private func restoreOrBeginDraft() {
        if let draft = progressStore.loadDraft() {
            if RodeoRules14919.hasReadableWords(draft.card.prompt),
               (1...99).contains(draft.guess),
               let next = order.firstIndex(where: { bank[$0].id == draft.card.id && bank[$0].answer == draft.card.answer }) {
                order.swapAt(0, next)
                guess = draft.guess
            } else {
                progressStore.clearDraft()
            }
        }
        if let currentCard {
            progressStore.saveDraft(card: currentCard, guess: guess)
        }
    }

    // MARK: - Derived State

    var currentCard: RodeoCard14919? {
        if phase == .reveal, let restoredReveal {
            return restoredReveal.card
        }
        guard !bank.isEmpty, !order.isEmpty else { return nil }
        let idx = order[position % order.count]
        guard idx >= 0 && idx < bank.count else { return nil }
        return bank[idx]
    }

    var lastPlay: RodeoPlay14919? {
        guard phase == .reveal else { return nil }
        return plays.last
    }

    var lastMiss: Int? {
        lastPlay.map(RodeoRules14919.missOf)
    }

    var isSafeReveal: Bool {
        lastMiss.map(RodeoRules14919.isSafe) ?? false
    }

    var handicapScore: Double? {
        RodeoRules14919.handicap(plays)
    }

    var yardstickLine: String? {
        RodeoRules14919.yardstickLine(plays)
    }

    var topicLines: [RodeoTopicLine14919] {
        RodeoRules14919.byTopic(Array(plays.suffix(RodeoRules14919.handicapCards)))
    }

    var insightLines: [String] {
        RodeoRules14919.insightLines(Array(plays.suffix(RodeoRules14919.handicapCards)))
    }

    var countedCards: Int {
        min(RodeoRules14919.handicapCards, plays.count)
    }

    var numbersReadLine: String? {
        RodeoRules14919.numbersReadSentence(restoredReveal == nil ? readAt : restoredReveal?.readAt)
    }

    // MARK: - Bank Loading

    @MainActor
    func loadIfNeeded() async {
        if restoredReveal != nil { return }
        if !bank.isEmpty {
            if case .loading = phase {
                phase = .guess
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
            guard !validCards.isEmpty else {
                phase = .failed(RodeoCopy14973.notEnoughCardsMessage)
                return
            }
            if let last = plays.last, validCards.allSatisfy({ $0.id == last.cardId }) {
                phase = .failed(RodeoCopy14973.noNewCardMessage)
                return
            }
            seenIds = seenStore.loadSeenIds()
            let resumed = RodeoRules14919.resumeRodeo(
                plays: plays,
                savedBest: best,
                cards: validCards,
                random: randomSource,
                alsoSeenIds: seenIds
            )
            bank = validCards
            readAt = response.readAt
            order = resumed.order
            position = 0
            run = progressStore.load().currentRun ?? resumed.run
            best = resumed.best
            guess = RodeoRules14919.sliderStart
            phase = .guess
            restoreOrBeginDraft()
        } catch {
            let message = (error as? LocalizedError)?.errorDescription ?? RodeoCopy14973.loadErrorFallback
            phase = .failed(message)
        }
    }

    // MARK: - Gameplay Actions

    func recordShownCard(_ id: String) {
        guard !seenIds.contains(id) else { return }
        seenIds = seenStore.appendSeenIds([id])
    }

    func setGuess(_ value: Int) {
        guard phase == .guess else { return }
        let next = min(99, max(1, value))
        guard guess != next, let currentCard else { return }
        guess = next
        progressStore.saveDraft(card: currentCard, guess: next)
    }

    func lockGuess() {
        guard phase == .guess, let card = currentCard else { return }
        let clampedGuess = min(99, max(1, guess))
        guess = clampedGuess
        let play = RodeoPlay14919(
            cardId: card.id,
            topic: card.topic,
            answer: card.answer,
            guess: clampedGuess
        )
        let miss = RodeoRules14919.missOf(play)
        let safe = RodeoRules14919.isSafe(miss)
        let nextPlays = Array((plays + [play]).suffix(RodeoRules14919.keptPlays))
        let nextRun = safe ? run + 1 : run
        let nextBest = max(best, nextRun)

        plays = nextPlays
        run = nextRun
        best = nextBest
        phase = .reveal
        progressStore.clearDraft()
        // Preserve zeroed currentRun when a miss ended the run, even while reveal displays the finished count.
        progressStore.save(
            plays: nextPlays,
            best: nextBest,
            reveal: RodeoSavedReveal14973(card: card, run: nextRun, readAt: readAt),
            currentRun: safe ? nextRun : 0
        )
        recordShownCard(card.id)
    }

    func advanceToNextCard() {
        guard phase == .reveal else { return }
        if !isSafeReveal {
            run = 0
        }
        progressStore.save(plays: plays, best: best, currentRun: isSafeReveal ? run : 0)
        if restoredReveal != nil {
            startAfterRestoredReveal()
            return
        }
        if let previous = currentCard, bank.allSatisfy({ $0.id == previous.id }) {
            phase = .failed(RodeoCopy14973.noNewCardMessage)
            return
        }
        let nextPosition = position + 1
        if !order.isEmpty && nextPosition % order.count == 0 {
            seenIds = seenStore.loadSeenIds()
            let tailClusters = Set(order.suffix(RodeoRules14919.spreadNear).compactMap {
                ($0 >= 0 && $0 < bank.count) ? bank[$0].dealCluster14919 : nil
            })
            order = RodeoRules14919.dealUnplayedFirst(
                cards: bank,
                playedIds: plays.map(\.cardId) + seenIds,
                avoidingFirst: currentCard?.id,
                initialRecentClusters: tailClusters,
                lastRecentCluster: currentCard?.dealCluster14919,
                random: randomSource
            )
        }
        position = nextPosition
        guess = RodeoRules14919.sliderStart
        phase = .guess
        if let currentCard {
            progressStore.saveDraft(card: currentCard, guess: guess)
        }
    }

    private func startAfterRestoredReveal() {
        restoredReveal = nil
        position = 0
        guess = RodeoRules14919.sliderStart
        if bank.isEmpty {
            phase = .loading
            Task { await loadIfNeeded() }
        } else {
            phase = .guess
            if let currentCard {
                progressStore.saveDraft(card: currentCard, guess: guess)
            }
        }
    }

    func startOver() {
        progressStore.clear()
        plays = []
        best = 0
        run = 0
        if restoredReveal != nil {
            startAfterRestoredReveal()
            return
        }
        if case .reveal = phase {
            if !order.isEmpty {
                let nextPosition = position + 1
                if nextPosition % order.count == 0 {
                    seenIds = seenStore.loadSeenIds()
                    let tailClusters = Set(order.suffix(RodeoRules14919.spreadNear).compactMap {
                        ($0 >= 0 && $0 < bank.count) ? bank[$0].dealCluster14919 : nil
                    })
                    order = RodeoRules14919.dealUnplayedFirst(
                        cards: bank,
                        playedIds: seenIds,
                        avoidingFirst: currentCard?.id,
                        initialRecentClusters: tailClusters,
                        lastRecentCluster: currentCard?.dealCluster14919,
                        random: randomSource
                    )
                }
                position = nextPosition
            }
            phase = .guess
        }
        guess = RodeoRules14919.sliderStart
        if phase == .guess, let currentCard {
            progressStore.saveDraft(card: currentCard, guess: guess)
        }
    }
}
