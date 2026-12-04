import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "sportCategory")

@MainActor
final class SportCategoryViewModel: ObservableObject {
    @Published private(set) var items: [FeedItem] = []
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published private(set) var loadingMore = false
    @Published private(set) var loadMoreFailed = false
    @Published private(set) var hasMore = true
    @Published private(set) var leagueMarkets: LeagueMarketsResponse?
    @Published private(set) var leagueMarketsFailed = false
    @Published private(set) var retryingLeagueMarkets = false

    let categoryKey: String
    private let pageSize = 50
    private let clock: () -> Date
    private let feedFetch: @Sendable (_ sport: String?, _ category: String?, _ limit: Int, _ offset: Int, _ mode: String?) async throws -> FeedResponse
    private let leagueMarketsFetch: @Sendable (_ sportKey: String) async throws -> LeagueMarketsResponse

    /// 498: A — all five non-sports categories use the shared `SportCategoryView`
    /// template backed by `/api/feed?category=<slug>`.
    nonisolated static let nonSportsCategoryKeys: Set<String> = [
        "entertainment", "tech", "economics", "weather", "politics"
    ]

    nonisolated static func usesCategoryFeed(for categoryKey: String) -> Bool {
        nonSportsCategoryKeys.contains(categoryKey.lowercased())
    }

    nonisolated static func feedMode(for categoryKey: String) -> String? {
        usesCategoryFeed(for: categoryKey) ? nil : "sports"
    }

    nonisolated static func loadsLeagueMarkets(for categoryKey: String) -> Bool {
        !usesCategoryFeed(for: categoryKey)
    }

    init(
        categoryKey: String,
        clock: @escaping () -> Date = Date.init,
        feedFetch: (@Sendable (_ sport: String?, _ category: String?, _ limit: Int, _ offset: Int, _ mode: String?) async throws -> FeedResponse)? = nil,
        leagueMarketsFetch: (@Sendable (_ sportKey: String) async throws -> LeagueMarketsResponse)? = nil
    ) {
        self.categoryKey = categoryKey
        self.clock = clock
        self.feedFetch = feedFetch ?? { sport, category, limit, offset, mode in
            try await APIClient.shared.fetchFeed(
                sport: sport,
                category: category,
                limit: limit,
                offset: offset,
                mode: mode
            )
        }
        self.leagueMarketsFetch = leagueMarketsFetch ?? { sportKey in
            try await APIClient.shared.fetchLeagueMarkets(sportKey: sportKey)
        }
    }

    func load() async {
        let isInitial = items.isEmpty && leagueMarkets == nil
        if isInitial { loading = true }
        loadMoreFailed = false

        let useCategory = Self.usesCategoryFeed(for: categoryKey)
        let mode = Self.feedMode(for: categoryKey)
        let shouldLoadMarkets = Self.loadsLeagueMarkets(for: categoryKey)
        let key = categoryKey
        let limit = pageSize
        let fetchFeedFn = feedFetch
        let fetchMarketsFn = leagueMarketsFetch

        // #14341: run category feed and league markets concurrently and keep `loading = true`
        // until both settle, then commit atomically so late sections never shove the list down
        // or trigger a premature `loadMore(offset: 0)`.
        async let marketsTask: Result<LeagueMarketsResponse?, Error> = {
            guard shouldLoadMarkets else { return .success(nil) }
            return await Self.fetchLeagueMarketsOutcome(for: key, fetchFn: fetchMarketsFn)
        }()

        async let feedTask: Result<FeedResponse, Error> = {
            do {
                let feed = try await fetchFeedFn(
                    useCategory ? nil : key,
                    useCategory ? key : nil,
                    limit,
                    0,
                    mode
                )
                return .success(feed)
            } catch {
                return .failure(error)
            }
        }()

        let (marketsResult, feedResult) = await (marketsTask, feedTask)

        var marketsErrored = false
        switch marketsResult {
        case .success(let resolvedMarkets):
            if let resolvedMarkets {
                leagueMarkets = resolvedMarkets
                logger.info("League markets for \(self.categoryKey): \(resolvedMarkets.totalMarkets) total, \(resolvedMarkets.allGames.count) games")
            }
            leagueMarketsFailed = false
        case .failure(let marketsErr):
            marketsErrored = true
            if leagueMarkets == nil {
                leagueMarketsFailed = true
            }
            logger.error("League markets for \(self.categoryKey) failed: \(marketsErr)")
        }

        switch feedResult {
        case .success(let feed):
            items = feed.items
            hasMore = feed.hasMore
            error = nil
            logger.info("Category \(self.categoryKey) loaded: \(self.items.count) items")
        case .failure(let err):
            if items.isEmpty {
                hasMore = false
            }
            if isInitial && (drawsNoRows || (marketsErrored && items.isEmpty && leagueMarkets == nil)) {
                self.error = err.localizedDescription
            }
            logger.error("Category feed error: \(err)")
        }

        loading = false
    }

