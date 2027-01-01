import Foundation

// MARK: - 1. Beat the Crowd after Card 10 (`GET/POST /api/guess/crowd`, #15273)

/// Anonymous crowd summary for the first 10 tap cards of a Daily edition,
/// mirroring `frontend/lib/guess/crowd.ts`.
nonisolated struct DailyGameCrowd15273: Equatable, Sendable {
    enum Source: String, Decodable, Equatable, Sendable {
        case today
        case week
    }

    /// Fixed card count for the mid-game crowd comparison.
    static let cardCount = 10
    /// Minimum players required by the server before a crowd average is shown.
    static let minPlayers = 25
    /// On-device once-per-day marker key (matches web `bl_guess_crowd_sent`).
    static let sentDefaultsKey = "bl_guess_crowd_sent"

    let source: Source
    let players: Int
    /// Sum of all right answers across `players` games.
    let right: Int

    /// Decodes a `GET /api/guess/crowd` reply, returning `nil` when `source` is `"none"`,
    /// malformed, or below a valid positive player count.
    static func decode(from data: Data) -> DailyGameCrowd15273? {
        guard let raw = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let sourceRaw = raw["source"] as? String,
              let source = Source(rawValue: sourceRaw),
              let players = integerValue(raw["players"]),
              let right = integerValue(raw["right"]),
              players >= minPlayers,
              right >= 0,
              right <= players * cardCount else {
            return nil
        }
        return DailyGameCrowd15273(source: source, players: players, right: right)
    }

    /// How many of the first 10 cards were answered correctly.
    /// Returns `nil` until all 10 are answered, or if any of the first 10 is not a tap card.
    static func rightOfFirstTen(pack: DailyGamePack12619, answers: [Int?]) -> Int? {
        guard pack.cards.count >= cardCount, answers.count >= cardCount else { return nil }
        var correct = 0
        for idx in 0..<cardCount {
            let card = pack.cards[idx]
            guard DailyGameScoring12619.isTap(card),
                  let guess = answers[idx],
                  DailyGameScoring12619.isValidGuess(card, guess: guess) else {
                return nil
            }
            if DailyGameScoring12619.pointsFor(card, guess: guess) == DailyGameScoring12619.fullPoints(card) {
                correct += 1
            }
        }
        return correct
    }

    /// Positive when the player is strictly ahead of the crowd average, computed with
    /// exact integers before any decimal rounding (`mine * players - right`).
    static func aheadOf(mine: Int, crowd: DailyGameCrowd15273) -> Int {
        mine * crowd.players - crowd.right
    }

    /// Exact verdict parity with `frontend/lib/guess/crowd.ts` (`crowdVerdict`).
    static func verdict(mine: Int, crowd: DailyGameCrowd15273) -> String {
        let ahead = aheadOf(mine: mine, crowd: crowd)
        if ahead > 0 { return "You beat the crowd!" }
        return ahead < 0 ? "The crowd is ahead of you." : "You tied the crowd."
    }

    /// One-decimal average line matching `frontend/lib/guess/crowd.ts` (`crowdAverageLine`).
    /// When the rounded 1-decimal number equals `mine` even though `aheadOf != 0`,
    /// says `"just under <mine>"` or `"just over <mine>"` instead of implying a tie.
    static func averageLine(mine: Int, crowd: DailyGameCrowd15273) -> String {
        let ahead = aheadOf(mine: mine, crowd: crowd)
        let rawAverage = (Double(crowd.right) / Double(crowd.players)) * 10.0
        // JS Math.round(x) rounds halves toward +infinity (same as .towardPositive for >= 0).
        let roundedTenths = floor(rawAverage + 0.5)
        let rounded = roundedTenths / 10.0
        let averageText: String
        if rounded == Double(mine) && ahead != 0 {
            averageText = ahead > 0 ? "just under \(mine)" : "just over \(mine)"
        } else {
            averageText = formatOneDecimalOrWhole(rounded)
        }
        return crowd.source == .today
            ? "Today, people get \(averageText) of \(cardCount) on average."
            : "Over the past week, people got \(averageText) of \(cardCount) on average."
    }

    private static func formatOneDecimalOrWhole(_ value: Double) -> String {
        let tenths = Int((value * 10.0).rounded())
        if tenths % 10 == 0 {
            return "\(tenths / 10)"
        }
        return "\(tenths / 10).\(abs(tenths % 10))"
    }

    private static func integerValue(_ any: Any?) -> Int? {
        if let n = any as? NSNumber {
            // Reject booleans (`NSNumber(value: true)` bridges to `Int` in ObjC).
            if CFGetTypeID(n) == CFBooleanGetTypeID() { return nil }
            let d = n.doubleValue
            if d.isFinite && d.rounded() == d, let i = Int(exactly: d) {
                return i
            }
            return nil
        }
        return nil
    }
}

