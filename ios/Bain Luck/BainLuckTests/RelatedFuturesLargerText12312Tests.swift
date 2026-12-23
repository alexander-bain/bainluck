import XCTest
#if DEBUG && canImport(UIKit)
import SwiftUI
import UIKit
import Vision
#endif
@testable import Bain_Luck

@MainActor
final class RelatedFuturesLargerText12312Tests: XCTestCase {

    func testRelatedFuturesViewHasNoFixedOrTernaryNumericSystemFonts() throws {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let sourceURL = repoRoot
            .appendingPathComponent("ios/Bain Luck/Bain Luck/Components/RelatedFuturesView.swift")
        let source = try String(contentsOf: sourceURL, encoding: .utf8)

        let lines = source.components(separatedBy: .newlines)
        let fixedDigit = try NSRegularExpression(pattern: #"\.font\(\.system\(size:\s*\d+"#)
        let ternaryFallback = try NSRegularExpression(pattern: #"\.font\(\.system\(size:\s*isAX\s*\?"#)
        for (idx, line) in lines.enumerated() {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("//") { continue }
            let range = NSRange(line.startIndex..<line.endIndex, in: line)
            XCTAssertTrue(
                fixedDigit.matches(in: line, range: range).isEmpty,
                "Line \(idx + 1) of RelatedFuturesView.swift uses a fixed .font(.system(size: <digit>)): \(trimmed)"
            )
            XCTAssertTrue(
                ternaryFallback.matches(in: line, range: range).isEmpty,
                "Line \(idx + 1) of RelatedFuturesView.swift keeps an isAX ternary instead of direct @ScaledMetric: \(trimmed)"
            )
        }
    }

    #if DEBUG && canImport(UIKit)
    func testRelatedFuturesViewRendersUnclippedAt390PtAccessibility5() async throws {
        let json = """
        {
          "event_id": 812312,
          "home_team": "Bay Pelicans",
          "away_team": "Harbor Falcons",
          "home_team_futures": [
            {
              "market_id": 7001,
              "market_name": "Bay Pelicans to win 2027 Coastal Championship?",
              "clean_label": "Coastal Championship",
              "display_category": "championship",
              "source": "kalshi",
              "outcome_id": 101,
              "outcome_name": "Bay Pelicans",
              "probability": 0.44,
              "probability_change_24h": 0.04,
              "rank": 2
            },
            {
              "market_id": 7002,
              "market_name": "MVP Winner 2027",
              "clean_label": "MVP Award",
              "display_category": "award",
              "source": "kalshi",
              "outcome_id": 102,
              "outcome_name": "Jordan Mercer",
              "probability": 0.28,
              "probability_change_24h": 0.02
            },
            {
              "market_id": 7003,
              "market_name": "Will Alex Vance be traded before deadline?",
              "clean_label": "Trade Watch: Alex Vance",
              "display_category": "trade",
              "source": "kalshi",
              "outcome_id": 103,
              "outcome_name": "Yes",
              "probability": 0.35
            }
          ],
          "away_team_futures": [
            {
              "market_id": 7004,
              "market_name": "Harbor Falcons to win 2027 Coastal Championship?",
              "clean_label": "Coastal Championship",
              "display_category": "championship",
              "source": "polymarket",
              "outcome_id": 201,
              "outcome_name": "Harbor Falcons",
              "probability": 0.56,
              "probability_change_24h": -0.02,
              "rank": 1
            }
          ],
          "shared_futures": [
            {
              "market_id": 7005,
              "market_name": "1st Quarter Leader - Harbor Falcons vs. Bay Pelicans",
              "clean_label": "1st Quarter Leader",
              "display_category": "novelty",
              "source": "kalshi",
              "outcome_id": 301,
              "outcome_name": "Harbor Falcons",
              "probability": 0.58
            },
            {
              "market_id": 7005,
              "market_name": "1st Quarter Leader - Harbor Falcons vs. Bay Pelicans",
              "clean_label": "1st Quarter Leader",
              "display_category": "novelty",
              "source": "kalshi",
              "outcome_id": 302,
              "outcome_name": "Bay Pelicans",
              "probability": 0.42
            }
          ],
          "series_markets": [
            {
              "market_id": 7006,
              "market_name": "Series Winner - Harbor Falcons vs. Bay Pelicans",
              "source": "kalshi",
              "outcomes": [
                {"outcome_id": 401, "name": "Yes", "probability": 0.55, "probability_change_24h": 0.03},
                {"outcome_id": 402, "name": "No", "probability": 0.45, "probability_change_24h": -0.03}
              ]
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let response = try dec.decode(RelatedFuturesResponse.self, from: Data(json.utf8))

        let view = NavigationStack {
            ScrollView {
                RelatedFuturesView(
                    eventId: 812312,
                    awayTeamColor: .blue,
                    homeTeamColor: .orange,
                    awayTeam: "Harbor Falcons",
                    homeTeam: "Bay Pelicans",
                    sportKey: "basketball_nba",
                    preloadedData: response
                )
                .padding()
            }
            .background(Color.pageBackground)
        }
        .environmentObject(NavigationCoordinator())
        .environmentObject(PinManager())
        .environment(\.horizontalSizeClass, .compact)
        .environment(\.colorScheme, .light)

        let size = CGSize(width: 390, height: 2400)
        let host = hostForMeasurement(view.frame(width: size.width, height: size.height, alignment: .top), at: .accessibility5)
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

        if FileManager.default.fileExists(atPath: "/tmp/bf-12312-related-renders/.capture"),
           let png = image.pngData() {
            try png.write(to: URL(fileURLWithPath: "/tmp/bf-12312-related-renders/related-futures-ax5-390.png"))
        }

        let cg = try XCTUnwrap(image.cgImage)
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let joined = (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")

        for expected in ["Season", "Futures", "SERIES", "Harbor Falcons", "55%", "45%", "AWARDS", "Jordan Mercer", "28%", "TRADE WATCH", "35%", "Browse", "related markets"] {
            XCTAssertTrue(joined.contains(expected), "Missing '\(expected)' in AX5 RelatedFuturesView OCR: \(joined)")
        }
        XCTAssertFalse(joined.contains("…"), "AX5 RelatedFuturesView truncated text in OCR: \(joined)")
    }
    #endif
}
