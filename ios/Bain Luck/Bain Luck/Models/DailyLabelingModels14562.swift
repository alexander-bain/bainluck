import Foundation

/// Canonical access-level helpers for #14562 (Decision 637: A).
/// Mirrors `ACCESS_LEVEL_RANK` / `/api/admin/access-levels/me` on the backend.
nonisolated enum LabelerAccessLevel14562 {
    static let listedAccessLevels: Set<String> = ["labeler", "admin", "owner"]

    static func isListedLabeler(_ rawAccessLevel: String?) -> Bool {
        guard let normalized = rawAccessLevel?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !normalized.isEmpty else {
            return false
        }
        return listedAccessLevels.contains(normalized)
    }

    static func isAdminLevel(_ rawAccessLevel: String?) -> Bool {
        guard let normalized = rawAccessLevel?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !normalized.isEmpty else {
            return false
        }
        return normalized == "admin" || normalized == "owner"
    }
}

/// Response from `GET /api/admin/access-levels/me`.
nonisolated struct AccessLevelMeResponse14562: Codable, Sendable, Equatable {
    let authorized: Bool
    let method: String
    let email: String?
    let displayName: String?
    let accessLevel: String
    let userId: Int?
}

nonisolated struct LabelChoiceSpec14562: Codable, Sendable, Equatable, Identifiable {
    let value: String
    let label: String
    let hint: String

    var id: String { value }
}

nonisolated struct ReaderCardRow14562: Codable, Sendable, Equatable {
    let label: String
    let percent: Int?
    let displayValue: String?
}

nonisolated struct ComparePairSide14562: Codable, Sendable, Equatable {
    let label: String
    let category: String?
    let eyebrowDate: String?
    let title: String
    let headline: String?
    let layout: String?
    let previewRows: [ReaderCardRow14562]?
    let footerNote: String?
    let subtitle: String?
    let bullets: [String]?
}

/// Union card payload decoding `claim_truth`, `compare_pair`, and `keep_fix_drop`.
nonisolated struct UnifiedCardPayload14562: Codable, Sendable, Equatable {
    let marketId: Int?
    let title: String?
    let headline: String?
    let source: String?
    let category: String?
    let dateLine: String?
    let layout: String?
    let previewRows: [ReaderCardRow14562]?
    let footerNote: String?
    let probabilityText: String?
    let outcomes: [String]?
    let rulesNote: String?
    let claimText: String?
    let issueContext: String?
    let contextLine: String?
    let cardA: ComparePairSide14562?
    let cardB: ComparePairSide14562?
    let whatToCheck: [String]?
}

nonisolated struct UnifiedLabelItem14562: Codable, Sendable, Equatable, Identifiable {
    let itemKey: String
    let position: Int
    let kind: String
    let prompt: String
    let question: String?
    let card: UnifiedCardPayload14562
    let choices: [LabelChoiceSpec14562]?

    var id: String { itemKey }

    init(
        itemKey: String,
        position: Int,
        kind: String,
        prompt: String,
        question: String? = nil,
        card: UnifiedCardPayload14562,
        choices: [LabelChoiceSpec14562]? = nil
    ) {
        self.itemKey = itemKey
        self.position = position
        self.kind = kind
        self.prompt = prompt
        self.question = question
        self.card = card
        self.choices = choices
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        itemKey = try c.decode(String.self, forKey: .itemKey)
        position = try c.decode(Int.self, forKey: .position)
        kind = try c.decode(String.self, forKey: .kind)
        let decodedQuestion = try c.decodeIfPresent(String.self, forKey: .question)
        let decodedPrompt = try c.decodeIfPresent(String.self, forKey: .prompt)
        question = decodedQuestion
        prompt = decodedPrompt ?? decodedQuestion ?? ""
        card = try c.decode(UnifiedCardPayload14562.self, forKey: .card)
        choices = try c.decodeIfPresent([LabelChoiceSpec14562].self, forKey: .choices)
    }
}

nonisolated struct UnifiedLabelExample14562: Codable, Sendable, Equatable, Identifiable {
    let itemKey: String
    let kind: String
    let prompt: String
    let card: UnifiedCardPayload14562
    let choices: [LabelChoiceSpec14562]?
    let correctAnswer: String
    let ruleTip: String
    let explanation: String

    var id: String { itemKey }

    init(
        itemKey: String,
        kind: String,
        prompt: String,
        card: UnifiedCardPayload14562,
        choices: [LabelChoiceSpec14562]? = nil,
        correctAnswer: String,
        ruleTip: String,
        explanation: String
    ) {
        self.itemKey = itemKey
        self.kind = kind
        self.prompt = prompt
        self.card = card
        self.choices = choices
        self.correctAnswer = correctAnswer
        self.ruleTip = ruleTip
        self.explanation = explanation
    }
}

