import Foundation

/// Pure search disambiguation (`840: D` Part 1) and catalog completion filtering
/// (`840: D` Part 2) shared between `SearchView`, `SearchViewModel`, and Mac
/// keyboard navigation. Kept free of SwiftUI so both rules are deterministically
/// unit-tested.
enum SearchTypeChoices840D {

    enum Kind: String, CaseIterable, Equatable, Hashable, Sendable {
        case collection
        case eventConcept = "event_concept"
        case team
        case event
        case futures

        var label: String {
            switch self {
            case .collection: return "Collections"
            case .eventConcept: return "Events"
            case .team: return "Teams"
            case .event: return "Games"
            case .futures: return "Markets"
            }
        }

        var singularLabel: String {
            switch self {
            case .collection: return "Collection"
            case .eventConcept: return "Event"
            case .team: return "Team"
            case .event: return "Game"
            case .futures: return "Market"
            }
        }
    }

    struct GroupSummary: Identifiable, Equatable, Sendable {
        let kind: Kind
        let label: String
        let singularLabel: String
        let count: Int

        var id: Kind { kind }
    }

    struct ExactTitleHit: Equatable, Sendable {
        let kind: Kind
        let title: String
    }

    enum Mode: Equatable, Sendable {
        case empty
        case singleType
        case exactHit
        case labeledChoices
    }

    struct Decision: Equatable, Sendable {
        let mode: Mode
        let groups: [GroupSummary]
        let uniqueExactHit: ExactTitleHit?
    }

    static let kindOrder: [Kind] = [.collection, .eventConcept, .team, .event, .futures]

    /// The sections in the order a reader sees them, for the page and for the Mac arrow keys. The
    /// kind of a unique exact title leads; with none, Teams lead when the words name a team (#15792);
    /// the rest keep `kindOrder`. A picked type draws alone. Same order as `frontend/app/search/page.tsx`.
    nonisolated static func sectionOrder(activeFilter: Kind?, exactHit: Kind?, namesTeam: Bool) -> [Kind] {
        if let activeFilter { return [activeFilter] }
        let lead: Kind? = exactHit ?? (namesTeam ? .team : nil)
        guard let lead else { return kindOrder }
        return [lead] + kindOrder.filter { $0 != lead }
    }

    /// Normalize a result title or query for exact-title matching.
    ///
    /// Keeps any Unicode letter or digit distinct (avoiding collapsing two
    /// non-Latin titles to an empty or shared string) while collapsing apostrophes
    /// and punctuation runs identically to `frontend/lib/searchTypeChoices.ts`.
    nonisolated static func normalizeTitle(_ value: String) -> String {
        let stripped = value
            .precomposedStringWithCanonicalMapping
            .lowercased()
            .replacingOccurrences(of: "'", with: "")
            .replacingOccurrences(of: "’", with: "")
            .replacingOccurrences(of: "`", with: "")
        var result = ""
        var pendingSpace = false
        for scalar in stripped.unicodeScalars {
            if CharacterSet.letters.contains(scalar) || CharacterSet.decimalDigits.contains(scalar) {
                if pendingSpace && !result.isEmpty {
                    result.append(" ")
                }
                result.unicodeScalars.append(scalar)
                pendingSpace = false
            } else {
                pendingSpace = true
            }
        }
        return result
    }

    nonisolated private static func eventCandidateTitles(_ event: SearchEvent) -> [String] {
        let away = event.awayTeam.trimmingCharacters(in: .whitespacesAndNewlines)
        let home = event.homeTeam.trimmingCharacters(in: .whitespacesAndNewlines)
        var candidates: [String] = []
        if !away.isEmpty && !home.isEmpty {
            candidates.append("\(away) vs \(home)")
            candidates.append("\(away) at \(home)")
            candidates.append("\(away) v \(home)")
        } else if !away.isEmpty {
            candidates.append(away)
        } else if !home.isEmpty {
            candidates.append(home)
        }
        return candidates
    }

