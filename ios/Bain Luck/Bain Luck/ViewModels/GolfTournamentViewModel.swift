import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "golfTournament")

/// Loads one golf tournament and its field (#1471).
///
/// Shaped after `TournamentHubViewModel` on purpose — same three states, same
/// keep-the-last-good-screen refresh rule — because a reader should not be able
/// to tell which kind of tournament they opened by how the screen behaves.
final class GolfTournamentViewModel: ObservableObject {
    typealias TournamentFetch = @Sendable (_ slug: String) async throws -> GolfTournamentDetailResponse
    typealias AtlasDataFetch = @Sendable (_ response: GolfTournamentDetailResponse, _ slug: String) async -> EventAtlasGolfTournament11666.TournamentAtlasData
    typealias LeaderboardFetch = @Sendable (_ tour: String) async throws -> GolfLeaderboardResponse

    enum State: Equatable {
        case loading
        case loaded(GolfTournamentPresentation)
        case error(String)
    }

    @Published private(set) var state: State = .loading
    @Published private(set) var atlasData: EventAtlasGolfTournament11666.TournamentAtlasData = .init()
    @Published private(set) var retryingLiveLeaderboard = false

    let slug: String
    private var skipNetworkLoad = false
    private var lastLoadedResponse: GolfTournamentDetailResponse?
    private let tournamentFetchOverride: TournamentFetch?
    private let atlasDataFetchOverride: AtlasDataFetch?
    private let leaderboardFetchOverride: LeaderboardFetch?
    private let atlasLoadBudget: Duration

    init(slug: String) {
        self.slug = slug
        self.tournamentFetchOverride = nil
        self.atlasDataFetchOverride = nil
        self.leaderboardFetchOverride = nil
        self.atlasLoadBudget = .milliseconds(1500)
    }

    #if DEBUG
    init(
        slug: String,
        loadedPresentation: GolfTournamentPresentation,
        atlasData: EventAtlasGolfTournament11666.TournamentAtlasData = .init()
    ) {
        self.slug = slug
        self.state = .loaded(loadedPresentation)
        self.atlasData = atlasData
        self.skipNetworkLoad = true
        self.tournamentFetchOverride = nil
        self.atlasDataFetchOverride = nil
        self.leaderboardFetchOverride = nil
        self.atlasLoadBudget = .milliseconds(1500)
    }

    init(
        slug: String,
        tournamentFetchForTest: @escaping TournamentFetch,
        atlasDataFetchForTest: AtlasDataFetch? = nil,
        leaderboardFetchForTest: LeaderboardFetch? = nil,
        atlasLoadBudget: Duration = .milliseconds(1500)
    ) {
        self.slug = slug
        self.tournamentFetchOverride = tournamentFetchForTest
        self.atlasDataFetchOverride = atlasDataFetchForTest
        self.leaderboardFetchOverride = leaderboardFetchForTest
        self.atlasLoadBudget = atlasLoadBudget
    }
    #endif

    private enum AtlasLoadOutcome: Sendable {
        case loaded(EventAtlasGolfTournament11666.TournamentAtlasData)
        case timedOut
    }