nonisolated struct UnifiedBatchSummaryOption14562: Codable, Sendable, Equatable, Identifiable {
    let batchId: String
    let surface: String
    let questionKind: String
    let title: String
    let shortLabel: String
    let intro: String
    let exampleCount: Int
    let totalItems: Int
    let completedCount: Int
    let usedFor: String?

    init(
        batchId: String,
        surface: String,
        questionKind: String,
        title: String,
        shortLabel: String,
        intro: String,
        exampleCount: Int,
        totalItems: Int,
        completedCount: Int,
        usedFor: String? = nil
    ) {
        self.batchId = batchId
        self.surface = surface
        self.questionKind = questionKind
        self.title = title
        self.shortLabel = shortLabel
        self.intro = intro
        self.exampleCount = exampleCount
        self.totalItems = totalItems
        self.completedCount = completedCount
        self.usedFor = usedFor
    }

    var id: String { batchId }

    var remainingCount: Int {
        max(0, totalItems - completedCount)
    }

    var isDailyTriage: Bool {
        batchId.hasPrefix("label-triage-daily-")
    }
}

nonisolated struct CheckScoreSummary14562: Codable, Sendable, Equatable {
    let checksCorrect: Int
    let checksTotal: Int
    let accuracyPct: Double?
}

nonisolated struct AnswerCheckFeedback14562: Codable, Sendable, Equatable {
    let isCheck: Bool
    let checkKind: String?
    let caught: Bool?
    let expectedAnswer: String?
    let line: String?
}

nonisolated struct UnifiedBatchListResponse14562: Codable, Sendable, Equatable {
    let grader: String?
    let allowedCategories: [String]?
    let dailyStreak: Int?
    let flaggedResolvedCount: Int?
    let flaggedResolvedMessage: String?
    let dailyStatusMessage: String?
    let batches: [UnifiedBatchSummaryOption14562]
}

nonisolated struct UnifiedBatchDetailResponse14562: Codable, Sendable, Equatable {
    let batchId: String
    let surface: String
    let questionKind: String
    let title: String
    let shortLabel: String
    let intro: String
    let instructions: [String]
    let choices: [LabelChoiceSpec14562]
    let examples: [UnifiedLabelExample14562]
    let totalItems: Int
    let alreadyCompleted: Int
    let checkScore: CheckScoreSummary14562?
    let dailyStreak: Int?
    let flaggedResolvedCount: Int?
    let flaggedResolvedMessage: String?
    let items: [UnifiedLabelItem14562]
    let usedFor: String?

    init(
        batchId: String,
        surface: String,
        questionKind: String,
        title: String,
        shortLabel: String,
        intro: String,
        instructions: [String],
        choices: [LabelChoiceSpec14562],
        examples: [UnifiedLabelExample14562],
        totalItems: Int,
        alreadyCompleted: Int,
        checkScore: CheckScoreSummary14562?,
        dailyStreak: Int?,
        flaggedResolvedCount: Int?,
        flaggedResolvedMessage: String?,
        items: [UnifiedLabelItem14562],
        usedFor: String? = nil
    ) {
        self.batchId = batchId
        self.surface = surface
        self.questionKind = questionKind
        self.title = title
        self.shortLabel = shortLabel
        self.intro = intro
        self.instructions = instructions
        self.choices = choices
        self.examples = examples
        self.totalItems = totalItems
        self.alreadyCompleted = alreadyCompleted
        self.checkScore = checkScore
        self.dailyStreak = dailyStreak
        self.flaggedResolvedCount = flaggedResolvedCount
        self.flaggedResolvedMessage = flaggedResolvedMessage
        self.items = items
        self.usedFor = usedFor
    }

    func effectiveChoices(for item: UnifiedLabelItem14562) -> [LabelChoiceSpec14562] {
        if let itemChoices = item.choices, !itemChoices.isEmpty {
            return itemChoices
        }
        return choices
    }

    func effectivePrompt(for item: UnifiedLabelItem14562) -> String {
        let trimmedPrompt = item.prompt.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedPrompt.isEmpty {
            return item.prompt
        }
        if let q = item.question?.trimmingCharacters(in: .whitespacesAndNewlines), !q.isEmpty {
            return item.question ?? intro
        }
        return intro
    }
}

nonisolated struct UnifiedLabelAnswerRequest14562: Codable, Sendable, Equatable {
    let batchId: String
    let grader: String?
    let expert: Bool
    let position: Int
    let itemKey: String
    let answer: String
    let note: String?
}

nonisolated struct UnifiedLabelAnswerResponse14562: Codable, Sendable, Equatable {
    let status: String
    let batchId: String
    let surface: String
    let itemKey: String
    let position: Int
    let answer: String
    let grader: String
    let expert: Bool
    let checkFeedback: AnswerCheckFeedback14562?
    let checkScore: CheckScoreSummary14562?
    let dailyStreak: Int?
}
