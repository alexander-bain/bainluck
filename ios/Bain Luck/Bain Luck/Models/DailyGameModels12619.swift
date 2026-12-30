import Foundation

// MARK: - API Models (`GET /api/guess/today`)

/// Outer envelope returned by `GET /api/guess/today`.
nonisolated struct DailyGameEdition12619: Decodable, Sendable {
    let day: String
    let todayDay: String?
    let isToday: Bool?
    let editionCode: String
    let packVersion: String?
    let frozenAt: String?
    let returnForecastPercent: Int?
    let betCheckYesPct: Int?
    let pack: DailyGamePack12619

    enum CodingKeys: String, CodingKey {
        case day
        case todayDay = "today_day"
        case isToday = "is_today"
        case editionCode = "edition_code"
        case packVersion = "pack_version"
        case frozenAt = "frozen_at"
        case returnForecastPercent = "return_forecast_percent"
        case betCheckYesPct = "bet_check_yes_pct"
        case pack
    }

    init(
        day: String,
        todayDay: String?,
        isToday: Bool?,
        editionCode: String,
        frozenAt: String?,
        returnForecastPercent: Int? = nil,
        betCheckYesPct: Int? = nil,
        pack: DailyGamePack12619,
        packVersion: String? = nil
    ) {
        self.day = day
        self.todayDay = todayDay
        self.isToday = isToday
        self.editionCode = editionCode
        self.packVersion = packVersion
        self.frozenAt = frozenAt
        self.returnForecastPercent = returnForecastPercent
        self.betCheckYesPct = betCheckYesPct
        self.pack = pack
    }
}

/// Optional follow suggestion attached to a card by `GET /api/guess/today` (`follow_targets`).
nonisolated struct DailyGameFollowTarget12619: Decodable, Sendable, Hashable, Identifiable {
    let marketId: Int
    let short: String
    let topic: String

    var id: Int { marketId }

    enum CodingKeys: String, CodingKey {
        case marketId = "market_id"
        case short
        case topic
    }

    init(marketId: Int, short: String, topic: String) {
        self.marketId = marketId
        self.short = short
        self.topic = topic
    }

    func toFollowedSubject() -> FollowedSubject295A? {
        guard marketId > 0 else { return nil }
        let trimmedShort = short.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedShort.isEmpty else { return nil }
        let trimmedTopic = topic.trimmingCharacters(in: .whitespacesAndNewlines)
        return FollowedSubject295A.subject(
            slug: "market-\(marketId)",
            name: trimmedShort,
            affinityCategory: trimmedTopic.isEmpty ? nil : trimmedTopic,
            marketId: marketId,
            searchQuery: trimmedShort
        )
    }
}

/// `632` — One-tap anti-gambling check shown once right after Card 1 reveal (`Yes` / `No`).
nonisolated enum DailyGameBetCheckChoice12619: String, Codable, CaseIterable, Sendable, Identifiable {
    case yes
    case no

    var id: String { rawValue }
}

/// `627: A` — Three-option post-result self-report (`Yes` · `Maybe` · `No`).
nonisolated enum DailyGameBackTomorrowChoice12619: String, Codable, CaseIterable, Sendable, Identifiable {
    case yes
    case maybe
    case no

    var id: String { rawValue }
}

/// `633` — Single-ask post-result sequence after today's 15 cards finish:
/// Challenge first -> Follow bridge (up to 3) -> Tomorrow reminder -> Account (when signed out).
nonisolated enum DailyGamePostResultAsk12619: Int, Equatable, Sendable, CaseIterable {
    case challenge = 0
    case follows = 1
    case reminder = 2
    case account = 3
    case done = 4
}

/// Optional `503` response payload when no daily edition is scheduled.
nonisolated struct DailyGameUnavailable12619: Decodable, Sendable {
    let detail: String?
    let reason: String?
}

