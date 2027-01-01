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

/// Call 380 item 3 (#15876, parity with web `frontend/lib/ranking/fixReasons.ts` PR #15884):
/// three one-tap Fix reasons prefixed onto the existing labeling `note` field.
nonisolated struct FixReasonOption14562: Sendable, Equatable, Identifiable {
    let id: String
    let tag: String
    let label: String
}

nonisolated enum DailyLabelFixReasons14562 {
    static let options: [FixReasonOption14562] = [
        FixReasonOption14562(id: "name", tag: "[name]", label: "Name unclear"),
        FixReasonOption14562(id: "second", tag: "[second]", label: "Second line unclear"),
        FixReasonOption14562(id: "fact", tag: "[fact]", label: "Wrong fact"),
    ]

    static let maxNoteLength = 300
    private static let longestTagPrefixLength = (options.map(\.tag.unicodeScalars.count).max() ?? 0) + 1 // "[second] " = 9
    static let maxFixNoteInputLength = 150
    static let maxOptionalNoteInputLength = maxNoteLength - longestTagPrefixLength - maxFixNoteInputLength - 1 // 140

    /// Matches Python `len(s)` (Unicode scalar count, not Swift extended grapheme clusters)
    /// so combining marks / multi-scalar graphemes never exceed the server's 300-scalar limit.
    static func truncateToMaxScalars(_ text: String, maxScalars: Int) -> String {
        guard maxScalars > 0 else { return "" }
        guard text.unicodeScalars.count > maxScalars else { return text }
        return String(text.unicodeScalars.prefix(maxScalars))
    }

    /// The preset a saved note starts with, if it has one.
    static func tag(in note: String?) -> String? {
        guard let note else { return nil }
        return options.map(\.tag).first { note.hasPrefix($0) }
    }

    static func formatFixReasonNote(
        reasonTag: String?,
        fixText: String?,
        optionalText: String? = nil
    ) -> String {
        let cleanTag = (reasonTag ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanFix = (fixText ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanOptional = (optionalText ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        var parts: [String] = []
        if !cleanTag.isEmpty, !cleanFix.hasPrefix(cleanTag) {
            parts.append(cleanTag)
        }
        if !cleanFix.isEmpty {
            parts.append(cleanFix)
        }
        if !cleanOptional.isEmpty {
            parts.append(cleanOptional)
        }
        return truncateToMaxScalars(parts.joined(separator: " "), maxScalars: maxNoteLength)
    }
}

nonisolated struct ReaderCardRow14562: Codable, Sendable, Equatable {
    let label: String
    let percent: Int?
    let displayValue: String?
}

nonisolated struct ComparePairSide14562: Codable, Sendable, Equatable {
    let label: String
    let source: String?
    let category: String?
    let eyebrowDate: String?
    let title: String
    let headline: String?
    let layout: String?
    let previewRows: [ReaderCardRow14562]?
    let footerNote: String?
    let subtitle: String?
    let bullets: [String]?

    init(
        label: String,
        source: String? = nil,
        category: String?,
        eyebrowDate: String?,
        title: String,
        headline: String?,
        layout: String?,
        previewRows: [ReaderCardRow14562]?,
        footerNote: String?,
        subtitle: String?,
        bullets: [String]?
    ) {
        self.label = label
        self.source = source
        self.category = category
        self.eyebrowDate = eyebrowDate
        self.title = title
        self.headline = headline
        self.layout = layout
        self.previewRows = previewRows
        self.footerNote = footerNote
        self.subtitle = subtitle
        self.bullets = bullets
    }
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
    let priorAnswer: String?
    let savedAnswer: String?
    let ownerAnswer: String?

    var id: String { itemKey }

    init(
        itemKey: String,
        position: Int,
        kind: String,
        prompt: String,
        question: String? = nil,
        card: UnifiedCardPayload14562,
        choices: [LabelChoiceSpec14562]? = nil,
        priorAnswer: String? = nil,
        savedAnswer: String? = nil,
        ownerAnswer: String? = nil
    ) {
        self.itemKey = itemKey
        self.position = position
        self.kind = kind
        self.prompt = prompt
        self.question = question
        self.card = card
        self.choices = choices
        self.priorAnswer = priorAnswer
        self.savedAnswer = savedAnswer
        self.ownerAnswer = ownerAnswer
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
        priorAnswer = try c.decodeIfPresent(String.self, forKey: .priorAnswer)
        savedAnswer = try c.decodeIfPresent(String.self, forKey: .savedAnswer)
        ownerAnswer = try c.decodeIfPresent(String.self, forKey: .ownerAnswer)
    }

    /// Matches website `prior_answer ?? saved_answer ?? owner_answer` lookup (#14562 Call 387).
    var effectiveSavedAnswer: String? {
        for candidate in [priorAnswer, savedAnswer, ownerAnswer] {
            let trimmed = (candidate ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                return trimmed
            }
        }
        return nil
    }

    /// Maps stored answer keys (`"great"`, `"keep"`, `"dull"`, etc.) to reader labels, keeping
    /// Great distinct from Keep (Call 387 rule 7, parity with web `formatAnswerLabel`).
    static func formatSavedAnswerLabel(_ raw: String, choices: [LabelChoiceSpec14562] = []) -> String {
        let norm = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if let match = choices.first(where: { $0.value.lowercased() == norm }), !match.label.isEmpty {
            return match.label
        }
        switch norm {
        case "great":
            return "Great"
        case "keep":
            return "Keep"
        case "fix":
            return "Fix"
        case "dull":
            return "Dull"
        case "drop":
            return "Drop"
        case "shareable":
            return "Shareable"
        case "interesting":
            return "Interesting"
        case "neither":
            return "Neither"
        case "amazing":
            return "Amazing"
        case "fine":
            return "Fine"
        case "no":
            return "No"
        case "true":
            return "True"
        case "false":
            return "False"
        case "cant_tell":
            return "Can't tell"
        case "a", "card_a":
            return "Card A"
        case "b", "card_b":
            return "Card B"
        default:
            return raw
        }
    }

    var hasCardWords: Bool {
        if kind == "compare_pair" {
            guard let a = card.cardA, let b = card.cardB else { return false }
            return [a, b].allSatisfy {
                LabelDisplay.hasText($0.title) || LabelDisplay.hasText($0.headline ?? "")
            }
        }
        return LabelDisplay.hasText(card.title ?? "") || LabelDisplay.hasText(card.headline ?? "")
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
    var totalItems: Int
    var completedCount: Int
    var usedFor: String? = nil
    var checkScore: CheckScoreSummary14562? = nil
    var answeredCount: Int? = nil
    var skippedCount: Int? = nil

    var place: Int? = nil
    var startHere: Bool? = nil
    var recordOnly: Bool? = nil
    var optional: Bool? = nil

    var answerBreakdown: String? {
        guard let answeredCount, let skippedCount,
              answeredCount >= 0, skippedCount >= 0, completedCount >= skippedCount,
              answeredCount == completedCount - skippedCount else { return nil }
        return "\(answeredCount) answered · \(skippedCount) skipped"
    }

    mutating func sync(_ detail: UnifiedBatchDetailResponse14562) {
        guard detail.batchId == batchId else { return }
        let priorScore = totalItems == detail.totalItems && completedCount == totalItems ? checkScore : nil
        if completedCount != detail.alreadyCompleted {
            answeredCount = nil
            skippedCount = nil
        }
        totalItems = detail.totalItems
        completedCount = min(totalItems, detail.alreadyCompleted)
        usedFor = detail.usedFor ?? usedFor
        checkScore = detail.alreadyCompleted == totalItems ? detail.checkScore ?? priorScore : nil
    }

    mutating func answered(score: CheckScoreSummary14562?, skipped: Bool) {
        guard remainingCount > 0 else { return }
        if answerBreakdown != nil {
            if skipped { skippedCount? += 1 } else { answeredCount? += 1 }
        }
        completedCount += 1
        checkScore = remainingCount == 0 ? score : nil
    }

    var summaryLine: String {
        guard totalItems >= 0, (0...totalItems).contains(completedCount) else { return "Progress unavailable" }
        let status = remainingCount == 0 ? "Done" : "\(remainingCount) left"
        let breakdown = answerBreakdown
        // Ordinary sets can omit the breakdown. Skips never count as scored answers.
        let validCounts = breakdown != nil || (answeredCount == nil && skippedCount == nil)
        let checks = completedCount == totalItems && validCounts
            ? checkScore?.line(upTo: answeredCount ?? completedCount) : nil
        return [status, breakdown, checks].compactMap { $0 }.joined(separator: " · ")
    }

    var id: String { batchId }

    var remainingCount: Int {
        guard totalItems > 0 else { return 0 }
        return max(0, totalItems - max(0, completedCount))
    }

    var isDailyTriage: Bool {
        batchId.hasPrefix("label-triage-daily-")
    }
}

nonisolated struct CheckScoreSummary14562: Codable, Sendable, Equatable {
    let checksCorrect: Int
    let checksTotal: Int
    let accuracyPct: Double?

    var line: String? {
        line(upTo: .max)
    }

    func line(upTo answered: Int) -> String? {
        guard checksTotal > 0, checksTotal <= answered, (0...checksTotal).contains(checksCorrect) else { return nil }
        return "\(checksCorrect) of \(checksTotal) checks right"
    }
}

nonisolated enum LabelDisplay {
    /// Placeholder-only text can be a sequence of redacted tokens. Keep real thresholds like "<1%".
    static func hasText(_ value: String) -> Bool {
        RodeoRules14919.hasReadableWords(value)
    }

    static func finishPurpose(_ supplied: String?, title: String, answered: Int?) -> String {
        if title == "Search wording", answered == nil { return "This set tests how people ask for a market." }
        if title == "Search wording", answered == 0 {
            return "This set tests how people ask for a market. No wording was submitted."
        }
        guard let line = supplied?.trimmingCharacters(in: .whitespacesAndNewlines),
              !line.isEmpty else { return "This set does not yet list what it is used for." }
        return line
    }

    static func useSentence(_ supplied: String?, surface: String, kind: String) -> String {
        if let supplied, hasText(supplied) { return supplied }
        if kind == "claim_truth" { return "Your answers help us catch wrong facts before readers see them." }
        if kind == "compare_pair" { return "Your choices help us pick the clearer card." }
        if surface.contains("search") { return "Your choices help us put the best match first in Search." }
        if surface.contains("rodeo") || surface.contains("guess") {
            return "Your ratings help us choose better cards for the game."
        }
        if surface.contains("discover") || surface.contains("triage") {
            return "Your choices help us decide which cards belong on Discover."
        }
        return "Your answers help us find cards that need a closer look."
    }

    /// The input is a calendar day, not a timestamp to convert to the device time zone.
    static func calendarDay(_ raw: String?) -> String? {
        guard let raw, raw.count == 10, let date = try? Date(raw, strategy: .iso8601.year().month().day()),
              date.formatted(.iso8601.year().month().day()) == raw else { return nil }
        let display = DateFormatter()
        display.locale = Locale(identifier: "en_US")
        display.timeZone = TimeZone(secondsFromGMT: 0)
        display.dateFormat = "MMM d, yyyy"
        return display.string(from: date)
    }
}

/// An observation about a card after this reviewer's vote. It is not proof of cause.
nonisolated struct LabelObservedChange: Codable, Sendable, Equatable {
    let title: String
    let action: String
    let change: String
    let day: String

    var line: String? {
        guard LabelDisplay.hasText(title), let day = LabelDisplay.calendarDay(day),
              ["fix", "drop"].contains(action), ["changed", "removed"].contains(change) else { return nil }
        let outcome = change == "changed" ? "The card changed later." : "The card later left Discover."
        return "You chose \(action == "fix" ? "Fix" : "Drop") on \(day). \(outcome)"
    }
}

nonisolated struct AnswerCheckFeedback14562: Codable, Sendable, Equatable {
    let isCheck: Bool
    let checkKind: String?
    let caught: Bool?
    let expectedAnswer: String?
    let line: String?
}

nonisolated struct LabelInboxSlot: Codable, Equatable, Sendable {
    let id: String
    let place: Int
    let startHere: Bool
    let recordOnly: Bool
    var optional: Bool? = nil
    var title: String? = nil
    var finished: Bool? = nil
}

nonisolated struct UnifiedBatchListResponse14562: Codable, Sendable, Equatable {
    let grader: String?
    let allowedCategories: [String]?
    let dailyStreak: Int?
    let flaggedResolvedCount: Int?
    let flaggedResolvedMessage: String?
    let dailyStatusMessage: String?
    let batches: [UnifiedBatchSummaryOption14562]
    var inboxOrder: [LabelInboxSlot]? = nil
    var flaggedChanges: [LabelObservedChange]? = nil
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
    var flaggedChanges: [LabelObservedChange]? = nil
}

/// Only the signed-in reviewer’s own set totals. No peer records or item-level grades.
nonisolated struct LabelAssignmentSummary: Decodable, Sendable {
    let batchId: String
    let doneCount: Int
    let answeredCount: Int
    let skippedCount: Int
    let checkScore: CheckScoreSummary14562?

    func matches(batch: String, completed: Int) -> Bool {
        batchId == batch && completed == doneCount && skippedCount >= 0 &&
            skippedCount <= doneCount && answeredCount == doneCount - skippedCount &&
            (checkScore?.checksTotal ?? 0) <= answeredCount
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
    var elapsedMs: Int? = nil
    var previewReceipt: String? = nil
    var playedReason: String? = nil
    /// True only when Back reopened a saved answer (#16314). Nil is left out of the body,
    /// so a first answer is sent exactly as before.
    var revise: Bool? = nil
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
    var earningDetail: LabelEarningDetail? = nil
}

/// Sent only to the local preview. Final answers never carry the query.
nonisolated struct LabelSearchRequest: Encodable, Sendable, Equatable {
    let batchId: String
    let itemKey: String
    let position: Int
    let query: String
}

nonisolated struct LabelSearchPreview: Decodable, Sendable, Equatable {
    let batchId: String
    let itemKey: String
    let position: Int
    let receipt: String
    let firstTitle: String?

    func matches(_ request: LabelSearchRequest) -> Bool {
        batchId == request.batchId && itemKey == request.itemKey && position == request.position &&
        receipt.utf8.count == 64 && receipt.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) } &&
        firstTitle.map(LabelDisplay.hasText) != false
    }
}

nonisolated extension LabelSearchPreview {
    private enum CodingKeys: String, CodingKey { case batchId, itemKey, position, receipt, firstTitle }

    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: CodingKeys.self)
        batchId = try data.decode(String.self, forKey: .batchId)
        itemKey = try data.decode(String.self, forKey: .itemKey)
        position = try data.decode(Int.self, forKey: .position)
        receipt = try data.decode(String.self, forKey: .receipt)
        // An explicit null means no result. A missing field means a broken response.
        firstTitle = try data.decode(String?.self, forKey: .firstTitle)
    }
}
