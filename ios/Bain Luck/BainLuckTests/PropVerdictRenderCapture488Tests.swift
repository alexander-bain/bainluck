import Foundation
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// Captures Before / After renders for Rulings 488 & 489: A (#12538) when `EXPORT_488_DIR`
/// (or `TEST_RUNNER_EXPORT_488_DIR`) is set.
@MainActor
final class PropVerdictRenderCapture488Tests: XCTestCase {

    private var exportDir: URL? {
        let raw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_488_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_488_DIR"]
        guard let raw, !raw.isEmpty else { return nil }
        return URL(fileURLWithPath: raw, isDirectory: true)
    }

    private func uiCategory(for dynamicTypeSize: DynamicTypeSize) -> UIContentSizeCategory {
        switch dynamicTypeSize {
        case .accessibility5: return .accessibilityExtraExtraExtraLarge
        case .accessibility3: return .accessibilityExtraLarge
        case .xxxLarge: return .extraExtraExtraLarge
        default: return .large
        }
    }

    private func renderIntrinsic<V: View>(
        _ view: V,
        width: CGFloat = 390,
        dynamicTypeSize: DynamicTypeSize,
        colorScheme: ColorScheme = .light
    ) -> UIImage {
        let uiCategory = self.uiCategory(for: dynamicTypeSize)
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let bg = colorScheme == .dark ? Color.black : Color(uiColor: .systemGroupedBackground)

        let styled = view
            .frame(width: max(1, width - 32))
            .padding(16)
            .fixedSize(horizontal: false, vertical: true)
            .frame(width: width)
            .background(bg)
            .ignoresSafeArea()
            .environment(\.colorScheme, colorScheme)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environment(\.horizontalSizeClass, .compact)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())

