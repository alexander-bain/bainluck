import Foundation
import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

/// Call 314 Part 2 — When a feed answer arrives without a painted market card,
/// it keeps its #11984 seat, immediately queries `/api/feed/price-cards` without
/// waiting for the polling timer, shows the settled result in settled language,
/// and withholds the number on any other answer or no answer (never continuing
/// to show a chance).
@MainActor
final class Call314AbsentCardTests: XCTestCase {

    private final class AsyncGate314Part2: @unchecked Sendable {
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

    private nonisolated final class ScriptedFeedClient: DiscoverFeedProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var responses: [FeedResponse]

        init(_ responses: [FeedResponse]) {
            self.responses = responses
        }

        nonisolated func fetchDiscoverFeed(
            limit: Int,
            offset: Int,
            eventPct: Double?,
            cacheTTL: TimeInterval?
        ) async throws -> FeedResponse {
            lock.withLock {
                if responses.count > 1 {
                    return responses.removeFirst()
                }
                return responses[0]
            }
        }
    }

    private nonisolated final class ScriptedPriceClient: DiscoverPriceCardsProviding, @unchecked Sendable {
        private let lock = NSLock()
        private var handlers: [@Sendable ([Int], [Int]) async throws -> DiscoverPriceCards]
        private(set) var calls: [(eventIds: [Int], marketIds: [Int])] = []

        init(_ handlers: [@Sendable ([Int], [Int]) async throws -> DiscoverPriceCards]) {
            self.handlers = handlers
        }

        convenience init(_ handler: @escaping @Sendable ([Int], [Int]) async throws -> DiscoverPriceCards) {
            self.init([handler])
        }

        nonisolated func fetchDiscoverPriceCards(eventIds: [Int], marketIds: [Int]) async throws -> DiscoverPriceCards {
            let handler: @Sendable ([Int], [Int]) async throws -> DiscoverPriceCards = lock.withLock {
                calls.append((eventIds, marketIds))
                if handlers.count > 1 {
                    return handlers.removeFirst()
                }
                return handlers[0]
            }
            return try await handler(eventIds, marketIds)
        }
    }

    private nonisolated final class MemoryLastGoodReader: DiscoverLastGoodReading, @unchecked Sendable {
        let payload: CachedDiscoverFeed
        init(_ response: FeedResponse, storedAt: Date, identity: String = "anon:call314p2") {
            self.payload = CachedDiscoverFeed(
                response: response,
                storedAt: storedAt,
                ttlSeconds: 30,
                identity: identity
            )
        }

        func loadLastGoodFeed() async -> CachedDiscoverFeed? { payload }
    }

