import XCTest
@testable import Bain_Luck

/// #14193 Part 2a (Call 71) updated for 612 / Call 133 + Call 130:
/// - Signed out, Like opens the sign-in invite and stores nothing.
/// - Signed out, left-swipe dismisses the card for this visit only (in memory,
///   no UserDefaults save, no backend write) and invites sign-in at most once
///   per visit; right-swipe does not move the card or open a sheet; no
///   "More/Less like this" tray is shown.
/// - Under Call 130 (614), "Less Like This" context-menu controls are hidden
///   while signed out.
@MainActor
final class GuestSwipeNoSheetCall7114193Tests: XCTestCase {
    private typealias Gate = DiscoverGuestFeedbackGate

    private func discoverViewSource() throws -> String {
        let testFile = URL(fileURLWithPath: #filePath)
        let repoRoot = testFile
            .deletingLastPathComponent() // BainLuckTests
            .deletingLastPathComponent() // Bain Luck
            .appendingPathComponent("Bain Luck")
            .appendingPathComponent("Views")
            .appendingPathComponent("DiscoverView.swift")
        return try String(contentsOf: repoRoot, encoding: .utf8)
    }

    func testCall133GuestSwipePolicyAllowsSessionLeftDismissWithoutFeedbackUI() {
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .signedOut, current: .signedOut))
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .signedOut, current: .signedIn(userId: "u1")))
        XCTAssertFalse(Gate.allowsSwipeFeedback(startedWith: .resolving, current: .signedOut))
        XCTAssertTrue(Gate.allowsSwipeFeedback(startedWith: .signedIn(userId: "u1"), current: .signedIn(userId: "u1")))

        XCTAssertTrue(Gate.allowsSessionDismissSwipe(startedWith: .signedOut, current: .signedOut))
        XCTAssertFalse(Gate.allowsSessionDismissSwipe(startedWith: .signedOut, current: .signedIn(userId: "u1")))
        XCTAssertFalse(Gate.allowsSessionDismissSwipe(startedWith: .resolving, current: .signedOut))
        XCTAssertTrue(Gate.allowsSessionDismissSwipe(startedWith: .signedIn(userId: "u1"), current: .signedIn(userId: "u1")))

        XCTAssertFalse(Gate.showsSwipeFeedbackUI(current: .signedOut))
        XCTAssertFalse(Gate.shouldShowSwipeHint(authState: .signedOut, hasDismissedHint: false))
        XCTAssertFalse(Gate.shouldOpenSignInSheetOnSwipe(startedWith: .signedOut, current: .signedOut))
        XCTAssertFalse(Gate.shouldOpenSignInSheetOnSwipe(startedWith: .signedOut, current: .signedIn(userId: "u1")))
    }

    func testDiscoverViewContractEnforcesCall133AndCall130GuestRules() throws {
        let source = try discoverViewSource()

        // Swipe hint stays gated behind resolved signed-in auth.
        XCTAssertTrue(
            source.contains("DiscoverGuestFeedbackGate.shouldShowSwipeHint(authState: feedbackAuthState, hasDismissedHint: !showSwipeHint)"),
            "Discover swipe hint banner must remain hidden when signed out"
        )

        // SwipeToDismiss suppresses "More/Less like this" tray & right drag for guests,
        // while allowing left-only visit dismiss and keeping drag tap suppression intact.
        let swipeRange = try XCTUnwrap(source.range(of: "private struct SwipeToDismiss"))
        let swipeSection = String(source[swipeRange.lowerBound...])
        XCTAssertFalse(
            swipeSection.contains("onRequiresSignIn()"),
            "SwipeToDismiss must never invoke onRequiresSignIn() directly"
        )
        XCTAssertTrue(
            swipeSection.contains("if allowsSwipeFeedback, swipe.isHorizontal, abs(swipe.offset) > 2"),
            "SwipeToDismiss must suppress 'More/Less like this' overlay when swipe feedback is disallowed"
        )
        XCTAssertTrue(
            swipeSection.contains("let showsGuestLeftMove = allowsSessionDismissOnly && (swipe.offset < 0 || swipe.removing)") &&
                swipeSection.contains("let renderedOffset: CGFloat = allowsSwipeFeedback ? swipe.offset : (showsGuestLeftMove ? swipe.offset : 0)"),
            "SwipeToDismiss must displace guests only on left-swipe visit dismissal"
        )
        XCTAssertTrue(
            swipeSection.contains("if !allowsFullSwipe && (!allowsGuestLeftDismiss || v.translation.width >= 0)"),
            "Guest right swipe must snap back without committing"
        )
        XCTAssertTrue(
            swipeSection.contains("activeTapGuard.beginHorizontalDrag()") &&
                swipeSection.contains("activeTapGuard.endHorizontalDrag(committed: commits)"),
            "Guest horizontal drag must keep suppressing accidental card-open taps"
        )
        XCTAssertFalse(
            swipeSection.contains(".allowsHitTesting(false)"),
            "#7074: SwipeToDismiss must never disable hit testing"
        )

        // hideForSession stores guest dismisses in memory only (never saveDismissed) and invites at most once per visit.
        let hideRange = try XCTUnwrap(source.range(of: "private func hideForSession(ids: [String])"))
        let feedbackRange = try XCTUnwrap(source.range(of: "private var feedbackAuthState:"))
        let hideSection = String(source[hideRange.lowerBound..<feedbackRange.lowerBound])
        XCTAssertTrue(
            hideSection.contains("if isSignedIn {\n            Self.saveDismissed(dismissedAt)\n        }"),
            "Guest visit dismissals must stay in memory and never persist to UserDefaults"
        )
        XCTAssertTrue(
            hideSection.contains("if feedbackAuthState == .signedOut {\n            inviteSignInForFeedback()"),
            "Guest dismiss must offer sign-in via the once-per-visit gate"
        )

        // Explicit Like taps present sign-in immediately when signed out without storing a like.
        let toggleRange = try XCTUnwrap(source.range(of: "private func toggleLike("))
        let likeActionRange = try XCTUnwrap(source.range(of: "private func likeAction("))
        let toggleSection = String(source[toggleRange.lowerBound..<likeActionRange.lowerBound])
        XCTAssertTrue(
            toggleSection.contains("if case .signedOut = feedbackAuthState {\n                showFeedbackSignIn = true\n            }"),
            "Explicit heart Like tap when signed out must present the sign-in invite"
        )

        // Call 130 (614): context menus hide "Less Like This" while signed out.
        let menuRange = try XCTUnwrap(source.range(of: "private func discoverGroupCardMenu("))
        let expandRange = try XCTUnwrap(source.range(of: "struct ExpandableNativeContextText"))
        let menuSection = String(source[menuRange.lowerBound..<expandRange.lowerBound])
        XCTAssertTrue(
            menuSection.contains("onLessLikeThis: isSignedIn ? lessLikeThisAction : nil"),
            "Group and machinery preview context menus must hide Less Like This when signed out"
        )
        XCTAssertTrue(
            menuSection.contains("onLessLikeThis: isSignedIn ? {"),
            "Discover single-card context menu must hide Less Like This when signed out"
        )
    }
}
