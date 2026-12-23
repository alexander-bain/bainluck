import Foundation
import SwiftUI
import XCTest
@testable import Bain_Luck

#if os(iOS)
import UIKit
#endif

/// `#15578` / `#12297` — Four chance-based Search shortcuts (`close races`, `around N%`,
/// `big leads`, `long shots`), fresh re-run behavior, Siri intents, and isolated public
/// Spotlight quick-action indexing.
@MainActor
final class SearchNumberShortcuts15578Tests: XCTestCase {
    #if canImport(UIKit)
    override class func setUp() {
        super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    #if os(iOS)
    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }
    #endif

    func testRecognizerMatchesFourPhrasesAndRejectsYearsCurrencyAndMissingPercent() {
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("  Close   Races "),
            .init(kind: .closeRaces, targetPct: nil, category: nil)
        )
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("close races in politics?"),
            .init(kind: .closeRaces, targetPct: nil, category: "politics")
        )
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("near 50%"),
            .init(kind: .aroundChance, targetPct: 50, category: nil)
        )
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("Around 40% in economics"),
            .init(kind: .aroundChance, targetPct: 40, category: "economics")
        )
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("big leads"),
            .init(kind: .bigLeads, targetPct: nil, category: nil)
        )
        XCTAssertEqual(
            NumberSearchShortcuts15578.parseIntentQuery("long shots in sports"),
            .init(kind: .longShots, targetPct: nil, category: "sports")
        )

        // Strict negatives: bare years, currency, missing '%', trailing 'in'.
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("around 2026"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("around 2026%"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("around $40"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("around 40"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("near 50"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("close races in"))
        XCTAssertNil(NumberSearchShortcuts15578.parseIntentQuery("Lakers"))
    }

    func testSearchInBainLuckRoutesNumberSearchesAndPreservesMyStuff() {
        XCTAssertEqual(
            SearchInBainLuckTerm10873.destination(for: "  AROUND   40%  in Politics "),
            URL(string: "bainluck://search?q=around%2040%25%20in%20politics")
        )
        XCTAssertEqual(
            SearchInBainLuckTerm10873.destination(for: "my stuff"),
            IntentLinks10873.myStuff
        )
        XCTAssertEqual(
            SearchInBainLuckTerm10873.destination(for: "  "),
            nil
        )
    }

    func testDecodesNumberSearchResponseAndCardReasons() throws {
        let json = """
        {
          "query": "close races",
          "teams": [],
          "event_concepts": [],
          "results": [],
          "futures": [
            {
              "id": 910001,
              "name": "Metro Council District 4 Winner",
              "sport": "politics",
              "category": "politics",
              "status": "open",
              "source": "kalshi",
              "top_outcomes": [
                { "id": 1, "name": "Taylor", "probability": 0.48 },
                { "id": 2, "name": "Morgan", "probability": 0.46 }
              ],
              "outcome_count": 3,
              "number_search": {
                "kind": "close_races",
                "gap_pct": 2.0,
                "chance_pct": null,
                "pool_limit": 400
              }
            }
          ],
          "futures_families": [],
          "number_search": {
            "kind": "close_races",
            "target_pct": null,
            "category": null,
            "pool_limit": 400
          }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let decoded = try decoder.decode(SearchResponse.self, from: Data(json.utf8))
        let meta = try XCTUnwrap(decoded.numberSearch)
        XCTAssertEqual(meta.kind, "close_races")
        XCTAssertEqual(
            NumberSearchShortcuts15578.resultsExplanation(for: meta),
            "Top two outcomes within 5 points, smallest gap first."
        )
        let cardNS = try XCTUnwrap(decoded.futures.first?.numberSearch)
        XCTAssertEqual(NumberSearchShortcuts15578.cardReasonLabel(for: cardNS), "2 pt gap")
    }

    func testSiriNumberSearchSpeaksServedMatchesEmptyAndDegradedAndPostsHandoff() async throws {
        let sampleResponse = try makeNumberSearchResponse(
            query: "long shots",
            kind: "long_shots",
            chancePct: 8.5,
            gapPct: nil,
            marketName: "Harbor Comets win Cup"
        )
        _ = IntentRouteHandoff10873.shared.consume()

        let populatedSpoken = await NumberSearchSiriRunner15578.execute(query: "  LONG SHOTS ") { q in
            XCTAssertEqual(q, "long shots")
            return sampleResponse
        }
        XCTAssertTrue(populatedSpoken.contains("Harbor Comets win Cup, 8.5% chance"), populatedSpoken)
        XCTAssertEqual(
            IntentRouteHandoff10873.shared.consume(),
            URL(string: "bainluck://search?q=long%20shots")
        )

        let emptyResponse = try makeEmptyNumberSearchResponse(query: "around 40%", degraded: nil)
        let emptySpoken = await NumberSearchSiriRunner15578.execute(query: "around 40%") { _ in
            emptyResponse
        }
        XCTAssertEqual(emptySpoken, "No matches found for around 40%.")
        XCTAssertEqual(
            IntentRouteHandoff10873.shared.consume(),
            URL(string: "bainluck://search?q=around%2040%25")
        )

        let degradedResponse = try makeEmptyNumberSearchResponse(query: "big leads", degraded: ["futures"])
        let degradedSpoken = await NumberSearchSiriRunner15578.execute(query: "big leads") { _ in
            degradedResponse
        }
        XCTAssertTrue(degradedSpoken.contains("Couldn't finish searching big leads"), degradedSpoken)
        _ = IntentRouteHandoff10873.shared.consume()
        for desc in [
            String(localized: ShowNumberSearchIntent15578.description.descriptionText),
            String(localized: SearchAroundChanceIntent15578.description.descriptionText),
        ] {
            XCTAssertFalse(desc.localizedCaseInsensitiveContains("question"), "Intent description used 'question': \(desc)")
        }
    }

    func testSpotlightPublicShortcutsStayIsolatedFromAccountPurgesAndRouteCleanly() async throws {
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-13T12:00:00Z"))
        let publicItems = SpotlightIndexPlan10874.publicSearchItems(now: now)
        XCTAssertEqual(publicItems.count, 4)
        XCTAssertTrue(publicItems.contains(where: { $0.title == "Around 40%" }))
        for item in publicItems {
            XCTAssertFalse(item.title.localizedCaseInsensitiveContains("question"))
            XCTAssertFalse(item.detail.localizedCaseInsensitiveContains("question"))
            XCTAssertFalse(item.detail.localizedCaseInsensitiveContains("listing"), "Use 'markets', not 'listings': \(item.detail)")
            XCTAssertTrue(item.detail.localizedCaseInsensitiveContains("markets"), "Expected 'markets' in detail: \(item.detail)")
            if item.title == "Around 40%" {
                XCTAssertTrue(item.keywords.contains("around 40%"))
                XCTAssertFalse(item.keywords.contains(where: { $0.contains("50") }), "Around 40% keywords must not carry 50: \(item.keywords)")
            }
            XCTAssertEqual(item.domain, SpotlightIndexPlan10874.publicShortcutsDomain)
            XCTAssertFalse(
                item.domain.hasPrefix(SpotlightIndexPlan10874.rootDomain),
                "Public domain must live outside account rootDomain purge"
            )
            XCTAssertEqual(
                SpotlightActivation10874.url(
                    activityType: "com.apple.corespotlightitem",
                    actionType: "com.apple.corespotlightitem",
                    identifier: item.identifier
                ),
                URL(string: item.identifier)
            )
        }
        XCTAssertNil(
            SpotlightActivation10874.url(
                activityType: "com.apple.corespotlightitem",
                actionType: "com.apple.corespotlightitem",
                identifier: "https://example.com/untrusted"
            )
        )

        let suite = "SpotlightPublic15578.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defaults.removePersistentDomain(forName: suite)
        defer { defaults.removePersistentDomain(forName: suite) }

        let client = RecordingSpotlightClient15578()
        let index = SpotlightIndex10874(
            client: client,
            store: SpotlightStore10874(defaults: defaults),
            now: { now }
        )

        let publicShortcuts = PublicSpotlightShortcuts15578(client: client, now: { now })
        await publicShortcuts.sync()?.value
        await index.bind(userID: nil, delay: 0)?.value
        await index.bind(userID: "user-alpha", delay: 0)?.value
        await index.bind(userID: "user-beta", delay: 0)?.value

        XCTAssertFalse(
            client.deletedDomains.contains(SpotlightIndexPlan10874.publicShortcutsDomain),
            "Account purges must never delete the public Spotlight domain: \(client.deletedDomains)"
        )
        XCTAssertTrue(client.deletedDomains.allSatisfy { $0 == SpotlightIndexPlan10874.rootDomain })
        XCTAssertEqual(publicShortcuts.applied.count, 4)
    }

    func testAPIClientFetchSearchBypassesLocalCacheWhenRequiresNetworkIsTrue() async throws {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [SearchRefreshStubProtocol15578.self]
        let api = APIClient(session: URLSession(configuration: cfg))
        SearchRefreshStubProtocol15578.calls = 0

        _ = try await api.fetchSearch(query: "close races", requiresNetwork: true)
        _ = try await api.fetchSearch(query: "close races", requiresNetwork: true)
        XCTAssertEqual(SearchRefreshStubProtocol15578.calls, 2)
        XCTAssertEqual(SearchRefreshStubProtocol15578.lastCacheControl, "no-cache")
    }

    #if os(iOS)
    func testSearchShortcutsAndResultsRenderCleanlyAt390DefaultAndAX5() throws {
        let savedRecents = RecentSearches.load()
        RecentSearches.clear()
        defer {
            RecentSearches.clear()
            for q in savedRecents.reversed() { RecentSearches.save(q) }
        }

        let navCoordinator = NavigationCoordinator()
        let emptyView = SearchView(
            discoveryService: OfflineDiscovery15578(),
            previewSets: [],
            publicSetsService: OfflinePublicSets15578(),
            preloadedTrendingSearches: [
                TrendingQuery(query: "Harbor Comets", count: 12),
            ]
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            emptyView,
            fileName: "15578-search-shortcuts-390.png",
            dynamicType: .large,
            height: 920,
            expected: ["Search by chance", "Close races", "Around 40%", "Big leads", "Long shots", "Top two within 5 points"]
        )
        try renderAndCheck(
            emptyView,
            fileName: "15578-search-shortcuts-ax5-390.png",
            dynamicType: .accessibility5,
            height: 2650,
            expected: ["Search by chance", "Close races", "Around 40%", "Big leads", "Long shots"]
        )

        let sampleResponse = try makeNumberSearchResponse(
            query: "close races",
            kind: "close_races",
            chancePct: nil,
            gapPct: 2.0,
            marketName: "Cedar Valley Mayor Election"
        )
        let resultsView = SearchView(
            discoveryService: OfflineDiscovery15578(),
            previewSets: [],
            publicSetsService: OfflinePublicSets15578(),
            searchFetch: { _, _ in sampleResponse },
            preloadedResults: sampleResponse
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            resultsView,
            fileName: "15578-search-results-390.png",
            dynamicType: .large,
            height: 844,
            expected: [
                "Close races",
                "Top two outcomes within 5 points, smallest gap first.",
                "Cedar Valley Mayor Election",
                "2 pt gap",
            ]
        )

        let emptyNumberResponse = try makeEmptyNumberSearchResponse(query: "around 40%", degraded: nil)
        let emptyNumberView = SearchView(
            discoveryService: OfflineDiscovery15578(),
            previewSets: [],
            publicSetsService: OfflinePublicSets15578(),
            searchFetch: { _, _ in emptyNumberResponse },
            preloadedResults: emptyNumberResponse
        )
        .environmentObject(navCoordinator)
        .environment(\.colorScheme, .light)

        try renderAndCheck(
            emptyNumberView,
            fileName: "15578-search-empty-390.png",
            dynamicType: .large,
            height: 844,
            expected: [
                "Around 40%",
                "Outcomes within 3 points of 40% (37% to 43%), nearest first.",
                "Nothing fits right now. The numbers move, so try again later.",
                "Search by chance",
            ],
            forbidden: [
                "No Results",
                "We couldn't find any teams",
                "Try searching for",
            ]
        )
    }

    private func renderAndCheck<V: View>(
        _ view: V,
        fileName: String?,
        dynamicType: DynamicTypeSize,
        height: CGFloat,
        expected: [String],
        forbidden: [String] = []
    ) throws {
        let bounds = CGRect(x: 0, y: 0, width: 390, height: height)
        let wrapped = view
            .frame(width: 390, height: height, alignment: .top)
            .background(DS.surface)
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)

        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        host.view.frame = bounds
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { ctx in
            if !host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true) {
                host.view.layer.render(in: ctx.cgContext)
            }
        }

        if let fileName,
           let outRaw = ProcessInfo.processInfo.environment["TEST_RUNNER_EXPORT_15578_DIR"]
            ?? ProcessInfo.processInfo.environment["EXPORT_15578_DIR"],
           !outRaw.isEmpty,
           let png = image.pngData() {
            let dir = URL(fileURLWithPath: outRaw, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try png.write(to: dir.appendingPathComponent(fileName))
        }

        let ellipsis = try DailyGameAXTreeCall227.drawnEllipsisLines(
            in: image,
            ignoringLinePrefixes: ["Search teams, games, futures", "Q Search teams, games, futures"]
        )
        XCTAssertTrue(ellipsis.isEmpty, "Unexpected truncation ellipses in \(fileName ?? "view"): \(ellipsis)")

        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: host).joined(separator: " ")
        for word in expected {
            XCTAssertTrue(strings.localizedCaseInsensitiveContains(word), "Missing '\(word)' in: \(strings)")
        }
        for bad in forbidden {
            XCTAssertFalse(strings.localizedCaseInsensitiveContains(bad), "Forbidden '\(bad)' appeared in: \(strings)")
        }
        XCTAssertFalse(strings.contains("—"), "Long dash found in: \(strings)")
    }
    #endif

    // MARK: - Helpers

    private func makeNumberSearchResponse(
        query: String,
        kind: String,
        chancePct: Double?,
        gapPct: Double?,
        marketName: String
    ) throws -> SearchResponse {
        let chanceJSON = chancePct.map { String($0) } ?? "null"
        let gapJSON = gapPct.map { String($0) } ?? "null"
        let json = """
        {
          "query": "\(query)",
          "teams": [],
          "event_concepts": [],
          "results": [],
          "futures": [
            {
              "id": 910001,
              "name": "\(marketName)",
              "sport": "politics",
              "category": "politics",
              "status": "open",
              "source": "kalshi",
              "top_outcomes": [
                { "id": 1, "name": "Taylor", "probability": 0.48 },
                { "id": 2, "name": "Morgan", "probability": 0.46 }
              ],
              "outcome_count": 2,
              "number_search": {
                "kind": "\(kind)",
                "gap_pct": \(gapJSON),
                "chance_pct": \(chanceJSON),
                "pool_limit": 400
              }
            }
          ],
          "futures_families": [],
          "number_search": {
            "kind": "\(kind)",
            "target_pct": null,
            "category": null,
            "pool_limit": 400
          }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SearchResponse.self, from: Data(json.utf8))
    }

    private func makeEmptyNumberSearchResponse(query: String, degraded: [String]?) throws -> SearchResponse {
        let degradedJSON = degraded.map { "[\($0.map { "\"\($0)\"" }.joined(separator: ","))]" } ?? "null"
        let json = """
        {
          "query": "\(query)",
          "teams": [],
          "event_concepts": [],
          "results": [],
          "futures": [],
          "futures_families": [],
          "degraded": \(degradedJSON),
          "number_search": {
            "kind": "around_chance",
            "target_pct": 40,
            "category": null,
            "pool_limit": 400
          }
        }
        """
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(SearchResponse.self, from: Data(json.utf8))
    }
}

