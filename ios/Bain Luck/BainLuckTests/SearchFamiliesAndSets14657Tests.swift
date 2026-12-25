import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14657 — Search tab surfaces published non-sports/evergreen `collections`
/// (e.g. `theme_continuing`) above results and collapses each `futures_families`
/// group into a single navigable row that opens to its members.
@MainActor
final class SearchFamiliesAndSets14657Tests: XCTestCase {

    // MARK: - Helpers

    private final class EmptyDiscoveryService14657: ContainerDiscoveryLoading {
        func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
            let dec = JSONDecoder()
            dec.keyDecodingStrategy = .convertFromSnakeCase
            return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
        }
    }

    private final class TraitContainer14657: UIViewController {
        let child: UIViewController
        let customTraits: UITraitCollection

        init(child: UIViewController, traits: UITraitCollection) {
            self.child = child
            self.customTraits = traits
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
            setOverrideTraitCollection(customTraits, forChild: child)
        }
    }

    /// 8,000 pixels at the scale used here; a layer holds 8,192.
    private static let tallestPicture: CGFloat = 4_000

    /// How many points of the page lie below the picture: 0 when its last row is in it.
    private static func pointsBelowPicture(in root: UIView) -> CGFloat {
        var page: UIScrollView?
        var views: [UIView] = [root]
        while let view = views.popLast() {
            if let scroll = view as? UIScrollView, scroll.contentSize.height > page?.contentSize.height ?? 0 {
                page = scroll
            }
            views.append(contentsOf: view.subviews)
        }
        guard let page else { return 0 }
        let end = page.convert(CGPoint(x: 0, y: page.contentSize.height), to: root).y
        return max(0, end - root.bounds.height)
    }

    /// `wholePage` takes a taller picture when the page goes on below this one, so a row that is
    /// missing from the picture is missing from the page.
    private func renderAndRecognizeWithAccessibility<V: View>(
        _ view: V,
        dynamicTypeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 844,
        wrapInNavigationStack: Bool = false,
        wholePage: Bool = false,
        renderFileName: String? = nil
    ) throws -> (ocr: String, accessibilityText: String) {
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .accessibility5
            ? .accessibilityExtraExtraExtraLarge
            : .large

        let contentView: AnyView = wrapInNavigationStack
            ? AnyView(NavigationStack { view })
            : AnyView(view)

        let root = contentView
            .environmentObject(NavigationCoordinator())
            .environmentObject(PinManager(defaults: .standard, allowLegacyGuestPins: false))
            .environmentObject(AuthManager(restoreOnInit: false))
            .frame(width: width, height: height, alignment: .topLeading)
            .background(Color(UIColor.systemGroupedBackground))
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, dynamicTypeSize)

        let host = hostForMeasurement(root, at: dynamicTypeSize)
        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: .light),
            UITraitCollection(preferredContentSizeCategory: uiSize),
        ])
        let container = TraitContainer14657(child: host, traits: traits)
        let frame = CGRect(x: 0, y: 0, width: width, height: height)
        container.view.frame = frame

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: frame)
        window.frame = frame
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = container
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let until = Date().addingTimeInterval(0.35)
        repeat {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.015))
        } while Date() < until

        if wholePage, height < Self.tallestPicture {
            let below = Self.pointsBelowPicture(in: container.view)
            if below > 0 {
                window.isHidden = true
                window.rootViewController = nil
                return try renderAndRecognizeWithAccessibility(
                    view,
                    dynamicTypeSize: dynamicTypeSize,
                    width: width,
                    height: min(ceil(height + max(below, 100)), Self.tallestPicture),
                    wrapInNavigationStack: wrapInNavigationStack,
                    wholePage: true,
                    renderFileName: renderFileName
                )
            }
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let img = UIGraphicsImageRenderer(size: CGSize(width: width, height: height), format: fmt).image { ctx in
            if !container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true) {
                container.view.layer.render(in: ctx.cgContext)
            }
        }

        if let renderFileName,
           let dir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14657_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_14657_RENDER_DIR"],
           !dir.isEmpty {
            let dirURL = URL(fileURLWithPath: dir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            if let png = img.pngData() {
                try png.write(to: dirURL.appendingPathComponent(renderFileName))
            }
        }

        var labels: [String] = []
        var visited = Set<ObjectIdentifier>()
        var stack: [NSObject] = [container.view]
        while let current = stack.popLast() {
            let oid = ObjectIdentifier(current)
            guard visited.insert(oid).inserted else { continue }
            if let label = current.accessibilityLabel, !label.isEmpty {
                labels.append(label)
            }
            if let value = current.accessibilityValue, !value.isEmpty {
                labels.append(value)
            }
            if let elements = current.accessibilityElements as? [NSObject], !elements.isEmpty {
                stack.append(contentsOf: elements)
            }
            let count = current.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<count {
                    if let child = current.accessibilityElement(at: i) as? NSObject {
                        stack.append(child)
                    }
                }
            }
            if let subviewHost = current as? UIView {
                stack.append(contentsOf: subviewHost.subviews)
            }
        }
        let accessibilityText = labels.joined(separator: " ")

        guard let cg = img.cgImage else { return ("", accessibilityText) }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        let ocr = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
        return (ocr, accessibilityText)
    }

    private func renderAndRecognize<V: View>(
        _ view: V,
        dynamicTypeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 844,
        wrapInNavigationStack: Bool = false,
        wholePage: Bool = false,
        renderFileName: String? = nil
    ) throws -> String {
        try renderAndRecognizeWithAccessibility(
            view,
            dynamicTypeSize: dynamicTypeSize,
            width: width,
            height: height,
            wrapInNavigationStack: wrapInNavigationStack,
            wholePage: wholePage,
            renderFileName: renderFileName
        ).ocr
    }

    private func sampleSearchResponse() throws -> SearchResponse {
        let json = """
        {
          "query": "next team",
          "results": [],
          "futures": [
            {
              "id": 6101,
              "name": "Tyreek Hill Next Team?",
              "sport_name": "NFL",
              "status": "open",
              "top_outcomes": [{ "id": 61011, "name": "Kansas City", "probability": 0.41, "rank": 1 }],
              "outcome_count": 8
            }
          ],
          "futures_families": [
            {
              "family_key": "entity:next_team",
              "label": "Next Team",
              "headline": {
                "id": 6101,
                "name": "Tyreek Hill Next Team?",
                "sport_name": "NFL",
                "status": "open",
                "top_outcomes": [{ "id": 61011, "name": "Kansas City", "probability": 0.41, "rank": 1 }],
                "outcome_count": 8
              },
              "members": [
                {
                  "id": 6102,
                  "name": "Davante Adams Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61021, "name": "Buffalo", "probability": 0.34, "rank": 1 }],
                  "outcome_count": 6
                },
                {
                  "id": 6103,
                  "name": "Aaron Rodgers Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61031, "name": "Pittsburgh", "probability": 0.48, "rank": 1 }],
                  "outcome_count": 6
                },
                {
                  "id": 6104,
                  "name": "Stefon Diggs Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61041, "name": "New England", "probability": 0.39, "rank": 1 }],
                  "outcome_count": 5
                },
                {
                  "id": 6105,
                  "name": "Tee Higgins Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61051, "name": "Cincinnati", "probability": 0.52, "rank": 1 }],
                  "outcome_count": 5
                },
                {
                  "id": 6106,
                  "name": "Cooper Kupp Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61061, "name": "Seattle", "probability": 0.44, "rank": 1 }],
                  "outcome_count": 5
                },
                {
                  "id": 6107,
                  "name": "Deebo Samuel Next Team?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 61071, "name": "Washington", "probability": 0.46, "rank": 1 }],
                  "outcome_count": 5
                }
              ],
              "more_count": 0,
              "member_count": 7
            }
          ],
          "collections": [
            {
              "type": "collection",
              "id": 501,
              "name": "Celebrity Couple Engagements",
              "text": "Celebrity Couple Engagements",
              "slug": "celebrity-couple-engagements",
              "state": "published",
              "revision": 3,
              "edition": {
                "kind": "theme_continuing",
                "subject": "engagements"
              },
              "status": "open",
              "window_end": null,
              "game_count": 0,
              "question_count": 10,
              "matched_event_ids": [],
              "destination": {
                "kind": "container",
                "slug": "celebrity-couple-engagements",
                "web": "/collections/celebrity-couple-engagements",
                "api": "/api/containers/celebrity-couple-engagements"
              }
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(SearchResponse.self, from: Data(json.utf8))
    }

    private func sampleThreeMemberResponse() throws -> SearchResponse {
        let json = """
        {
          "query": "nfl awards",
          "results": [],
          "futures": [],
          "futures_families": [
            {
              "family_key": "nfl:awards",
              "label": "NFL Awards",
              "headline": {
                "id": 6201,
                "name": "NFL MVP Winner?",
                "sport_name": "NFL",
                "status": "open",
                "top_outcomes": [{ "id": 62011, "name": "Josh Allen", "probability": 0.62, "rank": 1 }],
                "outcome_count": 10
              },
              "members": [
                {
                  "id": 6202,
                  "name": "Defensive Player of the Year?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 62021, "name": "Pat Surtain II", "probability": 0.44, "rank": 1 }],
                  "outcome_count": 8
                },
                {
                  "id": 6203,
                  "name": "Offensive Rookie of the Year?",
                  "sport_name": "NFL",
                  "status": "open",
                  "top_outcomes": [{ "id": 62031, "name": "Jayden Daniels", "probability": 0.71, "rank": 1 }],
                  "outcome_count": 6
                }
              ],
              "more_count": 0,
              "member_count": 3
            }
          ],
          "collections": []
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(SearchResponse.self, from: Data(json.utf8))
    }

    // MARK: - Tests

    // Producer owns publication via `state == "published"`, so a nil collection `status` is also admitted for non-league sets unless explicitly closed/ended/settled.
    func testNonSportsPublishedSetAdmittedWhileFinishedAndBadSportsRefused() throws {
        let now = ISO8601DateFormatter().date(from: "2026-12-04T12:00:00Z")!
        let json = """
        {
          "query": "engaged",
          "results": [],
          "futures": [],
          "collections": [
            {
              "type": "collection",
              "id": 501,
              "name": "Celebrity Couple Engagements",
              "text": "Celebrity Couple Engagements",
              "slug": "celebrity-couple-engagements",
              "state": "published",
              "revision": 2,
              "edition": { "kind": "theme_continuing", "subject": "engagements" },
              "status": "open",
              "game_count": 0,
              "question_count": 10,
              "matched_event_ids": [],
              "destination": { "kind": "container", "slug": "celebrity-couple-engagements", "api": "/api/containers/celebrity-couple-engagements" }
            },
            {
              "type": "collection",
              "id": 502,
              "name": "Ended Set",
              "text": "Ended Set",
              "slug": "ended-set",
              "state": "published",
              "revision": 1,
              "edition": { "kind": "theme_continuing", "subject": "ended" },
              "status": "closed",
              "game_count": 0,
              "question_count": 4,
              "matched_event_ids": [],
              "destination": { "kind": "container", "slug": "ended-set", "api": "/api/containers/ended-set" }
            },
            {
              "type": "collection",
              "id": 503,
              "name": "Broken NFL Missing League",
              "text": "Broken NFL Missing League",
              "slug": "nfl-2026-week-5",
              "state": "published",
              "revision": 1,
              "edition": { "kind": "nfl_week", "season": 2026, "stage": "Regular Season", "week": 5 },
              "status": "scheduled",
              "game_count": 4,
              "question_count": 0,
              "matched_event_ids": [],
              "destination": { "kind": "container", "slug": "nfl-2026-week-5", "api": "/api/containers/nfl-2026-week-5" }
            }
          ]
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let response = try dec.decode(SearchResponse.self, from: Data(json.utf8))
        let entries = SearchCollectionRows.entries(in: response, asOf: now)
        XCTAssertEqual(entries.map(\.id), ["celebrity-couple-engagements"])
        XCTAssertEqual(entries.first?.subtitle, "10 markets")
        XCTAssertNil(SearchCollectionRows.editionLabel(for: entries[0]))
    }

    func testSearchRendersFamilyCardsAndDetailWithStandardMarketRows() async throws {
        let response = try sampleSearchResponse()
        let vm = SearchViewModel(searchFetch: { _, _ in response })
        vm.query = "next team"
        await vm.search()

        let place = MacReadingPlace<SearchViewModel>()
        _ = place.models(orMake: { vm })

        var capturedSearchView: SearchView?
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(2900)),
        ] {
            let view = SearchView(
                macPlace: place,
                discoveryService: EmptyDiscoveryService14657(),
                previewSets: [],
                publicSetsService: nil,
                preloadedTrendingSearches: [],
                trendingFetch: { TrendingSearchesResponse(trending: []) }
            )
            capturedSearchView = view
            let ocr = try renderAndRecognize(
                view,
                dynamicTypeSize: size,
                height: h,
                wholePage: true,
                renderFileName: "14657-search-card-4plus-\(tag)-390.png"
            )
            let normalizedOCR = ocr.replacingOccurrences(of: "- ", with: "")
            XCTAssertTrue(ocr.contains("Collections"), "Missing Collections header [\(tag)]: \(ocr)")
            XCTAssertTrue(normalizedOCR.contains("Celebrity Couple Engagements"), "Missing published set card [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Next Team"), "Missing family header [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("7 markets"), "Missing family count [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Kansas") && ocr.contains("City") && ocr.contains("41%"), "Missing row 1 leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Buffalo") && ocr.contains("34%"), "Missing row 2 leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(normalizedOCR.contains("Pitts") && normalizedOCR.contains("burgh") && ocr.contains("48%"), "Missing row 3 leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("New") && ocr.contains("England") && ocr.contains("39%"), "Missing row 4 leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("See all 7"), "Missing See all 7 footer [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.contains("Tee Higgins"), "Members 5+ must stay behind See all [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.contains("Cooper Kupp"), "Members 5+ must stay behind See all [\(tag)]: \(ocr)")
        }

        // 3-member family renders all 3 standard rows with NO "See all" footer.
        let threeResponse = try sampleThreeMemberResponse()
        let threeVM = SearchViewModel(searchFetch: { _, _ in threeResponse })
        threeVM.query = "nfl awards"
        await threeVM.search()

        let threePlace = MacReadingPlace<SearchViewModel>()
        _ = threePlace.models(orMake: { threeVM })

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1300)),
        ] {
            let view = SearchView(
                macPlace: threePlace,
                discoveryService: EmptyDiscoveryService14657(),
                previewSets: [],
                publicSetsService: nil,
                preloadedTrendingSearches: [],
                trendingFetch: { TrendingSearchesResponse(trending: []) }
            )
            let (ocr, a11y) = try renderAndRecognizeWithAccessibility(
                view,
                dynamicTypeSize: size,
                height: h,
                renderFileName: "14657-search-card-3members-\(tag)-390.png"
            )
            XCTAssertFalse(ocr.contains("…"), "Unexpected truncation in 3-member family OCR [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("NFL Awards"), "Missing 3-member family header [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("3 markets"), "Missing 3-member count [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Josh") && ocr.contains("Allen") && ocr.contains("62%"), "Missing MVP leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Pat") && ocr.contains("Surtain") && ocr.contains("44%"), "Missing DPOY leader/pct [\(tag)]: \(ocr)")
            XCTAssertTrue(
                (ocr.contains("Jayden") && ocr.contains("71%"))
                    && ((a11y.contains("Jayden") && a11y.contains("Daniels")) || ocr.contains("Daniels")),
                "Missing OROY leader/pct [\(tag)]: ocr=\(ocr) a11y=\(a11y)"
            )
            XCTAssertFalse(ocr.contains("See all"), "3-member family must have no See all footer [\(tag)]: \(ocr)")
        }

        // Detail list uses Search's standard market row (leader + bold percent).
        let family = try XCTUnwrap(response.futuresFamilies?.first)
        let searchViewForDetail = try XCTUnwrap(capturedSearchView)
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(2800)),
        ] {
            let detailView = searchViewForDetail.searchFamilyDetailView14657(for: family)
            let detailOCR = try renderAndRecognize(
                detailView,
                dynamicTypeSize: size,
                height: h,
                wrapInNavigationStack: true,
                renderFileName: "14657-family-detail-\(tag)-390.png"
            )
            XCTAssertTrue(detailOCR.contains("Tyreek Hill") && detailOCR.contains("41%"), "Missing headline row/pct in detail [\(tag)]: \(detailOCR)")
            XCTAssertTrue(detailOCR.contains("Stefon Diggs") && detailOCR.contains("39%"), "Missing member row/pct in detail [\(tag)]: \(detailOCR)")
            XCTAssertTrue(detailOCR.contains("Deebo Samuel") && detailOCR.contains("46%"), "Missing last member row/pct in detail [\(tag)]: \(detailOCR)")
        }
    }

    func testTruncatedMemberCountDoesNotInflateHeaderOrAddDeadEndSeeAll() async throws {
        // 3 carried members even when `member_count` reports 12: header says "3 markets" and no "See all" renders.
        let truncatedThreeJSON = """
        {
          "query": "awards",
          "results": [],
          "futures": [],
          "futures_families": [
            {
              "family_key": "nba:awards",
              "label": "NBA Awards",
              "headline": {
                "id": 7101,
                "name": "NBA MVP Winner?",
                "status": "open",
                "top_outcomes": [{ "id": 71011, "name": "Shai Gilgeous-Alexander", "probability": 0.55, "rank": 1 }],
                "outcome_count": 8
              },
              "members": [
                {
                  "id": 7102,
                  "name": "NBA Defensive Player?",
                  "status": "open",
                  "top_outcomes": [{ "id": 71021, "name": "Victor Wembanyama", "probability": 0.64, "rank": 1 }],
                  "outcome_count": 6
                },
                {
                  "id": 7103,
                  "name": "NBA Sixth Man?",
                  "status": "open",
                  "top_outcomes": [{ "id": 71031, "name": "Payton Pritchard", "probability": 0.48, "rank": 1 }],
                  "outcome_count": 6
                }
              ],
              "more_count": 3,
              "member_count": 12
            }
          ],
          "collections": []
        }
        """
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        let truncatedThree = try dec.decode(SearchResponse.self, from: Data(truncatedThreeJSON.utf8))
        let vm3 = SearchViewModel(searchFetch: { _, _ in truncatedThree })
        vm3.query = "awards"
        await vm3.search()
        let place3 = MacReadingPlace<SearchViewModel>()
        _ = place3.models(orMake: { vm3 })
        let view3 = SearchView(
            macPlace: place3,
            discoveryService: EmptyDiscoveryService14657(),
            previewSets: [],
            publicSetsService: nil,
            preloadedTrendingSearches: [],
            trendingFetch: { TrendingSearchesResponse(trending: []) }
        )
        let ocr3 = try renderAndRecognize(view3, dynamicTypeSize: .large, height: 844)
        XCTAssertTrue(ocr3.contains("3 markets"), "Header must match carried members, not inflated member_count: \(ocr3)")
        XCTAssertFalse(ocr3.contains("12 markets"), "Inflated member_count must not appear: \(ocr3)")
        XCTAssertFalse(ocr3.contains("See all"), "No dead-end See all when all carried members fit inline: \(ocr3)")

        // 5 carried members with `member_count: 12`: footer agrees with detail header ("See all 5" / "5 markets").
        let truncatedFiveJSON = """
        {
          "query": "awards",
          "results": [],
          "futures": [],
          "futures_families": [
            {
              "family_key": "nba:awards5",
              "label": "NBA Futures",
              "headline": {
                "id": 7201,
                "name": "NBA MVP Winner?",
                "status": "open",
                "top_outcomes": [{ "id": 72011, "name": "Nikola Jokic", "probability": 0.51, "rank": 1 }],
                "outcome_count": 8
              },
              "members": [
                { "id": 7202, "name": "DPOY?", "status": "open", "top_outcomes": [{ "id": 72021, "name": "Wembanyama", "probability": 0.64, "rank": 1 }] },
                { "id": 7203, "name": "Rookie?", "status": "open", "top_outcomes": [{ "id": 72031, "name": "Jared McCain", "probability": 0.42, "rank": 1 }] },
                { "id": 7204, "name": "Sixth Man?", "status": "open", "top_outcomes": [{ "id": 72041, "name": "Pritchard", "probability": 0.48, "rank": 1 }] },
                { "id": 7205, "name": "Most Improved?", "status": "open", "top_outcomes": [{ "id": 72051, "name": "Cade Cunningham", "probability": 0.35, "rank": 1 }] }
              ],
              "more_count": 2,
              "member_count": 12
            }
          ],
          "collections": []
        }
        """
        let truncatedFive = try dec.decode(SearchResponse.self, from: Data(truncatedFiveJSON.utf8))
        let vm5 = SearchViewModel(searchFetch: { _, _ in truncatedFive })
        vm5.query = "awards"
        await vm5.search()
        let place5 = MacReadingPlace<SearchViewModel>()
        _ = place5.models(orMake: { vm5 })
        let view5 = SearchView(
            macPlace: place5,
            discoveryService: EmptyDiscoveryService14657(),
            previewSets: [],
            publicSetsService: nil,
            preloadedTrendingSearches: [],
            trendingFetch: { TrendingSearchesResponse(trending: []) }
        )
        let ocr5 = try renderAndRecognize(view5, dynamicTypeSize: .large, height: 844)
        XCTAssertTrue(ocr5.contains("5 markets"), "Header must show 5 markets matching detail list: \(ocr5)")
        XCTAssertTrue(ocr5.contains("See all 5"), "Footer must say See all 5 matching reachable detail rows: \(ocr5)")
        XCTAssertFalse(ocr5.contains("See all 12"), "Footer must never promise unreachable markets: \(ocr5)")
    }
}