/// Inner frozen 15-card pack matching `backend/app/utils/guess_daily.py` (`build_daily_pack`).
nonisolated struct DailyGamePack12619: Decodable, Sendable {
    let id: String
    let code: String
    let asOf: String
    let perRound: Int
    let steps: [DailyGameStepInfo12619]
    let coinTaps: [Int?]?
    let coinSliders: [Int?]?
    let topics: [String]
    let cards: [DailyGameCard12619]

    init(
        id: String,
        code: String,
        asOf: String,
        perRound: Int,
        steps: [DailyGameStepInfo12619],
        coinTaps: [Int?]? = nil,
        coinSliders: [Int?]? = nil,
        topics: [String],
        cards: [DailyGameCard12619]
    ) {
        self.id = id
        self.code = code
        self.asOf = asOf
        self.perRound = perRound
        self.steps = steps
        self.coinTaps = coinTaps
        self.coinSliders = coinSliders
        self.topics = topics
        self.cards = cards
    }
}

nonisolated struct DailyGameStepInfo12619: Decodable, Sendable, Hashable {
    let name: String
    let how: String
}

nonisolated struct DailyGameTapOption12619: Decodable, Sendable, Hashable {
    let label: String
    let short: String?
    let emoji: String?
    let percent: Int
}

nonisolated struct DailyGameGiven12619: Decodable, Sendable, Hashable {
    let text: String
    let percent: Int
    let label: String
    let answerLabel: String
}

nonisolated struct DailyGameAnswerPart12619: Decodable, Sendable, Hashable {
    let label: String
    let short: String?
    let emoji: String?
    let percent: Int?
    let answer: Int?
}

nonisolated enum DailyGameCardKind12619: String, Decodable, Sendable, Hashable {
    case side
    case versus
    case four
    case leader
    case chance
    case count
    case duo
}

