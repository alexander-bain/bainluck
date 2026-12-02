import SwiftUI
import XCTest
@testable import Bain_Luck

/// #14244 (Call 75):
/// 1. Unsupported category pages hide the Follow button.
/// 2. Already-saved category follows are ignored without being deleted from UserDefaults.
/// 3. Staying toolbar Follow buttons render a single capsule via `FollowToolbarItem295A`.
@MainActor
final class CategoryFollowAndSingleBubble14244Tests: XCTestCase {
    private var createdSuites: [String] = []

    override func tearDown() {
        for suite in createdSuites {
            UserDefaults.standard.removePersistentDomain(forName: suite)
        }
        createdSuites.removeAll()
        super.tearDown()
    }

    private func makeIsolatedDefaults() -> UserDefaults {
        let suite = "bainluck.test.14244.\(UUID().uuidString)"
        createdSuites.append(suite)
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    // MARK: - 1. Unsupported category pages hide Follow

    func testUnsupportedCategoryPagesHideFollowWhileLiveTourAndLeagueKeysStayFollowable() {
        let hiddenKeys = [
            "economics", "politics", "entertainment", "tech", "weather",
            "culture", "crypto", "tennis", "basketball", "football",
            "baseball", "hockey", "soccer", "mma", "boxing", "golf",
        ]
        for key in hiddenKeys {
            XCTAssertFalse(
                FollowSupportPolicy14244.supportsCategoryPageFollow(categoryKey: key),
                "\(key) brings zero items to My Stuff and must hide the Follow button."
            )
        }

        for supportedKey in ["tennis_atp", "tennis_wta", "basketball_nba", "americanfootball_nfl"] {
            XCTAssertTrue(
                FollowSupportPolicy14244.supportsCategoryPageFollow(categoryKey: supportedKey),
                "\(supportedKey) hydrates My Stuff and must keep its Follow button."
            )
        }
    }

    // MARK: - 2. Saved category follows are ignored on read without deletion

    func testSavedCategoryFollowsShowNoChipHydrateNothingStayOnDiscoverAndAreNeverDeleted() async throws {
        let defaults = makeIsolatedDefaults()
        let savedCategories: [FollowedSubject295A] = [
            .league(slug: "economics", sportKey: "economics", name: "Economics"),
            .league(slug: "politics", sportKey: "politics", name: "Politics"),
            .league(slug: "entertainment", sportKey: "entertainment", name: "Entertainment"),
            .league(slug: "tech", sportKey: "tech", name: "Tech and business"),
            .league(slug: "weather", sportKey: "weather", name: "Weather"),
            .league(slug: "boxing", sportKey: "boxing", name: "Boxing"),
            .league(slug: "golf", sportKey: "golf", name: "Golf"),
        ]
        XCTAssertTrue(
            FollowSupportPolicy14244.isSupportedForMyStuff(
                .set(slug: "the-masters", setKind: .golfTournament, name: "The Masters")
            ),
            "Individual golf tournament sets hydrate via fetchGolfTournament and must remain followable."
        )
        let rawData = try JSONEncoder().encode(savedCategories)
        defaults.set(rawData, forKey: FollowManager295A.subjectsPrefName)

        let manager = FollowManager295A(defaults: defaults)
        XCTAssertTrue(manager.subjects.isEmpty, "Saved category follows must be ignored in FollowManager295A.subjects.")
        XCTAssertFalse(manager.hasFollows)
        for cat in savedCategories {
            XCTAssertFalse(manager.isFollowing(cat))
            XCTAssertFalse(manager.toggle(cat), "Ignored category follow toggle must be a no-op.")
        }

        // Cold open with only saved category follows still lands on Discover, not My Stuff.
        let initialTab = MyStuffLandingRule295A.initialTab(
            followedCount: manager.subjects.count,
            pinnedCount: 0,
            hasPersistedServerFollows: manager.hasPersistedServerFollows
        )
        XCTAssertEqual(initialTab, .discover)

        // Mutate a real team follow on and off: preserved category entries must still be intact in UserDefaults.
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 2,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        XCTAssertTrue(manager.toggle(celtics))
        XCTAssertEqual(manager.subjects.map(\.id), [celtics.id])
        XCTAssertFalse(manager.toggle(celtics))
        XCTAssertTrue(manager.subjects.isEmpty)

        let storedData = try XCTUnwrap(defaults.data(forKey: FollowManager295A.subjectsPrefName))
        let storedSubjects = try JSONDecoder().decode([FollowedSubject295A].self, from: storedData)
        XCTAssertEqual(
            Set(storedSubjects.map(\.id)),
            Set(savedCategories.map(\.id)),
            "Saved category follows in UserDefaults must never be deleted when ignored or when other follows change."
        )

        // Even if passed directly, MyStuffLandingViewModel295A refuses to hydrate unsupported category follows.
        var hydratedIds: [String] = []
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let emptyDiscover = try decoder.decode(
            FeedResponse.self,
            from: Data("{\"items\":[],\"has_more\":false}".utf8)
        )
        let vm = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { subject in
                hydratedIds.append(subject.id)
                return MyStuffLandingViewModel295A.HydratedSubjectPack()
            },
            discoverFetcher: { emptyDiscover },
            coldOpenSettleWindow: 0
        )
        await vm.refresh(
            followedSubjects: savedCategories,
            savedPins: [],
            pinContent: [:],
            signedInItems: [],
            signedInTeamFutures: nil
        )
        XCTAssertTrue(hydratedIds.isEmpty, "Unsupported category follows must never issue league/grid requests from My Stuff.")
        XCTAssertTrue(vm.liveEvents.isEmpty && vm.nextEvents.isEmpty && vm.nextMarkets.isEmpty)
    }