        let host = hostForMeasurement(styled, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = uiStyle
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory

        let initialSize = CGSize(width: width, height: 10)
        host.view.frame = CGRect(origin: .zero, size: initialSize)
        let measuredInitial = host.sizeThatFits(in: CGSize(width: width, height: 8000))
        let initialBounds = CGRect(origin: .zero, size: CGSize(width: width, height: max(120, ceil(measuredInitial.height) + 16)))

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: initialBounds)
        window.frame = initialBounds
        window.overrideUserInterfaceStyle = uiStyle
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let measuredFinal = host.sizeThatFits(in: CGSize(width: width, height: 8000))
        let finalHeight = max(120, ceil(measuredFinal.height))
        let finalBounds = CGRect(origin: .zero, size: CGSize(width: width, height: finalHeight))
        window.frame = finalBounds
        host.view.frame = finalBounds
        host.view.backgroundColor = colorScheme == .dark ? .black : .systemGroupedBackground
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = finalHeight > 1300 ? 1.0 : 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: finalBounds.size, format: fmt).image { _ in
            _ = window.drawHierarchy(in: finalBounds, afterScreenUpdates: true)
        }
        return image
    }

    private func save(_ image: UIImage, name: String) throws {
        guard let dir = exportDir else { return }
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let data = try XCTUnwrap(image.pngData())
        try data.write(to: dir.appendingPathComponent(name))
    }

    func testCaptureAllFourSurfacesDefaultAndLargest() throws {
        guard exportDir != nil else { return }

        // Enable Event Page Atlas so EventAtlasStoryCards11666 & EventAtlasFootballCards11666 paths render
        let prevAtlas = UserDefaults.standard.object(forKey: ReleaseSurfaces.eventPageAtlasLaunchKey)
        UserDefaults.standard.set(true, forKey: ReleaseSurfaces.eventPageAtlasLaunchKey)
        defer {
            if let prevAtlas {
                UserDefaults.standard.set(prevAtlas, forKey: ReleaseSurfaces.eventPageAtlasLaunchKey)
            } else {
                UserDefaults.standard.removeObject(forKey: ReleaseSurfaces.eventPageAtlasLaunchKey)
            }
        }

        let now = ISO8601DateFormatter().date(from: "2026-11-08T21:30:00Z")!
        let nowISO = "2026-11-08T21:30:00Z"
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        // 1. Finished NFL game: PairedMilestonesCard + NFLMilestoneCardView9483
        let sacksCard = EventAtlasFootballCards11666.PairedMilestonesCard(
            family: .sacks,
            phase: .after,
            awayShort: "Eagles",
            homeShort: "Cowboys",
            awayActual: 4,
            homeActual: 2,
            groups: [
                .init(
                    threshold: 2,
                    targetLabel: "2+",
                    away: .init(id: "s-a-2", side: .away, teamLabel: "Eagles", threshold: 2, targetLabel: "2+", pregameChance: 0.72, liveChance: nil, observedAt: now, isStaleLive: false, verdict: .won, rawSource: "kalshi", sourceCount: 1),
                    home: .init(id: "s-h-2", side: .home, teamLabel: "Cowboys", threshold: 2, targetLabel: "2+", pregameChance: 0.64, liveChance: nil, observedAt: now, isStaleLive: false, verdict: .won, rawSource: "kalshi", sourceCount: 1)
                ),
                .init(
                    threshold: 3,
                    targetLabel: "3+",
                    away: .init(id: "s-a-3", side: .away, teamLabel: "Eagles", threshold: 3, targetLabel: "3+", pregameChance: 0.48, liveChance: nil, observedAt: now, isStaleLive: false, verdict: .won, rawSource: "kalshi", sourceCount: 1),
                    home: .init(id: "s-h-3", side: .home, teamLabel: "Cowboys", threshold: 3, targetLabel: "3+", pregameChance: 0.39, liveChance: nil, observedAt: now, isStaleLive: false, verdict: .lost, rawSource: "kalshi", sourceCount: 1)
                ),
            ]
        )
        let nflMilestone = NFLMilestoneCard9483(
            id: "barkley-rush",
            player: "Saquon Barkley",
            stat: "Rushing Yards",
            side: .away,
            basis: .pregameMark,
            rungs: [
                .init(threshold: 100, chance: 0.56, observedAt: nowISO, rowID: "b-100", hit: true),
                .init(threshold: 125, chance: 0.31, observedAt: nowISO, rowID: "b-125", hit: true),
                .init(threshold: 150, chance: 0.14, observedAt: nowISO, rowID: "b-150", hit: false),
            ],
            actual: 141
        )
        let nflState = NFLCardDeckState9483()
        let nflSacksOnly = EventAtlasFootballPairedMilestonesCardView11666(
            card: sacksCard, awayColor: Color(hex: "#004C54"), homeColor: Color(hex: "#041E42"), state: nflState, expanded: true
        )
        .padding(14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        let nflMilestoneOnly = NFLMilestoneCardView9483(
            card: nflMilestone, color: Color(hex: "#004C54"), state: nflState, expanded: true
        )
        .padding(14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))
        let nflView = VStack(alignment: .leading, spacing: 16) {
            EventAtlasFootballPairedMilestonesCardView11666(
                card: sacksCard, awayColor: Color(hex: "#004C54"), homeColor: Color(hex: "#041E42"), state: nflState, expanded: true
            )
            Divider()
            NFLMilestoneCardView9483(
                card: nflMilestone, color: Color(hex: "#004C54"), state: nflState, expanded: true
            )
        }
        .padding(14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))

        // 2. Finished NBA game: NBALadderCardView9483 (Atlas ON) + Detail readout
        let nbaFixtureURL = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("Fixtures/event-15320337-game-matrix-9483-nba-final.20261015.json")
        struct NBABody: Decodable {
            let homeScore: Int?
            let awayScore: Int?
            let gameQuestionMatrix: EventQuestionMatrix?
        }
        let nbaBody = try decoder.decode(NBABody.self, from: Data(contentsOf: nbaFixtureURL))
        let nbaInput = NBALadderCard9483.Input(
            matrix: nbaBody.gameQuestionMatrix,
            status: "completed",
            commenceTime: ISO8601DateFormatter().date(from: "2026-10-04T23:00:00Z"),
            homeScore: nbaBody.homeScore,
            awayScore: nbaBody.awayScore,
            pregameProjection: nil,
            homeShort: "Clippers",
            awayShort: "Warriors",
            now: ISO8601DateFormatter().date(from: "2026-10-05T04:00:00Z")!
        )
        let nbaTotalCard = try XCTUnwrap(NBALadderCard9483.total(nbaInput))
        let nbaState = NFLCardDeckState9483()
        let nbaView = VStack(alignment: .leading, spacing: 14) {
            NBALadderCardView9483(
                card: nbaTotalCard, awayColor: Color(hex: "#1D428A"), homeColor: Color(hex: "#C8102E"), state: nbaState, expanded: true
            )
        }
        .padding(14)
        .background(Color.cardBackground)
        .clipShape(RoundedRectangle(cornerRadius: 16))

        // 3. Related-markets stat tracker + Props matrix (actual_only graded rows)
        let statFuturesJSON = #"""
        [
          {
            "market_id": 88001,
            "market_name": "Austin Reaves: Points",
            "display_category": "game_prop",
            "category": "game_prop",
            "source": "kalshi",
            "outcome_id": 880011,
            "outcome_name": "Austin Reaves: Over 21.5",
            "probability": 0.62
          },
          {
            "market_id": 88002,
            "market_name": "LeBron James: Assists",
            "display_category": "game_prop",
            "category": "game_prop",
            "source": "kalshi",
            "outcome_id": 880021,
            "outcome_name": "LeBron James: Over 8.5",
            "probability": 0.44
          }
        ]
        """#
        let statFutures = try decoder.decode([RelatedFuture].self, from: Data(statFuturesJSON.utf8))
        let boxScore: [String: [String: Double]] = [
            "Austin Reaves": ["points": 26],
            "LeBron James": ["assists": 6],
        ]

        let matrixFixtureURL = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("Fixtures/game-markets-10236-during-matrix.route.json")
        var matrixDict = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: matrixFixtureURL)) as? [String: Any])
        var duringDict = try XCTUnwrap(matrixDict["during_player_props"] as? [String: Any])
        var rowsArr = try XCTUnwrap(duringDict["rows"] as? [[String: Any]])
        rowsArr = rowsArr.map { orig in
            var r = orig
            r["current"] = ["state": "actual_only", "probability": NSNull(), "basis": NSNull(), "observed_at": NSNull()]
            let key = (r["question_key"] as? String) ?? ""
            let isHit = key.contains("ge:2") || key.contains("ge:1")
            r["result"] = ["actual": 2, "hit": isHit]
            return r
        }
        duringDict["rows"] = rowsArr
        matrixDict["during_player_props"] = duringDict
        matrixDict["status"] = "completed"
        let matrixGM = try decoder.decode(GameMarketsResponse.self, from: JSONSerialization.data(withJSONObject: matrixDict))
        let duringProps = try XCTUnwrap(matrixGM.duringPlayerProps)

        let relatedView = VStack(alignment: .leading, spacing: 14) {
            RelatedFuturesView.statPropsSectionForTest488(
                futures: statFutures,
                teamColor: Color(hex: "#552583"),
                boxScore: boxScore,
                eventStatus: "completed"
            )
            EventPropsMatrixView(
                props: duringProps,
                gameEnded: true,
                displayAsOf: ISO8601DateFormatter().date(from: "2026-10-03T07:09:00Z")!
            )
            .padding(12)
            .background(Color.cardBackground)
            .clipShape(RoundedRectangle(cornerRadius: 16))
        }

        // 4. Market Map + TotalPointsSpectrum settled rungs
        let totalMarkets = [2.5, 3.5, 4.5, 5.5, 6.5, 7.5].map { line -> [String: Any] in
            [
                "market_name": "Minnesota @ Chicago WS: Total Runs O/U \(line)",
                "outcome_name": "Over \(line) runs scored",
                "threshold": line,
                "probability": line <= 5.5 ? 0.999 : 0.001,
                "source": "kalshi",
                "market_type": "game_total",
                "_market_id": 77100,
            ]
        }
        let mmDict: [String: Any] = [
            "event_id": 15305475,
            "home_team": "Chicago White Sox",
            "away_team": "Minnesota Twins",
            "status": "completed",
            "home_score": 4,
            "away_score": 2,
            "totals": totalMarkets,
        ]
        let mmGM = try decoder.decode(GameMarketsResponse.self, from: JSONSerialization.data(withJSONObject: mmDict))
        let marketMapView = VStack(alignment: .leading, spacing: 14) {
            TotalPointsSpectrumView(
                gameMarkets: mmGM,
                eventStatus: "completed",
                homeTeam: "Chicago White Sox",
                awayTeam: "Minnesota Twins",
                homeColor: Color(hex: "#27251F"),
                awayColor: Color(hex: "#002B5C"),
                sportKey: "baseball_mlb",
                overUnder: 4.5,
                openingOverUnder: 4.5,
                homeScore: 4,
                awayScore: 2
            )
            MarketMapView(
                gameMarkets: mmGM,
                eventStatus: "completed",
                homeTeam: "Chicago White Sox",
                awayTeam: "Minnesota Twins",
                homeAbbr: "CHW",
                awayAbbr: "MIN",
                homeColor: Color(hex: "#27251F"),
                awayColor: Color(hex: "#002B5C"),
                sportKey: "baseball_mlb",
                overUnder: 4.5,
                openingOverUnder: 4.5,
                homeScore: 4,
                awayScore: 2,
                absenceStatedAbove: true
            )
        }

        // 5. Live PlayerPropsCardView: threshold ladder + "Most ..." leader field (490: B)
        let propsCaptionJSON = """
        [
          {"market_name": "Kansas City Chiefs vs Buffalo Bills: Most Receiving Yards", "outcome_name": "Travis Kelce",
           "threshold": null, "over_probability": 0.42, "pregame_mark": 0.35, "source": "kalshi"},
          {"market_name": "Kansas City Chiefs vs Buffalo Bills: Most Receiving Yards", "outcome_name": "Khalil Shakir",
           "threshold": null, "over_probability": 0.28, "pregame_mark": 0.24, "source": "kalshi"},
          {"market_name": "Kansas City Chiefs vs Buffalo Bills: Passing Yards", "outcome_name": "Patrick Mahomes: 250+",
           "threshold": 250.0, "over_probability": 0.68, "pregame_mark": 0.58, "player_team": "home", "source": "kalshi"},
          {"market_name": "Kansas City Chiefs vs Buffalo Bills: Passing Yards", "outcome_name": "Patrick Mahomes: 275+",
           "threshold": 275.0, "over_probability": 0.51, "pregame_mark": 0.41, "player_team": "home", "source": "kalshi"},
          {"market_name": "Kansas City Chiefs vs Buffalo Bills: Passing Yards", "outcome_name": "Patrick Mahomes: 300+",
           "threshold": 300.0, "over_probability": 0.34, "pregame_mark": 0.25, "player_team": "home", "source": "kalshi"}
        ]
        """
        let liveProps = try decoder.decode([GameMarketPlayerProp].self, from: Data(propsCaptionJSON.utf8))
        let propsCaptionView = PlayerPropsCardView(
            playerProps: liveProps,
            homeTeam: "Kansas City Chiefs",
            awayTeam: "Buffalo Bills",
            homeColor: Color(hex: "#E31837"),
            awayColor: Color(hex: "#00338D"),
            eventStatus: "live",
            commenceTime: ISO8601DateFormatter().date(from: "2026-11-30T18:00:00Z"),
            homeAbbreviation: "KC",
            awayAbbreviation: "BUF",
            sportKey: "americanfootball_nfl"
        )

        for (tag, size) in [("default", DynamicTypeSize.large), ("largest", DynamicTypeSize.accessibility5)] {
            if size == .accessibility5 {
                try save(renderIntrinsic(nflSacksOnly, dynamicTypeSize: size), name: "nfl-sacks-\(tag).png")
                try save(renderIntrinsic(nflMilestoneOnly, dynamicTypeSize: size), name: "nfl-milestone-\(tag).png")
            } else {
                try save(renderIntrinsic(nflView, dynamicTypeSize: size), name: "nfl-\(tag).png")
            }
            try save(renderIntrinsic(nbaView, dynamicTypeSize: size), name: "nba-\(tag).png")
            try save(renderIntrinsic(relatedView, dynamicTypeSize: size), name: "related-\(tag).png")
            try save(renderIntrinsic(marketMapView, dynamicTypeSize: size), name: "marketmap-\(tag).png")
            try save(renderIntrinsic(propsCaptionView, dynamicTypeSize: size), name: "props-caption-\(tag).png")
        }
    }
}
#endif
