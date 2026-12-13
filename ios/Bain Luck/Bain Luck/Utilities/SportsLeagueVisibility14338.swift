import Foundation

/// Persists tile-keyed `Your Interests` affinities on-device (`#14338`, Decision 544: A)
/// so the Sports tab knows whether the reader chose `"Love it"` (`1.0`) or
/// `"Big moments"` (`0.3`) on frame 1 without a late network jump.
final class SportsInterestsCache14338: @unchecked Sendable {
    static let shared = SportsInterestsCache14338()
    static let storageKey = "bainluck.sports_interests_affinities_v1"

    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func loadTileAffinities() -> [String: Double] {
        lock.lock()
        defer { lock.unlock() }
        guard let data = defaults.data(forKey: Self.storageKey),
              let decoded = try? JSONDecoder().decode([String: Double].self, from: data) else {
            return [:]
        }
        return decoded
    }

    func saveTileAffinities(_ affinities: [String: Double]) {
        lock.lock()
        defer { lock.unlock() }
        if affinities.isEmpty {
            defaults.removeObject(forKey: Self.storageKey)
            return
        }
        if let data = try? JSONEncoder().encode(affinities) {
            defaults.set(data, forKey: Self.storageKey)
        }
    }

    func saveFromServedPreferences(_ servedAffinities: [String: Double]) {
        let tiles = OnboardingSportsData.tileAffinities(fromServed: servedAffinities)
        saveTileAffinities(tiles)
    }

    func clear() {
        lock.lock()
        defer { lock.unlock() }
        defaults.removeObject(forKey: Self.storageKey)
    }
}

/// Persists per-league open/closed overrides tapped by the reader on the Sports tab
/// (`#14338`, Decision 544: A Rule 4). Reader taps win over defaults from then on.
final class SportsLeagueExpansionStore14338: @unchecked Sendable {
    static let storageKey = "bainluck.sports_league_expansion_overrides_v1"

    private let defaults: UserDefaults
    private let lock = NSLock()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    func loadOverrides() -> [String: Bool] {
        lock.lock()
        defer { lock.unlock() }
        guard let data = defaults.data(forKey: Self.storageKey),
              let decoded = try? JSONDecoder().decode([String: Bool].self, from: data) else {
            return [:]
        }
        return decoded
    }

    func setExpanded(_ expanded: Bool, forLeagueKey leagueKey: String) {
        let key = SportsLeagueVisibility14338.normalizedKey(leagueKey)
        guard !key.isEmpty else { return }
        lock.lock()
        var current: [String: Bool]
        if let data = defaults.data(forKey: Self.storageKey),
           let decoded = try? JSONDecoder().decode([String: Bool].self, from: data) {
            current = decoded
        } else {
            current = [:]
        }
        current[key] = expanded
        if let encoded = try? JSONEncoder().encode(current) {
            defaults.set(encoded, forKey: Self.storageKey)
        }
        lock.unlock()
    }

    func clear() {
        lock.lock()
        defer { lock.unlock() }
        defaults.removeObject(forKey: Self.storageKey)
    }
}

