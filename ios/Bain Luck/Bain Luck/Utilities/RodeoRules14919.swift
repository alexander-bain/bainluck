import Foundation

/// Pure Rodeo rules matching `frontend/lib/guess/rodeo.ts` (#14919, #14963, #14964).
/// No UI, no network, no storage.
nonisolated enum RodeoRules14919 {
    static let window = 20
    static let handicapCards = 20
    static let keptPlays = 300
    static let minCardsForALine = 3
    static let minCardsForALean = 5
    static let leanPoints = 4
    /// Where the slider stands on a new card: the middle, an even chance.
    static let sliderStart = 50
    static let coinName = "Pure Luck"

    /// JavaScript `Math.round(value)` rounds halves (`x.5`) toward `+infinity`.
    static func jsRound(_ value: Double) -> Double {
        floor(value + 0.5)
    }

    static func missOf(answer: Int, guess: Int) -> Int {
        abs(guess - answer)
    }

    static func missOf(_ play: RodeoPlay14919) -> Int {
        abs(play.guess - play.answer)
    }

    static func isSafe(_ miss: Int) -> Bool {
        miss <= window
    }

    static func oneDecimal(_ value: Double) -> String {
        let rounded = jsRound(value * 10.0) / 10.0
        return String(format: "%.1f", locale: Locale(identifier: "en_US_POSIX"), rounded)
    }

    static func handicap(_ plays: [RodeoPlay14919]) -> Double? {
        mean(plays.suffix(handicapCards).map { Double(missOf($0)) })
    }

    /// What Pure Luck says on a card: one whole number from 0 to 100, picked at random, as in the
    /// Daily and in Showdown (#15557). The card's id fixes the pick, so a replay and the website show
    /// the same one and nothing new is stored. Matches `luckGuessFor` in `frontend/lib/guess/rodeo.ts`.
    static func luckGuess(cardId: String) -> Int {
        let random = SeededRandom14919.seeded("rodeo-luck:\(cardId)")
        return Int(floor(random() * 101))
    }

    static func luckHandicap(_ plays: [RodeoPlay14919]) -> Double? {
        mean(plays.suffix(handicapCards).map { Double(abs(luckGuess(cardId: $0.cardId) - $0.answer)) })
    }

    static func yardstickLine(_ plays: [RodeoPlay14919]) -> String? {
        guard let mine = handicap(plays), let luck = luckHandicap(plays) else {
            return nil
        }
        let counted = min(handicapCards, plays.count)
        let cards = counted == 1 ? "the same card" : "the same cards"
        let average = counted == 1 ? "" : " on average"
        let mineRounded = Double(oneDecimal(mine)) ?? mine
        let luckRounded = Double(oneDecimal(luck)) ?? luck
        let gap = luckRounded - mineRounded
        let verdict: String
        if abs(gap) < 0.05 {
            verdict = "You are level."
        } else if gap > 0 {
            verdict = "You are ahead by \(oneDecimal(gap))."
        } else {
            verdict = "You are behind by \(oneDecimal(abs(gap)))."
        }
        return "\(coinName), guessing at random, missed \(cards) by \(oneDecimal(luck))\(average). \(verdict)"
    }

    static func byTopic(_ plays: [RodeoPlay14919]) -> [RodeoTopicLine14919] {
        var lines: [RodeoTopicLine14919] = []
        for topic in RodeoTopic14919.allCases {
            let misses = plays.filter { $0.topic == topic }.map { Double(missOf($0)) }
            if let average = mean(misses) {
                lines.append(RodeoTopicLine14919(topic: topic, cards: misses.count, averageMiss: average))
            }
        }
        // Swift `.sorted` preserves relative order on ties? Use explicit indexed tie-breaker to match JS stable sort.
        return lines.enumerated()
            .sorted { lhs, rhs in
                if lhs.element.averageMiss != rhs.element.averageMiss {
                    return lhs.element.averageMiss > rhs.element.averageMiss
                }
                return lhs.offset < rhs.offset
            }
            .map(\.element)
    }

    static func leanOf(_ plays: [RodeoPlay14919]) -> RodeoLeanLine14919? {
        let recent = Array(plays.suffix(handicapCards))
        guard recent.count >= minCardsForALean else { return nil }
        guard let signed = mean(recent.map { Double($0.guess - $0.answer) }),
              abs(signed) >= Double(leanPoints) else {
            return nil
        }
        return RodeoLeanLine14919(
            lean: signed > 0 ? .high : .low,
            by: abs(signed),
            cards: recent.count
        )
    }

    static func rangeOf(_ answer: Int) -> RodeoRangeName14919 {
        if answer <= 20 { return .longShots }
        if answer >= 80 { return .favorites }
        return .tossUps
    }

    static func byRange(_ plays: [RodeoPlay14919]) -> [RodeoRangeLine14919] {
        var lines: [RodeoRangeLine14919] = []
        for range in RodeoRangeName14919.allCases {
            let inRange = plays.filter { rangeOf($0.answer) == range }
            if let average = mean(inRange.map { Double(missOf($0)) }),
               let signed = mean(inRange.map { Double($0.guess - $0.answer) }) {
                lines.append(RodeoRangeLine14919(
                    range: range,
                    cards: inRange.count,
                    averageMiss: average,
                    signed: signed
                ))
            }
        }
        return lines
    }

    static func insightLines(_ plays: [RodeoPlay14919]) -> [String] {
        var lines: [String] = []
        let topics = byTopic(plays).filter { $0.cards >= minCardsForALine }
        if topics.count >= 2, let worst = topics.first, let best = topics.last {
            if worst.averageMiss - best.averageMiss >= 1 {
                lines.append("Your best topic is \(best.topic.label): off by \(oneDecimal(best.averageMiss)) on average over \(best.cards) cards.")
                lines.append("\(worst.topic.label) costs you the most: off by \(oneDecimal(worst.averageMiss)) on average over \(worst.cards) cards.")
            }
        }
        if let lean = leanOf(plays) {
            switch lean.lean {
            case .high:
                lines.append("You guess high: \(oneDecimal(lean.by)) points over the world on average. Try sliding a little lower.")
            case .low:
                lines.append("You guess low: \(oneDecimal(lean.by)) points under the world on average. Try sliding a little higher.")
            }
        }
        let ranges = byRange(plays)
        if let longShots = ranges.first(where: { $0.range == .longShots }),
           longShots.cards >= minCardsForALine,
           longShots.signed >= Double(window) / 2.0 {
            lines.append("You overrate unlikely things: when the world gives 20% or less, you guess \(oneDecimal(longShots.signed)) points too high.")
        }
        if let favorites = ranges.first(where: { $0.range == .favorites }),
           favorites.cards >= minCardsForALine,
           favorites.signed <= -Double(window) / 2.0 {
            lines.append("You underrate likely things: when the world gives 80% or more, you guess \(oneDecimal(abs(favorites.signed))) points too low.")
        }
        return lines
    }

    static func currentRun(_ plays: [RodeoPlay14919]) -> Int {
        var run = 0
        for play in plays.reversed() {
            if !isSafe(missOf(play)) { break }
            run += 1
        }
        return run
    }

    static func dealOrder(count: Int, random: () -> Double = { Double.random(in: 0..<1) }) -> [Int] {
        guard count > 0 else { return [] }
        var order = Array(0..<count)
        for i in stride(from: count - 1, through: 1, by: -1) {
            let j = Int(floor(random() * Double(i + 1)))
            if i != j {
                order.swapAt(i, j)
            }
        }
        return order
    }

    /// A deal leaves out the cards a person voted down only while this many cards are left (#16312).
    static let minDealWithoutVotedDown = 10
    static let spreadBlock = 10
    static let spreadTopicCap = 3
    static let spreadNear = 5

    static func spreadDeal(first: [RodeoCard14919], rest: [RodeoCard14919] = []) -> [RodeoCard14919] {
        let combined = first + rest
        let firstIndices = Array(0..<first.count)
        let restIndices = Array(first.count..<combined.count)
        return spreadDealIndices(
            first: firstIndices,
            rest: restIndices,
            cluster: { combined[$0].dealCluster14919 },
            topic: { combined[$0].topic.rawValue }
        ).map { combined[$0] }
    }

    private static func spreadTake(
        pool: inout [Int],
        chosen: inout [Int],
        seenClusters: inout Set<String>,
        topicCounts: inout [String: Int],
        recentClusters: Set<String>,
        size: Int,
        cluster: (Int) -> String,
        topic: (Int) -> String
    ) {
        for level in 1...4 {
            var i = 0
            while chosen.count < size && i < pool.count {
                let idx = pool[i]
                let clu = cluster(idx)
                let top = topic(idx)
                let ok: Bool
                switch level {
                case 1:
                    ok = !seenClusters.contains(clu)
                        && !recentClusters.contains(clu)
                        && (topicCounts[top] ?? 0) < spreadTopicCap
                case 2:
                    ok = !seenClusters.contains(clu)
                        && (topicCounts[top] ?? 0) < spreadTopicCap
                case 3:
                    ok = !seenClusters.contains(clu)
                default:
                    ok = true
                }
                if ok {
                    chosen.append(pool.remove(at: i))
                    seenClusters.insert(clu)
                    topicCounts[top, default: 0] += 1
                } else {
                    i += 1
                }
            }
            if chosen.count == size || pool.isEmpty {
                return
            }
        }
    }

    static func spreadDealIndices(
        first: [Int],
        rest: [Int],
        initialRecentClusters: Set<String> = [],
        lastRecentCluster: String? = nil,
        cluster: (Int) -> String,
        topic: (Int) -> String
    ) -> [Int] {
        var a = first
        var b = rest
        var out: [Int] = []
        out.reserveCapacity(a.count + b.count)
        while !a.isEmpty || !b.isEmpty {
            var chosen: [Int] = []
            var seenClusters: Set<String> = []
            var topicCounts: [String: Int] = [:]
            let recentClusters = out.isEmpty
                ? initialRecentClusters
                : Set(out.suffix(spreadNear).map(cluster))
            let size = min(spreadBlock, a.count + b.count)
            chosen.reserveCapacity(size)
            spreadTake(
                pool: &a,
                chosen: &chosen,
                seenClusters: &seenClusters,
                topicCounts: &topicCounts,
                recentClusters: recentClusters,
                size: size,
                cluster: cluster,
                topic: topic
            )
            if chosen.count < size {
                spreadTake(
                    pool: &b,
                    chosen: &chosen,
                    seenClusters: &seenClusters,
                    topicCounts: &topicCounts,
                    recentClusters: recentClusters,
                    size: size,
                    cluster: cluster,
                    topic: topic
                )
            }
            if out.isEmpty,
               let lastRecentCluster,
               chosen.count > 1,
               cluster(chosen[0]) == lastRecentCluster,
               let alt = chosen.firstIndex(where: { cluster($0) != lastRecentCluster }) {
                chosen.swapAt(0, alt)
            }
            out.append(contentsOf: chosen)
        }
        return out
    }

    /// Positions in `cards`: the unseen ones first, then the seen ones. With `votedDownIds` (solo
    /// Rodeo only, #16312) a card voted down counts as seen and stays out of the deal, which can then
    /// be shorter than `cards`. Same rule as `dealUnplayedFirst` in `frontend/lib/guess/rodeo.ts`.
    static func dealUnplayedFirst(
        cards: [RodeoCard14919],
        playedIds: [String],
        votedDownIds: Set<String> = [],
        avoidingFirst justPlayed: String? = nil,
        initialRecentClusters: Set<String> = [],
        lastRecentCluster: String? = nil,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        let played = Set(playedIds).union(votedDownIds)
        let shuffled = dealOrder(count: cards.count, random: random)
        var unplayedIndices = shuffled.filter { !played.contains(cards[$0].id) }
        var playedIndices = shuffled.filter { played.contains(cards[$0].id) }
        let keptIndices = playedIndices.filter { !votedDownIds.contains(cards[$0].id) }
        if unplayedIndices.count + keptIndices.count >= minDealWithoutVotedDown {
            playedIndices = keptIndices
        }
        if let justPlayed {
            if let first = unplayedIndices.first,
               cards[first].id == justPlayed,
               let next = unplayedIndices.firstIndex(where: { cards[$0].id != justPlayed }) {
                unplayedIndices.swapAt(0, next)
            } else if unplayedIndices.isEmpty,
                      let first = playedIndices.first,
                      cards[first].id == justPlayed,
                      let next = playedIndices.firstIndex(where: { cards[$0].id != justPlayed }) {
                playedIndices.swapAt(0, next)
            }
        }
        return spreadDealIndices(
            first: unplayedIndices,
            rest: playedIndices,
            initialRecentClusters: initialRecentClusters,
            lastRecentCluster: lastRecentCluster,
            cluster: { cards[$0].dealCluster14919 },
            topic: { cards[$0].topic.rawValue }
        )
    }

    static func dealUnplayedFirst(
        bankIds: [String],
        playedIds: [String],
        avoidingFirst justPlayed: String? = nil,
        random: () -> Double = { Double.random(in: 0..<1) }
    ) -> [Int] {
        let played = Set(playedIds)
        let shuffled = dealOrder(count: bankIds.count, random: random)
        let unplayedIndices = shuffled.filter { !played.contains(bankIds[$0]) }
        let playedIndices = shuffled.filter { played.contains(bankIds[$0]) }
        var order = unplayedIndices + playedIndices
        if let justPlayed,
           let first = order.first,
           bankIds[first] == justPlayed,
           let next = order.firstIndex(where: { bankIds[$0] != justPlayed }) {
            order.swapAt(0, next)
        }
        return order
    }

    static func resumeRodeo(
        plays: [RodeoPlay14919],
        savedBest: Int,
        cards: [RodeoCard14919],
        random: () -> Double = { Double.random(in: 0..<1) },
        alsoSeenIds: [String] = [],
        votedDownIds: Set<String> = []
    ) -> RodeoResume14919 {
        let run = currentRun(plays)
        return RodeoResume14919(
            run: run,
            best: max(savedBest, run),
            order: dealUnplayedFirst(
                cards: cards,
                playedIds: plays.map(\.cardId) + alsoSeenIds,
                votedDownIds: votedDownIds,
                avoidingFirst: plays.last?.cardId,
                random: random
            )
        )
    }

    static func resumeRodeo(
        plays: [RodeoPlay14919],
        savedBest: Int,
        bankIds: [String],
        random: () -> Double = { Double.random(in: 0..<1) },
        alsoSeenIds: [String] = []
    ) -> RodeoResume14919 {
        let run = currentRun(plays)
        return RodeoResume14919(
            run: run,
            best: max(savedBest, run),
            order: dealUnplayedFirst(
                bankIds: bankIds,
                playedIds: plays.map(\.cardId) + alsoSeenIds,
                avoidingFirst: plays.last?.cardId,
                random: random
            )
        )
    }

    static func readAtLabel(_ isoString: String?) -> String? {
        guard let raw = isoString?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else {
            return nil
        }
        let frac = ISO8601DateFormatter()
        frac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        guard let date = frac.date(from: raw) ?? plain.date(from: raw) else {
            return nil
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "America/Los_Angeles")
        formatter.amSymbol = "AM"
        formatter.pmSymbol = "PM"
        formatter.dateFormat = "h:mm a 'PT on' EEE MMM d"
        return formatter.string(from: date)
    }

    static func numbersReadSentence(_ isoString: String?) -> String? {
        guard let label = readAtLabel(isoString) else { return nil }
        return "The numbers on these cards were read at \(label)."
    }

    private static let placeholderWords15868: Set<String> = [
        "tbd", "tba", "tbc", "na", "none", "null", "undefined",
        "nan", "empty", "placeholder", "untitled", "todo", "lorem",
        "ipsum", "loremipsum",
    ]

    private static let invisibleFillerScalars15868: Set<UInt32> = [
        0x115F, 0x1160, 0x3164, 0xFFA0,
    ]

    private static func isLetterOrNumberScalar(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.properties.generalCategory {
        case .uppercaseLetter, .lowercaseLetter, .titlecaseLetter, .modifierLetter, .otherLetter,
             .decimalNumber, .letterNumber, .otherNumber:
            return true
        default:
            return false
        }
    }

    private static func stripFormatAndFillers(_ text: String) -> String {
        String(String.UnicodeScalarView(text.unicodeScalars.filter { scalar in
            scalar.properties.generalCategory != .format
                && !invisibleFillerScalars15868.contains(scalar.value)
        }))
    }

    private static func stripBracketTokens(_ text: String) -> String {
        var current = text
        let pattern = "<(?:\\s*/?\\s*[A-Za-z!]|\\s*>)[^<>]*>"
        for _ in 0..<16 {
            let next = current.replacingOccurrences(of: pattern, with: " ", options: .regularExpression)
            if next == current { return next }
            current = next
        }
        return current
    }

    /// Call 379 shared no-words rule (matching `daily_label_set.py` and `noWordsRule.ts`, incl. cases 63/65/66/69):
    /// 1. Drop tag/bracket placeholders `<...>` repeatedly without hiding numeric thresholds.
    /// 2. Drop Unicode `Cf` scalars and the four filler scalars (`0x115F/1160/3164/FFA0`).
    /// 3. Fold compatibility forms (`NFKC`), decode escaped bracket entities (`&lt;`/`&gt;`), drop `Cf`/fillers, and strip bracket tokens again.
    /// 4. If no letter or digit remains, it has no readable words.
    /// 5. Collapse `N/A`, split on whitespace and slashes, lower-case, keep only letters and digits in each word.
    /// 6. No words if every word is in `placeholderWords15868`.
    /// 7. No words if the words joined together are in `placeholderWords15868`.
    static func hasReadableWords(_ raw: String?) -> Bool {
        guard let raw else { return false }
        let noTags = stripBracketTokens(raw)
        let cleanedOnce = stripFormatAndFillers(noTags)
        let decoded = cleanedOnce.precomposedStringWithCompatibilityMapping
            .replacingOccurrences(of: "&lt;|&#0*60;|&#[xX]0*3[cC];", with: "<", options: [.regularExpression, .caseInsensitive])
            .replacingOccurrences(of: "&gt;|&#0*62;|&#[xX]0*3[eE];", with: ">", options: [.regularExpression, .caseInsensitive])
        let folded = stripBracketTokens(stripFormatAndFillers(decoded))
        guard folded.unicodeScalars.contains(where: isLetterOrNumberScalar) else {
            return false
        }
        let slashFolded = folded.replacingOccurrences(
            of: "(^|[^A-Za-z0-9])n\\s*/\\s*a(?=$|[^A-Za-z0-9])",
            with: "$1na",
            options: [.regularExpression, .caseInsensitive]
        )
        let words: [String] = slashFolded.unicodeScalars
            .split(whereSeparator: { $0.properties.isWhitespace || $0 == "/" })
            .compactMap { slice in
                let token = String(String.UnicodeScalarView(slice)).lowercased()
                let kept = String(String.UnicodeScalarView(token.unicodeScalars.filter(isLetterOrNumberScalar)))
                return kept.isEmpty ? nil : kept
            }
        guard !words.isEmpty else { return false }
        if words.allSatisfy({ placeholderWords15868.contains($0) }) {
            return false
        }
        return !placeholderWords15868.contains(words.joined())
    }

    static func sanitizedCard(_ card: RodeoCard14919) -> RodeoCard14919? {
        guard hasReadableWords(card.prompt) else { return nil }
        let cleanSub = hasReadableWords(card.sub) ? card.sub : ""
        guard cleanSub != card.sub else { return card }
        return RodeoCard14919(
            id: card.id,
            cardId: card.cardId,
            marketId: card.marketId,
            outcomeId: card.outcomeId,
            topic: card.topic,
            prompt: card.prompt,
            sub: cleanSub,
            answer: card.answer,
            tags: card.tags,
            version: card.version
        )
    }

    static func sanitizedCards(_ cards: [RodeoCard14919]) -> [RodeoCard14919] {
        cards.compactMap(sanitizedCard)
    }

    private static func mean(_ values: [Double]) -> Double? {
        guard !values.isEmpty else { return nil }
        return values.reduce(0, +) / Double(values.count)
    }
}
