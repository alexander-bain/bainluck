import Combine
import Foundation

// MARK: - Payloads & Responses (`/api/guess/me/games`, #15290 / #15024)

nonisolated struct DailyGameSyncMetaJson15290: Codable, Equatable, Sendable {
    let source: String
    let groupCode: String?
    let rawGuessOverrides: [String: Int]?
    let packVersion: String?

    init(
        source: String,
        groupCode: String?,
        rawGuessOverrides: [String: Int]?,
        packVersion: String? = nil
    ) {
        self.source = source
        self.groupCode = groupCode
        self.rawGuessOverrides = rawGuessOverrides
        self.packVersion = packVersion
    }
}

nonisolated struct DailyGameSyncAnswerPayload15290: Codable, Equatable, Sendable {
    let cardIndex: Int
    let cardId: String
    let cardKind: String
    let marketId: Int?
    let outcomeId: Int?
    let topic: String
    let categoriesSnapshot: [String]
    let guessValue: Int
    let answerValue: Int
    let absError: Double?
    let signedBias: Double?
    let isCorrect: Bool?
    let points: Int
}

nonisolated struct DailyGameSyncSavePayload15290: Codable, Equatable, Sendable {
    let gameKind: String
    let dayPt: String
    let clientGameId: String
    let editionCode: String?
    let boardEntryId: Int?
    let score: Int
    let correctCount: Int
    let cardsCount: Int
    let avgMiss: Double?
    let stepTimes: [Double]
    let metaJson: DailyGameSyncMetaJson15290
    let answers: [DailyGameSyncAnswerPayload15290]
}

nonisolated struct DailyGameCarryInRequest15290: Encodable, Sendable {
    let games: [DailyGameSyncSavePayload15290]
}

nonisolated struct DailyGameSyncedGame15290: Decodable, Equatable, Sendable {
    let id: Int
    let gameKind: String
    let dayPt: String
    let clientGameId: String
    let editionCode: String?
    let boardEntryId: Int?
    let score: Int
    let correctCount: Int
    let cardsCount: Int
    let avgMiss: Double?
    let stepTimes: [Double]
    let completedAt: String?
}

nonisolated struct DailyGameSyncSaveResponse15290: Decodable, Equatable, Sendable {
    let status: String
    let game: DailyGameSyncedGame15290
}

nonisolated struct DailyGameCarryInResultItem15290: Decodable, Equatable, Sendable {
    let status: String
    let clientGameId: String
    let gameKind: String
    let dayPt: String
    let game: DailyGameSyncedGame15290
}

nonisolated struct DailyGameSyncCarryInResponse15290: Decodable, Equatable, Sendable {
    let savedCount: Int
    let alreadySavedCount: Int
    let keptExistingDailyCount: Int
    let results: [DailyGameCarryInResultItem15290]
}

/// The account GET includes the original guesses; POST acknowledgements may omit them.
nonisolated struct DailyGameAccountRead15290: Decodable, Sendable {
    struct Game: Decodable, Sendable {
        struct Answer: Decodable, Sendable {
            let cardIndex: Int
            let cardId: String
            let guessValue: Int
        }

        struct Meta: Decodable, Sendable {
            let groupCode: String?
            let rawGuessOverrides: [String: Int]?
            let packVersion: String?
        }

        let dayPt: String
        let clientGameId: String
        let editionCode: String?
        let boardEntryId: Int?
        let stepTimes: [Double]
        let answers: [Answer]
        let metaJson: Meta?

        func completion(
            for pack: DailyGamePack12619,
            expectedPackVersion: String? = nil
        ) -> DailyGameReturnPing12619.CompletionSnapshot? {
            guard dayPt == pack.id,
                  editionCode == nil || editionCode == pack.code,
                  metaJson?.packVersion == expectedPackVersion,
                  answers.count == pack.cards.count else {
                return nil
            }
            var guesses = [Int?](repeating: nil, count: pack.cards.count)
            for row in answers {
                let index = row.cardIndex
                guard pack.cards.indices.contains(index), guesses[index] == nil else {
                    return nil
                }
                let cardId = pack.cards[index].id.trimmingCharacters(in: .whitespacesAndNewlines)
                let storedId = cardId.isEmpty ? "card-\(index)" : String(cardId.prefix(80))
                guard row.cardId == storedId else {
                    return nil
                }
                let guess = metaJson?.rawGuessOverrides?[String(index)] ?? row.guessValue
                guard DailyGameScoring12619.isValidGuess(pack.cards[index], guess: guess) else {
                    return nil
                }
                guesses[index] = guess
            }
            return .init(
                dayPT: dayPt,
                answers: guesses,
                timedOutIndices: [],
                stepTimes: stepTimes.map { Int(exactly: $0.rounded()) ?? 0 },
                packVersion: metaJson?.packVersion
            )
        }
    }

    let dayPt: String?
    let dailyPlayed: Bool?
    let dailyGame: Game?
    let dailyDaysPlayed: Int?
    let dailyStreak: Int
}

