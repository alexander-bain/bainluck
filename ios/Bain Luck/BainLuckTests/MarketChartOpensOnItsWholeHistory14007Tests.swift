import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14007 — the chart on a market's page opens on everything the market has, not on one week of it.
///
/// The whole history is asked for first. If it takes longer than two seconds the week is drawn, named
/// as the week, and replaced when the rest arrives. A refused read is said in words, never an empty
/// chart, and a shorter answer from a server that is not ready is never drawn as "All".
@MainActor
final class MarketChartOpensOnItsWholeHistory14007Tests: XCTestCase {

    private typealias Chart = EvolutionChartView

    private final class AsyncGate14007: @unchecked Sendable {
        private let lock = NSLock()
        private var opened = false
        private var continuations: [CheckedContinuation<Void, Never>] = []

        func wait() async {
            await withCheckedContinuation { cont in
                lock.lock()
                if opened {
                    lock.unlock()
                    cont.resume()
                    return
                }
                continuations.append(cont)
                lock.unlock()
            }
        }

        func open() {
            lock.lock()
            opened = true
            let pending = continuations
            continuations.removeAll()
            lock.unlock()
            for cont in pending {
                cont.resume()
            }
        }
    }

    private final class Recorder14007: @unchecked Sendable {
        struct Call: Equatable {
            let hours: Int
            let fullRange: Bool
        }
        private let lock = NSLock()
        private var calls: [Call] = []
        private var cancelledFullRange = false

        /// Records the call and says how many full asks there have been, this one included.
        @discardableResult
        func record(hours: Int, fullRange: Bool) -> Int {
            lock.lock()
            defer { lock.unlock() }
            calls.append(Call(hours: hours, fullRange: fullRange))
            return calls.filter(\.fullRange).count
        }

        func markCancelled() {
            lock.lock()
            cancelledFullRange = true
            lock.unlock()
        }

        func snapshotCalls() -> [Call] {
            lock.lock()
            defer { lock.unlock() }
            return calls
        }

        func wasCancelled() -> Bool {
            lock.lock()
            defer { lock.unlock() }
            return cancelledFullRange
        }
    }

    // MARK: - Made-up readings

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private let names = ["Avery Stone", "Blake Rivers"]
    private let referenceNow = ISO8601DateFormatter().date(from: "2020-12-03T18:15:00Z")!

