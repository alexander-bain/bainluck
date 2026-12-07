import Combine
import Foundation
import os
import SwiftUI

private let logger = Logger(subsystem: "com.bainluck", category: "first-run-212a")

/// Drives the revised approved `212-A` first-run flow (`#11934`, `#13517`, `359: A`):
/// - Screens `2A..2C`: three live, unsettled real-card pairs where cards themselves are the
///   direct tap targets, with `"Three quick picks, then you're in."` once on Screen 1,
///   `"Your picks decide what Discover shows first."` + `"Tap any you'd check. Both or neither is fine."`,
///   and a single `"Neither, next"` / `"Next"` button.
/// - Screen `2D`: `"Any cities, schools or subjects you care about?"` + `"We'll put these first in Discover and My Stuff."`,
///   showing real served rotating examples (or still line under Reduce Motion), non-clearing single-tap search,
///   and `359: A` plain-sentence chip confirmation / waiting / could-not-read fallback states.
@MainActor
final class FirstRunViewModel212A: ObservableObject {
    typealias FeedLoader = @Sendable () async throws -> [FeedItem]
    typealias SearchSuggestionsLoader = @Sendable () async throws -> [SearchSuggestionEntry212A]
    typealias TeamSearchLoader = @Sendable (String) async throws -> [TeamSearchResult]
    typealias GlobalSearchLoader = @Sendable (String) async throws -> SearchResponse
    typealias OnboardingSubmitter = @Sendable (OnboardingSubmission) async throws -> OnboardingResponse
    typealias SentenceParserLoader = @Sendable (String) async throws -> FirstRunSentenceResponse359A

    // 0, 1, 2 = pairs 2A..2C; 3 = unified search / sentence box 2D
    @Published private(set) var stepIndex: Int = 0
    @Published private(set) var pairs: [FirstRunPair212A]
    @Published private(set) var isLoadingPairs: Bool = false
    @Published private(set) var pairsLoadFailed: Bool = false
    @Published private(set) var selectedSides: [Int: Set<FirstRunPairSide212A>] = [:]
    @Published private(set) var servedExamples: [FirstRunExamplePrompt212A] = []
    @Published private(set) var pairChangeSummaryLine: String? = nil

    // Screen 2D state
    @Published var searchQuery: String = ""
    @Published private(set) var suggestions: [FirstRunSuggestion212A] = []
    @Published private(set) var pickedItems: [FirstRunSuggestion212A] = []
    @Published private(set) var pickedMarketIds: Set<Int> = []
    @Published private(set) var boostedTerms: [String] = []
    @Published private(set) var isSearching: Bool = false
    @Published private(set) var isSlowSearch: Bool = false
    @Published private(set) var searchCompletedOnce: Bool = false
    @Published private(set) var searchFailed: Bool = false
    @Published private(set) var searchPartiallyFailed: Bool = false
    @Published private(set) var categoryInterests: [String: Double] = [:]
    @Published private(set) var isFinishing: Bool = false
    @Published private(set) var sentenceState: FirstRunSentenceState359A = .idle

    let totalSteps: Int = 4

    private let initialArrivedHeadline: String?
    private let discoverFeedLoader: FeedLoader
    private let sportsFeedLoader: FeedLoader?
    private let searchSuggestionsLoader: SearchSuggestionsLoader?
    private let searchLocationTeams: TeamSearchLoader
    private let searchTeamsByName: TeamSearchLoader
    private let searchGlobal: GlobalSearchLoader
    private let submitOnboarding: OnboardingSubmitter
    private let sentenceParser: SentenceParserLoader?
    private let defaults: UserDefaults
    private let debounceNs: UInt64
    private let sentenceTimeoutNs: UInt64
    private let slowSearchThresholdNs: UInt64
    private let exampleValidationTimeoutNs: UInt64
    private let shouldValidateServedExamples: Bool

    private var didStartInteraction = false
    private var didAttemptPairLoad = false
    private var debounceTask: Task<Void, Never>?
    private var slowSearchTask: Task<Void, Never>?
    private var activeTypeaheadId: UUID?
    private var immediateExampleQuery: String?

