import Foundation

// MARK: - Taste Arena & Clover Companion Models

nonisolated struct TasteArenaCloverState: Codable, Sendable, Equatable {
    let xp: Int
    let stage: Int
    let stageName: String
    let minXp: Int
    let nextStageXp: Int?
    let streak: Int
    let duelsToday: Int
    let duelsTotal: Int
    let mood: String
    let lastQuip: String

    var progressFraction: Double {
        guard let next = nextStageXp else { return 1.0 }
        let span = max(1, next - minXp)
        return min(1.0, max(0.04, Double(xp - minXp) / Double(span)))
    }
}

nonisolated struct TasteArenaPayoutRecord: Codable, Sendable, Equatable, Identifiable {
    let at: String
    let amountCents: Int
    let note: String
    let recordedBy: Int

    var id: String { "\(at)-\(amountCents)-\(recordedBy)" }
}

nonisolated struct TasteArenaWalletState: Codable, Sendable, Equatable {
    let rateCents: Int
    let earnedTodayCents: Int
    let unpaidBalanceCents: Int
    let lifetimePaidCents: Int
    let recentPayouts: [TasteArenaPayoutRecord]
}

nonisolated struct TasteArenaStateResponse: Codable, Sendable, Equatable {
    let userId: Int?
    let clover: TasteArenaCloverState
    let wallet: TasteArenaWalletState
    let isOwner: Bool
    let hasPreviousDuel: Bool?
}

nonisolated struct TasteArenaCardOption: Codable, Sendable, Equatable, Identifiable {
    let index: Int?
    let optionId: String?
    let label: String

    enum CodingKeys: String, CodingKey {
        case index
        case optionId = "id"
        case label
    }

    var id: String {
        if let optionId, !optionId.isEmpty { return optionId }
        if let index { return "idx_\(index)" }
        return label
    }
}

nonisolated struct TasteArenaRevealedOption: Codable, Sendable, Equatable, Identifiable {
    let index: Int?
    let optionId: String?
    let label: String
    let pct: Int

    enum CodingKeys: String, CodingKey {
        case index
        case optionId = "id"
        case label
        case pct
    }

    var id: String {
        if let optionId, !optionId.isEmpty { return optionId }
        if let index { return "idx_\(index)" }
        return label
    }
}

nonisolated struct TasteArenaDuelCard: Codable, Sendable, Equatable, Identifiable {
    let id: Int
    let title: String
    let category: String
    let dateLine: String
    let kind: String
    let options: [TasteArenaCardOption]

    var isBinary: Bool { kind == "binary" }
}

nonisolated struct TasteArenaDeckProgress: Codable, Sendable, Equatable {
    let mode: String
    let waveLabel: String?
    let batchId: String?
    let batchLabel: String
    let completedCards: Int?
    let answeredCards: Int?
    let offeredUnansweredCards: Int?
    let unpairedCards: Int?
    let totalCards: Int?
    let remainingCards: Int?
    let allAnswered: Bool?
    let noPairsAvailable: Bool?
    let waveComplete: Bool

    /// The wave once a pair is saved: two more cards answered, as on the website. How many are
    /// left to pair, or were offered before, only the next deal knows, so those stay out (#16313).
    func afterSavingAPair() -> TasteArenaDeckProgress {
        guard mode == "staged_wave", let before = answeredCards ?? completedCards else { return self }
        let now = min(before + 2, totalCards ?? before + 2)
        return TasteArenaDeckProgress(
            mode: mode,
            waveLabel: waveLabel,
            batchId: batchId,
            batchLabel: batchLabel,
            completedCards: now,
            answeredCards: now,
            offeredUnansweredCards: nil,
            unpairedCards: nil,
            totalCards: totalCards,
            remainingCards: nil,
            allAnswered: totalCards.map { now >= $0 },
            noPairsAvailable: noPairsAvailable,
            waveComplete: waveComplete
        )
    }
}

nonisolated struct TasteArenaNextDuelResponse: Codable, Sendable, Equatable {
    let duelId: String
    let cardA: TasteArenaDuelCard
    let cardB: TasteArenaDuelCard
    let deck: TasteArenaDeckProgress?
}

nonisolated enum TasteArenaGuessValue: Codable, Sendable, Equatable {
    case percent(Int)
    case optionIndex(Int)
    case contender(String)

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let intVal = try? container.decode(Int.self) {
            self = .percent(intVal)
        } else if let strVal = try? container.decode(String.self) {
            self = .contender(strVal)
        } else {
            throw DecodingError.typeMismatch(
                TasteArenaGuessValue.self,
                DecodingError.Context(codingPath: decoder.codingPath, debugDescription: "Expected Int or String guess value")
            )
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .percent(let pct):
            try container.encode(pct)
        case .optionIndex(let idx):
            try container.encode(idx)
        case .contender(let label):
            try container.encode(label)
        }
    }
}

nonisolated struct TasteArenaTurnRequest: Encodable, Sendable {
    let duelId: String
    let cardAId: Int
    let cardBId: Int
    let guessA: TasteArenaGuessValue?
    let guessB: TasteArenaGuessValue?
    let verdict: String
    let issueTags: [String]
    let playMs: Int
}

