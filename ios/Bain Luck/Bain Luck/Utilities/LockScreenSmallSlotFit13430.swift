import Foundation

/// #13430 — Shared small Lock Screen & Watch complication fitting rules.
///
/// Single source of truth for what can fit inside `accessoryCircular` and
/// `accessoryCorner` slots (both iPhone Lock Screen and Apple Watch faces),
/// compiled identically by `BainLuckWidget`, `BainLuckComplication`,
/// `BainLuckWatch Watch App`, and `BainLuckTests`.
nonisolated enum LockScreenSmallSlotPhase13430: String, Equatable, Sendable {
    case current
    case lastRecorded
    case openingLine
    case result
    case noResult
    case unavailable
}

nonisolated struct LockScreenSmallSlotRow13430: Equatable, Sendable {
    let label: String
    let shortLabel: String

    init(label: String, shortLabel: String) {
        self.label = label
        self.shortLabel = shortLabel
    }
}

nonisolated struct LockScreenSmallSlotModel13430: Equatable, Sendable {
    /// Short subject label inside the circular gauge or stacked circle ("BAL", "DET", "Draw").
    let subjectLabel: String
    /// Concise curved bezel label for the Watch corner complication ("BAL", "DET", "Newsom").
    let cornerLabel: String
    /// Fitted primary value ("74%", "<1%", "Won", "Draw", "Final", "Unknown", "—"), never exceeding `ringLimit` chars.
    let value: String
    /// Fractional gauge fill (`0...1`) when a live/upcoming percent gauge applies; `nil` for settled/verdict slots.
    let gaugeShare: Double?
    /// Whether this reading represents a two-sided game (vs a futures/proposition market).
    let isGame: Bool
    /// Complete spoken label for VoiceOver.
    let accessibilityText: String

    init(
        subjectLabel: String,
        cornerLabel: String,
        value: String,
        gaugeShare: Double?,
        isGame: Bool,
        accessibilityText: String
    ) {
        self.subjectLabel = subjectLabel
        self.cornerLabel = cornerLabel
        self.value = value
        self.gaugeShare = gaugeShare
        self.isGame = isGame
        self.accessibilityText = accessibilityText
    }
}

