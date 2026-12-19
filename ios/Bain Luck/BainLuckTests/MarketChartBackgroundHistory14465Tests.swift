import Combine
import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14465 — Market Details chart keeps the 7-day initial paint immediate,
/// prefetches the full history once in the background with zero shift/redraw on arrival,
/// cancels on page close, opens Full chart immediately when ready (or shows progress
/// while still running), and renders a non-truncating footer caption at .accessibility5.
@MainActor
final class MarketChartBackgroundHistory14465Tests: XCTestCase {

    private final class AsyncGate14465: @unchecked Sendable {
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

    private final class Recorder14465: @unchecked Sendable {
        struct Call: Equatable {
            let hours: Int
            let fullRange: Bool
        }
        private let lock = NSLock()
        var calls: [Call] = []
        var cancelledFullRange = false

        func record(hours: Int, fullRange: Bool) {
            lock.lock()
            calls.append(Call(hours: hours, fullRange: fullRange))
            lock.unlock()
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

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func makeSevenDayTimeline() throws -> ProbabilityTimelineResponse {
        let json = """
        {
          "market_id": 108326,
          "market_name": "2028 US Presidential Election",
          "sport_category": "politics",
          "hours": 168,
          "top": 4,
          "bucket_seconds": 3600,
          "coverage_hours": 167.8,
          "observation_times": 120,
          "outcomes": [
            {"id": 1591729, "name": "Jon Ossoff", "current_probability": 0.17, "rendered_percent": 17},
            {"id": 1591730, "name": "Alexandria Ocasio-Cortez", "current_probability": 0.12, "rendered_percent": 12},
            {"id": 1591731, "name": "Marco Rubio", "current_probability": 0.10, "rendered_percent": 10},
            {"id": 1591732, "name": "JD Vance", "current_probability": 0.34, "rendered_percent": 34}
          ],
          "timeline": [
            {"timestamp": "2026-11-26T04:00:00Z", "outcomes": {"JD Vance": 0.33, "Jon Ossoff": 0.18, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.095}},
            {"timestamp": "2026-11-29T04:00:00Z", "outcomes": {"JD Vance": 0.335, "Jon Ossoff": 0.165, "Alexandria Ocasio-Cortez": 0.115, "Marco Rubio": 0.10}},
            {"timestamp": "2026-12-03T03:00:00Z", "outcomes": {"JD Vance": 0.34, "Jon Ossoff": 0.17, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.10}}
          ]
        }
        """
        return try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(json.utf8))
    }

    private func makeFullTimeline() throws -> ProbabilityTimelineResponse {
        let json = """
        {
          "market_id": 108326,
          "market_name": "2028 US Presidential Election",
          "sport_category": "politics",
          "hours": 4320,
          "top": 50,
          "bucket_seconds": 21600,
          "coverage_hours": 3600.0,
          "observation_times": 500,
          "history_range": {
            "requested": "full",
            "window_start": "2026-07-01T00:00:00Z",
            "window_start_basis": "archive_first_interval",
            "archive_coverage": "complete",
            "served_history": "complete"
          },
          "outcomes": [
            {"id": 1591732, "name": "JD Vance", "current_probability": 0.34, "rendered_percent": 34},
            {"id": 1591729, "name": "Jon Ossoff", "current_probability": 0.17, "rendered_percent": 17},
            {"id": 1591730, "name": "Alexandria Ocasio-Cortez", "current_probability": 0.12, "rendered_percent": 12},
            {"id": 1591731, "name": "Marco Rubio", "current_probability": 0.10, "rendered_percent": 10}
          ],
          "timeline": [
            {"timestamp": "2026-07-01T04:00:00Z", "outcomes": {"JD Vance": 0.25, "Jon Ossoff": 0.24, "Alexandria Ocasio-Cortez": 0.08, "Marco Rubio": 0.12}},
            {"timestamp": "2026-09-15T04:00:00Z", "outcomes": {"JD Vance": 0.31, "Jon Ossoff": 0.20, "Alexandria Ocasio-Cortez": 0.10, "Marco Rubio": 0.11}},
            {"timestamp": "2026-11-26T04:00:00Z", "outcomes": {"JD Vance": 0.33, "Jon Ossoff": 0.18, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.095}},
            {"timestamp": "2026-12-03T03:00:00Z", "outcomes": {"JD Vance": 0.34, "Jon Ossoff": 0.17, "Alexandria Ocasio-Cortez": 0.12, "Marco Rubio": 0.10}}
          ]
        }
        """
        return try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(json.utf8))
    }

