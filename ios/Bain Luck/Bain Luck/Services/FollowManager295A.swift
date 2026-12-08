import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// MARK: - Ruling 295: A — Follow & My Stuff First (#11934)

nonisolated enum FollowedSubjectKind295A: String, Codable, Hashable, Sendable {
    case team
    case league
    case set
    case subject
}

nonisolated enum FollowedSetKind295A: String, Codable, Hashable, Sendable {
    case container
    case tournament
    case golfTournament
    case concept
}

nonisolated struct FollowedSubject295A: Codable, Identifiable, Hashable, Sendable {
    let kind: FollowedSubjectKind295A
    let slug: String
    var teamId: Int? = nil
    var sportKey: String? = nil
    var setKind: FollowedSetKind295A? = nil
    var marketId: Int? = nil
    var affinityCategory: String? = nil
    var searchQuery: String? = nil
    let name: String
    var logoUrl: String? = nil
    var primaryColor: String? = nil
    var followedAt: Date = Date()

    var id: String {
        switch kind {
        case .team:
            return "team:\(Self.normalizeSlug(slug))"
        case .league:
            return "league:\(Self.normalizeSlug(slug))"
        case .set:
            let subtype = setKind?.rawValue ?? "container"
            return "set:\(subtype):\(slug.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())"
        case .subject:
            return "subject:\(Self.normalizeSlug(slug))"
        }
    }

    var route: Route {
        switch kind {
        case .team:
            if let teamId, slug.isEmpty {
                return .teamDetail(slug: "\(teamId)")
            }
            return .teamDetail(slug: slug)
        case .league:
            if slug == "golf" || sportKey == "golf" {
                return .golfCategory
            }
            if slug.hasPrefix("tennis_") || (sportKey?.hasPrefix("tennis_") == true) {
                let key = sportKey ?? slug
                return .sportCategory(key: key, name: name)
            }
            return .leagueGrid(slug: slug)
        case .set:
            switch setKind ?? .container {
            case .container:
                return .containerHub(slug: slug, name: name)
            case .tournament:
                return .tournamentHub(slug: slug, name: name)
            case .golfTournament:
                return .golfTournament(slug: slug, name: name)
            case .concept:
                return .conceptCard(key: slug, name: name)
            }
        case .subject:
            if let marketId, marketId > 0 {
                return .futuresDetail(id: marketId)
            }
            let key = "\(affinityCategory ?? "") \(slug) \(name)".lowercased()
            if key.contains("entertainment") || key.contains("award") || key.contains("oscar")
                || key.contains("culture") || key.contains("movie") || key.contains("music") {
                return .entertainment
            }
            if key.contains("econ") || key.contains("macro") || key.contains("inflation")
                || key.contains("fed") || key.contains("rate") || key.contains("finance") {
                return .economics
            }
            if key.contains("politic") || key.contains("geopolitic") || key.contains("election") {
                return .politics
            }
            if key.contains("weather") || key.contains("climate") {
                return .weather
            }
            return .futuresList
        }
    }

    static func normalizeSlug(_ raw: String) -> String {
        let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let parts = lower.components(separatedBy: CharacterSet.alphanumerics.inverted).filter { !$0.isEmpty }
        return parts.joined(separator: "-")
    }

    static func isIndividualSport(_ sportKey: String?) -> Bool {
        guard let key = sportKey?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !key.isEmpty else {
            return false
        }
        return key.hasPrefix("tennis")
            || key.hasPrefix("golf")
            || key.hasPrefix("mma")
            || key.hasPrefix("boxing")
            || key.hasPrefix("motorsports")
    }

    static func team(
        slug: String,
        teamId: Int? = nil,
        name: String,
        sportKey: String? = nil,
        logoUrl: String? = nil,
        primaryColor: String? = nil
    ) -> FollowedSubject295A {
        let cleanSlug = slug.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? normalizeSlug(name)
            : slug.trimmingCharacters(in: .whitespacesAndNewlines)
        return FollowedSubject295A(
            kind: .team,
            slug: cleanSlug,
            teamId: teamId,
            sportKey: sportKey,
            setKind: nil,
            name: name.trimmingCharacters(in: .whitespacesAndNewlines),
            logoUrl: logoUrl,
            primaryColor: primaryColor
        )
    }

    static func teamFromEventSide(event: FeedEventData, isHome: Bool) -> FollowedSubject295A? {
        guard !isIndividualSport(event.sport) else { return nil }
        let rawName = (isHome ? event.homeTeam : event.awayTeam).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawName.isEmpty, rawName.uppercased() != "TBD" else { return nil }
        let data = isHome ? event.homeTeamData : event.awayTeamData
        let servedSlug = data?.slug?.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedSlug: String
        if let servedSlug, !servedSlug.isEmpty {
            resolvedSlug = servedSlug
        } else if let tid = data?.teamId, tid > 0 {
            resolvedSlug = "\(tid)"
        } else {
            resolvedSlug = normalizeSlug(rawName)
        }
        guard !resolvedSlug.isEmpty else { return nil }
        return FollowedSubject295A(
            kind: .team,
            slug: resolvedSlug,
            teamId: data?.teamId,
            sportKey: event.sport,
            setKind: nil,
            name: rawName,
            logoUrl: data?.logoSmall ?? data?.logoLarge,
            primaryColor: data?.primaryColor
        )
    }

    nonisolated struct EventCardTeamEntry295A: Sendable {
        let subject: FollowedSubject295A
        let shortName: String
        let opponentName: String
    }

    static func eventCardTeams(for event: FeedEventData) -> (away: EventCardTeamEntry295A?, home: EventCardTeamEntry295A?) {
        let shorts = TeamShortName.shortPair(away: event.awayTeam, home: event.homeTeam, sportKey: event.sport)
        let away = teamFromEventSide(event: event, isHome: false).map {
            EventCardTeamEntry295A(subject: $0, shortName: shorts.away, opponentName: event.homeTeam)
        }
        let home = teamFromEventSide(event: event, isHome: true).map {
            EventCardTeamEntry295A(subject: $0, shortName: shorts.home, opponentName: event.awayTeam)
        }
        return (away, home)
    }

    static func league(slug: String, sportKey: String, name: String) -> FollowedSubject295A {
        FollowedSubject295A(
            kind: .league,
            slug: slug.trimmingCharacters(in: .whitespacesAndNewlines),
            teamId: nil,
            sportKey: sportKey.trimmingCharacters(in: .whitespacesAndNewlines),
            setKind: nil,
            name: name.trimmingCharacters(in: .whitespacesAndNewlines)
        )
    }

    static func set(slug: String, setKind: FollowedSetKind295A, name: String) -> FollowedSubject295A {
        FollowedSubject295A(
            kind: .set,
            slug: slug.trimmingCharacters(in: .whitespacesAndNewlines),
            teamId: nil,
            sportKey: nil,
            setKind: setKind,
            name: name.trimmingCharacters(in: .whitespacesAndNewlines)
        )
    }

    static func subject(
        slug: String,
        name: String,
        affinityCategory: String? = nil,
        marketId: Int? = nil,
        logoUrl: String? = nil,
        primaryColor: String? = nil,
        searchQuery: String? = nil
    ) -> FollowedSubject295A {
        FollowedSubject295A(
            kind: .subject,
            slug: slug.trimmingCharacters(in: .whitespacesAndNewlines),
            teamId: nil,
            sportKey: nil,
            setKind: nil,
            marketId: marketId,
            affinityCategory: affinityCategory?.trimmingCharacters(in: .whitespacesAndNewlines),
            searchQuery: searchQuery?.trimmingCharacters(in: .whitespacesAndNewlines),
            name: name.trimmingCharacters(in: .whitespacesAndNewlines),
            logoUrl: logoUrl,
            primaryColor: primaryColor
        )
    }

    func matches(_ other: FollowedSubject295A) -> Bool {
        if id == other.id { return true }
        if kind == .subject && other.kind == .subject {
            if let lhsId = marketId, lhsId > 0, let rhsId = other.marketId, rhsId > 0 {
                return lhsId == rhsId
            }
            let lhsSlug = Self.normalizeSlug(slug)
            let rhsSlug = Self.normalizeSlug(other.slug)
            return !lhsSlug.isEmpty && lhsSlug == rhsSlug
        }
        guard kind == .team && other.kind == .team else { return false }

        let lhsValidId = (teamId ?? 0) > 0 ? teamId : nil
        let rhsValidId = (other.teamId ?? 0) > 0 ? other.teamId : nil

        // Explicit team IDs always win when both sides carry one.
        if let lhsId = lhsValidId, let rhsId = rhsValidId {
            return lhsId == rhsId
        }

        let lhsSlug = Self.normalizeSlug(slug)
        let rhsSlug = Self.normalizeSlug(other.slug)
        let lhsIsNumericSlug = !lhsSlug.isEmpty && lhsSlug.allSatisfy(\.isNumber)
        let rhsIsNumericSlug = !rhsSlug.isEmpty && rhsSlug.allSatisfy(\.isNumber)

        // Non-numeric canonical slug equality (respecting sportKey when both have one).
        if !lhsSlug.isEmpty, !lhsIsNumericSlug, !rhsIsNumericSlug, lhsSlug == rhsSlug {
            if let s1 = sportKey?.lowercased(), let s2 = other.sportKey?.lowercased(), !s1.isEmpty, !s2.isEmpty {
                return s1 == s2 || s1.split(separator: "_").first == s2.split(separator: "_").first
            }
            return true
        }

        // Name fallback applies when at most one side carries a numeric teamId (for example
        // an id-backed follow matched against a game card whose feed omitted `team_id`),
        // provided BOTH sides carry non-empty matching sport families.
        guard let s1 = sportKey?.lowercased(), let s2 = other.sportKey?.lowercased(), !s1.isEmpty, !s2.isEmpty else {
            return false
        }
        let sameSportFamily = s1 == s2 || s1.split(separator: "_").first == s2.split(separator: "_").first
        guard sameSportFamily else { return false }

        return Self.teamNamesEquivalent(name, other.name)
    }

    private static func teamTokensEquivalent(_ lhs: String, _ rhs: String) -> Bool {
        if lhs == rhs { return true }
        let (a, b) = lhs < rhs ? (lhs, rhs) : (rhs, lhs)
        return (a == "ft" && b == "fort")
            || (a == "mt" && b == "mount")
            || (a == "saint" && b == "st")
            || (a == "st" && b == "state")
            || (a == "univ" && b == "university")
    }

    /// Equal-token-count team-name comparison accepting standard unambiguous abbreviations
    /// (`St` <-> `State`/`Saint`, `Mt` <-> `Mount`, `Ft` <-> `Fort`, `Univ` <-> `University`),
    /// while refusing prefix collisions (`Michigan` != `Michigan State`, `North Carolina` != `North Carolina State`).
    static func teamNamesEquivalent(_ lhs: String, _ rhs: String) -> Bool {
        let lhsTokens = normalizeSlug(lhs).split(separator: "-").map(String.init)
        let rhsTokens = normalizeSlug(rhs).split(separator: "-").map(String.init)
        guard !lhsTokens.isEmpty, lhsTokens.count == rhsTokens.count else { return false }
        return zip(lhsTokens, rhsTokens).allSatisfy(teamTokensEquivalent)
    }
}

