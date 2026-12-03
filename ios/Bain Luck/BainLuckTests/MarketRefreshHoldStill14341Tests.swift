import SwiftUI
import XCTest
@testable import Bain_Luck

@MainActor
final class MarketRefreshHoldStill14341Tests: XCTestCase {

    private final class StubStreamHandle14341: LiveStreamHandle {
        private var handlers: [String: [@MainActor (String) -> Void]] = [:]
        var isClosed = false

        func on(_ event: String, _ handler: @escaping @MainActor (String) -> Void) {
            handlers[event, default: []].append(handler)
        }

        func emit(_ event: String, _ payload: String = "") {
            for handler in handlers[event] ?? [] {
                handler(payload)
            }
        }

        func close() {
            isClosed = true
        }
    }

    private final class ScriptedDetailClient14341: FuturesDetailProviding {
        var responses: [FuturesMarketDetail]
        var pairedResponses: [PairedMetricSet?]
        private var detailCall = 0
        private var pairedCall = 0

        init(responses: [FuturesMarketDetail], pairedResponses: [PairedMetricSet?]) {
            self.responses = responses
            self.pairedResponses = pairedResponses
        }

        func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail {
            let idx = min(detailCall, responses.count - 1)
            detailCall += 1
            return responses[idx]
        }

        func fetchPairedMetricByMarket(marketId: Int) async throws -> PairedMetricSet? {
            let idx = min(pairedCall, pairedResponses.count - 1)
            pairedCall += 1
            return pairedResponses[idx]
        }
    }

