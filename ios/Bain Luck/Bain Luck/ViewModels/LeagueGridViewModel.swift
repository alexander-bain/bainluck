import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "leagueGrid")

// Grid slug -> full sport key for league markets API
private let leagueGridSlugToSportKey: [String: String] = [
    "nba": "basketball_nba",
    "nfl": "americanfootball_nfl",
    "mlb": "baseball_mlb",
    "nhl": "icehockey_nhl",
    "wnba": "basketball_wnba",
    "ncaa-basketball": "basketball_ncaab",
    "ncaa-women-basketball": "basketball_wncaab",
    "ncaa-football": "americanfootball_ncaaf",
    "epl": "soccer_epl",
    "mls": "soccer_usa_mls",
    "la-liga": "soccer_spain_la_liga",
    "champions-league": "soccer_uefa_champs_league",
    "bundesliga": "soccer_germany_bundesliga",
    "golf": "golf",
]

// Grid slug -> canonical league display name for navigation bar + follow button (#13666 / #13662 item 1).
// Never use the server's championship-grid `name` ("NBA Playoffs 2026-27") as the league page title:
// in-season league pages show games first and that playoff string overflows 390pt.
private let leagueGridSlugDisplayNames: [String: String] = [
    "nba": "NBA",
    "nfl": "NFL",
    "mlb": "MLB",
    "nhl": "NHL",
    "wnba": "WNBA",
    "ncaa-basketball": "NCAAB",
    "ncaa-women-basketball": "WNCAAB",
    "ncaa-football": "NCAAF",
    "epl": "Premier League",
    "mls": "MLS",
    "la-liga": "La Liga",
    "champions-league": "Champions League",
    "bundesliga": "Bundesliga",
    "golf": "Golf",
]

final class LeagueGridViewModel: ObservableObject {
    let slug: String
    @Published private(set) var grid: ChampionshipGridResponse?
    @Published private(set) var leagueMarkets: LeagueMarketsResponse?
    @Published private(set) var loading = true
    @Published private(set) var loadingMarkets = false
    @Published private(set) var error: String?
    @Published var conferenceFilter: String?

    private let isPreloadedForTest: Bool
    private let clock: () -> Date
    private let useSharedCache: Bool
    private let gridFetch: @Sendable (String) async throws -> ChampionshipGridResponse
    private let leagueMarketsFetch: @Sendable (String) async throws -> LeagueMarketsResponse

    init(
        slug: String,
        preloadedGrid: ChampionshipGridResponse? = nil,
        preloadedMarkets: LeagueMarketsResponse? = nil,
        clock: @escaping () -> Date = Date.init,
        useSharedCache: Bool = true,
        gridFetch: (@Sendable (_ slug: String) async throws -> ChampionshipGridResponse)? = nil,
        leagueMarketsFetch: (@Sendable (_ sportKey: String) async throws -> LeagueMarketsResponse)? = nil
    ) {
        self.slug = slug
        self.grid = preloadedGrid
        self.leagueMarkets = preloadedMarkets
        self.clock = clock
        self.useSharedCache = useSharedCache
        self.gridFetch = gridFetch ?? { try await APIClient.shared.fetchChampionshipGrid(slug: $0) }
        self.leagueMarketsFetch = leagueMarketsFetch ?? { try await APIClient.shared.fetchLeagueMarkets(sportKey: $0) }
        self.isPreloadedForTest = (preloadedGrid != nil || preloadedMarkets != nil)
        if isPreloadedForTest {
            self.loading = false
        }
    }

    var displayName: String {
        if let canonical = leagueGridSlugDisplayNames[slug] {
            return canonical
        }
        return slug.replacingOccurrences(of: "-", with: " ").uppercased()
    }

    var liveGames: [FeedEventData] {
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter { EventState.section(of: $0, now: now) == .live }
    }

    var liveHasSuspended: Bool {
        liveGames.contains { EventState.isSuspended($0.status) }
    }

    var upcomingGames: [FeedEventData] {
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter {
            SportsUpcomingCutoff13001.admitsUpcoming($0, now: now)
        }
    }

