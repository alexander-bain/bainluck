import Foundation
import XCTest
@testable import Bain_Luck

/// #16831 — Scheduled-game iPhone "All" chart history retention across:
/// 1. initial open while the detail reply is pending,
/// 2. pull-to-refresh after detail arrives,
/// 3. price stream `onResync`,
/// 4. reopening with a fresh `EventDetailViewModel`.
@MainActor
final class ScheduledGameAllHistory16831Tests: XCTestCase {
    private static let eventId = 16831001

    private final class StreamHandleStub: LiveStreamHandle, @unchecked Sendable {
        private var handlers: [String: [@MainActor (String) -> Void]] = [:]
        private(set) var isClosed = false

        func on(_ event: String, _ handler: @escaping @MainActor (String) -> Void) {
            handlers[event, default: []].append(handler)
        }

        func close() {
            isClosed = true
        }

        func fire(_ event: String, _ data: String = "") {
            for handler in handlers[event] ?? [] {
                handler(data)
            }
        }
    }

    private nonisolated final class ScheduledHistoryProvider: EventDetailProviding, @unchecked Sendable {
        struct Declined: Error {}
        struct HistoryCall: Equatable {
            let hours: Int
            let range: String?
            let isFresh: Bool
        }

        private let lock = NSLock()
        private let detail: EventDetail
        private let allPayload: EventHistoryResponse
        private let windowedPayload: EventHistoryResponse
        private let holdFirstDetailGate: Bool
        private var firstDetailGateReleased = false
        private var detailWaiters: [CheckedContinuation<Void, Never>] = []
        private var historyWaiters: [CheckedContinuation<Void, Never>] = []
        private var _calls: [HistoryCall] = []

        init(
            detail: EventDetail,
            windowedPayload: EventHistoryResponse,
            allPayload: EventHistoryResponse,
            holdFirstDetailUntilHistoryStarts: Bool = false
        ) {
            self.detail = detail
            self.windowedPayload = windowedPayload
            self.allPayload = allPayload
            self.holdFirstDetailGate = holdFirstDetailUntilHistoryStarts
        }

        var calls: [HistoryCall] { lock.withLock { _calls } }

        private func recordHistory(hours: Int, range: String?, isFresh: Bool) {
            let waiters: [CheckedContinuation<Void, Never>] = lock.withLock {
                _calls.append(HistoryCall(hours: hours, range: range, isFresh: isFresh))
                firstDetailGateReleased = true
                let pending = detailWaiters
                detailWaiters.removeAll()
                return pending
            }
            for w in waiters { w.resume() }
        }

        private func awaitHistoryIfHeld() async {
            guard holdFirstDetailGate else { return }
            await withCheckedContinuation { cont in
                lock.withLock {
                    if firstDetailGateReleased {
                        cont.resume()
                    } else {
                        detailWaiters.append(cont)
                    }
                }
            }
        }

        func fetchEvent(id: Int) async throws -> EventDetail {
            await awaitHistoryIfHeld()
            return detail
        }

        func fetchFreshEvent(id: Int) async throws -> EventDetail {
            await awaitHistoryIfHeld()
            return detail
        }

        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
            try await fetchEventHistory(id: id, hours: hours, range: nil)
        }

