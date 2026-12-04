import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
@MainActor
final class DiscoverTilesAndContrast14561Tests: XCTestCase {

    private func makeDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    // MARK: - #14561 Item 2: Multi-word / prefix-colliding tiles never truncate into identical strings

    func testHeatMapShouldStackRungsForRateDecisionLabelsWhileKeepingShortThresholdsCompact() {
        let rateLabels = [
            "Half-point or larger cut",
            "Quarter-point cut",
            "No change",
            "Quarter-point increase",
            "Half-point or larger increase",
        ]
        XCTAssertTrue(
            heatMapShouldStackRungs(
                labels: rateLabels,
                isAccessibilitySize: false,
                isNarrowTwoColumn: false
            ),
            "Rate-decision outcomes with >12 chars must stack full-width instead of squeezing into ~60pt columns"
        )

        let shortThresholds = ["1430+", "1440+", "1450+", "1460+", "1470+"]
        XCTAssertFalse(
            heatMapShouldStackRungs(
                labels: shortThresholds,
                isAccessibilitySize: false,
                isNarrowTwoColumn: false
            ),
            "Distinct short numeric thresholds keep compact horizontal tiles at standard text size"
        )

        let collidingPrefixLabels = ["Cut 25bp A", "Cut 25bp B", "Hold", "Hike 25bp"]
        XCTAssertTrue(
            heatMapShouldStackRungs(
                labels: collidingPrefixLabels,
                isAccessibilitySize: false,
                isNarrowTwoColumn: false
            ),
            "Labels sharing an 8-char prefix must stack so they never clip identically"
        )
    }

