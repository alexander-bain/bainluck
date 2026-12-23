import Foundation
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Scratch only, never merged: team colours in dark appearance, the props columns while they are
/// scrolled, and a market whose leader sits near 7%. Made-up teams and people.
@MainActor
final class SweepPicEDarkAndPropsTests: XCTestCase {
    private let referenceNow = ISO8601DateFormatter().date(from: "2026-12-09T20:00:00Z")!

    private func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private struct Option {
        let id: Int
        let name: String
        let start: Double
        let end: Double
        let color: String?
    }

    private func market(_ options: [Option], name: String) throws -> FuturesMarketDetail {
        let outcomes: [[String: Any]] = options.map { option in
            var row: [String: Any] = [
                "id": option.id, "name": option.name, "probability": option.end,
                "observed_at": "2026-12-09T19:50:00Z", "last_updated": "2026-12-09T19:50:00Z",
            ]
            if let color = option.color { row["primary_color"] = color }
            return row
        }
        let payload: [String: Any] = [
            "id": 70239554, "name": name, "category": "basketball", "llm_sport_category": "basketball",
            "status": "active", "source": "polymarket", "mutually_exclusive": true, "outcomes": outcomes,
        ]
        return try decoder().decode(FuturesMarketDetail.self, from: JSONSerialization.data(withJSONObject: payload))
    }

    private func timeline(_ options: [Option], name: String) throws -> ProbabilityTimelineResponse {
        let iso = ISO8601DateFormatter()
        let readings = 78
        var entries: [[String: Any]] = []
        for i in 0..<readings {
            let share = Double(i) / Double(readings - 1)
            let when = referenceNow.addingTimeInterval(-Double(readings - i) * 7200)
            var values: [String: Double] = [:]
            for option in options {
                let wave: Double = 0.05 * option.end * sin(Double(i) / 5 + Double(option.id))
                values[option.name] = max(0.001, option.start + (option.end - option.start) * share + wave)
            }
            entries.append(["timestamp": iso.string(from: when), "outcomes": values])
        }
        let meta: [[String: Any]] = options.map { option in
            var row: [String: Any] = [
                "id": option.id, "name": option.name, "current_probability": option.end,
                "rendered_percent": Int((option.end * 100).rounded()),
            ]
            if let color = option.color { row["primary_color"] = color }
            return row
        }
        let payload: [String: Any] = [
            "market_id": 70239554, "market_name": name, "hours": 168, "top": 10, "bucket_seconds": 3600,
            "coverage_hours": 156.0, "observation_times": readings, "outcomes": meta, "timeline": entries,
        ]
        return try decoder().decode(
            ProbabilityTimelineResponse.self, from: JSONSerialization.data(withJSONObject: payload)
        )
    }

    private func drawMarket(_ options: [Option], name: String, file: String, schemes: [ColorScheme]) throws {
        let suite = "SweepPicE.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let made = try market(options, name: name)
        let line = try timeline(options, name: name)
        for scheme in schemes {
            let view = NavigationStack {
                ScrollView {
                    FuturesAtlasPageView11666(
                        market: made,
                        marketId: 70239554,
                        shareMessage: "Share",
                        onShare: {},
                        golfTournamentStart: nil,
                        golfTournamentEnd: nil,
                        chartRefreshToken: 0,
                        representation: .source,
                        preloadedTimeline: line,
                        referenceNow: referenceNow
                    )
                }
                .navigationTitle("Market Details")
                .navigationBarTitleDisplayMode(.inline)
            }
            .environmentObject(pins)
            let shot = SweepShot1223(view, height: 844, scheme: scheme)
            try shot.save("\(file)-\(scheme == .dark ? "dark" : "light")")
            shot.close()
        }
    }

    /// Navy, dark green, near-black and maroon teams on the market page.
    func testDarkTeamColoursOnTheMarketPage() throws {
        try drawMarket(
            [
                Option(id: 1, name: "Harbor City Comets", start: 0.31, end: 0.42, color: "#0B2239"),
                Option(id: 2, name: "Cedar Valley Owls", start: 0.33, end: 0.27, color: "#0F3D2E"),
                Option(id: 3, name: "Lakeside Gulls", start: 0.20, end: 0.17, color: "#101010"),
                Option(id: 4, name: "Saltmarsh Herons", start: 0.12, end: 0.09, color: "#4A0D18"),
            ],
            name: "North Cup winner", file: "dark-team-colours", schemes: [.dark, .light]
        )
    }