/// One card inside `pack.cards`.
///
/// Decodes polymorphic `options` cleanly (`[Int]` for `.four`, `[DailyGameTapOption12619]`
/// for `.versus` and `.leader`) so `GET /api/guess/today` decodes without type-mismatch errors.
nonisolated struct DailyGameCard12619: Decodable, Sendable, Identifiable, Hashable {
    let id: String
    let kind: DailyGameCardKind12619
    let flavor: String?
    let ours: Bool
    let topic: String
    let emoji: String
    let prompt: String
    let sub: String?
    let short: String
    let context: String
    let extras: [String]
    let answer: Int?
    let tapOptions: [DailyGameTapOption12619]
    let percentOptions: [Int]
    let independent: Bool
    let given: DailyGameGiven12619?
    let parts: [DailyGameAnswerPart12619]
    let maxCount: Int?
    let stepPenalty: Int?
    let noun: String?
    let roastHigh: String?
    let roastLow: String?
    let roastFlip: String?
    let roastFar: String?
    let followTargets: [DailyGameFollowTarget12619]

    enum CodingKeys: String, CodingKey {
        case id, kind, flavor, ours, topic, emoji, prompt, sub, short, context
        case extras, answer, options, independent, given, parts
        case maxCount = "max"
        case stepPenalty = "step"
        case noun, roastHigh, roastLow, roastFlip, roastFar
        case followTargets = "follow_targets"
    }

    init(
        id: String,
        kind: DailyGameCardKind12619,
        flavor: String? = nil,
        ours: Bool = false,
        topic: String,
        emoji: String,
        prompt: String,
        sub: String? = nil,
        short: String,
        context: String,
        extras: [String] = [],
        answer: Int? = nil,
        tapOptions: [DailyGameTapOption12619] = [],
        percentOptions: [Int] = [],
        independent: Bool = false,
        given: DailyGameGiven12619? = nil,
        parts: [DailyGameAnswerPart12619] = [],
        maxCount: Int? = nil,
        stepPenalty: Int? = nil,
        noun: String? = nil,
        roastHigh: String? = nil,
        roastLow: String? = nil,
        roastFlip: String? = nil,
        roastFar: String? = nil,
        followTargets: [DailyGameFollowTarget12619] = []
    ) {
        self.id = id
        self.kind = kind
        self.flavor = flavor
        self.ours = ours
        self.topic = topic
        self.emoji = emoji
        self.prompt = prompt
        self.sub = sub
        self.short = short
        self.context = context
        self.extras = extras
        self.answer = answer
        self.tapOptions = tapOptions
        self.percentOptions = percentOptions
        self.independent = independent
        self.given = given
        self.parts = parts
        self.maxCount = maxCount
        self.stepPenalty = stepPenalty
        self.noun = noun
        self.roastHigh = roastHigh
        self.roastLow = roastLow
        self.roastFlip = roastFlip
        self.roastFar = roastFar
        self.followTargets = followTargets
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = try c.decode(DailyGameCardKind12619.self, forKey: .kind)
        flavor = try c.decodeIfPresent(String.self, forKey: .flavor)
        ours = try c.decodeIfPresent(Bool.self, forKey: .ours) ?? false
        topic = try c.decode(String.self, forKey: .topic)
        emoji = try c.decodeIfPresent(String.self, forKey: .emoji) ?? "🎯"
        prompt = try c.decode(String.self, forKey: .prompt)
        sub = try c.decodeIfPresent(String.self, forKey: .sub)
        short = try c.decodeIfPresent(String.self, forKey: .short) ?? prompt
        context = try c.decodeIfPresent(String.self, forKey: .context) ?? ""
        extras = try c.decodeIfPresent([String].self, forKey: .extras) ?? []
        answer = try c.decodeIfPresent(Int.self, forKey: .answer)
        independent = try c.decodeIfPresent(Bool.self, forKey: .independent) ?? false
        given = try c.decodeIfPresent(DailyGameGiven12619.self, forKey: .given)
        parts = try c.decodeIfPresent([DailyGameAnswerPart12619].self, forKey: .parts) ?? []
        maxCount = try c.decodeIfPresent(Int.self, forKey: .maxCount)
        stepPenalty = try c.decodeIfPresent(Int.self, forKey: .stepPenalty)
        noun = try c.decodeIfPresent(String.self, forKey: .noun)
        roastHigh = try c.decodeIfPresent(String.self, forKey: .roastHigh)
        roastLow = try c.decodeIfPresent(String.self, forKey: .roastLow)
        roastFlip = try c.decodeIfPresent(String.self, forKey: .roastFlip)
        roastFar = try c.decodeIfPresent(String.self, forKey: .roastFar)
        followTargets = try c.decodeIfPresent([DailyGameFollowTarget12619].self, forKey: .followTargets) ?? []

        switch kind {
        case .four:
            percentOptions = try c.decodeIfPresent([Int].self, forKey: .options) ?? []
            tapOptions = []
        case .versus, .leader:
            tapOptions = try c.decodeIfPresent([DailyGameTapOption12619].self, forKey: .options) ?? []
            percentOptions = []
        case .side, .chance, .count, .duo:
            tapOptions = []
            percentOptions = []
        }
    }
}

// MARK: - Scoring & Milestone Parity (`backend/app/utils/guess_daily.py`)

/// Pure scoring and step arithmetic mirroring `backend/app/utils/guess_daily.py`.
enum DailyGameScoring12619 {
    static let fullSliderPoints = 20
    static let twoWayTapPoints = 10
    static let fourWayTapPoints = 15
    static let duoBase = 101
    /// `570: A` — per-card countdown seconds with zero speed bonus.
    static let cardTimeLimitSeconds = 30
    /// Same per-answer reporting cap as the web game and /api/guess.
    static let maxReportedSecondsPerCard = 120
    /// `570: A` — finishing the 5 Easy cards marks `"played today"`.
    static let easyPlayedTodayThreshold = 5