    nonisolated private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func rawOpenAbsentMarketJSON(prob: Double = 0.60) -> String {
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
              {"id": 5924943101, "name": "Harbor Comets", "probability": \(prob), "rank": 1},
              {"id": 5924943102, "name": "Bay Meteors", "probability": 0.40, "rank": 2}
            ],
            "outcome_count": 2
          }
        }
        """
    }

    private func rawSettledMarketJSON(winner: String = "Harbor Comets") -> String {
        """
        {
          "type": "futures",
          "score": 0,
          "data": {
            "id": 59249431,
            "name": "Who will win the Metro Cup Championship?",
            "llm_sport_category": "basketball",
            "source": "kalshi",
            "group_id": "kalshi:metro-cup-winner",
            "group_type": "winner",
            "canonical_market_key": "metro_cup_winner",
            "status": "resolved",
            "resolution_date": "2027-01-12T00:00:00Z",
            "resolved": true,
            "winner": "\(winner)",
            "top_outcomes": [],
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

    private func makeFeedResponse(itemsJSON: [String], edition: String) throws -> FeedResponse {
        let json = """
        {"items":[\(itemsJSON.joined(separator: ","))],"total":\(itemsJSON.count),"limit":200,"offset":0,"has_more":false,"edition":"\(edition)"}
        """
        return try Self.decoder().decode(FeedResponse.self, from: Data(json.utf8))
    }

    private func decodeItem(_ json: String) throws -> FeedItem {
        try Self.decoder().decode(FeedItem.self, from: Data(json.utf8))
    }

    // MARK: - Case 1: Settled answer from price-cards

    func testAbsentPaintedCardAsksPriceCardsImmediatelyAndShowsSettledResultInSeatCall314() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [
                rawOpenAbsentMarketJSON(prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        )
        let settledItem = try decodeItem(rawSettledMarketJSON())

        let priceGate = AsyncGate314Part2()
        let reachedPriceCards = expectation(description: "price-cards called immediately after feed answer")
        let priceClient = ScriptedPriceClient { _, _ in
            reachedPriceCards.fulfill()
            await priceGate.wait()
            return DiscoverPriceCards(
                items: [settledItem],
                dispositions: ["futures-59249431": "updated"],
                builtAt: 1_800_000_000
            )
        }

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-120)),
            telemetry: nil,
            priceTickInterval: 3600
        )
        vm.openingEditionEnabled = false

        let loadReturnedBeforePriceCards = expectation(description: "load() returns without waiting for price-cards")
        let loadTask = Task {
            let outcome = await DiscoverView.loadForInitialAppearance(vm)
            loadReturnedBeforePriceCards.fulfill()
            return outcome
        }
        await fulfillment(of: [reachedPriceCards, loadReturnedBeforePriceCards], timeout: 2.0)

        XCTAssertEqual(
            priceClient.calls.first?.marketIds,
            [59249431],
            "Absent painted card must trigger immediate price-cards check without waiting for timer"
        )
        XCTAssertEqual(
            vm.items.first?.futures?.id,
            59249431,
            "#11984 seat must stay at index 0 while price-cards answers"
        )
        let inFlightProbs = vm.items.first?.futures?.topOutcomes?.compactMap(\.probability) ?? []
        XCTAssertEqual(
            inFlightProbs.first ?? -1,
            0.60,
            accuracy: 0.001,
            "While ask is in flight, card must stay as painted instead of blanking twice"
        )

        priceGate.release()
        _ = await loadTask.value
        for _ in 0..<20 where vm.items.first?.futures?.resolved != true {
            try await Task.sleep(for: .milliseconds(25))
        }

        XCTAssertEqual(vm.items.map(\.futures?.id), [59249431, 7001, 7002], "#11984 seat preserved after settlement")
        XCTAssertEqual(
            DiscoverView.eligibleItems(vm.items, now: now, retainingIds: vm.absentSeatedItemIds).compactMap(\.futures?.id),
            [59249431, 7001, 7002],
            "DiscoverView retains the settled absent card in its #11984 seat"
        )
        let resolvedFutures = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertEqual(resolvedFutures.resolved, true)
        XCTAssertEqual(resolvedFutures.winner, "Harbor Comets")
        XCTAssertTrue((resolvedFutures.topOutcomes ?? []).compactMap(\.probability).isEmpty)

        #if DEBUG && canImport(UIKit)
        let ocr = try await renderAndRecognizeCardText(resolvedFutures)
        XCTAssertTrue(ocr.contains("harbor comets"), "Settled card should show winner, got: \(ocr)")
        XCTAssertTrue(ocr.contains("won") || ocr.contains("settled"), "Settled card should use settled language, got: \(ocr)")
        XCTAssertFalse(ocr.contains("chance"), "Settled card must never say chance, got: \(ocr)")
        XCTAssertFalse(ocr.contains("60%"), "Settled card must not show stale 60%, got: \(ocr)")
        #endif
    }

    // MARK: - Case 2: Refused / non-settled answer from price-cards

    func testAbsentPaintedCardWithRefusedOrOpenPriceCardsAnswerWithholdsNumberInSeatCall314() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [
                rawOpenAbsentMarketJSON(prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        )
        let staleOpenEcho = try decodeItem(rawOpenAbsentMarketJSON(prob: 0.60))

        let priceClient = ScriptedPriceClient([
            { _, _ in
                DiscoverPriceCards(
                    items: [],
                    dispositions: ["futures-59249431": "refused"],
                    builtAt: 1_800_000_000
                )
            },
            { _, _ in
                DiscoverPriceCards(
                    items: [staleOpenEcho],
                    dispositions: ["futures-59249431": "updated"],
                    builtAt: 1_800_000_010
                )
            },
        ])

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-120)),
            telemetry: nil,
            priceTickInterval: 3600
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<20 where vm.items.first?.futures?.isProbabilityWithheld != true {
            try await Task.sleep(for: .milliseconds(25))
        }

        XCTAssertEqual(
            priceClient.calls.map(\.marketIds),
            [[59249431]],
            "Absent painted card must trigger immediate price-cards check without waiting for timer"
        )
        XCTAssertEqual(vm.items.map(\.futures?.id), [59249431, 7001, 7002], "#11984 seat preserved on refused answer")
        let withheld = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertTrue(
            (withheld.topOutcomes ?? []).compactMap(\.probability).isEmpty,
            "Refused absent card must show no probabilities"
        )
        XCTAssertEqual(
            withheld.withdrawnProbabilityNotice,
            EventAtlasStates11666.noRecentPrice,
            "Withheld absent card must explain plainly why no number is shown"
        )

        // Subsequent periodic tick returning an open probability must NOT put 60% back on the card.
        vm.updateVisiblePriceCards(owner: "item-0", cards: [vm.items[0]])
        await vm.refreshPricesInPlace()
        let afterTick = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertTrue(
            (afterTick.topOutcomes ?? []).compactMap(\.probability).isEmpty,
            "Periodic poll must never restore a chance onto an absent withheld card"
        )

        #if DEBUG && canImport(UIKit)
        let ocr = try await renderAndRecognizeCardText(withheld)
        XCTAssertTrue(ocr.contains("no recent probability"), "Withheld card must say No recent probability, got: \(ocr)")
        XCTAssertFalse(ocr.contains("%"), "Withheld card must show no percentage, got: \(ocr)")
        XCTAssertFalse(ocr.contains("chance"), "Withheld card must never show chance, got: \(ocr)")
        #endif
    }

    // MARK: - Case 3: No answer from price-cards (error / timeout)

    func testAbsentPaintedCardWithNoPriceCardsAnswerWithholdsNumberInSeatCall314() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [
                rawOpenAbsentMarketJSON(prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        )

        let priceClient = ScriptedPriceClient { _, _ in
            throw URLError(.timedOut)
        }

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-120)),
            telemetry: nil,
            priceTickInterval: 3600
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<20 where vm.items.first?.futures?.isProbabilityWithheld != true {
            try await Task.sleep(for: .milliseconds(25))
        }

        XCTAssertEqual(
            priceClient.calls.map(\.marketIds),
            [[59249431]],
            "Absent painted card must trigger immediate price-cards check without waiting for timer"
        )
        XCTAssertEqual(vm.items.map(\.futures?.id), [59249431, 7001, 7002], "#11984 seat preserved on no answer")
        let noAnswer = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertTrue((noAnswer.topOutcomes ?? []).compactMap(\.probability).isEmpty)
        XCTAssertEqual(noAnswer.withdrawnProbabilityNotice, EventAtlasStates11666.noRecentPrice)

        #if DEBUG && canImport(UIKit)
        let ocr = try await renderAndRecognizeCardText(noAnswer)
        XCTAssertTrue(ocr.contains("no recent probability"), "No-answer card must say No recent probability, got: \(ocr)")
        XCTAssertFalse(ocr.contains("%"), "No-answer card must show no percentage, got: \(ocr)")
        XCTAssertFalse(ocr.contains("chance"), "No-answer card must never show chance, got: \(ocr)")
        #endif
    }

    // MARK: - Case 4: Call 320 Amendments

    func testAbsentOpenMarketUpdatedAnswerKeepsCardPricedWithFreshNumberCall320() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [
                rawOpenAbsentMarketJSON(prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        )
        let freshOpenItem = try decodeItem(rawOpenAbsentMarketJSON(prob: 0.74))
        let priceClient = ScriptedPriceClient { _, _ in
            DiscoverPriceCards(
                items: [freshOpenItem],
                dispositions: ["futures-59249431": "updated"],
                builtAt: 1_800_000_020
            )
        }

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-120)),
            telemetry: nil
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<20 where abs((vm.items.first?.futures?.topOutcomes?.first?.probability ?? 0) - 0.74) > 0.001 {
            try await Task.sleep(for: .milliseconds(25))
        }

        XCTAssertEqual(vm.items.map(\.futures?.id), [59249431, 7001, 7002])
        let updated = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertFalse(updated.isProbabilityWithheld, "Open updated answer must never withhold the card")
        XCTAssertEqual(updated.topOutcomes?.first?.probability ?? 0, 0.74, accuracy: 0.001)
    }

    func testThreePageDeckReconciledAgainstPageZeroWithholdsNothingAndAsksScreenPlus50Call320() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let paintedJSON: [String] = (0..<65).map { idx in
            rawOpenFuturesJSON(id: 8100 + idx, name: "Harbor Series \(idx)?", prob: 0.50)
        }
        let cachedDeck = try makeFeedResponse(itemsJSON: paintedJSON, edition: "ed-3pages")
        let pageZeroJSON: [String] = (0..<5).map { idx in
            rawOpenFuturesJSON(id: 8200 + idx, name: "Fresh Topic \(idx)?", prob: 0.52)
        }
        let freshFeed = try makeFeedResponse(itemsJSON: pageZeroJSON, edition: "ed-page0")

        let preUpdatedByID: [Int: FeedItem] = Dictionary(
            uniqueKeysWithValues: try (0..<65).map { idx in
                let mid = 8100 + idx
                return (mid, try decodeItem(rawOpenFuturesJSON(id: mid, name: "Harbor Series \(idx)?", prob: 0.64)))
            }
        )
        let priceClient = ScriptedPriceClient { _, marketIds in
            let updatedItems = marketIds.compactMap { preUpdatedByID[$0] }
            let dispositions = Dictionary(uniqueKeysWithValues: marketIds.map { ("futures-\($0)", "updated") })
            return DiscoverPriceCards(items: updatedItems, dispositions: dispositions, builtAt: 1_800_000_050)
        }

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-60)),
            telemetry: nil
        )
        vm.openingEditionEnabled = false
        let seedItem0 = try decodeItem(paintedJSON[0])
        vm.setPriceCardsVisible(owner: "cell-0", cards: [seedItem0], visible: true)

        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<25 where priceClient.calls.isEmpty {
            try await Task.sleep(for: .milliseconds(25))
        }
        try await Task.sleep(for: .milliseconds(80))

        let immediateAsked = Set(priceClient.calls.flatMap(\.marketIds))
        XCTAssertTrue(immediateAsked.contains(8100))
        XCTAssertTrue(immediateAsked.contains(8150))
        XCTAssertFalse(immediateAsked.contains(8164), "Cards past on-screen + 50 must wait until scrolled into view")

        let withheldAny = vm.items.compactMap(\.futures).filter(\.isProbabilityWithheld)
        XCTAssertTrue(withheldAny.isEmpty, "Three-page deck reconciled against page 0 must withhold nothing that updates")
        let tailCardBeforeScroll = try XCTUnwrap(vm.items.first { $0.futures?.id == 8164 })
        XCTAssertEqual(tailCardBeforeScroll.futures?.topOutcomes?.first?.probability ?? 0, 0.50, accuracy: 0.001)

        vm.setPriceCardsVisible(owner: "cell-64", cards: [tailCardBeforeScroll], visible: true)
        for _ in 0..<25 where (vm.items.first { $0.futures?.id == 8164 }?.futures?.topOutcomes?.first?.probability ?? 0) < 0.60 {
            try await Task.sleep(for: .milliseconds(25))
        }
        let tailCardAfterScroll = try XCTUnwrap(vm.items.first { $0.futures?.id == 8164 }?.futures)
        XCTAssertEqual(tailCardAfterScroll.topOutcomes?.first?.probability ?? 0, 0.64, accuracy: 0.001)
    }

    func testTimedOutAbsentAskWithholdsThenRetriesOnPriceTickAndSettlesCall320() async throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [
                rawOpenAbsentMarketJSON(prob: 0.60),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42),
            ],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [
                rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55),
                rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43),
            ],
            edition: "ed-fresh"
        )
        let settledItem = try decodeItem(rawSettledMarketJSON())

        let priceClient = ScriptedPriceClient([
            { _, _ in
                try await Task.sleep(for: .milliseconds(250))
                return DiscoverPriceCards(items: [], dispositions: [:], builtAt: 1_800_000_000)
            },
            { _, _ in
                DiscoverPriceCards(
                    items: [settledItem],
                    dispositions: ["futures-59249431": "updated"],
                    builtAt: 1_800_000_060
                )
            },
        ])

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-120)),
            telemetry: nil,
            priceTickInterval: 0.08,
            absentPriceTimeout: 0.05
        )
        vm.openingEditionEnabled = false

        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<25 where vm.items.first?.futures?.isProbabilityWithheld != true {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertEqual(vm.items.first?.futures?.isProbabilityWithheld, true, "Timed-out ask must withhold after deadline")

        vm.setPriceDeliveryActive(true)
        for _ in 0..<30 where vm.items.first?.futures?.resolved != true {
            try await Task.sleep(for: .milliseconds(30))
        }
        vm.setPriceDeliveryActive(false)
        let settled = try XCTUnwrap(vm.items.first?.futures)
        XCTAssertEqual(settled.resolved, true)
        XCTAssertEqual(settled.winner, "Harbor Comets")
        XCTAssertGreaterThanOrEqual(priceClient.calls.count, 2, "Timed-out ask must retry on price tick")
    }

    func testServerCoverageWithheldCardRemainsInPriceTickAskAndRecoversWhenUpdatedCall320() async throws {
        let serverWithheldJSON = """
        {
          "type": "futures",
          "score": 90,
          "data": {
            "id": 7099,
            "name": "North Bay Cup Winner?",
            "llm_sport_category": "economics",
            "source": "kalshi",
            "group_id": "kalshi:g-7099",
            "group_type": "winner",
            "canonical_market_key": "key_7099",
            "status": "open",
            "field_price_coverage_incomplete": true,
            "resolution_date": "2027-06-01T00:00:00Z",
            "top_outcomes": [
              {"id": 70991, "name": "Yes", "probability": null, "rank": 1}
            ],
            "outcome_count": 3
          }
        }
        """
        let recoveredJSON = """
        {
          "type": "futures",
          "score": 90,
          "data": {
            "id": 7099,
            "name": "North Bay Cup Winner?",
            "llm_sport_category": "economics",
            "source": "kalshi",
            "group_id": "kalshi:g-7099",
            "group_type": "winner",
            "canonical_market_key": "key_7099",
            "status": "open",
            "field_price_coverage_incomplete": false,
            "resolution_date": "2027-06-01T00:00:00Z",
            "top_outcomes": [
              {"id": 70991, "name": "Yes", "probability": 0.72, "rank": 1, "price_observed_at": "2026-12-13T18:30:00Z"}
            ],
            "outcome_count": 3
          }
        }
        """
        let freshFeed = try makeFeedResponse(
            itemsJSON: [rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.42), serverWithheldJSON],
            edition: "ed-coverage"
        )
        let recovered7001 = try decodeItem(rawOpenFuturesJSON(id: 7001, name: "Harbor Rate Cut?", prob: 0.43))
        let recoveredItem = try decodeItem(recoveredJSON)

        final class SpyStreamHandleCall320: LiveStreamHandle {
            var isClosed = false
            var isConnecting = false
            func on(_ event: String, _ handler: @escaping @MainActor (String) -> Void) {}
            func close() { isClosed = true }
        }
        var subscribedMarketIDs = Set<Int>()

        let priceClient = ScriptedPriceClient([
            { _, _ in
                DiscoverPriceCards(
                    items: [recovered7001],
                    dispositions: ["futures-7001": "updated", "futures-7099": "withheld"],
                    builtAt: 1_800_000_100
                )
            },
            { _, _ in
                DiscoverPriceCards(
                    items: [recovered7001, recoveredItem],
                    dispositions: ["futures-7001": "updated", "futures-7099": "updated"],
                    builtAt: 1_800_000_105
                )
            },
        ])

        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            makePriceMarketHandle: { ids in
                subscribedMarketIDs.formUnion(ids)
                return SpyStreamHandleCall320()
            },
            lastGood: nil,
            telemetry: nil,
            priceTickInterval: 0.05,
            liveRefreshInterval: 0.05,
            marketStreamDebounce: 0
        )
        vm.openingEditionEnabled = false
        _ = await DiscoverView.loadForInitialAppearance(vm)

        let seeded7001 = try XCTUnwrap(vm.items.first { $0.futures?.id == 7001 })
        let seeded7099 = try XCTUnwrap(vm.items.first { $0.futures?.id == 7099 })
        XCTAssertEqual(seeded7099.futures?.isProbabilityWithheld, true)
        XCTAssertNil(seeded7099.futures?.probabilityWithheld)

        vm.setPriceCardsVisible(owner: "cell-0", cards: [seeded7001, seeded7099], visible: true)
        vm.setPriceDeliveryActive(true)
        for _ in 0..<20 where subscribedMarketIDs.isEmpty {
            try await Task.sleep(for: .milliseconds(20))
        }
        XCTAssertTrue(
            subscribedMarketIDs.contains(7099),
            "Server field_price_coverage_incomplete card must stay in open-market polling/stream filter, subscribed: \(subscribedMarketIDs)"
        )
        for _ in 0..<140 where abs((vm.items.first { $0.futures?.id == 7099 }?.futures?.topOutcomes?.first?.probability ?? 0) - 0.72) > 0.001 {
            try await Task.sleep(for: .milliseconds(25))
        }
        vm.setPriceDeliveryActive(false)

        XCTAssertTrue(
            priceClient.calls.contains(where: { $0.marketIds.contains(7099) }),
            "Server field_price_coverage_incomplete card must stay in tick's price-cards ask"
        )
        let recovered = try XCTUnwrap(vm.items.first { $0.futures?.id == 7099 }?.futures)
        XCTAssertFalse(recovered.isProbabilityWithheld)
        XCTAssertEqual(recovered.topOutcomes?.first?.probability ?? 0, 0.72, accuracy: 0.001)
    }

    #if DEBUG && canImport(UIKit)
    func testRenderSettledAndWithheldCardsAt390WideCall314() async throws {
        let env = ProcessInfo.processInfo.environment
        let renderDir = (env["CALL314_RENDER_DIR"] ?? env["TEST_RUNNER_CALL314_RENDER_DIR"])
            .flatMap { $0.isEmpty ? nil : $0 } ?? "/tmp/renders-call314"
        try FileManager.default.createDirectory(atPath: renderDir, withIntermediateDirectories: true)

        let settled = try decodeItem(rawSettledMarketJSON()).futures!
        let openItem = try decodeItem(rawOpenAbsentMarketJSON(prob: 0.60))
        let withheldItem = try decodeItem(rawSettledMarketJSON())
        _ = withheldItem

        // Run through the same absent-card withholding path so the rendered card matches runtime state.
        let withheld = try await makeRuntimeWithheldCard(cachedItem: openItem)

        let settledImage = renderCardAt390(settled)
        let withheldImage = renderCardAt390(withheld)

        if let data = settledImage.pngData() {
            try data.write(to: URL(fileURLWithPath: "\(renderDir)/call314-settled-card-390.png"))
        }
        if let data = withheldImage.pngData() {
            try data.write(to: URL(fileURLWithPath: "\(renderDir)/call314-withheld-card-390.png"))
        }

        let settledText = try recognizeText(in: settledImage)
        let withheldText = try recognizeText(in: withheldImage)
        XCTAssertTrue(settledText.contains("harbor comets"))
        XCTAssertTrue(settledText.contains("won") || settledText.contains("settled"))
        XCTAssertFalse(settledText.contains("chance"))
        XCTAssertTrue(withheldText.contains("no recent probability"))
        XCTAssertFalse(withheldText.contains("%"))
        XCTAssertFalse(withheldText.contains("chance"))
    }

    private func makeRuntimeWithheldCard(cachedItem: FeedItem) async throws -> FeedFuturesData {
        let now = ISO8601DateFormatter().date(from: "2026-12-13T18:29:00Z")!
        let cachedDeck = try makeFeedResponse(
            itemsJSON: [rawOpenAbsentMarketJSON(prob: 0.60)],
            edition: "ed-cached"
        )
        let freshFeed = try makeFeedResponse(
            itemsJSON: [rawOpenFuturesJSON(id: 7002, name: "North Cup Finals?", prob: 0.55)],
            edition: "ed-fresh"
        )
        let priceClient = ScriptedPriceClient { _, _ in
            DiscoverPriceCards(items: [], dispositions: ["futures-59249431": "refused"], builtAt: 1_800_000_000)
        }
        let vm = DiscoverViewModel(
            client: ScriptedFeedClient([freshFeed]),
            priceClient: priceClient,
            now: { now },
            lastGood: MemoryLastGoodReader(cachedDeck, storedAt: now.addingTimeInterval(-60)),
            telemetry: nil
        )
        vm.openingEditionEnabled = false
        _ = await DiscoverView.loadForInitialAppearance(vm)
        for _ in 0..<20 where vm.items.first(where: { $0.futures?.id == cachedItem.futures?.id })?.futures?.isProbabilityWithheld != true {
            try await Task.sleep(for: .milliseconds(25))
        }
        return try XCTUnwrap(vm.items.first(where: { $0.futures?.id == cachedItem.futures?.id })?.futures)
    }

    private func renderAndRecognizeCardText(_ data: FeedFuturesData) async throws -> String {
        let image = renderCardAt390(data)
        return try recognizeText(in: image)
    }

    private func renderCardAt390(_ data: FeedFuturesData) -> UIImage {
        let suite = "Call314AbsentCardTests.render.\(data.id)"
        let defaults = UserDefaults(suiteName: suite) ?? .standard
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let card = NativeFuturesDiscoverCard(
            data: data,
            feedContext: nil,
            expandedContext: nil,
            navigationPath: .constant(NavigationPath())
        )
        .fixedSize(horizontal: false, vertical: true)
        .padding(16)
        .frame(width: 390, alignment: .top)
        .fixedSize(horizontal: false, vertical: true)
        .background(Color(UIColor.systemGroupedBackground))
        .environmentObject(AuthManager(restoreOnInit: false))
        .environmentObject(NavigationCoordinator())
        .environmentObject(pins)
        .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
        .environment(\.colorScheme, .light)
        .environment(\.dynamicTypeSize, .large)

        let controller = hostForMeasurement(card, at: .large)
        controller.overrideUserInterfaceStyle = .light
        let targetSize = controller.sizeThatFits(in: CGSize(width: 390, height: 1200))
        let bounds = CGRect(origin: .zero, size: CGSize(width: 390, height: max(220, ceil(targetSize.height))))
        controller.view.bounds = bounds
        controller.view.backgroundColor = UIColor.systemGroupedBackground
        controller.view.setNeedsLayout()
        controller.view.layoutIfNeeded()

        let format = UIGraphicsImageRendererFormat()
        format.scale = 3
        return UIGraphicsImageRenderer(size: bounds.size, format: format).image { _ in
            controller.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> String {
        guard let cg = image.cgImage else { return "" }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: "\n")
            .lowercased()
    }
    #endif
}
