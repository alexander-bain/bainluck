import Foundation
import XCTest
@testable import Bain_Luck

/// #14911 PR 1 (Ask less) — regression guards for:
/// 1. Discover holding its market stream open across card scrolls.
/// 2. First run sharing one `/api/feed` fetch and checking examples in small batches.
/// 3. Device push registration happening once per launch / respecting failure cooldown.
/// 4. Discover feed loads honoring server `retry_after` instead of hammering in a 6s loop.
@MainActor
final class RateLimitAskLess14911Tests: XCTestCase {

    // MARK: - Helpers

    private nonisolated final class CountingMarketHandle: LiveStreamHandle, @unchecked Sendable {
        private let lock = NSLock()
        private var handlers: [String: [@MainActor (String) -> Void]] = [:]
        private var closedFlag = false

        var isClosed: Bool { lock.withLock { closedFlag } }

        func on(_ event: String, _ handler: @escaping @MainActor (String) -> Void) {
            lock.withLock { handlers[event, default: []].append(handler) }
        }

        func close() {
            lock.withLock {
                closedFlag = true
                handlers.removeAll()
            }
        }
    }

    private nonisolated final class CountingDiscoverClient: DiscoverFeedProviding, DiscoverPriceCardsProviding, @unchecked Sendable {
        private let lock = NSLock()
        private let feed: FeedResponse
        private let errorOnFetch: Error?
        private var _feedCalls = 0
        private var _priceCalls = 0

        var feedCalls: Int { lock.withLock { _feedCalls } }
        var priceCalls: Int { lock.withLock { _priceCalls } }

        init(feed: FeedResponse, errorOnFetch: Error? = nil) {
            self.feed = feed
            self.errorOnFetch = errorOnFetch
        }

        func fetchDiscoverFeed(
            limit: Int,
            offset: Int,
            eventPct: Double?,
            cacheTTL: TimeInterval?
        ) async throws -> FeedResponse {
            lock.withLock { _feedCalls += 1 }
            if let errorOnFetch { throw errorOnFetch }
            return feed
        }

        func fetchDiscoverPriceCards(eventIds: [Int], marketIds: [Int]) async throws -> DiscoverPriceCards {
            lock.withLock { _priceCalls += 1 }
            return DiscoverPriceCards(items: [], dispositions: [:], builtAt: 100)
        }
    }

    private nonisolated final class EmptyLastGood: DiscoverLastGoodReading, @unchecked Sendable {
        func loadLastGoodFeed() async -> CachedDiscoverFeed? { nil }
    }

    private nonisolated struct MemoryDeviceIdentityStore: DeviceIdentityStoring254A, @unchecked Sendable {
        let fixed = DeviceIdentity254A(
            deviceID: UUID(uuidString: "22222222-3333-4444-5555-666666666666")!,
            secret: String(repeating: "c", count: 64)
        )
        func loadOrCreate() -> DeviceIdentity254A { fixed }
    }

    @MainActor
    private final class MockDeviceTransport: PushDeviceTransport254A {
        var putCount = 0
        var failNextPut = false

        func putDevice(identity: DeviceIdentity254A, state: PushDeviceState254A) async throws {
            if failNextPut {
                failNextPut = false
                throw PushDeviceClientError254A.unavailable
            }
            putCount += 1
        }

        func claimDevice(identity: DeviceIdentity254A, bearer: String) async throws {}

        func readActivityRegistration(id: String, identity: DeviceIdentity254A) async throws -> GameActivityRegistrationMetadata {
            GameActivityRegistrationMetadata(activityID: id, eventID: 1, version: 1, isActive: true)
        }

        func mutateActivityRegistration(
            id: String,
            eventID: Int,
            token: String?,
            version: Int,
            mutationID: UUID,
            identity: DeviceIdentity254A
        ) async throws -> GameActivityRegistrationMetadata {
            GameActivityRegistrationMetadata(activityID: id, eventID: eventID, version: version + 1, isActive: token != nil)
        }
    }

