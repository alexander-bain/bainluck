import Foundation

/// Rule that produced a Daily Game result line, matching `RoastLine.rule` in `frontend/lib/guess/types.ts`.
nonisolated enum DailyGameRoastRule14803: String, Equatable, Sendable {
    case far
    case flip
    case exact
    case coin
    case allHigh = "allhigh"
    case allLow = "alllow"
    case hot
}

/// Structured result line + rule + subject player names, matching `RoastLine` in `frontend/lib/guess/types.ts`.
nonisolated struct DailyGameRoastLine14803: Equatable, Sendable {
    let text: String
    let rule: DailyGameRoastRule14803
    let names: [String]
}

extension DailyGameRoast14803 {

    static let hotLineTemplate = "{n} {has} been the closest three cards running. Somebody check {n}’s phone."
    static let allHighLineText = "Every one of you guessed too high. In this room, everything happens."
    static let allLowLineText = "Every one of you guessed too low. According to this room, nothing ever happens."
    static let coinLineTemplate = "Pure Luck beat {n} on that one. It was not even listening."

    static func isTableLine(_ line: DailyGameRoastLine14803?) -> Bool {
        guard let line else { return false }
        switch line.rule {
        case .coin, .allHigh, .allLow, .hot:
            return true
        case .far, .flip, .exact:
            return false
        }
    }

    /// Mirrors `startGuess` / slider portion of `coinGuess` in `frontend/lib/guess/engine.ts`.
    static func coinStartGuess(for card: DailyGameCard12619) -> Int? {
        if DailyGameScoring12619.isTap(card) {
            return nil
        }
        switch card.kind {
        case .chance:
            return 50
        case .count:
            return Int((Double(card.maxCount ?? 0) / 2.0).rounded(.toNearestOrAwayFromZero))
        case .duo:
            return 50 * DailyGameScoring12619.duoBase + 50
        case .side, .versus, .four, .leader:
            return nil
        }
    }

    /// Mirrors `coinEntry(pack).guesses` for slider & tap cards in `frontend/lib/guess/engine.ts`.
    static func coinGuesses(for pack: DailyGamePack12619) -> [Int?] {
        pack.cards.enumerated().map { index, card in
            if DailyGameScoring12619.isTap(card) {
                guard let taps = pack.coinTaps, taps.indices.contains(index) else { return nil }
                return taps[index]
            }
            return coinStartGuess(for: card)
        }
    }

    /// Evaluates the single result line for `pack.cards[index]`, matching `roastFor` in `frontend/lib/guess/roast.ts` (ruling 429: A):
    /// 1. Tap cards never earn a line.
    /// 2. Individual lines (`exactLine` -> `farLine`) run first.
    /// 3. When nobody earned an individual line and `!previousWasTable`, evaluates `tableLine`:
    ///    - `coin`: Pure Luck beats the best human scorer by at least 5 points;
    ///    - `allhigh` / `alllow`: 2+ humans on a `chance` card are all >= 5 pp high or all >= 5 pp low;
    ///    - `hot`: on `index >= 2` with 2+ humans, one player was uniquely closest on 3 consecutive cards (`index - 2 ..< index + 1`).
    static func roastFor(
        pack: DailyGamePack12619,
        index: Int,
        players: [DailyGameRoastPlayer14803],
        coinGuesses: [Int?]?,
        previousWasTable: Bool
    ) -> DailyGameRoastLine14803? {
        guard pack.cards.indices.contains(index) else { return nil }
        let card = pack.cards[index]
        guard !DailyGameScoring12619.isTap(card) else { return nil }

        let humans = players.filter {
            $0.name.trimmingCharacters(in: .whitespacesAndNewlines).caseInsensitiveCompare(coinName) != .orderedSame
        }
        guard !humans.isEmpty else { return nil }

        let cleanedNames = humans.map { DailyGameChallengeLink639A.cleanNickname($0.name) ?? "You" }
        let spoken = spokenNames(cleanedNames)
        let normalizedHumans = zip(cleanedNames, humans).map { cleanName, player in
            DailyGameRoastPlayer14803(name: cleanName, guesses: player.guesses)
        }

        struct Slot {
            let name: String
            let said: String
            let guess: Int
            let points: Int
        }

        var slots: [Slot] = []
        for (i, player) in normalizedHumans.enumerated() {
            guard index < player.guesses.count,
                  let guess = player.guesses[index],
                  DailyGameScoring12619.isValidGuess(card, guess: guess) else {
                continue
            }
            let cleanName = cleanedNames[i]
            let saidName = spoken[cleanName] ?? cleanName
            slots.append(
                Slot(
                    name: cleanName,
                    said: saidName,
                    guess: guess,
                    points: DailyGameScoring12619.pointsFor(card, guess: guess)
                )
            )
        }
        guard !slots.isEmpty else { return nil }

        if let ownText = renderLine(for: card, cardIndex: index, players: normalizedHumans) {
            let lineRuleAndNames = ownRuleAndNames(
                for: card,
                slots: slots.map { ($0.name, $0.guess) }
            )
            return DailyGameRoastLine14803(
                text: ownText,
                rule: lineRuleAndNames.rule,
                names: lineRuleAndNames.names
            )
        }

        if previousWasTable {
            return nil
        }

        // 1) Pure Luck (`coin`) beat everyone on the table by >= 5 points.
        if let coinGuesses {
            let rawCoinGuess = index < coinGuesses.count ? coinGuesses[index] : nil
            let resolvedCoinGuess = rawCoinGuess ?? coinStartGuess(for: card)
            let coinPoints = DailyGameScoring12619.pointsFor(card, guess: resolvedCoinGuess)
            let bestHumanPoints = slots.map(\.points).max() ?? 0
            if coinPoints - bestHumanPoints >= 5 {
                if let text = fillLine(
                    coinLineTemplate,
                    names: slots.map(\.said),
                    values: [:],
                    everyone: true
                ) {
                    return DailyGameRoastLine14803(
                        text: text,
                        rule: .coin,
                        names: slots.map(\.name)
                    )
                }
            }
        }

        // 2) Everyone too high / too low (`chance`, 2+ human scorers, >= 5 pp from answer).
        if card.kind == .chance, let answer = card.answer, slots.count >= 2 {
            if slots.allSatisfy({ $0.guess - answer >= 5 }) {
                return DailyGameRoastLine14803(
                    text: allHighLineText,
                    rule: .allHigh,
                    names: slots.map(\.name)
                )
            }
            if slots.allSatisfy({ answer - $0.guess >= 5 }) {
                return DailyGameRoastLine14803(
                    text: allLowLineText,
                    rule: .allLow,
                    names: slots.map(\.name)
                )
            }
        }

        // 3) Closest three cards running (`hot`, index >= 2, 2+ human players).
        if index >= 2 && normalizedHumans.count >= 2 {
            let closestOn: (Int) -> String? = { cardIdx in
                guard pack.cards.indices.contains(cardIdx) else { return nil }
                let targetCard = pack.cards[cardIdx]
                var scored: [(name: String, points: Int)] = []
                for player in normalizedHumans {
                    guard cardIdx < player.guesses.count,
                          let guess = player.guesses[cardIdx],
                          DailyGameScoring12619.isValidGuess(targetCard, guess: guess) else {
                        continue
                    }
                    scored.append((player.name, DailyGameScoring12619.pointsFor(targetCard, guess: guess)))
                }
                guard scored.count >= 2, let top = scored.map(\.points).max() else { return nil }
                let winners = scored.filter { $0.points == top }
                return winners.count == 1 ? winners[0].name : nil
            }

            if let first = closestOn(index - 2),
               let second = closestOn(index - 1),
               let third = closestOn(index),
               first == second && second == third,
               let slot = slots.first(where: { $0.name == third }),
               let text = fillLine(hotLineTemplate, names: [slot.said], values: [:], everyone: false) {
                return DailyGameRoastLine14803(
                    text: text,
                    rule: .hot,
                    names: [slot.name]
                )
            }
        }

        return nil
    }