    @MainActor
    func load() async {
        guard !skipNetworkLoad else { return }
        // A refresh keeps the last good screen up while it runs. Dropping back
        // to a skeleton on every pull-to-refresh is how a live page flickers.
        let wasAlreadyLoaded: Bool = {
            if case .loaded = state { return true }
            return false
        }()
        if !wasAlreadyLoaded { state = .loading }

        let currentSlug = slug
        let tournamentFetcher = tournamentFetchOverride
        let atlasFetcher = atlasDataFetchOverride
        let leaderboardFetcher = leaderboardFetchOverride
        let budget = atlasLoadBudget

        do {
            let response: GolfTournamentDetailResponse
            if let tournamentFetcher {
                response = try await tournamentFetcher(currentSlug)
            } else {
                response = try await APIClient.shared.fetchGolfTournament(slug: currentSlug)
            }
            let presentation = GolfTournamentPresentation(response: response)
            // #14341 — load atlas data within `atlasLoadBudget` (1.5s worst-case on
            // slow networks) before clearing `.loading`, so leaderboard, finish
            // expectations, and closing-round cards commit atomically in one frame.
            let nextAtlasData: EventAtlasGolfTournament11666.TournamentAtlasData
            if ReleaseSurfaces.isEventPageAtlasEnabled() {
                let outcome = await Self.loadAtlasDataWithBudget(
                    for: response,
                    tournamentSlug: currentSlug,
                    budget: budget,
                    fetcher: atlasFetcher,
                    leaderboardFetcher: leaderboardFetcher
                )
                switch outcome {
                case .loaded(let loadedAtlas):
                    nextAtlasData = loadedAtlas
                case .timedOut:
                    // Preserve prior atlas cards on pull-to-refresh; on cold timeout,
                    // mark declared slots/timeline as failed so UI does not show blank state.
                    nextAtlasData = wasAlreadyLoaded
                        ? atlasData
                        : Self.timedOutAtlasData(for: response, tournamentSlug: currentSlug)
                }
            } else {
                nextAtlasData = wasAlreadyLoaded ? atlasData : EventAtlasGolfTournament11666.TournamentAtlasData()
            }
            guard !Task.isCancelled else { return }
            lastLoadedResponse = response
            atlasData = nextAtlasData
            state = .loaded(presentation)
            logger.info("Golf tournament \(self.slug, privacy: .public) loaded")
        } catch {
            guard !Task.isCancelled else { return }
            if case .loaded = state {
                // Keep showing what we had; a failed refresh is not an empty
                // tournament.
                logger.error("Golf tournament \(self.slug, privacy: .public) refresh failed: \(error)")
            } else {
                state = .error(error.localizedDescription)
                logger.error("Golf tournament \(self.slug, privacy: .public) error: \(error)")
            }
        }
    }

