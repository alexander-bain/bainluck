import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #14325 — Call 87: `Getting started` ticks each of the five rows the moment
/// its action is performed anywhere in the app (Search, card/page follows, opening a
/// Set, signing in, or turning on Game alerts) rather than staying at `0 of 5 done`.
@MainActor
final class ChecklistAutoTick14325Tests: XCTestCase {

    private func freshDefaults(_ suffix: String) -> UserDefaults {
        let suite = "com.bainluck.tests.14325.\(suffix).\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return defaults
    }

    // 1. Look anything up
    func testRow1LookUpTicksImmediatelyWhenSearchRuns() async throws {
        let store = FirstRunChecklistStore364A(defaults: freshDefaults("lookup"))
        XCTAssertFalse(store.state.completedRows.contains(.lookUp))

        let emptySearch = try JSONDecoder().decode(
            SearchResponse.self,
            from: Data(#"{"query":"Boston Celtics","results":[],"futures":[],"teams":[]}"#.utf8)
        )
        let vm = SearchViewModel(
            searchFetch: { _, _ in emptySearch },
            checklistStore: store
        )
        vm.query = "Boston Celtics"
        await vm.search()

        XCTAssertTrue(store.state.completedRows.contains(.lookUp))
        XCTAssertEqual(store.state.progressText, "1 of 5 done")
    }

    // 2. Follow what you care about
    func testRow2FollowTicksImmediatelyFromCardFollowAndSyncsAlreadyFollowed() {
        let defs = freshDefaults("follow")
        let store = FirstRunChecklistStore364A(defaults: defs)
        XCTAssertFalse(store.state.completedRows.contains(.follow))

        let followManager = FollowManager295A(
            defaults: defs,
            initialSubjects: [],
            checklistStore: store
        )
        let celtics = FollowedSubject295A.team(
            slug: "boston-celtics",
            teamId: 100,
            name: "Boston Celtics",
            sportKey: "basketball_nba"
        )
        let added = followManager.toggle(celtics)
        XCTAssertTrue(added)
        XCTAssertTrue(store.state.completedRows.contains(.follow))
        XCTAssertEqual(store.state.followedCount, 1)
        XCTAssertTrue(store.state.isSyncLitUp)

        // Even if a pre-existing follow existed before My Stuff opened, syncing non-zero
        // count with `markFollowCompleted: !followManager.subjects.isEmpty` ticks `.follow`.
        let preFollowedStore = FirstRunChecklistStore364A(defaults: freshDefaults("prefollow"))
        preFollowedStore.syncFollowCount(1, markFollowCompleted: true)
        XCTAssertTrue(preFollowedStore.state.completedRows.contains(.follow))
    }

    // 3. See what the world expects (opening any Set)
    func testRow3ExploreSetsTicksWhenContainerHubAppears() {
        let store = FirstRunChecklistStore364A(defaults: freshDefaults("sets"))
        XCTAssertFalse(store.state.completedRows.contains(.exploreSets))

        let host = hostForMeasurement(
            ContainerHubView(slug: "machinery-oscars-best-picture", displayName: "Oscars 2027 Best Picture")
                .environment(\.firstRunChecklistStore364A, store)
        )
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 390, height: 844))
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.layoutIfNeeded()
        RunLoop.main.run(until: Date().addingTimeInterval(0.05))

