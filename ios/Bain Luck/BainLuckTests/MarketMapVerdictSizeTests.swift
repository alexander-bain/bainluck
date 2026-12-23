import SwiftUI
#if canImport(UIKit)
import UIKit
#endif
import XCTest
@testable import Bain_Luck

/// Item 2 (Fable on #14034) & #14099: the market map's settled verdict check/cross
/// AND row labels ("Over 2.5", "Sabalenka by 5.5+") grow with Dynamic Type,
/// without clipping or overlapping at the largest accessibility text size.
final class MarketMapVerdictSizeTests: XCTestCase {

    @MainActor
    private func naturalHeight<V: View>(
        of view: V,
        width: CGFloat = 200,
        at size: DynamicTypeSize
    ) -> CGFloat {
        let host = hostForMeasurement(view, at: size)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(
            in: CGSize(width: width, height: CGFloat.greatestFiniteMagnitude)
        ).height
    }

    @MainActor
    private func naturalSize<V: View>(
        of view: V,
        width: CGFloat = CGFloat.greatestFiniteMagnitude,
        at size: DynamicTypeSize
    ) -> CGSize {
        let host = hostForMeasurement(view, at: size)
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return host.sizeThatFits(
            in: CGSize(width: width, height: CGFloat.greatestFiniteMagnitude)
        )
    }

    @MainActor
    func testMarketMapAndSpectrumVerdictMarksScaleWithDynamicType() {
        let spectrumDefault = naturalHeight(
            of: Text("✓").font(TotalPointsSpectrumView.verdictMarkFont),
            at: .large
        )
        let spectrumLargest = naturalHeight(
            of: Text("✓").font(TotalPointsSpectrumView.verdictMarkFont),
            at: .accessibility5
        )
        XCTAssertGreaterThan(
            spectrumLargest,
            spectrumDefault * 1.8,
            "TotalPointsSpectrumView verdict mark must scale strongly with Dynamic Type"
        )

        let mapDefault = naturalHeight(
            of: Text("✗").font(MarketMapView.ladderVerdictFont),
            at: .large
        )
        let mapLargest = naturalHeight(
            of: Text("✗").font(MarketMapView.ladderVerdictFont),
            at: .accessibility5
        )
        XCTAssertGreaterThan(
            mapLargest,
            mapDefault * 1.8,
            "MarketMapView verdict mark must scale strongly with Dynamic Type"
        )
    }

