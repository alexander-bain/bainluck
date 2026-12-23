import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: the market chart card as it opens, with a made-up market read since July.
@MainActor
final class SweepPicHChartRangeTests: XCTestCase {
    private enum Answer: Sendable { case ready, slow, refused }

    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-03T18:15:00Z")!

    private func response(days: Double, stepHours: Double, whole: Bool) throws -> ProbabilityTimelineResponse {
        let iso = ISO8601DateFormatter()
        let start = referenceNow.addingTimeInterval(-155 * 86_400)
        var entries: [[String: Any]] = []
        var at = referenceNow.addingTimeInterval(-days * 86_400)
        while at < referenceNow {
            let day = at.timeIntervalSince(start) / 86_400
            let climb: Double = 0.34 + 0.50 * (day / 155)
            let wave: Double = 0.05 * sin(day / 9) + 0.015 * sin(day * 1.7)
            let yes = min(0.95, max(0.05, climb + wave))
            entries.append(["timestamp": iso.string(from: at), "outcomes": ["Yes": yes, "No": 1 - yes]])
            at = at.addingTimeInterval(stepHours * 3600)
        }
        entries.append(["timestamp": "2026-12-03T18:00:00Z", "outcomes": ["Yes": 0.84, "No": 0.16]])
        var payload: [String: Any] = [
            "market_id": 14887, "market_name": "Harbor Bridge opens this winter", "sport_category": "politics",
            "hours": whole ? 4320 : (days < 2 ? 24 : 168), "top": 10, "bucket_seconds": 3600,
            "coverage_hours": days * 24, "observation_times": entries.count,
            "outcomes": [
                ["id": 1, "name": "Yes", "current_probability": 0.84, "rendered_percent": 84] as [String: Any],
                ["id": 2, "name": "No", "current_probability": 0.16, "rendered_percent": 16] as [String: Any],
            ],
            "timeline": entries,
        ]
        if whole {
            payload["history_range"] = ["requested": "full", "served_history": "complete"]
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(
            ProbabilityTimelineResponse.self, from: JSONSerialization.data(withJSONObject: payload)
        )
    }

    private func draw(
        _ answer: Answer, name: String, schemes: [ColorScheme], wait: Double, chooses: Bool = false
    ) async throws {
        let whole = try response(days: 155, stepHours: 12, whole: true)
        let week = try response(days: 7, stepHours: 2, whole: false)
        let day = try response(days: 1, stepHours: 0.5, whole: false)
        for scheme in schemes {
            let card = EvolutionChartView(
                marketId: 14887,
                headlineContenderNames: ["Yes", "No"],
                referenceNow: referenceNow,
                firstScreenOutcomeLimit192A: 10,
                timelineFetcher: { _, _, hours, _, isFull, _ in
                    guard isFull else { return hours <= 24 ? day : week }
                    switch answer {
                    case .ready:
                        return whole
                    case .slow:
                        try await Task.sleep(for: .seconds(60))
                        return whole
                    case .refused:
                        throw URLError(.badServerResponse)
                    }
                },
                historyFetcher: { _, _, _, _, _ in throw CancellationError() }
            )
            let view = NavigationStack {
                ScrollView {
                    card
                        .padding(.horizontal, 16)
                        .padding(.top, 10)
                }
                .navigationTitle("Market Details")
                .navigationBarTitleDisplayMode(.inline)
            }
            let shot = SweepShot1223(view, height: 620, scheme: scheme, loops: 2)
            await shot.wait(wait)
            try shot.save("\(name)-\(scheme == .dark ? "dark" : "light")")
            if scheme == .light {
                try SweepShot1223.saveText(shot.spokenStops(), "\(name)-spoken")
            }
            if chooses {
                for (words, file) in [("7 days", "chart-7-days-chosen"), ("24 hours", "chart-24-hours-chosen")] {
                    guard let choice = DailyGameAXTreeCall227.element(in: shot.host.view, matchingLabel: { $0 == words })
                    else { continue }
                    _ = choice.accessibilityActivate()
                    await shot.wait(1.5)
                    try shot.save("\(file)-\(scheme == .dark ? "dark" : "light")")
                }
            }
            shot.close()
        }
    }

    func testTheCardWithTheWholeHistory() async throws {
        try await draw(.ready, name: "chart-opens-on-all", schemes: [.dark], wait: 3)
        try await draw(.ready, name: "chart-opens-on-all", schemes: [.light], wait: 3, chooses: true)
    }

    func testTheCardWhileTheWholeHistoryIsSlow() async throws {
        try await draw(.slow, name: "chart-week-while-all-loads", schemes: [.light], wait: 4)
    }

    func testTheCardWhenTheWholeHistoryIsRefused() async throws {
        try await draw(.refused, name: "chart-all-refused", schemes: [.light], wait: 4)
    }
}
