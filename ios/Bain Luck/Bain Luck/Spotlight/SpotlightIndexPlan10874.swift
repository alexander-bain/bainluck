import Foundation

/// #10874 — what this device may put in Spotlight: the reader's own saved and
/// recently viewed games and markets, described by facts that do not go stale.
///
/// Identity is `StoryContinuationDestination`, the canonical event/market
/// identity Handoff already uses; the Spotlight identifier is its canonical
/// `https://bainluck.com/{events|futures}/{id}` URL, so activation goes through
/// the same strict round trip and the same `handleURL` as a Universal Link.
/// Nothing here merges providers or invents an identity: one canonical id, one
/// entry.
///
/// Never in the index: a probability, a price, a score or a live/settled state.
/// Spotlight can show an entry long after it was written, so it carries only
/// the subject, its competition or category and its date; opening it loads the
/// detail page's own current, dated, settled or unavailable state.

/// The stable description of one game or market, as the detail page (or My
/// Stuff's hydration from the same detail payload) last saw it.
nonisolated struct SpotlightSubject10874: Codable, Equatable, Sendable {
    nonisolated enum Kind: String, Codable, Sendable { case game, market }

    let kind: Kind
    let id: Int
    /// What the reader would type: "Away at Home", or the market's own name.
    let title: String
    /// "NFL", "Politics" — never a raw key; empty when unknown.
    let competition: String
    /// A game's scheduled day. Markets carry none: their dates are not stable.
    let date: Date?
    /// Words a reader may search by: each team's name, the competition.
    let aliases: [String]

    var destination: StoryContinuationDestination {
        switch kind {
        case .game: return .event(id)
        case .market: return .futures(id)
        }
    }

    /// The Spotlight identifier, or `nil` for an id the identity contract refuses.
    var identifier: String? { StoryContinuation.url(for: destination)?.absoluteString }

    /// A game, from the fields every event payload carries. `nil` without both
    /// team names or a valid id, so a half-loaded page indexes nothing.
    /// Main-actor because the app's display-name helpers are.
    /// The detail page and My Stuff build it from the same fields, so the two
    /// never disagree about one game and rewrite each other.
    ///
    /// #12315 — a reader also types a team the short way: its short name
    /// ("Chiefs") and the abbreviation the server sends ("KC"). Only a served
    /// abbreviation: `TeamShortName.abbreviation` guesses ("CHI" for the
    /// Chiefs), and a guess would send "CHI" to the wrong team. Measured on the
    /// iOS 26.2 simulator (2026-11-08): system Spotlight matched only title words,
    /// and only searches of four letters or more, so how far a keyword reaches
    /// is a device question.
    @MainActor static func game(id: Int, away: String, home: String, sportKey: String?,
                                commenceTime: String?, awayAbbreviation: String? = nil,
                                homeAbbreviation: String? = nil) -> Self? {
        let away = away.trimmingCharacters(in: .whitespacesAndNewlines)
        let home = home.trimmingCharacters(in: .whitespacesAndNewlines)
        guard id > 0, !away.isEmpty, !home.isEmpty else { return nil }
        let competition = sportDisplayName(for: sportKey)
        let short = TeamShortName.shortPair(away: away, home: home, sportKey: sportKey)
        return Self(kind: .game, id: id, title: "\(away) at \(home)", competition: competition,
                    date: commenceTime?.asDate,
                    aliases: SpotlightIndexPlan10874.aliases([
                        away, home, competition, short.away, short.home,
                        SpotlightIndexPlan10874.servedAbbreviation(awayAbbreviation),
                        SpotlightIndexPlan10874.servedAbbreviation(homeAbbreviation),
                    ]))
    }

    /// A market, by the name its own page shows and its category.
    @MainActor static func market(id: Int, name: String, category: String?) -> Self? {
        let name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard id > 0, !name.isEmpty else { return nil }
        let competition = category.map { sportCategoryDisplayName($0) } ?? ""
        return Self(kind: .market, id: id, title: name, competition: competition, date: nil,
                    aliases: SpotlightIndexPlan10874.aliases([competition]))
    }
}

/// One subject the reader has met on this device: when they last actually
/// viewed its detail page (`nil` when it is only known because it is saved).
nonisolated struct SpotlightEntry10874: Codable, Equatable, Sendable {
    var subject: SpotlightSubject10874
    var viewedAt: Date?
}

/// What My Stuff learned about one saved pin from its detail payload.
nonisolated enum SpotlightSavedAnswer10874: Equatable, Sendable {
    case described(SpotlightSubject10874)
    /// The server answered 404/410: the item is gone.
    case gone
}

/// What is handed to Spotlight for one entry. Plain data, so every rule about
/// content is a unit test; only the production client turns it into a
/// `CSSearchableItem`.
///
/// No start date: Spotlight prints an item's `startDate` as a clock under the
/// title ("Sun 10:00 AM", seen on the simulator), and a placeholder start has
/// an unreal clock. A game's day reaches the reader only through `detail`.
nonisolated struct SpotlightIndexItem10874: Equatable, Sendable {
    let identifier: String
    let domain: String
    let title: String
    let detail: String
    let keywords: [String]
    let expiration: Date
}