    nonisolated static func timedOutAtlasData(
        for response: GolfTournamentDetailResponse,
        tournamentSlug: String? = nil
    ) -> EventAtlasGolfTournament11666.TournamentAtlasData {
        var out = EventAtlasGolfTournament11666.TournamentAtlasData()
        out.hasMakeCutMarket = response.markets.contains { $0.type == "make_cut" && !$0.marketIds.isEmpty }
        let slotMapping: [(marketType: String, slot: String)] = [
            ("winner", "win"),
            ("top_5", "top5"),
            ("top_10", "top10"),
            ("top_20", "top20"),
            ("make_cut", "makeCut"),
        ]
        for (marketType, slot) in slotMapping {
            if response.markets.contains(where: { $0.type == marketType && !$0.marketIds.isEmpty }) {
                out.failedMarketSlots.insert(slot)
            }
        }
        if response.evolutionMarketId != nil {
            out.failedMarketSlots.insert("win")
        }
        let hasSlug = !(response.tournament.slug?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
            || !(tournamentSlug?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        if out.failedMarketSlots.contains("win") || hasSlug {
            out.winnerTimelineFailed = true
        }
        return out
    }

    @MainActor
    func retryLiveLeaderboard() async {
        guard !retryingLiveLeaderboard, let response = lastLoadedResponse else { return }
        retryingLiveLeaderboard = true
        defer { retryingLiveLeaderboard = false }

        let requestedTour = (response.tournament.tour?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap {
            $0.isEmpty ? nil : $0
        } ?? "pga"
        let fetcher = leaderboardFetchOverride ?? { tour in
            try await APIClient.shared.fetchGolfLeaderboard(tour: tour)
        }

        do {
            let lbResp = try await fetcher(requestedTour)
            guard !Task.isCancelled else { return }
            atlasData.liveLeaderboard = EventAtlasGolfTournament11666.buildLiveLeaderboardCard(
                for: response.tournament,
                from: lbResp
            )
            atlasData.liveLeaderboardFailed = false
        } catch {
            guard !Task.isCancelled else { return }
            if !DiscoverViewModel.isCancellation(error) {
                atlasData.liveLeaderboardFailed = true
            }
            logger.error("Golf live leaderboard retry (\(requestedTour, privacy: .public)) failed: \(error)")
        }
    }

    private nonisolated static func loadAtlasDataWithBudget(
        for response: GolfTournamentDetailResponse,
        tournamentSlug: String,
        budget: Duration,
        fetcher: AtlasDataFetch?,
        leaderboardFetcher: LeaderboardFetch? = nil
    ) async -> AtlasLoadOutcome {
        await withTaskGroup(of: AtlasLoadOutcome.self) { group in
            group.addTask {
                let data: EventAtlasGolfTournament11666.TournamentAtlasData
                if let fetcher {
                    data = await fetcher(response, tournamentSlug)
                } else {
                    data = await Self.loadAtlasData(
                        for: response,
                        tournamentSlug: tournamentSlug,
                        fetchLeaderboard: leaderboardFetcher,
                        includeDefaultLeaderboard: true,
                        includeDefaultTournamentTimeline: true
                    )
                }
                return .loaded(data)
            }
            group.addTask {
                try? await Task.sleep(for: budget)
                return .timedOut
            }
            let first = await group.next() ?? .timedOut
            group.cancelAll()
            return first
        }
    }

    nonisolated static func loadAtlasData(
        for response: GolfTournamentDetailResponse,
        tournamentSlug: String? = nil,
        fetchMarket: @Sendable @escaping (Int) async throws -> FuturesMarketDetail = { id in
            try await APIClient.shared.fetchFuturesDetail(id: id)
        },
        fetchTimeline: @Sendable @escaping (Int) async throws -> ProbabilityTimelineResponse = { id in
            try await APIClient.shared.fetchProbabilityTimeline(
                marketId: id,
                top: 20,
                hours: 168,
                fullRange: true
            )
        },
        fetchTournamentTimeline: (@Sendable (String) async throws -> ProbabilityTimelineResponse)? = nil,
        fetchLeaderboard: (@Sendable (String) async throws -> GolfLeaderboardResponse)? = nil,
        includeDefaultLeaderboard: Bool = false,
        includeDefaultTournamentTimeline: Bool = false
    ) async -> EventAtlasGolfTournament11666.TournamentAtlasData {
        var out = EventAtlasGolfTournament11666.TournamentAtlasData()
        let winnerId = response.evolutionMarketId
            ?? response.markets.first(where: { $0.type == "winner" })?.marketIds.first
        let top5Id = response.markets.first(where: { $0.type == "top_5" })?.marketIds.first
        let top10Id = response.markets.first(where: { $0.type == "top_10" })?.marketIds.first
        let top20Id = response.markets.first(where: { $0.type == "top_20" })?.marketIds.first
        let makeCutId = response.markets.first(where: { $0.type == "make_cut" })?.marketIds.first
        out.hasMakeCutMarket = (makeCutId != nil)

        let rawStatus = response.tournament.scheduleStatus?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let isSettledOrFinished = response.tournament.liveState == .settled
            || EventState.isFinished(rawStatus)
            || SettledQuote.isSettled(rawStatus)
            || response.golfers.contains(where: { GolfTournamentPresentation.resolvedWinnerFlag(for: $0) == true })
        let effectiveLeaderboardFetcher: (@Sendable (String) async throws -> GolfLeaderboardResponse)? = {
            if let fetchLeaderboard { return fetchLeaderboard }
            if includeDefaultLeaderboard {
                return { tour in try await APIClient.shared.fetchGolfLeaderboard(tour: tour) }
            }
            return nil
        }()
        let effectiveTournamentTimelineFetcher: (@Sendable (String) async throws -> ProbabilityTimelineResponse)? = {
            if let fetchTournamentTimeline { return fetchTournamentTimeline }
            if includeDefaultTournamentTimeline {
                return { s in
                    try await APIClient.shared.fetchGolfTournamentProbabilityTimeline(
                        slug: s,
                        top: 20,
                        hours: 168,
                        fullRange: true
                    )
                }
            }
            return nil
        }()
        let resolvedSlug: String? = {
            let candidates = [response.tournament.slug, tournamentSlug]
            for raw in candidates {
                let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !trimmed.isEmpty { return trimmed }
            }
            return nil
        }()
        let requestedTour = (response.tournament.tour?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap {
            $0.isEmpty ? nil : $0
        } ?? "pga"

        async let winnerOutcome: (FuturesMarketDetail?, Bool) = {
            guard let id = winnerId else { return (nil, false) }
            do {
                return (try await fetchMarket(id), false)
            } catch {
                logger.error("Golf tournament winner market \(id, privacy: .public) fetch failed: \(error)")
                return (nil, true)
            }
        }()
        async let timelineOutcome: (ProbabilityTimelineResponse?, Bool) = {
            var tournamentEmptyFallback: ProbabilityTimelineResponse? = nil
            var tournamentErrored = false
            if let resolvedSlug, let fetchTournament = effectiveTournamentTimelineFetcher {
                do {
                    let tl = try await fetchTournament(resolvedSlug)
                    if !tl.timeline.isEmpty {
                        return (tl, false)
                    }
                    tournamentEmptyFallback = tl
                } catch {
                    tournamentErrored = true
                    logger.error("Golf tournament blended timeline \(resolvedSlug, privacy: .public) fetch failed: \(error)")
                }
            }
            guard let id = winnerId else {
                return (tournamentEmptyFallback, tournamentEmptyFallback == nil && tournamentErrored)
            }
            do {
                return (try await fetchTimeline(id), false)
            } catch {
                logger.error("Golf tournament timeline \(id, privacy: .public) fetch failed: \(error)")
                if let tournamentEmptyFallback {
                    return (tournamentEmptyFallback, false)
                }
                return (nil, true)
            }
        }()
        async let top5Outcome: (FuturesMarketDetail?, Bool) = {
            guard let id = top5Id else { return (nil, false) }
            do {
                return (try await fetchMarket(id), false)
            } catch {
                logger.error("Golf tournament top5 market \(id, privacy: .public) fetch failed: \(error)")
                return (nil, true)
            }
        }()
        async let top10Outcome: (FuturesMarketDetail?, Bool) = {
            guard let id = top10Id else { return (nil, false) }
            do {
                return (try await fetchMarket(id), false)
            } catch {
                logger.error("Golf tournament top10 market \(id, privacy: .public) fetch failed: \(error)")
                return (nil, true)
            }
        }()
        async let top20Outcome: (FuturesMarketDetail?, Bool) = {
            guard let id = top20Id else { return (nil, false) }
            do {
                return (try await fetchMarket(id), false)
            } catch {
                logger.error("Golf tournament top20 market \(id, privacy: .public) fetch failed: \(error)")
                return (nil, true)
            }
        }()
        async let makeCutOutcome: (FuturesMarketDetail?, Bool) = {
            guard let id = makeCutId else { return (nil, false) }
            do {
                return (try await fetchMarket(id), false)
            } catch {
                logger.error("Golf tournament makeCut market \(id, privacy: .public) fetch failed: \(error)")
                return (nil, true)
            }
        }()
        async let leaderboardOutcome: (GolfLeaderboardResponse?, Bool) = {
            guard !isSettledOrFinished, let fetcher = effectiveLeaderboardFetcher else { return (nil, false) }
            do {
                return (try await fetcher(requestedTour), false)
            } catch {
                logger.error("Golf live leaderboard (\(requestedTour, privacy: .public)) fetch failed: \(error)")
                return (nil, !DiscoverViewModel.isCancellation(error))
            }
        }()

        let (winMkt, winFailed) = await winnerOutcome
        let (tlResp, tlFailed) = await timelineOutcome
        let (t5Mkt, t5Failed) = await top5Outcome
        let (t10Mkt, t10Failed) = await top10Outcome
        let (t20Mkt, t20Failed) = await top20Outcome
        let (mcMkt, mcFailed) = await makeCutOutcome
        let (lbResp, lbFailed) = await leaderboardOutcome

        out.winnerMarket = winMkt
        out.winnerTimeline = tlResp
        out.winnerTimelineFailed = tlFailed
        out.top5Market = t5Mkt
        out.top10Market = t10Mkt
        out.top20Market = t20Mkt
        out.makeCutMarket = mcMkt
        if let lbResp {
            out.liveLeaderboard = EventAtlasGolfTournament11666.buildLiveLeaderboardCard(
                for: response.tournament,
                from: lbResp,
                moversFallback: response.movers1h
            )
            out.liveLeaderboardFailed = false
        } else {
            out.liveLeaderboardFailed = lbFailed
        }
        // If `/leaderboard` did not attach a card (older server, no_event, or delayed endpoint)
        // but the tournament detail payload itself carries `#16777` live leaderboard fields,
        // synthesize the live leaderboard directly from the detail response (#16771).
        if out.liveLeaderboard == nil, !isSettledOrFinished {
            out.liveLeaderboard = EventAtlasGolfTournament11666.buildLiveLeaderboardCard(
                from: GolfTournamentPresentation(response: response)
            )
        }

        if winFailed { out.failedMarketSlots.insert("win") }
        if t5Failed { out.failedMarketSlots.insert("top5") }
        if t10Failed { out.failedMarketSlots.insert("top10") }
        if t20Failed { out.failedMarketSlots.insert("top20") }
        if mcFailed { out.failedMarketSlots.insert("makeCut") }

        return out
    }
}

/// What the screen draws, reduced from the response.
///
/// The reduction lives here rather than in the view so the rules below are
/// unit-testable without a network or a rendered surface — the field ordering
/// and the "is this worth showing" tests are the whole content of the screen.
nonisolated struct GolfTournamentPresentation: Equatable, Sendable {
    let name: String
    let venue: String?
    let location: String?
    let dateRange: String?
    let isMajor: Bool
    let tourLabel: String?
    var scheduleStatus: String? = nil
    var commenceTime: String? = nil
    var liveState: GolfLiveState? = nil
    var currentRound: Int? = nil
    var cutLine: GolfCutLineData? = nil
    var leaderboardUpdatedAt: String? = nil
    var playStatus: String? = nil
    var delayReason: String? = nil
    var movers1h: [GolfOneHourMoverData] = []
    var evolutionMarketId: Int? = nil
    var markets: [GolfTournamentMarketGroup] = []
    var roundTopGroups: [GolfRoundTopGroup] = []

    /// The field, ranked, favourite first.
    let field: [GolfTournamentFieldRow]
    let overflowOutcomes: [GolfGolferData]

    /// How many of `field` to draw before the reader asks for the rest.
    static let initiallyShown = 12

    init(response: GolfTournamentDetailResponse) {
        let t = response.tournament
        name = properTitleCase(t.name)
        venue = t.venue
        location = t.location
        dateRange = formatDateRange(start: t.startDate, end: t.endDate)
        isMajor = t.isMajor == true
        tourLabel = t.tourLabel
        scheduleStatus = t.scheduleStatus
        commenceTime = t.commenceTime ?? t.startDate
        liveState = t.liveState
        currentRound = t.currentRound ?? response.golfers.compactMap(\.currentRound).max()
        cutLine = t.cutLine
        leaderboardUpdatedAt = t.leaderboardUpdatedAt
        playStatus = t.playStatus
        delayReason = t.delayReason
        movers1h = response.movers1h
        evolutionMarketId = response.evolutionMarketId
        markets = response.markets
        roundTopGroups = response.roundTopGroups
        overflowOutcomes = response.overflowOutcomes

        // ORDERED HERE, NOT TRUSTED FROM THE WIRE. The server sends rank 1..n
        // today, but a field sorted by anything else would print a 6.1%
        // favourite below a 2.7% golfer with no error anywhere — the kind of
        // wrong that reads as a data outage. When settled, any confirmed winner
        // always takes #1 ahead of live/pregame odds so a late settlement flip
        // never leaves the champion buried down the board (#13535).
        //
        // `rank` breaks ties so two golfers on the same probability keep a
        // stable order between renders rather than swapping under the thumb.
        field = response.golfers
            .sorted {
                let lhsWinner = Self.resolvedWinnerFlag(for: $0) == true
                let rhsWinner = Self.resolvedWinnerFlag(for: $1) == true
                if lhsWinner != rhsWinner { return lhsWinner }
                if $0.probability != $1.probability { return $0.probability > $1.probability }
                return ($0.rank ?? Int.max) < ($1.rank ?? Int.max)
            }
            .enumerated()
            .map { index, golfer in
                GolfTournamentFieldRow(
                    name: golfer.name,
                    probability: golfer.probability,
                    // The printed position is our own ordering's, not the
                    // server's `rank`: showing a "3" beside the second row is
                    // the disagreement this whole sort exists to prevent.
                    position: index + 1,
                    movement24h: golfer.movement24h,
                    renderedPercent: golfer.renderedPercent,
                    openingProbability: golfer.openingProbability,
                    pregameProbability: golfer.pregameProbability,
                    pregameSourceMark: golfer.pregameSourceMark,
                    isWinner: Self.resolvedWinnerFlag(for: golfer),
                    sourceMark: golfer.sourceMark,
                    rawWinProbability: golfer.rawWinProbability,
                    positionDisplay: golfer.position,
                    totalScore: golfer.totalScore,
                    totalScoreDisplay: golfer.totalScoreDisplay,
                    todayScore: golfer.todayScore,
                    todayScoreDisplay: golfer.todayScoreDisplay,
                    thru: golfer.thru,
                    currentRound: golfer.currentRound,
                    isCut: golfer.isCut,
                    top5Probability: golfer.finishProbabilities?.top5 ?? golfer.top5Prob.map { $0 / 100.0 },
                    top10Probability: golfer.finishProbabilities?.top10 ?? golfer.top10Prob.map { $0 / 100.0 },
                    top20Probability: golfer.finishProbabilities?.top20 ?? golfer.top20Prob.map { $0 / 100.0 },
                    makeCutProbability: golfer.finishProbabilities?.makeCut ?? golfer.makeCutProb.map { $0 / 100.0 },
                    finishSourceMarks: golfer.finishSourceMarks,
                    movement1h: golfer.movement1h,
                    movement1hPoints: golfer.movement1hPoints,
                    headshotUrl: golfer.headshotUrl,
                    headshotPresentation: golfer.headshotPresentation,
                    headshotMonogram: golfer.headshotMonogram
                )
            }
    }

    /// Resolves the canonical `#16777` live state. Settlement is always terminal;
    /// a `delayed` tournament with missing (`nil`) win probabilities stays `.delayed`.
    func resolvedLiveState(
        winnerMarket: FuturesMarketDetail? = nil,
        leaderboard: EventAtlasGolfTournament11666.LiveLeaderboardCard? = nil,
        now: Date = Date()
    ) -> GolfLiveState {
        let schedNorm = GolfLiveSurfacing16771.normalizeStatusToken(scheduleStatus)
        let marketNorm = GolfLiveSurfacing16771.normalizeStatusToken(winnerMarket?.status)
        let hasConfirmedWinner = field.contains(where: { Self.resolvedWinnerFlag(for: $0) == true })
            || (winnerMarket?.outcomes.contains(where: { $0.isWinner == true }) == true)
        if liveState == .settled
            || EventState.isFinished(schedNorm)
            || SettledQuote.isSettled(schedNorm)
            || EventState.isFinished(marketNorm)
            || SettledQuote.isSettled(marketNorm)
            || hasConfirmedWinner {
            return .settled
        }
        if liveState == .delayed
            || leaderboard?.liveState == .delayed
            || GolfLiveSurfacing16771.isDelayStatus(playStatus)
            || GolfLiveSurfacing16771.isDelayStatus(leaderboard?.playStatus)
            || GolfLiveSurfacing16771.isDelayStatus(scheduleStatus) {
            return .delayed
        }
        if liveState == .inPlay || leaderboard?.liveState == .inPlay {
            return .inPlay
        }
        if liveState == .preTournament {
            return .preTournament
        }
        switch EventAtlasGolfTournament11666.resolvePhase(
            scheduleStatus: scheduleStatus,
            commenceTime: commenceTime,
            winnerMarket: winnerMarket,
            field: field,
            now: now,
            liveState: liveState
        ) {
        case .final: return .settled
        case .recorded: return .inPlay
        case .before: return .preTournament
        }
    }

    /// Resolves an explicit tournament-level win/loss flag from a golfer row,
    /// reading `isWinner`, `won`, and settled `sourceMark` uniformly (#13535).
    static func resolvedWinnerFlag(
        isWinner: Bool?,
        won: Bool? = nil,
        sourceMark: SourceMark?
    ) -> Bool? {
        if isWinner == true || won == true { return true }
        if sourceMark?.state == .settled,
           let result = sourceMark?.settled?.result?
               .trimmingCharacters(in: .whitespacesAndNewlines)
               .lowercased()
        {
            if result == "won" || result == "win" { return true }
            if result == "lost" || result == "loss" || result == "not won" { return false }
        }
        if isWinner == false || won == false { return false }
        return nil
    }

    static func resolvedWinnerFlag(for golfer: GolfGolferData) -> Bool? {
        resolvedWinnerFlag(isWinner: golfer.isWinner, won: golfer.won, sourceMark: golfer.sourceMark)
    }

    static func resolvedWinnerFlag(for row: GolfTournamentFieldRow) -> Bool? {
        resolvedWinnerFlag(isWinner: row.isWinner, won: nil, sourceMark: row.sourceMark)
    }
}

nonisolated struct GolfTournamentFieldRow: Equatable, Identifiable, Sendable {
    let name: String
    let probability: Double
    let position: Int
    let movement24h: Double?
    var renderedPercent: Int? = nil
    var openingProbability: Double? = nil
    var pregameProbability: Double? = nil
    var pregameSourceMark: SourceMark? = nil
    var isWinner: Bool? = nil
    var sourceMark: SourceMark? = nil
    // Optional `#16777` live leaderboard fields
    var rawWinProbability: Double? = nil
    var positionDisplay: String? = nil
    var totalScore: Int? = nil
    var totalScoreDisplay: String? = nil
    var todayScore: Int? = nil
    var todayScoreDisplay: String? = nil
    var thru: String? = nil
    var currentRound: Int? = nil
    var isCut: Bool? = nil
    var top5Probability: Double? = nil
    var top10Probability: Double? = nil
    var top20Probability: Double? = nil
    var makeCutProbability: Double? = nil
    var finishSourceMarks: GolfFinishSourceMarks? = nil
    var movement1h: Double? = nil
    var movement1hPoints: Double? = nil
    var headshotUrl: String? = nil
    var headshotPresentation: String? = nil
    var headshotMonogram: GolfHeadshotMonogram? = nil

    var probabilityLabel: String {
        renderedPercent.map { formatProbability(probability, renderedPercent: $0) } ?? String(format: "%.1f%%", probability * 100)
    }

    var hasEnrichedLiveMetadata: Bool {
        positionDisplay != nil
            || totalScore != nil
            || totalScoreDisplay != nil
            || todayScore != nil
            || todayScoreDisplay != nil
            || thru != nil
            || isCut != nil
            || top5Probability != nil
            || top10Probability != nil
            || top20Probability != nil
            || makeCutProbability != nil
            || movement1h != nil
            || movement1hPoints != nil
            || headshotUrl != nil
            || headshotMonogram != nil
    }

    var id: String { name }

    /// Whether the 24h move is worth drawing an arrow for.
    ///
    /// Half a point, matching `TournamentHeroCard` — one threshold for one
    /// quantity, so the card and the page it opens never disagree about whether
    /// a golfer moved.
    var hasMeaningfulMovement: Bool {
        guard let movement = movement24h else { return false }
        return abs(movement) >= 0.005
    }
}
