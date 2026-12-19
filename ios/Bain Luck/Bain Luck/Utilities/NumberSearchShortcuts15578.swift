import Foundation

/// `#15578` / `#12297` — Shared chance-based search shortcuts, query recognizer,
/// range/gap explanations, and Siri answer formatter.
/// Mirrors `backend/app/utils/explicit_search.py::number_search_intent`.
nonisolated struct NumberSearchShortcut15578: Identifiable, Equatable, Sendable {
    let id: String
    let title: String
    let query: String
    let icon: String
    let explanation: String
}

nonisolated enum NumberSearchShortcuts15578 {
    enum Kind: String, Equatable, Sendable {
        case closeRaces = "close_races"
        case aroundChance = "around_chance"
        case bigLeads = "big_leads"
        case longShots = "long_shots"
    }

    struct ParsedIntent: Equatable, Sendable {
        let kind: Kind
        let targetPct: Int?
        let category: String?

        var normalizedQuery: String {
            let base: String
            switch kind {
            case .closeRaces:
                base = "close races"
            case .aroundChance:
                base = "around \(targetPct ?? 50)%"
            case .bigLeads:
                base = "big leads"
            case .longShots:
                base = "long shots"
            }
            if let category, !category.isEmpty {
                return "\(base) in \(category)"
            }
            return base
        }
    }

    static let all: [NumberSearchShortcut15578] = [
        NumberSearchShortcut15578(
            id: "close_races",
            title: "Close races",
            query: "close races",
            icon: "equal.circle.fill",
            explanation: "Top two within 5 points"
        ),
        NumberSearchShortcut15578(
            id: "around_chance",
            title: "Around 40%",
            query: "around 40%",
            icon: "scope",
            explanation: "37% to 43%, nearest first"
        ),
        NumberSearchShortcut15578(
            id: "big_leads",
            title: "Big leads",
            query: "big leads",
            icon: "arrow.up.right.circle.fill",
            explanation: "Leader 30+ points ahead"
        ),
        NumberSearchShortcut15578(
            id: "long_shots",
            title: "Long shots",
            query: "long shots",
            icon: "sparkles",
            explanation: "Yes/no at 10% or less"
        ),
    ]

    /// Recognizes `"close races"`, `"big leads"`, `"long shots"`, and `"around N%"` / `"near N%"`,
    /// optionally followed by `"in <category>"`. Never matches bare numbers, years, or currency.
    static func parseIntentQuery(_ raw: String) -> ParsedIntent? {
        var tokens = raw
            .lowercased()
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        guard !tokens.isEmpty else { return nil }
        if var last = tokens.last, last.hasSuffix("?"), !last.hasSuffix("??") {
            last.removeLast()
            tokens.removeLast()
            if !last.isEmpty {
                tokens.append(last)
            }
        }
        guard !tokens.isEmpty else { return nil }

        let phraseTokens: [String]
        let category: String?
        if let inIdx = tokens.firstIndex(of: "in") {
            let catSlice = tokens[(inIdx + 1)...]
            guard !catSlice.isEmpty else { return nil }
            category = catSlice.joined(separator: " ")
            phraseTokens = Array(tokens[..<inIdx])
        } else {
            category = nil
            phraseTokens = tokens
        }

        switch phraseTokens {
        case ["close", "races"]:
            return ParsedIntent(kind: .closeRaces, targetPct: nil, category: category)
        case ["big", "leads"]:
            return ParsedIntent(kind: .bigLeads, targetPct: nil, category: category)
        case ["long", "shots"]:
            return ParsedIntent(kind: .longShots, targetPct: nil, category: category)
        default:
            break
        }

        if phraseTokens.count == 2,
           phraseTokens[0] == "around" || phraseTokens[0] == "near" {
            let pctToken = phraseTokens[1]
            guard pctToken.hasSuffix("%") else { return nil }
            let digits = String(pctToken.dropLast())
            guard (1...3).contains(digits.count),
                  digits.allSatisfy(\.isASCIINumber),
                  let target = Int(digits),
                  (0...100).contains(target) else {
                return nil
            }
            return ParsedIntent(kind: .aroundChance, targetPct: target, category: category)
        }
        return nil
    }

    static func normalizedQuery(for raw: String) -> String? {
        parseIntentQuery(raw)?.normalizedQuery
    }

    static func isNumberSearchQuery(_ raw: String) -> Bool {
        parseIntentQuery(raw) != nil
    }

    static func title(for meta: SearchNumberSearchMeta15578) -> String {
        switch Kind(rawValue: meta.kind) {
        case .closeRaces:
            return "Close races"
        case .aroundChance:
            return "Around \(meta.targetPct ?? 50)%"
        case .bigLeads:
            return "Big leads"
        case .longShots:
            return "Long shots"
        case nil:
            return "Chance search"
        }
    }

    static func resultsExplanation(for meta: SearchNumberSearchMeta15578, categoryDisplay: String? = nil) -> String {
        let base: String
        switch Kind(rawValue: meta.kind) {
        case .closeRaces:
            base = "Top two outcomes within 5 points, smallest gap first."
        case .aroundChance:
            let target = min(100, max(0, meta.targetPct ?? 50))
            let low = max(0, target - 3)
            let high = min(100, target + 3)
            base = "Outcomes within 3 points of \(target)% (\(low)% to \(high)%), nearest first."
        case .bigLeads:
            base = "Leader 30 points or more ahead, largest gap first."
        case .longShots:
            base = "Open yes/no outcomes at 10% or less, smallest chance first."
        case nil:
            base = "Open outcomes ranked by chance."
        }
        if let categoryDisplay, !categoryDisplay.isEmpty {
            return "\(base) Filtered to \(categoryDisplay)."
        }
        return base
    }

    static func cardReasonLabel(for ns: SearchFuturesNumberSearch15578) -> String? {
        switch Kind(rawValue: ns.kind) {
        case .closeRaces, .bigLeads:
            guard let gap = ns.gapPct, gap.isFinite, gap >= 0 else { return nil }
            if gap < 0.05 { return "Tied (0 pt gap)" }
            return "\(formattedOneDecimal(gap)) pt gap"
        case .aroundChance, .longShots:
            guard let chance = ns.chancePct, chance.isFinite, (0...100).contains(chance) else { return nil }
            return "\(formattedOneDecimal(chance))% chance"
        case nil:
            return nil
        }
    }

    static func formattedOneDecimal(_ value: Double) -> String {
        let rounded = (value * 10.0).rounded() / 10.0
        if rounded.truncatingRemainder(dividingBy: 1.0) == 0 {
            return String(Int(rounded))
        }
        return String(format: "%.1f", rounded)
    }

    /// Spoken summary for Siri/Shortcuts number searches using only served Search results.
    static func spokenSummary(query: String, response: SearchResponse?, failed: Bool) -> String {
        if failed || response == nil || (response?.degraded?.contains("futures") == true) {
            return "Couldn't finish searching \(query) right now. Bain Luck opened Search so you can try again."
        }
        guard let futures = response?.futures, !futures.isEmpty else {
            return "No matches found for \(query)."
        }
        let top = futures.prefix(3).map { market -> String in
            if let ns = market.numberSearch, let reason = cardReasonLabel(for: ns) {
                return "\(market.name), \(reason)"
            }
            return market.name
        }
        let count = futures.count
        let noun = count == 1 ? "match" : "matches"
        return "Found \(count) \(noun) for \(query): \(top.joined(separator: "; "))."
    }
}

private extension Character {
    var isASCIINumber: Bool {
        guard let scalar = unicodeScalars.first, unicodeScalars.count == 1 else { return false }
        return scalar.value >= 48 && scalar.value <= 57
    }
}