/// Strictly anonymous once-per-day sender for `POST /api/guess/crowd`.
/// Sends only `{ day, cards: 10, right }` with zero cookies, user IDs, or answers.
@MainActor
final class DailyGameCrowdSender15273 {
    private let defaults: UserDefaults

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func hasSent(day: String) -> Bool {
        defaults.string(forKey: DailyGameCrowd15273.sentDefaultsKey) == day
    }

    func sendIfNeeded(
        day: String,
        right: Int,
        service: DailyGameRivalsServiceProtocol15273
    ) async {
        guard DailyGameCrowd15273.cardCount == 10,
              (0...DailyGameCrowd15273.cardCount).contains(right),
              !day.isEmpty,
              !hasSent(day: day) else {
            return
        }
        defaults.set(day, forKey: DailyGameCrowd15273.sentDefaultsKey)
        await service.postCrowdCount(day: day, right: right)
    }
}

// MARK: - 2. Beat the 3 AI Bots after Card 15 (`GET /api/guess/bots`, #15273)

/// One AI bot's nightly game on a Daily edition, mirroring `frontend/lib/guess/bots.ts`.
/// Bots never appear on any leaderboard or rank count.
nonisolated struct DailyGameBotGame15273: Equatable, Sendable, Identifiable {
    let key: String
    let name: String
    let points: Int
    let answers: [Int]
    let reasons: [String]

    var id: String { key }

    /// Ranked display row for `DailyGameBotsCard15273`.
    struct RankedRow: Equatable, Sendable, Identifiable {
        let key: String
        let name: String
        let points: Int
        let isYou: Bool
        var id: String { key }
    }

    /// Validates and scores each bot in a `GET /api/guess/bots?day=YYYY-MM-DD` reply,
    /// skipping any bot whose answers/reasons don't match `pack.cards`.
    static func decodeList(from data: Data, pack: DailyGamePack12619) -> [DailyGameBotGame15273] {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let rawBots = root["bots"] as? [Any] else {
            return []
        }
        let expectedCount = pack.cards.count
        var result: [DailyGameBotGame15273] = []
        for entry in rawBots {
            guard let dict = entry as? [String: Any],
                  let key = dict["key"] as? String, !key.isEmpty,
                  let name = dict["name"] as? String, !name.isEmpty,
                  let rawAnswers = dict["answers"] as? [Any],
                  let rawReasons = dict["reasons"] as? [Any],
                  rawAnswers.count == expectedCount,
                  rawReasons.count == expectedCount else {
                continue
            }
            var answers: [Int] = []
            answers.reserveCapacity(expectedCount)
            var validAll = true
            var total = 0
            for idx in 0..<expectedCount {
                guard let n = rawAnswers[idx] as? NSNumber,
                      CFGetTypeID(n) != CFBooleanGetTypeID(),
                      let guess = Int(exactly: n.doubleValue),
                      n.doubleValue.isFinite,
                      DailyGameScoring12619.isValidGuess(pack.cards[idx], guess: guess) else {
                    validAll = false
                    break
                }
                answers.append(guess)
                total += DailyGameScoring12619.pointsFor(pack.cards[idx], guess: guess)
            }
            guard validAll else { continue }
            let reasons = rawReasons.map { ($0 as? String) ?? "" }
            result.append(
                DailyGameBotGame15273(
                    key: key,
                    name: name,
                    points: total,
                    answers: answers,
                    reasons: reasons
                )
            )
        }
        return result
    }

    /// Headline copy matching `frontend/lib/guess/bots.ts` (`botsHeadline`).
    /// Only a strictly higher score beats a bot.
    static func headline(mine: Int, bots: [DailyGameBotGame15273]) -> String {
        guard !bots.isEmpty else { return "" }
        let beaten = bots.filter { mine > $0.points }
        if bots.count == 1 {
            if beaten.count == 1 { return "You beat \(bots[0].name)!" }
            return mine == bots[0].points ? "You tied \(bots[0].name)." : "\(bots[0].name) beat you today."
        }
        if beaten.count == bots.count {
            return bots.count == 2 ? "You beat both AI bots!" : "You beat all \(bots.count) AI bots!"
        }
        if !beaten.isEmpty {
            return "You beat \(beaten.map(\.name).joined(separator: " and "))."
        }
        let tied = bots.filter { mine == $0.points }
        return tied.isEmpty
            ? "The AI bots beat you today."
            : "You tied \(tied.map(\.name).joined(separator: " and "))."
    }

    /// Sorts player + bots by points descending; ties place `"You"` ahead of tied bots.
    static func rankedRows(mine: Int, bots: [DailyGameBotGame15273]) -> [RankedRow] {
        var rows = bots.map { RankedRow(key: $0.key, name: $0.name, points: $0.points, isYou: false) }
        rows.append(RankedRow(key: "you", name: "You", points: mine, isYou: true))
        return rows.sorted { a, b in
            if a.points != b.points { return a.points > b.points }
            if a.isYou != b.isYou { return a.isYou }
            return false
        }
    }
}

