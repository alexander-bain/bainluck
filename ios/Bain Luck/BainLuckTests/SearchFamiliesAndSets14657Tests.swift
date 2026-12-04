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

    private func renderAndRecognize<V: View>(
        _ view: V,
        dynamicTypeSize: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat = 844,
        wrapInNavigationStack: Bool = false,
        renderFileName: String? = nil
    ) throws -> String {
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

        guard let cg = img.cgImage else { return "" }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .joined(separator: " ")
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

    // MARK: - Tests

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

    func testSearchCollapsesFamilyIntoSingleRowAndOpensMembersDetail() async throws {
        let response = try sampleSearchResponse()
        let vm = SearchViewModel(searchFetch: { _, _ in response })
        vm.query = "next team"
        await vm.search()

        let place = MacReadingPlace<SearchViewModel>()
        _ = place.models(orMake: { vm })

        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(920)),
        ] {
            let view = SearchView(
                macPlace: place,
                discoveryService: EmptyDiscoveryService14657(),
                previewSets: [],
                publicSetsService: nil,
                preloadedTrendingSearches: [],
                trendingFetch: { TrendingSearchesResponse(trending: []) }
            )
            let ocr = try renderAndRecognize(
                view,
                dynamicTypeSize: size,
                height: h,
                renderFileName: "14657-search-collapsed-\(tag)-390.png"
            )
            let normalizedOCR = ocr.replacingOccurrences(of: "- ", with: "")
            XCTAssertTrue(ocr.contains("Collections"), "Missing Collections header [\(tag)]: \(ocr)")
            XCTAssertTrue(normalizedOCR.contains("Celebrity Couple Engagements"), "Missing published set card [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("Next Team"), "Missing collapsed family label [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.contains("7 markets"), "Missing family count [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.contains("Stefon Diggs"), "Family member rows must be collapsed on Search [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.contains("Cooper Kupp"), "Family member rows must be collapsed on Search [\(tag)]: \(ocr)")
        }

        let family = try XCTUnwrap(response.futuresFamilies?.first)
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1900)),
        ] {
            let detailView = SearchFuturesFamilyDetailView14657(family: family) { market, isHeadline in
                VStack(alignment: .leading, spacing: 2) {
                    Text(market.name)
                        .font(.subheadline)
                        .fontWeight(isHeadline ? .semibold : .regular)
                    if let top = market.topOutcomes?.first, let prob = top.probability {
                        Text("\(top.name) \(Int((prob * 100).rounded()))%")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            let detailOCR = try renderAndRecognize(
                detailView,
                dynamicTypeSize: size,
                height: h,
                wrapInNavigationStack: true,
                renderFileName: "14657-family-detail-\(tag)-390.png"
            )
            XCTAssertTrue(detailOCR.contains("Tyreek Hill"), "Missing headline member in detail [\(tag)]: \(detailOCR)")
            XCTAssertTrue(detailOCR.contains("Stefon Diggs"), "Missing member row in detail [\(tag)]: \(detailOCR)")
            XCTAssertTrue(detailOCR.contains("Deebo Samuel"), "Missing last member row in detail [\(tag)]: \(detailOCR)")
        }
    }
}