    /// Rebuilds the table's roast history for cards `0...upTo`, suppressing back-to-back table lines.
    static func roastHistory(
        pack: DailyGamePack12619,
        upTo: Int,
        players: [DailyGameRoastPlayer14803],
        coinGuesses: [Int?]?
    ) -> [DailyGameRoastLine14803?] {
        guard upTo >= 0, !pack.cards.isEmpty else { return [] }
        let limit = min(upTo, pack.cards.count - 1)
        var out: [DailyGameRoastLine14803?] = []
        out.reserveCapacity(limit + 1)
        for i in 0...limit {
            let previousWasTable = i > 0 && isTableLine(out[i - 1])
            out.append(
                roastFor(
                    pack: pack,
                    index: i,
                    players: players,
                    coinGuesses: coinGuesses,
                    previousWasTable: previousWasTable
                )
            )
        }
        return out
    }

    private static func ownRuleAndNames(
        for card: DailyGameCard12619,
        slots: [(name: String, guess: Int)]
    ) -> (rule: DailyGameRoastRule14803, names: [String]) {
        if card.kind == .duo, card.parts.count >= 2 {
            let wa = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let wb = card.parts[1].answer ?? card.parts[1].percent ?? 0
            let duoMiss: (Int) -> Int = { g in
                let a = g / DailyGameScoring12619.duoBase
                let b = g % DailyGameScoring12619.duoBase
                return max(abs(a - wa), abs(b - wb))
            }
            if let worst = slots.map({ duoMiss($0.guess) }).max(),
               let firstWorst = slots.first(where: { duoMiss($0.guess) == worst }) {
                let a = firstWorst.guess / DailyGameScoring12619.duoBase
                let b = firstWorst.guess % DailyGameScoring12619.duoBase
                let flipped = a != b && wa != wb && (a > b) != (wa > wb)
                let matching = slots.filter { $0.guess == firstWorst.guess }.map(\.name)
                return (flipped ? .flip : .far, matching)
            }
            return (.far, slots.map(\.name))
        }

        guard let answer = card.answer else {
            return (.far, slots.map(\.name))
        }
        let worstMiss = slots.map { abs($0.guess - answer) }.max() ?? 0
        if !(card.kind == .chance && worstMiss >= 30) {
            let exact = slots.filter { $0.guess == answer }.map(\.name)
            if !exact.isEmpty {
                return (.exact, exact)
            }
        }
        if let firstWorst = slots.first(where: { abs($0.guess - answer) == worstMiss }) {
            let matching = slots.filter { $0.guess == firstWorst.guess }.map(\.name)
            return (.far, matching)
        }
        return (.far, slots.map(\.name))
    }
}