// MARK: - 3. Watch Your Live Calls Tomorrow (`GET /api/guess/daily/{day_pt}/live-pulse`, #15273)

/// Public live-pulse status values matching `frontend/lib/guess/livePulse.ts`.
nonisolated enum DailyGameLivePulseStatus15273: String, Codable, Equatable, Sendable {
    case settled
    case moved
    case closingSoon = "closing_soon"
}

/// Native destination parsed from a safe relative `/futures/<id>` or `/events/<id>` link.
nonisolated enum DailyGameLivePulseDestination15273: Equatable, Sendable {
    case market(id: Int)
    case event(id: Int)
}

/// One live-pulse card item. Uses server-supplied `frozenDisplay`, `nowDisplay`, and `deltaPp`
/// verbatim without any client-side rounding so open near-certain rows preserve `>99%`.
nonisolated struct DailyGameLivePulseItem15273: Equatable, Sendable, Identifiable {
    let cardId: String
    let marketId: Int
    let outcomeName: String
    let title: String
    let status: DailyGameLivePulseStatus15273
    let frozenPercent: Int
    let frozenDisplay: String
    let nowPercent: Int
    let nowDisplay: String
    let deltaPp: Int
    let closesAt: String?
    let href: String

    var id: String { cardId }

    /// Badge text matching `frontend/lib/guess/livePulse.ts` (`formatLivePulseBadge`).
    var badgeText: String {
        switch status {
        case .settled:
            if nowPercent == 100 || nowDisplay == "100%" { return "Settled Yes" }
            if nowPercent == 0 || nowDisplay == "0%" { return "Settled No" }
            return "Settled"
        case .closingSoon:
            return "Closing soon"
        case .moved:
            let sign = deltaPp > 0 ? "+" : ""
            return "\(sign)\(deltaPp) pts"
        }
    }

    var showsOutcomeSubtitle: Bool {
        let trimmedOutcome = outcomeName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedOutcome.isEmpty else { return false }
        return trimmedOutcome.lowercased() != title.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    /// Parses safe relative `/events/<id>` or `/futures/<id>` hrefs; falls back to `.market(id: marketId)`.
    var safeDestination: DailyGameLivePulseDestination15273 {
        let raw = href.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.hasPrefix("//"),
              raw.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
            return .market(id: marketId)
        }
        if raw.hasPrefix("/events/") {
            let suffix = String(raw.dropFirst("/events/".count)).split(separator: "?").first.map(String.init) ?? ""
            if let id = Int(suffix), id > 0 {
                return .event(id: id)
            }
        }
        if raw.hasPrefix("/futures/") {
            let suffix = String(raw.dropFirst("/futures/".count)).split(separator: "?").first.map(String.init) ?? ""
            if let id = Int(suffix), id > 0 {
                return .market(id: id)
            }
        }
        return .market(id: marketId)
    }

    static func decode(from raw: Any) -> DailyGameLivePulseItem15273? {
        guard let dict = raw as? [String: Any],
              let cardId = dict["card_id"] as? String, !cardId.isEmpty,
              let marketNum = dict["market_id"] as? NSNumber,
              CFGetTypeID(marketNum) != CFBooleanGetTypeID(),
              let marketId = Int(exactly: marketNum.doubleValue), marketId > 0,
              let title = dict["title"] as? String, !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let outcomeName = dict["outcome_name"] as? String,
              let statusRaw = dict["status"] as? String,
              let status = DailyGameLivePulseStatus15273(rawValue: statusRaw),
              let frozenDisplay = dict["frozen_display"] as? String, !frozenDisplay.isEmpty,
              let nowDisplay = dict["now_display"] as? String, !nowDisplay.isEmpty,
              let deltaNum = dict["delta_pp"] as? NSNumber,
              CFGetTypeID(deltaNum) != CFBooleanGetTypeID(),
              deltaNum.doubleValue.isFinite,
              let deltaPp = Int(exactly: deltaNum.doubleValue),
              let href = dict["href"] as? String else {
            return nil
        }
        let frozenPercent = (dict["frozen_percent"] as? NSNumber).flatMap {
            CFGetTypeID($0) != CFBooleanGetTypeID() ? Int(exactly: $0.doubleValue) : nil
        } ?? 0
        let nowPercent = (dict["now_percent"] as? NSNumber).flatMap {
            CFGetTypeID($0) != CFBooleanGetTypeID() ? Int(exactly: $0.doubleValue) : nil
        } ?? 0
        let closesAt = dict["closes_at"] as? String
        return DailyGameLivePulseItem15273(
            cardId: cardId,
            marketId: marketId,
            outcomeName: outcomeName,
            title: title,
            status: status,
            frozenPercent: frozenPercent,
            frozenDisplay: frozenDisplay,
            nowPercent: nowPercent,
            nowDisplay: nowDisplay,
            deltaPp: deltaPp,
            closesAt: closesAt,
            href: href
        )
    }
}