    init(
        arrivedHeadline: String? = nil,
        initialPairs: [FirstRunPair212A]? = nil,
        initialExamples: [FirstRunExamplePrompt212A] = [],
        initialStep: Int = 0,
        defaults: UserDefaults = .standard,
        debounceNs: UInt64 = 240_000_000,
        sentenceTimeoutNs: UInt64 = 5_000_000_000,
        slowSearchThresholdNs: UInt64 = 3_000_000_000,
        exampleValidationTimeoutNs: UInt64 = 4_000_000_000,
        validateServedExamplesOnLoad: Bool? = nil,
        feedLoader: FeedLoader? = nil,
        sportsFeedLoader: FeedLoader? = nil,
        searchSuggestionsLoader: SearchSuggestionsLoader? = nil,
        searchLocationTeams: TeamSearchLoader? = nil,
        searchTeamsByName: TeamSearchLoader? = nil,
        searchGlobal: GlobalSearchLoader? = nil,
        submitOnboarding: OnboardingSubmitter? = nil,
        sentenceParser: SentenceParserLoader? = nil
    ) {
        self.initialArrivedHeadline = arrivedHeadline
        self.pairs = initialPairs ?? []
        self.servedExamples = initialExamples
        self.stepIndex = max(0, min(3, initialStep))
        self.defaults = defaults
        self.debounceNs = debounceNs
        self.sentenceTimeoutNs = sentenceTimeoutNs
        self.slowSearchThresholdNs = slowSearchThresholdNs
        self.exampleValidationTimeoutNs = exampleValidationTimeoutNs
        self.shouldValidateServedExamples = validateServedExamplesOnLoad
            ?? (feedLoader == nil || searchLocationTeams != nil || searchTeamsByName != nil || searchGlobal != nil)
        self.discoverFeedLoader = feedLoader ?? {
            try await APIClient.shared.fetchFeed(limit: 40, cacheTTL: 60).items
        }
        self.sportsFeedLoader = sportsFeedLoader ?? (feedLoader == nil ? {
            try await APIClient.shared.fetchFeed(limit: 20, mode: "sports", cacheTTL: 60).items
        } : nil)
        if let customSuggestions = searchSuggestionsLoader {
            self.searchSuggestionsLoader = customSuggestions
        } else if feedLoader != nil {
            self.searchSuggestionsLoader = nil
        } else {
            self.searchSuggestionsLoader = {
                (try? await APIClient.shared.fetchSearchSuggestions().suggestions) ?? []
            }
        }
        self.searchLocationTeams = searchLocationTeams ?? { query in
            try await APIClient.shared.searchTeamsByLocation(query: query)
        }
        self.searchTeamsByName = searchTeamsByName ?? { query in
            try await APIClient.shared.searchTeams(query: query)
        }
        self.searchGlobal = searchGlobal ?? { query in
            try await APIClient.shared.fetchSearch(query: query)
        }
        self.submitOnboarding = submitOnboarding ?? { submission in
            try await APIClient.shared.submitOnboarding(submission)
        }
        self.sentenceParser = sentenceParser
    }

    var currentPair: FirstRunPair212A? {
        guard stepIndex >= 0 && stepIndex < pairs.count else { return nil }
        return pairs[stepIndex]
    }

    var isOnPairStep: Bool {
        stepIndex < 3
    }

    var isOnTypeaheadStep: Bool {
        stepIndex >= 3
    }

    func selectedSidesForStep(_ index: Int) -> Set<FirstRunPairSide212A> {
        selectedSides[index] ?? []
    }

    func selectedPairCards() -> [FirstRunCard212A] {
        var out: [FirstRunCard212A] = []
        for (idx, pair) in pairs.enumerated() {
            let sides = selectedSides[idx] ?? []
            if sides.contains(.top) { out.append(pair.topCard) }
            if sides.contains(.bottom) { out.append(pair.bottomCard) }
        }
        return out
    }

    // MARK: - Live Feed & Served Examples Load