    private func makeFieldMarket() throws -> FuturesMarketDetail {
        let json = """
        {
          "id": 108326,
          "name": "2028 US Presidential Election",
          "sport": "politics",
          "sport_name": "Politics",
          "llm_sport_category": "politics",
          "status": "open",
          "outcome_count": 12,
          "outcomes": [
            {"id": 1591732, "name": "JD Vance", "probability": 0.34, "rendered_percent": 34},
            {"id": 1591729, "name": "Jon Ossoff", "probability": 0.17, "rendered_percent": 17},
            {"id": 1591730, "name": "Alexandria Ocasio-Cortez", "probability": 0.12, "rendered_percent": 12},
            {"id": 1591731, "name": "Marco Rubio", "probability": 0.10, "rendered_percent": 10},
            {"id": 1591733, "name": "Josh Shapiro", "probability": 0.08, "rendered_percent": 8}
          ]
        }
        """
        return try makeDecoder().decode(FuturesMarketDetail.self, from: Data(json.utf8))
    }

    #if os(iOS)

    private struct HostedHarness14465 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func pumpAndSnapshot(wait: TimeInterval = 0.03, loops: Int = 8) -> UIImage {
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
        func accessibilityStrings() -> [String] {
            var results: [String] = []
            var visited = Set<ObjectIdentifier>()
            var stack: [NSObject] = [host.view]
            while let current = stack.popLast() {
                let oid = ObjectIdentifier(current)
                guard visited.insert(oid).inserted else { continue }
                if let label = current.accessibilityLabel, !label.isEmpty {
                    results.append(label)
                }
                if let value = current.accessibilityValue, !value.isEmpty {
                    results.append(value)
                }
                if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                    stack.append(contentsOf: elements)
                }
                let count = current.accessibilityElementCount()
                if count != NSNotFound, count > 0 {
                    for i in 0..<count {
                        if let child = current.accessibilityElement(at: i) as? NSObject {
                            stack.append(child)
                        }
                    }
                }
                if let view = current as? UIView {
                    stack.append(contentsOf: view.subviews)
                }
            }
            return results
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
        height: CGFloat = 852
    ) -> HostedHarness14465 {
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
        host.traitOverrides.horizontalSizeClass = .compact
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
        return HostedHarness14465(host: host, window: window, bounds: bounds)
    }

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["MYSTUFF_14465_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testSmallChartDrawsSevenDayImmediatelyAndPrefetchesFullRangeOnceWithoutRedraw() async throws {
        let sevenDay = try makeSevenDayTimeline()
        let fullRange = try makeFullTimeline()
        let fullGate = AsyncGate14465()
        let recorder = Recorder14465()
        let prefetcher = EvolutionFullHistoryPrefetcher14465()
        defer { fullGate.open() }

        let referenceNow = ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
        let inlineChart = EvolutionChartView(
            marketId: 108326,
            hours: 168,
            firstScreenCompact192A: true,
            headlineContenderNames: ["JD Vance", "Jon Ossoff", "Alexandria Ocasio-Cortez", "Marco Rubio"],
            footerCaption192A: "Past 7 days · Tap Full chart for more",
            referenceNow: referenceNow,
            prefetchedFullHistory14465: prefetcher,
            timelineFetcher: { _, _, hours, _, isFull, _ in
                recorder.record(hours: hours, fullRange: isFull)
                if isFull {
                    await fullGate.wait()
                    return fullRange
                }
                return sevenDay
            }
        )

        let harness = mountHarness(inlineChart.padding(16), width: 390, height: 520)
        defer { harness.tearDown() }

        var imgDuringGate = harness.pumpAndSnapshot()
        for _ in 0..<25 where !prefetcher.hasStarted {
            try? await Task.sleep(for: .milliseconds(25))
            imgDuringGate = harness.pumpAndSnapshot(loops: 4)
        }
        imgDuringGate = harness.pumpAndSnapshot(loops: 6)

        let ocrBefore = try ocrStrings(imgDuringGate)
        XCTAssertTrue(ocrBefore.contains { $0.contains("Chance over time") }, "Small 7d chart must draw before full-range finishes: \(ocrBefore)")
        XCTAssertTrue(ocrBefore.contains { $0.contains("Past 7 days") })
        XCTAssertEqual(recorder.snapshotCalls(), [
            .init(hours: 168, fullRange: false),
            .init(hours: 4320, fullRange: true),
        ])

        // Finish background full-range prefetch and verify inline 7d pixels do not redraw or shift, and only 1 ask ran.
        fullGate.open()
        for _ in 0..<25 where prefetcher.cachedPayload == nil {
            try? await Task.sleep(for: .milliseconds(25))
        }
        let imgAfterPrefetch = harness.pumpAndSnapshot(loops: 6)
        XCTAssertEqual(imgDuringGate.pngData(), imgAfterPrefetch.pngData(), "Background full-range arrival must not redraw or move the small 7d chart")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 1)