nonisolated enum LockScreenSmallSlotFit13430 {
    /// Verdicts that share a line with the outcome name on Lock Screen rectangles.
    static let shortVerdicts: Set<String> = ["Won", "Lost", "Draw"]
    /// The longest word a circular or corner slot value holds whole ("Unknown").
    static let ringLimit = 7
    /// Longest subject label a circular gauge notch or stacked ring holds directly before shortening.
    static let circularLabelLimit = 8

    private static let handPickedSubjectLabels: [String: String] = [
        "unemployment": "Jobless",
    ]

    /// Shared circular short-label rule for iPhone Lock Screen & Apple Watch round slots (#14342, #14461):
    /// both games and futures outcomes show a label alongside the percent (never a bare percent).
    /// For yes-or-no markets with a subject, `"Yes"` or `"No"` never stands alone when a clean short subject
    /// fits: the subject is shortened by Watch `#14339`/`#14365` header rules without mid-word cuts. Multi-outcome
    /// markets keep the outcome's short label as before.
    static func circularSubjectLabel(
        _ label: String,
        subject: String? = nil,
        isGame: Bool,
        sportKey: String? = nil
    ) -> String {
        let trimmed = label.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        if isGame {
            return trimmed
        }
        let lower = trimmed.lowercased()
        if lower == "yes" {
            if let shortSub = shortBinarySubject(
                subject,
                limit: circularLabelLimit,
                sportKey: sportKey,
                allowMidWordTruncation: false
            ) {
                return shortSub
            }
            return trimmed
        }
        if lower == "no" {
            let negatedPrefix = "No "
            // Measure the whole subject at circularLabelLimit first so a multi-word subject like
            // "Rate Cut" does not get truncated to "No Rate" when only "Rate" fits after "No ".
            if let shortSub = shortBinarySubject(
                subject,
                limit: circularLabelLimit,
                sportKey: sportKey,
                allowMidWordTruncation: false
            ) {
                let negated = "\(negatedPrefix)\(shortSub)"
                if negated.count <= circularLabelLimit {
                    return negated
                }
            }
            return trimmed
        }
        if trimmed.count <= circularLabelLimit {
            return trimmed
        }
        if let rawSubject = subject?.trimmingCharacters(in: .whitespacesAndNewlines),
           !rawSubject.isEmpty,
           trimmed.caseInsensitiveCompare(rawSubject) == .orderedSame {
            let compacted = compactMarketTitle(
                rawSubject,
                limit: circularLabelLimit,
                sportKey: sportKey,
                allowMidWordTruncation: false
            )
            return compacted.isEmpty ? trimmed : compacted
        }
        let short = TeamShortName.short(trimmed, sportKey: sportKey).trimmingCharacters(in: .whitespacesAndNewlines)
        return short.isEmpty ? trimmed : short
    }

    private static let nonPersonBoundaryWords: Set<String> = [
        "party", "before", "after", "no", "yes", "cut", "hold", "above", "below",
        "over", "under", "rate", "rates", "change", "unchanged", "more", "less",
        "none", "other", "tie", "draw", "between", "by", "in", "on", "at", "for",
        "the", "a", "an", "of", "to", "will", "win", "winner", "nominee", "nomination",
        "champion", "title", "recession", "election", "house", "senate", "control",
        "shutdown", "inflation", "tariff", "tariffs", "ceasefire", "deal", "ban",
        "default", "points", "goals", "total", "spread", "index", "price", "market",
        "open", "close", "day", "week", "month", "year", "january", "february",
        "march", "april", "june", "july", "august", "september", "october",
        "november", "december", "q1", "q2", "q3", "q4",
    ]

    private static let middleSurnameParticles: Set<String> = [
        "de", "da", "del", "la", "van", "von",
    ]

    static func looksLikePersonOrTeamName(_ words: [String]) -> Bool {
        guard (2...4).contains(words.count),
              let first = words.first,
              let last = words.last else {
            return false
        }
        let cleanFirst = first.trimmingCharacters(in: .punctuationCharacters).lowercased()
        let cleanLast = last.trimmingCharacters(in: .punctuationCharacters).lowercased()
        if nonPersonBoundaryWords.contains(cleanFirst) || nonPersonBoundaryWords.contains(cleanLast) {
            return false
        }
        for (index, word) in words.enumerated() {
            if word.contains("$") || word.contains("%") {
                return false
            }
            let isLast = index == words.count - 1
            let isMiddle = index > 0 && index < words.count - 1
            if word.contains(where: \.isNumber) {
                let startsWithDigit = word.unicodeScalars.first.map { CharacterSet.decimalDigits.contains($0) } ?? false
                let hasLetter = word.unicodeScalars.contains { CharacterSet.letters.contains($0) }
                if isLast && startsWithDigit && hasLetter {
                    continue
                }
                return false
            }
            if isMiddle && middleSurnameParticles.contains(word.lowercased()) {
                continue
            }
            guard let firstScalar = word.unicodeScalars.first(where: { CharacterSet.letters.contains($0) }),
                  CharacterSet.uppercaseLetters.contains(firstScalar) else {
                return false
            }
        }
        return true
    }

    /// #13339 / #14339 / #14365 / #14461 — Single shared short-title compaction for
    /// Watch complications and iPhone Lock Screen widgets.
    static func compactMarketTitle(
        _ rawTitle: String,
        limit: Int,
        sportKey: String? = nil,
        allowRegisteredShortNames: Bool = false,
        allowMidWordTruncation: Bool = true
    ) -> String {
        var text = rawTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, limit > 0 else { return "" }
        if text.hasSuffix("?") {
            text = String(text.dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        let prefixes = [
            "Who will win the ", "Who will win ",
            "Which team will win the ", "Which team will win ",
            "Which country will win the ", "Which country will win ",
            "Will the ", "Will ", "Is the ", "Is ", "Does the ", "Does "
        ]
        for prefix in prefixes where text.range(of: prefix, options: [.anchored, .caseInsensitive]) != nil {
            text = String(text.dropFirst(prefix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            break
        }
        if text.count <= limit { return text }

        if allowRegisteredShortNames {
            if let pickedSubject = handPickedSubjectLabels[text.lowercased()],
               !pickedSubject.isEmpty, pickedSubject.count <= limit {
                return pickedSubject
            }
            if let picked = TeamShortName.handPickedLabels[TeamShortName.handPickedKey(text)]?
                .trimmingCharacters(in: .whitespacesAndNewlines),
               !picked.isEmpty, picked.count <= limit {
                return picked
            }
            let rawWords = text.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
            if looksLikePersonOrTeamName(rawWords) {
                let short = TeamShortName.short(text, sportKey: sportKey).trimmingCharacters(in: .whitespacesAndNewlines)
                if !short.isEmpty, short.count <= limit {
                    return short
                }
            }
            if rawWords.count >= 2 {
                for len in stride(from: min(3, rawWords.count), through: 2, by: -1) {
                    let prefixWords = Array(rawWords.prefix(len))
                    let prefixPhrase = prefixWords.joined(separator: " ")
                    if let picked = TeamShortName.handPickedLabels[TeamShortName.handPickedKey(prefixPhrase)]?
                        .trimmingCharacters(in: .whitespacesAndNewlines),
                       !picked.isEmpty, picked.count <= limit {
                        return picked
                    }
                    if looksLikePersonOrTeamName(prefixWords) {
                        let short = TeamShortName.short(prefixPhrase, sportKey: sportKey).trimmingCharacters(in: .whitespacesAndNewlines)
                        if !short.isEmpty, short.count <= limit {
                            return short
                        }
                    }
                }
            }
        }

        let tokens = text.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        if tokens.count > 1, let first = tokens.first, first.count == 4, Int(first) != nil {
            let withoutLeadingYear = tokens.dropFirst().joined(separator: " ")
            if !withoutLeadingYear.isEmpty {
                text = withoutLeadingYear
            }
        }
        if text.count <= limit { return text }

        let replacements: [(String, String)] = [
            ("Presidential Election", "President"),
            ("Democratic Nominee", "Dem Nominee"),
            ("Republican Nominee", "Rep Nominee"),
            ("Championship", "Champ"),
            ("Conference", "Conf"),
            ("Eastern ", "East "),
            ("Western ", "West "),
            ("Northern ", "North "),
            ("Southern ", "South ")
        ]
        for (target, replacement) in replacements {
            if text.count <= limit { break }
            text = text.replacingOccurrences(of: target, with: replacement)
        }
        if text.count <= limit { return text }

        for suffix in [" Winner", " winner"] where text.hasSuffix(suffix) {
            let trimmedSuffix = String(text.dropLast(suffix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedSuffix.isEmpty {
                text = trimmedSuffix
                if text.count <= limit { return text }
            }
        }

        if allowRegisteredShortNames {
            if let pickedSubject = handPickedSubjectLabels[text.lowercased()],
               !pickedSubject.isEmpty, pickedSubject.count <= limit {
                return pickedSubject
            }
            if let picked = TeamShortName.handPickedLabels[TeamShortName.handPickedKey(text)]?
                .trimmingCharacters(in: .whitespacesAndNewlines),
               !picked.isEmpty, picked.count <= limit {
                return picked
            }
        }

        let compactLinkers: [(String, String)] = [
            (" be above ", " above "),
            (" be below ", " below "),
            (" be over ", " over "),
            (" be under ", " under "),
            (" be at least ", " at least "),
            (" be by ", " by "),
            (" be in ", " in "),
            (" be on ", " on "),
        ]
        for (target, replacement) in compactLinkers {
            if text.count <= limit { break }
            text = text.replacingOccurrences(of: target, with: replacement)
        }
        if text.count <= limit { return text }

        let words = text.split(separator: " ", omittingEmptySubsequences: true).map(String.init)
        var kept: [String] = []
        var total = 0
        for word in words {
            let added = kept.isEmpty ? word.count : word.count + 1
            if total + added <= limit {
                kept.append(word)
                total += added
            } else {
                break
            }
        }
        let containsDigit: (String) -> Bool = { $0.contains(where: \.isNumber) }
        if !kept.contains(where: containsDigit),
           let numIdx = words.firstIndex(where: containsDigit),
           let subject = words.first,
           numIdx > 0 {
            let numberToken = words[numIdx]
            let prevWord = numIdx >= 2 ? words[numIdx - 1] : nil
            if let prevWord {
                let withConnector = "\(subject) \(prevWord) \(numberToken)"
                if withConnector.count <= limit {
                    kept = [subject, prevWord, numberToken]
                } else if "\(subject) \(numberToken)".count <= limit {
                    kept = [subject, numberToken]
                }
            } else if "\(subject) \(numberToken)".count <= limit {
                kept = [subject, numberToken]
            }
        }
        let hangingWords: Set<String> = [
            "above", "below", "over", "under", "before", "after", "by", "be",
            "the", "a", "an", "of", "to", "win", "for", "in", "on", "at",
            "with", "from", "is", "are", "and", "or", "will", "as",
        ]
        while kept.count > 1 {
            let tail = kept.last!.trimmingCharacters(in: .punctuationCharacters).lowercased()
            if hangingWords.contains(tail) {
                kept.removeLast()
            } else {
                break
            }
        }
        if !kept.isEmpty {
            return kept.joined(separator: " ")
        }
        return allowMidWordTruncation ? String(text.prefix(limit)) : ""
    }

    private static func shortBinarySubject(
        _ rawSubject: String?,
        limit: Int,
        sportKey: String?,
        allowMidWordTruncation: Bool = true
    ) -> String? {
        guard let rawSubject, limit > 0 else { return nil }
        let trimmed = rawSubject.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let shortened = compactMarketTitle(
            trimmed,
            limit: limit,
            sportKey: sportKey,
            allowRegisteredShortNames: true,
            allowMidWordTruncation: allowMidWordTruncation
        )
        return shortened.isEmpty ? nil : shortened
    }

    /// Opening lines and non-price states cannot fill a percentage ring without a caption.
    static func allowsRingValue(phase: LockScreenSmallSlotPhase13430) -> Bool {
        phase != .openingLine
    }

    /// Circular / corner slot value: a percentage figure, a verdict within `ringLimit`,
    /// or a short safe word standing for a longer venue/settlement phrase.
    static func ringValue(
        phase: LockScreenSmallSlotPhase13430,
        headlineExists: Bool,
        figure: String?,
        verdict: String?,
        rows: [LockScreenSmallSlotRow13430]
    ) -> String {
        guard allowsRingValue(phase: phase), headlineExists else {
            return phase == .noResult ? "Final" : "—"
        }
        if phase == .unavailable { return "—" }
        guard let verdict else { return figure ?? "—" }
        if shortVerdicts.contains(verdict) || verdict.count <= ringLimit { return verdict }
        if phase == .noResult { return "Unknown" }
        if let side = rows.first(where: { $0.label == verdict || $0.label + " wins" == verdict }),
           side.shortLabel.count <= ringLimit {
            return side.shortLabel
        }
        return "—"
    }
}
