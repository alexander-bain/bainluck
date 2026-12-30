import Combine
import os
import SwiftUI

private let logger = Logger(subsystem: "com.bainluck", category: "eventDetail")

/// The six fetches an event page makes, as a seam.
///
/// Same reason as `DiscoverFeedProviding`: the lifecycle this view model runs —
/// when a scheduled page starts polling, what a delivering stream does to that
/// poll, whether a status flip is ever noticed — is not reachable from a test
/// that has to make six real requests. Declared here and conformed at the foot
/// of this file so `APIClient.swift` (latency's) is not touched.
protocol EventDetailProviding: Sendable {
    func fetchEvent(id: Int) async throws -> EventDetail
    func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse
    func fetchEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse
    func fetchFreshEvent(id: Int) async throws -> EventDetail
    func fetchFreshEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse
    func fetchFreshEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse
    func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse
    func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse
    func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse
    func fetchFreshGameMarkets(eventId: Int) async throws -> GameMarketsResponse
    func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse
    func fetchEventPublications(id: Int) async throws -> PublicationCheckpointsResponse
    func clockExchange(eventId: Int) async throws
    func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse?
}

/// #4974 — a provider that cannot read stored checkpoints says so. Thrown by
/// the default below, never answered with an empty body: an empty journey is a
/// server's statement about a game, and a provider that never asked has none.
nonisolated struct EventPublicationsUnsupported: Error, Equatable, Sendable {}

// Existing providers keep source compatibility and refuse. APIClient's own
// `fetchEventPublications(id:)` is the production witness.
extension EventDetailProviding {
    func fetchEventPublications(id: Int) async throws -> PublicationCheckpointsResponse {
        throw EventPublicationsUnsupported()
    }
}

// Existing in-memory providers have no response cache. APIClient implements
// these explicitly so the production revision path cannot reuse warm TTL data.
extension EventDetailProviding {
    func fetchFreshEvent(id: Int) async throws -> EventDetail { try await fetchEvent(id: id) }
    func fetchFreshEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
        try await fetchEventHistory(id: id, hours: hours)
    }
    func fetchEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
        try await fetchEventHistory(id: id, hours: hours)
    }
    func fetchFreshEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
        try await fetchFreshEventHistory(id: id, hours: hours)
    }
}

// #10090 — only the kit's periodic clock exchange asks this. A provider
// without a wire has no clock to exchange; APIClient's is the witness.
extension EventDetailProviding {
    func clockExchange(eventId: Int) async throws {}
}

// Existing providers keep source compatibility; APIClient supplies a true
// no-cache authoritative implementation for production streaming.
extension EventDetailProviding {
    func fetchFreshGameMarkets(eventId: Int) async throws -> GameMarketsResponse {
        try await fetchGameMarkets(eventId: eventId)
    }

    func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse? {
        nil
    }
}

final class EventDetailViewModel: ObservableObject {
    @Published private(set) var event: EventDetail?
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published private(set) var history: EventHistoryResponse? {
        didSet {
            historyDigest = history.map(EventHistoryDigest.init)
            historyArrivedAt = history == nil ? nil : Date(timeIntervalSince1970: now())
            historyGeneration &+= 1
            if let edges = historyDigest?.edges {
                historyIsDrawn = EventHistoryFreshness.shouldAdopt(edges, over: drawnHistoryEdges)
                if historyIsDrawn { drawnHistoryEdges = edges }
            } else {
                historyIsDrawn = false
            }
        }
    }
    /// #10090 — bumped on every write to `history`, so the chart is offered
    /// every payload the page takes, not only one whose live edge moved: a
    /// withdrawn source's series can leave a payload at the same edge.
    private(set) var historyGeneration = 0
    /// #10090 — where the page's shared chart window opens, remembered for the
    /// payload on screen: both chart mounts read it on every page body, and
    /// working it out scans the whole payload. Not `@Published`; written only
    /// from the read below.
    let chartWindowOpenings = SharedChartWindow.OpeningMemo()

    /// The shared chart window's opening on this model's own `history`, keyed
    /// on its `historyGeneration`, so a payload and its generation always come
    /// from the same write.
    func chartWindowOpening(commenceTime: String?, range: OddsTimeRange, sportKey: String?) -> Date? {
        chartWindowOpenings.opening(history: history, historyGeneration: historyGeneration,
                                    commenceTime: commenceTime, range: range, sportKey: sportKey)
    }
    /// #10090 — the edges of the payload the chart holds, kept by the chart's
    /// own rule (`OddsChartViewModel.adopt`, `EventHistoryFreshness`): an
    /// offered payload that rule refuses is refused there. `nil` = nothing
    /// offered yet.
    private var drawnHistoryEdges: EventHistoryEdges?
    /// #10090 — whether the chart takes the current `history`. A reconcile
    /// floor's history half is paid only by a payload the reader is shown.
    private(set) var historyIsDrawn = false
    /// #10239 / #10478 — the reader's clock when the current `history` arrived.
    /// The projected final-points module reads it as `asOf` on a scheduled or
    /// live page, so the chart holds still between payloads instead of moving
    /// with every rebuild. Not `@Published`, for the same reason as the digest.
    private(set) var historyArrivedAt: Date?
    /// #8651 — the history's live edge and latest reading, read once per
    /// payload. Not `@Published`: it changes only with `history`, which already
    /// publishes, and the page reads it on every rebuild.
    private(set) var historyDigest: EventHistoryDigest?
    @Published private(set) var relatedFutures: RelatedFuturesResponse?
    @Published private(set) var teamProgression: TeamProgressionResponse?
    @Published private(set) var gameMarkets: GameMarketsResponse?
    @Published private(set) var lineMovement: LineMovementResponse?
    @Published private(set) var relatedByTagItems: [FeedItem]?
    @Published private(set) var initialRevealSettled = false
    /// When the last `load()` actually completed. Drives the refresh-countdown
    /// chrome from real request completion instead of a self-resetting timer that
    /// fakes a refresh cycle no request performs (C43 P2). `nil` until first load.
    @Published private(set) var lastLoadedAt: Date?
    /// Accepted price receipt; socket state and load completion never manufacture one.
    @Published private(set) var priceActivity: LivePriceActivity?

    /// #4974 — a finished game's stored checkpoints, adopted whole by
    /// `PublicationJourney4974.adopt`, or `nil`. Written only by
    /// `adoptPublicationJourney()`; nothing else in this view model writes or
    /// clears it, so it can be stale against a status changed since that call —
    /// the chart checks the page's own event and finished state before using it.
    @Published private(set) var publicationJourney: PublicationJourney4974.Journey?
    /// Last request wins: bumped by every `adoptPublicationJourney()` that is
    /// not already cancelled, so an older read finds itself superseded.
    private var publicationGeneration = 0

    private var refreshTask: Task<Void, Never>?
    /// The cadence the installed `refreshTask` is running at, so a `load()` that
    /// changes nothing does not cancel and re-create the loop it is running
    /// inside. `nil` whenever no task is installed.
    private var installedPlan: EventRefreshPlan?
    let eventId: Int

    /// #10090 — the installed-iPhone kit's clock exchange. Launched with
    /// `-BLClockExchangePeriodic`, an open page makes a fresh detail read every
    /// `clockExchangePeriod` seconds that it neither shows nor caches
    /// (`APIClient.clockExchange`), so a hold carries a phone↔database clock
    /// pair at most one period plus one round trip apart — two misses in a row
    /// still leave a gap under 15 s. Without the argument nothing runs and the
    /// page reads exactly as before.
    static let clockExchangeArgument = "-BLClockExchangePeriodic"
    static let clockExchangePeriod: TimeInterval = 4
    private let clockExchangePeriodic: Bool
    private var clockExchangeTask: Task<Void, Never>?

    // MARK: - Live push (#2687)

    /// True only while the SSE stream is DELIVERING — which is not the same as
    /// "a socket is open". The poll is gated on this, and every failure mode
    /// this can express ends with it false, so a dead push degrades to polling
    /// and never to a frozen number.
    @Published private(set) var streamDelivering = false

    /// #8320 — whether a live frame or its authoritative folded-price reread
    /// has put a PRICE on this page since the stream last started delivering.
    ///
    /// `streamDelivering` turns true on the stream's `open` event, before any
    /// price has arrived — rightly for the poll, which it stands down, because
    /// a stream that has just opened has not failed to deliver yet. It is not
    /// evidence for a reader: native/319 photographed the green dot for up to
    /// 90 seconds on an opened stream with no prices. So the dot reads this as
    /// well. It is set only where an accepted live update reaches the hero, and
    /// cleared on every fall back to polling, so a rollover or a quiet market
    /// has to push again before the page says it is being pushed to.
    @Published private(set) var streamHasPushedPrice = false

    /// #10090 decision J (ALEX item 38) — the newest `confirmed_at` the
    /// stream has handed on (`LiveStreamController.onConfirmedAt`): the last
    /// instant a venue agreed with every price the stream published. Read only
    /// through `confirmedAtCoveringShown`, which decides whether it is about
    /// the number on screen. Cleared with the connection that carried it.
    @Published private(set) var streamConfirmedAt: Date?
    /// #10090 (Alex 2026-11-01) — the newest `activity_at` the stream handed
    /// on: a venue reported in, whatever it carried. Feeds only the EKG pulse;
    /// it never ages or dates a price. Cleared with the connection.
    @Published private(set) var streamActivityAt: Date?
    /// #10090 (Alex 2026-11-01) — the venue updates the stream listed, newest
    /// first, for the EKG's scrolling list. Kept across a reconnect (it is a
    /// record of what arrived); cleared when the page's stream ends.
    @Published private(set) var updateStream = LiveUpdateStream()
    /// #10090 decision J — this connection's connect `reconcile` has arrived.
    /// The server sends the first confirmed heartbeat BEFORE it (lane1's
    /// #11772 probe), and only the reconcile's floor makes a served price older
    /// than the replay window owe its pair read.
    ///
    /// Scoped to the CONNECTION, not the delivery (#11772 R4): the server sends
    /// it only on connect, and a quiet market's 90 s data silence reports
    /// delivery down on a socket that stays open, so clearing it there left the
    /// rest of that connection unconfirmable. Cleared at the controller's
    /// connection boundaries (`onPreviewReset`: open, reconnect, error, stop)
    /// and by `stopStream`. Published (R5): a reconnect's paid re-send changes
    /// nothing else the page reads, and must still re-render the claim it opens.
    @Published private(set) var connectReconcileSeen = false

    /// #10090 — the held provisional blend (`BlendPreview`), or nil. Never part
    /// of `event` or `liveBlend`: the page overlays it on the hero
    /// (`headline(_:)`) and projects it onto the chart's end (`chartFrames(_:)`)
    /// at render time, so nothing committed — history, rail, revision,
    /// delivery — ever reads it. Always nil when the server sends none. Cleared
    /// when its lifetime ends; `blendPreviewReader` keeps its ordering.
    @Published private(set) var blendPreview: BlendPreviewState?
    /// #10090 — the preview and the epoch floor that orders the next one. The
    /// floor survives every reset: epochs only rise.
    private var blendPreviewReader = BlendPreviewReader.empty
    private var blendPreviewExpiry: Task<Void, Never>?
    /// #10090 — the preview a commit floor withdrew from `blendPreviewReader`
    /// that the folded hero still shows until the commit's combined result is
    /// decided (`BlendPreview.heldAcrossCommitFloor`); nil when none is.
    private var floorHandover: BlendPreviewState?

    /// #8320: a successful stream-triggered authoritative fold read also
    /// delivers a price. Socket open / cached unchanged reads do not.
    private var deliveryGeneration = 0
    private var streamRefetchGeneration: Int?
    private var provenanceRefetchFrame: LiveStreamFrame?
    /// #10643 — the latest opening/consensus frame that arrived while a pair
    /// was already in flight. That pair answers the frame that started it; if
    /// it does not also cover this one, exactly one trailing pair is owed.
    private var trailingProvenanceFrame: LiveStreamFrame?
    /// #11253 — the newest priceless write (a withdrawn venue) whose full rail
    /// the page has not yet shown. Held until a pair's SERVED rail at or past
    /// it is on the page; a newer pushed quote kept over that pair keeps the
    /// held rail, withdrawn source included. `owedInvalidationRetriedAt` is the
    /// held revision a trailing pair was already asked against: one per held
    /// revision, so a repeatedly stale response cannot loop (the poll remains).
    private var owedInvalidation: FoldRevision?
    private var owedInvalidationRetriedAt: FoldRevision?

    /// #10090 — a `reconcile` control's owed coverage floor: every row any
    /// unpaid control named, at the highest revision named for it. Paid only by
    /// a pair `reconcileFloorShown` accepts; a failed, stale or overtaken pair,
    /// a rollover and a retry cap pay nothing. Merging keeps it bounded by the
    /// event's fold rows, and a merge can only tighten it, so no unpaid row is
    /// ever lost.
    private var reconcileFloor: FoldRevision?
    /// When the oldest unpaid control arrived, for accounting. Kept across
    /// merges; cleared only when the floor is paid or retired.
    private(set) var reconcileOwedSince: TimeInterval?
    /// Pairs completed against the current floor without paying it. Picks the
    /// next `reconcileRetryDelays` step.
    private var reconcileMisses = 0
    /// Custody ids behind the unpaid floor (dedup and accounting only — the
    /// floor alone is coverage), and the recently paid ones with the floor that
    /// paid them. Both capped: an evicted paid id costs at most one defensive
    /// re-read when it is delivered again, never an unpaid row.
    private var reconcileOwedCustody: [String] = []
    private var reconcileSettled: [(custody: String, floor: FoldRevision)] = []
    static let reconcileOwedCustodyMemory = 8
    static let reconcileSettledMemory = 16
    /// #10090 — the re-ask after a pair left the floor unpaid (stale server,
    /// newer price kept over it, or a failure the pair retry does not own).
    /// One task at a time, shared with the #9657 pair retry, through the
    /// coalescing reader: this is what resumes owed work with no further
    /// quote, control or tap. Capped at the last step, never given up.
    static let reconcileRetryDelays: [TimeInterval] = [1.5, 3, 6, 12, 24]
    var reconcileMemory: (owed: Int, settled: Int) { (reconcileOwedCustody.count, reconcileSettled.count) }
    /// #10090 — the rail an authoritative push last put on this page whole (a
    /// singleton source snapshot or an adopted full folded quote), read back
    /// from the page it wrote. Proof of the reconcile floor's detail half only
    /// while the page still holds exactly that revision and those sources
    /// (checked where the floor is evaluated); never a remembered "once shown".
    private var committedRail: LiveEventPriceReconciliation.CommittedRail?