    func loadLivePairsIfNeeded(forceReload: Bool = false, prefetchedItems: [FeedItem]? = nil) async {
        if !forceReload {
            guard !didStartInteraction else { return }
            if !pairs.isEmpty && !servedExamples.isEmpty { return }
            if didAttemptPairLoad && pairsLoadFailed { return }
        }
        didAttemptPairLoad = true
        isLoadingPairs = pairs.isEmpty
        pairsLoadFailed = false

        let combined: [FeedItem]
        if let prefetchedItems, !prefetchedItems.isEmpty {
            combined = prefetchedItems
        } else {
            let discItems = (try? await discoverFeedLoader()) ?? []
            let resolvedSports: [FeedItem]
            if let sportsLoader = sportsFeedLoader {
                resolvedSports = (try? await sportsLoader()) ?? []
            } else {
                resolvedSports = []
            }
            combined = discItems + resolvedSports
        }
        let searchSugs: [SearchSuggestionEntry212A] = (try? await searchSuggestionsLoader?()) ?? []
        let builtPairs = FirstRunPair212A.buildPairs(
            from: combined,
            arrivedHeadline: initialArrivedHeadline
        )
        let builtExamples = FirstRunServedExamples212A.buildExamples(
            from: combined,
            searchSuggestions: searchSugs
        )

        if !didStartInteraction && pairs.isEmpty {
            pairs = builtPairs
            pairsLoadFailed = builtPairs.count < 3
        } else if pairs.isEmpty {
            pairsLoadFailed = true
        }
        isLoadingPairs = false
        if servedExamples.isEmpty && !builtExamples.isEmpty {
            let finalExamples: [FirstRunExamplePrompt212A]
            if shouldValidateServedExamples {
                finalExamples = await validateServedExamples(builtExamples)
            } else {
                finalExamples = builtExamples
            }
            if servedExamples.isEmpty {
                servedExamples = finalExamples
            }
        }
    }

    private func validateSingleExampleCandidate(_ candidate: FirstRunExamplePrompt212A) async -> Bool {
        let trimmed = candidate.query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 2 else { return false }

        func hitCity() async -> Bool {
            guard let loc = try? await searchLocationTeams(trimmed) else { return false }
            return !Self.prioritizedCityTeams(loc, query: trimmed).isEmpty
        }
        func hitTeam() async -> Bool {
            guard let teams = try? await searchTeamsByName(trimmed) else { return false }
            return !FirstRunSuggestion212A.fromTeamSearchResults(teams).isEmpty
        }
        func hitGlobal() async -> Bool {
            guard let global = try? await searchGlobal(trimmed) else { return false }
            return !FirstRunSuggestion212A.fromEventSearchResponse(global, query: trimmed).isEmpty
        }

        // Check in preferred order per kind (short-circuiting on first hit) while falling through all three
        // endpoints when earlier ones miss, matching `fetchTypeaheadSuggestions(query:)`'s accept/reject set
        // identically without firing 3 concurrent requests per candidate.
        switch candidate.kind {
        case .city:
            if await hitCity() { return true }
            if await hitTeam() { return true }
            return await hitGlobal()
        case .school:
            if await hitTeam() { return true }
            if await hitGlobal() { return true }
            return await hitCity()
        case .subject:
            if await hitGlobal() { return true }
            if await hitTeam() { return true }
            return await hitCity()
        }
    }

    /// Dynamically checks each candidate in small batches of 2 against its matching
    /// search endpoint so first-run warm-up never bursts the anonymous rate limit.
    func validateServedExamples(
        _ candidates: [FirstRunExamplePrompt212A],
        timeoutNs: UInt64? = nil
    ) async -> [FirstRunExamplePrompt212A] {
        guard !candidates.isEmpty else { return [] }
        let effectiveTimeout = timeoutNs ?? exampleValidationTimeoutNs
        var accepted: [FirstRunExamplePrompt212A] = []
        let batchSize = 2
        for start in stride(from: 0, to: candidates.count, by: batchSize) {
            let slice = Array(candidates[start..<min(start + batchSize, candidates.count)])
            let batchAccepted = await withTaskGroup(of: (Int, FirstRunExamplePrompt212A?).self) { group in
                for (offset, candidate) in slice.enumerated() {
                    group.addTask { [weak self] in
                        guard let self else { return (offset, nil) }
                        let valid = (try? await self.raceWithTimeout(nanoseconds: effectiveTimeout) {
                            await self.validateSingleExampleCandidate(candidate)
                        }) ?? false
                        return (offset, valid ? candidate : nil)
                    }
                }
                var rows: [(Int, FirstRunExamplePrompt212A)] = []
                for await (offset, candidate) in group {
                    if let candidate {
                        rows.append((offset, candidate))
                    }
                }
                return rows.sorted { $0.0 < $1.0 }.map(\.1)
            }
            accepted.append(contentsOf: batchAccepted)
        }
        return accepted
    }

    // MARK: - Step 2A..2C Card Toggle & Next

    /// Tapping a card selects or clears it immediately on the first tap (Alex Point 7).
    func toggleCard(_ side: FirstRunPairSide212A, forPairIndex index: Int) {
        guard index >= 0 && index < pairs.count else { return }
        didStartInteraction = true
        var current = selectedSides[index] ?? []
        if current.contains(side) {
            current.remove(side)
        } else {
            current.insert(side)
        }
        selectedSides[index] = current
    }

