import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

@MainActor
final class GroupingMachineryLargerText12312Tests: XCTestCase {

    func testGroupingMachineryViewsHaveNoFixedNumericSystemFonts() throws {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let sourceURL = repoRoot
            .appendingPathComponent("ios/Bain Luck/Bain Luck/Components/GroupingMachineryViews12288.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)

        let fixedDigit = try NSRegularExpression(pattern: #"\.font\(\.system\(size:\s*\d+"#)
        for (idx, line) in source.components(separatedBy: .newlines).enumerated() {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("//") { continue }
            let range = NSRange(line.startIndex..<line.endIndex, in: line)
            XCTAssertTrue(
                fixedDigit.matches(in: line, range: range).isEmpty,
                "Line \(idx + 1) of GroupingMachineryViews12288.swift uses a fixed .font(.system(size: <digit>)): \(trimmed)"
            )
        }
    }

    #if DEBUG && canImport(UIKit)
    private func sampleMark(prob: Double, key: String = "kalshi", name: String = "Kalshi") -> SourceMark {
        SourceMark(
            state: .single,
            sources: [SourceMark.Source(key: key, name: name, probability: prob, observedAt: "2026-12-16T05:00:00Z")],
            settled: nil,
            method: nil,
            settlementNote: nil
        )
    }

    private func sampleChart() -> MachineryHistoryChartItem {
        MachineryHistoryChartItem(
            marketId: 8801,
            title: "Coastal Division Champion",
            startIso: "2026-09-01T00:00:00Z",
            endIso: "2026-12-15T00:00:00Z",
            yMin: 0,
            yMax: 100,
            moved: true,
            series: [
                MachineryHistorySeries(
                    outcomeId: 1,
                    name: "Harbor Falcons",
                    currentPct: 58,
                    color: "#059669",
                    points: [
                        MachineryHistorySeriesPoint(t: "2026-09-01T00:00:00Z", pct: 34),
                        MachineryHistorySeriesPoint(t: "2026-12-15T00:00:00Z", pct: 58)
                    ],
                    sourceMark: sampleMark(prob: 0.58)
                ),
                MachineryHistorySeries(
                    outcomeId: 2,
                    name: "Bay Pelicans",
                    currentPct: 29,
                    color: "#2563EB",
                    points: [
                        MachineryHistorySeriesPoint(t: "2026-09-01T00:00:00Z", pct: 46),
                        MachineryHistorySeriesPoint(t: "2026-12-15T00:00:00Z", pct: 29)
                    ],
                    sourceMark: sampleMark(prob: 0.29, key: "polymarket", name: "Polymarket")
                )
            ]
        )
    }

    private func sampleSpotlightBlock() -> MachineryVisualBlock {
        let outcomes = [
            MachineryOutcomeVisual(
                outcomeId: 10,
                marketId: 8802,
                name: "Jordan Mercer",
                probability: 0.44,
                renderedPercent: 44,
                art: MachinerySubjectArt(detail: "Coastal Stars", accentColor: "#059669"),
                sourceMark: sampleMark(prob: 0.44)
            ),
            MachineryOutcomeVisual(
                outcomeId: 11,
                marketId: 8802,
                name: "Avery Quinn",
                probability: 0.31,
                renderedPercent: 31,
                art: MachinerySubjectArt(detail: "Bay Wings", accentColor: "#2563EB"),
                sourceMark: sampleMark(prob: 0.31, key: "polymarket", name: "Polymarket")
            ),
            MachineryOutcomeVisual(
                outcomeId: 12,
                marketId: 8802,
                name: "Casey Vance",
                probability: 0.16,
                renderedPercent: 16,
                art: MachinerySubjectArt(detail: "Pine Peaks", accentColor: "#D97706"),
                sourceMark: sampleMark(prob: 0.16)
            ),
            MachineryOutcomeVisual(
                outcomeId: 13,
                marketId: 8802,
                name: "Devon Brooks",
                probability: 0.09,
                renderedPercent: 9,
                art: MachinerySubjectArt(detail: "River Club")
            )
        ]
        return MachineryVisualBlock(
            formId: .contenderSpotlight,
            initialVisibleLimit: 3,
            marketItems: [
                MachineryMarketVisualItem(
                    marketId: 8802,
                    title: "2027 Coastal League MVP",
                    scaleOrdered: false,
                    leaderOutcomeId: 10,
                    outcomes: outcomes
                )
            ]
        )
    }

    private func renderAndRecognize(
        _ content: some View,
        dynamicTypeSize: DynamicTypeSize,
        height: CGFloat,
        captureName: String
    ) async throws -> String {
        let size = CGSize(width: 390, height: height)
        let host = UIHostingController(
            rootView: NavigationStack {
                ScrollView {
                    content
                        .padding(16)
                }
                .background(Color.pageBackground)
            }
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.timeZone, TimeZone(identifier: "America/Los_Angeles")!)
            .frame(width: size.width, height: size.height, alignment: .top)
        )
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        let window = UIWindow(frame: CGRect(origin: .zero, size: size))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        host.view.layoutIfNeeded()
        try await Task.sleep(for: .milliseconds(75))
        host.view.layoutIfNeeded()

        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        format.opaque = true
        let image = UIGraphicsImageRenderer(size: size, format: format).image { _ in
            _ = host.view.drawHierarchy(in: CGRect(origin: .zero, size: size), afterScreenUpdates: true)
        }

        if FileManager.default.fileExists(atPath: "/tmp/bf-12312-grouping-renders/.capture"),
           let png = image.pngData() {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-12312-grouping-renders/\(captureName).png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }

    func testGroupingMachineryChartAndSpotlightRenderUnclippedAt390PtAccessibility5() async throws {
        let content = VStack(alignment: .leading, spacing: 16) {
            MachineryHistoryChartCardView(chart: sampleChart(), compact: false)
            MachinerySectionBlockView(visualBlock: sampleSpotlightBlock(), members: [])
        }
        let ocr = try await renderAndRecognize(
            content,
            dynamicTypeSize: .accessibility5,
            height: 2150,
            captureName: "grouping-machinery-ax5-390"
        )
        for expected in ["Coastal Division Champion", "Harbor Falcons", "58%", "100%", "50%", "0%", "Jordan Mercer", "44%", "Avery Quinn", "31%", "Casey Vance", "16%"] {
            XCTAssertTrue(ocr.contains(expected), "Missing '\(expected)' in AX5 GroupingMachinery OCR: \(ocr)")
        }
        XCTAssertFalse(ocr.contains("…"), "AX5 GroupingMachinery truncated text in OCR: \(ocr)")
    }

    func testGroupingMachineryColumnSpotlightRendersUnclippedAtXXLarge390Pt() async throws {
        let content = MachinerySectionBlockView(visualBlock: sampleSpotlightBlock(), members: [])
        let ocr = try await renderAndRecognize(
            content,
            dynamicTypeSize: .xxLarge,
            height: 900,
            captureName: "grouping-machinery-column-xxl-390"
        )
        for expected in ["#1", "44%", "Jordan Mercer", "Coastal Stars", "#2", "31%", "Avery Quinn", "#3", "16%", "Casey Vance"] {
            XCTAssertTrue(ocr.contains(expected), "Missing '\(expected)' in xxLarge 3-col spotlight OCR: \(ocr)")
        }
        XCTAssertFalse(ocr.contains("…"), "xxLarge 3-col spotlight truncated text in OCR: \(ocr)")
    }
    #endif
}