private final class RecordingSpotlightClient15578: SpotlightIndexClient10874 {
    var indexed: [SpotlightIndexItem10874] = []
    var deletedIdentifiers: [String] = []
    var deletedDomains: [String] = []

    func index(_ items: [SpotlightIndexItem10874]) async throws {
        indexed.append(contentsOf: items)
    }

    func delete(identifiers: [String]) async throws {
        deletedIdentifiers.append(contentsOf: identifiers)
    }

    func deleteDomain(_ domain: String) async throws {
        deletedDomains.append(domain)
    }
}

private struct OfflineDiscovery15578: ContainerDiscoveryLoading {
    func load(_ request: ContainerDiscoveryRequest) async throws -> ContainerDiscoveryResponse {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return try dec.decode(ContainerDiscoveryResponse.self, from: Data(#"{"collections":[]}"#.utf8))
    }
}

private struct OfflinePublicSets15578: BrowsePublicSetsLoading {
    func loadPublicSets() async throws -> [BrowsePublicSet402A] { [] }
}

private nonisolated final class SearchRefreshStubProtocol15578: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var calls = 0
    nonisolated(unsafe) static var lastCacheControl: String?

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.calls += 1
        Self.lastCacheControl = request.value(forHTTPHeaderField: "Cache-Control")
        let data = Data("""
        {"query":"close races","teams":[],"event_concepts":[],"results":[],"futures":[],"futures_families":[]}
        """.utf8)
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
