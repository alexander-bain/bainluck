import Foundation
import XCTest
@testable import Bain_Luck

/// Call 314 — Reproduction and Part 1 deck-freshness guards for settled market 59249431
/// persisting at launch or on foreground return.
@MainActor
final class Call314SettledMarketTests: XCTestCase {

    private final class AsyncGate314: @unchecked Sendable {
        private let lock = NSLock()
        private var released = false
        private var waiters: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            let alreadyReleased = lock.withLock { released }
            if alreadyReleased { return }
            await withCheckedContinuation { cont in
                let shouldResumeNow = lock.withLock { () -> Bool in
                    if released { return true }
                    waiters.append(cont)
                    return false
                }
                if shouldResumeNow {
                    cont.resume()
                }
            }
        }

        func release() {
            let toResume = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
                released = true
                let list = waiters
                waiters.removeAll()
                return list
            }
            for cont in toResume {
                cont.resume()
            }
        }
    }

    private nonisolated final class ScriptedClient314: DiscoverFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var responses: [FeedResponse]
        private(set) var fetchCount = 0
        private let beforeReturn: (@Sendable () async -> Void)?

        init(_ responses: [FeedResponse], beforeReturn: (@Sendable () async -> Void)? = nil) {
            self.responses = responses
            self.beforeReturn = beforeReturn
        }

        nonisolated func fetchDiscoverFeed(
            limit: Int, offset: Int, eventPct: Double?, cacheTTL: TimeInterval?
        ) async throws -> FeedResponse {
            if let beforeReturn {
                await beforeReturn()
            }
            return lock.withLock {
                fetchCount += 1
                if responses.count > 1 {
                    return responses.removeFirst()
                }
                return responses[0]
            }
        }
    }

    private nonisolated final class PriceStub314: DiscoverPriceCardsProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var handler: @Sendable ([Int], [Int]) -> DiscoverPriceCards
        private(set) var calls: [(eventIds: [Int], marketIds: [Int])] = []

        init(_ handler: @escaping @Sendable ([Int], [Int]) -> DiscoverPriceCards) {
            self.handler = handler
        }

        nonisolated func fetchDiscoverPriceCards(eventIds: [Int], marketIds: [Int]) async throws -> DiscoverPriceCards {
            lock.withLock { calls.append((eventIds, marketIds)) }
            return handler(eventIds, marketIds)
        }
    }

    private nonisolated final class DiskLastGoodReader314: DiscoverLastGoodReading, @unchecked Sendable {
        let cache: DiscoverFeedCache
        let identity: String

        init(cache: DiscoverFeedCache, identity: String) {
            self.cache = cache
            self.identity = identity
        }

        func loadLastGoodFeed() async -> CachedDiscoverFeed? {
            cache.load(identity: identity)
        }
    }

    nonisolated private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func rawMarket59249431OpenJSON() -> String {
        """
        {
          "type": "futures",
          "score": 98,
          "data": {
            "id": 59249431,
            "name": "Who will win the Metro Cup Championship?",
            "llm_sport_category": "basketball",
            "source": "kalshi",
            "group_id": "kalshi:metro-cup-winner",
            "group_type": "winner",
            "canonical_market_key": "metro_cup_winner",
            "status": "open",
            "resolution_date": "2027-01-12T00:00:00Z",
            "top_outcomes": [
              {"id": 5924943101, "name": "Harbor Comets", "probability": 0.60, "rank": 1}
            ],
            "outcome_count": 2
          }
        }
        """
    }

    private func rawOpenFuturesJSON(id: Int, name: String, prob: Double) -> String {
        """
        {
          "type": "futures",
          "score": 90,
          "data": {
            "id": \(id),
            "name": "\(name)",
            "llm_sport_category": "economics",
            "source": "kalshi",
            "group_id": "kalshi:g-\(id)",
            "group_type": "winner",
            "canonical_market_key": "key_\(id)",
            "status": "open",
            "resolution_date": "2027-06-01T00:00:00Z",
            "top_outcomes": [
              {"id": \(id * 10 + 1), "name": "Yes", "probability": \(prob), "rank": 1}
            ],
            "outcome_count": 2
          }
        }
        """
    }

    private func makeFeedData(itemsJSON: [String], edition: String) -> Data {
        let json = """
        {"items":[\(itemsJSON.joined(separator: ","))],"total":\(itemsJSON.count),"limit":200,"offset":0,"has_more":false,"edition":"\(edition)"}
        """
        return Data(json.utf8)
    }

    private func decodeFeed(_ data: Data) throws -> FeedResponse {
        try Self.decoder().decode(FeedResponse.self, from: data)
    }

    func testTwoHourOldSavedDeckHolding59249431IsNotPaintedAtLaunchCall314() async throws {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("Call314Repro-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let twoHoursAgo = now.addingTimeInterval(-2 * 3600)
        let cache = DiscoverFeedCache(directory: dir)
        let savedDeck = makeFeedData(
            itemsJSON: [rawMarket59249431OpenJSON(), rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42)],
            edition: "ed-old"
        )
        cache.store(rawBody: savedDeck, identity: "anon:repro", storedAt: twoHoursAgo)

        let freshFeed = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        ))

        let gate = AsyncGate314()
        let client = ScriptedClient314([freshFeed]) {
            await gate.wait()
        }
        let vm = DiscoverViewModel(
            client: client,
            now: { now },
            lastGood: DiskLastGoodReader314(cache: cache, identity: "anon:repro"),
            telemetry: nil
        )
        vm.openingEditionEnabled = false

        let loadTask = Task {
            await DiscoverView.loadForInitialAppearance(vm)
        }
        try await Task.sleep(for: .milliseconds(120))

        XCTAssertTrue(vm.items.isEmpty, "2h-old deck with 59249431 must not paint while loading")
        XCTAssertTrue(vm.loading)

        gate.release()
        _ = await loadTask.value

        let renderedIds = DiscoverView.eligibleItems(vm.items, now: now).compactMap(\.futures?.id)
        XCTAssertEqual(renderedIds, [7002, 7001], "Fresh server deck must replace 2h-old deck with 59249431 absent")
        XCTAssertFalse(vm.loading)
    }

    func testSavedDeck31MinutesOldIsNotPaintedWhile29MinutesOldStillPaintsCall314() async throws {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("Call314Part1Age-\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let freshFeed = try decodeFeed(makeFeedData(
            itemsJSON: [rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55)],
            edition: "ed-fresh"
        ))

        // 1. 31 minutes old: NOT painted at launch; loading state remains until /api/feed answers.
        let cache31 = DiscoverFeedCache(directory: dir.appendingPathComponent("31m", isDirectory: true))
        cache31.store(
            rawBody: makeFeedData(itemsJSON: [rawMarket59249431OpenJSON()], edition: "ed-31m"),
            identity: "anon:s1",
            storedAt: now.addingTimeInterval(-31 * 60)
        )
        let gate31 = AsyncGate314()
        let vm31 = DiscoverViewModel(
            client: ScriptedClient314([freshFeed]) { await gate31.wait() },
            now: { now },
            lastGood: DiskLastGoodReader314(cache: cache31, identity: "anon:s1"),
            telemetry: nil
        )
        vm31.openingEditionEnabled = false

        let task31 = Task { await DiscoverView.loadForInitialAppearance(vm31) }
        try await Task.sleep(for: .milliseconds(120))
        XCTAssertTrue(vm31.items.isEmpty, "Saved deck 31 minutes old must not be painted")
        XCTAssertTrue(vm31.loading, "Screen must stay in loading state until fresh feed answers")
        gate31.release()
        _ = await task31.value
        XCTAssertEqual(vm31.items.compactMap(\.futures?.id), [7002])

        // 2. 29 minutes old (< 30 minutes): still seeds immediately under #1465 / #11984.
        let cache29 = DiscoverFeedCache(directory: dir.appendingPathComponent("29m", isDirectory: true))
        cache29.store(
            rawBody: makeFeedData(itemsJSON: [rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42)], edition: "ed-29m"),
            identity: "anon:s1",
            storedAt: now.addingTimeInterval(-29 * 60)
        )
        let gate29 = AsyncGate314()
        let vm29 = DiscoverViewModel(
            client: ScriptedClient314([freshFeed]) { await gate29.wait() },
            now: { now },
            lastGood: DiskLastGoodReader314(cache: cache29, identity: "anon:s1"),
            telemetry: nil
        )
        vm29.openingEditionEnabled = false

        let task29 = Task { await DiscoverView.loadForInitialAppearance(vm29) }
        try await Task.sleep(for: .milliseconds(120))
        XCTAssertEqual(vm29.items.compactMap(\.futures?.id), [7001], "Saved deck under 30 minutes old still paints immediately")
        XCTAssertFalse(vm29.loading)
        gate29.release()
        _ = await task29.value
    }

    func testForegroundReturnAfter31MinutesReplacesDeckAnd5MinutesHoldsItCall314() async throws {
        let clockLock = NSLock()
        let startNow = ISO8601DateFormatter().date(from: "2026-12-13T18:00:00Z")!
        var currentNow = startNow

        let feed1 = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 59249431, name: "Who will win the Metro Cup Championship?", prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-1"
        ))
        let feed3Return31m = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.45),
            ],
            edition: "ed-3"
        ))

        let gate31 = AsyncGate314()
        let client = ScriptedClient314([feed1, feed3Return31m]) {
            if clockLock.withLock({ currentNow }) > startNow.addingTimeInterval(20 * 60) {
                await gate31.wait()
            }
        }
        let vm = DiscoverViewModel(
            client: client,
            now: { clockLock.withLock { currentNow } },
            lastGood: nil,
            telemetry: nil
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        XCTAssertEqual(vm.items.compactMap(\.futures?.id), [59249431, 7001])

        // 1. Return after 5 minutes (< 30 minutes): #11984 holds painted deck and order without refetching.
        vm.didEnterBackground()
        clockLock.withLock { currentNow = currentNow.addingTimeInterval(5 * 60) }
        let reloadedAt5 = await vm.didBecomeActive()
        XCTAssertFalse(reloadedAt5)
        XCTAssertEqual(client.fetchCount, 1, "5-minute return must hold the deck under #11984")
        XCTAssertEqual(vm.items.compactMap(\.futures?.id), [59249431, 7001])

        // 2. Return after 31 minutes (> 30 minutes): clears old deck to loading, then fresh feed cards & order replace deck.
        vm.didEnterBackground()
        clockLock.withLock { currentNow = currentNow.addingTimeInterval(31 * 60) }
        let returnTask = Task { await vm.didBecomeActive() }
        try await Task.sleep(for: .milliseconds(80))
        XCTAssertTrue(vm.items.isEmpty, "Old deck must not linger during >30m foreground reload")
        XCTAssertTrue(vm.loading)
        gate31.release()
        let reloadedAt31 = await returnTask.value
        XCTAssertTrue(reloadedAt31)
        XCTAssertEqual(
            vm.items.compactMap(\.futures?.id),
            [7002, 7001],
            "31-minute return must replace deck with fresh feed cards and order"
        )
        XCTAssertFalse(vm.loading)
    }

    func testLeavingDuringSlowForegroundReloadStillRecordsNextThreeHourDepartureCall314() async throws {
        let clockLock = NSLock()
        let startNow = ISO8601DateFormatter().date(from: "2026-12-13T18:00:00Z")!
        var currentNow = startNow

        let feed1 = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 59249431, name: "Who will win the Metro Cup Championship?", prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-1"
        ))
        let feed2Slow = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.45),
            ],
            edition: "ed-2"
        ))
        let feed3AfterThreeHours = try decodeFeed(makeFeedData(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7003, name: "Valley Cup Finals?", prob: 0.51),
            ],
            edition: "ed-3"
        ))

        let gate2 = AsyncGate314()
        let gateLock = NSLock()
        var gateArmed = false
        let client = ScriptedClient314([feed1, feed2Slow, feed3AfterThreeHours]) {
            let shouldWait = gateLock.withLock { gateArmed }
            if shouldWait {
                gateLock.withLock { gateArmed = false }
                await gate2.wait()
            }
        }
        let vm = DiscoverViewModel(
            client: client,
            now: { clockLock.withLock { currentNow } },
            lastGood: nil,
            telemetry: nil
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        XCTAssertEqual(vm.items.compactMap(\.futures?.id), [59249431, 7001])

        // Background -> +31m -> return while slow feed awaits -> leave again before reload finishes.
        vm.didEnterBackground()
        clockLock.withLock { currentNow = currentNow.addingTimeInterval(31 * 60) }
        gateLock.withLock { gateArmed = true }
        let slowReturn = Task { await vm.didBecomeActive() }
        try await Task.sleep(for: .milliseconds(80))

        // Quick look and away again while slow reload is still awaiting: must record new departure time.
        vm.didEnterBackground()
        gate2.release()
        _ = await slowReturn.value
        XCTAssertEqual(vm.items.compactMap(\.futures?.id), [7002, 7001])

        // Three hours later -> returning must see >30m away and replace the 3h-old deck.
        clockLock.withLock { currentNow = currentNow.addingTimeInterval(3 * 3600) }
        let reloadedAtThreeHours = await vm.didBecomeActive()
        XCTAssertTrue(reloadedAtThreeHours, "Departure recorded during slow reload must survive until next activation")
        XCTAssertEqual(vm.items.compactMap(\.futures?.id), [7003])
    }

    func testLeavingActiveForInactiveOrBackgroundTriggersFreshnessClockAcrossPlatformsCall314() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let viewPath = root.appendingPathComponent("Bain Luck/Views/DiscoverView.swift")
        let source = try String(contentsOf: viewPath, encoding: .utf8)
        XCTAssertTrue(
            source.contains("case .background, .inactive:\n                vm.didEnterBackground()"),
            "DiscoverView must record departure when leaving .active (.background or .inactive) so macOS behind-window periods count toward the 30-minute limit"
        )
    }
}
