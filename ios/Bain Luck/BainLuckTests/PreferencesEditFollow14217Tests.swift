import SwiftUI
import XCTest
#if canImport(UIKit)
import UIKit
import Vision
#endif
@testable import Bain_Luck

/// `#14217` — Preferences `"Edit what you follow"` and empty-state `"Follow your teams"`
/// open the follow step directly (`FirstRunFollowStepView364A`), showing already-followed
/// items with remove buttons and `"Following"` status in search results, rather than the
/// five-row `"Start anywhere"` checklist.
@MainActor
final class PreferencesEditFollow14217Tests: XCTestCase {

    private var repoRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
    }

    private func makeDefaults(_ suffix: String = UUID().uuidString) -> UserDefaults {
        let suite = "PreferencesEditFollow14217.\(suffix)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    func testPreferencesEditFollowAndEmptyTeamsRouteToStandaloneFollowStepNotChecklist14217() throws {
        let viewsDir = repoRoot.appendingPathComponent("ios/Bain Luck/Bain Luck/Views")
        let prefsSrc = try String(contentsOf: viewsDir.appendingPathComponent("PreferencesView.swift"), encoding: .utf8)
        let rootSrc = try String(contentsOf: viewsDir.appendingPathComponent("FirstRunChecklistRootView364A.swift"), encoding: .utf8)

        let editStart = try XCTUnwrap(prefsSrc.range(of: "private var editTeamsButton: some View"))
        let editEnd = try XCTUnwrap(prefsSrc.range(of: "private var interestsSection: some View"))
        let editBlock = String(prefsSrc[editStart.lowerBound..<editEnd.lowerBound])
        XCTAssertTrue(editBlock.contains("\"Edit what you follow\""))
        XCTAssertTrue(editBlock.contains("activeOnboardingSheet = .follow"))
        XCTAssertFalse(editBlock.contains("activeOnboardingSheet = .checklist"))

        let emptyStart = try XCTUnwrap(prefsSrc.range(of: "private var emptyTeamsCard: some View"))
        let emptyEnd = try XCTUnwrap(prefsSrc.range(of: "private func teamGroupCard"))
        let emptyBlock = String(prefsSrc[emptyStart.lowerBound..<emptyEnd.lowerBound])
        XCTAssertTrue(emptyBlock.contains("\"Follow your teams\""))
        XCTAssertTrue(emptyBlock.contains("activeOnboardingSheet = .follow"))
        XCTAssertFalse(emptyBlock.contains("activeOnboardingSheet = .checklist"))

        let actionsStart = try XCTUnwrap(prefsSrc.range(of: "private var actionsSection: some View"))
        let actionsEnd = try XCTUnwrap(prefsSrc.range(of: "\"Open the checklist\"", range: actionsStart.upperBound..<prefsSrc.endIndex))
        let actionsPrefix = String(prefsSrc[actionsStart.lowerBound..<actionsEnd.upperBound])
        XCTAssertTrue(actionsPrefix.contains("activeOnboardingSheet = .checklist"))
        XCTAssertTrue(prefsSrc.contains("OnboardingView(entryPoint: \"preferences\")"))

        XCTAssertTrue(prefsSrc.contains("case .follow:"))
        XCTAssertTrue(prefsSrc.contains("initialStep: .follow"))
        XCTAssertTrue(prefsSrc.contains("standaloneStep: true"))

        XCTAssertTrue(rootSrc.contains("var standaloneStep: Bool = false"))
        XCTAssertTrue(rootSrc.contains("if standaloneStep, let initialStep"))
        XCTAssertTrue(rootSrc.contains("stepDestination(for: initialStep)"))
    }

    func testFollowStepSeedsAlreadyFollowedSubjectsMatchesSearchAndRemovesOnTap14217() throws {
        let defaults = makeDefaults("vm")
        let followDefaults = makeDefaults("follow")
        defer {
            defaults.removePersistentDomain(forName: "PreferencesEditFollow14217.vm")
            followDefaults.removePersistentDomain(forName: "PreferencesEditFollow14217.follow")
        }

        let stanfordSubject = FollowedSubject295A.team(
            slug: "42",
            teamId: 42,
            name: "Stanford Cardinal",
            sportKey: "americanfootball_ncaaf"
        )
        let celticsIdlessSubject = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: nil,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        let oscarsSubject = FollowedSubject295A.subject(
            slug: "story:oscars",
            name: "Oscars",
            affinityCategory: "entertainment",
            marketId: 6173044
        )

        let followMgr = FollowManager295A(
            defaults: followDefaults,
            initialSubjects: [stanfordSubject, celticsIdlessSubject, oscarsSubject]
        )

        let vm = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            submitOnboarding: { _ in
                XCTFail("Unchanged seeded session must not submit onboarding")
                return OnboardingResponse(status: "ok", onboardingCompleted: true)
            }
        )

        vm.syncFollowedSubjects(followMgr.subjects)
        XCTAssertEqual(vm.pickedItems.count, 3)
        XCTAssertEqual(
            Set(vm.pickedItems.map(\.chipDisplayText)),
            Set(["Stanford Cardinal \u{00B7} NCAAF", "Boston Celtics \u{00B7} NBA", "Oscars \u{00B7} Awards"])
        )

        let stanfordResult = FirstRunSuggestion212A(
            id: "team:42",
            name: "Stanford Cardinal",
            sportOrCategoryLabel: "NCAAF",
            contextLine: "Stanford",
            logoUrl: nil,
            primaryColorHex: "#8C1515",
            teamId: 42,
            sportKey: "americanfootball_ncaaf",
            followedSubject: stanfordSubject,
            affinityCategory: "ncaaf",
            marketId: nil,
            matchKeywords: ["Stanford Cardinal"]
        )
        let celticsNumericResult = FirstRunSuggestion212A(
            id: "team:100",
            name: "Boston Celtics",
            sportOrCategoryLabel: "NBA",
            contextLine: "Boston",
            logoUrl: nil,
            primaryColorHex: "#008348",
            teamId: 100,
            sportKey: "basketball_nba",
            followedSubject: .team(
                slug: "100",
                teamId: 100,
                name: "Boston Celtics",
                sportKey: "basketball_nba"
            ),
            affinityCategory: "nba",
            marketId: nil,
            matchKeywords: ["Boston Celtics"]
        )
        let miamiResult = FirstRunSuggestion212A(
            id: "team:105",
            name: "Miami Heat",
            sportOrCategoryLabel: "NBA",
            contextLine: "Miami",
            logoUrl: nil,
            primaryColorHex: "#98002E",
            teamId: 105,
            sportKey: "basketball_nba",
            followedSubject: .team(
                slug: "105",
                teamId: 105,
                name: "Miami Heat",
                sportKey: "basketball_nba"
            ),
            affinityCategory: "nba",
            marketId: nil,
            matchKeywords: ["Miami Heat"]
        )

        XCTAssertTrue(vm.isPicked(stanfordResult), "Followed team must mark matching row as Following")
        XCTAssertTrue(vm.isPicked(celticsNumericResult), "Id-less followed team must match numeric team search row")
        XCTAssertFalse(vm.isPicked(miamiResult), "Unfollowed team must still show Follow")

        // Remove Stanford from the follow editor
        vm.toggleSuggestion(stanfordResult, followManager: followMgr)
        XCTAssertFalse(vm.isPicked(stanfordResult))
        XCTAssertFalse(followMgr.isFollowing(stanfordSubject))
        XCTAssertEqual(vm.pickedItems.count, 2)

        // Re-syncing must never restore a removed item
        vm.syncFollowedSubjects(followMgr.subjects)
        XCTAssertFalse(vm.isPicked(stanfordResult))
        XCTAssertEqual(vm.pickedItems.count, 2)

        // Leaving an unchanged seeded session does not call submitOnboarding (#13779 parity)
        let priorEpoch: TimeInterval = 1_795_500_000
        FirstRunPreferences212A(
            boostedCategories: ["nba"],
            boostedTerms: ["Boston Celtics"],
            boostedMarketIds: [],
            savedAtEpoch: priorEpoch
        ).save(defaults: defaults)

        let auth = AuthManager(restoreOnInit: false)
        auth.user = AuthUser(
            id: 7,
            email: "reader@example.com",
            displayName: "Reader",
            photoUrl: nil,
            onboardingCompleted: true,
            createdAt: nil
        )
        defer { auth.user = nil }

        let noopVM = FirstRunViewModel212A(
            initialStep: 3,
            defaults: defaults,
            submitOnboarding: { _ in
                XCTFail("No new picks in reopened session must not submit onboarding")
                return OnboardingResponse(status: "ok", onboardingCompleted: true)
            }
        )
        noopVM.syncFollowedSubjects(followMgr.subjects)
        var dismissed = false
        noopVM.finish(followManager: followMgr, authManager: auth) {
            dismissed = true
        }
        XCTAssertTrue(dismissed)
        XCTAssertEqual(FirstRunPreferences212A.load(defaults: defaults).savedAtEpoch, priorEpoch)
    }

    #if os(iOS)
    func testRender390LightAndDarkStandaloneFollowEditorShowsFollowedItemsNotChecklist14217() async throws {
        let env = ProcessInfo.processInfo.environment
        let exportDir = env["CAPTURE_14217_DIR"]
            ?? env["TEST_RUNNER_CAPTURE_14217_DIR"]
            ?? env["SIMCTL_CHILD_CAPTURE_14217_DIR"]
            ?? ""

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase

        let emptySearch = try decoder.decode(
            SearchResponse.self,
            from: Data(#"{"query":"Stanford","teams":[],"event_concepts":[],"results":[],"futures":[]}"#.utf8)
        )
        let stanfordResults = try decoder.decode([TeamSearchResult].self, from: Data("""
        [
          {"id":42,"name":"Stanford Cardinal","location":"Stanford","sport_key":"americanfootball_ncaaf","logo_url":null,"abbreviation":"STAN","sports":[]},
          {"id":43,"name":"Stanford Cardinal","location":"Stanford","sport_key":"basketball_ncaab","logo_url":null,"abbreviation":"STAN","sports":[]}
        ]
        """.utf8))

        let emptyContent = FirstRunChecklistContent364A(
            lookupExamples: [],
            startWithTonight: [],
            discoverSets: [],
            rowPreviews: [:],
            subjectArtByCategory: [:]
        )

        for (scheme, tag) in [(ColorScheme.light, "light"), (.dark, "dark")] {
            let defaults = makeDefaults("render.\(tag)")
            let followDefaults = makeDefaults("render.follow.\(tag)")
            defer {
                defaults.removePersistentDomain(forName: "PreferencesEditFollow14217.render.\(tag)")
                followDefaults.removePersistentDomain(forName: "PreferencesEditFollow14217.render.follow.\(tag)")
            }

            let stanfordFootball = FollowedSubject295A.team(
                slug: "42",
                teamId: 42,
                name: "Stanford Cardinal",
                sportKey: "americanfootball_ncaaf",
                primaryColor: "#8C1515"
            )
            let bostonCeltics = FollowedSubject295A.team(
                slug: "100",
                teamId: 100,
                name: "Boston Celtics",
                sportKey: "basketball_nba",
                primaryColor: "#008348"
            )
            let oscars = FollowedSubject295A.subject(
                slug: "story:oscars",
                name: "Oscars",
                affinityCategory: "entertainment",
                marketId: 6173044
            )
            let followMgr = FollowManager295A(
                defaults: followDefaults,
                initialSubjects: [stanfordFootball, bostonCeltics, oscars]
            )

            let coordinatorVM = FirstRunChecklistCoordinatorVM364A(
                initialContent: emptyContent,
                defaults: defaults,
                discoverLoader: { [] },
                sportsLoader: { [] }
            )
            let followVM = FirstRunViewModel212A(
                initialPairs: [],
                initialExamples: [
                    FirstRunExamplePrompt212A(
                        id: "ex-stanford",
                        kind: .school,
                        query: "Stanford",
                        displayText: "Stanford"
                    ),
                ],
                initialStep: 3,
                defaults: defaults,
                debounceNs: 0,
                feedLoader: { [] },
                sportsFeedLoader: { [] },
                searchSuggestionsLoader: { [] },
                searchLocationTeams: { _ in [] },
                searchTeamsByName: { _ in stanfordResults },
                searchGlobal: { _ in emptySearch },
                sentenceParser: nil
            )
            followVM.searchQuery = "Stanford"
            await followVM.performTypeahead(query: "Stanford")

            let rootView = FirstRunChecklistRootView364A(
                initialStep: .follow,
                standaloneStep: true,
                entryPoint: "preferences",
                initialContent: emptyContent,
                coordinatorVM: coordinatorVM,
                followVM: followVM
            )
            .environment(\.followManager295A, followMgr)

            let ocr = try await renderAndOCR(
                view: rootView,
                filename: exportDir.isEmpty ? "" : "14217-follow-\(tag)-390.png",
                exportDir: exportDir,
                width: 390,
                height: 844,
                colorScheme: scheme
            ).joined(separator: " ")

            XCTAssertTrue(ocr.contains("Follow what you care about"), "Must land on Follow step (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Boston Celtics"), "Followed chip must appear (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Oscars"), "Followed subject chip must appear (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Stanford Cardinal"), "Stanford must appear in chips/results (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Following"), "Followed search result must show Following (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Follow"), "Unfollowed search result must show Follow (\(tag)): \(ocr)")
            XCTAssertTrue(ocr.contains("Done"), "Follow step footer must show Done (\(tag)): \(ocr)")
            XCTAssertFalse(ocr.contains("Start anywhere"), "Must NOT show 5-row checklist (\(tag)): \(ocr)")
            XCTAssertFalse(ocr.contains("Look anything up"), "Must NOT show 5-row checklist items (\(tag)): \(ocr)")
            XCTAssertFalse(ocr.contains("..."), "Must not truncate text (\(tag)): \(ocr)")
        }
    }

    private func renderAndOCR<V: View>(
        view: V,
        filename: String,
        exportDir: String,
        width: CGFloat,
        height: CGFloat,
        colorScheme: ColorScheme
    ) async throws -> [String] {
        let uiStyle: UIUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let auth = AuthManager(restoreOnInit: false)
        let suite = "PreferencesEditFollow14217.Render.\(UUID().uuidString)"
        let renderDefaults = UserDefaults(suiteName: suite)!
        defer { renderDefaults.removePersistentDomain(forName: suite) }
        let pins = PinManager(
            defaults: renderDefaults,
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        let store = FirstRunChecklistStore364A(defaults: renderDefaults)

        let root = view
            .frame(width: width, height: height, alignment: .topLeading)
            .environment(\.horizontalSizeClass, .compact)
            .environment(\.colorScheme, colorScheme)
            .environment(\.dynamicTypeSize, .large)
            .environment(\.firstRunChecklistStore364A, store)
            .environmentObject(NavigationCoordinator())
            .environmentObject(pins)
            .environmentObject(auth)

        let traits = UITraitCollection(traitsFrom: [
            UITraitCollection(horizontalSizeClass: .compact),
            UITraitCollection(userInterfaceStyle: uiStyle),
            UITraitCollection(preferredContentSizeCategory: .large),
        ])
        let host = hostForMeasurement(root, at: .large)
        let container = TraitContainer14217(child: host, traits: traits)
        container.view.backgroundColor = colorScheme == .dark
            ? UIColor(red: 0.059, green: 0.067, blue: 0.082, alpha: 1)
            : .systemGroupedBackground
        container.view.frame = CGRect(x: 0, y: 0, width: width, height: height)

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: container.view.frame)
        window.frame = container.view.frame
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        for _ in 0..<8 {
            container.view.setNeedsLayout()
            container.view.layoutIfNeeded()
            try? await Task.sleep(nanoseconds: 35_000_000)
        }

        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        let image = UIGraphicsImageRenderer(bounds: container.view.bounds, format: fmt).image { _ in
            _ = container.view.drawHierarchy(in: container.view.bounds, afterScreenUpdates: true)
        }

        if !exportDir.isEmpty, !filename.isEmpty, let png = image.pngData() {
            let dirURL = URL(fileURLWithPath: exportDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dirURL, withIntermediateDirectories: true)
            try png.write(to: dirURL.appendingPathComponent(filename))
        }

        guard let cg = image.cgImage else { return [] }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
    #endif
}

#if canImport(UIKit)
private final class TraitContainer14217: UIViewController {
    private let child: UIViewController
    private let traits: UITraitCollection

    init(child: UIViewController, traits: UITraitCollection) {
        self.child = child
        self.traits = traits
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("unused") }

    override func viewDidLoad() {
        super.viewDidLoad()
        addChild(child)
        view.addSubview(child.view)
        child.view.frame = view.bounds
        child.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        child.didMove(toParent: self)
        setOverrideTraitCollection(traits, forChild: child)
    }
}
#endif