        XCTAssertTrue(store.state.completedRows.contains(.exploreSets))
        XCTAssertEqual(store.state.progressText, "1 of 5 done")
    }

    // 4. Keep it on all your devices (signing in)
    func testRow4SyncDevicesTicksWhenAuthenticated() {
        let store = FirstRunChecklistStore364A(defaults: freshDefaults("auth"))
        XCTAssertFalse(store.state.completedRows.contains(.syncDevices))

        store.syncAuthState(isAuthenticated: false)
        XCTAssertFalse(store.state.completedRows.contains(.syncDevices))

        store.syncAuthState(isAuthenticated: true)
        XCTAssertTrue(store.state.completedRows.contains(.syncDevices))
        XCTAssertEqual(store.state.progressText, "1 of 5 done")
    }

    // 5. Get a heads-up (enabling Game alerts from anywhere)
    func testRow5AlertsTicksWhenGameAlertsPreferenceIsEnabled() {
        let defs = freshDefaults("alerts")
        let store = FirstRunChecklistStore364A(defaults: defs)
        XCTAssertFalse(store.state.completedRows.contains(.alerts))

        let pref = GameAlertsPreference13083(
            defaults: defs,
            checklistStore: store
        )
        pref.setEnabled(false)
        XCTAssertFalse(store.state.completedRows.contains(.alerts))

        pref.setEnabled(true)
        XCTAssertTrue(store.state.completedRows.contains(.alerts))
        XCTAssertEqual(store.state.progressText, "1 of 5 done")
    }

    // #14488 Item 2: alerts step ticks ONLY when the phone allows alerts, never on refusal
    func testRow5AlertsTicksWhenAllowedAndStaysOpenWhenRefused14488() async {
        let defs = freshDefaults("alerts-14488")
        let store = FirstRunChecklistStore364A(defaults: defs)
        let pref = GameAlertsPreference13083(defaults: defs, checklistStore: store)

        // 1. Phone refuses notifications -> preference stays off and checklist row remains open.
        let deniedStatus = await pref.optInAndRequestPermission { .denied }
        let deniedAllowed = store.handleAlertsAuthorizationResult(deniedStatus)
        XCTAssertEqual(deniedStatus, .denied)
        XCTAssertFalse(deniedAllowed)
        XCTAssertFalse(pref.isEnabled, "GameAlertsPreference13083.isEnabled must stay false after refusal")
        XCTAssertFalse(store.state.completedRows.contains(.alerts), "Refusal must never tick .alerts")
        XCTAssertEqual(store.state.progressText, "0 of 5 done")

        // 2. Phone allows notifications -> preference turns on and checklist row ticks done.
        let allowedStatus = await pref.optInAndRequestPermission { .authorized }
        let grantedAllowed = store.handleAlertsAuthorizationResult(allowedStatus)
        XCTAssertEqual(allowedStatus, .authorized)
        XCTAssertTrue(grantedAllowed)
        XCTAssertTrue(pref.isEnabled)
        XCTAssertTrue(store.state.completedRows.contains(.alerts))
        XCTAssertEqual(store.state.progressText, "1 of 5 done")
    }

    func testAllFiveProgressBannerStatesAndOptionalRenderSheet() throws {
        let defs = freshDefaults("sheet")
        let store = FirstRunChecklistStore364A(defaults: defs)
        store.markCompleted(.lookUp)
        store.syncFollowCount(1, markFollowCompleted: true)
        XCTAssertEqual(store.state.progressText, "2 of 5 done")

        if let outDir = ProcessInfo.processInfo.environment["CHECKLIST_14325_RENDER_DIR"], !outDir.isEmpty {
            let dir = URL(fileURLWithPath: outDir, isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)

            func banner(state: FirstRunChecklistState364A, scheme: ColorScheme) -> some View {
                VStack(alignment: .leading, spacing: 8) {
                    MyStuffChecklistBanner364A(
                        state: .constant(state),
                        onOpenRow: { _ in },
                        onDismiss: {}
                    )
                }
                .padding(12)
                .frame(width: 390, alignment: .leading)
                .background(Color(uiColor: .systemGroupedBackground))
                .environment(\.colorScheme, scheme)
            }

            let composite = HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 12) {
                    Text("LIGHT · 390pt · #14325").font(.headline)
                    banner(state: store.state, scheme: .light)
                }
                VStack(alignment: .leading, spacing: 12) {
                    Text("DARK · 390pt · #14325").font(.headline)
                    banner(state: store.state, scheme: .dark)
                }
            }
            .padding(16)
            .background(Color(uiColor: .systemBackground))

            let renderer = rendererForMeasurement(composite)
            renderer.scale = 2.0
            guard let image = renderer.uiImage, let data = image.pngData() else {
                XCTFail("Failed to render #14325 banner PNG")
                return
            }
            try data.write(to: dir.appendingPathComponent("sheet-14325-checklist-390.png"), options: .atomic)
        }
    }
}
