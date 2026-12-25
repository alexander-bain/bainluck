import Combine
import Foundation

// MARK: - Ruling 295: A — My Stuff Worth Landing On (#11934)
//
// Section order:
// 1. Live now
// 2. Next for you
// 3. Moved since your last visit
// 4. From Discover (2–3 cards + link to all of Discover)
//
// Strictly zero model-written text in 1.0.8: every label, movement line, and card
// uses deterministic numbers and titles only.

nonisolated struct MyStuffMarketItem295A: Identifiable, Sendable {
    let id: String
    let marketId: Int
    let marketTitle: String
    let outcomeLabel: String
    let subjectName: String?
    let logoUrl: String?
    let primaryColor: String?
    let probability: Double
    let changePoints: Int?
    let movementNote: String?
    let sourceMark: SourceMark?
    var isTeamSubject: Bool = false
    var twoOutcomeRows: [TwoOutcomePairDisplay15205.Row] = []
    /// #16327: the whole number the server fitted for this reading (0.504 can be served as 51).
    /// The row prints it, as the market's own page does; nil rounds `probability`.
    var renderedPercent: Int? = nil

    /// Draw a team crest on a My Stuff market row only when the row has an explicit crest URL
    /// or represents a team with a known crest (#14350 — never draw fake team initials for non-team rows).
    var showsTeamLogo: Bool {
        if let trimmed = logoUrl?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty {
            return true
        }
        guard isTeamSubject else { return false }
        let candidate = subjectName ?? outcomeLabel
        return espnTeamLogoURL(for: candidate) != nil
    }
}

nonisolated struct MyStuffMovedEntry295A: Identifiable, Sendable {
    enum Payload: Sendable {
        case event(FeedEventData, awayVerified: Bool)
        case market(MyStuffMarketItem295A)
    }

    let id: String
    let movementSummary: String
    let magnitudePoints: Int
    var isFinishedResult: Bool = false
    let payload: Payload
}

/// On-device visit ledger so "Moved since your last visit" compares current numbers
/// against what the reader saw on their previous visit, formatted strictly in points.
enum MyStuffVisitLedger295A {
    static let previousVisitPrefName = "bainluck_mystuff_visit_previous"
    static let workingVisitPrefName = "bainluck_mystuff_visit_working"

    static func loadPreviousSnapshot(defaults: UserDefaults = .standard) -> [String: Double] {
        guard let data = defaults.data(forKey: previousVisitPrefName),
              let dict = try? JSONDecoder().decode([String: Double].self, from: data) else {
            return [:]
        }
        return dict
    }

    /// Promotes the prior session's working snapshot into `previousSnapshot` at the start of a new session.
    static func rotateSessionIfNeeded(defaults: UserDefaults = .standard) {
        if let working = defaults.data(forKey: workingVisitPrefName) {
            defaults.set(working, forKey: previousVisitPrefName)
        }
    }

    static func recordObservedReadings(_ readings: [String: Double], defaults: UserDefaults = .standard) {
        guard !readings.isEmpty else { return }
        var merged = loadWorkingSnapshot(defaults: defaults)
        for (k, v) in readings where v.isFinite {
            merged[k] = v
        }
        if let encoded = try? JSONEncoder().encode(merged) {
            defaults.set(encoded, forKey: workingVisitPrefName)
        }
    }

    private static func loadWorkingSnapshot(defaults: UserDefaults) -> [String: Double] {
        guard let data = defaults.data(forKey: workingVisitPrefName),
              let dict = try? JSONDecoder().decode([String: Double].self, from: data) else {
            return [:]
        }
        return dict
    }

    enum Timeframe: Sendable, Equatable {
        case sinceLastVisit
        case sincePregame
        case last24Hours

        var suffix: String {
            switch self {
            case .sinceLastVisit: return "since your last visit"
            case .sincePregame: return "since pregame"
            case .last24Hours: return "in the last 24 hours"
            }
        }
    }

    static func formatPointMove(
        deltaProbability: Double,
        timeframe: Timeframe
    ) -> (points: Int, text: String)? {
        let pts = Int((deltaProbability * 100.0).rounded())
        let absPts = abs(pts)
        guard absPts >= 2 else { return nil }
        let direction = pts > 0 ? "Up" : "Down"
        let noun = absPts == 1 ? "point" : "points"
        return (absPts, "\(direction) \(absPts) \(noun) \(timeframe.suffix)")
    }
}

