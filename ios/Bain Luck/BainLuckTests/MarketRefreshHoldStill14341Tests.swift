import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class MarketRefreshHoldStill14341Tests: XCTestCase {

    // SwiftUI builds its accessibility tree only while a reader such as VoiceOver, or automation, is
    // on. The switch belongs to the whole simulator and stays as the class before this one left it.
    override class func setUp() {
        super.setUp()
        setAutomation(true)
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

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
        XCTAssertEqual(
            pAfterStream.body.listedRows.first(where: { $0.id == 1 })?.isLeading,
            false,
            "Former leader must lose leading marker after 42/58 swap"
        )
        XCTAssertEqual(
            pAfterStream.body.listedRows.first(where: { $0.id == 2 })?.isLeading,
            true,
            "Current 58% contender must earn leading marker even while row position stays locked"
        )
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

    private func makeFieldMarket(
        status: String = "active",
        probabilities: [Int: Double],
        outIds: Set<Int> = [],
        winnerId: Int? = nil
    ) throws -> FuturesMarketDetail {
        let outcomes: [[String: Any]] = [1, 2, 3].map { id in
            var row: [String: Any] = [
                "id": id,
                "name": "Contender \(id)",
                "probability": probabilities[id] ?? 0.0,
                "observed_at": "2026-12-03T12:00:00Z",
                "is_out": outIds.contains(id),
            ]
            if winnerId != nil {
                row["is_winner"] = (winnerId == id)
            }
            return row
        }
        let dict: [String: Any] = [
            "id": 108326,
            "name": "Who will win the 2028 Championship?",
            "category": "sports",
            "llm_sport_category": "basketball_nba",
            "status": status,
            "source": "kalshi",
            "mutually_exclusive": true,
            "resolution_date": "2028-11-07T23:59:00Z",
            "outcomes": outcomes,
        ]
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(FuturesMarketDetail.self, from: JSONSerialization.data(withJSONObject: dict))
    }

    func testPassiveRefreshUnlocksOrderOnOutTransitionAndSettlement() async throws {
        let initial = try makeFieldMarket(probabilities: [1: 0.60, 2: 0.30, 3: 0.10])
        let eliminated = try makeFieldMarket(probabilities: [1: 0.01, 2: 0.55, 3: 0.44], outIds: [1])
        let settled = try makeFieldMarket(
            status: "resolved",
            probabilities: [1: 0.0, 2: 0.0, 3: 1.0],
            outIds: [1],
            winnerId: 3
        )

        let handle = StubStreamHandle14341()
        let client = ScriptedDetailClient14341(
            responses: [initial, eliminated, settled],
            pairedResponses: [nil, nil, nil]
        )

        var clock: TimeInterval = 3_000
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
        XCTAssertEqual(vm.lockedOutcomeOrder, [1, 2, 3])

        // Eliminated contender transitions to `.out`: order must rebuild to demote `.out`.
        clock += 5
        handle.emit("open")
        try? await Task.sleep(for: .milliseconds(150))
        let pOut = FuturesAtlasPresentation11666.build(
            market: try XCTUnwrap(vm.market),
            lockedOutcomeOrder: vm.lockedOutcomeOrder
        )
        XCTAssertEqual(pOut.body.listedRows.map(\.id), [2, 3, 1], "Eliminated .out row must demote immediately even on passive stream refresh")

        // Settled market delivers winner #3: order must unlock so winner leads (`[3, 2, 1]`).
        clock += 5
        handle.emit("open")
        try? await Task.sleep(for: .milliseconds(150))
        let pSettled = FuturesAtlasPresentation11666.build(
            market: try XCTUnwrap(vm.market),
            lockedOutcomeOrder: vm.lockedOutcomeOrder
        )
        XCTAssertEqual(pSettled.body.listedRows.map(\.id), [3, 2, 1], "Settled winner must lead on passive stream refresh")
        XCTAssertEqual(pSettled.body.listedRows.first?.isLeading, true)

        vm.setVisible(false)
    }

    func testDuplicateOutcomeIdsDoNotTrapAndKeepFirstRowOutState() async throws {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let initialData = try JSONSerialization.data(withJSONObject: [
            "id": 108327,
            "name": "Who will win?",
            "category": "politics",
            "llm_sport_category": "politics",
            "status": "active",
            "source": "kalshi",
            "mutually_exclusive": true,
            "resolution_date": "2028-11-07T23:59:00Z",
            "outcomes": [
                ["id": 1, "name": "Candidate A", "probability": 0.60, "is_out": false, "observed_at": "2026-12-03T12:00:00Z"],
                ["id": 1, "name": "Candidate A duplicate", "probability": 0.05, "is_out": true, "observed_at": "2026-12-03T12:00:00Z"],
                ["id": 2, "name": "Candidate B", "probability": 0.35, "is_out": false, "observed_at": "2026-12-03T12:00:00Z"],
            ],
        ])
        let swappedData = try JSONSerialization.data(withJSONObject: [
            "id": 108327,
            "name": "Who will win?",
            "category": "politics",
            "llm_sport_category": "politics",
            "status": "active",
            "source": "kalshi",
            "mutually_exclusive": true,
            "resolution_date": "2028-11-07T23:59:00Z",
            "outcomes": [
                ["id": 1, "name": "Candidate A", "probability": 0.40, "is_out": false, "observed_at": "2026-12-03T12:01:00Z"],
                ["id": 2, "name": "Candidate B", "probability": 0.60, "is_out": false, "observed_at": "2026-12-03T12:01:00Z"],
            ],
        ])
        let initial = try dec.decode(FuturesMarketDetail.self, from: initialData)
        let swapped = try dec.decode(FuturesMarketDetail.self, from: swappedData)

        let client = ScriptedDetailClient14341(
            responses: [initial, swapped],
            pairedResponses: [nil, nil]
        )
        let vm = FuturesDetailViewModel(marketId: 108327, client: client)

        await vm.load()
        // Duplicate id 1 in initial payload must keep order [1, 2, 1] (eliminated row last) without trapping.
        XCTAssertEqual(vm.lockedOutcomeOrder, [1, 2, 1])

        // Second passive load drops the duplicate row; because the first row for id 1
        // had `isOut == false`, outStateChanged stays false and lockedOutcomeOrder stays locked.
        await vm.load()
        XCTAssertEqual(vm.lockedOutcomeOrder, [1, 2, 1])
    }

    func testLoadingStateExposesLoadingLabelAtAX5Walk14341() async throws {
        let market = try makeMarket(id: 108399, p1: 0.45, p2: 0.35, extraOutcomeP3: 0.20)
        final class HoldingDetailClient14341: FuturesDetailProviding, @unchecked Sendable {
            let market: FuturesMarketDetail
            private var continuation: CheckedContinuation<FuturesMarketDetail, Never>?
            init(market: FuturesMarketDetail) { self.market = market }
            func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail {
                await withCheckedContinuation { cont in
                    continuation = cont
                }
            }
            func release() {
                continuation?.resume(returning: market)
                continuation = nil
            }
        }
        let client = HoldingDetailClient14341(market: market)
        let vm = FuturesDetailViewModel(marketId: 108399, client: client)

        let defaults = UserDefaults(suiteName: "MarketRefreshHoldStill14341Tests.loading.\(UUID().uuidString)") ?? .standard
        let pins = PinManager(
            defaults: defaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let host = hostForMeasurement(
            NavigationStack {
                FuturesDetailView(marketId: 108399, viewModelForTest: vm)
            }
            .environmentObject(AuthManager(restoreOnInit: false))
            .environmentObject(NavigationCoordinator())
            .environmentObject(pins)
            .environment(\.followManager295A, FollowManager295A(defaults: defaults, initialSubjects: []))
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .accessibility5),
            at: .accessibility5
        )
        let scene = try XCTUnwrap(
            UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        )
        let previous = scene.windows.first { $0.isKeyWindow }
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        host.view.frame = window.frame
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            client.release()
            window.isHidden = true
            previous?.makeKeyAndVisible()
        }

        func collectLabels(_ root: NSObject) -> [String] {
            var out: [String] = []
            if let lbl = root.accessibilityLabel?.trimmingCharacters(in: .whitespacesAndNewlines), !lbl.isEmpty {
                out.append(lbl.lowercased())
            }
            if let children = root.accessibilityElements as? [NSObject] {
                for c in children { out.append(contentsOf: collectLabels(c)) }
            }
            let count = root.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<count {
                    if let c = root.accessibilityElement(at: i) as? NSObject {
                        out.append(contentsOf: collectLabels(c))
                    }
                }
            }
            if let view = root as? UIView {
                for sub in view.subviews { out.append(contentsOf: collectLabels(sub)) }
            }
            return out
        }

        // The market's answer is still out, so the page stays on its loading state while we look.
        var labels: [String] = []
        let saysLoading = await waitUntil12982({
            labels = collectLabels(host.view)
            return labels.contains { $0.contains("loading") }
        }, each: {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        })
        XCTAssertTrue(
            saysLoading,
            "Loading state must expose explicit Loading label instead of bare 4-item navbar skeleton, got: \(labels)"
        )
    }

    func testSlowPairedMetricDoesNotStallInitialPaintPastGraceBudget14341() async throws {
        let market = try makeMarket(id: 108401, p1: 0.55, p2: 0.45)
        let paired = try makePairedSet()

        final class SlowPairedClient14341: FuturesDetailProviding, @unchecked Sendable {
            let market: FuturesMarketDetail
            let paired: PairedMetricSet
            let pairedDelayNanoseconds: UInt64
            private(set) var pairedCancelled = false

            init(market: FuturesMarketDetail, paired: PairedMetricSet, pairedDelayNanoseconds: UInt64) {
                self.market = market
                self.paired = paired
                self.pairedDelayNanoseconds = pairedDelayNanoseconds
            }

            func fetchFuturesDetail(id: Int) async throws -> FuturesMarketDetail { market }

            func fetchPairedMetricByMarket(marketId: Int) async throws -> PairedMetricSet? {
                do {
                    try await Task.sleep(nanoseconds: pairedDelayNanoseconds)
                } catch is CancellationError {
                    pairedCancelled = true
                    throw CancellationError()
                }
                return paired
            }
        }

        // Case 1: paired fetch exceeds grace budget -> initial paint commits without waiting,
        // pairedMetricSet stays nil (no post-paint layout insertion), and stalled fetch is cancelled.
        let slowClient = SlowPairedClient14341(
            market: market,
            paired: paired,
            pairedDelayNanoseconds: 5_000_000_000
        )
        let vm = FuturesDetailViewModel(
            marketId: 108401,
            client: slowClient,
            pairedWaitBudget: 0.05,
            pairedSleep: { _ in }
        )
        let startedAt = Date()
        await vm.load()
        let elapsed = Date().timeIntervalSince(startedAt)

        XCTAssertFalse(vm.loading)
        XCTAssertEqual(vm.market?.id, 108401)
        XCTAssertNil(vm.pairedMetricSet)
        XCTAssertLessThan(elapsed, 1.0, "Stalled paired-metrics must not delay Futures paint beyond grace budget")
        try await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertTrue(slowClient.pairedCancelled)

        // Case 2: paired fetch completes synchronously before budget -> pairedMetricSet populates cleanly.
        let fastClient = ScriptedDetailClient14341(responses: [market], pairedResponses: [paired])
        let fastVM = FuturesDetailViewModel(
            marketId: 108401,
            client: fastClient,
            pairedWaitBudget: 2.0
        )
        await fastVM.load()
        XCTAssertFalse(fastVM.loading)
        XCTAssertEqual(fastVM.pairedMetricSet?.setId, paired.setId)
    }
}