    /// Commits any tapped card(s) on the active pair screen and advances via the single CTA button.
    func advanceFromCurrentPair(
        followManager: FollowManager295A,
        pinManager: PinManager? = nil
    ) {
        guard stepIndex < 3 else { return }
        didStartInteraction = true

        if stepIndex < pairs.count {
            let pair = pairs[stepIndex]
            let chosen = selectedSides[stepIndex] ?? []
            if chosen.contains(.top) {
                boost(pair.topCard, followManager: followManager, pinManager: pinManager)
            }
            if chosen.contains(.bottom) {
                boost(pair.bottomCard, followManager: followManager, pinManager: pinManager)
            }
        }

        if stepIndex < 3 {
            stepIndex += 1
        }
        if stepIndex >= 3 {
            recomputePairChangeSummary()
        }
    }

    private func boost(
        _ card: FirstRunCard212A,
        followManager: FollowManager295A,
        pinManager: PinManager?
    ) {
        categoryInterests[card.affinityCategory] = 1.0
        if let mid = card.marketId {
            pickedMarketIds.insert(mid)
            if let pinManager, !pinManager.isPinned(type: "future", id: mid) {
                _ = pinManager.togglePin(type: "future", id: mid)
            }
        }
        for kw in card.matchKeywords where !kw.isEmpty && !boostedTerms.contains(kw) {
            boostedTerms.append(kw)
        }
        if let subject = card.followedSubject {
            let sug = FirstRunSuggestion212A(
                id: subject.id,
                name: subject.name,
                sportOrCategoryLabel: subject.sportKey.map { sportDisplayName(for: $0) }
                    ?? sportCategoryDisplayName(card.affinityCategory),
                contextLine: nil,
                logoUrl: card.logoUrl,
                primaryColorHex: card.accentHex,
                teamId: subject.teamId,
                sportKey: subject.sportKey,
                followedSubject: subject,
                affinityCategory: card.affinityCategory,
                marketId: card.marketId,
                matchKeywords: card.matchKeywords
            )
            if !pickedItems.contains(where: { $0.id == sug.id }) {
                pickedItems.append(sug)
            }
            if !followManager.isFollowing(subject) {
                _ = followManager.toggle(subject)
            }
        }
    }

    private func recomputePairChangeSummary() {
        pairChangeSummaryLine = FirstRunPreferences212A.changeSummaryLine(from: selectedPairCards())
    }

    func goBack() {
        if stepIndex > 0 {
            stepIndex -= 1
        }
    }

    /// Skips the current screen (including bypassing a failed pair load straight to Screen 2D).
    func skipCurrentStep(
        followManager: FollowManager295A,
        pinManager: PinManager? = nil,
        authManager: AuthManager,
        onDismiss: () -> Void
    ) {
        didStartInteraction = true
        if stepIndex < 3 {
            stepIndex += 1
            if stepIndex >= 3 {
                recomputePairChangeSummary()
            }
        } else {
            finish(
                followManager: followManager,
                pinManager: pinManager,
                authManager: authManager,
                onDismiss: onDismiss
            )
        }
    }

    // MARK: - Step 2D Unified Typeahead & 359: A Plain-Sentence Confirmation

    func onQueryChange(followManager: FollowManager295A? = nil) {
        debounceTask?.cancel()
        let trimmed = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        if let pendingExample = immediateExampleQuery, pendingExample == trimmed {
            immediateExampleQuery = nil
            return
        }
        immediateExampleQuery = nil
        guard trimmed.count >= 2 else {
            slowSearchTask?.cancel()
            slowSearchTask = nil
            activeTypeaheadId = nil
            suggestions = []
            isSearching = false
            isSlowSearch = false
            searchCompletedOnce = false
            searchFailed = false
            searchPartiallyFailed = false
            sentenceState = .idle
            return
        }

        isSearching = true
        isSlowSearch = false
        searchFailed = false
        searchPartiallyFailed = false
        let delay = debounceNs
        debounceTask = Task { [weak self] in
            if delay > 0 {
                try? await Task.sleep(nanoseconds: delay)
            }
            guard let self, !Task.isCancelled else { return }
            if FirstRunSentenceMode359A.isEnabledInBuild,
               self.sentenceParser != nil,
               FirstRunSentenceMode359A.looksLikePlainSentence(trimmed) {
                await self.performSentenceParse(query: trimmed, followManager: followManager)
            } else {
                self.sentenceState = .idle
                await self.performTypeahead(query: trimmed)
            }
        }
    }