    private func timeline(
        hours: Int, extra: String = "", points: [(String, Double)], now: (Double, Int) = (0.62, 62)
    ) throws -> ProbabilityTimelineResponse {
        let entries = points.map { stamp, value in
            #"{"timestamp": "\#(stamp)", "outcomes": {"Avery Stone": \#(value), "Blake Rivers": \#(1 - value)}}"#
        }.joined(separator: ",\n")
        let json = """
        {
          "market_id": 14007, "market_name": "Harbor Cup winner", "sport_category": "politics",
          "hours": \(hours), "top": 10, "bucket_seconds": 3600,
          "coverage_hours": 160.0, "observation_times": \(points.count), \(extra)
          "outcomes": [
            {"id": 1, "name": "Avery Stone", "current_probability": \(now.0), "rendered_percent": \(now.1)},
            {"id": 2, "name": "Blake Rivers", "current_probability": \(1 - now.0), "rendered_percent": \(100 - now.1)}
          ],
          "timeline": [\(entries)]
        }
        """
        return try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(json.utf8))
    }

    private func makeWeek(extra: String = "") throws -> ProbabilityTimelineResponse {
        try timeline(hours: 168, extra: extra, points: [
            ("2020-11-27T18:00:00Z", 0.55), ("2020-11-29T18:00:00Z", 0.58),
            ("2020-12-01T18:00:00Z", 0.60), ("2020-12-03T18:00:00Z", 0.62),
        ])
    }

    /// July to December; its last reading is older than the week's last.
    private func makeWhole() throws -> ProbabilityTimelineResponse {
        try timeline(
            hours: 4320,
            extra: #""history_range": {"requested": "full", "served_history": "complete"},"#,
            points: [
                ("2020-07-01T18:00:00Z", 0.30), ("2020-09-15T18:00:00Z", 0.41),
                ("2020-11-27T18:00:00Z", 0.55), ("2020-12-01T18:00:00Z", 0.60),
            ],
            now: (0.60, 60))
    }

    // MARK: - The words

    func testTheCaptionAlwaysNamesTheRangeOnScreen() {
        let july = "2020-07-01T18:00:00Z".asDate
        let utc = TimeZone(identifier: "UTC")!
        func caption(
            _ drawn: EvolutionTimeRange?, served: Int? = nil,
            pending: EvolutionTimeRange? = nil, refused: EvolutionTimeRange? = nil
        ) -> String {
            Chart.rangeCaption14007(
                drawn: drawn, since: july, servedHours: served, pending: pending, refused: refused, timeZone: utc)
        }
        XCTAssertEqual(caption(nil, pending: .season), "Loading all history")
        XCTAssertEqual(caption(nil, pending: .week), "Loading 7 days")
        XCTAssertEqual(caption(.week), "Past 7 days")
        XCTAssertEqual(caption(.day), "Past 24 hours")
        XCTAssertEqual(caption(.week, pending: .season), "Past 7 days · Loading all history")
        XCTAssertEqual(caption(.week, refused: .season), "Past 7 days · Couldn't load all history")
        XCTAssertTrue(caption(.season).hasPrefix("Since "), caption(.season))
        XCTAssertTrue(caption(.season).contains("2020"), caption(.season))
        XCTAssertEqual(caption(.week, served: 24), "Past 24 hours", "a day sent in place of a week is a day")
        XCTAssertEqual(caption(.day, served: 6), "Past 6 hours")
        XCTAssertEqual(
            Chart.rangeCaption14007(drawn: .season, since: nil, servedHours: nil, pending: nil, refused: nil),
            "All history")
        for range in EvolutionTimeRange.allCases {
            XCTAssertFalse(caption(range).isEmpty)
            XCTAssertFalse(range.captionWords14007.isEmpty)
        }
    }

    /// A week's own read cannot say what is older, so it may not say "yet" or "so far".
    func testAShortRangeNeverSpeaksForOlderReadings() {
        let week = "in the last 7 days"
        XCTAssertEqual(
            Chart.sparseCopy(windowInstants: 0, totalInstants: 0, mayHaveOlder: true, windowWord: week),
            .init(note: "No readings in the last 7 days", hint: nil))
        XCTAssertEqual(
            Chart.sparseCopy(windowInstants: 1, totalInstants: 1, mayHaveOlder: true, windowWord: week),
            .init(note: "One reading in the last 7 days", hint: nil))
        XCTAssertEqual(
            Chart.sparseCopy(windowInstants: 1, totalInstants: 9, mayHaveOlder: true, windowWord: week).note,
            "One reading in the last 7 days — 8 earlier readings")
        XCTAssertEqual(
            Chart.sparseCopy(windowInstants: 0, totalInstants: 0, windowWord: week).note,
            "No probability history yet", "with the whole history read, an absence is an absence")
    }

    func testAShorterAnswerSaysOlderReadingsHaveNotLoaded() {
        XCTAssertEqual(
            Chart.coverageNote(
                coverageHours: 167, observationTimes: 100, requestedHours: 4320, servedHours: 168),
            "Older readings haven't loaded yet",
            "\"Readings only go back 7d\" would be untrue: the rest exists")
    }

    // MARK: - What counts as the whole history

    func testAShorterAnswerIsNotTheWholeHistory() throws {
        XCTAssertTrue(EvolutionFullRange.broughtTheWholeHistory(try makeWhole()))
        XCTAssertTrue(
            EvolutionFullRange.broughtTheWholeHistory(try makeWeek()),
            "an older server says nothing about what it served; that is an ordinary answer")
        let shorter = try makeWeek(
            extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 20,"#)
        XCTAssertFalse(EvolutionFullRange.broughtTheWholeHistory(shorter))
        XCTAssertEqual(shorter.preparingFullRange, true)
        XCTAssertEqual(shorter.retryAfterSeconds, 20)
        XCTAssertEqual(Chart.preparingFullRangeRetryDelay14007(for: shorter), .seconds(20))
        XCTAssertNil(Chart.preparingFullRangeRetryDelay14007(for: try makeWhole()))
        XCTAssertNil(Chart.preparingFullRangeRetryDelay14007(for: try makeWeek(extra: #""served_hours": 168,"#)))
        XCTAssertEqual(
            Chart.preparingFullRangeRetryDelay14007(
                for: try makeWeek(extra: #""served_hours": 168, "preparing_full_range": true,"#)),
            .seconds(20))
        XCTAssertEqual(
            Chart.preparingFullRangeRetryDelay14007(
                for: try makeWeek(extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 0,"#)),
            .seconds(1))
        XCTAssertEqual(
            Chart.preparingFullRangeRetryDelay14007(
                for: try makeWeek(extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 120,"#)),
            .seconds(60))
    }

    /// A price change reads a week, not months, and goes on the end of the line in hand. Every point
    /// is one that was served, in time order, once.
    func testANewerReadGoesOnTheEndAndNoPointIsMadeUp() throws {
        let whole = try makeWhole()
        let week = try makeWeek()
        let joined = EvolutionFullHistory14007.extending(whole, with: week)
        XCTAssertEqual(joined.timeline.map(\.timestamp), [
            "2020-07-01T18:00:00Z", "2020-09-15T18:00:00Z", "2020-11-27T18:00:00Z",
            "2020-12-01T18:00:00Z", "2020-12-03T18:00:00Z",
        ])
        XCTAssertEqual(
            joined.timeline.compactMap { $0.outcomes["Avery Stone"] }, [0.30, 0.41, 0.55, 0.60, 0.62])
        XCTAssertEqual(joined.outcomes.first?.currentProbability, 0.62, "the numbers of now come with it")
        XCTAssertEqual(joined.historyRange, whole.historyRange)
        XCTAssertEqual(joined.observationTimes, 5)

        let again = EvolutionFullHistory14007.extending(joined, with: week)
        XCTAssertEqual(again.timeline.map(\.timestamp), joined.timeline.map(\.timestamp))
    }

    func testLinesOnTwoScalesAreNeverJoined() throws {
        let whole = try makeWhole()
        let other = try makeWeek(extra: #""representation": "verified_title","#)
        let kept = EvolutionFullHistory14007.extending(whole, with: other)
        XCTAssertEqual(kept.timeline.map(\.timestamp), whole.timeline.map(\.timestamp))
        XCTAssertEqual(kept.outcomes.first?.currentProbability, 0.62)
        XCTAssertEqual(
            EvolutionFullHistory14007.extending(kept, with: other).timeline.count, whole.timeline.count,
            "nor the second time")
    }

    #if os(iOS)

    // MARK: - On the screen

    private struct HostedHarness14007 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func pumpAndSnapshot(wait: TimeInterval = 0.02, loops: Int = 5) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(wait))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountHarness<V: View>(
        _ view: V,
        typeSize: DynamicTypeSize = .large,
        scheme: ColorScheme = .light,
        width: CGFloat = 390,
        height: CGFloat = 640
    ) -> HostedHarness14007 {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height),
            at: typeSize
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return HostedHarness14007(host: host, window: window, bounds: bounds)
    }

    private func ocrText(_ image: UIImage) throws -> String {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
    }

    private func card(
        grace: Duration = .seconds(2), history: EvolutionFullHistory14007,
        fetcher: @escaping EvolutionChartView.TimelineFetcher
    ) -> some View {
        EvolutionChartView(
            marketId: 14007,
            headlineContenderNames: names,
            referenceNow: referenceNow,
            firstScreenOutcomeLimit192A: 10,
            fullHistory14007: history,
            wholeHistoryGrace14007: grace,
            timelineFetcher: fetcher,
            historyFetcher: { _, _, _, _, _ in throw CancellationError() }
        )
        .padding(16)
        .environment(\.timeZone, TimeZone(identifier: "UTC")!)
    }

    /// Everything the card said, frame by frame, until it said `text`.
    private func readUntil(
        _ text: String, on harness: HostedHarness14007, tries: Int = 80
    ) async throws -> [String] {
        var frames: [String] = []
        for _ in 0..<tries {
            let frame = try ocrText(harness.pumpAndSnapshot())
            if frames.last != frame { frames.append(frame) }
            if frame.contains(text) { return frames }
            try? await Task.sleep(for: .milliseconds(25))
        }
        XCTFail("the card never said \"\(text)\": \(frames)")
        return frames
    }

    func testTheWholeHistoryIsAskedForFirstAndDrawnWithNoWeekBeforeIt() async throws {
        let week = try makeWeek()
        let whole = try makeWhole()
        let recorder = Recorder14007()
        let harness = mountHarness(card(grace: .seconds(20), history: EvolutionFullHistory14007()) {
            _, _, hours, _, isFull, _ in
            recorder.record(hours: hours, fullRange: isFull)
            return isFull ? whole : week
        })
        defer { harness.tearDown() }

        let frames = try await readUntil("Since Jul", on: harness)
        XCTAssertFalse(frames.contains { $0.contains("Past 7 days") }, "a week flashed first: \(frames)")
        XCTAssertTrue(frames.last?.contains("62%") == true, "the numbers of now: \(frames)")
        XCTAssertEqual(
            recorder.snapshotCalls().first, Recorder14007.Call(hours: 4320, fullRange: true),
            "the whole history goes first")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 1)
    }

    func testAWeekStandsInForASlowHistoryAndIsThenReplaced() async throws {
        let week = try makeWeek()
        let whole = try makeWhole()
        let gate = AsyncGate14007()
        defer { gate.open() }
        let recorder = Recorder14007()
        let harness = mountHarness(card(grace: .milliseconds(200), history: EvolutionFullHistory14007()) {
            _, _, hours, _, isFull, _ in
            recorder.record(hours: hours, fullRange: isFull)
            guard isFull else { return week }
            await gate.wait()
            return whole
        })
        defer { harness.tearDown() }

        let waiting = try await readUntil("Past 7 days", on: harness)
        XCTAssertTrue(waiting.last?.contains("Loading all history") == true, "\(waiting)")

        gate.open()
        let arrived = try await readUntil("Since Jul", on: harness)
        XCTAssertFalse(arrived.last?.contains("Loading") == true, "\(arrived)")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 1)
    }

    func testARefusedHistoryKeepsTheWeekAndSaysSo() async throws {
        let week = try makeWeek()
        let harness = mountHarness(card(history: EvolutionFullHistory14007()) { _, _, _, _, isFull, _ in
            if isFull { throw APIError.httpError(statusCode: 503, body: nil) }
            return week
        })
        defer { harness.tearDown() }

        let frames = try await readUntil("load all history", on: harness)
        let last = try XCTUnwrap(frames.last)
        XCTAssertTrue(last.contains("Past 7 days"), last)
        XCTAssertTrue(last.contains("62%"), "the week is still drawn, with its numbers: \(last)")
        XCTAssertFalse(last.contains("No probability history"), last)
    }

    func testAnUnfinishedAnswerIsAskedForAgainAndNeverDrawnAsAll() async throws {
        let week = try makeWeek()
        let whole = try makeWhole()
        let shorter = try makeWeek(
            extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 1,"#)
        let recorder = Recorder14007()
        let harness = mountHarness(card(grace: .milliseconds(200), history: EvolutionFullHistory14007()) {
            _, _, hours, _, isFull, _ in
            let asks = recorder.record(hours: hours, fullRange: isFull)
            guard isFull else { return week }
            return asks == 1 ? shorter : whole
        })
        defer { harness.tearDown() }

        let frames = try await readUntil("Since Jul", on: harness, tries: 160)
        XCTAssertTrue(
            frames.contains { $0.contains("Past 7 days") && $0.contains("Loading all history") }, "\(frames)")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 2)
    }

    func testClosingThePageStopsTheRead() async throws {
        let week = try makeWeek()
        let recorder = Recorder14007()
        let history = EvolutionFullHistory14007()
        let harness = mountHarness(card(grace: .milliseconds(100), history: history) {
            _, _, hours, _, isFull, _ in
            recorder.record(hours: hours, fullRange: isFull)
            guard isFull else { return week }
            try await withTaskCancellationHandler {
                try await Task.sleep(for: .seconds(30))
            } onCancel: {
                recorder.markCancelled()
            }
            return week
        })
        _ = try await readUntil("Past 7 days", on: harness)
        XCTAssertTrue(history.isAsking)

        harness.tearDown()
        for _ in 0..<40 where !recorder.wasCancelled() {
            try? await Task.sleep(for: .milliseconds(25))
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        XCTAssertTrue(recorder.wasCancelled(), "a closed page must not go on reading months of history")
        XCTAssertNil(history.cachedPayload)
    }

    /// "Full chart" shares the small card's read: drawn at once when it is here, waited for when it is
    /// still on its way, and never asked for twice.
    func testFullChartUsesTheSameRead() async throws {
        let whole = try makeWhole()
        let gate = AsyncGate14007()
        defer { gate.open() }
        let recorder = Recorder14007()
        let history = EvolutionFullHistory14007()
        let ask = history.start {
            await gate.wait()
            return EvolutionFullHistory14007.Payload(timeline: whole, settlementResults: [])
        }
        func fullChart() -> some View {
            EvolutionChartView(
                marketId: 14007,
                height: EvolutionChartView.fullscreenChartHeight192A,
                isPresentedFullscreen192A: true,
                headlineContenderNames: names,
                referenceNow: referenceNow,
                initialSelectedRange: .season,
                fullHistory14007: history,
                timelineFetcher: { _, _, hours, _, isFull, _ in
                    recorder.record(hours: hours, fullRange: isFull)
                    return whole
                }
            )
            .padding(16)
        }

        let waiting = mountHarness(fullChart())
        XCTAssertFalse(try ocrText(waiting.pumpAndSnapshot()).contains("Max"), "still on its way")
        gate.open()
        _ = await ask.value
        _ = try await readUntil("Max", on: waiting)
        waiting.tearDown()

        let ready = mountHarness(fullChart())
        defer { ready.tearDown() }
        XCTAssertTrue(try ocrText(ready.pumpAndSnapshot()).contains("Max"), "drawn at once")
        XCTAssertTrue(recorder.snapshotCalls().isEmpty, "\(recorder.snapshotCalls())")
    }

    /// #16831 — fullscreen opened without a shared `fullHistory14007` ask retries up to 3x when
    /// the server answers with a shorter chart marked `preparing_full_range`.
    func testFullChartWithoutSharedHistoryRetriesWhenPreparingFullRange() async throws {
        let whole = try makeWhole()
        let shorter = try makeWeek(
            extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 1,"#)
        let recorder = Recorder14007()
        let harness = mountHarness(
            EvolutionChartView(
                marketId: 14007,
                height: EvolutionChartView.fullscreenChartHeight192A,
                isPresentedFullscreen192A: true,
                headlineContenderNames: names,
                referenceNow: referenceNow,
                initialSelectedRange: .season,
                fullHistory14007: nil,
                timelineFetcher: { _, _, hours, _, isFull, _ in
                    let asks = recorder.record(hours: hours, fullRange: isFull)
                    return asks == 1 ? shorter : whole
                },
                historyFetcher: { _, _, _, _, _ in throw CancellationError() }
            )
            .padding(16)
            .environment(\.timeZone, TimeZone(identifier: "UTC")!)
        )
        defer { harness.tearDown() }

        let frames = try await readUntil("Max", on: harness, tries: 160)
        XCTAssertFalse(
            frames.contains { $0.contains("Older readings haven't loaded yet") },
            "shorter preparing response should not flash while retrying: \(frames)")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 2)
    }

    /// #16831 — bounded to 3 attempts: if the server keeps answering `preparing_full_range`,
    /// fullscreen draws the shorter answer with the honest note instead of looping forever.
    func testFullChartWithoutSharedHistoryStopsAfterThreePreparingAttempts() async throws {
        let shorter = try makeWeek(
            extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 1,"#)
        let recorder = Recorder14007()
        let harness = mountHarness(
            EvolutionChartView(
                marketId: 14007,
                height: EvolutionChartView.fullscreenChartHeight192A,
                isPresentedFullscreen192A: true,
                headlineContenderNames: names,
                referenceNow: referenceNow,
                initialSelectedRange: .season,
                fullHistory14007: nil,
                timelineFetcher: { _, _, hours, _, isFull, _ in
                    recorder.record(hours: hours, fullRange: isFull)
                    return shorter
                },
                historyFetcher: { _, _, _, _, _ in throw CancellationError() }
            )
            .padding(16)
            .environment(\.timeZone, TimeZone(identifier: "UTC")!)
        )
        defer { harness.tearDown() }

        _ = try await readUntil("Older readings", on: harness, tries: 200)
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 3)
    }

    /// #16831 — if a retry fails after an earlier `preparing_full_range` answer arrived,
    /// fullscreen keeps that shorter answer with its honest note instead of showing an error.
    func testFullChartWithoutSharedHistoryKeepsShorterAnswerWhenRetryFails() async throws {
        let shorter = try makeWeek(
            extra: #""served_hours": 168, "preparing_full_range": true, "retry_after_seconds": 1,"#)
        let recorder = Recorder14007()
        let harness = mountHarness(
            EvolutionChartView(
                marketId: 14007,
                height: EvolutionChartView.fullscreenChartHeight192A,
                isPresentedFullscreen192A: true,
                headlineContenderNames: names,
                referenceNow: referenceNow,
                initialSelectedRange: .season,
                fullHistory14007: nil,
                timelineFetcher: { _, _, hours, _, isFull, _ in
                    let asks = recorder.record(hours: hours, fullRange: isFull)
                    if asks == 1 { return shorter }
                    throw APIError.httpError(statusCode: 503, body: nil)
                },
                historyFetcher: { _, _, _, _, _ in throw CancellationError() }
            )
            .padding(16)
            .environment(\.timeZone, TimeZone(identifier: "UTC")!)
        )
        defer { harness.tearDown() }

        let frames = try await readUntil("Older readings", on: harness, tries: 160)
        XCTAssertFalse(frames.contains { $0.contains("Server error") }, "\(frames)")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 2)
    }

    func testTheCaptionFitsTheSmallestPhoneAtTheLargestText() throws {
        let week = try makeWeek()
        for scheme in [ColorScheme.light, .dark] {
            let harness = mountHarness(
                EvolutionChartView(
                    marketId: 14007,
                    headlineContenderNames: names,
                    footerCaption192A: "Independent chances",
                    allFieldButtonLabel: "All 12 ›",
                    onOpenAllField: {},
                    preloadedTimeline: week,
                    referenceNow: referenceNow
                )
                .padding(16),
                typeSize: .accessibility5, scheme: scheme, width: 375, height: 1500)
            let text = try ocrText(harness.pumpAndSnapshot(loops: 8))
            XCTAssertTrue(text.contains("Past 7"), "\(scheme): \(text)")
            XCTAssertFalse(text.contains("…"), "\(scheme): \(text)")
            harness.tearDown()
        }
    }
    #endif
}
