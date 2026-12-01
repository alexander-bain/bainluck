import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// 498: A — all five category destinations use one shared `SportCategoryView`
/// template backed by `/api/feed?category=<slug>`. No redesign for 1.0.8.
final class UnifiedCategoryTemplate498ATests: XCTestCase {

    func testAllFiveCategoriesUseUnifiedCategoryFeedContract() {
        let categories = ["entertainment", "tech", "economics", "weather", "politics"]
        for key in categories {
            XCTAssertTrue(
                SportCategoryViewModel.usesCategoryFeed(for: key),
                "\(key) must use the unified category feed"
            )
            XCTAssertNil(
                SportCategoryViewModel.feedMode(for: key),
                "\(key) must omit mode=sports"
            )
            XCTAssertFalse(
                SportCategoryViewModel.loadsLeagueMarkets(for: key),
                "\(key) must skip sports-only /api/leagues call"
            )
        }

        // Sports categories keep their existing sports-mode + league-markets path.
        for sport in ["basketball", "football", "baseball", "hockey", "soccer", "tennis", "golf"] {
            XCTAssertFalse(SportCategoryViewModel.usesCategoryFeed(for: sport))
            XCTAssertEqual(SportCategoryViewModel.feedMode(for: sport), "sports")
            XCTAssertTrue(SportCategoryViewModel.loadsLeagueMarkets(for: sport))
        }
    }

    func testAddDiscoverMachineryOmitsFlagWhenCategoryIsSet() {
        var q: [String: String] = [:]
        APIClient.addDiscoverMachinery252A(
            mode: nil,
            sport: nil,
            category: "entertainment",
            myTeamsOnly: false,
            includeFutures: true,
            tags: nil,
            to: &q
        )
        XCTAssertNil(q["machinery"], "Category browse must never send Discover's machinery=1")

        var discoverQ: [String: String] = [:]
        APIClient.addDiscoverMachinery252A(
            mode: nil,
            sport: nil,
            category: nil,
            myTeamsOnly: false,
            includeFutures: true,
            tags: nil,
            to: &discoverQ
        )
        XCTAssertEqual(discoverQ["machinery"], "1")
    }

    func testRouteDestinationRoutesAllFiveCategoriesThroughSportCategoryView() throws {
        let routePath = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views/Route.swift")
        let source = try String(contentsOf: routePath, encoding: .utf8)
        for expected in [
            "case .sportCategory(let key, let name): SportCategoryView(categoryKey: key, categoryName: name)",
            "case .weather: SportCategoryView(categoryKey: \"weather\", categoryName: \"Weather\")",
            "case .economics: SportCategoryView(categoryKey: \"economics\", categoryName: \"Economics\")",
            "case .politics: SportCategoryView(categoryKey: \"politics\", categoryName: \"Politics\")",
            "case .entertainment: SportCategoryView(categoryKey: \"entertainment\", categoryName: \"Entertainment\")",
        ] {
            XCTAssertTrue(source.contains(expected), "RouteDestination missing unified template route: \(expected)")
        }

        let viewsDir = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Bain Luck/Views")
        for fileName in ["MainTabView.swift", "MacMainWindowView.swift"] {
            let fileSrc = try String(contentsOf: viewsDir.appendingPathComponent(fileName), encoding: .utf8)
            for oldView in ["WeatherView()", "EconomicsView()", "PoliticsView()", "EntertainmentView()"] {
                XCTAssertFalse(fileSrc.contains(oldView), "\(fileName) must not build legacy \(oldView)")
            }
            for expected in [
                "SportCategoryView(categoryKey: \"weather\", categoryName: \"Weather\")",
                "SportCategoryView(categoryKey: \"economics\", categoryName: \"Economics\")",
                "SportCategoryView(categoryKey: \"politics\", categoryName: \"Politics\")",
                "SportCategoryView(categoryKey: \"entertainment\", categoryName: \"Entertainment\")",
            ] {
                XCTAssertTrue(fileSrc.contains(expected), "\(fileName) missing unified category route: \(expected)")
            }
        }
    }

