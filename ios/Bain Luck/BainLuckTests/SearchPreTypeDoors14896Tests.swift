import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

#if os(iOS)
/// #14896 — Owner-approved Design B ("Doors with an answer") for the Search tab before typing:
/// bordered search field, six colored category doors (2 columns default, 1 column at AX sizes),
/// visual special-collection doors, and warm-tinted live trending topics.
@MainActor
final class SearchPreTypeDoors14896Tests: XCTestCase {

    private final class EmptyDiscovery14896: ContainerDiscoveryLoading {
        func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
        }
    }

    private final class TraitContainer14896: UIViewController {
        let child: UIViewController
        let traits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.traits = traits
            super.init(nibName: nil, bundle: nil)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError("unused") }

        override func viewDidLoad() {
            super.viewDidLoad()
            addChild(child)
            child.view.frame = view.bounds
            child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(child.view)
            child.didMove(toParent: self)
            setOverrideTraitCollection(traits, forChild: child)
        }
    }

    private func inventedSets() -> [BrowsePublicSet402A] {
        [
            BrowsePublicSet402A(slug: "harbor-awards", title: "Harbor Film Awards", subtitle: "Film · 5 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "bay-city-mayor", title: "Bay City Mayor Race", subtitle: "Politics · 4 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "winter-storm", title: "Winter Storm Watch", subtitle: "Weather · 3 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "central-rates", title: "Central Rate Decision", subtitle: "Economics · 6 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "robot-taxis", title: "Robot Taxis", subtitle: "Tech · 4 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "cedar-hawks", title: "Cedar Hawks Season", subtitle: "Basketball · 5 markets", imageURL: nil),
            BrowsePublicSet402A(slug: "extra-set", title: "Overflow Set", subtitle: "Culture · 2 markets", imageURL: nil),
        ]
    }

    private func inventedTrending() -> [TrendingQuery] {
        [
            TrendingQuery(query: "Cedar Hawks", count: 24),
            TrendingQuery(query: "Bay City Mayor", count: 18),
            TrendingQuery(query: "Winter Snowfall", count: 15),
            TrendingQuery(query: "Rate Cut", count: 11),
        ]
    }

    private func inventedAnswers() -> [String: SearchDoorAnswer14896] {
        [
            "entertainment": SearchDoorAnswer14896(headline: "The Long Tide wins film of the year", probabilityPercent: 61),
            "politics": SearchDoorAnswer14896(headline: "Mara Bright wins Bay City race", probabilityPercent: 58),
            "sports": SearchDoorAnswer14896(headline: "Foxes beat Hawks tonight", probabilityPercent: 74, badgeText: "Live"),
            "weather": SearchDoorAnswer14896(headline: "Snow in Harbor City this weekend", probabilityPercent: 64),
            "economics": SearchDoorAnswer14896(headline: "Rates hold steady in January", probabilityPercent: 62),
            "tech-and-business": SearchDoorAnswer14896(headline: "Robot taxis open by June", probabilityPercent: 57),
        ]
    }

    func testSixCategoryDoorsMeetWCAGContrastAndMapDestinations() {
        let doors = SearchCategoryDoor14896.defaultDoors()
        XCTAssertEqual(
            doors.map(\.id),
            ["entertainment", "politics", "sports", "weather", "economics", "tech-and-business"]
        )
        for door in doors {
            let topRatio = SearchCategoryDoor14896.contrastRatio(door.inkRGB, door.topRGB)
            let bottomRatio = SearchCategoryDoor14896.contrastRatio(door.inkRGB, door.bottomRGB)
            XCTAssertGreaterThanOrEqual(topRatio, 4.5, "\(door.id) top gradient contrast \(topRatio) < 4.5")
            XCTAssertGreaterThanOrEqual(bottomRatio, 4.5, "\(door.id) bottom gradient contrast \(bottomRatio) < 4.5")
        }

        if case .route(.entertainment) = doors[0].destination {} else { XCTFail("entertainment route mismatch") }
        if case .route(.politics) = doors[1].destination {} else { XCTFail("politics route mismatch") }
        if case .tab(.feed) = doors[2].destination {} else { XCTFail("sports tab mismatch") }
        if case .route(.weather) = doors[3].destination {} else { XCTFail("weather route mismatch") }
        if case .route(.economics) = doors[4].destination {} else { XCTFail("economics route mismatch") }
        if case .route(.sportCategory(key: "tech", name: "Tech and business")) = doors[5].destination {} else {
            XCTFail("tech route mismatch")
        }
    }

    func testSearchFieldCarriesAdaptiveUnfocusedBorder() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
        let source = try String(contentsOf: root.appendingPathComponent("Bain Luck/Views/SearchView.swift"), encoding: .utf8)
        let fieldStart = try XCTUnwrap(source.range(of: "private var searchField: some View"))
        let fieldEnd = try XCTUnwrap(source.range(of: "// MARK: - Sport Filter Chips", range: fieldStart.upperBound..<source.endIndex))
        let section = String(source[fieldStart.lowerBound..<fieldEnd.lowerBound])

        XCTAssertFalse(
            section.contains("Color.clear"),
            "Unfocused search field must not hide its border with Color.clear (#14896)"
        )
        XCTAssertTrue(
            section.contains("DS.border"),
            "Unfocused light-mode search field must use DS.border outline (#14896)"
        )
        XCTAssertTrue(
            section.contains("Color.white.opacity(0.18)"),
            "Unfocused dark-mode search field must carry an adaptive outline (#14896)"
        )
    }

    func testPreTypeDoorsRenderAt390And320LightDarkAndAX5WithoutEllipsis() async throws {
        let savedRecents = RecentSearches.load()
        RecentSearches.clear()
        defer {
            RecentSearches.clear()
            for q in savedRecents.reversed() {
                RecentSearches.save(q)
            }
        }

        let renderDir = ProcessInfo.processInfo.environment["TEST_RUNNER_SEARCH_14896_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["SEARCH_14896_RENDER_DIR"]
        if let renderDir, !renderDir.isEmpty {
            try FileManager.default.createDirectory(atPath: renderDir, withIntermediateDirectories: true)
        }

        let configs: [(file: String?, width: CGFloat, scheme: ColorScheme, dt: DynamicTypeSize, uiCat: UIContentSizeCategory, height: CGFloat, answers: [String: SearchDoorAnswer14896])] = [
            ("after-390-light-default.png", 390, .light, .large, .large, 1120, [:]),
            ("after-390-dark-default.png", 390, .dark, .large, .large, 1120, [:]),
            ("after-390-light-answers-default.png", 390, .light, .large, .large, 1280, inventedAnswers()),
            ("after-390-light-ax5.png", 390, .light, .accessibility5, .accessibilityExtraExtraExtraLarge, 2600, [:]),
            (nil, 320, .light, .large, .large, 1200, [:]),
            (nil, 320, .light, .accessibility5, .accessibilityExtraExtraExtraLarge, 3400, [:]),
        ]

        for cfg in configs {
            let tag = "\(Int(cfg.width))-\(cfg.scheme == .dark ? "dark" : "light")-\(cfg.dt == .accessibility5 ? "ax5" : "default")-\(cfg.answers.isEmpty ? "noans" : "ans")"
            let view = NavigationStack {
                SearchView(
                    discoveryService: EmptyDiscovery14896(),
                    previewSets: inventedSets(),
                    preloadedDoorAnswers: cfg.answers,
                    preloadedTrendingSearches: inventedTrending()
                )
            }
            let img = await renderSearch(
                view: view,
                width: cfg.width,
                height: cfg.height,
                scheme: cfg.scheme,
                dynamicType: cfg.dt,
                uiCategory: cfg.uiCat
            )
            if let file = cfg.file, let renderDir, !renderDir.isEmpty, let png = img.pngData() {
                try png.write(to: URL(fileURLWithPath: renderDir).appendingPathComponent(file))
            }

            let lines = try ocrLines(img)
            let flat = lines.joined(separator: " ")

            let ellipses = lines.filter {
                ($0.contains("\u{2026}") || $0.contains("..."))
                    && !$0.localizedCaseInsensitiveContains("Search teams")
            }
            XCTAssertTrue(ellipses.isEmpty, "[\(tag)] Unexpected ellipsis truncation: \(ellipses)")

            for token in ["Entertainment", "Politics", "Sports", "Weather", "Economics", "Tech and business"] {
                XCTAssertTrue(
                    flat.localizedCaseInsensitiveContains(token),
                    "[\(tag)] Missing category door '\(token)' in OCR: \(flat)"
                )
            }

            if cfg.dt != .accessibility5 {
                for token in ["Harbor Film Awards", "Bay City Mayor Race", "All sets", "TRENDING", "Cedar Hawks"] {
                    XCTAssertTrue(
                        flat.localizedCaseInsensitiveContains(token),
                        "[\(tag)] Missing discovery token '\(token)' in OCR: \(flat)"
                    )
                }
                if !cfg.answers.isEmpty {
                    for token in ["The Long Tide", "61%", "58%", "Live", "74%", "64%", "62%", "57%"] {
                        XCTAssertTrue(
                            flat.localizedCaseInsensitiveContains(token),
                            "[\(tag)] Missing door answer '\(token)' in OCR: \(flat)"
                        )
                    }
                }
            }
        }
    }

    private func renderSearch<V: View>(
        view: V,
        width: CGFloat,
        height: CGFloat,
        scheme: ColorScheme,
        dynamicType: DynamicTypeSize,
        uiCategory: UIContentSizeCategory
    ) async -> UIImage {
        let wrapped = view
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))
            .frame(width: width, height: height, alignment: .topLeading)
            .background(scheme == .dark ? Color.black : Color(UIColor.systemGroupedBackground))
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, scheme)
            .environment(\.dynamicTypeSize, dynamicType)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: scheme == .dark ? .dark : .light),
            UITraitCollection(preferredContentSizeCategory: uiCategory),
        ])
        let container = TraitContainer14896(child: host, traits: traits)
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = bounds

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = scheme == .dark ? .dark : .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(40))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !container.view.drawHierarchy(in: bounds, afterScreenUpdates: true) {
                container.view.layer.render(in: ctx.cgContext)
            }
        }
    }

    private func ocrLines(_ image: UIImage) throws -> [String] {
        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
}
#endif
