import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "futuresList")

/// Sort options for the futures browse list.
enum FuturesBrowseSortOption: String, CaseIterable, Identifiable {
    case soonest = "soonest"
    case trending = "trending"
    case newest = "newest"

    var id: String { rawValue }

    var label: String {
        switch self {
        case .soonest: return "Soonest"
        case .trending: return "Trending"
        case .newest: return "Newest"
        }
    }

    var icon: String {
        switch self {
        case .soonest: return "clock"
        case .trending: return "flame"
        case .newest: return "sparkles"
        }
    }
}

final class FuturesListViewModel: ObservableObject {
    @Published private(set) var markets: [FacetedFuturesMarket] = []
    @Published private(set) var facets: [String: [FacetTag]] = [:]
    @Published private(set) var movers: [FuturesMover] = []
    @Published private(set) var loading = true
    @Published private(set) var loadingMore = false
    @Published private(set) var moversLoading = false
    @Published private(set) var error: String?
    @Published private(set) var loadMoreError: String?
    @Published var selectedCategory = ""
    @Published var searchText = ""
    @Published var sortOption: FuturesBrowseSortOption = .soonest
    @Published private(set) var page = 1
    @Published private(set) var hasMore = true

    typealias MarketsFetcher = @Sendable (_ tags: [String], _ page: Int, _ search: String?, _ sort: String?) async throws -> FacetedFuturesResponse
    typealias MoversFetcher = @Sendable (_ hours: Int, _ limit: Int) async throws -> FuturesMoversResponse

    private var totalCount = 0
    private var loadGeneration = 0
    private var searchDebounce: AnyCancellable?
    private let fetchMarkets: MarketsFetcher
    private let fetchMoversOverride: MoversFetcher?

    init(
        fetchMarkets: @escaping MarketsFetcher = { tags, page, search, sort in
            try await APIClient.shared.fetchFacetedFutures(tags: tags, page: page, search: search, sort: sort)
        },
        fetchMovers: MoversFetcher? = nil
    ) {
        self.fetchMarkets = fetchMarkets
        self.fetchMoversOverride = fetchMovers
        // Debounce user search input without firing a redundant load at init (#14341).
        searchDebounce = $searchText
            .dropFirst()
            .removeDuplicates()
            .debounce(for: .milliseconds(350), scheduler: DispatchQueue.main)
            .sink { [weak self] _ in
                guard let self else { return }
                Task { await self.load() }
            }
    }

    private nonisolated static func fetchDefaultMovers() async throws -> FuturesMoversResponse {
        try await APIClient.shared.fetchFuturesMovers(hours: 24, limit: 10)
    }

    /// Loads initial markets and 24h Biggest Movers concurrently before clearing
    /// `loading`, so `Biggest Movers` never inserts above `All markets` after
    /// the list has already painted (`#14341`).
    @MainActor
    func loadInitial() async {
        loadGeneration += 1
        let generation = loadGeneration
        let category = selectedCategory
        let search = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        let sort = sortOption

        loading = markets.isEmpty
        loadingMore = false
        loadMoreError = nil
        page = 1

        let tags = category.isEmpty ? [] : [category]
        let marketsFetcher = fetchMarkets
        let moversOverride = fetchMoversOverride
        let shouldLoadMovers = movers.isEmpty
        if shouldLoadMovers {
            moversLoading = true
        }

        async let marketsTask = marketsFetcher(tags, 1, search.isEmpty ? nil : search, sort.rawValue)
        async let moversTask: [FuturesMover]? = shouldLoadMovers
            ? (try? await (moversOverride != nil
                ? moversOverride!(24, 10)
                : Self.fetchDefaultMovers()).movers)
            : nil

        do {
            let response = try await marketsTask
            let fetchedMovers = await moversTask
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else {
                moversLoading = false
                return
            }
            if let fetchedMovers {
                movers = fetchedMovers
            }
            moversLoading = false
            applyFirstPage(response)
        } catch {
            _ = await moversTask
            moversLoading = false
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else { return }
            self.error = error.localizedDescription
            loading = false
            logger.error("Futures initial load failed: \(error)")
        }
    }

    @MainActor
    func load() async {
        loadGeneration += 1
        let generation = loadGeneration
        let category = selectedCategory
        let search = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        let sort = sortOption

        loading = markets.isEmpty
        loadingMore = false
        loadMoreError = nil
        page = 1
        do {
            let tags = category.isEmpty ? [] : [category]
            let response = try await fetchMarkets(tags, 1, search.isEmpty ? nil : search, sort.rawValue)
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else { return }
            applyFirstPage(response)
        } catch {
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else { return }
            self.error = error.localizedDescription
            loading = false
            logger.error("Futures load failed: \(error)")
        }
    }

    @MainActor
    private func applyFirstPage(_ response: FacetedFuturesResponse) {
        markets = response.markets
        facets = response.facets
        totalCount = response.total
        hasMore = response.markets.count < response.total
        error = nil
        loading = false
    }

    @MainActor
    func loadMore() async {
        guard hasMore, !loading, !loadingMore else { return }
        let generation = loadGeneration
        let category = selectedCategory
        let search = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
        let sort = sortOption
        let nextPage = page + 1
        loadingMore = true
        loadMoreError = nil
        do {
            let tags = category.isEmpty ? [] : [category]
            let response = try await fetchMarkets(tags, nextPage, search.isEmpty ? nil : search, sort.rawValue)
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else {
                loadingMore = false
                return
            }
            markets.append(contentsOf: response.markets)
            page = nextPage
            hasMore = markets.count < response.total
            totalCount = response.total
            loadingMore = false
        } catch {
            guard shouldApplyLoadResult(generation: generation, category: category, search: search) else {
                loadingMore = false
                return
            }
            loadMoreError = error.localizedDescription
            loadingMore = false
            logger.error("Futures load more failed: \(error)")
        }
    }

    @MainActor
    func loadMovers() async {
        guard movers.isEmpty else { return }
        moversLoading = true
        do {
            let response = if let fetchMoversOverride {
                try await fetchMoversOverride(24, 10)
            } else {
                try await Self.fetchDefaultMovers()
            }
            movers = response.movers
            moversLoading = false
        } catch {
            moversLoading = false
            logger.error("Movers load failed: \(error)")
        }
    }

    @MainActor
    func onCategoryChange() {
        Task { await load() }
    }

    @MainActor
    func onSortChange() {
        Task { await load() }
    }

    /// Category facets sorted by count, excluding empty
    var categoryFacets: [FacetTag] {
        (facets["llm_sport_category"] ?? [])
            .filter { !$0.tag.isEmpty }
            .sorted { $0.count > $1.count }
    }

    @MainActor
    private func shouldApplyLoadResult(generation: Int, category: String, search: String) -> Bool {
        generation == loadGeneration
            && category == selectedCategory
            && search == searchText.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
