import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class LargeTextNoCutoffs14200Tests: XCTestCase {

    private func makeDecoder() -> JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }

    private func decodeEvent(_ json: String) throws -> FeedEventData {
        try makeDecoder().decode(FeedEventData.self, from: Data(json.utf8))
    }

    private func decodeMarket(_ json: String) throws -> FuturesMarketDetail {
        try makeDecoder().decode(FuturesMarketDetail.self, from: Data(json.utf8))
    }

    private func liveSoccerMilanRoma() throws -> FeedEventData {
        try decodeEvent("""
        {
          "id": 142001,
          "sport": "soccer_italy_serie_a",
          "sport_name": "Serie A",
          "home_team": "AS Roma",
          "away_team": "AC Milan",
          "commence_time": "2026-12-01T17:00:00Z",
          "status": "live",
          "home_score": 1,
          "away_score": 1,
          "current_odds": {
            "home_probability": 0.412,
            "away_probability": 0.317,
            "draw_probability": 0.271
          },
          "prematch_odds": {
            "home_probability": 0.42,
            "away_probability": 0.30,
            "draw_probability": 0.28,
            "home_rendered_percent": 42,
            "away_rendered_percent": 30
          }
        }
        """)
    }

    private func finishedNBACelticsMavericks() throws -> FeedEventData {
        try decodeEvent("""
        {
          "id": 142002,
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "home_team": "Boston Celtics",
          "away_team": "Dallas Mavericks",
          "commence_time": "2026-12-01T01:00:00Z",
          "status": "completed",
          "home_score": 125,
          "away_score": 108,
          "prematch_odds": {
            "home_probability": 0.574,
            "away_probability": 0.426,
            "home_rendered_percent": 57,
            "away_rendered_percent": 43
          }
        }
        """)
    }

    private func futuroMarketDetail() throws -> (FuturesMarketDetail, FuturesAtlasPresentation11666.PagePresentation) {
        let json = """
        {
          "id": 142003,
          "name": "Will Futuro Nazionale get at least 3% of the vote?",
          "category": "Politics",
          "llm_sport_category": "politics",
          "source": "polymarket",
          "source_count": 2,
          "status": "open",
          "resolution_date": "2027-06-01T00:00:00Z",
          "outcomes": [
            {"id": 1, "name": "Yes", "probability": 0.38, "rendered_percent": 38, "rank": 1},
            {"id": 2, "name": "No", "probability": 0.62, "rendered_percent": 62, "rank": 2}
          ]
        }
        """
        let market = try decodeMarket(json)
        let presentation = FuturesAtlasPresentation11666.build(market: market)
        return (market, presentation)
    }

    private func snowMarketDetail() throws -> (FuturesMarketDetail, FuturesAtlasPresentation11666.PagePresentation) {
        let json = """
        {
          "id": 142004,
          "name": "Where will it snow next?",
          "category": "Weather",
          "llm_sport_category": "weather",
          "source": "kalshi",
          "source_count": 1,
          "status": "open",
          "resolution_date": "2026-12-31T00:00:00Z",
          "outcomes": [
            {"id": 11, "name": "Chicago", "probability": 0.44, "rendered_percent": 44, "rank": 1},
            {"id": 12, "name": "Denver", "probability": 0.31, "rendered_percent": 31, "rank": 2},
            {"id": 13, "name": "Boston", "probability": 0.14, "rendered_percent": 14, "rank": 3},
            {"id": 14, "name": "New York", "probability": 0.11, "rendered_percent": 11, "rank": 4}
          ]
        }
        """
        let market = try decodeMarket(json)
        let presentation = FuturesAtlasPresentation11666.build(market: market)
        return (market, presentation)
    }

    private func sampleWeatherData() throws -> ([WeatherFeaturedItem], [WeatherCity]) {
        let dec = makeDecoder()
        let featured = try dec.decode([WeatherFeaturedItem].self, from: Data("""
        [
          {
            "q": "Will New York City record at least 6 inches of snow before January?",
            "prob": 68,
            "src": "polymarket",
            "tag": "snow",
            "closes": "Dec 31",
            "market_id": 142004
          }
        ]
        """.utf8))
        let cities = try dec.decode([WeatherCity].self, from: Data("""
        [
          {
            "id": "nyc",
            "name": "New York",
            "region": "Northeast",
            "srcs": ["kalshi"],
            "market_id": 142005,
            "high": {
              "unit": "F",
              "mode": 48,
              "dist": [
                {"label": "44° to 45°", "prob": 18},
                {"label": "46° to 47°", "prob": 29},
                {"label": "48° to 49°", "prob": 42},
                {"label": "50° or higher", "prob": 11}
              ]
            }
          }
        ]
        """.utf8))
        return (featured, cities)
    }

    private func layoutHosted<V: View>(
        _ content: V,
        width: CGFloat,
        fixedHeight: CGFloat? = nil,
        typeSize: DynamicTypeSize
    ) -> (host: UIViewController, window: UIWindow) {
        let wrapped = content
            .environment(\.colorScheme, .light)
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))

        let hc = hostForMeasurement(wrapped, at: typeSize)
        hc.sizingOptions = [.intrinsicContentSize]
        hc.view.insetsLayoutMarginsFromSafeArea = false
        let measuredHeight: CGFloat
        if let fixedHeight {
            measuredHeight = fixedHeight
        } else {
            hc.view.bounds = CGRect(x: 0, y: 0, width: width, height: 2400)
            let fit = hc.sizeThatFits(in: CGSize(width: width, height: UIView.layoutFittingExpandedSize.height))
            measuredHeight = max(ceil(fit.height), ceil(hc.view.intrinsicContentSize.height), 44) + 8
        }
        hc.view.frame = CGRect(x: 0, y: 0, width: width, height: measuredHeight)
        let window = UIWindow(frame: hc.view.frame)
        window.rootViewController = hc
        window.isHidden = false

        let until = Date().addingTimeInterval(0.25)
        repeat {
            hc.view.setNeedsLayout()
            hc.view.layoutIfNeeded()
            RunLoop.current.run(until: min(until, Date().addingTimeInterval(0.01)))
        } while Date() < until

        if fixedHeight == nil {
            let finalFit = hc.sizeThatFits(in: CGSize(width: width, height: UIView.layoutFittingExpandedSize.height))
            let finalHeight = max(ceil(finalFit.height), ceil(hc.view.intrinsicContentSize.height), measuredHeight)
            if finalHeight > hc.view.bounds.height {
                hc.view.frame = CGRect(x: 0, y: 0, width: width, height: finalHeight)
                window.frame = hc.view.frame
                hc.view.setNeedsLayout()
                hc.view.layoutIfNeeded()
            }
        }
        return (hc, window)
    }

    private func collectLabels(in root: UIView) -> [UILabel] {
        var result: [UILabel] = []
        if let label = root as? UILabel { result.append(label) }
        for child in root.subviews { result.append(contentsOf: collectLabels(in: child)) }
        return result
    }

    private func collectAccessibilityFrames(in root: UIView, coordinateSpace: UIView) -> [(label: String, frame: CGRect)] {
        var out: [(String, CGRect)] = []
        func visit(_ obj: Any) {
            if let view = obj as? UIView {
                if let label = view.accessibilityLabel, !label.isEmpty {
                    let rect = view.convert(view.bounds, to: coordinateSpace)
                    out.append((label, rect))
                }
                if let uiLabel = view as? UILabel, let text = uiLabel.text, !text.isEmpty {
                    let rect = uiLabel.convert(uiLabel.bounds, to: coordinateSpace)
                    out.append((text, rect))
                }
                if let elements = view.accessibilityElements {
                    for el in elements { visit(el) }
                }
                for sub in view.subviews { visit(sub) }
            } else if let nsObj = obj as? NSObject {
                if let label = nsObj.accessibilityLabel, !label.isEmpty {
                    out.append((label, nsObj.accessibilityFrame))
                }
            }
        }
        visit(root)
        return out
    }

    private func assertAllDescendantsWithinHorizontalBounds(
        in root: UIView,
        maxWidth: CGFloat,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        func check(_ view: UIView) {
            let rect = view.convert(view.bounds, to: root)
            if view !== root && rect.width > 0.5 && rect.height > 0.5 && !view.isHidden {
                let desc = String(describing: type(of: view))
                if !desc.contains("_UIHostingScrollView") && !desc.contains("ScrollView") {
                    XCTAssertGreaterThanOrEqual(
                        rect.minX,
                        -1.0,
                        "View clipped past left edge (\(desc), rect=\(rect))",
                        file: file,
                        line: line
                    )
                    XCTAssertLessThanOrEqual(
                        rect.maxX,
                        maxWidth + 1.0,
                        "View clipped past right edge (\(desc), rect=\(rect))",
                        file: file,
                        line: line
                    )
                }
            }
            for child in view.subviews { check(child) }
        }
        check(root)
    }

    func testSportsLiveSoccerDrawAndNBACelticsMavericksDoNotTruncateOrOverlapAtLargerText() throws {
        let soccer = try liveSoccerMilanRoma()
        let nba = try finishedNBACelticsMavericks()

        for typeSize in [DynamicTypeSize.xxxLarge, DynamicTypeSize.accessibility5] {
            for cardWidth in [CGFloat(326), CGFloat(358)] {
                let soccerHosted = layoutHosted(
                    EventCardView(event: soccer, reason: nil, showsTeamFollowBar: false)
                        .frame(width: cardWidth),
                    width: cardWidth,
                    typeSize: typeSize
                )
                defer { soccerHosted.window.isHidden = true }
                for label in collectLabels(in: soccerHosted.host.view) {
                    let text = label.text ?? ""
                    XCTAssertFalse(text.contains("\u{2026}"), "Truncated label in soccer card at \(typeSize): \(text)")
                    XCTAssertFalse(text.hasPrefix("Dr") && text != "Draw" && text.count <= 4, "Truncated Draw label: \(text)")
                }

                let nbaHosted = layoutHosted(
                    EventCardView(event: nba, reason: nil, showsTeamFollowBar: false)
                        .frame(width: cardWidth),
                    width: cardWidth,
                    typeSize: typeSize
                )
                defer { nbaHosted.window.isHidden = true }
                for label in collectLabels(in: nbaHosted.host.view) {
                    let text = label.text ?? ""
                    XCTAssertFalse(text.contains("\u{2026}"), "Truncated label in NBA card at \(typeSize): \(text)")
                    XCTAssertFalse(text.hasPrefix("Cel") && text != "Celtics", "Truncated Celtics: \(text)")
                    XCTAssertFalse(text.hasPrefix("Mave") && text != "Mavericks", "Truncated Mavericks: \(text)")
                }

                // Verify that the 57% pregame column and 125 score column never touch.
                let items = collectAccessibilityFrames(in: nbaHosted.host.view, coordinateSpace: nbaHosted.host.view)
                let pre57Rects = items.filter { $0.label == "57%" || $0.label.contains("57 percent") }.map(\.frame)
                let score125Rects = items.filter { $0.label == "125" }.map(\.frame)
                for p in pre57Rects {
                    for s in score125Rects {
                        if abs(p.midY - s.midY) < max(p.height, s.height) * 0.75 {
                            XCTAssertGreaterThanOrEqual(
                                s.minX - p.maxX,
                                6.0,
                                "57% and 125 collided at \(typeSize) width \(cardWidth): p=\(p), s=\(s)"
                            )
                        }
                    }
                }
            }
        }
    }

    func testMarketTitlesWrapWithoutTruncationAtLargestSizes() throws {
        let (futuro, futuroPres) = try futuroMarketDetail()
        let (snow, snowPres) = try snowMarketDetail()

        for (market, pres) in [(futuro, futuroPres), (snow, snowPres)] {
            for typeSize in [DynamicTypeSize.xxxLarge, DynamicTypeSize.accessibility5] {
                let hosted = layoutHosted(
                    FuturesAtlasHeadlineCard192A(
                        market: market,
                        header: pres.header,
                        headlineRows: FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: pres.body),
                        allFieldLabel: "All 12 outcomes",
                        isNumericallyOrdered: false,
                        timelineOutcomes: nil,
                        onOpenDetails: {},
                        onOpenFullField: {}
                    )
                    .padding(.horizontal, 16)
                    .frame(width: 390),
                    width: 390,
                    typeSize: typeSize
                )
                defer { hosted.window.isHidden = true }
                for label in collectLabels(in: hosted.host.view) {
                    let text = label.text ?? ""
                    XCTAssertFalse(text.contains("\u{2026}"), "Truncated market title at \(typeSize): \(text)")
                }
                assertAllDescendantsWithinHorizontalBounds(in: hosted.host.view, maxWidth: 390)
            }
        }
    }

    func testWeatherPageFits390ptViewportAndNeverClipsEdgesOrPercentages() throws {
        let (featured, cities) = try sampleWeatherData()
        for typeSize in [DynamicTypeSize.xxxLarge, DynamicTypeSize.accessibility5] {
            let hosted = layoutHosted(
                NavigationStack {
                    WeatherView(preloadedFeatured: featured, preloadedCities: cities)
                },
                width: 390,
                fixedHeight: 844,
                typeSize: typeSize
            )
            defer { hosted.window.isHidden = true }
            for label in collectLabels(in: hosted.host.view) {
                let text = label.text ?? ""
                XCTAssertFalse(text.contains("\u{2026}"), "Truncated Weather label at \(typeSize): \(text)")
            }
            assertAllDescendantsWithinHorizontalBounds(in: hosted.host.view, maxWidth: 390)
        }
    }

    private func renderPanel<V: View>(
        _ view: V,
        width: CGFloat = 390,
        fixedHeight: CGFloat? = nil,
        typeSize: DynamicTypeSize
    ) throws -> UIImage {
        let hosted = layoutHosted(view, width: width, fixedHeight: fixedHeight, typeSize: typeSize)
        defer { hosted.window.isHidden = true }
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        return UIGraphicsImageRenderer(size: hosted.host.view.bounds.size, format: format).image { _ in
            hosted.host.view.drawHierarchy(in: hosted.host.view.bounds, afterScreenUpdates: true)
        }
    }

    func testRender390ptProofSheetsAtDefaultXxxLargeAndAx5IfRequested() throws {
        guard let outputDir = ProcessInfo.processInfo.environment["BAINLUCK_RENDER_14200_DIR"], !outputDir.isEmpty else {
            return
        }
        try FileManager.default.createDirectory(atPath: outputDir, withIntermediateDirectories: true)

        let soccer = try liveSoccerMilanRoma()
        let nba = try finishedNBACelticsMavericks()
        let (futuro, futuroPres) = try futuroMarketDetail()
        let (snow, snowPres) = try snowMarketDetail()
        let (featured, cities) = try sampleWeatherData()

        let variants: [(filename: String, title: String, size: DynamicTypeSize, weatherHeight: CGFloat)] = [
            ("sheet-14200-default.png", "1. Default (.large)", .large, 820),
            ("sheet-14200-xxxlarge.png", "2. Largest Ordinary (.xxxLarge)", .xxxLarge, 1020),
            ("sheet-14200-ax5.png", "3. Largest Accessibility (.accessibility5)", .accessibility5, 1950),
        ]

        for (filename, title, typeSize, weatherHeight) in variants {
            func wrapCard<V: View>(_ view: V) -> some View {
                view
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 6)
                    .frame(width: 390, alignment: .leading)
                    .background(Color(.systemGroupedBackground))
            }

            let headerPanel = try renderPanel(
                Text("#14200 · 390pt · \(title)")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .background(Color(.systemGroupedBackground)),
                typeSize: typeSize
            )

            // Render each card as its own panel so even AX5 stays below Simulator's snapshot surface ceiling.
            let soccerPanel = try renderPanel(
                wrapCard(
                    EventCardView(event: soccer, reason: nil, showsTeamFollowBar: false)
                        .padding(10)
                        .background(Color(.systemBackground), in: RoundedRectangle(cornerRadius: 12))
                ),
                typeSize: typeSize
            )

            let nbaPanel = try renderPanel(
                wrapCard(
                    EventCardView(event: nba, reason: nil, showsTeamFollowBar: false)
                        .padding(10)
                        .background(Color(.systemBackground), in: RoundedRectangle(cornerRadius: 12))
                ),
                typeSize: typeSize
            )

            let futuroPanel = try renderPanel(
                wrapCard(
                    FuturesAtlasHeadlineCard192A(
                        market: futuro,
                        header: futuroPres.header,
                        headlineRows: FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: futuroPres.body),
                        allFieldLabel: "All 12 outcomes",
                        isNumericallyOrdered: false,
                        timelineOutcomes: nil,
                        onOpenDetails: {},
                        onOpenFullField: {}
                    )
                ),
                typeSize: typeSize
            )

            let snowPanel = try renderPanel(
                wrapCard(
                    FuturesAtlasHeadlineCard192A(
                        market: snow,
                        header: snowPres.header,
                        headlineRows: FuturesAtlasPresentation11666.firstScreenHeadlineRows192A(for: snowPres.body),
                        allFieldLabel: nil,
                        isNumericallyOrdered: false,
                        timelineOutcomes: nil,
                        onOpenDetails: {},
                        onOpenFullField: {}
                    )
                ),
                typeSize: typeSize
            )

            // WeatherView is full-bleed inside NavigationStack (390pt), never inset inside a 358pt box.
            let weatherPanel = try renderPanel(
                WeatherView(preloadedFeatured: featured, preloadedCities: cities)
                    .frame(width: 390, height: weatherHeight)
                    .background(Color(.systemGroupedBackground)),
                fixedHeight: weatherHeight,
                typeSize: typeSize
            )

            let panels = [headerPanel, soccerPanel, nbaPanel, futuroPanel, snowPanel, weatherPanel]
            let totalHeight = panels.reduce(CGFloat(0)) { $0 + $1.size.height }
            let format = UIGraphicsImageRendererFormat()
            format.scale = 2.0
            let composite = UIGraphicsImageRenderer(size: CGSize(width: 390, height: totalHeight), format: format).image { _ in
                var y: CGFloat = 0
                for panel in panels {
                    panel.draw(at: CGPoint(x: 0, y: y))
                    y += panel.size.height
                }
            }

            let outURL = URL(fileURLWithPath: outputDir).appendingPathComponent(filename)
            guard let png = composite.pngData() else {
                XCTFail("Failed to encode \(filename)")
                return
            }
            try png.write(to: outURL)
        }
    }
}
