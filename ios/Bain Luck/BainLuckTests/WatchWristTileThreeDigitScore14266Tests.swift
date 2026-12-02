import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14266 — A finished three-digit game on the Watch wrist tile (`WatchWristTileView12616`)
/// must never truncate its score to `"125–…"` at 41 mm (176 pt), 45 mm (198 pt), or 49 mm (205 pt).
@MainActor
final class WatchWristTileThreeDigitScore14266Tests: XCTestCase {
    private struct FinishedGameSpec {
        let slug: String
        let awayTeam: String
        let homeTeam: String
        let awayAbbr: String
        let homeAbbr: String
        let sportKey: String
        let awayScore: Int
        let homeScore: Int
        let prematchAwayProbability: Double
        let prematchHomeProbability: Double
        let awayPrimaryColor: String?
        let homePrimaryColor: String?

        var winnerScore: String { "\(max(awayScore, homeScore))" }
        var loserScore: String { "\(min(awayScore, homeScore))" }
    }

    private let games: [FinishedGameSpec] = [
        FinishedGameSpec(
            slug: "bos-125-101",
            awayTeam: "Boston Celtics",
            homeTeam: "Dallas Mavericks",
            awayAbbr: "BOS",
            homeAbbr: "DAL",
            sportKey: "basketball_nba",
            awayScore: 125,
            homeScore: 101,
            prematchAwayProbability: 0.575,
            prematchHomeProbability: 0.425,
            awayPrimaryColor: "#007A33",
            homePrimaryColor: "#00538C"
        ),
        FinishedGameSpec(
            slug: "wsh-148-142",
            awayTeam: "Washington Wizards",
            homeTeam: "Oklahoma City Thunder",
            awayAbbr: "WSH",
            homeAbbr: "OKC",
            sportKey: "basketball_nba",
            awayScore: 142,
            homeScore: 148,
            prematchAwayProbability: 0.59,
            prematchHomeProbability: 0.41,
            awayPrimaryColor: "#002B5C",
            homePrimaryColor: "#007AC1"
        ),
        FinishedGameSpec(
            slug: "ucla-112-104",
            awayTeam: "UCLA Bruins",
            homeTeam: "UConn Huskies",
            awayAbbr: "UCLA",
            homeAbbr: "CONN",
            sportKey: "basketball_ncaab",
            awayScore: 112,
            homeScore: 104,
            prematchAwayProbability: 0.45,
            prematchHomeProbability: 0.55,
            awayPrimaryColor: "#2774AE",
            homePrimaryColor: "#000E2F"
        ),
    ]

    private let watchCases: [(name: String, caseWidth: CGFloat)] = [
        ("41mm", 176),
        ("45mm", 198),
        ("49mm", 205),
    ]

    private func buildFinalTile(_ spec: FinishedGameSpec) -> WatchWristTileModel12616 {
        WatchWristTileModel12616.build(
            WatchWristTileInput12616(
                homeTeam: spec.homeTeam,
                awayTeam: spec.awayTeam,
                homeServedAbbreviation: spec.homeAbbr,
                awayServedAbbreviation: spec.awayAbbr,
                sportKey: spec.sportKey,
                isFinal: true,
                homeScore: spec.homeScore,
                awayScore: spec.awayScore,
                prematchHomeProbability: spec.prematchHomeProbability,
                prematchAwayProbability: spec.prematchAwayProbability,
                homePrimaryColor: spec.homePrimaryColor,
                awayPrimaryColor: spec.awayPrimaryColor
            ),
            now: Date(timeIntervalSince1970: 1_794_000_000)
        )
    }