/// Pure rules for Ruling 295: A — My Stuff-first landing & tab bar order.
enum MyStuffLandingRule295A {
    /// My Stuff moves to the left of the tab bar for everyone.
    static let orderedTabs: [AppTab] = [.myStuff, .discover, .feed, .leagues, .search]

    /// A reader who follows or pins at least one thing opens on My Stuff;
    /// a reader with nothing followed or pinned still opens on Discover.
    static func initialTab(
        followedCount: Int,
        pinnedCount: Int,
        hasPersistedServerFollows: Bool = false
    ) -> AppTab {
        if followedCount > 0 || pinnedCount > 0 || hasPersistedServerFollows {
            return .myStuff
        }
        return .discover
    }
}

final class FollowManager295A: ObservableObject {
    static let shared = FollowManager295A()

    static let subjectsPrefName = "bainluck_followed_subjects"
    static let serverFavoritesFlagName = "bainluck_server_favorites_nonempty"
    static let locallyUnfollowedIdsPrefName = "bainluck_locally_unfollowed_team_ids"

    typealias TeamFavoriteSync = @Sendable (_ teamId: Int, _ following: Bool) async -> Void

    @Published private(set) var subjects: [FollowedSubject295A] = []
    /// Incremented only on explicit reader follow/unfollow actions (`toggle`),
    /// never on background server-favorites sync (`mergeServerFavorites`).
    @Published private(set) var userActionRevision: Int = 0