nonisolated struct TasteArenaTurnResponse: Codable, Sendable, Equatable {
    let actualA: Int
    let actualB: Int
    let optionsA: [TasteArenaRevealedOption]
    let optionsB: [TasteArenaRevealedOption]
    let revealLineA: String
    let revealLineB: String
    let accuracyAPts: Int?
    let accuracyBPts: Int?
    let earnedCents: Int
    let xpGained: Int
    let stageUp: Bool
    let revised: Bool?
    let cloverState: TasteArenaCloverState
    let wallet: TasteArenaWalletState
    let quip: String
}

nonisolated struct TasteArenaUndoResultSnapshot: Codable, Sendable, Equatable {
    let actualA: Int
    let actualB: Int
    let optionsA: [TasteArenaRevealedOption]
    let optionsB: [TasteArenaRevealedOption]
    let revealLineA: String
    let revealLineB: String
    let accuracyAPts: Int?
    let accuracyBPts: Int?
    let earnedCents: Int
    let xpGained: Int
    let stageUp: Bool
    let revised: Bool?
    let quip: String
}

nonisolated struct TasteArenaUndoRequest: Encodable, Sendable {
    let duelId: String?
}

nonisolated struct TasteArenaUndoResponse: Codable, Sendable, Equatable {
    let duelId: String
    let cardA: TasteArenaDuelCard
    let cardB: TasteArenaDuelCard
    let guessA: TasteArenaGuessValue?
    let guessB: TasteArenaGuessValue?
    let verdict: String
    let issueTags: [String]
    let result: TasteArenaUndoResultSnapshot

    enum CodingKeys: String, CodingKey {
        case duelId, cardA, cardB, guessA, guessB, verdict, issueTags, result
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        duelId = try c.decode(String.self, forKey: .duelId)
        cardA = try c.decode(TasteArenaDuelCard.self, forKey: .cardA)
        cardB = try c.decode(TasteArenaDuelCard.self, forKey: .cardB)
        verdict = try c.decode(String.self, forKey: .verdict)
        issueTags = try c.decode([String].self, forKey: .issueTags)
        result = try c.decode(TasteArenaUndoResultSnapshot.self, forKey: .result)
        guessA = Self.decodeGuess(from: c, forKey: .guessA, isBinary: cardA.isBinary)
        guessB = Self.decodeGuess(from: c, forKey: .guessB, isBinary: cardB.isBinary)
    }

    private static func decodeGuess(
        from container: KeyedDecodingContainer<CodingKeys>,
        forKey key: CodingKeys,
        isBinary: Bool
    ) -> TasteArenaGuessValue? {
        if let intVal = try? container.decodeIfPresent(Int.self, forKey: key) {
            return isBinary ? .percent(intVal) : .optionIndex(intVal)
        }
        if let strVal = try? container.decodeIfPresent(String.self, forKey: key) {
            return .contender(strVal)
        }
        return nil
    }
}

nonisolated struct TasteArenaImpactSummary: Codable, Sendable, Equatable {
    let gradesBySurface: [String: Int]
    let totalGrades: Int
    let duelsCompleted: Int
    let meanSurprisePts: Double?
    let issueTags: [String: Int]
    let pipelineCounts: [String: Int]
}

nonisolated struct TasteArenaHelperRow: Codable, Sendable, Equatable, Identifiable {
    let userId: Int
    let displayName: String
    let emailMasked: String
    let accessLevel: String
    let duelsToday: Int
    let duels7d: Int
    let duelsTotal: Int
    let attentivenessPct: Int
    let rateCents: Int
    let unpaidBalanceCents: Int
    let lifetimePaidCents: Int
    let lastActiveAt: String?
    let payouts: [TasteArenaPayoutRecord]

    var id: Int { userId }
}

nonisolated struct TasteArenaOwnerOverviewResponse: Codable, Sendable, Equatable {
    let impact: TasteArenaImpactSummary
    let helpers: [TasteArenaHelperRow]
}

nonisolated struct TasteArenaHelperRateRequest: Encodable, Sendable {
    let userId: Int
    let rateCents: Int
}

nonisolated struct TasteArenaMarkPaidRequest: Encodable, Sendable {
    let userId: Int
    let amountCents: Int
    let note: String?
    let idempotencyKey: String?
}

nonisolated struct TasteArenaStatusReply: Codable, Sendable, Equatable {
    let status: String
}

nonisolated enum TasteArenaFormatting {
    static let binaryGuessChips: [Int] = [10, 30, 50, 70, 90]

    static let verdictOptions: [(value: String, label: String)] = [
        ("a_better", "Card A was more fun"),
        ("b_better", "Card B was more fun"),
        ("both_great", "Both were great"),
        ("both_dull", "Skip both / dull"),
    ]

    static let issueTagOptions: [(value: String, label: String)] = [
        ("confusing_wording", "Confusing wording"),
        ("too_niche", "Too niche"),
        ("too_obvious", "Too obvious"),
        ("forced_pairing", "Forced pairing"),
        ("stale_odds", "Outdated odds"),
    ]

    static func usd(_ cents: Int) -> String {
        let dollars = Double(max(0, cents)) / 100.0
        return String(format: "$%.2f", dollars)
    }
}