    /// Classify submitted search results under `840: D`:
    /// - Only count rows that actually render on iPhone (`team.slug != nil`,
    ///   novel `event_concept` with `marketId != nil`, valid collections, events,
    ///   grouped `futures_families` + remaining flat futures).
    /// - One result type present (or an active `numberSearch`) -> `.singleType`.
    /// - Two or more types and one unique exact title match -> `.exactHit`.
    /// - Two or more types and zero or >= 2 exact matches -> `.labeledChoices`.
    nonisolated static func classify(
        query: String,
        linkedTeams: [SearchTeam],
        events: [SearchEvent],
        flatFutures: [SearchFuturesMarket],
        families: [SearchFuturesFamily],
        novelConcepts: [SearchEventConcept],
        collections: [ContainerDiscoveryEntry],
        isNumberSearch: Bool
    ) -> Decision {
        var futuresById: [Int: SearchFuturesMarket] = [:]
        for market in flatFutures { futuresById[market.id] = market }
        for family in families {
            futuresById[family.headline.id] = family.headline
            for member in family.members {
                futuresById[member.id] = member
            }
        }

        // iOS SearchView loads and renders one page of `events`, so Games counts
        // `events.count` (matching the Games section header and drawn rows) rather
        // than `pagination.totalResults`.
        let counts: [Kind: Int] = [
            .collection: collections.count,
            .eventConcept: novelConcepts.count,
            .team: linkedTeams.count,
            .event: events.count,
            .futures: families.count + flatFutures.count,
        ]

        let groups: [GroupSummary] = kindOrder.compactMap { kind in
            guard let count = counts[kind], count > 0 else { return nil }
            return GroupSummary(
                kind: kind,
                label: kind.label,
                singularLabel: kind.singularLabel,
                count: count
            )
        }

        if groups.isEmpty {
            return Decision(mode: .empty, groups: [], uniqueExactHit: nil)
        }

        if isNumberSearch {
            return Decision(mode: .singleType, groups: groups, uniqueExactHit: nil)
        }

        let normQuery = normalizeTitle(query)
        var exactHits: [ExactTitleHit] = []
        if !normQuery.isEmpty {
            for col in collections {
                let title = col.collection.name.trimmingCharacters(in: .whitespacesAndNewlines)
                if !title.isEmpty && normalizeTitle(title) == normQuery {
                    exactHits.append(ExactTitleHit(kind: .collection, title: title))
                }
            }
            for concept in novelConcepts {
                if normalizeTitle(concept.name) == normQuery {
                    exactHits.append(ExactTitleHit(kind: .eventConcept, title: concept.name))
                }
            }
            for team in linkedTeams {
                if normalizeTitle(team.name) == normQuery {
                    exactHits.append(ExactTitleHit(kind: .team, title: team.name))
                }
            }
            for event in events {
                if let matched = eventCandidateTitles(event).first(where: { normalizeTitle($0) == normQuery }) {
                    exactHits.append(ExactTitleHit(kind: .event, title: matched))
                }
            }
            for market in futuresById.values {
                if normalizeTitle(market.name) == normQuery {
                    exactHits.append(ExactTitleHit(kind: .futures, title: market.name))
                }
            }
        }

        let uniqueExactHit = exactHits.count == 1 ? exactHits[0] : nil
        if groups.count < 2 {
            return Decision(mode: .singleType, groups: groups, uniqueExactHit: uniqueExactHit)
        }
        if let uniqueExactHit {
            return Decision(mode: .exactHit, groups: groups, uniqueExactHit: uniqueExactHit)
        }
        return Decision(mode: .labeledChoices, groups: groups, uniqueExactHit: nil)
    }
}

enum SearchCompletionsLogic840D {
    nonisolated static func typeLabel(for type: String) -> String {
        switch type {
        case "team": return "Team"
        case "event": return "Game"
        default: return "Market"
        }
    }

    nonisolated static func normalizeCompletionKey(_ value: String) -> String {
        value
            .lowercased()
            .split(whereSeparator: \.isWhitespace)
            .joined(separator: " ")
    }

    /// Keep catalog completions not already identically surfaced in `suggestions`,
    /// preserving order and deduplicating case/whitespace-insensitively (`840: D`).
    nonisolated static func filterCatalogCompletions(
        _ completions: [SearchCompletion840D],
        against suggestions: [TypeaheadSuggestion],
        limit: Int = 5
    ) -> [SearchCompletion840D] {
        guard limit > 0 else { return [] }
        let shownTitles = Set(suggestions.map { normalizeCompletionKey($0.text) })
        var seen = Set<String>()
        var kept: [SearchCompletion840D] = []
        for item in completions {
            let key = normalizeCompletionKey(item.text)
            guard !key.isEmpty,
                  !shownTitles.contains(key),
                  seen.insert(key).inserted else {
                continue
            }
            kept.append(item)
            if kept.count >= limit { break }
        }
        return kept
    }
}