    private let defaults: UserDefaults
    private let teamSync: TeamFavoriteSync?
    private let checklistStore: FirstRunChecklistStore364A?
    private(set) var isAuthenticated: Bool = false
    private(set) var authenticatedUserID: String?
    /// #14244: Previously saved unsupported category follows preserved verbatim in
    /// `UserDefaults` whenever `save()` runs, while staying hidden from `subjects`.
    private var preservedIgnoredSubjects: [FollowedSubject295A] = []
    /// #14514: Tracks followed team IDs already probed in-session for missing `sportKey`
    /// backfill so repeated tab visits never issue duplicate network requests.
    private var attemptedSportKeyBackfillIds14514: Set<String> = []

    init(
        defaults: UserDefaults = .standard,
        initialSubjects: [FollowedSubject295A]? = nil,
        teamSync: TeamFavoriteSync? = nil,
        checklistStore: FirstRunChecklistStore364A? = nil
    ) {
        self.defaults = defaults
        self.teamSync = teamSync
        self.checklistStore = checklistStore
        if let initialSubjects {
            self.subjects = initialSubjects.filter(FollowSupportPolicy14244.isSupportedForMyStuff)
            self.preservedIgnoredSubjects = initialSubjects.filter { !FollowSupportPolicy14244.isSupportedForMyStuff($0) }
            _ = normalizeStoredLeagueKeys14514()
            save()
        } else {
            load()
        }
    }