    // MARK: - 3. All staying toolbar Follow buttons draw one bubble via FollowToolbarItem295A

    func testAllToolbarFollowSitesUseSingleBubbleToolbarWrapperAndSportCategoryGatesFollow() throws {
        let testsDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let appRoot = testsDir.deletingLastPathComponent().appendingPathComponent("Bain Luck")

        let followButtonSource = try String(
            contentsOf: appRoot.appendingPathComponent("Components/FollowButton295A.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(followButtonSource.contains("struct FollowToolbarItem295A: ToolbarContent"))
        XCTAssertTrue(followButtonSource.contains("#if os(iOS)"))
        XCTAssertTrue(followButtonSource.contains("if #available(iOS 26.0, *)"))
        XCTAssertTrue(followButtonSource.contains(".sharedBackgroundVisibility(.hidden)"))

        let toolbarViewPaths = [
            "Views/SportCategoryView.swift",
            "Views/LeagueGridView.swift",
            "Views/TournamentHubView.swift",
            "Views/ConceptCardView.swift",
            "Views/GolfTournamentView.swift",
        ]
        for relPath in toolbarViewPaths {
            let source = try String(
                contentsOf: appRoot.appendingPathComponent(relPath),
                encoding: .utf8
            )
            XCTAssertTrue(
                source.contains("FollowToolbarItem295A("),
                "\(relPath) must place its toolbar Follow button inside FollowToolbarItem295A so iOS renders one bubble."
            )
            XCTAssertFalse(
                source.contains("FollowButton295A("),
                "\(relPath) must not wrap FollowButton295A directly inside a raw ToolbarItem."
            )
        }

        let golfCategorySource = try String(
            contentsOf: appRoot.appendingPathComponent("Views/GolfCategoryView.swift"),
            encoding: .utf8
        )
        XCTAssertFalse(golfCategorySource.contains("FollowToolbarItem295A("))
        XCTAssertFalse(golfCategorySource.contains("FollowButton295A("))
        XCTAssertFalse(golfCategorySource.contains("GameAlertsInlinePageSlot295A(contextId: \"league:golf\")"))

        let sportCategorySource = try String(
            contentsOf: appRoot.appendingPathComponent("Views/SportCategoryView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(sportCategorySource.contains("FollowSupportPolicy14244.supportsCategoryPageFollow(categoryKey: categoryKey)"))

        let myStuffLandingSource = try String(
            contentsOf: appRoot.appendingPathComponent("Views/MyStuffLandingView295A.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(myStuffLandingSource.contains("FollowSupportPolicy14244.isSupportedForMyStuff"))
    }
}
