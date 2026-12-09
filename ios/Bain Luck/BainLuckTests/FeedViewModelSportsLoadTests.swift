import XCTest
@testable import Bain_Luck

/// L2-207 / #1480 — native **Sports** tab (`FeedViewModel.load()`) progressive
/// first-card critical path. The tab issues three requests (main fast
/// `mode=sports` feed, events-only backfill, grouped futures); first paint must
/// be gated on the MAIN response only, with the siblings merging in
/// independently — never blanking or reordering already-visible cards, never
/// turning sibling content into a false full-success when the main feed fails.
///
/// These drive the view model through the `SportsFeedProviding` seam with
/// deterministic, individually-gateable fakes and a capturing telemetry sink, so
/// request routing/shape, progressive render, delayed siblings, cancellation of
/// superseded loads, refresh, and per-stage milestone emission are all provable —
/// none of which a pure predicate test can reach.
@MainActor
final class FeedViewModelSportsLoadTests: XCTestCase {

    // MARK: - Async gate

    /// A manually-releasable async gate. `wait()` suspends until `open()` (or
    /// returns immediately if already opened).
    private nonisolated final class AsyncGate: @unchecked Sendable {
        private let lock = NSLock()
        private var opened = false
        private var conts: [CheckedContinuation<Void, Never>] = []

        func open() {
            let waiting: [CheckedContinuation<Void, Never>] = lock.withLock {
                opened = true
                let c = conts
                conts = []
                return c
            }
            waiting.forEach { $0.resume() }
        }

        func wait() async {
            await withCheckedContinuation { (cont: CheckedContinuation<Void, Never>) in
                let resumeNow: Bool = lock.withLock {
                    if opened { return true }
                    conts.append(cont)
                    return false
                }
                if resumeNow { cont.resume() }
            }
        }
    }

    // MARK: - Fakes

    /// Records each request and returns scripted replies. Any of the three methods
    /// can be independently gated so a delayed/failed sibling is deterministic.
    private nonisolated final class FakeSportsClient: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var _mainCalls = 0
        private var _backfillLimits: [Int] = []
        private var _groupedLimits: [Int] = []

        private let mainReply: Result<FeedResponse, Error>
        private let backfillReply: Result<FeedResponse, Error>
        private let groupedReply: Result<GroupedFeedResponse, Error>

        let mainGate: AsyncGate?
        let backfillGate: AsyncGate?
        let groupedGate: AsyncGate?

        init(
            main: Result<FeedResponse, Error>,
            backfill: Result<FeedResponse, Error>,
            grouped: Result<GroupedFeedResponse, Error>,
            mainGate: AsyncGate? = nil,
            backfillGate: AsyncGate? = nil,
            groupedGate: AsyncGate? = nil
        ) {
            self.mainReply = main
            self.backfillReply = backfill
            self.groupedReply = grouped
            self.mainGate = mainGate
            self.backfillGate = backfillGate
            self.groupedGate = groupedGate
        }