    var hasFollows: Bool { !subjects.isEmpty }

    var hasPersistedServerFollows: Bool {
        defaults.bool(forKey: Self.serverFavoritesFlagName)
    }

    func setAuthenticated(_ authenticated: Bool, userID: String? = nil) {
        isAuthenticated = authenticated
        authenticatedUserID = authenticated ? userID : nil
    }

    @MainActor
    func recordServerFavoritesCount(_ count: Int) {
        defaults.set(count > 0, forKey: Self.serverFavoritesFlagName)
    }

    @MainActor
    func mergeServerFavorites(_ favorites: [FavoriteItem]) {
        let suppressedIds = loadLocallyUnfollowedTeamIds()
        let activeFavorites = favorites.filter { $0.relationType != "rival" && !suppressedIds.contains($0.teamId) }
        defaults.set(!activeFavorites.isEmpty, forKey: Self.serverFavoritesFlagName)
        var changed = false
        for fav in activeFavorites {
            let candidate = FollowedSubject295A.team(
                slug: "\(fav.teamId)",
                teamId: fav.teamId,
                name: fav.teamName,
                sportKey: fav.sportKey,
                logoUrl: fav.logoUrl
            )
            if let existingIdx = subjects.firstIndex(where: { $0.matches(candidate) }) {
                if (subjects[existingIdx].teamId ?? 0) <= 0 {
                    subjects[existingIdx].teamId = fav.teamId
                    if subjects[existingIdx].logoUrl == nil {
                        subjects[existingIdx].logoUrl = fav.logoUrl
                    }
                    changed = true
                }
                if SportsLeagueVisibility14338.canonicalLeagueKey(for: subjects[existingIdx].sportKey) == nil,
                   let canonicalFavSport = SportsLeagueVisibility14338.canonicalLeagueKey(for: fav.sportKey) {
                    subjects[existingIdx].sportKey = canonicalFavSport
                    changed = true
                }
            } else {
                subjects.append(candidate)
                changed = true
            }
        }
        if changed { save() }
    }

    func isFollowing(_ subject: FollowedSubject295A) -> Bool {
        subjects.contains { $0.matches(subject) }
    }