    static func isTap(_ card: DailyGameCard12619) -> Bool {
        switch card.kind {
        case .side, .versus, .four, .leader:
            return true
        case .chance, .count, .duo:
            return false
        }
    }

    static func optionCount(_ card: DailyGameCard12619) -> Int {
        switch card.kind {
        case .side:
            return 2
        case .four:
            return card.percentOptions.count
        case .versus, .leader:
            return card.tapOptions.count
        case .chance, .count, .duo:
            return 0
        }
    }

    static func fullPoints(_ card: DailyGameCard12619) -> Int {
        guard isTap(card) else { return fullSliderPoints }
        return optionCount(card) <= 2 ? twoWayTapPoints : fourWayTapPoints
    }

    static func maxGuess(_ card: DailyGameCard12619) -> Int {
        if isTap(card) {
            return max(0, optionCount(card) - 1)
        }
        switch card.kind {
        case .chance:
            return 100
        case .count:
            return max(0, card.maxCount ?? 0)
        case .duo:
            return 100 * duoBase + 100
        case .side, .versus, .four, .leader:
            return 0
        }
    }

    static func duoParts(_ guess: Int) -> (Int, Int) {
        (guess / duoBase, guess % duoBase)
    }

    static func missFor(_ card: DailyGameCard12619, guess: Int) -> Int {
        if isTap(card) {
            return guess == fullGuess(card) ? 0 : 1
        }
        if card.kind == .duo {
            guard card.parts.count >= 2 else { return 0 }
            let (a, b) = duoParts(guess)
            let wa = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let wb = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return max(abs(a - wa), abs(b - wb))
        }
        return abs(guess - (card.answer ?? 0))
    }

    static func isValidGuess(_ card: DailyGameCard12619, guess: Int?) -> Bool {
        guard let guess else { return false }
        if guess < 0 || guess > maxGuess(card) { return false }
        if card.kind == .duo {
            return (guess / duoBase) <= 100 && (guess % duoBase) <= 100
        }
        return true
    }

    static func fullGuess(_ card: DailyGameCard12619) -> Int {
        switch card.kind {
        case .side:
            return (card.answer ?? 0) > 50 ? 1 : 0
        case .versus, .leader:
            guard !card.tapOptions.isEmpty else { return 0 }
            var bestIndex = 0
            for idx in card.tapOptions.indices where card.tapOptions[idx].percent > card.tapOptions[bestIndex].percent {
                bestIndex = idx
            }
            return bestIndex
        case .four:
            guard let answer = card.answer,
                  let idx = card.percentOptions.firstIndex(of: answer) else {
                return 0
            }
            return idx
        case .duo:
            guard card.parts.count >= 2 else { return 0 }
            let a = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let b = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return a * duoBase + b
        case .chance, .count:
            return card.answer ?? 0
        }
    }

