import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// #12317 — Differentiate Without Color across multi-team charts, probability bars,
/// multi-source charts, and multi-contender timelines.
///
/// Proves:
/// 1. Same-pixel equality: when `accessibilityDifferentiateWithoutColor` is OFF (`false`), every
///    view renders pixel-identically to the default baseline (`nil`).
/// 2. Redundant non-color cues when ON: shapes, stroke dash patterns, diagonal/dot bar overlays,
///    and matching legend/readout keys visibly separate every side/series even in pure grayscale.
/// 3. Guard test: scans updated chart and segmented-bar files so no regression strips
///    `DifferentiateWithoutColorSupport` or `@Environment(\.accessibilityDifferentiateWithoutColor)`.
@MainActor
final class DifferentiateWithoutColor12317Tests: XCTestCase {

    // MARK: - Unit & Contract Tests

    func testHelperSymbolsAndDashPatternsAreDistinctAndRespectFlag() {
        let offHome = DifferentiateWithoutColorSupport.dashPattern(for: .home, enabled: false)
        let offAway = DifferentiateWithoutColorSupport.dashPattern(for: .away, enabled: false)
        let offDraw = DifferentiateWithoutColorSupport.dashPattern(for: .draw, enabled: false)
        XCTAssertTrue(offHome.isEmpty)
        XCTAssertTrue(offAway.isEmpty)
        XCTAssertTrue(offDraw.isEmpty)

        let onHome = DifferentiateWithoutColorSupport.dashPattern(for: .home, enabled: true)
        let onAway = DifferentiateWithoutColorSupport.dashPattern(for: .away, enabled: true)
        let onDraw = DifferentiateWithoutColorSupport.dashPattern(for: .draw, enabled: true)
        XCTAssertEqual(Set([onHome, onAway, onDraw]).count, 3, "Home, away, and draw strokes must be distinct when ON")

        let roleNames = Set([
            DifferentiateWithoutColorSupport.symbolName(for: .home),
            DifferentiateWithoutColorSupport.symbolName(for: .away),
            DifferentiateWithoutColorSupport.symbolName(for: .draw),
        ])
        XCTAssertEqual(roleNames.count, 3, "Home, away, and draw must carry distinct symbol shapes")

        let seriesNames = Set((0..<6).map { DifferentiateWithoutColorSupport.seriesSymbolName(index: $0) })
        let seriesDashes = Set((0..<6).map { DifferentiateWithoutColorSupport.seriesDash(index: $0, enabled: true) })
        XCTAssertEqual(seriesNames.count, 6, "Top 6 series must each carry a distinct shape")
        XCTAssertEqual(seriesDashes.count, 6, "Top 6 series must each carry a distinct dash pattern")
        for idx in 0..<6 {
            XCTAssertTrue(
                DifferentiateWithoutColorSupport.seriesDash(index: idx, enabled: false).isEmpty,
                "Disabled state must never alter stroke dashes"
            )
        }
    }

