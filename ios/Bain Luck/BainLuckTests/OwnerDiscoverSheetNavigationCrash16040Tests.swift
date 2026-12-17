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

    private func firstTextInputValue(in rootView: UIView) -> (setText: (String) -> Void, readText: () -> String)? {
        func findInput(_ view: UIView) -> UIView? {
            if view is UITextView || view is UITextField { return view }
            for sub in view.subviews {
                if let found = findInput(sub) { return found }
            }
            return nil
        }
        guard let input = findInput(rootView) else { return nil }
        if let tv = input as? UITextView {
            return (
                setText: { text in
                    tv.text = text
                    tv.delegate?.textViewDidChange?(tv)
                    NotificationCenter.default.post(name: UITextView.textDidChangeNotification, object: tv)
                },
                readText: { tv.text ?? "" }
            )
        }
        if let tf = input as? UITextField {
            return (
                setText: { text in
                    tf.text = text
                    tf.sendActions(for: .editingChanged)
                    NotificationCenter.default.post(name: UITextField.textDidChangeNotification, object: tf)
                },
                readText: { tf.text ?? "" }
            )
        }
        return nil
    }

    private struct SearchSheetDirectHost: View {
        @ObservedObject var auth: AuthManager
        @ObservedObject var state: SheetLifecycleState
        @ObservedObject var review: OwnerSearchReview
        @State private var trackedPresentation = false
        @State private var continueAfterDismiss = false

        var body: some View {
            OwnerSearchSheetContent(
                review: review,
                presented: $state.presented,
                showingGuide: $state.showingGuide,
                nextSet: nil,
                trackedPresentation: $trackedPresentation,
                continueAfterDismiss: $continueAfterDismiss
            )
            .environmentObject(auth)
            .environment(\.scenePhase, state.phase)
            .environment(\.redactionReasons, state.redaction)
            .environment(\.dynamicTypeSize, .large)
        }
    }

    func testOwnerSearchCardMissFormAndNoteResetWhenAdvancingToNextItem() async throws {
        DailyGameAXTreeCall227.ensureAutomationEnabled()
        guard let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first else {
            XCTFail("Missing active UIWindowScene")
            return
        }

        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let twoEmptyItems: [String: Any] = [
            "total": 2,
            "graded": 0,
            "pass_day_pt": "2030-05-12",
            "items": [
                ["item_key": "search-fixture-a", "query": "cloudberry fair opening", "cards": []],
                ["item_key": "search-fixture-b", "query": "mooncup schedule", "cards": []]
            ]
        ]
        let searchSet = try decoder.decode(OwnerSearchSet.self, from: JSONSerialization.data(withJSONObject: twoEmptyItems))

        let review = OwnerSearchReview(
            read: { searchSet },
            write: { grade in
                let receiptObject: [String: Any] = [
                    "ok": true,
                    "item_key": grade.itemKey,
                    "answer": grade.answer.rawValue,
                    "chosen_card_id": NSNull()
                ]
                return try decoder.decode(
                    OwnerSearchReceipt.self,
                    from: JSONSerialization.data(withJSONObject: receiptObject)
                )
            }
        )
        await review.load(owner: true)

        let auth = makeOwnerAuth()
        let state = SheetLifecycleState()
        state.showingGuide = false
        state.presented = true
        let host = hostForMeasurement(SearchSheetDirectHost(auth: auth, state: state, review: review))
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 440, height: 956)
        window.rootViewController = host
        window.makeKeyAndVisible()
        host.view.frame = window.bounds
        host.view.setNeedsLayout()
        host.view.layoutIfNeeded()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        pump(0.5)

        let triggerA = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "Something should have come up" }),
            "Expected miss-report trigger on item A; got \(DailyGameAXTreeCall227.strings(in: host))"
        )
        XCTAssertTrue(triggerA.accessibilityActivate(), "Expected miss-report trigger to activate on item A")
        pump(0.4)

        let labelsA = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(labelsA.contains("Save missing result"), "Expected miss-report form on item A; got \(labelsA)")
        let noteInputA = try XCTUnwrap(firstTextInputValue(in: host.view), "Expected note input on item A")
        noteInputA.setText("Cloudberry Cup")
        pump(0.25)
        XCTAssertEqual(noteInputA.readText(), "Cloudberry Cup")

        await review.answer(.nothingFits, key: "search-fixture-a", cardId: nil, note: nil, owner: true)
        pump(0.5)

        XCTAssertEqual(review.current?.itemKey, "search-fixture-b")
        let labelsB = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertFalse(labelsB.contains("Save missing result"), "Miss-report form leaked into item B")
        XCTAssertFalse(labelsB.contains("What should have come up?"), "Miss-report heading leaked into item B")
        let triggerB = try XCTUnwrap(
            DailyGameAXTreeCall227.element(in: host, matchingLabel: { $0 == "Something should have come up" }),
            "Expected fresh miss-report trigger on item B; got \(labelsB)"
        )
        XCTAssertTrue(triggerB.accessibilityActivate(), "Expected fresh miss-report trigger to activate on item B")
        pump(0.4)

        let noteInputB = try XCTUnwrap(firstTextInputValue(in: host.view), "Expected note input on item B")
        XCTAssertEqual(noteInputB.readText(), "", "Prior note text leaked into item B")
    }

    func testOwnerSheetsKeepPrivacyRedactionAndStepResetsInsideNavigationStack() throws {
        let testsDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let viewsDir = testsDir.deletingLastPathComponent().appendingPathComponent("Bain Luck/Views")
        let sheetFiles = ["OwnerDiscoverSheet.swift", "OwnerSearchInboxRow.swift"]

        for name in sheetFiles {
            let source = try String(contentsOf: viewsDir.appendingPathComponent(name), encoding: .utf8)
            let navRange = try XCTUnwrap(source.range(of: "NavigationStack {"), "Missing NavigationStack in \(name)")
            let navTail = source[navRange.upperBound...]
            let scrollViewCloseRange = try XCTUnwrap(navTail.range(of: "\n                .navigationTitle(") ?? navTail.range(of: "\n            .navigationTitle("), "Missing .navigationTitle in \(name)")
            let navToTitle = String(navTail[..<scrollViewCloseRange.lowerBound])
            let privacyRange = try XCTUnwrap(navToTitle.range(of: ".privacySensitive()"), "\(name) must apply .privacySensitive() inside ScrollView content before .navigationTitle")
            XCTAssertGreaterThan(privacyRange.lowerBound, navToTitle.startIndex)

            let lines = navToTitle.components(separatedBy: .newlines)
            XCTAssertFalse(
                lines.contains(where: { $0.hasPrefix("            .id(") || $0.hasPrefix("                .id(") }),
                "\(name) must not attach .id(...) to the ScrollView carrying .navigationTitle"
            )
            if name == "OwnerSearchInboxRow.swift" {
                XCTAssertTrue(source.contains(".id(item.itemKey)"), "OwnerSearchCard must reset local state per item.itemKey")
            }
        }
    }
}
