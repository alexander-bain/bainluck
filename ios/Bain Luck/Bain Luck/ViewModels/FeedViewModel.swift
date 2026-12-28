import Combine
import Foundation
import os

private let logger = Logger(subsystem: "com.bainluck", category: "feed")

/// Narrow fetch seam for the native **Sports** tab (L2-207 / #1480) so
/// `FeedViewModel`'s three independent requests can be driven by deterministic
/// (delayed) fakes in tests. `APIClient` conforms via the extension at the
/// bottom of this file; the default init arg keeps production wiring unchanged.
///
/// The Sports tab intentionally issues THREE requests:
/// - the main fast `mode=sports` feed (gates first paint),
/// - an events-only backfill (recent/upcoming rows when live games dominate),
/// - grouped futures (player props / playoff progressions).
protocol SportsFeedProviding: Sendable {
    /// The main Sports feed on the fast backend contract (`mode=sports`).
    nonisolated func fetchSportsFeed() async throws -> FeedResponse
    /// Events-only backfill (`include_futures=false`), served raw as today.
    nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse
    /// Paged events-only backfill (`include_futures=false`) at an explicit offset (#15300).
    nonisolated func fetchSportsEventBackfill(limit: Int, offset: Int) async throws -> FeedResponse
    /// Grouped futures cards; optional/non-fatal.
    nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse
    /// Per-day Sports tab list loaded only on explicit non-Today tap (#14515).
    nonisolated func fetchSportsDayFeed(
        day: String,
        timezone: String,
        utcOffsetMinutes: Int,
        sport: String?
    ) async throws -> SportsDayFeedResponse
}

extension SportsFeedProviding {
    nonisolated func fetchSportsEventBackfill(limit: Int, offset: Int) async throws -> FeedResponse {
        if offset == 0 {
            return try await fetchSportsEventBackfill(limit: limit)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json = Data("{\"items\":[],\"total\":0,\"limit\":\(limit),\"offset\":\(offset),\"has_more\":false}".utf8)
        return try decoder.decode(FeedResponse.self, from: json)
    }

    nonisolated func fetchSportsDayFeed(
        day: String,
        timezone: String,
        utcOffsetMinutes: Int,
        sport: String?
    ) async throws -> SportsDayFeedResponse {
        SportsDayFeedResponse(day: day, dayKind: "future", timezone: timezone, items: [])
    }
}

/// Per-day load state for non-Today Sports pills (#14515).
nonisolated enum SportsDayLoadState14515: Sendable {
    case loading
    case loaded(SportsDayFeedResponse)
    case failed(String)
}

/// One progressive-load milestone for the native Sports tab (L2-207 / #1480).
/// Deliberately carries only opaque timings + counts — never an ID, token,
/// session, market text, or the raw query — so it is safe to emit through the
/// existing latency rail.
struct SportsFeedStage: Sendable {
    enum Kind: String, Sendable {
        case main = "sports_main"
        case eventsBackfill = "sports_events_backfill"
        case grouped = "sports_grouped"
    }
    let kind: Kind
    /// Elapsed time from load start to this stage's DATA-ready — the moment the
    /// decoded model was assigned, NOT the on-screen render (L2-209 Item 2 / C68).
    /// The true first-card render is a separate, view-driven `sports_feed_first_render`
    /// event so a fast model assignment is never reported as a fast first paint and
    /// an empty-but-successful main never emits a bogus first-card time.
    let dataReadyMs: Double
    let itemCount: Int
    let success: Bool
}

final class FeedViewModel: ObservableObject {
    @Published private(set) var items: [FeedItem] = []
    @Published private(set) var groupedItems: [GroupedFeedItem] = []
    @Published private(set) var total = 0
    @Published private(set) var loading = true
    @Published private(set) var error: String?
    @Published private(set) var liveCount = 0
    /// True when a NON-initial refresh's main request failed while existing content
    /// stayed on screen (L2-209 Item 2 / C68). Lets the view surface a small,
    /// non-blocking "couldn't refresh" state instead of silently presenting stale
    /// content as freshly loaded. Cleared on the next successful main response.
    @Published private(set) var refreshFailed = false
    /// #11288 — true once THIS load's main request has answered, with content, empty
    /// or a real failure. A quietly cancelled main leaves it false: a superseding
    /// load is already on its way, so the tab must not flash "nothing to show" first.
    @Published private(set) var mainAnswered = false
    /// #11288 — true from a successful main response until this load's optional
    /// requests (backfill + grouped) have all answered or been given up on at the
    /// sibling deadline. An empty main is not the end of the load while these can
    /// still add cards, so the tab keeps saying it is loading instead of going blank.
    @Published private(set) var siblingsPending = false
    /// #15300 — server-reported total count from the paged events-only backfill,
    /// and whether back-to-back pagination reached that total cleanly.
    @Published private(set) var serverGamesTotal: Int? = nil
    @Published private(set) var isGamesListComplete = false
    /// #14515 — on-demand per-day responses keyed by local `YYYY-MM-DD`, fetched
    /// only when the reader taps Yesterday or a coming day.
    @Published private(set) var dayFeedStates: [String: SportsDayLoadState14515] = [:]