    private func renderAndRecognize(
        _ model: WatchWristTileModel12616,
        contentWidth: CGFloat,
        dynamicTypeSize: DynamicTypeSize
    ) throws -> (UIImage, [String]) {
        let tile = WatchWristTileView12616(
            model: model,
            isAccessibilitySize: dynamicTypeSize.isAccessibilitySize
        ) {
            Image(systemName: "bookmark.fill")
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(.orange)
                .accessibilityHidden(true)
        }
        let wrapped = tile
            .frame(width: contentWidth)
            .padding(8)
            .background(Color.black)
            .environment(\.colorScheme, .dark)
            .ignoresSafeArea()

        let host = hostForMeasurement(wrapped, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = .dark
        let fitted = host.sizeThatFits(in: CGSize(width: contentWidth + 16, height: 1200))
        host.view.frame = CGRect(
            origin: .zero,
            size: CGSize(width: ceil(contentWidth + 16), height: ceil(max(fitted.height, 44)))
        )

        let window: UIWindow
        if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first {
            window = UIWindow(windowScene: scene)
        } else {
            window = UIWindow(frame: host.view.frame)
        }
        window.frame = host.view.frame
        window.overrideUserInterfaceStyle = .dark
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.2)
        repeat {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < until

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        let img = UIGraphicsImageRenderer(bounds: host.view.bounds, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        try VNImageRequestHandler(cgImage: XCTUnwrap(img.cgImage), options: [:]).perform([req])
        let lines = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
        return (img, lines)
    }

    private func exportPNGIfRequested(_ image: UIImage, name: String) throws {
        let env = ProcessInfo.processInfo.environment
        guard let dir = env["BAINLUCK_WATCH_14266_RENDER_DIR"], !dir.isEmpty else { return }
        let prefix = env["BAINLUCK_WATCH_14266_PREFIX"].flatMap { $0.isEmpty ? nil : $0 } ?? "after"
        let outDir = URL(fileURLWithPath: dir, isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: outDir.appendingPathComponent("\(prefix)-\(name).png"))
    }

    private func assertNoScoreTruncation(
        lines: [String],
        spec: FinishedGameSpec,
        label: String
    ) {
        let normalized = lines
            .joined(separator: "\n")
            .replacingOccurrences(of: "\u{2013}", with: "-")
        XCTAssertTrue(
            normalized.contains(spec.winnerScore) && normalized.contains(spec.loserScore),
            "\(label) did not render full score \(spec.winnerScore)-\(spec.loserScore). OCR:\n\(normalized)"
        )
        XCTAssertFalse(
            normalized.contains("…") || normalized.contains("..."),
            "\(label) rendered ellipsis truncation. OCR:\n\(normalized)"
        )
    }

    func testFinishedThreeDigitScoresFitAt41mm45mmAnd49mm() throws {
        var failures: [String] = []
        for spec in games {
            let model = buildFinalTile(spec)
            XCTAssertEqual(model.heroFigureText, "\(spec.winnerScore)\u{2013}\(spec.loserScore)")
            if spec.slug == "bos-125-101" {
                XCTAssertEqual(model.supportingLine, "Pregame 58%")
            }

            for watchCase in watchCases {
                let contentWidth = watchCase.caseWidth - 12 // WatchPinnedHomeView12640 uses .padding(.horizontal, 6)
                let (image, lines) = try renderAndRecognize(
                    model,
                    contentWidth: contentWidth,
                    dynamicTypeSize: .large
                )
                try exportPNGIfRequested(image, name: "\(watchCase.name)-\(spec.slug)")

                let normalized = lines
                    .joined(separator: "\n")
                    .replacingOccurrences(of: "\u{2013}", with: "-")
                if !(normalized.contains(spec.winnerScore) && normalized.contains(spec.loserScore))
                    || normalized.contains("…")
                    || normalized.contains("...") {
                    failures.append("\(watchCase.name) \(spec.slug): OCR=[\(normalized.replacingOccurrences(of: "\n", with: " | "))]")
                }
            }
        }
        XCTAssertTrue(
            failures.isEmpty,
            "Three-digit Watch wrist tile score truncated:\n" + failures.joined(separator: "\n")
        )
    }

    func testFinishedThreeDigitScoreFitsAt41mmLargestNonAccessibilityDynamicType() throws {
        let spec = games[0]
        let model = buildFinalTile(spec)
        let contentWidth: CGFloat = 176 - 12
        let (image, lines) = try renderAndRecognize(
            model,
            contentWidth: contentWidth,
            dynamicTypeSize: .xxxLarge
        )
        try exportPNGIfRequested(image, name: "41mm-xxxLarge-\(spec.slug)")
        assertNoScoreTruncation(lines: lines, spec: spec, label: "41mm .xxxLarge \(spec.slug)")
    }

    func testLongestWinnerNamesNeverTruncateAt41mmLargestTextSizes() throws {
        let longCases: [(spec: FinishedGameSpec, slugPrefix: String)] = [
            (
                FinishedGameSpec(
                    slug: "mississippi-state-118-104",
                    awayTeam: "Mississippi State Bulldogs",
                    homeTeam: "Alabama Crimson Tide",
                    awayAbbr: "MSST",
                    homeAbbr: "ALA",
                    sportKey: "basketball_ncaab",
                    awayScore: 118,
                    homeScore: 104,
                    prematchAwayProbability: 0.62,
                    prematchHomeProbability: 0.38,
                    awayPrimaryColor: "#660000",
                    homePrimaryColor: "#9E1B32"
                ),
                "41mm"
            ),
            (
                FinishedGameSpec(
                    slug: "timberwolves-125-101",
                    awayTeam: "Minnesota Timberwolves",
                    homeTeam: "Portland Trail Blazers",
                    awayAbbr: "MIN",
                    homeAbbr: "POR",
                    sportKey: "basketball_nba",
                    awayScore: 125,
                    homeScore: 101,
                    prematchAwayProbability: 0.68,
                    prematchHomeProbability: 0.32,
                    awayPrimaryColor: "#0C2340",
                    homePrimaryColor: "#E03A3E"
                ),
                "41mm"
            ),
        ]

        let sizeCases: [(label: String, dynamicTypeSize: DynamicTypeSize)] = [
            ("xxxLarge", .xxxLarge),
            ("ax5", .accessibility5),
        ]

        let contentWidth: CGFloat = 176 - 12
        var failures: [String] = []

        for entry in longCases {
            let model = buildFinalTile(entry.spec)
            XCTAssertEqual(model.heroFigureText, "\(entry.spec.winnerScore)\u{2013}\(entry.spec.loserScore)")
            for sizeCase in sizeCases {
                let (image, lines) = try renderAndRecognize(
                    model,
                    contentWidth: contentWidth,
                    dynamicTypeSize: sizeCase.dynamicTypeSize
                )
                try exportPNGIfRequested(
                    image,
                    name: "\(entry.slugPrefix)-\(sizeCase.label)-\(entry.spec.slug)"
                )

                let joined = lines.joined(separator: "\n")
                let normalizedScores = joined.replacingOccurrences(of: "\u{2013}", with: "-")
                let normalizedSingleLine = joined
                    .replacingOccurrences(of: "\n", with: " ")
                    .lowercased()
                let lowerTokens = Set(
                    lines
                        .flatMap { $0.components(separatedBy: .whitespacesAndNewlines) }
                        .map { $0.trimmingCharacters(in: CharacterSet.punctuationCharacters).lowercased() }
                        .filter { !$0.isEmpty }
                )
                let hyphenatedBreaks = lines.filter { line in
                    let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard trimmed.hasSuffix("-") else { return false }
                    let chars = Array(trimmed)
                    return chars.count >= 2 && chars[chars.count - 2].isLetter
                }

                let hasEllipsis = joined.contains("…") || joined.contains("...")
                let hasScores = normalizedScores.contains(entry.spec.winnerScore)
                    && normalizedScores.contains(entry.spec.loserScore)
                let leaderWords = model.leaderName
                    .lowercased()
                    .components(separatedBy: .whitespacesAndNewlines)
                    .filter { !$0.isEmpty }
                let hasIntactLeaderName = !leaderWords.isEmpty
                    && leaderWords.allSatisfy { lowerTokens.contains($0) }
                    && normalizedSingleLine.contains(model.leaderName.lowercased())
                let hasIntactAbbreviation = lowerTokens.contains(model.leaderAbbreviation.lowercased())

                if hasEllipsis || !hyphenatedBreaks.isEmpty || !hasScores || !(hasIntactLeaderName || hasIntactAbbreviation) {
                    failures.append(
                        "\(entry.slugPrefix)-\(sizeCase.label)-\(entry.spec.slug) "
                            + "(leader='\(model.leaderName)' abbr='\(model.leaderAbbreviation)' "
                            + "ellipsis=\(hasEllipsis) hyphen=\(hyphenatedBreaks) scores=\(hasScores) "
                            + "intactName=\(hasIntactLeaderName) intactAbbr=\(hasIntactAbbreviation)): "
                            + "OCR=[\(joined.replacingOccurrences(of: "\n", with: " | "))]"
                    )
                }
            }
        }

        XCTAssertTrue(
            failures.isEmpty,
            "Longest winner name truncated at 41mm largest text sizes:\n" + failures.joined(separator: "\n")
        )
    }
}
