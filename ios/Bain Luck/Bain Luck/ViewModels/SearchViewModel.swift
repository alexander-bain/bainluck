import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "search")

/// Synchronous last-known trending queries for cold Search opens (`#14341`).
/// Only consulted when production services are active so injected test
/// transports stay isolated and deterministic.
enum SearchTrendingCache14341 {
    private static let defaultsKey = "bainluck_search_trending_cache_v1"

    static func load(defaults: UserDefaults = .standard) -> [TrendingQuery] {
        guard let data = defaults.data(forKey: defaultsKey),
              let decoded = try? JSONDecoder().decode([TrendingQuery].self, from: data) else {
            return []
        }
        return decoded
    }

    static func save(_ queries: [TrendingQuery], defaults: UserDefaults = .standard) {
        guard let encoded = try? JSONEncoder().encode(queries) else { return }
        defaults.set(encoded, forKey: defaultsKey)
    }
}

final class SearchViewModel: ObservableObject {
    @Published var query = ""
    @Published var suggestions: [TypeaheadSuggestion] = []
    @Published private(set) var completions: [SearchCompletion840D] = []
    @Published var didYouMean: String?
    @Published var results: SearchResponse?
    @Published var selectedResultType: SearchTypeChoices840D.Kind?
    @Published private(set) var loading = false
    @Published private(set) var error: String?
    @Published var selectedSport = ""
    /// The sport filter row, built from the server's own facet for the current
    /// query rather than from a hand-written family list.
    ///
    /// `GET /api/events/search?sport=` is an EXACT `Sport.key` match
    /// (`routes/events.py`, `Sport.key == sport`), and the old client list sent
    /// family tokens — `basketball`, `golf`, `tennis` — that are not keys. Every
    /// pill therefore returned zero results: measured 2026-09-03, `?q=lakers`
    /// gives 5 NBA hits and `?q=lakers&sport=basketball` gives 0. Alex reported
    /// the symptom he could see ("tennis isn't a pill to select"); the row was
    /// dead for all seven sports it did list.
    ///
    /// Held from the last UNFILTERED search on purpose: the server narrows the
    /// facet to the selected key once a filter is applied, so recomputing from
    /// every response would collapse the row to one pill on first tap and strand
    /// the reader there with no way back.
    @Published private(set) var sportFacets: [SportFacet] = []
    @Published var recentSearches: [String] = []
    @Published private(set) var trendingSearches: [TrendingQuery] = []

    private var debounceTask: Task<Void, Never>?
    // Full-search stale-response guard (L2-198). Every search() bumps the
    // generation; a response whose generation is no longer current is dropped so
    // an older/slower query can't overwrite a newer one, a cleared field, or a
    // surface the user has left. Mirrors FuturesListViewModel.loadGeneration.
    private var searchGeneration = 0
    private var completionsGeneration = 0

    // Injectable full-search, trending, typeahead & completions transports so stale/layout races are
    // deterministically testable (defaults preserve production behavior).
    typealias SearchFetching = (_ query: String, _ sport: String?) async throws -> SearchResponse
    typealias TrendingFetching = () async throws -> TrendingSearchesResponse
    typealias TypeaheadFetching = (_ query: String) async throws -> TypeaheadResponse
    typealias CompletionsFetching = (_ query: String) async throws -> SearchCompletionsResponse840D
    private let searchFetch: SearchFetching
    private let trendingFetch: TrendingFetching
    private let typeaheadFetch: TypeaheadFetching
    private let completionsFetch: CompletionsFetching
    private let debounceNanoseconds: UInt64
    private let checklistStore: FirstRunChecklistStore364A?

    init(
        searchFetch: @escaping SearchFetching = { query, sport in
            let forceFresh = NumberSearchShortcuts15578.isNumberSearchQuery(query)
            return try await APIClient.shared.fetchSearch(
                query: query,
                sport: sport,
                requiresNetwork: forceFresh
            )
        },
        trendingFetch: @escaping TrendingFetching = {
            try await APIClient.shared.fetchTrendingSearches()
        },
        typeaheadFetch: @escaping TypeaheadFetching = { query in
            try await APIClient.shared.fetchTypeahead(query: query)
        },
        completionsFetch: @escaping CompletionsFetching = { query in
            try await APIClient.shared.fetchSearchCompletions(query: query)
        },
        debounceNanoseconds: UInt64 = 200_000_000,
        checklistStore: FirstRunChecklistStore364A? = nil
    ) {
        self.searchFetch = searchFetch
        self.trendingFetch = trendingFetch
        self.typeaheadFetch = typeaheadFetch
        self.completionsFetch = completionsFetch
        self.debounceNanoseconds = debounceNanoseconds
        self.checklistStore = checklistStore
        recentSearches = RecentSearches.load()
    }

    var filteredCompletions: [SearchCompletion840D] {
        SearchCompletionsLogic840D.filterCatalogCompletions(completions, against: suggestions)
    }

    @MainActor
    @discardableResult
    func loadTrending() async -> Bool {
        do {
            let response = try await trendingFetch()
            trendingSearches = response.trending
            return true
        } catch {
            return false
        }
    }