    /// Toggles follow state in one tap with no account required.
    /// Returns `true` when the subject is now followed, `false` when unfollowed.
    @MainActor
    @discardableResult
    func toggle(_ subject: FollowedSubject295A) -> Bool {
        guard FollowSupportPolicy14244.isSupportedForMyStuff(subject) else {
            return false
        }
        if let idx = subjects.firstIndex(where: { $0.matches(subject) }) {
            let removed = subjects.remove(at: idx)
            if let tid = removed.teamId, tid > 0 {
                markLocallyUnfollowed(teamId: tid, unfollowed: true)
            }
            if subjects.isEmpty {
                defaults.set(false, forKey: Self.serverFavoritesFlagName)
            }
            save()
            userActionRevision &+= 1
            notifyFollowAction(didAddFollow: false)
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            #endif
            syncServerTeamIfNeeded(removed, following: false)
            return false
        } else {
            var added = subject
            added.followedAt = Date()
            if let tid = added.teamId, tid > 0 {
                markLocallyUnfollowed(teamId: tid, unfollowed: false)
            }
            subjects.insert(added, at: 0)
            save()
            userActionRevision &+= 1
            AnonymousFunnelCounts608A.shared.recordFirstFollow()
            let isFirstRunSetPlaceholder = added.kind == .subject
                && added.slug.hasPrefix(Self.firstRunSetSlugPrefix14488)
            if defaults === UserDefaults.standard && !isFirstRunSetPlaceholder {
                AccountPitchMomentController14536.shared.recordFirstFollow(
                    subjectName: added.name,
                    isAuthenticated: isAuthenticated
                )
            }
            notifyFollowAction(didAddFollow: true)
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            #endif
            syncServerTeamIfNeeded(added, following: true)
            return true
        }
    }

    @MainActor
    private func notifyFollowAction(didAddFollow: Bool) {
        let target = checklistStore ?? (defaults === UserDefaults.standard ? FirstRunChecklistStore364A.shared : nil)
        let followCount = nonFirstRunSetFollowCount14488
        target?.syncFollowCount(
            followCount,
            markFollowCompleted: didAddFollow && followCount > 0
        )
    }

    static let firstRunSetSlugPrefix14488 = "set:"

    /// Count of followed subjects excluding first-run Discover set picks (which are already counted
    /// in `FirstRunChecklistState364A.selectedSetSlugs`), preventing double-counting in `"N followed"`.
    var nonFirstRunSetFollowCount14488: Int {
        subjects.filter { !($0.kind == .subject && $0.slug.hasPrefix(Self.firstRunSetSlugPrefix14488)) }.count
    }

    private func isFirstRunSetSubject14488(
        _ subject: FollowedSubject295A,
        matching candidate: FollowedSubject295A
    ) -> Bool {
        subject.kind == .subject
            && subject.slug.hasPrefix(Self.firstRunSetSlugPrefix14488)
            && (subject.id == candidate.id
                || subject.slug.caseInsensitiveCompare(candidate.slug) == .orderedSame)
    }

    /// Reconciles first-run Discover set picks (`#14488`) into `FollowManager295A.subjects` so every
    /// chosen set or topic appears on My Stuff's first screen alongside followed teams, while
    /// preserving all team, league, and other subject follows.
    @MainActor
    func syncFirstRunSelectedSets14488(
        _ selectedSlugs: Set<String>,
        from availableSets: [FirstRunSetChoice364A]
    ) {
        var changed = false
        for choice in availableSets {
            let candidate = choice.followedSubject295A
            if selectedSlugs.contains(choice.slug) {
                if let idx = subjects.firstIndex(where: { isFirstRunSetSubject14488($0, matching: candidate) }) {
                    if subjects[idx].marketId != candidate.marketId
                        || subjects[idx].logoUrl != candidate.logoUrl
                        || subjects[idx].affinityCategory != candidate.affinityCategory {
                        subjects[idx].marketId = candidate.marketId
                        subjects[idx].logoUrl = candidate.logoUrl
                        subjects[idx].affinityCategory = candidate.affinityCategory
                        changed = true
                    }
                } else {
                    var added = candidate
                    added.followedAt = Date()
                    subjects.append(added)
                    changed = true
                }
            } else {
                let before = subjects.count
                subjects.removeAll { isFirstRunSetSubject14488($0, matching: candidate) }
                if subjects.count != before {
                    changed = true
                }
            }
        }
        if changed {
            save()
            userActionRevision &+= 1
        }
    }

    private func loadLocallyUnfollowedTeamIds() -> Set<Int> {
        let arr = defaults.array(forKey: Self.locallyUnfollowedIdsPrefName) as? [Int] ?? []
        return Set(arr)
    }