nonisolated enum SpotlightIndexPlan10874 {
    /// Every account-scoped entry sits under this root domain, so one delete of
    /// the root clears every account's entries at once (`#10874`).
    static let rootDomain = "com.bainluck.spotlight10874"
    /// Public number-search shortcuts live outside `rootDomain` so account
    /// switches and sign-out purges never wipe them (`#15578`, `#12297`).
    static let publicShortcutsDomain = "com.bainluck.spotlight.public-searches"

    /// Retention for recently viewed, unsaved subjects: the newest
    /// `recentLimit` actually viewed within `recentWindow`. Saved subjects are
    /// kept while saved; their number is already capped by
    /// `PinManager.maxPinsPerType` per type, which this never changes.
    static let recentLimit = 25
    static let recentWindow: TimeInterval = 14 * 86_400
    /// Spotlight drops a saved entry on its own if the app is not opened for
    /// this long; any later sync writes it again.
    static let savedExpiry: TimeInterval = 30 * 86_400
    /// A detail page must stay on screen this long, in the foreground and
    /// loaded, to count as viewed — a page swiped straight past is not a visit.
    static let viewDwell: TimeInterval = 2

    /// The account's index domain. Only one account's entries exist at a
    /// time (`SpotlightIndex10874.bind` purges the root first); the account
    /// segment keeps a straggler attributable rather than anonymous.
    static func domain(scope: String) -> String { "\(rootDomain).\(scope)" }

    /// The per-account scope, mirroring `PinManager`'s storage namespace.
    static func scope(userID: String?) -> String {
        guard let userID, !userID.isEmpty else { return "guest" }
        let safe = userID.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) ? String($0) : "-" }.joined()
        return "user-\(safe)"
    }

    static func isRecent(_ entry: SpotlightEntry10874, now: Date) -> Bool {
        guard let viewedAt = entry.viewedAt else { return false }
        return viewedAt <= now.addingTimeInterval(60) && now.timeIntervalSince(viewedAt) < recentWindow
    }

    /// The entries worth keeping: every saved one this account still has a
    /// description for, plus the newest `recentLimit` recent ones. Everything
    /// else — expired, beyond the limit, or no longer saved and never viewed —
    /// is forgotten, on disk and (through `items`) in Spotlight.
    static func prune(_ entries: [SpotlightEntry10874], saved: Set<StoryContinuationDestination>,
                      now: Date) -> [SpotlightEntry10874] {
        var seen = Set<StoryContinuationDestination>()
        let unique = entries.filter { seen.insert($0.subject.destination).inserted }
        let recent = unique
            .filter { !saved.contains($0.subject.destination) && isRecent($0, now: now) }
            .sorted { ($0.viewedAt ?? .distantPast) > ($1.viewedAt ?? .distantPast) }
            .prefix(recentLimit)
        let keep = Set(recent.map(\.subject.destination))
            .union(saved.intersection(unique.map(\.subject.destination)))
        return unique.filter { keep.contains($0.subject.destination) }
    }

    /// What Spotlight should hold for these entries, now.
    static func items(_ entries: [SpotlightEntry10874], saved: Set<StoryContinuationDestination>,
                      scope: String, now: Date) -> [SpotlightIndexItem10874] {
        prune(entries, saved: saved, now: now).compactMap { entry in
            guard let identifier = entry.subject.identifier else { return nil }
            let isSaved = saved.contains(entry.subject.destination)
            // Day-granular, so a saved entry is not rewritten on every sync.
            let savedUntil = Calendar(identifier: .gregorian).startOfDay(for: now).addingTimeInterval(savedExpiry)
            let recentUntil = (entry.viewedAt ?? now).addingTimeInterval(recentWindow)
            return SpotlightIndexItem10874(
                identifier: identifier, domain: domain(scope: scope),
                title: entry.subject.title, detail: detail(entry.subject),
                keywords: entry.subject.aliases,
                expiration: isSaved ? max(savedUntil, recentUntil) : recentUntil)
        }
    }

    /// "NFL · Sun, Oct 18, 2026" for a game; "Politics" for a market. The date
    /// tells two meetings of the same teams apart; no time of day, because a
    /// placeholder start (`startIsTbd`) has a real day and an unreal clock.
    static func detail(_ subject: SpotlightSubject10874, locale: Locale = .current,
                       timeZone: TimeZone = .current) -> String {
        var parts: [String] = []
        if !subject.competition.isEmpty { parts.append(subject.competition) }
        if let date = subject.date {
            let style = Date.FormatStyle(locale: locale, calendar: Calendar(identifier: .gregorian), timeZone: timeZone)
                .weekday(.abbreviated).month(.abbreviated).day().year()
            parts.append(date.formatted(style))
        }
        return parts.joined(separator: " · ")
    }

    /// The writes that turn `applied` into `desired`: changed or new items,
    /// then identifiers no longer wanted.
    static func diff(applied: [String: SpotlightIndexItem10874], desired: [SpotlightIndexItem10874])
        -> (upserts: [SpotlightIndexItem10874], deletes: [String]) {
        let wanted = Set(desired.map(\.identifier))
        let upserts = desired.filter { applied[$0.identifier] != $0 }
        let deletes = applied.keys.filter { !wanted.contains($0) }.sorted()
        return (upserts, deletes)
    }

    static func aliases(_ names: [String?]) -> [String] {
        var seen = Set<String>()
        return names.compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty && seen.insert($0.lowercased()).inserted }
    }

    /// #12315 — a team abbreviation as the server sent it ("KC", "NYJ"), or nil
    /// for anything that is not one: empty, longer than six characters, or
    /// carrying anything but letters and digits.
    static func servedAbbreviation(_ raw: String?) -> String? {
        guard let text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), (1...6).contains(text.count),
              text.unicodeScalars.allSatisfy(CharacterSet.alphanumerics.contains) else { return nil }
        return text
    }

    /// #12315 — the Siri and Shortcuts entity a Spotlight entry stands for: the
    /// same game or market by its canonical id, described only by the entry's
    /// own title and detail. Never the live status Siri's "Which one?" list
    /// shows, because Spotlight can show an entry long after it was written.
    static func entity(for item: SpotlightIndexItem10874) -> GameOrMarketEntity10873? {
        let detail = item.detail.isEmpty ? nil : item.detail
        switch StoryContinuation.destination(from: URL(string: item.identifier)) {
        case .event(let id)?:
            return GameOrMarketEntity10873(kind: .game, recordID: id, title: item.title, detail: detail)
        case .futures(let id)?:
            return GameOrMarketEntity10873(kind: .market, recordID: id, title: item.title, detail: detail)
        case nil:
            return nil
        }
    }

    private struct PublicShortcutSpec: Sendable {
        let title: String
        let query: String
        let detail: String
        let keywords: [String]
    }

    private static let publicSearchSpecs: [PublicShortcutSpec] = [
        PublicShortcutSpec(
            title: "Close races",
            query: "close races",
            detail: "Open listings with top two within 5 points",
            keywords: ["close races", "coin flip", "tight", "5 points"]
        ),
        PublicShortcutSpec(
            title: "Big leads",
            query: "big leads",
            detail: "Open listings led by 30 points or more",
            keywords: ["big leads", "frontrunners", "clear leaders", "30 points"]
        ),
        PublicShortcutSpec(
            title: "Long shots",
            query: "long shots",
            detail: "Open yes or no listings at 10% or less",
            keywords: ["long shots", "underdogs", "unlikely", "10%"]
        ),
        PublicShortcutSpec(
            title: "Around 40%",
            query: "around 40%",
            detail: "Open listings around 40% (37% to 43%)",
            keywords: ["around 40%", "around 50%", "near 40%", "40 percent"]
        ),
    ]

    private static let publicShortcutURLByIdentifier: [String: URL] = {
        var map: [String: URL] = [:]
        for spec in publicSearchSpecs {
            if let url = IntentLinks10873.search(query: spec.query) {
                map[url.absoluteString] = url
            }
        }
        return map
    }()

    /// Public Spotlight quick actions for `#15578` chance searches (`#12297`).
    /// Never carries live prices, probabilities, or live/settled states.
    static func publicSearchItems(now: Date) -> [SpotlightIndexItem10874] {
        let dayStart = Calendar(identifier: .gregorian).startOfDay(for: now)
        let expiration = dayStart.addingTimeInterval(savedExpiry)
        return publicSearchSpecs.compactMap { spec in
            guard let url = IntentLinks10873.search(query: spec.query) else { return nil }
            return SpotlightIndexItem10874(
                identifier: url.absoluteString,
                domain: publicShortcutsDomain,
                title: spec.title,
                detail: spec.detail,
                keywords: spec.keywords,
                expiration: expiration
            )
        }
    }

    static func publicSearchShortcutURL(for identifier: String) -> URL? {
        publicShortcutURLByIdentifier[identifier]
    }
}

/// #10874 — a Spotlight result the reader tapped, back to its exact page or public search shortcut.
nonisolated enum SpotlightActivation10874 {
    /// The canonical URL for a tapped result, or `nil` for anything that is
    /// not exactly one of ours. `actionType` is `CSSearchableItemActionType`;
    /// `identifier` is the activity's `CSSearchableItemActivityIdentifier`.
    /// No fallback: an identifier that does not round-trip opens nothing,
    /// rather than the first event that looks similar.
    static func url(activityType: String, actionType: String, identifier: Any?) -> URL? {
        guard activityType == actionType, let raw = identifier as? String else { return nil }
        if let destination = StoryContinuation.destination(from: URL(string: raw)) {
            return StoryContinuation.url(for: destination)
        }
        return SpotlightIndexPlan10874.publicSearchShortcutURL(for: raw)
    }
}