    /// Exact deterministic probability (0...100, rounded to whole times per 100) that a
    /// uniformly random player ("Pure Luck") finishes strictly ahead of `targetScore` on `pack`.
    static func pureLuckBeatChancePerHundred(pack: DailyGamePack12619, targetScore: Int) -> Int {
        guard !pack.cards.isEmpty else { return 0 }
        var dist: [Int: Double] = [0: 1.0]
        for card in pack.cards {
            var cardDist: [Int: Double] = [:]
            if isTap(card) {
                let count = max(1, optionCount(card))
                let p = 1.0 / Double(count)
                for guess in 0..<count {
                    let pts = pointsFor(card, guess: guess)
                    cardDist[pts, default: 0] += p
                }
            } else if card.kind == .duo {
                var firstDist: [Int: Double] = [:]
                var secondDist: [Int: Double] = [:]
                let pSingle = 1.0 / 101.0
                let a1 = card.parts.indices.contains(0) ? (card.parts[0].answer ?? card.parts[0].percent ?? 0) : 0
                let a2 = card.parts.indices.contains(1) ? (card.parts[1].answer ?? card.parts[1].percent ?? 0) : 0
                for g in 0...100 {
                    let p1 = max(0, fullSliderPoints - abs(g - a1))
                    let p2 = max(0, fullSliderPoints - abs(g - a2))
                    firstDist[p1, default: 0] += pSingle
                    secondDist[p2, default: 0] += pSingle
                }
                for (p1, w1) in firstDist {
                    for (p2, w2) in secondDist {
                        let pts = Int((Double(p1 + p2) / 2.0).rounded())
                        cardDist[pts, default: 0] += w1 * w2
                    }
                }
            } else {
                let upper = maxGuess(card)
                let count = upper + 1
                let p = 1.0 / Double(count)
                for guess in 0...upper {
                    let pts = pointsFor(card, guess: guess)
                    cardDist[pts, default: 0] += p
                }
            }
            var nextDist: [Int: Double] = [:]
            nextDist.reserveCapacity(dist.count * max(1, cardDist.count))
            for (totalSoFar, wTotal) in dist {
                for (pts, wCard) in cardDist {
                    nextDist[totalSoFar + pts, default: 0] += wTotal * wCard
                }
            }
            dist = nextDist
        }
        var beatProb = 0.0
        for (score, prob) in dist where score > targetScore {
            beatProb += prob
        }
        return min(100, max(0, Int((beatProb * 100.0).rounded())))
    }

    static func sliderPoints(miss: Int, step: Int) -> Int {
        max(0, fullSliderPoints - step * miss)
    }

    static func pointsFor(_ card: DailyGameCard12619, guess: Int?) -> Int {
        guard isValidGuess(card, guess: guess), let guess else { return 0 }
        if isTap(card) {
            return guess == fullGuess(card) ? fullPoints(card) : 0
        }
        switch card.kind {
        case .chance:
            return sliderPoints(miss: abs(guess - (card.answer ?? 0)), step: 1)
        case .count:
            return sliderPoints(miss: abs(guess - (card.answer ?? 0)), step: max(1, card.stepPenalty ?? 1))
        case .duo:
            guard card.parts.count >= 2 else { return 0 }
            let a = guess / duoBase
            let b = guess % duoBase
            let first = sliderPoints(miss: abs(a - (card.parts[0].answer ?? card.parts[0].percent ?? 0)), step: 1)
            let second = sliderPoints(miss: abs(b - (card.parts[1].answer ?? card.parts[1].percent ?? 0)), step: 1)
            return (first + second + 1) / 2
        case .side, .versus, .four, .leader:
            return 0
        }
    }

    /// Under `570: A`, the 5 Easy cards count as `"played today"` regardless of score.
    static func hasPlayedToday(completedCardCount: Int) -> Bool {
        completedCardCount >= easyPlayedTodayThreshold
    }

    /// Call 207: mirrors `cardMarkOutcome` in `frontend/app/guess/ChanceGame.tsx`
    /// (tap cards require full points; slider cards require at least half of max points).
    static func isCardMarkRight(_ card: DailyGameCard12619, guess: Int?) -> Bool {
        guard let guess else { return false }
        let pts = pointsFor(card, guess: guess)
        let max = fullPoints(card)
        return isTap(card) ? (pts == max) : (pts * 2 >= max)
    }

    static func stepScoreParts(
        pack: DailyGamePack12619,
        stepIndex: Int,
        answers: [Int?]
    ) -> (scoreText: String, points: Int, maxPoints: Int, isTapStep: Bool) {
        let perRound = max(1, pack.perRound)
        let start = stepIndex * perRound
        let end = min(pack.cards.count, start + perRound)
        guard start < end else { return ("0 pts", 0, 0, false) }
        let stepCards = Array(pack.cards[start..<end])
        let isTapStep = stepCards.allSatisfy(isTap)
        var right = 0
        var total = 0
        var maxPts = 0
        for (offset, card) in stepCards.enumerated() {
            let idx = start + offset
            let guess = idx < answers.count ? answers[idx] : nil
            let pts = pointsFor(card, guess: guess)
            let full = fullPoints(card)
            total += pts
            maxPts += full
            if pts == full {
                right += 1
            }
        }
        let text = isTapStep
            ? DailyGameCopy12619.tapScoreRatio(correct: right, total: stepCards.count)
            : "\(total) of \(maxPts) points"
        return (text, total, maxPts, isTapStep)
    }