/// Public live-pulse response capped at 3 displayed items (`LiveCallsPulseCard.tsx`).
nonisolated struct DailyGameLivePulseResponse15273: Equatable, Sendable {
    static let maxDisplayItems = 3

    let day: String
    let frozenAt: String
    let checkedAt: String
    let items: [DailyGameLivePulseItem15273]

    var displayItems: [DailyGameLivePulseItem15273] {
        Array(items.prefix(Self.maxDisplayItems))
    }

    static func decode(from data: Data, fallbackDay: String) -> DailyGameLivePulseResponse15273? {
        guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let rawItems = root["items"] as? [Any], !rawItems.isEmpty else {
            return nil
        }
        let items = rawItems.compactMap(DailyGameLivePulseItem15273.decode(from:))
        guard !items.isEmpty else { return nil }
        let day = (root["day"] as? String) ?? fallbackDay
        let frozenAt = (root["frozen_at"] as? String) ?? ""
        let checkedAt = (root["checked_at"] as? String) ?? ""
        return DailyGameLivePulseResponse15273(
            day: day,
            frozenAt: frozenAt,
            checkedAt: checkedAt,
            items: items
        )
    }
}

// MARK: - Service Protocol & Anonymous `APIClient` Conformance

/// Injectable service boundary for the 3 Daily Rivals & Tomorrow endpoints (#15273).
/// Every implementation fails closed (`nil` / `[]`) so surfaces hide silently on empty/503/errors.
protocol DailyGameRivalsServiceProtocol15273: Sendable {
    func fetchCrowd(day: String) async -> DailyGameCrowd15273?
    func postCrowdCount(day: String, right: Int) async
    func fetchBots(pack: DailyGamePack12619) async -> [DailyGameBotGame15273]
    func fetchLivePulse(dayPt: String) async -> DailyGameLivePulseResponse15273?
}
