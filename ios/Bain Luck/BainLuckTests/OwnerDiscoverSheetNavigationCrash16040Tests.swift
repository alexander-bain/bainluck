import Combine
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// #16040 (crash #344): `.privacySensitive()` wrapping `NavigationStack` spawned a second
/// redacted `UINavigationBar` during background snapshots, alongside `.id(...)` resets on the
/// `ScrollView` carrying `.navigationTitle`. Both owner sheets keep privacy redaction and step
/// resets inside `NavigationStack` so only one `UINavigationBar` and `UINavigationItem` exist.
@MainActor
final class OwnerDiscoverSheetNavigationCrash16040Tests: XCTestCase {
    private final class SheetLifecycleState: ObservableObject {
        @Published var presented = false
        @Published var showingGuide = true
        @Published var phase: ScenePhase = .active
        @Published var redaction: RedactionReasons = []
    }

    private struct DiscoverSheetHost: View {
        @ObservedObject var auth: AuthManager
        @ObservedObject var state: SheetLifecycleState
        let review: OwnerDiscoverReview

        var body: some View {
            NavigationStack {
                Text("Labeling")
                    .navigationTitle("Labeling")
                    .sheet(isPresented: $state.presented) {
                        OwnerDiscoverSheet(reviewForTest: review)
                            .environmentObject(auth)
                            .environment(\.scenePhase, state.phase)
                            .environment(\.redactionReasons, state.redaction)
                    }
            }
            .environment(\.dynamicTypeSize, .large)
        }
    }

    private struct SearchSheetHost: View {
        @ObservedObject var auth: AuthManager
        @ObservedObject var state: SheetLifecycleState
        @ObservedObject var review: OwnerSearchReview

        var body: some View {
            NavigationStack {
                OwnerSearchInboxRow(
                    review: review,
                    presented: $state.presented,
                    showingGuide: $state.showingGuide,
                    openSearches: {},
                    nextSet: nil,
                    openNext: {}
                )
                .environmentObject(auth)
                .environment(\.scenePhase, state.phase)
                .environment(\.redactionReasons, state.redaction)
            }
            .environment(\.dynamicTypeSize, .large)
        }
    }

    private func pump(_ duration: TimeInterval = 0.25) {
        RunLoop.main.run(until: Date().addingTimeInterval(duration))
    }

    private func navigationBars(in vc: UIViewController?) -> [(bar: UINavigationBar, item: UINavigationItem?)] {
        guard let rootView = vc?.view else { return [] }
        var bars: [(UINavigationBar, UINavigationItem?)] = []
        func walk(_ view: UIView) {
            if let bar = view as? UINavigationBar {
                bars.append((bar, bar.topItem))
            }
            for sub in view.subviews {
                walk(sub)
            }
        }
        walk(rootView)
        return bars
    }