        // Opening Full chart after prefetch completed renders full range immediately with zero additional network asks.
        let fullscreenChart = EvolutionChartView(
            marketId: 108326,
            hours: 168,
            height: EvolutionChartView.fullscreenChartHeight192A,
            firstScreenCompact192A: true,
            isPresentedFullscreen192A: true,
            headlineContenderNames: ["JD Vance", "Jon Ossoff", "Alexandria Ocasio-Cortez", "Marco Rubio"],
            footerCaption192A: "Past 7 days · Tap Full chart for more",
            referenceNow: referenceNow,
            firstScreenOutcomeLimit192A: 50,
            initialSelectedRange: .season,
            prefetchedFullHistory14465: prefetcher,
            timelineFetcher: { _, _, hours, _, isFull, _ in
                recorder.record(hours: hours, fullRange: isFull)
                return fullRange
            }
        )
        let fullHarness = mountHarness(fullscreenChart.padding(16), width: 390, height: 600)
        defer { fullHarness.tearDown() }
        let fullImg = fullHarness.pumpAndSnapshot(loops: 4)
        let fullOCR = try ocrStrings(fullImg)
        XCTAssertTrue(fullOCR.contains { $0.contains("Max") }, "Fullscreen chart should open in Max full range immediately: \(fullOCR)")
        XCTAssertEqual(recorder.snapshotCalls().filter(\.fullRange).count, 1, "Prefetched fullscreen open must not trigger a duplicate fetch")
    }