    var recentGames: [FeedEventData] {
        let now = clock()
        return (leagueMarkets?.allGames ?? []).filter { EventState.section(of: $0, now: now) == .finished }
    }

    var conferences: [String] {
        guard let grid else { return [] }
        if let grouped = grid.groupedTeams {
            return grouped.keys.sorted().filter { $0 != "Other" }
        }
        return []
    }

    var visibleTeams: [GridTeam] {
        guard let grid else { return [] }
        return GridLadderOrder.visibleTeams(in: grid, conferenceFilter: conferenceFilter)
    }

    /// The ranked ladder — the list whose index becomes the rank number on each card.
    func rankedTeams(_ columns: [GridColumn]) -> [GridTeam] {
        guard let grid else { return [] }
        return GridLadderOrder.ranked(
            visibleTeams,
            serverTeams: grid.teams,
            columns: columns
        )
    }

    /// In-memory cache shared across instances
    private static var cache: [String: (grid: ChampionshipGridResponse, date: Date)] = [:]
    private static var marketsCache: [String: (markets: LeagueMarketsResponse, date: Date)] = [:]

    @MainActor
    func load() async {
        guard !isPreloadedForTest else { return }

        let sportKey = leagueGridSlugToSportKey[slug] ?? slug
        let cachedGrid = useSharedCache ? Self.cache[slug] : nil
        let cachedMarkets = useSharedCache ? Self.marketsCache[sportKey] : nil
        if grid == nil, let cachedGrid {
            grid = cachedGrid.grid
        }
        if leagueMarkets == nil, let cachedMarkets {
            leagueMarkets = cachedMarkets.markets
        }

        let gridFresh = cachedGrid.map { Date().timeIntervalSince($0.date) < 60 } ?? false
        let marketsFresh = cachedMarkets.map { Date().timeIntervalSince($0.date) < 60 } ?? false
        if gridFresh && marketsFresh {
            loading = false
            loadingMarkets = false
            return
        }

        if grid == nil && leagueMarkets == nil {
            loading = true
        }
        if !marketsFresh {
            loadingMarkets = (leagueMarkets == nil)
        }

        // #14341: keep `loading = true` until both `grid` and `leagueMarkets`
        // settle, then publish atomically so late games never shove the
        // championship ladder down post-draw or flash a "Loading games…" row.
        let fetchGridFn = gridFetch
        let fetchMarketsFn = leagueMarketsFetch
        let currentSlug = slug

        async let gridOutcome: Result<ChampionshipGridResponse, Error>? = gridFresh
            ? nil
            : await {
                do {
                    return .success(try await fetchGridFn(currentSlug))
                } catch {
                    return .failure(error)
                }
            }()
        async let marketsOutcome: Result<LeagueMarketsResponse, Error>? = marketsFresh
            ? nil
            : await {
                do {
                    return .success(try await fetchMarketsFn(sportKey))
                } catch {
                    return .failure(error)
                }
            }()

        let (resolvedGrid, resolvedMarkets) = await (gridOutcome, marketsOutcome)

        var nextGrid = grid
        var nextGridError: Error?
        switch resolvedGrid {
        case .success(let freshGrid):
            nextGrid = freshGrid
            if useSharedCache {
                Self.cache[slug] = (freshGrid, Date())
            }
        case .failure(let err):
            nextGridError = err
            logger.error("Grid load failed for \(self.slug): \(err)")
        case nil:
            break
        }

        var nextMarkets = leagueMarkets
        switch resolvedMarkets {
        case .success(let freshMarkets):
            nextMarkets = freshMarkets
            if useSharedCache {
                Self.marketsCache[sportKey] = (freshMarkets, Date())
            }
            logger.info("League markets for \(self.slug): \(freshMarkets.totalMarkets) total, \(freshMarkets.allGames.count) games")
        case .failure(let err):
            logger.debug("League markets not available for \(self.slug): \(err)")
        case nil:
            break
        }

        grid = nextGrid
        leagueMarkets = nextMarkets
        if nextGrid != nil {
            error = nil
        } else if nextGrid == nil && nextMarkets == nil, let nextGridError {
            error = nextGridError.localizedDescription
        }
        loading = false
        loadingMarkets = false
    }
}