    func testSettledVerdictMarksNoLongerUseFixedSmallSystemFont() throws {
        let componentsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Components")

        let spectrumSrc = try String(
            contentsOf: componentsDir.appendingPathComponent("TotalPointsSpectrumView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(spectrumSrc.contains("static let verdictMarkFont = Font.caption.weight(.bold)"))
        XCTAssertTrue(spectrumSrc.contains(".font(Self.verdictMarkFont)"))
        XCTAssertFalse(
            spectrumSrc.contains(".font(.system(size: 9, weight: .bold))"),
            "TotalPointsSpectrumView settled verdict mark must not use a fixed 9pt system font"
        )

        let mapSrc = try String(
            contentsOf: componentsDir.appendingPathComponent("MarketMapView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(mapSrc.contains("static let ladderVerdictFont = Font.caption.weight(.bold)"))
        XCTAssertTrue(mapSrc.contains(".font(Self.ladderVerdictFont)"))
    }

    @MainActor
    func testMarketMapRowLabelsScaleWithDynamicType() throws {
        let label = MarketMapLadderLabel(text: "Over 2.5", color: .blue)
        let defaultSize = naturalSize(of: label, at: .large)
        let largestSize = naturalSize(of: label, at: .accessibility5)

        XCTAssertGreaterThan(
            largestSize.height,
            defaultSize.height * 1.8,
            "MarketMapLadderLabel height must scale strongly with Dynamic Type"
        )
        XCTAssertGreaterThan(
            largestSize.width,
            defaultSize.width * 1.8,
            "MarketMapLadderLabel width must scale strongly with Dynamic Type"
        )

        let componentsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Components")
        let labelSrc = try String(
            contentsOf: componentsDir.appendingPathComponent("MarketMapLadderLabel.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(labelSrc.contains("@ScaledMetric(relativeTo: .caption)"))
        XCTAssertFalse(
            labelSrc.contains(".font(.system(size: 10, weight: .heavy))"),
            "MarketMapLadderLabel must not use a fixed 10pt font"
        )
    }

    private func decodeMarkets(_ dict: [String: Any]) throws -> GameMarketsResponse {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let data = try JSONSerialization.data(withJSONObject: dict)
        return try decoder.decode(GameMarketsResponse.self, from: data)
    }

    @MainActor
    func testMarketMapStackedRowFitsWithoutOverflowAtLargestTextSize() throws {
        let totalsDict: [String: Any] = [
            "event_id": 15400101,
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "status": "completed",
            "home_score": 2,
            "away_score": 1,
            "totals": [0.5, 1.5, 2.5, 3.5, 4.5].map { line in
                [
                    "market_name": "Chelsea @ Arsenal: Total Goals O/U \(line)",
                    "outcome_name": "Over \(line) goals scored",
                    "threshold": line,
                    "over_probability": line <= 2.5 ? 0.999 : 0.001,
                    "source": "kalshi",
                    "market_type": "game_total",
                    "_market_id": 88101,
                ]
            },
        ]
        let tennisDict: [String: Any] = [
            "event_id": 15400102,
            "home_team": "Taylor Townsend",
            "away_team": "Aryna Sabalenka",
            "status": "completed",
            "home_score": 0,
            "away_score": 2,
            "spreads": [1.5, 3.5, 5.5].flatMap { line in
                [
                    [
                        "market_name": "Sabalenka vs Townsend: Game Spread",
                        "outcome_name": "Aryna Sabalenka wins by over \(line) games",
                        "threshold": line,
                        "probability": line <= 3.5 ? 0.99 : 0.02,
                        "source": "kalshi",
                        "market_type": "game_spread",
                        "_market_id": 88102,
                    ],
                    [
                        "market_name": "Sabalenka vs Townsend: Game Spread",
                        "outcome_name": "Taylor Townsend wins by over \(line) games",
                        "threshold": line,
                        "probability": 0.01,
                        "source": "kalshi",
                        "market_type": "game_spread",
                        "_market_id": 88102,
                    ],
                ]
            },
        ]

        let totalsMap = MarketMapView(
            gameMarkets: try decodeMarkets(totalsDict),
            eventStatus: "completed",
            homeTeam: "Arsenal",
            awayTeam: "Chelsea",
            homeAbbr: "ARS",
            awayAbbr: "CHE",
            homeColor: Color(hex: "#EF0107"),
            awayColor: Color(hex: "#034694"),
            sportKey: "soccer_epl",
            overUnder: 2.5,
            openingOverUnder: 2.5,
            homeScore: 2,
            awayScore: 1,
            absenceStatedAbove: true
        )
        let tennisMap = MarketMapView(
            gameMarkets: try decodeMarkets(tennisDict),
            eventStatus: "completed",
            homeTeam: "Taylor Townsend",
            awayTeam: "Aryna Sabalenka",
            homeAbbr: nil,
            awayAbbr: nil,
            homeColor: Color(hex: "#16A34A"),
            awayColor: Color(hex: "#7C3AED"),
            sportKey: "tennis_wta_us_open",
            homeScore: 0,
            awayScore: 2,
            absenceStatedAbove: true
        )

        for card in [AnyView(totalsMap), AnyView(tennisMap)] {
            let constrained = card.frame(width: 358).padding(16)
            let defaultSize = naturalSize(of: constrained, width: 390, at: .large)
            let ax5Size = naturalSize(of: constrained, width: 390, at: .accessibility5)
            XCTAssertLessThanOrEqual(ax5Size.width, 390.5)
            XCTAssertGreaterThan(ax5Size.height, defaultSize.height * 1.4)
        }
    }

    #if os(iOS)
    @MainActor
    func testRender14099MarketMapSheets() throws {
        let env = ProcessInfo.processInfo.environment
        let outRaw = env["TEST_RUNNER_EXPORT_14099_DIR"] ?? env["EXPORT_14099_DIR"]
        guard let outRaw, !outRaw.isEmpty else { return }
        let outDir = URL(fileURLWithPath: outRaw, isDirectory: true)
        try FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

        let finishedSoccerTotals = try decodeMarkets([
            "event_id": 15400101,
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "status": "completed",
            "home_score": 2,
            "away_score": 1,
            "totals": [0.5, 1.5, 2.5, 3.5, 4.5].map { line in
                [
                    "market_name": "Chelsea @ Arsenal: Total Goals O/U \(line)",
                    "outcome_name": "Over \(line) goals scored",
                    "threshold": line,
                    "over_probability": line <= 2.5 ? 0.999 : 0.001,
                    "source": "kalshi",
                    "market_type": "game_total",
                    "_market_id": 88101,
                ]
            },
        ])
        let panel1 = MarketMapView(
            gameMarkets: finishedSoccerTotals,
            eventStatus: "completed",
            homeTeam: "Arsenal",
            awayTeam: "Chelsea",
            homeAbbr: "ARS",
            awayAbbr: "CHE",
            homeColor: Color(hex: "#EF0107"),
            awayColor: Color(hex: "#034694"),
            sportKey: "soccer_epl",
            overUnder: 2.5,
            openingOverUnder: 2.5,
            homeScore: 2,
            awayScore: 1,
            absenceStatedAbove: true
        )

        let finishedTennisMargin = try decodeMarkets([
            "event_id": 15400102,
            "home_team": "Taylor Townsend",
            "away_team": "Aryna Sabalenka",
            "status": "completed",
            "home_score": 0,
            "away_score": 2,
            "spreads": [1.5, 3.5, 5.5].flatMap { line in
                [
                    [
                        "market_name": "Sabalenka vs Townsend: Game Spread",
                        "outcome_name": "Aryna Sabalenka wins by over \(line) games",
                        "threshold": line,
                        "probability": line <= 3.5 ? 0.99 : 0.02,
                        "source": "kalshi",
                        "market_type": "game_spread",
                        "_market_id": 88102,
                    ],
                    [
                        "market_name": "Sabalenka vs Townsend: Game Spread",
                        "outcome_name": "Taylor Townsend wins by over \(line) games",
                        "threshold": line,
                        "probability": 0.01,
                        "source": "kalshi",
                        "market_type": "game_spread",
                        "_market_id": 88102,
                    ],
                ]
            },
        ])
        let panel2 = MarketMapView(
            gameMarkets: finishedTennisMargin,
            eventStatus: "completed",
            homeTeam: "Taylor Townsend",
            awayTeam: "Aryna Sabalenka",
            homeAbbr: nil,
            awayAbbr: nil,
            homeColor: Color(hex: "#16A34A"),
            awayColor: Color(hex: "#7C3AED"),
            sportKey: "tennis_wta_us_open",
            homeScore: 0,
            awayScore: 2,
            absenceStatedAbove: true
        )

        let liveSoccerTotals = try decodeMarkets([
            "event_id": 15400103,
            "home_team": "Liverpool",
            "away_team": "Manchester City",
            "status": "live",
            "home_score": 1,
            "away_score": 1,
            "totals": [(0.5, 0.995), (1.5, 0.995), (2.5, 0.68), (3.5, 0.31), (4.5, 0.11)].map { pair in
                [
                    "market_name": "Man City @ Liverpool: Total Goals O/U \(pair.0)",
                    "outcome_name": "Over \(pair.0) goals scored",
                    "threshold": pair.0,
                    "over_probability": pair.1,
                    "source": "kalshi",
                    "market_type": "game_total",
                    "_market_id": 88103,
                ]
            },
        ])
        let panel3 = MarketMapView(
            gameMarkets: liveSoccerTotals,
            eventStatus: "live",
            commenceTime: Date().addingTimeInterval(-3600),
            homeTeam: "Liverpool",
            awayTeam: "Manchester City",
            homeAbbr: "LIV",
            awayAbbr: "MCI",
            homeColor: Color(hex: "#C8102E"),
            awayColor: Color(hex: "#6CABDD"),
            sportKey: "soccer_epl",
            overUnder: 2.5,
            openingOverUnder: 2.5,
            homeScore: 1,
            awayScore: 1,
            absenceStatedAbove: true
        )

        let panels: [(String, AnyView)] = [
            ("01-finished-totals", AnyView(panel1)),
            ("02-finished-margin", AnyView(panel2)),
            ("03-live-totals", AnyView(panel3)),
        ]

        for (tag, dynamicSize) in [("default", DynamicTypeSize.large), ("ax5", DynamicTypeSize.accessibility5)] {
            for (name, panel) in panels {
                let image = renderSheetPanel(panel, dynamicTypeSize: dynamicSize)
                let data = try XCTUnwrap(image.pngData())
                try data.write(to: outDir.appendingPathComponent("\(tag)-\(name).png"))
            }
        }
    }

    @MainActor
    private func renderSheetPanel<V: View>(
        _ view: V,
        width: CGFloat = 390,
        dynamicTypeSize: DynamicTypeSize
    ) -> UIImage {
        let uiCategory: UIContentSizeCategory = dynamicTypeSize == .accessibility5
            ? .accessibilityExtraExtraExtraLarge
            : .large
        let styled = view
            .frame(width: width - 32)
            .padding(16)
            .fixedSize(horizontal: false, vertical: true)
            .frame(width: width)
            .background(Color(uiColor: .systemGroupedBackground))
            .ignoresSafeArea()
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)
            .environment(\.horizontalSizeClass, .compact)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager())

        let host = hostForMeasurement(styled, at: dynamicTypeSize)
        host.overrideUserInterfaceStyle = .light
        host.additionalSafeAreaInsets = .zero
        host.view.insetsLayoutMarginsFromSafeArea = false
        host.traitOverrides.horizontalSizeClass = .compact
        host.traitOverrides.preferredContentSizeCategory = uiCategory
        host.view.traitOverrides.preferredContentSizeCategory = uiCategory

        let initialBounds = CGRect(x: 0, y: 0, width: width, height: 10)
        host.view.frame = initialBounds
        let measured = host.sizeThatFits(in: CGSize(width: width, height: 8000))
        let finalBounds = CGRect(x: 0, y: 0, width: width, height: max(120, ceil(measured.height)))
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: finalBounds)
        window.frame = finalBounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        for _ in 0..<4 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.02))
        }
        let renderer = UIGraphicsImageRenderer(bounds: finalBounds)
        return renderer.image { _ in
            window.drawHierarchy(in: finalBounds, afterScreenUpdates: true)
        }
    }
    #endif
}
