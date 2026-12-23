import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

/// #14653 — An error must never pose as empty data (and an empty answer must
/// never pose as an error):
/// 1. First-run Follow search: all three searches failing prints "Couldn't search
///    right now." + "Try again" instead of "Nothing found"; partial success shows
///    what answered; genuine empty answers still say "Nothing found".
/// 2. Sport category pagination: a failed `loadMore()` keeps `hasMore = true` and
///    shows a footer "Couldn't load more right now." + "Try again" row.
/// 3. First-run Sets step: successful empty reads clear `loadFailed` and stay
///    quiet instead of printing "Couldn't load sets right now.".
@MainActor
final class ErrorVsEmpty14653Tests: XCTestCase {

    // MARK: - Helpers

    private final class TraitContainer14653: UIViewController {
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
        renderFileName: String? = nil
    ) throws -> String {
        let uiSize: UIContentSizeCategory = dynamicTypeSize == .accessibility5
            ? .accessibilityExtraExtraExtraLarge
            : .large

        let root = view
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
        let container = TraitContainer14653(child: host, traits: traits)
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
           let dir = ProcessInfo.processInfo.environment["TEST_RUNNER_BL_14653_RENDER_DIR"]
            ?? ProcessInfo.processInfo.environment["BL_14653_RENDER_DIR"],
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

    private static func decoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    // MARK: - 1. First-run Follow search

    func testFollowSearchDistinguishesAllFailedFromPartialAndEmpty() async throws {
        let suite = "ErrorVsEmptyFollow14653.\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let emptySearch = try Self.decoder().decode(
            SearchResponse.self,
            from: Data(#"{"query":"zzzz","teams":[],"event_concepts":[],"results":[],"futures":[]}"#.utf8)
        )
        let celticsTeams = try Self.decoder().decode(
            [TeamSearchResult].self,
            from: Data(#"[{"id":100,"name":"Boston Celtics","location":"Boston","sport_key":"basketball_nba","logo_url":null,"abbreviation":"BOS","sports":[]}]"#.utf8)
        )

        // (a) All three fail -> "Couldn't search right now." + "Try again", never "Nothing found".
        let failedVM = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in throw URLError(.notConnectedToInternet) },
            searchTeamsByName: { _ in throw URLError(.timedOut) },
            searchGlobal: { _ in throw URLError(.cannotFindHost) },
            sentenceParser: nil
        )
        failedVM.searchQuery = "Celtics"
        await failedVM.performTypeahead(query: "Celtics")

        XCTAssertTrue(failedVM.searchFailed)
        XCTAssertFalse(failedVM.searchCompletedOnce)
        XCTAssertTrue(failedVM.suggestions.isEmpty)

        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1650)),
        ] {
            let ocr = try renderAndRecognize(
                FirstRunFollowStepView364A(vm: failedVM, subjectArtByCategory: [:])
                    .environment(\.followManager295A, followManager),
                dynamicTypeSize: size,
                height: h,
                renderFileName: "14653-follow-failed-\(tag)-390.png"
            )
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Couldn't search right now") || ocr.localizedCaseInsensitiveContains("Couldn’t search right now"), "Missing error headline [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing Try again button [\(tag)]: \(ocr)")
            XCTAssertFalse(ocr.localizedCaseInsensitiveContains("Nothing found"), "Must not print Nothing found when all searches failed [\(tag)]: \(ocr)")
        }

        // Pre-populated chosen teams must never push the search-failed state off the first screen at AX5.
        let seededDefaultsSuite = "ErrorVsEmpty14653.SeededChips.\(UUID().uuidString)"
        let seededDefaults = UserDefaults(suiteName: seededDefaultsSuite)!
        defer { seededDefaults.removePersistentDomain(forName: seededDefaultsSuite) }
        let seededFollows = FollowManager295A(
            defaults: seededDefaults,
            initialSubjects: [
                .team(slug: "boston-celtics", teamId: 100, name: "Boston Celtics", sportKey: "basketball_nba"),
                .team(slug: "new-york-knicks", teamId: 101, name: "New York Knicks", sportKey: "basketball_nba"),
                .team(slug: "boston-bruins", teamId: 102, name: "Boston Bruins", sportKey: "icehockey_nhl"),
                .team(slug: "boston-red-sox", teamId: 103, name: "Boston Red Sox", sportKey: "baseball_mlb"),
                .team(slug: "new-england-patriots", teamId: 104, name: "New England Patriots", sportKey: "americanfootball_nfl"),
                .team(slug: "golden-state-warriors", teamId: 105, name: "Golden State Warriors", sportKey: "basketball_nba"),
            ]
        )
        let seededOCR = try renderAndRecognize(
            FirstRunFollowStepView364A(vm: failedVM, subjectArtByCategory: [:])
                .environment(\.followManager295A, seededFollows),
            dynamicTypeSize: .accessibility5,
            height: 1650,
            renderFileName: "14653-follow-failed-seeded-ax5-390.png"
        )
        XCTAssertTrue(seededOCR.localizedCaseInsensitiveContains("Couldn't search right now") || seededOCR.localizedCaseInsensitiveContains("Couldn’t search right now"), "Missing error headline when teams already chosen [ax5]: \(seededOCR)")
        XCTAssertTrue(seededOCR.localizedCaseInsensitiveContains("Try again"), "Missing Try again button when teams already chosen [ax5]: \(seededOCR)")

        // (b) One succeeds + two fail -> shows what answered, not searchFailed.
        let partialVM = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in throw URLError(.notConnectedToInternet) },
            searchTeamsByName: { _ in celticsTeams },
            searchGlobal: { _ in throw URLError(.timedOut) },
            sentenceParser: nil
        )
        partialVM.searchQuery = "Celtics"
        await partialVM.performTypeahead(query: "Celtics")

        XCTAssertFalse(partialVM.searchFailed)
        XCTAssertTrue(partialVM.searchCompletedOnce)
        XCTAssertTrue(partialVM.suggestions.contains { $0.name == "Boston Celtics" })

        // (c) All succeed empty -> "Nothing found", not "Couldn't search right now."
        let emptyVM = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            debounceNs: 0,
            searchLocationTeams: { _ in [] },
            searchTeamsByName: { _ in [] },
            searchGlobal: { _ in emptySearch },
            sentenceParser: nil
        )
        emptyVM.searchQuery = "zzzzzz"
        await emptyVM.performTypeahead(query: "zzzzzz")

        XCTAssertFalse(emptyVM.searchFailed)
        XCTAssertTrue(emptyVM.searchCompletedOnce)
        let emptyOCR = try renderAndRecognize(
            FirstRunFollowStepView364A(vm: emptyVM, subjectArtByCategory: [:])
                .environment(\.followManager295A, followManager),
            dynamicTypeSize: .large
        )
        XCTAssertTrue(emptyOCR.localizedCaseInsensitiveContains("Nothing found"), "Expected Nothing found on empty success: \(emptyOCR)")
        XCTAssertFalse(emptyOCR.localizedCaseInsensitiveContains("Couldn't search") || emptyOCR.localizedCaseInsensitiveContains("Couldn’t search"), "Must not show failure on empty success: \(emptyOCR)")
    }

    // MARK: - 2. Sport category next-page pagination failure

    func testSportCategoryNextPageFailureKeepsHasMoreAndShowsRetryFooter() async throws {
        let isoSoon = ISO8601DateFormatter().string(from: Date().addingTimeInterval(3600))
        let page1JSON = """
        {
          "items": [
            {
              "type": "event",
              "score": 95,
              "data": {
                "id": 88101,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "away_team": "Boston Celtics",
                "home_team": "Miami Heat",
                "commence_time": "\(isoSoon)",
                "status": "scheduled",
                "current_odds": {
                  "away_probability": 0.61,
                  "home_probability": 0.39,
                  "away_rendered_percent": 61,
                  "home_rendered_percent": 39
                }
              }
            }
          ],
          "total": 2,
          "limit": 50,
          "offset": 0,
          "has_more": true
        }
        """
        let page2JSON = """
        {
          "items": [
            {
              "type": "event",
              "score": 90,
              "data": {
                "id": 88102,
                "sport": "basketball_nba",
                "sport_name": "NBA",
                "away_team": "Denver Nuggets",
                "home_team": "Phoenix Suns",
                "commence_time": "\(isoSoon)",
                "status": "scheduled",
                "current_odds": {
                  "away_probability": 0.55,
                  "home_probability": 0.45,
                  "away_rendered_percent": 55,
                  "home_rendered_percent": 45
                }
              }
            }
          ],
          "total": 2,
          "limit": 50,
          "offset": 1,
          "has_more": false
        }
        """
        let page1 = try Self.decoder().decode(FeedResponse.self, from: Data(page1JSON.utf8))
        let page2 = try Self.decoder().decode(FeedResponse.self, from: Data(page2JSON.utf8))

        final class Flag: @unchecked Sendable {
            private let lock = NSLock()
            private var value = true
            var shouldFail: Bool {
                get { lock.withLock { value } }
                set { lock.withLock { value = newValue } }
            }
        }
        let failFlag = Flag()

        let vm = SportCategoryViewModel(
            categoryKey: "basketball",
            feedFetch: { _, _, _, _, _ in
                if failFlag.shouldFail {
                    throw URLError(.notConnectedToInternet)
                }
                return page2
            },
            leagueMarketsFetch: { _ in
                throw URLError(.notConnectedToInternet)
            }
        )
        vm.setItemsForTesting(page1.items, hasMore: true)

        // Fail next-page load -> hasMore must stay true and loadMoreFailed becomes true.
        await vm.loadMore()
        XCTAssertTrue(vm.hasMore, "Failed next-page fetch must NOT clear hasMore")
        XCTAssertTrue(vm.loadMoreFailed, "Expected loadMoreFailed = true on pagination error")
        XCTAssertEqual(vm.items.count, 1)

        let pinManager = PinManager()
        for (size, tag, h) in [
            (DynamicTypeSize.large, "default", CGFloat(844)),
            (DynamicTypeSize.accessibility5, "largest", CGFloat(1500)),
        ] {
            let ocr = try renderAndRecognize(
                NavigationStack {
                    SportCategoryView(categoryKey: "basketball", categoryName: "Basketball", preloadedViewModel: vm)
                }
                .environmentObject(pinManager),
                dynamicTypeSize: size,
                height: h,
                renderFileName: "14653-sport-pagination-failed-\(tag)-390.png"
            )
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Couldn't load more") || ocr.localizedCaseInsensitiveContains("Couldn’t load more"), "Missing footer pagination error [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing footer Try again button [\(tag)]: \(ocr)")
        }

        // Retry succeeds -> appends page 2, clears loadMoreFailed, finishes cleanly with hasMore == false.
        failFlag.shouldFail = false
        await vm.loadMore()
        XCTAssertFalse(vm.loadMoreFailed)
        XCTAssertFalse(vm.hasMore)
        XCTAssertEqual(vm.items.count, 2)

        let settledOCR = try renderAndRecognize(
            NavigationStack {
                SportCategoryView(categoryKey: "basketball", categoryName: "Basketball", preloadedViewModel: vm)
            }
            .environmentObject(pinManager),
            dynamicTypeSize: .large
        )
        XCTAssertFalse(settledOCR.localizedCaseInsensitiveContains("Couldn't load more") || settledOCR.localizedCaseInsensitiveContains("Couldn’t load more"))
        XCTAssertFalse(settledOCR.localizedCaseInsensitiveContains("Try again"))
    }

    // MARK: - 3. First-run Sets step

    func testExploreSetsStepDistinguishesBothFailedFromEmptySuccess() async throws {
        let suite = "ErrorVsEmptySets14653.\(UUID())"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        // (a) Both loaders fail -> loadFailed = true, shows "Couldn't load sets right now." + "Try again".
        let failedCoord = FirstRunChecklistCoordinatorVM364A(
            defaults: defaults,
            discoverLoader: { throw URLError(.notConnectedToInternet) },
            sportsLoader: { throw URLError(.timedOut) }
        )
        await failedCoord.loadIfNeeded(force: true)
        XCTAssertTrue(failedCoord.loadFailed)
        XCTAssertFalse(failedCoord.isLoading)

        for (size, tag) in [
            (DynamicTypeSize.large, "default"),
            (DynamicTypeSize.accessibility5, "largest"),
        ] {
            let ocr = try renderAndRecognize(
                FirstRunExploreSetsStepView364A(
                    sets: failedCoord.content.discoverSets,
                    selectedSlugs: .constant([]),
                    isLoading: failedCoord.isLoading,
                    loadFailed: failedCoord.loadFailed
                ),
                dynamicTypeSize: size,
                renderFileName: "14653-sets-failed-\(tag)-390.png"
            )
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Couldn't load sets") || ocr.localizedCaseInsensitiveContains("Couldn’t load sets"), "Missing Sets failure line [\(tag)]: \(ocr)")
            XCTAssertTrue(ocr.localizedCaseInsensitiveContains("Try again"), "Missing Sets Try again button [\(tag)]: \(ocr)")
        }

        // (b) Both loaders succeed with empty arrays -> NOT a failure, no "Couldn't load sets right now."
        let emptyCoord = FirstRunChecklistCoordinatorVM364A(
            defaults: defaults,
            discoverLoader: { [] },
            sportsLoader: { [] }
        )
        await emptyCoord.loadIfNeeded(force: true)
        XCTAssertFalse(emptyCoord.loadFailed, "Successful empty answer must NEVER set loadFailed = true")
        XCTAssertFalse(emptyCoord.isLoading)

        let emptyOCR = try renderAndRecognize(
            FirstRunExploreSetsStepView364A(
                sets: emptyCoord.content.discoverSets,
                selectedSlugs: .constant([]),
                isLoading: emptyCoord.isLoading,
                loadFailed: emptyCoord.loadFailed
            ),
            dynamicTypeSize: .large
        )
        XCTAssertFalse(emptyOCR.localizedCaseInsensitiveContains("Couldn't load sets") || emptyOCR.localizedCaseInsensitiveContains("Couldn’t load sets"), "Empty Sets response falsely showed error: \(emptyOCR)")
        XCTAssertFalse(emptyOCR.localizedCaseInsensitiveContains("Try again"), "Empty Sets response falsely showed Try again: \(emptyOCR)")
    }
}
