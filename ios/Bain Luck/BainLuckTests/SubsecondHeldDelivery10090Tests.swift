import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #10090 — changed quotes arriving faster than once a second keep up on a held
/// page. Each one is adopted into the headline and the chart, in revision order,
/// before the next one arrives. A recovery resync and a periodic poll that land
/// mid-burst don't roll the page back.
///
/// The bytes travel over the REAL `LiveEventStreamTransport`, using a real
/// `URLSession` byte stream through a stubbed `URLProtocol` (the
/// `AReleaseDoesNotEndPushForTheMatch920Tests` seam). From there they go through
/// the real controller and `EventDetailViewModel`, and every timing is read on
/// one process clock.
///
/// Two observation cadences. Whole-second clocks are the retained control. The
/// quarter-second clocks are the case: each quote's own observation stamp is
/// 250 ms after the last, so the chart has to admit points closer together than
/// a second.
///
/// Two depths. The model cases stop at the view model's adoption marks. The
/// hosted cases mount the real `EventDetailView` in a key window on the
/// foreground-active scene at phone width. The page's own `.task` runs the load,
/// and the existing `LiveTimingSeam` view marks report what the hero and chart
/// were handed. Those marks are view INPUTS, not pixels.
///
/// History always throws here. The `reads >= 2` check only proves the page was
/// read again mid-burst (the poll alone pays it) and nothing rolled back. It does
/// not prove a resync or history recovery succeeded.
@MainActor
final class SubsecondHeldDelivery10090Tests: XCTestCase {

    override class func setUp() {
        super.setUp()
        setAutomation(true)
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    nonisolated private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    nonisolated private static let quotes = 16
    nonisolated private static let spacing: TimeInterval = 0.25
    nonisolated private static let rawToFold: TimeInterval = 0.05
    nonisolated private static let resyncAfter = 8
    /// The burst lands after the hosted page has loaded and drawn. Its poll starts
    /// only once the page has been captured, so the burst case is an UNLOADED
    /// control; the paced cases carry the poll and resync workload.
    nonisolated private static let burstAfter: TimeInterval = 1.5
    nonisolated private static let events: Set<Int> = [4242, burstEvent, labEvent]

    private var marks: [(mark: LiveTimingSeam.Mark, at: UInt64)] = []

    override func setUp() async throws {
        marks = []
        // The host app runs its own live streams against production while the
        // tests run, and their marks reach this observer too. Keep this page's.
        LiveTimingSeam.observer = { [weak self] in
            guard Self.events.contains($0.eventId) else { return }
            self?.marks.append(($0, DispatchTime.now().uptimeNanoseconds))
        }
    }

    override func tearDown() async throws {
        LiveTimingSeam.observer = nil
    }

    // MARK: - Wire

    nonisolated private static func probability(_ i: Int) -> Double { 0.40 + 0.01 * Double(i) }

    /// Quote `i`'s observation clock: `i` seconds after the held read, or
    /// `i` quarter-seconds after it.
    nonisolated private static func clock(_ i: Int, quarter: Bool) -> String {
        stamp(quarter ? Double(i) * 0.25 : Double(i), fractional: quarter)
    }

    /// The held read's clock. The model cases keep 2026-09-25T17:10:00Z. The
    /// hosted page uses half a minute ago, because a live chart's axis ends at
    /// the real now and a September line would be squeezed against its left
    /// edge.
    nonisolated private static let fixedBase: TimeInterval = 1_790_356_200
    nonisolated private static func recentBase() -> TimeInterval { floor(Date().timeIntervalSince1970) - 30 }

    nonisolated private static func stamp(_ offset: TimeInterval, fractional: Bool = false) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = fractional ? [.withInternetDateTime, .withFractionalSeconds] : [.withInternetDateTime]
        return f.string(from: Date(timeIntervalSince1970: PacedStream.base + offset))
    }

    nonisolated private static func raw(_ i: Int, quarter: Bool) -> String {
        #"{"event_id":4242,"p":0.9,"source":"polymarket","source_value":0.9,"updated_at":"\#(clock(i, quarter: quarter))","status":"live","rev":{"4242":\#(20 + i)},"folded_quote_pending":true}"#
    }

    nonisolated private static func folded(_ i: Int, quarter: Bool) -> String {
        let p = probability(i)
        let c = clock(i, quarter: quarter)
        let quote = ##"{"event_id":4242,"hero_probability":\##(p),"hero_probability_away":\##(1 - p),"hero_probability_source":"blend","hero_probability_observed_at":"\##(c)","blend_fold_revision":{"4242":\##(20 + i),"999":5},"win_probability_sources":{"polymarket":{"value":\##(p),"display_name":"Polymarket","type":"market","color":"#000","updated_at":"\##(c)"}},"hero_sportsbook_count":null,"status":"live","sport":"basketball_nba","hero_settled_result":null}"##
        return String(raw(i, quarter: quarter).dropLast()) + #","folded_quote":\#(quote)}"#
    }

    nonisolated private static func frame(_ event: String, _ data: String) -> Data {
        Data("event: \(event)\ndata: \(data)\n\n".utf8)
    }

    // MARK: - The phone's burst

    /// The nine frames build 52 decoded in one 128 ms burst (revs 1440–1448 of
    /// event 15329605, 2026-10-13 22:59:52–55Z). The payloads are copied byte for
    /// byte from the Mac's wire capture of the same stream
    /// (`paired-sources/phone-attach/wire.jsonl`). Only the clocks are moved, by
    /// one shared offset, so they fall on the hosted chart's recent axis. Each
    /// entry is the frame's `p` and its microseconds after the held rev-1439 clock.
    nonisolated private static let burstEvent = 15329605
    nonisolated private static let burstFrames: [(p: String, after: Int64)] = [
        ("0.995", 9_122_053), ("0.9955", 9_369_861), ("0.995", 9_862_483),
        ("0.9955", 10_108_783), ("0.995", 10_634_906), ("0.9955", 11_108_875),
        ("0.995", 12_436_220), ("0.9955", 12_691_242), ("0.995", 12_929_543),
    ]
    /// The rev-1439 clock's microseconds past its whole second (22:59:42.880923Z).
    nonisolated private static let burstHeldMicros: Int64 = 880_923

    /// The wire's clock format: six fractional digits and `+00:00`.
    nonisolated private static func microClock(_ micros: Int64) -> String {
        let whole = Int64(PacedStream.base) * 1_000_000 + micros
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        let seconds = f.string(from: Date(timeIntervalSince1970: TimeInterval(whole / 1_000_000)))
        return String(seconds.dropLast()) + String(format: ".%06lld+00:00", whole % 1_000_000)
    }

    nonisolated private static func burstBasis(_ i: Int) -> String { "rev:\(burstEvent)=\(1440 + i)" }