    func testProjectedFinalAndOddsChartStrokeRulesAgree() {
        XCTAssertEqual(ProjectedFinalPointsChartView.teamRole(isHome: true), .home)
        XCTAssertEqual(ProjectedFinalPointsChartView.teamRole(isHome: false), .away)
        XCTAssertEqual(
            ProjectedFinalPointsChartView.pointSymbolSize(isLatest: true, differentiateWithoutColor: true),
            80,
            "Latest plotted endpoints must enlarge when Differentiate Without Color is ON"
        )
        XCTAssertEqual(
            ProjectedFinalPointsChartView.pointSymbolSize(isLatest: true, differentiateWithoutColor: false),
            22
        )

        // OFF keeps baseline market source strokes solid
        XCTAssertEqual(
            OddsChartView.strokeStyle(source: "kalshi", isModel: false, hasAggregate: true, differentiateWithoutColor: false).dash,
            []
        )
        XCTAssertEqual(
            OddsChartView.strokeStyle(source: "polymarket", isModel: false, hasAggregate: true, differentiateWithoutColor: false).dash,
            []
        )

        // ON separates aggregate blend, secondary consensus, Kalshi, Polymarket, ESPN, MLB, and models
        let dashes = [
            OddsChartView.strokeStyle(source: "aggregate", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
            OddsChartView.strokeStyle(source: "consensus", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
            OddsChartView.strokeStyle(source: "kalshi", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
            OddsChartView.strokeStyle(source: "polymarket", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
            OddsChartView.strokeStyle(source: "espn", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
            OddsChartView.strokeStyle(source: "mlb", isModel: false, hasAggregate: true, differentiateWithoutColor: true).dash,
        ]
        XCTAssertEqual(Set(dashes).count, 6, "Win-probability sources must carry distinct dash patterns when ON")
    }

    // MARK: - Guard Test + Planted Mutant

    private static let guardedSourceFiles = [
        "Bain Luck/Components/ProjectedFinalPointsChartView.swift",
        "Bain Luck/Components/ProbabilityBar.swift",
        "Bain Luck/Components/DiscoverEventCard.swift",
        "Bain Luck/Components/ScoreDifferentialChartView.swift",
        "Bain Luck/Components/GroupingMachineryViews12288.swift",
        "Bain Luck/Utilities/SoccerThreeLineChart211A.swift",
        "Bain Luck/Components/OddsChartView.swift",
        "Bain Luck/Components/RaceChartView.swift",
        "Bain Luck/Components/EvolutionChartView.swift",
        "Bain Luck/Components/MarketMapView.swift",
        "Bain Luck/Components/DiscoverRoundupCardView.swift",
        "Bain Luck/Components/TotalPointsSpectrumView.swift",
        "Bain Luck/Components/StatusBadge.swift",
    ]

    nonisolated static func findGuardMissingCues(in source: String) -> Bool {
        !source.contains("DifferentiateWithoutColorSupport")
    }

    func testAllMultiTeamAndSeriesViewsReadDifferentiateWithoutColorGuard() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        for rel in Self.guardedSourceFiles {
            let fileURL = root.appendingPathComponent(rel)
            let contents = try String(contentsOf: fileURL, encoding: .utf8)
            XCTAssertFalse(
                Self.findGuardMissingCues(in: contents),
                "\(rel) must reference DifferentiateWithoutColorSupport so users without color vision can distinguish series/teams"
            )
            let readsEnvOrTakesParam = contents.contains("accessibilityDifferentiateWithoutColor")
                || contents.contains("differentiateWithoutColor: Bool")
            XCTAssertTrue(
                readsEnvOrTakesParam,
                "\(rel) must read accessibilityDifferentiateWithoutColor or accept differentiateWithoutColor"
            )
        }

        // Planted mutant check: a file omitting DifferentiateWithoutColorSupport triggers the guard.
        let mutant = """
        struct MutantBar: View {
            var body: some View { Color.red }
        }
        """
        XCTAssertTrue(Self.findGuardMissingCues(in: mutant), "Planted mutant lacking helper must fail the guard")
    }

    // MARK: - Fixtures & Windowed Renderer

    private func decodeJSON<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(type, from: Data(json.utf8))
    }

    private func projectedFinalInput(asOf: Date) -> ProjectedFinalPointsSeries.Input {
        let t0 = asOf.addingTimeInterval(-3_600)
        let t1 = asOf.addingTimeInterval(-2_400)
        let t2 = asOf.addingTimeInterval(-1_200)
        let pairs: [ProjectedFinalPointsSeries.Pair] = [
            .init(at: t0, home: 112.0, away: 109.0, homeProbability: 0.57, kind: .recorded),
            .init(at: t1, home: 114.5, away: 110.5, homeProbability: 0.62, kind: .recorded),
            .init(at: t2, home: 116.0, away: 110.0, homeProbability: 0.68, kind: .recorded),
            .init(at: asOf, home: 117.5, away: 109.0, homeProbability: 0.72, kind: .recorded),
        ]
        let actuals: [ProjectedFinalPointsSeries.Actual] = [
            .init(at: t0, home: 0, away: 0),
            .init(at: t1, home: 28, away: 26),
            .init(at: t2, home: 61, away: 56),
            .init(at: asOf, home: 88, away: 81),
        ]
        return ProjectedFinalPointsSeries.Input(
            sportKey: "basketball_nba",
            sourceKey: "draftkings",
            basis: .sameBookSameCaptureFullGameSpreadAndTotal,
            pairs: pairs,
            actuals: actuals,
            kickoffAt: t0,
            scoreObservationStartAt: t0,
            finalAt: nil,
            asOf: asOf,
            windowStartAt: t0,
            requestCutoffAt: nil
        )
    }

    private func scoreDiffHistory(asOf: Date) throws -> EventHistoryResponse {
        let t0 = asOf.addingTimeInterval(-3_600)
        let t1 = asOf.addingTimeInterval(-1_800)
        let json = """
        {
          "event_id": 1231701,
          "home_team": "Boston Celtics",
          "away_team": "New York Knicks",
          "status": "completed",
          "completed_at": "\(asOf.ISO8601Format())",
          "history": [
            {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.58, "away_probability": 0.42, "spread": -3.5, "projected_home_score": 109.5, "projected_away_score": 106.0},
            {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.64, "away_probability": 0.36, "spread": -5.5, "projected_home_score": 112.5, "projected_away_score": 107.0},
            {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.69, "away_probability": 0.31, "spread": -7.0, "projected_home_score": 115.0, "projected_away_score": 108.0}
          ],
          "score_history": [
            {"timestamp": "\(t0.ISO8601Format())", "home_score": 0, "away_score": 0},
            {"timestamp": "\(t1.ISO8601Format())", "home_score": 32, "away_score": 28},
            {"timestamp": "\(asOf.ISO8601Format())", "home_score": 66, "away_score": 59}
          ]
        }
        """
        return try decodeJSON(EventHistoryResponse.self, json)
    }

    private func soccerHistory(asOf: Date) throws -> EventHistoryResponse {
        let t0 = asOf.addingTimeInterval(-3_600)
        let t1 = asOf.addingTimeInterval(-2_400)
        let t2 = asOf.addingTimeInterval(-1_200)
        let json = """
        {
          "event_id": 1231702,
          "home_team": "Arsenal",
          "away_team": "Chelsea",
          "status": "live",
          "history": [],
          "win_prob_history": {
            "kalshi": [
              {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.46, "draw_probability": 0.28, "away_probability": 0.26},
              {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.54, "draw_probability": 0.24, "away_probability": 0.22},
              {"timestamp": "\(t2.ISO8601Format())", "home_probability": 0.41, "draw_probability": 0.33, "away_probability": 0.26},
              {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.59, "draw_probability": 0.23, "away_probability": 0.18}
            ]
          }
        }
        """
        return try decodeJSON(EventHistoryResponse.self, json)
    }

    private func evolutionTimeline() throws -> ProbabilityTimelineResponse {
        let json = """
        {
          "market_id": 99317,
          "market_name": "2027 NBA Champion",
          "sport_category": "basketball",
          "hours": 168,
          "top": 5,
          "bucket_seconds": 3600,
          "outcomes": [
            { "id": 1, "name": "Oklahoma City Thunder", "current_probability": 0.30, "primary_color": "#007AC1" },
            { "id": 2, "name": "Boston Celtics", "current_probability": 0.23, "primary_color": "#007A33" },
            { "id": 3, "name": "Cleveland Cavaliers", "current_probability": 0.15, "primary_color": "#6F263D" }
          ],
          "timeline": [
            { "timestamp": "2026-11-15T12:00:00Z", "outcomes": { "Oklahoma City Thunder": 0.23, "Boston Celtics": 0.25, "Cleveland Cavaliers": 0.14 } },
            { "timestamp": "2026-11-17T00:00:00Z", "outcomes": { "Oklahoma City Thunder": 0.25, "Boston Celtics": 0.24, "Cleveland Cavaliers": 0.16 } },
            { "timestamp": "2026-11-19T00:00:00Z", "outcomes": { "Oklahoma City Thunder": 0.27, "Boston Celtics": 0.23, "Cleveland Cavaliers": 0.14 } },
            { "timestamp": "2026-11-21T02:00:00Z", "outcomes": { "Oklahoma City Thunder": 0.30, "Boston Celtics": 0.23, "Cleveland Cavaliers": 0.15 } }
          ]
        }
        """
        return try decodeJSON(ProbabilityTimelineResponse.self, json)
    }

    private func raceChartData() -> RaceChartData {
        let d0 = "2026-08-01"
        let d1 = "2026-08-05"
        let d2 = "2026-08-10"
        let s0 = RaceChartSeries(
            entityKey: "sinner",
            displayName: "Jannik Sinner",
            colorIndex: 0,
            probability: 0.34,
            points: [.init(date: d0, probability: 0.28), .init(date: d1, probability: 0.31), .init(date: d2, probability: 0.34)]
        )
        let s1 = RaceChartSeries(
            entityKey: "alcaraz",
            displayName: "Carlos Alcaraz",
            colorIndex: 1,
            probability: 0.29,
            points: [.init(date: d0, probability: 0.32), .init(date: d1, probability: 0.28), .init(date: d2, probability: 0.29)]
        )
        let s2 = RaceChartSeries(
            entityKey: "djokovic",
            displayName: "Novak Djokovic",
            colorIndex: 2,
            probability: 0.16,
            points: [.init(date: d0, probability: 0.18), .init(date: d1, probability: 0.19), .init(date: d2, probability: 0.16)]
        )
        return RaceChartData(
            series: [s0, s1, s2],
            ranges: [.all],
            initialRange: .all,
            starts: .undated,
            emptyNote: nil
        )
    }

    @ViewBuilder
    private func showcaseSurface(asOf: Date) throws -> some View {
        let projInput = projectedFinalInput(asOf: asOf)
        let scoreHist = try scoreDiffHistory(asOf: asOf)
        let soccerHist = try soccerHistory(asOf: asOf)
        let timeline = try evolutionTimeline()
        let raceData = raceChartData()
        let refNow = ISO8601DateFormatter().date(from: "2026-11-21T02:00:00Z")!

        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Text("2-Way & 3-Way Probability Bars")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                ProbabilityBar(
                    awayProb: 0.42,
                    homeProb: 0.58,
                    awayColor: Color(hex: "#F58426"),
                    homeColor: Color(hex: "#007A33"),
                    height: 10,
                    notchProb: 0.36
                )
                ProbabilityBar(
                    awayProb: 0.26,
                    homeProb: 0.51,
                    drawProb: 0.23,
                    awayColor: Color(hex: "#034694"),
                    homeColor: Color(hex: "#EF0107"),
                    height: 10
                )
            }
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            ProjectedFinalPointsChartView(
                input: projInput,
                homeTeam: "Boston Celtics",
                awayTeam: "New York Knicks",
                homeColor: Color(hex: "#007A33"),
                awayColor: Color(hex: "#F58426"),
                sportKey: "basketball_nba",
                pageProjectedPair: (away: 109, home: 118)
            )
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            OddsChartView(
                eventId: 1231702,
                teamColors: (away: Color(hex: "#034694"), home: Color(hex: "#EF0107")),
                commenceTime: asOf.addingTimeInterval(-3_600).ISO8601Format(),
                status: "live",
                homeTeamName: "Arsenal",
                awayTeamName: "Chelsea",
                sportKey: "soccer_epl",
                selectedRange: .constant(.sinceStart),
                preloadedHistory: soccerHist
            )
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            ScoreDifferentialChartView(
                history: scoreHist,
                homeTeam: "Boston Celtics",
                awayTeam: "New York Knicks",
                sportKey: "basketball_nba",
                commenceTime: asOf.addingTimeInterval(-3_600).ISO8601Format(),
                eventStatus: "live",
                homeTeamColor: Color(hex: "#007A33"),
                awayTeamColor: Color(hex: "#F58426"),
                homeTeamAbbrev: "BOS",
                awayTeamAbbrev: "NYK"
            )
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            RaceChartView(data: raceData)
                .padding(12)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

            EvolutionChartView(
                marketId: 99317,
                hours: 168,
                headlineContenderNames: ["Oklahoma City Thunder", "Boston Celtics", "Cleveland Cavaliers"],
                preloadedTimeline: timeline,
                referenceNow: refNow
            )
            .padding(12)
            .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))
        }
        .padding(12)
        .frame(width: 390)
        .fixedSize(horizontal: false, vertical: true)
        .background(Color(uiColor: .systemGroupedBackground))
        .environment(\.colorScheme, .light)
        .environment(\.timeZone, TimeZone(secondsFromGMT: 0)!)
    }

    private func renderHosted<V: View>(_ view: V, override: Bool?, width: CGFloat = 390) throws -> UIImage {
        let prev = DifferentiateWithoutColorSupport.testingOverride
        DifferentiateWithoutColorSupport.testingOverride = override
        defer { DifferentiateWithoutColorSupport.testingOverride = prev }

        let wrapped = view
            .padding(12)
            .frame(width: width)
            .fixedSize(horizontal: false, vertical: true)
            .background(Color(uiColor: .systemGroupedBackground))
            .environment(\.colorScheme, .light)
            .environment(\.timeZone, TimeZone(secondsFromGMT: 0)!)

        let host = hostForMeasurement(wrapped, at: .large)
        host.overrideUserInterfaceStyle = .light
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.preferredContentSizeCategory = .large
        host.view.traitOverrides.preferredContentSizeCategory = .large

        host.view.frame = CGRect(x: 0, y: 0, width: width, height: 10)
        let measured = host.sizeThatFits(in: CGSize(width: width, height: 6000))
        let bounds = CGRect(origin: .zero, size: CGSize(width: width, height: max(60, ceil(measured.height))))

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(bounds: bounds, format: fmt).image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
    }

    private func differingPixels(_ lhs: UIImage, _ rhs: UIImage) -> Int {
        guard let cgL = lhs.cgImage, let cgR = rhs.cgImage,
              cgL.width == cgR.width, cgL.height == cgR.height else {
            return Int.max
        }
        let width = cgL.width
        let height = cgL.height
        let byteCount = width * height * 4
        var leftBytes = [UInt8](repeating: 0, count: byteCount)
        var rightBytes = [UInt8](repeating: 0, count: byteCount)

        func draw(_ cg: CGImage, into bytes: inout [UInt8]) -> Bool {
            bytes.withUnsafeMutableBytes { ptr in
                guard let ctx = CGContext(
                    data: ptr.baseAddress,
                    width: width,
                    height: height,
                    bitsPerComponent: 8,
                    bytesPerRow: width * 4,
                    space: CGColorSpaceCreateDeviceRGB(),
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
                ) else { return false }
                ctx.draw(cg, in: CGRect(x: 0, y: 0, width: width, height: height))
                return true
            }
        }
        guard draw(cgL, into: &leftBytes), draw(cgR, into: &rightBytes) else { return Int.max }
        var diffCount = 0
        for px in stride(from: 0, to: byteCount, by: 4) {
            if leftBytes[px] != rightBytes[px]
                || leftBytes[px + 1] != rightBytes[px + 1]
                || leftBytes[px + 2] != rightBytes[px + 2]
                || leftBytes[px + 3] != rightBytes[px + 3] {
                diffCount += 1
            }
        }
        return diffCount
    }

    private func multiSourceHistory(asOf: Date) throws -> EventHistoryResponse {
        let t0 = asOf.addingTimeInterval(-3_600)
        let t1 = asOf.addingTimeInterval(-2_400)
        let t2 = asOf.addingTimeInterval(-1_200)
        let json = """
        {
          "event_id": 1231703,
          "home_team": "Detroit Lions",
          "away_team": "Chicago Bears",
          "status": "completed",
          "completed_at": "\(asOf.ISO8601Format())",
          "history": [
            {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.56, "away_probability": 0.44},
            {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.61, "away_probability": 0.39},
            {"timestamp": "\(t2.ISO8601Format())", "home_probability": 0.67, "away_probability": 0.33},
            {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.78, "away_probability": 0.22}
          ],
          "win_prob_history": {
            "kalshi": [
              {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.55},
              {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.60},
              {"timestamp": "\(t2.ISO8601Format())", "home_probability": 0.70},
              {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.80}
            ],
            "polymarket": [
              {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.57},
              {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.62},
              {"timestamp": "\(t2.ISO8601Format())", "home_probability": 0.65},
              {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.76}
            ]
          },
          "aggregate_line": [
            {"timestamp": "\(t0.ISO8601Format())", "home_probability": 0.56},
            {"timestamp": "\(t1.ISO8601Format())", "home_probability": 0.61},
            {"timestamp": "\(t2.ISO8601Format())", "home_probability": 0.67},
            {"timestamp": "\(asOf.ISO8601Format())", "home_probability": 0.78}
          ],
          "win_prob_sources": {
            "consensus": {"display_name": "Sportsbooks", "type": "market"},
            "kalshi": {"display_name": "Kalshi", "type": "market"},
            "polymarket": {"display_name": "Polymarket", "type": "market"}
          }
        }
        """
        return try decodeJSON(EventHistoryResponse.self, json)
    }

    func testDifferentiateWithoutColorSamePixelWhenOffAndVisiblyCuedWhenOn() throws {
        let asOf = Date(timeIntervalSince1970: 1_795_100_000)
        let refNow = ISO8601DateFormatter().date(from: "2026-11-21T02:00:00Z")!

        let barView = ProbabilityBar(
            awayProb: 0.26,
            homeProb: 0.51,
            drawProb: 0.23,
            awayColor: Color(hex: "#034694"),
            homeColor: Color(hex: "#EF0107"),
            height: 10
        )
        let projView = ProjectedFinalPointsChartView(
            input: projectedFinalInput(asOf: asOf),
            homeTeam: "Boston Celtics",
            awayTeam: "New York Knicks",
            homeColor: Color(hex: "#007A33"),
            awayColor: Color(hex: "#F58426"),
            sportKey: "basketball_nba",
            pageProjectedPair: (away: 109, home: 118)
        )
        let soccerLegendView = SoccerThreeLineLegendView211A(
            homeLabel: "Arsenal",
            awayLabel: "Chelsea",
            homeColor: Color(hex: "#EF0107"),
            awayColor: Color(hex: "#034694"),
            rail: false
        )
        let soccerOddsView = OddsChartView(
            eventId: 1231702,
            teamColors: (away: Color(hex: "#034694"), home: Color(hex: "#EF0107")),
            commenceTime: asOf.addingTimeInterval(-3_600).ISO8601Format(),
            status: "completed",
            homeTeamName: "Arsenal",
            awayTeamName: "Chelsea",
            sportKey: "soccer_epl",
            selectedRange: .constant(.sinceStart),
            preloadedHistory: try soccerHistory(asOf: asOf)
        )
        let multiSourceOddsView = OddsChartView(
            eventId: 1231703,
            teamColors: (away: Color(hex: "#C83803"), home: Color(hex: "#0076B6")),
            commenceTime: asOf.addingTimeInterval(-3_600).ISO8601Format(),
            status: "completed",
            homeTeamName: "Detroit Lions",
            awayTeamName: "Chicago Bears",
            sportKey: "americanfootball_nfl",
            selectedRange: .constant(.sinceStart),
            preloadedHistory: try multiSourceHistory(asOf: asOf)
        )
        let scoreDiffView = ScoreDifferentialChartView(
            history: try scoreDiffHistory(asOf: asOf),
            homeTeam: "Boston Celtics",
            awayTeam: "New York Knicks",
            sportKey: "basketball_nba",
            commenceTime: asOf.addingTimeInterval(-3_600).ISO8601Format(),
            eventStatus: "completed",
            homeTeamColor: Color(hex: "#007A33"),
            awayTeamColor: Color(hex: "#F58426"),
            homeTeamAbbrev: "BOS",
            awayTeamAbbrev: "NYK",
            forcedDomain: asOf.addingTimeInterval(-3_600)...asOf
        )
        let raceView = RaceChartView(data: raceChartData())
        let evoView = EvolutionChartView(
            marketId: 99317,
            hours: 168,
            headlineContenderNames: ["Oklahoma City Thunder", "Boston Celtics", "Cleveland Cavaliers"],
            preloadedTimeline: try evolutionTimeline(),
            referenceNow: refNow
        )

        func verifySamePixelAndChangedWhenOn<V: View>(_ name: String, _ view: V) throws {
            let baseline = try renderHosted(view, override: nil)
            let off = try renderHosted(view, override: false)
            let on = try renderHosted(view, override: true)

            let offDiff = differingPixels(baseline, off)
            XCTAssertEqual(
                offDiff, 0,
                "\(name): Differentiate Without Color OFF must be pixel-identical to default baseline (diff=\(offDiff))"
            )
            let onDiff = differingPixels(off, on)
            XCTAssertGreaterThan(
                onDiff, 0,
                "\(name): Differentiate Without Color ON must visibly add non-color cues"
            )
        }

        try verifySamePixelAndChangedWhenOn("ProbabilityBar", barView)
        try verifySamePixelAndChangedWhenOn("ProjectedFinalPointsChartView", projView)
        try verifySamePixelAndChangedWhenOn("SoccerThreeLineLegendView211A", soccerLegendView)
        try verifySamePixelAndChangedWhenOn("SoccerOddsChartView", soccerOddsView)
        try verifySamePixelAndChangedWhenOn("MultiSourceOddsChartView", multiSourceOddsView)
        try verifySamePixelAndChangedWhenOn("ScoreDifferentialChartView", scoreDiffView)
        try verifySamePixelAndChangedWhenOn("RaceChartView", raceView)
        try verifySamePixelAndChangedWhenOn("EvolutionChartView", evoView)

        let baseShowcase = try showcaseSurface(asOf: asOf)
        let combinedStack = VStack(alignment: .leading, spacing: 14) {
            baseShowcase
            multiSourceOddsView
                .padding(12)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))
        }
        let combinedOff = try renderHosted(combinedStack, override: false)
        let combinedOn = try renderHosted(combinedStack, override: true)

        XCTAssertGreaterThan(differingPixels(combinedOff, combinedOn), 0)

        if let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_12317_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_12317_DIR"],
           !rawDir.isEmpty {
            let dir = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(combinedOff.pngData()).write(to: dir.appendingPathComponent("dwc-off.png"), options: .atomic)
            try XCTUnwrap(combinedOn.pngData()).write(to: dir.appendingPathComponent("dwc-on.png"), options: .atomic)
        }
    }

    func testRemainingSurfacesPreserveOffPixelsAndAddNonColorCuesWhenOn() throws {
        let now = ISO8601DateFormatter().date(from: "2026-11-21T02:00:00Z")!

        let statusBadgeView = HStack(spacing: 8) {
            StatusBadge(status: "live", gameClock: "5:42", period: "5:42 - 1st Quarter")
            StatusBadge(status: "completed", commenceTime: "2026-11-20T00:00:00Z")
        }
        .padding(12)
        .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))

        let roundupModel = DiscoverRoundupCardModel(
            kicker: "AWARDS & RACE",
            title: "Academy Awards Best Picture",
            subtitle: "Top contenders with nominated and win probabilities",
            tag: "Ceremony",
            footer: "See all 8 contenders",
            countLine: nil,
            longHeadline: false,
            presentation: .rows,
            rows: [
                DiscoverRoundupRowModel(
                    id: "row-1",
                    targetId: 101,
                    kind: .market,
                    cadence: .futures,
                    label: "The Odyssey",
                    opponentLabel: nil,
                    dateLabel: nil,
                    detailCallout: "Top billing",
                    rawProbability: 0.44,
                    marker: nil,
                    digits: "44",
                    fill: 0.44,
                    secondary: DiscoverRoundupSecondaryBarModel(
                        marker: nil,
                        digits: "78",
                        fill: 0.78,
                        primaryLabel: "Wins",
                        secondaryLabel: "Nominated"
                    ),
                    observedAt: nil,
                    showsRowAgeMark: false,
                    sourceMark: nil
                ),
            ],
            cadence: .futures,
            cardMarkObservedAt: nil
        )
        let roundupView = DiscoverRoundupCardView(model: roundupModel, collectionRef: nil, now: now)

        let gameMarketsJSON = """
        {
          "event_id": 1231799,
          "home_team": "Boston Celtics",
          "away_team": "New York Knicks",
          "status": "live",
          "home_score": 68,
          "away_score": 62,
          "spreads": [
            {
              "market_name": "BOS -2.5",
              "outcome_name": "Boston Celtics -2.5",
              "probability": 0.62,
              "source": "kalshi",
              "threshold": -2.5,
              "over_probability": null,
              "market_type": "spread",
              "movement": 0.04,
              "period": null,
              "is_winner": null,
              "resolution_source": null
            },
            {
              "market_name": "BOS -6.5",
              "outcome_name": "Boston Celtics -6.5",
              "probability": 0.48,
              "source": "kalshi",
              "threshold": -6.5,
              "over_probability": null,
              "market_type": "spread",
              "movement": -0.02,
              "period": null,
              "is_winner": null,
              "resolution_source": null
            }
          ],
          "totals": [
            {
              "market_name": "Total Over 210.5",
              "outcome_name": "Over 210.5",
              "probability": 0.72,
              "source": "kalshi",
              "threshold": 210.5,
              "over_probability": 0.72,
              "market_type": "game_total",
              "movement": 0.03,
              "period": null,
              "is_winner": null,
              "resolution_source": null
            },
            {
              "market_name": "Total Over 220.5",
              "outcome_name": "Over 220.5",
              "probability": 0.46,
              "source": "kalshi",
              "threshold": 220.5,
              "over_probability": 0.46,
              "market_type": "game_total",
              "movement": -0.04,
              "period": null,
              "is_winner": null,
              "resolution_source": null
            },
            {
              "market_name": "Total Over 230.5",
              "outcome_name": "Over 230.5",
              "probability": 0.22,
              "source": "kalshi",
              "threshold": 230.5,
              "over_probability": 0.22,
              "market_type": "game_total",
              "movement": -0.05,
              "period": null,
              "is_winner": null,
              "resolution_source": null
            }
          ],
          "pace": {
            "total_scored": 130,
            "projected_total": 224.0,
            "fraction_elapsed": 0.58,
            "time_remaining_display": "Q3 5:42"
          }
        }
        """
        let gameMarkets = try decodeJSON(GameMarketsResponse.self, gameMarketsJSON)

        let admittedLiveForecast = MarketMapRail.LiveMarginForecast(
            LiveProjectedFinalAdmission2920.Printed(
                label: "BOS 114 - NYK 107",
                home: 114,
                away: 107,
                admitted: LiveProjectedFinalAdmission2920.AdmittedPair(
                    home: 114.0,
                    away: 107.0,
                    provenance: LiveProjectedFinalAdmission2920.Provenance(
                        bookmakerCount: 3,
                        scheduledStart: now.addingTimeInterval(-3_600),
                        earliestConfirmedAt: now.addingTimeInterval(-60),
                        latestCapturedAt: now.addingTimeInterval(-30),
                        unit: .points,
                        period: .fullGame
                    )
                )
            )
        )

        let marketMapView = MarketMapView(
            gameMarkets: gameMarkets,
            eventStatus: "live",
            commenceTime: now.addingTimeInterval(-3_600),
            homeTeam: "Boston Celtics",
            awayTeam: "New York Knicks",
            homeAbbr: "BOS",
            awayAbbr: "NYK",
            homeColor: Color(hex: "#007A33"),
            awayColor: Color(hex: "#F58426"),
            sportKey: "basketball_nba",
            homeSpread: -4.5,
            liveForecast: admittedLiveForecast,
            overUnder: 219.5,
            openingOverUnder: 216.5,
            homeScore: 68,
            awayScore: 62,
            absenceStatedAbove: false
        )

        let settledMarketMapView = MarketMapView(
            gameMarkets: gameMarkets,
            eventStatus: "completed",
            commenceTime: now.addingTimeInterval(-10_800),
            homeTeam: "Boston Celtics",
            awayTeam: "New York Knicks",
            homeAbbr: "BOS",
            awayAbbr: "NYK",
            homeColor: Color(hex: "#007A33"),
            awayColor: Color(hex: "#F58426"),
            sportKey: "basketball_nba",
            homeSpread: -4.5,
            liveForecast: nil,
            overUnder: 219.5,
            openingOverUnder: 216.5,
            homeScore: 112,
            awayScore: 109,
            absenceStatedAbove: false
        )

        let spectrumView = TotalPointsSpectrumView(
            gameMarkets: gameMarkets,
            eventStatus: "live",
            commenceTime: now.addingTimeInterval(-3_600),
            homeTeam: "Boston Celtics",
            awayTeam: "New York Knicks",
            homeColor: Color(hex: "#007A33"),
            awayColor: Color(hex: "#F58426"),
            sportKey: "basketball_nba",
            overUnder: 219.5,
            openingOverUnder: 216.5,
            homeScore: 68,
            awayScore: 62
        )

        func verifyRemaining<V: View>(_ name: String, _ view: V) throws {
            let baseline = try renderHosted(view, override: nil)
            let off = try renderHosted(view, override: false)
            let on = try renderHosted(view, override: true)

            XCTAssertEqual(
                differingPixels(baseline, off), 0,
                "\(name): Differentiate Without Color OFF must be pixel-identical to baseline"
            )
            XCTAssertGreaterThan(
                differingPixels(off, on), 0,
                "\(name): Differentiate Without Color ON must visibly add non-color cues"
            )
        }

        let prevRM = ReduceMotionSupport.testingOverride
        ReduceMotionSupport.testingOverride = true
        defer { ReduceMotionSupport.testingOverride = prevRM }

        try verifyRemaining("StatusBadge", statusBadgeView)
        try verifyRemaining("DiscoverRoundupCardView", roundupView)
        try verifyRemaining("MarketMapView (live)", marketMapView)
        try verifyRemaining("MarketMapView (settled)", settledMarketMapView)
        try verifyRemaining("TotalPointsSpectrumView", spectrumView)

        let remainingStack = VStack(alignment: .leading, spacing: 14) {
            statusBadgeView
            roundupView
            marketMapView
            settledMarketMapView
            spectrumView
        }
        let remOff = try renderHosted(remainingStack, override: false)
        let remOn = try renderHosted(remainingStack, override: true)
        XCTAssertGreaterThan(differingPixels(remOff, remOn), 0)

        if let rawDir = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_12317_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_12317_DIR"],
           !rawDir.isEmpty {
            let dir = URL(fileURLWithPath: rawDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try XCTUnwrap(remOff.pngData()).write(to: dir.appendingPathComponent("dwc-remaining-off.png"), options: .atomic)
            try XCTUnwrap(remOn.pngData()).write(to: dir.appendingPathComponent("dwc-remaining-on.png"), options: .atomic)
        }
    }
}
#endif
