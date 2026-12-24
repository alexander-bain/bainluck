import Combine
import os
import SwiftUI

private let logger = Logger(subsystem: "com.bainluck", category: "preferences")

/// Persists the Morning Digest push preference; returns the server-confirmed
/// value. Injectable so tests can drive success/failure without the network.
typealias MorningDigestUpdater = @Sendable (_ enabled: Bool) async throws -> Bool

/// Deletes a `(teamId, relationType)` favorite row on the server.
/// Injectable so tests can verify removal requests without hitting the network.
typealias FavoriteRemover = @Sendable (_ teamId: Int, _ relationType: String) async throws -> Void

@MainActor
final class PreferencesViewModel: ObservableObject {
    @Published private(set) var prefs: PreferencesResponse?
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    /// Tile-keyed, NOT server-keyed — see `OnboardingSportsData.tileAffinities`.
    @Published private(set) var sportAffinities: [String: Double] = [:]

    /// The last payload the server served, kept verbatim so a save can pass
    /// through categories this build has no tile for instead of erasing them.
    private var servedAffinities: [String: Double] = [:]

    // MARK: - Morning Digest (push preference)
    @Published private(set) var morningDigestEnabled = false
    @Published private(set) var morningDigestSaving = false
    @Published private(set) var morningDigestError: String?

    private let morningDigestUpdater: MorningDigestUpdater
    private let favoriteRemover: FavoriteRemover
    private var morningDigestSaveTask: Task<Void, Never>?

    private var affinitySaveTask: Task<Void, Never>?
    private var skipNetworkLoad = false

    init(
        morningDigestUpdater: @escaping MorningDigestUpdater = { enabled in
            let response = try await APIClient.shared.updatePushPreferences(morningDigest: enabled)
            return response.pushPreferences?.morningDigest ?? enabled
        },
        favoriteRemover: @escaping FavoriteRemover = { teamId, relationType in
            _ = try await APIClient.shared.removeFavorite(teamId: teamId, relationType: relationType)
        }
    ) {
        self.morningDigestUpdater = morningDigestUpdater
        self.favoriteRemover = favoriteRemover
    }

    #if DEBUG
    init(
        loadedPrefs: PreferencesResponse,
        sportAffinities: [String: Double] = ["nba": 1.0, "nfl": 0.75, "ncaab": 0.5, "soccer": 0.25],
        favoriteRemover: @escaping FavoriteRemover = { teamId, relationType in
            _ = try await APIClient.shared.removeFavorite(teamId: teamId, relationType: relationType)
        }
    ) {
        self.morningDigestUpdater = { enabled in enabled }
        self.favoriteRemover = favoriteRemover
        self.prefs = loadedPrefs
        self.sportAffinities = sportAffinities
        self.loading = false
        self.skipNetworkLoad = true
    }
    #endif

    // MARK: - Computed: Teams grouped by relation type

    /// Relation types combined into the single "Teams" section (Call 277 / `#15323` part 2).
    static let mergedTeamRelationTypes = ["follow", "local", "alma_mater"]

    var followTeams: [FavoriteItem] {
        prefs?.favorites.filter { $0.relationType == "follow" } ?? []
    }

    var localTeams: [FavoriteItem] {
        prefs?.favorites.filter { $0.relationType == "local" } ?? []
    }

    var almaMaterTeams: [FavoriteItem] {
        prefs?.favorites.filter { $0.relationType == "alma_mater" } ?? []
    }

    var rivalTeams: [FavoriteItem] {
        prefs?.favorites.filter { $0.relationType == "rival" } ?? []
    }

    /// Followed, local, and alma-mater teams merged into one list, deduplicated by `teamId`
    /// with followed teams kept first in their existing order and others appended after.
    var unifiedTeams: [FavoriteItem] {
        var seen = Set<Int>()
        var result: [FavoriteItem] = []
        for item in followTeams + localTeams + almaMaterTeams {
            if seen.insert(item.teamId).inserted {
                result.append(item)
            }
        }
        return result
    }

    var uniqueTeamCount: Int {
        Set((followTeams + localTeams + almaMaterTeams + rivalTeams).map(\.teamId)).count
    }

    var hasAnyTeams: Bool {
        !unifiedTeams.isEmpty || !rivalTeams.isEmpty
    }

    // MARK: - Load

    func load() async {
        guard !skipNetworkLoad else { return }
        loading = true
        do {
            let response = try await APIClient.shared.fetchPreferences()
            apply(loaded: response)
            logger.info("Preferences loaded: \(response.favorites.count) favorites")
        } catch {
            self.error = error.localizedDescription
            logger.error("Preferences load error: \(error)")
        }
        loading = false
    }

    /// Reflects a freshly-loaded preferences payload into published state.
    /// Extracted from `load()` so relaunch persistence (the server's stored
    /// opt-in reappearing on the toggle) is unit-testable without the network.
    /// A missing/omitted `push_preferences` block keeps Morning Digest OFF —
    /// never a silent opt-in.
    ///
    /// The served affinities are in the compressed server vocabulary (`nfl`,
    /// `college_football`, `golf_pga`, …) and the grid asks by tile key, so they
    /// are translated here rather than stored raw (#6671).
    func apply(loaded response: PreferencesResponse) {
        prefs = response
        servedAffinities = response.sportAffinities
        sportAffinities = OnboardingSportsData.tileAffinities(fromServed: response.sportAffinities)
        SportsInterestsCache14338.shared.saveTileAffinities(sportAffinities)
        // Reflect the server's stored value; opt-in default is false.
        morningDigestEnabled = response.pushPreferences?.morningDigest ?? false
        morningDigestError = nil
        error = nil
    }

