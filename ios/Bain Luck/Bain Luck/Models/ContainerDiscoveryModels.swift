import Foundation

/// Optional, additive #9653 Browse payload. Older servers can omit the list;
/// an unknown/malformed card is ignored without erasing valid siblings.
nonisolated struct ContainerDiscoveryResponse: Decodable, Sendable {
    let collections: [ContainerHubCollection]

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        collections = try c.decodeIfPresent([Slot].self, forKey: .collections)?.compactMap(\.collection) ?? []
    }

    private enum CodingKeys: String, CodingKey { case collections }
    private nonisolated struct Slot: Decodable, Sendable {
        let collection: ContainerHubCollection?
        init(from decoder: Decoder) throws {
            collection = try? ContainerHubCollection(from: decoder)
        }
    }
}

nonisolated enum ContainerDiscoveryLeague: String, CaseIterable, Hashable, Sendable {
    case nfl, mlb

    /// Matches backend season_windows.season_string for these two leagues.
    /// UTC prevents travel/time-zone settings selecting a different edition.
    func season(asOf now: Date) -> Int {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let year = calendar.component(.year, from: now)
        let month = calendar.component(.month, from: now)
        switch self {
        case .nfl: return month < 3 ? year - 1 : year
        case .mlb: return month >= 11 ? year + 1 : year
        }
    }
}

nonisolated struct ContainerDiscoveryRequest: Sendable {
    let league: ContainerDiscoveryLeague
    let season: Int

    static let path = "/api/containers/discover"
    var query: [String: String] {
        ["league": league.rawValue, "season": String(season), "limit": "20"]
    }

    private static let finishedStatuses: Set<String> = [
        "final", "completed", "closed", "resolved", "settled", "finished"
    ]

    private static let nonLeagueAdmissibleKinds: Set<String> = [
        "theme_continuing", "theme_edition", "provider_event", "midterms"
    ]

    private static func parseWindowEnd(_ raw: String?) -> Date? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = fractional.date(from: raw) { return d }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: raw)
    }

    /// #14657 — admits published non-league/evergreen collections returned by
    /// Search (`theme_continuing`, `theme_edition`, `midterms`, `provider_event`)
    /// while continuing to refuse sports-league editions with missing league/season
    /// or unknown/unfinished state.
    static func isValidNonLeagueCollection(_ card: ContainerHubCollection, asOf now: Date = Date()) -> Bool {
        guard nonLeagueAdmissibleKinds.contains(card.edition.kind) else { return false }
        if card.edition.kind == "midterms" {
            guard card.slug == "midterms-2026" else { return false }
        } else if card.edition.league != nil || card.edition.season != nil {
            return false
        }
        let normalizedStatus = (card.status ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if let windowEnd = parseWindowEnd(card.windowEnd), windowEnd < now {
            return false
        }
        return card.canOpen
            && card.id > 0
            && card.revision >= 1
            && !finishedStatuses.contains(normalizedStatus)
            && !card.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && card.gameCount >= 0
            && card.questionCount >= 0
            && (card.gameCount > 0 || card.questionCount > 0)
    }

    /// The producer remains the publication authority. These checks refuse a
    /// mismatched/unsupported edition, finished/past-window collection (#13671 / 402: A),
    /// or dead destination instead of guessing.
    func entries(in response: ContainerDiscoveryResponse, asOf now: Date = Date()) -> [ContainerDiscoveryEntry] {
        var seen = Set<String>()
        return response.collections.compactMap { card in
            let normalizedStatus = (card.status ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            if let windowEnd = Self.parseWindowEnd(card.windowEnd), windowEnd < now {
                return nil
            }
            guard card.canOpen, card.id > 0, card.revision >= 1,
                  !Self.finishedStatuses.contains(normalizedStatus),
                  !card.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  card.edition.league == league.rawValue, card.edition.season == season,
                  card.gameCount >= 0, card.questionCount >= 0,
                  card.gameCount > 0 || card.questionCount > 0,
                  matchesEdition(card), seen.insert(card.slug).inserted else { return nil }
            return ContainerDiscoveryEntry(collection: card)
        }
    }

    private func matchesEdition(_ card: ContainerHubCollection) -> Bool {
        switch league {
        case .mlb:
            return card.edition.kind == "mlb_postseason" && card.edition.stage == nil
                && card.edition.week == nil && card.slug == "mlb-\(season)-postseason"
        case .nfl:
            guard card.edition.kind == "nfl_week", let week = card.edition.week,
                  (1...99).contains(week) else { return false }
            let prefix: String
            switch card.edition.stage {
            case "Regular Season": prefix = ""
            case "Pre Season": prefix = "preseason-"
            case "Post Season": prefix = "postseason-"
            default: return false
            }
            return card.slug == "nfl-\(season)-\(prefix)week-\(week)"
        }
    }
}

nonisolated struct ContainerDiscoveryEntry: Identifiable, Sendable {
    let collection: ContainerHubCollection
    var id: String { collection.slug }
    var subtitle: String {
        var parts: [String] = []
        if collection.gameCount > 0 {
            parts.append("\(collection.gameCount) \(collection.gameCount == 1 ? "game" : "games")")
        }
        if collection.questionCount > 0 {
            parts.append("\(collection.questionCount) \(collection.questionCount == 1 ? "market" : "markets")")
        }
        return parts.joined(separator: " · ")
    }

    @MainActor var route: Route {
        .containerHub(slug: collection.slug, name: collection.name)
    }
}

/// 496: A — lightweight set item returned by `GET /api/containers/sets`.
nonisolated struct ContainerPublicSetItem: Decodable, Equatable, Sendable {
    let slug: String
    let title: String
    let subtitle: String?
    let kicker: String?
    let imageUrl: String?
    let marketCount: Int?
    let href: String?
}

nonisolated struct ContainerPublicSetsResponse: Decodable, Equatable, Sendable {
    let sets: [ContainerPublicSetItem]
    let totalCount: Int?
}
