import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

@MainActor
final class DiscoverPairedMetricCardLargerText12312Tests: XCTestCase {

    func testDiscoverPairedMetricCardHasNoFixedNumericSystemFonts() throws {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let sourceURL = repoRoot
            .appendingPathComponent("ios/Bain Luck/Bain Luck/Components/DiscoverPairedMetricCardView.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)

        let fixedDigit = try NSRegularExpression(pattern: #"\.font\(\.system\(size:\s*\d+"#)
        for (idx, line) in source.components(separatedBy: .newlines).enumerated() {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("//") { continue }
            let range = NSRange(line.startIndex..<line.endIndex, in: line)
            XCTAssertTrue(
                fixedDigit.matches(in: line, range: range).isEmpty,
                "Line \(idx + 1) of DiscoverPairedMetricCardView.swift uses a fixed .font(.system(size: <digit>)): \(trimmed)"
            )
        }
    }

    #if DEBUG && canImport(UIKit)
    private func renderAX5(_ view: some View, height: CGFloat, captureName: String) async throws -> (image: UIImage, ocr: String) {
        let size = CGSize(width: 390, height: height)
        let host = UIHostingController(
            rootView: NavigationStack {
                ScrollView {
                    view
                        .padding(16)
                }
                .background(Color.pageBackground)
            }
            .environment(\.dynamicTypeSize, .accessibility5)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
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

        if FileManager.default.fileExists(atPath: "/tmp/bf-12312-paired-renders/.capture"),
           let png = image.pngData() {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-12312-paired-renders/\(captureName).png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        return (image, ocr)
    }

    private func sampleMark(prob: Double, source: String = "kalshi", name: String = "Kalshi") -> SourceMark {
        SourceMark(
            state: .single,
            sources: [SourceMark.Source(key: source, name: name, probability: prob, observedAt: "2026-12-16T05:00:00Z")],
            settled: nil,
            method: nil,
            settlementNote: nil
        )
    }

    func testDiscoverPairedMetricBarsRenderUnclippedAt390PtAccessibility5() async throws {
        let entries = [
            PairedSubjectEntry(
                subjectKey: "northbound-pictures",
                subject: "Northbound Pictures",
                detail: "Cedar Lane Studio",
                stage1MarketId: 8001,
                stage1Probability: 0.92,
                stage1SourceMark: sampleMark(prob: 0.92),
                stage2MarketId: 8002,
                stage2Probability: 0.58,
                stage2SourceMark: sampleMark(prob: 0.58, source: "polymarket", name: "Polymarket")
            ),
            PairedSubjectEntry(
                subjectKey: "lantern-harbor",
                subject: "Lantern Harbor",
                detail: "Beacon Works",
                stage1MarketId: 8001,
                stage1Probability: 0.85,
                stage1SettledState: "yes",
                stage1SourceMark: sampleMark(prob: 1.0),
                stage2MarketId: 8002,
                stage2Probability: 0.31,
                stage2SourceMark: sampleMark(prob: 0.31)
            ),
            PairedSubjectEntry(
                subjectKey: "silver-compass",
                subject: "Silver Compass",
                detail: "Maple Press",
                stage1MarketId: 8001,
                stage1Probability: 0.14,
                stage1SettledState: "no",
                stage1SourceMark: sampleMark(prob: 0.0),
                stage2MarketId: 8002,
                stage2Probability: 0.12,
                stage2SourceMark: sampleMark(prob: 0.12)
            ),
            PairedSubjectEntry(
                subjectKey: "glass-meadow",
                subject: "Glass Meadow",
                detail: "Pinecrest Film",
                stage1MarketId: 8001,
                stage1Probability: nil,
                stage2MarketId: 8002,
                stage2Probability: nil,
                missingStage1Reason: "Not open",
                missingStage2Reason: "Awaiting quote"
            ),
            PairedSubjectEntry(
                subjectKey: "redwood-train",
                subject: "Redwood Train",
                detail: "Summit Guild",
                stage1MarketId: 8001,
                stage1Probability: 0.41,
                stage2MarketId: 8002,
                stage2Probability: 0.05
            )
        ]

        let set = PairedMetricSet(
            setId: "coastal-film-2027",
            category: "entertainment",
            kicker: "COASTAL FILM HONORS 2027",
            title: "Northbound Pictures leads Feature Film",
            subtitle: "",
            stage1Label: "Nominated (Critics Circle)",
            stage2Label: "Wins Feature Film Prize",
            stage1SettledYesLabel: "Nominated",
            stage1SettledNoLabel: "Missed cut",
            entries: entries,
            preferredVisualForm: "paired_bars_top5_expandable",
            stage1Market: PairedStageMarketRef(id: 8001),
            stage2Market: PairedStageMarketRef(id: 8002),
            stage1Settled: true
        )

        let card = DiscoverPairedMetricCardView(
            set: set,
            form: .pairedBarsTop5Expandable,
            collapsedCount: 4,
            allowsRouteLinks: true,
            containerDestination: ("coastal-film-2027", "Coastal Honors 2027"),
            onOpenMarket: { _ in },
            onOpenCollection: { _, _ in }
        )

        let (_, ocr) = try await renderAX5(card, height: 2250, captureName: "paired-bars-ax5-390")
        for expected in ["COASTAL FILM HONORS 2027", "Northbound Pictures", "92%", "58%", "Lantern Harbor", "31%", "Glass Meadow", "Awaiting quote", "Show all 5", "Wins Feature Film Prize"] {
            XCTAssertTrue(ocr.contains(expected), "Missing '\(expected)' in AX5 DiscoverPairedMetricCard bars OCR: \(ocr)")
        }
        XCTAssertFalse(ocr.contains("…"), "AX5 DiscoverPairedMetricCard bars truncated text in OCR: \(ocr)")
    }

    func testDiscoverPairedMetricPodiumAndTiersRenderUnclippedAt390PtAccessibility5() async throws {
        let entries = [
            PairedSubjectEntry(
                subjectKey: "harbor-falcons",
                subject: "Harbor Falcons",
                detail: "Coast Division",
                stage1MarketId: 9001,
                stage1Probability: 0.91,
                stage1SourceMark: sampleMark(prob: 0.91),
                stage2MarketId: 9002,
                stage2Probability: 0.44,
                stage2SourceMark: sampleMark(prob: 0.44, source: "polymarket", name: "Polymarket")
            ),
            PairedSubjectEntry(
                subjectKey: "bay-pelicans",
                subject: "Bay Pelicans",
                detail: "North Division",
                stage1MarketId: 9001,
                stage1Probability: 0.84,
                stage1SourceMark: sampleMark(prob: 0.84),
                stage2MarketId: 9002,
                stage2Probability: 0.29,
                stage2SourceMark: sampleMark(prob: 0.29, source: "polymarket", name: "Polymarket")
            ),
            PairedSubjectEntry(
                subjectKey: "valley-wolves",
                subject: "Valley Wolves",
                detail: "West Division",
                stage1MarketId: 9001,
                stage1Probability: 0.76,
                stage1SourceMark: sampleMark(prob: 0.76),
                stage2MarketId: 9002,
                stage2Probability: 0.16,
                stage2SourceMark: sampleMark(prob: 0.16)
            ),
            PairedSubjectEntry(
                subjectKey: "ridge-stags",
                subject: "Ridge Stags",
                detail: "East Division",
                stage1MarketId: 9001,
                stage1Probability: 0.72,
                stage1SourceMark: sampleMark(prob: 0.72),
                stage2MarketId: 9002,
                stage2Probability: 0.08,
                stage2SourceMark: sampleMark(prob: 0.08, source: "polymarket", name: "Polymarket")
            ),
            PairedSubjectEntry(
                subjectKey: "canyon-hawks",
                subject: "Canyon Hawks",
                detail: "South Division",
                stage1MarketId: 9001,
                stage1Probability: 0.48,
                stage1SourceMark: sampleMark(prob: 0.48),
                stage2MarketId: 9002,
                stage2Probability: 0.03,
                stage2SourceMark: sampleMark(prob: 0.03)
            )
        ]

        let set = PairedMetricSet(
            setId: "pacific-cup-2027",
            category: "sports",
            kicker: "PACIFIC LEAGUE 2027",
            title: "Harbor Falcons top Pacific Cup",
            subtitle: "Sorted by cup win %, ties broken by playoffs %",
            stage1Label: "Make Playoffs",
            stage2Label: "Win Cup",
            stage1SettledYesLabel: "Playoffs",
            stage1SettledNoLabel: "Eliminated",
            entries: entries,
            preferredVisualForm: "podium_and_tiers",
            stage1Market: PairedStageMarketRef(id: 9001),
            stage2Market: PairedStageMarketRef(id: 9002),
            stage1Settled: false
        )

        let card = DiscoverPairedMetricCardView(
            set: set,
            form: .podiumAndTiers,
            allowsRouteLinks: true,
            containerDestination: ("pacific-league-2027", "Pacific League 2027"),
            onOpenMarket: { _ in },
            onOpenCollection: { _, _ in }
        )

        let (_, ocr) = try await renderAX5(card, height: 2250, captureName: "paired-podium-tiers-ax5-390")
        for expected in ["PACIFIC LEAGUE 2027", "#1 LEADER", "Harbor Falcons", "44%", "#2 CHASER", "Bay Pelicans", "#3 CONTENDER", "Valley Wolves", "Ridge Stags", "72%", "8%", "Canyon Hawks", "48%", "3%"] {
            XCTAssertTrue(ocr.contains(expected), "Missing '\(expected)' in AX5 DiscoverPairedMetricCard podium+tiers OCR: \(ocr)")
        }
        XCTAssertFalse(ocr.contains("…"), "AX5 DiscoverPairedMetricCard podium+tiers truncated text in OCR: \(ocr)")
    }
    #endif
}