    /// All nine frames as one chunk, the way they reached the phone's decoder.
    /// `final` replaces only the last frame's `p` (the companion control); nil
    /// is the saved burst byte for byte.
    nonisolated private static func burstChunk(final: String? = nil) -> Data {
        var chunk = Data()
        for (i, f) in burstFrames.enumerated() {
            let clock = microClock(burstHeldMicros + f.after)
            let p = i == burstFrames.count - 1 ? final ?? f.p : f.p
            chunk += frame("probability", #"{"event_id": \#(burstEvent), "p": \#(p), "source": "polymarket", "source_value": \#(p), "updated_at": "\#(clock)", "status": "live", "rev": {"\#(burstEvent)": \#(1440 + i)}}"#)
        }
        return chunk
    }

    /// Streams one open, then a raw promise and its fold every `spacing`, from a
    /// background queue. It records when each fold's bytes were handed to
    /// URLSession, keyed by the fold's basis. In burst mode it instead hands the
    /// phone's nine frames to URLSession as one chunk, `burstAfter` after the open.
    private nonisolated final class PacedStream: URLProtocol, @unchecked Sendable {
        private static let lock = NSLock()
        nonisolated(unsafe) private static var emitted: [String: UInt64] = [:]
        nonisolated(unsafe) private static var finished = false
        nonisolated(unsafe) private static var quarter = false
        nonisolated(unsafe) private static var burst = false
        nonisolated(unsafe) private static var burstFinal: String?
        nonisolated(unsafe) private static var baseEpoch = SubsecondHeldDelivery10090Tests.fixedBase
        /// Diagnostics only: when the resync frame's bytes were handed to
        /// URLSession. Kept out of `emitted`, which the lags and the burst read.
        nonisolated(unsafe) private static var resyncEmitted: UInt64?
        /// #10090 preview seam: a recorded schedule (`ScheduledRow`), sent in
        /// its own order at its own offsets after the open; nil for the scripted
        /// cases. `scheduleSent[i]` is when row i's bytes were handed to URLSession.
        nonisolated(unsafe) private static var schedule: [ScheduledRow]?
        nonisolated(unsafe) private static var scheduleEvent = 4242
        nonisolated(unsafe) private static var scheduleSent: [UInt64?] = []
        private let queue = DispatchQueue(label: "paced-stream")
        private var stopped = false
        /// The schedule loop's own stop: it holds `queue`, so `stopped` cannot reach it.
        private let haltLock = NSLock()
        private var halted = false
        private var isHalted: Bool { haltLock.lock(); defer { haltLock.unlock() }; return halted }

        static func reset(quarter: Bool, base: TimeInterval, burst: Bool = false, burstFinal: String? = nil) {
            lock.lock(); emitted = [:]; finished = false; Self.quarter = quarter; Self.burst = burst
            Self.burstFinal = burstFinal; baseEpoch = base; lock.unlock()
            lock.lock(); resyncEmitted = nil; schedule = nil; scheduleSent = []; lock.unlock()
        }
        /// Arms a recorded schedule for the next opening, after `reset`.
        static func arm(_ rows: [ScheduledRow], event: Int) {
            lock.lock(); schedule = rows; scheduleEvent = event; scheduleSent = Array(repeating: nil, count: rows.count)
            lock.unlock()
        }
        static var sentAt: [UInt64?] { lock.lock(); defer { lock.unlock() }; return scheduleSent }
        private static var armed: (rows: [ScheduledRow], event: Int)? {
            lock.lock(); defer { lock.unlock() }; return schedule.map { ($0, scheduleEvent) }
        }
        static var resyncEmittedAt: UInt64? { lock.lock(); defer { lock.unlock() }; return resyncEmitted }
        static var base: TimeInterval { lock.lock(); defer { lock.unlock() }; return baseEpoch }
        static var emittedAt: [String: UInt64] { lock.lock(); defer { lock.unlock() }; return emitted }
        static var done: Bool { lock.lock(); defer { lock.unlock() }; return finished }
        private static var isQuarter: Bool { lock.lock(); defer { lock.unlock() }; return quarter }
        private static var isBurst: Bool { lock.lock(); defer { lock.unlock() }; return burst }
        private static var finalValue: String? { lock.lock(); defer { lock.unlock() }; return burstFinal }

        override class func canInit(with request: URLRequest) -> Bool {
            request.url?.path.hasSuffix("/stream") == true
        }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

        override func startLoading() {
            let quarter = Self.isQuarter
            let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: "HTTP/1.1",
                                           headerFields: ["Content-Type": "text/event-stream"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            let armed = Self.armed
            let id = Self.isBurst ? SubsecondHeldDelivery10090Tests.burstEvent : armed?.event ?? 4242
            client?.urlProtocol(self, didLoad: SubsecondHeldDelivery10090Tests.frame("open", #"{"event_id":\#(id)}"#))
            let start = DispatchTime.now()
            if let rows = armed?.rows {
                // One loop on one queue: row order is the schedule's order, and
                // each row waits for its own offset from the open.
                queue.async { [self] in
                    for (i, row) in rows.enumerated() {
                        let due = start.uptimeNanoseconds + UInt64(max(0, row.offsetMs) * 1_000_000)
                        let now = DispatchTime.now().uptimeNanoseconds
                        if due > now { Thread.sleep(forTimeInterval: Double(due - now) / 1e9) }
                        guard !isHalted else { return }
                        let at = DispatchTime.now().uptimeNanoseconds
                        Self.lock.lock(); Self.scheduleSent[i] = at; Self.lock.unlock()
                        client?.urlProtocol(self, didLoad: SubsecondHeldDelivery10090Tests.frame(row.event, row.data))
                    }
                    Self.lock.lock(); Self.finished = true; Self.lock.unlock()
                }
                return
            }
            if Self.isBurst {
                let chunk = SubsecondHeldDelivery10090Tests.burstChunk(final: Self.finalValue)
                queue.asyncAfter(deadline: start + SubsecondHeldDelivery10090Tests.burstAfter) { [self] in
                    guard !stopped else { return }
                    let at = DispatchTime.now().uptimeNanoseconds
                    Self.lock.lock()
                    for i in SubsecondHeldDelivery10090Tests.burstFrames.indices {
                        Self.emitted[SubsecondHeldDelivery10090Tests.burstBasis(i)] = at
                    }
                    Self.lock.unlock()
                    client?.urlProtocol(self, didLoad: chunk)
                    Self.lock.lock(); Self.finished = true; Self.lock.unlock()
                }
                return
            }
            for i in 1...SubsecondHeldDelivery10090Tests.quotes {
                let at = Double(i) * SubsecondHeldDelivery10090Tests.spacing
                queue.asyncAfter(deadline: start + at) { [self] in
                    guard !stopped else { return }
                    client?.urlProtocol(self, didLoad: SubsecondHeldDelivery10090Tests.frame(
                        "probability", SubsecondHeldDelivery10090Tests.raw(i, quarter: quarter)))
                    if i == SubsecondHeldDelivery10090Tests.resyncAfter {
                        Self.lock.lock(); Self.resyncEmitted = DispatchTime.now().uptimeNanoseconds; Self.lock.unlock()
                        client?.urlProtocol(self, didLoad: SubsecondHeldDelivery10090Tests.frame(
                            "resync", #"{"generation":1}"#))
                    }
                }
                queue.asyncAfter(deadline: start + at + SubsecondHeldDelivery10090Tests.rawToFold) { [self] in
                    guard !stopped else { return }
                    let basis = "rev:4242=\(20 + i);999=5"
                    Self.lock.lock(); Self.emitted[basis] = DispatchTime.now().uptimeNanoseconds; Self.lock.unlock()
                    client?.urlProtocol(self, didLoad: SubsecondHeldDelivery10090Tests.frame(
                        "folded_probability", SubsecondHeldDelivery10090Tests.folded(i, quarter: quarter)))
                    if i == SubsecondHeldDelivery10090Tests.quotes {
                        Self.lock.lock(); Self.finished = true; Self.lock.unlock()
                    }
                }
            }
            // The connection is left open, the way a held page sees a live
            // stream. The test closes it.
        }

        override func stopLoading() {
            haltLock.lock(); halted = true; haltLock.unlock()
            queue.async { [self] in stopped = true }
        }
    }

    // MARK: - Recorded schedule (#10090 preview seam)

    /// One recorded SSE row: its offset after the open, its event name and
    /// data, and the identity it was recorded under (the input id, else the
    /// row's own revision or preview tuple). `verbatim` says the data is the
    /// recorded bytes; false when it had to be re-encoded.
    nonisolated struct ScheduledRow: Sendable {
        let offsetMs: Double
        let event: String
        let data: String
        let id: String
        var verbatim = true
    }

    /// The lab's reader capture (`reader.jsonl`): its `frame` rows, in FILE
    /// order, each offset from the first frame's `mono` (ms, the capture's
    /// own monotonic clock). The payload is sent as the recorded bytes when it
    /// is the row's last key, else re-encoded and marked. A row whose `mono`
    /// runs backward keeps its file position and is counted; DOM samples and
    /// unreadable lines are counted and skipped. `lead` puts the first row
    /// that long after the open.
    nonisolated static func labRows(_ text: String, lead: Double)
        -> (rows: [ScheduledRow], skipped: Int, backward: Int) {
        var rows: [ScheduledRow] = [], skipped = 0, backward = 0
        var first: Double?, last: Double?
        for line in text.split(separator: "\n", omittingEmptySubsequences: true) {
            guard let object = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                  object["kind"] as? String == "frame", let type = object["type"] as? String,
                  let mono = (object["mono"] as? NSNumber)?.doubleValue,
                  let payload = object["payload"] as? [String: Any] else { skipped += 1; continue }
            var data = "", verbatim = false
            if let range = line.range(of: #""payload":"#), line.hasSuffix("}") {
                let raw = String(line[range.upperBound..<line.index(before: line.endIndex)])
                if let parsed = try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? NSDictionary,
                   parsed.isEqual(to: payload) { data = raw; verbatim = true }
            }
            if !verbatim {
                guard let encoded = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]) else {
                    skipped += 1; continue
                }
                data = String(decoding: encoded, as: UTF8.self)
            }
            if let last, mono < last { backward += 1 }
            last = mono
            let origin = first ?? mono
            first = origin
            let rev = (payload["rev"] as? [String: Any])?.map { "\($0.key)=\($0.value)" }.sorted().joined(separator: ";")
            rows.append(ScheduledRow(offsetMs: lead + mono - origin, event: type, data: data,
                                     id: (payload["input_id"] as? String) ?? rev.map { "rev:" + $0 } ?? "row:\(rows.count)",
                                     verbatim: verbatim))
        }
        return (rows, skipped, backward)
    }

    /// Four consecutive frames (revs 3–6) of the lab's admission parent arm,
    /// byte for byte: `runs/20261027T214911-admission-parent-r1/reader.jsonl`
    /// (sha256 469d9d63…8e90) lines 113, 114, 116 and 122, a 516 ms run with
    /// 6.7 ms and 15.8 ms gaps. The page holds rev 3, so the first is a receipt.
    nonisolated static let labEvent = 1
    nonisolated private static let labExcerpt = #"""
{"kind":"frame","type":"probability","mono":11663.40000000596,"wall":1793162982129,"payload":{"event_id":1,"p":0.64,"source":"kalshi","source_value":0.62,"updated_at":"2026-10-27T21:49:41.640219-07:00","status":"live","rev":{"1":3},"source_snapshot":{"event_id":1,"rev":{"1":3},"win_probability_sources":{"kalshi":{"value":0.62,"display_name":"Kalshi","type":"market","color":"#22c55e","updated_at":"2026-10-27T21:49:41.640219-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031"},"polymarket":{"value":0.66,"display_name":"Polymarket","type":"market","color":"#3b82f6","updated_at":"2026-10-27T21:49:32.164831-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031","price_evidence":"not_evaluated"}}}}}
{"kind":"frame","type":"probability","mono":11670.09999999404,"wall":1793162982135,"payload":{"event_id":1,"p":0.72,"source":"polymarket","source_value":0.82,"updated_at":"2026-10-27T21:49:42.124406-07:00","status":"live","rev":{"1":4},"source_snapshot":{"event_id":1,"rev":{"1":4},"win_probability_sources":{"kalshi":{"value":0.62,"display_name":"Kalshi","type":"market","color":"#22c55e","updated_at":"2026-10-27T21:49:41.640219-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031"},"polymarket":{"value":0.82,"display_name":"Polymarket","type":"market","color":"#3b82f6","updated_at":"2026-10-27T21:49:42.124406-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031","price_evidence":"not_evaluated"}}}}}
{"kind":"frame","type":"probability","mono":11685.90000000596,"wall":1793162982151,"payload":{"event_id":1,"p":0.66,"source":"polymarket","source_value":0.7,"updated_at":"2026-10-27T21:49:42.147617-07:00","status":"live","rev":{"1":5},"source_snapshot":{"event_id":1,"rev":{"1":5},"win_probability_sources":{"kalshi":{"value":0.62,"display_name":"Kalshi","type":"market","color":"#22c55e","updated_at":"2026-10-27T21:49:41.640219-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031"},"polymarket":{"value":0.7,"display_name":"Polymarket","type":"market","color":"#3b82f6","updated_at":"2026-10-27T21:49:42.147617-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031","price_evidence":"not_evaluated"}}}}}
{"kind":"frame","type":"probability","mono":12179.20000000298,"wall":1793162982645,"payload":{"event_id":1,"p":0.6605,"source":"polymarket","source_value":0.701,"updated_at":"2026-10-27T21:49:42.639229-07:00","status":"live","rev":{"1":6},"source_snapshot":{"event_id":1,"rev":{"1":6},"win_probability_sources":{"kalshi":{"value":0.62,"display_name":"Kalshi","type":"market","color":"#22c55e","updated_at":"2026-10-27T21:49:41.640219-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031"},"polymarket":{"value":0.701,"display_name":"Polymarket","type":"market","color":"#3b82f6","updated_at":"2026-10-27T21:49:42.639229-07:00","evidence_status":"verified","verified_scope":"full_event_winner","contract_version":"live_blend.admissible_as_blend_speaker@5031","price_evidence":"not_evaluated"}}}}}
"""#

    /// The held page for a lab capture: its first frame's value, clock, source
    /// and revision; tip-off an hour earlier.
    private func labHeld(_ first: ScheduledRow) throws -> (EventDetail, EventHistoryResponse, TimeInterval) {
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(first.data.utf8)) as? [String: Any])
        let id = try XCTUnwrap((payload["event_id"] as? NSNumber)?.intValue)
        let p = try XCTUnwrap((payload["p"] as? NSNumber)?.doubleValue)
        let clock = try XCTUnwrap(payload["updated_at"] as? String)
        let at = try XCTUnwrap(clock.asDate)
        let rev = String(decoding: try JSONSerialization.data(withJSONObject: try XCTUnwrap(payload["rev"]), options: [.sortedKeys]),
                         as: UTF8.self)
        let source = payload["source"] as? String ?? "kalshi"
        let value = (payload["source_value"] as? NSNumber)?.doubleValue ?? p
        let tip = ISO8601DateFormatter().string(from: at.addingTimeInterval(-3600))
        let detail = try Self.decoder().decode(EventDetail.self, from: Data("""
        {"id":\(id),"sport":"basketball_nba","home_team":"Home","away_team":"Away","status":"\(payload["status"] as? String ?? "live")",
         "commence_time":"\(tip)","home_score":0,"away_score":0,
         "current_odds":{"home_probability":\(p),"away_probability":\(1 - p)},
         "hero_probability":\(p),"hero_probability_source":"blend","hero_probability_observed_at":"\(clock)",
         "blend_fold_revision":\(rev),
         "win_probability_sources":{"\(source)":{"value":\(value),"updated_at":"\(clock)"}}}
        """.utf8))
        let points = #"{"timestamp":"\#(tip)","home_probability":0.5},{"timestamp":"\#(clock)","home_probability":\#(p)}"#
        let history = try Self.decoder().decode(EventHistoryResponse.self, from: Data("""
        {"event_id":\(id),"home_team":"Home","away_team":"Away","status":"live",
         "history":[\(points)],"aggregate_line":[\(points)],"win_prob_history":{"\(source)":[\(points)]}}
        """.utf8))
        return (detail, history, at.timeIntervalSince1970 + 1)
    }

    private struct Replay {
        let rows: [ScheduledRow]
        let sent: [UInt64?]
        let marks: [(mark: LiveTimingSeam.Mark, at: UInt64)]
        let vm: EventDetailViewModel
    }

    /// Mounts the real page on `held`, then sends `rows` through the real
    /// transport on their recorded schedule (`PacedStream.arm`), and waits
    /// `settle` after the last. `PacedStream.reset` must already have set the base.
    private func replay(_ rows: [ScheduledRow], held: EventDetail, history: EventHistoryResponse,
                        now: TimeInterval, settle: TimeInterval) async throws -> Replay {
        PacedStream.arm(rows, event: held.id)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PacedStream.self]
        let session = URLSession(configuration: config)
        let vm = EventDetailViewModel(
            eventId: held.id, client: Client(held, history: history),
            makeStreamHandle: { id in
                let t = try LiveEventStreamTransport(eventId: id, baseURL: "https://stub.invalid", session: session)
                t.connect()
                return t
            },
            now: { now },
            sleep: { _ in try? await Task.sleep(nanoseconds: 60_000_000_000) }
        )
        let page = try await MountedPage(vm, eventId: held.id)
        defer { page.close(); vm.stopRefresh() }
        await waitUntil(10) { vm.event != nil }
        XCTAssertNotNil(vm.event, "the mounted page ran its own load")
        await waitUntil((rows.last?.offsetMs ?? 0) / 1000 + 10) { PacedStream.done }
        XCTAssertTrue(PacedStream.done, "every scheduled row was sent")
        try await Task.sleep(nanoseconds: UInt64(settle * 1_000_000_000))
        let sent = PacedStream.sentAt
        let from = sent.compactMap { $0 }.min() ?? 0
        return Replay(rows: rows, sent: sent, marks: marks.filter { $0.at >= from && $0.mark.eventId == held.id }, vm: vm)
    }

    /// One JSONL row per input sent and per mark, on the process clock:
    /// `{t_ns, kind, event, path, id, p, observed, edge}` plus `offset_ms` and
    /// `late_ms` on inputs. `kind` is the mark's own name; `id` its basis;
    /// `observed` and `edge` are reference-date bit-pattern stamps or `-`.
    /// Receipt (`t_ns`), observation and chart edge stay separate.
    private func writeTrace(_ name: String, _ r: Replay) throws -> (url: URL, coverage: String) {
        var rows: [(UInt64, [String: Any])] = []
        let start = r.sent.compactMap { $0 }.min().map { $0 - UInt64(max(0, r.rows.first?.offsetMs ?? 0) * 1_000_000) } ?? 0
        var lateness: [Double] = []
        for (i, row) in r.rows.enumerated() {
            guard let at = r.sent[i] else { continue }
            let late = (Double(at) - Double(start)) / 1e6 - row.offsetMs
            lateness.append(late)
            rows.append((at, ["t_ns": at, "kind": "input.sent", "event": row.event, "path": row.event, "id": row.id,
                              "offset_ms": row.offsetMs, "late_ms": late, "verbatim": row.verbatim]))
        }
        for (mark, at) in r.marks {
            let chart = mark.name == .viewChartUpdated || mark.name == .modelChartAppended
            rows.append((at, ["t_ns": at, "kind": mark.name.rawValue, "event": mark.eventId, "path": mark.path,
                              "id": mark.basis, "p": mark.probability, "observed": mark.observed,
                              "edge": chart ? mark.stamp : "-"]))
        }
        let lines = try rows.sorted { $0.0 < $1.0 }.map {
            String(decoding: try JSONSerialization.data(withJSONObject: $0.1, options: [.sortedKeys]), as: UTF8.self)
        }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("10090-trace-\(name).jsonl")
        try Data((lines.joined(separator: "\n") + "\n").utf8).write(to: url)
        let sentCount = r.sent.compactMap { $0 }.count
        let ordered = zip(r.sent.compactMap { $0 }, r.sent.compactMap { $0 }.dropFirst()).allSatisfy { $0 <= $1 }
        let coverage = String(format: "rows=%d sent=%d verbatim=%d in_order=%@ max_late_ms=%.2f load=%@ trace=%@",
                              r.rows.count, sentCount, r.rows.filter(\.verbatim).count, ordered ? "yes" : "no",
                              lateness.max() ?? -1,
                              Self.loadAverage().map { String(format: "%.2f", $0) }.joined(separator: "/"), url.path)
        return (url, coverage)
    }

    /// The v3 preview path on the mounted page, from a recorded-format
    /// schedule: each preview is received, then adopted, then printed by the
    /// hero and chart under its own identity — a repeated value under a new
    /// sequence included. Another session's preview and a replay are received
    /// and never adopted. A newer commit outranks the held preview, and an
    /// expired one hands both surfaces back to committed truth. View marks
    /// are SwiftUI evaluations of what the hero and chart print, not paint.
    func testHostedPageMarksEachV3PreviewReceivedAdoptedAndPrintedUnderItsOwnIdentity() async throws {
        PacedStream.reset(quarter: false, base: Self.recentBase())
        let session = V3PageWire.nextSession(), other = V3PageWire.nextSession()
        func preview(_ seq: Int, _ p: Double, at: TimeInterval, base: Int = 20, ttl: Int = 60_000,
                     in s: String? = nil) -> String {
            let frame = #"{"event_id":4242,"p":\#(p),"p_away":\#(1 - p),"sport":"basketball_nba","status":"live","display_observed_at":"\#(Self.stamp(at, fractional: true))","preview":{"kind":"blend","epoch":2,"seq":\#(seq),"base_rev":\#(base),"ttl_ms":\#(ttl)}}"#
            return V3PageWire.preview(frame, eventId: 4242, session: s ?? session)
        }
        func id(_ s: String, _ seq: Int, _ base: Int = 20) -> String { "v3:1/\(V3PageWire.namespace)/\(s)/e2/s\(seq)/b\(base)" }
        let commit = #"{"event_id":4242,"p":0.62,"source":"polymarket","source_value":0.62,"updated_at":"\#(Self.stamp(1.5, fractional: true))","status":"live","rev":{"4242":21}}"#
        let rows = [
            ScheduledRow(offsetMs: 300, event: "preview_open_v3",
                         data: V3PageWire.open(4242, members: [4242], session: session), id: "open:\(session)"),
            ScheduledRow(offsetMs: 600, event: "preview_v3", data: preview(1, 0.70, at: 1.0), id: id(session, 1)),
            ScheduledRow(offsetMs: 900, event: "preview_v3", data: preview(2, 0.70, at: 1.25), id: id(session, 2)),
            ScheduledRow(offsetMs: 1200, event: "preview_v3", data: preview(3, 0.80, at: 1.3, in: other), id: id(other, 3)),
            ScheduledRow(offsetMs: 1500, event: "preview_v3", data: preview(1, 0.90, at: 1.4), id: id(session, 1)),
            ScheduledRow(offsetMs: 1800, event: "probability", data: commit, id: "rev:4242=21"),
            ScheduledRow(offsetMs: 2100, event: "preview_v3", data: preview(3, 0.75, at: 2.0, base: 21, ttl: 700),
                         id: id(session, 3, 21)),
        ]
        let r = try await replay(rows, held: try held(hosted: true, revision: #"{"4242":20}"#),
                                 history: try heldHistory(), now: PacedStream.base - 595, settle: 1.5)
        let (url, coverage) = try writeTrace("preview-v3", r)
        func of(_ name: LiveTimingSeam.Name) -> [(mark: LiveTimingSeam.Mark, at: UInt64)] {
            r.marks.filter { $0.mark.name == name }
        }
        func changes(_ marks: [(mark: LiveTimingSeam.Mark, at: UInt64)]) -> [String] {
            marks.map(\.mark.basis).reduce(into: []) { if $0.last != $1 { $0.append($1) } }
        }
        let s1 = id(session, 1), s2 = id(session, 2), s3 = id(session, 3, 21)
        XCTAssertEqual(of(.previewReceived).map(\.mark.basis), [s1, s2, id(other, 3), s1, s3],
                       "every decodable preview is received once, in order — refused ones too")
        XCTAssertEqual(of(.modelPreviewAdopted).map(\.mark.basis), [s1, s2, s3], "only the reader's own previews are adopted")
        XCTAssertEqual(of(.modelPreviewAdopted).map(\.mark.probability), ["0.7", "0.7", "0.75"])
        XCTAssertEqual(changes(of(.viewHeadlineUpdated)), [s1, s2, "rev:4242=21", s3, "rev:4242=21"],
                       "the hero prints each adopted preview, the outranking commit, and the commit again after expiry")
        XCTAssertEqual(changes(of(.viewChartUpdated)),
                       [s1, s2, "rev:4242=21", s3, "rev:4242=21"],
                       "the chart ends on each preview's projection, then on the committed point under its own commit")
        // Ordering: each preview's receipt, adoption and printing, in that order.
        var line = "SUBSECOND-10090 depth=view-input case=preview-v3 \(coverage)"
        for preview in [s1, s2, s3] {
            let row = try XCTUnwrap(rows.firstIndex { $0.id == preview }.flatMap { r.sent[$0] })
            let received = try XCTUnwrap(of(.previewReceived).first { $0.mark.basis == preview }?.at)
            let adopted = try XCTUnwrap(of(.modelPreviewAdopted).first { $0.mark.basis == preview }?.at)
            let headline = try XCTUnwrap(of(.viewHeadlineUpdated).first { $0.mark.basis == preview }?.at)
            let chart = try XCTUnwrap(of(.viewChartUpdated).first { $0.mark.basis == preview }?.at)
            XCTAssertTrue(row <= received && received <= adopted && adopted <= headline && adopted <= chart,
                          "\(preview): sent, received, adopted, then printed")
            line += String(format: " %@:sent_to_received_ms=%.2f,to_adopted_ms=%.2f,to_view_headline_ms=%.2f,to_view_chart_ms=%.2f",
                           String(preview.split(separator: "/").suffix(3).joined(separator: "/")),
                           (Double(received) - Double(row)) / 1e6, (Double(adopted) - Double(row)) / 1e6,
                           (Double(headline) - Double(row)) / 1e6, (Double(chart) - Double(row)) / 1e6)
        }
        print(line)
        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
    }

    /// The lab's recorded frames replayed through the mounted page in their
    /// recorded order and spacing. The embedded excerpt always runs; set
    /// `BL_10090_LAB_ROWS` (xcodebuild: `TEST_RUNNER_BL_10090_LAB_ROWS`) to a
    /// `reader.jsonl` to replay a whole arm through this same build, one arm
    /// per run (A/B alternated on one simulator). Every probability frame is
    /// received in file order and every newer revision is adopted once, in
    /// order; the hero's input reaches the last. The held page is the first
    /// probability frame's. View marks between frames closer than a display
    /// refresh may coalesce, so only the last is required.
    func testHostedPageReplaysTheLabsRecordedFramesInTheirRecordedOrderAndSpacing() async throws {
        let path = ProcessInfo.processInfo.environment["BL_10090_LAB_ROWS"]
        let text = try path.map { try String(contentsOfFile: $0, encoding: .utf8) } ?? Self.labExcerpt
        let parsed = Self.labRows(text, lead: 500)
        let first = try XCTUnwrap(parsed.rows.first { $0.event == "probability" }, "the capture has probability frames")
        if path == nil {
            XCTAssertEqual(parsed.rows.count, 4)
            XCTAssertEqual(parsed.rows.map(\.verbatim), [true, true, true, true], "the excerpt is sent byte for byte")
            for (row, offset) in zip(parsed.rows, [500, 500 + 6.69999998808, 500 + 22.5, 500 + 515.79999999702]) {
                XCTAssertEqual(row.offsetMs, offset, accuracy: 1e-6, "the recorded spacing is kept")
            }
        }
        PacedStream.reset(quarter: false, base: Self.recentBase())
        let (detail, history, now) = try labHeld(first)
        let r = try await replay(parsed.rows, held: detail, history: history, now: now, settle: 1)
        let (_, coverage) = try writeTrace(path == nil ? "lab-excerpt" : "lab-arm", r)
        let held = LiveTimingSeam.headlineBasis(of: detail)
        let received = r.marks.filter { $0.mark.name == .frameReceived }.map(\.mark.basis)
        let adopted = r.marks.filter { $0.mark.name == .modelHeadlineAdopted }.map(\.mark.basis)
        let headline = r.marks.filter { $0.mark.name == .viewHeadlineUpdated }.map(\.mark.basis)
        let probabilityRows = parsed.rows.filter { $0.event == "probability" }.map(\.id)
        XCTAssertEqual(received, probabilityRows, "every probability frame is received once, in file order")
        let newer = probabilityRows.filter { $0 != held }
        if path == nil { XCTAssertEqual(adopted, newer, "each newer revision is adopted once, in order") }
        XCTAssertEqual(headline.last, adopted.last, "the hero's input reaches the last adopted frame")
        print("SUBSECOND-10090 depth=view-input case=\(path == nil ? "lab-excerpt" : "lab-arm") source=\(path ?? "embedded")"
              + " skipped=\(parsed.skipped) backward=\(parsed.backward) received=\(received.count) adopted=\(adopted.count)"
              + " view_headline_marks=\(headline.count) \(coverage)")
    }

    // MARK: - Page

    @MainActor
    private final class Client: EventDetailProviding {
        struct Missing: Error {}
        let response: EventDetail
        let history: EventHistoryResponse?
        private(set) var reads = 0
        /// Diagnostics only: each `fetchEvent` entry on the process clock.
        private(set) var readStamps: [UInt64] = []
        init(_ response: EventDetail, history: EventHistoryResponse? = nil) {
            self.response = response; self.history = history
        }
        func fetchEvent(id: Int) async throws -> EventDetail {
            readStamps.append(DispatchTime.now().uptimeNanoseconds)
            reads += 1; return response
        }
        func fetchEventHistory(id: Int, hours: Int) async throws -> EventHistoryResponse {
            guard let history else { throw Missing() }
            return history
        }
        func fetchRelatedFutures(eventId: Int) async throws -> RelatedFuturesResponse { throw Missing() }
        func fetchTeamProgression(eventId: Int) async throws -> TeamProgressionResponse { throw Missing() }
        func fetchGameMarkets(eventId: Int) async throws -> GameMarketsResponse { throw Missing() }
        func fetchLineMovement(eventId: Int) async throws -> LineMovementResponse { throw Missing() }
    }

    private static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    /// The held page: a folded blend hero at revision 20, older than every quote.
    /// The hosted page also carries a tip-off, so its chart has a start.
    private func held(hosted: Bool = false, revision: String = #"{"4242":20,"999":5}"#) throws -> EventDetail {
        let tip = hosted ? #""commence_time":"\#(Self.stamp(-4200))","# : ""
        return try Self.decoder().decode(EventDetail.self, from: Data("""
        {"id":4242,"sport":"basketball_nba","home_team":"Celtics","away_team":"Knicks","status":"live",\(tip)
         "home_score":50,"away_score":48,
         "current_odds":{"home_probability":0.6,"away_probability":0.4},
         "hero_probability":0.6,"hero_probability_source":"blend",
         "hero_probability_observed_at":"\(Self.stamp(0))",
         "blend_fold_revision":\(revision),
         "win_probability_sources":{"polymarket":{"value":0.6,"updated_at":"\(Self.stamp(0))"}}}
        """.utf8))
    }

    /// The burst's held page: the phone's folded blend at the one row its frames
    /// write, rev 1439 at 99.1%, hosted with the same tip-off as the others.
    private func heldBeforeBurst() throws -> EventDetail {
        let id = Self.burstEvent
        let clock = Self.microClock(Self.burstHeldMicros)
        return try Self.decoder().decode(EventDetail.self, from: Data("""
        {"id":\(id),"sport":"basketball_nba","home_team":"Celtics","away_team":"Knicks","status":"live",
         "commence_time":"\(Self.stamp(-4200))","home_score":50,"away_score":48,
         "current_odds":{"home_probability":0.991,"away_probability":0.009},
         "hero_probability":0.991,"hero_probability_source":"blend",
         "hero_probability_observed_at":"\(clock)",
         "blend_fold_revision":{"\(id)":1439},
         "win_probability_sources":{"polymarket":{"value":0.991,"updated_at":"\(clock)"}}}
        """.utf8))
    }

    /// The history's readings before its last row (the held hero).
    nonisolated private static let heldHistoryLead: [Double] = [0.50, 0.54, 0.58]

    /// The hosted page's history: a blend line from tip-off that ends on the
    /// held hero, 60% at the held clock, so the chart draws before the burst and the
    /// page never falls through to the production history read.
    private func heldHistory(eventId: Int = 4242, end: Double = 0.60) throws -> EventHistoryResponse {
        let rows = Array(zip([-4200, -2400, -600, 0] as [TimeInterval], Self.heldHistoryLead + [end]))
        func points() -> String {
            rows.map { #"{"timestamp":"\#(Self.stamp($0.0))","home_probability":\#($0.1)}"# }
                .joined(separator: ",")
        }
        return try Self.decoder().decode(EventHistoryResponse.self, from: Data("""
        {"event_id":\(eventId),"home_team":"Celtics","away_team":"Knicks","status":"live",
         "history":[\(points())],"aggregate_line":[\(points())],
         "win_prob_history":{"polymarket":[\(points())]}}
        """.utf8))
    }

    private func waitUntil(_ seconds: TimeInterval, _ done: () -> Bool) async {
        let deadline = Date().addingTimeInterval(seconds)
        while !done(), Date() < deadline { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    /// The real page in a key window on the foreground-active scene, at phone
    /// width, so SwiftUI appears it and runs its own `.task` load. The
    /// `EventPublicationCaller4974Tests.MountedPage` pattern: no sceneless
    /// fallback. The test never forces a layout during the burst, so view
    /// updates happen on the run loop's own schedule.
    @MainActor
    private final class MountedPage {
        let window: UIWindow
        private let previousKeyWindow: UIWindow?

        init(_ vm: EventDetailViewModel, eventId: Int = 4242) async throws {
            let activeDeadline = CACurrentMediaTime() + 2
            let deadline = CACurrentMediaTime() + 10
            func activeScene() -> UIWindowScene? {
                UIApplication.shared.connectedScenes
                    .compactMap { $0 as? UIWindowScene }
                    .first { $0.activationState == .foregroundActive }
            }
            func usableScene() -> UIWindowScene? {
                let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
                return scenes.first { $0.activationState == .foregroundActive }
                    ?? scenes.first { $0.activationState == .foregroundInactive }
                    ?? scenes.first
            }
            while activeScene() == nil && CACurrentMediaTime() < activeDeadline {
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            while usableScene() == nil && CACurrentMediaTime() < deadline {
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            let scene = try XCTUnwrap(usableScene(), "the hosted page needs a foreground window scene")
            previousKeyWindow = scene.windows.first { $0.isKeyWindow }
            let page = NavigationStack { EventDetailView(eventId: eventId, viewModel: vm) }
                .environmentObject(PinManager())
                .environment(\.colorScheme, .light)
            let host = hostForMeasurement(page, at: .large)
            host.view.frame = CGRect(x: 0, y: 0, width: 390, height: 844)
            window = UIWindow(windowScene: scene)
            window.frame = host.view.frame
            window.rootViewController = host
            window.makeKeyAndVisible()
        }

        /// When the last `capture` finished drawing, on the process clock: the
        /// image's content is fixed here, after the wait and the draw, before its
        /// texts are collected and it is encoded and written.
        private(set) var drawnAt: UInt64 = 0

        /// The final page, taken after the measured burst: the frame one display
        /// tick after the forced commit. `layoutIfNeeded` forces the pending
        /// update; then, value-blind (no condition on the image, no loop, no
        /// retry), the commit's completion and ONE display-link tick; then the
        /// window is drawn as it stands. Drawing inside the forced update
        /// (`afterScreenUpdates: true`) could, under load, snapshot Charts'
        /// image-queue layers an update behind the tip layer — a picture the
        /// screen never showed (#740: `0.3253970462539013`). One tick can still
        /// be too few under load; that red is a result, not a reason to wait more.
        /// `atDraw` runs straight after the draw, so what the test reads beside
        /// the image is from the same moment.
        func capture<T>(to url: URL, atDraw: () -> T) async throws -> (image: UIImage, axTexts: [(String, CGRect)], atDraw: T) {
            window.layoutIfNeeded()
            await withCheckedContinuation { (committed: CheckedContinuation<Void, Never>) in
                CATransaction.begin()
                CATransaction.setCompletionBlock { committed.resume() }
                CATransaction.commit()
            }
            await DisplayTick.next()
            await DisplayTick.next()
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: false)
            }
            drawnAt = DispatchTime.now().uptimeNanoseconds
            let observed = atDraw()
            // Nothing else runs on the main actor before this walk, so the texts belong to the image.
            // The walk is the test's own work and long on a slow Mac: it stays out of the stamp.
            let axTexts = Self.collectAXTexts(in: window, window: window, scale: image.scale)
            try XCTUnwrap(image.pngData()).write(to: url)
            return (image, axTexts, observed)
        }

        private static func collectAXTexts(in root: NSObject, window: UIWindow, scale: CGFloat) -> [(String, CGRect)] {
            var out: [(String, CGRect)] = []
            var visited = Set<ObjectIdentifier>()
            var queue: [NSObject] = [root]
            while !queue.isEmpty {
                let current = queue.removeFirst()
                let oid = ObjectIdentifier(current)
                guard visited.insert(oid).inserted else { continue }
                let frameInWin = window.convert(current.accessibilityFrame, from: nil)
                let pxRect = CGRect(
                    x: frameInWin.minX * scale,
                    y: frameInWin.minY * scale,
                    width: frameInWin.width * scale,
                    height: frameInWin.height * scale
                )
                if let lbl = current.accessibilityLabel?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !lbl.isEmpty {
                    out.append((lbl, pxRect))
                }
                if let val = current.accessibilityValue?.trimmingCharacters(in: .whitespacesAndNewlines),
                   !val.isEmpty {
                    out.append((val, pxRect))
                }
                if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                    queue.append(contentsOf: elements)
                }
                let count = current.accessibilityElementCount()
                if count != NSNotFound, count > 0 {
                    for i in 0..<count {
                        if let child = current.accessibilityElement(at: i) as? NSObject {
                            queue.append(child)
                        }
                    }
                }
                if let view = current as? UIView {
                    queue.append(contentsOf: view.subviews)
                } else if let vc = current as? UIViewController {
                    queue.append(vc.view)
                }
            }
            return out
        }

        func close() {
            window.isHidden = true
            previousKeyWindow?.makeKey()
        }
    }

    /// One display-link tick, once: `next()` returns at the first callback.
    @MainActor
    private final class DisplayTick: NSObject {
        private var ticked: CheckedContinuation<Void, Never>?

        static func next() async {
            let tick = DisplayTick()
            await withCheckedContinuation { (ticked: CheckedContinuation<Void, Never>) in
                tick.ticked = ticked
                CADisplayLink(target: tick, selector: #selector(fire(_:))).add(to: .main, forMode: .common)
            }
        }

        @objc private func fire(_ link: CADisplayLink) {
            link.invalidate()
            ticked?.resume()
            ticked = nil
        }
    }

    // MARK: - Run

    private struct Run {
        let adopted: [(mark: LiveTimingSeam.Mark, at: UInt64)]
        let charted: [(mark: LiveTimingSeam.Mark, at: UInt64)]
        let viewHeadline: [(mark: LiveTimingSeam.Mark, at: UInt64)]
        let viewChart: [(mark: LiveTimingSeam.Mark, at: UInt64)]
        let emitted: [String: UInt64]
        let reads: Int
        let vm: EventDetailViewModel
    }

    private func run(quarter: Bool, hosted: Bool) async throws -> Run {
        diagnostics = Diagnostics()
        diagnostics.loadStart = Self.loadAverage()
        PacedStream.reset(quarter: quarter, base: hosted ? Self.recentBase() : Self.fixedBase)
        let base = PacedStream.base
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PacedStream.self]
        let session = URLSession(configuration: config)
        // Only the hosted page gets a successful history; the model cases keep
        // the original throwing one.
        let client = hosted ? Client(try held(hosted: true), history: try heldHistory()) : Client(try held())
        let vm = EventDetailViewModel(
            eventId: 4242, client: client,
            makeStreamHandle: { id in
                let t = try LiveEventStreamTransport(eventId: id, baseURL: "https://stub.invalid", session: session)
                t.connect()
                return t
            },
            now: { base - 595 },
            sleep: { _ in try? await Task.sleep(nanoseconds: 60_000_000_000) }
        )
        var page: MountedPage?
        if hosted {
            // The page's own `.task` loads it; the test does not call load().
            page = try await MountedPage(vm)
            await waitUntil(10) { vm.event != nil }
            XCTAssertNotNil(vm.event, "the mounted page ran its own load")
        } else {
            await vm.load()
        }
        defer { page?.close(); vm.stopRefresh() }

        // A periodic poll lands mid-burst, carrying the older held read.
        let poll = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 2_100_000_000)
            self.diagnostics.pollStart = DispatchTime.now().uptimeNanoseconds
            await vm.load()
            self.diagnostics.pollEnd = DispatchTime.now().uptimeNanoseconds
        }
        let doneMark: LiveTimingSeam.Name = hosted ? .viewHeadlineUpdated : .modelHeadlineAdopted
        await waitUntil(Double(Self.quotes) * Self.spacing + 3) {
            PacedStream.done && marks.filter { $0.mark.name == doneMark && $0.mark.basis.hasPrefix("rev:") }
                .count >= Self.quotes
        }
        await poll.value
        try? await Task.sleep(nanoseconds: 300_000_000)

        // Everything measured is already marked; the capture can't move it.
        let measured = marks.count
        if let page {
            XCTAssertNotNil(vm.history, "the hosted chart drew from the supplied history, not production")
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("native-10090-subsecond-hosted")
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let url = dir.appendingPathComponent("final-\(quarter ? "250ms" : "1s").png")
            _ = try await page.capture(to: url) {}
            print("SUBSECOND-10090 capture=\(url.path)")
        }
        marks = Array(marks.prefix(measured))
        diagnostics.reads = client.readStamps
        diagnostics.loadEnd = Self.loadAverage()

        return Run(
            adopted: marks.filter { $0.mark.name == .modelHeadlineAdopted },
            charted: marks.filter { $0.mark.name == .modelChartAppended },
            viewHeadline: marks.filter { $0.mark.name == .viewHeadlineUpdated },
            viewChart: marks.filter { $0.mark.name == .viewChartUpdated },
            emitted: PacedStream.emittedAt, reads: client.reads, vm: vm)
    }

    private var expected: [String] { (1...Self.quotes).map { "rev:4242=\(20 + $0);999=5" } }

    /// Emit → mark lags on one clock. A missing mark is simply absent here, so
    /// the count assertion beside it is what fails a dropped quote.
    private func lags(_ list: [(mark: LiveTimingSeam.Mark, at: UInt64)], basis: (LiveTimingSeam.Mark) -> String?,
                      emitted: [String: UInt64]) -> [Double] {
        list.compactMap { m in basis(m.mark).flatMap { emitted[$0] }.map { Double(m.at &- $0) / 1e6 } }
    }

    private func summary(_ name: String, _ lags: [Double]) -> String {
        let sorted = lags.sorted()
        guard let first = sorted.first, let last = sorted.last else { return "\(name) n=0" }
        return String(format: "%@ n=%d min=%.2f p50=%.2f max=%.2f", name, sorted.count, first,
                      sorted[sorted.count / 2], last)
    }

    // MARK: - Diagnostics (461be90b1c red; lane1 C1–C7)

    /// What a run records beside its marks, for the appended diagnostics only.
    /// Nothing here is asserted on. `anchorWall` and `anchorUptime` are one
    /// paired sample, taken as the run starts: the only bridge from the process
    /// clock to the wall clock the app's log lines and Spotlight's `viewedAt` use.
    private struct Diagnostics {
        var anchorWall = Date()
        var anchorUptime = DispatchTime.now().uptimeNanoseconds
        var loadStart: [Double] = []
        var loadEnd: [Double] = []
        var reads: [UInt64] = []
        var pollStart: UInt64?
        var pollEnd: UInt64?
    }

    private var diagnostics = Diagnostics()

    /// The host's 1, 5 and 15 minute load averages (the simulator shares the
    /// Mac's kernel), or none when the call fails.
    nonisolated private static func loadAverage() -> [Double] {
        var load = [Double](repeating: 0, count: 3)
        return getloadavg(&load, 3) == 3 ? load : []
    }

    /// The fields appended after `reads=N`. Every time is the process clock in
    /// ms, offset from the first fold's emit, so the quote that stalled and what
    /// ran beside it read on one timeline. Each per-quote list has 16 slots,
    /// slot i for `rev:4242=<20+i>`; a missing emit or mark prints `-`, so a gap
    /// never shifts the slots after it.
    ///
    /// Spotlight is read, never driven: no bind, refresh or recordViewed. Its
    /// `viewedAt` is when `recordViewed` ran; the CoreSpotlight writes run later,
    /// in the queued main-actor sync pass, which is not stamped here, so a sync
    /// stall would land after the `viewedAt` printed, not at it.
    private func diagnosticFields(_ r: Run, headline: [(mark: LiveTimingSeam.Mark, at: UInt64)]? = nil,
                                  chart: [(mark: LiveTimingSeam.Mark, at: UInt64)]? = nil,
                                  stampToBasis: [String: String] = [:]) -> String {
        let d = diagnostics
        let origin = r.emitted[expected[0]]
        func ms(_ at: UInt64?) -> String {
            guard let at, let origin else { return "-" }
            return String(format: "%.2f", Double(Int64(bitPattern: at &- origin)) / 1e6)
        }
        func byQuote(_ list: [(mark: LiveTimingSeam.Mark, at: UInt64)], _ basis: (LiveTimingSeam.Mark) -> String?) -> String {
            "[" + expected.map { b in
                guard let e = r.emitted[b], let m = list.first(where: { basis($0.mark) == b }) else { return "-" }
                return String(format: "%.2f", Double(Int64(bitPattern: m.at &- e)) / 1e6)
            }.joined(separator: ",") + "]"
        }
        func load(_ l: [Double]) -> String {
            l.isEmpty ? "-" : l.map { String(format: "%.2f", $0) }.joined(separator: "/")
        }
        // The wall clock at an uptime stamp, and back, through the one anchor.
        func wall(_ at: UInt64) -> Date {
            d.anchorWall.addingTimeInterval(Double(Int64(bitPattern: at &- d.anchorUptime)) / 1e9)
        }
        func uptime(_ date: Date) -> UInt64 {
            UInt64(bitPattern: Int64(bitPattern: d.anchorUptime) + Int64(date.timeIntervalSince(d.anchorWall) * 1e9))
        }

        var fields = "emit_ms=[" + expected.map { ms(r.emitted[$0]) }.joined(separator: ",") + "]"
        fields += " model_lag_ms=" + byQuote(r.adopted, { $0.basis })
        if let headline { fields += " view_headline_lag_ms=" + byQuote(headline, { $0.basis }) }
        if let chart { fields += " view_chart_lag_ms=" + byQuote(chart, { stampToBasis[$0.stamp] }) }
        fields += " resync_ms=" + ms(PacedStream.resyncEmittedAt)
        fields += " reads_ms=[" + d.reads.map { ms($0) }.joined(separator: ",") + "]"
        fields += " poll_ms=" + ms(d.pollStart) + "/" + ms(d.pollEnd)

        let index = SpotlightIndex10874.shared
        let readAt = Date()
        let viewed = index.entries.compactMap { e -> (SpotlightEntry10874, Date)? in
            guard let at = e.viewedAt, at >= d.anchorWall, at <= readAt else { return nil }
            return (e, at)
        }.sorted { $0.1 < $1.1 }
        fields += " spotlight_scope=" + (index.scope == nil ? "unbound" : "bound")
        fields += " spotlight_window_ms=" + ms(d.anchorUptime) + "/" + ms(uptime(readAt))
        let recorded: [String] = viewed.map { entry, at in
            "\(entry.subject.kind.rawValue):\(entry.subject.id)@" + ms(uptime(at))
        }
        fields += " spotlight_recorded_viewed_ms=" + (recorded.isEmpty ? "none" : "[" + recorded.joined(separator: ",") + "]")

        fields += " loadavg_start=" + load(d.loadStart) + " loadavg_end=" + load(d.loadEnd)
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        fields += " wall_at_first_emit=" + (origin.map { iso.string(from: wall($0)) } ?? "-")
        return fields
    }

    private func assertModel(_ r: Run, quarter: Bool) -> [Double] {
        XCTAssertEqual(r.adopted.map(\.mark.basis), expected,
                       "every changed quote is adopted once, in revision order, and nothing rolls it back")
        XCTAssertEqual(r.adopted.map(\.mark.path), Array(repeating: "folded", count: Self.quotes))
        XCTAssertEqual(r.charted.map(\.mark.basis), expected, "every adopted quote also gets its own chart point")
        XCTAssertEqual(r.vm.event?.currentOdds?.homeProbability ?? -1, Self.probability(Self.quotes), accuracy: 1e-9)
        XCTAssertEqual(r.vm.liveBlend.last?.homeProbability ?? -1, Self.probability(Self.quotes), accuracy: 1e-9,
                       "the chart edge agrees with the headline")
        XCTAssertGreaterThanOrEqual(r.reads, 2, "the page was read again mid-burst and did not roll back")
        let lags = lags(r.adopted, basis: { $0.basis }, emitted: r.emitted)
        XCTAssertEqual(lags.count, Self.quotes)
        return lags
    }

    // MARK: - Model cases

    private func modelCase(quarter: Bool) async throws {
        let r = try await run(quarter: quarter, hosted: false)
        let lags = assertModel(r, quarter: quarter)
        let line = "SUBSECOND-10090 depth=model clocks=\(quarter ? "250ms" : "1s") "
            + summary("emit_to_model_ms", lags) + " spacing_ms=250 reads=\(r.reads)"
            + " \(diagnosticFields(r))"
        print(line)
        XCTAssertLessThan(lags.max() ?? .infinity, Self.spacing * 1000,
                          "a quote was still unadopted when the next one was sent: \(line)")
    }

    /// The retained control: whole-second observation clocks.
    func testFourQuotesASecondEachReachTheHeadlineAndChartBeforeTheNextArrives() async throws {
        try await modelCase(quarter: false)
    }

    func testQuarterSecondObservationClocksEachGetTheirOwnHeadlineAndChartPoint() async throws {
        try await modelCase(quarter: true)
    }

    // MARK: - Hosted cases

    private func hostedCase(quarter: Bool) async throws {
        let r = try await run(quarter: quarter, hosted: true)
        let modelLags = assertModel(r, quarter: quarter)

        // The hero's input: one view mark per quote, in revision order.
        let headline = r.viewHeadline.filter { $0.mark.basis.hasPrefix("rev:") }
        XCTAssertEqual(headline.map(\.mark.basis), expected,
                       "every adopted quote reaches the hero's input once, in order")
        // The chart's input: one new edge per quote, the edges the model appended.
        let stampToBasis = Dictionary(r.charted.map { ($0.mark.stamp, $0.mark.basis) }, uniquingKeysWith: { a, _ in a })
        // #10090 — before the first appended frame passes the read's edge the
        // chart draws the read's own end, a `served:` mark. Only those may lead.
        let served = r.viewChart.prefix { $0.mark.basis.hasPrefix("served:") }
        XCTAssertTrue(served.allSatisfy { stampToBasis[$0.mark.stamp] == nil },
                      "a served chart end is the read's point, not an appended one")
        let appended = Array(r.viewChart.dropFirst(served.count))
        XCTAssertEqual(appended.map { stampToBasis[$0.mark.stamp] ?? "unmatched:\($0.mark.stamp)" }, expected,
                       "every appended point reaches the chart's input once, in order")

        let headLags = lags(headline, basis: { $0.basis }, emitted: r.emitted)
        let chartLags = lags(r.viewChart, basis: { stampToBasis[$0.stamp] }, emitted: r.emitted)
        XCTAssertEqual(headLags.count, Self.quotes)
        XCTAssertEqual(chartLags.count, Self.quotes)
        let line = "SUBSECOND-10090 depth=view-input clocks=\(quarter ? "250ms" : "1s") width=390 "
            + summary("emit_to_model_ms", modelLags) + " "
            + summary("emit_to_view_headline_ms", headLags) + " "
            + summary("emit_to_view_chart_ms", chartLags)
            + " view_headline_marks=\(r.viewHeadline.count) view_chart_marks=\(r.viewChart.count) reads=\(r.reads)"
            + " \(diagnosticFields(r, headline: headline, chart: r.viewChart, stampToBasis: stampToBasis))"
        print(line)
        XCTAssertLessThan(max(headLags.max() ?? .infinity, chartLags.max() ?? .infinity), Self.spacing * 1000,
                          "a quote had not reached the view's inputs when the next one was sent: \(line)")
    }

    func testHostedPageHandsEveryWholeSecondQuoteToTheHeroAndChartInOrder() async throws {
        try await hostedCase(quarter: false)
    }

    func testHostedPageHandsEveryQuarterSecondQuoteToTheHeroAndChartInOrder() async throws {
        try await hostedCase(quarter: true)
    }

    // MARK: - Burst case

    /// The phone's nine frames arrive in ONE chunk on the hosted page. Every one
    /// is decoded, adopted and charted, in revision order, and the poll after it
    /// rolls nothing back. Lags are read from the moment the chunk was handed to
    /// URLSession, on the same process clock.
    ///
    /// The display is read from the page as drawn, captured within a second of
    /// the chunk and before the poll (`burstCase`): the hero prints the pair the
    /// last frame's 99.5% renders to, and the chart line ends there. The saved
    /// values alternate 99.5 / 99.55% and share one rounded headline, so an
    /// unchanged display need not produce a new view callback; the view marks
    /// are printed, not required (SwiftUI can skip the last `onChange`). The
    /// held 99.1% prints the same `<1%` / `>99%` pair and ends the line inside
    /// the same tolerance, so this display check cannot tell the last frame from
    /// the held page. This case proves drain, order, history and a correct final
    /// display; the companion below proves a visibly different last frame is
    /// drawn.
    nonisolated private static func heroShows(_ expectedLabel: String, in hero: [String]) -> Bool {
        let joined = hero.joined(separator: "\n")
        if joined.contains(expectedLabel) {
            return true
        }
        if expectedLabel.hasSuffix("%") {
            let numeric = String(expectedLabel.dropLast())
            if joined.contains("\(numeric) percent") {
                return true
            }
        }
        return false
    }

    func testHostedPageDrainsThePhonesNineFrameBurstToTheLatestHeadlineAndChart() async throws {
        try await burstCase(final: nil) { image, axTexts, event in
            let drawn = try Self.readDrawn(image, texts: axTexts, expected: Self.burstWindow, final: 0.995)
            let labels = try XCTUnwrap(event.map(LivePriceActivity.displayedLabels(in:)))
            let (home, away) = try (XCTUnwrap(labels.home), XCTUnwrap(labels.away))
            print("SUBSECOND-10090 drawn=burst-final-saved \(drawn.ends) labels=\(away)|\(home) hero=\(drawn.hero.joined(separator: "|")) \(drawn.detail)")
            XCTAssertTrue(Self.heroShows(home, in: drawn.hero) && Self.heroShows(away, in: drawn.hero),
                          "the hero prints the last frame's pair \(away) / \(home): \(drawn.hero)")
            if let end = Self.passingEnd(drawn) {
                XCTAssertEqual(end.bottom, 0.995, accuracy: 0.04,
                               "the chart line is drawn to the last frame's 99.5%")
            }
        }
    }

    /// Runs the saved burst. `final` replaces the last frame's `p` (nil = the
    /// saved bytes). The page is captured as soon as the model has adopted the
    /// last frame, and it must be drawn within a second of the chunk reaching
    /// URLSession. That second is the app's: the test's own share, what the same
    /// capture costs on this machine once the page is quiet, is measured at the
    /// end and taken off. The capture does not wait for the view marks, and the
    /// poll starts only after it. `drawn` reads the capture, with the event the
    /// model held when it was taken.
    private func burstCase(final: String?, drawn: (UIImage, [(String, CGRect)], EventDetail?) throws -> Void) async throws {
        PacedStream.reset(quarter: false, base: Self.recentBase(), burst: true, burstFinal: final)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PacedStream.self]
        let session = URLSession(configuration: config)
        let base = PacedStream.base
        let client = Client(try heldBeforeBurst(), history: try heldHistory(eventId: Self.burstEvent, end: 0.991))
        let vm = EventDetailViewModel(
            eventId: Self.burstEvent, client: client,
            makeStreamHandle: { id in
                let t = try LiveEventStreamTransport(eventId: id, baseURL: "https://stub.invalid", session: session)
                t.connect()
                return t
            },
            now: { base - 595 },
            sleep: { _ in try? await Task.sleep(nanoseconds: 60_000_000_000) }
        )
        let page = try await MountedPage(vm, eventId: Self.burstEvent)
        defer { page.close(); vm.stopRefresh() }
        await waitUntil(10) { vm.event != nil }
        XCTAssertNotNil(vm.event, "the mounted page ran its own load")
        let loadReads = client.reads

        let last = Self.burstBasis(Self.burstFrames.count - 1)
        await waitUntil(Self.burstAfter + 20) {
            PacedStream.done
                && marks.contains { $0.mark.name == .modelHeadlineAdopted && $0.mark.basis == last }
                && marks.contains { $0.mark.name == .modelChartAppended && $0.mark.basis == last }
        }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("native-10090-subsecond-hosted")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent("final-burst-\(final ?? "saved").png")
        let captureStart = DispatchTime.now().uptimeNanoseconds
        // The reads and the held event are taken at the draw, after the wait.
        let (image, axTexts, (readsBefore, heldAtCapture)) = try await page.capture(to: url) { (client.reads, vm.event) }
        let writtenAt = DispatchTime.now().uptimeNanoseconds
        let drawnAt = page.drawnAt
        // The pixels go into the result bundle whatever happens (665 review R8):
        // the temp PNG dies with the simulator's app container.
        let attachment = XCTAttachment(image: image)
        attachment.name = "SUBSECOND-10090 final-burst-\(final ?? "saved")"
        attachment.lifetime = .keepAlways
        add(attachment)
        let chunkAt = try XCTUnwrap(PacedStream.emittedAt[last], "the burst was never handed to URLSession")
        // The deadline reads the moment the page was drawn; encoding and writing
        // the PNG afterwards is the test's own cost and is printed beside it.
        let capturedMs = Double(drawnAt &- chunkAt) / 1e6
        print(String(format: "SUBSECOND-10090 drawn=burst-final-%@ chunk_to_capture_start_ms=%.2f chunk_to_capture_ms=%.2f chunk_to_png_written_ms=%.2f reads_at_capture=%d capture=%@",
                     final ?? "saved", Double(captureStart &- chunkAt) / 1e6, capturedMs,
                     Double(writtenAt &- chunkAt) / 1e6, readsBefore, url.path))
        XCTAssertTrue(chunkAt < captureStart && captureStart <= drawnAt && drawnAt <= writtenAt,
                      "the capture stamps are ordered after the chunk")
        XCTAssertEqual(readsBefore, loadReads, "captured before the poll: the poll did not make it visible")
        try drawn(image, axTexts, heldAtCapture)

        // The paced cases' poll, carrying the held read. It comes after the capture:
        // it checks nothing rolls back, it does not load the drain.
        await vm.load()
        try? await Task.sleep(nanoseconds: 300_000_000)
        XCTAssertNotNil(vm.history, "the hosted chart drew from the supplied history, not production")

        let expected = Self.burstFrames.indices.map(Self.burstBasis)
        let received = marks.filter { $0.mark.name == .frameReceived && $0.mark.basis.hasPrefix("rev:") }
        let adopted = marks.filter { $0.mark.name == .modelHeadlineAdopted && $0.mark.basis.hasPrefix("rev:") }
        let charted = marks.filter { $0.mark.name == .modelChartAppended }
        XCTAssertEqual(received.map(\.mark.basis), expected, "every frame is decoded once, in order")
        XCTAssertEqual(adopted.map(\.mark.basis), expected, "every frame is adopted once, in revision order")
        XCTAssertEqual(adopted.map(\.mark.path), Array(repeating: "stream", count: expected.count))
        XCTAssertEqual(charted.map(\.mark.basis), expected, "every adopted frame gets its own chart point")
        let latest = Double(final ?? Self.burstFrames[Self.burstFrames.count - 1].p) ?? -2
        XCTAssertEqual(vm.event?.currentOdds?.homeProbability ?? -1, latest, accuracy: 1e-9)
        XCTAssertEqual(vm.liveBlend.last?.homeProbability ?? -1, latest, accuracy: 1e-9,
                       "the chart edge agrees with the headline")
        XCTAssertGreaterThanOrEqual(client.reads, 2, "the page was read again and did not roll back")

        let viewHeadline = marks.filter { $0.mark.name == .viewHeadlineUpdated && $0.mark.basis.hasPrefix("rev:") }
        let lastStamp = charted.last?.mark.stamp
        let viewChart = marks.filter { $0.mark.name == .viewChartUpdated }
        func ms(_ at: UInt64?) -> Double { at.map { Double($0 &- chunkAt) / 1e6 } ?? .infinity }
        let latestHeadline = ms(viewHeadline.first { $0.mark.basis == last }?.at)
        let latestChart = ms(viewChart.first { $0.mark.stamp == lastStamp }?.at)
        let line = String(
            format: "SUBSECOND-10090 depth=\(final == nil ? "burst" : "burst-final-\(final!)") frames=%d bytes=%d chunk_to_first_received_ms=%.2f "
                + "chunk_to_last_received_ms=%.2f received_spread_ms=%.2f chunk_to_model_latest_ms=%.2f "
                + "chunk_to_view_headline_latest_ms=%.2f chunk_to_view_chart_latest_ms=%.2f "
                + "view_headline_marks=%d view_chart_marks=%d view_hook_latest=%@ reads=%d view_headline_revs=%@",
            received.count, Self.burstChunk(final: final).count, ms(received.first?.at), ms(received.last?.at),
            ms(received.last?.at) - ms(received.first?.at), ms(adopted.last?.at),
            latestHeadline, latestChart, viewHeadline.count, viewChart.count,
            latestHeadline.isFinite && latestChart.isFinite ? "present" : "missed", client.reads,
            viewHeadline.map { String($0.mark.basis.split(separator: "=").last ?? "?") }.joined(separator: ","))
        // The drawn page above is the display check; the view marks are hooks,
        // printed beside it (a missed last callback reads `inf`), not required.
        print(line)

        // The time limit. Nothing is left to deliver now, so this second capture
        // costs only what the test itself adds on this machine: the wait for two
        // display ticks and the drawing.
        let quietStart = DispatchTime.now().uptimeNanoseconds
        _ = try await page.capture(to: dir.appendingPathComponent("quiet-burst-\(final ?? "saved").png")) {}
        let quietMs = Double(page.drawnAt &- quietStart) / 1e6
        print(String(format: "SUBSECOND-10090 quiet_capture_ms=%.2f", quietMs))
        XCTAssertLessThan(ms(adopted.last?.at), 1000, "the last frame was adopted a second or more after the chunk: \(line)")
        XCTAssertLessThan(capturedMs - quietMs, 1000,
                          "the app needed a second or more to draw the last frame (\(capturedMs) ms, of which the capture itself \(quietMs) ms)")
    }

    /// Companion control: the saved burst with only its last `p` moved to 60%,
    /// far from the 99.5% the eight before it share, so the DRAWN page shows
    /// which frame it settled on. The hero's printed numbers and the chart
    /// line's drawn end are read from a capture taken within a second of the
    /// chunk and before the poll (`burstCase`). The view marks are the hook this
    /// control checks, so they are printed, not required.
    func testHostedPageDrawsTheBurstsChangedLastFrameInTheHeroAndAtTheChartEnd() async throws {
        try await burstCase(final: "0.6") { image, axTexts, _ in
            let drawn = try Self.readDrawn(image, texts: axTexts, expected: Self.burstWindow, final: 0.6)
            print("SUBSECOND-10090 drawn=burst-final-0.6 \(drawn.ends) hero=\(drawn.hero.joined(separator: "|")) \(drawn.detail)")
            // #10090 item 39: the hero prints tenths.
            XCTAssertTrue(Self.heroShows("60.0%", in: drawn.hero) && Self.heroShows("40.0%", in: drawn.hero),
                          "the hero prints the last frame: \(drawn.hero)")
            if let end = Self.passingEnd(drawn) {
                XCTAssertEqual(end.bottom, 0.60, accuracy: 0.04,
                               "the chart line is drawn to the last frame's 60%, not held at the one before it")
            }
        }
    }

    // MARK: - Drawn-page reader (#10090 line 665; lane1b review R1–R8)

    /// The plot window the burst's chart shows. Pinned from the fixture, never
    /// derived from the model under test (R4);
    /// `testTheBurstFixturePinsItsPlotWindowAt40To100` proves the axis rule gives
    /// exactly this window for both burst cases.
    nonisolated static let burstWindow = ChartProbabilityAxis9483.Window(
        lowerPercent: 40, upperPercent: 100, tickPercents: [40, 50, 60, 70, 80, 90, 100])

    /// One text Vision read in the chart's left gutter, below its header, at its
    /// box's vertical middle in image pixels.
    nonisolated struct GutterText: Equatable {
        let text: String
        let y: CGFloat
        /// The leading `^\d{1,3}%` number as an axis label prints it ("50%" for
        /// "50% /", which the line can touch), or nil when the text is no label.
        var label: String? {
            text.range(of: #"^\d{1,3}%"#, options: .regularExpression)
                .flatMap { Int(text[$0].dropLast()) }.map { "\($0)%" }
        }
    }

    /// The gutter's labels matched, in order, to one window's ticks and fitted to
    /// a straight line of y against tick percent (R1–R3, R6).
    nonisolated struct AxisFit {
        nonisolated enum Status: Equatable {
            /// Fills the tick at `percent`, `residual` px from the fitted line.
            case matched(percent: Int, residual: CGFloat)
            /// Fits no tick and sits inside the matched span: the fit fails.
            case inside
            /// Fits no tick, above or below the matched span: printed only.
            case outside
            /// Below the fitted floor plus half a step: not the axis, printed only.
            case excluded
        }

        let window: ChartProbabilityAxis9483.Window
        /// Every axis-label text in the gutter, top to bottom, with its status.
        let labels: [(text: GutterText, status: Status)]
        /// y = intercept + slope × percent, in image pixels; nil below two matches.
        let line: (intercept: CGFloat, slope: CGFloat)?
        /// Why the fit does not pass, or nil when it passes.
        let failure: String?

        /// The fitted y of the window's lower bound: the plot's floor (R6).
        var floorY: CGFloat? { line.map { $0.intercept + $0.slope * CGFloat(window.lowerPercent) } }

        /// The probability the fitted axis puts at `y`.
        func probability(_ y: Int) -> Double? {
            line.map { Double((CGFloat(y) - $0.intercept) / $0.slope) / 100 }
        }
    }

    /// Matches the gutter top to bottom, keeping order, against `window`'s ticks
    /// as the chart prints them (R2): on a two-sided axis the 40 tick prints the
    /// away side's "60%", and only the 40 slot takes it. The longest such
    /// matching wins; a tie keeps the higher text. The fit passes only with at
    /// least 3 labels spanning at least 20 points, every one within 2 pt of the
    /// least-squares line, and no unmatched label inside their span (R3). Nothing
    /// is dropped and refitted (R5).
    nonisolated static func axisFit(gutter: [GutterText], expected window: ChartProbabilityAxis9483.Window,
                                    scale: CGFloat) -> AxisFit {
        let slots = window.ticks.reversed().map {
            (percent: Int(($0 * 100).rounded()), text: ChartProbabilityAxis9483.tick($0, sides: .homeAndAway).text)
        }
        let texts = gutter.filter { $0.label != nil }.sorted { $0.y < $1.y }
        let (n, m) = (texts.count, slots.count)
        var best = Array(repeating: Array(repeating: 0, count: m + 1), count: n + 1)
        for i in stride(from: n - 1, through: 0, by: -1) {
            for j in stride(from: m - 1, through: 0, by: -1) {
                best[i][j] = max(best[i + 1][j], best[i][j + 1],
                                 texts[i].label == slots[j].text ? best[i + 1][j + 1] + 1 : 0)
            }
        }
        var percent = [Int?](repeating: nil, count: n)
        var (i, j) = (0, 0)
        while i < n && j < m {
            if texts[i].label == slots[j].text && best[i][j] == best[i + 1][j + 1] + 1 {
                percent[i] = slots[j].percent
                (i, j) = (i + 1, j + 1)
            } else if best[i][j + 1] == best[i][j] {
                j += 1
            } else {
                i += 1
            }
        }

        let points = texts.indices.compactMap { k in percent[k].map { (x: CGFloat($0), y: texts[k].y) } }
        var line: (intercept: CGFloat, slope: CGFloat)?
        if points.count >= 2 {
            let count = CGFloat(points.count)
            let (mx, my) = (points.map(\.x).reduce(0, +) / count, points.map(\.y).reduce(0, +) / count)
            let sxx = points.map { ($0.x - mx) * ($0.x - mx) }.reduce(0, +)
            if sxx > 0 {
                let slope = points.map { ($0.x - mx) * ($0.y - my) }.reduce(0, +) / sxx
                line = (my - slope * mx, slope)
            }
        }

        let step = CGFloat(window.tickPercents.count > 1 ? window.tickPercents[1] - window.tickPercents[0]
                                                         : window.upperPercent - window.lowerPercent)
        let limit = line.map { $0.intercept + $0.slope * CGFloat(window.lowerPercent) + abs($0.slope) * step / 2 }
            ?? .infinity
        let matchedYs = texts.indices.filter { percent[$0] != nil }.map { texts[$0].y }
        let span = (matchedYs.min() ?? 0, matchedYs.max() ?? 0)
        let labels: [(text: GutterText, status: AxisFit.Status)] = texts.indices.map { k in
            let t = texts[k]
            if let p = percent[k] {
                let residual = line.map { t.y - ($0.intercept + $0.slope * CGFloat(p)) } ?? 0
                return (t, .matched(percent: p, residual: residual))
            }
            if t.y > limit { return (t, .excluded) }
            return (t, t.y > span.0 && t.y < span.1 ? .inside : .outside)
        }

        let matched = percent.compactMap { $0 }
        let worst = labels.compactMap { l -> (String, CGFloat)? in
            if case let .matched(_, r) = l.status { return (l.text.text, abs(r)) }
            return nil
        }.max { $0.1 < $1.1 }
        let failure: String?
        if matched.count < 3 {
            failure = "\(matched.count) labels match the window's ticks; at least 3 are needed"
        } else if (matched.max() ?? 0) - (matched.min() ?? 0) < 20 {
            failure = "the matched labels span \((matched.max() ?? 0) - (matched.min() ?? 0)) points; at least 20 are needed"
        } else if (line?.slope ?? 0) >= 0 {
            failure = "the matched labels do not fall down the gutter"
        } else if let worst, worst.1 > 2 * scale {
            failure = String(format: "label %@ is %.1f px off the axis line (limit %.1f px)", worst.0, worst.1, 2 * scale)
        } else if let stray = labels.first(where: { $0.status == .inside }) {
            failure = "label \(stray.text.text) fits no tick inside the matched span"
        } else {
            failure = nil
        }
        return AxisFit(window: window, labels: labels, line: line, failure: failure)
    }

    /// The rightmost drawn column of the line within `rows`, and its first and
    /// last line pixel. A line pixel is saturated or dark: not the white plot,
    /// the grey grid or the pale area fill. Every burst point is seconds apart on
    /// an hour-wide axis, so the line's end is one column.
    nonisolated static func readInk(_ cg: CGImage, rows: ClosedRange<Int>, scale: CGFloat) -> (x: Int, first: Int, last: Int)? {
        let (w, h) = (cg.width, cg.height)
        let rows = rows.clamped(to: 0 ... h - 1)
        var bytes = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &bytes, width: w, height: h, bitsPerComponent: 8,
                                  bytesPerRow: w * 4, space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(cg, in: CGRect(x: 0, y: 0, width: w, height: h))
        func line(_ x: Int, _ y: Int) -> Bool {
            let i = (y * w + x) * 4
            let (r, g, b) = (Int(bytes[i]), Int(bytes[i + 1]), Int(bytes[i + 2]))
            return max(r, g, b) - min(r, g, b) > 60 || max(r, g, b) < 110
        }
        guard let right = stride(from: w - 1, through: w / 2, by: -1).first(where: { x in
            rows.filter { line(x, $0) }.count >= 2
        }) else { return nil }
        let band = max(w / 2, right - Int(scale) * 2) ... right
        let ys = rows.filter { y in band.contains { line($0, y) } }
        guard let first = ys.first, let last = ys.last else { return nil }
        return (right, first, last)
    }

    nonisolated struct PlotRead {
        let fit: AxisFit
        /// The window `.full` fit, made only when the expected window's fails (R5).
        let fullFit: AxisFit?
        /// `STALE-AXIS: …` or `AXIS-UNREADABLE (reader): …`; nil when the fit passed.
        let failure: String?
        /// Raw line pixels. On a failed axis the rows run from the first label to
        /// the last one read, and the pixels are printed, never converted.
        let ink: (x: Int, first: Int, last: Int)?
        /// The line's ends as probabilities, read only from a fit that passed.
        let end: (top: Double, bottom: Double)?
    }

    /// The axis check, then the line's ends on the fitted scale. A gutter that
    /// fails the expected window but fits `.full` is a stale axis (product or
    /// capture snapshot); anything else is a reader failure. Both fail the case;
    /// neither is retried, skipped or read on another scale (R5).
    nonisolated static func readPlot(gutter: [GutterText], image cg: CGImage,
                                     expected: ChartProbabilityAxis9483.Window, scale: CGFloat) throws -> PlotRead {
        let fit = axisFit(gutter: gutter, expected: expected, scale: scale)
        let labelYs = gutter.filter { $0.label != nil }.map(\.y)
        guard fit.failure == nil, let floorY = fit.floorY,
              let top = fit.labels.first(where: { if case .matched = $0.status { return true }; return false })
        else {
            let full = axisFit(gutter: gutter, expected: ChartProbabilityAxis9483.full, scale: scale)
            let failure = full.failure == nil
                ? "STALE-AXIS: drawn labels are the full window, model holds \(expected.lowerPercent)–\(expected.upperPercent) (product or capture snapshot; not a reader miss)"
                : "AXIS-UNREADABLE (reader): \(fit.failure ?? "no axis line")"
            var raw: (x: Int, first: Int, last: Int)?
            if let lo = labelYs.min(), let hi = labelYs.max() {
                raw = readInk(cg, rows: max(0, Int(lo) - 6) ... max(0, Int(lo) - 6, Int(hi)), scale: scale)
            }
            return PlotRead(fit: fit, fullFit: full, failure: failure, ink: raw, end: nil)
        }
        let ink = try XCTUnwrap(readInk(cg, rows: max(0, Int(top.text.y) - 6) ... max(0, Int(top.text.y) - 6, Int(floorY)),
                                        scale: scale), "a drawn line in the plot")
        let end = try (top: XCTUnwrap(fit.probability(ink.first)), bottom: XCTUnwrap(fit.probability(ink.last)))
        return PlotRead(fit: fit, fullFit: nil, failure: nil, ink: ink, end: end)
    }

    nonisolated struct Drawn {
        let hero: [String]
        let plot: PlotRead
        /// The durable record (R7): the whole gutter as text@y with each label's
        /// slot and residual, the class, the expected window, the raw ink and the
        /// image size. A recurrence is decided from this line alone.
        let detail: String

        var ends: String {
            plot.end.map { String(format: "end_top_p=%.3f end_bottom_p=%.3f", $0.top, $0.bottom) }
                ?? "end_top_p=none end_bottom_p=none"
        }
    }

    /// The line's ends when the axis passed. A failed axis fails the case with its
    /// class and the full record, and no end is asserted from it.
    nonisolated private static func passingEnd(_ drawn: Drawn, file: StaticString = #filePath,
                                               line: UInt = #line) -> (top: Double, bottom: Double)? {
        guard let failure = drawn.plot.failure else { return drawn.plot.end }
        XCTFail("\(failure); the line's end is not read from this axis. \(drawn.detail)", file: file, line: line)
        return nil
    }

    /// On a STALE-AXIS read only (lane1b 1841Z): where the line's raw end sits on
    /// the full window the labels fitted. MIXED when that is the height the
    /// expected window gives `final` (the tail projected on the new window under
    /// an old plot and axis: 0.33 for 60% on 40–100); COHERENT-STALE when it is
    /// 0.97 or above (the whole chart from before the last frame). Printed in the
    /// record so a red classifies itself without its pixels; it never changes
    /// what passes or fails.
    nonisolated static func staleClass(_ plot: PlotRead, expected: ChartProbabilityAxis9483.Window,
                                       final: Double) -> String? {
        guard plot.failure?.hasPrefix("STALE-AXIS:") == true, let full = plot.fullFit,
              let last = plot.ink?.last, let tail = full.probability(last) else { return nil }
        let projected = (final * 100 - Double(expected.lowerPercent))
            / Double(expected.upperPercent - expected.lowerPercent)
        let (mixed, stale) = (abs(tail - projected) <= 0.04, tail >= 0.97)
        let name = mixed && stale ? "MIXED-OR-COHERENT-STALE" : mixed ? "MIXED" : stale ? "COHERENT-STALE" : "UNCLASSIFIED"
        return String(format: "stale_class=%@ tail_full_p=%.3f new_window_p=%.3f", name, tail, projected)
    }

    nonisolated private static func describe(_ fit: AxisFit, gutter: [GutterText]) -> String {
        gutter.map { g in
            let at = String(format: "%@@%.1f", g.text, g.y)
            switch fit.labels.first(where: { $0.text == g })?.status {
            case let .matched(p, r)?: return at + String(format: "=%d(%+.1f)", p, r)
            case .inside?: return at + "!inside"
            case .outside?: return at + "~outside"
            case .excluded?: return at + "~excluded"
            case nil: return at
            }
        }.joined(separator: " ")
    }

    /// The page as drawn: the text printed above the chart, and the line's
    /// rightmost drawn column read on the chart's own axis labels, matched to
    /// `expected` (#11356: a focused window, not 0–100). Only text under the
    /// chart's own header is the gutter, so a hero number at the page's left edge
    /// is never read as a tick. `final` is the fixture's last frame, used only by
    /// the stale-axis class.
    nonisolated private static func parseChartAxisBoundPercent(_ text: String, prefix: String) -> Int? {
        guard text.contains(prefix),
              let range = text.range(of: #"\b([0-9]{1,3})%"#, options: .regularExpression) else {
            return nil
        }
        return Int(text[range].dropLast())
    }

    nonisolated private static func readDrawn(_ image: UIImage, texts: [(String, CGRect)],
                                              expected: ChartProbabilityAxis9483.Window,
                                              final: Double) throws -> Drawn {
        let cg = try XCTUnwrap(image.cgImage)
        let (w, h) = (cg.width, cg.height)
        let header = texts.first { $0.0.hasPrefix("Win Probability") }?.1.maxY ?? 0
        let gutter = texts.filter { $0.1.midX < CGFloat(w) * 0.3 && $0.1.minY > header }
            .map { GutterText(text: $0.0, y: $0.1.midY) }
            .sorted { $0.y < $1.y }
        if let top = gutter.first(where: { $0.label != nil }) {
            let plot = try readPlot(gutter: gutter, image: cg, expected: expected, scale: image.scale)
            let line = plot.fit.line.map { String(format: "y=%.1f%+.3f*p", $0.intercept, $0.slope) } ?? "none"
            var detail = "axis=\(plot.failure.map { String($0.prefix { $0 != ":" && $0 != " " }) } ?? "PASS")"
                + " expected=\(expected.lowerPercent)-\(expected.upperPercent)/\(expected.tickPercents.map(String.init).joined(separator: ","))"
                + " fit=\(line) gutter=[\(describe(plot.fit, gutter: gutter))]"
            if let full = plot.fullFit { detail += " full_fit=[\(describe(full, gutter: gutter))]" }
            if let stale = staleClass(plot, expected: expected, final: final) { detail += " " + stale }
            detail += plot.ink.map { " ink_x=\($0.x) ink_y=\($0.first)-\($0.last)" } ?? " ink=none"
            detail += String(format: " img=%dx%d@%.0fx", w, h, image.scale)
            return Drawn(hero: texts.filter { $0.1.maxY < top.y }.map(\.0), plot: plot, detail: detail)
        }

        let plotItem = try XCTUnwrap(
            texts.first { $0.0 == "Win probability over time" && $0.1.height > 10 },
            "Win probability over time chart accessibility element: \(texts.map(\.0))"
        )
        let plotRect = plotItem.1
        let topBoundText = texts.first { $0.0.contains("top of this axis is") }
        let bottomBoundText = texts.first { $0.0.contains("bottom of this view is") }
        let topBound = topBoundText.flatMap { parseChartAxisBoundPercent($0.0, prefix: "top of this axis is") }
        let bottomBound = bottomBoundText.flatMap { parseChartAxisBoundPercent($0.0, prefix: "bottom of this view is") }
        let expectedBottomBound = 100 - expected.lowerPercent
        let synthGutter: [GutterText]
        let plot: PlotRead
        if topBound == expected.upperPercent, bottomBound == expectedBottomBound, expected.upperPercent > expected.lowerPercent {
            let span = expected.upperPercent - expected.lowerPercent
            synthGutter = expected.ticks.reversed().map { tick in
                let p = Int((tick * 100).rounded())
                let y = plotRect.minY + plotRect.height * CGFloat(expected.upperPercent - p) / CGFloat(span)
                return GutterText(text: ChartProbabilityAxis9483.tick(tick, sides: .homeAndAway).text, y: y)
            }
            let fit = axisFit(gutter: synthGutter, expected: expected, scale: image.scale)
            let rows = max(0, Int(plotRect.minY.rounded()) - 6) ... min(h - 1, Int(plotRect.maxY.rounded()))
            let ink = try XCTUnwrap(readInk(cg, rows: rows, scale: image.scale), "a drawn line in the plot")
            let end = try (top: XCTUnwrap(fit.probability(ink.first)), bottom: XCTUnwrap(fit.probability(ink.last)))
            plot = PlotRead(fit: fit, fullFit: nil, failure: fit.failure, ink: ink, end: end)
        } else if topBound == 100, bottomBound == 100 {
            let full = ChartProbabilityAxis9483.full
            synthGutter = full.ticks.reversed().map { tick in
                let p = Int((tick * 100).rounded())
                let y = plotRect.minY + plotRect.height * CGFloat(full.upperPercent - p) / CGFloat(full.upperPercent - full.lowerPercent)
                return GutterText(text: ChartProbabilityAxis9483.tick(tick, sides: .homeAndAway).text, y: y)
            }
            let fit = axisFit(gutter: [], expected: expected, scale: image.scale)
            let fullFit = axisFit(gutter: synthGutter, expected: full, scale: image.scale)
            let rows = max(0, Int(plotRect.minY.rounded()) - 6) ... min(h - 1, Int(plotRect.maxY.rounded()))
            let raw = readInk(cg, rows: rows, scale: image.scale)
            plot = PlotRead(
                fit: fit,
                fullFit: fullFit,
                failure: "STALE-AXIS: drawn bounds are 0-100, model holds \(expected.lowerPercent)-\(expected.upperPercent)",
                ink: raw,
                end: nil
            )
        } else {
            synthGutter = []
            let fit = axisFit(gutter: [], expected: expected, scale: image.scale)
            let rows = max(0, Int(plotRect.minY.rounded()) - 6) ... min(h - 1, Int(plotRect.maxY.rounded()))
            let raw = readInk(cg, rows: rows, scale: image.scale)
            plot = PlotRead(
                fit: fit,
                fullFit: nil,
                failure: "AXIS-UNREADABLE (reader): bounds top=\(topBound.map(String.init) ?? "nil") bottom=\(bottomBound.map(String.init) ?? "nil")",
                ink: raw,
                end: nil
            )
        }
        let line = plot.fit.line.map { String(format: "y=%.1f%+.3f*p", $0.intercept, $0.slope) } ?? "none"
        var detail = "axis=\(plot.failure.map { String($0.prefix { $0 != ":" && $0 != " " }) } ?? "PASS")"
            + " expected=\(expected.lowerPercent)-\(expected.upperPercent)/\(expected.tickPercents.map(String.init).joined(separator: ","))"
            + " plotRect=\(String(format: "%.1f..%.1f", plotRect.minY, plotRect.maxY))"
            + " bounds=\(topBound.map(String.init) ?? "nil")/\(bottomBound.map(String.init) ?? "nil")"
            + " fit=\(line)"
        if let full = plot.fullFit { detail += " full_fit=[\(describe(full, gutter: synthGutter))]" }
        if let stale = staleClass(plot, expected: expected, final: final) { detail += " " + stale }
        detail += plot.ink.map { " ink_x=\($0.x) ink_y=\($0.first)-\($0.last)" } ?? " ink=none"
        detail += String(format: " img=%dx%d@%.0fx", w, h, image.scale)
        let chartTopY = [plotRect.minY, topBoundText?.1.minY, header > 0 ? header : nil].compactMap { $0 }.min() ?? plotRect.minY
        return Drawn(hero: texts.filter { $0.1.maxY < chartTopY }.map(\.0), plot: plot, detail: detail)
    }

    // MARK: - Drawn-page reader controls (lane1b 665 review K1–K10)

    // Pure, synthetic: no app render, no capture. The geometry is the reference
    // capture's: grid rows 1280.5…2105.5 px, 137.5 px per 10 points, 3x, ink top 1281.

    /// The window rule gives the pinned window for both burst cases: 4 history
    /// readings and 9 frames, the last frame must stay on the plot.
    func testTheBurstFixturePinsItsPlotWindowAt40To100() {
        for final in [nil, "0.6"] as [String?] {
            var frames = Self.burstFrames.compactMap { Double($0.p) }
            if let final, let p = Double(final) { frames[frames.count - 1] = p }
            XCTAssertEqual(frames.count, 9)
            XCTAssertEqual(ChartProbabilityAxis9483.window(readings: Self.heldHistoryLead + [0.991] + frames,
                                                           mustShow: [frames[frames.count - 1]]),
                           Self.burstWindow, "burst final \(final ?? "saved")")
        }
    }

    nonisolated private static func gridY(_ percent: Double) -> CGFloat { 1280.5 + CGFloat(100 - percent) * 13.75 }
    nonisolated private static func fullAxisY(_ percent: Double) -> CGFloat { 1280.5 + CGFloat(100 - percent) * 8.25 }

    /// The seven labels the pinned window prints, top to bottom, at their ticks.
    private var sevenLabels: [GutterText] {
        [("100%", 100), ("90%", 90), ("80%", 80), ("70%", 70), ("60%", 60), ("50%", 50), ("60%", 40)]
            .map { GutterText(text: $0.0, y: Self.gridY($0.1)) }
    }

    /// A white 60×2532 image with a dark 3 px line column from `top` to `bottom`.
    private func ink(from top: Int = 1281, to bottom: Int) throws -> CGImage {
        let (w, h) = (60, 2532)
        var bytes = [UInt8](repeating: 255, count: w * h * 4)
        for y in top ... bottom {
            for x in 48 ... 50 { bytes[(y * w + x) * 4 ..< (y * w + x) * 4 + 3] = [0, 0, 0] }
        }
        let provider = try XCTUnwrap(CGDataProvider(data: Data(bytes) as CFData))
        return try XCTUnwrap(CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: w * 4,
                                     space: CGColorSpaceCreateDeviceRGB(),
                                     bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue),
                                     provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent))
    }

    private func read(_ gutter: [GutterText], inkTo bottom: Int, from top: Int = 1281) throws -> PlotRead {
        try Self.readPlot(gutter: gutter, image: ink(from: top, to: bottom), expected: Self.burstWindow, scale: 3)
    }

    /// K1 — all seven labels, ink to the 60% line: passes and reads 0.60.
    func testDrawnReaderK1ReadsAllSevenLabelsAndTheLineTo60() throws {
        let r = try read(sevenLabels, inkTo: Int(Self.gridY(60)))
        XCTAssertNil(r.failure)
        XCTAssertEqual(r.end?.bottom ?? -1, 0.60, accuracy: 0.01)
    }

    /// K2 — the line hides "50%": the known occlusion stays green.
    func testDrawnReaderK2PassesWhenTheLineHides50() throws {
        let r = try read(sevenLabels.filter { $0.text != "50%" }, inkTo: Int(Self.gridY(60)))
        XCTAssertNil(r.failure)
        XCTAssertEqual(r.end?.bottom ?? -1, 0.60, accuracy: 0.01)
    }

    /// K3 — the away "60%" unread: the floor is still the fitted 40 line.
    func testDrawnReaderK3KeepsTheFitted40FloorWhenTheAwayLabelIsUnread() throws {
        let r = try read(Array(sevenLabels.dropLast()), inkTo: Int(Self.gridY(60)))
        XCTAssertNil(r.failure)
        XCTAssertEqual(r.fit.floorY ?? -1, Self.gridY(40), accuracy: 1)
        XCTAssertEqual(r.end?.bottom ?? -1, 0.60, accuracy: 0.01)
    }

    /// K4 — the retained failure as a stale axis: the full window's labels at
    /// full-axis heights, ink to 1834. The old reader returned 0.33 here.
    func testDrawnReaderK4FailsAStaleFullAxisAsStaleAxis() throws {
        let stale = [("100%", 100.0), ("75%", 75), ("50%", 50), ("75%", 25), ("100%", 0)]
            .map { GutterText(text: $0.0, y: Self.fullAxisY($0.1)) }
        let r = try read(stale, inkTo: 1834)
        XCTAssertTrue(r.failure?.hasPrefix("STALE-AXIS:") == true, r.failure ?? "passed")
        XCTAssertNil(r.end, "no end is read from a failed axis")
    }

    /// K12 (lane1b 1841Z) — the stale axis classifies its line's end on the full
    /// fit and still fails exactly as K4: MIXED at 1834 (0.33, the 60% tail on
    /// 40–100), COHERENT-STALE near the top, UNCLASSIFIED at 50%.
    func testDrawnReaderK12ClassifiesAStaleAxisWithoutChangingItsFailure() throws {
        let stale = [("100%", 100.0), ("75%", 75), ("50%", 50), ("75%", 25), ("100%", 0)]
            .map { GutterText(text: $0.0, y: Self.fullAxisY($0.1)) }
        for (bottom, name) in [(1834, "MIXED"), (1289, "COHERENT-STALE"), (Int(Self.fullAxisY(50)), "UNCLASSIFIED")] {
            let r = try read(stale, inkTo: bottom)
            XCTAssertTrue(r.failure?.hasPrefix("STALE-AXIS:") == true, r.failure ?? "passed")
            XCTAssertNil(r.end, "no end is read from a failed axis")
            let line = try XCTUnwrap(Self.staleClass(r, expected: Self.burstWindow, final: 0.6))
            XCTAssertTrue(line.hasPrefix("stale_class=\(name) "), line)
        }
        XCTAssertNil(Self.staleClass(try read(sevenLabels, inkTo: Int(Self.gridY(60))), expected: Self.burstWindow, final: 0.6),
                     "a passing axis has no stale class")
    }

    /// K5 — the retained failure as a misread: "70%" read as "50%", the rest
    /// right, ink to 1834. The old reader returned 0.33 here.
    func testDrawnReaderK5FailsA70ReadAs50AsUnreadable() throws {
        let misread = sevenLabels.map { $0.y == Self.gridY(70) ? GutterText(text: "50%", y: $0.y) : $0 }
        let r = try read(misread, inkTo: 1834)
        XCTAssertTrue(r.failure?.hasPrefix("AXIS-UNREADABLE (reader):") == true, r.failure ?? "passed")
        XCTAssertNil(r.end, "the least-squares line never rescues a misread label")
    }

    /// K6 — only "100%" and a "50%" at the plot's middle: the two-tick scale never passes.
    func testDrawnReaderK6NeverPassesTwoLabels() throws {
        let r = try read([GutterText(text: "100%", y: Self.gridY(100)), GutterText(text: "50%", y: Self.gridY(70))],
                         inkTo: 1834)
        XCTAssertTrue(r.failure?.hasPrefix("AXIS-UNREADABLE (reader):") == true, r.failure ?? "passed")
        XCTAssertNil(r.end)
    }

    /// K7 — an extra away "60%" at the home 60 height: one slot, one label.
    func testDrawnReaderK7FailsADuplicateSlot() throws {
        let r = try read(sevenLabels + [GutterText(text: "60%", y: Self.gridY(60))], inkTo: Int(Self.gridY(60)))
        XCTAssertNotNil(r.failure)
        XCTAssertNil(r.end)
    }

    /// K8 — the right axis with the line held near the top: it reads ≈0.97, so
    /// the 60% assertion still fails. The wrong end is not hidden.
    func testDrawnReaderK8ReadsAHeldLineAtItsOwnHeight() throws {
        let r = try read(sevenLabels, inkTo: 1319)
        XCTAssertNil(r.failure)
        let bottom = try XCTUnwrap(r.end?.bottom)
        XCTAssertEqual(bottom, 0.97, accuracy: 0.01)
        XCTAssertGreaterThan(abs(bottom - 0.60), 0.04)
    }

    /// K9 — the right axis with the line to 50%: it reads 0.50, which the 60% assertion fails.
    func testDrawnReaderK9ReadsALineTo50As50() throws {
        let r = try read(sevenLabels, inkTo: Int(Self.gridY(50)))
        XCTAssertNil(r.failure)
        let bottom = try XCTUnwrap(r.end?.bottom)
        XCTAssertEqual(bottom, 0.50, accuracy: 0.01)
        XCTAssertGreaterThan(abs(bottom - 0.60), 0.04)
    }

    /// K10 — a "62%" below the plot is excluded and printed, not a failure.
    func testDrawnReaderK10ExcludesALabelBelowThePlot() throws {
        let below = GutterText(text: "62%", y: 2200)
        let r = try read(sevenLabels + [below], inkTo: Int(Self.gridY(60)))
        XCTAssertNil(r.failure)
        XCTAssertEqual(r.fit.labels.first { $0.text == below }?.status, .excluded)
        XCTAssertEqual(r.end?.bottom ?? -1, 0.60, accuracy: 0.01)
    }

    /// K11 (native, from mutant M7) — R3's 2 pt bound: "70%" 4 pt off its line
    /// fails as unreadable; 1 pt off still passes.
    func testDrawnReaderK11HoldsEveryLabelWithin2PointsOfTheFit() throws {
        func shifted(_ points: CGFloat) -> [GutterText] {
            sevenLabels.map { $0.y == Self.gridY(70) ? GutterText(text: $0.text, y: $0.y + points * 3) : $0 }
        }
        let far = try read(shifted(4), inkTo: Int(Self.gridY(60)))
        XCTAssertTrue(far.failure?.hasPrefix("AXIS-UNREADABLE (reader): label 70%") == true, far.failure ?? "passed")
        XCTAssertNil(far.end)
        let near = try read(shifted(1), inkTo: Int(Self.gridY(60)))
        XCTAssertNil(near.failure)
        XCTAssertEqual(near.end?.bottom ?? -1, 0.60, accuracy: 0.01)
    }
}