    private func markLocallyUnfollowed(teamId: Int, unfollowed: Bool) {
        var current = loadLocallyUnfollowedTeamIds()
        if unfollowed {
            current.insert(teamId)
        } else {
            current.remove(teamId)
        }
        defaults.set(Array(current).sorted(), forKey: Self.locallyUnfollowedIdsPrefName)
    }

    private func syncServerTeamIfNeeded(_ subject: FollowedSubject295A, following: Bool) {
        guard subject.kind == .team, let teamId = subject.teamId, teamId > 0 else { return }
        if let teamSync {
            Task { await teamSync(teamId, following) }
            return
        }
        guard isAuthenticated else { return }
        let defaultsRef = defaults
        Task {
            if following {
                _ = try? await APIClient.shared.addFavorite(teamId: teamId, relationType: "follow")
            } else if (try? await APIClient.shared.removeFavorite(teamId: teamId, relationType: "follow")) != nil {
                var set = Set((defaultsRef.array(forKey: Self.locallyUnfollowedIdsPrefName) as? [Int]) ?? [])
                set.remove(teamId)
                defaultsRef.set(Array(set).sorted(), forKey: Self.locallyUnfollowedIdsPrefName)
            }
        }
    }

    private func load() {
        guard let data = defaults.data(forKey: Self.subjectsPrefName),
              let decoded = try? JSONDecoder().decode([FollowedSubject295A].self, from: data) else {
            subjects = []
            preservedIgnoredSubjects = []
            return
        }
        subjects = decoded.filter(FollowSupportPolicy14244.isSupportedForMyStuff)
        preservedIgnoredSubjects = decoded.filter { !FollowSupportPolicy14244.isSupportedForMyStuff($0) }
        if normalizeStoredLeagueKeys14514() {
            save()
        }
    }

    private func save() {
        guard let data = try? JSONEncoder().encode(subjects + preservedIgnoredSubjects) else { return }
        defaults.set(data, forKey: Self.subjectsPrefName)
    }

    /// Normalizes any non-canonical alias `sportKey` on stored `.team` and `.league`
    /// subjects (and fills `.league` `sportKey` from `slug`/`name` when missing) (#14514).
    private func normalizeStoredLeagueKeys14514() -> Bool {
        var changed = false
        for idx in subjects.indices where subjects[idx].kind == .team || subjects[idx].kind == .league {
            guard let resolved = SportsLeagueVisibility14338.resolvedLeagueKey(for: subjects[idx]) else {
                continue
            }
            if subjects[idx].sportKey != resolved {
                subjects[idx].sportKey = resolved
                changed = true
            }
        }
        return changed
    }

    /// Persists `event.sport` onto any followed `.team` missing a canonical `sportKey`
    /// when that team is spotted in loaded feed events (#14514).
    @MainActor
    func backfillSportKeysFromEvents14514(_ items: [FeedItem]) {
        guard !items.isEmpty else { return }
        let unresolvedIndices = subjects.indices.filter { idx in
            subjects[idx].kind == .team && SportsLeagueVisibility14338.resolvedLeagueKey(for: subjects[idx]) == nil
        }
        guard !unresolvedIndices.isEmpty else { return }

        var changed = false
        for idx in unresolvedIndices {
            let subject = subjects[idx]
            let targetTeamId = subject.teamId
            let targetSlug = FollowedSubject295A.normalizeSlug(subject.slug)
            let targetName = subject.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

            for item in items {
                guard let event = item.event,
                      let canonicalSport = SportsLeagueVisibility14338.canonicalLeagueKey(for: event.sport) else {
                    continue
                }
                let matchedId = targetTeamId.map { tid in
                    tid > 0 && (event.homeTeamData?.teamId == tid || event.awayTeamData?.teamId == tid)
                } ?? false
                let matchedSlug = !targetSlug.isEmpty && (
                    event.homeTeamData?.slug.map(FollowedSubject295A.normalizeSlug) == targetSlug
                        || event.awayTeamData?.slug.map(FollowedSubject295A.normalizeSlug) == targetSlug
                )
                let matchedName = !targetName.isEmpty && (
                    event.homeTeam.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == targetName
                        || event.awayTeam.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == targetName
                )
                if matchedId || matchedSlug || matchedName {
                    subjects[idx].sportKey = canonicalSport
                    changed = true
                    break
                }
            }
        }
        if changed {
            save()
            userActionRevision &+= 1
        }
    }