    /// #10643 — `frame`, carrying the row-wise highest revision it and `held`
    /// named, so a delayed or other-row arrival never erases a newer
    /// requirement. Any arrival without a revision leaves none: an unprovable
    /// requirement is never counted as covered.
    private static func trailingRequirement(adding frame: LiveStreamFrame, to held: LiveStreamFrame?) -> LiveStreamFrame {
        guard let held else { return frame }
        let merged = held.rev?.revision.flatMap { heldRevision in
            frame.rev?.revision.flatMap { FoldRevision(heldRevision.rows.merging($0.rows, uniquingKeysWith: max)) }
        }
        return LiveStreamFrame(
            eventId: frame.eventId, p: frame.p, source: frame.source, sourceValue: frame.sourceValue,
            updatedAt: frame.updatedAt, status: frame.status, rev: merged.map { ServedFoldRevision($0) }
        )
    }

    /// A failed authoritative pair is a delivery failure even if SSE stays open.
    /// Separate from the full-load error: a successful game-state read cannot
    /// certify that both price payloads recovered.
    @Published private(set) var pricePairRefreshFailed = false

    /// #9657 — the one re-ask of a failed pair, on `pricePairRetryDelay`.
    /// Non-nil from the failure until a pair or a pushed price recovers it, so
    /// nothing else needs to own the retry. `pricePairFailures` counts
    /// consecutive failed pairs.
    private var pricePairRetryTask: Task<Void, Never>?
    private var pricePairFailures = 0
    /// Bumped whenever a pushed price is accepted, so a pair read can tell a
    /// newer push landed while it was in flight.
    private var acceptedPushCount = 0

    /// Page display clock forwarded from `EventDetailView.displayAsOf`.
    var displayAsOf: Date?

    var liveUpdateStatus: LiveUpdateStatus {
        liveUpdateStatus(at: displayAsOf ?? Date(timeIntervalSince1970: now()))
    }

    func liveUpdateStatus(at clock: Date) -> LiveUpdateStatus {
        if let current = event,
           EventState.isEndedWithoutResult(
               current.status,
               commenceTime: current.commenceTime?.asDate,
               sportKey: current.sport,
               venueSettled: current.venueSettled,
               venueClosedNoWinner: current.venueClosedNoWinner,
               authorityPeriod: current.espn?.period,
               now: clock
           ) {
            return .hidden
        }
        if pricePairRefreshFailed && EventPriceStreaming.isEligible(event?.status) { return .interrupted }
        // #10090 decision J — a confirmation of the number on screen ends
        // "Waiting for update" on a page that opened already holding it.
        return LiveUpdateStatus.decide(status: event?.status, delivering: streamDelivering,
                                acceptedUpdate: streamHasPushedPrice
                                    || event.flatMap { confirmedAtCoveringShown($0) } != nil,
                                refreshFailed: error != nil)
    }

    /// Every pushed blend this page has been given, at its stamped time (#920).
    ///
    /// The chart's right edge is drawn from this. Without it the stream reaches
    /// the hero and stops: `apply` writes `currentOdds`, and the match chart
    /// reads history, so the better the push path worked the further the two
    /// numbers on one screen drifted apart.
    ///
    /// Published rather than handed straight to the chart so it survives the
    /// view being re-created, which is the half of this bug that bit hardest.
    @Published private(set) var liveBlend: [LiveBlendPoint] = []

    /// #8541 — the stream has said the match is over and the server has not yet
    /// served a finished payload.
    ///
    /// A pushed frame carries a status but no score. Before this, the frame that
    /// ended the match set the status, `closed` stopped the stream, and a finished
    /// status plans `.idle` — so the page never asked again and printed FINAL over
    /// whatever score its last refresh (up to two minutes earlier) had. A walk-off
    /// is exactly the run that lands in that window. While this is set the page
    /// keeps the live cadence until a load comes back finished.
    private var awaitingServedFinal = false

    /// #9056 — the home probability the last completed load left in the hero,
    /// and the moment a pushed price moved `EventRefreshPlan.scoreCatchUpMove`
    /// away from it. The push carries no score, so a big move is the page's only
    /// sign that the score it is showing has probably just gone out of date.
    private var probabilityAtLastLoad: Double?
    private var scoreCatchUpUntil: TimeInterval?

    private var latestPriceFrame: LiveStreamFrame?
    /// #10090 — a pending raw frame was held back from the detail/history read
    /// because its authoritative quote follows on the same connection. The
    /// result clears it; a null result runs the read the raw frame skipped.
    /// Cleared with the connection: a result lost to a drop is the existing
    /// recovery and poll's, never a new timer's.
    private var awaitingFoldedResult = false
    private var latestSourceFrames: [String: LiveStreamFrame] = [:]
    private var latestAcceptedSourceDates: [String: Date] = [:]
    private var latestAcceptedPriceDate: Date?

    /// #9051 — the "this held blend cannot be ordered, read it again" requests.
    /// A folded hero refuses every raw-row frame, and each refusal says the
    /// blend moved, so the page re-reads detail and history — at most once per
    /// `revisionRefetchWindow`, and never dropping the LAST request of a burst:
    /// one arriving inside the window or during a read schedules exactly one
    /// more (web's `createFoldedRefetchScheduler`, FOLDED_FRAME_REFETCH_MS).
    static let revisionRefetchWindow: TimeInterval = 1
    private var revisionRefetchTask: Task<Void, Never>?
    private var revisionRefetchPending = false
    /// A resync arriving during a pair owes one trailing read, bound to the
    /// connection that requested it even if the first pair clears its proof.
    private var pendingResyncGeneration: Int?
    private var lastRevisionRefetchAt: TimeInterval?
    /// #10090 decision J — pairs asked because the page could not order what
    /// arrived (an incomparable fold, a resync), and the newest of those asks a
    /// completed pair has answered. Until one started after the last ask lands,
    /// a newer price may be on its way. A reconcile's or the chart's own pair
    /// asks nothing here: each owes its own state, never an unseen price.
    private var priceReadAsks = 0
    private var priceReadAnswered = 0
    /// The held revision the chart last asked history to catch up to, so one
    /// accepted fold asks once (`chartRevisionRefreshKey`).
    private var requestedChartRevisionKey: String?

    private var stream: LiveStreamController?
    private var lastStreamAttemptAt: TimeInterval?
    private var streamTickTask: Task<Void, Never>?
    /// True only while `stopStream()` is stopping the controller (#10834).
    private var stoppingStream = false
    /// Bumped by `stopRefresh()` (#10834). A detail read captures it when it
    /// starts; one that lands after the reader left still adopts what it
    /// read, but does not re-plan a page nobody is looking at.
    private var visit = 0
    /// Injected so tests can drive the lifecycle without a socket. `nil` means
    /// the real `URLSession` transport.
    private let makeStreamHandle: (@MainActor (Int) throws -> LiveStreamHandle)?
    private let now: () -> TimeInterval
    /// #11564 — the clock a held preview's lifetime runs on. Monotonic
    /// (`systemUptime`) on a real page, so a wall-clock change can neither
    /// renew nor cut short a first-seen deadline; a test's injected `now`.
    private let previewNow: () -> TimeInterval

    /// Whether a periodic auto-refresh request is currently installed, and at
    /// what cadence. A FINISHED page installs nothing; every other state polls,
    /// at a rate `EventRefreshPlan` chooses — see that file for why a scheduled
    /// page has to.
    ///
    /// This says nothing about chrome. `EventDetailView` gates its refresh ring
    /// on its own `isLive`, so a scheduled page polling quietly in the
    /// background does not start claiming a countdown at the reader.
    var isAutoRefreshing: Bool { refreshTask != nil }
    var currentRefreshPlan: EventRefreshPlan? { installedPlan }

    private let client: EventDetailProviding
    private var requestedHistoryRange: String = "since_start"
    /// #16831: the wire `range` that produced the currently held `history`, so an
    /// unstarted scheduled game whose initial pre-detail request went out with
    /// `since_start` upgrades to `all` even when the server returned `pre_window_omitted: false`.
    private var appliedHistoryRequestRange: String?
    private let optionalWaitBudget: Duration
    private var suppressLateProgressionAfterInitialTimeout = false
    private var suppressLateSeriesMatrixAfterInitialTimeout = false
    private var suppressLateGameMarketsAfterInitialTimeout = false
    private var pendingGameMarketsAfterTimeout: GameMarketsResponse?
    @Published private(set) var suppressLateSegmentsAfterInitialTimeout = false
    /// When a late-arriving `RelatedByTagView` settles while `relatedFutures` is still pending,
    /// placing `RelatedFuturesView` after it keeps every already-drawn section stationary (#15858).
    @Published private(set) var showRelatedByTagAboveFutures15858 = false

    /// Injected so a test can run the poll loop without waiting for it. Returns
    /// the interval it was asked to wait, which is what makes the CADENCE — not
    /// merely the fact of a poll — assertable.
    private let sleep: @Sendable (TimeInterval) async -> Void

    init(
        eventId: Int,
        client: EventDetailProviding = APIClient.shared,
        makeStreamHandle: (@MainActor (Int) throws -> LiveStreamHandle)? = nil,
        now: (() -> TimeInterval)? = nil,
        displayAsOf: Date? = nil,
        sleep: (@Sendable (TimeInterval) async -> Void)? = nil,
        clockExchangePeriodic: Bool? = nil,
        optionalWaitBudget: Duration = .milliseconds(1500)
    ) {
        self.eventId = eventId
        self.clockExchangePeriodic = clockExchangePeriodic
            ?? ProcessInfo.processInfo.arguments.contains(Self.clockExchangeArgument)
        self.client = client
        self.makeStreamHandle = makeStreamHandle
        self.now = now ?? { Date().timeIntervalSince1970 }
        self.displayAsOf = displayAsOf
        self.previewNow = now ?? { ProcessInfo.processInfo.systemUptime }
        self.optionalWaitBudget = max(.zero, optionalWaitBudget)
        self.sleep = sleep ?? { seconds in
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        }
    }

    @MainActor private lazy var marketDelivery = GameMarketsPriceDelivery(
        eventID: eventId,
        fetch: { [client] id in try await client.fetchFreshGameMarkets(eventId: id) },
        publish: { [weak self] body in self?.receiveGameMarkets(body) }
    )

    /// #8651 — an unchanged reread publishes nothing. The markets can be
    /// reread as often as every 2 s, and every write to a `@Published`
    /// property rebuilds the whole event page even when the value is identical
    /// (measured on 14780550 with rereads forced at that rate). A body that
    /// differs in any field still publishes.
    @MainActor
    func receiveGameMarkets(_ body: GameMarketsResponse) {
        if suppressLateGameMarketsAfterInitialTimeout {
            pendingGameMarketsAfterTimeout = body
            return
        }
        guard gameMarkets != body else { return }
        gameMarkets = body
    }

    @MainActor
    func setMarketPageVisible(_ visible: Bool) {
        marketDelivery.setVisible(visible)
    }

    /// #1833 — set when the app went to the background with this page open.
    /// iOS suspends the poll loop and the socket with the app; nothing ensures
    /// either one wakes up with a fresh read. Build 34 kept PIT–CLE at 'Q4 0:10'
    /// 12.7 h after the final the server had already served.
    private var resumeReadOwed = false

    /// The scene moved. A return from the BACKGROUND re-reads the page once,
    /// at once. `.inactive` (Control Center, a notification pulled down) is not
    /// a return: the app never stopped running, so nothing went stale. A page
    /// the reader has navigated away from is not re-read — `load()` re-plans
    /// the poll, and that would restart polling for a page nobody can see.
    ///
    /// Synchronous, so the flag is set in the order the phases arrive; returns
    /// the read it started, if any.
    @MainActor
    @discardableResult
    func scenePhaseChanged(to phase: ScenePhase, pageVisible: Bool) -> Task<Void, Never>? {
        switch phase {
        case .background:
            resumeReadOwed = true
        case .active:
            guard resumeReadOwed, pageVisible else { return nil }
            resumeReadOwed = false
            return Task { @MainActor [weak self] in await self?.load() }
        default:
            break
        }
        return nil
    }

    /// #10833 — the optional payloads a load reads beside the detail.
    private enum OptionalSection: CaseIterable {
        case history, relatedFutures, progression, gameMarkets, lineMovement
    }

    /// What one optional read returned. Game markets publish through
    /// `receiveGameMarkets` on their own schedule and return nothing here.
    private enum OptionalPayload: Sendable {
        case history(EventHistoryResponse, requestedRange: String)
        case relatedFutures(RelatedFuturesResponse)
        case progression(TeamProgressionResponse)
        case lineMovement(LineMovementResponse)
    }

    /// #10833 — at most one NETWORK read per optional section. A load that
    /// finds its section in flight joins that read instead of stacking another.
    /// The entry leaves when the read settles, not when a load applies it: a
    /// joiner shares the response, never the starting load's detail barrier.
    /// The poll loop does not wait for these. Anonymous telemetry shows these
    /// routes answering in 37–81 s, and the loop awaited them all before its
    /// next slot; it does not identify which readers' pages that held.
    private var optionalReads: [OptionalSection: (generation: Int, read: Task<OptionalPayload?, Never>)] = [:]
    private var optionalReadGeneration = 0
    /// The newest read each section has put on the page, so a response that
    /// reaches a slower load's application after a newer one is not re-applied.
    private var appliedOptionalGeneration: [OptionalSection: Int] = [:]