    func testBackgroundPrefetchIsCancelledWhenPageCloses() async throws {
        let sevenDay = try makeSevenDayTimeline()
        let fullRange = try makeFullTimeline()
        let recorder = Recorder14465()
        let prefetcher = EvolutionFullHistoryPrefetcher14465()

        let inlineChart = EvolutionChartView(
            marketId: 108326,
            hours: 168,
            firstScreenCompact192A: true,
            prefetchedFullHistory14465: prefetcher,
            timelineFetcher: { _, _, hours, _, isFull, _ in
                recorder.record(hours: hours, fullRange: isFull)
                if isFull {
                    try await withTaskCancellationHandler {
                        try await Task.sleep(for: .seconds(10))
                    } onCancel: {
                        recorder.markCancelled()
                    }
                    return fullRange
                }
                return sevenDay
            }
        )

        let harness = mountHarness(inlineChart.padding(16), width: 390, height: 520)
        for _ in 0..<25 where !prefetcher.hasStarted {
            try? await Task.sleep(for: .milliseconds(25))
            _ = harness.pumpAndSnapshot(loops: 4)
        }
        XCTAssertTrue(prefetcher.hasStarted)

        // Closing the page triggers `.onDisappear` and cancels the background prefetch task.
        harness.tearDown()
        for _ in 0..<25 where !recorder.wasCancelled() {
            try? await Task.sleep(for: .milliseconds(25))
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        XCTAssertTrue(recorder.wasCancelled(), "Background full-range ask must be cancelled when Market Details closes")
        XCTAssertNil(prefetcher.cachedPayload)
    }

    func testFullChartShowsProgressUntilInFlightPrefetchCompletes() async throws {
        let fullRange = try makeFullTimeline()
        let gate = AsyncGate14465()
        defer { gate.open() }
        let prefetcher = EvolutionFullHistoryPrefetcher14465()
        let recorder = Recorder14465()

        prefetcher.startIfNeeded {
            await gate.wait()
            return EvolutionFullHistoryPrefetcher14465.Payload(timeline: fullRange, settlementResults: [])
        }

        let fullscreenChart = EvolutionChartView(
            marketId: 108326,
            hours: 168,
            height: EvolutionChartView.fullscreenChartHeight192A,
            firstScreenCompact192A: true,
            isPresentedFullscreen192A: true,
            headlineContenderNames: ["JD Vance", "Jon Ossoff", "Alexandria Ocasio-Cortez", "Marco Rubio"],
            referenceNow: ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!,
            firstScreenOutcomeLimit192A: 50,
            initialSelectedRange: .season,
            prefetchedFullHistory14465: prefetcher,
            timelineFetcher: { _, _, hours, _, isFull, _ in
                recorder.record(hours: hours, fullRange: isFull)
                return fullRange
            }
        )

        let harness = mountHarness(fullscreenChart.padding(16), width: 390, height: 600)
        defer { harness.tearDown() }

        let loadingImg = harness.pumpAndSnapshot(loops: 4)
        let loadingOCR = try ocrStrings(loadingImg)
        XCTAssertFalse(loadingOCR.contains { $0.contains("Max") }, "Full chart should still show progress while in-flight prefetch is pending")

        gate.open()
        var loadedOCR: [String] = []
        for _ in 0..<40 {
            try? await Task.sleep(for: .milliseconds(30))
            let candidate = harness.pumpAndSnapshot(loops: 4)
            let ocr = try ocrStrings(candidate)
            if ocr.contains(where: { $0.contains("Max") }) {
                loadedOCR = ocr
                break
            }
            loadedOCR = ocr
        }
        XCTAssertTrue(loadedOCR.contains { $0.contains("Max") }, "Full chart should adopt completed prefetch result: \(loadedOCR)")
        XCTAssertTrue(recorder.snapshotCalls().isEmpty, "Fullscreen should await the shared in-flight prefetch without a second request")
    }

    func testCaptionFitsSmallestPhoneAtAccessibility5InLightAndDarkAndCapturesRenders() async throws {
        let market = try makeFieldMarket()
        let timeline = try makeSevenDayTimeline()
        let prefetcher = EvolutionFullHistoryPrefetcher14465()
        let pinManager = PinManager(defaults: UserDefaults(suiteName: "Chart14465.\(UUID().uuidString)")!, allowLegacyGuestPins: false)

        let root = NavigationStack {
            ScrollView {
                FuturesAtlasPageView11666(
                    market: market,
                    marketId: 108326,
                    shareMessage: "Share",
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    preloadedTimeline: timeline,
                    referenceNow: ISO8601DateFormatter().date(from: "2026-12-03T03:15:00Z")!
                )
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pinManager)

        _ = prefetcher
        let configs: [(CGFloat, CGFloat, DynamicTypeSize, ColorScheme, String)] = [
            (375, 1950, .accessibility5, .light, "after-14465-caption-375-ax5-light.png"),
            (375, 1950, .accessibility5, .dark, "after-14465-caption-375-ax5-dark.png"),
            (390, 852, .large, .light, "after-14465-caption-390-light.png"),
            (390, 852, .large, .dark, "after-14465-caption-390-dark.png"),
        ]

        for (width, height, size, scheme, filename) in configs {
            let harness = mountHarness(root, typeSize: size, scheme: scheme, width: width, height: height)
            let img = harness.pumpAndSnapshot(loops: 8)
            let ocr = try ocrStrings(img)
            let accessibilityText = harness.accessibilityStrings().joined(separator: " ")
            XCTAssertTrue(
                accessibilityText.contains("Past 7 days") || ocr.contains { $0.contains("Past 7 days") },
                "Missing caption in \(filename): a11y=\(accessibilityText) ocr=\(ocr)"
            )
            XCTAssertTrue(
                ocr.contains { $0.localizedCaseInsensitiveContains("Tap Full chart") || $0.localizedCaseInsensitiveContains("for more") },
                "Missing tap-for-more cue in \(filename): \(ocr)"
            )
            XCTAssertFalse(ocr.contains { $0.contains("…") }, "Caption or footer must not truncate in \(filename): \(ocr)")
            if let outDir = renderOutDir() {
                try img.pngData()?.write(to: outDir.appendingPathComponent(filename))
            }
            harness.tearDown()
        }
    }
    #endif
}