    private func makeOwnerAuth() -> AuthManager {
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(
                id: 364,
                email: "owner-16040@example.com",
                displayName: "Sample Owner",
                photoUrl: nil,
                onboardingCompleted: true,
                createdAt: nil
            ),
            accessLevel: "owner"
        )
        return auth
    }

    private func makeRound() throws -> OwnerDiscoverRound {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let choices = ["great", "keep", "fix", "dull", "drop"].map {
            ["value": $0, "label": $0.capitalized, "hint": "Sample description"]
        }
        let items: [[String: Any]] = (1...3).map { id in
            [
                "id": id,
                "market_id": id,
                "type": "futures",
                "item_type": "futures",
                "rank": id,
                "card_fingerprint": "fixture-\(id)",
                "selection_reason": "top",
                "category": "Culture",
                "name": "Will the Cloudberry Fair \(id) open early?",
                "resolution_date": "2030-05-12T00:00:00Z",
                "top_outcomes": [["name": "Yes", "rendered_percent": 58], ["name": "No", "rendered_percent": 42]]
            ]
        }
        let data = try JSONSerialization.data(
            withJSONObject: ["items": items, "choices": choices, "total": 16, "held_back": 3]
        )
        return try decoder.decode(OwnerDiscoverRound.self, from: data)
    }

    private func makeSearchSet() throws -> OwnerSearchSet {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let json: [String: Any] = [
            "total": 1,
            "graded": 0,
            "pass_day_pt": "2030-05-12",
            "items": [
                [
                    "item_key": "search-fixture-1",
                    "query": "cloudberry fair opening",
                    "cards": []
                ]
            ]
        ]
        return try decoder.decode(
            OwnerSearchSet.self,
            from: JSONSerialization.data(withJSONObject: json)
        )
    }

    func testOwnerDiscoverSheetKeepsSingleNavigationBarAcrossStepsAndPrivacyRedaction() async throws {
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first else {
            XCTFail("Missing active UIWindowScene")
            return
        }

        let auth = makeOwnerAuth()
        let round = try makeRound()
        let review = OwnerDiscoverReview(
            skips: OwnerDiscoverReview.Skips(),
            draw: { round },
            write: { grade in .init(status: "ok", id: 1, label: grade.label, total: 17, heldBack: 3) }
        )
        let state = SheetLifecycleState()
        let host = hostForMeasurement(DiscoverSheetHost(auth: auth, state: state, review: review))
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 440, height: 956)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            state.presented = false
            pump(0.25)
            window.isHidden = true
            window.rootViewController = nil
        }

        pump(0.3)
        state.presented = true
        pump(0.6)

        let initialBars = navigationBars(in: host.presentedViewController)
        XCTAssertEqual(initialBars.count, 1, "Expected exactly one UINavigationBar in Discover sheet")
        let barID = ObjectIdentifier(initialBars[0].bar)
        let itemID = try XCTUnwrap(initialBars[0].item).title == "Discover cards"
            ? ObjectIdentifier(try XCTUnwrap(initialBars[0].item))
            : nil
        XCTAssertNotNil(itemID, "Expected Discover cards navigation item")

        func assertSingleStableNavBar(_ step: String) {
            let bars = navigationBars(in: host.presentedViewController)
            XCTAssertEqual(bars.count, 1, "Duplicate UINavigationBar at step \(step)")
            if let first = bars.first {
                XCTAssertEqual(ObjectIdentifier(first.bar), barID, "UINavigationBar recreated at step \(step)")
                if let top = first.item {
                    XCTAssertEqual(ObjectIdentifier(top), itemID, "UINavigationItem swapped at step \(step)")
                    XCTAssertEqual(top.title, "Discover cards")
                } else {
                    XCTFail("Missing topItem at step \(step)")
                }
            }
        }

        await review.start(owner: true)
        pump(0.25)
        assertSingleStableNavBar("start")

        review.skip(marketId: 1, owner: true)
        pump(0.25)
        assertSingleStableNavBar("skip")

        await review.answer(.great, marketId: 2, owner: true)
        pump(0.25)
        assertSingleStableNavBar("answer")

        for cycle in 1...3 {
            state.phase = .inactive
            state.redaction = .privacy
            pump(0.2)
            assertSingleStableNavBar("inactive_privacy_\(cycle)")

            state.phase = .background
            pump(0.2)
            assertSingleStableNavBar("background_\(cycle)")

            state.phase = .active
            state.redaction = []
            pump(0.25)
            assertSingleStableNavBar("active_\(cycle)")
        }

        review.stop()
        pump(0.25)
        assertSingleStableNavBar("stop")
    }

    func testOwnerSearchSheetKeepsSingleNavigationBarAcrossStepsAndPrivacyRedaction() async throws {
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first else {
            XCTFail("Missing active UIWindowScene")
            return
        }

        let auth = makeOwnerAuth()
        let searchSet = try makeSearchSet()
        let review = OwnerSearchReview(
            read: { searchSet },
            write: { _ in throw URLError(.badServerResponse) }
        )
        await review.load(owner: true)

        let state = SheetLifecycleState()
        let host = hostForMeasurement(SearchSheetHost(auth: auth, state: state, review: review))
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 440, height: 956)
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            state.presented = false
            pump(0.25)
            window.isHidden = true
            window.rootViewController = nil
        }

        pump(0.3)
        state.presented = true
        pump(0.6)

        let initialBars = navigationBars(in: host.presentedViewController)
        XCTAssertEqual(initialBars.count, 1, "Expected exactly one UINavigationBar in Searches sheet")
        let barID = ObjectIdentifier(initialBars[0].bar)
        let itemID = ObjectIdentifier(try XCTUnwrap(initialBars[0].item))
        XCTAssertEqual(initialBars[0].item?.title, "Searches")

        state.showingGuide = false
        pump(0.25)
        state.phase = .inactive
        state.redaction = .privacy
        pump(0.2)
        let redactedBars = navigationBars(in: host.presentedViewController)
        XCTAssertEqual(redactedBars.count, 1, "Searches sheet spawned duplicate UINavigationBar under privacy redaction")
        XCTAssertEqual(redactedBars.first.map { ObjectIdentifier($0.bar) }, barID)
        XCTAssertEqual(redactedBars.first?.item.map { ObjectIdentifier($0) }, itemID)

        state.phase = .active
        state.redaction = []
        pump(0.25)
        let restoredBars = navigationBars(in: host.presentedViewController)
        XCTAssertEqual(restoredBars.count, 1)
        XCTAssertEqual(restoredBars.first.map { ObjectIdentifier($0.bar) }, barID)
    }

    func testOwnerSheetsKeepPrivacyRedactionAndStepResetsInsideNavigationStack() throws {
        let testsDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let viewsDir = testsDir.deletingLastPathComponent().appendingPathComponent("Bain Luck/Views")
        let sheetFiles = ["OwnerDiscoverSheet.swift", "OwnerSearchInboxRow.swift"]

        for name in sheetFiles {
            let source = try String(contentsOf: viewsDir.appendingPathComponent(name), encoding: .utf8)
            let navRange = try XCTUnwrap(source.range(of: "NavigationStack {"), "Missing NavigationStack in \(name)")
            let titleRange = try XCTUnwrap(source.range(of: ".navigationTitle("), "Missing .navigationTitle in \(name)")
            let privacyRange = try XCTUnwrap(source.range(of: ".privacySensitive()"), "Missing .privacySensitive() in \(name)")

            XCTAssertGreaterThan(privacyRange.lowerBound, navRange.upperBound, "\(name) must keep .privacySensitive() inside NavigationStack")
            XCTAssertLessThan(privacyRange.upperBound, titleRange.lowerBound, "\(name) must apply .privacySensitive() inside ScrollView content rather than wrapping NavigationStack")

            let navToTitle = String(source[navRange.upperBound..<titleRange.lowerBound])
            XCTAssertFalse(
                navToTitle.contains("\n            .id(") || navToTitle.contains("\n                .id("),
                "\(name) must not attach a changing .id(...) directly to the ScrollView carrying .navigationTitle"
            )
        }
    }
}