    private func makeMarket(id: Int = 108326, p1: Double, p2: Double, extraOutcomeP3: Double? = nil) throws -> FuturesMarketDetail {
        var outcomes: [[String: Any]] = [
            ["id": 1, "name": "Candidate A", "probability": p1, "observed_at": "2026-12-03T12:00:00Z"],
            ["id": 2, "name": "Candidate B", "probability": p2, "observed_at": "2026-12-03T12:00:00Z"],
        ]
        if let extraOutcomeP3 {
            outcomes.append(["id": 99, "name": "Candidate C", "probability": extraOutcomeP3, "observed_at": "2026-12-03T12:00:00Z"])
        }
        let dict: [String: Any] = [
            "id": id,
            "name": "Who will win the 2028 US Presidential Election?",
            "category": "politics",
            "llm_sport_category": "politics",
            "status": "active",
            "source": "kalshi",
            "mutually_exclusive": true,
            "resolution_date": "2028-11-07T23:59:00Z",
            "outcomes": outcomes,
        ]
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FuturesMarketDetail.self, from: JSONSerialization.data(withJSONObject: dict))
    }

    private func makePairedSet(stage2Probability: Double = 0.42) throws -> PairedMetricSet {
        let entries: [[String: Any]] = [
            [
                "subject": "Candidate A",
                "subject_key": "cand-a",
                "stage1_market_id": 1001,
                "stage2_market_id": 108326,
                "stage1_probability": 0.55,
                "stage2_probability": stage2Probability,
            ]
        ]
        let dict: [String: Any] = [
            "set_id": "test-paired-14341",
            "category": "politics",
            "kicker": "ELECTION",
            "title": "Nomination vs General",
            "subtitle": "Two stages",
            "stage1_label": "Nominee",
            "stage2_label": "President",
            "stage1_settled_yes_label": "Nominated",
            "stage1_settled_no_label": "Not nominated",
            "entries": entries,
            "stage1_settled": false,
        ]
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(PairedMetricSet.self, from: JSONSerialization.data(withJSONObject: dict))
    }

    func testPassiveStreamRefreshKeepsRowOrderAndPairedPresenceLockedWhileUpdatingPrices() async throws {
        let initial = try makeMarket(p1: 0.60, p2: 0.40)
        let swapped = try makeMarket(p1: 0.42, p2: 0.58)
        let paired = try makePairedSet()

        let handle = StubStreamHandle14341()
        let client = ScriptedDetailClient14341(
            responses: [initial, swapped, swapped],
            pairedResponses: [nil, paired, paired]
        )

        var clock: TimeInterval = 1_000
        let vm = FuturesDetailViewModel(
            marketId: 108326,
            client: client,
            makeStreamHandle: { _ in handle },
            now: { clock },
            minimumRefreshInterval: 0,
            refreshSleep: { _ in },
            sleep: { _ in try? await Task.sleep(for: .seconds(3600)) }
        )

        vm.setVisible(true)
        await vm.load()

        XCTAssertEqual(vm.lockedOutcomeOrder, [1, 2])
        XCTAssertNil(vm.pairedMetricSet)

        let pInitial = FuturesAtlasPresentation11666.build(
            market: try XCTUnwrap(vm.market),
            lockedOutcomeOrder: vm.lockedOutcomeOrder
        )
        XCTAssertEqual(pInitial.body.listedRows.map(\.id), [1, 2])

        // Trigger passive stream invalidation with swapped probabilities & late PairedMetricSet.
        clock += 5
        handle.emit("open")
        try? await Task.sleep(for: .milliseconds(150))

        let pAfterStream = FuturesAtlasPresentation11666.build(
            market: try XCTUnwrap(vm.market),
            lockedOutcomeOrder: vm.lockedOutcomeOrder
        )
        XCTAssertEqual(pAfterStream.body.listedRows.map(\.id), [1, 2], "Row order must hold still during passive stream update (#14341 Rule 4)")
        XCTAssertEqual(vm.market?.outcomes.first(where: { $0.id == 1 })?.probability, 0.42)
        XCTAssertEqual(vm.market?.outcomes.first(where: { $0.id == 2 })?.probability, 0.58)
        XCTAssertNil(vm.pairedMetricSet, "Late stream refresh must not insert PairedMetricSet above chart while reading")

        // Reader pull-to-refresh rebuilds layout cleanly.
        await vm.refresh()
        XCTAssertEqual(vm.lockedOutcomeOrder, [2, 1])
        XCTAssertEqual(vm.pairedMetricSet?.setId, "test-paired-14341")

        // Outcome added after order lock receives fallback rank and trails locked outcomes.
        let withNewcomer = try makeMarket(p1: 0.42, p2: 0.58, extraOutcomeP3: 0.90)
        let pWithNewcomer = FuturesAtlasPresentation11666.build(
            market: withNewcomer,
            lockedOutcomeOrder: vm.lockedOutcomeOrder
        )
        XCTAssertEqual(pWithNewcomer.body.listedRows.map(\.id), [2, 1, 99])

        vm.setVisible(false)
    }

    func testPassiveRefreshUpdatesExistingPairedCardProbabilities() async throws {
        let initial = try makeMarket(p1: 0.60, p2: 0.40)
        let updated = try makeMarket(p1: 0.42, p2: 0.58)
        let pairedInitial = try makePairedSet(stage2Probability: 0.60)
        let pairedUpdated = try makePairedSet(stage2Probability: 0.42)

        let handle = StubStreamHandle14341()
        let client = ScriptedDetailClient14341(
            responses: [initial, updated],
            pairedResponses: [pairedInitial, pairedUpdated]
        )

        var clock: TimeInterval = 2_000
        let vm = FuturesDetailViewModel(
            marketId: 108326,
            client: client,
            makeStreamHandle: { _ in handle },
            now: { clock },
            minimumRefreshInterval: 0,
            refreshSleep: { _ in },
            sleep: { _ in try? await Task.sleep(for: .seconds(3600)) }
        )

        vm.setVisible(true)
        await vm.load()
        XCTAssertEqual(vm.pairedMetricSet?.entries.first?.stage2Probability, 0.60)

        clock += 5
        handle.emit("open")
        try? await Task.sleep(for: .milliseconds(150))

        XCTAssertEqual(vm.market?.outcomes.first(where: { $0.id == 1 })?.probability, 0.42)
        XCTAssertEqual(
            vm.pairedMetricSet?.entries.first?.stage2Probability,
            0.42,
            "Existing paired card probabilities must stay in sync with live stream market updates"
        )

        vm.setVisible(false)
    }
}
