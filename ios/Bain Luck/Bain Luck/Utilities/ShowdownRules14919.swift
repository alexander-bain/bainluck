import Foundation

/// Pure Showdown rules matching `frontend/lib/guess/showdown.ts` (#14919).
/// No UI, no network, no storage.
nonisolated enum ShowdownRules14919 {
    static let cardsPerRound = 10
    static let minimumCardsPerRound = 5
    static let roundLengthOptions = [5, 10, 15]
    static let pureLuck = RodeoRules14919.coinName
    static let pureLuckGuess = 50
    static let maxPlayers = 6
    static let maxNameLength = 12
    static let startingMisses = [4, 7, 9, 11, 13, 16, 19, 23, 28, 34]
    static let startingWeight = 18.0
    static let cardRuleLine = "Closest guess wins each card. Most cards of ten wins (smaller total miss breaks ties)."

    static func availableRoundLengths(bankCount: Int) -> [Int] {
        roundLengthOptions.filter { $0 <= bankCount }
    }

    static func defaultRoundLength(bankCount: Int) -> Int {
        let available = availableRoundLengths(bankCount: bankCount)
        if available.contains(cardsPerRound) {
            return cardsPerRound
        }
        return available.last ?? cardsPerRound
    }

    static func cardWord(_ count: Int) -> String {
        switch count {
        case 5: return "five"
        case 10: return "ten"
        case 15: return "fifteen"
        default: return "\(count)"
        }
    }

    static func cardRuleLine(cardCount: Int) -> String {
        "Closest guess wins each card. Most cards of \(cardWord(cardCount)) wins (smaller total miss breaks ties)."
    }

    /// Seed string for Showdown win-chance simulations, shared across platforms (Call 284).
    static func chanceSeed(roundKey: String, card: Int) -> String {
        "showdown:\(roundKey):\(card)"
    }

    /// Deterministic round identifier built from the round's dealt card IDs with token fallback.
    static func roundKey(cardIds: [String], fallbackId: String = "round") -> String {
        cardIds.isEmpty ? fallbackId : cardIds.joined(separator: ",")
    }

    /// Deterministic PRNG for a given Showdown round and card count (Call 284).
    static func seededChanceRandom(roundKey: String, card: Int) -> () -> Double {
        SeededRandom14919.seeded(chanceSeed(roundKey: roundKey, card: card))
    }

    private static func defaultStateSeed(
        kind: String,
        seats: [ShowdownSeat14919],
        remaining: Int,
        extra: [Int]
    ) -> String {
        let seatPart = seats.map { seat in
            let prefix = seat.isLuck ? "L" : "H"
            let misses = seat.misses.map(String.init).joined(separator: ",")
            return "\(prefix):\(misses)"
        }.joined(separator: "|")
        let extraPart = extra.map(String.init).joined(separator: ",")
        return "showdown:\(kind):\(remaining):\(extraPart):\(seatPart)"
    }

    nonisolated struct CardStanding: Equatable, Sendable {
        let seat: Int
        let name: String
        let isLuck: Bool
        let cardsWon: Int
        let totalMiss: Int
        let average: Double?
        let last: Int?
        let wonLast: Bool
    }

    nonisolated struct PlaceChances: Equatable, Sendable {
        let first: [Double]
        let second: [Double]
    }

    /// Plain integer draw in `0...100` for Pure Luck without reading card answers (Decision 742).
    static func drawPureLuckGuess(random: () -> Double = { Double.random(in: 0..<1) }) -> Int {
        max(0, min(100, Int(floor(random() * 101.0))))
    }

    /// Up-front Pure Luck guesses for a round.
    static func drawPureLuckRound(
        count: Int = cardsPerRound,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        (0..<max(0, count)).map { _ in drawPureLuckGuess(random: random) }
    }

    static func totalMiss(_ misses: [Int]) -> Int {
        misses.reduce(0, +)
    }

    /// Cards won by each seat (closest guess wins the card; ties award 1 to each closest seat).
    static func cardsWonBySeat(_ seats: [ShowdownSeat14919]) -> [Int] {
        guard !seats.isEmpty else { return [] }
        var wins = Array(repeating: 0, count: seats.count)
        let played = seats.map(\.misses.count).min() ?? 0
        for card in 0..<played {
            let best = seats.map { $0.misses[card] }.min() ?? 0
            for seatIndex in 0..<seats.count where seats[seatIndex].misses[card] == best {
                wins[seatIndex] += 1
            }
        }
        return wins
    }

    /// Standings sorted by most cards won, smaller total miss tiebreak, then seat order.
    static func standingsByCards(_ seats: [ShowdownSeat14919]) -> [CardStanding] {
        guard !seats.isEmpty else { return [] }
        let cards = cardsWonBySeat(seats)
        let played = seats.map(\.misses.count).min() ?? 0
        let lastBest = played > 0 ? (seats.map { $0.misses[played - 1] }.min() ?? Int.max) : Int.max
        return seats.enumerated().map { index, seat in
            CardStanding(
                seat: index,
                name: seat.name,
                isLuck: seat.isLuck,
                cardsWon: cards[index],
                totalMiss: totalMiss(seat.misses),
                average: averageMiss(seat.misses),
                last: seat.misses.last,
                wonLast: played > 0 && seat.misses[played - 1] == lastBest
            )
        }
        .sorted { lhs, rhs in
            if seats[lhs.seat].misses.isEmpty || seats[rhs.seat].misses.isEmpty {
                return lhs.seat < rhs.seat
            }
            if lhs.cardsWon != rhs.cardsWon {
                return lhs.cardsWon > rhs.cardsWon
            }
            if lhs.totalMiss != rhs.totalMiss {
                return lhs.totalMiss < rhs.totalMiss
            }
            return lhs.seat < rhs.seat
        }
    }

    private static func topStandingsByCards(_ rows: [CardStanding]) -> [CardStanding] {
        guard let bestCards = rows.map(\.cardsWon).max() else { return [] }
        let atBestCards = rows.filter { $0.cardsWon == bestCards }
        guard let bestMiss = atBestCards.map(\.totalMiss).min() else { return [] }
        return atBestCards.filter { $0.totalMiss == bestMiss }
    }

    /// Everyone holding the top `(cardsWon, smallest totalMiss)` once cards have been played.
    static func winnersByCards(_ seats: [ShowdownSeat14919]) -> [CardStanding] {
        guard !seats.isEmpty, !seats.allSatisfy({ $0.misses.isEmpty }) else { return [] }
        return topStandingsByCards(standingsByCards(seats).filter { !seats[$0.seat].misses.isEmpty })
    }

    /// Best human seat(s) by `(cardsWon, smallest totalMiss)`, shown when Pure Luck takes most cards.
    static func bestHumanByCards(_ seats: [ShowdownSeat14919]) -> [CardStanding] {
        let humans = standingsByCards(seats).filter { !$0.isLuck && !seats[$0.seat].misses.isEmpty }
        return topStandingsByCards(humans)
    }

    static func averageMiss(_ misses: [Int]) -> Double? {
        guard !misses.isEmpty else { return nil }
        let total = misses.reduce(0, +)
        return Double(total) / Double(misses.count)
    }

    static func standingsByAverage(_ seats: [ShowdownSeat14919]) -> [ShowdownStanding14919] {
        seats.enumerated().map { index, seat in
            ShowdownStanding14919(
                seat: index,
                name: seat.name,
                isLuck: seat.isLuck,
                average: averageMiss(seat.misses),
                last: seat.misses.last
            )
        }
        .sorted { lhs, rhs in
            if lhs.average == nil || rhs.average == nil {
                return lhs.seat < rhs.seat
            }
            let lAvg = lhs.average!
            let rAvg = rhs.average!
            if lAvg != rAvg {
                return lAvg < rAvg
            }
            return lhs.seat < rhs.seat
        }
    }

    static func winners(_ seats: [ShowdownSeat14919]) -> [String] {
        let averages = seats.map { averageMiss($0.misses) }
        let played = averages.compactMap { $0 }
        guard let best = played.min() else { return [] }
        return seats.enumerated().compactMap { index, seat in
            guard let avg = averages[index], abs(avg - best) < 1e-9 else { return nil }
            return seat.name
        }
    }

    static func dealRound(
        cards: [RodeoCard14919],
        seenIds: [String],
        priorRoundCards: [RodeoCard14919] = [],
        count: Int = cardsPerRound,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        let clusterById = Dictionary(
            cards.map { ($0.id, $0.dealCluster14919) },
            uniquingKeysWith: { first, _ in first }
        )
        let recentClusters: Set<String>
        let lastRecentCluster: String?
        if !priorRoundCards.isEmpty {
            let tail = priorRoundCards.suffix(RodeoRules14919.spreadNear)
            recentClusters = Set(tail.map(\.dealCluster14919))
            lastRecentCluster = tail.last?.dealCluster14919
        } else {
            let tail = seenIds.suffix(RodeoRules14919.spreadNear)
            recentClusters = Set(tail.compactMap { clusterById[$0] })
            lastRecentCluster = tail.last.flatMap { clusterById[$0] }
        }
        let avoidingFirst = priorRoundCards.last?.id ?? seenIds.last
        return Array(
            RodeoRules14919.dealUnplayedFirst(
                cards: cards,
                playedIds: seenIds,
                avoidingFirst: avoidingFirst,
                initialRecentClusters: recentClusters,
                lastRecentCluster: lastRecentCluster,
                random: random
            ).prefix(max(0, count))
        )
    }

    static func dealRound(
        bankIds: [String],
        seenIds: [String],
        count: Int = cardsPerRound,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        Array(RodeoRules14919.dealUnplayedFirst(bankIds: bankIds, playedIds: seenIds, random: random).prefix(max(0, count)))
    }

    static func unseenCount(bankIds: [String], seenIds: [String]) -> Int {
        let seen = Set(seenIds)
        return bankIds.filter { !seen.contains($0) }.count
    }

    static func luckPool(answers: [Int]) -> [Int] {
        answers.map { abs(pureLuckGuess - $0) }
    }

    static func winChances(
        seats: [ShowdownSeat14919],
        remaining: Int,
        pool: [Int],
        random: (() -> Double)? = nil,
        rounds: Int = 4000
    ) -> [Double] {
        guard !seats.isEmpty else { return [] }
        let rng = random ?? SeededRandom14919.seeded(
            defaultStateSeed(kind: "win", seats: seats, remaining: remaining, extra: pool)
        )
        var wins = Array(repeating: 0.0, count: seats.count)
        let totals = seats.map { $0.misses.reduce(0, +) }
        let plays = remaining == 0 ? 1 : rounds

        @inline(__always)
        func pick(from list: [Int]) -> Int {
            let idx = min(list.count - 1, Int(floor(rng() * Double(list.count))))
            return list[idx]
        }

        for _ in 0..<plays {
            var best = Double.infinity
            var leaders: [Int] = []
            for seatIndex in 0..<seats.count {
                var total = Double(totals[seatIndex])
                let seat = seats[seatIndex]
                let own = seat.misses
                for _ in 0..<remaining {
                    if seat.isLuck {
                        total += pool.isEmpty ? 25.0 : Double(pick(from: pool))
                    } else if own.isEmpty || rng() < startingWeight / (startingWeight + Double(own.count)) {
                        total += Double(pick(from: startingMisses))
                    } else {
                        total += Double(pick(from: own))
                    }
                }
                if total < best - 1e-9 {
                    best = total
                    leaders = [seatIndex]
                } else if abs(total - best) < 1e-9 {
                    leaders.append(seatIndex)
                }
            }
            let share = 1.0 / Double(leaders.count)
            for seatIndex in leaders {
                wins[seatIndex] += share
            }
        }
        // Human seats with the same miss record share identical simulated win odds.
        let peers = Dictionary(grouping: seats.indices.filter { !seats[$0].isLuck }) {
            seats[$0].misses.sorted()
        }
        for group in peers.values where group.count > 1 {
            let share = group.reduce(0.0) { $0 + wins[$1] } / Double(group.count)
            for index in group {
                wins[index] = share
            }
        }
        return wins.map { ($0 / Double(plays)) * 100.0 }
    }

    /// Each seat's chance (percent) of finishing 1st (most cards, smaller total miss tiebreak)
    /// and 2nd under Decision 743: A, drawing Pure Luck's coming cards as plain `0...100`
    /// integers against `answers` (Decision 742).
    static func placeChancesByCards(
        seats: [ShowdownSeat14919],
        remaining: Int,
        answers: [Int],
        random: (() -> Double)? = nil,
        rounds: Int = 4000
    ) -> PlaceChances {
        guard !seats.isEmpty else {
            return PlaceChances(first: [], second: [])
        }
        let rng = random ?? SeededRandom14919.seeded(
            defaultStateSeed(kind: "cards", seats: seats, remaining: remaining, extra: answers)
        )
        var first = Array(repeating: 0.0, count: seats.count)
        var second = Array(repeating: 0.0, count: seats.count)
        let baseCards = cardsWonBySeat(seats)
        let baseTotals = seats.map { totalMiss($0.misses) }
        let plays = remaining == 0 ? 1 : rounds

        @inline(__always)
        func pick(from list: [Int]) -> Int {
            let idx = min(list.count - 1, Int(floor(rng() * Double(list.count))))
            return list[idx]
        }

        for _ in 0..<plays {
            var simCards = baseCards
            var simTotals = baseTotals
            for _ in 0..<remaining {
                let answer = answers.isEmpty ? pureLuckGuess : pick(from: answers)
                var cardMisses = Array(repeating: 0, count: seats.count)
                var bestCardMiss = Int.max
                for seatIndex in 0..<seats.count {
                    let seat = seats[seatIndex]
                    let own = seat.misses
                    let miss: Int
                    if seat.isLuck {
                        miss = abs(drawPureLuckGuess(random: rng) - answer)
                    } else if own.isEmpty || rng() < startingWeight / (startingWeight + Double(own.count)) {
                        miss = pick(from: startingMisses)
                    } else {
                        miss = pick(from: own)
                    }
                    cardMisses[seatIndex] = miss
                    simTotals[seatIndex] += miss
                    if miss < bestCardMiss {
                        bestCardMiss = miss
                    }
                }
                for seatIndex in 0..<seats.count where cardMisses[seatIndex] == bestCardMiss {
                    simCards[seatIndex] += 1
                }
            }

            let maxCards = simCards.max() ?? 0
            let topCardSeats = (0..<seats.count).filter { simCards[$0] == maxCards }
            let bestTopMiss = topCardSeats.map { simTotals[$0] }.min() ?? 0
            let firstGroup = topCardSeats.filter { simTotals[$0] == bestTopMiss }
            let firstShare = 1.0 / Double(firstGroup.count)
            for seatIndex in firstGroup {
                first[seatIndex] += firstShare
            }

            if seats.count >= 2 {
                if firstGroup.count >= 2 {
                    for seatIndex in firstGroup {
                        second[seatIndex] += firstShare
                    }
                } else {
                    let firstSet = Set(firstGroup)
                    let rest = (0..<seats.count).filter { !firstSet.contains($0) }
                    let maxRestCards = rest.map { simCards[$0] }.max() ?? 0
                    let bestRestCards = rest.filter { simCards[$0] == maxRestCards }
                    let minRestMiss = bestRestCards.map { simTotals[$0] }.min() ?? 0
                    let secondGroup = bestRestCards.filter { simTotals[$0] == minRestMiss }
                    let secondShare = 1.0 / Double(secondGroup.count)
                    for seatIndex in secondGroup {
                        second[seatIndex] += secondShare
                    }
                }
            }
        }

        // Human seats with identical cards won and miss history share identical odds.
        let peers = Dictionary(grouping: seats.indices.filter { !seats[$0].isLuck }) {
            let misses = seats[$0].misses.sorted().map(String.init).joined(separator: ",")
            return "\(baseCards[$0]):\(misses)"
        }
        for group in peers.values where group.count > 1 {
            let firstShare = group.reduce(0.0) { $0 + first[$1] } / Double(group.count)
            let secondShare = group.reduce(0.0) { $0 + second[$1] } / Double(group.count)
            for index in group {
                first[index] = firstShare
                second[index] = secondShare
            }
        }

        return PlaceChances(
            first: first.map { ($0 / Double(plays)) * 100.0 },
            second: second.map { ($0 / Double(plays)) * 100.0 }
        )
    }

    static func shownChance(percent: Double, cardsRemain: Bool) -> Int {
        let rounded = Int(RodeoRules14919.jsRound(percent))
        return cardsRemain ? min(99, max(1, rounded)) : rounded
    }

    static func tableNames(_ typedNames: [String]) -> [String] {
        var taken: Set<String> = [pureLuck.lowercased()]
        return typedNames.enumerated().map { index, typed in
            let name = seatName(typed, seat: index)
            var label = name
            var suffix = 2
            while !taken.insert(label.lowercased()).inserted {
                let ending = " (\(suffix))"
                label = String(name.prefix(maxNameLength - ending.count)) + ending
                suffix += 1
            }
            return label
        }
    }

    /// Round all seats onto one 100-point board, preserving `1...99` bounds while cards remain.
    /// Call 292: equal-chance ties at the largest remainder keep the same displayed number unless
    /// enough spare points remain for each tied seat, leaving the sum at 99 or 101 instead of splitting them.
    static func displayedChances(_ chances: [Double], cardsRemain: Bool) -> [Int] {
        guard !chances.isEmpty else { return [] }
        let minimum = cardsRemain ? 1 : 0
        let maximum = cardsRemain ? 99 : 100
        var shown = chances.map { shownChance(percent: $0, cardsRemain: cardsRemain) }
        var difference = 100 - shown.reduce(0, +)
        while difference != 0 && shown.count > 1 {
            let step = difference > 0 ? 1 : -1
            var bestIndices: [Int] = []
            var bestScore = -Double.infinity
            for index in 0..<shown.count {
                let candidate = shown[index] + step
                if candidate < minimum || candidate > maximum { continue }
                let score = Double(step) * (chances[index] - Double(shown[index]))
                if bestIndices.isEmpty || score > bestScore + 1e-9 {
                    bestScore = score
                    bestIndices = [index]
                } else if abs(score - bestScore) <= 1e-9 {
                    bestIndices.append(index)
                }
            }
            guard !bestIndices.isEmpty else { break }
            let sameChance = bestIndices.filter { abs(chances[$0] - chances[bestIndices[0]]) <= 1e-9 }
            if sameChance.count > 1 {
                guard sameChance.count <= abs(difference) else { break }
                for index in sameChance {
                    shown[index] += step
                    difference -= step
                }
                continue
            }
            let chosen = bestIndices[0]
            shown[chosen] += step
            difference -= step
        }
        return shown
    }

    static func seatName(_ typed: String, seat: Int) -> String {
        let trimmedOuter = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        let clipped = String(trimmedOuter.prefix(maxNameLength))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return clipped.isEmpty ? "Player \(seat + 1)" : clipped
    }
}
