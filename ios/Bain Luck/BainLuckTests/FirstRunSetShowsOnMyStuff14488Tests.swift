import SwiftUI
#if canImport(UIKit)
import UIKit
import Vision
#endif
import XCTest
@testable import Bain_Luck

@MainActor
final class FirstRunSetShowsOnMyStuff14488Tests: XCTestCase {

    private func makeDecoder() -> JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }

    private func makePoliticsAndOscarsSetsFeed() throws -> [FeedItem] {
        let json = """
        {
          "items": [
            {
              "type": "bundle",
              "score": 92,
              "data": {
                "id": "b-politics",
                "title": "US Presidential Election 2028",
                "kind": "roundup",
                "image_url": "https://example.com/politics.jpg",
                "collection_ref": {"slug": "machinery-us-politics-2028", "name": "US Presidential Election 2028"},
                "roundup": {
                  "kicker": "POLITICS · 2028",
                  "tag": "POLITICS",
                  "footer": "Open set",
                  "rows": [
                    {"market_id": 108326, "label": "JD Vance", "probability": 0.34, "rendered_percent": 34}
                  ],
                  "machinery_card": {
                    "slug": "machinery-us-politics-2028",
                    "form_id": "contender_spotlight",
                    "kicker": "POLITICS · 2028",
                    "title": "US Presidential Election 2028",
                    "footer": "Open set",
                    "rows": [
                      {"outcome_id": 1, "market_id": 108326, "name": "JD Vance", "probability": 0.34, "rendered_percent": 34}
                    ]
                  }
                },
                "items": []
              }
            },
            {
              "type": "bundle",
              "score": 83,
              "data": {
                "id": "b-oscars",
                "title": "The Odyssey leads Best Picture at 52%",
                "kind": "roundup",
                "image_url": "https://example.com/cinema.jpg",
                "collection_ref": {"slug": "machinery-oscars-best-picture", "name": "Oscars 2027 Best Picture"},
                "roundup": {
                  "kicker": "THE OSCARS · BEST PICTURE",
                  "tag": "ENTERTAINMENT",
                  "footer": "Open set",
                  "rows": [],
                  "machinery_card": {
                    "slug": "machinery-oscars-best-picture",
                    "form_id": "paired_stage_bars",
                    "kicker": "THE OSCARS · BEST PICTURE",
                    "title": "The Odyssey leads Best Picture at 52%",
                    "footer": "Open set",
                    "rows": []
                  },
                  "paired_metric_set": {
                    "set_id": "oscars-2027-best-picture",
                    "category": "entertainment",
                    "kicker": "OSCARS 2027 · BEST PICTURE",
                    "title": "The Odyssey leads Best Picture at 52%",
                    "subtitle": "Nomination vs win odds.",
                    "stage_1_label": "Nom",
                    "stage_2_label": "Win",
                    "stage_1_market": "Oscar nominees: Best Picture",
                    "stage_2_market": "Oscar Winner: Best Picture",
                    "entries": [
                      {
                        "subject_key": "film:odyssey",
                        "subject": "The Odyssey",
                        "detail": "Christopher Nolan",
                        "stage_1_market_id": 5165726,
                        "stage_1_probability": 0.94,
                        "stage_2_market_id": 6173044,
                        "stage_2_probability": 0.52,
                        "stage_2_rendered_percent": 52
                      }
                    ]
                  }
                },
                "items": []
              }
            }
          ]
        }
        """
        return try makeDecoder().decode(FeedResponse.self, from: Data(json.utf8)).items
    }

    func testPickingSetInFirstRunFollowsIntoMyStuffBesideTeamAndPersistsWithoutDoubleCount() throws {
        let suite = "FirstRun14488.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let items = try makePoliticsAndOscarsSetsFeed()
        let content = FirstRunChecklistExtractor364A.buildContent(from: items, defaults: defaults)
        let politicsSet = try XCTUnwrap(content.discoverSets.first { $0.category.contains("POLITICS") })

        let store = FirstRunChecklistStore364A(defaults: defaults)
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])

        // Stranger follows Celtics AND selects the politics set in Step 3.
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        followManager.toggle(celtics)

        let pickedSlugs: Set<String> = [politicsSet.slug]
        store.setSelectedSetSlugs(pickedSlugs, from: content.discoverSets)
        followManager.syncFirstRunSelectedSets14488(pickedSlugs, from: content.discoverSets)
        store.syncFollowCount(followManager.nonFirstRunSetFollowCount14488, markFollowCompleted: true)

        XCTAssertEqual(store.state.savedCount, 2, "1 team + 1 set must read as 2 followed without double-counting")
        XCTAssertTrue(followManager.subjects.contains { $0.matches(celtics) })

        let politicsSubject = try XCTUnwrap(followManager.subjects.first { $0.kind == .subject })
        XCTAssertEqual(politicsSubject.name, "US Presidential Election 2028")
        XCTAssertEqual(politicsSubject.affinityCategory, "politics")
        XCTAssertEqual(politicsSubject.marketId, 108326)
        XCTAssertEqual(politicsSubject.logoUrl, "https://example.com/politics.jpg")
        XCTAssertTrue(FollowSupportPolicy14244.isSupportedForMyStuff(politicsSubject))

        // Persistence across relaunch: My Stuff still sees both Celtics and Politics set.
        let reloadedManager = FollowManager295A(defaults: defaults)
        XCTAssertEqual(reloadedManager.subjects.count, 2)
        XCTAssertTrue(reloadedManager.subjects.contains { $0.name == "US Presidential Election 2028" })
        XCTAssertTrue(reloadedManager.subjects.contains { $0.name == "Boston Celtics" })

        // Unchecking the set removes only that set while keeping Celtics intact.
        store.setSelectedSetSlugs([], from: content.discoverSets)
        followManager.syncFirstRunSelectedSets14488([], from: content.discoverSets)
        XCTAssertEqual(followManager.subjects.count, 1)
        XCTAssertEqual(followManager.subjects.first?.name, "Boston Celtics")
    }

    func testUncheckingSetPreservesManualSubjectFollowSharingLeadMarketId() throws {
        let suite = "FirstRun14488.ManualFollow.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let items = try makePoliticsAndOscarsSetsFeed()
        let content = FirstRunChecklistExtractor364A.buildContent(from: items, defaults: defaults)
        let politicsSet = try XCTUnwrap(content.discoverSets.first { $0.category.contains("POLITICS") })

        let manualFollow = FollowedSubject295A.subject(
            slug: "manual-election-follow",
            name: "JD Vance",
            affinityCategory: "politics",
            marketId: 108326,
            logoUrl: nil,
            searchQuery: "JD Vance"
        )
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )

        let store = FirstRunChecklistStore364A(defaults: defaults)
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.toggle(celtics)
        followManager.toggle(manualFollow)

        // Selecting the Politics set creates its own `set:` entry rather than collapsing into the manual follow.
        let pickedSlugs: Set<String> = [politicsSet.slug]
        store.setSelectedSetSlugs(pickedSlugs, from: content.discoverSets)
        followManager.syncFirstRunSelectedSets14488(pickedSlugs, from: content.discoverSets)
        store.syncFollowCount(followManager.nonFirstRunSetFollowCount14488, markFollowCompleted: true)

        XCTAssertEqual(followManager.subjects.count, 3)
        XCTAssertEqual(followManager.nonFirstRunSetFollowCount14488, 2)
        XCTAssertEqual(store.state.savedCount, 3, "2 manual follows + 1 first-run set must read 3")
        XCTAssertTrue(followManager.subjects.contains { $0.slug == "manual-election-follow" })
        XCTAssertTrue(followManager.subjects.contains { $0.slug == "\(FollowManager295A.firstRunSetSlugPrefix14488)\(politicsSet.slug)" })

        // Unchecking the set removes only the `set:` entry and preserves the manual follow with the same lead marketId.
        store.setSelectedSetSlugs([], from: content.discoverSets)
        followManager.syncFirstRunSelectedSets14488([], from: content.discoverSets)
        store.syncFollowCount(followManager.nonFirstRunSetFollowCount14488, markFollowCompleted: true)

        XCTAssertEqual(followManager.subjects.count, 2)
        XCTAssertTrue(followManager.subjects.contains { $0.slug == "manual-election-follow" && $0.marketId == 108326 })
        XCTAssertTrue(followManager.subjects.contains { $0.matches(celtics) })
        XCTAssertFalse(followManager.subjects.contains { $0.slug.hasPrefix(FollowManager295A.firstRunSetSlugPrefix14488) })
        XCTAssertEqual(store.state.savedCount, 2)
    }

    #if os(iOS)
    func testChecklistRootOnChangeSyncsNonFirstRunCountWithoutDoubleCountingSets() async throws {
        let suite = "FirstRun14488.OnChange.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let items = try makePoliticsAndOscarsSetsFeed()
        let content = FirstRunChecklistExtractor364A.buildContent(from: items, defaults: defaults)
        let politicsSet = try XCTUnwrap(content.discoverSets.first { $0.category.contains("POLITICS") })

        let store = FirstRunChecklistStore364A(defaults: defaults)
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)

        let root = FirstRunChecklistRootView364A(
            initialContent: content,
            onComplete: {}
        )
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, store)
        .environmentObject(AuthManager())
        .environmentObject(pinManager)

        let harness = mountMyStuff(root, scheme: .light)
        defer { harness.tearDown() }
        _ = harness.snapshot(loops: 4)

        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        followManager.toggle(celtics)
        _ = harness.snapshot(loops: 4)

        let pickedSlugs: Set<String> = [politicsSet.slug]
        store.setSelectedSetSlugs(pickedSlugs, from: content.discoverSets)
        followManager.syncFirstRunSelectedSets14488(pickedSlugs, from: content.discoverSets)
        _ = harness.snapshot(loops: 6)

        XCTAssertEqual(followManager.subjects.count, 2)
        XCTAssertEqual(followManager.nonFirstRunSetFollowCount14488, 1)
        XCTAssertEqual(store.state.savedCount, 2, "Live checklist root onChange must count 1 team + 1 set = 2, never 3")
    }
    private struct Harness14488 {
        let host: UIViewController
        let window: UIWindow
        let bounds: CGRect

        @MainActor
        func snapshot(loops: Int = 8) -> UIImage {
            host.view.frame = bounds
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.03))
            }
            let fmt = UIGraphicsImageRendererFormat()
            fmt.scale = 2.0
            fmt.opaque = true
            return UIGraphicsImageRenderer(size: bounds.size, format: fmt).image { _ in
                _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
            }
        }

        @MainActor
        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private func mountMyStuff(_ view: some View, scheme: ColorScheme) -> Harness14488 {
        let style: UIUserInterfaceStyle = scheme == .dark ? .dark : .light
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let host = UIHostingController(
            rootView: view
                .environment(\.colorScheme, scheme)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: 390, height: 844)
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = style
        host.traitOverrides.horizontalSizeClass = .compact
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = style
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        return Harness14488(host: host, window: window, bounds: bounds)
    }

    private func ocrStrings(_ image: UIImage) throws -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let cg = try XCTUnwrap(image.cgImage)
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }

    private func renderOutDir() -> URL? {
        guard let dir = ProcessInfo.processInfo.environment["MYSTUFF_14488_RENDER_DIR"],
              !dir.isEmpty else {
            return nil
        }
        let url = URL(fileURLWithPath: dir, isDirectory: true)
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    func testChosenPoliticsSetShowsOnMyStuffFirstScreenBesideFollowedTeamInLightAndDark() async throws {
        let suite = "FirstRun14488.Render.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }

        let items = try makePoliticsAndOscarsSetsFeed()
        let content = FirstRunChecklistExtractor364A.buildContent(from: items, defaults: defaults)
        let politicsSet = try XCTUnwrap(content.discoverSets.first { $0.category.contains("POLITICS") })

        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.toggle(celtics)
        followManager.syncFirstRunSelectedSets14488([politicsSet.slug], from: content.discoverSets)

        let landingVM = MyStuffLandingViewModel295A()
        let snapshot = MyStuffLandingViewModel295A.PreloadedSnapshot(
            liveEvents: [],
            nextEvents: [],
            nextMarkets: [
                MyStuffMarketItem295A(
                    id: "celtics-title",
                    marketId: 77001,
                    marketTitle: "NBA Championship",
                    outcomeLabel: "Boston Celtics",
                    subjectName: "Boston Celtics",
                    logoUrl: nil,
                    primaryColor: "#007A33",
                    probability: 0.22,
                    changePoints: 2,
                    movementNote: "+2 pts",
                    sourceMark: nil
                ),
                MyStuffMarketItem295A(
                    id: "politics-2028",
                    marketId: 108326,
                    marketTitle: "US Presidential Election 2028",
                    outcomeLabel: "JD Vance",
                    subjectName: "US Presidential Election 2028",
                    logoUrl: nil,
                    primaryColor: nil,
                    probability: 0.34,
                    changePoints: 1,
                    movementNote: "+1 pt",
                    sourceMark: nil
                ),
            ],
            movedEntries: [],
            discoverItems: []
        )
        landingVM.seedSectionsForTesting(snapshot)

        let pinManager = PinManager(defaults: defaults, allowLegacyGuestPins: false)
        let outDir = renderOutDir()

        for (scheme, filename) in [
            (ColorScheme.light, "14488-mystuff-set-light-390.png"),
            (ColorScheme.dark, "14488-mystuff-set-dark-390.png"),
        ] {
            let root = NavigationStack {
                MyStuffLandingView295A(
                    landingVM: landingVM,
                    path: .constant(NavigationPath()),
                    onOpenDiscover: {},
                    onManagePins: {},
                    onRefresh: {}
                )
                .environment(\.followManager295A, followManager)
                .environmentObject(pinManager)
                .navigationTitle("My Stuff")
                .navigationBarTitleDisplayMode(.inline)
            }
            let h = mountMyStuff(root, scheme: scheme)
            let img = h.snapshot()
            let ocr = try ocrStrings(img)
            XCTAssertTrue(ocr.contains { $0.contains("Boston Celtics") }, "Missing Boston Celtics on My Stuff in \(filename): \(ocr)")
            XCTAssertTrue(ocr.contains { $0.contains("Election") || $0.contains("US Presidential") }, "Missing Politics set on My Stuff first screen in \(filename): \(ocr)")
            if let outDir {
                try img.pngData()?.write(to: outDir.appendingPathComponent(filename))
            }
            h.tearDown()
        }
    }
    #endif
}