    /// Opens once, when ONE load has taken its detail. That load's sections
    /// wait here, so each is applied after its own load's detail, as when the
    /// load awaited each section in turn. Never shared between loads.
    private final class DetailTaken {
        private var taken = false
        private var waiters: [CheckedContinuation<Void, Never>] = []
        func wait() async {
            guard !taken else { return }
            await withCheckedContinuation { waiters.append($0) }
        }
        func open() {
            taken = true
            waiters.forEach { $0.resume() }
            waiters.removeAll()
        }
    }

    @MainActor
    private func sharedOptionalRead(_ section: OptionalSection) -> (generation: Int, read: Task<OptionalPayload?, Never>) {
        if let inFlight = optionalReads[section] { return inFlight }
        optionalReadGeneration += 1
        let generation = optionalReadGeneration
        let read = Task { @MainActor [weak self] () -> OptionalPayload? in
            let payload = await self?.fetchOptional(section)
            if self?.optionalReads[section]?.generation == generation { self?.optionalReads[section] = nil }
            return payload
        }
        optionalReads[section] = (generation, read)
        return (generation, read)
    }

    @MainActor
    private func effectiveHistoryRange() -> String {
        if requestedHistoryRange == "all" { return "all" }
        if let ev = event, Self.isUnstartedScheduledGame(for: ev, history: history) {
            return "all"
        }
        return requestedHistoryRange
    }

    @MainActor
    private func fetchOptional(_ section: OptionalSection) async -> OptionalPayload? {
        let client = self.client
        let requestedRange = section == .history ? effectiveHistoryRange() : requestedHistoryRange
        do {
            switch section {
            case .history: return .history(try await client.fetchEventHistory(id: eventId, hours: 168, range: requestedRange), requestedRange: requestedRange)
            case .relatedFutures: return .relatedFutures(try await client.fetchRelatedFutures(eventId: eventId))
            case .progression: return .progression(try await client.fetchTeamProgression(eventId: eventId))
            case .gameMarkets: await marketDelivery.load(); return nil
            case .lineMovement: return .lineMovement(try await client.fetchLineMovement(eventId: eventId))
            }
        } catch {
            switch section {
            case .history: logger.error("History fetch failed for \(self.eventId): \(error)")
            case .relatedFutures: logger.error("Related futures failed for \(self.eventId): \(error)")
            case .progression: logger.error("Team progression failed for \(self.eventId): \(error)")
            case .gameMarkets: break
            case .lineMovement: logger.error("Line movement failed for \(self.eventId): \(error)")
            }
            return nil
        }
    }

    private static func sinceStartPickerOffered(for event: EventDetail, history: EventHistoryResponse?) -> Bool {
        let started = OddsChartView.gameHasStarted(
            status: event.status,
            commenceTime: event.commenceTime?.asDate,
            commenceTimeIsKickoff: history?.commenceTimeIsKickoff,
            history: history
        )
        let kickoff = OddsChartView.sinceStartCut(
            commenceTime: event.commenceTime?.asDate,
            commenceTimeIsKickoff: history?.commenceTimeIsKickoff
        )
        return OddsChartView.offersSinceStart(isGameStarted: started, kickoff: kickoff)
    }

    private static func isUnstartedScheduledGame(for event: EventDetail, history: EventHistoryResponse?) -> Bool {
        guard event.status?.lowercased() == "scheduled" else { return false }
        return !sinceStartPickerOffered(for: event, history: history)
    }

    /// Automatically upgrade a `pre_window_omitted: true` chart to `"all"` whenever
    /// `"Since Start"` is not offered on the page (e.g. a delayed-tip scheduled
    /// game past `commence_time` whose `OddsChartView` hides its range picker, #13683),
    /// or when an unstarted scheduled game received a non-`"all"` pre-detail read
    /// (#16831: `events.py` returns `pre_window_omitted: false` while still applying
    /// the 168h window cutoff).
    @MainActor
    private func upgradeDelayedUnstartedHistoryIfNeeded() async {
        guard let ev = event else { return }
        let needsOmittedUpgrade = OddsChartView.needsFullHistoryUpgrade(
            status: ev.status,
            commenceTime: ev.commenceTime?.asDate,
            history: history,
            selectedRange: .sinceStart
        )
        let needsUnstartedAll = Self.isUnstartedScheduledGame(for: ev, history: history)
            && history != nil
            && appliedHistoryRequestRange != "all"
        guard needsOmittedUpgrade || needsUnstartedAll else { return }
        await fetchFullHistory(markSelected: false, requireOmitted: !needsUnstartedAll)
    }

    /// Upgrade lazily from `range=since_start` to `range=all` only when the
    /// served payload omitted pre-window points (`pre_window_omitted == true`)
    /// and the reader switched the chart picker to `"All"` (or `"Since Start"`
    /// is hidden, #13606 / #13683).
    @MainActor
    func loadFullHistoryIfNeeded() async {
        await fetchFullHistory(markSelected: true, requireOmitted: true)
    }

    @MainActor
    private func fetchFullHistory(markSelected: Bool, requireOmitted: Bool) async {
        if markSelected {
            guard requestedHistoryRange != "all" || history?.preWindowOmitted == true else { return }
            requestedHistoryRange = "all"
        }
        if requireOmitted {
            guard history?.preWindowOmitted == true else { return }
        }
        optionalReadGeneration += 1
        let generation = optionalReadGeneration
        do {
            let full = try await client.fetchEventHistory(id: eventId, hours: 168, range: "all")
            guard generation > appliedOptionalGeneration[.history, default: 0] else { return }
            history = full
            appliedHistoryRequestRange = "all"
            appliedOptionalGeneration[.history] = generation
        } catch {
            logger.error("Full history upgrade failed for \(self.eventId): \(error)")
        }
    }

    /// One section into the page, after the load that asked for it took its
    /// detail — only updated if successful AND non-empty (preserve existing
    /// data when a refresh returns nil or empty results), and never with a
    /// read older than the one already applied. `visit` is the applying load's.
    @MainActor
    private func applyOptional(_ section: OptionalSection, _ payload: OptionalPayload?, generation: Int, visit: Int) {
        if let payload, generation > appliedOptionalGeneration[section, default: 0] {
            switch payload {
            case .history(let h, let requestedRange):
                history = h
                appliedHistoryRequestRange = requestedRange
                appliedOptionalGeneration[section] = generation
            case .relatedFutures(let related):
                var resolved = related
                if suppressLateSeriesMatrixAfterInitialTimeout {
                    resolved.seriesQuestionMatrix = nil
                }
                if relatedFutures == nil || resolved.homeTeamFutures != nil || resolved.awayTeamFutures != nil || resolved.sharedFutures != nil || resolved.boxScore != nil {
                    relatedFutures = resolved
                    appliedOptionalGeneration[section] = generation
                }
            case .progression(let progression):
                if !suppressLateProgressionAfterInitialTimeout,
                   teamProgression == nil || progression.homeTeam != nil || progression.awayTeam != nil {
                    teamProgression = progression
                    appliedOptionalGeneration[section] = generation
                }
            case .lineMovement(let movement):
                lineMovement = movement
                appliedOptionalGeneration[section] = generation
            }
        }
        // Every load whose history read succeeded checks the chart against the
        // detail that load just adopted — also when the joined read was already
        // applied by an earlier load against an older detail. Deduplicated by key.
        // #10834: not for a load whose page was left — the repair is a new task
        // `stopRefresh()` never cancelled, and its pair re-plans the page. The
        // key stays unclaimed, so a return holding the same fold still repairs.
        if section == .history, payload != nil, visit == self.visit { requestChartRevisionRefreshIfNeeded() }
    }

    /// `awaitingOptionalSections: false` is the poll loop's: it returns once the
    /// detail is adopted and the page re-planned, leaving the optional reads to
    /// land on their own (#10833). Every other caller — open, return, pull to
    /// refresh — still returns only when every section has settled.
    @MainActor
    func load(fresh: Bool = true, awaitingOptionalSections: Bool = true) async {
        let isInitialReveal = (event == nil)
        loading = event == nil
        if isInitialReveal && awaitingOptionalSections {
            initialRevealSettled = false
        }
        let visit = self.visit
        if !isInitialReveal && awaitingOptionalSections && fresh {
            suppressLateProgressionAfterInitialTimeout = false
            suppressLateSeriesMatrixAfterInitialTimeout = false
            suppressLateGameMarketsAfterInitialTimeout = false
            suppressLateSegmentsAfterInitialTimeout = false
            showRelatedByTagAboveFutures15858 = false
            if let deferred = pendingGameMarketsAfterTimeout {
                pendingGameMarketsAfterTimeout = nil
                receiveGameMarkets(deferred)
            }
        }

        // Start (or join) secondary fetches immediately (they only need
        // eventId); each is applied by THIS load only after its own detail.
        let detailTaken = DetailTaken()
        let optional = OptionalSection.allCases.map { section in
            let shared = sharedOptionalRead(section)
            return Task { @MainActor [weak self] in
                let payload = await shared.read.value
                await detailTaken.wait()
                self?.applyOptional(section, payload, generation: shared.generation, visit: visit)
            }
        }

        // Await primary fetch (controls loading state)
        var tagTask: Task<Void, Never>?
        do {
            // An open, return or manual refresh asks for the current blend,
            // rather than renewing a 15s device/30s server detail lease. The existing
            // fresh endpoint coalesces reads; adopt still protects newer held
            // fold revisions and pushed prices from older responses. Routine
            // timer polls retain the ordinary server cache and its shared build.
            let fetched: EventDetail
            if fresh {
                fetched = try await client.fetchFreshEvent(id: eventId)
            } else {
                fetched = try await client.fetchEvent(id: eventId)
            }
            adopt(fetched)
            // #11253 — a load that showed the owed rail settles it; one that
            // did not leaves it to the pair scheduler, never to a new read here.
            _ = clearOwedInvalidationIfShown(
                served: LiveEventPriceReconciliation.pairedFoldRevision(in: fetched)
            )
            // A refusal retires the controller, not this page's eligibility for
            // push forever. Only a successful eligible detail may authorize another
            // attempt, at most once per fallback poll interval. Delivery callbacks
            // never retry, and an active/reconnecting transport remains its owner.
            if EventPriceStreaming.isEligible(fetched.status), EventPriceStreaming.isEligible(event?.status),
               stream?.state.stopped == true,
               let attemptedAt = lastStreamAttemptAt,
               now() - attemptedAt >= EventRefreshPlan.livePollInterval {
                stopStream()
            }
            error = nil

            if let sport = fetched.sport,
               let cat = Self.sportCategoryForKey(sport),
               relatedByTagItems == nil,
               awaitingOptionalSections {
                let client = self.client
                let tags = ["sport:\(cat.key)"]
                tagTask = Task { @MainActor [weak self] in
                    if let response = try? await client.fetchRelatedByTagFeed(tags: tags, limit: 9) {
                        guard let self else { return }
                        if self.initialRevealSettled && self.relatedFutures == nil {
                            self.showRelatedByTagAboveFutures15858 = true
                        }
                        self.relatedByTagItems = response.items
                    }
                }
            }
        } catch {
            self.error = error.localizedDescription
            logger.error("Failed to load event \(self.eventId): \(error)")
        }

        // #9657: a page returning with a pair still failed (`stopRefresh`
        // cancelled its retry) re-arms it. A load is not the pair, so it never
        // clears the failure itself.
        // #10834: not when the page was left while the detail was in flight
        // (a cancelled read lands here too, through the catch). The return
        // runs its own `load()`, which plans.
        if visit == self.visit {
            if pricePairRefreshFailed, pricePairRetryTask == nil { schedulePricePairRetry() }
            configureAutoRefresh()
        }
        detailTaken.open()

        // Clear `loading` as soon as the primary event detail has decoded so the
        // headline, score, number, and win-probability chart draw immediately (#14341).
        loading = false

        if event != nil {
            if isInitialReveal && awaitingOptionalSections {
                let pendingTag = tagTask
                let decodeCompletedAt = ContinuousClock.now
                let timedOut = await Self.awaitWithinBudget(optionalWaitBudget) {
                    for read in optional { await read.value }
                    await pendingTag?.value
                    await self.upgradeDelayedUnstartedHistoryIfNeeded()
                }
                let settledMs = decodeCompletedAt.duration(to: ContinuousClock.now)
                let ms = Int64(settledMs.components.seconds) * 1000 + settledMs.components.attoseconds / 1_000_000_000_000_000
                logger.info("Event \(self.eventId, privacy: .public) optional sections settled in \(ms, privacy: .public)ms (timedOut=\(timedOut, privacy: .public))")
                if teamProgression == nil {
                    suppressLateProgressionAfterInitialTimeout = true
                }
                if gameMarkets == nil {
                    suppressLateGameMarketsAfterInitialTimeout = true
                }
                if history == nil {
                    suppressLateSegmentsAfterInitialTimeout = true
                }
                if relatedFutures == nil {
                    suppressLateSeriesMatrixAfterInitialTimeout = true
                    if relatedByTagItems != nil {
                        showRelatedByTagAboveFutures15858 = true
                    }
                }
                initialRevealSettled = true
            } else if !initialRevealSettled {
                initialRevealSettled = true
            }
        }

        // Stamp the honest "last updated" moment once every section this load
        // asked for has settled — whether or not the caller waits for that.
        guard awaitingOptionalSections else {
            Task { @MainActor [weak self] in
                for read in optional { await read.value }
                await self?.upgradeDelayedUnstartedHistoryIfNeeded()
                self?.lastLoadedAt = Date()
            }
            return
        }
        for read in optional { await read.value }
        await tagTask?.value
        await upgradeDelayedUnstartedHistoryIfNeeded()
        lastLoadedAt = Date()
    }