    private nonisolated static func fetchLeagueMarketsOutcome(
        for key: String,
        fetchFn: @Sendable (_ sportKey: String) async throws -> LeagueMarketsResponse
    ) async -> Result<LeagueMarketsResponse?, Error> {
        if key == "tennis" {
            @Sendable func fetchTour(_ tourKey: String) async -> Result<LeagueMarketsResponse, Error> {
                do {
                    return .success(try await fetchFn(tourKey))
                } catch {
                    return .failure(error)
                }
            }
            async let atpResult = fetchTour("tennis_atp")
            async let wtaResult = fetchTour("tennis_wta")
            let (atp, wta) = await (atpResult, wtaResult)
            var parts: [LeagueMarketsResponse] = []
            var firstFailure: Error?
            for res in [atp, wta] {
                switch res {
                case .success(let resp):
                    parts.append(resp)
                case .failure(let err):
                    if !DiscoverViewModel.isCancellation(err), firstFailure == nil {
                        firstFailure = err
                    }
                }
            }
            if !parts.isEmpty {
                return .success(Self.mergeTourLeagueResponses(parts, sportKey: "tennis"))
            }
            if let firstFailure {
                return .failure(firstFailure)
            }
            return .success(nil)
        }
        do {
            return .success(try await fetchFn(key))
        } catch {
            if DiscoverViewModel.isCancellation(error) {
                return .success(nil)
            }
            return .failure(error)
        }
    }

    func retryLeagueMarkets() async {
        guard !retryingLeagueMarkets, Self.loadsLeagueMarkets(for: categoryKey) else { return }
        retryingLeagueMarkets = true
        defer { retryingLeagueMarkets = false }
        let outcome = await Self.fetchLeagueMarketsOutcome(for: categoryKey, fetchFn: leagueMarketsFetch)
        switch outcome {
        case .success(let resolved):
            if let resolved {
                leagueMarkets = resolved
            }
            leagueMarketsFailed = false
        case .failure:
            if leagueMarkets == nil {
                leagueMarketsFailed = true
            }
        }
    }

    /// Seed `items` without a network call, so the section partition (#1471)
    /// can be tested on a captured production payload. Test-only by
    /// convention — `items` stays `private(set)` for every other caller.
    func setItemsForTesting(_ newItems: [FeedItem], leagueMarkets: LeagueMarketsResponse? = nil, hasMore: Bool = false) {
        items = newItems
        self.leagueMarkets = leagueMarkets
        self.leagueMarketsFailed = false
        self.hasMore = hasMore
        loadMoreFailed = false
        loading = false
    }

    func loadMore() async {
        guard !loadingMore, hasMore else { return }
        loadingMore = true
        loadMoreFailed = false
        let useCategory = Self.usesCategoryFeed(for: categoryKey)
        do {
            let feed = try await feedFetch(
                useCategory ? nil : categoryKey,
                useCategory ? categoryKey : nil,
                pageSize,
                items.count,
                Self.feedMode(for: categoryKey)
            )
            items.append(contentsOf: feed.items)
            hasMore = feed.hasMore
            logger.info("Category \(self.categoryKey) loaded more: +\(feed.items.count), total \(self.items.count)")
        } catch {
            // #14653: never mark a sport's list complete on a failed next-page read.
            // Keep `hasMore` true and surface the footer retry row instead.
            loadMoreFailed = !DiscoverViewModel.isCancellation(error)
            logger.error("Category load more error: \(error)")
        }
        loadingMore = false
    }

    /// live/048 + CERT-786 — the three buckets read ONE ladder
    /// (`EventState.section`). Written as three independent comparisons they
    /// were never a partition: `suspended` matched none of them, so the match
    /// did not land in the wrong section, it landed in no section and left the
    /// screen. The one place that shows is a bug report saying "my match is
    /// gone", which is a harder thing to notice than a wrong badge.
    var liveNow: [FeedItem] {
        let now = clock()
        return items.filter { EventState.section(of: $0.event, now: now) == .live }
    }

    /// True when the live bucket is holding a match nobody is watching, so the
    /// section header can say so instead of claiming "Live Now" over it.
    var liveNowHasSuspended: Bool {
        liveNow.contains { EventState.isSuspended($0.event?.status) }
    }

    var justHappened: [FeedItem] {
        let now = clock()
        return items.filter { EventState.section(of: $0.event, now: now) == .finished }
    }

    var upcoming: [FeedItem] {
        let now = clock()
        return items.filter {
            guard $0.type == "event" else { return false }
            return EventState.section(of: $0.event, now: now) == .upcoming
                && SportsUpcomingCutoff13001.admitsUpcoming($0.event, now: now)
        }
    }