        func fetchEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
            recordHistory(hours: hours, range: range, isFresh: false)
            return range == "all" ? allPayload : windowedPayload
        }

        func fetchFreshEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
            try await fetchFreshEventHistory(id: id, hours: hours, range: nil)
        }

        func fetchFreshEventHistory(id: Int, hours: Int, range: String?) async throws -> EventHistoryResponse {
            recordHistory(hours: hours, range: range, isFresh: true)
            return range == "all" ? allPayload : windowedPayload
        }

        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { throw Declined() }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse { throw Declined() }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse { throw Declined() }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { throw Declined() }
    }

    private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func makeEvent(status: String, commenceOffsetSeconds: TimeInterval) throws -> EventDetail {
        let iso = ISO8601DateFormatter()
        let kickoff = iso.string(from: Date().addingTimeInterval(commenceOffsetSeconds))
        return try Self.decoder().decode(EventDetail.self, from: Data("""
        {
          "id": \(Self.eventId),
          "home_team": "Harbor Hawks",
          "away_team": "River Owls",
          "status": "\(status)",
          "sport": "basketball_ncaab",
          "commence_time": "\(kickoff)",
          "current_odds": {"home_probability": 0.58, "away_probability": 0.42}
        }
        """.utf8))
    }

    private func makeHistory(
        status: String,
        commenceOffsetSeconds: TimeInterval,
        preWindowOmitted: Bool,
        readingOffsetsHours: [Double],
        includeBookHistory: Bool = true
    ) throws -> EventHistoryResponse {
        let iso = ISO8601DateFormatter()
        let now = Date()
        let kickoff = iso.string(from: now.addingTimeInterval(commenceOffsetSeconds))
        let points = readingOffsetsHours.sorted().enumerated().map { idx, offsetH -> String in
            let ts = iso.string(from: now.addingTimeInterval(offsetH * 3600))
            let p = idx == readingOffsetsHours.count - 1 ? 0.58 : 0.46
            return "{\"timestamp\":\"\(ts)\",\"home_probability\":\(p),\"away_probability\":\(1.0 - p)}"
        }.joined(separator: ",")
        let bookArray = includeBookHistory ? "[\(points)]" : "[]"
        let wpPoints = readingOffsetsHours.sorted().enumerated().map { idx, offsetH -> String in
            let ts = iso.string(from: now.addingTimeInterval(offsetH * 3600))
            let p = idx == readingOffsetsHours.count - 1 ? 0.58 : 0.46
            return "{\"timestamp\":\"\(ts)\",\"home_probability\":\(p),\"away_probability\":\(1.0 - p)}"
        }.joined(separator: ",")
        return try Self.decoder().decode(EventHistoryResponse.self, from: Data("""
        {
          "event_id": \(Self.eventId),
          "home_team": "Harbor Hawks",
          "away_team": "River Owls",
          "status": "\(status)",
          "commence_time": "\(kickoff)",
          "commence_time_is_kickoff": true,
          "pre_window_omitted": \(preWindowOmitted),
          "history": \(bookArray),
          "win_prob_history": {"polymarket": [\(wpPoints)]}
        }
        """.utf8))
    }

    private func runFourStepSequence(
        olderOffsetDays: Double,
        expectedWindowCount: Int,
        includeBookHistory: Bool = true
    ) async throws {
        let twoDaysAhead: TimeInterval = 48 * 3600
        let olderHours = -olderOffsetDays * 24.0
        let recentHours = -2.0

        let detail = try makeEvent(status: "scheduled", commenceOffsetSeconds: twoDaysAhead)
        let windowedOffsets = [olderHours, recentHours].filter { $0 >= -168.0 }
        XCTAssertEqual(windowedOffsets.count, expectedWindowCount)

        // Matches events.py: no reading is after kickoff, so `pre_window_omitted` is false
        // even when `since_start` silently applied the 168h cutoff.
        let windowed = try makeHistory(
            status: "scheduled",
            commenceOffsetSeconds: twoDaysAhead,
            preWindowOmitted: false,
            readingOffsetsHours: windowedOffsets,
            includeBookHistory: includeBookHistory
        )
        let full = try makeHistory(
            status: "scheduled",
            commenceOffsetSeconds: twoDaysAhead,
            preWindowOmitted: false,
            readingOffsetsHours: [olderHours, recentHours],
            includeBookHistory: includeBookHistory
        )

        let handle = StreamHandleStub()
        var clock: TimeInterval = 1_800_000_000
        let provider = ScheduledHistoryProvider(
            detail: detail,
            windowedPayload: windowed,
            allPayload: full,
            holdFirstDetailUntilHistoryStarts: true
        )

        // Step 1: Fresh open while detail reply is pending behind history start.
        let vm = EventDetailViewModel(
            eventId: Self.eventId,
            client: provider,
            makeStreamHandle: { _ in handle },
            now: { clock },
            sleep: { _ in try? await Task.sleep(for: .seconds(60)) }
        )
        defer { vm.stopRefresh() }

        await vm.load(fresh: true)
        XCTAssertEqual(provider.calls.last?.range, "all", "Initial open must settle on range=all")
        XCTAssertEqual(vm.history?.winProbHistory?["polymarket"]?.count, 2, "Step 1 must retain both readings")
        if includeBookHistory {
            XCTAssertEqual(vm.history?.history.count, 2, "Step 1 book history must retain both readings")
        }

        // Step 2: Pull-to-refresh after detail arrives must send range=all directly.
        let callsAfterStep1 = provider.calls.count
        await vm.load(fresh: true)
        let step2Calls = Array(provider.calls.dropFirst(callsAfterStep1))
        XCTAssertEqual(step2Calls.map(\.range), ["all"], "Pull-to-refresh must request range=all")
        XCTAssertEqual(vm.history?.winProbHistory?["polymarket"]?.count, 2, "Step 2 must retain both readings")
        if includeBookHistory {
            XCTAssertEqual(vm.history?.history.count, 2, "Step 2 book history must retain both readings")
        }

        // Step 3: Price stream onResync must request fresh range=all, never downgrade to since_start.
        let callsAfterStep2 = provider.calls.count
        clock += 5
        handle.fire("open")
        handle.fire("resync", #"{"generation":1}"#)
        for _ in 0..<200 {
            if provider.calls.count > callsAfterStep2 { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        try await Task.sleep(for: .milliseconds(50))
        let step3Calls = Array(provider.calls.dropFirst(callsAfterStep2))
        XCTAssertFalse(step3Calls.isEmpty, "onResync must trigger a fresh history reread")
        XCTAssertTrue(step3Calls.allSatisfy { $0.range == "all" }, "onResync must stay on range=all: \(step3Calls)")
        XCTAssertEqual(vm.history?.winProbHistory?["polymarket"]?.count, 2, "Step 3 must retain both readings")
        if includeBookHistory {
            XCTAssertEqual(vm.history?.history.count, 2, "Step 3 book history must retain both readings")
        }

        // Step 4: Reopen with a fresh EventDetailViewModel.
        let reopenProvider = ScheduledHistoryProvider(
            detail: detail,
            windowedPayload: windowed,
            allPayload: full,
            holdFirstDetailUntilHistoryStarts: true
        )
        let reopened = EventDetailViewModel(
            eventId: Self.eventId,
            client: reopenProvider,
            makeStreamHandle: { _ in StreamHandleStub() },
            now: { clock + 10 },
            sleep: { _ in try? await Task.sleep(for: .seconds(60)) }
        )
        defer { reopened.stopRefresh() }

        await reopened.load(fresh: true)
        XCTAssertEqual(reopenProvider.calls.last?.range, "all", "Reopen must settle on range=all")
        XCTAssertEqual(reopened.history?.winProbHistory?["polymarket"]?.count, 2, "Step 4 must retain both readings")
        if includeBookHistory {
            XCTAssertEqual(reopened.history?.history.count, 2, "Step 4 book history must retain both readings")
        }
    }

    func testScheduledGame21DayReadingRetainsAllAcrossOpenRefreshResyncReopen() async throws {
        try await runFourStepSequence(olderOffsetDays: 21, expectedWindowCount: 1, includeBookHistory: true)
    }

    func testScheduledGame10DayReadingRetainsAllAcrossOpenRefreshResyncReopen() async throws {
        try await runFourStepSequence(olderOffsetDays: 10, expectedWindowCount: 1, includeBookHistory: true)
    }

    func testScheduledGame3DayControlRetainsAllAcrossOpenRefreshResyncReopen() async throws {
        try await runFourStepSequence(olderOffsetDays: 3, expectedWindowCount: 2, includeBookHistory: true)
    }

    func testScheduledGameVenueOnly21DayReadingRetainsAllAcrossOpenRefreshResyncReopen() async throws {
        try await runFourStepSequence(olderOffsetDays: 21, expectedWindowCount: 1, includeBookHistory: false)
    }

    func testLiveGameKeepsSinceStartOnOpenRefreshAndResync() async throws {
        let twoHoursAgo: TimeInterval = -2 * 3600
        let detail = try makeEvent(status: "live", commenceOffsetSeconds: twoHoursAgo)
        let sinceStart = try makeHistory(
            status: "live",
            commenceOffsetSeconds: twoHoursAgo,
            preWindowOmitted: true,
            readingOffsetsHours: [-1.0, -0.25]
        )
        let full = try makeHistory(
            status: "live",
            commenceOffsetSeconds: twoHoursAgo,
            preWindowOmitted: false,
            readingOffsetsHours: [-240.0, -1.0, -0.25]
        )
        let handle = StreamHandleStub()
        var clock: TimeInterval = 1_800_000_000
        let provider = ScheduledHistoryProvider(
            detail: detail,
            windowedPayload: sinceStart,
            allPayload: full,
            holdFirstDetailUntilHistoryStarts: false
        )
        let vm = EventDetailViewModel(
            eventId: Self.eventId,
            client: provider,
            makeStreamHandle: { _ in handle },
            now: { clock },
            sleep: { _ in try? await Task.sleep(for: .seconds(60)) }
        )
        defer { vm.stopRefresh() }

        await vm.load(fresh: true)
        await vm.load(fresh: true)
        clock += 5
        handle.fire("open")
        handle.fire("resync", #"{"generation":1}"#)
        for _ in 0..<200 {
            if provider.calls.count >= 3 { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        try await Task.sleep(for: .milliseconds(50))

        XCTAssertGreaterThanOrEqual(provider.calls.count, 3)
        XCTAssertTrue(provider.calls.allSatisfy { $0.range == "since_start" }, "\(provider.calls)")
        XCTAssertEqual(vm.history?.preWindowOmitted, true)
        XCTAssertEqual(vm.history?.history.count, 2)
    }
}