    /// The leader is near 7%, so the axis should not run to 30%.
    func testALowLeaderFillsTheChart() throws {
        try drawMarket(
            [
                Option(id: 1, name: "Harbor Lantern", start: 0.05, end: 0.07, color: nil),
                Option(id: 2, name: "Silver Pines", start: 0.06, end: 0.05, color: nil),
                Option(id: 3, name: "Copper Valley", start: 0.04, end: 0.04, color: nil),
                Option(id: 4, name: "Cedar Ridge", start: 0.03, end: 0.03, color: nil),
            ],
            name: "Next host city", file: "low-leader-chart", schemes: [.light]
        )
    }

    /// Discover's guess card prints the home team's colour in very large type.
    func testTheGuessCardInDark() throws {
        let event = try decoder().decode(FeedEventData.self, from: Data("""
        {
          "id": 1231204, "sport": "americanfootball_nfl", "sport_name": "NFL",
          "home_team": "Harbor City Comets", "away_team": "Cedar Valley Owls", "status": "scheduled",
          "commence_time": "2026-12-27T18:00:00Z",
          "home_team_data": { "abbreviation": "HCC", "short_name": "Comets", "primary_color": "#0B2239" },
          "away_team_data": { "abbreviation": "CVO", "short_name": "Owls", "primary_color": "#0F3D2E" },
          "current_odds": { "home_probability": 0.42, "away_probability": 0.58 }
        }
        """.utf8))
        for (scheme, tag) in [(ColorScheme.dark, "dark"), (ColorScheme.light, "light")] {
            let shot = SweepShot1223(
                NativeGuessCard(event: event, fixedThresholdForTest: 55)
                    .padding(12)
                    .frame(maxHeight: .infinity, alignment: .top)
                    .background(scheme == .dark ? Color.groupedBackground : DS.surface),
                height: 460,
                scheme: scheme
            )
            try shot.save("guess-card-\(tag)")
            shot.close()
        }
    }

    /// A Discover group whose markets have no picture of their own.
    func testAGroupWithNoPicture() throws {
        func market(_ id: Int, _ name: String, _ leader: String, _ chance: Double) -> String {
            """
            {
              "type": "futures", "score": 80, "reason": "", "headline": "",
              "data": {
                "id": \(id), "name": "\(name)", "llm_sport_category": "politics",
                "top_outcomes": [{"id": \(id + 1), "name": "\(leader)", "probability": \(chance)}]
              }
            }
            """
        }
        let json = """
        {
          "type": "bundle", "score": 80, "reason": "", "headline": "",
          "data": {
            "id": "theme:story:north_dam", "title": "North Dam", "kind": "theme",
            "shared_question": "Where does the North Dam plan stand?",
            "items": [
              \(market(9801, "North Dam approved by June?", "Yes", 0.44)),
              \(market(9811, "North Dam cost at least 3 billion?", "Yes", 0.31)),
              \(market(9821, "Who will build the North Dam?", "Cedar Works", 0.27))
            ]
          }
        }
        """
        let bundle = try XCTUnwrap(decoder().decode(FeedItem.self, from: Data(json.utf8)).bundle)
        for (scheme, tag) in [(ColorScheme.light, "light"), (ColorScheme.dark, "dark")] {
            let shot = SweepShot1223(
                NativeGroupCard(
                    title: bundle.title,
                    items: bundle.items,
                    kind: bundle.kind,
                    theme: bundle.comparisonTheme,
                    sharedQuestion: bundle.sharedQuestion,
                    collectionRef: bundle.themeCollectionRef,
                    imageUrl: bundle.imageUrl,
                    imagePresentation: bundle.imagePresentation,
                    imageMonogram: bundle.imageMonogram,
                    preloadedBannerImages: [:],
                    navigationPath: .constant(NavigationPath())
                )
                .padding(.horizontal, 16)
                .padding(.vertical, 12)
                .frame(maxHeight: .infinity, alignment: .top)
                .background(scheme == .dark ? Color.groupedBackground : DS.surface),
                height: 560,
                scheme: scheme
            )
            try shot.save("group-with-no-picture-\(tag)")
            shot.close()
        }
    }

