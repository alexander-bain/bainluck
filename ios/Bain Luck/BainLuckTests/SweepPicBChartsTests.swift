import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the market page's chart with made-up data.
@MainActor
final class SweepPicBChartsTests: XCTestCase {
    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-09T20:00:00Z")!

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func market(_ outcomes: [[String: Any]], name: String = "Made-up Award Winner") throws -> FuturesMarketDetail {
        let payload: [String: Any] = [
            "id": 70239553,
            "name": name,
            "category": "entertainment",
            "llm_sport_category": "entertainment",
            "status": "active",
            "source": "polymarket",
            "mutually_exclusive": true,
            "outcomes": outcomes,
        ]
        return try decoder().decode(FuturesMarketDetail.self, from: JSONSerialization.data(withJSONObject: payload))
    }

    /// One reading every two hours over the last seven days, each option walking a little.
    private func timeline(
        _ options: [(id: Int, name: String, start: Double, end: Double)],
        drawn: Set<String>,
        readings: Int = 78
    ) throws -> ProbabilityTimelineResponse {
        let iso = ISO8601DateFormatter()
        var entries: [[String: Any]] = []
        for i in 0..<readings {
            let share = Double(i) / Double(readings - 1)
            let when = referenceNow.addingTimeInterval(-Double(readings - i) * 7200)
            var values: [String: Double] = [:]
            for option in options where drawn.contains(option.name) {
                let wave = 0.012 * sin(Double(i) / 5 + Double(option.id))
                values[option.name] = max(0.001, option.start + (option.end - option.start) * share + (option.end > 0.02 ? wave : 0))
            }
            entries.append(["timestamp": iso.string(from: when), "outcomes": values])
        }
        let payload: [String: Any] = [
            "market_id": 70239553,
            "market_name": "Made-up Award Winner",
            "hours": 168,
            "top": 10,
            "bucket_seconds": 3600,
            "coverage_hours": 156.0,
            "observation_times": readings,
            "outcomes": options.map { option in
                ["id": option.id, "name": option.name, "current_probability": option.end,
                 "rendered_percent": Int((option.end * 100).rounded())] as [String: Any]
            },
            "timeline": entries,
        ]
        return try decoder().decode(
            ProbabilityTimelineResponse.self, from: JSONSerialization.data(withJSONObject: payload)
        )
    }

    private func page(_ market: FuturesMarketDetail, _ timeline: ProbabilityTimelineResponse, _ pins: PinManager) -> some View {
        NavigationStack {
            ScrollView {
                FuturesAtlasPageView11666(
                    market: market,
                    marketId: 70239553,
                    shareMessage: "Share",
                    onShare: {},
                    golfTournamentStart: nil,
                    golfTournamentEnd: nil,
                    chartRefreshToken: 0,
                    representation: .source,
                    preloadedTimeline: timeline,
                    referenceNow: referenceNow
                )
            }
            .navigationTitle("Market Details")
            .navigationBarTitleDisplayMode(.inline)
        }
        .environmentObject(pins)
    }

    private func draw(
        _ market: FuturesMarketDetail, _ timeline: ProbabilityTimelineResponse, _ name: String, schemes: [ColorScheme]
    ) throws {
        let suite = "SweepPicB.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        for scheme in schemes {
            let shot = SweepShot1223(page(market, timeline, pins), height: 844, scheme: scheme)
            let tag = scheme == .dark ? "dark" : "light"
            try shot.save("\(name)-\(tag)")
            if scheme == .light {
                try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken")
            }
            shot.close()
        }
    }

    private let priced: [[String: Any]] = [
        ["id": 1, "name": "Harbor Lantern", "probability": 0.42, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
        ["id": 2, "name": "Silver Pines", "probability": 0.27, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
        ["id": 3, "name": "Copper Valley", "probability": 0.16, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
        ["id": 4, "name": "Cedar Ridge", "probability": 0.09, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
        ["id": 5, "name": "Granite Peak", "probability": 0.03, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
        ["id": 6, "name": "Riverbend", "probability": 0.02, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
    ]
    private let pricedLines: [(id: Int, name: String, start: Double, end: Double)] = [
        (1, "Harbor Lantern", 0.31, 0.42), (2, "Silver Pines", 0.33, 0.27), (3, "Copper Valley", 0.18, 0.16),
        (4, "Cedar Ridge", 0.12, 0.09), (5, "Granite Peak", 0.03, 0.03), (6, "Riverbend", 0.03, 0.02),
    ]

    /// 78 readings in the window, none of them for a choice the card shows.
    func testSparseChart() throws {
        try draw(
            market(priced),
            timeline(pricedLines, drawn: ["Granite Peak", "Riverbend"]),
            "sparse-chart", schemes: [.light, .dark]
        )
    }

    /// The control: the same page with readings for every choice.
    func testNormalChart() throws {
        try draw(
            market(priced),
            timeline(pricedLines, drawn: Set(pricedLines.map { $0.name })),
            "normal-chart", schemes: [.light, .dark]
        )
    }

    private func out(_ id: Int, _ name: String) -> [String: Any] {
        [
            "id": id, "name": name, "probability": 0.0, "is_winner": false, "resolution_source": "api_settlement",
            "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z",
        ]
    }

    /// Nobody still in play has a recent chance; the options that are out still have old readings.
    func testChartWhenNobodyInPlayHasARecentChance() throws {
        let rows: [[String: Any]] = [
            ["id": 1, "name": "Harbor Lantern", "observed_at": "2026-11-13T18:00:00Z", "last_updated": "2026-11-13T18:00:00Z"],
            ["id": 2, "name": "Silver Pines", "observed_at": "2026-11-14T10:00:00Z", "last_updated": "2026-11-14T10:00:00Z"],
            out(3, "Maple Drift"), out(4, "Northbound"), out(5, "Ironwood"),
        ]
        try draw(
            market(rows),
            timeline(
                [(3, "Maple Drift", 0.004, 0.004), (4, "Northbound", 0.002, 0.002), (5, "Ironwood", 0.001, 0.001)],
                drawn: ["Maple Drift", "Northbound", "Ironwood"]
            ),
            "empty-chart", schemes: [.light, .dark]
        )
    }

    /// Two options live, two out: only the live ones may have a line.
    func testChartWithLiveOptionsAndOptionsThatAreOut() throws {
        let rows: [[String: Any]] = [
            ["id": 1, "name": "Harbor Lantern", "probability": 0.42, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
            ["id": 2, "name": "Silver Pines", "probability": 0.27, "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z"],
            out(3, "Maple Drift"), out(4, "Northbound"),
        ]
        let lines: [(id: Int, name: String, start: Double, end: Double)] = [
            (1, "Harbor Lantern", 0.31, 0.42), (2, "Silver Pines", 0.33, 0.27),
            (3, "Maple Drift", 0.004, 0.004), (4, "Northbound", 0.002, 0.002),
        ]
        try draw(
            market(rows), timeline(lines, drawn: Set(lines.map { $0.name })), "live-option-chart", schemes: [.light]
        )
    }
}
