import Foundation
// Watch builds never link the iOS `Bain_Luck` module (they compile `TeamShortName.swift`
// directly via target membership); this conditional import exists solely when `BainLuckTests`
// compiles `WatchFeedModels.swift` alongside `@testable import Bain_Luck`, matching
// `WatchPinsModels12640.swift`.
#if DEBUG && canImport(Bain_Luck)
@testable import Bain_Luck
#endif

// MARK: - Watch-Specific Feed Models
//
// Simplified, maximally tolerant Decodable structs for the Watch app.
// Every non-essential field is optional so that API changes never cause
// a full decode failure — the Watch just gets nil for missing/changed fields.

// MARK: - Response

nonisolated struct WatchFeedResponse: Decodable, Sendable {
    let items: [WatchFeedItem]

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        // Skip individual items that fail to decode rather than failing the whole response
        var itemsContainer = try c.nestedUnkeyedContainer(forKey: .items)
        var decoded: [WatchFeedItem] = []
        while !itemsContainer.isAtEnd {
            if let item = try? itemsContainer.decode(WatchFeedItem.self) {
                decoded.append(item)
            } else {
                // Advance past the bad element
                _ = try? itemsContainer.decode(WatchSkipOne.self)
            }
        }
        items = decoded
    }

    private enum CodingKeys: String, CodingKey {
        case items
    }
}

private nonisolated struct WatchSkipOne: Decodable, Sendable {}

// MARK: - Feed Item

nonisolated struct WatchFeedItem: Decodable, Identifiable, Sendable {
    let type: String
    let score: Int
    let headline: String?
    let contextSummary: String?
    let event: WatchFeedEvent?
    let futures: WatchFeedFutures?

    /// Namespaced, DETERMINISTIC identity. The `event-` / `futures-` prefixes are the
    /// same contract web and the main app use, so an event and a futures market that
    /// happen to share a numeric id can never collide (the L2-180 class).
    ///
    /// L2-224: the fallback used to be `UUID().uuidString` — a *fresh* value on every
    /// access, which breaks `Identifiable` outright: SwiftUI sees a new id each body
    /// pass, so any `ForEach` over these items destroys and rebuilds every row instead
    /// of diffing it. Derive a stable token from the item's own content instead, exactly
    /// as the main app does (`FeedModels.swift` `stableFeedIdentityComponent`).
    var id: String {
        if let e = event { return "event-\(e.id)" }
        if let f = futures { return "futures-\(f.id)" }
        return (
            ["watch", type, headline, contextSummary, String(score)]
                .compactMap(Self.stableIdentityComponent)
                .joined(separator: "-")
        )
    }

    private static func stableIdentityComponent(_ value: String?) -> String? {
        guard let slug = value?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased()
            .components(separatedBy: CharacterSet.alphanumerics.inverted)
            .filter({ !$0.isEmpty })
            .joined(separator: "-"),
            !slug.isEmpty
        else { return nil }
        return slug
    }

    enum CodingKeys: String, CodingKey {
        case type, score, headline, contextSummary, data
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        type = (try? c.decode(String.self, forKey: .type)) ?? "unknown"
        score = (try? c.decode(Int.self, forKey: .score)) ?? 0
        headline = try? c.decode(String.self, forKey: .headline)
        contextSummary = try? c.decode(String.self, forKey: .contextSummary)

        if type == "event" {
            event = try? c.decode(WatchFeedEvent.self, forKey: .data)
            futures = nil
        } else {
            futures = try? c.decode(WatchFeedFutures.self, forKey: .data)
            event = nil
        }
    }
}

// MARK: - Feed Event (minimal)