    nonisolated struct SportCategory {
        let key: String
        let name: String
    }

    nonisolated static func sportCategoryForKey(_ sportKey: String) -> SportCategory? {
        let key = sportKey.lowercased()
        if key.hasPrefix("basketball_") { return SportCategory(key: "basketball", name: "Basketball") }
        if key.hasPrefix("americanfootball_") { return SportCategory(key: "football", name: "Football") }
        if key.hasPrefix("baseball_") { return SportCategory(key: "baseball", name: "Baseball") }
        if key.hasPrefix("icehockey_") { return SportCategory(key: "hockey", name: "Hockey") }
        if key.hasPrefix("soccer_") { return SportCategory(key: "soccer", name: "Soccer") }
        if key.hasPrefix("mma_") { return SportCategory(key: "mma", name: "MMA") }
        if key.hasPrefix("golf_") { return SportCategory(key: "golf", name: "Golf") }
        return nil
    }

    @MainActor
    @discardableResult
    private static func awaitWithinBudget(
        _ budget: Duration,
        operation: @escaping @MainActor () async -> Void
    ) async -> Bool {
        guard budget > .zero else { return true }
        nonisolated final class OnceGate: @unchecked Sendable {
            private let lock = NSLock()
            private var continuation: CheckedContinuation<Bool, Never>?
            private var finished = false
            private var timeoutTask: Task<Void, Never>?

            func arm(_ cont: CheckedContinuation<Bool, Never>) {
                lock.withLock {
                    if finished {
                        cont.resume(returning: false)
                    } else {
                        continuation = cont
                    }
                }
            }

            func setTimeout(_ task: Task<Void, Never>) {
                lock.withLock {
                    if finished {
                        task.cancel()
                    } else {
                        timeoutTask = task
                    }
                }
            }

            func complete(timedOut: Bool) {
                let (cont, timer): (CheckedContinuation<Bool, Never>?, Task<Void, Never>?) = lock.withLock {
                    guard !finished else { return (nil, nil) }
                    finished = true
                    let c = continuation
                    continuation = nil
                    let t = timeoutTask
                    timeoutTask = nil
                    return (c, t)
                }
                timer?.cancel()
                cont?.resume(returning: timedOut)
            }
        }

        let gate = OnceGate()
        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                gate.arm(continuation)
                let work = Task { @MainActor in
                    await operation()
                    gate.complete(timedOut: false)
                }
                let timer = Task {
                    try? await Task.sleep(for: budget)
                    _ = work
                    gate.complete(timedOut: true)
                }
                gate.setTimeout(timer)
            }
        } onCancel: {
            gate.complete(timedOut: true)
        }
    }

    /// One detail response into the page: every price, source and status rule a
    /// load applies, shared by `load()` and the #9051 re-read so the two can
    /// never disagree about what a response may overwrite.
    @MainActor
    private func adopt(_ response: EventDetail, recordsPriceActivity: Bool = true) {
        let prior = event
        // Compare the original lifecycle before pushed-final reconciliation.
        // A price clock never dates the score (#10866).
        var fetched = LiveEventScoreReconciliation.keepingNewerHeldScore(response, held: prior)
        if awaitingServedFinal {
            if EventState.isFinished(fetched.status) {
                awaitingServedFinal = false
            } else {
                // The detail payload is cached for up to 30s while live, so the
                // first load after a pushed final can still say `live`. The push
                // is the newer fact: keep it, take everything else, ask again.
                fetched.status = event?.status
            }
        }
        // #9051: a response older than the headline the page already holds
        // (by fold revision) keeps that headline and takes everything else.
        fetched = LiveEventPriceReconciliation.keepingNewerHeldHeadline(fetched, held: event)
        // Delivery can pause while a socket recovers. Keep its last
        // proven observation, but terminal refusal makes REST authoritative.
        // Check controller state here: error -> refusal need not emit a
        // second false delivery callback.
        let streamRecoverable = stream?.state.stopped == false
        fetched = LiveEventPriceReconciliation.preservingLiveStatus(
            latestPriceFrame, current: event, polled: fetched,
            streamRecoverable: streamRecoverable, now: Date(timeIntervalSince1970: now())
        )
        if LiveEventPriceReconciliation.shouldPreserve(
            latestPriceFrame, over: fetched, streamRecoverable: streamRecoverable
        ) {
            fetched = LiveEventPriceReconciliation.applying(
                latestPriceFrame, to: fetched, streamRecoverable: streamRecoverable
            )
        } else {
            // A newer REST reading, a refusal, or an unrankable response
            // retires the override. A later cache hit must not resurrect a
            // pushed price that REST has already superseded.
            latestPriceFrame = nil
            // Unknown or older REST may remain authoritative, but neither
            // erases a clock already proved by a served/pushed reading.
            // Otherwise its next stale replay could move the hero while
            // the chart correctly rejects that older point.
            if let servedAt = LiveEventPriceReconciliation.newestSourceDate(in: fetched),
               latestAcceptedPriceDate.map({ servedAt > $0 }) ?? true {
                latestAcceptedPriceDate = servedAt
            }
        }
        // Retiring an override must not erase an observation already known:
        // a later cache hit cannot make a replayed older source frame new.
        for (key, date) in LiveEventSourceReconciliation.observationDates(in: fetched) {
            if latestAcceptedSourceDates[key].map({ date > $0 }) ?? true {
                latestAcceptedSourceDates[key] = date
            }
        }
        fetched = LiveEventSourceReconciliation.reconciling(
            &latestSourceFrames, over: fetched, streamRecoverable: streamRecoverable
        )
        event = fetched
        // #10090 — the adopted detail is the authority on the fold's membership.
        // A change of it is a different fold: the old fold's preview authority
        // is retired (`BlendPreview.readerAfterMembership`) and its connection,
        // whose server-side composition is bound to the membership it opened
        // with, is closed so the caller's `configureAutoRefresh()` opens the new
        // fold. An unchanged membership records nothing and keeps the stream.
        // The first membership a visit adopts reopens too when this
        // connection's v3 open was refused for want of one (#11564).
        if let revision = LiveEventPriceReconciliation.pairedFoldRevision(in: fetched) {
            let members = Set(revision.rows.keys)
            let changed = BlendPreview.membershipReopens(blendPreviewReader, members: members)
            blendPreviewReader = BlendPreview.readerAfterMembership(blendPreviewReader, members: members)
            if changed {
                publishPreview(nil, at: previewNow())
                if stream != nil { stopStream() }
            }
        }
        LiveTimingSeam.readAdopted(prior: prior, fetched: fetched)
        if recordsPriceActivity, let prior, LivePriceActivity.isNewer(fetched, than: prior) {
            recordPriceActivity(from: prior, to: fetched)
        }
        probabilityAtLastLoad = fetched.currentOdds?.homeProbability
    }

    @MainActor
    private func recordPriceActivity(from prior: EventDetail, to current: EventDetail) {
        guard prior.id == current.id, EventPriceStreaming.isEligible(prior.status),
              EventPriceStreaming.isEligible(current.status) else { return }
        let before = LivePriceActivity.displayedPercents(in: prior)
        let after = LivePriceActivity.displayedPercents(in: current)
        guard after.home != nil || after.away != nil else { return }
        let beforeLabels = LivePriceActivity.wholeLabels(in: prior)
        let afterLabels = LivePriceActivity.wholeLabels(in: current)
        // #10090 C2 — the hero printed the displayed preview, when one showed,
        // not `prior`: 70% → 66% slides down even after a committed 50%.
        let beforePrinted = LivePriceActivity.displayedLabels(in: headline(prior))
        let afterPrinted = LivePriceActivity.displayedLabels(in: current)
        priceActivity = LivePriceActivity(
            sequence: (priceActivity?.sequence ?? 0) + 1,
            receivedAt: Date(timeIntervalSince1970: now()),
            homeProbability: current.currentOdds?.homeProbability,
            previousHomePercent: before.home, previousAwayPercent: before.away,
            homePercent: after.home, awayPercent: after.away,
            previousHomeLabel: beforeLabels.home, previousAwayLabel: beforeLabels.away,
            homeLabel: afterLabels.home, awayLabel: afterLabels.away,
            previousHomePrinted: beforePrinted.home, previousAwayPrinted: beforePrinted.away,
            homePrinted: afterPrinted.home, awayPrinted: afterPrinted.away
        )
    }

    // MARK: - #4974 stored checkpoints

    /// Read and adopt this finished game's stored checkpoints, once.
    ///
    /// Finite and caller-owned: nothing here starts a task, poll or observer,
    /// and `load()`, the refreshes and the stream never call it. The page calls
    /// it when it appears and again whenever its eligibility changes, and
    /// cancels the task it called it from when it disappears.
    ///
    /// `publicationJourney` is cleared on entry, before any await, so an old
    /// journey is never on the page while a new one is asked for or refused.
    /// Only a page holding this view model's own `eventId`, finished, asks at
    /// all; any other returns with the journey cleared and no request. A failed
    /// read, a refusal, or a cancelled or superseded call leaves it `nil` and
    /// touches nothing else — not `loading`, `error`, the price, its sources or
    /// receipt, `history`, `lastLoadedAt` or the retry state.
    @MainActor
    func adoptPublicationJourney() async {
        // Already cancelled: return before taking a generation, so a newer
        // result already on the page stays.
        guard !Task.isCancelled else { return }
        publicationGeneration += 1
        let generation = publicationGeneration
        if publicationJourney != nil { publicationJourney = nil }

        // A requested id and a served one are never the same game by
        // assumption: a page holding another event's detail refuses.
        let id = eventId
        guard let held = event, held.id == id, EventState.isFinished(held.status) else { return }

        let response: PublicationCheckpointsResponse
        do {
            response = try await client.fetchEventPublications(id: id)
        } catch {
            // Nothing to clear: this call cleared on entry and only a current
            // success writes. A superseded failure says nothing at all.
            guard generation == publicationGeneration else { return }
            logger.error("Checkpoint read failed for \(id): \(error)")
            return
        }
        // Rechecked after the await, whatever the provider did with
        // cancellation: a cancelled or superseded read, or a page no longer
        // holding this game, publishes nothing. Finished is `adopt`'s check.
        guard !Task.isCancelled, generation == publicationGeneration,
              let current = event, current.id == id else { return }
        switch PublicationJourney4974.adopt(
            response, expectedEventID: id, finished: EventState.isFinished(current.status)
        ) {
        case .success(let journey):
            publicationJourney = journey
        case .failure(let refusal):
            logger.info("Checkpoints refused for \(id): \(String(describing: refusal))")
        }
    }

    // MARK: - #9051 fold-revision re-read

    /// Ask for detail + history again because the held blend could not be
    /// ordered against what just arrived. See `revisionRefetchWindow`.
    @MainActor
    private func requestRevisionRefetch(resyncGeneration: Int? = nil) {
        if revisionRefetchTask != nil {
            if let resyncGeneration { pendingResyncGeneration = resyncGeneration }
            else { revisionRefetchPending = true }
            return
        }
        if let resyncGeneration { streamRefetchGeneration = resyncGeneration }
        let wait = lastRevisionRefetchAt.map { max(0, $0 + Self.revisionRefetchWindow - now()) } ?? 0
        let pause = sleep
        revisionRefetchTask = Task { @MainActor [weak self] in
            if wait > 0 { await pause(wait) }
            guard !Task.isCancelled, let self else { return }
            self.revisionRefetchPending = false
            self.lastRevisionRefetchAt = self.now()
            await self.rereadPricePair(resyncGeneration: resyncGeneration)
            guard !Task.isCancelled else { return }
            self.revisionRefetchTask = nil
            let pendingResync = self.pendingResyncGeneration
            self.pendingResyncGeneration = nil
            let currentResync = pendingResync == self.deliveryGeneration ? pendingResync : nil
            if self.revisionRefetchPending || currentResync != nil {
                self.revisionRefetchPending = false
                self.requestRevisionRefetch(resyncGeneration: currentResync)
            }
        }
    }

    /// #9268 — the detail alone, between the slow lane's full loads: the score,
    /// clock, period and status the stream does not carry.
    ///
    /// Through `adopt`, exactly as `load()` takes the same response, so a newer
    /// pushed price or a pushed final is kept over whatever the (cached) detail
    /// says and only the game state moves. Not a load: it does not stamp
    /// `lastLoadedAt`, which drives the refresh countdown, and it leaves the
    /// chart and markets to the full load that owns them.
    @MainActor
    private func rereadGameState() async {
        let visit = self.visit
        do {
            var fetched = try await client.fetchEvent(id: eventId)
            if pricePairRefreshFailed, EventPriceStreaming.isEligible(fetched.status), let held = event {
                // A clock-only success cannot publish the successful half of
                // a failed pair. Keep its complete price/source identity until
                // detail AND history recover, but take the new game state.
                fetched.currentOdds = held.currentOdds
                fetched.heroProbability = held.heroProbability
                fetched.heroProbabilitySource = held.heroProbabilitySource
                fetched.heroProbabilityObservedAt = held.heroProbabilityObservedAt
                fetched.winProbabilitySources = held.winProbabilitySources
                fetched.blendFoldRevision = held.blendFoldRevision
                fetched.sourceMark = held.sourceMark
                fetched.awaySourceMark = held.awaySourceMark
            }
            adopt(fetched, recordsPriceActivity: !pricePairRefreshFailed)
            error = nil
        } catch {
            self.error = error.localizedDescription
            logger.error("Game-state read failed for \(self.eventId): \(error)")
        }
        // A read that brings the final (or a suspension) has to re-plan the page
        // just as a load would; unchanged, this leaves the running loop alone.
        // Not a page left while it was reading (#10834).
        guard visit == self.visit else { return }
        configureAutoRefresh()
    }

    /// #11253 — whether the owed withdrawal is now on the page, clearing it if
    /// so. Only when the page holds the response's OWN revision did its rail
    /// replace the held one; that rail answers the withdrawal when it is not
    /// older than it (an incomparable fold is the authoritative read). A page
    /// that left the live blend owes no rail.
    @MainActor
    private func clearOwedInvalidationIfShown(served: FoldRevision?) -> Bool {
        guard let owed = owedInvalidation else { return true }
        let held = event.flatMap { LiveEventPriceReconciliation.pairedFoldRevision(in: $0) }
        let shown = held == nil || served.map { served in
            held.map { FoldRevision.compare($0, served) == .same } == true
                && FoldRevision.compare(served, owed) != .older
        } == true
        if shown {
            owedInvalidation = nil
            owedInvalidationRetriedAt = nil
        }
        return shown
    }

    /// One trailing pair per held revision while a withdrawal is owed. The
    /// same held revision a trailing pair already failed against asks nothing.
    @MainActor
    private func owesTrailingRailRead() -> Bool {
        guard let held = event.flatMap({ LiveEventPriceReconciliation.pairedFoldRevision(in: $0) }),
              owedInvalidationRetriedAt.map({ FoldRevision.compare(held, $0) != .same }) ?? true
        else { return false }
        owedInvalidationRetriedAt = held
        return true
    }

    // MARK: - #10090 reconcile control

    /// A validated `reconcile` control for this page. Registered whatever the
    /// held price's order — an older or equal floor after a newer sibling quote
    /// is still owed, because that quote proves neither its rail nor history.
    /// It writes nothing the page shows, earns no receipt or delivery, and asks
    /// only the coalesced pair (no task or timer per control). A finished page
    /// takes none: no control reopens a final.
    @MainActor
    private func receiveReconcile(_ control: LiveStreamReconcile) {
        guard control.eventId == eventId, let held = event, held.id == eventId,
              EventPriceStreaming.isEligible(held.status) else { return }
        // Before the paid-custody return: a reconnect's re-send is still this
        // connection's reconcile. Set only on change: each set publishes.
        if !connectReconcileSeen { connectReconcileSeen = true }
        blendPreviewReader = BlendPreview.readerAfterCommitFloor(blendPreviewReader, control.removalRev)
        publishPreview(blendPreviewReader.held, at: previewNow())
        // A paid custody delivered again (a reconnect's re-send) asks nothing,
        // unless it now names rows past the floor that paid it.
        if reconcileSettled.contains(where: { $0.custody == control.custodyId && $0.floor.covers(control.removalRev) }) {
            return
        }
        reconcileFloor = reconcileFloor.flatMap {
            FoldRevision($0.rows.merging(control.removalRev.rows, uniquingKeysWith: max))
        } ?? control.removalRev
        if reconcileOwedSince == nil { reconcileOwedSince = now() }
        if !reconcileOwedCustody.contains(control.custodyId) {
            reconcileOwedCustody.append(control.custodyId)
            if reconcileOwedCustody.count > Self.reconcileOwedCustodyMemory { reconcileOwedCustody.removeFirst() }
        }
        requestRevisionRefetch()
    }

    /// The floor is on the page. Its custody ids join the bounded paid memory.
    @MainActor
    private func settleReconcile() {
        guard let floor = reconcileFloor else { return }
        for custody in reconcileOwedCustody {
            reconcileSettled.removeAll { $0.custody == custody }
            reconcileSettled.append((custody, floor))
        }
        if reconcileSettled.count > Self.reconcileSettledMemory {
            reconcileSettled.removeFirst(reconcileSettled.count - Self.reconcileSettledMemory)
        }
        if let since = reconcileOwedSince {
            logger.info("Reconcile paid for \(self.eventId) after \(self.now() - since)s, \(self.reconcileMisses) unpaid pairs")
        }
        retireReconcile()
    }

    /// #10090 — read the committed rail back from the page actually written,
    /// in the same turn: only a page that holds `revision` as its live blend
    /// records it. Anything else leaves no proof.
    @MainActor
    private func recordCommittedRail(at revision: FoldRevision) {
        guard let page = event, LiveEventPriceReconciliation.pairedFoldRevision(in: page) == revision else {
            committedRail = nil
            return
        }
        committedRail = .init(revision: revision, sources: Set((page.winProbabilitySources ?? [:]).keys))
    }

    /// Dropped without payment, with a named owner: the reader left
    /// (`stopRefresh` — the return's fresh `load()` and the next connection's
    /// re-delivered custody own it), or the page left the priced states (a
    /// served final or non-priced status is itself the authoritative read, and
    /// a pushed final keeps the live cadence until `awaitingServedFinal`'s load
    /// serves it).
    @MainActor
    private func retireReconcile() {
        reconcileFloor = nil
        reconcileOwedSince = nil
        reconcileMisses = 0
        reconcileOwedCustody.removeAll()
    }

    /// Detail and history only — the two payloads that carry the blend and its
    /// revision. Not a `load()`: that is six requests and owns `lastLoadedAt`.
    @MainActor
    private func rereadPricePair(resyncGeneration: Int? = nil) async {
        let client = self.client
        let id = eventId
        // Capture a resync's owner when queued, not after its throttle wait:
        // losing delivery during that wait cannot turn it into an unowned read.
        let requestedGeneration = resyncGeneration ?? streamRefetchGeneration
        let pushesAtRequest = acceptedPushCount
        let answersAsks = priceReadAsks
        let requestedRange = effectiveHistoryRange()
        async let detailRead = client.fetchFreshEvent(id: id)
        async let historyRead = client.fetchFreshEventHistory(id: id, hours: 168, range: requestedRange)
        do {
            // A failed half cannot publish its sibling alone or earn a receipt.
            // Keep the held pair until both reads finish, then use the existing
            // revision/removal reconciliation against the baseline at adoption.
            let (fetched, h) = try await (detailRead, historyRead)
            guard !Task.isCancelled else { return }
            let prior = event
            let priorActivity = priceActivity?.sequence
            let priorRevision = event.flatMap { LiveEventPriceReconciliation.pairedFoldRevision(in: $0) }
            let recordsActivity = requestedGeneration == nil || (
                requestedGeneration == deliveryGeneration && streamRefetchGeneration == requestedGeneration
            )
            let served = LiveEventPriceReconciliation.pairedFoldRevision(in: fetched)
            adopt(fetched, recordsPriceActivity: recordsActivity)
            history = h
            appliedHistoryRequestRange = requestedRange
            await upgradeDelayedUnstartedHistoryIfNeeded()
            priceReadAnswered = max(priceReadAnswered, answersAsks)
            // #10090 — an ordinary history read issued before this pair landed
            // is refused after it (`applyOptional`). On a live page it is a build
            // from before the pair, and at the same edge the chart would take it
            // after the floor was paid, drawing a withdrawn source again.
            appliedOptionalGeneration[.history] = optionalReadGeneration
            let historyDrawn = historyIsDrawn
            var deliveredPrice = false
            if recordsActivity { pricePairRefreshFailed = false }
            // An opening/consensus hero first becomes a stream-proven blend
            // through this pair. Require its own revision to cover the frame
            // that requested it; never borrow a revision from the old label.
            if requestedGeneration == deliveryGeneration,
               streamRefetchGeneration == requestedGeneration,
               let requested = provenanceRefetchFrame?.rev?.revision,
               let current = event,
               let adopted = LiveEventPriceReconciliation.pairedFoldRevision(in: current),
               requested.rows.allSatisfy({ key, revision in
                   adopted.rows[key].map { $0 >= revision } ?? false
               }) {
                streamHasPushedPrice = true
                deliveredPrice = true
                streamRefetchGeneration = nil
                provenanceRefetchFrame = nil
                if let prior, priceActivity?.sequence == priorActivity {
                    recordPriceActivity(from: prior, to: current)
                }
            }
            if requestedGeneration == deliveryGeneration,
               streamRefetchGeneration == requestedGeneration,
               let priorRevision, let current = event,
               let revision = LiveEventPriceReconciliation.pairedFoldRevision(in: current),
               FoldRevision.compare(revision, priorRevision) == .newer {
                streamHasPushedPrice = true
                deliveredPrice = true
                streamRefetchGeneration = nil
            }
            // #10643 — a frame that landed during this read and is not covered
            // by the pair just adopted would otherwise be lost until another
            // frame or the poll. It becomes the provenance of one trailing pair.
            if let trailing = trailingProvenanceFrame {
                trailingProvenanceFrame = nil
                let covered = trailing.rev?.revision.flatMap { requested in
                    event.flatMap { LiveEventPriceReconciliation.pairedFoldRevision(in: $0) }.map { adopted in
                        requested.rows.allSatisfy { key, revision in
                            adopted.rows[key].map { $0 >= revision } ?? false
                        }
                    }
                } ?? false
                if !covered {
                    provenanceRefetchFrame = trailing
                    streamRefetchGeneration = deliveryGeneration
                    revisionRefetchPending = true
                }
            }
            // #11253 — a withdrawal this pair did not put on the page (a newer
            // pushed quote kept the held rail, or the response predates it)
            // owes one trailing pair, through the same coalesced scheduler.
            if !clearOwedInvalidationIfShown(served: served), owesTrailingRailRead() {
                streamRefetchGeneration = deliveryGeneration
                revisionRefetchPending = true
            }
            // #10090 — the reconcile floor is paid only when this pair is what
            // the page now shows, its history included: a payload the chart
            // refuses (`historyIsDrawn`) proves nothing the reader can see.
            // Otherwise it stays owed for the retry below.
            if let floor = reconcileFloor {
                if historyDrawn, LiveEventPriceReconciliation.reconcileFloorShown(
                    floor, served: fetched, servedHistory: h, page: event
                ) || LiveEventPriceReconciliation.reconcileFloorShownByCommittedRail(
                    floor, committedRail: committedRail, servedHistory: h, page: event
                ) {
                    settleReconcile()
                } else {
                    reconcileMisses += 1
                }
            }
            // #10468 — the pair the CURRENT connection asked for put a covered
            // or newer price on the page: that is a delivery, and the only way
            // a folded hero (which refuses every raw frame) can renew it. A
            // retired connection's pair, an unchanged one and a failed one
            // never reach here. After both reads are committed, so the
            // delivering callback re-plans from the adopted pair.
            if deliveredPrice { stream?.acknowledgeAcceptedPrice() }
            configureAutoRefresh()
        } catch {
            guard !Task.isCancelled else { return }
            // A retired connection's failure cannot darken its successor, and
            // #9657: nor can a read overtaken by a newer accepted push — that
            // push already put a price on the page later than this read asked.
            if requestedGeneration == nil || requestedGeneration == deliveryGeneration,
               acceptedPushCount == pushesAtRequest {
                pricePairRefreshFailed = true
                pricePairFailures += 1
                streamHasPushedPrice = false
                configureAutoRefresh()
            }
            // A failure never pays a reconcile floor, whoever owns the retry.
            if reconcileFloor != nil { reconcileMisses += 1 }
            logger.error("Price-pair read failed for \(self.eventId): \(error)")
        }
        rearmPricePairRetry()
        requestChartRevisionRefreshIfNeeded()
    }

    /// #9657 — after every completed pair read: recovered clears the retry,
    /// still failed schedules the next re-ask on the backoff. Also run when a
    /// read ends without a verdict (a retired connection's), so a page still
    /// marked failed is never left with nobody asking again.
    @MainActor
    private func rearmPricePairRetry() {
        pricePairRetryTask?.cancel()
        pricePairRetryTask = nil
        guard pricePairRefreshFailed else {
            pricePairFailures = 0
            scheduleReconcileRetryIfOwed()
            return
        }
        schedulePricePairRetry()
    }

    /// #10090 — the unpaid reconcile floor's re-ask, in the pair-retry slot
    /// (`reconcileRetryDelays`). A failed pair's own retry owns the re-ask
    /// while it runs; its pair re-checks the floor. Re-armed only by a
    /// completed pair, so arriving prices cannot keep postponing it.
    @MainActor
    private func scheduleReconcileRetryIfOwed() {
        guard reconcileFloor != nil, reconcileMisses > 0 else { return }
        let delays = Self.reconcileRetryDelays
        let delay = delays[min(reconcileMisses, delays.count) - 1]
        let pause = sleep
        pricePairRetryTask = Task { @MainActor [weak self] in
            await pause(delay)
            guard !Task.isCancelled, let self else { return }
            guard self.reconcileFloor != nil, EventPriceStreaming.isEligible(self.event?.status) else {
                self.pricePairRetryTask = nil
                return
            }
            self.requestRevisionRefetch()
        }
    }

    @MainActor
    private func schedulePricePairRetry() {
        let delay = EventRefreshPlan.pricePairRetryDelay(afterFailures: max(1, pricePairFailures))
        let pause = sleep
        pricePairRetryTask = Task { @MainActor [weak self] in
            await pause(delay)
            guard !Task.isCancelled, let self, self.pricePairRefreshFailed else { return }
            // A page that left the priced states (a final) stops asking; the
            // next `load()` re-arms if it ever returns.
            guard EventPriceStreaming.isEligible(self.event?.status) else {
                self.pricePairRetryTask = nil
                return
            }
            // Through the coalescing reader, so a frame-triggered read already
            // in flight absorbs this one instead of stacking a second pair.
            self.requestRevisionRefetch()
        }
    }

    /// A pushed price newer than anything held proves delivery on its own.
    @MainActor
    private func acceptPushedPrice() {
        acceptedPushCount += 1
        guard pricePairRefreshFailed else { return }
        pricePairRefreshFailed = false
        rearmPricePairRetry()
    }

    @MainActor
    private func requestChartRevisionRefreshIfNeeded() {
        guard let key = LiveEventPriceReconciliation.chartRevisionRefreshKey(
            event: event, history: history, liveBlend: liveBlend
        ), key != requestedChartRevisionKey else { return }
        requestedChartRevisionKey = key
        requestRevisionRefetch()
    }

    @MainActor
    private func configureAutoRefresh() {
        startClockExchangeIfAsked()

        // Open-contract prices can move before play or during a suspension.
        // The server owns contract/window admission; a refusal keeps polling.
        if EventPriceStreaming.isEligible(event?.status) {
            startStreamIfNeeded()
        } else {
            stopStream()
            retireReconcile()
        }

        // Decided AFTER the socket work, never before it: `stopStream()` clears
        // `streamDelivering`, and that is an input. Reading it first would let a
        // page that just lost its stream keep the slow push cadence.
        if let until = scoreCatchUpUntil, now() >= until { scoreCatchUpUntil = nil }
        let plan: EventRefreshPlan = awaitingServedFinal
            ? .poll(every: EventRefreshPlan.livePollInterval)
            : EventRefreshPlan.decide(
                status: event?.status,
                streamDelivering: streamDelivering && !pricePairRefreshFailed,
                commenceTime: event?.commenceTime?.asDate,
                now: Date(timeIntervalSince1970: now()),
                catchingUp: scoreCatchUpUntil != nil
            )

        guard case .poll(let interval) = plan else {
            refreshTask?.cancel()
            refreshTask = nil
            installedPlan = nil
            return
        }

        // IDEMPOTENT. `load()` calls this, and the poll loop calls `load()`, so
        // an unconditional cancel here would have every cycle cancel the very
        // task it is running inside and build a new one. Leaving an unchanged
        // plan alone also means the interval a running loop is sleeping on is
        // always the interval its plan names.
        if installedPlan == plan, refreshTask != nil { return }

        refreshTask?.cancel()
        // A `@MainActor` Task loop rather than a `Timer`, for the same reason as
        // the tick loop below: this method is main-actor isolated, and a
        // `Timer`'s `@Sendable` block cannot reach a non-Sendable view model
        // across that boundary without the compiler saying so.
        //
        // The gap is measured BETWEEN detail reads rather than on the wall
        // clock, so a detail that takes longer than the interval on a slow
        // network never stacks a second one on top of itself. The optional
        // sections are not waited for (#10833): each owns one read in flight,
        // which a later slot joins rather than repeats.
        //
        // #9268 — ONE loop, cut into slots, rather than a second loop for the
        // detail: two loops would each sleep, each re-plan, and could each run
        // a read on top of the other's. On the pushed slow lane every slot but
        // the last re-reads the game state alone; every other plan is one slot.
        let wait = sleep
        let slots = EventRefreshPlan.slots(for: plan)
        let gap = interval / Double(slots)
        refreshTask = Task { @MainActor [weak self] in
            var slot = 0
            while !Task.isCancelled {
                await wait(gap)
                guard !Task.isCancelled, let self else { return }
                slot += 1
                if self.pricePairRefreshFailed {
                    // Keep the game clock moving; the pair itself is re-asked
                    // by `pricePairRetryTask` alone (#9657), not on this slot.
                    await self.rereadGameState()
                } else if slot < slots {
                    await self.rereadGameState()
                } else {
                    slot = 0
                    await self.load(fresh: false, awaitingOptionalSections: false)
                }
            }
        }
        installedPlan = plan
    }

    /// The kit's periodic exchange (`clockExchangeArgument`): one loop per
    /// visit, started with the page's refresh and stopped with it.
    @MainActor
    private func startClockExchangeIfAsked() {
        guard clockExchangePeriodic, clockExchangeTask == nil else { return }
        let wait = sleep
        clockExchangeTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                await wait(Self.clockExchangePeriod)
                guard !Task.isCancelled, let self else { return }
                try? await self.client.clockExchange(eventId: self.eventId)
            }
        }
    }

    @MainActor
    func stopRefresh() {
        marketDelivery.setVisible(false)
        refreshTask?.cancel()
        refreshTask = nil
        clockExchangeTask?.cancel()
        clockExchangeTask = nil
        revisionRefetchTask?.cancel()
        revisionRefetchTask = nil
        revisionRefetchPending = false
        pricePairRetryTask?.cancel()
        pricePairRetryTask = nil
        // Cleared with the task it describes. Leaving it set would have
        // `currentRefreshPlan` name a cadence nothing is running at, and the
        // idempotence check above read a stale plan on the way back in.
        installedPlan = nil
        visit += 1
        stopStream()
        retireReconcile()
    }

    // MARK: - Live push

    @MainActor
    private func startStreamIfNeeded() {
        guard stream == nil else { return }
        let id = eventId
        let make = makeStreamHandle
        let controller = LiveStreamController(
            open: {
                if let make { return try make(id) }
                let transport = try LiveEventStreamTransport(eventId: id, authorityPreviews: true)
                transport.connect()
                return transport
            },
            now: now,
            onFrame: { [weak self] frame in self?.apply(frame) },
            onDeliveringChange: { [weak self] delivering in
                guard let self else { return }
                self.streamDelivering = delivering
                // Cleared on the way DOWN only. The way up IS the adopted
                // price (#10468: `apply` or the pair acknowledges only after
                // committing it), so clearing there would erase the price that
                // just earned it.
                if !delivering {
                    self.streamHasPushedPrice = false
                    // The next 20 s beat re-sends this; the connection's
                    // reconcile is not re-sent, so it stays (#11772 R4).
                    self.streamConfirmedAt = nil
                    self.streamActivityAt = nil
                    self.deliveryGeneration += 1
                    self.streamRefetchGeneration = nil
                    self.pendingResyncGeneration = nil
                    self.provenanceRefetchFrame = nil
                    self.trailingProvenanceFrame = nil
                    self.priceReadAnswered = self.priceReadAsks
                    self.awaitingFoldedResult = false
                    self.endFloorHandover()
                    // The dot and fast polling reflect the outage immediately.
                    // A recoverable outage does not invalidate a price already
                    // observed; load() checks terminal refusal before using it.
                }
                // Re-decide the poll on every transition, in BOTH directions.
                // Only reacting to the good one would leave the page frozen the
                // first time a stream went quiet.
                //
                // Not when the page itself is stopping the stream (#10834). Its
                // caller re-plans on its own: `configureAutoRefresh` and `load()`
                // plan after `stopStream()`, and `stopRefresh()` must not plan at
                // all. Re-planning here, with `stream` not yet cleared, installed
                // a fresh 30 s poll on a page the reader had just left.
                guard !self.stoppingStream else { return }
                self.configureAutoRefresh()
            },
            onResync: { [weak self] in
                guard let self, EventPriceStreaming.isEligible(self.event?.status) else { return }
                // A resync has no price/revision to adopt or acknowledge. The
                // existing coalesced fresh pair keeps last-good on failure and
                // acknowledges only a newer price for this delivery generation.
                self.priceReadAsks += 1
                self.requestRevisionRefetch(resyncGeneration: self.deliveryGeneration)
            },
            onReconcile: { [weak self] control in self?.receiveReconcile(control) },
            // #11564: v3 only. A legacy `preview` is never read, so a server that
            // does not speak v3 leaves this page committed-only.
            onPreviewFloor: { [weak self] raw in self?.receivePreviewFloor(raw) },
            onPreviewInvalidate: { [weak self] in
                guard let self else { return }
                self.blendPreviewReader.held = nil
                self.publishPreview(nil, at: self.previewNow())
            },
            onPreviewOpenV3: { [weak self] raw in self?.receivePreviewOpenV3(raw) },
            onPreviewV3: { [weak self] raw, receivedAt in self?.receivePreviewV3(raw, receivedAt: receivedAt) },
            // Every connection boundary, and only those: the reconcile it
            // carried belongs to the connection that ended (#11772 R4).
            onPreviewReset: { [weak self] in
                guard let self else { return }
                if self.connectReconcileSeen { self.connectReconcileSeen = false }
                self.clearPreview()
            },
            onConfirmedAt: { [weak self] confirmed in
                guard let self else { return }
                if self.streamConfirmedAt.map({ confirmed > $0 }) ?? true { self.streamConfirmedAt = confirmed }
            },
            onActivityAt: { [weak self] activity in
                guard let self else { return }
                if self.streamActivityAt.map({ activity > $0 }) ?? true { self.streamActivityAt = activity }
            },
            onUpdates: { [weak self] updates in self?.updateStream.add(updates) },
            deliversFoldedQuotes: true
        )
        stream = controller
        lastStreamAttemptAt = now()
        controller.start()
        // The controller's clock is driven, not ambient — see its own note. The
        // owner is what advances it.
        //
        // A `@MainActor` Task loop rather than a `Timer`: the controller is main-
        // actor isolated, so a `Timer`'s `@Sendable` block cannot reach it without
        // crossing an isolation boundary it has no business crossing (and the
        // compiler says so). This stays on one actor from end to end.
        streamTickTask = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(
                    nanoseconds: UInt64(LiveStreamTiming.tickInterval * 1_000_000_000)
                )
                guard !Task.isCancelled, let self, self.stream != nil else { return }
                self.tickStream()
            }
        }
    }

    /// One turn of the stream's clock — what the loop above does every
    /// `LiveStreamTiming.tickInterval`. Internal so a test can carry a held page
    /// across the data-silence budget on a clock it owns (#10468) instead of
    /// waiting on a real one.
    @MainActor
    func tickStream() {
        stream?.tick()
    }

    @MainActor
    private func stopStream() {
        deliveryGeneration += 1
        streamRefetchGeneration = nil
        pendingResyncGeneration = nil
        provenanceRefetchFrame = nil
        trailingProvenanceFrame = nil
        priceReadAnswered = priceReadAsks
        owedInvalidation = nil
        owedInvalidationRetriedAt = nil
        awaitingFoldedResult = false
        streamHasPushedPrice = false
        streamConfirmedAt = nil
        streamActivityAt = nil
        updateStream.clear()
        if connectReconcileSeen { connectReconcileSeen = false }
        streamTickTask?.cancel()
        streamTickTask = nil
        stoppingStream = true
        stream?.stop()
        stoppingStream = false
        stream = nil
        streamDelivering = false
        latestPriceFrame = nil
        latestSourceFrames.removeAll()
        clearPreview()
    }

    // MARK: - Provisional headline (#10090)

    /// `event` with the held provisional blend on its hero, or `event` itself
    /// (committed truth) when none applies — a newer committed revision, a
    /// incompatible fold or non-blend hero, a changed status or an expired preview.
    @MainActor
    func headline(_ event: EventDetail) -> EventDetail {
        if LiveEventPriceReconciliation.hasDrawChance(event.currentOdds) { return event }
        return BlendPreview.overlay(event, blendPreview, now: previewNow())
    }

    /// Whether `headline(event)` prints a preview: the published state through
    /// its display gate. A preview the committed revision has passed, or whose
    /// lifetime ended, stays in `blendPreview` until its expiry task runs but
    /// prints nothing.
    @MainActor
    func displaysPreview(_ event: EventDetail) -> Bool {
        if LiveEventPriceReconciliation.hasDrawChance(event.currentOdds) { return false }
        return BlendPreview.displayed(blendPreview, held: event, now: previewNow()) != nil
    }

    /// The clock of the probability `headline(event)` prints: the preview's
    /// observation time while one shows (nil when unknown), else the committed
    /// one. Source-age warnings keep reading the committed clocks.
    @MainActor
    func displayedProbabilityObservedAt(_ event: EventDetail) -> Date? {
        if LiveEventPriceReconciliation.hasDrawChance(event.currentOdds) {
            return event.heroProbabilityObservedAt?.asDate
        }
        return BlendPreview.displayedObservedAt(blendPreview, held: event, now: previewNow(),
                                                committed: event.heroProbabilityObservedAt?.asDate)
    }

    /// #10090 decision J — the stream's `confirmed_at`, when it is about the
    /// number this page shows; else nil, which is exactly today's page.
    ///
    /// The server's promise covers every price it PUBLISHED, so it holds for
    /// the reader only while the page shows the newest of those. The stream
    /// sends its connect replay before the first confirmation (live R3), so a
    /// replayed raw price is already adopted when one arrives. What remains is
    /// checked here:
    ///   * this connection's connect `reconcile` has arrived: it registers the
    ///     committed revision as a floor, which is the only witness for a
    ///     served price too old to replay, and the first heartbeat can precede
    ///     it;
    ///   * no newer price is owed — a folded result, a re-read, a trailing
    ///     frame, a withdrawal, a reconcile floor or a commit floor the shown
    ///     revision does not cover means the confirmed price is not yet the
    ///     one on screen;
    ///   * no preview is showing a different number: previews carry no
    ///     confirmation of their own (live's contract, "previews are not
    ///     covered"), so a preview that prints the committed number it rides on
    ///     is the confirmed number, and any other preview keeps its own clock
    ///     (build 94: J vanished whenever a preview was up, which is exactly
    ///     while prices keep arriving — Alex's decision J).
    /// Never moved back (a 20 s beat may repeat an older value); cleared with
    /// the delivery that carried it.
    @MainActor
    func confirmedAtCoveringShown(_ event: EventDetail) -> Date? {
        guard let streamConfirmedAt, connectReconcileSeen, !owesNewerPrice else { return nil }
        if displaysPreview(event) {
            let shown = LivePriceActivity.displayedLabels(in: headline(event))
            let committed = LivePriceActivity.displayedLabels(in: event)
            guard shown.home != nil, shown.home == committed.home, shown.away == committed.away else { return nil }
        }
        return streamConfirmedAt
    }

    /// The clock the page ages its number by: max(the displayed observation,
    /// a confirmation of it). Without one, `displayedProbabilityObservedAt`.
    @MainActor
    func displayedProbabilityAgeClock(_ event: EventDetail) -> Date? {
        let observed = displayedProbabilityObservedAt(event)
        guard let confirmed = confirmedAtCoveringShown(event) else { return observed }
        return observed.map { max($0, confirmed) } ?? confirmed
    }

    /// The confirmation the details say aloud: only when it is newer than the
    /// observation, so it never repeats or contradicts that clock.
    @MainActor
    func displayedConfirmation(_ event: EventDetail) -> Date? {
        guard let confirmed = confirmedAtCoveringShown(event) else { return nil }
        if let observed = displayedProbabilityObservedAt(event), observed >= confirmed { return nil }
        return confirmed
    }

    /// #10090 decision J — a newer price than the one shown is still on its way.
    ///
    /// Build 94 (b93 hold): a read in flight is not itself owed: only one
    /// asked because a frame could not be ordered (`priceReadAsks`). And a
    /// reconcile floor the shown revision already covers owes its rail and
    /// history proof (still paid by its pair), not a price — the page opened
    /// on that revision. Web's `confirmationOwed` reads floors the same way.
    private var owesNewerPrice: Bool {
        awaitingFoldedResult || priceReadAsks > priceReadAnswered
            || provenanceRefetchFrame != nil || trailingProvenanceFrame != nil
            || owedInvalidation != nil || owesReconcileFloorPrice || owesCommitFloor
    }

    /// A reconcile floor the shown paired revision does not cover (or no
    /// revision shown): the served price may be older than the floor.
    private var owesReconcileFloorPrice: Bool {
        guard let floor = reconcileFloor else { return false }
        guard let shown = event.flatMap(LiveEventPriceReconciliation.pairedFoldRevision(in:)) else { return true }
        return !shown.covers(floor)
    }

    /// #10090 C1 — a commit floor (a `fold_preview_floor`, or a reconcile's
    /// revision) the shown paired revision does not cover: that commit's value
    /// is owed, and its raw frame or result may not have arrived yet. Live's
    /// contract: `confirmed_at` vouches for the server's newest commit, never
    /// for an older revision once a floor names a newer one. Ends only when a
    /// result or load covers every floor; a dropped preview is not coverage.
    private var owesCommitFloor: Bool {
        guard let floors = blendPreviewReader.floors, !floors.rows.isEmpty else { return false }
        guard let shown = event.flatMap(LiveEventPriceReconciliation.pairedFoldRevision(in:)) else { return true }
        return !shown.covers(floors)
    }

    /// `liveBlend` with the displayed preview projected onto its end, for the
    /// chart to draw (`BlendPreview.chartFrames`). Never stored.
    @MainActor
    func chartFrames(_ event: EventDetail) -> [LiveBlendPoint] {
        EventAtlasLivePath11666.overlaidChartFrames(
            frames: liveBlend,
            history: history,
            preview: blendPreview,
            event: event,
            now: previewNow()
        )
    }

    /// What the hero and chart print, for the timing seam's view marks
    /// (`LiveTimingSeam.presented`); `.idle` while nothing records. `chart` is
    /// what the page hands its probability chart that cuts its points; read
    /// only while recording.
    ///
    /// Evaluated with every body. With no preview displayed, `headline` and
    /// `displayedProbabilityObservedAt` return the committed value at their
    /// first guard, so it reads those directly: no copy, no projection. The
    /// chart's end is worked out by the chart's own rule, each half once per
    /// change of its inputs, not once per body: `chartFrames` (the preview's
    /// projection, or the committed headline's marker over an older pin,
    /// `BlendPreview.headlineOverOlderPin`) extended over the read
    /// (`OddsChartView.extendingToLiveEdge`, `timingChartEnd`); then cut to
    /// the chart's window and past its drawable gate (`timingDrawnEnd`),
    /// ending where the blend line ends (`OddsChartView.drawnBlendEnd`). A
    /// live window's end moves with the clock, so that second half is redone
    /// on most bodies while recording, over the blend's points alone. A
    /// buffer frame at or behind the read's edge is not drawn there, so the
    /// end is then the read's point. Each end is named by its own provenance
    /// (`LiveTimingSeam.drawnChartEnd`). No history, or one the chart refused
    /// (`historyIsDrawn`): the chart's points are not this model's to know,
    /// so no end is named.
    @MainActor
    func timingPresented(_ event: EventDetail, chart: @autoclosure () -> TimingChartWindow) -> LiveTimingSeam.Presented {
        guard LiveTimingSeam.isRecording else { return .idle }
        let shown = BlendPreview.displayed(blendPreview, held: event, now: previewNow())
        let chart = chart()
        let window = OddsChartView.drawnWindow(
            status: event.status, commenceTime: event.commenceTime, history: history,
            forcedDomain: chart.forcedDomain, legacyDataDomain: chart.legacyDataDomain,
            selectedRange: chart.selectedRange,
            playStart: { timingPlayStart(scheduled: $0, sportKey: event.sport) })
        let key = TimingChartKey(state: shown == nil ? nil : blendPreview, shown: shown,
                                 hero: event.heroProbability, heroObservedAt: event.heroProbabilityObservedAt,
                                 revision: LiveEventPriceReconciliation.pairedFoldRevision(in: event),
                                 committedEnd: liveBlend.last, committedCount: liveBlend.count,
                                 history: historyGeneration)
        if timingChartEnd?.key != key {
            let frames = chartFrames(event)
            // In the order the plot draws them (`enrichWithGameState` sorts by date).
            let blend = historyIsDrawn ? history.map { history in
                OddsChartView.extendingToLiveEdge(timingServedBlend(history), with: frames, history: history)
                    .sorted { $0.date < $1.date }
            } : nil
            // Only a displayed preview projects; a committed page's extra point is the marker.
            timingChartEnd = (key, blend, frames, shown != nil && frames.count > liveBlend.count)
            timingDrawnMemo = nil
        }
        let cut = TimingCutKey(status: event.status, window: window, journey: chart.journey)
        if timingDrawnMemo?.key != cut {
            timingDrawnMemo = (cut, timingChartEnd?.blend.flatMap { timingDrawnEnd($0, cut, eventId: event.id) })
        }
        let drawn = timingDrawnMemo?.drawn, frames = timingChartEnd?.frames ?? []
        guard shown != nil, let state = blendPreview else {
            return LiveTimingSeam.presented(
                committed: event, headline: event, observed: event.heroProbabilityObservedAt?.asDate,
                drawn: drawn, frames: frames, projected: false, preview: nil, history: history)
        }
        return LiveTimingSeam.presented(
            committed: event, headline: headline(event), observed: state.observedAt,
            drawn: drawn, frames: frames, projected: timingChartEnd?.projected ?? false,
            preview: LiveTimingSeam.previewBasis(of: state, in: blendPreviewReader), history: history)
    }

    /// #10090 — what the page hands its probability chart that decides which
    /// points it draws (`OddsChartView.drawnWindow`, `checkpointMount`): its
    /// forced and legacy windows, the page's All / Since Start choice and the
    /// journey it may mount. The page's own values, for the timing seam.
    struct TimingChartWindow: Equatable {
        let forcedDomain: ClosedRange<Date>?
        let legacyDataDomain: ClosedRange<Date>?
        let selectedRange: OddsTimeRange
        let journey: PublicationJourney4974.Journey?
    }

    /// The blend line's end among `blend` (sorted as the plot sorts it) as
    /// the chart draws it: cut to its window (`OddsChartView.drawnPoints`) and
    /// past its drawable gate (`chartIsDrawable`). Nil when that chart shows
    /// its empty state, or mounts a finished game's checkpoints (#4974): it
    /// then draws the mount's plan, and which point ends it is not known here.
    @MainActor
    private func timingDrawnEnd(_ blend: [ChartDataPoint], _ cut: TimingCutKey, eventId: Int) -> ChartDataPoint? {
        let drawn = OddsChartView.drawnPoints(blend, window: cut.window)
        guard !OddsChartView.mountsPublicationCheckpoints(journey: cut.journey, eventId: eventId,
                                                          status: cut.status, points: drawn),
              OddsChartView.chartIsDrawable(drawn, mount: nil)
        else { return nil }
        return OddsChartView.drawnBlendEnd(drawn)
    }

    /// Everything `chartFrames` reads: the displayed preview and value (which
    /// carry the page and clock; nil while none shows), the committed
    /// headline an older pin's marker carries, the committed line's end and
    /// the history read (whose generation also moves `historyIsDrawn`).
    private struct TimingChartKey: Equatable {
        let state: BlendPreviewState?
        let shown: Double?
        let hero: Double?
        let heroObservedAt: String?
        let revision: FoldRevision?
        let committedEnd: LiveBlendPoint?
        let committedCount: Int
        let history: Int
    }

    /// The timing seam's last extended blend (nil: no history the chart
    /// draws), the frames it was extended with, and whether the last of them
    /// is the preview's projection. Diagnostic only: the chart itself always
    /// calls `chartFrames`.
    private var timingChartEnd: (key: TimingChartKey, blend: [ChartDataPoint]?, frames: [LiveBlendPoint],
                                 projected: Bool)?

    /// Everything the chart's cut and drawable gate read besides its points.
    private struct TimingCutKey: Equatable {
        let status: String?
        let window: OddsChartView.DrawnWindow
        let journey: PublicationJourney4974.Journey?
    }

    /// The end `timingDrawnEnd` last found in `timingChartEnd`'s blend, and
    /// the cut it found it under. Cleared whenever that blend is rebuilt.
    private var timingDrawnMemo: (key: TimingCutKey, drawn: ChartDataPoint?)?

    /// The read's served blend points (`OddsChartView.servedBlendPoints`),
    /// once per payload. Only the blend: every step `extendingToLiveEdge`
    /// takes towards the blend line's end, and the cut and the gate on a
    /// chart that draws one, read `aggregate` points alone.
    private var timingServedMemo: (generation: Int, points: [ChartDataPoint])?

    @MainActor
    private func timingServedBlend(_ history: EventHistoryResponse) -> [ChartDataPoint] {
        if let memo = timingServedMemo, memo.generation == historyGeneration { return memo.points }
        let points = OddsChartView.servedBlendPoints(from: history)
        timingServedMemo = (historyGeneration, points)
        return points
    }

    /// `ObservedPlayStart.cut` for the chart's window, once per payload,
    /// scheduled start and sport (the chart's `observedPlayStart`): a scan of
    /// every ESPN and win-probability row, which every body may not repeat.
    private var timingPlayStartMemo: (generation: Int, scheduled: Date, sportKey: String?, cut: Date?)?

    @MainActor
    private func timingPlayStart(scheduled: Date, sportKey: String?) -> Date? {
        guard let history else { return nil }
        if let memo = timingPlayStartMemo, memo.generation == historyGeneration,
           memo.scheduled == scheduled, memo.sportKey == sportKey {
            return memo.cut
        }
        let cut = ObservedPlayStart.cut(scheduled: scheduled, history: history, sportKey: sportKey)
        timingPlayStartMemo = (historyGeneration, scheduled, sportKey, cut)
        return cut
    }

    /// #11564 — a `preview_open_v3`: the domain and session this stream's
    /// previews belong to (`BlendPreview.readerOpenedV3`). Shows nothing itself.
    @MainActor
    private func receivePreviewOpenV3(_ raw: String) {
        guard let open = PreviewEnvelopeV3.decode(raw, kind: .open, eventId: eventId) else { return }
        let next = BlendPreview.readerOpenedV3(blendPreviewReader, open)
        guard next != blendPreviewReader else { return }
        let withdrawn = next.held == nil && (blendPreviewReader.held != nil || floorHandover != nil)
        blendPreviewReader = next
        if withdrawn { publishPreview(nil, at: previewNow()) }
    }

    /// #11564 — a `preview_v3`, dated at its receipt: the wait between the
    /// transport assembling it and this handler running comes out of its
    /// lifetime, never added to it.
    @MainActor
    private func receivePreviewV3(_ raw: String, receivedAt: TimeInterval?) {
        guard let envelope = PreviewEnvelopeV3.decode(raw, kind: .preview, eventId: eventId) else { return }
        // Decoded once: the receipt mark names it and the reader decides on it.
        let frame = envelope.frame()
        LiveTimingSeam.previewReceived(envelope, frame: frame, eventId: eventId)
        let current = previewNow()
        let waited = receivedAt.map { max(0, ProcessInfo.processInfo.systemUptime - $0) } ?? 0
        let next = BlendPreview.readerAfterV3(blendPreviewReader, envelope, frame: frame,
                                              eventId: eventId, now: current - waited)
        // During a commit floor's hand-over any frame of this page decides
        // afresh: a revoke withdraws at once even when it moves no evidence.
        guard next != blendPreviewReader || floorHandover != nil else { return }
        let shown = blendPreview
        blendPreviewReader = next
        publishPreview(next.held, at: current)
        if let held = next.held, held != shown { LiveTimingSeam.modelPreviewAdopted(held, reader: next) }
    }

    /// The reader takes the floor at once. On a folded page the hero keeps the
    /// preview it withdrew until the commit's combined result is decided
    /// (`BlendPreview.heldAcrossCommitFloor`), so it never falls back to the
    /// older committed value in between.
    @MainActor
    private func receivePreviewFloor(_ raw: String) {
        guard case .floor(let floor) = BlendPreview.commitFloorControl(raw: raw, eventId: eventId) else { return }
        let next = BlendPreview.readerAfterCommitFloor(blendPreviewReader, floor)
        guard next != blendPreviewReader || floorHandover != nil else { return }
        blendPreviewReader = next
        let current = previewNow()
        if let kept = BlendPreview.heldAcrossCommitFloor(blendPreview, floor: floor, after: next,
                                                          held: event, now: current) {
            publishPreview(kept, at: current)
            floorHandover = kept
        } else {
            publishPreview(next.held, at: current)
        }
    }

    /// Ends a commit floor's hand-over: the committed value now shows.
    @MainActor
    private func endFloorHandover() {
        guard floorHandover != nil else { return }
        publishPreview(nil, at: previewNow())
    }

    /// Clears only the held preview and ends the v3 session; keeps the domain,
    /// epoch, sequence and commit floors.
    @MainActor
    private func clearPreview() {
        blendPreviewReader = BlendPreview.readerReset(blendPreviewReader)
        publishPreview(nil, at: previewNow())
    }

    /// Publishes `held` and re-renders once when its lifetime ends, so an
    /// expired provisional value gives way to the committed one without a frame.
    @MainActor
    private func publishPreview(_ held: BlendPreviewState?, at: TimeInterval) {
        blendPreviewExpiry?.cancel()
        blendPreviewExpiry = nil
        floorHandover = nil
        if blendPreview != held { blendPreview = held }
        guard let held else { return }
        // Capped at a day: `ttl_ms` may be any safe integer, and converting a
        // larger wait to nanoseconds traps. Display gates on `expiresAt` anyway.
        // Converted here, not in the task, so the frame that set it is the one
        // that would fail.
        let wait = min(max(0, held.expiresAt - at), 86_400)
        let nanoseconds = UInt64(wait * 1_000_000_000) + 1_000_000
        blendPreviewExpiry = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: nanoseconds)
            guard !Task.isCancelled, let self, self.blendPreview == held else { return }
            self.blendPreview = nil
        }
    }

    /// #10090 — an adopted authoritative quote, committed the way an accepted
    /// frame is: hero and chart move together on the quote's own observation
    /// clock (no clock, no chart point — never "now"), the dot earns green,
    /// and the controller hears a delivery LAST.
    @MainActor
    private func commitAdoptedPrice(prior: EventDetail, current: EventDetail, at observed: Date?) {
        // The held raw frame no longer describes the hero; the vector does.
        latestPriceFrame = nil
        if let observed, latestAcceptedPriceDate.map({ observed > $0 }) ?? true {
            latestAcceptedPriceDate = observed
        }
        var armScoreCatchUp = false
        if let p = current.currentOdds?.homeProbability {
            if let base = probabilityAtLastLoad, abs(p - base) >= EventRefreshPlan.scoreCatchUpMove {
                armScoreCatchUp = scoreCatchUpUntil == nil
                scoreCatchUpUntil = now() + EventRefreshPlan.scoreCatchUpWindow
            }
            if let observed {
                let edge = liveBlend.last?.date
                let basis = LiveTimingSeam.headlineBasis(of: current)
                liveBlend = LiveBlendBuffer.appending(
                    LiveBlendPoint(date: observed, homeProbability: p, basis: basis), to: liveBlend
                )
                if liveBlend.last?.date != edge {
                    LiveTimingSeam.modelChartAppended(eventId: current.id, path: "folded", basis: basis, at: observed)
                }
            }
        }
        streamHasPushedPrice = true
        acceptPushedPrice()
        event = current
        LiveTimingSeam.modelHeadlineAdopted(current, path: "folded")
        recordPriceActivity(from: prior, to: current)
        if armScoreCatchUp, current.status == "live" { configureAutoRefresh() }
        stream?.acknowledgeAcceptedPrice()
        // A removal can advance the fold on an OLDER clock, which the chart
        // buffer refuses: the existing revision-aware check asks history once.
        // A forward-clock quote ends the drawn line on the hero and asks nothing.
        requestChartRevisionRefreshIfNeeded()
    }

    /// Write a pushed price into the model the page already reads.
    ///
    /// The same choice web made: the stream writes the SAME place the poll
    /// writes, so the hero, the chart header and every other consumer stay
    /// consistent and nothing downstream needs to know push exists.
    @MainActor
    private func apply(_ frame: LiveStreamFrame) {
        guard var current = event, current.id == frame.eventId else { return }
        let prior = current
        var acceptedNewPrice = false
        var armScoreCatchUp = false

        // Source ordering is independent of the blend: a delayed Kalshi quote
        // can still advance its own bar after a newer Polymarket blend frame.
        if let key = frame.source,
           let updated = LiveEventSourceReconciliation.applying(
               frame, to: current, newerThan: latestAcceptedSourceDates[key]
           ) {
            current = updated
            latestSourceFrames[key] = frame
            latestAcceptedSourceDates[key] = frame.updatedAt?.asDate
        }

        // #10090 — the server's full fold, or its promise. Decided before any
        // raw-row rule: those can only refuse a folded hero and re-read it.
        let wasAwaitingFoldedResult = awaitingFoldedResult
        if frame.foldedResult { awaitingFoldedResult = false }
        // A commit floor's hand-over lasts until the page decides this result,
        // whichever way it goes.
        defer { if frame.foldedResult { endFloorHandover() } }
        switch LiveEventPriceReconciliation.foldedQuoteDecision(frame, held: current) {
        case .adopt(let quote):
            LiveEventPriceReconciliation.adoptingFoldedQuote(quote, into: &current)
            commitAdoptedPrice(prior: prior, current: current, at: quote.heroProbabilityObservedAt?.asDate)
            // #10090 — the full quote's price, rail and revision are now the
            // page's together: the only folded rail proof. A raw row's frame
            // or snapshot, a held/older quote and a null result record none.
            recordCommittedRail(at: quote.blendFoldRevision)
            return
        case .hold:
            event = current
            return
        case .awaitResult:
            awaitingFoldedResult = true
            event = current
            return
        case .fallback:
            // The raw frame already took the existing path unless it was held
            // back for this result; only then does the result run it.
            if frame.foldedResult && !wasAwaitingFoldedResult {
                event = current
                return
            }
        }

        // #10090 — a newer singleton write's committed source map (Live
        // #11264). Absent or refused is the legacy frame, byte for byte.
        let snapshot = LiveEventPriceReconciliation.sourceSnapshotAdoption(frame, held: current)
        var unpricedSnapshot = false
        if case .unpriced = snapshot { unpricedSnapshot = true }
        var adoptedSnapshot: FoldRevision?

        let stamped = frame.updatedAt?.asDate
        // #9051: when the held blend carries its fold revision, commit order
        // decides, not a clock. A frame from before a source removal still folds
        // the removed source into its `p`, and a frame on a FOLDED hero is a
        // raw-row value that hero never was. Only a strictly newer write to the
        // one row the hero reads lands — even one whose clock is older. An
        // unorderable frame still says the blend moved: read it again.
        let foldOrder = FoldRevision.frameOrder(
            held: LiveEventPriceReconciliation.pairedFoldRevision(in: current),
            frame: frame.rev?.revision
        )
        let priceIsNotNewer: Bool
        if EventPriceStreaming.isEligible(current.status),
           current.heroProbabilitySource != "blend",
           frame.rev?.revision != nil || (current.heroProbabilitySource != nil && frame.p != nil) {
            // A raw row is not the opening/consensus quote this page labels.
            // Adopt its authoritative detail/history pair first, keeping both
            // value and provenance together. Coalesce frames during that read.
            priceIsNotNewer = true
            if revisionRefetchTask == nil {
                provenanceRefetchFrame = frame
                streamRefetchGeneration = deliveryGeneration
                requestRevisionRefetch()
            } else {
                trailingProvenanceFrame = Self.trailingRequirement(adding: frame, to: trailingProvenanceFrame)
            }
        } else if let foldOrder {
            // #10090 — an unpriced snapshot (no real source: the server's `p`
            // is a fallback, not a blend) shows nothing, like a null `p`.
            priceIsNotNewer = foldOrder != .newer || unpricedSnapshot
            if foldOrder == .incomparable {
                streamRefetchGeneration = deliveryGeneration
                priceReadAsks += 1
                requestRevisionRefetch()
            } else if foldOrder == .newer, frame.p == nil || unpricedSnapshot, let revision = frame.rev?.revision {
                // #11253 — a newer write with no price: the row's fold changed
                // (a venue withdrew) and there is no value to show. It writes
                // nothing and is not dated onto the held value; the existing
                // pair replaces hero, rail and chart (web's `p === null` arm).
                owedInvalidation = owedInvalidation.flatMap {
                    FoldRevision($0.rows.merging(revision.rows, uniquingKeysWith: max))
                } ?? revision
                owedInvalidationRetriedAt = nil
                streamRefetchGeneration = deliveryGeneration
                requestRevisionRefetch()
            }
        } else {
            priceIsNotNewer = stamped.map { stamp in
                latestAcceptedPriceDate.map { stamp <= $0 } ?? false
            } ?? false
        }
        // #13509: a game with a draw chance cannot derive away = 1 - p from a
        // single-scalar live price; keep the three served numbers until the next
        // full read.
        let keepsThreeWayServedNumbers = LiveEventPriceReconciliation.hasDrawChance(current.currentOdds)
        if !priceIsNotNewer, !keepsThreeWayServedNumbers, let p = frame.p, p.isFinite, (0...1).contains(p), var odds = current.currentOdds {
            // A clockless unversioned frame remains handled as before, but
            // cannot prove a newer receipt for freshness or motion.
            acceptedNewPrice = foldOrder == .newer || (foldOrder == nil && stamped != nil)
            latestPriceFrame = frame
            if let stamped, latestAcceptedPriceDate.map({ stamped > $0 }) ?? true {
                latestAcceptedPriceDate = stamped
            }
            odds.homeProbability = p
            // Derived, exactly as the feed derives it, which is what makes the
            // pair an exact complement — and therefore what the duel contract
            // is written for.
            odds.awayProbability = 1 - p
            // CLEARED TOGETHER. The served pair describes the `current_odds`
            // this payload arrived with; a pushed price is not that payload, so
            // keeping either would print a stale whole percent over a fresh
            // probability. Both nil means every reader falls back WHOLE to
            // `renderedDuelPercents`, which is the rule `duelPercents` states.
            odds.homeRenderedPercent = nil
            odds.awayRenderedPercent = nil
            current.currentOdds = odds
            LiveEventPriceReconciliation.adoptFrameProvenance(frame, into: &current)
            // #10090 — the write's committed map replaces the rail WHOLE, in
            // this same turn as its price and revision: a withdrawn venue
            // leaves with the price that no longer folds it. A pushed bar for a
            // venue the map no longer lists is retired, never replayed.
            if case .adopt(let sources) = snapshot, let revision = frame.rev?.revision {
                current.winProbabilitySources = sources
                latestSourceFrames = latestSourceFrames.filter { sources[$0.key] != nil }
                adoptedSnapshot = revision
            }
            // The hero now shows a NEWER pushed price — the only thing the
            // page's stream dot may claim (#8320). A clockless unversioned
            // frame still moves the hero (legacy display) but proves no newer
            // observation, so it earns no green and no delivery (#10468).
            if acceptedNewPrice {
                streamHasPushedPrice = true
                acceptPushedPrice()
            }
            // #9056 — measured against the last LOAD, not the last frame, so a
            // play priced in over several small frames still counts as one move.
            if let base = probabilityAtLastLoad, abs(p - base) >= EventRefreshPlan.scoreCatchUpMove {
                armScoreCatchUp = scoreCatchUpUntil == nil
                scoreCatchUpUntil = now() + EventRefreshPlan.scoreCatchUpWindow
            }
        }

        // The same number, kept for the chart (#920). The hero renders the most
        // recent frame; the chart needs all of them, because a line is the
        // history of the number and not its latest value.
        //
        // Stamped time only. A frame with no `updated_at` — or one this build
        // cannot parse — still moves the hero, which needs no x-coordinate, but
        // it gets no point: placing it at "now" would draw an invented time next
        // to backend points that all carry real ones.
        //
        // The venue reading rides along (#836/#837/#920): on a single-source page
        // the backend blends nothing, and that venue's own line is the one the
        // chart draws — so it is the one that has to keep up with the hero.
        if !priceIsNotNewer, !keepsThreeWayServedNumbers, let p = frame.p, let stamped {
            let edge = liveBlend.last?.date
            let basis = LiveTimingSeam.basis(revision: frame.rev?.revision, clock: frame.updatedAt)
            liveBlend = LiveBlendBuffer.appending(
                LiveBlendPoint(date: stamped, homeProbability: p,
                               source: frame.source, sourceProbability: frame.sourceValue, basis: basis),
                to: liveBlend
            )
            // The buffer refuses an invalid or not-strictly-newer point.
            if liveBlend.last?.date != edge {
                LiveTimingSeam.modelChartAppended(eventId: frame.eventId, path: "stream", basis: basis, at: stamped)
            }
        }

        // A frame whose status has left the live set is the server telling us
        // the match ended; the controller closes on the `closed` event that
        // follows, and the status must not stay "live" underneath it.
        if let status = frame.status {
            if !EventState.isFinished(current.status), EventState.isFinished(status) {
                awaitingServedFinal = true
            }
            current.status = status
        }

        event = current
        if let adoptedSnapshot {
            recordCommittedRail(at: adoptedSnapshot)
            // #11253 — the withdrawal's rail is now on the page, by the same
            // rule a pair meets: held == shown, not older than owed.
            _ = clearOwedInvalidationIfShown(served: adoptedSnapshot)
        }
        if acceptedNewPrice {
            LiveTimingSeam.modelHeadlineAdopted(current, path: "stream")
            recordPriceActivity(from: prior, to: current)
        }
        // Re-planned only when the window OPENS: a move inside an open window
        // extends it and the loop is already on the fast cadence. Only a live
        // page: score catch-up is sports state, independent of quote eligibility.
        if armScoreCatchUp, current.status == "live" { configureAutoRefresh() }
        // #10468 — LAST, after the price, its receipt and any re-plan are
        // committed: tell the controller this frame was ADOPTED. Only that
        // renews the delivery budget. A refused frame — wrong event, an old,
        // equal or unorderable revision, no usable price, no clock — returned
        // above or left `acceptedNewPrice` false, and proves only the transport.
        if acceptedNewPrice { stream?.acknowledgeAcceptedPrice() }
        // NOT `lastLoadedAt`: that field means "a load completed" and drives the
        // refresh countdown chrome. A pushed frame is not a load, and claiming
        // one would make the countdown describe a request that never happened
        // — the exact fiction C43 P2 removed.
    }
}

// MARK: - Production event-fetch conformance

/// The real transport. Every method already exists on the actor with these
/// signatures, so this is a declaration of conformance and nothing else — there
/// is no adapter here to drift from what production does. Kept in this file
/// rather than in `APIClient.swift` so the seam does not edit latency's file.
extension APIClient: EventDetailProviding {
    func fetchRelatedByTagFeed(tags: [String], limit: Int) async throws -> FeedResponse? {
        try await fetchFeed(limit: limit, tags: tags)
    }
}