    func applyExampleQuery(_ query: String) {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        debounceTask?.cancel()
        slowSearchTask?.cancel()
        slowSearchTask = nil
        immediateExampleQuery = trimmed
        searchQuery = query
        sentenceState = .idle
        if trimmed.count >= 2 {
            isSearching = true
            isSlowSearch = false
            searchCompletedOnce = false
            searchFailed = false
            searchPartiallyFailed = false
        }
        Task { [weak self] in
            await self?.performTypeahead(query: query)
        }
    }

    func fetchTypeaheadOutcome(query rawQuery: String) async -> (suggestions: [FirstRunSuggestion212A], allFailed: Bool, anyFailed: Bool) {
        let trimmed = rawQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 2 else { return ([], false, false) }

        let locSearch = searchLocationTeams
        let nameSearch = searchTeamsByName
        let globalSearch = searchGlobal

        async let locTask: Result<[TeamSearchResult], Error> = {
            do { return .success(try await locSearch(trimmed)) }
            catch { return .failure(error) }
        }()
        async let nameTask: Result<[TeamSearchResult], Error> = {
            do { return .success(try await nameSearch(trimmed)) }
            catch { return .failure(error) }
        }()
        async let globalTask: Result<SearchResponse, Error> = {
            do { return .success(try await globalSearch(trimmed)) }
            catch { return .failure(error) }
        }()

        let (locRes, nameRes, globalRes) = await (locTask, nameTask, globalTask)

        var anySuccess = false
        var nonCancelFailure = false

        let locResults: [TeamSearchResult]
        switch locRes {
        case .success(let v): locResults = v; anySuccess = true
        case .failure(let e): locResults = []; if !DiscoverViewModel.isCancellation(e) { nonCancelFailure = true }
        }

        let nameResults: [TeamSearchResult]
        switch nameRes {
        case .success(let v): nameResults = v; anySuccess = true
        case .failure(let e): nameResults = []; if !DiscoverViewModel.isCancellation(e) { nonCancelFailure = true }
        }

        let globalResponse: SearchResponse?
        switch globalRes {
        case .success(let v): globalResponse = v; anySuccess = true
        case .failure(let e): globalResponse = nil; if !DiscoverViewModel.isCancellation(e) { nonCancelFailure = true }
        }

        guard anySuccess else {
            return ([], nonCancelFailure, nonCancelFailure)
        }

        var combined: [FirstRunSuggestion212A] = []
        let prioritizedCityTeams = Self.prioritizedCityTeams(locResults, query: trimmed)
        if !prioritizedCityTeams.isEmpty {
            // City lookups lead with the city's teams (`/api/me/teams/by-location`), then name & general matches.
            combined.append(contentsOf: FirstRunSuggestion212A.fromTeamSearchResults(prioritizedCityTeams))
            combined.append(contentsOf: FirstRunSuggestion212A.fromTeamSearchResults(nameResults))
            if let globalResponse {
                combined.append(contentsOf: FirstRunSuggestion212A.fromEventSearchResponse(globalResponse, query: trimmed))
            }
        } else {
            if let globalResponse {
                combined.append(contentsOf: FirstRunSuggestion212A.fromEventSearchResponse(globalResponse, query: trimmed))
            }
            combined.append(contentsOf: FirstRunSuggestion212A.fromTeamSearchResults(nameResults))
        }

        let deduped = FirstRunSuggestion212A.mergeDeduplicating(combined)
        // #14911: a partial refusal/failure with zero surviving matches must never
        // present as "Nothing found"; only an error-free empty response may do so.
        if deduped.isEmpty && nonCancelFailure {
            return ([], true, true)
        }
        return (deduped, false, nonCancelFailure)
    }

    func fetchTypeaheadSuggestions(query rawQuery: String) async -> [FirstRunSuggestion212A] {
        await fetchTypeaheadOutcome(query: rawQuery).suggestions
    }

    func performTypeahead(query: String) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 2 else {
            slowSearchTask?.cancel()
            slowSearchTask = nil
            activeTypeaheadId = nil
            suggestions = []
            isSearching = false
            isSlowSearch = false
            searchCompletedOnce = false
            searchFailed = false
            searchPartiallyFailed = false
            return
        }
        let searchId = UUID()
        activeTypeaheadId = searchId
        slowSearchTask?.cancel()
        isSearching = true
        isSlowSearch = false
        searchCompletedOnce = false
        searchFailed = false
        searchPartiallyFailed = false