/// Pure rules for Sports tab collapsible leagues (`#14338`, Decision 544: A).
///
/// 1. Every league heading is a button; closed renders one line with name + count
///    (and live count when live games are present).
/// 2. Open by default when the reader follows a team or league in that league,
///    has pinned a game in it, or set its sport to `"Love it"` or `"Big moments"`.
/// 3. A reader who has told us nothing sees the first 5 big-leagues with games open.
/// 4. The reader's own taps persist per league and override defaults.
/// 5. Within each band, open leagues come first in big-leagues order, then closed
///    leagues in big-leagues order.
nonisolated enum SportsLeagueVisibility14338 {
    static let defaultOpenLeagueCapWhenNoSignal = 5
    static let interestedThreshold = AffinityLevel.bigMoments.rawValue - 0.0001

    private static let sportsInterestKeys: Set<String> = Set(OnboardingSportsData.sports.map(\.key))

    private static let leagueSlugAliases: [String: String] = [
        "nfl": "americanfootball_nfl",
        "nba": "basketball_nba",
        "wnba": "basketball_wnba",
        "mlb": "baseball_mlb",
        "nhl": "icehockey_nhl",
        "ncaaf": "americanfootball_ncaaf",
        "ncaa-football": "americanfootball_ncaaf",
        "college-football": "americanfootball_ncaaf",
        "ncaab": "basketball_ncaab",
        "ncaa-basketball": "basketball_ncaab",
        "college-basketball": "basketball_ncaab",
        "wncaab": "basketball_wncaab",
        "epl": "soccer_epl",
        "premier-league": "soccer_epl",
        "mls": "soccer_usa_mls",
        "ucl": "soccer_uefa_champs_league",
        "champions-league": "soccer_uefa_champs_league",
        "la-liga": "soccer_spain_la_liga",
        "laliga": "soccer_spain_la_liga",
        "serie-a": "soccer_italy_serie_a",
        "bundesliga": "soccer_germany_bundesliga",
        "ligue-1": "soccer_france_ligue_one",
        "mma": "mma_mixed_martial_arts",
        "ufc": "mma_mixed_martial_arts",
        "boxing": "boxing_boxing",
        "golf": "golf",
        "pga": "golf",
        "tennis": "tennis",
        "atp": "tennis_atp",
        "wta": "tennis_wta",
    ]

    static func normalizedKey(_ raw: String) -> String {
        raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    /// Maps any stored or alias league identifier (`"basketball_nba"`, `"nba"`,
    /// `"NBA"`, `"premier-league"`, `"tennis_atp_french_open"`, etc.) to the
    /// canonical `SportsLeagueGroup401B.leagueKey` used on the Sports tab (#14514).
    static func canonicalLeagueKey(for raw: String?) -> String? {
        let key = normalizedKey(raw ?? "")
        guard !key.isEmpty else { return nil }
        let dashed = key
            .replacingOccurrences(of: " ", with: "-")
            .replacingOccurrences(of: "_", with: "-")
        if let mapped = leagueSlugAliases[key] ?? leagueSlugAliases[dashed] {
            return mapped
        }
        if key.hasPrefix("tennis_atp") {
            return "tennis_atp"
        }
        if key.hasPrefix("tennis_wta") {
            return "tennis_wta"
        }
        if key.hasPrefix("mma") {
            return "mma_mixed_martial_arts"
        }
        if key.hasPrefix("boxing") {
            return "boxing_boxing"
        }
        if key.hasPrefix("golf") {
            return "golf"
        }
        if key.contains("_") || key == "golf" || key == "tennis" || key == "cricket" {
            return key
        }
        return nil
    }

    /// Resolves a followed team or league's canonical Sports-tab league key (#14514).
    /// Returns `nil` for bare generic tokens (e.g. `"basketball"` or `"football"`) so
    /// an NBA team follow never opens NCAAB/NFL by mistake.
    static func resolvedLeagueKey(for subject: FollowedSubject295A) -> String? {
        if let canonical = canonicalLeagueKey(for: subject.sportKey) {
            return canonical
        }
        if subject.kind == .league {
            if let canonical = canonicalLeagueKey(for: subject.slug) {
                return canonical
            }
            if let canonical = canonicalLeagueKey(for: subject.name) {
                return canonical
            }
        } else if subject.kind == .team {
            if let canonical = canonicalLeagueKey(for: subject.affinityCategory) {
                return canonical
            }
        }
        return nil
    }

    /// Maps a backend sport/league key (e.g. `"basketball_nba"`, `"soccer_epl"`)
    /// to the `OnboardingSportsData` interest tile key (`"nba"`, `"soccer"`).
    static func interestKey(forLeagueKey leagueKey: String) -> String? {
        let key = normalizedKey(leagueKey)
        if key == "americanfootball_nfl" { return "nfl" }
        if key == "americanfootball_ncaaf" { return "college_football" }
        if key == "basketball_nba" || key == "basketball_wnba" { return "nba" }
        if key == "basketball_ncaab" || key == "basketball_wncaab" { return "college_basketball" }
        if key.hasPrefix("baseball") { return "baseball" }
        if key.hasPrefix("icehockey") || key.hasPrefix("hockey") { return "hockey" }
        if key.hasPrefix("mma") { return "mma" }
        if key.hasPrefix("boxing") { return "boxing" }
        if key.hasPrefix("golf") { return "golf" }
        if key.hasPrefix("tennis") { return "tennis" }
        if key.hasPrefix("soccer") { return "soccer" }
        if key.hasPrefix("cricket") { return "cricket" }
        if key.hasPrefix("rugby") { return "rugby" }
        if key.hasPrefix("aussierules") { return "aussierules" }
        return nil
    }

    static func isInterestedSport(
        leagueKey: String,
        sportAffinities: [String: Double]
    ) -> Bool {
        guard let tileKey = interestKey(forLeagueKey: leagueKey),
              let weight = sportAffinities[tileKey] else {
            return false
        }
        return weight >= interestedThreshold
    }

    static func hasReaderSignal(
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double]
    ) -> Bool {
        if !pinnedEventIDs.isEmpty {
            return true
        }
        if followedSubjects.contains(where: { $0.kind == .team || $0.kind == .league }) {
            return true
        }
        if sportsInterestKeys.contains(where: { sportAffinities[$0] != nil }) {
            return true
        }
        return false
    }

    /// Computes default-open league keys across all visible Sports bands (`Live Now`,
    /// `Upcoming`, `Just Happened`), including Ruling 585: A (`#14526`): Live Now is
    /// never empty when live games exist across any league.
    static func defaultOpenLeagueKeys(
        allGroupsAcrossBands groups: [SportsLeagueGroup401B],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double]
    ) -> Set<String> {
        let uniqueOrderedGroups = uniqueOrderedLeagues(from: groups)
        guard !uniqueOrderedGroups.isEmpty else { return [] }

        var openKeys: Set<String>
        if !hasReaderSignal(
            followedSubjects: followedSubjects,
            pinnedEventIDs: pinnedEventIDs,
            sportAffinities: sportAffinities
        ) {
            openKeys = Set(
                uniqueOrderedGroups
                    .prefix(defaultOpenLeagueCapWhenNoSignal)
                    .map { normalizedKey($0.leagueKey) }
            )
        } else {
            // Merge items across bands per leagueKey so a team/pin signal opens that league
            // in all bands where it appears.
            var itemsByLeague: [String: [FeedItem]] = [:]
            for group in groups {
                let key = normalizedKey(group.leagueKey)
                itemsByLeague[key, default: []].append(contentsOf: group.items)
            }

            openKeys = Set<String>()
            for group in uniqueOrderedGroups {
                let key = normalizedKey(group.leagueKey)
                let items = itemsByLeague[key] ?? group.items
                if leagueHasInterestSignal(
                    leagueKey: key,
                    items: items,
                    followedSubjects: followedSubjects,
                    pinnedEventIDs: pinnedEventIDs,
                    sportAffinities: sportAffinities
                ) {
                    openKeys.insert(key)
                }
            }
        }

        // Ruling 585: A (#14526): Live Now is never empty. When every league with a live
        // game would be shut to one line by 544's rules, open the league with the most
        // live games (ties broken by 544's uniqueOrderedGroups order).
        var liveCountByLeague: [String: Int] = [:]
        for group in groups {
            let liveCount = group.items.filter { EventState.section($0.event?.status) == .live }.count
            if liveCount > 0 {
                let key = normalizedKey(group.leagueKey)
                liveCountByLeague[key, default: 0] += liveCount
            }
        }
        if !liveCountByLeague.isEmpty,
           !liveCountByLeague.keys.contains(where: { openKeys.contains($0) }) {
            var bestKey: String?
            var bestCount = 0
            for group in uniqueOrderedGroups {
                let key = normalizedKey(group.leagueKey)
                let count = liveCountByLeague[key] ?? 0
                if count > bestCount {
                    bestCount = count
                    bestKey = key
                }
            }
            if let bestKey {
                openKeys.insert(bestKey)
            }
        }

        return openKeys
    }

    static func resolvedOpenState(
        allGroupsAcrossBands groups: [SportsLeagueGroup401B],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double],
        userOverrides: [String: Bool]
    ) -> [String: Bool] {
        let defaultOpen = defaultOpenLeagueKeys(
            allGroupsAcrossBands: groups,
            followedSubjects: followedSubjects,
            pinnedEventIDs: pinnedEventIDs,
            sportAffinities: sportAffinities
        )

        var state: [String: Bool] = [:]
        for group in groups {
            let key = normalizedKey(group.leagueKey)
            if let override = userOverrides[key] {
                state[key] = override
            } else {
                state[key] = defaultOpen.contains(key)
            }
        }
        return state
    }

    static func partitionedForBand(
        _ groups: [SportsLeagueGroup401B],
        openStateByLeague: [String: Bool]
    ) -> (open: [SportsLeagueGroup401B], closed: [SportsLeagueGroup401B]) {
        var open: [SportsLeagueGroup401B] = []
        var closed: [SportsLeagueGroup401B] = []
        for group in groups {
            let key = normalizedKey(group.leagueKey)
            if openStateByLeague[key] == true {
                open.append(group)
            } else {
                closed.append(group)
            }
        }
        return (open, closed)
    }

    static func closedRowSummary(for group: SportsLeagueGroup401B) -> String {
        let total = group.items.count
        let noun = total == 1 ? "game" : "games"
        let liveCount = group.items.filter { EventState.section($0.event?.status) == .live }.count
        if liveCount > 0 {
            return "\(group.title) · \(total) \(noun) · \(liveCount) live"
        }
        return "\(group.title) · \(total) \(noun)"
    }

    // MARK: - Helpers

    private static func uniqueOrderedLeagues(from groups: [SportsLeagueGroup401B]) -> [SportsLeagueGroup401B] {
        var byKey: [String: SportsLeagueGroup401B] = [:]
        for group in groups {
            let key = normalizedKey(group.leagueKey)
            if byKey[key] == nil {
                byKey[key] = group
            }
        }
        return byKey.values.sorted { lhs, rhs in
            if lhs.priorityRank != rhs.priorityRank {
                return lhs.priorityRank < rhs.priorityRank
            }
            let cmp = lhs.title.localizedCaseInsensitiveCompare(rhs.title)
            if cmp != .orderedSame {
                return cmp == .orderedAscending
            }
            return lhs.leagueKey < rhs.leagueKey
        }
    }

    private static func leagueHasInterestSignal(
        leagueKey: String,
        items: [FeedItem],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double]
    ) -> Bool {
        if isInterestedSport(leagueKey: leagueKey, sportAffinities: sportAffinities) {
            return true
        }

        if items.contains(where: { item in
            guard let id = item.event?.id else { return false }
            return pinnedEventIDs.contains(id)
        }) {
            return true
        }

        let followedSports = followedSubjects.filter { $0.kind == .team || $0.kind == .league }
        guard !followedSports.isEmpty else { return false }

        for subject in followedSports {
            if let resolvedKey = resolvedLeagueKey(for: subject), resolvedKey == leagueKey {
                return true
            }
            if subject.kind == .team, resolvedLeagueKey(for: subject) == nil {
                let targetTeamId = subject.teamId
                let targetSlug = FollowedSubject295A.normalizeSlug(subject.slug)
                let targetName = subject.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                let matchesItem = items.contains { item in
                    guard let e = item.event else { return false }
                    if let targetTeamId {
                        if e.homeTeamData?.teamId == targetTeamId || e.awayTeamData?.teamId == targetTeamId {
                            return true
                        }
                    }
                    if !targetSlug.isEmpty {
                        let homeSlug = e.homeTeamData?.slug.map(FollowedSubject295A.normalizeSlug)
                        let awaySlug = e.awayTeamData?.slug.map(FollowedSubject295A.normalizeSlug)
                        if homeSlug == targetSlug || awaySlug == targetSlug {
                            return true
                        }
                    }
                    if !targetName.isEmpty {
                        let homeName = e.homeTeam.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                        let awayName = e.awayTeam.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                        if homeName == targetName || awayName == targetName {
                            return true
                        }
                    }
                    return false
                }
                if matchesItem {
                    return true
                }
            }
        }
        return false
    }
}