    // MARK: - Remove Favorite

    func removeFavorite(teamId: Int, relationType: String) {
        let toDelete = applyOptimisticRemoval(teamId: teamId, relationTypes: [relationType])
        guard !toDelete.isEmpty else { return }
        Task { await performFavoriteRemovals(teamId: teamId, entries: toDelete) }
    }

    /// Removes a team from every non-rival list (`follow`, `local`, `alma_mater`) so removing
    /// a unified row does not reappear from another list while leaving `rival` untouched.
    func removeFromUnifiedTeams(teamId: Int) {
        let toDelete = applyOptimisticRemoval(teamId: teamId, relationTypes: Self.mergedTeamRelationTypes)
        guard !toDelete.isEmpty else { return }
        Task { await performFavoriteRemovals(teamId: teamId, entries: toDelete) }
    }

    func removeFromUnifiedTeamsAsync(teamId: Int) async {
        let toDelete = applyOptimisticRemoval(teamId: teamId, relationTypes: Self.mergedTeamRelationTypes)
        guard !toDelete.isEmpty else { return }
        await performFavoriteRemovals(teamId: teamId, entries: toDelete)
    }

    private func applyOptimisticRemoval(
        teamId: Int,
        relationTypes: [String]
    ) -> [(relationType: String, sportKey: String?)] {
        let relationSet = Set(relationTypes)
        let existing = (prefs?.favorites ?? []).filter {
            $0.teamId == teamId && relationSet.contains($0.relationType)
        }
        guard !existing.isEmpty else { return [] }

        // Preserve request order (`follow` -> `local` -> `alma_mater` -> others) and dedupe relationType.
        var seenRelations = Set<String>()
        var toDelete: [(relationType: String, sportKey: String?)] = []
        for type in relationTypes {
            if let hit = existing.first(where: { $0.relationType == type }),
               seenRelations.insert(type).inserted {
                toDelete.append((type, hit.sportKey))
            }
        }

        // Optimistic: remove matching rows synchronously so withAnimation captures the change.
        prefs = prefs.map { current in
            PreferencesResponse(
                homeLocation: current.homeLocation,
                sportAffinities: current.sportAffinities,
                onboardingCompleted: current.onboardingCompleted,
                favorites: current.favorites.filter {
                    !($0.teamId == teamId && relationSet.contains($0.relationType))
                },
                pushPreferences: current.pushPreferences
            )
        }
        return toDelete
    }

    private func performFavoriteRemovals(
        teamId: Int,
        entries: [(relationType: String, sportKey: String?)]
    ) async {
        do {
            for entry in entries {
                try await favoriteRemover(teamId, entry.relationType)
                logger.info("Removed favorite: team \(teamId) (\(entry.relationType))")
                AnalyticsService.trackFollowTeam(
                    action: "unfollow",
                    sport: entry.sportKey,
                    relationType: entry.relationType,
                    surface: "preferences"
                )
            }
        } catch {
            logger.error("Remove favorite failed: \(error)")
            // Reload to restore correct state
            await load()
        }
    }

    // MARK: - Affinity

    func affinityLevel(for key: String) -> AffinityLevel {
        guard let value = sportAffinities[key] else { return .nah }
        return AffinityLevel.allCases.first { $0.rawValue == value } ?? .nah
    }

    func setAffinity(_ key: String, level: AffinityLevel) {
        sportAffinities[key] = level.rawValue
        SportsInterestsCache14338.shared.saveTileAffinities(sportAffinities)
        debounceSaveAffinities()
    }

    private func debounceSaveAffinities() {
        affinitySaveTask?.cancel()
        affinitySaveTask = Task {
            do {
                try await Task.sleep(nanoseconds: 2_000_000_000)
            } catch {
                return // cancelled
            }
            await saveAffinities()
        }
    }

    /// The body the next save will PUT. Exposed (not private) so a test can
    /// prove one tap sends that tile once and drops nothing else.
    var affinitySavePayload: [String: Double] {
        OnboardingSportsData.savePayload(tiles: sportAffinities, preserving: servedAffinities)
    }

    private func saveAffinities() async {
        do {
            _ = try await APIClient.shared.updateSportAffinities(affinitySavePayload)
            logger.info("Sport affinities saved")
        } catch {
            logger.error("Save affinities failed: \(error)")
        }
    }

    // MARK: - Morning Digest

    /// Optimistically flips the toggle and persists it; supersedes any in-flight save.
    func setMorningDigest(_ enabled: Bool) {
        morningDigestSaveTask?.cancel()
        morningDigestSaveTask = Task { await self.applyMorningDigest(enabled) }
    }

    /// Applies the change: optimistic update, persist, and roll back on failure.
    /// Exposed (not private) so tests can await the full round-trip deterministically.
    func applyMorningDigest(_ enabled: Bool) async {
        guard enabled != morningDigestEnabled else { return }
        let previous = morningDigestEnabled
        morningDigestEnabled = enabled          // optimistic
        morningDigestError = nil
        morningDigestSaving = true
        do {
            let confirmed = try await morningDigestUpdater(enabled)
            if Task.isCancelled { return }      // superseded by a newer toggle
            morningDigestEnabled = confirmed
        } catch {
            if Task.isCancelled { return }
            morningDigestEnabled = previous     // roll back to pre-tap state
            morningDigestError = "Couldn't update Morning Digest. Try again."
            logger.error("Morning digest save failed: \(error)")
        }
        morningDigestSaving = false
    }
}
