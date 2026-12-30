import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

/// #14887 — the chart on a market's page fills the card, its letters are the page's own size, and a
/// person can pick All, 7 days or 24 hours without opening another screen.
@MainActor
final class MarketChartCard14887Tests: XCTestCase {

    private let referenceNow = ISO8601DateFormatter().date(from: "2020-12-03T18:15:00Z")!

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func makeTimeline() throws -> ProbabilityTimelineResponse {
        let json = """
        {
          "market_id": 14887, "market_name": "Harbor Cup winner", "sport_category": "politics",
          "hours": 168, "top": 10, "bucket_seconds": 3600,
          "coverage_hours": 160.0, "observation_times": 120,
          "outcomes": [
            {"id": 1, "name": "Yes", "current_probability": 0.84, "rendered_percent": 84},
            {"id": 2, "name": "No", "current_probability": 0.16, "rendered_percent": 16}
          ],
          "timeline": [
            {"timestamp": "2020-11-27T18:00:00Z", "outcomes": {"Yes": 0.61, "No": 0.39}},
            {"timestamp": "2020-11-30T06:00:00Z", "outcomes": {"Yes": 0.70, "No": 0.30}},
            {"timestamp": "2020-12-03T18:00:00Z", "outcomes": {"Yes": 0.84, "No": 0.16}}
          ]
        }
        """
        return try makeDecoder().decode(ProbabilityTimelineResponse.self, from: Data(json.utf8))
    }

    func testTheCardOffersTheThreeRangesInPlainWords() {
        XCTAssertEqual(
            [EvolutionTimeRange.season, .week, .day].map(\.cardLabel14887), ["All", "7 days", "24 hours"])
    }

    /// The two dates at the ends used to be all a phone had room for at this size.
    func testTheLargerDatesStillNameTheStartTheMiddleAndTheEnd() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let end = referenceNow
        for days in [7.0, 60, 155, 400, 800] {
            let dates = [end.addingTimeInterval(-days * 86_400), end]
            let axis = EvolutionChartView.axisLayout(
                for: dates, plotWidth: 290, maxPointSize: EvolutionChartView.cardAxisPointSize14887,
                calendar: calendar, labelsTheMiddle: true)
            let ticks = EvolutionChartView.axisTicks(
                for: dates, plotWidth: 290, axis: axis, calendar: calendar)
            XCTAssertEqual(axis.pointSize, 15, "\(days) days")
            XCTAssertGreaterThanOrEqual(ticks.count, 3, "\(days) days")
            if days > 365 {
                XCTAssertEqual(axis.plan.labelStyle, .monthAndYear, "\(days) days: a date needs its year")
            }
        }
    }

    func testOnlyTheSmallCardAsksForAThirdDate() {
        let end = referenceNow
        let dates = [end.addingTimeInterval(-7 * 86_400), end]
        XCTAssertEqual(
            EvolutionChartView.axisLayout(for: dates, plotWidth: 232, maxPointSize: 16).endpoints?.count, 2)
    }

    #if os(iOS)
    private final class WidthBox14887 {
        var plot: CGFloat = 0
    }

    private func draw(
        _ box: WidthBox14887, typeSize: DynamicTypeSize = .large, scheme: ColorScheme = .light,
        width: CGFloat = 390, height: CGFloat = 560
    ) throws -> UIImage {
        let card = EvolutionChartView(
            marketId: 14887,
            headlineContenderNames: ["Yes", "No"],
            preloadedTimeline: try makeTimeline(),
            referenceNow: referenceNow
        )
        .onPreferenceChange(PlotWidthPreferenceKey.self) { box.plot = $0 }
        // The market page's own side margin.
        .padding(.horizontal, 16)
        .environment(\.colorScheme, scheme)
        .environment(\.horizontalSizeClass, .compact)
        .frame(width: width, height: height)
        let host = hostForMeasurement(card, at: typeSize)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        host.view.frame = bounds
        for _ in 0..<10 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        if let dir = ProcessInfo.processInfo.environment["MARKET_CHART_14887_RENDER_DIR"], !dir.isEmpty {
            let folder = URL(fileURLWithPath: dir, isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try image.pngData()?.write(
                to: folder.appendingPathComponent("14887-\(Int(width))-\(typeSize)-\(scheme).png"))
        }
        return image
    }

    private func ocrText(_ image: UIImage) throws -> String {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " | ")
    }

    /// The report: about 190 of 390 points were left for the line, with no choice of time on the page.
    func testAtAPhonesWidthThePlotTakesMostOfTheCardAndTheChoicesAreOnIt() throws {
        for scheme in [ColorScheme.light, .dark] {
            let box = WidthBox14887()
            let text = try ocrText(draw(box, scheme: scheme))
            XCTAssertGreaterThanOrEqual(box.plot, 0.7 * 358, "the plot is \(box.plot) of a 358-point card")
            for word in ["All", "7 days", "24 hours", "Yes 84%", "No 16%", "Past 7 days"] {
                XCTAssertTrue(text.contains(word), "\(scheme): \"\(word)\" is missing from \(text)")
            }
        }
    }

    func testNothingIsCutOffAtLargerText() throws {
        let phones: [(width: CGFloat, size: DynamicTypeSize)] = [(390, .xxxLarge), (375, .accessibility3)]
        for (width, size) in phones {
            let box = WidthBox14887()
            let text = try ocrText(draw(box, typeSize: size, width: width, height: 1100))
            XCTAssertGreaterThan(box.plot, 0.5 * width, "\(size)")
            XCTAssertTrue(text.contains("84%"), "\(size): \(text)")
            XCTAssertFalse(text.contains("…"), "\(size): \(text)")
        }
    }
    #endif
}
