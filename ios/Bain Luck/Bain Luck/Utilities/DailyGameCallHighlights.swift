import Foundation

/// One highlighted card from a completed Daily run (`#15273` / `#16825`).
nonisolated struct DailyGameCallHighlightCard: Equatable, Sendable, Identifiable {
    let id: String
    let cardIndex: Int
    let card: DailyGameCard12619
    let guess: Int?
    let points: Int
    let maxPoints: Int
    let miss: Int
    let hardnessScore: Int
    let yourCallDisplay: String
    let worldDisplay: String
}

/// Toggle state for the finished-screen dual-mode share area (`#15273`).
nonisolated enum DailyGameShareMode: String, CaseIterable, Sendable {
    case allFifteen
    case singleCard
}

/// Pure, deterministic personal highlights for the native Daily 15-card "Your Call Sheet" screen.
/// Uses server-supplied integer values and display helpers without client-side float re-rounding.
nonisolated struct DailyGameCallHighlights: Equatable, Sendable {
    let sharpestCall: DailyGameCallHighlightCard?
    let biggestTwist: DailyGameCallHighlightCard?
    let isPerfectRun: Bool

    /// Formats a server-supplied integer percent while preserving `>99%` on open near-certain rows.
    static func displayPercent(_ pct: Int, isOpenNearCertain: Bool = true) -> String {
        if isOpenNearCertain && pct >= 100 {
            return ">99%"
        }
        return "\(pct)%"
    }

    /// World-number display string built strictly from server-supplied integer card fields.
    static func worldDisplayLabel(for card: DailyGameCard12619) -> String {
        switch card.kind {
        case .side, .four, .chance:
            return displayPercent(card.answer ?? 0)
        case .versus, .leader:
            let bestIndex = DailyGameScoring12619.fullGuess(card)
            guard card.tapOptions.indices.contains(bestIndex) else { return "" }
            let best = card.tapOptions[bestIndex]
            return "\(best.short ?? best.label) \(displayPercent(best.percent))"
        case .count:
            return "\(card.answer ?? 0) of \(card.maxCount ?? 0)"
        case .duo:
            guard card.parts.count >= 2 else { return "" }
            let first = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let second = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return "\(displayPercent(first)) and \(displayPercent(second))"
        }
    }

    /// Player's call display string matching the existing `"Your 15 cards"` labels.
    static func yourCallDisplayLabel(for card: DailyGameCard12619, guess: Int?) -> String {
        DailyGameScoring12619.cardResultGuessLabel(for: card, guess: guess)
    }

    /// Deterministically identifies the player's sharpest call and biggest twist across all
    /// answered cards (tap rounds and Round 2/3 probability sliders).
    static func compute(pack: DailyGamePack12619, answers: [Int?]) -> DailyGameCallHighlights {
        var candidates: [DailyGameCallHighlightCard] = []
        candidates.reserveCapacity(pack.cards.count)

        for (idx, card) in pack.cards.enumerated() {
            let guess = idx < answers.count ? answers[idx] : nil
            guard DailyGameScoring12619.isValidGuess(card, guess: guess), let validGuess = guess else {
                continue
            }
            let points = DailyGameScoring12619.pointsFor(card, guess: validGuess)
            let maxPoints = DailyGameScoring12619.fullPoints(card)
            let miss = highlightMiss(for: card, guess: validGuess)
            let hardness = hardnessScore(for: card)
            candidates.append(
                DailyGameCallHighlightCard(
                    id: card.id,
                    cardIndex: idx,
                    card: card,
                    guess: validGuess,
                    points: points,
                    maxPoints: maxPoints,
                    miss: miss,
                    hardnessScore: hardness,
                    yourCallDisplay: yourCallDisplayLabel(for: card, guess: validGuess),
                    worldDisplay: worldDisplayLabel(for: card)
                )
            )
        }

        guard !candidates.isEmpty else {
            return DailyGameCallHighlights(sharpestCall: nil, biggestTwist: nil, isPerfectRun: false)
        }

        let sharpest = candidates.sorted { a, b in
            if a.points != b.points { return a.points > b.points }
            if a.miss != b.miss { return a.miss < b.miss }
            if a.hardnessScore != b.hardnessScore { return a.hardnessScore > b.hardnessScore }
            return a.cardIndex < b.cardIndex
        }[0]

        let isPerfect = candidates.allSatisfy { $0.miss == 0 }
        let twist: DailyGameCallHighlightCard
        if isPerfect {
            let others = candidates.filter { $0.id != sharpest.id }
            twist = others.sorted { a, b in
                if a.miss != b.miss { return a.miss < b.miss }
                if a.hardnessScore != b.hardnessScore { return a.hardnessScore > b.hardnessScore }
                if a.points != b.points { return a.points > b.points }
                return a.cardIndex < b.cardIndex
            }.first ?? sharpest
        } else {
            let missesExcludingSharpest = candidates.filter { $0.miss > 0 && $0.id != sharpest.id }
            let missPool = missesExcludingSharpest.isEmpty
                ? candidates.filter { $0.miss > 0 }
                : missesExcludingSharpest
            twist = missPool.sorted { a, b in
                if a.miss != b.miss { return a.miss > b.miss }
                if a.points != b.points { return a.points < b.points }
                if a.hardnessScore != b.hardnessScore { return a.hardnessScore > b.hardnessScore }
                return a.cardIndex < b.cardIndex
            }.first ?? sharpest
        }

        return DailyGameCallHighlights(
            sharpestCall: sharpest,
            biggestTwist: twist,
            isPerfectRun: isPerfect
        )
    }

    /// Compact Global Rank / Percentile pill shown in the finished hero once the public board loads.
    static func globalRankPillText(rank: Int, totalCount: Int, isToday: Bool) -> String? {
        guard rank >= 1, totalCount >= 1, rank <= totalCount else { return nil }
        if totalCount == 1 {
            return isToday ? "#1 of 1 today" : "#1 of 1"
        }
        let topPct = max(1, min(99, Int((Double(rank) / Double(totalCount) * 100.0).rounded(.up))))
        if rank * 2 <= totalCount {
            return "#\(rank) of \(totalCount) · Top \(topPct)%"
        }
        return isToday ? "#\(rank) of \(totalCount) today" : "#\(rank) of \(totalCount)"
    }

    /// Canonical outgoing single-card share URL (`https://www.bainluck.com/guess?day=...&c=...&ask=...`).
    /// Does not include any group code or world-answer spoiler.
    static func singleCardShareURL(
        card: DailyGameCard12619,
        guess: Int?,
        day: String?
    ) -> URL {
        var params: [(String, String?)] = []
        let trimmedDay = day?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let trimmedDay, !trimmedDay.isEmpty {
            params.append(("day", trimmedDay))
        }
        params.append(("c", card.id))
        if let guess, DailyGameScoring12619.isValidGuess(card, guess: guess) {
            params.append(("ask", String(guess)))
        }
        params.append(("utm_content", "single_card_call"))

        let itemId = (trimmedDay?.isEmpty == false) ? trimmedDay! : "daily"
        return buildOutgoingShareURL14758(
            path: "/guess",
            surface: .game,
            contentType: .game,
            itemId: itemId,
            params: params
        )
    }

    /// Plain-English single-card share message carrying the player's call and deep link,
    /// never spoiling the world percentage.
    static func singleCardShareText(
        highlight: DailyGameCallHighlightCard,
        day: String?
    ) -> String {
        let url = singleCardShareURL(card: highlight.card, guess: highlight.guess, day: day)
        return "\(highlight.card.prompt) My call: \(highlight.yourCallDisplay). What is your call?\n\(url.absoluteString)"
    }

    private static func highlightMiss(for card: DailyGameCard12619, guess: Int) -> Int {
        if !DailyGameScoring12619.isTap(card) {
            return DailyGameScoring12619.missFor(card, guess: guess)
        }
        let correct = DailyGameScoring12619.fullGuess(card)
        if guess == correct {
            return 0
        }
        switch card.kind {
        case .side:
            return max(1, abs((card.answer ?? 50) - 50))
        case .four:
            let guessedPct = card.percentOptions.indices.contains(guess) ? card.percentOptions[guess] : 0
            return max(1, abs(guessedPct - (card.answer ?? 0)))
        case .versus, .leader:
            let bestPct = card.tapOptions.indices.contains(correct) ? card.tapOptions[correct].percent : 0
            let guessPct = card.tapOptions.indices.contains(guess) ? card.tapOptions[guess].percent : 0
            return max(1, abs(bestPct - guessPct))
        case .chance, .count, .duo:
            return 0
        }
    }

    private static func hardnessScore(for card: DailyGameCard12619) -> Int {
        switch card.kind {
        case .chance:
            return 100 + abs((card.answer ?? 50) - 50)
        case .duo:
            let first = card.parts.indices.contains(0) ? (card.parts[0].answer ?? card.parts[0].percent ?? 50) : 50
            let second = card.parts.indices.contains(1) ? (card.parts[1].answer ?? card.parts[1].percent ?? 50) : 50
            return 100 + max(abs(first - 50), abs(second - 50))
        case .count:
            let answer = card.answer ?? 0
            let cap = card.maxCount ?? 0
            return 100 + abs(answer * 2 - cap)
        case .four:
            return 50 + abs((card.answer ?? 50) - 50)
        case .leader:
            let best = DailyGameScoring12619.fullGuess(card)
            let bestPct = card.tapOptions.indices.contains(best) ? card.tapOptions[best].percent : 50
            return 50 + abs(bestPct - 50)
        case .versus:
            let best = DailyGameScoring12619.fullGuess(card)
            let bestPct = card.tapOptions.indices.contains(best) ? card.tapOptions[best].percent : 50
            return 20 + abs(bestPct - 50)
        case .side:
            return 10 + abs((card.answer ?? 50) - 50)
        }
    }
}