/// Session stability controller for Sports tab collapsible leagues and the
/// Futures shelf (`#14338` Rules 6 & 7 + `#14341`).
///
/// While on screen:
/// - Main + siblings (backfill and grouped) fill live until the first load has
///   answered (`!siblingsPending`), at which point the session bands/shelf lock.
/// - No visible league flips open or closed on background refresh.
/// - Any new game arriving after the lock is appended at the end of its league
///   (below already-drawn cards), never dropped; a brand-new league starts closed.
/// - The Futures shelf keeps the same card count (e.g. stays at 8 if a
///   background poll drops to 7) and updates matching cards in place until
///   pull-to-refresh, tab return, or foreground return.
nonisolated struct SportsTabSessionStability14338 {
    private(set) var hasLockedSession: Bool = false
    private(set) var hasLockedBands: Bool = false
    private(set) var leagueOpenState: [String: Bool] = [:]
    private(set) var lockedLiveGroups: [SportsLeagueGroup401B] = []
    private(set) var lockedUpcomingGroups: [SportsLeagueGroup401B] = []
    private(set) var lockedJustHappenedGroups: [SportsLeagueGroup401B] = []
    /// Newly live games arriving on background/tab return while surviving lower bands
    /// hold still (`#14341`). Rendered below `Just Happened` so no live game is hidden
    /// and no surviving `Upcoming` / `Just Happened` header shifts downward.
    private(set) var lockedDeferredLiveGroups: [SportsLeagueGroup401B] = []
    private(set) var lockedShelfCards: [SportsFuturesShelf13013.ShelfCard] = []
    private(set) var lockedShelfLeads: Bool = false
    private(set) var hasLockedShelf: Bool = false
    private(set) var hasLockedCategories: Bool = false
    private(set) var lockedCategories: [SportCategory] = []

    mutating func reconcile(
        liveGroups freshLiveGroups: [SportsLeagueGroup401B],
        upcomingGroups freshUpcomingGroups: [SportsLeagueGroup401B],
        justHappenedGroups freshJustHappenedGroups: [SportsLeagueGroup401B],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double],
        userOverrides: [String: Bool],
        freshShelfCards: [SportsFuturesShelf13013.ShelfCard],
        freshShelfLeads: Bool,
        freshCategories: [SportCategory] = [],
        siblingsPending: Bool,
        mainAnswered: Bool = true
    ) {
        let allFreshGroups = freshLiveGroups + freshUpcomingGroups + freshJustHappenedGroups

        // Cold mount before the initial main request answers must not lock empty state.
        if !hasLockedBands && !hasLockedSession && !hasLockedShelf
            && !mainAnswered && allFreshGroups.isEmpty && freshShelfCards.isEmpty {
            return
        }

        if !hasLockedSession {
            let freshOpenState = SportsLeagueVisibility14338.resolvedOpenState(
                allGroupsAcrossBands: allFreshGroups,
                followedSubjects: followedSubjects,
                pinnedEventIDs: pinnedEventIDs,
                sportAffinities: sportAffinities,
                userOverrides: userOverrides
            )
            // Keep open/closed choices steady for leagues already painted during main
            // while letting newly arriving backfill leagues resolve their defaults.
            for (key, isOpen) in freshOpenState where leagueOpenState[key] == nil {
                leagueOpenState[key] = isOpen
            }
            if !siblingsPending && (!allFreshGroups.isEmpty || !freshShelfCards.isEmpty) {
                hasLockedSession = true
            }
        } else {
            for group in allFreshGroups {
                let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
                if leagueOpenState[key] == nil {
                    leagueOpenState[key] = userOverrides[key] ?? false
                }
            }
        }

        if !hasLockedBands {
            lockedLiveGroups = freshLiveGroups
            lockedUpcomingGroups = freshUpcomingGroups
            lockedJustHappenedGroups = freshJustHappenedGroups
            if !siblingsPending && (!allFreshGroups.isEmpty || !freshShelfCards.isEmpty) {
                hasLockedBands = true
            }
        } else {
            let freshByID = Dictionary(
                allFreshGroups.flatMap(\.items).map { ($0.id, $0) },
                uniquingKeysWith: { first, _ in first }
            )
            let freshLiveByID = Dictionary(
                freshLiveGroups.flatMap(\.items).map { ($0.id, $0) },
                uniquingKeysWith: { first, _ in first }
            )
            var seenIDs = Set<String>()
            lockedDeferredLiveGroups = lockedDeferredLiveGroups.compactMap { group in
                let kept = group.items.compactMap { existing -> FeedItem? in
                    guard let updated = freshLiveByID[existing.id] else { return nil }
                    seenIDs.insert(updated.id)
                    return updated
                }
                guard !kept.isEmpty else { return nil }
                return SportsLeagueGroup401B(
                    leagueKey: group.leagueKey,
                    title: group.title,
                    systemImage: group.systemImage,
                    priorityRank: group.priorityRank,
                    items: kept
                )
            }
            for group in lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups {
                for item in group.items {
                    seenIDs.insert(item.id)
                }
            }
            lockedLiveGroups = Self.reconcilingLockedBand(
                lockedLiveGroups,
                with: freshLiveGroups,
                freshByID: freshByID,
                seenIDs: &seenIDs
            )
            lockedUpcomingGroups = Self.reconcilingLockedBand(
                lockedUpcomingGroups,
                with: freshUpcomingGroups,
                freshByID: freshByID,
                seenIDs: &seenIDs
            )
            lockedJustHappenedGroups = Self.reconcilingLockedBand(
                lockedJustHappenedGroups,
                with: freshJustHappenedGroups,
                freshByID: freshByID,
                seenIDs: &seenIDs
            )
        }

        // Lock the pill strip on first paint once main content (or an empty settled state)
        // renders so backfill/background arrivals never yank pills sideways (#14341).
        if !hasLockedCategories && !freshCategories.isEmpty
            && (mainAnswered && (!allFreshGroups.isEmpty || !freshShelfCards.isEmpty || !siblingsPending)) {
            lockedCategories = freshCategories
            hasLockedCategories = true
        }

        if !hasLockedShelf {
            lockedShelfCards = freshShelfCards
            lockedShelfLeads = freshShelfLeads
            if !siblingsPending && (!freshShelfCards.isEmpty || !allFreshGroups.isEmpty) {
                hasLockedShelf = true
            }
        } else if !lockedShelfCards.isEmpty {
            // Update matching cards in place with refreshed odds/prices without
            // changing count or order while the reader is viewing the screen (#14338 Rule 7).
            let freshByID = Dictionary(
                freshShelfCards.map { ($0.id, $0) },
                uniquingKeysWith: { first, _ in first }
            )
            lockedShelfCards = lockedShelfCards.map { existing in
                freshByID[existing.id] ?? existing
            }
        }
    }

    /// Opens any league that now matches a newly resolved or backfilled follow (#14514)
    /// without disturbing reader-toggled overrides (`userOverrides`) or closing open leagues.
    mutating func applyNewlyResolvedFollows14514(
        allGroupsAcrossBands groups: [SportsLeagueGroup401B],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double],
        userOverrides: [String: Bool]
    ) {
        let combinedGroups = groups.isEmpty
            ? (lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups)
            : groups
        guard !combinedGroups.isEmpty else { return }
        let openState = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: combinedGroups,
            followedSubjects: followedSubjects,
            pinnedEventIDs: pinnedEventIDs,
            sportAffinities: sportAffinities,
            userOverrides: userOverrides
        )
        for (key, shouldBeOpen) in openState where shouldBeOpen && userOverrides[key] == nil {
            leagueOpenState[key] = true
        }
    }

    mutating func toggleLeague(_ leagueKey: String, store: SportsLeagueExpansionStore14338) {
        let key = SportsLeagueVisibility14338.normalizedKey(leagueKey)
        let current = leagueOpenState[key] ?? false
        let next = !current
        leagueOpenState[key] = next
        store.setExpanded(next, forLeagueKey: key)
    }

    /// Reconciles an automatic return (background -> foreground or tab switch back) without
    /// shuffling already-visible bands, filter pills, or open/closed league states (#14341).
    /// - Preserves locked category chip order while appending any newly available categories at the end.
    /// - Drops departed items (`freshByID[id] == nil`) and updates surviving items in place.
    /// - When none of the previously painted band games survive (for example next-day slate
    ///   replacement), rebuilds bands/session cleanly; otherwise keeps surviving bands and avoids
    ///   inserting an empty-before `Live Now` section above surviving `Upcoming` / `Just Happened`.
    mutating func reconcileAfterReturn(
        liveGroups freshLiveGroups: [SportsLeagueGroup401B],
        upcomingGroups freshUpcomingGroups: [SportsLeagueGroup401B],
        justHappenedGroups freshJustHappenedGroups: [SportsLeagueGroup401B],
        followedSubjects: [FollowedSubject295A],
        pinnedEventIDs: Set<Int>,
        sportAffinities: [String: Double],
        userOverrides: [String: Bool],
        freshShelfCards: [SportsFuturesShelf13013.ShelfCard],
        freshShelfLeads: Bool,
        freshCategories: [SportCategory] = [],
        siblingsPending: Bool,
        mainAnswered: Bool = true
    ) {
        let allFreshGroups = freshLiveGroups + freshUpcomingGroups + freshJustHappenedGroups
        let freshByID = Dictionary(
            allFreshGroups.flatMap(\.items).map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let freshLiveByID = Dictionary(
            freshLiveGroups.flatMap(\.items).map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let freshUpcomingByID = Dictionary(
            freshUpcomingGroups.flatMap(\.items).map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let freshJustHappenedByID = Dictionary(
            freshJustHappenedGroups.flatMap(\.items).map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let priorBandItems = (lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups + lockedDeferredLiveGroups).flatMap(\.items)
        let survivedExistingCount = priorBandItems.filter { freshByID[$0.id] != nil }.count

        if !hasLockedBands || (!priorBandItems.isEmpty && survivedExistingCount == 0) {
            preserveExistingCategoriesOnReturn(freshCategories)
            resetForExplicitReload(preserveCategories: hasLockedCategories)
            reconcile(
                liveGroups: freshLiveGroups,
                upcomingGroups: freshUpcomingGroups,
                justHappenedGroups: freshJustHappenedGroups,
                followedSubjects: followedSubjects,
                pinnedEventIDs: pinnedEventIDs,
                sportAffinities: sportAffinities,
                userOverrides: userOverrides,
                freshShelfCards: freshShelfCards,
                freshShelfLeads: freshShelfLeads,
                freshCategories: freshCategories,
                siblingsPending: siblingsPending,
                mainAnswered: mainAnswered
            )
            return
        }

        preserveExistingCategoriesOnReturn(freshCategories)

        var seenIDs = Set<String>()
        func pruneAndUpdate(
            _ groups: [SportsLeagueGroup401B],
            matching bandFreshByID: [String: FeedItem]
        ) -> [SportsLeagueGroup401B] {
            groups.compactMap { group in
                let kept = group.items.compactMap { existing -> FeedItem? in
                    guard let updated = bandFreshByID[existing.id] else { return nil }
                    seenIDs.insert(updated.id)
                    return updated
                }
                guard !kept.isEmpty else { return nil }
                return SportsLeagueGroup401B(
                    leagueKey: group.leagueKey,
                    title: group.title,
                    systemImage: group.systemImage,
                    priorityRank: group.priorityRank,
                    items: kept
                )
            }
        }

        let prunedLive = pruneAndUpdate(lockedLiveGroups, matching: freshLiveByID)
        let prunedUpcoming = pruneAndUpdate(lockedUpcomingGroups, matching: freshUpcomingByID)
        let prunedJustHappened = pruneAndUpdate(lockedJustHappenedGroups, matching: freshJustHappenedByID)
        let prunedDeferredLive = pruneAndUpdate(lockedDeferredLiveGroups, matching: freshLiveByID)
        let hasSurvivingLowerBand = !prunedUpcoming.isEmpty || !prunedJustHappened.isEmpty

        if !hasSurvivingLowerBand {
            var seededLive = prunedLive
            if !prunedDeferredLive.isEmpty {
                seededLive = Self.reconcilingLockedBand(
                    prunedLive,
                    with: prunedDeferredLive,
                    freshByID: freshLiveByID,
                    seenIDs: &seenIDs
                )
            }
            lockedLiveGroups = Self.reconcilingLockedBand(
                seededLive,
                with: freshLiveGroups,
                freshByID: freshLiveByID,
                seenIDs: &seenIDs
            )
            lockedDeferredLiveGroups = []
        } else {
            lockedLiveGroups = prunedLive
            lockedDeferredLiveGroups = Self.reconcilingLockedBand(
                prunedDeferredLive,
                with: freshLiveGroups,
                freshByID: freshLiveByID,
                seenIDs: &seenIDs
            )
        }
        lockedUpcomingGroups = Self.reconcilingLockedBand(
            prunedUpcoming,
            with: freshUpcomingGroups,
            freshByID: freshUpcomingByID,
            seenIDs: &seenIDs
        )
        lockedJustHappenedGroups = Self.reconcilingLockedBand(
            prunedJustHappened,
            with: freshJustHappenedGroups,
            freshByID: freshJustHappenedByID,
            seenIDs: &seenIDs
        )

        for group in lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups {
            let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
            if leagueOpenState[key] == nil {
                leagueOpenState[key] = userOverrides[key] ?? false
            }
        }
        for group in lockedDeferredLiveGroups {
            let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
            if leagueOpenState[key] == nil {
                leagueOpenState[key] = userOverrides[key] ?? true
            }
        }

        let freshShelfByID = Dictionary(
            freshShelfCards.map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let prunedShelf = lockedShelfCards.compactMap { freshShelfByID[$0.id] }
        lockedShelfCards = prunedShelf.isEmpty && lockedShelfCards.isEmpty ? freshShelfCards : prunedShelf
        let allCurrentGroups = lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups + lockedDeferredLiveGroups
        hasLockedShelf = !lockedShelfCards.isEmpty || !allCurrentGroups.isEmpty
        hasLockedBands = !siblingsPending || !allCurrentGroups.isEmpty || !lockedShelfCards.isEmpty
        hasLockedSession = true
    }

    private mutating func preserveExistingCategoriesOnReturn(_ freshCategories: [SportCategory]) {
        guard hasLockedCategories else { return }
        guard !freshCategories.isEmpty else { return }
        var seen = Set(lockedCategories.map(\.id))
        var merged = lockedCategories
        for cat in freshCategories where seen.insert(cat.id).inserted {
            merged.append(cat)
        }
        lockedCategories = merged
    }

    mutating func resetForExplicitReload(preserveCategories: Bool = false) {
        hasLockedSession = false
        hasLockedBands = false
        leagueOpenState = [:]
        lockedLiveGroups = []
        lockedUpcomingGroups = []
        lockedJustHappenedGroups = []
        lockedDeferredLiveGroups = []
        hasLockedShelf = false
        lockedShelfCards = []
        lockedShelfLeads = false
        if !preserveCategories {
            hasLockedCategories = false
            lockedCategories = []
        }
    }

    private static func reconcilingLockedBand(
        _ lockedGroups: [SportsLeagueGroup401B],
        with freshGroups: [SportsLeagueGroup401B],
        freshByID: [String: FeedItem],
        seenIDs: inout Set<String>
    ) -> [SportsLeagueGroup401B] {
        var freshGroupsByKey: [String: SportsLeagueGroup401B] = [:]
        for group in freshGroups {
            let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
            freshGroupsByKey[key] = group
        }

        var lockedKeys = Set<String>()
        var result: [SportsLeagueGroup401B] = lockedGroups.map { existingGroup in
            let key = SportsLeagueVisibility14338.normalizedKey(existingGroup.leagueKey)
            lockedKeys.insert(key)
            var updatedItems = existingGroup.items.map { freshByID[$0.id] ?? $0 }
            if let freshGroup = freshGroupsByKey[key] {
                for freshItem in freshGroup.items where seenIDs.insert(freshItem.id).inserted {
                    updatedItems.append(freshItem)
                }
            }
            return SportsLeagueGroup401B(
                leagueKey: existingGroup.leagueKey,
                title: existingGroup.title,
                systemImage: existingGroup.systemImage,
                priorityRank: existingGroup.priorityRank,
                items: updatedItems
            )
        }

        for freshGroup in freshGroups {
            let key = SportsLeagueVisibility14338.normalizedKey(freshGroup.leagueKey)
            guard !lockedKeys.contains(key) else { continue }
            var appendedItems: [FeedItem] = []
            for item in freshGroup.items where seenIDs.insert(item.id).inserted {
                appendedItems.append(item)
            }
            if !appendedItems.isEmpty {
                lockedKeys.insert(key)
                result.append(
                    SportsLeagueGroup401B(
                        leagueKey: freshGroup.leagueKey,
                        title: freshGroup.title,
                        systemImage: freshGroup.systemImage,
                        priorityRank: freshGroup.priorityRank,
                        items: appendedItems
                    )
                )
            }
        }

        return result
    }
}