        var mainCalls: Int { lock.withLock { _mainCalls } }
        var backfillLimits: [Int] { lock.withLock { _backfillLimits } }
        var groupedLimits: [Int] { lock.withLock { _groupedLimits } }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            lock.withLock { _mainCalls += 1 }
            if let mainGate { await mainGate.wait() }
            return try mainReply.get()
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            lock.withLock { _backfillLimits.append(limit) }
            if let backfillGate { await backfillGate.wait() }
            return try backfillReply.get()
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            lock.withLock { _groupedLimits.append(limit) }
            if let groupedGate { await groupedGate.wait() }
            return try groupedReply.get()
        }
    }

    /// Main call #1 blocks on a gate and returns `first`; call #2+ returns
    /// `second` immediately. Backfill/grouped are always empty + immediate. Proves
    /// a superseded (older) load's late main response is discarded.
    ///
    /// ═══ WHICH CALL IS "CALL 1" IS A FACT THIS CLIENT KNOWS AND THE TEST CANNOT
    ///     GUESS (#2975) ═══
    ///
    /// The blocking arm is chosen by ARRIVAL ORDER at this client (`callCount == 1`),
    /// not by which `vm.load()` the test meant. The test used to sequence the two
    /// loads with a single `await Task.yield()`, which does not guarantee the
    /// `async let` child ever reached `fetchSportsFeed()`. When it had not, the
    /// test's *second* load became call 1, took the gate, and `openGate()` — which
    /// runs after that load returns — was unreachable. No timeout exists anywhere
    /// on the path, so the whole suite hung silently: observed 2026-09-03 (the
    /// filing) and again 2026-09-16 at 995/2513, ten minutes with no progress,
    /// under load average 752.
    ///
    /// So arrival is now ANNOUNCED rather than assumed: ``firstCallArrived`` opens
    /// the instant a call is numbered 1, and the test awaits that before issuing
    /// the second. The `Task.yield()` is gone, and with it the only scheduling
    /// assumption in the test.
    ///
    /// Both gates are the ``AsyncGate`` this file already had thirty lines up. The
    /// hand-rolled continuation this class used to carry was a second, weaker copy
    /// of it — single-waiter, and it resumed inside the lock — written when one was
    /// already here.
    private nonisolated final class SupersedeClient: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var callCount = 0
        /// Opened by the CLIENT when the first main call arrives. The test awaits
        /// this to know call 1 is in flight; nobody else opens it.
        let firstCallArrived = AsyncGate()
        /// Opened by the TEST to release call 1's late response.
        private let gate = AsyncGate()
        private let first: FeedResponse
        private let second: FeedResponse
        private let emptyEvents: FeedResponse
        private let emptyGrouped: GroupedFeedResponse

        init(first: FeedResponse, second: FeedResponse, emptyEvents: FeedResponse, emptyGrouped: GroupedFeedResponse) {
            self.first = first
            self.second = second
            self.emptyEvents = emptyEvents
            self.emptyGrouped = emptyGrouped
        }

        /// How many main calls have reached this client. Read by the test to pin
        /// that exactly one had arrived when it stopped waiting — the assertion
        /// that turns a future regression of #2975 into a red test instead of a
        /// suite that never finishes.
        var mainCallsArrived: Int { lock.withLock { callCount } }

        func openGate() { gate.open() }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            let n = lock.withLock { () -> Int in callCount += 1; return callCount }
            if n == 1 {
                firstCallArrived.open()
                await gate.wait()
                return first
            }
            return second
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse { emptyEvents }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse { emptyGrouped }
    }

    /// Returns scripted main replies in order (clamping to the last), with fixed
    /// events/grouped siblings. Lets one view model be loaded repeatedly with a
    /// success→failure→success main sequence (refresh-failure lifecycle).
    private nonisolated final class ScriptedMainClient: SportsFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var index = 0
        private let mains: [Result<FeedResponse, Error>]
        private let events: FeedResponse
        private let grouped: GroupedFeedResponse
        init(mains: [Result<FeedResponse, Error>], events: FeedResponse, grouped: GroupedFeedResponse) {
            self.mains = mains; self.events = events; self.grouped = grouped
        }
        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            let reply = lock.withLock { () -> Result<FeedResponse, Error> in
                let r = mains[min(index, mains.count - 1)]
                index += 1
                return r
            }
            return try reply.get()
        }
        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse { events }
        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse { grouped }
    }

    private nonisolated final class TelemetrySink: @unchecked Sendable {
        private let lock = NSLock()
        private var events: [SportsFeedStage] = []
        func record(_ e: SportsFeedStage) { lock.withLock { events.append(e) } }
        var all: [SportsFeedStage] { lock.withLock { events } }
        var kinds: [SportsFeedStage.Kind] { lock.withLock { events.map(\.kind) } }
        func stage(_ k: SportsFeedStage.Kind) -> SportsFeedStage? { lock.withLock { events.first { $0.kind == k } } }
    }

    // MARK: - Fixtures

    private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func eventJSON(_ id: Int, status: String) -> String {
        """
        {"type":"event","score":90,"data":{"id":\(id),"home_team":"Home \(id)","away_team":"Away \(id)","status":"\(status)"}}
        """
    }

    private func futuresJSON(_ id: Int) -> String {
        """
        {"type":"futures","score":88,"data":{"id":\(id),"name":"Market \(id)?","llm_sport_category":"basketball","source":"kalshi","status":"open","top_outcomes":[{"id":\(id * 10),"name":"A","probability":0.55,"rank":1,"movement":0.02}],"outcome_count":1}}
        """
    }

    private func feed(_ itemJSONs: [String], total: Int = 9999) throws -> FeedResponse {
        let json = """
        {"items":[\(itemJSONs.joined(separator: ","))],"total":\(total),"limit":50,"offset":0,"has_more":true}
        """
        return try Self.decoder().decode(FeedResponse.self, from: Data(json.utf8))
    }

    private func groupedResponse(_ count: Int) throws -> GroupedFeedResponse {
        let items = (0..<count).map { i in
            """
            {"type":"playoff_progression","group_key":"g\(i)","entity_name":"Team \(i)","stages":[{"id":\(i),"label":"Round 1","probability":0.5,"status":"active"}]}
            """
        }
        let json = """
        {"feed":[\(items.joined(separator: ","))],"total":\(count),"limit":20,"offset":0}
        """
        return try Self.decoder().decode(GroupedFeedResponse.self, from: Data(json.utf8))
    }

    private func emptyFeed() throws -> FeedResponse { try feed([]) }
    private func emptyGrouped() throws -> GroupedFeedResponse { try groupedResponse(0) }

    /// Poll the main actor until `cond` holds (or a generous cap), yielding so the
    /// in-flight `load()` task can make progress on the single-threaded actor.
    private func waitUntil(_ cond: () -> Bool, cap: Int = 5000) async {
        var n = 0
        while !cond() && n < cap { await Task.yield(); n += 1 }
    }

    // MARK: - Item 1: request shape / routing

    func testMainTabRequestsSportsContractPlusEventBackfillAndGrouped() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled"), futuresJSON(10)])),
            backfill: .success(try feed([], total: 0)),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertEqual(fake.mainCalls, 1, "main tab routes through the fast sports contract (mode=sports)")
        XCTAssertEqual(fake.backfillLimits, [FeedViewModel.supplementalEventLimit],
                       "events-only backfill requested at the 200-event limit")
        XCTAssertEqual(fake.groupedLimits, [FeedViewModel.groupedFeedLimit],
                       "grouped futures requested at the 20 limit")
        XCTAssertFalse(vm.loading)
        XCTAssertNil(vm.error)
    }

    // MARK: - Item 1: progressive render — main gates first paint

    func testMainSuccessRemovesSkeletonWithoutWaitingForSiblings() async throws {
        let backfillGate = AsyncGate()
        let groupedGate = AsyncGate()
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(2)),
            backfillGate: backfillGate,
            groupedGate: groupedGate
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        let task = Task { await vm.load() }

        // Main resolves first; skeleton comes down while BOTH siblings are gated.
        await waitUntil { !vm.loading && vm.items.count == 1 }
        XCTAssertFalse(vm.loading, "skeleton removed on main success")
        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "only the main feed is on screen")
        XCTAssertTrue(vm.groupedItems.isEmpty, "grouped has NOT merged yet")

        backfillGate.open()
        groupedGate.open()
        await task.value

        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-2"], "backfill merged after first paint")
        XCTAssertEqual(vm.groupedItems.count, 2, "grouped merged after first paint")
    }

    /// Grouped must not be held hostage behind a slow 200-event backfill.
    func testGroupedPublishesIndependentlyOfSlowBackfill() async throws {
        let backfillGate = AsyncGate()  // backfill stays slow
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(3)),  // grouped is fast (ungated)
            backfillGate: backfillGate
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        let task = Task { await vm.load() }

        // Grouped should land while the backfill is still blocked.
        await waitUntil { vm.groupedItems.count == 3 }
        XCTAssertEqual(vm.groupedItems.count, 3, "grouped published without waiting on the backfill")
        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "backfill not yet merged")

        backfillGate.open()
        await task.value
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-2"])
    }

    // MARK: - Item 1: backfill dedup, events-only, main order preserved

    func testBackfillIsEventsOnlyDedupedAndPreservesMainOrder() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled"), futuresJSON(10)])),
            backfill: .success(try feed([
                eventJSON(1, status: "scheduled"),   // dup of main → excluded
                eventJSON(3, status: "live"),         // new live event → appended (#10001)
                eventJSON(2, status: "scheduled"),    // new non-live event → appended
                futuresJSON(11),                       // futures in backfill → excluded (events-only)
            ])),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertEqual(vm.items.map(\.id), ["event-1", "futures-10", "event-3", "event-2"],
                       "main order preserved; new events appended in backfill order; dup/futures excluded")
    }

    // MARK: - #10001: a live game outside main's 50 still reaches the phone

    /// Main is the first 50 of `mode=sports`; the server hoists at most 10 priced
    /// live games into its first 20 slots, so on a busy game day a live game can sit
    /// past slot 50 and arrive only in the backfill. It must land under Live, count
    /// on the tab badge, and arm live refresh — before #10001 it was dropped.
    func testLiveBackfillRowReachesLiveSectionBadgeAndRefresh10001() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "live"), eventJSON(2, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(7, status: "live")])),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertEqual(vm.liveNow.map(\.id), ["event-1", "event-7"],
                       "main's live game first, then the live game only the backfill carried")
        XCTAssertEqual(vm.liveCount, 2, "the tab badge counts the backfill's live game")
    }

    /// The refresh half: when the ONLY live game came from the backfill, live
    /// refresh must still arm. Main has nothing live, so the arm comes from the
    /// post-merge `configureAutoRefresh()`.
    func testLiveGameOnlyInBackfillArmsAutoRefresh10001() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(7, status: "live")])),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: true)

        await vm.load()

        XCTAssertTrue(vm.refreshArmed, "a backfill-only live game arms live refresh")
        vm.viewDidStop()               // stop the real timer before it can fire
    }

    /// Main's row wins a duplicate id: a backfill copy that says `live` never
    /// replaces or doubles main's row, whatever its status.
    func testMainRowWinsDuplicateIdOverLiveBackfillCopy10001() {
        let decoder = Self.decoder()
        func item(_ json: String) -> FeedItem { try! decoder.decode(FeedItem.self, from: Data(json.utf8)) }
        let main = [item(eventJSON(5, status: "final"))]
        let backfill = [item(eventJSON(5, status: "live")), item(eventJSON(6, status: "live"))]

        let merged = FeedViewModel.mergeFeedItems(main, withEventsFrom: backfill)

        XCTAssertEqual(merged.map(\.id), ["event-5", "event-6"])
        XCTAssertEqual(merged.first?.event?.status, "final", "main's status survives the live duplicate")
    }

    // MARK: - Item 1: main failure is retryable, no false success

    func testMainFailureIsRetryableAndDoesNotPublishSiblingContent() async throws {
        let fake = FakeSportsClient(
            main: .failure(URLError(.timedOut)),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(2))
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertNotNil(vm.error, "main failure surfaces a retryable error")
        XCTAssertTrue(vm.items.isEmpty, "sibling content is NOT published as a false full-success")
        XCTAssertTrue(vm.groupedItems.isEmpty)
        XCTAssertFalse(vm.loading)
    }

    // MARK: - L2-215 Item 2: quiet cancellation parity (mirrors DiscoverViewModel L2-214)

    /// A cancellation WRAPPED as `APIError.networkError(NSURLErrorCancelled)` — what a
    /// torn-down `.task`/`.refreshable` or a superseded `startLoad()` actually throws
    /// on the Sports feed request.
    private func wrappedCancellation() -> APIError {
        APIError.networkError(underlying: NSError(domain: NSURLErrorDomain, code: NSURLErrorCancelled))
    }

    /// Cold load, every cancellation form: no error/retry screen, no `refreshFailed`,
    /// and NO `.main` failure stage is emitted (the load returns before `emit`).
    func testCancellationDuringColdMainIsQuietExitNoFailureTelemetry() async throws {
        let forms: [(String, Error)] = [
            ("raw CancellationError", CancellationError()),
            ("URLError.cancelled", URLError(.cancelled)),
            ("wrapped APIError.networkError(cancelled)", wrappedCancellation()),
        ]
        for (label, err) in forms {
            let sink = TelemetrySink()
            let fake = FakeSportsClient(
                main: .failure(err),
                backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
                grouped: .success(try groupedResponse(2))
            )
            let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

            await vm.load()

            XCTAssertNil(vm.error, "\(label): cancellation is not surfaced as an error")
            XCTAssertFalse(vm.refreshFailed, "\(label): cancellation is not a refresh failure")
            XCTAssertTrue(vm.items.isEmpty, "\(label): sibling content is not published on a cancelled main")
            XCTAssertFalse(vm.loading, "\(label): loading resolved")
            XCTAssertNil(sink.stage(.main), "\(label): no false success:false main stage emitted")
        }
    }

    /// A genuine transport failure WRAPPED as `APIError.networkError` (non-cancel)
    /// must STILL surface — the predicate only swallows cancellation, not real errors.
    func testWrappedNonCancellationTransportFailureStillSurfaces() async throws {
        let sink = TelemetrySink()
        let realFailure = APIError.networkError(
            underlying: NSError(domain: NSURLErrorDomain, code: NSURLErrorTimedOut))
        let fake = FakeSportsClient(
            main: .failure(realFailure),
            backfill: .success(try emptyFeed()),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertNotNil(vm.error, "a real wrapped transport failure is still surfaced")
        XCTAssertEqual(sink.stage(.main)?.success, false, "real failure still emits a success:false stage")
    }

    /// On a REFRESH (content already on screen), a wrapped cancellation preserves the
    /// existing cards and raises neither an error banner nor `refreshFailed` — the
    /// cached-content case, distinct from a genuine refresh failure.
    func testWrappedCancellationOnRefreshPreservesContentNoBanner() async throws {
        let fake = ScriptedMainClient(
            mains: [
                .success(try feed([eventJSON(1, status: "scheduled")])),  // initial load
                .failure(wrappedCancellation()),                          // refresh cancelled
            ],
            events: try emptyFeed(),
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "initial content present")

        await vm.load()  // refresh — main throws wrapped cancellation

        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "cancelled refresh preserves cached content")
        XCTAssertNil(vm.error, "cancelled refresh raises no error banner")
        XCTAssertFalse(vm.refreshFailed, "cancelled refresh is not a refresh failure")
    }

    /// Contrast: a GENUINE refresh failure (non-cancel) DOES set `refreshFailed` while
    /// keeping content — proving the parity change did not swallow real failures.
    func testGenuineRefreshFailureStillFlagsRefreshFailed() async throws {
        let fake = ScriptedMainClient(
            mains: [
                .success(try feed([eventJSON(1, status: "scheduled")])),
                .failure(URLError(.badServerResponse)),
            ],
            events: try emptyFeed(),
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()
        await vm.load()

        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "content preserved on refresh failure")
        XCTAssertTrue(vm.refreshFailed, "a real refresh failure is honestly flagged")
        XCTAssertNil(vm.error, "refresh failure keeps content, no cold error screen")
    }

    // MARK: - Item 1: grouped failure honest + non-fatal

    func testGroupedFailureIsNonFatal() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .failure(URLError(.badServerResponse))
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertNil(vm.error, "grouped failure never fails the tab")
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-2"], "main + backfill still render")
        XCTAssertTrue(vm.groupedItems.isEmpty)
        XCTAssertFalse(vm.loading)
    }

    /// Backfill failure is also non-fatal — the main feed remains.
    func testBackfillFailureIsNonFatal() async throws {
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .failure(URLError(.badServerResponse)),
            grouped: .success(try groupedResponse(1))
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertNil(vm.error)
        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "main feed intact despite backfill miss")
        XCTAssertEqual(vm.groupedItems.count, 1)
    }

    // MARK: - Superseded / refresh safety

    func testSupersededLoadDiscardsLateMainResponse() async throws {
        let a = try feed([eventJSON(1, status: "scheduled")])
        let b = try feed([eventJSON(9, status: "scheduled")])
        let fake = SupersedeClient(
            first: a, second: b,
            emptyEvents: try emptyFeed(), emptyGrouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        async let loadA: Void = vm.load()   // call 1 — main blocks on the gate

        // #2975: wait for the fact, not for the scheduler. `await Task.yield()`
        // used to stand here and yields exactly once, which does not guarantee
        // the child above reached the client — when it had not, the load below
        // became call 1, took the gate, and `openGate()` was never reached.
        await fake.firstCallArrived.wait()
        XCTAssertEqual(fake.mainCallsArrived, 1,
                       "exactly one main call is in flight — if this is 0 the gate is about to be "
                       + "taken by load B and the old shape would have hung here instead of failing")

        await vm.load()                      // call 2 — publishes B, advances generation

        XCTAssertEqual(vm.items.map(\.id), ["event-9"], "newer load B published")

        fake.openGate()                      // A's late main returns now
        await loadA

        XCTAssertEqual(vm.items.map(\.id), ["event-9"],
                       "superseded load A's late response discarded — no clobber/blank/reorder")
    }

    func testRefreshReplacesFeedInPlaceWithoutSkeleton() async throws {
        let fake1 = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try emptyFeed()),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake1, telemetry: nil, autoRefreshEnabled: false)
        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1"])
        XCTAssertFalse(vm.loading)

        // A refresh (items already present) must not re-raise the skeleton.
        await vm.load()
        XCTAssertFalse(vm.loading, "refresh keeps content on screen, no skeleton flash")
    }

    // MARK: - Item 2: telemetry

    func testTelemetryEmitsThreeDataReadyStages() async throws {
        // L2-209 Item 2 / C68: each stage reports a DATA-ready milestone (model
        // assignment). The misleading model-assignment "first-real-card" field is
        // gone — the true on-screen first render is a separate view-driven
        // `sports_feed_first_render` event that never fires for an empty main.
        let sink = TelemetrySink()
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(1))
        )
        let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertEqual(Set(sink.kinds), Set([.main, .eventsBackfill, .grouped]),
                       "all three stages report")
        for stage in sink.all {
            XCTAssertGreaterThanOrEqual(stage.dataReadyMs, 0, "each stage carries a data-ready milestone")
        }
        XCTAssertTrue(try XCTUnwrap(sink.stage(.main)).success)
    }

    // MARK: - Item 1: structured sibling ownership (C68-P2)

    func testViewDidStopDiscardsInFlightSiblingMerges() async throws {
        // Main publishes; both siblings are gated (in flight). The view then stops
        // (disappear). Pre-fix, siblings were unstructured `Task`s and `stopRefresh()`
        // did NOT bump the generation, so a late backfill/grouped still merged after
        // the view was gone. Now `viewDidStop()` invalidates the generation, so the
        // late siblings are dropped by the merge guard.
        let backfillGate = AsyncGate()
        let groupedGate = AsyncGate()
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(3)),
            backfillGate: backfillGate,
            groupedGate: groupedGate
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        let task = Task { await vm.load() }
        await waitUntil { !vm.loading && vm.items.count == 1 }
        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "main published, siblings still gated")

        vm.viewDidStop()               // view disappears → generation invalidated

        backfillGate.open()
        groupedGate.open()
        await task.value

        XCTAssertEqual(vm.items.map(\.id), ["event-1"],
                       "a stopped view's late backfill did not merge")
        XCTAssertTrue(vm.groupedItems.isEmpty,
                      "a stopped view's late grouped did not publish")
    }

    // MARK: - Item 2: refresh armed immediately after main (C68-P2)

    func testAutoRefreshArmsImmediatelyAfterMainEvenWithSlowSiblings() async throws {
        // A live game must have its refresh timer armed the moment the main feed
        // publishes — pre-fix, `configureAutoRefresh()` ran only AFTER awaiting both
        // siblings, so a slow/hung sibling left a live game with no refresh timer.
        let backfillGate = AsyncGate()
        let groupedGate = AsyncGate()
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "live")])),
            backfill: .success(try emptyFeed()),
            grouped: .success(try emptyGrouped()),
            backfillGate: backfillGate,
            groupedGate: groupedGate
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: true)

        let task = Task { await vm.load() }
        await waitUntil { !vm.loading && vm.items.count == 1 }
        XCTAssertTrue(vm.refreshArmed,
                      "auto-refresh armed right after main, not deferred behind slow siblings")

        vm.viewDidStop()               // stop the real timer before it can fire
        XCTAssertFalse(vm.refreshArmed)
        backfillGate.open()
        groupedGate.open()
        await task.value
    }

    // MARK: - Item 2: honest non-initial refresh failure (C68-P2)

    func testNonInitialRefreshFailureKeepsContentAndFlagsRefreshFailed() async throws {
        // Main succeeds, then fails on a refresh (items already present). Pre-fix the
        // catch path only set an error when `isInitial`, so a refresh failure was
        // silent — stale content presented as fresh. Now `refreshFailed` surfaces a
        // non-blocking retryable state while the content is preserved.
        let fake = ScriptedMainClient(
            mains: [.success(try feed([eventJSON(1, status: "scheduled")])),
                    .failure(URLError(.timedOut))],
            events: try emptyFeed(),
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1"])
        XCTAssertFalse(vm.refreshFailed)

        await vm.load()   // refresh — main fails

        XCTAssertEqual(vm.items.map(\.id), ["event-1"], "content retained on refresh failure")
        XCTAssertTrue(vm.refreshFailed, "refresh failure surfaced honestly")
        XCTAssertNil(vm.error, "no full-screen error while content is present")
        XCTAssertFalse(vm.loading)
    }

    func testSuccessfulRefreshClearsRefreshFailed() async throws {
        let fake = ScriptedMainClient(
            mains: [.success(try feed([eventJSON(1, status: "scheduled")])),
                    .failure(URLError(.timedOut)),
                    .success(try feed([eventJSON(1, status: "scheduled"), eventJSON(5, status: "scheduled")]))],
            events: try emptyFeed(),
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: fake, telemetry: nil, autoRefreshEnabled: false)
        await vm.load()
        await vm.load()
        XCTAssertTrue(vm.refreshFailed)
        await vm.load()   // recovers
        XCTAssertFalse(vm.refreshFailed, "a later successful refresh clears the failed state")
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-5"])
    }

    // MARK: - Item 2: empty successful main (C68-P2)

    func testEmptyMainSuccessEmitsDataReadyWithoutConflatedFirstCard() async throws {
        // An empty-but-successful main must still report a data-ready stage, but the
        // (removed) model-assignment first-card metric can no longer fire for zero
        // cards; the real first render is view-driven and never fires with no cards
        // to appear.
        let sink = TelemetrySink()
        let fake = FakeSportsClient(
            main: .success(try emptyFeed()),
            backfill: .success(try emptyFeed()),
            grouped: .success(try emptyGrouped())
        )
        let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

        await vm.load()

        let main = try XCTUnwrap(sink.stage(.main))
        XCTAssertTrue(main.success, "empty main is a successful response")
        XCTAssertEqual(main.itemCount, 0)
        XCTAssertGreaterThanOrEqual(main.dataReadyMs, 0)
        XCTAssertTrue(vm.items.isEmpty)
    }

    func testTelemetryMainFailureEmitsOnlyFailedMainStage() async throws {
        let sink = TelemetrySink()
        let fake = FakeSportsClient(
            main: .failure(URLError(.timedOut)),
            backfill: .success(try feed([eventJSON(2, status: "scheduled")])),
            grouped: .success(try groupedResponse(1))
        )
        let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertEqual(sink.kinds, [.main], "no sibling stages emit when main fails")
        XCTAssertFalse(try XCTUnwrap(sink.stage(.main)).success)
    }

    func testTelemetryReportsSiblingMissHonestly() async throws {
        let sink = TelemetrySink()
        let fake = FakeSportsClient(
            main: .success(try feed([eventJSON(1, status: "scheduled")])),
            backfill: .failure(URLError(.badServerResponse)),
            grouped: .failure(URLError(.badServerResponse))
        )
        let vm = FeedViewModel(client: fake, telemetry: { sink.record($0) }, autoRefreshEnabled: false)

        await vm.load()

        XCTAssertTrue(try XCTUnwrap(sink.stage(.main)).success)
        XCTAssertFalse(try XCTUnwrap(sink.stage(.eventsBackfill)).success, "backfill miss reported")
        XCTAssertFalse(try XCTUnwrap(sink.stage(.grouped)).success, "grouped miss reported")
    }

    // MARK: - #15184: retain prior backfill games across refreshes until new backfill answers

    private nonisolated final class ScriptedSportsRefreshClient: SportsFeedProviding, @unchecked Sendable {
        struct Step: Sendable {
            let main: Result<FeedResponse, Error>
            let backfill: Result<FeedResponse, Error>
            let backfillArrived: AsyncGate?
            let backfillGate: AsyncGate?
        }

        private let lock = NSLock()
        private var mainIdx = 0
        private var backfillIdx = 0
        private let steps: [Step]
        private let grouped: GroupedFeedResponse

        init(steps: [Step], grouped: GroupedFeedResponse) {
            self.steps = steps
            self.grouped = grouped
        }

        nonisolated func fetchSportsFeed() async throws -> FeedResponse {
            let step = lock.withLock { () -> Step in
                let s = steps[min(mainIdx, steps.count - 1)]
                mainIdx += 1
                return s
            }
            return try step.main.get()
        }

        nonisolated func fetchSportsEventBackfill(limit: Int) async throws -> FeedResponse {
            let step = lock.withLock { () -> Step in
                let s = steps[min(backfillIdx, steps.count - 1)]
                backfillIdx += 1
                return s
            }
            step.backfillArrived?.open()
            if let gate = step.backfillGate { await gate.wait() }
            return try step.backfill.get()
        }

        nonisolated func fetchSportsGroupedFeed(limit: Int) async throws -> GroupedFeedResponse {
            grouped
        }
    }

    func testRefreshRetainsLastBackfillWhileNewBackfillInFlightAndReplacesWhenItAnswers() async throws {
        let refreshBackfillArrived = AsyncGate()
        let refreshBackfillGate = AsyncGate()
        let client = ScriptedSportsRefreshClient(
            steps: [
                .init(
                    main: .success(try feed([eventJSON(1, status: "live")])),
                    backfill: .success(try feed([eventJSON(101, status: "live"), eventJSON(102, status: "scheduled")], total: 2)),
                    backfillArrived: nil,
                    backfillGate: nil
                ),
                .init(
                    main: .success(try feed([eventJSON(1, status: "live"), eventJSON(2, status: "scheduled")])),
                    backfill: .success(try feed([eventJSON(103, status: "live")], total: 1)),
                    backfillArrived: refreshBackfillArrived,
                    backfillGate: refreshBackfillGate
                ),
            ],
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(client: client, telemetry: nil, autoRefreshEnabled: false)

        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-101", "event-102"])

        let refreshTask = Task { await vm.load() }
        await refreshBackfillArrived.wait()
        // Main #2 has published while backfill #2 is still waiting: prior backfill's games stay visible.
        await waitUntil { vm.items.contains { $0.id == "event-2" } }
        XCTAssertEqual(
            vm.items.map(\.id),
            ["event-1", "event-2", "event-101", "event-102"],
            "Prior backfill games must not blink out during refresh before the new backfill answers"
        )

        refreshBackfillGate.open()
        await refreshTask.value

        XCTAssertEqual(
            vm.items.map(\.id),
            ["event-1", "event-2", "event-103"],
            "Once new backfill answers, it replaces the retained backfill cleanly"
        )
    }

    private final class MutableClock: @unchecked Sendable {
        private let lock = NSLock()
        private var current: Date
        init(_ initial: Date) { self.current = initial }
        func now() -> Date { lock.withLock { current } }
        func advance(by seconds: TimeInterval) {
            lock.withLock { current = current.addingTimeInterval(seconds) }
        }
    }

    func testRefreshKeepsPriorBackfillWhenNewBackfillFails() async throws {
        let sink = TelemetrySink()
        let clock = MutableClock(Date(timeIntervalSince1970: 1_700_000_000))
        let client = ScriptedSportsRefreshClient(
            steps: [
                .init(
                    main: .success(try feed([eventJSON(1, status: "scheduled")])),
                    backfill: .success(try feed([eventJSON(101, status: "live")], total: 1)),
                    backfillArrived: nil,
                    backfillGate: nil
                ),
                .init(
                    main: .success(try feed([eventJSON(1, status: "scheduled")])),
                    backfill: .failure(URLError(.timedOut)),
                    backfillArrived: nil,
                    backfillGate: nil
                ),
            ],
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(
            client: client,
            telemetry: { sink.record($0) },
            clock: { clock.now() },
            autoRefreshEnabled: false
        )

        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-101"])
        XCTAssertEqual(vm.liveCount, 1)

        // Failed backfill within the 90s retention window keeps the prior backfill games.
        clock.advance(by: 30)
        await vm.load()
        XCTAssertEqual(
            vm.items.map(\.id),
            ["event-1", "event-101"],
            "Failed refresh backfill within 90s must preserve prior backfill games on screen"
        )
        XCTAssertEqual(vm.liveCount, 1)
        XCTAssertEqual(
            sink.all.filter { $0.kind == .eventsBackfill }.map(\.success),
            [true, false]
        )
    }

    func testRefreshDropsPriorBackfillWhenFailedPastMaxAge() async throws {
        let sink = TelemetrySink()
        let clock = MutableClock(Date(timeIntervalSince1970: 1_700_000_000))
        let client = ScriptedSportsRefreshClient(
            steps: [
                .init(
                    main: .success(try feed([eventJSON(1, status: "scheduled")])),
                    backfill: .success(try feed([eventJSON(101, status: "live")], total: 1)),
                    backfillArrived: nil,
                    backfillGate: nil
                ),
                .init(
                    main: .success(try feed([eventJSON(1, status: "scheduled")])),
                    backfill: .failure(URLError(.timedOut)),
                    backfillArrived: nil,
                    backfillGate: nil
                ),
            ],
            grouped: try emptyGrouped()
        )
        let vm = FeedViewModel(
            client: client,
            telemetry: { sink.record($0) },
            clock: { clock.now() },
            autoRefreshEnabled: false
        )

        await vm.load()
        XCTAssertEqual(vm.items.map(\.id), ["event-1", "event-101"])
        XCTAssertEqual(vm.liveCount, 1)

        // Once the retained backfill is older than 90s, a failed backfill leaves main alone.
        clock.advance(by: FeedViewModel.retainedBackfillMaxAge + 1)
        await vm.load()
        XCTAssertEqual(
            vm.items.map(\.id),
            ["event-1"],
            "Stale retained backfill past 90s must be dropped on failure rather than freezing live games"
        )
        let expectedMainTotal = try feed([eventJSON(1, status: "scheduled")]).total
        XCTAssertEqual(vm.liveCount, 0)
        XCTAssertEqual(vm.total, expectedMainTotal)
        XCTAssertEqual(
            sink.all.filter { $0.kind == .eventsBackfill }.map(\.success),
            [true, false]
        )
    }
}