    /// Immutable snapshot of the successful-main generation that FIRST became
    /// renderable this load (L2-211 Item 2 / C73). Stamped once at data-ready and
    /// frozen — the on-screen first-render telemetry reads THIS (its frozen count +
    /// provenance) instead of live `items`, so a later backfill merge, a superseding
    /// load, a same-card-ID row reuse, or a filter can never make the emitted event
    /// describe another generation. @Published so the view's generation-keyed
    /// `onChange` acknowledgement fires even when a same-id refresh retains its rows
    /// (SwiftUI does not re-run `onAppear` for retained IDs). Nil for an empty main.
    @Published private(set) var firstRenderGeneration: SportsRenderGeneration?

    static let supplementalEventLimit = 200
    static let groupedFeedLimit = 20
    private var refreshTimer: Timer?

    private let client: SportsFeedProviding
    private let telemetry: (@Sendable (SportsFeedStage) -> Void)?
    private let clock: @Sendable () -> Date
    private let autoRefreshEnabled: Bool
    /// Wall-clock bound on how long a load waits for its OPTIONAL siblings after the
    /// main has published (L2-211 Item 1 / C73). Once it elapses the merge is closed
    /// so a cancellation-IGNORING sibling can never keep the owned load task — and
    /// therefore the single-load rail — alive indefinitely. Injectable so tests drive
    /// the deadline_then_join path deterministically without real time.
    private let siblingDeadline: TimeInterval
    private let backfillPageSize: Int

    /// The single owned load task (L2-211 Item 1 / C73). Every entry point — the
    /// view's `.task`, pull-to-refresh, the Retry button, and the live auto-refresh
    /// timer — routes through `startLoad()`, which cancels AND joins this task before
    /// installing its replacement, so at most one owned load ever executes and a
    /// superseded load's work is actually TERMINATED (its main fetch + siblings
    /// cancelled), not merely discarded by the generation guard.
    private var loadTask: Task<Void, Never>?
    /// The current load's in-flight sibling tasks, held so a supersession or a view
    /// disappearance can cancel them (they are unstructured — not children of
    /// `loadTask` — so cancellation must be explicit).
    private var inFlightSiblings: [Task<Void, Never>] = []
    /// Set by `viewDidStop()` so a refresh-timer callback already queued at the
    /// moment the view disappeared cannot start a fresh owned load after teardown.
    /// Cleared by `viewDidStart()` on (re)appearance.
    private var isStopped = false
    /// #15184 — retain the previous events-only backfill across refreshes until the
    /// new load's backfill answers, bounded to 90 seconds (3 live refreshes) so a
    /// prolonged backfill outage never leaves stale live games frozen on screen.
    static let retainedBackfillMaxAge: TimeInterval = 90
    private var lastMainItems: [FeedItem] = []
    private var lastMainTotal = 0
    private var lastBackfillItems: [FeedItem] = []
    private var lastBackfillReceivedAt: Date?

    private func freshRetainedBackfillItemsClearingIfExpired() -> [FeedItem] {
        guard let receivedAt = lastBackfillReceivedAt,
              clock().timeIntervalSince(receivedAt) < Self.retainedBackfillMaxAge else {
            lastBackfillItems = []
            lastBackfillReceivedAt = nil
            return []
        }
        return lastBackfillItems
    }

    /// Monotonic load identity (mirrors `DiscoverViewModel`, L2-201/L2-207). Each
    /// `load()` claims the next value; a load superseded by a newer `load()`
    /// (pull-to-refresh, the live auto-refresh timer, rapid re-entry) discards its
    /// late responses instead of overwriting the current session's feed. This is
    /// what makes progressive publication safe: three requests resolve out of
    /// order, and a stale in-flight response from a prior load can never clobber a
    /// newer one, blank visible cards, or reorder them.
    private var loadGeneration = 0
    private var dayLoadGenerations: [String: Int] = [:]
    private var dayLoadTasks: [String: Task<Void, Never>] = [:]