    var topMarkets: [FeedItem] {
        items.filter { $0.type == "futures" }
    }

    /// Is this item drawn by one of the four sections above? (#1471)
    ///
    /// The four are `liveNow` / `justHappened` / `upcoming`, all keyed on
    /// `event`, and `topMarkets`, keyed on `futures`. Nothing else has ever had
    /// a home here, and the feed has served `concept` and `tournament` items on
    /// this endpoint for months.
    private static func isPlacedByGameOrMarketSection(_ item: FeedItem) -> Bool {
        item.event != nil || item.type == "futures"
    }

    /// Everything the four sections above cannot place — event concepts (a UFC
    /// fight night, a Grand Prix) and tournaments (#1471).
    ///
    /// These fell through every section into an empty `List`, which draws as
    /// WHITE. That is Alex's 2026-09-15 report: "Tapping into a UFC card brought
    /// up a blank white screen, with no loading indicator of any kind… Tapping
    /// the golf card did the same thing." Measured the same day on the iPhone 17
    /// simulator: `sport=ufc` served 25 items and the page drew 0 rows, because
    /// the server's seen-filter had suppressed all 16 futures (it suppresses
    /// only `event` and `futures`, never `concept` or `tournament`) and the 9
    /// concepts it left behind had nowhere to go.
    ///
    /// Defined as the COMPLEMENT of what the sections place, not as an
    /// allowlist of the two types known today: the next type the backend adds
    /// must land here rather than re-open the white page.
    var otherEvents: [FeedItem] {
        items.filter { !Self.isPlacedByGameOrMarketSection($0) }
    }

    /// Would the list draw a single row? (#1471)
    ///
    /// The view picks its empty terminal on `items.isEmpty`, which asks whether
    /// the PAYLOAD was empty — a different question from whether the page has
    /// anything to show, and the gap between them is the blank screen. A page
    /// that can draw nothing must say so.
    private var feedEventIDs: Set<Int> {
        Set(items.compactMap { $0.event?.id })
    }

    var leagueLiveGames: [FeedEventData] {
        let seen = feedEventIDs
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter {
            !seen.contains($0.id) && EventState.section(of: $0, now: now) == .live
        }
    }

    var leagueLiveHasSuspended: Bool {
        liveNowHasSuspended || leagueLiveGames.contains { EventState.isSuspended($0.status) }
    }

    var leagueUpcomingGames: [FeedEventData] {
        let seen = feedEventIDs
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter {
            !seen.contains($0.id) && SportsUpcomingCutoff13001.admitsUpcoming($0, now: now)
        }
    }

    var leagueRecentGames: [FeedEventData] {
        let seen = feedEventIDs
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter {
            !seen.contains($0.id) && EventState.section(of: $0, now: now) == .finished
        }
    }

    var drawsNoRows: Bool {
        liveNow.isEmpty && justHappened.isEmpty && upcoming.isEmpty
            && leagueLiveGames.isEmpty && leagueUpcomingGames.isEmpty && leagueRecentGames.isEmpty
            && topMarkets.isEmpty && otherEvents.isEmpty
            && (leagueMarkets?.sections.values.allSatisfy(\.isEmpty) ?? true)
            && !leagueMarketsFailed
    }

    nonisolated static func mergeTourLeagueResponses(_ responses: [LeagueMarketsResponse], sportKey: String = "tennis") -> LeagueMarketsResponse {
        var mergedSections: [String: [LeagueMarketItem]] = [:]
        var seenMarketIDs = Set<Int>()
        for r in responses {
            for (k, rows) in r.sections {
                for row in rows where seenMarketIDs.insert(row.id).inserted {
                    mergedSections[k, default: []].append(row)
                }
            }
        }
        var seenUpcoming = Set<Int>()
        let upcoming = responses
            .flatMap(\.upcomingGames)
            .filter { seenUpcoming.insert($0.id).inserted }
            .sorted { ($0.commenceTime ?? "") < ($1.commenceTime ?? "") }

        var seenRecent = Set<Int>()
        let recent = responses
            .flatMap(\.recentResults)
            .filter { !seenUpcoming.contains($0.id) && seenRecent.insert($0.id).inserted }
            .sorted { ($0.commenceTime ?? "") > ($1.commenceTime ?? "") }

        let total = mergedSections.values.reduce(0) { $0 + $1.count }
        let dropped = responses.reduce(0) { $0 + $1.droppedMarkets }
        return LeagueMarketsResponse(
            sportKey: sportKey,
            sections: mergedSections,
            totalMarkets: total,
            droppedMarkets: dropped,
            upcomingGames: upcoming,
            recentResults: recent
        )
    }
}
