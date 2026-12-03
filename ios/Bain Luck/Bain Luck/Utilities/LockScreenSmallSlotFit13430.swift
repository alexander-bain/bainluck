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

    /// Shared circular short-label rule for iPhone Lock Screen & Apple Watch round slots (#14342):
    /// both games and futures outcomes show a label alongside the percent (never a bare percent).
    /// When a market outcome is simply "Yes" or "No", prefer a short form of `subject` if it fits
    /// within `circularLabelLimit` so two binary markets don't look identical; otherwise keep "Yes"/"No".
    /// Labels that already fit stay verbatim; longer outcomes fall back to registered short names
    /// (`TeamShortName.short`), never synthesized initials.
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
        if lower == "yes", let rawSubject = subject {
            if let shortSub = shortBinarySubject(rawSubject, sportKey: sportKey) {
                return shortSub
            }
            return trimmed
        }
        if lower == "no", let rawSubject = subject {
            if let shortSub = shortBinarySubject(rawSubject, sportKey: sportKey) {
                let negated = "No \(shortSub)"
                if negated.count <= circularLabelLimit {
                    return negated
                }
            }
            return trimmed
        }
        if trimmed.count <= circularLabelLimit {
            return trimmed
        }
        let short = TeamShortName.short(trimmed, sportKey: sportKey).trimmingCharacters(in: .whitespacesAndNewlines)
        return short.isEmpty ? trimmed : short
    }

    private static func shortBinarySubject(_ rawSubject: String, sportKey: String?) -> String? {
        var candidate = rawSubject.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !candidate.isEmpty else { return nil }
        if candidate.hasSuffix("?") {
            candidate = String(candidate.dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        for prefix in ["Will the ", "Will ", "Is the ", "Is ", "Does the ", "Does "] {
            if candidate.range(of: prefix, options: [.anchored, .caseInsensitive]) != nil {
                candidate = String(candidate.dropFirst(prefix.count)).trimmingCharacters(in: .whitespacesAndNewlines)
                break
            }
        }
        if !candidate.isEmpty, candidate.count <= circularLabelLimit {
            return candidate
        }
        if let picked = TeamShortName.handPickedLabels[TeamShortName.handPickedKey(candidate)]?
            .trimmingCharacters(in: .whitespacesAndNewlines),
           !picked.isEmpty, picked.count <= circularLabelLimit {
            return picked
        }
        return nil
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
