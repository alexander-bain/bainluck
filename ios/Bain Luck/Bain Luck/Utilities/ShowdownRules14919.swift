import Foundation

/// Pure Showdown rules matching `frontend/lib/guess/showdown.ts` (#14919).
/// No UI, no network, no storage.
nonisolated enum ShowdownRules14919 {
    static let cardsPerRound = 10
    static let pureLuck = RodeoRules14919.coinName
    static let pureLuckGuess = 50
    static let defaultSliderGuess = 50
    static let maxPlayers = 6
    static let maxNameLength = 12
    static let startingMisses = [4, 7, 9, 11, 13, 16, 19, 23, 28, 34]
    static let startingWeight = 3.0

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
        bankIds: [String],
        seenIds: [String],
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        Array(RodeoRules14919.dealUnplayedFirst(bankIds: bankIds, playedIds: seenIds, random: random).prefix(cardsPerRound))
    }

    static func unseenCount(bankIds: [String], seenIds: [String]) -> Int {
        let seen = Set(seenIds)
        return bankIds.filter { !seen.contains($0) }.count
    }

    static func luckPool(answers: [Int]) -> [Int] {
        answers.map { abs(pureLuckGuess - $0) }
    }

    /// Plain draw in `0...100` for Pure Luck without reading any card answer (#15315 Step 4 / Decision 742).
    static func drawPureLuckGuess(random: () -> Double = { Double.random(in: 0..<1) }) -> Int {
        min(100, max(0, Int(floor(random() * 101.0))))
    }

    /// Pre-draws Pure Luck's guesses for a round up front without reading card answers (#15315 Step 4).
    static func drawPureLuckRound(
        count: Int = cardsPerRound,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        (0..<max(0, count)).map { _ in drawPureLuckGuess(random: random) }
    }

    private static func simulateWinChances(
        seats: [ShowdownSeat14919],
        remaining: Int,
        nextLuckMiss: () -> Double,
        random: () -> Double,
        rounds: Int
    ) -> [Double] {
        guard !seats.isEmpty else { return [] }
        var wins = Array(repeating: 0.0, count: seats.count)
        let totals = seats.map { $0.misses.reduce(0, +) }
        let plays = remaining == 0 ? 1 : rounds

        @inline(__always)
        func pick(from list: [Int]) -> Int {
            let idx = min(list.count - 1, Int(floor(random() * Double(list.count))))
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
                        total += nextLuckMiss()
                    } else if own.isEmpty || random() < startingWeight / (startingWeight + Double(own.count)) {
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
        return wins.map { ($0 / Double(plays)) * 100.0 }
    }

    static func winChances(
        seats: [ShowdownSeat14919],
        remaining: Int,
        pool: [Int],
        random: () -> Double = { Double.random(in: 0..<1) },
        rounds: Int = 4000
    ) -> [Double] {
        simulateWinChances(
            seats: seats,
            remaining: remaining,
            nextLuckMiss: {
                guard !pool.isEmpty else { return 25.0 }
                let idx = min(pool.count - 1, Int(floor(random() * Double(pool.count))))
                return Double(pool[idx])
            },
            random: random,
            rounds: rounds
        )
    }

    /// Simulates win chances when Pure Luck draws a plain `0...100` integer for each remaining card
    /// against an answer drawn from `answers` (#15315 Step 4 / Decision 742).
    static func winChancesPlainDraw(
        seats: [ShowdownSeat14919],
        remaining: Int,
        answers: [Int],
        random: () -> Double = { Double.random(in: 0..<1) },
        rounds: Int = 4000
    ) -> [Double] {
        simulateWinChances(
            seats: seats,
            remaining: remaining,
            nextLuckMiss: {
                let answer: Int
                if answers.isEmpty {
                    answer = drawPureLuckGuess(random: random)
                } else {
                    let idx = min(answers.count - 1, Int(floor(random() * Double(answers.count))))
                    answer = answers[idx]
                }
                return Double(abs(drawPureLuckGuess(random: random) - answer))
            },
            random: random,
            rounds: rounds
        )
    }

    static func shownChance(percent: Double, cardsRemain: Bool) -> Int {
        let rounded = Int(RodeoRules14919.jsRound(percent))
        return cardsRemain ? min(99, max(1, rounded)) : rounded
    }

    static func seatName(_ typed: String, seat: Int) -> String {
        let trimmedOuter = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        let clipped = String(trimmedOuter.prefix(maxNameLength))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return clipped.isEmpty ? "Player \(seat + 1)" : clipped
    }
}