    static func packMaxPoints(_ pack: DailyGamePack12619) -> Int {
        guard !pack.steps.isEmpty else {
            return pack.cards.reduce(0) { $0 + fullPoints($1) }
        }
        return pack.steps.indices.reduce(0) { sum, stepIndex in
            sum + stepScoreParts(pack: pack, stepIndex: stepIndex, answers: []).maxPoints
        }
    }

    static func stepScoreLabel(pack: DailyGamePack12619, stepIndex: Int, answers: [Int?]) -> String {
        let parts = stepScoreParts(pack: pack, stepIndex: stepIndex, answers: answers)
        return parts.isTapStep ? parts.scoreText : DailyGameCopy12619.stepScorePoints(parts.points)
    }

    static func answerSummaryText(for card: DailyGameCard12619) -> String {
        let correct = fullGuess(card)
        switch card.kind {
        case .side:
            let pct = card.answer ?? 0
            let side = correct == 1 ? DailyGameCopy12619.sideAboveLabel : DailyGameCopy12619.sideBelowLabel
            return "\(side) (\(pct)% chance)"
        case .versus, .leader:
            if card.tapOptions.indices.contains(correct) {
                let opt = card.tapOptions[correct]
                return "\(opt.short ?? opt.label) (\(opt.percent)% chance)"
            }
            return "—"
        case .four:
            return "\(card.answer ?? 0)% chance"
        case .chance:
            return "\(card.answer ?? 0)% chance"
        case .count:
            return "\(card.answer ?? 0)"
        case .duo:
            guard card.parts.count >= 2 else { return "—" }
            let a = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let b = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return "\(a)% chance / \(b)% chance"
        }
    }

    static func guessSummaryText(for card: DailyGameCard12619, guess: Int?) -> String {
        guard let guess, isValidGuess(card, guess: guess) else {
            return DailyGameCopy12619.timedOutNoSelectionLabel
        }
        switch card.kind {
        case .side:
            return guess == 1 ? DailyGameCopy12619.sideAboveLabel : DailyGameCopy12619.sideBelowLabel
        case .versus, .leader:
            if card.tapOptions.indices.contains(guess) {
                return card.tapOptions[guess].short ?? card.tapOptions[guess].label
            }
            return "—"
        case .four:
            if card.percentOptions.indices.contains(guess) {
                return "\(card.percentOptions[guess])%"
            }
            return "—"
        case .chance:
            return "\(guess)%"
        case .count:
            return "\(guess)"
        case .duo:
            return "\(guess / duoBase)% / \(guess % duoBase)%"
        }
    }