private let myStuffLeagueSlugToSportKey295A: [String: String] = [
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

@MainActor
final class MyStuffLandingViewModel295A: ObservableObject {
    /// Max concurrent team/league/set page requests per refresh so opening My Stuff
    /// never fires eight heavy `/api/teams/{slug}` reads onto the server at once (#13573).
    nonisolated static let maxConcurrentSubjectHydrations = 2
    /// Default settle budget from first cold-open content so the landing screen settles
    /// within one second of first content and stops inserting sections above cards (#14107).
    nonisolated static let defaultColdOpenSettleWindow: TimeInterval = 0.75
    /// How old a followed league's own answer can be: two minutes in the phone's copy, ten in the server's (#16704).
    nonisolated static let leagueAnswerMaxAge: TimeInterval = 12 * 60
    /// Tier 1+2 sport keys served directly by `GET /api/feed?my_teams_only=true`
    /// (`MY_STUFF_ALLOWED_SPORT_KEYS` in `backend/app/routes/feed.py`).
    nonisolated static let serverCoveredMyStuffSportKeys: Set<String> = [
        "basketball_nba",
        "basketball_ncaab",
        "icehockey_nhl",
        "baseball_mlb",
        "americanfootball_nfl",
        "basketball_wnba",
        "americanfootball_ncaaf",
        "soccer_epl",
        "soccer_usa_mls",
        "soccer_uefa_champs_league",
        "mma_mixed_martial_arts",
    ]

    struct PreloadedSnapshot: Sendable {
        var pinnedPins: [SavedPin] = []
        var liveEvents: [(event: FeedEventData, awayVerified: Bool)] = []
        var nextEvents: [(event: FeedEventData, awayVerified: Bool)] = []
        var nextMarkets: [MyStuffMarketItem295A] = []
        var movedEntries: [MyStuffMovedEntry295A] = []
        var discoverItems: [FeedItem] = []
        var loadFailed: Bool = false
        var hydratingRemainingCount: Int = 0
        var teamFuturesFailed: Bool = false
        var teamFuturesRetrying: Bool = false
    }

    struct HydratedSubjectPack: Sendable {
        var events: [(event: FeedEventData, awayVerified: Bool)] = []
        var markets: [MyStuffMarketItem295A] = []
        var didFail: Bool = false
        /// A league's games and its playoff grid are two reads, and one can fail alone (#16704).
        /// Nil for a subject with one read, where `didFail` speaks for both.
        var gamesWereRead: Bool?
        var marketsWereRead: Bool?

        var hasItsGames: Bool { gamesWereRead ?? !didFail }
        var hasItsMarkets: Bool { marketsWereRead ?? !didFail }
    }

    typealias SubjectHydrator = @Sendable ([FollowedSubject295A]) async -> [HydratedSubjectPack]
    typealias SingleSubjectHydrator = @Sendable (FollowedSubject295A) async -> HydratedSubjectPack
    typealias DiscoverFetcher = @Sendable () async throws -> FeedResponse
    typealias FreshGameFetcher = @Sendable ([Int]) async throws -> DiscoverPriceCards

    @Published private(set) var liveEvents: [(event: FeedEventData, awayVerified: Bool)] = []
    @Published private(set) var nextEvents: [(event: FeedEventData, awayVerified: Bool)] = []
    @Published private(set) var nextMarkets: [MyStuffMarketItem295A] = []
    @Published private(set) var movedEntries: [MyStuffMovedEntry295A] = []
    @Published private(set) var discoverItems: [FeedItem] = []
    @Published private(set) var loading: Bool = false
    @Published private(set) var loadFailed: Bool = false
    @Published private(set) var hydratingRemainingCount: Int = 0
    @Published private(set) var teamFuturesFailed: Bool = false
    @Published private(set) var teamFuturesRetrying: Bool = false
    @Published private(set) var hasSettledInitialLoad: Bool = false
    @Published private(set) var sectionStabilityGuard = MyStuffSectionStabilityGuard14337()
    @Published private(set) var committedPinnedPins: [SavedPin]? = nil

    var isPreloadedSnapshot: Bool { isPreloaded }

    private let defaults: UserDefaults
    private let isPreloaded: Bool
    private let customBatchHydrator: SubjectHydrator?
    private let singleSubjectHydrator: SingleSubjectHydrator
    private let discoverFetcher: DiscoverFetcher
    private let freshGameFetcher: FreshGameFetcher
    private let nowProvider: @Sendable () -> Date
    private let coldOpenSettleWindow: TimeInterval
    private var hasRotatedSession = false
    private var refreshGeneration: Int = 0
    /// Followed leagues' games as they were last read fresh (#16704).
    private var freshLeagueGames: [Int: (game: FeedEventData, readAt: Date)] = [:]
    /// What each followed subject last gave: its games and its markets, each with the time of its own read.
    private var lastGames: [String: (pack: HydratedSubjectPack, readAt: Date)] = [:]
    private var lastMarkets: [String: (pack: HydratedSubjectPack, readAt: Date)] = [:]
    private var hasTopStripForNextRebuild = false
    private var hasChecklistBannerForNextRebuild = false

    init(
        defaults: UserDefaults = .standard,
        preloaded: PreloadedSnapshot? = nil,
        subjectHydrator: SubjectHydrator? = nil,
        singleSubjectHydrator: SingleSubjectHydrator? = nil,
        discoverFetcher: DiscoverFetcher? = nil,
        freshGameFetcher: FreshGameFetcher? = nil,
        nowProvider: @escaping @Sendable () -> Date = Date.init,
        coldOpenSettleWindow: TimeInterval = MyStuffLandingViewModel295A.defaultColdOpenSettleWindow
    ) {
        self.defaults = defaults
        self.customBatchHydrator = subjectHydrator
        self.singleSubjectHydrator = singleSubjectHydrator ?? { subject in
            await Self.fetchOneSubject(subject)
        }
        self.discoverFetcher = discoverFetcher ?? {
            try await APIClient.shared.fetchFeed(limit: 12, mode: "discover")
        }
        self.freshGameFetcher = freshGameFetcher ?? { ids in
            try await APIClient.shared.fetchDiscoverPriceCards(eventIds: ids, marketIds: [])
        }
        self.nowProvider = nowProvider
        self.coldOpenSettleWindow = max(0, coldOpenSettleWindow)
        if let preloaded {
            self.isPreloaded = true
            applyPreloadedSnapshot(preloaded)
            self.loading = false
            self.loadFailed = preloaded.loadFailed
            self.hydratingRemainingCount = preloaded.hydratingRemainingCount
            self.teamFuturesFailed = preloaded.teamFuturesFailed
            self.teamFuturesRetrying = preloaded.teamFuturesRetrying
            self.hasSettledInitialLoad = true
        } else {
            self.isPreloaded = false
        }
    }

    /// Updates optional `/api/me/team-futures` error/retry flags without tearing down or
    /// re-running cold-open subject hydrations (#14107, #13552).
    func applyTeamFuturesUpdate(
        teamFutures: TeamFuturesResponse?,
        failed: Bool,
        loading: Bool
    ) {
        guard !isPreloaded else { return }
        teamFuturesRetrying = loading && teamFutures == nil
        if teamFutures != nil {
            teamFuturesFailed = false
        } else if failed {
            teamFuturesFailed = true
        } else if !loading {
            teamFuturesFailed = false
        }
    }

    /// Seeds sections for unit tests exercising refresh failure preservation.
    func seedSectionsForTesting(_ snapshot: PreloadedSnapshot) {
        applyPreloadedSnapshot(snapshot)
    }

    /// Locks on-device header/Pinned slots on initial draw so sections below never
    /// shift when async pin details finish loading or arrive later from the server (#14337).
    func lockInitialPresentationIfNeeded(
        savedPins: [SavedPin],
        hasTopStrip: Bool,
        hasChecklistBanner: Bool = false,
        pinsConfirmed: Bool = true
    ) {
        guard !isPreloaded else { return }
        hasTopStripForNextRebuild = hasTopStrip
        hasChecklistBannerForNextRebuild = hasChecklistBanner
        if committedPinnedPins == nil, pinsConfirmed {
            if sectionStabilityGuard.canDisplayAtNaturalPosition(.pinned) {
                committedPinnedPins = savedPins
            } else {
                committedPinnedPins = []
            }
        }
        var initialSlots: Set<MyStuffSectionSlot14337> = []
        if hasChecklistBanner, sectionStabilityGuard.canDisplayAtNaturalPosition(.checklistBanner) {
            initialSlots.insert(.checklistBanner)
        }
        if hasTopStrip, sectionStabilityGuard.canDisplayAtNaturalPosition(.topStrip) {
            initialSlots.insert(.topStrip)
        }
        if !(committedPinnedPins ?? []).isEmpty,
           sectionStabilityGuard.canDisplayAtNaturalPosition(.pinned) {
            initialSlots.insert(.pinned)
        }
        sectionStabilityGuard.reserveInitialSlots(initialSlots)
    }

    /// Reconciles committed pins after server confirmation or unpins without inserting
    /// newly arrived pins above already-rendered sections (#14460, #14337).
    func reconcilePinnedPins14460(
        savedPins: [SavedPin],
        pinsConfirmed: Bool,
        hasTopStrip: Bool,
        hasChecklistBanner: Bool = false
    ) {
        guard !isPreloaded else { return }
        hasTopStripForNextRebuild = hasTopStrip
        hasChecklistBannerForNextRebuild = hasChecklistBanner
        guard committedPinnedPins != nil else {
            if pinsConfirmed {
                lockInitialPresentationIfNeeded(
                    savedPins: savedPins,
                    hasTopStrip: hasTopStrip,
                    hasChecklistBanner: hasChecklistBanner,
                    pinsConfirmed: true
                )
            }
            return
        }
        let allowed = Set(savedPins)
        committedPinnedPins?.removeAll { !allowed.contains($0) }
    }

    /// Prepares the returning/refreshing screen's frame-1 `Pinned` slot reservation before
    /// async reads resolve, so returning to the tab or pulling to refresh holds `0 pt` shift
    /// while permitting natural section order on commit (#14337).
    func prepareForExplicitReturn14337(
        savedPins: [SavedPin],
        hasTopStrip: Bool,
        hasChecklistBanner: Bool = false
    ) {
        guard !isPreloaded else { return }
        hasTopStripForNextRebuild = hasTopStrip
        hasChecklistBannerForNextRebuild = hasChecklistBanner
        guard let existing = committedPinnedPins else {
            lockInitialPresentationIfNeeded(
                savedPins: savedPins,
                hasTopStrip: hasTopStrip,
                hasChecklistBanner: hasChecklistBanner
            )
            return
        }
        guard existing != savedPins else { return }
        committedPinnedPins = savedPins
        if !savedPins.isEmpty {
            if sectionStabilityGuard.canDisplayAtNaturalPosition(.pinned) {
                sectionStabilityGuard.reserveInitialSlots([.pinned])
            } else {
                var rebuilding = sectionStabilityGuard.committedSections
                rebuilding.insert(.pinned)
                if hasTopStrip { rebuilding.insert(.topStrip) }
                if hasChecklistBanner { rebuilding.insert(.checklistBanner) }
                sectionStabilityGuard.resetForFreshPresentation()
                sectionStabilityGuard.reserveInitialSlots(rebuilding)
            }
        }
    }

    func syncPinnedPinsOnExplicitReturn14337(
        savedPins: [SavedPin],
        hasTopStrip: Bool,
        hasChecklistBanner: Bool = false
    ) {
        prepareForExplicitReturn14337(
            savedPins: savedPins,
            hasTopStrip: hasTopStrip,
            hasChecklistBanner: hasChecklistBanner
        )
    }

    func removeCommittedPin14337(_ pin: SavedPin) {
        guard !isPreloaded else { return }
        committedPinnedPins?.removeAll { $0 == pin }
    }

    func resetPresentationStabilityForAccountChange() {
        guard !isPreloaded else { return }
        committedPinnedPins = nil
        sectionStabilityGuard.resetForFreshPresentation()
    }

    /// Applies preloaded snapshots while enforcing the section contract: finished games
    /// belong in `"Moved since your last visit"`, never `"Next for you"`, and aged-out
    /// result-less `suspended` rows (>6h past start) stay off My Stuff's landing sections.
    private func applyPreloadedSnapshot(_ snapshot: PreloadedSnapshot) {
        let now = nowProvider()
        var live: [(event: FeedEventData, awayVerified: Bool)] = []
        var liveIds = Set<Int>()
        for pair in snapshot.liveEvents where !EventState.isAgedOutSuspendedWithoutResult(of: pair.event, now: now) {
            if liveIds.insert(pair.event.id).inserted {
                live.append(pair)
            }
        }
        var upcoming: [(event: FeedEventData, awayVerified: Bool)] = []
        var moved = snapshot.movedEntries.filter { entry in
            guard case .event(let ev, _) = entry.payload else { return true }
            return !EventState.isAgedOutSuspendedWithoutResult(of: ev, now: now)
        }
        var seenMovedIds = Set(moved.map(\.id))

        for pair in snapshot.nextEvents where !EventState.isAgedOutSuspendedWithoutResult(of: pair.event, now: now) {
            switch EventState.section(of: pair.event, now: now) {
            case .live:
                if liveIds.insert(pair.event.id).inserted {
                    live.append(pair)
                }
            case .upcoming:
                upcoming.append(pair)
            case .finished:
                let movedId = "moved-final-\(pair.event.id)"
                if seenMovedIds.insert(movedId).inserted {
                    moved.append(
                        MyStuffMovedEntry295A(
                            id: movedId,
                            movementSummary: "Finished",
                            magnitudePoints: 0,
                            isFinishedResult: true,
                            payload: .event(pair.event, awayVerified: pair.awayVerified)
                        )
                    )
                }
            }
        }

        self.committedPinnedPins = snapshot.pinnedPins
        self.liveEvents = Self.sortLiveEvents(live)
        self.nextEvents = upcoming
        self.nextMarkets = snapshot.nextMarkets
        self.movedEntries = moved
        self.discoverItems = Self.stripModelWrittenText(snapshot.discoverItems, limit: 3)
        self.loadFailed = snapshot.loadFailed
        self.hydratingRemainingCount = snapshot.hydratingRemainingCount
        self.teamFuturesFailed = snapshot.teamFuturesFailed
        self.teamFuturesRetrying = snapshot.teamFuturesRetrying

        var initialSlots: Set<MyStuffSectionSlot14337> = [.checklistBanner, .topStrip]
        if !snapshot.pinnedPins.isEmpty { initialSlots.insert(.pinned) }
        if snapshot.loadFailed { initialSlots.insert(.loadErrorBanner) }
        if !snapshot.loadFailed && snapshot.teamFuturesFailed { initialSlots.insert(.teamFuturesBanner) }
        if !self.liveEvents.isEmpty { initialSlots.insert(.liveNow) }
        if !self.nextEvents.isEmpty || !self.nextMarkets.isEmpty { initialSlots.insert(.nextForYou) }
        if !self.movedEntries.isEmpty { initialSlots.insert(.moved) }
        if !self.discoverItems.isEmpty { initialSlots.insert(.fromDiscover) }
        sectionStabilityGuard.resetForFreshPresentation()
        _ = sectionStabilityGuard.admit(initialSlots)
    }

    /// Computes the moved-game banner line from the exact `CompactGameCard12616.currentOddsForCard`
    /// reading shown on `EventCardView`:
    /// - Skips draw-capable sports (a negative home delta does not imply the away side rose).
    /// - Uses `.sinceLastVisit` when `priorHomeProbability` is recorded in the visit ledger,
    ///   and `.sincePregame` ONLY when `event.prematchOdds` carries a reading pinned at the
    ///   start of the game (`PREMATCH_PRIOR_SQL` along Kalshi → Polymarket → sportsbooks).
    /// - Never falls back to `event.openingOdds` (the first/running stored sportsbook column
    ///   before any pregame pin) — with neither a last-visit reading nor `prematchOdds`, returns nil.
    /// - Attributes a negative home delta to the away team ONLY when the away reading is
    ///   present on `currentOddsForCard` and verified (`!currentAwayIsWithheld`).
    nonisolated static func movedEventSummary(
        for event: FeedEventData,
        awayVerified: Bool,
        priorHomeProbability: Double?
    ) -> (points: Int, summary: String)? {
        guard !DrawPricedWinner.sportPricesADraw(event.sport) else { return nil }
        guard let cardOdds = CompactGameCard12616.currentOddsForCard(event),
              let currentHome = cardOdds.homeProbability else {
            return nil
        }

        let baseHome: Double
        let timeframe: MyStuffVisitLedger295A.Timeframe
        if let prior = priorHomeProbability {
            baseHome = prior
            timeframe = .sinceLastVisit
        } else if let prematchHome = event.prematchOdds?.homeProbability {
            baseHome = prematchHome
            timeframe = .sincePregame
        } else {
            return nil
        }

        let delta = currentHome - baseHome
        let short = TeamShortName.shortPair(away: event.awayTeam, home: event.homeTeam, sportKey: event.sport)

        if delta >= 0 {
            guard let move = MyStuffVisitLedger295A.formatPointMove(deltaProbability: delta, timeframe: timeframe),
                  move.points >= 4 else {
                return nil
            }
            return (move.points, "\(short.home) \(move.text.lowercased())")
        }

        let currentAwayIsWithheld = cardOdds.awayProbability == nil
            || (DrawPricedWinner.sportPricesADraw(event.sport) && !awayVerified)
        guard !currentAwayIsWithheld, cardOdds.awayProbability != nil else {
            return nil
        }
        guard let awayMove = MyStuffVisitLedger295A.formatPointMove(deltaProbability: -delta, timeframe: timeframe),
              awayMove.points >= 4 else {
            return nil
        }
        return (awayMove.points, "\(short.away) \(awayMove.text.lowercased())")
    }

    /// Removes all model-written narrative fields (`reason`, `headline`, `contextSummary`, `hookDescription`)
    /// and bounds "From Discover" to 2–3 cards.
    static func stripModelWrittenText(_ items: [FeedItem], limit: Int = 3) -> [FeedItem] {
        var cleaned: [FeedItem] = []
        for raw in items {
            if cleaned.count >= limit { break }
            var futures = raw.futures
            futures?.hookDescription = nil
            var event = raw.event
            if event != nil {
                // Keep structured game data only; omit LLM/editorial narrative sentences.
                event = FeedEventData(
                    id: event!.id,
                    externalId: event!.externalId,
                    sport: event!.sport,
                    sportName: event!.sportName,
                    homeTeam: event!.homeTeam,
                    awayTeam: event!.awayTeam,
                    commenceTime: event!.commenceTime,
                    startIsTbd: event!.startIsTbd,
                    status: event!.status,
                    homeScore: event!.homeScore,
                    awayScore: event!.awayScore,
                    scoreSourceUnavailable: event!.scoreSourceUnavailable,
                    blendFoldRevision: event!.blendFoldRevision,
                    heroProbabilitySource: event!.heroProbabilitySource,
                    heroProbabilityObservedAt: event!.heroProbabilityObservedAt,
                    currentOdds: event!.currentOdds,
                    openingOdds: event!.openingOdds,
                    prematchOdds: event!.prematchOdds,
                    pregameProjection: event!.pregameProjection,
                    finalScorePeriod: event!.finalScorePeriod,
                    highlight: nil,
                    homeTeamData: event!.homeTeamData,
                    awayTeamData: event!.awayTeamData,
                    metadata: event!.metadata,
                    espn: event!.espn,
                    ei: nil,
                    pulse: nil,
                    winProbabilitySources: event!.winProbabilitySources,
                    confidenceTier: event!.confidenceTier,
                    confidenceScore: event!.confidenceScore,
                    homeImageUrl: event!.homeImageUrl,
                    awayImageUrl: event!.awayImageUrl,
                    homeFlagUrl: event!.homeFlagUrl,
                    awayFlagUrl: event!.awayFlagUrl,
                    endedAt: event!.endedAt,
                    discoverMarqueeFinal: event!.discoverMarqueeFinal,
                    venueClosedNoWinner: event!.venueClosedNoWinner,
                    sourceMark: event!.sourceMark,
                    awaySourceMark: event!.awaySourceMark,
                    pregameSourceMark: event!.pregameSourceMark,
                    awayPregameSourceMark: event!.awayPregameSourceMark,
                    heroProbability: event!.heroProbability,
                    heroProbabilityAway: event!.heroProbabilityAway
                )
            }
            guard event != nil || futures != nil else { continue }
            cleaned.append(
                FeedItem(
                    type: raw.type,
                    score: raw.score,
                    reason: nil,
                    headline: nil,
                    contextSummary: nil,
                    event: event,
                    futures: futures,
                    tournament: nil,
                    concept: nil,
                    bundle: nil,
                    personalized: raw.personalized,
                    baseScore: raw.baseScore,
                    multiplier: raw.multiplier,
                    personalizationReasons: nil
                )
            )
        }
        return cleaned
    }

    private struct RefreshAccumulator295A {
        let priorSnapshot: [String: Double]
        var seenEventIds: Set<Int> = []
        var collectedEvents: [(event: FeedEventData, awayVerified: Bool)] = []
        var seenMarketKeys: Set<String> = []
        var collectedMarkets: [MyStuffMarketItem295A] = []
        var newReadings: [String: Double] = [:]

        mutating func appendEvent(_ ev: FeedEventData, awayVerified: Bool = false) {
            guard seenEventIds.insert(ev.id).inserted else { return }
            let sanitized = MyStuffLandingViewModel295A.stripEventNarrative(ev)
            collectedEvents.append((sanitized, awayVerified))
            if EventState.canStillBeGraded(sanitized.status, commenceTime: sanitized.commenceTime?.asDate),
               let hp = CompactGameCard12616.currentOddsForCard(sanitized)?.homeProbability {
                newReadings["event:\(sanitized.id)"] = hp
            }
        }

        mutating func appendMarket(_ m: MyStuffMarketItem295A) {
            guard seenMarketKeys.insert(m.id).inserted else { return }
            collectedMarkets.append(m)
            newReadings["market:\(m.id)"] = m.probability
        }

        mutating func mergePack(_ pack: HydratedSubjectPack) {
            for (ev, verified) in pack.events {
                appendEvent(ev, awayVerified: verified)
            }
            for rawMarket in pack.markets {
                let prior = priorSnapshot["market:\(rawMarket.id)"]
                var item = rawMarket
                if let prior,
                   let move = MyStuffVisitLedger295A.formatPointMove(
                       deltaProbability: rawMarket.probability - prior,
                       timeframe: .sinceLastVisit
                   ) {
                    item = MyStuffMarketItem295A(
                        id: rawMarket.id,
                        marketId: rawMarket.marketId,
                        marketTitle: rawMarket.marketTitle,
                        outcomeLabel: rawMarket.outcomeLabel,
                        subjectName: rawMarket.subjectName,
                        logoUrl: rawMarket.logoUrl,
                        primaryColor: rawMarket.primaryColor,
                        probability: rawMarket.probability,
                        changePoints: move.points,
                        movementNote: move.text,
                        sourceMark: rawMarket.sourceMark,
                        isTeamSubject: rawMarket.isTeamSubject,
                        twoOutcomeRows: rawMarket.twoOutcomeRows,
                        renderedPercent: rawMarket.renderedPercent
                    )
                }
                appendMarket(item)
            }
        }

        mutating func mergeBaseline(
            savedPins: [SavedPin],
            pinContent: [SavedPin: SavedPinContent],
            signedInItems: [FeedItem],
            signedInTeamFutures: TeamFuturesResponse?
        ) {
            // #14337 — saved pins render in the dedicated fixed-height `Pinned`
            // section from frame 1, so pin detail loads never mutate or reorder
            // `Live now`, `Next for you`, or `Moved` after draw.
            _ = savedPins
            _ = pinContent

            for item in signedInItems {
                if item.type == "event", let ev = item.event {
                    appendEvent(ev)
                } else if item.type == "futures", let f = item.futures,
                          let top = (f.matchedOutcomes?.first.map { ($0.name, $0.probability, $0.movement) })
                            ?? (f.topOutcomes?.first.map { ($0.name, $0.probability, $0.movement) }),
                          let prob = top.1 {
                    let twoPair = TwoOutcomePairDisplay15205.pair(for: f)?.rows ?? []
                    let key = "\(f.id):\(top.0.lowercased())"
                    let prior = priorSnapshot["market:\(key)"]
                    let move = prior != nil
                        ? MyStuffVisitLedger295A.formatPointMove(deltaProbability: prob - prior!, timeframe: .sinceLastVisit)
                        : top.2.flatMap { MyStuffVisitLedger295A.formatPointMove(deltaProbability: $0, timeframe: .last24Hours) }
                    appendMarket(
                        MyStuffMarketItem295A(
                            id: key,
                            marketId: f.id,
                            marketTitle: f.name,
                            outcomeLabel: top.0,
                            subjectName: nil,
                            logoUrl: nil,
                            primaryColor: nil,
                            probability: prob,
                            changePoints: move?.points,
                            movementNote: move?.text,
                            sourceMark: f.sourceMark,
                            twoOutcomeRows: twoPair,
                            renderedPercent: MyStuffLandingViewModel295A.servedPercent16327(
                                name: top.0, probability: prob, in: f.topOutcomes
                            )
                        )
                    )
                }
            }

            if let tf = signedInTeamFutures {
                for item in tf.items.prefix(12) {
                    guard let prob = item.probability, prob > 0 else { continue }
                    let key = "\(item.marketId):\(item.outcomeName.lowercased())"
                    let prior = priorSnapshot["market:\(key)"]
                    let move = prior != nil
                        ? MyStuffVisitLedger295A.formatPointMove(deltaProbability: prob - prior!, timeframe: .sinceLastVisit)
                        : nil
                    appendMarket(
                        MyStuffMarketItem295A(
                            id: key,
                            marketId: item.marketId,
                            marketTitle: MyStuffLandingViewModel295A.cleanMarketTitle(item.marketName),
                            outcomeLabel: item.outcomeName,
                            subjectName: item.matchedTeam?.name,
                            logoUrl: item.matchedTeam?.logoSmall,
                            primaryColor: item.matchedTeam?.primaryColor,
                            probability: prob,
                            changePoints: move?.points,
                            movementNote: move?.text,
                            sourceMark: item.sourceMark,
                            isTeamSubject: item.matchedTeam != nil
                        )
                    )
                }
            }
        }
    }

    private struct PartitionedSections295A {
        let live: [(event: FeedEventData, awayVerified: Bool)]
        let nextEvents: [(event: FeedEventData, awayVerified: Bool)]
        let nextMarkets: [MyStuffMarketItem295A]
        let moved: [MyStuffMovedEntry295A]
        let discover: [FeedItem]
        let allEventsByID: [Int: (event: FeedEventData, awayVerified: Bool)]
        let allMarketsByID: [String: MyStuffMarketItem295A]

        var hasFollowedContent: Bool {
            !live.isEmpty || !nextEvents.isEmpty || !nextMarkets.isEmpty || !moved.isEmpty
        }

        var hasAnyContent: Bool {
            hasFollowedContent || !discover.isEmpty
        }
    }

    nonisolated static func isSubjectCoveredBySignedInTeamFeed(_ subject: FollowedSubject295A) -> Bool {
        guard subject.kind == .team,
              let teamId = subject.teamId, teamId > 0,
              let sportKey = subject.sportKey?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
              !sportKey.isEmpty else {
            return false
        }
        return serverCoveredMyStuffSportKeys.contains(sportKey)
    }

    nonisolated static func prioritizeSubjectsForHydration(_ subjects: [FollowedSubject295A]) -> [FollowedSubject295A] {
        var teams: [FollowedSubject295A] = []
        var others: [FollowedSubject295A] = []
        for subject in subjects {
            if subject.kind == .team {
                teams.append(subject)
            } else {
                others.append(subject)
            }
        }
        return teams + others
    }

    nonisolated static func eventMatchesFollowedTeam(_ ev: FeedEventData, subject: FollowedSubject295A) -> Bool {
        guard subject.kind == .team else { return false }
        if let homeSide = FollowedSubject295A.teamFromEventSide(event: ev, isHome: true), subject.matches(homeSide) {
            return true
        }
        if let awaySide = FollowedSubject295A.teamFromEventSide(event: ev, isHome: false), subject.matches(awaySide) {
            return true
        }
        return false
    }

    nonisolated static func sortLiveEvents(
        _ events: [(event: FeedEventData, awayVerified: Bool)]
    ) -> [(event: FeedEventData, awayVerified: Bool)] {
        events.sorted { lhs, rhs in
            let lhsLive = lhs.event.status == "live"
            let rhsLive = rhs.event.status == "live"
            if lhsLive != rhsLive {
                return lhsLive
            }
            let lhsDate = lhs.event.commenceTime?.asDate ?? .distantPast
            let rhsDate = rhs.event.commenceTime?.asDate ?? .distantPast
            if lhsDate != rhsDate {
                return lhsDate > rhsDate
            }
            return lhs.event.id < rhs.event.id
        }
    }

    private static func buildPartitionedSections(
        from acc: RefreshAccumulator295A,
        discoverFeed: FeedResponse?,
        followedSubjects: [FollowedSubject295A] = [],
        savedPins: [SavedPin] = [],
        now: Date = Date()
    ) -> PartitionedSections295A {
        // Merge any followed-team events returned on Discover if they missed team hydration / my-teams
        // feed so a followed live game can never sink into "From Discover" (#14107).
        var workingEvents = acc.collectedEvents
        var seenEventIds = Set(workingEvents.map(\.event.id))
        let supportedSubjects = followedSubjects.filter(FollowSupportPolicy14244.isSupportedForMyStuff)
        let followedTeams = supportedSubjects.filter { $0.kind == .team }
        if !followedTeams.isEmpty {
            for item in discoverFeed?.items ?? [] {
                guard let ev = item.event,
                      !seenEventIds.contains(ev.id),
                      followedTeams.contains(where: { Self.eventMatchesFollowedTeam(ev, subject: $0) }) else {
                    continue
                }
                seenEventIds.insert(ev.id)
                workingEvents.append((Self.stripEventNarrative(ev), false))
            }
        }

        // Exclude aged-out result-less `suspended` rows (>6h past start without authority stoppage
        // or venue closure) across all My Stuff landing sections (Alex ruling A on #14107).
        let activeEvents = workingEvents.filter { pair in
            !EventState.isAgedOutSuspendedWithoutResult(of: pair.event, now: now)
        }

        // 1. Live now — genuinely live games strictly ahead of paused (<6h suspended) rows.
        let live = sortLiveEvents(
            activeEvents.filter { pair in EventState.section(of: pair.event, now: now) == .live }
        )

        // 2. Next for you (upcoming games chronologically ascending + top active followed markets;
        // exclude overdue `scheduled` games beyond the app's #10094 grace window while keeping
        // games that just started and have not yet flipped to `live`).
        let upcomingSorted = activeEvents
            .filter { pair in
                EventState.section(of: pair.event, now: now) == .upcoming
                    && !FeedLifecycle.scheduledKickoffHasLapsed(pair.event, now: now)
            }
            .sorted { lhs, rhs in
                switch (lhs.event.commenceTime?.asDate, rhs.event.commenceTime?.asDate) {
                case let (l?, r?): return l < r
                case (_?, nil): return true
                case (nil, _?): return false
                case (nil, nil): return lhs.event.id < rhs.event.id
                }
            }

        // 3. Moved since your last visit (events & markets with notable movement + recent finals)
        var moved: [MyStuffMovedEntry295A] = []

        for pair in upcomingSorted {
            let ev = pair.event
            let prior = acc.priorSnapshot["event:\(ev.id)"]
            if let eventMove = Self.movedEventSummary(
                for: ev,
                awayVerified: pair.awayVerified,
                priorHomeProbability: prior
            ) {
                moved.append(
                    MyStuffMovedEntry295A(
                        id: "moved-event-\(ev.id)",
                        movementSummary: eventMove.summary,
                        magnitudePoints: eventMove.points,
                        payload: .event(ev, awayVerified: pair.awayVerified)
                    )
                )
            }
        }

        let recentFinals = activeEvents
            .filter { pair in EventState.section(of: pair.event, now: now) == .finished }
            .sorted { lhs, rhs in
                (lhs.event.commenceTime?.asDate ?? .distantPast) > (rhs.event.commenceTime?.asDate ?? .distantPast)
            }
            .prefix(2)

        for pair in recentFinals {
            moved.append(
                MyStuffMovedEntry295A(
                    id: "moved-final-\(pair.event.id)",
                    movementSummary: "Finished",
                    magnitudePoints: 0,
                    isFinishedResult: true,
                    payload: .event(pair.event, awayVerified: pair.awayVerified)
                )
            )
        }

        var unmovedMarkets: [MyStuffMarketItem295A] = []
        for market in acc.collectedMarkets {
            if let note = market.movementNote, let pts = market.changePoints, pts >= 2 {
                moved.append(
                    MyStuffMovedEntry295A(
                        id: "moved-market-\(market.id)",
                        movementSummary: note,
                        magnitudePoints: pts,
                        payload: .market(market)
                    )
                )
            } else {
                unmovedMarkets.append(market)
            }
        }

        moved.sort { lhs, rhs in
            if lhs.isFinishedResult != rhs.isFinishedResult {
                return !lhs.isFinishedResult
            }
            return lhs.magnitudePoints > rhs.magnitudePoints
        }
        let boundedMoved = Array(moved.prefix(6))

        let movedEventIds = Set(boundedMoved.compactMap { entry -> Int? in
            if case .event(let ev, _) = entry.payload { return ev.id }
            return nil
        })

        let nextFilteredEvents = upcomingSorted.filter { !movedEventIds.contains($0.event.id) }
        let boundedNextEvents = Array(nextFilteredEvents.prefix(8))
        let boundedNextMarkets = Array(unmovedMarkets.prefix(6))

        // 4. From Discover (2–3 cards not already shown above or pinned, zero model-written text)
        let pinnedEventIds = Set(savedPins.filter { $0.type == "event" }.map(\.value))
        let pinnedMarketIds = Set(savedPins.filter { $0.type == "future" }.map(\.value))
        let shownEventIds = Set(live.map(\.event.id) + boundedNextEvents.map(\.event.id))
            .union(movedEventIds)
            .union(pinnedEventIds)
        let shownMarketIds = Set(boundedNextMarkets.map(\.marketId) + boundedMoved.compactMap { entry -> Int? in
            if case .market(let m) = entry.payload { return m.marketId }
            return nil
        })
        .union(pinnedMarketIds)

        let rawDiscover = (discoverFeed?.items ?? []).filter { item in
            if let ev = item.event {
                return !shownEventIds.contains(ev.id)
            }
            if let f = item.futures {
                return !shownMarketIds.contains(f.id)
            }
            return false
        }

        var allEventsByID: [Int: (event: FeedEventData, awayVerified: Bool)] = [:]
        for pair in workingEvents where allEventsByID[pair.event.id] == nil {
            allEventsByID[pair.event.id] = pair
        }
        for item in discoverFeed?.items ?? [] {
            if let ev = item.event, allEventsByID[ev.id] == nil {
                allEventsByID[ev.id] = (Self.stripEventNarrative(ev), false)
            }
        }
        var allMarketsByID: [String: MyStuffMarketItem295A] = [:]
        for market in acc.collectedMarkets where allMarketsByID[market.id] == nil {
            allMarketsByID[market.id] = market
        }

        let cleanedDiscover = Self.stripModelWrittenText(rawDiscover, limit: 3)
        return PartitionedSections295A(
            live: live,
            nextEvents: boundedNextEvents,
            nextMarkets: boundedNextMarkets,
            moved: boundedMoved,
            discover: cleanedDiscover,
            allEventsByID: allEventsByID,
            allMarketsByID: allMarketsByID
        )
    }

    func refresh(
        followedSubjects: [FollowedSubject295A],
        savedPins: [SavedPin],
        pinContent: [SavedPin: SavedPinContent],
        signedInItems: [FeedItem],
        signedInTeamFutures: TeamFuturesResponse?,
        signedInTeamFeedFailed: Bool = false,
        signedInTeamFuturesFailed: Bool = false,
        signedInTeamFuturesLoading: Bool = false,
        authLoading: Bool = false,
        signedInTeamFeedLoading: Bool = false,
        signedInFeedLoaded: Bool = false,
        userInitiated: Bool = false
    ) async {
        guard !isPreloaded, !Task.isCancelled else { return }
        let followedSubjects = followedSubjects.filter(FollowSupportPolicy14244.isSupportedForMyStuff)

        refreshGeneration &+= 1
        let generation = refreshGeneration

        teamFuturesRetrying = signedInTeamFuturesLoading && signedInTeamFutures == nil
        if signedInTeamFutures != nil {
            teamFuturesFailed = false
        } else if signedInTeamFuturesFailed {
            teamFuturesFailed = true
        }

        if !hasRotatedSession {
            MyStuffVisitLedger295A.rotateSessionIfNeeded(defaults: defaults)
            hasRotatedSession = true
        }

        if liveEvents.isEmpty && nextEvents.isEmpty && nextMarkets.isEmpty && movedEntries.isEmpty {
            loading = true
        }

        let hadExistingSections = !liveEvents.isEmpty
            || !nextEvents.isEmpty
            || !nextMarkets.isEmpty
            || !movedEntries.isEmpty
            || !discoverItems.isEmpty

        let priorSnapshot = MyStuffVisitLedger295A.loadPreviousSnapshot(defaults: defaults)
        let subjectsToHydrate: [FollowedSubject295A]
        if signedInFeedLoaded {
            // `GET /api/feed?my_teams_only=true` already loads -72h..+7d + live events
            // for Tier 1+2 followed teams with a server teamId; hydrate remaining subjects
            // without a brittle 8-item cutoff (#14107).
            subjectsToHydrate = Self.prioritizeSubjectsForHydration(
                followedSubjects.filter { !Self.isSubjectCoveredBySignedInTeamFeed($0) }
            )
        } else {
            subjectsToHydrate = Self.prioritizeSubjectsForHydration(followedSubjects)
        }
        // #14337 — never insert a temporary inline spinner banner above already-drawn cards.
        hydratingRemainingCount = 0

        var baselineAcc = RefreshAccumulator295A(priorSnapshot: priorSnapshot)
        baselineAcc.mergeBaseline(
            savedPins: savedPins,
            pinContent: pinContent,
            signedInItems: signedInItems,
            signedInTeamFutures: signedInTeamFutures
        )
        let now = nowProvider
        let baselinePartition = Self.buildPartitionedSections(
            from: baselineAcc,
            discoverFeed: nil,
            followedSubjects: followedSubjects,
            savedPins: savedPins,
            now: now()
        )

        let feedFetcher = self.discoverFetcher
        var discoverFeed: FeedResponse?
        var discoverFailed = false
        var completedPacks: [Int: HydratedSubjectPack] = [:]

        if let customBatchHydrator {
            async let hydratedSubjectsTask = customBatchHydrator(subjectsToHydrate)
            async let discoverFeedResultTask: (FeedResponse?, Bool) = {
                do {
                    return (try await feedFetcher(), false)
                } catch {
                    if DiscoverViewModel.isCancellation(error) || Task.isCancelled {
                        return (nil, false)
                    }
                    return (nil, true)
                }
            }()
            let hydrated = await hydratedSubjectsTask
            for (idx, pack) in hydrated.enumerated() {
                completedPacks[idx] = pack
            }
            (discoverFeed, discoverFailed) = await discoverFeedResultTask
        } else {
            enum StreamEvent: Sendable {
                case subject(Int, HydratedSubjectPack)
                case discover(FeedResponse?, Bool)
                case settleTimeout
            }
            let singleHydrator = self.singleSubjectHydrator
            var nextSubjectIndex = 0
            let maxInFlight = Self.maxConcurrentSubjectHydrations
            var completedSubjectCount = 0
            var discoverDone = false
            var settleTaskAdded = false
            let shouldEnforceSettleBudget = !hadExistingSections && !userInitiated && coldOpenSettleWindow > 0
            let settleWindow = coldOpenSettleWindow

            await withTaskGroup(of: StreamEvent.self) { group in
                func armSettleTimerIfNeeded() {
                    guard shouldEnforceSettleBudget, !settleTaskAdded else { return }
                    settleTaskAdded = true
                    group.addTask {
                        try? await Task.sleep(for: .seconds(settleWindow))
                        return .settleTimeout
                    }
                }

                if baselinePartition.hasAnyContent && shouldEnforceSettleBudget && !subjectsToHydrate.isEmpty {
                    let baselineBackstop = settleWindow >= 0.5 ? max(2.5, settleWindow) : settleWindow * 4
                    group.addTask {
                        try? await Task.sleep(for: .seconds(baselineBackstop))
                        return .settleTimeout
                    }
                }

                group.addTask {
                    do {
                        return .discover(try await feedFetcher(), false)
                    } catch {
                        if DiscoverViewModel.isCancellation(error) || Task.isCancelled {
                            return .discover(nil, false)
                        }
                        return .discover(nil, true)
                    }
                }

                let initialBatch = min(maxInFlight, subjectsToHydrate.count)
                while nextSubjectIndex < initialBatch {
                    let idx = nextSubjectIndex
                    let subject = subjectsToHydrate[idx]
                    nextSubjectIndex += 1
                    group.addTask {
                        .subject(idx, await singleHydrator(subject))
                    }
                }

                for await event in group {
                    switch event {
                    case .discover(let feed, let didFail):
                        discoverFeed = feed
                        discoverFailed = didFail
                        discoverDone = true
                        if let feed, !feed.items.isEmpty {
                            armSettleTimerIfNeeded()
                        }
                    case .subject(let idx, let pack):
                        completedPacks[idx] = pack
                        completedSubjectCount += 1
                        if !pack.events.isEmpty || !pack.markets.isEmpty {
                            armSettleTimerIfNeeded()
                        }
                        if nextSubjectIndex < subjectsToHydrate.count {
                            let nextIdx = nextSubjectIndex
                            let nextSubject = subjectsToHydrate[nextIdx]
                            nextSubjectIndex += 1
                            group.addTask {
                                .subject(nextIdx, await singleHydrator(nextSubject))
                            }
                        }
                    case .settleTimeout:
                        group.cancelAll()
                    }

                    if case .settleTimeout = event {
                        break
                    }
                    if discoverDone && completedSubjectCount >= subjectsToHydrate.count {
                        if settleTaskAdded {
                            group.cancelAll()
                        }
                        break
                    }
                }
            }
        }

        guard !Task.isCancelled, generation == refreshGeneration else { return }

        // #16704: a followed subject keeps what a failed read couldn't bring: a game for a few minutes
        // after it was last read, by the league's answer or on its own.
        let readAt = now()
        var keptPacks: [Int: HydratedSubjectPack] = [:]
        for idx in subjectsToHydrate.indices {
            guard var pack = completedPacks[idx], !pack.hasItsGames || !pack.hasItsMarkets else { continue }
            let id = subjectsToHydrate[idx].id
            if !pack.hasItsGames, let last = lastGames[id] {
                pack.events = last.pack.events.filter { game in
                    let ownRead = freshLeagueGames[game.event.id]?.readAt ?? last.readAt
                    return readAt.timeIntervalSince(max(last.readAt, ownRead)) < Self.leagueAnswerMaxAge
                }
            }
            if !pack.hasItsMarkets, let last = lastMarkets[id],
               readAt.timeIntervalSince(last.readAt) < Self.leagueAnswerMaxAge {
                pack.markets = last.pack.markets
            }
            keptPacks[idx] = pack
        }
        // A league's games come from a copy, so they are read again as they stand now: all of them when
        // the reader asked, the live ones on a background refresh. The first draw doesn't wait for this.
        let leagueIndices = subjectsToHydrate.indices.filter { subjectsToHydrate[$0].kind == .league }
        var gamesReadNow: Set<Int> = []
        if userInitiated || hadExistingSections {
            gamesReadNow = await readLeagueGamesFresh(
                leagueIndices.flatMap { (keptPacks[$0] ?? completedPacks[$0])?.events.map { $0.event } ?? [] },
                onlyLive: !userInitiated
            )
            guard !Task.isCancelled, generation == refreshGeneration else { return }
        }
        for idx in leagueIndices {
            completedPacks[idx] = completedPacks[idx].map { withFreshGames($0) }
            guard let kept = keptPacks[idx].map({ withFreshGames($0) }) else { continue }
            keptPacks[idx] = kept
            // Kept games that were just read on their own are news, even when no league's answer came.
            if kept.events.contains(where: { gamesReadNow.contains($0.event.id) }) {
                completedPacks[idx]?.events = kept.events
            }
        }

        hydratingRemainingCount = 0

        var finalAcc = baselineAcc
        var anyHydrationFailed = false
        for idx in 0..<subjectsToHydrate.count {
            if let pack = completedPacks[idx] {
                if pack.didFail { anyHydrationFailed = true }
                finalAcc.mergePack(pack)
            }
        }

        var finalPartition = Self.buildPartitionedSections(
            from: finalAcc,
            discoverFeed: discoverFeed,
            followedSubjects: followedSubjects,
            savedPins: savedPins,
            now: now()
        )
        let newFollowedSectionsEmpty = !finalPartition.hasFollowedContent
        for idx in subjectsToHydrate.indices {
            guard let pack = completedPacks[idx] else { continue }
            if pack.hasItsGames { lastGames[subjectsToHydrate[idx].id] = (pack, readAt) }
            if pack.hasItsMarkets { lastMarkets[subjectsToHydrate[idx].id] = (pack, readAt) }
            if let kept = keptPacks[idx] { finalAcc.mergePack(kept) }
        }
        // When nothing at all came, the page keeps what it has and says so, below. Otherwise it is
        // drawn again, and the kept games and markets have to be in it.
        let canSurfaceLoadError = !authLoading && !signedInTeamFeedLoading
        if !keptPacks.isEmpty, !(newFollowedSectionsEmpty && canSurfaceLoadError) {
            finalPartition = Self.buildPartitionedSections(
                from: finalAcc,
                discoverFeed: discoverFeed,
                followedSubjects: followedSubjects,
                savedPins: savedPins,
                now: now()
            )
        }
        MyStuffVisitLedger295A.recordObservedReadings(finalAcc.newReadings, defaults: defaults)
        let teamFuturesDidFail = signedInTeamFuturesFailed && signedInTeamFutures == nil
        teamFuturesFailed = teamFuturesDidFail
        teamFuturesRetrying = signedInTeamFuturesLoading && signedInTeamFutures == nil

        if canSurfaceLoadError
            && (anyHydrationFailed || discoverFailed || signedInTeamFeedFailed)
            && newFollowedSectionsEmpty
            && finalPartition.discover.isEmpty {
            if !hadExistingSections {
                _ = sectionStabilityGuard.admit([.loadErrorBanner])
            }
            loadFailed = true
            loading = false
            hasSettledInitialLoad = true
            return
        }

        if canSurfaceLoadError
            && (anyHydrationFailed || signedInTeamFeedFailed)
            && newFollowedSectionsEmpty
            && (!subjectsToHydrate.isEmpty || signedInTeamFeedFailed) {
            if !hadExistingSections {
                var errorSlots: Set<MyStuffSectionSlot14337> = [.loadErrorBanner]
                if !finalPartition.discover.isEmpty {
                    errorSlots.insert(.fromDiscover)
                }
                let admitted = sectionStabilityGuard.admit(errorSlots)
                if admitted.contains(.fromDiscover) || sectionStabilityGuard.committedSections.contains(.fromDiscover) {
                    discoverItems = finalPartition.discover
                }
            }
            loadFailed = true
            loading = false
            hasSettledInitialLoad = true
            return
        }

        var candidateSlots: Set<MyStuffSectionSlot14337> = []
        if teamFuturesDidFail { candidateSlots.insert(.teamFuturesBanner) }
        if !finalPartition.live.isEmpty { candidateSlots.insert(.liveNow) }
        if !finalPartition.nextEvents.isEmpty || !finalPartition.nextMarkets.isEmpty {
            candidateSlots.insert(.nextForYou)
        }
        if !finalPartition.moved.isEmpty { candidateSlots.insert(.moved) }
        if !finalPartition.discover.isEmpty { candidateSlots.insert(.fromDiscover) }

        if userInitiated {
            // Reader-initiated rebuild (pull-to-refresh, tab return, or follow/pin edit)
            // re-admits all sections in natural top-to-bottom order (#14337).
            committedPinnedPins = savedPins
            sectionStabilityGuard.resetForFreshPresentation()
            var rebuildSlots = candidateSlots
            if hasChecklistBannerForNextRebuild { rebuildSlots.insert(.checklistBanner) }
            if hasTopStripForNextRebuild || !followedSubjects.isEmpty || !savedPins.isEmpty {
                rebuildSlots.insert(.topStrip)
            }
            if !savedPins.isEmpty { rebuildSlots.insert(.pinned) }
            _ = sectionStabilityGuard.admit(rebuildSlots)

            loadFailed = false
            liveEvents = finalPartition.live
            nextEvents = finalPartition.nextEvents
            nextMarkets = finalPartition.nextMarkets
            movedEntries = finalPartition.moved
            if !discoverFailed || discoverItems.isEmpty {
                discoverItems = finalPartition.discover
            }
            loading = false
            hasSettledInitialLoad = true
            return
        }

        if !userInitiated && hadExistingSections {
            // #14363: background / periodic 15-second feed refreshes update already-drawn
            // rows in place without adding, removing, or shifting any section header, and
            // append newly discovered followed games only to the very end of the lowest drawn section.
            liveEvents = liveEvents.map { finalPartition.allEventsByID[$0.event.id] ?? $0 }
            nextEvents = nextEvents.map { finalPartition.allEventsByID[$0.event.id] ?? $0 }
            nextMarkets = nextMarkets.map { finalPartition.allMarketsByID[$0.id] ?? $0 }
            movedEntries = movedEntries.map { entry in
                switch entry.payload {
                case .event(let ev, let awayVerified):
                    if let updated = finalPartition.allEventsByID[ev.id] {
                        return MyStuffMovedEntry295A(
                            id: entry.id,
                            movementSummary: EventState.section(of: updated.event, now: now()) == .live ? "Live" : (EventState.section(of: updated.event, now: now()) == .finished ? "Finished" : entry.movementSummary),
                            magnitudePoints: entry.magnitudePoints,
                            isFinishedResult: EventState.section(of: updated.event, now: now()) == .finished ? true : entry.isFinishedResult,
                            payload: .event(updated.event, awayVerified: updated.awayVerified)
                        )
                    }
                    return MyStuffMovedEntry295A(
                        id: entry.id,
                        movementSummary: entry.movementSummary,
                        magnitudePoints: entry.magnitudePoints,
                        isFinishedResult: entry.isFinishedResult,
                        payload: .event(ev, awayVerified: awayVerified)
                    )
                case .market(let market):
                    let updated = finalPartition.allMarketsByID[market.id] ?? market
                    return MyStuffMovedEntry295A(
                        id: entry.id,
                        movementSummary: updated.movementNote ?? entry.movementSummary,
                        magnitudePoints: updated.changePoints ?? entry.magnitudePoints,
                        isFinishedResult: entry.isFinishedResult,
                        payload: .market(updated)
                    )
                }
            }
            discoverItems = discoverItems.map { item in
                guard item.type == "event",
                      let ev = item.event,
                      let updated = finalPartition.allEventsByID[ev.id] else {
                    return item
                }
                return Self.replacingEvent(updated.event, in: item)
            }

            var drawnEventIDs = Set(
                liveEvents.map(\.event.id)
                    + nextEvents.map(\.event.id)
                    + movedEntries.compactMap { entry -> Int? in
                        if case .event(let ev, _) = entry.payload { return ev.id }
                        return nil
                    }
                    + discoverItems.compactMap { $0.event?.id }
            )
            let newGames = (finalPartition.live + finalPartition.nextEvents).filter {
                drawnEventIDs.insert($0.event.id).inserted
            }
            if !newGames.isEmpty {
                if !discoverItems.isEmpty {
                    for pair in newGames {
                        discoverItems.append(Self.makeDiscoverEventItem(pair.event))
                    }
                } else if !movedEntries.isEmpty {
                    for pair in newGames {
                        movedEntries.append(
                            MyStuffMovedEntry295A(
                                id: "preserved-\(pair.event.id)",
                                movementSummary: EventState.section(of: pair.event, now: now()) == .live ? "Live" : "Upcoming",
                                magnitudePoints: 0,
                                payload: .event(pair.event, awayVerified: pair.awayVerified)
                            )
                        )
                    }
                } else if !nextEvents.isEmpty && nextMarkets.isEmpty {
                    nextEvents.append(contentsOf: newGames)
                } else if !liveEvents.isEmpty && nextEvents.isEmpty && nextMarkets.isEmpty {
                    liveEvents.append(contentsOf: newGames)
                }
            }

            loadFailed = false
            loading = false
            hasSettledInitialLoad = true
            return
        }

        let admitted = sectionStabilityGuard.admit(candidateSlots)
        let allowLive = admitted.contains(.liveNow) || sectionStabilityGuard.committedSections.contains(.liveNow)
        let allowNext = admitted.contains(.nextForYou) || sectionStabilityGuard.committedSections.contains(.nextForYou)
        let allowMoved = admitted.contains(.moved) || sectionStabilityGuard.committedSections.contains(.moved)
        let allowDiscover = admitted.contains(.fromDiscover) || sectionStabilityGuard.committedSections.contains(.fromDiscover)

        loadFailed = false

        let unplacedLive: [(event: FeedEventData, awayVerified: Bool)]
        if allowLive {
            liveEvents = finalPartition.live
            unplacedLive = []
        } else {
            liveEvents = []
            unplacedLive = finalPartition.live
        }

        if allowNext {
            // Keep already-drawn upcoming games at their current row indices even if they
            // transition to `live` while `Live now` is suppressed above already-drawn content.
            // Never drop a live game when `Live now` cannot be inserted above (#14337).
            let freshNextByID = Dictionary(
                finalPartition.nextEvents.map { ($0.event.id, $0) },
                uniquingKeysWith: { first, _ in first }
            )
            let freshLiveByID = Dictionary(
                unplacedLive.map { ($0.event.id, $0) },
                uniquingKeysWith: { first, _ in first }
            )
            var updatedNext: [(event: FeedEventData, awayVerified: Bool)] = []
            var placedIDs = Set<Int>()
            for existing in nextEvents {
                if let livePair = freshLiveByID[existing.event.id], placedIDs.insert(livePair.event.id).inserted {
                    updatedNext.append(livePair)
                } else if let nextPair = freshNextByID[existing.event.id], placedIDs.insert(nextPair.event.id).inserted {
                    updatedNext.append(nextPair)
                }
            }
            for pair in finalPartition.nextEvents where placedIDs.insert(pair.event.id).inserted {
                updatedNext.append(pair)
            }
            for pair in unplacedLive where placedIDs.insert(pair.event.id).inserted {
                updatedNext.append(pair)
            }
            nextEvents = updatedNext
            nextMarkets = finalPartition.nextMarkets
            movedEntries = allowMoved ? finalPartition.moved : []
            if !discoverFailed || discoverItems.isEmpty {
                discoverItems = allowDiscover ? finalPartition.discover : discoverItems
            }
        } else {
            nextEvents = []
            nextMarkets = []
            let unplacedGames = unplacedLive + finalPartition.nextEvents
            if allowMoved {
                var mergedMoved = finalPartition.moved
                var existingMovedEventIDs = Set(mergedMoved.compactMap { entry -> Int? in
                    if case .event(let ev, _) = entry.payload { return ev.id }
                    return nil
                })
                for pair in unplacedGames where existingMovedEventIDs.insert(pair.event.id).inserted {
                    mergedMoved.append(
                        MyStuffMovedEntry295A(
                            id: "preserved-\(pair.event.id)",
                            movementSummary: EventState.section(of: pair.event, now: now()) == .live ? "Live" : "Upcoming",
                            magnitudePoints: 0,
                            payload: .event(pair.event, awayVerified: pair.awayVerified)
                        )
                    )
                }
                movedEntries = mergedMoved
                if !discoverFailed || discoverItems.isEmpty {
                    discoverItems = allowDiscover ? finalPartition.discover : discoverItems
                }
            } else {
                movedEntries = []
                let baseDiscover: [FeedItem]
                if !discoverFailed && allowDiscover {
                    baseDiscover = finalPartition.discover
                } else {
                    baseDiscover = discoverItems
                }
                if !unplacedGames.isEmpty {
                    var mergedDiscover = baseDiscover
                    var existingDiscoverIDs = Set(mergedDiscover.compactMap { $0.event?.id })
                    for pair in unplacedGames where existingDiscoverIDs.insert(pair.event.id).inserted {
                        mergedDiscover.append(Self.makeDiscoverEventItem(pair.event))
                    }
                    _ = sectionStabilityGuard.admit([.fromDiscover])
                    discoverItems = mergedDiscover
                } else if !discoverFailed || discoverItems.isEmpty {
                    discoverItems = allowDiscover ? finalPartition.discover : discoverItems
                }
            }
        }
        loading = false
        hasSettledInitialLoad = true
    }

    // MARK: - A followed league's games, read fresh (#16704)

    /// Reads games as they stand now, past the league's copies on the phone and on the server, and says
    /// which ones answered. A read that fails, or takes longer than five seconds, changes nothing.
    private func readLeagueGamesFresh(_ games: [FeedEventData], onlyLive: Bool) async -> Set<Int> {
        let now = nowProvider()
        var answered: Set<Int> = []
        let wanted = games.filter { game in
            let stage = Self.stage(freshest(game), now: now)
            return onlyLive ? stage == 1 : stage < 2
        }.map(\.id)
        for start in stride(from: 0, to: wanted.count, by: 50) {
            let ids = Array(wanted[start..<min(start + 50, wanted.count)])
            guard let answer = await Self.freshCards(ids, from: freshGameFetcher) else { return answered }
            for item in answer.items {
                guard let game = item.event,
                      ["updated", "withheld"].contains(answer.dispositions[item.id]) else { continue }
                freshLeagueGames[game.id] = (game, now)
                answered.insert(game.id)
            }
        }
        return answered
    }

    nonisolated private static func freshCards(
        _ ids: [Int],
        from fetch: @escaping FreshGameFetcher
    ) async -> DiscoverPriceCards? {
        await withTaskGroup(of: DiscoverPriceCards?.self) { group in
            group.addTask { try? await fetch(ids) }
            group.addTask {
                try? await Task.sleep(for: .seconds(5))
                return nil
            }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
    }

    /// The newer of a league's game and the same game last read fresh. The app doesn't read when the
    /// league's answer was made, so the fresh one stands until that answer can't be the older of the
    /// two, unless the answer has the game further along.
    private func freshest(_ game: FeedEventData) -> FeedEventData {
        let now = nowProvider()
        guard let fresh = freshLeagueGames[game.id],
              now.timeIntervalSince(fresh.readAt) < Self.leagueAnswerMaxAge,
              Self.stage(game, now: now) <= Self.stage(fresh.game, now: now) else { return game }
        return fresh.game
    }

    private func withFreshGames(_ pack: HydratedSubjectPack) -> HydratedSubjectPack {
        var fresh = pack
        fresh.events = pack.events.map { (event: freshest($0.event), awayVerified: $0.awayVerified) }
        return fresh
    }

    /// Coming up, on now, over.
    private static func stage(_ game: FeedEventData, now: Date) -> Int {
        switch EventState.section(of: game, now: now) {
        case .upcoming: return 0
        case .live: return 1
        case .finished: return 2
        }
    }

    private static func makeDiscoverEventItem(_ ev: FeedEventData) -> FeedItem {
        FeedItem(
            type: "event",
            score: 0,
            reason: nil,
            headline: nil,
            contextSummary: nil,
            event: ev,
            futures: nil,
            tournament: nil,
            concept: nil,
            bundle: nil,
            personalized: nil,
            baseScore: nil,
            multiplier: nil,
            personalizationReasons: nil
        )
    }

    private static func replacingEvent(_ updated: FeedEventData, in item: FeedItem) -> FeedItem {
        FeedItem(
            type: item.type,
            score: item.score,
            reason: item.reason,
            headline: item.headline,
            contextSummary: item.contextSummary,
            event: updated,
            futures: item.futures,
            tournament: item.tournament,
            concept: item.concept,
            bundle: item.bundle,
            personalized: item.personalized,
            baseScore: item.baseScore,
            multiplier: item.multiplier,
            personalizationReasons: item.personalizationReasons,
            collection: item.collection,
            pairedMetricSet: item.pairedMetricSet,
            visualForm: item.visualForm
        )
    }

    private static func stripEventNarrative(_ ev: FeedEventData) -> FeedEventData {
        FeedEventData(
            id: ev.id,
            externalId: ev.externalId,
            sport: ev.sport,
            sportName: ev.sportName,
            homeTeam: ev.homeTeam,
            awayTeam: ev.awayTeam,
            commenceTime: ev.commenceTime,
            startIsTbd: ev.startIsTbd,
            status: ev.status,
            homeScore: ev.homeScore,
            awayScore: ev.awayScore,
            scoreSourceUnavailable: ev.scoreSourceUnavailable,
            blendFoldRevision: ev.blendFoldRevision,
            heroProbabilitySource: ev.heroProbabilitySource,
            heroProbabilityObservedAt: ev.heroProbabilityObservedAt,
            currentOdds: ev.currentOdds,
            openingOdds: ev.openingOdds,
            prematchOdds: ev.prematchOdds,
            pregameProjection: ev.pregameProjection,
            finalScorePeriod: ev.finalScorePeriod,
            highlight: nil,
            homeTeamData: ev.homeTeamData,
            awayTeamData: ev.awayTeamData,
            metadata: ev.metadata,
            espn: ev.espn,
            ei: nil,
            pulse: nil,
            winProbabilitySources: ev.winProbabilitySources,
            confidenceTier: ev.confidenceTier,
            confidenceScore: ev.confidenceScore,
            homeImageUrl: ev.homeImageUrl,
            awayImageUrl: ev.awayImageUrl,
            homeFlagUrl: ev.homeFlagUrl,
            awayFlagUrl: ev.awayFlagUrl,
            endedAt: ev.endedAt,
            discoverMarqueeFinal: ev.discoverMarqueeFinal,
            venueClosedNoWinner: ev.venueClosedNoWinner,
            sourceMark: ev.sourceMark,
            awaySourceMark: ev.awaySourceMark,
            pregameSourceMark: ev.pregameSourceMark,
            awayPregameSourceMark: ev.awayPregameSourceMark,
            heroProbability: ev.heroProbability,
            heroProbabilityAway: ev.heroProbabilityAway
        )
    }

    nonisolated private static func fetchFollowedSubjects(
        _ subjects: [FollowedSubject295A]
    ) async -> [HydratedSubjectPack] {
        await withTaskGroup(of: (Int, HydratedSubjectPack).self) { group in
            var nextIdx = 0
            let initial = min(maxConcurrentSubjectHydrations, subjects.count)
            while nextIdx < initial {
                let idx = nextIdx
                let subject = subjects[idx]
                nextIdx += 1
                group.addTask {
                    (idx, await fetchOneSubject(subject))
                }
            }
            var ordered: [(Int, HydratedSubjectPack)] = []
            for await pair in group {
                ordered.append(pair)
                if nextIdx < subjects.count {
                    let idx = nextIdx
                    let subject = subjects[idx]
                    nextIdx += 1
                    group.addTask {
                        (idx, await fetchOneSubject(subject))
                    }
                }
            }
            return ordered.sorted { $0.0 < $1.0 }.map(\.1)
        }
    }

    nonisolated private static func isCancellationError(_ error: Error) -> Bool {
        Task.isCancelled || DiscoverViewModel.isCancellation(error)
    }

    nonisolated static func hydrateLeagueSubject(
        _ subject: FollowedSubject295A,
        fetchMarkets: @Sendable (String) async throws -> LeagueMarketsResponse,
        fetchGrid: @Sendable (String) async throws -> ChampionshipGridResponse
    ) async -> HydratedSubjectPack {
        var pack = HydratedSubjectPack()
        guard !Task.isCancelled else { return pack }
        let sportKey = subject.sportKey.flatMap { $0.isEmpty ? nil : $0 }
            ?? myStuffLeagueSlugToSportKey295A[subject.slug]
            ?? subject.slug

        var marketsFailed = false
        var gridFailed = false

        do {
            let markets = try await fetchMarkets(sportKey)
            for ev in markets.allGames.prefix(6) {
                pack.events.append((ev, false))
            }
        } catch {
            if !isCancellationError(error) {
                marketsFailed = true
            }
        }

        do {
            let grid = try await fetchGrid(subject.slug)
            if let champMarketId = grid.championshipMarketId {
                for mover in grid.movers.prefix(3) {
                    guard let move = MyStuffVisitLedger295A.formatPointMove(
                        deltaProbability: mover.change24H,
                        timeframe: .last24Hours
                    ) else { continue }
                    let matchingTeam = grid.teams.first { $0.name == mover.name }
                    let cellProb = matchingTeam?.cells[mover.column]?.mergedProbability
                    guard let prob = cellProb, prob > 0 else { continue }
                    pack.markets.append(
                        MyStuffMarketItem295A(
                            id: "\(champMarketId):\(mover.name.lowercased()):\(mover.column)",
                            marketId: champMarketId,
                            marketTitle: "\(grid.name) · \(mover.column.replacingOccurrences(of: "_", with: " ").capitalized)",
                            outcomeLabel: mover.name,
                            subjectName: mover.name,
                            logoUrl: mover.logoUrl,
                            primaryColor: mover.primaryColor,
                            probability: prob,
                            changePoints: move.points,
                            movementNote: move.text,
                            sourceMark: nil,
                            isTeamSubject: true
                        )
                    )
                }
            }
        } catch let apiError as APIError {
            if case .httpError(statusCode: 404, _) = apiError {
                // Leagues without a playoffs grid return 404; treat as no grid, not a failed read.
            } else if !isCancellationError(apiError) {
                gridFailed = true
            }
        } catch {
            if !isCancellationError(error) {
                gridFailed = true
            }
        }

        if (marketsFailed || gridFailed), !Task.isCancelled {
            pack.didFail = true
            pack.gamesWereRead = !marketsFailed
            pack.marketsWereRead = !gridFailed
        }
        return pack
    }

    nonisolated private static func fetchOneSubject(_ subject: FollowedSubject295A) async -> HydratedSubjectPack {
        var pack = HydratedSubjectPack()
        guard !Task.isCancelled else { return pack }
        switch subject.kind {
        case .team:
            let identifier: String
            if !subject.slug.isEmpty {
                identifier = subject.slug
            } else if let tid = subject.teamId {
                identifier = "\(tid)"
            } else {
                return pack
            }
            let page: TeamPageResponse
            do {
                page = try await APIClient.shared.fetchTeamPage(slug: identifier)
            } catch {
                if !isCancellationError(error) {
                    pack.didFail = true
                }
                return pack
            }
            for ev in page.upcomingEvents {
                let converted = SearchEventCardAdapter183A.fromTeamScheduleBrief(ev, team: page.team)
                pack.events.append((converted.feedEvent, converted.awayReadingIsServerVerified))
            }
            for ev in page.recentEvents.prefix(2) {
                let converted = SearchEventCardAdapter183A.fromTeamScheduleBrief(ev, team: page.team)
                pack.events.append((converted.feedEvent, converted.awayReadingIsServerVerified))
            }
            for entry in page.championshipPath.prefix(3) {
                guard let prob = entry.probability, prob > 0, entry.state == nil else { continue }
                pack.markets.append(
                    MyStuffMarketItem295A(
                        id: "\(entry.marketId):\(page.team.slug)",
                        marketId: entry.marketId,
                        marketTitle: entry.label,
                        outcomeLabel: page.team.name,
                        subjectName: page.team.name,
                        logoUrl: page.team.logoSmall ?? page.team.logoLarge,
                        primaryColor: page.team.primaryColor,
                        probability: prob,
                        changePoints: nil,
                        movementNote: nil,
                        sourceMark: entry.sourceMark,
                        isTeamSubject: true
                    )
                )
            }
            for f in page.futures.prefix(4) {
                guard let prob = f.probability, prob > 0 else { continue }
                pack.markets.append(
                    MyStuffMarketItem295A(
                        id: "\(f.marketId):\(f.outcomeName.lowercased())",
                        marketId: f.marketId,
                        marketTitle: cleanMarketTitle(f.marketName),
                        outcomeLabel: f.outcomeName,
                        subjectName: page.team.name,
                        logoUrl: page.team.logoSmall ?? page.team.logoLarge,
                        primaryColor: page.team.primaryColor,
                        probability: prob,
                        changePoints: nil,
                        movementNote: nil,
                        sourceMark: f.sourceMark,
                        isTeamSubject: true
                    )
                )
            }

        case .league:
            pack = await Self.hydrateLeagueSubject(
                subject,
                fetchMarkets: { sportKey in
                    try await APIClient.shared.fetchLeagueMarkets(sportKey: sportKey)
                },
                fetchGrid: { slug in
                    try await APIClient.shared.fetchChampionshipGrid(slug: slug)
                }
            )

        case .set:
            switch subject.setKind ?? .container {
            case .container:
                let hub: ContainerHubResponse
                do {
                    hub = try await APIClient.shared.fetchContainerHub(slug: subject.slug)
                } catch {
                    if !isCancellationError(error) {
                        pack.didFail = true
                    }
                    return pack
                }
                guard hub.state == .published else {
                    return pack
                }
                for section in hub.sections {
                    for member in section.members.prefix(4) {
                        switch member.card {
                        case .event(let ev):
                            pack.events.append((ev, false))
                        case .question(let feed, _):
                            guard let top = feed.topOutcomes?.first, let prob = top.probability else { continue }
                            let twoPair = TwoOutcomePairDisplay15205.pair(for: feed)?.rows ?? []
                            let move = top.movement.flatMap {
                                MyStuffVisitLedger295A.formatPointMove(deltaProbability: $0, timeframe: .last24Hours)
                            }
                            pack.markets.append(
                                MyStuffMarketItem295A(
                                    id: "\(feed.id):\(top.name.lowercased())",
                                    marketId: feed.id,
                                    marketTitle: feed.name,
                                    outcomeLabel: top.name,
                                    subjectName: subject.name,
                                    logoUrl: nil,
                                    primaryColor: nil,
                                    probability: prob,
                                    changePoints: move?.points,
                                    movementNote: move?.text,
                                    sourceMark: top.sourceMark ?? feed.sourceMark,
                                    twoOutcomeRows: twoPair,
                                    renderedPercent: top.renderedPercent
                                )
                            )
                        case .unsupported:
                            break
                        }
                    }
                }
            case .golfTournament:
                let detail: GolfTournamentDetailResponse
                do {
                    detail = try await APIClient.shared.fetchGolfTournament(slug: subject.slug)
                } catch {
                    if !isCancellationError(error) {
                        pack.didFail = true
                    }
                    return pack
                }
                guard let marketId = detail.evolutionMarketId,
                      let leader = detail.golfers.first,
                      leader.probability > 0 else {
                    return pack
                }
                let prob = leader.probability
                let move: (points: Int, text: String)? = (leader.movementIsDated == true)
                    ? leader.movement24h.flatMap {
                        MyStuffVisitLedger295A.formatPointMove(deltaProbability: $0, timeframe: .last24Hours)
                    }
                    : nil
                pack.markets.append(
                    MyStuffMarketItem295A(
                        id: "\(marketId):\(leader.name.lowercased())",
                        marketId: marketId,
                        marketTitle: subject.name,
                        outcomeLabel: leader.name,
                        subjectName: subject.name,
                        logoUrl: nil,
                        primaryColor: nil,
                        probability: prob,
                        changePoints: move?.points,
                        movementNote: move?.text,
                        sourceMark: leader.sourceMark,
                        renderedPercent: leader.renderedPercent
                    )
                )
            case .tournament, .concept:
                break
            }

        case .subject:
            if let mid = subject.marketId, mid > 0 {
                do {
                    let detail = try await APIClient.shared.fetchFuturesDetail(
                        id: mid, representation: .forFollowedMarket(mid)
                    )
                    let activeOutcomes = detail.outcomes.filter { ($0.probability ?? 0) > 0 && $0.isOut != true }
                    let lead = detail.leadOutcomeId.flatMap { leadId in activeOutcomes.first(where: { $0.id == leadId }) } ?? activeOutcomes.first
                    if let lead, let prob = lead.probability {
                        let twoPair = TwoOutcomePairDisplay15205.pair(for: detail)?.rows ?? []
                        let move = lead.probabilityChange24h.flatMap {
                            MyStuffVisitLedger295A.formatPointMove(deltaProbability: $0, timeframe: .last24Hours)
                        }
                        pack.markets.append(
                            MyStuffMarketItem295A(
                                id: "\(detail.id):\(lead.name.lowercased())",
                                marketId: detail.id,
                                marketTitle: cleanMarketTitle(detail.name),
                                outcomeLabel: lead.name,
                                subjectName: subject.name,
                                logoUrl: subject.logoUrl,
                                primaryColor: subject.primaryColor,
                                probability: prob,
                                changePoints: move?.points,
                                movementNote: move?.text,
                                sourceMark: nil,
                                isTeamSubject: false,
                                twoOutcomeRows: twoPair,
                                renderedPercent: lead.renderedPercent
                            )
                        )
                    }
                    return pack
                } catch {
                    if isCancellationError(error) { return pack }
                    pack.didFail = true
                }
            }
            let query = (subject.searchQuery?.isEmpty == false ? subject.searchQuery : nil) ?? subject.name
            guard !query.isEmpty else { return pack }
            do {
                let response = try await APIClient.shared.fetchSearch(query: query)
                pack.didFail = false
                for market in response.futures.prefix(3) {
                    guard market.status != "resolved",
                          let top = market.topOutcomes?.first,
                          let prob = top.probability, prob > 0 else { continue }
                    let twoPair: [TwoOutcomePairDisplay15205.Row] = {
                        guard market.relatedGameListing == nil,
                              !SettledQuote.isSettled(market.status),
                              let outcomes = market.topOutcomes,
                              outcomes.count == 2 else {
                            return []
                        }
                        return TwoOutcomePairDisplay15205.pair(
                            outcomes: outcomes.map {
                                (id: String($0.id), name: $0.name, probability: $0.probability, renderedPercent: $0.renderedPercent, sourceMark: nil)
                            },
                            declaredCount: market.outcomeCount
                        )?.rows ?? []
                    }()
                    pack.markets.append(
                        MyStuffMarketItem295A(
                            id: "\(market.id):\(top.name.lowercased())",
                            marketId: market.id,
                            marketTitle: cleanMarketTitle(market.name),
                            outcomeLabel: top.name,
                            subjectName: subject.name,
                            logoUrl: subject.logoUrl,
                            primaryColor: subject.primaryColor,
                            probability: prob,
                            changePoints: nil,
                            movementNote: nil,
                            sourceMark: nil,
                            twoOutcomeRows: twoPair,
                            renderedPercent: top.renderedPercent
                        )
                    )
                }
            } catch {
                if !isCancellationError(error) {
                    pack.didFail = true
                }
            }
        }
        return pack
    }

    /// #16327: the whole number served for exactly this reading. A followed team's own row carries
    /// its raw chance, which a card may show on another scale, so a number is taken only from an
    /// outcome with the same name and the same chance.
    nonisolated static func servedPercent16327(
        name: String,
        probability: Double,
        in outcomes: [FeedFuturesOutcome]?
    ) -> Int? {
        outcomes?.first(where: { $0.name == name && $0.probability == probability })?.renderedPercent
    }

    nonisolated static func cleanMarketTitle(_ raw: String) -> String {
        var result = raw
        if let range = result.range(of: #"\s*Winner\s*$"#, options: .regularExpression) {
            result.removeSubrange(range)
        }
        if let range = result.range(of: #"\s*20\d{2}(-\d{2})?\s*$"#, options: .regularExpression) {
            result.removeSubrange(range)
        }
        return result.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

extension NavigationCoordinator {
    /// Ruling 295: A — A reader who follows or pins at least one thing opens on My Stuff;
    /// a reader with nothing followed or pinned opens on Discover. Never overrides an
    /// explicit deep link (`pendingRoute` / `pendingSearchQuery`) or non-default tab.
    func applyLaunchLanding295A(
        followedCount: Int,
        pinnedCount: Int,
        hasPersistedServerFollows: Bool = false
    ) {
        guard selectedTab == .discover, pendingRoute == nil, pendingSearchQuery == nil else { return }
        selectedTab = MyStuffLandingRule295A.initialTab(
            followedCount: followedCount,
            pinnedCount: pinnedCount,
            hasPersistedServerFollows: hasPersistedServerFollows
        )
    }
}