    private func decodeJSON<T: Decodable>(_ type: T.Type, object: Any) throws -> T {
        let data = try JSONSerialization.data(withJSONObject: object)
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: data)
    }

    private func futuresItem(id: Int, category: String = "Sports", question: String? = nil) throws -> FeedItem {
        let obj: [String: Any] = [
            "type": "futures",
            "score": 90,
            "data": [
                "id": id,
                "name": question ?? "Synthetic Market \(id)",
                "question": question ?? "Will team \(id) win the championship?",
                "category": category,
                "status": "open",
                "probability_revision": 1,
                "outcome_observed_at": ["\(id * 10)": "2026-10-01T00:00:00Z"],
                "top_outcomes": [
                    ["id": id * 10, "name": "Yes", "probability": 0.55, "price_observed_at": "2026-10-01T00:00:00Z"],
                    ["id": id * 10 + 1, "name": "No", "probability": 0.45, "price_observed_at": "2026-10-01T00:00:00Z"],
                ],
            ],
        ]
        return try decodeJSON(FeedItem.self, object: obj)
    }

    // MARK: - 1. Discover stream stays open across scrolling 10 market cards

    func testScrollingTenMarketCardsOpensAtMostOneMarketStream() async throws {
        let cards = try (1...12).map { try futuresItem(id: $0) }
        let feedObj: [String: Any] = [
            "items": try cards.map { card -> Any in
                let id = card.futures!.id
                return [
                    "type": "futures",
                    "score": 90,
                    "data": [
                        "id": id,
                        "name": "Synthetic Market \(id)",
                        "question": "Will team \(id) win the championship?",
                        "category": "Sports",
                        "status": "open",
                        "probability_revision": 1,
                        "outcome_observed_at": ["\(id * 10)": "2026-10-01T00:00:00Z"],
                        "top_outcomes": [
                            ["id": id * 10, "name": "Yes", "probability": 0.55, "price_observed_at": "2026-10-01T00:00:00Z"],
                            ["id": id * 10 + 1, "name": "No", "probability": 0.45, "price_observed_at": "2026-10-01T00:00:00Z"],
                        ],
                    ],
                ]
            },
            "total": 12,
            "limit": 50,
            "offset": 0,
            "has_more": false,
            "edition": "ed-scroll-14911",
        ]
        let feed = try decodeJSON(FeedResponse.self, object: feedObj)
        let client = CountingDiscoverClient(feed: feed)

        var openedStreams: [[Int]] = []
        let vm = DiscoverViewModel(
            client: client,
            priceClient: client,
            makePriceMarketHandle: { ids in
                openedStreams.append(ids)
                return CountingMarketHandle()
            },
            lastGood: EmptyLastGood(),
            telemetry: nil,
            marketStreamDebounce: 1.5,
            monitorNetworkPath: false
        )
        _ = await vm.load()

        // Appear on cards 0...1 and scroll across 10 consecutive market cards (cards 0...11).
        vm.setPriceCardsVisible(owner: cards[0].id, cards: [cards[0]], visible: true)
        vm.setPriceCardsVisible(owner: cards[1].id, cards: [cards[1]], visible: true)
        vm.setPriceDeliveryActive(true)
        XCTAssertEqual(openedStreams.count, 1)

        for idx in 2..<12 {
            vm.setPriceCardsVisible(owner: cards[idx].id, cards: [cards[idx]], visible: true)
            vm.setPriceCardsVisible(owner: cards[idx - 2].id, cards: [], visible: false)
        }

        XCTAssertLessThanOrEqual(
            openedStreams.count,
            1,
            "Scrolling 10 cards must keep the single market stream open instead of tearing down and reopening"
        )
        XCTAssertEqual(openedStreams.first, Array(1...12))

        vm.setPriceDeliveryActive(false)
    }

    // MARK: - 2. First run shares one feed read and caps example validation concurrency

    func testFirstRunReadsFeedOnceAndChecksExamplesInBoundedBatches() async throws {
        let suite = "RateLimitAskLess14911.FirstRun.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { UserDefaults.standard.removePersistentDomain(forName: suite) }

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let emptySearch = try decoder.decode(
            SearchResponse.self,
            from: Data(#"{"query":"","teams":[],"event_concepts":[],"results":[],"futures":[]}"#.utf8)
        )
        let sampleTeams = try decoder.decode(
            [TeamSearchResult].self,
            from: Data(#"[{"id":501,"name":"Harbor Hawks","location":"Harbor","sport_key":"basketball_nba","logo_url":null,"abbreviation":"HHK","sports":[]}]"#.utf8)
        )
        let sampleFeedItems: [FeedItem] = try [
            decodeJSON(FeedItem.self, object: [
                "type": "event",
                "score": 95,
                "data": [
                    "id": 7001,
                    "sport": "basketball_nba",
                    "sport_name": "Basketball",
                    "home_team": "Harbor Hawks",
                    "away_team": "River Owls",
                    "commence_time": "2026-10-10T20:00:00Z",
                    "status": "scheduled",
                ],
            ]),
            decodeJSON(FeedItem.self, object: [
                "type": "event",
                "score": 92,
                "data": [
                    "id": 7002,
                    "sport": "basketball_ncaab",
                    "sport_name": "Men's College Basketball",
                    "home_team": "Oak State Bears",
                    "away_team": "Pine Tech",
                    "commence_time": "2026-10-10T21:00:00Z",
                    "status": "scheduled",
                ],
            ]),
            try futuresItem(id: 8001, category: "Economics", question: "Will inflation fall below 2%?"),
            try futuresItem(id: 8002, category: "Politics", question: "Which party wins the senate majority?"),
        ]

        let lock = NSLock()
        var feedReads = 0
        var totalSearchCalls = 0
        var activeSearchCalls = 0
        var peakConcurrentSearches = 0

        let coordVM = FirstRunChecklistCoordinatorVM364A(
            defaults: defaults,
            discoverLoader: {
                lock.withLock { feedReads += 1 }
                return sampleFeedItems
            }
        )

        func trackSearchCall<T>(_ work: () throws -> T) async throws -> T {
            lock.withLock {
                totalSearchCalls += 1
                activeSearchCalls += 1
                if activeSearchCalls > peakConcurrentSearches {
                    peakConcurrentSearches = activeSearchCalls
                }
            }
            try await Task.sleep(nanoseconds: 25_000_000)
            defer { lock.withLock { activeSearchCalls -= 1 } }
            return try work()
        }

        let followVM = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            validateServedExamplesOnLoad: true,
            feedLoader: {
                lock.withLock { feedReads += 1 }
                return sampleFeedItems
            },
            searchLocationTeams: { _ in
                try await trackSearchCall { sampleTeams }
            },
            searchTeamsByName: { _ in
                try await trackSearchCall { sampleTeams }
            },
            searchGlobal: { _ in
                try await trackSearchCall { emptySearch }
            }
        )

        await coordVM.loadIfNeeded()
        await followVM.loadLivePairsIfNeeded(prefetchedItems: coordVM.loadedFeedItems)

        // Pin exact first-run startup request budget:
        // - 1 /api/feed call shared across checklist + pairs/examples (down from 4–5)
        // - example validation capped at <= 2 concurrent requests and <= 8 search calls total
        XCTAssertEqual(feedReads, 1)
        XCTAssertLessThanOrEqual(peakConcurrentSearches, 2)
        XCTAssertLessThanOrEqual(totalSearchCalls, 8)
    }

    // MARK: - 3. Device registers once per launch and respects failure cooldown

    func testNotificationManagerDeduplicatesRepeatedAndConcurrentTokenRegistrations() async throws {
        let lock = NSLock()
        var payloads: [(token: String, userId: Int?, kind: String)] = []

        let manager = NotificationManager(
            registerHandler: { token, _, userId, kind in
                try? await Task.sleep(nanoseconds: 30_000_000)
                lock.withLock {
                    payloads.append((token, userId, kind))
                }
                return NotificationRegisterResponse(status: "ok")
            },
            unregisterHandler: { _, _, _, _ in
                NotificationRegisterResponse(status: "ok")
            }
        )

        let rawToken = Data([0x11, 0x22, 0x33, 0x44])
        // Simulate repeated APNS token callbacks with identical token on the same launch.
        manager.didRegisterForRemoteNotifications(deviceToken: rawToken)
        manager.didRegisterForRemoteNotifications(deviceToken: rawToken)
        manager.didRegisterForRemoteNotifications(deviceToken: rawToken)

        try await Task.sleep(nanoseconds: 120_000_000)
        XCTAssertEqual(lock.withLock { payloads.count }, 1)

        // A genuinely new user identity registers once more for that user.
        manager.setUser(id: 99)
        manager.setUser(id: 99)
        try await Task.sleep(nanoseconds: 120_000_000)
        XCTAssertEqual(lock.withLock { payloads.count }, 2)
        XCTAssertEqual(lock.withLock { payloads.last?.userId }, 99)
    }

    func testLiveActivityCoordinatorRespectsFailureCooldownOnForegroundWake() async {
        let clockLock = NSLock()
        var now = Date(timeIntervalSince1970: 1_760_000_000)
        let store = MemoryDeviceIdentityStore()
        let transport = MockDeviceTransport()
        transport.failNextPut = true

        let coordinator = LiveActivityPushStartCoordinator254A(
            identityStore: store,
            transport: transport,
            apnsEnv: "sandbox",
            osMajor: 18,
            appVersion: "1.0.10",
            failureCooldown: 60,
            now: { clockLock.withLock { now } }
        )

        await coordinator.updatePins(eventIDs: [10], marketIDs: [])
        await coordinator.receiveStartToken(Data([0xAA, 0xBB]))
        XCTAssertEqual(transport.putCount, 0)

        // Repeated foreground wakes inside the 60s failure cooldown do not hammer PUT /api/devices.
        await coordinator.foregroundActivated()
        await coordinator.foregroundActivated()
        XCTAssertEqual(transport.putCount, 0)

        // Once 60s elapse, foreground wake syncs once and deduplicates subsequent wakes.
        clockLock.withLock { now = now.addingTimeInterval(61) }
        await coordinator.foregroundActivated()
        await coordinator.foregroundActivated()
        XCTAssertEqual(transport.putCount, 1)
    }

    // MARK: - 4. Discover feed honors Retry-After instead of hammering 6x in 6s

    func testDiscoverLoadHonorsServerRetryAfterExceedingBudgetWithoutHammering() async throws {
        let emptyFeed = try decodeJSON(
            FeedResponse.self,
            object: ["items": [], "total": 0, "limit": 20, "offset": 0, "has_more": false]
        )
        let client = CountingDiscoverClient(
            feed: emptyFeed,
            errorOnFetch: APIError.httpError(statusCode: 429, body: #"{"retry_after":12}"#)
        )
        let vm = DiscoverViewModel(
            client: client,
            lastGood: EmptyLastGood(),
            telemetry: nil,
            retryBudget: 6,
            seededRetryBudget: 6,
            retryBackoff: 0.05,
            autoRecoveryDelays: [],
            monitorNetworkPath: false
        )

        let outcome = await vm.load(mayReorder: false)
        XCTAssertEqual(outcome, .failed)
        XCTAssertEqual(
            client.feedCalls,
            1,
            "A 429 carrying retry_after=12 inside a 6s budget must stop cleanly after 1 attempt instead of looping"
        )
    }
}