    /// Normalizes completed answers into non-nil valid integers for `POST /api/guess/groups/{code}/entries`
    /// while preserving exact parity with `pointsFor(_:guess:)` (including `0`-point timeouts).
    static func submissionAnswers(pack: DailyGamePack12619, answers: [Int?]) -> [Int] {
        pack.cards.enumerated().map { idx, card in
            let rawGuess = idx < answers.count ? answers[idx] : nil
            if let rawGuess, isValidGuess(card, guess: rawGuess) {
                return rawGuess
            }
            if isTap(card) {
                let correct = fullGuess(card)
                let cap = maxGuess(card)
                if correct == 0, cap >= 1 {
                    return 1
                }
                return 0
            }
            switch card.kind {
            case .duo:
                let firstAnswer = card.parts.indices.contains(0) ? (card.parts[0].answer ?? card.parts[0].percent ?? 0) : 0
                let secondAnswer = card.parts.indices.contains(1) ? (card.parts[1].answer ?? card.parts[1].percent ?? 0) : 0
                let farFirst = firstAnswer > 50 ? 0 : 100
                let farSecond = secondAnswer > 50 ? 0 : 100
                return farFirst * duoBase + farSecond
            case .chance:
                let target = card.answer ?? 0
                return target > 50 ? 0 : 100
            case .count:
                let cap = maxGuess(card)
                let target = card.answer ?? 0
                return target * 2 > cap ? 0 : cap
            case .side, .versus, .four, .leader:
                return 0
            }
        }
    }

    // MARK: - Results Card Summary & Market Resolution (`#15642` Slice 2)

    /// Concise real-world figure/answer string for a finished card, matching
    /// `cardAnswerLabel` in `frontend/lib/guess/engine.ts`.
    static func cardAnswerLabel(_ card: DailyGameCard12619) -> String {
        switch card.kind {
        case .side, .four, .chance:
            return "\(card.answer ?? 0)%"
        case .versus, .leader:
            let bestIndex = fullGuess(card)
            guard card.tapOptions.indices.contains(bestIndex) else { return "" }
            let best = card.tapOptions[bestIndex]
            return "\(best.short ?? best.label) \(best.percent)%"
        case .count:
            return "\(card.answer ?? 0) of \(card.maxCount ?? 0)"
        case .duo:
            guard card.parts.count >= 2 else { return "" }
            let a = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let b = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return "\(a)% and \(b)%"
        }
    }

    /// Player's recorded guess for the `"Your 15 cards"` results rows (`"--"` when skipped/invalid).
    static func cardResultGuessLabel(for card: DailyGameCard12619, guess: Int?) -> String {
        guard let guess, isValidGuess(card, guess: guess) else { return "--" }
        switch card.kind {
        case .side:
            return guess == 1 ? DailyGameCopy12619.sideAboveLabel : DailyGameCopy12619.sideBelowLabel
        case .versus, .leader:
            return card.tapOptions.indices.contains(guess)
                ? (card.tapOptions[guess].short ?? card.tapOptions[guess].label)
                : "--"
        case .four:
            return card.percentOptions.indices.contains(guess)
                ? "\(card.percentOptions[guess])%"
                : "--"
        case .chance:
            return "\(guess)%"
        case .count:
            return "\(guess) of \(card.maxCount ?? 0)"
        case .duo:
            let (a, b) = duoParts(guess)
            return "\(a)% and \(b)%"
        }
    }

    /// Resolves a single native `FuturesDetailView` market id from `card.followTargets`,
    /// mirroring `resolveCardMarketId` in `frontend/lib/guess/engine.ts`.
    static func resolveCardMarketId(_ card: DailyGameCard12619) -> Int? {
        let validTargets = card.followTargets.filter { $0.marketId > 0 }
        guard !validTargets.isEmpty else { return nil }

        if card.kind == .versus || card.kind == .leader {
            let bestIdx = fullGuess(card)
            let bestShort = card.tapOptions.indices.contains(bestIdx)
                ? (card.tapOptions[bestIdx].short ?? card.tapOptions[bestIdx].label)
                : nil
            if card.followTargets.indices.contains(bestIdx) {
                let positional = card.followTargets[bestIdx]
                if positional.marketId > 0,
                   bestShort == nil || positional.short.isEmpty || positional.short == bestShort {
                    return positional.marketId
                }
            }
            if let bestShort,
               let matched = validTargets.first(where: { $0.short == bestShort }) {
                return matched.marketId
            }
            return validTargets.count == 1 ? validTargets[0].marketId : nil
        }

        return validTargets.count == 1 ? validTargets[0].marketId : nil
    }
}