    @MainActor
    func onQueryChange() {
        debounceTask?.cancel()
        completionsGeneration &+= 1
        completions = []
        suggestions = []
        didYouMean = nil

        let trimmed = query.trimmingCharacters(in: .whitespaces)
        if trimmed.count < 2 {
            results = nil
            selectedResultType = nil
            return
        }

        let generation = completionsGeneration
        let delay = debounceNanoseconds
        debounceTask = Task {
            if delay > 0 {
                try? await Task.sleep(nanoseconds: delay) // 200ms
            }
            guard !Task.isCancelled else { return }
            async let completionsTask: Void = fetchCompletions(trimmed, generation: generation)
            await fetchTypeahead(trimmed, generation: generation)
            await completionsTask
        }
    }

    @MainActor
    func search() async {
        debounceTask?.cancel()
        let trimmed = query.trimmingCharacters(in: .whitespaces)
        guard trimmed.count >= 2 else { return }

        (checklistStore ?? FirstRunChecklistStore364A.shared).markCompleted(.lookUp)

        searchGeneration &+= 1
        completionsGeneration &+= 1
        selectedResultType = nil
        let generation = searchGeneration
        let sport = selectedSport.isEmpty ? nil : selectedSport

        loading = true
        do {
            // In a task of its own: a pull's task ends when the page redraws under it (#16703).
            let response = try await Task { try await searchFetch(trimmed, sport) }.value
            // Stale-response guard (L2-198): only the latest search generation may
            // publish. A slower older query, a cleared field, or a surface the
            // user has navigated away from (all bump/invalidate the generation)
            // can never overwrite the newest results.
            guard generation == searchGeneration else { return }
            results = response
            if sport == nil { sportFacets = Self.rankedFacets(response.sports) }
            suggestions = []
            completions = []
            error = nil
            loading = false
            let totalResults = response.results.count + response.futures.count
            AnalyticsService.trackSearch(query: trimmed, resultsCount: totalResults)

            // Save to recent searches
            RecentSearches.save(trimmed)
            recentSearches = RecentSearches.load()
        } catch {
            // A superseded search must not publish its error/spinner either.
            guard generation == searchGeneration else { return }
            self.error = error.localizedDescription
            loading = false
            logger.error("Search failed: \(error)")
        }
    }

    /// Invalidate any in-flight typeahead and full search — for a cleared field
    /// or when the search surface disappears — so a late response cannot publish
    /// onto a stale/absent surface (L2-198).
    @MainActor
    func cancelInFlightWork() {
        debounceTask?.cancel()
        searchGeneration &+= 1
        completionsGeneration &+= 1
        loading = false
    }

    /// Biggest bucket first, ties broken by name so the row is stable across two
    /// identical searches. Zero-count facets are dropped — a pill that can only
    /// ever return nothing is the defect this row is replacing.
    static func rankedFacets(_ facets: [SportFacet]?) -> [SportFacet] {
        (facets ?? [])
            .filter { $0.count > 0 }
            .sorted { $0.count == $1.count ? $0.name < $1.name : $0.count > $1.count }
    }

    /// Reset every piece of search state at once — the field, the results, the
    /// filter and the facet row it was built from. The clear button used to reset
    /// four of these inline and would have left a stale facet row standing over
    /// an empty screen.
    @MainActor
    func clear() {
        cancelInFlightWork()
        query = ""
        suggestions = []
        completions = []
        results = nil
        selectedResultType = nil
        selectedSport = ""
        sportFacets = []
        didYouMean = nil
    }

    @MainActor
    func onSportFilterChange() {
        selectedResultType = nil
        // Re-search with new sport filter if we have results
        if results != nil {
            Task { await search() }
        }
    }

    func removeRecentSearch(_ query: String) {
        RecentSearches.remove(query)
        recentSearches = RecentSearches.load()
    }

    func clearRecentSearches() {
        RecentSearches.clear()
        recentSearches = []
    }

    @MainActor
    func setTrendingSearchesForTesting(_ items: [TrendingQuery]) {
        trendingSearches = items
    }

    @MainActor
    func setRecentSearchesForTesting(_ items: [String]) {
        recentSearches = items
    }

    @MainActor
    func setTypeaheadAndCompletionsForTesting(
        query: String,
        suggestions: [TypeaheadSuggestion],
        completions: [SearchCompletion840D]
    ) {
        self.query = query
        self.suggestions = suggestions
        self.completions = completions
    }

    @MainActor
    private func fetchTypeahead(_ q: String, generation: Int) async {
        do {
            let response = try await typeaheadFetch(q)
            guard !Task.isCancelled, generation == completionsGeneration else { return }
            suggestions = response.suggestions
            didYouMean = response.didYouMean
        } catch {
            guard !Task.isCancelled, generation == completionsGeneration else { return }
            suggestions = []
            didYouMean = nil
            logger.error("Typeahead failed: \(error)")
        }
    }

    @MainActor
    private func fetchCompletions(_ q: String, generation: Int) async {
        do {
            let response = try await completionsFetch(q)
            guard !Task.isCancelled, generation == completionsGeneration else { return }
            completions = response.completions
        } catch {
            guard !Task.isCancelled, generation == completionsGeneration else { return }
            completions = []
            logger.error("Search completions failed: \(error)")
        }
    }
}