    func testRateDecisionTilesRenderEveryDistinctOutcomeUntruncatedAt390PtLight() throws {
        let json = #"""
        {
          "id": 9145611,
          "name": "Reserve Bank of New Zealand decision in December?",
          "llm_sport_category": "economics",
          "resolution_date": "2026-12-18T00:00:00Z",
          "top_outcomes": [{"id": 1, "name": "No change", "probability": 0.61, "rendered_percent": 61, "rank": 1}],
          "discover_card": {
            "suggested_format": "threshold_heatmap",
            "threshold_points": [
              {"label": "Half-point or larger cut", "value": -50, "probability": 0.04},
              {"label": "Quarter-point cut", "value": -25, "probability": 0.14},
              {"label": "No change", "value": 0, "probability": 0.61},
              {"label": "Quarter-point increase", "value": 25, "probability": 0.16},
              {"label": "Half-point or larger increase", "value": 50, "probability": 0.05}
            ]
          }
        }
        """#
        let data = try makeDecoder().decode(FeedFuturesData.self, from: Data(json.utf8))

        for (tag, size) in [("default", DynamicTypeSize.large), ("largest", DynamicTypeSize.xxxLarge)] {
            let img = try renderCard390Light(
                HeatMapCardView(data: data, navigationPath: .constant(NavigationPath())),
                typeSize: size,
                height: tag == "largest" ? 560 : 460
            )
            let ocr = try recognizeText(in: img)
            let flat = ocr.replacingOccurrences(of: " | ", with: " ")
            XCTAssertFalse(ocr.contains("\u{2026}"), "RBNZ card truncated with ellipsis at \(tag): \(ocr)")
            for expected in [
                "Half-point or larger cut",
                "Quarter-point cut",
                "No change",
                "Quarter-point increase",
                "Half-point or larger increase",
            ] {
                XCTAssertTrue(flat.contains(expected), "Missing full tile label '\(expected)' at \(tag): \(flat)")
            }
        }
    }

    // MARK: - #14561 Item 3: Grey text replaced with secondary readable token

    func testDistributionCardViewUsesReadableSecondaryTextInsteadOfTextMutedForAllText() throws {
        let componentsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Components")

        let distSrc = try String(contentsOf: componentsDir.appendingPathComponent("DistributionCardView.swift"), encoding: .utf8)
        let lines = distSrc.components(separatedBy: .newlines)
        let textMutedForegrounds = lines.enumerated().filter { _, line in
            line.contains(".foregroundStyle(DS.textMuted)") || line.contains(".foregroundStyle(mutedInk)")
        }
        XCTAssertTrue(
            textMutedForegrounds.isEmpty,
            "DistributionCardView must not use DS.textMuted / mutedInk for text: lines \(textMutedForegrounds.map { $0.offset + 1 })"
        )

        let heatSrc = try String(contentsOf: componentsDir.appendingPathComponent("HeatMapCardView.swift"), encoding: .utf8)
        let heatLines = heatSrc.components(separatedBy: .newlines)
        let heatMuted = heatLines.enumerated().filter { _, line in
            line.contains("DS.textMuted")
        }
        XCTAssertTrue(
            heatMuted.isEmpty,
            "HeatMapCardView must not use DS.textMuted for labels or percentages: lines \(heatMuted.map { $0.offset + 1 })"
        )
    }

    func testDistributionCardAndRateCardRenderOptionalExportPictures() throws {
        let env = ProcessInfo.processInfo.environment
        guard let outDir = env["RENDER_14561_BUILD_DIR"] ?? env["TEST_RUNNER_RENDER_14561_BUILD_DIR"],
              !outDir.isEmpty else {
            return
        }
        let dir = URL(fileURLWithPath: outDir, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

        let rateJSON = #"""
        {
          "id": 9145611,
          "name": "Reserve Bank of New Zealand decision in December?",
          "llm_sport_category": "economics",
          "resolution_date": "2026-12-18T00:00:00Z",
          "top_outcomes": [{"id": 1, "name": "No change", "probability": 0.61, "rendered_percent": 61, "rank": 1}],
          "discover_card": {
            "suggested_format": "threshold_heatmap",
            "threshold_points": [
              {"label": "Half-point or larger cut", "value": -50, "probability": 0.04},
              {"label": "Quarter-point cut", "value": -25, "probability": 0.14},
              {"label": "No change", "value": 0, "probability": 0.61},
              {"label": "Quarter-point increase", "value": 25, "probability": 0.16},
              {"label": "Half-point or larger increase", "value": 50, "probability": 0.05}
            ]
          }
        }
        """#
        let rateData = try makeDecoder().decode(FeedFuturesData.self, from: Data(rateJSON.utf8))
        let rateImg = try renderCard390Light(
            HeatMapCardView(data: rateData, navigationPath: .constant(NavigationPath())),
            typeSize: .large,
            height: 460
        )
        try XCTUnwrap(rateImg.pngData()).write(to: dir.appendingPathComponent("14561-rate-tiles-after-390.png"))

        let distJSON = #"""
        {
          "id": 9145612,
          "name": "Central Bank Policy Outlook by Year End",
          "llm_sport_category": "economics",
          "resolution_date": "2026-12-31T00:00:00Z",
          "discover_card": {
            "suggested_format": "outcome_distribution",
            "remaining_outcome_count": 5,
            "distribution_outcomes": [
              {"label": "Hold Steady", "probability": 0.54, "rendered_percent": 54},
              {"label": "One Quarter-Point Cut", "probability": 0.24, "rendered_percent": 24},
              {"label": "Two Cuts Total", "probability": 0.12, "rendered_percent": 12},
              {"label": "One Quarter-Point Hike", "probability": 0.06, "rendered_percent": 6}
            ]
          }
        }
        """#
        let distData = try makeDecoder().decode(FeedFuturesData.self, from: Data(distJSON.utf8))
        let distImg = try renderCard390Light(
            DistributionCardView(data: distData, navigationPath: .constant(NavigationPath())),
            typeSize: .large,
            height: 420
        )
        try XCTUnwrap(distImg.pngData()).write(to: dir.appendingPathComponent("14561-distribution-contrast-after-390.png"))
    }

    // MARK: - Hosting & OCR

    private func renderCard390Light<Content: View>(
        _ content: Content,
        typeSize: DynamicTypeSize,
        height: CGFloat
    ) throws -> UIImage {
        let canvas = ZStack(alignment: .top) {
            DS.surface.ignoresSafeArea()
            content
                .padding(.horizontal, 16)
                .padding(.top, 16)
        }
        .environment(\.colorScheme, .light)

        let host = hostForMeasurement(canvas, at: typeSize)
        host.overrideUserInterfaceStyle = .light
        let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) }
            ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: height))
        window.frame = CGRect(x: 0, y: 0, width: 390, height: height)
        host.view.frame = window.bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 3.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: CGSize(width: 390, height: height), format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func recognizeText(in image: UIImage) throws -> String {
        let cg = try XCTUnwrap(image.cgImage)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        let handler = VNImageRequestHandler(cgImage: cg)
        try handler.perform([request])
        return (request.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " | ")
    }
}
#endif