// MARK: - Payload Builder

nonisolated enum DailyGameAccountSyncBuilder15290 {
    static func stableClientGameId(dayPT: String) -> String {
        let trimmed = dayPT.trimmingCharacters(in: .whitespacesAndNewlines)
        return String("ios-daily-\(trimmed)".prefix(40))
    }

    static func parseMarketId(from cardId: String) -> Int? {
        let trimmed = cardId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let regex = try? NSRegularExpression(
            pattern: #"^(?:srv|m|market)-(\d+)(?:-|$)"#,
            options: [.caseInsensitive]
        ) else {
            return nil
        }
        let range = NSRange(trimmed.startIndex..<trimmed.endIndex, in: trimmed)
        guard let match = regex.firstMatch(in: trimmed, options: [], range: range),
              match.numberOfRanges >= 2,
              let idRange = Range(match.range(at: 1), in: trimmed),
              let parsed = Int(trimmed[idRange]),
              parsed > 0 else {
            return nil
        }
        return parsed
    }

    private static func clampInt(_ value: Int, min lower: Int, max upper: Int) -> Int {
        Swift.max(lower, Swift.min(upper, value))
    }

    private static func clampDouble(_ value: Double, min lower: Double, max upper: Double) -> Double {
        Swift.max(lower, Swift.min(upper, value))
    }

    private static func roundOneDecimal(_ value: Double) -> Double {
        (value * 10.0).rounded() / 10.0
    }

    private static func answerPercent(for card: DailyGameCard12619) -> Int {
        switch card.kind {
        case .side, .four, .chance, .count:
            return clampInt(card.answer ?? 0, min: 0, max: 100)
        case .versus, .leader:
            let winnerIdx = DailyGameScoring12619.fullGuess(card)
            let pct = card.tapOptions.indices.contains(winnerIdx) ? card.tapOptions[winnerIdx].percent : 50
            return clampInt(pct, min: 0, max: 100)
        case .duo:
            guard card.parts.count >= 2 else { return 0 }
            let a = card.parts[0].answer ?? card.parts[0].percent ?? 0
            let b = card.parts[1].answer ?? card.parts[1].percent ?? 0
            return clampInt(Int(((Double(a + b)) / 2.0).rounded()), min: 0, max: 100)
        }
    }

    static func buildDailyPayload(
        pack: DailyGamePack12619,
        dayPT: String? = nil,
        answers rawGuesses: [Int?],
        stepTimes: [Int],
        boardEntryId: Int? = nil,
        groupCode: String? = nil,
        source: String = "live",
        packVersion: String? = nil
    ) -> DailyGameSyncSavePayload15290 {
        let resolvedDayPT = (dayPT?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap {
            $0.isEmpty ? nil : $0
        } ?? pack.id

        var answerPayloads: [DailyGameSyncAnswerPayload15290] = []
        answerPayloads.reserveCapacity(pack.cards.count)
        var sliderErrors: [Double] = []
        var correctCount = 0
        var totalScore = 0
        var rawGuessOverrides: [String: Int] = [:]

        for (cardIndex, card) in pack.cards.enumerated() {
            let rawGuess = cardIndex < rawGuesses.count ? rawGuesses[cardIndex] : nil
            let valid = DailyGameScoring12619.isValidGuess(card, guess: rawGuess)
            let guessNum = valid ? (rawGuess ?? 0) : 0
            let pts = DailyGameScoring12619.pointsFor(card, guess: valid ? guessNum : nil)
            totalScore += pts
            let answerVal = answerPercent(for: card)

            let cleanedTopic = card.topic.trimmingCharacters(in: .whitespacesAndNewlines)
            let topic = cleanedTopic.isEmpty ? "general" : String(cleanedTopic.prefix(40))
            let cleanedCardId = card.id.trimmingCharacters(in: .whitespacesAndNewlines)
            let cardId = cleanedCardId.isEmpty ? "card-\(cardIndex)" : String(cleanedCardId.prefix(80))

            var guessVal = clampInt(guessNum, min: 0, max: 100)
            var absError: Double?
            var signedBias: Double?
            let isCorrect: Bool?

            if DailyGameScoring12619.isTap(card) {
                let matched = valid && guessNum == DailyGameScoring12619.fullGuess(card)
                isCorrect = matched
                if matched { correctCount += 1 }
            } else if card.kind == .duo, card.parts.count >= 2 {
                if valid {
                    let (ga, gb) = DailyGameScoring12619.duoParts(guessNum)
                    let ansA = card.parts[0].answer ?? card.parts[0].percent ?? 0
                    let ansB = card.parts[1].answer ?? card.parts[1].percent ?? 0
                    guessVal = clampInt(Int((Double(ga + gb) / 2.0).rounded()), min: 0, max: 100)
                    let errA = Double(abs(ga - ansA))
                    let errB = Double(abs(gb - ansB))
                    let absE = roundOneDecimal((errA + errB) / 2.0)
                    let bias = roundOneDecimal(Double((ga - ansA) + (gb - ansB)) / 2.0)
                    absError = clampDouble(absE, min: 0.0, max: 100.0)
                    signedBias = clampDouble(bias, min: -100.0, max: 100.0)
                    sliderErrors.append(absE)
                    let right = absE <= 10.0
                    isCorrect = right
                    if right { correctCount += 1 }
                    rawGuessOverrides[String(cardIndex)] = guessNum
                } else {
                    isCorrect = false
                }
            } else if card.kind == .count {
                if valid {
                    let ans = card.answer ?? 0
                    if guessNum > 100 {
                        rawGuessOverrides[String(cardIndex)] = guessNum
                    }
                    let absE = Double(abs(guessNum - ans))
                    let bias = Double(guessNum - ans)
                    absError = clampDouble(absE, min: 0.0, max: 100.0)
                    signedBias = clampDouble(bias, min: -100.0, max: 100.0)
                    sliderErrors.append(absE)
                    let right = absE <= 10.0
                    isCorrect = right
                    if right { correctCount += 1 }
                } else {
                    isCorrect = false
                }
            } else {
                if valid {
                    let absE = Double(abs(guessVal - answerVal))
                    let bias = Double(guessVal - answerVal)
                    absError = clampDouble(absE, min: 0.0, max: 100.0)
                    signedBias = clampDouble(bias, min: -100.0, max: 100.0)
                    sliderErrors.append(absE)
                    let right = absE <= 10.0
                    isCorrect = right
                    if right { correctCount += 1 }
                } else {
                    isCorrect = false
                }
            }

            answerPayloads.append(
                DailyGameSyncAnswerPayload15290(
                    cardIndex: cardIndex,
                    cardId: cardId,
                    cardKind: card.kind.rawValue,
                    marketId: parseMarketId(from: cardId),
                    outcomeId: nil,
                    topic: topic,
                    categoriesSnapshot: [],
                    guessValue: guessVal,
                    answerValue: answerVal,
                    absError: absError,
                    signedBias: signedBias,
                    isCorrect: isCorrect,
                    points: pts
                )
            )
        }

        let avgMiss: Double? = sliderErrors.isEmpty
            ? nil
            : clampDouble(
                roundOneDecimal(sliderErrors.reduce(0, +) / Double(sliderErrors.count)),
                min: 0.0,
                max: 100.0
            )

        let cleanedGroup = groupCode?.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedGroup = (cleanedGroup?.isEmpty == false) ? cleanedGroup : nil
        let metaJson = DailyGameSyncMetaJson15290(
            source: source,
            groupCode: resolvedGroup,
            rawGuessOverrides: rawGuessOverrides.isEmpty ? nil : rawGuessOverrides,
            packVersion: packVersion
        )

        let cleanedEditionCode = pack.code.trimmingCharacters(in: .whitespacesAndNewlines)
        let editionCode = cleanedEditionCode.isEmpty ? nil : String(cleanedEditionCode.prefix(16))
        let validEntryId = boardEntryId.flatMap { $0 > 0 ? $0 : nil }
        let normalizedTimes = pack.steps.indices.map { idx -> Double in
            let raw = idx < stepTimes.count ? stepTimes[idx] : 0
            return Double(max(0, raw))
        }

        return DailyGameSyncSavePayload15290(
            gameKind: "daily",
            dayPt: resolvedDayPT,
            clientGameId: stableClientGameId(dayPT: resolvedDayPT),
            editionCode: editionCode,
            boardEntryId: validEntryId,
            score: max(0, totalScore),
            correctCount: max(0, correctCount),
            cardsCount: pack.cards.count,
            avgMiss: avgMiss,
            stepTimes: normalizedTimes,
            metaJson: metaJson,
            answers: answerPayloads
        )
    }
}

// MARK: - On-Device Store

final class DailyGameAccountSyncStore15290: @unchecked Sendable {
    static let shared = DailyGameAccountSyncStore15290()

    private let defaults: UserDefaults
    private let lock = NSLock()
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    private enum KeyPrefix {
        static let pendingQueue = "bl_15290_pending_daily_sync:"
        static let carriedIn = "bl_15290_carried_in_day:"
        static let syncedBoardEntryId = "bl_15290_synced_entry_id:"
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    private func pendingKey(userId: String) -> String {
        "\(KeyPrefix.pendingQueue)\(userId)"
    }

    private func carryInKey(userId: String, dayPT: String) -> String {
        "\(KeyPrefix.carriedIn)\(userId):\(dayPT)"
    }

    private func syncedBoardEntryKey(userId: String, dayPT: String) -> String {
        "\(KeyPrefix.syncedBoardEntryId)\(userId):\(dayPT)"
    }

    func loadPending(userId: String) -> [DailyGameSyncSavePayload15290] {
        guard !userId.isEmpty else { return [] }
        lock.lock()
        let data = defaults.data(forKey: pendingKey(userId: userId))
        lock.unlock()
        guard let data else { return [] }
        return (try? decoder.decode([DailyGameSyncSavePayload15290].self, from: data)) ?? []
    }

    func enqueuePending(_ payload: DailyGameSyncSavePayload15290, userId: String) {
        guard !userId.isEmpty, !payload.clientGameId.isEmpty else { return }
        lock.lock()
        defer { lock.unlock() }
        var list = (defaults.data(forKey: pendingKey(userId: userId)).flatMap {
            try? decoder.decode([DailyGameSyncSavePayload15290].self, from: $0)
        }) ?? []
        list.removeAll { $0.clientGameId == payload.clientGameId }
        list.append(payload)
        if let data = try? encoder.encode(list) {
            defaults.set(data, forKey: pendingKey(userId: userId))
        }
    }

    func clearPending(clientGameId: String, userId: String) {
        guard !userId.isEmpty, !clientGameId.isEmpty else { return }
        lock.lock()
        defer { lock.unlock() }
        var list = (defaults.data(forKey: pendingKey(userId: userId)).flatMap {
            try? decoder.decode([DailyGameSyncSavePayload15290].self, from: $0)
        }) ?? []
        list.removeAll { $0.clientGameId == clientGameId }
        if list.isEmpty {
            defaults.removeObject(forKey: pendingKey(userId: userId))
        } else if let data = try? encoder.encode(list) {
            defaults.set(data, forKey: pendingKey(userId: userId))
        }
    }

    func hasCarriedIn(dayPT: String, userId: String) -> Bool {
        guard !userId.isEmpty, !dayPT.isEmpty else { return false }
        lock.lock()
        let val = defaults.bool(forKey: carryInKey(userId: userId, dayPT: dayPT))
        lock.unlock()
        return val
    }

    func markCarriedIn(dayPT: String, userId: String) {
        guard !userId.isEmpty, !dayPT.isEmpty else { return }
        lock.lock()
        defaults.set(true, forKey: carryInKey(userId: userId, dayPT: dayPT))
        lock.unlock()
    }

    func hasConfirmedServerBoardEntryId(dayPT: String, userId: String) -> Bool {
        guard !userId.isEmpty, !dayPT.isEmpty else { return false }
        let key = syncedBoardEntryKey(userId: userId, dayPT: dayPT)
        lock.lock()
        let single = defaults.integer(forKey: key)
        lock.unlock()
        return single > 0
    }

    /// Records only the server-confirmed `board_entry_id` (never an unconfirmed local payload id),
    /// so backfills against an older server stay armed for retry while confirmed server ids stop resends.
    func recordConfirmedServerBoardEntryId(
        _ serverId: Int?,
        dayPT: String,
        userId: String
    ) {
        guard !userId.isEmpty, !dayPT.isEmpty, let serverId, serverId > 0 else { return }
        lock.lock()
        defaults.set(serverId, forKey: syncedBoardEntryKey(userId: userId, dayPT: dayPT))
        lock.unlock()
    }
}

// MARK: - UI Controller

@MainActor
final class DailyGameAccountSyncController15290: ObservableObject {
    enum SyncState: Equatable, Sendable {
        case idle
        case saving
        case saved
        case failed
    }

    typealias SaveHandler = @Sendable (DailyGameSyncSavePayload15290) async throws -> DailyGameSyncSaveResponse15290
    typealias CarryInHandler = @Sendable ([DailyGameSyncSavePayload15290]) async throws -> DailyGameSyncCarryInResponse15290

    @Published private(set) var state: SyncState = .idle

    let store: DailyGameAccountSyncStore15290
    private let saveHandler: SaveHandler
    private let carryInHandler: CarryInHandler
    private var activeTask: Task<Void, Never>?

    init(
        store: DailyGameAccountSyncStore15290 = .shared,
        saveHandler: SaveHandler? = nil,
        carryInHandler: CarryInHandler? = nil
    ) {
        self.store = store
        self.saveHandler = saveHandler ?? { payload in
            try await APIClient.shared.saveGuessDailyGame15290(payload)
        }
        self.carryInHandler = carryInHandler ?? { games in
            try await APIClient.shared.carryInGuessDailyGames15290(games)
        }
    }

    deinit {
        activeTask?.cancel()
    }

    func seedForTesting(state: SyncState) {
        activeTask?.cancel()
        self.state = state
    }

    func restorePendingState(dayPT: String, isSignedIn: Bool, userId: String?) {
        guard isSignedIn, let userId = Self.normalizedUserId(userId) else {
            state = .idle
            return
        }
        let clientGameId = DailyGameAccountSyncBuilder15290.stableClientGameId(dayPT: dayPT)
        let pending = store.loadPending(userId: userId)
        if pending.contains(where: { $0.clientGameId == clientGameId }) {
            state = .failed
        } else if store.hasCarriedIn(dayPT: dayPT, userId: userId) {
            state = .saved
        } else {
            state = .idle
        }
    }

    func saveFinishedDaily(
        payload: DailyGameSyncSavePayload15290,
        isSignedIn: Bool,
        userId: String?
    ) {
        guard isSignedIn, let uid = Self.normalizedUserId(userId) else {
            state = .idle
            return
        }
        let incomingEntryId = payload.boardEntryId.flatMap { $0 > 0 ? $0 : nil }
        let needsEntryIdBackfill = incomingEntryId != nil
            && !store.hasConfirmedServerBoardEntryId(dayPT: payload.dayPt, userId: uid)
        if store.hasCarriedIn(dayPT: payload.dayPt, userId: uid),
           store.loadPending(userId: uid).isEmpty,
           !needsEntryIdBackfill {
            state = .saved
            return
        }
        store.enqueuePending(payload, userId: uid)
        state = .saving
        activeTask?.cancel()
        let handler = saveHandler
        let storeRef = store
        activeTask = Task { @MainActor [weak self] in
            guard let self else { return }
            do {
                let response = try await handler(payload)
                guard !Task.isCancelled else { return }
                if !response.game.clientGameId.isEmpty {
                    storeRef.clearPending(clientGameId: payload.clientGameId, userId: uid)
                    storeRef.markCarriedIn(dayPT: payload.dayPt, userId: uid)
                    storeRef.recordConfirmedServerBoardEntryId(
                        response.game.boardEntryId,
                        dayPT: payload.dayPt,
                        userId: uid
                    )
                    self.state = .saved
                } else {
                    self.state = .failed
                }
            } catch {
                guard !Task.isCancelled else { return }
                self.state = .failed
            }
        }
    }

    func carryInIfNeeded(
        payload: DailyGameSyncSavePayload15290,
        isSignedIn: Bool,
        userId: String?
    ) {
        guard isSignedIn, let uid = Self.normalizedUserId(userId) else {
            state = .idle
            return
        }
        if !store.loadPending(userId: uid).isEmpty {
            flushPendingIfNeeded(isSignedIn: true, userId: uid)
            return
        }
        let incomingEntryId = payload.boardEntryId.flatMap { $0 > 0 ? $0 : nil }
        let needsEntryIdBackfill = incomingEntryId != nil
            && !store.hasConfirmedServerBoardEntryId(dayPT: payload.dayPt, userId: uid)
        if store.hasCarriedIn(dayPT: payload.dayPt, userId: uid), !needsEntryIdBackfill {
            state = .saved
            return
        }
        store.enqueuePending(payload, userId: uid)
        state = .saving
        activeTask?.cancel()
        let handler = carryInHandler
        let storeRef = store
        activeTask = Task { @MainActor [weak self] in
            guard let self else { return }
            do {
                let response = try await handler([payload])
                guard !Task.isCancelled else { return }
                if let item = response.results.first(where: {
                    $0.clientGameId == payload.clientGameId
                        && ($0.status == "saved" || $0.status == "already_saved" || $0.status == "kept_existing_daily")
                }) {
                    storeRef.clearPending(clientGameId: payload.clientGameId, userId: uid)
                    storeRef.markCarriedIn(dayPT: payload.dayPt, userId: uid)
                    storeRef.recordConfirmedServerBoardEntryId(
                        item.game.boardEntryId,
                        dayPT: payload.dayPt,
                        userId: uid
                    )
                    self.state = .saved
                } else {
                    self.state = .failed
                }
            } catch {
                guard !Task.isCancelled else { return }
                self.state = .failed
            }
        }
    }

    func flushPendingIfNeeded(isSignedIn: Bool, userId: String?) {
        guard isSignedIn, let uid = Self.normalizedUserId(userId) else { return }
        guard state != .saving else { return }
        let pending = store.loadPending(userId: uid)
        guard !pending.isEmpty else { return }
        state = .saving
        activeTask?.cancel()
        let handler = saveHandler
        let storeRef = store
        activeTask = Task { @MainActor [weak self] in
            guard let self else { return }
            var anyFailed = false
            for item in pending {
                if Task.isCancelled { return }
                do {
                    let response = try await handler(item)
                    if !response.game.clientGameId.isEmpty {
                        storeRef.clearPending(clientGameId: item.clientGameId, userId: uid)
                        storeRef.markCarriedIn(dayPT: item.dayPt, userId: uid)
                        storeRef.recordConfirmedServerBoardEntryId(
                            response.game.boardEntryId,
                            dayPT: item.dayPt,
                            userId: uid
                        )
                    } else {
                        anyFailed = true
                    }
                } catch {
                    anyFailed = true
                }
            }
            guard !Task.isCancelled else { return }
            self.state = anyFailed || !storeRef.loadPending(userId: uid).isEmpty ? .failed : .saved
        }
    }

    private static func normalizedUserId(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

// MARK: - Player Daily Stats (`GET /api/guess/me/stats`, #15594 / #14590)

nonisolated struct DailyGameMyStats15594: Decodable, Equatable, Sendable {
    struct TopicAccuracy: Decodable, Equatable, Sendable {
        let hits: Int
        let cards: Int
        let earnedPoints: Int
        let maxPoints: Int
        let accuracy: Double

        enum CodingKeys: String, CodingKey {
            case hits, cards, accuracy
            case earnedPoints = "earned_points"
            case maxPoints = "max_points"
        }
    }

    struct RecentPlay: Decodable, Equatable, Sendable, Identifiable {
        let day: String
        let score: Int
        let correctCount: Int

        var id: String { day }

        enum CodingKeys: String, CodingKey {
            case day, score
            case correctCount = "correct_count"
        }
    }

    struct RankedTopic: Equatable, Sendable, Identifiable {
        let topic: String
        let hits: Int
        let cards: Int
        let percent: Int
        let accuracy: Double

        var id: String { topic }
    }

    let available: Bool
    let error: String?
    let daysPlayed: Int
    let currentStreak: Int
    let bestStreak: Int
    let bestScore: Int?
    let averageScore: Double?
    let accuracyByTopic: [String: TopicAccuracy]
    let recentPlays: [RecentPlay]

    enum CodingKeys: String, CodingKey {
        case available, error
        case daysPlayed = "days_played"
        case currentStreak = "current_streak"
        case bestStreak = "best_streak"
        case bestScore = "best_score"
        case averageScore = "average_score"
        case accuracyByTopic = "accuracy_by_topic"
        case recentPlays = "recent_plays"
    }

    static let minimumTopicCardsForPrimaryRank = 5

    static func decode(from data: Data) throws -> DailyGameMyStats15594 {
        try JSONDecoder().decode(DailyGameMyStats15594.self, from: data)
    }

    var rankedTopics: [RankedTopic] {
        accuracyByTopic
            .compactMap { topic, stats -> RankedTopic? in
                guard stats.cards > 0 else { return nil }
                let clampedAccuracy = min(1.0, max(0.0, stats.accuracy))
                let pct = Int((clampedAccuracy * 100.0).rounded())
                return RankedTopic(
                    topic: topic,
                    hits: max(0, stats.hits),
                    cards: stats.cards,
                    percent: pct,
                    accuracy: stats.accuracy
                )
            }
            .sorted { lhs, rhs in
                let lhsHasMinSample = lhs.cards >= Self.minimumTopicCardsForPrimaryRank
                let rhsHasMinSample = rhs.cards >= Self.minimumTopicCardsForPrimaryRank
                if lhsHasMinSample != rhsHasMinSample {
                    return lhsHasMinSample && !rhsHasMinSample
                }
                if lhs.accuracy != rhs.accuracy { return lhs.accuracy > rhs.accuracy }
                if lhs.cards != rhs.cards { return lhs.cards > rhs.cards }
                return lhs.topic.localizedCompare(rhs.topic) == .orderedAscending
            }
    }

    var totalTopicCards: Int {
        rankedTopics.reduce(0) { $0 + $1.cards }
    }

    var isSparseTopicSample: Bool {
        daysPlayed == 1 || totalTopicCards < 15
    }

    var formattedBestScore: String {
        bestScore.map(String.init) ?? "--"
    }

    var formattedAverageScore: String {
        guard let averageScore, averageScore.isFinite else { return "--" }
        return String(Int(averageScore.rounded()))
    }

    var statsLeadFinding15642: String {
        let topics = rankedTopics
        guard daysPlayed > 0, let best = topics.first else {
            return DailyGameCopy12619.statsSlotTopicsEmptyBody
        }
        if isSparseTopicSample || best.cards < Self.minimumTopicCardsForPrimaryRank {
            return "Early lead on \(best.topic) at \(best.percent)% (\(best.hits) of \(best.cards))."
        }
        return "Strongest on \(best.topic) at \(best.percent)% (\(best.hits) of \(best.cards))."
    }
}
