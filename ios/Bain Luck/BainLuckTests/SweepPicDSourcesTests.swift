import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the source sheet and the ranked team bars, decoded from the answer
/// shape the server sends (`recorded_at` on a source, `art` on a ranked row), with made-up data.
@MainActor
final class SweepPicDSourcesTests: XCTestCase {
    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    func testSourceSheetWithTimesAndOneMissing() throws {
        let iso = ISO8601DateFormatter()
        let now = Date()
        let stored = iso.string(from: now.addingTimeInterval(-12 * 60))
        let dayBefore = iso.string(from: now.addingTimeInterval(-26 * 3600))
        let read = iso.string(from: now.addingTimeInterval(-5 * 60))
        let json = """
        {
          "state": "blend",
          "sources": [
            {"key": "betting", "name": "Sportsbooks", "probability": 0.63, "observed_at": "\(read)", "count": 6},
            {"key": "kalshi", "name": "Kalshi", "probability": 0.61, "observed_at": null, "reason": "observation_unknown", "recorded_at": "\(stored)"},
            {"key": "polymarket", "name": "Polymarket", "probability": 0.60, "observed_at": null, "reason": "observation_unknown", "recorded_at": "\(dayBefore)"},
            {"key": "espn", "name": "ESPN", "probability": 0.64, "observed_at": null, "reason": "observation_unknown"}
          ]
        }
        """
        let mark = try decoder().decode(SourceMark.self, from: Data(json.utf8))
        for (scheme, tag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let shot = SweepShot1223(
                SourceMarkSheet(
                    mark: mark,
                    number: 0.62,
                    renderedPercent: 62,
                    subject: "Harbor City Comets",
                    subtitle: "Cedar Valley Owls at Harbor City Comets"
                ),
                height: 620,
                scheme: scheme
            )
            try shot.save("source-sheet-\(tag)")
            if tag == "light" { try SweepShot1223.saveText(shot.spokenStops(), "source-sheet-spoken") }
            shot.close()
        }
    }

    private func logo(_ color: UIColor, _ letter: String) -> UIImage {
        UIGraphicsImageRenderer(size: CGSize(width: 96, height: 96)).image { ctx in
            color.setFill()
            ctx.cgContext.fillEllipse(in: CGRect(x: 4, y: 4, width: 88, height: 88))
            let words: [NSAttributedString.Key: Any] = [
                .font: UIFont.systemFont(ofSize: 48, weight: .heavy),
                .foregroundColor: UIColor.white,
            ]
            (letter as NSString).draw(at: CGPoint(x: 32, y: 18), withAttributes: words)
        }
    }

    func testRankedTeamBars() throws {
        let json = """
        {
          "id": 915083,
          "name": "North Division winner",
          "sport": "americanfootball_nfl",
          "sport_name": "NFL",
          "llm_sport_category": "football",
          "source": "kalshi",
          "source_count": 2,
          "sources": ["kalshi", "polymarket"],
          "status": "open",
          "confidence_tier": "high",
          "outcome_count": 8,
          "top_outcomes": [],
          "discover_card": {
            "suggested_format": "outcome_distribution",
            "bundle_candidate": false,
            "remaining_outcome_count": 4,
            "distribution_outcomes": [
              {"label": "Harbor City Gulls", "probability": 0.41, "rendered_percent": 41, "movement": null,
               "art": {"url": "https://logos.example.com/gulls.png", "kind": "team_logo", "detail": "HCG", "accent_color": "#0A5C8F"}},
              {"label": "Lakeside Comets", "probability": 0.29, "rendered_percent": 29, "movement": null,
               "art": {"url": "https://logos.example.com/comets.png", "kind": "team_logo", "detail": "LAC", "accent_color": "#FFFFFF"}},
              {"label": "Cedar Valley Owls", "probability": 0.18, "rendered_percent": 18, "movement": null,
               "art": {"url": "https://logos.example.com/owls.png", "kind": "team_logo", "detail": "CVO", "accent_color": "#0A2343"}},
              {"label": "Saltmarsh Herons", "probability": 0.12, "rendered_percent": 12, "movement": null}
            ]
          }
        }
        """
        let futures = try decoder().decode(FeedFuturesData.self, from: Data(json.utf8))
        let pictures: [String: PairedPlatformImage] = [
            "https://logos.example.com/gulls.png": logo(.systemBlue, "H"),
            "https://logos.example.com/comets.png": logo(.systemGray, "L"),
            "https://logos.example.com/owls.png": logo(.systemIndigo, "C"),
        ]
        let suite = "SweepPicD.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        for (scheme, tag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let shot = SweepShot1223(
                DistributionCardView(data: futures, navigationPath: .constant(NavigationPath()))
                    .padding(12)
                    .frame(maxHeight: .infinity, alignment: .top)
                    .background(scheme == .dark ? Color.groupedBackground : DS.surface)
                    .environment(\.machineryPreloadedImages12288, pictures)
                    .environmentObject(pins),
                height: 420,
                scheme: scheme
            )
            try shot.save("ranked-bars-\(tag)")
            if tag == "light" { try SweepShot1223.saveText(shot.spokenStops(), "ranked-bars-spoken") }
            shot.close()
        }
    }
}