    @MainActor
    func testAllFiveCategoriesRenderNonBlankUnifiedView() async throws {
        struct SampleMarket {
            let id: Int
            let name: String
            let outA: String
            let pctA: Double
            let outB: String
            let pctB: Double
        }
        let specs: [(key: String, title: String, markets: [SampleMarket])] = [
            ("entertainment", "Entertainment", [
                SampleMarket(id: 9101, name: "Oscars Best Picture", outA: "Sinners", pctA: 0.42, outB: "Hamnet", pctB: 0.28),
                SampleMarket(id: 9111, name: "Next James Bond Actor", outA: "Callum Turner", pctA: 0.36, outB: "Aaron Taylor-Johnson", pctB: 0.24),
                SampleMarket(id: 9121, name: "TIME Person of the Year 2026", outA: "Sam Altman", pctA: 0.31, outB: "Pope Leo XIV", pctB: 0.19),
            ]),
            ("tech", "Tech and business", [
                SampleMarket(id: 9102, name: "Best AI Model on Dec 31, 2026?", outA: "Google", pctA: 0.56, outB: "Anthropic", pctB: 0.34),
                SampleMarket(id: 9112, name: "Highest Valued Company Dec 31", outA: "NVIDIA", pctA: 0.62, outB: "Apple", pctB: 0.22),
                SampleMarket(id: 9122, name: "First Humanoids Shipped in 2026?", outA: "Yes", pctA: 0.44, outB: "No", pctB: 0.56),
            ]),
            ("economics", "Economics", [
                SampleMarket(id: 9103, name: "December Fed Rate Decision", outA: "Hold", pctA: 0.78, outB: "Cut 25 bps", pctB: 0.20),
                SampleMarket(id: 9113, name: "US CPI Year-over-Year in Nov", outA: "2.6%–2.8%", pctA: 0.51, outB: "2.9%+", pctB: 0.29),
                SampleMarket(id: 9123, name: "Q4 US Real GDP Growth", outA: "2.0%–2.9%", pctA: 0.47, outB: "3.0%+", pctB: 0.33),
            ]),
            ("weather", "Weather", [
                SampleMarket(id: 9104, name: "NYC High Temperature Today", outA: "55–59°F", pctA: 0.48, outB: "60–64°F", pctB: 0.31),
                SampleMarket(id: 9114, name: "Chicago High Temperature Today", outA: "42–46°F", pctA: 0.54, outB: "47–51°F", pctB: 0.27),
                SampleMarket(id: 9124, name: "Miami Daily Rainfall Over 0.1 in", outA: "No", pctA: 0.69, outB: "Yes", pctB: 0.31),
            ]),
            ("politics", "Politics", [
                SampleMarket(id: 9105, name: "2028 Presidential Winner", outA: "Democrat", pctA: 0.51, outB: "Republican", pctB: 0.47),
                SampleMarket(id: 9115, name: "US Senate Control After Midterms", outA: "Republican", pctA: 0.61, outB: "Democrat", pctB: 0.39),
                SampleMarket(id: 9125, name: "Federal Shutdown Before Year End?", outA: "No", pctA: 0.72, outB: "Yes", pctB: 0.28),
            ]),
        ]

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let env = ProcessInfo.processInfo.environment
        let outDir = env["TEST_RUNNER_BUILDER_C_RENDER_498A_DIR"] ?? env["BUILDER_C_RENDER_498A_DIR"]

        for spec in specs {
            let itemsJSON = spec.markets.map { m in
                #"""
                {
                  "type": "futures",
                  "score": 88,
                  "reason": "\#(m.outA) leads \#(m.name)",
                  "headline": "\#(m.outA) leads at \#(Int(m.pctA * 100))%",
                  "context_summary": "\#(m.outA) leads at \#(Int(m.pctA * 100))%",
                  "data": {
                    "id": \#(m.id),
                    "name": "\#(m.name)",
                    "sport": null,
                    "sport_name": null,
                    "llm_sport_category": "\#(spec.key)",
                    "source": "kalshi",
                    "source_count": 2,
                    "sources": ["kalshi", "polymarket"],
                    "market_tier": 1,
                    "market_type": "field",
                    "status": "open",
                    "resolution_date": "2026-12-31T17:00:00+00:00",
                    "price_observed_at": "2026-11-30T18:00:00+00:00",
                    "top_outcomes": [
                      {"id": \#(m.id * 10 + 1), "name": "\#(m.outA)", "probability": \#(m.pctA), "rank": 1, "movement": null, "rendered_percent": \#(Int(m.pctA * 100))},
                      {"id": \#(m.id * 10 + 2), "name": "\#(m.outB)", "probability": \#(m.pctB), "rank": 2, "movement": null, "rendered_percent": \#(Int(m.pctB * 100))}
                    ],
                    "outcome_count": 2
                  }
                }
                """#
            }.joined(separator: ",")
            let json = #"{"items":[\#(itemsJSON)],"has_more":false}"#
            let response = try decoder.decode(FeedResponse.self, from: Data(json.utf8))
            let vm = SportCategoryViewModel(categoryKey: spec.key)
            vm.setItemsForTesting(response.items)
            XCTAssertFalse(vm.drawsNoRows, "\(spec.key) must draw rows for its category feed items")
            XCTAssertEqual(vm.topMarkets.count, spec.markets.count, "\(spec.key) must place all futures items in topMarkets")

            let img = await renderCategoryView(
                key: spec.key,
                name: spec.title,
                vm: vm,
                dynamicType: .large
            )
            let ocr = try recognizeLines(in: img).joined(separator: " ")
            XCTAssertTrue(ocr.contains(spec.markets[0].name) || ocr.contains(spec.title),
                          "\(spec.key) render missing expected content in: \(ocr)")

            if let outDir, !outDir.isEmpty {
                let dir = URL(fileURLWithPath: outDir, isDirectory: true)
                try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                if let png = img.pngData() {
                    try png.write(to: dir.appendingPathComponent("cat-\(spec.key)-default-390.png"))
                }
                if spec.key == "entertainment" || spec.key == "economics" {
                    let ax5Img = await renderCategoryView(
                        key: spec.key,
                        name: spec.title,
                        vm: vm,
                        dynamicType: .accessibility5
                    )
                    if let axPng = ax5Img.pngData() {
                        try axPng.write(to: dir.appendingPathComponent("cat-\(spec.key)-ax5-390.png"))
                    }
                }
            }
        }
    }

    @MainActor
    private func renderCategoryView(
        key: String,
        name: String,
        vm: SportCategoryViewModel,
        dynamicType: DynamicTypeSize
    ) async -> UIImage {
        let root = NavigationStack {
            SportCategoryView(categoryKey: key, categoryName: name, preloadedViewModel: vm)
        }
        .environmentObject(PinManager())
        .environment(\.dynamicTypeSize, dynamicType)
        .environment(\.colorScheme, .light)

        let frame = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = hostForMeasurement(root, at: dynamicType)
        host.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()

        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(50))
        }
        let renderer = UIGraphicsImageRenderer(size: frame.size)
        let image = renderer.image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        window.isHidden = true
        return image
    }

    private func recognizeLines(in image: UIImage) throws -> [String] {
        guard let cg = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
}