        let thresholdNs = slowSearchThresholdNs
        slowSearchTask = Task { [weak self] in
            if thresholdNs > 0 {
                try? await Task.sleep(nanoseconds: thresholdNs)
            }
            guard let self,
                  !Task.isCancelled,
                  self.activeTypeaheadId == searchId,
                  self.isSearching else { return }
            self.isSlowSearch = true
        }

        let outcome = await fetchTypeaheadOutcome(query: trimmed)
        guard activeTypeaheadId == searchId,
              searchQuery.trimmingCharacters(in: .whitespacesAndNewlines) == trimmed else { return }

        slowSearchTask?.cancel()
        slowSearchTask = nil
        suggestions = outcome.suggestions
        isSearching = false
        isSlowSearch = false
        searchFailed = outcome.allFailed
        searchPartiallyFailed = !outcome.allFailed && outcome.anyFailed
        searchCompletedOnce = !outcome.allFailed
    }

    private static func prioritizedCityTeams(_ results: [TeamSearchResult], query: String) -> [TeamSearchResult] {
        guard !results.isEmpty else { return [] }
        let lowerQuery = query.lowercased()
        let wantsOffseasonVariant = lowerQuery.contains("preseason") || lowerQuery.contains("summer")

        func primarySportKey(for team: TeamSearchResult) -> String {
            (team.sportKey ?? team.sports?.first?.sportKey ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .lowercased()
        }

        func isOffseasonVariant(_ key: String) -> Bool {
            key.hasSuffix("_preseason") || key.hasSuffix("_summer_league")
        }

        let regularOnly = results.filter { !isOffseasonVariant(primarySportKey(for: $0)) }
        let base = (!wantsOffseasonVariant && !regularOnly.isEmpty) ? regularOnly : results

        func rank(for key: String) -> Int {
            switch key {
            case "americanfootball_nfl": return 0
            case "basketball_nba": return 1
            case "baseball_mlb": return 2
            case "icehockey_nhl": return 3
            case "soccer_usa_mls", "soccer_epl", "soccer_uefa_champs_league",
                 "soccer_spain_la_liga", "soccer_germany_bundesliga",
                 "soccer_italy_serie_a", "soccer_france_ligue_one",
                 "soccer_fifa_world_cup", "basketball_wnba":
                return 4
            case "americanfootball_ncaaf", "americanfootball_ncaaf_fcs": return 5
            case "basketball_ncaab", "basketball_wncaab": return 6
            default:
                return isOffseasonVariant(key) ? 99 : 7
            }
        }

        return base.enumerated().sorted { lhs, rhs in
            let lRank = rank(for: primarySportKey(for: lhs.element))
            let rRank = rank(for: primarySportKey(for: rhs.element))
            if lRank != rRank { return lRank < rRank }
            return lhs.offset < rhs.offset
        }.map(\.element)
    }

    /// Runs `359: A` plain-sentence parsing bounded by `sentenceTimeoutNs` (5s).
    /// On timeout or error, preserves `searchQuery`, displays a plain error note, and falls back
    /// cleanly to ordinary search without ever printing "nothing matched".
    func performSentenceParse(
        query: String,
        followManager: FollowManager295A? = nil
    ) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let parser = sentenceParser,
              FirstRunSentenceMode359A.looksLikePlainSentence(trimmed) else {
            sentenceState = .idle
            await performTypeahead(query: trimmed)
            return
        }

        sentenceState = .waiting
        isSearching = false
        searchCompletedOnce = false
        suggestions = []

        do {
            let response = try await raceWithTimeout(nanoseconds: sentenceTimeoutNs) {
                try await parser(trimmed)
            }
            guard searchQuery.trimmingCharacters(in: .whitespacesAndNewlines) == trimmed else { return }

            guard !response.chips.isEmpty else {
                sentenceState = .couldNotRead(
                    message: "Couldn\u{2019}t match items from that note \u{2014} showing regular search instead."
                )
                await performTypeahead(query: trimmed)
                return
            }

            var selectedIds: Set<String> = []
            for chip in response.chips where chip.preselectedByDefault {
                selectedIds.insert(chip.id)
                applyPickedItem(chip.suggestion, followManager: followManager, pinManager: nil)
            }
            sentenceState = .chips(
                chips: response.chips,
                selectedIds: selectedIds,
                isSampleData: response.isSampleData
            )
        } catch {
            guard searchQuery.trimmingCharacters(in: .whitespacesAndNewlines) == trimmed else { return }
            sentenceState = .couldNotRead(
                message: "Couldn\u{2019}t read that sentence right now \u{2014} showing regular search instead."
            )
            await performTypeahead(query: trimmed)
        }
    }

    private func raceWithTimeout<T: Sendable>(
        nanoseconds: UInt64,
        operation: @escaping @Sendable () async throws -> T
    ) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask {
                try await operation()
            }
            group.addTask {
                try await Task.sleep(nanoseconds: nanoseconds)
                throw CancellationError()
            }
            guard let first = try await group.next() else {
                throw CancellationError()
            }
            group.cancelAll()
            return first
        }
    }

    func toggleSentenceChip(
        _ chip: FirstRunSentenceChip359A,
        followManager: FollowManager295A,
        pinManager: PinManager? = nil
    ) {
        guard case .chips(let chips, var selectedIds, let isSampleData) = sentenceState else { return }
        didStartInteraction = true
        if selectedIds.contains(chip.id) {
            selectedIds.remove(chip.id)
            removePickedItem(chip.suggestion, followManager: followManager)
        } else {
            selectedIds.insert(chip.id)
            applyPickedItem(chip.suggestion, followManager: followManager, pinManager: pinManager)
        }
        sentenceState = .chips(chips: chips, selectedIds: selectedIds, isSampleData: isSampleData)
    }

    private var seededSuggestionIds: Set<String> = []

    func syncFollowedSubjects(_ subjects: [FollowedSubject295A]) {
        for subject in subjects {
            let candidate = FirstRunSuggestion212A.fromFollowedSubject(subject)
            if !pickedItems.contains(where: { suggestionMatches($0, candidate) }) {
                pickedItems.append(candidate)
                seededSuggestionIds.insert(candidate.id)
            }
        }
    }

    private func suggestionMatches(_ lhs: FirstRunSuggestion212A, _ rhs: FirstRunSuggestion212A) -> Bool {
        if lhs.id == rhs.id { return true }
        if let s1 = lhs.followedSubject, let s2 = rhs.followedSubject {
            return s1.matches(s2)
        }
        return false
    }

    func isPicked(_ item: FirstRunSuggestion212A) -> Bool {
        pickedItems.contains { suggestionMatches($0, item) }
    }

    /// Immediate single-tap pick/unpick preserving `searchQuery` AND `suggestions`.
    func toggleSuggestion(
        _ item: FirstRunSuggestion212A,
        followManager: FollowManager295A,
        pinManager: PinManager? = nil
    ) {
        didStartInteraction = true
        if pickedItems.contains(where: { suggestionMatches($0, item) }) {
            removePickedItem(item, followManager: followManager)
        } else {
            applyPickedItem(item, followManager: followManager, pinManager: pinManager)
        }
    }

    private func applyPickedItem(
        _ item: FirstRunSuggestion212A,
        followManager: FollowManager295A?,
        pinManager: PinManager?
    ) {
        seededSuggestionIds.remove(item.id)
        if !pickedItems.contains(where: { suggestionMatches($0, item) }) {
            pickedItems.append(item)
        }
        if let cat = item.affinityCategory, !cat.isEmpty {
            categoryInterests[cat] = 1.0
        }
        if let mid = item.marketId {
            pickedMarketIds.insert(mid)
            if let pinManager, !pinManager.isPinned(type: "future", id: mid) {
                _ = pinManager.togglePin(type: "future", id: mid)
            }
        }
        for kw in item.matchKeywords where !kw.isEmpty && !boostedTerms.contains(kw) {
            boostedTerms.append(kw)
        }
        if let subject = item.followedSubject, let followManager, !followManager.isFollowing(subject) {
            _ = followManager.toggle(subject)
        }
    }

    private func removePickedItem(
        _ item: FirstRunSuggestion212A,
        followManager: FollowManager295A
    ) {
        let removedIds = pickedItems
            .filter { suggestionMatches($0, item) }
            .map(\.id)
        pickedItems.removeAll { suggestionMatches($0, item) }
        seededSuggestionIds.subtract(removedIds)
        seededSuggestionIds.remove(item.id)
        if let mid = item.marketId {
            pickedMarketIds.remove(mid)
        }
        if let subject = item.followedSubject, followManager.isFollowing(subject) {
            _ = followManager.toggle(subject)
        }
    }

    #if DEBUG
    func setSentenceStateForPreview(_ state: FirstRunSentenceState359A) {
        sentenceState = state
    }
    #endif

    // MARK: - Complete & Persist

    func finish(
        followManager: FollowManager295A,
        pinManager: PinManager? = nil,
        authManager: AuthManager,
        onDismiss: () -> Void
    ) {
        let wasAlreadyOnboarded = defaults.bool(forKey: FirstRunStorageKeys212A.onboardedKey)
        defaults.set(true, forKey: FirstRunStorageKeys212A.onboardedKey)

        var mergedInterests = (defaults.dictionary(forKey: FirstRunStorageKeys212A.localInterestsKey) as? [String: Double]) ?? [:]
        // Picking a category in the checklist can raise a low stored level, while
        // untouched or higher stored levels stay put (#13779 / Fable ask #2).
        for (cat, weight) in categoryInterests {
            if let existing = mergedInterests[cat] {
                if weight > existing {
                    mergedInterests[cat] = weight
                }
            } else {
                mergedInterests[cat] = weight
            }
        }
        if !mergedInterests.isEmpty {
            defaults.set(mergedInterests, forKey: FirstRunStorageKeys212A.localInterestsKey)
        }

        let existingPrefs = FirstRunPreferences212A.load(defaults: defaults)
        var mergedCategories = Set(existingPrefs.boostedCategories)
        var mergedTerms = Set(existingPrefs.boostedTerms)
        var mergedMarketIds = Set(existingPrefs.boostedMarketIds)
        for (cat, weight) in categoryInterests where weight > 0.5 {
            mergedCategories.insert(cat)
        }
        mergedTerms.formUnion(boostedTerms)
        mergedMarketIds.formUnion(pickedMarketIds)

        let addedNewBoost = mergedCategories != Set(existingPrefs.boostedCategories)
            || mergedTerms != Set(existingPrefs.boostedTerms)
            || mergedMarketIds != Set(existingPrefs.boostedMarketIds)
        let savedAtEpoch: TimeInterval?
        if mergedCategories.isEmpty && mergedTerms.isEmpty && mergedMarketIds.isEmpty {
            savedAtEpoch = existingPrefs.savedAtEpoch
        } else if let priorEpoch = existingPrefs.savedAtEpoch, !addedNewBoost {
            savedAtEpoch = priorEpoch
        } else {
            savedAtEpoch = Date().timeIntervalSince1970
        }

        let prefs = FirstRunPreferences212A(
            boostedCategories: Array(mergedCategories).sorted(),
            boostedTerms: Array(mergedTerms).sorted(),
            boostedMarketIds: Array(mergedMarketIds).sorted(),
            savedAtEpoch: savedAtEpoch
        )
        prefs.save(defaults: defaults)

        let newPicks = pickedItems.filter { !seededSuggestionIds.contains($0.id) }
        let teamRefs = newPicks.compactMap(\.teamId).map { TeamRef(teamId: $0) }
        for item in pickedItems {
            if let subject = item.followedSubject, !seededSuggestionIds.contains(item.id), !followManager.isFollowing(subject) {
                _ = followManager.toggle(subject)
            }
            if let mid = item.marketId, let pinManager, !pinManager.isPinned(type: "future", id: mid) {
                _ = pinManager.togglePin(type: "future", id: mid)
            }
        }

        if authManager.isAuthenticated && (!teamRefs.isEmpty || !categoryInterests.isEmpty) {
            isFinishing = true
            let submission = OnboardingSubmission(
                homeLocation: nil,
                localTeams: [],
                followTeams: teamRefs,
                almaMaterTeams: [],
                rivalTeams: [],
                sportAffinities: categoryInterests,
                rawInputs: ["212a_picks": newPicks.map(\.chipDisplayText)]
            )
            let submit = submitOnboarding
            Task { [weak authManager] in
                _ = try? await submit(submission)
                await authManager?.refreshProfile()
            }
            isFinishing = false
        }
        if defaults === UserDefaults.standard {
            if !categoryInterests.isEmpty {
                var merged = SportsInterestsCache14338.shared.loadTileAffinities()
                for (key, value) in categoryInterests {
                    merged[key] = value
                }
                SportsInterestsCache14338.shared.saveTileAffinities(merged)
            }
            AnonymousLifecycleCounts424A.shared.recordFirstRunFinished(wasAlreadyOnboarded: wasAlreadyOnboarded)
        }
        onDismiss()
    }
}