    // MARK: - Props columns

    private func props() throws -> DuringPlayerProps {
        let players: [(key: String, label: String, base: Double)] = [
            ("marlow", "Ari Marlow", 0.97), ("quill", "Bo Quill", 0.93),
            ("alder", "Cy Alder", 0.88), ("finch", "Dee Finch", 0.79),
        ]
        var rows: [[String: Any]] = []
        for player in players {
            for (index, count) in [10, 15, 20, 25, 30, 35, 40].enumerated() {
                let chance = max(0.02, player.base - 0.145 * Double(index))
                rows.append([
                    "question_key": "s:\(player.key)|points|full_game|ge:\(count)|over",
                    "subject": ["key": player.key, "label": player.label, "kind": "player"],
                    "stat_key": "points",
                    "period_key": "full_game",
                    "predicate": [
                        "kind": "count_at_least", "count": count, "side": "over", "label": "\(count)+",
                    ] as [String: Any],
                    "complement_question_key": NSNull(),
                    "current": [
                        "state": "quoted", "probability": chance, "basis": "single_source",
                        "observed_at": "2026-12-09T19:58:00Z",
                    ] as [String: Any],
                    "contributors": [[String: Any]](),
                    "comparison": NSNull(),
                    "result": NSNull(),
                ])
            }
        }
        let payload: [String: Any] = [
            "contract": "10236.v1",
            "stats": [[
                "stat_key": "points", "label": "Points", "unit": "points", "unit_singular": "point",
                "period_key": "full_game", "period_label": "Game", "predicate": "count_at_least",
            ]],
            "rows": rows,
            "coverage": NSNull(),
        ]
        return try decoder().decode(DuringPlayerProps.self, from: JSONSerialization.data(withJSONObject: payload))
    }

    private func sideways(in view: UIView) -> UIScrollView? {
        if let scroll = view as? UIScrollView, scroll.contentSize.width > scroll.bounds.width + 20, scroll.bounds.height > 80 {
            return scroll
        }
        for sub in view.subviews {
            if let found = sideways(in: sub) { return found }
        }
        return nil
    }

    func testPropsColumnsWhileScrolled() throws {
        let made = try props()
        let shot = SweepShot1223(
            EventPropsMatrixView(props: made, displayAsOf: referenceNow)
                .padding(12)
                .frame(maxHeight: .infinity, alignment: .top)
                .background(DS.surface),
            height: 340
        )
        defer { shot.close() }
        try shot.save("props-columns-1-start")
        let scroll = try XCTUnwrap(sideways(in: shot.host.view), "no sideways scroller in the props card")
        let last = scroll.contentSize.width - scroll.bounds.width
        var lines = [
            "columns are 58 points wide with 4 between them; the scroller shows \(Int(scroll.bounds.width)) of \(Int(scroll.contentSize.width)) points",
        ]
        var rest: CGFloat = 0
        for asked in [20, 35, 62, 90, 120] as [CGFloat] where asked < last {
            var target = CGPoint(x: asked, y: 0)
            withUnsafeMutablePointer(to: &target) { pointer in
                scroll.delegate?.scrollViewWillEndDragging?(scroll, withVelocity: .zero, targetContentOffset: pointer)
            }
            if asked == 35 { rest = target.x }
            lines.append("let go at \(Int(asked)) points: comes to rest at \(Int(target.x.rounded())) points")
        }
        try SweepShot1223.saveText(lines, "props-columns-rest")
        // Mid-drag, with the first column half under the names.
        scroll.setContentOffset(CGPoint(x: 35, y: 0), animated: false)
        shot.settle(8)
        try shot.save("props-columns-2-while-dragging")
        // Where it stops after letting go there.
        scroll.setContentOffset(CGPoint(x: rest, y: 0), animated: false)
        shot.settle(8)
        try shot.save("props-columns-3-at-rest")
    }
}