    /// Resolves missing `sportKey` on legacy followed teams saved before `#14514`
    /// via team page (for non-numeric slugs) or search, persisting the league key so
    /// the Sports tab keeps that team's league open even on days the team does not play.
    @MainActor
    func backfillMissingTeamSportKeys14514(
        teamPageLoader: (@Sendable (String) async throws -> TeamPageResponse)? = nil,
        searchLoader: (@Sendable (String) async throws -> SearchResponse)? = nil
    ) async {
        let candidates = subjects.filter { subject in
            subject.kind == .team
                && SportsLeagueVisibility14338.resolvedLeagueKey(for: subject) == nil
                && !attemptedSportKeyBackfillIds14514.contains(subject.id)
        }
        guard !candidates.isEmpty else { return }
        for candidate in candidates {
            attemptedSportKeyBackfillIds14514.insert(candidate.id)
        }

        let loadTeamPage = teamPageLoader ?? { slug in
            try await APIClient.shared.fetchTeamPage(slug: slug)
        }
        let loadSearch = searchLoader ?? { query in
            try await APIClient.shared.fetchSearch(query: query)
        }

        var changed = false
        for candidate in candidates {
            var resolvedSportKey: String? = nil
            var resolvedTeamId: Int? = nil

            let trimmedSlug = candidate.slug.trimmingCharacters(in: .whitespacesAndNewlines)
            let isNumericSlug = !trimmedSlug.isEmpty && trimmedSlug.allSatisfy(\.isNumber)
            if !trimmedSlug.isEmpty && !isNumericSlug,
               let page = try? await loadTeamPage(trimmedSlug) {
                resolvedSportKey = SportsLeagueVisibility14338.canonicalLeagueKey(for: page.team.sportKey)
                if page.team.id > 0 {
                    resolvedTeamId = page.team.id
                }
            }

            if resolvedSportKey == nil {
                let query = (candidate.searchQuery?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false)
                    ? candidate.searchQuery!.trimmingCharacters(in: .whitespacesAndNewlines)
                    : candidate.name.trimmingCharacters(in: .whitespacesAndNewlines)
                if !query.isEmpty, let response = try? await loadSearch(query) {
                    let targetSlug = FollowedSubject295A.normalizeSlug(candidate.slug)
                    let targetName = candidate.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                    let matchedTeam = (response.teams ?? []).first { team in
                        if let tid = candidate.teamId, tid > 0, team.id == tid {
                            return true
                        }
                        if let teamSlug = team.slug.map(FollowedSubject295A.normalizeSlug),
                           !targetSlug.isEmpty, !isNumericSlug, teamSlug == targetSlug {
                            return true
                        }
                        let candidateTeamName = team.name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
                        return !targetName.isEmpty && candidateTeamName == targetName
                    }
                    if let matchedTeam {
                        resolvedSportKey = SportsLeagueVisibility14338.canonicalLeagueKey(for: matchedTeam.sportKey)
                        if matchedTeam.id > 0 {
                            resolvedTeamId = matchedTeam.id
                        }
                    }
                }
            }

            guard let canonicalKey = resolvedSportKey,
                  let idx = subjects.firstIndex(where: { $0.id == candidate.id }) else {
                continue
            }
            if subjects[idx].sportKey != canonicalKey {
                subjects[idx].sportKey = canonicalKey
                changed = true
            }
            if (subjects[idx].teamId ?? 0) <= 0, let tid = resolvedTeamId {
                subjects[idx].teamId = tid
                changed = true
            }
        }

        if changed {
            save()
            userActionRevision &+= 1
        }
    }
}

private struct FollowManagerEnvironmentKey295A: EnvironmentKey {
    static let defaultValue: FollowManager295A = .shared
}

extension EnvironmentValues {
    var followManager295A: FollowManager295A {
        get { self[FollowManagerEnvironmentKey295A.self] }
        set { self[FollowManagerEnvironmentKey295A.self] = newValue }
    }
}