    init(
        client: SportsFeedProviding = APIClient.shared,
        telemetry: (@Sendable (SportsFeedStage) -> Void)? = { AnalyticsService.trackSportsFeedStage($0) },
        clock: @escaping @Sendable () -> Date = { Date() },
        autoRefreshEnabled: Bool = true,
        siblingDeadline: TimeInterval = 10,
        backfillPageSize: Int = FeedViewModel.supplementalEventLimit
    ) {
        self.client = client
        self.telemetry = telemetry
        self.clock = clock
        self.autoRefreshEnabled = autoRefreshEnabled
        self.siblingDeadline = siblingDeadline
        self.backfillPageSize = max(1, backfillPageSize)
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

    /// #9777 — what the tab bar's red "N live" badge counts: games being
    /// PLAYED. Not `liveNow.count`: that bucket holds `suspended` on purpose so
    /// the header can say "Live & Paused", and on 2026-09-30 its only row was a
    /// fight labelled "No result reported" 9.5 h after its start — the badge
    /// read "1 live" on every screen of the app with nothing live. The macOS
    /// menu-bar poller already counts `status == "live"` alone.
    static func tabBadgeLiveCount(_ items: [FeedItem]) -> Int {
        items.filter { $0.event?.status == "live" }.count
    }

    /// #6440 — the finished games this tab still shows, aged out on the SAME rule
    /// the web client uses.
    ///
    /// `GET /api/feed?mode=sports` deliberately serves finished events that the
    /// client is expected to delete: `client_deletes_finished_card`
    /// (`utils/sports_first_page_rails.py`) is a line-for-line mirror of web's
    /// `isStale`, and the first page is composed KNOWING those rows go. Web
    /// deletes them in `applyFinishedCardGuard`; this bucket had no age term at
    /// all, so the phone rendered finals bainluck.com/sports does not — four of
    /// them 17.3–20.2h old on 2026-09-15, measured on the live payload. The
    /// payload was correct by contract; the contract had one implementation and
    /// two clients.
    var justHappened: [FeedItem] {
        let now = clock()
        return Self.finishedSection(
            items, now: now, reprieved: Self.finishedAgeOutIsReprieved(items, now: now)
        )
    }

    /// One finished card, asked of the shared predicate. Every age question on
    /// this tab goes through here so there is no second opinion to drift.
    static func isExpiredFinal(_ item: FeedItem, now: Date) -> Bool {
        guard let e = item.event else { return false }
        return FeedLifecycle.finishedEventIsExpired(e, now: now)
    }

    /// `applyFinishedCardGuard`'s #1091 reprieve: a sports feed that would lose
    /// EVERY game card to the age-out keeps its finished ones rather than going
    /// gameless. A settled market is never what saves it, so only games count on
    /// both sides of the question.
    ///
    /// Decided over the WHOLE payload — the population web decides it on, before
    /// any chip filtering — so selecting a league can never resurrect a final that
    /// "All" hides.
    static func finishedAgeOutIsReprieved(_ items: [FeedItem], now: Date) -> Bool {
        let games = items.filter { $0.type == "event" }
        guard !games.isEmpty else { return false }
        return !games.contains { !isExpiredFinal($0, now: now) }
    }

    /// The pure half of the bucket above, so the age-out is testable without
    /// standing up a load (gotcha #44: `now` is injected, never read here).
    static func finishedSection(
        _ items: [FeedItem], now: Date, reprieved: Bool
    ) -> [FeedItem] {
        items
            .filter { EventState.section(of: $0.event, now: now) == .finished }
            .filter { reprieved || !isExpiredFinal($0, now: now) }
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

    var hasLiveGames: Bool { !liveNow.isEmpty }

    private struct SportsEventBackfillResult15300: Sendable {
        let items: [FeedItem]
        let serverTotal: Int
        let isComplete: Bool
        let hadError: Bool
    }

    /// Which sibling a task-group child resolved (L2-209 Item 1). Sendable so it can
    /// cross the group boundary; the optional payload is nil on failure/cancellation.
    private enum SiblingResult: Sendable {
        case backfill(SportsEventBackfillResult15300?)
        case grouped(GroupedFeedResponse?)
    }

    /// The single owned-load entry point (L2-211 Item 1 / C73). Cancels the prior
    /// owned load and installs this one as the sole owner; the replacement JOINS the
    /// prior (awaits its termination) before running its body, so at most one load
    /// executes at a time and a superseded load's work is actually terminated rather
    /// than left running and merely discarded by the generation guard. The view's
    /// `.task`, `.refreshable`, the Retry button, and the live auto-refresh timer all
    /// route through here. The generation guard inside `load()` remains a publication
    /// backstop for any late child that outraces cancellation.
    @MainActor
    func startLoad() async {
        // A refresh-timer callback queued just as the view disappeared must not
        // resurrect a load after teardown (cancel_and_join_on_disappear).
        guard !isStopped else { return }
        let prior = loadTask
        prior?.cancel()
        // NOTE: no `await` between reading `loadTask` and reassigning it below — the
        // synchronous region is atomic on the main actor, so rapid re-entry can never
        // strand a newer owner. The join happens INSIDE the new task.
        let task = Task { @MainActor [weak self] in
            await prior?.value          // join prior ownership before replacement
            guard let self, !Task.isCancelled else { return }
            await self.load()
        }
        loadTask = task
        await task.value
    }

    /// Called by the owning view on (re)appearance so a load can begin again after a
    /// prior `viewDidStop()` (navigation away then back) — L2-211 Item 1 / C73.
    @MainActor
    func viewDidStart() {
        isStopped = false
    }

    @MainActor
    func load() async {
        // Cancel any siblings still in flight from a prior load body before this one
        // launches its own — they are unstructured, so a superseded body's children
        // are terminated here rather than left to race (L2-211 Item 1 / C73).
        cancelInFlightSiblings()
        // Claim a load identity so a superseded (older) load discards its late
        // responses instead of overwriting a newer session's feed (L2-207). The
        // owning view ALSO bumps this via `viewDidStop()` on disappear, so a
        // timer-driven refresh already in flight when the tab closes can never
        // mutate state afterward (L2-209 Item 1 / C68).
        loadGeneration &+= 1
        let generation = loadGeneration
        let isInitial = items.isEmpty
        if isInitial { loading = true }
        let loadStart = clock()
        lastLoadStartedAt = loadStart
        let client = self.client
        // Re-arm the immutable render-generation token for this load (L2-211 Item 2):
        // the next successful non-empty main stamps it once, frozen for this load.
        firstRenderGeneration = nil
        mainAnswered = false
        siblingsPending = false

        // === 1. Main feed — gates first paint ===
        do {
            let feed = try await client.fetchSportsFeed()
            guard generation == loadGeneration else { return }
            lastMainItems = feed.items
            lastMainTotal = feed.total
            items = Self.mergeFeedItems(feed.items, withEventsFrom: freshRetainedBackfillItemsClearingIfExpired())
            total = max(lastMainTotal, items.count)
            error = nil
            refreshFailed = false
            mainAnswered = true
            // Set in the same main-actor turn as `loading = false` so an empty main
            // never renders a frame of "nothing to show" before the siblings start.
            serverGamesTotal = nil
            isGamesListComplete = false
            siblingsPending = true
            loading = false
            liveCount = Self.tabBadgeLiveCount(items)
            // Stamp the immutable render token from THIS main response (L2-211 Item
            // 2 / C73): frozen generation + start + count, before any sibling merge
            // can change the live count. An empty main leaves it nil, so an
            // empty-but-successful main emits no on-screen first-card event.
            if !items.isEmpty {
                firstRenderGeneration = SportsRenderGeneration(
                    generation: generation,
                    startedAt: loadStart,
                    provenance: "network",
                    itemCount: items.count
                )
            }
            emit(.main, start: loadStart, count: items.count, success: true)
            // Arm auto-refresh IMMEDIATELY after the main publish (L2-209 Item 2 /
            // C68): a live game must have a refresh timer even while a slow or hung
            // 30/60s sibling is still loading — no longer deferred behind the
            // siblings. Recomputed once more after the merges below.
            configureAutoRefresh()
            logger.info("Sports main feed loaded: \(self.items.count) items")
        } catch {
            guard generation == loadGeneration else { return }
            // Cancellation (view disappeared / superseded) is not a transport
            // failure: abandon quietly, never surface it as an error or a failed
            // stage (L2-209 Item 1 / C68). No siblings were started yet. Route through
            // the SAME quiet-cancellation predicate established in L2-214 (Item 2 /
            // C79): the Sports feed request wraps URLSession errors, so a torn-down
            // `.task`/`.refreshable` or a superseded `startLoad()` surfaces
            // cancellation WRAPPED as `APIError.networkError(NSURLErrorCancelled)` (or
            // a bare `URLError.cancelled`), which the old raw `is CancellationError`
            // check missed — painting a false error banner + `success:false` stage.
            // Resolve the skeleton before the quiet exit so a cold-load cancellation
            // never leaves a spinner up (parity with DiscoverViewModel's L2-214 quiet
            // cancel, which also clears `loading`).
            if DiscoverViewModel.isCancellation(error) {
                loading = false
                return
            }
            loading = false
            mainAnswered = true
            if isInitial {
                // Cold load: nothing on screen → the error/retry screen.
                self.error = error.localizedDescription
            } else {
                // Refresh failure: keep existing content but tell the truth that the
                // refresh failed, so the UI is honestly retryable rather than
                // silently presenting stale content as fresh (L2-209 Item 2 / C68).
                refreshFailed = true
            }
            emit(.main, start: loadStart, count: items.count, success: false)
            logger.error("Sports main feed error: \(error)")
            return
        }

        // === 2 & 3. Siblings — OWNED, cancellable, deadline-bounded ===
        // The two supplemental requests run as owned unstructured tasks (tracked in
        // `inFlightSiblings`) so a superseded load or a disappearing view cancels
        // them (L2-209 Item 1 / C68), and their results flow through a merge channel
        // rather than a structured task group. A structured group awaits ALL children
        // on scope exit, so a single sibling that IGNORES cancellation would keep the
        // whole owned-load rail alive forever; the channel + a wall-clock deadline
        // lets this load stop waiting (deadline_then_join) while a runaway sibling is
        // abandoned — its late delivery after `close()` is dropped, and the
        // generation guard is the second backstop. Grouped is still applied the
        // instant it arrives, so it is never held behind a slow 200-event backfill.
        let merge = SportsSiblingMerge<SiblingResult>()
        let pageSize = backfillPageSize
        let backfillTask = Task { [merge] in
            let response = await Self.optional {
                try await Self.fetchAllSportsEventBackfillPages(client: client, pageSize: pageSize)
            }
            merge.deliver(.backfill(response))
        }
        let groupedTask = Task { [merge] in
            let response = await Self.optional {
                try await client.fetchSportsGroupedFeed(limit: Self.groupedFeedLimit)
            }
            merge.deliver(.grouped(response))
        }
        inFlightSiblings = [backfillTask, groupedTask]
        let deadlineTask = Task { [merge, siblingDeadline] in
            try? await Task.sleep(nanoseconds: UInt64(max(0, siblingDeadline) * 1_000_000_000))
            merge.close()
        }

        // Consume sibling results as they arrive. Cancellation of this load (a
        // supersession or a view disappearance) closes the merge and cancels the
        // siblings AT ONCE — so the suspended `next()` wakes immediately and the load
        // terminates promptly rather than lingering until the deadline (L2-211 Item
        // 1). The deadline still bounds the NON-cancelled case where a
        // cancellation-ignoring sibling never returns.
        await withTaskCancellationHandler {
            var received = 0
            while received < 2 {
                guard let result = await merge.next() else { break }  // closed by deadline/cancel
                received += 1
                // Drop a late/cancelled child of a superseded (or stopped) load — the
                // generation guard is the publication backstop behind termination.
                guard generation == loadGeneration, !Task.isCancelled else { continue }
                switch result {
                case .backfill(let backfill): applyBackfill(backfill, start: loadStart)
                case .grouped(let grouped): applyGrouped(grouped, start: loadStart)
                }
            }
        } onCancel: {
            backfillTask.cancel()
            groupedTask.cancel()
            merge.close()
        }
        deadlineTask.cancel()
        inFlightSiblings = []

        guard generation == loadGeneration else { return }
        siblingsPending = false
        // Recompute the refresh interval after the merges: the backfill can carry a
        // live game main did not (#10001), and that game must arm live refresh too.
        configureAutoRefresh()
    }

    /// Cancel and drop any sibling tasks still in flight from a prior load body
    /// (L2-211 Item 1). They are unstructured, so termination must be explicit; a
    /// cooperative sibling ends promptly, and a cancellation-ignoring one is left to
    /// finish into a closed merge where its result is discarded.
    @MainActor
    private func cancelInFlightSiblings() {
        for task in inFlightSiblings { task.cancel() }
        inFlightSiblings = []
    }

    /// Run an optional/non-fatal fetch, mapping ANY error — including cancellation —
    /// to nil (L2-209 Item 1). Cancellation is disambiguated at the merge site by the
    /// load-generation guard, so a superseded/cancelled child never emits a false
    /// failure stage. Nonisolated + Sendable so it runs off the main actor as a
    /// structured task-group child.
    private static func optional<T: Sendable>(_ op: @Sendable () async throws -> T) async -> T? {
        do { return try await op() } catch { return nil }
    }

    /// Fetch all pages of the Sports events backfill back to back until every server
    /// item has been retrieved (`uniqueItems.count >= total`) or paging stops (#15300).
    /// Keys items across pages by `"\(item.type):\(item.id)"` so an edition shift across
    /// pages never drops or duplicates a game; if a clean first pass finishes short of
    /// `reportedTotal`, re-reads pages once from the start and merges by key.
    private nonisolated static func fetchAllSportsEventBackfillPages(
        client: SportsFeedProviding,
        pageSize: Int
    ) async throws -> SportsEventBackfillResult15300 {
        let maxPages = 25
        var reportedTotal = 0
        var uniqueItems: [FeedItem] = []
        var seenKeys = Set<String>()
        var hitErrorAfterFirstPage = false

        for pass in 0..<2 {
            var offset = 0
            var pageCount = 0

            while pageCount < maxPages {
                if Task.isCancelled {
                    return SportsEventBackfillResult15300(
                        items: uniqueItems,
                        serverTotal: reportedTotal,
                        isComplete: false,
                        hadError: true
                    )
                }
                let page: FeedResponse
                do {
                    page = try await client.fetchSportsEventBackfill(limit: pageSize, offset: offset)
                } catch {
                    if pass == 0 && pageCount == 0 {
                        throw error
                    }
                    hitErrorAfterFirstPage = true
                    break
                }

                pageCount += 1
                reportedTotal = max(reportedTotal, page.total)
                for item in page.items {
                    let key = itemIdentityKey(item)
                    if seenKeys.insert(key).inserted {
                        uniqueItems.append(item)
                    }
                }
                offset += page.items.count

                if pass > 0 && reportedTotal > 0 && uniqueItems.count >= reportedTotal {
                    break
                }
                if page.items.isEmpty {
                    break
                }
                if reportedTotal > 0 {
                    if offset >= reportedTotal && !page.hasMore {
                        break
                    }
                } else if !page.hasMore {
                    break
                }
                if !page.hasMore && offset < reportedTotal {
                    break
                }
            }

            let needsRecoveryPass = !Task.isCancelled
                && !hitErrorAfterFirstPage
                && reportedTotal > 0
                && uniqueItems.count < reportedTotal
            if !needsRecoveryPass {
                break
            }
        }

        let isComplete = !Task.isCancelled
            && !hitErrorAfterFirstPage
            && (reportedTotal == 0 || uniqueItems.count >= reportedTotal)

        return SportsEventBackfillResult15300(
            items: uniqueItems,
            serverTotal: reportedTotal,
            isComplete: isComplete,
            hadError: hitErrorAfterFirstPage
        )
    }

    private nonisolated static func itemIdentityKey(_ item: FeedItem) -> String {
        "\(item.type):\(item.id)"
    }

    /// Merge the events-only backfill into the already-published main feed. Non-fatal:
    /// a miss is reported honestly and leaves the main feed intact. Only NEW events
    /// are appended, in main order.
    @MainActor
    private func applyBackfill(_ backfill: SportsEventBackfillResult15300?, start: Date) {
        if let backfill {
            lastBackfillItems = backfill.items
            lastBackfillReceivedAt = clock()
            items = Self.mergeFeedItems(lastMainItems, withEventsFrom: backfill.items)
            serverGamesTotal = backfill.serverTotal > 0 ? backfill.serverTotal : nil
            isGamesListComplete = backfill.isComplete
            total = max(lastMainTotal, backfill.serverTotal, items.count)
            liveCount = Self.tabBadgeLiveCount(items)
            emit(.eventsBackfill, start: start, count: items.count, success: !backfill.hadError)
        } else {
            let retained = freshRetainedBackfillItemsClearingIfExpired()
            items = Self.mergeFeedItems(lastMainItems, withEventsFrom: retained)
            serverGamesTotal = nil
            isGamesListComplete = false
            total = max(lastMainTotal, items.count)
            liveCount = Self.tabBadgeLiveCount(items)
            emit(.eventsBackfill, start: start, count: items.count, success: false)
        }
    }

    /// Publish the grouped futures section. Honest + non-fatal: a failure leaves the
    /// section empty and the rest of the tab intact.
    @MainActor
    private func applyGrouped(_ grouped: GroupedFeedResponse?, start: Date) {
        if let grouped {
            groupedItems = grouped.feed
            emit(.grouped, start: start, count: grouped.feed.count, success: true)
            logger.info("Grouped feed loaded: \(grouped.feed.count) items")
        } else {
            emit(.grouped, start: start, count: groupedItems.count, success: false)
        }
    }

    private func emit(
        _ kind: SportsFeedStage.Kind,
        start: Date,
        count: Int,
        success: Bool
    ) {
        guard let telemetry else { return }
        let elapsedMs = clock().timeIntervalSince(start) * 1000
        telemetry(
            SportsFeedStage(
                kind: kind,
                dataReadyMs: elapsedMs,
                itemCount: count,
                success: success
            )
        )
    }

    /// #10001 — a LIVE backfill row is appended like any other new event. The old
    /// rule skipped it on the premise that main already carries every live game; it
    /// does not. Main is the first 50 of `mode=sports`, whose hoist lifts at most 10
    /// priced live games into the first 20 slots (`live_first_page.py`), and every
    /// other live game keeps its scored slot, below finished games. On a busy game
    /// day a live game past slot 50 reaches the phone only through this backfill, so
    /// dropping it left the game off the iPhone while the web paged to it. Main's
    /// row still wins any duplicate id.
    static func mergeFeedItems(_ rankedItems: [FeedItem], withEventsFrom backfillItems: [FeedItem]) -> [FeedItem] {
        var merged = rankedItems
        var seen = Set(rankedItems.map(itemIdentityKey))

        for item in backfillItems {
            let key = itemIdentityKey(item)
            guard item.type == "event", seen.insert(key).inserted else {
                continue
            }
            merged.append(item)
        }

        return merged
    }

    /// True while a live-game auto-refresh timer is armed. Observable so a test can
    /// prove refresh is active immediately after the main publish, even while a slow
    /// sibling is still loading (L2-209 Item 2 / C68).
    /// True while the live auto-refresh timer is armed.
    @Published private(set) var refreshArmed = false

    /// True only while live auto-refresh is actively running and healthy (#13634).
    var liveOddsRefreshRunning: Bool {
        refreshArmed && !refreshFailed
    }

    static let autoRefreshInterval: TimeInterval = 30

    /// #10090 — true while a page is pushed over the Sports list. The tab is still
    /// on screen to SwiftUI (`onDisappear` fires only for a tab switch), so without
    /// this the 30 s refresh kept fetching and publishing 50 rows on the main actor
    /// behind a live event page. Measured on a simulator with a recorded 50-item
    /// feed: ~26 ms of main-thread time per refresh with a page on top — more than
    /// a frame, competing with that page's headline and chart.
    private(set) var isCovered = false
    private var lastLoadStartedAt: Date?

    /// A page was pushed over the list: stop the timer until it comes back.
    @MainActor
    func feedCovered() {
        guard !isCovered else { return }
        isCovered = true
        stopRefresh()
    }

    /// The list is visible again. Re-arm first, so a catch-up that fails still
    /// leaves the visible list retrying on its usual cadence. If a refresh came due
    /// while it was covered, run it once now; otherwise the next refresh fires 30 s
    /// after the last load started, so the longest gap while visible stays 30 s.
    @MainActor
    func feedUncovered() async {
        guard isCovered else { return }
        isCovered = false
        configureAutoRefresh()
        guard hasLiveGames, let last = lastLoadStartedAt else { return }
        let elapsed = clock().timeIntervalSince(last)
        if elapsed >= Self.autoRefreshInterval {
            await startLoad()
        } else {
            let remaining = min(Self.autoRefreshInterval, Self.autoRefreshInterval - elapsed)
            refreshTimer?.fireDate = Date().addingTimeInterval(remaining)
        }
    }

    /// When the armed refresh timer fires next (nil when disarmed). Observable so a
    /// test can prove a return keeps the visible 30 s cadence.
    var nextRefreshFireDate: Date? { refreshArmed ? refreshTimer?.fireDate : nil }

    private func configureAutoRefresh() {
        guard autoRefreshEnabled else { return }
        refreshTimer?.invalidate()
        guard hasLiveGames, !isCovered else { refreshArmed = false; return }
        refreshTimer = Timer.scheduledTimer(withTimeInterval: Self.autoRefreshInterval, repeats: true) { [weak self] _ in
            guard let self else { return }
            // Route the timer through the single owned rail (L2-211 Item 1): the
            // refresh supersedes (cancels + joins) any prior owned load rather than
            // running as an overlapping concurrent load.
            Task { @MainActor in
                guard !self.isCovered else { return }
                await self.startLoad()
            }
        }
        refreshArmed = true
    }

    func stopRefresh() {
        refreshTimer?.invalidate()
        refreshTimer = nil
        refreshArmed = false
    }

    /// Called when the owning Sports view stops (disappears) — L2-209 Item 1 / C68,
    /// hardened for L2-211 Item 1 / C73 (cancel_and_join_on_disappear). Terminates
    /// the owned load and its siblings — cancellation is real, not just a discard —
    /// stops the refresh timer, and invalidates the current generation as the
    /// publication backstop so any request that outraces cancellation can no longer
    /// mutate published state after the tab closes. `isStopped` blocks a refresh-timer
    /// callback that was already queued at teardown from starting a fresh load.
    @MainActor
    func viewDidStop() {
        isStopped = true
        loadGeneration &+= 1
        loadTask?.cancel()
        loadTask = nil
        cancelInFlightSiblings()
        for key in dayLoadTasks.keys {
            dayLoadGenerations[key, default: 0] &+= 1
            dayLoadTasks[key]?.cancel()
            if case .loading = dayFeedStates[key] {
                dayFeedStates[key] = nil
            }
        }
        dayLoadTasks.removeAll()
        siblingsPending = false
        stopRefresh()
    }

    /// Loads one non-Today day (`Yesterday`, `Tomorrow`, ... weekend) on demand
    /// from `GET /api/feed/sports-day` (#14515). Never runs for Today, and skips
    /// redundant fetches when already loaded unless `force` is true (e.g. pull-to-refresh).
    @MainActor
    func loadSportsDayIfNeeded(
        _ pill: SportsDayPill14515,
        calendar: Calendar = .current,
        force: Bool = false
    ) async {
        guard !pill.isToday else { return }
        let dayKey = pill.dayISO
        if !force {
            switch dayFeedStates[dayKey] {
            case .loaded:
                if let activeTask = dayLoadTasks[dayKey] {
                    await activeTask.value
                }
                return
            case .loading:
                if let activeTask = dayLoadTasks[dayKey] {
                    await activeTask.value
                    if case .loaded = dayFeedStates[dayKey] {
                        return
                    }
                }
                // Stranded or cancelled .loading without an active task falls through to re-fetch.
            case .failed, nil:
                break
            }
        }

        dayLoadTasks[dayKey]?.cancel()
        dayLoadGenerations[dayKey, default: 0] &+= 1
        let generation = dayLoadGenerations[dayKey, default: 0]
        if case .loaded = dayFeedStates[dayKey] {
            // Keep existing cards visible during explicit refresh.
        } else {
            dayFeedStates[dayKey] = .loading
        }

        let client = self.client
        let tzIdentifier = calendar.timeZone.identifier
        let utcOffsetMinutes = calendar.timeZone.secondsFromGMT() / 60

        let task = Task { [weak self] in
            do {
                let response = try await client.fetchSportsDayFeed(
                    day: dayKey,
                    timezone: tzIdentifier,
                    utcOffsetMinutes: utcOffsetMinutes,
                    sport: nil
                )
                guard !Task.isCancelled, let self,
                      self.dayLoadGenerations[dayKey] == generation else { return }
                self.dayFeedStates[dayKey] = .loaded(response)
            } catch {
                guard !Task.isCancelled, let self,
                      self.dayLoadGenerations[dayKey] == generation,
                      !DiscoverViewModel.isCancellation(error) else { return }
                if case .loaded = self.dayFeedStates[dayKey] {
                    // Preserve cached day content on background refresh failure.
                } else {
                    self.dayFeedStates[dayKey] = .failed(error.localizedDescription)
                }
            }
        }
        dayLoadTasks[dayKey] = task
        await task.value
        if dayLoadGenerations[dayKey] == generation {
            dayLoadTasks[dayKey] = nil
        }
    }

    // MARK: - Filtered accessors

    func filteredItems(for categoryID: String) -> [FeedItem] {
        filteredItems(items, for: categoryID)
    }

    func filteredItems(_ source: [FeedItem], for categoryID: String) -> [FeedItem] {
        guard categoryID != "all" else { return source }
        guard let category = sportCategories.first(where: { $0.id == categoryID }) else { return source }
        return source.filter { category.matches($0) }
    }

    /// Same ladder as the unfiltered buckets above (live/048). These are the
    /// per-category twins and they drifted from their siblings the moment the
    /// vocabulary widened, which is exactly the drift `EventState.section`
    /// removes: one function, six call sites, no copy left to forget.
    func filteredLiveNow(for categoryID: String) -> [FeedItem] {
        filteredItems(for: categoryID).filter {
            EventState.section(of: $0.event) == .live
        }
    }

    func filteredLiveNowHasSuspended(for categoryID: String) -> Bool {
        filteredLiveNow(for: categoryID).contains {
            EventState.isSuspended($0.event?.status)
        }
    }

    /// #6440 — THIS is the bucket the Sports tab actually renders (`FeedView`'s
    /// "Just Happened" section reads the per-category twin, not `justHappened`),
    /// so the age-out has to be here or it is inert on the screen that had the bug.
    /// The reprieve is asked of the full payload, never of the chip's slice.
    func filteredJustHappened(for categoryID: String) -> [FeedItem] {
        let now = clock()
        return Self.finishedSection(
            filteredItems(for: categoryID),
            now: now,
            reprieved: Self.finishedAgeOutIsReprieved(items, now: now)
        )
    }

    func filteredUpcoming(for categoryID: String) -> [FeedItem] {
        let now = clock()
        let raw = filteredItems(for: categoryID).filter {
            guard $0.type == "event" else { return false }
            return EventState.section(of: $0.event, now: now) == .upcoming
                && SportsUpcomingCutoff13001.admitsUpcoming($0.event, now: now)
        }
        return SportsFuturesShelf13013.orderedUpcoming(raw, now: now)
    }

    /// Auto-surfaces active (`in_play` or `delayed`) golf tournaments near the top
    /// of Sports during Thursday–Sunday play (#16771).
    func filteredLiveGolfTournaments(for categoryID: String) -> [FeedItem] {
        guard categoryID == "all" || categoryID == "golf" else { return [] }
        return items.filter { item in
            item.type == "tournament" && item.tournament?.isLiveOrDelayedSurfacing == true
        }
    }

    func filteredTopMarkets(for categoryID: String) -> [FeedItem] {
        filteredItems(for: categoryID).filter { $0.type == "futures" }
    }

    func filteredFuturesShelfCards(for categoryID: String, limit: Int? = SportsFuturesShelf13013.maxCompactShelfCards) -> [SportsFuturesShelf13013.ShelfCard] {
        SportsFuturesShelf13013.shelfCards(
            from: items,
            groupedItems: groupedItems,
            for: categoryID,
            limit: limit
        )
    }

    func futuresShelfLeads(for categoryID: String) -> Bool {
        let now = clock()
        return SportsFuturesShelf13013.shelfLeads(
            live: filteredLiveNow(for: categoryID),
            upcoming: filteredUpcoming(for: categoryID),
            finished: filteredJustHappened(for: categoryID),
            now: now
        )
    }

    // MARK: - What the tab shows (#11288)

    /// True when at least one `FeedView` section would draw a card for this
    /// category.
    func showsCards(for categoryID: String) -> Bool {
        !filteredLiveGolfTournaments(for: categoryID).isEmpty
            || !filteredLiveNow(for: categoryID).isEmpty
            || !filteredJustHappened(for: categoryID).isEmpty
            || !filteredUpcoming(for: categoryID).isEmpty
            || !filteredFuturesShelfCards(for: categoryID, limit: nil).isEmpty
    }

    /// The live inputs to `tabState`. Pinned rows live in `PinManager`, so the
    /// view says whether any pinned card would draw.
    func tabState(for categoryID: String, pinnedAnywhere: Bool, pinnedInCategory: Bool) -> SportsTabState {
        Self.tabState(
            loading: loading,
            error: error,
            itemsEmpty: items.isEmpty,
            refreshFailed: refreshFailed,
            mainAnswered: mainAnswered,
            siblingsPending: siblingsPending,
            showsAnything: pinnedAnywhere || showsCards(for: "all"),
            showsInCategory: pinnedInCategory || showsCards(for: categoryID)
        )
    }

    /// #11288 — one decision for every state the Sports tab can land in. Before
    /// this, a successful main with nothing to render fell through to a list holding
    /// only the chip row: no message, no retry, and on a slow backfill a blank screen.
    static func tabState(
        loading: Bool,
        error: String?,
        itemsEmpty: Bool,
        refreshFailed: Bool,
        mainAnswered: Bool,
        siblingsPending: Bool,
        showsAnything: Bool,
        showsInCategory: Bool
    ) -> SportsTabState {
        if loading { return .loading }
        if let error, itemsEmpty { return .failed(error) }
        if showsInCategory { return .content }
        let stillLoading = !mainAnswered || siblingsPending
        if showsAnything { return .nothingInCategory(stillLoading: stillLoading) }
        return stillLoading ? .loading : .nothingToShow(refreshFailed: refreshFailed)
    }
}

/// #11288 — what the Sports tab draws. See `FeedViewModel.tabState`.
nonisolated enum SportsTabState: Equatable, Sendable {
    /// Cold load, or a load that can still produce cards: the labelled placeholder.
    case loading
    /// The cold main failed: the existing error screen with Try Again.
    case failed(String)
    /// Cards to show for the selected chip.
    case content
    /// The selected chip has nothing while other sports do. `stillLoading` while
    /// this load's requests may yet add some.
    case nothingInCategory(stillLoading: Bool)
    /// Every request has answered and nothing would draw: a message and Retry.
    /// `refreshFailed` when the latest main failed rather than came back empty.
    case nothingToShow(refreshFailed: Bool)
}

// MARK: - Production fetch conformance

extension APIClient: SportsFeedProviding {
    /// Main Sports feed on the fast backend contract (L2-207 / #1480): the native
    /// Sports tab requests `mode=sports` so the backend runs
    /// `_score_sports_mode_futures` (a single top-sports-futures query) instead of
    /// the full editorial Discover pipeline the Discover-default guard would
    /// otherwise force on an unparameterized request.
    ///
    /// Traced (native/006): the response's `X-Feed-Cache` arm is emitted as
    /// `sports_feed_network` alongside the existing `sports_feed_stage`. Without
    /// it a Sports first-card number is uninterpretable — latency measured the
    /// server floor at 38ms warm vs 861ms on a miss, so the same client code
    /// reads four times apart depending on an arm the app was not recording.
    nonisolated func fetchSportsFeed() async throws -> FeedResponse {
        try await fetchFeed(mode: "sports", trace: { AnalyticsService.trackSportsFeedNetwork($0) })
    }

    /// Events-only backfill, served raw as today (`include_futures=false` opts it
    /// out of the Discover-default guard). No `mode`: the guard only rewrites
    /// futures-carrying main requests, so this stays the same events-only response
    /// that powers Live Now / Just Happened / Upcoming.
    nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
        try await fetchSportsEventBackfill(limit: limit, offset: 0)
    }

    nonisolated func fetchSportsEventBackfill(limit: Int, offset: Int) async throws -> FeedResponse {
        try await fetchFeed(limit: limit, offset: offset, includeFutures: false)
    }

    nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
        try await fetchGroupedFeed(limit: limit)
    }

    nonisolated func fetchSportsDayFeed(
        day: String,
        timezone: String,
        utcOffsetMinutes: Int,
        sport: String?
    ) async throws -> SportsDayFeedResponse {
        try await fetchSportsDayFeed(
            day: day,
            timezone: timezone,
            utcOffsetMinutes: utcOffsetMinutes,
            sport: sport,
            cacheTTL: 60
        )
    }
}