nonisolated struct WatchFeedEvent: Decodable, Identifiable, Sendable {
    let id: Int
    let homeTeam: String?
    let awayTeam: String?
    let status: String?
    let homeScore: Int?
    let awayScore: Int?
    let sport: String?
    let sportName: String?
    let commenceTime: String?
    let temporalBadge: String?
    let heroProbabilitySource: String?
    let currentOdds: WatchCurrentOdds?
    let homeTeamData: WatchTeamData?
    let awayTeamData: WatchTeamData?
    let espn: WatchESPNData?

    var isLive: Bool { status == "live" }
    var isSettled: Bool { status == "completed" || status == "closed" || heroProbabilitySource == "settled" }

    var currentHomeProbability: Double? {
        heroProbabilitySource == "opening" ? nil : currentOdds?.homeProbability
    }

    var scoreline: String? {
        guard isLive || isSettled, let awayScore, let homeScore else { return nil }
        return "\(awayScore)–\(homeScore)"
    }

    /// Short live-game clock string ("Q3 4:21" / "T7"), when available.
    ///
    /// #4880 — shares the phone's rule rather than keeping a fourth copy of the
    /// join. `PeriodLabel.swift` is a member of this target for that reason.
    var clockText: String? {
        PeriodLabel.liveStatusText(period: espn?.period, gameClock: espn?.gameClock)
    }

    /// Display names for the two sides, using school names for college sports
    /// (Ruling 194-A) and raw provider names otherwise.
    func displayTeams() -> (away: String, home: String) {
        let rawAway = awayTeam ?? ""
        let rawHome = homeTeam ?? ""
        guard TeamShortName.isCollegeSport(sportKey: sport) else {
            return (away: rawAway, home: rawHome)
        }
        return TeamShortName.shortPair(away: rawAway, home: rawHome, sportKey: sport)
    }

    /// Best-effort abbreviation for a side via the shared `TeamShortName` rule.
    func homeAbbrev() -> String {
        TeamShortName.abbreviationPair(
            away: awayTeam ?? "",
            home: homeTeam ?? "",
            awayServed: awayTeamData?.abbreviation,
            homeServed: homeTeamData?.abbreviation,
            sportKey: sport
        ).home
    }

    func awayAbbrev() -> String {
        TeamShortName.abbreviationPair(
            away: awayTeam ?? "",
            home: homeTeam ?? "",
            awayServed: awayTeamData?.abbreviation,
            homeServed: homeTeamData?.abbreviation,
            sportKey: sport
        ).away
    }
}

nonisolated struct WatchCurrentOdds: Decodable, Sendable {
    let homeProbability: Double?
}

nonisolated struct WatchTeamData: Decodable, Sendable {
    let abbreviation: String?
    let primaryColor: String?
}

nonisolated struct WatchESPNData: Decodable, Sendable {
    let gameClock: String?
    let period: String?
}

// MARK: - Feed Futures (minimal)

nonisolated struct WatchFeedFutures: Decodable, Identifiable, Sendable {
    let id: Int
    let name: String
    let llmSportCategory: String?
    let topOutcomes: [WatchFeedOutcome]?
    var outcomeCount: Int? = nil
    // L2-225 — terminal lifecycle authority. `WatchFeedEvent` has carried `status`
    // (and `isSettled`) since it was written; the futures model never did, so every
    // Watch futures consumer (glances, marquee, the Higher/Lower deck, the
    // complication) could only see a name and a price. Decoded from `status` /
    // `resolution_date` / `resolved` / `winner` via `.convertFromSnakeCase`.
    let status: String?
    let resolutionDate: String?
    let resolved: Bool?
    let winner: String?

    /// Mirrors `WatchFeedEvent.isSettled` for markets, and the main app's
    /// `FeedLifecycle.futuresIsSettled` / web's `_futuresIsSettled` authority list.
    ///
    /// Tolerant by construction: unknown/missing authority is NOT settled, so a card
    /// still surfaces (L2-214 — probability alone never settles anything). The
    /// authority that actually fires in production is the past `resolution_date`:
    /// gotcha #33 means a settled Kalshi market keeps `status='open'` indefinitely.
    func isSettled(now: Date = Date()) -> Bool {
        if resolved == true { return true }
        if let winner = winner?.trimmingCharacters(in: .whitespacesAndNewlines),
           !winner.isEmpty { return true }
        if WatchFeedFutures.settledStatuses.contains((status ?? "").lowercased()) {
            return true
        }
        if let raw = resolutionDate, let date = WatchFeedFutures.isoDate(raw), date < now {
            return true
        }
        return false
    }

    static let settledStatuses: Set<String> = [
        "resolved", "closed", "settled", "finalized", "final",
    ]

    /// ISO8601 with or without fractional seconds (the Watch target has no access to
    /// the main app's `String.asDate`).
    static func isoDate(_ raw: String) -> Date? {
        isoFrac.date(from: raw) ?? isoPlain.date(from: raw)
    }

    private static let isoFrac: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    private static let isoPlain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
}

// MARK: - Feed Outcome

nonisolated struct WatchFeedOutcome: Decodable, Identifiable, Sendable {
    let name: String
    let probability: Double?
    let movement: Double?
    var renderedPercent: Int? = nil

    // Synthesize a stable id from name since the API may or may not include one
    var id: String { name }

    enum CodingKeys: String, CodingKey {
        case name, probability, movement, renderedPercent
    }
}
