import Foundation

/// Persists tile-keyed `Your Interests` affinities on-device (`#14338`, Decision 544: A)
/// so the Sports tab knows whether the reader chose `"More"` (`1.0`) or
/// `"Normal"` (`0.3`) on frame 1 without a late network jump.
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
///    has pinned a game in it, or set its sport to `"More"` or `"Normal"`.
/// 3. A reader who has told us nothing sees the first 5 big-leagues with games open.
///    So does one who only turned sports down (`"Less"` or `"Hide"`, `#14346`): the
///    sports turned down stay closed, and hiding one never shuts all the others.
/// 4. The reader's own taps persist per league and override defaults.
/// 5. Within each band, open leagues come first in big-leagues order, then closed
///    leagues in big-leagues order.
nonisolated enum SportsLeagueVisibility14338 {
    static let defaultOpenLeagueCapWhenNoSignal = 5
    static let interestedThreshold = AffinityLevel.normal.rawValue - 0.0001

    private static let sportsInterestKeys: Set<String> = Set(OnboardingSportsData.sports.map(\.key))

    /// Ruling 645 (#14727): leagues the product does not promote. Their games stay on
    /// the tab behind their closed row, and only a followed team or league, a pinned
    /// game or the reader's own tap opens it. The same three as the server's
    /// `NOT_PROMOTED_SPORT_KEYS` (`backend/app/utils/league_classification.py`).
    static let notPromotedLeagueKeys: Set<String> = [
        "icehockey_ahl", "icehockey_liiga", "icehockey_mestis",
    ]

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

    /// The reader set this league's sport to Less or Hide (#14346).
    static func isTurnedDownSport(
        leagueKey: String,
        sportAffinities: [String: Double]
    ) -> Bool {
        guard let tileKey = interestKey(forLeagueKey: leagueKey),
              let weight = sportAffinities[tileKey] else {
            return false
        }
        return weight < interestedThreshold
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
        if sportsInterestKeys.contains(where: { (sportAffinities[$0] ?? -1) >= interestedThreshold }) {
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
        // The leagues that may open without the reader asking for them (#14727).
        let promotedGroups = uniqueOrderedGroups.filter {
            !notPromotedLeagueKeys.contains(normalizedKey($0.leagueKey))
        }

        var openKeys: Set<String>
        if !hasReaderSignal(
            followedSubjects: followedSubjects,
            pinnedEventIDs: pinnedEventIDs,
            sportAffinities: sportAffinities
        ) {
            openKeys = Set(
                promotedGroups
                    .filter { !isTurnedDownSport(leagueKey: $0.leagueKey, sportAffinities: sportAffinities) }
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
            for group in promotedGroups {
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
        // "Hockey: Love it" is a wish for the NHL, not for these three (#14727).
        if !notPromotedLeagueKeys.contains(leagueKey),
           isInterestedSport(leagueKey: leagueKey, sportAffinities: sportAffinities) {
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
    private(set) var lockedShelfCards: [SportsFuturesShelf13013.ShelfCard] = []
    private(set) var lockedShelfLeads: Bool = false
    private(set) var hasLockedShelf: Bool = false
    private(set) var hasLockedCategories: Bool = false
    private(set) var lockedCategories: [SportCategory] = []
    private(set) var lockedPinnedItems: [FeedItem] = []
    private(set) var lockedIsShortList: Bool = false
    private(set) var lockedServerGamesTotal: Int? = nil
    private(set) var lockedShowShortListNotice: Bool = false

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
        freshPinnedItems: [FeedItem] = [],
        freshIsShortList: Bool = false,
        freshServerGamesTotal: Int? = nil,
        freshShowShortListNotice: Bool = false,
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
            lockedPinnedItems = freshPinnedItems
            lockedIsShortList = freshIsShortList
            lockedServerGamesTotal = freshServerGamesTotal
            lockedShowShortListNotice = freshShowShortListNotice
            if !siblingsPending && (!allFreshGroups.isEmpty || !freshShelfCards.isEmpty || !freshPinnedItems.isEmpty) {
                hasLockedBands = true
            }
        } else {
            reconcileLockedBandsInPlace(
                liveGroups: freshLiveGroups,
                upcomingGroups: freshUpcomingGroups,
                justHappenedGroups: freshJustHappenedGroups
            )
            reconcileLockedPinnedItemsInPlace(freshPinnedItems)
            if !siblingsPending {
                lockedIsShortList = freshIsShortList
                lockedServerGamesTotal = freshServerGamesTotal
                lockedShowShortListNotice = freshShowShortListNotice
            }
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
        } else {
            reconcileLockedShelfInPlace(freshShelfCards)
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

    /// Reconciles an automatic return (background -> foreground or tab switch back) per Call 324 (#14341):
    /// - Preserves locked category chip order while appending any newly available categories at the end.
    /// - If no game changed band, updates numbers/clocks in place with zero rebuild.
    /// - If bands changed, rebuilds once in `Live Now -> Upcoming -> Just Happened` order while
    ///   preserving existing league open/closed states, then locks again so the screen holds still.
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
        freshPinnedItems: [FeedItem] = [],
        freshIsShortList: Bool = false,
        freshServerGamesTotal: Int? = nil,
        freshShowShortListNotice: Bool = false,
        siblingsPending: Bool,
        mainAnswered: Bool = true
    ) {
        let allFreshGroups = freshLiveGroups + freshUpcomingGroups + freshJustHappenedGroups
        if !hasLockedBands {
            preserveExistingCategoriesOnReturn(freshCategories)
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
                freshPinnedItems: freshPinnedItems,
                freshIsShortList: freshIsShortList,
                freshServerGamesTotal: freshServerGamesTotal,
                freshShowShortListNotice: freshShowShortListNotice,
                siblingsPending: siblingsPending,
                mainAnswered: mainAnswered
            )
            return
        }

        preserveExistingCategoriesOnReturn(freshCategories)

        func bandIDs(_ groups: [SportsLeagueGroup401B]) -> Set<String> {
            Set(groups.flatMap(\.items).map(\.id))
        }

        let sameBandMembership =
            bandIDs(lockedLiveGroups) == bandIDs(freshLiveGroups)
            && bandIDs(lockedUpcomingGroups) == bandIDs(freshUpcomingGroups)
            && bandIDs(lockedJustHappenedGroups) == bandIDs(freshJustHappenedGroups)
            && Set(lockedPinnedItems.map(\.id)) == Set(freshPinnedItems.map(\.id))

        if sameBandMembership {
            reconcileLockedBandsInPlace(
                liveGroups: freshLiveGroups,
                upcomingGroups: freshUpcomingGroups,
                justHappenedGroups: freshJustHappenedGroups
            )
            reconcileLockedShelfInPlace(freshShelfCards)
            reconcileLockedPinnedItemsInPlace(freshPinnedItems)
            if !siblingsPending {
                lockedIsShortList = freshIsShortList
                lockedServerGamesTotal = freshServerGamesTotal
                lockedShowShortListNotice = freshShowShortListNotice
            }
            return
        }

        lockedLiveGroups = freshLiveGroups
        lockedUpcomingGroups = freshUpcomingGroups
        lockedJustHappenedGroups = freshJustHappenedGroups
        lockedPinnedItems = freshPinnedItems
        lockedIsShortList = freshIsShortList
        lockedServerGamesTotal = freshServerGamesTotal
        lockedShowShortListNotice = freshShowShortListNotice

        let resolvedNew = SportsLeagueVisibility14338.resolvedOpenState(
            allGroupsAcrossBands: allFreshGroups,
            followedSubjects: followedSubjects,
            pinnedEventIDs: pinnedEventIDs,
            sportAffinities: sportAffinities,
            userOverrides: userOverrides
        )
        for group in allFreshGroups {
            let key = SportsLeagueVisibility14338.normalizedKey(group.leagueKey)
            if leagueOpenState[key] == nil {
                leagueOpenState[key] = resolvedNew[key] ?? (userOverrides[key] ?? false)
            }
        }

        lockedShelfCards = freshShelfCards
        lockedShelfLeads = freshShelfLeads
        hasLockedShelf = !siblingsPending && (!freshShelfCards.isEmpty || !allFreshGroups.isEmpty)
        hasLockedBands = !siblingsPending && (!allFreshGroups.isEmpty || !freshShelfCards.isEmpty)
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

    private mutating func reconcileLockedBandsInPlace(
        liveGroups freshLiveGroups: [SportsLeagueGroup401B],
        upcomingGroups freshUpcomingGroups: [SportsLeagueGroup401B],
        justHappenedGroups freshJustHappenedGroups: [SportsLeagueGroup401B]
    ) {
        let allFreshGroups = freshLiveGroups + freshUpcomingGroups + freshJustHappenedGroups
        let freshByID = Dictionary(
            allFreshGroups.flatMap(\.items).map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        var seenIDs = Set(
            (lockedLiveGroups + lockedUpcomingGroups + lockedJustHappenedGroups)
                .flatMap(\.items)
                .map(\.id)
        )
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

    private mutating func reconcileLockedShelfInPlace(_ freshShelfCards: [SportsFuturesShelf13013.ShelfCard]) {
        guard !lockedShelfCards.isEmpty else { return }
        // Update matching cards in place with refreshed odds/prices without
        // changing count or order while the reader is viewing the screen (#14338 Rule 7).
        let freshByID = Dictionary(
            freshShelfCards.map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        lockedShelfCards = lockedShelfCards.map { freshByID[$0.id] ?? $0 }
    }

    private mutating func reconcileLockedPinnedItemsInPlace(_ freshPinnedItems: [FeedItem]) {
        guard !lockedPinnedItems.isEmpty, !freshPinnedItems.isEmpty else { return }
        let freshByID = Dictionary(
            freshPinnedItems.map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        lockedPinnedItems = lockedPinnedItems.map { freshByID[$0.id] ?? $0 }
    }

    mutating func resetForExplicitReload(preserveCategories: Bool = false) {
        hasLockedSession = false
        hasLockedBands = false
        leagueOpenState = [:]
        lockedLiveGroups = []
        lockedUpcomingGroups = []
        lockedJustHappenedGroups = []
        lockedPinnedItems = []
        lockedIsShortList = false
        lockedServerGamesTotal = nil
        lockedShowShortListNotice = false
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
