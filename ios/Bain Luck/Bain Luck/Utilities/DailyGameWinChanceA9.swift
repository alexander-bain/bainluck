import CryptoKit
import Foundation

/// Live running scoreboard shown during play in the Daily Game (`#14822` Row A9 / Decision `670: A`).
nonisolated struct DailyGameInPlayScoreboardA9: Equatable, Sendable {
    let completedCount: Int
    let totalCount: Int
    let playerPoints: Int
    let pureLuckPoints: Int
    let winChance: Double?
    let winChanceLabel: String?

    var cardsRemaining: Int {
        max(0, totalCount - completedCount)
    }
}

/// Port of `frontend/lib/guess/winChance.ts` + `seeded`/`coinGuess` from `frontend/lib/guess/engine.ts` (`429: A`, `430: A`).
///
/// Produces bit-identical PRNG draws and Monte Carlo win probabilities to the website so both surfaces
/// agree on every card and every guess sequence.
nonisolated enum DailyGameWinChanceA9 {
    static let runs = 1500
    static let ownAfter = 24
    static let coinName = "Pure Luck"

    private static let twoSeed = [
        DailyGameScoring12619.twoWayTapPoints,
        DailyGameScoring12619.twoWayTapPoints,
        DailyGameScoring12619.twoWayTapPoints,
        0,
        0,
    ]
    private static let fourSeed = [
        DailyGameScoring12619.fourWayTapPoints,
        DailyGameScoring12619.fourWayTapPoints,
        0,
        0,
        0,
    ]
    private static let sliderSeed = [0, 0, 0, 1, 4, 7, 9, 11, 13, 16]

    /// Mirrors `AT_RANDOM`: what each sort of card pays Pure Luck, which picks at random.
    private static let twoAtRandom = [DailyGameScoring12619.twoWayTapPoints, 0]
    private static let fourAtRandom = [DailyGameScoring12619.fourWayTapPoints, 0, 0, 0]
    private static let sliderAtRandom = (0...100).map { max(0, DailyGameScoring12619.fullSliderPoints - abs($0 - 50)) }

    enum CardSort: Equatable, Sendable, CaseIterable {
        case two
        case four
        case slider
    }

    enum EntryOrigin: Equatable, Sendable {
        case here
        case server
        case link
        case house
    }

    struct PlayerEntry: Equatable, Sendable {
        let name: String
        let guesses: [Int?]
        let from: EntryOrigin

        init(name: String, guesses: [Int?], from: EntryOrigin = .here) {
            self.name = name
            self.guesses = guesses
            self.from = from
        }
    }

    static func sortOf(_ card: DailyGameCard12619) -> CardSort {
        if !DailyGameScoring12619.isTap(card) {
            return .slider
        }
        return DailyGameScoring12619.optionCount(card) <= 2 ? .two : .four
    }

    /// Mirrors `seeded` in `frontend/lib/guess/engine.ts:151-165` using 32-bit wrapping arithmetic.
    static func seeded(_ seed: String) -> () -> Double {
        SeededRandom14919.seeded(seed)
    }

    /// Mirrors backend `guess_daily._seeded_rng` (first 4 SHA-256 bytes, big-endian, into Mulberry32).
    static func coinSeeded(_ seed: String) -> () -> Double {
        let digest = Array(SHA256.hash(data: Data(seed.utf8)))
        var a = (UInt32(digest[0]) << 24)
            | (UInt32(digest[1]) << 16)
            | (UInt32(digest[2]) << 8)
            | UInt32(digest[3])
        return {
            a = a &+ UInt32(0x6d2b79f5)
            var t = a
            t = (t ^ (t >> 15)) &* (t | 1)
            t ^= t &+ ((t ^ (t >> 7)) &* (t | 61))
            let out = t ^ (t >> 14)
            return Double(out) / 4294967296.0
        }
    }

    /// Mirrors server `_slider_middle_guess` (`guess_daily.py`) and `coinGuess` slider fallback.
    static func coinSliderStartGuess(for card: DailyGameCard12619) -> Int {
        switch card.kind {
        case .chance:
            return 50
        case .count:
            return max(0, (card.maxCount ?? 0) / 2)
        case .duo:
            return 50 * DailyGameScoring12619.duoBase + 50
        case .side, .versus, .four, .leader:
            return 0
        }
    }

    /// Mirrors `coinGuess` in `frontend/lib/guess/engine.ts` (`Call 212`: `coinTaps` + `coinSliders`).
    static func coinGuess(pack: DailyGamePack12619, index: Int) -> Int {
        guard pack.cards.indices.contains(index) else { return 0 }
        let card = pack.cards[index]
        if !DailyGameScoring12619.isTap(card) {
            if let sliders = pack.coinSliders,
               sliders.indices.contains(index),
               let drawn = sliders[index],
               DailyGameScoring12619.isValidGuess(card, guess: drawn) {
                return drawn
            }
            return coinSliderStartGuess(for: card)
        }
        if let taps = pack.coinTaps,
           taps.indices.contains(index),
           let drawn = taps[index],
           DailyGameScoring12619.isValidGuess(card, guess: drawn) {
            return drawn
        }
        let count = max(1, DailyGameScoring12619.optionCount(card))
        let seedBase = !pack.code.isEmpty ? pack.code : pack.id
        let cardKey = !card.id.isEmpty ? card.id : String(index)
        let draw = coinSeeded("\(seedBase):coin:\(cardKey)")()
        return Int(floor(draw * Double(count))) % count
    }

    static func coinEntry(for pack: DailyGamePack12619) -> PlayerEntry {
        PlayerEntry(
            name: coinName,
            guesses: pack.cards.indices.map { coinGuess(pack: pack, index: $0) },
            from: .house
        )
    }

    static func totalPoints(pack: DailyGamePack12619, guesses: [Int?], upTo: Int? = nil) -> Int {
        let limit = max(0, min(upTo ?? pack.cards.count, min(pack.cards.count, guesses.count)))
        var total = 0
        for index in 0..<limit {
            total += DailyGameScoring12619.pointsFor(pack.cards[index], guess: guesses[index])
        }
        return total
    }

    /// Mirrors `winChances` in `frontend/lib/guess/winChance.ts`.
    static func winChances(pack: DailyGamePack12619, entries: [PlayerEntry], upTo: Int) -> [Double] {
        let count = entries.count
        if count == 0 { return [] }
        if count == 1 { return [1.0] }

        let cards = pack.cards
        let total = cards.count
        let done = max(0, min(upTo, total))
        let isLuck = entries.map { $0.from == .house }
        if done == 0, !isLuck.contains(true) {
            return Array(repeating: 1.0 / Double(count), count: count)
        }

        struct OwnBySort {
            var two: [Int] = []
            var four: [Int] = []
            var slider: [Int] = []

            subscript(_ sort: CardSort) -> [Int] {
                get {
                    switch sort {
                    case .two: return two
                    case .four: return four
                    case .slider: return slider
                    }
                }
                set {
                    switch sort {
                    case .two: two = newValue
                    case .four: four = newValue
                    case .slider: slider = newValue
                    }
                }
            }
        }

        var own = Array(repeating: OwnBySort(), count: count)
        for p in 0..<count {
            let entry = entries[p]
            for i in 0..<done {
                guard i < entry.guesses.count, let guess = entry.guesses[i] else { continue }
                let card = cards[i]
                let sort = sortOf(card)
                own[p][sort].append(DailyGameScoring12619.pointsFor(card, guess: guess))
            }
        }

        let banked: [Int] = own.map { by in
            by.two.reduce(0, +) + by.four.reduce(0, +) + by.slider.reduce(0, +)
        }

        var tableTwo: [Int] = []
        var tableFour: [Int] = []
        var tableSlider: [Int] = []
        for (p, by) in own.enumerated() where !isLuck[p] {
            tableTwo.append(contentsOf: by.two)
            tableFour.append(contentsOf: by.four)
            tableSlider.append(contentsOf: by.slider)
        }
        tableTwo.append(contentsOf: twoSeed)
        tableFour.append(contentsOf: fourSeed)
        tableSlider.append(contentsOf: sliderSeed)

        func tablePool(for sort: CardSort) -> [Int] {
            switch sort {
            case .two: return tableTwo
            case .four: return tableFour
            case .slider: return tableSlider
            }
        }

        func atRandom(for sort: CardSort) -> [Int] {
            switch sort {
            case .two: return twoAtRandom
            case .four: return fourAtRandom
            case .slider: return sliderAtRandom
            }
        }

        let still = cards.dropFirst(done).map(sortOf)
        let remaining = still.count
        let open: [[Bool]] = entries.map { entry in
            (0..<remaining).map { k in
                if entry.from != .link { return true }
                let idx = done + k
                return idx < entry.guesses.count && entry.guesses[idx] != nil
            }
        }

        let random = seeded("\(pack.code):win:\(done):\(count)")
        var wins = Array(repeating: 0.0, count: count)

        for _ in 0..<runs {
            var best = -1
            var leaders: [Int] = []
            for p in 0..<count {
                var score = banked[p]
                for k in 0..<remaining {
                    guard open[p][k] else { continue }
                    let sort = still[k]
                    let mine = own[p][sort]
                    let from: [Int]
                    if isLuck[p] {
                        from = atRandom(for: sort)
                    } else if !mine.isEmpty {
                        let useMine = Double(mine.count) / Double(mine.count + ownAfter)
                        from = random() < useMine ? mine : tablePool(for: sort)
                    } else {
                        from = tablePool(for: sort)
                    }
                    let idx = Int(floor(random() * Double(from.count)))
                    score += from[idx]
                }
                if score > best {
                    best = score
                    leaders = [p]
                } else if score == best {
                    leaders.append(p)
                }
            }
            if !leaders.isEmpty {
                let share = 1.0 / Double(leaders.count)
                for p in leaders {
                    wins[p] += share
                }
            }
        }

        let chances = wins.map { $0 / Double(runs) }
        guard done == 0 else { return chances }
        // Before any card, people are exactly level with each other. Pure Luck is not.
        let people = chances.indices.filter { !isLuck[$0] }
        let each = people.reduce(0.0) { $0 + chances[$1] } / Double(people.count)
        return chances.indices.map { isLuck[$0] ? chances[$0] : each }
    }

    /// Formats a winning probability for display while cards remain (`<1% chance to win` .. `99%+ chance to win`).
    /// Never emits `0%` or `100%` when called for an in-play estimate.
    static func formatChance(_ value: Double) -> String {
        if value >= 0.995 {
            return "99%+ chance to win"
        }
        if value < 0.005 {
            return "<1% chance to win"
        }
        let rounded = Int((value * 100.0).rounded(.toNearestOrAwayFromZero))
        return "\(rounded)% chance to win"
    }

    /// Builds the live in-play scoreboard comparing the solo player against Pure Luck after `completedCount` cards.
    static func inPlayScoreboard(
        pack: DailyGamePack12619,
        playerAnswers: [Int?],
        completedCount rawCompletedCount: Int,
        playerName: String = "You"
    ) -> DailyGameInPlayScoreboardA9? {
        let total = pack.cards.count
        let done = max(0, min(rawCompletedCount, total))
        guard done > 0, total > 0 else { return nil }

        let paddedPlayer: [Int?] = (0..<total).map { index in
            index < playerAnswers.count ? playerAnswers[index] : nil
        }
        let playerEntry = PlayerEntry(name: playerName, guesses: paddedPlayer, from: .here)
        let coin = coinEntry(for: pack)

        let playerPoints = totalPoints(pack: pack, guesses: playerEntry.guesses, upTo: done)
        let pureLuckPoints = totalPoints(pack: pack, guesses: coin.guesses, upTo: done)

        let chance: Double?
        if done < total {
            chance = winChances(pack: pack, entries: [playerEntry, coin], upTo: done).first
        } else {
            chance = nil
        }

        return DailyGameInPlayScoreboardA9(
            completedCount: done,
            totalCount: total,
            playerPoints: playerPoints,
            pureLuckPoints: pureLuckPoints,
            winChance: chance,
            winChanceLabel: chance.map(formatChance)
        )
    }
}
